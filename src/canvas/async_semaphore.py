"""异步信号量：限流＋有界排队（本仓共用零件）。

**为什么单开一个模块，而不是塞进缩略图服务里**：这一族作业门有多处共用——
ffmpeg 作业门、ffprobe 作业门、缩略图作业门，音频 peaks 也走同一道缩略图作业门。
媒体 2/3/4 三条路由都要它，所以它是**共用零件**，不是某个服务的私有实现。

## 能力与本模块行为

| 能力 | 本模块行为 |
|---|---|
| 快路：`active_count < limit` | 不排队，立即拿到放行函数 |
| 队满（`waiters` 达到 `max_queue`） | 抛 `AsyncSemaphoreQueueFullError` → 上层 503 |
| 排队＋超时到点 | 抛 `AsyncSemaphoreAcquireTimeoutError` → 上层 503 |
| abort（已 abort 立即拒；排队中被 abort → 撤出队伍并拒） | 抛 `AsyncSemaphoreAcquireAbortedError` |
| `createRelease()` 幂等 | 重复放行不重复腾位 |
| `releaseNext()` 先交给队首、没人等才减 `active_count` | 队列不会丢唤醒（见下 Why） |
| `snapshot()` 五个计数 | 只进日志，不进响应体 |

## 三处实现取舍

1. **`signal` → `asyncio.Event` 的语义对齐**：Python 侧没有与 `AbortSignal`
   对应的类型；`asyncio.Event` 既能表达"已经置位"，又能让排队者等待置位，
   所以拿它把语义对齐到"已经 abort → 立即拒"与"排队中被 abort → 撤出队伍并拒"两条。
   缩略图服务**不用**这一格（那条路不传 abort 事件）；它在这里是因为媒体 2/3
   的视频流/转码要用。
2. **`timer.unref` 没有对应物**：Python 的 `loop.call_later` 句柄不阻止事件循环退出
   （测试里显式 `cancel()` 清理），这一格的差别只在"进程退出时机"，不在行为，
   所以这里不需要 unref 的等价物。
3. **整数校验 → 显式挡 `bool`**：Python 的 `bool` 是 `int` 的子类，
   `AsyncSemaphore(True)` 会被悄悄当 1 用，配置写错了也查不出来；
   这里显式把 `bool` 挡掉——校验要么响亮，要么别写。
"""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Final

# 缺省信号量名；调用方可在构造时覆盖。
DEFAULT_SEMAPHORE_NAME: Final = "AsyncSemaphore"

# 无限队伍的哨兵：`None` 表示"不限队伍长度"。
# Python 的整数没有无穷值，所以用 `None` 承载这一档，`snapshot()` 也原样回 `None`。
UNBOUNDED_QUEUE: Final = None

_QUEUE_FULL_TEMPLATE: Final = "{name} queue is full ({max_queue})"
_ACQUIRE_TIMEOUT_TEMPLATE: Final = "{name} acquire timed out after {timeout_ms}ms"
_ACQUIRE_ABORTED_TEMPLATE: Final = "{name} acquire aborted"

_INVALID_LIMIT_TEMPLATE: Final = (
    "AsyncSemaphore limit must be a positive integer, got {limit}"
)
_INVALID_MAX_QUEUE_TEMPLATE: Final = (
    "AsyncSemaphore maxQueue must be a non-negative integer, got {max_queue}"
)
_INVALID_ACQUIRE_TIMEOUT_TEMPLATE: Final = (
    "AsyncSemaphore acquireTimeoutMs must be a positive number, got {timeout_ms}"
)


class AsyncSemaphoreError(Exception):
    """三个拒绝异常的基类——本仓为调用方统一接住而设。"""

    def __init__(self, message: str, *, name: str) -> None:
        super().__init__(message)
        # 信号量名保留在属性上：上层（缩略图 503）要把异常消息原样发出去，
        # 用不着这个属性，但日志与测试要。
        self.name = name


class AsyncSemaphoreQueueFullError(AsyncSemaphoreError):
    """队列已满时抛出；消息形如 `<name> queue is full (<max_queue>)`。"""


class AsyncSemaphoreAcquireTimeoutError(AsyncSemaphoreError):
    """排队超时到点时抛出；消息形如 `<name> acquire timed out after <timeout_ms>ms`。"""


class AsyncSemaphoreAcquireAbortedError(AsyncSemaphoreError):
    """等待被 abort 时抛出；消息形如 `<name> acquire aborted`。"""


@dataclass(frozen=True)
class AsyncSemaphoreSnapshot:
    """`snapshot()` 的返回形状；字段名为本仓蛇形命名。"""

    limit: int
    max_queue: int | None
    active_count: int
    queued_count: int
    rejected_count: int
    timed_out_count: int
    aborted_count: int


@dataclass
class _Waiter:
    """排队中的一个等待者。

    Why 用可变 dataclass 而不是元组：清理时要把 `timer` / `abort_task`
    原地清掉，不可变结构做不到。
    """

    future: asyncio.Future[Callable[[], None]]
    timer: asyncio.TimerHandle | None = None
    abort_task: asyncio.Task[None] | None = None


def _is_integer(value: Any) -> bool:
    """整数判定：`bool` 不算整数（见模块 docstring 第 3 条）。"""
    return isinstance(value, int) and not isinstance(value, bool)


class AsyncSemaphore:
    """限流＋有界排队。

    Why 不用 `asyncio.Semaphore`：本模块要区分三种拒绝
    （队伍满 / 等超时 / 被取消）**各自要带自己的句子**，上层靠它决定回什么
    （缩略图那三条全归 503 + `Retry-After`）。`asyncio.Semaphore` 没有"队伍满"
    这一格——它是无界的，作业堆积时只会一路等下去，就把 503 那格吞掉了。
    """

    def __init__(
        self,
        limit: int,
        *,
        max_queue: int | None = UNBOUNDED_QUEUE,
        acquire_timeout_ms: int | None = None,
        name: str = DEFAULT_SEMAPHORE_NAME,
    ) -> None:
        # 构造参数逐条校验。**响亮地抛**，不静默取默认值：
        # 一个把 limit 配成 0 的部署，如果被悄悄改成 1，就永远查不出配置写错了。
        limit_is_valid = _is_integer(limit) and not (limit < 1)
        if not limit_is_valid:
            raise ValueError(_INVALID_LIMIT_TEMPLATE.format(limit=limit))
        max_queue_is_valid = max_queue is UNBOUNDED_QUEUE or (
            _is_integer(max_queue) and not (max_queue < 0)
        )
        if not max_queue_is_valid:
            raise ValueError(_INVALID_MAX_QUEUE_TEMPLATE.format(max_queue=max_queue))
        timeout_is_valid = acquire_timeout_ms is None or (
            not isinstance(acquire_timeout_ms, bool)
            and isinstance(acquire_timeout_ms, (int, float))
            and not (acquire_timeout_ms <= 0)
        )
        if not timeout_is_valid:
            raise ValueError(
                _INVALID_ACQUIRE_TIMEOUT_TEMPLATE.format(timeout_ms=acquire_timeout_ms)
            )

        self.limit = limit
        self.max_queue = max_queue
        self.acquire_timeout_ms = acquire_timeout_ms
        self.name = name
        self.active_count = 0
        self.rejected_count = 0
        self.timed_out_count = 0
        self.aborted_count = 0
        self._waiters: deque[_Waiter] = deque()

    async def acquire(
        self,
        *,
        timeout_ms: int | None = None,
        abort_event: asyncio.Event | None = None,
    ) -> Callable[[], None]:
        """拿一个位置；回放行函数。三个拒绝出口见模块 docstring。

        `timeout_ms` 有两档语义：给了值就按它超时；缺省则回落到构造时的
        `acquire_timeout_ms`，两者都缺省 → 永不超时。
        """
        abort_requested = abort_event is not None and abort_event.is_set()
        if abort_requested:
            self.aborted_count += 1
            raise AsyncSemaphoreAcquireAbortedError(
                _ACQUIRE_ABORTED_TEMPLATE.format(name=self.name), name=self.name
            )

        if self.active_count < self.limit:
            self.active_count += 1
            return self._create_release()

        queue_capacity = self.max_queue
        if queue_capacity is not UNBOUNDED_QUEUE and len(self._waiters) >= queue_capacity:
            self.rejected_count += 1
            raise AsyncSemaphoreQueueFullError(
                _QUEUE_FULL_TEMPLATE.format(name=self.name, max_queue=queue_capacity),
                name=self.name,
            )

        call_timeout = timeout_ms if timeout_ms is not None else self.acquire_timeout_ms
        loop = asyncio.get_running_loop()
        waiter = _Waiter(future=loop.create_future())
        if call_timeout is not None:
            waiter.timer = loop.call_later(
                call_timeout / 1000,
                self._timeout_waiter,
                waiter,
                call_timeout,
            )
        if abort_event is not None:
            waiter.abort_task = loop.create_task(self._watch_abort(waiter, abort_event))
        self._waiters.append(waiter)
        try:
            return await waiter.future
        except BaseException:
            # Why 这里兜一层：`await` 被外层取消（或 future 被置异常）时，
            # 队伍里那一格必须撤掉。少了它，一次取消就永久吃掉一个位置。
            # abort 这一格是本仓补的：取消走 `asyncio.Event`，排队者收到置位后
            # 撤出队伍并拒绝。
            self._remove_waiter(waiter)
            raise

    async def run(
        self,
        task: Callable[[], Awaitable[Any]],
        *,
        timeout_ms: int | None = None,
        abort_event: asyncio.Event | None = None,
    ) -> Any:
        """`run(task)`：拿位 → 跑 → **finally 放行**。"""
        release = await self.acquire(timeout_ms=timeout_ms, abort_event=abort_event)
        try:
            return await task()
        finally:
            release()

    def snapshot(self) -> AsyncSemaphoreSnapshot:
        waiters = self._waiters
        return AsyncSemaphoreSnapshot(
            limit=self.limit,
            max_queue=self.max_queue,
            active_count=self.active_count,
            queued_count=len(waiters),
            rejected_count=self.rejected_count,
            timed_out_count=self.timed_out_count,
            aborted_count=self.aborted_count,
        )

    # ── 内部 ────────────────────────────────────────────────────────

    def _create_release(self) -> Callable[[], None]:
        """幂等放行：重复调用静默无害。"""
        already_released = False

        def release() -> None:
            nonlocal already_released
            if already_released:
                return
            already_released = True
            self._release_next()

        return release

    def _release_next(self) -> None:
        """把位置交给队首；没人等才减计数。

        Why 先给队首而不是先减再唤醒：减到 0 再唤醒会出现一个"瞬时超发"窗口
        （计数已归零、队首还没拿到放行函数），第二个请求能在窗口里从快路挤进来，
        于是 `limit` 被突破。先交队首就没有这个窗口。
        """
        while True:
            if not self._waiters:
                self.active_count = max(0, self.active_count - 1)
                return
            waiter = self._waiters.popleft()
            if waiter.future.done():
                # 超时/取消时 future 已定，但 waiter 可能还在队里（竞态窗口）。
                # 跳过它继续找下一个，否则位置就丢在这一格上了。
                self._cleanup_waiter(waiter)
                continue
            self._cleanup_waiter(waiter)
            waiter.future.set_result(self._create_release())
            return

    def _remove_waiter(self, waiter: _Waiter) -> None:
        try:
            self._waiters.remove(waiter)
        except ValueError:
            pass
        self._cleanup_waiter(waiter)

    def _cleanup_waiter(self, waiter: _Waiter) -> None:
        timer = waiter.timer
        abort_task = waiter.abort_task
        if timer is not None:
            timer.cancel()
        if abort_task is not None:
            abort_task.cancel()
        waiter.timer = None
        waiter.abort_task = None

    def _timeout_waiter(self, waiter: _Waiter, timeout_ms: int) -> None:
        if waiter.future.done():
            return
        self._remove_waiter(waiter)
        self.timed_out_count += 1
        timeout_message = _ACQUIRE_TIMEOUT_TEMPLATE.format(
            name=self.name, timeout_ms=timeout_ms
        )
        waiter.future.set_exception(
            AsyncSemaphoreAcquireTimeoutError(timeout_message, name=self.name)
        )

    async def _watch_abort(self, waiter: _Waiter, abort_event: asyncio.Event) -> None:
        await abort_event.wait()
        if waiter.future.done():
            return
        self._remove_waiter(waiter)
        self.aborted_count += 1
        aborted_message = _ACQUIRE_ABORTED_TEMPLATE.format(name=self.name)
        waiter.future.set_exception(
            AsyncSemaphoreAcquireAbortedError(aborted_message, name=self.name)
        )


__all__: list[str] = [
    "DEFAULT_SEMAPHORE_NAME",
    "UNBOUNDED_QUEUE",
    "AsyncSemaphore",
    "AsyncSemaphoreAcquireAbortedError",
    "AsyncSemaphoreAcquireTimeoutError",
    "AsyncSemaphoreError",
    "AsyncSemaphoreQueueFullError",
    "AsyncSemaphoreSnapshot",
]
