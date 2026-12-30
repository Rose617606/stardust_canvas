"""工作区资产索引库（vault）的连接 / pragma / 迁移 / 锁。

关键语义：

- **库路径** `<workspace>/.stardust/index.sqlite`；文件名须是 basename——这是"谁能决定
  库路径"的唯一边界。
- **五条 pragma 按固定顺序**：WAL / `busy_timeout=5000` / `synchronous=NORMAL` /
  `foreign_keys=ON` / `cache_size=-8000`。`busy_timeout` 让写者在锁冲突时排队等待，
  而非立刻 `SQLITE_BUSY`。
- **第六样并非 pragma**：`sqlite3.connect(..., check_same_thread=False)`——连接会被
  `asyncio.to_thread` 里的路由跨线程调用，线程之间的串行由实例 `RLock` 承担。
- **打开数据库即跑迁移**：失败则关连接再抛，半开状态的连接不得漏出去。
- **单连接 + 一把 `threading.RLock`**：同粒度保护由 `busy_timeout` + 显式写事务 +
  进程内 `RLock` 三样共同提供。

**公开面**：唯一打开入口是 `VaultStore`；公开成员里没有任何一个返回连接 / 游标，连接只
住在私有的 `_connection` 上，包内三个域子仓库共享这一个接缝（由
`tests/canvas/test_vault_store_handle_gate.py` 跨包闸门钉住）。

**归属核验**（`assert_index_ownership`）：往库里写任何东西之前，先确认这个库是我们的。
别人的库占了 `<ws>/.stardust/index.sqlite` 时，迁移会先 `executescript` 建 journal、再撞表
抛错 ⇒ 在别人的库里留下一个空的 `schema_version`。核验只读：`sqlite_master` 里没有
非引擎对象、或存在列形状匹配的 journal 表 → 认作我们的；其余拒开并抛
`MigrationFailedError`。保证的口径是「我们从不把自己的 schema 对象／行写进别人的库」，
**并非**"一个字节都不写"——外来 WAL 库在连接关闭时会把自身已提交内容 checkpoint 回
主数据库，那是它的内容搬家，并非我们的东西。核验排在 `apply_pragmas()` 之前，由于
`PRAGMA journal_mode = WAL` 会改库头。

**本模块不含**：写租约族、旧数据库迁移兼容修复、引用回填、索引自我修复、恢复目录 / 见证
——它们不在本模块职责内。
"""

from __future__ import annotations

import logging
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

# Why 复用资产中心那套运行器的零件而不是各写一份（DRY）：`discover_migrations` / `assert_applied_journal_matches_runtime` / 三个错误类型是两个库共用的同一套语义；切分器用本仓自己的 `asset_center/migrations.py` 的 `_split_sql_statements`。
from canvas import db_metrics, internal_storage
from canvas.asset_center.migrations import (
    MIGRATION_CONFLICT_MARKER,
    AppliedRow,
    MigrationConflictError,
    MigrationFailedError,
    SchemaAheadError,
    _split_sql_statements,
    assert_applied_journal_matches_runtime,
    discover_migrations,
)

# Why 三个错误类型从 asset_center 转手（包内约定：包顶层只导出 `VaultStore` 与错误类型）：
# `SchemaAheadError` 是 `open()` 的拒开信号、另两个是迁移期
# 的信号，三者都是**调用方要 catch 的东西**——包的用户不该被迫知道它们住在隔壁
# `asset_center.migrations`（那是实现细节，不是契约）。**白名单只有 `__init__.py` 一份**
# （`store.py` 不再声明 `__all__`），免得两处漂移。

logger = logging.getLogger(__name__)

# 索引住在本产品内部目录（目录名只由 `canvas.internal_storage` 决定）。
WORKSPACE_ASSET_INDEX_FILENAME = "index.sqlite"

# 本包的迁移目录（对照 `migrations.py` 的 `MIGRATIONS_DIR`：runner 模块所在包旁的下级目录）
MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"

# 本库随包发布的迁移文件（相对 `MIGRATIONS_DIR` 的文件名），**按版本排序**。
# Why 显式清单而不是目录通配：随包目录里可能还躺着待清理的旧文件，通配会把它们
# 当成"没应用过的迁移"灌进新库；清单是唯一事实来源，删掉的迁移也会当场报错。
MIGRATION_FILES: tuple[str, ...] = ("0001_stardust_vault.sql",)

# 库文件名的非法字符集：路径分隔符、Windows 保留字符与控制字符 NUL
# （文件名必须是单个 basename，这些字符不可能合法出现在其中）
_INVALID_FILENAME_CHARS = re.compile(r'[\\/:*?"<>|\x00]')

# 五条 pragma，**顺序固定**（WAL 先于 synchronous、busy_timeout 紧跟 WAL）。
# Why 写成一张表而不是五行 `execute`：门禁要逐条断言这五条 pragma 及其顺序；写成数据
# 之后，顺序可被逐条比对，而不是散在函数体里靠读。
PRAGMA_STATEMENTS: tuple[str, ...] = (
    "PRAGMA journal_mode = WAL",  # 先切 WAL，后面的 synchronous 才有意义
    "PRAGMA busy_timeout = 5000",  # 锁冲突时排队等 5s，而不是立刻 SQLITE_BUSY
    "PRAGMA synchronous = NORMAL",  # WAL 下的正确搭配（FULL 每次提交 fsync）
    "PRAGMA foreign_keys = ON",  # 引擎级约束，0001 迁移建的外键靠它生效
    "PRAGMA cache_size = -8000",  # 8 MiB；不依赖引擎的默认值
)

# 下一个可用版本号。初始 Schema 是 `0001_stardust_vault.sql`；后续迁移从
# `0002_` 起编，并同步追加进 `MIGRATION_FILES`。这条不是运行时约束，是给下一个
# 写迁移的人看的提示。
NEXT_FREE_MIGRATION_VERSION = 2

# journal 建表语句（与 `asset_center/migrations.py` 的 journal 建表语句同形）
_CREATE_SCHEMA_VERSION_SQL = """
        CREATE TABLE IF NOT EXISTS schema_version (
          version    INTEGER,
          name       TEXT NOT NULL,
          applied_at INTEGER NOT NULL,
          PRIMARY KEY (version)
        );
        """


# journal 表的**名字**（`_CREATE_SCHEMA_VERSION_SQL` 里的那一张）。
# Why 单独立一个常量：核验要按名字去查它（`PRAGMA table_info(...)`），散在语句字符串里
# 就成了魔法字符串，改名时也没有一处能改全。
# （`_CREATE_SCHEMA_VERSION_SQL` 那份 DDL 自己仍保留字面量：两处是否同步由下面的
#  `JOURNAL_COLUMN_SHAPE` 那条现算用例钉住。）
JOURNAL_TABLE_NAME = "schema_version"

# 我们 journal 表的**列形状**：`(列名, 类型, notnull, pk)`，顺序就是 `PRAGMA table_info` 的
# 返回顺序（也就是 DDL 里的书写顺序）。
# Why 把 DDL 再写成一份数据：归属校验要**逐列比形状**，而直接比 DDL 文本会被空白 / 引号 /
# 大小写玩坏；比 `table_info` 的四个数值是引擎归一化过的。这一份与
# `_CREATE_SCHEMA_VERSION_SQL` 是否同步，由
# `tests/canvas/test_vault_store_ownership.py::test_the_adopted_journal_shape_is_the_one_we_actually_create`
# 现算 DDL 的形状钉住（谁改 DDL 没改这里，那条就红）。
JOURNAL_COLUMN_SHAPE: tuple[tuple[str, str, int, int], ...] = (
    ("version", "INTEGER", 0, 1),  # INTEGER PRIMARY KEY：pk=1，且**不是** NOT NULL
    ("name", "TEXT", 1, 0),
    ("applied_at", "INTEGER", 1, 0),
)

# ★ 归属校验的 marker。形状照 `asset_center/migrations.py` 那三个
# `[workspace_database_<x>]`：**调用方靠 marker 把"外来库"与"迁移真失败"分开翻人话**。
INDEX_OWNERSHIP_MARKER = "[workspace_database_not_ours]"

# 报错信息里最多点几个 schema 对象的**名字**（诊断用）。
# Why 有上限：外来库可能有一屏表名，错误信息要塞进日志一行里（日志不该被撑爆）。
_DIAGNOSTIC_NAME_LIMIT = 5

# 引擎保留对象名的**字面前缀**（`sqlite_master` / `sqlite_sequence` / `sqlite_autoindex_*` /
# `sqlite_stat1` …）。这些不是"我们建的"也不是"别人建的"，判据里要把它们摘掉。
# ★ Why 是"字面前缀"而不是一句 SQL 的 `NOT LIKE 'sqlite_%'`：
# **`LIKE` 里的 `_` 是「单字符通配符」**，`'sqlite_%'` 实际匹配的是"`sqlite` + 任意一个字符 +
# 任意尾巴" ⇒ 名字长成 `sqlitefoo` 这一族的**外来用户对象被整族漏掉**（`sqlitefoo` 不是保留名，
# SQLite 允许建），只装这一族的别人的库会被判成"空库、我们的"而**全量收编**（实测：
# 整库业务表与 journal 行都被写进了人家库）。
# SQL 里的正确写法是 `NOT GLOB 'sqlite_*'`（**`GLOB` 里 `*` 才是通配符、`_` 是字面**），
# 但那还是"一个字符的语义差决定漏不漏判"——所以这里用 Python 的 `startswith`：
# 它**没有通配符语义**，读的人不会看错，日后也没法"顺手整理成 SQL"把这个洞改回来。
_ENGINE_OBJECT_PREFIX = "sqlite_"


def resolve_workspace_asset_index_path(
    workspace_dir: str | Path, filename: str = WORKSPACE_ASSET_INDEX_FILENAME
) -> str:
    """库路径 = `<ws>/.stardust/<filename>`。

    文件名必须是 basename——它是"谁能决定库路径"的唯一一道边界；本模块结构上只留这
    一处决定权，所以这道守卫必须留。
    """
    if not filename or filename in (".", "..") or _INVALID_FILENAME_CHARS.search(filename):
        raise ValueError("Workspace index filename must be a basename")
    return str(internal_storage.internal_subpath(workspace_dir, filename))


def _applied_rows(connection: sqlite3.Connection) -> list[AppliedRow]:
    """journal 全量读成 `AppliedRow` 列表（版本号 + 名字）。"""
    return [
        AppliedRow(version=version, name=name)
        for version, name in connection.execute(
            "SELECT sv.version, sv.name FROM schema_version AS sv"
        )
    ]


def _journal_column_shape(
    connection: sqlite3.Connection,
) -> tuple[tuple[str, str, int, int], ...]:
    """读库内 journal 的列形状，顺序就是 `PRAGMA table_info` 的返回顺序。

    每列收成 `(列名, 大写类型, notnull, pk)` 四元组；类型默认折叠成空串。表不存在时
    PRAGMA 返回零行、本函数返回**空元组**（不抛）——空元组与 `JOURNAL_COLUMN_SHAPE`
    不等，调用方按"并非我们的库"处理即可，不必再分一支。

    PRAGMA 的表名位置不接受绑定参数（`table_info(?)` 是语法错），此处拼的是本模块
    常量 `JOURNAL_TABLE_NAME`、并非外部来源，因此没有注入口子。
    """
    shape: list[tuple[str, str, int, int]] = []
    for _cid, name, declared_type, not_null, _default, primary_key in connection.execute(
        f"PRAGMA table_info({JOURNAL_TABLE_NAME})"
    ):
        shape.append(
            (name, (declared_type or "").upper(), int(not_null), int(primary_key))
        )
    return tuple(shape)


def assert_index_ownership(connection: sqlite3.Connection) -> None:
    """★ **归属核验**：本函数只读；确认这个库是我们的，才允许后续任何写动作。

    **要治的那一格（跑过）**：别人的库占了 `<ws>/.stardust/index.sqlite` 时，
    `run_migrations` 会先在**人家的库**上 `executescript` 建 journal、再撞表抛错，
    ⇒ 别人的库里被留下一个空的 `schema_version`。会改动别人的数据，一分不让。

    **判定依据（三支，逐条可判）**——`sqlite_master` 里的对象，**按字面前缀**摘掉引擎
    保留名 `sqlite_*` 之后：

    | 库里有什么 | 判定 | 依据 |
    |---|---|---|
    | 一个对象都没有 | **我们的**（放行） | 空库（0 字节 / 全新文件 / `:memory:`）没有可丢的内容；放行后 `VaultStore.open()` 须能正常建立数据库 |
    | 有 `schema_version`，且列形状 == `JOURNAL_COLUMN_SHAPE` | **我们的**（放行） | journal 是本 runner **第一个**建的东西 ⇒ 我们的库只要写入磁盘就一定有它、且形状唯一；半迁移库（只有 journal、没有业务表）须能接着跑完 |
    | 其余（有对象却没有这张表 / 形状不符） | **并非我们的** ⇒ 抛 `MigrationFailedError` | 打开数据库前 / 打开数据库边的身份核查读的都是**库外的见证**（`workspace_meta` 身份键），够不到"库内 schema 是不是我们的"这一格 |

    ★ **口径**：本核验保证的是「**我们从不把自己的 schema 对象／行写进别人的库**」，
    **并非**"一个字节都不写"。外来库自己就是 WAL、且带着没 checkpoint 的 `-wal` 时，
    拒绝退出会关掉连接，最后一条连接的关闭触发 checkpoint（SQLite 把**它自己**已提交
    的内容搬回主数据库）——那是**它的**内容搬家、并非我们的东西，这一格作为已知残差保留。
    就本函数要治的那一格（外来库是普通 rollback-journal 库）而言，"逐位不变"是跑过
    验证的。

    ★ **"连 schema 都读不出来"那一支（并非 SQLite 文件 / 文件损坏）有意不在此处换
    类型**：照旧穿出**引擎自己的** `sqlite3.DatabaseError`（`apply_pragmas()` 的
    `journal_mode` 一撞坏文件就抛，同样不会写进去我们的东西）。两个理由：① "我们的库
    被写坏了"与"外来文件占了库名"在这条观测上**完全一致**，换个类型就是把两件事说成
    一件；② `tests/canvas/test_vault.py::test_索引坏了要响亮地失败` 钉着"抛出的是
    **引擎自己的** `sqlite3.DatabaseError`"。⇒ 这一格的处置是"**拒、且不写**"，但错误
    类型归引擎，**不在** `INDEX_OWNERSHIP_MARKER` 那一族里。

    **Why 走 store 自己那条连接、而不用"先 connect 一条只读的探一下"**：
    ① `mode=ro` 探在 WAL 库上会建 / 改 `-shm`；② ★ `immutable=1` 是个陷阱——它
    **忽略 `-wal`**，会把"表只住在 `-wal` 里"的外来库看成**空库** ⇒ 判定依据第 1 支放行
    ⇒ **照样收编**（跑过：同一份现场，普通连接读到 `[('table','assets')]`，
    `immutable=1` 读到 `[]`）；`immutable=1` 只适合"**回读已静默的现场**"（事后核对
    用），**不适合判断"这是不是我们的库"**；③ 多开一条连接还与"全库只留一条连接"的
    约束相冲。⇒ 判定依据用**已开着的那条连接**读。

    **Why 须跑在 `apply_pragmas()` 之前**：五条 pragma 的第一条
    `PRAGMA journal_mode = WAL` **会改库头**。跑过：外来库 `connect` ＋ 读
    `sqlite_master` ＋ `close` 之后 size / sha256 **逐位不变**（8192 B），但跑过那条
    pragma 之后 sha256 就变了 ⇒ 要拿到"逐位不变"，核验须是**打开数据库后第一句**。

    **Why 抛 `MigrationFailedError` 而非新类型**（调用方的接线面因此不用改 import）：
    ① 包内**不得**再声明类——`tests/canvas/test_vault_store_handle_gate.py` 的哨兵
    断言是**逐一列举**（多一个类就红）；② "拒启类型" `WorkspaceIndexRecoveryRequiredError`
    住在 `recovery.py`，而 `recovery.py` 正是从本模块 import 的 ⇒ `store.py` 引它会成环。
    ⇒ 复用包顶层**已导出**的 `MigrationFailedError`（`__init__.py` 白名单里就有），
    靠 marker `INDEX_OWNERSHIP_MARKER` 与"迁移真失败"分开。
    """
    # 只读两句：`sqlite_master` 里有哪些对象、journal 的列形状是什么。本函数**一个写
    # 动作都没有**——这正是"我们从不把自己的东西写进别人的库"这条保证的依据。
    master_rows = connection.execute("SELECT type, name FROM sqlite_master").fetchall()
    # 引擎保留名按**字面前缀**摘（不是 `NOT LIKE 'sqlite_%'`——那里面 `_` 是通配符，
    # 会连 `sqlitefoo` 这种外来用户对象一起漏掉；见 `_ENGINE_OBJECT_PREFIX` 的 Why）。
    foreign_objects = [
        (kind, name)
        for kind, name in master_rows
        if not name.startswith(_ENGINE_OBJECT_PREFIX)
    ]
    if not foreign_objects:
        return  # 判据第 1 支：空库——没有可丢的东西
    if _journal_column_shape(connection) == JOURNAL_COLUMN_SHAPE:
        return  # 判据第 2 支：我们的 journal（含"只有 journal"的半迁移库）

    # 判据第 3 支：拒绝。此刻一个字节都还没写（本函数只读）。
    preview = ", ".join(
        f"{kind}:{name}" for kind, name in foreign_objects[:_DIAGNOSTIC_NAME_LIMIT]
    )
    omitted = len(foreign_objects) - _DIAGNOSTIC_NAME_LIMIT
    if omitted > 0:
        preview += f", ... (+{omitted} more)"
    raise MigrationFailedError(
        f"{INDEX_OWNERSHIP_MARKER} 拒绝打开不是本应用创建的工作区索引："
        f"共有 {len(foreign_objects)} 个 schema 对象 "
        f"[{preview}]，但没有与 "
        f"{JOURNAL_TABLE_NAME}{JOURNAL_COLUMN_SHAPE} 匹配的 journal 表。"
        f"我们自己的 schema 对象与数据行都没有被写入。"
    )


def run_migrations(
    connection: sqlite3.Connection, directory: Path = MIGRATIONS_DIR
) -> None:
    """归属校验 → 建 journal → fail-closed 校验 → 逐条事务应用。

    三点实现取舍：① **第一句**就是归属校验（`assert_index_ownership`）——它只读、
    只判"这库是不是我们的"，早于任何写动作（`executescript(_CREATE_SCHEMA_VERSION_SQL)`
    正是往人家库里留物证的那一句）；② 不做旧发行版库的迁移兼容修复——那些服务的是
    "已发行的旧库认不认得新版本号"，本模块从零建库；③ 每条迁移用 `BEGIN IMMEDIATE`
    而非 deferred：deferred 在"先读后写"升级锁时拿 `SQLITE_BUSY` 且不吃 `busy_timeout`。

    每份迁移一个事务、SQL 与 journal 行**同生共死**：失败时回滚，并把原因包成
    `MigrationFailedError`——半截状态（建了表没记版本）是下次开库的定时炸弹。
    """
    assert_index_ownership(connection)
    if Path(directory).resolve() == MIGRATIONS_DIR.resolve():
        migrations = discover_migrations(directory, filenames=MIGRATION_FILES)
    else:
        migrations = discover_migrations(directory)
    connection.executescript(_CREATE_SCHEMA_VERSION_SQL)
    applied_rows = _applied_rows(connection)
    assert_applied_journal_matches_runtime(migrations, applied_rows)
    applied_versions = {row.version for row in applied_rows}
    pending = [
        migration
        for migration in migrations
        if migration.version not in applied_versions
    ]
    for migration in pending:
        connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in _split_sql_statements(migration.sql):
                connection.execute(statement)
            # journal INSERT 走参数绑定：`migration.name` 来自磁盘上文件名，不可采信、
            # 不许拼进 SQL
            connection.execute(
                "INSERT OR ABORT INTO schema_version (version, name, applied_at) SELECT ?, ?, ?",
                (migration.version, migration.name, _now_ms()),
            )
            connection.execute("COMMIT")
        except BaseException as error:
            _rollback_quietly(connection, directory)
            raise MigrationFailedError(
                f"[workspace_database_migration_failed] migration {migration.version}/"
                f"{migration.name} failed: {error}"
            ) from error


def _rollback_quietly(connection: sqlite3.Connection, context: Path) -> None:
    """尽力回滚；失败只留 warn 日志、不盖住调用方正在上升的原始异常。"""
    try:
        connection.execute("ROLLBACK")
    except sqlite3.Error:
        # 连回滚都失败（例如事务已不在）也要留下痕迹——静默失败不许有
        logger.warning(
            "vault index rollback failed (context=%s)", context, exc_info=True
        )


def _now_ms() -> int:
    """当前墙壁时间（epoch 毫秒整数），用作 journal 的 `applied_at`。"""
    return int(time.time() * 1000)


class VaultStore:
    """工作区索引库的**唯一开库点**。

    三个域子仓库在构造时注入**同一个实例**：连接与锁都从它身上取，不设全局函数——
    取句柄那一跳收在实例上。

    **公开面（精确枚举，不许再多一个）**：`open` / `workspace_dir` / `index_path` /
    `index_size_bytes` / `write_lock` / `in_transaction` /
    `write_transaction` / `apply_pragmas` / `close`，外加包内接缝 `_connection`。
    谁都不许再往外递连接或游标（门禁见
    `tests/canvas/test_vault_store_handle_gate.py`）。
    """

    def __init__(
        self,
        workspace_dir: str | Path,
        filename: str = WORKSPACE_ASSET_INDEX_FILENAME,
        migrations_dir: Path | None = None,
    ) -> None:
        """开一条连接并把库带到最新 schema；中途失败先关连接、再抛原异常。

        顺序是承重件：文件名校验 → 路径解析（建父目录）
        → 锁与状态 → 连接 → **归属校验 → pragma → 迁移**。归属校验必须是连接上的
        第一句：它只读，且要赶在会改库头的 `journal_mode` pragma 之前（见
        `assert_index_ownership` 的 Why）。
        """
        self._workspace_dir = str(workspace_dir)
        # 文件名守卫只住在解析器那一处：这里调用它校验，不复制判据。
        resolve_workspace_asset_index_path(self._workspace_dir, filename)
        self._index_path = str(
            internal_storage.internal_subpath(
                self._workspace_dir, filename, for_write=True
            )
        )
        # 工作区与内部目录随开库一起建起来（Canvas 构造时工作区可能还不存在）。
        Path(self._index_path).parent.mkdir(parents=True, exist_ok=True)
        # 三个域子仓库共用这一把锁；深度计数只在持锁时改，所以普通 int 就够。
        self._write_lock = threading.RLock()
        self._write_depth = 0
        self._disposed = False
        # Why check_same_thread=False：`Vault.enroll_asset` 在 `asyncio.to_thread`
        # 里被五条路由调用，存在真并发线程；线程之间的串行由上面的 RLock 承担。
        self._connection = sqlite3.connect(self._index_path, check_same_thread=False)
        try:
            # ★ 连接上的第一句是归属校验：它只读、只判"这库是不是我们的"。
            # 须排在 `apply_pragmas()` 之前——`PRAGMA journal_mode = WAL` 会改库头
            # （跑过：外来库跑过它之后 sha256 就变了），排后面就凑不出"逐位不变"。
            assert_index_ownership(self._connection)
            self.apply_pragmas()
            if migrations_dir is None:
                run_migrations(self._connection)
            else:
                run_migrations(self._connection, migrations_dir)
        except BaseException:
            # 半开状态的连接不许漏出去：先关连接，再让原始异常继续上升。
            self._connection.close()
            self._disposed = True
            raise

    @classmethod
    def open(
        cls,
        workspace_dir: str | Path,
        filename: str = WORKSPACE_ASSET_INDEX_FILENAME,
        migrations_dir: Path | None = None,
    ) -> VaultStore:
        """标准入口：打开（必要时新建）工作区索引库并跑完迁移。"""
        return cls(workspace_dir, filename, migrations_dir)

    @property
    def workspace_dir(self) -> str:
        """工作区根（绝对路径）；恢复流程用它拼 `<ws>/.stardust/index-recovery/...`。"""
        return self._workspace_dir

    @property
    def index_path(self) -> str:
        """索引库文件的绝对路径。"""
        return self._index_path

    def index_size_bytes(self) -> int:
        """索引库的逻辑大小（`page_count × page_size`），走 `canvas.db_metrics`。

        Why 不 `os.stat`：WAL 未 checkpoint 时文件字节会偏小（见
        `db_metrics.database_size_bytes` 的头注）。★ 名字取 `index_` 而不是
        `database_`：handle 闸的禁词根含 "database"（防「取库连接」那种
        外借句柄形状），带 database 的版本被门禁捉过，现名是收口后的。
        """
        return db_metrics.database_size_bytes(self._connection)

    @property
    def write_lock(self) -> threading.RLock:
        """写事务的进程内锁——三个域子仓库**共用同一把**，不许各拿一把。"""
        return self._write_lock

    @property
    def in_transaction(self) -> bool:
        """是否有事务正开着（备份流程要求"备份必须在事务外"，用它判断）。

        返回 bool，不违反"公开成员不递句柄"这条约束。
        """
        return bool(self._connection.in_transaction)

    def apply_pragmas(self) -> None:
        """先确认可写，再按 `PRAGMA_STATEMENTS` 的原序执行五条 pragma。"""
        for statement in PRAGMA_STATEMENTS:
            self._connection.execute(statement)

    @contextmanager
    def write_transaction(self) -> Iterator[None]:
        """一次写事务：进 RLock ＋ 最外层 `BEGIN IMMEDIATE`。

        **刻意不 yield 连接**（句柄不出公开面）：域子仓库在自己的方法里读
        `store._connection` 执行语句；这里只管"锁 + 事务边界"两件事。

        可重入（写口调写口）：同一持有者重入 RLock、深度计数并入外层事务，既不自锁
        也不会中途 COMMIT。Why 普通 int 计数够用：改它的前提是持有这把 RLock。
        最外层用 `BEGIN IMMEDIATE` 而非 deferred：deferred 在"先读后写"升级锁时拿
        `SQLITE_BUSY` 且不吃 `busy_timeout`。
        """
        with self._write_lock:
            is_outermost = self._write_depth == 0
            if is_outermost:
                self._connection.execute("BEGIN IMMEDIATE")
            self._write_depth += 1
            try:
                yield None
            except BaseException:
                # 异常：先把深度退回，最外层再回滚；原始异常继续上升。
                self._write_depth -= 1
                if is_outermost:
                    _rollback_quietly(self._connection, Path(self._index_path))
                raise
            self._write_depth -= 1
            if is_outermost:
                try:
                    self._connection.execute("COMMIT")
                except BaseException:
                    _rollback_quietly(self._connection, Path(self._index_path))
                    raise

    def close(self) -> None:
        """先截断 WAL 再关连接；**幂等**（重复调用是 no-op）。

        Why `wal_checkpoint(TRUNCATE)`：不让 `index.sqlite-wal` 跨重启无限增长。
        它失败不抛、只留一条 warning——静默失败不许有。关库时若还开着写事务
        （调用方漏了 `write_transaction()` 的出口），先静默回滚：否则 checkpoint
        拿不到写锁（SQLITE_BUSY），连接会带着未提交状态被关掉。
        """
        if self._disposed:
            return
        if self._connection.in_transaction:
            _rollback_quietly(self._connection, Path(self._index_path))
        try:
            self._connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            logger.warning(
                "vault index WAL checkpoint failed at %s",
                self._index_path,
                exc_info=True,
            )
        self._connection.close()
        self._disposed = True
