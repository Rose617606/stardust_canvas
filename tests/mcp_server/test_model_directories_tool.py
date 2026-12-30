"""agent 模型目录管理：只读查看与确认写登记的工具行为。"""

from __future__ import annotations

from typing import Any

import pytest


_SNAPSHOT: dict[str, Any] = {
    "schemaVersion": 1,
    "saved": [{"path": "E:/models/custom", "source": "registered"}],
    "defaults": [],
    "detected": [],
}


class _FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str | None]] = []

    async def get_model_directories(self) -> dict[str, Any]:
        self.calls.append(("list", None))
        return _SNAPSHOT

    async def edit_model_directory(self, action: str, path: str) -> dict[str, Any]:
        self.calls.append((action, path))
        return _SNAPSHOT


async def test目录查看只读并返回真实快照() -> None:
    from mcp_server.tools.model_directories import model_directories

    client = _FakeClient()
    result = await model_directories(client, {"action": "list"})  # type: ignore[arg-type]

    assert result.is_error is not True
    assert result.structured_content["action"] == "list"
    assert result.structured_content["saved"] == _SNAPSHOT["saved"]
    assert client.calls == [("list", None)]


@pytest.mark.parametrize("action", ["add", "remove"])
async def test目录登记写动作透传路径(action: str) -> None:
    from mcp_server.tools.model_directories import model_directory_edit

    client = _FakeClient()
    result = await model_directory_edit(  # type: ignore[arg-type]
        client, {"action": action, "path": "E:/models/custom"}
    )

    assert result.is_error is not True
    assert result.structured_content["action"] == action
    assert result.structured_content["saved"] == _SNAPSHOT["saved"]
    assert client.calls == [(action, "E:/models/custom")]


@pytest.mark.parametrize("action", ["add", "remove"])
async def test目录写动作缺路径时本地拒绝(action: str) -> None:
    from mcp_server.tools.model_directories import model_directory_edit

    client = _FakeClient()
    result = await model_directory_edit(client, {"action": action})  # type: ignore[arg-type]

    assert result.is_error is True
    assert client.calls == []


async def test目录写动作不允许任意操作() -> None:
    from mcp_server.tools.model_directories import model_directory_edit

    client = _FakeClient()
    result = await model_directory_edit(  # type: ignore[arg-type]
        client, {"action": "delete_files", "path": "E:/models/custom"}
    )

    assert result.is_error is True
    assert client.calls == []


__all__: list[str] = []
