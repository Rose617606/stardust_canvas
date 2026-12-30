r"""模型包出口 —— `/api/runtime/models/...`（0.2.0 第一纵切）。

| 路由 | 成功码 | 干什么 |
|---|---|---|
| `GET  /api/runtime/models/status` | 200 | 只读快照；缺件/清单坏都在这一个体里，`Cache-Control: no-store` |
| `POST /api/runtime/models/install` | 202 新 / 200 已受理或已装 | 后台按清单下载缺件 |
| `POST /api/runtime/models/cancel` | 202 新取消 / 200 无活跃或已取消 | 请求中断当前下载并清理 `.part` |
| `GET  /api/runtime/models/directories` | 200 | 模型目录快照：当前根＋旧三组兼容（**只读**；老配置首次快照有一次性对齐写，`no-store`） |
| `POST /api/runtime/models/directories` | 200 | 切换当前根（set-active）／旧 add/remove 兼容（动作闸同 install/cancel） |

## 动作返回

`manager.install()` 返回 `op-…`（operationId）或 `already-installed` 哨兵。
本路由据此分 202/200；不同 pack 集合撞上正在跑的 operation 时回 409
`operation-in-progress`。`manager.cancel()` 首次取消返回 `op-…`（202），
无活跃 operation / 已请求过取消返回哨兵（200）。调用方仍以 `GET status` 为准。

## 动作闸

与 `comfyui_runtime` 完全同形（复用它的 guard）：

1. `X-Stardust-Runtime-Action: 1`；
2. `Content-Type: application/json`；
3. body 是 JSON **对象**（`{}` = 全部包；`{"packs":["image"]}` = 选包）。

任一不满足 → 403 `{code,message,retryable,phase,at}`。这条闸挡的是任意网页
drive-by 触发约 86 GB 下载，不是身份认证。

## 错误体

`ModelPackError` → `{code, message, retryable, phase, at}`；HTTP 码只给框架/
监控看，前端按 `code` 分支。

## 懒建 manager

`get_model_pack_manager(request)` 首次调用时建 `ModelPackManager` 并挂到
`app.state.model_pack_manager`；测试可预先塞同形假件，本模块原样复用。

## 模型目录（P-307）

`GET/POST /api/runtime/models/directories` 与模型包共用本 router（少动 `app.py` 的
接线面）。语义：

- **GET 只读（一次性对齐例外）**（P-435 单根）：`active`＝当前模型根（友好名，
  不吐绝对路径）；老配置分叉时首次快照会做一次对齐写；旧 `saved/defaults/detected`
  仅为旧前端兼容保留，新前端不解析、不展示；
- **POST 才写**：`{action:"set-active", path}` 切换当前根（`useDefault:true` 恢复默认）；
  旧 `add|remove` 保留兼容。动作闸与 install/cancel 同一条，写完回**新快照**；
- 切换只改指向，**不动磁盘上的模型文件**。

服务同样懒建并挂到 `app.state.model_directories_service`（测试可注入假件）。
`resolve_runtime_paths()` 失败时回 500 `{code, message, retryable, at}`。

## 接线（本文件不自挂）

`app.py` 需由定案方补三处：

```python
from server.routers.comfyui_models import router as comfyui_models_router
app.include_router(comfyui_models_router)
# lifespan shutdown:
manager = getattr(app.state, MODEL_PACK_MANAGER_STATE_ATTR, None)
if manager is not None:
    manager.shutdown()
```
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading
import time
from collections.abc import Callable
from http import HTTPStatus
from pathlib import Path
from typing import Any, Final, Protocol

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from comfyui_backend.constants import (
    ACTIVE_DIRECTORY_CREATE_FAILED_CODE,
    PYTHON_EDGE_WHITESPACE,
)
from comfyui_backend.model_dirs import (
    ERROR_OPERATION_IN_PROGRESS,
    MODEL_DIRECTORY_SCHEMA_VERSION,
    MODEL_SOURCE_DEFAULT,
    MODEL_SOURCE_REGISTERED,
    ModelDirectoryError,
    add_registered_directory,
    count_model_files,
    default_model_roots,
    describe_model_root,
    detect_model_roots,
    read_model_directories,
    remove_registered_directory,
    set_active_directory,
)
from comfyui_backend.model_pack import (
    ModelPackError,
    ModelPackManager,
    is_operation_id,
)
from comfyui_backend.model_paths import (
    ACTIVE_SOURCE_DEFAULT,
    ACTIVE_SOURCE_INVALID_FALLBACK,
    ALIGNMENT_NOTICE_CODE,
    ActiveDirectory,
    align_legacy_active_directory,
    resolve_active_directory,
    take_alignment_notice,
)
from comfyui_backend.runtime_paths import RuntimePathError, resolve_runtime_paths
# 复用运行时路由的动作闸：两条 POST 必须用同一组 header/Content-Type/JSON 判据。
# 本切片不改共享 router，所以这里直接取它的 guard，不再抄一份。
from server.routers.comfyui_runtime import (
    FORBIDDEN_CODE,
    RUNTIME_ACTION_HEADER,
    RUNTIME_ACTION_VALUE,
    _read_action_body,
)

logger = logging.getLogger(__name__)

MODEL_STATUS_PATH: Final = "/api/runtime/models/status"
MODEL_INSTALL_PATH: Final = "/api/runtime/models/install"
MODEL_CANCEL_PATH: Final = "/api/runtime/models/cancel"
MODEL_DIRECTORIES_PATH: Final = "/api/runtime/models/directories"

MODEL_PACK_MANAGER_STATE_ATTR: Final = "model_pack_manager"
MODEL_DIRECTORIES_STATE_ATTR: Final = "model_directories_service"
INTERNAL_ERROR_CODE: Final = "MODEL_PACK_INTERNAL_ERROR"
MODEL_DIRECTORY_INTERNAL_ERROR_CODE: Final = "MODEL_DIRECTORY_INTERNAL_ERROR"
NO_STORE_HEADER: Final = "no-store"
CACHE_CONTROL_HEADER: Final = "Cache-Control"

MODEL_DIRECTORY_ACTION_ADD: Final = "add"
MODEL_DIRECTORY_ACTION_REMOVE: Final = "remove"
MODEL_DIRECTORY_ACTION_SET_ACTIVE: Final = "set-active"
MODEL_DIRECTORY_ACTIONS: Final = frozenset(
    {
        MODEL_DIRECTORY_ACTION_ADD,
        MODEL_DIRECTORY_ACTION_REMOVE,
        MODEL_DIRECTORY_ACTION_SET_ACTIVE,
    }
)
INVALID_ACTION_CODE: Final = "invalid-action"
INVALID_PATH_CODE: Final = "invalid-path"

router = APIRouter()
_manager_creation_lock = threading.Lock()
_directories_creation_lock = threading.Lock()


class ModelPackManagerLike(Protocol):
    """路由需要的四格面（install／cancel／status／shutdown）；测试可注入任意同形假件。"""

    def install(self, pack_ids: tuple[str, ...] | None = None) -> str: ...

    def cancel(self) -> str: ...

    def status(self) -> dict[str, Any]: ...

    def shutdown(self) -> None: ...


def get_model_pack_manager(request: Request) -> ModelPackManagerLike:
    """懒建并缓存到 `app.state`；已有实例（测试注入）原样复用。"""
    app = request.app
    manager = getattr(app.state, MODEL_PACK_MANAGER_STATE_ATTR, None)
    if manager is not None:
        return manager
    with _manager_creation_lock:
        manager = getattr(app.state, MODEL_PACK_MANAGER_STATE_ATTR, None)
        if manager is None:
            manager = ModelPackManager()
            setattr(app.state, MODEL_PACK_MANAGER_STATE_ATTR, manager)
    return manager


class ModelDirectoriesLike(Protocol):
    """模型目录路由要的面；测试可注入任意同形假件。"""

    def snapshot(self) -> dict[str, Any]: ...

    def add(self, path: str) -> dict[str, Any]: ...

    def remove(self, path: str) -> dict[str, Any]: ...

    def set_active(self, path: str) -> dict[str, Any]: ...

    def set_active_default(self) -> dict[str, Any]: ...


class ModelDirectories:
    """模型目录快照与记录写动作（P-307）。

    **只读边界**：`snapshot()` 正常只读 `model-paths.json` 与磁盘探测结果；唯一例外是
    老配置分叉的**首次快照一次性对齐写**（P-435，写一次并置提示）。
    写动作含 `set_active()`（含 `useDefault`）与兼容保留的 `add()`／`remove()`（用户显式
    点击后经 POST 进来）。探测根可注入（`home`／`appdata`／`platform`／`drive_roots`），
    测试不扫真机任意盘符。
    """

    def __init__(
        self,
        control_root: str | Path,
        install_root: str | Path,
        *,
        home: str | Path | None = None,
        appdata: str | Path | None = None,
        platform: str | None = None,
        drive_roots: tuple[str | Path, ...] | None = None,
        operation_active: Callable[[], bool] | None = None,
    ) -> None:
        self._control_root = Path(control_root)
        self._install_root = Path(install_root)
        self._home = Path(home) if home is not None else Path.home()
        self._appdata = (
            Path(appdata) if appdata is not None else _appdata_path()
        )
        self._platform = platform if platform is not None else sys.platform
        self._drive_roots = (
            tuple(Path(root) for root in drive_roots)
            if drive_roots is not None
            else None
        )
        self._operation_active = operation_active

    def snapshot(self) -> dict[str, Any]:
        notice = self._align_legacy_once()
        active = resolve_active_directory(self._control_root, self._install_root)
        saved_paths = read_model_directories(self._control_root, self._install_root)
        defaults = default_model_roots(self._control_root, self._install_root)
        detected = detect_model_roots(
            home=self._home,
            appdata=self._appdata,
            platform=self._platform,
            drive_roots=self._drive_roots,
            exclude=(*saved_paths, *defaults, str(active.path)),
        )
        return {
            "schemaVersion": MODEL_DIRECTORY_SCHEMA_VERSION,
            "active": _active_payload(active, notice),
            # 兼容旧前端：新前端不解析、不展示这两组。
            "saved": [
                describe_model_root(path, MODEL_SOURCE_REGISTERED)
                for path in saved_paths
            ],
            "defaults": [
                describe_model_root(path, MODEL_SOURCE_DEFAULT) for path in defaults
            ],
            "detected": detected,
        }

    def add(self, path: str) -> dict[str, Any]:
        add_registered_directory(self._control_root, self._install_root, path)
        return self.snapshot()

    def remove(self, path: str) -> dict[str, Any]:
        remove_registered_directory(self._control_root, self._install_root, path)
        return self.snapshot()

    def set_active(self, path: str) -> dict[str, Any]:
        self._raise_if_downloading()
        set_active_directory(
            self._control_root,
            self._install_root,
            path,
            platform=self._platform,
            operation_active=self._operation_active,
        )
        return self.snapshot()

    def set_active_default(self) -> dict[str, Any]:
        self._raise_if_downloading()
        default_root = default_model_roots(
            self._control_root, self._install_root
        )[1]
        # 产品托管根归产品自己创建：恢复默认在全新安装上也必须可用。
        try:
            Path(default_root).parent.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            logger.error("创建产品默认模型根失败：%s", error, exc_info=True)
            raise ModelDirectoryError(
                ACTIVE_DIRECTORY_CREATE_FAILED_CODE,
                "无法创建产品默认模型目录，请检查磁盘权限。",
            ) from error
        set_active_directory(
            self._control_root,
            self._install_root,
            default_root,
            platform=self._platform,
            operation_active=self._operation_active,
        )
        return self.snapshot()

    def _raise_if_downloading(self) -> None:
        if self._operation_active is not None and self._operation_active():
            raise ModelDirectoryError(
                ERROR_OPERATION_IN_PROGRESS,
                "模型下载正在进行，结束后再改模型目录。",
                http_status=HTTPStatus.CONFLICT,
                retryable=True,
            )

    def _align_legacy_once(self) -> str | None:
        """老配置分叉：对齐一次并提示一次；失败只记日志，快照按磁盘真值出。"""
        alignment = None
        try:
            alignment = align_legacy_active_directory(
                self._control_root, self._install_root
            )
        except Exception:  # noqa: BLE001 —— 对齐失败不能拖垮只读快照
            logger.error("老配置模型根对齐失败", exc_info=True)
        try:
            notice = take_alignment_notice(self._control_root)
        except Exception:  # noqa: BLE001
            logger.error("读取模型根对齐提示失败", exc_info=True)
            notice = None
        if alignment is not None and notice is None:
            return ALIGNMENT_NOTICE_CODE
        return notice


def _active_payload(active: ActiveDirectory, notice: str | None) -> dict[str, Any]:
    """当前根的只读展示形状：**只给友好名，不吐绝对路径**。"""
    exists = active.exists
    file_count = 0
    category_count = 0
    if exists:
        try:
            file_count, categories = count_model_files(active.path)
            category_count = len(categories)
        except OSError as error:
            logger.warning("清点当前模型根失败：%s", error)
    return {
        "displayName": _active_display_name(active),
        "source": active.source,
        "exists": exists,
        "fileCount": file_count,
        "categoryCount": category_count,
        "notice": notice,
    }


def _active_display_name(active: ActiveDirectory) -> str:
    if active.source in (ACTIVE_SOURCE_DEFAULT, ACTIVE_SOURCE_INVALID_FALLBACK):
        return "产品默认"
    name = active.path.name.strip(PYTHON_EDGE_WHITESPACE)
    drive = os.path.splitdrive(str(active.path))[0]
    label = drive.rstrip(":") if len(drive) == 2 and drive.endswith(":") else ""
    if name == "":
        return f"{label} 盘" if label else "所选目录"
    return f"{name}（{label} 盘）" if label else name


def _appdata_path() -> Path | None:
    raw = os.environ.get("APPDATA", "").strip()
    return Path(raw) if raw != "" else None


def get_model_directories_service(request: Request) -> ModelDirectoriesLike:
    """懒建并缓存到 `app.state`；已有实例（测试注入）原样复用。"""
    app = request.app
    service = getattr(app.state, MODEL_DIRECTORIES_STATE_ATTR, None)
    if service is not None:
        return service
    with _directories_creation_lock:
        service = getattr(app.state, MODEL_DIRECTORIES_STATE_ATTR, None)
        if service is None:
            pack_manager = get_model_pack_manager(request)
            paths = resolve_runtime_paths()

            def _operation_active() -> bool:
                try:
                    return pack_manager.status().get("state") == "downloading"
                except Exception:  # noqa: BLE001 —— 状态口异常不阻塞目录操作
                    logger.error("读取模型包状态失败（切换目录闸）", exc_info=True)
                    return False

            service = ModelDirectories(
                paths.control_root,
                paths.install_root,
                operation_active=_operation_active,
            )
            setattr(app.state, MODEL_DIRECTORIES_STATE_ATTR, service)
    return service


def _forbidden(message: str) -> JSONResponse:
    return JSONResponse(
        status_code=HTTPStatus.FORBIDDEN,
        content={
            "code": FORBIDDEN_CODE,
            "message": message,
            "retryable": False,
            "phase": None,
            "at": time.time(),
        },
    )


def _internal_error() -> JSONResponse:
    return JSONResponse(
        status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
        content={
            "code": INTERNAL_ERROR_CODE,
            "message": "模型包管家内部错误；日志里有完整现场。",
            "retryable": True,
            "phase": None,
            "at": time.time(),
        },
    )


def _pack_error_response(error: ModelPackError) -> JSONResponse:
    return JSONResponse(
        status_code=error.http_status,
        content=error.payload(at=time.time()),
    )


def _model_directory_error(
    code: str,
    message: str,
    *,
    http_status: int = HTTPStatus.BAD_REQUEST,
    retryable: bool = False,
) -> JSONResponse:
    return JSONResponse(
        status_code=http_status,
        content={
            "code": code,
            "message": message,
            "retryable": retryable,
            "at": time.time(),
        },
    )


def _model_directories_internal_error() -> JSONResponse:
    return JSONResponse(
        status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
        content={
            "code": MODEL_DIRECTORY_INTERNAL_ERROR_CODE,
            "message": "模型目录操作内部错误；日志里有完整现场。",
            "retryable": True,
            "at": time.time(),
        },
    )


def _packs_from_body(body: dict[str, Any]) -> tuple[str, ...] | None:
    """`{}` → None（全部包）；`{"packs":["image"]}` → 选包；其余 400。"""
    if "packs" not in body:
        return None
    raw = body["packs"]
    if not isinstance(raw, list) or not raw:
        raise ModelPackError("invalid-packs", "packs 必须是非空字符串数组")
    packs: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str) or item.strip() == "":
            raise ModelPackError(
                "invalid-packs", "packs 里每一项都必须是非空字符串"
            )
        pack_id = item.strip()
        if pack_id in seen:
            continue
        seen.add(pack_id)
        packs.append(pack_id)
    return tuple(packs)


def _operation_id_of(snapshot: dict[str, Any]) -> str | None:
    operation = snapshot.get("operation")
    if not isinstance(operation, dict):
        return None
    value = operation.get("operationId")
    return value if isinstance(value, str) else None


async def _action_response(
    manager: ModelPackManagerLike,
    value: str,
    *,
    previous_operation_id: str | None,
) -> JSONResponse:
    """新 operationId → 202；重复 operationId / 幂等哨兵 → 200。"""
    snapshot = await asyncio.to_thread(manager.status)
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


@router.get(MODEL_STATUS_PATH)
async def get_models_status(request: Request) -> JSONResponse:
    """→ 200 快照（`Cache-Control: no-store`）；清单/缺件/失败都在体里。"""
    manager = get_model_pack_manager(request)
    snapshot = await asyncio.to_thread(manager.status)
    return JSONResponse(
        status_code=HTTPStatus.OK,
        content=snapshot,
        headers={CACHE_CONTROL_HEADER: NO_STORE_HEADER},
    )


@router.post(MODEL_INSTALL_PATH)
async def install_models(request: Request) -> JSONResponse:
    """→ 202 `{operationId,...}`（新）／200（同一 operation/已装）。"""
    body = await _read_action_body(request)
    if body is None:
        return _forbidden(
            f"缺少动作头 {RUNTIME_ACTION_HEADER}: {RUNTIME_ACTION_VALUE}、"
            "JSON Content-Type 或 JSON 对象体"
        )
    try:
        pack_ids = _packs_from_body(body)
    except ModelPackError as error:
        return _pack_error_response(error)

    manager = get_model_pack_manager(request)
    try:
        before = await asyncio.to_thread(manager.status)
        value = await asyncio.to_thread(manager.install, pack_ids)
    except ModelPackError as error:
        return _pack_error_response(error)
    except Exception:  # noqa: BLE001 —— 统一兜底，不裸抛
        logger.exception("model pack install dispatch failed")
        return _internal_error()
    return await _action_response(
        manager, value, previous_operation_id=_operation_id_of(before)
    )


@router.post(MODEL_CANCEL_PATH)
async def cancel_models(request: Request) -> JSONResponse:
    """→ 202（首次取消）／200（无活跃 operation/已请求过取消）。"""
    if await _read_action_body(request) is None:
        return _forbidden(
            f"缺少动作头 {RUNTIME_ACTION_HEADER}: {RUNTIME_ACTION_VALUE}、"
            "JSON Content-Type 或 JSON 对象体"
        )
    manager = get_model_pack_manager(request)
    try:
        value = await asyncio.to_thread(manager.cancel)
    except ModelPackError as error:
        return _pack_error_response(error)
    except Exception:  # noqa: BLE001 —— 统一兜底，不裸抛
        logger.exception("model pack cancel dispatch failed")
        return _internal_error()
    return await _action_response(manager, value, previous_operation_id=None)


@router.get(MODEL_DIRECTORIES_PATH)
async def get_model_directories(request: Request) -> JSONResponse:
    """→ 200 模型目录快照（`no-store`）；**只读**，探测不会改配置。"""
    try:
        service = get_model_directories_service(request)
    except RuntimePathError as error:
        return _model_directory_error(
            error.code, error.message, http_status=HTTPStatus.INTERNAL_SERVER_ERROR
        )
    try:
        snapshot = await asyncio.to_thread(service.snapshot)
    except Exception:  # noqa: BLE001 —— 统一兜底，不裸抛
        logger.exception("model directories snapshot failed")
        return _model_directories_internal_error()
    return JSONResponse(
        status_code=HTTPStatus.OK,
        content=snapshot,
        headers={CACHE_CONTROL_HEADER: NO_STORE_HEADER},
    )


@router.post(MODEL_DIRECTORIES_PATH)
async def update_model_directories(request: Request) -> JSONResponse:
    """显式添加／移除一条模型目录 → 200 新快照；动作闸同 install/cancel。"""
    body = await _read_action_body(request)
    if body is None:
        return _forbidden(
            f"缺少动作头 {RUNTIME_ACTION_HEADER}: {RUNTIME_ACTION_VALUE}、"
            "JSON Content-Type 或 JSON 对象体"
        )
    action = body.get("action")
    if action not in MODEL_DIRECTORY_ACTIONS:
        return _model_directory_error(
            INVALID_ACTION_CODE, "action 必须是 add、remove 或 set-active"
        )
    use_default = (
        action == MODEL_DIRECTORY_ACTION_SET_ACTIVE
        and body.get("useDefault") is True
    )
    path: str | None = None
    if not use_default:
        raw_path = body.get("path")
        if (
            not isinstance(raw_path, str)
            or raw_path.strip(PYTHON_EDGE_WHITESPACE) == ""
        ):
            return _model_directory_error(
                INVALID_PATH_CODE, "path 必须是非空字符串"
            )
        path = raw_path

    try:
        service = get_model_directories_service(request)
    except RuntimePathError as error:
        return _model_directory_error(
            error.code, error.message, http_status=HTTPStatus.INTERNAL_SERVER_ERROR
        )
    if use_default:
        operation = service.set_active_default
        arguments: tuple[object, ...] = ()
    elif action == MODEL_DIRECTORY_ACTION_ADD:
        operation = service.add
        arguments = (path,)
    elif action == MODEL_DIRECTORY_ACTION_REMOVE:
        operation = service.remove
        arguments = (path,)
    else:
        operation = service.set_active
        arguments = (path,)
    try:
        snapshot = await asyncio.to_thread(operation, *arguments)
    except ModelDirectoryError as error:
        return _model_directory_error(
            error.code,
            str(error),
            http_status=error.http_status,
            retryable=error.retryable,
        )
    except Exception:  # noqa: BLE001 —— 统一兜底，不裸抛
        logger.exception("model directories update failed")
        return _model_directories_internal_error()
    return JSONResponse(
        status_code=HTTPStatus.OK,
        content=snapshot,
        headers={CACHE_CONTROL_HEADER: NO_STORE_HEADER},
    )


__all__ = [
    "CACHE_CONTROL_HEADER",
    "INTERNAL_ERROR_CODE",
    "MODEL_CANCEL_PATH",
    "MODEL_DIRECTORIES_PATH",
    "MODEL_DIRECTORIES_STATE_ATTR",
    "MODEL_DIRECTORY_INTERNAL_ERROR_CODE",
    "MODEL_INSTALL_PATH",
    "MODEL_PACK_MANAGER_STATE_ATTR",
    "MODEL_STATUS_PATH",
    "NO_STORE_HEADER",
    "ModelDirectories",
    "ModelDirectoriesLike",
    "ModelPackManagerLike",
    "cancel_models",
    "get_model_directories_service",
    "get_model_pack_manager",
    "get_models_status",
    "install_models",
    "router",
]
