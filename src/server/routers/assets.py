r"""资产面两条路由。

| 路由 | 状态码 | 本仓实现 |
|---|---|---|
| `GET /api/assets`（`?include=metadata`、`?path=`） | 200 | `get_all_assets`；查询参数 `include` / `path` |
| `POST /api/files/text-asset` | **201** | `create_text_asset_route`；POST 的默认成功码 |

## GET 的契约

- 信封 `{assets: [...]}`；带 `?path=` 时是**单元素数组**，查不到是**空数组**
  ——不是 404，"没入过库"与"路径写错"按空表回。
- `path` 取 `trim_text` 后的值；空串 / 全空白 → 回全表。
- `include` 走 `parse_include_list`——含 `metadata` 才带整包；`withoutRawMetadata` 剥键。
- 数组序 = `ORDER BY path`。
- 重复的查询参数按**数组**处理：直接抛 TypeError → **500**，不静默取第一个。
- 行投影 = `asset_info.to_asset_info_from_row`（30 键）；坏 `time` 行 → 抛 → 500
  （坏日期没有合法的 ISO 串可出）。

## POST 的契约

- DTO `CreateTextAssetDto`：唯一键 `content`，有 `@IsString()`，**没有** `@IsNotEmpty`
  ——空串合法，落时间戳兜底名。全局管道 `{whitelist, transform, forbidNonWhitelisted}`：
  - 未知键 → 400，DTO 校验器 文案 `property <name> should not exist`；
  - `content` 缺失 / 非字符串 → 400 `content must be a string`；
  - 先 whitelist 后按字段，本边界单条消息 → **第一条**违规。
  - ⚠️ 本路由的 DTO 闸**没有**记录进 `dto_whitelist.WHITELIST_CHILDREN`——该文件不在本模块允许清单，
    闸在 `_create_text_asset_dto_message` 本地实现（键序用 `canvas.plugin_data` 的公开
    `bucket_keys`）；行为与 `check_dto_gate` 一致，收口时可迁入。
  - ⚠️ 非对象 body（字符串 / 空数组）一律按 `content must be a string` 回；
    **非空数组**会先报 `property 0 should not exist`（whitelist 把下标当键）——
    边角格未实现。
- body 上限 **100KB**：这条路由不在任何放宽名单里，按 `TEXT_ASSET_MAX_BODY_BYTES`
  执行，超限 → 413 `{code: PAYLOAD_TOO_LARGE}`。
- 成功体 `{ok: true, assetId, path}`，201。渲染端消费 `assetId` / `path`。
- 撞名 100 次 → 400 `Too many existing files for <stem>.md`；
  入册被拒 → 500 `Text asset enroll failed (<reason>); file written to <path> but
  unusable until reconcile`；越界（不可达）→ 400 `Path traversal detected`。

## 错误体：本边界约定

这几格失败统一按本仓库约定出网："错误体必带码、message 单条字符串"；
形状走 `{code, message}`，文案保持固定字面量。

## 未建（本模块范围外）

- `GET /api/assets/changes`（eventBus 回放这一层已裁掉）；
- `GET /api/assets/{*folder}`（按文件夹前缀过滤，**响应体是裸数组**、无信封；
  无前端消费方）；
- `PATCH api/assets/:id/tags` 与 `PATCH api/assets/tags/mutations/batch`（tags 写两条，
  下一包与 CanvasTagPickerPanel 同批）。
"""

import json
import logging
from typing import Any, Mapping

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse

from canvas.asset_info import rows_ordered_by_path, to_asset_info_from_row, without_raw_metadata
from canvas.value_semantics import trim_text
from canvas.service import Canvas
from canvas.text_asset_file import (
    TextAssetEnrollFailedError,
    TextAssetNameCollisionsExhaustedError,
    TextAssetPathTraversalError,
    create_text_asset_file,
)
from canvas.vault import Vault
# 同一条判据：JS `Object.keys` 的键序（下标样键在前）——本路由的本地 DTO 闸用它
# 迭代白名单，与 `check_dto_gate` 的键序一致（见模块 docstring 的 ⚠️）。
from canvas.plugin_data import bucket_keys

logger = logging.getLogger(__name__)

router = APIRouter()

GET_ALL_ASSETS_PATH = "/api/assets"
CREATE_TEXT_ASSET_PATH = "/api/files/text-asset"

# JSON 请求体解析器的默认兜底 = 100KB——本路由不在任何放宽名单里，超出回 413。
# 100 * 1024 字节。
TEXT_ASSET_MAX_BODY_BYTES = 100 * 1024

# 错误体业务码。`INVALID_REQUEST` 与 `app.py` 同值（小路由那份 Why：模块级 import
# 会成环）；`INTERNAL_ERROR` / `INVALID_JSON` 同族（`app.map_error_to_http` 的兜底）。
INVALID_REQUEST_CODE = "INVALID_REQUEST"
INTERNAL_ERROR_CODE = "INTERNAL_ERROR"
INVALID_JSON_CODE = "INVALID_JSON"
TEXT_ASSET_TOO_MANY_FILES_CODE = "TEXT_ASSET_TOO_MANY_FILES"
TEXT_ASSET_ENROLL_FAILED_CODE = "TEXT_ASSET_ENROLL_FAILED"
# 与 media_files.INVALID_PATH_CODE 同值、不同文案（两处调用点的 message 本就不同：
# 路径解析拒绝回 "Path traversal detected"，静态文件拒绝回
# "Invalid path"）。本路由另写一份 INVALID_REQUEST_CODE，同款处置见小路由那份。
PATH_TRAVERSAL_CODE = "INVALID_PATH"

# `CreateTextAssetDto` 的白名单：`content` 挂着 `@IsString()`，
# 其余键在 `forbidNonWhitelisted` 下全是"未知字段"。
_CREATE_TEXT_ASSET_WHITELIST = frozenset({"content"})

# DTO 校验器 `@IsString()` 的默认消息（`$property must be a string`）——
# **没有** `@IsNotEmpty`，所以空串合法（只有一条装饰器）。
CONTENT_MUST_BE_STRING_MESSAGE = "content must be a string"


def _service(request: Request) -> Canvas:
    """这个 app 上那**唯一**一个画布服务（media_files 的同名助手同一理由）。"""
    return request.app.state.canvas_service


def _bad_request(code: str, message: str) -> JSONResponse:
    """400 的体：`{code, message}`（本边界约定，见模块 docstring）。"""
    return JSONResponse(status_code=400, content={"code": code, "message": message})


def _server_error(code: str, message: str) -> JSONResponse:
    """500 的体：`{code, message}`；调用方负责先记 error 日志。"""
    return JSONResponse(status_code=500, content={"code": code, "message": message})


def _create_text_asset_dto_message(payload: Any) -> str | None:
    """`CreateTextAssetDto` + 全局管道的校验；违规回那句消息，合规回 `None`。

    次序照 DTO 校验器：先 whitelist（`forbidNonWhitelisted`
    对每个未知键各产一条 `property <name> should not exist`），后按字段
    （`@IsString` 产 `content must be a string`）。本边界单条消息 → 第一条。
    """
    if not isinstance(payload, Mapping):
        # 非对象 body 载不了 `content`（非空数组的"下标键"边角未实现，见模块 docstring）。
        return CONTENT_MUST_BE_STRING_MESSAGE
    for key in bucket_keys(payload):
        if key not in _CREATE_TEXT_ASSET_WHITELIST:
            return f"property {key} should not exist"
    content = payload.get("content")
    if not isinstance(content, str):
        return CONTENT_MUST_BE_STRING_MESSAGE
    return None


async def _read_body_within_text_asset_limit(request: Request) -> bytes | None:
    """读完整 body；超过 100KB 上限回 `None`（调用方回 413）。

    Why 逐块累计而不是只看 `content-length`：头**可以没有**（分块传输）——只看头的
    实现对分块请求不设防（`app._read_body_within_limit` 同一句 Why，那里是 16MB 口径）。
    """
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > TEXT_ASSET_MAX_BODY_BYTES:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


@router.get(GET_ALL_ASSETS_PATH)
async def get_all_assets(request: Request) -> Any:
    """`GET /api/assets` → `{assets: [...]}`（`get_all_assets`）。

    这条路由**没有错误分支**——一切意外（坏行、库读不出）都塌成 500；
    体走本边界约定。重复的查询参数同一处置（500，见模块 docstring）。
    """
    try:
        include_values = request.query_params.getlist("include")
        path_values = request.query_params.getlist("path")
        if len(include_values) > 1 or len(path_values) > 1:
            # 重复的查询参数按数组处理，后续 split / trim 当场 TypeError → 500——
            # 按同一处置抛，不静默取第一个。
            raise TypeError("duplicate query parameter is not accepted")
        include = include_values[0] if include_values else None
        asset_path = path_values[0] if path_values else None

        from server.app import parse_include_list

        include_metadata = "metadata" in parse_include_list(include)
        # JS trim：空串 / 全空白 → 回全表。
        scoped_path = trim_text(asset_path) if asset_path is not None else ""
        vault: Vault = _service(request).vault

        if scoped_path:
            row = vault.get_by_path(scoped_path)
            assets = [to_asset_info_from_row(row)] if row is not None else []
        else:
            assets = [to_asset_info_from_row(row) for row in rows_ordered_by_path(vault.list())]
        if not include_metadata:
            assets = [without_raw_metadata(asset) for asset in assets]
        return {"assets": assets}
    except Exception as error:  # noqa: BLE001 — 这一格就是裸 500
        logger.error("assets route failed", exc_info=True)
        return _server_error(INTERNAL_ERROR_CODE, str(error))


@router.post(CREATE_TEXT_ASSET_PATH, status_code=status.HTTP_201_CREATED)
async def create_text_asset_route(request: Request) -> Any:
    """`POST /api/files/text-asset` → 201 `{ok:true, assetId, path}`。

    解析层（`json.loads`）在 DTO 闸**之前**——先解析、后进管道。
    """
    raw = await _read_body_within_text_asset_limit(request)
    if raw is None:
        from server.app import _payload_too_large

        return _payload_too_large()
    try:
        payload = json.loads(raw) if raw else {}
    except (ValueError, RecursionError):
        return JSONResponse(status_code=400, content={"code": INVALID_JSON_CODE})
    message = _create_text_asset_dto_message(payload)
    if message is not None:
        return _bad_request(INVALID_REQUEST_CODE, message)

    content = payload["content"]
    try:
        result = create_text_asset_file(_service(request).vault, content)
    except TextAssetNameCollisionsExhaustedError as error:
        return _bad_request(TEXT_ASSET_TOO_MANY_FILES_CODE, str(error))
    except TextAssetPathTraversalError as error:
        logger.warning("text asset path traversal rejected: %r", error)
        return _bad_request(PATH_TRAVERSAL_CODE, str(error))
    except TextAssetEnrollFailedError as error:
        logger.error("text asset enroll failed", exc_info=True)
        return _server_error(TEXT_ASSET_ENROLL_FAILED_CODE, str(error))
    except Exception as error:  # noqa: BLE001 — 这一格是裸 500
        logger.error("text asset route failed", exc_info=True)
        return _server_error(INTERNAL_ERROR_CODE, str(error))
    return result


__all__ = [
    "CONTENT_MUST_BE_STRING_MESSAGE",
    "CREATE_TEXT_ASSET_PATH",
    "GET_ALL_ASSETS_PATH",
    "INVALID_JSON_CODE",
    "INVALID_REQUEST_CODE",
    "INTERNAL_ERROR_CODE",
    "PATH_TRAVERSAL_CODE",
    "TEXT_ASSET_ENROLL_FAILED_CODE",
    "TEXT_ASSET_MAX_BODY_BYTES",
    "TEXT_ASSET_TOO_MANY_FILES_CODE",
    "create_text_asset_route",
    "get_all_assets",
    "router",
]
