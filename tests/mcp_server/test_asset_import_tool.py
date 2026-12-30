r"""0.3.5 素材导入：项目内文件与 URL 两路，复用现有入册路由。"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from mcp_server.client import CanvasHttpClient
from mcp_server.config import CanvasServerConfig
from tests.mcp_server.harness import mcp_against_real_canvas

ASSET_IMPORT_TOOL_NAME = "asset_import"


def _workspace(tmp_path: Path) -> Path:
    current = tmp_path / "当前"
    current.mkdir()
    return current


async def test项目内素材导入后可直接建媒体卡(tmp_path: Path) -> None:
    """改坏它：只复制文件不入册，下一句建媒体卡仍会找不到资产。"""
    current = _workspace(tmp_path)
    incoming = current / "incoming"
    incoming.mkdir()
    source = incoming / "source.png"
    source.write_bytes(b"asset-import-test")

    async with mcp_against_real_canvas(current) as session:
        imported = await session.call_tool(
            ASSET_IMPORT_TOOL_NAME, {"paths": [str(source)]}
        )
        assert imported.is_error is False, imported.content
        body = imported.structured_content
        assert body["ok"] is True
        assert body["importedCount"] == 1 and body["errorCount"] == 0
        asset = body["imported"][0]
        assert asset["type"] == "image"
        assert asset["id"] and asset["path"]
        assert (current / asset["path"]).is_file()

        placed = await session.call_tool(
            "canvas_write_node", {"kind": "media", "assetPath": asset["path"]}
        )
        assert placed.is_error is False, placed.content
        assert placed.structured_content["ok"] is True
        assert placed.structured_content["nodeId"]
        assert placed.structured_content["assetId"] == asset["id"]


@pytest.mark.parametrize("location", ["outside", "relative"])
async def test本地导入不许越出当前项目(tmp_path: Path, location: str) -> None:
    """改坏它：工具变成任意本机文件读取口，或把相对路径解析到别的工作区。"""
    current = _workspace(tmp_path)
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"outside")
    requested = str(outside) if location == "outside" else "incoming/source.png"

    async with mcp_against_real_canvas(current) as session:
        result = await session.call_tool(ASSET_IMPORT_TOOL_NAME, {"paths": [requested]})

    assert result.is_error is True
    assert "current project" in result.content[0].text


async def test项目内文件不存在时回失败回执(tmp_path: Path) -> None:
    """改坏它：批量路由的 errors 被丢掉，空导入也报 ok:true。"""
    current = _workspace(tmp_path)
    missing = current / "incoming" / "missing.png"
    async with mcp_against_real_canvas(current) as session:
        result = await session.call_tool(
            ASSET_IMPORT_TOOL_NAME, {"paths": [str(missing)]}
        )

    assert result.is_error is False, result.content
    body = result.structured_content
    assert body["ok"] is False
    assert body["importedCount"] == 0 and body["errorCount"] == 1
    assert "missing.png" in body["errors"][0]["path"]


@pytest.mark.parametrize("arguments", [{}, {"paths": []}, {"urls": []}])
async def test空导入输入回可读失败(tmp_path: Path, arguments: dict[str, object]) -> None:
    """改坏它：没有任何素材也回一次成功导入。"""
    async with mcp_against_real_canvas(_workspace(tmp_path)) as session:
        result = await session.call_tool(ASSET_IMPORT_TOOL_NAME, arguments)

    assert result.is_error is True
    assert result.content[0].text.startswith("Error: ")


async def testURL导入按批量发送并保留资产回执() -> None:
    """改坏它：URL 逐条循环发请求，或把批量回执压成第一条后丢掉其余资产。"""
    from mcp_server.tools.asset_import import asset_import

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            201,
            json={
                "ok": True,
                "imported": [
                    {
                        "url": "https://example.com/cat.png",
                        "id": "a1",
                        "path": "images/cat.png",
                        "type": "image",
                    },
                    {
                        "url": "https://example.com/dog.png",
                        "id": "a2",
                        "path": "images/dog.png",
                        "type": "image",
                    },
                ],
            },
        )

    client = CanvasHttpClient(
        CanvasServerConfig(), transport=httpx.MockTransport(handler)
    )
    try:
        result = await asset_import(
            client,
            {"urls": ["https://example.com/cat.png", "https://example.com/dog.png"]},
        )
    finally:
        await client.aclose()

    assert result.is_error is not True
    assert result.structured_content["ok"] is True
    assert result.structured_content["importedCount"] == 2
    assert [asset["id"] for asset in result.structured_content["imported"]] == ["a1", "a2"]
    assert len(seen) == 1
    assert seen[0].url.path == "/api/files/import-url"
    assert json.loads(seen[0].content) == {
        "urls": ["https://example.com/cat.png", "https://example.com/dog.png"]
    }


__all__: list[str] = []
