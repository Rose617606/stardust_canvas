"""agent ComfyUI 运行时状态与确认启停；测试不触发真实进程动作。"""

from __future__ import annotations

from typing import Any

import pytest


class _FakeClient:
    def __init__(self) -> None:
        self.calls: list[str | None] = []

    async def get_comfyui_runtime_status(self) -> dict[str, Any]:
        self.calls.append("status")
        return {"installed": True, "running": False, "phase": "stopped"}

    async def edit_comfyui_runtime(self, action: str) -> dict[str, Any]:
        self.calls.append(action)
        return {"operationId": f"op-{action}", "status": "accepted"}


async def test运行时状态只读返回真实快照() -> None:
    from mcp_server.tools.comfyui_runtime import comfyui_runtime

    client = _FakeClient()
    result = await comfyui_runtime(client, {"action": "status"})  # type: ignore[arg-type]

    assert result.is_error is not True
    assert result.structured_content["action"] == "status"
    assert result.structured_content["snapshot"]["installed"] is True
    assert client.calls == ["status"]


@pytest.mark.parametrize("action", ["install", "start", "stop"])
async def test运行时写动作透传到对应路由(action: str) -> None:
    from mcp_server.tools.comfyui_runtime import comfyui_runtime_edit

    client = _FakeClient()
    result = await comfyui_runtime_edit(client, {"action": action})  # type: ignore[arg-type]

    assert result.is_error is not True
    assert result.structured_content["action"] == action
    assert result.structured_content["receipt"]["operationId"] == f"op-{action}"
    assert client.calls == [action]


async def test运行时不允许任意写动作() -> None:
    from mcp_server.tools.comfyui_runtime import comfyui_runtime_edit

    client = _FakeClient()
    result = await comfyui_runtime_edit(client, {"action": "restart"})  # type: ignore[arg-type]

    assert result.is_error is True
    assert client.calls == []


__all__: list[str] = []
