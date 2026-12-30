r"""M10-c · 杂项 —— 三条路由（`i18n/lang` / `media/heic-preview` / `web-media/yt-dlp`）。

| 路由 | 状态码 | 前缀 |
|---|---|---|
| `POST /api/i18n/lang` | **200** | 无 |
| `POST /api/media/heic-preview` | **201** | `/api/media` |
| `POST /api/web-media/yt-dlp` | **201** | `/api/web-media` |

**两条 201 不是笔误**：`i18n` 那条显式声明 200，另两条按 POST 的 201 约定走。
heic-preview 那条直接写出响应体，已设好的状态码不会被改写 ⇒ 线上是 201。

## 三条的 body 口径各不相同

| 路由 | body 解析 | 本文件 |
|---|---|---|
| `i18n/lang` | 应用级 JSON parser（100KB + strict） | 借 `server/routers/assets.py` 的 `_read_body_within_text_asset_limit` + `server/routers/asset_tags.py` 的 `_decode_body` |
| `web-media/yt-dlp` | 同上 | 同上 |
| `media/heic-preview` | raw parser（任意 content-type，64MB） | 本文件的 `_read_body_within_heic_limit`（**逐块累计**） |

★ **后两条的 body 不挂 DTO 闸**——与 `M10-b` 的心跳（9 字段 DTO 闸）**相反**。
别把闸加进来。

## 错误体是**本边界约定**

400/500 统一为 `{code, message}`（`server/http_errors.py` 的 `error_response` 同一形状）；
body 不是 JSON 对象/数组那一格只有 `code`（见 `_invalid_json`）。本文件照办。

## 接线（由 `app.py` 统一 include——本模块不自行挂载）

```python
from server.routers.misc_ops import router as misc_ops_router
app.include_router(misc_ops_router)
```

★ **`yt-dlp` 那一条会建目录**（`<workspace>/.stardust/tmp/yt-dlp-<pid>-<ms>`）：
接线用例**别拿真 workspace 打它**——要么只核路由表，要么用 tmp 根。
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from canvas.misc_ops import (
    EMPTY_FILE_MESSAGE,
    HEIC_PREVIEW_MEDIA_TYPE,
    HEIC_PREVIEW_PATH,
    HEIC_PREVIEW_STATUS_CODE,
    I18N_LANG_PATH,
    I18N_LANG_STATUS_CODE,
    ONLY_HEIC_MESSAGE,
    WEB_MEDIA_PATH,
    WEB_MEDIA_STATUS_CODE,
    convert_heic_to_jpeg,
    heic_preview_filename_ok,
    i18n_set_lang,
    web_media_service,
)
# 与 `server/routers/assets.py` / `server/routers/asset_tags.py` 同一套边界件
# （路由之间可安全互借；`asset_surface.py` / `files_read.py` / `text_versions.py` 也这样复用）。
from server.routers.asset_tags import _decode_body
from server.routers.assets import (
    INVALID_JSON_CODE,
    INVALID_REQUEST_CODE,
    INTERNAL_ERROR_CODE,
    _read_body_within_text_asset_limit,
)
# `x-session-id` 常量直接复用 `server/routers/small_routes.py` 的 `SESSION_ID_HEADER`
# （不新增第四份；`server/routers/generation.py` 的 `SESSION_ID_HEADER_NAME` 与
# `mcp_server/config.py` 各有一份，本模块与 `small_routes` 无环）。
from server.routers.small_routes import SESSION_ID_HEADER

logger = logging.getLogger(__name__)

router = APIRouter()

# heic-preview 的 64MB 上限**单一出处**是 `src/server/app.py` 的
# `_HEIC_PREVIEW_RAW_LIMIT_BYTES`。本文件**不另写一份**（写第二份 = 两处会漂）；
# 函数内 import 是为避免模块级成环（`server/routers/assets.py` 的
# `_read_body_within_text_asset_limit` 同一做法）。


# ── 三个应答助手（借既有件的边界约定：错误体必带 `code`）──────────────────


def _bad_request(message: str) -> JSONResponse:
    """400 的体：`{code, message}`（本边界约定，见模块 docstring）。"""
    return JSONResponse(
        status_code=400, content={"code": INVALID_REQUEST_CODE, "message": message}
    )


def _invalid_json() -> JSONResponse:
    """body 不是 JSON 对象/数组时的 400（**没有 message**——错误文案不保证稳定）。"""
    return JSONResponse(status_code=400, content={"code": INVALID_JSON_CODE})


def _server_error(message: str) -> JSONResponse:
    """500 的体：`{code, message}`；调用方负责先记 error 日志。"""
    return JSONResponse(
        status_code=500, content={"code": INTERNAL_ERROR_CODE, "message": message}
    )


# ── `POST /api/i18n/lang` ────────────────────────────────────────────────


@router.post(I18N_LANG_PATH, status_code=I18N_LANG_STATUS_CODE)
async def i18n_set_lang_route(request: Request) -> Any:
    """`POST api/i18n/lang` → 200 `{ok:true, lang}`。

    **没有任何字段校验** ⇒ 多一个键**不会** 400。
    形状上只有三件事：100KB 上限 → strict JSON → `i18n_set_lang`。
    """
    raw = await _read_body_within_text_asset_limit(request)
    if raw is None:
        from server.app import _payload_too_large

        return _payload_too_large()
    payload = _decode_body(raw)
    if payload is None:
        return _invalid_json()
    try:
        return i18n_set_lang(payload)
    except Exception as error:  # noqa: BLE001 —— 这一格按 500 处理
        logger.error("i18n set-lang route failed", exc_info=True)
        return _server_error(str(error))


# ── `POST /api/media/heic-preview` ───────────────────────────────────────


async def _read_body_within_heic_limit(request: Request) -> bytes | None:
    """读完整 body；超过 64MB 上限回 `None`（调用方回 413）。

    Why 逐块累计而不是只看 `content-length`：头**可以没有**（分块传输）——只看头的
    实现对分块请求不设防（`server/app.py` 的 `_read_body_within_limit` 与
    `server/routers/assets.py` 的 `_read_body_within_text_asset_limit` 同一句 Why）。
    """
    from server.app import _HEIC_PREVIEW_RAW_LIMIT_BYTES

    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > _HEIC_PREVIEW_RAW_LIMIT_BYTES:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


@router.post(HEIC_PREVIEW_PATH, response_model=None, status_code=HEIC_PREVIEW_STATUS_CODE)
async def heic_preview_route(request: Request, filename: str = "") -> Response:
    """`POST api/media/heic-preview?filename=…` → **201** + `image/jpeg` 字节。

    ⚠️ 形参名 `filename` 就是查询串那个键（FastAPI 用形参名当参数名），与
    `canvas/misc_ops.py` 的 `HEIC_PREVIEW_FILENAME_QUERY_NAME` 同值；
    `tests/misc_ops_test.py::test_查询参数名就是filename` 拿 OpenAPI 的 schema 钉住这件事。

    三处必须保持的次序/形状：

    1. **文件名门在前、空体门在后**——`?filename=*.heic` 且 body 为空时，
       回的是 `Only HEIC/HEIF files can be converted`，**不是** `File is empty`。
    2. **成功是 201 不是 200**（见模块 docstring 那张表）。
    3. **转换失败是 500**（`convert_heic_to_jpeg` 抛出异常，路由按 500 处理）——
       **不是** `{ok:false}`，也不是 400。别统一。

    ⚠️ `?filename=a&filename=b` 按**单值**处理：重复键只认最后一个，不按数组。
    """
    if not heic_preview_filename_ok(filename):
        return _bad_request(ONLY_HEIC_MESSAGE)
    body = await _read_body_within_heic_limit(request)
    if body is None:
        from server.app import _payload_too_large

        return _payload_too_large()
    # 空 body 与「未认领 content-type」在这里合成一条：raw 解析对空 body 给零长字节串，
    # 长度检查一并覆盖。
    if len(body) == 0:
        return _bad_request(EMPTY_FILE_MESSAGE)
    try:
        jpeg = await convert_heic_to_jpeg(body, filename)
    except Exception as error:  # noqa: BLE001 —— 这一格按 500 处理
        logger.error("heic preview conversion failed", exc_info=True)
        return _server_error(str(error))
    return Response(
        content=jpeg, media_type=HEIC_PREVIEW_MEDIA_TYPE, status_code=HEIC_PREVIEW_STATUS_CODE
    )


# ── `POST /api/web-media/yt-dlp` ─────────────────────────────────────────


@router.post(WEB_MEDIA_PATH, status_code=WEB_MEDIA_STATUS_CODE)
async def web_media_yt_dlp_route(request: Request) -> Any:
    """`POST api/web-media/yt-dlp` → **201** + `{ok:…}`。

    三段：100KB 上限 → strict JSON → `web_media_service.execute(payload)`。
    **失败也是 201**（`execute` 把一切异常兜住并回 `{ok:false,…}`）——
    所以这一条**没有** 400 分支。

    ⚠️ body 不做字段校验 ⇒ 校验全在 `canvas/misc_ops.py` 的
    `validate_web_media_request` 里（9 条）。

    ★ 这里负责**注入两件**：工作区服务（`download` 尾段入册要用）与 `x-session-id`
    （复用 `server/routers/small_routes.py` 的 `SESSION_ID_HEADER`）。缺 `canvas_service`
    （裸 `FastAPI()` 的测试进程）时 `execute` 会回
    `{ok:false, error:"…requires the workspace service…"}`，**不是** 500。
    """
    raw = await _read_body_within_text_asset_limit(request)
    if raw is None:
        from server.app import _payload_too_large

        return _payload_too_large()
    payload = _decode_body(raw)
    if payload is None:
        return _invalid_json()
    return await web_media_service.execute(
        payload,
        canvas_service=getattr(request.app.state, "canvas_service", None),
        session_id=request.headers.get(SESSION_ID_HEADER),
    )


__all__ = [
    "heic_preview_route",
    "i18n_set_lang_route",
    "router",
    "web_media_yt_dlp_route",
]
