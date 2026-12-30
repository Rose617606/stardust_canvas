"""agent 项目资产整理：移动、复制、删除统一走确认写与现有文件路由。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from mcp import types

from mcp_server.client import CanvasHttpClient
from mcp_server.registry import ToolRegistry, ToolSpec, error_result, structured_result
from mcp_server.tools.arguments import required_text
from mcp_server.tools.binding import bind_client

PROJECT_ASSET_EDIT_TOOL_NAME: Final = "project_asset_edit"
PROJECT_ASSET_EDIT_ACTIONS: Final = ("move", "duplicate", "delete")


def _valid_paths(value: Any) -> bool:
    return (
        isinstance(value, list)
        and bool(value)
        and all(isinstance(item, str) and bool(item.strip()) for item in value)
    )


async def project_asset_edit(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> types.CallToolResult:
    action = arguments.get("action")
    if action not in PROJECT_ASSET_EDIT_ACTIONS:
        return error_result(f"unsupported project asset action: {action!r}")
    paths = arguments.get("paths")
    if not _valid_paths(paths):
        return error_result("paths must be a non-empty array of non-empty strings")
    target = arguments.get("target")
    if action == "move":
        target = required_text(arguments, "target")
        if target is None:
            return error_result("target is required for project asset move")
    elif "target" in arguments:
        return error_result(f"target is not accepted for project asset {action}")
    receipt = await client.edit_project_assets(action, paths, target)
    return structured_result({"action": action, "receipt": receipt})


def register_project_asset_edit_tool(
    registry: ToolRegistry, client: CanvasHttpClient
) -> None:
    registry.register(
        ToolSpec(
            name=PROJECT_ASSET_EDIT_TOOL_NAME,
            description=(
                "Move, duplicate, or delete files in the current project. Requires "
                "confirmation. paths is a non-empty array of project-relative paths; "
                "move also requires target (use . for the project root). The existing "
                "server route handles vault references and trash behavior."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": list(PROJECT_ASSET_EDIT_ACTIONS),
                    },
                    "paths": {
                        "type": "array",
                        "items": {"type": "string", "minLength": 1},
                        "minItems": 1,
                    },
                    "target": {
                        "type": "string",
                        "description": "仅 move 操作的目标目录；. 表示项目根目录。",
                    },
                },
                "required": ["action", "paths"],
            },
            requires_confirmation=True,
        ),
        bind_client(client, project_asset_edit),
    )


__all__ = [
    "PROJECT_ASSET_EDIT_TOOL_NAME",
    "PROJECT_ASSET_EDIT_ACTIONS",
    "project_asset_edit",
    "register_project_asset_edit_tool",
]
