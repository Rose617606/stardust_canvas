from __future__ import annotations

from pathlib import Path

from engines.generation_ledger import GenerationLedger, RecoveryOutcome
from tests.mcp_server.harness import mcp_against_real_canvas

GENERATION_HISTORY_TOOL_NAME = "generation_history"
FIRST_TASK_ID = "task-history-first"
SECOND_TASK_ID = "task-history-second"
NODE_ID = "11111111-1111-4111-8111-111111111111"


async def _seed_terminal_history(workspace: Path) -> None:
    ledger = GenerationLedger(workspace_dir=workspace, queue_root_dir=workspace)
    for task_id, status in ((FIRST_TASK_ID, "succeeded"), (SECOND_TASK_ID, "failed")):
        handle = await ledger.begin(
            media_type="image",
            backend="comfyui",
            model_id="image-flow",
            task_id=task_id,
            request={
                "replace_node_id": NODE_ID,
                "model_id": "image-flow",
                "prompt": "雨后天台",
                "params": {"steps": 12, "seed": 7},
            },
        )
        terminal = (
            {"status": "succeeded", "outputs": ["output/a.png"]}
            if status == "succeeded"
            else {"status": "failed", "error": "cloud failed", "errorCode": "execution-failed"}
        )
        await ledger.settle(handle, RecoveryOutcome(keep_record=False), terminal=terminal)


async def test终态历史带结果参数与上一任务号(tmp_path: Path) -> None:
    """改坏它：只读在途，成功/失败清账后什么都查不到。"""
    await _seed_terminal_history(tmp_path)
    async with mcp_against_real_canvas(tmp_path) as session:
        history = await session.call_tool(
            GENERATION_HISTORY_TOOL_NAME, {"taskId": SECOND_TASK_ID}
        )
        active = await session.call_tool("generation_record", {"taskId": SECOND_TASK_ID})

    assert history.is_error is False, history.content
    record = history.structured_content
    assert record["taskId"] == SECOND_TASK_ID
    assert record["terminalStatus"] == "failed"
    assert record["error"] == "cloud failed"
    assert record["errorCode"] == "execution-failed"
    assert record["previousTaskId"] == FIRST_TASK_ID
    assert record["request"]["model_id"] == "image-flow"
    assert record["request"]["prompt"] == "雨后天台"
    assert record["request"]["params"] == {"steps": 12, "seed": 7}
    assert active.is_error is True
    assert "TASK_NOT_FOUND" in active.content[0].text


async def test没有终态历史时回任务未找到(tmp_path: Path) -> None:
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            GENERATION_HISTORY_TOOL_NAME, {"taskId": "never-ran"}
        )

    assert result.is_error is True
    assert "TASK_NOT_FOUND" in result.content[0].text


__all__: list[str] = []
