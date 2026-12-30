"""`project_asset_anchors` 域的存储子仓库。

**表**：`project_asset_anchors`，DDL 见初始迁移
`src/canvas/vault_store/migrations/0001_stardust_vault.sql`。本仓库对它的
操作只有两种：整块读 `rows()`（一条显式列清单的 SELECT，次序见 `_ORDER_BY`）与
整块替换 `replace_all()`（一个写事务里清空本表 + 逐行 INSERT，只动本表）。

**这个类是什么**：包内接缝——构造时注入 `VaultStore`；连接、锁、事务边界全从它拿，
语句走包内接缝 `store._connection`。**公开面不提供句柄**：没有任何成员返回连接 /
游标。

**四条硬约定**（与 `text_versions_repo.py` 逐条同源，理由在那边写全了，这里只指路）：

1. **行副本不留**：读 = 一条 SELECT，零块级缓存。
2. **单一写口 = 整块替换**：`replace_all(rows)` 的语义与 `src/canvas/vault.py`
   的 `Vault.set_project_asset_anchors` 一致。两条约束由引擎守：
   ① `UNIQUE (asset_id, project_folder)`（唯一索引
   `idx_project_asset_anchors_identity`）⇒ 同身份只留一行；
   ② `created_at` 不参与覆盖 ⇒ 整块替换后每行带自己的时间戳，而
   "已有行保留原 `createdAt`"由调用方 `src/canvas/project_assets.py` 的
   `upsert_anchor` 负责（行上的 `createdAt` 由调用方给）。
3. **读也进同一把锁**：整块替换的中间态是空块，读口不加锁就会读到
   "我的账本全没了"。
4. **行的形状 = `vault.json` 里 `projectAssetAnchors` 那张表的形状**：
   驼峰键，容器是 `anchorRelPath → 行` 的映射
   （`src/canvas/project_assets.py` 的 `load_anchor_rows`）。

**记录（每条给依据）**：

- **本表没有外键**（DDL 全表零 `REFERENCES`）⇒ 与版本域不同，写锚点行**不需要**
  `assets` 里先有资产：账本记的是"哪个 assetId"这个**字符串**，不是一条被引擎
  钉住的引用（`assetId` 来自项目资产索引，可能来自另一台机器的 snowflake）。
- **未知键拒绝，不做静默丢弃**：INSERT 列清单是显式的，多出来的键不会进库
  ——无声丢字段，所以本层先拒绝。
- **`None` 与 `{}` 在库这一层不可区分**：写口把空值当清空，
  读口一律回 `{}`。
- **校验只做引擎抓不住的那几格**：`NOT NULL` / `CHECK (link_mode IN
  ('hardlink', 'copy'))` / `UNIQUE (asset_id, project_folder)` 一律让引擎抛；
  这一层只挡两件引擎抓不到的事——①未知键（会被静默丢弃）、②主键为 NULL
  （`anchor_rel_path TEXT PRIMARY KEY` 在非 STRICT 表里允许 NULL，`CHECK
  (length(anchor_rel_path) > 0)` 在 NULL 上求值为 NULL ⇒ 也算过）。
- ★ **与兄弟文件有一处刻意的重复**：`_as_block` / `_encode_row` 与
  `text_versions_repo.py` 里同名那对**同形**（差的是模块常量）。P3 的硬边界是
  只新增四个文件（`text_versions_repo.py` / `project_anchors_repo.py` ＋
  各自测试），**共用的抽不出来**。
  ⚠️ **不许用"跨 import"去重**：那会让锚点域假性依赖版本域，两者是文件不相交的
  两个平行切片。撤法 = 解禁第五个文件时抽 `_row_contract.py`。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from canvas.vault_store.store import VaultStore

# 表名（DDL 见 `src/canvas/vault_store/migrations/0001_stardust_vault.sql`）
TABLE_NAME = "project_asset_anchors"

# 落库前的契约拒绝都用这一条前缀（与 `[workspace_database_*]` 同族形状）
ROW_CONTRACT_MARKER = "[project_anchor_row_contract]"

# (SQL 列, 行上的键)：**顺序即 CREATE TABLE 的列序**，与
# `src/canvas/vault_store/migrations/0001_stardust_vault.sql` 对齐。
# Why 收成一张表：读（SELECT 列清单）、写（INSERT 列清单）与未知键判定
# 都从它派生，不许各写一份（边界上映射只做一次）。
_COLUMN_PAIRS: tuple[tuple[str, str], ...] = (
    ("anchor_rel_path", "anchorRelPath"),
    ("asset_id", "assetId"),
    ("project_folder", "projectFolder"),
    ("source_rel_path", "sourceRelPath"),
    ("src_ino", "srcIno"),
    ("src_size", "srcSize"),
    ("src_mtime_ms", "srcMtimeMs"),
    ("link_mode", "linkMode"),
    ("created_at", "createdAt"),
    ("updated_at", "updatedAt"),
)

# 主键：行上的键名与列名（两者同形，但分开写——读口回键、写口验键用的是不同的东西）
_PRIMARY_KEY = "anchorRelPath"
_PRIMARY_KEY_COLUMN = "anchor_rel_path"

_KNOWN_KEYS: frozenset[str] = frozenset(key for _, key in _COLUMN_PAIRS)

# 列的 SELECT 清单**逐列写全**（不用 `SELECT *`）：迁移改列时显式清单当场报错，
# `SELECT *` 则会静默少一个键。
_SELECT_SQL = f"SELECT {', '.join(column for column, _ in _COLUMN_PAIRS)} FROM {TABLE_NAME}"

# 整块读的次序固定为 `ORDER BY project_folder, asset_id`——本域唯一一条读次序。
_ORDER_BY = "ORDER BY project_folder, asset_id"

_DELETE_SQL = f"DELETE FROM {TABLE_NAME}"


def _insert_sql(columns: tuple[str, ...]) -> str:
    """按**实际给出的键**拼 INSERT。

    Why 按行拼列清单（不是"固定全列 + 缺的填 None"）：缺的键要让**引擎套 DDL 的
    DEFAULT**（`link_mode` 列默认 `'hardlink'`），填 None 会撞 NOT NULL
    ——那等于在 Python 里再维护一份 DDL 默认值，两份迟早漂。
    Why 拼接是安全的：列名只来自 `_COLUMN_PAIRS` 这些**模块常量**，值一律走参数绑定。
    """
    placeholders = ", ".join("?" for _ in columns)
    return f"INSERT INTO {TABLE_NAME} ({', '.join(columns)}) VALUES ({placeholders})"


class ProjectAnchorRepo:
    """`project_asset_anchors` 域的读写口（构造注入 `VaultStore`；**无缓存、无连接**）。

    可用成员只有 `rows()` 与 `replace_all()`（＋模块级常量 `TABLE_NAME` /
    `ROW_CONTRACT_MARKER`）。**公开面里没有任何一个返回连接 / 游标**——跨包门禁
    `tests/canvas/test_vault_store_handle_gate.py` 会**动态发现**本类并三层扫它。
    """

    def __init__(self, store: VaultStore) -> None:
        # 只留一个引用：连接、锁、事务边界全在 store 上。
        # 刻意不缓存任何一行——行副本不留。
        self._store = store

    def rows(self) -> dict[str, dict[str, Any]]:
        """整块读（一条 SELECT）：`{anchorRelPath: 行}`，与今天 `vault.json` 的
        `projectAssetAnchors` 同形。空表回 `{}`（**不是 `None`**，见模块 docstring）。

        进 `store.write_lock`：单连接 ⇒ 读与写共用一条连接，而整块替换的中间态是空块；
        不加锁就会读到别人的半截事务（模块 docstring 第 3 条）。
        """
        with self._store.write_lock:
            records = self._store._connection.execute(f"{_SELECT_SQL} {_ORDER_BY}").fetchall()
        block: dict[str, dict[str, Any]] = {}
        for record in records:
            row = {key: value for (_, key), value in zip(_COLUMN_PAIRS, record)}
            primary_key = row[_PRIMARY_KEY]
            # 防御：引擎允许 NULL 主键（见模块 docstring 的校验条目）⇒ 宁可当场喊
            if not isinstance(primary_key, str) or primary_key == "":
                raise ValueError(
                    f"{ROW_CONTRACT_MARKER} {_PRIMARY_KEY_COLUMN} in the database is not a "
                    f"non-empty string ({primary_key!r}); the row has no identity"
                )
            block[primary_key] = row
        return block

    def replace_all(self, rows: Mapping[str, Mapping[str, Any]] | None) -> None:
        """整块替换：`None` / `{}` = 清空；否则**只动本表**，一个事务里清空再写满。

        幂等（同输入同结果）；失败整批回滚（校验在开事务之前；引擎在写到第 N 行时抛
        ⇒ 事务把前 N-1 行也回滚）。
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
    """把整块入参收成 `{键: 行}`；`None` = 空块（= 清空，今天
    `set_project_asset_anchors(None)` 的语义）。"""
    if rows is None:
        return {}
    if not isinstance(rows, Mapping):
        raise ValueError(
            f"{ROW_CONTRACT_MARKER} the block must be a mapping of anchorRelPath -> row "
            f"or None, got {type(rows).__name__}"
        )
    return dict(rows)


def _encode_row(
    map_key: Any, row: Any, *, position: int
) -> tuple[tuple[str, ...], tuple[Any, ...]]:
    """一行 → `(列清单, 参数)`。校验只做引擎抓不住的那几格（见模块 docstring 的校验条目）。"""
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
        parameters.append(row[key])
    return tuple(columns), tuple(parameters)
