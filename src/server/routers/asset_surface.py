r"""资产面剩余两条路由：按文件夹列资产与更新资产元数据。

| 路由 | 状态码 | 说明 |
|---|---|---|
| `GET /api/assets/{*folder}` | 200 | `GET_ASSETS_BY_FOLDER_PATH`；路径参数里的逗号换斜杠后走服务层；**响应是裸数组**（无信封） |
| `PATCH /api/assets/:id/metadata` | 200 | `UPDATE_ASSET_METADATA_PATH`；空 id 的手写 400 保留；DTO 白名单唯一键 `patch`、值须为对象 |

## GET 的契约

- `folder` 里逗号全换斜杠，服务层不再动——`/api/assets/media,sub` 与
  `/api/assets/media/sub` 等价。
- 行序 = `ORDER BY path`；前缀 = `folder + "/"`；响应项不带 `metadata` 键。
- **裸数组**：直接返回列表，不是 `GET /api/assets` 的 `{assets}` 信封——两条路由
  两个形状。
- ⚠️ 尾斜杠边角：`GET /api/assets/` 在本层匹配到 `folder=""` → 前缀 "/" → 恒空
  数组。非 strict 路由匹配下尾斜杠归精确 `api/assets` 路由，这一格到不了控制器
  ——属"路由层可达、控制器收不到"的边角；保持服务层语义，不发明新行为。

## PATCH 的契约

- DTO 白名单唯一键 `patch`、值须为对象：缺失/字符串/数字/null/数组 → 400
  `patch must be an object`；未知键 → 400 `property <name> should not exist`；
  非空数组 body → `property 0 should not exist`（whitelist 把下标当键）。
  **各格逐例有测试钉住**。
- 三键（`__proto__` / `prototype` / `constructor`）在 whitelist 前**递归剥掉**
  ——带 `constructor` 键的 body 合法。
- null / 字符串 / 数字 / 布尔 body：strict 解析先拒——解析层回
  `{code: INVALID_JSON}`（不带文案）。空 body 合法 `{}` → 掉进
  `patch must be an object`。
- 服务层：null 删键、其余顶层浅合并；404 消息 `Asset not found: <id>`；
  metadata 读坏**不 500**（读回 `{}`——与 tags 写两条的 500 是两条路，见
  `canvas/asset_surface.py` 模块 docstring）。
- body 上限 **100KB**：这条**不在**放宽名单里（放宽名单只有 files/content /
  tags/batch 两条 / logs / archive / 图片编辑族 / heic / canvas / browser /
  comfyui / generate / mcp），落全局 JSON parser 默认兜底。超限 → 413
  `{code: PAYLOAD_TOO_LARGE}`。

## 错误体：本边界约定

错误体一律 `{code, message}`。本路由的码：400 → `INVALID_REQUEST`；
资产 404 → `ASSET_NOT_FOUND`（复用 tags 路由那个值）；500 → `INTERNAL_ERROR`。
"""

import logging
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from canvas.asset_surface import (
    AssetMetadataNotFoundError,
    list_assets_by_folder,
    update_asset_metadata,
)
from canvas.service import Canvas
# 与 `server/routers/assets.py` / `server/routers/asset_tags.py` 共用边界件（路由之间
# 是安全的兄弟件：`asset_tags.py` 复用 `assets.py` 的 reader 与错误码）。body 读法 =
# 100KB（全局 JSON parser 默认兜底，不在放宽名单）；strict 解析层、proto 剥键与未知
# 键遍历复用 tags 路由的 `_decode_body` / `_strip_proto_keys` / `_first_unknown_key`。
from server.routers.asset_tags import (
    ASSET_ID_PATH_PARAM_REQUIRED_MESSAGE,
    ASSET_NOT_FOUND_CODE,
    _decode_body,
    _first_unknown_key,
    _strip_proto_keys,
)
from server.routers.assets import (
    INVALID_JSON_CODE,
    INVALID_REQUEST_CODE,
    INTERNAL_ERROR_CODE,
    _read_body_within_text_asset_limit as _read_body_within_asset_metadata_limit,
)

logger = logging.getLogger(__name__)

router = APIRouter()

GET_ASSETS_BY_FOLDER_PATH = "/api/assets/{folder:path}"
UPDATE_ASSET_METADATA_PATH = "/api/assets/{asset_id}/metadata"

# metadata PATCH 的 DTO 白名单。
_UPDATE_ASSET_METADATA_WHITELIST = frozenset({"patch"})

# DTO 校验器 `@IsObject()` 的默认消息（$property must be an object）。
PATCH_MUST_BE_OBJECT_MESSAGE = "patch must be an object"


def _service(request: Request) -> Canvas:
    """这个 app 上那**唯一**一个画布服务（assets.py 的同名助手同一理由）。"""
    return request.app.state.canvas_service


def _bad_request(message: str) -> JSONResponse:
    """400 的体：`{code, message}`（本边界约定，见模块 docstring）。"""
    return JSONResponse(status_code=400, content={"code": INVALID_REQUEST_CODE, "message": message})


def _not_found(message: str) -> JSONResponse:
    """404 的体：`{code, message}`。"""
    return JSONResponse(status_code=404, content={"code": ASSET_NOT_FOUND_CODE, "message": message})


def _server_error(message: str) -> JSONResponse:
    """500 的体：`{code, message}`；调用方负责先记 error 日志。"""
    return JSONResponse(status_code=500, content={"code": INTERNAL_ERROR_CODE, "message": message})


def _invalid_json() -> JSONResponse:
    """strict 解析拒绝时的 400（见模块 docstring；只回错误码，不带文案）。"""
    return JSONResponse(status_code=400, content={"code": INVALID_JSON_CODE})


def _update_asset_metadata_dto_message(payload: Any) -> str | None:
    """metadata PATCH 的 DTO 闸：违规回**第一句**，合规回 `None`。

    校验次序：whitelist 先于各字段校验。数组与非对象 body 的每一格都有测试钉住。
    """
    if isinstance(payload, list):
        # 非空数组：whitelist 把下标当键；空数组没有键，掉进各字段校验。
        if payload:
            return "property 0 should not exist"
        return PATCH_MUST_BE_OBJECT_MESSAGE
    if not isinstance(payload, dict):
        # 原始类型 / null：当作无键对象 → 与 {} 同一处理。
        return PATCH_MUST_BE_OBJECT_MESSAGE
    _strip_proto_keys(payload)
    unknown = _first_unknown_key(payload, _UPDATE_ASSET_METADATA_WHITELIST)
    if unknown is not None:
        return f"property {unknown} should not exist"
    patch = payload.get("patch")
    if not isinstance(patch, dict):
        return PATCH_MUST_BE_OBJECT_MESSAGE
    return None


@router.get(GET_ASSETS_BY_FOLDER_PATH)
async def get_assets_by_folder(request: Request, folder: str) -> Any:
    """`GET /api/assets/{*folder}` → 裸数组。

    本路由**没有错误分支**：一切意外（坏行、库读不出）统一成 500；
    500 体走本边界约定。
    """
    normalized_folder = folder.replace(",", "/")
    try:
        return list_assets_by_folder(_service(request).vault, normalized_folder)
    except Exception as error:  # noqa: BLE001 — 兜底转边界体
        logger.error("assets folder route failed", exc_info=True)
        return _server_error(str(error))


@router.patch(UPDATE_ASSET_METADATA_PATH)
async def update_asset_metadata_route(request: Request, asset_id: str) -> Any:
    """`PATCH /api/assets/:id/metadata` → 200 `{ok, metadata}`。"""
    if not asset_id:
        # 空 id 的手写 400；`{asset_id}` 匹配不到空段——死代码，保留防御。
        return _bad_request(ASSET_ID_PATH_PARAM_REQUIRED_MESSAGE)
    # 100KB：这条不在放宽名单里，落全局 JSON parser 默认兜底。
    raw = await _read_body_within_asset_metadata_limit(request)
    if raw is None:
        from server.app import _payload_too_large

        return _payload_too_large()
    payload = _decode_body(raw)
    if payload is None:
        return _invalid_json()
    message = _update_asset_metadata_dto_message(payload)
    if message is not None:
        return _bad_request(message)
    try:
        result = update_asset_metadata(_service(request).vault, asset_id, payload["patch"])
    except AssetMetadataNotFoundError as error:
        return _not_found(str(error))
    except Exception as error:  # noqa: BLE001 — 兜底转边界体
        logger.error("asset metadata route failed", exc_info=True)
        return _server_error(str(error))
    return result


__all__ = [
    "GET_ASSETS_BY_FOLDER_PATH",
    "PATCH_MUST_BE_OBJECT_MESSAGE",
    "UPDATE_ASSET_METADATA_PATH",
    "get_assets_by_folder",
    "router",
    "update_asset_metadata_route",
]
