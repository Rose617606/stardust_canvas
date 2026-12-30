"""**归属校验**（P1 收口）：往一个"已存在的库"写任何东西之前，先确认它是**我们的库**。

## 为什么有这一层

**别人的库**（外来 schema，例如别的程序建的 `index.sqlite`）放到我们的库路径上时：
启动闸拆两段治不了它（开库前段只读文件系统、看不出库内 schema），而 `VaultStore.open()`
当场跑迁移 ⇒ 别人的库上被留下一个**空的 `schema_version`**（`run_migrations` 那句
`executescript` 的产物），抛出去的是 `MigrationFailedError`。按 `#64`「会丢数据的一分不让」，
**改动用户/别人的数据**这一条不能留。

★ **次序代价的读数**：
`sqlite3.connect` + 读 `sqlite_master` + `close` 之后，外来库的 size/sha256 **逐位不变**
（8192 B、sha256 前后相同）；但 `PRAGMA journal_mode = WAL`（`apply_pragmas` 的第一条）
**当场就改库头**（8192 B 但 sha256 变了）。⇒ 归属校验必须跑在 `apply_pragmas()`
**之前**，否则本包要治的那一格连"逐位不变"都拿不到。

★ **口径**：本包保证的是「**我们从不把自己的 schema 对象／行写进别人的库**」，
**不是**"一个字节都不写"——外来库自己就是 WAL 且带着没 checkpoint 的 `-wal` 时，拒绝退出会把
连接关掉，最后一条连接的关闭会触发 checkpoint（**它的**内容搬回主库，不是我们的东西）；这一格
已列为已知残差。判据里那句话仍然成立：**没有我们的对象、没有我们的行落进去**。

## 判据（"什么是我们的库"）

| # | 现场 | 判定 | 依据 |
|---|---|---|---|
| 1 | 库里没有任何非 SQLite 内置 schema 对象（SQLite 保留名 `sqlite_*` 按**字面前缀**摘掉） | **认作我们的**（没有可丢的东西；0 字节文件、全新库、`:memory:`） | 开库前段的判据：0 字节 + **非**历史画布是**放行**的 ⇒ 开库必须照常 |
| 2 | 有对象，且有 `schema_version` 表、列形状逐列等于我们的 journal DDL | **我们的**（半迁移的库也算：journal 是我们**第一个**建的东西） | 列形状就是 `_CREATE_SCHEMA_VERSION_SQL` 的 DDL 产出的形状 |
| 3 | 其余（有对象却没有我们的 journal 表 / 形状不符） | **不是我们的** ⇒ 抛 `MigrationFailedError` + `[workspace_database_not_ours]`，**不写任何我们的对象／行** | 身份断言（`assertOpenedWorkspaceIndex` 同槽位）**都要读库外的见证**、且按本侧次序在开库**前** ⇒ 库内这一格不由它管 |
| 3' | **连 schema 都读不出来**（不是 SQLite 文件 / 损坏） | 拒 **＋ 不写**，但错误类型**归 SQLite**（照旧 `sqlite3.DatabaseError`） | 旧路径本来就拒（`apply_pragmas()` 的 `journal_mode` 撞坏文件就抛、不写）；"我们的库被写坏"与"外来文件占了库名"在这条读数上无法分辨，而 `test_vault.py::test_索引坏了要响亮地失败` 钉着"SQLite 自己的类型" |

★ **一条踩过的坑（用例在下面）**：判据 1／3 的"非 SQLite 对象"**不许**写成 SQL 的
`name NOT LIKE 'sqlite_%'`——**`LIKE` 里的 `_` 是单字符通配符**，那个模式实际匹配"`sqlite` +
任意一个字符 + 任意尾巴" ⇒ 名字长成 `sqlitefoo` 这一族的**外来用户对象被整族漏掉**，只装这一族的
别人的库会被判成"空库、我们的"而**全量收编**。读数：
那种库 `open()` 没抛，**整库业务表与 journal 行写进了人家库**（8192 → 208896 字节）。
实现改成了**字面前缀**（`startswith`，没有通配符语义）；SQL 里的正确写法是 `NOT GLOB 'sqlite_*'`
（`GLOB` 里 `*` 才是通配符、`_` 是字面）。

**这一格的边界**：迁移入口 `run_migrations` 的既有步骤里**没有**这一道——
既有的先后是"先建 journal 再谈别的"。本实现比开库前段多一道**库内身份校验**，理由与撤法写在
`store.py` 的模块 docstring（差异说明那一节）。

## 与 0 字节那一格的先后（这条关系到 P6 的错误翻译面）

`empty-historical-index` 是**开库前段**（`preflight_index_files`）的拒启理由，
它在 `VaultStore.open()` **之前**跑 ⇒ 那一条链上永远是**闸先答**；本包的归属校验连第二个都排不上。
即便有人绕过闸直接开库：**0 字节文件（一个对象都没有）走的是判据 1 ⇒ 认作我们的、照常建**，
所以本校验**不会**抢在闸前面抛（用例 `test_the_zero_byte_cell_is_still_the_gate_s_verdict` 钉住）。

## 取证约定（★ 两条别混用）

- **回读已静默的现场**：一律 `immutable=1`（读数：只读打开 WAL 库也会动 `-shm` 的 mtime）——
  本文件里所有"回读那个库"的地方都走 `_read_only()`。
- ★ **判"这是不是我们的库"**：**不许**用 `immutable=1`——它**忽略 `-wal`**，会把"表只住在 `-wal`
  里"的外来库看成**空库**而放行（读数：同一份现场，普通连接读到 `[('table','assets')]`，
  `immutable=1` 读到 `[]`）。用例 `test_a_schema_that_lives_only_in_the_wal_is_still_refused` 钉住。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from canvas.vault_store import MigrationFailedError, VaultStore
from canvas.vault_store.recovery import (
    WorkspaceIndexRecoveryRequiredError,
    preflight_index_files,
)

# 包内其余名字一律按模块路径取（包内约定的第 2 条）
from canvas.vault_store.store import (
    INDEX_OWNERSHIP_MARKER,
    JOURNAL_COLUMN_SHAPE,
    _CREATE_SCHEMA_VERSION_SQL,
    resolve_workspace_asset_index_path,
)

# 画布夹具：带 `data.path` 的节点是"历史状态"的充分条件（开库前段的判定）——0 字节那一格要用它
HISTORICAL_CANVAS: dict[str, Any] = {"nodes": [{"data": {"path": "media/cover.png"}}]}
PLAIN_CANVAS: dict[str, Any] = {"nodes": []}

# 11 张业务表 + runner 自建的 `schema_version`（口径与 `test_vault_store_migrations.py` 同）
_EXPECTED_JOURNAL_ROWS = 1
_EXPECTED_BUSINESS_TABLE_COUNT = 12


# ---------------------------------------------------------------------------
# 夹具与取证小工具
# ---------------------------------------------------------------------------


def _workspace(tmp_path: Path, canvas: dict[str, Any] = PLAIN_CANVAS) -> Path:
    workspace = tmp_path / "ws"
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "canvas.json").write_text(json.dumps(canvas), encoding="utf-8")
    return workspace


def _index_path(workspace: Path) -> Path:
    return Path(resolve_workspace_asset_index_path(workspace))


def _make_index(workspace: Path, *statements: str) -> Path:
    """在库路径上手写一个"别人的库"（**从来不经过 `VaultStore`**）。"""
    index = _index_path(workspace)
    index.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(index)
    try:
        for statement in statements:
            connection.execute(statement)
        connection.commit()
    finally:
        connection.close()
    return index


def _fingerprint(path: Path) -> tuple[int, str]:
    """size ＋ sha256（判据①的"一个字节都没写"就靠这一对读数）。"""
    data = path.read_bytes()
    return (len(data), hashlib.sha256(data).hexdigest())


def _directory_entries(index: Path) -> list[str]:
    """库目录里的文件名（连侧车一起看：`-wal` / `-shm` 也是"留在人家旁边的东西"）。"""
    return sorted(entry.name for entry in index.parent.iterdir())


def _read_only(path: Path) -> sqlite3.Connection:
    """只读取证：`immutable=1`（不给它任何写的机会，也不建侧车）。"""
    return sqlite3.connect("file:" + path.as_posix() + "?immutable=1", uri=True)


def _tables(connection: sqlite3.Connection) -> list[str]:
    return sorted(
        row[0]
        for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
    )


# ---------------------------------------------------------------------------
# 判据 ①：外来 schema —— 抛明确错误，且一个字节都没被写
# ---------------------------------------------------------------------------


def test_a_foreign_index_is_refused_without_a_single_byte_being_written(
    tmp_path: Path,
) -> None:
    """★★ 主用例：别人的库（`assets` 表、没有我们的 journal）**一个字节都不许被写**。

    改坏了怎么红（三条一起看，缺一条就漏）：
    1. 校验没跑在 `apply_pragmas()` 之前 ⇒ sha256 变（`PRAGMA journal_mode = WAL` 改库头，
       取证读数：8192 B 不变但 sha256 变）；
    2. 校验没跑在 `executescript(_CREATE_SCHEMA_VERSION_SQL)` 之前 ⇒ size 变（8192 → 12288）
       且库里多出一张**空的 `schema_version`**（那正是校验缺位留下的物证）；
    3. 校验整个没加 ⇒ `MigrationFailedError` 仍然是抛的（迁移 1 撞 `assets`），但上面两条全红。
    """
    workspace = _workspace(tmp_path)
    index = _make_index(
        workspace, "CREATE TABLE assets(id TEXT)", "INSERT INTO assets VALUES ('theirs')"
    )
    before = _fingerprint(index)
    entries_before = _directory_entries(index)

    with pytest.raises(MigrationFailedError) as caught:
        VaultStore.open(workspace)

    assert INDEX_OWNERSHIP_MARKER in str(caught.value), (
        "拒开必须带自己的 marker（P6 靠它翻人话）：" + str(caught.value)
    )
    assert _fingerprint(index) == before, (
        "别人的库被写过了（size/sha256 有一项变了）——归属校验必须跑在任何写动作之前"
    )
    assert _directory_entries(index) == entries_before, (
        "库目录里多了/少了文件（侧车也是留在人家旁边的东西）"
    )

    # 用 immutable=1 回读：内容不变、**没有**那张空的 schema_version
    connection = _read_only(index)
    try:
        assert _tables(connection) == ["assets"], (
            "别人的库里出现了不属于它的表（空 schema_version 就是那一件物证）"
        )
        assert connection.execute("SELECT * FROM assets").fetchall() == [("theirs",)]
    finally:
        connection.close()


def test_the_migrations_entry_refuses_a_foreign_library_too(tmp_path: Path) -> None:
    """★ 落点：`run_migrations` **自己**也拦（不是只有 `VaultStore.open` 那条路）。

    给的是"绕过 store 直接调迁移入口"的包内接缝（测试与后续包都这么用）。这条钉住
    "在写 journal 之前"这句话真的落在 `run_migrations` 的第一句上。
    """
    from canvas.vault_store.store import run_migrations

    connection = sqlite3.connect(":memory:")
    try:
        connection.execute("CREATE TABLE assets(id TEXT)")
        connection.execute("INSERT INTO assets VALUES ('theirs')")
        connection.commit()
        with pytest.raises(MigrationFailedError) as caught:
            run_migrations(connection)
        assert INDEX_OWNERSHIP_MARKER in str(caught.value)
        assert _tables(connection) == ["assets"], (
            "迁移入口在拒绝之前动了库（journal 那句 executescript 抢先跑了）"
        )
    finally:
        connection.close()


def test_a_foreign_journal_shape_is_refused(tmp_path: Path) -> None:
    """有 `schema_version` 这张表、**形状不是我们的** ⇒ 同样拒（判据 3 的另一半）。

    改坏了怎么红：把判据写成"表名是 `schema_version` 就算自己人"⇒ 本用例红。
    （别人的迁移器重名是很常见的事：`version` / `applied_at` 这种列名满地都是。）
    """
    workspace = _workspace(tmp_path)
    index = _make_index(
        workspace,
        "CREATE TABLE schema_version(version TEXT, applied_at TEXT)",
        "INSERT INTO schema_version VALUES ('1.0.0', '2020-01-01')",
    )
    before = _fingerprint(index)

    with pytest.raises(MigrationFailedError) as caught:
        VaultStore.open(workspace)

    assert INDEX_OWNERSHIP_MARKER in str(caught.value)
    assert _fingerprint(index) == before
    connection = _read_only(index)
    try:
        assert _tables(connection) == ["schema_version"]
        assert connection.execute("SELECT * FROM schema_version").fetchall() == [
            ("1.0.0", "2020-01-01")
        ]
    finally:
        connection.close()


def test_a_library_whose_only_table_merely_looks_engine_owned_is_refused(
    tmp_path: Path,
) -> None:
    """★★ **`LIKE` 通配符陷阱的钉子**：只装一张 `sqlitefoo` 的外来库，必须被拒。

    **为什么它会漏**：判据里"摘掉 SQLite 保留名"那一句若写成 SQL 的 `name NOT LIKE 'sqlite_%'`，
    而 **`LIKE` 里的 `_` 是「单字符通配符」**（不是字面下划线）⇒ 那个模式实际匹配的是
    "`sqlite` + 任意一个字符 + 任意尾巴"。`sqlitefoo`（**不是**保留名，SQLite 允许建）于是被
    当成 SQLite 对象摘掉 ⇒ 判据 1 判成"空库、我们的" ⇒ **全量收编**。

    读数（针对旧写法）：这种库 `open()` **没抛**，
    **整库业务表与 journal 行写进了人家库**（8192 → 208896 字节），还多出 `-shm`/`-wal`。

    改坏了怎么红：把过滤写回 `LIKE 'sqlite_%'`（或任何带通配符语义的写法）⇒ 本用例红
    （不抛 ＋ 字节数暴涨）。旁证：同一条 SQL 换成 `NOT GLOB 'sqlite_*'` 就读得到它
    （`GLOB` 里 `*` 才是通配符、`_` 是字面）——旁证读数。
    """
    workspace = _workspace(tmp_path)
    index = _make_index(
        workspace,
        "CREATE TABLE sqlitefoo(id TEXT)",
        "INSERT INTO sqlitefoo VALUES ('theirs')",
    )
    before = _fingerprint(index)
    entries_before = _directory_entries(index)

    with pytest.raises(MigrationFailedError) as caught:
        VaultStore.open(workspace)

    assert INDEX_OWNERSHIP_MARKER in str(caught.value), (
        "只装 sqlitefoo 的库被当成'空库、我们的'了——引擎对象必须按**字面前缀**摘，"
        "不能用 LIKE 'sqlite_%'（里面 `_` 是通配符）：" + str(caught.value)
    )
    assert _fingerprint(index) == before, "人家的库被收编了（size/sha256 变了）"
    assert _directory_entries(index) == entries_before, "多出了我们的侧车"
    connection = _read_only(index)
    try:
        assert _tables(connection) == ["sqlitefoo"], "我们的业务表写进人家的库了"
        assert connection.execute("SELECT * FROM sqlitefoo").fetchall() == [("theirs",)]
    finally:
        connection.close()


def test_a_schema_that_lives_only_in_the_wal_is_still_refused(tmp_path: Path) -> None:
    """★★ **`immutable=1` 的陷阱**：schema 只住在 `-wal` 里时，本校验照样看得见、照样拒。

    造法：**留着那条建库的连接不关**（它是"活着的那条连接"）⇒ 关连接不会触发 checkpoint
    ⇒ 那张表**只**存在于 `-wal` 里（主库 4096 字节、`sqlite_master` 空）。这正好是拿
    `immutable=1` 去当归属判据会翻车的现场：`immutable=1` **忽略 `-wal`**，读到空 schema
    ⇒ 判据 1 放行 ⇒ **照样收编**（读数：同一份现场，普通连接读到 `[('table','assets')]`，
    `immutable=1` 读到 `[]`）。

    两段断言各钉一件事：
    1. **陷阱本身**：`_read_only()`（就是 `immutable=1`）在这份现场上读到**空** —— 所以它
       只配当"回读已静默的现场"的工具，**不配**判归属；
    2. **本校验的行为**：走 store 自己那条连接 ⇒ 看得见 `-wal` ⇒ 拒（marker 在），
       **且主库逐位不变**（活着的那条连接还在，关我们这条不是 last ⇒ 不触发 checkpoint）。

    本题只断**主库**的字节：`-wal`/`-shm` 是那个人家自己的侧车，本来就在那里。
    """
    workspace = _workspace(tmp_path)
    index = _index_path(workspace)
    index.parent.mkdir(parents=True, exist_ok=True)
    creator = sqlite3.connect(index)  # ★ 全程不关：它是"活着的那条连接"
    try:
        creator.execute("PRAGMA journal_mode = WAL")
        creator.execute("CREATE TABLE assets(id TEXT)")
        creator.execute("INSERT INTO assets VALUES ('theirs')")
        creator.commit()

        frozen = _read_only(index)  # immutable=1
        try:
            assert _tables(frozen) == [], (
                "这份现场的 schema 应该只在 -wal 里；若这里读到了表，说明它已被 checkpoint 回"
                "主库——那本用例的现场就造错了（不是本包的行为问题）"
            )
        finally:
            frozen.close()

        before = _fingerprint(index)
        with pytest.raises(MigrationFailedError) as caught:
            VaultStore.open(workspace)
        assert INDEX_OWNERSHIP_MARKER in str(caught.value), (
            "只在 -wal 里的 schema 没被看见 ⇒ 被当成空库收编了：" + str(caught.value)
        )
        assert _fingerprint(index) == before, "主库被写了（这条现场上它本该逐位不变）"
    finally:
        creator.close()


def test_a_file_that_is_not_a_database_at_all_keeps_the_engine_s_own_error(
    tmp_path: Path,
) -> None:
    """有内容但根本不是 SQLite 库（外来文件占了库名）⇒ 拒、且一个字节都不动 —— **但类型归 SQLite**。

    这一格看上去像"一个'有内容但不是库'的索引文件，本库同样看不出"。**核对后的事实是**：
    它**本来就**是拒的（旧路径 `apply_pragmas()` 的 `journal_mode` 一撞坏文件就抛，
    同样一个字节没写）——本包**有意不改它的错误类型**，两个理由：

    1. "我们的库被写坏了"与"外来文件占了库名"在这条读数上长得一模一样，换成归属 marker 就是
       把两件事说成一件；
    2. `test_vault.py::test_索引坏了要响亮地失败` 钉着"抛出的是**SQLite 自己的**
       `sqlite3.DatabaseError`"（那个文件不在本包可改范围）。

    ⇒ 这一格的判据是"**拒 ＋ 不写**"，**不在** `INDEX_OWNERSHIP_MARKER` 那一族里。
    改坏了怎么红：给这条读数套上归属 marker（或吞掉异常）⇒ 本用例与 `test_vault.py` 那条一起红。
    """
    workspace = _workspace(tmp_path)
    index = _index_path(workspace)
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_bytes(b"this is somebody else's file, not a database" * 4)
    before = _fingerprint(index)

    with pytest.raises(sqlite3.DatabaseError) as caught:
        VaultStore.open(workspace)

    assert not isinstance(caught.value, MigrationFailedError), (
        "这一格的错误类型归引擎（见 docstring 的两条理由），不许套归属 marker"
    )
    assert _fingerprint(index) == before
    assert _directory_entries(index) == ["index.sqlite"]


# ---------------------------------------------------------------------------
# 判据 ②：我们自己的库 —— 三条形态都不受影响
# ---------------------------------------------------------------------------


def test_the_adopted_journal_shape_is_the_one_we_actually_create(tmp_path: Path) -> None:
    """判据表的第 2 支不是凭空写的常量：**它必须等于我们真建出来的 journal 形状**。

    改坏了怎么红：`_CREATE_SCHEMA_VERSION_SQL` 的 DDL 改了（加列 / 换类型 / 换顺序）而
    `JOURNAL_COLUMN_SHAPE` 没跟着改 ⇒ 我们自己建的库会被自己判成"别人的库"，本用例红。
    """
    connection = sqlite3.connect(":memory:")
    try:
        connection.executescript(_CREATE_SCHEMA_VERSION_SQL)
        actual = tuple(
            (row[1], row[2].upper(), int(row[3]), int(row[5]))
            for row in connection.execute("PRAGMA table_info(schema_version)")
        )
        assert actual == JOURNAL_COLUMN_SHAPE, (
            "判据里的 journal 形状与真实 DDL 脱节了"
        )
    finally:
        connection.close()


def test_a_library_that_only_has_our_journal_is_adopted(tmp_path: Path) -> None:
    """★ **半迁移的库**（只有我们的 journal、零业务表）也算自己人 —— 不许误伤。

    这个形状是真会出现的：迁移 1 跑到一半失败/断电（`test_migration_failure_leaves_no_partial_state`
    钉的就是"失败留 schema_version、不留业务表"），下次开库必须能**接着跑完**。
    改坏了怎么红：把判据写成"必须能看见业务表"⇒ 这个库被当成外来库拒掉，业务无法自愈。
    """
    workspace = _workspace(tmp_path)
    index = _make_index(workspace, _CREATE_SCHEMA_VERSION_SQL)

    store = VaultStore.open(workspace)
    try:
        assert store._connection.execute(
            "SELECT count(*) FROM schema_version"
        ).fetchone()[0] == _EXPECTED_JOURNAL_ROWS
    finally:
        store.close()
    assert _index_path(workspace) == index


def test_reopening_our_own_library_is_unaffected(tmp_path: Path) -> None:
    """正常路径：建库 → 关库 → 再开。判据 2 走的是**真库**（有 1 行 journal）。"""
    first = VaultStore.open(_workspace(tmp_path))
    first.close()
    second = VaultStore.open(tmp_path / "ws")
    try:
        assert second._connection.execute(
            "SELECT count(*) FROM schema_version"
        ).fetchone()[0] == _EXPECTED_JOURNAL_ROWS
    finally:
        second.close()


# ---------------------------------------------------------------------------
# 判据 ③：全新库（文件不存在）照常建、照常迁移
# ---------------------------------------------------------------------------


def test_a_brand_new_library_is_created_and_migrated(tmp_path: Path) -> None:
    """文件不存在 ⇒ 照常建（判据 1：一个对象都没有 ⇒ 认作我们的）。"""
    workspace = _workspace(tmp_path)
    index = _index_path(workspace)
    assert not index.exists()

    store = VaultStore.open(workspace)
    try:
        assert index.is_file()
        assert store._connection.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchone()[0] == _EXPECTED_BUSINESS_TABLE_COUNT
        assert store._connection.execute(
            "SELECT count(*) FROM schema_version"
        ).fetchone()[0] == _EXPECTED_JOURNAL_ROWS
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 判据 ④：0 字节那一格 —— 与闸不冲突，谁先谁后写清
# ---------------------------------------------------------------------------


def test_an_empty_index_file_is_adopted(tmp_path: Path) -> None:
    """0 字节文件 ⇒ 判据 1（一个对象都没有）⇒ 认作我们的、照常建。

    为什么**必须**是"放行"而不是"拒"：开库前段的判据是
    `existing.size === 0 && canvasState(root).historical` ⇒ **空库 + 非历史画布是放行的**
    （用例 `test_..._is_allowed` 那一格），放行之后 P6 就要真的 `VaultStore.open()` 它。
    本校验若在这里抢先拒，那条"放行"的链当场断掉。
    """
    workspace = _workspace(tmp_path, PLAIN_CANVAS)
    index = _index_path(workspace)
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_bytes(b"")

    store = VaultStore.open(workspace)
    try:
        assert store._connection.execute(
            "SELECT count(*) FROM schema_version"
        ).fetchone()[0] == _EXPECTED_JOURNAL_ROWS
    finally:
        store.close()


def test_the_zero_byte_cell_is_still_the_gate_s_verdict(tmp_path: Path) -> None:
    """★★ **先后顺序的唯一钉子**：0 字节 + 历史画布 + 见证缺 ⇒ 仍是**闸**拒启，不是本校验。

    两段读一起看：
    1. **接线次序**：`preflight_index_files()`（开库前段）在 `VaultStore.open()` 之前跑
       ⇒ 它先答，答案是 `empty-historical-index`，库文件**仍是 0 字节**；
    2. **兜底次序**：即便直接开库（绕过闸），本校验对 0 字节文件走判据 1 ⇒ **不抛**归属错误
       ⇒ 拒启类型那一格不会被本包抢先（P6 的错误翻译面因此不用改）。
    """
    workspace = _workspace(tmp_path, HISTORICAL_CANVAS)
    index = _index_path(workspace)
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_bytes(b"")

    with pytest.raises(WorkspaceIndexRecoveryRequiredError) as caught:
        preflight_index_files(workspace)
    assert caught.value.reason == "empty-historical-index"
    assert index.stat().st_size == 0, "开库前段碰过库文件了"

    # 第 2 段：绕过闸直接开库 —— 本校验不许在这里抢答（它是"我们的空库"，不是外来库）
    store = VaultStore.open(workspace)
    try:
        assert store._connection.execute(
            "SELECT count(*) FROM schema_version"
        ).fetchone()[0] == _EXPECTED_JOURNAL_ROWS
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 给 P6 的契约 + 判据的诚实边界
# ---------------------------------------------------------------------------


def test_the_refusal_is_a_type_the_package_already_exports() -> None:
    """P6 的接线面：**不用新 import 任何东西**就能接住这条拒开。

    `canvas.vault_store` 的白名单（`__all__`）是精确枚举的（`test_vault_store_handle_gate.py`），
    包内也不许再声明新类（同一条门禁的哨兵断言）⇒ 本包**复用** `MigrationFailedError`，
    靠 marker `[workspace_database_not_ours]` 与"迁移真失败"区分。这条门禁在**外层**：
    `store.py` 一个类都没多加。
    """
    import canvas.vault_store as package
    import canvas.vault_store.store as store_module

    assert store_module.INDEX_OWNERSHIP_MARKER.startswith("[workspace_database_")
    assert store_module.INDEX_OWNERSHIP_MARKER.endswith("]")
    assert hasattr(package, "MigrationFailedError")
    assert issubclass(MigrationFailedError, Exception)
    assert "MigrationFailedError" in package.__all__


def test_a_foreign_library_that_mimics_our_journal_shape_is_the_known_residual(
    tmp_path: Path,
) -> None:
    """★ **判据的边界（如实说明）**：连 journal 形状都做得一模一样的外来库 ⇒ 认作自己人。

    那时拦下它的不再是归属校验，而是**迁移那一层的 fail-closed**（撞表 ⇒
    `MigrationFailedError` + `[workspace_database_migration_failed]`）。这条用例钉的是
    "别以为归属校验能兜住一切"——它兜的是"库内结构与我们**不像**"那一族，不是"长得一样但
    来历不明"那一族（后者要读库外见证，那是 `verify_index_identity` 的地盘）。
    """
    from canvas.asset_center.migrations import MIGRATION_FAILED_MARKER

    workspace = _workspace(tmp_path)
    _make_index(
        workspace,
        _CREATE_SCHEMA_VERSION_SQL,
        "CREATE TABLE assets(id TEXT)",
        "INSERT INTO assets VALUES ('theirs')",
    )

    with pytest.raises(MigrationFailedError) as caught:
        VaultStore.open(workspace)

    assert INDEX_OWNERSHIP_MARKER not in str(caught.value), (
        "这一格是「像到形状一样」的残余，不该被算成归属拒绝"
    )
    assert MIGRATION_FAILED_MARKER in str(caught.value)

    connection = _read_only(_index_path(workspace))
    try:
        assert connection.execute("SELECT * FROM assets").fetchall() == [("theirs",)]
    finally:
        connection.close()
