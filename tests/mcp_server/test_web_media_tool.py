r"""类 3 `web_media` 的用例。

两半分开测，因为**两半的真假不同**：

- **yt-dlp 那一半**（`inspect` / `download_*`）走真路由 `POST /api/web-media/yt-dlp`；
  本机跑不出"下载成功"（那条链要 CDN 下发 yt-dlp 二进制，且本仓的入册尾段是已知的
  缺口）——用例钉的是"**真往返**：请求真进了路由、答复真出网、`ok:false` 真翻成
  `isError`"。SSRF 那道闸让这条往返**不看网络也确定**（回环地址必被拒）。
- **直链图片那一半**（`download_thumbnail` ＋ `.jpg` 这类 URL）走 `import-url` ＋
  `media-node`，两条都是本仓在跑的路由；**这一半用替身客户端**测（真下载要出网），
  钉的是分叉判据、三个失败格与两句 warnings 的**精确**形状。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from mcp_server.errors import CanvasResponseShapeError
from mcp_server.registry import compact_json
from mcp_server.tools.web_media import is_direct_image_url, web_media
from tests.mcp_server.harness import mcp_against_real_canvas


def _text(result: Any) -> str:
    return result.content[0].text


# ── 分叉判据 ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://i.pinimg.com/a/b.jpg", True),
        ("http://x.test/p.png?w=1", True),
        ("https://x.test/p.WEBP", True),  # 路径大小写不敏感（比对前统一转小写）
        ("https://x.test/page.html", False),
        ("https://x.test/p.jpg.txt", False),
        ("ftp://x.test/p.jpg", False),  # 只认 http(s)
        ("not a url", False),  # 解析不了 ⇒ 假（URL 解析抛错的那一格）
        ("/local/p.jpg", False),  # 没有 host ⇒ 不算
    ],
)
def test_直链图片判据(url: str, expected: bool) -> None:
    """改坏它：`.html` 页面被当成直链图片 ⇒ 走错分支（那条路不认网页）。"""
    assert is_direct_image_url(url) is expected


# ── yt-dlp 那一半：真路由往返 ───────────────────────────────────────


async def test_真往返_回环地址被路由的SSRF闸拒(tmp_path: Path) -> None:
    """改坏它：把路由的 `{ok:false}` 当成功 / 丢掉结构 —— agent 看不到"为什么没下到"。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "web_media", {"type": "inspect", "url": "http://127.0.0.1/x"}
        )
        assert result.is_error is True  # `ok:false` ⇒ isError（工具按 ok 字段翻成错误标志）
        body = result.structured_content
        assert body is not None
        assert body["ok"] is False
        assert body["type"] == "inspect"
        assert body["error"].startswith("网络访问安全策略拒绝了该 URL：")
        # 文本那一格就是那份体的**紧凑 JSON**（同一份字节）。
        assert _text(result) == compact_json(body)


async def test_真往返_缺type或url时schema先拦(tmp_path: Path) -> None:
    """两格必填——schema 校验在进路由之前就把缺项打回。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool("web_media", {"url": "https://x.test/a"})
        assert result.is_error is True
        assert _text(result) == (
            "Error: invalid arguments for web_media: missing required property `type`"
        )


# ── 直链图片那一半：替身客户端 ──────────────────────────────────────


class _FakeClient:
    """只替 HTTP 那一跳（`import-url` / `media-node` 的回体形状与本仓路由一致）。"""

    def __init__(
        self,
        *,
        imported: dict[str, Any] | None = None,
        import_error: Exception | None = None,
    ) -> None:
        self.imported = imported
        self.import_error = import_error
        self.node_bodies: list[dict[str, Any]] = []

    async def import_url(self, url: str) -> dict[str, Any]:
        if self.import_error is not None:
            raise self.import_error
        assert self.imported is not None
        return self.imported

    async def write_media_node(self, body: dict[str, Any]) -> dict[str, Any]:
        self.node_bodies.append(body)
        return {"nodeId": "n1", "assetId": "a1", "assetType": "image", "reused": False}


async def test_直链图片成功时三格逐字() -> None:
    """成功体：`{ok,type,assets,warnings}`——两句 warning 的**出现条件**也一并钉住。"""
    client = _FakeClient(imported={"id": "a1", "path": "cat.jpg", "type": "image"})
    result = await web_media(
        client,  # type: ignore[arg-type]
        {
            "type": "download_thumbnail",
            "url": "https://x.test/cat.jpg",
            "source_node_id": "n0",
        },
    )
    assert result.is_error is False
    assert result.structured_content == {
        "ok": True,
        "type": "download_thumbnail",
        "assets": [{"kind": "image", "path": "cat.jpg"}],
        "warnings": ["Direct image URL imported and placed with the canvas media path."],
    }
    # 直链那一支也要**上画布**（写媒体节点），并带上来源节点。
    assert client.node_bodies == [{"assetPath": "cat.jpg", "sourceNodeIds": ["n0"]}]


async def test_直链图片给了filename时多一句warning() -> None:
    """`filename` 在这一支**不生效**（文件名由 URL 推）——多一句 warning 说明这一点。"""
    client = _FakeClient(imported={"id": "a1", "path": "cat.jpg", "type": "image"})
    result = await web_media(
        client,  # type: ignore[arg-type]
        {"type": "download_thumbnail", "url": "https://x.test/cat.jpg", "filename": "猫"},
    )
    assert result.structured_content["warnings"] == [
        "Direct image URL imported and placed with the canvas media path.",
        "The direct-URL compatibility path derives the filename from the URL.",
    ]
    assert client.node_bodies == [{"assetPath": "cat.jpg"}]


async def test_直链图片导成了非图片时逐字报错() -> None:
    """改坏它：不校验类型 —— 一个视频被当成缩略图放上画布（类型校验专门挡这个）。

    ⚠️ 触发条件是"**URL 看着像图片、导进来却是别的类型**"（`asset.type` 取网关按响应
    的 content-type 判出的真实类型，不是 URL 后缀）：所以这里的 URL 用 `.jpg` 收尾，
    而导入回执说 `type: "video"`——错误文案因此报出导入后的真实类型。
    """
    client = _FakeClient(imported={"id": "a1", "path": "movie.mp4", "type": "video"})
    result = await web_media(
        client,  # type: ignore[arg-type]
        {"type": "download_thumbnail", "url": "https://x.test/photo.jpg"},
    )
    assert result.is_error is True
    assert result.structured_content == {
        "ok": False,
        "type": "download_thumbnail",
        "error": (
            'The URL was imported as type "video" rather than an image. Use a direct '
            "image URL ending in .jpg, .jpeg, .png, .webp, .gif, or .bmp."
        ),
    }
    assert client.node_bodies == []


async def test_直链图片失败时前缀逐字() -> None:
    """`直链图片导入失败：<msg>`——路由层的拒绝也走这一句前缀。"""
    client = _FakeClient(import_error=CanvasResponseShapeError(context="x", detail="boom"))
    result = await web_media(
        client,  # type: ignore[arg-type]
        {"type": "download_thumbnail", "url": "https://x.test/cat.jpg"},
    )
    assert result.is_error is True
    text = _text(result)
    assert text.startswith('{"ok":false,"type":"download_thumbnail","error":"直链图片导入失败：')
