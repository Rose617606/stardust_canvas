"""agent 当前项目资产清单：只读、支持类型过滤与排序。"""

from __future__ import annotations

from typing import Any

import pytest


class _FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str | None, str | None]] = []

    async def list_project_assets(
        self, type_filter: str | None = None, sort: str | None = None
    ) -> dict[str, Any]:
        self.calls.append((type_filter, sort))
        return {
            "files": [{"name": "photo.png", "path": "media/photo.png", "type": "image"}],
            "folders": ["media"],
        }


async def test项目资产缺省列出全部文件与目录() -> None:
    from mcp_server.tools.project_assets import project_assets

    client = _FakeClient()
    result = await project_assets(client, {"action": "list"})  # type: ignore[arg-type]

    assert result.is_error is not True
    assert result.structured_content["files"][0]["path"] == "media/photo.png"
    assert result.structured_content["folders"] == ["media"]
    assert client.calls == [(None, None)]


async def test项目资产过滤与排序原样发送() -> None:
    from mcp_server.tools.project_assets import project_assets

    client = _FakeClient()
    result = await project_assets(  # type: ignore[arg-type]
        client, {"action": "list", "type": "image", "sort": "name"}
    )

    assert result.is_error is not True
    assert client.calls == [("image", "name")]


@pytest.mark.parametrize(
    "arguments",
    [
        {"action": "list", "type": "directory"},
        {"action": "list", "sort": "size"},
        {"action": "delete"},
    ],
)
async def test项目资产不允许非法查询或写动作(arguments: dict[str, Any]) -> None:
    from mcp_server.tools.project_assets import project_assets

    client = _FakeClient()
    result = await project_assets(client, arguments)  # type: ignore[arg-type]

    assert result.is_error is True
    assert client.calls == []


__all__: list[str] = []
