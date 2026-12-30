"""agent 项目资产整理：移动、复制、删除都必须走确认写与真实路由。"""

from __future__ import annotations

from typing import Any

import pytest


class _FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, list[str], str | None]] = []

    async def edit_project_assets(
        self, action: str, paths: list[str], target: str | None = None
    ) -> dict[str, Any]:
        self.calls.append((action, paths, target))
        return {"ok": True, "action": action, "paths": paths}


@pytest.mark.parametrize("action", ["move", "duplicate", "delete"])
async def test项目资产写动作透传路径与目标(action: str) -> None:
    from mcp_server.tools.project_asset_edit import project_asset_edit

    client = _FakeClient()
    target = "archive" if action == "move" else None
    result = await project_asset_edit(  # type: ignore[arg-type]
        client,
        {"action": action, "paths": ["media/photo.png"], **({"target": target} if target else {})},
    )

    assert result.is_error is not True
    assert result.structured_content["action"] == action
    assert result.structured_content["receipt"]["ok"] is True
    assert client.calls == [(action, ["media/photo.png"], target)]


@pytest.mark.parametrize("paths", [[], ["media/photo.png", "  "], "media/photo.png"])
async def test项目资产路径数组非法时本地拒绝(paths: Any) -> None:
    from mcp_server.tools.project_asset_edit import project_asset_edit

    client = _FakeClient()
    result = await project_asset_edit(  # type: ignore[arg-type]
        client, {"action": "delete", "paths": paths}
    )

    assert result.is_error is True
    assert client.calls == []


async def test移动缺目标目录时本地拒绝() -> None:
    from mcp_server.tools.project_asset_edit import project_asset_edit

    client = _FakeClient()
    result = await project_asset_edit(  # type: ignore[arg-type]
        client, {"action": "move", "paths": ["media/photo.png"]}
    )

    assert result.is_error is True
    assert client.calls == []


@pytest.mark.parametrize("action", ["duplicate", "delete"])
async def test非移动动作不许夹带目标目录(action: str) -> None:
    from mcp_server.tools.project_asset_edit import project_asset_edit

    client = _FakeClient()
    result = await project_asset_edit(  # type: ignore[arg-type]
        client, {"action": action, "paths": ["media/photo.png"], "target": "archive"}
    )

    assert result.is_error is True
    assert client.calls == []


async def test项目资产不允许任意写动作() -> None:
    from mcp_server.tools.project_asset_edit import project_asset_edit

    client = _FakeClient()
    result = await project_asset_edit(  # type: ignore[arg-type]
        client, {"action": "purge", "paths": ["media/photo.png"]}
    )

    assert result.is_error is True
    assert client.calls == []


__all__: list[str] = []
