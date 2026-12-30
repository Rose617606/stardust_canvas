"""把一行已入 vault 的媒体资产投影成画布节点。

画布媒体写面的一块。同一个入口**同时服务两个调用方**——`media-node`（媒体资产）与
`add-node`（渲染端拖拽）。两个调用方走的参数不一样：

| 参数 | 谁传 | 本模块 |
|---|---|---|
| `position` / `sourceNodeIds` | 两个都传 | 支持 |
| `options.extraData` / `sizeOverride` | `file-node` | **支持** |
| `replaceNodeId`（占位符原地填充） | 只有 `add-node` | **支持** |
| `options.targetNodeId`（补一条新→目标边） | 只有 `add-node` | **支持** |
| `options.origin`（广播标记） | 只有 `add-node` | **无对应物**——本仓库没有事件总线，见 `build_media_node` 的 docstring |

`media-node` 的路由（`CanvasMcpWriteService.createMediaNode`）一个都不传，
`file-node` 那条传的是空值与一个**只有那两个键**的 options，`add-node`
才传得到 `replaceNodeId` 与 `targetNodeId`——它曾被当作"遗留路由"，但渲染端
有七处调用，所以那两格有契约。

`extraData` / `sizeOverride` / `replaceNodeId` / `targetNodeId` 做成四个**可选**入参
（默认都不传 = media-node 的形状）：它们本来就是 `options` 上的可选字段，不是
四条平行的路。另有一点**刻意不搬**：`options.extraData.displaySize` 只在
`asset.type === "image"` 时被读，而传 extraData 的两个调用方一个是 file-node
（资产是 `file`，类型判断直接短路）、另一个是 `add-node`（它传的 options 只有
`origin` 与 `targetNodeId` 两个键）——这一格到现在仍然到不了，见
`build_media_node` 的 docstring。

三处必须照约定来、写岔了会静默错的地方：

1. **落位的键写死 `workflow`**，不是 `canvas.mode`。画布当前是 `freeform` 时，
   新节点照样只带一个 `workflow` 键。
2. **`size` 拿不到时那个键根本不出现**（尺寸计算回 `undefined`）。写成
   `size: None` 会往画布文件里写一个 `null`——而本项目的立身约定是
   "字段缺失 ≠ 值为 null"。
3. **`meta.cloneOf` 只在"画布上已经有同资产的 origin"时才出现**，判据走的是
   `build_asset_index`——那个索引**跳过克隆节点**。

依赖：`asset_projection`（资产行 → data）、`node_size`（尺寸）、`incremental_layout`
（落位）、`protocol`（资产索引、边 id）。
"""

import logging
import os
import posixpath
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from . import internal_storage
from .asset_projection import build_asset_node_data, media_type_to_node_type
from .constants import CANVAS_MODE_WORKFLOW, DERIVATION_EDGE_TYPE
from .errors import ProjectAssetAnchorUnavailableError
from .incremental_layout import (
    find_free_position,
    get_derived_node_position_from_canvas_multi,
)
from .models import CanvasEdge, CanvasFile, CanvasNode
from .node_size import compute_node_size, default_node_size_for_kind
from .protocol import build_asset_index, derive_edge_id
# Why 借 `value_semantics` 的这一个纯函数：本项目已经在那一处把"JS 真值 vs Python 真值"
# 的差异写清楚并测过了（空表与空对象在 JS 里是**真**）。这里另写一份迟早写偏
# ——判定"空串算不算给了"的判据只有一处才对。
from .value_semantics import is_truthy

logger = logging.getLogger(__name__)

# 能当画布媒体摆上来的三种资产类型。
# `text` / `table` 走各自的写节点接口，`file` 走 file-node，其余一概拒绝
# ——这条判据是一句显式的白名单，而不是"除了 text/table 之外都行"。
MEDIA_ASSET_TYPES: tuple[str, ...] = ("image", "video", "audio")

# 项目资产锚点目录。内部目录名由底座给；只有当前代 `.stardust` 一种。
PROJECT_ASSET_ANCHOR_DIR = internal_storage.internal_relative_subpath("project-assets")
PROJECT_ASSET_ANCHOR_DIRS: tuple[str, ...] = (PROJECT_ASSET_ANCHOR_DIR,)

# 路径里的反斜杠。`to_posix_relative` 只做这一件事。
_WINDOWS_SEPARATOR = "\\"
_POSIX_SEPARATOR = "/"


def to_posix_relative(base_dir: str | os.PathLike[str], abs_or_rel: str) -> str:
    """绝对或相对路径 → 相对工作区、正斜杠的路径。

    Why 这一步不能省：vault 的 `path` 列**只存 POSIX 路径**，查询按该列精确匹配。
    Windows 客户端拖进来的 `media\\one.png` 不做这一步就**查不到**——它不会报错，
    只会静默地"这个资产没入过库"。

    Why 跨盘符要兜：路径相对化在两端盘符不同时**回的是绝对路径**（不抛），而
    Python 的 `os.path.relpath` 会抛 `ValueError`。兜住并退回入参，得到相同结果。

    `abs_or_rel` 不是字符串时抛 `TypeError`：非字符串在路径判定上就是非法入参，
    响亮地失败。路由那一层已经用 DTO 的 `@IsString()` 把形状挡住了。
    """
    if os.path.isabs(abs_or_rel):
        try:
            rel = os.path.relpath(abs_or_rel, base_dir)
        except ValueError:
            # 只有 Windows 的跨盘符会走到这里（这格的约定输出是绝对路径）。
            rel = abs_or_rel
    else:
        rel = abs_or_rel
    return rel.replace(_WINDOWS_SEPARATOR, _POSIX_SEPARATOR)


def is_project_asset_anchor_path(value: Any) -> bool:
    """它是不是一条**项目资产锚点**路径。

    先把路径归一，再判结果是不是一条文件。四处排除：

    - 反斜杠先归一；
    - 绝对路径不是锚点（锚点相对工作区）；
    - 不在项目资产锚点目录之下的不是；
    - **目录自身、以及以斜杠结尾的都不是**（那不是一个文件）。

    Why 归一按 POSIX 语义：`./内部目录//project-assets/a.png`
    也要认出来。Python 的 `posixpath.normpath` 正是这个语义（**不能用 `os.path.normpath`**
    ——它在 Windows 上会把分隔符换成反斜杠，后面那句前缀判据就再也匹配不上了）。
    """
    if not isinstance(value, str):
        return False
    posix = value.replace(_WINDOWS_SEPARATOR, _POSIX_SEPARATOR)
    if not posix or posix.startswith(_POSIX_SEPARATOR):
        return False
    normalized = posixpath.normpath(posix)
    if not any(
        normalized.startswith(anchor + _POSIX_SEPARATOR)
        for anchor in PROJECT_ASSET_ANCHOR_DIRS
    ):
        return False
    if normalized in PROJECT_ASSET_ANCHOR_DIRS or normalized.endswith(_POSIX_SEPARATOR):
        return False
    return True


def resolve_placement_lookup_path(normalised_path: str) -> str:
    """查 vault 用的路径。

    非锚点路径**原样通过**——这是绝大多数调用走的那一格。

    锚点路径那一格，需要把锚点**物化成一份工作区快照**再往下走：记录到画布上的
    必须是在**摆放那一刻**钉住的字节，否则 Project 换一次内容，节点就会改认到
    新字节上。那套东西（项目资产库 `project-assets.sqlite`、锚点事件账本）
    本仓库**一行都没有**。

    Why 这里明确报错而不是原样放行：放行的话，锚点路径会在 vault 里查不到，
    调用方拿到的是 **404「这个资产没入过库」**——一个**指错方向**的诊断
    （用户明明有这条路径，缺的是服务端那套物化）。宁可响亮地失败，不猜。
    """
    if not is_project_asset_anchor_path(normalised_path):
        return normalised_path
    logger.error(
        "project asset anchor placement is not supported yet: %s", normalised_path
    )
    raise ProjectAssetAnchorUnavailableError(normalised_path)


def normalize_source_node_ids(source_node_ids: Any) -> list[Any] | None:
    """源 id 归一：缺席 → None；单个 → 一格表；空表 → **None**。

    Why 空表要塌成"没有"：空数组不是"一串空源"，是"没有源"。真假判断只区分
    缺席与空串，长度判断才把空表收成"没有"——塌成同一个值之后下游只有一种形状
    要处理。
    """
    if source_node_ids is None:
        return None
    if isinstance(source_node_ids, (list, tuple)):
        candidates = list(source_node_ids)
    else:
        candidates = [source_node_ids]
    return candidates if len(candidates) > 0 else None


def source_node_ids_supplied(source_node_ids: Any) -> bool:
    """调用方到底给没给 `sourceNodeIds`——**JS 真值**那一套。

    JS: `null` / `undefined` / `""` 为假，**空数组为真**（它会一路进
    `ensureDerivationEdges`，再被 `normalizeSourceNodeIds` 收成"没有源"而早退）。

    Why 不按 Python 的 `bool()` 写：`bool([])` 为假，于是"空数组"这一格在**这里**
    就被跳过了。结果今天相同（那条路本来也不落盘），但判据与约定对齐之后，
    哪天 `ensureDerivationEdges` 的早退变了，两边不会分叉成两种行为。
    """
    if source_node_ids is None:
        return False
    if isinstance(source_node_ids, (str, bytes)) and len(source_node_ids) == 0:
        return False
    return True


def add_node(canvas: CanvasFile, node: CanvasNode) -> CanvasFile:
    """追加一个节点；**同 id 已经在了就什么都不做**。

    Why 判重是"整个不加"而不是"替换"：同 id 撞上意味着调用方算错了 id，
    覆盖会把画布上那份**服务端拥有**的状态（生成状态、重试载荷）抹掉。
    """
    if any(existing.get("id") == node.get("id") for existing in canvas["nodes"]):
        return canvas
    return {**canvas, "nodes": [*canvas["nodes"], node]}


def primary_node_id(canvas: CanvasFile, asset_id: str) -> str | None:
    """画布上这个资产的 **origin** 节点 id；没有则 `None`。

    索引跳过克隆节点，所以这一句回答的是"**有没有主身份**"，不是"画布上有没有
    这个资产"。

    Why 包一层兜底：`build_asset_index` 把 `assetId` 当**字典键**，而画布是从磁盘
    读进来的——一个手改坏的行（`assetId` 写成对象或数组）会让它当场 `TypeError`。
    这一格**不该抛**：坏行只是永远匹配不上，**其余行照常命中**。

    所以兜底分两步、顺序不能换：先按常规写法算（正常路径上结果相同）；
    真撞上坏行时，把**读得出字符串 assetId 的行**挑出来重算一次——坏行被跳过、
    好行照旧参与，结果不变。拿一个 500（或"一行坏数据把整次去重废掉"）去换它，
    是拿一行手改坏的 JSON 判了整个工作区。

    防御放在这里而不是改 `protocol.build_asset_index`：那个模块是 2A/2B 已合并的
    读面依赖，为一个新调用方的边界改它不划算
    （对这类"顺手搬家"的取舍是同一条判据）。
    """
    try:
        return build_asset_index(canvas["nodes"]).get(asset_id)
    except TypeError:
        logger.warning(
            "canvas holds a non-string assetId; skipping those rows while indexing assets"
        )
        readable_nodes = [
            node
            for node in canvas["nodes"]
            if isinstance(node.get("assetId"), str) or not node.get("assetId")
        ]
        return build_asset_index(readable_nodes).get(asset_id)


def _now_iso() -> str:
    """ISO-8601 毫秒精度 + `Z` 的形状：`2026-09-20T12:34:56.789Z`。

    Why 不用 `datetime.isoformat()` 的默认形状：那会给出 `+00:00` 后缀与微秒
    （6 位小数），与 `Z` + 毫秒（3 位）不是同一个字符串。这个值落在边的
    `data.time` 上、进画布文件，改了形状就是改了文件字节。
    """
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def add_derivation_edges(
    canvas: CanvasFile,
    target_id: str,
    source_ids: Sequence[str] | None,
    time: str | None = None,
) -> dict[str, Any]:
    """从一串源指向 `target_id` 补派生边，回 `{canvas, addedEdges}`。

    四条跳过，每条都对应一种真实输入：

    - **源缺席或空表** → 一条不加；
    - **源就是目标自己** → 自我边在这套模型里没有意义；
    - **同一个源给了两遍** → 同端点对只加一条；
    - **画布上没有这个源** → 硬连一条指向不存在节点的边，整份画布就**存不回去**了
      （第一道闸的 `dangling-edge-endpoint`）。

    去重查的是**边 id**（`existing_edge_ids`），而边 id 就是端点对拼出来的
    （`derive_edge_id`）——所以"已经有了"这件事是算出来的，不必查重。

    Why 没加任何边时**原样回同一个画布对象**：调用方（`ensureDerivationEdges`）
    拿它判"要不要落盘"——一份内容相同的拷贝会让那次判断变成"要"。
    """
    if not source_ids:
        return {"canvas": canvas, "addedEdges": []}
    resolved_time = _now_iso() if time is None else time

    node_ids = {node.get("id") for node in canvas["nodes"]}
    existing_edge_ids = {edge.get("id") for edge in canvas["edges"]}
    seen_sources: set[Any] = set()
    added_edges: list[CanvasEdge] = []
    for source_id in source_ids:
        if source_id == target_id:
            continue
        # `seenSources` 是 Set：不可哈希的形状（列表 / 对象）在 JS 的 Set 里也进得去，
        # Python 这边会当场抛——按"匹配不上"处理。
        try:
            if source_id in seen_sources:
                continue
            seen_sources.add(source_id)
        except TypeError:
            continue
        if source_id not in node_ids:
            continue
        edge_id = derive_edge_id(source_id, target_id)
        if edge_id in existing_edge_ids:
            continue
        existing_edge_ids.add(edge_id)
        added_edges.append(
            {
                "id": edge_id,
                "source": source_id,
                "target": target_id,
                "type": DERIVATION_EDGE_TYPE,
                "data": {"time": resolved_time},
            }
        )
    if not added_edges:
        return {"canvas": canvas, "addedEdges": added_edges}
    return {
        "canvas": {**canvas, "edges": [*canvas["edges"], *added_edges]},
        "addedEdges": added_edges,
    }


def ensure_derivation_edges(
    canvas: CanvasFile,
    source_node_ids: Any,
    target_id: str,
    time: str | None = None,
) -> dict[str, Any]:
    """幂等补边：归一源之后交给 `add_derivation_edges`。

    Why 单独一个入口：去重命中（资产已经在画布上）那一路**不建节点**，但调用方
    仍然要那几条链接。它被做成一个独立入口——自己**取一次锁、读一次画布、
    落一次盘、发一次广播**，全为了"只补边"这件事。
    """
    source_list = normalize_source_node_ids(source_node_ids)
    if not source_list:
        return {"canvas": canvas, "addedEdges": []}
    return add_derivation_edges(canvas, target_id, source_list, time)


def _resolve_position(
    canvas: CanvasFile,
    asset_type: Any,
    position: Any,
    source_id_list: Sequence[Any] | None,
) -> Mapping[str, Any]:
    """新节点摆哪。

    两级：

    1. 调用方给了 `position` → 原样用（**一个数都不改**）；
    2. 没给 → 先试"贴着源派生"（`verticalStacking: true`），试不出来再"在画布上找空位"。

    Why 第 2 级的兜底尺寸是 `default_node_size_for_kind(asset_type)` 而不是
    `compute_node_size(...)`：前者是**卡片形状**（图片卡 350×350），后者是资产原始比例。
    落位算的是"这块地方占多大"，占的是卡片的位置。这一格与节点最终 `size`
    是两个不同的值，别合并。

    Why 判"给了 position"按**是不是对象**、不按真假：JS 的对象一律为真（`{}` 也是），
    Python 的 `{}` 为假。路由的 DTO 保证这里只可能是对象或 null
    （`@ValidateNested()` + `@Type()`）。
    """
    if isinstance(position, Mapping):
        return position
    default_size = default_node_size_for_kind(asset_type)
    node_ids = {node.get("id") for node in canvas["nodes"]}
    present_source_ids = [
        source_id for source_id in (source_id_list or []) if source_id in node_ids
    ]
    derived_position = None
    if present_source_ids:
        derived_position = get_derived_node_position_from_canvas_multi(
            canvas,
            present_source_ids,
            canvas["mode"],
            {
                "fallbackSourceSize": default_size,
                # 垂直增量堆叠（追加在最后一个兄弟下面，探底→探右）——与占位符、
                # 生成结果两条路的摆法一致，好让每个派生节点都码进同一列。
                "verticalStacking": True,
            },
        )
    if derived_position is not None:
        return derived_position
    return find_free_position(canvas["nodes"], canvas["mode"], default_size)


def fill_placeholder_node(
    canvas: CanvasFile,
    replace_node_id: str,
    *,
    node_type: Any,
    asset_id: Any,
    size: Mapping[str, Any] | None,
    data: Mapping[str, Any],
) -> dict[str, Any] | None:
    """占位符**原地填充**：同 id、同位置，只换内容。

    回 `{canvas, node}`；画布上没有这个 id 时回 `None`（调用方按约定追加一个新节点
    并记一条 warning）。填充这一段整块是一个条件分支，所以"找不到目标"
    只有一种出口：掉出去走追加分支。

    三处按约定来、写岔了会静默错的地方：

    1. **`isEmpty` 无论真假都摘**。它是"这张卡还是空的"标记，
       填好了还留着，渲染端就一直显示占位符的样子。
    2. **`size` 算不出来时是"键消失"而不是 `size: null`**（写成 `undefined` 后
       序列化时被丢掉）。也就是说目标原来那个尺寸**被抹掉**。
       本项目的立身约定是"字段缺失 ≠ 值为 null"，所以这里 `pop` 而不是赋 `None`。
    3. **键的次序是"目标自己的次序"，新键追加在表尾**（对象展开语义）：
       `{...target, type, assetId, size, data}` 里已有的键**只覆盖值、不改位置**，
       缺的键才按 `type → assetId → size → data` 的次序追加。Python 的
       `dict[k] = v` 语义相同，所以按同一写法即可——**别重排成新节点的字面量次序**。
    """
    for index, node in enumerate(canvas["nodes"]):
        # 非对象的元素（手改坏的画布）取不到 `id`，只是匹配不上，
        # 这里同样按"匹配不上"跳过——不要让它变成一次 500。
        if not isinstance(node, Mapping) or node.get("id") != replace_node_id:
            continue
        # 摘掉 `isEmpty`，其余键原样保留：
        updated: dict[str, Any] = {
            key: value for key, value in node.items() if key != "isEmpty"
        }
        updated["type"] = node_type
        updated["assetId"] = asset_id
        if size is None:
            updated.pop("size", None)
        else:
            updated["size"] = size
        updated["data"] = data
        nodes = list(canvas["nodes"])
        nodes[index] = updated
        return {"canvas": {**canvas, "nodes": nodes}, "node": updated}
    return None


def build_media_node(
    canvas: CanvasFile,
    asset: Mapping[str, Any],
    position: Any = None,
    source_node_ids: Any = None,
    *,
    node_id: str | None = None,
    time: str | None = None,
    extra_data: Mapping[str, Any] | None = None,
    size_override: Mapping[str, Any] | None = None,
    replace_node_id: Any = None,
    target_node_id: Any = None,
) -> dict[str, Any]:
    """占位符原地填充 → 造节点 → 追加 → 补派生边。

    回 `{canvas, node, addedEdges}`。调用方只需要节点 id；另两样在调用方一侧是就地
    广播的，本仓库没有事件总线，所以随结果一起带走
    （与 `graph_ops.delete_nodes` 同形）。

    `node_id` / `time` 是给测试用的接缝，默认走真随机 id 与当前时刻。

    `extra_data` / `size_override` 就是 `options` 上那两个键：前者逐键并进 `data`
    （值不是 `undefined` 才并），后者**顶掉**等比缩放。两个都不传时行为不变。

    **节点键的次序按对象字面量的写法**：id / type / positions / size / assetId /
    data / meta。键次序进的是画布文件的字节。

    ⚠️ 尺寸有三级：`size_override ?? data_display_size ?? compute_node_size(...)`。
    中间那一级（`options.extraData.displaySize`）**本仓库不搬**——它只在
    `asset.type === "image"` 时被读，而传 `extraData` 的两个调用方
    一个是 file-node（资产是 `file`）、另一个 `add-node` 的 options 里根本没有
    `extraData` 这个键。

    `replace_node_id` / `target_node_id` 就是那两个可选参数，
    **判据是 JS 真值**（`is_truthy`，空串等于没给）：

    - `replace_node_id` 命中时**整块短路**（return 在补边之前）——
      不加源边、不看 `target_node_id`，`addedEdges` 回空表；
    - 没命中时记一条 warning 再走追加分支；
    - `target_node_id` 在追加分支的最后补一条 `新节点 → 目标` 的派生边，
      目标不在画布上就一条不加（硬连悬空边会让整份画布存不回去）。

    **还有一样本仓库没有对应物的东西**：`options.origin`——它只往 `canvas:updated`
    广播的载荷里加一个 `origin` 字段（渲染端拿它决定要不要弹"新节点已就绪"的
    提示）。本仓库没有事件总线，也没有渲染端，
    所以这个入参在本模块**不存在**——照实记录，不半搬。
    """
    source_id_list = normalize_source_node_ids(source_node_ids)
    resolved_position = _resolve_position(canvas, asset.get("type"), position, source_id_list)

    node_type = media_type_to_node_type(asset.get("type"))
    metadata = asset.get("metadata")
    metadata = metadata if isinstance(metadata, Mapping) else {}
    asset_width = metadata.get("width")
    asset_height = metadata.get("height")

    data = build_asset_node_data(asset, extra_data)
    resolved_size = (
        size_override
        if size_override is not None
        else compute_node_size(asset_width, asset_height)
    )

    asset_id = asset.get("id")

    # ── 占位符原地填充 ──────────────────────────────────────────
    # `if (replaceNodeId)`——JS 真值，空串（DTO 允许，没有 `@IsNotEmpty()`）
    # 等于没给。
    if is_truthy(replace_node_id):
        filled = fill_placeholder_node(
            canvas,
            replace_node_id,
            node_type=node_type,
            asset_id=asset_id,
            size=resolved_size,
            data=data,
        )
        if filled is not None:
            # ⚠️ **在这里 return**：这一支在补派生边之前就回去了，
            # 所以源边与目标边都不补。别"补全"。
            return {
                "canvas": filled["canvas"],
                "node": filled["node"],
                "addedEdges": [],
            }
        # 措辞与既定那条 warning 相同，好让排障时能对得上。
        logger.warning(
            "[canvas-placeholder] media node fill target missing id=%s"
            " assetId=%s — appending a NEW node instead",
            replace_node_id,
            asset_id,
        )

    resolved_node_id = str(uuid.uuid4()) if node_id is None else node_id
    node: dict[str, Any] = {
        "id": resolved_node_id,
        "type": node_type,
        # **写死的 `workflow`**：不是 `canvas.mode`。这一格在 freeform 画布上会让
        # 新节点读不到位置——这是既定行为，别改。
        "positions": {CANVAS_MODE_WORKFLOW: resolved_position},
    }
    # `size` 缺席时**不写这个键**：对象字面量里是 `size: undefined`，
    # 序列化时键消失。
    if resolved_size is not None:
        node["size"] = resolved_size
    node["assetId"] = asset_id
    node["data"] = data
    # `...originNodeId ? { meta: { cloneOf } } : {}`：画布上已经有
    # 同资产的 **origin** 时，新来的这张降级成克隆。索引跳过克隆节点，所以
    # "已经有 origin"这句话只能由 `build_asset_index` 回答。
    origin_node_id = primary_node_id(canvas, asset_id)
    if origin_node_id:
        node["meta"] = {"cloneOf": origin_node_id}

    updated_canvas = add_node(canvas, node)  # type: ignore[arg-type]
    with_edges = add_derivation_edges(updated_canvas, resolved_node_id, source_id_list, time)
    updated_canvas = with_edges["canvas"]

    # ── 目标节点：补一条 `新节点 → 目标` ─────────────────────────
    # 方向别写反：`add_derivation_edges(canvas, target_id, source_ids)` 的第二个参数是
    # **目标**，所以边从刚建好的新节点指向 `targetNodeId`（"这张参考图挂在那张
    # 视频卡上"）。目标不在画布上就一条不加——悬空边会让整份画布存不回去。
    target_edges: list[CanvasEdge] = []
    if is_truthy(target_node_id) and any(
        isinstance(existing, Mapping) and existing.get("id") == target_node_id
        for existing in updated_canvas["nodes"]
    ):
        with_target = add_derivation_edges(
            updated_canvas, target_node_id, [resolved_node_id], time
        )
        updated_canvas = with_target["canvas"]
        target_edges = with_target["addedEdges"]

    return {
        "canvas": updated_canvas,
        "node": node,
        # `allAddedEdges = [...addedEdges, ...targetEdges]`——
        # 次序是源边在前、目标边在后。
        "addedEdges": [*with_edges["addedEdges"], *target_edges],
    }


# ── 依赖包：vault 还没落地（同 `NodeDetailDeps` 的处置）────────────


@dataclass
class MediaNodeDeps:
    """三条摆放路由（`media-node` / `file-node` / `add-node`）共用的 vault 替身。

    Why 做成注入包而不是直接读全局：**资产行的源是 vault**（SQLite 的
    `assets` 表），而 vault 还没落地。这一层的要求本来就只有两句查询，按它们
    做成"可注入、默认空"即可：**资产行缺席时抛 NotFound**，所以空 vault 上的
    诚实行为是 404，不是编一个资产出来。
    这与 `NodeDetailDeps.asset_by_id` 的处置是同一条判据。

    两条查询**不是彼此的别名**，是两个独立方法（同一个 `AssetStore` 上）：

    | 字段 | 查询 | 谁在用 | 键的形状 |
    |---|---|---|---|
    | `asset_by_path` | 按 `path` 列精确匹配 | `media-node`、`file-node` | **相对工作区、正斜杠**的路径（`to_posix_relative` 的产物） |
    | `asset_by_id` | 按资产主键 `id` 查 | `add-node` | 资产自己的 `id` |
    """

    asset_by_path: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    asset_by_id: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)

    def get_asset_by_path(self, path: str) -> Mapping[str, Any] | None:
        return self.asset_by_path.get(path)

    def get_asset_by_id(self, asset_id: str) -> Mapping[str, Any] | None:
        return self.asset_by_id.get(asset_id)


__all__ = [
    "MEDIA_ASSET_TYPES",
    "PROJECT_ASSET_ANCHOR_DIR",
    "PROJECT_ASSET_ANCHOR_DIRS",
    "MediaNodeDeps",
    "add_derivation_edges",
    "add_node",
    "build_media_node",
    "ensure_derivation_edges",
    "fill_placeholder_node",
    "is_project_asset_anchor_path",
    "normalize_source_node_ids",
    "primary_node_id",
    "resolve_placement_lookup_path",
    "source_node_ids_supplied",
    "to_posix_relative",
]
