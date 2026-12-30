"""资产事件源：两道闸——写完成闸 / 回声闸（**确定性那一半**）。

这一半不碰真盘、不碰真线程：钟、定时器、stat 三样都注入，于是"200 ms 静默窗"与
"50 ms 轮询"能一秒跑完，且每一格判据都落在**确切的时刻**上（真定时器只能"大致对"）。
真盘真线程那一半在 `test_asset_event_gate_live.py`。

每条用例的"红在哪"写在各自 docstring 里（#57①：说不出怎么变红的断言不算）。
"""

from __future__ import annotations

import errno
import logging
from dataclasses import dataclass, field

import pytest

from canvas.asset_event_gate import (
    AWAIT_WRITE_FINISH_POLL_INTERVAL_MS,
    AWAIT_WRITE_FINISH_STABILITY_THRESHOLD_MS,
    AssetEventGate,
)
from canvas.asset_watcher import (
    KIND_ADDED,
    KIND_DELETED,
    KIND_MODIFIED,
    KIND_MOVED,
    AssetEvent,
)
from canvas.vault_echo import (
    EXPECTED_ADD_TTL_MS,
    EXPECTED_UNLINK_TTL_MS,
    EchoSuppression,
)


# ── 三样注入面：钟 / 定时器 / stat ───────────────────────────────


class _FakeTimer:
    """`threading.Timer` 的替身：记下"什么时候该响"，由 `_FakeScheduler.advance` 拨响。"""

    def __init__(self, due_ms: int, callback) -> None:
        self.due_ms = due_ms
        self.callback = callback
        self.cancelled = False
        self.fired = False

    def cancel(self) -> None:
        self.cancelled = True


class _FakeScheduler:
    """一条可拨的钟 + 一堆手动定时器。`advance(ms)` 把这段时间里该响的**按到期顺序**响完。

    Why 要按到期顺序而不是"响一遍就完"：轮询链是"响一次排下一次"，一次 advance 里可能
    串好几响（50 ms 一格）。顺序错了，`now - lastChange` 的算术会落到别的格上。
    """

    def __init__(self) -> None:
        self.now_ms = 0
        self.timers: list[_FakeTimer] = []

    def now(self) -> int:
        return self.now_ms

    def timer_factory(self, delay_ms: int, callback) -> _FakeTimer:
        timer = _FakeTimer(self.now_ms + delay_ms, callback)
        self.timers.append(timer)
        return timer

    def advance(self, ms: int) -> None:
        end = self.now_ms + ms
        while True:
            due = [
                timer
                for timer in self.timers
                if not timer.cancelled and not timer.fired and timer.due_ms <= end
            ]
            if not due:
                break
            timer = min(due, key=lambda item: item.due_ms)
            self.now_ms = timer.due_ms
            timer.fired = True
            timer.callback()
        self.now_ms = end


@dataclass
class _FakeStat:
    """`os.stat_result` 的替身：闸只读 `st_size` 一格。"""

    st_size: int


@dataclass
class _StatBook:
    """路径 → 大小；量不到的路径按 `ENOENT` 抛（与真 `os.stat` 同一格）。"""

    sizes: dict[str, int] = field(default_factory=dict)
    errors: dict[str, OSError] = field(default_factory=dict)

    def set(self, path: str, size: int) -> None:
        self.sizes[path] = size
        self.errors.pop(path, None)

    def fail(self, path: str, error: OSError) -> None:
        self.errors[path] = error

    def __call__(self, path: str) -> _FakeStat:
        error = self.errors.get(path)
        if error is not None:
            raise error
        size = self.sizes.get(path)
        if size is None:
            raise FileNotFoundError(errno.ENOENT, "no such file", path)
        return _FakeStat(st_size=size)


@dataclass
class _Fixture:
    """一个装好的闸 + 它放行出来的事件。"""

    gate: AssetEventGate
    released: list[AssetEvent] = field(default_factory=list)
    clock: _FakeScheduler = field(default_factory=_FakeScheduler)
    stat_book: _StatBook = field(default_factory=_StatBook)

    @property
    def kinds(self) -> list[str]:
        return [event.kind for event in self.released]


def _make_gate() -> _Fixture:
    clock = _FakeScheduler()
    stat_book = _StatBook()
    released: list[AssetEvent] = []
    gate = AssetEventGate(
        released.append,
        echo=EchoSuppression(now_ms_callable=clock.now),
        now_ms_callable=clock.now,
        stat_callable=stat_book,
        timer_factory=clock.timer_factory,
    )
    return _Fixture(gate=gate, released=released, clock=clock, stat_book=stat_book)


def _file(kind: str, rel: str, *, dest: str | None = None) -> AssetEvent:
    """造一条归一化事件（绝对路径就用工作区相对路径拼，够 stat 的替身认）。"""
    return AssetEvent(
        kind=kind,
        posix_relative=rel,
        absolute_path=f"C:/ws/{rel}",
        dest_posix_relative=dest,
        dest_absolute_path=None if dest is None else f"C:/ws/{dest}",
    )


# ── 写完成闸 ────────────────────────────────────────────────────


def test_写完成闸_按住到静默满200ms才放行() -> None:
    """`added` 进来先按住；大小一直没变，200 ms 整点放行（判据含等号）。

    红在哪：把 `>=` 改成 `>` ⇒ 放行落在下一轮（250 ms），`clock.now_ms == 200` 那条断言红；
    不按住 ⇒ 开头的 `released == []` 红。
    """
    fixture = _make_gate()
    fixture.stat_book.set("C:/ws/a.md", 100)
    fixture.gate.feed(_file(KIND_ADDED, "a.md"))
    assert fixture.released == [], "按住失败：事件在写完成之前就出去了"
    assert fixture.gate.pending_paths() == frozenset({"a.md"})

    fixture.clock.advance(
        AWAIT_WRITE_FINISH_STABILITY_THRESHOLD_MS - AWAIT_WRITE_FINISH_POLL_INTERVAL_MS
    )
    assert fixture.released == [], "还没静默满 200 ms 就放行了"

    fixture.clock.advance(AWAIT_WRITE_FINISH_POLL_INTERVAL_MS)
    assert fixture.clock.now_ms == AWAIT_WRITE_FINISH_STABILITY_THRESHOLD_MS
    assert [event.kind for event in fixture.released] == [KIND_ADDED]
    assert fixture.gate.pending_paths() == frozenset(), "放行之后表里不该还留着"


def test_写完成闸_大小还在变就往后推() -> None:
    """跑着长的文件：每量到一次大小变化就重新起算静默窗。

    Why 必须**按整轮推进**（50 ms 一格）而不是跳着推：跳着推会正好绕过"只看第一条事件也够
    200 ms"的那一格，于是断言分不出"静默窗从最后一次变化起算"与"从第一条事件起算"——
    把"大小变了就推 lastChange"那句删掉，跳着推的写法照样全绿（无牙断言）。

    红在哪：删掉"大小变了就推 lastChange"那句 ⇒ t=200 那一轮就够 200 ms 放行，
    `t=200 时 released == []` 与 `now_ms == 150 + 200` 两句红。
    """
    fixture = _make_gate()
    fixture.stat_book.set("C:/ws/big.md", 10)
    fixture.gate.feed(_file(KIND_ADDED, "big.md"))
    for size in (20, 30, 40):  # t=50 / 100 / 150 各量到一次变化，静默窗跟着推
        fixture.stat_book.set("C:/ws/big.md", size)
        fixture.clock.advance(AWAIT_WRITE_FINISH_POLL_INTERVAL_MS)
    assert fixture.clock.now_ms == 150
    assert fixture.released == [], "大小还在变就放行了"

    # t=200：离**第一条事件**已经 200 ms（无牙的那一格），离最后一次变化只有 50 ms
    fixture.clock.advance(AWAIT_WRITE_FINISH_POLL_INTERVAL_MS)
    assert fixture.released == [], "静默窗该从最后一次变化起算，不是从第一条事件起算"
    for _ in range(2):  # t=250 / 300：还差
        fixture.clock.advance(AWAIT_WRITE_FINISH_POLL_INTERVAL_MS)
        assert fixture.released == []

    fixture.clock.advance(AWAIT_WRITE_FINISH_POLL_INTERVAL_MS)  # t=350 = 150 + 200
    assert fixture.clock.now_ms == 150 + AWAIT_WRITE_FINISH_STABILITY_THRESHOLD_MS
    assert [event.kind for event in fixture.released] == [KIND_ADDED]


def test_写完成闸_按路径去重_三条事件只出一条() -> None:
    """同路径上连着来三条（`added` + 两条 `modified`）：只出**一条**，kind 是第一条。

    命中待发表只推 `lastChange`，不发新事件。
    红在哪：把 `_hold` 里"命中就只推 lastChange 直接 return"那句删掉 ⇒ 三条各排一个定时器、
    放出三条，`len(released) == 1` 红；放行时改用后到的那条 ⇒ `kinds == [KIND_ADDED]` 红。
    """
    fixture = _make_gate()
    fixture.stat_book.set("C:/ws/c.md", 5)
    fixture.gate.feed(_file(KIND_ADDED, "c.md"))
    fixture.clock.advance(10)
    fixture.gate.feed(_file(KIND_MODIFIED, "c.md"))
    fixture.clock.advance(10)
    fixture.gate.feed(_file(KIND_MODIFIED, "c.md"))
    assert fixture.released == []
    fixture.clock.advance(200)
    assert fixture.released == [], "静默窗该从**最后一次**变化起算"
    fixture.clock.advance(30)
    assert fixture.clock.now_ms == 250
    assert len(fixture.released) == 1, f"按路径去重没生效：{fixture.kinds}"
    assert fixture.kinds == [KIND_ADDED], "放行时该用被冻住的那一条（add 之后 200 ms 内的 change 不算数）"


def test_写完成闸_两条不同路径各出各的() -> None:
    """去重**只按路径**：两条路径不该互相压。

    红在哪：待发只留一条（按事件去重而不是按路径）⇒ 只剩一条放行，断言红。
    """
    fixture = _make_gate()
    fixture.stat_book.set("C:/ws/x.md", 1)
    fixture.stat_book.set("C:/ws/y.md", 1)
    fixture.gate.feed(_file(KIND_ADDED, "x.md"))
    fixture.gate.feed(_file(KIND_ADDED, "y.md"))
    fixture.clock.advance(AWAIT_WRITE_FINISH_STABILITY_THRESHOLD_MS)
    assert sorted(event.posix_relative for event in fixture.released) == ["x.md", "y.md"]


def test_deleted_取消待发_且被取消的是add时这条删除也不发() -> None:
    """建了又删（200 ms 窗口之内）= 什么都没发生：两条都不发。

    红在哪：把 `_on_unlink` 里那个 `if self._cancel_pending(...): return` 删掉 ⇒
    放出一条 `deleted`，`released == []` 红。
    """
    fixture = _make_gate()
    fixture.stat_book.set("C:/ws/tmpish.md", 3)
    fixture.gate.feed(_file(KIND_ADDED, "tmpish.md"))
    fixture.clock.advance(10)
    fixture.gate.feed(_file(KIND_DELETED, "tmpish.md"))
    fixture.clock.advance(1_000)
    assert fixture.released == [], "建了又删不该放出任何东西"
    assert fixture.gate.pending_paths() == frozenset(), "取消没把条目摘掉"


def test_deleted_被取消的是modified时_删除照发而改动作废() -> None:
    """待发的是 `modified` 时：取消它，但那条 `deleted` **要发**（只吞 ADD 那一支）。

    红在哪：把"被取消的是不是 added"判成"有没有待发" ⇒ 这条 `deleted` 被吞，断言红。
    """
    fixture = _make_gate()
    fixture.stat_book.set("C:/ws/d.md", 3)
    fixture.gate.feed(_file(KIND_MODIFIED, "d.md"))
    fixture.clock.advance(10)
    fixture.gate.feed(_file(KIND_DELETED, "d.md"))
    assert fixture.kinds == [KIND_DELETED]
    fixture.clock.advance(1_000)
    assert fixture.kinds == [KIND_DELETED], "被取消的那条 modified 不该事后又冒出来"


def test_没有待发时_deleted立刻放行() -> None:
    """没有待发的删除不该被延迟（只延迟 ADD/CHANGE）。"""
    fixture = _make_gate()
    fixture.gate.feed(_file(KIND_DELETED, "gone.md"))
    assert fixture.clock.now_ms == 0 and fixture.kinds == [KIND_DELETED]


def test_moved_目标端按住_来源端立刻取消() -> None:
    """`moved a->b`：a 上的待发当场取消，整条挂在 b 上等稳定。

    红在哪：把 `_on_moved` 里"按目标端 hold"改成按来源端 ⇒ 200 ms 后 stat 来源端得 ENOENT
    （它已经不在），事件永不放行，断言红。
    """
    fixture = _make_gate()
    fixture.stat_book.set("C:/ws/a.md", 4)
    fixture.stat_book.set("C:/ws/b.md", 9)
    fixture.gate.feed(_file(KIND_ADDED, "a.md"))
    fixture.clock.advance(10)
    fixture.gate.feed(_file(KIND_MOVED, "a.md", dest="b.md"))
    assert fixture.released == [], "改名被立刻放行了"
    assert fixture.gate.pending_paths() == frozenset({"b.md"}), "待发该按目标端挂着"
    fixture.clock.advance(AWAIT_WRITE_FINISH_STABILITY_THRESHOLD_MS + 10)
    assert fixture.kinds == [KIND_MOVED]
    assert fixture.released[0].dest_posix_relative == "b.md"


def test_moved_源端待发ADD_取消待发但仍交出整条() -> None:
    """★ 源端刚被 add 过就改名：**取消待发、仍然交出 `moved`**。

    `moved` 说的是"文件在别处"，不是"文件没了"。
    红在哪：吞掉整条 ⇒ `kinds == [KIND_MOVED]` 红。
    """
    fixture = _make_gate()
    fixture.stat_book.set("C:/ws/new.md", 4)
    fixture.stat_book.set("C:/ws/renamed.md", 4)
    fixture.gate.feed(_file(KIND_ADDED, "new.md"))
    fixture.clock.advance(10)
    fixture.gate.feed(_file(KIND_MOVED, "new.md", dest="renamed.md"))
    fixture.clock.advance(AWAIT_WRITE_FINISH_STABILITY_THRESHOLD_MS + 10)
    assert fixture.kinds == [KIND_MOVED], "待发取消了，但整条 moved 照样要交出去"


def test_moved_目标在工作区外_就是一条立刻放行的unlink() -> None:
    """移出工作区（`dest_*` 为 `None`）：没有目标端可等，这一条当场发。"""
    fixture = _make_gate()
    fixture.gate.feed(_file(KIND_MOVED, "out.md"))
    assert fixture.kinds == [KIND_MOVED] and fixture.clock.now_ms == 0


def test_moved_移出工作区且源端待发ADD_整条吞掉() -> None:
    """移出工作区这一格是**纯 unlink**：取消掉的是 ADD 就吞掉。

    红在哪：漏掉这一支 ⇒ 放出一条 `moved`，`released == []` 红。
    """
    fixture = _make_gate()
    fixture.stat_book.set("C:/ws/out2.md", 4)
    fixture.gate.feed(_file(KIND_ADDED, "out2.md"))
    fixture.clock.advance(10)
    fixture.gate.feed(_file(KIND_MOVED, "out2.md"))
    fixture.clock.advance(1_000)
    assert fixture.released == []


def test_轮询遇到ENOENT_条目留着且不再放行() -> None:
    """★ 一处**哑格**：`ENOENT` 只 return，条目留在表里、定时器不再排。

    后果是那条路径从此静默（后续事件全被"命中待发表就只推 lastChange"吃掉）。
    红在哪：把 stat 失败那一支改成"删条目"（顺手修）⇒ `pending_paths()` 那条断言红。
    """
    fixture = _make_gate()
    fixture.stat_book.fail("C:/ws/vanish.md", FileNotFoundError(errno.ENOENT, "no such file"))
    fixture.gate.feed(_file(KIND_ADDED, "vanish.md"))
    fixture.clock.advance(5_000)
    assert fixture.released == [], "量不到大小却放行了"
    assert fixture.gate.pending_paths() == frozenset({"vanish.md"}), "条目该留着（按既定规则）"
    # 后续事件被吸进这条待发里，一样不发（这条路径静默下来）
    fixture.stat_book.set("C:/ws/vanish.md", 7)
    fixture.gate.feed(_file(KIND_MODIFIED, "vanish.md"))
    fixture.clock.advance(5_000)
    assert fixture.released == []


def test_非ENOENT的stat失败_留一条warning且条目留着(caplog: pytest.LogCaptureFixture) -> None:
    """其余 stat 失败：落一条 warning，条目留在待发表（#7）。

    红在哪：把 `logger.warning` 删掉 ⇒ caplog 里没有这条记录，断言红。
    """
    fixture = _make_gate()
    fixture.stat_book.fail("C:/ws/locked.md", PermissionError(errno.EACCES, "permission denied"))
    with caplog.at_level(logging.WARNING, logger="canvas.asset_event_gate"):
        fixture.gate.feed(_file(KIND_ADDED, "locked.md"))
        fixture.clock.advance(1_000)
    assert fixture.released == []
    assert any("write-finish stat failed" in record.message for record in caplog.records)
    assert fixture.gate.pending_paths() == frozenset({"locked.md"})


def test_ready为假时_不延迟() -> None:
    """启动全扫期间不延迟：`set_ready(False)` 期间直通。

    红在哪：把 `ready` 那一支删掉 ⇒ `kinds == [KIND_ADDED]` 与 `now_ms == 0` 两条断言红。
    """
    fixture = _make_gate()
    fixture.gate.write_gate.set_ready(False)
    fixture.gate.feed(_file(KIND_ADDED, "early.md"))
    assert fixture.kinds == [KIND_ADDED] and fixture.clock.now_ms == 0
    fixture.gate.write_gate.set_ready(True)
    fixture.stat_book.set("C:/ws/late.md", 1)
    fixture.gate.feed(_file(KIND_ADDED, "late.md"))
    assert len(fixture.released) == 1, "翻回 ready 之后该按住"


def test_dispose_取消待发且此后不投递() -> None:
    """终态：待发全部取消、定时器不再响、之后喂进来的一律丢。

    红在哪：把 `dispose` 里那两个动作删掉 ⇒ 定时器到点仍放行，第一条断言红。
    """
    fixture = _make_gate()
    fixture.stat_book.set("C:/ws/z.md", 1)
    fixture.gate.feed(_file(KIND_ADDED, "z.md"))
    fixture.gate.dispose()
    fixture.clock.advance(5_000)
    assert fixture.released == []
    fixture.gate.feed(_file(KIND_DELETED, "z.md"))
    assert fixture.released == []


def test_feed不是AssetEvent_警告且不往下游送(caplog: pytest.LogCaptureFixture) -> None:
    """回调口喂错东西：warn 一句就丢，不把裸对象送给下游（#7）。

    红在哪：把 isinstance 那一支删掉 ⇒ 下游收到裸对象，`released == []` 红。
    """
    fixture = _make_gate()
    with caplog.at_level(logging.WARNING, logger="canvas.asset_event_gate"):
        fixture.gate.feed({"kind": "added"})  # type: ignore[arg-type]
    assert fixture.released == []
    assert any("not an AssetEvent" in record.message for record in caplog.records)


# ── 回声闸 ──────────────────────────────────────────────────────


def test_回声闸_add侧命中_零条事件出() -> None:
    """`expect_add` 记过的路径：它那条 add 被吃掉，**一条事件都不出**。

    红在哪：把 `_after_write_gate` 里那一句回声判删掉 ⇒ 放出一条 `added`，`released == []` 红。
    """
    fixture = _make_gate()
    fixture.stat_book.set("C:/ws/mine.md", 12)
    fixture.gate.expect_add("mine.md")
    fixture.gate.feed(_file(KIND_ADDED, "mine.md"))
    fixture.clock.advance(AWAIT_WRITE_FINISH_STABILITY_THRESHOLD_MS + 10)
    assert fixture.released == [], "自己的 add 回声没被吃掉"


def test_回声闸_unlink侧命中_零条事件出_且条目被烧掉() -> None:
    """`expect_unlink` 记过的路径：它那条 `deleted` 被吃掉。

    红在哪：把 `EchoGate` 的 unlink 那一支删掉 ⇒ 放出一条 `deleted`，第一条断言红。
    """
    fixture = _make_gate()
    fixture.gate.expect_unlink("mine.md")
    fixture.gate.feed(_file(KIND_DELETED, "mine.md"))
    assert fixture.released == []
    assert fixture.gate.echo.expected_unlinks == {}, "消费即烧：命中一次就得删掉条目"


def test_回声闸_过期的标记不抑制_但也被烧掉() -> None:
    """TTL 负数 = 已经过期的标记：**不抑制**这条事件，但条目照样烧掉。

    红在哪：把"过期也要删"改成"过期不删" ⇒ 第二条断言红（陈旧标记会一直压着后来的真事件）。
    """
    fixture = _make_gate()
    fixture.gate.expect_unlink("late.md", ttl_ms=-1)
    fixture.gate.feed(_file(KIND_DELETED, "late.md"))
    assert fixture.kinds == [KIND_DELETED], "过期的标记不该抑制"
    assert fixture.gate.echo.expected_unlinks == {}


def test_回声闸_modified不查表() -> None:
    """`change` 侧**没有**回声检查：标记在那儿也不吃它。

    红在哪：给 `modified` 也加一条回声判 ⇒ 第一条断言红。
    """
    fixture = _make_gate()
    fixture.stat_book.set("C:/ws/ch.md", 1)
    fixture.gate.expect_add("ch.md")
    fixture.gate.feed(_file(KIND_MODIFIED, "ch.md"))
    fixture.clock.advance(AWAIT_WRITE_FINISH_STABILITY_THRESHOLD_MS + 10)
    assert fixture.kinds == [KIND_MODIFIED]
    assert fixture.gate.echo.expected_adds != {}, "change 不该动 add 表"


def test_回声闸_moved两端各查一次且不短路() -> None:
    """`moved` 两端**都要问**：两端都记过时两条标记都被烧掉（陈旧那条也不能留）。

    红在哪：把两问写成 `or` 短路 ⇒ 未被问到的那张表里留着条目，第二条断言红。（留着它，
    下一次就会去吃掉一条**真外部**的事件。）
    """
    fixture = _make_gate()
    fixture.stat_book.set("C:/ws/from.md", 1)
    fixture.stat_book.set("C:/ws/to.md", 1)
    fixture.gate.expect_unlink("from.md")
    fixture.gate.expect_add("to.md", ttl_ms=-1)  # 陈旧：不抑制，但必须被烧
    fixture.gate.feed(_file(KIND_MOVED, "from.md", dest="to.md"))
    fixture.clock.advance(AWAIT_WRITE_FINISH_STABILITY_THRESHOLD_MS + 10)
    assert fixture.released == [], "来源端命中就该整条丢"
    assert fixture.gate.echo.expected_adds == {}, "陈旧的那一端也得被烧掉"


def test_顺序_写完成闸在前_回声闸在后() -> None:
    """★ 顺序本身有牙：标记在**放行之前**必须还在表里（说明回声闸不是第一道）。

    写完成闸按住事件时不碰回声标记，放行回调里才问回声闸。
    红在哪：把两道闸调个个儿 ⇒ feed 的那一刻标记就被消费掉，第一条断言红。
    """
    fixture = _make_gate()
    fixture.stat_book.set("C:/ws/ordered.md", 1)
    fixture.gate.expect_add("ordered.md")
    fixture.gate.feed(_file(KIND_ADDED, "ordered.md"))
    assert fixture.gate.echo.expected_adds == {"ordered.md": EXPECTED_ADD_TTL_MS}, (
        "回声闸跑到写完成闸前面去了：标记在按住的那一刻就被吃了"
    )
    fixture.clock.advance(AWAIT_WRITE_FINISH_STABILITY_THRESHOLD_MS + 10)
    assert fixture.released == []
    assert fixture.gate.echo.expected_adds == {}


def test_生产者口_写表之前先扫一次过期() -> None:
    """`expect_add` / `expect_unlink` 之前先 `sweep_expired_echoes`。

    红在哪：把两个口里的 sweep 删掉 ⇒ 陈旧条目一直不走，第一条断言红。
    """
    fixture = _make_gate()
    fixture.gate.expect_unlink("stale.md", ttl_ms=-5)
    fixture.clock.advance(1)
    fixture.gate.expect_add("fresh.md")
    assert fixture.gate.echo.expected_unlinks == {}, "生产者口没扫过期"
    assert "fresh.md" in fixture.gate.echo.expected_adds


def test_生产者口_同键重记是覆盖不是续期() -> None:
    """同键重记**覆盖**：`canvas/vault_echo.py` 的 `EchoSuppression.expect_add` 直接写新到期时刻。

    红在哪：把覆盖改成"取较大的到期时刻" ⇒ 第二次那个短 TTL 不生效，断言红。
    """
    fixture = _make_gate()
    fixture.gate.expect_add("again.md", ttl_ms=10_000)
    fixture.clock.advance(100)
    fixture.gate.expect_add("again.md", ttl_ms=1)
    fixture.clock.advance(2)
    fixture.gate.expect_unlink("sweep-trigger.md")  # 借一次生产者口触发清扫
    assert "again.md" not in fixture.gate.echo.expected_adds, "同键重记该覆盖成短的到期时刻"


def test_四个常量逐字固定() -> None:
    """四个常量的取值：200 / 50 / 10 s / 10 s。"""
    assert AWAIT_WRITE_FINISH_STABILITY_THRESHOLD_MS == 200
    assert AWAIT_WRITE_FINISH_POLL_INTERVAL_MS == 50
    assert EXPECTED_ADD_TTL_MS == 10_000
    assert EXPECTED_UNLINK_TTL_MS == 10_000
