"""资产中心路由（信封、DTO、multipart 与文件下载的统一入口）。

**两层结构**：`controller_*` 是业务处理器本身（不依赖 Request，可直接驱动）；
路由函数只处理请求面（query/body、DTO、multipart、信封、FileResponse 组装）。

关键语义：

- 信封三键 `{code, message, httpStatus}` 是 asset-center 自带形状，**不是**仓库其他
  边界的两键 `{code, message}`；非 Http 异常 → 恒 500 `internal_error`，记 warn 带栈。
- DTO 校验先于控制器检查：失败 → `{invalid_request, "; ".join(拍平消息), 400}`。
- 读端点对不存在的库回空集合，只有 `library-status` 区分「空库」与「无库」。
- `POST blobs` 的 multipart 走本产品上传解析器（wire 层对照）；错误按上传
  错误映射；开关表外错误（如 "Unsupported content type: ..."）原样漏过 → 500。
- `serveAttachmentBlob` 的 `?w=` 分支：图片走 Pillow，视频走 ffmpeg；宽度解析为
  parseInt 截断后 clamp [1, 2048]。生成失败/不放大时回原字节并 warning。
- body 上限 100KB（与全局 JSON body 解析器的默认 limit 一致）：超限 413
  `request entity too large` → 信封 `{file_too_large, ..., 413}`。
- 两个 400 的次序为 strict 违规（首非空白字符不是 `{`/`[`）先、解析失败后。
- 导出两条是 ZIP 字节流：Media-Type 恒 `application/zip`，`Content-Disposition`
  双写 ASCII 兜底名 + RFC 5987 `filename*`；ASCII 兜底不过滤引号。
- `POST import` 是 multipart，tmp 文件在 finally 无条件 unlink；ZIP 引擎为 `zipfile`，
  坏 ZIP 文案见 `zip_helpers.py` 模块头。
- `import` 的三种 mode 白名单：不在 `create-new|overwrite|copy` 里的值抛 400，
  不回落到默认行为。

**接线**：由 `app.py` 导入 `asset_center_router` 并 `include_router`。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Final

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from canvas.asset_center import dto_validation, error_envelope, helpers, multipart_upload, repo
from canvas.asset_center.attachment_validator import ENTITY_SORT_MODES, ENTITY_TYPES
from canvas.asset_center.bundle import AssetCenterBundleOps
from canvas.asset_center.canvas_drop import (
    AssetCenterCanvasDrop,
    CanvasGroupBridge,
    CanvasServiceBridge,
    FilesImportBridge,
    VaultAssetsBridge,
)
from canvas.asset_center.error_envelope import (
    AssetCenterHttpError,
    BadRequestError,
    NotFoundError,
    PayloadTooLargeError,
)
from canvas.asset_center.service import AssetCenter
from canvas.asset_center.suggestion_service import AssetCenterSuggestion
from canvas.asset_center.symlink_dir import _js_errno_code
from canvas.asset_center.upload_service import AssetCenterUpload
from canvas.asset_center.workspace_path import WorkspacePaths
from canvas.asset_center.zip_io import (
    IMPORT_MODES,
    AssetCenterZipIo,
)
from canvas.ffmpeg_tools import FfmpegNotFoundError, FfmpegNotConfiguredError
from canvas.files_read_service import js_parse_int
from canvas.group_execution import ServiceUnavailableError
from canvas.image_thumbnail_service import local_image_thumbnail_dir
from canvas.value_semantics import trim_text
from canvas.thumbnail_service import (
    THUMBNAIL_CONTENT_TYPE,
    ThumbnailBusyError,
    ThumbnailGenerationFailedError,
    ThumbnailWidthOutOfRangeError,
    get_thumbnail_service,
    parse_blob_preview_width,
)
from canvas.video_playback_service import parse_playback_max_height
from canvas.video_stream_service import (
    VIDEO_STREAM_CACHE_DIR_NAME,
    VIDEO_STREAM_CONTENT_TYPE,
    VideoStreamGenerationFailedError,
    VideoStreamSourceNotFoundError,
    VideoStreamUnsupportedTypeError,
    get_video_stream_service,
)

# ⚠️ 借同族路由的私有助手（跨 router 的私有 import 是本仓库既有做法，见
# `video_playback.py` 那段注释）：
#  - `_serve_static_file` / `_stat_regular_file`：A 组三条的尾巴与 `/files/` **同源**
#    ，抄一份 = 两处会各自漂；
#  - `_query_value`：查询参数名的重复键保留为数组。★ 这一格在
#    `blobPath` 上是**看得见**的：`?blobPath=a&blobPath=b` 在旧行为里是数组 ⇒
#    `resolveBlobPath` 的 `typeof blobPath !== "string"` 判它非法，
#    用 `query_params.get` 会静默取第一个；
#  - `_busy_response`：503 那个**手写体**（不含 `code`）＋ `Retry-After: 2`
#    原样只有一份；`FFMPEG_UNAVAILABLE_CODE` 是三条路对同一个部署问题共用的码；
#  - `VIDEO_CONTENT_TYPE_STATUSES`：成功两格（200/206）才盖 `video/mp4`
#    。
from server.routers.files_read import _query_value
from server.routers.media_files import (
    CACHE_CONTROL_VALUE,
    _serve_image_thumbnail,
    _serve_local_video_thumbnail,
    _serve_static_file,
    _stat_regular_file,
)
from server.routers.thumbnail import FFMPEG_UNAVAILABLE_CODE, _busy_response
from server.routers.video_stream import VIDEO_CONTENT_TYPE_STATUSES

logger = logging.getLogger(__name__)

router = APIRouter()

# 与全局 JSON 解析器默认上限同值——100KB
_BODY_LIMIT_BYTES = 100 * 1024
_EXPRESS_BODY_TOO_LARGE_MESSAGE = "request entity too large"
ENTITY_TYPES_JOINED = ", ".join(ENTITY_TYPES)
ENTITY_SORT_MODES_JOINED = ", ".join(ENTITY_SORT_MODES)
IMPORT_MODES_JOINED = ", ".join(IMPORT_MODES)

# `res.type("application/zip")`——`type()` 带 `/` 时原样当 Content-Type
EXPORT_CONTENT_TYPE = "application/zip"

# `utf8Filename.replace(/[^\x20-\x7e]+/g, "_")`——`+` 承重：
# 连续非可打印 ASCII 的**一整段**只换成一个 `_`
_NON_ASCII_PRINTABLE_RUN = re.compile(r"[^\x20-\x7e]+")
# `…replace(/_{2,}/g, "_")`
_ASCII_FALLBACK_UNDERSCORE_RUN = re.compile(r"_{2,}")

# ── 服务装配（懒建，挂在 app.state）──────────────────────────────


def _bundle_service_for_app(app: Any) -> AssetCenterBundleOps:
    """`AssetCenterBundleOps` 的装配（懒建，挂 `app.state`）。

    `app` 收宽成 `Any` 而不是 `FastAPI`：调用方有两条——路由层的 `Request`
    （`request.app`）与**建 app 那一段**（`server.app._build_group_executor` 要把
    资产中心交给引用服务）。两边必须是**同一份**实例（同一个库只能有一个 bundle），
    所以认的是 `app.state` 这一个挂点，不是 app 的类型。
    """
    service = getattr(app.state, "asset_center_bundle_service", None)
    if service is None:
        service = AssetCenterBundleOps()
        app.state.asset_center_bundle_service = service
    return service


def _bundle_service(request: Request) -> AssetCenterBundleOps:
    """路由层那一格：`request.app` 就是上面那个 `app`。"""
    return _bundle_service_for_app(request.app)


def _asset_center_service_for_app(app: Any) -> AssetCenter:
    """`AssetCenter` 的装配（懒建，挂 `app.state`）——见上面那条的两条调用方。"""
    service = getattr(app.state, "asset_center_service", None)
    if service is None:
        service = AssetCenter(_bundle_service_for_app(app))
        app.state.asset_center_service = service
    return service


def _asset_center_service(request: Request) -> AssetCenter:
    """路由层那一格：`request.app` 就是上面那个 `app`。"""
    return _asset_center_service_for_app(request.app)


def _canvas_service(request: Request) -> Any:
    """这个 app 上那**唯一**一个画布服务（`workspace_dir` == 工作区根）。

    与 `files_read._workspace_dir` / `video_playback._service` / `thumbnail._service`
    同一形状、同一理由（本仓的路由一律从 `app.state` 取同一个装配好的服务实例）。
    A 组三条的 ffmpeg 尾巴要用它的工作区根去取**同一个** `VideoStream`
    （见 `_serve_compatible_video`）。
    """
    return request.app.state.canvas_service


def _vault_adapter(request: Request) -> Any | None:
    """资产域服务（vault）的对应物——`canvas_service.vault`（best-effort
    富化用）；没有画布服务（纯测试 app）时缺席 = 富化跳过（与 @Optional 同样做法）。"""
    canvas_service = getattr(request.app.state, "canvas_service", None)
    return canvas_service.vault if canvas_service is not None else None


def _upload_service(request: Request) -> AssetCenterUpload:
    service = getattr(request.app.state, "asset_center_upload_service", None)
    if service is None:
        # workspacePath 是 appendAttachmentFromWorkspace（#9）的消费面：从画布
        # 服务的工作区根建 WorkspacePaths；没有画布服务/工作区根时缺席
        # （与 @Optional 同样做法——会抛 rebuild-hint Error → 500）
        canvas_service = getattr(request.app.state, "canvas_service", None)
        workspace_dir = (
            getattr(canvas_service, "workspace_dir", None)
            if canvas_service is not None
            else None
        )
        workspace_path_service = (
            WorkspacePaths(os.fspath(workspace_dir))
            if workspace_dir is not None
            else None
        )
        service = AssetCenterUpload(
            _bundle_service(request),
            _asset_center_service(request),
            assets=_vault_adapter(request),
            workspace_path=workspace_path_service,
        )
        request.app.state.asset_center_upload_service = service
    return service


def _canvas_drop_service(request: Request) -> AssetCenterCanvasDrop | None:
    """`AssetCenterCanvasDrop` 的装配。

    四个协作件（Canvas / FilesImportService / 资产域服务 /
    CanvasGroupService）经桥适配；**没有画布服务（纯测试 app）时缺席**——与
    @Optional 同样做法，会抛带重建提示的 Error → 500（deploy-time 错线要大声
    失败，不是静默降级）。
    """
    service = getattr(request.app.state, "asset_center_canvas_drop_service", None)
    if service is None:
        canvas_service = getattr(request.app.state, "canvas_service", None)
        if canvas_service is None:
            return None
        service = AssetCenterCanvasDrop(
            _asset_center_service(request),
            canvas=CanvasServiceBridge(canvas_service),
            files_import=FilesImportBridge(canvas_service),
            assets=VaultAssetsBridge(canvas_service.vault),
            canvas_group=CanvasGroupBridge(canvas_service),
        )
        request.app.state.asset_center_canvas_drop_service = service
    return service


def _suggestion_service(request: Request) -> AssetCenterSuggestion:
    """`AssetCenterSuggestion` 的装配：构造器
    `(bundleService, assetCenter)`——两个协作件都已存在，
    懒建并挂 `app.state`。"""
    service = getattr(request.app.state, "asset_center_suggestion_service", None)
    if service is None:
        service = AssetCenterSuggestion(
            _bundle_service(request), _asset_center_service(request)
        )
        request.app.state.asset_center_suggestion_service = service
    return service


def _zip_io_service(request: Request) -> AssetCenterZipIo:
    """`AssetCenterZipIo` 的装配：构造器
    `(bundleService, assetCenter, trashService?)`。

    第三个参数是可选的——本仓没有 Electron 主进程的
    废纸篓桥，**缺席时 overwrite 回落 `fs.rm`**
    就是为这条降级写的）。
    """
    service = getattr(request.app.state, "asset_center_zip_io_service", None)
    if service is None:
        service = AssetCenterZipIo(
            _bundle_service(request), _asset_center_service(request)
        )
        request.app.state.asset_center_zip_io_service = service
    return service


# ── 信封（AssetCenterExceptionFilter 的对应物）────────────────────


def _error_response(error: BaseException) -> JSONResponse:
    """filter：非 Http 异常记 warn 带栈；一律走信封。"""
    if not isinstance(error, (AssetCenterHttpError, ServiceUnavailableError)):
        logger.warning("unhandled error in asset-center: %s", error, exc_info=True)
    body = error_envelope.build_asset_center_error_body(error)
    return JSONResponse(status_code=body["httpStatus"], content=body)


def _dto_error_response(error: dto_validation.DtoValidationError) -> JSONResponse:
    """ValidationPipe 失败的信封：`BadRequestError({message: [...], error,
    statusCode})` 经 `buildAssetCenterErrorBody` 的数组拼接格。"""
    return _error_response(
        BadRequestError(
            {
                "statusCode": 400,
                "message": error.messages,
                "error": "Bad Request",
            }
        )
    )


# ── 控制器级 parse 三件────────────────────────


def parse_entity_type(raw: Any) -> str | None:
    if raw is None:
        return None
    if raw not in ENTITY_TYPES:
        raise BadRequestError(
            {
                "code": "invalid_request",
                "message": (
                    f'Unknown entity type "{raw}"; expected one of: {ENTITY_TYPES_JOINED}'
                ),
            }
        )
    return raw


def parse_limit(raw: Any) -> int | None:
    # 十进制整数解析：截断前缀、解析不成（NaN）时抛
    if raw is None:
        return None
    parsed = js_parse_int(raw)
    if parsed is None or parsed <= 0:
        raise BadRequestError(
            {"code": "invalid_request", "message": f"Invalid limit: {raw}"}
        )
    return parsed


def parse_entity_sort(raw: Any) -> str | None:
    if raw is None:
        return None
    if raw not in ENTITY_SORT_MODES:
        raise BadRequestError(
            {
                "code": "invalid_request",
                "message": (
                    f'Unknown sort mode "{raw}"; expected one of: {ENTITY_SORT_MODES_JOINED}'
                ),
            }
        )
    return raw


# ── 控制器处理器────


def controller_list_workspace_refs(
    service: AssetCenter, workspace: Any
) -> dict[str, Any]:
    """控制器处理器：列出工作区可引用实体。"""
    if not workspace:
        raise BadRequestError(
            {"code": "invalid_request", "message": "workspace query param is required"}
        )
    if not helpers.js_is_absolute_win32(workspace):
        raise BadRequestError(
            {"code": "invalid_request", "message": "workspace must be an absolute path"}
        )
    return {"refs": service.list_workspace_refs(workspace)}


def controller_list_entities(
    service: AssetCenter,
    type_raw: Any,
    q_raw: Any,
    limit_raw: Any,
    sort_raw: Any,
) -> dict[str, Any]:
    """控制器处理器：按条件列出实体。"""
    options: dict[str, Any] = {}
    parsed_type = parse_entity_type(type_raw)
    if parsed_type is not None:
        options["type"] = parsed_type
    if q_raw:
        options["q"] = q_raw
    parsed_limit = parse_limit(limit_raw)
    if parsed_limit is not None:
        options["limit"] = parsed_limit
    parsed_sort = parse_entity_sort(sort_raw)
    if parsed_sort is not None:
        options["sort"] = parsed_sort
    return {"entities": service.list_entities(options)}


def controller_get_library_status(service: AssetCenter) -> dict[str, bool]:
    """控制器处理器：返回库状态。"""
    return service.get_library_status()


def controller_create_entity(
    service: AssetCenter, body: dict[str, Any]
) -> dict[str, Any]:
    """控制器处理器：新建实体。"""
    if not body.get("type") or not body.get("name"):
        raise BadRequestError(
            {"code": "invalid_request", "message": "type and name are required"}
        )
    return {"entity": service.create_entity(body)}


def controller_get_entity(
    service: AssetCenter, entity_id: str, fields: Any
) -> dict[str, Any]:
    """控制器处理器：读取实体详情。"""
    if fields == "canvas":
        return {"entity": service.get_entity_canvas(entity_id)}
    return {"entity": service.get_entity(entity_id)}


def controller_update_entity(
    service: AssetCenter, entity_id: str, body: dict[str, Any]
) -> dict[str, Any]:
    """控制器处理器：更新实体元数据。"""
    return {"entity": service.update_entity(entity_id, body)}


def controller_serve_entity_cover(
    service: AssetCenter, entity_id: str, width_raw: Any
) -> dict[str, Any]:
    """控制器处理器：读取实体封面。

    `?w=` 分支（`width` 真值）由路由层用 Pillow 生成缩略图
    （`canvas.image_thumbnail_service`）。返回
    `{absPath, contentType, width}`，路由层据此组缩略图。
    """
    cover = service.get_entity_cover_blob(entity_id)
    parsed_width = js_parse_int(width_raw) if width_raw else None
    width = None if parsed_width is None else min(max(parsed_width, 1), 2048)
    return {"absPath": cover["absPath"], "contentType": cover["contentType"], "width": width}


def controller_search(
    service: AssetCenter, q_raw: Any, type_raw: Any, limit_raw: Any
) -> dict[str, Any]:
    """控制器处理器：搜索实体。"""
    if not q_raw:
        raise BadRequestError(
            {"code": "invalid_request", "message": "q is required"}
        )
    options: dict[str, Any] = {"q": q_raw}
    parsed_type = parse_entity_type(type_raw)
    if parsed_type is not None:
        options["type"] = parsed_type
    parsed_limit = parse_limit(limit_raw)
    if parsed_limit is not None:
        options["limit"] = parsed_limit
    return {"entities": service.search(options)}


def controller_create_entity_from_paths(
    upload_service: AssetCenterUpload, body: dict[str, Any]
) -> dict[str, Any]:
    """控制器处理器：从文件路径创建实体。"""
    return {"entity": upload_service.create_entity_from_paths(body)}


def controller_upload_blob(
    upload_service: AssetCenterUpload, file: Any, kind_override: Any
) -> dict[str, Any]:
    """控制器处理器：上传 blob。`file` 为 None = 上传解析器没收到文件（非
    multipart / 无文件字段）→ 400；否则直接回服务结果（**无信封**，POST 默认
    201）。"""
    if file is None:
        raise BadRequestError(
            {
                "code": "invalid_request",
                "message": (
                    'No file provided. Send multipart/form-data with a "file" field.'
                ),
            }
        )
    return upload_service.upload_blob(file, kind_override)


def controller_append_attachment_from_workspace(
    upload_service: AssetCenterUpload, entity_id: str, body: dict[str, Any]
) -> dict[str, Any]:
    """控制器处理器：从工作区追加附件。"""
    return {
        "attachment": upload_service.append_attachment_from_workspace(
            entity_id, body
        )
    }


def controller_get_attachment(
    service: AssetCenter, attachment_id: str
) -> dict[str, Any]:
    """控制器处理器：读取附件详情。"""
    return service.get_attachment_detail(attachment_id)


def controller_serve_attachment_blob(
    service: AssetCenter, attachment_id: str, width_raw: Any
) -> dict[str, Any]:
    """控制器处理器：读取附件内容。

    `width` 真值且 kind=video/image 时，路由层图片走 Pillow、
    视频走 ffmpeg 抽帧。返回 `{absPath, contentType, kind, width}`。
    其余格（无 `w` / `w` 无效 / 非 video/image kind）走 `sendFile`。
    """
    blob = service.get_attachment_blob(attachment_id)
    parsed_width = js_parse_int(width_raw) if width_raw else None
    width = None if parsed_width is None else min(max(parsed_width, 1), 2048)
    return {
        "absPath": blob["absPath"],
        "contentType": blob["contentType"],
        "kind": blob["kind"],
        "width": width,
    }


# ── A 组三条：播放 / 预览（D8）──────────────────────
#
# 三条共有一个尾巴 `serveCompatibleVideo`，两条共用一对头
# （`blobPath` 必填 ＋ `getUploadedBlob`）。★ 与媒体-3（`/api/asset/video-playback`）
# **唯一**的差别是尾巴的第三个实参 `cacheRoot = <assetCenterRoot>/.video-streams`
# ——那是全 bundle 唯一一个真传 `cacheRoot` 的调用点。
#
# ⚠️ 错误走 **asset-center 自己的信封**（三键，`UseFilters(AssetCenterExceptionFilter)`，
# ），**不是**仓库其他边界的 `{code, message}`。所以 404/400 这几格的码是
# `STATUS_TO_DEFAULT_CODE` 的缺省值（404 → `entity_not_found`、400 → `invalid_request`），
# 不是 media-3 那条自立的那一族（`FILE_NOT_FOUND` / `THUMBNAIL_*`）。这是照旧，
# 不是漏——同一异常在两条控制器上的出网体本就不同形。


def controller_serve_attachment_playback(
    service: AssetCenter, attachment_id: str
) -> dict[str, Any]:
    """控制器处理器：读取附件播放内容（`GET attachments/:aid/playback`）。

    三句照旧：取 blob → **kind 闸**→ 交给
    共用的尾巴。返回 `{absPath, rootPath}` —— 正是 `serveCompatibleVideo`
    的前两个实参。
    """
    blob = service.get_attachment_blob(attachment_id)
    if blob["kind"] != "video":
        raise BadRequestError(
            {"code": "invalid_request", "message": "Attachment is not a video"}
        )
    return {"absPath": blob["absPath"], "rootPath": blob["rootPath"]}


def controller_serve_uploaded_blob_playback(
    service: AssetCenter, blob_path_raw: Any
) -> dict[str, Any]:
    """控制器处理器：读取上传 blob 的播放内容（`GET blobs/playback`，三行装配）。

    与 `blobs/preview` 同两件（`blobPath` 必填 ＋ `getUploadedBlob`），
    与 `attachments/:aid/playback` 同尾巴。**无 `w`**。
    """
    if not blob_path_raw:
        # ⚠️ 判据是 **JS 的假值**：没给（→ `None`）、
        # 空串（`?blobPath=`）都算没给。
        raise BadRequestError("blobPath query parameter is required")
    return service.get_uploaded_blob(blob_path_raw)


def controller_serve_uploaded_blob_preview(
    service: AssetCenter, blob_path_raw: Any, width_raw: Any
) -> dict[str, Any]:
    """控制器处理器：读取上传 blob 的预览图（`GET blobs/preview`）。

    ★ **不判 kind**：图片 blob
    也会被按视频取帧——**照旧这一格**，别自作聪明加一道 kind 闸。
    ★ 顺序照旧：`blobPath` 必填 → 解析 `w` → `getUploadedBlob`。
    ★ `w` 用 `parse_blob_preview_width`（缺省 **512**）——**不是** `/api/thumbnail`
    那条的 `parse_thumbnail_width`（那条缺省是"原尺寸"）。
    """
    if not blob_path_raw:
        raise BadRequestError("blobPath query parameter is required")
    width = parse_blob_preview_width(width_raw)
    return {**service.get_uploaded_blob(blob_path_raw), "width": width}


def controller_lookup_attachment(
    service: AssetCenter, workspace_relative_path: Any
) -> dict[str, Any]:
    """控制器处理器：按工作区路径查找附件。恒 200 `{found}`——不匹配不是错误
    ）。"""
    if not workspace_relative_path:
        raise BadRequestError(
            {"code": "invalid_request", "message": "path query param required"}
        )
    result = service.lookup_attachment_by_materialized_path(
        workspace_relative_path
    )
    if result is None:
        return {"found": False}
    meta = result["attachment"].get("meta") or {}
    out: dict[str, Any] = {
        "found": True,
        "entityId": result["entityId"],
        "attachmentId": result["attachment"]["id"],
    }
    if meta.get("user_desc") is not None:
        out["user_desc"] = meta["user_desc"]
    if meta.get("prompt") is not None:
        out["prompt"] = meta["prompt"]
    return out


def controller_patch_attachment_prompt(
    service: AssetCenter, attachment_id: str, body: dict[str, Any]
) -> dict[str, Any]:
    """控制器处理器：更新附件提示词。"""
    return {
        "attachment": service.patch_attachment_prompt_if_empty(
            attachment_id, body["prompt"]
        )
    }


def controller_delete_entity_global(
    service: AssetCenter, entity_id: str
) -> dict[str, Any]:
    """控制器处理器：全局删除实体。"""
    return service.delete_entity_global(entity_id)


def controller_unmaterialize_from_workspace(
    service: AssetCenter, entity_id: str, workspace_path: Any
) -> dict[str, Any]:
    """控制器处理器：取消工作区物化。workspace 是 query 参数（DELETE
    约定无 body，）；绝对路径必填（相对路径会在
    大小写不敏感的系统上静默命中错误的 ref 行）。"""
    if not workspace_path:
        raise BadRequestError(
            {"code": "invalid_request", "message": "workspace query param is required"}
        )
    if not helpers.js_is_absolute_win32(workspace_path):
        raise BadRequestError(
            {"code": "invalid_request", "message": "workspace must be an absolute path"}
        )
    service.unmaterialize_from_workspace(entity_id, workspace_path)
    return {"ok": True}


def controller_materialize(
    service: AssetCenter, entity_id: str, body: dict[str, Any]
) -> dict[str, Any]:
    """控制器处理器：物化实体。"""
    if not body.get("workspacePath"):
        raise BadRequestError(
            {"code": "invalid_request", "message": "workspacePath is required"}
        )
    if not helpers.js_is_absolute_win32(body["workspacePath"]):
        raise BadRequestError(
            {
                "code": "invalid_request",
                "message": "workspacePath must be an absolute path",
            }
        )
    return service.materialize(entity_id, body["workspacePath"])


def controller_drop_to_canvas(
    drop_service: AssetCenterCanvasDrop,
    entity_id: str,
    body: dict[str, Any],
) -> dict[str, Any]:
    """控制器处理器：把实体拖入画布。`body.position` 是可选落点
    （缺省落原点）；`body.attachmentIds` 过滤附件子集。"""
    return drop_service.drop_entity_to_canvas(
        entity_id, body.get("position"), body.get("attachmentIds")
    )


def controller_create_suggestion(
    suggestion_service: AssetCenterSuggestion, body: dict[str, Any]
) -> dict[str, Any]:
    """控制器处理器：创建建议。

    控制器检查 `!body.suggested || !body.source`在 DTO 之后跑——
    正常路径不可达（DTO 把两种缺失都拦在 400），照旧不删（防御性分支）。"""
    if not body.get("suggested") or not body.get("source"):
        raise BadRequestError(
            {"code": "invalid_request", "message": "suggested, source are required"}
        )
    return {"suggestion": suggestion_service.create_suggestion(body)}


def controller_list_suggestions(
    suggestion_service: AssetCenterSuggestion, limit_raw: Any
) -> dict[str, Any]:
    """控制器处理器：列出建议。parseLimit复用
    实体面的同一 parse 三件之一。"""
    parsed_limit = parse_limit(limit_raw)
    return {
        "suggestions": suggestion_service.list_pending_suggestions(parsed_limit)
    }


def controller_approve_suggestion(
    suggestion_service: AssetCenterSuggestion,
    suggestion_id: str,
    body: dict[str, Any],
) -> dict[str, Any]:
    """控制器处理器：采纳建议。服务结果**直接**出网（`{entity,
    suggestion}`，无信封包裹——既定出网形状）。"""
    return suggestion_service.approve_suggestion(suggestion_id, body)


def controller_reject_suggestion(
    suggestion_service: AssetCenterSuggestion, suggestion_id: str
) -> dict[str, Any]:
    """控制器处理器：拒绝建议。"""
    return {"suggestion": suggestion_service.reject_suggestion(suggestion_id)}


def _content_disposition(filename: str) -> str:
    """生成 Content-Disposition 表头：ASCII 兜底名 + RFC 5987 的 `filename*`。

    ⚠️ 兜底名**不过滤 `"`**（只把 `\\x20-\\x7e` 之外的段落换成 `_`）——
    实体名带引号时表头就是这个形状，**照旧**（连坏一起）。
    """
    ascii_fallback = _ASCII_FALLBACK_UNDERSCORE_RUN.sub(
        "_", _NON_ASCII_PRINTABLE_RUN.sub("_", filename)
    )
    return (
        f'attachment; filename="{ascii_fallback}"; '
        f"filename*=UTF-8''{repo._encode_uri_component(filename)}"
    )


def controller_export_entity(
    zip_io: AssetCenterZipIo, entity_id: str
) -> dict[str, Any]:
    """控制器处理器：导出单个实体。返回
    `{zipBuffer, filename, contentDisposition}`，路由层据此组 Response。"""
    result = zip_io.export_entity(entity_id)
    return {
        "zipBuffer": result["zipBuffer"],
        "filename": result["filename"],
        "contentDisposition": _content_disposition(result["filename"]),
    }


def parse_entity_ids(raw: Any) -> list[str]:
    """解析逗号分隔的实体 id（JS trim 语义：去空白并丢弃空段）。

    `??` 只挡 None（空串照切，切出来是空段再被丢掉）；`trim_text` 的空白集
    与 `str.strip` 不同（见 `canvas.value_semantics.trim_text`）。
    """
    source = raw if raw is not None else ""
    return [
        segment
        for segment in (trim_text(part) for part in source.split(","))
        if len(segment) > 0
    ]


def controller_export_entities_batch(
    zip_io: AssetCenterZipIo, ids_raw: Any
) -> dict[str, Any]:
    """控制器处理器：批量导出实体。

    `ids` 是**逗号串**（ 的 Why：让渲染端的下载路径与单导出
    完全一致——一次合成 `<a href>` 导航，不走 fetch+blob）。
    """
    result = zip_io.export_entities_batch(parse_entity_ids(ids_raw))
    return {
        "zipBuffer": result["zipBuffer"],
        "filename": result["filename"],
        "contentDisposition": _content_disposition(result["filename"]),
    }


def parse_import_mode(raw: Any) -> str | None:
    """`parseImportMode`：白名单外**抛 400**，缺席回 None
    （= JS `undefined`，服务层默认参数再翻成 `create-new`）。"""
    if raw is None:
        return None
    if raw in IMPORT_MODES:
        return raw
    raise BadRequestError(
        {
            "code": "invalid_request",
            "message": (
                f'Unknown import mode "{raw}"; expected one of: '
                f"{IMPORT_MODES_JOINED}"
            ),
        }
    )


def controller_import_entity(
    zip_io: AssetCenterZipIo, file: Any, mode_raw: Any
) -> dict[str, Any]:
    """控制器处理器：导入实体。`{entity, warnings}`（**无信封**）。

    Why tmp 文件在 `finally` 里清：服务抛错时也要清，
    否则一次被拒的导入会在临时目录漏下一个 200MB 的 ZIP。
    """
    if file is None:
        raise BadRequestError(
            {
                "code": "invalid_request",
                "message": (
                    'No file provided. Send multipart/form-data with a "file" '
                    "field (the export ZIP)."
                ),
            }
        )
    parsed_mode = parse_import_mode(mode_raw)
    try:
        with open(file.path, "rb") as handle:
            buffer = handle.read()
        return zip_io.import_entity(buffer, parsed_mode)
    finally:
        try:
            os.unlink(file.path)
        except OSError as error:
            if _js_errno_code(error) != "ENOENT":
                logger.warning(
                    "importEntity: failed to clean up tmp file %s: %s",
                    file.path,
                    error,
                )


# ── body 读取（express json() 100KB 口径）────────────────────────

# strict 的首字符判定：就地用 `raw.lstrip(b" \t\n\r")` 取首字节——
# 只跳过 `\x20` `\x09` `\x0a` `\x0d` 四种空白，`\x0b`/`\x0c` 同样判违规。
# `JSON_SYNTAX_CHAR`：`createStrictSyntaxError` 拿它当占位符
_JSON_SYNTAX_PLACEHOLDER = "#"
# `JSON.parse(partial)` 必然抛（partial 里是 `#` 串），这一句够不到；
# 照旧它当兜底，不另立一句新文案。
_STRICT_VIOLATION_FALLBACK = "strict violation"


def _strict_violation_message(raw: bytes) -> str:
    """`createStrictSyntaxError`的等价物：**同一算法**，取本引擎的文案。

    Why 原样复现这一步：strict 检查发生在**路由与 DTO 校验之前**，
    所以收到 `null` / `5` / `"x"` 这类原语 body 时，DTO 那一层
    根本没跑到——`message` 不是 DTO 必填错，而是这一句引擎语法错。引擎的语法错文案
    （`Unexpected token '5', "5" is not valid JSON`）**里面带着用户正文**；
    引擎文案不可复现（同一判据），于是这里走**同一算法**（把正文从首个
    非空白字符起整段换成 `#` 再解析一次）、取 CPython 的 json 文案——与同一层的
    「解析失败」那支同一条判据（引擎文案 → CPython 文案）。

    Why 替换那一半没照做：随后那一步是把占位符换回真实正文
    （引擎文案会引用正文片段）。CPython 的 json
    文案不引用正文、也含不下 `#`，抄过来是一句永不生效的代码，而且一旦生效就是把
    用户输入回显进错误消息。
    """
    text = raw.decode("utf-8", "replace")
    stripped = raw.lstrip(b" \t\n\r")
    # 首个非空白字节按单字节解码后回正文里定位（字符索引）：
    # ASCII 首字节就是它自己，起算点等于前导空白的字符数；
    # 多字节序列的首字节单独解码是一个替换符，正文里没有它时定位不到（-1）。
    first = stripped[:1].decode("utf-8", "replace") if stripped else None
    index = text.find(first) if first is not None else -1
    if index != -1:
        partial = text[:index] + _JSON_SYNTAX_PLACEHOLDER * (len(text) - index)
    else:
        # 没有非空白字节（空 body / 全空白）或首字节在正文里定位不到 ⇒ partial 是空串
        partial = ""
    try:
        json.loads(partial)
    except (ValueError, RecursionError) as error:
        return str(error)
    return _STRICT_VIOLATION_FALLBACK


async def _read_body(request: Request) -> Any:
    """express `json()`（默认 100KB limit）的解析面：空 body → `{}`；超限 → 413
    信封；strict 违规 / 解析失败 → 400 信封（message 都取本引擎文案，◐）。

    三项的**次序照 JSON 请求体解析器**：空 → strict → 解析。
    次序不是风格问题：`null` / `5` / `"x"` 这类**合法 JSON 的原语**要落在 strict
    那一支（落在解析支就永远不报——CPython 解析它们不会失败）。
    """
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        chunks.append(chunk)
        size += len(chunk)
        if size > _BODY_LIMIT_BYTES:
            # 体超限 → 413 信封 {file_too_large, ..., 413}（STATUS_TO_DEFAULT_CODE）
            return _error_response(
                PayloadTooLargeError(_EXPRESS_BODY_TOO_LARGE_MESSAGE)
            )
    raw = b"".join(chunks)
    if not raw:
        return {}
    stripped = raw.lstrip(b" \t\n\r")
    if stripped[:1] not in (b"{", b"["):
        return _error_response(BadRequestError(_strict_violation_message(raw)))
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError) as error:
        return _error_response(BadRequestError(str(error)))
    # `{` / `[` 开头 + 解析成功 ⇒ 只可能是 dict / list（JSON 文法的顶层形状），
    # 所以也没有第三个分支——不另立一条防御分支。
    return payload


def _is_response(value: Any) -> bool:
    return isinstance(value, JSONResponse)


def _validate_body(
    body: Any, validator: Any
) -> dict[str, Any] | JSONResponse:
    try:
        return validator(body)
    except dto_validation.DtoValidationError as error:
        return _dto_error_response(error)


# ── 路由（装饰器位置见各 docstring）──────────────────────────────


@router.get("/api/asset-center/workspace-refs")
async def list_workspace_refs(request: Request) -> Any:
    """`GET workspace-refs`。"""
    try:
        return controller_list_workspace_refs(
            _asset_center_service(request), request.query_params.get("workspace")
        )
    except BaseException as error:  # noqa: BLE001 —— filter 的 Catch() 抓一切
        return _error_response(error)


@router.get("/api/asset-center/entities")
async def list_entities(request: Request) -> Any:
    """`GET entities`。"""
    try:
        return controller_list_entities(
            _asset_center_service(request),
            request.query_params.get("type"),
            request.query_params.get("q"),
            request.query_params.get("limit"),
            request.query_params.get("sort"),
        )
    except BaseException as error:  # noqa: BLE001
        return _error_response(error)


@router.get("/api/asset-center/library-status")
async def get_library_status(request: Request) -> Any:
    """`GET library-status`。"""
    try:
        return controller_get_library_status(_asset_center_service(request))
    except BaseException as error:  # noqa: BLE001
        return _error_response(error)


@router.post("/api/asset-center/entities", status_code=201)
async def create_entity(request: Request) -> Any:
    """`POST entities`。POST 默认 201。"""
    try:
        body = await _read_body(request)
        if _is_response(body):
            return body
        validated = _validate_body(body, dto_validation.validate_create_entity_dto)
        if _is_response(validated):
            return validated
        return controller_create_entity(_asset_center_service(request), validated)
    except BaseException as error:  # noqa: BLE001
        return _error_response(error)


@router.get("/api/asset-center/entities/{entity_id}")
async def get_entity(request: Request, entity_id: str) -> Any:
    """`GET entities/:eid`。"""
    try:
        return controller_get_entity(
            _asset_center_service(request),
            entity_id,
            request.query_params.get("fields"),
        )
    except BaseException as error:  # noqa: BLE001
        return _error_response(error)


@router.patch("/api/asset-center/entities/{entity_id}")
async def update_entity(request: Request, entity_id: str) -> Any:
    """`PATCH entities/:eid`。"""
    try:
        body = await _read_body(request)
        if _is_response(body):
            return body
        validated = _validate_body(body, dto_validation.validate_update_entity_dto)
        if _is_response(validated):
            return validated
        return controller_update_entity(_asset_center_service(request), entity_id, validated)
    except BaseException as error:  # noqa: BLE001
        return _error_response(error)


@router.get("/api/asset-center/entities/{entity_id}/cover")
async def serve_entity_cover(request: Request, entity_id: str) -> Any:
    """`GET entities/:eid/cover`。"""
    try:
        cover = controller_serve_entity_cover(
            _asset_center_service(request),
            entity_id,
            request.query_params.get("w"),
        )
        if cover["width"]:
            # 缩略图链（Pillow）：生成缩略图并走缩略图缓存；
            # 失败/不放大回原图（helper 里记 warning）。
            response = await _serve_image_thumbnail(
                request,
                cover["absPath"],
                cover["width"],
                local_image_thumbnail_dir(),
            )
            if response is not None:
                return response
        return FileResponse(
            cover["absPath"],
            media_type=cover["contentType"],
            headers={"Cache-Control": CACHE_CONTROL_VALUE},
        )
    except BaseException as error:  # noqa: BLE001
        return _error_response(error)


@router.get("/api/asset-center/search")
async def search(request: Request) -> Any:
    """`GET search`。"""
    try:
        return controller_search(
            _asset_center_service(request),
            request.query_params.get("q"),
            request.query_params.get("type"),
            request.query_params.get("limit"),
        )
    except BaseException as error:  # noqa: BLE001
        return _error_response(error)


@router.post("/api/asset-center/entities-from-paths", status_code=201)
async def create_entity_from_paths(request: Request) -> Any:
    """`POST entities-from-paths`。POST 默认 201。"""
    try:
        body = await _read_body(request)
        if _is_response(body):
            return body
        validated = _validate_body(body, dto_validation.validate_entity_from_paths_dto)
        if _is_response(validated):
            return validated
        return controller_create_entity_from_paths(_upload_service(request), validated)
    except BaseException as error:  # noqa: BLE001
        return _error_response(error)


@router.post("/api/asset-center/blobs", status_code=201)
async def upload_blob(request: Request) -> Any:
    """`POST blobs`。POST 默认 201。

    multipart 由上传解析器先跑（`multipart_upload.parse_multipart_upload`）——
    错误按本产品上传错误映射成异常族，再走控制器级 filter 信封；开关表外的
    上传错误原样漏过 → 500 internal_error。
    """
    try:
        outcome = await multipart_upload.parse_multipart_upload(
            request.headers.get("content-type"),
            (
                request.headers.get("transfer-encoding") is not None
                or request.headers.get("content-length") is not None
            ),
            request.stream(),
        )
        if outcome.error is not None:
            raise multipart_upload.upload_error_to_exception(outcome.error)
        return controller_upload_blob(
            _upload_service(request),
            outcome.file,
            request.query_params.get("kind"),
        )
    except BaseException as error:  # noqa: BLE001
        return _error_response(error)


@router.post(
    "/api/asset-center/entities/{entity_id}/attachments-from-workspace",
    status_code=201,
)
async def append_attachment_from_workspace(request: Request, entity_id: str) -> Any:
    """`POST entities/:eid/attachments-from-workspace`。
    POST 默认 201。"""
    try:
        body = await _read_body(request)
        if _is_response(body):
            return body
        validated = _validate_body(
            body, dto_validation.validate_append_attachment_from_workspace_dto
        )
        if _is_response(validated):
            return validated
        return controller_append_attachment_from_workspace(
            _upload_service(request), entity_id, validated
        )
    except BaseException as error:  # noqa: BLE001
        return _error_response(error)


@router.get("/api/asset-center/attachments/{attachment_id}")
async def get_attachment(request: Request, attachment_id: str) -> Any:
    """`GET attachments/:aid`。"""
    try:
        return controller_get_attachment(
            _asset_center_service(request), attachment_id
        )
    except BaseException as error:  # noqa: BLE001
        return _error_response(error)


@router.get("/api/asset-center/attachments/{attachment_id}/blob")
async def serve_attachment_blob(request: Request, attachment_id: str) -> Any:
    """`GET attachments/:aid/blob`。"""
    try:
        blob = controller_serve_attachment_blob(
            _asset_center_service(request),
            attachment_id,
            request.query_params.get("w"),
        )
        if blob["width"] and blob["kind"] == "image":
            # 图片缩略图：绝对路径，缓存落 OS 临时目录。
            response = await _serve_image_thumbnail(
                request,
                blob["absPath"],
                blob["width"],
                local_image_thumbnail_dir(),
            )
            if response is not None:
                return response
        elif blob["width"] and blob["kind"] == "video":
            # 视频缩略图：ffmpeg 抽帧，缓存落 OS 临时目录。
            response = await _serve_local_video_thumbnail(
                request,
                _canvas_service(request).workspace_dir,
                blob["absPath"],
                blob["width"],
            )
            if response is not None:
                return response
        return FileResponse(
            blob["absPath"],
            media_type=blob["contentType"],
            headers={"Cache-Control": CACHE_CONTROL_VALUE},
        )
    except BaseException as error:  # noqa: BLE001
        return _error_response(error)


# ── A 组三条的尾巴与路由（D8）──────────────────────


async def _serve_compatible_video(
    request: Request, source_path: str, asset_center_root: str, max_height_raw: Any
) -> Response:
    """`serveCompatibleVideo(sourcePath, assetCenterRoot, maxHeightStr, res)`。

    五句照旧：解析 `maxHeight` → `getVideoPlaybackForAbsolutePath(src, maxHeight,
    join(root, ".video-streams"))` → 出网 → `ThumbnailBusyException` 翻 503 手写体
    （`Retry-After: 2`）→ 其余**原样上抛**（对应写法是 `throw err`，落到上游异常过滤器
    出 asset-center 信封）。

    ★ **`cacheRoot` 是全 bundle 唯一的真入口那一格**：媒体-3 传
    `void 0`、媒体-2 不传——A 组这两条是它的主人。
    ★ `maxHeight` 的语义与媒体-3 那条**逐句同形**（缺省 1080、夹取 `[144,1080]`、
    `parseInt` 得 NaN 也回 1080），复用那边的 `parse_playback_max_height`（已逐格核过）。
    """
    max_height = parse_playback_max_height(max_height_raw)
    # 文件域服务是**同一个**实例（一个进程一个实例）：这里必须与
    # 媒体-2/3 落到同一个 `VideoStream`（同一个工作区 = 同一道作业门 +
    # 同一张去重表）。传资产中心根就会另起一道门——并发上限悄悄翻倍。
    workspace = Path(str(_canvas_service(request).workspace_dir))
    cache_root = Path(asset_center_root) / VIDEO_STREAM_CACHE_DIR_NAME
    try:
        playback_path = await get_video_stream_service(
            workspace
        ).get_video_playback_for_absolute_path(
            source_path, max_height, cache_root=cache_root
        )
    except ThumbnailBusyError as error:
        # ：控制器**手写**的 503 体（不含 `code`）＋ `Retry-After: 2`。
        logger.warning("asset-center playback job gate is busy: %s", error)
        return _busy_response(str(error))
    except VideoStreamSourceNotFoundError as error:
        #  的 `NotFoundError("File not found")`：经 asset-center 信封
        # ⇒ 404 的**缺省码** `entity_not_found`（不是 media-3 那条自立的
        # `FILE_NOT_FOUND`——同一个上游异常在两条控制器上产物不同形）。
        logger.warning("asset-center playback source vanished: %s", source_path)
        raise NotFoundError(str(error)) from error
    except VideoStreamUnsupportedTypeError as error:
        # 句子说的是 "video stream"——这条路由的既有说法就是
        # 这么说的（`getVideoPlaybackForAbsolutePath` 里那句话）。
        # **照旧，不"顺手改对"**。
        raise BadRequestError(str(error)) from error
    except VideoStreamGenerationFailedError as error:
        raise NotFoundError(str(error)) from error
    except (FfmpegNotConfiguredError, FfmpegNotFoundError) as error:
        # 我们新增的状态（"没配"这一格）：响亮地报 + 文案里带着怎么配（规矩 #7）。
        # 用「assets-center 三键信封 + `FFMPEG_UNAVAILABLE` 这个跨三条路共用的码」
        # ——信封是本控制器的（照旧），码是我们补的（已记录）。
        logger.error("asset-center playback cannot run: %s", error)
        raise AssetCenterHttpError(
            {"code": FFMPEG_UNAVAILABLE_CODE, "message": str(error)}, 500
        ) from error

    stat_result = _stat_regular_file(playback_path)
    if stat_result is None:
        # 到不了：服务层返回的要么是刚生成的、要么是命中的、要么 direct 的源文件。
        # 到了就是竞态（有人清了缓存目录，或源文件在 stat 之后被删）——按"文件不在"
        # 回（与另外两条路同一处置），**不**静默 500。
        logger.warning("asset-center playback vanished before serving: %s", playback_path)
        raise NotFoundError(str(VideoStreamSourceNotFoundError()))

    response = _serve_static_file(request, playback_path, stat_result)
    if response.status_code in VIDEO_CONTENT_TYPE_STATUSES:
        # `res.type("video/mp4")`**只在成功那两格**留在出网上：
        # 412/416 走 `send.error` → 上游过滤器把 CT 改成 `application/json`；
        # 304 那格显式摘掉。
        response.headers["content-type"] = VIDEO_STREAM_CONTENT_TYPE
    return response


@router.get("/api/asset-center/attachments/{attachment_id}/playback")
@router.head(
    "/api/asset-center/attachments/{attachment_id}/playback",
    include_in_schema=False,
)
async def serve_attachment_playback(request: Request, attachment_id: str) -> Any:
    """`GET|HEAD attachments/:aid/playback`。

    Why GET/HEAD 拆成两个装饰器：与 `media_files.py`/`thumbnail.py`/`video_playback.py`
    同一条理由（FastAPI 的 `generate_unique_id` 取 `methods[0]`，多方法会撞
    operation_id）。HEAD 是既有行为的一部分：路由族有 HEAD→GET 回退
    让同一处理链服务 HEAD——播放器**就是**先用 HEAD 探长度的。
    """
    try:
        blob = controller_serve_attachment_playback(
            _asset_center_service(request), attachment_id
        )
        return await _serve_compatible_video(
            request,
            blob["absPath"],
            blob["rootPath"],
            _query_value(request, "maxHeight"),
        )
    except BaseException as error:  # noqa: BLE001 —— filter 的 Catch() 抓一切
        return _error_response(error)


@router.get("/api/asset-center/blobs/preview")
@router.head("/api/asset-center/blobs/preview", include_in_schema=False)
async def serve_uploaded_blob_preview(request: Request) -> Any:
    """`GET|HEAD blobs/preview`。

    出网是 `sendThumbnailCacheFile(files, res, thumbPath, {contentType:"image/jpeg"})`
    ⇒ `res.type("image/jpeg")` ＋ `res.sendFile`：
    出网形状与 `/api/thumbnail` 那条**同源**（`thumbnail.py` 的那两句原样搬），
    2048 那道宽度上限也是它在管。
    """
    try:
        blob = controller_serve_uploaded_blob_preview(
            _asset_center_service(request),
            _query_value(request, "blobPath"),
            _query_value(request, "w"),
        )
        try:
            thumb_path = await get_thumbnail_service(
                Path(str(_canvas_service(request).workspace_dir))
            ).get_local_video_thumbnail(blob["absPath"], blob["width"])
        except ThumbnailBusyError as error:
            # ：手写体 ＋ `Retry-After: 2`（与上一条尾巴同源）。
            logger.warning("asset-center preview job gate is busy: %s", error)
            return _busy_response(str(error))
        except ThumbnailWidthOutOfRangeError as error:
            # 协调器那道闸——**不是**控制器那道 `[1,2048]`。
            raise BadRequestError(str(error)) from error
        except ThumbnailGenerationFailedError as error:
            raise NotFoundError(str(error)) from error
        except (FfmpegNotConfiguredError, FfmpegNotFoundError) as error:
            logger.error("asset-center preview cannot run: %s", error)
            raise AssetCenterHttpError(
                {"code": FFMPEG_UNAVAILABLE_CODE, "message": str(error)}, 500
            ) from error

        stat_result = _stat_regular_file(thumb_path)
        if stat_result is None:
            # 到不了：命中或刚生成的。到了就是竞态——按"生成不出来"回，不静默 500。
            logger.warning("asset-center preview vanished before serving: %s", thumb_path)
            raise NotFoundError(str(ThumbnailGenerationFailedError()))

        response = _serve_static_file(request, thumb_path, stat_result)
        if response.status_code != 304:
            # 与 `thumbnail.py` 同一处置：`res.type("image/jpeg")` 全程保留，
            # **304 那格显式摘掉**。
            response.headers["content-type"] = THUMBNAIL_CONTENT_TYPE
        return response
    except BaseException as error:  # noqa: BLE001
        return _error_response(error)


@router.get("/api/asset-center/blobs/playback")
@router.head("/api/asset-center/blobs/playback", include_in_schema=False)
async def serve_uploaded_blob_playback(request: Request) -> Any:
    """`GET|HEAD blobs/playback`。

    与 `attachments/:aid/playback` **同一个尾巴**（同一个 `serveCompatibleVideo`），
    只差"身份怎么解出来"：这条从查询串拿 `blobPath` 去盘上找，那条从路径参数
    拿 `aid` 去库里查。
    """
    try:
        blob = controller_serve_uploaded_blob_playback(
            _asset_center_service(request), _query_value(request, "blobPath")
        )
        return await _serve_compatible_video(
            request,
            blob["absPath"],
            blob["rootPath"],
            _query_value(request, "maxHeight"),
        )
    except BaseException as error:  # noqa: BLE001
        return _error_response(error)


@router.get("/api/asset-center/lookup-attachment")
async def lookup_attachment(request: Request) -> Any:
    """`GET lookup-attachment`。"""
    try:
        return controller_lookup_attachment(
            _asset_center_service(request), request.query_params.get("path")
        )
    except BaseException as error:  # noqa: BLE001
        return _error_response(error)


@router.patch("/api/asset-center/attachments/{attachment_id}/prompt")
async def patch_attachment_prompt(request: Request, attachment_id: str) -> Any:
    """`PATCH attachments/:aid/prompt`。"""
    try:
        body = await _read_body(request)
        if _is_response(body):
            return body
        validated = _validate_body(body, dto_validation.validate_patch_attachment_prompt_dto)
        if _is_response(validated):
            return validated
        return controller_patch_attachment_prompt(
            _asset_center_service(request), attachment_id, validated
        )
    except BaseException as error:  # noqa: BLE001
        return _error_response(error)


@router.delete("/api/asset-center/entities/{entity_id}")
async def delete_entity_global(request: Request, entity_id: str) -> Any:
    """`DELETE entities/:eid`。"""
    try:
        return controller_delete_entity_global(
            _asset_center_service(request), entity_id
        )
    except BaseException as error:  # noqa: BLE001
        return _error_response(error)


@router.delete("/api/asset-center/entities/{entity_id}/materialize")
async def unmaterialize_from_workspace(request: Request, entity_id: str) -> Any:
    """`DELETE entities/:eid/materialize`。"""
    try:
        return controller_unmaterialize_from_workspace(
            _asset_center_service(request),
            entity_id,
            request.query_params.get("workspace"),
        )
    except BaseException as error:  # noqa: BLE001
        return _error_response(error)


@router.post("/api/asset-center/entities/{entity_id}/materialize", status_code=201)
async def materialize(request: Request, entity_id: str) -> Any:
    """`POST entities/:eid/materialize`。
    POST 默认 201。"""
    try:
        body = await _read_body(request)
        if _is_response(body):
            return body
        validated = _validate_body(body, dto_validation.validate_materialize_dto)
        if _is_response(validated):
            return validated
        return controller_materialize(
            _asset_center_service(request), entity_id, validated
        )
    except BaseException as error:  # noqa: BLE001
        return _error_response(error)


@router.post(
    "/api/asset-center/entities/{entity_id}/drop-to-canvas", status_code=201
)
async def drop_to_canvas(request: Request, entity_id: str) -> Any:
    """`POST entities/:eid/drop-to-canvas`。
    POST 默认 201。"""
    try:
        body = await _read_body(request)
        if _is_response(body):
            return body
        validated = _validate_body(body, dto_validation.validate_drop_to_canvas_dto)
        if _is_response(validated):
            return validated
        return await controller_drop_to_canvas(
            _canvas_drop_service(request), entity_id, validated
        )
    except BaseException as error:  # noqa: BLE001
        return _error_response(error)


@router.post("/api/asset-center/suggestions", status_code=201)
async def create_suggestion(request: Request) -> Any:
    """`POST suggestions`。POST 默认 201。"""
    try:
        body = await _read_body(request)
        if _is_response(body):
            return body
        validated = _validate_body(body, dto_validation.validate_create_suggestion_dto)
        if _is_response(validated):
            return validated
        return controller_create_suggestion(_suggestion_service(request), validated)
    except BaseException as error:  # noqa: BLE001
        return _error_response(error)


@router.get("/api/asset-center/suggestions")
async def list_suggestions(request: Request) -> Any:
    """`GET suggestions`。"""
    try:
        return controller_list_suggestions(
            _suggestion_service(request), request.query_params.get("limit")
        )
    except BaseException as error:  # noqa: BLE001
        return _error_response(error)


@router.post("/api/asset-center/suggestions/{suggestion_id}/approve", status_code=201)
async def approve_suggestion(request: Request, suggestion_id: str) -> Any:
    """`POST suggestions/:sid/approve`。
    POST 默认 201。"""
    try:
        body = await _read_body(request)
        if _is_response(body):
            return body
        validated = _validate_body(body, dto_validation.validate_approve_suggestion_dto)
        if _is_response(validated):
            return validated
        return controller_approve_suggestion(
            _suggestion_service(request), suggestion_id, validated
        )
    except BaseException as error:  # noqa: BLE001
        return _error_response(error)


@router.post("/api/asset-center/suggestions/{suggestion_id}/reject", status_code=201)
async def reject_suggestion(request: Request, suggestion_id: str) -> Any:
    """`POST suggestions/:sid/reject`。
    POST 默认 201。"""
    try:
        body = await _read_body(request)
        if _is_response(body):
            return body
        return controller_reject_suggestion(
            _suggestion_service(request), suggestion_id
        )
    except BaseException as error:  # noqa: BLE001
        return _error_response(error)


@router.get("/api/asset-center/entities/{entity_id}/export")
async def export_entity(request: Request, entity_id: str) -> Any:
    """`GET entities/:eid/export`。默认状态码 200。

    **响应不是 JSON 而是 ZIP 字节流**（Media-Type `application/zip` +
    `Content-Disposition`）——与上面那些 `{"entity": …}` 形状不同，
    别按 JSON 去读它。
    """
    try:
        result = controller_export_entity(_zip_io_service(request), entity_id)
        return Response(
            content=result["zipBuffer"],
            media_type=EXPORT_CONTENT_TYPE,
            headers={"Content-Disposition": result["contentDisposition"]},
        )
    except BaseException as error:  # noqa: BLE001
        return _error_response(error)


@router.get("/api/asset-center/entities-export")
async def export_entities_batch(request: Request) -> Any:
    """`GET entities-export`。默认状态码 200。

    `ids` 是逗号串（缺省 = 空选择 → 服务层 400 `entityIds must be a
    non-empty array`）。响应同样是 ZIP 字节流。
    """
    try:
        result = controller_export_entities_batch(
            _zip_io_service(request), request.query_params.get("ids")
        )
        return Response(
            content=result["zipBuffer"],
            media_type=EXPORT_CONTENT_TYPE,
            headers={"Content-Disposition": result["contentDisposition"]},
        )
    except BaseException as error:  # noqa: BLE001
        return _error_response(error)


@router.post("/api/asset-center/import", status_code=201)
async def import_entity(request: Request) -> Any:
    """`POST import`。POST 默认 201。

    multipart 由 `multipart_upload.parse_multipart_upload` 先跑（与 `POST blobs`
    同一条解析链，单文件字段 `file`、文件上限 200MB 同值）；错误按本产品上传
    错误映射成异常族，再走控制器级 filter 信封；开关表外的上传错误原样漏过
    → 500 internal_error。
    """
    try:
        outcome = await multipart_upload.parse_multipart_upload(
            request.headers.get("content-type"),
            (
                request.headers.get("transfer-encoding") is not None
                or request.headers.get("content-length") is not None
            ),
            request.stream(),
        )
        if outcome.error is not None:
            raise multipart_upload.upload_error_to_exception(outcome.error)
        # Why 挪线程：导入要整份读 ZIP（上限 200MB）并落库，全是同步盘调用；
        # 本路由是 async，直跑在事件循环线程会让其他请求整段卡住。
        # `to_thread` 原样传播异常 ⇒ 下面 `except BaseException` 的映射不变。
        return await asyncio.to_thread(
            controller_import_entity,
            _zip_io_service(request),
            outcome.file,
            request.query_params.get("mode"),
        )
    except BaseException as error:  # noqa: BLE001
        return _error_response(error)
