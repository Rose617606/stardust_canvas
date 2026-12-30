"""P1 / S1：vault 存储的库路径、pragma、锁、事务与关库行为测试。

覆盖：正常（开库建目录、六条 pragma、真开库读数）、边界（重开幂等、关库幂等、
文件名守卫）、异常（journal 超前拒开、事务里抛错回滚）。

五条 pragma 各有断言；第六项不是 pragma，而是
`sqlite3.connect(..., check_same_thread=False)`，由一条**行为**测试钉住
（从别的线程使用同一条连接），而不是读 pragma 值。

**`busy_timeout` 那条断言为什么需要两条**：Python 的 `sqlite3.connect` 默认
`timeout=5.0`，它本身就会把 `busy_timeout` 设成 5000 ms ⇒ **只断言"读出来是
5000"分不清"模块显式设过"和"吃的是默认值"**。所以另有一条断言直接比对
`PRAGMA_STATEMENTS` 这张表的完整内容与顺序；删掉 `busy_timeout` 那一行时红的是
表断言，不是读值断言。两条各管一段，缺一条就漏。
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

import pytest

from canvas.asset_center.migrations import SchemaAheadError
from canvas.vault_store import VaultStore

# 包顶层只导出 `VaultStore` 与错误类型；其余名字从各自模块路径导入。
# P2/P3/P4 三个子仓库也用同样的导入路径。
from canvas.vault_store.store import (
    PRAGMA_STATEMENTS,
    WORKSPACE_ASSET_INDEX_FILENAME,
    resolve_workspace_asset_index_path,
)

# 开库时执行五条 pragma；语句文本与执行顺序由下面的期望表钉住：
# journal_mode → busy_timeout → synchronous → foreign_keys → cache_size。
_EXPECTED_PRAGMA_STATEMENTS = (
    "PRAGMA journal_mode = WAL",
    "PRAGMA busy_timeout = 5000",
    "PRAGMA synchronous = NORMAL",
    "PRAGMA foreign_keys = ON",
    "PRAGMA cache_size = -8000",
)


def _open(tmp_path: Path) -> VaultStore:
    return VaultStore.open(tmp_path / "ws")


# ---------------------------------------------------------------------------
# 库路径
# ---------------------------------------------------------------------------


def test_open_creates_workspace_and_stardust_index(tmp_path: Path) -> None:
    """库落在 `<ws>/.stardust/index.sqlite`，工作区与 `.stardust/` 由开库自己建。

    改坏了怎么红：改库路径常量 / 去掉 `mkdir(parents=True)` → `is_file()` 为假。
    开库发生在 `Canvas.__init__` 时，工作区可能尚不存在，因此开库必须
    自己把目录建起来。
    """
    store = _open(tmp_path)
    try:
        index_path = Path(store.index_path)
        assert index_path == tmp_path / "ws" / ".stardust" / WORKSPACE_ASSET_INDEX_FILENAME
        assert index_path.name == "index.sqlite"
        assert index_path.parent.name == ".stardust"
        assert index_path.is_file()
    finally:
        store.close()


def test_index_filename_must_be_a_basename(tmp_path: Path) -> None:
    """文件名守卫：空 / `.` / `..` / 含分隔符与通配符 → 拒。

    改坏了怎么红：守卫删掉 → 库路径可由调用方决定，各处 `pytest.raises` 变红。
    """
    for bad_name in ("", ".", "..", "nested/index.sqlite", "..\\escape.sqlite", "index.sqlite:x"):
        with pytest.raises(ValueError):
            resolve_workspace_asset_index_path(tmp_path, bad_name)
        with pytest.raises(ValueError):
            VaultStore(tmp_path / "ws", bad_name)


# ---------------------------------------------------------------------------
# 六条 pragma
# ---------------------------------------------------------------------------


def test_pragma_statements_are_the_copied_five_in_original_order() -> None:
    """语句表本身：五条 pragma 的完整文本与顺序（这一条才有牙齿，见模块 docstring）。

    改坏了怎么红：删掉 `busy_timeout` 那行 / 调换顺序 / 改值 → 本用例红。
    """
    assert PRAGMA_STATEMENTS == _EXPECTED_PRAGMA_STATEMENTS


def test_five_pragmas_read_back_from_a_really_opened_store(tmp_path: Path) -> None:
    """真开库之后五条 pragma 的读数（顺序见 `_EXPECTED_PRAGMA_STATEMENTS`）。

    改坏了怎么红：`apply_pragmas` 不执行 / 被挪到 `run_migrations` 之后 → 读数变
    （`synchronous` 回 2、`cache_size` 回 -2000、`journal_mode` 回 delete）。
    """
    store = _open(tmp_path)
    try:
        read_back = {}
        for name in ("journal_mode", "busy_timeout", "synchronous", "foreign_keys", "cache_size"):
            read_back[name] = store._connection.execute(f"PRAGMA {name}").fetchone()[0]
        assert read_back == {
            "journal_mode": "wal",
            "busy_timeout": 5000,
            "synchronous": 1,  # 1 = NORMAL（WAL 下的正确搭配；FULL 是 2）
            "foreign_keys": 1,  # ON
            "cache_size": -8000,  # 8 MiB
        }
    finally:
        store.close()


def test_connection_is_usable_from_another_thread(tmp_path: Path) -> None:
    """第六条 —— `check_same_thread=False`，由行为证明。

    为什么不能只读源码：`sqlite3` 的线程亲和是**运行期**检查。`Vault` 有五条路由
    在 `asyncio.to_thread` 里调 `enroll_asset`，确实跨线程。
    改坏了怎么红：去掉 `check_same_thread=False` → 子线程里 `ProgrammingError`，
    `thread_errors` 非空，本用例红。
    """
    store = _open(tmp_path)
    try:
        value: list[int] = []
        thread_errors: list[BaseException] = []

        def _query_from_worker_thread() -> None:
            try:
                value.append(store._connection.execute("SELECT 1").fetchone()[0])
            except BaseException as error:  # noqa: BLE001 —— 记下来给断言看
                thread_errors.append(error)

        thread = threading.Thread(target=_query_from_worker_thread)
        thread.start()
        thread.join(5)
        assert thread_errors == []
        assert value == [1]
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 锁与写事务（D4 + D6）
# ---------------------------------------------------------------------------


def test_write_transaction_commits_and_yields_no_handle(tmp_path: Path) -> None:
    """写事务提交、且**故意不 yield 连接**：连接句柄不出公开面。

    改坏了怎么红：改成 `yield self._connection` → `handle is None` 红（同时会撞
    `test_vault_store_handle_gate.py`）；不 COMMIT → 表不存在。
    """
    store = _open(tmp_path)
    try:
        with store.write_transaction() as handle:
            assert handle is None
            store._connection.execute("CREATE TABLE probe (id INTEGER)")
            assert store.in_transaction is True
        assert store.in_transaction is False
        assert store._connection.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='table' AND name='probe'"
        ).fetchone()[0] == 1
    finally:
        store.close()


def test_write_transaction_rolls_back_on_error(tmp_path: Path) -> None:
    """写事务里抛错 ⇒ 整块回滚、事务关上（D6）。

    改坏了怎么红：`except` 分支不回滚 → 表留在盘上；不回退深度 → `in_transaction` 红。
    """
    store = _open(tmp_path)
    try:
        with pytest.raises(ValueError, match="boom"):
            with store.write_transaction():
                store._connection.execute("CREATE TABLE probe (id INTEGER)")
                raise ValueError("boom")
        assert store.in_transaction is False
        assert store._connection.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='table' AND name='probe'"
        ).fetchone()[0] == 0
    finally:
        store.close()


def test_write_transaction_is_reentrant_and_commits_once(tmp_path: Path) -> None:
    """嵌套调用并入外层事务：内层不 COMMIT，外层抛错则**内外一起回滚**。

    改坏了怎么红：内层多起一个 `BEGIN IMMEDIATE` → `database is locked` 或
    "cannot start a transaction within a transaction"；内层自己 COMMIT → 外层抛错后
    `inner` 那行还在（断言 `rows == []` 红）。
    """
    store = _open(tmp_path)
    try:
        store._connection.execute("CREATE TABLE probe (tag TEXT)")
        with pytest.raises(RuntimeError, match="outer"):
            with store.write_transaction():
                store._connection.execute("INSERT INTO probe (tag) VALUES ('outer')")
                with store.write_transaction():
                    store._connection.execute("INSERT INTO probe (tag) VALUES ('inner')")
                    # 嵌套**当下**深度是 2；出内层回到 1、出外层回 0（没多起一个 BEGIN）
                    assert store._write_depth == 2
                assert store._write_depth == 1
                raise RuntimeError("outer")
        assert store.in_transaction is False
        assert store._connection.execute("SELECT tag FROM probe").fetchall() == []

        # 反向：正常走完时内外一起提交
        with store.write_transaction():
            store._connection.execute("INSERT INTO probe (tag) VALUES ('outer')")
            with store.write_transaction():
                store._connection.execute("INSERT INTO probe (tag) VALUES ('inner')")
        assert sorted(row[0] for row in store._connection.execute("SELECT tag FROM probe")) == [
            "inner",
            "outer",
        ]
    finally:
        store.close()


def test_write_transaction_takes_the_write_lock_immediately(tmp_path: Path) -> None:
    """`BEGIN IMMEDIATE` 的判别测试（D6）：另一个连接持写锁时，这里**会等**。

    为什么这条能判别 IMMEDIATE 与 deferred：deferred 的 `BEGIN` **不取锁**，会立刻
    返回（测试里那个线程 0.25 s 内就跑完了）；IMMEDIATE 会去拿写锁、按
    `busy_timeout = 5000` 排队等，所以线程此刻必然还活着。
    改坏了怎么红：把 `BEGIN IMMEDIATE` 改回 `BEGIN` → `thread.is_alive()` 红。
    """
    store = _open(tmp_path)
    other_connection = sqlite3.connect(store.index_path)
    try:
        other_connection.execute("BEGIN IMMEDIATE")  # 先占住写锁
        entered: list[bool] = []
        thread_errors: list[BaseException] = []

        def _write_from_worker_thread() -> None:
            try:
                with store.write_transaction():
                    entered.append(True)
            except BaseException as error:  # noqa: BLE001 —— 记下来给断言看
                thread_errors.append(error)

        thread = threading.Thread(target=_write_from_worker_thread)
        thread.start()
        thread.join(0.25)
        assert thread.is_alive(), "deferred BEGIN 会立刻返回；这里应该还在等写锁"
        assert entered == []

        other_connection.execute("ROLLBACK")
        thread.join(10)
        assert thread_errors == []
        assert entered == [True]
    finally:
        other_connection.close()
        store.close()


# ---------------------------------------------------------------------------
# 生命周期
# ---------------------------------------------------------------------------


def test_close_is_idempotent_and_truncates_the_wal(tmp_path: Path) -> None:
    """关库：先截断 WAL 再关连接，可重复调用。

    改坏了怎么红：去掉 `wal_checkpoint(TRUNCATE)` → `-wal` 侧车留在盘上；
    去掉幂等守卫 → 第二次 `close()` 抛 `ProgrammingError`。
    """
    store = _open(tmp_path)
    index_path = Path(store.index_path)
    store.close()
    assert not (index_path.parent / "index.sqlite-wal").exists()
    assert not (index_path.parent / "index.sqlite-shm").exists()
    store.close()  # 幂等
    store.close()


def test_reopening_an_existing_workspace_is_idempotent(tmp_path: Path) -> None:
    """已有的库再开一次：不重跑迁移、journal 不增行。"""
    first = _open(tmp_path)
    first.close()
    second = _open(tmp_path)
    try:
        assert second._connection.execute("SELECT count(*) FROM schema_version").fetchone()[0] == 1
    finally:
        second.close()


def test_schema_ahead_refuses_to_open(tmp_path: Path) -> None:
    """库被更新版本迁过 ⇒ **拒开**。

    改坏了怎么红：`assert_applied_journal_matches_runtime` 不进开库路径 → 新版库被
    旧代码静默改写，本用例红（`SchemaAheadError` 没抛出）。
    """
    store = _open(tmp_path)
    with store.write_transaction():
        store._connection.execute(
            "INSERT INTO schema_version (version, name, applied_at) VALUES (99, 'future', 1)"
        )
    store.close()
    with pytest.raises(SchemaAheadError):
        _open(tmp_path)
