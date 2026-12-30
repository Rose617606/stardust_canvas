"""在途生成记录（自造面，只读账本）。

返回提交时 request、模型、后端与 recoveryPhase。成功终态会清账，
所以本文件不是完整历史查询；查无记录必须回 TASK_NOT_FOUND。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from mcp import types

from mcp_server.client import CanvasHttpClient
from mcp_server.registry import ToolRegistry, ToolSpec, error_result, structured_result
from mcp_server.tools.arguments import required_text
from mcp_server.tools.binding import bind_client

GENERATION_RECORD_TOOL_NAME: Final = "generation_record"
MIN_TASK_ID_LENGTH: Final = 1

GENERATION_RECORD_DESCRIPTION: Final = (
    "Read an active generation's ledger record, including the submit-time request, "
    "model, backend, media type, attempts, and recovery phase. Use this to inspect an "
    "in-flight execution rather than the current card values. Finished tasks are "
    "removed from this ledger, so TASK_NOT_FOUND does not prove that no generation "
    "ever happened; this tool is not a complete execution-history API."
)

GENERATION_RECORD_INPUT_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "taskId": {
            "type": "string",
            "minLength": MIN_TASK_ID_LENGTH,
            "description": "要读取在途账本记录的生成任务 id。",
        }
    },
    "required": ["taskId"],
}


async def generation_record(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> types.CallToolResult:
    task_id = required_text(arguments, "taskId")
    if task_id is None:
        return error_result("taskId is required for generation record")
    record = await client.get_generation_record(task_id)
    return structured_result(record)


def register_generation_record_tool(
    registry: ToolRegistry, client: CanvasHttpClient
) -> None:
    registry.register(
        ToolSpec(
            name=GENERATION_RECORD_TOOL_NAME,
            description=GENERATION_RECORD_DESCRIPTION,
            input_schema=GENERATION_RECORD_INPUT_SCHEMA,
        ),
        bind_client(client, generation_record),
    )


__all__ = [
    "GENERATION_RECORD_DESCRIPTION",
    "GENERATION_RECORD_INPUT_SCHEMA",
    "GENERATION_RECORD_TOOL_NAME",
    "generation_record",
    "register_generation_record_tool",
]
