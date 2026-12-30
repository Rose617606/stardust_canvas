"""资产中心迁移运行器 + schema 指纹核验。

布局：SQL 迁移文件放在 runner 模块所在包旁的下级目录 `migrations/`
（`MIGRATIONS_DIR`）；runner 模块在 `asset_center/` 包内，SQL 平级放在
`asset_center/migrations/`。文件名模式由 `MIGRATION_FILE_PATTERN` 定义。

三道 fail-closed 门：

- journal 里的版本 > 运行时最大版本 → `SchemaAheadError`（库被更新版本的 app
  迁移过，升级 app 才能开）；
- 版本 ≤ 最大值但运行时没有这条迁移 → `MigrationConflictError`；
- 同版本不同文件名 → `MigrationConflictError`（防「被改写过的迁移被当成已应用
  跳过」）。

迁移文件清单显式声明（`MIGRATION_FILES`）：目录里残留任何旧文件都不参与发现，
被删掉的迁移也当场报错，而非按 `*.sql` 通配静默改变历史。

指纹门：仅当 journal 记了版本 1 才验——在内存参照库里重放同一批已应用
迁移，逐表比四层指纹（`pragma_table_xinfo` / `pragma_foreign_key_list` /
`pragma_index_list` + `index_xinfo` / 归一化的 `sqlite_master` SQL），外加
`PRAGMA foreign_key_check`。这是与工作区 vault 完全独立的第二套运行器。

事务逐条 + 收尾复验：每条迁移在 `BEGIN` 事务里执行，并把
`(version, name, applied_at)` 一起写入 journal——失败不会留下半截状态；全部应用
完再跑一遍指纹门。
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

# 三个错误类别 marker：放在消息前缀里，调用方据此分流三类失败。
MIGRATION_CONFLICT_MARKER = "[workspace_database_migration_conflict]"
MIGRATION_FAILED_MARKER = "[workspace_database_migration_failed]"
SCHEMA_AHEAD_MARKER = "[workspace_database_schema_ahead]"

# SQL 目录：runner 模块所在目录旁的下级 `migrations/`（布局见模块 docstring）。
MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"

# 迁移文件名模式：四位版本号 + 下划线 + 名称 + `.sql`。
MIGRATION_FILE_PATTERN = re.compile(r"^(\d{4})_(.+)\.sql$")

# 本库随包发布的迁移文件（相对 `MIGRATIONS_DIR` 的文件名），**按版本排序**。
# Why 显式清单而不是目录通配：随包目录里可能还躺着待清理的旧文件，通配会把它们
# 当成"没应用过的迁移"灌进新库；清单是唯一事实来源，删掉的迁移也会当场报错。
MIGRATION_FILES: tuple[str, ...] = ("0001_stardust_library.sql",)

# 初始迁移建的四张表；顺序参与指纹序列化。
INITIAL_MIGRATION_TABLES: tuple[str, ...] = (
    "entities",
    "entity_attachments",
    "workspace_entity_refs",
    "entity_suggestions",
)

# 本模块的空白码位集合——
# Python `re` 的 `\s` 多含 U+001C-001F / U+0085，双向都会错（字符串清洗必须按同一张表）。
_JS_WHITESPACE_CLASS = r"\f\n\r\t\v    -     　﻿"

# 同一集合的字面量版，给「strip 两端」用（`trim_text` 的码位表）。
# Why 不用裸 `.strip()`：Python strip 的空白集比这张表多 U+001C-001F / U+0085，
# 会把不该去的字符去掉；且仓库有 `test_bare_strip_call_sites` 门禁——裸 strip 一律要核。
_JS_WHITESPACE_CHARS = (
    "\f\n\r\t\v   "
    "           "
    "    　﻿"
)


class MigrationConflictError(Exception):
    """journal 与运行时对不上的那族失败。"""


class MigrationFailedError(Exception):
    """某条迁移执行失败（含底层 cause 消息）。"""


class SchemaAheadError(Exception):
    """库是被更新版本的 app 迁移过的，拒开。"""


@dataclass(frozen=True)
class Migration:
    """迁移文件的解析结果。"""

    version: int
    name: str
    filename: str
    sql: str


@dataclass(frozen=True)
class AppliedRow:
    """journal 行：已应用的版本与名称。"""

    version: int
    name: str


def discover_migrations(
    directory: Path = MIGRATIONS_DIR,
    filenames: tuple[str, ...] | None = None,
) -> list[Migration]:
    """收集迁移文件并排序；重复版本 → conflict。

    `filenames` 给出时只认这些文件名（随包目录默认用 `MIGRATION_FILES`）；
    不给时按文件名模式扫描整个目录（测试用的临时目录走这条）。随包目录走显式
    清单——目录里残留的旧命名不会混进发现结果，清单里缺文件则 fail-closed。
    """
    if filenames is None and Path(directory).resolve() == MIGRATIONS_DIR.resolve():
        filenames = MIGRATION_FILES
    if filenames is not None:
        paths: list[Path] = []
        for filename in filenames:
            path = directory / filename
            if not path.is_file():
                raise MigrationConflictError(
                    f"{MIGRATION_CONFLICT_MARKER} Declared migration file is missing: "
                    f"{path}"
                )
            paths.append(path)
        file_names = [path.name for path in paths]
    else:
        file_names = sorted(
            filename.name
            for filename in directory.iterdir()
            if MIGRATION_FILE_PATTERN.match(filename.name)
        )
    migrations: list[Migration] = []
    for filename in file_names:
        match = MIGRATION_FILE_PATTERN.match(filename)
        if match is None:  # 清单/模式不符：不可达也要显式失败（防御性双保险）
            raise MigrationConflictError(f"Invalid migration filename: {filename}")
        migrations.append(
            Migration(
                version=int(match.group(1)),
                name=match.group(2),
                filename=filename,
                sql=(directory / filename).read_text(encoding="utf-8"),
            )
        )
    filenames_by_version: dict[int, str] = {}
    for migration in migrations:
        existing = filenames_by_version.get(migration.version)
        if existing is not None:
            raise MigrationConflictError(
                f"{MIGRATION_CONFLICT_MARKER} Duplicate migration version "
                f"{migration.version}: {existing} and {migration.filename}"
            )
        filenames_by_version[migration.version] = migration.filename
    return migrations


def assert_applied_journal_matches_runtime(
    migrations: list[Migration], applied_rows: list[AppliedRow]
) -> None:
    """三道 fail-closed 校验（见模块 docstring）。"""
    if len(migrations) == 0:
        return
    runtime_by_version = {migration.version: migration for migration in migrations}
    min_runtime_version = migrations[0].version
    max_runtime_version = migrations[-1].version
    for applied in applied_rows:
        if applied.version < min_runtime_version:
            continue
        runtime = runtime_by_version.get(applied.version)
        if runtime is None:
            if applied.version > max_runtime_version:
                raise SchemaAheadError(
                    f"{SCHEMA_AHEAD_MARKER} Migration journal contains "
                    f"{applied.version}/{applied.name}, which is newer than runtime "
                    f"maximum {max_runtime_version}. This database was migrated by a "
                    f"newer app version; upgrade the app to open it. Refusing to "
                    f"modify the database."
                )
            raise MigrationConflictError(
                f"{MIGRATION_CONFLICT_MARKER} Migration journal contains "
                f"{applied.version}/{applied.name}, which has no matching runtime "
                f"migration. Refusing to open a database with an unsupported schema "
                f"version."
            )
        if runtime.name != applied.name:
            raise MigrationConflictError(
                f"{MIGRATION_CONFLICT_MARKER} Migration version conflict at "
                f"{applied.version}: database records {applied.version}/{applied.name}, "
                f"runtime expects {runtime.version}/{runtime.name}. Refusing to "
                f"rewrite an unknown migration."
            )


def normalize_schema_sql(sql: str | None) -> str | None:
    """小写 + 空白/引号/方括号折叠 + 括号逗号等号两侧空白去净。
    None 进出都是 None。"""
    if sql is None:
        return None
    lowered = sql.lower()
    collapsed = re.sub(f"[{_JS_WHITESPACE_CLASS}`\"\\[\\]]+", " ", lowered)
    tightened = re.sub(f"[{_JS_WHITESPACE_CLASS}]*([(),=])[{_JS_WHITESPACE_CLASS}]*", r"\1", collapsed)
    return tightened.strip(_JS_WHITESPACE_CHARS)


def _pragma_table_xinfo(connection: sqlite3.Connection, table: str) -> list[dict]:
    # 列清单、别名与排序都参与指纹序列化，改动会改变指纹。
    return _query_as_dicts(
        connection,
        'SELECT cid, name, type, "notnull" AS not_null, dflt_value, pk, hidden '
        "FROM pragma_table_xinfo(?) ORDER BY cid",
        (table,),
    )


def _pragma_foreign_key_list(connection: sqlite3.Connection, table: str) -> list[dict]:
    # 外键清单：按 (id, seq) 排序，保证复合外键顺序稳定。
    return _query_as_dicts(
        connection,
        'SELECT id, seq, "table", "from", "to", on_update, on_delete, match '
        "FROM pragma_foreign_key_list(?) ORDER BY id, seq",
        (table,),
    )


def _pragma_index_list(connection: sqlite3.Connection, table: str) -> list[dict]:
    # 索引清单：按名字排序，保证序列化顺序稳定。
    return _query_as_dicts(
        connection,
        'SELECT name, "unique" AS is_unique, origin, partial '
        "FROM pragma_index_list(?) ORDER BY name",
        (table,),
    )


def _pragma_index_xinfo(connection: sqlite3.Connection, index_name: str) -> list[dict]:
    # 索引列明细：按 seqno 排序，保证列顺序稳定。
    return _query_as_dicts(
        connection,
        'SELECT seqno, cid, name, "desc", coll, "key" '
        "FROM pragma_index_xinfo(?) ORDER BY seqno",
        (index_name,),
    )


def _query_as_dicts(
    connection: sqlite3.Connection, sql: str, parameters: tuple = ()
) -> list[dict]:
    """跑查询、按列名收成 dict 行。

    Why 用 cursor.description 而不是改调用方的 row_factory：指纹函数可能收到
    外部连接，改它的 row_factory 是隐式副作用；description 转 dict 对任何
    row_factory 都成立（元组行照收）。
    """
    cursor = connection.execute(sql, parameters)
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _sqlite_master_sql(connection: sqlite3.Connection, kind: str, name: str) -> str | None:
    # 取建表 / 建索引的 SQL（`sqlite_master.sql`）；对象不存在回 None。
    row = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = ? AND name = ?", (kind, name)
    ).fetchone()
    return row[0] if row is not None else None


def initial_schema_fingerprint(connection: sqlite3.Connection) -> str:
    """4 张表 × 4 层指纹的 JSON 序列化。

    4 张表 × 4 层（列 / 外键 / 索引（含 `sqlite_autoindex_*`）/ 归一化建表 SQL）
    串成紧凑 JSON。**键序与分隔取紧凑格式**：`separators=(",", ":")` +
    `ensure_ascii=False`——指纹按字节比较，差一个空格就是两张「不同的库」。
    """
    tables = []
    for table in INITIAL_MIGRATION_TABLES:
        columns = _pragma_table_xinfo(connection, table)
        foreign_keys = _pragma_foreign_key_list(connection, table)
        index_rows = _pragma_index_list(connection, table)
        indexes = [
            {
                "name": index_row["name"],
                "unique": index_row["is_unique"],
                "origin": index_row["origin"],
                "partial": index_row["partial"],
                "columns": _pragma_index_xinfo(connection, index_row["name"]),
                "sql": normalize_schema_sql(
                    _sqlite_master_sql(connection, "index", index_row["name"])
                ),
            }
            for index_row in index_rows
        ]
        tables.append(
            {
                "table": table,
                "columns": columns,
                "foreignKeys": foreign_keys,
                "indexes": indexes,
                "sql": normalize_schema_sql(_sqlite_master_sql(connection, "table", table)),
            }
        )
    return json.dumps(tables, separators=(",", ":"), ensure_ascii=False)


def assert_applied_core_schema_shape(
    connection: sqlite3.Connection,
    applied_rows: list[AppliedRow],
    migrations: list[Migration],
) -> None:
    """在内存参照库里重放已应用的迁移，比对核心 schema 形状。

    Why 参照库而不是「手写的期望列清单」：目标形状只由迁移文件定义——参照库
    重放同一批迁移，两边指纹一致才放行；手写清单会与迁移文件漂移，改 schema
    时很容易绕过 fail-closed。
    """
    if not any(row.version == 1 for row in applied_rows):
        return
    reference = sqlite3.connect(":memory:")
    try:
        applied_versions = {row.version for row in applied_rows}
        for migration in migrations:
            if migration.version in applied_versions:
                reference.executescript(migration.sql)
        if initial_schema_fingerprint(connection) != initial_schema_fingerprint(reference):
            raise MigrationConflictError(
                f"{MIGRATION_CONFLICT_MARKER} Asset-center migration 1/"
                f"{MIGRATION_FILES[0]} failed schema validation against applied runtime "
                f"migrations: semantic schema validation mismatch. Refusing to use an "
                f"incompatible database."
            )
        violations = connection.execute("PRAGMA foreign_key_check").fetchall()
        if len(violations) > 0:
            raise MigrationConflictError(
                f"{MIGRATION_CONFLICT_MARKER} Asset-center migration 1/"
                f"{MIGRATION_FILES[0]} failed schema validation against applied runtime "
                f"migrations: foreign key violations exist. Refusing to use an "
                f"incompatible database."
            )
    finally:
        reference.close()


def _applied_rows(connection: sqlite3.Connection) -> list[AppliedRow]:
    # 读 journal 全量（version/name），供三道门与指纹门使用。
    return [
        AppliedRow(version=row[0], name=row[1])
        for row in connection.execute("SELECT sv.version, sv.name FROM schema_version AS sv")
    ]


# 语句切分器去边缘空白的字符集：SQL 语句之间的间隔只能是 C 空白（换行/空格/
# 制表符等），不掺 JS trim 那套 Unicode 空白（它们不是 SQL token 空白）。
# Why 不写裸 `.strip()`：仓库有 `test_bare_strip_call_sites` 门禁，裸 strip 一律要核。
_SQL_STATEMENT_EDGE_WHITESPACE = " \t\r\n\f\v"


def _split_sql_statements(sql: str) -> list[str]:
    """把一段 SQL 脚本切成语句（`;` 结尾、去边缘空白）。

    Why 需要它：整段脚本交给 SQLite 原生解析时，字符串/注释里的 `;` 不会误切；
    Python `sqlite3` 的 `execute` 只收单语句，`executescript` 又会在执行前
    **隐式 COMMIT**——放进迁移事务里会把原子性打穿（建了表、没记 journal 的
    半截状态）。所以自己切，**必须懂两样**：单引号字符串（`';'` 不是终止符）
    与 `--` 行注释（注释里的 `;` 不是终止符，且注释到行尾结束）。分号只在
    「普通态」里才算语句边界。

    这是本实现独有的一层，配了专门测试：切 shipped `0001_stardust_library.sql`
    恰好 10 条（4 表 + 6 索引）、拼接无损、字符串内 `;` 不切、行注释内 `;` 不切。
    """
    statements: list[str] = []
    buffer: list[str] = []
    in_string = False
    in_comment = False
    index = 0
    while index < len(sql):
        char = sql[index]
        if in_comment:
            buffer.append(char)
            if char == "\n":
                in_comment = False
            index += 1
            continue
        if in_string:
            buffer.append(char)
            if char == "'":
                if index + 1 < len(sql) and sql[index + 1] == "'":
                    buffer.append("'")
                    index += 2
                    continue
                in_string = False
            index += 1
            continue
        if char == "-" and index + 1 < len(sql) and sql[index + 1] == "-":
            in_comment = True
            buffer.append("--")
            index += 2
            continue
        if char == "'":
            in_string = True
            buffer.append(char)
            index += 1
            continue
        if char == ";":
            statements.append("".join(buffer).strip(_SQL_STATEMENT_EDGE_WHITESPACE))
            buffer = []
            index += 1
            continue
        buffer.append(char)
        index += 1
    trailing = "".join(buffer).strip(_SQL_STATEMENT_EDGE_WHITESPACE)
    if trailing != "":
        statements.append(trailing)
    return [statement for statement in statements if statement != ""]


def run_migrations(connection: sqlite3.Connection, directory: Path = MIGRATIONS_DIR) -> None:
    """执行待应用的迁移：先过三道门与指纹门，再逐条事务应用，收尾复验。"""
    migrations = discover_migrations(directory)
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS schema_version (
          version    INTEGER,
          name       TEXT NOT NULL,
          applied_at INTEGER NOT NULL,
          PRIMARY KEY (version)
        );
        """
    )
    applied_rows = _applied_rows(connection)
    assert_applied_journal_matches_runtime(migrations, applied_rows)
    assert_applied_core_schema_shape(connection, applied_rows, migrations)
    applied = {row.version for row in applied_rows}
    for migration in migrations:
        if migration.version in applied:
            continue
        # Why 显式 BEGIN 而非 `with connection:`：迁移 SQL 与 journal INSERT
        # 必须同一事务原子成败——要么都生效、要么都回滚；半截状态（建了表没记
        # 版本）是下次打开数据库的定时炸弹。journal INSERT 走参数绑定：
        # migration.name 来自盘上文件名，不可信、不许拼进 SQL。
        connection.execute("BEGIN")
        try:
            for statement in _split_sql_statements(migration.sql):
                connection.execute(statement)
            connection.execute(
                "INSERT OR ABORT INTO schema_version (version, name, applied_at) SELECT ?, ?, ?",
                (migration.version, migration.name, _now_ms()),
            )
            connection.execute("COMMIT")
        except BaseException as error:
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            detail = str(error)
            raise MigrationFailedError(
                f"{MIGRATION_FAILED_MARKER} migration {migration.version}/"
                f"{migration.name} failed: {detail}"
            ) from error
    assert_applied_core_schema_shape(connection, _applied_rows(connection), migrations)


def _now_ms() -> int:
    """当前 epoch 毫秒，写入 journal 的 `applied_at`。"""
    return int(time.time() * 1000)
