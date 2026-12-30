"""账本恢复侧的三个写口（对位  `markAttempt`、
`updateRecoveryState`、回执重建的单条 `upsert`）。

三者都要过**读侧**判据再落盘：相位/判词写错一个字，读侧整份快照变 unknown，
孤儿清扫就会整片停摆（`generation_sweep.py` 的 `is_active_ownership_record`）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engines.generation_ledger import (
    GenerationLedger,
    GenerationLedgerError,
)
from tests.canvas.recovery_support import active_record


@pytest.fixture
def ledger(tmp_path: Path) -> GenerationLedger:
    return GenerationLedger(workspace_dir=tmp_path, queue_root_dir=tmp_path / "hub")


def _records(ledger: GenerationLedger) -> list[dict]:
    payload = json.loads(ledger.active_path.read_text(encoding="utf-8"))
    return list(payload["records"])


async def test_mark_attempt_自增且落盘_找不到只回None(ledger: GenerationLedger) -> None:
    await ledger.upsert_active_record(active_record(attempts=2))

    updated = await ledger.mark_attempt("image:task-recovery-1")

    assert updated is not None
    assert updated["attempts"] == 3
    assert _records(ledger)[0]["attempts"] == 3
    assert await ledger.mark_attempt("image:no-such-task") is None


async def test_mark_recovery_state_写相位与判词_needs_user_action不被物化相位盖掉(
    ledger: GenerationLedger,
) -> None:
    await ledger.upsert_active_record(active_record())
    record_id = "image:task-recovery-1"

    updated = await ledger.mark_recovery_state(
        record_id,
        recovery_phase="cloud_pending",
        failure_disposition="cloud_transient",
        error_code="wait-lost-track",
    )
    assert updated is not None
    assert updated["recoveryPhase"] == "cloud_pending"
    assert updated["lastFailureDisposition"] == "cloud_transient"
    assert updated["lastErrorCode"] == "wait-lost-track"

    await ledger.mark_recovery_state(record_id, recovery_phase="needs_user_action")
    downgraded = await ledger.mark_recovery_state(
        record_id, recovery_phase="local_materialization_pending"
    )
    # 本仓那一行：已是 needs_user_action 的记录不许被物化相位打回去。
    assert downgraded is not None
    assert downgraded["recoveryPhase"] == "needs_user_action"


async def test_upsert_active_record_只写在途那份_队列不落票(ledger: GenerationLedger) -> None:
    await ledger.upsert_active_record(active_record())

    assert len(await ledger.read_active_records()) == 1
    assert await ledger.read_queue_records() == []


async def test_upsert_active_record_不合读侧判据就拒写(ledger: GenerationLedger) -> None:
    bad = active_record()
    bad["taskId"] = ""

    with pytest.raises(GenerationLedgerError):
        await ledger.upsert_active_record(bad)

    assert await ledger.read_active_records() == []
