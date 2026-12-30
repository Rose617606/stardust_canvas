"""引擎侧的「任务回执」两跳：拿到 task id 就写（`submit_workflow`），成功终态清（`finish_workflow`）。

下面四条判据，每条都由本文件的一条用例钉住：

| 判据 | 现行行为 |
|---|---|
| 拿到 task id 的第一刻写回执，**同步/异步两条链同一处** | `submit_workflow` 的 `_register_submission`：`prompt_id` 收下后、账本 upsert 前写 |
| best-effort：写失败只 warn，不让生成失败 | `_record_task_receipt` 用 `except` 吞下、`logger.warning` 后照常往下走 |
| 成功终态清掉回执 | `finish_workflow` 里 `_should_clear_task_receipt` 通过才清（`ok` 且非关停终态） |
| 失败/取消保留 | 失败支不删；节点上的 `generationAttemptId` 与回执对不上时写口不写；清口按 `task_id` 只清本次那条 |

同步与异步两条链（`/api/generate/*` 与 `/api/generate/*/submit`）**都走
`submit_workflow`**——所以写点只有一个，收尾在 `finish_workflow`。

## 回执写口从哪来

引擎**不新开构造参数**（构造签名被 `tests/engines/test_comfyui_engine.py` 的契约用例钉死）。
产物回画布那一跳本来就由注入的 `materializer` 持有 `canvas_service`，回执写口借同一个：

```
engine.materializer.canvas_service.record_generation_task_receipt(node_id, receipt)
```

`materializer` 为 `None`、它手上没有画布服务、或载荷缺 `replace_node_id` ⇒ 这一跳什么都不做（不写回执）。

## 一个真网络请求都不发

假库 ＋ 假 ComfyUI 客户端 ＋ 假 materializer（只带一个**真** `Canvas`）。
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from canvas.generation_sweep import read_generation_task_receipt
from canvas.models import CanvasFile, CanvasNode
from canvas.service import Canvas
from canvas.vault_store import VaultStore
from engines.comfyui_client import (
    GenerationState,
    OutputFile,
    PollResult,
    SubmitResult,
)
from engines.comfyui_engine import ComfyUIGenerateEngine
from engines.workflow_library import Workflow

_PROMPT_ID = "p-receipt-1"
_NODE_ID = "node-receipt"
_MODEL_ID = "w1"


# ── 假件 ─────────────────────────────────────────────────────────


class _FakeLibrary:
    def load(self, workflow_id: str) -> Workflow:
        return Workflow(workflow_id=workflow_id, api={"3": {"class_type": "KSampler"}}, manifest=None)

    def inject(self, workflow: Workflow, params: Mapping[str, Any]) -> dict[str, Any]:
        return {"__injected__": workflow.workflow_id}


class _FakeClient:
    def __init__(
        self,
        *,
        poll_result: PollResult | None = None,
        wait_error: BaseException | None = None,
        content: bytes = b"\x89PNG-receipt-fake",
    ) -> None:
        self.poll_result = poll_result
        self.wait_error = wait_error
        self.content = content
        self.submitted: list[Any] = []
        self.waited: list[str] = []
        self.downloaded: list[OutputFile] = []
        self.interrupted: list[str] = []

    async def submit(self, workflow_api: dict[str, Any]) -> SubmitResult:
        self.submitted.append(workflow_api)
        return SubmitResult(ok=True, prompt_id=_PROMPT_ID, error=None, node_errors=None)

    async def wait(self, prompt_id: str) -> PollResult:
        self.waited.append(prompt_id)
        if self.wait_error is not None:
            raise self.wait_error
        if self.poll_result is None:
            raise AssertionError("假 client：这条用例没摆等出活回执")
        return self.poll_result

    async def interrupt(self, prompt_id: str) -> None:
        self.interrupted.append(prompt_id)

    async def download(self, file: OutputFile) -> bytes:
        self.downloaded.append(file)
        return self.content


class _FakeMaterializer:
    """只做两件事：提供一个 `canvas_service`；`materialize` 记一笔（不碰画布）。"""

    def __init__(self, canvas_service: Any) -> None:
        self.canvas_service = canvas_service
        self.calls: list[dict[str, Any]] = []

    async def materialize(
        self, *, payload: Mapping[str, Any], prompt_id: str, outputs: Sequence[str]
    ) -> None:
        self.calls.append({"payload": payload, "prompt_id": prompt_id, "outputs": outputs})


class _RecordingCanvasService:
    """真写口外面包一层记录：证明「先写、后清」的次序。"""

    def __init__(self, inner: Canvas) -> None:
        self.inner = inner
        self.calls: list[tuple[str, str, Any]] = []

    async def record_generation_task_receipt(
        self, node_id: Any, receipt: Mapping[str, Any]
    ) -> bool:
        self.calls.append(("record", node_id, dict(receipt)))
        return await self.inner.record_generation_task_receipt(node_id, receipt)

    async def clear_generation_task_receipt(
        self, node_id: Any, *, task_id: str | None = None
    ) -> bool:
        self.calls.append(("clear", node_id, task_id))
        return await self.inner.clear_generation_task_receipt(node_id, task_id=task_id)


class _ExplodingCanvasService:
    """画布写口炸：生成**不许**因此失败（best-effort）。"""

    def __init__(self) -> None:
        self.calls = 0

    async def record_generation_task_receipt(self, node_id: Any, receipt: Mapping[str, Any]) -> bool:
        self.calls += 1
        raise RuntimeError("盘炸了（本用例摆的）")

    async def clear_generation_task_receipt(
        self, node_id: Any, *, task_id: str | None = None
    ) -> bool:
        self.calls += 1
        raise RuntimeError("盘炸了（本用例摆的）")


# ── 夹具 ─────────────────────────────────────────────────────────


def _node(node_id: str, data: dict[str, Any] | None = None) -> CanvasNode:
    return {
        "id": node_id,
        "type": "image",
        "positions": {"freeform": {"x": 0.0, "y": 0.0}},
        "data": dict(data or {}),
    }


def _canvas(nodes: list[CanvasNode]) -> CanvasFile:
    return {"version": 1, "mode": "freeform", "nodes": nodes, "edges": []}


async def _canvas_service(canvas_path: Path, data: dict[str, Any] | None = None) -> Canvas:
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas([_node(_NODE_ID, data)]), source="internal")
    return service


async def _node_data(service: Canvas, node_id: str = _NODE_ID) -> dict[str, Any]:
    canvas = await service.get_canvas()
    for node in canvas["nodes"]:
        if node.get("id") == node_id:
            return dict(node.get("data") or {})
    raise AssertionError(f"画布上没有这个节点：{node_id}")


def _engine(
    tmp_path: Path, client: _FakeClient, materializer: Any
) -> ComfyUIGenerateEngine:
    return ComfyUIGenerateEngine(
        library=_FakeLibrary(),  # type: ignore[arg-type]
        client=client,  # type: ignore[arg-type]
        output_root=tmp_path,
        materializer=materializer,
    )


def _payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "backend": "comfyui",
        "model_id": _MODEL_ID,
        "prompt": "画一只猫",
        "replace_node_id": _NODE_ID,
    }
    payload.update(overrides)
    return payload


def _done() -> PollResult:
    return PollResult(
        state=GenerationState.DONE,
        outputs=[OutputFile(filename="cat_00001_.png", subfolder="", type="output", node_id="1", category="images")],
        error=None,
    )


@pytest.fixture
def canvas_path(tmp_path: Path) -> Path:
    VaultStore.open(tmp_path).close()
    return tmp_path / "canvas.json"


# ── 1. 同步链：先写、成功后清 ────────────────────────────────────


async def test_同步链_提交后写回执_成功后清掉(tmp_path: Path, canvas_path: Path):
    service = await _canvas_service(canvas_path)
    recorder = _RecordingCanvasService(service)
    client = _FakeClient(poll_result=_done())
    engine = _engine(tmp_path, client, _FakeMaterializer(recorder))

    result = await engine.generate_image(_payload())

    assert result["ok"] is True
    # 次序：回执写在终态之前（拿到 task id 的第一刻），成功之后才清
    assert [call[0] for call in recorder.calls] == ["record", "clear"]
    _, recorded_node, recorded_receipt = recorder.calls[0]
    assert recorded_node == _NODE_ID
    assert recorded_receipt["taskId"] == _PROMPT_ID
    assert recorded_receipt["backend"] == "comfyui"
    assert recorded_receipt["mediaType"] == "image"
    assert isinstance(recorded_receipt["submittedAt"], int)
    # 终态：回执已清
    data = await _node_data(service)
    assert "generationTaskReceipt" not in data
    assert read_generation_task_receipt({"data": data}) is None


# ── 2. 异步链：提交那一半就把回执留在节点上 ─────────────────────────


async def test_异步链_只提交时回执留在节点上(tmp_path: Path, canvas_path: Path):
    """异步口 = 路由调 `submit_workflow` 后立刻回；长尾稍后才跑。"""
    service = await _canvas_service(canvas_path)
    recorder = _RecordingCanvasService(service)
    client = _FakeClient(poll_result=_done())
    engine = _engine(tmp_path, client, _FakeMaterializer(recorder))

    submission, failure = await engine.submit_workflow(_payload(), media_type="video")

    assert failure is None
    assert submission is not None
    assert submission.task_id == _PROMPT_ID
    assert [call[0] for call in recorder.calls] == ["record"]
    node = {"data": await _node_data(service)}
    receipt = read_generation_task_receipt(node)
    assert receipt is not None
    assert receipt["taskId"] == _PROMPT_ID
    assert receipt["mediaType"] == "video"


# ── 3. best-effort：画布写失败不阻断生成 ────────────────────────────


async def test_画布写失败不阻断生成(tmp_path: Path, canvas_path: Path):
    exploding = _ExplodingCanvasService()
    materializer = _FakeMaterializer(exploding)
    client = _FakeClient(poll_result=_done())
    engine = _engine(tmp_path, client, materializer)

    result = await engine.generate_image(_payload())

    assert result["ok"] is True, result
    assert exploding.calls == 2, "写口与成功后的清口都调到了（都炸了，两次都吞下）"
    assert len(materializer.calls) == 1, "生成照常走到回画布那一跳"


# ── 4. attempt 栅栏：旧回调不许盖新尝试 ───────────────────────────


async def test_stale_attempt_跳过写入但生成照跑(tmp_path: Path, canvas_path: Path):
    service = await _canvas_service(canvas_path, {"generationAttemptId": "att-new"})
    recorder = _RecordingCanvasService(service)
    client = _FakeClient(poll_result=_done())
    engine = _engine(tmp_path, client, _FakeMaterializer(recorder))

    result = await engine.generate_image(_payload(generationAttemptId="att-old"))

    assert result["ok"] is True
    data = await _node_data(service)
    assert "generationTaskReceipt" not in data
    # 写口被调过（栅栏在写口内部判），清也没盖掉新尝试的任何东西
    assert [call[0] for call in recorder.calls] == ["record", "clear"]


# ── 5. 失败 / 取消：回执保留 ────────────────────────────────────


async def test_失败终态保留回执(tmp_path: Path, canvas_path: Path):
    service = await _canvas_service(canvas_path)
    recorder = _RecordingCanvasService(service)
    client = _FakeClient(
        poll_result=PollResult(state=GenerationState.FAILED, outputs=[], error="云端跑挂了")
    )
    engine = _engine(tmp_path, client, _FakeMaterializer(recorder))

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert [call[0] for call in recorder.calls] == ["record"], "失败不许清回执"
    receipt = read_generation_task_receipt({"data": await _node_data(service)})
    assert receipt is not None
    assert receipt["taskId"] == _PROMPT_ID


async def test_取消保留回执(tmp_path: Path, canvas_path: Path):
    service = await _canvas_service(canvas_path)
    recorder = _RecordingCanvasService(service)
    client = _FakeClient(wait_error=asyncio.CancelledError())
    engine = _engine(tmp_path, client, _FakeMaterializer(recorder))

    with pytest.raises(asyncio.CancelledError):
        await engine.generate_image(_payload())

    assert [call[0] for call in recorder.calls] == ["record"], "取消不许清回执"
    assert read_generation_task_receipt({"data": await _node_data(service)}) is not None


# ── 6. 没有回执落点：一个字节都不写 ───────────────────────────────


async def test_没有replace_node_id_不写回执(tmp_path: Path, canvas_path: Path):
    service = await _canvas_service(canvas_path)
    recorder = _RecordingCanvasService(service)
    client = _FakeClient(poll_result=_done())
    engine = _engine(tmp_path, client, _FakeMaterializer(recorder))
    payload = _payload()
    payload.pop("replace_node_id")

    result = await engine.generate_image(payload)

    assert result["ok"] is True
    assert recorder.calls == []
    assert "generationTaskReceipt" not in await _node_data(service)
