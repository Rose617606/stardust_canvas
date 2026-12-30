"""`TextVersionRepo` 的契约测试（P3；并发行为属 S3）：正常、边界与异常路径。

本域的行为约定：

- `TextVersionRepo` 与 `ProjectAnchorRepo`（D8）各自独立、各自持有契约测试；
  并发写这两个域时共用同一把锁，不会互相覆盖。
- 导入路径固定为 `from canvas.vault_store.text_versions_repo import …`，**不经过包顶层**
  （`__init__.py` 的包顶层导出归 P1）。
- `text_document_versions` 只有本类这一个写入者；本域仓库不以内存集合持有行的副本，
  行以表为准。
- 同锁：单连接 + 一把 `threading.RLock`，三个域**共用同一把**（D4）。

表约束带来的一条边界：`text_document_versions` 带
`FOREIGN KEY (asset_id) REFERENCES assets(id) ON DELETE CASCADE`，而 `VaultStore`
开库即设 `PRAGMA foreign_keys = ON` ⇒ **版本行只能写给 `assets` 表里已有的资产**，
夹具必须先在 `assets` 里放一行。这也是一条**迁移顺序约束**：从 JSON 导入库时必须先写
`assets`、再写版本行（P5、P6 的写入都受这条外键约束）。

夹具直接写 SQL，不经过 `AssetRepo`（P2）：两个域的文件不相交、可并行，
测试夹具不跨域耦合。

表结构引用一律用表名与列名（`#63`）。
"""

from __future__ import annotations

import ast
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from canvas.vault_store import VaultStore
from canvas.vault_store import text_versions_repo
from canvas.vault_store.project_anchors_repo import ProjectAnchorRepo
from canvas.vault_store.text_versions_repo import (
    ROW_CONTRACT_MARKER,
    TABLE_NAME,
    TextVersionRepo,
)

# `assets` 表最小可插行（NOT NULL 列：id / path / size / mtime_ms / name / created_at /
# updated_at）
_ASSET_ID = "asset-0001"
_ASSET_PATH = "docs/note.txt"
_VERSION_ID = "version-0001"

# 版本行的 sha256 列带 `CHECK (length(content_hash) = 64)` ⇒ 常量而不是随手拼
_CONTENT_HASH = "a" * 64


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


def _open_store(tmp_path: Path) -> VaultStore:
    return VaultStore.open(tmp_path / "ws")


def _enroll_asset(store: VaultStore, asset_id: str = _ASSET_ID, path: str = _ASSET_PATH) -> None:
    """往 `assets` 表直接插一行（版本行的外键要求资产行先存在）。"""
    with store.write_transaction():
        store._connection.execute(
            "INSERT INTO assets (id, path, size, mtime_ms, name, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (asset_id, path, 0, 1_700_000_000_000, path.rsplit("/", 1)[-1], 1, 1),
        )


def _version_row(version_id: str = _VERSION_ID, **overrides: Any) -> dict[str, Any]:
    """一份**键齐全**的版本行（驼峰键＝`vault.json` 里 `textVersions` 块的形状）。"""
    row: dict[str, Any] = {
        "id": version_id,
        "assetId": _ASSET_ID,
        "seq": 1,
        "title": "初稿",
        "note": "",
        "noteSource": "manual",
        "contentHash": _CONTENT_HASH,
        "contentBytes": 12,
        "storedBytes": 8,
        "codec": "zstd",
        "storageKind": "full",
        "objectState": "present",
        "baseVersionId": None,
        "origin": "manual",
        "restoredFromVersionId": None,
        "nodeId": None,
        "relPath": _ASSET_PATH,
        "pinned": False,
        "createdAt": 1_700_000_000_000,
    }
    row.update(overrides)
    return row


def _anchor_row(anchor_path: str = ".stardust/project-assets/hero.png") -> dict[str, Any]:
    """锚点域的一行（并发测试里当"另一个域"用；只取本测试需要的列）。"""
    return {
        "anchorRelPath": anchor_path,
        "assetId": _ASSET_ID,
        "projectFolder": "proj-a",
        "sourceRelPath": "assets/hero.png",
        "srcIno": 42,
        "srcSize": 7,
        "srcMtimeMs": 1_700_000_000_000,
        "linkMode": "hardlink",
        "createdAt": 1_700_000_000_000,
        "updatedAt": 1_700_000_000_000,
    }


# ---------------------------------------------------------------------------
# 正常路径
# ---------------------------------------------------------------------------


def test_round_trip_keeps_the_rows_verbatim(tmp_path: Path) -> None:
    """正常：整块写进去、整块读回来，**逐键逐值相同**（D10：对外契约一个字不动）。

    改坏了怎么红：键映射表少一列 / 读口少映射一列 ⇒ 逐键比对立刻红。
    """
    store = _open_store(tmp_path)
    try:
        _enroll_asset(store)
        repo = TextVersionRepo(store)
        first = _version_row()
        second = _version_row("version-0002", seq=2, title="二稿", pinned=True)

        repo.replace_all({first["id"]: first, second["id"]: second})

        assert repo.rows() == {first["id"]: first, second["id"]: second}
    finally:
        store.close()


def test_replace_all_replaces_instead_of_merging(tmp_path: Path) -> None:
    """正常：**整块替换**——上一批里有、这一批里没有的行必须消失（不是 upsert 合并）。

    改坏了怎么红：实现改成按行 upsert ⇒ 旧行留下来，红。
    """
    store = _open_store(tmp_path)
    try:
        _enroll_asset(store)
        repo = TextVersionRepo(store)
        repo.replace_all({_VERSION_ID: _version_row()})
        kept = _version_row("version-0002", seq=2)

        repo.replace_all({kept["id"]: kept})

        assert repo.rows() == {kept["id"]: kept}
    finally:
        store.close()


def test_replace_all_touches_only_its_own_block(tmp_path: Path) -> None:
    """正常：**只动自己的键**（`src/canvas/vault.py` 的 `Vault.text_versions` 只替换版本块）。

    库这一层"自己的键" = 自己那张表 ⇒ 别的表（`assets` / `workspace_meta`）一行不许动。
    改坏了怎么红：实现里 DELETE 打宽了（比如 WHERE 之外还去清别的表）⇒ 计数变。
    """
    store = _open_store(tmp_path)
    try:
        _enroll_asset(store)
        repo = TextVersionRepo(store)

        def counts() -> tuple[int, int]:
            assets = store._connection.execute("SELECT COUNT(*) FROM assets").fetchone()[0]
            meta = store._connection.execute("SELECT COUNT(*) FROM workspace_meta").fetchone()[0]
            return assets, meta

        before = counts()
        repo.replace_all({_VERSION_ID: _version_row()})
        repo.replace_all(None)

        assert counts() == before
    finally:
        store.close()


def test_read_is_a_select_not_a_memory_mirror(tmp_path: Path) -> None:
    """正常：**读 = SELECT，零内存缓存**（实现不以内存集合持有行副本）。

    改坏了怎么红：实现里加一层 `self._cache`（读走缓存）⇒ 库被别处改了而 `rows()`
    还是旧值，这条红。**这条同时证明行副本只在表里，没有留在内存**。
    """
    store = _open_store(tmp_path)
    try:
        _enroll_asset(store)
        repo = TextVersionRepo(store)
        repo.replace_all({_VERSION_ID: _version_row()})

        # 绕过 repo 直接改库（模拟"另一个写者"），读口必须看得见
        with store.write_transaction():
            store._connection.execute(
                f"UPDATE {TABLE_NAME} SET title = ?, seq = ? WHERE id = ?",
                ("改过的标题", 9, _VERSION_ID),
            )

        assert repo.rows()[_VERSION_ID]["title"] == "改过的标题"
        assert repo.rows()[_VERSION_ID]["seq"] == 9
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 边界
# ---------------------------------------------------------------------------


def test_empty_block_reads_back_as_an_empty_mapping(tmp_path: Path) -> None:
    """边界：没写过 / 清空后，读口回 `{}`——**不是 `None`**。

    为什么读口不区分：`vault.json` 那一层能区分"键不存在"（`None`）与"键是空对象"
    （`{}`），**库这一层区分不了**（空表就是空表）。两个读口（`src/canvas/text_versions.py`
    的 `_load_rows`、`project_assets.py` 的 `load_anchor_rows`）都把"读不成 Mapping"
    归一成 `{}` ⇒ 读口一律回 `{}`；`None` 只在**写口**保留（= 清空）。
    P5 的读口按同一规则归一。
    """
    store = _open_store(tmp_path)
    try:
        repo = TextVersionRepo(store)
        assert repo.rows() == {}

        _enroll_asset(store)  # 版本行的外键要求资产行先存在
        repo.replace_all({_VERSION_ID: _version_row()})
        repo.replace_all({})
        assert repo.rows() == {}
    finally:
        store.close()


def test_replace_all_none_clears_the_block(tmp_path: Path) -> None:
    """边界：`None` = 删键（`src/canvas/vault.py` 的 `Vault.text_versions` 传 `None` 即清空该块）。"""
    store = _open_store(tmp_path)
    try:
        _enroll_asset(store)
        repo = TextVersionRepo(store)
        repo.replace_all({_VERSION_ID: _version_row()})

        repo.replace_all(None)

        assert repo.rows() == {}
        count = store._connection.execute(f"SELECT COUNT(*) FROM {TABLE_NAME}").fetchone()[0]
        assert count == 0
    finally:
        store.close()


def test_optional_keys_fall_back_to_the_schema_defaults(tmp_path: Path) -> None:
    """边界：缺省键不写 NULL 进去，而是**让引擎套 DDL 的默认值**。

    默认值：`title DEFAULT ''` / `note DEFAULT ''` / `note_source DEFAULT 'manual'` /
    `storage_kind DEFAULT 'full'` / `object_state DEFAULT 'present'` /
    `origin DEFAULT 'manual'` / `pinned DEFAULT 0`；可空列
    （`base_version_id` / `restored_from_version_id` / `node_id` / `rel_path`）**回 None**。

    改坏了怎么红：实现里"缺键就填 None"⇒ `title` 撞 NOT NULL 抛异常（或读回 None），红。
    """
    store = _open_store(tmp_path)
    try:
        _enroll_asset(store)
        repo = TextVersionRepo(store)
        minimal = {
            "id": _VERSION_ID,
            "assetId": _ASSET_ID,
            "seq": 1,
            "contentHash": _CONTENT_HASH,
            "contentBytes": 12,
            "storedBytes": 8,
            "codec": "zstd",
            "createdAt": 1_700_000_000_000,
        }

        repo.replace_all({_VERSION_ID: minimal})

        row = repo.rows()[_VERSION_ID]
        assert row["title"] == ""
        assert row["note"] == ""
        assert row["noteSource"] == "manual"
        assert row["storageKind"] == "full"
        assert row["objectState"] == "present"
        assert row["origin"] == "manual"
        assert row["pinned"] is False
        assert row["baseVersionId"] is None
        assert row["restoredFromVersionId"] is None
        assert row["nodeId"] is None
        assert row["relPath"] is None
    finally:
        store.close()


def test_pinned_is_a_bool_outside_and_0_1_in_the_column(tmp_path: Path) -> None:
    """边界：`pinned` 行上是 **bool**（`vault.json` 的形状）、列上是 **0/1**。

    列定义是 `INTEGER NOT NULL DEFAULT 0 CHECK (pinned IN (0, 1))`；行上存 bool 是既定约定
    （`True == 1`）：`src/canvas/text_versions.py` 的 `row_to_version` 按 bool 读，
    `TextVersion.save` 写 `version["pinned"] = False` ⇒ 边界上转一次。
    这符合"行上驼峰、列上蛇形、边界映射一次"，也是本域唯一一处类型转换。

    改坏了怎么红：直接绑 bool（sqlite3 会把 `True` 存成 1 但读回是 1 不是 True）⇒ `is True` 红。
    """
    store = _open_store(tmp_path)
    try:
        _enroll_asset(store)
        repo = TextVersionRepo(store)
        pinned = _version_row("version-pinned", seq=2, pinned=True)
        unpinned = _version_row("version-unpinned", seq=3, pinned=False)

        repo.replace_all({pinned["id"]: pinned, unpinned["id"]: unpinned})

        raw = dict(
            store._connection.execute(
                f"SELECT id, pinned FROM {TABLE_NAME} ORDER BY seq"
            ).fetchall()
        )
        assert raw["version-pinned"] == 1
        assert raw["version-unpinned"] == 0
        assert repo.rows()["version-pinned"]["pinned"] is True
        assert repo.rows()["version-unpinned"]["pinned"] is False
    finally:
        store.close()


def test_pinned_accepts_0_and_1_as_integers(tmp_path: Path) -> None:
    """边界：`0` / `1`（整数）也收——从 JSON 之外导入的数据给的就是整数。"""
    store = _open_store(tmp_path)
    try:
        _enroll_asset(store)
        repo = TextVersionRepo(store)
        one = _version_row("version-1", seq=1, pinned=1)
        zero = _version_row("version-0", seq=2, pinned=0)

        repo.replace_all({one["id"]: one, zero["id"]: zero})

        assert repo.rows()["version-1"]["pinned"] is True
        assert repo.rows()["version-0"]["pinned"] is False
    finally:
        store.close()


def test_an_engine_constraint_can_still_be_checked_by_the_caller(tmp_path: Path) -> None:
    """边界：引擎级的列约束**不翻译成自家异常**，直接抛出去。

    `content_hash` 带 `CHECK (length(content_hash) = 64)`——这类"引擎抓得到"的错由引擎抛
    （`sqlite3.IntegrityError`），这一层不自造一套。
    改坏了怎么红：实现里加一层"包成 ValueError"⇒ `pytest.raises(sqlite3.IntegrityError)` 红。
    """
    store = _open_store(tmp_path)
    try:
        _enroll_asset(store)
        repo = TextVersionRepo(store)
        bad = _version_row(contentHash="too-short")

        with pytest.raises(sqlite3.IntegrityError):
            repo.replace_all({bad["id"]: bad})
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 异常
# ---------------------------------------------------------------------------


def test_unknown_key_is_rejected_and_the_previous_block_survives(tmp_path: Path) -> None:
    """异常：行上出现**表里没有的键** ⇒ 拒绝整批，且**一个事务都没开**（旧块不变）。

    为什么拒绝而不是静默丢弃：只按显式列名插入时，多出来的键会被无声丢掉——也就是
    **在用户不知情时改他的数据**，与"缺值就填当前时间"是同一类错误。版本行是用户显式
    数据，其写入不允许由时间或资源压力驱动 ⇒ 拒绝。
    """
    store = _open_store(tmp_path)
    try:
        _enroll_asset(store)
        repo = TextVersionRepo(store)
        good = _version_row()
        repo.replace_all({good["id"]: good})
        bad = _version_row(**{"nodePath": "不该进来的键"})

        with pytest.raises(ValueError) as raised:
            repo.replace_all({bad["id"]: bad})

        assert ROW_CONTRACT_MARKER in str(raised.value)
        assert "nodePath" in str(raised.value)
        # 校验发生在开事务前 ⇒ 旧块一个字节没动（整批拒绝，不留半批）
        assert repo.rows() == {good["id"]: good}
    finally:
        store.close()


def test_block_must_be_a_mapping_or_none(tmp_path: Path) -> None:
    """异常：整块传了 list / str（不是 Mapping，也不是 `None`）⇒ 拒绝。"""
    store = _open_store(tmp_path)
    try:
        repo = TextVersionRepo(store)
        for bad_block in ([_version_row()], "rows", 7):
            with pytest.raises(ValueError) as raised:
                repo.replace_all(bad_block)  # type: ignore[arg-type]
            assert ROW_CONTRACT_MARKER in str(raised.value)
    finally:
        store.close()


def test_each_row_must_be_a_mapping(tmp_path: Path) -> None:
    """异常：行不是 Mapping（比如是 JSON 里那种被截断的数组）⇒ 拒绝。"""
    store = _open_store(tmp_path)
    try:
        repo = TextVersionRepo(store)
        with pytest.raises(ValueError) as raised:
            repo.replace_all({_VERSION_ID: [1, 2, 3]})  # type: ignore[dict-item]
        assert ROW_CONTRACT_MARKER in str(raised.value)
    finally:
        store.close()


def test_map_key_must_equal_the_row_primary_key(tmp_path: Path) -> None:
    """异常：容器的键与行上的 `id` 不一致 ⇒ 拒绝。

    为什么要拦：写口绑的是**行上的 `id`**，读口回的键是**库里的 `id`** ⇒ 两者不一致时
    "写进去的键"和"读出来的键"是两回事，是**静默错位**。两个调用方都按
    `rows[version["id"]] = version` 写（`src/canvas/text_versions.py` 的 `TextVersion.save`），
    不会触发这一格。
    """
    store = _open_store(tmp_path)
    try:
        _enroll_asset(store)
        repo = TextVersionRepo(store)
        row = _version_row("version-real")

        with pytest.raises(ValueError) as raised:
            repo.replace_all({"version-另一个": row})

        assert ROW_CONTRACT_MARKER in str(raised.value)
    finally:
        store.close()


def test_primary_key_must_be_a_non_empty_string(tmp_path: Path) -> None:
    """异常：主键缺 / `None` / 空串 ⇒ 拒绝。

    这条挡的是引擎挡不住的一格：`id TEXT PRIMARY KEY` 在非 STRICT 表里
    **允许 NULL**（SQLite 的历史行为：只有 INTEGER PRIMARY KEY / WITHOUT ROWID /
    STRICT / 显式 NOT NULL 才强制非空），而 `CHECK (length(id) > 0)`
    在 NULL 上求值为 NULL ⇒ **CHECK 也算过**。空串两条都能抓（`length('') = 0`），
    **只有 NULL 会静默变成一行没有主键的数据**。
    """
    store = _open_store(tmp_path)
    try:
        _enroll_asset(store)
        repo = TextVersionRepo(store)
        missing = {k: v for k, v in _version_row().items() if k != "id"}

        for bad_row in (missing, _version_row(id=None), _version_row(id="")):
            with pytest.raises(ValueError) as raised:
                repo.replace_all({"some-key": bad_row})
            assert ROW_CONTRACT_MARKER in str(raised.value)
    finally:
        store.close()


def test_pinned_must_be_a_boolean_or_0_1(tmp_path: Path) -> None:
    """异常：`pinned` 传了别的类型（例如字符串）⇒ 拒绝，不猜。"""
    store = _open_store(tmp_path)
    try:
        _enroll_asset(store)
        repo = TextVersionRepo(store)
        bad = _version_row(pinned="yes")

        with pytest.raises(ValueError) as raised:
            repo.replace_all({bad["id"]: bad})

        assert ROW_CONTRACT_MARKER in str(raised.value)
    finally:
        store.close()


def test_missing_asset_row_rolls_the_whole_block_back(tmp_path: Path) -> None:
    """异常：**外键抓的那一格**——版本行的 `asset_id` 在 `assets` 里不存在 ⇒ 引擎抛，
    且**整块回滚**（前一行也不许留下）。

    `text_document_versions` 的 `FOREIGN KEY (asset_id) REFERENCES assets(id) ON DELETE CASCADE`
    配合开库即设的 `PRAGMA foreign_keys = ON` 生效。这条同时证明"整块替换 = **一个事务**"：
    坏行在最后一行时，前面已经插进去的行必须一起回滚。
    """
    store = _open_store(tmp_path)
    try:
        _enroll_asset(store)
        repo = TextVersionRepo(store)
        good = _version_row("version-good", seq=1)
        orphan = _version_row("version-orphan", seq=2, assetId="asset-不存在")

        with pytest.raises(sqlite3.IntegrityError):
            repo.replace_all({good["id"]: good, orphan["id"]: orphan})

        assert repo.rows() == {}
        # 事务必须有始有终：抛出去之后不许把连接留在"开着事务"的状态上
        # （留着的后果是后续每一次写都进那个永远不提交的事务）
        assert store.in_transaction is False
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 同锁并发（S3 的并发行为）
# ---------------------------------------------------------------------------


def test_two_domains_written_concurrently_do_not_clobber_each_other(tmp_path: Path) -> None:
    """**S3 的并发行为**：两个线程同时写两个域，**互不覆盖**（D4：同一把 RLock）。

    为什么这条必要：库里存在"可以被并发写的连接"，而 `VaultStore` 只**罩写事务**
    ——两个域各自 `replace_all` 是 DELETE 全表 + 按行 INSERT，交错一次就是"另一个域被
    清空"。这条测试守的就是两个域共用同一把锁。

    改坏了怎么红：把 `write_transaction()` 去掉一层（或各域自己开连接）⇒
    要么抛 `sqlite3` 的并发错，要么最终读数少一个域，两种都红。
    """
    store = _open_store(tmp_path)
    try:
        _enroll_asset(store)
        versions = TextVersionRepo(store)
        anchors = ProjectAnchorRepo(store)
        iterations = 25
        start = threading.Barrier(2)
        # 两个线程各自的**终态行**（最后一个写的那个）——下面拿它当预期读数
        final_version = _version_row(f"version-{iterations - 1}", seq=iterations)
        final_anchor = _anchor_row(f".stardust/project-assets/hero-{iterations - 1}.png")

        def write_versions() -> None:
            start.wait()
            for index in range(iterations):
                row = _version_row(f"version-{index}", seq=index + 1)
                versions.replace_all({row["id"]: row})

        def write_anchors() -> None:
            start.wait()
            for index in range(iterations):
                row = _anchor_row(f".stardust/project-assets/hero-{index}.png")
                anchors.replace_all({row["anchorRelPath"]: row})

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(write_versions), pool.submit(write_anchors)]
            # 两个线程里抛出来的异常在这里重新抛（否则测试会"绿着掩盖"并发错误）
            for future in futures:
                future.result()

        # 两个域各自收在自己的终态上：谁也没把谁清掉
        assert anchors.rows() == {final_anchor["anchorRelPath"]: final_anchor}
        assert versions.rows() == {final_version["id"]: final_version}
    finally:
        store.close()


def test_a_reader_never_sees_a_half_replaced_block(tmp_path: Path) -> None:
    """**同锁的另一半（读）**：整块替换的 DELETE 与 INSERT 之间那张**空表**，
    别的线程一次都不许看见。

    为什么要紧：整块替换是"先清空、再写满"（`replace_all` 的语义），
    中间态是**空块**——读得到它，就等于读到"我的版本全没了"。
    读口因此也进同一把锁（`VaultStore.write_lock`），不是"读无所谓"。

    改坏了怎么红：把读口的锁去掉 ⇒ 扫描期间会出现 0 条观测，这个用例会以 `{1, 0}` 红
    （P3 的读侧并发行为）。
    """
    store = _open_store(tmp_path)
    try:
        _enroll_asset(store)
        versions = TextVersionRepo(store)
        versions.replace_all({_VERSION_ID: _version_row()})
        observations: list[int] = []
        start = threading.Barrier(2)

        def replace_repeatedly() -> None:
            start.wait()
            for index in range(40):
                row = _version_row(f"version-{index}", seq=index + 1)
                versions.replace_all({row["id"]: row})

        def read_repeatedly() -> None:
            start.wait()
            for _ in range(400):
                observations.append(len(versions.rows()))

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(replace_repeatedly), pool.submit(read_repeatedly)]
            for future in futures:
                future.result()

        assert set(observations) == {1}, (
            f"读到了半截的块：观测到 {sorted(set(observations))} 条。"
            "整块替换（清空 + 写满）必须对别的线程不可见 ⇒ 读口也要进同一把锁。"
        )
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 硬边界：本模块自己不许开连接
# ---------------------------------------------------------------------------


def test_repo_module_never_opens_its_own_connection() -> None:
    """本域实现**一行 sqlite3 都不许 import**（硬边界：连接只从 store 拿）。

    为什么这条不重复：跨包门禁 `tests/canvas/test_vault_store_handle_gate.py` 把
    `vault_store/` **整包豁免**在"开库点"之外（`_ALLOWED_CONNECT_PACKAGES`）——
    它守的是"包里那条连接别被外借"，抓不住"包内又多开一条"。这条补上那半格。
    """
    source = Path(text_versions_repo.__file__).read_text(encoding="utf-8")
    imported = {
        alias.name
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    assert "sqlite3" not in imported, (
        "本域子仓库不许自己开库/引入 sqlite3：连接与锁只从注入的 `VaultStore` 拿"
        "（设计 §3.2(a)：取句柄那一跳收紧）"
    )
