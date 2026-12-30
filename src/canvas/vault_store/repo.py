"""`assets` 域的存储内核：只负责 `assets` 表与标签名册这一键的读写。

## 接口约定

1. **连接与锁都从注入的 `VaultStore` 取**：本模块不建立 SQLite 连接，公开成员
 不返回连接或游标；读口也进同一把可重入锁，避免共享连接被两个线程同时 step。
2. **不保留行副本**：实例只持有 `_store`，每次读都是一条 SELECT 加行到字典的映射。
3. **域边界**：`text_document_versions` / `project_asset_anchors` 由兄弟仓库负责；
 本模块只管 `assets` 与标签名册，且 `commit_changes` 的行与名册必须在同一个事务里。

## 行与列

- `id` / `path` / `status`：同名列；`status` 缺值取列默认 `'active'`。
- `fileSize` 对应 `size`；`time` 对应 `created_at`，行上是定宽 ISO 文本、列上是 epoch ms，
 只在边界转换。
- `mtime_ms` / `dev_id` / `inode` / `birthtime_ms` / `quick_hash` / `mime_type` /
 `name` / `metadata` / `updated_at` / `candidate_asset_id` / `candidate_path` /
 `soft_deleted_at`：同名列；`metadata` 是 JSON 文本。
- `type` 不是列，而是 `metadata` JSON 里的保留键 `__type`；读口把它从用户可见的
 metadata 里剥掉。另一个保留键是 `__blobRef`，读口同样剥掉。
- `full_hash` / `width` / `height` / `duration_ms` 列存在，但本层当前不写值，保持 NULL。

## 写入与兼容口径

- 部分行（例如文本资产的八键形状）由本模块补 NOT NULL 列：`size`/`mtime_ms` 补 0，
 `name` 取 `basename(path)`，`updated_at` 取 `created_at`，`status` 取 `'active'`；
 `created_at` 本身不兜底，缺值会明确抛出约束错误。
- `insert_row_and_persist` 对主键/唯一冲突回 `False` 且不改行；与“连 NOT NULL
 违例也忽略”的宽松语义不同，本层让约束错误显式抛出。
- `move_row_to_path` 只换 `path` 与 `name`，不改 `updated_at`；`touch_modified` 的时钟
 由调用方传入，便于测试与上层注入。
- `path_taken` 查未过滤软删的路径表：软删的行仍占着原路径；`move_row_to_path` 的旧路径
 定位也不过滤软删，避免同一路径被重复占用。
- 读口对坏 `metadata` 回空对象并记一条警告；对坏 `created_at` 直接抛出时间错误，
 因为列类型是整数，读不出来说明库已被写坏，不做静默兜底。
- 读口吐出全部契约键：SQL NULL 映射为 `None`，`metadata` 映射为 `{}`；缺键会让调用方
 更容易触发 `KeyError`。`type` 不做按扩展名的回退，回退留在上层的资产信息投影里。
- 本层不做工作区相对路径校验；唯一路径闸在上层，`path=""` 这类坏值由上层拒绝。

## 公开成员

```text
AssetRepo(store: VaultStore)
 ├─ 事务/原子口：write_transaction · path_taken(relative_path) -> bool
 ├─ 读（十二条）：get · get_by_path · get_by_path_unfiltered · list_all · list_active
 │ list_missing · list · count_active · find_hash_size_match
 │ rows_tagged_with · snapshot · canvas_tags
 └─ 写（十六条）：ensure_enrolled · insert_row_and_persist · mark_soft_deleted · mark_missing
 mark_active · rebind_to_orphan · set_candidate · clear_candidate
 clear_candidate_refs · merge_missing_with_candidate
 update_fingerprint · touch_modified · move_row_to_path · delete_row_by_path
 commit_changes · set_canvas_tags
```
"""

from __future__ import annotations

import json
import logging
import math
import posixpath
import re
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator, Literal, Mapping, Sequence

from canvas.vault_store.store import VaultStore

logger = logging.getLogger(__name__)

# ── 表与键────────────────────────────────

# 表名与 schema 的 `CREATE TABLE assets` 对齐
ASSETS_TABLE = "assets"
# 表名与 schema 的 `CREATE TABLE workspace_meta` 对齐
WORKSPACE_META_TABLE = "workspace_meta"
# 标签名册的保留键：名册整体存成一坨 JSON，不拆表。写它走 UPSERT，读它用 `getMeta`。
TAG_REGISTRY_META_KEY = "canvas_tag_registry.v2"

# 行上 `type` 在 `metadata` JSON 里的保留键。
META_TYPE_KEY = "__type"
# 另一个保留键。本层当前没有写入路径，但读口要把它和 `__type` 一起剥掉。
META_BLOB_REF_KEY = "__blobRef"
RESERVED_METADATA_KEYS: frozenset[str] = frozenset({META_BLOB_REF_KEY, META_TYPE_KEY})

# `status` 的两个取值（schema 的 `NOT NULL DEFAULT 'active'`；`missing` 由
# 第四阶段写入、第五阶段撤回）。与 `Vault` 的同名常量同值，后续可从本模块导入。
ASSET_STATUS_ACTIVE = "active"
ASSET_STATUS_MISSING = "missing"

# 行上的键。`ASSET_FIELD_SIZE` / `ASSET_FIELD_CREATED_AT` 是两个
# **改名映射**：在这层做一次映射，别处不再存同值两份。
ASSET_FIELD_SIZE = "fileSize"
ASSET_FIELD_CREATED_AT = "time"
ASSET_FIELD_STATUS = "status"
ASSET_FIELD_MTIME_MS = "mtime_ms"
ASSET_FIELD_DEV_ID = "dev_id"
ASSET_FIELD_INODE = "inode"
ASSET_FIELD_BIRTHTIME_MS = "birthtime_ms"
ASSET_FIELD_MIME_TYPE = "mime_type"
ASSET_FIELD_UPDATED_AT = "updated_at"
ASSET_FIELD_CANDIDATE_ASSET_ID = "candidate_asset_id"
ASSET_FIELD_CANDIDATE_PATH = "candidate_path"
ASSET_FIELD_SOFT_DELETED_AT = "soft_deleted_at"

# ── ★ `fields` 入参的驼峰键（**与 `ASSET_FIELD_*` 不是同一个键空间**）──────────
#
# `ASSET_FIELD_*` 是**行上**给外部读的键（`fileSize` / `time` / `birthtime_ms` …）；
# 这一组是**写口入参** `fields` 的驼峰键。`Vault` 的写口族 `mark_active` /
# `rebind_to_orphan` / `update_fingerprint` 保持同样的输入形状，写口的 `fields`
# 照旧 `mtimeMs`/`devId`/`birthtimeMs`/`quickHash`/`mimeType`。
# 两组里 `birthtime` 恰好**同名不同形**：入参是 `birthtimeMs`，行上是 `birthtime_ms`。
#
# ★ **打回-1 的根因就是两者混用**：
# 全参支从 `fields` 里读蛇形 `birthtime_ms` ⇒ 永远取不到值 ⇒ 把 identity 列写成 `NULL`
# （复核 A/B 跑过：同一份 fields，`Vault` 写 `1234567890`、`AssetRepo` 写 `None`）。
# ⇒ **守则**：凡从 `fields` 取值，只许走这一组常量；凡映射行/列，只许走 `ASSET_FIELD_*`。
FIELD_PATH = "path"
FIELD_SIZE = "size"
FIELD_NAME = "name"
FIELD_MTIME_MS = "mtimeMs"
FIELD_DEV_ID = "devId"
FIELD_INODE = "inode"
FIELD_BIRTHTIME_MS = "birthtimeMs"
FIELD_QUICK_HASH = "quickHash"
FIELD_MIME_TYPE = "mimeType"

# `mark_active` / `rebind_to_orphan` 两支的判据键。
# ★ 两集的差别是**照旧**的：`mark_active` 判据多一个 `name`，`rebind_to_orphan` 不判它
# ——不然"只有 stat 信息的调用方"会被判成全参支（phase2 一定带 name）。
# ⚠️ **这一组里的 `birthtime` 用的是行上的蛇形常量**（`ASSET_FIELD_BIRTHTIME_MS`，不是上面
# 那个驼峰常量）：当前 `Vault` 的判据集就是这么写的。本包照旧当前口径，
# 差别、可达性与撤法已记录。
_FINGERPRINT_KEYS_MARK_ACTIVE: tuple[str, ...] = (
    FIELD_NAME,
    ASSET_FIELD_BIRTHTIME_MS,
    FIELD_QUICK_HASH,
    FIELD_MIME_TYPE,
)
_FINGERPRINT_KEYS_REBIND: tuple[str, ...] = (
    ASSET_FIELD_BIRTHTIME_MS,
    FIELD_QUICK_HASH,
    FIELD_MIME_TYPE,
)

# `move` 的三格判别联合。做成常量是为了让测试与 P5 的映射
# 都指同一个元组，而不是各自写字符串。
ROW_MOVE_KINDS: tuple[str, ...] = ("moved", "no-such-row", "path-taken")

# 唯一的"往外扔"的时间 reason。取值是机器可读串，
# 调用方按它分支。
ASSET_TIME_REASON_NOT_CANONICAL = "asset-time-not-canonical-iso"
ASSET_TIME_REASON_NOT_EPOCH_MS = "asset-time-not-epoch-ms"

# 定宽形状：`new Date.toISOString` = 四位年 + 三位毫秒 + `Z`；
# `_now_iso` 写的就是它，`asset_info._CANONICAL_TIME_RE` 是同一条判据。
# Why 本模块自己写一份而不 import `asset_info` 那一份：`asset_info` → `canvas.vault`，
# 而 P5 之后 `canvas.vault` → 本模块 ⇒ 借它会构成环。一行正则的两份，代价明确。
_CANONICAL_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
_ISO_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"
# 时间换算的基准（整数运算，不经 float：`timestamp * 1000` 在毫秒边界上会因浮点
# 舍入把 `.789` 截成 `788`，那是该口径那条"按字节相等"要挡的东西）。
_EPOCH = datetime(1970, 1, 1)

# SQLite 的约束错误名（Python 3.11+ 的 `sqlite3.IntegrityError.sqlite_errorname`）。
# Why 要分拣：该口径 说 `insert_row_and_persist` 遇**冲突**回 `False`，而 该口径 说
# `NOT NULL` **让引擎抛**——两种都落在 `IntegrityError` 上，不分拣就会把"这行根本
# 写不进去"误报成"路径被占了"。
_ROW_CONFLICT_ERROR_NAMES: frozenset[str] = frozenset(
    {"SQLITE_CONSTRAINT_UNIQUE", "SQLITE_CONSTRAINT_PRIMARYKEY"}
)

# ── SQL──────────────

# 行契约覆盖的 17 列（含 `soft_deleted_at` 与两列候选）。**显式列清单**替代 `SELECT *`：
# 行契约是固定键集；`SELECT *` 会让新增列自动漏进行里（D10 会静默失真）。
_ASSET_COLUMNS: tuple[str, ...] = (
    "id",
    "path",
    "status",
    "size",
    "mtime_ms",
    "dev_id",
    "inode",
    "birthtime_ms",
    "quick_hash",
    "mime_type",
    "name",
    "metadata",
    "created_at",
    "updated_at",
    "candidate_asset_id",
    "candidate_path",
    "soft_deleted_at",
)

_SELECT_COLUMNS = ", ".join(_ASSET_COLUMNS)
_INSERT_COLUMNS = ", ".join(_ASSET_COLUMNS)
_INSERT_PLACEHOLDERS = ", ".join("?" for _ in _ASSET_COLUMNS)

# `INSERT INTO assets (…) VALUES (…)`：列清单与占位符一一对应；
# 冲突不忽略——**按 errorname 分拣**（见 `_ROW_CONFLICT_ERROR_NAMES`）：
# 唯一/主键冲突回 `False`，其余约束错误照抛。
INSERT_ROW_SQL = (
    f"INSERT INTO {ASSETS_TABLE} ({_INSERT_COLUMNS}) VALUES ({_INSERT_PLACEHOLDERS})"
)
# `upsertStmt` 按字面的冲突目标：**`ON CONFLICT (path)`**。
INSERT_ROW_OR_IGNORE_SQL = f"{INSERT_ROW_SQL} ON CONFLICT (path) DO NOTHING"

# 三条按路径的语句（`selectByPathStmt` / `selectByPathUnfilteredStmt`
# / `upsertStmt` 那条的读回）。
SELECT_BY_PATH_SQL = f"SELECT {_SELECT_COLUMNS} FROM {ASSETS_TABLE} WHERE path = ?"
SELECT_BY_PATH_UNFILTERED_SQL = SELECT_BY_PATH_SQL
SELECT_BY_PATH_NOT_SOFT_DELETED_SQL = (
    f"SELECT {_SELECT_COLUMNS} FROM {ASSETS_TABLE} WHERE path = ? AND soft_deleted_at IS NULL"
)
# `selectByIdStmt`——★**故意不过滤软删**（撤销窗口里还要解析得出 id）。
SELECT_BY_ID_SQL = f"SELECT {_SELECT_COLUMNS} FROM {ASSETS_TABLE} WHERE id = ?"
# `selectAllStmt` / `selectActiveStmt` / `selectMissingStmt`
SELECT_ALL_SQL = (
    f"SELECT {_SELECT_COLUMNS} FROM {ASSETS_TABLE} "
    "WHERE soft_deleted_at IS NULL ORDER BY path"
)
SELECT_ACTIVE_SQL = (
    f"SELECT {_SELECT_COLUMNS} FROM {ASSETS_TABLE} "
    "WHERE status = ? AND soft_deleted_at IS NULL ORDER BY path"
)
SELECT_MISSING_SQL = SELECT_ACTIVE_SQL
# `selectByIdStmt` 的次序版——
# ★不过滤软删。
SELECT_LIST_SQL = f"SELECT {_SELECT_COLUMNS} FROM {ASSETS_TABLE} ORDER BY created_at, id"
# `countActiveStmt`
COUNT_ACTIVE_SQL = (
    f"SELECT COUNT(*) AS c FROM {ASSETS_TABLE} "
    "WHERE status = ? AND soft_deleted_at IS NULL"
)
# `findHashSizeMatchStmt`：四道判据 + `ORDER BY id LIMIT 1` 的确定性
SELECT_HASH_SIZE_MATCH_SQL = (
    f"SELECT {_SELECT_COLUMNS} FROM {ASSETS_TABLE} "
    "WHERE quick_hash = ? AND size = ? AND status = ? AND id != ? "
    "AND soft_deleted_at IS NULL ORDER BY id LIMIT 1"
)
# `rows_tagged_with` 走那条"先按列筛、再 Python 侧过滤"
SELECT_WITH_METADATA_SQL = (
    f"SELECT {_SELECT_COLUMNS} FROM {ASSETS_TABLE} WHERE metadata IS NOT NULL"
)
# 一次遍历取全表
SELECT_SNAPSHOT_SQL = f"SELECT {_SELECT_COLUMNS} FROM {ASSETS_TABLE}"

# `markSoftDeletedStmt`
MARK_SOFT_DELETED_SQL = f"UPDATE {ASSETS_TABLE} SET soft_deleted_at = ? WHERE path = ?"
# `markMissingStmt`
MARK_MISSING_SQL = f"UPDATE {ASSETS_TABLE} SET status = ?, updated_at = ? WHERE id = ?"
# `mark_active` + `clear_candidate` 合成一条：末态与
# "一条 UPDATE 再一条清候选"逐格相同，且**一次语句**就够（不必两个事务边界）。
MARK_ACTIVE_SQL = (
    f"UPDATE {ASSETS_TABLE} SET status = ?, path = ?, size = ?, mtime_ms = ?, dev_id = ?, "
    "inode = ?, updated_at = ?, candidate_asset_id = NULL, candidate_path = NULL WHERE id = ?"
)
# `markActiveFullStmt` 的同一支再加四格
MARK_ACTIVE_FULL_SQL = (
    f"UPDATE {ASSETS_TABLE} SET status = ?, path = ?, size = ?, mtime_ms = ?, dev_id = ?, "
    "inode = ?, updated_at = ?, candidate_asset_id = NULL, candidate_path = NULL, "
    "birthtime_ms = ?, quick_hash = ?, mime_type = ?, name = ? WHERE id = ?"
)
# `rebind_to_orphan` 的三段（`mark_active` 支 + 那条 name UPDATE +
# `clear_candidate`）合成一条；与 `mark_active` 的差别是 **name 无条件在 SET 里**。
REBIND_TO_ORPHAN_SQL = (
    f"UPDATE {ASSETS_TABLE} SET status = ?, path = ?, name = ?, size = ?, mtime_ms = ?, "
    "dev_id = ?, inode = ?, updated_at = ?, candidate_asset_id = NULL, "
    "candidate_path = NULL WHERE id = ?"
)
REBIND_TO_ORPHAN_FULL_SQL = (
    f"UPDATE {ASSETS_TABLE} SET status = ?, path = ?, name = ?, size = ?, mtime_ms = ?, "
    "dev_id = ?, inode = ?, updated_at = ?, candidate_asset_id = NULL, "
    "candidate_path = NULL, birthtime_ms = ?, quick_hash = ?, mime_type = ? WHERE id = ?"
)
# `setCandidateStmt` / `clearCandidateStmt`
SET_CANDIDATE_SQL = (
    f"UPDATE {ASSETS_TABLE} SET candidate_asset_id = ?, candidate_path = ?, "
    "updated_at = ? WHERE id = ?"
)
CLEAR_CANDIDATE_SQL = (
    f"UPDATE {ASSETS_TABLE} SET candidate_asset_id = NULL, candidate_path = NULL, "
    "updated_at = ? WHERE id = ?"
)
# ★ **`clear_candidate_refs`**——候选合并流补的第九条语句：
# 唯一的差别是 `WHERE` 落在**列**上（"谁指着这个候选"）而不是 `id` 上。那一列的
# `REFERENCES assets(id) ON DELETE SET NULL`只在**候选行被删**时
# 把指针置 NULL、且**不碰** `candidate_path`（冗余那一格留在那儿，见
# `test_candidate_pointer_is_guarded_by_the_engine_foreign_key`）——所以这一条仍然要在
# 删行**之前**跑：两列一起清 + 那一行的 `updated_at` 盖章，就是这个次序
#。
CLEAR_CANDIDATE_REFS_SQL = (
    f"UPDATE {ASSETS_TABLE} SET candidate_asset_id = NULL, candidate_path = NULL, "
    "updated_at = ? WHERE candidate_asset_id = ?"
)
# `deleteByIdStmt`——候选合并流里那一格。今天公开面没有
# `delete_by_id` 这个口（按路径那条 `delete_row_by_path` 覆盖了同族的调用面），这一条
# 只被 `merge_missing_with_candidate` 用：它手里握的是**候选行的 id**，不是路径。
DELETE_BY_ID_SQL = f"DELETE FROM {ASSETS_TABLE} WHERE id = ?"
# `mergeMetadataStmt`——`mergeMissingImpl` 那一步。
MERGE_METADATA_SQL = f"UPDATE {ASSETS_TABLE} SET metadata = ?, updated_at = ? WHERE id = ?"
# `asset_dependencies` 的两次去重 ＋ 两次改写——候选合并流的**血缘面**：
# 候选的出边（`child_id = 候选`）改指 survivor（missing 行）、入边（`parent_id = 候选`）同样改指；
# 与 survivor 那边**重复**的（同 child/parent、role、input_index）先删掉再改。
#
# ★ 次序：必须排在**删候选行之前**（本模块那个事务里排在最前）。`child_id` 上是
# `ON DELETE CASCADE`、`parent_id` 上是 `ON DELETE SET NULL`
# ——候选行一删，出边整行消失、入边被置空，这两条 UPDATE 就再也找不到该改的行。
# 表与写入者都在 schema 里；那条 INSERT 已上线。漏跑这四句 = 合并**静默毁血缘**。
#
# ★ 「先去重、再改」是固定次序：先删重复、再改指。`input_index IS NULL` 那一格
# UNIQUE 拦不住重复（SQLite 把 NULL 当互异，schema 的注释自己写着这件事），
# 所以那两串 `IS` 比较是**NULL 安全**的必需写法。
DEPENDENCY_DEDUP_CHILD_SQL = (
    "DELETE FROM asset_dependencies"
    "\n   WHERE child_id = ?"
    "\n     AND EXISTS ("
    "\n       SELECT 1 FROM asset_dependencies AS ad"
    "\n       WHERE ad.child_id = ?"
    "\n         AND (ad.parent_id IS asset_dependencies.parent_id)"
    "\n         AND ad.role     = asset_dependencies.role"
    "\n         AND (ad.input_index IS asset_dependencies.input_index)"
    "\n     )"
)
DEPENDENCY_REWRITE_CHILD_SQL = "UPDATE asset_dependencies SET child_id = ? WHERE child_id = ?"
DEPENDENCY_DEDUP_PARENT_SQL = (
    "DELETE FROM asset_dependencies"
    "\n   WHERE parent_id = ?"
    "\n     AND EXISTS ("
    "\n       SELECT 1 FROM asset_dependencies AS ad"
    "\n       WHERE ad.parent_id = ?"
    "\n         AND ad.child_id = asset_dependencies.child_id"
    "\n         AND ad.role     = asset_dependencies.role"
    "\n         AND (ad.input_index IS asset_dependencies.input_index)"
    "\n     )"
)
DEPENDENCY_REWRITE_PARENT_SQL = "UPDATE asset_dependencies SET parent_id = ? WHERE parent_id = ?"
# `applyMergeFromCandidateStmt`逐列照旧，**少三列**：结尾那三格
# `width = COALESCE(?, width)` / `height` / `duration_ms` 在本仓**列在、值不写**
# ——媒体信息走同一个事务里那次 metadata 合并。
# `candidate_asset_id` / `candidate_path` 两支都在 SET 里清掉。
APPLY_MERGE_FROM_CANDIDATE_SQL = (
    f"UPDATE {ASSETS_TABLE} SET status = ?, path = ?, name = ?, size = ?, mtime_ms = ?, "
    "dev_id = ?, inode = ?, birthtime_ms = ?, quick_hash = ?, mime_type = ?, "
    "candidate_asset_id = NULL, candidate_path = NULL, updated_at = ? WHERE id = ?"
)
# `updateFingerprintStmt`——三格必须一起
UPDATE_FINGERPRINT_SQL = (
    f"UPDATE {ASSETS_TABLE} SET size = ?, mtime_ms = ?, quick_hash = ?, "
    "updated_at = ? WHERE id = ?"
)
# `touchUpdatedAtStmt`——★**不碰 `quick_hash`**（哈希留给对账）
TOUCH_MODIFIED_SQL = f"UPDATE {ASSETS_TABLE} SET size = ?, mtime_ms = ?, updated_at = ? WHERE id = ?"
# `updatePathStmt`**去掉 `updated_at`** 那一列（记录差异 R1）
MOVE_ROW_SQL = f"UPDATE {ASSETS_TABLE} SET path = ?, name = ? WHERE id = ?"
# `deleteByPathStmt`——★软删的行也删
DELETE_BY_PATH_SQL = f"DELETE FROM {ASSETS_TABLE} WHERE path = ?"
# `commit_changes` 的整行替换
COMMIT_ROW_SQL = (
    f"UPDATE {ASSETS_TABLE} SET status = ?, size = ?, mtime_ms = ?, dev_id = ?, inode = ?, "
    "birthtime_ms = ?, quick_hash = ?, mime_type = ?, name = ?, metadata = ?, created_at = ?, "
    "updated_at = ?, candidate_asset_id = ?, candidate_path = ?, soft_deleted_at = ? WHERE id = ?"
)
# `setMeta` 的 UPSERT / `deleteMeta`
UPSERT_META_SQL = (
    f"INSERT INTO {WORKSPACE_META_TABLE} (key, value) VALUES (?, ?) "
    "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
)
DELETE_META_SQL = f"DELETE FROM {WORKSPACE_META_TABLE} WHERE key = ?"
SELECT_META_SQL = f"SELECT value FROM {WORKSPACE_META_TABLE} WHERE key = ?"


# ── 时间那一格：ISO 定宽串 ↔ epoch ms──────────────


class AssetTimeError(ValueError):
    """行上的时间或列里的时间不成形状。

 **具名 reason**：调用方按 `reason` 分支——P6 的迁移器按它
 决定"整批不搬 + 抛具名 reason"，而不是静默取当下。
 """

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(f"[{reason}] {detail}")
        self.reason = reason
        self.detail = detail


def iso_to_epoch_ms(value: Any) -> int:
    """定宽 ISO（`Z` ＋ 三位毫秒）→ epoch 毫秒整数；不成形状就抛（记录差异 R5）。

 两道闸：先验形状（`_CANONICAL_ISO_RE`），再交给 `strptime` 验日历——形状对而日历
 非法的（`2026-02-29`、13 月）在这一步现形。两道闸共用同一个 reason（处置相同：
 整批拒搬），调用方不必细分。
 换算全程整数、不走 `datetime.timestamp()`：后者经 float，毫秒边界上会把 `.789`
 舍成 `788`，而口径要求"存 ms 再渲回 ISO 与原串**按字节相等**"。
 """
    if not isinstance(value, str) or not _CANONICAL_ISO_RE.match(value):
        raise AssetTimeError(
            ASSET_TIME_REASON_NOT_CANONICAL,
            f"asset row time must be the canonical fixed-width ISO form "
            f"(Z + three fractional digits), got {value!r}",
        )
    try:
        instant = datetime.strptime(value, _ISO_FORMAT)
    except ValueError as error:
        raise AssetTimeError(
            ASSET_TIME_REASON_NOT_CANONICAL,
            f"asset row time is not a real instant: {value!r} ({error})",
        ) from error
    delta = instant - _EPOCH
    return (delta.days * 86_400 + delta.seconds) * 1000 + delta.microseconds // 1000


def epoch_ms_to_iso(milliseconds: Any) -> str:
    """epoch 毫秒整数 → 定宽 ISO（`Z` ＋ 三位毫秒）。

 只收 `int`，且**明确拒收 `bool`**（它是 `int` 的子类，`True` 会被悄悄渲成 1 ms）。
 其余非整数不兜底：列上这一格读不出整数说明库被写坏了，猜一个时刻只会掩盖损坏。
 """
    if not isinstance(milliseconds, int) or isinstance(milliseconds, bool):
        raise AssetTimeError(
            ASSET_TIME_REASON_NOT_EPOCH_MS,
            f"asset column created_at must be an epoch-ms integer, got {milliseconds!r}",
        )
    instant = _EPOCH + timedelta(milliseconds=milliseconds)
    return f"{instant.isoformat(timespec='milliseconds')}Z"


def iso_round_trips(value: Any) -> bool:
    """`ISO → ms → ISO` 是否与原串**按字节相等**？只回 bool，不抛。

 迁移器拿它当"这一行能不能搬"的判据：不可往返不是异常态，而是拒绝搬运的理由，
 所以时间错误在这里归一成 `False`，处置留给调用方。
 """
    try:
        return epoch_ms_to_iso(iso_to_epoch_ms(value)) == value
    except AssetTimeError:
        return False


# ── 判别联合──────────────


@dataclass(frozen=True)
class EnrollRowOutcome:
    """`ensure_enrolled` 的两格：那一行 ＋ 这次是新建还是命中已有。

 P5 把它映成 `vault.EnrollOutcome.enrolled(outcome.row, inserted=outcome.inserted)`——
 `rejected` 那一支是**校验管线**的产物（realpath / 重试 / 指纹），不在本口（记录差异 R7）。
 """

    row: dict[str, Any]
    inserted: bool


@dataclass(frozen=True)
class RowMoveOutcome:
    """`move_row_to_path` 的三格判别联合。

 `path-taken` 是**逐口约定**：改名路由 `warn + return`，
 对账相位体才抛⇒ 本口返回 outcome，把处置留给调用方。
 """

    kind: Literal["moved", "no-such-row", "path-taken"]
    row: dict[str, Any] | None = None

    @classmethod
    def moved(cls, row: Mapping[str, Any]) -> "RowMoveOutcome":
        return cls(kind="moved", row=dict(row))

    @classmethod
    def no_such_row(cls) -> "RowMoveOutcome":
        return cls(kind="no-such-row")

    @classmethod
    def path_taken(cls) -> "RowMoveOutcome":
        return cls(kind="path-taken")


@dataclass(frozen=True)
class AssetSnapshot:
    """某一刻的资产表两个视图，**取自同一次遍历**。

 两张表里同一行是**同一个对象**：P5 用一次 `deepcopy` 拷二元组时，memo 会让两份
 视图继续共用副本（那正是 `Vault.snapshot` 依赖的性质）。
 """

    by_id: dict[str, dict[str, Any]]
    by_path: dict[str, dict[str, Any]]


# ── 行 ↔ 列的两个映射（边界，只做一次）────────────────────────────────


def _floor_ms(value: Any) -> int | None:
    """把 `fields.mtimeMs` 向下取整成毫秒整数（对应 `Math.floor`）；`None` 原样回。

 Why 本模块自己写一份：P5 之后 `canvas.vault` 依赖本模块，反向借会成环。
 `int()` 对负数向零截断、与 `Math.floor` 的向负方向不同；时间戳语境按 `Math.floor`
 的语义走，用 `math.floor`。
 """
    if value is None:
        return None
    return int(math.floor(float(value)))


# ── 身份两列（`dev_id` / `inode`）的 64 位有符号归一──────
#
# **要治的那一格**：Windows 上 `os.stat.st_dev` / `.st_ino` 是**无符号 64 位**标识
# （CPython 3.12+ 走 `FILE_ID_INFO`，`VolumeSerialNumber` 是 `ULONGLONG`）。本机实测：
# `D:` 卷文件的 `st_dev = 14305908622088735039`（= `0xC688CC1888CC093F`），超过 int64
# 上界 `2**63 - 1`；原样绑进 `dev_id INTEGER` 会抛
# `OverflowError: Python int too large to convert to SQLite INTEGER`。后果实打实：
# 本机 `D:` 卷上每条真资产行都带这个值 ⇒ 迁移搬不动、连入册都进不去。
#
# **为什么需要这一支**：libuv 给的 `stat.dev` 是**32 位卷序列号**：同一台机器、
# 同一个文件，`node -e "fs.statSync(p).dev"` = **2295073087**，而 Python 读出来是
# 14305908622088735039 ⇒ 越过 int64。这是平台差异，不是实现遗漏。
#
# **映射**：二补数环绕——写侧 `v > 2**63 - 1` 且 `v < 2**64` ⇒ 存 `v - 2**64`；
# 读侧 `v < 0` ⇒ 折回 `v + 2**64`。它在 `[0, 2**64)` 上是**双射**（信息不丢，且不影响
# `idx_assets_dev_inode`：schema 里索引只按值分组），并且**只在越界那一侧生效**——
# C: 卷今天的正常值（本机实测 `618880080935130978`，在 int64 内）逐字节不动。
#
# ⚠️ **一处如实的边界**：列里凡出现负数，一律按"环绕过的无符号值"读回。OS 给不出负的
# `dev`/`ino`，本仓写口也只在越界时写负数 ⇒ 今天没有第二个来路；手工改过的库会按无符号
# 解释读出（读-改-写**稳定**：写回去仍是同一个列值，不会来回漂）。
# **撤法** = 删掉这两个帮手及其全部调用点（回到"越界就抛 `OverflowError`"那一格）。
_SQLITE_INT64_MAX = 2**63 - 1
_UINT64_RANGE = 2**64


def _identity_value_to_column(value: Any) -> Any:
    """行上的身份值 → 列值：无符号 64 位里越过 int64 的值按二补数环绕，其余原样。"""
    if (
        isinstance(value, int)
        and not isinstance(value, bool)
        and _SQLITE_INT64_MAX < value < _UINT64_RANGE
    ):
        return value - _UINT64_RANGE
    # 非 int / bool / <= int64 上界 / >= 2**64 都原样交出去：连 64 位都装不下的值由
    # 迁移器在**规划期**另做具名拒绝（`migrate.py` 的 `asset-integer-out-of-range`），
    # 本口让它照旧走到引擎的 `OverflowError`。
    return value


def _identity_value_from_column(value: Any) -> Any:
    """列值 → 行上的身份值：负值（环绕过的记号）折回无符号那一侧，其余原样。"""
    if isinstance(value, int) and not isinstance(value, bool) and value < 0:
        return value + _UINT64_RANGE
    return value


def _split_metadata(raw: Any) -> tuple[dict[str, Any], Any]:
    """`metadata` 列值 → `(用户可见的 metadata, type)`，保留键剥掉。

 三格：NULL / 空串 → `{}`；JSON 解不出来 → `{}`（记 warn）；解出来却不是
 对象 → `{}`（记 warn）。`__type` 只认字符串，其余（数字 / null / 缺失）都当"没有类型"。
 """
    if raw is None or (isinstance(raw, str) and raw == ""):
        return {}, None
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            logger.warning("asset row metadata is not valid JSON; reading it as an empty object")
            return {}, None
    else:
        parsed = raw
    if not isinstance(parsed, dict):
        logger.warning("asset row metadata is not a JSON object; reading it as an empty object")
        return {}, None
    visible = {
        key: value for key, value in parsed.items() if key not in RESERVED_METADATA_KEYS
    }
    stored_type = parsed.get(META_TYPE_KEY)
    return visible, stored_type if isinstance(stored_type, str) else None


def _row_from_record(record: Mapping[str, Any]) -> dict[str, Any]:
    """一条 `SELECT` 出来的列字典 → 行契约的 dict。**键序照 `_enroll` 的落盘序**
（读口原样吐出，D10）。

 契约键一个不少：SQL NULL → `None`；`metadata` → `{}`；`type` → `__type`（缺失为
 `None`）。`created_at` 走 `epoch_ms_to_iso`、**不兜底**——读不出整数说明库已写坏。
 """
    visible_metadata, embedded_type = _split_metadata(record["metadata"])
    return {
        "id": record["id"],
        "path": record["path"],
        "type": embedded_type,
        "name": record["name"],
        ASSET_FIELD_CREATED_AT: epoch_ms_to_iso(record["created_at"]),
        ASSET_FIELD_SIZE: record["size"],
        "quick_hash": record["quick_hash"],
        "metadata": visible_metadata,
        ASSET_FIELD_STATUS: record["status"],
        ASSET_FIELD_MTIME_MS: record["mtime_ms"],
        # 身份两列读回时折环绕（见 `_identity_value_from_column` 的 Why）
        ASSET_FIELD_DEV_ID: _identity_value_from_column(record["dev_id"]),
        ASSET_FIELD_INODE: _identity_value_from_column(record["inode"]),
        ASSET_FIELD_BIRTHTIME_MS: record["birthtime_ms"],
        ASSET_FIELD_MIME_TYPE: record["mime_type"],
        ASSET_FIELD_UPDATED_AT: record["updated_at"],
        ASSET_FIELD_CANDIDATE_ASSET_ID: record["candidate_asset_id"],
        ASSET_FIELD_CANDIDATE_PATH: record["candidate_path"],
        ASSET_FIELD_SOFT_DELETED_AT: record["soft_deleted_at"],
    }


def _metadata_column_text(metadata: Any, asset_type: Any) -> str:
    """`metadata` 行值 ＋ 行上的 `type` → `metadata` **列的文本**（JSON）。

 `_columns_from_row` 与候选合并口共用这一份：剥保留键、塞 `__type`、`json.dumps`
 三件事只写一遍，两处各写迟早漂（工程规范 #4）。
 三格：`None` → `{}`；`Mapping` → 剥保留键；其余打一条 warn、按 `{}` 处理。
 `type` 的写侧判据照 `pickMetadata` 的真值判断——**非空字符串才写** `__type`：
 空串不写，因为读回的上层把 `isinstance(str)` 当"有存储值"，写一个 `""` 会挡住按扩展名
 派生的回退（比不写更糟）。读侧"只认 str"与写侧"非空才写"判据不同，这是既定契约。
 """
    if metadata is None:
        payload: dict[str, Any] = {}
    elif isinstance(metadata, Mapping):
        payload = {
            key: value for key, value in metadata.items() if key not in RESERVED_METADATA_KEYS
        }
    else:
        logger.warning(
            "ignoring asset metadata that is not a JSON object: %r", type(metadata).__name__
        )
        payload = {}
    if isinstance(asset_type, str) and asset_type != "":
        payload[META_TYPE_KEY] = asset_type
    return json.dumps(payload, ensure_ascii=False)


def _columns_from_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """行契约的 dict → 列值。**NOT NULL 列在这里兜底**（记录差异 R4），其余照旧。

 兜底四格（来路见下）：`status` ← 列默认 `'active'`；`size` / `mtime_ms` ← `0`
 （早前这两格不存在，`0` 是"还没有指纹"的诚实值）；`name` ← `basename(path)`
 （仅当缺值且 `path` 是非空字符串）；`updated_at` ← 缺则取 `created_at` 的毫秒值
 （入册那一刻两者同值）。`created_at` **不兜底**——缺了就让它抛 NOT NULL。
 """
    path = row.get("path")
    status = row.get(ASSET_FIELD_STATUS)
    size = row.get(ASSET_FIELD_SIZE)
    mtime_ms = row.get(ASSET_FIELD_MTIME_MS)
    name = row.get("name")
    created_at = row.get(ASSET_FIELD_CREATED_AT)
    updated_at = row.get(ASSET_FIELD_UPDATED_AT)

    created_at_ms = None if created_at is None else iso_to_epoch_ms(created_at)
    if updated_at is None:
        # `created_at: ts2, updated_at: ts2`——入册那一刻两者同值。
        updated_at = created_at_ms
    if name is None and isinstance(path, str) and path != "":
        name = posixpath.basename(path)

    return {
        "id": row.get("id"),
        "path": path,
        "status": ASSET_STATUS_ACTIVE if status is None else status,
        "size": 0 if size is None else size,
        "mtime_ms": 0 if mtime_ms is None else mtime_ms,
        # 身份两列落库前归一（见 `_identity_value_to_column` 的 Why）
        "dev_id": _identity_value_to_column(row.get(ASSET_FIELD_DEV_ID)),
        "inode": _identity_value_to_column(row.get(ASSET_FIELD_INODE)),
        "birthtime_ms": row.get(ASSET_FIELD_BIRTHTIME_MS),
        "quick_hash": row.get("quick_hash"),
        "mime_type": row.get(ASSET_FIELD_MIME_TYPE),
        "name": name,
        "metadata": _metadata_column_text(row.get("metadata"), row.get("type")),
        "created_at": created_at_ms,
        "updated_at": updated_at,
        "candidate_asset_id": row.get(ASSET_FIELD_CANDIDATE_ASSET_ID),
        "candidate_path": row.get(ASSET_FIELD_CANDIDATE_PATH),
        "soft_deleted_at": row.get(ASSET_FIELD_SOFT_DELETED_AT),
    }


def _is_row_conflict(error: sqlite3.IntegrityError) -> bool:
    """这条 `IntegrityError` 是"行被占了"（UNIQUE / 主键），还是别的（NOT NULL / FK）？

 判据是 `sqlite_errorname`（Python 3.11+ 提供；本仓 venv = 3.12.9）。取不到这个名字时
 **保守地判"不是冲突"**：让异常抛出去，好过把"写不进去"误报成"路径被占了"。
 """
    return getattr(error, "sqlite_errorname", "") in _ROW_CONFLICT_ERROR_NAMES


class AssetRepo:
    """`assets` 域（＋标签名册那一键）的存储内核。

 实例只带 `_store` 一个字段：**零内存副本**。每条读 ＝ 一条 SELECT ＋
 `_row_from_record` 映射；每条写包在 `store.write_transaction`（`RLock` ＋
 `BEGIN IMMEDIATE`，D4 ＋ D6）里。

 **锁分两层**（记录差异 R6）：公开口一律进 `store.write_lock`（共享连接的串行点），
 写口再叠一层事务；读口**不开事务**——单条 SELECT 自身就是一个一致性点，
 开事务只会在读多时把写挡在门外。
 """

    def __init__(self, store: VaultStore) -> None:
        # Why 只收 store、不收工作区路径：连接与锁都从 store 取；本类既不开库，
        # 也不碰盘——"盘上有没有这个文件"属于 `Vault.unique_path` 的另一半。
        self._store = store

    # ── 事务边界那个口（`unique_path` 的"查 + 插"要靠它同拍）──────────────

    def write_transaction(self) -> Any:
        """借用 `store.write_transaction`：一个可重入的「`RLock` ＋ `BEGIN IMMEDIATE`」块。

 约定 末点名的那处 TOCTOU（`unique_path` 的"先查再用"）靠它收口：
 **查（`path_taken`）与插（`insert_row_and_persist`）必须落在同一个 with 块**，
 否则两个并发创建会各自查到"这个路径没人用"。调用方形状：

 ```python
 with self._repo.write_transaction:
 chosen = self._unique_path_locked(name) # 盘 + `path_taken`
 ...写文件...
 self._repo.insert_row_and_persist(row)
 ```

 ★ **两条守则**：

 1. **嵌套不是 savepoint**：内层 `with` 只做深度计数，回滚发生在**最外层**。
 内层出错**要么整段抛出去、要么别吞**——"内层抛了、外层 `except` 掉继续走"
 会把内层**已执行的写一起提交**（复核真跑过这一格）。
 2. **关库前先静默写者**：`store.close` 不拿这把锁。另一线程持写事务时关库 ⇒
 写侧 `COMMIT` 抛 `sqlite3.ProgrammingError`、那次写**丢掉**（复核 B3，日志里
 有 `vault index rollback failed`）⇒ 关机路径必须先确认没有在途写，再 `close`。
 """
        return self._store.write_transaction()

    def path_taken(self, relative_path: Any) -> bool:
        """表里有没有这一行。

 ★ 查的是**未过滤软删**的路径表（记录差异 R2）：软删的行仍占着原路径，所以算
 taken。"盘上有没有这个文件"那一半归 `Vault.unique_path`（本层不碰盘）。
 """
        if not isinstance(relative_path, str) or relative_path == "":
            return False
        with self._store.write_lock:
            return self._select_row_by_path(relative_path) is not None

    # ── 读口────────────────────────

    def get(self, asset_id: Any) -> dict[str, Any] | None:
        """按 **id** 查；★**软删的行查得到**。"""
        if not isinstance(asset_id, str):
            return None
        with self._store.write_lock:
            record = self._select_row_by_id(asset_id)
        if record is None:
            return None
        return _row_from_record(record)

    def get_by_path(self, posix_relative_path: Any) -> dict[str, Any] | None:
        """按路径查，**看不见软删的行**。"""
        if not isinstance(posix_relative_path, str):
            return None
        with self._store.write_lock:
            record = self._select_row_by_path(posix_relative_path, not_soft_deleted=True)
        if record is None:
            return None
        return _row_from_record(record)

    def get_by_path_unfiltered(self, posix_relative_path: Any) -> dict[str, Any] | None:
        """按路径查，**看得见软删的行**。"""
        if not isinstance(posix_relative_path, str):
            return None
        with self._store.write_lock:
            record = self._select_row_by_path(posix_relative_path)
        if record is None:
            return None
        return _row_from_record(record)

    def list_all(self) -> list[dict[str, Any]]:
        """软删之外的全部行，按 `path` 排。"""
        with self._store.write_lock:
            records = self._query_all(SELECT_ALL_SQL, ())
        return [_row_from_record(record) for record in records]

    def list_active(self) -> list[dict[str, Any]]:
        """`status='active'` 且没软删的行，按 `path` 排。"""
        with self._store.write_lock:
            records = self._query_all(SELECT_ACTIVE_SQL, (ASSET_STATUS_ACTIVE,))
        return [_row_from_record(record) for record in records]

    def list_missing(self) -> list[dict[str, Any]]:
        """`status='missing'` 且没软删的行，按 `path` 排。"""
        with self._store.write_lock:
            records = self._query_all(SELECT_MISSING_SQL, (ASSET_STATUS_MISSING,))
        return [_row_from_record(record) for record in records]

    def list(self) -> list[dict[str, Any]]:
        """全部行（**含软删**），按 `created_at, id` 排。

 整数序与 `time` 字符串的字典序给出同一顺序，**当且仅当**每一行的 `time` 都是那个
 定宽形状——这正是 `iso_to_epoch_ms` 严格的意义。
 """
        with self._store.write_lock:
            records = self._query_all(SELECT_LIST_SQL, ())
        return [_row_from_record(record) for record in records]

    def count_active(self) -> int:
        """`active` 且没软删的条数——比率闸的分母。"""
        with self._store.write_lock:
            row = self._store._connection.execute(
                COUNT_ACTIVE_SQL, (ASSET_STATUS_ACTIVE,)
            ).fetchone()
        if row is None:
            return 0
        return int(row[0])

    def find_hash_size_match(
        self, quick_hash: Any, size: Any, exclude_id: Any
    ) -> dict[str, Any] | None:
        """`(quick_hash, size)` 相同、`active`、没软删、**不是自己**的第一条（按 id）。

 `quick_hash` 非字符串 / 空串直接回 `None`（引的 `quick_hash = ?` ＋ 行为本体；
 空串写进 `= ?` 时按 NULL 处理，而 `= NULL` 恒假）。

 ★ 非字符串的 `exclude_id` 折成**空串**：SQL 的 `id != NULL` 恒为 NULL（等于把所有人
 都排除掉），空串是一个真实 id 取不到的值，用它把"`exclude_id=None` 时**一个都不
 排除**"这条语义对齐。
 """
        if not isinstance(quick_hash, str) or quick_hash == "":
            return None
        excluded = exclude_id if isinstance(exclude_id, str) else ""
        with self._store.write_lock:
            record = self._query_one(
                SELECT_HASH_SIZE_MATCH_SQL,
                (quick_hash, size, ASSET_STATUS_ACTIVE, excluded),
            )
        if record is None:
            return None
        return _row_from_record(record)

    def rows_tagged_with(self, tag_id: Any) -> list[dict[str, Any]]:
        """打了这个标签的资产行。

 两道照旧：先 `WHERE metadata IS NOT NULL`，再在 Python 侧按 `tagIds` 过滤
 （读不成对象的行不算、list 里非字符串的项不算）。
 """
        if not isinstance(tag_id, str):
            return []
        with self._store.write_lock:
            records = self._query_all(SELECT_WITH_METADATA_SQL, ())
        matched: list[dict[str, Any]] = []
        for record in records:
            metadata, _asset_type = _split_metadata(record["metadata"])
            tag_ids = metadata.get("tagIds")
            if not isinstance(tag_ids, list):
                continue
            if tag_id not in [value for value in tag_ids if isinstance(value, str)]:
                continue
            matched.append(_row_from_record(record))
        return matched

    def snapshot(self) -> AssetSnapshot:
        """**一次遍历同时产出两张表**：同一行在两张表里是同一个对象。"""
        with self._store.write_lock:
            records = self._query_all(SELECT_SNAPSHOT_SQL, ())
        by_id: dict[str, dict[str, Any]] = {}
        by_path: dict[str, dict[str, Any]] = {}
        for record in records:
            row = _row_from_record(record)
            by_id[row["id"]] = row
            by_path[row["path"]] = row
        return AssetSnapshot(by_id=by_id, by_path=by_path)

    def canvas_tags(self) -> Any:
        """名册那一键的**原样**内容；没有这一键回 `None`。

 坏名册怎么判由 `tag_registry.parse_persisted_registry` 负责——这里只做 JSON 解码；
 解不出来就把**原串**交上去给它判（判坏名册是它的活，多一个错误类型只会让"谁是
 权威"分裂）。
 """
        with self._store.write_lock:
            row = self._store._connection.execute(
                SELECT_META_SQL, (TAG_REGISTRY_META_KEY,)
            ).fetchone()
        if row is None or row[0] is None:
            return None
        raw = row[0]
        try:
            return json.loads(raw)
        except ValueError:
            logger.warning(
                "%s meta value is not valid JSON; handing the raw value to the tag layer",
                TAG_REGISTRY_META_KEY,
            )
            return raw

    # ── 写口：入册两件 ────────────────────────────────────────────────

    def ensure_enrolled(self, row: Mapping[str, Any]) -> EnrollRowOutcome:
        """`ensureEnrolledTx`：upsert ＋ **回读**，同一个事务。

 `ON CONFLICT (path) DO NOTHING` ⇒ 路径被占时是 no-op，回读给的是**既有那一行**
 （`inserted=False`）；回读走 **unfiltered**。读不到 ⇒ 抛。
 """
        with self._store.write_transaction():
            columns = _columns_from_row(row)
            values = tuple(columns[name] for name in _ASSET_COLUMNS)
            inserted = self._store._connection.execute(
                INSERT_ROW_OR_IGNORE_SQL, values
            ).rowcount > 0
            record = self._select_row_by_path(columns["path"])
            if record is None:
                raise RuntimeError(
                    f"AssetRepo.ensure_enrolled: row vanished after upsert: {columns['path']!r}"
                )
            return EnrollRowOutcome(row=_row_from_record(record), inserted=inserted)

    def insert_row_and_persist(self, row: Mapping[str, Any]) -> bool:
        """插一行；**主键 / 唯一冲突回 `False`、什么都不改**。

 该口径 逐口表那一格：「返回 `bool`（主键/唯一冲突 → False，不抛）」；
 `NOT NULL` 之类**不是冲突**，照 该口径 抛出去。
 """
        with self._store.write_transaction():
            columns = _columns_from_row(row)
            values = tuple(columns[name] for name in _ASSET_COLUMNS)
            try:
                changed = self._store._connection.execute(INSERT_ROW_SQL, values).rowcount
            except sqlite3.IntegrityError as error:
                if _is_row_conflict(error):
                    return False
                raise
            return changed > 0

    # ── 写口：一条 UPDATE 对应一格的入口──────────

    def mark_soft_deleted(self, posix_relative_path: Any, deleted_at_ms: Any) -> bool:
        """`SET soft_deleted_at = ? WHERE path = ?`。

 ★ **不碰 `updated_at`**；软删的行**仍占着那个路径**，所以这一口按路径找、
 也不过滤软删。
 """
        if not isinstance(posix_relative_path, str):
            return False
        with self._store.write_transaction():
            return self._run_update(
                MARK_SOFT_DELETED_SQL, (deleted_at_ms, posix_relative_path)
            )

    def mark_missing(self, asset_id: Any, now_ms_value: Any) -> bool:
        """`SET status='missing', updated_at = ? WHERE id = ?`。

 身份列（path / dev_id / inode / quick_hash / birthtime_ms / mtime_ms / size）
 **一个都不动**——下一轮对账靠它们把这个 id 重新绑回搬走的文件。
 """
        if not isinstance(asset_id, str):
            return False
        with self._store.write_transaction():
            return self._run_update(
                MARK_MISSING_SQL, (ASSET_STATUS_MISSING, now_ms_value, asset_id)
            )

    def mark_active(self, asset_id: Any, fields: Mapping[str, Any], now_ms_value: Any) -> bool:
        """翻回 `active` 并刷身份列，**总是**清候选。

 两支的判据照旧：

 * 带指纹 ⇒ 连 `birthtime_ms` / `quick_hash` / `mime_type` / `name` 一起刷；
 * 不带 ⇒ 只刷 `path` / `size` / `mtime_ms` / `dev_id` / `inode`（**`name` 不动**）。
 """
        if not isinstance(asset_id, str):
            return False
        incoming = dict(fields)
        # 两支共有的一截：path / size / mtime / 身份两列 / 盖章时刻
        shared = (
            incoming.get(FIELD_PATH),
            incoming.get(FIELD_SIZE),
            _floor_ms(incoming.get(FIELD_MTIME_MS)),
            _identity_value_to_column(incoming.get(FIELD_DEV_ID)),
            _identity_value_to_column(incoming.get(FIELD_INODE)),
            now_ms_value,
        )
        with self._store.write_transaction():
            if any(key in incoming for key in _FINGERPRINT_KEYS_MARK_ACTIVE):
                return self._run_update(
                    MARK_ACTIVE_FULL_SQL,
                    (
                        ASSET_STATUS_ACTIVE,
                        *shared,
                        # ★ 全参支取**驼峰**入参键——打回-1 就是这一格误用了蛇形
                        incoming.get(FIELD_BIRTHTIME_MS, None),
                        incoming.get(FIELD_QUICK_HASH, None),
                        incoming.get(FIELD_MIME_TYPE, None),
                        # `fields.name ?? ""`：全参支的名字**不回退旧值**
                        incoming.get(FIELD_NAME, "") or "",
                        asset_id,
                    ),
                )
            return self._run_update(
                MARK_ACTIVE_SQL, (ASSET_STATUS_ACTIVE, *shared, asset_id)
            )

    def rebind_to_orphan(self, asset_id: Any, fields: Mapping[str, Any], now_ms_value: Any) -> bool:
        """把一行重绑到刚发现的孤儿路径上。

 与 `mark_active` 同一对支路，两处差别照旧：判据**不含 `name`**（只给 stat 信息的
 调用方也带 name）；`name` 在**两支都写**。
 """
        if not isinstance(asset_id, str):
            return False
        incoming = dict(fields)
        # 与 `mark_active` 的差别：共享截多一格 `name`（两支的 SQL 里都有它）
        shared = (
            incoming.get(FIELD_PATH),
            incoming.get(FIELD_NAME),
            incoming.get(FIELD_SIZE),
            _floor_ms(incoming.get(FIELD_MTIME_MS)),
            _identity_value_to_column(incoming.get(FIELD_DEV_ID)),
            _identity_value_to_column(incoming.get(FIELD_INODE)),
            now_ms_value,
        )
        with self._store.write_transaction():
            if any(key in incoming for key in _FINGERPRINT_KEYS_REBIND):
                return self._run_update(
                    REBIND_TO_ORPHAN_FULL_SQL,
                    (
                        ASSET_STATUS_ACTIVE,
                        *shared,
                        # ★ 全参支取**驼峰**入参键——同打回-1 的那一格
                        incoming.get(FIELD_BIRTHTIME_MS, None),
                        incoming.get(FIELD_QUICK_HASH, None),
                        incoming.get(FIELD_MIME_TYPE, None),
                        asset_id,
                    ),
                )
            return self._run_update(
                REBIND_TO_ORPHAN_SQL, (ASSET_STATUS_ACTIVE, *shared, asset_id)
            )

    def set_candidate(
        self, missing_id: Any, candidate_id: Any, candidate_path: Any, now_ms_value: Any
    ) -> bool:
        """给 missing 行挂候选。"""
        if not isinstance(missing_id, str):
            return False
        with self._store.write_transaction():
            return self._run_update(
                SET_CANDIDATE_SQL, (candidate_id, candidate_path, now_ms_value, missing_id)
            )

    def clear_candidate(self, missing_id: Any, now_ms_value: Any) -> bool:
        """摘掉候选。"""
        if not isinstance(missing_id, str):
            return False
        with self._store.write_transaction():
            return self._run_update(CLEAR_CANDIDATE_SQL, (now_ms_value, missing_id))

    def clear_candidate_refs(self, candidate_id: Any, now_ms_value: Any) -> bool:
        """把**指着这个候选**的行一次清干净。

 SQL：`UPDATE assets SET candidate_asset_id = NULL, candidate_path = NULL,
 updated_at = ? WHERE candidate_asset_id = ?`。★ 这条就是**第九条语句**、
 也是本仓此前唯一没有对应实现的那一条；它唯一的调用点在候选合并流，排在
 `deleteById(candidate)` **之前**——为的是渲染端不会短暂显示一个已经没了的候选。

 ★ 为什么 FK 兜不住它：`candidate_asset_id` 上有
 `REFERENCES assets(id) ON DELETE SET NULL`，删候选行时引擎会替我们把那一列置空
 ——但**不碰 `candidate_path`、也不盖 `updated_at`**（跑过断言在
 `test_candidate_pointer_is_guarded_by_the_engine_foreign_key`："冗余那一格留着"）。
 所以这一步不是冗余。

 返回值 = "有没有行被改"。
 """
        if not isinstance(candidate_id, str):
            return False
        with self._store.write_transaction():
            return self._run_update(
                CLEAR_CANDIDATE_REFS_SQL, (now_ms_value, candidate_id)
            )

    def merge_missing_with_candidate(
        self,
        missing_id: Any,
        candidate: Mapping[str, Any],
        merged_metadata: Any,
        merged_type: Any,
        now_ms_value: Any,
    ) -> bool:
        """**候选合并：一个写事务罩住整串语句**。

 五步对语句逐条对应、**次序一字不动**：

 | # | 本口做的事 | 对应语句 | 位置 |
 |---|---|---|---|
 | 0 | 依赖边**双侧去重 ＋ 双侧改指**（出边 `child_id`、入边 `parent_id`，都改指 `missing.id`） | 四条 `db.prepare(…)` | |
 | 1 | `metadata` 列（**字节比较，变了才写**） | `mergeMetadataStmt` ＋ `if (mergedMetadata !== missing.metadata)` | / |
 | 2 | 清掉"谁指着这个候选" | `clearCandidateRefsStmt` | / |
 | 3 | 按 **id** 删候选行 | `deleteByIdStmt` | / |
 | 4 | 候选身份迁到 missing 行并翻 `active` | `applyMergeFromCandidateStmt` | / |

 **次序承重（三处，别调）**：

 * 第 0 步必须早于第 3 步：`asset_dependencies` 两条外键是
 `ON DELETE CASCADE` / `ON DELETE SET NULL`，候选行一删，出边整行消失、入边被置空，
 两条改写**再也找不到要改的行**——漏跑这四句＝合并**静默毁血缘**。
 * 第 3 步必须早于第 4 步：`path` 上有 UNIQUE，missing 行要接管候选那条路径，得先把
 占着路径的那一行删掉。
 * 第 0 步内部"先去重、再改指"也是既有次序：重复边（同 parent/child、role、
 `input_index`；NULL 那一格 UNIQUE 拦不住）先去重，改写才不至于一次落两条。

 代价与收益：两个写之间留了一道口子，但**进程在第 3、4 步之间退出时库里仍一致**
 （要么候选行还在、要么 missing 行已接管它的路径），不会出现"文件在盘上、行没了"、
 下一轮对账把它重新入册成新行（即判词说的资产重复混乱）的窗口。

 **只欠事件扇出**：末尾 `dependencies:changed` 与 `recordMergeForwarding`
 两组不搬——消费点是被裁掉的 eventBus 回放（与本仓不搬 `vaultReconciles` 同一处置）。

 **参数三样**：`candidate` 是**行形状**的候选行；`merged_metadata` / `merged_type`
 是服务层算好的合并结果（行形状 `metadata` ＋ 行上的 `type`，写侧共用
 `_metadata_column_text`）。⚠️ `applyMergeFromCandidate` 结尾
 `width/height/duration_ms` 三格 `COALESCE(?, 旧值)` **不搬**：本仓那三列恒 NULL，
 媒体信息随第 1 步的 metadata 合并走。

 **本口不做业务前置校验**（missing 在不在、是不是 `missing` 态、候选是不是
 `active`）——那是服务层的闸，排在 `db.transaction` **外面**。
 本口只多一道**读-改-写同事务**收口：missing 行在事务里回读，读不到就**什么都不动**
 回 `False`。返回值 = 第 4 步命中了几行。
 """
        if not isinstance(missing_id, str):
            return False
        if not isinstance(candidate, Mapping):
            return False
        candidate_id = candidate.get("id")
        if not isinstance(candidate_id, str):
            return False
        with self._store.write_transaction():
            survivor = self._select_row_by_id(missing_id)
            if survivor is None:
                return False
            # 第 0 步：依赖边两侧都改指 survivor。**必须早于删候选行**——四个常量的
            # Why 写着原因（CASCADE / SET NULL 会把边毁掉，之后再改都改不到）。
            self._run_update(DEPENDENCY_DEDUP_CHILD_SQL, (candidate_id, missing_id))
            self._run_update(DEPENDENCY_REWRITE_CHILD_SQL, (missing_id, candidate_id))
            self._run_update(DEPENDENCY_DEDUP_PARENT_SQL, (candidate_id, missing_id))
            self._run_update(DEPENDENCY_REWRITE_PARENT_SQL, (missing_id, candidate_id))
            # 第 1 步：metadata 只在字节变了才写
            merged_text = _metadata_column_text(merged_metadata, merged_type)
            if merged_text != survivor["metadata"]:
                self._run_update(MERGE_METADATA_SQL, (merged_text, now_ms_value, missing_id))
            # 第 2、3 步：先清引用、再删候选行
            self.clear_candidate_refs(candidate_id, now_ms_value)
            self._run_update(DELETE_BY_ID_SQL, (candidate_id,))
            # 第 4 步：候选身份迁到 missing 行并翻 active
            return self._run_update(
                APPLY_MERGE_FROM_CANDIDATE_SQL,
                (
                    ASSET_STATUS_ACTIVE,
                    candidate.get("path"),
                    candidate.get("name"),
                    candidate.get(ASSET_FIELD_SIZE),
                    _floor_ms(candidate.get(ASSET_FIELD_MTIME_MS)),
                    _identity_value_to_column(candidate.get(ASSET_FIELD_DEV_ID)),
                    _identity_value_to_column(candidate.get(ASSET_FIELD_INODE)),
                    candidate.get(ASSET_FIELD_BIRTHTIME_MS),
                    candidate.get("quick_hash"),
                    candidate.get(ASSET_FIELD_MIME_TYPE),
                    now_ms_value,
                    missing_id,
                ),
            )

    def update_fingerprint(
        self, asset_id: Any, fields: Mapping[str, Any], now_ms_value: Any
    ) -> bool:
        """一格原子刷 `size` ＋ `mtime_ms` ＋ `quick_hash`（`mtimeMs` 向下取整）。"""
        if not isinstance(asset_id, str):
            return False
        incoming = dict(fields)
        with self._store.write_transaction():
            return self._run_update(
                UPDATE_FINGERPRINT_SQL,
                (
                    incoming.get(FIELD_SIZE),
                    _floor_ms(incoming.get(FIELD_MTIME_MS)),
                    incoming.get(FIELD_QUICK_HASH),
                    now_ms_value,
                    asset_id,
                ),
            )

    def touch_modified(
        self, asset_id: Any, size: Any, mtime_ms_value: Any, now_ms_value: Any
    ) -> bool:
        """刷 `size` ＋ `mtime_ms`（**哈希留给对账**）。

 `mtime_ms` **不取整**、按传入值落库。
 时钟由调用方给（记录差异 R3）：`Vault` 有可注入
 的 `now_ms` 缝，收成参数才让它继续有效。
 """
        if not isinstance(asset_id, str):
            return False
        with self._store.write_transaction():
            return self._run_update(
                TOUCH_MODIFIED_SQL, (size, mtime_ms_value, now_ms_value, asset_id)
            )

    # ── 写口：复合三件（文件写族的索引侧）──────────────────────────────

    def move_row_to_path(self, old_rel_path: Any, new_rel_path: Any) -> RowMoveOutcome:
        """改名/搬移之后把那一行重绑到新路径。

 四步照 `handleVaultRename`：按**旧路径**定位 → 没有这一行回 `no-such-row` →
 新路径被**别人**占着回 `path-taken` → 否则按 **id** 换 `path` ＋ `name`
 （`name` 取新路径的 basename）。

 撞名判定**在事务里**（查与改同拍），且**兜一道 UNIQUE**：判定与 UPDATE 之间真有
 别人插进来，那条 `IntegrityError` 也翻成 `path-taken`。
 """
        if not isinstance(old_rel_path, str) or not isinstance(new_rel_path, str):
            return RowMoveOutcome.no_such_row()
        with self._store.write_transaction():
            source = self._select_row_by_path(old_rel_path)
            if source is None:
                return RowMoveOutcome.no_such_row()
            blocker = self._select_row_by_path(new_rel_path)
            if blocker is not None and blocker["id"] != source["id"]:
                return RowMoveOutcome.path_taken()
            try:
                changed = self._run_update(
                    MOVE_ROW_SQL,
                    (new_rel_path, posixpath.basename(new_rel_path), source["id"]),
                )
            except sqlite3.IntegrityError as error:
                if _is_row_conflict(error):
                    return RowMoveOutcome.path_taken()
                raise
            if not changed:
                return RowMoveOutcome.no_such_row()
            record = self._select_row_by_id(source["id"])
            if record is None:
                return RowMoveOutcome.no_such_row()
            return RowMoveOutcome.moved(_row_from_record(record))

    def delete_row_by_path(self, rel_path: Any) -> bool:
        """按路径硬删——★软删的行**也删**。"""
        if not isinstance(rel_path, str):
            return False
        with self._store.write_transaction():
            return self._run_update(DELETE_BY_PATH_SQL, (rel_path,))

    # ── 写口：一个事务罩两半 ──────────────────────────────────────────

    def commit_changes(self, rows: Sequence[Mapping[str, Any]], canvas_tags: Any) -> None:
        """若干资产行 ＋ 名册**一次换掉**。

 三处契约照旧：行按 **id** 定位且必须**已在册**；`path` 必须与在册那一行一致
 （"本口只改内容、不改身份"）；名册 `None` = **删键**。

 **先校验后写**：任何一行不合格（或时间过不了往返）都让整段抛出、**什么都不落盘**
 ——盘上不会出现"名册删了、行还留着悬空引用"的中间态（那两半都有人读）。

 ⚠️ `COMMIT_ROW_SQL` 的 SET 里**没有 `path`**：身份已在校验里确认没变，不写它就不
 会去碰那条 UNIQUE 约束（末态相同）。
 """
        prepared: list[dict[str, Any]] = []
        with self._store.write_transaction():
            for row in rows:
                asset_id = row.get("id") if isinstance(row, Mapping) else None
                path = row.get("path") if isinstance(row, Mapping) else None
                current = self._select_row_by_id(asset_id) if isinstance(asset_id, str) else None
                if current is None:
                    raise ValueError(
                        f"[AssetRepo.commit_changes] asset row {asset_id!r} is not in the vault"
                    )
                if not isinstance(path, str) or path == "" or path != current["path"]:
                    raise ValueError(
                        f"[AssetRepo.commit_changes] asset row {asset_id!r} changed its path "
                        f"({current['path']!r} → {path!r}); this port updates content only"
                    )
                prepared.append(_columns_from_row(row))
            for columns in prepared:
                self._run_update(
                    COMMIT_ROW_SQL,
                    (
                        columns["status"],
                        columns["size"],
                        columns["mtime_ms"],
                        columns["dev_id"],
                        columns["inode"],
                        columns["birthtime_ms"],
                        columns["quick_hash"],
                        columns["mime_type"],
                        columns["name"],
                        columns["metadata"],
                        columns["created_at"],
                        columns["updated_at"],
                        columns["candidate_asset_id"],
                        columns["candidate_path"],
                        columns["soft_deleted_at"],
                        columns["id"],
                    ),
                )
            self._write_canvas_tags(canvas_tags)

    def set_canvas_tags(self, registry: Any) -> None:
        """整份替换名册。

 `None` 是**删掉这个键**（回到"没建过名册"），不是写一个 `null` 进去。
 """
        self.commit_changes((), registry)

    # ── 内部：连接上的四个动作（都在 store 的锁里调用）────────────────────

    def _run_update(self, sql: str, parameters: tuple[Any, ...]) -> bool:
        """执行一条 `UPDATE` / `DELETE`，回"命中了行没有"。

 Why `rowcount` 够用：SQLite 把"值没变的命中"也算 changes（本仓跑过：同值 UPDATE 的
 `rowcount` = 1）⇒ 幂等语义成立（`mark_soft_deleted` 第二次仍回真）。
 """
        # Why 语句、参数分开传：外部输入（路径 / id / 元数据）全部走绑定、不拼接，
        # 注入面为零（工程规范 #6）。
        changed = self._store._connection.execute(sql, parameters).rowcount
        return changed > 0

    def _query_one(self, sql: str, parameters: tuple[Any, ...]) -> dict[str, Any] | None:
        cursor = self._store._connection.execute(sql, parameters)
        names = [description[0] for description in cursor.description]
        row = cursor.fetchone()
        if row is None:
            return None
        return dict(zip(names, row))

    def _query_all(self, sql: str, parameters: tuple[Any, ...]) -> list[dict[str, Any]]:
        cursor = self._store._connection.execute(sql, parameters)
        names = [description[0] for description in cursor.description]
        return [dict(zip(names, row)) for row in cursor.fetchall()]

    def _select_row_by_id(self, asset_id: Any) -> dict[str, Any] | None:
        return self._query_one(SELECT_BY_ID_SQL, (asset_id,))

    def _select_row_by_path(
        self, posix_relative_path: Any, *, not_soft_deleted: bool = False
    ) -> dict[str, Any] | None:
        """按路径取**列字典**（默认不过滤软删）。"""
        sql = (
            SELECT_BY_PATH_NOT_SOFT_DELETED_SQL
            if not_soft_deleted
            else SELECT_BY_PATH_UNFILTERED_SQL
        )
        return self._query_one(sql, (posix_relative_path,))

    def _write_canvas_tags(self, registry: Any) -> None:
        """名册那一键的写。

 `None` = 删键（不是写 `null`）。`json.dumps` 对塞不进 JSON 的值抛 `TypeError`
 ——它**在事务里**抛，所以那一次 `commit_changes` 的两半一起回滚（早前这一格是
 `_persist_index` 的 `json.dumps` 抛，结果相同）。
 """
        if registry is None:
            self._run_update(DELETE_META_SQL, (TAG_REGISTRY_META_KEY,))
            return
        text = json.dumps(registry, ensure_ascii=False)
        self._run_update(UPSERT_META_SQL, (TAG_REGISTRY_META_KEY, text))


__all__ = [
    "ASSETS_TABLE",
    "ASSET_FIELD_CREATED_AT",
    "ASSET_FIELD_SIZE",
    "ASSET_STATUS_ACTIVE",
    "ASSET_STATUS_MISSING",
    "ASSET_TIME_REASON_NOT_CANONICAL",
    "ASSET_TIME_REASON_NOT_EPOCH_MS",
    "AssetRepo",
    "AssetSnapshot",
    "AssetTimeError",
    "EnrollRowOutcome",
    "META_TYPE_KEY",
    "RESERVED_METADATA_KEYS",
    "ROW_MOVE_KINDS",
    "RowMoveOutcome",
    "TAG_REGISTRY_META_KEY",
    "epoch_ms_to_iso",
    "iso_round_trips",
    "iso_to_epoch_ms",
]
