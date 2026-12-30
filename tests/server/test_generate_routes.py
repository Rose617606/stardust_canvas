r"""E 族：两条生成口的线上契约——`POST /api/generate/image|video`。

## 判据面（形状、状态码、DTO 约束）

| 这一格 | 现时行为 |
|---|---|
| 路径 | `api/generate/image` / `api/generate/video` 两个口 |
| 状态码 | 成功一律 **201**（`@Post` 不带 `@HttpCode`，框架默认 `CREATED`） |
| DTO 白名单 | 图片 12 键、视频 15 键；白名单外的键回 400 `property <key> should not exist` |
| 约束文案 | 由 `canvas/asset_center/dto_adapter.py` 的 `_constraint_passes` / `_message` 生成 |

## 已固定的行为

- 回体 `{ok, nodeId, executionId, plan}`
- `backend` 归一为 `comfyui`
- 四个 path 数组 → 卡上的 `reference*Ids`
- `model_id` 必填；`count>1` 显式 400 `COUNT_UNSUPPORTED`

## 夹具

`create_app` 起真 app（`generation` 路由由 `app.py` 注册，本文件**不再 include_router**），
再把 `app.state.canvas_group_executor` 换成**同一份画布服务 ＋ 替身引擎**的执行器——
真引擎会去打远端 ComfyUI（本仓红线：测试不连网）。
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from canvas.group_execution import EXECUTION_STATUS_RUNNING, CanvasGroupExecutor
from canvas.node_size import IMAGE_CARD_DEFAULT_SIZE
from canvas.placement import rects_overlap
from engines.canvas_materializer import CanvasMaterializer
from engines.workflow_library import WorkflowLibrary
from server.app import (
    CANVAS_BASE_VERSION_HEADER,
    CANVAS_VERSION_HEADER,
    create_app,
)
from server.routers.generation import GENERATION_TASK_CARD_GAP_PX

IMAGE_URL = "/api/generate/image"
VIDEO_URL = "/api/generate/video"

# 一条**合法**的图片请求体（全部落在白名单内）——各用例在它上面改一格。
CLEAN_IMAGE_BODY: dict[str, Any] = {
    "backend": "nano_banana",
    "model_id": "h3_t2v",
    "prompt": "一只猫",
    "filename": "cat.png",
}
CLEAN_VIDEO_BODY: dict[str, Any] = {
    "backend": "minimax",
    "model_id": "h3_t2v",
    "filename": "clip.mp4",
}


class RecordingEngine:
    """替身引擎：记录调用、恒回 `{"ok": True}`（**不连网**）。"""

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
def engine() -> RecordingEngine:
    return RecordingEngine()


@pytest.fixture
def client(tmp_path: Path, engine: RecordingEngine) -> TestClient:
    app = create_app(tmp_path / "generate-canvas.json")
    # 执行器换成"同一份画布服务 ＋ 替身引擎"：`execute_node` 会在真画布上找那张卡
    # （考的就是"卡真落盘了、也能被拾起来"），而引擎一次网络都不发。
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


# ── P-284 B / P-287：新卡让位＋产物落位（用户点的那张生成卡旁）─────────
#
# 这一组不验"卡建出来了"，验**两张卡落在哪**：假引擎收到执行器拼的载荷后，
# 用**真** `CanvasMaterializer` 把它物化到**真**画布服务上（只把 vault 换成假件，
# 免得产物文件得真的存在）。这样一跳都不绕开生产链。

# 假 vault 回的第一条资产 id——测试按它找产物节点。
MATERIALIZED_ASSET_ID = "asset-p284"


class _EnrollingVault:
    """假 vault：入册恒成功，回一行照真库形状的资产。产物文件**不要求真存在**。

    `records` 留着**每一行**（真库不删旧行）：E96-Ⅴ-8 的第二轮覆盖只换画布上那个
    `assetId`，第一轮的资产行必须仍在库里。
    """

    def __init__(self) -> None:
        self.enroll_count = 0
        self.records: list[dict[str, Any]] = []

    def enroll_asset(self, absolute: str, *, name: str, metadata: dict[str, Any]) -> Any:
        self.enroll_count += 1
        asset_id = (
            MATERIALIZED_ASSET_ID
            if self.enroll_count == 1
            else f"{MATERIALIZED_ASSET_ID}-{self.enroll_count}"
        )
        record = {
            "id": asset_id,
            "type": "image",
            "name": name,
            "path": "output_files/p284-product.png",
            "metadata": {"width": 1024, "height": 768},
        }
        self.records.append(record)
        return SimpleNamespace(kind="enrolled", record=record)


class MaterializingEngine(RecordingEngine):
    """收到载荷就**真物化**（入册 → 建节点 → 连边 → 存画布），其余同父类。

    `fail_next=True` 时下一次 `generate_image` 直接抛（模拟引擎/提交失败），
    物化器一次都不跑——失败安全用例靠这一格量"旧图还在不在"。
    """

    def __init__(self, canvas_service: Any, output_path: Path) -> None:
        super().__init__()
        self._canvas_service = canvas_service
        self._vault = _EnrollingVault()
        self._output_path = output_path
        self.fail_next = False

    async def generate_image(self, payload: dict[str, Any]) -> Any:
        self.calls.append(("generate_image", payload))
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("p284-引擎失败（用例摆的）")
        materializer = CanvasMaterializer(
            vault=self._vault, canvas_service=self._canvas_service
        )
        await materializer.materialize(
            payload=payload,
            prompt_id="p284",
            outputs=[str(self._output_path)],
        )
        return {"ok": True}


@pytest.fixture
def materializing_client(tmp_path: Path) -> Any:
    """真 app ＋ 真画布服务 ＋ **会物化**的假引擎（不连网、不碰 ComfyUI）。"""
    app = create_app(tmp_path / "generate-canvas.json")
    original = app.state.canvas_group_executor
    output_path = tmp_path / "output_files" / "p284-product.png"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(b"p284-product")
    engine = MaterializingEngine(app.state.canvas_service, output_path)
    # 用例要读假 vault 的入册记录（旧资产行仍在库）与失败开关——显式挂到 state，
    # 不靠 TestClient 的内部属性。
    app.state.materializing_engine = engine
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


def _wait_for_asset_node(
    client: TestClient, asset_id: str, timeout_seconds: float = 5.0
) -> dict[str, Any]:
    """等后台物化把产物节点写进画布（超时＝后台那一跳没走完，测试红）。"""
    deadline = time.monotonic() + timeout_seconds
    last_nodes: list[dict[str, Any]] = []
    while time.monotonic() < deadline:
        last_nodes = canvas_of(client)["nodes"]
        for node in last_nodes:
            if node.get("assetId") == asset_id:
                return node
        time.sleep(0.02)
    raise AssertionError(
        f"后台物化没在 {timeout_seconds}s 内写出 assetId={asset_id!r} 的节点；"
        f"画布上现有 {len(last_nodes)} 个节点"
    )


def _node_rect(node: dict[str, Any]) -> dict[str, float]:
    """节点的画布矩形（`workflow` 模式）：位置 ＋ 尺寸（缺尺寸时按卡片默认）。"""
    position = node["positions"]["workflow"]
    size = node.get("size") or IMAGE_CARD_DEFAULT_SIZE
    return {
        "x": position["x"],
        "y": position["y"],
        "width": size["width"],
        "height": size["height"],
    }


def _wait_for_execution_status(
    client: TestClient, execution_id: str, timeout_seconds: float = 5.0
) -> dict[str, Any]:
    """等后台执行收口（终态五键快照）；超时＝后台那一跳没走完，测试红。"""
    executor = client.app.state.canvas_group_executor
    deadline = time.monotonic() + timeout_seconds
    last: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        last = executor.execution_status(execution_id)
        if last is not None and last.get("status") != EXECUTION_STATUS_RUNNING:
            return last
        time.sleep(0.02)
    raise AssertionError(
        f"执行 {execution_id!r} 没在 {timeout_seconds}s 内收口；最后读数={last!r}"
    )


def canvas_of(client: TestClient) -> dict[str, Any]:
    response = client.get("/api/canvas")
    assert response.status_code == 200, response.text
    return response.json()


def node_of(client: TestClient, node_id: str) -> dict[str, Any]:
    for node in canvas_of(client)["nodes"]:
        if node.get("id") == node_id:
            return node
    raise AssertionError(f"画布上找不到节点 {node_id!r}")


def post_generate(client: TestClient, url: str, body: dict[str, Any]) -> Any:
    return client.post(url, json=body)


# ── 一、201、回体、卡落盘 ───────────────────────────────────────────


def test_生成图片_201_回体四键(client: TestClient) -> None:
    """回体四键 `{ok, nodeId, executionId, plan}`（顺序固定）——201。"""
    response = post_generate(client, IMAGE_URL, CLEAN_IMAGE_BODY)
    assert response.status_code == 201, response.text
    body = response.json()
    assert list(body) == ["ok", "nodeId", "executionId", "plan"]
    assert body["ok"] is True
    assert body["nodeId"]
    assert body["executionId"]
    assert body["plan"]["noop"] is False
    assert body["plan"]["totalLayers"] == 1
    assert body["plan"]["executableCount"] == 1


def test_生成图片_卡真的落盘且拾得起来(client: TestClient) -> None:
    """卡在**权威文件**上（不是入参对象）：type/model_id/backend/prompt 逐格。"""
    node_id = post_generate(client, IMAGE_URL, CLEAN_IMAGE_BODY).json()["nodeId"]
    node = node_of(client, node_id)
    assert node["type"] == "image"
    assert node["isEmpty"] is True
    assert node["data"]["model_id"] == "h3_t2v"
    assert node["data"]["prompt"] == "一只猫"


def test_生成图片_backend_归一为本地引擎那个(client: TestClient) -> None:
    """★「放宽 backend」：客户端送任意 backend 名（如 `nano_banana`）也收，落卡归一
    `comfyui`（`src/engines/comfyui_engine.py` 的 `ENGINE_BACKEND`）。"""
    node_id = post_generate(client, IMAGE_URL, CLEAN_IMAGE_BODY).json()["nodeId"]
    assert node_of(client, node_id)["data"]["backend"] == "comfyui"


def test_生成视频_201_与节点类型(client: TestClient) -> None:
    """视频那条 `prompt` **可选**（`GenerateVideoDto.prompt` 只有 `@IsString @IsOptional`，
    与图片那条的 `@IsNotEmpty` 不同）。"""
    response = post_generate(client, VIDEO_URL, CLEAN_VIDEO_BODY)
    assert response.status_code == 201, response.text
    node = node_of(client, response.json()["nodeId"])
    assert node["type"] == "video"
    assert "prompt" not in node["data"]


def test_生成两条_不消费的字段收下但不落卡(client: TestClient) -> None:
    """`display_prompt` / `source_node_id` / `source_tool` / `new_round` / `filename`
    ——收下（不 400）、**不落卡**（P-284 B 之后 `source_node_id` 只当建卡落位锚点，
    仍然不进卡的 `data`；日志里对它不在画布上那一格有 warning）。"""
    body = {
        **CLEAN_VIDEO_BODY,
        "display_prompt": "显示用",
        "source_node_id": "n-src",
        "source_tool": "shell",
        "new_round": True,
    }
    response = post_generate(client, VIDEO_URL, body)
    assert response.status_code == 201, response.text
    data = node_of(client, response.json()["nodeId"])["data"]
    for key in ("display_prompt", "source_node_id", "source_tool", "new_round", "filename"):
        assert key not in data, key


# ── 一之二、E96：生成落点与产物回填 ─────────────────────────────
#
# 从 HTTP 口一路走到 `CanvasMaterializer`（真画布服务）：空生成卡复用原 id；
# 已有媒体卡保留下游派生，但中间任务卡必须原地长成有内容的产物卡。


def test_空生成卡_复用原卡且产物原地回填(materializing_client: TestClient) -> None:
    """E96：空生成卡不能再长成「原空卡＋新空卡＋产物卡」三张。

    `replace_node_id` 指向一张没有旧媒体的生成卡时，本次请求复用它的 id 与位置；
    产物仍回填同一节点。`model_id/prompt/params` 是生成身份，物化后不许丢。
    """
    client = materializing_client
    source_position = {"x": 2000, "y": 1500}
    source_response = client.post(
        "/api/canvas/generation-task",
        json={
            "nodeType": "image",
            "modelId": "flux3_klein_t2i",
            "position": source_position,
        },
    )
    assert source_response.status_code == 201, source_response.text
    source_id = source_response.json()["nodeId"]

    response = post_generate(
        client,
        IMAGE_URL,
        {
            **CLEAN_IMAGE_BODY,
            "params": {"order": "1"},
            "source_node_id": source_id,
            "replace_node_id": source_id,
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["nodeId"] == source_id

    product = _wait_for_asset_node(client, MATERIALIZED_ASSET_ID)
    assert product["id"] == source_id
    assert product["positions"]["workflow"] == source_position
    assert "isEmpty" not in product
    assert product["data"]["model_id"] == "h3_t2v"
    assert product["data"]["prompt"] == "一只猫"
    assert product["data"]["params"] == {"order": "1"}
    assert len(canvas_of(client)["nodes"]) == 1
    assert canvas_of(client)["edges"] == []


def test_已有媒体卡_第二轮单结果原地覆盖旧图(
    materializing_client: TestClient,
) -> None:
    """E96-Ⅴ-8：一次出一个结果 ⇒ **回原卡**（同一 node id），不新建下游卡。

    第一轮空卡原地出图之后，第二轮**不再**长出一张下游任务卡：同一张卡换第二份
    产物，画布仍 1 个节点、没有派生边；第一份资产行仍留在库里（只换引用，不删旧行）。
    """
    client = materializing_client
    source_response = client.post(
        "/api/canvas/generation-task",
        json={"nodeType": "image", "modelId": "flux3_klein_t2i"},
    )
    source_id = source_response.json()["nodeId"]
    request_body = {
        **CLEAN_IMAGE_BODY,
        "source_node_id": source_id,
        "replace_node_id": source_id,
    }

    first_response = post_generate(client, IMAGE_URL, request_body)
    assert first_response.status_code == 201, first_response.text
    assert _wait_for_asset_node(client, MATERIALIZED_ASSET_ID)["id"] == source_id

    second_response = post_generate(client, IMAGE_URL, request_body)
    assert second_response.status_code == 201, second_response.text
    assert second_response.json()["nodeId"] == source_id
    second_product = _wait_for_asset_node(client, f"{MATERIALIZED_ASSET_ID}-2")
    assert second_product["id"] == source_id
    assert "isEmpty" not in second_product
    assert second_product["assetId"] == f"{MATERIALIZED_ASSET_ID}-2"

    canvas = canvas_of(client)
    assert len(canvas["nodes"]) == 1
    assert node_of(client, source_id)["assetId"] == f"{MATERIALIZED_ASSET_ID}-2"
    assert canvas["edges"] == []

    # 旧资产行不删：两轮入册的两行都还在（画布只换了引用）
    vault = client.app.state.materializing_engine._vault
    assert [row["id"] for row in vault.records] == [
        MATERIALIZED_ASSET_ID,
        f"{MATERIALIZED_ASSET_ID}-2",
    ]


def test_已有媒体卡_第二轮不改旧卡比例(
    materializing_client: TestClient,
) -> None:
    """E96-Ⅴ-8 的 data 覆盖坑：复用非空卡时，**请求没给比例 ⇒ 旧卡比例保留不动**。

    现场：一张已经有资产、卡面比例 `16:9` 的生成卡再点生成。`/api/generate/image`
    的 DTO 没有 `aspectRatio` 这一格；而 `build_generation_task_node` 对图片会给
    新卡补默认 `1:1`。若复用分支把构造器的整份 `data` 当成本次输入（`patch`），
    这个**新卡默认值**就会覆盖旧卡的 `16:9` —— 用户点一次生成，卡面比例被改掉。

    判据：第二轮 201、`nodeId == source_id`（仍回原卡）、回填后
    `data.aspectRatio == "16:9"`。改坏了怎么红：patch 带上 `1:1` ⇒ 回填后读回
    `1:1`。空卡/新建卡的默认 `1:1` 由
    `tests/canvas/test_generation_task_card.py::test_图片卡的默认比例是_1_1` 保留。
    """
    client = materializing_client
    source_response = client.post(
        "/api/canvas/generation-task",
        json={"nodeType": "image", "modelId": "flux3_klein_t2i"},
    )
    source_id = source_response.json()["nodeId"]
    request_body = {
        **CLEAN_IMAGE_BODY,
        "source_node_id": source_id,
        "replace_node_id": source_id,
    }

    first_response = post_generate(client, IMAGE_URL, request_body)
    assert first_response.status_code == 201, first_response.text
    assert _wait_for_asset_node(client, MATERIALIZED_ASSET_ID)["id"] == source_id

    # 摆出现场：已有资产卡的比例是 16:9（走真路由整份保存，带版本凭证）。
    reading = client.get("/api/canvas")
    canvas = reading.json()
    for node in canvas["nodes"]:
        if node.get("id") == source_id:
            node["data"]["aspectRatio"] = "16:9"
    saved = client.post(
        "/api/canvas",
        json=canvas,
        headers={CANVAS_BASE_VERSION_HEADER: reading.headers[CANVAS_VERSION_HEADER]},
    )
    assert saved.status_code in (200, 201), saved.text
    assert node_of(client, source_id)["data"]["aspectRatio"] == "16:9"

    second_response = post_generate(client, IMAGE_URL, request_body)
    assert second_response.status_code == 201, second_response.text
    assert second_response.json()["nodeId"] == source_id
    second_product = _wait_for_asset_node(client, f"{MATERIALIZED_ASSET_ID}-2")
    assert second_product["id"] == source_id
    assert second_product["data"]["aspectRatio"] == "16:9"
    assert node_of(client, source_id)["data"]["aspectRatio"] == "16:9"


def test_已有媒体卡_生成失败_旧资产不动(
    materializing_client: TestClient,
) -> None:
    """E96-Ⅴ-8 失败安全：已有图片的卡再点生成，**引擎失败时旧图必须原地可见**。

    提交前不改卡上的资产引用（`assetId` / `data.path`）；失败面照常（执行终态
    `failed` ＋ 用户面错误句）。改坏了怎么红：把"清卡"挪到提交前 ⇒ 旧 `assetId`
    与 `data.path` 没了，旧图在画布上消失。
    """
    client = materializing_client
    source_response = client.post(
        "/api/canvas/generation-task",
        json={"nodeType": "image", "modelId": "flux3_klein_t2i"},
    )
    source_id = source_response.json()["nodeId"]
    request_body = {
        **CLEAN_IMAGE_BODY,
        "source_node_id": source_id,
        "replace_node_id": source_id,
    }

    first_response = post_generate(client, IMAGE_URL, request_body)
    assert first_response.status_code == 201, first_response.text
    first_product = _wait_for_asset_node(client, MATERIALIZED_ASSET_ID)
    assert first_product["id"] == source_id
    before = node_of(client, source_id)
    old_asset_id = before["assetId"]
    old_path = before["data"]["path"]
    canvas_before = canvas_of(client)

    client.app.state.materializing_engine.fail_next = True
    failed_response = post_generate(client, IMAGE_URL, request_body)
    assert failed_response.status_code == 201, failed_response.text
    status = _wait_for_execution_status(
        client, failed_response.json()["executionId"]
    )
    assert status["status"] == "failed"
    assert status["error_message"], status

    after = node_of(client, source_id)
    assert after["assetId"] == old_asset_id
    assert after["data"]["path"] == old_path
    canvas_after = canvas_of(client)
    assert len(canvas_after["nodes"]) == len(canvas_before["nodes"])
    assert canvas_after["edges"] == canvas_before["edges"]


def test_生成图片_新卡与来源卡矩形不相交(client: TestClient) -> None:
    """P-287：新任务卡与用户点的那张卡**不同坐标、矩形不相交**。

    判据用生产侧的 `placement.rects_overlap`（边贴边不算相交——与派生落位同一套
    判据），并断言左右至少留一个 `GENERATION_TASK_CARD_GAP_PX` 的缝：只判"不相交"
    会放过贴边那一格，而"贴边"在画布上仍是两张卡挤成一张的样子。
    """
    source_position = {"x": 2000, "y": 1500}
    source_response = client.post(
        "/api/canvas/generation-task",
        json={
            "nodeType": "image",
            "modelId": "flux3_klein_t2i",
            "position": source_position,
        },
    )
    assert source_response.status_code == 201, source_response.text
    source_id = source_response.json()["nodeId"]

    response = post_generate(
        client,
        IMAGE_URL,
        {**CLEAN_IMAGE_BODY, "source_node_id": source_id},
    )
    assert response.status_code == 201, response.text

    source_rect = _node_rect(node_of(client, source_id))
    new_card_rect = _node_rect(node_of(client, response.json()["nodeId"]))
    assert not rects_overlap(source_rect, new_card_rect), (
        f"新任务卡与来源卡重叠：source={source_rect} new={new_card_rect}"
    )
    horizontal_gap = new_card_rect["x"] - (source_rect["x"] + source_rect["width"])
    assert horizontal_gap >= GENERATION_TASK_CARD_GAP_PX, (
        f"新任务卡与来源卡只隔 {horizontal_gap}px"
        f"（至少 {GENERATION_TASK_CARD_GAP_PX}px）"
    )


def test_生成图片_来源卡不在画布上_新卡回缺省位(client: TestClient) -> None:
    """给了一个画布上没有的 id ⇒ 不抛、不瞎猜，回构造器缺省位 (100,100)。"""
    response = post_generate(
        client,
        IMAGE_URL,
        {**CLEAN_IMAGE_BODY, "source_node_id": "不存在的卡"},
    )
    assert response.status_code == 201, response.text
    node = node_of(client, response.json()["nodeId"])
    assert node["positions"]["workflow"] == {"x": 100, "y": 100}


# ── 二、未知字段闸（DTO 白名单）─────────────────────────────────────


def test_未知字段_回_400_whitelist原句(client: TestClient) -> None:
    response = post_generate(client, IMAGE_URL, {**CLEAN_IMAGE_BODY, "foo": 1})
    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "property foo should not exist",
    }


def test_图片口不收视频那两个数组(client: TestClient) -> None:
    """`GenerateImageDto` 没有 `video_paths` / `audio_paths`（白名单只 12 键）
    ——发过去就是未知字段 400（**不是**静默忽略）。"""
    for key in ("video_paths", "audio_paths"):
        response = post_generate(client, IMAGE_URL, {**CLEAN_IMAGE_BODY, key: []})
        assert response.status_code == 400, key
        assert response.json()["message"] == f"property {key} should not exist"


def test_视频口收_video_paths_不收_count_超域(client: TestClient) -> None:
    assert post_generate(client, VIDEO_URL, {**CLEAN_VIDEO_BODY, "video_paths": []}).status_code == 201


# ── 三、形状闸（DTO 的约束）──────────────────────────────────────


@pytest.mark.parametrize(
    "patch,message",
    [
        ({"backend": None}, "backend should not be empty"),
        ({"backend": ""}, "backend should not be empty"),
        ({"backend": 5}, "backend must be a string"),
    ],
    ids=["缺键", "空串", "非字符串"],
)
def test_backend_三种不合(client: TestClient, patch: dict, message: str) -> None:
    body = {**CLEAN_IMAGE_BODY, **patch}
    if body.get("backend", "x") is None:
        body.pop("backend")
    response = post_generate(client, IMAGE_URL, body)
    assert response.status_code == 400
    assert response.json()["message"] == message


def test_model_id_我方必填(client: TestClient) -> None:
    """★ `model_id` 是工作流 id ⇒ 必填（缺键/空串回 400 `must be a non-empty string`）。"""
    body = dict(CLEAN_IMAGE_BODY)
    body.pop("model_id")
    response = post_generate(client, IMAGE_URL, body)
    assert response.status_code == 400
    assert response.json()["message"] == "model_id must be a non-empty string"


def test_model_id_非串回_must_be_a_string(client: TestClient) -> None:
    response = post_generate(client, IMAGE_URL, {**CLEAN_IMAGE_BODY, "model_id": 5})
    assert response.status_code == 400
    assert response.json()["message"] == "model_id must be a string"


@pytest.mark.parametrize(
    "patch,message",
    [
        ({"prompt": None}, "prompt should not be empty"),
        ({"prompt": ""}, "prompt should not be empty"),
        ({"prompt": 5}, "prompt must be a string"),
    ],
    ids=["缺键", "空串", "非字符串"],
)
def test_图片_prompt_三种不合(client: TestClient, patch: dict, message: str) -> None:
    body = {**CLEAN_IMAGE_BODY, **patch}
    if body.get("prompt", "x") is None:
        body.pop("prompt")
    response = post_generate(client, IMAGE_URL, body)
    assert response.status_code == 400
    assert response.json()["message"] == message


def test_图片_prompt_空格串放行(client: TestClient) -> None:
    """`isNotEmpty` 判的是 `value !== ""`——只挡空串，空格串**放行**。"""
    assert post_generate(client, IMAGE_URL, {**CLEAN_IMAGE_BODY, "prompt": "   "}).status_code == 201


@pytest.mark.parametrize(
    "patch,message",
    [
        ({"params": 5}, "params must be an object"),
        ({"params": []}, "params must be an object"),
        ({"image_paths": 5}, "image_paths must be an array"),
        ({"image_paths": [1]}, "each value in image_paths must be a string"),
        ({"count": "x"}, "count must not be greater than 9"),
        ({"count": 0}, "count must not be less than 1"),
        ({"count": 10}, "count must not be greater than 9"),
        # `IsInt` 排在 `Min` **之后**（注册序 Max → Min → IsInt）——
        # 小数按**值**分两路：`1.5` 落到 `IsInt`，`0.5` 先落 `Min`。
        ({"count": 1.5}, "count must be an integer number"),
        ({"count": 0.5}, "count must not be less than 1"),
    ],
    ids=[
        "params数字",
        "params数组",
        "paths标量",
        "paths元素非串",
        "count非数",
        "count零",
        "count超域",
        "count小数",
        "count零点五",
    ],
)
def test_图片_各字段约束(client: TestClient, patch: dict, message: str) -> None:
    response = post_generate(client, IMAGE_URL, {**CLEAN_IMAGE_BODY, **patch})
    assert response.status_code == 400
    assert response.json()["message"] == message


def test_视频_count_域是_1_到_4(client: TestClient) -> None:
    """两条的 `@Max` 不同：图片 9、视频 4。"""
    response = post_generate(client, VIDEO_URL, {**CLEAN_VIDEO_BODY, "count": 5})
    assert response.status_code == 400
    assert response.json()["message"] == "count must not be greater than 4"


def test_count_大于一_显式_400_不静默降级(client: TestClient) -> None:
    """没有批次面——`count: 2` 回 400 `COUNT_UNSUPPORTED`，不静默降级。"""
    response = post_generate(client, IMAGE_URL, {**CLEAN_IMAGE_BODY, "count": 2})
    assert response.status_code == 400
    assert response.json()["code"] == "COUNT_UNSUPPORTED"


def test_count_等于一_与不传等价(client: TestClient) -> None:
    assert post_generate(client, IMAGE_URL, {**CLEAN_IMAGE_BODY, "count": 1}).status_code == 201


def test_count_整数值的浮点_照_JS_是整数(client: TestClient) -> None:
    """`1.0` 在 JS 里**就是整数**（JSON 只有一个 number 型）⇒ `Number.isInteger(1.0)`
    为真、`> 1` 为假 ⇒ 201。别按 Python 的 `isinstance(1.0, int)` 把它当"非整数"
    回 400。"""
    assert (
        post_generate(client, IMAGE_URL, {**CLEAN_IMAGE_BODY, "count": 1.0}).status_code
        == 201
    )


def test_视频_new_round_非布尔(client: TestClient) -> None:
    response = post_generate(client, VIDEO_URL, {**CLEAN_VIDEO_BODY, "new_round": "yes"})
    assert response.status_code == 400
    assert response.json()["message"] == "new_round must be a boolean value"


def test_filename_缺键回_should_not_be_empty(client: TestClient) -> None:
    body = dict(CLEAN_IMAGE_BODY)
    body.pop("filename")
    response = post_generate(client, IMAGE_URL, body)
    assert response.status_code == 400
    assert response.json()["message"] == "filename should not be empty"


def test_多错时先报谁_按_DTO_元数据次序(client: TestClient) -> None:
    """次序是语义（多错时先报谁）：基类的先、子类的后。

    - 图片那条**继承** `GenerateBaseDto` ⇒ `backend`（基类）先于 `prompt`（同基类，
      但排在其后）；`filename`（基类）先于 `count`（子类）；
    - 视频那条**不继承**、按类体次序：`new_round` 排在 `filename` **之前**
      ——两条的次序在这里故意不同，所以这一格能证明实现
      **没有**用一份通用次序糊住两条。
    """
    image_body = {k: v for k, v in CLEAN_IMAGE_BODY.items() if k == "prompt"}
    assert post_generate(client, IMAGE_URL, image_body).json()["message"] == (
        "backend should not be empty"  # backend 是第一个必填
    )
    image_body = {**CLEAN_IMAGE_BODY, "prompt": "", "count": 10}
    assert post_generate(client, IMAGE_URL, image_body).json()["message"] == (
        "prompt should not be empty"
    )
    video_body = {**CLEAN_VIDEO_BODY, "new_round": "x", "filename": ""}
    assert post_generate(client, VIDEO_URL, video_body).json()["message"] == (
        "new_round must be a boolean value"
    )


def test_body_不是对象(client: TestClient) -> None:
    """`[]` / `"x"` 这类体：约束全落空 ⇒ 报第一个必填字段（与兄弟路由同一处置）。"""
    response = client.post(IMAGE_URL, json=[])
    assert response.status_code == 400
    assert response.json()["message"] == "backend should not be empty"


# ── 四、参考图那一跳（路径 → 资产 id）───────────────────────────────


def test_参考图_工作区文件入册成资产_id(
    client: TestClient, tmp_path: Path
) -> None:
    """`image_paths` 那一跳：DTO 的路径 → 卡上的 `referenceImageIds`
    （**资产 id**，执行器读的就是它）。"""
    (tmp_path / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\n fake")
    response = post_generate(
        client, IMAGE_URL, {**CLEAN_IMAGE_BODY, "image_paths": ["pic.png"]}
    )
    assert response.status_code == 201, response.text
    ids = node_of(client, response.json()["nodeId"])["data"]["referenceImageIds"]
    assert isinstance(ids, list) and len(ids) == 1


def test_参考图_第二条请求复用同一行不入第二遍册(
    client: TestClient, tmp_path: Path
) -> None:
    """入册顺序是**先查库、后入册**——同一张图两次请求
    必须拿到**同一个 id**（反过来的后果是每次生成给同一张图再插一行）。"""
    (tmp_path / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\n fake")
    first = post_generate(client, IMAGE_URL, {**CLEAN_IMAGE_BODY, "image_paths": ["pic.png"]})
    second = post_generate(client, IMAGE_URL, {**CLEAN_IMAGE_BODY, "image_paths": ["pic.png"]})
    ids = [
        node_of(client, response.json()["nodeId"])["data"]["referenceImageIds"][0]
        for response in (first, second)
    ]
    assert ids[0] == ids[1]


def test_参考图_http_与画布引用_被跳(client: TestClient) -> None:
    """`isHttpUrl` ⇒ 跳（CDN 引用走 params）；
    画布引用 URI（前缀 `stardust-ref:`）也跳。两条都**不落卡**。"""
    response = post_generate(
        client,
        IMAGE_URL,
        {
            **CLEAN_IMAGE_BODY,
            "image_paths": [
                "https://cdn.example.com/a.png",
                "stardust-ref:%7B%22kind%22%3A%22image%22%7D",
            ],
        },
    )
    assert response.status_code == 201, response.text
    assert "referenceImageIds" not in node_of(client, response.json()["nodeId"])["data"]


def test_参考图_工作区外的路径被跳(client: TestClient) -> None:
    """越界（`safe_resolve` 的 `Path traversal detected`）⇒ 这一条丢掉、请求照走。"""
    response = post_generate(
        client, IMAGE_URL, {**CLEAN_IMAGE_BODY, "image_paths": ["../../etc/passwd"]}
    )
    assert response.status_code == 201, response.text
    assert "referenceImageIds" not in node_of(client, response.json()["nodeId"])["data"]


def test_参考图_文本桶走_text_ids(client: TestClient, tmp_path: Path) -> None:
    """四个桶一一对应：`text_paths` → `referenceTextIds`（执行器拿它拼提示词）。"""
    (tmp_path / "notes.txt").write_text("hello", encoding="utf-8")
    response = post_generate(
        client, IMAGE_URL, {**CLEAN_IMAGE_BODY, "text_paths": ["notes.txt"]}
    )
    assert response.status_code == 201, response.text
    data = node_of(client, response.json()["nodeId"])["data"]
    assert len(data["referenceTextIds"]) == 1
    assert "referenceImageIds" not in data


def test_params_落卡(client: TestClient) -> None:
    response = post_generate(
        client, IMAGE_URL, {**CLEAN_IMAGE_BODY, "params": {"order": "1"}}
    )
    assert response.status_code == 201, response.text
    assert node_of(client, response.json()["nodeId"])["data"]["params"] == {"order": "1"}


# ── 五、起跑那一跳（执行器的新入口）─────────────────────────────────


def test_起跑_卡能被执行器拾起来(
    client: TestClient, engine: RecordingEngine, caplog: pytest.LogCaptureFixture
) -> None:
    """`execute_node` 收的是"画布上找得到、且可重跑"的生成节点——这张新卡两个条件
    都满足（否则回 400）。背景那一段会走到替身引擎（**不连网**）。

    ⚠️ 背景任务与请求不同步：这里断言的是**请求那一刻**的响应（201 ＋ 计划四格），
    引擎调用由 `tests/canvas/test_group_executor.py::test_execute_node_*` 钉。
    """
    with caplog.at_level(logging.INFO, logger="CanvasGroupExecutorService"):
        response = post_generate(client, IMAGE_URL, CLEAN_IMAGE_BODY)
    assert response.status_code == 201, response.text
    assert response.json()["plan"]["message"].startswith("生成已经启动")


# ── 六、参考视频那一跳（HTTP 入口 → 引擎载荷）───────────────────────
#
# 兄弟键 `image_paths` 的用例覆盖到卡那一跳；`video_paths` 只有空表 201 一条，
# 而空表在 `_extract_generate_request` 里已被挡在转换之前
# （`src/server/routers/generation.py` 的 `_extract_generate_request` 的 `if value:`）⇒
# 非空表那一跳需要单独收口：路径 → 卡的 `referenceVideoIds` → 引擎载荷的 `video_paths`。


def _wait_for_engine_call(
    engine: RecordingEngine, after: int, method: str
) -> dict[str, Any]:
    """等后台那一跳（`execute_node` 走 `asyncio.ensure_future`，与请求不同步）。

    有界等待：超时**当场红**（"没跑到"与"跑错了"两种红分开报）。
    """
    import time

    deadline = time.monotonic() + 5.0
    while len(engine.calls) <= after and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(engine.calls) > after, "后台那一跳没在 5 秒内走到引擎"
    found_method, payload = engine.calls[after]
    assert found_method == method, f"引擎收到的是 {found_method!r}，期望 {method!r}"
    return payload


def _wait_for_generate_video_call(engine: RecordingEngine, after: int) -> dict[str, Any]:
    return _wait_for_engine_call(engine, after, "generate_video")


def test_参考视频_非空_从HTTP入口走到引擎载荷(
    client: TestClient, engine: RecordingEngine, tmp_path: Path
) -> None:
    """非空 `video_paths` 那一跳：HTTP 的路径 → 卡的 `referenceVideoIds`
    → 执行器转成工作区相对路径装进载荷 `video_paths`（`src/canvas/group_execution.py` 的 `CanvasGroupExecutor._reference_paths`）。

    ★ 这一条把整条路走通：引擎半边（它真会被传远端）
    由 `tests/engines/test_comfyui_engine.py` 验；本文件验**HTTP 这一头真的把键
    送出去了**——替身引擎不跑引擎闸，所以判的是**载荷形状**（键在、值对得上）。
    """
    (tmp_path / "clip.mp4").write_bytes(b"fake-mp4-bytes")
    response = post_generate(
        client, VIDEO_URL, {**CLEAN_VIDEO_BODY, "video_paths": ["clip.mp4"]}
    )
    assert response.status_code == 201, response.text
    data = node_of(client, response.json()["nodeId"])["data"]
    ids = data["referenceVideoIds"]
    assert isinstance(ids, list) and len(ids) == 1
    payload = _wait_for_generate_video_call(engine, 0)
    assert payload["video_paths"] == ["clip.mp4"]


def test_参考视频_媒体子目录路径_卡上资产id与引擎载荷都对(
    client: TestClient, engine: RecordingEngine, tmp_path: Path
) -> None:
    """判据（跨类型传参第二刀 · 后端那一段）：`media/up.mp4` ⇒ 201；
    回读画布，新卡 `data.referenceVideoIds` **含该文件入册后的资产 id**；
    替身引擎载荷 `video_paths` 同值。

    与上一条的区别：这里不只看"有一个 id"，而是把**资产行**取回来对账
    （路径 → 入册 → id 三格同源）；路径也刻意走子目录（`media/`），
    证明 `posixpath.normpath` 之后仍按工作区相对路径入册。
    """
    media_dir = tmp_path / "media"
    media_dir.mkdir()
    (media_dir / "up.mp4").write_bytes(b"fake-mp4-bytes")
    before = len(engine.calls)
    response = post_generate(
        client, VIDEO_URL, {**CLEAN_VIDEO_BODY, "video_paths": ["media/up.mp4"]}
    )
    assert response.status_code == 201, response.text
    data = node_of(client, response.json()["nodeId"])["data"]
    assets = client.get("/api/assets", params={"path": "media/up.mp4"}).json()["assets"]
    assert len(assets) == 1
    assert assets[0]["id"] in data["referenceVideoIds"]
    payload = _wait_for_generate_video_call(engine, before)
    assert payload["video_paths"] == ["media/up.mp4"]


def test_参考音频_与参考视频同时接_h3_lipsync_两桶两键与两个落点都到位(
    client: TestClient, engine: RecordingEngine, tmp_path: Path
) -> None:
    """跨类型传参：`h3_lipsync` 卡同时带上游视频＋音频。

    判据三段（一条用例收口）：
    1. **HTTP**：同步口回 201。★ 音频**只能走同步口**——异步
       `POST /api/generate/video/submit` 对任何 `audio_paths` 一律 400
       `INVALID_AUDIO_PATH`（`generation.py` 的 `_video_submit_refusal`，既有行为）；
    2. **卡**：`data.referenceVideoIds` 与 `data.referenceAudioIds` 两桶 id 都在
       （路径 → 入册 → id，各回资产行核对）；
    3. **引擎载荷 ＋ 落点**：替身引擎载荷两键都在；再用真 `WorkflowLibrary`
       把这两个键注入真 `h3_lipsync` 货单声明的两个落点
       （`params.video_paths → load_video.file`、`params.audio_paths → load_audio.audio`）。
    """
    media_dir = tmp_path / "media"
    media_dir.mkdir()
    (media_dir / "up.mp4").write_bytes(b"fake-mp4-bytes")
    (media_dir / "up.mp3").write_bytes(b"fake-mp3-bytes")
    before = len(engine.calls)
    response = post_generate(
        client,
        VIDEO_URL,
        {
            **CLEAN_VIDEO_BODY,
            "model_id": "h3_lipsync",
            "video_paths": ["media/up.mp4"],
            "audio_paths": ["media/up.mp3"],
        },
    )
    assert response.status_code == 201, response.text
    data = node_of(client, response.json()["nodeId"])["data"]
    video_assets = client.get("/api/assets", params={"path": "media/up.mp4"}).json()["assets"]
    audio_assets = client.get("/api/assets", params={"path": "media/up.mp3"}).json()["assets"]
    assert len(video_assets) == 1
    assert len(audio_assets) == 1
    assert video_assets[0]["id"] in data["referenceVideoIds"]
    assert audio_assets[0]["id"] in data["referenceAudioIds"]

    payload = _wait_for_generate_video_call(engine, before)
    assert payload["video_paths"] == ["media/up.mp4"]
    assert payload["audio_paths"] == ["media/up.mp3"]

    library = WorkflowLibrary(Path(__file__).resolve().parents[2] / "comfyui-workflows")
    injected = library.inject(
        library.load("h3_lipsync"),
        {
            "video_paths": payload["video_paths"][0],
            "audio_paths": payload["audio_paths"][0],
        },
    )
    assert injected["load_video"]["inputs"]["file"] == "media/up.mp4"
    assert injected["load_audio"]["inputs"]["audio"] == "media/up.mp3"


def test_参考图_非空_从HTTP入口走到引擎载荷(
    client: TestClient, engine: RecordingEngine, tmp_path: Path
) -> None:
    """非空 `image_paths` 那一跳：HTTP 的路径 → 卡的 `referenceImageIds`
    → 执行器转成工作区相对路径装进载荷 `image_paths`
    （`group_execution.py` 的 `_dispatch_node`：图片/视频两支都带这个键）。

    ★ 这是"图真到了引擎"的判据：本文件上面那两条 `image_paths` 用例只覆盖到卡
    （`referenceImageIds`）——执行器若不把那个桶转进载荷，
    它们仍然会绿。跨类型传参（上游图片卡的 `data.path` → 提交体）因此必须在此收口。
    """
    (tmp_path / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\n fake")
    before = len(engine.calls)
    response = post_generate(
        client, IMAGE_URL, {**CLEAN_IMAGE_BODY, "image_paths": ["pic.png"]}
    )
    assert response.status_code == 201, response.text
    data = node_of(client, response.json()["nodeId"])["data"]
    ids = data["referenceImageIds"]
    assert isinstance(ids, list) and len(ids) == 1
    payload = _wait_for_engine_call(engine, before, "generate_image")
    assert payload["image_paths"] == ["pic.png"]


def test_全能参考_三张上游图进入视频载荷与ref_image槽(
    client: TestClient, engine: RecordingEngine, tmp_path: Path
) -> None:
    """h3_r2v 的 HTTP 全链：三张图 → 卡上 id → 引擎 image_paths → 三个参考槽。"""
    for name in ("ref1.png", "ref2.png", "ref3.png"):
        (tmp_path / name).write_bytes(b"\x89PNG\r\n\x1a\n fake")
    before = len(engine.calls)
    response = post_generate(
        client,
        VIDEO_URL,
        {
            **CLEAN_VIDEO_BODY,
            "model_id": "h3_r2v",
            "image_paths": ["ref1.png", "ref2.png", "ref3.png"],
        },
    )
    assert response.status_code == 201, response.text
    data = node_of(client, response.json()["nodeId"])["data"]
    assert len(data["referenceImageIds"]) == 3

    payload = _wait_for_generate_video_call(engine, before)
    assert payload["image_paths"] == ["ref1.png", "ref2.png", "ref3.png"]
    library = WorkflowLibrary(Path(__file__).resolve().parents[2] / "comfyui-workflows")
    injected = library.inject(library.load("h3_r2v"), {"image_paths": payload["image_paths"]})
    assert injected["load_ref_1"]["inputs"]["image"] == "ref1.png"
    assert injected["load_ref_2"]["inputs"]["image"] == "ref2.png"
    assert injected["load_ref_3"]["inputs"]["image"] == "ref3.png"
    # P-399：Autogrow 槽在提交格式里带父输入 id（`ref_images.` 前缀），
    # 顶层 `ref_image_0` 会被服务端当成 execute 的未知关键字参数。
    assert injected["140:131"]["inputs"]["ref_images.ref_image_0"] == ["load_ref_1", 0]
    assert injected["140:131"]["inputs"]["ref_images.ref_image_1"] == ["load_ref_2", 0]
    assert injected["140:131"]["inputs"]["ref_images.ref_image_2"] == ["load_ref_3", 0]


def test_参考视频_空数组或缺键_卡上与载荷都不带(
    client: TestClient, engine: RecordingEngine
) -> None:
    """边界：空表在 `_extract_generate_request` 就被挡在转换之前
    （`src/server/routers/generation.py` 的 `_extract_generate_request` 的 `if value:`），缺键更早 ⇒ 卡上不该有
    `referenceVideoIds`、载荷里也不该有 `video_paths` 键（是"不带"，不是"带空表"）。"""
    for patch in ({}, {"video_paths": []}):
        before = len(engine.calls)
        response = post_generate(client, VIDEO_URL, {**CLEAN_VIDEO_BODY, **patch})
        assert response.status_code == 201, response.text
        data = node_of(client, response.json()["nodeId"])["data"]
        assert "referenceVideoIds" not in data
        payload = _wait_for_generate_video_call(engine, before)
        assert "video_paths" not in payload


@pytest.mark.parametrize(
    "patch,message",
    [
        ({"video_paths": 5}, "video_paths must be an array"),
        ({"video_paths": [1]}, "each value in video_paths must be a string"),
    ],
    ids=["标量", "元素非串"],
)
def test_视频_video_paths_非数组_闸的回话(
    client: TestClient, patch: dict, message: str
) -> None:
    """异常：注册序 `IsOptional` → `IsString({each})` → `IsArray`
    （`src/server/routers/generation.py` 的 `VIDEO_FIELD_CHECKS`）⇒ 标量报 `must be an array`、元素非串报
    `each value in …`——与图片那条的 `image_paths` 报同一对句式。"""
    response = post_generate(client, VIDEO_URL, {**CLEAN_VIDEO_BODY, **patch})
    assert response.status_code == 400
    assert response.json()["message"] == message
