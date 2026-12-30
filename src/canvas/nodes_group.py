"""`POST api/canvas/nodes-group` 的内核：批量造媒体节点 → 一次性建组 → 落盘。

**裁剪切分那条路。** 它跨两层：

| 段 | 是什么 |
|---|---|
| `buildImageNodesForBatch` | 纯造节点：不取锁、不落盘、不广播 |
| `addNodesAndGroup` | 解析资产 → 造 → 建组 → 落盘 |
| `groupBuiltNodesAndBroadcast` | 建组 + 三趟几何 + 落盘（一次） |

## 为什么这段要新写，不能复用 `build_asset_node_data`

`asset_projection.build_asset_node_data`（`addNodeByAsset` 那一支）与本模块造出来的
`data` **形状不同**，而且不是"多几个键"那种不同：

| | `addNodeByAsset` | `buildImageNodesForBatch` |
|---|---|---|
| 文案键 | `prompt` / `description` / `model` / `voiceId` **四个** | 只有 `prompt` / `model` |
| 参考 id | 三个数组 | **一个都没有** |
| `duration` | 有 | **没有** |
| `width` / `height` | 从 metadata 取 | 同 |
| `params.order` | **没有** | 有（把 `assetIndex` 转成字符串） |
| 克隆节点检测 / `replaceNodeId` | 有 | **没有**（新摆放，每个节点都是 origin） |

把两者合成一个"带开关的"函数，等于让两条路的形状由调用方决定——
哪天有人给 `addNodeByAsset` 那一支加一个键，裁剪路径会跟着变。
**逐键条件都一样才配抽公共部分**，这里不是。

## 三个判据别混成一套

`data` 上四个条件性的键，判据是**两套**：

| 键 | 判据 | 判错的后果 |
|---|---|---|
| `prompt` / `model` | **JS 真值** | 空串不写是对的；按 Python 真值判会丢掉 `prompt: []` / `prompt: {}` |
| `width` / `height` | `!= null` | 按真值判会丢掉 `width: 0` |

而 `data.width` 与 `node.size` 是**两条独立的线**：`width` 直接取 metadata 的值
（`"100"` 就存 `"100"`），`size` 走 `compute_node_size` 算出来的缩放值。
"""

import logging
import uuid
from typing import Any, Mapping, Sequence

from .asset_projection import media_type_to_node_type
# `_js_read_mode` / `_js_property_key` 是**同一条判据的两个小件**（`group_ops` 里
# 那三处读 `canvas.mode` 用的就是它们）：缺键回哨兵、写键时把哨兵
# 化成 `"undefined"`（JS 的对象键会把 `undefined` 字符串化）。本文件不再自带兜底。
from .group_ops import (
    _js_property_key,
    _js_read_mode,
    group_nodes_in_canvas,
    run_group_layout_pipeline,
)
from .incremental_layout import find_free_position, get_derived_node_position_from_canvas_multi
from .media_node import add_derivation_edges, add_node, normalize_source_node_ids
from .models import CanvasFile, CanvasNode
from .node_size import (
    TEXT_CARD_DEFAULT_SIZE,
    compute_node_size,
    default_node_size_for_kind,
)
from .value_semantics import is_truthy
from .service import Canvas

logger = logging.getLogger(__name__)

# 建组至少要几个节点。一个都不够时**不建组，但节点照样落盘**——
# 这条路的语义是：*"N<2 → no group (single node broadcast on its own)"*。
GROUP_BUILD_MIN_NODE_COUNT = 2

# `layout` 缺省为 `"grid"`（控制器那一层已经兜过一次）。
# 两层都保留：控制器那一层管"路由进来的请求"，这一层管"任何调用方"。
DEFAULT_GROUP_LAYOUT = "grid"

# Why 不设 `_DEFAULT_MODE = "workflow"` 兜底：三处读的都是 **raw**
# `workingCanvas.mode`，**没有兜底**。加一层兜底的代价是实打实的：
# 一份缺 `mode` 的画布，JS 把对象键按字符串处理、`undefined` 会变成
# `"undefined"` 这个键，本实现却挂在 `"workflow"` 上——**两边的画布文件因此不同**，
# 而落盘的字节要逐个比对。改用 `group_ops._js_read_mode`（缺键回哨兵）
# + `_js_property_key`（写键时化成 `"undefined"`），与那边三处同一处置。


def _metadata_of(asset: Mapping[str, Any]) -> Mapping[str, Any]:
    """`asset.metadata` 取不到时退回 `{}` 的**读**那一侧（对应可选属性读取）。

    Why 不是 Mapping 就当 `{}`：JS 的可选属性读对**任何**非对象值都给 `undefined`
    （`"abc".width` 是 `undefined`，`[].width` 也是）——所以字符串、数组、数字
    一律等价于"没有元数据"。回 `{}` 而不是 `None`，下游就不用每处都判一次。
    """
    metadata = asset.get("metadata")
    return metadata if isinstance(metadata, Mapping) else {}


def build_image_nodes_for_batch(
    canvas: CanvasFile,
    assets: Sequence[Mapping[str, Any]],
    source_node_id: Any,
) -> dict[str, Any]:
    """按资产行批量造媒体节点，**在内存里**。

    进画布出画布：不取锁、不落盘、不广播——那三件事归调用方。

    回 `{canvas, nodeIds, addedNodes, addedEdges}`。

    五处需保持一致，各有判错的后果：

    1. **`sourceIdList` 在循环外算一次**，但 `presentSourceIds`
       **每轮重算**——因为 `workingCanvas` 每轮都在长，上一轮造的节点
       会变成下一轮的兄弟。把 `presentSourceIds` 提到循环外，第二张起就找不到兄弟，
       垂直堆叠整条路没了。
    2. **落点两级兜底**：贴源摆 → 摆不下就找空位。
       空值合并判据挡的是 `null`/`undefined`，不是"假值"——两个分量都是 0 的落点是一个**合法落点**，
       按 `or` 写会把它当成"没算出来"再去 `findFreePosition` 一次。
    3. **`resolvedSize` 可能是 `undefined`**（资产没尺寸信息时
       `compute_node_size` 回 `undefined`）。它有两个下游：`size` 那个**键**（undefined
       在序列化时消失 → 节点没有 `size`）与 `findFreePosition` 的**默认参数**
       （undefined 触发默认值 `TEXT_CARD_DEFAULT_SIZE`）。两个下游都保持：
       这里显式把 `None` 换成默认尺寸再传，因为 Python 的默认参数**只在实参缺席时**
       生效，传 `None` 进去会把几何引擎喂坏。
    4. **派生边传的是 `sourceIdList`，不是 `presentSourceIds`**。
       一个在画布上、但**在当前模式下没有位置记录**的源：边照连、落点退回找空位。
       （对照核对：两件事同时成立，用例钉着。）
    5. **`size` 那个键的位置在 `positions` 与 `assetId` 之间**。
       键序是落盘字节，别挪。

    `assets` 里的每一行取 `id` / `name` / `path` / `type` / `metadata`——
    `AssetStore.rowToRecord` 的那几个。
    """
    source_id_list = normalize_source_node_ids(source_node_id)
    working_canvas: CanvasFile = canvas
    node_ids: list[str] = []
    added_nodes: list[CanvasNode] = []
    added_edges: list[dict[str, Any]] = []

    for asset_index, asset in enumerate(assets):
        metadata = _metadata_of(asset)
        asset_type = asset.get("type")
        node_type = media_type_to_node_type(asset_type)
        asset_width = metadata.get("width")
        asset_height = metadata.get("height")
        default_size = default_node_size_for_kind(asset_type)
        resolved_size = compute_node_size(asset_width, asset_height)
        # `workingCanvas.mode` 按**原始值**读——**没有兜底**（三处读的都是它）。
        # 加一层 `or "workflow"` 的后果是实打实的：缺 `mode` 时本模块把位置数据
        # 挂在 `"undefined"` 键下，加兜底会挂到 `"workflow"`，落盘的画布因此不同。
        mode = _js_read_mode(working_canvas)

        # 每轮重算：上一轮造出来的节点，这一轮就是它的兄弟。
        present_source_ids = [
            source_id
            for source_id in (source_id_list or [])
            if any(node.get("id") == source_id for node in working_canvas["nodes"])
        ]
        derived_position = (
            get_derived_node_position_from_canvas_multi(
                working_canvas,
                present_source_ids,
                mode,
                {"fallbackSourceSize": default_size, "verticalStacking": True},
            )
            if present_source_ids
            else None
        )
        # Why 判 `is not None` 而不是真值：`derived_position` 是 `{x, y}`，
        # `{x:0,y:0}` 是合法落点（同属"判值不判真"那一族）。
        position = (
            derived_position
            if derived_position is not None
            else find_free_position(
                working_canvas["nodes"],
                mode,
                resolved_size if resolved_size is not None else TEXT_CARD_DEFAULT_SIZE,
            )
        )

        data: dict[str, Any] = {
            "name": asset.get("name"),
            "path": asset.get("path"),
            # 行主序的格子序号：`addNodesAndGroup` 那次网格重排要按它排，
            # 免得垂直堆叠溢到第二列时被 (y 带, x) 的位置排序打乱。
            "params": {"order": str(asset_index)},
        }
        prompt = metadata.get("prompt")
        model = metadata.get("model")
        # Why JS 真值：`[]` / `{}` 在 JS 里是**真**（同属"判值不判真"那一族）。
        if is_truthy(prompt):
            data["prompt"] = prompt
        if is_truthy(model):
            data["model"] = model
        # Why `is not None`：`0` 是一个合法宽度（判据是 `!= null`）。
        if asset_width is not None:
            data["width"] = asset_width
        if asset_height is not None:
            data["height"] = asset_height

        # 键序照对象字面量——`size` 夹在中间，且**缺席时整个键不写**
        # （JS 里是 `undefined`，序列化时消失；写成 `None` 会落一个 `null`，那是另一回事）。
        node: CanvasNode = {
            "id": str(uuid.uuid4()),
            "type": node_type,
            # `positions` 的键是当前 `mode`（JS 的属性名），该键缺省时
            # 写成 **`"undefined"`** 而不是一个我们的哨兵对象（`_js_property_key` 干的就是这一下）。
            "positions": {_js_property_key(mode): position},
        }
        if resolved_size is not None:
            node["size"] = resolved_size
        node["assetId"] = asset.get("id")
        node["data"] = data

        working_canvas = add_node(working_canvas, node)
        with_edges = add_derivation_edges(working_canvas, node["id"], source_id_list)
        working_canvas = with_edges["canvas"]

        node_ids.append(node["id"])
        added_nodes.append(node)
        added_edges.extend(with_edges["addedEdges"])

    return {
        "canvas": working_canvas,
        "nodeIds": node_ids,
        "addedNodes": added_nodes,
        "addedEdges": added_edges,
    }


async def add_nodes_and_group(
    service: Canvas,
    *,
    source_node_id: Any,
    asset_ids: Sequence[Any],
    label: Any = None,
    layout: Any = None,
) -> dict[str, Any]:
    """造 N 个媒体节点并把它们框成一个组，**一次落盘**。

    出网体只有 `{nodeIds, groupId}`——`res.placeholderIds`
    那个内部名字不出网。

    四格要说清，别混成一种：

    - **一个资产都解析不出** → `{nodeIds: [], groupId: null}`，
      **连画布都不读**，更不落盘。早退在 `getCanvas()` 之前，别挪到后面去。
    - **一个节点** → 不建组（`groupId: null`），但那张卡**要落盘**。
    - **两个以上** → 建组 + 三趟几何 + 落盘。
    - **建组被引擎拒** → 记一条 warning，**照常落那份没建组的
      画布**——不是错误出口。

    解析不出的资产**静默丢弃**（逐个兜住错误再过滤）：
    这条路是裁剪产物的批量上传，一个坏 id 不该让整批回滚。

    **一处已知取舍**（与其余写路由同一处）：本实现走 `get_canvas` +
    `replace_canvas`（各自取锁），不把"读画布 → 变换 → 落盘"包在一次独占里。
    中间那个窗口的代价是"后写的覆盖先写的"，**不是把画布改坏**（两道闸拿磁盘基线一比，
    坏形状与无举证的删除都会被拒，方向安全）。

    **广播那一半没有接收方**（`canvas:updated`）：本仓库没有事件总线，
    与 `group_nodes` / `ungroup_group` 同一处置——记录，不假装。
    """
    # `Vault.get` 是一次**内存查表**（盘只在该实例第一次用到时读一遍），所以这个循环
    # 里没有 I/O——`assets.get` 是内存查表，逐个取即可；并发没有意义，
    # 但**顺序必须保住**：丢弃是按位置丢的，
    # 资产在 `records` 里的次序决定 `params.order`。
    records: list[dict[str, Any]] = []
    for asset_id in asset_ids:
        record = service.vault.get(asset_id)
        if record is not None:
            records.append(record)
    if not records:
        return {"nodeIds": [], "groupId": None}

    canvas = await service.get_canvas()
    built = build_image_nodes_for_batch(canvas, records, source_node_id)
    result = await _group_built_nodes_and_broadcast(
        service,
        built["canvas"],
        built["nodeIds"],
        added_nodes=built["addedNodes"],
        label=label,
        layout=layout,
    )
    return {"nodeIds": result["placeholderIds"], "groupId": result["groupId"]}


async def _group_built_nodes_and_broadcast(
    service: Canvas,
    working_canvas: CanvasFile,
    built_node_ids: Sequence[str],
    *,
    added_nodes: Sequence[CanvasNode],
    label: Any = None,
    layout: Any = None,
) -> dict[str, Any]:
    """刚造好的散节点：够两个就建组 + 三趟几何，然后**无条件落盘一次**。

    签名里**没有** `addedEdges`：它的唯一用途是末尾广播
    （`{addedEdges}` 那个展开）。本仓库没有事件总线 → 那个读者
    不存在 → 不收这个参数（免得留一个永远没人读的形参）。

    三处需保持一致：

    1. **落盘在 `if` 之外**。不足两个时不建组，但那份画布仍然要落——
       "一个节点也得存下来"就是这条路与 `group_nodes` 的分界。
    2. **`addedNodes` 要拿建组后的画布重取一遍**：建组会给子节点
       写 `parentId`、把位置改成相对值，`addedNodes` 里那份是**建组前**的对象。
       不重取的话，广播出去的位置是过期的。
    3. **落盘用的是非破坏性写入**（`CANVAS_NON_DESTRUCTIVE_WRITE`
       → `persistLocked` 里只有 `write.kind` 为 `"semantic"` 时才带意图）。
       这条路只**新增**节点（建组是 CREATE，不是 MERGE），一份删除举证都不需要——
       所以 `replace_canvas` 不带 `system_mutation_intent`。
    """
    final_canvas: CanvasFile = working_canvas
    merged_added: list[CanvasNode] = list(added_nodes)
    updated_nodes: list[CanvasNode] = []
    group_id: str | None = None

    if len(built_node_ids) >= GROUP_BUILD_MIN_NODE_COUNT:
        grouped = group_nodes_in_canvas(final_canvas, list(built_node_ids), {"label": label})
        if grouped.get("groupId"):
            group_id = grouped["groupId"]
            final_canvas = grouped["canvas"]
            by_id = {node["id"]: node for node in final_canvas["nodes"]}
            built_added_ids = {node["id"] for node in merged_added}
            merged_added = [
                by_id.get(node["id"], node) for node in merged_added
            ] + [
                node
                for node in grouped["addedNodes"]
                if node["id"] not in built_added_ids
            ]
            updated_nodes = list(grouped["updatedNodes"])
            piped = run_group_layout_pipeline(
                final_canvas,
                group_id,
                layout if layout is not None else DEFAULT_GROUP_LAYOUT,
                merged_added,
                updated_nodes,
            )
            final_canvas = piped["canvas"]
            merged_added = piped["addedNodes"]
            updated_nodes = piped["updatedNodes"]
        elif grouped.get("error"):
            # 引擎拒了（缺位置那一类）。只记一条 warning，照常把**没建组的**画布落下去
            # ——不是异常出口：裁剪出来的图仍然该留在画布上。
            logger.warning(
                "atomic group refused (%s); persisting ungrouped build",
                grouped["error"].get("code"),
            )

    await service.replace_canvas(canvas=final_canvas, source="internal")
    return {"placeholderIds": list(built_node_ids), "groupId": group_id}


__all__ = [
    "DEFAULT_GROUP_LAYOUT",
    "GROUP_BUILD_MIN_NODE_COUNT",
    "add_nodes_and_group",
    "build_image_nodes_for_batch",
]
