r"""依赖图五条路由。

| 路由 | 成功 |
|---|---|
| `GET  /api/dependencies/:assetId/upstream` | 200 |
| `GET  /api/dependencies/:assetId/downstream` | 200 |
| `GET  /api/dependencies/:assetId/inputs` | 200 |
| `POST /api/dependencies` | **201** |
| `DELETE /api/dependencies/:id` | **200** |

本 router 的路径**带全 `/api/...`**（本仓 `include_router` 无 `prefix=` 用法）。

## 状态码

`@Post()` / `@Delete()` **都没有 `@HttpCode`**，按框架对请求方法的默认
（POST→201 / DELETE→200）。本仓 `src/server/routers/asset_center.py` 的 `@Post()` 路由同为 201。

## 出网与错误

- **DTO 跳**：复用 `src/canvas/asset_center/dto_validation.py` 的校验入口——
  `?depth=0` / `?depth=abc` / 未知 query / 未知 body 键都是 **400**，
  体 `{code: INVALID_REQUEST, message: <首条>}`，与 `src/server/routers/project_assets.py` /
  `src/server/routers/files_read.py` 的首条消息口径一致：**只发第一条**。
- **`parent_attachment_id` 从 REST 进不来**：不在 DTO 六格 ＋ `forbidNonWhitelisted`
  ⇒ 传它就 400（REST 造不出 attachment 边）。
- **四条约束错误映射**：先 `logger.warning`，再按 `SQLITE_CONSTRAINT_*` 逐一映射
  ——409 / 400 / 400 / 400。Python 侧读的是 `sqlite3.Error.sqlite_errorname`。
- **两条服务层 400**（互斥 / 自引用）由 `Dependencies` 抛，这里翻
  `{code: INVALID_REQUEST, message}`（这两处响应体不带 `code`，由本边界补上）。
- **`inputs` 那条没有 query DTO** ⇒ 未知 query **放行**
  （全局管道对没有 DTO 的入参整段跳过）。

## 接线（**给接线包**——本包不许碰 `src/server/app.py`）

```python
from server.routers.dependencies import router as dependencies_router
app.include_router(dependencies_router)   # 追加到 include 块尾
```

本 router 不依赖构造参数（画布服务与 asset-center 都从 `app.state` 取，
与 `src/server/routers/asset_center.py` / `src/server/routers/files_read.py` 一致），
所以**直接挂 `router`**。
"""

from __future__ import annotations

import logging
import math
import re
import sqlite3
from typing import Any, Final

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from canvas.asset_center import dto_validation
from canvas.asset_center.dto_validation import DtoValidationError
from canvas.dependencies_service import Dependencies, DependencyRequestRejectedError
from canvas.number_parse import parse_number
from server.app import INVALID_REQUEST_CODE
from server.routers.asset_center import _asset_center_service_for_app
from server.routers.files_read import _query_value
from server.routers.upload_import import (
    _JsonRejected,
    _invalid_json,
    _parse_json_body,
    _payload_too_large,
    _read_json_body_within_limit,
)

logger = logging.getLogger(__name__)

router = APIRouter()

UPSTREAM_ROUTE: Final = "/api/dependencies/{asset_id}/upstream"
DOWNSTREAM_ROUTE: Final = "/api/dependencies/{asset_id}/downstream"
INPUTS_ROUTE: Final = "/api/dependencies/{asset_id}/inputs"
ADD_DEPENDENCY_ROUTE: Final = "/api/dependencies"
DELETE_DEPENDENCY_ROUTE: Final = "/api/dependencies/{dependency_id}"

# 本边界补的码（这两处响应体里没有 `code`，见模块 docstring）
DEPENDENCY_EDGE_EXISTS_CODE: Final = "DEPENDENCY_EDGE_EXISTS"

# `缺少 assetId 路径参数`——路由族保证段非空 ⇒ REST 上到不了；
# 守卫本体在路由层首句。
ASSET_ID_REQUIRED_MESSAGE: Final = "缺少 assetId 路径参数"

# `ParseIntPipe` 的拒绝句
PARSE_INT_FAILED_MESSAGE: Final = "校验失败（应为数字字符串）"

# `ParseIntPipe` 的整数样判定：`/^-?\d+$/` ＋ 有限性（排除 `NaN`/`Infinity`）。
# Python 的 `int()` 比它宽（收下划线、前后空白），所以用正则而不是 try-int。
_PARSE_INT_RE: Final = re.compile(r"^-?\d+$")

# 四条约束错误映射——码是**我们补的**。
# `SQLITE_CONSTRAINT_CHECK` → `invalid role` 这一句看着"错位"（role 的 FK 失败报的是
# FOREIGNKEY），但按既定的映射表，不"顺手改对"。
_CONSTRAINT_ERROR_MAP: Final[dict[str, tuple[int, str, str]]] = {
    "SQLITE_CONSTRAINT_UNIQUE": (409, DEPENDENCY_EDGE_EXISTS_CODE, "this dependency edge already exists"),
    "SQLITE_CONSTRAINT_FOREIGNKEY": (400, INVALID_REQUEST_CODE, "referenced asset does not exist"),
    "SQLITE_CONSTRAINT_CHECK": (400, INVALID_REQUEST_CODE, "invalid role"),
}
_DEFAULT_CONSTRAINT_ERROR: Final[tuple[int, str, str]] = (
    400,
    INVALID_REQUEST_CODE,
    "dependency insert rejected",
)


# ── 服务装配（懒建，挂 app.state）─────────────────────────────────────


def _dependencies_service_for_app(app: Any) -> Dependencies:
    """`Dependencies` 的装配（懒建，挂 `app.state`）。

    形状同 `src/server/routers/asset_center.py` 的 `_asset_center_service_for_app`：`app` 收宽成 `Any`，
    认 `app.state` 这一个挂点。`asset_center` 走**同一个**懒建入口 ⇒ 与资产中心
    路由看到的是同一份实例（同一个库只对应一份服务）。
    """
    service = getattr(app.state, "dependencies_service", None)
    if service is None:
        canvas_service = getattr(app.state, "canvas_service", None)
        if canvas_service is None:
            raise RuntimeError(
                "canvas_service is not mounted on app.state; dependencies routes need "
                "its vault_store (接线归接线包)"
            )
        service = Dependencies(
            canvas_service.vault_store,
            asset_center=_asset_center_service_for_app(app),
        )
        app.state.dependencies_service = service
    return service


def _dependencies_service(request: Request) -> Dependencies:
    """路由层那一格：`request.app` 就是上面那个 `app`。"""
    return _dependencies_service_for_app(request.app)


# ── 出网助手 ──────────────────────────────────────────────────────────


def _bad_request(code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=400, content={"code": code, "message": message})


def _asset_id_required_response(asset_id: str) -> JSONResponse | None:
    """空 `assetId` 守卫（三处同形）：回 400；REST 上到不了（路由族保证段非空）。"""
    if asset_id:
        return None
    return _bad_request(INVALID_REQUEST_CODE, ASSET_ID_REQUIRED_MESSAGE)


def _dto_rejection(error: DtoValidationError) -> JSONResponse:
    """DTO 首条消息 → 400（同 `src/server/routers/files_read.py` / `src/server/routers/project_assets.py` 的首条消息口径）。"""
    return _bad_request(INVALID_REQUEST_CODE, error.messages[0])


def _lineage_query_payload(request: Request) -> dict[str, Any]:
    """把查询串整成 class-transformer 转换后的形状（`depth` 过数值转换）。

    - 未知键只占位（`None`）——白名单只看**键**在不在；
    - `depth` 缺省 ⇒ **不写这个键**（缺席才走 `IsOptional` 的跳过）；
    - `depth` 非数 ⇒ `math.nan`（`None` 会被 `IsOptional` 当"缺席"跳过）。
    """
    payload: dict[str, Any] = {}
    for key in request.query_params.keys():
        if key not in payload:
            payload[key] = None
    raw_depth = _query_value(request, "depth")
    if raw_depth is None:
        payload.pop("depth", None)
    else:
        converted = parse_number(raw_depth) if isinstance(raw_depth, str) else None
        payload["depth"] = math.nan if converted is None else converted
    return payload


def _lineage_depth(request: Request) -> Any:
    """校验通过后的 `depth`（缺省 `None` ⇒ `src/canvas/vault_store/dependencies_repo.py` 的 `clamp_depth` 接手）。"""
    raw_depth = _query_value(request, "depth")
    if raw_depth is None:
        return None
    return parse_number(raw_depth)


def _parse_int_param(raw: str) -> int | None:
    """`ParseIntPipe` 语义：非整数样 ⇒ `None`（调用方回 400）。"""
    if not _PARSE_INT_RE.match(raw):
        return None
    try:
        return int(raw, 10)
    except ValueError:  # 理论上到不了（正则已限形状）；防御 #5，别让它冒成 500
        return None


def _constraint_error_response(error: sqlite3.IntegrityError) -> JSONResponse | None:
    """四条约束错误映射：非约束失败回 `None`（交兜底 500）。"""
    if not isinstance(error, sqlite3.IntegrityError):
        return None
    error_name = getattr(error, "sqlite_errorname", "") or ""
    logger.warning("Dependency insert rejected (%s): %s", error_name, error)
    status, code, message = _CONSTRAINT_ERROR_MAP.get(error_name, _DEFAULT_CONSTRAINT_ERROR)
    return JSONResponse(status_code=status, content={"code": code, "message": message})


def _add_dependency_error_response(error: BaseException) -> JSONResponse:
    """POST 的 catch 全表（四条约束映射 ＋ 两条服务层 400 ＋ 本仓兜底）。

    ⚠️ 次序承重：**先**认那两条服务层 400（它们不带 `code`、走的是另一条过滤器），
    **再**认 SQLite 约束族；其余原样交给统一错误映射（`src/server/http_errors.py` 的 `error_response`）。
    """
    if isinstance(error, DependencyRequestRejectedError):
        return _bad_request(INVALID_REQUEST_CODE, str(error))
    if isinstance(error, sqlite3.Error):
        mapped = _constraint_error_response(error)
        if mapped is not None:
            return mapped
    from server.http_errors import error_response  # 函数内导入：避免与 app.py 成环

    return error_response(error, context="dependency insert")


# ── 五条路由 ──────────────────────────────────────────────────────────


@router.get(UPSTREAM_ROUTE)
async def get_upstream(request: Request, asset_id: str) -> Any:
    """`GET /api/dependencies/:assetId/upstream`。"""
    try:
        rejected = _asset_id_required_response(asset_id)
        if rejected is not None:
            return rejected
        try:
            dto_validation.validate_lineage_query_dto(_lineage_query_payload(request))
        except DtoValidationError as error:
            return _dto_rejection(error)
        return _dependencies_service(request).get_upstream(asset_id, _lineage_depth(request))
    except BaseException as error:  # noqa: BLE001 — 统一转 HTTP 映射（仓内既有形状）
        from server.http_errors import error_response

        return error_response(error, context="dependencies upstream")


@router.get(DOWNSTREAM_ROUTE)
async def get_downstream(request: Request, asset_id: str) -> Any:
    """`GET /api/dependencies/:assetId/downstream`。"""
    try:
        rejected = _asset_id_required_response(asset_id)
        if rejected is not None:
            return rejected
        try:
            dto_validation.validate_lineage_query_dto(_lineage_query_payload(request))
        except DtoValidationError as error:
            return _dto_rejection(error)
        return _dependencies_service(request).get_downstream(asset_id, _lineage_depth(request))
    except BaseException as error:  # noqa: BLE001
        from server.http_errors import error_response

        return error_response(error, context="dependencies downstream")


@router.get(INPUTS_ROUTE)
async def get_inputs(request: Request, asset_id: str) -> Any:
    """`GET /api/dependencies/:assetId/inputs`——**无 query DTO**。

    ⇒ 未知 query **放行**（全局管道对没有 DTO 的入参整段跳过）。
    """
    try:
        rejected = _asset_id_required_response(asset_id)
        if rejected is not None:
            return rejected
        return _dependencies_service(request).get_inputs(asset_id)
    except BaseException as error:  # noqa: BLE001
        from server.http_errors import error_response

        return error_response(error, context="dependencies inputs")


@router.post(ADD_DEPENDENCY_ROUTE, status_code=201)
async def add_dependency(request: Request) -> Any:
    """`POST /api/dependencies`。框架 `@Post()` 默认 **201**。"""
    raw = await _read_json_body_within_limit(request)
    if raw is None:
        return _payload_too_large()
    try:
        body = _parse_json_body(raw)
    except _JsonRejected:
        return _invalid_json()
    try:
        validated = dto_validation.validate_add_dependency_dto(body)
    except DtoValidationError as error:
        return _dto_rejection(error)
    try:
        result = _dependencies_service(request).add_dependency(
            {
                "child_id": validated["child_id"],
                # `parent_id` 缺省 ⇒ `None`（落库为 NULL）
                "parent_id": validated.get("parent_id"),
                "role": validated["role"],
                "input_index": validated.get("input_index"),
                "operation": validated.get("operation"),
                "metadata": validated.get("metadata"),
            }
        )
    except BaseException as error:  # noqa: BLE001 — 四条映射 ＋ 两条 400 ＋ 兜底
        return _add_dependency_error_response(error)
    return JSONResponse(status_code=201, content={"id": result["id"]})


@router.delete(DELETE_DEPENDENCY_ROUTE)
async def remove_dependency(request: Request, dependency_id: str) -> Any:
    """`DELETE /api/dependencies/:id`。

    `id` ＝ **边 id**（不是资产 id）；`ParseIntPipe` 非整数 ⇒ 400；行不在 ⇒
    **幂等 200** `{ok: true, deleted: false}`。
    """
    try:
        parsed = _parse_int_param(dependency_id)
        if parsed is None:
            return _bad_request(INVALID_REQUEST_CODE, PARSE_INT_FAILED_MESSAGE)
        result = _dependencies_service(request).remove_dependency(parsed)
        return JSONResponse(
            status_code=200, content={"ok": True, "deleted": result["deleted"]}
        )
    except BaseException as error:  # noqa: BLE001
        from server.http_errors import error_response

        return error_response(error, context="dependency delete")


__all__: list[str] = [
    "ADD_DEPENDENCY_ROUTE",
    "ASSET_ID_REQUIRED_MESSAGE",
    "DELETE_DEPENDENCY_ROUTE",
    "DEPENDENCY_EDGE_EXISTS_CODE",
    "DOWNSTREAM_ROUTE",
    "INPUTS_ROUTE",
    "PARSE_INT_FAILED_MESSAGE",
    "UPSTREAM_ROUTE",
    "router",
]
