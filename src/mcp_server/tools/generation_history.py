r"""终态生成历史（自造面，只读归档）。

与 `generation_record` 的在途语义分开：这里读取已经收口的历史，
包括提交时参数、尝试次数、真实结果、错误与上一任务号。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from mcp import types

from mcp_server.client import CanvasHttpClient
from mcp_server.registry import ToolRegistry, ToolSpec, error_result, structured_result
from mcp_server.tools.arguments import required_text
from mcp_server.tools.binding import bind_client

GENERATION_HISTORY_TOOL_NAME: Final = "generation_history"
MIN_TASK_ID_LENGTH: Final = 1

GENERATION_HISTORY_DESCRIPTION: Final = (
    "Read a finished generation's terminal history, including the submit-time request, "
    "attempts, terminal status, errors, output paths, recovery phase, source node, and "
    "previous task id when the same node has an earlier terminal task. Use this for "
    "execution tracing and retry-chain inspection. TASK_NOT_FOUND means no terminal "
    "history exists; use generation_record instead when inspecting an in-flight task."
)

GENERATION_HISTORY_INPUT_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "taskId": {
            "type": "string",
            "minLength": MIN_TASK_ID_LENGTH,
            "description": "要读取终态历史的生成任务 id。",
        }
    },
    "required": ["taskId"],
}


async def generation_history(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> types.CallToolResult:
    # Why 与在途查询分口：终态清账后仍要追溯，active 的 404 不能冒充从未执行。
    task_id = required_text(arguments, "taskId")
    if task_id is None:
        return error_result("taskId is required for generation history")
    record = await client.get_generation_history(task_id)
    return structured_result(record)


def register_generation_history_tool(
    registry: ToolRegistry, client: CanvasHttpClient
) -> None:
    registry.register(
        ToolSpec(
            name=GENERATION_HISTORY_TOOL_NAME,
            description=GENERATION_HISTORY_DESCRIPTION,
            input_schema=GENERATION_HISTORY_INPUT_SCHEMA,
        ),
        bind_client(client, generation_history),
    )


__all__ = [
    "GENERATION_HISTORY_DESCRIPTION",
    "GENERATION_HISTORY_INPUT_SCHEMA",
    "GENERATION_HISTORY_TOOL_NAME",
    "generation_history",
    "register_generation_history_tool",
]
