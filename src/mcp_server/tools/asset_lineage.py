"""资产血缘读取（自造面，只读现有依赖图）。

`inputs` 是直接输入单跳；`upstream` / `downstream` 是递归方向，深度 1～50。
本文件不新增、不删除依赖边，写侧仍由生成与编辑的真实产物记录链负责。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from mcp import types

from mcp_server.client import CanvasHttpClient
from mcp_server.registry import ToolRegistry, ToolSpec, error_result, structured_result
from mcp_server.tools.arguments import required_text
from mcp_server.tools.binding import bind_client

ASSET_LINEAGE_TOOL_NAME: Final = "asset_lineage"
ASSET_LINEAGE_DIRECTIONS: Final = ("inputs", "upstream", "downstream")
RECURSIVE_DIRECTIONS: Final = frozenset({"upstream", "downstream"})
MIN_LINEAGE_DEPTH: Final = 1
MAX_LINEAGE_DEPTH: Final = 50
MIN_ASSET_ID_LENGTH: Final = 1

ASSET_LINEAGE_DESCRIPTION: Final = (
    "Read asset lineage from the current project's dependency graph. `inputs` returns "
    "the direct input assets of a product. `upstream` and `downstream` traverse "
    "recursively and accept an optional `depth` from 1 to 50. Use the real asset ids "
    "returned by asset import, search, generation, or editing tools. This tool is "
    "read-only and does not create or remove dependency edges."
)

ASSET_LINEAGE_INPUT_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "assetId": {
            "type": "string",
            "minLength": MIN_ASSET_ID_LENGTH,
            "description": "要读取其血缘关系的资产 id。",
        },
        "direction": {
            "type": "string",
            "enum": list(ASSET_LINEAGE_DIRECTIONS),
            "description": "inputs 表示直接输入，upstream 与 downstream 表示递归方向。",
        },
        "depth": {
            "type": "integer",
            "minimum": MIN_LINEAGE_DEPTH,
            "maximum": MAX_LINEAGE_DEPTH,
            "description": "遍历深度；仅在 upstream 或 downstream 时有效。",
        },
    },
    "required": ["assetId", "direction"],
}


async def asset_lineage(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> types.CallToolResult:
    asset_id = required_text(arguments, "assetId")
    if asset_id is None:
        return error_result("assetId is required for asset lineage")
    direction = arguments.get("direction")
    if direction not in ASSET_LINEAGE_DIRECTIONS:
        return error_result(f"unsupported asset lineage direction: {direction!r}")
    depth = arguments.get("depth")
    if direction == "inputs" and depth is not None:
        return error_result("depth is only valid for upstream or downstream")
    if direction not in RECURSIVE_DIRECTIONS:
        depth = None
    payload = await client.get_asset_lineage(asset_id, direction, depth=depth)
    return structured_result({"direction": direction, **payload})


def register_asset_lineage_tool(
    registry: ToolRegistry, client: CanvasHttpClient
) -> None:
    registry.register(
        ToolSpec(
            name=ASSET_LINEAGE_TOOL_NAME,
            description=ASSET_LINEAGE_DESCRIPTION,
            input_schema=ASSET_LINEAGE_INPUT_SCHEMA,
        ),
        bind_client(client, asset_lineage),
    )


__all__ = [
    "ASSET_LINEAGE_DESCRIPTION",
    "ASSET_LINEAGE_INPUT_SCHEMA",
    "ASSET_LINEAGE_TOOL_NAME",
    "asset_lineage",
    "register_asset_lineage_tool",
]
