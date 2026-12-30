"""资产事件源：写完成闸与回声闸。

watcher 归一化后的事件先经写完成闸：同一路径的 ADD/CHANGE 先按住，文件大小稳定后
才放行；随后经回声闸：识别本进程自身写入/删除产生的事件并丢弃；最后交给下游 handler。

两道闸共享同一把 RLock，延迟放行、回调投递与生产者记录在同一临界区串行。
moved 事件源端取消待发、目标端按住；目标在工作区外时按删除处理。
dispose 之后不再投递，并取消所有待发定时器。"""

from __future__ import annotations

import errno
import logging
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final, Optional

from .asset_handlers import TimerHandle, _threading_timer  # noqa: PLC2701 —— 同族，定时器只此一份
from .asset_watcher import (
    KIND_ADDED,
    KIND_DELETED,
    KIND_MODIFIED,
    KIND_MOVED,
    AssetEvent,
)
from .vault_echo import (
    EXPECTED_ADD_TTL_MS,
    EXPECTED_UNLINK_TTL_MS,
    EchoSuppression,
)
from .vault_reconcile import _now_ms_default  # noqa: PLC2701 —— 同一族，见「差异」

logger = logging.getLogger("canvas.asset_event_gate")

# ── 两个时序参数 ────────────────────────────────────────────────

# `AWAIT_WRITE_FINISH = { stabilityThreshold: 200, pollInterval: 50 }`。两个数**不是**
# 一个意思：前者是"大小多久没变才算写完"，后者是"多久去 stat 一次"。
AWAIT_WRITE_FINISH_STABILITY_THRESHOLD_MS: Final = 200
AWAIT_WRITE_FINISH_POLL_INTERVAL_MS: Final = 50


@dataclass
class _PendingWrite:
    """一条等待大小稳定的待发事件。

    event 保留首条事件的 kind；同一路径后续事件只更新 last_change_ms。
    previous_size 是上一轮轮询量到的大小，只比较 size。    """

    event: AssetEvent
    last_change_ms: int
    previous_size: int | None = None
    timer: TimerHandle | None = None


class WriteCompletionGate:
    """写完成闸：ADD/CHANGE 先按住，大小稳定后才放行。

    - 同一路径的首条事件被冻结，后续事件只更新 lastChange；
    - 放行判据是 now-lastChange >= threshold（含等号）；
    - DELETE 取消该路径待发；若取消的是 ADD，该删除也不投递。

    下游投递与轮询在同一把锁内。    """

    def __init__(
        self,
        release: Callable[[AssetEvent], None],
        *,
        # `Optional[...]` 而不是本文件别处的 `X | None`：`threading.RLock` 是**工厂函数**
        # 而不是类，`threading.RLock | None` 在 `get_type_hints` 下会炸成 TypeError（实见
        # 3.14），而全树注解遍历（`tests/test_annotation_names_resolve.py`）会把它报红。
        # 求值出来仍是 `threading.RLock | None`，对外没有差别。
        lock: Optional[threading.RLock] = None,
        stability_threshold_ms: int = AWAIT_WRITE_FINISH_STABILITY_THRESHOLD_MS,
        poll_interval_ms: int = AWAIT_WRITE_FINISH_POLL_INTERVAL_MS,
        now_ms_callable: Callable[[], int] | None = None,
        stat_callable: Callable[[str], os.stat_result] | None = None,
        timer_factory: Callable[[int, Callable[[], None]], TimerHandle] | None = None,
        ready: bool = True,
    ) -> None:
        """release 是下游投递；ready 为假时 ADD/CHANGE 不延迟。

        lock 由外部注入，让回声闸与生产者共享同一临界区；未注入时新建 RLock。        """
        self._release = release
        self._lock = lock if lock is not None else threading.RLock()
        self.stability_threshold_ms = stability_threshold_ms
        self.poll_interval_ms = poll_interval_ms
        self._now = now_ms_callable if now_ms_callable is not None else _now_ms_default
        self._stat = stat_callable if stat_callable is not None else os.stat
        self._timer_factory = timer_factory if timer_factory is not None else _threading_timer
        self._pending: dict[str, _PendingWrite] = {}
        self._ready = ready
        self._disposed = False

    # ── 出口（给用例与 2b-4 的验收看）──────────────────────────────

    def __len__(self) -> int:
        return len(self._pending)

    def pending_paths(self) -> frozenset[str]:
        """当前被按住的路径（只读视图，供用例与日志）。        """
        return frozenset(self._pending)

    @property
    def is_ready(self) -> bool:
        """ready 当前值；False 时 ADD/CHANGE 不延迟。        """
        return self._ready

    def set_ready(self, ready: bool) -> None:
        """设置 ready 标志。        """
        self._ready = bool(ready)

    def dispose(self) -> None:
        """终态：丢弃所有待发事件并取消定时器，此后不再投递。        """
        with self._lock:
            if self._disposed:
                return
            self._disposed = True
            for key in list(self._pending):
                self._cancel_pending(key)
            self._pending.clear()

    # ── 事件入口 ─────────────────────────────────────────────────

    def feed(self, event: Any) -> None:
        """一条事件进闸。

        | kind | 处置 |
        |---|---|
        | added / modified | 按住；ready 为假时直接放行 |
        | deleted | 取消待发；被取消的是 added 则整条吞掉 |
        | moved | 源端取消、目标端按住 |
        | 其余 | 原样放行 |

        非 AssetEvent 记 warning 并丢弃，不交给下游。        """
        if not isinstance(event, AssetEvent):
            logger.warning("[event-gate] not an AssetEvent, dropped before the handlers: %r", event)
            return
        with self._lock:
            if self._disposed:
                # stop 之后不再往已拆的接线里投事件。
                return
            if event.kind in (KIND_ADDED, KIND_MODIFIED):
                if not self._ready:
                    self._release(event)
                    return
                self._hold(event, key=event.posix_relative)
                return
            if event.kind == KIND_DELETED:
                self._on_unlink(event)
                return
            if event.kind == KIND_MOVED:
                self._on_moved(event)
                return
            self._release(event)

    # ── 按住与放行（`_awaitWriteFinish`）──────────────────────────

    def _hold(self, event: AssetEvent, *, key: str) -> None:
        """把事件按在 key 上；已在表中则只更新 last_change。        """
        pending = self._pending.get(key)
        if pending is not None:
            pending.last_change_ms = self._now()
            return
        self._pending[key] = _PendingWrite(event=event, last_change_ms=self._now())
        self._arm(key)

    def _arm(self, key: str) -> None:
        """为 key 排下一轮轮询。        """
        pending = self._pending.get(key)
        if pending is None:
            return
        pending.timer = self._timer_factory(self.poll_interval_ms, lambda: self._poll_once(key))

    def _poll_once(self, key: str) -> None:
        """量一次大小，稳定则先摘表再放行。

        先 stat；ENOENT 与条目消失都静默返回；大小变化才更新 last_change。        """
        with self._lock:
            if self._disposed:
                return
            pending = self._pending.get(key)
            if pending is None:
                return  # 条目已消失
            try:
                stat_result = self._stat(self._stat_target(pending.event))
            except OSError as error:
                if error.errno != errno.ENOENT:
                    # 非 ENOENT 的 stat 失败只记录；条目保留在待发表。
                    logger.warning(
                        "[event-gate] write-finish stat failed; the path stays pending: %s errno=%s msg=%s",
                        self._stat_target(pending.event),
                        error.errno if error.errno is not None else "unknown",
                        error,
                    )
                return
            size = getattr(stat_result, "st_size", None)
            now = self._now()
            if pending.previous_size is not None and size != pending.previous_size:
                pending.last_change_ms = now
            pending.previous_size = size
            if now - pending.last_change_ms >= self.stability_threshold_ms:
                del self._pending[key]
                self._release(pending.event)
                return
            self._arm(key)

    def _stat_target(self, event: AssetEvent) -> str:
        """取要量大小的路径；moved 取目标端。        """
        if event.kind == KIND_MOVED and event.dest_absolute_path is not None:
            return event.dest_absolute_path
        return event.absolute_path

    # ── 取消与两种非延迟事件 ─────────────────────────────────────

    def _cancel_pending(self, key: str) -> bool:
        """摘掉待发并取消定时器；返回被摘事件是否为 ADD。        """
        pending = self._pending.pop(key, None)
        if pending is None:
            return False
        if pending.timer is not None:
            pending.timer.cancel()
        return pending.event.kind == KIND_ADDED

    def _on_unlink(self, event: AssetEvent) -> None:
        """DELETE：取消待发；被取消的是 ADD 则整条吞掉，否则放行。        """
        if self._cancel_pending(event.posix_relative):
            logger.debug(
                "[event-gate] add-then-delete inside the stability window; neither event emitted: %s",
                event.posix_relative,
            )
            return
        self._release(event)

    def _on_moved(self, event: AssetEvent) -> None:
        """MOVED：源端取消待发，目标端按住；移出工作区按删除处理。"""
        was_pending_add = self._cancel_pending(event.posix_relative)
        if event.dest_posix_relative is None or event.dest_absolute_path is None:
            # 移出工作区按删除处理；若曾有待发 ADD，则整条吞掉。
            if was_pending_add:
                logger.debug(
                    "[event-gate] add-then-move-outside inside the stability window; "
                    "neither event emitted: %s",
                    event.posix_relative,
                )
                return
            self._release(event)
            return
        self._hold(event, key=event.dest_posix_relative)


class EchoGate:
    """回声闸：判断事件是否由本进程自身操作产生。

    ADD/DELETE 分别消费对应的回声标记；moved 两端都检查且不短路（标记消费即烧掉）；
    CHANGE 不检查回声。    """

    def __init__(self, echo: EchoSuppression) -> None:
        self.echo = echo

    def should_skip(self, event: AssetEvent) -> bool:
        """是回声则消费标记并返回 True；moved 两端都消费，任一端命中即整条丢弃。        """
        kind = event.kind
        if kind == KIND_ADDED:
            if self.echo.consume_expected_add(event.posix_relative):
                logger.debug("vault onAdd suppressed as locate echo: %s", event.posix_relative)
                return True
            return False
        if kind == KIND_DELETED:
            if self.echo.consume_expected_unlink(event.posix_relative):
                logger.debug("vault onUnlink suppressed as API echo: %s", event.posix_relative)
                return True
            return False
        if kind == KIND_MOVED:
            # ⚠️ 两边都要问，**不能** `or` 短路：短路会把另一端那个陈旧标记留着，
            # 它下一次就会去吃掉一条真正外部的事件。
            unlink_echo = self.echo.consume_expected_unlink(event.posix_relative)
            add_echo = event.dest_posix_relative is not None and self.echo.consume_expected_add(
                event.dest_posix_relative
            )
            if unlink_echo or add_echo:
                logger.debug(
                    "vault onMove suppressed as echo (unlink=%s add=%s): %s%s",
                    unlink_echo,
                    add_echo,
                    event.posix_relative,
                    "" if event.dest_posix_relative is None else f" -> {event.dest_posix_relative}",
                )
                return True
            return False
        # CHANGE 不做回声检查；只有 ADD/DELETE 会被回声闸吃掉。
        return False


class AssetEventGate:
    """两道闸与按路径去重的总入口，on_event 即 feed。

    用法：

    gate = AssetEventGate(handlers.handle_event)
    watcher = AssetWatcher(workspace_dir, on_event=gate.feed)
    watcher.stop()
    gate.dispose()

    放行可能发生在定时器线程，因此闸自己持有下游 sink，不能写成 lambda 组合。
    expect_add/expect_unlink 是生产者记录口，与闸共享同一把锁。    """

    def __init__(
        self,
        sink: Callable[[AssetEvent], None],
        *,
        echo: EchoSuppression | None = None,
        stability_threshold_ms: int = AWAIT_WRITE_FINISH_STABILITY_THRESHOLD_MS,
        poll_interval_ms: int = AWAIT_WRITE_FINISH_POLL_INTERVAL_MS,
        now_ms_callable: Callable[[], int] | None = None,
        stat_callable: Callable[[str], os.stat_result] | None = None,
        timer_factory: Callable[[int, Callable[[], None]], TimerHandle] | None = None,
        lock: Optional[threading.RLock] = None,  # 同 `WriteCompletionGate`：RLock 是工厂函数
    ) -> None:
        """echo 未给时自建；now_ms_callable 同时供写完成闸与回声表使用。        """
        self._lock = lock if lock is not None else threading.RLock()
        self._sink = sink
        self.echo = echo if echo is not None else EchoSuppression(now_ms_callable=now_ms_callable)
        self._echo_gate = EchoGate(self.echo)
        self.write_gate = WriteCompletionGate(
            self._after_write_gate,
            lock=self._lock,
            stability_threshold_ms=stability_threshold_ms,
            poll_interval_ms=poll_interval_ms,
            now_ms_callable=now_ms_callable,
            stat_callable=stat_callable,
            timer_factory=timer_factory,
        )

    # ── 事件入口 ─────────────────────────────────────────────────

    def feed(self, event: Any) -> None:
        """on_event 入口：写完成闸 → 回声闸 → 下游。        """
        self.write_gate.feed(event)

    __call__ = feed  # 让 `on_event=gate` 也能用（接线形状见类 docstring）

    def _after_write_gate(self, event: AssetEvent) -> None:
        """写完成闸放行后询问回声闸，非回声才交给下游。        """
        if self._echo_gate.should_skip(event):
            return
        self._sink(event)

    # ── 生产者的两个口（2b-4 接线用）────────────────────────────

    def expect_add(self, rel_path: str, ttl_ms: int = EXPECTED_ADD_TTL_MS) -> None:
        """记录一次“接下来的 ADD 由本进程产生”。

        生产者必须在动手前同步记录；失败路径也要消费标记，避免陈旧回声。        """
        with self._lock:
            self.echo.sweep_expired_echoes()
            self.echo.expect_add(rel_path, ttl_ms)

    def expect_unlink(self, rel_path: str, ttl_ms: int = EXPECTED_UNLINK_TTL_MS) -> None:
        """记录一次“接下来的 DELETE 由本进程删除”。

        API 写侧按 sweep → cancel pending → 动行 → expect_unlink 的顺序执行；
        取消与记录不能合并，行操作必须夹在中间。        """
        with self._lock:
            self.echo.sweep_expired_echoes()
            self.echo.expect_unlink(rel_path, ttl_ms)

    # ── 生命周期 ─────────────────────────────────────────────────

    def dispose(self) -> None:
        """终态：转给写完成闸；回声表由接线方负责清理。        """
        self.write_gate.dispose()

    def pending_paths(self) -> frozenset[str]:
        """当前被按住的路径（供用例与日志）。        """
        return self.write_gate.pending_paths()


__all__ = [
    "AWAIT_WRITE_FINISH_POLL_INTERVAL_MS",
    "AWAIT_WRITE_FINISH_STABILITY_THRESHOLD_MS",
    "AssetEventGate",
    "EchoGate",
    "WriteCompletionGate",
]
