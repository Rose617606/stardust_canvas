r"""0.3.5 执行快照：以画布版本为锚派生，不写平行历史库。"""

from __future__ import annotations

from pathlib import Path

from canvas.dependencies_service import Dependencies
from canvas.vault_store import VaultStore
from tests.mcp_server.harness import mcp_against_real_canvas
from tests.mcp_server.test_node_tool import IMAGE_ID, TEXT_ID, _asset_id, _seed_canvas

EXECUTION_SNAPSHOT_TOOL_NAME = "execution_snapshot"
INPUT_ASSET_ID = "input-asset"


def _seed_input_lineage(workspace: Path) -> None:
    store = VaultStore.open(workspace)
    try:
        with store.write_transaction():
            store._connection.execute(
                "INSERT INTO assets"
                " (id, path, status, size, mtime_ms, name, created_at, updated_at)"
                " VALUES (?, ?, 'active', 1, 1, ?, 1, 1)",
                (INPUT_ASSET_ID, "images/input.png", "input.png"),
            )
        Dependencies(store).add_dependency(
            {
                "child_id": _asset_id(IMAGE_ID),
                "parent_id": INPUT_ASSET_ID,
                "role": "source",
                "input_index": 0,
            }
        )
    finally:
        store.close()


async def test执行快照串起输入节点模型参数状态与结果(tmp_path: Path) -> None:
    """改坏它：只回节点 data，丢资产输入或画布版本，无法回答这次执行从哪来到哪去。"""
    _seed_canvas(tmp_path)
    _seed_input_lineage(tmp_path)
    async with mcp_against_real_canvas(tmp_path) as session:
        connected = await session.call_tool(
            "node",
            {"action": "connect", "sourceNodeId": TEXT_ID, "targetNodeId": IMAGE_ID},
        )
        assert connected.is_error is False, connected.content

        result = await session.call_tool(
            EXECUTION_SNAPSHOT_TOOL_NAME, {"nodeId": IMAGE_ID}
        )

    assert result.is_error is False, result.content
    snapshot = result.structured_content
    assert snapshot["nodeId"] == IMAGE_ID and snapshot["nodeType"] == "image"
    assert isinstance(snapshot["canvasVersion"], str) and snapshot["canvasVersion"]
    assert snapshot["sourceNodeIds"] == [TEXT_ID]
    assert [item["parent_id"] for item in snapshot["inputs"]] == [INPUT_ASSET_ID]
    assert snapshot["modelId"] == "h3_t2i"
    assert snapshot["params"] == {"steps": 8, "seed": 1}
    assert snapshot["execution"] == {
        "status": "succeeded",
        "taskId": "task-1",
    }
    assert snapshot["result"] == {"path": "images/result.png", "name": "result.png"}


async def test不存在节点的执行快照回可读失败(tmp_path: Path) -> None:
    """改坏它：节点不存在也回一份空快照，agent 会把“没有”当成“尚未执行”。"""
    _seed_canvas(tmp_path)
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            EXECUTION_SNAPSHOT_TOOL_NAME, {"nodeId": "missing-node"}
        )

    assert result.is_error is True
    assert "not found" in result.content[0].text


__all__: list[str] = []
