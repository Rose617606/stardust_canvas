"""2b 收尾：API 写侧接上"回声标记的生产者口"（`file_ops.delete_op` → `deleteByApi` 四步）。

这一文件守的是**接线的最后一跳**：2b-1..2b-4 把表、闸、handler、监听链都建好了，但**没有
任何生产者往表里写标记**——没有标记，回声闸那一格永远是空的，它本该抑制的事件一条也抑制不了。

| 这一半守什么 | 判据 |
|---|---|
| 四步**次序**：`sweep → cancel → 动行 → expectUnlink`，且 ③ 夹在中间 | 一份调用顺序记录：四步各自的调用时刻按 ①②③④ 排好（撤掉/调换任何一步就红） |
| 标记**写在正确时刻**（这次真删了一个文件） | 表里有这条路径的**新鲜**标记；喂进那条 fs 回声 → 闸吃掉它、**不进 handler**；同时一个没有标记的对照路径照常进 handler |
| 没有监听链的进程**不假装接上了** | 只动行、不落标记、不抛（`create_app()` 起的测试进程走这一支） |

**为什么喂事件而不是等真监听**：`deleted` 那条在写完成闸里是**立刻放行**的（`_on_unlink`），
真监听的版本里"删完"与"回声到了"之间只有几十毫秒——断言"标记还在表里"会随机器快慢假红。
喂的那一格（`WatcherSubscription._on_raw_event`）就是生产路径上监听器真正调用的那一格
（`AssetWatcher` 的 `on_event` 绑的就是它），与 `test_entry_watcher_wiring.py` 同一口径。
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from canvas import file_ops
from canvas.asset_watcher import KIND_DELETED, AssetEvent
from canvas.vault import Vault
from server import entry


@pytest.fixture(autouse=True)
def _force_permanent_delete_branch(monkeypatch: pytest.MonkeyPatch) -> None:
    """本文件测 `delete_op` 的 **else 支**（两个缓冲单例都不在时的形状：四步 + 永久删）。

    生产恒走缓冲支（`trash_buffer`／`operation_stack` 两个单例都在）——那一支由
    `tests/server/test_file_ops_undo.py` 守。这里把两个单例摘掉，让本文件的
    四步次序／回声／线程断言打在 else 支上。
    """
    monkeypatch.setattr(file_ops, "trash_buffer", None)
    monkeypatch.setattr(file_ops, "operation_stack", None)


class _Host:
    """`app.state.canvas_service` 的最小替身：接线只从它取 `workspace_dir` 与 `vault`。"""

    def __init__(self, workspace_dir: Path, vault: Any) -> None:
        self.workspace_dir = workspace_dir
        self.vault = vault


class _JournalVault:
    """把 ③「动行」那一刻记进顺序记录，其余直接转发。

    `delete_op` 只从 `vault` 取这一口（`_vault_delete_by_path` → `delete_row_by_path`），所以
    一个鸭子替身就够——不必真去改 `Vault`。
    """

    def __init__(self, vault: Vault, journal: list[str]) -> None:
        self._vault = vault
        self._journal = journal

    def delete_row_by_path(self, rel_path: str) -> bool:
        self._journal.append(f"row:{rel_path}")
        return self._vault.delete_row_by_path(rel_path)


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    root = tmp_path / "ws"
    root.mkdir()
    return root


@pytest.fixture(autouse=True)
def _no_leaked_global_subscription() -> Iterator[None]:
    """模块级那一份（`entry._subscription`）不许活过用例——它是进程单例。"""
    yield
    entry.dispose_workspace_watcher()


@pytest.fixture
def make_subscription(workspace: Path) -> Callable[[], tuple[entry.WatcherSubscription, Vault]]:
    """起一条**真链**并挂进进程单例——走**生产入口** `start_workspace_watcher`。

    Why 走生产入口而不是自己 `WatcherSubscription(...)`：`file_ops._delete_row_by_api` 是
    从 `entry.current_watcher_subscription()`（**进程单例**）取链的；自己造一份不落单例，
    被测的那一格只会走到"没有监听链"那一支，用例就量了个寂寞。

    Why 起来后**立刻停掉监听线程**：这一文件量的是写侧的次序与标记，事件由用例手工喂
    （见模块 docstring）。线程留着会与手工喂的那一条抢同一张回声表（真 fs 回声先到就会
    把标记烧掉），断言随机器快慢假红。收尾由 `_no_leaked_global_subscription` 负责。
    """

    def _make() -> tuple[entry.WatcherSubscription, Vault]:
        # ★ 先 dispose 再 start。`start_workspace_watcher` 是幂等的
        #（已有一份活着就返回它），而上一条用例可能把它的 `gate` 设成 None
        #（「半截链」那条）⇒ 直接 start 会拿到被改过的旧订阅。强制换新，隔离才成立。
        entry.dispose_workspace_watcher()
        vault = Vault(workspace)
        subscription = entry.start_workspace_watcher(_Host(workspace, vault))
        subscription.watcher.stop()
        return subscription, vault

    return _make


def _enroll(vault: Vault, workspace: Path, relative: str) -> None:
    path = workspace / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"payload")
    outcome = vault.enroll_asset(str(path))
    assert outcome.kind == "enrolled", outcome
    assert vault.get_by_path(relative) is not None


# ══════════════════════════════════════════════════════════════════
# 一、★ 四步次序：动行夹在中间
# ══════════════════════════════════════════════════════════════════


async def test_delete_op_四步次序_动行夹在取消与标记之间(
    workspace: Path,
    make_subscription: Callable[[], tuple[entry.WatcherSubscription, Vault]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """★ 本文件最硬的一格：四步的**次序**。

    顺序记录按调用时刻记四步：① `sweepExpiredEchoes` ② `cancelPendingDeletion`
    ③ `deleteByPath`（动行）④ `expectUnlink`。次序是 ①②③④，且 ③ **必须**夹在
    ②④ 之间（2b-3 的 `expect_unlink` docstring 写了为什么）。

    ④ 那一格记**两笔**（`expect_unlink:` 是闸那个口，`mark:` 是它真往表里写）——两笔之间
    夹着一个 `sweep`，那是闸口自己的机会式清扫（2b-3 的形态，`expectUnlink` 本身
    只写表）。两份都记，是为了让"绕开闸口直接写表"这种改法也能被这一条抓住。

    牙齿（撤掉/调换哪一行会红）：
    * 删掉 ① 那一行 → 记录第一个变成 `cancel:a.png`；
    * 删掉 ② 那一行 → 少了 `cancel:a.png`；
    * 把 ④ 挪到 ③ 之前（合成"二合一"最像的样子）→ `expect_unlink:` 早于 `row:`；
    * 删掉 ④ 那一行 → 记录结尾少两格；
    * 把 ④ 从 `gate.expect_unlink` 换成 `echo.expect_unlink`（绕开闸那把锁）→ 少了
      `expect_unlink:` 这一格。
    """
    journal: list[str] = []
    subscription, vault = make_subscription()
    _enroll(vault, workspace, "a.png")

    echo = subscription.echo
    real_sweep = echo.sweep_expired_echoes
    real_cancel = subscription.handlers.pending_deletions.cancel
    gate = subscription.gate
    assert gate is not None
    real_expect = gate.expect_unlink
    real_mark = echo.expect_unlink

    def _record_sweep() -> None:
        journal.append("sweep")
        real_sweep()

    def _record_cancel(rel_path: str) -> bool:
        journal.append(f"cancel:{rel_path}")
        return real_cancel(rel_path)

    def _record_expect(rel_path: str, ttl_ms: int | None = None) -> None:
        journal.append(f"expect_unlink:{rel_path}")
        if ttl_ms is None:
            real_expect(rel_path)
        else:
            real_expect(rel_path, ttl_ms)

    def _record_mark(rel_path: str, ttl_ms: int | None = None) -> None:
        journal.append(f"mark:{rel_path}")
        if ttl_ms is None:
            real_mark(rel_path)
        else:
            real_mark(rel_path, ttl_ms)

    monkeypatch.setattr(echo, "sweep_expired_echoes", _record_sweep)
    monkeypatch.setattr(echo, "expect_unlink", _record_mark)
    monkeypatch.setattr(subscription.handlers.pending_deletions, "cancel", _record_cancel)
    monkeypatch.setattr(gate, "expect_unlink", _record_expect)

    result = await file_ops.delete_op(_JournalVault(vault, journal), workspace, ["a.png"])

    assert result == {"ok": True}
    assert journal == [
        "sweep",  # ① `sweepExpiredEchoes()`
        "cancel:a.png",  # ② `cancelPendingDeletion(rel)`
        "row:a.png",  # ③ `vault.repo.deleteByPath(rel)` ★ 夹在中间
        "expect_unlink:a.png",  # ④ 闸那个口
        "sweep",  # ④ 口内的机会式清扫（2b-3 的形态，见 docstring）
        "mark:a.png",  # ④ 真往表里写
    ], f"四步次序不对：{journal}"
    # 行真删了、文件也真删了——不是"标记写了但什么都没动"。
    assert vault.get_by_path("a.png") is None
    assert not (workspace / "a.png").exists()


async def test_delete_op_没有监听链时_只动行_不落标记(
    workspace: Path, make_subscription: Callable[[], tuple[entry.WatcherSubscription, Vault]]
) -> None:
    """`create_app()` 起的进程里没有监听链 ⇒ 没有 fs 事件可收，也就没有回声要抑制。

    这一支是**没有监听链时的行为**（只动行），测试进程与嵌入式用法都走这条路。
    它必须"不抛、照删"，而且**不落标记**（落了对谁都没用，那张表还会留着一条永不过期的键）。
    """
    assert entry.current_watcher_subscription() is None, "前置不成立：这个进程里已经有链了"

    vault = Vault(workspace)
    _enroll(vault, workspace, "a.png")

    result = await file_ops.delete_op(vault, workspace, ["a.png"])

    assert result == {"ok": True}
    assert vault.get_by_path("a.png") is None
    assert not (workspace / "a.png").exists()


async def test_delete_op_半截链时_只动行_且喊一声(
    workspace: Path,
    make_subscription: Callable[[], tuple[entry.WatcherSubscription, Vault]],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """链**装配到一半**（`handlers` 或 `gate` 还没落位）时，写侧只动行 + 一条 warn。

    这一扇窗是真的：`WatcherSubscription.__init__` 先把 `handlers` 造出来，再生 `gate`
    （原因见那里的 docstring），而 `start_workspace_watcher` 之前就可能有人来删文件。

    *不落标记* 是对的：闸不在，落下的标记没人来烧，只会压住以后那次**真外部**事件。
    *要喊一声* 也是对的：跳过标记会让随后那个 fs 回声进 handler，而那正是本该被抑制的一条
    ——这跟"没有监听链"那一支不同（那一支压根没有 fs 事件可收，只值得一条 debug）。

    牙齿：把这一支的 `logger.warning` 降成 debug（或直接删掉这一支的判断）⇒ 这条红。
    """
    subscription, vault = make_subscription()
    # 半截链：见 docstring（构造器还没跑到那一句）。
    # ★ 改用 monkeypatch 设属性：直接赋值会在用例结束后把 gate 永久留在 None，
    # 而 `start_workspace_watcher` 是幂等的——下一条用例拿到同一个订阅就跟着错
    #（monkeypatch 在用例结束时把原值设回去，隔离才成立）。
    monkeypatch.setattr(subscription, "gate", None)
    monkeypatch.setattr(entry, "_subscription", subscription)
    _enroll(vault, workspace, "a.png")
    assert entry.current_watcher_subscription() is subscription, "前置不成立：单例没换过来"

    with caplog.at_level(logging.WARNING, logger="canvas.file_ops"):
        result = await file_ops.delete_op(vault, workspace, ["a.png"])

    assert result == {"ok": True}
    assert vault.get_by_path("a.png") is None
    assert not (workspace / "a.png").exists()
    assert "a.png" not in subscription.echo.expected_unlinks, "闸不在却落了标记"
    assert "is not fully assembled" in caplog.text, f"半截链没喊：{caplog.text!r}"


# ══════════════════════════════════════════════════════════════════
# 二、标记写在正确时刻，回声到了就被烧掉
# ══════════════════════════════════════════════════════════════════


async def test_delete_op_自己的unlink回声_不进handler_且烧掉标记(
    workspace: Path,
    make_subscription: Callable[[], tuple[entry.WatcherSubscription, Vault]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """真删一个文件 → 标记落表 → 那条 fs 回声被闸吃掉（不进 handler）→ 标记被烧掉。

    **对照在同一用例里**：`b.png` 没有标记，同一种事件照常进 handler——所以"没进 handler"
    这个断言不是恒真的（对照组证明记录器挂对了地方、事件也真进得来）。

    ⚠️ 记录器只能挂在**闸的 sink** 上：`AssetEventGate.__init__` 把 `handlers.handle_event`
    **在装配时就绑死了**，事后 monkeypatch `handlers.handle_event` 改不到闸手里的那一份。
    挂 sink 不是绕过实现——它就是"闸往下游投递"的那一格。
    """
    subscription, vault = make_subscription()
    _enroll(vault, workspace, "a.png")
    _enroll(vault, workspace, "b.png")

    await file_ops.delete_op(vault, workspace, ["a.png"])

    # 标记写了（而且是新鲜的：`consume_*` 判 freshness，这里先看表里有没有）。
    assert "a.png" in subscription.echo.expected_unlinks, "第 ④ 步没落表"

    gate = subscription.gate
    assert gate is not None
    entered: list[str] = []
    real_sink = gate._sink  # noqa: SLF001 —— 见 docstring：闸装配时绑死的就是它

    def _recording_sink(event: Any) -> None:
        entered.append(event.posix_relative)
        real_sink(event)

    monkeypatch.setattr(gate, "_sink", _recording_sink)

    def _unlink_event(relative: str) -> AssetEvent:
        return AssetEvent(
            kind=KIND_DELETED,
            posix_relative=relative,
            absolute_path=str(workspace / relative),
        )

    subscription._on_raw_event(_unlink_event("a.png"))  # noqa: SLF001 —— 生产路径那一格

    assert entered == [], "自己的回声进了 handler——回声闸没吃下这条（标记没落对时刻？）"
    assert "a.png" not in subscription.echo.expected_unlinks, "标记没被烧掉（会压住以后真外部的那次）"

    subscription._on_raw_event(_unlink_event("b.png"))  # noqa: SLF001

    assert entered == ["b.png"], f"对照组没进 handler：{entered}——记录器挂错了地方"
    assert "b.png" in subscription.handlers.pending_deletions.pending_paths(), (
        "对照组没排上 Tier 1（handler 真跑了但没干活？）"
    )


async def test_四步在src里只有file_ops一处生产者口() -> None:
    """**哨兵**：`src/` 里只有 `file_ops._delete_row_by_api` 一处按四步调生产者的口。

    Why 值得钉：四步是**一串**动作（`sweep → cancel → 动行 → expectUnlink`），谁在别处只调
    `expect_unlink` 那一口（"标记了但没取消、没动行"），表里会有标记、用例也会绿——但语义
    是错的（四步被拆开调，就会漏取消或漏动行）。AST 级就把它挡住：`expect_unlink` /
    `expect_add` 在 `src/` 里的**调用点**只允许出现在 `asset_event_gate.py`（定义与闸自己的
    调用）与 `file_ops.py`（生产者）。★ **两条边界**：① **这是按名字的白名单**（`expect_unlink` / `expect_add` 各一份）——**同一份名单内的同一文件里再加一处调用点，本哨兵不会红**（那一刻红的是次序用例，不是它）；② **`getattr(obj, "expect_unlink")` 这种"名字走字符串"的写法在盲区**（AST 只认 `ast.Name` / `ast.Attribute`，拿不到 `ast.Constant` 里的名字）——**与 `test_entry_boot.py` 那条落点哨兵是同一族盲区**。
    """
    import ast

    source_root = Path(__file__).resolve().parents[2] / "src"
    # ★★【B 族三件，白名单按**名字**分开】
    # 这条哨兵的本意是"**四步**不许在别处被拆着调"——那是 `expect_unlink` 那一族
    # （`sweep → cancel → 动行 → expectUnlink`；四步被拆开就会漏取消或漏动行）。
    # `expect_add` 是**另一族**：它的生产者是 `locateExternal`（写标记），
    # 它本来就是"标记 → 拷贝 → 失败烧"三步，
    # 不夹取消、不夹动行。那条流在 `canvas/asset_missing.py` ⇒
    # 按名字开白名单：**`expect_add` 允许多一个 `canvas/asset_missing.py`，
    # `expect_unlink` 一个都不放宽**（它仍是 file_ops 独家，四步的次序只有一处）。
    allowed_by_name = {
        "expect_unlink": {"canvas/file_ops.py", "canvas/asset_event_gate.py"},
        "expect_add": {
            "canvas/file_ops.py",
            "canvas/asset_event_gate.py",
            "canvas/asset_missing.py",
        },
    }
    offenders: list[str] = []
    for path in source_root.rglob("*.py"):
        relative = path.relative_to(source_root).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if name in allowed_by_name and relative not in allowed_by_name[name]:
                offenders.append(f"{relative}:{node.lineno}:{name}")
    assert offenders == [], f"生产者的口在别处被调了：{offenders}"
