r"""文件读与列目录 —— 本路由器提供的路由。

| 路由 | 状态码 | 处理器 |
|---|---|---|
| `GET  api/workspace` | 200 | `get_workspace` |
| `POST api/workspace` | **201** | `set_workspace` |
| `GET  api/files` | 200 | `files_list` |
| `GET  api/files/scan-media` | 200 | `scan_media` |
| `GET  api/files/workspace-summary` | 200 | `workspace_summary` |
| `GET  api/files/mention-search` | 200 | `mention_search` |
| `POST api/files/check-conflicts` | **201** | `check_conflicts_route` |
| `GET  api/files/dirs` | 200 | `files_dirs` |
| `GET  api/files/content` | 200 | `file_content` |
| `GET  api/local-file` | 200 | `serve_local_file` |
| `GET  api/local-video-thumbnail` | 200/206/304/400/404/500/503 | `serve_local_video_thumbnail` |

两个 POST 的 **201** 在装饰器里显式声明（`status_code=201`）：只改状态码、
不吞成功体（`{ok:true, dir}` / `{ok:true, conflicts}`）。

## 出网体与错误格

- 成功体：键名、键序、值由服务函数决定（`canvas/files_read_service.py` /
  `canvas/mention_search.py`）。
- 错误体：`BadRequestError` / `NotFoundError` / `ForbiddenError`
  的体里**没有 `code` 键**（`{statusCode, message, error}`）；本边界约定
  "错误体必带码"→ 每个错误格补一个 `{code, message}`，**message 用该格固定的
  出网文案**。码清单在文件顶部的常量区与 `__all__`。
- **`content` 的 404 有体**（上游 `NotFoundError` 形态：`{code, message}`、
  message 固定）；**`local-file` 的 404 无体**（`res.status(404).end()` 形态）。
  两格不一样，别统一。
- `mention-search` 与 `check-conflicts` 的 DTO 校验（全局 `ValidationPipe`：
  whitelist + transform + forbidNonWhitelisted）发**第一条**消息
  （与 `check_dto_gate` 同口径：`messages[0]`），体 `{code: INVALID_REQUEST,
  message}`。

## 查询参数重复（`?type=a&type=b`）的口径

查询串解析（qs extended）把重复参数收成**数组**，各路由对数组的
行为不同、且**不是** 400：`type` 数组恒真 → `list_files` 全滤掉；`sort` 数组 → 不排序；
`limit` 数组 → JS `parseInt(["3","5"],10)` = **3**（String(array) 先强转）；
`dir`/`path`/`workspace` 数组 → `path.isAbsolute(数组)` 抛 TypeError → **500**。
本文件的 `_query_value` 按 getlist 复原这个形状，行为与本段一致。

## 接线（在 `src/server/app.py` 挂载）

```python
# 导入（create_small_routes 那行附近）：
from server.routers.files_read import router as files_read_router
# 注册（app.include_router(media_files_router) 之后）：
app.include_router(files_read_router)
```

本 router 不依赖服务实例参数（工作区根 = `request.app.state.canvas_service`，
与 `media_files.py` 同取法），所以**直接挂 `router`**，不是工厂函数。

## `?w=` 缩略图链

`w` 解析成整数且文件是 image/video/audio 时生成缩略图（ffmpeg 抽帧/图像缩放，
缓存写 `.stardust/.thumbnails/`）。本实现：

- image → Pillow（`canvas.image_thumbnail_service`，只缩不放，失败回原字节）；
- video → `get_local_video_thumbnail`（ffmpeg 抽帧，失败/忙/未配 ffmpeg 回原字节）；
- audio → 本地绝对路径的波形口未建，原字节 + warning；
- HEIC 仍未转 JPEG（Pillow 不带 HEIC 解码），按 image 解码失败回原字节。

## `GET api/local-video-thumbnail`

项目资产卡要“本地绝对路径视频抽帧”，而 `/api/thumbnail/{path}` 只吃工作区
相对路径、对绝对路径会判越界。本口参数 `path`（绝对文件）/ `dir`（绝对目录）/
`w`，先过 D-10 + realpath 包含判（`path` 必须在 `dir` 内，越界 400
`PATH_OUT_OF_ROOT`），再走 `get_local_video_thumbnail`。三类越界（绝对路径在
dir 外 / 含 `..` / 跨盘或盘符不符）都回 `PATH_OUT_OF_ROOT`。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import stat as stat_module
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import FileResponse, JSONResponse

from canvas.files_read_service import (
    StardustPathRestrictedError,
    PathTraversalDetectedError,
    ReadContentNotFoundError,
    check_conflicts,
    is_audio_file,
    is_image_file,
    is_video_file,
    js_parse_int,
    list_dirs,
    list_files,
    read_content,
    scan_media_files,
    summarize_workspace_media_files,
)
from canvas.ffmpeg_tools import FfmpegNotFoundError, FfmpegNotConfiguredError
from canvas.image_thumbnail_service import (
    parse_image_thumbnail_width,
    workspace_thumbnail_dir,
)
from canvas.number_parse import parse_number
from canvas.mention_search import MAX_LIMIT, get_mention_search_service
from canvas.thumbnail_service import (
    THUMBNAIL_CONTENT_TYPE,
    ThumbnailBusyError,
    ThumbnailGenerationFailedError,
    ThumbnailWidthOutOfRangeError,
    get_thumbnail_service,
    parse_blob_preview_width,
)
from server.app import INVALID_REQUEST_CODE
from server.routers.media_files import (
    CACHE_CONTROL_VALUE,
    _serve_image_thumbnail,
    _serve_local_video_thumbnail,
    _serve_static_file,
    _stat_regular_file,
)

logger = logging.getLogger(__name__)

router = APIRouter()

# ── 本边界补的错误码（错误体本身不带 `code`，见模块 docstring）──────

DIR_QUERY_REQUIRED_CODE = "DIR_QUERY_REQUIRED"
DIR_NOT_ABSOLUTE_CODE = "DIR_NOT_ABSOLUTE"
DIR_NOT_DIRECTORY_CODE = "DIR_NOT_DIRECTORY"
DIR_MUST_BE_DIRECTORY_CODE = "DIR_MUST_BE_DIRECTORY"
DIR_NOT_FOUND_CODE = "DIR_NOT_FOUND"
WORKSPACE_NOT_ABSOLUTE_CODE = "WORKSPACE_NOT_ABSOLUTE"
WORKSPACE_NOT_DIRECTORY_CODE = "WORKSPACE_NOT_DIRECTORY"
WORKSPACE_NOT_FOUND_CODE = "WORKSPACE_NOT_FOUND"
PATH_QUERY_REQUIRED_CODE = "PATH_QUERY_REQUIRED"
PATH_NOT_ABSOLUTE_CODE = "PATH_NOT_ABSOLUTE"
PATH_TRAVERSAL_CODE = "PATH_TRAVERSAL"
STARDUST_PATH_RESTRICTED_CODE = "STARDUST_PATH_RESTRICTED"
FILE_NOT_FOUND_CODE = "FILE_NOT_FOUND"
# ── 本地绝对路径视频抽帧口 ───────────────────────────────────────────
LOCAL_VIDEO_THUMBNAIL_ROUTE = "/api/local-video-thumbnail"
PATH_OUT_OF_ROOT_CODE = "PATH_OUT_OF_ROOT"
PATH_OUT_OF_ROOT_MESSAGE = "path is outside of dir"
DIR_INVALID_MESSAGE = "dir is not a valid local directory"
THUMBNAIL_UNSUPPORTED_TYPE_CODE = "THUMBNAIL_UNSUPPORTED_TYPE"
THUMBNAIL_GENERATION_FAILED_CODE = "THUMBNAIL_GENERATION_FAILED"
THUMBNAIL_WIDTH_OUT_OF_RANGE_CODE = "THUMBNAIL_WIDTH_OUT_OF_RANGE"

# 一批最多检查 100 条路径（DTO 的 ArrayMaxSize 上限）。
MAX_BATCH_PATHS = 100

# mention-search 查询 DTO 的白名单（workspace / q / limit）。
MENTION_SEARCH_ALLOWED_QUERY = ("workspace", "q", "limit")
# check-conflicts DTO 的白名单（items / targetDir；
# 条目 name / sourcePath / kind）。
CHECK_CONFLICTS_ALLOWED_FIELDS = ("items", "targetDir")
CHECK_CONFLICTS_ITEM_ALLOWED_FIELDS = ("name", "sourcePath", "kind")

# `name` 的正则 `Matches(/^[^/\\\0]+$/)`——坏名消息在 DTO 层发；服务层
# 那道名字判在 DTO 之后恒不触发，但仍保留（防御纵深）。
_basename_separator_re = re.compile(r"[/\\\0]")


# ── 查询参数口径（见模块 docstring「查询参数重复」）───────────────────────

def _query_value(request: Request, name: str) -> Any:
    """`req.query[name]` 的同名参数形状：单个值 → str；重复 → 数组；
    缺席 → None。数组**原样交给下游**（各路由对数组的落点见模块 docstring）。
    ★ 同族：`server/routers/asset_preview.py` 的 `_query_value` 与本函数同体
    （只有 docstring 不同）；合并需改代码，暂不合并。"""
    values = request.query_params.getlist(name)
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    return values


def _bad_request(code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=400, content={"code": code, "message": message})


def _not_found() -> Response:
    """404 的体：**空**。（`content` / `local-file` 两格，`res.status(404).end()` 形态）"""
    return Response(status_code=404)


class LocalPathRejectedError(ValueError):
    """本地绝对路径被拒：带出网码与句子（D-10 / 越界共用）。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# D-10：Windows 盘符相对形态（`C:` / `C:foo`）——`os.path.isabs` 也会判 False，
# 但这里单独写一条正则，让“为什么拒”在代码里看得见（与 `generation_task_query`
# 的 `is_safe_task_id_segment` 同一族判据）。
_WINDOWS_DRIVE_RELATIVE_RE = re.compile(r"^[A-Za-z]:(?![\\/])")
_WINDOWS_DRIVE_ABSOLUTE_RE = re.compile(r"^[A-Za-z]:[\\/]")
_PATH_SEPARATOR_RE = re.compile(r"[\\/]")

# Windows 保留设备名（`media_edit._validate_super_resolution_preview_path` 同一张表）。
_WINDOWS_RESERVED_DEVICE_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CLOCK$"}
    | {f"COM{index}" for index in range(1, 10)}
    | {f"LPT{index}" for index in range(1, 10)}
)


def _validate_absolute_local_path(
    raw: Any, *, label: str, out_of_root_message: str
) -> str:
    r"""外部输入 → 规整后的本地绝对路径；不合规抛 `LocalPathRejectedError`。

    判据（D-10 + 本口加固）：
    - 非空字符串、无控制字符；
    - **拒绝 UNC**（`\\server\share` / `//server/share`）——不是本地路径；
    - **拒绝盘符相对**（`C:` / `C:foo`，D-10）；Windows 上必须是 `C:\` 形态；
    - **拒绝 `..` / `.` 段**：不先 normpath，入口就拒（normpath 会把越界吃掉，
      只剩 realpath 一道盘上判）；
    - **拒绝非盘符段里的冒号**（ADS `x.mp4:stream`）与 Windows 保留设备名；
    - 结尾带点/空格的段也拒（Windows 会静默裁掉 ⇒ 同串两个路径）。
    """
    if not isinstance(raw, str) or raw == "" or raw != raw.strip():
        raise LocalPathRejectedError(
            PATH_NOT_ABSOLUTE_CODE, f"{label} must be an absolute local path"
        )
    if any(ord(character) < 32 for character in raw):
        raise LocalPathRejectedError(PATH_OUT_OF_ROOT_CODE, out_of_root_message)
    if raw.startswith(("\\\\", "//")):
        raise LocalPathRejectedError(
            PATH_NOT_ABSOLUTE_CODE, f"{label} must be a local absolute path"
        )
    if _WINDOWS_DRIVE_RELATIVE_RE.match(raw):
        # D-10 / 盘符不符：`C:foo` 不是“一个奇怪的目录名”，它把路径锚到盘符相对面。
        raise LocalPathRejectedError(PATH_OUT_OF_ROOT_CODE, out_of_root_message)
    if os.name == "nt":
        if not _WINDOWS_DRIVE_ABSOLUTE_RE.match(raw):
            raise LocalPathRejectedError(
                PATH_NOT_ABSOLUTE_CODE, f"{label} must be an absolute local path"
            )
    elif not os.path.isabs(raw):
        raise LocalPathRejectedError(
            PATH_NOT_ABSOLUTE_CODE, f"{label} must be an absolute local path"
        )

    _drive, rest = os.path.splitdrive(raw)
    if os.name == "nt" and rest[:1] in ("\\", "/"):
        rest = rest[1:]
    for segment in _PATH_SEPARATOR_RE.split(rest):
        if segment == "":
            continue
        if segment in (".", "..") or ":" in segment:
            raise LocalPathRejectedError(
                PATH_OUT_OF_ROOT_CODE, out_of_root_message
            )
        if segment != segment.rstrip(" ."):
            raise LocalPathRejectedError(
                PATH_OUT_OF_ROOT_CODE, out_of_root_message
            )
        stem = segment.split(".", 1)[0].rstrip(" .").upper()
        if stem in _WINDOWS_RESERVED_DEVICE_NAMES:
            raise LocalPathRejectedError(
                PATH_OUT_OF_ROOT_CODE, out_of_root_message
            )
    return os.path.normpath(raw)


def _is_within_directory(root: str, target: str) -> bool:
    """真实路径包含判（挡符号链接/目录联结把 dir 内指到 dir 外）。

    Why 两侧都 realpath：`dir` 根自身可能就在链接之下；只解一侧会把正常文件
    判成越界（`media_files.safe_resolve` 同一条判据）。
    """
    try:
        real_root = os.path.realpath(root)
        real_target = os.path.realpath(target)
        common = os.path.commonpath([real_root, real_target])
    except (OSError, ValueError):
        # 跨盘（commonpath 的 ValueError）或 realpath 失败 ⇒ 一律按越界处理。
        return False
    return os.path.normcase(common) == os.path.normcase(real_root)


def _json_not_found(code: str, message: str) -> JSONResponse:
    """404 的**有体**格子（本口与空体的 `/api/local-file` 404 不同）。"""
    return JSONResponse(status_code=404, content={"code": code, "message": message})


def _workspace_dir(request: Request) -> str:
    """工作区根 = 那**唯一**一个画布服务实例的 `workspace_dir`（由构造注入）。"""
    return str(request.app.state.canvas_service.workspace_dir)


def _validate_absolute_directory(
    directory: Any,
    *,
    required_message: str,
    absolute_message: str,
    directory_message: str,
    directory_code: str,
    not_found_template: str,
) -> JSONResponse | None:
    """scan-media / workspace-summary 共用的控制器级校验。
    两个路由的**消息不一样**（"dir is not a directory" 对
    "dir must be a directory"），所以消息与码作为参数进来。

    ⚠️ 数组输入：`os.path.isabs(数组)` 抛 TypeError → **500**——
    `path.isAbsolute(数组)` 同一处置（上游同样 500），这里**故意不拦**，让它自然发生。
    """
    if not directory:
        return _bad_request(DIR_QUERY_REQUIRED_CODE, required_message)
    if not os.path.isabs(directory):
        return _bad_request(DIR_NOT_ABSOLUTE_CODE, absolute_message)
    try:
        stat_result = os.stat(directory)
        if not stat_module.S_ISDIR(stat_result.st_mode):
            return _bad_request(directory_code, directory_message)
    except OSError:
        return _bad_request(DIR_NOT_FOUND_CODE, not_found_template.format(directory))
    return None


# ── DTO 校验（`ValidationPipe` 的白名单 + 按字段约束，发第一条消息）────

def _mention_search_dto_first_message(request: Request) -> str | None:
    """查询参数 DTO（workspace / q / limit）+ whitelist/forbidNonWhitelisted。

    顺序：whitelist 错误在前，随后 workspace → q → limit（注册序）。
    limit 先过 `@Type(() => Number)`（JS `Number()` 转换），
    再 `@IsInt @Min(1) @Max(100)`。
    """
    messages: list[str] = []
    for key in request.query_params.keys():
        if key not in MENTION_SEARCH_ALLOWED_QUERY:
            messages.append(f"property {key} should not exist")
    workspace = _query_value(request, "workspace")
    query = _query_value(request, "q")
    limit_raw = _query_value(request, "limit")
    if workspace is None or not isinstance(workspace, str):
        messages.append("workspace must be a string")
    if query is not None and not isinstance(query, str):
        messages.append("q must be a string")
    if limit_raw is not None:
        limit = parse_number(limit_raw)
        if limit is None or not float(limit).is_integer():
            messages.append("limit must be an integer number")
        elif limit < 1:
            messages.append("limit must not be less than 1")
        elif limit > MAX_LIMIT:
            messages.append("limit must not be greater than 100")
    return messages[0] if messages else None


def _check_conflicts_dto_first_message(payload: Any) -> str | None:
    """check-conflicts 的请求体 DTO 与条目 DTO +
    whitelist/forbidNonWhitelisted。顺序照 DTO 校验器：顶层 whitelist →
    items 三约束 → 逐条目（whitelist → name → sourcePath → kind）→ targetDir。"""
    messages: list[str] = []
    if isinstance(payload, dict):
        for key in payload.keys():
            if key not in CHECK_CONFLICTS_ALLOWED_FIELDS:
                messages.append(f"property {key} should not exist")
    items = payload.get("items") if isinstance(payload, dict) else None
    target_dir = payload.get("targetDir") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        messages.append("items must be an array")
    else:
        if not items:
            messages.append("items should not be empty")
        if len(items) > MAX_BATCH_PATHS:
            messages.append(
                f"items must contain no more than {MAX_BATCH_PATHS} elements"
            )
        for index, item in enumerate(items):
            prefix = f"items.{index}."
            if isinstance(item, dict):
                for key in item.keys():
                    if key not in CHECK_CONFLICTS_ITEM_ALLOWED_FIELDS:
                        messages.append(f"{prefix}property {key} should not exist")
            name = item.get("name") if isinstance(item, dict) else None
            if not isinstance(name, str):
                messages.append(f"{prefix}name must be a string")
                messages.append(f"{prefix}name should not be empty")
                messages.append(
                    f"{prefix}name must be a basename without path separators or NUL"
                )
            elif name == "":
                messages.append(f"{prefix}name should not be empty")
                messages.append(
                    f"{prefix}name must be a basename without path separators or NUL"
                )
            elif _basename_separator_re.search(name):
                messages.append(
                    f"{prefix}name must be a basename without path separators or NUL"
                )
            source_path = item.get("sourcePath") if isinstance(item, dict) else None
            if source_path is not None and not isinstance(source_path, str):
                messages.append(f"{prefix}sourcePath must be a string")
            kind = item.get("kind") if isinstance(item, dict) else None
            if kind is not None and kind not in ("file", "folder"):
                messages.append(
                    f"{prefix}kind must be one of the following values: file, folder"
                )
    if target_dir is not None and not isinstance(target_dir, str):
        messages.append("targetDir must be a string")
    return messages[0] if messages else None


async def _parse_body(request: Request) -> tuple[Any | None, JSONResponse | None]:
    """请求体 → JSON。三件事的次序与 `small_routes._parse_body` 一致：
    体积先判 → 零长度 = `{}`（JSON 请求体解析器 strict 特判）→
    解析失败 = 400 `INVALID_JSON`。"""
    from server.app import _payload_too_large, _read_body_within_limit

    raw = await _read_body_within_limit(request)
    if raw is None:
        return None, _payload_too_large()
    try:
        return (json.loads(raw) if raw else {}), None
    except (ValueError, RecursionError):
        logger.warning("rejected a files body that is not valid JSON")
        return None, JSONResponse(
            status_code=400, content={"code": "INVALID_JSON"}
        )


# ── 路由 ────────────────────────────────────────────────────────────────


@router.get("/api/workspace")
async def get_workspace(request: Request) -> dict[str, str]:
    """`{dir: <工作区根>}`——只读内存，不碰盘。"""
    return {"dir": _workspace_dir(request)}


@router.post("/api/workspace", status_code=201)
async def set_workspace(request: Request) -> dict[str, Any]:
    """`{ok: true, dir}`。**无参数、不写任何状态**——
    名字叫 set、实际是读。POST 无 `@HttpCode` → 201。"""
    return {"ok": True, "dir": _workspace_dir(request)}


@router.get("/api/files")
async def files_list(request: Request) -> dict[str, Any]:
    """`list_files`（`canvas/files_read_service.py`）的控制器入口。"""
    type_filter = _query_value(request, "type")
    sort = _query_value(request, "sort")
    # Why 挪线程：list_files 体内 os.scandir/os.stat 递归扫盘，直接跑会卡事件循环。
    return await asyncio.to_thread(
        list_files, _workspace_dir(request), type_filter, sort
    )


@router.get("/api/files/scan-media")
async def scan_media(request: Request) -> Any:
    """limit 解析照 `parseInt(str, 10)`，NaN/缺席 → 3。"""
    directory = _query_value(request, "dir")
    # Why 挪线程：控制器级校验里的 stat 是盘上调用，路由不该靠它卡事件循环。
    failure = await asyncio.to_thread(
        _validate_absolute_directory,
        directory,
        required_message="dir query parameter is required",
        absolute_message="dir must be an absolute path",
        directory_message="dir is not a directory",
        directory_code=DIR_NOT_DIRECTORY_CODE,
        not_found_template="目录不存在：{}",
    )
    if failure is not None:
        return failure
    limit_raw = _query_value(request, "limit")
    limit = js_parse_int(limit_raw) if limit_raw else 3
    # opt-in：`includeMtime=1` 才多回 `mtimeMs`；不给时出网体不含 `mtimeMs`。
    include_mtime = _query_value(request, "includeMtime") == "1"
    # Why 挪线程：scan_media_files 体内 os.scandir/os.stat 扫目录，属盘上阻塞。
    files = await asyncio.to_thread(
        scan_media_files,
        directory,
        3 if limit is None else limit,
        include_mtime=include_mtime,
    )
    return {"files": files}


@router.get("/api/files/workspace-summary")
async def workspace_summary(request: Request) -> Any:
    """**注意**与 scan-media 的措辞差一个词：
    "dir must be a directory"（scan-media 是 "dir is not a directory"）。"""
    directory = _query_value(request, "dir")
    # Why 挪线程：同上（workspace-summary 与 scan-media 共用这层校验）。
    failure = await asyncio.to_thread(
        _validate_absolute_directory,
        directory,
        required_message="dir query parameter is required",
        absolute_message="dir must be an absolute path",
        directory_message="dir must be a directory",
        directory_code=DIR_MUST_BE_DIRECTORY_CODE,
        not_found_template="目录不存在：{}",
    )
    if failure is not None:
        return failure
    # Why 挪线程：summarize_workspace_media_files 递归 scandir 整个工作区。
    return await asyncio.to_thread(summarize_workspace_media_files, directory)


@router.get("/api/files/mention-search")
async def mention_search(request: Request) -> Any:
    """查询 DTO 校验（whitelist + 约束）→ 控制器级校验 →
    `get_mention_search_service().search`（客户端断开时中止遍历）。"""
    dto_message = _mention_search_dto_first_message(request)
    if dto_message is not None:
        return JSONResponse(
            status_code=400,
            content={"code": INVALID_REQUEST_CODE, "message": dto_message},
        )
    workspace = _query_value(request, "workspace")
    query = _query_value(request, "q")
    limit_raw = _query_value(request, "limit")
    if not workspace or not os.path.isabs(workspace):
        return _bad_request(
            WORKSPACE_NOT_ABSOLUTE_CODE, "workspace must be an absolute path"
        )
    try:
        stat_result = await asyncio.to_thread(os.stat, workspace)
        if not stat_module.S_ISDIR(stat_result.st_mode):
            return _bad_request(
                WORKSPACE_NOT_DIRECTORY_CODE, "workspace is not a directory"
            )
    except OSError:
        return _bad_request(WORKSPACE_NOT_FOUND_CODE, f"工作区不存在：{workspace}")
    limit = int(parse_number(limit_raw)) if limit_raw is not None else None
    return await get_mention_search_service().search(
        workspace,
        query,
        limit,
        is_aborted=request.is_disconnected,
    )


@router.post("/api/files/check-conflicts", status_code=201)
async def check_conflicts_route(request: Request) -> Any:
    """`check_conflicts`（`canvas/files_read_service.py`，纯 stat）的控制器入口。
    POST 无 `@HttpCode` → **201**。"""
    payload, failure = await _parse_body(request)
    if failure is not None:
        return failure
    dto_message = _check_conflicts_dto_first_message(payload)
    if dto_message is not None:
        return JSONResponse(
            status_code=400,
            content={"code": INVALID_REQUEST_CODE, "message": dto_message},
        )
    items = payload.get("items") if isinstance(payload, dict) else None
    target_dir = payload.get("targetDir") if isinstance(payload, dict) else None
    try:
        # Why 挪线程：check_conflicts 对每个条目 os.stat，批量时是盘上阻塞。
        return await asyncio.to_thread(
            check_conflicts, _workspace_dir(request), items, target_dir
        )
    except PathTraversalDetectedError as error:
        return _bad_request(PATH_TRAVERSAL_CODE, str(error))


@router.get("/api/files/dirs")
async def files_dirs(request: Request) -> dict[str, Any]:
    """`list_dirs`（`canvas/files_read_service.py`）的控制器入口。"""
    # Why 挪线程：list_dirs 递归 os.scandir 整个工作区，直接跑会卡事件循环。
    return await asyncio.to_thread(list_dirs, _workspace_dir(request))


@router.get("/api/files/content")
async def file_content(request: Request) -> Any:
    """`{content}`。四个拒绝格：缺 path 400 → Stardust 403 →
    越界 400 → 读失败 404（**有体**，固定 message——上游 `NotFoundError`）。"""
    file_path = _query_value(request, "path")
    if not file_path:
        return _bad_request(PATH_QUERY_REQUIRED_CODE, "path query parameter is required")
    try:
        # Why 挪线程：read_content 体内 Path.read_bytes 读整个文件，大文件会占住事件循环。
        content = await asyncio.to_thread(
            read_content, _workspace_dir(request), file_path
        )
    except StardustPathRestrictedError as error:
        return JSONResponse(
            status_code=403,
            content={"code": STARDUST_PATH_RESTRICTED_CODE, "message": str(error)},
        )
    except PathTraversalDetectedError as error:
        return _bad_request(PATH_TRAVERSAL_CODE, str(error))
    except ReadContentNotFoundError as error:
        # 上游 `NotFoundError` 这一格——**有体**：
        # `{statusCode:404, message:"File not found: <rel>", error:"Not Found"}`。
        # 本边界补码：`{code, message}`，message 用固定文案。
        return JSONResponse(
            status_code=404,
            content={"code": FILE_NOT_FOUND_CODE, "message": str(error)},
        )
    return {"content": content}


@router.get("/api/local-file")
async def serve_local_file(request: Request) -> Response:
    """按**绝对路径**出本地文件。

    出网路径：path 校验（缺 → 400 / 非绝对 → 400）→ stat（非文件/读失败 → 404
    空体）→ 原字节送出。`?w=` 也接了：image 走 Pillow、video 走
    ffmpeg 抽帧、audio 原字节 + warning。HEIC 不转 JPEG（见模块 docstring）；
    HEIC 在转换器缺席时回退原字节（与图片解码失败同一处置）。"""
    file_path = _query_value(request, "path")
    if not file_path:
        return _bad_request(PATH_QUERY_REQUIRED_CODE, "path query parameter is required")
    if not os.path.isabs(file_path):
        return _bad_request(PATH_NOT_ABSOLUTE_CODE, "path must be an absolute path")
    try:
        stat_result = await asyncio.to_thread(os.stat, file_path)
        if not stat_module.S_ISREG(stat_result.st_mode):
            return _not_found()
    except OSError:
        return _not_found()
    width = parse_image_thumbnail_width(_query_value(request, "w"))
    if width is not None:
        workspace_dir = _workspace_dir(request)
        if is_image_file(file_path):
            # 图片 `?w=`：缩放 + 缓存写 `.stardust/.thumbnails/`。
            # 本实现用 Pillow，失败/不放大回原图。
            response = await _serve_image_thumbnail(
                request, file_path, width, workspace_thumbnail_dir(workspace_dir)
            )
            if response is not None:
                return response
        elif is_video_file(file_path):
            # 视频 `?w=`：ffmpeg 抽帧。
            response = await _serve_local_video_thumbnail(
                request, workspace_dir, file_path, width
            )
            if response is not None:
                return response
        elif is_audio_file(file_path):
            # 音频 `?w=`：波形图缩略。本地绝对路径的音频波形口未建
            # （`get_thumbnail` 只吃工作区相对路径）⇒ 原字节 + warning。
            logger.warning(
                "local-file audio thumbnail is not implemented; serving the "
                "original file (requested w=%s for %s)",
                width,
                file_path,
            )
    return FileResponse(file_path, headers={"Cache-Control": CACHE_CONTROL_VALUE})


@router.get(LOCAL_VIDEO_THUMBNAIL_ROUTE, response_model=None)
async def serve_local_video_thumbnail(request: Request) -> Response:
    r"""`GET /api/local-video-thumbnail?path=&dir=&w=`（本地绝对路径视频抽帧口）。

    项目资产卡要“本地绝对路径视频抽帧”：`/api/thumbnail/{path}` 只吃工作区
    相对路径，绝对路径会被 `safe_resolve` 判越界。本口先做 D-10 + realpath
    包含判，再复用 `get_local_video_thumbnail`（OS 临时目录缓存 + 作业门）。

    三类越界（绝对路径在 dir 外 / 含 `..` / 跨盘或盘符不符）都回 400
    `PATH_OUT_OF_ROOT`；缺参/相对路径/UNC 回 400 `PATH_NOT_ABSOLUTE`；
    非视频 400 `THUMBNAIL_UNSUPPORTED_TYPE`；文件不在 404 `FILE_NOT_FOUND`；
    ffmpeg 没配 500 `FFMPEG_UNAVAILABLE`；作业门满/超时 503（手写体）。

    ⚠️ `dir` 是调用方给的“允许根”：本口保证 `path` 在 `dir` 内，但不保证
    `dir` 本身是注册项目目录（与 `/api/local-file` 同一暴露面；要硬白名单
    可再挂 `list_projects`）。
    """
    raw_path = _query_value(request, "path")
    if not raw_path:
        return _bad_request(
            PATH_QUERY_REQUIRED_CODE, "path query parameter is required"
        )
    raw_dir = _query_value(request, "dir")
    if not raw_dir:
        return _bad_request(
            DIR_QUERY_REQUIRED_CODE, "dir query parameter is required"
        )

    try:
        path_value = _validate_absolute_local_path(
            raw_path, label="path", out_of_root_message=PATH_OUT_OF_ROOT_MESSAGE
        )
    except LocalPathRejectedError as error:
        logger.warning("local-video-thumbnail rejected path: %s", error)
        return _bad_request(error.code, error.message)
    try:
        dir_value = _validate_absolute_local_path(
            raw_dir, label="dir", out_of_root_message=DIR_INVALID_MESSAGE
        )
    except LocalPathRejectedError as error:
        logger.warning("local-video-thumbnail rejected dir: %s", error)
        return _bad_request(error.code, error.message)

    # 跨盘/盘符不符：先按盘符判一次，比 commonpath 的 ValueError 更好读。
    if os.name == "nt":
        path_drive = os.path.splitdrive(path_value)[0].lower()
        dir_drive = os.path.splitdrive(dir_value)[0].lower()
        if path_drive != dir_drive:
            logger.warning("local-video-thumbnail rejected a cross-drive path")
            return _bad_request(PATH_OUT_OF_ROOT_CODE, PATH_OUT_OF_ROOT_MESSAGE)

    try:
        dir_stat = await asyncio.to_thread(os.stat, dir_value)
    except OSError:
        return _bad_request(
            DIR_NOT_FOUND_CODE, f"目录不存在：{dir_value}"
        )
    if not stat_module.S_ISDIR(dir_stat.st_mode):
        return _bad_request(DIR_NOT_DIRECTORY_CODE, "dir is not a directory")

    # Why 先包含判、后 stat path：dir 外的路径不该因为我们 stat 过而暴露“在不在”。
    if not await asyncio.to_thread(_is_within_directory, dir_value, path_value):
        logger.warning("local-video-thumbnail rejected a path outside dir")
        return _bad_request(PATH_OUT_OF_ROOT_CODE, PATH_OUT_OF_ROOT_MESSAGE)

    stat_result = await asyncio.to_thread(
        _stat_regular_file, Path(path_value)
    )
    if stat_result is None:
        return _json_not_found(FILE_NOT_FOUND_CODE, "文件不存在")
    if not is_video_file(path_value):
        extension = os.path.splitext(path_value)[1].lower()
        return _bad_request(
            THUMBNAIL_UNSUPPORTED_TYPE_CODE,
            f"Unsupported file type for thumbnail: {extension}",
        )

    width = parse_blob_preview_width(_query_value(request, "w"))
    try:
        thumb_path = await get_thumbnail_service(
            Path(_workspace_dir(request))
        ).get_local_video_thumbnail(path_value, width)
    except ThumbnailBusyError as error:
        # Why 懒 import：`thumbnail.py` 在顶层 import 本文件的 `_query_value`，
        # 顶层互相 import 会成环；这两个符号只在错误分支需要。
        from server.routers.thumbnail import _busy_response

        logger.warning("local-video-thumbnail job gate is busy: %s", error)
        return _busy_response(str(error))
    except ThumbnailWidthOutOfRangeError as error:
        return _bad_request(THUMBNAIL_WIDTH_OUT_OF_RANGE_CODE, str(error))
    except ThumbnailGenerationFailedError as error:
        return _json_not_found(THUMBNAIL_GENERATION_FAILED_CODE, str(error))
    except (FfmpegNotConfiguredError, FfmpegNotFoundError) as error:
        # 本口独有的状态：响亮地报 + 错误句里带配置方式。
        from server.routers.thumbnail import FFMPEG_UNAVAILABLE_CODE

        logger.error("local-video-thumbnail cannot run: %s", error)
        return JSONResponse(
            status_code=500,
            content={"code": FFMPEG_UNAVAILABLE_CODE, "message": str(error)},
        )

    thumb_stat = await asyncio.to_thread(_stat_regular_file, thumb_path)
    if thumb_stat is None:
        # 到不了：命中或刚生成的。到了就是竞态（缓存被清）——按生成失败回。
        logger.warning("local-video-thumbnail vanished before serving: %s", thumb_path)
        return _json_not_found(
            THUMBNAIL_GENERATION_FAILED_CODE, "生成缩略图失败"
        )

    response = _serve_static_file(request, thumb_path, thumb_stat)
    if response.status_code != 304:
        response.headers["content-type"] = THUMBNAIL_CONTENT_TYPE
    return response


__all__ = [
    "CHECK_CONFLICTS_ALLOWED_FIELDS",
    "CHECK_CONFLICTS_ITEM_ALLOWED_FIELDS",
    "DIR_MUST_BE_DIRECTORY_CODE",
    "DIR_NOT_ABSOLUTE_CODE",
    "DIR_NOT_DIRECTORY_CODE",
    "DIR_NOT_FOUND_CODE",
    "DIR_QUERY_REQUIRED_CODE",
    "DIR_INVALID_MESSAGE",
    "FILE_NOT_FOUND_CODE",
    "STARDUST_PATH_RESTRICTED_CODE",
    "LOCAL_VIDEO_THUMBNAIL_ROUTE",
    "MAX_BATCH_PATHS",
    "MENTION_SEARCH_ALLOWED_QUERY",
    "PATH_NOT_ABSOLUTE_CODE",
    "PATH_OUT_OF_ROOT_CODE",
    "PATH_OUT_OF_ROOT_MESSAGE",
    "PATH_QUERY_REQUIRED_CODE",
    "PATH_TRAVERSAL_CODE",
    "WORKSPACE_NOT_ABSOLUTE_CODE",
    "WORKSPACE_NOT_DIRECTORY_CODE",
    "WORKSPACE_NOT_FOUND_CODE",
    "THUMBNAIL_GENERATION_FAILED_CODE",
    "THUMBNAIL_UNSUPPORTED_TYPE_CODE",
    "THUMBNAIL_WIDTH_OUT_OF_RANGE_CODE",
    "router",
]
