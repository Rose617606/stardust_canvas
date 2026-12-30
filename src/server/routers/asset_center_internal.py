r"""`POST /api/asset-center/internal/reset` 的路由。

| 本条 | 落点 |
|---|---|
| 路由 `internal/reset` ＋ 前缀 `api/asset-center`，显式 **201** | 本文件 `reset_route` |
| 换根支 | `canvas/asset_center/bundle.py` 的 `AssetCenterBundleOps.set_active_root`（既有公开面，复用） |
| 清根支 | `canvas/asset_center/wipe.py` 的 `wipe_all` |
| 信封三键 `{code, message, httpStatus}` | `canvas/asset_center/error_envelope.py` 的 `build_asset_center_error_body`（复用） |

## 两条分叉语义

- `wipe === "disk"`（**只有这个小写串**）⇒ 清根；`dir` 被**完全忽略**。
- **其余一切**（含缺省、空串、`"DISK"`）⇒ `set_active_root(dir)`：
  给值＝改写 env（`trim_text` 后非空），空/缺省＝删 env 回落默认——
  换库根是主职，清缓存只是破坏支的副作用。

## 内部口的定位

`internal/` 是**命名约定不是鉴权门**：无 body、无 header 门、无角色校验——
路径里带 `internal/` 只是劝阻误调，不挡任何人。

## 接线（本文件不碰 `server/app.py`）

```python
from server.routers.asset_center_internal import router as asset_center_internal_router
app.include_router(asset_center_internal_router)
```
"""

from __future__ import annotations

import logging
from typing import Any, Final

from fastapi import APIRouter, Query, Request, status
from fastapi.responses import JSONResponse, Response

from canvas.asset_center.bundle import AssetCenterBundleOps
from canvas.asset_center.error_envelope import (
    AssetCenterHttpError,
    build_asset_center_error_body,
)
from canvas.asset_center.wipe import wipe_all
from canvas.group_execution import ServiceUnavailableError

logger = logging.getLogger(__name__)

router = APIRouter()

# 路径（本仓路由路径自带全段，前缀 `api/asset-center` 也写在里面）。
ASSET_CENTER_RESET_ROUTE: Final[str] = "/api/asset-center/internal/reset"

# `wipe === "disk"` 的那个字面量。
WIPE_DISK_VALUE: Final[str] = "disk"


# ── 服务装配（本地实现，与 `asset_center.py` 共用同一 `app.state` 挂点）────


def _bundle_service_for_app(app: Any) -> AssetCenterBundleOps:
    """`AssetCenterBundleOps` 的装配（懒建，挂 `app.state`）。

    Why 本地实现而不 import `asset_center` 那份路由的私有名 `_bundle_service`：
    与下面 `_error_response` 同一条理由——**不复用别家路由的私有名**（复用在
    编译期把两个模块焊死：那份改名，本文件跟着断）。
    「同一库只能有一个 bundle」这条不变量因此落在**挂点字符串**
    （`app.state.asset_center_bundle_service`）上，由用例
    `test_装配口_与asset_center同一实例` 钉住两处装配取到同一份实例。
    """
    service = getattr(app.state, "asset_center_bundle_service", None)
    if service is None:
        service = AssetCenterBundleOps()
        app.state.asset_center_bundle_service = service
    return service


def _bundle_service(request: Request) -> AssetCenterBundleOps:
    """路由层那一格：`request.app` 就是上面那个 app。"""
    return _bundle_service_for_app(request.app)


def _error_response(error: BaseException) -> JSONResponse:
    """异常 → 响应的过滤器：非 Http 异常记 warn 带栈；一律走三键信封。

    Why 本地 6 行而不 import `asset_center._error_response`：那是那份路由的私有名，
    复用会把两个模块焊死；判据同源（同一个 `build_asset_center_error_body`）。
    """
    if not isinstance(error, (AssetCenterHttpError, ServiceUnavailableError)):
        logger.warning("unhandled error in asset-center: %s", error, exc_info=True)
    body = build_asset_center_error_body(error)
    return JSONResponse(status_code=body["httpStatus"], content=body)


@router.post(ASSET_CENTER_RESET_ROUTE, status_code=status.HTTP_201_CREATED)
async def reset_route(
    request: Request,
    wipe: str | None = Query(default=None),
    target_dir: str | None = Query(default=None, alias="dir"),
) -> Response:
    r"""`POST /api/asset-center/internal/reset`。

    两支同体 `{ok: true}`：不回新根、不回清了什么、不回条数。
    """
    bundle_service = _bundle_service(request)
    try:
        if wipe == WIPE_DISK_VALUE:
            # 清根支：`dir` 被忽略。
            await wipe_all(bundle_service)
        else:
            # 换根支（主职）：其余一切 wipe 值都到这支。
            bundle_service.set_active_root(target_dir)
    except (AssetCenterHttpError, ServiceUnavailableError) as error:
        return _error_response(error)
    except Exception as error:  # noqa: BLE001 —— rm 失败等 ⇒ 500 信封
        return _error_response(error)
    return {"ok": True}


__all__: list[str] = [
    "ASSET_CENTER_RESET_ROUTE",
    "router",
]
