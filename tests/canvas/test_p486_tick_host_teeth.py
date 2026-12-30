"""P-486 tick 周期宿主补牙（test-only；不改生产、不改 design 测试）。

覆盖 08 认可的四个缺口：
1. 30s 周期：`DEFAULT_TICK_SECONDS == 30.0`，`_periodic_loop` 每 30s 推一拍；
   `tick_seconds=None` 不建周期任务。
2. 真实 `_BarrierCanvasService`：复用
   `test_generation_recovery_cross_task_materialize.py` 的 `__getattr__` 转发夹具，
   不用同形副本。
3. 连续 tick 幂等：真 `Canvas`＋真 `reclaim_orphan_placeholders`；第一拍
   删 25 分钟孤儿卡且恰一次 `replace_canvas`，第二拍零落盘、零异常。
4. 顺序与错误边界：账本恢复先于 sweep；sweep 抛错后下一拍重试；tick 入口检查后置
   `_stopping` 时 sweep 内层守卫跳过；`CancelledError` 透传。

Why 用真 `_BarrierCanvasService` 而不是再写一个同形类：鸭子类型判据的输入就是
“`__getattr__` 会把 `replace_canvas` 转发出来”；复制品一旦形状漂移，测试会替
生产撒谎。Why 用真 `reclaim_orphan_placeholders`：纯函数测试已覆盖回收逻辑，
这里要钉的是宿主到回收器的接缝（每拍一次、重复调用不重复落盘）。
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

import engines.generation_recovery as recovery_module
from canvas.generation_result_cache import GenerationResultCache
from canvas.service import Canvas
from canvas.vault_store import VaultStore
from engines.generation_ledger import GenerationLedger
from engines.generation_recovery import (
    DEFAULT_TICK_SECONDS,
    GenerationRecovery,
)
from engines.generation_recovery_task import OUTCOME_SKIPPED
from tests.canvas.recovery_support import active_record

from test_generation_recovery_cross_task_materialize import _BarrierCanvasService
from test_generation_recovery_orphan_sweep_host import (
    _SweepSpy,
    _build_recovery,
    _patch_no_real_dirs,
)


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    # 与恢复组既有夹具同一条理由：先开索引库，避开「历史画布＋没有索引」拒启闸。
    VaultStore.open(tmp_path).close()
    return tmp_path


class _NoopReadBarrier:
    """真实 `_BarrierCanvasService` 的屏障替身：本组不模拟物化并发。"""

    async def wait_after_read(self) -> None:
        return None


class _SequenceSweepSpy:
    """按顺序决定每拍是否抛错；用于「抛错后下一拍重试」。"""

    def __init__(self, errors: list[Exception | None]) -> None:
        self.calls: list[dict[str, Any]] = []
        self._errors = errors

    async def __call__(self, service: Any, **kwargs: Any) -> dict[str, Any]:
        index = len(self.calls)
        self.calls.append({"service": service, **kwargs})
        error = self._errors[index] if index < len(self._errors) else None
        if error is not None:
            raise error
        return {
            "reclaimedNodeIds": [],
            "removedEdgeIds": [],
            "keptInFlight": 0,
            "skipped": "no_candidate",
        }


def _old_placeholder(node_id: str = "ph-tick") -> dict[str, Any]:
    started_at = datetime.now(timezone.utc) - timedelta(minutes=25)
    iso = started_at.isoformat().replace("+00:00", "Z")
    return {
        "id": node_id,
        "type": "placeholder",
        "positions": {"workflow": {"x": 0.0, "y": 0.0}},
        "data": {
            "model": "Text Edit",
            "status": "generating",
            "mediaType": "image",
            "createdAt": iso,
            "generationStartedAt": iso,
        },
    }


# ── 1. 30s 周期 ──────────────────────────────────────────────────────


async def test_默认30秒_周期循环每30秒推一拍_取消向上抛(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recovery, _service, _engine, _ledger = _build_recovery(workspace)
    recovery.tick_seconds = 30.0
    sleeps: list[float] = []
    ticks: list[int] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) == 2:
            raise asyncio.CancelledError

    async def fake_tick() -> None:
        ticks.append(1)

    monkeypatch.setattr(recovery_module.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(recovery, "tick", fake_tick)

    assert DEFAULT_TICK_SECONDS == 30.0
    with pytest.raises(asyncio.CancelledError):
        await recovery._periodic_loop()

    assert sleeps == [30.0, 30.0], "每次唤醒都必须等满 30s"
    assert ticks == [1], "第一次睡醒后先推一拍，第二次睡醒前被取消"


async def test_tick_seconds为None_不创建周期任务(
    workspace: Path,
) -> None:
    recovery, _service, _engine, _ledger = _build_recovery(workspace)
    assert recovery.tick_seconds is None

    await recovery.start()
    try:
        assert recovery._periodic_task is None, "关闭周期时只允许 boot 任务"
    finally:
        await recovery.stop()


async def test_start连续调用两次_不重复创建boot与周期任务(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """6b：`start()` 的 `_started` 早退删掉时，第二次调用会覆盖两个任务句柄。"""
    recovery, _service, _engine, _ledger = _build_recovery(workspace)
    recovery.tick_seconds = 30.0
    boot_calls: list[int] = []

    async def fake_boot() -> None:
        boot_calls.append(1)

    async def fake_periodic() -> None:
        await asyncio.sleep(3600)

    monkeypatch.setattr(recovery, "_run_boot_logged", fake_boot)
    monkeypatch.setattr(recovery, "_periodic_loop", fake_periodic)

    await recovery.start()
    first_boot_task = recovery._boot_task
    first_periodic_task = recovery._periodic_task
    assert first_boot_task is not None
    assert first_periodic_task is not None

    await recovery.start()
    assert recovery._boot_task is first_boot_task, "第二次 start 必须幂等，不得换掉 boot 任务"
    assert recovery._periodic_task is first_periodic_task, (
        "第二次 start 必须幂等，不得创建第二个周期任务"
    )
    await asyncio.sleep(0)  # 让 fake_boot 任务真正跑起来；只验任务数，不等真实轮询
    assert len(boot_calls) == 1, "boot 只允许跑一次"
    await recovery.stop()


# ── 2. 真实 _BarrierCanvasService ────────────────────────────────────


async def test_真实BarrierCanvasService_转发代理被宿主认出(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inner = Canvas(workspace / "canvas.json")
    proxy = _BarrierCanvasService(inner, _NoopReadBarrier())
    recovery, service, _engine, _ledger = _build_recovery(
        workspace, canvas_service=proxy
    )
    _patch_no_real_dirs(monkeypatch)
    spy = _SweepSpy()
    monkeypatch.setattr(recovery_module, "reclaim_orphan_placeholders", spy)

    await recovery.tick()

    assert service is proxy
    assert len(spy.calls) == 1, "真实转发代理不能被 duck-type 判成空口"
    assert spy.calls[0]["service"] is proxy


# ── 3. 连续 tick 幂等：真实 Canvas＋真实回收器 ────────────────


async def test_连续tick_真实回收_第一拍恰一次落盘_第二拍零落盘(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = Canvas(workspace / "canvas.json")
    await service.replace_canvas(
        canvas={
            "version": 1,
            "mode": "workflow",
            "nodes": [_old_placeholder()],
            "edges": [],
        },
        source="internal",
    )
    writes: list[dict[str, Any]] = []
    original_replace_canvas = service.replace_canvas

    async def counted_replace_canvas(*args: Any, **kwargs: Any) -> Any:
        writes.append(dict(kwargs))
        return await original_replace_canvas(*args, **kwargs)

    monkeypatch.setattr(service, "replace_canvas", counted_replace_canvas)
    recovery, _service, _engine, _ledger = _build_recovery(
        workspace, canvas_service=service
    )
    _patch_no_real_dirs(monkeypatch)

    await recovery.tick()
    assert len(writes) == 1, "第一拍必须恰落盘一次"
    intent = writes[0]["system_mutation_intent"]
    assert intent is not None
    assert intent["reason"] == "placeholder-cleanup"
    assert intent["removedNodeIds"] == ["ph-tick"]
    canvas_after_first = await service.get_canvas()
    assert canvas_after_first["nodes"] == [], "25 分钟无主占位卡必须被移除"

    await recovery.tick()
    assert len(writes) == 1, "第二拍没有候选，必须零落盘"
    assert (await service.get_canvas())["nodes"] == [], "幂等：画布不回声"


# ── 4. 顺序与错误边界 ────────────────────────────────────────────────


async def test_账本恢复先于sweep(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recovery, _service, _engine, ledger = _build_recovery(workspace)
    await ledger.upsert_active_record(active_record())
    events: list[str] = []

    async def fake_recover_one(record: dict[str, Any]) -> str:
        events.append("recover")
        return OUTCOME_SKIPPED

    class _EventSweep:
        async def __call__(self, service: Any, **kwargs: Any) -> dict[str, Any]:
            events.append("sweep")
            return {
                "reclaimedNodeIds": [],
                "removedEdgeIds": [],
                "keptInFlight": 0,
                "skipped": "no_candidate",
            }

    monkeypatch.setattr(recovery, "recover_one", fake_recover_one)
    monkeypatch.setattr(recovery_module, "reclaim_orphan_placeholders", _EventSweep())

    await recovery.tick()

    assert events == ["recover", "sweep"], "tick 末尾才 sweep，账本恢复先跑"


async def test_sweep抛错后下一拍重试_且不拖tick(
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    recovery, _service, _engine, _ledger = _build_recovery(workspace)
    spy = _SequenceSweepSpy([RuntimeError("sweep 崩了（用例摆的）"), None])
    monkeypatch.setattr(recovery_module, "reclaim_orphan_placeholders", spy)

    with caplog.at_level(logging.WARNING, logger=recovery_module.__name__):
        await recovery.tick()  # 不许抛
    assert len(spy.calls) == 1
    assert any("无主占位卡" in record.message for record in caplog.records)

    await recovery.tick()  # 下一拍照常再试
    assert len(spy.calls) == 2, "异常只跳这一拍，不许从此停摆"


async def test_tick入口后置stopping_sweep内层守卫仍跳过(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recovery, _service, _engine, _ledger = _build_recovery(workspace)
    spy = _SweepSpy()
    monkeypatch.setattr(recovery_module, "reclaim_orphan_placeholders", spy)

    async def read_active_records() -> list[dict[str, Any]]:
        # 模拟「tick 入口检查之后、sweep 之前」进入停服。
        recovery._stopping = True
        return []

    monkeypatch.setattr(recovery.ledger, "read_active_records", read_active_records)
    try:
        await recovery.tick()
    finally:
        recovery._stopping = False

    assert spy.calls == [], "内层 _stopping 守卫必须再挡一次"


async def test_sweep的CancelledError透传(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recovery, _service, _engine, _ledger = _build_recovery(workspace)
    spy = _SweepSpy(error=asyncio.CancelledError())
    monkeypatch.setattr(recovery_module, "reclaim_orphan_placeholders", spy)

    with pytest.raises(asyncio.CancelledError):
        await recovery.tick()
