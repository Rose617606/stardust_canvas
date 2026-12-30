r"""播放路由。

| 路由 | 成功形状 |
|---|---|
| `GET /api/asset/video-playback?source=…&maxHeight=…` | 200（或 206/304/412/416，见下） |

## ★ 这条路由与 `/api/asset/video-stream` 是**两条不同的路**，别混对象

名字像、尾巴像（都是 `res.type("video/mp4").sendFile(...)`），但**四格不同**，
每一格都改变结局：

| | `video-stream` | `video-playback`（本条） |
|---|---|---|
| 入参 | `path` = **路径串** | `source` = **URL**，先取 `pathname` |
| `maxHeight` 缺省 | **480** | **1080** |
| `/files/id/<id>` | 没有这一支（`id` 被当成目录名） | 走**资产库** `resolve` |
| 作业门忙 | 让 `ThumbnailBusyException` 冒泡 | 接住 → **503 + `Retry-After: 2`** |

尾巴那一段（`res.type("video/mp4").sendFile(playbackPath, {dotfiles:"allow"})`）
与视频流那条**同源**，所以出网形状继续借那份共享实现，
本模块不重写 Range/条件请求的判据。

## 逐格对照（与视频流那条**恒等**，因为落到底是同一个 `sendFile`）

| 请求 | 出网 |
|---|---|
| 无 `Range` | 200 + 全量 + `Accept-Ranges: bytes` |
| `Range: bytes=0-3` | 206 + `Content-Range: bytes 0-3/<size>` |
| 多段 Range | **200 全量**（`send` 只处理单段） |
| 越界 Range | 416 + `Content-Range: bytes */<size>` + **JSON 体、JSON 类型** |
| 两个 `Range` 头（重复） | 在 http 层并成一条 ⇒ 多段 ⇒ **200 全量**（合并语义在 `media_files._merge_duplicate_headers`） |
| `If-Range` 与 ETag/日期不符 | **200 全量** |
| `If-None-Match` 命中 | 304（**先于** Range 判，**没有** `content-type`） |

## Content-Type：逐格核过，**不是**"全盖成 video/mp4"

`res.type("video/mp4")` 是**先设**的，但它只在**成功那两格**留在出网上：

| 出网 | Content-Type | 为什么 |
|---|---|---|
| 200 / 206 | `video/mp4` | `send.type()` 只在头为空时才写 |
| 412 / 416 | `application/json; charset=utf-8` | 走 `send.error(...)` → 上游异常过滤器 → 上游框架适配层的 `reply`，**那一跳见 `body.statusCode >= 400` 就把 CT 强制改成 `application/json`**，`res.send(string)` 再补 charset |
| 304 | **没有** Content-Type | `removeContentHeaderFields` 显式摘掉 |
| 400 / 404 / 503 | `application/json`（本仓库的 JSON 响应） | 这几格走的是错误响应，不经过成功路径的 Content-Type 判定 |

这里**只盖成功两格**（`VIDEO_CONTENT_TYPE_STATUSES`），与 `/files/` 那份共享实现同形
——本路由是那份实现的第 4 个用户，出网形状必须继续恒等。

## 与视频流那条的 503 **长得不一样**

| | 体 | `Retry-After` |
|---|---|---|
| `/api/thumbnail/*` | `{"statusCode":503,"message":"…"}`（控制器**手写**） | `2` |
| `/api/asset/video-playback` | 同上（**同一个 `respondThumbnailBusy`**） | `2` |
| `/api/asset/video-stream` | `{"code":…,"message":…}`（上游异常过滤器出的） | **没有** |

所以这里借 `thumbnail._busy_response`（固定三键字面量的那个函数），**不带** `code` 键。

## 没实现的那几格

- **`AbortController`**：客户端断开时本可以
  中止 ffmpeg 子进程；本仓库全仓没有把这个信号往下传的通道（`video_stream_service`
  的 docstring 也记录过同一句）。取舍只在"用户中途关掉页面"时生效。
- **`if (abortController.signal.aborted || res.destroyed) return;`**：
  中止后直接返回、**不发任何响应**。这一格依赖上一条，一并没实现。
- **`cacheRoot`**：这条传 `void 0` ⇒ 缓存落到
  `<baseDir>/.stardust/.video-streams`，与 `video_stream_service` 落到同一个目录，
  **没有差异**。

## 接线

本模块不碰 `server/app.py`：

```python
from server.routers.video_playback import router as video_playback_router
app.include_router(video_playback_router)      # 加在 include 表末尾
```

这条路由的完整路径是 `/api/asset/video-playback`
（**不另加前缀**：路由常量自带 `api/`）。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Final

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from canvas.ffmpeg_tools import FfmpegNotConfiguredError, FfmpegNotFoundError
from canvas.service import Canvas
from canvas.thumbnail_service import ThumbnailBusyError
from canvas.video_playback_service import (
    SOURCE_REQUIRED_MESSAGE,
    PlaybackAssetNotFoundError,
    PlaybackInvalidAssetIdError,
    PlaybackInvalidSourceError,
    PlaybackMalformedAssetIdError,
    PlaybackMalformedPathError,
    PlaybackNotLocalRouteError,
    PlaybackPathTraversalError,
    parse_playback_max_height,
    resolve_playback_source,
)
from canvas.video_stream_service import (
    VIDEO_STREAM_CONTENT_TYPE,
    VideoStreamGenerationFailedError,
    VideoStreamSourceNotFoundError,
    VideoStreamUnsupportedTypeError,
    get_video_stream_service,
)

# ⚠️ 借同族路由的私有助手（跨 router 的私有 import 是本仓库一直在用的做法，见
# `files_by_id.py` 里 `_query_value` 的导入注释）：
#   - `_query_value`：`req.query[name]` 的同名参数形状（重复 → 数组）。这条路由
#     **必须**用它：`source` 是数组时整个喂给 URL 解析，
#     走的是 `String(["a","b"])` 那一格（判据在 `canvas/url_path_norm.py`）。
#   - `_serve_static_file` / `_stat_regular_file` / `_bad_request`：成功那一步与
#     `/files/` 同源（尾巴都是 `res.sendFile`），另写一份 = 两处会各自漂。
from server.routers.files_read import _query_value
from server.routers.media_files import (
    _bad_request,
    _serve_static_file,
    _stat_regular_file,
)
from server.routers.thumbnail import (
    FFMPEG_UNAVAILABLE_CODE,
    FILE_NOT_FOUND_CODE,
    FILE_NOT_FOUND_MESSAGE,
    PATH_TRAVERSAL_CODE,
    _busy_response,
)
# `VIDEO_CONTENT_TYPE_STATUSES` 是视频流那条路已经逐格核过的出网判据；同名头合并
# 在共享实现里——`media_files._merge_duplicate_headers`，两条路都经由
# `_serve_static_file` 拿到它。
# 两个 `_CODE` 是那两条路对同一个部署问题/生成失败**共用**的码。
# Why 借不抄：这条路由落到底与那条是同一个 `send`、同一个
# `getVideoPlaybackForAbsolutePath` ⇒ 判据**必须**只有一份。
from server.routers.video_stream import (
    VIDEO_CONTENT_TYPE_STATUSES,
    VIDEO_STREAM_GENERATION_FAILED_CODE,
    VIDEO_STREAM_UNSUPPORTED_TYPE_CODE,
)

logger = logging.getLogger(__name__)

router = APIRouter()

# 路由常量——**自带 `api/`**。
VIDEO_PLAYBACK_ROUTE: Final = "/api/asset/video-playback"

# 补的码（六格错误体统一补 `code`）：
# 命名与缩略图/视频流那两条同族。
SOURCE_REQUIRED_CODE: Final = "SOURCE_REQUIRED"
INVALID_SOURCE_CODE: Final = "INVALID_PLAYBACK_SOURCE"
MALFORMED_ASSET_ID_CODE: Final = "MALFORMED_ASSET_ID"
INVALID_ASSET_ID_CODE: Final = "INVALID_ASSET_ID"
ASSET_NOT_FOUND_CODE: Final = "ASSET_NOT_FOUND"
MALFORMED_PATH_CODE: Final = "MALFORMED_VIDEO_PATH"
NOT_LOCAL_ROUTE_CODE: Final = "NOT_LOCAL_FILE_ROUTE"

# "文件在服务层与出网层之间消失了"那一格：**本实现新增的句子**（服务层刚 stat 过，
# 正常路径到不了这里）。句形与视频流那条的生成失败模板**同一句**。
VANISHED_MESSAGE_TEMPLATE: Final = "视频流生成失败：{stream_path} 已不存在"


def _service(request: Request) -> Canvas:
    """这个 app 上那**唯一**一个画布服务（`workspace_dir` == 工作区根）。

    与 `files_read._service` / `media_files._service` / `thumbnail._service` /
    `video_stream._service` 同一形状、同一理由（各路由统一从 app.state 取同一个
    服务，而不是各自构造）。
    """
    return request.app.state.canvas_service


def _not_found_with(message: str, code: str) -> Response:
    """404 的**非空体**（本路由的 404 都是上游异常过滤器产出的，不是 `res.status(404).end()`）。"""
    return JSONResponse(status_code=404, content={"code": code, "message": message})


# Why GET/HEAD 拆成两个装饰器：与 `media_files.py`/`thumbnail.py`/`video_stream.py`
# 同一条理由（FastAPI 的 `generate_unique_id` 取 `methods[0]`，多方法会撞 operation_id）。
# HEAD 是路由行为的一部分：路由族有 HEAD→GET 回退
# 让同一处理链服务 HEAD——播放器**就是**先用 HEAD 探长度的。
@router.get(VIDEO_PLAYBACK_ROUTE, response_model=None)
@router.head(VIDEO_PLAYBACK_ROUTE, include_in_schema=False)
async def serve_video_playback(request: Request) -> Response:
    r"""`GET|HEAD /api/asset/video-playback` → 浏览器可播的 MP4 字节。

    ⚠️ 四步的顺序**是契约**：

    1. 先判 `source` 有没有给（连 URL 都不解）→ 400；
    2. 再解析 `maxHeight`；
    3. 再 `getVideoPlayback(source, …)`：解 URL → 判前缀 → 解出绝对路径，
       六种失败各有各的句子；
    4. 最后进 `getVideoPlaybackForAbsolutePath`。

    顺序换了会让 `?maxHeight=abc`（没给 source）从 400「要 source」变成 404「文件不在」；
    而第 3 步的两段（解 URL / 判前缀）与第 4 步的 stat **也必须**分先后
    ——`/files/id/nope` 是 404「Asset not found」（资产库查不到），
    **不是** 404「文件不存在」（盘上没有）：两条 404 的句子不同、来路不同。
    """
    source_value = _query_value(request, "source")
    if not source_value:
        # ⚠️ 判据是**真值判断**：没给（→ `None`）、
        # 空串（`?source=` 与 `?source` 同一判据）都算没给。
        #
        # ⚠️ 数组（重复键）算真值——连 `[]` 都算；而 Python 的 `not []`
        # 为真。这一处两种判据不同，但**碰不到**：`files_read._query_value` 只可能
        # 给出 `None` / `str` / 长度 ≥2 的数组（缺席走 `None`，见那个函数）。
        # 真碰上了差别也只是 message（按数组继续往下走 ⇒ 400「不是本地文件路由」，
        # 这里 ⇒ 400「要 source」），状态码同。
        return _bad_request(SOURCE_REQUIRED_CODE, SOURCE_REQUIRED_MESSAGE)

    max_height = parse_playback_max_height(_query_value(request, "maxHeight"))

    service = _service(request)
    try:
        file_path = resolve_playback_source(
            source_value, str(service.workspace_dir), service.vault
        )
    except PlaybackInvalidSourceError as error:
        logger.warning("video playback source is not a URL: %r", source_value)
        return _bad_request(INVALID_SOURCE_CODE, str(error))
    except PlaybackMalformedAssetIdError as error:
        logger.warning("video playback asset id is malformed: %r", source_value)
        return _bad_request(MALFORMED_ASSET_ID_CODE, str(error))
    except PlaybackInvalidAssetIdError as error:
        logger.warning("video playback asset id rejected: %r", source_value)
        return _bad_request(INVALID_ASSET_ID_CODE, str(error))
    except PlaybackAssetNotFoundError as error:
        # ⚠️ 这一格**不是**空体 404：它出的是 JSON 错误体，不是裸状态码。
        # 句子也与下面那个 "文件不存在" **不同**——两条 404 来路不同。
        logger.warning("video playback asset not found: %r", source_value)
        return _not_found_with(str(error), ASSET_NOT_FOUND_CODE)
    except PlaybackMalformedPathError as error:
        logger.warning("video playback path is malformed: %r", source_value)
        return _bad_request(MALFORMED_PATH_CODE, str(error))
    except PlaybackPathTraversalError as error:
        logger.warning("path traversal rejected on /api/asset/video-playback: %r", source_value)
        return _bad_request(PATH_TRAVERSAL_CODE, str(error))
    except PlaybackNotLocalRouteError as error:
        return _bad_request(NOT_LOCAL_ROUTE_CODE, str(error))

    try:
        playback_path = await get_video_stream_service(
            Path(str(service.workspace_dir))
        ).get_video_playback_for_absolute_path(file_path, max_height)
    except ThumbnailBusyError as error:
        # ★ 这条路由**独有**的一格：把作业门忙翻成 503 + `Retry-After: 2`。
        # 视频流那条不做这件事。
        # 体里**没有** `code`（固定三键字面量），所以借
        # `thumbnail._busy_response` 而不是自己拼。
        logger.warning("video playback job gate is busy: %s", error)
        return _busy_response(str(error))
    except VideoStreamSourceNotFoundError:
        # 这一格两条路由**同句**（落到底是同一个
        # `getVideoPlaybackForAbsolutePath`）。⚠️ 与上面那个资产库 404 **不同句**：
        # 那句是 "Asset not found"。
        logger.warning("video playback source vanished before stat: %s", file_path)
        return _not_found_with(FILE_NOT_FOUND_MESSAGE, FILE_NOT_FOUND_CODE)
    except VideoStreamUnsupportedTypeError as error:
        # ⚠️ 句子说的是 "video stream"——这是共用生成路径的原话
        # （与 `/api/asset/video-stream` 同句）。**保持原样，不"顺手改对"**。
        return _bad_request(VIDEO_STREAM_UNSUPPORTED_TYPE_CODE, str(error))
    except VideoStreamGenerationFailedError as error:
        return _not_found_with(str(error), VIDEO_STREAM_GENERATION_FAILED_CODE)
    except (FfmpegNotConfiguredError, FfmpegNotFoundError) as error:
        # 本实现新增的状态（部署侧没有"没配"这一档）：响亮地报，且错误信息里带着怎么配。
        # 与另外两条路**同一个码**（三条路对同一个部署问题是同一句人话）。
        logger.error("video playback cannot run: %s", error)
        return JSONResponse(
            status_code=500, content={"code": FFMPEG_UNAVAILABLE_CODE, "message": str(error)}
        )

    stat_result = _stat_regular_file(playback_path)
    if stat_result is None:
        # 到不了：服务层返回的要么是刚生成的、要么是命中的、要么是 direct 的源文件。
        # 到了就是竞态（有人清了缓存目录，或源文件在 stat 之后被删）——
        # 按"生成不出来"回（与另外两条路同一处置），**不**静默 500。
        logger.warning("video playback vanished before it could be served: %s", playback_path)
        return _not_found_with(
            VANISHED_MESSAGE_TEMPLATE.format(stream_path=playback_path),
            VIDEO_STREAM_GENERATION_FAILED_CODE,
        )

    # 输入整形（同名头并成一条）与出网判据都在共享实现里：
    # 两条路由落到底都是同一个 `send`，`Range` 的判据**必须**只有一份。
    response = _serve_static_file(request, playback_path, stat_result)
    if response.status_code in VIDEO_CONTENT_TYPE_STATUSES:
        # 只有成功那两格是 `res.type("video/mp4")` 的产物；412/416 是 JSON、
        # 304 根本没有这格、400/404/503 压根没走到那一句。
        response.headers["content-type"] = VIDEO_STREAM_CONTENT_TYPE
    return response


__all__: list[str] = [
    "ASSET_NOT_FOUND_CODE",
    "INVALID_ASSET_ID_CODE",
    "INVALID_SOURCE_CODE",
    "MALFORMED_ASSET_ID_CODE",
    "MALFORMED_PATH_CODE",
    "NOT_LOCAL_ROUTE_CODE",
    "SOURCE_REQUIRED_CODE",
    "SOURCE_REQUIRED_MESSAGE",
    "VANISHED_MESSAGE_TEMPLATE",
    "VIDEO_CONTENT_TYPE_STATUSES",
    "VIDEO_PLAYBACK_ROUTE",
    "router",
    "serve_video_playback",
]
