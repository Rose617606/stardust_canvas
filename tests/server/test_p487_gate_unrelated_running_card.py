"""P-487 补牙：`replace_node_id` 指向**正在跑但不会被复用**的卡时不许误拒。

## 缺口

`_node_executing_target` 只在「`replace_node_id` 指向同类型、可重跑的生成卡」时才
拒绝；否则建卡会新建一张卡（新 id，不可能撞执行器重入闸）。变异里把
「同类型 / 可重跑」两道确认删掉后既有 302P 全绿——没有用例构造：

- 正在跑的卡**类型不同**（video 卡 vs image 请求）；
- 正在跑的卡**同类型但不可重跑**（status 五态之一）。

这两种都应 **201 新建卡**，不是 400 `NODE_EXECUTING`。另保留一条同类型且可重跑的
对照，确保拒绝语义没有被本补丁放宽。

只新增本文件；不改 P-487 冻结的 5 件。
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from test_p487_route_error_contract import (
    CANVAS_URL,
    GENERATION_TASK_URL,
    IMAGE_URL,
    _executor,
    _generate_body,
    _mark_running,
    client,
    engine,
)


def _create_card_of_type(client: TestClient, node_type: str, model_id: str) -> str:
    response = client.post(
        GENERATION_TASK_URL,
        json={"nodeType": node_type, "modelId": model_id},
    )
    assert response.status_code == 201, response.text
    return response.json()["nodeId"]


def _set_card_status(client: TestClient, node_id: str, status: str) -> None:
    version_response = client.get(CANVAS_URL)
    version = version_response.headers["x-stardust-canvas-version"]
    canvas: dict[str, Any] = version_response.json()
    node = next(item for item in canvas["nodes"] if item["id"] == node_id)
    node["data"]["status"] = status
    saved = client.post(
        CANVAS_URL,
        json=canvas,
        headers={"x-stardust-canvas-base-version": version},
    )
    assert saved.status_code == 201, saved.text
    current = next(
        item for item in client.get(CANVAS_URL).json()["nodes"] if item["id"] == node_id
    )
    assert current["data"]["status"] == status


def test_P487_运行中是异类型卡_不误拒_201新建卡(
    client: TestClient, engine
) -> None:
    """video 卡在跑，image 请求拿它当 `replace_node_id` ⇒ 不会复用，201 新建。"""
    video_id = _create_card_of_type(client, "video", "h3_t2v")
    _mark_running(client, video_id, execution_id="exec-video")

    response = client.post(IMAGE_URL, json=_generate_body(video_id, prompt="image 新建"))

    assert response.status_code == 201, response.text
    created = response.json()["nodeId"]
    assert created != video_id
    canvas = client.get(CANVAS_URL).json()
    ids = [node["id"] for node in canvas["nodes"]]
    assert video_id in ids and created in ids
    created_node = next(node for node in canvas["nodes"] if node["id"] == created)
    assert created_node["type"] == "image"
    # 正在跑的 video 卡执行号没被动过。
    assert _executor(client).running[video_id]["executionId"] == "exec-video"


def test_P487_运行中同类型但不可重跑_不误拒_201新建卡(
    client: TestClient, engine
) -> None:
    """同类型 image 卡但 status=pending（五态之一） ⇒ 不复用，201 新建。"""
    busy_id = _create_card_of_type(client, "image", "flux3_klein_t2i")
    _set_card_status(client, busy_id, "pending")
    _mark_running(client, busy_id, execution_id="exec-pending")

    response = client.post(IMAGE_URL, json=_generate_body(busy_id, prompt="image 新建"))

    assert response.status_code == 201, response.text
    created = response.json()["nodeId"]
    assert created != busy_id
    canvas = client.get(CANVAS_URL).json()
    old = next(node for node in canvas["nodes"] if node["id"] == busy_id)
    assert old["data"]["status"] == "pending"
    assert _executor(client).running[busy_id]["executionId"] == "exec-pending"


def test_P487_运行中同类型且可重跑_仍拒绝_对照(
    client: TestClient, engine
) -> None:
    """对照组：同类型、可重跑的正在跑卡 ⇒ 仍 400 `NODE_EXECUTING`，不许被放宽。"""
    node_id = _create_card_of_type(client, "image", "flux3_klein_t2i")
    _mark_running(client, node_id, execution_id="exec-image")

    response = client.post(IMAGE_URL, json=_generate_body(node_id, prompt="第二发"))

    assert response.status_code == 400, response.text
    body = response.json()
    assert body["code"] == "NODE_EXECUTING"
    assert body["nodeId"] == node_id
    assert body["executionId"] == "exec-image"
    assert engine.calls == []
