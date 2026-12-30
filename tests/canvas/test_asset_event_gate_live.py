"""资产事件源：两道闸——真监听这一侧。

这一半量的是**内核真给的东西**与**闸真放出去的东西**之间的差。四格：

| 格 | 怎么造 | 该量到什么 |
|---|---|---|
| 写完成闸 | 分块写一个 **1.5 MiB** 文件（48 × 32 KiB，块间停 20 ms） | 写的过程中**一条都不放**；写完静默满 200 ms 才放；**对照**（闸关）半路就发 |
| 回声闸 add 侧 | 先 `expect_add(dest)` 再 `copyfile` 进去 | 零条事件出、无行、标记被烧；对照（无标记）入册 |
| 回声闸 unlink 侧 | 先 `expect_unlink(path)` 再真删 | 零条事件出、**不排** 5.5 s 宽限定时器；对照排上 |
| 墙上钟 | 给 handler 一个**明显不是现在**的钟，再真外部改一次 | `updated_at` 仍 ≈ 墙上钟 |

真监听 + 真 `Vault` + 真定时器。三条流各自记时戳：`raw`（过完四道前置闸、还没进闸）、
`released`（过完两道闸）、`events`（handler 发出去的画布事件）——**闸有没有干活，看的是
`raw` 与 `released` 的差**，不是"有没有事件"。
"""

from __future__ import annotations

import contextlib
import shutil
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from canvas.asset_event_gate import AssetEventGate
from canvas.asset_handlers import (
    CHANGE_CREATED,
    CHANGE_REMOVED,
    CHANGE_UPDATED,
    AssetHandlers,
)
from canvas.asset_watcher import AssetEvent, AssetWatcher
from canvas.vault import ASSET_FIELD_UPDATED_AT, Vault
from canvas.vault_echo import RENAME_GRACE_MS, EchoSuppression

LIVE_TIMEOUT_S = 20.0

# 分块写：48 × 32 KiB = 1536 KiB = 1.5 MiB；块间 20 ms ⇒ 整段约 1 秒
CHUNK_BYTES = 32 * 1024
CHUNK_COUNT = 48
CHUNK_PAUSE_S = 0.02

# 静默窗是 200 ms，放行那一轮轮询最多再晚 50 ms。下界给到 150 ms（容时钟精度），
# 上界给 1.5 s（真要是被别的东西拖住，这条也该红——它量的就是"闸门还开不开"）。
RELEASE_LOWER_BOUND_S = 0.15
RELEASE_UPPER_BOUND_S = 1.5

# 一个"明显不是现在"的钟（纪元后 1 秒）。哪一格没走墙上钟，落库就是它。
SKEWED_CLOCK_MS = 1_000


def _wait_for(predicate: Callable[[], bool], *, timeout_s: float = LIVE_TIMEOUT_S) -> bool:
    """轮询到条件成立（真监听是异步的，常数 sleep 在慢机器上会假红）。"""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


@dataclass
class _Live:
    """真监听现场。`gated=False` 就是**对照**：事件不做闸控、直接交给 handler（2b-2 的接线形状）。"""

    workspace: Path
    gated: bool = True
    skewed_clock: bool = False
    events: list[dict[str, Any]] = field(default_factory=list)
    events_at: list[float] = field(default_factory=list)
    raw: list[AssetEvent] = field(default_factory=list)
    raw_at: list[float] = field(default_factory=list)
    released: list[AssetEvent] = field(default_factory=list)
    released_at: list[float] = field(default_factory=list)
    vault: Vault = field(init=False)
    watcher: AssetWatcher = field(init=False)
    handlers: AssetHandlers = field(init=False)
    gate: AssetEventGate = field(init=False)

    def __post_init__(self) -> None:
        self.vault = Vault(self.workspace)
        # 两根线互为对方的一半（watcher 要回调，handler 要 watcher 当 runtime ignore 的宿主）。
        router: list[AssetHandlers] = []
        clock = (lambda: SKEWED_CLOCK_MS) if self.skewed_clock else None
        self.watcher = AssetWatcher(self.workspace, on_event=self._route)
        self.handlers = AssetHandlers(
            self.vault, self._emit, runtime_ignore=self.watcher, now_ms_callable=clock
        )
        router.append(self.handlers)
        # 回声表用墙上钟（TTL 10 s 那一族不该跟着 handler 的假钟走）
        self.gate = AssetEventGate(self._release, echo=EchoSuppression())

    # ── 三条流 ─────────────────────────────────────────────────

    def _route(self, event: AssetEvent) -> None:
        """watchdog 线程 → 四道前置闸之后。"""
        self.raw.append(event)
        self.raw_at.append(time.monotonic())
        if self.gated:
            self.gate.feed(event)
            return
        # 对照：没有闸，事件当场进 handler
        self._release(event)

    def _release(self, event: AssetEvent) -> None:
        """两道闸之后 → handler 之前。"""
        self.released.append(event)
        self.released_at.append(time.monotonic())
        self.handlers.handle_event(event)

    def _emit(self, event: dict[str, Any]) -> None:
        """handler 发出去的画布事件。"""
        self.events.append(event)
        self.events_at.append(time.monotonic())

    # ── 用例里用得到的几个动作 ───────────────────────────────────

    def types_of(self, change: str) -> list[dict[str, Any]]:
        return [event for event in self.events if event["type"] == change]

    def mark(self) -> int:
        return len(self.events)

    def since(self, mark: int) -> list[dict[str, Any]]:
        return self.events[mark:]

    def write(self, rel: str, body: str = "hello") -> Path:
        target = self.workspace / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
        return target

    def wait_row(self, rel: str) -> bool:
        return _wait_for(lambda: self.vault.get_by_path(rel) is not None)

    def paths_released(self) -> list[str]:
        return [event.posix_relative for event in self.released]


@contextlib.contextmanager
def _live(workspace: Path, *, gated: bool = True, skewed_clock: bool = False) -> Iterator[_Live]:
    workspace.mkdir(parents=True, exist_ok=True)
    harness = _Live(workspace=workspace, gated=gated, skewed_clock=skewed_clock)
    harness.watcher.start()
    try:
        time.sleep(0.3)  # 等监听起来（2b-2 的交回口径同）
        yield harness
    finally:
        harness.watcher.stop()
        harness.gate.dispose()


def _chunked_write(path: Path, progress: Callable[[float], None]) -> None:
    """分块写 1.5 MiB，每块之间停 20 ms —— 让"写还没完"这段时间长到看得见。

    `flush()` 必须每块都调：闸量的是**盘上那个大小**，攒在用户态缓冲里它就一直是 0。
    """
    with path.open("wb") as handle:
        for _ in range(CHUNK_COUNT):
            handle.write(b"x" * CHUNK_BYTES)
            handle.flush()
            progress(time.monotonic())
            time.sleep(CHUNK_PAUSE_S)


# ── ① 写完成闸 ──────────────────────────────────────────────────


def test_写完成闸_分块写1_5MB只在写完之后放行_并给出闸关掉的对照(tmp_path: Path) -> None:
    """★ 承重的一格：分块写真文件，量"闸开 / 闸关"两条路上的放行时刻。

    两件事都要量，缺一不成：
    - **闸关**（对照）：放行发生在**写的中途**——否则"闸开时没放"就可能只是
      内核没报，而不是闸按住了；
    - **闸开**：整个写入过程中一条都不放，放行落在写完之后 ≥150 ms（静默窗 200 ms 减一轮
      轮询的余量）。

    红在哪：把闸从 `_route` 里摘掉（= 闸关那条路）⇒ "写的过程中一条都不放"红；
    把静默窗调成 0 ⇒ 同上红；把 `_route` 里 `raw` 那两句删掉 ⇒ "内核其实早就报了"红。
    """
    gated_samples: list[int] = []
    control_samples: list[int] = []

    with _live(tmp_path / "on", gated=True) as gated, _live(
        tmp_path / "off", gated=False
    ) as control:
        # ① 闸开
        _chunked_write(gated.workspace / "big.md", lambda _at: gated_samples.append(len(gated.released)))
        gated_end = time.monotonic()
        assert gated_samples, "进度一次都没回调，这一测没跑起来"
        assert max(gated_samples) == 0, "还没写完就放行了（闸没按住）"
        # 内核其实**早就报了**——这条断言是"闸真按住了"而不是"内核没吭声"的判据：
        assert gated.raw, "内核一条原生事件都没给，这一测说明不了闸"
        assert gated.raw_at[0] < gated_end, "内核给事件晚于写完"

        assert _wait_for(lambda: bool(gated.released)), "写完之后事件一直没放出来"
        gated_quiet_s = gated.released_at[0] - gated_end
        assert RELEASE_LOWER_BOUND_S <= gated_quiet_s <= RELEASE_UPPER_BOUND_S, (
            f"静默窗不对：写完到放行 {gated_quiet_s:.3f}s"
        )
        assert [event.kind for event in gated.released] == ["added"], "被冻住的该是最初那条 add"
        assert len(gated.released) == 1, f"同一次写该只放一条：{gated.paths_released()}"

        # ② 闸关（对照）
        _chunked_write(
            control.workspace / "big.md", lambda _at: control_samples.append(len(control.released))
        )
        control_end = time.monotonic()
        assert control_samples, "进度一次都没回调"
        assert max(control_samples) > 0, "闸关掉之后也是半路不放 —— 对照没成立，这一测不成立"
        control_early_s = control_end - control.released_at[0]
        assert control_early_s > 0.2, f"对照那条放得太晚（离写完只有 {control_early_s:.3f}s）"
        # 对照那条路上，放行发生在写完**之前**（时间戳就在写完时刻之前）
        assert control.released_at[0] < control_end


# ── ② 回声闸 ────────────────────────────────────────────────────


def test_回声闸_add侧_自己拷进来的那个文件被吃掉_对照会入册(tmp_path: Path) -> None:
    """`expect_add(dest)` 之后真把文件拷进去：**零条事件出、库里没有行**；对照则入册。

    这一格量的是「先同步标记、再 `copyFile`」这条路（`locateExternal` 的接线形状）。
    红在哪：把 `expect_add` 那一句删掉（= 对照那条路）⇒ "零条事件出" 与 "没有行" 都红。
    """
    outside = tmp_path / "outside.md"
    outside.write_text("from outside", encoding="utf-8")

    with _live(tmp_path / "marked") as marked, _live(tmp_path / "plain") as plain:
        marked.gate.expect_add("copied.md")
        shutil.copyfile(outside, marked.workspace / "copied.md")
        assert _wait_for(lambda: bool(marked.raw)), "标记过的那条路连原生事件都没有，这一测不成立"
        time.sleep(0.8)  # 让它在闸里走完静默窗（真回声那张表里此刻已经该被烧掉）
        assert marked.released == [], "自己拷进来的 add 回声没被吃掉"
        assert marked.events == []
        assert marked.vault.get_by_path("copied.md") is None, "回声不该入册"
        assert marked.gate.echo.expected_adds == {}, "命中一次就该把标记烧掉"

        shutil.copyfile(outside, plain.workspace / "copied.md")
        assert _wait_for(lambda: bool(plain.types_of(CHANGE_CREATED))), "对照那条路没入册"


def test_回声闸_unlink侧_自己删的那条不排宽限定时器_对照到点真删(tmp_path: Path) -> None:
    """`expect_unlink(path)` 之后真删：**零条事件出 + 不排 5.5 s 宽限**；对照则**到点真删**。

    两条 API 写侧的删除（`deleteByApi` / `softDelete`）都是 `sweepExpiredEchoes` →
    `cancelPendingDeletion` → 自己动行 → `expectUnlink` 这条链。两句 Why 都写全了：
    漏了取消，"一笔到点的 Tier 1 会把行从调用方脚下删掉"；
    漏了标记，"之后那个 rename 进回收站的 fs 事件会顺着常规 Tier 1
    把还活着的行删掉"。

    ★ 两侧都必须量到**终局**（不是只量"排上了"）：对照组**实等宽限走完**，断言收到
    `removed` 且行被硬删（`get_by_path_unfiltered` 也查不到）；被吃掉那一侧在**同一时刻**
    断言行还在、零 `removed`。只量"排上了定时器"的断言分不出这两者——定时器排上、
    到点却因重查早返回而没删，正是这条判据要防的。

    红在哪：把 `expect_unlink` 那一句删掉（= 对照那条路）⇒ "零条事件出 / 没排定时器 / 行还在" 红；
    把闸整个摘掉 ⇒ 同上；把 handler 的宽限改成 0 ⇒ 对照那侧的"离 unlink ≥5.4s" 红。
    """
    with _live(tmp_path / "marked") as marked, _live(tmp_path / "plain") as plain:
        marked.write("mine.md")
        assert marked.wait_row("mine.md"), "入册没等到"
        plain.write("mine.md")
        assert plain.wait_row("mine.md"), "入册没等到"

        raw_mark = len(marked.raw)
        release_mark = len(marked.released)
        marked.gate.expect_unlink("mine.md")
        (marked.workspace / "mine.md").unlink()
        assert _wait_for(lambda: len(marked.raw) > raw_mark), "标记过的那条路连原生事件都没有，这一测不成立"

        # 对照组同批开跑：两边共用同一个宽限窗口，省一段实等
        (plain.workspace / "mine.md").unlink()
        plain_unlinked_at = time.monotonic()
        assert _wait_for(lambda: len(plain.handlers.pending_deletions) > 0), "对照那条没排宽限"

        time.sleep(0.5)
        # 被吃掉那一侧：零条事件出、没排定时器、行没被动过
        assert marked.released[release_mark:] == [], "自己删的那条 unlink 回声没被吃掉"
        assert len(marked.handlers.pending_deletions) == 0, "回声还排上了 5.5 s 宽限（就是那句 Why 说的病）"
        assert marked.vault.get_by_path("mine.md") is not None, "回声不该把行删掉"
        assert marked.vault.get_by_path_unfiltered("mine.md") is not None

        # ★ 对照组：宽限走完**真的删了**
        assert _wait_for(lambda: bool(plain.types_of(CHANGE_REMOVED)), timeout_s=8.0), "对照没等到 removed"
        assert time.monotonic() - plain_unlinked_at >= RENAME_GRACE_MS / 1000.0 - 0.1, "宽限没走完就删了"
        assert plain.vault.get_by_path_unfiltered("mine.md") is None, "到点该硬删"
        # ★ 同一时刻被吃掉那一侧**真的没删**（"删 / 没删"这一对必须分得开）
        assert marked.released[release_mark:] == []
        assert marked.vault.get_by_path("mine.md") is not None
        assert CHANGE_REMOVED not in [event["type"] for event in marked.events]


def test_create_text_asset_自己的写入零条事件出(tmp_path: Path) -> None:
    """本仓自己的建文本资产：**零条事件出**（行由库那一侧同步落好）。

    ⚠️ 机制要说清（否则这一格是空心汤圆）：`create_text_asset` 走 `replace_durably`
    （`.own.md.tmp-<uuid>` → `os.replace`），而临时件那一族**在四道前置闸里就被丢了**
    （`**/*.tmp-*`，2b-1），所以那条 `moved` 根本到不了闸口——`raw == []` 就是这件事的
    判据。另一条路是：add 回声真到了，`enrollAsset` 命中已有行 ⇒
    `inserted:false` ⇒ 也不发事件。**两条路都不发事件，机制不同。**
    """
    with _live(tmp_path / "ws") as live:
        row = live.vault.create_text_asset("body", "own.md")
        time.sleep(1.0)
        assert live.raw == [], "临时件那一族本该在四道闸上就被丢掉"
        assert live.released == [] and live.events == []
        assert live.vault.get_by_path(row["path"]) is not None


# ── ③ 外部真改动：放行 + 墙上钟 ─────────────────────────────────


def test_外部改动放行且updated_at走墙上钟(tmp_path: Path) -> None:
    """真外部改文件：事件**放行**（且被写完成闸延迟过），落库的 `updated_at` 是墙上钟。

    "墙上钟"是这一格唯一能被咬到的判据：handler 收的是一个
    **明显不是现在**的钟（`SKEWED_CLOCK_MS`），而 `touch_modified`（这一支）自己读墙上钟
    （`src/canvas/vault.py` 的 `Vault.touch_modified`）⇒ 落库的值必须 ≈ 此刻。要是改成用注入钟，落库就是 1000。
    红在哪：把 handler 的 `now_ms_callable` 接到 `touch_modified` 上 ⇒ 下界断言红。
    """
    with _live(tmp_path / "ws", skewed_clock=True) as live:
        live.write("ext.md", "v1")
        assert live.wait_row("ext.md"), "入册没等到"

        before_ms = int(time.time() * 1000)
        mark = live.mark()
        live.write("ext.md", "v1")  # 内容不变 ⇒ 走 touch 那一支
        assert _wait_for(lambda: bool(live.types_of(CHANGE_UPDATED))), "外部改动没放行"
        after_ms = int(time.time() * 1000)
        # 放行 → handler → 事件是**一条线**上顺序发生的（放行那一句里就发出来了）
        assert live.events_at[-1] - live.released_at[-1] < 0.5

        assert [event["type"] for event in live.since(mark)] == [CHANGE_UPDATED]
        refreshed = live.vault.get_by_path("ext.md")
        assert refreshed is not None
        assert ASSET_FIELD_UPDATED_AT in refreshed, "行上没有这一格"
        assert before_ms <= refreshed[ASSET_FIELD_UPDATED_AT] <= after_ms + 1, (
            f"updated_at 不是墙上钟：{refreshed[ASSET_FIELD_UPDATED_AT]}（此刻 {before_ms}~{after_ms}）"
        )


def test_外部改动先过写完成闸_200ms之后才到handler(tmp_path: Path) -> None:
    """同一件事的另一半：放行**不是立刻**的，是写完 200 ms 之后。

    红在哪：把 `on_event` 指到 handler 上（绕过闸）⇒ `elapsed` 掉到毫秒级，断言红。
    """
    with _live(tmp_path / "ws") as live:
        live.write("slow.md", "v1")
        assert live.wait_row("slow.md"), "入册没等到"
        time.sleep(0.5)
        mark = len(live.released)
        write_at = time.monotonic()
        live.write("slow.md", "v2")
        assert _wait_for(lambda: len(live.released) > mark), "改动没放行"
        elapsed_s = live.released_at[mark] - write_at
        assert RELEASE_LOWER_BOUND_S <= elapsed_s <= RELEASE_UPPER_BOUND_S, (
            f"放行离改动只隔了 {elapsed_s:.3f}s，写完成闸没拦住"
        )
        assert live.raw_at[-1] < live.released_at[mark], "原生事件该先到、放行该在后"


# ── ④ 按路径去重（真盘）────────────────────────────────────────


def test_按路径去重_一次新建只出一条created(tmp_path: Path) -> None:
    """一次新建（`mkdir` + 写子文件）：内核给好几条原生事件，闸只放一条 → 只出一条 `created`。

    Why 用 `created` 的**条数**当判据：内核同批会给重复的 `added`（常见一条 added +
    两条 modified），而 2b-2 的规矩是"只有新建了行才发 `created`"——所以
    `created == 1` 同时钉住"闸折叠了重复"与"下游没重复入册"。
    红在哪：把 `_hold` 的折叠那句删掉 ⇒ 放行条数（`len(released)`）涨上去，第一条断言红。
    """
    with _live(tmp_path / "ws") as live:
        target = live.write("gen/one.md", "hello")
        assert target.exists()
        assert live.wait_row("gen/one.md"), "入册没等到"
        time.sleep(0.6)  # 让同一批的原生事件都进闸
        raw_for_path = [event for event in live.raw if event.posix_relative == "gen/one.md"]
        released_for_path = [event for event in live.released if event.posix_relative == "gen/one.md"]
        assert len(raw_for_path) >= 2, f"内核这一批只给了一条，这一测说不上去重：{raw_for_path}"
        assert len(released_for_path) == 1, f"按路径去重没生效：{released_for_path}"
        assert len(live.types_of(CHANGE_CREATED)) == 1, f"重复入册了：{live.events}"
