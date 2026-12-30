r"""视频/音频缩略图路由。

| 路由 | 状态码 |
|---|---|
| `GET /api/thumbnail/{*filepath}` | 200 / 206 / 304 / 400 / 404 / 412 / 416 / 503 |

## 行为与出网判据

| 格 | 本仓做法 |
|---|---|
| 路径参数怎么解析 | `decode_thumbnail_path(request.scope["raw_path"])` —— 只认整条原始路径，不用路由捕获的串，见下 |
| 转义坏掉 | 400 `{code: MALFORMED_URL_ENCODING, message: "Malformed URL encoding"}`（两句与码都借 `media_files`） |
| 尺寸从哪来 | `parse_thumbnail_width(_query_value(request, "w"))`（`None` = 原尺寸） |
| 强制重生成 | `force_value == "1"`（`str` 与 `str` 比；重复参数是 `list`，不等于 `"1"`） |
| 成功 | `_serve_static_file(...)` + 条件式盖 `Content-Type`，见下 |
| 忙 | 503 + `Retry-After: 2` + `{statusCode, message}`（体里没有 `code`，见下） |
| 文件不在 | 404 `{code: FILE_NOT_FOUND, message: "文件不存在"}` |
| 类型不收 | 400 `{code: THUMBNAIL_UNSUPPORTED_TYPE, message: <扩展名那句>}` |
| 生成不出来 | 404 `{code: THUMBNAIL_GENERATION_FAILED, …}` |
| 越界 | 400 `{code: PATH_TRAVERSAL, message: "检测到路径越界"}` |

## 路径参数：**认整条原始路径，不认路由捕获的那个串**

路由捕获组 `{*filepath}` **一次都没被用过**。两者在多段路径上确实不同：
`*filepath` 通配在路径匹配层是**数组**（每个 `/` 分段一项），拿它当路径去拼会拼错；
原始路径是整条。本仓库的做法是 `raw_path`（`media_files.py` 那张表：Starlette 匹配前
已经对路径解过一遍、信息在那一步就丢了），所以这里同样只认 `request.scope["raw_path"]`。

**借解码器而不是另写一份**：`decode_files_path` 是按字节对齐的 URL 解码器
（坏转义抛 `MalformedUrlEncodingError`、严格 UTF-8），本文件把 `/api/thumbnail/`
换成 `/files/` 再交给它——**判据只有一份**，两条读路径对同一个输入同判。
（跨 router 的私有 import 是本仓库既有做法，见 `files_by_id.py`。）

## 出网形状：与 `/files/` 那条**恒等**，只多一格 `Content-Type`

成功那一步走缩略图缓存文件服务，它做的三件事是：
①设 `Content-Type`；②发文件（条件请求 → Range → 四个缓存头 → `Accept-Ranges`）；
③缓存租约的 acquire/release。

- ②与 `media_files._serve_static_file` 那一份**同源**，所以直接借它——另写一份就是两处会各自漂。
  缩略图就在 `.stardust/.thumbnails/` 下，但本实现的 `FileResponse` 没有"点文件"这道闸，
  等价于永远放行，无需另加。
- ①**有条件地**设：`Content-Type` 只在头为空时才写；而 304 那格会显式摘掉。
  两句合起来 → **除 304 外一律 `image/jpeg`**（含 412/416 那两个 JSON 体：
  头已存在就不改）。
  200/206 上这一格是幂等的（缓存文件与占位图都是 `.jpg`，`guess_type` 本来也给
  `image/jpeg`）——显式盖一遍是为了让"这一格存在"在代码里看得见。
- ③**没实现**：本仓库没有缩略图 GC，租约是空转的锁（理由写在
  `canvas/thumbnail_service.py` 头部）。

## 错误体：两套形状，各有取舍

- **503 用固定三键字面量**：`{statusCode: 503, message: …}`——
  它是控制器**手写**的 JSON，不是统一错误处理器出的，所以它**没有** `code` 键。
  本仓库"错误体必带码"的约定在这里让位于"保持这一格的字面量"，
  差异记录在案（客户端按 `message` 认这格）。
- **400/404 用本仓库形状** `{code, message}`：这几格补 `code`、句子不改——与 `media_files`
  /`files_by_id` 同一处置（那里已记录过同一条差异）。
- Content-Type 一律 `application/json`（本仓库 `JSONResponse` 缺省）；带 charset 的写法
  不在本仓采用。这是**全仓一致**的取舍（每条路由都一样），本包不单独开特例。

## ffmpeg 没配：给一句**能照着做**的话，而不是一张灰图

`FfmpegNotConfiguredError` / `FfmpegNotFoundError` 不在服务层被吞成占位图
（理由写在 `thumbnail_service.generate_media_thumbnail` 的 docstring 末段），
到这一层换成 **500 + 那份错误句**：句中直接点名要设哪个环境变量。这一格**没有对应的现成状态**
（历史上自己找得到可执行文件、没有"没配"这个状态），是**本实现新增的状态**，记录在案。

## 接线

本包不接线（`src/server/app.py` 不由本包改）。欠的那一行是：

```python
from server.routers import thumbnail                      # 别名照 nodes_group_router 的既有写法
app.include_router(thumbnail.router)                      # 建议别名 thumbnail_router
```

`include_router` 之后这条路由的完整路径是 `/api/thumbnail/{requested_path:path}`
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
from canvas.thumbnail_service import (
    THUMBNAIL_CONTENT_TYPE,
    ThumbnailBusyError,
    ThumbnailGenerationFailedError,
    ThumbnailPathTraversalError,
    ThumbnailSourceNotFoundError,
    ThumbnailUnsupportedTypeError,
    get_thumbnail_service,
    parse_thumbnail_width,
)

# ⚠️ 借同族路由的私有助手（跨 router 的私有 import 是本仓库既有做法：
# `files_by_id.py` 借 `media_files` 四个、`canvas_references.py` 借
# `asset_center`/`files_read`、`misc_ops.py` 借 `asset_tags`）。
#
# Why 借而不是另写：
#  - `_bad_request` / `_stat_regular_file` / `_serve_static_file`：成功那一步的出网形状
#    与 `/files/` **同源**（两条路由的尾巴都是 `res.sendFile(...)`），
#    另写一份 = 两处会各自漂；借一份 = 两条路由的出网形状**恒等**。
#  - `_query_value`：`req.query[name]` 的同名参数形状（重复 → 数组），
#    只能有一份判据（`?w=1&w=2` 在两种形状下会给出不同的宽度）。
from server.routers.files_read import _query_value
from server.routers.media_files import (
    MALFORMED_URL_ENCODING_CODE,
    MALFORMED_URL_ENCODING_MESSAGE,
    MalformedUrlEncodingError,
    _bad_request,
    _serve_static_file,
    _stat_regular_file,
    decode_files_path,
)

logger = logging.getLogger(__name__)

router = APIRouter()

# 路由常量——**自带 `api/`**，不另加前缀。
THUMBNAIL_ROUTE: Final = "/api/thumbnail/{requested_path:path}"

# `req.path.replace(/^\/api\/thumbnail\//, "")` 里那个前缀。
THUMBNAIL_RAW_PREFIX: Final = b"/api/thumbnail/"

# 借来的解码器认的是 `/files/` 前缀（`media_files.FILES_ROUTE_PREFIX` 的字节形）。
_BORROWED_FILES_PREFIX: Final = b"/files/"

# 对外常量：三句 message 固定为这几个字面量。
PATH_TRAVERSAL_MESSAGE: Final = "检测到路径越界"
FILE_NOT_FOUND_MESSAGE: Final = "文件不存在"
GENERATION_FAILED_MESSAGE: Final = "生成缩略图失败"

# 补的码（几格错误体统一补 `code`，见模块 docstring）。
PATH_TRAVERSAL_CODE: Final = "PATH_TRAVERSAL"
FILE_NOT_FOUND_CODE: Final = "FILE_NOT_FOUND"
THUMBNAIL_UNSUPPORTED_TYPE_CODE: Final = "THUMBNAIL_UNSUPPORTED_TYPE"
THUMBNAIL_GENERATION_FAILED_CODE: Final = "THUMBNAIL_GENERATION_FAILED"
# ffmpeg 没配 / 配了但不在 —— 本实现新增的状态，没有现成状态可对齐。
FFMPEG_UNAVAILABLE_CODE: Final = "FFMPEG_UNAVAILABLE"

# `res.status(503).set("Retry-After", "2")`——字符串字面量。
RETRY_AFTER_VALUE: Final = "2"

# 服务忙时的 503：**固定三键字面量**，不含 `code`。
BUSY_STATUS_CODE: Final = 503

# 强制重生成的那个查询值（`force === "1"`）。
FORCE_TRUE_VALUE: Final = "1"


def _service(request: Request) -> Canvas:
    """这个 app 上那**唯一**一个画布服务（`workspace_dir` == 工作区根）。

    与 `media_files._service` 同一形状、同一理由（各路由统一从 `app.state` 取同一个服务）。
    """
    return request.app.state.canvas_service


def decode_thumbnail_path(raw_path: bytes) -> str:
    r"""`raw_path` → 工作区相对路径。与 `/files/` 那条的解码链同形。

    Why 只换前缀、不重写解码：`decodeURIComponent` 的判据（坏转义抛、严格 UTF-8）
    已经在 `media_files.decode_files_path` 里按字节对齐过一遍，**只能有一份**——
    两份解码器就是两条读路径对同一个输入可能不同判。

    `raw_path` 不以 `/api/thumbnail/` 开头 → `ValueError`：这一格到不了（路由保证），
    到了就是内部不一致，**响亮地抛**，不猜（与借来那个函数同一条取舍）。
    """
    if not isinstance(raw_path, bytes):
        raise ValueError(f"raw_path must be bytes, got {type(raw_path).__name__}")
    if not raw_path.startswith(THUMBNAIL_RAW_PREFIX):
        raise ValueError(
            f"raw_path {raw_path!r} does not start with {THUMBNAIL_RAW_PREFIX!r}"
        )
    return decode_files_path(
        _BORROWED_FILES_PREFIX + raw_path[len(THUMBNAIL_RAW_PREFIX) :]
    )


def _busy_response(message: str) -> Response:
    """503 忙格子：固定三键字面量 + `Retry-After`。

    ⚠️ 体里**没有** `code` —— 这格是控制器直接写的 JSON，不走统一错误处理器。
    保持字面量，已记录。
    """
    return JSONResponse(
        status_code=BUSY_STATUS_CODE,
        content={"statusCode": BUSY_STATUS_CODE, "message": message},
        headers={"Retry-After": RETRY_AFTER_VALUE},
    )


def _not_found_with(message: str, code: str) -> Response:
    """404 的**非空体**（本路由的两个 404 都是上游异常过滤器产出的，不是 `res.status(404).end()`）。"""
    return JSONResponse(status_code=404, content={"code": code, "message": message})


# Why GET/HEAD 拆成两个装饰器：与 `media_files.py` 同一条理由（FastAPI 的
# `generate_unique_id` 取 `methods[0]`，多方法会撞 operation_id）。HEAD 是路由行为的一部分：
# 路由族有 HEAD→GET 回退，让同一处理链服务 HEAD。
@router.get(THUMBNAIL_ROUTE, response_model=None)
@router.head(THUMBNAIL_ROUTE, include_in_schema=False)
async def serve_thumbnail(request: Request) -> Response:
    r"""`GET|HEAD /api/thumbnail/{*filepath}` → 缩略图的 JPEG 字节。

    ⚠️ **路径参数不进签名**：判据只认 `request.scope["raw_path"]`（路由捕获的
    那个 `filepath` 一次都没被用过，见模块 docstring）。
    声明一个用不到的参数比不声明更容易误导下一个读代码的人——与 `media_files`
    的同名处置一致。
    """
    try:
        relative_path = decode_thumbnail_path(request.scope["raw_path"])
    except MalformedUrlEncodingError:
        logger.warning("malformed url encoding rejected on /api/thumbnail route")
        return _bad_request(MALFORMED_URL_ENCODING_CODE, MALFORMED_URL_ENCODING_MESSAGE)

    width = parse_thumbnail_width(_query_value(request, "w"))
    force_value = _query_value(request, "force")

    workspace = Path(str(_service(request).workspace_dir))
    try:
        thumb_path = await get_thumbnail_service(workspace).get_thumbnail(
            relative_path, width, force_value == FORCE_TRUE_VALUE
        )
    except ThumbnailBusyError as error:
        # 503 那一格：`err.message` 就是固定句子。
        return _busy_response(str(error))
    except ThumbnailPathTraversalError:
        logger.warning("path traversal rejected on /api/thumbnail: %r", relative_path)
        return _bad_request(PATH_TRAVERSAL_CODE, PATH_TRAVERSAL_MESSAGE)
    except ThumbnailSourceNotFoundError:
        return _not_found_with(FILE_NOT_FOUND_MESSAGE, FILE_NOT_FOUND_CODE)
    except ThumbnailUnsupportedTypeError as error:
        # 句子由服务层按固定模板拼（含扩展名，可能是空串）。
        return _bad_request(THUMBNAIL_UNSUPPORTED_TYPE_CODE, str(error))
    except ThumbnailGenerationFailedError as error:
        return _not_found_with(str(error), THUMBNAIL_GENERATION_FAILED_CODE)
    except (FfmpegNotConfiguredError, FfmpegNotFoundError) as error:
        # 本实现新增的状态（历史上没有"没配"）：响亮地报 + 错误句里带着怎么配。
        logger.error("thumbnail cannot run: %s", error)
        return JSONResponse(
            status_code=500, content={"code": FFMPEG_UNAVAILABLE_CODE, "message": str(error)}
        )

    stat_result = _stat_regular_file(thumb_path)
    if stat_result is None:
        # 到不了：`getThumbnail` 刚返回的那个文件路径要么是刚生成的、要么是命中的。
        # 到了就是竞态（有人删了缓存目录）——按"文件不在"回，**不**静默 500。
        logger.warning("thumbnail vanished before it could be served: %s", thumb_path)
        return _not_found_with(GENERATION_FAILED_MESSAGE, THUMBNAIL_GENERATION_FAILED_CODE)

    response = _serve_static_file(request, thumb_path, stat_result)
    if response.status_code != 304:
        # 见模块 docstring：`res.type("image/jpeg")` 先设、全程保留；304 那格显式摘掉。
        response.headers["content-type"] = THUMBNAIL_CONTENT_TYPE
    return response


__all__: list[str] = [
    "BUSY_STATUS_CODE",
    "FFMPEG_UNAVAILABLE_CODE",
    "FILE_NOT_FOUND_CODE",
    "FILE_NOT_FOUND_MESSAGE",
    "FORCE_TRUE_VALUE",
    "GENERATION_FAILED_MESSAGE",
    "PATH_TRAVERSAL_CODE",
    "PATH_TRAVERSAL_MESSAGE",
    "RETRY_AFTER_VALUE",
    "THUMBNAIL_GENERATION_FAILED_CODE",
    "THUMBNAIL_RAW_PREFIX",
    "THUMBNAIL_ROUTE",
    "THUMBNAIL_UNSUPPORTED_TYPE_CODE",
    "decode_thumbnail_path",
    "router",
    "serve_thumbnail",
]
