"""M6-a · 迁移运行器 + schema 指纹（`migrations.py`）的单元测试。

这里钉的是 **fail-closed 的机器行为**：journal 版本、迁移名与 schema 形状任一处不符，
开库即抛错，不带病启库。每条 docstring 写「改坏了它会怎么红」。

覆盖：正常（建库 4 表 + journal）、边界（幂等重跑 / 空迁移目录 / 陌生文件名）、
异常（库文件损坏 / journal 版本超前 / journal 名字冲突 / 重复版本文件 /
迁移 SQL 失败 / 指纹不符 / 外键违例）。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from canvas.asset_center import migrations
from canvas.asset_center.migrations import (
    INITIAL_MIGRATION_TABLES,
    MigrationConflictError,
    MigrationFailedError,
    SchemaAheadError,
    initial_schema_fingerprint,
    run_migrations,
)


def _fresh_db(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(str(path))
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def test_run_migrations_creates_four_tables_and_journal(tmp_path: Path) -> None:
    """全新库跑一遍：4 表齐 + schema_version 记 (1, initial)。

    改坏了怎么红：表清单里少 `entity_suggestions`（INITIAL_MIGRATION_TABLES 漏一项）
    → 本用例红；schema_version 没写行 → 第二次开库会重跑迁移且指纹门失守。
    """
    connection = _fresh_db(tmp_path / "db.sqlite")
    run_migrations(connection)
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    table_names = {row[0] for row in rows}
    assert table_names == set(INITIAL_MIGRATION_TABLES) | {"schema_version"}
    journal = connection.execute("SELECT version, name FROM schema_version").fetchall()
    assert journal == [(1, "stardust_library")]
    connection.close()


def test_run_migrations_is_idempotent(tmp_path: Path) -> None:
    """重跑一遍：不炸、不重复记（已应用版本集合跳过、不再执行）。

    改坏了怎么红：跳过逻辑删掉 → 第二次 INSERT 主键冲突抛错。
    """
    connection = _fresh_db(tmp_path / "db.sqlite")
    run_migrations(connection)
    run_migrations(connection)
    journal = connection.execute("SELECT version, name FROM schema_version").fetchall()
    assert journal == [(1, "stardust_library")]
    connection.close()


def test_run_migrations_ignores_non_sql_files(tmp_path: Path) -> None:
    """目录里放陌生文件（README.md、0001.txt）→ 按 `/^\\d{4}_(.+)\\.sql$/` 过滤，
    只认「4 位数字前缀 + 下划线 + 名 + .sql」的文件名。

    改坏了怎么红：模式写宽（`\\.sql` 漏 `\\d{4}_` 前缀）→ README 被当迁移读进
    SQL 执行，炸掉。
    """
    directory = tmp_path / "migrations"
    directory.mkdir()
    (directory / "README.md").write_text("x", encoding="utf-8")
    (directory / "0001.txt").write_text("x", encoding="utf-8")
    (directory / "0001_stardust_library.sql").write_text(
        (migrations.MIGRATIONS_DIR / "0001_stardust_library.sql").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (directory / "0002_extra.sql").write_text(
        "CREATE TABLE extra (id INTEGER PRIMARY KEY);", encoding="utf-8"
    )
    connection = _fresh_db(tmp_path / "db.sqlite")
    run_migrations(connection, directory)
    journal = connection.execute("SELECT version, name FROM schema_version").fetchall()
    assert journal == [(1, "stardust_library"), (2, "extra")]
    assert connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='extra'"
    ).fetchone() is not None
    connection.close()


def test_run_migrations_duplicate_version_files_conflict(tmp_path: Path) -> None:
    """同一版本两个文件 → conflict（版本号重复即拒绝打开）。"""
    directory = tmp_path / "migrations"
    directory.mkdir()
    (directory / "0001_a.sql").write_text("CREATE TABLE a (id INTEGER);", encoding="utf-8")
    (directory / "0001_b.sql").write_text("CREATE TABLE b (id INTEGER);", encoding="utf-8")
    connection = _fresh_db(tmp_path / "db.sqlite")
    with pytest.raises(MigrationConflictError) as exc_info:
        run_migrations(connection, directory)
    assert migrations.MIGRATION_CONFLICT_MARKER in str(exc_info.value)
    assert "Duplicate migration version 1" in str(exc_info.value)


def test_schema_ahead_when_journal_newer_than_runtime(tmp_path: Path) -> None:
    """journal 里有运行时不认识的**更高**版本 → schema_ahead，拒开
    （版本号超出运行时最大值即拒绝）。

    改坏了怎么红：把「更高版本」判据删掉（一律 conflict）→ 异常类型变，
    本用例红；更糟的是若直接跳过不抛 → 新版库被旧代码**静默改写**。
    """
    connection = _fresh_db(tmp_path / "db.sqlite")
    run_migrations(connection)
    connection.execute("INSERT INTO schema_version (version, name, applied_at) VALUES (9, 'future', 1)")
    connection.commit()
    with pytest.raises(SchemaAheadError) as exc_info:
        run_migrations(connection)
    assert migrations.SCHEMA_AHEAD_MARKER in str(exc_info.value)
    assert "newer than runtime maximum" in str(exc_info.value)


def test_conflict_when_journal_has_unknown_version_within_range(tmp_path: Path) -> None:
    """journal 版本 ≤ 运行时最大但运行时没有该版本（运行时版本有缺口）→
    conflict（版本号在运行期区间内却找不到对应迁移文件即拒绝）。

    改坏了怎么红：这个分支与「版本超前」的判据写反 → 异常类型变（本用例红）。
    """
    directory = tmp_path / "migrations"
    directory.mkdir()
    (directory / "0001_stardust_library.sql").write_text(
        (migrations.MIGRATIONS_DIR / "0001_stardust_library.sql").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (directory / "0003_third.sql").write_text(
        "CREATE TABLE third (id INTEGER PRIMARY KEY);", encoding="utf-8"
    )
    connection = _fresh_db(tmp_path / "db.sqlite")
    run_migrations(connection, directory)
    # journal 里手工记一个 0002/ghost——运行时只有 0001 与 0003，2 有缺口
    connection.execute(
        "INSERT INTO schema_version (version, name, applied_at) VALUES (2, 'ghost', 1)"
    )
    connection.commit()
    with pytest.raises(MigrationConflictError) as exc_info:
        run_migrations(connection, directory)
    assert "no matching runtime migration" in str(exc_info.value)


def test_journal_row_below_runtime_min_is_ignored(tmp_path: Path) -> None:
    """journal 版本**低于**运行时最小版本 → 跳过不报。

    改坏了怎么红：把这个 continue 删掉 → 0 版本行落入「无对应迁移」分支抛
    conflict——而更早版本的行是历史残留，不拦路。
    """
    connection = _fresh_db(tmp_path / "db.sqlite")
    run_migrations(connection)
    connection.execute(
        "INSERT INTO schema_version (version, name, applied_at) VALUES (0, 'ghost', 1)"
    )
    connection.commit()
    run_migrations(connection)  # 不抛 = 通过
    journal = connection.execute("SELECT version, name FROM schema_version").fetchall()
    assert journal == [(0, "ghost"), (1, "stardust_library")]


def test_conflict_when_journal_name_mismatches_runtime(tmp_path: Path) -> None:
    """同版本但名字不同 → conflict（名字必须与运行期一致）。

    改坏了怎么红：名字比对删掉 → 被改名过的 0001 被当「已应用」跳过，
    库形状没人再验。
    """
    connection = _fresh_db(tmp_path / "db.sqlite")
    run_migrations(connection)
    connection.execute("DELETE FROM schema_version")
    connection.execute("INSERT INTO schema_version (version, name, applied_at) VALUES (1, 'rewritten', 1)")
    connection.commit()
    with pytest.raises(MigrationConflictError) as exc_info:
        run_migrations(connection)
    assert "runtime expects" in str(exc_info.value)


def test_conflict_when_table_shape_was_tampered(tmp_path: Path) -> None:
    """journal 正常但实体表被改过（丢一列）→ 指纹比对不符，
    拒绝打开。

    改坏了怎么红：指纹比对删掉/比对写松 → 缺列的库被当好的用，服务层
    一查 `description` 就崩。
    """
    connection = _fresh_db(tmp_path / "db.sqlite")
    run_migrations(connection)
    connection.execute("ALTER TABLE entities DROP COLUMN description")
    connection.commit()
    with pytest.raises(MigrationConflictError) as exc_info:
        run_migrations(connection)
    assert "schema validation mismatch" in str(exc_info.value)


def test_conflict_when_foreign_key_violations_exist(tmp_path: Path) -> None:
    """库里已有外键违例 → `PRAGMA foreign_key_check` 非空，
    拒绝打开。

    改坏了怎么红：把 `foreign_key_check` 那半删掉 → 违例库被当好的打开。

    Why 造违例要先关 FK：开着的连接上这条 INSERT 当场就 IntegrityError——
    违例行只能来自「FK 关闭时的写入」或旧数据，这正是开库时
    兜底要拦的情况。
    """
    connection = _fresh_db(tmp_path / "db.sqlite")
    run_migrations(connection)
    connection.execute("PRAGMA foreign_keys = OFF")
    connection.execute(
        "INSERT INTO entity_attachments (id, entity_id, kind, blob_path, "
        "original_filename, byte_size) VALUES ('a', 'ghost-entity', 'image', 'p', 'f', 1)"
    )
    connection.commit()
    connection.execute("PRAGMA foreign_keys = ON")
    with pytest.raises(MigrationConflictError) as exc_info:
        run_migrations(connection)
    assert "foreign key violations exist" in str(exc_info.value)


def test_failed_when_migration_sql_throws(tmp_path: Path) -> None:
    """迁移 SQL 执行失败 → FAILED marker 包裹原始错误。

    改坏了怎么红：事务包装删掉 → 失败留半截 schema（建了表没记版本），
    下次开库直接 conflict——本用例先红（异常类型）。
    """
    directory = tmp_path / "migrations"
    directory.mkdir()
    (directory / "0001_stardust_library.sql").write_text(
        (migrations.MIGRATIONS_DIR / "0001_stardust_library.sql").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (directory / "0002_broken.sql").write_text("THIS IS NOT SQL;", encoding="utf-8")
    connection = _fresh_db(tmp_path / "db.sqlite")
    with pytest.raises(MigrationFailedError) as exc_info:
        run_migrations(connection, directory)
    assert migrations.MIGRATION_FAILED_MARKER in str(exc_info.value)
    assert "migration 2/broken failed" in str(exc_info.value)
    # 事务性：0001 已应用的行还在，0002 没记上（半截状态不存在）
    journal = connection.execute("SELECT version, name FROM schema_version").fetchall()
    assert journal == [(1, "stardust_library")]


def test_fingerprint_stable_across_reopens(tmp_path: Path) -> None:
    """同一库两次打开的指纹一致；不同内容（建了空目录不影响）时也一致——
    指纹只看 schema 不看数据。"""
    path = tmp_path / "db.sqlite"
    connection = _fresh_db(path)
    run_migrations(connection)
    first = initial_schema_fingerprint(connection)
    connection.execute(
        "INSERT INTO entities (id, type, name, created_at, updated_at) "
        "VALUES ('x', 'custom', 'n', 1, 1)"
    )
    connection.commit()
    second = initial_schema_fingerprint(connection)
    connection.close()
    assert first == second
    reopened = _fresh_db(path)
    assert initial_schema_fingerprint(reopened) == first
    reopened.close()


def test_fingerprint_includes_the_four_tables_only(tmp_path: Path) -> None:
    """指纹 JSON 顶层恰好 4 表、顺序 = INITIAL_MIGRATION_TABLES。

    改坏了怎么红：INITIAL_MIGRATION_TABLES 缺一项 → 指纹顶层少一个对象，
    且 tampered 用例的防护面漏一张表。
    """
    import json

    connection = _fresh_db(tmp_path / "db.sqlite")
    run_migrations(connection)
    fingerprint = json.loads(initial_schema_fingerprint(connection))
    assert [entry["table"] for entry in fingerprint] == list(INITIAL_MIGRATION_TABLES)
    connection.close()


def test_normalize_schema_sql_null_and_empty() -> None:
    """`normalizeSchemaSql` 两端：None → None；空串 → 空串。

    中间形态（空白/引号/方括号折叠）的精确期望不在此断言——手算 JS 正则的
    折叠结果只是"手算的期望值"，不做。
    """
    assert migrations.normalize_schema_sql(None) is None
    assert migrations.normalize_schema_sql("") == ""


def test_assert_shape_skips_without_initial_row(tmp_path: Path) -> None:
    """journal 里没有 (1, initial) 时指纹校验整体跳过。

    改坏了怎么红：把这个早退删掉 → 空库（还没跑过 0001）开库就炸。
    """
    connection = _fresh_db(tmp_path / "db.sqlite")
    connection.execute(
        "CREATE TABLE schema_version (version INTEGER PRIMARY KEY, name TEXT NOT NULL, "
        "applied_at INTEGER NOT NULL)"
    )
    connection.commit()
    migrations.assert_applied_core_schema_shape(connection, [], [])  # 不抛 = 通过
    connection.close()


# ── 语句切分器：把多语句 SQL 脚本切分成可单条执行的语句 ──


def test_split_sql_statements_on_shipped_0001() -> None:
    """切 shipped `0001_stardust_library.sql`：恰好 10 条（4 表 + 6 索引）、拼接无损。

    改坏了怎么红：切分器把行注释里的 `;` 当边界 → 条数爆炸且每条不可执行，
    本用例在「条数/无损」两处都红；漏掉行注释规则（shipped 文件 23 行带 `;`
    的注释）会直接撕碎文件。
    """
    import re

    shipped_sql = (migrations.MIGRATIONS_DIR / "0001_stardust_library.sql").read_text(encoding="utf-8")
    statements = migrations._split_sql_statements(shipped_sql)
    assert len(statements) == 10
    # 无损判据：去掉全部空白后内容完全相等（语句顺序与内容一个 token 都不能少）
    squeeze = lambda text: re.sub(r"\s+", "", text)
    reconstructed = "".join(f"{statement};" for statement in statements)
    assert squeeze(reconstructed) == squeeze(shipped_sql)


def test_split_sql_statements_respects_strings_and_comments() -> None:
    """字符串内的 `;`、行注释内的 `;` 都不是边界；`--` 注释到行尾结束。

    注释行**附在它后面的语句上**（SQLite 眼里的注释就是被忽略的 token，
    留在流里不丢）——与 sqlite3_exec 的解析口径一致。
    """
    script = (
        "-- 注释里的;分号\n"
        "CREATE TABLE t (a TEXT);\n"
        "INSERT INTO t VALUES ('a;b''c');\n"
        "CREATE INDEX i ON t(a); -- 行尾注释;还有分号\n"
        "CREATE TABLE u (x INTEGER);"
    )
    statements = migrations._split_sql_statements(script)
    assert statements == [
        "-- 注释里的;分号\nCREATE TABLE t (a TEXT)",
        "INSERT INTO t VALUES ('a;b''c')",
        "CREATE INDEX i ON t(a)",
        "-- 行尾注释;还有分号\nCREATE TABLE u (x INTEGER)",
    ]


def test_split_sql_statements_double_dash_inside_string() -> None:
    """字符串里的 `--` 不是注释（`'a--b'` 保持整条）。"""
    script = "INSERT INTO t VALUES ('x--y;z');"
    statements = migrations._split_sql_statements(script)
    assert statements == ["INSERT INTO t VALUES ('x--y;z')"]
