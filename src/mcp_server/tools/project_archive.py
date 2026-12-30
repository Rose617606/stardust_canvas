"""agent 项目 ZIP 归档：确认导出与导入，导入后不自动切换当前项目。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from mcp import types

from mcp_server.client import CanvasHttpClient
from mcp_server.registry import ToolRegistry, ToolSpec, error_result, structured_result
from mcp_server.tools.arguments import required_text
from mcp_server.tools.binding import bind_client

PROJECT_ARCHIVE_TOOL_NAME: Final = "project_archive"
PROJECT_ARCHIVE_ACTIONS: Final = ("export", "import")


async def project_archive(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> types.CallToolResult:
    action = arguments.get("action")
    if action not in PROJECT_ARCHIVE_ACTIONS:
        return error_result(f"unsupported project archive action: {action!r}")
    if action == "export":
        dest_path = None
        if "destPath" in arguments:
            dest_path = required_text(arguments, "destPath")
            if dest_path is None:
                return error_result("destPath must be a non-empty string when provided")
        receipt = await client.export_project_archive(dest_path)
    else:
        zip_path = required_text(arguments, "zipPath")
        if zip_path is None:
            return error_result("zipPath is required for project archive import")
        dest_dir = None
        if "destDir" in arguments:
            dest_dir = required_text(arguments, "destDir")
            if dest_dir is None:
                return error_result("destDir must be a non-empty string when provided")
        receipt = await client.import_project_archive(zip_path, dest_dir)
    return structured_result({"action": action, "receipt": receipt})


def register_project_archive_tool(
    registry: ToolRegistry, client: CanvasHttpClient
) -> None:
    registry.register(
        ToolSpec(
            name=PROJECT_ARCHIVE_TOOL_NAME,
            description=(
                "Export the current project to a ZIP or import one from a filesystem path. "
                "Requires confirmation. export accepts optional destPath; import requires "
                "zipPath and accepts optional destDir. Import does not switch the current project."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": list(PROJECT_ARCHIVE_ACTIONS),
                    },
                    "zipPath": {"type": "string"},
                    "destPath": {"type": "string"},
                    "destDir": {"type": "string"},
                },
                "required": ["action"],
            },
            requires_confirmation=True,
        ),
        bind_client(client, project_archive),
    )


__all__ = [
    "PROJECT_ARCHIVE_TOOL_NAME",
    "PROJECT_ARCHIVE_ACTIONS",
    "project_archive",
    "register_project_archive_tool",
]
