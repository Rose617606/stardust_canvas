"""第二道闸：删除必须按 id 举证。

Why: 可信计数本身永远不是授权。
计数永远不算授权；只有按 id 的举证才算。

裁决只区分"是否 renderer"：`internal` 与 `mcp` 在护栏里走同一条路径，
第三个值只作溯源用，不得据此新增分支。
"""

from collections.abc import Mapping
from dataclasses import dataclass
import logging
from typing import Any, Literal

from .constants import (
    ERROR_STATUSES,
    GUARDED_GENERATION_DATA_KEYS,
    GUARDED_GENERATION_STATUSES,
    HIGH_BLAST_SYSTEM_REASON_ALLOWLIST,
    SERVER_OWNER_ASSET_DATA_KEYS,
    SERVER_OWNER_DATA_KEYS,
    SERVER_OWNER_NODE_KEYS,
    SHRINK_GUARD_MIN_NODES,
    SHRINK_GUARD_RATIO,
)
from .errors import DestructiveRejectReason
from .models import (
    CanvasFile,
    DeletionIntent,
    SystemMutationIntent,
    WriteSource,
)
from .value_semantics import trim_text

logger = logging.getLogger(__name__)

# 举证的线上字段名。只用于诊断（日志里指名是哪一份举证），不是护栏的阈值——
# 阈值一律在 constants.py。
_DELETION_INTENT_FIELD = "deletionIntent"
_SYSTEM_MUTATION_INTENT_FIELD = "systemMutationIntent"


@dataclass(frozen=True)
class DestructiveDecision:
    """第二道闸的裁决。

    `requires_backup` 为真只出现在"举证齐全 + 命中 suspicious + 已确认"这一种情形：
    覆盖前必须先留恢复点。
    """

    kind: Literal["allow", "reject"]
    requires_backup: bool = False
    reason: DestructiveRejectReason | None = None
    missing_node_ids: tuple[str, ...] = ()
    missing_edge_ids: tuple[str, ...] = ()


def is_suspicious_shrink(current_count: int, incoming_count: int) -> bool:
    """当前数量达到门槛、且入站少于当前的一半时才算可疑。

    恰好跌到一半不算：边界用严格小于。
    """
    if current_count < SHRINK_GUARD_MIN_NODES:
        return False
    return incoming_count < current_count * SHRINK_GUARD_RATIO


# ── 防御性读取 ──────────────────────────────────────────────────
# Why: 入站画布来自 json.loads（Task 8 的边界不经 pydantic 兜形状），磁盘侧可能是
# 手改过的文件。本模块的契约是"返回裁决"，抛 KeyError / TypeError / ValueError
# 会把一次 409 退化成 500——第一道闸已经为此补过一层容器形状闸。
# （对照：上游入口有 schema 兜住画布形状。）


def _raw_entries(canvas: Any, field: str) -> list[Any] | None:
    """取出 canvas[field] 原始数组；读不出来返回 None。

    None 表示"这个容器不可读"，调用方一律按拒绝处理——**不能**当成空数组：
    "读不出来"同样不是"没有删除"的授权。
    """
    if not isinstance(canvas, dict):
        return None
    entries = canvas.get(field)
    if not isinstance(entries, list):
        return None
    return entries


def _dict_entries(entries: list[Any]) -> list[dict[str, Any]]:
    """只保留对象元素。非对象元素没有 id，进不了按 id 的比对。"""
    return [entry for entry in entries if isinstance(entry, dict)]


def _entry_id(entry: dict[str, Any]) -> str | None:
    """元素的可用 id：非空字符串才算（与第一道闸 `_node_id` 同口径）。"""
    entry_id = entry.get("id")
    if isinstance(entry_id, str) and entry_id != "":
        return entry_id
    return None


def _ids_in_order(entries: list[dict[str, Any]]) -> list[str]:
    """按文件顺序取出可用 id 并去重。

    Why 不用 set 迭代：字符串集合的迭代顺序随进程哈希种子变化，同一份画布
    两次给出不同的 missing ids 顺序，日志 / 报错就不可复现了。判据同样按文件顺序。

    没有可用 id 的元素在这里被跳过（举证就是一组 id，它无法被任何举证指名）。
    这是已知的残留缺口：磁盘侧的这类元素来自手改或历史版本文件，第一道闸禁止
    把它写回盘。不做 delete-by-count 兜底——计数不是授权。
    """
    seen: set[str] = set()
    ordered: list[str] = []
    for entry in entries:
        entry_id = _entry_id(entry)
        if entry_id is None or entry_id in seen:
            continue
        seen.add(entry_id)
        ordered.append(entry_id)
    return ordered


# ── 举证解析 ────────────────────────────────────────────────────


def _optional_id_list(raw: Mapping[str, Any], key: str) -> list[str] | None:
    """可选的 id 数组字段：缺键 / null 视为空数组；形状不对返回 None（举证作废）。

    Why: 不校验的话，字符串 `"e1"` 会被 `set.update` 拆成 {"e", "1"}——凭空
    多出两份授权；`[["e"]]` 这种嵌套数组则直接抛 TypeError(unhashable)。
    """
    # Why 必须区分"缺键"与"显式 null"：判据只把**缺键**当"没给"；`null` 不是
    # 数组，于是**整条举证作废**。若把 `raw.get(key)` 的 None 一并当成"没给"，
    # 于是 `removedEdgeIds: null` 被收下——方向是放宽，是 fail-open。
    if key not in raw:
        return []
    value = raw[key]
    if value is None:
        return None
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        return None
    return value


# 日志里值的收敛边界：只为"大致是什么"，不是护栏阈值——阈值一律在 constants.py。
# 容器只展开前几项、深度封顶（repr 自己也是递归的）。
_BRIEF_MAX_ITEMS = 3
_BRIEF_MAX_DEPTH = 3


def _brief(value: Any, limit: int = 40, depth: int = _BRIEF_MAX_DEPTH) -> str:
    """截断后的 repr，供日志使用——**先在输入侧收敛，再格式化**。

    Why: 举证来自请求体（上限 16MB）。`repr(value)[:limit]` 会把 16MB 的字符串 /
    结构先整体物化成一份表示再切掉：日志行是短了，分配与耗时没短——而且
    `_brief(...)` 是求值在参数位置上的，无论那条 warning 发不发都要先付这笔钱。
    所以字符串先切片、容器只展开前几项、深度封顶。
    """
    if isinstance(value, str):
        return repr(value if len(value) <= limit else value[:limit] + "…")
    if depth <= 0:
        # 嵌套过深只报类型：repr 在深结构上同样会递归爆栈。
        return type(value).__name__
    if isinstance(value, (list, tuple)):
        items = ", ".join(_brief(item, limit, depth - 1) for item in value[:_BRIEF_MAX_ITEMS])
        return f"[{items}{', …' if len(value) > _BRIEF_MAX_ITEMS else ''}]"
    if isinstance(value, dict):
        pairs = ", ".join(
            f"{_brief(key, limit, depth - 1)}: {_brief(value[key], limit, depth - 1)}"
            for key in list(value)[:_BRIEF_MAX_ITEMS]
        )
        return f"{{{pairs}{', …' if len(value) > _BRIEF_MAX_ITEMS else ''}}}"
    try:
        text = repr(value)
    except Exception as error:
        # Why: 极端标量（如超大 int）的十进制转换本身就抛 ValueError（CPython 的
        # int_max_str_digits 上限）——日志路径不许把这种输入升级成异常（就是 500）。
        return f"<unrepresentable {type(value).__name__}: {type(error).__name__}>"
    return text if len(text) <= limit else text[:limit] + "…"


def _log_discarded_evidence(field: str, condition: str) -> None:
    """举证被丢弃时记一条 warning，指名是哪条验收条件不满足。

    Why: 丢弃不改裁决（不满足条件就丢弃），但**不能不留痕**——
    "没提交举证"与"提交了但形状不合格被丢弃"对调用方是两种完全不同的修法，
    而两者当前都只表现为 missing_deletion_evidence。只记一句"举证被丢弃"
    回答不了这个问题，所以按验收条件分开记。
    """
    logger.warning(
        "canvas %s discarded: %s; the save is judged as having no deletion evidence",
        field,
        condition,
    )


def _common_evidence_shape(raw: Any, field: str) -> dict[str, Any] | None:
    """两种举证共有的形状判定，不满足返回 None 并记一条 warning。

    Why 抽成一处：两端各自维护一份时口径会漂——早先一版就对渲染端校验了
    removedNodeIds 的元素类型、对内部写者只校验了"是数组"，于是同一种坏形状
    在渲染端被拒、在内部写者那侧抛 TypeError 变 500（变异探针 M14）。
    共有的部分只写一遍，漂移就不会再发生（日志同理，只在这一处记）。
    """
    # Why: 没提交举证不是坏事——多数保存本来就没有删除，不记日志（否则每次
    # 无删除的保存都会刷一条 warning，真正的坏举证就被埋掉了）。
    if raw is None:
        return None
    if not isinstance(raw, dict):
        _log_discarded_evidence(field, f"it is not an object but {_brief(raw)}")
        return None
    operation_id = raw.get("operationId")
    # Why 判 `trim_text(...) == ""` 而不是 `strip() == ""` 或 `== ""`：判据要求
    # operationId 去两端空白后非空——`"   "` **不算**有 operationId，举证作废；
    # 只挡空串时，三个空格就会被当成有效举证收下。
    #
    # Why 必须是 `trim_text` 而不是 `strip`（本闸门口径最重的一格）：两者去掉的
    # 字符集**双向不同**，而这里判的就是"有没有举证"这个开关——
    # `operationId="\ufeff"`（纯 BOM）在判据下 trim 成空 → 举证作废 → 保存被拦；
    # 照 `strip()` 走则非空 → 举证被收下 → **一次本该拦下的带删除保存被放行**。
    # 反向的 `"\u0085"`（NEL）判据当真字符、我们会误吞。
    if not isinstance(operation_id, str) or trim_text(operation_id) == "":
        _log_discarded_evidence(
            field, f"operationId is missing or not a non-empty string but {_brief(operation_id)}"
        )
        return None
    removed_nodes = raw.get("removedNodeIds")
    if not isinstance(removed_nodes, list) or not all(
        isinstance(item, str) for item in removed_nodes
    ):
        _log_discarded_evidence(
            field, f"removedNodeIds is not an array of strings but {_brief(removed_nodes)}"
        )
        return None
    if _optional_id_list(raw, "removedEdgeIds") is None:
        _log_discarded_evidence(
            field,
            f"removedEdgeIds is neither absent nor an array of strings but {_brief(raw.get('removedEdgeIds'))}",
        )
        return None
    return raw


def _parse_deletion_intent(raw: Any) -> DeletionIntent | None:
    """deletionIntent 只在条件全满足时被接受，否则丢弃。

    丢弃不改裁决（等同没有举证），但会在 `_common_evidence_shape` 那一处留下
    一条指名原因的 warning。
    """
    evidence = _common_evidence_shape(raw, _DELETION_INTENT_FIELD)
    if evidence is None:
        return None
    # version：只认"**缺键**"或恰好等于 1。
    # Why 必须按"键在不在"判，不能用 `is not None`：Python 的 `.get()` 把"缺键"与
    # "显式 null"都回成 None，若拿 `.get()` 判就会把 `version: null` 当成"没给"放行；判据会
    # 因为 `null` 不等于缺键而**整条作废**。两者在历史行为里分得清清楚楚，
    # 到了 Python 被合并成一个值——这是本项目第二次踩"缺失 ≠ null"。
    if "version" in evidence and evidence["version"] != 1:
        _log_discarded_evidence(
            _DELETION_INTENT_FIELD, f"version must be absent or 1 but is {_brief(evidence['version'])}"
        )
        return None
    # highBlastConfirmed：缺键或布尔值。
    # Why 必须用 isinstance 而不是真值：Python 里 `1 == True`，`in (True, False)` 之类
    # 的值比较会把 1 放进来；判据只认布尔（`1` / `"yes"` 一律挡掉），
    # 而那三种形状会让**整条举证作废**（不只是二次确认不成立）。
    if "highBlastConfirmed" in evidence and not isinstance(
        evidence["highBlastConfirmed"], bool
    ):
        _log_discarded_evidence(
            _DELETION_INTENT_FIELD,
            f"highBlastConfirmed must be absent or a boolean but is {_brief(evidence['highBlastConfirmed'])}",
        )
        return None
    return evidence  # type: ignore[return-value]


def _parse_system_mutation_intent(raw: Any) -> SystemMutationIntent | None:
    """systemMutationIntent 同判据：任一条件不满足就丢弃（并记一条指名原因的 warning）。"""
    # 这里**不再校验 reason**，是有意的：
    #
    # Why：`HIGH_BLAST_SYSTEM_REASON_ALLOWLIST` 全库**只有一处**使用——
    # reason 白名单只在二次确认分支用：它回答"这个理由够不够免掉二次确认"，
    # **不是**"这份举证算不算数"。把清单提升成通用准入条件，会让内部写者的
    # 默认 reason 每次都被拒；清单只在 `_high_blast_confirmed` 里读。
    return _common_evidence_shape(raw, _SYSTEM_MUTATION_INTENT_FIELD)  # type: ignore[return-value]


# ── 核心裁决 ────────────────────────────────────────────────────


@dataclass(frozen=True)
class _EvidenceGrant:
    """两份删除举证合并后的授权集与原始映射。"""

    deletion: DeletionIntent | None
    system: SystemMutationIntent | None
    node_ids: frozenset[str]
    edge_ids: frozenset[str]

    @property
    def accepted(self) -> bool:
        return self.deletion is not None or self.system is not None


def _collect_evidence_grant(
    deletion_intent: dict[str, Any] | None,
    system_mutation_intent: dict[str, Any] | None,
    *,
    is_renderer_save: bool,
) -> _EvidenceGrant:
    """解析两份举证并取授权 id 的并集。"""
    deletion = _parse_deletion_intent(deletion_intent) if is_renderer_save else None
    system = _parse_system_mutation_intent(system_mutation_intent)
    node_ids: set[str] = set()
    edge_ids: set[str] = set()
    for evidence in (deletion, system):
        if evidence is None:
            continue
        node_ids.update(evidence.get("removedNodeIds") or [])
        edge_ids.update(_optional_id_list(evidence, "removedEdgeIds") or [])
    return _EvidenceGrant(
        deletion=deletion,
        system=system,
        node_ids=frozenset(node_ids),
        edge_ids=frozenset(edge_ids),
    )


def _read_guard_containers(
    disk: CanvasFile, incoming: CanvasFile
) -> tuple[list[Any], list[Any], list[Any], list[Any]] | None:
    """同时读出四张容器；任一读不出回 None（调用方按拒绝处理）。"""
    disk_nodes = _raw_entries(disk, "nodes")
    disk_edges = _raw_entries(disk, "edges")
    incoming_nodes = _raw_entries(incoming, "nodes")
    incoming_edges = _raw_entries(incoming, "edges")
    if (
        disk_nodes is None
        or disk_edges is None
        or incoming_nodes is None
        or incoming_edges is None
    ):
        return None
    return disk_nodes, disk_edges, incoming_nodes, incoming_edges


def _missing_ids(disk_ids: list[str], incoming_ids: set[str]) -> tuple[str, ...]:
    """按磁盘文件顺序列出消失的 id。"""
    return tuple(entry_id for entry_id in disk_ids if entry_id not in incoming_ids)


def _all_nodes_authorized(missing_node_ids: tuple[str, ...], grant: _EvidenceGrant) -> bool:
    return grant.accepted and all(
        node_id in grant.node_ids for node_id in missing_node_ids
    )


def _index_edges_by_id(disk_edges: list[Any]) -> dict[str, dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    for edge in _dict_entries(disk_edges):
        edge_id = _entry_id(edge)
        if edge_id is not None:
            by_id.setdefault(edge_id, edge)
    return by_id


def _edge_is_authorized(
    edge_id: str,
    *,
    intended_edge_ids: frozenset[str],
    disk_edge_by_id: dict[str, dict[str, Any]],
    removed_node_ids: set[str],
) -> bool:
    if edge_id in intended_edge_ids:
        return True
    edge = disk_edge_by_id.get(edge_id)
    if edge is None:
        return False
    source_id = edge.get("source")
    target_id = edge.get("target")
    return (isinstance(source_id, str) and source_id in removed_node_ids) or (
        isinstance(target_id, str) and target_id in removed_node_ids
    )


def _all_edges_authorized(
    missing_edge_ids: tuple[str, ...],
    *,
    grant: _EvidenceGrant,
    disk_edges: list[Any],
    removed_node_ids: set[str],
) -> bool:
    if not grant.accepted:
        return False
    disk_edge_by_id = _index_edges_by_id(disk_edges)
    return all(
        _edge_is_authorized(
            edge_id,
            intended_edge_ids=grant.edge_ids,
            disk_edge_by_id=disk_edge_by_id,
            removed_node_ids=removed_node_ids,
        )
        for edge_id in missing_edge_ids
    )


def _is_suspicious_pair(
    disk_node_count: int,
    incoming_node_count: int,
    disk_edge_count: int,
    incoming_edge_count: int,
) -> bool:
    return is_suspicious_shrink(disk_node_count, incoming_node_count) or (
        is_suspicious_shrink(disk_edge_count, incoming_edge_count)
    )


def _high_blast_confirmed(grant: _EvidenceGrant, *, is_renderer_save: bool) -> bool:
    """疑似大删是否需要且已获得显式二次确认。"""
    renderer_confirmed = (
        grant.deletion is not None
        and grant.deletion.get("highBlastConfirmed") is True
    )
    system_reason = grant.system.get("reason") if grant.system is not None else None
    system_confirmed = (
        grant.system is not None
        and grant.system.get("allowHighBlast") is True
        and system_reason is not None
        and system_reason in HIGH_BLAST_SYSTEM_REASON_ALLOWLIST
    )
    if is_renderer_save:
        return renderer_confirmed or system_confirmed
    return system_confirmed


def decide_destructive_write(
    *,
    disk: CanvasFile,
    incoming: CanvasFile,
    source: WriteSource,
    deletion_intent: dict[str, Any] | None = None,
    system_mutation_intent: dict[str, Any] | None = None,
) -> DestructiveDecision:
    """放行 / 拒绝这次保存，并说明是否要求先留恢复点。

    容器形状读不出来时借 `missing_deletion_evidence` 拒绝：拿不准必须偏向拒绝；
    调用方把它映射成响应体时，别把这条 reason 当成"客户端没交举证"直出。
    """
    containers = _read_guard_containers(disk, incoming)
    if containers is None:
        return DestructiveDecision(kind="reject", reason="missing_deletion_evidence")
    disk_nodes, disk_edges, incoming_nodes, incoming_edges = containers

    disk_node_ids = _ids_in_order(_dict_entries(disk_nodes))
    disk_edge_ids = _ids_in_order(_dict_entries(disk_edges))
    incoming_node_id_set = set(_ids_in_order(_dict_entries(incoming_nodes)))
    incoming_edge_id_set = set(_ids_in_order(_dict_entries(incoming_edges)))

    missing_node_ids = _missing_ids(disk_node_ids, incoming_node_id_set)
    missing_edge_ids = _missing_ids(disk_edge_ids, incoming_edge_id_set)
    if not missing_node_ids and not missing_edge_ids:
        return DestructiveDecision(kind="allow", requires_backup=False)

    is_renderer_save = source == "renderer"
    grant = _collect_evidence_grant(
        deletion_intent,
        system_mutation_intent,
        is_renderer_save=is_renderer_save,
    )
    removed_node_ids = set(missing_node_ids)
    nodes_authorized = _all_nodes_authorized(missing_node_ids, grant)
    edges_authorized = _all_edges_authorized(
        missing_edge_ids,
        grant=grant,
        disk_edges=disk_edges,
        removed_node_ids=removed_node_ids,
    )
    if not nodes_authorized or not edges_authorized:
        return DestructiveDecision(
            kind="reject",
            reason="missing_deletion_evidence",
            missing_node_ids=missing_node_ids,
            missing_edge_ids=missing_edge_ids,
        )

    if not _is_suspicious_pair(
        len(disk_nodes),
        len(incoming_nodes),
        len(disk_edges),
        len(incoming_edges),
    ):
        return DestructiveDecision(kind="allow", requires_backup=False)

    if not _high_blast_confirmed(grant, is_renderer_save=is_renderer_save):
        return DestructiveDecision(
            kind="reject",
            reason="high_blast_confirmation_required",
            missing_node_ids=missing_node_ids,
            missing_edge_ids=missing_edge_ids,
        )
    return DestructiveDecision(kind="allow", requires_backup=True)


# ── 服务端拥有字段 ──────────────────────────────────────────────
# Why: 服务端拥有字段（生成 attempt / 云任务 id / 退款状态）的权威在磁盘，
# 渲染端的旧快照不能把它们回滚掉。取值一律来自 constants.py——本文件不定义常量。
_ALWAYS_SERVER_OWNED: tuple[str, ...] = SERVER_OWNER_DATA_KEYS
_ERROR_LOCKED: tuple[str, ...] = SERVER_OWNER_DATA_KEYS + GUARDED_GENERATION_DATA_KEYS


def _read_data(raw: Any) -> dict[str, Any] | None:
    """节点的 data 字段：缺键 / null 视为空对象；不是对象返回 None（不可读）。"""
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    return None


def _has_non_empty_asset_id(node: Mapping[str, Any]) -> bool:
    """节点顶层是否挂着非空 `assetId`（资产绑定的唯一权威位置）。"""
    asset_id = node.get("assetId")
    return isinstance(asset_id, str) and asset_id != ""


def _is_guarded_status_node(node: dict[str, Any]) -> bool:
    """要不要启用第二档锁定——判据是**这个节点的 status 在不在四态里**。

    Why 判据取**磁盘那份**：`GUARDED_GENERATION_STATUSES.has(existingData.status)`
    里的 `existingData` 是磁盘节点的 data。拿入站那份去判，渲染端只要把 status
    改成一个不在四态里的值，就能绕过第二档锁定回滚服务端字段。

    Why 是四态而不是三态：这里用 `GUARDED_GENERATION_STATUSES`（含 `queue_paused`），
    **不是** `ERROR_STATUSES`。排队暂停不是"出错"，但它同样是在途生成——漏掉它，
    排队中的节点会被渲染端的旧快照覆写。
    """
    data = _read_data(node.get("data"))
    if data is None:
        return False
    return data.get("status") in GUARDED_GENERATION_STATUSES


def _index_nodes_by_id(entries: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """按文件顺序建 id→节点索引；同 id 取第一份。"""
    by_id: dict[str, dict[str, Any]] = {}
    for node in entries:
        node_id = _entry_id(node)
        if node_id is not None:
            by_id.setdefault(node_id, node)
    return by_id


def _copy_or_drop(
    target: dict[str, Any], source: Mapping[str, Any], keys: tuple[str, ...]
) -> None:
    """磁盘有就抄回权威值，没有就从目标删掉（不许凭空长出来）。"""
    for key in keys:
        if key in source:
            target[key] = source[key]
        else:
            target.pop(key, None)


def _sanitize_owned_node(
    node: dict[str, Any],
    disk_node: dict[str, Any],
    incoming_data: dict[str, Any],
    disk_data: dict[str, Any],
) -> dict[str, Any]:
    """清一个节点的服务端拥有字段，返回新节点对象。"""
    stale_empty_card = _has_non_empty_asset_id(disk_node) and not _has_non_empty_asset_id(
        node
    )
    locked = _ERROR_LOCKED if _is_guarded_status_node(disk_node) else _ALWAYS_SERVER_OWNED
    if stale_empty_card:
        locked = (*locked, *SERVER_OWNER_ASSET_DATA_KEYS)
    data = dict(incoming_data)
    _copy_or_drop(data, disk_data, locked)
    updated = dict(node)
    if stale_empty_card:
        _copy_or_drop(updated, disk_node, SERVER_OWNER_NODE_KEYS)
    if data:
        updated["data"] = data
    else:
        updated.pop("data", None)
    return updated


def sanitize_server_owner_data(incoming: CanvasFile, disk: CanvasFile) -> CanvasFile:
    """把入站画布里的服务端拥有字段改回磁盘的权威值；返回一份新画布。

    入站 nodes 读不出来时原样返回：不能抛异常，也不能返回一份"看起来正常"的空画布
    ——那会把形状问题从第一道闸眼前抹掉。
    """
    incoming_entries = _raw_entries(incoming, "nodes")
    if incoming_entries is None:
        return incoming

    disk_entries = _raw_entries(disk, "nodes")
    disk_by_id = (
        _index_nodes_by_id(_dict_entries(disk_entries))
        if disk_entries is not None
        else {}
    )

    new_nodes: list[Any] = []
    for node in incoming_entries:
        if not isinstance(node, dict):
            # 非对象元素原样保留，交给第一道闸报形状错误。
            new_nodes.append(node)
            continue

        node_id = _entry_id(node)
        disk_node = disk_by_id.get(node_id) if node_id is not None else None
        disk_node = disk_node if disk_node is not None else {}

        incoming_data = _read_data(node.get("data"))
        disk_data = _read_data(disk_node.get("data"))
        if incoming_data is None or disk_data is None:
            new_nodes.append(node)
            continue

        new_nodes.append(
            _sanitize_owned_node(node, disk_node, incoming_data, disk_data)
        )

    out: dict[str, Any] = dict(incoming)
    out["nodes"] = new_nodes
    return out  # type: ignore[return-value]
