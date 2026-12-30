"""资产事件源：三个 handler + 改名配对——真监听那一半。（存储第 2b 步第 2 包）

这一半只钉一件事：**内核真给的那几条原生事件，最后落成了什么**。真 watchdog（真起线程、
真动盘）+ 真 `Vault` + **真定时器**（不注入假池，5.5 秒是实等）。

四格对照：

| 格 | 内核给的 | 该落成 |
|---|---|---|
| 同目录改名 | `moved:a->b`（+`modified:b`） | 一条 `renamed`，行跟着走 |
| 跨目录改名 | `deleted:a` + `added:sub/b`（+`modified`） | 同上（靠 `(dev,ino)` 配出来） |
| 连续两次改名 | `moved:a->c` + `modified:b` + `moved:b->c`（内核会塌） | 最终只剩一行 `c.md` |
| 真删除 | `deleted:x` | 5.5 秒后硬删 + 一条 `removed` |

断言取"至少一条 / 一条都没有 / 最终只剩一行"这个粒度——同批新建会给子文件**重复**
`created`，按条数断言是看运气。所以"这次改名没发 created"一律用
**改动前后切片**来判（`live.since(mark)`），不是全局计数（建文件本身也发 `created`）。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from canvas.asset_handlers import (
    CHANGE_CREATED,
    CHANGE_REMOVED,
    CHANGE_RENAMED,
    CHANGE_UPDATED,
    ROW_FIELD_ID,
    AssetHandlers,
)
from canvas.asset_watcher import AssetWatcher
from canvas.vault import Vault
from canvas.vault_echo import RENAME_GRACE_MS

RUNTIME_DIR = "toolkit"
LIVE_TIMEOUT_S = 20.0


def _wait_for(predicate: Callable[[], bool], *, timeout_s: float = LIVE_TIMEOUT_S) -> bool:
    """轮询到条件成立。Why 轮询而不是 sleep 常数：真监听是异步的，常数在慢机器上假红。"""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


@dataclass
class _Live:
    """真监听现场：真 watcher + 真定时器，`emit` 落进 `events`。"""

    workspace: Path
    events: list[dict[str, Any]] = field(default_factory=list)
    vault: Vault = field(init=False)
    watcher: AssetWatcher = field(init=False)
    handlers: AssetHandlers = field(init=False)

    def __post_init__(self) -> None:
        self.vault = Vault(self.workspace)
        # 两根线互为对方的一半（watcher 要 handler 当回调，handler 要 watcher 当 runtime
        # ignore 的宿主），所以回调先过一个占位盒子，装好之后再指过去。
        router: list[AssetHandlers] = []
        self.watcher = AssetWatcher(self.workspace, lambda event: router[0].handle_event(event))
        self.handlers = AssetHandlers(self.vault, self.events.append, runtime_ignore=self.watcher)
        router.append(self.handlers)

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

    def assert_no_pending_deletion(self) -> None:
        """改名成功后旧行的延迟删除必须**当场作废**——留一个到点就删新行。"""
        assert len(self.handlers.pending_deletions) == 0, "改名没把旧行的延迟删除取消掉"


@pytest.fixture
def live(tmp_path: Path) -> Iterator[_Live]:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    harness = _Live(workspace=workspace)
    harness.watcher.start()
    try:
        time.sleep(0.3)
        yield harness
    finally:
        harness.watcher.stop()


def test_真监听_同目录改名一条renamed(live: _Live) -> None:
    """`moved:a.md->b.md` ⇒ 一条 `renamed`（id 不变、`old_path` 是旧名），没多出 created。"""
    live.write("a.md")
    assert live.wait_row("a.md"), "入册没等到"
    original_id = live.vault.get_by_path("a.md")[ROW_FIELD_ID]
    mark = live.mark()
    (live.workspace / "a.md").rename(live.workspace / "b.md")
    assert _wait_for(lambda: bool(live.types_of(CHANGE_RENAMED))), "没等到 renamed"
    renamed = live.types_of(CHANGE_RENAMED)
    assert len(renamed) == 1
    assert renamed[0]["old_path"] == "a.md"
    assert renamed[0]["row"]["path"] == "b.md"
    assert renamed[0]["row"][ROW_FIELD_ID] == original_id, "改名不是换行"
    kinds = [event["type"] for event in live.since(mark)]
    # 内核还会补一条 `modified:b.md`（→ 一条 updated），所以只钉"改名那一条 + 别的不许多"。
    assert kinds.count(CHANGE_RENAMED) == 1
    assert set(kinds) <= {CHANGE_RENAMED, CHANGE_UPDATED}, kinds
    assert live.vault.get_by_path("a.md") is None
    assert live.vault.get_by_path("b.md") is not None
    live.assert_no_pending_deletion()


def test_真监听_跨目录改名靠身份配出来(live: _Live) -> None:
    """跨目录那条路内核**不给 `moved`**（退化成 `deleted` + `created`），靠 `(dev,ino)` 配。

    这一格就是配对存在的理由：没有它，跨目录移动在库里表现为"少一行、多一行"，id 全换。
    """
    (live.workspace / "sub").mkdir()
    live.write("a.md")
    assert live.wait_row("a.md"), "入册没等到"
    original_id = live.vault.get_by_path("a.md")[ROW_FIELD_ID]
    mark = live.mark()
    (live.workspace / "a.md").rename(live.workspace / "sub" / "b.md")
    assert _wait_for(lambda: bool(live.types_of(CHANGE_RENAMED))), "没等到 renamed"
    renamed = live.types_of(CHANGE_RENAMED)
    assert len(renamed) == 1, "配上了就只能配一次"
    assert renamed[0]["old_path"] == "a.md"
    assert renamed[0]["row"]["path"] == "sub/b.md"
    assert renamed[0]["row"][ROW_FIELD_ID] == original_id
    assert CHANGE_CREATED not in [event["type"] for event in live.since(mark)], "配上了不该发 created"
    assert live.vault.get_by_path("a.md") is None
    assert live.vault.get_by_path("sub/b.md") is not None
    live.assert_no_pending_deletion()


def test_真监听_连续两次改名最终只有一行(live: _Live) -> None:
    """连做两次改名：内核可能把中间的 `b.md` 整个塌掉（`moved:a->c` + 幽灵 `moved:b->c`）。

    两种形态都必须收敛到"最终一行 `c.md`、id 还是最开始那个、没有 created/removed"：
    塌了的那次靠 `inserted=False` 不发事件与 `change` 的"没行就 return"
    把幽灵吃掉；没塌的那次靠两次配对。
    """
    live.write("a.md")
    assert live.wait_row("a.md"), "入册没等到"
    original_id = live.vault.get_by_path("a.md")[ROW_FIELD_ID]
    mark = live.mark()
    (live.workspace / "a.md").rename(live.workspace / "b.md")
    (live.workspace / "b.md").rename(live.workspace / "c.md")
    assert _wait_for(lambda: live.vault.get_by_path("c.md") is not None), "行没跟到 c.md"
    time.sleep(0.5)
    assert live.vault.get_by_path("a.md") is None
    assert live.vault.get_by_path("b.md") is None
    final = live.vault.get_by_path("c.md")
    assert final is not None and final[ROW_FIELD_ID] == original_id
    kinds = [event["type"] for event in live.since(mark)]
    assert CHANGE_CREATED not in kinds, "改名连塌了也不该当新建"
    assert CHANGE_REMOVED not in kinds, "改名不该删行"
    assert CHANGE_RENAMED in kinds, "至少给出一条 renamed"
    assert live.types_of(CHANGE_RENAMED)[-1]["row"]["path"] == "c.md"
    live.assert_no_pending_deletion()


def test_真监听_真删除要走完宽限才硬删(live: _Live) -> None:
    """不改名的删除：**实等 5.5 秒**才发 `removed`，且是硬删（未过滤查也为空）。

    这一格同时是"宽限是真的"的证据：`removed` 到达的时刻离 unlink 至少 5.4 秒——真要是
    立刻删，这条 wait 会提前返回。
    """
    live.write("gone.md")
    assert live.wait_row("gone.md"), "入册没等到"
    (live.workspace / "gone.md").unlink()
    unlinked_at = time.monotonic()
    assert _wait_for(lambda: bool(live.types_of(CHANGE_REMOVED))), "没等到 removed"
    elapsed_s = time.monotonic() - unlinked_at
    assert elapsed_s >= RENAME_GRACE_MS / 1000.0 - 0.1, f"宽限没走完就删了：{elapsed_s:.2f}s"
    assert live.vault.get_by_path_unfiltered("gone.md") is None, "软删的话这一格还在"
    assert [event["path"] for event in live.types_of(CHANGE_REMOVED)] == ["gone.md"]


def test_真监听_哨兵进出端到端(live: _Live) -> None:
    """`pyvenv.cfg` 真被建出来 / 真被删掉：进运行时忽略名单 → 不入册 → 解冻。

    2b-1 的两个哨兵 handler 都依赖"事件送得出来"：这一格把它们接上真监听，
    覆盖 `is_under_runtime_ignore` 的进入与退出。
    """
    live.write(f"{RUNTIME_DIR}/pyvenv.cfg", "[venv]")
    assert _wait_for(lambda: live.watcher.is_under_runtime_ignore(f"{RUNTIME_DIR}/x.md")), "没登记"
    assert live.vault.get_by_path_unfiltered(f"{RUNTIME_DIR}/pyvenv.cfg") is None
    assert live.events == []
    (live.workspace / RUNTIME_DIR / "pyvenv.cfg").unlink()
    assert _wait_for(lambda: not live.watcher.is_under_runtime_ignore(f"{RUNTIME_DIR}/x.md")), "没解冻"
