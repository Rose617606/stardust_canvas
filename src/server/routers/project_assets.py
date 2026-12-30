r"""M4 · 项目资产锚定族路由（四条）。

| 路由 | 状态码 |
|---|---|
| `GET  api/files/project-asset-mention-search` | 200 |
| `POST api/files/anchor-project-asset` | **201** |
| `POST api/files/project-asset-propagate` | **201** |
| `POST api/files/track` | **201** |

三个 POST 的 **201**：三条路由都没有显式覆盖状态码，按 POST 默认 CREATED 落
201——与 `file_writes.py` 的七个 201 同族。

## 三处边界语义

- anchor：items 优先；缺省时把 paths 映射成 `[{path}]`；仅当 anchored 非空才
  失效项目资产缓存。
- propagate：`removed > 0` 才失效项目资产缓存。
- search：**没有 workspace 查询参数**——直接用服务自身的工作区；q 缺省空串、
  limit 缺省 50。

## 出网体与错误格

- 成功体键名/键序/值由服务层决定；anchor 的 `errors` 键只在有错误时出现。
- DTO 校验（whitelist + transform + forbidNonWhitelisted 语义）只发**第一条**
  消息，体 `{code: INVALID_REQUEST, message}`（与 files_read 相同）。消息取
  DTO 校验器 默认模板（与 files_read 的 `_mention_search_dto_first_message`
  / `_check_conflicts_dto_first_message` 同族）。
- track 的 404 有体：message 为 `File not found: <rel>`，补码 `FILE_NOT_FOUND`
  （与 files_read 相同）。
- track 的锚点支（物化未建）：抛 `TrackAnchorMaterializeUnavailableError`——它是
  `ProjectAssetAnchorUnavailableError` 的子类。本路由按 `src/server/app.py` 的
  `map_error_to_http` 同一张映射表自捕自答：500 `PROJECT_ASSET_ANCHOR_UNAVAILABLE`。
- track 的入册被拒：500 `{code: INTERNAL_ERROR, message: <服务层消息>}`。
- track 的越界：400 `{code: PATH_TRAVERSAL, message: "Path traversal detected: <rel>"}`。
- body 超 100KB → 413 `{code: PAYLOAD_TOO_LARGE}`；坏 JSON → 400 `{code: INVALID_JSON}`
  ——与 M1-c 同族（express.json 默认 100kb），借 upload_import 的助手。
- 非对象 body（字符串/数组）：按 `{}` 处理（与 M1-c / M5 同样收窄）。

## 接线（本模块不修改 `src/server/app.py`）

```python
# 在 `server/app.py` 的 upload_import 路由导入之后：
from server.routers.project_assets import router as project_assets_router
# 在 `app.include_router(text_versions_router)` 之后：
app.include_router(project_assets_router)
```

本 router 不依赖服务实例参数（工作区根取 `request.app.state.canvas_service`，
与 files_read 相同），所以**直接挂 `router`**，不是工厂函数。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Mapping

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from canvas.files_import import MAX_BATCH_PATHS
from canvas.number_parse import parse_number
from canvas.mention_search import get_mention_search_service
from canvas.project_assets import (
    ProjectAssetPathTraversalError,
    TrackAnchorMaterializeUnavailableError,
    TrackEnrollFailedError,
    TrackFileNotFoundError,
    anchor_project_assets,
    propagate_project_asset_events,
    track_existing,
)
from server.app import INVALID_REQUEST_CODE
# Why 借这三支：本族 body 上限与全局 JSON parser 默认一致（100KB，M1-c 同一族），
# 不是仓库的 16MB——这些助手在 upload_import 里已实现并测过，重复实现迟早分叉。
from server.routers.files_read import _query_value
from server.routers.upload_import import (
    INTERNAL_ERROR_CODE,
    _JsonRejected,
    _bad_request,
    _invalid_json,
    _parse_json_body,
    _payload_too_large,
    _read_json_body_within_limit,
    _service,
    _workspace_dir,
)

logger = logging.getLogger(__name__)

router = APIRouter()

# ── 本边界补的码（这几格错误体本身不带 `code`，见模块 docstring）──────────

FILE_NOT_FOUND_CODE = "FILE_NOT_FOUND"
PATH_TRAVERSAL_CODE = "PATH_TRAVERSAL"
# `src/server/app.py` 的 `map_error_to_http` 给 `ProjectAssetAnchorUnavailableError`
# 一族定的码——本路由按同一张映射表自捕自答（见 track 路由注释）。
PROJECT_ASSET_ANCHOR_UNAVAILABLE_CODE = "PROJECT_ASSET_ANCHOR_UNAVAILABLE"

# ── DTO 白名单（forbidNonWhitelisted 语义：未列出的字段一律拒绝）──────────

ANCHOR_ALLOWED_FIELDS = ("items", "paths")
ANCHOR_ITEM_ALLOWED_FIELDS = ("path", "assetId", "projectFolderName")
PROPAGATE_ALLOWED_FIELDS = ("events",)
PROPAGATE_EVENT_ALLOWED_FIELDS = (
    "type",
    "assetId",
    "projectFolderName",
    "sourcePath",
    "previousAssetId",
)
TRACK_ALLOWED_FIELDS = ("path", "description")
PROJECT_ASSET_SEARCH_ALLOWED_QUERY = ("q", "limit")

# 传播事件 `type` 的枚举白名单。
PROPAGATE_EVENT_TYPES = ("content-replaced", "deleted", "rekeyed")
PROPAGATE_EVENT_TYPES_MESSAGE = (
    "must be one of the following values: content-replaced, deleted, rekeyed"
)


# ── DTO 首条消息（顺序按 DTO 校验器的校验顺序，与 files_read 相同）──────


def _whitelist_messages(keys: Any, allowed: tuple[str, ...], prefix: str = "") -> list[str]:
    if not isinstance(keys, Mapping):
        return []
    return [
        f"{prefix}property {key} should not exist"
        for key in keys
        if key not in allowed
    ]


def _project_asset_mention_search_dto_first_message(request: Request) -> str | None:
    """搜索查询 DTO 首条消息：whitelist 错误在前，随后 q → limit（字段注册序）。

    limit 先按 JavaScript 数值转换语义处理，再做整数与 [1,100] 范围校验——与
    files_read 的查询校验同族（那边多一个 workspace 参数）。
    """
    messages = [
        f"property {key} should not exist"
        for key in request.query_params.keys()
        if key not in PROJECT_ASSET_SEARCH_ALLOWED_QUERY
    ]
    q = _query_value(request, "q")
    limit_raw = _query_value(request, "limit")
    if q is not None and not isinstance(q, str):
        messages.append("q must be a string")
    if limit_raw is not None:
        limit = parse_number(limit_raw)
        if limit is None or not float(limit).is_integer():
            messages.append("limit must be an integer number")
        elif limit < 1:
            messages.append("limit must not be less than 1")
        elif limit > 100:
            messages.append("limit must not be greater than 100")
    return messages[0] if messages else None


def _anchor_dto_first_message(payload: Any) -> str | None:
    """锚定 DTO 首条消息（顶层 + 条目 whitelist）。顺序：顶层 whitelist → items
    （必须为数组 → 长度上限 → 逐条目 whitelist → path → assetId →
    projectFolderName）→ paths（必须为数组 → 长度上限 → 每项必须为字符串）。
    两组字段都可选——缺席/`null` 不算错。"""
    messages: list[str] = _whitelist_messages(payload, ANCHOR_ALLOWED_FIELDS)
    items = payload.get("items") if isinstance(payload, Mapping) else None
    if items is not None:
        if not isinstance(items, list):
            messages.append("items must be an array")
        else:
            if len(items) > MAX_BATCH_PATHS:
                messages.append(
                    f"items must contain no more than {MAX_BATCH_PATHS} elements"
                )
            for index, item in enumerate(items):
                prefix = f"items.{index}."
                messages.extend(
                    _whitelist_messages(item, ANCHOR_ITEM_ALLOWED_FIELDS, prefix)
                )
                path = item.get("path") if isinstance(item, Mapping) else None
                if not isinstance(path, str):
                    messages.append(f"{prefix}path must be a string")
                asset_id = item.get("assetId") if isinstance(item, Mapping) else None
                if asset_id is not None and not isinstance(asset_id, str):
                    messages.append(f"{prefix}assetId must be a string")
                folder = (
                    item.get("projectFolderName") if isinstance(item, Mapping) else None
                )
                if folder is not None and not isinstance(folder, str):
                    messages.append(f"{prefix}projectFolderName must be a string")
    paths = payload.get("paths") if isinstance(payload, Mapping) else None
    if paths is not None:
        if not isinstance(paths, list):
            messages.append("paths must be an array")
        else:
            if len(paths) > MAX_BATCH_PATHS:
                messages.append(
                    f"paths must contain no more than {MAX_BATCH_PATHS} elements"
                )
            if any(not isinstance(value, str) for value in paths):
                messages.append("each value in paths must be a string")
    return messages[0] if messages else None


def _propagate_dto_first_message(payload: Any) -> str | None:
    """传播 DTO 首条消息（顶层 + 事件 whitelist）。`events` 是**必填**：缺席 →
    `events must be an array`。逐条目顺序：whitelist → type（字符串 → 枚举白名单）
    → assetId → projectFolderName → sourcePath → previousAssetId（字段注册序）。"""
    messages: list[str] = _whitelist_messages(payload, PROPAGATE_ALLOWED_FIELDS)
    events = payload.get("events") if isinstance(payload, Mapping) else None
    if not isinstance(events, list):
        messages.append("events must be an array")
    else:
        if len(events) > MAX_BATCH_PATHS:
            messages.append(
                f"events must contain no more than {MAX_BATCH_PATHS} elements"
            )
        for index, event in enumerate(events):
            prefix = f"events.{index}."
            messages.extend(
                _whitelist_messages(event, PROPAGATE_EVENT_ALLOWED_FIELDS, prefix)
            )
            type_value = event.get("type") if isinstance(event, Mapping) else None
            if not isinstance(type_value, str):
                messages.append(f"{prefix}type must be a string")
            elif type_value not in PROPAGATE_EVENT_TYPES:
                messages.append(f"{prefix}type {PROPAGATE_EVENT_TYPES_MESSAGE}")
            asset_id = event.get("assetId") if isinstance(event, Mapping) else None
            if not isinstance(asset_id, str):
                messages.append(f"{prefix}assetId must be a string")
            folder = event.get("projectFolderName") if isinstance(event, Mapping) else None
            if not isinstance(folder, str):
                messages.append(f"{prefix}projectFolderName must be a string")
            source_path = event.get("sourcePath") if isinstance(event, Mapping) else None
            if source_path is not None and not isinstance(source_path, str):
                messages.append(f"{prefix}sourcePath must be a string")
            previous = (
                event.get("previousAssetId") if isinstance(event, Mapping) else None
            )
            if previous is not None and not isinstance(previous, str):
                messages.append(f"{prefix}previousAssetId must be a string")
    return messages[0] if messages else None


def _track_dto_first_message(payload: Any) -> str | None:
    """记录 DTO 首条消息：whitelist → path（字符串 → 非空）→ description
    （可选字符串）。"""
    messages: list[str] = _whitelist_messages(payload, TRACK_ALLOWED_FIELDS)
    path = payload.get("path") if isinstance(payload, Mapping) else None
    if not isinstance(path, str):
        messages.append("path must be a string")
        messages.append("path should not be empty")
    elif path == "":
        messages.append("path should not be empty")
    description = payload.get("description") if isinstance(payload, Mapping) else None
    if description is not None and not isinstance(description, str):
        messages.append("description must be a string")
    return messages[0] if messages else None


# ── 路由 ────────────────────────────────────────────────────────────────


@router.get("/api/files/project-asset-mention-search")
async def project_asset_mention_search(request: Request) -> Any:
    """工作区取服务自身的工作区，**没有** workspace 查询参数——与 mention-search
    路由不一样。"""
    dto_message = _project_asset_mention_search_dto_first_message(request)
    if dto_message is not None:
        return _bad_request(INVALID_REQUEST_CODE, dto_message)
    q = _query_value(request, "q")
    limit_raw = _query_value(request, "limit")
    query = q if isinstance(q, str) else None
    limit = int(parse_number(limit_raw)) if limit_raw is not None else None
    return await get_mention_search_service().search_project_assets(
        _workspace_dir(request), query, limit, is_aborted=request.is_disconnected
    )


@router.post("/api/files/anchor-project-asset", status_code=201)
async def anchor_project_asset_route(request: Request) -> Any:
    """POST 未显式覆盖状态码 → 201。"""
    raw = await _read_json_body_within_limit(request)
    if raw is None:
        return _payload_too_large()
    try:
        body = _parse_json_body(raw)
    except _JsonRejected:
        return _invalid_json()
    if not isinstance(body, dict):
        body = {}
    dto_message = _anchor_dto_first_message(body)
    if dto_message is not None:
        return _bad_request(INVALID_REQUEST_CODE, dto_message)
    items = body.get("items")
    if items is None:
        # items 缺省时，由 paths 逐项映射成 `{"path": p}`（空则空列表）。
        items = [{"path": path} for path in (body.get("paths") or [])]
    result = await asyncio.to_thread(
        anchor_project_assets, items, _workspace_dir(request), _service(request).vault
    )
    if result["anchored"]:
        get_mention_search_service().invalidate_project_assets(_workspace_dir(request))
    return JSONResponse(status_code=201, content=result)


@router.post("/api/files/project-asset-propagate", status_code=201)
async def project_asset_propagate_route(request: Request) -> Any:
    """POST 未显式覆盖状态码 → 201。"""
    raw = await _read_json_body_within_limit(request)
    if raw is None:
        return _payload_too_large()
    try:
        body = _parse_json_body(raw)
    except _JsonRejected:
        return _invalid_json()
    if not isinstance(body, dict):
        body = {}
    dto_message = _propagate_dto_first_message(body)
    if dto_message is not None:
        return _bad_request(INVALID_REQUEST_CODE, dto_message)
    events = body.get("events") or []
    result = await asyncio.to_thread(
        propagate_project_asset_events,
        events,
        _workspace_dir(request),
        _service(request).vault,
    )
    if result["removed"] > 0:
        get_mention_search_service().invalidate_project_assets(_workspace_dir(request))
    return JSONResponse(status_code=201, content=result)


@router.post("/api/files/track", status_code=201)
async def track_route(request: Request) -> Any:
    """POST 未显式覆盖状态码 → 201。锚点支（物化未建）的异常在本路由自捕自答：
    500 `PROJECT_ASSET_ANCHOR_UNAVAILABLE`（见下方 except 分支）。"""
    raw = await _read_json_body_within_limit(request)
    if raw is None:
        return _payload_too_large()
    try:
        body = _parse_json_body(raw)
    except _JsonRejected:
        return _invalid_json()
    if not isinstance(body, dict):
        body = {}
    dto_message = _track_dto_first_message(body)
    if dto_message is not None:
        return _bad_request(INVALID_REQUEST_CODE, dto_message)
    options: dict[str, Any] = {}
    if body.get("description") is not None:
        options["description"] = body["description"]
    try:
        result = await asyncio.to_thread(
            track_existing,
            body["path"],
            options,
            _workspace_dir(request),
            _service(request).vault,
        )
    except TrackFileNotFoundError as error:
        return JSONResponse(
            status_code=404, content={"code": FILE_NOT_FOUND_CODE, "message": str(error)}
        )
    except ProjectAssetPathTraversalError as error:
        return _bad_request(PATH_TRAVERSAL_CODE, str(error))
    except TrackAnchorMaterializeUnavailableError as error:
        # `src/server/app.py` 的 `map_error_to_http` 给这一族定的是 500
        # `PROJECT_ASSET_ANCHOR_UNAVAILABLE`（`src/server/app.py` 的
        # `canvas_tag_error_response` 同样在路由层映射专用码），这里按同一张映射表
        # 落这一格。
        return JSONResponse(
            status_code=500,
            content={"code": PROJECT_ASSET_ANCHOR_UNAVAILABLE_CODE, "message": str(error)},
        )
    except TrackEnrollFailedError as error:
        return JSONResponse(
            status_code=500, content={"code": INTERNAL_ERROR_CODE, "message": str(error)}
        )
    return JSONResponse(status_code=201, content=result)
