"""恢复编排（G-02 4-A）：启动 / 周期两触发 + 起停、去重、退避；单条执行在
`generation_recovery_task.py`。

把账本里在途的记录捞回来、按 taskId 查询云端（不重提交）、下载、回填、清账。
冷加载那一层在 `canvas/generation_sweep.py`；回执重建在
`generation_receipt_recovery.py`。

本文件只持**调度状态**：in_flight、每 task 锁、退避表、boot/periodic 任务、stopping。
公共 API 仍是 `GenerationRecovery`（构造签名/方法名不变），调用点无感。
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Mapping, MutableSet, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from canvas.generation_sweep import (
    OwnershipSnapshot,
    default_generation_queue_root,
    is_active_ownership_record,
    read_generation_ownership_snapshots,
    reclaim_orphan_placeholders,
)
from engines.generation_ledger import (
    RECOVERY_PHASE_NEEDS_USER_ACTION,
    GenerationLedger,
)
from engines.generation_recovery_task import (
    OUTCOME_RECOVERABLE,
    OUTCOME_SKIPPED,
    GenerationRecoveryTask,
)
from engines.generation_shutdown import detect_and_clear_unclean_marker, reset_shutdown_request

logger = logging.getLogger(__name__)

MAX_RECOVERIES_PER_BOOT: Final = 20
RECOVERY_RETRY_DELAYS_MS: Final = (30_000, 120_000, 480_000)
DEFAULT_TICK_SECONDS: Final = 30.0
RECOVERY_MEDIA_TYPES: Final = ("image", "video", "audio")


class GenerationRecovery:
    """恢复编排调度器：三触发共用 `recover_one`；只碰账本/回执/画布，不重提交云端任务。"""

    def __init__(
        self,
        *,
        workspace_dir: Path | str,
        ledger: GenerationLedger,
        engine: Any,
        canvas_service: Any,
        cache: Any = None,
        materializer: Any = None,
        output_root: Path | str | None = None,
        tick_seconds: float | None = DEFAULT_TICK_SECONDS,
        boot_limit: int = MAX_RECOVERIES_PER_BOOT,
        clock: Any = None,
    ) -> None:
        self.workspace_dir = Path(workspace_dir)
        self.ledger = ledger
        self.engine = engine
        self.canvas_service = canvas_service
        self.cache = cache
        self.materializer = materializer
        self.output_root = Path(output_root) if output_root is not None else Path(workspace_dir)
        self.tick_seconds = tick_seconds
        self.boot_limit = boot_limit
        self._now_ms = clock if clock is not None else _now_ms
        self._in_flight: MutableSet[str] = set()
        self._task_locks: dict[str, asyncio.Lock] = {}
        self._next_attempt_at: dict[str, int] = {}
        self._boot_task: asyncio.Task[Any] | None = None
        self._periodic_task: asyncio.Task[Any] | None = None
        self._started = False
        self._stopping = False
        self._task = GenerationRecoveryTask(
            workspace_dir=workspace_dir,
            ledger=ledger,
            engine=engine,
            canvas_service=canvas_service,
            cache=cache,
            materializer=materializer,
            output_root=self.output_root,
            clock=clock,
        )

    @property
    def is_running(self) -> bool:
        return self._started

    async def start(self) -> None:
        """后台跑 boot（不挡启动），再起周期 tick。"""
        if self._started:
            return
        self._started = True
        self._stopping = False
        reset_shutdown_request()  # 进程/应用启动：关停请求复位
        self._boot_task = asyncio.create_task(self._run_boot_logged())
        if self.tick_seconds is not None:
            self._periodic_task = asyncio.create_task(self._periodic_loop())

    async def stop(self) -> None:
        """停恢复：取消 boot/周期（在飞那一笔不 settle，记录保持原相位）并等它们退出。"""
        if not self._started:
            return
        self._started = False
        self._stopping = True
        tasks = [task for task in (self._boot_task, self._periodic_task) if task is not None]
        self._boot_task = self._periodic_task = None
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._stopping = False

    async def _run_boot_logged(self) -> None:
        try:
            await self.run_boot()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 —— 启动恢复崩了不许把 app 带下去
            logger.exception("恢复编排启动轮崩了（记录留账本，下一轮/重启再试）")

    async def _periodic_loop(self) -> None:
        assert self.tick_seconds is not None
        while True:
            await asyncio.sleep(self.tick_seconds)
            if self._stopping:
                return
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 —— 一轮崩了下一轮照跑
                logger.exception("恢复编排周期轮崩了（这一轮跳过）")

    async def run_boot(self) -> None:
        """启动轮：探测未净关停 → 清僵尸队列票 → 取前 N 条可恢复记录逐条恢复。"""
        batch = _plan_boot(
            await self.ledger.read_active_records(), limit=self.boot_limit
        )
        self._report_unclean_shutdown(batch.records)
        await self._prune_queue_on_boot()
        if not batch.candidates:
            return
        logger.warning(
            "恢复编排启动轮：在途记录 %d 条，本轮恢复 %d 条",
            len(batch.recoverable),
            len(batch.candidates),
        )
        await asyncio.gather(
            *(self.recover_one(record) for record in batch.candidates),
            return_exceptions=True,
        )

    def _report_unclean_shutdown(
        self, records: Sequence[Mapping[str, Any]]
    ) -> None:
        """标记文件只喂日志：有记录且没有干净退出标记 ⇒ 留一条 unclean 痕迹。"""
        if detect_and_clear_unclean_marker(
            self.workspace_dir, has_records=bool(records)
        ):
            logger.warning(
                "[active-generations] unclean_shutdown_detected — 上次网关没写关停标记，"
                "而在途账本里还有 %d 条记录；可能是在途崩溃",
                len(records),
            )

    async def _prune_queue_on_boot(self) -> None:
        """启动时清一次僵尸队列票；失败只留痕，不挡恢复。"""
        try:
            await self.ledger.prune_stale_queue_records(dry_run=False)
        except Exception:  # noqa: BLE001 —— 清僵尸票失败不挡恢复
            logger.warning("启动清僵尸队列票失败（不影响恢复）", exc_info=True)

    async def tick(self) -> None:
        """周期轮：扫账本、按 attempts 退避恢复；末拍回收无主占位卡（P-486）。

        账本侧：每记录按 attempts 退避（30s/2min/8min；记录在案）。
        """
        if self._stopping:
            return
        now = self._now_ms()
        for record in await self.ledger.read_active_records():
            if not _is_recoverable_record(record):
                continue
            record_id = str(record.get("id"))
            if record.get("recoveryPhase") == RECOVERY_PHASE_NEEDS_USER_ACTION:
                continue
            next_at = self._next_attempt_at.get(record_id)
            if next_at is not None and now < next_at:
                continue
            try:
                outcome = await self.recover_one(record)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 —— 单条崩了不影响其他记录
                logger.exception("周期恢复单条崩了（record=%s）", record_id)
                outcome = OUTCOME_RECOVERABLE
            if outcome == OUTCOME_RECOVERABLE:
                # Why：attempts 的自增发生在执行器里面（`recover_guarded` 在调引擎前
                # `mark_attempt`），而 tick 手里这份 record 是**恢复前**的旧快照。拿旧
                # attempts 排下一档会让整张退避表晚一拍（第二次失败仍排 30s 而不是
                # 2min）——所以排期前重读账本，用自增后的 attempts。重读不到（记录已
                # 被清/账本读不出）就退回旧快照：那只会让退避更保守，不会插队提前。
                latest = await self._task.record_by_id(record_id)
                self._schedule_retry(record_id, latest if latest is not None else record)
            else:
                self._next_attempt_at.pop(record_id, None)
        # P-486 周期挂点：每拍末尾顺手回收无主占位卡（回收器自带 10min 宽限/四闸/幂等）。
        await self._sweep_orphan_placeholders()

    async def _sweep_orphan_placeholders(self) -> None:
        """周期回收无主占位卡（P-486）：只做周期接线，回收逻辑全在 `generation_sweep`。

        Why 不传 `queue_is_idle`：引擎层不依赖 adapter/ComfyUI；本进程认领（四闸之一）
        加所有权快照与 10min 宽限，已覆盖单工作区单进程网关的残余风险（P-486 已记录）。
        Why duck-type 判 `replace_canvas`：恢复组夹具 `_BarrierCanvasService` 经
        `__getattr__` 转发，属性存在即可；只有读口的替身没有这个口，跳过而不是硬调。
        """
        if self._stopping:
            return
        service = self.canvas_service
        if getattr(service, "replace_canvas", None) is None:
            return

        async def read_ownership() -> tuple[OwnershipSnapshot, OwnershipSnapshot]:
            return await read_generation_ownership_snapshots(
                workspace_base_dir=self.workspace_dir,
                queue_root_dir=default_generation_queue_root(),
            )

        try:
            await reclaim_orphan_placeholders(service, read_ownership=read_ownership)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 —— 回收是旁路：崩了记一笔，下一拍再试
            logger.warning("周期回收无主占位卡失败（下一拍再试）", exc_info=True)

    def _schedule_retry(self, record_id: str, record: Mapping[str, Any]) -> None:
        attempts = record.get("attempts")
        attempt_number = attempts if isinstance(attempts, int) and attempts > 0 else 1
        index = min(attempt_number - 1, len(RECOVERY_RETRY_DELAYS_MS) - 1)
        self._next_attempt_at[record_id] = self._now_ms() + RECOVERY_RETRY_DELAYS_MS[index]

    async def recover_one(self, record: Mapping[str, Any]) -> str:
        """一条在途记录：去重/加锁/幂等检查后交给执行器（守卫在那一侧）。"""
        if not _is_recoverable_record(record):
            return OUTCOME_SKIPPED
        key = f"{record['mediaType']}:{record['taskId']}"
        if key in self._in_flight:
            return OUTCOME_SKIPPED
        lock = self._task_locks.setdefault(key, asyncio.Lock())
        async with lock:
            if key in self._in_flight or self._stopping:
                return OUTCOME_SKIPPED
            self._in_flight.add(key)
            try:
                # 幂等：调用方手里的 record 可能已经过时（上一轮跑完/被别人清掉）。
                current = await self._task.record_by_id(str(record.get("id")))
                if current is None:
                    return OUTCOME_SKIPPED
                return await self._task.recover_guarded(current)
            finally:
                self._in_flight.discard(key)


@dataclass(frozen=True)
class _BootBatch:
    """启动轮一次读盘的结果：原始记录、可恢复子集、限量候选。"""

    records: Sequence[Mapping[str, Any]]
    recoverable: Sequence[Mapping[str, Any]]
    candidates: Sequence[Mapping[str, Any]]


def _plan_boot(
    records: Sequence[Mapping[str, Any]], *, limit: int
) -> _BootBatch:
    """按账本判据筛出可恢复记录，并截到本轮启动上限。"""
    recoverable = [record for record in records if _is_recoverable_record(record)]
    return _BootBatch(
        records=records,
        recoverable=recoverable,
        candidates=recoverable[:limit],
    )


def _now_ms() -> int:
    return int(time.time() * 1000)


def _is_recoverable_record(value: Any) -> bool:
    return (
        isinstance(value, Mapping)
        and value.get("mediaType") in RECOVERY_MEDIA_TYPES
        and is_active_ownership_record(dict(value))
    )
