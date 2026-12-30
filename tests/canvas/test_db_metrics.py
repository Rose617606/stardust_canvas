"""A6 回归：DB 侧三项度量——库大小、格式化、软跳/BUSY 计数。

A6 判据：① 能回答「库多大」（一条命令/一个数值）；② 能回答「有没有 BUSY/慢操作」
（计数器或日志行）；③ 两次取值可对比。纯函数与 `VaultStore` 各给一个数值；
「开机打一行」的接线由 `tests/server/test_entry_boot.py` 覆盖。

**一处边界**：计数是进程内、非持久（重启归零）——「两次取值可对比」靠日志行里的
累计值（同进程单调递增）；跨重启对比看日志时间线。不宣称是持久计数。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from canvas import db_metrics
from canvas.vault_store import VaultStore

# ---------------------------------------------------------------------------
# 判据①的格式化
# ---------------------------------------------------------------------------


def test_格式_零与KiB与MiB三档() -> None:
    """撤法/牙齿：改档位阈值 / 改小数位 / 去掉字节数括号 → 本用例红。"""
    assert db_metrics.format_database_size(0) == "0 B"
    assert db_metrics.format_database_size(1536) == "1.5 KiB (1,536 B)"
    assert db_metrics.format_database_size(2_516_582) == "2.4 MiB (2,516,582 B)"
    # 边界：正好 1 MiB 走 MiB 档（不落 KiB）
    assert db_metrics.format_database_size(1_048_576) == "1.0 MiB (1,048,576 B)"


# ---------------------------------------------------------------------------
# 判据①的库大小取值（PRAGMA 乘积；与引擎自身计数一致）
# ---------------------------------------------------------------------------


def test_库大小读数_等于pragma乘积(tmp_path: Path) -> None:
    """`database_size_bytes` 等于 `PRAGMA page_count × page_size`，且 > 0。

    撤法/牙齿：改用 `os.stat`（WAL 未 checkpoint 时偏小）/ 换错乘数 → 本用例红。
    """
    connection = sqlite3.connect(str(tmp_path / "probe.sqlite"))
    try:
        connection.execute("CREATE TABLE t (x TEXT)")
        connection.execute("INSERT INTO t VALUES ('a')")
        page_count = connection.execute("PRAGMA page_count").fetchone()[0]
        page_size = connection.execute("PRAGMA page_size").fetchone()[0]
        size = db_metrics.database_size_bytes(connection)
        assert size == page_count * page_size
        assert size > 0
    finally:
        connection.close()


def test_vault_store_库大小读数(tmp_path: Path) -> None:
    """`VaultStore.index_size_bytes()` 走它自己的连接（sqlite 访问守在包内）。

    撤法/牙齿：把方法删掉 / 换成 stat → 本用例红（属性不存在或与 pragma 对不上）。
    ★ 'database' 是 handle 闸的禁词根（IT-7）——故本方法名取 `index_size_bytes`。
    """
    store = VaultStore.open(tmp_path / "ws")
    try:
        size = store.index_size_bytes()
        page_count = store._connection.execute("PRAGMA page_count").fetchone()[0]
        page_size = store._connection.execute("PRAGMA page_size").fetchone()[0]
        assert size == page_count * page_size
        assert size > 0
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 判据②：软跳 / BUSY 计数（分类＋单调递增）
# ---------------------------------------------------------------------------


def test_软跳计数_busy与其余分开记() -> None:
    """`database is locked` 进 busy；其它 sqlite 错只进 soft——两个总账互不污染。

    撤法/牙齿：把分类删了（全算 soft）/ busy 标记漏一个 → 本用例红。
    """
    soft0 = db_metrics.soft_failure_total()
    busy0 = db_metrics.busy_failure_total()

    soft, busy = db_metrics.record_soft_failure(sqlite3.OperationalError("database is locked"))
    assert (soft, busy) == (soft0 + 1, busy0 + 1), "busy 应同时进 soft 与 busy 两个总账"

    soft, busy = db_metrics.record_soft_failure(sqlite3.OperationalError("no such table: assets"))
    assert (soft, busy) == (soft0 + 2, busy0 + 1), "非 busy 只进 soft，不许污染 busy"
