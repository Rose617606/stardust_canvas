r"""波形路由：`GET|HEAD /api/asset/peaks` 返回预计算的波形峰值 JSON。

## 请求与响应

| 项 | 值 |
|---|---|
| 路由常量 | `AUDIO_PEAKS_ROUTE`（`/api/asset/peaks`，自带 `api/` 前缀） |
| 查询参数 | `path`（必填）、`buckets`（可选） |
| 分桶范围 | 缺省 200，夹到 50…4096 |
| 成功响应 | 200 + `application/json`，体为 `{"peaks":[[…]],"duration":…}` |

## 处理顺序

1. 先判 `path` 是否为假值（没给、空串都算没给），是则回 400；
2. 再把 `buckets` 解析成 50…4096；
3. 最后进服务层。

顺序不能换：`?buckets=abc`（没给 `path`）必须回 400「要 path」，而不是别的错。

## 错误矩阵

| 情形 | 状态码 | 响应体 |
|---|---|---|
| 缺 `path` | 400 | `PATH_REQUIRED_CODE` + `PATH_REQUIRED_MESSAGE`（与视频流路由同一对常量） |
| 路径穿越 | 400 | `PATH_TRAVERSAL_CODE` + `PATH_TRAVERSAL_MESSAGE` |
| 文件不在 | 404 | `FILE_NOT_FOUND_CODE` + `FILE_NOT_FOUND_MESSAGE`（非空体） |
| 非音频类型 | 400 | `AUDIO_PEAKS_UNSUPPORTED_TYPE_CODE` + 服务层消息 |
| 作业门忙 | 503 | `AUDIO_PEAKS_BUSY_CODE` + 服务层消息，**没有** `Retry-After` |
| ffmpeg 未配置 | 500 | `FFMPEG_UNAVAILABLE_CODE` + 配置提示 |
| ffmpeg 解码失败 | 500 | `AUDIO_PEAKS_FAILED_CODE` + 错误消息 |

忙那一格冒泡到全局异常处理；`code` 由本路由补上。

## Content-Type

所有响应都是 `application/json`，不带 `; charset=utf-8`；本路由不显式设置响应类型，
成功与失败都走框架默认 JSON 序列化。⚠️ 结论相同但每种响应的来路不同：200 的体由
服务层预先序列化，错误体由框架异常处理生成。

## 500 的文案

ffmpeg 三类失败（非零退出、超时、超 64 MiB）默认只回
`{"statusCode":500,"message":"Internal server error"}`，错误细节只进日志。本路由改为
把 ffmpeg 的错误消息放进响应体：一个说不出原因的 500 等于让人去猜，且「ffmpeg 不在时
给清楚可执行的错误」是本路由的明确要求。状态码仍为 500。

## 接线

```python
from server.routers.audio_peaks import router as audio_peaks_router
app.include_router(audio_peaks_router)      # 加在 include 表末尾
```
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Final

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from canvas.audio_peaks_service import (
    AudioPeaksInvalidBucketsError,
    AudioPeaksUnsupportedTypeError,
    get_audio_peaks_service,
    parse_peaks_buckets,
    peaks_json,
)
from canvas.ffmpeg_tools import FfmpegError, FfmpegNotConfiguredError, FfmpegNotFoundError
from canvas.service import Canvas
from canvas.thumbnail_service import (
    ThumbnailBusyError,
    ThumbnailPathTraversalError,
    ThumbnailSourceNotFoundError,
)
from server.routers.files_read import _query_value
from server.routers.media_files import _bad_request
from server.routers.thumbnail import (
    FFMPEG_UNAVAILABLE_CODE,
    FILE_NOT_FOUND_CODE,
    FILE_NOT_FOUND_MESSAGE,
    PATH_TRAVERSAL_CODE,
    PATH_TRAVERSAL_MESSAGE,
)
from server.routers.video_stream import PATH_REQUIRED_CODE, PATH_REQUIRED_MESSAGE

logger = logging.getLogger(__name__)

router = APIRouter()

# 路由常量自带 `api/` 前缀。
AUDIO_PEAKS_ROUTE: Final = "/api/asset/peaks"

# 本仓库补充的错误码（同族路由命名一致）；框架默认异常体里没有 `code`。
AUDIO_PEAKS_UNSUPPORTED_TYPE_CODE: Final = "AUDIO_PEAKS_UNSUPPORTED_TYPE"
AUDIO_PEAKS_INVALID_BUCKETS_CODE: Final = "AUDIO_PEAKS_INVALID_BUCKETS"
AUDIO_PEAKS_BUSY_CODE: Final = "AUDIO_PEAKS_BUSY"
AUDIO_PEAKS_FAILED_CODE: Final = "AUDIO_PEAKS_GENERATION_FAILED"

# 服务不可用状态码；与视频流路由同一取值。
BUSY_STATUS_CODE: Final = 503

# 成功响应的媒体类型：JSON。不显式设置 charset。
AUDIO_PEAKS_CONTENT_TYPE: Final = "application/json"


def _service(request: Request) -> Canvas:
    """这个 app 上那**唯一**一个画布服务（`workspace_dir` == 工作区根）。

    与 `files_read._service` / `media_files._service` / `thumbnail._service` /
    `video_stream._service` / `video_playback._service` 形状与理由相同：
    路由处理函数统一从 `request.app.state.canvas_service` 取服务。
    """
    return request.app.state.canvas_service


def _not_found_with(message: str, code: str) -> Response:
    """404 的**非空体**：本路由的 404 带 `{"code", "message"}` 体，
    不是 `/files/` 那条路上的空体三格。"""
    return JSONResponse(status_code=404, content={"code": code, "message": message})


# Why GET/HEAD 拆成两个装饰器：与另外四条路由同一条理由（FastAPI 的
# `generate_unique_id` 取 `methods[0]`，多方法会撞 operation_id）。
# HEAD 与 GET 走同一处理链；HEAD 不进 OpenAPI schema。
@router.get(AUDIO_PEAKS_ROUTE, response_model=None)
@router.head(AUDIO_PEAKS_ROUTE, include_in_schema=False)
async def serve_audio_peaks(request: Request) -> Response:
    r"""`GET|HEAD /api/asset/peaks` → 预计算的波形峰值 JSON。

    ⚠️ 三句的顺序：先判 `path` 有没有给（连 stat 都不做），
    再把 `buckets` 解析成 50…4096，最后才进服务层。
    顺序换了会让 `?buckets=abc`（没给 `path`）从 400「要 path」变成别的错。
    """
    path_value = _query_value(request, "path")
    if not path_value:
        # 判据是假值：没给、空串都算没给（`?path=` 与 `?path` 等价）。
        # 句子与视频流路由相同，复用其常量。
        return _bad_request(PATH_REQUIRED_CODE, PATH_REQUIRED_MESSAGE)

    buckets = parse_peaks_buckets(_query_value(request, "buckets"))

    workspace = Path(str(_service(request).workspace_dir))
    try:
        payload = await get_audio_peaks_service(workspace).get_audio_peaks(
            path_value, buckets
        )
    except AudioPeaksInvalidBucketsError as error:
        # 正常流程到不了这一格：上一行刚把 `buckets` 夹进范围。
        # 仍按 400 映射，直接调服务层的调用方不会漏出裸 500。
        return _bad_request(AUDIO_PEAKS_INVALID_BUCKETS_CODE, str(error))
    except ThumbnailPathTraversalError:
        logger.warning("path traversal rejected on /api/asset/peaks: %r", path_value)
        return _bad_request(PATH_TRAVERSAL_CODE, PATH_TRAVERSAL_MESSAGE)
    except ThumbnailSourceNotFoundError:
        # ⚠️ 两条 404 的句子不同：这一格是 "File not found"。
        return _not_found_with(FILE_NOT_FOUND_MESSAGE, FILE_NOT_FOUND_CODE)
    except AudioPeaksUnsupportedTypeError as error:
        # 句子由服务层拼（带扩展名，可能是空串）。
        return _bad_request(AUDIO_PEAKS_UNSUPPORTED_TYPE_CODE, str(error))
    except ThumbnailBusyError as error:
        # ★ 本路由不处理这一个（见模块文档的错误矩阵）：它冒泡到全局异常处理，
        # 成为 `{"statusCode":503,"message":…}`，**没有** `Retry-After`。
        # message 来自服务层（"Thumbnail generation is busy, please retry"），
        # `code` 由本路由补上。
        logger.warning("audio peaks job gate is busy: %s", error)
        return JSONResponse(
            status_code=BUSY_STATUS_CODE,
            content={"code": AUDIO_PEAKS_BUSY_CODE, "message": str(error)},
        )
    except (FfmpegNotConfiguredError, FfmpegNotFoundError) as error:
        # 本仓库新增的状态：ffmpeg 不可用。明确报错，消息里带配置方法。
        # 与另外三条媒体路由同一个码。
        logger.error("audio peaks cannot run: %s", error)
        return JSONResponse(
            status_code=500,
            content={"code": FFMPEG_UNAVAILABLE_CODE, "message": str(error)},
        )
    except FfmpegError as error:
        # 解码失败（非零退出 / 超时 / 超 64 MiB）。⚠️ 这一格故意把 ffmpeg 的
        # 错误消息放进响应体（默认实现只回 "Internal server error"、细节只进日志）。
        # 状态码保持 500。见模块文档「500 的文案」一节。
        logger.error("audio peaks decode failed: %s", error)
        return JSONResponse(
            status_code=500,
            content={"code": AUDIO_PEAKS_FAILED_CODE, "message": str(error)},
        )

    # 成功那一格：体是**服务层给出的同一串文本**（与写入缓存文件的那份完全一致）。
    # ⚠️ 不能用 `JSONResponse`——它会再 `json.dumps` 一遍，静音桶的 `0` 会变成 `0.0`。
    return Response(content=peaks_json(payload), media_type=AUDIO_PEAKS_CONTENT_TYPE)


__all__: list[str] = [
    "AUDIO_PEAKS_BUSY_CODE",
    "AUDIO_PEAKS_CONTENT_TYPE",
    "AUDIO_PEAKS_FAILED_CODE",
    "AUDIO_PEAKS_INVALID_BUCKETS_CODE",
    "AUDIO_PEAKS_ROUTE",
    "AUDIO_PEAKS_UNSUPPORTED_TYPE_CODE",
    "BUSY_STATUS_CODE",
    "router",
    "serve_audio_peaks",
]
