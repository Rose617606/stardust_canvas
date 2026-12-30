"""agent 编辑撤销的真协议回归：MCP → FastAPI → 临时项目盘。

覆盖新建节点、连线、参数更新、跨项目拒绝与空历史；只读列表走 ``edit_history``，
真实撤销走带确认门的 ``edit_undo``，避免正常查询也被确认门拦截。
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from tests.mcp_server.harness import mcp_against_real_canvas, mcp_against_real_canvas_with_app

HISTORY_TOOL = "edit_history"
UNDO_TOOL = "edit_undo"
VIDEO_PATH = "input.mp4"
IMAGE_PATH = "input.png"

#: 项目库那两条**保留**的路（P-386：agent 的 `project` 工具不再能建/切，用户在应用里走这里）。
PROJECTS_PATH = "/api/projects"
PROJECTS_SWITCH_PATH = "/api/projects/switch"


def _seed_sources(workspace: Path) -> None:
    incoming = workspace / "incoming"
    incoming.mkdir()
    (incoming / VIDEO_PATH).write_bytes(b"video")
    (incoming / IMAGE_PATH).write_bytes(b"image")


def _workflow_library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """给 `node update modelId` 准备两张已策展的 image 工作流。"""
    root = tmp_path / "workflow-library"
    root.mkdir()
    for workflow_id in ("image-flow", "image-flow-2"):
        (root / f"{workflow_id}.json").write_text(
            json.dumps({"1": {"class_type": "KSampler", "inputs": {}}}),
            encoding="utf-8",
        )
        (root / f"{workflow_id}.manifest.json").write_text(
            json.dumps({"title": workflow_id, "media_type": "image"}),
            encoding="utf-8",
        )
    monkeypatch.setenv("COMFYUI_WORKFLOW_DIR", str(root))


def _canvas(workspace: Path) -> dict[str, object]:
    return json.loads((workspace / "canvas.json").read_text(encoding="utf-8"))


async def _import_sources(session: object, workspace: Path) -> None:
    result = await session.call_tool(
        "asset_import",
        {
            "paths": [
                str(workspace / "incoming" / VIDEO_PATH),
                str(workspace / "incoming" / IMAGE_PATH),
            ]
        },
    )
    assert result.is_error is False, result.content


async def _create_media(session: object, asset_path: str) -> str:
    result = await session.call_tool(
        "canvas_write_node", {"kind": "media", "assetPath": asset_path}
    )
    assert result.is_error is False, result.content
    assert result.structured_content["ok"] is True
    return result.structured_content["nodeId"]


async def _history(session: object) -> list[dict[str, object]]:
    result = await session.call_tool(HISTORY_TOOL, {"action": "list"})
    assert result.is_error is False, result.content
    return result.structured_content["entries"]


async def _undo(session: object, history_id: str | None = None) -> object:
    arguments: dict[str, object] = {"action": "undo"}
    if history_id is not None:
        arguments["historyId"] = history_id
    return await session.call_tool(UNDO_TOOL, arguments)


async def test新建节点可撤销且成功后出栈(tmp_path: Path) -> None:
    _seed_sources(tmp_path)
    async with mcp_against_real_canvas(tmp_path) as session:
        await _import_sources(session, tmp_path)
        node_id = await _create_media(session, VIDEO_PATH)
        entries = await _history(session)
        assert len(entries) == 1
        assert entries[0]["kind"] == "create_node"
        assert entries[0]["nodeId"] == node_id

        undone = await _undo(session)

        assert undone.is_error is False, undone.content
        assert undone.structured_content["ok"] is True
        assert undone.structured_content["operation"]["kind"] == "create_node"
        assert _canvas(tmp_path)["nodes"] == []
        assert await _history(session) == []


async def test连线撤销只删对应边(tmp_path: Path) -> None:
    _seed_sources(tmp_path)
    async with mcp_against_real_canvas(tmp_path) as session:
        await _import_sources(session, tmp_path)
        source_id = await _create_media(session, IMAGE_PATH)
        target_id = await _create_media(session, VIDEO_PATH)
        connected = await session.call_tool(
            "node",
            {"action": "connect", "sourceNodeId": source_id, "targetNodeId": target_id},
        )
        assert connected.is_error is False, connected.content
        assert len(_canvas(tmp_path)["edges"]) == 1

        undone = await _undo(session)

        assert undone.is_error is False, undone.content
        assert undone.structured_content["operation"]["kind"] == "connect"
        assert _canvas(tmp_path)["edges"] == []
        assert len(_canvas(tmp_path)["nodes"]) == 2
        remaining = await _history(session)
        assert [entry["kind"] for entry in remaining] == ["create_node", "create_node"]


async def test参数撤销恢复修改前三个字段(tmp_path: Path) -> None:
    _seed_sources(tmp_path)
    async with mcp_against_real_canvas(tmp_path) as session:
        await _import_sources(session, tmp_path)
        node_id = await _create_media(session, VIDEO_PATH)
        updated = await session.call_tool(
            "node",
            {
                "action": "update",
                "nodeId": node_id,
                "prompt": "改后的提示词",
                "params": {"seed": 42, "steps": 8},
            },
        )
        assert updated.is_error is False, updated.content

        undone = await _undo(session)

        assert undone.is_error is False, undone.content
        node = _canvas(tmp_path)["nodes"][0]
        assert "prompt" not in node["data"]
        assert "params" not in node["data"]
        assert "model_id" not in node["data"]


async def test项目切换后不许撤销另一项目且历史保留(tmp_path: Path) -> None:
    """P-386 起"切项目"只能走用户那条 HTTP 路（MCP `project` 工具已禁建/切）。

    判据不变：历史按工作区分账——切到别的项目后，旧项目的 historyId 撤不动；
    切回来历史还在。
    """
    _seed_sources(tmp_path)
    async with mcp_against_real_canvas_with_app(tmp_path) as (session, app):
        await _import_sources(session, tmp_path)
        await _create_media(session, VIDEO_PATH)
        history_id = (await _history(session))[0]["historyId"]

        # ASGITransport 用 `request.url.scheme` 拼 scope；相对路径 ⇒ 空 scheme
        # （中间件读 `request.url.path` 会 KeyError）⇒ 必须给 base_url。
        async with httpx.AsyncClient(
            base_url="http://testserver", transport=httpx.ASGITransport(app=app)
        ) as http:
            created = await http.post(PROJECTS_PATH, json={"name": "另一个项目"})
            assert created.status_code == 201, created.text
            switched = await http.post(
                PROJECTS_SWITCH_PATH, json={"dir": created.json()["project"]["dir"]}
            )
            assert switched.status_code == 200, switched.text
            assert switched.json()["changed"] is True

            rejected = await _undo(session, history_id)

            assert rejected.is_error is True
            assert "EDIT_HISTORY_PROJECT_MISMATCH" in rejected.content[0].text

            back = await http.post(PROJECTS_SWITCH_PATH, json={"dir": str(tmp_path)})
            assert back.status_code == 200, back.text
        assert len(await _history(session)) == 1


async def test空历史撤销回明确失败(tmp_path: Path) -> None:
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await _undo(session)

    assert result.is_error is True
    assert "EDIT_HISTORY_EMPTY" in result.content[0].text


async def test参数撤销把model_id恢复成旧值(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """H1：`modelId` 更新后撤销必须回到旧值，不能停留在新值。"""
    _seed_sources(tmp_path)
    _workflow_library(tmp_path, monkeypatch)
    async with mcp_against_real_canvas(tmp_path) as session:
        await _import_sources(session, tmp_path)
        node_id = await _create_media(session, IMAGE_PATH)
        for model_id in ("image-flow", "image-flow-2"):
            updated = await session.call_tool(
                "node",
                {"action": "update", "nodeId": node_id, "modelId": model_id},
            )
            assert updated.is_error is False, updated.content

        undone = await _undo(session)

        assert undone.is_error is False, undone.content
        node = _canvas(tmp_path)["nodes"][0]
        assert node["data"]["model_id"] == "image-flow"


async def test参数撤销在旧model_id本来不存在时不凭空造键(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """H1 反向：更新前没有 `model_id`，撤销后也不该凭空出现。"""
    _seed_sources(tmp_path)
    _workflow_library(tmp_path, monkeypatch)
    async with mcp_against_real_canvas(tmp_path) as session:
        await _import_sources(session, tmp_path)
        node_id = await _create_media(session, IMAGE_PATH)
        assert "model_id" not in _canvas(tmp_path)["nodes"][0]["data"]
        updated = await session.call_tool(
            "node",
            {"action": "update", "nodeId": node_id, "modelId": "image-flow"},
        )
        assert updated.is_error is False, updated.content

        undone = await _undo(session)

        assert undone.is_error is False, undone.content
        assert "model_id" not in _canvas(tmp_path)["nodes"][0]["data"]


__all__: list[str] = []
