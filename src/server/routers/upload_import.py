r"""上传与导入路由 —— `api/upload` 族 5 条 + `api/files/import-*` 2 条。

| 路由 | 状态码 | 要点 |
|---|---|---|
| `POST api/upload` | 201 / 400 / 413（超 500MB）/ 500 | multipart 文件字段 `file`。**文件上限 500MB**：多部分表单解析注册 `fileSize: 500*1024*1024`，文件拦截器继承模块 options |
| `POST api/upload/commit` | 201 / 400 / 409 / 422 | 提交暂存文件 |
| `POST api/upload/commit/abort` | 201 / 400 / 409 | 放弃已提交文件 |
| `POST api/upload/commit/finalize` | 201 / 400 | 终结已提交文件 |
| `POST api/upload/staging/delete` | 201 / 400 / 409 | 删除暂存文件 |
| `POST api/files/import-external` | 201 / 400 | 外部路径导入 |
| `POST api/files/import-url` | 201 / 400 | URL 导入 |

`POST api/files/upload-cdn` **不做**——云网关空转。

## 三样判据的口径

| 项 | 口径 | 证据 |
|---|---|---|
| **body 上限** | JSON 六条 = **100KB**（JSON 请求体解析器全局未给 limit → 默认 `'100kb'`；按路径 parser 清单里**没有**本族任何一条）；`api/upload` 的文件 = **500MB**（`FilesModule` 的多部分表单解析注册 `fileSize: 500*1024*1024`；文件拦截器继承模块 options）——非文件表单字段 1MB（多部分表单解析默认 fieldSize——`MULTIPART_FIELD_LIMITS` 里没有 fieldSize，这半句对） | 上面括号内出处 |
| **文件类型白名单** | **没有**——上传/导入两条链全程无扩展名过滤；只有文件名**清洗**（`/[/\\:\0]/g`→`_`） | 全链 grep 无 fileFilter/mimetype 拒绝 |
| **同名文件** | 直传 `writeFileExclusive`：`wx` 独占 + `(1)`/`(2)`… 1000 次后 `<base>_<时间戳><ext>` 裸写；提交 `findAvailableUploadCommitTarget` 同形状、耗尽回 **409** `Could not reserve an upload target for …`；import-external `uniquePath` `(1)` 起；import-url **幂等**（同名回现有行） | 上面括号内出处 |

## 出网与错误体

- **七条成功路径一律 201**：POST 的默认状态码是 `HttpStatus.CREATED`
  （`RouterResponseController`：`httpCode ? httpCode : getStatusByMethod(requestMethod)`
  + `case POST: return CREATED`；本片 7 条装饰器**都没有** `@HttpCode`）。错误路径照常各自的码
  （400/409/413/422/500）。
- 六条 JSON 路由的校验消息**固定为同一批字面量**（DTO 校验器首条 / HTTP 服务异常字符串）——
  消息文本是接口契约的一部分，改动即破坏调用方匹配。
- 错误体是**本仓库约定** `{code, message}`（`message` 沿用同一批字面量、`code` 是全仓库
  "错误体必带码"同族口径的统一补充）。
- **例外**：`UploadCommitSafePublishUnsupportedError` 的 422 体是**四键对象字面量**
  `{statusCode, error, message, error_code}`——这一条按四键对象字面量原样出网，不套 `{code, message}`。
- 无效 JSON → `{code: "INVALID_JSON"}`（JSON 请求体解析器 strict 先拒，全仓库同一处置）。
- 超 100KB → 413 `{code: "PAYLOAD_TOO_LARGE"}`（全仓库同一处置）。
- 缺 `file` 的 multipart → 500 `{code: "INTERNAL_ERROR", message: "服务器内部错误"}`
  （缺字段按未捕获错误处理，落默认 500 体）。

## 接线（本包不碰 `src/server/app.py`）

- import（加在 `from server.routers.media_files import …` 之后）：
  `from server.routers.upload_import import router as upload_import_router`
- include（加在 `app.include_router(media_files_router)` 之后）：
  `app.include_router(upload_import_router)`
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from typing import Any, Mapping

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse

from canvas.files_import import (
    MAX_BATCH_PATHS,
    import_external,
    import_urls,
)
from canvas.service import Canvas
from canvas.upload_commit import (
    UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED,
    UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED_MESSAGE,
    UploadCommitHttpError,
    UploadCommitSafePublishUnsupportedError,
    abort_upload_commit,
    commit_staged_files,
    delete_staged_files,
    finalize_upload_commit,
    store_uploaded_file,
)

logger = logging.getLogger(__name__)

# ── 线上常量（名字与值同源）───────────────────────────────────────────

# 六条 JSON 路由的 body 上限：JSON 请求体解析器默认 `'100kb'`。
JSON_BODY_LIMIT_BYTES = 100 * 1024

# `api/upload` 的**文件**上限：`FilesModule` 的 `MulterModule.register` 里显式
# `fileSize: 500 * 1024 * 1024`，经 `FileInterceptor` 的
# `{...options2, ...localOptions}` 继承到这条路由。
# 超限的**出网**：本产品上传错误映射
# （`UploadError` 的 `LIMIT_FILE_SIZE` 文案 `"文件过大"` → 413 信封，
# 体 `{code: "PAYLOAD_TOO_LARGE", message: "文件过大"}`）。
UPLOAD_FILE_LIMIT_BYTES = 500 * 1024 * 1024

# 超限的 message（与客户端契约一致的 413 文案）。
UPLOAD_FILE_TOO_LARGE_MESSAGE = "文件过大"

# `storage.outputDir` 的**默认值**（`config.get("storage.outputDir", "./output_files")`
# → `path.resolve` 对网关 cwd 解析）。本实现没有配置层，取同一个默认值。
OUTPUT_DIR_DEFAULT = "./output_files"

# DTO 校验器的消息（`ImportExternalDto` / `ImportUrlDto` 的 DTO 校验文案）。
MUST_BE_ARRAY_MESSAGE = "must be an array"
SHOULD_NOT_BE_EMPTY_MESSAGE = "should not be empty"
TOO_MANY_ELEMENTS_MESSAGE = "must contain no more than {max} elements"
EACH_VALUE_MUST_BE_STRING_MESSAGE = "each value in {field} must be a string"
# forbidNonWhitelisted（全局管道）。
SHOULD_NOT_EXIST_MESSAGE = "property {key} should not exist"

# 默认 500 的那句（`InternalServerErrorException` 默认 message）。
INTERNAL_SERVER_ERROR_MESSAGE = "服务器内部错误"

# 本边界统一补的码（体形状见模块 docstring）。
INVALID_REQUEST_CODE = "INVALID_REQUEST"
INVALID_JSON_CODE = "INVALID_JSON"
PAYLOAD_TOO_LARGE_CODE = "PAYLOAD_TOO_LARGE"
INTERNAL_ERROR_CODE = "INTERNAL_ERROR"

# isUUID 默认版本（"all"）的通用形状：8-4-4-4-12 位十六进制（大小写都收）。
_GENERIC_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE
)

router = APIRouter()


# ── 助手 ──────────────────────────────────────────────────────────────


def _service(request: Request) -> Canvas:
    """这个 app 上那**唯一**一个画布服务（`workspace_dir` == 工作区根）。

    与 `media_files._service` 同一形状：各路由统一从 `app.state.canvas_service`
    取同一个服务。
    """
    return request.app.state.canvas_service


def _workspace_dir(request: Request) -> str:
    return os.fspath(_service(request).workspace_dir)


def _default_base_dir() -> str:
    """`storage.defaultBaseDir`——相对路径按进程 cwd 解析。"""
    return os.path.abspath(OUTPUT_DIR_DEFAULT)


async def _read_json_body_within_limit(request: Request) -> bytes | None:
    """读完整 JSON body；超过 100KB 回 `None`（调用方回 413）。

    与 `app._read_body_within_limit` 同形状、不同上限——本族走全局 parser 的
    默认 100KB，不是仓库的 16MB。
    """
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > JSON_BODY_LIMIT_BYTES:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


async def _read_upload_file_within_limit(file: UploadFile) -> bytes | None:
    """读上传文件字节；超过 500MB 回 `None`（调用方回 413）。

    分块读、边读边累计——不为一个超限文件把整份读进内存（多部分表单解析的
    fileSize 也是边收边断）。
    """
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(64 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > UPLOAD_FILE_LIMIT_BYTES:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _invalid_json() -> JSONResponse:
    return JSONResponse(status_code=400, content={"code": INVALID_JSON_CODE})


def _payload_too_large() -> JSONResponse:
    return JSONResponse(status_code=413, content={"code": PAYLOAD_TOO_LARGE_CODE})


def _bad_request(code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=400, content={"code": code, "message": message})


def _conflict(code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=409, content={"code": code, "message": message})


def _internal_error() -> JSONResponse:
    return JSONResponse(
        status_code=500,
        content={"code": INTERNAL_ERROR_CODE, "message": INTERNAL_SERVER_ERROR_MESSAGE},
    )


def _upload_commit_error_response(error: UploadCommitHttpError) -> JSONResponse:
    return JSONResponse(
        status_code=error.status_code, content={"code": error.code, "message": error.message}
    )


def _safe_publish_unsupported_response() -> JSONResponse:
    """422 体是四键对象字面量，**键序固定**。"""
    return JSONResponse(
        status_code=422,
        content={
            "statusCode": 422,
            "error": "Unprocessable Entity",
            "message": UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED_MESSAGE,
            "error_code": UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED,
        },
    )


def _parse_json_body(raw: bytes | None) -> dict[str, Any] | list[Any] | None:
    """body → JSON 对象或数组；`None` = 超限（调用方回 413）。

    JSON 请求体解析器 strict 只收对象与数组；其余（null/字符串/数字）
    同样拒绝 → 由调用方回 `INVALID_JSON`（全仓库同一处置）。
    """
    if raw is None:
        return None
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (ValueError, RecursionError):
        raise _JsonRejected()
    if isinstance(parsed, (dict, list)):
        return parsed
    raise _JsonRejected()


class _JsonRejected(Exception):
    """body 不是合法 JSON 对象/数组——回 `INVALID_JSON` 的内部信号。"""


def _validate_dto_array_field(
    body: Mapping[str, Any], field: str, *, whitelist: frozenset[str]
) -> tuple[list[str] | None, str | None]:
    """DTO 那两条（`import-external` / `import-url`）的校验，返回 `(值, 错误消息)`。

    顺序与 DTO 校验器 首条消息对齐：forbidNonWhitelisted（按 body 键序）先说话，
    再 IsArray → ArrayNotEmpty → ArrayMaxSize(100) → IsString(each)。
    """
    for key in body:
        if key not in whitelist:
            return None, SHOULD_NOT_EXIST_MESSAGE.format(key=key)
    value = body.get(field)
    if not isinstance(value, list):
        return None, f"{field} {MUST_BE_ARRAY_MESSAGE}"
    if len(value) == 0:
        return None, f"{field} {SHOULD_NOT_BE_EMPTY_MESSAGE}"
    if len(value) > MAX_BATCH_PATHS:
        return None, f"{field} {TOO_MANY_ELEMENTS_MESSAGE.format(max=MAX_BATCH_PATHS)}"
    if any(not isinstance(entry, str) for entry in value):
        return None, EACH_VALUE_MUST_BE_STRING_MESSAGE.format(field=field)
    return value, None


def _is_uuid(value: Any) -> bool:
    """DTO 校验器 `isUUID` 默认版本（"all"）——通用 8-4-4-4-12 形状。

    与 `UPLOAD_COMMIT_OPERATION_ID_PATTERN`（版本位/变体位更严）是**两套判据**：
    控制器先过这套（`operationId must be a UUID`），服务再过那套
    （`Invalid upload commit operation id`）。
    """
    return isinstance(value, str) and bool(_GENERIC_UUID_RE.match(value))


# ── 路由 ──────────────────────────────────────────────────────────────


@router.post("/api/upload")
async def upload(
    request: Request,
    file: UploadFile | None = File(default=None),
    folder: str | None = Form(default=None),
    use_default_dir: str | None = Form(default=None, alias="useDefaultDir"),
    staging: str | None = Form(default=None),
) -> JSONResponse:
    """`POST api/upload`。

    ⚠️ 与 `writeContent` 的 `unique` 同族的口径：`useDefaultDir === "true"` /
    `staging === "true"` 是**严格字符串比较**——`"1"` 不算。
    """
    if file is None:
        # 缺 `file` 字段按未捕获错误处理 → 默认 500。
        logger.warning("upload rejected: multipart `file` field is missing")
        return _internal_error()
    file_bytes = await _read_upload_file_within_limit(file)
    if file_bytes is None:
        # 这一格是 **413**（链见 `UPLOAD_FILE_LIMIT_BYTES` 的注释）；message 用固定
        # 字面量 "文件过大"；体形状按仓库 `{code, message}` 同族约定。
        logger.warning("upload rejected: file exceeds %d bytes", UPLOAD_FILE_LIMIT_BYTES)
        return JSONResponse(
            status_code=413,
            content={"code": PAYLOAD_TOO_LARGE_CODE, "message": UPLOAD_FILE_TOO_LARGE_MESSAGE},
        )
    try:
        result = await asyncio.to_thread(
            store_uploaded_file,
            file_bytes,
            file.filename or "",
            folder=folder,
            use_default_dir=use_default_dir == "true",
            staging=staging == "true",
            workspace_dir=_workspace_dir(request),
            default_base_dir=_default_base_dir(),
            vault=_service(request).vault,
        )
    except UploadCommitHttpError as error:
        return _upload_commit_error_response(error)
    except Exception:  # noqa: BLE001 — 统一转成 HTTP 映射
        logger.error("upload failed", exc_info=True)
        return _internal_error()
    return JSONResponse(status_code=201, content=result)


@router.post("/api/upload/commit")
async def commit(request: Request) -> JSONResponse:
    """`POST api/upload/commit`。控制器两道闸：paths 数组 → operationId UUID。"""
    raw = await _read_json_body_within_limit(request)
    if raw is None:
        return _payload_too_large()
    try:
        body = _parse_json_body(raw)
    except _JsonRejected:
        return _invalid_json()
    if not isinstance(body, dict):
        return _bad_request(INVALID_REQUEST_CODE, "paths must be an array")
    paths = body.get("paths")
    if not isinstance(paths, list):
        return _bad_request(INVALID_REQUEST_CODE, "paths must be an array")
    operation_id = body.get("operationId")
    if not _is_uuid(operation_id):
        return _bad_request(INVALID_REQUEST_CODE, "operationId must be a UUID")
    context_paths = body.get("contextPaths")
    if context_paths is None:
        context_paths = []
    if not isinstance(context_paths, list):
        # 这一格按请求形状直接 400 拒（不做隐式类型转换）。
        return _bad_request(INVALID_REQUEST_CODE, "contextPaths must be an array")
    try:
        result = await asyncio.to_thread(
            commit_staged_files,
            _workspace_dir(request),
            paths,
            operation_id,
            context_paths,
            _service(request).vault,
        )
    except UploadCommitSafePublishUnsupportedError:
        return _safe_publish_unsupported_response()
    except UploadCommitHttpError as error:
        return _upload_commit_error_response(error)
    except Exception:  # noqa: BLE001
        logger.error("upload commit failed", exc_info=True)
        return _internal_error()
    return JSONResponse(status_code=201, content=result)


@router.post("/api/upload/commit/abort")
async def abort(request: Request) -> JSONResponse:
    """`POST api/upload/commit/abort`。控制器顺序：UUID 先、paths 后。"""
    raw = await _read_json_body_within_limit(request)
    if raw is None:
        return _payload_too_large()
    try:
        body = _parse_json_body(raw)
    except _JsonRejected:
        return _invalid_json()
    if not isinstance(body, dict):
        return _bad_request(INVALID_REQUEST_CODE, "operationId must be a UUID")
    operation_id = body.get("operationId")
    if not _is_uuid(operation_id):
        return _bad_request(INVALID_REQUEST_CODE, "operationId must be a UUID")
    paths = body.get("paths")
    if not isinstance(paths, list):
        return _bad_request(INVALID_REQUEST_CODE, "paths must be an array")
    try:
        await asyncio.to_thread(abort_upload_commit, _workspace_dir(request), operation_id, paths)
    except UploadCommitHttpError as error:
        return _upload_commit_error_response(error)
    except Exception:  # noqa: BLE001
        logger.error("upload commit abort failed", exc_info=True)
        return _internal_error()
    return JSONResponse(status_code=201, content={"ok": True})


@router.post("/api/upload/commit/finalize")
async def finalize(request: Request) -> JSONResponse:
    """`POST api/upload/commit/finalize`。"""
    raw = await _read_json_body_within_limit(request)
    if raw is None:
        return _payload_too_large()
    try:
        body = _parse_json_body(raw)
    except _JsonRejected:
        return _invalid_json()
    if not isinstance(body, dict):
        return _bad_request(INVALID_REQUEST_CODE, "operationId must be a UUID")
    operation_id = body.get("operationId")
    if not _is_uuid(operation_id):
        return _bad_request(INVALID_REQUEST_CODE, "operationId must be a UUID")
    try:
        await asyncio.to_thread(finalize_upload_commit, _workspace_dir(request), operation_id)
    except UploadCommitHttpError as error:
        return _upload_commit_error_response(error)
    except Exception:  # noqa: BLE001
        logger.error("upload commit finalize failed", exc_info=True)
        return _internal_error()
    return JSONResponse(status_code=201, content={"ok": True})


@router.post("/api/upload/staging/delete")
async def staging_delete(request: Request) -> JSONResponse:
    """`POST api/upload/staging/delete`——`@Body("paths")` 只取一个键。"""
    raw = await _read_json_body_within_limit(request)
    if raw is None:
        return _payload_too_large()
    try:
        body = _parse_json_body(raw)
    except _JsonRejected:
        return _invalid_json()
    paths = body.get("paths") if isinstance(body, dict) else None
    if not isinstance(paths, list):
        return _bad_request(INVALID_REQUEST_CODE, "paths must be an array")
    try:
        await asyncio.to_thread(delete_staged_files, _workspace_dir(request), paths)
    except UploadCommitHttpError as error:
        return _upload_commit_error_response(error)
    except Exception:  # noqa: BLE001
        logger.error("staged upload delete failed", exc_info=True)
        return _internal_error()
    return JSONResponse(status_code=201, content={"ok": True})


@router.post("/api/files/import-external")
async def import_external_route(request: Request) -> JSONResponse:
    """`POST api/files/import-external`——`ImportExternalDto` 白名单 `{paths}`。"""
    raw = await _read_json_body_within_limit(request)
    if raw is None:
        return _payload_too_large()
    try:
        body = _parse_json_body(raw)
    except _JsonRejected:
        return _invalid_json()
    if not isinstance(body, dict):
        body = {}
    paths, message = _validate_dto_array_field(body, "paths", whitelist=frozenset({"paths"}))
    if message is not None:
        return _bad_request(INVALID_REQUEST_CODE, message)
    assert paths is not None
    try:
        result = await asyncio.to_thread(
            import_external, paths, _workspace_dir(request), _service(request).vault
        )
    except Exception:  # noqa: BLE001
        logger.error("import external failed", exc_info=True)
        return _internal_error()
    return JSONResponse(status_code=201, content=result)


@router.post("/api/files/import-url")
async def import_url_route(request: Request) -> JSONResponse:
    """`POST api/files/import-url`——`ImportUrlDto` 白名单 `{urls}`。"""
    raw = await _read_json_body_within_limit(request)
    if raw is None:
        return _payload_too_large()
    try:
        body = _parse_json_body(raw)
    except _JsonRejected:
        return _invalid_json()
    if not isinstance(body, dict):
        body = {}
    urls, message = _validate_dto_array_field(body, "urls", whitelist=frozenset({"urls"}))
    if message is not None:
        return _bad_request(INVALID_REQUEST_CODE, message)
    assert urls is not None
    try:
        result = await asyncio.to_thread(
            import_urls, urls, _workspace_dir(request), _service(request).vault
        )
    except Exception:  # noqa: BLE001
        logger.error("import url failed", exc_info=True)
        return _internal_error()
    return JSONResponse(status_code=201, content=result)


__all__ = [
    "JSON_BODY_LIMIT_BYTES",
    "router",
]