"""agent ComfyUI 运行时管理：只读状态与确认安装／启动／停止分开。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from mcp import types

from mcp_server.client import CanvasHttpClient
from mcp_server.registry import ToolRegistry, ToolSpec, error_result, structured_result
from mcp_server.tools.binding import bind_client

COMFYUI_RUNTIME_TOOL_NAME: Final = "comfyui_runtime"
COMFYUI_RUNTIME_EDIT_TOOL_NAME: Final = "comfyui_runtime_edit"
COMFYUI_RUNTIME_WRITE_ACTIONS: Final = ("install", "start", "stop")


async def comfyui_runtime(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> types.CallToolResult:
    if arguments.get("action") != "status":
        return error_result("comfyui_runtime only supports action=status")
    snapshot = await client.get_comfyui_runtime_status()
    return structured_result({"action": "status", "snapshot": snapshot})


async def comfyui_runtime_edit(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> types.CallToolResult:
    action = arguments.get("action")
    if action not in COMFYUI_RUNTIME_WRITE_ACTIONS:
        return error_result(f"unsupported ComfyUI runtime action: {action!r}")
    receipt = await client.edit_comfyui_runtime(action)
    return structured_result({"action": action, "receipt": receipt})


def register_comfyui_runtime_tools(
    registry: ToolRegistry, client: CanvasHttpClient
) -> None:
    registry.register(
        ToolSpec(
            name=COMFYUI_RUNTIME_TOOL_NAME,
            description=(
                "Read whether the ComfyUI runtime is installed and running. Read-only; "
                "does not install, start, or stop anything."
            ),
            input_schema={
                "type": "object",
                "properties": {"action": {"type": "string", "enum": ["status"]}},
                "required": ["action"],
            },
        ),
        bind_client(client, comfyui_runtime),
    )
    registry.register(
        ToolSpec(
            name=COMFYUI_RUNTIME_EDIT_TOOL_NAME,
            description=(
                "Install, start, or stop the ComfyUI runtime. Requires confirmation "
                "and the existing runtime action credential; no arbitrary process command "
                "is accepted."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": list(COMFYUI_RUNTIME_WRITE_ACTIONS),
                    },
                },
                "required": ["action"],
            },
            requires_confirmation=True,
        ),
        bind_client(client, comfyui_runtime_edit),
    )


__all__ = [
    "COMFYUI_RUNTIME_TOOL_NAME",
    "COMFYUI_RUNTIME_EDIT_TOOL_NAME",
    "COMFYUI_RUNTIME_WRITE_ACTIONS",
    "comfyui_runtime",
    "comfyui_runtime_edit",
    "register_comfyui_runtime_tools",
]
