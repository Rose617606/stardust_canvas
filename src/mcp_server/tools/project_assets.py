"""agent 当前项目资产清单：只读文件与目录，不接受项目外路径。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from mcp import types

from mcp_server.client import CanvasHttpClient
from mcp_server.registry import ToolRegistry, ToolSpec, error_result, structured_result
from mcp_server.tools.binding import bind_client

PROJECT_ASSETS_TOOL_NAME: Final = "project_assets"
PROJECT_ASSET_TYPES: Final = ("image", "video", "audio", "text", "file")
PROJECT_ASSET_SORTS: Final = ("time", "name")


async def project_assets(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> types.CallToolResult:
    if arguments.get("action") != "list":
        return error_result("project_assets only supports action=list")
    type_filter = arguments.get("type")
    sort = arguments.get("sort")
    if type_filter is not None and type_filter not in PROJECT_ASSET_TYPES:
        return error_result(f"unsupported project asset type: {type_filter!r}")
    if sort is not None and sort not in PROJECT_ASSET_SORTS:
        return error_result(f"unsupported project asset sort: {sort!r}")
    payload = await client.list_project_assets(type_filter=type_filter, sort=sort)
    return structured_result({"action": "list", **payload})


def register_project_assets_tool(
    registry: ToolRegistry, client: CanvasHttpClient
) -> None:
    registry.register(
        ToolSpec(
            name=PROJECT_ASSETS_TOOL_NAME,
            description=(
                "List files and folders in the current project, optionally filtered by "
                "image/video/audio/text/file and sorted by time/name. Read-only; "
                "does not accept paths outside the current project."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list"]},
                    "type": {"type": "string", "enum": list(PROJECT_ASSET_TYPES)},
                    "sort": {"type": "string", "enum": list(PROJECT_ASSET_SORTS)},
                },
                "required": ["action"],
            },
        ),
        bind_client(client, project_assets),
    )


__all__ = [
    "PROJECT_ASSETS_TOOL_NAME",
    "PROJECT_ASSET_TYPES",
    "PROJECT_ASSET_SORTS",
    "project_assets",
    "register_project_assets_tool",
]
