r"""0.3.5 资产血缘读取：agent 复用现有依赖图，不另建关系副本。

覆盖层：真实 `asset_dependencies` 数据 → FastAPI 依赖图路由 → MCP `asset_lineage`。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from canvas.dependencies_service import Dependencies
from canvas.vault_store import VaultStore
from tests.mcp_server.harness import mcp_against_real_canvas

ASSET_LINEAGE_TOOL_NAME = "asset_lineage"


def _seed_lineage(workspace: Path) -> None:
    """造 A←B←C：A 是产物，B 是直接输入，C 是更上游输入。"""
    store = VaultStore.open(workspace)
    try:
        with store.write_transaction():
            for asset_id in ("A", "B", "C"):
                store._connection.execute(
                    "INSERT INTO assets"
                    " (id, path, status, size, mtime_ms, name, created_at, updated_at)"
                    " VALUES (?, ?, 'active', 0, 1, ?, 1, 1)",
                    (asset_id, f"{asset_id}.png", f"{asset_id}.png"),
                )
        service = Dependencies(store)
        service.add_dependency(
            {"child_id": "A", "parent_id": "B", "role": "source", "input_index": 0}
        )
        service.add_dependency(
            {"child_id": "B", "parent_id": "C", "role": "reference", "input_index": 0}
        )
    finally:
        store.close()


async def test三种方向读同一份真实资产血缘(tmp_path: Path) -> None:
    """改坏它：工具读画布边或另造副本，而不是生成／编辑写入的依赖图。"""
    _seed_lineage(tmp_path)
    async with mcp_against_real_canvas(tmp_path) as session:
        upstream = await session.call_tool(
            ASSET_LINEAGE_TOOL_NAME,
            {"assetId": "A", "direction": "upstream", "depth": 2},
        )
        assert upstream.is_error is False, upstream.content
        assert upstream.structured_content["direction"] == "upstream"
        assert upstream.structured_content["depth"] == 2
        assert [node["parent_id"] for node in upstream.structured_content["nodes"]] == [
            "B",
            "C",
        ]

        inputs = await session.call_tool(
            ASSET_LINEAGE_TOOL_NAME, {"assetId": "A", "direction": "inputs"}
        )
        assert inputs.is_error is False, inputs.content
        assert [node["parent_id"] for node in inputs.structured_content["inputs"]] == ["B"]

        downstream = await session.call_tool(
            ASSET_LINEAGE_TOOL_NAME, {"assetId": "B", "direction": "downstream"}
        )
        assert downstream.is_error is False, downstream.content
        assert [node["child_id"] for node in downstream.structured_content["nodes"]] == ["A"]


@pytest.mark.parametrize(
    "arguments",
    [
        {"assetId": "A", "direction": "sideways"},
        {"assetId": "A", "direction": "upstream", "depth": 0},
        {"assetId": "A", "direction": "downstream", "depth": 51},
        {"assetId": "", "direction": "inputs"},
        {"assetId": "   ", "direction": "inputs"},
    ],
)
async def test非法血缘参数回可读失败(tmp_path: Path, arguments: dict[str, object]) -> None:
    """改坏它：错方向落进默认分支，或空资产 id 变成一次无意义的全图查询。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(ASSET_LINEAGE_TOOL_NAME, arguments)

    assert result.is_error is True
    assert result.content[0].text.startswith("Error: ")


async def test单跳inputs不接受depth(tmp_path: Path) -> None:
    """改坏它：静默忽略 depth，让 agent 误以为 inputs 也会递归多层。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            ASSET_LINEAGE_TOOL_NAME,
            {"assetId": "A", "direction": "inputs", "depth": 2},
        )

    assert result.is_error is True
    assert "depth is only valid" in result.content[0].text


__all__: list[str] = []
