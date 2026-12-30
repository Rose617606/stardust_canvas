"""读面：列表、搜索、批量详情。

三个入口共用一个形状：**取画布 + 取资产表 → 建索引 → 产出摘要**。
`count` 一律是**过滤后的总数**（不是这一页的条数），所以调用方靠 `count > len(...)`
就能判断"还有更多"。

本模块是服务层；HTTP 路由是薄薄一层包装，另开一步。
"""

from pathlib import Path
from typing import Any, Mapping, Sequence

from .constants import DEFAULT_PAGE_LIMIT, SEARCH_DEFAULT_FIELDS
from .models import CanvasFile, CanvasNode
from .node_views import (
    NodeDetailDeps,
    build_node_summary,
    compose_node_detail,
    join_workspace_path,
    js_sort_key_for_node_id,
    read_text_file,
)
from .protocol import resolve_asset_id_from_node, resolve_file_node_data_identity
from .value_semantics import trim_text, is_truthy

# `matchedField` 的三个取值。**顺序即优先级**：一个节点同时命中名字与提示词时，
# 报的是"名字"（用的是 `elif`，不是两个独立判断）。
MATCHED_FIELD_NAME = "name"
MATCHED_FIELD_PROMPT = "prompt"
MATCHED_FIELD_TEXT_CONTENT = "textContent"

# 搜索默认只搜这两个域。`textContent` 要读盘，**必须显式点名**才启用。
_DEFAULT_SEARCH_FIELDS: tuple[str, ...] = SEARCH_DEFAULT_FIELDS


def _page_bounds(limit: int | None, offset: int | None, total: int) -> tuple[int, int]:
    """把 `limit` / `offset` 收敛成分页边界。

    Why `offset` 要夹到 ≥ 0：负偏移在 `slice` 里会从尾部数起——传 -1 得到的是
    最后一条，而不是"从头"。静默给出另一批数据比报错更坏。

    Why `limit <= 0` 表示"全要"而不是"不要"：`limit > 0` 时取 `offset + limit`，
    否则取全量。把 0 当"零条"会让一个不带 limit 的调用拿到空列表。
    """
    start = max(0, offset if offset is not None else 0)
    effective = limit if limit is not None else DEFAULT_PAGE_LIMIT
    end = start + effective if effective > 0 else total
    return start, end


def list_node_summaries(
    canvas: CanvasFile,
    asset_by_id: Mapping[str, Mapping[str, Any]],
    *,
    node_type: str | None = None,
    limit: int | None = None,
    offset: int | None = None,
) -> dict[str, Any]:
    """节点摘要列表。`{count, nodes}`。

    **`count` 是过滤后的总数**，不是这一页的条数——先算 `total` 再切片。

    Why `type` 走 `is_truthy` 而不是 `is not None`：这是 **JS 真值判**——`""` 等于
    "没给这个筛选"，**不是**"筛一个空类型"（那会让 `count` 归 0、`nodes` 空）。
    同一次调用里喂给资产表的那一路也是真值判（`filter.type` 为真才按 type 建索引），
    两边必须同一个判据（`service.node_summary_asset_index` 用的就是 `is_truthy`）。
    """
    nodes: Sequence[CanvasNode] = canvas["nodes"]
    if is_truthy(node_type):
        nodes = [node for node in nodes if node.get("type") == node_type]
    total = len(nodes)
    start, end = _page_bounds(limit, offset, total)
    return {
        "count": total,
        "nodes": [build_node_summary(node, asset_by_id) for node in nodes[start:end]],
    }


def summarize_nodes_by_ids(
    canvas: CanvasFile,
    asset_by_id: Mapping[str, Mapping[str, Any]],
    node_ids: Sequence[str],
) -> dict[str, Any]:
    """按 id 批量取摘要；**画布上没有的 id 直接跳过**。

    Why 还回一个 `presentIds`：调用方（agent）拿它就知道自己点名的哪些节点其实不在，
    不用去比对两个列表。**顺序跟随入参**，不是画布序。
    """
    if not node_ids:
        return {"presentIds": [], "summaries": []}
    by_id = {node.get("id"): node for node in canvas["nodes"]}
    present_ids: list[str] = []
    summaries: list[dict[str, Any]] = []
    for node_id in node_ids:
        node = by_id.get(node_id)
        if node is None:
            continue
        present_ids.append(node_id)
        summaries.append(build_node_summary(node, asset_by_id))
    return {"presentIds": present_ids, "summaries": summaries}


def get_node_details(
    canvas: CanvasFile,
    node_ids: Sequence[str],
    *,
    deps: NodeDetailDeps,
) -> dict[str, Any]:
    """批量节点详情。`{nodes, missing}`。

    三处要点：

    1. **入参先去重、保留首次出现的顺序**（去重容器 + 顺序列表）。
       不去重的话同一个节点问两遍就会回两份详情，白花 token。
    2. **入/出边一次性建两张索引**（按 target、按 source），不是每个节点扫一遍边表。
    3. **只有 present 里出现 group 才建组成员索引**——一个全是图片的画布
       不必付这个构建成本。
    """
    if not node_ids:
        return {"nodes": [], "missing": []}
    unique: list[str] = []
    seen: set[str] = set()
    for node_id in node_ids:
        if node_id not in seen:
            seen.add(node_id)
            unique.append(node_id)

    by_id = {node.get("id"): node for node in canvas["nodes"]}
    edges_by_target: dict[str, list[dict[str, Any]]] = {}
    edges_by_source: dict[str, list[dict[str, Any]]] = {}
    for edge in canvas["edges"]:
        edges_by_target.setdefault(edge.get("target"), []).append(edge)
        edges_by_source.setdefault(edge.get("source"), []).append(edge)

    present: list[CanvasNode] = []
    missing: list[str] = []
    for node_id in unique:
        node = by_id.get(node_id)
        if node is not None:
            present.append(node)
        else:
            missing.append(node_id)

    if any(node.get("type") == "group" for node in present) and not deps.group_child_ids_by_parent:
        deps.group_child_ids_by_parent = build_group_child_ids_by_parent(canvas)
        deps.canvas_nodes = canvas["nodes"]

    details = [
        compose_node_detail(
            node,
            incoming=edges_by_target.get(node.get("id"), []),
            outgoing=edges_by_source.get(node.get("id"), []),
            deps=deps,
        )
        for node in present
    ]
    return {"nodes": details, "missing": missing}


def search_nodes(
    canvas: CanvasFile,
    asset_by_id: Mapping[str, Mapping[str, Any]],
    *,
    query: str,
    node_type: str | None = None,
    fields: Sequence[str] | None = None,
    limit: int | None = None,
    offset: int | None = None,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """节点搜索。`{count, matches}`。

    判据：

    - **空查询直接回空**（trim 之后）——不是"回全部"。搜索框没输入时给全部，
      对一份 token 敏感的接口是灾难。
    - 匹配是**子串 + 大小写不敏感**（两侧都转小写再比）。
    - `name` 域查**三处**：资产名、文件身份名、插件 id。
    - **`name` 与 `prompt` 是 `elif`，不是两个独立判断**——同时命中时报 `"name"`。
    - `textContent` 域要**读文件**，所以分两趟：先算同步命中，再解析内容命中；
      结果顺序是"名字/提示词命中在前，内容命中在后"。
    - `count` 是**命中总数**，切片在最后。
    """
    # Why trim_text：查询串 `?query=\ufeff`
    # 历史上 trim 后为空、直接回 `{count:0}`；`strip()` 去不掉 BOM → 拿着它去搜
    # → **会返回旧行为不会给出的结果**。反方向 `?query=\u0085`：
    # `strip()` 去掉它而 `trim()` 不去，会误判成空查询。
    needle = trim_text(query).lower()
    if needle == "":
        return {"count": 0, "matches": []}
    active_fields = list(fields) if fields else list(_DEFAULT_SEARCH_FIELDS)
    want_name = MATCHED_FIELD_NAME in active_fields
    want_prompt = MATCHED_FIELD_PROMPT in active_fields
    want_text = MATCHED_FIELD_TEXT_CONTENT in active_fields

    candidates = canvas["nodes"]
    # 同 `list_node_summaries`：`node_type` 走真值判，`""` 等于没给。
    # 喂资产表的那一路也是真值判——两处必须同一个判据。
    if is_truthy(node_type):
        candidates = [node for node in candidates if node.get("type") == node_type]

    sync_hits: list[tuple[CanvasNode, str]] = []
    text_candidates: list[tuple[CanvasNode, Mapping[str, Any]]] = []
    for node in candidates:
        asset_id = resolve_asset_id_from_node(node)
        asset = asset_by_id.get(asset_id) if asset_id else None
        identity = resolve_file_node_data_identity(node)

        matched: str | None = None
        if want_name and _any_contains(
            needle,
            _lower(asset.get("name") if isinstance(asset, Mapping) else None),
            _lower(identity.get("name")),
            _lower(identity.get("pluginId")),
        ):
            matched = MATCHED_FIELD_NAME
        elif want_prompt:
            metadata = asset.get("metadata") if isinstance(asset, Mapping) else None
            if isinstance(metadata, Mapping) and _any_contains(
                needle, _lower(metadata.get("prompt")), _lower(metadata.get("description"))
            ):
                matched = MATCHED_FIELD_PROMPT

        if matched is not None:
            sync_hits.append((node, matched))
            continue
        if want_text and node.get("type") == "text" and asset is not None:
            text_candidates.append((node, asset))

    text_hits: list[CanvasNode] = []
    for node, asset in text_candidates:
        asset_path = asset.get("path")
        if not isinstance(asset_path, str) or base_dir is None:
            continue
        try:
            content = read_text_file(join_workspace_path(Path(base_dir), asset_path))
        except OSError:
            # 读不到就是没命中：吞掉 OSError，不抛。
            continue
        if needle in content.lower():
            text_hits.append(node)

    matches: list[dict[str, Any]] = [
        {**build_node_summary(node, asset_by_id), "matchedField": field}
        for node, field in sync_hits
    ]
    matches.extend(
        {**build_node_summary(node, asset_by_id), "matchedField": MATCHED_FIELD_TEXT_CONTENT}
        for node in text_hits
    )

    total = len(matches)
    start, end = _page_bounds(limit, offset, total)
    return {"count": total, "matches": matches[start:end]}


def _lower(value: Any) -> str | None:
    return value.lower() if isinstance(value, str) else None


def _any_contains(needle: str, *haystacks: str | None) -> bool:
    return any(haystack is not None and needle in haystack for haystack in haystacks)


def count_canvas_nodes_for_assets(canvas: CanvasFile, asset_ids: Sequence[str]) -> int:
    """画布上有**多少个节点**指着这几个资产。

    取值规则：先看节点的 `assetId`；只有它是 `null` / `undefined` 时才回落到
    `data.assetId`（且该值必须是字符串）。`??` 只对这两者短路——`""` 与 `0` 都停在
    上一级，不会回落。最后按 JS 真值把关：空串不算，命中目标集合才 +1。

    **数的是节点不是资产**：两个节点指着同一个资产就算 2（这是"画布上会动到几处"
    那个量，`GET tags/:id/impact` 的 `nodeCount` 正是拿它给用户看"删了会影响几个地方"）。

    ⚠️ **它不是 `protocol.resolve_asset_id_from_node`**，两处差别都承重：

    | | 这一条 | `resolve_asset_id_from_node` |
    |---|---|---|
    | 第三级（从节点 id 反解） | **没有** | 有 |
    | `data.assetId` 的非空闸 | **没有**（靠末尾的 JS 真值校验） | `length > 0` |

    拿那个函数顶替它，一个 `id === assetId` 形状的节点（资产对应节点）
    会**凭空被数进来**——而它从来没在画布上指过这个资产。

    空表早退**不在这一层**：它在调用方（`server/app.py` 的
    `_count_canvas_nodes_for_assets`），连画布都不读；这里的空表自然回 0。
    """
    if not asset_ids:
        return 0
    targets = set(asset_ids)
    total = 0
    for node in canvas.get("nodes", []):
        if not isinstance(node, Mapping):
            continue
        asset_id = node.get("assetId")
        if asset_id is None:
            # `??` 只对 `null` / `undefined` 短路——`""` 与 `0` 都停在上一级。
            data = node.get("data")
            data_asset_id = data.get("assetId") if isinstance(data, Mapping) else None
            asset_id = data_asset_id if isinstance(data_asset_id, str) else None
        # 末尾按 JS 真值把关：空串不算。
        if isinstance(asset_id, str) and asset_id != "" and asset_id in targets:
            total += 1
    return total


def build_group_child_ids_by_parent(canvas: CanvasFile) -> dict[str, list[Any]]:
    """`父 id → 子 id 列表`，**每个列表都排过序**。

    三处判据：

    - **空串（或缺失）父 id 不算父**——这是 JS 真值判，与筛选那几处同一个判据。
    - 推 `node.id` **不看类型**：缺 `id` 的节点照推（Python 侧落成 `None`），出网成 `null`
      （若跳过这类节点，那个 `null` 整项会消失：本系统不跳，输出 5 项而不是 4 项）。
    - 默认排序（不传比较函数）是 `String(x)` 的 **UTF-16 码元序**，
      **不是** Python 的码点序（见 `node_views.js_sort_key_for_node_id`）。
      建完**统一排序**的理由：索引的用途是"同一个分组每次给出同样的顺序"，
      而遍历顺序取决于节点在画布里的先后——那是会变的。
    """
    by_parent: dict[str, list[tuple[bytes, Any]]] = {}
    for node in canvas["nodes"]:
        parent_id = node.get("parentId")
        if not parent_id:
            continue
        by_parent.setdefault(parent_id, []).append(
            (
                js_sort_key_for_node_id(node),
                node["id"] if "id" in node else None,
            )
        )
    # 按码元键排；键相同的保持插入序（Python 的 `sorted` 与 JS 的 `sort` 都稳定）。
    return {
        parent_id: [node_id for _, node_id in sorted(entries, key=lambda item: item[0])]
        for parent_id, entries in by_parent.items()
    }
