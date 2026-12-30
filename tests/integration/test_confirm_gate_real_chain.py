r"""★ IT-6 集成用例：确认门的**端到端真链**（真 MCP 客户端 → 真 stdio 子进程 → 真 canvas）。

## 这一层既有覆盖缺什么

`tests/mcp_server/test_confirm_gate.py`（43 例）到得了"真 stdio 子进程"（`test_真stdio子进程_modern世代_首轮中间结果_二轮批了才跑`／`test_真stdio子进程_能力逐请求生效_空对象算声明form`），
但那两例的画布是**死端口**（`STARDUST_CANVAS_BASE_URL=http://127.0.0.1:1`）⇒ 只证到
"过了闸、进了 handler"，**不证"操作真落到画布"**——确认门包自己的报告**第四节**第 9 条就**记着**
这一格（`2026-10-14-包E-MCP确认门-报告` 计划记录）。超时自拒那一格也只在进程内用
可推的钟（`FakeClock`）测过，**没有真时钟端到端**。本测试补的正是这两样，且客户端换成
**真 SDK**（`mcp` 2.3.0 的 `ClientSession` ＋ `server/discover`，谈成 `2026-07-28`）。

## 判据（三个场景，副作用一律用 canvas API **独立回读**，不看工具自己的回执）

- **A 批了真落盘**：写操作 `edit_comfyui_workflow` 过闸 ⇒ 首轮回 `input_required`
  （`inputRequests.confirm` ＝ `elicitation/create`，form 模式）⇒ **首轮之后、批准之前**
  画布回读**未变**（拦下＝handler 真没跑）⇒ 二轮 `accept`＋`decision=confirm` ⇒ 工具回
  `{saved:true,…}` 且画布回读**变成批的那一发**；
- **B 到点自拒**：窗口 3s（`STARDUST_CONFIRM_TIMEOUT_MS=3000`），首轮拿票后**真睡 4.2s** 再答
  `accept` ⇒ 回 `isError` 且带 `confirmation_expired`，**画布未变**（判决到了也不放行）；
- **E 目标态拒**：**同一代**（modern 2026-07-28）但客户端**不声明 elicitation**（不给回调）
  ⇒ 回 `isError` 且带 `confirmation_unavailable`，**画布未变**（"能问而不给问"⇒ 拒）。

场景 D（SDK 高层 `Client` ＋ `elicitation_callback` 自动驱动 MRTR）在一次性真链探针（不入本仓）
的探针里验过；本测试用低层 `ClientSession` 手工驱动那两轮——**原始帧**因此可逐条核对
（`mcp` 的会话对象不做帧记录，本测试不引第二条 tap 依赖）。

## 撤掉什么会红

- `src/mcp_server/registry.py` 里把确认门那道 `check` 去掉（或挪到 handler **之后**）
  ⇒ A 的"批准之前未变"与 B/E 的"未变"都会红（操作提前落盘）；
- `src/mcp_server/confirm_gate.py` 的窗口判据（`_resolve` 里 `self._clock() >= expires_at`
  那一支）改掉 ⇒ B 红；目标态那一支（问不了 ＋ 在 MRTR 世代）改成放行 ⇒ E 红；
- 工具声明改了 `requires_confirmation` ⇒ 首轮不再回 `input_required`，A/B/E 全红。

## 两处**有意砍掉**的（取舍写在案）

1. **"没有说明书缓存就 503"那条对照**：已跑过，要走 ComfyUI 的 **60s** HTTP 超时
   （哑服务只 accept 不响应）——与"单文件 < 40s"冲突，砍掉；它留在
   一次性真链探针（不入本仓）的证据里（跑出来：60.4s 后 503
   `OBJECT_INFO_UNAVAILABLE`，**一个字节不写**）。
2. **`source_node_id` 支**（编辑时同步写节点 `data.prompt` 那一半）没进本测试：它要先有
   ComfyUI 插件节点，属另一条链；本测试只钉 `workflow_id` 支。

## 依赖（**不许依赖真机文件**）

编辑口落盘前要 ComfyUI 说明书（`src/server/routers/comfyui_workflows.py` 的
`build_object_info_store().read()`），而这套环境的 ComfyUI 是哑服务 ⇒ 缓存**必须预置**。
最小的那一份落 `tests/fixtures/comfyui_object_info_minimal.json`，本测试拷进 tmp 工作区
（服务进程用 `COMFYUI_WORKSPACE_DIR` 指过去）——真部署里那份由一次成功拉取写下。
"""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

import httpx
import pytest
from mcp import StdioServerParameters, types
from mcp.client.session import ClientSession
from mcp.client.stdio import stdio_client

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[2]
OBJINFO_FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "comfyui_object_info_minimal.json"

#: 确认请求在 `inputRequests` / `inputResponses` 里的键（`confirm_gate.CONFIRM_REQUEST_KEY`；写死＝合约）。
CONFIRM_REQUEST_KEY = "confirm"
#: 表单那一格的名字与两个值（`confirm_gate` 的 `CONFIRM_DECISION_FIELD` / 两个 decision）。
DECISION_FIELD = "decision"
DECISION_CONFIRM = "confirm"

#: 确认窗口（毫秒）——B 场景要"到点"，把它压到 3s（缺省是 5 分钟）。
CONFIRM_TIMEOUT_MS = 3000
#: 到点场景里真睡多久（窗口 3s ＋ 1.2s 余量）。
TIMEOUT_WAIT_SECONDS = CONFIRM_TIMEOUT_MS / 1000 + 1.2

TOOL = "edit_comfyui_workflow"
WORKFLOW_ID = "it6-gate"
NODE_ID = "1"

#: 进货用的提交格式图（两个节点类都在 `tests/fixtures/comfyui_object_info_minimal.json` 里）。
GRAPH: dict[str, Any] = {
    NODE_ID: {"class_type": "CLIPTextEncode",
              "inputs": {"text": "BEFORE", "clip": ["2", 0]}},
    "2": {"class_type": "CheckpointLoaderSimple",
          "inputs": {"ckpt_name": "sdxl.safetensors"}},
}


def _edit_arguments(value: str) -> dict[str, Any]:
    return {**{"workflow_id": WORKFLOW_ID},
            "operations": [{"type": "set_node_parameter", "node_id": NODE_ID,
                            "parameter": "text", "value": value}]}


def _mcp_env(server) -> dict[str, str]:
    return {
        "STARDUST_CANVAS_BASE_URL": server.base_url,
        "STARDUST_CONFIRM_TIMEOUT_MS": str(CONFIRM_TIMEOUT_MS),
        "STARDUST_MCP_LOG_LEVEL": "INFO",
        "PYTHONIOENCODING": "utf-8",
        # 子进程 `python -m mcp_server` 必须导入**本 lane** 的包：共享 venv 的 editable
        # 安装指向主检出树（旧代码），不钉这里的 PYTHONPATH 会静默跑错版本。
        "PYTHONPATH": str(REPO_ROOT / "src"),
    }


@asynccontextmanager
async def _mcp_session(server, errlog_path: Path, *,
                       declare_elicitation: bool) -> AsyncIterator[ClientSession]:
    """起一个真 stdio MCP 子进程（`python -m mcp_server`，＝生产入口），世代走 modern。

    `declare_elicitation=False` ⇒ **不给 elicitation 回调** ⇒ SDK 的 `_build_capabilities`
    就不发那一格（`mcp/client/session.py`）⇒ 服务端 `_can_ask_user` 判"问不了"——E 场景
    要的正是这一格。
    """
    params = StdioServerParameters(
        command=sys.executable,  # pytest 就跑在 .venv 里
        args=["-m", "mcp_server"],
        cwd=str(REPO_ROOT),
        env=_mcp_env(server),
    )

    async def _elicit(_context, _params):
        # 本测试手工驱动那两轮（读原始帧）；回调只为"声明能力"而存在。
        return types.ElicitResult(action="decline")

    errlog = open(errlog_path, "w", encoding="utf-8")
    async with stdio_client(params, errlog=errlog) as (read, write):
        session = ClientSession(
            read, write,
            elicitation_callback=_elicit if declare_elicitation else None,
        )
        async with session:
            await session.discover()  # 探 server/discover ⇒ 谈成 2026-07-28
            assert session.protocol_version == "2026-07-28", session.protocol_version
            yield session
    errlog.close()


def _first_frame(result) -> types.InputRequiredResult:
    """首轮必须是"问人"的中间结果——形状逐条钉住（这也正是这一件产品要的东西）。"""
    assert isinstance(result, types.InputRequiredResult), (
        f"首轮该回中间结果，实收：{type(result).__name__} {result!r}")
    assert CONFIRM_REQUEST_KEY in (result.input_requests or {}), result.input_requests
    assert result.request_state, "中间结果没带 requestState"
    request = result.input_requests[CONFIRM_REQUEST_KEY]
    assert request.method == "elicitation/create", request
    params = request.params
    assert params.mode == "form", params  # form 模式的受限子集（不是 url 模式）
    schema = params.requested_schema or {}
    assert list(schema.get("properties") or {}) == [DECISION_FIELD], schema
    assert schema["properties"][DECISION_FIELD]["enum"] == ["confirm", "reject"], schema
    assert schema.get("required") == [DECISION_FIELD], schema
    return result


def _errored(result) -> str:
    assert isinstance(result, types.CallToolResult), type(result).__name__
    assert result.is_error is True, result
    return result.content[0].text  # type: ignore[union-attr]


async def _canvas_text(canvas: httpx.AsyncClient) -> Any:
    """副作用核对口：导出提交格式本体，读回那个被编辑的输入格。"""
    response = await canvas.get(f"/api/comfyui/workflows/{WORKFLOW_ID}/export")
    assert response.status_code == 200, f"{response.status_code}: {response.text[:200]}"
    return response.json()[NODE_ID]["inputs"]["text"]


async def test_确认门真链_批了真落库_超时自拒_目标态拒(server_factory, tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    object_info_root = tmp_path / "comfyui-workspace"
    (object_info_root / ".stardust").mkdir(parents=True)
    shutil.copy(OBJINFO_FIXTURE, object_info_root / ".stardust" / "object_info.json")
    # 工作流库目录**要先存在**（`workflow_library.py` 的 `_require_workflow_dir`：不在就抛，
    # 而"目录配错"与"这个 id 不在"是两种错）——空目录是合法状态。
    workflow_library = workspace / "comfyui-workflows"
    workflow_library.mkdir()

    # ★ 两个根都要指进 tmp（真机不碰）：
    #   - `COMFYUI_WORKSPACE_DIR`：说明书缓存（`.stardust/object_info.json`）的父目录；
    #   - `COMFYUI_WORKFLOW_DIR`：**工作流库**——不给它时缺省是进程 cwd 下的相对路径
    #     `comfyui-workflows`（`engines/workflow_library.py` 的三级兜底），即**仓里那个共享
    #     库**：第一版就是这么写的，跑的时候把 `it6-gate*.json` 写进了
    #     `<repo>/comfyui-workflows/`（已逐项清掉），而且第二次跑会撞名 ⇒ 进货拿到
    #     `it6-gate-1`、用例却读硬编码的 `it6-gate` ⇒ **读到上一轮的陈旧文件**（假红/假绿）。
    #     同类件＝`tests/integration/test_error_body_real_path.py` 的 `COMFYUI_WORKFLOW_DIR`。
    server = server_factory(
        workspace,
        extra_env={
            "COMFYUI_WORKSPACE_DIR": str(object_info_root),
            "COMFYUI_WORKFLOW_DIR": str(workflow_library),
        },
    )

    async with httpx.AsyncClient(base_url=server.base_url, timeout=30.0) as canvas:
        # ── 备料：把那条被编辑的工作流进到库（multipart，字段名 file）────────────
        imported = await canvas.post(
            "/api/comfyui/workflows/import",
            files={"file": (f"{WORKFLOW_ID}.json", json.dumps(GRAPH), "application/json")},
        )
        assert imported.status_code == 200, f"{imported.status_code}: {imported.text[:200]}"
        # ★ 库隔离的哨兵：进货拿回的 id 必须与请求的**完全一致**。撞名时路由会退避成
        # `<词干>-<n>`（`_unique_workflow_id`）——那说明库不是干净的，本用例会静默读到
        # 上一轮那份，所以在这里当场红。
        assert imported.json()["workflow"]["id"] == WORKFLOW_ID, (
            f"工作流库不是干净的（隔离没生效？）：{imported.text[:200]}")
        assert await _canvas_text(canvas) == "BEFORE"

        # ── 场景 A：批了 ⇒ 操作真落到 canvas ────────────────────────────────────
        approved_value = "APPROVED-BY-HUMAN"
        async with _mcp_session(server, tmp_path / "mcp-A.log",
                                declare_elicitation=True) as session:
            first = _first_frame(await session.call_tool(
                TOOL, _edit_arguments(approved_value), allow_input_required=True))
            # ★ 负对照：票已建、人还没批 ⇒ 画布**未变**（拦下＝handler 真没跑）
            assert await _canvas_text(canvas) == "BEFORE", "首轮就把活干了——闸没拦在 handler 之前"

            second = await session.call_tool(
                TOOL, _edit_arguments(approved_value),
                input_responses={CONFIRM_REQUEST_KEY: types.ElicitResult(
                    action="accept", content={DECISION_FIELD: DECISION_CONFIRM})},
                request_state=first.request_state,
                allow_input_required=True,
            )
        assert isinstance(second, types.CallToolResult), type(second).__name__
        assert second.is_error is False, second
        assert second.structured_content is not None
        assert second.structured_content.get("saved") is True, second.structured_content
        assert await _canvas_text(canvas) == approved_value, "批了却没落到画布"

        # ── 场景 B：到点不答 ⇒ 自拒（真时钟），画布不动 ──────────────────────────
        async with _mcp_session(server, tmp_path / "mcp-B.log",
                                declare_elicitation=True) as session:
            first_b = _first_frame(await session.call_tool(
                TOOL, _edit_arguments("SHOULD-NEVER-LAND"), allow_input_required=True))
            await asyncio.sleep(TIMEOUT_WAIT_SECONDS)
            second_b = await session.call_tool(
                TOOL, _edit_arguments("SHOULD-NEVER-LAND"),
                input_responses={CONFIRM_REQUEST_KEY: types.ElicitResult(
                    action="accept", content={DECISION_FIELD: DECISION_CONFIRM})},
                request_state=first_b.request_state,
                allow_input_required=True,
            )
        expired_text = _errored(second_b)
        assert "confirmation_expired" in expired_text, expired_text
        assert "TOOL_CONFIRM_REJECT" in expired_text, expired_text
        assert await _canvas_text(canvas) == approved_value, "到点自拒却把活干了"

        # ── 场景 E：modern 世代但**不声明 elicitation** ⇒ 目标态 = 拒 ─────────────
        async with _mcp_session(server, tmp_path / "mcp-E.log",
                                declare_elicitation=False) as session:
            result_e = await session.call_tool(
                TOOL, _edit_arguments("NO-CAPABILITY"), allow_input_required=True)
        unavailable_text = _errored(result_e)
        assert "confirmation_unavailable" in unavailable_text, unavailable_text
        assert await _canvas_text(canvas) == approved_value, "目标态拒却把活干了"
