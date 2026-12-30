"""执行快照（自造面，只读派生）。

以一次画布读取的版本为锚，组合节点、连边、直接输入资产与执行字段。
这不是独立的历史数据库，也不冒充实时任务轮询；实时进度仍走原有状态工具。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from mcp import types

from mcp_server.client import CanvasHttpClient
from mcp_server.errors import CanvasResponseShapeError
from mcp_server.registry import ToolRegistry, ToolSpec, error_result, structured_result
from mcp_server.tools.arguments import required_text
from mcp_server.tools.binding import bind_client
from mcp_server.tools.canvas_document import require_canvas_node

EXECUTION_SNAPSHOT_TOOL_NAME: Final = "execution_snapshot"
MEDIA_NODE_TYPES: Final = frozenset({"image", "video", "audio"})
EXECUTION_FIELD_NAMES: Final = (
    "status",
    "taskId",
    "generationAttemptId",
    "cloudTaskId",
    "providerTaskId",
    "backend",
)
RESULT_FIELD_NAMES: Final = ("path", "name")
MIN_NODE_ID_LENGTH: Final = 1

EXECUTION_SNAPSHOT_DESCRIPTION: Final = (
    "Read a point-in-time execution snapshot for an existing image, video, or audio "
    "node. The result is anchored to the current canvas version and connects direct "
    "input assets, source node ids, selected workflow, scalar params, task receipt "
    "fields currently stored on the node, and the current result path/name. Missing "
    "execution or result fields are omitted rather than fabricated. This is a derived "
    "snapshot, not a separate history database or a live polling API; use the existing "
    "generation/ComfyUI status tools for live progress."
)

EXECUTION_SNAPSHOT_INPUT_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "nodeId": {
            "type": "string",
            "minLength": MIN_NODE_ID_LENGTH,
            "description": "要读取执行快照的既有媒体节点 id。",
        }
    },
    "required": ["nodeId"],
}


def _source_node_ids(canvas: Mapping[str, Any], node_id: str) -> list[str]:
    edges = canvas.get("edges")
    if not isinstance(edges, list):
        raise CanvasResponseShapeError(
            context="GET /api/canvas", detail="expected edges to be an array"
        )
    return [
        edge["source"]
        for edge in edges
        if isinstance(edge, Mapping)
        and edge.get("target") == node_id
        and isinstance(edge.get("source"), str)
    ]


def _current_result(data: Mapping[str, Any]) -> dict[str, str]:
    return {
        key: data[key]
        for key in RESULT_FIELD_NAMES
        if isinstance(data.get(key), str) and data[key]
    }


async def execution_snapshot(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> types.CallToolResult:
    node_id = required_text(arguments, "nodeId")
    if node_id is None:
        return error_result("nodeId is required for execution snapshot")
    canvas, canvas_version = await client.read_canvas_snapshot()
    try:
        node = require_canvas_node(canvas, node_id)
    except ValueError as error:
        return error_result(str(error))
    node_type = node.get("type")
    if node_type not in MEDIA_NODE_TYPES:
        return error_result("execution snapshot supports only image, video, and audio nodes")

    data = node.get("data", {})
    if not isinstance(data, Mapping):
        raise CanvasResponseShapeError(
            context="GET /api/canvas", detail=f"node {node_id} data is not an object"
        )
    params = data.get("params", {})
    if not isinstance(params, Mapping):
        raise CanvasResponseShapeError(
            context="GET /api/canvas", detail=f"node {node_id} params is not an object"
        )

    asset_id = node.get("assetId")
    inputs: list[Any] = []
    if isinstance(asset_id, str) and asset_id:
        lineage = await client.get_asset_lineage(asset_id, "inputs")
        lineage_inputs = lineage.get("inputs")
        if not isinstance(lineage_inputs, list):
            raise CanvasResponseShapeError(
                context="GET /api/dependencies/{asset_id}/inputs",
                detail="expected inputs to be an array",
            )
        inputs = lineage_inputs

    return structured_result(
        {
            "nodeId": node_id,
            "nodeType": node_type,
            "assetId": asset_id if isinstance(asset_id, str) else None,
            "canvasVersion": canvas_version,
            "sourceNodeIds": _source_node_ids(canvas, node_id),
            "inputs": inputs,
            "prompt": data.get("prompt"),
            "modelId": data.get("model_id"),
            "params": dict(params),
            "execution": {
                key: data[key] for key in EXECUTION_FIELD_NAMES if key in data
            },
            "result": _current_result(data),
        }
    )


def register_execution_snapshot_tool(
    registry: ToolRegistry, client: CanvasHttpClient
) -> None:
    registry.register(
        ToolSpec(
            name=EXECUTION_SNAPSHOT_TOOL_NAME,
            description=EXECUTION_SNAPSHOT_DESCRIPTION,
            input_schema=EXECUTION_SNAPSHOT_INPUT_SCHEMA,
        ),
        bind_client(client, execution_snapshot),
    )


__all__ = [
    "EXECUTION_SNAPSHOT_DESCRIPTION",
    "EXECUTION_SNAPSHOT_INPUT_SCHEMA",
    "EXECUTION_SNAPSHOT_TOOL_NAME",
    "execution_snapshot",
    "register_execution_snapshot_tool",
]
