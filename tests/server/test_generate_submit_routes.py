r"""E 提交口 ×2：`POST /api/generate/image/submit` / `POST /api/generate/video/submit`。

## 可观察契约

- 路径：`POST /api/generate/image/submit` / `POST /api/generate/video/submit`；
- 成功一律 **201**，回体四键 `{ok, task_id, status:"processing", media_type}`（键序同此）；
- `count>1` ⇒ **409**，错误码 `BATCH_NOT_SUPPORTED_USE_SYNC`；
- 视频 `new_round` ⇒ **409**，错误码 `VIDEO_NEW_ROUND_NOT_SUPPORTED_USE_SYNC`；
- 视频带参考音频 ⇒ **400**，错误码 `INVALID_AUDIO_PATH`（文案带第一条不可用路径）。

本口是薄路由：直调引擎 `submit_workflow`（A3 直跑口同一形态）；`task_id` 就是账本 `taskId`，
立刻可喂 A4 查询口；不建画布占位卡、无轮询两键、`backend` 归一 `ENGINE_BACKEND`。

## 夹具：裸 `FastAPI()` ＋ 被测 router（接线由集成测试覆盖）

引擎是**替身**（`submit_workflow` 真写账本那一半照引擎的合同走，不连网）；账本是**真件**
（`GenerationLedger` 写 tmp）。查询口那一族用**真 router**，为的是验"submit 写下的
`task_id` 就是 query 认的那一个"。
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from canvas.asset_center.paths import STARDUST_DATA_DIR_ENV
from canvas.generation_sweep import ACTIVE_GENERATIONS_FILE
from engines.comfyui_engine import (
    ENGINE_BACKEND,
    OUTPUT_TEMPLATE_DIR,
    OUTPUT_TEMPLATE_SOURCE,
    WorkflowSubmission,
)
from engines.generation_ledger import SCHEMA_VERSION_ACTIVE, GenerationLedger
from server.routers import submit_idempotency
from server.routers.generation import router as generation_router
from server.routers.generation_task_query import router as generation_task_query_router

IMAGE_SUBMIT_URL = "/api/generate/image/submit"
VIDEO_SUBMIT_URL = "/api/generate/video/submit"
TASK_QUERY_URL = "/api/generate/tasks/{task_id}/query"

# 一条**合法**的图片请求体（全部字段都在白名单内）——各用例在它上面改一格。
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

_TASK_ID = "p-submit-1"

# ── 三条拒绝句（响应体 `error` 的固定文案）────────────────────────────

BATCH_COUNT_ERROR_LITERAL = "batch (count>1) is not supported by async endpoint"
NEW_ROUND_ERROR_LITERAL = "video new_round path is not supported by async endpoint"
INVALID_AUDIO_PATH_ERROR_LITERAL = "音频路径无效：missing.wav"


class _FakeEngine:
    """替身引擎：`submit_workflow` **真写账本**（那是引擎那一侧的合同），不连网。

    ⚠️ 账本那一步不是"夹具替被测撑腰"：本文件要验的正是"提交口把 `task_id` 交出去、
    且那个 id 与查询口认的是同一个"——写账本这一跳在真引擎里也是 `submit_workflow`
    自己做的（`src/engines/comfyui_engine.py` 的 `WorkflowSubmission`）。
    """

    def __init__(
        self,
        ledger: GenerationLedger,
        *,
        submit_failure: dict[str, Any] | None = None,
        task_id: str = _TASK_ID,
        submit_gate: threading.Event | None = None,
        finish_gate: threading.Event | None = None,
    ) -> None:
        self.ledger = ledger
        # 查询口（A4）那条要走"产物落点"那一支（没有记录时扫盘、有记录时不扫），
        # 所以它也要引擎的落点根——真引擎上这是工作区根（`app.py` 建引擎时给的）。
        self.output_root = ledger.workspace_dir
        self.volatile_task_ids: set[str] = set()
        self.submit_failure = submit_failure
        self.task_id = task_id
        self.submit_gate = submit_gate
        self.finish_gate = finish_gate
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.finished: list[str] = []
        self.tail_done = threading.Event()

    async def submit_workflow(
        self, payload: dict[str, Any], *, media_type: str
    ) -> tuple[WorkflowSubmission | None, dict[str, Any] | None]:
        self.calls.append((media_type, dict(payload)))
        if self.submit_gate is not None:
            import asyncio

            await asyncio.to_thread(self.submit_gate.wait)
        if self.submit_failure is not None:
            return None, dict(self.submit_failure)
        handle = await self.ledger.begin(
            media_type=media_type,
            backend=payload["backend"],
            model_id=payload["model_id"],
            task_id=self.task_id,
            request=payload,
        )
        return WorkflowSubmission(task_id=self.task_id, handle=handle), None

    async def finish_workflow(
        self, *, payload: dict[str, Any], submission: WorkflowSubmission
    ) -> dict[str, Any]:
        if self.finish_gate is not None:
            import asyncio

            await asyncio.to_thread(self.finish_gate.wait)
        self.finished.append(submission.task_id)
        self.tail_done.set()
        return {"ok": True}


def _build_client(
    tmp_path: Path,
    *,
    submit_failure: dict[str, Any] | None = None,
    wired: bool = True,
    with_query: bool = False,
) -> tuple[TestClient, _FakeEngine]:
    ledger = GenerationLedger(workspace_dir=tmp_path)
    engine = _FakeEngine(ledger, submit_failure=submit_failure)
    app = FastAPI()
    app.include_router(generation_router)
    if with_query:
        app.include_router(generation_task_query_router)
    if wired:
        app.state.canvas_group_executor = SimpleNamespace(
            generate_engine=engine, running={}
        )
    return TestClient(app), engine


@pytest.fixture(autouse=True)
def _isolate_queue_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """队列根隔离到 tmp：本文件建账本（`_build_client`）不传 `queue_root_dir`，
    不隔离就会把在途记录写进真机 `~/StardustCanvas/.stardust/generation-queue.json`
    （IT-5 红1 根因——真实运行中那条文件会持续累积在途记录）。
    env 在建账本之前落好，构造点不用逐个改。"""
    monkeypatch.setenv(STARDUST_DATA_DIR_ENV, str(tmp_path / "hub"))


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    test_client, _ = _build_client(tmp_path)
    with test_client:
        yield test_client


# ── 一、201 ＋ 回体四键 ＋ 与查询口咬合 ────────────────────────────────


@pytest.mark.parametrize(
    ("url", "body", "media_type"),
    [
        (IMAGE_SUBMIT_URL, CLEAN_IMAGE_BODY, "image"),
        (VIDEO_SUBMIT_URL, CLEAN_VIDEO_BODY, "video"),
    ],
)
def test_两条submit_201_回体四键(
    client: TestClient, url: str, body: dict[str, Any], media_type: str
) -> None:
    """回体四键（`ok` / `task_id` / `status` / `media_type`）＋ **201**。

    键序即响应体的书写序；轮询两键**不出现**——本口没有那一路的对端。
    """
    response = client.post(url, json=body)
    assert response.status_code == 201, response.text
    payload = response.json()
    assert list(payload) == ["ok", "task_id", "status", "media_type"], payload
    assert payload == {
        "ok": True,
        "task_id": _TASK_ID,
        "status": "processing",
        "media_type": media_type,
    }


def test_提交口写下的task_id就是查询口认的那一个(tmp_path: Path) -> None:
    """提交口与查询口的**咬合**：submit 回的 id 拿去 query，回 `processing`。

    两边共用**同一份账本**（真 `GenerationLedger`）：submit 那一跳由引擎写下记录
    （`src/engines/comfyui_engine.py` 的 `WorkflowSubmission`），query 只按 `record["taskId"]` 全等找
    （`src/server/routers/generation_task_query.py` 的 `find_active_record`）。这一条红了 = 两个口认的不是同一个 id。
    """
    test_client, _ = _build_client(tmp_path, with_query=True)
    with test_client:
        submitted = test_client.post(IMAGE_SUBMIT_URL, json=CLEAN_IMAGE_BODY)
        assert submitted.status_code == 201, submitted.text
        task_id = submitted.json()["task_id"]
        queried = test_client.get(f"/api/generate/tasks/{task_id}/query")
    assert queried.status_code == 200, queried.text
    assert queried.json() == {"ok": True, "task_id": task_id, "status": "processing"}


# ── 二、载荷拼装（送进引擎的那一份）──────────────────────────────────


def test_载荷拼装_四个参考桶原样带走_backend归一(
    client: TestClient, tmp_path: Path
) -> None:
    """载荷是画布执行链的接口（形状同 `src/canvas/group_execution.py` 的 `_run_generator_inner`）。

    - `backend` **归一为 `ENGINE_BACKEND`**（E-16）——客户端送的是既有取值
      （`nano_banana`），提交口只有一个执行者；
    - `model_id` 就是画布侧的工作流 id；`params` 只在非空时带；四个 path 桶**整份**带走
      （引擎那一层才判它认哪个键——不许在这一层悄悄丢掉）。
    """
    response = client.post(
        IMAGE_SUBMIT_URL,
        json={
            **CLEAN_IMAGE_BODY,
            "params": {"steps": 20},
            "image_paths": ["refs/cat.png"],
            "text_paths": ["refs/note.txt"],
        },
    )
    assert response.status_code == 201, response.text
    _, payload = client.app.state.canvas_group_executor.generate_engine.calls[0]
    assert payload == {
        "backend": ENGINE_BACKEND,
        "model_id": "h3_t2v",
        "prompt": "一只猫",
        "params": {"steps": 20},
        "image_paths": ["refs/cat.png"],
        "text_paths": ["refs/note.txt"],
    }


def test_载荷拼装_视频空prompt省略_图片原样(
    tmp_path: Path,
) -> None:
    """空 prompt 按节点类型分三样处置（`src/canvas/group_execution.py` 的
    `_run_generator_inner`）：视频空串**省略**，图片与音频保留该键。

    图片那条请求体本身要求非空（空串过不了形状闸），所以只钉视频这一格。
    """
    test_client, engine = _build_client(tmp_path)
    with test_client:
        response = test_client.post(VIDEO_SUBMIT_URL, json={**CLEAN_VIDEO_BODY, "prompt": ""})
    assert response.status_code == 201, response.text
    _, payload = engine.calls[0]
    assert "prompt" not in payload, payload


def test_不消费的字段不进载荷_但记warning(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """`display_prompt` / `filename` 那一族是画布执行链不消费的字段（E-16）。

    收下、**不生效**、**记 warning**——不静默丢，也不塞进载荷装成会生效。
    """
    import logging

    with caplog.at_level(logging.WARNING):
        response = client.post(
            IMAGE_SUBMIT_URL, json={**CLEAN_IMAGE_BODY, "display_prompt": "展示用"}
        )
    assert response.status_code == 201, response.text
    _, payload = client.app.state.canvas_group_executor.generate_engine.calls[0]
    assert "display_prompt" not in payload
    assert "filename" not in payload
    assert any("display_prompt" in record.getMessage() for record in caplog.records)


def test_replace_node_id_进载荷_作为任务回执落点(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """G-02 4-A：提交口的 `replace_node_id` **被消费**——它是任务回执的落点。

    提交口不建占位卡 ⇒ 请求里给的那个节点 id 就是唯一落点，
    引擎拿它往画布在途节点写 `generationTaskReceipt`。
    """
    import logging

    with caplog.at_level(logging.WARNING):
        response = client.post(
            IMAGE_SUBMIT_URL, json={**CLEAN_IMAGE_BODY, "replace_node_id": "node-1"}
        )

    assert response.status_code == 201, response.text
    _, payload = client.app.state.canvas_group_executor.generate_engine.calls[0]
    assert payload["replace_node_id"] == "node-1"
    # 不再按"收下不生效"报（那一族只留真正没消费的字段）
    assert not any(
        "replace_node_id" in record.getMessage() for record in caplog.records
    )


def test_replace_node_id_空串不进载荷(client: TestClient) -> None:
    """形状闸放空串过（字符串类型校验只判类型）；空串＝没有落点，别把它塞进载荷。"""
    with client:
        response = client.post(
            IMAGE_SUBMIT_URL, json={**CLEAN_IMAGE_BODY, "replace_node_id": ""}
        )

    assert response.status_code == 201, response.text
    _, payload = client.app.state.canvas_group_executor.generate_engine.calls[0]
    assert "replace_node_id" not in payload


# ── 三、三条拒绝闸（批量 / new_round / 音频）──────────────────────────


@pytest.mark.parametrize(("url", "body"), [
    (IMAGE_SUBMIT_URL, CLEAN_IMAGE_BODY),
    (VIDEO_SUBMIT_URL, CLEAN_VIDEO_BODY),
])
def test_count大于1_409_消息逐字固定(
    client: TestClient, url: str, body: dict[str, Any]
) -> None:
    """★ **拔牙发一**：`count>1` → 409 同码同句。

    与同步口的 `count>1 ⇒ 400 COUNT_UNSUPPORTED`（`src/server/routers/generation.py`
    那条）**不是**同一条契约——提交口这一格是 **409**。域仍是请求体校验的域
    （图片 1..9、视频 1..4）：`count=2` 过域、落这一格；`count=99` 先落形状闸的 400（见下一条）。
    """
    response = client.post(url, json={**body, "count": 2})
    assert response.status_code == 409, response.text
    assert response.json() == {
        "ok": False,
        "error": BATCH_COUNT_ERROR_LITERAL,
        "error_code": "BATCH_NOT_SUPPORTED_USE_SYNC",
    }


@pytest.mark.parametrize(("url", "body", "maximum"), [
    (IMAGE_SUBMIT_URL, CLEAN_IMAGE_BODY, 9),
    (VIDEO_SUBMIT_URL, CLEAN_VIDEO_BODY, 4),
])
def test_count域外仍是形状闸的400(
    client: TestClient, url: str, body: dict[str, Any], maximum: int
) -> None:
    """域判据在**校验层**（`count` 上限：图片 9、视频 4），先于路由函数。"""
    response = client.post(url, json={**body, "count": maximum + 1})
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": f"count must not be greater than {maximum}",
    }


def test_视频new_round_409_消息逐字固定(client: TestClient) -> None:
    """★ **拔牙发二**：`new_round: true` → 409 同码同句。`new_round: false` 照跑。"""
    refusal = client.post(VIDEO_SUBMIT_URL, json={**CLEAN_VIDEO_BODY, "new_round": True})
    assert refusal.status_code == 409, refusal.text
    assert refusal.json() == {
        "ok": False,
        "error": NEW_ROUND_ERROR_LITERAL,
        "error_code": "VIDEO_NEW_ROUND_NOT_SUPPORTED_USE_SYNC",
    }
    passed = client.post(VIDEO_SUBMIT_URL, json={**CLEAN_VIDEO_BODY, "new_round": False})
    assert passed.status_code == 201, passed.text


def test_视频参考音频_400_INVALID_AUDIO_PATH(client: TestClient) -> None:
    """视频参考音频 → 400 `INVALID_AUDIO_PATH`。

    ⚠️ **处境差异**：本口不做路径 resolve ⇒ 任何音频路径在这条口都不可用
    （引擎那条链已放行 `audio_paths`，但那要的是工作区路径），
    一律按"第一条不可用"回那条固定文案。
    """
    response = client.post(VIDEO_SUBMIT_URL, json={**CLEAN_VIDEO_BODY, "audio_paths": ["missing.wav"]})
    assert response.status_code == 400, response.text
    assert response.json() == {
        "ok": False,
        "error": INVALID_AUDIO_PATH_ERROR_LITERAL,
        "error_code": "INVALID_AUDIO_PATH",
    }


def test_图片带audio_paths_是未知字段400(client: TestClient) -> None:
    """图片请求体里**没有** `audio_paths` ⇒ 白名单 400。"""
    response = client.post(IMAGE_SUBMIT_URL, json={**CLEAN_IMAGE_BODY, "audio_paths": ["a.wav"]})
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "property audio_paths should not exist",
    }


# ── 四、形状闸与未知字段闸（复用同步口那一批）───────────────────────


def test_未知字段_400_固定那句话(client: TestClient) -> None:
    """未知字段一律 400（白名单闸：多出的键拒收）——同一批闸。"""
    response = client.post(IMAGE_SUBMIT_URL, json={**CLEAN_IMAGE_BODY, "foo": 1})
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "property foo should not exist",
    }


@pytest.mark.parametrize(("body", "message"), [
    ({}, "backend should not be empty"),
    # 校验按字段注册序跑：基类九格 → 本类三格——`model_id` 是基类第二格（**必填**）、
    # `prompt` 第三格、`filename` 第九格。
    ({"backend": "x"}, "model_id must be a non-empty string"),
    ({"backend": "x", "model_id": "h3_t2v"}, "prompt should not be empty"),
    ({"backend": "x", "model_id": "h3_t2v", "prompt": "p"}, "filename should not be empty"),
])
def test_形状闸_400_固定那两句(
    client: TestClient, body: dict[str, Any], message: str
) -> None:
    """必填那两格照字段注册序（非空校验先跑 ⇒ `should not be empty`）。"""
    response = client.post(IMAGE_SUBMIT_URL, json=body)
    assert response.status_code == 400, response.text
    assert response.json() == {"code": "INVALID_REQUEST", "message": message}


def test_零长度body_与同步口同一格(client: TestClient) -> None:
    """空 body → `{}`（空体按空对象处理）⇒ 落第一条必填 400。"""
    response = client.post(IMAGE_SUBMIT_URL, content=b"")
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "backend should not be empty",
    }


def test_坏JSON_400(client: TestClient) -> None:
    response = client.post(IMAGE_SUBMIT_URL, content=b"{not json")
    assert response.status_code == 400, response.text
    assert response.json()["code"] == "INVALID_JSON"


# ── 五、发活那一跳：立刻回 ＋ 长尾在后台 ─────────────────────────────


def test_提交即回_长尾在后台跑(tmp_path: Path) -> None:
    """响应回来时长尾**还没跑完**，跑完后引擎的 `finish_workflow` 收到过这一单。

    ★ 这一格是"提交即回"的实弹：`submit_workflow` 那半只到"发活＋记账"为止，
    `finish_workflow`（等出活／取货／回画布／账本收口）是分钟级的长尾，
    **不许**在请求里 await——长尾由 `_start_submit_finish` 起跑，只起跑不等待（A3 直跑口同一形态）。
    """
    ledger = GenerationLedger(workspace_dir=tmp_path)
    finish_gate = threading.Event()
    engine = _FakeEngine(ledger, finish_gate=finish_gate)
    app = FastAPI()
    app.include_router(generation_router)
    app.state.canvas_group_executor = SimpleNamespace(generate_engine=engine, running={})
    with TestClient(app) as test_client:
        response = test_client.post(IMAGE_SUBMIT_URL, json=CLEAN_IMAGE_BODY)
        assert response.status_code == 201, response.text
        # 门还关着 ⇒ 长尾没跑完，而响应已经回来了。
        assert engine.finished == []
        finish_gate.set()
        assert engine.tail_done.wait(timeout=5), "长尾没有被开起来（finish_workflow 从没被调到）"
    assert engine.finished == [_TASK_ID]


def test_长尾炸了_响应照旧_但留痕(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """长尾失败**不许静默**（禁止静默失败）：请求早回了，没有第二张脸可改 ⇒ error 日志。"""
    import logging

    class _ExplodingEngine(_FakeEngine):
        async def finish_workflow(
            self, *, payload: dict[str, Any], submission: WorkflowSubmission
        ) -> dict[str, Any]:
            raise RuntimeError("长尾炸了")

    ledger = GenerationLedger(workspace_dir=tmp_path)
    engine = _ExplodingEngine(ledger)
    app = FastAPI()
    app.include_router(generation_router)
    app.state.canvas_group_executor = SimpleNamespace(generate_engine=engine, running={})
    with caplog.at_level(logging.ERROR):
        with TestClient(app) as test_client:
            response = test_client.post(IMAGE_SUBMIT_URL, json=CLEAN_IMAGE_BODY)
        assert response.status_code == 201, response.text
    assert any("提交口" in record.getMessage() for record in caplog.records)


# ── 六、失败面 ───────────────────────────────────────────────────────


@pytest.mark.parametrize(("error_code", "status_code", "code", "retryable"), [
    ("workflow-unusable", 400, "WORKFLOW_UNUSABLE", False),
    ("submit-transport-failed", 502, "SUBMIT_STATUS_UNKNOWN", False),
    ("record-preflight-failed", 503, "RECORD_PREFLIGHT_FAILED", True),
])
def test_引擎失败折成HTTP_码与句照引擎原话(
    tmp_path: Path, error_code: str, status_code: int, code: str, retryable: bool
) -> None:
    """引擎的失败回表 → 本边界的 HTTP（A3 直跑口**同一张表、同一份实现**）。

    ⚠️ 响应体带 `retryable` 键（B-3：agent 靠结构化信号决定重试，不许从状态码猜）——
    本口经 `src/server/routers/generation.py` 的 `_handle_generate_submit` 复用
    `src/server/routers/workflow_run.py` 的 `_engine_failure_response`，字段自动带到。
    期望体随之带键：workflow-unusable 请求错=False、submit-transport 传输断
    接没接不明=False、record-preflight 活没出门=True（判据见
    `tests/server/test_workflow_run_routes.py` 的 retryable 分流表）。
    """
    test_client, _ = _build_client(
        tmp_path, submit_failure={"ok": False, "error": "引擎原话", "error_code": error_code}
    )
    with test_client:
        response = test_client.post(IMAGE_SUBMIT_URL, json=CLEAN_IMAGE_BODY)
    assert response.status_code == status_code, response.text
    assert response.json() == {"code": code, "message": "引擎原话", "retryable": retryable}


@pytest.mark.parametrize(
    ("error_code", "message"),
    [
        (
            "runtime-not-running",
            "本地运行时未启动或不可达——请先在「环境」页的「运行环境」里点「启动」"
            "（没装过先点「安装运行环境」），启动完成后再试一次。",
        ),
        (
            "model-missing",
            "本地工作流需要的模型没找到：nope.safetensors——模型『nope.safetensors』"
            "不在当前运行时里：自建 ComfyUI 可放进 models 目录并选对文件名；"
            "托管运行时请在『模型包』里安装；或换用已装好的模型后重试。",
        ),
        (
            "node-missing",
            "本地工作流需要的节点没安装：FooBarNode——该功能需要自定义节点"
            "『FooBarNode』，当前运行时未提供；自建 ComfyUI 可安装该节点后重启；"
            "托管运行时请先换用其他功能或联系支持。",
        ),
    ],
)
def test_三类前置_503_带中文可执行句(
    tmp_path: Path, error_code: str, message: str
) -> None:
    """P-267：引擎判出三类前置 ⇒ 提交口回 **503**，码稳定、句子可执行、可重试。

    判据：
    - 状态码 503（不是 500／502——本地环境没满足，不是上游坏、也不是请求错）；
    - 响应体仍是本边界契约三键 `{code, message, retryable}`，**不塞 httpx 原始异常文本**；
    - `message` 整句带出引擎那句（中文可执行句），路由层不重写、不截断；
    - `retryable=true`：这三格都是"用户把环境弄好后直接重试"能成的，活没出门。
    """
    test_client, _ = _build_client(
        tmp_path,
        submit_failure={"ok": False, "error": message, "error_code": error_code},
    )
    with test_client:
        response = test_client.post(IMAGE_SUBMIT_URL, json=CLEAN_IMAGE_BODY)

    assert response.status_code == 503, response.text
    body = response.json()
    assert body == {
        "code": error_code,
        "message": message,
        "retryable": True,
    }
    serialized = json.dumps(body, ensure_ascii=False)
    for leaked in ("httpx", "http://", "https://", "Errno", "Traceback"):
        assert leaked not in serialized


def test_没接引擎_503(client: TestClient) -> None:
    """没挂执行器／没带账本 ⇒ 503（这条口的价值就是账本 `task_id`，缺了就答不了）。"""
    app = FastAPI()
    app.include_router(generation_router)
    with TestClient(app) as bare:
        response = bare.post(IMAGE_SUBMIT_URL, json=CLEAN_IMAGE_BODY)
    assert response.status_code == 503, response.text
    assert response.json()["code"] == "ENGINE_NOT_WIRED"


def test_提交_发活被拒带node_errors_502且原话整句带到(tmp_path: Path) -> None:
    """P-232 的 HTTP 面：引擎把"200＋prompt_id＋node_errors"判成 `submit-rejected`
    之后，异步提交口必须回**非 2xx**，且把引擎那句（含 `node_errors` 的完整内容）整句带出去。

    Why 钉"整句相等"而不是只查 `code`：这条口对 agent 是唯一能读到"哪个模型文件不在
    可选集里"的地方——在本层重写这句或截断，就等于把修法提示丢了。
    """
    engine_message = (
        "发活被拒（工作流 'h3_t2v'）：服务端回了 2xx 并给出 prompt_id，但 node_errors "
        "非空（prompt_id='p-1'）——提交的工作流没过节点校验，本次不会产出可用结果；"
        "node_errors={\"140:127\": {\"errors\": [{\"details\": "
        "\"unet_name: 'minimax_h3_fl2va_pruned_int8_convrot.safetensors' not in []\"}]}}"
    )
    test_client, _ = _build_client(
        tmp_path,
        submit_failure={
            "ok": False,
            "error": engine_message,
            "error_code": "submit-rejected",
        },
    )
    with test_client:
        response = test_client.post(VIDEO_SUBMIT_URL, json=CLEAN_VIDEO_BODY)

    assert response.status_code == 502, response.text
    body = response.json()
    assert body["code"] == "SUBMIT_FAILED"
    assert body["message"] == engine_message
    assert "minimax_h3_fl2va_pruned_int8_convrot.safetensors" in body["message"]


def test_失败时不发长尾_只调一次提交(tmp_path: Path) -> None:
    """失败那一支**不开长尾**、也不重试（`submit_workflow` 只被调到一次）。

    ⚠️ "只调一次"不等于"没发活"：发不发活是引擎那一层的事（它自己那条链上判失败就
    不发，`src/engines/comfyui_engine.py` 的 `submit_workflow`）；本层能钉的是**不重发、不等长尾**。
    """
    test_client, engine = _build_client(
        tmp_path,
        submit_failure={"ok": False, "error": "发活失败", "error_code": "submit-transport-failed"},
    )
    with test_client:
        response = test_client.post(VIDEO_SUBMIT_URL, json=CLEAN_VIDEO_BODY)
    assert response.status_code == 502, response.text
    assert len(engine.calls) == 1, engine.calls
    assert engine.finished == [], engine.finished


# ── 幂等 × 结果对账（P-473：「超时重试 ⇒ 重复产出」）──────────────────────
#
# 现场：第一次提交服务端已跑完 `_00002_`，客户端（agent 侧）等超时没收到结果，
# 拿着**同一份载荷**又发了一次 ⇒ `_00003_`。P-95 的派生键本应把第二发重放回
# 同一任务，但它有一条洞：记录停在 `submitted`、账本已收口（终态回写缺失），或者
# 长尾在产物已落盘之后报 `failed` —— 这两种都判 `PROCEED` ⇒ 新任务。
# 下面三条钉住"重放前先对账盘上有没有这份产物"。

_SUBMIT_KEY_HEADERS: dict[str, str] = {"Idempotency-Key": "p473-retry-key"}
_IDEMPOTENCY_FILE = Path(".stardust") / "submit-idempotency.json"


def _wait_for(predicate: Callable[[], bool], *, timeout: float = 5.0) -> None:
    """轮询到条件成立（后台长尾在 TestClient 的 loop 线程里跑，测试线程只读盘）。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("等超时：条件没在预算内成立")


def _idempotency_path(workspace: Path) -> Path:
    return workspace / _IDEMPOTENCY_FILE


def _record_status(workspace: Path) -> str | None:
    path = _idempotency_path(workspace)
    if not path.exists():
        return None
    envelope = json.loads(path.read_text(encoding="utf-8"))
    records = envelope.get("records") or {}
    if not records:
        return None
    return next(iter(records.values())).get("status")


def _rewrite_record_status(workspace: Path, status: str) -> None:
    """把幂等记录那条的状态改成指定值（模拟崩溃窗/长尾失败留下的现场）。

    只改状态，不动 `task_id`/载荷——那是真实崩溃窗里会剩下的形状。
    """
    path = _idempotency_path(workspace)
    envelope = json.loads(path.read_text(encoding="utf-8"))
    for record in envelope["records"].values():
        record["status"] = status
    path.write_text(json.dumps(envelope, ensure_ascii=False), encoding="utf-8")


def _settle_active_ledger(workspace: Path) -> None:
    """把在途账本清空（真实引擎成功收口就是这一步：`GenerationLedger.finish`）。

    替身引擎的 `finish_workflow` 只置完成标记、不碰账本；"账本已收口"这个现场
    在这里按盘面造出来，判据与真引擎收口后一致：`read_active_records() == []`。
    """
    path = workspace / ".stardust" / ACTIVE_GENERATIONS_FILE
    path.write_text(
        json.dumps({"schemaVersion": SCHEMA_VERSION_ACTIVE, "records": []}),
        encoding="utf-8",
    )


def _land_output(workspace: Path, task_id: str, filename: str = "out.png") -> Path:
    """在 A4 查询口认得出"成功"的那棵落点树上放一份产物。

    落点模板＝`<落点根>/output_files/comfyui/<task_id>/<digest12>/<文件名>`
    （`src/engines/comfyui_engine.py` 的 `_output_target`）。
    """
    directory = workspace / OUTPUT_TEMPLATE_DIR / OUTPUT_TEMPLATE_SOURCE / task_id / "deadbeefcafe"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / filename
    path.write_bytes(b"\x89PNG\r\n\x1a\n")
    return path


def _submit_twice_same_key(
    tmp_path: Path, *, record_status: str, land_output: bool
) -> tuple[Any, Any, int]:
    """跑一次真实长尾 → 改现场 → 同键同载荷再提交一次。回（首发、第二发、提交次数）。"""
    test_client, engine = _build_client(tmp_path)
    with test_client:
        first = test_client.post(
            IMAGE_SUBMIT_URL, json=CLEAN_IMAGE_BODY, headers=_SUBMIT_KEY_HEADERS
        )
        assert first.status_code == 201, first.text
        first_task = first.json()["task_id"]
        # 等长尾真跑完、幂等记录写成 completed（此刻账本已清）。
        _wait_for(lambda: _record_status(tmp_path) == "completed")
        # `record_terminal` 写在 `mark_finish_done` 之前（同一个 finally 的先后）——
        # 多等一拍，别让"长尾仍在跑"的状态把这一格测成 PROCESSING。
        time.sleep(0.2)
        _settle_active_ledger(tmp_path)
        _rewrite_record_status(tmp_path, record_status)
        if land_output:
            _land_output(tmp_path, first_task)
        # 若第二发真的新建任务，替身引擎会给出这个新 id（判据看得见）。
        engine.task_id = "p-submit-second"
        second = test_client.post(
            IMAGE_SUBMIT_URL, json=CLEAN_IMAGE_BODY, headers=_SUBMIT_KEY_HEADERS
        )
    return first, second, len(engine.calls)


def test_幂等_终态回写缺失但产物已落盘_重试回同一任务不新建(tmp_path: Path) -> None:
    """P-473 的主现场：记录停在 `submitted`、账本已收口，产物其实已在盘上。

    重放决策先对账落点：有产物 ⇒ 这是**已完成**的那一发的重试（同一 task_id），
    不再打上游。
    """
    first, second, submit_calls = _submit_twice_same_key(
        tmp_path, record_status="submitted", land_output=True
    )
    assert second.status_code == 201, second.text
    assert second.json()["task_id"] == first.json()["task_id"]
    assert second.json()["status"] == "completed"
    assert submit_calls == 1, "同键重试不许再打一发上游"


def test_幂等_长尾报failed但产物已落盘_重试回同一任务不新建(tmp_path: Path) -> None:
    """产物落盘之后长尾才报失败（取货/回画布那一跳炸了）：失败不是"没产出"。

    重放先对账落点；有产物 ⇒ 回放同一任务，避免"已经有一份、再生成一份"。
    """
    first, second, submit_calls = _submit_twice_same_key(
        tmp_path, record_status="failed", land_output=True
    )
    assert second.status_code == 201, second.text
    assert second.json()["task_id"] == first.json()["task_id"]
    assert submit_calls == 1, "产物已经在盘上，不许再发第二发"


def test_幂等_终态回写缺失且盘上没产物_仍按新提交(tmp_path: Path) -> None:
    """对账只认**盘上的产物**：没有产物 ⇒ 保持既有口径（有意重跑不被吞掉）。"""
    first, second, submit_calls = _submit_twice_same_key(
        tmp_path, record_status="submitted", land_output=False
    )
    assert second.status_code == 201, second.text
    assert second.json()["task_id"] != first.json()["task_id"]
    assert submit_calls == 2


# ── 结果对账的三格「判不了 ⇒ False」（e1 五刀 ③）────────────────────────
#
# `_task_outputs_landed` 的三处 `return False` 都是**判不了**的分支：没有引擎、
# 没有落点根、扫盘炸了。它们不许被改写成 True——那会把「不知道」冒充成「已有产物」，
# 一次真的重跑就会被当成重试永久吞掉。三格各一条用例，变异时能逐格定位。

async def test_结果对账_没有引擎时回False_不冒充已落盘() -> None:
    assert await submit_idempotency._task_outputs_landed(None, "p-any") is False


async def test_结果对账_没有落点根时回False_不冒充已落盘() -> None:
    engine = SimpleNamespace(result_cache=None, output_root=None)
    assert await submit_idempotency._task_outputs_landed(engine, "p-any") is False


async def test_结果对账_扫盘抛错时回False_不冒充已落盘() -> None:
    # `output_root` 不是路径协议对象 ⇒ `os.fspath(...)` 抛 TypeError，
    # 稳定落进"扫盘异常"那一格（不是"没有产物"那一格）。
    engine = SimpleNamespace(result_cache=None, output_root=object())
    assert await submit_idempotency._task_outputs_landed(engine, "p-any") is False
