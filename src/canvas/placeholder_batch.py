"""`POST api/canvas/placeholder-group`：一次建 N 个占位卡 + 把它们收进一个组。

**一次落盘里的三件事**：建 N 个 `generating` 占位卡、分组、跑几何管道落盘——
全部在调用方的一把画布锁里完成，所以渲染端看到的是"一个已经排好的组"而不是
"N 张卡一张张弹出来再跳进组里"。本仓库没有事件总线（记录在案），能保住的只有
"一次落盘"这一半：`replace_canvas` 一次写盘，中间态（N 张散了架的卡）永远不落盘。

## 与其它模块的关系（**没有**再抄一份的东西）

| 需要什么 | 在哪 |
|---|---|
| 占位卡节点尺寸 | `node_size.placeholder_node_size` |
| 派生/空闲落位 | `incremental_layout.resolve_derived_or_free_position` |
| 源 id 归一 / 派生边 | `media_node.normalize_source_node_ids` / `add_derivation_edges` |
| 从节点解资产 id | `protocol.resolve_asset_id_from_node` |
| 画布内建组 / 组几何管道 | `group_ops` |
| 比例解析 / 取整 | `node_size.parse_aspect_ratio` / `js_round` |

## 一处**接不上**的来路：资产的固有尺寸

`cells[].aspectRatio` 没给时，回退去读**源资产**的宽高
（`asset_dimensions`），再用它拼一个 `"W:H"`。那里的宽高来自
`asset.metadata.width` / `.height`（判据是「是不是数字」那一层）——本仓库的
资产行同样是 `metadata` 这个自由 JSON 袋，所以**这一支是能走的**，前提是那一行里
真的存过宽高。

没存过（本仓库目前的入册路径不写这两个键）时，两边**都**没有比例
（`undefined` 语义）——占位卡于是落回默认尺寸。**这不是分叉**：对"拿不到宽高"
的处置就是回"没有"。

## 四个职能段

1. **声明域**：模块级常量与默认值聚组；
2. **哨兵与错误域**：`undefined` 哨兵与源节点缺失的结构化错误；
3. **批量创建域**：单卡构造、比例解析、批量建卡、收组建广播；
4. **data 投影域**：调用方 data → 落盘 data 的键集投影。
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Callable, Mapping, Sequence

from canvas.group_ops import group_nodes_in_canvas, run_group_layout_pipeline
from canvas.incremental_layout import resolve_derived_or_free_position
from canvas.media_node import (
    _now_iso,
    add_derivation_edges,
    normalize_source_node_ids,
)
from canvas.node_size import js_round, parse_aspect_ratio, placeholder_node_size
from canvas.protocol import resolve_asset_id_from_node

# ═══════════════════════════════════════════════════════════════════
# ① 声明域：模块级常量与默认值
# ═══════════════════════════════════════════════════════════════════

logger = logging.getLogger(__name__)

# 占位卡的状态。`generating` 是这一条路由唯一会用到的那个。
PLACEHOLDER_STATUS_GENERATING = "generating"

# `undefined` 的哨兵。**Python 的 `None` 对不上它**——这是这一处唯一的坑：
#
# 建卡 data 的头三行（`prompt` / `model` / `status`）是**无条件**写的，
# 所以它们**在内存里永远存在**；真正决定它们落不落盘的是序列化那一步：
# 值为 `undefined` 的键被整个剔除，而 `null` 留着。
# 于是"落盘后有没有这个键"等价于"调用方**给没给**"，不是"值真不真"：
#
#   | 调用方 | 内存 | 落盘 |
#   |---|---|---|
#   | 没给 `model` | `undefined` | **没有这个键** |
#   | `"model": null` | `null` | `"model": null` |
#   | `"model": ""` | `""` | `"model": ""` |
#
# Python 的 dict 没有 `undefined`，`data.get("model")` 把"没给"和"给了 null"
# 压成同一个 `None` → 两种输入都落成 `"model": null`，第一行就错了。
# 所以在这个模块内**用这个哨兵代表 `undefined`**，只有它会被剔除。
JS_UNDEFINED: Any = object()

# 源节点不在画布上时的结构化 400。
PLACEHOLDER_SOURCE_NOT_FOUND_CODE = "PLACEHOLDER_SOURCE_NOT_FOUND"
PLACEHOLDER_SOURCE_NOT_FOUND_MESSAGE = "画布上找不到源节点"

# `layout` 缺席时的默认。
DEFAULT_PLACEHOLDER_GROUP_LAYOUT = "grid"


# ═══════════════════════════════════════════════════════════════════
# ② 哨兵与错误域：源节点缺失的结构化错误
# ═══════════════════════════════════════════════════════════════════


class PlaceholderSourceNotFoundError(Exception):
    """源节点不在画布上 → 400，**结构化体**。

    响应体三个键：`code`（值 `PLACEHOLDER_SOURCE_NOT_FOUND`）、`message`（值
    `画布上找不到源节点`）、`sourceNodeId`（调用方传进来的那个 id）。

    Why 结构化而不是塌成一句 `message`：`sourceNodeId` 是调用方**下一步要改的那个入参**
    （它多半是拿了一份旧快照）。与 `group` / `ungroup` 那两条结构化 400 同一处置。
    """

    def __init__(self, source_node_id: Any) -> None:
        self.code = PLACEHOLDER_SOURCE_NOT_FOUND_CODE
        self.source_node_id = source_node_id
        self.message = PLACEHOLDER_SOURCE_NOT_FOUND_MESSAGE
        super().__init__(self.message)

    def body(self) -> dict[str, Any]:
        """键序照对外的对象形状：`code` → `message` → `sourceNodeId`。"""
        return {
            "code": self.code,
            "message": self.message,
            "sourceNodeId": self.source_node_id,
        }


# ═══════════════════════════════════════════════════════════════════
# ③ 批量创建域：单卡构造 → 比例解析 → 批量建卡 → 收组建广播
# ═══════════════════════════════════════════════════════════════════


def create_placeholder(
    canvas: Mapping[str, Any],
    *,
    placeholder_id: str,
    position: Mapping[str, float] | None,
    data: Mapping[str, Any],
    source_node_id: Any = None,
    reference_source_node_ids: Sequence[str] | None = None,
) -> dict[str, Any]:
    """建一张占位卡（协议层的单卡构造）。

    三处保持：

    1. **同 id 已经在画布上** → 原样回同一张画布、`addedNodes` 是空表
       。调用方正是靠"加没加上"决定要不要落盘的。
    2. `positions` 那一格是 `{[canvas.mode]: position}`，**只写当前模式**
       ——不是所有模式都铺一份。
    3. `size` 是**当时就算死**的（`placeholder_node_size`），不是留给渲染端测。
       不这么做的后果：渲染端量回一个 350×350 的方形回写、被持久化，于是分组时
       整排卡片按那个方形排，组框底下空一大块。

    `data` 的键序由**这个函数**决定（`_placeholder_data` 的投影次序），
    不是调用方传进来的次序——传进来的 dict 只提供值。这是保持，不是洁癖：
    `canvas.json` 的键序会进文件字节。
    """

    def has_existing_node() -> bool:
        for node in canvas["nodes"]:
            if node.get("id") == placeholder_id:
                return True
        return False

    if has_existing_node():
        return {"canvas": canvas, "addedNodes": [], "addedEdges": []}

    def build_node() -> dict[str, Any]:
        current_mode = canvas.get("mode")
        node_positions: dict[Any, dict[str, float]] = (
            {current_mode: dict(position)} if position else {}
        )
        return {
            "id": placeholder_id,
            "type": "placeholder",
            "positions": node_positions,
            "data": _placeholder_data(data),
            "size": placeholder_node_size(
                data.get("status"), data.get("aspectRatio"), data.get("mediaType")
            ),
        }

    def collect_source_ids() -> list[Any] | None:
        candidates: list[Any] = []
        if source_node_id is not None:
            candidates.append(source_node_id)
        if reference_source_node_ids:
            candidates.extend(reference_source_node_ids)
        return normalize_source_node_ids(candidates)

    def build_snapshot_edges(source_ids: list[Any] | None) -> list[dict[str, Any]]:
        # 边上那一份 `prompt` / `model` 是**当次生成的快照**：
        # 资产行上的那两个字段将来会被改写，而这条边要记住"当时是用什么生成的"。
        #
        # **与节点那一份同一条判据**：这两个键也是无条件进入合并、落盘时按
        # `undefined` 剔除——"没给"与"给了 null"是两种结果。同根，同一条判据。
        raw_edges = add_derivation_edges(
            canvas, placeholder_id, source_ids, data.get("createdAt")
        )
        enriched: list[dict[str, Any]] = []
        for edge in raw_edges["addedEdges"]:
            merged_data: dict[str, Any] = dict(edge.get("data") or {})
            for key in ("prompt", "model"):
                value = data.get(key, JS_UNDEFINED)
                if value is not JS_UNDEFINED:
                    merged_data[key] = value
            enriched.append({**edge, "data": merged_data})
        return enriched

    placeholder_node = build_node()
    source_ids = collect_source_ids()
    enriched_edges = build_snapshot_edges(source_ids)
    next_canvas = {
        **canvas,
        "nodes": [*canvas["nodes"], placeholder_node],
        "edges": [*canvas["edges"], *enriched_edges] if enriched_edges else canvas["edges"],
    }
    return {
        "canvas": next_canvas,
        "addedNodes": [placeholder_node],
        "addedEdges": enriched_edges,
    }


async def resolve_placeholder_aspect_ratio(
    requested_ratio: Any,
    source_node_id: Any,
    canvas: Mapping[str, Any],
    *,
    asset_dimensions: Callable[[str], tuple[Any, Any]],
) -> str | None:
    """解析这一格该用的宽高比。

    四步，每一步都有独立的早退：

    1. 请求里给的比例**能解析**就用它（请求值为假时不解析）；
    2. 没给源节点 → 没有；
    3. 画布上找不到源节点、或它解不出 assetId → 没有；
    4. 资产的宽高**有一个是假值 / 非正** → 没有；否则回 `"round(W):round(H)"`。

    ⚠️ 第 4 步取整是**四舍五入（.5 向上）**，不是 Python 的 `round()`（银行家
    舍入，与这里的口径在 .5 处结果不同）——取整走 `node_size` 的 `js_round`。
    """
    parsed_ratio = parse_aspect_ratio(requested_ratio) if requested_ratio else None
    if parsed_ratio:
        return requested_ratio

    if not source_node_id:
        return None

    def find_source_node() -> Mapping[str, Any] | None:
        for node in canvas["nodes"]:
            if node.get("id") == source_node_id:
                return node
        return None

    source_node = find_source_node()
    if source_node is None:
        return None
    asset_id = resolve_asset_id_from_node(source_node)
    if not asset_id:
        return None
    width, height = asset_dimensions(asset_id)
    if not width:
        return None
    if not height:
        return None
    if width <= 0 or height <= 0:
        return None
    return f"{js_round(width)}:{js_round(height)}"


async def build_placeholders_for_batch(
    canvas: Mapping[str, Any],
    *,
    source_node_id: Any,
    cells: Sequence[Mapping[str, Any]],
    asset_dimensions: Callable[[str], tuple[Any, Any]],
    new_placeholder_id: Callable[[], str] | None = None,
    now: Callable[[], str] | None = None,
) -> dict[str, Any]:
    """**内存里**建 N 个占位卡。

    "内存里"是重点：不加锁、不落盘、不广播。调用方在它自己的锁里跑这个，
    然后一次落盘。

    三处保持：

    1. **源节点不存在就直接 400**，一张卡都不建；
    2. **每建一张就把工作画布推进一步**（`working_canvas = built["canvas"]`）——
       所以第二张卡的落位看得见第一张，N 张卡不会叠在一起。这是这个函数存在的
       全部理由（等价于连着调 N 次单卡构造，只是少 N 次落盘与广播）；
    3. **不扫过期的错误占位卡**：每个格子都是一次**全新的**
       独立生成，不是同一个 源+提示词 的重试，那个遍历在这里没有意义。

    `params.order` 是格子在调用方给的行序里的下标：网格重排
    的第一档按它排，而不是按落位位置——`verticalStacking` 一旦溢出到第二列，
    按位置排会把那条 Z 字读成交错次序，r1c1..r3c3 整个乱掉。
    """

    def source_node_is_missing() -> bool:
        if not source_node_id:
            return False
        for node in canvas["nodes"]:
            if node.get("id") == source_node_id:
                return False
        return True

    if source_node_is_missing():
        raise PlaceholderSourceNotFoundError(source_node_id)

    next_id = new_placeholder_id or (lambda: str(uuid.uuid4()))
    clock = now or _now_iso

    def position_for(
        placeholder_size: Mapping[str, Any], current_canvas: Mapping[str, Any]
    ) -> dict[str, float]:
        return resolve_derived_or_free_position(
            current_canvas,
            source_node_id,
            current_canvas.get("mode"),
            placeholder_size,
            {"verticalStacking": True},
        )

    def cell_data_for(
        cell: Mapping[str, Any],
        cell_index: int,
        created_at: str,
        resolved_aspect_ratio: str | None,
    ) -> dict[str, Any]:
        cell_data: dict[str, Any] = {
            # `cell` 是请求体里那个对象——**"没给这个键"与"给了 null"在这里分得开**
            # （`"model" in cell`）。没给是 `undefined`（落盘时被剔除），给了
            # `null` 就留 `null`。`JS_UNDEFINED` 就是把它这一层的信息带下去，
            # 别在 `.get()` 里压扁。
            "prompt": cell.get("prompt", JS_UNDEFINED),
            "model": cell.get("model", JS_UNDEFINED),
            "status": PLACEHOLDER_STATUS_GENERATING,
            "createdAt": created_at,
            # 进度条的耐久起点：这些格子**建出来就是 generating**，
            # 所以它与 `createdAt` 重合。
            "generationStartedAt": created_at,
            "params": {"order": str(cell_index)},
        }
        if cell.get("mediaType"):
            cell_data["mediaType"] = cell["mediaType"]
        if resolved_aspect_ratio:
            cell_data["aspectRatio"] = resolved_aspect_ratio
        return cell_data

    working_canvas: Mapping[str, Any] = canvas
    placeholder_ids: list[str] = []
    added_nodes: list[Mapping[str, Any]] = []
    added_edges: list[Mapping[str, Any]] = []
    for cell_index, cell in enumerate(cells):
        placeholder_id = next_id()
        created_at = clock()

        # 源解析：请求比例 → 资产宽高回退（拿不到就是"没有"）。
        resolved_aspect_ratio = await resolve_placeholder_aspect_ratio(
            cell.get("aspectRatio"),
            source_node_id,
            working_canvas,
            asset_dimensions=asset_dimensions,
        )
        # 尺寸：按本次解析出的比例算死。
        placeholder_size = placeholder_node_size(
            PLACEHOLDER_STATUS_GENERATING,
            resolved_aspect_ratio,
            cell.get("mediaType"),
        )
        # 落位：贴源派生优先，其次画布空闲位。
        placeholder_position = position_for(placeholder_size, working_canvas)
        # 节点构造与收集。
        cell_data = cell_data_for(
            cell, cell_index, created_at, resolved_aspect_ratio
        )
        built = create_placeholder(
            working_canvas,
            placeholder_id=placeholder_id,
            position=placeholder_position,
            data=cell_data,
            source_node_id=source_node_id,
        )
        if len(built["addedNodes"]) == 0:
            # 这是一个"不可能发生"的断言：id 是刚生成的新 id，画布上不可能
            # 已经有它。报 500 是实话，不是 400。
            raise RuntimeError(
                "createPlaceholder produced no added nodes for "
                f"placeholderId={placeholder_id}"
            )
        working_canvas = built["canvas"]
        placeholder_ids.append(placeholder_id)
        added_nodes.extend(built["addedNodes"])
        added_edges.extend(built["addedEdges"])
    return {
        "canvas": working_canvas,
        "placeholderIds": placeholder_ids,
        "addedNodes": added_nodes,
        "addedEdges": added_edges,
    }


async def group_built_nodes_and_broadcast(
    service: Any,
    working_canvas: Mapping[str, Any],
    built_node_ids: Sequence[str],
    *,
    added_nodes: Sequence[Mapping[str, Any]],
    label: Any,
    layout: Any,
) -> dict[str, Any]:
    """两条"建了再收组"的路共用的尾巴。

    出网体是 `{placeholderIds, groupId}`——注意键名叫 `placeholderIds`
    **哪怕这一批根本不是占位卡**（另一条路会把它改名成 `nodeIds`；本路由用不到
    那一条）。

    三处保持：

    1. **少于两张卡就不建组**：单张卡的 `groupId` 是 `null`，
       但那张卡照样落盘——"一组一张卡"不是本产品会产出的形状；
    2. **建组被拒时只记一条 warning 就继续落盘**：
       广播的是**没分组的**那一版。分组是整理，不是这道请求的目的；
    3. **`layout` 传给几何管道而不是 `group_nodes_in_canvas`**（建组那一步只带
       `{label}`，几何管道那一步才把 layout 交给 `run_group_layout_pipeline`）。
       两处传错一处，网格排布就不发生。

    ⚠️ **广播那一半没有对应物**：本仓库没有事件总线，与 `focus` / `group` /
    `ungroup` 同一处置——记录，不假装。
    """
    final_canvas: Mapping[str, Any] = working_canvas
    merged_added: list[Mapping[str, Any]] = list(added_nodes)
    updated_nodes: list[Mapping[str, Any]] = []
    group_id: str | None = None

    grouped: dict[str, Any] | None = None
    if len(built_node_ids) >= 2:
        grouped = group_nodes_in_canvas(final_canvas, built_node_ids, {"label": label})

    if grouped is not None and grouped["groupId"]:
        group_id = grouped["groupId"]
        final_canvas = grouped["canvas"]

        def absorb_grouped_nodes() -> list[Mapping[str, Any]]:
            by_id = {node.get("id"): node for node in final_canvas["nodes"]}
            built_added_ids = {node.get("id") for node in merged_added}
            refreshed = [by_id.get(node.get("id"), node) for node in merged_added]
            refreshed.extend(
                node
                for node in grouped["addedNodes"]
                if node.get("id") not in built_added_ids
            )
            return refreshed

        merged_added = absorb_grouped_nodes()
        updated_nodes = list(grouped["updatedNodes"])
        piped = run_group_layout_pipeline(
            final_canvas,
            group_id,
            layout if layout is not None else DEFAULT_PLACEHOLDER_GROUP_LAYOUT,
            merged_added,
            updated_nodes,
        )
        final_canvas = piped["canvas"]
        merged_added = list(piped["addedNodes"])
        updated_nodes = list(piped["updatedNodes"])
    elif grouped is not None and grouped.get("error"):
        logger.warning(
            "[canvas] atomic group refused (%s); broadcasting ungrouped build",
            grouped["error"].get("code"),
        )

    # 落盘语义是**非破坏性写入**：不带系统意图。
    # Why 不带意图是对的（不是省略）：这一批节点全是刚建出来的外散节点，
    # 建组走的是创建那一支，一个节点都不会被删——没有删除，就没有要举证的东西。
    await service.replace_canvas(
        canvas=final_canvas,
        source="internal",
        system_mutation_intent=None,
    )
    return {"placeholderIds": list(built_node_ids), "groupId": group_id}


# ═══════════════════════════════════════════════════════════════════
# ④ data 投影域：调用方 data → 落盘 data 的键集投影
# ═══════════════════════════════════════════════════════════════════


def _placeholder_data(data: Mapping[str, Any]) -> dict[str, Any]:
    """建卡 data 的键集投影：调用方给的键 → 落盘 data 的键序。

    十一条可选键都按"给了才写"，且判据各不相同：

    - `createdAt` / `generationStartedAt` / `generationAttemptId` / `mediaType` /
      `aspectRatio` / `backend` / `model_id` / `providerTaskId` / `source_tool` /
      `popoverDraft` —— **真值**（空串不写）；
    - `referenceImageIds` / `referenceVideoIds` / `referenceAudioIds` /
      `referenceTextIds` —— **非空数组**（有长度）；
    - `params` —— **非空对象**（键数 > 0）。

    ⚠️ 前三条**没有**用真值判：`createdAt: ""` 会被真值判吞掉，而 `0` 同样。
    `params: {}` 与 `params: {"order": "0"}` 是两件事——前者不写键。
    """

    def put_verbatim(key: str) -> None:
        value = data.get(key, JS_UNDEFINED)
        if value is not JS_UNDEFINED:
            out[key] = value

    def put_truthy(key: str) -> None:
        value = data.get(key)
        if value:
            out[key] = value

    def put_non_empty_sequence(key: str) -> None:
        value = data.get(key)
        if isinstance(value, (list, tuple)) and len(value) > 0:
            out[key] = list(value)

    def put_params() -> None:
        params = data.get("params")
        if isinstance(params, Mapping) and len(params) > 0:
            out["params"] = dict(params)

    out: dict[str, Any] = {}
    # 头三行是**无条件**写的，但那三个键在**落盘时**仍按 `undefined` 被剔除
    # ——所以这里的判据是"**调用方给没给**"（`is not JS_UNDEFINED`），
    # **不是**真值判、也不是 `is not None`。三者的差别是一个真实的输入：
    # `"model": ""` 与 `"model": null` 都留着，只有"没给"才剔除。
    # 见 `JS_UNDEFINED` 上面那张表。
    for key in ("prompt", "model", "status"):
        put_verbatim(key)
    for key in (
        "createdAt",
        "generationStartedAt",
        "generationAttemptId",
        "mediaType",
        "aspectRatio",
    ):
        put_truthy(key)
    for key in (
        "referenceImageIds",
        "referenceVideoIds",
        "referenceAudioIds",
        "referenceTextIds",
    ):
        put_non_empty_sequence(key)
    for key in ("backend", "model_id"):
        put_truthy(key)
    put_truthy("providerTaskId")
    put_params()
    for key in ("source_tool", "popoverDraft"):
        put_truthy(key)
    return out
