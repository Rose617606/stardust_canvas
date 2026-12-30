"""A6：DB 侧观测 —— 库大小、格式化、软跳/BUSY 计数。

判据：① 能回答「库多大」（一条命令/一个数值）；② 能回答「有没有 BUSY／
慢操作」（计数器**或**日志行）；③ 两次观测可对比。本文件是**纯函数层**：统计（取现成
connection，不新开连接）、格式化、计数分类；「开机各打一行」的接线在 `server/entry.py`
（vault 库）与 `asset_center/store.py`（asset-center 库），两处各有测试钉着。

★ 为什么库大小走 PRAGMA 乘积而不是 `os.stat`：`-wal` 里可能有未 checkpoint 的页，
stat 只看主文件会偏小；PRAGMA 读的是 SQLite 自己的账（与引擎一致）。

★ 计数是**进程内、非持久**（重启归零）——「两次观测可对比」靠日志行里的累计值
（同进程单调递增）；跨重启对比看日志时间线。不假装是持久账。
"""

from __future__ import annotations

import sqlite3
from typing import Final

# SQLite BUSY 家族的文案（sqlite3 的 message 是英文；锁冲突的三种形态 + 泛 busy）。
# 判据：`SQLITE_BUSY` 系（含 `SQLITE_BUSY_SNAPSHOT` 一类）——不靠 errorcode
# 而靠 message，因为标准库 `sqlite3` 的 errorcode 在部分路径上是 None。
_BUSY_MARKERS: Final[tuple[str, ...]] = (
    "database is locked",
    "database table is locked",
    "database schema is locked",
    "database is busy",
)

_soft_failure_total = 0
_busy_failure_total = 0


def database_size_bytes(connection: sqlite3.Connection) -> int:
    """库的逻辑大小（`page_count × page_size`）。取**现成**连接，不新开。"""
    page_count = connection.execute("PRAGMA page_count").fetchone()[0]
    page_size = connection.execute("PRAGMA page_size").fetchone()[0]
    return int(page_count) * int(page_size)


def format_database_size(size_bytes: int) -> str:
    """人类可读：0 B ／ ≥1 MiB 走 MiB（一位小数）／其余走 KiB；括号里精确字节数。"""
    if size_bytes <= 0:
        return "0 B"
    mib = size_bytes / (1024 * 1024)
    if mib >= 1:
        return f"{mib:.1f} MiB ({size_bytes:,} B)"
    return f"{size_bytes / 1024:.1f} KiB ({size_bytes:,} B)"


def record_soft_failure(error: sqlite3.Error) -> tuple[int, int]:
    """记一次 best-effort 软跳，返回 `(soft_total, busy_total)`。

    Why 把总数拼进既有 warn 行、而不是立专用指标端：本仓没有指标采集端
    （A6 判据②选的是「计数器**或**日志行」）——拼进日志 = 零新设施、两次观测可对比。
    """
    global _soft_failure_total, _busy_failure_total
    _soft_failure_total += 1
    text = str(error).lower()
    if any(marker in text for marker in _BUSY_MARKERS):
        _busy_failure_total += 1
    return _soft_failure_total, _busy_failure_total


def soft_failure_total() -> int:
    """软跳总数（供测试观测；单调递增，进程内）。"""
    return _soft_failure_total


def busy_failure_total() -> int:
    """其中 BUSY 家族的总数（供测试观测；单调递增，进程内）。"""
    return _busy_failure_total


__all__ = [
    "busy_failure_total",
    "database_size_bytes",
    "format_database_size",
    "record_soft_failure",
    "soft_failure_total",
]
