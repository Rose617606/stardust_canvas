"""把多图槽位组里的子图**拆出来**，变成独立的可见节点。

拆出来的每个节点：清掉 `groupId` / `round`、`meta.hidden = false`、
并拿到一个**画布上的绝对落点**；若它（或它继承来的）生成元数据里记着参考 id，
还会给它补上对应的**参考边**。原来的组**保持不动**（主图自己也被拆时，
由渲染端重载时补一个幸存者上来）。

落盘与广播那两步（`persistLocked` + `canvas:updated`）依赖本仓库
没有的写入分级与事件总线，本模块只回组装结果（形如 `graph_ops.delete_nodes`）。
"""

import json
import logging
from collections.abc import Callable
from typing import Any, Mapping, Sequence

from .constants import DERIVATION_EDGE_TYPE
from .incremental_layout import resolve_derived_or_free_position
from .text_units import slice_text
from .models import CanvasEdge, CanvasFile, CanvasNode
from .node_size import IMAGE_CARD_DEFAULT_SIZE
from .protocol import derive_edge_id, parse_node_id

logger = logging.getLogger(__name__)

# 早退那条日志里 id 的截断长度（节点 id 取 12 个码元、请求 id 取 8 个）。
LOG_NODE_ID_CHARS = 12
LOG_REQUESTED_ID_CHARS = 8

# 主图没有当前模式的位置时，往哪儿落。（`resolveDerivedOrFreePosition`）
# 默认值就是真实现（`incremental_layout.resolve_derived_or_free_position`）——留成参数
# 是为了测试能替身、调用方能显式关掉，不是占位。
FallbackPositionResolver = Callable[
    [CanvasFile, str, str, Mapping[str, float]], Mapping[str, float] | None
]


class SplitFallbackPositionUnavailableError(RuntimeError):
    """主图缺当前模式的位置，而兜底落位器又不可用/不给结果。

    Why 抛而不是自己编一个位置：这一路在渲染端**永远有结果**（兜底最后一定会回一个位置），
    所以"随便给一个"会让拆出来的图静静落在错的地方——用户看到的是一次成功的拆分，
    只是位置莫名其妙。宁可不做，不做猜的。

    默认路径下它**到不了**：没显式传 None 时，兜底落位器就是本仓库的真实现。
    它还活着是为了两条明确的失败：调用方显式关掉了兜底、或替身违约没回位置。
    """

# 拆出来的节点在画布上横向排开的间距。
SPLIT_HORIZONTAL_GAP = 24


def match_split_targets(
    members: Sequence[CanvasNode], requested_ids: Sequence[str]
) -> list[str]:
    """把调用方给的 id 对上组成员，回**成员的节点 id**。

    **三路匹配**：给的可以是节点 id、顶层 `assetId`、或 `data.assetId`。
    少认一路的后果很具体——渲染端手里那份列表来自不同的投影，
    它可能只有资产 id（比如从资产库里拿的），只认节点 id 就一个都匹配不上，
    用户点了"拆开"却什么也没发生。

    Why 回的是**成员表里的顺序**而不是入参顺序：落点按下标横向排开，
    入参顺序由调用方决定（可能来自一次框选），拿它排会让拆出来的图跳着放。
    """
    requested = set(requested_ids)
    matched: list[str] = []
    for member in members:
        node_id = member.get("id")
        if not isinstance(node_id, str):
            continue
        data = member.get("data")
        data_asset_id = data.get("assetId") if isinstance(data, Mapping) else None
        if (
            node_id in requested
            or member.get("assetId") in requested
            or (data_asset_id is not None and data_asset_id in requested)
        ):
            matched.append(node_id)
    return matched


def resolve_split_target_ids(
    members: Sequence[CanvasNode], requested_ids: Sequence[str]
) -> list[str]:
    """这次要拆哪些成员，回**调用方给的顺序**。

    匹配结果按**入参遍历顺序**收进列表；落点下标按该顺序取——
    **下标归"给的顺序"**。

    这与 `match_split_targets` 的返回顺序**不一样，而且是故意的**：那个函数的顺序只
    用来决定"拆哪几个"（集合，顺序无所谓），这里的顺序要拿去算落点。两者混用时，
    一次按 [第三张, 第一张] 的多选会把两张图的落点对调——
    拆是拆对了，位置错位。

    Why 跳过非字符串的入参：非字符串与各 id 严格相等永远匹配不上；
    而直接把它塞进 `set()` 遇到列表之类的不可哈希值会抛。都是"匹配不上"，
    不该有一种变成崩。
    """
    ordered: list[str] = []
    for requested_id in requested_ids:
        if not isinstance(requested_id, str):
            continue
        # 复用三路匹配、只给一个入参，取第一个命中的成员。
        matched = match_split_targets(members, [requested_id])
        if not matched:
            continue
        node_id = matched[0]
        if node_id in ordered:
            continue
        ordered.append(node_id)
    return ordered


def split_absolute_position(
    main_position: Mapping[str, float] | None,
    index: int,
    size: Mapping[str, float],
) -> dict[str, float] | None:
    """拆出来的第 `index` 个节点摆在哪。

    `x = 主图.x + (index + 1) * (这一张的宽 + 24)`，`y` 与主图齐平。

    Why 从 `index + 1` 开始：**主图自己占着第 0 位**。从 0 开始会让第一张拆出来的图
    正好盖在主图上。

    Why 宽度用**这一张自己的**而不是主图的：一次生成出的一组图尺寸可能不同
    （竖图与横图混在一组），用主图的宽度排会让后面的图互相压住。

    `main_position` 缺席时返回 None——调用方要落到"按源推导或找空位"那条兜底上。
    """
    if main_position is None:
        return None
    return {
        "x": main_position["x"] + (index + 1) * (size["width"] + SPLIT_HORIZONTAL_GAP),
        "y": main_position["y"],
    }


# 拆出来的节点可以从兄弟那里继承的生成元数据。
INHERITED_GROUP_GENERATION_META_KEYS: tuple[str, ...] = (
    "prompt",
    "description",
    "model",
    "params",
    "backend",
    "model_id",
    "source_tool",
    "referenceImageIds",
    "referenceAudioIds",
    "referenceVideoIds",
    "referenceTextIds",
)

# 其中**只能从同一轮继承**的四个。
GROUP_GENERATION_REFERENCE_META_KEYS: frozenset[str] = frozenset(
    (
        "referenceImageIds",
        "referenceAudioIds",
        "referenceVideoIds",
        "referenceTextIds",
    )
)


def inherit_group_generation_meta(
    target: Mapping[str, Any],
    same_round_sources: Sequence[Mapping[str, Any] | None],
    other_round_sources: Sequence[Mapping[str, Any] | None],
) -> dict[str, Any]:
    """把兄弟身上的生成元数据补到拆出来的节点上。

    **两处判据，各自都有理由：**

    1. **只在目标自己没有时才补**（判的是"键在不在"，不看真值）。注意目标自己
       写了个 `prompt: ""`，那也是"它有话说"，
       不该被兄弟的提示词盖掉。用真值判断会把一次显式的清空又填回去。
    2. **四个参考 id 只从"同一轮"的源里找**，其余七个可以从**任意**源找。
       理由很实在：参考图是"这一张是用什么生成的"——**另一轮的参考图是另一张图的事**，
       继承过来会得到一条假血缘（这张图声称用了它其实没用过的参考图）。
       而 prompt / model 这类是"这一批共有的参数"，随便哪个兄弟身上有都能用。

    容器要**拷一份**（数组 `[...]`、对象 `{...}`）：直接引用会让拆出来的节点与源
    共享同一个列表，改一个动一片。
    """
    merged: dict[str, Any] = dict(target)
    for key in INHERITED_GROUP_GENERATION_META_KEYS:
        if key in merged and merged[key] is not None:
            # 键在且值不是 None 就算"自己有了"。
            continue
        candidates = (
            same_round_sources
            if key in GROUP_GENERATION_REFERENCE_META_KEYS
            else [*same_round_sources, *other_round_sources]
        )
        source = next(
            (
                candidate
                for candidate in candidates
                if isinstance(candidate, Mapping)
                and candidate.get(key) is not None
            ),
            None,
        )
        if source is None:
            continue
        value = source[key]
        if isinstance(value, list):
            merged[key] = list(value)
        elif isinstance(value, Mapping):
            merged[key] = dict(value)
        else:
            merged[key] = value
    return merged


def split_node_size(
    node: CanvasNode, main: CanvasNode
) -> dict[str, float]:
    """拆出来的节点占多大：**自己记的 → 主图的 → 图片默认尺寸**。

    Why 有这个三级：拆出来的图要立刻在画布上有个尺寸才能算落点，
    而它自己可能从没被摆过（一直是藏着的槽位图，只在组内待着）。
    """
    for candidate in (node.get("size"), main.get("size")):
        if isinstance(candidate, Mapping) and "width" in candidate and "height" in candidate:
            return {"width": candidate["width"], "height": candidate["height"]}
    return dict(IMAGE_CARD_DEFAULT_SIZE)


# ── 参考边：把生成元数据里的参考 id 落成画布上的边 ──────────────────

# 故事板后端。
BACKEND_VIBE_STORYBOARD = "vibe_storyboard"

# 会被落成边的四组参考 id，**顺序即补边顺序**。
# 与 `GROUP_GENERATION_REFERENCE_META_KEYS` 是同样四个键，但那边是集合（判在不在），
# 这边是序列（先后有意义），所以不复用同一个常量。
REFERENCE_ID_DATA_KEYS: tuple[str, ...] = (
    "referenceImageIds",
    "referenceAudioIds",
    "referenceVideoIds",
    "referenceTextIds",
)


def read_reference_ids(data: Mapping[str, Any]) -> list[str]:
    """把节点 data 里四组参考 id 摊平成一张表。

    四组按**图片 → 音频 → 视频 → 文本**读，这个顺序就是补出来的边的顺序。

    Why 只收字符串项：这张表马上要拿去和画布上的节点 id / 资产 id 比相等，
    数组里混进来的数字、`null`、对象认不出任何一端，留着只会白跑一遍解析。

    Why 不是数组就整条跳过：判据要求字段本身就是数组——单个 id 直接写在字段上
    （`referenceImageIds: "i1"`）是坏数据，不是"只有一个元素的数组"。真按"能迭代就算数组"
    收下，Python 会把那个**字符串按字符逐个**当成一串参考 id。
    """
    collected: list[str] = []
    for key in REFERENCE_ID_DATA_KEYS:
        value = data.get(key)
        if not isinstance(value, (list, tuple)):
            continue
        collected.extend(item for item in value if isinstance(item, str))
    return collected


def read_connected_reference_ids(data: Mapping[str, Any]) -> list[str]:
    """这次要不要把参考 id 落成边——**故事板后端不落**。

    一条闸，判据只有一个：后端不是 `vibe_storyboard` 就连。

    Why 故事板不连：故事板把选中的参考**全**留在生成元数据里，但它的画布血缘
    只跟**显式的主源节点**走。多出来的参考一旦落成边，
    画布上就多出一条并不存在的血缘，渲染端会当真。

    Why 判据是"不等于那个字符串"而不是"等于某个白名单"：`backend` 缺席（老节点、
    别的后端都可能缺席）以及**非字符串**的值都不等于 `vibe_storyboard`
    ——**默认是连**，写明故事板才不连。
    反过来写，一个没有 `backend` 的节点会静默掉光它所有的血缘边。
    """
    # 防御：data 不是对象时按"空 data"处理（缺 data 时按空对象读，
    # 而 `{}` 就是"没有 backend、没有参考"。本模块内部传进来的一定是对象。）
    if not isinstance(data, Mapping):
        return []
    backend = data.get("backend")
    if isinstance(backend, str) and backend == BACKEND_VIBE_STORYBOARD:
        return []
    return read_reference_ids(data)


def find_canvas_nodes_by_asset_id(
    canvas: CanvasFile, asset_id: str
) -> list[CanvasNode]:
    """画布上哪些节点认这个资产 id。

    三个条件任一命中即算：

    1. 顶层 `assetId` 相等；
    2. `data.assetId` 相等；
    3. 顶层 `assetId` **缺席**、且 `data.assetId` 也不是非空字符串时，
       拿**从节点 id 反解**出来的资产 id 比。

    Why 第三条带着那两个前置：前两处是资产 id 的权威位置，写了就是写了——
    一个显式写着 `assetId: "甲"` 的节点，不该因为 id 里恰好有 `乙~c1` 的字样
    又被认成 `乙`。反解是**兜底**，只在权威位置全空时才轮到它。
    """
    if not asset_id:
        return []
    matches: list[CanvasNode] = []
    for node in canvas["nodes"]:
        node_asset_id = node.get("assetId")
        data = node.get("data")
        data_asset_id = data.get("assetId") if isinstance(data, Mapping) else None
        if node_asset_id == asset_id or data_asset_id == asset_id:
            matches.append(node)
            continue
        node_id = node.get("id")
        # Why 还要求 id 是字符串：反解要拿它去切分（`parse_node_id`）。
        # 字段类型层保证 id 是非空字符串，所以这一句在入站路径上不可达；
        # 留着是因为本函数是公开的纯函数，别的调用方未必先过那道闸。
        if (
            node_asset_id is None
            and not (isinstance(data_asset_id, str) and data_asset_id != "")
            and isinstance(node_id, str)
            and parse_node_id(node_id)["assetId"] == asset_id
        ):
            matches.append(node)
    return matches


def resolve_reference_node_id(canvas: CanvasFile, reference_id: str) -> str | None:
    """把一个参考 id 落到画布上的**节点 id**。

    两路：先按**节点 id** 精确找，再按**资产对应节点**找（顶层 `assetId` /
    `data.assetId` / 从节点 id 反解，见 `find_canvas_nodes_by_asset_id`）。

    Why 资产那一路**不要求唯一**：这一路按「不要求唯一」调用，而该选项的默认值是
    **要求唯一**、不唯一就没有结果。参考 id 记的是**资产 id**，
    而同一个资产在画布上**合法地**存在两份（origin + clone）——按默认口径走，
    只要组里出现过克隆节点，每条参考边都会静默消失。这条路要的是"尽可能是谁"，
    不是"唯一的那个是谁"。

    Why 多个命中取**第一个**：节点表里先出现的赢。
    """
    if not reference_id:
        return None
    # 精确命中时找到的那个节点的 id 就是入参本身。
    if any(node.get("id") == reference_id for node in canvas["nodes"]):
        return reference_id
    matches = find_canvas_nodes_by_asset_id(canvas, reference_id)
    if not matches:
        return None
    node_id = matches[0].get("id")
    # 防御：端点必须是字符串 id，否则补出来的边在第一道闸眼里就是坏形状。
    return node_id if isinstance(node_id, str) else None


def append_reference_edges(
    canvas: CanvasFile,
    edges: Sequence[CanvasEdge],
    target_id: str,
    reference_ids: Sequence[str] | None,
) -> dict[str, list[CanvasEdge]]:
    """给一个节点补上它的参考边。

    返回 `{edges, addedEdges}`：`edges` 是**接着往下传**的边表（原有的 + 补出来的），
    `addedEdges` 只装这次新补的——调用方拿它进 `canvas:updated` 广播。

    三条跳过，每条都是必须的：

    1. **解不出的参考 id**：参考 id 指的东西可能压根不在画布上（从没摆过，或已经被删）。
       硬连一条指向不存在节点的边，整份画布就**存不回去**了（第一道闸的
       `dangling-edge-endpoint`）。
    2. **指向自己**：节点不是从自己推导出来的，自我边在这套模型里没有意义。
    3. **已经有了同一条**：查的是 `source->target` **端点对**，不是边 id——
       端点是边真正的身份，表上那条老边就算 id 长得不一样，也不能再补一条同端点的。

    Why 原有的边一条不动、补出来的排在后面、且**不改**传进来的表：
    调用方拿这份表直接落盘与广播，顺序变了或入参被就地改了，两端就对不上。
    """
    if not reference_ids:
        return {"edges": list(edges), "addedEdges": []}
    # 已经有了的端点对。端点对拼成 `source->target`——
    # 与 `derive_edge_id` 是同一个字符串，所以直接复用它。
    seen = {derive_edge_id(edge.get("source"), edge.get("target")) for edge in edges}
    added_edges: list[CanvasEdge] = []
    for reference_id in reference_ids:
        source_id = resolve_reference_node_id(canvas, reference_id)
        if not source_id or source_id == target_id:
            continue
        edge_id = derive_edge_id(source_id, target_id)
        if edge_id in seen:
            continue
        seen.add(edge_id)
        added_edges.append(
            {
                "id": edge_id,
                "source": source_id,
                "target": target_id,
                "type": DERIVATION_EDGE_TYPE,
            }
        )
    return {"edges": [*edges, *added_edges], "addedEdges": added_edges}


# ── 入口：组装 ──────────────────────────────────────────────────────


def split_sub_images(
    canvas: CanvasFile,
    node_id: str,
    image_ids_to_split: Sequence[str],
    *,
    derive_or_free_position: FallbackPositionResolver | None = resolve_derived_or_free_position,
) -> dict[str, Any]:
    """把组里的子图拆出来，回"改完的画布 + 拆了哪些"。

    **三步的性质完全不同，顺序也不能换：**

    1. **认主图与组**：主图不在、或它压根不属于任何组 → 什么都不做。没有这一步，
       后面 `members` 会退化成"整个画布上 groupId 都是 None 的节点"，一次点击
       拆掉半张画布。
    2. **认目标**：`image_ids_to_split` 里认得出的成员。**一个都认不出就早退并记日志**
       ——用户点了"拆开"却什么都没发生，日志是唯一能解释这件事的地方。
    3. **逐个拆**：清掉 `groupId` / `round`（这是"离开这个组"本身）、补生成元数据、
       定绝对落点、`meta.hidden` 置 false（**是显式置假值，不是删键**——隐藏是
       渲染端的判据，删了键与"从没设过"同义，凑巧也对，但那是巧合不是判据）。

    拆出来的节点**顺序跟着画布节点表**（不是跟着入参），`splitNodeIds` 如实回这个顺序；
    下标（落点用）跟着**入参顺序**。两者不是一回事，见 `resolve_split_target_ids`。

    最后一步是**补参考边**：回出来的 `canvas.edges` 是补过边的边表，
    `addedEdges` 单独带走这次新补的那几条（调用方拿它进广播）。

    落盘与广播不在本函数：那两件依赖本仓库没有的
    写入分级与事件总线，所以这里只回组装结果（形如 `graph_ops.delete_nodes`）。
    **没有替它们猜任何行为。**

    `derive_or_free_position`：主图没有当前模式位置时用的兜底落位器，签名与
    `resolveDerivedOrFreePosition` 一致（画布、源节点、模式、尺寸四参）。
    **默认就是真实现**（`incremental_layout.resolve_derived_or_free_position`，
    连同它依赖的五个件都在）——所以拆出来的节点即使主图没有位置，也会拿到一个
    "贴着源或画布空位"的落点。这个参数留着是为了测试能替身；显式传 None 又在缺位置时，
    宁可明确报错，不猜位置。
    """
    main = next((node for node in canvas["nodes"] if node.get("id") == node_id), None)
    if main is None:
        return _nothing_split(canvas)

    # 空串也按"没有组"处理。
    group_id = main.get("groupId") or None
    if not group_id:
        return _nothing_split(canvas)

    members = [node for node in canvas["nodes"] if node.get("groupId") == group_id]
    # 组里第一个没被隐藏的就是"可见主图"；全被隐藏时退回主图自己。
    visible_main = next(
        (member for member in members if _meta_of(member).get("hidden") is not True),
        main,
    )

    target_ids = resolve_split_target_ids(members, image_ids_to_split)
    if not target_ids:
        # Why 记日志：早退是静默的，用户看到的是"点了没反应"；日志是唯一的出口。
        logger.info(
            "[splitSubImages] node=%s no matching members for %s",
            slice_text(node_id, 0, LOG_NODE_ID_CHARS),
            _log_id_list(image_ids_to_split),
        )
        return _nothing_split(canvas)

    mode = canvas["mode"]
    main_position = _mode_position(main, mode)
    target_id_set = set(target_ids)

    updated_nodes: list[dict[str, Any]] = []
    next_nodes: list[CanvasNode] = []
    for node in canvas["nodes"]:
        if node.get("id") not in target_id_set:
            next_nodes.append(node)
            continue
        size = split_node_size(node, main)
        absolute_position = split_absolute_position(
            main_position, target_ids.index(node["id"]), size
        )
        if absolute_position is None:
            absolute_position = _resolve_fallback_position(
                canvas, node_id, mode, size, derive_or_free_position
            )
        detached = {
            **_without_group_and_round(node),
            "data": inherit_group_generation_meta(
                _data_of(node),
                _same_round_sources(members, node),
                [
                    visible_main.get("data"),
                    main.get("data"),
                    *_other_round_sources(members, node, visible_main, main),
                ],
            ),
            # 整份换掉：只留当前模式的位置。
            "positions": {mode: absolute_position},
            "meta": {**_meta_of(node), "hidden": False},
        }
        updated_nodes.append(detached)
        next_nodes.append(detached)

    if not updated_nodes:
        return _nothing_split(canvas)

    # 补参考边：逐个拆出来的节点，按**它自己的**参考 id 补边，
    # 边表**接着往下传**（前一个补出来的边，后一个的"已经有了"判据要看得到）。
    # 传给补边的是**拆完之后**那份节点表——
    # 拆分不动 id / assetId，所以这份与拆之前解出同样的节点；保持同一形状是为了结果一致。
    next_edges: list[CanvasEdge] = [*canvas["edges"]]
    canvas_with_detached = {**canvas, "nodes": next_nodes}
    added_edges: list[CanvasEdge] = []
    for detached in updated_nodes:
        reference_edges = append_reference_edges(
            canvas_with_detached,
            next_edges,
            detached["id"],
            # 读的是 `detached.data`，即**继承之后**的那份：
            # 继承会把 `backend` 与参考 id 一起带过来，两者都决定这里连不连边。
            read_connected_reference_ids(_data_of(detached)),
        )
        next_edges = reference_edges["edges"]
        added_edges.extend(reference_edges["addedEdges"])

    return {
        "canvas": {**canvas, "nodes": next_nodes, "edges": next_edges},
        "splitNodeIds": [node["id"] for node in updated_nodes],
        "removed": len(updated_nodes),
        "addedEdges": added_edges,
        "updatedNodes": updated_nodes,
    }


def _nothing_split(canvas: CanvasFile) -> dict[str, Any]:
    """三条早退路共用的空结果。**画布原样带回**（同一个对象）——调用方据此判断"没动过"。

    `addedEdges` 也占着位（恒为空表）：调用方不用为"这次拆没拆成"分两条路读它。
    """
    return {
        "canvas": canvas,
        "splitNodeIds": [],
        "removed": 0,
        "addedEdges": [],
        "updatedNodes": [],
    }


def _log_id_list(requested_ids: Sequence[str]) -> str:
    """把 id 列表截断后序列化成 JSON 文本。

    Why 连格式也保持一致：这条日志是"用户点了没反应"时唯一的第一手线索，排障的人会拿它
    去比对渲染端给的原始列表；`ensure_ascii=False` 是为了让中文 id 不至于变成一串转义。

    Why 截断走 `slice_text`：按 **UTF-16 码元**计数（见 `text_units` 模块头）
    ——与同一族里 `snippet` / `cap_line` 是同一条语义。id 里出现星平面字符的概率很低，
    但判据没有"概率低"这一档：这条日志是排障第一手线索，截断位置与渲染端看到的
    原始串对不上就是查错方向。
    """
    return json.dumps(
        [
            slice_text(requested, 0, LOG_REQUESTED_ID_CHARS)
            for requested in requested_ids
            if isinstance(requested, str)
        ],
        ensure_ascii=False,
    )


def _without_group_and_round(node: CanvasNode) -> dict[str, Any]:
    """摘掉 `groupId` 与 `round`：这是"已经不在组里"的标记本身。"""
    return {
        key: value for key, value in node.items() if key not in ("groupId", "round")
    }


def _meta_of(node: CanvasNode) -> Mapping[str, Any]:
    meta = node.get("meta")
    return meta if isinstance(meta, Mapping) else {}


def _data_of(node: CanvasNode) -> Mapping[str, Any]:
    """取节点的 data；缺键或非对象时回空对象。

    Why 比空值合并更严一点：`inheritGroupGenerationMeta` 开头就展开它，非对象会当场炸；
    而空值合并只挡 null/undefined。数据坏掉时"当成空对象继续"比整次拆分失败好。
    """
    data = node.get("data")
    return data if isinstance(data, Mapping) else {}


def _mode_position(node: CanvasNode, mode: str) -> Mapping[str, float] | None:
    """取节点在当前模式下的位置；没有这一模式时回 None。"""
    positions = node.get("positions")
    if not isinstance(positions, Mapping):
        return None
    position = positions.get(mode)
    return position if isinstance(position, Mapping) else None


def _same_round_sources(
    members: Sequence[CanvasNode], node: CanvasNode
) -> list[Any]:
    """同组、**同一轮**、且不是自己的成员的 `data`。

    Why 参考 id 只能从这一份里找：同一轮出的一组图共享参考图；换成另一轮的，
    就是一条假血缘。
    """
    return [
        member.get("data")
        for member in members
        if member.get("id") != node.get("id") and member.get("round") == node.get("round")
    ]


def _other_round_sources(
    members: Sequence[CanvasNode],
    node: CanvasNode,
    visible_main: CanvasNode,
    main: CanvasNode,
) -> list[Any]:
    """同组、**不同轮**、且既不是自己也不是可见主图/主图的成员的 `data`。

    Why 要把可见主图与主图排掉：它们已经由调用方显式排在源表最前面，
    这里再收一遍就成了重复项，源表凭空变长。
    """
    return [
        member.get("data")
        for member in members
        if member.get("id") != node.get("id")
        and member.get("round") != node.get("round")
        and member.get("id") != visible_main.get("id")
        and member.get("id") != main.get("id")
    ]


def _resolve_fallback_position(
    canvas: CanvasFile,
    node_id: str,
    mode: str,
    size: Mapping[str, float],
    resolver: FallbackPositionResolver | None,
) -> Mapping[str, float]:
    """主图缺位置时向兜底落位器要一个位置。

    两种"要不到"都要**明确失败**：没注入落位器、落位器回了非位置值。
    前者是本仓库没有那层落位器，后者是调用方违约——两种都不该让节点悄悄落到 (0,0)。
    """
    if resolver is None:
        message = (
            f"主图 {node_id} 在 {mode} 模式下没有坐标，且兜底落位器被显式关掉了"
            f"（derive_or_free_position=None）"
        )
        logger.error("[splitSubImages] %s", message)
        raise SplitFallbackPositionUnavailableError(message)
    position = resolver(canvas, node_id, mode, size)
    if not isinstance(position, Mapping):
        message = f"兜底落位器没有为 {node_id} 回一个位置，回的是 {type(position).__name__}"
        logger.error("[splitSubImages] %s", message)
        raise SplitFallbackPositionUnavailableError(message)
    return position
