"""`text_document_versions` 域的存储子仓库。

**表的形状**：初始迁移
`src/canvas/vault_store/migrations/0001_stardust_vault.sql` 一次建出完整结构
（含 `restored_from_version_id` 列与资产外键）。读口、写口、未知键判定共用下面的
`_COLUMN_PAIRS` 一张表。

**这个类是什么**：句柄不外借的存储子仓库一族——**构造时注入 `VaultStore`**：
连接与锁都从它拿，语句走包内接缝 `store._connection`（私有）。**不提供**任何
返回连接 / 游标的公开成员。

**四条硬约定**：

1. **行副本不留**：读 = 一条 SELECT，零内存缓存；每次读都是一条 SELECT + 行映射。
2. **单一写口 = 整块替换**：`replace_all(rows)` 在一个写事务里"清空本表 + 逐行插入"，
   **只动自己的那张表**。今天两个调用方（`text_versions.py` 的 `_load_rows` →
   `set_text_versions` 那一族）本来就是"读整块 → 改 → 整块写回"；细粒度写语句的
   语义与事务边界由这个更小的写口承接（每次写各自是一个事务）。
   Why 必须先 DELETE 再 INSERT 而不是逐行 upsert：本表有一条**唯一部分索引**
   `idx_tdv_one_initial ON text_document_versions(asset_id) WHERE origin = 'initial'`
   （"每份文档至多一个自动基线"，由初始迁移 `0001_stardust_vault.sql` 建出）——逐行 upsert 会在"基线换人"那一步中途撞上它，
   整块清空再写不会。
3. **读也进同一把锁**：单连接 + `check_same_thread=False` ⇒ 连接是**共享**的
   （线程之间的串行由 `VaultStore.write_lock` 这把实例 `RLock` 承担）。
   整块替换的中间态是**空块**（DELETE 之后、INSERT 之前），读口不加锁就会
   让别的线程读到"我的版本全没了"。所以读口与写口共用 `store.write_lock`
   ——**这不是"顺手加锁"，是整块替换语义的一部分**。
4. **行的形状 = 今天 `vault.json` 里那张表的形状**（对外契约字节级不动）：
   驼峰键（与 `src/canvas/text_versions.py` 的 `row_to_version` 读的键名同一套），
   容器是**主键 → 行**的映射（今天 `vault.json` 的 `textVersions` 键就是
   `{id: {...}}`，见 `src/canvas/text_versions.py` 的 `_load_rows`）。映射只在
   **这一层的边界上做一次**（写口照旧用驼峰、列上蛇形）。

**记录（每条给依据）**：

- **`pinned` 是行上唯一一处类型转换**：行上 bool、列上 0/1（`CHECK (pinned IN (0, 1))`
  由初始迁移 `0001_stardust_vault.sql` 建出；`src/canvas/text_versions.py`
  的 `TextVersion.save` 行上写 `False`）⇒ 边界上双向转一次。
- **未知键拒绝，不做静默丢弃**：显式列名的 INSERT 看不见行上多出来的键——也就是无声
  丢字段。拒绝的理由与不猜默认值同源：**不在用户不知情时改他的数据**；版本行是用户
  显式数据。
- **`None` 与 `{}` 在库这一层不可区分**：`vault.json` 能分"键不存在"（前者）与
  "键是空对象"（后者），一张空表分不了。读口一律回 `{}`，`None` 只在**写口**保留
  （= 清空）。两个消费者本来就归一（`text_versions.py` 的 `_load_rows` 与
  `project_assets.py` 的 `load_anchor_rows` 都把非 Mapping 归一成 `{}`）。
- **校验只做引擎抓不住的那几格**：`NOT NULL` / `CHECK` / `UNIQUE` /
  外键一律**让引擎抛**（`sqlite3.IntegrityError` 原样出去，不翻译、不包装）；
  这一层只挡两件引擎抓不到的事——①未知键（会被静默丢弃）、②主键为 NULL
  （`id TEXT PRIMARY KEY` 在非 STRICT 表里**允许 NULL**，而
  `CHECK (length(id) > 0)` 在 NULL 上求值为 NULL ⇒ 也算过；空串两条都抓得住）。
- ★ **与兄弟文件有一处刻意的重复**：`_as_block` / `_encode_row` 与
  `project_anchors_repo.py` 里同名那对**同形**（差的是模块常量）。包边界是
  "P3 只新增四个文件"（新增 `text_versions_repo.py` /
  `project_anchors_repo.py` ＋ 各自测试），**共用的抽不出来**。
  ⚠️ **不许用"跨 import"去重**：那会让锚点域假性依赖版本域，而两个域被定成
  文件不相交的两个平行切片。撤法 = 解禁第五个文件时抽 `_row_contract.py`。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from canvas.vault_store.store import VaultStore

# 表名（`0005` 建，0006/0008/0009 重建；DDL 是列与约束的事实载体，见 `migrations/`）
TABLE_NAME = "text_document_versions"

# 落库前的契约拒绝都用这一条前缀（与 `src/canvas/vault_store/store.py` 的
# `_rollback_quietly` 那族 `[workspace_database_*]` 前缀同形）：调用方/迁移器要能从
# 消息里认出"这不是引擎抛的，是行形状不合契约"
ROW_CONTRACT_MARKER = "[text_version_row_contract]"

# (SQL 列, 行上的键)：一对一列名映射。顺序只决定生成的 SELECT / INSERT
# 中列的出现次序（两处都显式列清单，顺序不构成契约）。
# Why 收成一张表：边界上只映射一次且一眼能审；读（SELECT 列清单）、
# 写（INSERT 列清单）与未知键判定（键集合）都从它派生，不许各写一份。
_COLUMN_PAIRS: tuple[tuple[str, str], ...] = (
    ("id", "id"),
    ("asset_id", "assetId"),
    ("seq", "seq"),
    ("title", "title"),
    ("note", "note"),
    ("note_source", "noteSource"),
    ("content_hash", "contentHash"),
    ("content_bytes", "contentBytes"),
    ("stored_bytes", "storedBytes"),
    ("codec", "codec"),
    ("storage_kind", "storageKind"),
    ("object_state", "objectState"),
    ("base_version_id", "baseVersionId"),
    ("origin", "origin"),
    ("restored_from_version_id", "restoredFromVersionId"),
    ("node_id", "nodeId"),
    ("rel_path", "relPath"),
    ("pinned", "pinned"),
    ("created_at", "createdAt"),
)

# 主键：行上的键名与列名（两者同形，但分开写——读口回键、写口验键用的是不同的东西）
_PRIMARY_KEY = "id"
_PRIMARY_KEY_COLUMN = "id"

_KNOWN_KEYS: frozenset[str] = frozenset(key for _, key in _COLUMN_PAIRS)

# 列的 SELECT 清单**逐列写全**（不用 `SELECT *`）：迁移改列时，
# 显式清单会在读口当场报"没有这列"；`SELECT *` 则静默少一个键。
_SELECT_SQL = f"SELECT {', '.join(column for column, _ in _COLUMN_PAIRS)} FROM {TABLE_NAME}"

# 次序：`created_at DESC, seq DESC`；末尾补 `id` 只是给"同毫秒同 seq"的两行一个
# 确定次序——`UNIQUE (asset_id, seq)` 只在文档内唯一，跨文档不唯一。**次序不是契约**：
# 服务层每次都自己再排一次
# （`src/canvas/text_versions.py` 的 `TextVersion.list`，`(createdAt, seq)` 倒序）。
_ORDER_BY = "ORDER BY created_at DESC, seq DESC, id"

_DELETE_SQL = f"DELETE FROM {TABLE_NAME}"


def _encode_pinned(value: Any) -> int:
    """行上的 bool → 列上的 0/1（`CHECK (pinned IN (0, 1))` 只认这两个值）。

    Why 整数 `0`/`1` 也收：迁移器与旧调用方给的可能是整数；bool 是主路
    （`src/canvas/text_versions.py` 的 `TextVersion.save` 写 `False`）。
    其余类型**拒绝**——猜一个默认值就是无声改数据。
    """
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, int) and value in (0, 1):
        return value
    raise ValueError(
        f"{ROW_CONTRACT_MARKER} pinned must be a boolean or 0/1, got {value!r}"
    )


def _decode_pinned(column_value: Any) -> bool:
    """列上的 0/1 → 行上的 bool（`CHECK` 保证只可能是这两个值，别的按"没 pin"读）。"""
    return column_value == 1


# 需要转换的列：键 → 落库前的编码函数（读口反向的只有 `pinned`，就地写在 `rows()` 里）
_ENCODERS: dict[str, Callable[[Any], Any]] = {"pinned": _encode_pinned}


def _insert_sql(columns: tuple[str, ...]) -> str:
    """按**实际给出的键**拼 INSERT。

    Why 按行拼列清单（不是"固定全列 + 缺的填 None"）：缺的键要让**引擎套 DDL 的
    DEFAULT**（`title DEFAULT ''` / `origin DEFAULT 'manual'` / `pinned DEFAULT 0`，
    见迁移 `0001_stardust_vault.sql`），填 None 会撞 NOT NULL——那等于把
    DDL 里的默认值在 Python 里再维护一份，两份迟早漂。
    Why 拼接是安全的：列名只来自 `_COLUMN_PAIRS` 这些**模块常量**，值一律走
    参数绑定（`?`），调用方的字符串**永远不进 SQL 文本**。
    """
    placeholders = ", ".join("?" for _ in columns)
    return f"INSERT INTO {TABLE_NAME} ({', '.join(columns)}) VALUES ({placeholders})"


class TextVersionRepo:
    """`text_document_versions` 域的读写口（构造注入 `VaultStore`；**无缓存、无连接**）。

    可用成员只有 `rows()` 与 `replace_all()`（＋模块级常量 `TABLE_NAME` /
    `ROW_CONTRACT_MARKER`）。**公开面里没有任何一个返回连接 / 游标**——跨包门禁
    `tests/canvas/test_vault_store_handle_gate.py` 会**动态发现**本类并三层扫它
    （子仓库落地那一刻自动生效，谁都不用回来改门禁）。
    """

    def __init__(self, store: VaultStore) -> None:
        # 只留一个引用：连接、锁、事务边界**全在 store 上**。
        # 这里刻意不缓存任何一行（行副本不留）。
        self._store = store

    def rows(self) -> dict[str, dict[str, Any]]:
        """整块读（一条 SELECT）：`{id: 行}`，键名与今天 `vault.json` 的 `textVersions` 同形。

        空表回 `{}`（**不是 `None`**，理由见模块 docstring 的记录栏）。

        进 `store.write_lock`：单连接 + `check_same_thread=False` ⇒ 读与写共用一条连接，
        而整块替换的中间态是**空块**；不加锁就会读到别人的半截事务（模块 docstring 第 3 条）。
        """
        with self._store.write_lock:
            records = self._store._connection.execute(f"{_SELECT_SQL} {_ORDER_BY}").fetchall()
        block: dict[str, dict[str, Any]] = {}
        for record in records:
            row = {key: value for (_, key), value in zip(_COLUMN_PAIRS, record)}
            primary_key = row[_PRIMARY_KEY]
            # 防御：引擎允许 NULL 主键（模块 docstring 记录栏第 4 条），
            # 而 NULL 主键的行在映射里会变成一个 None 键——那是"库里出现了没有身份的
            # 数据"，只有绕过本类的写口才做得出来。宁可当场喊，不许静默塞进结果里。
            if not isinstance(primary_key, str) or primary_key == "":
                raise ValueError(
                    f"{ROW_CONTRACT_MARKER} {_PRIMARY_KEY_COLUMN} in the database is not a "
                    f"non-empty string ({primary_key!r}); the row has no identity"
                )
            # 列上 0/1 → 行上 bool（本域唯一一处读方向转换）
            row["pinned"] = _decode_pinned(row["pinned"])
            block[primary_key] = row
        return block

    def replace_all(self, rows: Mapping[str, Mapping[str, Any]] | None) -> None:
        """整块替换：`None` / `{}` = 清空；否则**只动本表**，一个事务里清空再写满。

        幂等（同输入同结果）；失败整批回滚（校验在开事务之前 ⇒ 校验不过时表一个字节没动；
        引擎在写到第 N 行时抛 ⇒ 事务把前 N-1 行也回滚）。
        """
        block = _as_block(rows)
        # 先把整批编码完（含校验），再开事务：校验不过时连 BEGIN 都不发
        prepared = [
            _encode_row(map_key, row, position=position)
            for position, (map_key, row) in enumerate(block.items())
        ]
        with self._store.write_transaction():
            self._store._connection.execute(_DELETE_SQL)
            for columns, parameters in prepared:
                self._store._connection.execute(_insert_sql(columns), parameters)


def _as_block(rows: Any) -> dict[str, Mapping[str, Any]]:
    """把整块入参收成 `{键: 行}`；`None` = 空块（= 清空，今天 `set_text_versions(None)` 的语义）。"""
    if rows is None:
        return {}
    if not isinstance(rows, Mapping):
        raise ValueError(
            f"{ROW_CONTRACT_MARKER} the block must be a mapping of id -> row or None, "
            f"got {type(rows).__name__}"
        )
    return dict(rows)


def _encode_row(
    map_key: Any, row: Any, *, position: int
) -> tuple[tuple[str, ...], tuple[Any, ...]]:
    """一行 → `(列清单, 参数)`。校验只做引擎抓不住的那几格（模块 docstring 记录栏）。"""
    if not isinstance(row, Mapping):
        raise ValueError(
            f"{ROW_CONTRACT_MARKER} row #{position} must be a mapping, "
            f"got {type(row).__name__}"
        )
    unknown = sorted(str(key) for key in set(row) - _KNOWN_KEYS)
    if unknown:
        raise ValueError(
            f"{ROW_CONTRACT_MARKER} row #{position} carries keys the table does not have "
            f"({', '.join(unknown)}); refusing to drop them silently "
            f"(rows must match the table's explicit column list)"
        )
    primary_key = row.get(_PRIMARY_KEY)
    if not isinstance(primary_key, str) or primary_key == "":
        raise ValueError(
            f"{ROW_CONTRACT_MARKER} row #{position} must carry a non-empty string "
            f"{_PRIMARY_KEY}, got {primary_key!r}"
        )
    if map_key != primary_key:
        raise ValueError(
            f"{ROW_CONTRACT_MARKER} 第 {position} 行挂在键 {map_key!r} 下，但它的 "
            f"{_PRIMARY_KEY} 是 {primary_key!r}；写入键与回读键"
            f"不一致"
        )
    columns: list[str] = []
    parameters: list[Any] = []
    for column, key in _COLUMN_PAIRS:
        if key not in row:  # 缺的键不写 ⇒ 引擎套 DDL 默认值（见 `_insert_sql`）
            continue
        columns.append(column)
        encoder = _ENCODERS.get(key)
        parameters.append(encoder(row[key]) if encoder is not None else row[key])
    return tuple(columns), tuple(parameters)
