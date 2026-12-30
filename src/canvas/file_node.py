"""非媒体文件节点：看哪种样式、占多大，以及怎么摆上画布。

`canvas/service.py` 的 `Canvas.create_file_node` 调这里的一组纯函数：按顺序
判样式、算尺寸、建节点或原地升级既有节点。

规则短，但**三档判据的先后顺序是承重的**，而且它有一条会**回话**的告警
（`width/height ignored in card mode`）——静默忽略一个尺寸参数，调用方会以为自己
设的尺寸生效了。所以带尺寸落进 card 时，尺寸照旧、但回一条 warning 给调用方。

三档：

```
有显式 viewMode        → 用它
否则给了宽或高         → preview     ← 给了尺寸就是要自定义大小，那只有 preview 支持
否则是 .html / .htm    → preview     ← HTML 要渲染，卡片样式装不下
否则                   → card
```

第三档的 `.html/.htm` 判定要一个**扩展名提取**，它自己有两处边界（见
`extract_extension` 的 docstring）。

后半段是"摆上画布"：建节点（`build_file_node`，带着 `extra_data` / `size_override`
去调 `build_media_node`）与**原地升级既有节点的形状**（`upgrade_file_node_shape`）。

⚠️ **服务方法把"形状"拆成三段独立判据**，每一段都是一条真实取值：

| 判据 | 不查的后果 |
|---|---|
| 调用方给了形状提示 | 没给提示也去比形状，于是每次调用都变成一次"升级" |
| 解析结果与既有形状不同 | 形状一样也写一次盘 |
| 既有节点存在 | 目标节点不在画布上时静默回一个不存在的 id |

最后那句 `if` 没有其他兜底：升级函数回了假值（目标 id 在画布上找不到了）时
**不返回**，继续往下建一个新节点——去重的那次短路整个作废。这是有意保留的行为，
不是漏写（见 `create_file_node` 的 docstring）。
"""

import math
from typing import Any, Mapping

from .errors import AssetNotPlaceableError, AssetNotTrackedError, MediaNodeError
from .media_node import build_media_node
from .models import CanvasFile
from .node_size import FILE_CARD_DEFAULT_SIZE, FILE_PREVIEW_MIN_SIZE, FILE_PREVIEW_SIZE

VIEW_MODE_CARD = "card"
VIEW_MODE_PREVIEW = "preview"

# 能当 file-node 摆上来的资产类型。
# 与 `canvas/media_node.py` 的 `MEDIA_ASSET_TYPES` 正好互补：那边是
# image/video/audio，这边只有 file；`text` / `table` 两条都不收（它们走各自的
# 写节点接口）。
FILE_ASSET_TYPE = "file"

# 响应里 `fileType` 的兜底值：取不到扩展名（空串）时回它——所以在
# `README.` / `.gitignore` 这种"没有扩展名"的文件上出网的是 `"file"`，不是 `""`。
FILE_TYPE_FALLBACK = "file"

# 走"预览"默认值的两种扩展名。
_HTML_EXTENSIONS = ("html", "htm")

# card 模式下忽略宽高时回给调用方的那句话。
CARD_MODE_SIZE_WARNING = (
    'width/height ignored in card mode — card frame is fixed at 350x76. '
    'Pass viewMode: "preview" to use a custom size.'
)


def extract_extension(file_path: str) -> str:
    """取文件名的扩展名，小写；取不到回空串。

    两处边界都在 `dot <= 0` 与末尾那个判断里：

    - **`dot <= 0` 而不是「没找到点」**：`.` 在**开头**时也回空串——
      `.gitignore` 是"没有扩展名的隐藏文件"，不是"扩展名是 gitignore"。
      写成只判「没找到」会把每个点开头的文件都认成某种扩展名。
    - **点不能在末尾**：`README.` 回空串，不回空串会让它匹配到一个空扩展名。
    - 只认**最后一个**点：`a.tar.gz` → `gz`。
    - 只看**最后一个斜杠之后**：路径里的点（`./a/b.txt`）不算。
    """
    base = file_path[file_path.rfind("/") + 1 :]
    dot = base.rfind(".")
    if dot <= 0 or dot == len(base) - 1:
        return ""
    return base[dot + 1 :].lower()


def _js_round(value: float) -> int:
    """四舍五入（.5 向上），不是 Python 的银行家舍入。同族三份：本文件与
    `canvas/node_size.py` 的 `js_round`、`canvas/thumbnail_service.py` 的同名
    函数——收编要改调用点，暂不合并。"""
    return math.floor(value + 0.5)


def resolve_file_view_mode(
    *, view_mode: Any = None, width: Any = None, height: Any = None, file_path: str = ""
) -> str:
    """三档判据，顺序不能换。

    **第二档在第三档之前**：给了宽或高就一定要 preview——因为 card 的框是固定的，
    尺寸参数只有在 preview 下才有意义。把顺序换过来，一个 `.txt` 带 `width: 800`
    会落到 card，然后尺寸被静默忽略。
    """
    if view_mode:
        return str(view_mode)
    if width is not None or height is not None:
        return VIEW_MODE_PREVIEW
    return VIEW_MODE_PREVIEW if extract_extension(file_path) in _HTML_EXTENSIONS else VIEW_MODE_CARD


def resolve_file_node_size(
    view_mode: str, *, width: Any = None, height: Any = None
) -> tuple[dict[str, int], list[str]]:
    """按样式算出尺寸，并回一份给调用方的告警。

    - **card**：尺寸是固定的 `FILE_CARD_DEFAULT_SIZE`；调用方若给了宽或高，
      **尺寸照旧、但回一条告警**——不静默忽略。
    - **preview**：`width` / `height` 缺省时分别取 820 / 480，然后各自**夹到下限**
      （`FILE_PREVIEW_MIN_SIZE`，320×200）。下限是两维各自的，不是等比缩放。

    Why 告警要回而不是只记日志：那是**调用方**能改的事（换成 preview 就行），
    写进服务端日志等于让它永远不知道。
    """
    warnings: list[str] = []
    if view_mode == VIEW_MODE_CARD:
        if width is not None or height is not None:
            warnings.append(CARD_MODE_SIZE_WARNING)
        return dict(FILE_CARD_DEFAULT_SIZE), warnings
    resolved_width = FILE_PREVIEW_SIZE["width"] if width is None else width
    resolved_height = FILE_PREVIEW_SIZE["height"] if height is None else height
    return (
        {
            "width": max(FILE_PREVIEW_MIN_SIZE["width"], _js_round(resolved_width)),
            "height": max(FILE_PREVIEW_MIN_SIZE["height"], _js_round(resolved_height)),
        },
        warnings,
    )


# ── 两条拒绝：码与 media-node 相同，措辞不同 ────────────────────────


class FileAssetNotTrackedError(AssetNotTrackedError):
    """这条路径上没有已入 vault 的资产。

    → 404 `ASSET_NOT_TRACKED`（与 media-node 那条**同一个码**）。

    Why 单独一个类而不是复用兄弟那一条：**第二句话不一样**——`canvas/errors.py` 的
    `AssetNotTrackedError` 说 `Import or generate the media into ...`（media-node 的
    措辞），这条说 `Import or upload the file into ...`。两句话都是出网的合约文本
    （客户端可能照这句给提示），而且说的是两件事：一个让你去**生成**媒体，一个让你去
    **上传**文件。

    Why 继承 `AssetNotTrackedError` 而不是另立一族：HTTP 契约**是同一个**
    （404 + 同一个码）。继承之后 `map_error_to_http` 那一句 `isinstance` 不用动，
    两边的状态码就不可能漂开。
    """

    def __init__(self, path: str) -> None:
        self.path = path
        # 越过兄弟那一层直接调 `MediaNodeError.__init__`（就是 `Exception.__init__`）：
        # `AssetNotTrackedError.__init__` 里那句消息写死了 media-node 的措辞。
        MediaNodeError.__init__(
            self,
            f'该路径上没有已入册的资产："{path}"。请先把该文件导入或上传到'
            "工作区资产库中，再重试。",
        )


class FileAssetNotPlaceableError(AssetNotPlaceableError):
    """资产的类型不是 `file`。

    → 400 `ASSET_TYPE_NOT_PLACEABLE`（与 media-node 那条**同一个码**）。

    Why 单独一个类：措辞与方向都相反——media-node 那条说"image/video/audio 之外
    都不行"，这条说"**只有** file 行"，并把你引到另外两条路（媒体投放 / 写节点）。
    """

    def __init__(self, asset_type: object) -> None:
        self.asset_type = asset_type
        MediaNodeError.__init__(
            self,
            f'类型为 "{asset_type}" 的资产不能作为文件节点放置。'
            "图片/视频/音频请使用媒体插入，原创文本/表格内容请使用 "
            "canvas_write_node。",
        )


# ── 既有节点记的形状 ────────────────────────────────────────────────


def existing_file_view_mode(data: Any) -> str:
    """既有节点记的样式；**只有恰好 `preview` 才算 preview**。

    Why 不是「空值兜底」、也不是真值判：`"PREVIEW"`、`""`、`1`、键缺席**一律回
    `card`**。这一格判的是"渲染端认不认这个值"，而渲染端只认那两个**字面量**——
    把一个 `"PREVIEW"` 原样回给调用方，它就会拿到一个渲染端根本不认的样式。

    Why 参数收 `Any`：它的入参是 `existing.data`，而 `existing` 来自从盘上读进来的
    画布，可能没有这一块，也可能它不是对象。
    """
    if isinstance(data, Mapping) and data.get("viewMode") == VIEW_MODE_PREVIEW:
        return VIEW_MODE_PREVIEW
    return VIEW_MODE_CARD


def existing_file_node_size(node: Any) -> Any:
    """既有节点的尺寸；`size` 缺席时回文件卡默认。

    两处判据细节：

    - **只看 `None`，不看真假**：`{width: 0, height: 0}` 是"给了值"，原样返回；
    - **`existing` 缺席时也回默认**（取不到 `size` 就落默认）。

    Why 返回 `Any`、不是 `Mapping`：这一格可能拿到一个**不是对象的** `size`
    （手改坏的画布），而后面逐个比三个维度时照样跑得下去——读不出来就当"读不到"。
    在这一层悄悄做一次"读不出来就当默认"的决定，会把"既有尺寸是个坏值"这件事
    从判据里抹掉——它本来就是**不相等**、该触发升级的。
    """
    size = node.get("size") if isinstance(node, Mapping) else None
    return dict(FILE_CARD_DEFAULT_SIZE) if size is None else size


def _size_dimension(size: Any, key: str) -> Any:
    """读尺寸对象的一个维度；不是映射时当读不到（`None`）。"""
    return size.get(key) if isinstance(size, Mapping) else None


def file_node_shape_differs(
    existing_view_mode: str,
    existing_size: Any,
    *,
    view_mode: str,
    size: Mapping[str, Any],
) -> bool:
    """这次解析出来的形状与既有节点的形状是不是两样。

    三处**逐个比**，不是"有没有给"：调用方给了形状提示、但解析结果与既有节点
    完全一致时，这一句为假——于是不写盘。
    """
    return (
        view_mode != existing_view_mode
        or size["width"] != _size_dimension(existing_size, "width")
        or size["height"] != _size_dimension(existing_size, "height")
    )


# ── 建节点 / 升级形状 ──────────────────────────────────────────────


def build_file_node(
    canvas: CanvasFile,
    asset: Mapping[str, Any],
    *,
    size: Mapping[str, Any],
    view_mode: str,
    position: Any = None,
    source_node_ids: Any = None,
    node_id: str | None = None,
    time: str | None = None,
) -> dict[str, Any]:
    """把一行 file 资产摆成节点。

    两个选项在这里被用上：

    - `extra_data` 里带这次解析的样式 → 落到节点的 `data.viewMode`；
    - `size_override=size` → 节点尺寸**不走等比缩放**。这一点在 file 资产上尤其
      要紧：它们的 metadata 里本来就没有 width/height，走等比缩放会算不出来——
      节点上连 `size` 键都不会有。

    回 `{canvas, node, addedEdges}`（与 `build_media_node` 同形）。
    """
    return build_media_node(
        canvas,
        asset,
        position,
        source_node_ids,
        node_id=node_id,
        time=time,
        extra_data={"viewMode": view_mode},
        size_override=size,
    )


def build_file_node_result(
    node_id: str,
    asset_id: str,
    extension: str,
    *,
    view_mode: Any,
    size: Any,
    reused: bool,
    warnings: list[str],
) -> dict[str, Any]:
    """出网的那一份：键与次序固定。

    三处细节：

    - **`fileType` 取扩展名、空则落 `FILE_TYPE_FALLBACK`**：取不到扩展名时回
      `"file"`；
    - **`warnings` 只在非空时出现**——空表等于没有，"缺键"与"空表"在这里是两回事；
    - `size` / `viewMode` **由调用方决定给哪一份**：升级/新建那两路给的是这次解析
      出来的，去重命中那一格给的是**既有节点记的**。
    """
    result: dict[str, Any] = {
        "nodeId": node_id,
        "assetId": asset_id,
        "fileType": extension or FILE_TYPE_FALLBACK,
        "viewMode": view_mode,
        "size": size,
        "reused": reused,
    }
    if warnings:
        result["warnings"] = warnings
    return result


def upgrade_file_node_shape(
    canvas: CanvasFile,
    primary_id: str,
    *,
    size: Mapping[str, Any],
    view_mode: str,
) -> CanvasFile | None:
    """既有节点原地换形状；找不到目标回 `None`。

    三处要说的：

    1. **回 `None` 不等于"什么也不做"**——调用方拿到假值之后**继续往下建一个新
       节点**。把它做成"回原画布"会让那一格变成静默的"升级失败，但也不新建"，
       调用方还以为自己要的样式生效了。
    2. **只改 `size` 与 `data.viewMode` 两处**：其余每一个字段（`positions` /
       `parentId` / `sizes` …）与节点数据里其余每一个键都原样保住。整块替换掉
       节点数据会把 `name` / `path` 这类指回资产的凭据抹掉。
    3. **键的次序**：`size` / `data` 保住它们在既有节点里的**原位**（原来没有才
       追加到末尾），Python 的 `{**target, ...}` 是同一件事。键次序进的是画布文件
       的字节。

    Why 搜的是**第一个**命中：同 id 出现两次本来就是坏画布，只动第一个。
    """
    nodes = canvas["nodes"]
    index = -1
    for candidate_index, node in enumerate(nodes):
        # Why 跳过不是对象的元素：对非对象读 `id` 会当场抛（一次 500）。手改坏的
        # 画布上按"匹配不上"处理更诚实——找不到目标本来就有一条明确定义的出路
        # （回 None → 调用方新建一个）。
        if isinstance(node, Mapping) and node.get("id") == primary_id:
            index = candidate_index
            break
    if index == -1:
        return None
    target = nodes[index]
    if not isinstance(target, Mapping):
        return None
    target_data = target.get("data")
    updated_data: dict[str, Any] = (
        dict(target_data) if isinstance(target_data, Mapping) else {}
    )
    updated_data["viewMode"] = view_mode
    updated_node = {**target, "size": size, "data": updated_data}
    new_nodes = list(nodes)
    new_nodes[index] = updated_node  # type: ignore[assignment]
    return {**canvas, "nodes": new_nodes}


__all__ = [
    "CARD_MODE_SIZE_WARNING",
    "FILE_ASSET_TYPE",
    "FILE_TYPE_FALLBACK",
    "FileAssetNotPlaceableError",
    "FileAssetNotTrackedError",
    "VIEW_MODE_CARD",
    "VIEW_MODE_PREVIEW",
    "build_file_node",
    "build_file_node_result",
    "existing_file_node_size",
    "existing_file_view_mode",
    "extract_extension",
    "file_node_shape_differs",
    "resolve_file_node_size",
    "resolve_file_view_mode",
    "upgrade_file_node_shape",
]
