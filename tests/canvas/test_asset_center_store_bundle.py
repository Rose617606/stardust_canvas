"""M6-a · SqliteStore（`store.py`）与 AssetCenterBundleOps（`bundle.py`）的单元测试。

本文件固定机器层行为：库文件创建、pragma 设置、根解析与缓存语义。
每条 docstring 写「改坏了它会怎么红」。
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest

from canvas.asset_center import paths
from canvas.asset_center.bundle import AssetCenterBundleOps
from canvas.asset_center.store import SqliteStore
from canvas.group_execution import ServiceUnavailableError


def _clean_env() -> None:
    for name in (paths.STARDUST_ASSET_CENTER_DIR_ENV, paths.STARDUST_DATA_DIR_ENV):
        os.environ.pop(name, None)


# ── SqliteStore ──────────────────────────────────────────────


def test_store_creates_meta_dir_and_db(tmp_path: Path) -> None:
    """打开不存在的 `<root>/meta/asset-center.sqlite` → 父目录被递归建好、
    库文件落地。

    改坏了怎么红：mkdir 递归去掉 → 目录不存在时 open 抛错（本用例红）。
    """
    root = tmp_path / "root"
    store = SqliteStore(str(root / "meta" / "asset-center.sqlite"))
    try:
        assert (root / "meta" / "asset-center.sqlite").is_file()
        assert store.db.execute("SELECT 1").fetchone() == (1,)
    finally:
        store.close()


def test_store_sets_wal_and_foreign_keys(tmp_path: Path) -> None:
    """文件库：`journal_mode = WAL`、`foreign_keys = ON`。

    改坏了怎么红：两条 pragma 删任一条 → 断言红；且 CASCADE 语义（删实体清
    附件）在 Repo 层会静默失效——外键约束是它生效的前提。
    """
    store = SqliteStore(str(tmp_path / "meta" / "asset-center.sqlite"))
    try:
        assert store.db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert store.db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    finally:
        store.close()


def test_store_skips_wal_for_memory(tmp_path: Path) -> None:
    """`:memory:` 不设 WAL（内存库分支跳过 WAL 设置）。"""
    store = SqliteStore(":memory:")
    try:
        # 内存库设不设 WAL 都会回 "memory"——这里断言**不炸**且迁移仍然执行
        assert store.db.execute("PRAGMA journal_mode").fetchone()[0] == "memory"
        tables = store.db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='entities'"
        ).fetchone()
        assert tables is not None
    finally:
        store.close()


def test_store_skip_wal_option(tmp_path: Path) -> None:
    """`skip_wal=True` 时文件库也不设 WAL（构造选项优先）。"""
    store = SqliteStore(
        str(tmp_path / "meta" / "asset-center.sqlite"), skip_wal=True
    )
    try:
        assert store.db.execute("PRAGMA journal_mode").fetchone()[0] != "wal"
    finally:
        store.close()


def test_store_close_then_reopen(tmp_path: Path) -> None:
    """关掉再开：迁移幂等、数据还在。"""
    db_path = str(tmp_path / "meta" / "asset-center.sqlite")
    first = SqliteStore(db_path)
    first.close()
    second = SqliteStore(db_path)
    try:
        journal = second.db.execute("SELECT version, name FROM schema_version").fetchall()
        assert journal == [(1, "stardust_library")]
    finally:
        second.close()


def test_store_corrupt_file_raises(tmp_path: Path) -> None:
    """库文件是垃圾字节 → 打开抛错（bundle 层把它翻成 503）。

    改坏了怎么红：把异常吞掉 → 本用例红，且上层拿到一个"看着能用"的空连接。
    """
    db_path = tmp_path / "meta" / "asset-center.sqlite"
    db_path.parent.mkdir(parents=True)
    db_path.write_bytes(b"this is not a sqlite database at all")
    with pytest.raises(sqlite3.DatabaseError):
        SqliteStore(str(db_path))


# ── AssetCenterBundleOps ────────────────────────────────


def test_resolve_root_and_has_database(tmp_path: Path, monkeypatch: object) -> None:
    """`resolve_root` = env 优先的根解析；`has_database` 看
    `<root>/meta/asset-center.sqlite` 是否存在。

    改坏了怎么红：has_database 拼错文件名 → 库明明在却报 False，路由层把
    「空库」错判成「库不存在」——`library-status` 就靠这个区分。
    """
    _clean_env()
    root = tmp_path / "ac"
    monkeypatch.setenv(paths.STARDUST_ASSET_CENTER_DIR_ENV, str(root))
    service = AssetCenterBundleOps()
    assert service.resolve_root() == str(root)
    assert service.get_active_root() == str(root)
    assert service.has_database() is False
    (root / "meta").mkdir(parents=True)
    (root / "meta" / "asset-center.sqlite").write_bytes(b"")
    assert service.has_database() is True
    _clean_env()


def test_get_bundle_read_without_db_returns_none(tmp_path: Path, monkeypatch: object) -> None:
    """`require_write=False` 且库不存在 → None，**不在盘上建库**
    （读路径不触发懒建库）。

    改坏了怎么红：这个早退删掉 → 读路由也会凭空长出 `.sqlite` 文件，
    违背「读端点对不存在的库回空集合」的约定。
    """
    root = tmp_path / "ac"
    monkeypatch.setenv(paths.STARDUST_ASSET_CENTER_DIR_ENV, str(root))
    service = AssetCenterBundleOps()
    assert service.get_bundle(require_write=False) is None
    assert not (root / "meta" / "asset-center.sqlite").exists()
    assert service._bundle is None
    _clean_env()


def test_get_bundle_write_creates_db_and_caches(tmp_path: Path, monkeypatch: object) -> None:
    """`require_write=True` 建库；同根再次取 → **同一个 store 对象**（同根复用，
    换根才重开）。

    改坏了怎么红：缓存判据漏掉「根相同」那半 → 每次取都重开
    新连接（旧连接被 close 前会有句柄泄漏；单例语义也没了）。
    """
    root = tmp_path / "ac"
    monkeypatch.setenv(paths.STARDUST_ASSET_CENTER_DIR_ENV, str(root))
    service = AssetCenterBundleOps()
    bundle = service.get_bundle(require_write=True)
    assert bundle is not None
    assert bundle.root_path == str(root)
    assert (root / "meta" / "asset-center.sqlite").is_file()
    again = service.get_bundle(require_write=True)
    assert again is bundle
    assert again.store is bundle.store
    service.reset()
    _clean_env()


def test_get_bundle_root_change_reopens(tmp_path: Path, monkeypatch: object) -> None:
    """换根（env 变了）→ 旧 store 关掉、新根重开（缓存随根失效）。

    改坏了怎么红：换根时没关旧 store → 旧连接泄漏；更糟的是直接复用旧
    bundle → 新根的路由全部读写旧库（错得无声）。
    """
    root_a = tmp_path / "ac-a"
    root_b = tmp_path / "ac-b"
    monkeypatch.setenv(paths.STARDUST_ASSET_CENTER_DIR_ENV, str(root_a))
    service = AssetCenterBundleOps()
    bundle_a = service.get_bundle(require_write=True)
    assert bundle_a is not None
    monkeypatch.setenv(paths.STARDUST_ASSET_CENTER_DIR_ENV, str(root_b))
    bundle_b = service.get_bundle(require_write=True)
    assert bundle_b is not None
    assert bundle_b.root_path == str(root_b)
    assert bundle_b.store is not bundle_a.store
    assert (root_b / "meta" / "asset-center.sqlite").is_file()
    # 旧 store 已被关：再对它发查询应抛「连接已关闭」类的错
    with pytest.raises(sqlite3.ProgrammingError):
        bundle_a.store.db.execute("SELECT 1")
    service.reset()
    _clean_env()


def test_get_bundle_unavailable_on_corrupt_db(tmp_path: Path, monkeypatch: object) -> None:
    """库文件损坏 → 503 `asset_center_unavailable`（服务不可用信封）。

    改坏了怎么红：try/except 范围缩水（只包迁移不包打开）→ 损坏库抛裸
    sqlite 异常而不是 503 信封，路由层错误契约破。
    """
    root = tmp_path / "ac"
    monkeypatch.setenv(paths.STARDUST_ASSET_CENTER_DIR_ENV, str(root))
    (root / "meta").mkdir(parents=True)
    (root / "meta" / "asset-center.sqlite").write_bytes(b"garbage bytes here")
    service = AssetCenterBundleOps()
    with pytest.raises(ServiceUnavailableError) as exc_info:
        service.get_bundle(require_write=True)
    response = exc_info.value.response
    assert response["code"] == "asset_center_unavailable"
    assert response["message"] == "ASSET_CENTER_UNAVAILABLE"
    assert service._bundle is None
    _clean_env()


def test_reset_closes_store(tmp_path: Path, monkeypatch: object) -> None:
    """`reset` 关库并清缓存；reset 后再次取是新连接。"""
    root = tmp_path / "ac"
    monkeypatch.setenv(paths.STARDUST_ASSET_CENTER_DIR_ENV, str(root))
    service = AssetCenterBundleOps()
    bundle = service.get_bundle(require_write=True)
    assert bundle is not None
    store = bundle.store
    service.reset()
    assert service._bundle is None
    with pytest.raises(sqlite3.ProgrammingError):
        store.db.execute("SELECT 1")
    reopened = service.get_bundle(require_write=True)
    assert reopened is not None
    assert reopened.store is not store
    service.reset()
    _clean_env()


def test_set_active_root_switches_env_and_resets(tmp_path: Path, monkeypatch: object) -> None:
    """`set_active_root(dir)`：非空 → 写 env + reset；空/None → 删 env + reset
    （reset 关闭旧 store 并清空缓存）。

    改坏了怎么红：只 reset 不改 env → 「同会话换目录」无效（网关子进程的
    env 在启动时冻结，必须改 env 才能换目录）。
    """
    _clean_env()
    service = AssetCenterBundleOps()
    target = str(tmp_path / "new-ac")
    service.set_active_root(target)
    assert os.environ.get(paths.STARDUST_ASSET_CENTER_DIR_ENV) == target
    assert service.resolve_root() == target
    service.set_active_root(None)
    assert paths.STARDUST_ASSET_CENTER_DIR_ENV not in os.environ
    service.set_active_root("   ")
    assert paths.STARDUST_ASSET_CENTER_DIR_ENV not in os.environ
    _clean_env()
