"""存储换底 P6：迁移器 `vault_store/migrate.py` ＋ 接线的契约测试。

## 契约表

| 项 | 约定 |
|---|---|
| 本包做什么 | `migrate_from_json` ＋ `entry.py` 的开库前移 ＋ 拒启 |
| 四判据 | ① 空跑；② 有 `vault.json` ⇒ 搬完改名 `.bak` ＋ 四个标记齐；③ 坏行 ⇒ 整批不搬 ＋ 具名 reason ＋ **源文件一个字节不动**；④ 索引拒启 ⇒ 一条人话 |
| 两条次序判据 | **块间**（`assets` 先、`textVersions` 后，版本行带 FK CASCADE）；**块内**（候选行先于引用它的行，自引用外键、立即生效） |
| 搬法 | 标记先读／没有源文件 ⇒ `fresh_workspace`／坏 JSON ⇒ `refusing to migrate`／整批一个事务／**先改名 `.bak`、后写标记** |
| 时间 | ISO 定宽串 → epoch ms；**往返必须字节一致**；不可往返 ⇒ 整批不搬 |
| 源文件位置 | 本仓 `<ws>/vault.json` |
| 接线次序 | `preflight_index_files` → `VaultStore.open` → **迁移层** → `verify_index_identity` → `IndexRecovery.bind` → `assert_opened` |
| 关机 | `entry.py` 的 `shutdown_workspace()` |
| import | 按模块路径 import，不经过包顶层 |

## 本文件用例的刀刃（撤掉哪一行会红）

| 用例 | 撤掉什么就红 |
|---|---|
| `test_空跑_…` | `migrate_from_json` 里那句“源文件不在 ⇒ fresh_workspace”（会变成抛/写标记） |
| `test_有源文件_…四个标记齐` | 三个块标记里任何一个；或“改名在写标记之前”那个次序 |
| `test_坏行_…源文件一个字节没动` | 规划期的任何一条校验（行形状 / 时间），或“校验全部在写之前”这条形状 |
| `test_块间次序_…` | `_write_blocks` 里 `assets` 与 `textVersions` 的先后 |
| `test_块内次序_…` | `_order_asset_rows`（候选行先出现） |
| `test_开库次序_…` | `Canvas.__init__` 那一段里 ①②③④⑤⑥ 的先后位置 |
| `test_拒启_…人话` | `service._vault_index_refusal_reason` / `entry.VAULT_INDEX_START_FAILED_TEMPLATE` |
"""

from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path
from typing import Any, Iterator, Mapping

import pytest

from canvas import service as service_module
from canvas.vault import (
    VAULT_CANVAS_TAGS_KEY,
    VAULT_FILE_NAME,
    VAULT_PROJECT_ASSET_ANCHORS_KEY,
    VAULT_TEXT_VERSIONS_KEY,
    VAULT_FILE_VERSION,
    Vault,
)
from canvas.vault_store import MigrationFailedError, VaultStore
from canvas.vault_store import migrate as migrate_module
from canvas.vault_store import repo as repo_module
from canvas.vault_store.migrate import (
    CANVAS_TAGS_MIGRATION_KEY,
    CATALOG_MIGRATION_KEY,
    MIGRATION_REFUSED_MARKER,
    OUTCOME_ALREADY_MIGRATED,
    OUTCOME_FRESH_WORKSPACE,
    OUTCOME_MIGRATED,
    PROJECT_ANCHORS_MIGRATION_KEY,
    REASON_ASSET_CANDIDATE_UNRESOLVED,
    REASON_ASSET_INTEGER_OUT_OF_RANGE,
    REASON_ASSET_TIME_NOT_ROUND_TRIP,
    REASON_CATALOG_NOT_JSON,
    REASON_CATALOG_VERSION_UNKNOWN,
    TEXT_VERSIONS_MIGRATION_KEY,
    migrate_from_json,
)
from canvas.vault_store.project_anchors_repo import ProjectAnchorRepo
from canvas.vault_store.recovery import (
    WorkspaceIndexRecoveryRequiredError,
    workspace_index_paths,
)
from canvas.vault_store.repo import ASSET_TIME_REASON_NOT_CANONICAL, AssetRepo
from canvas.vault_store.text_versions_repo import TextVersionRepo

from server import entry
from server.app import create_app

# 四个标记键（判据 ② 要“齐”的那四个；资产块一个，另三个是本仓定的）
FOUR_MARKERS: tuple[str, ...] = (
    CATALOG_MIGRATION_KEY,
    CANVAS_TAGS_MIGRATION_KEY,
    TEXT_VERSIONS_MIGRATION_KEY,
    PROJECT_ANCHORS_MIGRATION_KEY,
)

ISO_EARLY = "2026-09-24T14:50:18.026Z"  # 定宽形状（`Z` + 三位毫秒，`src/canvas/vault.py` 的 `_now_iso`）
ISO_PRE_EPOCH = "1969-12-31T23:59:59.999Z"  # 负 epoch ms：往返定义域的下边界那一侧


# ---------------------------------------------------------------------------
# 夹具与帮手
# ---------------------------------------------------------------------------


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    path = tmp_path / "ws"
    path.mkdir()
    return path


@pytest.fixture
def store(workspace: Path) -> Iterator[VaultStore]:
    """一个开好的库（未绑身份、未过闸——迁移器要的只是"表在"）。

    Why finally 里关库：Windows 上未关的连接会把 `-wal` 锁住，tmp_path 清理会响。
    """
    instance = VaultStore.open(workspace)
    try:
        yield instance
    finally:
        instance.close()


def _write_catalog(workspace: Path, payload: Mapping[str, Any]) -> Path:
    source = workspace / VAULT_FILE_NAME
    source.write_text(json.dumps(dict(payload), ensure_ascii=False), encoding="utf-8")
    return source


def _asset_row(asset_id: str, **overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": asset_id,
        "path": f"media/{asset_id}.md",
        "type": "text",
        "name": f"{asset_id}.md",
        "time": ISO_EARLY,
        "fileSize": 12,
        "quick_hash": "0" * 32,
        "metadata": {},
        "status": "active",
        "mtime_ms": 1790261417103,
        "dev_id": 1,
        "inode": 2,
        "birthtime_ms": 1790261417103,
        "mime_type": "text/markdown",
        "updated_at": 1790261418026,
        "candidate_asset_id": None,
        "candidate_path": None,
        "soft_deleted_at": None,
    }
    row.update(overrides)
    return row


def _version_row(asset_id: str, **overrides: Any) -> dict[str, Any]:
    """一条形状合法的版本行（列上的 `NOT NULL` / `CHECK` 全照顾到：`0009:36-73`）。"""
    row: dict[str, Any] = {
        "id": f"v-{asset_id}",
        "assetId": asset_id,
        "seq": 1,
        "title": "初稿",
        "note": "",
        "noteSource": "manual",  # CHECK IN ('manual','ai')（0009:42-43）
        "contentHash": "h" * 64,  # CHECK length = 64（0009:45）
        "contentBytes": 10,
        "storedBytes": 10,
        "codec": "gzip",  # CHECK IN ('zstd','gzip')（0009:48）
        "storageKind": "full",  # CHECK IN ('full','delta')（0009:49-50）
        "objectState": "present",  # CHECK IN ('present','missing')（0009:51-52）
        "baseVersionId": None,
        "origin": "manual",  # CHECK IN ('initial','manual','restore','agent')（0009:55-56）
        "restoredFromVersionId": None,
        "nodeId": "n1",
        "relPath": f"text/{asset_id}.md",
        "pinned": False,  # 行上 bool ⇒ 列上 0/1（`_encode_pinned`）
        "createdAt": 1790261418026,  # 版本域的时间是 epoch ms，**不转**
    }
    row.update(overrides)
    return row


def _anchor_row(asset_id: str, **overrides: Any) -> dict[str, Any]:
    """一条形状合法的锚点行（`0011:40-55`；本表**没有外键**，排在其后只是次序固定）。"""
    row: dict[str, Any] = {
        "anchorRelPath": "projects/p/asset.md",
        "assetId": asset_id,
        "projectFolder": "p",
        "sourceRelPath": f"media/{asset_id}.md",
        "srcIno": 7,
        "srcSize": 12,
        "srcMtimeMs": 1790261417103,
        "linkMode": "hardlink",  # CHECK IN ('hardlink','copy')（0011:48）
        "createdAt": 1790261418026,
        "updatedAt": 1790261418026,
    }
    row.update(overrides)
    return row


def _markers(store: VaultStore) -> dict[str, Any]:
    """`workspace_meta` 里现在有哪些键（判据 ①②③ 都要按它读数）。"""
    with store.write_lock:
        rows = store._connection.execute("SELECT key, value FROM workspace_meta").fetchall()
    return {key: value for key, value in rows}


def _asset_ids(repo: AssetRepo) -> list[str]:
    return sorted(row["id"] for row in repo.list_all())


def _backups(workspace: Path) -> list[str]:
    return sorted(path.name for path in workspace.glob(f"{VAULT_FILE_NAME}.migrated-*.bak"))


# ---------------------------------------------------------------------------
# 判据 ①：空跑（没有源文件 ⇒ 建库、不写标记、不报错、不 warn）
# ---------------------------------------------------------------------------


def test_空跑_没有源文件时_建库_不写标记_不报错_不warn(
    workspace: Path, store: VaultStore, caplog: pytest.LogCaptureFixture
) -> None:
    """**判据 ①**（"空跑那一支"）。

    源文件不在时直接返回 `fresh_workspace`：**不抛、不写标记、返回一个具名 outcome**。
    我方额外钉一格：**不 warn 成噪声**（今天所有工作区都是这一支，一条 warn = 每次开机
    都刷一行"没有东西可搬"，那正是"狼来了"）。
    """
    with caplog.at_level(logging.WARNING, logger=migrate_module.__name__):
        outcome = migrate_from_json(store)

    assert outcome["outcome"] == OUTCOME_FRESH_WORKSPACE
    assert _markers(store) == {}, "空跑不许写任何标记"
    assert _backups(workspace) == []
    assert caplog.records == [], f"空跑不该留 warn/error：{[r.getMessage() for r in caplog.records]}"
    # 库是建好的（"建库"这一半——`VaultStore.open` 已经跑完初始迁移）
    assert Path(store.index_path).is_file()


# ---------------------------------------------------------------------------
# 判据 ②：有源文件 ⇒ 搬完改名 `.bak` ＋ 四个标记齐
# ---------------------------------------------------------------------------


def test_有源文件_搬完改名_bak_且四个标记齐_且行读得回来(workspace: Path, store: VaultStore) -> None:
    """**判据 ②**。逐条读：

    - 四块都搬到了它们该去的地方（`assets` 表 / `workspace_meta` 那一键 / 两张表）；
    - `vault.json` **改名**成 `vault.json.migrated-<ts>.bak`（**不删**，字节一分不差）；
    - **四个标记齐**（哪一个没写都红）；
    - **D10 的对外契约一字节不动**：读回来的 `time` 与源串**字节一致**、`fileSize`/`type`
      这些行上的键名一个没换（`type` 住在 `metadata.__type` 里，读口再摘出来）。
    """
    versions = {"v-a1": _version_row("a1")}
    anchors = {"projects/p/asset.md": _anchor_row("a1")}
    tags = {"version": 2, "revision": 0, "tags": [{"id": "color:blue", "kind": "color"}]}
    source = _write_catalog(
        workspace,
        {
            "version": VAULT_FILE_VERSION,
            "assets": {"a1": _asset_row("a1")},
            VAULT_CANVAS_TAGS_KEY: tags,
            VAULT_TEXT_VERSIONS_KEY: versions,
            VAULT_PROJECT_ASSET_ANCHORS_KEY: anchors,
        },
    )
    source_bytes_before = source.read_bytes()

    outcome = migrate_from_json(store)

    assert outcome["outcome"] == OUTCOME_MIGRATED
    assert outcome["migrated_count"] == 1
    assert outcome["skipped_count"] == 0
    # 改名（不删）：源文件不在原位，`.bak` 里是**同一串字节**
    assert not source.exists()
    backups = _backups(workspace)
    assert len(backups) == 1, f"该恰好留一份 `.bak`：{backups}"
    assert outcome["backup_path"] == str(workspace / backups[0])
    assert (workspace / backups[0]).read_bytes() == source_bytes_before
    # 四个标记齐
    written = _markers(store)
    assert set(FOUR_MARKERS) <= set(written), f"四个标记不全：{sorted(written)}"
    # 四块的数据都到位
    repo = AssetRepo(store)
    assert _asset_ids(repo) == ["a1"]
    assert repo.canvas_tags() == tags
    assert sorted(TextVersionRepo(store).rows()) == ["v-a1"]
    assert sorted(ProjectAnchorRepo(store).rows()) == ["projects/p/asset.md"]
    # D10：行上的键名 / 时间形状与 JSON 时代一字不差
    row = repo.get("a1")
    assert row is not None
    assert row["time"] == ISO_EARLY, "`time` 必须字节一致地渲回原串（列里是 epoch ms）"
    assert row["fileSize"] == 12
    assert row["type"] == "text"
    assert set(row) >= {"fileSize", "time", "quick_hash", "metadata", "status"}


def test_两个资产行_候选行在_json里排在后面_也能搬(workspace: Path, store: VaultStore) -> None:
    """**块内次序（正例）**：JSON 里"引用行在前、候选行在后"，搬进去仍要成功。

    这是"排序搬"要保证的事：`assets` 块是 dict 序，**不能想当然**。
    """
    # 插入序：先 `a-ref`（它引用 `a-new`），后 `a-new`
    _write_catalog(
        workspace,
        {
            "version": VAULT_FILE_VERSION,
            "assets": {
                "a-ref": _asset_row("a-ref", candidate_asset_id="a-new"),
                "a-new": _asset_row("a-new"),
            },
        },
    )

    outcome = migrate_from_json(store)

    assert outcome["outcome"] == OUTCOME_MIGRATED
    assert outcome["migrated_count"] == 2
    assert _asset_ids(AssetRepo(store)) == ["a-new", "a-ref"]


def test_自引用的候选行是合法的(workspace: Path, store: VaultStore) -> None:
    """`candidate_asset_id == id`（自引用）**插得进去**——立即外键在**语句末尾**检查，
    那一刻行已经在了（本仓实测，内存库 + `foreign_keys=ON`）。

    Why 值得一条用例：`_order_asset_rows` 的"可插"三格之一就是它；把它误判成"环"会让
    这一类行整批搬不动（而它们本来是合法的）。
    """
    _write_catalog(
        workspace,
        {"version": VAULT_FILE_VERSION, "assets": {"a1": _asset_row("a1", candidate_asset_id="a1")}},
    )

    assert migrate_from_json(store)["outcome"] == OUTCOME_MIGRATED
    assert _asset_ids(AssetRepo(store)) == ["a1"]


def test_连跑两次_第二次是_no_op(workspace: Path, store: VaultStore) -> None:
    """**“被调两次也安全”**（接线会在两处调它，各自去重）。

    兜底是三样：**标记先读** ＋ `INSERT OR IGNORE` ＋ 整批一个事务。这一条钉第一样与
    整体效果：第二次是 `already_migrated`，**没有新 `.bak`、标记不动、行数不变**。
    """
    _write_catalog(
        workspace,
        {"version": VAULT_FILE_VERSION, "assets": {"a1": _asset_row("a1")}},
    )

    first = migrate_from_json(store)
    markers_after_first = _markers(store)
    backups_after_first = _backups(workspace)

    second = migrate_from_json(store)

    assert first["outcome"] == OUTCOME_MIGRATED
    assert second["outcome"] == OUTCOME_ALREADY_MIGRATED
    assert _markers(store) == markers_after_first
    assert _backups(workspace) == backups_after_first
    assert _asset_ids(AssetRepo(store)) == ["a1"]


# ---------------------------------------------------------------------------
# 判据 ③：坏行 ⇒ 整批不搬 ＋ 抛具名 reason ＋ 源文件一个字节不动
# ---------------------------------------------------------------------------


def test_坏行_整批不搬_抛具名reason_源文件一个字节没动_四个标记一个都没写(
    workspace: Path, store: VaultStore
) -> None:
    """**判据 ③**（坏行 ⇒ 整批不搬那条强处置）。

    读五格（这条是本包最硬的一条）：

    1. 抛的是**拒搬**（`MigrationFailedError` ＋ `[vault_migration_refused]`）且**具名 reason**；
    2. `vault.json` **仍在原位、字节不变**（抛 = 原地不动，不是搬一半）；
    3. **四个标记一个都没写**；
    4. `.bak` **不存在**；
    5. **库里一条资产行都没有**（好行也不许被搬进去——"整批不搬"）。
    """
    good = _asset_row("a-good")
    bad = _asset_row("a-bad", time="2026-09-24 14:50:18")  # 不是定宽 ISO
    source = _write_catalog(
        workspace, {"version": VAULT_FILE_VERSION, "assets": {"a-good": good, "a-bad": bad}}
    )
    source_bytes_before = source.read_bytes()

    with pytest.raises(MigrationFailedError) as raised:
        migrate_from_json(store)

    assert MIGRATION_REFUSED_MARKER in str(raised.value)
    assert ASSET_TIME_REASON_NOT_CANONICAL in str(raised.value)
    # 源文件一个字节没动
    assert source.is_file(), "抛之后源文件必须还在原位"
    assert source.read_bytes() == source_bytes_before
    # 标记一个都没写、`.bak` 不存在、库里空着
    assert _markers(store) == {}, "坏行时四个标记一个都不许写"
    assert _backups(workspace) == [], "抛发生在改名之前 ⇒ 不该有 `.bak`"
    assert _asset_ids(AssetRepo(store)) == [], "整批不搬：好行也不许进库"


def test_时间往返断言在路径上_撤掉它就红(
    workspace: Path, store: VaultStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """**往返断言**（“渲回原串字节一致”）的牙齿。

    ⚠️ **一处可达性说明**：今天"形状 + 日历都合法、却渲不回原串"的输入**够不到**
    （`_CANONICAL_ISO_RE` 只认 `Z` + 三位毫秒，而 `iso_to_epoch_ms` 用同一个格式 `strptime`
    ——凡是过得去第一关的，往返都成立，见下面那条正向用例）。所以这一条的牙齿**只能靠替身**
    拔出来：让 `iso_round_trips` 回假 ⇒ 走的是**拒搬**那一支（而不是静默忽略）。
    """
    _write_catalog(
        workspace, {"version": VAULT_FILE_VERSION, "assets": {"a1": _asset_row("a1")}}
    )
    monkeypatch.setattr(migrate_module, "iso_round_trips", lambda value: False)

    with pytest.raises(MigrationFailedError) as raised:
        migrate_from_json(store)

    assert REASON_ASSET_TIME_NOT_ROUND_TRIP in str(raised.value)
    assert _markers(store) == {}
    assert _asset_ids(AssetRepo(store)) == []


@pytest.mark.parametrize(
    "value",
    [
        ISO_EARLY,
        ISO_PRE_EPOCH,  # 负 epoch ms
        "0001-01-01T00:00:00.000Z",  # 四位年里的最小值
        "9999-12-31T23:59:59.999Z",  # 四位年里的最大值
    ],
)
def test_合法形状的时间_往返字节相等(workspace: Path, store: VaultStore, value: str) -> None:
    """正向半边：形状合法的输入**不许**被往返断言误拒（含纪元前与年号两端）。"""
    _write_catalog(
        workspace, {"version": VAULT_FILE_VERSION, "assets": {"a1": _asset_row("a1", time=value)}}
    )

    migrate_from_json(store)

    row = AssetRepo(store).get("a1")
    assert row is not None and row["time"] == value


def test_坏JSON_拒绝搬_且_refusing_to_migrate_文案还在(
    workspace: Path, store: VaultStore
) -> None:
    """拒搬文案：`[migrate] vault.json is not valid JSON; refusing to migrate: …`
    ——文件名按本仓的来，明写“拒绝搬”。"""
    source = workspace / VAULT_FILE_NAME
    source.write_text("{ 这不是 JSON", encoding="utf-8")

    with pytest.raises(MigrationFailedError) as raised:
        migrate_from_json(store)

    message = str(raised.value)
    assert REASON_CATALOG_NOT_JSON in message
    assert f"refusing to migrate" in message
    assert source.read_text(encoding="utf-8") == "{ 这不是 JSON"
    assert _markers(store) == {}


def test_版本不认识_拒绝搬(workspace: Path, store: VaultStore) -> None:
    """`VAULT_FILE_VERSION`（`src/canvas/vault.py` 的 `VAULT_FILE_VERSION`）是**文件格式代际**，"不认识就拒绝加载"
    ——猜着读等于把那批行当成"本来就没有"。"""
    _write_catalog(workspace, {"version": 99, "assets": {"a1": _asset_row("a1")}})

    with pytest.raises(MigrationFailedError) as raised:
        migrate_from_json(store)

    assert REASON_CATALOG_VERSION_UNKNOWN in str(raised.value)
    assert _markers(store) == {}


def test_assets_不是对象_拒绝搬_不静默搬零条(workspace: Path, store: VaultStore) -> None:
    """`assets` 不是对象时**拒**（登记 P6-7）：把一整份认不出来的目录当成“没有东西要搬”
    是最贵的静默（数据还在盘上、库却是空的、标记还写了）。"""
    _write_catalog(workspace, {"version": VAULT_FILE_VERSION, "assets": ["a1"]})

    with pytest.raises(MigrationFailedError) as raised:
        migrate_from_json(store)

    assert f"[{migrate_module.REASON_ASSETS_NOT_AN_OBJECT}]" in str(raised.value)
    assert _markers(store) == {}


def test_源文件是目录_拒绝搬(workspace: Path, store: VaultStore) -> None:
    (workspace / VAULT_FILE_NAME).mkdir()

    with pytest.raises(MigrationFailedError) as raised:
        migrate_from_json(store)

    assert migrate_module.REASON_CATALOG_NOT_A_FILE in str(raised.value)
    assert _markers(store) == {}


# ---------------------------------------------------------------------------
# 判据 ⑤：两条次序（块间 / 块内）——都拿引擎当证人
# ---------------------------------------------------------------------------


def test_块间次序_把版本块排到资产块前面会撞外键(workspace: Path, store: VaultStore) -> None:
    """**块间次序是硬约束**：版本行带
    `FOREIGN KEY (asset_id) REFERENCES assets(id) ON DELETE CASCADE`（`0009:72`），
    而开库即 `foreign_keys = ON` ⇒ 版本块**只能排在资产块之后**。

    这条用例**故意把两块对调**（直接调两个真实写入口），读的是引擎自己的
    `IntegrityError`——证明这条次序**真被外键守着**，不是注释。反证在下一半：
    同一条现场交给 `migrate_from_json`（它按固定次序写）就通过。
    """
    versions = {"v-a1": _version_row("a1")}
    _write_catalog(
        workspace,
        {
            "version": VAULT_FILE_VERSION,
            "assets": {"a1": _asset_row("a1")},
            VAULT_TEXT_VERSIONS_KEY: versions,
        },
    )

    # 对调：先写版本块（引用了还没入册的 `a1`）
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        TextVersionRepo(store).replace_all(versions)
    assert TextVersionRepo(store).rows() == {}, "撞外键那一笔必须整批回滚"

    # 正例：同一个现场走迁移器（它写死 `assets` 在前）⇒ 两块都落
    assert migrate_from_json(store)["outcome"] == OUTCOME_MIGRATED
    assert _asset_ids(AssetRepo(store)) == ["a1"]
    assert sorted(TextVersionRepo(store).rows()) == ["v-a1"]


def test_块内次序_候选行排到引用行之后会撞外键(workspace: Path, store: VaultStore) -> None:
    """**块内次序**：`candidate_asset_id TEXT REFERENCES assets(id)`
    是**本表自引用**外键、未 `DEFERRABLE` ⇒ 立即生效（`0001:65`）。

    对调那一种（引用行先插）在 `assets` 块内部就能造：直接调写入口，读引擎的
    `IntegrityError`；正例是 `_order_asset_rows` 把候选行排到前面（同一条现场能搬完）。
    """
    repo = AssetRepo(store)
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        repo.insert_row_and_persist(_asset_row("a-ref", candidate_asset_id="a-new"))
    # 反证：候选行先出现 ⇒ 两条都进得去
    assert repo.insert_row_and_persist(_asset_row("a-new")) is True
    assert repo.insert_row_and_persist(_asset_row("a-ref", candidate_asset_id="a-new")) is True
    assert _asset_ids(repo) == ["a-new", "a-ref"]


def test_候选引用悬空或成环_整批不搬_且说清是谁(
    workspace: Path, store: VaultStore
) -> None:
    """悬空引用（指向一个**根本不在这份目录里**的 id）与环（`a↔b`）都插不进立即外键
    （实测：两者都是 `IntegrityError: FOREIGN KEY constraint failed`）⇒ 与其让引擎抛一句
    没有上下文的 `FOREIGN KEY constraint failed`，不如在**规划期**拒、点名是谁。"""
    _write_catalog(
        workspace,
        {
            "version": VAULT_FILE_VERSION,
            "assets": {
                "a1": _asset_row("a1", candidate_asset_id="missing"),
                "a2": _asset_row("a2", candidate_asset_id="a3"),
                "a3": _asset_row("a3", candidate_asset_id="a2"),
            },
        },
    )

    with pytest.raises(MigrationFailedError) as raised:
        migrate_from_json(store)

    message = str(raised.value)
    assert REASON_ASSET_CANDIDATE_UNRESOLVED in message
    assert "a1" in message and "a2" in message and "a3" in message
    assert _asset_ids(AssetRepo(store)) == [], "整批不搬"


def test_定序函数_把候选行排到引用行前面() -> None:
    """`_order_asset_rows` 的直接读数（同输入同次序：`INSERT OR IGNORE` 的先后可复现）。"""
    rows = [
        ("a-ref", {"id": "a-ref", "candidate_asset_id": "a-new"}),
        ("a-new", {"id": "a-new", "candidate_asset_id": None}),
        ("a-plain", {"id": "a-plain"}),
    ]

    ordered = migrate_module._order_asset_rows(rows)

    assert [asset_id for asset_id, _ in ordered][0] == "a-new"


# ---------------------------------------------------------------------------
# 判据 ④：索引拒启 ⇒ 一条人话（两层：`create_app` 里那一层 + `entry.main` 的模板）
# ---------------------------------------------------------------------------


def _refusing_workspace(workspace: Path) -> Path:
    """造一个**换底主路径上被拒**的工作区：历史画布 ＋ 没有索引 ＋ 没有旧目录 ⇒
    开库前段判 `historical-index-missing`（`legacy` 指本仓的 `<ws>/vault.json`）。"""
    canvas = workspace / "canvas.json"
    canvas.write_text(
        json.dumps({"nodes": [{"id": "n1", "data": {"assetId": "a1", "path": "media/a.md"}}]}),
        encoding="utf-8",
    )
    return canvas


def test_判据4_索引拒启时_create_app_抛一条人话(workspace: Path) -> None:
    """**判据 ④**：拒启时**不降级**，抛一句能照着做的句子。

    读三格：① 类型是 `RuntimeError`（不是裸的引擎异常）；② 句子里有"怎么办"与那个
    kebab-case reason（可 grep）；③ **cause 链上原样挂着拒启类型**（带
    `[workspace_database_recovery_required]` marker，工具还能按类型接）。
    """
    canvas = _refusing_workspace(workspace)

    with pytest.raises(RuntimeError) as raised:
        create_app(canvas)

    message = str(raised.value)
    assert "refused to open" in message
    assert "historical-index-missing" in message
    assert "restore" in message or "vault.json" in message  # 有"下一步"，不是只印一个码
    assert isinstance(raised.value.__cause__, WorkspaceIndexRecoveryRequiredError)
    assert "[workspace_database_recovery_required]" in str(raised.value.__cause__)


def test_判据4_entry_main_在_create_app_那一句套上模板抛(workspace: Path) -> None:
    """抛点 = `entry.main` 的 `create_app(...)` 那一句，翻成一条人话错误；
    **照 `VAULT_WATCHER_START_FAILED_TEMPLATE` 的形状**（所以这里断的是"模板那半句"）。

    `entry.main` 在这里**不会**走到起监听/起服务：拒启发生在 `create_app` 里。
    """
    canvas = _refusing_workspace(workspace)

    with pytest.raises(RuntimeError) as raised:
        entry.main(canvas)

    message = str(raised.value)
    assert message.startswith(entry.VAULT_INDEX_START_FAILED_TEMPLATE.split("%s")[0])
    assert str(workspace) in message
    assert "historical-index-missing" in message
    assert isinstance(raised.value.__cause__, RuntimeError), "cause 是服务那一层的人话"


def test_外来库占了索引位置_人话里不许写_一个字节都没动(workspace: Path) -> None:
    """**口径钉死**（`src/canvas/vault_store/store.py` 的 `assert_index_ownership` docstring）：

    归属校验的保证是「**我们从不把自己的 schema 对象／行写进别人的库**」，
    **不是**"一个字节都不写"——外来库自己就是 WAL、且带着没 checkpoint 的 `-wal` 时，
    关连接会触发一次 checkpoint（主库 `4096 → 8192`）。⇒ 人话里**不许**出现"一个字节都没动"
    这种话（那是我们兑现不了的承诺）。
    """
    index = workspace / ".stardust" / "index.sqlite"
    index.parent.mkdir(parents=True)
    connection = sqlite3.connect(index)
    connection.execute("CREATE TABLE sqlitefoo (x TEXT)")  # 引擎保留名的近似体：不是我们的库
    connection.commit()
    connection.close()

    with pytest.raises(RuntimeError) as raised:
        create_app(workspace / "canvas.json")

    message = str(raised.value)
    assert "not created by this application" in message
    assert "byte" not in message.lower(), f"不许承诺'一个字节都没动'：{message}"


# ---------------------------------------------------------------------------
# 接线：开机次序（谁在谁之前）＋ 关机那一跳
# ---------------------------------------------------------------------------


def test_开库次序_闸_开库_迁移_身份闸_绑身份_开库后再验(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ **次序是承重件**（开机次序的接缝；D13 对应表）。

    用替身把六跳记进一个总账，然后**真建一个 `Canvas`**（其余一切照真）。
    撤掉/挪动其中任何一跳，`order` 当场不等——这就是"开机次序"这条不变量的钉子。

    ⚠️ 为什么这条必须存在：`preflight_index_files` 挪到 `VaultStore.open()` 之后，
    「库缺」那一整族判据会**静默塌掉**（`sqlite3.connect` 会把缺失的库当场建出来），
    而那种回归在别的用例里读不出来（判据①的读数看起来还是"能开库"）。
    """
    order: list[str] = []
    real_open = VaultStore.open
    real_preflight = service_module.preflight_index_files
    real_migrate = service_module.migrate_from_json
    real_verify = service_module.verify_index_identity
    real_bind = service_module.IndexRecovery.bind
    real_assert_opened = service_module.IndexRecovery.assert_opened

    def spy_open(cls: Any, workspace_dir: Any, *args: Any, **kwargs: Any) -> Any:
        order.append("open")
        return real_open(workspace_dir, *args, **kwargs)

    monkeypatch.setattr(VaultStore, "open", classmethod(spy_open))
    monkeypatch.setattr(
        service_module, "preflight_index_files", lambda *a, **k: (order.append("preflight"), real_preflight(*a, **k))[1]
    )
    monkeypatch.setattr(
        service_module, "migrate_from_json", lambda *a, **k: (order.append("migrate"), real_migrate(*a, **k))[1]
    )
    monkeypatch.setattr(
        service_module, "verify_index_identity", lambda *a, **k: (order.append("verify"), real_verify(*a, **k))[1]
    )
    monkeypatch.setattr(
        service_module.IndexRecovery, "bind", lambda self: (order.append("bind"), real_bind(self))[1]
    )
    monkeypatch.setattr(
        service_module.IndexRecovery,
        "assert_opened",
        lambda self: (order.append("assert_opened"), real_assert_opened(self))[1],
    )

    service = service_module.Canvas(workspace / "canvas.json")
    try:
        assert order == ["preflight", "open", "migrate", "verify", "bind", "assert_opened"], order
        # 一条连接：`Vault` 用的是服务手上那一份 store（不是自己又开一条）
        assert service.vault.index_path == Path(service.vault_store.index_path)
        assert service.vault._store is service.vault_store
    finally:
        service.vault_store.close()


def test_服务手上的库与工作区对得上_且库在_stardust里(workspace: Path) -> None:
    """`<ws>/.stardust/index.sqlite`（目录布局）：库**不在**工作区根上，
    而旧目录 `vault.json` 的位置一分没动（`src/canvas/vault.py` 的 `VAULT_FILE_NAME`）。"""
    service = service_module.Canvas(workspace / "canvas.json")
    try:
        assert Path(service.vault_store.index_path) == workspace / ".stardust" / "index.sqlite"
        assert str(service.vault_store.workspace_dir) == str(workspace)
    finally:
        service.vault_store.close()


def test_关机路径_备份一次再关库_第二遍是干净空操作(
    workspace: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """**关机那一跳**（关机备份）：
    备份（strict）→ `query_only = ON` → 关连接。

    两格判据：
    ① 备份真备下了（`.stardust/index-recovery/index.sqlite/` 里出现 `backup-*.sqlite` ＋ `latest.json`）；
    ② **第二遍是干净空操作**——这里不是"顺带"：`prepare_shutdown` 自己的 `sealed_backup`
       早退**兜不住**第二遍（早退还要比一次索引内容哈希，而第一遍的 `close()` 会
       `wal_checkpoint(TRUNCATE)` ⇒ 字节变了 ⇒ 会误喊 `index-identity-changed-backup-preserved`）。
       所以 `shutdown_workspace_index` 用"先摘牌再收"来自认第二遍（与 `dispose_workspace_watcher` 同形）。
    """
    service = service_module.Canvas(workspace / "canvas.json")
    recovery_dir = workspace / ".stardust" / "index-recovery" / "index.sqlite"
    entry._workspace_service = service
    try:
        with caplog.at_level(logging.WARNING):
            entry.shutdown_workspace_index()
            first_records = [record.getMessage() for record in caplog.records]
            entry.shutdown_workspace_index()
            second_records = [record.getMessage() for record in caplog.records]

        assert [name for name in sorted(p.name for p in recovery_dir.iterdir()) if name.startswith("backup-")]
        assert (recovery_dir / "latest.json").is_file()
        assert first_records == [], f"关机路径不该留 warn：{first_records}"
        assert second_records == [], f"第二遍是干净空操作，不该多出 warn：{second_records}"
        assert service.vault_store._disposed is True, "关机后连接必须已经关掉"
    finally:
        entry._workspace_service = None
        service.vault_store.close()


def test_关机路径_没绑工作区时是空操作(caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    """没跑过 `boot_workspace` ⇒ 空操作（没绑工作区就早返回）。"""
    monkeypatch.setattr(entry, "_workspace_service", None)

    with caplog.at_level(logging.WARNING):
        entry.shutdown_workspace_index()

    assert [record.getMessage() for record in caplog.records] == []


def test_关机路径_备份失败只warn_但库仍然要关(
    workspace: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """退出路径上不该被一次收尾失败炸掉（与 `dispose_workspace_watcher` / ④ 同口径），
    但**不许静默**：异常文本照进日志；而且**备份失败了仍然要关库**——不然这条连接会攥着
    库文件活过进程。"""
    service = service_module.Canvas(workspace / "canvas.json")

    def broken_shutdown() -> None:
        raise RuntimeError("备份炸了")

    monkeypatch.setattr(service.index_recovery, "prepare_shutdown", broken_shutdown)
    entry._workspace_service = service
    try:
        with caplog.at_level(logging.WARNING):
            entry.shutdown_workspace_index()  # 不该抛
        messages = [record.getMessage() for record in caplog.records]
        assert any("shutdown backup failed: 备份炸了" in message for message in messages), messages
        assert service.vault_store._disposed is True, "备份失败也要关库"
    finally:
        entry._workspace_service = None
        service.vault_store.close()


class _FakeWorkspaceHost:
    """`boot_workspace` 只读它两个属性（与其它宿主替身同形）。"""

    def __init__(self, workspace_dir: Path) -> None:
        self.workspace_dir = workspace_dir
        self.vault = object()


def test_boot_workspace_把服务绑给关机路径(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`boot_workspace` 是那个进程级绑定的唯一落点（与 `_subscription` /
    `undo.trash_buffer.workspace` 同一种绑定）：绑定之前空操作，绑定之后才够得到库。

    ⚠️ 这一条**真的会跑 `boot_workspace`**（四件钩子全换成替身，含 ④ 那条 daemon 线程里
    的启动扫）——不然它就不是"绑定来自 boot"的证据。
    """
    service = _FakeWorkspaceHost(tmp_path / "ws")

    async def _noop() -> None:
        return None

    monkeypatch.setattr(entry, "_workspace_service", None)
    monkeypatch.setattr(entry.undo.trash_buffer, "workspace", None)
    monkeypatch.setattr(entry.undo.trash_buffer, "on_module_init", _noop)
    monkeypatch.setattr(entry, "recover_upload_commit_journals", lambda *a, **k: None)
    monkeypatch.setattr(entry, "prune_abandoned_staged_uploads", lambda *a, **k: None)
    monkeypatch.setattr(entry, "boot_reconcile_async", lambda run: None)

    entry.boot_workspace(service)

    assert entry._workspace_service is service
    # 替身身上没有 `vault_store` ⇒ 关机路径照样是空操作，不许炸（`getattr` 那一格）
    entry.shutdown_workspace_index()
    assert entry._workspace_service is None


# ---------------------------------------------------------------------------
# 同值常量：不许与 `canvas.vault` 分叉
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# ★ P6：身份值越 int64：`dev_id` / `inode`
# ---------------------------------------------------------------------------


def test_真实旧文件里那种越int64的身份值_搬得进去且字节读回(
    workspace: Path, store: VaultStore
) -> None:
    """**越 int64 的身份值**：本机 `D:` 卷的 `st_dev = 14305908622088735039`（**无符号 64 位**，
    远超 int64 上界），而仓库里那份**真实旧文件**
    （一次真机探测现场：`ws-prod/vault.json`，探测产物不入本仓）三行都带着它 ⇒ 照直绑会
    `OverflowError: Python int too large to convert to SQLite INTEGER`（迁移搬不动、
    **连 `enroll_asset` 都进不去库**——两处都是本包实测复现过的）。

    修法 = `src/canvas/vault_store/repo.py` 的身份两列归一（写侧二补数环绕、读侧取回原值）。
    判据：**行上的值进来什么、读回来还是什么**（D10 的对外契约在越界这一格也成立）。
    """
    real_dev_id = 14305908622088735039  # 本机 D: 卷实测值（> 2**63 - 1）
    _write_catalog(
        workspace,
        {
            "version": VAULT_FILE_VERSION,
            "assets": {
                "a1": _asset_row("a1", dev_id=real_dev_id, inode=real_dev_id + 1),
            },
        },
    )

    outcome = migrate_from_json(store)

    assert outcome["outcome"] == OUTCOME_MIGRATED
    row = AssetRepo(store).get("a1")
    assert row is not None
    assert row["dev_id"] == real_dev_id, "越 int64 的身份值必须字节一致地读回"
    assert row["inode"] == real_dev_id + 1


def test_越int64的身份值_四个写口都归一(workspace: Path, store: VaultStore) -> None:
    """同一格在**活写口**上也要成立（不是只有迁移那一条路）：

    `insert_row_and_persist` / `ensure_enrolled` / `mark_active` / `rebind_to_orphan`
    四个口都会把身份值绑进 `dev_id` / `inode`——`repo.py` 的归一必须四口一致，
    不然"入册能进、对账一刷就炸"。
    """
    repo = AssetRepo(store)
    big = 14305908622088735039

    assert repo.insert_row_and_persist(_asset_row("a1", dev_id=big, inode=big + 2)) is True
    assert repo.ensure_enrolled(_asset_row("a2", dev_id=big + 3, inode=big + 4)).inserted is True
    assert repo.mark_active(
        "a1",
        {"devId": big + 5, "inode": big + 6, "path": "media/a1.md", "size": 1, "mtimeMs": 2},
        7,
    ) is True
    assert repo.rebind_to_orphan(
        "a2",
        {
            "devId": big + 7,
            "inode": big + 8,
            "path": "media/a2.md",
            "name": "a2.md",
            "size": 1,
            "mtimeMs": 2,
        },
        7,
    ) is True

    assert repo.get("a1")["dev_id"] == big + 5  # type: ignore[index]
    assert repo.get("a1")["inode"] == big + 6  # type: ignore[index]
    assert repo.get("a2")["dev_id"] == big + 7  # type: ignore[index]
    assert repo.get("a2")["inode"] == big + 8  # type: ignore[index]


def test_整数边界与_repo_的归一常量一致() -> None:
    """本模块的 `_SQLITE_INT64_MAX` / `_UINT64_RANGE` 与 `src/canvas/vault_store/repo.py`
    那两个私有常量同值（见 P6-10）：它们要是漂了，"规划期拦掉"与"写侧归一"就会**互相打架**（一边拒、
    一边本来收得了，或反过来）。"""
    assert migrate_module._SQLITE_INT64_MAX == repo_module._SQLITE_INT64_MAX == 2**63 - 1
    assert migrate_module._UINT64_MAX == repo_module._UINT64_RANGE - 1 == 2**64 - 1


@pytest.mark.parametrize(
    ("overrides", "why"),
    [
        ({"dev_id": -1}, "身份列收 [0, 2**64)：负数是环绕的记号，不是 OS 会给的值"),
        ({"dev_id": 2**64}, "连 64 位都装不下"),
        ({"inode": -(2**63) - 1}, "同族的另一列"),
        ({"mtime_ms": 2**63}, "其余整数列按有符号 64 位收"),
        ({"fileSize": 2**63}, "同上"),
    ],
)
def test_整数越界_整批不搬_抛具名reason(
    workspace: Path, store: VaultStore, overrides: dict[str, Any], why: str
) -> None:
    """越界**不许**变成裸 `OverflowError`（身份值越界处置的另一半）：规划期就拒，
    具名 reason ＋ 整批不搬（源文件没动、零标记、库里零行）。"""
    source = _write_catalog(
        workspace,
        {
            "version": VAULT_FILE_VERSION,
            "assets": {"a1": _asset_row("a1"), "a2": _asset_row("a2", **overrides)},
        },
    )
    source_bytes_before = source.read_bytes()

    with pytest.raises(MigrationFailedError) as raised:
        migrate_from_json(store)

    assert REASON_ASSET_INTEGER_OUT_OF_RANGE in str(raised.value), why
    assert source.read_bytes() == source_bytes_before
    assert _markers(store) == {}
    assert _asset_ids(AssetRepo(store)) == []


def test_越int64的版本行整数_由服务翻成人话_且_entry接得住(workspace: Path) -> None:
    """**`OverflowError` 必须在被翻译的家族里**（它原来不在
    `VAULT_INDEX_START_FAILURES`，用户拿到的是裸 traceback）。

    `assets` 那一块由 `_assert_integers_fit` 在规划期拦住；但 **P3 两个域**（版本 / 锚点）
    没有那一关 ⇒ 一个越界的 `seq` 会以 `OverflowError` 从写事务里穿出来。
    这一条走**真路径**：`create_app` 抛人话（不说 "OverflowError" 就算人话？——这里断的是
    **有一句可照着做的话 ＋ reason 面还在**），`entry.main` 再套模板那半句。
    """
    _write_catalog(
        workspace,
        {
            "version": VAULT_FILE_VERSION,
            "assets": {"a1": _asset_row("a1")},
            VAULT_TEXT_VERSIONS_KEY: {"v-a1": _version_row("a1", seq=2**70)},
        },
    )

    with pytest.raises(RuntimeError) as raised:
        create_app(workspace / "canvas.json")

    message = str(raised.value)
    assert "does not fit SQLite's 64-bit integer" in message
    assert isinstance(raised.value.__cause__, OverflowError)

    with pytest.raises(RuntimeError) as from_entry:
        entry.main(workspace / "canvas.json")

    assert str(from_entry.value).startswith("Vault index failed to start for ")
    assert "does not fit SQLite's 64-bit integer" in str(from_entry.value)


# ---------------------------------------------------------------------------
# ★ P6：两格边界：人话事实错（甲）/ 静默吃掉真迁移（乙）
# ---------------------------------------------------------------------------


def test_pluginHistory那一格的人话_不许说旧文件不在(workspace: Path) -> None:
    """**人话事实错（甲）**：闸的条件是 `state.historical && (!legacy ||
    state.pluginHistory)`——画布带 `data.pluginId` 时，**哪怕 `vault.json` 躺在工作区根**
    也照样拒。那句 "neither an index nor the legacy vault.json exists" 在这一支上是
    **事实错误**（会把人引去找一个就在眼前的文件）。
    """
    canvas = workspace / "canvas.json"
    canvas.write_text(
        json.dumps({"nodes": [{"id": "n1", "data": {"pluginId": "plg-1"}}]}),
        encoding="utf-8",
    )
    _write_catalog(workspace, {"version": VAULT_FILE_VERSION, "assets": {}})

    with pytest.raises(RuntimeError) as raised:
        create_app(canvas)

    message = str(raised.value)
    assert "plugin history" in message
    assert "neither an index nor the legacy vault.json exists" not in message
    assert "historical-index-missing" in message  # reason 串照留（可 grep）


def test_旧文件真不在时_那句人话照旧(workspace: Path) -> None:
    """反证半边：没有旧文件时，那句"两个都不在"**是事实**，不该被上一格的订正改掉。"""
    canvas = _refusing_workspace(workspace)  # 历史画布、无索引、无 vault.json

    with pytest.raises(RuntimeError) as raised:
        create_app(canvas)

    assert "neither an index nor the legacy vault.json exists" in str(raised.value)


def test_已搬过但旧文件还在_要warn_不许静默吃掉真迁移(
    workspace: Path, store: VaultStore, caplog: pytest.LogCaptureFixture
) -> None:
    """**静默吃掉真迁移（乙）**：标记优先是既定判定，但“旧库文件在工作区根上很显眼”
    这条假设不再成立——放一个最小的 `{"version":1}` 就能让闸放行、总标记照写；随后把
    **真的** `vault.json` 放回来 ⇒ 本函数直接 return，**真行一条都不进库、零 warn**。

    本包的对策是**最小硬化：喊出来**（不改判定、不加放行口——那是判定层的处置）。
    """
    # 第一趟：一份最小的旧库（就是为了让闸放行）
    _write_catalog(workspace, {"version": VAULT_FILE_VERSION, "assets": {}})
    assert migrate_from_json(store)["outcome"] == OUTCOME_MIGRATED

    # 第二趟：把**真的**旧库放回来
    _write_catalog(workspace, {"version": VAULT_FILE_VERSION, "assets": {"a1": _asset_row("a1")}})
    with caplog.at_level(logging.WARNING, logger=migrate_module.__name__):
        outcome = migrate_from_json(store)

    assert outcome["outcome"] == OUTCOME_ALREADY_MIGRATED
    assert _asset_ids(AssetRepo(store)) == [], "标记优先 ⇒ 真行一条都不进库（既有判定）"
    messages = [record.getMessage() for record in caplog.records]
    assert any(
        "is present and is being IGNORED" in message and "NOT in the index" in message
        for message in messages
    ), f"旧文件还在就必须喊一声，实际日志：{messages}"


def test_四个键常量与_canvas_vault_相同() -> None:
    """那四个常量在 `canvas.vault` 与 `vault_store/` 各有一份同值副本；`vault_store/`
    这一层**不 import `canvas.vault`**（守卫包的分层，P6-5 登记）⇒ 靠这一条现算钉住
    （谁改了一边，这里当场红）。"""
    assert migrate_module.JSON_CATALOG_FILENAME == VAULT_FILE_NAME
    assert migrate_module.JSON_CATALOG_VERSION == VAULT_FILE_VERSION
    assert migrate_module.JSON_CATALOG_CANVAS_TAGS_KEY == VAULT_CANVAS_TAGS_KEY
    assert migrate_module.JSON_CATALOG_TEXT_VERSIONS_KEY == VAULT_TEXT_VERSIONS_KEY
    assert migrate_module.JSON_CATALOG_PROJECT_ASSET_ANCHORS_KEY == VAULT_PROJECT_ASSET_ANCHORS_KEY


def test_工作区根那条_vault_json_读法没被搬进_stardust(workspace: Path, store: VaultStore) -> None:
    """**源文件位置**：源文件在**工作区根**（`src/canvas/vault.py` 的 `VAULT_FILE_NAME`），
    不是 `<ws>/.stardust/assets.json`。

    两格读数：① 只在 `<ws>/.stardust/` 放一份 `assets.json` **不会**被搬；
    ② 只在工作区根放 `vault.json` **会**被搬。"""
    internal_dir = workspace / ".stardust"
    internal_dir.mkdir(exist_ok=True)
    (internal_dir / "assets.json").write_text(
        json.dumps({"version": 1, "assets": {"ghost": _asset_row("ghost")}}), encoding="utf-8"
    )

    assert migrate_from_json(store)["outcome"] == OUTCOME_FRESH_WORKSPACE
    assert _asset_ids(AssetRepo(store)) == []

    _write_catalog(workspace, {"version": VAULT_FILE_VERSION, "assets": {"a1": _asset_row("a1")}})
    assert migrate_from_json(store)["outcome"] == OUTCOME_MIGRATED
    assert _asset_ids(AssetRepo(store)) == ["a1"]
    assert (internal_dir / "assets.json").is_file(), "`.stardust/` 位置那一份一个字节都不许动"


def test_迁移之后的库能被_Vault_读成同一份行契约(workspace: Path, store: VaultStore) -> None:
    """迁移器搬进去的行，走 `Vault`（换底后调用方看见的唯一对象）读回来还是同一份契约
    （D10）：这是"搬进去"与"能读"之间那条缝的钉子。"""
    _write_catalog(
        workspace,
        {
            "version": VAULT_FILE_VERSION,
            "assets": {"a1": _asset_row("a1", metadata={"prompt": "提示词"})},
        },
    )
    migrate_from_json(store)

    vault = Vault(workspace, store=store)
    row = vault.get("a1")

    assert row is not None
    assert row["path"] == "media/a1.md"
    assert row["time"] == ISO_EARLY
    assert row["metadata"] == {"prompt": "提示词"}


def test_库缺加见证在_拒启_且库没有被建出来(workspace: Path) -> None:
    """**次序的后果读数**（P6 最容易做错的那一格）：

    库缺 ＋ 见证在 ⇒ 开库前段判 `verified-backup-unavailable` 拒启，而且**库文件根本
    不该被建出来**。把 `preflight_index_files` 挪到 `VaultStore.open()` 之后，
    `sqlite3.connect` 会先把库建出来（0 B → 4096 B）⇒ 这一格当场变成
    `index-preflight-failed`（"要求人工确认恢复"这个信号丢掉），第二句断言也红。
    """
    paths = workspace_index_paths(workspace)
    Path(paths.witness).write_text(
        json.dumps({"version": 1, "identity": "00000000-0000-4000-8000-000000000000"}),
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError) as raised:
        create_app(workspace / "canvas.json")

    assert "verified-backup-unavailable" in str(raised.value)
    assert not Path(paths.index).exists(), "拒启时库不许被建出来（这就是'闸在开库前'的意义）"


def test_目标bak已存在_拒绝覆盖且旧备份字节不变(
    workspace: Path, store: VaultStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """同名 `.bak` 已存在时必须拒绝改名，既有备份一个字节都不能被覆盖。"""
    source = _write_catalog(
        workspace,
        {"version": VAULT_FILE_VERSION, "assets": {"a1": _asset_row("a1")}},
    )
    source_bytes = source.read_bytes()
    fixed_timestamp = 1790000000000
    monkeypatch.setattr(migrate_module, "now_ms", lambda: fixed_timestamp)
    backup = workspace / f"{VAULT_FILE_NAME}.migrated-{fixed_timestamp}.bak"
    old_backup_bytes = b"previous backup must survive"
    backup.write_bytes(old_backup_bytes)

    with pytest.raises(OSError):
        migrate_from_json(store)

    assert backup.read_bytes() == old_backup_bytes
    assert source.read_bytes() == source_bytes
    assert source.is_file(), "改名失败后源文件仍在原位"


def test_拒搬消息里钉死_vault_migration_refused_字面量(
    workspace: Path, store: VaultStore
) -> None:
    """拒搬消息里的 marker 与 reason 用**字面量**钉住，不 import 常量自证。

    Why 另起一条：若断言和消息用同一个常量，常量改了两边一起改，用例永远绿。
    """
    _write_catalog(
        workspace,
        {"version": VAULT_FILE_VERSION, "assets": {"a1": _asset_row("a1", dev_id=2**64)}},
    )

    with pytest.raises(MigrationFailedError) as caught:
        migrate_from_json(store)

    text = str(caught.value)
    assert "[vault_migration_refused]" in text
    assert "[asset-integer-out-of-range]" in text


def test_身份值恰等于_uint64_上限_搬得进去_再大一位就拒(tmp_path: Path) -> None:
    """`dev_id` / `inode` 的边界：`2**64 - 1` 收，`2**64` 拒（具名 reason）。"""
    max_u64 = 2**64 - 1
    ok_ws = tmp_path / "ok"
    ok_ws.mkdir()
    ok_store = VaultStore.open(ok_ws)
    try:
        _write_catalog(
            ok_ws,
            {
                "version": VAULT_FILE_VERSION,
                "assets": {
                    "a1": _asset_row("a1", dev_id=max_u64, inode=max_u64),
                },
            },
        )
        assert migrate_from_json(ok_store)["outcome"] == OUTCOME_MIGRATED
        row = AssetRepo(ok_store).get("a1")
        assert row is not None
        assert row["dev_id"] == max_u64
        assert row["inode"] == max_u64
    finally:
        ok_store.close()

    bad_ws = tmp_path / "bad"
    bad_ws.mkdir()
    bad_store = VaultStore.open(bad_ws)
    try:
        _write_catalog(
            bad_ws,
            {
                "version": VAULT_FILE_VERSION,
                "assets": {"a1": _asset_row("a1", dev_id=2**64)},
            },
        )
        with pytest.raises(MigrationFailedError) as caught:
            migrate_from_json(bad_store)
        assert "[asset-integer-out-of-range]" in str(caught.value)
    finally:
        bad_store.close()
