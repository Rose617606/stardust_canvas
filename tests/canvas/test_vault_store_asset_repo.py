"""`AssetRepo` 的逐口契约测试（正常 + 边界 + 异常）。

契约要点（依据一律是源码与迁移 DDL）：

| 项 | 依据 |
|---|---|
| 公开写口 | `src/canvas/vault_store/repo.py` 的 `AssetRepo`：事务边界 / 错误类型 / 幂等性逐口钉住 |
| 行 ↔ 列映射 | `src/canvas/vault_store/repo.py` 的 `_row_from_record` 与 `_columns_from_row`：`fileSize`↔`size`、**`time`↔`created_at`** 的 ISO 定宽串 ↔ epoch ms |
| 错误类型学 | `NOT NULL`/`UNIQUE` **让引擎抛** `sqlite3.IntegrityError`；`move` 的 `path_taken` 在 repo 层返回 outcome（不抛） |
| 并发判据 | 「读-改-写必须落在同一个写事务里」＋「`unique_path` 的**查+插同事务**」（TOCTOU） |
| 读不做行缓存 | `AssetRepo` 的字段只有 `_store`：读 = 一条 SELECT + `_row_from_record` 映射 |
| 包内约定 | 子仓库**按模块路径** import，不经过包顶层（见本文件顶部的 import） |

**两条硬事实**：

1. ★ **`type` 不是列，它住在 `metadata` 里**。`src/canvas/vault_store/migrations/0001_stardust_vault.sql`
   的 `assets` 表没有 `type` / `category` 列（业务类别由应用层从 `mime_type` 派生）。`type` 落
   `metadata` 列 JSON 的保留键 `META_TYPE_KEY`（`src/canvas/vault_store/repo.py` 的
   `META_TYPE_KEY`）；读的时候取出该键、并把它从**用户可见**的 metadata 里剥掉。本包按此实现：
   `type` 进 `metadata.__type`、出网时剥掉，**对外契约因此不丢**。
2. ★ **单连接上读也要进同一把锁**。那把锁是 `pysqlite` 那条**共享连接**的串行点（同一个
   `Connection` 不能同时被两个线程 step；同一条连接上的并发 SELECT 还会**脏读**到别人未提交的
   事务）。所以 `AssetRepo` 的**每个**公开口都进 `store.write_lock`；写口再叠一层
   `BEGIN IMMEDIATE`（`store.write_transaction()`），读口只进锁——单条 SELECT 自带一致性，
   不需要事务。这条由 `test_reads_are_serialized_...` 与
   `test_reads_do_not_see_an_uncommitted_write_transaction` 两条钉住。

**三处"没有异常格"的直说**（不假装每口都有第三种失败）：

- `mark_soft_deleted` / `mark_missing` / `clear_candidate` 一族的失败模式**只有**
  `UPDATE … WHERE …` 命中 0 行 ⇒ 返回 `False`，端口约定就是「不抛」；它们没有"异常格"，
  测试里用边界用例（未知键 / 非字符串键）覆盖。
- `commit_changes` / `set_canvas_tags` 的异常格 = `ValueError`（行不在册 / 改身份，`src/canvas/vault.py` 的 `Vault.commit_changes`）
  与 `AssetTimeError`（时间不可往返）两种，都要求**整段不落盘**。
- `move_row_to_path` 的 `path_taken` **不是异常**：这一格逐口约定，不许统一成抛。
"""

from __future__ import annotations

import calendar
import os
import posixpath
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

import pytest

# `Vault` 只用在一条 A/B 对照里：同一份 `fields`，两个实现写出来的 `birthtime_ms`
# 必须同值。`Vault` 已委派到 `AssetRepo` ⇒ 那句 A/B 是同义反复，真正承重的是同一个
# 用例里的字面值断言。
from canvas.vault import Vault
from canvas.vault_store import VaultStore
from canvas.vault_store.repo import (
    ASSET_FIELD_CREATED_AT,
    ASSET_FIELD_SIZE,
    ASSET_STATUS_ACTIVE,
    ASSET_STATUS_MISSING,
    ASSETS_TABLE,
    META_TYPE_KEY,
    ROW_MOVE_KINDS,
    TAG_REGISTRY_META_KEY,
    AssetRepo,
    AssetTimeError,
    AssetSnapshot,
    epoch_ms_to_iso,
    iso_round_trips,
    iso_to_epoch_ms,
)

# 一个"定宽 ISO"样本：2026-01-01T00:00:00Z 的 epoch ms 是 **1767225600000**
# （2025-01-01 = 1735689600 s，2025 不是闰年 ⇒ +31_536_000 s）。这个数是**独立算出来**的，
# 不是从实现反推的；下面 `_expected_epoch_ms` 再用 `calendar.timegm` 走**另一条** stdlib 路径交叉验证。
_CANONICAL_TIME = "2026-01-01T00:00:00.000Z"
_CANONICAL_TIME_MS = 1_767_225_600_000
# 带毫秒的样本（`.789` 那一格要保住的就是"往返必须字节相同"）
_MILLIS_TIME = "2026-09-25T10:34:56.789Z"

# `_enroll` 那一族写出来的完整行（`src/canvas/vault.py` 的 `Vault._enroll`），键序**与它一致**——
# 行契约的键序就是这一份，读口按同一顺序吐回来（对外契约字节级不动）。
_ENROLLED_ROW_FIELDS = (
    "id",
    "path",
    "type",
    "name",
    "time",
    "fileSize",
    "quick_hash",
    "metadata",
    "status",
    "mtime_ms",
    "dev_id",
    "inode",
    "birthtime_ms",
    "mime_type",
    "updated_at",
    "candidate_asset_id",
    "candidate_path",
    "soft_deleted_at",
)

# `assets` 表里**本包从行写进去**的列（`0001_stardust_vault.sql` 的 `assets` 表，
# 含 `soft_deleted_at`）。写断言用它是为了
# 让"哪些列被写、哪些列留在默认值"看得见，而不是靠读实现。
_WRITTEN_COLUMNS = (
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


def _expected_epoch_ms(value: str) -> int:
    """独立路径算 epoch ms：`calendar.timegm` + 微秒整除（不碰被测实现）。"""
    parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ")
    return calendar.timegm(parsed.timetuple()) * 1000 + parsed.microsecond // 1000


def _open_repo(tmp_path: Path) -> tuple[VaultStore, AssetRepo]:
    store = VaultStore.open(tmp_path / "ws")
    return store, AssetRepo(store)


def _enrolled_row(asset_id: str = "asset-0001", path: str = "docs/alpha.png", **overrides: Any) -> dict[str, Any]:
    """`_enroll` 形状的完整行（`src/canvas/vault.py` 的 `Vault._enroll`），可按需覆盖单个格子。"""
    row: dict[str, Any] = {
        "id": asset_id,
        "path": path,
        "type": "image",
        "name": posixpath.basename(path),
        "time": _CANONICAL_TIME,
        "fileSize": 1234,
        "quick_hash": "a" * 32,
        "metadata": {},
        "status": ASSET_STATUS_ACTIVE,
        "mtime_ms": 1_700_000_000_000,
        "dev_id": 42,
        "inode": 4242,
        "birthtime_ms": 1_600_000_000_000,
        "mime_type": "image/png",
        "updated_at": 1_700_000_000_500,
        "candidate_asset_id": None,
        "candidate_path": None,
        "soft_deleted_at": None,
    }
    row.update(overrides)
    return row


def _text_row(asset_id: str = "asset-text-1", path: str = "note.md", **overrides: Any) -> dict[str, Any]:
    """`create_text_asset` 形状的**部分**行（`src/canvas/vault.py` 的 `Vault.create_text_asset`）：只有 8 个键。

    Why 单独备一个：它是"NOT NULL 列缺值"那条边界的现实样本（不是造出来的怪输入）。
    """
    row: dict[str, Any] = {
        "id": asset_id,
        "path": path,
        "type": "text",
        "name": posixpath.basename(path),
        "time": _CANONICAL_TIME,
        "fileSize": 11,
        "quick_hash": "b" * 32,
        "metadata": {},
    }
    row.update(overrides)
    return row


def _database_row(store: VaultStore, path: str) -> dict[str, Any] | None:
    """**直接查库**取原始列（不走被测的读口）——断言"落库形状"时用它。

    私有接缝 `store._connection` 是包内接缝（`src/canvas/vault_store/store.py` 的
    `VaultStore._connection`），测试直查库时用它。
    """
    cursor = store._connection.execute(
        f"SELECT * FROM {ASSETS_TABLE} WHERE path = ?", (path,)
    )
    names = [description[0] for description in cursor.description]
    row = cursor.fetchone()
    return None if row is None else dict(zip(names, row))


def _database_ids(store: VaultStore) -> list[str]:
    return [
        str(row[0])
        for row in store._connection.execute(
            f"SELECT id FROM {ASSETS_TABLE} ORDER BY id"
        )
    ]


def _meta_value(store: VaultStore, key: str = TAG_REGISTRY_META_KEY) -> Any:
    row = store._connection.execute(
        "SELECT value FROM workspace_meta WHERE key = ?", (key,)
    ).fetchone()
    return None if row is None else row[0]


# ---------------------------------------------------------------------------
# ① 时间那一格：ISO 定宽串 ↔ epoch ms（`iso_to_epoch_ms` / `epoch_ms_to_iso` / `iso_round_trips`）
# ---------------------------------------------------------------------------


def test_iso_to_epoch_ms_converts_the_canonical_shape() -> None:
    """正常：定宽 ISO → epoch ms（`src/canvas/vault_store/migrations/0001_stardust_vault.sql` 的
    `assets.created_at` 列类型是 `INTEGER`）。

    改坏了怎么红：转换写成"把整串按文本直存"→ 与 `_expected_epoch_ms` 按独立路径算出的整数不等。
    """
    assert iso_to_epoch_ms(_CANONICAL_TIME) == _CANONICAL_TIME_MS
    assert iso_to_epoch_ms(_MILLIS_TIME) == _expected_epoch_ms(_MILLIS_TIME)
    assert iso_to_epoch_ms("1970-01-01T00:00:00.000Z") == 0


def test_epoch_ms_to_iso_renders_the_canonical_shape() -> None:
    """正常：epoch ms → `Z` + **三位**毫秒（`_now_iso` 的形状，`src/canvas/vault.py` 的 `_now_iso`）。"""
    assert epoch_ms_to_iso(_CANONICAL_TIME_MS) == _CANONICAL_TIME
    assert epoch_ms_to_iso(0) == "1970-01-01T00:00:00.000Z"
    assert epoch_ms_to_iso(_expected_epoch_ms(_MILLIS_TIME)) == _MILLIS_TIME


@pytest.mark.parametrize(
    "value",
    [
        _CANONICAL_TIME,
        _MILLIS_TIME,
        "1970-01-01T00:00:00.000Z",
        "9999-12-31T23:59:59.999Z",
        "2026-02-29T00:00:00.000Z",  # 2026 不是闰年，但形状合法；strptime 会拒 ⇒ 见下面那条
    ],
)
def test_iso_round_trips_reports_true_for_the_canonical_shape(value: str) -> None:
    """往返判据（"字节级相等"）在定宽形状上必须为真。

    `2026-02-29` 这一格故意留着：它**形状**合法而**日历**非法 ⇒ `iso_to_epoch_ms` 会抛
    （不是静默兜底），所以本用例对它是"抛 = 也算不可往返"的另一半——见下一条参数化。
    """
    if value == "2026-02-29T00:00:00.000Z":
        assert iso_round_trips(value) is False
        return
    assert iso_round_trips(value) is True


@pytest.mark.parametrize(
    "value",
    [
        "2026-01-01T00:00:00+00:00",  # `+00:00` 后缀（`_now_iso` 的 docstring 点名的那一格）
        "2026-01-01T00:00:00.000000Z",  # 六位微秒
        "2026-01-01T00:00:00Z",  # 没有毫秒
        "2026-01-01",  # 只有日期
        "1767225600000",  # 已经是整数了，缺 `_project_time` 的降级分支，属调用方的事
        "2026-13-01T00:00:00.000Z",  # 形状对、月份非法
        "",
        None,
    ],
)
def test_iso_to_epoch_ms_rejects_anything_that_is_not_the_canonical_shape(value: Any) -> None:
    """异常：**只有** `Z` + 三位毫秒那一种形状收；其余一律抛具名 reason。

    Why 不做宽松解析（连 `"2026"` 这种也收）：这一格的口径是"**过不了往返就整批不搬 +
    抛具名 reason**"——静默兜底（取当下时间）等于在用户不知情时改了他的数据。
    """
    with pytest.raises(AssetTimeError) as raised:
        iso_to_epoch_ms(value)
    assert raised.value.reason == "asset-time-not-canonical-iso"


def test_iso_round_trips_is_false_for_non_canonical_values() -> None:
    """边界：`iso_round_trips` 是**判据函数**（给迁移器用），不是断言。"""
    assert iso_round_trips(_CANONICAL_TIME) is True
    assert iso_round_trips("2026-01-01T00:00:00.000000Z") is False
    assert iso_round_trips("2026-01-01T00:00:00+00:00") is False
    assert iso_round_trips(None) is False


# ---------------------------------------------------------------------------
# ② 行 ↔ 列映射：往返、`type` 的住处、NOT NULL 兜底
# ---------------------------------------------------------------------------


def test_full_row_round_trip_is_key_for_key_equal(tmp_path: Path) -> None:
    """正常：`_enroll` 形状的整行 进库→出库 **逐键相等**（含键序，对外契约的字节级口径）。

    改坏了怎么红：少映射一格（比如 `birthtime_ms`）、`time` 不做转换、`type` 没进
    `metadata.__type`、读口多吐一列 —— 任一条都让本用例红。
    """
    store, repo = _open_repo(tmp_path)
    try:
        row = _enrolled_row()
        assert repo.ensure_enrolled(row).inserted is True
        assert repo.get(row["id"]) == row
        assert list(repo.get(row["id"])) == list(_ENROLLED_ROW_FIELDS)

        stored = _database_row(store, row["path"])
        assert stored is not None
        assert stored["size"] == row[ASSET_FIELD_SIZE]
        assert stored["created_at"] == _CANONICAL_TIME_MS
        assert stored["updated_at"] == row["updated_at"]
    finally:
        store.close()


def test_type_lives_in_metadata_under_the_reserved_key_and_is_stripped_on_read(tmp_path: Path) -> None:
    """`type` 不是列：它进 `metadata` 的保留键 `META_TYPE_KEY`、出网时被剥掉。

    改坏了怎么红：把 `type` 丢掉（⇒ 调用方 `existing["type"]` KeyError，
    `files_import.py` 的 `_existing_row_projection`）或把 `__type` 留在用户可见的 metadata 里（⇒ 与既有行
    字节不等）。
    """
    store, repo = _open_repo(tmp_path)
    try:
        row = _enrolled_row(metadata={"prompt": "hello"})
        repo.ensure_enrolled(row)
        stored = _database_row(store, row["path"])
        assert stored is not None
        assert META_TYPE_KEY in stored["metadata"]
        assert '"image"' in stored["metadata"]

        read_back = repo.get(row["id"])
        assert read_back is not None
        assert read_back["type"] == "image"
        assert read_back["metadata"] == {"prompt": "hello"}
        assert META_TYPE_KEY not in read_back["metadata"]
    finally:
        store.close()


def test_partial_row_gets_the_documented_defaults_for_not_null_columns(tmp_path: Path) -> None:
    """边界：`create_text_asset` 那种**部分行**也要能进库（NOT NULL 列由本包兜底）。

    兜底表（每格的依据都在 `src/canvas/vault_store/repo.py` 的 `_columns_from_row` 里）：
    `status` ← 列默认值 `'active'`（`0001_stardust_vault.sql` 的 `assets.status`）；
    `size` ← `fileSize`，缺则 `0`；`mtime_ms` ← 缺则 `0`；`name` ← 缺则 `basename(path)`；
    `updated_at` ← 缺则**取 `created_at`**（`src/canvas/vault.py` 的 `Vault._enroll` 的"入册那一刻两者同值"）；
    `created_at` 缺 → **不兜底，让引擎抛**（见下一条异常用例）。

    改坏了怎么红：兜底改成 None ⇒ `IntegrityError: NOT NULL constraint failed`。
    """
    store, repo = _open_repo(tmp_path)
    try:
        row = _text_row()
        assert repo.insert_row_and_persist(row) is True
        read_back = repo.get(row["id"])
        assert read_back is not None
        assert read_back["status"] == ASSET_STATUS_ACTIVE
        assert read_back["fileSize"] == row["fileSize"]
        assert read_back["mtime_ms"] == 0
        assert read_back["name"] == "note.md"
        assert read_back["updated_at"] == _CANONICAL_TIME_MS
        assert read_back["type"] == "text"
        # 填出来的那些键**都在**契约键表里（不是多出来的野键）
        assert set(read_back) == set(_ENROLLED_ROW_FIELDS)
    finally:
        store.close()


def test_a_row_without_a_usable_time_raises_instead_of_being_silently_stamped(tmp_path: Path) -> None:
    """异常：`time` 缺 / 坏 ⇒ **抛**。

    `time` 缺时连 NOT NULL 都不满足 ⇒ 引擎抛 `IntegrityError`；`time` 是坏形状 ⇒
    `AssetTimeError`。两条都不许写成"取当下"。
    """
    store, repo = _open_repo(tmp_path)
    try:
        with pytest.raises(AssetTimeError):
            repo.insert_row_and_persist(_enrolled_row(time="2026-01-01T00:00:00+00:00"))

        broken = _enrolled_row(asset_id="asset-0002", path="docs/beta.png")
        del broken["time"]
        with pytest.raises(sqlite3.IntegrityError):
            repo.insert_row_and_persist(broken)

        assert _database_ids(store) == []  # 两条都没落盘
    finally:
        store.close()


def test_metadata_column_that_is_null_or_not_an_object_reads_back_as_empty_object(tmp_path: Path) -> None:
    """边界：`metadata` 列 NULL / 不是对象 ⇒ 行上是 `{}`（行契约里这一格恒为 dict）。

    Why 不把无法解析的原始 blob 留进行里：那会让 `metadata["tagIds"]` 这种读法当场炸。
    读不成对象时按空对象处理并记一条 warning（`src/canvas/vault_store/repo.py` 的
    `_split_metadata`）；坏串的转存属于写路径，不是读口。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.insert_row_and_persist(_enrolled_row())
        repo.insert_row_and_persist(_enrolled_row(asset_id="asset-0002", path="docs/beta.png"))
        store._connection.execute(
            f"UPDATE {ASSETS_TABLE} SET metadata = NULL WHERE path = ?", ("docs/alpha.png",)
        )
        store._connection.execute(
            f"UPDATE {ASSETS_TABLE} SET metadata = '[]' WHERE path = ?", ("docs/beta.png",)
        )
        assert repo.get("asset-0001")["metadata"] == {}
        assert repo.get("asset-0002")["metadata"] == {}
    finally:
        store.close()


def test_the_four_columns_we_have_no_value_for_are_left_null(tmp_path: Path) -> None:
    """边界：`full_hash` / `width` / `height` / `duration_ms` —— 列在、**值 NULL**。

    改坏了怎么红：把行里没有的四格写成 0 / 空串 ⇒ 本用例红（它们必须仍是 NULL，
    因为"本仓没有值"不是"值是 0"）。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row())
        stored = _database_row(store, "docs/alpha.png")
        assert stored is not None
        for column in ("full_hash", "width", "height", "duration_ms"):
            assert stored[column] is None
    finally:
        store.close()


# ---------------------------------------------------------------------------
# ③ 读口（`AssetRepo.get` / `get_by_path` / `get_by_path_unfiltered` / `list` / …）
# ---------------------------------------------------------------------------


def test_get_sees_soft_deleted_rows_while_get_by_path_does_not(tmp_path: Path) -> None:
    """软删的三态：`get` 看得见、`get_by_path` 看不见、unfiltered 看得见。

    依据是三条 SQL 的 WHERE：`SELECT_BY_ID_SQL` 不过滤软删、
    `SELECT_BY_PATH_NOT_SOFT_DELETED_SQL` 带 `soft_deleted_at IS NULL`、
    `SELECT_BY_PATH_UNFILTERED_SQL` 不过滤（`src/canvas/vault_store/repo.py`）。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row())
        assert repo.mark_soft_deleted("docs/alpha.png", 1_770_000_000_000) is True

        assert repo.get("asset-0001") is not None
        assert repo.get_by_path("docs/alpha.png") is None
        assert repo.get_by_path_unfiltered("docs/alpha.png") is not None
    finally:
        store.close()


def test_list_is_ordered_by_created_at_then_id_and_ignores_soft_delete(tmp_path: Path) -> None:
    """`list` = `SELECT … FROM assets ORDER BY created_at, id`（`src/canvas/vault_store/repo.py`
    的 `SELECT_LIST_SQL`）——**不过滤软删**。

    这一条钉的是 `vault.list()`（`src/canvas/vault.py` 的 `Vault.list`）：那条 SQL 一个 WHERE 都没有。
    整数序与 `time` 字符串字典序在这里必须给出**同一个顺序**。
    """
    store, repo = _open_repo(tmp_path)
    try:
        # 三格时间刻意摆成"整数序与字符串序会分叉"的样子：c 与 a 同刻、b 在九月。
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-b", path="docs/b.png", time=_MILLIS_TIME))
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-a", path="docs/a.png"))
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-c", path="docs/c.png"))
        repo.mark_soft_deleted("docs/c.png", 1_770_000_000_000)

        expected = ["asset-a", "asset-c", "asset-b"]  # created_at 升序，同刻按 id
        assert [row["id"] for row in repo.list()] == expected
        assert repo.list()[1]["id"] == "asset-c", "软删的行照样在 list 里（list 的 SQL 不过滤软删）"
        # 同一份数据按 (time, id) 字符串排 —— 与上面必须同序（"当且仅当"）
        assert [row["id"] for row in sorted(repo.list(), key=lambda r: (r["time"], r["id"]))] == expected
    finally:
        store.close()


def test_list_all_active_missing_filter_and_order_by_path(tmp_path: Path) -> None:
    """三条名单口的过滤与序（`AssetRepo.list_all` / `list_active` / `list_missing`）：
    `list_all` 只要没软删、两条带 `status`。"""
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-b", path="docs/b.png"))
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-a", path="docs/a.png"))
        repo.ensure_enrolled(
            _enrolled_row(asset_id="asset-m", path="docs/m.png", status=ASSET_STATUS_MISSING)
        )
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-d", path="docs/d.png"))
        repo.mark_soft_deleted("docs/d.png", 1_770_000_000_000)

        assert [row["path"] for row in repo.list_all()] == ["docs/a.png", "docs/b.png", "docs/m.png"]
        assert [row["path"] for row in repo.list_active()] == ["docs/a.png", "docs/b.png"]
        assert [row["path"] for row in repo.list_missing()] == ["docs/m.png"]
    finally:
        store.close()


def test_count_active_counts_only_active_and_not_soft_deleted(tmp_path: Path) -> None:
    """`SELECT COUNT(*) … WHERE status='active' AND soft_deleted_at IS NULL`
    （`src/canvas/vault_store/repo.py` 的 `COUNT_ACTIVE_SQL`）。"""
    store, repo = _open_repo(tmp_path)
    try:
        assert repo.count_active() == 0
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-a", path="docs/a.png"))
        repo.ensure_enrolled(
            _enrolled_row(asset_id="asset-m", path="docs/m.png", status=ASSET_STATUS_MISSING)
        )
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-d", path="docs/d.png"))
        assert repo.count_active() == 2
        repo.mark_soft_deleted("docs/d.png", 1_770_000_000_000)
        assert repo.count_active() == 1
    finally:
        store.close()


def test_find_hash_size_match_applies_all_four_conditions(tmp_path: Path) -> None:
    """四道判据（`src/canvas/vault_store/repo.py` 的 `SELECT_HASH_SIZE_MATCH_SQL`）：
    hash+size 都对、`active`、**不是自己**、没软删。

    边界：空 `quick_hash` 直接回 `None`（`src/canvas/vault.py` 的 `Vault.find_hash_size_match`：`= ?` 对 NULL 恒假）；
    `ORDER BY id LIMIT 1` 的确定性由"两个都命中时取 id 小的"钉住。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(
            _enrolled_row(asset_id="asset-b", path="docs/b.png", quick_hash="h" * 32, fileSize=7)
        )
        repo.ensure_enrolled(
            _enrolled_row(asset_id="asset-a", path="docs/a.png", quick_hash="h" * 32, fileSize=7)
        )
        repo.ensure_enrolled(
            _enrolled_row(
                asset_id="asset-m",
                path="docs/m.png",
                quick_hash="h" * 32,
                fileSize=7,
                status=ASSET_STATUS_MISSING,
            )
        )
        repo.ensure_enrolled(
            _enrolled_row(
                asset_id="asset-s",
                path="docs/s.png",
                quick_hash="h" * 32,
                fileSize=7,
                soft_deleted_at=1_770_000_000_000,
            )
        )
        # 全 5 条都同 hash/size：active 且没软删的只有 a/b
        assert repo.find_hash_size_match("h" * 32, 7, "zzz")["id"] == "asset-a"
        assert repo.find_hash_size_match("h" * 32, 7, "asset-a")["id"] == "asset-b"
        assert repo.find_hash_size_match("h" * 32, 8, "zzz") is None  # size 不同
        assert repo.find_hash_size_match("h" * 32, 7, "asset-a")["id"] != "asset-a"  # 排除自己
        # `exclude_id` 不是字符串 ⇒ **不排除任何人**（`src/canvas/vault.py` 的 `Vault.find_hash_size_match` 的 Python `!=`；
        # SQL 的 `id != NULL` 会恒假 —— 这一格是本条用例专门钉住的语义对齐）
        assert repo.find_hash_size_match("h" * 32, 7, None)["id"] == "asset-a"
        assert repo.find_hash_size_match("", 7, "zzz") is None
        assert repo.find_hash_size_match(None, 7, "zzz") is None
    finally:
        store.close()


def test_find_hash_size_match_ignores_missing_and_soft_deleted_candidates(tmp_path: Path) -> None:
    """只有 `missing` / 软删的行时回 `None`（拿它们当候选等于两行一起消失，`src/canvas/vault.py` 的 `Vault.find_hash_size_match`）。"""
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(
            _enrolled_row(
                asset_id="asset-m",
                path="docs/m.png",
                quick_hash="h" * 32,
                fileSize=7,
                status=ASSET_STATUS_MISSING,
            )
        )
        assert repo.find_hash_size_match("h" * 32, 7, "zzz") is None
    finally:
        store.close()


def test_rows_tagged_with_copies_the_original_two_step_read(tmp_path: Path) -> None:
    """`rows_tagged_with`：先 `WHERE metadata IS NOT NULL`，再 Python 侧过滤。

    三格都要在：**元数据读不成对象的行不算**、`tagIds` 里非字符串的项不算、
    没有这一键的行不算。次序是"`SELECT` 的 rowid 次"＝本包的插入序。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(
            _enrolled_row(asset_id="asset-a", path="docs/a.png", metadata={"tagIds": ["t1", 7]})
        )
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-b", path="docs/b.png", metadata={}))
        repo.ensure_enrolled(
            _enrolled_row(asset_id="asset-c", path="docs/c.png", metadata={"tagIds": ["t2"]})
        )
        store._connection.execute(
            f"UPDATE {ASSETS_TABLE} SET metadata = 'not json' WHERE path = ?", ("docs/b.png",)
        )

        assert [row["id"] for row in repo.rows_tagged_with("t1")] == ["asset-a"]
        assert [row["id"] for row in repo.rows_tagged_with("t2")] == ["asset-c"]
        assert repo.rows_tagged_with("nope") == []
        assert repo.rows_tagged_with(None) == []
    finally:
        store.close()


def test_snapshot_returns_both_views_sharing_one_object_per_row(tmp_path: Path) -> None:
    """`snapshot` 的**一次遍历**性质（`AssetRepo.snapshot`）：两张表里同一行是**同一个对象**。

    Why 钉住"同一个对象"：`AssetRepo.snapshot` 一次 `SELECT` 全表、逐行建一份 dict，
    两张表共用同一份行对象；分成两次读会让 `by_id` 有某行而 `by_path` 没有 ⇒ 假 404。
    `by_id`/`by_path` 取的是**全表**（不过滤软删，与 `Vault.snapshot` 的两张表同）。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-a"))
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-d", path="docs/delta.png"))
        repo.mark_soft_deleted("docs/delta.png", 1_770_000_000_000)

        snapshot = repo.snapshot()
        assert isinstance(snapshot, AssetSnapshot)
        assert set(snapshot.by_id) == {"asset-a", "asset-d"}
        assert set(snapshot.by_path) == {"docs/alpha.png", "docs/delta.png"}
        assert snapshot.by_id["asset-a"] is snapshot.by_path["docs/alpha.png"]

        snapshot.by_id["asset-a"]["name"] = "mutated"
        assert repo.get("asset-a")["name"] == "alpha.png"  # 快照是那一刻的副本
    finally:
        store.close()


def test_canvas_tags_is_none_before_any_registry_is_written(tmp_path: Path) -> None:
    """`canvasTags` 这一键没建过时读口回 `None`（`src/canvas/vault.py` 的 `Vault.canvas_tags` 直接返回该键存储的内容）。"""
    store, repo = _open_repo(tmp_path)
    try:
        assert repo.canvas_tags() is None
    finally:
        store.close()


# ---------------------------------------------------------------------------
# ④ 逐口：`ensure_enrolled`
# ---------------------------------------------------------------------------


def test_ensure_enrolled_inserts_the_row_and_reports_inserted_true(tmp_path: Path) -> None:
    """正常：单事务 = `INSERT … ON CONFLICT(path) DO NOTHING` + **回读**
    （`src/canvas/vault_store/repo.py` 的 `INSERT_ROW_OR_IGNORE_SQL`）。"""
    store, repo = _open_repo(tmp_path)
    try:
        outcome = repo.ensure_enrolled(_enrolled_row())
        assert outcome.inserted is True
        assert outcome.row["id"] == "asset-0001"
        assert outcome.row == repo.get("asset-0001")
    finally:
        store.close()


def test_ensure_enrolled_is_idempotent_and_returns_the_existing_row(tmp_path: Path) -> None:
    """幂等：同路径第二次 ⇒ `inserted=False` + **回读给既有那一行**（不是新行）。"""
    store, repo = _open_repo(tmp_path)
    try:
        first = repo.ensure_enrolled(_enrolled_row())
        second = repo.ensure_enrolled(_enrolled_row(asset_id="asset-other", fileSize=999))
        assert first.inserted is True
        assert second.inserted is False
        assert second.row["id"] == "asset-0001"
        assert second.row["fileSize"] == 1234
        assert _database_ids(store) == ["asset-0001"]
    finally:
        store.close()


def test_ensure_enrolled_reads_back_a_soft_deleted_occupant_and_inserts_nothing(tmp_path: Path) -> None:
    """边界：占着路径的行**已软删**时也要读得到它（回读走 **unfiltered**）。

    依据：回读走 `src/canvas/vault_store/repo.py` 的 `SELECT_BY_PATH_UNFILTERED_SQL`
    （不过滤软删）。
    改坏了怎么红：回读改用过滤软删的那条 ⇒ 这里会走"row vanished"那一支抛出来。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row())
        repo.mark_soft_deleted("docs/alpha.png", 1_770_000_000_000)

        outcome = repo.ensure_enrolled(_enrolled_row(asset_id="asset-other"))
        assert outcome.inserted is False
        assert outcome.row["id"] == "asset-0001"
        assert outcome.row["soft_deleted_at"] == 1_770_000_000_000
    finally:
        store.close()


def test_ensure_enrolled_raises_when_the_read_back_finds_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """异常：回读取不到 ⇒ **抛**（`row vanished after upsert` 那一支）。

    Why 只能打桩来测：单写者前提下这一格不可达（这条防御是给并发写者的，本包只开
    一条连接）⇒ 用桩把回读打空，钉住"这一格不是静默返回"。
    """
    store, repo = _open_repo(tmp_path)
    try:
        monkeypatch.setattr(repo, "_select_row_by_path", lambda *args, **kwargs: None)
        with pytest.raises(RuntimeError):
            repo.ensure_enrolled(_enrolled_row())
    finally:
        store.close()


def test_ensure_enrolled_lets_engine_constraint_errors_through(tmp_path: Path) -> None:
    """异常：`path=None` ⇒ 引擎抛 `NOT NULL`（**不手抛伪造**）。

    改坏了怎么红：把 `IntegrityError` 吞成"拒绝"或手写 `ValueError` 伪造 ⇒ 本用例红。
    """
    store, repo = _open_repo(tmp_path)
    try:
        broken = _enrolled_row()
        broken["path"] = None  # 手改坏的行：`path TEXT NOT NULL UNIQUE`
        with pytest.raises(sqlite3.IntegrityError):
            repo.ensure_enrolled(broken)
        assert _database_ids(store) == []
    finally:
        store.close()


# ---------------------------------------------------------------------------
# ④ 逐口：insert_row_and_persist / move_row_to_path / delete_row_by_path
# ---------------------------------------------------------------------------


def test_insert_row_and_persist_inserts_and_returns_true(tmp_path: Path) -> None:
    """正常：插一行并立刻可见（返回 `True` 当且仅当引擎返回的改动行数 > 0）。"""
    store, repo = _open_repo(tmp_path)
    try:
        row = _enrolled_row()
        assert repo.insert_row_and_persist(row) is True
        assert repo.get(row["id"]) == row
    finally:
        store.close()


def test_insert_row_and_persist_returns_false_for_path_and_primary_key_conflicts(tmp_path: Path) -> None:
    """边界 + 幂等：**两种**冲突都回 `False`（「主键/唯一冲突 → False，不抛」）。

    路径冲突时**既有行一个字节不动**（不是覆盖）；同 id 换路径也回 False。
    本包用普通 INSERT + 按 `sqlite_errorname` 分拣，好让 NOT NULL 不被一起吞掉
    （见下一条；`src/canvas/vault_store/repo.py` 的 `_ROW_CONFLICT_ERROR_NAMES`）。
    """
    store, repo = _open_repo(tmp_path)
    try:
        assert repo.insert_row_and_persist(_enrolled_row()) is True
        assert repo.insert_row_and_persist(_enrolled_row(asset_id="asset-other", fileSize=999)) is False
        assert repo.get("asset-0001")["fileSize"] == 1234
        assert repo.insert_row_and_persist(_enrolled_row(path="docs/elsewhere.png")) is False
        assert repo.get_by_path("docs/elsewhere.png") is None
        assert _database_ids(store) == ["asset-0001"]
    finally:
        store.close()


def test_insert_row_and_persist_does_not_swallow_non_conflict_constraint_errors(tmp_path: Path) -> None:
    """异常：`NOT NULL` 不是"冲突"⇒ 必须抛出去（这个分拣的第一格）。

    改坏了怎么红：`except IntegrityError: return False` ⇒ 本用例红（那会把"这行根本
    写不进去"误报成"路径被占了"，调用方按后者分支就丢了数据）。
    """
    store, repo = _open_repo(tmp_path)
    try:
        broken = _enrolled_row()
        broken["path"] = None
        with pytest.raises(sqlite3.IntegrityError):
            repo.insert_row_and_persist(broken)
        assert _database_ids(store) == []
    finally:
        store.close()


def test_candidate_pointer_is_guarded_by_the_engine_foreign_key(tmp_path: Path) -> None:
    """★ 候选指针有引擎级 FK：`src/canvas/vault_store/migrations/0001_stardust_vault.sql` 的
    `assets.candidate_asset_id` 列声明 `REFERENCES assets(id) ON DELETE SET NULL`，
    而 `VaultStore` 开库就 `PRAGMA foreign_keys = ON`（`src/canvas/vault_store/store.py` 的
    `VaultStore`）。两格都要在：

    * 指向**不在册**的 id ⇒ 引擎抛 `IntegrityError`；
    * 那个候选行被删 ⇒ 指针**自动置 NULL**，`candidate_path` 那一格留着——候选在两次
      对账之间被删掉时，missing 行指向"没有候选"。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(
            _enrolled_row(asset_id="asset-m", path="docs/m.png", status=ASSET_STATUS_MISSING)
        )
        with pytest.raises(sqlite3.IntegrityError):
            repo.set_candidate("asset-m", "asset-ghost", "docs/ghost.png", 1)

        repo.ensure_enrolled(_enrolled_row(asset_id="asset-cand", path="docs/cand.png"))
        assert repo.set_candidate("asset-m", "asset-cand", "docs/cand.png", 2) is True
        assert repo.delete_row_by_path("docs/cand.png") is True
        assert repo.get("asset-m")["candidate_asset_id"] is None
        assert repo.get("asset-m")["candidate_path"] == "docs/cand.png"  # 冗余那一格留着
    finally:
        store.close()


def test_move_row_to_path_moves_and_renames_to_the_new_basename(tmp_path: Path) -> None:
    """正常：按**旧路径**定位、按 **id** 换 `path`+`name`（`src/canvas/asset_handlers.py` 的
    `AssetHandlers.handle_rename` 调它）。

    `name` 取**新路径的 basename**（不是调用方另外给的名字）；`updated_at` **不动**
    ——这是既有语义（`src/canvas/vault.py` 的 `Vault.move_row_to_path`）；与"改名同时动
    `updated_at`"的做法不同，`Vault.move_row_to_path` 的 docstring 里记着这一格。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row())
        outcome = repo.move_row_to_path("docs/alpha.png", "docs/renamed.png")
        assert outcome.kind == "moved"
        assert outcome.row["id"] == "asset-0001"
        assert outcome.row["path"] == "docs/renamed.png"
        assert outcome.row["name"] == "renamed.png"
        assert outcome.row["updated_at"] == 1_700_000_000_500
        assert repo.get_by_path("docs/alpha.png") is None
        assert repo.get("asset-0001")["path"] == "docs/renamed.png"
    finally:
        store.close()


def test_move_row_to_path_returns_no_such_row_for_an_unknown_old_path(tmp_path: Path) -> None:
    """边界：旧路径上没有行 ⇒ `no-such-row`（这一格不静默返回）。"""
    store, repo = _open_repo(tmp_path)
    try:
        outcome = repo.move_row_to_path("docs/missing.png", "docs/new.png")
        assert outcome.kind == "no-such-row"
        assert outcome.row is None
        assert repo.list() == []
    finally:
        store.close()


def test_move_row_to_path_returns_path_taken_instead_of_raising(tmp_path: Path) -> None:
    """异常格（**逐口约定**）：新路径被别人占着 ⇒ `path-taken`，**不抛**。

    依据：改名路由（`src/canvas/asset_handlers.py` 的 `AssetHandlers.handle_rename`）
    撞到 `path-taken` 只记 warning 再返回；对账相位体撞 UNIQUE 才抛
    （`src/canvas/vault.py` 的 `Vault._replace_row`）。**两种处置不许统一。**
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row())
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-0002", path="docs/beta.png"))
        outcome = repo.move_row_to_path("docs/alpha.png", "docs/beta.png")
        assert outcome.kind == "path-taken"
        assert repo.get("asset-0001")["path"] == "docs/alpha.png"
        assert repo.get("asset-0002")["path"] == "docs/beta.png"
    finally:
        store.close()


def test_move_row_to_path_onto_its_own_path_is_a_move(tmp_path: Path) -> None:
    """边界：新路径 = 自己占着的那条 ⇒ 占位者是**自己**，照走（不判 path-taken）。"""
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row())
        outcome = repo.move_row_to_path("docs/alpha.png", "docs/alpha.png")
        assert outcome.kind == "moved"
        assert repo.get("asset-0001")["path"] == "docs/alpha.png"
    finally:
        store.close()


def test_move_row_to_path_onto_a_soft_deleted_occupant_is_path_taken(tmp_path: Path) -> None:
    """边界：占位者**已软删**仍算占位（软删的行仍占着 path，`src/canvas/vault.py` 的 `Vault._is_path_taken`）。"""
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row())
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-0002", path="docs/beta.png"))
        repo.mark_soft_deleted("docs/beta.png", 1_770_000_000_000)
        assert repo.move_row_to_path("docs/alpha.png", "docs/beta.png").kind == "path-taken"
    finally:
        store.close()


def test_delete_row_by_path_deletes_even_a_soft_deleted_row(tmp_path: Path) -> None:
    """正常 + 边界：硬删按路径（`src/canvas/vault_store/repo.py` 的 `DELETE_BY_PATH_SQL`）
    ——**软删的行也删**（硬删是 GC 步）。幂等：再删回 `False`。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row())
        repo.mark_soft_deleted("docs/alpha.png", 1_770_000_000_000)
        assert repo.delete_row_by_path("docs/alpha.png") is True
        assert repo.get("asset-0001") is None
        assert repo.delete_row_by_path("docs/alpha.png") is False
    finally:
        store.close()


def test_delete_row_by_path_handles_a_non_string_path(tmp_path: Path) -> None:
    """边界：非字符串路径 ⇒ `False`（不抛；`AssetRepo.delete_row_by_path` 的非字符串守卫）。"""
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row())
        assert repo.delete_row_by_path(None) is False
        assert repo.delete_row_by_path(7) is False
        assert repo.count_active() == 1
    finally:
        store.close()


# ---------------------------------------------------------------------------
# ④ 逐口：九个"一条 UPDATE 一格"的口
# ---------------------------------------------------------------------------


def test_mark_soft_deleted_sets_only_that_column(tmp_path: Path) -> None:
    """正常：`UPDATE assets SET soft_deleted_at = ? WHERE path = ?`
    （`src/canvas/vault_store/repo.py` 的 `MARK_SOFT_DELETED_SQL`）。

    ★ **不碰 `updated_at`**（那条 SET 只有一列；`src/canvas/vault.py` 的 `Vault._enroll` 的 Why）。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row())
        assert repo.mark_soft_deleted("docs/alpha.png", 1_770_000_000_000) is True
        row = repo.get("asset-0001")
        assert row["soft_deleted_at"] == 1_770_000_000_000
        assert row["updated_at"] == 1_700_000_000_500
    finally:
        store.close()


def test_mark_soft_deleted_is_idempotent_and_false_for_unknown_paths(tmp_path: Path) -> None:
    """幂等 + 边界：再打一次仍 `True`（命中即算改过），未知路径回 `False`、非字符串回 `False`。

    本口**没有异常格**：`UPDATE … WHERE` 的全部失败模式就是命中 0 行（「不抛，返回 `bool`（行不存在 → False）」）。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row())
        assert repo.mark_soft_deleted("docs/alpha.png", 1) is True
        assert repo.mark_soft_deleted("docs/alpha.png", 2) is True
        assert repo.get("asset-0001")["soft_deleted_at"] == 2
        assert repo.mark_soft_deleted("docs/nope.png", 3) is False
        assert repo.mark_soft_deleted(None, 3) is False
    finally:
        store.close()


def test_mark_missing_flips_status_and_keeps_the_identity_columns(tmp_path: Path) -> None:
    """正常：`SET status='missing', updated_at=?`
    （`src/canvas/vault_store/repo.py` 的 `MARK_MISSING_SQL`），**身份列保持原值**。

    那六格（path / dev_id / inode / quick_hash / birthtime_ms / mtime_ms）是下一轮对账
    把这个 id 重新绑回搬走的文件的**唯一凭据**（`src/canvas/vault.py` 的 `Vault.rebind_to_orphan`）。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row())
        assert repo.mark_missing("asset-0001", 1_770_000_000_111) is True
        row = repo.get("asset-0001")
        assert row["status"] == ASSET_STATUS_MISSING
        assert row["updated_at"] == 1_770_000_000_111
        for field in ("path", "dev_id", "inode", "quick_hash", "birthtime_ms", "mtime_ms"):
            assert row[field] == _enrolled_row()[field]
        assert [r["id"] for r in repo.list_missing()] == ["asset-0001"]
    finally:
        store.close()


def test_mark_missing_returns_false_for_unknown_ids_and_is_idempotent(tmp_path: Path) -> None:
    """幂等 + 边界：未知 id 回 `False`、非字符串 id 回 `False`、重复调用仍 `True`。"""
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row())
        assert repo.mark_missing("nope", 1) is False
        assert repo.mark_missing(None, 1) is False
        assert repo.mark_missing("asset-0001", 1) is True
        assert repo.mark_missing("asset-0001", 2) is True
    finally:
        store.close()


def test_mark_active_light_branch_updates_stat_columns_and_clears_the_candidate(tmp_path: Path) -> None:
    """正常（轻支）：只刷 `path/size/mtime_ms/dev_id/inode/updated_at`，**末尾清候选**。

    判据（`src/canvas/vault_store/repo.py` 的 `_FINGERPRINT_KEYS_MARK_ACTIVE`）：
    四键全缺 ⇒ 走轻支。轻支**不动 `name`**（那条 SET 里没有 name）。
    """
    store, repo = _open_repo(tmp_path)
    try:
        # 候选指针有 FK（`0001_stardust_vault.sql` 的 `assets.candidate_asset_id`）⇒ 先让被指的那一行在册
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-cand", path="docs/cand.png"))
        repo.ensure_enrolled(
            _enrolled_row(
                asset_id="asset-m",
                path="docs/m.png",
                status=ASSET_STATUS_MISSING,
                candidate_asset_id="asset-cand",
                candidate_path="docs/cand.png",
            )
        )
        assert (
            repo.mark_active(
                "asset-m",
                {"path": "docs/moved.png", "size": 99, "mtimeMs": 1_700_000_000_001.9, "devId": 7, "inode": 8},
                1_770_000_000_222,
            )
            is True
        )
        row = repo.get("asset-m")
        assert row["status"] == ASSET_STATUS_ACTIVE
        assert row["path"] == "docs/moved.png"
        assert row["fileSize"] == 99
        assert row["mtime_ms"] == 1_700_000_000_001  # `Math.floor` 那一格
        assert row["dev_id"] == 7 and row["inode"] == 8
        assert row["updated_at"] == 1_770_000_000_222
        assert row["name"] == "m.png"  # 轻支不动 name
        assert row["quick_hash"] == "a" * 32  # 轻支不动指纹
        assert row["candidate_asset_id"] is None and row["candidate_path"] is None
    finally:
        store.close()


def test_mark_active_full_branch_refreshes_the_fingerprint_and_the_name(tmp_path: Path) -> None:
    """正常（全参支）：四个指纹键任一在场就走全参。

    `name` 走 `fields.name ?? ""`——**没有回退到旧值**（真身在 `src/canvas/vault_store/repo.py`
    的 `FIELD_NAME` 那一格）。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-m", path="docs/m.png", status=ASSET_STATUS_MISSING))
        assert (
            repo.mark_active(
                "asset-m",
                {
                    "path": "docs/m.png",
                    "size": 5,
                    "mtimeMs": 1_700_000_000_002,
                    "devId": 1,
                    "inode": 2,
                    "quickHash": "c" * 32,
                    "mimeType": "text/plain",
                    "birthtimeMs": None,
                    "name": "renamed.png",
                },
                1_770_000_000_333,
            )
            is True
        )
        row = repo.get("asset-m")
        assert row["quick_hash"] == "c" * 32
        assert row["mime_type"] == "text/plain"
        assert row["name"] == "renamed.png"
        assert row["birthtime_ms"] is None
    finally:
        store.close()


def test_mark_active_without_a_path_raises_not_null(tmp_path: Path) -> None:
    """异常：`fields` 里没有 `path` ⇒ 引擎抛 `NOT NULL`（不手抛 `ValueError` 伪造）。"""
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row())
        with pytest.raises(sqlite3.IntegrityError):
            repo.mark_active("asset-0001", {"size": 5}, 1_770_000_000_444)
        assert repo.get("asset-0001")["path"] == "docs/alpha.png"  # 抛在写之前/事务回滚后
    finally:
        store.close()


def test_mark_active_returns_false_for_unknown_ids(tmp_path: Path) -> None:
    """边界：未知 id / 非字符串 id ⇒ `False`（按改动行数判断）。"""
    store, repo = _open_repo(tmp_path)
    try:
        assert repo.mark_active("nope", {"path": "docs/x.png"}, 1) is False
        assert repo.mark_active(None, {"path": "docs/x.png"}, 1) is False
    finally:
        store.close()


def test_rebind_to_orphan_light_branch_still_sets_the_new_name(tmp_path: Path) -> None:
    """正常（轻支）：判据**不含 `name`** ⇒ 只给 stat 信息的调用方也带 name。

    本包把"刷 stat ＋ 单独一条改 name"并成一条 UPDATE，末态逐格相同（含清候选）。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-m", path="docs/m.png", status=ASSET_STATUS_MISSING))
        assert (
            repo.rebind_to_orphan(
                "asset-m",
                {
                    "path": "docs/found.png",
                    "size": 12,
                    "mtimeMs": 1_700_000_000_003,
                    "devId": 3,
                    "inode": 4,
                    "name": "found.png",
                },
                1_770_000_000_555,
            )
            is True
        )
        row = repo.get("asset-m")
        assert row["status"] == ASSET_STATUS_ACTIVE
        assert row["path"] == "docs/found.png"
        assert row["name"] == "found.png"
        assert row["quick_hash"] == "a" * 32  # 轻支不动指纹
        assert row["updated_at"] == 1_770_000_000_555
    finally:
        store.close()


def test_rebind_to_orphan_full_branch_refreshes_the_fingerprint(tmp_path: Path) -> None:
    """正常（全参支）：`_FINGERPRINT_KEYS_REBIND`（`src/canvas/vault_store/repo.py`）
    任一在场即全参（该集合不含 `name`）。"""
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-m", path="docs/m.png", status=ASSET_STATUS_MISSING))
        assert (
            repo.rebind_to_orphan(
                "asset-m",
                {
                    "path": "docs/found.png",
                    "size": 12,
                    "mtimeMs": 1_700_000_000_003,
                    "devId": 3,
                    "inode": 4,
                    "name": "found.png",
                    "quickHash": "d" * 32,
                },
                1_770_000_000_666,
            )
            is True
        )
        assert repo.get("asset-m")["quick_hash"] == "d" * 32
    finally:
        store.close()


def test_rebind_to_orphan_returns_false_for_unknown_ids(tmp_path: Path) -> None:
    """边界：未知 id ⇒ `False`。"""
    store, repo = _open_repo(tmp_path)
    try:
        assert repo.rebind_to_orphan("nope", {"path": "docs/x.png", "name": "x.png"}, 1) is False
    finally:
        store.close()


def test_set_and_clear_candidate_write_both_columns_and_the_stamp(tmp_path: Path) -> None:
    """正常：`SET candidate_asset_id=?, candidate_path=?, updated_at=?`
    （`src/canvas/vault_store/repo.py` 的 `SET_CANDIDATE_SQL`）。"""
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-cand", path="docs/cand.png"))
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-m", path="docs/m.png", status=ASSET_STATUS_MISSING))
        assert repo.set_candidate("asset-m", "asset-cand", "docs/cand.png", 1_770_000_000_777) is True
        row = repo.get("asset-m")
        assert (row["candidate_asset_id"], row["candidate_path"]) == ("asset-cand", "docs/cand.png")
        assert row["updated_at"] == 1_770_000_000_777

        assert repo.clear_candidate("asset-m", 1_770_000_000_888) is True
        row = repo.get("asset-m")
        assert (row["candidate_asset_id"], row["candidate_path"]) == (None, None)
        assert row["updated_at"] == 1_770_000_000_888
    finally:
        store.close()


def test_candidate_ports_are_idempotent_and_false_for_unknown_ids(tmp_path: Path) -> None:
    """幂等 + 边界：重复挂同一候选仍 `True`；未知 / 非字符串 id ⇒ `False`。"""
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-cand", path="docs/cand.png"))
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-m", path="docs/m.png", status=ASSET_STATUS_MISSING))
        assert repo.set_candidate("asset-m", "asset-cand", "docs/cand.png", 1) is True
        assert repo.set_candidate("asset-m", "asset-cand", "docs/cand.png", 1) is True
        assert repo.set_candidate("nope", "asset-cand", "docs/cand.png", 1) is False
        assert repo.set_candidate(None, "asset-cand", "docs/cand.png", 1) is False
        assert repo.clear_candidate("nope", 1) is False
    finally:
        store.close()


def test_update_fingerprint_writes_the_three_columns_in_one_statement(tmp_path: Path) -> None:
    """正常：`SET size=?, mtime_ms=?, quick_hash=?, updated_at=?`
    （`src/canvas/vault_store/repo.py` 的 `UPDATE_FINGERPRINT_SQL`）。

    Why 三格必须一起（`src/canvas/vault.py` 的 `Vault.update_fingerprint`）：只刷 size/mtime
    会留下陈旧 `quick_hash`，下一轮 `classify` 判成 `unchanged`，候选匹配就永远拿它当键。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row())
        assert (
            repo.update_fingerprint(
                "asset-0001",
                {"size": 55, "mtimeMs": 1_700_000_000_004.7, "quickHash": "e" * 32},
                1_770_000_000_999,
            )
            is True
        )
        row = repo.get("asset-0001")
        assert (row["fileSize"], row["mtime_ms"], row["quick_hash"]) == (
            55,
            1_700_000_000_004,
            "e" * 32,
        )
        assert row["updated_at"] == 1_770_000_000_999
    finally:
        store.close()


def test_update_fingerprint_is_idempotent_and_false_for_unknown_ids(tmp_path: Path) -> None:
    """幂等 + 边界：同一份指纹刷两次结果相同；未知 / 非字符串 id ⇒ `False`。"""
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row())
        payload = {"size": 1, "mtimeMs": 2, "quickHash": "f" * 32}
        assert repo.update_fingerprint("asset-0001", payload, 9) is True
        assert repo.update_fingerprint("asset-0001", payload, 9) is True
        assert repo.update_fingerprint("nope", payload, 9) is False
        assert repo.update_fingerprint(None, payload, 9) is False
    finally:
        store.close()


def test_touch_modified_stamps_the_wall_clock_and_leaves_the_hash_alone(tmp_path: Path) -> None:
    """正常 + 边界：`SET size=?, mtime_ms=?, updated_at=?`——★**不碰 `quick_hash`**
    （`src/canvas/vault_store/repo.py` 的 `TOUCH_MODIFIED_SQL`）。

    时钟作为参数收进来（不是本口自己去读表）：`src/canvas/vault.py` 的 `Vault.touch_modified`
    取 `Vault.__init__` 那个**可注入的 `now_ms` 缝**再传进来，收成参数才能让它继续有效。
    `mtime_ms` **不取整**（与 `update_fingerprint` 不同）。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row())
        assert repo.touch_modified("asset-0001", 77, 1_700_000_000_005.5, 1_770_000_001_000) is True
        row = repo.get("asset-0001")
        assert row["fileSize"] == 77
        assert row["mtime_ms"] == 1_700_000_000_005.5
        assert row["updated_at"] == 1_770_000_001_000
        assert row["quick_hash"] == "a" * 32
    finally:
        store.close()


def test_touch_modified_returns_false_for_unknown_ids(tmp_path: Path) -> None:
    """边界：未知 id ⇒ `False`。"""
    store, repo = _open_repo(tmp_path)
    try:
        assert repo.touch_modified("nope", 1, 2, 3) is False
    finally:
        store.close()


# ---------------------------------------------------------------------------
# ④ 逐口：commit_changes / set_canvas_tags（一个事务罩两半）
# ---------------------------------------------------------------------------


def test_commit_changes_writes_asset_rows_and_the_registry_in_one_transaction(tmp_path: Path) -> None:
    """正常：若干资产行 + 名册**一次换掉**（`src/canvas/vault.py` 的 `Vault.commit_changes`；
    同一个 SQLite 事务）。

    行按 **id** 定位、`path` 必须与在册那一行一致（本口只改内容、不改身份）。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row(metadata={"tagIds": ["t1", "t2"]}))
        row = repo.get("asset-0001")
        row["metadata"] = {"tagIds": ["t2"]}

        registry = {"version": 2, "tags": [{"id": "t2", "name": "留着的"}]}
        repo.commit_changes([row], registry)

        assert repo.get("asset-0001")["metadata"] == {"tagIds": ["t2"]}
        assert repo.canvas_tags() == registry
    finally:
        store.close()


def test_commit_changes_without_rows_only_replaces_the_registry(tmp_path: Path) -> None:
    """边界：`rows=()`（`set_canvas_tags` 走的就是这一支）⇒ 只动名册那一键。"""
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row())
        repo.commit_changes((), {"version": 2})
        assert repo.canvas_tags() == {"version": 2}
        assert repo.count_active() == 1
    finally:
        store.close()


def test_commit_changes_raises_for_a_row_that_is_not_in_the_vault(tmp_path: Path) -> None:
    """异常：行的 id 不在册 ⇒ `ValueError`，**且名册那一半也没写**（撤不干净就是错的）。

    这就是拆成两份存储会付的代价（行与名册两半都有人读）。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row())
        stranger = _enrolled_row(asset_id="asset-ghost", path="docs/ghost.png")
        with pytest.raises(ValueError):
            repo.commit_changes([stranger], {"version": 2})
        assert repo.canvas_tags() is None
        assert _database_ids(store) == ["asset-0001"]
    finally:
        store.close()


def test_commit_changes_raises_when_a_row_changes_its_path(tmp_path: Path) -> None:
    """异常：行改了 `path` ⇒ `ValueError`（"本口只改内容、不改身份"，`src/canvas/vault.py` 的 `Vault.commit_changes`）。"""
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row())
        moved = repo.get("asset-0001")
        moved["path"] = "docs/moved.png"
        with pytest.raises(ValueError):
            repo.commit_changes([moved], {"version": 2})
        assert repo.get("asset-0001")["path"] == "docs/alpha.png"
        assert repo.canvas_tags() is None
    finally:
        store.close()


def test_commit_changes_rolls_back_partial_writes_when_a_later_row_is_rejected(tmp_path: Path) -> None:
    """事务边界：第一行已经在写、第二行的 `time` 坏 ⇒ **整段回滚**（名册与第一行都不动）。

    这是"事务边界"这一格真正的判据（`commit_changes` 的事务边界是「一个事务罩两半」）
    ——不是"调用了 `BEGIN`"，而是"半截状态不落盘"。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row())
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-0002", path="docs/beta.png"))
        good = repo.get("asset-0001")
        good["metadata"] = {"tagIds": ["t1"]}
        broken = repo.get("asset-0002")
        broken["time"] = "2026-01-01T00:00:00+00:00"

        with pytest.raises(AssetTimeError):
            repo.commit_changes([good, broken], {"version": 2})

        assert repo.get("asset-0001")["metadata"] == {}
        assert repo.canvas_tags() is None
    finally:
        store.close()


def test_commit_changes_is_idempotent(tmp_path: Path) -> None:
    """幂等：同输入同结果（两遍之间库里没有任何差别）。"""
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row())
        row = repo.get("asset-0001")
        row["metadata"] = {"tagIds": []}
        repo.commit_changes([row], {"version": 2})
        first = repo.get("asset-0001")
        repo.commit_changes([row], {"version": 2})
        assert repo.get("asset-0001") == first
        assert repo.canvas_tags() == {"version": 2}
    finally:
        store.close()


def test_commit_changes_with_none_registry_removes_the_key(tmp_path: Path) -> None:
    """边界：`canvas_tags=None` ⇒ **删键**（回到"没建过名册"），不是写一个 `null`（`src/canvas/vault.py` 的 `Vault.commit_changes`）。"""
    store, repo = _open_repo(tmp_path)
    try:
        repo.set_canvas_tags({"version": 2})
        assert repo.canvas_tags() == {"version": 2}
        repo.commit_changes((), None)
        assert repo.canvas_tags() is None
        assert _meta_value(store) is None
    finally:
        store.close()


def test_set_canvas_tags_writes_the_registry_under_the_original_meta_key(tmp_path: Path) -> None:
    """正常：名册落 `workspace_meta` 的 `canvas_tag_registry.v2` 键（`TAG_REGISTRY_META_KEY`）。

    改坏了怎么红：自创一个键名（比如 `canvasTags`）⇒ 本用例红（读口认的就是这个键）。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.set_canvas_tags({"version": 2, "tags": [{"id": "t1"}]})
        assert TAG_REGISTRY_META_KEY == "canvas_tag_registry.v2"
        stored = _meta_value(store)
        assert stored is not None and '"t1"' in stored
        assert repo.canvas_tags() == {"version": 2, "tags": [{"id": "t1"}]}
    finally:
        store.close()


def test_set_canvas_tags_rejects_a_non_serializable_registry_and_writes_nothing(tmp_path: Path) -> None:
    """异常：名册塞不进 JSON（比如一个 `set`）⇒ 抛，**且键没被建出来**。

    本口把整次落盘收在一个事务里 ⇒ 半截状态不落盘（`json.dumps` 抛在写键之前）。
    """
    store, repo = _open_repo(tmp_path)
    try:
        with pytest.raises(TypeError):
            repo.set_canvas_tags({"tags": {"not", "serializable"}})
        assert repo.canvas_tags() is None
        assert _meta_value(store) is None
    finally:
        store.close()


def test_set_canvas_tags_is_idempotent(tmp_path: Path) -> None:
    """幂等：整块替换（UPSERT）⇒ 同输入两遍结果一样。"""
    store, repo = _open_repo(tmp_path)
    try:
        repo.set_canvas_tags({"version": 2})
        repo.set_canvas_tags({"version": 2})
        assert repo.canvas_tags() == {"version": 2}
    finally:
        store.close()


# ---------------------------------------------------------------------------
# ⑤ 并发（读-改-写同事务 ＋ 查+插同事务 ＋ 单连接一把锁）
# ---------------------------------------------------------------------------


def test_unique_path_check_and_insert_in_one_transaction_closes_the_toctou(tmp_path: Path) -> None:
    """**判据①**：「查 + 插」必须在**同一个写事务**里。

    这一段就是 `Vault.unique_path` + `Vault.create_text_asset` 的骨架（`src/canvas/vault.py`
    的 `Vault.unique_path` 的 `_is_path_taken` 问盘也问表；`Vault.create_text_asset` 的锁罩整段）。

    判据的牙齿在**那一句断言**：凡是"查说没人用"的线程，**插就必须成功**。
    查与插不在同一事务里时，两个线程会各自查到"没人用"，后插的那个拿 `False` ⇒ 当场红。

    改坏了怎么红：`write_transaction()` 换成不进锁的假实现 / `path_taken` 绕过事务
    直接开自己的连接 ⇒ 4 个线程里出现 2 个 `claimed`（或那句 assert 先炸）。
    """
    store, repo = _open_repo(tmp_path)
    try:
        results: list[str] = []
        results_lock = threading.Lock()

        def claim(asset_id: str) -> None:
            name = "note.md"
            with repo.write_transaction():
                if repo.path_taken(name):
                    with results_lock:
                        results.append("taken")
                    return
                inserted = repo.insert_row_and_persist(_text_row(asset_id=asset_id, path=name))
                assert inserted is True, (
                    "查与插不在同一个写事务：查说这条路径没人用，插却撞了 UNIQUE"
                    "（检查与插入之间允许并发改动的那个窗口）"
                )
                with results_lock:
                    results.append("claimed")

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(claim, [f"asset-{index}" for index in range(4)]))

        assert results.count("claimed") == 1
        assert results.count("taken") == 3
        assert len(repo.list()) == 1
    finally:
        store.close()


def test_path_taken_asks_the_table_half_and_sees_soft_deleted_rows(tmp_path: Path) -> None:
    """`path_taken` = `_is_path_taken` 的**表**那一半（`src/canvas/vault.py` 的 `Vault._is_path_taken`）。

    两格：**软删的行仍占着路径**（所以它算 taken）；非字符串 / 空串 ⇒ `False`（查不到）。

    ⚠️ 这一口看的是**未过滤**的路径表（`src/canvas/vault.py` 的 `Vault._is_path_taken`），
    不是只查 active 行；软删的行仍占着路径。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row())
        assert repo.path_taken("docs/alpha.png") is True
        repo.mark_soft_deleted("docs/alpha.png", 1_770_000_000_000)
        assert repo.path_taken("docs/alpha.png") is True
        assert repo.path_taken("docs/nope.png") is False
        assert repo.path_taken(None) is False
        assert repo.path_taken("") is False
    finally:
        store.close()


def test_concurrent_ensure_enrolled_on_the_same_path_inserts_exactly_once(tmp_path: Path) -> None:
    """并发 + 幂等：`INSERT … ON CONFLICT(path) DO NOTHING` + 回读。

    四个线程同路径同时入册 ⇒ **恰一个** `inserted=True`，库里**一行**。
    机制：并发调用在写事务（`BEGIN IMMEDIATE` + 锁）上串行化，同一路径的两条 INSERT
    不可能都成功。
    """
    store, repo = _open_repo(tmp_path)
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            outcomes = list(
                pool.map(
                    lambda index: repo.ensure_enrolled(_enrolled_row(asset_id=f"asset-{index}")),
                    range(4),
                )
            )
        assert sum(1 for outcome in outcomes if outcome.inserted) == 1
        assert len({outcome.row["id"] for outcome in outcomes}) == 1
        assert len(repo.list()) == 1
    finally:
        store.close()


def test_concurrent_updates_to_the_same_row_do_not_lose_writes(tmp_path: Path) -> None:
    """**判据②**：「读-改-写」落在同一个写事务里 ⇒ **没有丢更新**。

    反例是"先读一行再 `UPDATE`、中间没有事务"：两个写者交错就互相覆盖。
    本包把原子性从"整份重写"换成显式写事务。

    做法：两个线程同时对同一行改**两组不同的列**（指纹组 / 候选组），各 20 轮；
    末态**两组都在**。

    改坏了怎么红：把任一写口写成"读整行 → 改 → 写回整行"（不锁或锁在语句外）
    ⇒ 末态只剩一组，另一组被整行覆盖掉。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-cand", path="docs/cand.png"))
        repo.ensure_enrolled(
            _enrolled_row(asset_id="asset-m", path="docs/m.png", status=ASSET_STATUS_MISSING)
        )
        barrier = threading.Barrier(2)
        rounds = 20

        def write_fingerprints() -> None:
            barrier.wait()
            for index in range(rounds):
                repo.update_fingerprint(
                    "asset-m",
                    {"size": index, "mtimeMs": 1_000 + index, "quickHash": "z" * 32},
                    5,
                )

        def write_candidates() -> None:
            barrier.wait()
            for index in range(rounds):
                repo.set_candidate("asset-m", "asset-cand", f"docs/cand-{index}.png", 7)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(write_fingerprints), pool.submit(write_candidates)]
            for future in futures:
                future.result()

        row = repo.get("asset-m")
        assert row["quick_hash"] == "z" * 32
        assert row["fileSize"] == rounds - 1
        assert row["candidate_asset_id"] == "asset-cand"
        assert row["candidate_path"] == f"docs/cand-{rounds - 1}.png"
        assert row["status"] == ASSET_STATUS_MISSING  # 两组都没碰的那一列也没丢
    finally:
        store.close()


def test_reads_are_serialized_against_an_open_write_transaction(tmp_path: Path) -> None:
    """读口也进那把锁：写事务开着的时候，另一个线程的读**进不来**。

    Why 读口也进锁比"写事务串行化"更严：那把 `RLock` 是**共享连接**的串行点。
    同一个 `Connection` 不能被两个线程同时 step（pysqlite 要求调用方串行化），而同一条
    连接上的并发 SELECT 还会读到别人**未提交**的行。

    改坏了怎么红：读口去掉 `with self._store.write_lock` ⇒ 下面那句
    `assert read_finished.wait(0.3) is False` 变红（读在锁外当场返回）。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row())
        read_finished = threading.Event()

        def read() -> None:
            repo.get("asset-0001")
            read_finished.set()

        with repo.write_transaction():
            reader = threading.Thread(target=read)
            reader.start()
            assert read_finished.wait(0.3) is False, "读口没有进锁：写事务开着时它照样读到了"
        reader.join(2)
        assert read_finished.is_set()
    finally:
        store.close()


def test_reads_do_not_see_an_uncommitted_write_transaction(tmp_path: Path) -> None:
    """脏读：事务里插的行，在外面**看不见**（回滚之后更看不见）。

    前半句靠"读口进锁"（上一条）保证；这里把它与**回滚**连起来钉一遍：
    事务里自己看得见、抛出去之后一行都不剩。
    """
    store, repo = _open_repo(tmp_path)

    class _Boom(Exception):
        pass

    try:
        with pytest.raises(_Boom):
            with repo.write_transaction():
                assert repo.insert_row_and_persist(_enrolled_row()) is True
                assert repo.get("asset-0001") is not None  # 事务里自己看得见
                raise _Boom
        assert repo.get("asset-0001") is None
        assert repo.count_active() == 0
        assert _database_ids(store) == []
    finally:
        store.close()


def test_write_transaction_is_reentrant(tmp_path: Path) -> None:
    """`write_transaction` 可重入（`src/canvas/vault_store/store.py` 的
    `VaultStore.write_transaction` 的深度计数）：

    嵌套时不重复 `BEGIN`、也不中途 COMMIT——写口调写口（比如 `set_canvas_tags` 转发
    `commit_changes`）就靠这一格。
    """
    store, repo = _open_repo(tmp_path)
    try:
        with repo.write_transaction():
            with repo.write_transaction():
                assert repo.insert_row_and_persist(_enrolled_row()) is True
        assert repo.get("asset-0001") is not None
    finally:
        store.close()


# ---------------------------------------------------------------------------
# ⑥ 句柄不出公开面；连接与锁只从 store 拿
# ---------------------------------------------------------------------------


def test_asset_repo_public_members_never_return_a_connection_or_a_cursor(tmp_path: Path) -> None:
    """公开成员里没有任何一个递出连接 / 游标（句柄不出公开面）。

    跨包的那份在 `tests/canvas/test_vault_store_handle_gate.py`（那里的哨兵会自动把
    `AssetRepo` 扫进去——这里只是让失败信息更近）。
    """
    store, repo = _open_repo(tmp_path)
    try:
        offenders = [
            name
            for name in dir(repo)
            if not name.startswith("_")
            and isinstance(getattr(repo, name, None), (sqlite3.Connection, sqlite3.Cursor))
        ]
        assert offenders == []
    finally:
        store.close()


def test_asset_repo_does_not_open_a_second_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """构造 `AssetRepo` 时**一个连接都不许自己开**（单连接 + 一把锁）。

    做法：把 `sqlite3.connect` 换成"一调用就抛"；`AssetRepo(store)` 必须仍然成功。
    改坏了怎么红：repo 里自作主张 `self._connection = sqlite3.connect(...)` ⇒ 当场红。
    （`src/canvas/` 下那条 AST 门禁在门禁测试里，扫的是全包的静态面。）
    """

    def _refuse(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("AssetRepo 不许自己开库（一条连接 + 一把锁）")

    store, _ = _open_repo(tmp_path)
    try:
        monkeypatch.setattr(sqlite3, "connect", _refuse)
        repo = AssetRepo(store)
        assert repo.get("nope") is None
    finally:
        store.close()


def test_asset_repo_writes_land_in_the_injected_store(tmp_path: Path) -> None:
    """写口落在**注入的那个 store** 的库文件上（不是别处）。

    做法：写完之后关库，用一个全新的只读连接打开 `store.index_path` 直接读。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.insert_row_and_persist(_enrolled_row())
        index_path = store.index_path
    finally:
        store.close()

    connection = sqlite3.connect(index_path)
    try:
        rows = connection.execute(
            f"SELECT id, path, size FROM {ASSETS_TABLE}"
        ).fetchall()
    finally:
        connection.close()
    assert rows == [("asset-0001", "docs/alpha.png", 1234)]


def test_row_move_kinds_are_the_three_from_the_design(tmp_path: Path) -> None:
    """`move` 的三格判别联合（`moved` / `no-such-row` / `path-taken`）。"""
    assert ROW_MOVE_KINDS == ("moved", "no-such-row", "path-taken")


# ---------------------------------------------------------------------------
# ⑦ 回归：`mark_active` / `rebind_to_orphan` 的 birthtime 键必须是**驼峰** `birthtimeMs`
#
# 缺陷形状：从 `fields` 里读**蛇形** `birthtime_ms` ⇒ 全参支把 identity 列写成
# `NULL`。下面两条把 A/B 对照收进测试，并把字面值也钉住——`Vault` 已委派到本模块
# （A/B 那半是同义反复），字面值那一句则一直有牙齿。
# ---------------------------------------------------------------------------


def test_mark_active_full_branch_writes_the_camel_case_birthtime_ms(tmp_path: Path) -> None:
    """★ 回归：`fields` 的 birthtime 键是驼峰 `birthtimeMs`。

    三格依据：
    * 真身落在 `FIELD_BIRTHTIME_MS`（`src/canvas/vault_store/repo.py` 的 `FIELD_BIRTHTIME_MS`）：
      `fields_dict.get(FIELD_BIRTHTIME_MS, None)`；
    * 真实调用方 `src/canvas/vault_reconcile.py` 里 `repo.mark_active(...)` 的 identity 分支与
      `repo.rebind_to_orphan(...)` 传的就是 `"birthtimeMs"`；
    * 另一处 `repo.mark_active(...)`（missing → active）只带 `path`/`size`/`mtimeMs`/`devId`/`inode`、
      **零个指纹键** ⇒ 它走轻支、不写 birthtime。

    改坏了怎么红：这一格读成蛇形 ⇒ 全参支把 `birthtime_ms` 列写成 `NULL`，本用例那句
    `== 1_234_567_890` 会读到 `None`。
    """
    fields = {
        "path": "docs/m.png",
        "size": 5,
        "mtimeMs": 1_700_000_000_002,
        "devId": 1,
        "inode": 2,
        "birthtimeMs": 1_234_567_890,
        "quickHash": "c" * 32,
        "mimeType": "text/plain",
        "name": "renamed.png",
    }
    store, repo = _open_repo(tmp_path / "repo")
    today_vault = Vault(tmp_path / "vault")
    try:
        row = _enrolled_row(asset_id="asset-m", path="docs/m.png", status=ASSET_STATUS_MISSING)
        assert repo.ensure_enrolled(row).inserted is True
        assert today_vault.insert_row_and_persist(dict(row)) is True

        assert repo.mark_active("asset-m", dict(fields), 1_770_000_000_333) is True
        today_vault.mark_active("asset-m", dict(fields), 1_770_000_000_333)

        repo_value = repo.get("asset-m")["birthtime_ms"]
        assert repo_value == 1_234_567_890  # 字面值这一句：委派之后仍成立
        assert repo_value == today_vault.get("asset-m")["birthtime_ms"]  # A/B：同值
    finally:
        store.close()


def test_rebind_to_orphan_full_branch_writes_the_camel_case_birthtime_ms(tmp_path: Path) -> None:
    """★ 回归（第二处）：`rebind_to_orphan` 同一格同一个键。

    真身落在 `FIELD_BIRTHTIME_MS`（`src/canvas/vault_store/repo.py` 的 `FIELD_BIRTHTIME_MS`）：
    `fields_dict.get(FIELD_BIRTHTIME_MS, None)`；真实调用方 `src/canvas/vault_reconcile.py`
    的 `repo.rebind_to_orphan(...)` 传的就是 `"birthtimeMs"`。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(
            _enrolled_row(asset_id="asset-m", path="docs/m.png", status=ASSET_STATUS_MISSING)
        )
        assert (
            repo.rebind_to_orphan(
                "asset-m",
                {
                    "path": "docs/found.png",
                    "name": "found.png",
                    "size": 12,
                    "mtimeMs": 1_700_000_000_003,
                    "devId": 3,
                    "inode": 4,
                    "birthtimeMs": 1_234_567_890,
                    "quickHash": "d" * 32,
                    "mimeType": "image/png",
                },
                1_770_000_000_666,
            )
            is True
        )
        assert repo.get("asset-m")["birthtime_ms"] == 1_234_567_890
    finally:
        store.close()


def test_full_branch_without_a_birthtime_key_writes_null_like_today(tmp_path: Path) -> None:
    """边界（与 `Vault` 同）：全参支那一格**不回落旧值**——`fields` 里没有它 ⇒ `NULL`。

    依据是 `FIELD_BIRTHTIME_MS`（`src/canvas/vault_store/repo.py` 的 `FIELD_BIRTHTIME_MS`）那一格的
    `fields_dict.get(FIELD_BIRTHTIME_MS, None)`（不是 `.get(..., 旧值)`）。
    改坏了怎么红：给它加一个"缺了就保留旧值"的兜底 ⇒ 本用例的 `is None` 变红。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(
            _enrolled_row(
                asset_id="asset-m",
                path="docs/m.png",
                status=ASSET_STATUS_MISSING,
                birthtime_ms=1_600_000_000_000,
            )
        )
        assert (
            repo.mark_active(
                "asset-m",
                {"path": "docs/m.png", "size": 5, "mtimeMs": 1, "devId": 1, "inode": 2, "quickHash": "c" * 32},
                1_770_000_000_333,
            )
            is True
        )
        assert repo.get("asset-m")["birthtime_ms"] is None
    finally:
        store.close()


def test_an_empty_type_is_not_written_into_the_reserved_metadata_key(tmp_path: Path) -> None:
    """写侧的**真值判断**：`type` 为真值时才落 `__type` ⇒ 空串不写键、读回是 `None`。

    Why 用真值判断而不是"字面 `isinstance(str)`"：读回的上一层
    （`src/canvas/asset_info.py` 的 `to_asset_info_from_row` 体内那句 `"type"` 投影）是
    `stored_type if isinstance(stored_type, str) else file_type_from_mime(None, path)`
    ——写一个空串进去，`""` 会被判成"有存储值"从而**挡住**那条按扩展名派生的回退，
    比不写更坏。

    改坏了怎么红：把真值判断去掉（只留 `isinstance`）⇒ 落库的 metadata 里会出现
    `"__type": ""`，本用例的"没有这个键"与"读回 None"两句一起红。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.insert_row_and_persist(_text_row(type=""))
        stored = _database_row(store, "note.md")
        assert stored is not None
        assert META_TYPE_KEY not in stored["metadata"]
        assert repo.get("asset-text-1")["type"] is None
    finally:
        store.close()


def test_a_broken_created_at_column_makes_reads_raise_instead_of_guessing(tmp_path: Path) -> None:
    """库里 `created_at` 坏掉 ⇒ **读口整条炸**（不兜底）。

    列的类型是 `INTEGER`（`src/canvas/vault_store/migrations/0001_stardust_vault.sql` 的
    `assets.created_at`）⇒ 非整数说明库被写坏了，读口 `epoch_ms_to_iso` 硬抛
    `AssetTimeError(reason=asset-time-not-epoch-ms)`（与写侧同一条判据：读不出来 ≠ 没有）。

    若要把读侧改成"容错 + 可见告警"，本条跟着改。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.insert_row_and_persist(_enrolled_row())
        store._connection.execute(
            f"UPDATE {ASSETS_TABLE} SET created_at = 'not-a-number' WHERE path = ?",
            ("docs/alpha.png",),
        )
        with pytest.raises(AssetTimeError) as raised:
            repo.get("asset-0001")
        assert raised.value.reason == "asset-time-not-epoch-ms"
        with pytest.raises(AssetTimeError):
            repo.list_all()
        with pytest.raises(AssetTimeError):
            repo.snapshot()
    finally:
        store.close()


# ── 跨删改的复合口：clear_candidate_refs ＋ merge_missing_with_candidate ─────
#
# `clear_candidate_refs` 是"清掉所有指着候选的行"的独立口；它的调用点在候选合并流里，
# 与另外三步同属 `merge_missing_with_candidate` 的**一个**事务。


def _statement_log(store: VaultStore) -> list[str]:
    """装一个 SQL 追踪器，回那个**会继续长的**列表（断言语句的**次序**用）。

    Why 值得开追踪：这一族最要紧的事实是"那一串语句在**一个**事务里、且次序不能调"。
    只看末态看不出次序——成功路径上"先删候选再改绑"与反着来是同一个末态，而失败路径
    （UNIQUE 冲突）只有前一种次序才安全。追踪给的是**执行面**的记录。

    ⚠️ 追踪记的是**参数已展开**的语句文本，而且**候选列的 FK
    级联也会记账**（`0001_stardust_vault.sql` 的 `assets.candidate_asset_id` 的 `ON DELETE SET NULL`：
    一次删父行会多出若干条同文的级联条目）⇒ 断言不写"文本完全相同"，写法见 `_statement_shape`。
    """
    statements: list[str] = []
    store._connection.set_trace_callback(statements.append)
    return statements


def _statement_shape(statements: list[str]) -> list[str]:
    """追踪记录 → 好断言的**形状**序列：只留本用例关心的十种，相邻重复折叠成一条。

    折叠的是 FK 级联那种"同一条 DELETE 连发几遍"，以及嵌套那一跳不出声的
    `BEGIN`（读-改-写同事务靠这个形状钉住）。

    依赖那四句按**侧**分名（child / parent），因为"哪一侧在前"是次序的一部分
    （child 的删/改写先于 parent），别把它们折成一种。
    """
    tags: list[str] = []
    for statement in statements:
        if statement == "COMMIT" or statement.startswith("BEGIN IMMEDIATE"):
            tag = statement
        elif statement.startswith("DELETE FROM asset_dependencies"):
            # WHERE 那一句在 EXISTS 之前（`src/canvas/vault_store/repo.py` 的依赖四句）——按它分侧。
            head = statement.split("EXISTS", 1)[0]
            tag = "deps_delete_child" if "child_id" in head else "deps_delete_parent"
        elif statement.startswith("UPDATE asset_dependencies SET child_id"):
            tag = "deps_rewrite_child"
        elif statement.startswith("UPDATE asset_dependencies SET parent_id"):
            tag = "deps_rewrite_parent"
        elif statement.startswith("UPDATE assets SET metadata"):
            tag = "metadata"
        elif statement.startswith("UPDATE assets SET candidate_asset_id = NULL"):
            tag = "clear_candidate_refs"
        elif statement.startswith("DELETE FROM assets WHERE id"):
            tag = "delete_by_id"
        elif statement.startswith("UPDATE assets SET status"):
            tag = "apply_merge_from_candidate"
        else:
            continue
        if tags and tags[-1] == tag:
            continue
        tags.append(tag)
    return tags


def _seed_dependency_role(store: VaultStore, *roles: str) -> None:
    """播种角色行——`role REFERENCES asset_role_defs(role)` 是硬前置（`PRAGMA foreign_keys = ON`）。

    形状照 `src/canvas/media_asset_record.py` 的 `_ensure_role_defs` 的 UPSERT；本文件
    自己写一份小助手，是为了让存储层用例不借服务层的实现。
    """
    for role in roles:
        store._connection.execute(
            "INSERT OR IGNORE INTO asset_role_defs"
            " (role, display_name, description, deprecated, created_at)"
            " VALUES (?, ?, ?, 0, ?)",
            (role, role.title(), None, 1_700_000_000_000),
        )


def _insert_dependency_edge(
    store: VaultStore,
    *,
    child_id: str,
    parent_id: str | None,
    role: str,
    input_index: int | None,
) -> None:
    """直接落一条依赖边（列形状照 `src/canvas/media_asset_record.py` 的 `_INSERT_DEPENDENCY_SQL`）。"""
    store._connection.execute(
        "INSERT INTO asset_dependencies"
        " (child_id, parent_id, role, input_index, operation, metadata, created_at)"
        " VALUES (?, ?, ?, ?, NULL, NULL, ?)",
        (child_id, parent_id, role, input_index, 1_700_000_000_000),
    )


def _dependency_edges(store: VaultStore) -> list[tuple[str, str | None, str, int | None]]:
    """表里剩下的边，按**值**排序——可空列混排，先转成字符串再比（`None` 与 `str` 不可比）。"""
    rows = store._connection.execute(
        "SELECT child_id, parent_id, role, input_index FROM asset_dependencies"
    ).fetchall()
    edges = [(row[0], row[1], row[2], row[3]) for row in rows]
    return sorted(edges, key=lambda edge: tuple(str(field) for field in edge))


def test_clear_candidate_refs_clears_every_row_pointing_at_the_candidate(tmp_path: Path) -> None:
    """正常：`UPDATE … WHERE candidate_asset_id = ?` —— **每一行**都清、**两个列**都清。

    ★ 与"候选行被删时 FK 自动置 NULL"（`0001_stardust_vault.sql` 的 `assets.candidate_asset_id` 的
    `ON DELETE SET NULL`）**不是同一件事**：FK 只管 `candidate_asset_id` 一列、也不盖
    `updated_at`（既有用例 `test_candidate_pointer_is_guarded_by_the_engine_foreign_key`
    断言了"冗余那一格留着"）。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-cand", path="docs/cand.png"))
        for index in (1, 2):
            repo.ensure_enrolled(
                _enrolled_row(
                    asset_id=f"asset-m{index}",
                    path=f"docs/m{index}.png",
                    status=ASSET_STATUS_MISSING,
                    candidate_asset_id="asset-cand",
                    candidate_path="docs/cand.png",
                )
            )
        assert repo.clear_candidate_refs("asset-cand", 1_770_000_000_111) is True
        for index in (1, 2):
            row = repo.get(f"asset-m{index}")
            assert (row["candidate_asset_id"], row["candidate_path"]) == (None, None)
            assert row["updated_at"] == 1_770_000_000_111
        # 候选行自己**不动**（这一口只清"指着它的行"）
        assert repo.get("asset-cand")["status"] == ASSET_STATUS_ACTIVE
    finally:
        store.close()


def test_clear_candidate_refs_boundaries_and_idempotence(tmp_path: Path) -> None:
    """边界：没人指着 ⇒ `False`；非字符串 ⇒ `False`；重复调 ⇒ 第二次 `False`（幂等那一格）。"""
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-cand", path="docs/cand.png"))
        assert repo.clear_candidate_refs("asset-cand", 1) is False
        assert repo.clear_candidate_refs(None, 1) is False
        repo.ensure_enrolled(
            _enrolled_row(
                asset_id="asset-m",
                path="docs/m.png",
                status=ASSET_STATUS_MISSING,
                candidate_asset_id="asset-cand",
                candidate_path="docs/cand.png",
            )
        )
        assert repo.clear_candidate_refs("asset-cand", 2) is True
        assert repo.clear_candidate_refs("asset-cand", 3) is False
    finally:
        store.close()


def test_merge_missing_with_candidate_runs_the_original_statement_sequence_in_one_transaction(
    tmp_path: Path,
) -> None:
    """★ 承重的一格：那一串语句在**一个**事务里、次序固定。

    次序**不是风格**，两处都承重：

    * 依赖四句必须最先——它们在**删候选行之前**跑：`child_id` 上是 `ON DELETE CASCADE`
      （候选的出边会整行消失）、`parent_id` 上是 `ON DELETE SET NULL`（入边被置空），
      删行之后这两条改写再也找不到该改的行（`0001_stardust_vault.sql` 的 `asset_dependencies` 外键）；
    * `DELETE FROM assets WHERE id = ?` 必须在 `APPLY_MERGE_FROM_CANDIDATE_SQL` 之前
      ——`path` 上那条 UNIQUE 要求"候选行先让位，missing 行才改得动"。

    事务边界由"`BEGIN IMMEDIATE` 只出现一次、`COMMIT` 收尾"钉住（嵌套那一跳
    ——合并口里的 `clear_candidate_refs`——只做深度计数，不再开事务）。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-cand", path="docs/cand.png"))
        repo.ensure_enrolled(
            _enrolled_row(
                asset_id="asset-m",
                path="docs/m.png",
                status=ASSET_STATUS_MISSING,
                metadata={"from_missing": 1},
            )
        )
        candidate = repo.get("asset-cand")
        statements = _statement_log(store)
        try:
            assert (
                repo.merge_missing_with_candidate(
                    "asset-m",
                    candidate,
                    {**candidate["metadata"], "from_missing": 1, "merged": True},
                    candidate["type"],
                    1_770_000_000_444,
                )
                is True
            )
        finally:
            store._connection.set_trace_callback(None)
        assert statements.count("BEGIN IMMEDIATE") == 1  # 那一串**一个**事务
        assert statements.count("COMMIT") == 1
        assert _statement_shape(statements) == [
            "BEGIN IMMEDIATE",
            "deps_delete_child",
            "deps_rewrite_child",
            "deps_delete_parent",
            "deps_rewrite_parent",
            "metadata",
            "clear_candidate_refs",
            "delete_by_id",
            "apply_merge_from_candidate",
            "COMMIT",
        ]
        # 形状标签之外，再把各语句的"指纹"各钉一次（追踪记的是参数已展开的文本）
        joined = "\n".join(statements)
        assert 'UPDATE assets SET metadata = \'{"from_candidate"' in joined or (
            'UPDATE assets SET metadata = \'{"from_missing"' in joined
        )
        assert "UPDATE assets SET candidate_asset_id = NULL, candidate_path = NULL" in joined
        assert "WHERE candidate_asset_id = 'asset-cand'" in joined
        assert "DELETE FROM assets WHERE id = 'asset-cand'" in joined
        assert "UPDATE assets SET status = 'active', path = 'docs/cand.png'" in joined
        # 依赖四句（两条去重 DELETE ＋ 两条改写 UPDATE，参数已展开）
        assert "DELETE FROM asset_dependencies" in joined
        assert (
            "UPDATE asset_dependencies SET child_id = 'asset-m' WHERE child_id = 'asset-cand'"
            in joined
        )
        assert (
            "UPDATE asset_dependencies SET parent_id = 'asset-m' WHERE parent_id = 'asset-cand'"
            in joined
        )
    finally:
        store.close()


def test_merge_missing_with_candidate_rewrites_dependency_edges_onto_the_survivor(
    tmp_path: Path,
) -> None:
    """★ 依赖边改写：候选的**两边**都改写成 survivor（missing 行），不是随删行被毁掉。

    依赖四句（去重 ×2 ＋ 改写 ×2）：出边（`child_id = 候选`）改指
    missing、入边（`parent_id = 候选`）改指 missing；与 missing 那边**重复**的
    （同 parent/child、role、input_index）先删掉再改指。不改写的后果是真血缘损失：删候选行时
    `child_id` 上是 `ON DELETE CASCADE`（出边整行消失）、`parent_id` 上是
    `ON DELETE SET NULL`（入边被置空）——`0001_stardust_vault.sql` 的 `asset_dependencies` 外键。
    表与写入者都在（`0001_stardust_vault.sql` 的 `asset_dependencies` / `src/canvas/media_asset_record.py`
    的 `_INSERT_DEPENDENCY_SQL`）。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-cand", path="docs/cand.png"))
        repo.ensure_enrolled(
            _enrolled_row(asset_id="asset-m", path="docs/m.png", status=ASSET_STATUS_MISSING)
        )
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-x", path="docs/x.png"))
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-y", path="docs/y.png"))
        # 直接落边要包一个写事务（裸 INSERT 会开出隐式事务，下一跳 BEGIN IMMEDIATE 会撞车）。
        with store.write_transaction():
            _seed_dependency_role(store, "source", "render")
            # 出边：候选产自 X ⇒ 应改写成 missing 产自 X
            _insert_dependency_edge(
                store, child_id="asset-cand", parent_id="asset-x", role="source", input_index=0
            )
            # 出边·重复格：missing 那边已有同 (parent=X, role=source, input_index=NULL) 的边
            #（NULL 那一格 UNIQUE 拦不住，所以这条真能并存）⇒ 去重应删掉候选那份
            _insert_dependency_edge(
                store, child_id="asset-m", parent_id="asset-x", role="source", input_index=None
            )
            _insert_dependency_edge(
                store, child_id="asset-cand", parent_id="asset-x", role="source", input_index=None
            )
            # 入边：Y 产自候选 ⇒ 应改写成 Y 产自 missing
            _insert_dependency_edge(
                store, child_id="asset-y", parent_id="asset-cand", role="source", input_index=0
            )
            # 入边·重复格：同上，去重应删掉候选那一份
            _insert_dependency_edge(
                store, child_id="asset-y", parent_id="asset-m", role="render", input_index=None
            )
            _insert_dependency_edge(
                store, child_id="asset-y", parent_id="asset-cand", role="render", input_index=None
            )

        assert (
            repo.merge_missing_with_candidate(
                "asset-m", repo.get("asset-cand"), {"merged": True}, "image", 1_770_000_000_444
            )
            is True
        )

        # 末态：两条 plain 边都指到 survivor；两条重复格**只剩 missing 那一份**；
        # 候选那一侧的边一条都不剩（既没被 CASCADE 删掉、也没被 SET NULL 置空）。
        assert _dependency_edges(store) == [
            ("asset-m", "asset-x", "source", 0),
            ("asset-m", "asset-x", "source", None),
            ("asset-y", "asset-m", "render", None),
            ("asset-y", "asset-m", "source", 0),
        ]
    finally:
        store.close()


def test_merge_missing_with_candidate_rolls_back_when_the_rewrite_would_create_a_self_edge(
    tmp_path: Path,
) -> None:
    """异常格（**与 DDL 同约束**）：候选与 missing **互为对方**的边，改写成 survivor 会出自环
    ⇒ 撞 `CHECK (parent_id IS NULL OR parent_id <> child_id)`（`0001_stardust_vault.sql` 的
    `asset_dependencies`）、整笔回滚。

    这是那四句改写语句的**必然**结果：同一张表的同一个 CHECK 撞了就整笔回滚（**不是**
    静默毁边）。把这一格钉住，免得将来有人把这条约束异常悄悄吞掉。观察"改写成 survivor"
    的**正例**在 `…rewrites_dependency_edges_onto_the_survivor`（用第三个节点绕开自环）。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-cand", path="docs/cand.png"))
        repo.ensure_enrolled(
            _enrolled_row(asset_id="asset-m", path="docs/m.png", status=ASSET_STATUS_MISSING)
        )
        # 裸 INSERT 要包写事务（否则隐式事务会把下一跳 BEGIN IMMEDIATE 顶掉）
        with store.write_transaction():
            _seed_dependency_role(store, "source")
            _insert_dependency_edge(
                store, child_id="asset-cand", parent_id="asset-m", role="source", input_index=0
            )
            _insert_dependency_edge(
                store, child_id="asset-m", parent_id="asset-cand", role="source", input_index=0
            )

        with pytest.raises(sqlite3.IntegrityError):
            repo.merge_missing_with_candidate("asset-m", repo.get("asset-cand"), {}, "image", 1)

        # 整笔回滚：候选行还在、两条边一格未动（没有"边被删一半"的中间态）
        assert repo.get("asset-cand") is not None
        assert _dependency_edges(store) == [
            ("asset-cand", "asset-m", "source", 0),
            ("asset-m", "asset-cand", "source", 0),
        ]
    finally:
        store.close()


def test_merge_missing_with_candidate_transplants_identity_and_drops_the_candidate(
    tmp_path: Path,
) -> None:
    """正常：候选行的身份整套搬到 missing 行、候选行删掉、指它的别的 missing 行也清干净。

    末态逐格：missing 行 `active` ＋ 候选的 `path`/`name`/`size`/
    `mtime_ms`/`dev_id`/`inode`/`birthtime_ms`/`quick_hash`/`mime_type`；两个候选列清空；
    `metadata` 是合并结果（**missing 覆盖候选**）；候选行整行不在。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(
            _enrolled_row(
                asset_id="asset-cand",
                path="docs/cand.png",
                name="cand.png",
                fileSize=555,
                quick_hash="c" * 32,
                mime_type="image/png",
                metadata={"from_candidate": 1, "shared": "candidate"},
            )
        )
        repo.ensure_enrolled(
            _enrolled_row(
                asset_id="asset-m",
                path="docs/m.png",
                status=ASSET_STATUS_MISSING,
                quick_hash="",
                metadata={"shared": "missing"},
                candidate_asset_id="asset-cand",
                candidate_path="docs/cand.png",
            )
        )
        # 另有一条 missing 行也指着这个候选（清引用那一格要连它一起）
        repo.ensure_enrolled(
            _enrolled_row(
                asset_id="asset-other",
                path="docs/other.png",
                status=ASSET_STATUS_MISSING,
                candidate_asset_id="asset-cand",
                candidate_path="docs/cand.png",
            )
        )
        candidate = repo.get("asset-cand")
        assert (
            repo.merge_missing_with_candidate(
                "asset-m",
                candidate,
                {**candidate["metadata"], **repo.get("asset-m")["metadata"]},
                repo.get("asset-m")["type"],
                1_770_000_000_555,
            )
            is True
        )
        assert repo.get("asset-cand") is None  # 候选行整行没了
        merged = repo.get("asset-m")
        assert merged["status"] == ASSET_STATUS_ACTIVE
        assert merged["path"] == "docs/cand.png"
        assert merged["name"] == "cand.png"
        assert merged["fileSize"] == 555
        assert merged["quick_hash"] == "c" * 32
        assert merged["mime_type"] == "image/png"
        assert merged["dev_id"] == candidate["dev_id"]
        assert merged["inode"] == candidate["inode"]
        assert merged["birthtime_ms"] == candidate["birthtime_ms"]
        assert merged["updated_at"] == 1_770_000_000_555
        assert (merged["candidate_asset_id"], merged["candidate_path"]) == (None, None)
        # 覆盖方向：missing 那一份盖住候选那一份（base=候选, override=missing）
        assert merged["metadata"]["shared"] == "missing"
        assert merged["metadata"]["from_candidate"] == 1
        other = repo.get("asset-other")
        assert (other["candidate_asset_id"], other["candidate_path"]) == (None, None)
    finally:
        store.close()


def test_merge_missing_with_candidate_rolls_the_whole_thing_back_on_a_path_collision(
    tmp_path: Path,
) -> None:
    """异常格（**原子性**）：最后一步（把候选身份搬到 missing 行）撞 UNIQUE ⇒ **整串一起回滚**，候选行**还在**。

    造法：把候选行的 `path` 手改成**另一条在册行**的路径（一次"读到旧快照"的等价物）
    ⇒ 删掉候选行之后，missing 行要占的那个路径仍被别人占着 ⇒ `IntegrityError`。
    这一格正是"三段各自成事务"会留下的那个窗口的反面：
    **要么整串都成，要么一行都不动**（依赖边那两句也一并回滚）。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-cand", path="docs/cand.png"))
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-hold", path="docs/hold.png"))
        repo.ensure_enrolled(
            _enrolled_row(asset_id="asset-m", path="docs/m.png", status=ASSET_STATUS_MISSING)
        )
        stale_candidate = {**repo.get("asset-cand"), "path": "docs/hold.png"}
        with pytest.raises(sqlite3.IntegrityError):
            repo.merge_missing_with_candidate(
                "asset-m", stale_candidate, {"merged": True}, "image", 1_770_000_000_666
            )
        assert repo.get("asset-cand") is not None  # 候选行没被删掉
        untouched = repo.get("asset-m")
        assert untouched["status"] == ASSET_STATUS_MISSING
        assert untouched["path"] == "docs/m.png"
        assert untouched["metadata"] == {}  # metadata 那一步也回滚了
    finally:
        store.close()


def test_merge_missing_with_candidate_returns_false_when_the_missing_row_is_gone(
    tmp_path: Path,
) -> None:
    """边界：missing 行不在册 ⇒ `False`、**什么都不动**（候选行也不许被删）。

    本包把回读收进事务、读不到就早退（`merge_missing_with_candidate` 的 docstring 里
    记着这一格）。
    """
    store, repo = _open_repo(tmp_path)
    try:
        repo.ensure_enrolled(_enrolled_row(asset_id="asset-cand", path="docs/cand.png"))
        candidate = repo.get("asset-cand")
        assert repo.merge_missing_with_candidate("ghost", candidate, {}, None, 1) is False
        assert repo.get("asset-cand") is not None
        assert repo.merge_missing_with_candidate("ghost", {}, {}, None, 1) is False
        assert repo.merge_missing_with_candidate(None, candidate, {}, None, 1) is False
    finally:
        store.close()
