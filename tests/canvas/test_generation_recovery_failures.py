"""终态失败、可恢复失败、未知超限转人工三类场景。

- 终态（云端 FAILED）⇒ 两条账本清、节点 `error`、回执**保留**（退款复查要它）；
- 可恢复（传输/取货/写盘/回画布）⇒ 记录留相位、`attempts+1`、节点 `recoverable_error`；
- 8 次 / 48h ⇒ 相位 `needs_user_action`、节点 `recoverable_error`＋人工文案、账本**不删**。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from canvas.generation_result_cache import GenerationResultCache
from canvas.service import Canvas
from canvas.vault_store import VaultStore
from engines.canvas_materializer import CanvasMaterializer
from engines.generation_ledger import GenerationLedger
from engines.generation_recovery_task import GenerationRecoveryTask
from tests.canvas.recovery_support import (
    FakeRecoveryEngine,
    NODE_ID,
    TASK_ID,
    active_record,
    data_of,
    make_canvas,
)

_SUBMITTED_AT = 1_760_000_000_123


def _receipt() -> dict[str, Any]:
    return {
        "taskId": TASK_ID,
        "backend": "comfyui",
        "mediaType": "image",
        "submittedAt": _SUBMITTED_AT,
    }


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    VaultStore.open(tmp_path).close()
    return tmp_path


async def _setup(
    workspace: Path, *, mode: str
) -> tuple[Canvas, GenerationLedger, GenerationResultCache, FakeRecoveryEngine, GenerationRecoveryTask]:
    service = Canvas(workspace / "canvas.json")
    await service.replace_canvas(
        canvas=make_canvas(data={"status": "loading", "generationTaskReceipt": _receipt()}),
        source="internal",
    )
    ledger = GenerationLedger(workspace_dir=workspace, queue_root_dir=workspace / "hub")
    cache = GenerationResultCache(workspace)
    materializer = CanvasMaterializer(vault=service.vault, canvas_service=service)
    engine = FakeRecoveryEngine(
        ledger=ledger,
        cache=cache,
        materializer=materializer,
        workspace_dir=workspace,
        mode=mode,
    )
    task = GenerationRecoveryTask(
        workspace_dir=workspace,
        ledger=ledger,
        engine=engine,
        canvas_service=service,
        cache=cache,
        output_root=workspace,
    )
    return service, ledger, cache, engine, task


# ── 终态失败 ─────────────────────────────────────────────────────────


async def test_终态失败_两账本清_节点error_无缓存_回执保留(workspace: Path) -> None:
    service, ledger, cache, engine, task = await _setup(workspace, mode="failed")
    await ledger.upsert_active_record(active_record())

    await task.recover_guarded(active_record())

    assert engine.poll_count == 1
    data = data_of(await service.get_canvas())
    assert data["status"] == "error"
    assert data["errorMessage"]
    assert await ledger.read_active_records() == []
    assert await ledger.read_queue_records() == []
    assert cache.lookup(TASK_ID) is None
    # 回执**保留**：退款复查 / 回执重建都要它。
    assert data["generationTaskReceipt"]["taskId"] == TASK_ID


# ── 可恢复失败 ───────────────────────────────────────────────────────


async def test_可恢复失败_记录留cloud_pending_attempts一_节点recoverable_error(
    workspace: Path,
) -> None:
    service, ledger, cache, engine, task = await _setup(workspace, mode="transport")
    await ledger.upsert_active_record(active_record())

    await task.recover_guarded(active_record())

    records = await ledger.read_active_records()
    assert len(records) == 1
    assert records[0]["recoveryPhase"] == "cloud_pending"
    assert records[0]["attempts"] == 1
    data = data_of(await service.get_canvas())
    assert data["status"] == "recoverable_error"
    assert data["errorMessage"]
    assert cache.lookup(TASK_ID) is None
    assert data["generationTaskReceipt"]["taskId"] == TASK_ID


# ── 未知超限 ─────────────────────────────────────────────────────────


async def test_未知超限_八次_切needs_user_action_记录仍在_节点recoverable文案(
    workspace: Path,
) -> None:
    service, ledger, cache, engine, task = await _setup(workspace, mode="done")
    await ledger.upsert_active_record(active_record(attempts=8))

    await task.recover_guarded(active_record(attempts=8))

    # 越线之后**不再**联系人家的云端（一次 poll 都不该有）。
    assert engine.poll_count == 0
    records = await ledger.read_active_records()
    assert len(records) == 1
    assert records[0]["recoveryPhase"] == "needs_user_action"
    data = data_of(await service.get_canvas())
    assert data["status"] == "recoverable_error"
    assert data["errorMessage"]
    assert cache.lookup(TASK_ID) is None
