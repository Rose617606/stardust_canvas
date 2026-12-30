r"""0.3.5 执行前预检：直接复用现有工作流 preflight 路由。"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from engines.comfyui_client import ComfyUIClient
from engines.object_info_store import WORKSPACE_DIR_ENV_VAR, ObjectInfoStore
from server.routers import workflow_draft_params
from tests.mcp_server.harness import mcp_against_real_canvas

WORKFLOW_PREFLIGHT_TOOL_NAME = "workflow_preflight"
OBJECT_INFO: dict[str, Any] = {
    "LoadImage": {
        "input": {"required": {"image": [["in.png", "other.png"], {"image_upload": True}]}}
    },
    "SaveImage": {
        "output_node": True,
        "input": {"required": {"images": ["IMAGE", {}]}},
    },
}


def _write_workflow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, image: str) -> None:
    root = tmp_path / "workflows"
    root.mkdir()
    (root / "w.json").write_text(
        json.dumps(
            {
                "4": {"class_type": "LoadImage", "inputs": {"image": image}},
                "7": {"class_type": "SaveImage", "inputs": {"images": ["4", 0]}},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("COMFYUI_WORKFLOW_DIR", str(root))


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[dict[str, Any]]:
    monkeypatch.setenv(WORKSPACE_DIR_ENV_VAR, str(tmp_path))
    answer: dict[str, Callable[[httpx.Request], httpx.Response]] = {
        "handler": lambda request: httpx.Response(200, json=OBJECT_INFO)
    }
    opened: list[httpx.AsyncClient] = []

    def _factory() -> ObjectInfoStore:
        http = httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: answer["handler"](request))
        )
        opened.append(http)
        return ObjectInfoStore(client=ComfyUIClient(http=http))

    monkeypatch.setattr(workflow_draft_params, "build_object_info_store", _factory)
    yield answer
    for http in opened:
        asyncio.run(http.aclose())


async def test素材齐全时预检ready_true(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, machine: dict[str, Any]) -> None:
    """改坏它：绕过现有 preflight 自己猜一份 ready，实际缺素材也报可执行。"""
    _write_workflow(tmp_path, monkeypatch, "in.png")
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            WORKFLOW_PREFLIGHT_TOOL_NAME, {"workflow_id": "w"}
        )

    assert result.is_error is False, result.content
    body = result.structured_content
    assert body["ready"] is True, body
    assert body["workflow_id"] == "w"
    assert body["issues"] == []
    assert body["model_dependencies"] == []


async def test缺素材回ready_false与具体issue(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, machine: dict[str, Any]) -> None:
    """改坏它：把缺素材当工具异常，或只说不能跑却不指出哪个节点哪个输入。"""
    _write_workflow(tmp_path, monkeypatch, "")
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            WORKFLOW_PREFLIGHT_TOOL_NAME, {"workflow_id": "w"}
        )

    assert result.is_error is False, result.content
    body = result.structured_content
    assert body["ready"] is False
    assert body["issues"] == [
        {
            "type": "missing_input",
            "node_id": "4",
            "node_type": "LoadImage",
            "parameter": "image",
            "media_kind": "image",
        }
    ]


async def test输入资产值真送到预检并可补齐缺失(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, machine: dict[str, Any]) -> None:
    """改坏它：input_values 没发出去，agent 给了素材仍被误判缺失。"""
    _write_workflow(tmp_path, monkeypatch, "")
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            WORKFLOW_PREFLIGHT_TOOL_NAME,
            {
                "workflow_id": "w",
                "repair_operations": [
                    {
                        "type": "set_node_parameter",
                        "node_id": "4",
                        "parameter": "image",
                        "value": "in.png",
                    }
                ],
            },
        )

    assert result.is_error is False, result.content
    assert result.structured_content["ready"] is True
    assert result.structured_content["issues"] == []


class _FakePreflightClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, object, object]] = []

    async def preflight_workflow(
        self,
        workflow_id: str,
        *,
        input_values: object = None,
        repair_operations: object = None,
    ) -> dict[str, object]:
        self.calls.append((workflow_id, input_values, repair_operations))
        return {"ready": True, "issues": [], "workflow_id": workflow_id}


async def test_input_values真送预检入参() -> None:
    """#3：input_values 必须真送进 client.preflight_workflow，不能只做 schema 摆设。"""
    from mcp_server.tools.workflow_preflight import workflow_preflight

    client = _FakePreflightClient()
    values = [{"node_id": "4", "parameter": "seed", "value": 42}]
    result = await workflow_preflight(  # type: ignore[arg-type]
        client, {"workflow_id": "w", "input_values": values}
    )

    assert result.is_error is not True
    assert client.calls == [("w", values, None)]


async def test说明书不可用时回明确失败而不假装通过(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, machine: dict[str, Any]
) -> None:
    """改坏它：object_info 拿不到就退化成 ready:true，执行才炸。"""
    _write_workflow(tmp_path, monkeypatch, "in.png")
    machine["handler"] = lambda request: httpx.Response(500, text="object info down")
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            WORKFLOW_PREFLIGHT_TOOL_NAME, {"workflow_id": "w"}
        )

    assert result.is_error is True
    assert "OBJECT_INFO_UNAVAILABLE" in result.content[0].text


__all__: list[str] = []
