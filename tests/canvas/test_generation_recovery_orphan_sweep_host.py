"""P-486 周期宿主：`GenerationRecovery.tick()` 每拍回收无主占位卡。

背景：`reclaim_orphan_placeholders`（`canvas/generation_sweep.py`，P-486 已提交）自带
10min 宽限 + 四道闸 + 一次 `replace_canvas`（幂等），但宿主只有「建卡前 30s 节流」与
`POST /api/canvas/generation/reconcile`（全仓无调用方）。应用长开、用户不编辑时孤儿
占位卡没有出口——本件把**周期宿主**接到 `tick()` 末尾。

## 判据（与协调者四维口径逐条对应）

1. `tick()` 调 `reclaim_orphan_placeholders(service, read_ownership=...)`，**不传**
   `queue_is_idle`（引擎层不依赖 adapter/ComfyUI；认领+所有权+10min 已覆盖）；
2. `_stopping=True` 时整拍不跑；
3. 回收抛错只 warn，不拖垮 tick（同拍账本恢复照常）；
4. `_BarrierCanvasService` 那类 `__getattr__` 转发代理可被 duck-type 认出；
5. 空口（没有 `replace_canvas`）的替身跳过，不硬调。

测试通过 monkeypatch 模块级 `reclaim_orphan_placeholders` /
`read_generation_ownership_snapshots` / `default_generation_queue_root`，不摸真实数据目录。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest

import engines.generation_recovery as recovery_module
from canvas.generation_result_cache import GenerationResultCache
from canvas.generation_sweep import OwnershipSnapshot
from canvas.service import Canvas
from canvas.vault_store import VaultStore
from engines.generation_ledger import GenerationLedger
from engines.generation_recovery import GenerationRecovery
from tests.canvas.recovery_support import FakeRecoveryEngine, active_record

QUEUE_ROOT_SENTINEL = Path("p486-queue-root-sentinel")


class _SweepSpy:
    """假的 `reclaim_orphan_placeholders`：记账调用参数，可配置抛错。"""

    def __init__(self, *, error: Exception | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.error = error

    async def __call__(self, service: Any, **kwargs: Any) -> dict[str, Any]:
        self.calls.append({"service": service, **kwargs})
        if self.error is not None:
            raise self.error
        return {
            "reclaimedNodeIds": [],
            "removedEdgeIds": [],
            "keptInFlight": 0,
            "skipped": "no_candidate",
        }


class _ForwardingCanvasService:
    """与 `_BarrierCanvasService` 同形：显式口之外一律 `__getattr__` 转发给真服务。"""

    def __init__(self, inner: Canvas) -> None:
        self._inner = inner

    async def get_canvas(self) -> dict[str, Any]:
        return await self._inner.get_canvas()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    # 与恢复组既有夹具同一条理由：先把索引库开出来，免得「历史画布＋没有索引」被拒启闸挡住。
    VaultStore.open(tmp_path).close()
    return tmp_path


def _build_recovery(
    workspace: Path,
    *,
    canvas_service: Any = None,
) -> tuple[GenerationRecovery, Any, FakeRecoveryEngine, GenerationLedger]:
    service = (
        canvas_service
        if canvas_service is not None
        else Canvas(workspace / "canvas.json")
    )
    ledger = GenerationLedger(workspace_dir=workspace, queue_root_dir=workspace / "hub")
    cache = GenerationResultCache(workspace)
    engine = FakeRecoveryEngine(ledger=ledger, cache=cache, workspace_dir=workspace)
    recovery = GenerationRecovery(
        workspace_dir=workspace,
        ledger=ledger,
        engine=engine,
        canvas_service=service,
        cache=cache,
        output_root=workspace,
        tick_seconds=None,  # 本件只手动推拍，不让后台周期任务掺进来
    )
    return recovery, service, engine, ledger


def _patch_no_real_dirs(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """把所有权读取与队列根替换成哨兵，断言接线且不摸 `~/StardustCanvas`。"""
    seen: dict[str, Any] = {}

    async def _fake_snapshots(
        *, workspace_base_dir: Path | str, queue_root_dir: Path | str | None = None
    ) -> tuple[OwnershipSnapshot, OwnershipSnapshot]:
        seen["workspace_base_dir"] = workspace_base_dir
        seen["queue_root_dir"] = queue_root_dir
        return OwnershipSnapshot(state="absent"), OwnershipSnapshot(state="absent")

    monkeypatch.setattr(
        recovery_module, "read_generation_ownership_snapshots", _fake_snapshots
    )
    monkeypatch.setattr(
        recovery_module, "default_generation_queue_root", lambda: QUEUE_ROOT_SENTINEL
    )
    return seen


async def test_周期tick_调用无主占位卡回收_并自建所有权读取(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """一拍一次回收；read_ownership 用 workspace_dir + 默认队列根；不传 queue_is_idle。"""
    recovery, service, _engine, _ledger = _build_recovery(workspace)
    seen = _patch_no_real_dirs(monkeypatch)
    spy = _SweepSpy()
    monkeypatch.setattr(recovery_module, "reclaim_orphan_placeholders", spy)

    await recovery.tick()
    await recovery.tick()  # 重复调用：宿主只负责每拍调一次，回收器自身幂等

    assert len(spy.calls) == 2, "tick 每拍都该给回收器一次机会"
    first = spy.calls[0]
    assert first["service"] is service
    assert "queue_is_idle" not in first, "引擎层不依赖 adapter/ComfyUI（协调者已定取舍）"
    read_ownership = first["read_ownership"]
    active, queue = await read_ownership()
    assert (active.state, queue.state) == ("absent", "absent")
    assert seen["workspace_base_dir"] == workspace
    assert seen["queue_root_dir"] == QUEUE_ROOT_SENTINEL


async def test_周期tick_回收抛错只warn_账本恢复照常(
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """回收器崩了：tick 不抛，同拍账本恢复照常跑完。"""
    recovery, _service, engine, ledger = _build_recovery(workspace)
    await ledger.upsert_active_record(active_record())
    _patch_no_real_dirs(monkeypatch)
    spy = _SweepSpy(error=RuntimeError("回收器崩了（用例摆的）"))
    monkeypatch.setattr(recovery_module, "reclaim_orphan_placeholders", spy)

    with caplog.at_level(logging.WARNING, logger=recovery_module.__name__):
        await recovery.tick()  # 不许抛

    assert len(spy.calls) == 1
    assert engine.poll_count == 1, "回收抛错不许挡住同拍的账本恢复"
    assert await ledger.read_active_records() == []
    assert any("无主占位卡" in record.message for record in caplog.records), (
        "回收失败必须有 warning，不许静默"
    )


async def test_停服中_stopping时不跑回收(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recovery, _service, _engine, _ledger = _build_recovery(workspace)
    _patch_no_real_dirs(monkeypatch)
    spy = _SweepSpy()
    monkeypatch.setattr(recovery_module, "reclaim_orphan_placeholders", spy)

    recovery._stopping = True
    await recovery.tick()

    assert spy.calls == []


async def test_BarrierCanvasService型转发代理_duck_type兼容(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`__getattr__` 转发代理（跨任务物化夹具同形）必须被认出、不许当空口跳过。"""
    inner = Canvas(workspace / "canvas.json")
    proxy = _ForwardingCanvasService(inner)
    recovery, service, _engine, _ledger = _build_recovery(
        workspace, canvas_service=proxy
    )
    _patch_no_real_dirs(monkeypatch)
    spy = _SweepSpy()
    monkeypatch.setattr(recovery_module, "reclaim_orphan_placeholders", spy)

    await recovery.tick()

    assert service is proxy
    assert len(spy.calls) == 1
    assert spy.calls[0]["service"] is proxy


async def test_没有replace_canvas的空口替身_跳过回收(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """duck-type 判 `replace_canvas`：只有读口的替身不该被硬调。"""

    class _ReadOnlyService:
        workspace_dir = workspace

        async def get_canvas(self) -> dict[str, Any]:
            return {"version": 1, "mode": "freeform", "nodes": [], "edges": []}

    recovery, _service, _engine, _ledger = _build_recovery(
        workspace, canvas_service=_ReadOnlyService()
    )
    _patch_no_real_dirs(monkeypatch)
    spy = _SweepSpy()
    monkeypatch.setattr(recovery_module, "reclaim_orphan_placeholders", spy)

    await recovery.tick()

    assert spy.calls == []


async def test_周期tick_既有恢复行为不变_成功收口并清账(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """接上回收宿主后，tick 原有的账本恢复路径逐格不变（成功后清账）。"""
    recovery, _service, engine, ledger = _build_recovery(workspace)
    await ledger.upsert_active_record(active_record())
    _patch_no_real_dirs(monkeypatch)
    spy = _SweepSpy()
    monkeypatch.setattr(recovery_module, "reclaim_orphan_placeholders", spy)

    await recovery.tick()

    assert engine.poll_count == 1
    assert engine.settle_count == 1
    assert await ledger.read_active_records() == []
    assert len(spy.calls) == 1
