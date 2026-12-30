r"""类 3「工具与文档」的 `web_media` 工具。

用 yt-dlp 探看／下载公开网页媒体（`inspect` / `download_video` / `download_audio` /
`download_subtitles` / `download_thumbnail`），落点在工作区、画布上自动出现。

## 两条路

先判直链图片：`type` 是 `download_thumbnail` 且 URL 通过 `is_direct_image_url`
判定时，走 `_download_direct_image`（`import-url` ＋ 建媒体节点）；其余一律交给
`client.web_media`（POST /api/web-media/yt-dlp）。

直链图片支只做三件事：`client.import_url(url)` 导入（本仓 `/api/files/import-url`，
`routers/upload_import.py` 的 `import_url_route`）→ 校验导入行的 `type` 是 `image`
→ `client.write_media_node({assetPath, sourceNodeIds?})`（本仓 `/api/canvas/media-node`，
`server/app.py` 的 `media_node_route`）。

## 三处取舍

| 处 | 选择 | 为什么 |
|---|---|---|
| `is_error` 的判据 | `ok` 不为真就置 `result.is_error = True` | 路由/网关把失败写在体里；标成 error 后 agent 不会把失败当成功 |
| 失败体 | 直接透传路由的 `{ok:false, type, error}`（`structured_result` ＋ `is_error`） | MCP 这一侧不替路由编造答复；agent 读到 `ok:false` 和那句 error 就知道卡在哪一层 |
| 直链图片支 | 不走 yt-dlp，直接 `import-url` ＋ `media-node` | 这两条路由本仓已在跑，直链图片无需走 yt-dlp 的下载/入册链 |

yt-dlp 那一支由路由落盘到 `output_files/yt_dlp/` 并入册，成功体带 `assets`；
`inspect` 需要本机有 yt-dlp 二进制，缺了也按 `{ok:false}` 透传。
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any, Final
from urllib.parse import urlsplit

from mcp_server.client import CanvasHttpClient
from mcp_server.errors import CanvasResponseShapeError
from mcp_server.descriptions import DESCRIPTIONS
from mcp_server.registry import ToolRegistry, ToolSpec, structured_result
from mcp_server.schemas import WEB_MEDIA_INPUT
from mcp_server.tools.binding import bind_client

logger = logging.getLogger(__name__)

TYPE_DOWNLOAD_THUMBNAIL: Final = "download_thumbnail"
# 直链图片 URL 认可的后缀。
DIRECT_IMAGE_EXTENSIONS: Final = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp")
# 两句失败文案。
NO_ASSET_MESSAGE: Final = "The direct image URL did not produce a downloadable asset."
NOT_IMAGE_TEMPLATE: Final = (
    'The URL was imported as type "{type}" rather than an image. Use a direct image URL '
    "ending in .jpg, .jpeg, .png, .webp, .gif, or .bmp."
)
DIRECT_IMPORT_PREFIX: Final = "直链图片导入失败："
# 成功时可能追加的两句 warnings。
DIRECT_PLACED_WARNING: Final = "Direct image URL imported and placed with the canvas media path."
DIRECT_FILENAME_WARNING: Final = "The direct-URL compatibility path derives the filename from the URL."
KIND_IMAGE: Final = "image"


def _text(value: Any) -> str | None:
    """非字符串当「没给」（只认字符串）。"""
    return value if isinstance(value, str) else None


def is_direct_image_url(value: str) -> bool:
    """判断是否直链图片：http(s) ＋ 路径以图片后缀收尾。

    Why 显式查 scheme：Python 的 `urlsplit` 不抛异常（`"not a url"` 会被读成
    path），所以这里自己判——scheme 只认 http/https，`netloc` 必填，路径后缀
    命中 `DIRECT_IMAGE_EXTENSIONS` 才收（与 `canvas/files_import.py` 的
    `vet_url_for_ssrf` 的 invalid-url 支同一条处置）。
    """
    try:
        parsed = urlsplit(value)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    if not parsed.netloc:
        return False
    pathname = parsed.path.lower()
    return any(pathname.endswith(extension) for extension in DIRECT_IMAGE_EXTENSIONS)


def _web_media_body(arguments: Mapping[str, Any]) -> dict[str, Any]:
    """入参 → `WebMedia` 那个体（**只发给了的键**，未给的不写）。

    Why 不写 `None`：路由的 `validate_web_media_request` 会按键做类型自检，
    多一个值为 `null` 的键会撞上「类型不对」那几条。
    """
    body: dict[str, Any] = {}
    for key in (
        "type",
        "url",
        "quality",
        "format_id",
        "container",
        "subtitle_languages",
        "subtitle_format",
        "include_auto_subtitles",
        "playlist_mode",
        "max_items",
        "filename",
        "source_node_id",
    ):
        value = arguments.get(key)
        if value is not None:
            body[key] = value
    return body


async def _download_direct_image(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> dict[str, Any]:
    """直链图片那一支：`import_url` 导入 → 校验类型 → `write_media_node`。"""
    url = _text(arguments.get("url")) or ""
    try:
        imported = await client.import_url(url)
        asset_type = imported.get("type")
        if asset_type != KIND_IMAGE:
            return {
                "ok": False,
                "type": TYPE_DOWNLOAD_THUMBNAIL,
                "error": NOT_IMAGE_TEMPLATE.format(type=asset_type),
            }
        asset_path = imported.get("path")
        if not isinstance(asset_path, str) or asset_path == "":
            raise CanvasResponseShapeError(
                context="POST /api/files/import-url",
                detail="the imported row has no usable path",
            )
        source_node_id = _text(arguments.get("source_node_id"))
        node_body: dict[str, Any] = {"assetPath": asset_path}
        if source_node_id is not None:
            node_body["sourceNodeIds"] = [source_node_id]
        await client.write_media_node(node_body)
    except Exception as error:  # noqa: BLE001 —— 兜底 catch 一切，按失败体回给 agent
        logger.warning("web_media：直链图片那一支失败：%s", error, exc_info=True)
        return {
            "ok": False,
            "type": TYPE_DOWNLOAD_THUMBNAIL,
            "error": f"{DIRECT_IMPORT_PREFIX}{_error_text(error)}",
        }
    warnings = [DIRECT_PLACED_WARNING]
    if _text(arguments.get("filename")) is not None:
        warnings.append(DIRECT_FILENAME_WARNING)
    return {
        "ok": True,
        "type": TYPE_DOWNLOAD_THUMBNAIL,
        "assets": [{"kind": KIND_IMAGE, "path": asset_path}],
        "warnings": warnings,
    }


def _error_text(error: Exception) -> str:
    """把异常翻成回给 agent 的文本（异常自带可调用的 `describe()` 就用它）。"""
    describe = getattr(error, "describe", None)
    if callable(describe):
        return str(describe())
    return str(error)


async def web_media(client: CanvasHttpClient, arguments: Mapping[str, Any]) -> Any:
    """`web_media`：两路分叉 ＋ 同一份出网形状。

    路由/网关回的 `{ok:false, …}` 是**正常答复**（仍按 `structuredContent`
    ＋ `isError: true` 出网，文本就是那份体）——只有「工具这一层」崩了才走
    `registry` 那条统一的 `Error: …` 路。
    """
    body = _web_media_body(arguments)
    if body.get("type") == TYPE_DOWNLOAD_THUMBNAIL and is_direct_image_url(
        _text(body.get("url")) or ""
    ):
        response = await _download_direct_image(client, arguments)
    else:
        response = await client.web_media(body)
    result = structured_result(response)
    if response.get("ok") is not True:
        result.is_error = True
    return result


def register_web_media_tools(registry: ToolRegistry, client: CanvasHttpClient) -> None:
    """挂 `web_media`（**一件**）。"""
    registry.register(
        ToolSpec(
            name="web_media",
            description=DESCRIPTIONS["web_media"],
            input_schema=WEB_MEDIA_INPUT,
        ),
        bind_client(client, web_media),
    )


__all__ = [
    "is_direct_image_url",
    "register_web_media_tools",
    "web_media",
]
