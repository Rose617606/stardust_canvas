"""agent 工作流元数据与 agent 可用名单：确认写，分开打两条 PATCH 路由。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from mcp import types

from mcp_server.client import CanvasHttpClient
from mcp_server.registry import ToolRegistry, ToolSpec, error_result, structured_result
from mcp_server.tools.arguments import required_text
from mcp_server.tools.binding import bind_client

WORKFLOW_METADATA_EDIT_TOOL_NAME: Final = "workflow_metadata_edit"
WORKFLOW_METADATA_ACTIONS: Final = ("metadata", "agent_access")
WORKFLOW_METADATA_FIELDS: Final = ("displayName", "shortDesc")


async def workflow_metadata_edit(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> types.CallToolResult:
    action = arguments.get("action")
    if action not in WORKFLOW_METADATA_ACTIONS:
        return error_result(f"unsupported workflow metadata action: {action!r}")
    workflow_id = required_text(arguments, "workflow_id")
    if workflow_id is None:
        return error_result("workflow_id is required for workflow metadata edit")
    if action == "metadata":
        body: dict[str, str] = {}
        for field in WORKFLOW_METADATA_FIELDS:
            if field in arguments:
                value = required_text(arguments, field)
                if value is None:
                    return error_result(f"{field} must be a non-empty string")
                body[field] = value
        if not body:
            return error_result("provide displayName and/or shortDesc for metadata")
        return structured_result(await client.edit_workflow_metadata(workflow_id, body))
    enabled = arguments.get("enabled")
    if not isinstance(enabled, bool):
        return error_result("enabled must be a boolean for agent_access")
    return structured_result(await client.edit_workflow_agent_access(workflow_id, enabled))


def register_workflow_metadata_edit_tool(
    registry: ToolRegistry, client: CanvasHttpClient
) -> None:
    registry.register(
        ToolSpec(
            name=WORKFLOW_METADATA_EDIT_TOOL_NAME,
            description=(
                "Update workflow displayName/shortDesc or agent_access enabled state. "
                "Requires confirmation. metadata requires at least one text field; "
                "agent_access requires a boolean enabled value."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": list(WORKFLOW_METADATA_ACTIONS),
                    },
                    "workflow_id": {"type": "string", "minLength": 1},
                    "displayName": {"type": "string"},
                    "shortDesc": {"type": "string"},
                    "enabled": {"type": "boolean"},
                },
                "required": ["action", "workflow_id"],
            },
            requires_confirmation=True,
        ),
        bind_client(client, workflow_metadata_edit),
    )


__all__ = [
    "WORKFLOW_METADATA_EDIT_TOOL_NAME",
    "WORKFLOW_METADATA_ACTIONS",
    "workflow_metadata_edit",
    "register_workflow_metadata_edit_tool",
]
