"""P5（＝S5）的公开契约：`Vault` 换实现之后，缝上的形状与并发语义保持不变。

本文件用四组判据约束 `Vault`：

- **公开面**：`PUBLIC_MEMBERS_36` 逐名枚举 **38** 个公开成员（34 个既有成员
  ＋ B 族三件补的 `clear_candidate_refs` / `merge_missing_with_candidate`
  ＋ U4 补的 `mutate_text_versions` / `mutate_project_asset_anchors`）。
  名字里的 `36` 与实际成员数 38 不一致；
  断言以 `len(PUBLIC_MEMBERS_36) == 38` 为准。
- **写口签名**：`WRITE_PORT_SIGNATURES` 固定 17 个写口的签名（含注解与默认值）。
- **私有名**：`_persist_index` / `_persist_row` / `_insert_row` / `_rows_by_id` /
  `_rows_by_path` 必须已删除；`_index_lock` / `_replace_row` 必须保留，且
  `_replace_row` 有真实调用方。
- **锁、读口与事务**：`Vault._index_lock` 就是 `VaultStore.write_lock`（读口与写口
  进同一把锁）；空表读口回 `{}` 而不是 `None`；`_replace_row` 在单个写事务里完成
  读-改-写；NOT NULL / UNIQUE / FK 之类约束交给 SQLite 引擎，不再手抛。

Why 要有这一份：换实现最容易悄悄走偏的地方不是"实现对不对"，而是**缝的形状变了**
（多一个公开成员、少一个、签名挪了一个默认值、读口开始回 `None`）。那些变化
单测仍然全绿，只有一张逐名的表能拦住。

D-02 的并发正确行为由文件末尾两条用例固定：两个线程并发保存文本版本、并发锚定
资产，末态都必须两行都在。判据的构造：在读完整块之后、写回之前放一个会超时的
`threading.Barrier`；串行化到达时，后到的线程要么不走公开读口（复合写口），要么
被锁挡到超时，`BrokenBarrierError` 被吞掉后它读到已含前一笔的整块 ⇒ 两行都在。
两种实现形状——复合写口与整段加锁——都成立。
"""

import inspect
import os
import sqlite3
import threading
import typing
from pathlib import Path
from typing import Any

import pytest

import canvas
import canvas.vault as vault_module
from canvas.vault import (
    VAULT_FILE_NAME,
    Vault,
    VaultSnapshot,
)

# 线程收尾的上界：卡住时 join 超时，随后以断言失败出现。
_JOIN_SECONDS = 10.0

# ── 公开面：逐名枚举 ────────────────────────────────────────────────

#: `Vault` 的**全部**公开成员（**38** = 34 ＋ B 族三件补的 2 个 ＋
#: U4 复合写口补的 2 个）。
#: ★ 多一个少一个都红——这是"只换实现、不换缝"的第一条。
#: ★ 名字里的 `36` 是早期的计数（名字保持不变，以免牵动外部引用）；
#: 断言以 `len(PUBLIC_MEMBERS_36) == 38` 为准（见 `test_公开面恰好那三十八个成员`）。
#: ★★ B 族三件：34 个之外**有意**加了两口，不是缝漂：
#: `clear_candidate_refs` 是候选合并流需要的公开口（唯一缺的那一条，
#: 调用点在候选合并流），`merge_missing_with_candidate` 是把
#: "删候选行 → 改绑 missing 行"罩成一个事务的复合口
#: ——没有它，两步之间进程退出会留下重复行的窗口。
#: ★★ U4 复合写口：再有意加两口：`mutate_text_versions` /
#: `mutate_project_asset_anchors` 把「读整块 → 回调就地改 → 写回整块」圈进**同一个**
#: `store.write_transaction()`（`vault.py` 的 `Vault._mutate_block`），避免跨口读改写
#: 丢更新（D-02）。两口不属那 17 个写口 ⇒ `WRITE_PORT_SIGNATURES` 仍 17 条、不动。
#: 两口的位置：`vault.py` 的 `mutate_text_versions` 与 `mutate_project_asset_anchors`。
PUBLIC_MEMBERS_36 = frozenset(
    {
        # 2 个 @property
        "workspace_dir",
        "index_path",
        # 17 个写口 ＋ B 族三件补的 2 个 ＋ U4 补的 2 个复合写口
        "enroll_asset",
        "create_text_asset",
        "mark_soft_deleted",
        "mark_missing",
        "mark_active",
        "rebind_to_orphan",
        "set_candidate",
        "clear_candidate",
        "clear_candidate_refs",
        "merge_missing_with_candidate",
        "update_fingerprint",
        "touch_modified",
        "insert_row_and_persist",
        "move_row_to_path",
        "delete_row_by_path",
        "commit_changes",
        "set_canvas_tags",
        "set_text_versions",
        "set_project_asset_anchors",
        "mutate_text_versions",
        "mutate_project_asset_anchors",
        # 其余 15（读口 / 三个读名册 / unique_path / snapshot…）
        "get",
        "get_by_path",
        "get_by_path_unfiltered",
        "list_all",
        "list_active",
        "list_missing",
        "list",
        "count_active",
        "find_hash_size_match",
        "rows_tagged_with",
        "canvas_tags",
        "text_versions",
        "project_asset_anchors",
        "snapshot",
        "unique_path",
    }
)

#: 17 个公开写口的**精确签名**（实现替换前后**必须一字不动**）。
#: ★ P-304 e1 的签名例外：`enroll_asset` 增**可选** `media_type`（默认 None，
#: 既有调用方零改动）——音频拼接的产物要显式声明为音频卡；这是唯一一处
#: 有意的签名变更，其余 16 条仍一字不动。
WRITE_PORT_SIGNATURES = (
    ("enroll_asset", "(self, abs_path: Any, *, name: Any = None, metadata: Mapping[str, Any] | None = None, media_type: Any = None) -> canvas.vault.EnrollOutcome"),
    ("create_text_asset", "(self, content: str, name: Any, *, metadata: Mapping[str, Any] | None = None) -> dict[str, typing.Any]"),
    ("mark_soft_deleted", "(self, posix_relative_path: Any, deleted_at_ms: int) -> bool"),
    ("mark_missing", "(self, asset_id: Any, now_ms_value: int) -> bool"),
    ("mark_active", "(self, asset_id: Any, fields: Mapping[str, Any], now_ms_value: int) -> bool"),
    ("rebind_to_orphan", "(self, asset_id: Any, fields: Mapping[str, Any], now_ms_value: int) -> bool"),
    ("set_candidate", "(self, missing_id: Any, candidate_id: Any, candidate_path: Any, now_ms_value: int) -> bool"),
    ("clear_candidate", "(self, missing_id: Any, now_ms_value: int) -> bool"),
    ("update_fingerprint", "(self, asset_id: Any, fields: Mapping[str, Any], now_ms_value: int) -> bool"),
    ("touch_modified", "(self, asset_id: Any, size: Any, mtime_ms_value: Any) -> bool"),
    ("insert_row_and_persist", "(self, asset: dict[str, typing.Any]) -> bool"),
    ("move_row_to_path", "(self, old_rel_path: str, new_rel_path: str) -> canvas.vault.RowMoveOutcome"),
    ("delete_row_by_path", "(self, rel_path: str) -> bool"),
    ("commit_changes", "(self, rows: Sequence[Mapping[str, Any]], canvas_tags: Any) -> None"),
    ("set_canvas_tags", "(self, registry: Any) -> None"),
    ("set_text_versions", "(self, rows: Any) -> None"),
    ("set_project_asset_anchors", "(self, rows: Any) -> None"),
)

#: 换实现后必须删除的五个私有名（只属于按 JSON 文件写索引的做法）。
RETIRED_PRIVATE_NAMES = (
    "_persist_index",
    "_persist_row",
    "_insert_row",
    "_rows_by_id",
    "_rows_by_path",
)

#: 换实现后**保留**的两个私有名（`_index_lock` 名字与语义都不变；`_replace_row` 改成库内读-改-写）。
KEPT_PRIVATE_NAMES = ("_index_lock", "_replace_row")


def _vault(tmp_path: Path, **kwargs: Any) -> Vault:
    kwargs.setdefault("sleep", lambda _seconds: None)
    return Vault(tmp_path, **kwargs)


def _expected_signature(text: str) -> inspect.Signature:
    """把契约表里的签名文本求值成 `Signature` 对象，供逐项比较。

    Why 不直接比 `str(inspect.signature(...))`：`from __future__ import annotations`
    （W1）让注解以字符串保存；`eval_str=True` 求值后，不同 Python 版本把
    `X | None` 显示成 `Optional[X]` 或 `X | None`。字符串比法会因此假红，而参数名、
    kind、默认值与注解对象本身仍应逐项相等——所以比较求值后的 `Signature`。
    """
    namespace: dict[str, Any] = {
        **vars(vault_module),
        "canvas": canvas,
        "typing": typing,
    }
    exec(f"def __contract_probe{text}:\n    pass", namespace)
    return inspect.signature(namespace["__contract_probe"], eval_str=True)


def test_公开面恰好那三十八个成员() -> None:
    """38 个公开成员**逐名**相等（多一个少一个都红）；成员构成见 `PUBLIC_MEMBERS_36` 的注。"""
    found = {
        name
        for name in dir(Vault)
        if not name.startswith("_") and not name.startswith("__")
    }
    assert found == set(PUBLIC_MEMBERS_36), (
        "Vault 的公开面变了\n"
        f"  多出来的：{sorted(found - PUBLIC_MEMBERS_36)}\n"
        f"  少掉的：{sorted(PUBLIC_MEMBERS_36 - found)}"
    )
    assert len(PUBLIC_MEMBERS_36) == 38  # 表自己不许被写小（防"两边都空所以相等"）

    properties = {
        name
        for name, member in vars(Vault).items()
        if isinstance(member, property) and not name.startswith("_")
    }
    assert properties == {"workspace_dir", "index_path"}


def test_十七个公开写口的签名逐字不变() -> None:
    """17 个写口的签名（含注解与默认值）**一字不动**。

    ★ 唯一例外（P-304 e1）：`enroll_asset` 增可选 `media_type`，
    已写进 `WRITE_PORT_SIGNATURES` 并注明；其余 16 条仍必须一字不动。

    `from __future__ import annotations`（W1）让注解以字符串保存；这里用
    `eval_str=True` 求值后比较 `Signature` 对象，既避开不同 Python 版本对
    `Optional` 的显示形式不同，又保留参数名、kind、默认值与注解对象的逐项比对
    （漂移照样红）。
    """
    assert len(WRITE_PORT_SIGNATURES) == 17
    mismatches = []
    for name, expected in WRITE_PORT_SIGNATURES:
        actual = inspect.signature(getattr(Vault, name), eval_str=True)
        wanted = _expected_signature(expected)
        if actual != wanted:
            mismatches.append(f"{name}: {actual} != {wanted}")
    assert mismatches == [], "写口签名漂了：\n" + "\n".join(mismatches)


def test_五个退休私有名真的退休了() -> None:
    """`_persist_index` / `_persist_row` / `_insert_row` / `_rows_by_id` / `_rows_by_path`
    都不在了——库存储不再需要这几条按文件写索引的私有路径。"""
    for name in RETIRED_PRIVATE_NAMES:
        assert not hasattr(Vault, name), f"{name} 还在——对应层是换底要拿掉的东西"


def test_保留的两个私有名还在_且是真语义(tmp_path: Path) -> None:
    """`_index_lock` 与 `_replace_row` 保留；后者**有真调用方**。

    ⚠️ `_index_lock` 是**实例属性**（构造期绑上 store 那把锁）⇒ 判据落在实例上，
    不在类上。
    """
    vault = _vault(tmp_path)
    assert hasattr(vault, "_index_lock"), "_index_lock 不该被删（设计 §7.1 的拍板）"
    assert hasattr(Vault, "_replace_row"), "_replace_row 不该被删（设计 §7.1 的拍板）"

    # `_replace_row` 不是为测试留的空壳：它被 `_reenroll`（元数据合并）调。
    source = inspect.getsource(Vault._reenroll)
    assert "_replace_row" in source, "_replace_row 没有调用方了——那就是空壳"


def test_索引锁就是_store_那把写锁(tmp_path: Path) -> None:
    """读口与写口进的是**同一把**锁：`Vault._index_lock` 即
    `VaultStore.write_lock`，**不是第二把**。"""
    vault = _vault(tmp_path)
    assert vault._index_lock is vault._store.write_lock  # noqa: SLF001


def test_index_path_指向库_vault_json_常量还在(tmp_path: Path) -> None:
    """`index_path` 内部读库，但 `VAULT_FILE_NAME` 常量必须留着：**P6 的迁移器**
    拿它当迁移源名（`vault_store/migrate.py` 的 `JSON_CATALOG_FILENAME`）。
    忽略集里那两条 glob 与 import 它的代码已一起退休（P7＝S7；`#35`）。"""
    vault = _vault(tmp_path)
    index_path = Path(vault.index_path)
    assert index_path.name == "index.sqlite"
    assert index_path.parent.name == ".stardust"
    assert VAULT_FILE_NAME == "vault.json"


# ── 读口的返回值约定：空表回 `{}`、名册回 `None` ──────────────────────


def test_空表的版本块与锚点块回空对象_名册回_None(tmp_path: Path) -> None:
    """一张空表分不开"键不存在"与"键是空对象" ⇒ 版本块与锚点块一律回 `{}`。

    ⚠️ 这一条**是接口约定**，不是实现细节：两个消费者（`text_versions._load_rows`
    / `project_assets.load_anchor_rows`）本来就把 `{}` 与"键不存在"归一，所以
    判据不变。
    名册那一格**不受影响**：它是 `workspace_meta` 里的一行，`None` 与"空对象"在
    库这一层**分得开**（行不在 vs 值就是 `{}`）。
    """
    vault = _vault(tmp_path)
    assert vault.text_versions() == {}
    assert vault.project_asset_anchors() == {}
    assert vault.canvas_tags() is None

    vault.set_canvas_tags({})
    assert vault.canvas_tags() == {}  # 建过、值就是空对象——与"没建过"分得开


def test_换一个实例读得回来_同一条库(tmp_path: Path) -> None:
    """"重启仍在"这件事落在**同一份库文件**上：换一个实例读得回来，不依赖进程内缓存。"""
    first = _vault(tmp_path)
    row = first.create_text_asset("正文", "笔记", metadata={"prompt": "p"})
    first.set_canvas_tags({"version": 2, "revision": 1, "orderMode": "default", "tags": []})

    second = _vault(tmp_path)
    assert second.get(row["id"])["metadata"] == {"prompt": "p"}
    assert second.get_by_path("笔记.md")["id"] == row["id"]
    assert second.canvas_tags()["revision"] == 1


# ── 并发：整块替换的中间态读不到（读口也进同一把锁）───────────────────


def test_整块替换期间读口读不到空块(tmp_path: Path) -> None:
    """`set_text_versions` 的中间态是**空块**（先 DELETE 再逐行 INSERT）；
    连接**单连接共享**（`check_same_thread=False`）⇒ 读口不加锁就会读到它。

    P3 在 `TextVersionRepo` 那一层钉过同一格：摘掉读口的 `write_lock`
    ⇒ `test_vault_store_text_versions_repo.py::test_a_reader_never_sees_a_half_replaced_block`
    当场红（观测集合 `{0, 1}`）；那一条证明的是"锁**必须**在"。
    这一条钉的是**接线**：`Vault.text_versions()` 确实走那条读口
    （不是另开一条路读到半截），50 轮替换里观测集合只许有 `{40}`。

    ⚠️ 这一条的覆盖面到此为止：`Vault` 这一层绕不开
    `TextVersionRepo.rows()` 里那把锁（锁在子仓库内部，不在 `Vault` 上），所以
    它证明的是"接线正确 + 行为不半截"，不是"锁是这一层加的"。
    """
    vault = _vault(tmp_path)
    rows = {
        f"v{index}": {
            "id": f"v{index}",
            "assetId": "asset-1",
            "seq": index + 1,
            "contentHash": "a" * 64,
            "contentBytes": 1,
            "storedBytes": 1,
            "codec": "zstd",
            "createdAt": 0,
        }
        for index in range(40)
    }
    # 版本行的 assetId 带外键（ON DELETE CASCADE）⇒ 先摆一行资产。
    assert vault.insert_row_and_persist(
        {
            "id": "asset-1",
            "path": "doc.md",
            "type": "text",
            "name": "doc.md",
            "time": "2026-01-01T00:00:00.000Z",
            "fileSize": 0,
            "metadata": {},
        }
    )
    vault.set_text_versions(rows)

    observed: list[int] = []
    stop = threading.Event()

    def reader() -> None:
        while not stop.is_set():
            observed.append(len(vault.text_versions()))

    thread = threading.Thread(target=reader, name="reader")
    thread.start()
    try:
        for _round in range(50):
            vault.set_text_versions(rows)
    finally:
        stop.set()
        thread.join(timeout=10.0)

    assert not thread.is_alive(), "读线程没收尾"
    assert observed, "读线程一次都没读到——这条用例没咬到东西"
    # 观测集合 = 非空只可能是 40（整块）；**0 那一格就是空块**，一次都不许出现。
    assert set(observed) == {40}, f"读到了半截块：{sorted(set(observed))}"


# ── `_replace_row` 的语义：一个写事务里读-改-写，不是空壳 ────────────


def test_replace_row_一个写事务里读改写_行不存在回假(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    row = vault.create_text_asset("正文", "笔记")

    assert vault._replace_row("没有这个 id", {"metadata": {"x": 1}}) is False  # noqa: SLF001
    assert vault._replace_row(row["id"], {"metadata": {"x": 1}}) is True  # noqa: SLF001
    assert vault.get(row["id"])["metadata"] == {"x": 1}
    # 别的格子不变：读-改-写的"读"取的是库里那一行（不是调用方递进来的半截行）。
    assert vault.get(row["id"])["path"] == "笔记.md"


def test_replace_row_改身份由_commit_changes_拒_不是引擎抛(tmp_path: Path) -> None:
    """**"行不在册 / 改身份"仍然不变**（`ValueError`），
    而 `path` 之类的**约束**由 SQLite 引擎抛（`IntegrityError`）——两者别混。"""
    vault = _vault(tmp_path)
    row = vault.create_text_asset("正文", "笔记")

    with pytest.raises(ValueError, match="updates content only"):
        vault._replace_row(row["id"], {"path": "换了个名字.md"})  # noqa: SLF001

    assert vault.get(row["id"])["path"] == "笔记.md"


def test_replace_row_撞约束让引擎抛(tmp_path: Path) -> None:
    """`created_at` 的空值由 SQLite 引擎拦下（`IntegrityError`），不是手抛。

    ★ 只接 `sqlite3.IntegrityError`：若写成
    `pytest.raises((sqlite3.IntegrityError, ValueError))`，手抛的 `ValueError`
    也会被放行，与这条用例的名字和"约束归引擎"的方向相反（**改坏了也不会红**）。
    这里只接 `sqlite3.IntegrityError`，并断言"NOT NULL"在消息里（引擎抛的那一句）。

    可达路径：`created_at` 是 `INTEGER NOT NULL`，而 `_replace_row` 的"写"走
    `commit_changes` 的整行替换 ⇒ 一个空时刻由引擎拦下。
    （`path` 那一格走的是**另一条**约定——身份变更由 `commit_changes` 抛 `ValueError`，
    见上一条用例；撞 UNIQUE 由 `mark_active` 那条路可达，见
    `test_vault_reconcile_fields.py` 的"撞路径"用例。）
    """
    vault = _vault(tmp_path)
    row = vault.create_text_asset("正文", "笔记")

    with pytest.raises(sqlite3.IntegrityError) as caught:
        vault._replace_row(row["id"], {"created_at": None, "time": None})  # noqa: SLF001

    assert "NOT NULL" in str(caught.value)
    # 事务回滚：那一行一个格子没动（读回来的还是先前那一刻）。
    assert vault.get(row["id"])["time"] == row["time"]
    assert vault.get(row["id"])["path"] == "笔记.md"


def test_空串或非字符串的_path_当场拒_None_仍归引擎(tmp_path: Path) -> None:
    """★ 行的 `path` 必须是**非空字符串**（`None` 除外）。

    Why：`_replace_row` 明确拒绝 `""` 与非字符串；而交给 SQLite 引擎的那一格，
    引擎只拦 `NULL`（`path TEXT NOT NULL`）⇒ **空串会静默落库**。也就是说，
    "`path` 为空 ⇒ NOT NULL"这条约束**只对 `None` 成立**。

    两半都要：
    - **空串 / 非字符串 ⇒ `ValueError`**（"不是身份的行"不进库）；
    - **`None` ⇒ SQLite 引擎的 `sqlite3.IntegrityError`**（NOT NULL 约束）。
    """
    vault = _vault(tmp_path)
    row = {
        "id": "row-1",
        "path": "a.md",
        "type": "text",
        "name": "a.md",
        "time": "2026-01-01T00:00:00.000Z",
        "fileSize": 0,
        "metadata": {},
    }

    for bad_path in ("", 42):
        with pytest.raises(ValueError, match="non-empty string"):
            vault.insert_row_and_persist({**row, "path": bad_path})

    created = vault.create_text_asset("正文", "笔记")
    fields = {"path": "", "size": 1, "mtimeMs": 1, "devId": 1, "inode": 1}
    with pytest.raises(ValueError, match="non-empty string"):
        vault.mark_active(created["id"], fields, 0)
    with pytest.raises(ValueError, match="non-empty string"):
        vault.rebind_to_orphan(created["id"], fields, 0)
    with pytest.raises(ValueError, match="non-empty string"):
        vault.move_row_to_path("笔记.md", "")
    with pytest.raises(ValueError, match="non-empty string"):
        vault._replace_row(created["id"], {"path": ""})  # noqa: SLF001

    # `None` 那一格**一个字没变**：它仍归 SQLite 引擎（NOT NULL 约束）。
    with pytest.raises(sqlite3.IntegrityError, match="NOT NULL"):
        vault.insert_row_and_persist({**row, "path": None})

    # 上面每一笔都失败了 ⇒ 库里那一行一个格子没动，也没有多出行来。
    assert vault.get(created["id"])["path"] == "笔记.md"
    assert len(vault.list()) == 1


# ── 跨两口的"读-改-写"由复合写口串行化 ────────────────────────────────
#
# 跨口的"走公开读口 + 公开写口"会让并发的读-改-写互相覆盖，末态只剩一行。
# U4 给 `Vault` 补了复合写口 `mutate_text_versions` /
# `mutate_project_asset_anchors`（读 → 改 → 写回整段在同一写事务），写者不再走
# 那一对公开口；正向断言见 `test_vault_cross_port_lost_update.py`。


def test_快照类型没换(tmp_path: Path) -> None:
    """`snapshot()` 仍回 `VaultSnapshot`（两张表同一行是**同一个对象**）。"""
    vault = _vault(tmp_path)
    row = vault.create_text_asset("正文", "笔记")
    snapshot = vault.snapshot()

    assert isinstance(snapshot, VaultSnapshot)
    assert snapshot.by_id[row["id"]] is snapshot.by_path["笔记.md"]


# ══════════════════════════════════════════════════════════════════════
# D-02 的**并发正确行为**：两个写者并发时两笔都要留下
#
# 上节的跨口用例断言"串行化之后不再丢"，本组是它的**正向对偶**：断言"两笔都在"。
#
# 为什么写调用点级、而不是块级：真正会因实现变化的是**调用点**
# （`TextVersion.save` / `project_assets.anchor_ledgered`）。本组两条用例
# 分别约束这两个调用点：修哪一处，哪一条转绿，一一对应。
#
# 判据的构造：在"读完整块之后、写回之前"安一个**会超时的栅栏**。
#   - 未串行化：两条线程都读、都过栅栏、各自整块写回 ⇒ 后写者盖掉先写者 ⇒ 只剩一行；
#   - 已串行化（复合写口或整段加锁）：第二条线程要么根本不走公开读口（复合写口），
#     要么在读口前就被锁挡住；栅栏超时抛 `BrokenBarrierError`，被**吞掉后继续**
#     ⇒ 第二条读到已经包含第一条的块 ⇒ 两行都在。
#   ⇒ 这个形状对"复合写口"与"整段加锁"两种实现都成立（超时就是为后者留的）。
# ══════════════════════════════════════════════════════════════════════

#: 栅栏超时（5s）：两条线程正常会毫秒级同时到达；串行化之后第二条被挡在锁外，
#: 会等到超时（`BrokenBarrierError` 被吞掉）。
_RMW_BARRIER_TIMEOUT_SECONDS = 5.0

#: 两个文本版本用例的资产：版本行的 assetId 带外键（ON DELETE CASCADE），
#: 先摆资产行；文件本身也要在盘上（`save` 会快照当前内容）。
_TEXT_VERSION_ASSETS = {"asset-a": "a.md", "asset-b": "b.md"}


def _seed_text_version_assets(vault: Vault, workspace: Path) -> None:
    for asset_id, name in _TEXT_VERSION_ASSETS.items():
        content = f"正文-{asset_id}"
        (workspace / name).write_text(content, encoding="utf-8")
        assert vault.insert_row_and_persist(
            {
                "id": asset_id,
                "path": name,
                "type": "text",
                "name": name,
                "time": "2026-01-01T00:00:00.000Z",
                "fileSize": len(content.encode("utf-8")),
                "metadata": {},
            }
        )


def test_并发保存两个文本版本_两行都留下(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """两个线程各 `save` 一个不同资产的版本 ⇒ **两行都在**（D-06b 的缺陷是不串行化时只剩一行）。

    ★ 让这条绿的条件：`TextVersion.save` 里
    `_load_rows(self._vault)` → `self._vault.set_text_versions(rows)` 这一段
    整段进入同一临界区。两种实现形状都算：
      ① `Vault` 给一个复合写口（原子地"读整块 → 加一行 → 写回"），`save` 切过去；
      ② 调用点把这段包进同一把跨线程锁。
    只对该调用点加锁即可让本条绿；`update` / `remove` / `ensure_baseline_version`
    是同一缺陷的其他调用点，本条不替它们背书（各自应另有对应用例）。

    ★ 栅栏位置：`_next_seq(rows, asset_id)` 在 `_load_rows` **之后**、写回**之前**。
    替身先等栅栏再算 seq ⇒ 两条线程都拿"写之前"的块。串行化后第二条被锁挡住，
    等满 `_RMW_BARRIER_TIMEOUT_SECONDS` 抛 `BrokenBarrierError`，吞掉继续
    （那就等价于"串行化到达"），因此本形状不会因加锁而假红。
    """
    from canvas.text_versions import TextVersion

    vault = _vault(tmp_path)
    _seed_text_version_assets(vault, tmp_path)
    service = TextVersion(vault, tmp_path)

    barrier = threading.Barrier(2, timeout=_RMW_BARRIER_TIMEOUT_SECONDS)
    real_next_seq = service._next_seq  # noqa: SLF001 — 观测口（读之后、写之前）

    def synchronized_next_seq(rows: dict[str, dict[str, Any]], asset_id: str) -> int:
        try:
            barrier.wait()
        except threading.BrokenBarrierError:
            # 串行化后的合法形状：第二条被挡在临界区外，栅栏等超时了。
            pass
        return real_next_seq(rows, asset_id)

    monkeypatch.setattr(service, "_next_seq", synchronized_next_seq)
    errors: list[BaseException] = []

    def save(asset_id: str) -> None:
        try:
            service.save({"assetId": asset_id})
        except BaseException as error:  # noqa: BLE001 — 线程里的异常要带回主线程
            errors.append(error)

    threads = [
        threading.Thread(target=save, args=(asset_id,), name=f"save-{asset_id}")
        for asset_id in _TEXT_VERSION_ASSETS
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=_JOIN_SECONDS)

    stored = vault.text_versions()
    stored_asset_ids = sorted(str(row.get("assetId")) for row in stored.values())
    # 先断线程、再断末态：线程若抛了，末态的读数不可信（同文件既有两条的形状）。
    assert errors == [], f"线程异常：{errors}"
    assert stored_asset_ids == ["asset-a", "asset-b"], (
        f"末态只有 {stored_asset_ids}——两笔并发 save 丢了一行；"
        "D-06b 的复合写口/临界区出现回归"
    )


def test_并发锚定两个资产_两条账本行都留下(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """两个线程并发 `anchor_ledgered` ⇒ **两条账本行都在**（D-02 锚定半边）。

    ★ 串行化形状：`project_assets.anchor_ledgered` 把
    `load_anchor_rows` → `upsert_anchor` → `save_anchor_rows` 整段圈进
    `Vault._index_lock`（即账本读写口共用的 `VaultStore.write_lock`）。第二条
    线程在读口前就被锁挡住；栅栏超时被吞掉后它读到已含第一条的块 ⇒ 两条都在。
    """
    from canvas import project_assets as pa

    workspace = tmp_path / "ws"
    workspace.mkdir()
    vault = _vault(workspace)
    sources = {
        "asset-a": workspace / "a.png",
        "asset-b": workspace / "b.png",
    }
    for path in sources.values():
        path.write_bytes(b"hello")

    real_read = vault.project_asset_anchors
    barrier = threading.Barrier(2, timeout=_RMW_BARRIER_TIMEOUT_SECONDS)

    def reading_with_barrier() -> Any:
        rows = real_read()
        try:
            barrier.wait()
        except threading.BrokenBarrierError:
            # 串行化后的合法形状：第二条被挡在临界区外，栅栏等超时了。
            pass
        return rows

    monkeypatch.setattr(vault, "project_asset_anchors", reading_with_barrier)
    errors: list[BaseException] = []

    def anchor(asset_id: str) -> None:
        try:
            path = sources[asset_id]
            pa.anchor_ledgered(
                str(path),
                os.stat(str(path)),
                asset_id,
                "proj",
                str(workspace),
                vault,
            )
        except BaseException as error:  # noqa: BLE001 — 线程里的异常要带回主线程
            errors.append(error)

    threads = [
        threading.Thread(target=anchor, args=(asset_id,), name=f"anchor-{asset_id}")
        for asset_id in sources
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=_JOIN_SECONDS)

    stored = real_read()
    stored_asset_ids = sorted(str(row.get("assetId")) for row in stored.values())
    # 先断线程、再断末态（同文件既有两条的形状）。
    assert errors == [], f"线程异常：{errors}"
    assert stored_asset_ids == ["asset-a", "asset-b"], (
        f"末态只有 {stored_asset_ids}——两笔并发锚定丢了一条账本行；"
        "D-02 的锚定锁收口回退了（`anchor_ledgered` 的读改写不再整段进账本锁）"
    )
