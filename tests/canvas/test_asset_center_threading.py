"""★ 资产中心连接的线程安全与冷开库原子性（A-2）。

## 这个文件守护什么

资产中心 sqlite 连接本身不带锁（与 vault_store 的实例锁不同）：

1. `src/canvas/asset_center/store.py` 的 `SqliteStore.__init__` 注释声称「连接的使用是严格串行的（sync 服务方法在
   单事件循环上整段跑完，中间无 await 让出）」——引擎边界的
   `canvas_reference_paths.prepare` 走 `asyncio.to_thread`，worker 线程与
   循环线程共用这条无锁连接，该前提不成立；
2. 冷开库是 check-then-act（`get_bundle` 查缓存→开库→赋值之间无互斥）——
   两线程同时首次取，两条连接并发跑迁移，输家 `SQLITE_BUSY` → 503 且
   连接无人关闭；
3. 无 `busy_timeout`——任何跨连接碰撞立即败退。

串行化落在模块级 RLock（刀口=repo 三助手 +`_transaction`，覆盖全部
连接使用点），并配合 `busy_timeout=5000` 与 `get_bundle` 开库段
原子化。

## 判据

| 用例 | 钉什么 |
|---|---|
| 并发写事务不交错 | 真内存库两线程各写 N 次，计数完整、无异常 |
| 冷开库只开一条 | 两线程同时首次 get_bundle，SqliteStore 构造次数 == 1 |
| busy_timeout 生效 | pragma 查回 5000 |
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from pathlib import Path
from typing import Any

from canvas.asset_center import bundle as bundle_module
from canvas.asset_center.bundle import AssetCenterBundleOps
from canvas.asset_center.repo import _rows, _run
from canvas.asset_center.service import _transaction
from canvas.asset_center.store import SqliteStore


def _scratch_db() -> sqlite3.Connection:
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.execute("CREATE TABLE t (v INTEGER)")
    return db


def test_并发写事务在真内存库上不交错不丢失() -> None:
    """两线程各 50 轮「INSERT + 读回计数」——写互斥 broken 时的典型症状是
    in_transaction 判定被并发写搅乱（SAVEPOINT 误判 / transaction within
    transaction 异常）。用例通过 = 写串行成立。"""
    db = _scratch_db()
    rounds = 50
    errors: list[Exception] = []

    def worker() -> None:
        for i in range(rounds):
            try:
                def unit(db: Any = db, i: int = i) -> None:
                    _run(db, "INSERT INTO t (v) VALUES (?)", (i,))
                    got = _rows(db, "SELECT COUNT(*) AS n FROM t")
                    assert got[0]["n"] >= 1

                _transaction(db, unit)
            except Exception as error:  # noqa: BLE001 — 收集后统一断言
                errors.append(error)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == [], f"并发写事务出现异常（A-2 回归）：{errors[:3]}"
    assert _rows(db, "SELECT COUNT(*) AS n FROM t")[0]["n"] == rounds * 2


def test_冷开库竞态_两线程同时首次取只开一条连接(tmp_path: Path, monkeypatch: Any) -> None:
    """`get_bundle` 首取竞态：两个线程同时冲进开库段，SqliteStore 必须**只构造
    一次**——输家拿赢家那份，不能各开各的（第二条连接的迁移撞第一条 → BUSY →
    503 且连接泄漏）。"""
    service = AssetCenterBundleOps()
    monkeypatch.setattr(service, "resolve_root", lambda: str(tmp_path), raising=True)

    construct_count = {"n": 0}
    real_store = SqliteStore
    # 两线程都冲到「构造点」再互相放行——把 check（缓存 miss）与开库之间的
    # 竞窗真正拉开。锁生效时输家根本到不了构造点（在锁外等赢家），barrier
    # 等不齐就超时跳过。
    barrier: threading.Barrier = threading.Barrier(2)

    class _CountingStore(real_store):  # type: ignore[type-check]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            construct_count["n"] += 1
            try:
                barrier.wait(timeout=0.3)
            except threading.BrokenBarrierError:
                pass
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(bundle_module, "SqliteStore", _CountingStore)

    results: list[Any] = []
    errors: list[Exception] = []

    def worker() -> None:
        try:
            results.append(service.get_bundle(require_write=True))
        except Exception as error:  # noqa: BLE001
            errors.append(error)

    t1 = threading.Thread(target=worker)
    t2 = threading.Thread(target=worker)
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert errors == [], f"冷开库竞态出现异常（A-2 回归）：{errors}"
    assert len(results) == 2 and all(r is not None for r in results)
    assert results[0] is results[1], "两个线程该拿到同一个 bundle"
    assert construct_count["n"] == 1, (
        f"SqliteStore 被构造了 {construct_count['n']} 次（A-2 冷开库竞态回归）"
    )


def test_store_开库即设busy_timeout(tmp_path: Path) -> None:
    """busy_timeout=5000（与 vault_store/store.py 一致）——跨连接碰撞时等待
    而不是立即 SQLITE_BUSY。"""
    store = SqliteStore(str(tmp_path / "index" / "asset-center.sqlite"))
    try:
        mode = store.db.execute("PRAGMA busy_timeout").fetchone()
        assert mode is not None and mode[0] == 5000, (
            f"busy_timeout 应为 5000，实得 {mode and mode[0]!r}（A-2 回归）"
        )
    finally:
        store.close()


def test_store_开库打一行库大小读数(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A6 判据①：asset-center 库开库即把大小写进日志（两库各一行；
    vault 那行在 `tests/server/test_entry_boot.py` 钉 boot 接线）。

    撤法/牙齿：删掉 `store.py` 里那行 `logger.info("[db] asset-center size ...")` → 本用例红。
    """
    with caplog.at_level(logging.INFO, logger="canvas.asset_center.store"):
        store = SqliteStore(str(tmp_path / "index" / "asset-center.sqlite"))
    try:
        lines = [
            record.getMessage()
            for record in caplog.records
            if "[db] asset-center size" in record.getMessage()
        ]
        assert lines, "开库未打库大小读数（A6 判据①）"
        assert "asset-center.sqlite" in lines[0]
    finally:
        store.close()
