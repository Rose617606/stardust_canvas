"""旧 JSON 目录搬进库 —— 存储换底 P6（步骤 S6）。

把 `<ws>/vault.json` 的四块数据搬进 SQLite：`assets`、`canvasTags`、`textVersions`、
`projectAssetAnchors`，每块各写一个完成标记；成功后把源文件改名成 `.bak`。

## 源文件位置

本仓旧 JSON 目录是 `<ws>/vault.json`（工作区根）——`vault.py` 的 `VAULT_FILE_NAME`，
`Vault.index_path` 也指向这里，`recovery.py` 的 `JSON_CATALOG_FILENAME` 同值。
不要把它搬进 `.stardust/`：那会改掉现有所有 `vault.json` 的读写位置。

## 生命周期

```text
① 库里有标记            ⇒ {outcome: "already_migrated"}（先读标记）
② 源文件不在            ⇒ {outcome: "fresh_workspace"}（不写、不报错）
③ 源料读不成            ⇒ 抛 MigrationFailedError，明写 refusing to migrate
④ 读成了：
     全部校验（在写之前）→ 一个事务：assets → tags → versions → anchors ＋ 三个块标记
     → 改名成 .bak（先改名）→ 写总标记（后写标记）
```

## 顺序

在改名之前任何一步抛出，源文件一个字节没动、标记一个都没写 ⇒ 下次启动重新来一遍。
“抛”在这里不是“搬一半”，是“原地不动”——整批不搬的拒绝才敢抛。
用例 `test_坏行时源文件一个字节没动_且四个标记一个都没写` 钉死这一条。

## 四块与四个标记

| 块 | 落到 | 标记键 |
|---|---|---|
| `assets` | `assets` 表（`INSERT OR IGNORE` 语义） | `catalog_migration.v1.completed_at` |
| `canvasTags` | `workspace_meta[TAG_REGISTRY_META_KEY]`（一坨 JSON，不拆表） | `vault_migration.canvas_tags.v1.completed_at` |
| `textVersions` | `text_document_versions` | `vault_migration.text_versions.v1.completed_at` |
| `projectAssetAnchors` | `project_asset_anchors` | `vault_migration.project_anchors.v1.completed_at` |

块标记与它标记的数据同事务写入；总标记在改名之后写 ⇒ 不会出现“标记在、数据不在”。
⚠️ “四个标记齐”不等于“四块都搬了”：缺键时 `_plan_block` 回 `None`（合法），
`_write_blocks` 照样写标记。诊断要看落点（表 / meta 键），不要按标记计数。

## 块间与块内次序

- 块间：`assets` 必须先搬、`textVersions` 必须后搬——版本行带
  `FOREIGN KEY (asset_id) REFERENCES assets(id) ON DELETE CASCADE`，开库即
  `PRAGMA foreign_keys = ON`；次序写死在 `_write_blocks` 里。
- 块内：`assets` 对自身有 `candidate_asset_id` 外键（未 `DEFERRABLE`，立即生效）⇒
  候选资产必须先出现。走“排序搬”，序由 `_order_asset_rows` 现算。
  自引用合法（语句末尾检查）；环与悬空引用会 `IntegrityError`。

## 记录的刻意差别

| # | 差别 | 理由 | 撤法 |
|---|---|---|---|
| P6-1 | 不声明任何类（出口用 `dict`，错误复用 `MigrationFailedError` 与两个具名 marker） | 类遍历用例是显式枚举，而这个文件不在本文件可改范围；出口形状用 dict 正好 | 加类并把类名记录进枚举（两处同改） |
| P6-2 | 不查资产行的未知键（`textVersions` / `projectAssetAnchors` 由 P3 仓库拒；`assets` 不查） | 本模块自己列键集会同 `repo.py` 漂移；漂移会让合法新字段把整个工作区拒启 | 让 `repo.py` 导出键集、两边共用后再拒 |
| P6-3 | `time` 缺失 / 不可读 / 不可往返 ⇒ 整批不搬 + 具名 reason | 悄悄换成“迁移这一刻”等于在用户不知情时改数据；安全边界靠“改名在最后” | 不允许退化成“取当下”（要用例一起删） |
| P6-4 | `ValueError` 包成 `MigrationFailedError`；`sqlite3.IntegrityError` 原样穿出 | 前者是行形状拒搬，调用方要能一起 catch；后者是引擎在说话，不翻译、不包装 | 把 `IntegrityError` 也包进来——会丢掉“撞外键”的独立数值 |
| P6-5 | 四个 JSON 顶层键在本模块各写一份常量副本 | `vault_store/` 不 import `canvas.vault`；副本由用例现算钉住，漂了就红 | 两边共用同一常量（要改分层） |
| P6-6 | 只搬四块：`assets` / `canvasTags` / `textVersions` / `projectAssetAnchors` | `asset_dependencies` / `project_asset_reference_snapshots` 今天无写入者 | 出现写入者那天回来加块 |
| P6-7 | `assets` 键“在但不是对象” ⇒ 拒；`"assets": null` 同理 | 把认不出来的目录当成“没有东西要搬”是最贵的静默（数据还在、库空了、标记还写了） | 退化成“非对象 ⇒ 零条”——要用例一起删 |
| P6-8 | 行身份不可用 ⇒ 拒整批：`id` 不是非空串、或与 JSON 键不一致 | 给没有 id 的数据现编 UUID，会让画布节点指向一个再也不会出现的 id | 退化成“编 UUID”——要接受画布引用从此指空 |
| P6-9 | `path` 不是非空串 ⇒ 拒整批 | `path` 是资产行身份之一（`UNIQUE`）；空路径会让下一次读盘整库拒载 | 退化成“丢进 dropped + warn 继续”——要接受一行没有身份的资产 |
| P6-10 | `dev_id` / `inode` 收 `[0, 2**64)` 的规划期校验；其余整数列按有符号 64 位校验 ⇒ 越界整批不搬 + 具名 reason | 旧平台卷序列号是 32 位，CPython 3.12+ 的 `st_dev` 是 64 位；照直绑会 `OverflowError`，本机 `D:` 卷真资产一行都进不去 | 删掉写侧两个帮手与六处调用点、删掉这一关（代价＝本机大卷搬不动） |
| P6-11 | 源文件“在不在”用 `os.stat`（跟符号链接）；同包 `recovery.regular_file` 用 `lstat` 且拒符号链接 | 两个模块各按自己的契约；同包内两套判据，写在这里免得后人当 bug 改 | 换成 `recovery.regular_file`——符号链接的 `vault.json` 会拒搬 |

## 为什么 `migrate_from_json` 收已经开好的 store

`VaultStore` 是“一条连接 + 一把锁”（D4/D5），开库点只能有一个（`VaultStore.open`）；
迁移层挂在开库之后、开库后段闸之前（启动序列：`VaultStore.open` → 本模块 → 后段闸），`store` 由调用点
（`Canvas.__init__`）交进来。⇒ 本模块只负责“怎么搬”，不负责“谁开库”。
"""

from __future__ import annotations

import json
import logging
import os
import stat as stat_module
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

# Why 从包顶层取错误类型（不是从 `asset_center.migrations`）：它就是**调用方要 catch 的东西**
# （`__init__.py` 的白名单：只导出 `VaultStore` 与错误类型）。本模块的拒绝复用同一个类型、
# 靠**自己的 marker** 与"迁移真失败"分开——与 `store.py::assert_index_ownership`
# （同一类型 + marker `[workspace_database_not_ours]`）是同一种分族办法。
from canvas.vault_store import MigrationFailedError
from canvas.vault_store.project_anchors_repo import ProjectAnchorRepo
# Why 借 `recovery.now_ms`：它就是 `Date.now()` 的对应物（manifest entry 的 `createdAt`）、
# 同包公开、已经在跑；本模块自己再写一份就是第三份拷贝。
from canvas.vault_store.recovery import now_ms
from canvas.vault_store.repo import (
    ASSET_FIELD_BIRTHTIME_MS,
    ASSET_FIELD_CANDIDATE_ASSET_ID,
    ASSET_FIELD_CREATED_AT,
    ASSET_FIELD_DEV_ID,
    ASSET_FIELD_INODE,
    ASSET_FIELD_MTIME_MS,
    ASSET_FIELD_SIZE,
    ASSET_FIELD_SOFT_DELETED_AT,
    ASSET_FIELD_UPDATED_AT,
    SELECT_META_SQL,
    UPSERT_META_SQL,
    AssetTimeError,
    AssetRepo,
    iso_round_trips,
    iso_to_epoch_ms,
)
from canvas.vault_store.store import VaultStore
from canvas.vault_store.text_versions_repo import TextVersionRepo

logger = logging.getLogger(__name__)

# ── 源文件与标记键 ──────────────────────────────────────────────────

# 本仓旧 JSON 目录在工作区根：`<ws>/vault.json`（`vault.py` 的 `VAULT_FILE_NAME`）。
JSON_CATALOG_FILENAME = "vault.json"

# 资产块的总标记键。
CATALOG_MIGRATION_KEY = "catalog_migration.v1.completed_at"
# 三块非资产数据的标记键（键名是库格式契约，改名要迁移）。
CANVAS_TAGS_MIGRATION_KEY = "vault_migration.canvas_tags.v1.completed_at"
TEXT_VERSIONS_MIGRATION_KEY = "vault_migration.text_versions.v1.completed_at"
PROJECT_ANCHORS_MIGRATION_KEY = "vault_migration.project_anchors.v1.completed_at"

# 三个出口名。
OUTCOME_ALREADY_MIGRATED = "already_migrated"
OUTCOME_FRESH_WORKSPACE = "fresh_workspace"
OUTCOME_MIGRATED = "migrated"

# 旧 JSON 的顶层键。这四个与 `canvas.vault` 的同名常量同值；本模块不 import
# `canvas.vault`（守卫包的分层，见 P6-5），两份副本由用例现算钉住。
JSON_CATALOG_VERSION_KEY = "version"
JSON_CATALOG_VERSION = 1  # `src/canvas/vault.py` 的 `VAULT_FILE_VERSION`：**不认识就拒绝加载**
JSON_CATALOG_ASSETS_KEY = "assets"
JSON_CATALOG_CANVAS_TAGS_KEY = "canvasTags"
JSON_CATALOG_TEXT_VERSIONS_KEY = "textVersions"
JSON_CATALOG_PROJECT_ASSET_ANCHORS_KEY = "projectAssetAnchors"

# 四大块的**名字**（块 → 标记键 → 落点/次序都在 `_write_blocks` 里读这张表）。
# Why 是常量而不是散在函数里的字符串：标记键与块名在同一张映射里，能一起被审。
BLOCK_ASSETS = "assets"
BLOCK_CANVAS_TAGS = "canvas_tags"
BLOCK_TEXT_VERSIONS = "text_versions"
BLOCK_PROJECT_ANCHORS = "project_anchors"
BLOCK_MARKER_KEYS: dict[str, str] = {
    BLOCK_ASSETS: CATALOG_MIGRATION_KEY,
    BLOCK_CANVAS_TAGS: CANVAS_TAGS_MIGRATION_KEY,
    BLOCK_TEXT_VERSIONS: TEXT_VERSIONS_MIGRATION_KEY,
    BLOCK_PROJECT_ANCHORS: PROJECT_ANCHORS_MIGRATION_KEY,
}

# **本模块的拒绝 marker**（照 `store.py::INDEX_OWNERSHIP_MARKER` 的形状：同一个错误类型、
# 靠 marker 分族）。人话里点名的三件：是**迁移层**拒的、拒的是**旧目录**、**什么都没写**。
MIGRATION_REFUSED_MARKER = "[vault_migration_refused]"

# ── 具名 reason（每一条都是机器可读串；调用方/人话按它分支）──────────────────

REASON_CATALOG_NOT_A_FILE = "legacy-catalog-not-a-regular-file"
REASON_CATALOG_UNREADABLE = "legacy-catalog-unreadable"
REASON_CATALOG_NOT_UTF8 = "legacy-catalog-not-utf8"
REASON_CATALOG_NOT_JSON = "legacy-catalog-not-json"
REASON_CATALOG_NOT_AN_OBJECT = "legacy-catalog-not-an-object"
REASON_CATALOG_VERSION_UNKNOWN = "legacy-catalog-version-unrecognised"
REASON_ASSETS_NOT_AN_OBJECT = "legacy-assets-not-an-object"
REASON_ASSET_ROW_NOT_AN_OBJECT = "legacy-asset-row-not-an-object"
REASON_ASSET_IDENTITY_UNUSABLE = "legacy-asset-identity-unusable"
REASON_ASSET_PATH_UNUSABLE = "legacy-asset-path-unusable"
REASON_ASSET_TIME_NOT_ROUND_TRIP = "legacy-asset-time-not-round-trip"  # 时间列：形状/日历/往返三关都不过就整批不搬
REASON_ASSET_CANDIDATE_UNRESOLVED = "legacy-asset-candidate-unresolved"  # 环 / 悬空引用
REASON_ASSET_INTEGER_OUT_OF_RANGE = "asset-integer-out-of-range"  # 装不进 SQLite 的 64 位整数列
REASON_BLOCK_NOT_AN_OBJECT = "legacy-block-not-an-object"
REASON_ROW_CONTRACT = "legacy-row-contract-violated"

# "这一键**不在**"与"这一键在、值是 `null`"是两件事：前者合法（那个域当年没建过），
# 后者是坏形状（要拒）。用哨兵分辨——`dict.get(key)` 给不出这个差别。
_MISSING: Any = object()

# ── 整数列的取值范围（★P6 追加；核对结论：第 1 条）──────────────────
#
# **为什么要有这一关**：`sqlite3` 的 INTEGER 只装 **有符号 64 位**，装不下就抛
# `OverflowError: Python int too large to convert to SQLite INTEGER`——那是个**裸异常**
# （无 marker、无 reason、没有人话）。本机跑过：`D:` 卷的 `st_dev = 14305908622088735039`
# （无符号 64 位）就撞在这一格上（详见 `repo.py::_identity_value_to_column` 的长注释）。
# ⇒ 两件事：① `dev_id` / `inode` 两列由 `repo.py` 的归一接住（无符号 64 位全收）；
# ② **其余整数列在这里按有符号 64 位校验**，装不下就**整批不搬 ＋ 具名 reason**——
# 照 `time` 那一格的处置办，而不是让它以裸 `OverflowError` 穿出去。
#
# 与 `repo.py` 的 `_SQLITE_INT64_MAX` / `_UINT64_RANGE` 是同一组事实；那两个是**模块私有**的，
# 本模块按"不跨模块借私有名"的惯例自己写一份副本，并由
# `test_整数边界与_repo_的归一常量一致` 现算钉住（漂了就红）。
_SQLITE_INT64_MAX = 2**63 - 1
_SQLITE_INT64_MIN = -(2**63)
_UINT64_MAX = 2**64 - 1

# 行上的整数键 → 它落的列名（**两族**：无符号身份列 / 有符号其余列）。
# Why 逐个点名而不是"遍历所有 int 值"：行上还有别的东西可能是 int（`type` 谁都不保证），
# 而这一关要判的恰恰是"这一列装不装得下"——列名得说得出。漏点一列的后果是退回裸
# `OverflowError`（服务那一层还接得住，见 `service._vault_index_refusal_reason` 的 OverflowError 支）。
_IDENTITY_INT_KEYS: tuple[tuple[str, str], ...] = (
    (ASSET_FIELD_DEV_ID, "dev_id"),
    (ASSET_FIELD_INODE, "inode"),
)
_SIGNED_INT_KEYS: tuple[tuple[str, str], ...] = (
    (ASSET_FIELD_SIZE, "size"),
    (ASSET_FIELD_MTIME_MS, "mtime_ms"),
    (ASSET_FIELD_BIRTHTIME_MS, "birthtime_ms"),
    (ASSET_FIELD_UPDATED_AT, "updated_at"),
    (ASSET_FIELD_SOFT_DELETED_AT, "soft_deleted_at"),
)


def _refuse(reason: str, detail: str) -> MigrationFailedError:
    """造一条"拒搬"（**不写在库里的任何东西**：拒绝全部发生在第一个写动作之前）。

    `reason` 进消息的方括号里（机器可读、可 grep），`detail` 是人看的那半句。
    """
    return MigrationFailedError(f"{MIGRATION_REFUSED_MARKER} [{reason}] {detail}")


# ── 标记的两个动作 ──────────────────────────────────────────────────


def _read_marker(store: VaultStore, key: str) -> str | None:
    """读 `workspace_meta` 里那一行；不在回 `None`。

    ★ **先读标记**是“被调两次也安全”的第一道（接线会在两处调它，各有自己的去重，
    真正的兜底是标记 + `INSERT OR IGNORE`）。
    """
    with store.write_lock:
        row = store._connection.execute(SELECT_META_SQL, (key,)).fetchone()
    return None if row is None else row[0]


def _write_marker(store: VaultStore, key: str, timestamp_ms: int) -> None:
    """UPSERT 一个标记；值是**时间戳的字符串**。"""
    with store.write_transaction():
        store._connection.execute(UPSERT_META_SQL, (key, str(timestamp_ms)))


# ── 源料读取（读不成 ⇒ 拒，**不搞尽力而为**）────────────────────────────


def _catalog_stat(source: Path) -> os.stat_result | None:
    """源文件在不在：**只有 ENOENT 回 `None`**。

    在、但不是普通文件（目录 / 设备 / FIFO）⇒ 拒。这里有意更严：只问“存在吗”会让
    后续读文件以裸 EISDIR 穿出去；迁移层直接把它说清（同一个“拒、且什么都没写”的
    语义，但错误类型可控、可翻人话）。
    """
    try:
        info = os.stat(source)
    except FileNotFoundError:
        return None
    except OSError as error:
        raise _refuse(REASON_CATALOG_UNREADABLE, f"{source}: {error}") from error
    if not stat_module.S_ISREG(info.st_mode):
        raise _refuse(
            REASON_CATALOG_NOT_A_FILE,
            f"{source} exists but is not a regular file; refusing to migrate it",
        )
    return info


def _load_catalog(source: Path) -> Mapping[str, Any]:
    """读 + 解析旧目录。**三个"读不成"各自一个具名 reason，一条都不兜底。**"""
    try:
        raw = source.read_text(encoding="utf-8")
    except UnicodeDecodeError as error:
        raise _refuse(REASON_CATALOG_NOT_UTF8, f"{source} is not valid UTF-8: {error}") from error
    except OSError as error:
        raise _refuse(REASON_CATALOG_UNREADABLE, f"{source}: {error}") from error
    try:
        payload = json.loads(raw)
    except ValueError as error:
        # 不搞“尽力而为”：坏的源料不许被半搬进去，文案里明写 refusing to migrate。
        raise _refuse(
            REASON_CATALOG_NOT_JSON,
            f"[migrate] {JSON_CATALOG_FILENAME} is not valid JSON; refusing to migrate: {error}",
        ) from error
    if not isinstance(payload, Mapping):
        raise _refuse(
            REASON_CATALOG_NOT_AN_OBJECT,
            f"{source} must hold a JSON object, got {type(payload).__name__}",
        )
    version = payload.get(JSON_CATALOG_VERSION_KEY)
    if version != JSON_CATALOG_VERSION:
        # `VAULT_FILE_VERSION`（`src/canvas/vault.py` 的 `VAULT_FILE_VERSION`）是**文件格式代际**，"不认识就拒绝加载"
        # （猜着读 = 把那批行当成"本来就没有"）。
        raise _refuse(
            REASON_CATALOG_VERSION_UNKNOWN,
            f"{source} declares version {version!r}; this build only understands "
            f"{JSON_CATALOG_VERSION}",
        )
    return payload


# ── 规划：**全部校验都在第一个写动作之前**（"抛 = 原地不动"的地基）──────────


def _plan_assets(payload: Mapping[str, Any]) -> list[tuple[str, Mapping[str, Any]]]:
    """资产行：逐行校验形状 + 定序（候选行先于引用它的行）。**缺这一键 / 空对象 = 零行。**

    ★ 刻意不搞“尽力而为”：缺键 = 零行（合法），**在但不是对象 = 拒**。把一整份认不出来的
    目录当成“没有东西要搬”是最贵的静默（数据还在盘上、库却是空的、标记还写了）。
    """
    raw = payload.get(JSON_CATALOG_ASSETS_KEY, _MISSING)
    if raw is _MISSING:
        return []
    if not isinstance(raw, Mapping):
        raise _refuse(
            REASON_ASSETS_NOT_AN_OBJECT,
            f"{JSON_CATALOG_ASSETS_KEY} must be an object keyed by asset id, "
            f"got {type(raw).__name__}",
        )
    rows: list[tuple[str, Mapping[str, Any]]] = []
    for position, (map_key, row) in enumerate(raw.items()):
        if not isinstance(row, Mapping):
            raise _refuse(
                REASON_ASSET_ROW_NOT_AN_OBJECT,
                f"asset row #{position} must be an object, got {type(row).__name__}",
            )
        asset_id = row.get("id")
        if not isinstance(asset_id, str) or asset_id == "" or asset_id != map_key:
            # 身份两处不一致 = 我们不知道哪个 id 是对的 ⇒ 拒（猜一个就是无声改数据）。
            raise _refuse(
                REASON_ASSET_IDENTITY_UNUSABLE,
                f"asset row #{position} sits under key {map_key!r} but carries id "
                f"{asset_id!r}; the row has no usable identity",
            )
        path = row.get("path")
        if not isinstance(path, str) or path == "":
            raise _refuse(
                REASON_ASSET_PATH_UNUSABLE,
                f"asset row {asset_id!r} carries an unusable path {path!r}",
            )
        _assert_time_round_trips(asset_id, row.get(ASSET_FIELD_CREATED_AT))
        _assert_integers_fit(asset_id, row)
        rows.append((asset_id, row))
    return _order_asset_rows(rows)


def _assert_integers_fit(asset_id: str, row: Mapping[str, Any]) -> None:
    """整数列装不装得下（两族：无符号身份列 / 有符号其余列）。**装不下 ⇒ 整批不搬。**

    为什么值得在**规划期**拦（而不是让 `sqlite3` 在写事务里抛 `OverflowError`）：
    ① 裸异常穿到用户面前是"没有 marker、没有 reason、没有人话"（P6 核对结论：第 1 条）；
    ② 规划期拒 = **一个字节都没写**（连"抛之前已经写进去几行"都不存在，虽然事务也会回滚）。

    两族的边界不一样，理由不是随手定的：

    - `dev_id` / `inode`：OS 给的是**无符号 64 位**（Windows `FILE_ID_INFO` 的
      `VolumeSerialNumber`；本机 `D:` 卷跑过 `14305908622088735039`）。`repo.py` 的
      `_identity_value_to_column` 按二补数环绕把它落库、读回时折回 ⇒ 两列收
      `[0, 2**64)`。
      **负值也拒**：OS 给不出负的 `dev`/`ino`，而"列里的负数"在归一里是**环绕过的记号**，
      放一个真负数进去会读成它的无符号解释（＝D10 的对外契约在无声中改了值）。
    - 其余整数列（`size` / `mtime_ms` / `birthtime_ms` / `updated_at` / `soft_deleted_at`）：
      照 SQLite 的 INTEGER 收**有符号 64 位**。

    只拦**整数**：浮点 / 字符串照旧交给引擎与行映射去判（类型学归那一层），这一关的靶子是
    "大得装不下"，不是"类型不对"。
    """
    for key, column in _IDENTITY_INT_KEYS:
        value = row.get(key)
        if not isinstance(value, int) or isinstance(value, bool):
            continue
        if not 0 <= value <= _UINT64_MAX:
            raise _refuse(
                REASON_ASSET_INTEGER_OUT_OF_RANGE,
                f"asset row {asset_id!r} carries {key}={value!r}, which does not fit the "
                f"unsigned 64-bit {column} column",
            )
    for key, column in _SIGNED_INT_KEYS:
        value = row.get(key)
        if not isinstance(value, int) or isinstance(value, bool):
            continue
        if not _SQLITE_INT64_MIN <= value <= _SQLITE_INT64_MAX:
            raise _refuse(
                REASON_ASSET_INTEGER_OUT_OF_RANGE,
                f"asset row {asset_id!r} carries {key}={value!r}, which does not fit the "
                f"64-bit signed {column} column",
            )


def _assert_time_round_trips(asset_id: str, value: Any) -> None:
    """`time` 那一格：**形状 + 日历 + 往返**三关，任何一关不过 ⇒ 整批不搬。

    - 形状 / 日历：`iso_to_epoch_ms` 直接抛 `AssetTimeError(asset-time-not-canonical-iso)`；
    - **往返**：`parse(ISO) → 存 ms → 渲回 ISO` 必须与原串**字节一致**（时间列的既定判据，
      D10 在这一格上的具体形态）。

    ★ 缺 `time`（或 `null`）走的是第一关——`iso_to_epoch_ms(None)` 抛同一个具名 reason。
    **刻意不接受“解析不出就换成迁移这一刻”**：那等于在用户不知情时改了他的数据；
    既定约定明写不许这一支。

    ★ 别把"定宽 ISO 的字典序恰好等于时间序"当成省掉转换的理由（这一列存的是毫秒整数）：
    列是 `created_at INTEGER NOT NULL`（`src/canvas/vault_store/migrations/0001_stardust_vault.sql` 的 `assets.created_at` 列），存文本就是错。
    """
    try:
        iso_to_epoch_ms(value)
    except AssetTimeError as error:
        raise _refuse(
            error.reason,
            f"asset row {asset_id!r} carries {ASSET_FIELD_CREATED_AT}={value!r}: {error.detail}",
        ) from error
    if not iso_round_trips(value):
        raise _refuse(
            REASON_ASSET_TIME_NOT_ROUND_TRIP,
            f"asset row {asset_id!r} carries {ASSET_FIELD_CREATED_AT}={value!r}, which does not "
            f"render back to the same bytes after an epoch-ms round trip",
        )


def _order_asset_rows(
    rows: Sequence[tuple[str, Mapping[str, Any]]],
) -> list[tuple[str, Mapping[str, Any]]]:
    """定序：**被引用的资产先出现**（`candidate_asset_id` 是本表自引用外键、立即生效）。

    走**甲案：排序搬**。"没有依赖"的三格：`candidate_asset_id` 是 `None` /
    空串、**指向自己**（立即外键在语句末尾检查，那一刻行已经在了——本仓真跑通过）、
    或者指向**已经排出去**的那一行。一轮扫不下任何一行 ⇒ 剩下的全落在**环**或**悬空引用**上，
    两者都插不进立即外键（跑过 `IntegrityError: FOREIGN KEY constraint failed`）⇒ 拒、且说清是谁。

    输出次序确定（同输入同次序）：`INSERT OR IGNORE` 的"谁先谁后"因此可复现，用例能钉住。
    """
    ordered: list[tuple[str, Mapping[str, Any]]] = []
    emitted: set[str] = set()
    pending = list(rows)
    while pending:
        rest: list[tuple[str, Mapping[str, Any]]] = []
        for asset_id, row in pending:
            target = row.get(ASSET_FIELD_CANDIDATE_ASSET_ID)
            if (
                target is None
                or target == ""
                or target == asset_id
                or (isinstance(target, str) and target in emitted)
            ):
                ordered.append((asset_id, row))
                emitted.add(asset_id)
            else:
                rest.append((asset_id, row))
        if len(rest) == len(pending):
            unresolved = sorted(asset_id for asset_id, _ in rest)
            raise _refuse(
                REASON_ASSET_CANDIDATE_UNRESOLVED,
                f"{len(unresolved)} asset row(s) reference a candidate asset that is neither "
                f"present earlier in the catalog nor insertable in any order "
                f"(cycle or dangling reference): {', '.join(unresolved[:5])}",
            )
        pending = rest
    return ordered


def _plan_block(payload: Mapping[str, Any], key: str) -> Mapping[str, Any] | None:
    """三块非资产数据里的一块：**缺这一键 = `None`（跳过这一块，但仍然写它的标记）**。

    `textVersions` / `projectAssetAnchors` 两块的行形状交给 P3 的两个仓库去拒
    （它们的 `.replace_all` 在开事务**之前**把整批编码完，契约拒绝带 `[.._row_contract]`
    marker）；这里只挡"整块不是对象"这一格——那一格它们的 `_as_block` 也会拒，
    但在**规划期**拒掉能让"一个字节都没写"这条更早成立。
    """
    raw = payload.get(key, _MISSING)
    if raw is _MISSING:
        return None
    if not isinstance(raw, Mapping):
        raise _refuse(
            REASON_BLOCK_NOT_AN_OBJECT,
            f"{key} must be an object, got {type(raw).__name__}",
        )
    return raw


# ── 写：一个事务罩四块 + 三个块标记 ────────────────────────────────────


def _write_blocks(store: VaultStore, plan: dict[str, Any]) -> dict[str, int]:
    """四块**同一个事务**（顺序：`assets` → `canvasTags` → `textVersions` → `projectAssetAnchors`）。

    **为什么一个事务罩四块**：
    "搬一半 = 目录与库不一致" ⇒ 要么四块全落、要么一块不落。
    块标记写在**同一个事务里、各自块之后**（见模块 docstring"四块数据与四个标记"）。

    三种异常各自的归宿：
    - `ValueError`（P3 两个仓库的行契约 / 时间）⇒ 包成**拒搬**（P6-4）；
    - `sqlite3.IntegrityError`（引擎：NOT NULL / UNIQUE / **外键**）⇒ **原样穿出去**（引擎约束不翻译）；
    - 其余 ⇒ 原样穿出去。
    前两种都会让**整个事务回滚**（四块一起不落）——这正是"整批不搬"。
    """
    repo = AssetRepo(store)
    versions = TextVersionRepo(store)
    anchors = ProjectAnchorRepo(store)
    timestamp = now_ms()
    counts: dict[str, int] = {}
    try:
        with store.write_transaction():
            counts["migrated_count"], counts["skipped_count"] = _write_asset_block(
                repo, plan[BLOCK_ASSETS]
            )
            tags = plan[BLOCK_CANVAS_TAGS]
            if tags is not None:
                repo.set_canvas_tags(tags)
            _write_marker_in_transaction(store, BLOCK_MARKER_KEYS[BLOCK_CANVAS_TAGS], timestamp)
            text_versions = plan[BLOCK_TEXT_VERSIONS]
            if text_versions is not None:
                versions.replace_all(text_versions)
            _write_marker_in_transaction(
                store, BLOCK_MARKER_KEYS[BLOCK_TEXT_VERSIONS], timestamp
            )
            anchors_block = plan[BLOCK_PROJECT_ANCHORS]
            if anchors_block is not None:
                anchors.replace_all(anchors_block)
            _write_marker_in_transaction(
                store, BLOCK_MARKER_KEYS[BLOCK_PROJECT_ANCHORS], timestamp
            )
    except ValueError as error:
        raise _refuse(REASON_ROW_CONTRACT, str(error)) from error
    return counts


def _write_asset_block(
    repo: AssetRepo, rows: Sequence[tuple[str, Mapping[str, Any]]]
) -> tuple[int, int]:
    """`assets` 那一块：逐行走 `insert_row_and_persist`（`INSERT OR IGNORE` 的语义）。

    返回 `(migrated, skipped)` 两个计数。
    “skipped” = 路径已被在册行占住（`ON CONFLICT (path) DO NOTHING`）：不是错误，
    但**不许静默**，warn 一句“watcher 已经入册过”。
    """
    migrated = 0
    skipped = 0
    for asset_id, row in rows:
        if repo.insert_row_and_persist(row):
            migrated += 1
        else:
            skipped += 1
            logger.warning(
                "[migrate] skipped legacy asset row (its path is already enrolled): id=%s path=%s",
                asset_id,
                row.get("path"),
            )
    return migrated, skipped


def _upsert_workspace_meta(
    connection: Any, key: str, timestamp_ms: int
) -> None:
    """在当前事务里 UPSERT 一个 workspace_meta 键（值为时间戳字符串）。"""
    connection.execute(UPSERT_META_SQL, (key, str(timestamp_ms)))


def _write_marker_in_transaction(store: VaultStore, key: str, timestamp_ms: int) -> None:
    """块标记：必须在调用方已经开着的事务里，与它标记的数据同生共死。"""
    _upsert_workspace_meta(store._connection, key, timestamp_ms)


# ── 落盘的最后两步：**先改名、后写标记**────────────────────────────────


def _backup_name(source: Path, timestamp_ms: int) -> str:
    """备份文件名：带迁移时间戳，且不再落在任何读取路径上。"""
    return f"{source.name}.migrated-{timestamp_ms}.bak"


def _rename_to_backup(source: Path, timestamp_ms: int) -> str:
    """把源文件改名成带时间戳的 `.bak`，不删除也不覆盖已有备份。

    Why 用 `os.rename` 而不是 `os.replace`：同名 `.bak` 已存在时必须抛错，
    不能悄悄覆盖上一份备份。
    """
    backup = source.with_name(_backup_name(source, timestamp_ms))
    if backup.exists():
        raise FileExistsError(f"同名备份已存在，拒绝覆盖：{backup.name}")
    os.rename(source, backup)
    return str(backup)


def _already_migrated_outcome(source: Path) -> dict[str, Any]:
    """已迁移出口：标记已存在时返回；若源文件仍在，明确告警它不会再被搬迁。"""
    if _catalog_stat(source) is not None:
        logger.warning(
            "[migrate] %s is present and is being IGNORED (the workspace index already "
            "carries the %s marker); its rows are NOT in the index",
            JSON_CATALOG_FILENAME,
            CATALOG_MIGRATION_KEY,
        )
    return {"outcome": OUTCOME_ALREADY_MIGRATED}


def _build_migration_plan(payload: Mapping[str, Any]) -> dict[str, Any]:
    """把校验后的旧目录规划成四块写入方案。"""
    return {
        BLOCK_ASSETS: _plan_assets(payload),
        BLOCK_CANVAS_TAGS: _plan_block(payload, JSON_CATALOG_CANVAS_TAGS_KEY),
        BLOCK_TEXT_VERSIONS: _plan_block(payload, JSON_CATALOG_TEXT_VERSIONS_KEY),
        BLOCK_PROJECT_ANCHORS: _plan_block(payload, JSON_CATALOG_PROJECT_ASSET_ANCHORS_KEY),
    }


def _migrated_outcome(backup_path: str, counts: Mapping[str, int]) -> dict[str, Any]:
    """迁移成功出口：按既有形状带计数与备份路径。"""
    return {
        "outcome": OUTCOME_MIGRATED,
        "migrated_count": counts["migrated_count"],
        "skipped_count": counts["skipped_count"],
        "backup_path": backup_path,
    }


def migrate_from_json(store: VaultStore) -> dict[str, Any]:
    """把 `<ws>/vault.json` 搬进库；幂等，第二次调用是 no-op。

    出口形状：`already_migrated` / `fresh_workspace` / `migrated`。迁移失败仍分三类：
    `MigrationFailedError`（规划期拒搬，源文件不动）、`sqlite3.IntegrityError`（引擎
    约束原样穿出）、`OverflowError`（P3 两个域的整数列仍可能越界）。
    """
    source = Path(store.workspace_dir) / JSON_CATALOG_FILENAME

    # ① 标记先读：已被迁移过就不再碰源文件。
    if _read_marker(store, CATALOG_MIGRATION_KEY) is not None:
        return _already_migrated_outcome(source)

    # ② 源文件缺席：正常空工作区，不写标记、不告警。
    if _catalog_stat(source) is None:
        return {"outcome": OUTCOME_FRESH_WORKSPACE}

    # ③ 读源料并完成全部规划期校验（都在第一个写动作之前）。
    payload = _load_catalog(source)
    plan = _build_migration_plan(payload)

    # ④ 单事务写四块与三个块标记。
    counts = _write_blocks(store, plan)

    # ⑤ 先改名：之前的任何异常都让源文件原地不动。
    timestamp = now_ms()
    backup_path = _rename_to_backup(source, timestamp)

    # ⑥ 后写总标记：写完才等于“搬过了”。
    _write_marker(store, CATALOG_MIGRATION_KEY, timestamp)
    logger.info(
        "[migrate] %s renamed to %s (%d asset row(s) enrolled, %d skipped)",
        JSON_CATALOG_FILENAME,
        backup_path,
        counts["migrated_count"],
        counts["skipped_count"],
    )
    return _migrated_outcome(backup_path, counts)

# 本模块对外**不承诺**任何"顺手"的成员：包顶层 `__init__.py` 由 P1 独家定稿
# （包内 import 约定），本模块一律按模块路径 import：
#     from canvas.vault_store.migrate import migrate_from_json
