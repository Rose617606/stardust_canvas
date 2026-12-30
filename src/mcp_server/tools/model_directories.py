"""agent 模型目录管理：只读查看与确认写记录分开，避免查询也被确认门拦截。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from mcp import types

from mcp_server.client import CanvasHttpClient
from mcp_server.registry import ToolRegistry, ToolSpec, error_result, structured_result
from mcp_server.tools.arguments import required_text
from mcp_server.tools.binding import bind_client

MODEL_DIRECTORIES_TOOL_NAME: Final = "model_directories"
MODEL_DIRECTORY_EDIT_TOOL_NAME: Final = "model_directory_edit"
MODEL_DIRECTORY_WRITE_ACTIONS: Final = ("add", "remove")


async def model_directories(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> types.CallToolResult:
    if arguments.get("action") != "list":
        return error_result("model_directories only supports action=list")
    snapshot = await client.get_model_directories()
    return structured_result({"action": "list", **snapshot})


async def model_directory_edit(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> types.CallToolResult:
    action = arguments.get("action")
    if action not in MODEL_DIRECTORY_WRITE_ACTIONS:
        return error_result(f"unsupported model directory action: {action!r}")
    path = required_text(arguments, "path")
    if path is None:
        return error_result("path is required for model directory edit")
    snapshot = await client.edit_model_directory(action, path)
    return structured_result({"action": action, **snapshot})


def register_model_directory_tools(
    registry: ToolRegistry, client: CanvasHttpClient
) -> None:
    registry.register(
        ToolSpec(
            name=MODEL_DIRECTORIES_TOOL_NAME,
            description=(
                "List registered, bundled, and detected model directories in the current "
                "runtime. Read-only; use model_directory_edit for confirmed add/remove."
            ),
            input_schema={
                "type": "object",
                "properties": {"action": {"type": "string", "enum": ["list"]}},
                "required": ["action"],
            },
        ),
        bind_client(client, model_directories),
    )
    registry.register(
        ToolSpec(
            name=MODEL_DIRECTORY_EDIT_TOOL_NAME,
            description=(
                "Add or remove one model-directory registration in the current runtime. "
                "Requires confirmation. remove only removes the registration and never "
                "deletes model files from disk."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": list(MODEL_DIRECTORY_WRITE_ACTIONS),
                    },
                    "path": {
                        "type": "string",
                        "description": "要新增或取消登记的模型目录路径。",
                    },
                },
                "required": ["action", "path"],
            },
            requires_confirmation=True,
        ),
        bind_client(client, model_directory_edit),
    )


__all__ = [
    "MODEL_DIRECTORIES_TOOL_NAME",
    "MODEL_DIRECTORY_EDIT_TOOL_NAME",
    "MODEL_DIRECTORY_WRITE_ACTIONS",
    "model_directories",
    "model_directory_edit",
    "register_model_directory_tools",
]
