r"""文本版本 9 条路由。

| 路由 | 状态码 | 说明 |
|---|---|---|
| `GET /api/files/versions/diff` | 200 | 查询 DTO 校验 `from` / `to` / `offset` / `limit` |
| `GET /api/files/versions` | 200 | `assetId` / `path` 二选一，两者都缺 → 400 |
| `POST /api/files/versions` | **201** | 未声明 `@HttpCode`——按方法默认，POST → CREATED |
| `POST /api/files/versions/summarize` | **201** | 同上 POST 默认；不调用模型，摘要走「声明优先＋统计兜底」 |
| `GET /api/files/versions/:id/content` | 200 | `Param("id")` + 查询 DTO（offset / limit） |
| `POST /api/files/versions/:id/restore` | **201** | 同上 POST 默认 |
| `POST /api/files/versions/:id/materialize` | **201** | 不绑定 body |
| `PATCH /api/files/versions/:id` | 200 | 按 id 更新 |
| `DELETE /api/files/versions/:id` | 200 | 查不到也 `{ok:true}`（静默跳过） |

**summarize**：`POST /api/files/versions/summarize` 不调用模型，服务层走
「声明优先（已存 note 截 50 CJK）＋统计兜底」（机械拼装器在
`canvas/text_versions.py`）；端点形状为 201、DTO 闸、三段降级、回体三键。
503 支（LLM 出网失败）不建——本实现无出网，没有对应状态。

## DTO 闸（本路由本地实现，判定口径与 `dto_whitelist.check_dto_gate` 相同）

六个 DTO 类的白名单与约束消息取自 DTO 校验器 语义（`SummarizeTextVersionDto`
单独一组）。**本边界单条消息 → 第一条违规**（`dto_whitelist` 模块 docstring 的同一
约定）。次序：先 whitelist（未知键 `property X should not exist`）、后逐项
（装饰器序）。

- `GET /api/files/versions` 的两个参数是 **primitive**（`@Query("assetId")` /
  `@Query("path")`，metatype String）→ 管道整段跳过，**没有白名单**——未知查询
  参数被忽略；重复参数给数组 → 控制器 `!assetId` 判真值 → 服务 `resolveAsset`
  收非字符串 → TypeError → **500**（SQLite 参数绑定不接受数组，同样抛错）。
- 非对象 body（字符串/数组/`null`）→ 按"字段全缺"处理（字符串 body 会报
  `property 0 should not exist`——whitelist 把下标当键；**此边角格未实现**，与
  `assets.py` 同一处置）。

## 错误体：本边界约定

错误体形状为 `{code, message}`：必带码、message 单条字符串；文案与 DTO 校验器
消息模板一致。

## 未建（本包范围外）

- `restore` 成功后的 `canvas.notifyTextAssetReplaced` 推送不做——出网路径完整，
  只少推送。
"""

import json
import logging
from typing import Any, Mapping

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse

from canvas.number_parse import parse_number
from canvas.service import Canvas
from canvas.text_versions import (
    TextVersionContentBudgetExceededError,
    TextVersionCurrentBudgetExceededError,
    TextVersionDiffBudgetExceededError,
    TextVersionDocumentNotFoundError,
    TextVersionEnrollFailedError,
    TextVersionError,
    TextVersionFileNotFoundError,
    TextVersionMaterializeCollisionError,
    TextVersionNotFoundError,
    TextVersionObjectMissingError,
    TextVersionObjectUnavailableError,
    TextVersionPathTraversalError,
    TextVersionRefRequiredError,
    TextVersion,
    TextVersionSnapshotUnstableError,
)
from canvas.plugin_data import bucket_keys
from server.dto_whitelist import PROTOTYPE_BLIND_KEYS

logger = logging.getLogger(__name__)

router = APIRouter()

# JSON 请求体解析器的 `app.use(json())` 默认兜底 = 100kb——这 8 条路由没有放宽 body 上限。
TEXT_VERSION_MAX_BODY_BYTES = 100 * 1024

# 错误体业务码。`INVALID_REQUEST` / `INVALID_JSON` / `INTERNAL_ERROR` 与 `app.py`
# 同值（模块级 import 会成环——`assets.py` 同样处理）。其余是本族新码：这些异常
# 没有自带码，本边界约定"必带码"，按同族补。
INVALID_REQUEST_CODE = "INVALID_REQUEST"
INVALID_JSON_CODE = "INVALID_JSON"
INTERNAL_ERROR_CODE = "INTERNAL_ERROR"
TEXT_VERSION_NOT_FOUND_CODE = "TEXT_VERSION_NOT_FOUND"
TEXT_VERSION_DOCUMENT_NOT_FOUND_CODE = "TEXT_VERSION_DOCUMENT_NOT_FOUND"
TEXT_VERSION_OBJECT_UNAVAILABLE_CODE = "TEXT_VERSION_OBJECT_UNAVAILABLE"
TEXT_VERSION_OBJECT_MISSING_CODE = "TEXT_VERSION_OBJECT_MISSING"
TEXT_VERSION_BUDGET_EXCEEDED_CODE = "TEXT_VERSION_BUDGET_EXCEEDED"
TEXT_VERSION_SNAPSHOT_UNSTABLE_CODE = "TEXT_VERSION_SNAPSHOT_UNSTABLE"
TEXT_VERSION_FILE_NOT_FOUND_CODE = "TEXT_VERSION_FILE_NOT_FOUND"
TEXT_VERSION_MATERIALIZE_COLLISION_CODE = "TEXT_VERSION_MATERIALIZE_COLLISION"
TEXT_VERSION_ENROLL_FAILED_CODE = "TEXT_VERSION_ENROLL_FAILED"
TEXT_VERSION_PATH_TRAVERSAL_CODE = "TEXT_VERSION_PATH_TRAVERSAL"

# 异常 → (状态码, 码)。状态码按上游异常族：NotFoundError → 404、
# BadRequestError → 400、PayloadTooLargeError → 413。
_ERROR_MAP: tuple[tuple[type[BaseException], int, str], ...] = (
    (TextVersionDocumentNotFoundError, 404, TEXT_VERSION_DOCUMENT_NOT_FOUND_CODE),
    (TextVersionNotFoundError, 404, TEXT_VERSION_NOT_FOUND_CODE),
    (TextVersionObjectUnavailableError, 404, TEXT_VERSION_OBJECT_UNAVAILABLE_CODE),
    (TextVersionObjectMissingError, 404, TEXT_VERSION_OBJECT_MISSING_CODE),
    (TextVersionContentBudgetExceededError, 413, TEXT_VERSION_BUDGET_EXCEEDED_CODE),
    (TextVersionDiffBudgetExceededError, 413, TEXT_VERSION_BUDGET_EXCEEDED_CODE),
    (TextVersionCurrentBudgetExceededError, 413, TEXT_VERSION_BUDGET_EXCEEDED_CODE),
    (TextVersionSnapshotUnstableError, 400, TEXT_VERSION_SNAPSHOT_UNSTABLE_CODE),
    (TextVersionFileNotFoundError, 404, TEXT_VERSION_FILE_NOT_FOUND_CODE),
    (TextVersionMaterializeCollisionError, 400, TEXT_VERSION_MATERIALIZE_COLLISION_CODE),
    (TextVersionEnrollFailedError, 400, TEXT_VERSION_ENROLL_FAILED_CODE),
    (TextVersionPathTraversalError, 400, TEXT_VERSION_PATH_TRAVERSAL_CODE),
    (TextVersionRefRequiredError, 400, INVALID_REQUEST_CODE),
)


def _service(request: Request) -> TextVersion:
    """这个 app 上的文本版本服务——懒建、挂在 app.state 上。

    依赖来自 `app.state.canvas_service`（`media_files` 同名助手同一理由）。
    版本服务由 canvas_service 的 vault + 工作区根现拼，缓存一份。
    """
    service = getattr(request.app.state, "text_version_service", None)
    if service is None:
        canvas_service: Canvas = request.app.state.canvas_service
        service = TextVersion(canvas_service.vault, canvas_service.workspace_dir)
        request.app.state.text_version_service = service
    return service


def _bad_request(code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=400, content={"code": code, "message": message})


def _server_error(code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=500, content={"code": code, "message": message})


def _error_response(error: BaseException) -> JSONResponse:
    """已知异常 → 映射体；其余 → 500（调用方负责先记日志）。"""
    for exception_type, status_code, code in _ERROR_MAP:
        if isinstance(error, exception_type):
            return JSONResponse(
                status_code=status_code, content={"code": code, "message": str(error)}
            )
    return _server_error(INTERNAL_ERROR_CODE, str(error))


# ── DTO 闸 ────────────────────────────────────────────────────────────
#
# 各 DTO 类的白名单常量。"在名单里"的判据 = 键上挂着至少一个 DTO 校验器
# 字段声明（dto_whitelist 模块 docstring 同一句）。
_DIFF_QUERY_WHITELIST = frozenset({"from", "to", "offset", "limit"})
_CONTENT_QUERY_WHITELIST = frozenset({"offset", "limit"})
_SAVE_BODY_WHITELIST = frozenset({"assetId", "path", "title", "note", "noteSource", "nodeId"})
_UPDATE_BODY_WHITELIST = frozenset({"title", "note", "noteSource", "pinned"})
_RESTORE_BODY_WHITELIST = frozenset({"autoSnapshotNote", "nodeId"})
_SUMMARIZE_BODY_WHITELIST = frozenset({"assetId", "path", "versionId", "baseVersionId"})

# DTO 校验器 消息模板（`$property` 代换属性名）——取 DTO 校验器的
# 文档默认文案（与 dto_whitelist 的 whitelist 消息同一口径）。
_MUST_BE_STRING = "{property} must be a string"
_SHOULD_NOT_BE_EMPTY = "{property} should not be empty"
_MAX_LENGTH = "{property} must be shorter than or equal to {count} characters"
_IS_IN = "{property} must be one of the following values: {values}"
_IS_BOOLEAN = "{property} must be a boolean value"
_IS_INT = "{property} must be an integer number"
_MIN = "{property} must not be less than {count}"


def _whitelist_message(payload: Mapping[str, Any], whitelist: frozenset[str]) -> str | None:
    """forbidNonWhitelisted 那一半。**第一条**未知键。"""
    if not isinstance(payload, Mapping):
        return None
    for key in bucket_keys(payload):
        if key not in whitelist and key not in PROTOTYPE_BLIND_KEYS:
            return f"property {key} should not exist"
    return None


def _js_number_for_dto(value: Any) -> float | None:
    """`@Type(() => Number)` 的换算：字符串走 `Number()`；单元素数组走元素
    （qs 对 `?offset[]=5` 给 `["5"]`）；多元素数组 → NaN（回 `None`）。"""
    if isinstance(value, str):
        return parse_number(value)
    if isinstance(value, list) and len(value) == 1:
        return parse_number(value[0]) if isinstance(value[0], str) else None
    return None


def _is_int_number(value: Any) -> bool:
    """`Number.isInteger`：`5.0` 算、`5.5` 不算、NaN 不算。"""
    return isinstance(value, (int, float)) and float(value).is_integer()


def _diff_query_gate(payload: Mapping[str, Any]) -> str | None:
    """`TextVersionDiffQueryDto` 的约束。装饰器序：from → to →
    offset → limit。"""
    whitelist_message = _whitelist_message(payload, _DIFF_QUERY_WHITELIST)
    if whitelist_message is not None:
        return whitelist_message
    # from：@IsString @IsNotEmpty（**没有** @IsOptional——缺了就是 400）
    from_value = payload.get("from")
    if not isinstance(from_value, str):
        return _MUST_BE_STRING.format(property="from")
    if from_value == "":
        return _SHOULD_NOT_BE_EMPTY.format(property="from")
    # to：@IsOptional @IsString
    to_value = payload.get("to")
    if to_value is not None and not isinstance(to_value, str):
        return _MUST_BE_STRING.format(property="to")
    # offset：@IsOptional @Type(Number) @IsInt @Min(0)
    offset_value = payload.get("offset")
    if offset_value is not None:
        parsed_offset = _js_number_for_dto(offset_value)
        if not _is_int_number(parsed_offset):
            return _IS_INT.format(property="offset")
        if parsed_offset < 0:
            return _MIN.format(property="offset", count=0)
    # limit：@IsOptional @Type(Number) @IsInt @Min(1)
    limit_value = payload.get("limit")
    if limit_value is not None:
        parsed_limit = _js_number_for_dto(limit_value)
        if not _is_int_number(parsed_limit):
            return _IS_INT.format(property="limit")
        if parsed_limit < 1:
            return _MIN.format(property="limit", count=1)
    return None


def _content_query_gate(payload: Mapping[str, Any]) -> str | None:
    """`TextVersionContentQueryDto`：offset @Min(0)、limit @Min(1)。"""
    whitelist_message = _whitelist_message(payload, _CONTENT_QUERY_WHITELIST)
    if whitelist_message is not None:
        return whitelist_message
    offset_value = payload.get("offset")
    if offset_value is not None:
        parsed_offset = _js_number_for_dto(offset_value)
        if not _is_int_number(parsed_offset):
            return _IS_INT.format(property="offset")
        if parsed_offset < 0:
            return _MIN.format(property="offset", count=0)
    limit_value = payload.get("limit")
    if limit_value is not None:
        parsed_limit = _js_number_for_dto(limit_value)
        if not _is_int_number(parsed_limit):
            return _IS_INT.format(property="limit")
        if parsed_limit < 1:
            return _MIN.format(property="limit", count=1)
    return None


def _save_body_gate(payload: Mapping[str, Any]) -> str | None:
    """`SaveTextVersionDto`。装饰器序：assetId → path → title →
    note → noteSource → nodeId。全字段可选（`{}` 合法——服务端 404 文档查不到）。"""
    whitelist_message = _whitelist_message(payload, _SAVE_BODY_WHITELIST)
    if whitelist_message is not None:
        return whitelist_message
    for property_name in ("assetId", "path", "nodeId"):
        value = payload.get(property_name)
        if value is None:
            continue
        if not isinstance(value, str):
            return _MUST_BE_STRING.format(property=property_name)
        if value == "":
            return _SHOULD_NOT_BE_EMPTY.format(property=property_name)
    for property_name, max_chars in (("title", 120), ("note", 2000)):
        value = payload.get(property_name)
        if value is None:
            continue
        if not isinstance(value, str):
            return _MUST_BE_STRING.format(property=property_name)
        if len(value) > max_chars:
            return _MAX_LENGTH.format(property=property_name, count=max_chars)
    note_source = payload.get("noteSource")
    if note_source is not None and note_source not in ("manual", "ai"):
        return _IS_IN.format(property="noteSource", values="manual, ai")
    return None


def _update_body_gate(payload: Mapping[str, Any]) -> str | None:
    """`UpdateTextVersionDto`。装饰器序：title → note →
    noteSource → pinned。"""
    whitelist_message = _whitelist_message(payload, _UPDATE_BODY_WHITELIST)
    if whitelist_message is not None:
        return whitelist_message
    for property_name, max_chars in (("title", 120), ("note", 2000)):
        value = payload.get(property_name)
        if value is None:
            continue
        if not isinstance(value, str):
            return _MUST_BE_STRING.format(property=property_name)
        if len(value) > max_chars:
            return _MAX_LENGTH.format(property=property_name, count=max_chars)
    note_source = payload.get("noteSource")
    if note_source is not None and note_source not in ("manual", "ai"):
        return _IS_IN.format(property="noteSource", values="manual, ai")
    pinned = payload.get("pinned")
    if pinned is not None and not isinstance(pinned, bool):
        return _IS_BOOLEAN.format(property="pinned")
    return None


def _restore_body_gate(payload: Mapping[str, Any]) -> str | None:
    """`RestoreTextVersionDto`。装饰器序：autoSnapshotNote →
    nodeId。全字段可选。"""
    whitelist_message = _whitelist_message(payload, _RESTORE_BODY_WHITELIST)
    if whitelist_message is not None:
        return whitelist_message
    value = payload.get("autoSnapshotNote")
    if value is not None:
        if not isinstance(value, str):
            return _MUST_BE_STRING.format(property="autoSnapshotNote")
        if len(value) > 2000:
            return _MAX_LENGTH.format(property="autoSnapshotNote", count=2000)
    node_id = payload.get("nodeId")
    if node_id is not None and not isinstance(node_id, str):
        return _MUST_BE_STRING.format(property="nodeId")
    return None


def _summarize_body_gate(payload: Mapping[str, Any]) -> str | None:
    """`SummarizeTextVersionDto`。装饰器序：assetId → path → versionId →
    baseVersionId。全字段可选。

    前三个带 `IsNotEmpty`、`baseVersionId` **不带**——「assetId/path 至少给
    一个」DTO 层不拦，服务 `resolveAsset` 404 兜；body 全透传给服务，JS 真值判
    （`body.versionId ?` / `??`）由服务层做。
    """
    whitelist_message = _whitelist_message(payload, _SUMMARIZE_BODY_WHITELIST)
    if whitelist_message is not None:
        return whitelist_message
    for property_name in ("assetId", "path", "versionId"):
        value = payload.get(property_name)
        if value is None:
            continue
        if not isinstance(value, str):
            return _MUST_BE_STRING.format(property=property_name)
        if value == "":
            return _SHOULD_NOT_BE_EMPTY.format(property=property_name)
    base_version_id = payload.get("baseVersionId")
    if base_version_id is not None and not isinstance(base_version_id, str):
        return _MUST_BE_STRING.format(property="baseVersionId")
    return None


# ── 公共机械 ──────────────────────────────────────────────────────────


async def _read_body_within_limit(request: Request) -> bytes | None:
    """读完整 body；超过 100KB 上限回 `None`（调用方回 413）。

    与 `assets._read_body_within_text_asset_limit` 同一理由：content-length 头
    可以没有（分块传输），故按实际读到的字节数计。
    """
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > TEXT_VERSION_MAX_BODY_BYTES:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _parse_query(request: Request) -> dict[str, Any]:
    """查询串 → 参数 dict（重复键给 list，照 qs 语义）。

    未知键**原样进 payload**——白名单那半在 DTO 闸里判（闸要的就是完整键表）；
    重复键的数组交给闸的 @Type(Number) 换算去判（from/to 的数组 → IsString
    失败 → 400；数字键的数组 → NaN → IsInt 失败 → 400）。
    """
    payload: dict[str, Any] = {}
    for key, value in request.query_params.multi_items():
        existing = payload.get(key)
        if key not in payload:
            payload[key] = value
        elif isinstance(existing, list):
            existing.append(value)
        else:
            payload[key] = [existing, value]
    return payload


# ── 路由 ──────────────────────────────────────────────────────────────


@router.get("/api/files/versions/diff")
async def diff_versions(request: Request) -> Any:
    """`GET /api/files/versions/diff`。"""
    payload = _parse_query(request)
    message = _diff_query_gate(payload)
    if message is not None:
        return _bad_request(INVALID_REQUEST_CODE, message)
    try:
        params: dict[str, Any] = {"from": payload["from"]}
        to_value = payload.get("to")
        if to_value:
            params["to"] = to_value
        offset_value = payload.get("offset")
        if offset_value is not None:
            params["offset"] = int(_js_number_for_dto(offset_value))
        limit_value = payload.get("limit")
        if limit_value is not None:
            params["limit"] = int(_js_number_for_dto(limit_value))
        return _service(request).diff(params)
    except Exception as error:  # noqa: BLE001 — 未知异常走 500 兜底
        logger.error("text versions diff failed", exc_info=True)
        return _error_response(error)


@router.get("/api/files/versions")
async def list_versions(request: Request) -> Any:
    """`GET /api/files/versions`。

    两个参数是 primitive（无 DTO 闸、无白名单）；两者都缺/空 → 400。
    """
    asset_id_values = request.query_params.getlist("assetId")
    path_values = request.query_params.getlist("path")
    asset_id = asset_id_values if len(asset_id_values) > 1 else (
        asset_id_values[0] if asset_id_values else None
    )
    path = path_values if len(path_values) > 1 else (path_values[0] if path_values else None)
    if not asset_id and not path:
        return _bad_request(INVALID_REQUEST_CODE, "assetId or path is required")
    try:
        ref: dict[str, Any] = {}
        if asset_id:
            ref["assetId"] = asset_id
        if path:
            ref["path"] = path
        return _service(request).list(ref)
    except Exception as error:  # noqa: BLE001
        logger.error("text versions list failed", exc_info=True)
        return _error_response(error)


@router.post("/api/files/versions", status_code=status.HTTP_201_CREATED)
async def save_version(request: Request) -> Any:
    """`POST /api/files/versions` → 201。"""
    raw = await _read_body_within_limit(request)
    if raw is None:
        from server.app import _payload_too_large

        return _payload_too_large()
    try:
        payload = json.loads(raw) if raw else {}
    except (ValueError, RecursionError):
        return JSONResponse(status_code=400, content={"code": INVALID_JSON_CODE})
    if not isinstance(payload, Mapping):
        payload = {}
    message = _save_body_gate(payload)
    if message is not None:
        return _bad_request(INVALID_REQUEST_CODE, message)
    try:
        req: dict[str, Any] = {}
        if payload.get("assetId"):
            req["assetId"] = payload["assetId"]
        if payload.get("path"):
            req["path"] = payload["path"]
        if "title" in payload:
            req["title"] = payload["title"]
        if "note" in payload:
            req["note"] = payload["note"]
        if payload.get("noteSource"):
            req["noteSource"] = payload["noteSource"]
        if payload.get("nodeId"):
            req["nodeId"] = payload["nodeId"]
        req["origin"] = "manual"
        return _service(request).save(req)
    except Exception as error:  # noqa: BLE001
        logger.error("text versions save failed", exc_info=True)
        return _error_response(error)


@router.post("/api/files/versions/summarize", status_code=status.HTTP_201_CREATED)
async def summarize_version(request: Request) -> Any:
    """`POST /api/files/versions/summarize` → 201。

    不调用模型，服务层走「声明优先＋统计兜底」；端点形状（201／DTO 闸／
    三段降级／回体三键）。LLM 出网失败的 503 支不建——本实现无出网，没有
    对应状态。
    """
    raw = await _read_body_within_limit(request)
    if raw is None:
        from server.app import _payload_too_large

        return _payload_too_large()
    try:
        payload = json.loads(raw) if raw else {}
    except (ValueError, RecursionError):
        return JSONResponse(status_code=400, content={"code": INVALID_JSON_CODE})
    if not isinstance(payload, Mapping):
        payload = {}
    message = _summarize_body_gate(payload)
    if message is not None:
        return _bad_request(INVALID_REQUEST_CODE, message)
    try:
        return _service(request).summarize(dict(payload))
    except Exception as error:  # noqa: BLE001
        logger.error("text versions summarize failed", exc_info=True)
        return _error_response(error)


@router.get("/api/files/versions/{version_id}/content")
async def version_content(version_id: str, request: Request) -> Any:
    """`GET /api/files/versions/:id/content`。"""
    payload = _parse_query(request)
    message = _content_query_gate(payload)
    if message is not None:
        return _bad_request(INVALID_REQUEST_CODE, message)
    try:
        offset = payload.get("offset")
        limit = payload.get("limit")
        return _service(request).read_content(
            version_id,
            int(_js_number_for_dto(offset)) if offset is not None else 0,
            int(_js_number_for_dto(limit)) if limit is not None else None,
        )
    except Exception as error:  # noqa: BLE001
        logger.error("text versions content failed", exc_info=True)
        return _error_response(error)


@router.post("/api/files/versions/{version_id}/restore", status_code=status.HTTP_201_CREATED)
async def restore_version(version_id: str, request: Request) -> Any:
    """`POST /api/files/versions/:id/restore` → 201。

    `canvas.notifyTextAssetReplaced` 推送没有对应物，不建（见模块 docstring「未建」）。
    """
    raw = await _read_body_within_limit(request)
    if raw is None:
        from server.app import _payload_too_large

        return _payload_too_large()
    try:
        payload = json.loads(raw) if raw else {}
    except (ValueError, RecursionError):
        return JSONResponse(status_code=400, content={"code": INVALID_JSON_CODE})
    if not isinstance(payload, Mapping):
        payload = {}
    message = _restore_body_gate(payload)
    if message is not None:
        return _bad_request(INVALID_REQUEST_CODE, message)
    try:
        opts: dict[str, Any] = {}
        if payload.get("autoSnapshotNote"):
            opts["autoSnapshotNote"] = payload["autoSnapshotNote"]
        if payload.get("nodeId"):
            opts["nodeId"] = payload["nodeId"]
        return _service(request).restore(version_id, opts)
    except Exception as error:  # noqa: BLE001
        logger.error("text versions restore failed", exc_info=True)
        return _error_response(error)


@router.post(
    "/api/files/versions/{version_id}/materialize", status_code=status.HTTP_201_CREATED
)
async def materialize_version(version_id: str, request: Request) -> Any:
    """`POST /api/files/versions/:id/materialize` → 201。

    无 `@Body()` —— body 不被绑定，原样忽略（不读、不验）。
    """
    try:
        return _service(request).materialize(version_id)
    except Exception as error:  # noqa: BLE001
        logger.error("text versions materialize failed", exc_info=True)
        return _error_response(error)


@router.patch("/api/files/versions/{version_id}")
async def update_version(version_id: str, request: Request) -> Any:
    """`PATCH /api/files/versions/:id`。

    控制器把**整个 DTO 对象**原样传给 `versions.update(id, body)`——所以 patch
    面就是 DTO 白名单后的全部键。
    """
    raw = await _read_body_within_limit(request)
    if raw is None:
        from server.app import _payload_too_large

        return _payload_too_large()
    try:
        payload = json.loads(raw) if raw else {}
    except (ValueError, RecursionError):
        return JSONResponse(status_code=400, content={"code": INVALID_JSON_CODE})
    if not isinstance(payload, Mapping):
        payload = {}
    message = _update_body_gate(payload)
    if message is not None:
        return _bad_request(INVALID_REQUEST_CODE, message)
    try:
        return _service(request).update(version_id, dict(payload))
    except Exception as error:  # noqa: BLE001
        logger.error("text versions update failed", exc_info=True)
        return _error_response(error)


@router.delete("/api/files/versions/{version_id}")
async def remove_version(version_id: str, request: Request) -> Any:
    """`DELETE /api/files/versions/:id` → 200 `{ok:true}`。

    **查不到也回 `{ok:true}`**——`remove` 静默跳过。
    """
    try:
        _service(request).remove(version_id)
        return {"ok": True}
    except Exception as error:  # noqa: BLE001
        logger.error("text versions remove failed", exc_info=True)
        return _error_response(error)


__all__ = [
    "INVALID_JSON_CODE",
    "INVALID_REQUEST_CODE",
    "INTERNAL_ERROR_CODE",
    "TEXT_VERSION_BUDGET_EXCEEDED_CODE",
    "TEXT_VERSION_DOCUMENT_NOT_FOUND_CODE",
    "TEXT_VERSION_ENROLL_FAILED_CODE",
    "TEXT_VERSION_FILE_NOT_FOUND_CODE",
    "TEXT_VERSION_MATERIALIZE_COLLISION_CODE",
    "TEXT_VERSION_MAX_BODY_BYTES",
    "TEXT_VERSION_NOT_FOUND_CODE",
    "TEXT_VERSION_OBJECT_MISSING_CODE",
    "TEXT_VERSION_OBJECT_UNAVAILABLE_CODE",
    "TEXT_VERSION_PATH_TRAVERSAL_CODE",
    "TEXT_VERSION_SNAPSHOT_UNSTABLE_CODE",
    "router",
]
