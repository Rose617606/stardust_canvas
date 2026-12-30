"""文件写路由九条：`mkdir` / `rename` / `fork-rename` / `move` / `copy` /
`duplicate` / `delete` / `PUT content` / `adopt`。

服务面在 `canvas.file_ops`；本层只有三样：

1. **body 上限**（按路由各归各）：
   - `PUT /api/files/content` = **256MB** 专用 JSON parser；
   - 其余八条 = 全局 JSON parser 默认兜底 **100KB**（不在任何放宽名单）。
2. **解析层**（JSON 请求体解析器 strict 模式）：首非空白字节不是 `{`/`[` 就 400
   `{code: INVALID_JSON}` 无 message；空 body 按 `{}` 进 DTO 闸（空体不解析）。
3. **DTO 闸**（本地实现，与 `asset_tags.py` 同族）：whitelist 先于各字段校验、三键剥除
   先于 whitelist、各字段按声明逆序校验。每条消息的文案都有测试钉住（40 例零差异）。

错误体一律 `{code, message}`（本边界约定）。**接线**（app.py 的两行，不在本模块的
改动范围内）：导入 `from server.routers.file_writes import router as file_writes_router`
（与其余路由导入同块，锚 `from server.routers.generation import router as
generation_router`）+ `app.include_router(file_writes_router)`（锚
`app.include_router(media_files_router)` 之后）。
"""

import json
import logging
import os
import re
from typing import Any, Mapping

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse

from canvas import file_ops
from canvas.file_ops import (
    EXT_TYPE_MAP,  # noqa: F401 — 供测试与本模块内 adopt/duplicate 语义引用
    FileOpAssetNotFoundError,
    FileOpBadRequestError,
    FileOpError,
    FileOpForbiddenError,
    FileOpInternalError,
    FileOpNotFoundError,
    FileOpPathConflictError,
    FileOpTooManyFilesError,
    FileOpTraversalError,
    adopt_files_op,
    copy_op,
    delete_op,
    duplicate_op,
    fork_rename_op,
    mkdir_op,
    move_op,
    rename_op,
    write_content_op,
)
from canvas.service import Canvas
from canvas.plugin_data import bucket_keys

logger = logging.getLogger(__name__)

router = APIRouter()

# ── 路由路径 ─────────────────────────────────────────────────────────

MKDIR_PATH = "/api/files/mkdir"
RENAME_PATH = "/api/files/rename"
FORK_RENAME_PATH = "/api/files/fork-rename"
MOVE_PATH = "/api/files/move"
COPY_PATH = "/api/files/copy"
DUPLICATE_PATH = "/api/files/duplicate"
DELETE_PATH = "/api/files/delete"
CONTENT_PATH = "/api/files/content"
ADOPT_PATH = "/api/files/adopt"

# ── 传输层根标记（与前端同值）────────────────────────────────────────
#
# **只用于请求体，不是路径**：根区拖放发 `"."`（空串会被 DTO 闸挡成 400
# `target should not be empty`）。`move_route` 收到它后映射成工作区根的
# 相对空路径，再交给 `canvas.file_ops.move_op`（`_safe_resolve` 对空串解到
# `workspace_dir` 本身）。
# 前端同值常量：`web/src/files/fileTree.ts` 的 `WORKSPACE_ROOT_TARGET`（两端同改）。
WORKSPACE_ROOT_TARGET = "."

# ── body 上限（按路由各归各，细分见模块 docstring）───────────────────

CONTENT_MAX_BODY_BYTES = 256 * 1024 * 1024
DEFAULT_MAX_BODY_BYTES = 100 * 1024

# ── 业务码 ───────────────────────────────────────────────────────────

INVALID_REQUEST_CODE = "INVALID_REQUEST"
INVALID_JSON_CODE = "INVALID_JSON"
INVALID_PATH_CODE = "INVALID_PATH"
PATH_CONFLICT_CODE = "PATH_CONFLICT"
FILE_NOT_FOUND_CODE = "FILE_NOT_FOUND"
ASSET_NOT_FOUND_CODE = "ASSET_NOT_FOUND"
FORBIDDEN_CODE = "FORBIDDEN"
TOO_MANY_EXISTING_FILES_CODE = "TOO_MANY_EXISTING_FILES"
INTERNAL_ERROR_CODE = "INTERNAL_ERROR"

# adopt 幂等头名。
ADOPT_IDEMPOTENCY_HEADER = "idempotency-key"

# DTO 校验器的 UUID 形状校验（任意版本都接受）——请求头校验用。
_ANY_UUID_RE = re.compile(
    r"^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$"
)

# ── DTO 消息（与 DTO 校验器 默认文案一致；有测试钉住）──────────────

_PATH_SHOULD_NOT_BE_EMPTY = "path should not be empty"
_PATH_MUST_BE_A_STRING = "path must be a string"
_NEW_NAME_SHOULD_NOT_BE_EMPTY = "new_name should not be empty"
_NEW_NAME_MUST_BE_A_STRING = "new_name must be a string"
_PATHS_MUST_BE_AN_ARRAY = "paths must be an array"
_PATHS_SHOULD_NOT_BE_EMPTY = "paths should not be empty"
_EACH_VALUE_IN_PATHS_MUST_BE_A_STRING = "each value in paths must be a string"
_TARGET_SHOULD_NOT_BE_EMPTY = "target should not be empty"
_TARGET_MUST_BE_A_STRING = "target must be a string"
_CONTENT_MUST_BE_A_STRING = "content must be a string"
_UNIQUE_MUST_BE_A_BOOLEAN = "unique must be a boolean value"
_TARGET_DIR_SHOULD_NOT_BE_EMPTY = "targetDir should not be empty"
_TARGET_DIR_MUST_BE_A_STRING = "targetDir must be a string"

_MKDIR_WHITELIST = frozenset({"path"})
_RENAME_WHITELIST = frozenset({"path", "new_name"})
_MOVE_WHITELIST = frozenset({"paths", "target"})
_PATHS_WHITELIST = frozenset({"paths"})
_WRITE_CONTENT_WHITELIST = frozenset({"path", "content", "unique"})
_ADOPT_WHITELIST = frozenset({"paths", "targetDir"})

# 剥除的三个原型链键（与 asset_tags 同族）。
_PROTO_KEYS = ("__proto__", "prototype", "constructor")


def _service(request: Request) -> Canvas:
    """这个 app 上那**唯一**一个画布服务（assets.py 同名助手同一理由）。"""
    return request.app.state.canvas_service


# ── 错误体 ───────────────────────────────────────────────────────────


def _bad_request(code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=400, content={"code": code, "message": message})


def _file_op_error_response(error: BaseException) -> JSONResponse:
    """`FileOpError` 族 → `{code, message}` 边界体；非本族 → 500。"""
    if isinstance(error, FileOpBadRequestError):
        return _bad_request(INVALID_REQUEST_CODE, str(error))
    if isinstance(error, FileOpTraversalError):
        logger.warning("path traversal rejected: %r", error)
        return _bad_request(INVALID_PATH_CODE, str(error))
    if isinstance(error, FileOpPathConflictError):
        # P-32：目录建在同名**文件**上。底层 mkdir 抛 EEXIST；本边界把这一格
        # （客户端看得懂的冲突）翻成 409，目标文件保持原样。
        # 409 是"被拒"不是故障 ⇒ 不按 error 记日志（`http_errors.error_response`
        # 的同一口径：400/404/409 不打 error，免得淹掉真正的故障）。
        return JSONResponse(
            status_code=409,
            content={"code": PATH_CONFLICT_CODE, "message": str(error)},
        )
    if isinstance(error, FileOpNotFoundError):
        return JSONResponse(
            status_code=404, content={"code": FILE_NOT_FOUND_CODE, "message": str(error)}
        )
    if isinstance(error, FileOpAssetNotFoundError):
        return JSONResponse(
            status_code=404,
            content={"code": ASSET_NOT_FOUND_CODE, "message": str(error)},
        )
    if isinstance(error, FileOpForbiddenError):
        return JSONResponse(
            status_code=403, content={"code": FORBIDDEN_CODE, "message": str(error)}
        )
    if isinstance(error, FileOpTooManyFilesError):
        return _bad_request(TOO_MANY_EXISTING_FILES_CODE, str(error))
    if isinstance(error, FileOpInternalError):
        logger.error("file op internal failure", exc_info=True)
        return JSONResponse(
            status_code=500,
            content={"code": INTERNAL_ERROR_CODE, "message": str(error)},
        )
    if isinstance(error, file_ops.FileOpPlainError):
        logger.error("file op plain failure", exc_info=True)
        return JSONResponse(
            status_code=500,
            content={"code": INTERNAL_ERROR_CODE, "message": str(error)},
        )
    # 未分类异常 → 500；边界体走约定、message 取异常文本（与 assets.py 同族）。
    logger.error("file op route failed", exc_info=True)
    return JSONResponse(
        status_code=500,
        content={"code": INTERNAL_ERROR_CODE, "message": str(error)},
    )


# ── 解析层 ───────────────────────────────────────────────────────────


async def _read_body_within_limit(request: Request, limit: int) -> bytes | None:
    """读完整 body；超过上限回 `None`（调用方回 413）。

    Why 逐块累计而不是只看 `content-length`：头**可以没有**（分块传输）——只看头的
    实现对分块请求不设防（`app._read_body_within_limit` 同一句 Why，那里是 16MB 口径）。
    """
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _parse_json_body(raw: bytes) -> tuple[Any, JSONResponse | None]:
    """strict → json → 出 `(payload, None)` 或 `(None, 400 响应)`。

    - 空 body：空体不解析 → `{}` 进 DTO 闸。
    - 首非空白字节（跳过 \x20 \x09 \x0a \x0d）不是 `{`/`[`：strict 拒
      → `{code: INVALID_JSON}` 无 message。
    - 其余 JSON 解析失败：同 `{code: INVALID_JSON}`。
    """
    if len(raw) == 0:
        return {}, None
    # strict 的首字符判定：跳过 \x20 \x09 \x0a \x0d 四种空白后取首字节——
    # 只跳过这四种空白，`\x0b` / `\x0c` 这类 exotic 空白同样判违规。
    stripped = raw.lstrip(b" \t\n\r")
    if stripped[:1] not in (b"{", b"["):
        return None, JSONResponse(status_code=400, content={"code": INVALID_JSON_CODE})
    try:
        return json.loads(raw), None
    except (ValueError, RecursionError):
        return None, JSONResponse(status_code=400, content={"code": INVALID_JSON_CODE})


# ── DTO 闸 ───────────────────────────────────────────────────────────


def _strip_proto_keys(value: Any) -> None:
    """三键（`_PROTO_KEYS`）剥除的 JSON 面：剥掉后递归其余值。"""
    if isinstance(value, dict):
        for key in _PROTO_KEYS:
            value.pop(key, None)
        for nested in value.values():
            _strip_proto_keys(nested)
    elif isinstance(value, list):
        for nested in value:
            _strip_proto_keys(nested)


def _first_unknown_key(payload: Mapping[str, Any], whitelist: frozenset[str]) -> str | None:
    """whitelist 的第一条违规键；无违规回 `None`。"""
    for key in bucket_keys(payload):
        if key not in whitelist:
            return key
    return None


def _string_field_message(value: Any, empty_message: str, string_message: str) -> str | None:
    """非空先、字符串后的字段闸；合规回 `None`。

    判据（逐例证实）：缺/空串 → `empty_message`；非字符串非空 → `string_message`。
    """
    if value is None or value == "":
        return empty_message
    if not isinstance(value, str):
        return string_message
    return None


def _paths_field_message(value: Any, *, not_empty: bool) -> str | None:
    """`paths` 字段闸（数组；可选非空；每项字符串；批次上限见 `file_ops.MAX_BATCH_PATHS`）。

    校验顺序：逐项字符串 → 批次上限 → 非空 → 是否数组。`not_empty` 区分 move/copy
    （无空数组禁令，空数组合法）与 delete/duplicate/adopt 三族（有）。
    """
    if isinstance(value, list):
        if any(not isinstance(item, str) for item in value):
            return _EACH_VALUE_IN_PATHS_MUST_BE_A_STRING
        if len(value) > file_ops.MAX_BATCH_PATHS:
            return (
                f"paths must contain no more than {file_ops.MAX_BATCH_PATHS} elements"
            )
        if not_empty and not value:
            return _PATHS_SHOULD_NOT_BE_EMPTY
        return None
    if isinstance(value, str):
        return _PATHS_MUST_BE_AN_ARRAY
    return _EACH_VALUE_IN_PATHS_MUST_BE_A_STRING


def _mkdir_dto_message(payload: Any) -> str | None:
    if isinstance(payload, list):
        if payload:
            return "property 0 should not exist"
        return _PATH_SHOULD_NOT_BE_EMPTY
    if not isinstance(payload, dict):
        return _PATH_SHOULD_NOT_BE_EMPTY
    _strip_proto_keys(payload)
    unknown = _first_unknown_key(payload, _MKDIR_WHITELIST)
    if unknown is not None:
        return f"property {unknown} should not exist"
    return _string_field_message(
        payload.get("path"), _PATH_SHOULD_NOT_BE_EMPTY, _PATH_MUST_BE_A_STRING
    )


def _rename_dto_message(payload: Any) -> str | None:
    if isinstance(payload, list):
        if payload:
            return "property 0 should not exist"
        return _PATH_SHOULD_NOT_BE_EMPTY
    if not isinstance(payload, dict):
        return _PATH_SHOULD_NOT_BE_EMPTY
    _strip_proto_keys(payload)
    unknown = _first_unknown_key(payload, _RENAME_WHITELIST)
    if unknown is not None:
        return f"property {unknown} should not exist"
    message = _string_field_message(
        payload.get("path"), _PATH_SHOULD_NOT_BE_EMPTY, _PATH_MUST_BE_A_STRING
    )
    if message is not None:
        return message
    return _string_field_message(
        payload.get("new_name"),
        _NEW_NAME_SHOULD_NOT_BE_EMPTY,
        _NEW_NAME_MUST_BE_A_STRING,
    )


def _move_dto_message(payload: Any) -> str | None:
    if isinstance(payload, list):
        if payload:
            return "property 0 should not exist"
        return _EACH_VALUE_IN_PATHS_MUST_BE_A_STRING
    if not isinstance(payload, dict):
        return _EACH_VALUE_IN_PATHS_MUST_BE_A_STRING
    _strip_proto_keys(payload)
    unknown = _first_unknown_key(payload, _MOVE_WHITELIST)
    if unknown is not None:
        return f"property {unknown} should not exist"
    message = _paths_field_message(payload.get("paths"), not_empty=False)
    if message is not None:
        return message
    return _string_field_message(
        payload.get("target"), _TARGET_SHOULD_NOT_BE_EMPTY, _TARGET_MUST_BE_A_STRING
    )


def _paths_only_dto_message(payload: Any) -> str | None:
    """delete / duplicate / adopt 三条路由的 paths 部分共用闸。"""
    if isinstance(payload, list):
        if payload:
            return "property 0 should not exist"
        return _EACH_VALUE_IN_PATHS_MUST_BE_A_STRING
    if not isinstance(payload, dict):
        return _EACH_VALUE_IN_PATHS_MUST_BE_A_STRING
    _strip_proto_keys(payload)
    unknown = _first_unknown_key(payload, _PATHS_WHITELIST)
    if unknown is not None:
        return f"property {unknown} should not exist"
    return _paths_field_message(payload.get("paths"), not_empty=True)


def _write_content_dto_message(payload: Any) -> str | None:
    if isinstance(payload, list):
        if payload:
            return "property 0 should not exist"
        return _PATH_SHOULD_NOT_BE_EMPTY
    if not isinstance(payload, dict):
        return _PATH_SHOULD_NOT_BE_EMPTY
    _strip_proto_keys(payload)
    unknown = _first_unknown_key(payload, _WRITE_CONTENT_WHITELIST)
    if unknown is not None:
        return f"property {unknown} should not exist"
    message = _string_field_message(
        payload.get("path"), _PATH_SHOULD_NOT_BE_EMPTY, _PATH_MUST_BE_A_STRING
    )
    if message is not None:
        return message
    content = payload.get("content")
    if not isinstance(content, str):
        return _CONTENT_MUST_BE_A_STRING
    unique = payload.get("unique")
    if unique is not None and not isinstance(unique, bool):
        return _UNIQUE_MUST_BE_A_BOOLEAN
    return None


def _adopt_dto_message(payload: Any) -> str | None:
    if isinstance(payload, list):
        if payload:
            return "property 0 should not exist"
        return _EACH_VALUE_IN_PATHS_MUST_BE_A_STRING
    if not isinstance(payload, dict):
        return _EACH_VALUE_IN_PATHS_MUST_BE_A_STRING
    _strip_proto_keys(payload)
    unknown = _first_unknown_key(payload, _ADOPT_WHITELIST)
    if unknown is not None:
        return f"property {unknown} should not exist"
    message = _paths_field_message(payload.get("paths"), not_empty=True)
    if message is not None:
        return message
    return _string_field_message(
        payload.get("targetDir"),
        _TARGET_DIR_SHOULD_NOT_BE_EMPTY,
        _TARGET_DIR_MUST_BE_A_STRING,
    )


# ── 路由 ─────────────────────────────────────────────────────────────


async def _dto_gated_body(
    request: Request, gate: Any, limit: int
) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    """读 body（上限内）→ 解析层 → DTO 闸。过了回 `(payload, None)`。"""
    raw = await _read_body_within_limit(request, limit)
    if raw is None:
        from server.app import _payload_too_large

        return None, _payload_too_large()
    payload, parse_error = _parse_json_body(raw)
    if parse_error is not None:
        return None, parse_error
    message = gate(payload)
    if message is not None:
        return None, _bad_request(INVALID_REQUEST_CODE, message)
    return payload, None


@router.post(MKDIR_PATH, status_code=status.HTTP_201_CREATED)
async def mkdir_route(request: Request) -> Any:
    payload, error = await _dto_gated_body(request, _mkdir_dto_message, DEFAULT_MAX_BODY_BYTES)
    if error is not None:
        return error
    try:
        return await mkdir_op(_service(request).workspace_dir, payload["path"])
    except FileOpError as file_error:
        return _file_op_error_response(file_error)
    except Exception as unhandled:  # noqa: BLE001 — 兜底转边界体
        return _file_op_error_response(unhandled)


@router.post(RENAME_PATH, status_code=status.HTTP_201_CREATED)
async def rename_route(request: Request) -> Any:
    payload, error = await _dto_gated_body(request, _rename_dto_message, DEFAULT_MAX_BODY_BYTES)
    if error is not None:
        return error
    try:
        return await rename_op(
            _service(request), payload["path"], payload["new_name"]
        )
    except FileOpError as file_error:
        return _file_op_error_response(file_error)
    except Exception as unhandled:  # noqa: BLE001
        return _file_op_error_response(unhandled)


@router.post(FORK_RENAME_PATH, status_code=status.HTTP_201_CREATED)
async def fork_rename_route(request: Request) -> Any:
    # 该路由要求 300 秒传输超时；本仓库无逐路由超时层（◐ 记录）。
    payload, error = await _dto_gated_body(request, _rename_dto_message, DEFAULT_MAX_BODY_BYTES)
    if error is not None:
        return error
    try:
        return await fork_rename_op(
            _service(request).vault,
            _service(request).workspace_dir,
            payload["path"],
            payload["new_name"],
        )
    except FileOpError as file_error:
        return _file_op_error_response(file_error)
    except Exception as unhandled:  # noqa: BLE001
        return _file_op_error_response(unhandled)


@router.post(MOVE_PATH, status_code=status.HTTP_201_CREATED)
async def move_route(request: Request) -> Any:
    payload, error = await _dto_gated_body(request, _move_dto_message, DEFAULT_MAX_BODY_BYTES)
    if error is not None:
        return error
    target = payload["target"]
    if target == WORKSPACE_ROOT_TARGET:
        # 传输标记 → 工作区根（相对空路径）。Why 在路由层映射：`move_op` 的入参
        # 契约是工作区相对路径，标记是前端/后端的传输约定，不该泄进服务面。
        target = ""
    try:
        return await move_op(
            _service(request).workspace_dir,
            payload["paths"],
            target,
            # 本层不碰资产行：行的重绑由监听链在事件到达后完成。`vault` 这一口
            # 是留下的接口缝，见 `canvas/file_ops.py` 的 `move_op` 的 Why。
            vault=_service(request).vault,
        )
    except FileOpError as file_error:
        return _file_op_error_response(file_error)
    except Exception as unhandled:  # noqa: BLE001
        return _file_op_error_response(unhandled)


@router.post(COPY_PATH, status_code=status.HTTP_201_CREATED)
async def copy_route(request: Request) -> Any:
    payload, error = await _dto_gated_body(request, _move_dto_message, DEFAULT_MAX_BODY_BYTES)
    if error is not None:
        return error
    try:
        return await copy_op(
            _service(request).workspace_dir, payload["paths"], payload["target"]
        )
    except FileOpError as file_error:
        return _file_op_error_response(file_error)
    except Exception as unhandled:  # noqa: BLE001
        return _file_op_error_response(unhandled)


@router.post(DUPLICATE_PATH, status_code=status.HTTP_201_CREATED)
async def duplicate_route(request: Request) -> Any:
    payload, error = await _dto_gated_body(request, _paths_only_dto_message, DEFAULT_MAX_BODY_BYTES)
    if error is not None:
        return error
    try:
        return await duplicate_op(
            _service(request).vault, _service(request).workspace_dir, payload["paths"]
        )
    except FileOpError as file_error:
        return _file_op_error_response(file_error)
    except Exception as unhandled:  # noqa: BLE001
        return _file_op_error_response(unhandled)


@router.post(DELETE_PATH, status_code=status.HTTP_201_CREATED)
async def delete_route(request: Request) -> Any:
    payload, error = await _dto_gated_body(request, _paths_only_dto_message, DEFAULT_MAX_BODY_BYTES)
    if error is not None:
        return error
    try:
        return await delete_op(
            _service(request).vault, _service(request).workspace_dir, payload["paths"]
        )
    except FileOpError as file_error:
        return _file_op_error_response(file_error)
    except Exception as unhandled:  # noqa: BLE001
        return _file_op_error_response(unhandled)


@router.put(CONTENT_PATH)
async def write_content_route(request: Request) -> Any:
    payload, error = await _dto_gated_body(
        request, _write_content_dto_message, CONTENT_MAX_BODY_BYTES
    )
    if error is not None:
        return error
    canvas_service = _service(request)
    try:
        result = await write_content_op(
            canvas_service.vault,
            canvas_service.workspace_dir,
            payload["path"],
            payload["content"],
            bool(payload.get("unique")),
        )
    except FileOpError as file_error:
        return _file_op_error_response(file_error)
    except Exception as unhandled:  # noqa: BLE001
        return _file_op_error_response(unhandled)
    # ★ P-330：编辑器直写绕开了画布服务——写成功之后把版本号记录进
    # 服务内存并补发一帧（`.htable`/`.md` 才记录，别的文件原样放过），否则全屏编辑器
    # 里改的东西别的窗口看不到变化。放在 try/except **之后**：文件已经写成了，
    # 这一跳失败不许把保存变成 500（`announce_content_file_write` 的 docstring）。
    # 用回执里的**实际**路径（`unique` 撞名会改它）——记录处对的是盘上那份文件。
    await canvas_service.announce_content_file_write(result["path"])
    return result


@router.post(ADOPT_PATH)
async def adopt_route(request: Request) -> Any:
    payload, error = await _dto_gated_body(request, _adopt_dto_message, DEFAULT_MAX_BODY_BYTES)
    if error is not None:
        return error
    target_dir = payload["targetDir"]
    if not os.path.isabs(target_dir):
        # 目标目录必须是绝对路径。
        return _bad_request(INVALID_REQUEST_CODE, f"targetDir must be absolute: {target_dir}")
    operation_id = request.headers.get(ADOPT_IDEMPOTENCY_HEADER)
    if operation_id is not None and not _ANY_UUID_RE.fullmatch(operation_id):
        # 幂等头必须是 UUID。
        return _bad_request(
            INVALID_REQUEST_CODE, f"{ADOPT_IDEMPOTENCY_HEADER} must be a UUID"
        )
    try:
        result = await adopt_files_op(
            _service(request).vault,
            _service(request).workspace_dir,
            payload["paths"],
            target_dir,
            operation_id,
        )
    except FileOpError as file_error:
        return _file_op_error_response(file_error)
    except Exception as unhandled:  # noqa: BLE001
        return _file_op_error_response(unhandled)
    # errors 非空 → 207（部分成功）。
    status_code = (
        status.HTTP_207_MULTI_STATUS if result["errors"] else status.HTTP_200_OK
    )
    return JSONResponse(status_code=status_code, content=result)


__all__ = ["router"]
