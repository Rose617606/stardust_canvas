"""2b 接线的两半：**链的形状**与**生命周期**（`server/entry.py` 的 `WatcherSubscription`）。

这一文件是"零件之外的账"——三个件（`AssetWatcher` / `AssetEventGate` / `AssetHandlers`）各自
有单测，这里只钉它们**串起来之后**才成立的东西：

| 这一半守什么 | 判据 |
|---|---|
| 链是**一条线**（监听 → 两道闸 + 写完成闸 → 三个 handler） | 真写一个文件：落成一行、且 `created` 在 200 ms 静默窗**之后**才出来（绕开闸就会提前） |
| 停监听**等"在飞事件"**（`_drain_in_flight`：拿到锁 + 待发表为空） | 被按住的那条在 `dispose()` 之后照样落库；且 `dispose` 真的等了（下界时间） |
| 停监听**不切断**正在 handler 里跑的那一条 | 把 emit 卡住（handler 的最后一句话在闸的锁里）：`dispose` 在另一个线程里**回不来**，放行之后才收尾 |
| 一条链只装一次 | 模块级那一份是单例；`src/` 里三个构造器**只在一处**被调用 |
| 起不来**不降级** | 收掉半截链并抛 `RuntimeError`（不静默降级） |

**这四条各自的刀刃（撤掉什么会红）**：

| 用例 | 撤掉它就红的那一行 |
|---|---|
| `test_真写一个文件_…` | 把 `gate` 从链里摘掉（`on_event` 直连 handler）——`created` 会早于 200 ms |
| `test_dispose_等在飞事件_被按住的那条照样落库` | `dispose()` 里的 `_drain_in_flight()`（那一条会被写完成闸丢掉） |
| `test_dispose_不切断正在handler里跑的那一条` | 把闸整个从 `dispose()` 里去掉（只删任一半不红，见该用例 docstring） |
| `test_dispose_清回声表_并取消待删定时器` | `cancel_all_pending_deletions()`（定时器留着）或 `reset_volatile_watcher_state()`（表留着），两条独立 |
| `test_起不来时_收掉半截链并抛错` | 把那个 `raise` 换成 warn（起不来就静默跑） |
| `test_再起一次_返回的是同一份` | 去掉单例判断（同一个工作区两条链） |
| `test_监听链三件在src里只有一个装配点` | 别处也 `AssetWatcher(...)` / `AssetEventGate(...)` / `AssetHandlers(...)` |
| `test_事件出口_只记一笔debug` | 出口按"四种载荷各有各的键"写死（`removed` 没有 `row`，会 `KeyError`） |

**为什么 (b) 那条自己喂事件、不等真监听**：真监听那条路上，内核事件是由 watchdog 的
**dispatcher 线程**交给 handler 的，而"卡住的 emit"会连带把 dispatcher 堵住 ⇒ `watcher.stop()`
的 `join()` 也会等——那条用例就红不到"锁是不是同一把"上（会红在 `join` 上）。手工喂一条
（走 `_on_raw_event`，也就是监听器真正会走的那一格）之后，锁的持有者只剩**定时器线程**，
`stop()` 立刻返回 ⇒ 剩下的等就是接线自己那一手。**这不是绕过实现**：喂事件的那一格就是
生产路径上的一格（`AssetWatcher._emit` → `on_event`）。

**没有单元牙的那一格（#57③）**：「生产上 boot 顺序真的是先监听后全扫」——
本项目把次序钉在 `test_entry_boot.py::test_main_按…次序`（`labels` 的次序）；**运行期**那一次
要起服务 → 建一个文件 → 看它落库才算数。
"""

from __future__ import annotations

import ast
import logging
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from canvas.asset_watcher import KIND_ADDED, AssetEvent
from canvas.vault import Vault
from server import entry

_SOURCE_ROOT = Path(__file__).resolve().parents[2] / "src"

# 真监听是异步的，常数等待在慢机器上假红 ⇒ 一律宽松超时 + 提早返回（与 `tests/canvas/`
# 那两条 `_live` 用例同一个口径）。
LIVE_TIMEOUT_S = 20.0

# 写完成闸的静默窗是 200 ms（`AWAIT_WRITE_FINISH_STABILITY_THRESHOLD_MS`）。下界取 150 ms：
# 比它短就说明那条事件**没有过闸**（闸从"第一次看见"起算，200 ms 之内不可能放行）。
HOLD_FLOOR_S = 0.15

# "dispose 本来早该回来了"的观察窗：卡住的那条事件是 200 ms 静默窗之后放行的，
# 这一窗必须**大于** 200 ms，否则"没回来"可能只是"还没轮到它"。
DISPOSE_SHOULD_HAVE_RETURNED_S = 0.6

# 监听链三件（`EchoSuppression` 不在里面：闸自己有一个默认构造点，
# `asset_event_gate.py` 的 `echo if echo is not None else EchoSuppression(...)`——
# 那一格的"唯一"本来就不成立，钉它是钉假账）。
_LISTENER_CONSTRUCTORS = frozenset({"AssetWatcher", "AssetEventGate", "AssetHandlers"})


def _wait_for(predicate: Callable[[], bool], *, timeout_s: float = LIVE_TIMEOUT_S) -> bool:
    """轮询到条件成立（Why 轮询：真监听是异步的，`sleep` 一个常数在慢机器上假红）。"""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


def _types(events: list[dict[str, Any]]) -> list[str]:
    return [event["type"] for event in events]


class _RecordCatcher(logging.Handler):
    """把 `server.entry` 的日志记录收进一个 list（两处断言日志的用例共用）。

    Why 不用 `caplog`：那要 pytest 的日志插件把 handler 挂在 root 上，而 `server/entry.py`
    的 logger 有自己的传播规则；直接挂一个 handler 在同一个 logger 上，"这句话到底发出来
    没有"就不经过任何中间配置。
    """

    def __init__(self, records: list[str]) -> None:
        super().__init__(level=logging.DEBUG)
        self._records = records

    def emit(self, record: logging.LogRecord) -> None:
        self._records.append(record.getMessage())


def _catcher(records: list[str]) -> logging.Handler:
    return _RecordCatcher(records)


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """一个真工作区目录（监听要能打开它；`Vault` 要能往里建索引）。"""
    root = tmp_path / "ws"
    root.mkdir()
    return root


@pytest.fixture
def make_chain(
    workspace: Path,
) -> Iterator[Callable[..., tuple[entry.WatcherSubscription, Vault, list[dict[str, Any]]]]]:
    """造一条**真链**：真监听 + 真 `Vault` + 真闸。teardown 一定会 `dispose` 掉。

    `emit` 不给就落进 `events`（用例看它）；给的话用例自己接（"卡住"那一条要用）。
    Why teardown 一定要收：`dispose()` 是幂等的，漏掉它就是把一个监听线程留在进程里，
    下一条用例会红在"为什么多了个监听"上。
    """
    made: list[entry.WatcherSubscription] = []

    def _make(*, emit: Callable[[dict[str, Any]], None] | None = None) -> tuple[
        entry.WatcherSubscription, Vault, list[dict[str, Any]]
    ]:
        events: list[dict[str, Any]] = []
        vault = Vault(workspace)
        subscription = entry.WatcherSubscription(
            workspace, vault, emit=events.append if emit is None else emit
        )
        made.append(subscription)
        return subscription, vault, events

    yield _make
    for subscription in made:
        subscription.dispose()


@pytest.fixture(autouse=True)
def _no_leaked_global_subscription() -> Iterator[None]:
    """模块级那一份（`entry._subscription`）不许活过用例——它是进程单例。"""
    yield
    entry.dispose_workspace_watcher()


class _Host:
    """`app.state.canvas_service` 的最小替身：接线只从它取 `workspace_dir` 与 `vault`。"""

    def __init__(self, workspace_dir: Path, vault: Any) -> None:
        self.workspace_dir = workspace_dir
        self.vault = vault


# ══════════════════════════════════════════════════════════════════
# 一、链的形状：真写一个文件，走完闸落成一行
# ══════════════════════════════════════════════════════════════════


def test_真写一个文件_走完闸落成一行_且created在那200ms之后(
    workspace: Path, make_chain: Callable[..., Any]
) -> None:
    """链的**行为**判据：一个真文件 → 库里一行 + 一条 `created`（2b-2 拼的形状）。

    ★ 同时钉住"闸**在这条路上**"：`created` 不能早于 150 ms。正常过闸是 **0.250 / 0.259 s**，
    把 `_on_raw_event` 改成直连 handler（绕开闸）是 **0.018 / 0.017 s**（探测脚本（不入本仓）`
    measure_bypass_elapsed.py`）——这一条当场红。绕开闸还会连带
    丢掉"按路径去重"（一次写入会先 `created` 再 `updated`），所以那一次红可能红在上一句，
    两句都是这条链该有的行为。
    """
    subscription, vault, events = make_chain()
    subscription.start()
    assert subscription.is_alive(), "监听线程没起来"

    marked = time.monotonic()
    (workspace / "a.md").write_text("hello", encoding="utf-8")

    assert _wait_for(lambda: bool(events)), "写了文件却一条事件都没有"
    elapsed = time.monotonic() - marked
    assert vault.get_by_path("a.md") is not None, "事件到了库却没落行"
    assert _types(events) == ["created"], f"第一次该只发 created：{_types(events)}"
    assert elapsed >= HOLD_FLOOR_S, (
        f"created 只用了 {elapsed:.3f}s 就出来了——写完成闸不在这条路上（200 ms 静默窗被绕开）"
    )


def test_壳起之前就在盘上的文件_不发事件(workspace: Path, make_chain: Callable[..., Any]) -> None:
    """等价 `ignoreInitial: true`：预置的那批由 ① 全扫收，不由事件收（两条路各管一段）。

    Why 值得在这里再钉一次（2b-1 已有）：这一条是"先起监听、后全扫"**安全**的前提——
    若监听会给预置文件补事件，"先监听"就会在启动期灌一批与全扫重复的 `created` 进来。
    """
    (workspace / "已有.md").write_text("在起监听之前就在盘上", encoding="utf-8")
    subscription, vault, events = make_chain()
    subscription.start()

    time.sleep(0.6)  # 足够长的一条窗：有事件早该到了
    assert events == [], f"预置文件不该发事件：{_types(events)}"
    assert vault.get_by_path("已有.md") is None, "预置文件也不该被事件入册（那是全扫的活）"


# ══════════════════════════════════════════════════════════════════
# 二、★ dispose 等"在飞事件"
# ══════════════════════════════════════════════════════════════════


def test_dispose_等在飞事件_被按住的那条照样落库(workspace: Path, make_chain: Callable[..., Any]) -> None:
    """★★ 本包最硬的一格：`dispose()` 不能把**已经被收下**的事件丢掉。

    判据（两条一起才算数）：被写完成闸按住的那条事件在 `dispose()` 返回之后**照样落库**，
    且 `dispose()` 花的时间不短于剩下的静默窗（真等了，不是碰巧那条刚好放行了）。

    为什么"投一条手工事件"能代表在飞：那条路径就是生产路径（`_on_raw_event` 就是
    `AssetWatcher` 的 `on_event`）——只是把"内核什么时候给"换成"我现在就给"，让这一格
    不再靠时序运气（真写文件的版本在 `test_真写一个文件_…` 里）。

    **牙齿**：`dispose()` 里去掉 `_drain_in_flight()` → 写完成闸当场把那一条丢掉
    （`dispose` 是终态，它 `_cancel_pending` + `clear`），库里没有行、`events` 是空的。
    """
    # 先落盘：这条事件才 stat 得到（不然闸里那条永远不放行，用例会红在 drain 超时上）。
    (workspace / "held.md").write_text("在起监听之前就在盘上", encoding="utf-8")
    subscription, vault, events = make_chain()
    subscription.start()

    subscription._on_raw_event(
        AssetEvent(
            kind=KIND_ADDED,
            posix_relative="held.md",
            absolute_path=str(workspace / "held.md"),
        )
    )
    assert subscription.in_flight_paths() == frozenset({"held.md"}), "没按住在飞事件，这条用例没咬住靶子"

    marked = time.monotonic()
    subscription.dispose()
    elapsed = time.monotonic() - marked

    assert vault.get_by_path("held.md") is not None, "被按住的那条事件在 dispose 里被丢了"
    assert _types(events) == ["created"], f"该发一条 created：{_types(events)}"
    assert elapsed >= HOLD_FLOOR_S, (
        f"dispose 只用了 {elapsed:.3f}s 就回来了——它没等那条在飞事件（是那条刚好放行了吗？）"
    )
    assert subscription.in_flight_paths() == frozenset(), "收完之后表该是空的"


def test_dispose_不切断正在handler里跑的那一条(workspace: Path, make_chain: Callable[..., Any]) -> None:
    """★★ `dispose()` 要等**正在跑**的那一条跑完，不是只等"表里还有"。

    做法：把 `emit` 卡住。它是 handler 的最后一句话，而且整条 handler 跑在**闸那把锁**里
    （2b-3：连下游投递都在临界区）⇒ emit 卡住 == 那条事件在飞。

    判据：卡住期间 `dispose()`（另一个线程里）**回不来**；放行之后它收尾。
    卡住的那 200 ms 静默窗之后是**定时器线程**在放行——监听线程停在原地（喂的是手工事件，
    见模块 docstring 的 why），所以"回不来"只可能是接线自己那一手，不是 `join()` 顺手等的。

    **牙齿**：把闸**整个**从 `dispose()` 里去掉（既不排空、
    也不关闸）→ 第一条断言红（`dispose` 当场返回）。

    **另一半行为（免得把这一格当成"锁的哨兵"）**：只去掉**任一半**都不红——
    只删 `_drain_in_flight()`，或只把闸换成一把私锁，`gate.dispose()` 自己也会在这把锁上
    等 ⇒ 两条路互为备份，这一格量的是"`dispose` 走没走闸"，不是"锁是不是同一把"。
    「同一把锁」那一格由 `asset_event_gate.py` 自己的用例钉（2b-3）。
    """
    (workspace / "blocked.md").write_text("在起监听之前就在盘上", encoding="utf-8")
    released = threading.Event()
    entered = threading.Event()
    events: list[dict[str, Any]] = []

    def _blocking_emit(event: dict[str, Any]) -> None:
        entered.set()
        released.wait(LIVE_TIMEOUT_S)
        events.append(event)

    subscription, vault, _ = make_chain(emit=_blocking_emit)
    subscription.start()
    subscription._on_raw_event(
        AssetEvent(
            kind=KIND_ADDED,
            posix_relative="blocked.md",
            absolute_path=str(workspace / "blocked.md"),
        )
    )
    assert entered.wait(LIVE_TIMEOUT_S), "事件没走到 handler 的 emit 上"
    assert vault.get_by_path("blocked.md") is not None, "行该在 emit 之前就写好了（先写库、后发事件）"

    dispose_returned = threading.Event()

    def _dispose() -> None:
        subscription.dispose()
        dispose_returned.set()

    thread = threading.Thread(target=_dispose, name="test-dispose", daemon=True)
    thread.start()
    time.sleep(DISPOSE_SHOULD_HAVE_RETURNED_S)
    assert not dispose_returned.is_set(), "dispose 把正在 handler 里跑的那一条切断了（锁不是同一把？）"

    released.set()
    assert dispose_returned.wait(LIVE_TIMEOUT_S), "放行之后 dispose 该收尾"
    thread.join(LIVE_TIMEOUT_S)
    assert _types(events) == ["created"], f"那条事件该跑完：{_types(events)}"
    assert not subscription.is_alive(), "dispose 之后监听线程还活着"


# ══════════════════════════════════════════════════════════════════
# 三、停点的另外两件：清回声表、取消待删定时器（都在 `dispose()` 的收尾里）
# ══════════════════════════════════════════════════════════════════


def test_dispose_清回声表_并取消待删定时器(workspace: Path, make_chain: Callable[..., Any]) -> None:
    """`dispose()` 要做齐关机路径上的**两件**：取消 Tier 1 定时器 + 清两张回声表
    （`cancel_all_pending_deletions()` 与 `reset_volatile_watcher_state()`；另外两件
    在本项目没有对应物，`vault_echo.py` 的「接线面」写着各自的去处）。

    Why 关掉时也要清：工作区相对路径不是全局唯一的（每个工作区都有自己的
    `photo.png`）——留一笔"这个 unlink 是我干的"在表里，切到另一个工作区后
    同名的文件就成了它的替死鬼。

    **牙齿**：两条独立——去掉 `cancel_all_pending_deletions()` → 第一条红；
    去掉 `reset_volatile_watcher_state()` → 第二条红。
    """
    subscription, vault, _ = make_chain()
    subscription.start()

    # 一笔待删：真建一个文件、等它入册，再真删掉 → 排上 5.5 s 宽限的 Tier 1。
    (workspace / "bye.md").write_text("待删", encoding="utf-8")
    assert _wait_for(lambda: vault.get_by_path("bye.md") is not None), "文件没入册，这条用例没咬住靶子"
    (workspace / "bye.md").unlink()
    assert _wait_for(lambda: len(subscription.handlers.pending_deletions) == 1), (
        "删了文件却没排上延迟删除——这条用例没咬住靶子"
    )

    # 一笔回声标记（生产者那两个口的落点，见 `AssetEventGate.expect_add`）。
    subscription.gate.expect_add("self-written.md")
    assert "self-written.md" in subscription.echo.expected_adds

    subscription.dispose()

    assert len(subscription.handlers.pending_deletions) == 0, "待删定时器没被取消（到点会去删一行）"
    assert subscription.echo.expected_adds == {}, "回声表没清"
    assert subscription.echo.expected_unlinks == {}, "回声表没清"


# ══════════════════════════════════════════════════════════════════
# 四、装配点在模块级那一个单例上
# ══════════════════════════════════════════════════════════════════


def test_再起一次_返回的是同一份_收两遍也不炸(workspace: Path) -> None:
    """`start_workspace_watcher` 幂等（同一个工作区两条链 = 同一件事两条事件）；
    `dispose_workspace_watcher` 幂等（收两遍、没起过也收，都是空操作）。"""
    service = _Host(workspace, Vault(workspace))
    entry.dispose_workspace_watcher()  # 没起过就收：空操作（这条本身就是一格判据）
    assert entry.current_watcher_subscription() is None

    first = entry.start_workspace_watcher(service)
    second = entry.start_workspace_watcher(service)

    assert first is second, "第二次起监听另开了一条链"
    assert entry.current_watcher_subscription() is first
    assert first.is_alive()

    entry.dispose_workspace_watcher()
    entry.dispose_workspace_watcher()  # 收两遍：第二遍是空操作
    assert entry.current_watcher_subscription() is None
    assert not first.is_alive()


def test_起不来时_收掉半截链并抛错(tmp_path: Path) -> None:
    """起不来**不降级**：收掉半截链（`dispose()` 掉刚建的那份订阅，单例上不留痕），再抛 `RuntimeError`。

    Why 比"warn 一句继续跑"好：没有监听的库在盘上被改了一无所知——那种状态比起不来更危险。
    这里用一个**不存在的目录**造失败（真 watchdog 开目录句柄会 `FileNotFoundError`），
    不是替身造的异常。

    **牙齿**：把那个 `raise` 换成 warn → 第一条红；不摘牌（`_subscription` 留着半截链）
    → 第二条红。
    """
    missing = tmp_path / "not-a-workspace"
    service = _Host(missing, Vault(tmp_path))

    with pytest.raises(RuntimeError, match="Vault watcher failed to start for"):
        entry.start_workspace_watcher(service)

    assert entry.current_watcher_subscription() is None, "半截链被留在了单例上"
    with pytest.raises(RuntimeError, match="Vault watcher failed to start for"):
        entry.start_workspace_watcher(service)


def test_闸还没装配就来的事件_只warn不炸(make_chain: Callable[..., Any]) -> None:
    """防御性那一支：`_on_raw_event` 撞上 `gate is None` **留一条 warn** 再丢掉。

    这一支在正常构造里到不了（构造器把闸装好才返回）；它的意义是"构造器将来被重排时，
    事件不会消失得无声无息"（#7）。

    **牙齿**：把那两行换成静默 `return`（或让裸事件继续往下走）→ 这一条红：
    前者少了那句话，后者当场炸在"还没装配好的下游"上。
    """
    subscription, _, _ = make_chain()
    subscription.gate = None
    records: list[str] = []
    handler = _catcher(records)
    entry_logger = logging.getLogger("server.entry")
    entry_logger.addHandler(handler)
    previous_level = entry_logger.level
    entry_logger.setLevel(logging.DEBUG)
    try:
        subscription._on_raw_event(
            AssetEvent(kind=KIND_ADDED, posix_relative="x.md", absolute_path="/nowhere/x.md")
        )
    finally:
        entry_logger.removeHandler(handler)
        entry_logger.setLevel(previous_level)

    assert entry.WATCHER_GATE_NOT_READY_MESSAGE in records, f"丢事件时没留 warn：{records}"


def test_事件出口_只记一笔debug() -> None:
    """`record_asset_change_event` 要能吃下 2b-2 的**四种**载荷（它们各有各的键）。

    **牙齿**：按 `row` 写死 → `removed` 那种（只有 `id` / `path`，见 `asset_handlers.py` 的 `asset_changed_removed`）
    当场 `KeyError`——而它正是最容易漏的一种。
    """
    records: list[str] = []
    logger = logging.getLogger("server.entry")
    handler = _catcher(records)
    logger.addHandler(handler)
    previous_level = logger.level
    logger.setLevel(logging.DEBUG)
    try:
        entry.record_asset_change_event({"type": "created", "row": {"path": "a.md"}})
        entry.record_asset_change_event(
            {"type": "renamed", "row": {"path": "b.md"}, "old_path": "a.md"}
        )
        entry.record_asset_change_event({"type": "removed", "id": "x", "path": "c.md"})
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous_level)

    assert records == [
        "[asset-change] created a.md",
        "[asset-change] renamed b.md",
        "[asset-change] removed c.md",
    ]


# ══════════════════════════════════════════════════════════════════
# 五、哨兵：三个构造器在 `src/` 里只有**一个调用位**（装配面）
# ══════════════════════════════════════════════════════════════════

# 三个件在 `src/` 里的调用位该落在哪个文件。改这一张表 = 承认"多了第二个装配点"，
# 那必须先回答：两条链盯着同一个目录时，谁赢？
_EXPECTED_CONSTRUCTOR_CALLS: dict[str, set[str]] = {
    name: {"server/entry.py"} for name in sorted(_LISTENER_CONSTRUCTORS)
}


def _call_sites(source_root: Path, wanted: frozenset[str]) -> dict[str, set[str]]:
    """哪些文件里**调用**了这几个名字。

    Why 只看调用位（`ast.Call`）而不看注解/文档串：这三个名字到处都是**文档**（模块头、
    类 docstring 里的用法示例），按 `ast.Name` 扫会把它们全算成落点、哨兵立刻变成噪声。
    文档串是 `ast.Constant`、注解不是 `ast.Call`，所以"调用位"这一刀正好切在"真装配"上。

    **边界（说清，不藏）**：`from m import *` 之后调 `AssetWatcher(...)` 时，`Name` 解析不出
    真名（`aliases` 里没有它）——哨兵守的是**正常写法的第二个装配点**，不是恶意规避。
    """
    sites: dict[str, set[str]] = {name: set() for name in wanted}
    for path in sorted(source_root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        aliases: dict[str, str] = {}
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    aliases[alias.asname or alias.name.split(".")[-1]] = alias.name.split(".")[-1]
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if isinstance(func, ast.Name):
                name = aliases.get(func.id, func.id)
            elif isinstance(func, ast.Attribute):
                name = func.attr
            else:
                continue
            if name in wanted:
                sites[name].add(path.relative_to(source_root).as_posix())
    return sites


def test_监听链三件在src里只有一个装配点() -> None:
    """`AssetWatcher` / `AssetEventGate` / `AssetHandlers` 的**调用位**只能在入口。

    这一条守的是 2b 接线的形状本身：三个件都住在 `canvas/` 里，谁都能 new 一条链出来——
    而两条链盯着同一个目录 = 同一件事两条事件、两遍写库（`_subscription` 是单例，挡的是
    入口那一路，挡不住"别处再写一条"）。

    **牙齿**：在任何一个 `src/` 模块里加一句 `AssetWatcher(...)`（含别名 import 后的调用）
    → 这一条红。
    """
    sites = _call_sites(_SOURCE_ROOT, _LISTENER_CONSTRUCTORS)
    assert sites == _EXPECTED_CONSTRUCTOR_CALLS, (
        f"装配点变了：{sites}——多出来的那处要么删掉，要么先回答'两条链盯着同一个目录谁赢'"
    )
