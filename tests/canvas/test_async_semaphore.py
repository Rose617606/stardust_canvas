"""`AsyncSemaphore` 的测试。

这个类是媒体四组作业门**共用**的零件：`ffmpegJobs` / `ffprobeJobs` / `thumbnailJobs`
（音频 peaks 也走同一道门）。它坏掉的样子很难看——队伍那三格拒绝
（满 / 超时 / 被撤）各自对应一条出网行为（缩略图那三条全归 503 + `Retry-After`），
吞掉任何一格都会变成"请求挂着不回"。

本文件全部是**真 asyncio**（不睡死锁、不留悬空 task）：并发用 `asyncio.sleep(0)`
推进事件循环，计数以 `snapshot()` 的字段为准。
"""

from __future__ import annotations

import asyncio

import pytest

from canvas.async_semaphore import (
    DEFAULT_SEMAPHORE_NAME,
    UNBOUNDED_QUEUE,
    AsyncSemaphore,
    AsyncSemaphoreAcquireAbortedError,
    AsyncSemaphoreAcquireTimeoutError,
    AsyncSemaphoreError,
    AsyncSemaphoreQueueFullError,
    AsyncSemaphoreSnapshot,
)

# 让刚创建的 task 跑到"卡在 await 上"那一步。两拍够：一拍进 acquire、一拍挂住。
_TICKS_TO_QUEUE = 2

# 超时格用的小数字（毫秒）。取得小是为了让整个文件仍然"快到能每轮都跑"。
SHORT_TIMEOUT_MS = 50
# 用来证明"定时器确实被撤掉了"的观察窗：比 SHORT_TIMEOUT_MS 长几倍。
_QUIET_WINDOW_SECONDS = 0.2


async def _tick(times: int = _TICKS_TO_QUEUE) -> None:
    """把事件循环推进若干拍——让排队/放行的链式回调各跑完一轮。"""
    for _ in range(times):
        await asyncio.sleep(0)


# ── 构造校验：响亮地抛，不静默取默认值 ──────────────────────────────


@pytest.mark.parametrize("limit", [0, -1, "2", 1.5, True, None])
def test_limit必须正整数(limit):
    with pytest.raises(ValueError) as captured:
        AsyncSemaphore(limit)
    assert "positive integer" in str(captured.value)


@pytest.mark.parametrize("max_queue", [-1, "1", 1.5, True])
def test_max_queue必须非负整数(max_queue):
    with pytest.raises(ValueError) as captured:
        AsyncSemaphore(1, max_queue=max_queue)
    assert "non-negative integer" in str(captured.value)


def test_max_queue为0是合法的_一个都不许排():
    semaphore = AsyncSemaphore(1, max_queue=0)
    assert semaphore.snapshot().max_queue == 0


@pytest.mark.parametrize("timeout_ms", [0, -5, "100", True])
def test_acquire超时必须正数或None(timeout_ms):
    with pytest.raises(ValueError):
        AsyncSemaphore(1, acquire_timeout_ms=timeout_ms)


def test_不限队伍的哨兵是None():
    """`None` 表示"不限"：队列没有上限，来多少收多少。"""
    assert UNBOUNDED_QUEUE is None
    assert AsyncSemaphore(1).snapshot().max_queue is None


def test_缺省名固定():
    assert AsyncSemaphore(1).name == DEFAULT_SEMAPHORE_NAME


# ── 快路与放行 ──────────────────────────────────────────────────────


async def test_快路_没满就不排队():
    semaphore = AsyncSemaphore(2)
    first = await semaphore.acquire()
    second = await semaphore.acquire()
    assert semaphore.snapshot() == AsyncSemaphoreSnapshot(
        limit=2,
        max_queue=None,
        active_count=2,
        queued_count=0,
        rejected_count=0,
        timed_out_count=0,
        aborted_count=0,
    )
    first()
    second()
    assert semaphore.snapshot().active_count == 0


async def test_放行幂等_重复调用不重复腾位():
    semaphore = AsyncSemaphore(1)
    release = await semaphore.acquire()
    release()
    release()  # 放行句柄幂等：重复调用不重复腾位。
    release()
    assert semaphore.snapshot().active_count == 0
    # 幂等若坏掉（减成负数），下一次 acquire 的快路判断就错了——这行是那道闸。
    release_again = await semaphore.acquire()
    assert semaphore.snapshot().active_count == 1
    release_again()


async def test_放行先交给队首_不打乱顺序():
    """放行先交给队首、**没有等待者才**减计数。

    Why 钉这个：先减再唤醒会开一个"瞬时超发"窗口（计数已归零、队首还没拿到放行），
    第二个请求能从快路挤进来 —— `limit` 就被突破了。
    """
    semaphore = AsyncSemaphore(1)
    holding = await semaphore.acquire()

    first_waiter = asyncio.create_task(semaphore.acquire())
    await _tick()
    second_waiter = asyncio.create_task(semaphore.acquire())
    await _tick()
    assert semaphore.snapshot().queued_count == 2

    holding()
    await _tick()
    assert first_waiter.done()
    assert not second_waiter.done()  # 队首拿到了，队尾还在等
    assert semaphore.snapshot().active_count == 1  # 位置交给队首，不是减掉

    first_waiter.result()()
    await _tick()
    assert second_waiter.done()
    assert semaphore.snapshot().active_count == 1
    second_waiter.result()()
    assert semaphore.snapshot().active_count == 0


# ── 三格拒绝：队伍满 / 等超时 / 被撤 ────────────────────────────────


async def test_队伍满_抛且计数():
    semaphore = AsyncSemaphore(1, max_queue=1, name="thumbnail-jobs")
    holding = await semaphore.acquire()
    queued = asyncio.create_task(semaphore.acquire())
    await _tick()

    with pytest.raises(AsyncSemaphoreQueueFullError) as captured:
        await semaphore.acquire()
    message = str(captured.value)
    assert message == "thumbnail-jobs queue is full (1)"
    assert captured.value.name == "thumbnail-jobs"
    assert isinstance(captured.value, AsyncSemaphoreError)
    assert semaphore.snapshot().rejected_count == 1

    holding()
    await _tick()
    queued.result()()
    # 被拒的那一次不许动计数（它从没进过队伍）。
    assert semaphore.snapshot().active_count == 0
    assert semaphore.snapshot().queued_count == 0


async def test_缺省不限队伍_排多少都收():
    semaphore = AsyncSemaphore(1)
    holding = await semaphore.acquire()
    queued = [asyncio.create_task(semaphore.acquire()) for _ in range(3)]
    await _tick(3)
    assert semaphore.snapshot().queued_count == 3
    holding()
    for release_task in queued:
        await _tick()
        release_task.result()()
    assert semaphore.snapshot().active_count == 0
    assert semaphore.snapshot().rejected_count == 0


async def test_等超时_抛且不占位():
    """超时那条路必须**同时**做三件事：报超时、撤出队伍、不占着位置。"""
    semaphore = AsyncSemaphore(1, acquire_timeout_ms=SHORT_TIMEOUT_MS, name="thumbnail-jobs")
    holding = await semaphore.acquire()
    with pytest.raises(AsyncSemaphoreAcquireTimeoutError) as captured:
        await semaphore.acquire()
    assert str(captured.value) == "thumbnail-jobs acquire timed out after 50ms"
    assert semaphore.snapshot().timed_out_count == 1
    assert semaphore.snapshot().queued_count == 0

    holding()
    # 超时者若没被彻底摘掉，这里会剩 1 —— 那次超时会永久吃掉一个位置。
    assert semaphore.snapshot().active_count == 0


async def test_单次调用可以盖过构造时的超时():
    """单次调用传了 `timeout_ms` 就盖过构造时的默认值。"""
    semaphore = AsyncSemaphore(1, acquire_timeout_ms=60_000)
    holding = await semaphore.acquire()
    with pytest.raises(AsyncSemaphoreAcquireTimeoutError) as captured:
        await semaphore.acquire(timeout_ms=SHORT_TIMEOUT_MS)
    assert f"after {SHORT_TIMEOUT_MS}ms" in str(captured.value)
    holding()
    assert semaphore.snapshot().active_count == 0


async def test_超时为0_立刻超时而不是永不超时():
    """0 是**显式**的"等 0 毫秒"，与 `None`（永不超时）是两回事。"""
    semaphore = AsyncSemaphore(1)
    holding = await semaphore.acquire()
    with pytest.raises(AsyncSemaphoreAcquireTimeoutError):
        await semaphore.acquire(timeout_ms=0)
    holding()


async def test_拿到位置之后_定时器不再伤人():
    """交棒给队首时，那个等待者身上的定时器必须被撤掉。

    不撤的样子：拿到位子的请求在几十毫秒后被它自己的超时炸一下——
    而 `release()` 再也没人调，位置就永久漏了。
    """
    semaphore = AsyncSemaphore(1)
    holding = await semaphore.acquire()
    waiter = asyncio.create_task(semaphore.acquire(timeout_ms=SHORT_TIMEOUT_MS))
    await _tick()
    holding()
    await _tick()
    assert waiter.done() and not waiter.cancelled()
    release = waiter.result()

    await asyncio.sleep(_QUIET_WINDOW_SECONDS)
    assert semaphore.snapshot().timed_out_count == 0
    release()
    assert semaphore.snapshot().active_count == 0


async def test_已经撤了_立刻拒且不排队():
    semaphore = AsyncSemaphore(1, name="stream-jobs")
    abort_event = asyncio.Event()
    abort_event.set()
    with pytest.raises(AsyncSemaphoreAcquireAbortedError) as captured:
        await semaphore.acquire(abort_event=abort_event)
    assert str(captured.value) == "stream-jobs acquire aborted"
    snapshot = semaphore.snapshot()
    assert (snapshot.aborted_count, snapshot.queued_count, snapshot.active_count) == (1, 0, 0)


async def test_排队中被撤_撤出队伍并拒():
    semaphore = AsyncSemaphore(1, name="stream-jobs")
    holding = await semaphore.acquire()
    abort_event = asyncio.Event()
    waiter = asyncio.create_task(semaphore.acquire(abort_event=abort_event))
    await _tick()
    assert semaphore.snapshot().queued_count == 1

    abort_event.set()
    with pytest.raises(AsyncSemaphoreAcquireAbortedError):
        await waiter
    assert semaphore.snapshot().aborted_count == 1
    assert semaphore.snapshot().queued_count == 0
    holding()
    assert semaphore.snapshot().active_count == 0


async def test_撤了之后不再管放行():
    """撤出的等待者不该在别人放行时被"顺手唤醒"成已获得位置。"""
    semaphore = AsyncSemaphore(1)
    holding = await semaphore.acquire()
    abort_event = asyncio.Event()
    waiter = asyncio.create_task(semaphore.acquire(abort_event=abort_event))
    await _tick()
    abort_event.set()
    with pytest.raises(AsyncSemaphoreAcquireAbortedError):
        await waiter

    holding()
    assert semaphore.snapshot().active_count == 0
    # 位置确实回到了可用池：下一个 acquire 走快路，不排队。
    release = await semaphore.acquire()
    assert semaphore.snapshot().queued_count == 0
    release()


# ── run()：拿位 → 跑 → finally 放行 ─────────────────────────────────


async def test_run_跑完放行():
    semaphore = AsyncSemaphore(1)
    seen: list[int] = []

    async def job() -> str:
        seen.append(semaphore.snapshot().active_count)
        return "done"

    assert await semaphore.run(job) == "done"
    assert seen == [1]  # 跑的时候位置是占着的
    assert semaphore.snapshot().active_count == 0


async def test_run_抛了也放行():
    """`finally` 那一步漏了 = 一次异常吃掉一个位置，久了整条路卡死。"""
    semaphore = AsyncSemaphore(1)

    async def failing_job() -> None:
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        await semaphore.run(failing_job)
    assert semaphore.snapshot().active_count == 0
    release = await semaphore.acquire()
    release()


async def test_run_被取消也放行():
    semaphore = AsyncSemaphore(1)

    async def slow_job() -> None:
        await asyncio.sleep(30)

    task = asyncio.create_task(semaphore.run(slow_job))
    await _tick()
    assert semaphore.snapshot().active_count == 1
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert semaphore.snapshot().active_count == 0


# ── 取消排队者：acquire 被外层取消时撤出队伍 ─────────────────────


async def test_排队时被取消_撤出队伍():
    """`acquire` 里那层 `except BaseException` 负责把被取消的等待者从队伍里摘掉。

    Why 必须有：`await waiter.future` 被外层取消时，若不把 waiter 从队伍里摘掉，
    它就永远躺在 `_waiters` 里——之后每一次 `releaseNext()` 都要跳过它，
    而"队伍满"那一格会拿它占的名额误报 503。
    """
    semaphore = AsyncSemaphore(1, max_queue=1)
    holding = await semaphore.acquire()
    queued = asyncio.create_task(semaphore.acquire())
    await _tick()
    assert semaphore.snapshot().queued_count == 1

    queued.cancel()
    with pytest.raises(asyncio.CancelledError):
        await queued
    assert semaphore.snapshot().queued_count == 0

    # 名额回到可用池：现在还能排一个（队伍容量 1）。
    queued_again = asyncio.create_task(semaphore.acquire())
    await _tick()
    assert semaphore.snapshot().queued_count == 1
    holding()
    await _tick()
    queued_again.result()()
    assert semaphore.snapshot().active_count == 0


async def test_取消摘干净了_位置不会漏():
    semaphore = AsyncSemaphore(1)
    holding = await semaphore.acquire()
    queued = asyncio.create_task(semaphore.acquire())
    await _tick()
    queued.cancel()
    with pytest.raises(asyncio.CancelledError):
        await queued
    holding()
    assert semaphore.snapshot().active_count == 0


# ── snapshot ────────────────────────────────────────────────────────


async def test_snapshot七个字段同形():
    semaphore = AsyncSemaphore(2, max_queue=3, name="peaks-jobs")
    release = await semaphore.acquire()
    snapshot = semaphore.snapshot()
    assert snapshot.limit == 2
    assert snapshot.max_queue == 3
    assert snapshot.active_count == 1
    assert snapshot.queued_count == 0
    assert (snapshot.rejected_count, snapshot.timed_out_count, snapshot.aborted_count) == (
        0,
        0,
        0,
    )
    release()
    assert semaphore.snapshot().active_count == 0
