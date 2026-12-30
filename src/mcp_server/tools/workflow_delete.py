"""agent 工作流删除：确认写，服务端同步处理画布引用清理。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from mcp import types

from mcp_server.client import CanvasHttpClient
from mcp_server.registry import ToolRegistry, ToolSpec, error_result, structured_result
from mcp_server.tools.arguments import required_text
from mcp_server.tools.binding import bind_client

WORKFLOW_DELETE_TOOL_NAME: Final = "workflow_delete"


async def workflow_delete(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> types.CallToolResult:
    workflow_id = required_text(arguments, "workflow_id")
    if workflow_id is None:
        return error_result("workflow_id is required for workflow delete")
    return structured_result(await client.delete_workflow(workflow_id))


def register_workflow_delete_tool(
    registry: ToolRegistry, client: CanvasHttpClient
) -> None:
    registry.register(
        ToolSpec(
            name=WORKFLOW_DELETE_TOOL_NAME,
            description=(
                "Delete one ComfyUI workflow by workflow_id. Requires confirmation. "
                "The server also clears affected canvas bindings and returns the real receipt."
            ),
            input_schema={
                "type": "object",
                "properties": {"workflow_id": {"type": "string", "minLength": 1}},
                "required": ["workflow_id"],
            },
            requires_confirmation=True,
        ),
        bind_client(client, workflow_delete),
    )


__all__ = ["WORKFLOW_DELETE_TOOL_NAME", "workflow_delete", "register_workflow_delete_tool"]
