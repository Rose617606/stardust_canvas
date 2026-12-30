r"""0.3.5 在途生成记录：读取账本中的提交时参数与恢复相位。"""

from __future__ import annotations

from pathlib import Path

from engines.generation_ledger import GenerationLedger
from tests.mcp_server.harness import mcp_against_real_canvas

GENERATION_RECORD_TOOL_NAME = "generation_record"
TASK_ID = "task-1"


async def _seed_active_record(workspace: Path) -> None:
    ledger = GenerationLedger(workspace_dir=workspace, queue_root_dir=workspace)
    await ledger.begin(
        media_type="image",
        backend="comfyui",
        model_id="image-flow",
        task_id=TASK_ID,
        request={
            "replace_node_id": "11111111-1111-4111-8111-111111111111",
            "model_id": "image-flow",
            "prompt": "雨后天台",
            "params": {"steps": 12, "seed": 7},
        },
    )


async def test在途记录带提交时参数模型后端与恢复相位(tmp_path: Path) -> None:
    """改坏它：只回当前状态，丢掉提交时请求或恢复相位，无法回答这次究竟怎么跑的。"""
    await _seed_active_record(tmp_path)
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            GENERATION_RECORD_TOOL_NAME, {"taskId": TASK_ID}
        )

    assert result.is_error is False, result.content
    record = result.structured_content
    assert record["taskId"] == TASK_ID
    assert record["request"]["model_id"] == "image-flow"
    assert record["backend"] == "comfyui"
    assert record["request"]["prompt"] == "雨后天台"
    assert record["request"]["params"] == {"steps": 12, "seed": 7}
    assert record["recoveryPhase"] == "cloud_pending"


async def test没有在途记录时回任务未找到(tmp_path: Path) -> None:
    """改坏它：成功已清账的任务也回一份空记录，冒充完整历史。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            GENERATION_RECORD_TOOL_NAME, {"taskId": "already-finished"}
        )

    assert result.is_error is True
    assert "TASK_NOT_FOUND" in result.content[0].text


__all__: list[str] = []
