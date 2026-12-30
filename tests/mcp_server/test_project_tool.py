r"""0.3.5 创作总控的项目最小闭环。

覆盖层：真 MCP 客户端 → `project` 工具 → 真 FastAPI 项目/画布路由 → 临时工作区。
另用 `httpx.MockTransport` 钉住保存的**两笔 HTTP 报文**，防止把一次 GET 冒充成保存。
不覆盖真端口、桌面壳与真实浏览器。
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from canvas import undo
from mcp_server.client import CanvasHttpClient
from mcp_server.config import CanvasServerConfig
from mcp_server.errors import CanvasResponseShapeError
from server import entry
from tests.mcp_server.harness import mcp_against_real_canvas

# 线上契约写字面量：若从实现导入，改名时测试会跟着一起改，失去哨兵作用。
PROJECT_TOOL_NAME = "project"
#: P-386 的拒绝文案（语义：建/切项目归用户，agent 只许读与保存）。
PROJECT_SWITCH_DISABLED_MESSAGE = (
    "Project create/open is disabled: ask the user to create or switch projects in the app."
)
CANVAS_VERSION_HEADER = "x-stardust-canvas-version"
CANVAS_BASE_VERSION_HEADER = "x-stardust-canvas-base-version"


@pytest.fixture(autouse=True)
async def _clean_process_bindings() -> AsyncIterator[None]:
    """项目切换会绑进程级监听、索引和撤销库；每条用例后按生产关机口径收掉。"""
    yield
    entry.dispose_workspace_watcher()
    entry.shutdown_workspace_index()
    undo.set_undo_vault(None)


def _workspace(tmp_path: Path) -> Path:
    current = tmp_path / "当前"
    current.mkdir()
    return current


def _write_empty_canvas(workspace: Path) -> None:
    workspace.mkdir()
    (workspace / "canvas.json").write_text(
        json.dumps({"version": 1, "mode": "workflow", "nodes": [], "edges": []}),
        encoding="utf-8",
    )


async def test_current回当前项目与项目根(tmp_path: Path) -> None:
    """改坏它：工具只回一句“成功”，agent 不知道后续创作落在哪个项目。"""
    current = _workspace(tmp_path)
    async with mcp_against_real_canvas(current) as session:
        result = await session.call_tool(PROJECT_TOOL_NAME, {"action": "current"})

    assert result.is_error is False, result.content
    body = result.structured_content
    assert body["action"] == "current"
    assert body["root"] == str(tmp_path)
    assert body["current"] == str(current)
    assert [item["name"] for item in body["projects"] if item["isCurrent"]] == ["当前"]


async def test_list回项目清单(tmp_path: Path) -> None:
    """改坏它：list 退化成 current，已有项目就无法再被 agent 发现与打开。"""
    current = _workspace(tmp_path)
    _write_empty_canvas(tmp_path / "已有项目")
    async with mcp_against_real_canvas(current) as session:
        result = await session.call_tool(PROJECT_TOOL_NAME, {"action": "list"})

    assert result.is_error is False, result.content
    body = result.structured_content
    assert body["action"] == "list"
    assert {item["name"] for item in body["projects"]} == {"当前", "已有项目"}


async def test_schema不再暴露建项目与切项目动作(tmp_path: Path) -> None:
    """P-386：agent 只许知道/保存当前项目，建与切归用户（应用里手动）。

    改坏它：`create` / `open` 回到枚举里，agent 就能换工作区去写别的项目。
    """
    current = _workspace(tmp_path)
    async with mcp_against_real_canvas(current) as session:
        tools = await session.list_tools()

    project_tool = next(tool for tool in tools.tools if tool.name == PROJECT_TOOL_NAME)
    properties = project_tool.input_schema["properties"]
    assert properties["action"]["enum"] == ["current", "list", "save"]
    # name/dir 只为 create/open 存在；动作没了，参数也不该留在协议面上。
    assert "name" not in properties
    assert "dir" not in properties


class _RecordingClient:
    """只记账、不真发请求：用来证明被禁动作**一个网关调用都不发**。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    async def list_projects(self) -> dict[str, Any]:
        self.calls.append(("list_projects",))
        return {"root": "", "current": "", "projects": []}

    async def create_project(self, name: str) -> dict[str, Any]:
        self.calls.append(("create_project", name))
        return {"project": {"dir": "/elsewhere", "name": name}}

    async def switch_project(self, directory: str) -> dict[str, Any]:
        self.calls.append(("switch_project", directory))
        return {"ok": True, "changed": True, "dir": directory, "name": "x"}


@pytest.mark.parametrize(
    "arguments",
    [
        {"action": "create", "name": "新任务"},
        {"action": "open", "dir": "/somewhere/project"},
    ],
)
async def test_create与open直接调处理函数回明确错误且不触达网关(
    arguments: dict[str, Any],
) -> None:
    """P-386：即使绕过 schema 直接调 handler，也必须拒绝——绝不调用 `switch_project`。

    改坏它：handler 里还留着 create/open 分支，直接调用就能换掉别人的项目。
    """
    from mcp_server.tools.project import project

    client = _RecordingClient()
    result = await project(client, arguments)  # type: ignore[arg-type]

    assert result.is_error is True
    assert PROJECT_SWITCH_DISABLED_MESSAGE in result.content[0].text
    assert client.calls == []


@pytest.mark.parametrize(
    "arguments",
    [
        {"action": "create", "name": "新任务"},
        {"action": "open", "dir": "/somewhere/project"},
    ],
)
async def test_协议层调create或open被schema拒绝(tmp_path: Path, arguments: dict[str, Any]) -> None:
    """P-386：协议面（工具调用帧）先被枚举闸挡下，handler 根本不跑。"""
    current = _workspace(tmp_path)
    async with mcp_against_real_canvas(current) as session:
        result = await session.call_tool(PROJECT_TOOL_NAME, arguments)
        assert result.is_error is True
        assert "must be one of" in result.content[0].text

        # 工作区没被换走：同一条会话里读回当前项目。
        still = await session.call_tool(PROJECT_TOOL_NAME, {"action": "current"})
    assert still.structured_content["current"] == str(current)


async def test未知action由schema拒绝(tmp_path: Path) -> None:
    """改坏它：未知动作落进默认分支，可能被误当成只读或保存。"""
    current = _workspace(tmp_path)
    async with mcp_against_real_canvas(current) as session:
        result = await session.call_tool(PROJECT_TOOL_NAME, {"action": "delete"})

    assert result.is_error is True
    assert "must be one of" in result.content[0].text


async def test_save带版本保存且不丢已有节点(tmp_path: Path) -> None:
    """改坏它：保存拿空画布覆盖，或只读不写却回成功。"""
    current = _workspace(tmp_path)
    async with mcp_against_real_canvas(current) as session:
        written = await session.call_tool(
            "canvas_write_node",
            {"kind": "text", "name": "保存标记", "content": "仍在。\n"},
        )
        assert written.is_error is False, written.content

        saved = await session.call_tool(PROJECT_TOOL_NAME, {"action": "save"})
        assert saved.is_error is False, saved.content
        receipt = saved.structured_content["save"]
        assert receipt["ok"] is True
        assert isinstance(receipt["baseVersion"], str) and receipt["baseVersion"]
        assert isinstance(receipt["version"], str) and receipt["version"]

        listed = await session.call_tool("canvas_list_nodes", {"type": "text"})
        assert listed.structured_content["count"] == 1


async def test保存报文先读画布再带base_version写回() -> None:
    """改坏它：少发 POST、漏版本头、或保存的不是刚读到的那份画布。"""
    canvas = {
        "version": 1,
        "mode": "workflow",
        "nodes": [{"id": "n1", "type": "text"}],
        "edges": [],
    }
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.method == "GET":
            return httpx.Response(
                200, json=canvas, headers={CANVAS_VERSION_HEADER: "base-v1"}
            )
        return httpx.Response(
            201, json={"ok": True}, headers={CANVAS_VERSION_HEADER: "next-v2"}
        )

    client = CanvasHttpClient(
        CanvasServerConfig(), transport=httpx.MockTransport(handler)
    )
    try:
        receipt = await client.save_current_canvas()
    finally:
        await client.aclose()

    assert [(request.method, request.url.path) for request in seen] == [
        ("GET", "/api/canvas"),
        ("POST", "/api/canvas"),
    ]
    assert seen[1].headers[CANVAS_BASE_VERSION_HEADER] == "base-v1"
    assert json.loads(seen[1].content) == canvas
    assert receipt == {"ok": True, "baseVersion": "base-v1", "version": "next-v2"}


async def test保存回体ok非true时不得报成功() -> None:
    """改坏它：网关已经拒绝，工具却只凭 201 和版本头回一个成功。"""
    canvas = {"version": 1, "mode": "workflow", "nodes": [], "edges": []}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(
                200, json=canvas, headers={CANVAS_VERSION_HEADER: "base-v1"}
            )
        return httpx.Response(
            201, json={"ok": False}, headers={CANVAS_VERSION_HEADER: "next-v2"}
        )

    client = CanvasHttpClient(
        CanvasServerConfig(), transport=httpx.MockTransport(handler)
    )
    try:
        with pytest.raises(CanvasResponseShapeError):
            await client.save_current_canvas()
    finally:
        await client.aclose()


@pytest.mark.parametrize("missing_at", ["read", "write"])
async def test保存缺版本凭证时响亮失败(missing_at: str) -> None:
    """改坏它：空版本也当成功，下一次保存只能撞上过期凭证或绕过 CAS。"""
    canvas: dict[str, Any] = {
        "version": 1,
        "mode": "workflow",
        "nodes": [],
        "edges": [],
    }
    write_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal write_count
        if request.method == "GET":
            headers = {} if missing_at == "read" else {CANVAS_VERSION_HEADER: "base-v1"}
            return httpx.Response(200, json=canvas, headers=headers)
        write_count += 1
        headers = {} if missing_at == "write" else {CANVAS_VERSION_HEADER: "next-v2"}
        return httpx.Response(201, json={"ok": True}, headers=headers)

    client = CanvasHttpClient(
        CanvasServerConfig(), transport=httpx.MockTransport(handler)
    )
    try:
        with pytest.raises(CanvasResponseShapeError):
            await client.save_current_canvas()
    finally:
        await client.aclose()

    assert write_count == (0 if missing_at == "read" else 1)


__all__: list[str] = []
