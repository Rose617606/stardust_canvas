"""工作流执行前预检（自造面，薄接现有 preflight 路由）。

只读检查，不提交生成、不改工作流。ready:false 是有效的预检结果，
issues 必须原样交给 agent；说明书或路由失败不能伪报 ready。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from mcp import types

from mcp_server.client import CanvasHttpClient
from mcp_server.registry import ToolRegistry, ToolSpec, error_result, structured_result
from mcp_server.tools.arguments import required_text
from mcp_server.tools.binding import bind_client

WORKFLOW_PREFLIGHT_TOOL_NAME: Final = "workflow_preflight"
MAX_PREFLIGHT_INPUT_VALUES: Final = 100
MIN_PREFLIGHT_INPUT_VALUES: Final = 1
MIN_WORKFLOW_ID_LENGTH: Final = 1
MIN_NODE_INPUT_TEXT_LENGTH: Final = 1

WORKFLOW_PREFLIGHT_DESCRIPTION: Final = (
    "Preflight a curated ComfyUI workflow before execution. Checks the executable "
    "graph's required media inputs using the real object-info catalog and returns "
    "`ready`, specific `issues`, `model_dependencies`, and effective input values. "
    "Optionally provide `repair_operations` to test candidate assets on a temporary "
    "copy, or `input_values` for scalar parameters. `ready:false` is a successful "
    "preflight that found missing inputs, not a tool error. This tool never submits "
    "generation or mutates the stored workflow."
)

PREFLIGHT_SCALAR_VALUE_SCHEMA: Final[dict[str, Any]] = {
    "anyOf": [
        {"type": "string"},
        {"type": "number"},
        {"type": "boolean"},
        {"type": "null"},
    ]
}

WORKFLOW_PREFLIGHT_INPUT_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "workflow_id": {
            "type": "string",
            "minLength": MIN_WORKFLOW_ID_LENGTH,
            "description": "要预检的精选工作流 id。",
        },
        "repair_operations": {
            "type": "array",
            "minItems": MIN_PREFLIGHT_INPUT_VALUES,
            "maxItems": MAX_PREFLIGHT_INPUT_VALUES,
            "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "enum": ["set_node_parameter"]},
                    "node_id": {"type": "string", "minLength": MIN_NODE_INPUT_TEXT_LENGTH},
                    "parameter": {"type": "string", "minLength": MIN_NODE_INPUT_TEXT_LENGTH},
                    "value": PREFLIGHT_SCALAR_VALUE_SCHEMA,
                },
                "required": ["type", "node_id", "parameter", "value"],
            },
            "description": "set_node_parameter 类型的修复，只应用在临时预检副本上。",
        },
        "input_values": {
            "type": "array",
            "minItems": MIN_PREFLIGHT_INPUT_VALUES,
            "maxItems": MAX_PREFLIGHT_INPUT_VALUES,
            "items": {
                "type": "object",
                "properties": {
                    "node_id": {"type": "string", "minLength": MIN_NODE_INPUT_TEXT_LENGTH},
                    "parameter": {"type": "string", "minLength": MIN_NODE_INPUT_TEXT_LENGTH},
                    "value": PREFLIGHT_SCALAR_VALUE_SCHEMA,
                },
                "required": ["node_id", "parameter", "value"],
            },
            "description": "运行预检前要应用的候选节点输入。",
        },
    },
    "required": ["workflow_id"],
}


async def workflow_preflight(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> types.CallToolResult:
    workflow_id = required_text(arguments, "workflow_id")
    if workflow_id is None:
        return error_result("workflow_id is required for preflight")
    input_values = arguments.get("input_values")
    repair_operations = arguments.get("repair_operations")
    if input_values is not None and not isinstance(input_values, list):
        return error_result("input_values must be an array")
    if repair_operations is not None and not isinstance(repair_operations, list):
        return error_result("repair_operations must be an array")
    payload = await client.preflight_workflow(
        workflow_id,
        input_values=input_values,
        repair_operations=repair_operations,
    )
    return structured_result(payload)


def register_workflow_preflight_tool(
    registry: ToolRegistry, client: CanvasHttpClient
) -> None:
    registry.register(
        ToolSpec(
            name=WORKFLOW_PREFLIGHT_TOOL_NAME,
            description=WORKFLOW_PREFLIGHT_DESCRIPTION,
            input_schema=WORKFLOW_PREFLIGHT_INPUT_SCHEMA,
        ),
        bind_client(client, workflow_preflight),
    )


__all__ = [
    "WORKFLOW_PREFLIGHT_DESCRIPTION",
    "WORKFLOW_PREFLIGHT_INPUT_SCHEMA",
    "WORKFLOW_PREFLIGHT_TOOL_NAME",
    "register_workflow_preflight_tool",
    "workflow_preflight",
]
