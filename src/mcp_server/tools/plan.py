"""创作计划与阶段状态（自造面，项目记忆承载）。

每个项目一份当前计划，正文带 revision；更新必须提供刚读到的 expectedRevision，
避免旧窗口静默覆盖新计划。没有计划是正常状态，不伪造空目标或空阶段。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, Final

from mcp import types

from mcp_server.client import CanvasHttpClient
from mcp_server.errors import CanvasResponseShapeError, CanvasRouteError
from mcp_server.registry import ToolRegistry, ToolSpec, error_result, structured_result
from mcp_server.tools.arguments import required_text
from mcp_server.tools.binding import bind_client
from mcp_server.tools.canvas_document import require_canvas_node

PLAN_TOOL_NAME: Final = "plan"
PLAN_MEMORY_SCOPE: Final = "project"
PLAN_MEMORY_NAME: Final = "agent-creation-plan"
PLAN_MEMORY_TYPE: Final = "project"
PLAN_STATUSES: Final = ("pending", "in_progress", "completed", "failed")
TERMINAL_PLAN_STATUSES: Final = frozenset({"completed", "failed"})
TASK_ID_FIELD_NAMES: Final = ("taskId", "generationAttemptId", "cloudTaskId", "providerTaskId")
MAX_PLAN_STEPS: Final = 20
MIN_PLAN_STEPS: Final = 1
FIRST_PLAN_REVISION: Final = 1
MIN_PLAN_REVISION: Final = 0
MIN_PLAN_TEXT_LENGTH: Final = 1

PLAN_DESCRIPTION: Final = (
    "Read or replace the current project's creation plan. `get` returns the goal, "
    "steps, and revision, or `exists:false` when no plan exists. `upsert` requires a "
    "non-empty goal and 1–20 steps with unique ids and at most one in_progress step. "
    "Completed or failed steps require `nodeId` evidence matching the canvas receipt; "
    "an optional `taskId` must match the task id stored on that node. Creating returns "
    "revision 1. Replacing an existing plan requires its current "
    "`expectedRevision`; a missing or stale revision is rejected so an older agent "
    "cannot overwrite newer plan state. Plans are stored in project memory."
)

PLAN_INPUT_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": ["get", "upsert"],
            "description": "读取当前计划，或在校验 revision 后创建或替换计划。",
        },
        "goal": {
            "type": "string",
            "minLength": MIN_PLAN_TEXT_LENGTH,
            "description": "创建目标；upsert 时必填。",
        },
        "steps": {
            "type": "array",
            "minItems": MIN_PLAN_STEPS,
            "maxItems": MAX_PLAN_STEPS,
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "minLength": MIN_PLAN_TEXT_LENGTH},
                    "title": {"type": "string", "minLength": MIN_PLAN_TEXT_LENGTH},
                    "status": {"type": "string", "enum": list(PLAN_STATUSES)},
                    "nodeId": {
                        "type": "string",
                        "minLength": MIN_PLAN_TEXT_LENGTH,
                        "description": "证据节点；状态为 completed 或 failed 的步骤必填。",
                    },
                    "taskId": {
                        "type": "string",
                        "minLength": MIN_PLAN_TEXT_LENGTH,
                        "description": "可选的任务 id，必须与证据节点上记录的任务号一致。",
                    },
                },
                "required": ["id", "title", "status"],
            },
            "description": "计划步骤；upsert 时必填。",
        },
        "expectedRevision": {
            "type": "integer",
            "minimum": MIN_PLAN_REVISION,
            "description": "刚读到的 revision；替换既有计划时必填。",
        },
    },
    "required": ["action"],
}


def _normalize_steps(value: Any) -> list[dict[str, str]]:
    if not isinstance(value, list) or not MIN_PLAN_STEPS <= len(value) <= MAX_PLAN_STEPS:
        raise ValueError(f"steps must contain 1 to {MAX_PLAN_STEPS} items")
    normalized: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    in_progress_count = 0
    for entry in value:
        if not isinstance(entry, Mapping):
            raise ValueError("each plan step must be an object")
        step_id = required_text(entry, "id")
        title = required_text(entry, "title")
        status = entry.get("status")
        if step_id is None or title is None or status not in PLAN_STATUSES:
            raise ValueError("each plan step requires id, title, and a valid status")
        if step_id in seen_ids:
            raise ValueError(f"duplicate plan step id: {step_id}")
        seen_ids.add(step_id)
        if status == "in_progress":
            in_progress_count += 1
        node_id = required_text(entry, "nodeId")
        task_id = required_text(entry, "taskId")
        if "nodeId" in entry and node_id is None:
            raise ValueError("nodeId must be a non-empty string")
        if "taskId" in entry and task_id is None:
            raise ValueError("taskId must be a non-empty string")
        if status in TERMINAL_PLAN_STATUSES and node_id is None:
            raise ValueError(f"{status} steps require nodeId evidence")
        normalized_step = {"id": step_id, "title": title, "status": status}
        if node_id is not None:
            normalized_step["nodeId"] = node_id
        if task_id is not None:
            normalized_step["taskId"] = task_id
        normalized.append(normalized_step)
    if in_progress_count > 1:
        raise ValueError("at most one plan step may be in_progress")
    return normalized


def _node_succeeded(data: Mapping[str, Any]) -> bool:
    result_path = data.get("path")
    return data.get("status") == "succeeded" or (
        isinstance(result_path, str) and bool(result_path)
    )


def _node_failed(data: Mapping[str, Any]) -> bool:
    if data.get("status") == "failed":
        return True
    return any(
        isinstance(data.get(key), str) and bool(data.get(key))
        for key in ("error", "errorMessage", "error_message")
    )


async def _validate_step_evidence(
    client: CanvasHttpClient, steps: list[dict[str, str]]
) -> None:
    if not any("nodeId" in step for step in steps):
        return
    canvas, _canvas_version = await client.read_canvas_snapshot()
    for step in steps:
        node_id = step.get("nodeId")
        if node_id is None:
            continue
        node = require_canvas_node(canvas, node_id)
        data = node.get("data", {})
        if not isinstance(data, Mapping):
            raise CanvasResponseShapeError(
                context="GET /api/canvas", detail=f"node {node_id} data is not an object"
            )
        status = step["status"]
        if status == "completed" and not _node_succeeded(data):
            raise ValueError(f"completed step {step['id']} requires a succeeded node")
        if status == "failed" and not _node_failed(data):
            raise ValueError(f"failed step {step['id']} requires a failed node receipt")
        task_id = step.get("taskId")
        if task_id is not None:
            actual_task_ids = {
                data[key]
                for key in TASK_ID_FIELD_NAMES
                if isinstance(data.get(key), str) and data[key]
            }
            if task_id not in actual_task_ids:
                raise ValueError(f"taskId does not match evidence node {node_id}")


def _validate_plan_document(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise CanvasResponseShapeError(
            context="GET /api/memory/agent-creation-plan", detail="plan body is not an object"
        )
    goal = required_text(value, "goal")
    revision = value.get("revision")
    if goal is None or isinstance(revision, bool) or not isinstance(revision, int) or revision < FIRST_PLAN_REVISION:
        raise CanvasResponseShapeError(
            context="GET /api/memory/agent-creation-plan",
            detail="plan body requires a goal and a positive revision",
        )
    _normalize_steps(value.get("steps"))
    return value


async def _read_plan(client: CanvasHttpClient) -> tuple[dict[str, Any] | None, str | None]:
    try:
        result = await client.read_memory(PLAN_MEMORY_SCOPE, PLAN_MEMORY_NAME)
    except CanvasRouteError as error:
        if error.code == "MEMORY_NOT_FOUND" or error.status_code == 404:
            return None, None
        raise
    body = result.get("body")
    if not isinstance(body, str):
        raise CanvasResponseShapeError(
            context="GET /api/memory/agent-creation-plan", detail="plan body is not text"
        )
    try:
        parsed = json.loads(body)
    except (ValueError, RecursionError) as error:
        raise CanvasResponseShapeError(
            context="GET /api/memory/agent-creation-plan",
            detail=f"plan body is not valid JSON: {error}",
        ) from error
    path = result.get("path")
    return _validate_plan_document(parsed), path if isinstance(path, str) else None


async def plan(client: CanvasHttpClient, arguments: Mapping[str, Any]) -> types.CallToolResult:
    action = arguments.get("action")
    if action == "get":
        existing, path = await _read_plan(client)
        if existing is None:
            return structured_result({"exists": False})
        return structured_result({"exists": True, "plan": existing, "path": path})

    if action != "upsert":
        return error_result(f"unsupported plan action: {action!r}")

    goal = required_text(arguments, "goal")
    if goal is None:
        return error_result("goal is required for plan upsert")
    try:
        steps = _normalize_steps(arguments.get("steps"))
        await _validate_step_evidence(client, steps)
    except ValueError as error:
        return error_result(str(error))

    existing, _path = await _read_plan(client)
    expected = arguments.get("expectedRevision")
    if existing is None:
        if expected is not None and expected != 0:
            return error_result("PLAN_STALE_VERSION: the plan does not exist yet")
        next_revision = FIRST_PLAN_REVISION
    else:
        current_revision = existing["revision"]
        if isinstance(expected, bool) or not isinstance(expected, int) or expected != current_revision:
            return error_result(
                "PLAN_STALE_VERSION: read the current plan and retry with "
                f"expectedRevision {current_revision}"
            )
        next_revision = current_revision + 1

    document = {"goal": goal, "revision": next_revision, "steps": steps}
    written = await client.write_memory(
        {
            "scope": PLAN_MEMORY_SCOPE,
            "name": PLAN_MEMORY_NAME,
            "type": PLAN_MEMORY_TYPE,
            "description": goal,
            "body": json.dumps(document, ensure_ascii=False, separators=(",", ":")),
        }
    )
    return structured_result(
        {"plan": document, "path": written.get("path"), "created": written.get("created")}
    )


def register_plan_tool(registry: ToolRegistry, client: CanvasHttpClient) -> None:
    registry.register(
        ToolSpec(
            name=PLAN_TOOL_NAME,
            description=PLAN_DESCRIPTION,
            input_schema=PLAN_INPUT_SCHEMA,
        ),
        bind_client(client, plan),
    )


__all__ = ["PLAN_DESCRIPTION", "PLAN_INPUT_SCHEMA", "PLAN_TOOL_NAME", "plan", "register_plan_tool"]
