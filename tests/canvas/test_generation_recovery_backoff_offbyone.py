"""P-165 红测：恢复退避疑似差一拍（第二次失败后应排 2min，不是 30s）。

## 现场

1. `GenerationRecovery.tick()`（`src/engines/generation_recovery.py` 的 `tick`／
   `_schedule_retry`）先读账本拿到 `record`——那一刻 `attempts` 是**上一次**失败留下的
   值（第一次失败前为 0，第一次失败后为 1）——跑完 `recover_one` 后，仍把这份
   **恢复前的旧快照**交给 `_schedule_retry(record_id, record)`；
2. `GenerationRecoveryTask.recover_guarded()`（`src/engines/generation_recovery_task.py`
   的 `recover_guarded` 第 7 步）在调引擎**之前**执行 `await self.ledger.mark_attempt(record_id)`
   ——"第二次失败"发生时，账本上的 `attempts` 已经从 1 自增到 2；
3. `_schedule_retry` 的映射是 `min(attempts - 1, len(delays) - 1)`
   ⇒ 旧快照 `attempts=1` 落回第一档 `30_000ms`。

所以 `attempts` 0→1→2 的两次连续失败，**第二次失败后仍排 30s**；按退避表
（`RECOVERY_RETRY_DELAYS_MS` ＝ 30s／2min／8min）的语义，第二次失败应对应 2min。

## 本件钉什么、不钉什么

- 钉**期望行为**：第二次失败（账本 `attempts=2`）之后，下一拍间隔 2min；
- 不钉**修法**（可以在 `recover_one` 后重读账本再排期，也可以让执行器回带最新
  attempts）——修法属于产品裁定；
- 第一次失败仍 30s（第一档）照常钉住，证明是"第二次"这一格差一拍，不是整张表错。

红线：只加测试，不改产品。
"""

from __future__ import annotations

from pathlib import Path

from tests.canvas.recovery_support import TASK_ID, active_record
from tests.canvas.test_generation_recovery_backoff import (
    DELAY_FIRST_MS,
    DELAY_SECOND_MS,
    _FakeClock,
    _build_recovery,
)

RECORD_KEY = f"image:{TASK_ID}"


async def test_第二次失败后_下一拍间隔应为2min(tmp_path: Path) -> None:
    """attempts 0→1→2：第二次失败后 `_next_attempt_at` 应是 now+2min（修复前为 30s）。"""
    clock = _FakeClock(start_ms=1_800_000_000_000)
    recovery, engine, ledger = _build_recovery(
        tmp_path, clock, engine_mode="transport"
    )
    # startedAt 必须落在假时钟的"现在"：否则 48h 缴械判据会先把记录判成
    # needs_user_action（假时钟与真实时钟差了十几年），根本走不到退避那一支。
    await ledger.upsert_active_record(active_record(started_at=clock()))

    # 第一次失败：attempts 0→1，第一档 30s（这一格是对的，作为对照）。
    await recovery.tick()
    assert engine.poll_count == 1, engine.calls
    first_gap = recovery._next_attempt_at[RECORD_KEY] - clock()
    assert first_gap == DELAY_FIRST_MS, first_gap

    clock.advance(DELAY_FIRST_MS)
    # 第二次失败：账本 attempts 1→2（`recover_guarded` 里 mark_attempt 在引擎之前）。
    await recovery.tick()
    assert engine.poll_count == 2, engine.calls
    records = await ledger.read_active_records()
    assert len(records) == 1, records
    assert records[0]["attempts"] == 2, records

    second_gap = recovery._next_attempt_at[RECORD_KEY] - clock()
    assert second_gap == DELAY_SECOND_MS, (
        "第二次失败（账本 attempts=2）后应排 2min（RECOVERY_RETRY_DELAYS_MS[1]），"
        f"实际排了 {second_gap}ms —— tick() 把恢复前读到的旧 record（attempts=1）"
        "交给了 _schedule_retry，而 mark_attempt 的自增发生在 recover_guarded 内部、"
        "没有反映到调度输入里（差一拍 / off-by-one）"
    )
