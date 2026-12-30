r"""存储 · 对账触发 —— 一条路由：`POST /api/assets/reconcile`。

| 路由 | 状态码 | 处理器 | 行为 |
|---|---|---|---|
| `POST /api/assets/reconcile` | **201** | `trigger_reconcile_route` | 在线程池跑一轮对账，把结果对象原样作应答体 |

## 路径怎么来的

本路由的完整路径是 `POST /api/assets/reconcile`（`RECONCILE_PATH`）。

## ★ 状态码是 **201**、不是 200

成功返回 **201**（创建语义）；本路由没有失败体分支。

## 请求体：**没有 DTO 闸**

处理器**不收 body**、也不做任何体校验；空体、无体都放行。

## 它为什么存在

桌面恢复流会打它。**没有这次显式触发，用户会落进一个空工作区**——启动时的文件监听
不会自动入册盘上已有的文件。锁让这次调用**幂等**、对并发启动安全，所以调用方不需要
自己协调。

## 本路由接什么

- `run_reconcile_locked(vault, workspace_dir)`（`canvas/vault_reconcile.py`）跑一轮：
  读忽略集 → 五个相位 → 事件扇出 → 放锁。锁的四条语义
  （`skipped-locked` / 同持有者重入 / 陈旧接管 / 放锁只放自己那一行）都在那个模块里。
- `service.vault` 是**属性即建**（`canvas/service.py`），拿到手就是能用的库，不需要
  另建库。
- 传 `service.workspace_dir`（`Path`）；`run_reconcile_locked` 收 `str | os.PathLike[str]`。

## 本仓不建的

- **关库前的排空表**：本仓没有关库路径（没有 vault dispose），所以不需要把在飞的遍历
  排空；并发保护来自锁，不靠排空表。
- **事件总线**：本仓没有那条通道，所以 `emit_batch` 保持默认 `None`（什么都不发）。它与
  "幂等"无关，只影响画布刷新。
- **遥测**：本仓没有耗时上报，不改变对账行为与幂等性。

## 接线的两行（`app.py`，**由「接线包」统一做——本包不许碰**）

```python
from server.routers.assets_reconcile import router as assets_reconcile_router
app.include_router(assets_reconcile_router)
```

★ **次序无所谓**：`POST /api/assets/reconcile` 与既有任何一条都不撞——`/api/assets` 那一族
的通配路由是 `GET /api/assets/{folder:path}`（`asset_surface.py`），**只在 GET 面上**。
**没接线**时这一个 POST 回的是 **405**，不是 404；接线之后回 **201**。请求级的钉点是
`tests/server/test_assets_reconcile_route.py::test_接线后_POST_回的是201不是405`
（`app.py` 的 `include_router` 一撤，响应退回 405、那一条当场红）。机制级的钉点不随接线
翻面：`tests/server/test_app_router_wiring_storage_reconcile.py::test_未接线_这条路回的是405不是404_且说明是GET`。
所以"接线有没有断"在这条路上**不能**靠 404 分辨。

## 阻塞在哪跑

`await asyncio.to_thread(...)`：一轮对账是同步的、要真走盘（可能几十万次 dirent），
扔进线程池，事件循环别被它堵住。
"""

from __future__ import annotations

import asyncio
from typing import Any, Final

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from canvas.vault_reconcile import run_reconcile_locked

router = APIRouter()

# 本路由的完整路径。
RECONCILE_PATH: Final = "/api/assets/reconcile"

# 成功状态码：201（创建语义）。
RECONCILE_STATUS_CODE: Final = 201


def _service(request: Request) -> Any:
    """这个 app 上那**唯一**一个画布服务（走 `app.state`）。

    服务实例给出两样：工作区根（`workspace_dir`）与资产库（`vault`）。
    """
    return request.app.state.canvas_service


@router.post(RECONCILE_PATH, response_model=None)
async def trigger_reconcile_route(request: Request) -> Response:
    """`POST /api/assets/reconcile` → 跑一轮对账并回它的结果。

    处理器只做：取 service、在线程池跑一轮对账、原样回结果。

    **不做任何事前的键/体校验**：多一个键、空体、无体都放行。**也没有 catch**：
    异常由框架塑形成 500。

    应答体就是那一轮的结果对象**原样**（含蛇形的 `marked_missing` /
    `candidates_set` / `duration_ms`）——四格状态里三个是短信封
    （`skipped-locked` / `skipped-scale` / `aborted`）。
    """
    service = _service(request)
    result = await asyncio.to_thread(
        run_reconcile_locked, service.vault, service.workspace_dir
    )
    return JSONResponse(status_code=RECONCILE_STATUS_CODE, content=result)


__all__ = [
    "RECONCILE_PATH",
    "RECONCILE_STATUS_CODE",
    "router",
    "trigger_reconcile_route",
]
