r"""播放路由的服务层 —— 文件域的取视频回放入口。

## 这一层只干两件事

| 函数 | 干什么 |
|---|---|
| `resolve_playback_source` | `source` → **工作区/资产库里的绝对文件路径** |
| `parse_playback_max_height` | `maxHeight` → `144…1080` 的整数（缺省 **1080**） |

剩下的（stat、扩展名、ffmpeg、缓存）**不在这里**：那半段已经拆成
`canvas.video_stream_service.VideoStream.get_video_playback_for_absolute_path`，
本模块**只 import 调用**（那份已有独立测试覆盖，不在本模块改动范围）。

## 与视频流那条的**第一处**不同：入参是一个 **URL**，不是路径

判据：把 `source` 按 WHATWG URL 解析（基址 `http://stardust.local`）取出 `pathname`；
以 `/files/id/` 开头的走**资产库**，以 `/files/` 开头的走**工作区**，两者都不是 → 400
`视频回放源必须使用本地文件路由`。

视频流那条拿到的是**路径串**（`?path=a/b.mp4`），直接 `safeResolve`；这条拿到的是
**URL**，先按 WHATWG 规则取出 `pathname` 再判前缀。两处差别**每一处都改变结局**：

| 输入 | 这条（`video-playback`） | 视频流那条（`video-stream`） | 为什么 |
|---|---|---|---|
| `http://localhost:3000/files/a.mp4` | `/files/a.mp4` → 取文件 | 拿整串当路径名 → 去找一个叫 `http:` 的目录 | 这条取 `pathname` |
| `\files\a.mp4` | `/files/a.mp4` → 取文件 | 反斜杠路径 → 越界/找不到 | 特殊 scheme 的分隔符规则 |
| `..%2F..%2Fx.mp4` | 解成 `../../x.mp4` → **400 越界** | 同（两条都过 `decodeURIComponent` + `safeResolve`） | 这一格两条同 |
| `/files/id/<id>` | 去**资产库**查 | `files` 下找个叫 `id` 的目录 | 这条多一整支资产路由 |

判据层（`new URL(...).pathname`）单开在 `canvas/url_path_norm.py`：那份的期望值来自 node 真跑
（完整总表），不在本模块里重推一遍。

## 与视频流那条的**第二处**不同：`maxHeight` 默认 **1080**，不是 480

判据：给了 → 按十进制整数解析（`parseInt(…, 10)`）后夹取到 `144…1080`；没给或解析
不出有限数 → **1080**。

⚠️ **不能复用 `video_stream_service.parse_max_height`**：那个函数的默认值 480 写死在
**三处**（没给 / `parseInt` 得 NaN / float64 溢出），而这一条三处都该是 1080。
改那个函数会同时改掉视频流那条的行为（那条已有独立测试覆盖、不在本模块改动范围）——
所以这里重写一份、**共用同一批常量与同一个 `js_parse_int`**（判据不重复实现，
只有默认值这一个参数不同）。见 `parse_playback_max_height` 的 docstring。

## 与视频流那条的**第三处**不同：多一格 503

两条路都可能在 ffmpeg 作业门前排到队尾，但**只有这一条**把
`ThumbnailBusyException` 接住翻成 503 + `Retry-After: 2`；视频流那条让它冒泡给异常过滤器。
两条路由的 503 因此**长得不一样**（见 `server/routers/video_playback.py` 的接线）。

## 未实现的两格（已记录）

- **`signal` / `AbortController`**：浏览器断开时本可以中止
  ffmpeg 子进程。本仓库全仓没有把这个信号往下传的通道（`video_stream_service`
  的 docstring 也记录过同一句）。**取舍只在"用户中途关掉页面"时生效**：
  本实现会让它跑完（白烧一次 CPU，产物仍进缓存、下次命中）。
- **`cacheRoot`**（`void 0`）：这条传的是 `undefined`，
  于是缓存目录落到 `<baseDir>/.stardust/.video-streams`——`video_stream_service`
  已经按这个概念实现，**这一格没有差异**（已在那边记录，这里确认一次）。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Final

from canvas.url_path_norm import InvalidUrlError, url_pathname
from canvas.video_stream_service import MAX_MAX_HEIGHT, MIN_MAX_HEIGHT

logger = logging.getLogger(__name__)

# ── 常量 ───────────────────────────────────────────────────────────

# `res.status(503).set("Retry-After", "2")` 的 503 —— 体在路由层。
# ⚠️ 与 `thumbnail.BUSY_STATUS_CODE` 是同一个数、同一句文案，但这边**不改那个模块**，
# 所以就地写一份并注明出处（路由层用的是 `thumbnail._busy_response`，见那边的注释）。
BUSY_STATUS_CODE: Final = 503

# `if (!source) throw new BadRequestError("source query parameter is required")`。
SOURCE_REQUIRED_MESSAGE: Final = "source query parameter is required"

# 六句 BadRequest / NotFound 文案。
INVALID_SOURCE_MESSAGE: Final = "Invalid video playback source"
MALFORMED_ASSET_ID_MESSAGE: Final = "资产 id 格式非法"
INVALID_ASSET_ID_MESSAGE: Final = "Invalid asset id"
ASSET_NOT_FOUND_MESSAGE: Final = "找不到该资产"
MALFORMED_PATH_MESSAGE: Final = "视频路径格式非法"
NOT_LOCAL_ROUTE_MESSAGE: Final = "视频回放源必须使用本地文件路由"

# `safeResolve` 拒了那格：这句文案与 `/files/`、`/api/thumbnail`、
# `/api/asset/video-stream` 四条路**同一句**。
PATH_TRAVERSAL_MESSAGE: Final = "检测到路径越界"

# 三个前缀。
ASSET_ID_ROUTE_PREFIX: Final = "/files/id/"
FILES_ROUTE_PREFIX: Final = "/files/"

# 借来的解码器认的是 `/files/` 前缀的**字节形**（`media_files.FILES_ROUTE_PREFIX`）。
# 同一手法在 `server/routers/thumbnail.py` 的 `_BORROWED_FILES_PREFIX` 已经用过一次。
_BORROWED_FILES_PREFIX: Final = b"/files/"

# `Number.parseInt(...) ? … : 1080` ——本路由的缺省高度。
# ⚠️ **与视频流那条的 480 是两个数**，见模块 docstring。
DEFAULT_MAX_HEIGHT: Final = 1080

# `"资产 id 格式非法"` 那句判据里的 `/`。
_FORBIDDEN_IN_ASSET_ID: Final = "/"


# ── 域异常 ─────────────────────────────────────────────────────────
#
# Why 每条一句、各立一类：失败面就是**六种不同的 message**
# （用户/前端靠它区分"你路径写错了"与"这个资产没了"）。
# 合成一类再带参数，就丢了"哪一句"这个信息，测试也只能断言"是个 400"。
#
# ⚠️ 与 `video_stream_service` 那一族**不共用基类**：两条路由的失败集合不同
# （这条多四句资产/URL 的、少"扩展名不支持"那句的归属），硬合成一棵树
# 只会让路由层的 `except` 顺序变成隐式契约。共用的是**出网形状**（路由层负责）。


class VideoPlaybackError(Exception):
    """这条路线所有"已知失败"的基类。"""


class PlaybackInvalidSourceError(VideoPlaybackError):
    """`new URL(source, base)` 抛了 → 400 `Invalid video playback source`。"""

    def __init__(self) -> None:
        super().__init__(INVALID_SOURCE_MESSAGE)


class PlaybackMalformedAssetIdError(VideoPlaybackError):
    """`decodeURIComponent(assetId)` 抛了 → 400 `资产 id 格式非法`。"""

    def __init__(self) -> None:
        super().__init__(MALFORMED_ASSET_ID_MESSAGE)


class PlaybackInvalidAssetIdError(VideoPlaybackError):
    """空 id、或 id 里带 `/` → 400 `Invalid asset id`。"""

    def __init__(self) -> None:
        super().__init__(INVALID_ASSET_ID_MESSAGE)


class PlaybackAssetNotFoundError(VideoPlaybackError):
    """资产库查不到 → 404 `找不到该资产`。"""

    def __init__(self) -> None:
        super().__init__(ASSET_NOT_FOUND_MESSAGE)


class PlaybackMalformedPathError(VideoPlaybackError):
    """`decodeURIComponent(relativePath)` 抛了 → 400 `视频路径格式非法`。"""

    def __init__(self) -> None:
        super().__init__(MALFORMED_PATH_MESSAGE)


class PlaybackPathTraversalError(VideoPlaybackError):
    """`safeResolve` 拒了 → 400 `检测到路径越界`。"""

    def __init__(self) -> None:
        super().__init__(PATH_TRAVERSAL_MESSAGE)


class PlaybackNotLocalRouteError(VideoPlaybackError):
    """`pathname` 既不是 `/files/id/` 也不是 `/files/` → 400。"""

    def __init__(self) -> None:
        super().__init__(NOT_LOCAL_ROUTE_MESSAGE)


# ── 纯函数：控制器那一格 ────────────────────────────────────────────


def parse_playback_max_height(raw_value: object) -> int:
    r"""`maxHeight` → `144…1080` 的整数；没给/解析不出 → **1080**。

    判据：给了 → 按十进制整数解析（`parseInt(…, 10)`）；有限数夹取到 `144…1080`，
    没给或解析不出有限数 → **1080**。

    与 `video_stream_service.parse_max_height` **同形、只差默认值**（那边 480），
    所以判据（`js_parse_int` 的前缀截断 / 前导空白 / 数组强转、夹取用的
    `MIN_MAX_HEIGHT` / `MAX_MAX_HEIGHT`）**全部复用**，只有默认值这一个字面量本地化。

    Why 不复用那个函数（那才是最省事的写法）：它的默认值 480 写死在**三处**——
    没给、`parseInt` 得 NaN、float64 溢出——改它就会同时改掉视频流那条的行为，
    而那条已有独立测试覆盖、不在本模块改动范围。重写 13 行换两条路由互不牵连，值。

    ⚠️ **超长数字串那一格**与视频流那条同源：`parseInt("9"×400, 10)` 得到
    `Infinity` → 不有限 → 1080（真跑核对过）；本仓库共用的 `js_parse_int`
    在 `int(float(...))` 上抛 `OverflowError`（→ 500）。这里接住当 `None`（= NaN）处理，
    **结果与视频流那条的判据一致**。共用的那个函数不在本模块改动范围，未改——这一格
    差异已在本 docstring 说明。
    """
    # 函数内 import：与 `video_stream_service.parse_max_height` 同一手法
    # （那边也是函数内的），免得在模块加载期把 `canvas.*` 的导入顺序钉死。
    from canvas.files_read_service import js_parse_int

    if raw_value is None or raw_value == "" or raw_value == []:
        return DEFAULT_MAX_HEIGHT
    try:
        requested = js_parse_int(raw_value)
    except OverflowError:
        # 见 docstring：这一格溢出后按"不有限"处理 → 1080。
        logger.debug("maxHeight overflowed float64: %r", raw_value)
        return DEFAULT_MAX_HEIGHT
    if requested is None:
        return DEFAULT_MAX_HEIGHT
    return min(max(requested, MIN_MAX_HEIGHT), MAX_MAX_HEIGHT)


# ── 路径判据：`source` → 绝对路径 ────────────────────────────────────


def _decode_uri_component(text: str) -> str:
    r"""`decodeURIComponent(text)` —— 借 `/files/` 那位**按字节**解码器。

    Why 借用不重写：`decodeURIComponent` 的判据（坏转义抛、严格 UTF-8、`+` **不**当空格）
    已经在 `media_files.decode_files_path` 里按字节实现过一遍，**只能有一份**——
    两份解码器就是两条读路径对同一个输入可能不同判。同一手法见
    `server/routers/thumbnail.py` 的 `decode_thumbnail_path`（那边借的是同一个函数）。

    Why 能借：那个函数的入参是**字节**、且要求以 `/files/` 开头，所以这里把前缀
    拼回去再交出去。`text` 是 `url_pathname` 的产物，**恒为 ASCII**
    （路径里一切非 ASCII 都已被百分号编码，见 `canvas/url_path_norm.py` 的
    `_percent_encode`）——所以 `.encode("ascii")` 不会丢字节。
    万一不是（说明判据层被改坏了），`UnicodeEncodeError` 会**响亮地抛**
    （500），不静默降级。
    """
    if not text.isascii():
        raise ValueError(f"decoded-url text must be ASCII, got {text!r}")
    from server.routers.media_files import decode_files_path

    return decode_files_path(_BORROWED_FILES_PREFIX + text.encode("ascii"))


def _resolve_workspace_path(workspace_dir: str, relative_path: str) -> str:
    """`this.safeResolve(relativePath)`。

    ⚠️ **裸 catch 是本层的契约**：这一层什么都收，所以
    `TypeError` 那一类也变成 400 而不是 500。本仓库共用的
    `media_files.safe_resolve` 对**数组**入参会抛 `TypeError`
    （`path.join` 的对应物），在这一层收成 400——与视频流那条同一条文案。

    `workspace_dir` 走形参而不是实例状态：路径解析原本是带 base 的
    实例方法，而这一路我们只有 `service.workspace_dir`
    一个出处，不需要为此造一个实例。
    """
    from server.routers.media_files import safe_resolve

    try:
        return str(safe_resolve(Path(workspace_dir), relative_path))
    except Exception as error:  # noqa: BLE001 —— 裸 catch 是本层契约
        logger.warning("video playback path rejected: %r", relative_path)
        raise PlaybackPathTraversalError() from error


def resolve_playback_source(source: Any, workspace_dir: str, vault: Any) -> str:
    r"""`source` → **绝对文件路径**（回放解析的前半段）。

    三段分派，**顺序固定**（`/files/id/` 必须先判，否则 `/files/id/x` 会落到工作区分支
    去找一个叫 `id` 的目录）：

    | `pathname` | 走哪 | 出网 |
    |---|---|---|
    | `/files/id/<encoded>` | 解码 → 资产库 `resolve` | 解码坏 400 / id 非法 400 / 查不到 404 |
    | `/files/<encoded>` | 解码 → 工作区 `safeResolve` | 解码坏 400 / 越界 400 |
    | 其余 | —— | 400 `视频回放源必须使用本地文件路由` |

    `source` 可以是 `str` 或 `list`（同名参数出现多次时给数组）——
    `url_pathname` 内部先做 `String(value)`，见 `canvas/url_path_norm.py` 的 `to_string`。

    `vault` 是 `service.vault`（资产库），与 `server/routers/files_by_id.py` 同一出处
    ——`asset_resolve(workspace_dir, vault, asset_id)` 是资产域服务的解析入口
    的对应物（`canvas/vault.py`）。
    """
    try:
        pathname = url_pathname(source)
    except InvalidUrlError as error:
        logger.warning("video playback source is not a URL: %r", source)
        raise PlaybackInvalidSourceError() from error

    if pathname.startswith(ASSET_ID_ROUTE_PREFIX):
        encoded_asset_id = pathname[len(ASSET_ID_ROUTE_PREFIX) :]
        try:
            asset_id = _decode_uri_component(encoded_asset_id)
        except Exception as error:  # noqa: BLE001 —— 裸 catch 是本层契约
            logger.warning("video playback asset id is malformed: %r", encoded_asset_id)
            raise PlaybackMalformedAssetIdError() from error
        if not asset_id or _FORBIDDEN_IN_ASSET_ID in asset_id:
            logger.warning("video playback asset id rejected: %r", asset_id)
            raise PlaybackInvalidAssetIdError()
        from canvas.vault import asset_resolve

        resolved = asset_resolve(str(workspace_dir), vault, asset_id)
        if resolved is None:
            logger.warning("video playback asset not found: %r", asset_id)
            raise PlaybackAssetNotFoundError()
        return resolved

    if pathname.startswith(FILES_ROUTE_PREFIX):
        encoded_relative_path = pathname[len(FILES_ROUTE_PREFIX) :]
        try:
            relative_path = _decode_uri_component(encoded_relative_path)
        except Exception as error:  # noqa: BLE001 —— 裸 catch 是本层契约
            logger.warning("video playback path is malformed: %r", encoded_relative_path)
            raise PlaybackMalformedPathError() from error
        return _resolve_workspace_path(str(workspace_dir), relative_path)

    logger.warning("video playback source is not a local file route: %r", pathname)
    raise PlaybackNotLocalRouteError()


__all__: list[str] = [
    "ASSET_ID_ROUTE_PREFIX",
    "BUSY_STATUS_CODE",
    "DEFAULT_MAX_HEIGHT",
    "FILES_ROUTE_PREFIX",
    "INVALID_SOURCE_MESSAGE",
    "NOT_LOCAL_ROUTE_MESSAGE",
    "PATH_TRAVERSAL_MESSAGE",
    "PlaybackAssetNotFoundError",
    "PlaybackInvalidAssetIdError",
    "PlaybackInvalidSourceError",
    "PlaybackMalformedAssetIdError",
    "PlaybackMalformedPathError",
    "PlaybackNotLocalRouteError",
    "PlaybackPathTraversalError",
    "SOURCE_REQUIRED_MESSAGE",
    "VideoPlaybackError",
    "parse_playback_max_height",
    "resolve_playback_source",
]
