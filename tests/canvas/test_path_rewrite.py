"""`vault_store/path_rewrite.py` 的直接用例 —— ★ A-7：短命连接的 pragma 补齐。

## 这一文件管什么

A-7：`rewrite_asset_paths` 的短命连接
（`sqlite3.connect(db_path, isolation_level=None)`）必须显式设
`busy_timeout`——指向活库且有写在飞时，缺少它会让改写按"立即 BUSY"
形态静默少改（`rewritten` 计数偏少）。
best-effort 契约内，防御性显式设置 pragma 即可（P3）；其余 pragma 不设，
避免越权改暂存库语义。

## 关于"读值断言有没有牙齿"

Python 的 `sqlite3.connect` 默认 `timeout=5.0`，**本身就等效**把 `busy_timeout`
设成 5000ms ⇒ 光断言"读出来是 5000"分不清「显式设了」和「吃的默认值」。所以
本文件三条各管一段，缺一条就漏：

1. `PRAGMA_STATEMENTS` **表本身**（显式语句）——删掉设定时红的是这一条；
2. 真开库读值（`_open_connection` 开的连接上 `PRAGMA busy_timeout` 回 5000）
   —— 辅助函数被绕过 / 值被改时红；
3. **争用行为**：另一连接持写锁时**排队等待**（busy_timeout 生效）而不是
   当场败退 —— 这一条钉的是行为不回退（"隐式默认"下也绿）。
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from pathlib import Path

from canvas.vault_store import path_rewrite
from canvas.vault_store.path_rewrite import rewrite_asset_paths

# ---------------------------------------------------------------------------
# 1. 显式语句表（有牙齿的那一条）
# ---------------------------------------------------------------------------


def test_pragma_statements_显式busy_timeout() -> None:
    """★ 只补 `busy_timeout` 一条、值 5000（与 `vault_store` 同值）。

    改坏了怎么红：删掉设定 / 改值 / 加别的 pragma（越权改暂存库语义）→ 本用例红。
    """
    assert path_rewrite.PRAGMA_STATEMENTS == ("PRAGMA busy_timeout = 5000",)


# ---------------------------------------------------------------------------
# 2. 真开库读值
# ---------------------------------------------------------------------------


def test_短命连接开库即设busy_timeout(tmp_path: Path) -> None:
    """`_open_connection` 开的连接上读回 5000ms。

    改坏了怎么红：辅助函数被绕过（调用点自己 `sqlite3.connect`）时读值仍是
    5000（默认值）——所以这条**必须**与 `PRAGMA_STATEMENTS` 断言合看；值是这条的职责。
    """
    db = tmp_path / "index.sqlite"
    connection = path_rewrite._open_connection(str(db))
    try:
        got = connection.execute("PRAGMA busy_timeout").fetchone()[0]
        assert got == 5000, f"busy_timeout 应为 5000，实得 {got!r}（A-7 回归）"
    finally:
        connection.close()


# ---------------------------------------------------------------------------
# 3. 争用行为：排队等待，而不是当场败退
# ---------------------------------------------------------------------------


def _seed_assets(db: Path) -> None:
    connection = sqlite3.connect(str(db), isolation_level=None)
    try:
        connection.execute("CREATE TABLE assets (path TEXT, candidate_path TEXT)")
        connection.execute("INSERT INTO assets (path, candidate_path) VALUES ('/old', '/old')")
    finally:
        connection.close()


def test_争用_持锁者让路后改写排队成功(tmp_path: Path, caplog) -> None:
    """另一连接持写锁 0.3s 时，改写**排队等待**（不立即败退）；让路后命中数正确。

    改坏了怎么红：把 busy_timeout 砍成 0（或改走 `timeout=0` 的连接）→ 改写当场
    吃 `database is locked`、warn 跳过、`rewritten == 0` → 两条断言都红。
    """
    db = tmp_path / "index.sqlite"
    _seed_assets(db)

    holder = sqlite3.connect(str(db), isolation_level=None, check_same_thread=False)
    holder.execute("BEGIN IMMEDIATE")  # 拿住 RESERVED 写锁
    releaser = threading.Timer(0.3, holder.execute, args=("COMMIT",))
    releaser.start()

    try:
        with caplog.at_level(logging.WARNING):
            result = rewrite_asset_paths(
                str(db), [{"from": "/old", "to": "/new"}], logging.getLogger("test.path_rewrite")
            )
        assert result == {"rewritten": 1}, f"排队等待后应命中 1 条，实得 {result!r}"
        warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
        assert warnings == [], f"持锁者的 0.3s 内不应有 warn 跳过：{warnings!r}"
    finally:
        releaser.join()
        holder.close()

    check = sqlite3.connect(str(db))
    try:
        assert check.execute("SELECT path, candidate_path FROM assets").fetchall() == [
            ("/new", "/new")
        ]
    finally:
        check.close()
