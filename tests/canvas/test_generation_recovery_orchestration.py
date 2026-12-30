"""boot／tick／回执兜底三路同拍、停恢复先收尾（旧账本未删）。

- `inFlight` 键是 `${mediaType}:${taskId}`；
- 每条任务一把锁；
- 切工作区前先停恢复（本仓 `switch_workspace` 的接线）。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from canvas.generation_result_cache import GenerationResultCache
from canvas.service import Canvas
from canvas.vault_store import VaultStore
from engines.canvas_materializer import CanvasMaterializer
from engines.generation_ledger import GenerationLedger
from engines.generation_receipt_recovery import ReceiptRecovery
from engines.generation_recovery import GenerationRecovery
from tests.canvas.recovery_support import (
    FakeRecoveryEngine,
    NODE_ID,
    TASK_ID,
    active_record,
    make_canvas,
)

_SUBMITTED_AT = 1_760_000_000_123


def _receipt() -> dict:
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
    workspace: Path, *, hold: asyncio.Event | None = None
) -> tuple[Canvas, GenerationLedger, GenerationResultCache, FakeRecoveryEngine, GenerationRecovery]:
    service = Canvas(workspace / "canvas.json")
    await service.replace_canvas(
        canvas=make_canvas(data={"status": "loading", "generationTaskReceipt": _receipt()}),
        source="internal",
    )
    ledger = GenerationLedger(workspace_dir=workspace, queue_root_dir=workspace / "hub")
    await ledger.upsert_active_record(active_record())
    cache = GenerationResultCache(workspace)
    materializer = CanvasMaterializer(vault=service.vault, canvas_service=service)
    engine = FakeRecoveryEngine(
        ledger=ledger,
        cache=cache,
        materializer=materializer,
        workspace_dir=workspace,
        hold=hold,
    )
    recovery = GenerationRecovery(
        workspace_dir=workspace,
        ledger=ledger,
        engine=engine,
        canvas_service=service,
        cache=cache,
        output_root=workspace,
    )
    return service, ledger, cache, engine, recovery


async def _wait_until(predicate: Any, *, timeout_seconds: float = 5.0) -> bool:
    """等一个同步判据（给"后台任务跑到引擎里"用；纯 `sleep(0)` 等不到线程池）。"""
    deadline = asyncio.get_event_loop().time() + timeout_seconds
    while asyncio.get_event_loop().time() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.01)
    return predicate()


# ── 三路同拍：boot／tick／回执兜底 ────────────────────────────────────────────


async def test_三路同拍同一task_只poll一次只物化一次只清账一次(workspace: Path) -> None:
    hold = asyncio.Event()
    service, ledger, cache, engine, recovery = await _setup(workspace, hold=hold)
    orphan = {"nodeId": NODE_ID, "receipt": _receipt()}

    boot = asyncio.create_task(recovery.run_boot())
    tick = asyncio.create_task(recovery.tick())
    receipt_recovery = ReceiptRecovery(
        ledger=ledger, recover_one=recovery.recover_one, canvas_service=service
    )
    receipt_recovery.start()
    receipt = asyncio.create_task(receipt_recovery.recover_receipt_orphan(orphan))
    assert await _wait_until(lambda: engine.poll_count >= 1)
    # 第一路已经进到引擎里并卡住；另外两路此刻必须被 inFlight / 账本已有记录挡住。
    await asyncio.sleep(0.05)
    hold.set()
    await asyncio.gather(boot, tick, receipt)

    assert engine.poll_count == 1
    assert engine.settle_count == 1
    assert await ledger.read_active_records() == []
    assert len((await service.get_canvas())["nodes"]) == 2


# ── 停恢复先收尾：在飞任务被收起 ─────────────────────────────────────────────


async def test_停恢复_在飞任务被收起_旧账本那条不删(workspace: Path) -> None:
    hold = asyncio.Event()
    service, ledger, cache, engine, recovery = await _setup(workspace, hold=hold)

    await recovery.start()
    assert await _wait_until(lambda: engine.poll_count >= 1)

    await recovery.stop()
    hold.set()

    # 被取消的那一次没有 settle ⇒ 记录仍是开始时的 cloud_pending。
    records = await ledger.read_active_records()
    assert len(records) == 1
    assert records[0]["recoveryPhase"] == "cloud_pending"
    # 画布没有被写（停得住：不再有新的节点/边）。
    canvas = await service.get_canvas()
    assert len(canvas["nodes"]) == 1
    assert canvas["edges"] == []


# ── 关停留下的记录，重启首轮续跑 ────────────────────────────────────


async def test_关停留下的记录_重启首轮续跑并收口(workspace: Path) -> None:
    """关停那一轮留下 `cloud_pending`＋`shutdown`；重启后 boot 跑完并清账。"""
    service, ledger, cache, engine, recovery = await _setup(workspace)
    record = active_record()
    record["lastFailureDisposition"] = "shutdown"
    record["lastFailureAt"] = record["updatedAt"]
    await ledger.upsert_active_record(record)

    await recovery.run_boot()

    assert engine.poll_count == 1
    assert await ledger.read_active_records() == []
    assert cache.lookup(TASK_ID) is not None
    assert len(service.vault.list_active()) == 1
    assert len((await service.get_canvas())["nodes"]) == 2
