r"""资产中心的两条工具协议级用例（真 MCP 客户端 ↔ 工具 ↔ 真路由 ↔ 真资产中心）。

资产中心那一族要一个真 workspace（`create_app(<workspace>/canvas.json)` 给的就是它），
所以这里**不需要**替身：搜索与物化都打真库。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.mcp_server.harness import mcp_against_real_canvas


def _text(result: object) -> str:
    return result.content[0].text  # type: ignore[attr-defined]


async def test_搜索真往返_空结果也是200(tmp_path: Path) -> None:
    """改坏它：工具把 `{entities: []}` 改形（重命名/包一层）—— 客户端与文档就对不上了。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool("asset_center_search", {"q": "不存在的实体"})
        assert result.is_error is False, _text(result)
        assert result.structured_content == {"entities": []}
        # 文本那一格与结构化那一格是同一份字节：结构化结果按紧凑 JSON 序列化后放进文本格。
        assert _text(result) == '{"entities":[]}'


async def test_搜索的type与limit真发到路由(tmp_path: Path) -> None:
    """改坏它：参数名写错（`entityType`/`max`）—— 路由收不到过滤条件、静默全量返回。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "asset_center_search", {"q": "角色", "type": "character", "limit": 5}
        )
        assert result.is_error is False, _text(result)
        assert result.structured_content == {"entities": []}


async def test_搜索缺q由schema先拦(tmp_path: Path) -> None:
    """`q` 是必填（schema 的 `.min(1)`；路由那边也有一句 `q is required`）——两道闸都在。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool("asset_center_search", {})
        assert result.is_error is True
        assert _text(result) == "Error: invalid arguments for asset_center_search: missing required property `q`"


async def test_物化不存在的实体回带码可读错(tmp_path: Path) -> None:
    """改坏它：不翻路由的 404 —— agent 只知道"失败了"，不知道是"这个 id 不存在"。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "asset_center_use_entity",
            {
                "entity_id": "0192f0a0-0000-7000-8000-000000000000",
                "workspace_path": str(tmp_path),
            },
        )
        assert result.is_error is True
        text = _text(result)
        assert text.startswith("Error: ")
        assert "code:" in text and "status:" in text


@pytest.mark.parametrize(
    "arguments",
    [
        {"entity_id": "x"},  # 缺 workspace_path
        {"workspace_path": "C:/x"},  # 缺 entity_id
    ],
)
async def test_物化两格必填(tmp_path: Path, arguments: dict[str, str]) -> None:
    """两格都是 `.min(1)` 的必填—— schema 这一层就拦下。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool("asset_center_use_entity", arguments)
        assert result.is_error is True
        assert _text(result).startswith("Error: invalid arguments for asset_center_use_entity:")
