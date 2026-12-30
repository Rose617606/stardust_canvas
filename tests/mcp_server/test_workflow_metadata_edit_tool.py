"""agent 工作流元数据与 agent 可用名单的确认写行为。"""

from __future__ import annotations

from typing import Any

import pytest


class _FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []

    async def edit_workflow_metadata(
        self, workflow_id: str, body: dict[str, Any]
    ) -> dict[str, Any]:
        self.calls.append(("metadata", workflow_id, body))
        return {"workflow_id": workflow_id, **body}

    async def edit_workflow_agent_access(
        self, workflow_id: str, enabled: bool
    ) -> dict[str, Any]:
        self.calls.append(("agent_access", workflow_id, enabled))
        return {"workflow_id": workflow_id, "agent_enabled": enabled}


async def test工作流元数据至少一项并透传() -> None:
    from mcp_server.tools.workflow_metadata_edit import workflow_metadata_edit

    client = _FakeClient()
    result = await workflow_metadata_edit(  # type: ignore[arg-type]
        client,
        {"action": "metadata", "workflow_id": "wf", "displayName": "新名称"},
    )

    assert result.is_error is not True
    assert result.structured_content["displayName"] == "新名称"
    assert client.calls == [("metadata", "wf", {"displayName": "新名称"})]


async def test工作流元数据同时透传displayName与shortDesc() -> None:
    """H2：两格同时给时必须都进 client body，不能只转发 displayName。"""
    from mcp_server.tools.workflow_metadata_edit import workflow_metadata_edit

    client = _FakeClient()
    result = await workflow_metadata_edit(  # type: ignore[arg-type]
        client,
        {
            "action": "metadata",
            "workflow_id": "wf",
            "displayName": "新名称",
            "shortDesc": "新简介",
        },
    )

    assert result.is_error is not True
    assert client.calls == [
        ("metadata", "wf", {"displayName": "新名称", "shortDesc": "新简介"})
    ]


async def test工作流元数据只给shortDesc也可成功() -> None:
    """H2 反向：shortDesc-only 是合法请求，不能被“至少一项”误拒。"""
    from mcp_server.tools.workflow_metadata_edit import workflow_metadata_edit

    client = _FakeClient()
    result = await workflow_metadata_edit(  # type: ignore[arg-type]
        client,
        {"action": "metadata", "workflow_id": "wf", "shortDesc": "新简介"},
    )

    assert result.is_error is not True
    assert client.calls == [("metadata", "wf", {"shortDesc": "新简介"})]


async def test工作流agent名单透传布尔状态() -> None:
    from mcp_server.tools.workflow_metadata_edit import workflow_metadata_edit

    client = _FakeClient()
    result = await workflow_metadata_edit(  # type: ignore[arg-type]
        client, {"action": "agent_access", "workflow_id": "wf", "enabled": False}
    )

    assert result.is_error is not True
    assert result.structured_content["agent_enabled"] is False
    assert client.calls == [("agent_access", "wf", False)]


@pytest.mark.parametrize(
    "arguments",
    [
        {"action": "metadata", "workflow_id": "wf"},
        {"action": "metadata", "workflow_id": "wf", "displayName": "  "},
        {"action": "agent_access", "workflow_id": "wf", "enabled": "false"},
        {"action": "agent_access", "workflow_id": "wf"},
        {"action": "metadata", "displayName": "新名称"},
    ],
)
async def test工作流元数据非法输入本地拒绝(arguments: dict[str, Any]) -> None:
    from mcp_server.tools.workflow_metadata_edit import workflow_metadata_edit

    client = _FakeClient()
    result = await workflow_metadata_edit(client, arguments)  # type: ignore[arg-type]

    assert result.is_error is True
    assert client.calls == []


__all__: list[str] = []
