"""画布文档的共享只读助手。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from mcp_server.errors import CanvasResponseShapeError


def find_canvas_node(canvas: Mapping[str, Any], node_id: str) -> dict[str, Any] | None:
    nodes = canvas.get("nodes")
    if not isinstance(nodes, list):
        raise CanvasResponseShapeError(
            context="GET /api/canvas", detail="expected nodes to be an array"
        )
    for node in nodes:
        if isinstance(node, dict) and node.get("id") == node_id:
            return node
    return None


def require_canvas_node(canvas: Mapping[str, Any], node_id: str) -> dict[str, Any]:
    node = find_canvas_node(canvas, node_id)
    if node is None:
        raise ValueError(f"Canvas node not found: {node_id}")
    return node


__all__ = ["find_canvas_node", "require_canvas_node"]
