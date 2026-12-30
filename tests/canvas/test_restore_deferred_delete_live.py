"""P1 复现（真监听链）：「恢复版本」不得在 5.5 秒后连坐清掉该文档的行与整段版本史。

链B·B10 的后端 P1。现场＝**真** `Vault` + **真** `WatcherSubscription`
（本仓唯一的生产装配点：`AssetWatcher → AssetEventGate → AssetHandlers`，`src/server/entry.py` 的 `WatcherSubscription`）
+ **真定时器**（`RENAME_GRACE_MS = 5500` 真等）+ **真** `TextVersion.restore`。
工作区是 pytest 的临时目录——不碰任何真工作区。

机制（本文件钉住的那条链）：

1. `restore` 走 `os.replace(tmp, doc.md)`（`src/canvas/text_versions.py` 的 `TextVersion.restore`；先写 tmp 再改名，
   崩溃时文件保持不动）——Windows 上这条原子覆写对监听器**表现为**"目标先被报 `deleted`、
   新件随后 `moved` 进来"（监听器报出的事件序如此）；
2. `deleted` 过写完成闸（只拦 ADD/CHANGE）与回声闸（恢复这条路没打 `expect_unlink` 标记）
   ⇒ `src/canvas/asset_handlers.py` 的 `handle_unlink` 排上 5.5 秒宽限；
3. `moved` 的目标端按 ADD 处置：换了 ino 配不上对 ⇒ `enroll_asset` upsert **命中同一行**
   （`inserted=false`，行还在、id 没变）；
4. 到点重查只比 id —— id 仍相等 ⇒ **放行硬删**，
   外键级联把 `text_document_versions` 整段清掉；而**文件一直在盘上**。

⇒ 这样每恢复一次就自毁一次历史。本用例钉住的行为：到点先复核磁盘再决定，
**行、版本行、文件三者都还在**，且不发 `removed`（失败时是行查 `None`、版本行 0、事件里出 `removed`）。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from canvas.asset_handlers import CHANGE_REMOVED
from canvas.text_versions import TextVersion
from canvas.vault import Vault
from canvas.vault_echo import RENAME_GRACE_MS
from server.entry import WatcherSubscription

LIVE_TIMEOUT_S = 20.0
# 事件落地（真 watchdog）与两次真时延（写后 200ms 稳定窗）都要等；给足余量，慢机器不假红。
SETTLE_S = 0.6


def _wait_for(predicate: Callable[[], bool], *, timeout_s: float = LIVE_TIMEOUT_S) -> bool:
    """轮询到条件成立。真监听是异步的：常数 sleep 在慢机器上会假红。"""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


class _Live:
    """一条真的生产链 + 一个真版本服务；`events` 收 handler 发出来的资产变更事件。"""

    def __init__(self, workspace: Path) -> None:
        self.workspace = workspace
        self.vault = Vault(workspace)
        self.events: list[dict[str, Any]] = []
        self.subscription = WatcherSubscription(workspace, self.vault, emit=self.events.append)
        self.service = TextVersion(self.vault, workspace)

    def write(self, rel: str, body: str) -> Path:
        """裸写一份文件（与编辑器那条路同形：`fs.writeFile`，无临时件）。"""
        target = self.workspace / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(body)
        return target

    def versions_of(self, rel: str) -> list[dict[str, Any]]:
        rows = self.vault.text_versions() or {}
        return [row for row in rows.values() if row.get("relPath") == rel]

    def removed_paths(self) -> list[str]:
        return [event["path"] for event in self.events if event["type"] == CHANGE_REMOVED]


@pytest.fixture
def live(tmp_path: Path) -> Iterator[_Live]:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    harness = _Live(workspace)
    harness.subscription.start()
    try:
        time.sleep(0.3)
        yield harness
    finally:
        harness.subscription.dispose()


def test_恢复版本_宽限到点不删行_整段版本史仍在(live: _Live) -> None:
    """★ P1：恢复 → 等过 5.5 秒宽限 → 行在、版本行在、文件在，且没发过 `removed`。"""
    doc = live.write("doc.md", "v1\n")
    assert _wait_for(lambda: live.vault.get_by_path("doc.md") is not None), "入册没等到"
    asset_id = live.vault.get_by_path("doc.md")["id"]

    saved = live.service.save({"assetId": asset_id, "title": "第一版"})
    version_id = saved["version"]["id"]

    live.write("doc.md", "v2\n")  # 编辑器那条路：裸写
    time.sleep(SETTLE_S)
    assert len(live.versions_of("doc.md")) == 1, "前提：此刻只有存下的那一版"

    live.service.restore(version_id)
    assert doc.read_text(encoding="utf-8") == "v1\n", "前提：恢复真把文件覆写成 v1"
    assert len(live.versions_of("doc.md")) == 2, "前提：恢复顺手存了'恢复前的内容'那一版"

    # 前提：覆写那条 `deleted(doc.md)` 真把 5.5 秒宽限排上了（没排上就说明这条机制没走到）
    assert _wait_for(
        lambda: "doc.md" in live.subscription.handlers.pending_deletions.pending_paths()
    ), "前提：覆写的 deleted 事件没到（真监听没起来？）——这一格没测到"

    # 等它到点（到点会先摘记录再做事，所以摘空之后再多给半秒让删行那一步跑完）
    assert _wait_for(
        lambda: not live.subscription.handlers.pending_deletions.pending_paths(),
        timeout_s=RENAME_GRACE_MS / 1000.0 + 10.0,
    ), "宽限定时器没到点"
    time.sleep(0.5)

    survived = live.vault.get_by_path("doc.md")
    assert survived is not None, "★ 行被连坐删了——恢复一次自毁一次（P1 会丢数据）"
    assert survived["id"] == asset_id, "行必须还是原来那一行（id 没变）"
    assert doc.exists(), "文件一直在盘上"
    assert len(live.versions_of("doc.md")) == 2, "★ 整段版本史被外键级联清了（P1 会丢数据）"
    assert live.removed_paths() == [], "不该发 removed——资产面那一格没消失"
