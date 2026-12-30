"""P-04 · 组跑状态只读口：`GET /api/canvas/execute-group/{executionId}/status`。

## 定位

组跑由渲染端本地 `Promise.all` 编排，终态即生成收口。本路由是补在服务端的
一个只读状态口（P-04）。撤法＝**删本路由并把 `GroupNode` 的轮询回退到
画布变化**。

## 契约（本文件钉的就是它）

- 200：`{status, completed, failed, pending, error_message}` **恰好五键**。
  `status ∈ {running, succeeded, failed}`；`completed` ＝ run_layers 里
  `outcome.ok` 的节点数（**生成收口成功，即引擎等 `/history` 完成；不是产物落画布**）。
  `error_message`：成功/在途恒 `null`；失败/崩溃取当次 `task:completed` 的**同一条错误信息**
  （拿不到就 `null`，不编）。
- 未知 executionId（重启 / 过期 / 从未出现）：**404** ＋
  `{code, message, retryable:false}`——**绝不把查不到当 done**。
- 非法 id（路径穿越字符 / 超长）：同一条 404，不落到 500、不碰文件系统。
- **只读**：GET 不推进 `execution_counter`、不写入重入状态、不重发执行。
- **无跨 execution 泄露**：两个 execution 各查各的。

## 夹具

只走 `create_app`（与 `test_execute_group_routes.py` 同一装配路径）：执行器是
建 app 时挂上的那一个实例；本文件只读它那份**内存状态**。
"""

from __future__ import annotations

import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from server.app import create_app

STATUS_CODE_NOT_FOUND = "EXECUTION_NOT_FOUND"
GROUP_EXECUTOR_NOT_WIRED_CODE = "GROUP_EXECUTOR_NOT_WIRED"
GROUP_EXECUTOR_NOT_WIRED_MESSAGE = "this app has no canvas group executor wired"


@pytest.fixture
def client(tmp_path: Any) -> TestClient:
    app = create_app(tmp_path / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


def _executor(client: TestClient) -> Any:
    return getattr(client.app.state, "canvas_group_executor")


def _status_path(execution_id: str) -> str:
    return f"/api/canvas/execute-group/{execution_id}/status"


def _node(node_id: str, node_type: str, data: dict | None = None, parent: str | None = None) -> dict:
    node: dict[str, Any] = {"id": node_id, "type": node_type, "positions": {}}
    if data is not None:
        node["data"] = data
    if parent is not None:
        node["parentId"] = parent
    return node


def _seed(client: TestClient, canvas: dict) -> None:
    version = client.get("/api/canvas").headers["x-stardust-canvas-version"]
    response = client.post(
        "/api/canvas", json=canvas, headers={"x-stardust-canvas-base-version": version}
    )
    assert response.status_code == 201, response.text


class _StubGenerateEngine:
    """只回成功回执：让后台 run_layers 真跑完，但不出网、不碰 ComfyUI。"""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def generate_image(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(payload)
        return {"ok": True}


# ── 200：恰好五键，三种 status ─────────────────────────────────────────


def test_未知_executionId_回_404_三键错误体_绝不当成_done(client: TestClient) -> None:
    response = client.get(_status_path("mvunknown-1"))
    assert response.status_code == 404
    body = response.json()
    assert body == {
        "code": STATUS_CODE_NOT_FOUND,
        "message": "group execution status is unknown (execution not found or expired)",
        "retryable": False,
    }


def test_running_快照_五键(client: TestClient) -> None:
    _executor(client).register_execution("mvrun-1", "g1", 3)
    response = client.get(_status_path("mvrun-1"))
    assert response.status_code == 200
    body = response.json()
    assert list(body.keys()) == [
        "status", "completed", "failed", "pending", "error_message",
    ]
    assert body == {
        "status": "running",
        "completed": 0,
        "failed": 0,
        "pending": 3,
        "error_message": None,
    }


def test_succeeded_终态_五键(client: TestClient) -> None:
    _executor(client).record_execution_terminal(
        "mvok-1", "g1", "succeeded", 3, 0, 3
    )
    response = client.get(_status_path("mvok-1"))
    assert response.status_code == 200
    assert response.json() == {
        "status": "succeeded",
        "completed": 3,
        "failed": 0,
        "pending": 0,
        "error_message": None,
    }


def test_failed_终态_五键_带未执行数(client: TestClient) -> None:
    _executor(client).record_execution_terminal(
        "mvbad-1", "g1", "failed", 1, 1, 5
    )
    response = client.get(_status_path("mvbad-1"))
    assert response.status_code == 200
    assert response.json() == {
        "status": "failed",
        "completed": 1,
        "failed": 1,
        "pending": 3,
        "error_message": None,
    }


def test_failed_终态_error_message_是失败原话(client: TestClient) -> None:
    """P-232b：失败错误信息（含 node_errors / 模型名）不经改写即从状态口返回，前端能直接显示。"""
    raw_error = (
        'model m1 failed: node_errors=[{"node_id": "3", "message": "CUDA out of memory"}]'
    )
    message = f"失败 1 个任务：{raw_error}"
    _executor(client).record_execution_terminal(
        "mvbadmsg-1", "g1", "failed", 0, 1, 2, message
    )
    response = client.get(_status_path("mvbadmsg-1"))
    assert response.status_code == 200
    body = response.json()
    assert body == {
        "status": "failed",
        "completed": 0,
        "failed": 1,
        "pending": 1,
        "error_message": message,
    }
    assert "node_errors" in body["error_message"]
    assert "m1" in body["error_message"]


# ── 无跨 execution 泄露 ───────────────────────────────────────────────


def test_两个_execution_各查各的(client: TestClient) -> None:
    executor = _executor(client)
    executor.record_execution_terminal("mva-1", "ga", "succeeded", 2, 0, 2)
    executor.record_execution_terminal(
        "mvb-1", "gb", "failed", 0, 1, 1, "失败 1 个任务：boom"
    )

    assert client.get(_status_path("mva-1")).json() == {
        "status": "succeeded",
        "completed": 2,
        "failed": 0,
        "pending": 0,
        "error_message": None,
    }
    assert client.get(_status_path("mvb-1")).json() == {
        "status": "failed",
        "completed": 0,
        "failed": 1,
        "pending": 0,
        "error_message": "失败 1 个任务：boom",
    }


# ── 执行器未接线：503 形状不变（P-232b 只加一格，不改错误体）─────────────


def test_执行器未接线_回_503_三键错误体_retryable_true(client: TestClient) -> None:
    client.app.state.canvas_group_executor = None
    response = client.get(_status_path("mvnowire-1"))
    assert response.status_code == 503
    assert response.json() == {
        "code": GROUP_EXECUTOR_NOT_WIRED_CODE,
        "message": GROUP_EXECUTOR_NOT_WIRED_MESSAGE,
        "retryable": True,
    }


# ── 只读：不推进计数器、不写入重入状态 ───────────────────────────────────


def test_GET_只读_不推进_execution_counter(client: TestClient) -> None:
    executor = _executor(client)
    executor.record_execution_terminal("mvro-1", "g1", "succeeded", 1, 0, 1)
    before = executor.execution_counter
    for _ in range(3):
        assert client.get(_status_path("mvro-1")).status_code == 200
    assert executor.execution_counter == before
    assert executor.running == {}


# ── 非法 id / 路径穿越：一律 404，不 500 ────────────────────────────


@pytest.mark.parametrize(
    "candidate",
    [
        "..%5C..%5Cetc",
        "a..b",
        "id%20with%20space",
        "a" * 129,
    ],
    ids=["反斜杠穿越", "点段", "空格", "超长"],
)
def test_非法_executionId_回_404_不碰盘(client: TestClient, candidate: str) -> None:
    response = client.get(_status_path(candidate))
    assert response.status_code == 404
    body = response.json()
    assert body["code"] == STATUS_CODE_NOT_FOUND
    assert body["retryable"] is False


def test_带斜杠的_executionId_到不了处理函数_也是_404(client: TestClient) -> None:
    """`{execution_id}` 是**单段**路径参数：带分隔符的 id 根本匹配不到本路由。

    这一条不钉错误体形状（那是框架的 404），只钉"不可能被当成一次合法查询"。
    """
    response = client.get("/api/canvas/execute-group/..%2F..%2Fetc/status")
    assert response.status_code == 404


# ── 真执行：execute-group 起跑 → 状态口走到终态 ────────────────────────


def test_execute_group_起跑后状态口走到_succeeded(client: TestClient) -> None:
    """真路由起跑 + 后台 run_layers 真跑完（引擎替身在调用点接口形状这一层）。

    Why 这条必须走 HTTP：`execute-group` 起跑用的执行器与状态口读的是**同一个实例**；
    只测执行器单体会漏掉"路由用了另一份执行器"这种接错线。
    """
    canvas = {
        "version": 1,
        "mode": "freeform",
        "nodes": [
            _node("g1", "group"),
            _node("a", "image", {"model_id": "m1"}, parent="g1"),
        ],
        "edges": [],
    }
    _seed(client, canvas)
    executor = _executor(client)
    executor.generate_engine = _StubGenerateEngine()

    response = client.post("/api/canvas/execute-group", json={"groupId": "g1"})
    assert response.status_code == 200
    execution_id = response.json()["executionId"]
    assert response.json()["noop"] is False

    deadline = time.monotonic() + 10.0
    body: dict[str, Any] = {}
    while time.monotonic() < deadline:
        status_response = client.get(_status_path(execution_id))
        assert status_response.status_code == 200
        body = status_response.json()
        if body["status"] != "running":
            break
        time.sleep(0.01)

    assert body == {
        "status": "succeeded",
        "completed": 1,
        "failed": 0,
        "pending": 0,
        "error_message": None,
    }


class _FailingGenerateEngine:
    """回一次引擎失败：让真实后台 run_layers 走 fail-fast 终态。"""

    def __init__(self, error: str) -> None:
        self.error = error

    async def generate_image(self, payload: dict[str, Any]) -> dict[str, Any]:
        return {"ok": False, "error": self.error}


def test_execute_group_后台失败_状态口带回失败原话(client: TestClient) -> None:
    """P-232b 端到端：execute-group 起跑 → 后台失败 → 状态口五键且错误信息不丢。

    这条走真路由 + 真后台任务：只测执行器单体会漏掉"状态存的是另一句/被截断"
    这种接线问题，而那正是前端拿不到后台失败信息的现场。
    """
    raw_error = (
        'model m1 failed: node_errors=[{"node_id": "3", "message": "CUDA out of memory"}]'
    )
    canvas = {
        "version": 1,
        "mode": "freeform",
        "nodes": [
            _node("g1", "group"),
            _node("a", "image", {"model_id": "m1"}, parent="g1"),
        ],
        "edges": [],
    }
    _seed(client, canvas)
    executor = _executor(client)
    executor.generate_engine = _FailingGenerateEngine(raw_error)

    response = client.post("/api/canvas/execute-group", json={"groupId": "g1"})
    assert response.status_code == 200
    execution_id = response.json()["executionId"]

    deadline = time.monotonic() + 10.0
    body: dict[str, Any] = {}
    while time.monotonic() < deadline:
        status_response = client.get(_status_path(execution_id))
        assert status_response.status_code == 200
        body = status_response.json()
        if body["status"] != "running":
            break
        time.sleep(0.01)

    assert body == {
        "status": "failed",
        "completed": 0,
        "failed": 1,
        "pending": 0,
        "error_message": f"失败 1 个任务：{raw_error}",
    }
    assert "node_errors" in body["error_message"]
    assert "m1" in body["error_message"]
