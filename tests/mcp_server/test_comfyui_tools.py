r"""类 6（ComfyUI 十件）的真往返 —— **MCP 客户端 ↔ 工具 ↔ 真路由 ↔ 真工作流库/画布**。

骨架与"真到哪一层"见 `tests/mcp_server/harness.py`。本文件额外做的：

- 每个用例先把 `COMFYUI_WORKFLOW_DIR` 指到 `tmp_path` 下的一个库（**必须在建 app 之前**：
  ComfyUI 侧的 `WorkflowLibrary` 在 `create_app` 时就构造了，它那会儿读 env）；
- 库里的工作流是**真的提交格式**（`{"1": {"class_type": …, "inputs": {}}}`），
  不是 mock —— 走的就是库层那道格式闸。

## 覆盖不到的那几格（照实说，不假装）

- **真跑通一条 ComfyUI 活**要本机 8188 上有个后端（测试环境没有）⇒ `run_comfyui_workflow`
  这一组验的是**它前面的那几道闸与两条失败面**（选择子、404、count 闸），不是"出片"。
- **`include_graph` / `include_parameters`** 两条依赖落点：前者是本地导出文件（可测），
  后者要 ComfyUI 后端的 `/object_info`（不在就跑不通）——见那条用例里的容错断言。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tests.mcp_server.harness import mcp_against_real_canvas

# 库里那两条工作流（id → 提交格式本体）。
WORKFLOW_A: dict[str, Any] = {
    "1": {"class_type": "KSampler", "inputs": {"seed": 1}},
    "2": {"class_type": "VAEDecode", "inputs": {}},
}
WORKFLOW_B: dict[str, Any] = {"3": {"class_type": "LoadImage", "inputs": {}}}


@pytest.fixture
def workflow_library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """一个有两条工作流的库（`COMFYUI_WORKFLOW_DIR` 指过去）。"""
    root = tmp_path / "comfyui-workflows"
    root.mkdir()
    (root / "alpha.json").write_text(json.dumps(WORKFLOW_A), encoding="utf-8")
    (root / "alpha.manifest.json").write_text(
        json.dumps({"title": "阿尔法"}, ensure_ascii=False), encoding="utf-8"
    )
    (root / "beta.json").write_text(json.dumps(WORKFLOW_B), encoding="utf-8")
    monkeypatch.setenv("COMFYUI_WORKFLOW_DIR", str(root))
    return root


def _payload(result: Any) -> dict[str, Any]:
    """失败结果的文本那一格是**紧凑 JSON**——解出来断言。"""
    return json.loads(result.content[0].text)


async def test_list_comfyui_workflow_真往返(tmp_path: Path, workflow_library: Path) -> None:
    """列出本机那两条：七个键齐、按 title 升序、幂等。

    改坏它：路由换路径 / 工具的 `workflows` 信封丢了 —— 客户端拿不到库存清单。
    """
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool("list_comfyui_workflow", {})
        assert result.is_error is False, result.content[0].text
        rows = result.structured_content["workflows"]
        assert {row["id"] for row in rows} == {"alpha", "beta"}
        for row in rows:
            assert set(row) == {
                "id",
                "name",
                "title",
                "source",
                "node_count",
                "node_types",
                "agent_enabled",
            }
        alpha = next(row for row in rows if row["id"] == "alpha")
        assert alpha["title"] == "阿尔法"
        assert alpha["node_count"] == 2
        assert alpha["source"] == "user"


async def test_list_comfyui_template_恒空但形状对(
    tmp_path: Path, workflow_library: Path
) -> None:
    """模板档＝`source == "template"`，本侧运行库只出用户工作流 ⇒ **恒空**。

    改坏它：拿 `source == "user"` 当模板 —— agent 会把用户的私货当成官方集市推荐出去。
    """
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool("list_comfyui_template", {"locale": "zh"})
        assert result.is_error is False
        assert result.structured_content == {"workflows": [], "total": 0}


async def test_get_comfyui_workflow_恰一个选择子(
    tmp_path: Path, workflow_library: Path
) -> None:
    """两个都给 / 都不给 ⇒ 紧凑 JSON 失败体：`message` 固定，另带 `action`/`error_code`。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        for arguments in (
            {"workflow_id": "alpha", "source_node_id": "n1"},
            {},
        ):
            result = await session.call_tool("get_comfyui_workflow", arguments)
            assert result.is_error is True
            payload = _payload(result)
            assert payload["action"] == "Get ComfyUI workflow"
            assert payload["error_code"] == "tool_execution_failed"
            assert payload["message"] == "Provide exactly one selector"


async def test_get_comfyui_workflow_详情与图(tmp_path: Path, workflow_library: Path) -> None:
    """`workflow_id` 支：七个键；`include_graph` 那一支给的是**提交格式本体**。

    改坏它：`graph` 拿错了文件（拿货单当图）—— agent 会照着一份不含节点的东西改图。
    """
    async with mcp_against_real_canvas(tmp_path) as session:
        detail = await session.call_tool(
            "get_comfyui_workflow", {"workflow_id": "alpha", "include_graph": True}
        )
        assert detail.is_error is False, detail.content[0].text
        body = detail.structured_content
        assert body["id"] == "alpha"
        assert body["node_types"] == ["KSampler", "VAEDecode"]
        assert body["graph"] == WORKFLOW_A

        missing = await session.call_tool(
            "get_comfyui_workflow", {"workflow_id": "nope"}
        )
        assert missing.is_error is True
        payload = _payload(missing)
        assert payload["http_status"] == 404
        assert payload["error_code"] == "WORKFLOW_NOT_FOUND"


async def test_get_comfyui_workflow_参数面依赖后端(
    tmp_path: Path, workflow_library: Path
) -> None:
    """`include_parameters=true` 要 ComfyUI 后端的 `/object_info`。

    两种答案都合法、都要说清：本机**没有**后端 ⇒ 工具回 `OBJECT_INFO_UNAVAILABLE`
    （503：取不到后端 `/object_info`）；**有**后端 ⇒ 带回 `draft_parameters`。
    这条用例只钉"两条路都不崩、且形状对得上"，不假装后端一定在。
    """
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "get_comfyui_workflow", {"workflow_id": "alpha", "include_parameters": True}
        )
        if result.is_error:
            payload = _payload(result)
            assert payload["http_status"] == 503, payload
            assert payload["error_code"] == "OBJECT_INFO_UNAVAILABLE", payload
        else:
            assert isinstance(result.structured_content.get("draft_parameters"), list)


async def test_run_comfyui_workflow_两条选择子闸(
    tmp_path: Path, workflow_library: Path
) -> None:
    """两个选择子都给 ⇒ **裸文本**那句，不是紧凑 JSON。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "run_comfyui_workflow", {"workflow_id": "alpha", "source_node_id": "n1"}
        )
        assert result.is_error is True
        assert result.content[0].text == (
            "Provide at most one of workflow_id or source_node_id; do not retry with "
            "guessed ids."
        )


async def test_run_comfyui_workflow_查无与count闸(
    tmp_path: Path, workflow_library: Path
) -> None:
    """两条真走到路由的闸：未知 id ⇒ 404 那份体；`count=2` ⇒ 路由回 400 `COUNT_UNSUPPORTED`。

    改坏它：把 `count` 丢了 / 把 404 当成功 —— agent 会以为活发出去了。
    """
    async with mcp_against_real_canvas(tmp_path) as session:
        missing = await session.call_tool(
            "run_comfyui_workflow", {"workflow_id": "nope"}
        )
        assert missing.is_error is True
        payload = _payload(missing)
        assert payload["http_status"] == 404
        assert payload["error_code"] == "WORKFLOW_NOT_FOUND"

        too_many = await session.call_tool(
            "run_comfyui_workflow", {"workflow_id": "alpha", "count": 2}
        )
        assert too_many.is_error is True
        payload = _payload(too_many)
        assert payload["http_status"] == 400
        assert payload["error_code"] == "COUNT_UNSUPPORTED"


async def test_run_comfyui_workflow_自动解唯一的库(
    tmp_path: Path, workflow_library: Path
) -> None:
    """两个选择子都不给：库里**恰好一条**才自动解（本仓没有会话/画布作用域）。

    这里先删掉一条，再跑：走到"提交"那一跳 —— 本机没有 ComfyUI 后端 ⇒ 适配器回一条
    **结构化失败**（502 `SUBMIT_FAILED`）。这一格正是要验的：不崩、有码、能读。
    """
    (workflow_library / "beta.json").unlink()
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool("run_comfyui_workflow", {})
        assert result.is_error is True
        payload = _payload(result)
        assert payload["http_status"] in (502, 503), payload
        assert isinstance(payload["message"], str) and payload["message"]


async def test_get_comfyui_run_status_查无(tmp_path: Path) -> None:
    """没见过的 batch ⇒ 404 失败体：`COMFYUI_BATCH_NOT_FOUND`，码与文案都固定。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "get_comfyui_run_status", {"batch_id": "no-such-batch", "max_wait_seconds": 5}
        )
        assert result.is_error is True
        payload = _payload(result)
        assert payload["message"] == "ComfyUI 批次不存在"
        assert payload["error_code"] == "COMFYUI_BATCH_NOT_FOUND"
        assert payload["http_status"] == 404


async def test_add_comfyui_workflow_真造节点再存档(
    tmp_path: Path, workflow_library: Path
) -> None:
    """`add_comfyui_workflow` 造节点 → `canvas_list_nodes` 看得见 → `save` 幂等确认。

    这条是**跨工具**的一个真往返：造出来的节点必须真的落在画布上（不然
    `save_comfyui_workflow` 那条按 `source_node_id` 找绑定的路就断了）。

    改坏它：open 口只回一个假 `node_id`（画布上什么都没有）——下一件当场 400。
    """
    async with mcp_against_real_canvas(tmp_path) as session:
        added = await session.call_tool("add_comfyui_workflow", {"workflow_id": "alpha"})
        assert added.is_error is False, added.content[0].text
        body = added.structured_content
        assert body["status"] == "opened", body
        node_id = body["node_id"]
        assert isinstance(node_id, str) and node_id

        listed = await session.call_tool("canvas_list_nodes", {"type": "file"})
        assert [node["id"] for node in listed.structured_content["nodes"]] == [node_id]

        saved = await session.call_tool(
            "save_comfyui_workflow", {"source_node_id": node_id, "mode": "save"}
        )
        assert saved.is_error is False, saved.content[0].text
        assert saved.structured_content["saved"] is True
        assert saved.structured_content["mode"] == "save"
        assert saved.structured_content["workflow_id"] == "alpha"


async def test_save_comfyui_workflow_save_as缺name(
    tmp_path: Path, workflow_library: Path
) -> None:
    """`mode=save_as` 缺 `name` ⇒ 紧凑 JSON 失败体：`action` 与 `message` 两格固定。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "save_comfyui_workflow", {"source_node_id": "n1", "mode": "save_as"}
        )
        assert result.is_error is True
        payload = _payload(result)
        assert payload["message"] == "name is required for save_as"
        assert payload["action"] == "Save ComfyUI workflow"


async def test_edit_comfyui_workflow_两条闸(
    tmp_path: Path, workflow_library: Path
) -> None:
    """恰一个选择子 ＋ 至少一条操作：两条规则各有固定的失败文案。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        both = await session.call_tool(
            "edit_comfyui_workflow",
            {
                "workflow_id": "alpha",
                "source_node_id": "n1",
                "operations": [{"type": "remove_node", "node_id": "1"}],
            },
        )
        assert both.is_error is True
        assert _payload(both)["message"] == "Provide exactly one selector"

        # ⚠️ 空数组**到不了**这一支：schema 那一层（`minItems: 1`）先把它挡了 ⇒
        # 要验的是**缺键**那一格（工具把"没给"与"空数组"同解；schema 更早一步，
        # 空数组在入参校验时就被拒）。
        empty = await session.call_tool(
            "edit_comfyui_workflow", {"workflow_id": "alpha"}
        )
        assert empty.is_error is True
        assert _payload(empty)["message"] == (
            "No user-confirmed workflow parameter changes were provided"
        )


async def test_edit_comfyui_workflow_真改库(
    tmp_path: Path, workflow_library: Path
) -> None:
    """真改一次：删掉一个节点 —— 之后详情里的 `node_types` 少一个。

    改坏它：编辑没落盘（只回 `{saved:true}`）—— 这一条会红。
    """
    async with mcp_against_real_canvas(tmp_path) as session:
        edited = await session.call_tool(
            "edit_comfyui_workflow",
            {
                "workflow_id": "alpha",
                "operations": [{"type": "remove_node", "node_id": "2"}],
            },
        )
        # 落盘那一步要过 `object_info`（本机没有后端 ⇒ 503）；有后端时才是 200。
        if edited.is_error:
            assert _payload(edited)["error_code"] == "OBJECT_INFO_UNAVAILABLE", edited
            return
        assert edited.structured_content["saved"] is True
        assert edited.structured_content["operations_applied"] == 1
        detail = await session.call_tool("get_comfyui_workflow", {"workflow_id": "alpha"})
        assert detail.structured_content["node_types"] == ["KSampler"]


async def test_open_comfyui_解名字与解不出(
    tmp_path: Path, workflow_library: Path
) -> None:
    """名字解得出来就造节点；解不出来回裸文本错误，前缀固定为 `打开 ComfyUI 失败：`。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        ok = await session.call_tool("open_comfyui", {"workflow": "阿尔法"})
        assert ok.is_error is False, ok.content[0].text
        assert ok.structured_content["status"] == "opened"

        missing = await session.call_tool("open_comfyui", {"workflow": "不存在的名字"})
        assert missing.is_error is True
        assert missing.content[0].text.startswith("打开 ComfyUI 失败：")
