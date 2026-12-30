r"""视频流路由：`GET|HEAD /api/asset/video-stream`。

本路由只做三件事：校验 `path` → 解析 `maxHeight` → `res.sendFile`。
`Range` / `206` / `Content-Range` / `416` / `304` / `412` 全部来自 `send` 库的
内建行为，本模块不自行实现。出网逻辑复用 `/files/` 那条路所用的
`media_files._serve_static_file`（条件请求 → Range → 四个缓存头 → `Accept-Ranges`），
两条路由的出网形状因此**恒等**，只多一格 Content-Type：

- `res.type("video/mp4")` 是**先设**的，而 `send.type()` 只在响应头为空时才写
  ⇒ **成功那两格（200/206）发 `video/mp4`**（**含 direct 模式下源文件是
  `.mov` 的那一格**——同一处理链也发 `video/mp4`）；
- **412/416 不是 `video/mp4`**：那两格走 `send.error(...)` → 上游异常过滤器 →
  上游框架适配层的 `reply`，**那一跳见 `body.statusCode >= 400` 就把 CT 强制改成
  `application/json`**，`res.send(string)` 再补 charset
  ⇒ 最终是 `application/json; charset=utf-8`
  （与 `/files/` 那份共享实现同形，见 `media_files.JSON_ERROR_CONTENT_TYPE`）；
- 304 那格显式摘掉 Content-Type（`removeContentHeaderFields`）⇒ 不加盖。

**逐格对照**（多段 Range / 越界 / `If-Range` / **同名头**都由那份共同实现判定——同名头在
`_serve_static_file` 门口合并一次）：

| 请求 | 出网 |
|---|---|
| 无 `Range` | 200 + 全量 + `Accept-Ranges: bytes` |
| `Range: bytes=0-3` | 206 + `Content-Range: bytes 0-3/<size>` |
| 多段 Range | **200 全量**（`send` 只处理单段） |
| 越界 Range | 416 + `Content-Range: bytes */<size>` + **JSON 体、JSON 类型** |
| **两个 `Range` 头**（重复） | 并成一条 ⇒ 多段 ⇒ **200 全量**（合并语义在 `media_files._merge_duplicate_headers`） |
| `If-Range` 与 ETag/日期不符 | **200 全量**（解析结果置 -2） |
| `If-None-Match` 命中 | 304（**先于** Range 判，**没有** `content-type`） |

## 参数：`path`（必给）与 `maxHeight`（可给）

- `path` 走**查询串**（不是路径段），取值是简单查询串解析后的串
  （`"query parser"` 为 `"simple"` 的一族：`&` / `=` 切分 → Node 的
  `querystring.parse`）。本仓库对应物是 `files_read._query_value`
  ——**不是** `media_files.decode_files_path`（那是 `/files/` 与 `/api/thumbnail/`
  这种"路径即参数"的路由用的）。两者对同一段字节的判据不同，别混用：
  查询串里 `+` 是空格、坏转义（`%zz`）**原样留下**、重复键给数组。
- `maxHeight` 的三处语义（缺省 480 / 非有限数也 480 / 夹在 144…1080）
  在 `canvas/video_stream_service.parse_max_height` 里。

## 错误：拒绝形态

| 格 | 出网 |
|---|---|
| 没给 `path`（或空串） | 400 `缺少 path 查询参数` |
| 越界 `path` | 400 `检测到路径越界` |
| 重复 `path`（数组） | 400 `检测到路径越界` |
| 文件不在 | 404 `文件不存在` |
| 扩展名不是视频 | 400 `Unsupported file type for video stream: <ext>` |
| ffmpeg 没配 / 指错 | 500 `FFMPEG_UNAVAILABLE` + 怎么配 |
| 生成不出来 | 404 `视频流生成失败：<ffmpeg 错误信息>` |
| 作业门忙 | 503 + 固定句子，**不带 `Retry-After`** |

⚠️ **重复 `path` 那格是"数组撞上 path.resolve"**：`?path=a&path=b` 解析后是
`["a","b"]`（truthy，过得了"没给"那关）→ 一路传到 `path.resolve(baseDir, ["a","b"])`
→ Node 抛 `TypeError: Path must be a string` → 被 `safeResolve` 的**裸 catch**
收成 400「检测到路径越界」。本仓同样由那层裸 catch 接住 `TypeError`
→ 同一格、同一句话（用例钉住）。

⚠️ **忙那格有两个"没有"**：①**没有 `Retry-After`**（`videoStream` 不像缩略图那条路
调 `respondThumbnailBusy`，那个助手只服务 thumbnail/videoPlayback）；
②**没有 `code`**——那一格是上游 `ServiceUnavailableError` 过滤器出的
`{statusCode, message, error}`。所以这里按本仓库的错误体约定补一个码、句子保持不变，
差异在此说明。**同族对照**：缩略图那条路的 503 体带 `Retry-After: 2`，这条不带，
两条路由的 503 形状不同。

## Content-Type：成功两格 `video/mp4`，412/416 是 JSON

见上。**direct 那格是载荷性的**：命中的是源文件本身（可能是 `.mov`），
按扩展名猜会猜成 `video/quicktime`，而这里发的是 `video/mp4`。
**412/416 那两格不盖**（被上游框架适配层的 `reply` 改成 `application/json; charset=utf-8`）
——盖了这条路由就与同源的 `/files/` 不同形，用例钉住这一格。

## 接线

`app.py` 里加了
`from server.routers.video_stream import router as video_stream_router` 与
`app.include_router(video_stream_router)`（接在 include 表末尾）——本模块不碰那个文件；
接线测试在 `tests/server/test_app_router_wiring.py` 的 video_stream 族。

这条路由的完整路径是 `/api/asset/video-stream`
（**不另加前缀**：路由常量自带 `api/`）。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Final

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from canvas.ffmpeg_tools import FfmpegNotFoundError, FfmpegNotConfiguredError
from canvas.service import Canvas
from canvas.thumbnail_service import ThumbnailBusyError
from canvas.video_stream_service import (
    VIDEO_STREAM_CONTENT_TYPE,
    VideoStreamGenerationFailedError,
    VideoStreamPathTraversalError,
    VideoStreamSourceNotFoundError,
    VideoStreamUnsupportedTypeError,
    get_video_stream_service,
    parse_max_height,
)

# ⚠️ 借同族路由的私有助手（跨 router 的私有 import 在本仓库别处也这么用，
# 见 `thumbnail.py` 的同形注释）：成功那一步的出网形状与 `/files/` **同源**
# （两条路由的尾巴都是 `res.sendFile(...)`），各自实现一份 = 两处会各自漂。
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
    PATH_TRAVERSAL_MESSAGE,
)

logger = logging.getLogger(__name__)

router = APIRouter()

# 路由完整路径——**自带 `api/`**，不另加前缀。
VIDEO_STREAM_ROUTE: Final = "/api/asset/video-stream"

# `path` 缺失时的固定句子。判据是 **JS 的假值**：没给、空串都算没给
# （`?path=` 与 `?path` 同一判据）。
PATH_REQUIRED_MESSAGE: Final = "缺少 path 查询参数"
PATH_REQUIRED_CODE: Final = "PATH_REQUIRED"

# 本路由补的码（上游异常过滤器产出的错误体没有 `code`）：命名与缩略图那条路同族。
VIDEO_STREAM_UNSUPPORTED_TYPE_CODE: Final = "VIDEO_STREAM_UNSUPPORTED_TYPE"
VIDEO_STREAM_GENERATION_FAILED_CODE: Final = "VIDEO_STREAM_GENERATION_FAILED"
VIDEO_STREAM_BUSY_CODE: Final = "VIDEO_STREAM_BUSY"

# 作业门忙的状态码；句子由服务层给出。
BUSY_STATUS_CODE: Final = 503

# "文件在服务层与出网层之间消失了"那一格：**本路由的兜底句子**。正常路径到不了这里
# （路径要么刚生成、要么命中缓存或直通源文件），句形与"生成失败"模板一致。
VANISHED_MESSAGE_TEMPLATE: Final = "视频流生成失败：{stream_path} 已不存在"

# `res.type("video/mp4")` 是**先设**的，但它只在**成功那两格**留在出网上：
#   - 200 / 206：`send` 的 `type()` 只在头为空时才写 ⇒ 出网就是 `video/mp4`；
#   - 412 / 416：那两格走 `send.error(...)` → 上游异常过滤器 → 上游框架适配层的 `reply`，
#     **那一跳见 `body.statusCode >= 400` 就把 CT 强制改成 `application/json`**，
#     `res.send(string)` 再补 charset ⇒ 最终 `application/json; charset=utf-8`。
#     **不覆盖**：覆盖了这条路由就与同源的 `/files/`（同一份 `_serve_static_file`）不同形；
#   - 304：`removeContentHeaderFields` 把 Content-Type 摘了 ⇒ 不加盖。
# 判据是"成功两格"而不是"除 304 外"：412/416 的 CT 已被异常过滤器改写，
# 只有 200/206 还保留 `res.type` 设下的值。
VIDEO_CONTENT_TYPE_STATUSES: Final = (200, 206)

# 同名请求头的合并（含 `Range`）**只有一份**，在共享实现的门口：
# `media_files._merge_duplicate_headers` —— Node http 层的合并语义
# （`node:_http_incoming` 的 `_addHeaderLine`，`set-cookie` / `cookie` / 一张"不合并"
# 名单 / 其余 `", "` 拼）在进 `send` 之前就并完了。所以本模块**不再自己整形输入**：
#   - 合并结果影响结局（并成**多段** ⇒ `ranges.length === 1` 为假 ⇒ 200 全量；
#     只取第一条会错判成单段 206）；
#   - 五条路由（`/files/`、**`/files/id/{asset_id}`**（`files_by_id.py` 的
#     `ASSET_FILE_ROUTE`）、`/api/thumbnail/`、视频流、视频播放）走的是同一份
#     ⇒ 各自实现一份 = 两处会各自漂，只在部分路由上合并会让五条路由行为分叉。


def _service(request: Request) -> Canvas:
    """这个 app 上那**唯一**一个画布服务（`workspace_dir` == 工作区根）。

    与 `files_read._service` / `media_files._service` / `thumbnail._service` 同一形状、
    同一理由（各路由统一从 `app.state` 取同一个服务）。
    """
    return request.app.state.canvas_service


def _not_found_with(message: str, code: str) -> Response:
    """404 的**非空体**（本路由的两个 404 都是上游异常过滤器产出的，不是 `res.status(404).end()`）。"""
    return JSONResponse(status_code=404, content={"code": code, "message": message})


# Why 本模块不整形输入：合并属于 http 层、属于**所有**走 `send` 的路，因此放在共享实现
# `media_files._merge_duplicate_headers`（`_serve_static_file` 门口）。若只在本条与播放
# 那条上并，`/files/` 与 `/api/thumbnail/` 就不并；扩成通用版本又会因跨 router 反向 import
# 成环。


# Why GET/HEAD 拆成两个装饰器：与 `media_files.py`/`thumbnail.py` 同一条理由
# （FastAPI 的 `generate_unique_id` 取 `methods[0]`，多方法会撞 operation_id）。
# HEAD 必须由同一处理链服务：路由族有 HEAD→GET 回退，
# 而视频流这条路上，浏览器**就是**用 HEAD/Range 探路的。
@router.get(VIDEO_STREAM_ROUTE, response_model=None)
@router.head(VIDEO_STREAM_ROUTE, include_in_schema=False)
async def serve_video_stream(request: Request) -> Response:
    r"""`GET|HEAD /api/asset/video-stream` → 浏览器可播的 MP4 字节。

    ⚠️ 三句的顺序**不能换**：先判 `path` 有没有给（连 stat 都不做），
    再解析 `maxHeight`，最后才进服务层。顺序换了会让 `?maxHeight=abc`（没给 path）
    从 400「要 path」变成 404「文件不在」。
    """
    path_value = _query_value(request, "path")
    if not path_value:
        return _bad_request(PATH_REQUIRED_CODE, PATH_REQUIRED_MESSAGE)

    max_height = parse_max_height(_query_value(request, "maxHeight"))

    workspace = Path(str(_service(request).workspace_dir))
    try:
        stream_path = await get_video_stream_service(workspace).get_video_stream(
            path_value, max_height
        )
    except ThumbnailBusyError as error:
        # 作业门忙：固定句子是 "Thumbnail generation is busy, please retry"，
        # 由服务层给出；`code` 是本仓库补的（见模块 docstring）。
        logger.warning("video stream job gate is busy: %s", error)
        return JSONResponse(
            status_code=BUSY_STATUS_CODE,
            content={"code": VIDEO_STREAM_BUSY_CODE, "message": str(error)},
        )
    except VideoStreamPathTraversalError:
        logger.warning("path traversal rejected on /api/asset/video-stream: %r", path_value)
        return _bad_request(PATH_TRAVERSAL_CODE, PATH_TRAVERSAL_MESSAGE)
    except VideoStreamSourceNotFoundError:
        return _not_found_with(FILE_NOT_FOUND_MESSAGE, FILE_NOT_FOUND_CODE)
    except VideoStreamUnsupportedTypeError as error:
        # 句子由服务层拼（含扩展名，可能是空串）。
        return _bad_request(VIDEO_STREAM_UNSUPPORTED_TYPE_CODE, str(error))
    except VideoStreamGenerationFailedError as error:
        # 句子由服务层拼（含 ffmpeg 的错误信息），与"生成失败"模板同形。
        return _not_found_with(str(error), VIDEO_STREAM_GENERATION_FAILED_CODE)
    except (FfmpegNotConfiguredError, FfmpegNotFoundError) as error:
        # ffmpeg 未配置 / 找不到时的状态：显式报错，错误信息里带配置方法。
        # 与缩略图那条路**同一个码**（两条路对同一个部署问题是同一句人话）。
        logger.error("video stream cannot run: %s", error)
        return JSONResponse(
            status_code=500, content={"code": FFMPEG_UNAVAILABLE_CODE, "message": str(error)}
        )

    stat_result = _stat_regular_file(stream_path)
    if stat_result is None:
        # 到不了：服务层返回的要么是刚生成的、要么是命中的、要么是 direct 的源文件。
        # 到了就是竞态（有人清了缓存目录，或源文件在 stat 之后被删）——
        # 按"生成不出来"回（与缩略图那条路同一处置），**不**静默 500。
        logger.warning("video stream vanished before it could be served: %s", stream_path)
        return _not_found_with(
            VANISHED_MESSAGE_TEMPLATE.format(stream_path=stream_path),
            VIDEO_STREAM_GENERATION_FAILED_CODE,
        )

    # 同名头的合并（含重复 `Range`）不在这里做：它在共享实现 `_serve_static_file` 的
    # 门口（`media_files._merge_duplicate_headers`）——五条路共用那一份。
    response = _serve_static_file(request, stream_path, stat_result)
    if response.status_code in VIDEO_CONTENT_TYPE_STATUSES:
        # 见模块 docstring 与 VIDEO_CONTENT_TYPE_STATUSES 的注释：只有成功那两格是
        # `res.type("video/mp4")` 的产物；412/416 是 JSON、304 根本没有这格。
        response.headers["content-type"] = VIDEO_STREAM_CONTENT_TYPE
    return response


__all__: list[str] = [
    "BUSY_STATUS_CODE",
    "PATH_REQUIRED_CODE",
    "PATH_REQUIRED_MESSAGE",
    "VANISHED_MESSAGE_TEMPLATE",
    "VIDEO_CONTENT_TYPE_STATUSES",
    "VIDEO_STREAM_BUSY_CODE",
    "VIDEO_STREAM_GENERATION_FAILED_CODE",
    "VIDEO_STREAM_ROUTE",
    "VIDEO_STREAM_UNSUPPORTED_TYPE_CODE",
    "router",
    "serve_video_stream",
]
