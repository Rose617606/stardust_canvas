"""恢复编排的周期退避：30s / 2min / 8min（字面量钉住；实现改数就红）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from canvas.generation_result_cache import GenerationResultCache
from canvas.service import Canvas
from engines.generation_ledger import GenerationLedger
from engines.generation_recovery import (
    RECOVERY_RETRY_DELAYS_MS,
    GenerationRecovery,
)
from tests.canvas.recovery_support import (
    TASK_ID,
    FakeRecoveryEngine,
    active_record,
)

# 三档退避（字面量钉住；实现改数就红）。
DELAY_FIRST_MS = 30_000
DELAY_SECOND_MS = 120_000
DELAY_MAX_MS = 480_000


class _FakeClock:
    """可推进的毫秒时钟（`GenerationRecovery(clock=...)` 的注入口）。"""

    def __init__(self, start_ms: int) -> None:
        self.value = start_ms

    def __call__(self) -> int:
        return self.value

    def advance(self, delta_ms: int) -> None:
        self.value += delta_ms


def _build_recovery(
    workspace: Path, clock: _FakeClock, *, engine_mode: str = "transport"
) -> tuple[GenerationRecovery, FakeRecoveryEngine, GenerationLedger]:
    service = Canvas(workspace / "canvas.json")
    ledger = GenerationLedger(workspace_dir=workspace, queue_root_dir=workspace / "hub")
    cache = GenerationResultCache(workspace)
    engine = FakeRecoveryEngine(
        ledger=ledger, cache=cache, workspace_dir=workspace, mode=engine_mode
    )
    recovery = GenerationRecovery(
        workspace_dir=workspace,
        ledger=ledger,
        engine=engine,
        canvas_service=service,
        cache=cache,
        output_root=workspace,
        tick_seconds=None,  # 不让后台周期任务掺进来：本件只手动一拍一拍地推
        clock=clock,
    )
    return recovery, engine, ledger


def test_退避表_三档与上限_逐格映射(tmp_path: Path) -> None:
    """`_schedule_retry` 的映射表：attempts → 下一拍延迟。"""
    expected = {
        0: DELAY_FIRST_MS,
        1: DELAY_FIRST_MS,
        2: DELAY_SECOND_MS,
        3: DELAY_MAX_MS,
        4: DELAY_MAX_MS,
        9: DELAY_MAX_MS,
    }
    # 表本身也钉一下（三档、升序、长度为 3）——防止有人"顺手"改成一档。
    assert tuple(RECOVERY_RETRY_DELAYS_MS) == (
        DELAY_FIRST_MS,
        DELAY_SECOND_MS,
        DELAY_MAX_MS,
    )
    for attempts, delay in expected.items():
        clock = _FakeClock(start_ms=1_000_000)
        recovery, _engine, _ledger = _build_recovery(tmp_path, clock)
        record: dict[str, Any] = {"attempts": attempts}
        recovery._schedule_retry("image:task", record)
        assert recovery._next_attempt_at["image:task"] == clock() + delay, (
            attempts,
            delay,
        )


async def test_周期轮_失败后30s内不重试_到点才恢复一次(tmp_path: Path) -> None:
    """`tick()` 真按退避表用：29_999ms 那一拍跳过、30_000ms 那一拍恢复。"""
    clock = _FakeClock(start_ms=1_800_000_000_000)
    recovery, engine, ledger = _build_recovery(tmp_path, clock)
    # `startedAt` 必须落在假时钟的"现在"：否则 48h 缴械判据会把这条记录直接判成
    # needs_user_action（假时钟与真实时钟差了十几年），根本走不到退避那一支。
    await ledger.upsert_active_record(active_record(started_at=clock()))

    await recovery.tick()
    assert engine.poll_count == 1, engine.calls
    assert recovery._next_attempt_at[f"image:{TASK_ID}"] == clock() + DELAY_FIRST_MS

    clock.advance(DELAY_FIRST_MS - 1)
    await recovery.tick()
    assert engine.poll_count == 1, "退避窗口内又恢复了一次（账本 attempts 未到下一档）"

    clock.advance(1)
    await recovery.tick()
    assert engine.poll_count == 2, "到点那一拍没有恢复"

    # 两次失败都没有越过缴械线：记录仍在、相位仍是可恢复的 cloud_pending。
    records = await ledger.read_active_records()
    assert len(records) == 1, records
    assert records[0]["recoveryPhase"] == "cloud_pending", records
    assert records[0]["attempts"] == 2, records
