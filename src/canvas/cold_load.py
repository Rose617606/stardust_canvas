"""`GET api/canvas` 冷加载归一化链的「画布读面」那一半。

这里实现一条十步的冷加载链，外加它调用的五个读面函数。这条链里混着两个子系统——
本模块只实现「画布读面」（治画布数据本身：尺寸、位置、悬空引用、陈旧 id、重复资产
身份），「生成闭环」那三/四步（`expire_stale_placeholders` /
`sweep_stale_loading_slots_on_load` / `heal_deterministic_rejection_cards_on_load` /
`emit_pre_submit_retries` 及 recovery 的广播）归 E8，在这里只是**挂接点**（hooks，
None = 还没接）。

本模块不碰 I/O：资产表、写盘、插件存储、事件总线全部由调用方注入，接线由调度员
统一做。
"""

import asyncio
import hashlib
import json
import logging
import ntpath
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Mapping, MutableMapping, Protocol
from uuid import uuid4

from .constants import ASSET_BACKED_TYPES, DRAFT_PROTECTED_GENERATION_STATUSES
from .media_node import is_project_asset_anchor_path
from .models import CanvasFile, CanvasNode
from .node_size import has_default_sized_media_node, reconcile_node_size
from .persistence import stable_canvas_hash
from .protocol import (
    derive_edge_id,
    is_empty_placeholder_id,
    parse_node_id,
    resolve_asset_id_from_node,
    resolve_canvas_node_data_path,
    resolve_file_node_data_identity,
)
from .value_semantics import is_truthy, trim_text
from .prune import prune_canvas_file_for_persist

_migration_logger = logging.getLogger("canvas.cold_load")

# ── 常数 ─────────────────────────────────────────────────────────

# 收集引用 id 时扫的四个 data 键。
GENERATION_REFERENCE_DATA_KEYS = (
    "referenceImageIds",
    "referenceAudioIds",
    "referenceVideoIds",
    "referenceTextIds",
)

# 文本资产 fork 的落名标记。
TEXT_FORK_NODE_ID_METADATA_KEY = "canvasTextForkNodeId"

# 文件节点 data 里早期插件存储的键。
PLUGIN_STORAGE_KEY = "pluginStorage"

# 修复链的几条错误消息。注意两句**不是同一句**：repair 自己的 catch 用
# "…and rollback failed"，链上写盘失败那条用
# "…persistence and rollback failed"。
UNSAFE_TEXT_REPAIR_FILENAME_MESSAGE = "Unsafe Text repair filename"
TEXT_REPAIR_ROLLBACK_MESSAGE = "Failed to roll back Text repair assets"
TEXT_REPAIR_REPAIR_ROLLBACK_MESSAGE = "Text identity repair and rollback failed"
TEXT_REPAIR_PERSIST_ROLLBACK_MESSAGE = "Text identity repair persistence and rollback failed"

# node-id 迁移的 systemMutationIntent reason。
NODE_ID_MIGRATION_REASON = "node-id-migration"


def _default_uuid() -> str:
    """`crypto.randomUUID()` 的等价物：RFC 4122 v4，字符串形式。"""
    return str(uuid4())


# ── 边改指（`normalize_canvas` = prune + repoint）─────────────────

def collect_node_identities(node: CanvasNode) -> set[Any]:
    """一个节点能"认作自己"的全部 id：节点 id + assetId + data.assetId。"""
    identities: set[Any] = {node.get("id")}
    asset_id = node.get("assetId")
    if isinstance(asset_id, str) and len(asset_id) > 0:
        identities.add(asset_id)
    data = node.get("data")
    data_asset_id = data.get("assetId") if isinstance(data, Mapping) else None
    if isinstance(data_asset_id, str) and len(data_asset_id) > 0:
        identities.add(data_asset_id)
    return identities


def collect_reference_ids(node: CanvasNode, options: Any) -> list[str]:
    """节点引用了哪些 id：先看 data 的四个参考键，再看调用方给的解析器。"""
    if not node:
        return []
    collected: list[str] = []
    data = node.get("data")
    if isinstance(data, Mapping):
        for key in GENERATION_REFERENCE_DATA_KEYS:
            references = data.get(key)
            if not isinstance(references, list):
                continue
            for reference in references:
                if isinstance(reference, str) and len(reference) > 0:
                    collected.append(reference)
    if collected:
        return collected
    resolver = options.get("resolveReferenceIds") if isinstance(options, Mapping) else None
    if resolver is None:
        return []
    resolved = resolver(node)
    # 解析器返回 undefined 也当空列表。
    return resolved if resolved is not None else []


def is_artifact_provenance_edge(edge: Mapping[str, Any], nodes: list[CanvasNode], options: Any) -> bool:
    """这条 derivation 边是不是"目标引用源"的出处边。"""
    if edge.get("type") != "derivation":
        return False
    source_node = next((n for n in nodes if n.get("id") == edge.get("source")), None)
    target_node = next((n for n in nodes if n.get("id") == edge.get("target")), None)
    if not source_node or not target_node:
        return False
    references = collect_reference_ids(target_node, options)
    if not references:
        return False
    source_identities = collect_node_identities(source_node)
    return any(reference in source_identities for reference in references)


def read_string_array(value: Any) -> list[str]:
    """数组里只留字符串项。"""
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str)]


async def build_artifact_reference_index(
    canvas: CanvasFile, assets_get: Callable[[str], Awaitable[Any]]
) -> dict[str, list[str]]:
    """`derivation 目标节点 id → 它引用的参考 id 列表`。

    只对 derivation 边的目标建索引；引用来自身在资产行 metadata 的
    `reference_images` / `reference_audios` / `reference_videos`（**下划线键**，
    与节点 data 的四个驼峰键不是一回事）。资产取不到（含抛错）一律当无引用。
    """
    target_asset_ids: dict[str, str] = {}
    for edge in canvas["edges"]:
        if edge.get("type") != "derivation":
            continue
        if edge.get("target") in target_asset_ids:
            continue
        node = next((c for c in canvas["nodes"] if c.get("id") == edge.get("target")), None)
        if not node:
            continue
        data = node.get("data")
        data_asset_id = data.get("assetId") if isinstance(data, Mapping) else None
        # assetId 只在缺失（null/undefined）时才回落到 data.assetId；空串 assetId
        # 会留下来，再被下一行的非空字符串判据拒掉。
        asset_id: Any = node.get("assetId")
        if asset_id is None:
            asset_id = data_asset_id if isinstance(data_asset_id, str) else None
        if not (isinstance(asset_id, str) and len(asset_id) > 0):
            continue
        target_asset_ids[node.get("id")] = asset_id

    if not target_asset_ids:
        return {}

    async def _fetch(node_id: str, asset_id: str) -> tuple[str, list[str]]:
        try:
            record = await assets_get(asset_id)
        except Exception:
            record = None
        metadata = record.get("metadata") if isinstance(record, Mapping) else None
        if not isinstance(metadata, Mapping):
            return node_id, []
        reference_ids = [
            *read_string_array(metadata.get("reference_images")),
            *read_string_array(metadata.get("reference_audios")),
            *read_string_array(metadata.get("reference_videos")),
        ]
        return node_id, reference_ids

    entries = await asyncio.gather(
        *(_fetch(node_id, asset_id) for node_id, asset_id in target_asset_ids.items())
    )
    return {node_id: refs for node_id, refs in entries if refs}


async def resolve_artifact_provenance_options(
    canvas: CanvasFile, assets_get: Callable[[str], Awaitable[Any]]
) -> Any:
    """给边改指准备的 provenance 选项；没有隐藏组成员时**零资产查询**。"""
    if not has_hidden_group_endpoint(canvas["edges"], canvas["nodes"]):
        return None
    index = await build_artifact_reference_index(canvas, assets_get)
    if not index:
        return None
    return {"resolveReferenceIds": lambda node: index.get(node["id"])}


def has_hidden_group_endpoint(edges: list[Any], nodes: list[CanvasNode]) -> bool:
    """有没有边的一端是**藏在组里的**节点。"""
    hidden_grouped_ids: set[Any] = set()
    for node in nodes:
        meta = node.get("meta")
        hidden = meta.get("hidden") if isinstance(meta, Mapping) else None
        group_id = node.get("groupId")
        if hidden is True and isinstance(group_id, str) and len(group_id) > 0:
            hidden_grouped_ids.add(node.get("id"))
    if not hidden_grouped_ids:
        return False
    return any(
        edge.get("source") in hidden_grouped_ids or edge.get("target") in hidden_grouped_ids
        for edge in edges
    )


def repoint_edges_away_from_hidden_group_subs(
    edges: list[Any], nodes: list[CanvasNode], provenance: Any
) -> list[Any]:
    """把指向「藏在组里的节点」的边改指到该组第一个可见成员。

    三处要点：出处边（`is_artifact_provenance_edge`）**原样保留**（它指的不是"位置"
    而是"血缘"，改指会把出处改没）；改指后 source === target 的边**整个丢掉**；改过
    端点的边 id 按 `derive_edge_id` 重推，重复的丢后到的那条。
    """
    node_by_id: dict[Any, CanvasNode] = {node.get("id"): node for node in nodes}
    visible_main_by_group_id: dict[str, Any] = {}
    for node in nodes:
        group_id = node.get("groupId")
        meta = node.get("meta")
        hidden = meta.get("hidden") if isinstance(meta, Mapping) else None
        if (
            isinstance(group_id, str)
            and len(group_id) > 0
            and hidden is not True
            and group_id not in visible_main_by_group_id
        ):
            visible_main_by_group_id[group_id] = node.get("id")

    def resolve_endpoint(node_id: Any) -> Any:
        node = node_by_id.get(node_id)
        meta = node.get("meta") if isinstance(node, Mapping) else None
        hidden = meta.get("hidden") if isinstance(meta, Mapping) else None
        if not node or hidden is not True:
            return node_id
        group_id = node.get("groupId")
        if not isinstance(group_id, str) or len(group_id) == 0:
            return node_id
        main = visible_main_by_group_id.get(group_id)
        return main if main is not None else node_id

    next_edges: list[Any] = []
    seen: set[Any] = set()
    for edge in edges:
        if is_artifact_provenance_edge(edge, nodes, provenance):
            if edge.get("id") in seen:
                continue
            seen.add(edge.get("id"))
            next_edges.append(edge)
            continue
        source = resolve_endpoint(edge.get("source"))
        target = resolve_endpoint(edge.get("target"))
        if source == target:
            continue
        edge_id = (
            edge.get("id")
            if source == edge.get("source") and target == edge.get("target")
            else derive_edge_id(source, target)
        )
        if edge_id in seen:
            continue
        seen.add(edge_id)
        if edge_id == edge.get("id"):
            next_edges.append(edge)
        else:
            next_edges.append({**edge, "id": edge_id, "source": source, "target": target})
    return next_edges


def prune_canvas_file_for_persist_with_repointed_edges(
    canvas: CanvasFile, provenance: Any
) -> CanvasFile:
    """写盘裁剪 + 隐藏组成员边改指。"""
    pruned = prune_canvas_file_for_persist(canvas)
    return {
        **pruned,
        "edges": repoint_edges_away_from_hidden_group_subs(
            pruned["edges"], pruned["nodes"], provenance
        ),
    }


async def normalize_canvas(
    canvas: CanvasFile, assets_get: Callable[[str], Awaitable[Any]]
) -> CanvasFile:
    """读侧的归一化主体：裁剪 + 边改指。"""
    return prune_canvas_file_for_persist_with_repointed_edges(
        canvas, await resolve_artifact_provenance_options(canvas, assets_get)
    )


# ── 文件节点 id 迁移 ──────────────────────────────────────────────

def is_unmaterialised_generation_node(node: CanvasNode) -> bool:
    """节点还停在一个"生成保护态"（没落地成资产）。"""
    data = node.get("data")
    status = data.get("status") if isinstance(data, Mapping) else None
    return isinstance(status, str) and status in DRAFT_PROTECTED_GENERATION_STATUSES


def node_needs_migration(node: CanvasNode) -> bool:
    """这个节点的 id 要不要迁移（旧 id 体系 → 新 id 体系）。"""
    data = node.get("data") if isinstance(node.get("data"), Mapping) else None
    plugin_id = data.get("pluginId") if data is not None else None
    if node.get("type") == "file" and isinstance(plugin_id, str) and len(plugin_id) > 0:
        return False
    if not isinstance(node.get("id"), str) or len(node.get("id")) == 0:
        return True
    if node.get("isEmpty") is True:
        return False
    if node.get("type") in ASSET_BACKED_TYPES and node.get("assetId") is None:
        if data is not None:
            has_materialized_asset = (
                isinstance(data.get("name"), str) and len(data["name"]) > 0
            ) or (isinstance(data.get("path"), str) and len(data["path"]) > 0)
            has_generation_receipt = (
                isinstance(data.get("generationAttemptId"), str)
                or isinstance(data.get("cloudTaskId"), str)
                or isinstance(data.get("providerTaskId"), str)
            )
        else:
            has_materialized_asset = False
            has_generation_receipt = False
        if not has_materialized_asset and (
            is_unmaterialised_generation_node(node) or has_generation_receipt
        ):
            return False
    if is_empty_placeholder_id(node["id"]):
        return True
    if "~" in node["id"]:
        return True
    if node.get("type") in ASSET_BACKED_TYPES:
        if node.get("assetId") is None:
            return True
        if node.get("assetId") == node.get("id"):
            return True
    return False


def normalize_canvas_file_node_ids(
    canvas: CanvasFile, uuid: Callable[[], str]
) -> CanvasFile:
    """旧 id 体系的迁移：换 uuid、回填 assetId、标记 cloneOf、改写边。

    四条迁移判据在 `node_needs_migration`：空 id、`empty-`
    前缀占位 id、带 `~` 的旧 clone id、asset-backed 却缺 assetId（或 assetId === id）。
    三种"看似旧其实不该动"的豁免：带 pluginId 的 file、`isEmpty` 空卡、还没落地资产
    的生成态节点（status 在 DRAFT_PROTECTED_GENERATION_STATUSES，或带着
    generationAttemptId / cloudTaskId / providerTaskId）。

    除了换 id，还做四件回填（decode → rebuild 两趟）：
    `assetId`（asset-backed 且 id 可用时从 id 反解）、`isEmpty`（`empty-` 前缀且没有
    assetId）、`meta.cloneOf`（旧 clone id 标出祖先）、以及"自指 assetId + 有草稿 +
    没有资产元数据"这种**假资产**的 assetId 摘除。
    """
    if not any(node_needs_migration(node) for node in canvas["nodes"]):
        return canvas
    id_map: dict[str, str] = {}
    origin_new_id_by_asset_id: dict[str, str] = {}
    decoded: list[dict[str, Any]] = []
    for node in canvas["nodes"]:
        migrating = node_needs_migration(node)
        old_id = node.get("id") if isinstance(node.get("id"), str) else ""
        has_usable_old_id = len(old_id) > 0
        new_id = uuid() if migrating else old_id
        if migrating and has_usable_old_id:
            id_map[old_id] = new_id
        had_empty_prefix = has_usable_old_id and is_empty_placeholder_id(old_id)
        data = node.get("data") if isinstance(node.get("data"), Mapping) else None
        if data is None:
            has_asset_meta = False
            has_popover_draft = False
        else:
            has_asset_meta = (
                isinstance(data.get("name"), str) and len(data["name"]) > 0
            ) or (isinstance(data.get("path"), str) and len(data["path"]) > 0)
            # popoverDraft 是"非 null 的对象"才算有草稿：JS 里 typeof 数组也是
            # "object"——所以 dict 与 list 都算。
            has_popover_draft = isinstance(data.get("popoverDraft"), (dict, list))
        has_bogus_self_asset_id = (
            has_usable_old_id
            and node.get("assetId") == old_id
            and node.get("type") in ASSET_BACKED_TYPES
            and not has_asset_meta
            and has_popover_draft
        )
        parsed = parse_node_id(old_id)
        parsed_asset_id = parsed["assetId"]
        clone_id = parsed.get("cloneId")
        is_legacy_clone = (not had_empty_prefix) and clone_id is not None
        if has_bogus_self_asset_id:
            asset_id = None
        else:
            # assetId 缺失时，asset-backed、非 empty- 前缀且有可用旧 id 的节点从 id 反解 assetId。
            asset_id: Any = node.get("assetId")
            if asset_id is None and (
                node.get("type") in ASSET_BACKED_TYPES
                and not had_empty_prefix
                and has_usable_old_id
            ):
                asset_id = parsed_asset_id
        decoded.append(
            {
                "node": node,
                "newId": new_id,
                "isLegacyClone": is_legacy_clone,
                "assetId": asset_id,
                "hadEmptyPrefix": had_empty_prefix,
                "hasBogusSelfAssetId": has_bogus_self_asset_id,
            }
        )
    for entry in decoded:
        if entry["isLegacyClone"]:
            continue
        asset_id = entry["assetId"]
        if asset_id and asset_id not in origin_new_id_by_asset_id:
            origin_new_id_by_asset_id[asset_id] = entry["newId"]

    rebuilt: list[CanvasNode] = []
    for entry in decoded:
        node: CanvasNode = entry["node"]
        new_id = entry["newId"]
        is_legacy_clone = entry["isLegacyClone"]
        asset_id = entry["assetId"]
        had_empty_prefix = entry["hadEmptyPrefix"]
        has_bogus_self_asset_id = entry["hasBogusSelfAssetId"]
        id_changed = new_id != node.get("id")
        needs_asset_id = asset_id is not None and node.get("assetId") is None
        needs_is_empty = (
            (had_empty_prefix and not node.get("assetId") and asset_id is None)
            or has_bogus_self_asset_id
        ) and node.get("isEmpty") is not True
        if is_legacy_clone:
            # clone 的祖先优先取资产 id 对应的原始节点新 id，取不到再退回解析节点 id 得到的 assetId。
            clone_of: Any = origin_new_id_by_asset_id.get(asset_id) if asset_id else None
            if clone_of is None:
                clone_of = parse_node_id(node.get("id"))["assetId"]
        else:
            clone_of = None
        if (
            not id_changed
            and not needs_asset_id
            and not needs_is_empty
            and not has_bogus_self_asset_id
            and clone_of is None
        ):
            rebuilt.append(node)
            continue
        next_node = {**node, "id": new_id}
        if has_bogus_self_asset_id:
            next_node.pop("assetId", None)
        if needs_asset_id:
            next_node["assetId"] = asset_id
        if needs_is_empty:
            next_node["isEmpty"] = True
        if clone_of is not None:
            # cloneOf 写进 meta（保留原 meta 的其他键）。
            meta = node.get("meta") if isinstance(node.get("meta"), Mapping) else {}
            next_node["meta"] = {**meta, "cloneOf": clone_of}
        rebuilt.append(next_node)

    if not id_map:
        edges = canvas["edges"]
    else:
        edges = []
        for edge in canvas["edges"]:
            source = edge.get("source")
            target = edge.get("target")
            new_source = id_map.get(source) if source in id_map else source
            new_target = id_map.get(target) if target in id_map else target
            if new_source == source and new_target == target:
                edges.append(edge)
                continue
            edges.append(
                {
                    **edge,
                    "source": new_source,
                    "target": new_target,
                    "id": derive_edge_id(new_source, new_target),
                }
            )
    return {**canvas, "nodes": rebuilt, "edges": edges}


# ── 文本身份修复（重复资产 fork）──────────────────────────────────

def text_asset_id(node: CanvasNode) -> str | None:
    """文本节点指向的资产 id；不是文本节点或没有非空 assetId 就 None。"""
    if node.get("type") != "text":
        return None
    asset_id = node.get("assetId")
    if not isinstance(asset_id, str) or len(asset_id) == 0:
        return None
    return asset_id


def duplicate_text_asset_ids(nodes: list[CanvasNode]) -> list[str]:
    """被多个文本节点共用的资产 id 列表。"""
    seen: set[str] = set()
    duplicates: set[str] = set()
    for node in nodes:
        asset_id = text_asset_id(node)
        if not asset_id:
            continue
        if asset_id in seen:
            duplicates.add(asset_id)
        else:
            seen.add(asset_id)
    return list(duplicates)


def assert_safe_repair_filename(name: str) -> None:
    """fork 落名的安全网：拒绝一切可能逃出资产目录的形状。"""
    if (
        len(name) == 0
        or name == "."
        or name == ".."
        or ntpath.isabs(name)
        or ntpath.basename(name) != name
        or "/" in name
        or "\\" in name
        or "\0" in name
    ):
        raise ValueError(UNSAFE_TEXT_REPAIR_FILENAME_MESSAGE)


def _node_path_parse(value: str) -> dict[str, str]:
    """node:path 的 `win32.parse` 等价物——只取 `name` 与 `ext` 两键。

    Why 不能用 `ntpath.splitext`：**尾点语义不同**。node 的 win32.parse 把结尾的点
    当扩展名（`parse("README.")` → `{name: "README", ext: "."}`，真跑 Node v24 核过），
    而 `splitext("README.")` 给 `("README.", "")`。`repair_name` 的输出里扩展名原样
    回填，这一格差在文件名上（`README (canvas-xxx).` vs `README. (canvas-xxx)`）。
    """
    dot = value.rfind(".")
    if dot <= 0:
        return {"name": value, "ext": ""}
    return {"name": value[:dot], "ext": value[dot:]}


def repair_name(source: Mapping[str, Any], node_id: str) -> str:
    """重复文本资产的 fork 落名：`<原名> (canvas-<nodeId 的 sha256>)<扩展名>`。"""
    token = hashlib.sha256(node_id.encode("utf-8")).hexdigest()
    # 原名按 name → path → "text.md" 的顺序取第一个真值（空串算假）。
    source_base_name = ntpath.basename(source.get("name") or source.get("path") or "text.md")
    parsed = _node_path_parse(source_base_name)
    # 基础名做两端空白修剪，修剪后为空则用 "text"（trim_text 对齐 String.prototype.trim 的空白集合）。
    base = trim_text(parsed["name"]) or "text"
    name = f"{base} (canvas-{token}){parsed['ext']}"
    assert_safe_repair_filename(name)
    return name


async def repair_legacy_duplicate_text_assets(
    canvas: CanvasFile, assets: "ColdLoadAssetOps"
) -> dict[str, Any]:
    """历史数据里"多个文本节点共用一个资产"的修复：给重复者 fork 一份。

    保留第一个用原资产，从第二个起各 fork 一份；fork 落名带节点 id 的 sha256
    （`repair_name`），元数据带 `forkedFrom` 与 `canvasTextForkNodeId` 两标——后者让
    **下次冷加载能认出并复用**这份 fork（幂等）。节点侧改写 `assetId` 与
    `data.{assetId,name,path}`，并摘掉 `cloneOf`（fork 之后不再是 clone）。

    失败路径：任何一步抛错 → 先回滚已创建的 fork 资产（逐个 remove，全部失败才抛
    `ExceptionGroup("Failed to roll back Text repair assets")`），回滚本身也失败时
    抛 `ExceptionGroup("Text identity repair and rollback failed", [原错误, 回滚错误])`。
    调用方（链本体）在**写盘失败**时还有一条同款兜底。
    """
    created_asset_ids: list[str] = []

    async def rollback_created_assets() -> None:
        failures: list[Exception] = []
        while created_asset_ids:
            asset_id = created_asset_ids.pop()
            if not asset_id:
                continue
            try:
                await assets.remove(asset_id)
            except Exception as error:
                failures.append(error)
        if failures:
            raise ExceptionGroup(TEXT_REPAIR_ROLLBACK_MESSAGE, failures)

    duplicate_ids = set(duplicate_text_asset_ids(canvas["nodes"]))
    if not duplicate_ids:
        return {"canvas": canvas, "changed": False, "rollbackCreatedAssets": rollback_created_assets}
    try:
        existing_assets = list(await assets.list())
        reusable_by_node_id: dict[str, Any] = {}
        for asset in existing_assets:
            metadata = asset.get("metadata") if isinstance(asset, Mapping) else None
            marker = metadata.get(TEXT_FORK_NODE_ID_METADATA_KEY) if isinstance(metadata, Mapping) else None
            if isinstance(marker, str):
                reusable_by_node_id[marker] = asset
        seen: set[str] = set()
        claimed_repair_asset_ids: set[Any] = set()
        replacements: dict[str, Any] = {}
        for node in canvas["nodes"]:
            asset_id = text_asset_id(node)
            if not asset_id or asset_id not in duplicate_ids:
                continue
            if asset_id not in seen:
                seen.add(asset_id)
                continue
            forked = reusable_by_node_id.get(node.get("id"))
            forked_metadata = (
                forked.get("metadata") if isinstance(forked, Mapping) else None
            )
            if (
                forked is None
                or not isinstance(forked, Mapping)
                or (forked_metadata.get("forkedFrom") if isinstance(forked_metadata, Mapping) else None)
                != asset_id
                or forked.get("id") in claimed_repair_asset_ids
            ):
                source = await assets.get(asset_id)
                # 缺失判据按 JS 真值语义：`{}` 算"有"——用 is_truthy 而不是
                # Python 的 `not`（后者把 `{}` 当假，会凭空抛"资产缺失"）。
                if not is_truthy(source):
                    raise ValueError(
                        f"Cannot repair Text node {node.get('id')}: asset {asset_id} is missing"
                    )
                expected_name = repair_name(source, node.get("id"))
                forked = next(
                    (
                        candidate
                        for candidate in existing_assets
                        if isinstance(candidate, Mapping)
                        and candidate.get("name") == expected_name
                        and (
                            candidate.get("metadata", {}).get("forkedFrom")
                            if isinstance(candidate.get("metadata"), Mapping)
                            else None
                        )
                        == asset_id
                        and (
                            (
                                candidate.get("metadata", {}).get(
                                    TEXT_FORK_NODE_ID_METADATA_KEY
                                )
                                if isinstance(candidate.get("metadata"), Mapping)
                                else None
                            )
                            in (None, node.get("id"))
                        )
                        and candidate.get("id") not in claimed_repair_asset_ids
                    ),
                    None,
                )
                if forked is None:
                    forked = await assets.fork(asset_id, expected_name)
                    created_asset_ids.append(forked.get("id"))
                    existing_assets.append(forked)
                forked_metadata = (
                    forked.get("metadata") if isinstance(forked, Mapping) else None
                )
                marker = (
                    forked_metadata.get(TEXT_FORK_NODE_ID_METADATA_KEY)
                    if isinstance(forked_metadata, Mapping)
                    else None
                )
                if marker != node.get("id"):
                    forked = await assets.update(
                        forked["id"],
                        {
                            "metadata": {
                                **(forked_metadata if isinstance(forked_metadata, Mapping) else {}),
                                "forkedFrom": asset_id,
                                TEXT_FORK_NODE_ID_METADATA_KEY: node.get("id"),
                            }
                        },
                    )
                reusable_by_node_id[node.get("id")] = forked
            if forked.get("id") in claimed_repair_asset_ids:
                raise ValueError(
                    f"Text repair asset {forked.get('id')} was claimed by more than one node"
                )
            claimed_repair_asset_ids.add(forked.get("id"))
            replacements[node.get("id")] = forked

        next_nodes: list[CanvasNode] = []
        for node in canvas["nodes"]:
            forked = replacements.get(node.get("id"))
            if forked is None:
                next_nodes.append(node)
                continue
            data = {
                **(node.get("data") if isinstance(node.get("data"), Mapping) else {}),
                "assetId": forked["id"],
                "name": forked["name"],
                "path": forked["path"],
            }
            data.pop("cloneOf", None)
            meta = dict(node.get("meta")) if isinstance(node.get("meta"), Mapping) else {}
            meta.pop("cloneOf", None)
            next_node: CanvasNode = {**node, "assetId": forked["id"], "data": data}
            # 空 meta 是**删键**（对应 undefined 不进 JSON），不是 `"meta": null`。
            if meta:
                next_node["meta"] = meta
            next_nodes.append(next_node)
        return {
            "canvas": {**canvas, "nodes": next_nodes},
            "changed": len(replacements) > 0,
            "rollbackCreatedAssets": rollback_created_assets,
        }
    except Exception as error:
        try:
            await rollback_created_assets()
        except Exception as rollback_error:
            raise ExceptionGroup(
                TEXT_REPAIR_REPAIR_ROLLBACK_MESSAGE, [error, rollback_error]
            ) from error
        raise


# ── 插件存储迁移 ──────────────────────────────────────────────────

def legacy_plugin_storage_retry_key(canvas_path: str, node_id: str) -> str:
    """被推迟的迁移的信任键：画布路径 + NUL + 节点 id。"""
    return f"{canvas_path}\0{node_id}"


def legacy_plugin_storage_fingerprint(bucket: Mapping[str, Any]) -> str:
    """一个迁移桶的指纹：`[pluginId, data]` 的紧凑 JSON。

    Why 用 `json.dumps(separators=(",", ":"))`：指纹必须无空白；`JSON.stringify`
    的输出不带空白，而默认的 `json.dumps` 会在 `,` 与 `:` 后加空格，同一个桶会
    得出两个指纹。
    """
    return json.dumps([bucket["pluginId"], bucket["data"]], separators=(",", ":"))


async def migrate_legacy_plugin_storage(
    canvas: CanvasFile,
    *,
    plugin_storage: "PluginStorageOps | None",
    trusted: MutableMapping[str, str] | None,
    canvas_path: str,
    provenance: str = "incoming-save",
) -> dict[str, Any]:
    """把文件节点 data 里的早期 `pluginStorage` 键搬进插件存储，并从画布摘掉。

    两档 provenance（同一函数服务两条路径，两种都要实现）：

    - `incoming-save`：带配额（`enforceQuota: true`），且**上一次推迟过的桶**（指纹
      相符）给配额豁免；失败**向上抛**。
    - `cold-load`：不带配额；失败**推迟**——记指纹进 trusted 表、画布里的那份
      副本**原样保留**（`changed: false`），下次再试。这就是"迁移失败不丢数据"。

    `pluginStorage` 缺省（None）时直接"没这个子系统"，changed: false。
    """
    if plugin_storage is None:
        return {"canvas": canvas, "changed": False}
    buckets: list[dict[str, Any]] = []
    changed = False
    next_nodes: list[CanvasNode] = []
    for node in canvas["nodes"]:
        plugin_id = resolve_file_node_data_identity(node).get("pluginId")
        if not plugin_id:
            next_nodes.append(node)
            continue
        data = node.get("data")
        if not isinstance(data, Mapping) or PLUGIN_STORAGE_KEY not in data:
            next_nodes.append(node)
            continue
        raw = data[PLUGIN_STORAGE_KEY]
        # 只有非空且非数组的对象才算真桶；数组/字符串/数字一律当空桶。
        if raw and isinstance(raw, dict):
            buckets.append({"nodeId": node.get("id"), "pluginId": plugin_id, "data": raw})
        else:
            buckets.append({"nodeId": node.get("id"), "pluginId": plugin_id, "data": {}})
        next_data = {k: v for k, v in data.items() if k != PLUGIN_STORAGE_KEY}
        changed = True
        next_nodes.append({**node, "data": next_data})
    if not changed:
        return {"canvas": canvas, "changed": False}
    trust: MutableMapping[str, str] = trusted if trusted is not None else {}
    if provenance == "incoming-save":
        quota_exempt_node_ids: set[Any] = set()
        for bucket in buckets:
            key = legacy_plugin_storage_retry_key(canvas_path, bucket["nodeId"])
            # 指纹按严格相等比较；指纹永远是 JSON 字符串，trusted 取不到（None）时
            # 自然不等。
            if trust.get(key) == legacy_plugin_storage_fingerprint(bucket):
                quota_exempt_node_ids.add(bucket["nodeId"])
        options: dict[str, Any] = {"enforceQuota": True}
        if quota_exempt_node_ids:
            options["quotaExemptNodeIds"] = list(quota_exempt_node_ids)
        await plugin_storage.import_legacy(buckets, options)
        for bucket in buckets:
            trust.pop(legacy_plugin_storage_retry_key(canvas_path, bucket["nodeId"]), None)
        return {"canvas": {**canvas, "nodes": next_nodes}, "changed": True}
    try:
        await plugin_storage.import_legacy(buckets, None)
        for bucket in buckets:
            trust.pop(legacy_plugin_storage_retry_key(canvas_path, bucket["nodeId"]), None)
        return {"canvas": {**canvas, "nodes": next_nodes}, "changed": True}
    except Exception as error:
        for bucket in buckets:
            key = legacy_plugin_storage_retry_key(canvas_path, bucket["nodeId"])
            trust[key] = legacy_plugin_storage_fingerprint(bucket)
        _migration_logger.warning(
            "Legacy plugin storage migration deferred; keeping canvas.json copy: %s", error
        )
        return {"canvas": canvas, "changed": False}


# ── 项目资产引用修复 ──────────────────────────────────────────────

async def repair_legacy_project_asset_references(
    canvas: CanvasFile, *, assets: "ColdLoadAssetOps"
) -> dict[str, Any]:
    """历史数据里直接记录工作区内部路径的节点：物化成工作区快照。

    只改节点 `data.path` / `data.name` 两个**显示字段**（assetId 保留——保存的
    资产 id 不动），资产字节由 `assets.materialize_project_asset_reference`
    挪到无碰撞文件。物化结果按 `assetId\0锚点路径` 去重（同一批节点只物化一次）；
    物化失败/物化出来的行 id 与节点 assetId 不符/显示字段已经一致时，节点原样不动。
    """
    changed = False
    repaired_assets: dict[Any, dict[str, Any]] = {}
    repaired: dict[str, Any] = {}
    nodes: list[CanvasNode] = []
    for node in canvas["nodes"]:
        anchor_path = resolve_canvas_node_data_path(node)
        asset_id = resolve_asset_id_from_node(node)
        if not anchor_path or not asset_id or not is_project_asset_anchor_path(anchor_path):
            nodes.append(node)
            continue
        key = f"{asset_id}\0{anchor_path}"
        if key not in repaired:
            try:
                row = await assets.materialize_project_asset_reference(
                    anchor_path, preferred_asset_id=asset_id
                )
            except Exception as error:
                _migration_logger.warning(
                    "[project-asset-reference] cold-load repair failed asset=%s: %s",
                    asset_id,
                    error,
                )
                row = None
            repaired[key] = row
        row = repaired[key]
        if not isinstance(row, Mapping) or row.get("id") != asset_id:
            nodes.append(node)
            continue
        data = node.get("data") if isinstance(node.get("data"), Mapping) else {}
        if data.get("path") == row["path"] and data.get("name") == row["name"]:
            nodes.append(node)
            continue
        changed = True
        repaired_assets[row["id"]] = {
            "assetId": row["id"],
            "path": row["path"],
            "assetInfo": assets.to_asset_info_from_row(row),
        }
        nodes.append({**node, "data": {**data, "path": row["path"], "name": row["name"]}})
    return {
        "canvas": {**canvas, "nodes": nodes} if changed else canvas,
        "changed": changed,
        "assets": list(repaired_assets.values()),
    }


# ── 尺寸清扫 ──────────────────────────────────────────────────────

async def sweep_node_sizes_on_load(
    canvas: CanvasFile,
    *,
    assets_get: Callable[[str], Awaitable[Any]],
    persist: Callable[[CanvasFile], Awaitable[None]],
) -> CanvasFile:
    """冷加载尺寸清扫：还停在默认 350×350 的 image/video 改回资产内禀尺寸。

    **为什么 GET 会写盘**：晚到的 ffprobe 回填发的
    `assets:changed` 事件常**先于** agent 的 `canvas_write_node` 到达，事件驱动的
    尺寸重算当时看不到节点、事件又不重放 → 节点永远停在 350×350。
    这个清扫与时间顺序无关（每次冷加载都跑），重开工作区即自愈。
    **改了就写盘，没改一个字节都不碰**——这就是 `changed_count == 0` 早退的意义。
    """
    candidate_asset_ids: set[Any] = set()
    for node in canvas["nodes"]:
        # assetId 用宽松不等于 null 的判据——只挡 null / 缺失，空串也算候选
        # （下一趟的真值判据会把空串挡掉，两层判据各自保留）。
        if node.get("type") in ("image", "video") and node.get("assetId") is not None:
            candidate_asset_ids.add(node.get("assetId"))
    dims_by_asset_id: dict[Any, dict[str, Any]] = {}
    if candidate_asset_ids:
        records = await asyncio.gather(
            *(assets_get(asset_id) for asset_id in candidate_asset_ids)
        )
        for asset in records:
            if not asset:
                continue
            if not isinstance(asset, Mapping):
                continue
            metadata = asset.get("metadata") if isinstance(asset, Mapping) else None
            if not isinstance(metadata, Mapping):
                continue
            width = metadata.get("width")
            height = metadata.get("height")
            # 宽度 / 高度必须是数值：JS 的 number 没有 bool 这一型；Python 的 bool
            # 是 int 的子类，必须显式排除。
            width = width if isinstance(width, (int, float)) and not isinstance(width, bool) else None
            height = height if isinstance(height, (int, float)) and not isinstance(height, bool) else None
            if width is not None or height is not None:
                dims_by_asset_id[asset.get("id")] = {"width": width, "height": height}
    changed_count = 0
    next_nodes: list[CanvasNode] = []
    for node in canvas["nodes"]:
        if not node.get("assetId"):
            next_nodes.append(node)
            continue
        dims = dims_by_asset_id.get(node.get("assetId"))
        if not dims:
            next_nodes.append(node)
            continue
        next_size = reconcile_node_size(
            node.get("type"), node.get("size"), dims["width"], dims["height"]
        )
        if next_size is None:
            next_nodes.append(node)
            continue
        changed_count += 1
        next_nodes.append({**node, "size": next_size})
    if changed_count == 0:
        return canvas
    _migration_logger.warning(
        "Corrected %d default-sized media node(s) to intrinsic size", changed_count
    )
    updated = {**canvas, "nodes": next_nodes}
    await persist(updated)
    return updated


# ── 链本体 ────────────────────────────────────────────────────────


class ColdLoadAssetOps(Protocol):
    """链需要的资产表操作。接线方给真实实现；测试注入与生产实现形状相同的 fake。"""

    async def get(self, asset_id: str) -> Any: ...
    async def list(self) -> list[Any]: ...
    async def fork(self, asset_id: str, name: str) -> Any: ...
    async def update(self, asset_id: str, patch: Mapping[str, Any]) -> Any: ...
    async def remove(self, asset_id: str) -> None: ...
    async def materialize_project_asset_reference(
        self, anchor_path: str, *, preferred_asset_id: str
    ) -> Any: ...
    def to_asset_info_from_row(self, row: Mapping[str, Any]) -> Any: ...


class PluginStorageOps(Protocol):
    """插件存储的迁移入口：`import_legacy(buckets, options)`。"""

    async def import_legacy(
        self, buckets: list[Mapping[str, Any]], options: Mapping[str, Any] | None
    ) -> None: ...


@dataclass(frozen=True)
class ColdLoadHooks:
    """外部挂接点。**None = 那一步还没接**（E2 / E8 的活，见模块 docstring 的分堆）——
    不塞恒等函数假装做了（与 `slot_group.repoint_edges` 的接线约定同源）。"""

    # E2 的：`canonicalize_positions` 钩子，返回 `{canvas, changed}`。
    canonicalize_positions: Callable[[CanvasFile], Mapping[str, Any]] | None = None
    # E8 的：生成闭环三步 + 广播与孤儿清扫书keeping。
    expire_stale_placeholders: Callable[..., Awaitable[CanvasFile]] | None = None
    sweep_stale_loading_slots_on_load: Callable[..., Awaitable[CanvasFile]] | None = None
    heal_deterministic_rejection_cards_on_load: Callable[[CanvasFile], Awaitable[CanvasFile]] | None = None
    emit_pre_submit_retries: Callable[[list[CanvasNode]], None] | None = None
    emit_receipt_orphans: Callable[[list[Any]], None] | None = None
    emit_refund_rechecks: Callable[[list[Any]], None] | None = None
    emit_legacy_terminal_recheck: Callable[[Any], None] | None = None
    is_first_cold_load: Callable[[str], bool] | None = None
    mark_orphan_swept: Callable[[str], None] | None = None
    # 服务级：迁移别名注册表（`migratedNodeIdAliases`）与资产变更广播。
    record_node_id_alias: Callable[[str, str], None] | None = None
    emit_asset_changed: Callable[[Mapping[str, Any]], None] | None = None


@dataclass(frozen=True)
class ColdLoadResult:
    """链的产出。`baseline` 与 `last_persisted_hash` 是服务级书keeping，由接线方存回。"""

    canvas: CanvasFile
    baseline: dict[str, Any]
    last_persisted_hash: str | None
    cached_canvas_swept_for_sizes: bool


async def cold_load_normalize(
    parsed: CanvasFile,
    *,
    file_path: str,
    assets: ColdLoadAssetOps,
    persist: Callable[[CanvasFile], Awaitable[None]],
    plugin_storage: PluginStorageOps | None = None,
    hooks: ColdLoadHooks | None = None,
    uuid: Callable[[], str] = _default_uuid,
    previous_cached_path: str | None = None,
    previous_last_persisted_hash: str | None = None,
    trusted: MutableMapping[str, str] | None = None,
    baseline_holder: MutableMapping[str, Any] | None = None,
) -> ColdLoadResult:
    """`GET api/canvas` 冷加载的归一化链本体。

    步序是契约，不能重排（每步依赖前一步的形状）：

    1. 位置归一化（E2 的 `canonicalize_positions` 钩子）
    2. 冷加载写盘基线（`coldLoadPersistenceBaseline`）
    3. `normalize_canvas`（裁剪 + 边改指）
    4. `normalize_canvas_file_node_ids`（id 迁移 + 别名记录 + systemMutationIntent）
    5. `repair_legacy_project_asset_references`
    6. `repair_legacy_duplicate_text_assets`（changed → 立即写盘，失败回滚）
    7. `migrate_legacy_plugin_storage(canvas, "cold-load")`
    8. `expire_stale_placeholders`（E8）… `heal_deterministic_rejection_cards_on_load`（E8）
    9. `sweep_node_sizes_on_load`（changed → 立即写盘）
    10. **三条件写盘**：id 迁移标记 / `legacy_plugin_storage["changed"]` /
        `project_asset_reference_repair["changed"]` 任一为真 → `persist`。
        位置归一化单改**不写盘**——那三个条件里没有它。
    11. 资产变更广播、哈希书keeping、尺寸清扫缓存闸、E8 广播收尾。

    Why 位置归一化单改不写盘：读侧把它还给渲染端，渲染端下一次保存会把它写下去；
    读侧写它反而会在渲染端快照到达前多一次盘上形状变化（E2 的写侧接入专治这个）。
    """
    hooks = hooks if hooks is not None else ColdLoadHooks()

    # 1. 位置归一化（E2）。未接 = 不变。
    if hooks.canonicalize_positions is not None:
        position_canonicalization = hooks.canonicalize_positions(parsed)
    else:
        position_canonicalization = {"canvas": parsed, "changed": False}

    # 2. 写盘基线。canvas 存的是**解析原样**（不是归一化后的）。
    baseline: dict[str, Any] = {"filePath": file_path, "canvas": parsed}
    # `coldLoadPersistenceBaseline` 是**服务字段**：persistCanvas 在链内写盘时读它
    # 拿 systemMutationIntent（路径相同才取，否则视为无）。所以链必须把 baseline
    # 回写进调用方给的可变持有者——persist 回调（服务侧 persistCanvas 的等价物）
    # 从同一个持有者读，链内写盘发生在 finally 清理之前，字段里已有节点迁移那步
    # 回写的 intent（时序如此）。
    if baseline_holder is not None:
        baseline_holder["coldLoadPersistenceBaseline"] = baseline

    # 3-7. 读面五步。
    canvas = await normalize_canvas(position_canonicalization["canvas"], assets.get)
    before_node_id_migration = canvas
    canvas = normalize_canvas_file_node_ids(canvas, uuid)
    node_ids_migrated = canvas is not before_node_id_migration
    if node_ids_migrated:
        for index in range(len(before_node_id_migration["nodes"])):
            old_id = before_node_id_migration["nodes"][index].get("id")
            new_id = canvas["nodes"][index].get("id")
            if old_id and new_id and old_id != new_id:
                if hooks.record_node_id_alias is not None:
                    hooks.record_node_id_alias(old_id, new_id)
        migrated_node_ids = {node.get("id") for node in canvas["nodes"]}
        migrated_edge_ids = {edge.get("id") for edge in canvas["edges"]}
        baseline["systemMutationIntent"] = {
            "operationId": uuid(),
            "reason": NODE_ID_MIGRATION_REASON,
            "removedNodeIds": [
                node.get("id")
                for node in before_node_id_migration["nodes"]
                if node.get("id") not in migrated_node_ids
            ],
            "removedEdgeIds": [
                edge.get("id")
                for edge in before_node_id_migration["edges"]
                if edge.get("id") not in migrated_edge_ids
            ],
            "allowHighBlast": True,
        }

    project_asset_reference_repair = await repair_legacy_project_asset_references(
        canvas, assets=assets
    )
    canvas = project_asset_reference_repair["canvas"]

    text_identity_repair = await repair_legacy_duplicate_text_assets(canvas, assets)
    canvas = text_identity_repair["canvas"]
    if text_identity_repair["changed"]:
        try:
            await persist(canvas)
        except Exception as error:
            try:
                await text_identity_repair["rollbackCreatedAssets"]()
            except Exception as rollback_error:
                raise ExceptionGroup(
                    TEXT_REPAIR_PERSIST_ROLLBACK_MESSAGE, [error, rollback_error]
                ) from error
            raise

    legacy_plugin_storage = await migrate_legacy_plugin_storage(
        canvas,
        plugin_storage=plugin_storage,
        trusted=trusted,
        canvas_path=file_path,
        provenance="cold-load",
    )
    canvas = legacy_plugin_storage["canvas"]

    # 8. 生成闭环三步（E8 接线点；未接 = 跳过，形状不变）。
    if hooks.is_first_cold_load is not None:
        first_cold_load = hooks.is_first_cold_load(file_path)
    else:
        first_cold_load = True
    recovery: dict[str, list[Any]] = {
        "receiptOrphans": [],
        "refundRechecks": [],
        "legacyTerminalCandidates": [],
    }
    if hooks.expire_stale_placeholders is not None:
        canvas = await hooks.expire_stale_placeholders(canvas, first_cold_load, recovery)
    if hooks.sweep_stale_loading_slots_on_load is not None:
        canvas = await hooks.sweep_stale_loading_slots_on_load(
            canvas, recovery["receiptOrphans"]
        )
    if hooks.heal_deterministic_rejection_cards_on_load is not None:
        canvas = await hooks.heal_deterministic_rejection_cards_on_load(canvas)

    # 9. 尺寸清扫（读面；内部无条件-when-changed 写盘）。
    canvas = await sweep_node_sizes_on_load(canvas, assets_get=assets.get, persist=persist)

    # 10. 三条件写盘。
    if (
        node_ids_migrated
        or legacy_plugin_storage["changed"]
        or project_asset_reference_repair["changed"]
    ):
        await persist(canvas)

    # 11a. 资产变更广播（积压的资产变更在这里发出）。
    if project_asset_reference_repair["changed"]:
        for asset in project_asset_reference_repair["assets"]:
            if hooks.emit_asset_changed is None:
                continue
            payload: dict[str, Any] = {
                "id": asset["assetId"],
                "change": "created",
                "path": asset["path"],
            }
            if is_truthy(asset.get("assetInfo")):
                payload["asset"] = asset["assetInfo"]
            hooks.emit_asset_changed(payload)

    # 11b. 哈希书keeping。
    cold_load_wrote_canvas = (
        previous_cached_path == file_path and previous_last_persisted_hash is not None
    )
    if position_canonicalization["changed"] and not cold_load_wrote_canvas:
        last_persisted_hash = stable_canvas_hash(parsed)
    else:
        last_persisted_hash = stable_canvas_hash(canvas)

    # 11c. 尺寸清扫缓存闸。
    cached_canvas_swept_for_sizes = not has_default_sized_media_node(canvas)

    # 11d. E8 的广播收尾。前端渲染缓存失效在 Python 侧没有对应层——不适用。
    if first_cold_load and hooks.emit_pre_submit_retries is not None:
        hooks.emit_pre_submit_retries(canvas["nodes"])
    if hooks.mark_orphan_swept is not None:
        hooks.mark_orphan_swept(file_path)
    if hooks.emit_receipt_orphans is not None:
        hooks.emit_receipt_orphans(recovery["receiptOrphans"])
    if hooks.emit_refund_rechecks is not None:
        hooks.emit_refund_rechecks(recovery["refundRechecks"])
    if hooks.emit_legacy_terminal_recheck is not None:
        for candidate in recovery["legacyTerminalCandidates"]:
            hooks.emit_legacy_terminal_recheck(candidate)

    return ColdLoadResult(
        canvas=canvas,
        baseline=baseline,
        last_persisted_hash=last_persisted_hash,
        cached_canvas_swept_for_sizes=cached_canvas_swept_for_sizes,
    )
