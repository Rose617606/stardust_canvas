r"""运行时管家出口 —— `/api/runtime/comfyui/...`（最小纵切）。

| 路由 | 成功码 | 干什么 |
|---|---|---|
| `GET  /api/runtime/comfyui/status` | 200 | 只读快照；**永不因未安装 4xx**；`Cache-Control: no-store` |
| `POST /api/runtime/comfyui/install` | 202 新 / 200 已装 | 后台安装运行环境 |
| `POST /api/runtime/comfyui/start` | 202 新 / 200 已跑 | 后台启动并等就绪 |
| `POST /api/runtime/comfyui/stop` | 202 新 / 200 已停 | 后台停止（`owned=false` 回 already-stopped） |

## 动作返回（测试线定）

manager 的 `install()/start()/stop()` 返回**字符串**：`op-…` 是 operationId；
`already-installed` / `already-running` / `already-stopped` / `not-installed`
是幂等/前置哨兵。本路由据此分 202/200/409；调用方仍以 `GET status` 为准。

## 动作闸

三条 POST 必须同时满足才放行：

1. `X-Stardust-Runtime-Action: 1`（自定义头 ⇒ 跨源请求要先过 CORS 预检）；
2. `Content-Type: application/json`（简单表单/文本打不进来）；
3. body 是 JSON **对象**（`{}` 即可；本切片不读任何字段）。

任一不满足 → 403 `{code: "FORBIDDEN", ...}`。这条闸挡的是「任意网页
drive-by 触发 3 GB 下载/起进程」，不是身份认证。

## 错误体

`RuntimeManagerError` → `{code, message, retryable, phase, at}`（动作闸约定）；
HTTP 码只给框架/监控看，前端**按 `code` 分支**，不按状态码猜。

## 懒建 manager

`get_runtime_manager(request)` 首次调用时建 `ComfyUiRuntimeManager` 并挂到
`app.state.comfyui_runtime_manager`；测试可预先塞同形假件，本模块原样复用。

## 接线

`app.py` 的 import / `include_router` / lifespan shutdown / `import asyncio`
四处由定案方或授权写者落；本文件不自挂。
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from http import HTTPStatus
from typing import Any, Final, Protocol

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from comfyui_backend.manager import (
    ACTION_NOT_INSTALLED,
    ComfyUiRuntimeManager,
    RuntimeManagerError,
    is_operation_id,
)

logger = logging.getLogger(__name__)

RUNTIME_STATUS_PATH: Final = "/api/runtime/comfyui/status"
RUNTIME_INSTALL_PATH: Final = "/api/runtime/comfyui/install"
RUNTIME_START_PATH: Final = "/api/runtime/comfyui/start"
RUNTIME_STOP_PATH: Final = "/api/runtime/comfyui/stop"

RUNTIME_ACTION_HEADER: Final = "X-Stardust-Runtime-Action"
RUNTIME_ACTION_VALUE: Final = "1"
FORBIDDEN_CODE: Final = "FORBIDDEN"
INTERNAL_ERROR_CODE: Final = "RUNTIME_INTERNAL_ERROR"
NOT_INSTALLED_CODE: Final = "not-installed"
NO_STORE_HEADER: Final = "no-store"
CACHE_CONTROL_HEADER: Final = "Cache-Control"

JSON_MEDIA_TYPE: Final = "application/json"
JSON_MEDIA_SUFFIX: Final = "+json"
# 动作体只认 `{}` 这一档；上限压住「大 body 打满内存」的本地误伤。
RUNTIME_ACTION_MAX_BODY_BYTES: Final = 64 * 1024

MANAGER_STATE_ATTR: Final = "comfyui_runtime_manager"

router = APIRouter()
_manager_creation_lock = threading.Lock()


class RuntimeManagerLike(Protocol):
    """路由需要的五格面；测试可注入任意同形假件（不要求是真类）。"""

    def install(self) -> str: ...

    def start(self) -> str: ...

    def stop(self) -> str: ...

    def status(self) -> dict[str, Any]: ...

    def shutdown(self) -> None: ...


def get_runtime_manager(request: Request) -> RuntimeManagerLike:
    """懒建并缓存到 `app.state`；已有实例（测试注入）原样复用。"""
    app = request.app
    manager = getattr(app.state, MANAGER_STATE_ATTR, None)
    if manager is not None:
        return manager
    with _manager_creation_lock:
        manager = getattr(app.state, MANAGER_STATE_ATTR, None)
        if manager is None:
            manager = ComfyUiRuntimeManager()
            setattr(app.state, MANAGER_STATE_ATTR, manager)
    return manager


def _has_action_header(request: Request) -> bool:
    value = request.headers.get(RUNTIME_ACTION_HEADER, "")
    return value.strip() == RUNTIME_ACTION_VALUE


def _is_json_content_type(request: Request) -> bool:
    raw = request.headers.get("content-type", "")
    media_type = raw.split(";", 1)[0].strip().lower()
    return media_type == JSON_MEDIA_TYPE or media_type.endswith(JSON_MEDIA_SUFFIX)


def _body_within_limit(request: Request) -> bool:
    raw_length = request.headers.get("content-length")
    if raw_length is None:
        return True
    try:
        return int(raw_length) <= RUNTIME_ACTION_MAX_BODY_BYTES
    except ValueError:
        return False


async def _read_action_body(request: Request) -> dict[str, Any] | None:
    """满足三条件才返回 JSON 对象；否则 `None`（调用方统一回 403）。"""
    if not _has_action_header(request):
        return None
    if not _is_json_content_type(request):
        return None
    if not _body_within_limit(request):
        return None
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001 —— 非法 JSON 一律按「没有动作」处理
        return None
    return payload if isinstance(payload, dict) else None


def _forbidden(message: str) -> JSONResponse:
    return JSONResponse(
        status_code=HTTPStatus.FORBIDDEN,
        content={
            "code": FORBIDDEN_CODE,
            "message": message,
            "retryable": False,
        },
    )


def _internal_error() -> JSONResponse:
    return JSONResponse(
        status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
        content={
            "code": INTERNAL_ERROR_CODE,
            "message": "运行时管家内部错误；日志里有完整现场。",
            "retryable": True,
        },
    )


def _manager_error_response(error: RuntimeManagerError) -> JSONResponse:
    return JSONResponse(
        status_code=error.http_status,
        content=error.payload(at=time.time()),
    )


def _operation_id_of(snapshot: dict[str, Any]) -> str | None:
    operation = snapshot.get("operation")
    if not isinstance(operation, dict):
        return None
    value = operation.get("operationId")
    return value if isinstance(value, str) else None


async def _action_response(
    manager: RuntimeManagerLike,
    value: str,
    *,
    previous_operation_id: str | None,
) -> JSONResponse:
    """新 operationId → 202；重复 operationId / 幂等哨兵 → 200；未安装 → 409。"""
    if value == ACTION_NOT_INSTALLED:
        return JSONResponse(
            status_code=HTTPStatus.CONFLICT,
            content={
                "code": NOT_INSTALLED_CODE,
                "message": "运行环境还没安装；请先安装运行环境再启动。",
                "retryable": False,
            },
        )
    snapshot = await asyncio.to_thread(manager.status)
    # 同一 operationId 再点一次 = 幂等重复（动作闸：202 新 / 200 已受理）。
    accepted = is_operation_id(value) and value != previous_operation_id
    return JSONResponse(
        status_code=HTTPStatus.ACCEPTED if accepted else HTTPStatus.OK,
        content={
            "operationId": value if is_operation_id(value) else None,
            "state": snapshot.get("state"),
            "accepted": accepted,
            "operation": snapshot.get("operation"),
        },
    )


@router.get(RUNTIME_STATUS_PATH)
async def get_runtime_status(request: Request) -> JSONResponse:
    """→ 200 快照（`Cache-Control: no-store`）；未安装/失败都在这一个体里。"""
    manager = get_runtime_manager(request)
    snapshot = await asyncio.to_thread(manager.status)
    return JSONResponse(
        status_code=HTTPStatus.OK,
        content=snapshot,
        headers={CACHE_CONTROL_HEADER: NO_STORE_HEADER},
    )


@router.post(RUNTIME_INSTALL_PATH)
async def install_runtime(request: Request) -> JSONResponse:
    """→ 202 `{operationId,...}`（新）／200（已装/正在装）。"""
    if await _read_action_body(request) is None:
        return _forbidden(
            f"缺少动作头 {RUNTIME_ACTION_HEADER}: {RUNTIME_ACTION_VALUE}、"
            "JSON Content-Type 或 JSON 对象体"
        )
    manager = get_runtime_manager(request)
    try:
        before = await asyncio.to_thread(manager.status)
        value = await asyncio.to_thread(manager.install)
    except RuntimeManagerError as error:
        return _manager_error_response(error)
    except Exception:  # noqa: BLE001 —— 统一兜底，不裸抛
        logger.exception("runtime install dispatch failed")
        return _internal_error()
    return await _action_response(
        manager, value, previous_operation_id=_operation_id_of(before)
    )


@router.post(RUNTIME_START_PATH)
async def start_runtime(request: Request) -> JSONResponse:
    """→ 202（新）／200（已跑/正在起）／409（未安装）。"""
    if await _read_action_body(request) is None:
        return _forbidden(
            f"缺少动作头 {RUNTIME_ACTION_HEADER}: {RUNTIME_ACTION_VALUE}、"
            "JSON Content-Type 或 JSON 对象体"
        )
    manager = get_runtime_manager(request)
    try:
        before = await asyncio.to_thread(manager.status)
        value = await asyncio.to_thread(manager.start)
    except RuntimeManagerError as error:
        return _manager_error_response(error)
    except Exception:  # noqa: BLE001 —— 统一兜底，不裸抛
        logger.exception("runtime start dispatch failed")
        return _internal_error()
    return await _action_response(
        manager, value, previous_operation_id=_operation_id_of(before)
    )


@router.post(RUNTIME_STOP_PATH)
async def stop_runtime(request: Request) -> JSONResponse:
    """→ 202（新）／200（已停/非自有）。"""
    if await _read_action_body(request) is None:
        return _forbidden(
            f"缺少动作头 {RUNTIME_ACTION_HEADER}: {RUNTIME_ACTION_VALUE}、"
            "JSON Content-Type 或 JSON 对象体"
        )
    manager = get_runtime_manager(request)
    try:
        before = await asyncio.to_thread(manager.status)
        value = await asyncio.to_thread(manager.stop)
    except RuntimeManagerError as error:
        return _manager_error_response(error)
    except Exception:  # noqa: BLE001 —— 统一兜底，不裸抛
        logger.exception("runtime stop dispatch failed")
        return _internal_error()
    return await _action_response(
        manager, value, previous_operation_id=_operation_id_of(before)
    )


__all__ = [
    "CACHE_CONTROL_HEADER",
    "FORBIDDEN_CODE",
    "INTERNAL_ERROR_CODE",
    "MANAGER_STATE_ATTR",
    "NOT_INSTALLED_CODE",
    "NO_STORE_HEADER",
    "RUNTIME_ACTION_HEADER",
    "RUNTIME_ACTION_MAX_BODY_BYTES",
    "RUNTIME_ACTION_VALUE",
    "RUNTIME_INSTALL_PATH",
    "RUNTIME_START_PATH",
    "RUNTIME_STATUS_PATH",
    "RUNTIME_STOP_PATH",
    "RuntimeManagerLike",
    "get_runtime_manager",
    "get_runtime_status",
    "install_runtime",
    "router",
    "start_runtime",
    "stop_runtime",
]
