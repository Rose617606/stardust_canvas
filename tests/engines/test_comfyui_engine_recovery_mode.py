"""引擎恢复模式：`finish_workflow(recovery=True)` 的三格新行为。

- 恢复期超时 ≠ 运行期终态：留 `cloud_pending`，故障记 `cloud_transient`，
  不按运行期口径落 `_OUTCOME_CLEAR`；
- 关停闸：本要清账、而已请求关停 ⇒ 改留（相位按成功与否），
  判词 `shutdown`，且不清回执；
- 成功次序：**缓存 attach 先于清账**——缓存行落盘时账本记录仍在，
  清账后 A4 才能从缓存答 succeeded。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from canvas.generation_result_cache import GenerationResultCache
from canvas.service import Canvas
from canvas.vault_store import VaultStore
from engines.comfyui_engine import ComfyUIGenerateEngine, WorkflowSubmission
from engines.comfyui_client import ComfyUITimeoutError
from engines.generation_ledger import GenerationLedger
from engines.generation_shutdown import request_shutdown, reset_shutdown_request
from tests.engines.test_comfyui_engine_receipt import (
    _FakeClient,
    _FakeLibrary,
    _FakeMaterializer,
    _MODEL_ID,
    _NODE_ID,
    _PROMPT_ID,
    _canvas_service,
    _done,
    _node_data,
    _payload,
    _RecordingCanvasService,
)


@pytest.fixture
def canvas_path(tmp_path: Path) -> Path:
    VaultStore.open(tmp_path).close()
    return tmp_path / "canvas.json"


def _ledger(tmp_path: Path) -> GenerationLedger:
    return GenerationLedger(workspace_dir=tmp_path, queue_root_dir=tmp_path / "hub")


def _engine(tmp_path: Path, client: _FakeClient, materializer: object, ledger: GenerationLedger) -> ComfyUIGenerateEngine:
    return ComfyUIGenerateEngine(
        library=_FakeLibrary(),  # type: ignore[arg-type]
        client=client,  # type: ignore[arg-type]
        output_root=tmp_path,
        materializer=materializer,  # type: ignore[arg-type]
        ledger=ledger,
    )


def _receipt() -> dict:
    return {
        "taskId": _PROMPT_ID,
        "backend": "comfyui",
        "mediaType": "image",
        "submittedAt": 1_760_000_000_123,
    }


async def _seed_running_record(ledger: GenerationLedger) -> object:
    return await ledger.begin(
        media_type="image",
        backend="comfyui",
        model_id=_MODEL_ID,
        task_id=_PROMPT_ID,
        request=_payload(),
    )


# ── 1. 恢复期超时：留 cloud_pending ──────────────────────────────────


async def test_恢复期超时_留cloud_pending而不是清账(tmp_path: Path, canvas_path: Path) -> None:
    service = await _canvas_service(canvas_path)
    ledger = _ledger(tmp_path)
    handle = await _seed_running_record(ledger)
    client = _FakeClient(wait_error=ComfyUITimeoutError("超时（用例摆的）"))
    engine = _engine(tmp_path, client, _FakeMaterializer(_RecordingCanvasService(service)), ledger)

    result = await engine.finish_workflow(
        payload=_payload(), submission=WorkflowSubmission(_PROMPT_ID, handle), recovery=True
    )

    assert result["ok"] is False
    records = await ledger.read_active_records()
    assert len(records) == 1
    assert records[0]["recoveryPhase"] == "cloud_pending"
    assert records[0]["lastFailureDisposition"] == "cloud_transient"


# ── 2. 关停闸：本要清的改留 ──────────────────────────────────────────


async def test_关停中成功_记录改留local_materialization_pending_回执保留(
    tmp_path: Path, canvas_path: Path
) -> None:
    service = await _canvas_service(canvas_path)
    recorder = _RecordingCanvasService(service)
    await service.record_generation_task_receipt(_NODE_ID, _receipt())
    ledger = _ledger(tmp_path)
    handle = await _seed_running_record(ledger)
    client = _FakeClient(poll_result=_done())
    engine = _engine(tmp_path, client, _FakeMaterializer(recorder), ledger)

    request_shutdown()
    try:
        result = await engine.finish_workflow(
            payload=_payload(), submission=WorkflowSubmission(_PROMPT_ID, handle)
        )
    finally:
        reset_shutdown_request()

    assert result["ok"] is True
    records = await ledger.read_active_records()
    assert len(records) == 1
    assert records[0]["recoveryPhase"] == "local_materialization_pending"
    assert records[0]["lastFailureDisposition"] == "shutdown"
    # 关停那一轮**不清回执**：重启后回执是账本之外的第二份定位。
    data = await _node_data(service)
    assert data["generationTaskReceipt"]["taskId"] == _PROMPT_ID


# ── 3. 成功次序：缓存先写、账本后清（A4 次序）────────────────────────


async def test_恢复成功_attach缓存时账本仍在_之后清账_A4从缓存答succeeded(
    tmp_path: Path, canvas_path: Path
) -> None:
    service = await _canvas_service(canvas_path)
    ledger = _ledger(tmp_path)
    cache = GenerationResultCache(tmp_path)
    handle = await _seed_running_record(ledger)
    client = _FakeClient(poll_result=_done())
    engine = _engine(tmp_path, client, _FakeMaterializer(_RecordingCanvasService(service)), ledger)
    engine.result_cache = cache

    # `attach` 是同步的，不能 await 账本；但账本是 JSON 文件——在 attach 那一刻
    # 直接把盘上那份读出来数记录数。attach 若排在清账之后，这里会数到 0。
    records_seen_during_attach: list[int] = []
    real_attach = cache.attach

    def observing_attach(**kwargs: object) -> bool:
        snapshot = json.loads(ledger.active_path.read_text(encoding="utf-8"))
        records_seen_during_attach.append(len(snapshot["records"]))
        return real_attach(**kwargs)  # type: ignore[arg-type]

    cache.attach = observing_attach  # type: ignore[method-assign]
    result = await engine.finish_workflow(
        payload=_payload(), submission=WorkflowSubmission(_PROMPT_ID, handle), recovery=True
    )
    assert result["ok"] is True
    # 次序承重：attach 那一刻账本**还在**——缓存先写、账本后清。
    assert records_seen_during_attach == [1]
    # 事后：缓存行在、账本已清——A4 只可能从缓存答。
    assert cache.lookup(_PROMPT_ID) is not None
    assert await ledger.read_active_records() == []


async def test_恢复成功_缓存里的体与A4成功体同形(tmp_path: Path, canvas_path: Path) -> None:
    service = await _canvas_service(canvas_path)
    ledger = _ledger(tmp_path)
    cache = GenerationResultCache(tmp_path)
    handle = await _seed_running_record(ledger)
    client = _FakeClient(poll_result=_done())
    engine = _engine(tmp_path, client, _FakeMaterializer(_RecordingCanvasService(service)), ledger)
    engine.result_cache = cache

    await engine.finish_workflow(
        payload=_payload(), submission=WorkflowSubmission(_PROMPT_ID, handle), recovery=True
    )

    cached = cache.lookup(_PROMPT_ID)
    assert cached is not None
    assert set(cached) == {"result", "asset"}
    assert cached["result"]["ok"] is True
    assert cached["result"]["prompt_id"] == _PROMPT_ID
    assert cached["asset"]["path"] == cached["result"]["outputs"][0]
    assert cached["asset"]["paths"] == cached["result"]["outputs"]
