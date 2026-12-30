"""agent 模型包管理：只读状态与确认安装／取消分离，不在工具层编造下载进度。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from mcp import types

from mcp_server.client import CanvasHttpClient
from mcp_server.registry import ToolRegistry, ToolSpec, error_result, structured_result
from mcp_server.tools.binding import bind_client

MODEL_PACKS_TOOL_NAME: Final = "model_packs"
MODEL_PACK_EDIT_TOOL_NAME: Final = "model_pack_edit"
MODEL_PACK_WRITE_ACTIONS: Final = ("install", "cancel")


def _valid_pack_ids(value: Any) -> bool:
    return (
        isinstance(value, list)
        and bool(value)
        and all(isinstance(item, str) and bool(item.strip()) for item in value)
    )


async def model_packs(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> types.CallToolResult:
    if arguments.get("action") != "status":
        return error_result("model_packs only supports action=status")
    snapshot = await client.get_model_pack_status()
    return structured_result({"action": "status", "snapshot": snapshot})


async def model_pack_edit(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> types.CallToolResult:
    action = arguments.get("action")
    if action not in MODEL_PACK_WRITE_ACTIONS:
        return error_result(f"unsupported model pack action: {action!r}")
    if action == "cancel":
        if "packs" in arguments:
            return error_result("cancel does not accept packs")
        receipt = await client.cancel_model_pack_install()
    else:
        packs = arguments.get("packs")
        if "packs" in arguments and not _valid_pack_ids(packs):
            return error_result("packs must be a non-empty array of non-empty strings")
        receipt = await client.install_model_packs(packs)
    return structured_result({"action": action, "receipt": receipt})


def register_model_pack_tools(registry: ToolRegistry, client: CanvasHttpClient) -> None:
    registry.register(
        ToolSpec(
            name=MODEL_PACKS_TOOL_NAME,
            description=(
                "Read the real model-pack status, including missing files and the current "
                "install/cancel operation. Read-only; no download is started."
            ),
            input_schema={
                "type": "object",
                "properties": {"action": {"type": "string", "enum": ["status"]}},
                "required": ["action"],
            },
        ),
        bind_client(client, model_packs),
    )
    registry.register(
        ToolSpec(
            name=MODEL_PACK_EDIT_TOOL_NAME,
            description=(
                "Install missing model packs or cancel the current install. Requires "
                "confirmation. install accepts an optional non-empty packs array; omitting "
                "it selects the backend's full manifest. cancel accepts no packs."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": list(MODEL_PACK_WRITE_ACTIONS),
                    },
                    "packs": {
                        "type": "array",
                        "items": {"type": "string", "minLength": 1},
                        "minItems": 1,
                        "description": "可选的 pack id 列表，仅在 install 时使用。",
                    },
                },
                "required": ["action"],
            },
            requires_confirmation=True,
        ),
        bind_client(client, model_pack_edit),
    )


__all__ = [
    "MODEL_PACKS_TOOL_NAME",
    "MODEL_PACK_EDIT_TOOL_NAME",
    "MODEL_PACK_WRITE_ACTIONS",
    "model_packs",
    "model_pack_edit",
    "register_model_pack_tools",
]
