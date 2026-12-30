"""`ProjectAnchorRepo` 的契约测试（P3；并发行为属 S3）：正常、边界与异常路径。

本域的行为约定：

- `ProjectAnchorRepo` 与 `TextVersionRepo`（D8）各自独立、各自持有契约测试；
  并发写这两个域时共用同一把锁，不会互相覆盖。
- 导入路径固定为 `from canvas.vault_store.project_anchors_repo import …`，**不经过包顶层**。
- `project_asset_anchors` 只有本类这一个写入者；本域仓库不以内存集合持有行的副本，
  行以表为准。
- 同锁：单连接 + 一把 `threading.RLock`，三个域**共用同一把**（D4）。

表约束带来两处边界：

1. 本表**没有外键**（全表零 `REFERENCES`）⇒ 夹具不必先建 `assets` 行
   （只有并发测试里那个"另一个域"需要，见 `_enroll_asset` 的注释）；
2. 本表有**两条唯一性/取值约束**是引擎抓的：`UNIQUE (asset_id, project_folder)`
   （唯一索引 `idx_project_asset_anchors_identity`）与
   `CHECK (link_mode IN ('hardlink', 'copy'))`——各有一条异常用例。

表结构引用一律用表名、列名与索引名（`#63`）。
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
from canvas.vault_store import project_anchors_repo
from canvas.vault_store.project_anchors_repo import (
    ROW_CONTRACT_MARKER,
    TABLE_NAME,
    ProjectAnchorRepo,
)
from canvas.vault_store.text_versions_repo import TextVersionRepo

_ANCHOR_PATH = ".stardust/project-assets/hero.png"
_ASSET_ID = "asset-0001"

# 版本域那一行需要的外键目标（只有并发/跨域那两条用例用得上，见模块 docstring）
_VERSION_ASSET_ID = "asset-doc"
_VERSION_ID = "version-0001"
_VERSION_CONTENT_HASH = "b" * 64


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


def _open_store(tmp_path: Path) -> VaultStore:
    return VaultStore.open(tmp_path / "ws")


def _enroll_asset(store: VaultStore, asset_id: str = _VERSION_ASSET_ID) -> None:
    """给版本域那半边的夹具：`text_document_versions.asset_id` 有外键，资产行必须先存在。"""
    with store.write_transaction():
        store._connection.execute(
            "INSERT INTO assets (id, path, size, mtime_ms, name, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (asset_id, "docs/note.txt", 0, 1_700_000_000_000, "note.txt", 1, 1),
        )


def _version_row(version_id: str = _VERSION_ID) -> dict[str, Any]:
    """版本域的**最小合法行**（只有 NOT NULL 无默认值的那些键）——这里只当"另一个域"。"""
    return {
        "id": version_id,
        "assetId": _VERSION_ASSET_ID,
        "seq": 1,
        "contentHash": _VERSION_CONTENT_HASH,
        "contentBytes": 12,
        "storedBytes": 8,
        "codec": "zstd",
        "createdAt": 1_700_000_000_000,
    }


def _anchor_row(anchor_path: str = _ANCHOR_PATH, **overrides: Any) -> dict[str, Any]:
    """一份**键齐全**的锚点行（驼峰键＝读口回的行形状，与 `vault.json` 里
    `projectAssetAnchors` 块的键集合相同）。"""
    row: dict[str, Any] = {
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
    row.update(overrides)
    return row


# ---------------------------------------------------------------------------
# 正常路径
# ---------------------------------------------------------------------------


def test_round_trip_keeps_the_rows_verbatim(tmp_path: Path) -> None:
    """正常：整块写进去、整块读回来，**逐键逐值相同**（D10：对外契约一个字不动）。

    改坏了怎么红：键映射表少一列 / 读口少映射一列 ⇒ 逐键比对立刻红。
    """
    store = _open_store(tmp_path)
    try:
        repo = ProjectAnchorRepo(store)
        first = _anchor_row()
        # 第二个锚点必须换一个 projectFolder：同 `(asset_id, project_folder)` 只许一行
        # （唯一索引 `idx_project_asset_anchors_identity`）
        second = _anchor_row(
            ".stardust/project-assets/hero-copy.png",
            projectFolder="proj-b",
            linkMode="copy",
            srcIno=None,
        )

        repo.replace_all({first["anchorRelPath"]: first, second["anchorRelPath"]: second})

        assert repo.rows() == {first["anchorRelPath"]: first, second["anchorRelPath"]: second}
    finally:
        store.close()


def test_replace_all_replaces_instead_of_merging(tmp_path: Path) -> None:
    """正常：**整块替换**——上一批里有、这一批里没有的行必须消失。

    改坏了怎么红：实现改成按行 upsert ⇒ 旧行留下来，红。
    """
    store = _open_store(tmp_path)
    try:
        repo = ProjectAnchorRepo(store)
        repo.replace_all({_ANCHOR_PATH: _anchor_row()})
        kept_path = ".stardust/project-assets/hero-copy.png"
        kept = _anchor_row(kept_path, linkMode="copy")

        repo.replace_all({kept["anchorRelPath"]: kept})

        assert repo.rows() == {kept["anchorRelPath"]: kept}
    finally:
        store.close()


def test_replace_all_touches_only_its_own_block(tmp_path: Path) -> None:
    """正常：**只动自己的键**（`src/canvas/vault.py` 的 `Vault.project_asset_anchors` 只替换锚点块）。

    库这一层验法：先写一行**另一个域**（版本域）的数据，再整块替换锚点，
    版本行必须一行不少。
    改坏了怎么红：实现里 DELETE 打宽了（或者两域共用一张表）⇒ 版本行没了，红。
    """
    store = _open_store(tmp_path)
    try:
        _enroll_asset(store)
        versions = TextVersionRepo(store)
        version = _version_row()
        versions.replace_all({version["id"]: version})

        ProjectAnchorRepo(store).replace_all({_ANCHOR_PATH: _anchor_row()})

        assert versions.rows()[version["id"]]["id"] == version["id"]
    finally:
        store.close()


def test_read_is_a_select_not_a_memory_mirror(tmp_path: Path) -> None:
    """正常：**读 = SELECT，零内存缓存**（实现不以内存集合持有行的副本，行以表为准）。

    改坏了怎么红：实现里加一层 `self._cache`（读走缓存）⇒ 库被别处改了而 `rows()`
    还是旧值，这条红。
    """
    store = _open_store(tmp_path)
    try:
        repo = ProjectAnchorRepo(store)
        repo.replace_all({_ANCHOR_PATH: _anchor_row()})

        with store.write_transaction():
            store._connection.execute(
                f"UPDATE {TABLE_NAME} SET src_size = ? WHERE anchor_rel_path = ?",
                (9999, _ANCHOR_PATH),
            )

        assert repo.rows()[_ANCHOR_PATH]["srcSize"] == 9999
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 边界
# ---------------------------------------------------------------------------


def test_empty_block_reads_back_as_an_empty_mapping(tmp_path: Path) -> None:
    """边界：没写过 / 清空后，读口回 `{}`——**不是 `None`**。

    为什么读口不区分：`vault.json` 那一层能区分"键不存在"（`None`）与"键是空对象"
    （`{}`），**库这一层区分不了**（空表就是空表）。消费者 `project_assets.py` 的
    `load_anchor_rows` 把"读不成 Mapping"归一成 `{}` ⇒ 读口一律回 `{}`；
    `None` 只在**写口**保留（= 清空）。
    """
    store = _open_store(tmp_path)
    try:
        repo = ProjectAnchorRepo(store)
        assert repo.rows() == {}

        repo.replace_all({_ANCHOR_PATH: _anchor_row()})
        repo.replace_all({})
        assert repo.rows() == {}
    finally:
        store.close()


def test_replace_all_none_clears_the_block(tmp_path: Path) -> None:
    """边界：`None` = 删键（`src/canvas/vault.py` 的 `Vault.project_asset_anchors` 传 `None` 即清空该块）。"""
    store = _open_store(tmp_path)
    try:
        repo = ProjectAnchorRepo(store)
        repo.replace_all({_ANCHOR_PATH: _anchor_row()})

        repo.replace_all(None)

        assert repo.rows() == {}
        count = store._connection.execute(f"SELECT COUNT(*) FROM {TABLE_NAME}").fetchone()[0]
        assert count == 0
    finally:
        store.close()


def test_optional_keys_fall_back_to_the_schema_defaults(tmp_path: Path) -> None:
    """边界：缺省键让引擎套 DDL 默认值，可空列回 `None`。

    表定义：`src_ino` / `src_size` / `src_mtime_ms` 可空（硬链接换内容时靠 ino 认、
    copy 模式靠 size+mtime 认，缺一个就是 NULL）、`link_mode DEFAULT 'hardlink'`。

    改坏了怎么红：实现里"缺键就填 None"⇒ `link_mode` 撞 NOT NULL 抛异常，红。
    """
    store = _open_store(tmp_path)
    try:
        repo = ProjectAnchorRepo(store)
        minimal = {
            "anchorRelPath": _ANCHOR_PATH,
            "assetId": _ASSET_ID,
            "projectFolder": "proj-a",
            "sourceRelPath": "assets/hero.png",
            "createdAt": 1_700_000_000_000,
            "updatedAt": 1_700_000_000_000,
        }

        repo.replace_all({_ANCHOR_PATH: minimal})

        row = repo.rows()[_ANCHOR_PATH]
        assert row["linkMode"] == "hardlink"
        assert row["srcIno"] is None
        assert row["srcSize"] is None
        assert row["srcMtimeMs"] is None
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 异常
# ---------------------------------------------------------------------------


def test_unknown_key_is_rejected_and_the_previous_block_survives(tmp_path: Path) -> None:
    """异常：行上出现**表里没有的键** ⇒ 拒绝整批，旧块不变。

    为什么拒绝而不是静默丢弃：只按显式列名插入时，多出来的键会被无声丢掉——也就是
    **在用户不知情时改他的数据**。锚点行是用户显式数据，其写入不允许由时间或资源
    压力驱动 ⇒ 拒绝。
    """
    store = _open_store(tmp_path)
    try:
        repo = ProjectAnchorRepo(store)
        good = _anchor_row()
        repo.replace_all({good["anchorRelPath"]: good})
        bad = _anchor_row(**{"sourceDevId": "不该进来的键"})

        with pytest.raises(ValueError) as raised:
            repo.replace_all({bad["anchorRelPath"]: bad})

        assert ROW_CONTRACT_MARKER in str(raised.value)
        assert "sourceDevId" in str(raised.value)
        assert repo.rows() == {good["anchorRelPath"]: good}
    finally:
        store.close()


def test_block_must_be_a_mapping_or_none(tmp_path: Path) -> None:
    """异常：整块传了 list / str（不是 Mapping，也不是 `None`）⇒ 拒绝。"""
    store = _open_store(tmp_path)
    try:
        repo = ProjectAnchorRepo(store)
        for bad_block in ([_anchor_row()], "rows", 7):
            with pytest.raises(ValueError) as raised:
                repo.replace_all(bad_block)  # type: ignore[arg-type]
            assert ROW_CONTRACT_MARKER in str(raised.value)
    finally:
        store.close()


def test_each_row_must_be_a_mapping(tmp_path: Path) -> None:
    """异常：行不是 Mapping ⇒ 拒绝。"""
    store = _open_store(tmp_path)
    try:
        repo = ProjectAnchorRepo(store)
        with pytest.raises(ValueError) as raised:
            repo.replace_all({_ANCHOR_PATH: ["不是映射"]})  # type: ignore[dict-item]
        assert ROW_CONTRACT_MARKER in str(raised.value)
    finally:
        store.close()


def test_map_key_must_equal_the_row_primary_key(tmp_path: Path) -> None:
    """异常：容器的键与行上的 `anchorRelPath` 不一致 ⇒ 拒绝（写进去的键与读出来的键错位）。"""
    store = _open_store(tmp_path)
    try:
        repo = ProjectAnchorRepo(store)
        row = _anchor_row()

        with pytest.raises(ValueError) as raised:
            repo.replace_all({".stardust/project-assets/另一个.png": row})

        assert ROW_CONTRACT_MARKER in str(raised.value)
    finally:
        store.close()


def test_primary_key_must_be_a_non_empty_string(tmp_path: Path) -> None:
    """异常：主键缺 / `None` / 空串 ⇒ 拒绝。

    ★ **引擎挡不住的那一格**（版本域有同样一格）：`anchor_rel_path TEXT PRIMARY KEY`
    在非 STRICT 表里允许 NULL，而 `CHECK (length(anchor_rel_path) > 0)`
    在 NULL 上求值为 NULL ⇒ CHECK 也算过。空串两条都能抓，**只有 NULL 会静默变成
    一行没有主键的数据**。
    """
    store = _open_store(tmp_path)
    try:
        repo = ProjectAnchorRepo(store)
        missing = {k: v for k, v in _anchor_row().items() if k != "anchorRelPath"}

        for bad_row in (missing, _anchor_row(anchorRelPath=None), _anchor_row(anchorRelPath="")):
            with pytest.raises(ValueError) as raised:
                repo.replace_all({"some-key": bad_row})
            assert ROW_CONTRACT_MARKER in str(raised.value)
    finally:
        store.close()


def test_link_mode_check_is_thrown_by_the_engine(tmp_path: Path) -> None:
    """异常：`link_mode` 不在 `('hardlink', 'copy')` 里 ⇒ **引擎抛 `sqlite3.IntegrityError`**。

    这一层不自造校验、也不翻译异常：引擎抓得到的交给引擎。
    改坏了怎么红：实现里把 `IntegrityError` 包成自家异常 ⇒ 这里红。
    """
    store = _open_store(tmp_path)
    try:
        repo = ProjectAnchorRepo(store)
        bad = _anchor_row(linkMode="symlink")

        with pytest.raises(sqlite3.IntegrityError):
            repo.replace_all({bad["anchorRelPath"]: bad})
    finally:
        store.close()


def test_duplicate_identity_rolls_the_whole_block_back(tmp_path: Path) -> None:
    """异常：同 `(asset_id, project_folder)` 的第二行 ⇒ 撞唯一索引，且**整块回滚**
    （前面那行也不许留下）。

    这条同时是"整块替换 = **一个事务**"的证据：坏行排在第二行时，第一行必须一起回滚。
    唯一性由引擎守（同身份只许留一行），本层不再查一遍。
    """
    store = _open_store(tmp_path)
    try:
        repo = ProjectAnchorRepo(store)
        good = _anchor_row(".stardust/project-assets/hero.png")
        collide = _anchor_row(".stardust/project-assets/hero-2.png")  # 同 asset + 同 folder

        with pytest.raises(sqlite3.IntegrityError):
            repo.replace_all({good["anchorRelPath"]: good, collide["anchorRelPath"]: collide})

        assert repo.rows() == {}
        # 事务必须有始有终：抛出去之后连接不许留在事务里
        assert store.in_transaction is False
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 同锁并发（S3 的并发行为）
# ---------------------------------------------------------------------------


def test_two_domains_written_concurrently_do_not_clobber_each_other(tmp_path: Path) -> None:
    """**S3 的并发行为**：两个线程同时写两个域，**互不覆盖**（D4：同一把 RLock）。

    与版本域那条是同一行为的两面（那边是版本域写、锚点域陪跑）——两面都留，
    因为"谁把谁清掉"取决于谁先拿到锁，只测一个方向看不出来。

    改坏了怎么红：去掉 `write_transaction()`（或各域自己开连接）⇒ 要么抛 sqlite3
    的并发错，要么最终读数少一个域，两种都红。
    """
    store = _open_store(tmp_path)
    try:
        _enroll_asset(store)
        anchors = ProjectAnchorRepo(store)
        versions = TextVersionRepo(store)
        iterations = 25
        start = threading.Barrier(2)
        final_anchor = _anchor_row(f".stardust/project-assets/hero-{iterations - 1}.png")
        final_version = _version_row(f"{_VERSION_ID}-{iterations - 1}")

        def write_anchors() -> None:
            start.wait()
            for index in range(iterations):
                row = _anchor_row(f".stardust/project-assets/hero-{index}.png")
                anchors.replace_all({row["anchorRelPath"]: row})

        def write_versions() -> None:
            start.wait()
            for index in range(iterations):
                row = _version_row(f"{_VERSION_ID}-{index}")
                versions.replace_all({row["id"]: row})

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(write_anchors), pool.submit(write_versions)]
            for future in futures:
                future.result()

        assert anchors.rows() == {final_anchor["anchorRelPath"]: final_anchor}
        assert versions.rows()[final_version["id"]]["id"] == final_version["id"]
    finally:
        store.close()


def test_a_reader_never_sees_a_half_replaced_block(tmp_path: Path) -> None:
    """**同锁的另一半（读）**：整块替换的 DELETE 与 INSERT 之间那张**空表**，
    别的线程一次都不许看见。

    为什么：整块替换是"先清空、再写满"，中间态是**空块**——读到它就等于读到
    "我的锚点全没了"；读口因此也进同一把锁。

    改坏了怎么红：把读口的锁去掉 ⇒ 观测集合里出现 0，红。
    """
    store = _open_store(tmp_path)
    try:
        repo = ProjectAnchorRepo(store)
        repo.replace_all({_ANCHOR_PATH: _anchor_row()})
        observations: list[int] = []
        start = threading.Barrier(2)

        def replace_repeatedly() -> None:
            start.wait()
            for index in range(40):
                row = _anchor_row(f".stardust/project-assets/hero-{index}.png")
                repo.replace_all({row["anchorRelPath"]: row})

        def read_repeatedly() -> None:
            start.wait()
            for _ in range(400):
                observations.append(len(repo.rows()))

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

    为什么这条不重复：跨包门禁把 `vault_store/` **整包豁免**在"开库点"之外
    （`_ALLOWED_CONNECT_PACKAGES`）——它守的是"包里那条连接别被外借"，
    抓不住"包内又多开一条"。这一条补上那半格。
    """
    source = Path(project_anchors_repo.__file__).read_text(encoding="utf-8")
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
