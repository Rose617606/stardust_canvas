"""P-487：同节点双发 = **明确拒绝**（不是排队），且拒绝可读、无副作用、完毕后可重试。

## 行为与判据

E99：同一个节点并发收到两个 `POST /api/generate/image`；第一发 201 并置
「执行中」，第二发撞上 `CanvasGroupExecutor.execute_node` 的重入闸 → 400，回体是
`NODE_EXECUTING` ＋ 中文原因，不回 `INVALID_REQUEST` ＋ 英文内部串
（`Node … is already executing …` 这类不得上屏；P-487 钉的就是这条契约）。

产品语义：**明确拒绝**（不做同节点排队）。本文件钉六条：

| 编号 | 判据 |
|---|---|
| C1 | 第二发 400，稳定码 `NODE_EXECUTING` ＋ 中文原因（`already executing` 不上屏） |
| C2 | 同节点绝不双跑：第二发一次引擎调用都不产生，首个执行号不被顶掉 |
| C3 | 错误体结构化：`reason` / `retryable` / `nodeId` / `executionId` |
| C4 | 拒绝发生在建卡**之前**：被拒请求不改画布（换提示词也不会落到正在跑的那张卡上） |
| C5 | 首发完成后同一张卡再发 ⇒ 201（拒绝不是永久钉死） |
| C6 | 不同节点的并发不受同节点闸影响（闸按节点 id 判，不按全局败者判） |

竞态兜底（前置闸与 `execute_node` 之间仍有挂起点）另有一条：把前置闸绕开、只留
执行器闸时，回体必须与前置闸**同一份可读契约**（C1/C3 不因走到哪一层而漂）。

## 夹具

同 `test_generate_routes.py`：`create_app` 起真 app，执行器换成「同一份画布服务 ＋
替身引擎」（真引擎会打远端 ComfyUI，测试不连网）。「正在执行」用执行器自己的
`running` 表摆出来——那是重入闸**唯一**的判据（`execute_node` 的 `if node_id in
self.running`），不是另造一个假开关。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from canvas.group_execution import CanvasGroupExecutor
from server.app import create_app

IMAGE_URL = "/api/generate/image"
GENERATION_TASK_URL = "/api/canvas/generation-task"
CANVAS_URL = "/api/canvas"

NODE_EXECUTING_CODE = "NODE_EXECUTING"
#: 用户面那句话的**关键片段**（完整句由后端常量给；测试只钉"说人话"这条性质，
#: 不把整句复制一份——否则改文案要改两处）。
NODE_EXECUTING_MESSAGE_MARKER = "这张卡正在生成中"
RAW_INTERNAL_MARKER = "already executing"


class _InstantEngine:
    """替身引擎：记录调用、恒回 `{"ok": True}`（不连网）。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def generate_image(self, payload: dict[str, Any]) -> Any:
        self.calls.append(("generate_image", payload))
        return {"ok": True}

    async def generate_video(self, payload: dict[str, Any]) -> Any:
        self.calls.append(("generate_video", payload))
        return {"ok": True}

    async def generate_audio(self, payload: dict[str, Any]) -> Any:
        self.calls.append(("generate_audio", payload))
        return {"ok": True}


@pytest.fixture
def engine() -> _InstantEngine:
    return _InstantEngine()


@pytest.fixture
def client(tmp_path: Path, engine: _InstantEngine) -> TestClient:
    app = create_app(tmp_path / "p487-canvas.json")
    original = app.state.canvas_group_executor
    app.state.canvas_group_executor = CanvasGroupExecutor(
        canvas_service=original.canvas_service,
        generate_engine=engine,
        assets=original.assets,
        event_bus=original.event_bus,
        workspace_path=original.workspace_path,
        model_registries=original.model_registries,
    )
    with TestClient(app) as test_client:
        yield test_client
    app.state.canvas_group_executor = original


def _create_card(client: TestClient) -> str:
    """在真画布上建一张可重跑的空图片卡（与前端点「生成」时那张同物种）。"""
    response = client.post(
        GENERATION_TASK_URL,
        json={"nodeType": "image", "modelId": "flux3_klein_t2i"},
    )
    assert response.status_code == 201, response.text
    return response.json()["nodeId"]


def _executor(client: TestClient) -> CanvasGroupExecutor:
    return client.app.state.canvas_group_executor


def _mark_running(client: TestClient, node_id: str, execution_id: str = "exec-busy") -> None:
    """把该节点摆成「正在执行」——`execute_node` 重入闸读的就是这张表。"""
    _executor(client).running[node_id] = {
        "executionId": execution_id,
        "groupId": node_id,
        "startedAt": 1,
    }


def _node_of(client: TestClient, node_id: str) -> dict[str, Any]:
    canvas = client.get(CANVAS_URL).json()
    for node in canvas["nodes"]:
        if node.get("id") == node_id:
            return node
    raise AssertionError(f"画布上找不到节点 {node_id!r}")


def _generate_body(node_id: str, *, prompt: str) -> dict[str, Any]:
    return {
        "backend": "comfyui",
        "model_id": "flux3_klein_t2i",
        "prompt": prompt,
        "filename": "p487.png",
        "source_node_id": node_id,
        "replace_node_id": node_id,
    }


# ── C1/C2/C3/C4：明确拒绝、可读、无双跑、无副作用 ─────────────────────


def test_P487_同节点双发_第二发明确拒绝且可读(
    client: TestClient, engine: _InstantEngine
) -> None:
    node_id = _create_card(client)
    _mark_running(client, node_id, execution_id="exec-busy")

    response = client.post(IMAGE_URL, json=_generate_body(node_id, prompt="第二发的提示词"))

    assert response.status_code == 400, response.text
    body = response.json()
    # C1：稳定码 ＋ 中文原因；英文内部串不得出现在回体里。
    assert body["code"] == NODE_EXECUTING_CODE
    assert NODE_EXECUTING_MESSAGE_MARKER in body["message"]
    assert RAW_INTERNAL_MARKER not in json.dumps(body, ensure_ascii=False)
    # C3：结构化——调用方（前端/agent）按码决策，不从文字里猜。
    assert body["reason"] == "node-executing"
    assert body["retryable"] is True
    assert body["nodeId"] == node_id
    assert body["executionId"] == "exec-busy"

    # C2：第二发没起跑（一次引擎调用都没有），首个执行号也没被顶掉。
    assert engine.calls == []
    assert _executor(client).running[node_id]["executionId"] == "exec-busy"

    # C4：拒绝发生在建卡之前——正在跑的那张卡数据不变（提示词没被第二发改写）。
    node = _node_of(client, node_id)
    assert "prompt" not in node["data"]
    canvas = client.get(CANVAS_URL).json()
    assert [item["id"] for item in canvas["nodes"]] == [node_id]


def test_P487_首发完成后同一张卡再发_201(client: TestClient) -> None:
    """C5：拒绝只是「此刻不行」，不是永久钉死——执行槽归还后同一张卡能重发。"""
    node_id = _create_card(client)
    _mark_running(client, node_id)

    first = client.post(IMAGE_URL, json=_generate_body(node_id, prompt="第二发的提示词"))
    assert first.status_code == 400, first.text
    assert first.json()["code"] == NODE_EXECUTING_CODE

    # 执行结束 = 重入槽归还（`execute_node` 的 finally 会 pop；这里显式摆出终态）。
    _executor(client).running.pop(node_id, None)

    second = client.post(IMAGE_URL, json=_generate_body(node_id, prompt="第二发的提示词"))
    assert second.status_code == 201, second.text
    assert second.json()["nodeId"] == node_id

    node = _node_of(client, node_id)
    assert node["data"]["prompt"] == "第二发的提示词"
    assert [item["id"] for item in client.get(CANVAS_URL).json()["nodes"]] == [node_id]


def test_P487_不同节点并发_不受同节点闸影响(client: TestClient) -> None:
    """C6：闸按节点 id 判——A 在跑不挡 B。"""
    busy_node = _create_card(client)
    idle_node = _create_card(client)
    _mark_running(client, busy_node)

    response = client.post(IMAGE_URL, json=_generate_body(idle_node, prompt="B 的提示词"))

    assert response.status_code == 201, response.text
    assert response.json()["nodeId"] == idle_node
    assert _executor(client).running[busy_node]["executionId"] == "exec-busy"


def test_P487_竞窗兜底_执行器闸回同一份可读契约(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """前置闸到 `execute_node` 之间有挂起点（并发请求可双双过前置闸）。

    最后一跳仍由执行器的原子闸兜住；它抛出的错误也必须被翻成**同一份**回体，
    不能漏成 `INVALID_REQUEST` ＋ 英文内部串。
    """
    node_id = _create_card(client)
    _mark_running(client, node_id, execution_id="exec-race")
    executor = _executor(client)
    # 只绕开前置闸，保留执行器自己的闸（`running` 表不动）。
    monkeypatch.setattr(executor, "is_node_executing", lambda node_id: False)

    response = client.post(IMAGE_URL, json=_generate_body(node_id, prompt="竞窗发"))

    assert response.status_code == 400, response.text
    body = response.json()
    assert body["code"] == NODE_EXECUTING_CODE
    assert NODE_EXECUTING_MESSAGE_MARKER in body["message"]
    assert RAW_INTERNAL_MARKER not in json.dumps(body, ensure_ascii=False)
    assert body["nodeId"] == node_id
    assert body["executionId"] == "exec-race"
