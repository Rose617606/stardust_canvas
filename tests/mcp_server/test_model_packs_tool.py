"""agent 模型包状态与确认安装／取消的工具行为；测试不触发真实下载。"""

from __future__ import annotations

from typing import Any

import pytest


class _FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, list[str] | None]] = []

    async def get_model_pack_status(self) -> dict[str, Any]:
        self.calls.append(("status", None))
        return {"phase": "idle", "packs": [{"id": "image", "installed": False}]}

    async def install_model_packs(self, packs: list[str] | None = None) -> dict[str, Any]:
        self.calls.append(("install", packs))
        return {"operationId": "op-install", "status": "accepted"}

    async def cancel_model_pack_install(self) -> dict[str, Any]:
        self.calls.append(("cancel", None))
        return {"operationId": "op-install", "status": "cancelling"}


async def test模型包状态只读返回真实快照() -> None:
    from mcp_server.tools.model_packs import model_packs

    client = _FakeClient()
    result = await model_packs(client, {"action": "status"})  # type: ignore[arg-type]

    assert result.is_error is not True
    assert result.structured_content["action"] == "status"
    assert result.structured_content["snapshot"]["phase"] == "idle"
    assert client.calls == [("status", None)]


async def test安装指定模型包() -> None:
    from mcp_server.tools.model_packs import model_pack_edit

    client = _FakeClient()
    result = await model_pack_edit(  # type: ignore[arg-type]
        client, {"action": "install", "packs": ["image", "video"]}
    )

    assert result.is_error is not True
    assert result.structured_content["receipt"]["operationId"] == "op-install"
    assert client.calls == [("install", ["image", "video"])]


async def test缺省安装由后端按全清单处理() -> None:
    from mcp_server.tools.model_packs import model_pack_edit

    client = _FakeClient()
    result = await model_pack_edit(client, {"action": "install"})  # type: ignore[arg-type]

    assert result.is_error is not True
    assert client.calls == [("install", None)]


async def test取消当前安装() -> None:
    from mcp_server.tools.model_packs import model_pack_edit

    client = _FakeClient()
    result = await model_pack_edit(client, {"action": "cancel"})  # type: ignore[arg-type]

    assert result.is_error is not True
    assert result.structured_content["receipt"]["status"] == "cancelling"
    assert client.calls == [("cancel", None)]


@pytest.mark.parametrize("packs", [[], ["image", 3], "image"])
async def test安装包名单非法时本地拒绝(packs: Any) -> None:
    from mcp_server.tools.model_packs import model_pack_edit

    client = _FakeClient()
    result = await model_pack_edit(  # type: ignore[arg-type]
        client, {"action": "install", "packs": packs}
    )

    assert result.is_error is True
    assert client.calls == []


async def test取消不许夹带包名单() -> None:
    from mcp_server.tools.model_packs import model_pack_edit

    client = _FakeClient()
    result = await model_pack_edit(  # type: ignore[arg-type]
        client, {"action": "cancel", "packs": ["image"]}
    )

    assert result.is_error is True
    assert client.calls == []


async def test模型包写动作不允许任意操作() -> None:
    from mcp_server.tools.model_packs import model_pack_edit

    client = _FakeClient()
    result = await model_pack_edit(client, {"action": "delete"})  # type: ignore[arg-type]

    assert result.is_error is True
    assert client.calls == []


__all__: list[str] = []
