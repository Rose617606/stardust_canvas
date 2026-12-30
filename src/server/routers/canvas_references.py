r"""画布引用路由：搜索、解析可用性、取内容三条。

- `GET /api/canvas-references/search`：200，`search_subjects(query)`；
  `q` 是字符串时按 UTF-16 码元截 256；重复查询参数是数组，数组也按 `[:256]` 截。
- `POST /api/canvas-references/resolve`：200，请求体是引用数组（最多 100 条），
  先判数组形状再逐条映射；`include_metadata` 严格等于字符串 `"true"` 才为真。
- `GET /api/canvas-references/content`：200，解析引用 → `prepare` → 安全解析绝对路径
  → 发文件；`?w=` 的缩略图两支当前降级为原字节并记 warning；响应带
  `Cache-Control: no-store`（在 `prepare` 之后设置）。

## 控制器层四个行为

1. `query.slice(0, 256)` 按 UTF-16 码元切；重复查询参数是数组，数组本身也有
   `.slice`，所以不要把数组先转字符串。
2. `include_metadata === "true"` 是严格等值，`1` 与数组都不算真。
3. 两条 400 的次序：先判数组/长度，再逐条映射；反过来 `[null]` 会拿到后一句。
4. `Cache-Control: no-store` 在 `prepare` 之后、分支之前设置；`prepare` 抛错时
   响应没有这个头。

## 错误映射

- 400 `BadRequestError` → `{code: "INVALID_REQUEST", message}`；
- 404 `NotFoundError` → `{code: "REFERENCE_UNAVAILABLE", message}`；
- 500 未预期异常 → `{code: "INTERNAL_ERROR", message}`，带真实原因。

## 两处降级

- `?w=` 缩略图支：当前没有缩略图服务，记 warning 并发原字节。宽度判据仍按
  `Math.min(512, Math.max(32, Number(width) || 64))` 解析并写进日志。
- `POST` 的 body 通道：照本仓现有的 JSON 解析约定，`{code: INVALID_JSON}` /
  `{code: PAYLOAD_TOO_LARGE}`；不检查 `content-type`，非 JSON 的 body 按空对象处理。

本 router 直接挂 `router`，不依赖服务实例参数（工作区根与资产中心都从
`request.app.state` 取）。
"""

from __future__ import annotations

import logging
import os
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse

from canvas.asset_center.error_envelope import BadRequestError as AssetCenterBadRequest
from canvas.asset_center.workspace_path import WorkspacePaths
from canvas.canvas_references import (
    CANVAS_REFERENCE_API,
    MAX_REFERENCES_PER_RESOLVE,
    SEARCH_QUERY_MAX_CHARS,
    CanvasReferences,
    InvalidReferenceIdentityError,
    InvalidReferencesError,
    ProjectReferenceSource,
    ReferenceUnavailableError,
    SubjectReferenceSource,
    parse_reference,
)
from canvas.group_execution import map_canvas_direct_reference
from canvas.number_parse import parse_number
from canvas.text_units import slice_text
from server.app import INVALID_REQUEST_CODE
from server.routers.asset_center import (
    _asset_center_service_for_app,
    _bundle_service_for_app,
)
from server.routers.files_read import _query_value
from server.routers.upload_import import (
    INTERNAL_ERROR_CODE,
    _JsonRejected,
    _bad_request,
    _invalid_json,
    _parse_json_body,
    _payload_too_large,
    _read_json_body_within_limit,
)

logger = logging.getLogger(__name__)

router = APIRouter()

SEARCH_PATH = CANVAS_REFERENCE_API["search"]
RESOLVE_PATH = CANVAS_REFERENCE_API["resolve"]
CONTENT_PATH = CANVAS_REFERENCE_API["content"]

# 本边界补的码（错误映射见模块 docstring）。
REFERENCE_UNAVAILABLE_CODE = "REFERENCE_UNAVAILABLE"
PATH_TRAVERSAL_CODE = "PATH_TRAVERSAL"

# `includeMetadata === "true"`——严格等值，见模块 docstring。
INCLUDE_METADATA_TRUE = "true"
# `response.setHeader("Cache-Control", "no-store")`
CACHE_CONTROL_NO_STORE = "no-store"
# `Math.min(512, Math.max(32, Number(width) || 64))`
THUMBNAIL_WIDTH_MIN = 32
THUMBNAIL_WIDTH_MAX = 512
THUMBNAIL_WIDTH_FALLBACK = 64
# 走缩略图那两支的 kind
THUMBNAIL_MEDIA_KINDS = ("video", "audio")
THUMBNAIL_IMAGE_KIND = "image"


# ── 服务装配（懒建，挂在 app.state）──────────────────────────────


def _workspace_service_for_app(app: Any) -> WorkspacePaths | None:
    """工作区路径服务——从 `app.state.canvas_service` 取工作区根。

    工作区根来自 `canvas_service.workspace_dir`（与 `asset_preview` 同一判据）。

    `app` 收宽成 `Any`：调用方有两条——路由层的 `Request` 与**建 app 那一段**
    （`server.app._build_group_executor` 要把引用服务交给群组执行器）。
    """
    canvas_service = getattr(app.state, "canvas_service", None)
    if canvas_service is None:
        return None
    workspace_dir = getattr(canvas_service, "workspace_dir", None)
    if workspace_dir is None:
        return None
    return WorkspacePaths(os.fspath(workspace_dir))


def _workspace_service(request: Request) -> WorkspacePaths | None:
    """路由层那一格：`request.app` 就是上面那个 `app`。"""
    return _workspace_service_for_app(request.app)


def _references_service_for_app(app: Any) -> CanvasReferences:
    """`CanvasReferences` 的装配（构造器四参），挂 `app.state`。

    四个协作件在这里显式构造；本仓没有注入器，所以直接传。

    - `projects`：`ProjectReferenceSource`——**判死的那一半**（见它的 docstring）；
    - `subjects`：`SubjectReferenceSource`，两个协作件就是资产中心路由的
      `AssetCenter` / `AssetCenterBundleOps`，与资产中心路由**同一份实例**
      （`asset_center` 的懒建助手，同一个库只能有一个 bundle）；
    - `ffmpeg`：缺席（`None`）——`probeMetadata` 的 video/audio 支降级。

    ★ 两条调用方（路由层 / `_build_group_executor`）**共用 `app.state` 这一个挂点**：
    群组执行器先建，路由随后 `getattr` 读到同一份；谁先谁后都只有**一个**实例，
    也就只有**一个** bundle。
    """
    service = getattr(app.state, "canvas_references_service", None)
    if service is None:
        service = CanvasReferences(
            workspace=_workspace_service_for_app(app),
            projects=ProjectReferenceSource(),
            subjects=SubjectReferenceSource(
                _asset_center_service_for_app(app), _bundle_service_for_app(app)
            ),
        )
        app.state.canvas_references_service = service
    return service


def _references_service(request: Request) -> CanvasReferences:
    """路由层那一格：`request.app` 就是上面那个 `app`。"""
    return _references_service_for_app(request.app)


# ── 误差三格（见模块 docstring 那张表）──────────────────────────


def _error_response(error: BaseException) -> JSONResponse:
    if isinstance(error, (InvalidReferencesError, InvalidReferenceIdentityError)):
        return _bad_request(INVALID_REQUEST_CODE, str(error))
    if isinstance(error, ReferenceUnavailableError):
        return JSONResponse(
            status_code=404,
            content={"code": REFERENCE_UNAVAILABLE_CODE, "message": str(error)},
        )
    if isinstance(error, AssetCenterBadRequest):
        # `WorkspacePaths.safeResolve` 的越界——400。
        # ⚠️ 本路由到不了这一格：`prepareFile` 拼出来的 rel 三段全是我们自己写的
        # （hash / 链接名 / 源 basename），basename 里不可能有分隔符。留着是**形状**
        # （同族 `project_assets` 那条映射表同一格）。
        return _bad_request(PATH_TRAVERSAL_CODE, str(error))
    logger.error("canvas reference request failed", exc_info=True)
    return JSONResponse(
        status_code=500, content={"code": INTERNAL_ERROR_CODE, "message": str(error)}
    )


def _map_references(body: Any) -> list[dict[str, Any]]:
    """`body.map(mapCanvasDirectReference)` + 两句 400。

    ⚠️ 次序是：**先**判"是不是数组、有没有超 100"，**再**逐条 map。
    合成的 `mapCanvasDirectReference` 用的是 `group_execution` 里那一份
    （已是共用件），这里直接复用。
    """
    if not isinstance(body, list) or len(body) > MAX_REFERENCES_PER_RESOLVE:
        raise InvalidReferencesError("引用参数无效")
    mapped = [map_canvas_direct_reference(item) for item in body]
    if any(reference is None for reference in mapped):
        raise InvalidReferenceIdentityError("引用标识无效")
    return mapped  # type: ignore[return-value]


def _thumbnail_width(width: Any) -> float:
    """`Math.min(512, Math.max(32, Number(width) || 64))`。

    `Number(width) || 64` 那一层：`Number` 回 `0` / `NaN` / `undefined` 时取 **64**
    （真跑：`w=0` → 64、`w=abc` → 64、重复参数给的数组 → `Number(["1","2"])` 是 NaN → 64）。
    `Number("0x10")` 是 **16**——所以走 `parse_number`，**不是** `float()`。
    """
    parsed = parse_number(width)
    if not parsed:
        parsed = THUMBNAIL_WIDTH_FALLBACK
    return min(THUMBNAIL_WIDTH_MAX, max(THUMBNAIL_WIDTH_MIN, parsed))


# ── #4 GET /api/canvas-references/search ────────────────────────────


@router.get(SEARCH_PATH)
async def search_references(request: Request) -> Any:
    """`search(query = "")`。

    查询参数的形状照 `files_read._query_value`（单个 → str、重复 → list、缺席 → None）。

    ⚠️ **重复参数那一格不是"取第一个"**：重复查询参数给的是数组，而数组也有 `.slice`
    ——`["1","2"].slice(0,256)` 回**同一个数组**，于是它被当成 `q` 往下传
    （`listEntities` 拿到数组会炸，两端都 500）。这里按同一行为处理：
    字符串走 `slice_text`（**码元**），数组走 `list[:256]`（`Array.prototype.slice` 的切片语义）。
    """
    query = _query_value(request, "q")
    if query is None:
        query = ""  # `query = ""` 的默认值（只有 `undefined` 才落这一格）
    if isinstance(query, str):
        query = slice_text(query, 0, SEARCH_QUERY_MAX_CHARS)
    elif isinstance(query, list):
        query = query[:SEARCH_QUERY_MAX_CHARS]
    try:
        return _references_service(request).search_subjects(query)
    except BaseException as error:  # noqa: BLE001 —— 统一转成 HTTP 映射
        return _error_response(error)


# ── #5 POST /api/canvas-references/resolve ──────────────────────────


@router.post(RESOLVE_PATH)
async def resolve_references(request: Request) -> Any:
    """`resolve(body, includeMetadata)` → 可用性数组。"""
    include_metadata = _query_value(request, "include_metadata")
    raw = await _read_json_body_within_limit(request)
    if raw is None:
        return _payload_too_large()
    try:
        body = _parse_json_body(raw)
    except _JsonRejected:
        return _invalid_json()
    try:
        references = _map_references(body)
    except (InvalidReferencesError, InvalidReferenceIdentityError) as error:
        return _error_response(error)
    try:
        return _references_service(request).check_availability(
            references, {"include_metadata": include_metadata == INCLUDE_METADATA_TRUE}
        )
    except BaseException as error:  # noqa: BLE001 —— 统一转成 HTTP 映射
        return _error_response(error)


# ── #6 GET /api/canvas-references/content ───────────────────────────


@router.get(CONTENT_PATH)
async def reference_content(request: Request) -> Any:
    """`content(raw, width, response)`——物化软链后发文件。

    ◐ `?w=` 两支（视频/音频、图片）**降级为发原字节**（见模块 docstring）。
    """
    reference = parse_reference(_query_value(request, "ref"))
    if reference is None:
        return _bad_request(INVALID_REQUEST_CODE, "引用标识无效")
    width = _query_value(request, "w")
    try:
        rel = _references_service(request).prepare(reference)
        workspace = _workspace_service(request)
        if workspace is None:
            raise RuntimeError("canvas service is not attached to this app")
        absolute = workspace.safe_resolve(rel)
    except BaseException as error:  # noqa: BLE001 —— 统一转成 HTTP 映射
        return _error_response(error)
    kind = reference.get("kind")
    if width and kind in THUMBNAIL_MEDIA_KINDS:
        # 缩略图支：视频/音频走 `files.getThumbnail(rel, w)`
        _log_thumbnail_fallback(request, reference, _thumbnail_width(width))
    elif width and kind == THUMBNAIL_IMAGE_KIND:
        # 缩略图支：图片走 `files.getImageThumbnail(this.workspace.safeResolve(rel), w)`
        _log_thumbnail_fallback(request, reference, _thumbnail_width(width))
    # `response.sendFile(abs, {dotfiles: "allow"})`——`dotfiles: "allow"` 是发送层的
    # 默认值，我们这条路上没有显式的"拒绝点文件"那一层。
    # `Cache-Control: no-store` 按 no-store 头设置。
    return FileResponse(absolute, headers={"Cache-Control": CACHE_CONTROL_NO_STORE})


def _log_thumbnail_fallback(
    request: Request, reference: dict[str, Any], width: float
) -> None:
    """缩略图那一支的降级记录。

    Why 要真的把 `width` 算出来再丢：判据（真值、`Number()`、`512/32/64` 三重夹取）
    是行为的一部分，**只有算出来才能确认判据正确**；只写一句 warning 的话，
    将来补缩略图的人会以为什么都没抄。
    """
    logger.warning(
        "reference thumbnails are not implemented; serving the original file "
        "(requested w=%s, kind=%s, ref=%s)",
        width,
        reference.get("kind"),
        request.query_params.get("ref"),
    )


__all__ = [
    "CONTENT_PATH",
    "CACHE_CONTROL_NO_STORE",
    "INCLUDE_METADATA_TRUE",
    "REFERENCE_UNAVAILABLE_CODE",
    "RESOLVE_PATH",
    "SEARCH_PATH",
    "reference_content",
    "resolve_references",
    "router",
    "search_references",
]
