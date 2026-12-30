"""资产事件源：三个 handler + 改名配对——纯逻辑与逐分支。

本文件管两块：**纯逻辑**（配对表 / 定时器池 / 事件形状，假钟 + 假定时器把两个窗口的
边界都摆出来）与 **handler 逐分支**（真 `Vault` + 真文件 + 手工构造 `AssetEvent`）。
真监听那一块在 `test_asset_handlers_live.py`。
"""

from __future__ import annotations

import ast
import errno
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from canvas.asset_handlers import (
    CHANGE_CREATED,
    CHANGE_REMOVED,
    CHANGE_RENAMED,
    CHANGE_UPDATED,
    DEFERRED_DELETE_RETRY_DELAYS_MS,
    ENROLL_KIND_ENROLLED,
    ENROLL_KIND_REJECTED,
    FINGERPRINT_FIELD_MTIME_MS,
    FINGERPRINT_FIELD_QUICK_HASH,
    FINGERPRINT_FIELD_SIZE,
    RENAME_WINDOW_MS,
    STAT_BUSY_RETRY_DELAY_MS,
    ROW_FIELD_ID,
    ROW_FIELD_QUICK_HASH,
    AssetHandlers,
    DeferredDeleteTimers,
    PendingRenameTable,
    asset_changed_created,
    asset_changed_removed,
    asset_changed_renamed,
    asset_changed_updated,
    rename_key,
)
from canvas.asset_watcher import (
    KIND_ADDED,
    KIND_DELETED,
    KIND_MODIFIED,
    KIND_MOVED,
    AssetEvent,
    AssetWatcher,
)
from canvas.undo import TrashBuffer
from canvas.vault import (
    ASSET_FIELD_DEV_ID,
    ASSET_FIELD_INODE,
    ASSET_STATUS_ACTIVE,
    ASSET_STATUS_MISSING,
    ENROLL_THREW_PREFIX,
    REJECT_OUTSIDE_WORKSPACE,
    EnrollOutcome,
    Vault,
    _quick_hash,  # noqa: PLC2701 —— 指纹算法与入册同一把，用例算期望值要走同一条
)
from canvas.vault_echo import RENAME_GRACE_MS
from canvas.vault_reconcile import PYVENV_SENTINEL_FILENAME

# 与默认忽略集里 `**/*venv*/**` 那条不冲突的目录名（默认忽略集自带的例子也叫 `my-toolkit/`）。
# 凡拿它当 runtime ignore 的用例都先断言前提，前提不成立就当场红。
RUNTIME_DIR = "toolkit"
FIXED_NOW_MS = 1_700_000_000_000


class _Clock:
    """可拨的假钟（毫秒）。默认值挑一个远离 0 的数，免得出 0 被当假值。"""

    def __init__(self, now_ms: int = FIXED_NOW_MS) -> None:
        self.now_ms = now_ms

    def __call__(self) -> int:
        return self.now_ms

    def advance(self, delta_ms: int) -> None:
        self.now_ms += delta_ms


class _FakeTimer:
    """不会自己响的定时器：`fire()` 才到点，`cancel()` 之后 `fire()` 是空操作。"""

    def __init__(self, delay_ms: int, callback: Callable[[], None]) -> None:
        self.delay_ms = delay_ms
        self.callback = callback
        self.cancelled = False
        self.fires = 0

    def cancel(self) -> None:
        self.cancelled = True

    def fire(self) -> None:
        if self.cancelled:
            return
        self.fires += 1
        self.callback()


class _FakeTimerFactory:
    """假定时器工厂（`DeferredDeleteTimers(timer_factory=...)` 那个口）。"""

    def __init__(self) -> None:
        self.created: list[_FakeTimer] = []

    def __call__(self, delay_ms: int, callback: Callable[[], None]) -> _FakeTimer:
        timer = _FakeTimer(delay_ms, callback)
        self.created.append(timer)
        return timer

    @property
    def last(self) -> _FakeTimer:
        assert self.created, "还没有排过任何定时器"
        return self.created[-1]

    def fire_all(self) -> None:
        for timer in list(self.created):
            timer.fire()


@dataclass
class _Harness:
    """一个装了假钟与假定时器的 handler 现场。"""

    workspace: Path
    vault: Vault
    watcher: AssetWatcher
    events: list[dict[str, Any]]
    clock: _Clock
    sleeps: list[float]
    timers: _FakeTimerFactory
    handlers: AssetHandlers = field(init=False)

    def __post_init__(self) -> None:
        self.handlers = AssetHandlers(
            self.vault,
            self.events.append,
            runtime_ignore=self.watcher,
            now_ms_callable=self.clock,
            sleep_callable=self.sleeps.append,
            deletion_timers=DeferredDeleteTimers(timer_factory=self.timers),
        )

    # —— 造盘、喂事件的小工具 ——

    def write(self, rel: str, body: str = "hello") -> Path:
        target = self.workspace / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
        return target

    def feed(self, kind: str, rel: str, *, dest: str | None = None) -> None:
        """喂一条与 2b-1 归一化结果同形的 `AssetEvent`（真开销只有 stat）。"""
        dest_abs = None
        if dest is not None:
            dest_abs = str(self.workspace / dest)
        self.handlers.handle_event(
            AssetEvent(
                kind=kind,
                posix_relative=rel,
                absolute_path=str(self.workspace / rel),
                dest_posix_relative=dest,
                dest_absolute_path=dest_abs,
            )
        )

    def types_of(self, change: str) -> list[dict[str, Any]]:
        return [event for event in self.events if event["type"] == change]

    def mark(self) -> int:
        """改动前的切片位。判"这次动作没错发事件"一律用它——搭台时自己也会发 `created`。"""
        return len(self.events)

    def since(self, mark: int, change: str | None = None) -> list[dict[str, Any]]:
        sliced = self.events[mark:]
        if change is None:
            return sliced
        return [event for event in sliced if event["type"] == change]


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    ws.mkdir()
    return ws


@pytest.fixture
def harness(workspace: Path) -> _Harness:
    return _Harness(
        workspace=workspace,
        vault=Vault(workspace),
        watcher=AssetWatcher(workspace, lambda event: None),
        events=[],
        clock=_Clock(),
        sleeps=[],
        timers=_FakeTimerFactory(),
    )


def _stat_patch(target: Path, error_number: int, times: int) -> tuple[Callable[..., Any], dict[str, int]]:
    """让 `os.stat(target)` 前 `times` 次抛 `error_number`，其余照旧（其余路径全部放行）。

    Why 只拦这一个路径：`enroll_asset` 自己也要 stat（dev/ino/birthtime/mime），全拦下来
    就不是"add 那一次 stat 失败"，而是"整个入册失败"——两回事。
    """
    real_stat = os.stat
    calls = {"n": 0}

    def fake_stat(path: Any, *args: Any, **kwargs: Any) -> Any:
        if Path(path) == target and calls["n"] < times:
            calls["n"] += 1
            raise OSError(error_number, os.strerror(error_number), str(path))
        return real_stat(path, *args, **kwargs)

    return fake_stat, calls


class _ForcedInode:
    """把一个真 stat 结果**原样转手**，只把 `st_ino` 换掉。

    Why 要它：内核给不给新号不由我们定——刚删掉的 inode 号很可能被下一个新文件复用，
    那样"删掉重建"这一格会退化成一次改名提升（配对命中、宽限被取消），量不到目标场景。
    只替 `st_ino` 一格，其余（`st_dev` / `st_size` / 各种时间）全是真值。
    """

    def __init__(self, real: os.stat_result, inode: int) -> None:
        self._real = real
        self._inode = inode

    def __getattr__(self, name: str) -> Any:
        if name == "st_ino":
            return self._inode
        return getattr(self._real, name)


def _stat_with_inode(target: Path, inode: int) -> Callable[..., Any]:
    """让 `os.stat(target)` 回一个 `st_ino` 被换成 `inode` 的结果（其余路径照旧）。"""
    real_stat = os.stat
    wanted = os.path.normcase(os.path.abspath(str(target)))

    def fake_stat(path: Any, *args: Any, **kwargs: Any) -> Any:
        result = real_stat(path, *args, **kwargs)
        if os.path.normcase(os.path.abspath(str(path))) == wanted:
            return _ForcedInode(result, inode)
        return result

    return fake_stat


# ── 一、纯逻辑：配对表 / 定时器池 / 事件形状 ────────────────────────


def test_改名键沿用_dev冒号ino() -> None:
    """`rename_key`：把 `dev_id` 与 `inode` 用冒号拼成键——拼法必须同形，不然跨批次对不上。"""
    assert rename_key(12, 34) == "12:34"
    assert rename_key("12", "34") == "12:34"


def test_配对_恰好五秒还算新鲜_多一毫秒就不算() -> None:
    """新鲜判据是 `<= RENAME_WINDOW_MS`，**含**边界那一格。"""
    clock = _Clock(1_000)
    table = PendingRenameTable(now_ms_callable=clock)
    assert table.record(7, 11, "a.md") is True
    clock.advance(RENAME_WINDOW_MS)
    assert table.take_fresh(7, 11) is not None, "恰好 5s 该算新鲜"

    assert table.record(8, 12, "b.md") is True
    clock.advance(RENAME_WINDOW_MS + 1)
    assert table.take_fresh(8, 12) is None, "5s 多 1ms 就不该配对"


def test_配对_消费一次就没了() -> None:
    """一次改名只能被消费一次（`take_fresh` 取走即从表里删掉）。

    留键的话，改名之后紧接着的一次写入（同一个 inode 又来一条 add）会被误判成又一次改名。
    """
    table = PendingRenameTable(now_ms_callable=_Clock())
    table.record(7, 11, "a.md")
    assert table.take_fresh(7, 11) is not None
    assert table.take_fresh(7, 11) is None
    assert len(table) == 0


@pytest.mark.parametrize(
    ("dev_id", "inode"),
    [(None, 11), (7, None), (float("nan"), 11), (7, float("inf")), (True, 11), ("7", 11)],
)
def test_配对_没有身份就不记_免得撞成同一个键(dev_id: Any, inode: Any) -> None:
    """身份必须是有限数那一关。

    不挡的话 `None:None` 会成为所有"没有 dev/ino 的行"共用的键——一次删除会把另一个文件
    的改名提升过去，静默错配。`True` 也挡：布尔不是有限身份数。
    """
    table = PendingRenameTable(now_ms_callable=_Clock())
    assert table.record(dev_id, inode, "a.md") is False
    assert len(table) == 0
    assert table.take_fresh(dev_id, inode) is None


def test_清扫_恰好在窗口边界的那条留着_过一毫秒的才清() -> None:
    """清扫判据是"登记时刻早于 now 减窗口"，**不含**边界那一格。

    两条判据方向相反、边界互补：恰好 5s 的那条"还算新鲜"，也"还没被清掉"。
    """
    clock = _Clock(10_000)
    table = PendingRenameTable(now_ms_callable=clock)
    table.record(1, 1, "boundary.md")
    clock.advance(RENAME_WINDOW_MS)
    table.record(2, 2, "fresh.md")
    clock.advance(1)
    assert table.purge_stale() == 1, "只该清掉最老的那条"
    assert table.keys() == frozenset({rename_key(2, 2)})


def test_清扫_空表不做任何事() -> None:
    """空表早返回：不白算 cutoff。"""
    assert PendingRenameTable(now_ms_callable=_Clock()).purge_stale() == 0


def test_定时器池_同路径排两次会把前一个取消() -> None:
    """同路径的旧定时器必须先作废（排新的之前先取消旧的）。

    漏下来的那个定时器会在 5.5 秒后删掉一行**新**数据。
    """
    factory = _FakeTimerFactory()
    pool = DeferredDeleteTimers(timer_factory=factory)
    pool.schedule("a.md", lambda: None)
    first = factory.last
    pool.schedule("a.md", lambda: None)
    assert first.cancelled is True
    assert len(pool) == 1, "同一个路径只该留一个定时器"
    assert factory.last.delay_ms == RENAME_GRACE_MS, "宽限就是 5500"


def test_定时器池_取消与全取消() -> None:
    factory = _FakeTimerFactory()
    pool = DeferredDeleteTimers(timer_factory=factory)
    pool.schedule("a.md", lambda: None)
    pool.schedule("b.md", lambda: None)
    assert pool.cancel("a.md") is True
    assert pool.cancel("a.md") is False, "第二次取消该回'没有'"
    pool.cancel_all()
    assert len(pool) == 0
    assert all(timer.cancelled for timer in factory.created)


def test_定时器池_到点前自己摘记录的不取消() -> None:
    """`forget`：定时器已经响了，取消没意义（只把记录摘掉，不碰定时器）。"""
    factory = _FakeTimerFactory()
    pool = DeferredDeleteTimers(timer_factory=factory)
    pool.schedule("a.md", lambda: None)
    pool.forget("a.md")
    assert len(pool) == 0
    assert factory.last.cancelled is False


def test_事件形状_四种与2a对齐() -> None:
    """发出去的四格形状逐格钉住（`vault_reconcile.py` 的 `emit` 一侧）。

    `renamed` 比另外三种多一格 `old_path`（`row` 是重查后的那一行）。
    """
    row = {"id": "x", "path": "b.md"}
    assert asset_changed_created(row) == {"type": CHANGE_CREATED, "row": row}
    assert asset_changed_updated(row) == {"type": CHANGE_UPDATED, "row": row}
    assert asset_changed_renamed(row, "a.md") == {
        "type": CHANGE_RENAMED,
        "row": row,
        "old_path": "a.md",
    }
    assert asset_changed_removed("x", "a.md") == {
        "type": CHANGE_REMOVED,
        "id": "x",
        "path": "a.md",
    }


# ── 二、哨兵：虚拟环境目录的进出 ───────────────────────────────────


def test_哨兵_add_登记目录且不入册(harness: _Harness) -> None:
    """`pyvenv.cfg` 进来 ⇒ 只登记 runtime ignore，**不入册**。

    不入册是承重的：不然整个虚拟环境（几万个文件）会被当资产收进来。
    """
    target = harness.write(f"{RUNTIME_DIR}/pyvenv.cfg", "[venv]")
    assert harness.watcher.is_under_runtime_ignore(f"{RUNTIME_DIR}/x.md") is False, "前提：之前没登记"
    harness.feed(KIND_ADDED, f"{RUNTIME_DIR}/pyvenv.cfg")
    assert harness.watcher.is_under_runtime_ignore(f"{RUNTIME_DIR}/x.md") is True
    assert harness.vault.get_by_path_unfiltered(f"{RUNTIME_DIR}/pyvenv.cfg") is None
    assert harness.events == []
    assert target.exists(), "哨兵只被登记，不该被动过"


def test_哨兵_add_重复进来只warn一次(harness: _Harness, caplog: pytest.LogCaptureFixture) -> None:
    """重复登记那一格：第二次进来不再重复登记、也不再 warn。"""
    harness.write(f"{RUNTIME_DIR}/pyvenv.cfg", "[venv]")
    with caplog.at_level("WARNING", logger="canvas.asset_handlers"):
        harness.feed(KIND_ADDED, f"{RUNTIME_DIR}/pyvenv.cfg")
        first = len(caplog.records)
        harness.feed(KIND_ADDED, f"{RUNTIME_DIR}/pyvenv.cfg")
    assert first == 1
    assert len(caplog.records) == 1, "重复登记不该再打一条"


def test_哨兵_conda那一族登记到conda_meta之前(harness: _Harness) -> None:
    """`conda-meta/history` ⇒ 登记的是**它的父目录**（`toolkit/mylib`），不是 `toolkit`。

    Why 是父目录不是祖先：登记的粒度就是"这一层虚拟环境的根"，把 `toolkit` 整棵拉黑会
    顺手把用户自己放进去的正常文件也挡掉。
    """
    harness.write(f"{RUNTIME_DIR}/mylib/conda-meta/history", "x")
    harness.feed(KIND_ADDED, f"{RUNTIME_DIR}/mylib/conda-meta/history")
    assert harness.watcher.is_under_runtime_ignore(f"{RUNTIME_DIR}/mylib/x.md") is True
    assert harness.watcher.is_under_runtime_ignore(f"{RUNTIME_DIR}/other.md") is False
    assert harness.events == []


def test_哨兵_unlink_反注册并解冻(harness: _Harness) -> None:
    """`pyvenv.cfg` 被删 ⇒ 解冻那个目录。

    Why：删掉虚拟环境之后同一个目录名可能被拿去做正经事（整目录删掉再建同名目录、往里放
    正常文件）。不解冻，那些文件**永远**入不了册，而且是静默的。
    """
    harness.write(f"{RUNTIME_DIR}/pyvenv.cfg", "[venv]")
    harness.feed(KIND_ADDED, f"{RUNTIME_DIR}/pyvenv.cfg")
    assert harness.watcher.is_under_runtime_ignore(f"{RUNTIME_DIR}/x.md") is True, "前提"
    harness.feed(KIND_DELETED, f"{RUNTIME_DIR}/pyvenv.cfg")
    assert harness.watcher.is_under_runtime_ignore(f"{RUNTIME_DIR}/x.md") is False
    assert harness.events == []


def test_哨兵_删掉的不是pyvenv而是别的就不解冻(harness: _Harness) -> None:
    """反注册口**只认 `pyvenv.cfg` 一个文件名**（只判这一个）——

    conda 那一族没有对应的反注册，别按"两族对称"去补（补了就是发明语义）。
    """
    harness.write(f"{RUNTIME_DIR}/pyvenv.cfg", "[venv]")
    harness.feed(KIND_ADDED, f"{RUNTIME_DIR}/pyvenv.cfg")
    harness.feed(KIND_DELETED, f"{RUNTIME_DIR}/conda-meta/history")
    assert harness.watcher.is_under_runtime_ignore(f"{RUNTIME_DIR}/x.md") is True, "不该被解开"


def test_哨兵_没接监听宿主时只warn不静默(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """`runtime_ignore=None` 不是合法配置，是"没接监听器"——要留痕，不许静默吞掉。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    events: list[dict[str, Any]] = []
    handlers = AssetHandlers(Vault(ws), events.append, runtime_ignore=None)
    (ws / "toolkit").mkdir()
    (ws / "toolkit" / "pyvenv.cfg").write_text("[venv]", encoding="utf-8")
    with caplog.at_level("WARNING", logger="canvas.asset_handlers"):
        handlers.handle_vault_add(str(ws / "toolkit" / "pyvenv.cfg"), "toolkit/pyvenv.cfg")
    assert len(caplog.records) == 1, "没有宿主这条要留痕"
    assert events == []


# ── 三、add：stat 的三种出口 + ★ created 只在新建行时发 ────────────


def test_add_新建就入册并发created(harness: _Harness) -> None:
    """基线：真文件 + 真入册 ⇒ 一行、一条 `created`，且发的是行上那一份。"""
    harness.write("note.md")
    harness.feed(KIND_ADDED, "note.md")
    row = harness.vault.get_by_path("note.md")
    assert row is not None
    assert [event["type"] for event in harness.events] == [CHANGE_CREATED]
    assert harness.events[0]["row"]["path"] == "note.md"
    assert harness.events[0]["row"][ROW_FIELD_ID] == row[ROW_FIELD_ID]


def test_add_文件已经不在了就静默丢掉(harness: _Harness, caplog: pytest.LogCaptureFixture) -> None:
    """`ENOENT` 是常态不是异常：临时件被换掉之后紧跟着来的那条 add 就会看见。

    所以既不 warn、也不入册、更不发事件——连一条日志都不该有。
    """
    with caplog.at_level("DEBUG", logger="canvas.asset_handlers"):
        harness.feed(KIND_ADDED, "never-existed.md")
    assert harness.events == []
    assert harness.vault.get_by_path_unfiltered("never-existed.md") is None
    assert caplog.records == []


def test_add_EBUSY打盹100毫秒再试一次(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`EBUSY` 那一支：睡 100 ms 再 stat 一次，第二次成功就照常入册。"""
    target = harness.write("busy.md")
    fake_stat, calls = _stat_patch(target, errno.EBUSY, times=1)
    monkeypatch.setattr(os, "stat", fake_stat)
    harness.feed(KIND_ADDED, "busy.md")
    monkeypatch.undo()
    assert calls["n"] == 1
    assert harness.sleeps == [STAT_BUSY_RETRY_DELAY_MS / 1000.0], "打盹就是 100ms"
    assert harness.vault.get_by_path("busy.md") is not None
    assert [event["type"] for event in harness.events] == [CHANGE_CREATED]


def test_add_EBUSY重试还是没文件就放弃(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """重试之后拿到 `ENOENT` ⇒ 还是静默丢，只是白睡了一次。"""
    target = harness.write("busy-then-gone.md")
    fake_stat, calls = _stat_patch(target, errno.EBUSY, times=1)

    def stat_then_missing(path: Any, *args: Any, **kwargs: Any) -> Any:
        if Path(path) == target and calls["n"] == 1:
            calls["n"] = 2
            raise OSError(errno.ENOENT, os.strerror(errno.ENOENT), str(path))
        return fake_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", stat_then_missing)
    with caplog.at_level("WARNING", logger="canvas.asset_handlers"):
        harness.feed(KIND_ADDED, "busy-then-gone.md")
    monkeypatch.undo()
    assert harness.sleeps == [STAT_BUSY_RETRY_DELAY_MS / 1000.0]
    assert harness.events == []
    assert caplog.records == []


def test_add_其它stat错误只warn不入册(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """除 `ENOENT` / `EBUSY` 之外：打一条 warn 后丢——不许静默。"""
    target = harness.write("denied.md")
    fake_stat, _ = _stat_patch(target, errno.EACCES, times=1)
    monkeypatch.setattr(os, "stat", fake_stat)
    with caplog.at_level("WARNING", logger="canvas.asset_handlers"):
        harness.feed(KIND_ADDED, "denied.md")
    monkeypatch.undo()
    assert harness.sleeps == []
    assert harness.events == []
    assert len(caplog.records) == 1 and "stat failed" in caplog.records[0].getMessage()


def test_add_created只在新建行时发(harness: _Harness) -> None:
    """★ 二次入册命中已有行 ⇒ **一条事件都不发**（判的是 `outcome.inserted`）。

    不是漏发：`inserted` 为假只意味着"行还在"。实测里这一条挡掉了真事件里的幽灵
    （连续两次改名时内核补发的那条 add，见 live 那一半）。
    """
    harness.write("dup.md")
    harness.feed(KIND_ADDED, "dup.md")
    first_events = [event["type"] for event in harness.events]
    first_id = harness.vault.get_by_path("dup.md")[ROW_FIELD_ID]
    harness.feed(KIND_ADDED, "dup.md")
    assert first_events == [CHANGE_CREATED]
    assert [event["type"] for event in harness.events] == [CHANGE_CREATED], "第二次不该再发"
    assert harness.vault.get_by_path("dup.md")[ROW_FIELD_ID] == first_id, "行没被换掉"


def test_add_被拒只warn不发事件(harness: _Harness, caplog: pytest.LogCaptureFixture) -> None:
    """`rejected` 那一支：只 warn，不发事件、不入册。

    拿工作区外面的文件走这一支（`outside-workspace`，`src/canvas/vault.py` 的 `REJECT_OUTSIDE_WORKSPACE`）。
    """
    outside = harness.workspace.parent / "outside.md"
    outside.write_text("x", encoding="utf-8")
    with caplog.at_level("WARNING", logger="canvas.asset_handlers"):
        harness.feed(KIND_ADDED, "../outside.md")
    assert harness.events == []
    assert harness.vault.get_by_path_unfiltered("outside.md") is None
    assert any(REJECT_OUTSIDE_WORKSPACE in record.getMessage() for record in caplog.records)


def test_add_入册抛异常也回rejected不往上抛(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """兜底那一圈：`enroll_asset` 的契约是"不抛"，被破坏时也不许炸出去。

    Why 承重：这个函数跑在监听器的 emitter 线程上，异常炸上去死的是监听，不是这一次入册。
    """

    class _ThrowingVault(Vault):
        def enroll_asset(self, abs_path: Any, **kwargs: Any) -> EnrollOutcome:
            raise RuntimeError("boom")

    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "x.md").write_text("x", encoding="utf-8")
    events: list[dict[str, Any]] = []
    handlers = AssetHandlers(_ThrowingVault(ws), events.append)
    with caplog.at_level("ERROR", logger="canvas.asset_handlers"):
        outcome = handlers.handle_add(str(ws / "x.md"), "x.md")
    assert outcome.kind == ENROLL_KIND_REJECTED
    assert outcome.reason is not None and outcome.reason.startswith(ENROLL_THREW_PREFIX)
    assert events == []
    assert caplog.records, "吞了异常必须留痕"


def test_add_入册成功时那一格是enrolled(harness: _Harness) -> None:
    """`ENROLL_KIND_ENROLLED` 这一格存在的意义：`inserted` 与 `kind` 是两个判据，别混。"""
    harness.write("ok.md")
    outcome = harness.handlers.handle_add(str(harness.workspace / "ok.md"), "ok.md")
    assert outcome.kind == ENROLL_KIND_ENROLLED
    assert outcome.inserted is True


def test_清扫_入册前真的把过期配对清掉_表不留(harness: _Harness) -> None:
    """`purge_stale` 在**每次 add 处理时**跑。

    判别式是**表还剩几条**，不是行为面：过期条目本来就配不上（`take_fresh` 自己的新鲜
    判据会拒），所以不清扫时从"配没配上对"看不出任何差别——看得出的只有长度。没有这一句，
    被删掉的 inode 号会一直挂在表里（等一次复用），长跑工作区的表只增不减。
    ★ 这一条是 #57① 要求的"有牙"格：说不出"改坏了它会怎么红"的断言不算数。
    """
    harness.write("live.md")
    harness.handlers.pending_renames.record(7, 11, "gone.md")
    harness.clock.advance(RENAME_WINDOW_MS + 1)
    assert len(harness.handlers.pending_renames) == 1, "前提：过期的那条还在表里"
    harness.feed(KIND_ADDED, "live.md")
    assert len(harness.handlers.pending_renames) == 0, "入册前那一句清扫该把它清掉"


# ── 四、unlink 与延迟删除 ─────────────────────────────────────────


def test_unlink_排上宽限_回行上的身份(harness: _Harness) -> None:
    """三格取自**那一行**，不是现场 stat——文件已经没了，stat 不出来。"""
    harness.write("a.md")
    harness.feed(KIND_ADDED, "a.md")
    row = harness.vault.get_by_path("a.md")
    outcome = harness.handlers.handle_unlink("a.md")
    assert outcome.deleted is True
    assert outcome.asset_id == row[ROW_FIELD_ID]
    assert outcome.dev_id == row[ASSET_FIELD_DEV_ID]
    assert outcome.dev_id is not None, "身份是配对的钥匙，缺了就是配不上"
    assert outcome.inode == row[ASSET_FIELD_INODE]
    assert harness.timers.last.delay_ms == RENAME_GRACE_MS
    assert harness.events[-1]["type"] == CHANGE_CREATED, "排上宽限时还不发 removed"
    assert harness.types_of(CHANGE_REMOVED) == []


def test_unlink_路径上没行就什么都不做(harness: _Harness) -> None:
    """没这一行 ⇒ `deleted` 为假，也不排定时器。"""
    harness.write("stranger.md")
    outcome = harness.handlers.handle_unlink("stranger.md")
    assert outcome.deleted is False
    assert len(harness.timers.created) == 0
    assert harness.events == []


def test_unlink_软删的行不算数_不排定时器也不记配对(harness: _Harness) -> None:
    """查法是**过滤查**：走 `Vault.get_by_path`，SQL 只认 `soft_deleted_at IS NULL` 的行。

    判别式：同一条路径上那行是**软删**的时，删除事件不该当回事——**不排宽限定时器、
    也不记配对身份**。软删行是"资产面板 undo 一族已经点过删除"的那一行，不需要再来一次
    延迟删除；用未过滤查（`get_by_path_unfiltered`）会把这一行当活的，排上定时器 + 记下
    身份，5.5 秒后把它硬删掉。
    """
    harness.write("soft.md")
    harness.feed(KIND_ADDED, "soft.md")
    row = harness.vault.get_by_path("soft.md")
    assert harness.vault.mark_soft_deleted("soft.md", harness.clock.now_ms) is True
    assert harness.vault.get_by_path("soft.md") is None, "前提：过滤查已经看不见它"
    assert harness.vault.get_by_path_unfiltered("soft.md") is not None, "前提：它还在那个路径上"

    mark = harness.mark()
    outcome = harness.handlers.handle_unlink("soft.md")
    assert outcome.deleted is False
    assert harness.timers.created == [], "软删的行不该再排一次延迟删除"
    assert len(harness.handlers.pending_renames) == 0, "也不该进配对表"
    assert harness.since(mark) == []
    unfiltered = harness.vault.get_by_path_unfiltered("soft.md")
    assert unfiltered is not None and unfiltered[ROW_FIELD_ID] == row[ROW_FIELD_ID], "那一行没被动"


def test_unlink_同路径两次删除只留一个定时器(harness: _Harness) -> None:
    """先取消同路径旧定时器再排新的：两个定时器赛跑会把行删两次。"""
    harness.write("twice.md")
    harness.feed(KIND_ADDED, "twice.md")
    harness.handlers.handle_unlink("twice.md")
    harness.handlers.handle_unlink("twice.md")
    assert len(harness.handlers.pending_deletions) == 1
    assert [timer.cancelled for timer in harness.timers.created] == [True, False]


def test_延迟删除_到点硬删并强发removed(harness: _Harness) -> None:
    """宽限到点：**硬删**（不是软删）+ 发一条 `removed`。

    硬删的判据用未过滤查（`get_by_path_unfiltered`）——软删的行**仍在**那个路径上
    （`src/canvas/vault.py` 的 `Vault.get_by_path` 的 SQL 只是加了 `soft_deleted_at IS NULL`），所以它回 None 才是真没了。

    ★ **文件必须真删掉**：到点那道盘面复核（`_path_is_present`）问的就是"路径上还有东西吗"
    ——文件还在盘上时它什么都不做（那是"删掉再重建"那一格的判据）。
    """
    harness.write("gone.md")
    harness.feed(KIND_ADDED, "gone.md")
    harness.handlers.handle_unlink("gone.md")
    (harness.workspace / "gone.md").unlink()
    harness.timers.fire_all()
    assert harness.vault.get_by_path_unfiltered("gone.md") is None
    removed = harness.types_of(CHANGE_REMOVED)
    assert len(removed) == 1 and removed[0]["path"] == "gone.md"
    assert removed[0]["id"] is not None


def test_延迟删除_回调抛出来也进日志不留静默失败(
    harness: _Harness,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """定时器回调那一圈的兜底：整段函数体包在异常捕获里，异常落进本仓的 ERROR 日志。

    Why 承重：这一圈跑在**定时器自己的线程**上，异常逃出去只会被 `threading.excepthook`
    打到 stderr——那不是本仓的日志通道，也不带路径（#7：不许静默失败）。判别式：
    把 `get_by_path` 打成会抛的，到点回调**不许把异常冒出来**（冒出来这条用例就红），
    且必须留下一条带路径的 ERROR。这里包的就是延迟删除的整段函数体——覆盖面相同。
    """
    harness.write("boom.md")
    harness.feed(KIND_ADDED, "boom.md")
    harness.feed(KIND_DELETED, "boom.md")
    assert len(harness.timers.created) == 1

    def _throwing_get_by_path(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("库坏了")

    monkeypatch.setattr(harness.vault, "get_by_path", _throwing_get_by_path)
    with caplog.at_level("ERROR", logger="canvas.asset_handlers"):
        harness.timers.last.fire()
    messages = [record.getMessage() for record in caplog.records]
    assert any(
        "vault deferred delete failed" in message and "boom.md" in message for message in messages
    ), f"异常必须落进日志（实得 {messages!r}）"


def test_延迟删除_到点前换了一行就不删(harness: _Harness) -> None:
    """id 复核那一关：路径上换了一行就什么都不做。

    Why 承重：这是延迟删除**真正的保险**（前面那些 `cancel` 是及时的那一侧）。少了它，
    一次错过的取消就会删掉别人的行。
    """
    harness.write("a.md")
    harness.feed(KIND_ADDED, "a.md")
    old_id = harness.vault.get_by_path("a.md")[ROW_FIELD_ID]
    harness.handlers.handle_unlink("a.md")
    assert harness.timers.last.callback is not None, "前提：定时器已排上"
    harness.vault.delete_row_by_path("a.md")
    fresh = harness.vault.enroll_asset(str(harness.workspace / "a.md"))
    new_id = fresh.record[ROW_FIELD_ID]
    assert new_id != old_id, "前提：路径上确实换了一行"
    harness.timers.fire_all()
    still_there = harness.vault.get_by_path("a.md")
    assert still_there is not None and still_there[ROW_FIELD_ID] == new_id, "新那一行不该被删"
    assert harness.types_of(CHANGE_REMOVED) == []


def test_延迟删除_三次失败后第四次成功仍只发一次removed(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """重试阶梯 `[50, 200, 1000]`：睡三次、共试 4 次，成功只发一条。

    ★ 文件真删掉（同 `test_延迟删除_到点硬删并强发removed` 的注：到点先过盘面复核）。
    """
    harness.write("flaky.md")
    harness.feed(KIND_ADDED, "flaky.md")
    harness.handlers.handle_unlink("flaky.md")
    (harness.workspace / "flaky.md").unlink()
    real_delete = harness.vault.delete_row_by_path
    attempts = {"n": 0}

    def flaky_delete(rel_path: str) -> bool:
        attempts["n"] += 1
        if attempts["n"] <= len(DEFERRED_DELETE_RETRY_DELAYS_MS):
            raise OSError(errno.EBUSY, "locked")
        return real_delete(rel_path)

    monkeypatch.setattr(harness.vault, "delete_row_by_path", flaky_delete)
    harness.timers.fire_all()
    assert attempts["n"] == len(DEFERRED_DELETE_RETRY_DELAYS_MS) + 1, "共 4 次"
    assert harness.sleeps == [delay / 1000.0 for delay in DEFERRED_DELETE_RETRY_DELAYS_MS]
    assert [event["type"] for event in harness.events].count(CHANGE_REMOVED) == 1
    assert harness.vault.get_by_path_unfiltered("flaky.md") is None


def test_延迟删除_四次都失败也强发removed(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """四次全失败：打 error **并强发 `removed`**。

    不发的话 UI 上那一格会一直挂着一个盘上已经没有了的东西。
    ★ 文件真删掉（到点先过盘面复核；不然这一格在"盘面复核"那道闸上就返回了，
    重试阶梯根本进不去——那不是本用例要量的东西）。
    """

    def always_fail(rel_path: str) -> bool:
        raise OSError(errno.EBUSY, "locked")

    harness.write("stuck.md")
    harness.feed(KIND_ADDED, "stuck.md")
    harness.handlers.handle_unlink("stuck.md")
    (harness.workspace / "stuck.md").unlink()
    monkeypatch.setattr(harness.vault, "delete_row_by_path", always_fail)
    with caplog.at_level("ERROR", logger="canvas.asset_handlers"):
        harness.timers.fire_all()
    assert [event["type"] for event in harness.events].count(CHANGE_REMOVED) == 1
    assert caplog.records, "彻底失败必须留 error 痕"
    assert "forced" in caplog.records[-1].getMessage()
    assert harness.vault.get_by_path("stuck.md") is not None, "行还在（这就是要强发的原因）"


def test_延迟删除_取消之后到点不删(harness: _Harness) -> None:
    """取消之后那个定时器什么都不做——`cancel` 与 `set` 是同一个池里的同一把钥匙。"""
    harness.write("kept.md")
    harness.feed(KIND_ADDED, "kept.md")
    harness.handlers.handle_unlink("kept.md")
    assert harness.handlers.pending_deletions.cancel("kept.md") is True
    harness.timers.fire_all()
    assert harness.vault.get_by_path("kept.md") is not None
    assert harness.types_of(CHANGE_REMOVED) == []


def test_取消全部定时器(harness: _Harness) -> None:
    """`cancel_all_pending_deletions`：关闭扫用（2b-4 会调）。"""
    harness.write("a.md")
    harness.write("b.md")
    harness.feed(KIND_ADDED, "a.md")
    harness.feed(KIND_ADDED, "b.md")
    harness.handlers.handle_unlink("a.md")
    harness.handlers.handle_unlink("b.md")
    assert len(harness.handlers.pending_deletions) == 2
    harness.handlers.cancel_all_pending_deletions()
    assert len(harness.handlers.pending_deletions) == 0
    harness.timers.fire_all()
    assert harness.vault.get_by_path("a.md") is not None
    assert harness.vault.get_by_path("b.md") is not None


def test_重判_宽限内删掉重建_到点不删行_文件还在(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ **删掉再重建那一格：到点不删行**。

    旧行为：删掉一行 → **5.5 秒宽限之内**在原路径重建（**换 ino**）→ 到点照样把那一行
    **硬删**，而**文件还在盘上**。恢复版本正是这条路的日常触发器
    （`src/canvas/text_versions.py` 的 `TextVersion.restore` 的 `os.replace` 在 Windows 上＝目标先被报 `deleted`、新件随后
    `moved` 进来）——行一没，`text_document_versions` 的外键级联把该文档**整段版本史**一起清
    （会丢数据，`#64` 一分不让）。

    现行判据：宽限到点、在"重查 + 比 id"之后再问一次**盘面**——路径上还有东西 ⇒ 这一行的
    删除前提（"文件没了"）不成立 ⇒ 什么都不做。
    ⚠️ 这一句与 `handle_vault_add` 一侧**零关系**：add 侧仍然不取消宽限，
    裁决发生在到点那一刻（`_run_deferred_delete`）。**撤法**：删掉盘面复核那一句，回到"只比 id"。

    触发条件里 **"换 ino"是承重的**：号没换（内核复用了刚删掉的号）时，这次 add 会被配对
    提升成一次改名、顺手取消宽限，这一格就不成立。所以这里用
    `_ForcedInode` 强指定一个不同的号，并断言前提（配对**没**命中）。
    """
    target = harness.write("keep.md")
    harness.feed(KIND_ADDED, "keep.md")
    first = harness.vault.get_by_path("keep.md")
    first_ino = first[ASSET_FIELD_INODE]
    harness.feed(KIND_DELETED, "keep.md")
    assert len(harness.timers.created) == 1, "前提：宽限已经排上"

    target.unlink()
    harness.write("keep.md", "reborn")
    monkeypatch.setattr(os, "stat", _stat_with_inode(target, first_ino + 1))
    mark = harness.mark()
    harness.feed(KIND_ADDED, "keep.md")

    assert len(harness.handlers.pending_renames) == 1, "前提：换了 ino ⇒ 配对没命中"
    assert harness.since(mark, CHANGE_RENAMED) == [], "没配上对就不该有 renamed"
    assert harness.since(mark, CHANGE_CREATED) == [], "命中已有行 ⇒ 不发 created（这半与既定行为一致）"
    assert len(harness.timers.created) == 1, "add 侧不排定时器：宽限还是 unlink 那一只"

    harness.timers.last.fire()
    survived = harness.vault.get_by_path_unfiltered("keep.md")
    assert survived is not None, "★ 行还在（重判：盘上文件还在，删除的前提不成立）"
    assert survived[ROW_FIELD_ID] == first[ROW_FIELD_ID], "而且还是同一行（id 没变）"
    assert target.exists(), "文件也在盘上——这一格不允许把行删掉"
    assert harness.since(mark) == [], "什么都不做：不发 removed 也不发别的"


# ── 五、改名提升（跨目录与同目录走的是同一条路）────────────────────


def test_改名_行跟着走_id不变_发renamed带old_path(harness: _Harness) -> None:
    """删一侧记身份、加一侧配对 ⇒ 一条 `renamed`，行搬到新路径、**id 不变**。

    这条同时钉住"配对成功后旧行的延迟删除当场作废"（配对成功即取消旧行的定时器）
    ——不然 5.5 秒后那条行会被删掉，改名变成"搬过去又消失"。
    """
    harness.write("a.md")
    harness.feed(KIND_ADDED, "a.md")
    old_id = harness.vault.get_by_path("a.md")[ROW_FIELD_ID]
    mark = harness.mark()
    (harness.workspace / "a.md").rename(harness.workspace / "b.md")
    harness.feed(KIND_DELETED, "a.md")
    harness.feed(KIND_ADDED, "b.md")
    renamed = harness.types_of(CHANGE_RENAMED)
    assert len(renamed) == 1
    assert renamed[0]["old_path"] == "a.md"
    assert renamed[0]["row"]["path"] == "b.md"
    assert renamed[0]["row"]["name"] == "b.md", "name 也跟着换成 basename"
    assert renamed[0]["row"][ROW_FIELD_ID] == old_id
    assert harness.vault.get_by_path("a.md") is None
    harness.timers.fire_all()
    assert harness.vault.get_by_path("b.md") is not None, "那条延迟删除该被改名取消"
    assert harness.since(mark, CHANGE_REMOVED) == []
    assert harness.since(mark, CHANGE_CREATED) == [], "改名不是新建"


def test_改名_不动status与候选(harness: _Harness) -> None:
    """★ 落点是 `move_row_to_path`：**只动 `path` + `name`**。

    这是与 `rebind_to_orphan` 的分界线：那一手会强置 `status=active`、清掉候选。
    `move_row_to_path` 的 SQL **不碰**这两样——一个被改名搬走的 missing 行不该因此变成
    active（它本来就在等对账去认它）。将来若改成 `rebind_to_orphan`，红的正是这一条。
    """
    harness.write("a.md")
    harness.write("other.md")
    harness.feed(KIND_ADDED, "a.md")
    harness.feed(KIND_ADDED, "other.md")
    row = harness.vault.get_by_path("a.md")
    other = harness.vault.get_by_path("other.md")
    harness.vault.mark_missing(row[ROW_FIELD_ID], FIXED_NOW_MS)
    harness.vault.set_candidate(row[ROW_FIELD_ID], other[ROW_FIELD_ID], "other.md", FIXED_NOW_MS)
    before = harness.vault.get_by_path("a.md")
    assert before["status"] == ASSET_STATUS_MISSING, "前提：先摆成 missing + 挂着候选"
    (harness.workspace / "a.md").rename(harness.workspace / "b.md")
    harness.feed(KIND_DELETED, "a.md")
    harness.feed(KIND_ADDED, "b.md")
    after = harness.vault.get_by_path("b.md")
    assert after[ROW_FIELD_ID] == row[ROW_FIELD_ID]
    assert after["status"] == ASSET_STATUS_MISSING, "改名不该把它激活"
    assert after["candidate_asset_id"] == other[ROW_FIELD_ID], "改名不该清候选"
    assert after["candidate_path"] == "other.md"
    assert ASSET_STATUS_ACTIVE != ASSET_STATUS_MISSING  # 两个字面量不是同一个


def test_改名_新路径被占只warn不发事件(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    """`path-taken` 是那个 UNIQUE 撞车的捕获分支：warn 后返回。

    不发事件、也不删旧行——下一次全量对账会发现盘上多了一个文件（它本来就该走去）。
    """
    harness.write("a.md")
    harness.write("b.md")
    harness.feed(KIND_ADDED, "a.md")
    harness.feed(KIND_ADDED, "b.md")
    occupant = harness.vault.get_by_path("b.md")
    with caplog.at_level("WARNING", logger="canvas.asset_handlers"):
        harness.handlers.handle_rename("a.md", "b.md")
    assert harness.types_of(CHANGE_RENAMED) == []
    assert harness.vault.get_by_path("a.md") is not None, "旧行要留着"
    assert harness.vault.get_by_path("b.md")[ROW_FIELD_ID] == occupant[ROW_FIELD_ID]
    assert caplog.records and "updatePath failed" in caplog.records[0].getMessage()


def test_改名_旧路径没行就静默返回(harness: _Harness) -> None:
    """按旧路径查不到行 ⇒ 静默返回，不报错、不发事件。"""
    harness.write("ghost.md")
    harness.handlers.handle_rename("ghost.md", "elsewhere.md")
    assert harness.events == []


def test_改名_配对窗口过了就当新建_旧行随后被删(harness: _Harness) -> None:
    """过了 5 s 的配对窗口：同一次改名退化成"新建 + 5.5 秒后删旧行"。

    这是**配对窗口的代价**，不是 bug：窗口的存在就是为了防"inode 被复用"（`purge_stale`
    的 why）。两行的 id 不同是必然的——这条路上没有别的判据可用。
    """
    harness.write("a.md")
    harness.feed(KIND_ADDED, "a.md")
    old_id = harness.vault.get_by_path("a.md")[ROW_FIELD_ID]
    (harness.workspace / "a.md").rename(harness.workspace / "b.md")
    harness.feed(KIND_DELETED, "a.md")
    mark = harness.mark()
    harness.clock.advance(RENAME_WINDOW_MS + 1)
    harness.feed(KIND_ADDED, "b.md")
    assert harness.types_of(CHANGE_RENAMED) == []
    created = harness.since(mark, CHANGE_CREATED)
    assert len(created) == 1 and created[0]["row"]["path"] == "b.md"
    assert created[0]["row"][ROW_FIELD_ID] != old_id, "窗口过了就配不上，只能当新行"
    harness.timers.fire_all()
    assert harness.vault.get_by_path("a.md") is None
    assert [event["path"] for event in harness.types_of(CHANGE_REMOVED)] == ["a.md"]


# ── 六、change：四步与三分支 ──────────────────────────────────────


def test_change_没行就return(harness: _Harness) -> None:
    """★ 头号判据：我们自己没登记过的路径被改了，**什么都不做**。

    少了这一句，任何一条 `change` 都能凭空入册——工作区里那些被忽略的文件会从这条门
    钻进来。
    """
    harness.write("stranger.md")
    harness.feed(KIND_MODIFIED, "stranger.md")
    assert harness.events == []
    assert harness.vault.get_by_path_unfiltered("stranger.md") is None


def test_change_文件不在了就静默返回(harness: _Harness, caplog: pytest.LogCaptureFixture) -> None:
    """`ENOENT` 静默：这是"刚被删"的常态，不该报错。"""
    harness.write("a.md")
    harness.feed(KIND_ADDED, "a.md")
    (harness.workspace / "a.md").unlink()
    with caplog.at_level("WARNING", logger="canvas.asset_handlers"):
        harness.feed(KIND_MODIFIED, "a.md")
    assert harness.types_of(CHANGE_UPDATED) == []
    assert caplog.records == []


def test_change_其它stat错误只warn(harness: _Harness, caplog: pytest.LogCaptureFixture) -> None:
    """除 `ENOENT` 之外打一条 warn 后返回。"""
    target = harness.write("a.md")
    harness.feed(KIND_ADDED, "a.md")
    fake_stat, _ = _stat_patch(target, errno.EACCES, times=1)
    with caplog.at_level("WARNING", logger="canvas.asset_handlers"):
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(os, "stat", fake_stat)
            harness.feed(KIND_MODIFIED, "a.md")
    assert harness.types_of(CHANGE_UPDATED) == []
    assert caplog.records and "onChange stat failed" in caplog.records[0].getMessage()


def test_change_哈希变了就刷指纹(harness: _Harness) -> None:
    """哈希与行上那份不同 ⇒ `update_fingerprint`：size/mtime/哈希三格都刷。"""
    target = harness.write("a.md", "第一版")
    harness.feed(KIND_ADDED, "a.md")
    target.write_text("第二版，字节数不一样", encoding="utf-8")
    harness.feed(KIND_MODIFIED, "a.md")
    row = harness.vault.get_by_path("a.md")
    assert row[ROW_FIELD_QUICK_HASH] == _quick_hash(target)
    assert row["fileSize"] == target.stat().st_size
    assert row["updated_at"] == harness.clock.now_ms, "写的那一格用的是注入的钟"
    assert [event["type"] for event in harness.events][-1] == CHANGE_UPDATED


def test_change_哈希没变就只touch(harness: _Harness) -> None:
    """★ 哈希没变 ⇒ `touch_modified`——**只**刷 size/mtime/`updated_at`。

    这一支就是"外部改动要碰那一行"的落点；`touch_modified` 的时钟走 `Vault` 的
    **可注入缝** `_now_ms`（这一格收成参数正是为了让缝继续有效），所以这里打桩打在
    **实例的那一格**上。
    打桩点必须落在实例的 `_now_ms` 上——`touch_modified` 读的是实例缝，不是模块函数。
    """
    target = harness.write("a.md", "内容不动")
    harness.feed(KIND_ADDED, "a.md")
    row_id = harness.vault.get_by_path("a.md")[ROW_FIELD_ID]
    stale_ms = FIXED_NOW_MS - 60_000
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(harness.vault, "_now_ms", lambda: stale_ms)
        assert harness.vault.touch_modified(row_id, target.stat().st_size, 1) is True
    assert harness.vault.get_by_path("a.md")["updated_at"] == stale_ms, "前提：先摆成旧的"
    harness.feed(KIND_MODIFIED, "a.md")
    row = harness.vault.get_by_path("a.md")
    assert row["updated_at"] > stale_ms, "touch 就是要把这一格推新"
    assert row[ROW_FIELD_QUICK_HASH] == _quick_hash(target), "哈希那一格不动"
    assert [event["type"] for event in harness.events][-1] == CHANGE_UPDATED


def test_change_哈希算不出来就清空那一格(harness: _Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    """算不出哈希 ⇒ 清掉**陈旧**的 `quick_hash` + 刷 size/mtime。

    本仓没有 `clear_quick_hash` 这个写口，这一支用
    `update_fingerprint(..., {"quickHash": None})` 顶——落出来的 SQL 逐格相同。

    第二段是**这一支的判别力所在**：当行上的哈希**已经**是 None 时，`elif existing != quick`
    不再成立，只有 `if quick is None` 这一支能接住它。若把这一支改成什么都不写，正是靠
    第二段的 `updated_at == 注入钟` 才红（改走 else 会落到 `touch_modified`，那一手读的是
    墙上钟，写不出注入值）。
    """
    target = harness.write("a.md", "内容")
    harness.feed(KIND_ADDED, "a.md")
    assert harness.vault.get_by_path("a.md")[ROW_FIELD_QUICK_HASH] is not None, "前提：本来有哈希"

    def boom(path: Any) -> str:
        raise OSError(errno.EACCES, "denied")

    monkeypatch.setattr("canvas.asset_handlers._quick_hash", boom)
    # 第一段：陈旧哈希还在 ⇒ 清掉它。
    target.write_text("换了内容，长度也不一样", encoding="utf-8")
    harness.feed(KIND_MODIFIED, "a.md")
    row = harness.vault.get_by_path("a.md")
    assert row[ROW_FIELD_QUICK_HASH] is None, "陈旧哈希必须清掉（不然它永远对不上）"
    assert row["fileSize"] == target.stat().st_size, "size 还是要刷"
    assert row["updated_at"] == harness.clock.now_ms
    assert [event["type"] for event in harness.events][-1] == CHANGE_UPDATED
    # 第二段：行上已经是 None，再改一次仍要走"算不出来"那一支（不是 touch 那一支）。
    harness.clock.advance(1_234)
    target.write_text("又换了内容，再长一点", encoding="utf-8")
    harness.feed(KIND_MODIFIED, "a.md")
    again = harness.vault.get_by_path("a.md")
    assert again[ROW_FIELD_QUICK_HASH] is None
    assert again["updated_at"] == harness.clock.now_ms, "这一支写的是注入钟（touch 会写墙上钟）"
    assert again["fileSize"] == target.stat().st_size


def test_change_发的是重查后的行(harness: _Harness) -> None:
    """发出去的是**重查**那一份，不是手里这份参数。

    库里可能已经被别的路径写过——发参数就是把一份可能过期的快照推给画布。
    """
    target = harness.write("a.md", "内容")
    harness.feed(KIND_ADDED, "a.md")
    target.write_text("换了内容", encoding="utf-8")
    harness.feed(KIND_MODIFIED, "a.md")
    fresh = harness.vault.get_by_path("a.md")
    assert harness.types_of(CHANGE_UPDATED)[-1]["row"] == fresh
    assert harness.types_of(CHANGE_UPDATED)[-1]["row"][ROW_FIELD_QUICK_HASH] == _quick_hash(target)


def test_change_默认钟是墙上钟(harness: _Harness) -> None:
    """默认钟（不注入时）就是 `vault._now_ms`。

    注入只是为了用例能摆边界；生产那一路写进 `updated_at` 的必须是真时间。判据用宽容差
    （60 s 是三个数量级的余量），不与机器快慢相关。
    """
    target = harness.write("a.md", "内容")
    harness.feed(KIND_ADDED, "a.md")
    target.write_text("换了内容", encoding="utf-8")
    handlers = AssetHandlers(harness.vault, harness.events.append)
    handlers.handle_change(str(target), "a.md")
    row = harness.vault.get_by_path("a.md")
    assert abs(row["updated_at"] - round(time.time() * 1000)) < 60_000


# ── 七、事件入口：四种 kind 各自去哪 ───────────────────────────────


def test_事件入口_moved先删后加_一条renamed(harness: _Harness) -> None:
    """原生 `moved` 拆成"先删（记身份）后加（提升）"——顺序承重，反了会多出一行幽灵。"""
    harness.write("a.md")
    harness.feed(KIND_ADDED, "a.md")
    old_id = harness.vault.get_by_path("a.md")[ROW_FIELD_ID]
    mark = harness.mark()
    (harness.workspace / "a.md").rename(harness.workspace / "b.md")
    harness.feed(KIND_MOVED, "a.md", dest="b.md")
    renamed = harness.types_of(CHANGE_RENAMED)
    assert len(renamed) == 1 and renamed[0]["old_path"] == "a.md"
    assert renamed[0]["row"][ROW_FIELD_ID] == old_id
    assert harness.since(mark, CHANGE_CREATED) == []
    assert harness.since(mark, CHANGE_REMOVED) == []
    harness.timers.fire_all()
    assert harness.vault.get_by_path("b.md") is not None


def test_事件入口_moved目标在工作区外只走删除(harness: _Harness) -> None:
    """目标在工作区外（`dest_*` 为空）⇒ 文件离开了工作区，它在库里的行按删除处置。

    ★ **真把文件搬出工作区**（到点那道盘面复核要求"路径上确实没东西了"；
    只喂事件不带盘面变化的那一版量不到这条路的落点）。
    """
    harness.write("a.md")
    harness.feed(KIND_ADDED, "a.md")
    (harness.workspace / "a.md").replace(harness.workspace.parent / "outside.md")
    harness.feed(KIND_MOVED, "a.md")
    assert harness.types_of(CHANGE_REMOVED) == []
    assert len(harness.timers.created) == 1, "走的是删除那一半：排上宽限"
    harness.timers.fire_all()
    assert [event["path"] for event in harness.types_of(CHANGE_REMOVED)] == ["a.md"]


def test_事件入口_未知kind丢掉(harness: _Harness) -> None:
    """没见过的 kind：只留一条 debug，不做任何动作（防御那一格）。"""
    harness.write("a.md")
    harness.feed("dir-created", "a.md")
    assert harness.events == []
    assert harness.vault.get_by_path_unfiltered("a.md") is None


def test_事件入口_不是AssetEvent就warn丢掉(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    """回调口谁都能喂错东西（2b-3 的闸、2b-4 的接线、用例）：warn + 丢，不许炸。"""
    with caplog.at_level("WARNING", logger="canvas.asset_handlers"):
        harness.handlers.handle_event({"kind": KIND_ADDED, "path": "a.md"})
    assert harness.events == []
    assert caplog.records, "喂错东西要留痕"


def test_事件入口_反转顺序_会退化成created加removed(harness: _Harness) -> None:
    """★ 暴露面：`added` 先于 `deleted` 到达时，配对配不上，退化成"新建 + 删旧行"。

    本机跨目录改名通常是**先删后加**；但两个目录的事件是两个批次，**顺序不是内核保证的**。
    这条路上没有 `moved`，顺序依赖是既有的暴露面，不是 handler 的 bug——真要修是加一套
    "新行身份回填"，那是新设计，不在本项范围内。
    """
    harness.write("a.md")
    harness.feed(KIND_ADDED, "a.md")
    old_id = harness.vault.get_by_path("a.md")[ROW_FIELD_ID]
    (harness.workspace / "a.md").rename(harness.workspace / "b.md")
    mark = harness.mark()
    harness.feed(KIND_ADDED, "b.md")  # 反了：先加
    harness.feed(KIND_DELETED, "a.md")
    created = harness.since(mark, CHANGE_CREATED)
    assert [event["row"]["path"] for event in created] == ["b.md"]
    assert created[0]["row"][ROW_FIELD_ID] != old_id, "新行拿了新 id（这就是代价）"
    harness.timers.fire_all()
    assert [event["path"] for event in harness.types_of(CHANGE_REMOVED)] == ["a.md"]


def test_闸在里面没有座位_可以在门口整条丢掉(harness: _Harness) -> None:
    """2b-3 的两道闸（写完成 / 回声抑制）在**门口外面**，handler 里没有它们的座位。

    这条钉的是"注入点够用"：把 `handle_event` 包一层就能整条丢掉，且丢掉的条目不留痕
    （不入册、不排队、不发事件）——闸要是漏进来了，这里会看到副作用。
    """
    harness.write("echo.md")
    dropped: list[AssetEvent] = []

    def gated(event: AssetEvent) -> None:
        if event.posix_relative == "echo.md":
            dropped.append(event)
            return
        harness.handlers.handle_event(event)

    harness.handlers.handle_event = gated  # type: ignore[method-assign]
    harness.handlers.handle_event(
        AssetEvent(
            kind=KIND_ADDED,
            posix_relative="echo.md",
            absolute_path=str(harness.workspace / "echo.md"),
        )
    )
    assert len(dropped) == 1
    assert harness.events == []
    assert harness.vault.get_by_path_unfiltered("echo.md") is None
    assert len(harness.timers.created) == 0


# ── 八、硬删的前提（哨兵：软删复活那条路仍然不可达）─────────────────


def _src_python_files() -> list[Path]:
    return sorted((Path(__file__).resolve().parents[2] / "src").rglob("*.py"))


def test_哨兵_软删复活那条路仍然不可达() -> None:
    """宽限到点 = **硬删**的前提，两条腿都在源码里钉着。

    硬删之所以成立，是因为软删那条路**不可达**：复活门 `clear_soft_delete` 全仓
    **零定义**（`src/canvas/undo.py` 的 `TrashBuffer._try_clear_soft_delete` 里调用它的那一句永远跑不起来），
    而所有 `TrashBuffer` 构造点给 `assets` 传的都是 None（`src/canvas/undo.py` 的 `trash_buffer` 单例只传
    `trash=`）。本条一旦红，说明有别的模块给这两样接上了线 ⇒ 这条硬删前提必须重开。
    """
    constructions: list[tuple[str, int, str | None]] = []
    definitions: list[tuple[str, int]] = []
    for path in _src_python_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and _called_name(node.func) == "TrashBuffer":
                assets_kw = next((kw for kw in node.keywords if kw.arg == "assets"), None)
                value = None
                if assets_kw is not None:
                    value = "None" if _is_none_literal(assets_kw.value) else ast.unparse(assets_kw.value)
                constructions.append((path.name, node.lineno, value))
            if isinstance(node, ast.FunctionDef) and node.name == "clear_soft_delete":
                definitions.append((path.name, node.lineno))
    assert constructions, "扫不到构造点 = 这条哨兵什么都没测"
    assert definitions == [], f"复活门有定义了：{definitions} ⇒ 软删那条路活了"
    for name, lineno, value in constructions:
        assert value in (None, "None"), f"{name}:{lineno} 给 assets 传了非空值：{value}"
    assert TrashBuffer().assets is None


def _called_name(func: ast.expr) -> str | None:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _is_none_literal(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is None
