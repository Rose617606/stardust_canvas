"""agent 工作流删除：确认写、真实回执与缺 id 拒绝。"""

from __future__ import annotations

from typing import Any


class _FakeClient:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def delete_workflow(self, workflow_id: str) -> dict[str, Any]:
        self.calls.append(workflow_id)
        return {"workflow_id": workflow_id, "deleted": True, "cleared_node_ids": ["n1"]}


async def test工作流删除透传真实回执() -> None:
    from mcp_server.tools.workflow_delete import workflow_delete

    client = _FakeClient()
    result = await workflow_delete(client, {"workflow_id": "wf-custom"})  # type: ignore[arg-type]

    assert result.is_error is not True
    assert result.structured_content["deleted"] is True
    assert result.structured_content["cleared_node_ids"] == ["n1"]
    assert client.calls == ["wf-custom"]


async def test工作流删除缺id时本地拒绝() -> None:
    from mcp_server.tools.workflow_delete import workflow_delete

    client = _FakeClient()
    result = await workflow_delete(client, {})  # type: ignore[arg-type]

    assert result.is_error is True
    assert client.calls == []


__all__: list[str] = []
