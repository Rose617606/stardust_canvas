r"""既有媒体节点更新与类型连线（自造面）。

只改 `data.prompt` 与合并 `data.params`，不开放任意 data 写；
只新增与前端手连一致的 `default` 边，不删除节点或边。
两路都用当前画布版本做 CAS 保存，旧草稿不能覆盖别人的新修改。
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, Final

from mcp import types

from mcp_server.client import CanvasHttpClient
from mcp_server.errors import CanvasResponseShapeError
from mcp_server.registry import ToolRegistry, ToolSpec, error_result, structured_result
from mcp_server.tools.arguments import required_text
from mcp_server.tools.binding import bind_client
from mcp_server.tools.canvas_document import require_canvas_node
from mcp_server.tools.edit_history import AgentEditHistory, capture_before_data

NODE_TOOL_NAME: Final = "node"
NODE_ACTIONS: Final = ("update", "connect")
MEDIA_NODE_TYPES: Final = frozenset({"image", "video", "audio"})
DEFAULT_EDGE_TYPE: Final = "default"
EDGE_KEY_SEPARATOR: Final = "->"
MAX_UPDATE_PARAM_KEYS: Final = 50
MIN_NODE_ID_LENGTH: Final = 1

# agent 侧按真实创作输入收窄；前端手连的禁自连／重复／组端点规则全部保留。
CONNECTION_TARGETS_BY_SOURCE: Final[Mapping[str, frozenset[str]]] = {
    "text": MEDIA_NODE_TYPES,
    "image": frozenset({"image", "video"}),
    "video": frozenset({"video"}),
    "audio": frozenset({"audio", "video"}),
}

NODE_DESCRIPTION: Final = (
    "Update an existing image, video, or audio node, or connect two existing nodes. "
    "For `update`, provide `nodeId` plus `prompt` and/or scalar `params`; params are "
    "merged without dropping existing keys. `modelId` selects a curated workflow only "
    "when its declared mediaType matches the node. Text documents must use the text "
    "editing tools. For `connect`, "
    "provide `sourceNodeId` and `targetNodeId`. Text can feed any media node, images "
    "can feed image/video nodes, videos can feed video nodes, and audio can feed "
    "audio/video nodes. Self-links, duplicates, missing nodes, and group endpoints "
    "are rejected. Both operations save with the current canvas version credential."
)

NODE_INPUT_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": list(NODE_ACTIONS),
            "description": "更新节点内容与 params，或新增一条派生连接。",
        },
        "nodeId": {
            "type": "string",
            "minLength": MIN_NODE_ID_LENGTH,
            "description": "既有媒体节点 id；执行 update 时必填。",
        },
        "prompt": {
            "type": "string",
            "description": "执行 update 时的新 prompt 文本；传入空字符串会将其清空。",
        },
        "modelId": {
            "type": "string",
            "minLength": MIN_NODE_ID_LENGTH,
            "description": "精选工作流 id，其 mediaType 必须与该媒体节点一致。",
        },
        "params": {
            "type": "object",
            "description": "要合并进现有 params 对象的标量引擎参数。",
        },
        "sourceNodeId": {
            "type": "string",
            "minLength": MIN_NODE_ID_LENGTH,
            "description": "既有的源节点 id；执行 connect 时必填。",
        },
        "targetNodeId": {
            "type": "string",
            "minLength": MIN_NODE_ID_LENGTH,
            "description": "既有的目标节点 id；执行 connect 时必填。",
        },
    },
    "required": ["action"],
}


def _validate_params(params: Mapping[str, Any]) -> None:
    if len(params) > MAX_UPDATE_PARAM_KEYS:
        raise ValueError(f"params accepts at most {MAX_UPDATE_PARAM_KEYS} keys")
    for key, value in params.items():
        if not isinstance(key, str) or not key.strip():
            raise ValueError("params keys must be non-empty strings")
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("params numbers must be finite")
        if not isinstance(value, (str, int, float, bool)):
            raise ValueError("params values must be string, number, or boolean")


def _select_workflow(
    payload: Mapping[str, Any], model_id: str, node_type: str
) -> None:
    workflows = payload.get("workflows")
    if not isinstance(workflows, list):
        raise CanvasResponseShapeError(
            context="GET /api/canvas/workflows", detail="expected workflows to be an array"
        )
    selected = next(
        (
            workflow
            for workflow in workflows
            if isinstance(workflow, Mapping) and workflow.get("workflowId") == model_id
        ),
        None,
    )
    if selected is None:
        raise ValueError(f"工作流不存在：{model_id}")
    # P-474：禁用条目**不静默过滤**（过滤掉会退化成 "not found"，用户看不出
    # "没有"还是"关了"）。缺键按启用处理——旧清单/本地行没有这一格。
    if selected.get("enabled") is False:
        raise ValueError(f"工作流 {model_id} 已被禁用")
    media_type = selected.get("mediaType")
    if not isinstance(media_type, str) or not media_type:
        raise ValueError(f"workflow {model_id} does not declare mediaType")
    if media_type != node_type:
        raise ValueError(
            f"workflow {model_id} has mediaType {media_type}; node requires {node_type}"
        )


async def _update_node(
    client: CanvasHttpClient,
    arguments: Mapping[str, Any],
    edit_history: AgentEditHistory | None = None,
) -> types.CallToolResult:
    node_id = required_text(arguments, "nodeId")
    if node_id is None:
        return error_result("nodeId is required for node update")
    has_prompt = "prompt" in arguments
    has_model = "modelId" in arguments
    params = arguments.get("params")
    if not has_prompt and not has_model and params is None:
        return error_result("provide prompt, params, or modelId for node update")
    if params is not None and not isinstance(params, Mapping):
        return error_result("params must be an object")

    canvas, base_version = await client.read_canvas_snapshot()
    try:
        node = require_canvas_node(canvas, node_id)
        node_type = node.get("type")
        if node_type not in MEDIA_NODE_TYPES:
            return error_result(
                "node update supports only image, video, and audio nodes; "
                "use the text/table editing tools for other node types"
            )
        if has_model:
            model_id = required_text(arguments, "modelId")
            if model_id is None:
                return error_result("modelId must be a non-empty string")
            workflow_payload = await client.list_generation_workflows()
            _select_workflow(workflow_payload, model_id, str(node_type))
        data = node.get("data", {})
        if not isinstance(data, dict):
            raise CanvasResponseShapeError(
                context="GET /api/canvas", detail=f"node {node_id} data is not an object"
            )
        before_data = capture_before_data(data) if edit_history is not None else None
        updated_fields: list[str] = []
        if has_prompt:
            prompt = arguments.get("prompt")
            if not isinstance(prompt, str):
                return error_result("prompt must be a string")
            data["prompt"] = prompt
            updated_fields.append("prompt")
        if params is not None:
            _validate_params(params)
            existing_params = data.get("params", {})
            if not isinstance(existing_params, dict):
                raise CanvasResponseShapeError(
                    context="GET /api/canvas", detail=f"node {node_id} params is not an object"
                )
            # Why 合并且不整换：时长、种子等参数分散在不同控件，整换会静默删掉别人那格。
            data["params"] = {**existing_params, **params}
            updated_fields.append("params")
        if has_model:
            data["model_id"] = model_id
            updated_fields.append("modelId")
        node["data"] = data
    except ValueError as error:
        return error_result(str(error))

    workspace_dir = await client.get_workspace_dir() if edit_history is not None else None
    receipt = await client.save_canvas(canvas, base_version)
    if edit_history is not None and before_data is not None and workspace_dir is not None:
        edit_history.record_update(workspace_dir, node_id, before_data)
    return structured_result(
        {
            "action": "update",
            "nodeId": node_id,
            "updatedFields": updated_fields,
            "save": receipt,
        }
    )


async def _connect_nodes(
    client: CanvasHttpClient,
    arguments: Mapping[str, Any],
    edit_history: AgentEditHistory | None = None,
) -> types.CallToolResult:
    source_id = required_text(arguments, "sourceNodeId")
    target_id = required_text(arguments, "targetNodeId")
    if source_id is None or target_id is None:
        return error_result("sourceNodeId and targetNodeId are required for connect")
    if source_id == target_id:
        return error_result("connection source and target must differ")

    canvas, base_version = await client.read_canvas_snapshot()
    try:
        source = require_canvas_node(canvas, source_id)
        target = require_canvas_node(canvas, target_id)
    except ValueError as error:
        return error_result(str(error))
    source_type = source.get("type")
    target_type = target.get("type")
    if source_type == "group" or target_type == "group":
        return error_result("group nodes cannot be connection endpoints")
    allowed_targets = CONNECTION_TARGETS_BY_SOURCE.get(str(source_type), frozenset())
    if target_type not in allowed_targets:
        return error_result(f"unsupported connection: {source_type} -> {target_type}")

    edges = canvas.get("edges")
    if not isinstance(edges, list):
        raise CanvasResponseShapeError(
            context="GET /api/canvas", detail="expected edges to be an array"
        )
    if any(
        isinstance(edge, Mapping)
        and edge.get("source") == source_id
        and edge.get("target") == target_id
        for edge in edges
    ):
        return error_result(f"连接已存在：{source_id}->{target_id}")
    edge = {
        "id": f"{source_id}{EDGE_KEY_SEPARATOR}{target_id}",
        "source": source_id,
        "target": target_id,
        "type": DEFAULT_EDGE_TYPE,
        "data": {},
    }
    edges.append(edge)
    workspace_dir = await client.get_workspace_dir() if edit_history is not None else None
    receipt = await client.save_canvas(canvas, base_version)
    if edit_history is not None and workspace_dir is not None:
        edit_history.record_connect(workspace_dir, target_id, edge["id"])
    return structured_result({"action": "connect", "edge": edge, "save": receipt})


async def node(
    client: CanvasHttpClient,
    arguments: Mapping[str, Any],
    edit_history: AgentEditHistory | None = None,
) -> types.CallToolResult:
    action = arguments.get("action")
    if action == "update":
        return await _update_node(client, arguments, edit_history)
    if action == "connect":
        return await _connect_nodes(client, arguments, edit_history)
    return error_result(f"unsupported node action: {action!r}")


def register_node_tool(
    registry: ToolRegistry,
    client: CanvasHttpClient,
    edit_history: AgentEditHistory | None = None,
) -> None:
    registry.register(
        ToolSpec(
            name=NODE_TOOL_NAME,
            description=NODE_DESCRIPTION,
            input_schema=NODE_INPUT_SCHEMA,
        ),
        bind_client(client, lambda client, arguments: node(client, arguments, edit_history)),
    )


__all__ = ["NODE_DESCRIPTION", "NODE_INPUT_SCHEMA", "NODE_TOOL_NAME", "node", "register_node_tool"]
