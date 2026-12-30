"""重试路由（P-275-b）——`POST /api/generation/retry`。

## 为什么有这条口

用户拍板（问题总表 P-275）：「失败后 重试/删除 要功能要有 要给人重试」。
**改前**那一格是 disabled ＋「重试接口未接（后端没有重试路由）」——不是按钮坏了，
是**后端真的没有这条口**（全仓实读零条）。**本测试**补上，判据分两档：

1. **可重跑的生成卡**（`is_reexecutable_generation_node`：image/video/audio/text、
   `model_id` 非空、status **不在**不可重跑五态）⇒ `execute_node` 重跑同一张卡；
   起跑之后把失败残留键（status/errorMessage/errorReason/retryPayload）摘掉——
   否则卡面一边挂着失败脸、一边说"正在生成"。
2. **占位卡 ＋ `retryPayload`**（**上游** MediaErrorCard 那条）⇒ 按载荷
   重建一张生成任务卡起跑，再清掉旧占位卡。

## 夹具只走 `create_app` 一条路

与 `test_generation_task_routes.py` 同一个理由：不自己 `include_router`，
否则"`create_app` 一行都不注册也全绿"。执行器换成**桩**（**本测试**判的是"路由把哪张
卡交给谁、画布上留下什么"，不是执行器自己的跑法——那由 `test_group_executor*` 守）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from canvas.group_execution import is_reexecutable_generation_node
from server.app import create_app

RETRY_URL = "/api/generation/retry"


class _FakeExecutor:
    """执行器桩：只记"谁被起跑"，回一个形状合法的 started。"""

    def __init__(self) -> None:
        self.calls: list[tuple[Any, Any]] = []

    async def execute_node(self, node_id: Any, session_id: Any) -> dict[str, Any]:
        self.calls.append((node_id, session_id))
        return {
            "executionId": "exec-retry-1",
            "totalLayers": 1,
            "executableCount": 1,
            "totalChildren": 1,
            "skipped": {"nonExecutableCount": 0},
            "message": "ok",
            "noop": False,
        }


@pytest.fixture
def executor() -> _FakeExecutor:
    return _FakeExecutor()


@pytest.fixture
def client(tmp_path: Path, executor: _FakeExecutor) -> TestClient:
    app = create_app(tmp_path / "canvas.json")
    # 真执行器会起后台层跑（引擎没接时逐节点失败）——**本测试**不测那一层。
    app.state.canvas_group_executor = executor
    with TestClient(app) as test_client:
        yield test_client


def _seed(client: TestClient, nodes: list[dict[str, Any]]) -> None:
    """用 app.py 那条真路由种画布（与 `test_generation_task_routes.py` **同一套判据**）。"""
    version = client.get("/api/canvas").headers["x-stardust-canvas-version"]
    response = client.post(
        "/api/canvas",
        json={"version": 1, "mode": "workflow", "nodes": nodes, "edges": []},
        headers={"x-stardust-canvas-base-version": version},
    )
    assert response.status_code == 201, response.text


def _disk(tmp_path: Path) -> dict[str, Any]:
    """★ **从盘上读回来**——绕开 HTTP 响应，也绕开服务的内存缓存。"""
    return json.loads((tmp_path / "canvas.json").read_text(encoding="utf-8"))


def _write_canvas_file(tmp_path: Path, nodes: list[dict[str, Any]]) -> None:
    """直接落盘（**服务端写者**那一侧的形状）。

    Why 不用 `POST /api/canvas`：`retryPayload` 是**服务端拥有键**
    （`canvas/constants.py` 的 `SERVER_OWNER_DATA_KEYS`）——整份保存时会以盘上那份为准，
    客户端递上来的会被摘掉。现场这个键是 `fail_placeholder` 在服务端写的
    （`placeholder_lifecycle.py` 的 `fail_placeholder`），夹具照现场那条路铺。
    """
    (tmp_path / "canvas.json").write_text(
        json.dumps(
            {"version": 1, "mode": "workflow", "nodes": nodes, "edges": []},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def _node(node_id: str, node_type: str, data: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": node_id,
        "type": node_type,
        "positions": {"workflow": {"x": 10, "y": 20}},
        "data": data,
    }


def _failed_media_card(node_id: str = "n1") -> dict[str, Any]:
    return _node(
        node_id,
        "image",
        {
            "model_id": "m1",
            "prompt": "落日下的旧书店",
            "params": {"aspect_ratio": "1:1"},
            "status": "error",
            "errorMessage": "1 node(s) failed: workflow-unusable",
            "errorReason": "concurrency_limit",
            "retryPayload": {"kind": "image", "modelId": "m1"},
        },
    )


def test_可重跑失败卡_重试_201_起跑同一张卡_并摘掉失败残留键(
    client: TestClient, executor: _FakeExecutor, tmp_path: Path
) -> None:
    _seed(client, [_failed_media_card()])

    response = client.post(RETRY_URL, json={"node_id": "n1"})

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["nodeId"] == "n1"
    assert body["executionId"] == "exec-retry-1"
    # 起跑的是**同一张卡**（不是又建一张——那正是 P-275 用户看到的"相同的节点"）。
    assert executor.calls == [("n1", None)]

    node = _disk(tmp_path)["nodes"][0]
    for key in ("status", "errorMessage", "errorReason", "retryPayload"):
        assert key not in node["data"], f"失败残留键没摘掉：{key} → {node['data']}"
    # 生成入参一个字节都不许动。
    assert node["data"]["model_id"] == "m1"
    assert node["data"]["prompt"] == "落日下的旧书店"
    assert node["data"]["params"] == {"aspect_ratio": "1:1"}
    assert is_reexecutable_generation_node(node) is True


@pytest.mark.parametrize(
    "status",
    ["pending", "generating", "loading", "recoverable_error", "status_unknown"],
)
def test_不可重跑五态_重试_400_且不起跑(
    client: TestClient, executor: _FakeExecutor, status: str
) -> None:
    card = _failed_media_card()
    card["data"]["status"] = status
    _seed(client, [card])

    response = client.post(RETRY_URL, json={"node_id": "n1"})

    assert response.status_code == 400, response.text
    assert response.json()["code"] == "INVALID_REQUEST"
    assert executor.calls == []


def test_没有model_id_重试_400(client: TestClient, executor: _FakeExecutor) -> None:
    card = _failed_media_card()
    card["data"].pop("model_id")
    _seed(client, [card])

    response = client.post(RETRY_URL, json={"node_id": "n1"})

    assert response.status_code == 400, response.text
    assert executor.calls == []


def test_节点不存在_重试_400(client: TestClient, executor: _FakeExecutor) -> None:
    _seed(client, [])

    response = client.post(RETRY_URL, json={"node_id": "n-missing"})

    assert response.status_code == 400, response.text
    assert "not found" in response.json()["message"].lower()
    assert executor.calls == []


@pytest.mark.parametrize("payload", [{}, {"node_id": "  "}, {"node_id": 5}, []])
def test_node_id_非法_重试_400(
    client: TestClient, executor: _FakeExecutor, payload: Any
) -> None:
    response = client.post(RETRY_URL, json=payload)

    assert response.status_code == 400, response.text
    assert response.json()["code"] == "INVALID_REQUEST"
    assert executor.calls == []


def test_占位卡带retryPayload_重试_按载荷建新卡起跑_旧卡清掉(
    executor: _FakeExecutor, tmp_path: Path
) -> None:
    _write_canvas_file(
        tmp_path,
        [
            _node(
                "ph-1",
                "placeholder",
                {
                    "prompt": "落日下的旧书店",
                    "model": "H3 文生视频",
                    "status": "error",
                    "errorReason": "concurrency_limit",
                    "errorMessage": "模型并发已满",
                    "retryPayload": {
                        "kind": "image",
                        "modelId": "m1",
                        "prompt": "落日下的旧书店",
                        "params": {"aspect_ratio": "1:1"},
                        "imagePaths": [],
                        "textPaths": [],
                    },
                },
            )
        ],
    )
    app = create_app(tmp_path / "canvas.json")
    app.state.canvas_group_executor = executor
    with TestClient(app) as client:

        response = client.post(RETRY_URL, json={"node_id": "ph-1"})

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["retriedFrom"] == "ph-1"
    new_node_id = body["nodeId"]
    assert isinstance(new_node_id, str) and new_node_id and new_node_id != "ph-1"
    assert body["executionId"] == "exec-retry-1"
    assert executor.calls == [(new_node_id, None)]

    disk = _disk(tmp_path)
    ids = [node["id"] for node in disk["nodes"]]
    assert "ph-1" not in ids, f"旧失败占位卡没清掉：{ids}"
    new_node = next(node for node in disk["nodes"] if node["id"] == new_node_id)
    assert new_node["type"] == "image"
    assert new_node["data"]["model_id"] == "m1"
    assert new_node["data"]["prompt"] == "落日下的旧书店"
    assert is_reexecutable_generation_node(new_node) is True


def test_占位卡没有retryPayload_重试_400(client: TestClient, executor: _FakeExecutor) -> None:
    _seed(
        client,
        [
            _node(
                "ph-1",
                "placeholder",
                {"prompt": "x", "model": "m", "status": "error", "errorMessage": "普通失败"},
            )
        ],
    )

    response = client.post(RETRY_URL, json={"node_id": "ph-1"})

    assert response.status_code == 400, response.text
    assert response.json()["code"] == "INVALID_REQUEST"
    assert executor.calls == []
