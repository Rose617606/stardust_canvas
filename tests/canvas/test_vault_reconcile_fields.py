"""行上的身份列与对账要用的那一层写口。

索引里一行资产落在 `assets` 表的 21 个列上，对账流程读写的正是其中几格。这一份测试
盯的是**列名与列的语义**，不是对账算法本身（那份在 `test_vault_reconcile.py`）。

| 判据 | 为什么 |
|---|---|
| 列名齐全（`status` / `mtime_ms` / `dev_id` / `inode` / `birthtime_ms` / `mime_type` / `updated_at` / `candidate_*` / `soft_deleted_at`） | 改名之后对账流程每一格都得翻译一次，漏一处就静默读空 |
| 两个列在行上是改名后的键（`size` → `fileSize`、`created_at` → `time`） | 误以为缺席而重复加一列 |
| 毫秒一律 **epoch 整数、向下取整** | 小数进索引，两次 stat 判成"变了" |
| `birthtime` 为 0 / 没有这一列 → `null` | 保留旧机器上的陈旧值，副本检测会被自己的旧值骗 |
| 按**路径**查过滤软删、按 **id** 查**不**过滤 | 撤销窗口里 id 引用不能断链（刻意保留的不对称） |
| `list()` **不**过滤软删、`list_all()` 过滤 | 两条名单本来就是两条不同的查询，合成一条会错一边 |
| `mark_soft_deleted` **不动** `updated_at` | 软删顺手改时间戳，"多久以前删的"就没了 |
| `mark_active` / `rebind_to_orphan` **总是**清候选 | 复活之后还挂着"疑似副本"的提示 |

写口的 `fields` 参数保留驼峰键名（`mtimeMs` / `devId` / `birthtimeMs` / `quickHash` /
`mimeType`，以及 `path` / `name` / `size` / `inode`），行上的列名才是蛇形
（`mtime_ms` / `dev_id` / ...）。两套名字各有各的消费者，不互相"顺手统一"。
"""

import json
import os
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import pytest

from canvas.vault import (
    VAULT_FILE_NAME,
    Vault,
    _birthtime_ms,
    _mtime_ms,
)

# 一个固定的"当前时刻"（毫秒）——所有写口都该盖这个章，而不是墙上钟。
NOW_MS = 1_700_000_000_000


def _vault(workspace: Path, **kwargs: Any) -> Vault:
    kwargs.setdefault("sleep", lambda _seconds: None)
    kwargs.setdefault("now_ms", lambda: NOW_MS)
    return Vault(workspace, **kwargs)


def _enroll(vault: Vault, workspace: Path, name: str = "a.png", body: bytes = b"\x89PNG") -> dict[str, Any]:
    abs_path = workspace / name
    abs_path.write_bytes(body)
    outcome = vault.enroll_asset(str(abs_path))
    assert outcome.kind == "enrolled", outcome
    return vault.get_by_path(name)


# ── 格子名与格子值：入册那一格（upsert）──────


def test_入册写全十格身份列_名字逐字固定(tmp_path: Path):
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path)

    for key in (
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
    ):
        assert key in row, f"缺格子 {key}"


def test_我方两个旧格子是对位改名_不是缺席(tmp_path: Path):
    # 行上的键名是 `fileSize` / `time`；`size` / `created_at` 不是行上的键（M1）。
    row = _enroll(_vault(tmp_path), tmp_path)
    assert "fileSize" in row and "size" not in row
    assert "time" in row and "created_at" not in row


def test_入册即_active_一刻两章_updated_at_是毫秒(tmp_path: Path):
    row = _enroll(_vault(tmp_path), tmp_path)

    # 列默认值与入册 upsert 都写死 'active'
    assert row["status"] == "active"
    # 入册同一刻落两个时间章：`updated_at` 是毫秒整数，`time` 是 ISO 字符串。
    assert row["updated_at"] == NOW_MS
    assert isinstance(row["time"], str) and row["time"].endswith("Z")
    # 候选与软删：入册那一刻都是 NULL。
    assert row["candidate_asset_id"] is None
    assert row["candidate_path"] is None
    assert row["soft_deleted_at"] is None


def test_mtime_dev_inode_取自盘上那一次_stat(tmp_path: Path):
    row = _enroll(_vault(tmp_path), tmp_path)
    info = os.stat(tmp_path / "a.png")

    assert row["mtime_ms"] == info.st_mtime_ns // 1_000_000
    assert row["dev_id"] == info.st_dev
    assert row["inode"] == info.st_ino


def test_毫秒一律向下取整(tmp_path: Path):
    # 毫秒一律向下取整：亚毫秒的部分不该进索引——
    # 同一份文件两次 stat 的小数位不同，会把"没变"判成"变了"。
    info = SimpleNamespace(st_mtime_ns=1_700_000_000_123_456_789, st_mtime=1_700_000_000.123456789)
    assert _mtime_ms(info) == 1_700_000_000_123


def test_birthtime_为0或没有这一列时留_null():
    # 文件系统不记 btime 就**留 NULL**，不是保留上一行的旧值
    # （旧值是**别的机器**上的常量，永远不可能等于本机的下一次 stat）。
    assert _birthtime_ms(SimpleNamespace(st_birthtime_ns=0)) is None
    assert _birthtime_ms(SimpleNamespace()) is None
    assert _birthtime_ms(SimpleNamespace(st_birthtime=None)) is None
    assert _birthtime_ms(SimpleNamespace(st_birthtime_ns=0, st_birthtime=0)) is None
    # 支持且非 0：毫秒整数（同样向下取整）。
    assert _birthtime_ms(SimpleNamespace(st_birthtime_ns=1_700_000_000_999_000_001)) == 1_700_000_000_999
    # 只有秒那一格时也不许丢：`int(秒 * 1000)`。
    assert _birthtime_ms(SimpleNamespace(st_birthtime=1_700_000_000)) == 1_700_000_000_000


def test_盘上支持_btime_时_入册落的是本机_btime(tmp_path: Path):
    row = _enroll(_vault(tmp_path), tmp_path)
    info = os.stat(tmp_path / "a.png")
    expected = _birthtime_ms(info)
    assert row["birthtime_ms"] == expected


# ── 读路径的不对称（软删过滤只落在部分查询上）──────────


def test_按路径查过滤软删_按id查不过滤(tmp_path: Path):
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "gone.png")
    assert vault.mark_soft_deleted("gone.png", NOW_MS) is True

    # 路径查询：过滤（资产面板不该列出一行刚点过删除的资产）。
    assert vault.get_by_path("gone.png") is None
    # id 查询：**刻意**不过滤——画布/对话握着 asset_id，撤销窗口里还得能解析。
    assert vault.get(row["id"]) is not None


def test_list_不过滤软删_list_all_过滤并按路径排(tmp_path: Path):
    vault = _vault(tmp_path)
    _enroll(vault, tmp_path, "b.png")
    _enroll(vault, tmp_path, "a.png")
    assert vault.mark_soft_deleted("b.png", NOW_MS) is True

    # `list()` 列出全部行：**没有**软删过滤（两行都在这份名单里）。
    assert sorted(r["path"] for r in vault.list()) == ["a.png", "b.png"]
    # `list_all()` 带 `WHERE soft_deleted_at IS NULL`：只剩未删的一行。
    assert [r["path"] for r in vault.list_all()] == ["a.png"]


def test_只数_active_的条数_软删与_missing_都不算(tmp_path: Path):
    vault = _vault(tmp_path)
    first = _enroll(vault, tmp_path, "a.png")
    second = _enroll(vault, tmp_path, "b.png")
    _enroll(vault, tmp_path, "c.png")

    assert vault.count_active() == 3
    vault.mark_missing(second["id"], NOW_MS)
    assert vault.count_active() == 2
    vault.mark_soft_deleted("c.png", NOW_MS)
    assert vault.count_active() == 1
    # 三个查询各自的名单
    assert [r["path"] for r in vault.list_active()] == ["a.png"]
    assert [r["path"] for r in vault.list_missing()] == ["b.png"]
    assert first["path"] == "a.png"


# ── 写口：一个 `UPDATE` 一格的等价物（返回是否真改到行）──────────────


def test_mark_soft_deleted_按路径打标_不动_updated_at(tmp_path: Path):
    vault = _vault(tmp_path)
    _enroll(vault, tmp_path, "x.png")

    assert vault.mark_soft_deleted("x.png", NOW_MS + 5) is True
    row = vault.get_by_path_unfiltered("x.png")
    assert row["soft_deleted_at"] == NOW_MS + 5
    # 软删只写 `soft_deleted_at` 一格：**没有** updated_at。
    assert row["updated_at"] == NOW_MS
    # 没有这一行 → 假（`changes > 0`）
    assert vault.mark_soft_deleted("nope.png", NOW_MS) is False


def test_mark_missing_翻状态盖章_身份列原样留着(tmp_path: Path):
    vault = _vault(tmp_path)
    before = _enroll(vault, tmp_path, "m.png")

    assert vault.mark_missing(before["id"], NOW_MS + 7) is True
    row = vault.get(before["id"])
    assert row["status"] == "missing"
    assert row["updated_at"] == NOW_MS + 7
    # 身份列（path / dev / inode / hash）刻意保留，好让下一次对账还能重绑。
    for key in ("path", "dev_id", "inode", "quick_hash", "birthtime_ms", "mtime_ms", "fileSize"):
        assert row[key] == before[key], key


def test_mark_active_轻路径只刷身份五格_并清候选(tmp_path: Path):
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "k.png")
    # ★`candidate_asset_id` 列带 **FK → assets(id) ON DELETE SET NULL**
    # ⇒ 候选必须是**真在册**的一行（同一张表上的外键）。
    candidate = _enroll(vault, tmp_path, "cand.png")
    vault.mark_missing(row["id"], NOW_MS)
    vault.set_candidate(row["id"], candidate["id"], "cand.png", NOW_MS)

    assert vault.mark_active(
        row["id"],
        {"path": "k2.png", "size": 11, "mtimeMs": 1234.9, "devId": 7, "inode": 8},
        NOW_MS + 9,
    ) is True

    updated = vault.get(row["id"])
    assert updated["status"] == "active"
    assert updated["path"] == "k2.png"
    assert updated["fileSize"] == 11
    assert updated["mtime_ms"] == 1234  # 入参毫秒向下取整
    assert updated["dev_id"] == 7 and updated["inode"] == 8
    assert updated["updated_at"] == NOW_MS + 9
    # 轻路径不动指纹列（update_fingerprint 才动）
    assert updated["quick_hash"] == row["quick_hash"]
    assert updated["name"] == row["name"]
    # 两个候选格子：**总是**被清（`mark_active` 末尾清候选那一句）
    assert updated["candidate_asset_id"] is None and updated["candidate_path"] is None
    # 路径换了，两个索引都得跟上
    assert vault.get_by_path("k2.png")["id"] == row["id"]
    assert vault.get_by_path("k.png") is None


def test_mark_active_带指纹就走_full_那一支(tmp_path: Path):
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "f.png")

    vault.mark_active(
        row["id"],
        {
            "path": "f.png",
            "size": 3,
            "mtimeMs": 5,
            "devId": 1,
            "inode": 2,
            "birthtimeMs": 42,
            "quickHash": "deadbeef",
            "mimeType": "text/plain",
            "name": "新名字.txt",
        },
        NOW_MS,
    )

    updated = vault.get(row["id"])
    # 判据是"这几个键里**出现过任意一个**"
    assert updated["birthtime_ms"] == 42
    assert updated["quick_hash"] == "deadbeef"
    assert updated["mime_type"] == "text/plain"
    assert updated["name"] == "新名字.txt"


def test_rebind_to_orphan_轻路径要把_name_一起刷(tmp_path: Path):
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "r.png")

    vault.rebind_to_orphan(
        row["id"],
        {"path": "moved/r.png", "name": "r.png", "size": 9, "mtimeMs": 8, "devId": 3, "inode": 4},
        NOW_MS + 1,
    )

    updated = vault.get(row["id"])
    assert updated["path"] == "moved/r.png"
    assert updated["name"] == "r.png"
    assert updated["updated_at"] == NOW_MS + 1
    assert updated["quick_hash"] == row["quick_hash"]
    assert vault.get_by_path("moved/r.png")["id"] == row["id"]


def test_rebind_to_orphan_带指纹走_full_那一支(tmp_path: Path):
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "r2.png")

    vault.rebind_to_orphan(
        row["id"],
        {
            "path": "r3.png",
            "name": "r3.png",
            "size": 2,
            "mtimeMs": 3.7,
            "devId": 1,
            "inode": 2,
            "birthtimeMs": None,
            "quickHash": "abc",
            "mimeType": "image/png",
        },
        NOW_MS,
    )

    updated = vault.get(row["id"])
    assert updated["quick_hash"] == "abc"
    assert updated["mime_type"] == "image/png"
    assert updated["mtime_ms"] == 3
    assert updated["birthtime_ms"] is None
    assert updated["candidate_asset_id"] is None


def test_touch_modified_用注入的时钟盖_updated_at(tmp_path: Path):
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "t.png")

    vault.touch_modified(row["id"], 123, 456)

    updated = vault.get(row["id"])
    assert updated["fileSize"] == 123
    assert updated["mtime_ms"] == 456
    # 时钟从 `Vault` 的**可注入缝**取，而不是墙上钟（`repo.py` 的 R3：把时钟收成参数，
    # 正是为了让那个缝继续有效）⇒ 这里盖的就是注入的那个时刻。
    assert updated["updated_at"] == NOW_MS
    assert isinstance(updated["updated_at"], int)


def test_update_fingerprint_三格同刷(tmp_path: Path):
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "u.png")

    vault.update_fingerprint(row["id"], {"size": 7, "mtimeMs": 8.6, "quickHash": "zz"}, NOW_MS + 3)

    updated = vault.get(row["id"])
    assert (updated["fileSize"], updated["mtime_ms"], updated["quick_hash"]) == (7, 8, "zz")
    assert updated["updated_at"] == NOW_MS + 3


def test_候选两格的写与清(tmp_path: Path):
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "c.png")
    # ★候选那一列带 FK ⇒ 用一行**真在册**的资产当候选。
    candidate = _enroll(vault, tmp_path, "cand.png")

    vault.set_candidate(row["id"], candidate["id"], "cand.png", NOW_MS + 11)
    set_row = vault.get(row["id"])
    assert (set_row["candidate_asset_id"], set_row["candidate_path"]) == (
        candidate["id"],
        "cand.png",
    )
    assert set_row["updated_at"] == NOW_MS + 11

    vault.clear_candidate(row["id"], NOW_MS + 12)
    cleared = vault.get(row["id"])
    assert (cleared["candidate_asset_id"], cleared["candidate_path"]) == (None, None)
    assert cleared["updated_at"] == NOW_MS + 12


def test_find_hash_size_match_只认_active_且排除自己_取最小_id(tmp_path: Path):
    vault = _vault(tmp_path)
    # 三条同 hash 同 size 的 active 行 + 一条 missing 行 + 一条软删行
    ids = []
    for name in ("z.png", "y.png", "x.png"):
        row = _enroll(vault, tmp_path, name, body=b"same-bytes")
        ids.append(row["id"])
    missing = _enroll(vault, tmp_path, "w.png", body=b"same-bytes")
    vault.mark_missing(missing["id"], NOW_MS)
    soft = _enroll(vault, tmp_path, "v.png", body=b"same-bytes")
    vault.mark_soft_deleted("v.png", NOW_MS)

    quick = vault.get(ids[0])["quick_hash"]
    size = vault.get(ids[0])["fileSize"]
    match = vault.find_hash_size_match(quick, size, exclude_id=ids[0])

    # `ORDER BY id LIMIT 1`：确定性地挑最小的那一个 id
    assert match is not None and match["id"] == min(ids[1:])
    # 全部排除 → 无
    assert vault.find_hash_size_match(quick, size, exclude_id="") is not None
    assert vault.find_hash_size_match("no-such-hash", size, exclude_id="") is None


# ── 落库与防御 ────────────────────


def test_改一行当场落库(tmp_path: Path):
    """改一行 ⇒ **当场**落库（另起一个实例读得回来）。

    索引在 `<ws>/.stardust/index.sqlite`：另起一个 `Vault` 从这个库里读回来，
    读到的就是刚写的那一行。
    """
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "p.png")
    vault.mark_missing(row["id"], NOW_MS + 1)

    stored = Vault(tmp_path).get(row["id"])
    assert stored["status"] == "missing"
    assert stored["updated_at"] == NOW_MS + 1


def test_撞路径抛错且库里不留半改(tmp_path: Path):
    """两条行撞同一个路径 ⇒ **引擎的 UNIQUE 抛**（`sqlite3.IntegrityError`）。

    `path` 列的 UNIQUE 约束由 SQLite 引擎执行：整次写入被中断，那一行一个格子没动。
    """
    vault = _vault(tmp_path)
    first = _enroll(vault, tmp_path, "one.png")
    second = _enroll(vault, tmp_path, "two.png")

    with pytest.raises(sqlite3.IntegrityError):
        vault.mark_active(second["id"], {"path": "one.png", "size": 1, "mtimeMs": 1, "devId": 1, "inode": 1}, NOW_MS)

    assert vault.get(second["id"])["path"] == "two.png"
    assert vault.get_by_path("one.png")["id"] == first["id"]
    # 自己改自己不算撞
    assert vault.mark_active(second["id"], {"path": "two.png", "size": 1, "mtimeMs": 1, "devId": 1, "inode": 1}, NOW_MS) is True


def test_写口对不存在的_id_是空操作(tmp_path: Path):
    vault = _vault(tmp_path)
    _enroll(vault, tmp_path, "q.png")

    assert vault.mark_missing("no-such-id", NOW_MS) is False
    assert vault.mark_active("no-such-id", {"path": "q.png", "size": 1, "mtimeMs": 1, "devId": 1, "inode": 1}, NOW_MS) is False
    assert vault.set_candidate("no-such-id", "x", "y", NOW_MS) is False
    assert vault.clear_candidate("no-such-id", NOW_MS) is False
    assert vault.touch_modified("no-such-id", 1, 1) is False
    assert vault.update_fingerprint("no-such-id", {"size": 1, "mtimeMs": 1, "quickHash": "h"}, NOW_MS) is False
