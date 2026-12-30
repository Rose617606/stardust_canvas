"""Stardust 工作区索引库 v1 初始 Schema 的迁移判据。

本文件钉四件事：

| 判据 | 内容 |
|---|---|
| ① | 随包目录只发现显式清单里的迁移文件（残留旧文件不参与） |
| ② | 应用后 11 张业务表 / 19 条具名索引 / `foreign_key_check` 空 / `quick_check` ok |
| ③ | 外键与唯一约束真的落在引擎里（部分索引、级联、自引用） |
| ④ | 幂等重跑与失败回滚（半截状态不存在） |

表口径：11 张业务表 + runner 自建的 `schema_version` ⇒ `sqlite_master` 里
`type='table'` 且非 `sqlite_%` 共 **12** 行；另加引擎自建的 `sqlite_sequence`
（`asset_dependencies` 用了 `AUTOINCREMENT`）。
索引口径：**19 条具名索引**（`CREATE INDEX ...`，`origin='c'`）＋ 约束产生的
`sqlite_autoindex_*`（不计入具名清单）。
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import pytest

from canvas.asset_center.migrations import (
    MigrationConflictError,
    MigrationFailedError,
    _split_sql_statements,
    discover_migrations,
)
from canvas.vault_store import VaultStore

# 按模块路径取：包顶层只导出 `VaultStore` 与错误类型，迁移件从子模块取
from canvas.vault_store.store import MIGRATION_FILES, MIGRATIONS_DIR, run_migrations

# 11 张业务表（`schema_version` 由 runner 自建，另计）
_EXPECTED_BUSINESS_TABLES = frozenset(
    {
        "assets",
        "workspace_meta",
        "reconcile_lock",
        "asset_role_defs",
        "asset_dependencies",
        "plugin_node_storage_scopes",
        "plugin_node_storage_entries",
        "text_document_versions",
        "project_asset_anchors",
        "project_asset_reference_snapshots",
        "chat_model_traces",
    }
)

# 19 条具名索引（`origin='c'`）
_EXPECTED_NAMED_INDEXES = frozenset(
    {
        "idx_assets_created_at",
        "idx_assets_dev_inode",
        "idx_assets_mime_type",
        "idx_assets_quick_hash",
        "idx_assets_size_quick",
        "idx_assets_soft_deleted_at",
        "idx_assets_status",
        "idx_assets_status_updated",
        "idx_chat_model_traces_turn",
        "idx_deps_parent",
        "idx_deps_parent_attachment",
        "idx_deps_role",
        "idx_plugin_node_storage_scopes_plugin_id",
        "idx_plugin_node_storage_scopes_updated_at",
        "idx_project_asset_anchors_identity",
        "idx_project_asset_reference_snapshots_anchor_updated",
        "idx_tdv_asset_created",
        "idx_tdv_hash",
        "idx_tdv_one_initial",
    }
)

# 初始迁移的语句数：11 张表 + 19 条索引
_EXPECTED_STATEMENT_COUNT = 30


def _in_memory_applied() -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    connection.execute("PRAGMA foreign_keys = ON")
    run_migrations(connection)
    return connection


def _table_names(connection: sqlite3.Connection) -> set[str]:
    return {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    }


def _named_index_names(connection: sqlite3.Connection) -> set[str]:
    return {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type='index' AND name NOT LIKE 'sqlite_autoindex_%'"
        )
    }


def _foreign_keys(connection: sqlite3.Connection, table: str) -> set[tuple[str, str, str, str]]:
    """`(from, to_table, to_column, on_delete)` 集合。"""
    return {
        (row[3], row[2], row[4], row[6])
        for row in connection.execute(f'PRAGMA foreign_key_list("{table}")')
    }


# ---------------------------------------------------------------------------
# ① 显式迁移清单
# ---------------------------------------------------------------------------


def test_discover_migrations_loads_only_the_declared_file() -> None:
    """随包目录只发现 `MIGRATION_FILES` 里的文件，残留旧文件不参与。

    改坏了怎么红：把清单退回目录通配 → 随包目录里尚未清理的旧迁移会被一起发现，
    版本号重复或旧表名混入，本用例红。
    """
    assert MIGRATION_FILES == ("0001_stardust_vault.sql",)
    migrations = discover_migrations(MIGRATIONS_DIR, filenames=MIGRATION_FILES)
    assert [migration.filename for migration in migrations] == list(MIGRATION_FILES)
    assert (migrations[0].version, migrations[0].name) == (1, "stardust_vault")
    assert (MIGRATIONS_DIR / MIGRATION_FILES[0]).is_file()


def test_migration_files_are_sorted_and_well_formed() -> None:
    """清单按版本升序、无重复、文件名符合 `<4 位版本>_<名称>.sql`。"""
    versions = [int(name[:4]) for name in MIGRATION_FILES]
    assert versions == sorted(versions)
    assert len(set(versions)) == len(versions)
    assert all(re.fullmatch(r"\d{4}_.+\.sql", name) for name in MIGRATION_FILES)


def test_missing_declared_migration_fails_closed(tmp_path: Path) -> None:
    """清单里的文件不在盘上 ⇒ conflict，而不是静默跳过。"""
    empty = tmp_path / "migrations"
    empty.mkdir()
    with pytest.raises(MigrationConflictError) as exc_info:
        discover_migrations(empty, filenames=MIGRATION_FILES)
    assert "Declared migration file is missing" in str(exc_info.value)


# ---------------------------------------------------------------------------
# ② 应用后的结构
# ---------------------------------------------------------------------------


def test_in_memory_apply_yields_designed_schema() -> None:
    """内存库应用后：11 张业务表、19 条具名索引、外键干净、`quick_check` ok。"""
    connection = _in_memory_applied()
    try:
        assert _table_names(connection) == _EXPECTED_BUSINESS_TABLES | {"schema_version"}
        assert _named_index_names(connection) == _EXPECTED_NAMED_INDEXES
        journal = connection.execute(
            "SELECT version, name FROM schema_version ORDER BY version"
        ).fetchall()
        assert journal == [(1, "stardust_vault")]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("PRAGMA quick_check").fetchall() == [("ok",)]
    finally:
        connection.close()


def test_vault_store_open_yields_the_same_readings(tmp_path: Path) -> None:
    """走真实开库路径（`VaultStore.open`）也是同样结果（真文件 + WAL + pragma）。"""
    store = VaultStore.open(tmp_path / "ws")
    try:
        table_count = store._connection.execute(
            "SELECT count(*) FROM sqlite_master "
            "WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchone()[0]
        index_count = store._connection.execute(
            "SELECT count(*) FROM sqlite_master "
            "WHERE type='index' AND name NOT LIKE 'sqlite_autoindex_%'"
        ).fetchone()[0]
        journal_count = store._connection.execute(
            "SELECT count(*) FROM schema_version"
        ).fetchone()[0]
        assert (table_count, index_count, journal_count) == (12, 19, 1)
        assert store._connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert store._connection.execute("PRAGMA quick_check").fetchall() == [("ok",)]
    finally:
        store.close()


# ---------------------------------------------------------------------------
# ③ 外键与唯一约束
# ---------------------------------------------------------------------------


def test_foreign_keys_are_wired() -> None:
    """关键外键的指向与删除动作逐条断言。"""
    connection = _in_memory_applied()
    try:
        assert ("candidate_asset_id", "assets", "id", "SET NULL") in _foreign_keys(
            connection, "assets"
        )
        dependency_fks = _foreign_keys(connection, "asset_dependencies")
        assert ("child_id", "assets", "id", "CASCADE") in dependency_fks
        assert ("parent_id", "assets", "id", "SET NULL") in dependency_fks
        assert ("role", "asset_role_defs", "role", "NO ACTION") in dependency_fks
        assert ("asset_id", "assets", "id", "CASCADE") in _foreign_keys(
            connection, "text_document_versions"
        )
        assert ("node_id", "plugin_node_storage_scopes", "node_id", "CASCADE") in _foreign_keys(
            connection, "plugin_node_storage_entries"
        )
        assert ("asset_id", "assets", "id", "CASCADE") in _foreign_keys(
            connection, "project_asset_reference_snapshots"
        )
    finally:
        connection.close()


def _index_info(connection: sqlite3.Connection, table: str, name: str) -> tuple | None:
    """`PRAGMA index_list` 里那条索引：`(seq, name, unique, origin, partial)`。"""
    for row in connection.execute(f'PRAGMA index_list("{table}")'):
        if row[1] == name:
            return row
    return None


def test_partial_unique_indexes_are_declared() -> None:
    """三条部分索引（软删 GC、附件父边、单自动基线）在引擎里且带 WHERE 条件。"""
    connection = _in_memory_applied()
    try:
        partial_indexes = {
            ("assets", "idx_assets_soft_deleted_at"): False,
            ("asset_dependencies", "idx_deps_parent_attachment"): False,
            ("text_document_versions", "idx_tdv_one_initial"): True,
        }
        for (table, name), expected_unique in partial_indexes.items():
            info = _index_info(connection, table, name)
            assert info is not None, f"{name} 不在 {table} 的索引清单里"
            _seq, _name, is_unique, _origin, is_partial = info
            assert is_partial == 1, f"{name} 不是部分索引"
            if expected_unique:
                assert is_unique == 1, f"{name} 不是唯一索引"
            sql_row = connection.execute(
                "SELECT sql FROM sqlite_master WHERE type='index' AND name=?", (name,)
            ).fetchone()
            assert sql_row is not None and "WHERE" in sql_row[0].upper()
    finally:
        connection.close()


def test_one_initial_text_version_per_document() -> None:
    """每份文档至多一个 `origin='initial'` 的基线；第二个撞唯一部分索引。"""
    connection = _in_memory_applied()
    try:
        connection.execute(
            "INSERT INTO assets (id, path, size, mtime_ms, name, created_at, updated_at) "
            "VALUES ('asset-1', 'notes/a.md', 0, 0, 'a.md', 1, 1)"
        )
        insert_version = (
            "INSERT INTO text_document_versions "
            "(id, asset_id, seq, content_hash, content_bytes, stored_bytes, codec, "
            "origin, created_at) VALUES (?, 'asset-1', ?, ?, 0, 0, 'zstd', 'initial', 1)"
        )
        connection.execute(insert_version, ("v1", 1, "0" * 64))
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(insert_version, ("v2", 2, "1" * 64))
    finally:
        connection.close()


# ---------------------------------------------------------------------------
# ④ 幂等与失败回滚
# ---------------------------------------------------------------------------


def test_run_migrations_is_idempotent(tmp_path: Path) -> None:
    """重跑不炸、不重复记（已应用版本跳过）。"""
    store = VaultStore.open(tmp_path / "ws")
    try:
        run_migrations(store._connection)
        run_migrations(store._connection)
        assert store._connection.execute(
            "SELECT count(*) FROM schema_version"
        ).fetchone()[0] == 1
    finally:
        store.close()


def test_migration_failure_leaves_no_partial_state(tmp_path: Path) -> None:
    """显式事务包住"建表 + 记 journal"：失败后只剩空 journal，不留半张表。"""
    directory = tmp_path / "migrations"
    directory.mkdir()
    (directory / "0001_broken.sql").write_bytes(
        b"CREATE TABLE first_half (id INTEGER);\nCREATE TABLE (broken;\n"
    )
    connection = sqlite3.connect(":memory:")
    with pytest.raises(MigrationFailedError) as exc_info:
        run_migrations(connection, directory)
    assert "[workspace_database_migration_failed]" in str(exc_info.value)
    survivors = [
        row[0]
        for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
    ]
    assert survivors == ["schema_version"]
    assert connection.execute("SELECT count(*) FROM schema_version").fetchone()[0] == 0
    connection.close()


# ---------------------------------------------------------------------------
# 语句切分器与随包脚本的形状
# ---------------------------------------------------------------------------


def test_statement_split_counts_match_expected_shape() -> None:
    """ shipped 迁移切出 30 条（11 表 + 19 索引），拼接无损。"""
    migrations = discover_migrations(MIGRATIONS_DIR, filenames=MIGRATION_FILES)
    assert len(migrations) == 1
    shipped_sql = migrations[0].sql
    statements = _split_sql_statements(shipped_sql)
    assert len(statements) == _EXPECTED_STATEMENT_COUNT
    squeeze = lambda text: re.sub(r"\s+", "", text)
    reconstructed = "".join(f"{statement};" for statement in statements)
    assert squeeze(reconstructed) == squeeze(shipped_sql)
