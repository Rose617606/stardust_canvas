r"""agent 编辑历史与撤销（进程内、按项目隔离）。

只覆盖新建节点、类型连线和媒体参数更新。历史不跨项目、不持久化，
真实撤销成功才出栈；它不是重启后的恢复账本。
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final
from uuid import uuid4

from mcp import types

from mcp_server.client import CanvasHttpClient
from mcp_server.registry import ToolRegistry, ToolSpec, error_result, structured_result
from mcp_server.tools.arguments import required_text
from mcp_server.tools.binding import bind_client
from mcp_server.tools.canvas_document import require_canvas_node

EDIT_HISTORY_TOOL_NAME: Final = "edit_history"
EDIT_UNDO_TOOL_NAME: Final = "edit_undo"
MAX_HISTORY_PER_PROJECT: Final = 50
RESTORABLE_DATA_FIELDS: Final = ("prompt", "params", "model_id")


class EditHistoryError(RuntimeError):
    """撤销无法安全成立；调用方保留历史，不假装已经恢复。"""


@dataclass(frozen=True)
class EditOperation:
    history_id: str
    kind: str
    workspace_dir: str
    node_id: str
    edge_id: str | None = None
    before_data: Mapping[str, Mapping[str, Any]] | None = None

    def summary(self) -> dict[str, Any]:
        summary: dict[str, Any] = {
            "historyId": self.history_id,
            "kind": self.kind,
            "nodeId": self.node_id,
        }
        if self.edge_id is not None:
            summary["edgeId"] = self.edge_id
        return summary


class AgentEditHistory:
    """每项目一条 LIFO 栈；只存撤销所需数据，不给列表暴露提示词正文。"""

    def __init__(self) -> None:
        self._by_project: dict[str, list[EditOperation]] = {}

    def _append(self, operation: EditOperation) -> None:
        entries = self._by_project.setdefault(operation.workspace_dir, [])
        entries.append(operation)
        if len(entries) > MAX_HISTORY_PER_PROJECT:
            del entries[: len(entries) - MAX_HISTORY_PER_PROJECT]

    def record_create(self, workspace_dir: str, node_id: str) -> None:
        self._append(EditOperation(uuid4().hex, "create_node", workspace_dir, node_id))

    def record_connect(self, workspace_dir: str, node_id: str, edge_id: str) -> None:
        self._append(
            EditOperation(uuid4().hex, "connect", workspace_dir, node_id, edge_id=edge_id)
        )

    def record_update(
        self,
        workspace_dir: str,
        node_id: str,
        before_data: Mapping[str, Mapping[str, Any]],
    ) -> None:
        self._append(
            EditOperation(
                uuid4().hex,
                "update",
                workspace_dir,
                node_id,
                before_data=copy.deepcopy(before_data),
            )
        )

    def entries(self, workspace_dir: str) -> list[dict[str, Any]]:
        return [operation.summary() for operation in self._by_project.get(workspace_dir, [])]

    def get_for_undo(self, workspace_dir: str, history_id: str | None) -> EditOperation:
        if history_id is not None:
            for operations in self._by_project.values():
                for operation in operations:
                    if operation.history_id == history_id:
                        if operation.workspace_dir != workspace_dir:
                            raise EditHistoryError(
                                "EDIT_HISTORY_PROJECT_MISMATCH: 操作属于另一个项目"
                            )
                        return operation
            raise EditHistoryError("EDIT_HISTORY_NOT_FOUND: 历史记录不存在")
        entries = self._by_project.get(workspace_dir, [])
        if not entries:
            raise EditHistoryError("EDIT_HISTORY_EMPTY: 没有可撤销的 agent 编辑")
        return entries[-1]

    def remove(self, operation: EditOperation) -> None:
        entries = self._by_project.get(operation.workspace_dir, [])
        try:
            entries.remove(operation)
        except ValueError as error:
            raise EditHistoryError(
                "EDIT_HISTORY_NOT_FOUND: 操作已被消费"
            ) from error


def capture_before_data(data: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """只抓三个可恢复字段，并保留“原来有没有这个键”这一区别。"""
    return {
        key: {"present": key in data, "value": copy.deepcopy(data.get(key))}
        for key in RESTORABLE_DATA_FIELDS
    }


async def edit_history(
    client: CanvasHttpClient,
    history: AgentEditHistory,
    arguments: Mapping[str, Any],
) -> types.CallToolResult:
    if arguments.get("action") != "list":
        return error_result("edit_history only supports action=list; use edit_undo to undo")
    workspace_dir = await client.get_workspace_dir()
    return structured_result({"ok": True, "entries": history.entries(workspace_dir)})


async def edit_undo(
    client: CanvasHttpClient,
    history: AgentEditHistory,
    arguments: Mapping[str, Any],
) -> types.CallToolResult:
    if arguments.get("action") != "undo":
        return error_result("edit_undo only supports action=undo")
    workspace_dir = await client.get_workspace_dir()
    history_id = required_text(arguments, "historyId")
    try:
        operation = history.get_for_undo(workspace_dir, history_id)
        if operation.kind == "create_node":
            canvas, _ = await client.read_canvas_snapshot()
            require_canvas_node(canvas, operation.node_id)
            receipt = await client.delete_nodes([operation.node_id])
            if isinstance(receipt, Mapping) and receipt.get("ok") is False:
                raise EditHistoryError("EDIT_HISTORY_UNDO_FAILED: 删除节点被拒绝")
        elif operation.kind == "connect":
            canvas, base_version = await client.read_canvas_snapshot()
            edges = canvas.get("edges")
            if not isinstance(edges, list) or not any(
                isinstance(edge, Mapping) and edge.get("id") == operation.edge_id
                for edge in edges
            ):
                raise EditHistoryError("EDIT_HISTORY_TARGET_MISSING: 连线已不存在")
            canvas["edges"] = [
                edge
                for edge in edges
                if not (isinstance(edge, Mapping) and edge.get("id") == operation.edge_id)
            ]
            await client.save_canvas(
                canvas,
                base_version,
                deletion_intent={
                    "operationId": operation.history_id,
                    "removedNodeIds": [],
                    "removedEdgeIds": [operation.edge_id],
                },
            )
        elif operation.kind == "update":
            canvas, base_version = await client.read_canvas_snapshot()
            node = require_canvas_node(canvas, operation.node_id)
            data = node.get("data")
            if not isinstance(data, dict):
                raise EditHistoryError("EDIT_HISTORY_TARGET_INVALID: 节点数据不是对象")
            for key, previous in (operation.before_data or {}).items():
                if previous.get("present") is True:
                    data[key] = copy.deepcopy(previous.get("value"))
                else:
                    data.pop(key, None)
            node["data"] = data
            await client.save_canvas(canvas, base_version)
        else:
            raise EditHistoryError(f"EDIT_HISTORY_UNSUPPORTED: {operation.kind}")
        history.remove(operation)
    except EditHistoryError as error:
        return error_result(str(error))
    except ValueError as error:
        return error_result(f"EDIT_HISTORY_TARGET_INVALID: {error}")
    return structured_result(
        {"ok": True, "action": "undo", "operation": operation.summary()}
    )


def register_edit_history_tool(
    registry: ToolRegistry,
    client: CanvasHttpClient,
    history: AgentEditHistory,
) -> None:
    async def list_handler(client: CanvasHttpClient, arguments: Mapping[str, Any]) -> types.CallToolResult:
        return await edit_history(client, history, arguments)

    async def undo_handler(client: CanvasHttpClient, arguments: Mapping[str, Any]) -> types.CallToolResult:
        return await edit_undo(client, history, arguments)

    registry.register(
        ToolSpec(
            name=EDIT_HISTORY_TOOL_NAME,
            description=(
                "List agent-created nodes, compatible connections, and media parameter updates "
                "in the current project. History is process-local and project-scoped; use edit_undo "
                "for the confirmed undo operation."
            ),
            input_schema={
                "type": "object",
                "properties": {"action": {"type": "string", "enum": ["list"]}},
                "required": ["action"],
            },
        ),
        bind_client(client, list_handler),
    )
    registry.register(
        ToolSpec(
            name=EDIT_UNDO_TOOL_NAME,
            description=(
                "Undo the latest or selected agent-created node, compatible connection, or media "
                "parameter update in the current project. Requires confirmation; history is removed "
                "only after the real write succeeds."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["undo"]},
                    "historyId": {
                        "type": "string",
                        "description": "可选的历史条目 id；省略时默认取最新一条。",
                    },
                },
                "required": ["action"],
            },
            requires_confirmation=True,
        ),
        bind_client(client, undo_handler),
    )


__all__ = [
    "AgentEditHistory",
    "EDIT_HISTORY_TOOL_NAME",
    "EDIT_UNDO_TOOL_NAME",
    "EditHistoryError",
    "capture_before_data",
    "edit_history",
    "edit_undo",
    "register_edit_history_tool",
]
