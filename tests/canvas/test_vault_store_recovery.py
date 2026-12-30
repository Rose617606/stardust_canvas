"""索引恢复 P4：`recovery.py` 的契约测试（正常 + 边界 + 异常）。

## 契约表

| 项 | 约定 |
|---|---|
| 本包做什么 | ① 见证缺/身份不符/备份损坏三条 fail-closed；② `VACUUM INTO` 备份能过 `verify_index_file`；③ 备份必须在事务外；④ 保留 2 份 / 上限 6 份 |
| 启动闸 | 「现场 / 条件 / 处置」逐行判（四条分支 + 兜底 + 两条恒不触发的守卫）；拆两段：`preflight_index_files`（开库前，文件级）＋ `verify_index_identity`（开库后，身份） |
| 备份 | 五步 + 两道闸（`backup-identity-mismatch` / `recovery-candidates-require-attention`）+ 三个尾部闸 |
| 不做的四样 | 四样不做 + 跨族接缝 5 条（租约族 / 回执 / 封条；owner 字段取“保留常量”） |
| 唯一静默组合 | `outcome == "backup_saved" && reason == "healthy"` |
| 文件面 | 独占存量文件 = 无；新增 = `vault_store/recovery.py`（本包只建模块、不接线） |
| import | 按模块路径 import，不经过包顶层 |

## 两处路径陷阱的牙齿

1. **画布文件**：本仓读 `<ws>/canvas.json`；若按 `.stardust/` 子目录拼，指纹恒 `None` ⇒ “备份前后指纹相等”恒成立 ⇒ 闸静默失效。牙齿 `test_canvas_fingerprint_reads_our_workspace_root_canvas_file`：两个位置都放内容不同的画布文件，断言指纹取工作区根那一份。
2. **legacy 救场条件**：本仓旧 JSON 库是 `<ws>/vault.json`。若按 `dirname(index)/assets.json` 拼，救场条件恒假 ⇒ 带历史画布的工作区在第一次开库时被拒。牙齿 `test_gate_does_not_treat_index_sibling_assets_json_as_the_legacy_catalog`。

## 启动闸拆两段

`VaultStore.open()` 里的 `sqlite3.connect` 会把缺失的库文件当场建出来（空文件被写成完整 schema）⇒ 闸若跑在开库之后，“库缺”整族 4 格全部够不到，其中后两格翻成静默放行；`empty-historical-index` 也在同一族里。本文件因此把闸拆成：

- **开库前段** `preflight_index_files(workspace_dir)`：只读文件系统与库外见证/清单（不建库、不开连接），跑在 `VaultStore.open()` 之前；
- **开库后段** `verify_index_identity(store, paths)`：只做要读 `workspace_meta` 的那一格。

两段之间的编排归接线层；`test_opening_the_store_erases_the_missing_index_family` 是这条次序的钉子。库缺用例一律手工写 JSON ＋ 从未开过库的真现场。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import uuid
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import unquote, urlparse

import pytest

from canvas.vault_store import MigrationFailedError, VaultStore
from canvas.vault_store import recovery as recovery_module
from canvas.vault_store.recovery import (
    IDENTITY_KEY,
    MAX_CANVAS_BYTES,
    MAX_METADATA_BYTES,
    MAX_RECOVERY_SNAPSHOTS,
    RETAINED_BACKUPS,
    WRITER_OWNER,
    IndexRecovery,
    RecoveryEvent,
    WorkspaceIndexPaths,
    WorkspaceIndexRecoveryRequiredError,
    canvas_fingerprint,
    canvas_state,
    index_identity,
    preflight_index_files,
    read_manifest,
    read_witness,
    report,
    verify_index_file,
    verify_index_identity,
    workspace_index_paths,
)

# 画布夹具：`{"nodes": []}` 走"能解析"那一支 ⇒ `historical=False`；
# 带 `data.path` 的节点是历史状态的充分条件 (e)。
HISTORICAL_CANVAS: dict[str, Any] = {"nodes": [{"data": {"path": "media/cover.png"}}]}
PLAIN_CANVAS: dict[str, Any] = {"nodes": []}


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


@pytest.fixture
def vault(tmp_path: Path) -> Iterator[tuple[Path, VaultStore, IndexRecovery]]:
    """一个开好的库 + 它的 `IndexRecovery`（未过闸、未绑身份）。

    Why 在 finally 里关库：Windows 上未关的连接会把 `-wal` / `-shm` 锁住，tmp_path 清理会响。
    """
    workspace = tmp_path / "ws"
    store = VaultStore.open(workspace)
    recovery = IndexRecovery(store)
    try:
        yield workspace, store, recovery
    finally:
        store.close()


def _gate(workspace: Path, store: VaultStore) -> WorkspaceIndexPaths:
    """**P6 的接线次序**：开库前段（文件级）→ 开库（P1）→ 开库后段（身份那格）。

    本函数只演示后两跳：真实接线里 `preflight_index_files` 必须跑在 `VaultStore.open()`
    **之前**（这正是它不碰数据库的理由）——见
    `test_opening_the_store_erases_the_missing_index_family` 那条钉子。
    """
    paths = preflight_index_files(workspace)
    verify_index_identity(store, paths)
    return paths


def _bound(vault: tuple[Path, VaultStore, IndexRecovery]) -> tuple[Path, VaultStore, IndexRecovery]:
    """过启动闸 + 绑身份之后的稳态（＝ P6 接线后的正常形状）。"""
    workspace, store, recovery = vault
    _gate(workspace, store)
    recovery.bind()
    return workspace, store, recovery


def _bare_workspace(tmp_path: Path, canvas: Any = PLAIN_CANVAS) -> Path:
    """★★ 一个**从来没开过库**的工作区：没有 store、没有索引文件。

    Why 这一族用例要这么造：P4 的“库缺”现场如果靠“开库 → 关库 → 删文件”来造，
    那是**开库后**才存在的形状；而真实的"库缺"就长这样（第一次开库之前）。
    开库前段不碰数据库 ⇒ 它必须能在这个形状上把整族判完。
    """
    workspace = tmp_path / "ws"
    workspace.mkdir(parents=True, exist_ok=True)
    _write_canvas(workspace, canvas)
    return workspace


def _write_witness(workspace: Path, identity: str) -> Path:
    """手写一份库外见证（形状：`{version, identity}`）。"""
    path = Path(workspace_index_paths(workspace).witness)
    path.write_text(
        json.dumps({"version": 1, "identity": identity}), encoding="utf-8"
    )
    return path


def _write_canvas(workspace: Path, payload: Any) -> Path:
    path = workspace / "canvas.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _target_path(target: str) -> Path:
    """把 `sqlite3.connect` 收到的那一个参数转成路径（只读模式走 `file:` URI）。"""
    if target.startswith("file:"):
        return Path(unquote(urlparse(target).path.lstrip("/")))
    return Path(target)


def _backup_files(workspace: Path) -> list[str]:
    return sorted(
        name
        for name in os.listdir(workspace_index_paths(workspace).recovery_dir)
        if name.startswith("backup-") and name.endswith(".sqlite")
    )


def _write_candidate_marker(workspace: Path, file_name: str, identity: str, owner: str) -> Path:
    """伪造一份"崩在中途"的候选标记（形状：version/identity/file/owner）。"""
    marker = Path(workspace_index_paths(workspace).recovery_dir) / f"candidate-{file_name}.json"
    marker.write_text(
        json.dumps({"version": 1, "identity": identity, "file": file_name, "owner": owner}),
        encoding="utf-8",
    )
    return marker


def _make_orphan_backup(workspace: Path) -> str:
    """造一个"看起来像备份"的孤儿文件（内容无关紧要——它只参与**计数**）。"""
    name = f"backup-{uuid.uuid4()}.sqlite"
    (Path(workspace_index_paths(workspace).recovery_dir) / name).write_bytes(b"not-a-real-backup")
    return name


def _write_manifest(workspace: Path, identity: str, backups: list[dict[str, Any]]) -> Path:
    path = Path(workspace_index_paths(workspace).manifest)
    path.write_text(
        json.dumps({"version": 1, "identity": identity, "backups": backups}), encoding="utf-8"
    )
    return path


def _valid_entry(file_name: str, sha256: str = "a" * 64) -> dict[str, Any]:
    return {"file": file_name, "sha256": sha256, "canvasHash": None, "createdAt": 1}


# ---------------------------------------------------------------------------
# 判据①：见证缺 / 身份不符 / 备份损坏 —— 三条 fail-closed
# ---------------------------------------------------------------------------


def test_missing_index_with_witness_refuses_verified_backup_unavailable(
    tmp_path: Path,
) -> None:
    """库缺 + 见证在（备份不全）⇒ 拒启 `verified-backup-unavailable`。

    ★ 判据① 的一格：现场是**手写 JSON ＋ 从来没开过库**的工作区（如果靠“开库 → 关库 →
    删文件”造，那是开库后才有的形状）⇒ 这一格真的能在 `sqlite3.connect` **之前**判出来。
    """
    workspace = _bare_workspace(tmp_path)
    _write_witness(workspace, str(uuid.uuid4()))
    with pytest.raises(WorkspaceIndexRecoveryRequiredError) as caught:
        preflight_index_files(workspace)
    assert caught.value.reason == "verified-backup-unavailable"


def test_witness_identity_mismatch_refuses_fail_closed(
    vault: tuple[Path, VaultStore, IndexRecovery],
) -> None:
    """身份不符（见证 ≠ 库内身份）⇒ 拒启，且**只能**在开库后段判（要读库内 `workspace_meta`）。

    这一格走的是读库内身份那一跳抛出的内层 `Error`
    ⇒ 被兜底翻成 **`index-preflight-failed`**，
    内层 reason 落进 `detail`（`safeDetail`）。
    """
    workspace, store, recovery = _bound(vault)
    paths = workspace_index_paths(workspace)
    Path(paths.witness).write_text(
        json.dumps({"version": 1, "identity": str(uuid.uuid4())}), encoding="utf-8"
    )
    preflight = preflight_index_files(workspace)  # 文件级看不出问题 ⇒ 交给开库后段
    with pytest.raises(WorkspaceIndexRecoveryRequiredError) as caught:
        verify_index_identity(store, preflight)
    assert caught.value.reason == "index-preflight-failed"
    assert "database-identity-mismatch" in str(caught.value)


def test_corrupt_witness_json_refuses_via_the_index_preflight_failed_backstop(
    tmp_path: Path,
) -> None:
    """见证 JSON 坏 ⇒ 裸异常被兜底翻成 `index-preflight-failed`。

    ★ 这一条是"拒启类型的保证"：没有兜底，`JSON.parse` 的 SyntaxError 会以**裸异常**
    穿出去，而"拒启 ⇒ 就让它抛 ⇒ `entry.main` 翻成人话"这条约定依赖这个类型。
    ★ 它跑在开库前段 ⇒ 见证坏掉的工作区**连库都不会被建出来**。
    """
    workspace = _bare_workspace(tmp_path)
    Path(workspace_index_paths(workspace).witness).write_text("{ not json", encoding="utf-8")
    with pytest.raises(WorkspaceIndexRecoveryRequiredError) as caught:
        preflight_index_files(workspace)
    assert caught.value.reason == "index-preflight-failed"


def test_oversized_witness_refuses_via_the_backstop(tmp_path: Path) -> None:
    """见证超 `MAX_METADATA_BYTES`（64 KiB）⇒ `recovery-metadata-too-large` ⇒ 兜底拒启。"""
    workspace = _bare_workspace(tmp_path)
    Path(workspace_index_paths(workspace).witness).write_text(
        "x" * (MAX_METADATA_BYTES + 1), encoding="utf-8"
    )
    with pytest.raises(WorkspaceIndexRecoveryRequiredError) as caught:
        preflight_index_files(workspace)
    assert caught.value.reason == "index-preflight-failed"
    assert "recovery-metadata-too-large" in str(caught.value)


def test_broken_retained_backup_refuses_fail_closed(
    vault: tuple[Path, VaultStore, IndexRecovery],
) -> None:
    """备份损坏 ⇒ 拒启（一条坏的锚点不能当"救场材料"）。

    校验顺序：先 `verify_index_file(retained, identity, full_check=True)` 再比 `digest`。
    这里把锚点文件头改成非数据库字节 ⇒ 打开即抛 ⇒ 被备份的 catch 接住 ⇒ `index-salvage-failed`。
    """
    workspace, _store, recovery = _bound(vault)
    entry = recovery.preserve(strict=True)
    assert entry is not None
    target = Path(workspace_index_paths(workspace).recovery_dir) / entry.file
    target.write_bytes(b"definitely-not-a-sqlite-file" + os.urandom(64))
    # 凑到上限：`MAX_RECOVERY_SNAPSHOTS` 份才会走"先验锚点"那一步
    while len(_backup_files(workspace)) < MAX_RECOVERY_SNAPSHOTS:
        _make_orphan_backup(workspace)
    with pytest.raises(WorkspaceIndexRecoveryRequiredError) as caught:
        recovery.preserve(strict=True)
    assert caught.value.reason == "index-salvage-failed"


def test_verify_refuses_a_backup_whose_identity_is_not_ours(
    vault: tuple[Path, VaultStore, IndexRecovery],
) -> None:
    """备份损坏的另一支：`verify_index_file` 对"身份不是我们的"备份 fail-closed。

    直接建一个**结构完好**的库文件（身份键写成别人）⇒ 唯一的失败原因只可能是身份
    （`database-identity-mismatch`）——这条把"库坏"与"身份错"分开钉。
    """
    _workspace, _store, recovery = _bound(vault)
    foreign = Path(vault[0]) / "foreign.sqlite"
    connection = sqlite3.connect(foreign)
    connection.execute("CREATE TABLE workspace_meta (key TEXT PRIMARY KEY, value TEXT)")
    connection.execute(
        "INSERT INTO workspace_meta (key, value) VALUES (?, ?)", (IDENTITY_KEY, str(uuid.uuid4()))
    )
    connection.commit()
    connection.close()
    with pytest.raises(recovery_module.IndexRecoveryFault) as caught:
        verify_index_file(str(foreign), recovery.identity or "", full_check=True)
    assert caught.value.reason == "database-identity-mismatch"


def test_verify_refuses_a_missing_backup_file(tmp_path: Path) -> None:
    """`backup-file-missing`——第一条 fail-closed。"""
    with pytest.raises(recovery_module.IndexRecoveryFault) as caught:
        verify_index_file(str(tmp_path / "nope.sqlite"), str(uuid.uuid4()), full_check=True)
    assert caught.value.reason == "backup-file-missing"


def test_verify_refuses_a_backup_with_sidecars(tmp_path: Path) -> None:
    """`backup-has-unverified-sidecars`：备份旁边挂着 `-wal` ⇒ 没验全。"""
    file = tmp_path / "backup.sqlite"
    file.write_bytes(b"")
    (tmp_path / "backup.sqlite-wal").write_bytes(b"")
    with pytest.raises(recovery_module.IndexRecoveryFault) as caught:
        verify_index_file(str(file), str(uuid.uuid4()), full_check=True)
    assert caught.value.reason == "backup-has-unverified-sidecars"


# ---------------------------------------------------------------------------
# 判据②：`VACUUM INTO` 出的备份能过 `verifyDatabase`
# ---------------------------------------------------------------------------


def test_vacuum_into_backup_passes_verification_and_matches_its_checksum(
    vault: tuple[Path, VaultStore, IndexRecovery],
) -> None:
    """备份本体能被独立验证：`verifyDatabase(target, identity, true, true)`。

    四件一起钉：① 文件真的落盘；② `verify_index_file(full_check=True, normalize_backup=True)`
    不抛；③ manifest 里的 `sha256` == 文件真实 sha256；④ `canvasHash` 记的是画布指纹。
    """
    workspace, _store, recovery = _bound(vault)
    _write_canvas(workspace, PLAIN_CANVAS)
    entry = recovery.preserve(strict=True)
    assert entry is not None
    target = Path(workspace_index_paths(workspace).recovery_dir) / entry.file
    assert target.is_file()
    verify_index_file(str(target), recovery.identity or "", full_check=True, normalize_backup=True)
    assert entry.sha256 == _sha256_file(target)
    assert entry.canvas_hash == canvas_fingerprint(str(workspace))
    manifest = read_manifest(workspace_index_paths(workspace))
    assert manifest is not None and [item.file for item in manifest.backups] == [entry.file]


# ---------------------------------------------------------------------------
# 判据③：「备份必须在事务外」
# ---------------------------------------------------------------------------


def test_backing_up_inside_an_open_transaction_raises_cannot_back_up_open_transaction(
    vault: tuple[Path, VaultStore, IndexRecovery],
) -> None:
    """在事务里备份 ⇒ 抛（`if (db.inTransaction) throw`）。

    两层形状：内层 reason 是 `cannot-back-up-open-transaction`（进 `detail`），
    外层对外抛的是 **`index-salvage-failed`**（strict 路）。
    """
    _workspace, store, recovery = _bound(vault)
    with store.write_transaction():
        with pytest.raises(WorkspaceIndexRecoveryRequiredError) as caught:
            recovery.preserve(strict=True)
    assert caught.value.reason == "index-salvage-failed"
    assert "cannot-back-up-open-transaction" in str(caught.value)


def test_the_non_strict_path_is_swallowed_when_the_index_is_healthy(
    vault: tuple[Path, VaultStore, IndexRecovery],
) -> None:
    """非 strict（＝ `dispose` 那一跳）在库健康时**只喊不抛**，返回 `None`。

判断条件是 `if (options.strict || reason !== "healthy") fail(...)` ⇒ 非 strict 且
    库健康时失败被吞（但 `report(outcome="backup_failed")` 已经喊过，不是静默）。
    """
    _workspace, store, recovery = _bound(vault)
    with store.write_transaction():
        assert recovery.preserve() is None


def test_no_manifest_is_written_when_the_backup_fails_verification(
    vault: tuple[Path, VaultStore, IndexRecovery],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """备份没验过 ⇒ **不写 manifest**（一个验不过的备份不许进清单）。"""
    workspace, _store, recovery = _bound(vault)

    def _boom(*_args: Any, **_kwargs: Any) -> None:
        raise recovery_module.IndexRecoveryFault("backup-integrity-failed")

    monkeypatch.setattr(recovery_module, "verify_index_file", _boom)
    assert recovery.preserve() is None
    assert not Path(workspace_index_paths(workspace).manifest).exists()
    # 失败且库健康 ⇒ 半截产物（target 与候选标记）必须被清掉
    assert _backup_files(workspace) == []


# ---------------------------------------------------------------------------
# 判据④：保留 2 份 / 上限 6 份
# ---------------------------------------------------------------------------


def test_the_two_snapshot_constants_have_expected_values() -> None:
    """常量：保留 2 / 上限 6 / 画布 16 MiB / 元数据 64 KiB。

    ★ `MAX_RECOVERY_SNAPSHOTS` **不许**误设成 2：
    上限成了 2，第三份备份起就再也开不了口。
    """
    assert RETAINED_BACKUPS == 2
    assert MAX_RECOVERY_SNAPSHOTS == 6
    assert MAX_CANVAS_BYTES == 16 * 1024 * 1024
    assert MAX_METADATA_BYTES == 64 * 1024


def test_manifest_keeps_exactly_two_backups_and_prunes_the_rest(
    vault: tuple[Path, VaultStore, IndexRecovery],
) -> None:
    """跑四轮备份 ⇒ 盘上恰好留 2 份（`[verified, ...previous].slice(0, RETAINED_BACKUPS)`）。

    ⚠️ 不许拿"按文件名排序"当时间序（备份文件名是随机 uuid）——那是掷硬币，不是判据。
    要比的是：**manifest 的顺序 = `[最新, 次新]`**，且盘上那两份**恰好就是** manifest 里那两份。
    """
    workspace, _store, recovery = _bound(vault)
    entries = [recovery.preserve(strict=True) for _ in range(4)]
    assert all(entry is not None for entry in entries)
    assert len(_backup_files(workspace)) == RETAINED_BACKUPS
    manifest = read_manifest(workspace_index_paths(workspace))
    assert manifest is not None
    assert [item.file for item in manifest.backups] == [entries[-1].file, entries[-2].file]
    assert sorted(item.file for item in manifest.backups) == sorted(_backup_files(workspace))


def test_the_ceiling_requires_a_manifest_anchor_before_pruning(
    vault: tuple[Path, VaultStore, IndexRecovery],
) -> None:
    """到上限且**没有 manifest** ⇒ `recovery-manifest-required-before-pruning`。"""
    workspace, _store, recovery = _bound(vault)
    for _ in range(MAX_RECOVERY_SNAPSHOTS):
        _make_orphan_backup(workspace)
    with pytest.raises(WorkspaceIndexRecoveryRequiredError) as caught:
        recovery.preserve(strict=True)
    assert "recovery-manifest-required-before-pruning" in str(caught.value)


def test_the_ceiling_prunes_orphans_through_their_candidate_markers(
    vault: tuple[Path, VaultStore, IndexRecovery],
) -> None:
    """★ 上限闸能把"崩在中途的孤儿备份"清掉——**这就是 `owner` 字段二选一取（甲）的牙齿**。

    候选标记的 `owner` 若被省掉，`typeof marker.owner === "string"`
    恒假 ⇒ `candidates.set(...)` 永不执行 ⇒ 孤儿备份永远清不掉 ⇒ 上限闸（6）永久开口。
    本用例：1 份真备份（在 manifest 里）+ 5 个带候选标记的孤儿 = 6 份 ⇒ 下一次备份必须
    **先把 5 个孤儿清掉**再继续，而不是抛 `recovery-candidates-require-attention`。
    """
    workspace, _store, recovery = _bound(vault)
    entry = recovery.preserve(strict=True)
    assert entry is not None
    identity = recovery.identity or ""
    orphans = [_make_orphan_backup(workspace) for _ in range(MAX_RECOVERY_SNAPSHOTS - 1)]
    markers = [_write_candidate_marker(workspace, name, identity, WRITER_OWNER) for name in orphans]
    assert len(_backup_files(workspace)) == MAX_RECOVERY_SNAPSHOTS

    second = recovery.preserve(strict=True)
    assert second is not None
    survivors = _backup_files(workspace)
    assert len(survivors) == RETAINED_BACKUPS
    assert not set(survivors) & set(orphans)
    assert not any(marker.exists() for marker in markers)


def test_the_ceiling_refuses_when_orphans_cannot_be_cleaned(
    vault: tuple[Path, VaultStore, IndexRecovery],
) -> None:
    """清完候选**仍有** ≥ 上限 ⇒ `recovery-candidates-require-attention`。

    无标记的孤儿不在清洗集里（那四个条件一个都不满足）⇒ 闸 2 开口 ⇒ 只喊不硬来。
    """
    workspace, _store, recovery = _bound(vault)
    assert recovery.preserve(strict=True) is not None
    for _ in range(MAX_RECOVERY_SNAPSHOTS - 1):
        _make_orphan_backup(workspace)
    assert len(_backup_files(workspace)) == MAX_RECOVERY_SNAPSHOTS
    with pytest.raises(WorkspaceIndexRecoveryRequiredError) as caught:
        recovery.preserve(strict=True)
    assert "recovery-candidates-require-attention" in str(caught.value)


def test_a_candidate_marker_without_an_owner_is_not_cleanable(
    vault: tuple[Path, VaultStore, IndexRecovery],
) -> None:
    """（甲）案的**读侧**牙齿：`owner` 不是字符串的候选标记**不进清洗集**（typeof 子句）。

    `owner` 条件取"二选一写死"。（甲）的代价钉在这里：这种孤儿清不掉，
    最后被闸 2 挡住 —— 正是"门禁看着在、其实没接上"的反面：**看着挡住了，是它真挡住了**。
    要改成（乙）（把条件换成 `identity` + `file` 两条件式）时，本条与
    `test_writer_owner_is_written_into_candidate_markers` **一起改**，不许只改一半。
    """
    workspace, _store, recovery = _bound(vault)
    assert recovery.preserve(strict=True) is not None
    orphan = _make_orphan_backup(workspace)
    marker = (
        Path(workspace_index_paths(workspace).recovery_dir) / f"candidate-{orphan}.json"
    )
    marker.write_text(
        json.dumps({"version": 1, "identity": recovery.identity, "file": orphan}),
        encoding="utf-8",
    )
    while len(_backup_files(workspace)) < MAX_RECOVERY_SNAPSHOTS:
        _make_orphan_backup(workspace)
    with pytest.raises(WorkspaceIndexRecoveryRequiredError) as caught:
        recovery.preserve(strict=True)
    assert "recovery-candidates-require-attention" in str(caught.value)
    assert marker.exists(), "认不出的候选标记被动了——那（甲）的 typeof 子句就名存实亡了"
    assert os.path.exists(Path(workspace_index_paths(workspace).recovery_dir) / orphan)


def test_backup_identity_mismatch_gate_refuses(
    vault: tuple[Path, VaultStore, IndexRecovery],
) -> None:
    """闸 1：manifest 在、身份不符 ⇒ `backup-identity-mismatch`。"""
    workspace, _store, recovery = _bound(vault)
    _write_manifest(workspace, str(uuid.uuid4()), [])
    with pytest.raises(WorkspaceIndexRecoveryRequiredError) as caught:
        recovery.preserve(strict=True)
    assert "backup-identity-mismatch" in str(caught.value)


# ---------------------------------------------------------------------------
# 判据⑤：启动闸 —— **拆两段**（开库前＝文件级 / 开库后＝身份那格）

# 次序：开库前段在 `VaultStore.open()` **之前**跑。它内部只有一跳要读库内数据
# （身份那一跳）——那一跳进 **`verify_index_identity`**，其余全进
# **`preflight_index_files`**。两段之间的编排归 P6。
# ---------------------------------------------------------------------------


def test_gate_allows_when_index_and_witness_agree(
    vault: tuple[Path, VaultStore, IndexRecovery],
) -> None:
    """**库在 + 见证在** ⇒ 两段都放行（`return paths`）。"""
    workspace, store, recovery = _bound(vault)
    paths = _gate(workspace, store)
    assert paths.index == workspace_index_paths(workspace).index
    assert paths == recovery.paths


def test_gate_allows_a_non_empty_index_without_a_witness(
    tmp_path: Path,
) -> None:
    """库在 + 见证缺 + 非空 ⇒ **放行**（那个 `if (existing)` 之后无条件 return）。

    ★ 见证缺 ⇒ **连开库后段都不用跑**（没有要比的身份）——整格在开库前段就判完。
    """
    workspace = _bare_workspace(tmp_path)
    index = Path(workspace_index_paths(workspace).index)
    connection = sqlite3.connect(index)
    try:
        connection.execute("CREATE TABLE assets(id TEXT)")
        connection.commit()
    finally:
        connection.close()
    assert preflight_index_files(workspace) is not None


def test_gate_refuses_an_empty_historical_index(tmp_path: Path) -> None:
    """★★ 库在 + 见证缺 + **0 字节** + 画布"历史状态" ⇒ 拒启 `empty-historical-index`。

    ★ 判据① 里最贵的一格：闸若跑在开库之后它**够不到**——`VaultStore.open()` 里的 `sqlite3.connect`
    会把这个 0 字节文件当场写成完整 schema ⇒ `existing.size === 0` 恒假 ⇒
    **整格静默放行**（索引被清空的历史工作区被判成"第一次开库"）。
    跑在开库**之前**，判据只有 `os.lstat` 的一个 size。
    """
    workspace = _bare_workspace(tmp_path, HISTORICAL_CANVAS)
    index = Path(workspace_index_paths(workspace).index)
    index.write_bytes(b"")
    with pytest.raises(WorkspaceIndexRecoveryRequiredError) as caught:
        preflight_index_files(workspace)
    assert caught.value.reason == "empty-historical-index"
    assert index.stat().st_size == 0, "开库前段碰过库文件了（它必须只读文件系统）"


def test_gate_allows_an_empty_index_when_the_canvas_has_no_history(
    tmp_path: Path,
) -> None:
    """同一个空文件，画布**不是**历史状态 ⇒ 放行（那个 `&&`）。"""
    workspace = _bare_workspace(tmp_path, PLAIN_CANVAS)
    Path(workspace_index_paths(workspace).index).write_bytes(b"")
    assert preflight_index_files(workspace) is not None


def test_the_pre_open_phase_never_touches_the_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★★ **判据① 的机制**：开库前段只读文件系统——一个 `sqlite3.connect` 都不发。

    改坏了怎么红：把 `preflight_index_files` 写成"先 connect 再判"（那正是 P4 的次序缺口）
    ⇒ `sqlite3.connect` 被记下来、0 字节的库被写成完整 schema，两条断言都红。
    """
    workspace = _bare_workspace(tmp_path, HISTORICAL_CANVAS)
    index = Path(workspace_index_paths(workspace).index)
    index.write_bytes(b"")
    attempted: list[str] = []
    real_connect = sqlite3.connect

    def _spy(*args: Any, **kwargs: Any) -> Any:
        attempted.append(str(args[0]) if args else "")
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", _spy)
    with pytest.raises(WorkspaceIndexRecoveryRequiredError) as caught:
        preflight_index_files(workspace)
    assert caught.value.reason == "empty-historical-index"
    assert attempted == [], f"开库前段开了连接：{attempted}"
    assert index.stat().st_size == 0


def test_the_pre_open_phase_leaves_a_missing_index_missing(tmp_path: Path) -> None:
    """★★ 同一条要求的另一半：**库缺**必须是"库缺"——开库前段不许把它建出来。

    若闸跑在开库之后：`VaultStore.open()` 一进 `sqlite3.connect` 就把文件建出来（空文件 → 完整 schema），
    「库缺」这个前提当场消失（见下一条钉子）。开库前段跑在它之前 ⇒ 前提还在。
    """
    workspace = _bare_workspace(tmp_path)
    index = Path(workspace_index_paths(workspace).index)
    assert not index.exists()
    assert preflight_index_files(workspace) is not None
    assert not index.exists(), "开库前段把库文件建出来了"


def test_opening_the_store_erases_the_missing_index_family(tmp_path: Path) -> None:
    """★★ **次序缺口的钉子**：`VaultStore.open()` 会把"库缺"这个前提抹掉。

    本用例钉的就是"开库前段必须跑在 `open()` 之前"这条**因果**：同一个工作区，
    开库前 `os.lstat(index)` 是 `None`；开库后它已经是一个完整 schema 的库 ⇒
    再跑开库前段时，`verified-backup-unavailable` / `index-sidecars-require-recovery` /
    `index-restore-confirmation-required` / `historical-index-missing` 四格全部够不到
    （其中后两格还会翻成**静默放行**）。P4 与 P6 的接线次序即这条因果。
    """
    workspace = _bare_workspace(tmp_path)
    index = Path(workspace_index_paths(workspace).index)
    assert not index.exists()
    store = VaultStore.open(workspace)
    try:
        assert index.exists() and index.stat().st_size > 0, (
            "`sqlite3.connect` 没把库文件建出来？那这条次序缺口就不成立了——"
            "先复核 `store.py` 的开库动作，再决定这段注释还要不要留"
        )
    finally:
        store.close()


def test_a_foreign_schema_index_dies_inside_migrations_before_any_gate_can_run(
    tmp_path: Path,
) -> None:
    """★ **次序缺口的另一半（判据②）：外来 schema 撞表 —— 闸拆两段治不了它**。

    这一格要的是"库内 schema 是不是我们的"，而读库内 schema 只能靠**连接**：
    - 开库前段不碰数据库（判据① 的机制）⇒ 它看不出这是别人的库（**文件级**只看到"库在 ＋
      见证在"）；
    - `VaultStore.open()` 当场跑迁移 ⇒ 别人的 `assets` 表把迁移 1 撞死 ⇒ 开库后段根本没机会跑。

    ⇒ 这一格由存储层的属主校验接住（归属校验归 P1：`store.py` 的 `assert_index_ownership`，跑在
    `apply_pragmas()` 之前、写任何东西之前）。判据：① 抛 `MigrationFailedError` ＋ marker
    `[workspace_database_not_ours]`；② 别人的库**一个字节没变**（size ＋ sha256 前后相同），
    **没有**那张空的 `schema_version`。
    （闸拆两段仍然治不了这一格 —— 拒它的不是闸，是 `run_migrations` 的第一句。
    撤法＝删掉 `store.py` 的 `assert_index_ownership` 调用，两条断言一起退回去。）
    """
    workspace = _bare_workspace(tmp_path)
    index = Path(workspace_index_paths(workspace).index)
    connection = sqlite3.connect(index)
    try:
        connection.execute("CREATE TABLE assets(id TEXT)")
        connection.execute("INSERT INTO assets VALUES ('theirs')")
        connection.commit()
    finally:
        connection.close()
    _write_witness(workspace, str(uuid.uuid4()))  # 见证在 ⇒ 身份那格本该由开库后段接
    assert preflight_index_files(workspace) is not None  # 文件级看不出问题
    before = (index.stat().st_size, hashlib.sha256(index.read_bytes()).hexdigest())
    with pytest.raises(MigrationFailedError) as caught:
        VaultStore.open(workspace)
    assert "[workspace_database_not_ours]" in str(caught.value)
    after = (index.stat().st_size, hashlib.sha256(index.read_bytes()).hexdigest())
    assert after == before, "别人的库被写过了（size/sha256 有一项变了）"
    # 取证回读一律 immutable=1（只读打开 WAL 库也会动 -shm 的 mtime）
    connection = sqlite3.connect(
        "file:" + index.as_posix() + "?immutable=1", uri=True
    )
    try:
        tables = sorted(
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        )
        assert tables == ["assets"], (
            "空 schema_version 就是这一格'写脏了别人的库'的物证 —— 它不该再出现"
        )
        assert connection.execute("SELECT * FROM assets").fetchall() == [("theirs",)]
    finally:
        connection.close()


def test_gate_refuses_when_a_backup_identity_disagrees_with_the_witness(
    tmp_path: Path,
) -> None:
    """库缺 + 见证在 + manifest 身份不符 ⇒ `verified-backup-unavailable`。

    ★ 判据① 的一格（**手写 JSON、从未开库**）——「库缺 + 库外有两份见证材料」这个组合
    在开库前段就能判完，一个连接都不用开。
    """
    workspace = _bare_workspace(tmp_path)
    _write_witness(workspace, str(uuid.uuid4()))
    _write_manifest(workspace, str(uuid.uuid4()), [])
    with pytest.raises(WorkspaceIndexRecoveryRequiredError) as caught:
        preflight_index_files(workspace)
    assert caught.value.reason == "verified-backup-unavailable"


def test_gate_refuses_when_index_sidecars_are_present(tmp_path: Path) -> None:
    """库缺 + 见证/清单一致 + 侧车在 ⇒ `index-sidecars-require-recovery`。"""
    workspace = _bare_workspace(tmp_path)
    paths = workspace_index_paths(workspace)
    identity = str(uuid.uuid4())
    _write_witness(workspace, identity)
    _write_manifest(workspace, identity, [])
    Path(paths.index + "-wal").write_bytes(b"")
    with pytest.raises(WorkspaceIndexRecoveryRequiredError) as caught:
        preflight_index_files(workspace)
    assert caught.value.reason == "index-sidecars-require-recovery"


def test_gate_refuses_restore_without_human_confirmation(tmp_path: Path) -> None:
    """库缺 + 见证/清单一致（全在、无侧车）⇒ `index-restore-confirmation-required`。

    ★ 闸若跑在开库之后，这一格降级成 `index-preflight-failed`（开库把它变成"库在 + 身份不符"）；
    跑在开库之前才走到**自己那个 reason**——"要求人工确认恢复"这个信号不丢。
    """
    workspace = _bare_workspace(tmp_path)
    identity = str(uuid.uuid4())
    _write_witness(workspace, identity)
    _write_manifest(workspace, identity, [])
    with pytest.raises(WorkspaceIndexRecoveryRequiredError) as caught:
        preflight_index_files(workspace)
    assert caught.value.reason == "index-restore-confirmation-required"


def test_gate_refuses_a_historical_workspace_without_the_legacy_catalog(
    tmp_path: Path,
) -> None:
    """库缺 + 见证缺 + 历史画布 + **无**旧 JSON 库 ⇒ `historical-index-missing`。

    ★ 判据① 的另一格"静默放行"：开库会把"库缺"抹掉 ⇒ 这一格**放行**，
    索引丢了的工作区会被判成"第一次开库"。
    """
    workspace = _bare_workspace(tmp_path, HISTORICAL_CANVAS)
    assert not (workspace / "vault.json").exists()
    with pytest.raises(WorkspaceIndexRecoveryRequiredError) as caught:
        preflight_index_files(workspace)
    assert caught.value.reason == "historical-index-missing"


def test_gate_allows_a_historical_workspace_when_the_legacy_catalog_is_present(
    tmp_path: Path,
) -> None:
    """★ **旧 JSON 库在是"救场条件"**，不是判罪条件（`!legacy` 那一支）。

    方向写反 ⇒ 带历史画布的工作区在第一次开库时被拒之门外。
    """
    workspace = _bare_workspace(tmp_path, HISTORICAL_CANVAS)
    (workspace / "vault.json").write_text('{"assets": []}', encoding="utf-8")
    assert preflight_index_files(workspace) is not None


def test_gate_does_not_treat_index_sibling_assets_json_as_the_legacy_catalog(
    tmp_path: Path,
) -> None:
    """★★ **路径陷阱的牙齿**：旧 JSON 库在本仓的位置（`<ws>/vault.json`），不是
    `<ws>/.stardust/assets.json`。

    造法：只放 `.stardust/` 那个位置的文件 ⇒ 救场不成立 ⇒ 拒启；再放本仓位置那个 ⇒ 放行。
    按 `.stardust/` 拼路径的实现在第一条上就会红（"恒不触发"）。
    """
    workspace = _bare_workspace(tmp_path, HISTORICAL_CANVAS)
    legacy_at_index_sibling = (
        Path(workspace_index_paths(workspace).index).parent / "assets.json"
    )
    legacy_at_index_sibling.write_text('{"assets": []}', encoding="utf-8")
    with pytest.raises(WorkspaceIndexRecoveryRequiredError) as caught:
        preflight_index_files(workspace)
    assert caught.value.reason == "historical-index-missing"
    (workspace / "vault.json").write_text('{"assets": []}', encoding="utf-8")
    assert preflight_index_files(workspace) is not None


def test_gate_refuses_a_historical_workspace_with_plugin_history_even_with_a_legacy_catalog(
    tmp_path: Path,
) -> None:
    """`state.historical && (!legacy || state.pluginHistory)` ⇒ 插件历史一票否决。"""
    workspace = _bare_workspace(
        tmp_path, {"nodes": [{"data": {"pluginId": "plugin-alpha"}, "assetId": "asset-1"}]}
    )
    (workspace / "vault.json").write_text('{"assets": []}', encoding="utf-8")
    with pytest.raises(WorkspaceIndexRecoveryRequiredError) as caught:
        preflight_index_files(workspace)
    assert caught.value.reason == "historical-index-missing"


def test_gate_allows_when_nothing_is_missing(tmp_path: Path) -> None:
    """库缺 + 见证缺 + 非历史 ⇒ 放行——第一次开库的正常形状。"""
    workspace = _bare_workspace(tmp_path, PLAIN_CANVAS)
    assert preflight_index_files(workspace) is not None


def test_gate_never_opens_a_second_connection_to_the_index(
    vault: tuple[Path, VaultStore, IndexRecovery],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """★ 索引一律走 store 那一条连接，**两段都不开新连接**（D4）。

    另开一条连接读索引会多出一条不与 store 共享事务视图的通道；
    本仓只有一个 store 实例 ⇒ 开库前段只读文件系统
    （它是**拆出来的**那一半，见 `test_the_pre_open_phase_never_touches_the_database`），
    身份那格改由 store 的连接上读（下面这条用例）。
    """
    workspace, store, _recovery = _bound(vault)
    opened: list[str] = []
    real_connect = sqlite3.connect

    def _spy(*args: Any, **kwargs: Any) -> Any:
        opened.append(str(args[0]) if args else "")
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", _spy)
    paths = preflight_index_files(workspace)
    verify_index_identity(store, paths)
    assert opened == []


def test_the_post_open_phase_reads_the_identity_off_the_store_connection(
    vault: tuple[Path, VaultStore, IndexRecovery],
) -> None:
    """开库后段**只读库内那一格**（`workspace_meta` 的身份键），别的什么都不做。

    造法：把库内身份换掉（`UPDATE`），见证不动 ⇒ 开库前段放行、开库后段拒启。
    """
    workspace, store, _recovery = _bound(vault)
    paths = preflight_index_files(workspace)
    assert paths.index, "开库前段该把路径交出来"
    with store.write_transaction():
        store._connection.execute(
            "UPDATE workspace_meta SET value=? WHERE key=?", (str(uuid.uuid4()), IDENTITY_KEY)
        )
    with pytest.raises(WorkspaceIndexRecoveryRequiredError) as caught:
        verify_index_identity(store, paths)
    assert caught.value.reason == "index-preflight-failed"
    assert "database-identity-mismatch" in str(caught.value)


def test_the_post_open_phase_is_a_no_op_without_a_witness(
    vault: tuple[Path, VaultStore, IndexRecovery],
) -> None:
    """见证缺 ⇒ 开库后段**没有要比的东西**，直接返回（`else if` 那半）。

    这是"库在 + 见证缺"那一格的收口：这一格同样不查库内身份（`identity` 为空就不进
    `verifyDatabase`），免得"第一次开库"被自己的空身份拦下。
    """
    workspace, store, _recovery = _bound(vault)
    os.remove(workspace_index_paths(workspace).witness)
    paths = preflight_index_files(workspace)
    assert verify_index_identity(store, paths) is None


# ---------------------------------------------------------------------------
# 绑身份 / 开库后再验
# ---------------------------------------------------------------------------


def test_bind_writes_the_identity_into_the_database_and_the_witness(
    vault: tuple[Path, VaultStore, IndexRecovery],
) -> None:
    """`bindWorkspaceIndex`：库内 `INSERT OR IGNORE` + 库外见证。"""
    workspace, store, recovery = _bound(vault)
    paths = workspace_index_paths(workspace)
    identity = index_identity(store)
    assert identity is not None and identity == recovery.identity
    assert read_witness(paths) == identity
    assert json.loads(Path(paths.witness).read_text(encoding="utf-8")) == {
        "version": 1,
        "identity": identity,
    }


def test_bind_is_idempotent_and_tolerates_an_existing_witness(
    vault: tuple[Path, VaultStore, IndexRecovery],
) -> None:
    """`bind` 可以被调两次（接线里会在 `AssetStore.init()` 与 `ensureVault` 各调一次）。"""
    workspace, _store, recovery = _bound(vault)
    identity = recovery.identity
    recovery.bind()
    assert recovery.identity == identity
    assert read_witness(workspace_index_paths(workspace)) == identity


def test_assert_opened_refuses_when_the_witness_changed_underneath(
    vault: tuple[Path, VaultStore, IndexRecovery],
) -> None:
    """`assertOpenedWorkspaceIndex` ⇒ 兜底 `index-identity-changed-during-open`。"""
    workspace, _store, recovery = _bound(vault)
    Path(workspace_index_paths(workspace).witness).write_text(
        json.dumps({"version": 1, "identity": str(uuid.uuid4())}), encoding="utf-8"
    )
    with pytest.raises(WorkspaceIndexRecoveryRequiredError) as caught:
        recovery.assert_opened()
    assert caught.value.reason == "index-identity-changed-during-open"


def test_assert_opened_refuses_when_the_index_disappeared_during_open(
    vault: tuple[Path, VaultStore, IndexRecovery],
) -> None:
    """库在开的过程中消失 ⇒ `index-disappeared-during-open` ⇒ 拒启。"""
    workspace, store, recovery = _bound(vault)
    store.close()
    os.remove(workspace_index_paths(workspace).index)
    with pytest.raises(WorkspaceIndexRecoveryRequiredError) as caught:
        recovery.assert_opened()
    assert caught.value.reason == "index-identity-changed-during-open"


# ---------------------------------------------------------------------------
# 判据⑥：备份前后画布指纹必须相等（用本仓 `<ws>/canvas.json`）
# ---------------------------------------------------------------------------


def test_canvas_fingerprint_reads_our_workspace_root_canvas_file(
    vault: tuple[Path, VaultStore, IndexRecovery],
) -> None:
    """★★ **画布文件的牙齿**：指纹取 `<ws>/canvas.json`，不是 `<ws>/.stardust/canvas.json`。

    两个位置都放文件、内容不同 ⇒ 按 `.stardust/` 拼路径的实现会取到 `.stardust/` 那一份（或 `null`），
    本用例当场红。这条闸一失效，「备份前后指纹相等」就恒成立（`null == null`）。
    """
    workspace, _store, recovery = _bound(vault)
    ours = _write_canvas(workspace, PLAIN_CANVAS)
    theirs = workspace / ".stardust" / "canvas.json"
    theirs.write_text(json.dumps(HISTORICAL_CANVAS), encoding="utf-8")
    fingerprint = canvas_fingerprint(str(workspace))
    assert fingerprint == _sha256_file(ours)
    assert fingerprint != _sha256_file(theirs)
    entry = recovery.preserve(strict=True)
    assert entry is not None and entry.canvas_hash == fingerprint


def test_a_missing_canvas_file_means_a_null_fingerprint(
    vault: tuple[Path, VaultStore, IndexRecovery],
) -> None:
    """文件不在 ⇒ 指纹 `null`；备份条目照样写 `canvasHash: null`。"""
    workspace, _store, recovery = _bound(vault)
    assert canvas_fingerprint(str(workspace)) is None
    entry = recovery.preserve(strict=True)
    assert entry is not None and entry.canvas_hash is None
    manifest = read_manifest(workspace_index_paths(workspace))
    assert manifest is not None and manifest.backups[0].canvas_hash is None


def test_a_canvas_change_during_the_backup_refuses(
    vault: tuple[Path, VaultStore, IndexRecovery],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """备份期间画布变了 ⇒ `canvas-changed-during-backup`。

    造法：让第二次（备份后那次）指纹读到一个不同的值——这正是用户在我们备份的那一瞬间
    改画布时的信号：**这份备份与画布不再对得上**。
    """
    workspace, _store, recovery = _bound(vault)
    _write_canvas(workspace, PLAIN_CANVAS)
    calls: list[str] = []

    def _flaky(root: str) -> str | None:
        calls.append(root)
        return "before" if len(calls) == 1 else "after"

    monkeypatch.setattr(recovery_module, "canvas_fingerprint", _flaky)
    with pytest.raises(WorkspaceIndexRecoveryRequiredError) as caught:
        recovery.preserve(strict=True)
    assert "canvas-changed-during-backup" in str(caught.value)
    assert calls  # 指纹真的被读过两次（不是"两边都是 null 所以相等"）


def test_the_two_fingerprint_reads_happen_around_the_vacuum(
    vault: tuple[Path, VaultStore, IndexRecovery],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """指纹在 `VACUUM INTO` **前后各取一次**，而不是一次读两遍。"""
    workspace, _store, recovery = _bound(vault)
    _write_canvas(workspace, PLAIN_CANVAS)
    order: list[str] = []
    real_fingerprint = recovery_module.canvas_fingerprint
    real_connect = sqlite3.connect

    def _fingerprint(root: str) -> str | None:
        order.append("fingerprint")
        return real_fingerprint(root)

    def _connect(*args: Any, **kwargs: Any) -> Any:
        order.append("vacuum")
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(recovery_module, "canvas_fingerprint", _fingerprint)
    monkeypatch.setattr(sqlite3, "connect", _connect)
    assert recovery.preserve(strict=True) is not None
    # 备份本体走 store 的连接 ⇒ 这里记到的 `sqlite3.connect` 只有验证备份文件那一次
    assert order[0] == "fingerprint" and order[-1] == "fingerprint"


def test_snapshot_verification_never_opens_the_index_file(
    vault: tuple[Path, VaultStore, IndexRecovery],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """★ 本包对"只开一条连接"的落地：备份期间新开的连接**只碰备份文件**，绝不碰索引。"""
    workspace, _store, recovery = _bound(vault)
    paths = workspace_index_paths(workspace)
    opened: list[str] = []
    real_connect = sqlite3.connect

    def _spy(*args: Any, **kwargs: Any) -> Any:
        opened.append(str(args[0]))
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", _spy)
    assert recovery.preserve(strict=True) is not None
    assert opened, "备份没有验证过任何文件？——那 `verifyDatabase(full_check=true)` 这一格就丢了"
    for target in opened:
        opened_path = _target_path(target)
        assert opened_path != Path(paths.index), f"备份期间新开了一条到索引的连接：{target}"
        assert opened_path.name.startswith("backup-"), (
            f"备份期间新开的连接不是对着备份文件：{target}"
        )


# ---------------------------------------------------------------------------
# 画布历史状态：五条充分条件
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("payload", "historical", "plugin_history"),
    [
        (None, False, None),  # 文件不在 ⇒ {hash: null, historical: false}
        (PLAIN_CANVAS, False, False),  # 能解析、没有历史痕迹
        (HISTORICAL_CANVAS, True, False),  # (e) data.path
        ({"nodes": [{"assetId": "asset-1"}]}, True, False),  # (e) node.assetId
        ({"nodes": [{"data": {"assetId": "asset-1"}}]}, True, False),  # (e) data.assetId
        ({"nodes": [], "hiddenAssetIds": ["asset-1"]}, True, False),  # (e) hiddenAssetIds
        ({"nodes": [{"data": {"pluginId": "p"}}]}, True, True),  # (d) pluginHistory
        ({"nodes": [{"data": {"pluginId": ""}}]}, False, False),  # (d) 只认**非空**字符串
        ({"nodes": "nope"}, True, None),  # (c) nodes 不是数组 ⇒ 解析支不返回 pluginHistory
        (["not", "a", "record"], True, None),  # (c) 顶层不是 record
        ("{ not json", True, None),  # (b) JSON 坏
    ],
)
def test_canvas_state_follows_the_five_sufficient_conditions(
    tmp_path: Path, payload: Any, historical: bool, plugin_history: bool | None
) -> None:
    """`canvas_state` 的五条充分条件 + `plugin_history` 的独立性。"""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    if payload is not None:
        (workspace / "canvas.json").write_text(
            payload if isinstance(payload, str) else json.dumps(payload), encoding="utf-8"
        )
    state = canvas_state(str(workspace))
    assert state.historical is historical
    assert state.plugin_history is plugin_history
    assert (state.content_hash is None) is (payload is None)


def test_canvas_state_treats_an_oversized_canvas_as_historical(tmp_path: Path) -> None:
    """(a) 文件 > `MAX_CANVAS_BYTES`（16 MiB）⇒ `historical=True`，且**不进 JSON 解析**。"""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "canvas.json").write_bytes(b"x" * (MAX_CANVAS_BYTES + 1))
    state = canvas_state(str(workspace))
    assert state.historical is True
    assert state.plugin_history is None


def test_canvas_state_accepts_a_valid_manifest_hash_shape(tmp_path: Path) -> None:
    """指纹是 64 位小写十六进制（`HASH_PATTERN`）——manifest 校验要靠它对上。"""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    _write_canvas(workspace, PLAIN_CANVAS)
    fingerprint = canvas_fingerprint(str(workspace))
    assert fingerprint is not None
    assert len(fingerprint) == 64 and fingerprint == fingerprint.lower()


# ---------------------------------------------------------------------------
# 判据⑦：唯一的"不用喊"组合
# ---------------------------------------------------------------------------


def test_report_stays_silent_only_for_backup_saved_and_healthy(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """`report` 的唯一静默组合：`outcome === "backup_saved" && reason === "healthy"`。"""
    with caplog.at_level(logging.WARNING, logger="canvas.vault_store.recovery"):
        report(RecoveryEvent(phase="close", outcome="backup_saved", reason="healthy"))
        assert caplog.records == []
        report(RecoveryEvent(phase="close", outcome="backup_saved", reason="index-replaced"))
        report(RecoveryEvent(phase="close", outcome="backup_failed", reason="healthy"))
        report(RecoveryEvent(phase="open", outcome="blocked", reason="empty-historical-index"))
    messages = [record.getMessage() for record in caplog.records]
    assert len(messages) == 3
    assert all("[index-recovery]" in message for message in messages)
    assert any("index-replaced" in message for message in messages)
    assert any("empty-historical-index" in message for message in messages)


def test_a_refusal_reports_a_blocked_event(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """拒启在**构造时就**喊，且形状是 `{phase,outcome,reason}`。"""
    with caplog.at_level(logging.WARNING, logger="canvas.vault_store.recovery"):
        with pytest.raises(WorkspaceIndexRecoveryRequiredError):
            recovery_module.fail("empty-historical-index", "open")
    assert len(caplog.records) == 1
    payload = json.loads(caplog.records[0].getMessage().split("[index-recovery] ", 1)[1])
    assert payload == {
        "phase": "open",
        "outcome": "blocked",
        "reason": "empty-historical-index",
    }


def test_the_refusal_error_carries_the_code_and_the_marker() -> None:
    """`WorkspaceIndexRecoveryRequiredError` 的形状（带拒启码与 marker）。"""
    error = WorkspaceIndexRecoveryRequiredError("index-salvage-failed", "close")
    assert error.code == "workspace_database_recovery_required"
    assert str(error).startswith("[workspace_database_recovery_required] index-salvage-failed")
    assert error.reason == "index-salvage-failed"


def test_safe_detail_only_lets_kebab_case_reasons_through() -> None:
    """`safeDetail`：只放行 `/^[a-z][a-z0-9-]{1,79}$/` 的消息。

    这是**防泄漏**设计：任意的异常消息（可能带路径 / 内容）不许外传。
    """
    assert recovery_module.safe_detail(recovery_module.IndexRecoveryFault("index-missing")) == "index-missing"
    assert recovery_module.safe_detail(ValueError("KeyError: 'C:\\Users\\someone\\secret'")) is None
    assert recovery_module.safe_detail(None) is None


# ---------------------------------------------------------------------------
# 关机路径（单向版）
# ---------------------------------------------------------------------------


def test_prepare_shutdown_backs_up_then_freezes_writes(
    vault: tuple[Path, VaultStore, IndexRecovery],
) -> None:
    """关机路径（单向版）：**先备份、再 `query_only = ON`**。

    `token` / `shutdownFence` / `cancel` 三方需要跨进程协商；本仓只有一个
    store、没有对手方 ⇒ 只留单向。
    """
    workspace, store, recovery = _bound(vault)
    entry = recovery.prepare_shutdown()
    assert entry is not None
    assert (Path(workspace_index_paths(workspace).recovery_dir) / entry.file).is_file()
    with pytest.raises(sqlite3.OperationalError):
        with store.write_transaction():
            store._connection.execute(
                "INSERT OR REPLACE INTO workspace_meta (key, value) VALUES ('probe', 'x')"
            )


def test_prepare_shutdown_is_idempotent_and_keeps_one_backup(
    vault: tuple[Path, VaultStore, IndexRecovery],
) -> None:
    """`_sealed_backup` 早退 ⇒ **一个进程一生只备一次**。"""
    workspace, _store, recovery = _bound(vault)
    first = recovery.prepare_shutdown()
    assert first is not None
    assert len(_backup_files(workspace)) == 1
    assert recovery.prepare_shutdown() is not None
    assert recovery.preserve() is not None
    assert len(_backup_files(workspace)) == 1


def test_a_failing_shutdown_backup_is_named(
    vault: tuple[Path, VaultStore, IndexRecovery],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """关机备份失败 ⇒ `index-shutdown-backup-failed`。"""
    _workspace, _store, recovery = _bound(vault)

    def _boom(*_args: Any, **_kwargs: Any) -> None:
        raise recovery_module.IndexRecoveryFault("backup-file-missing")

    monkeypatch.setattr(recovery_module.IndexRecovery, "preserve", _boom)
    with pytest.raises(WorkspaceIndexRecoveryRequiredError) as caught:
        recovery.prepare_shutdown()
    assert caught.value.reason == "index-shutdown-backup-failed"


# ---------------------------------------------------------------------------
# 目录与路径
# ---------------------------------------------------------------------------


def test_recovery_layout_matches_the_design(tmp_path: Path) -> None:
    """目录布局：`<ws>/.stardust/index-recovery/index.sqlite/{identity,latest}`。

    ★ 恢复目录的**目录名就是文件名**——路径是
    `join(dir, "index-recovery", filename)`，且它**是目录不是文件**。
    """
    workspace = tmp_path / "ws"
    workspace.mkdir()
    paths = workspace_index_paths(str(workspace))
    assert paths.index == str(workspace / ".stardust" / "index.sqlite")
    assert paths.recovery_dir == str(workspace / ".stardust" / "index-recovery" / "index.sqlite")
    assert os.path.isdir(paths.recovery_dir)
    assert paths.witness == str(Path(paths.recovery_dir) / "identity.json")
    assert paths.manifest == str(Path(paths.recovery_dir) / "latest.json")


def test_recovery_directory_outside_the_workspace_is_rejected(tmp_path: Path) -> None:
    """`unsafe-recovery-directory`：恢复目录必须住在工作区里面。"""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    with pytest.raises(recovery_module.IndexRecoveryFault) as caught:
        recovery_module.private_directory(str(workspace), str(tmp_path / "elsewhere"))
    assert caught.value.reason == "unsafe-recovery-directory"


def test_a_non_basename_index_filename_is_rejected() -> None:
    """文件名守卫——它是"谁能决定库路径"的边界。"""
    with pytest.raises(ValueError):
        workspace_index_paths("somewhere", filename="../escape.sqlite")


# ---------------------------------------------------------------------------
# 本包自己的两条不变量（写实现时定下的，钉住免得后人改回去）
# ---------------------------------------------------------------------------


def test_writer_owner_is_written_into_candidate_markers(
    vault: tuple[Path, VaultStore, IndexRecovery],
) -> None:
    """候选标记**带 `owner`**（二选一取**甲**）。

    Why 钉这条：`owner` 被省掉 ⇒ 清洗条件里的 `typeof marker.owner === "string"` 恒假
    ⇒ 孤儿备份清不掉 ⇒ 上限闸（6）永久开口。**不选 = 候选清洗静默失效。**
    """
    workspace, _store, recovery = _bound(vault)
    assert recovery.preserve(strict=True) is not None
    recovery_dir = Path(workspace_index_paths(workspace).recovery_dir)
    markers = sorted(recovery_dir.glob("candidate-backup-*.json"))
    assert markers, "候选标记没落盘——第 ④ 步的产物丢了"
    payload = json.loads(markers[0].read_text(encoding="utf-8"))
    assert payload["owner"] == WRITER_OWNER
    assert payload["identity"] == recovery.identity
    assert payload["file"] == markers[0].name[len("candidate-") : -len(".json")]


def test_digest_is_a_streamed_sha256(tmp_path: Path) -> None:
    """`digest`：流式 sha256（1 MiB 一块），不是一次读进内存。"""
    file = tmp_path / "blob.bin"
    payload = os.urandom(3 * 1024 * 1024)
    file.write_bytes(payload)
    assert recovery_module.digest_file(str(file)) == hashlib.sha256(payload).hexdigest()


def test_verify_refuses_a_backup_that_fails_quick_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """库能打开、身份也对，但 `PRAGMA quick_check` 不是 `ok` ⇒ `backup-integrity-failed`。

    Why 要单独钉：现有的损坏备份例是"非 SQLite 字节，开库即抛"，身份不符例死在身份闸，
    成功例的 quick_check 为 ok——没有一条走到"库能开、身份对、完整性坏"这一格。
    """
    file = tmp_path / "backup.sqlite"
    file.write_bytes(b"")

    class _FakeConnection:
        def __init__(self) -> None:
            self.closed = False

        def execute(self, statement: str) -> Any:
            assert statement == "PRAGMA quick_check"

            class _Cursor:
                def fetchone(self) -> tuple[str]:
                    return ("corrupt",)

            return _Cursor()

        def close(self) -> None:
            self.closed = True

    fake = _FakeConnection()
    monkeypatch.setattr(
        recovery_module, "_open_verification_connection", lambda *_a, **_k: fake
    )
    monkeypatch.setattr(
        recovery_module, "_identity_of_connection", lambda *_a, **_k: "expected"
    )

    with pytest.raises(recovery_module.IndexRecoveryFault) as caught:
        verify_index_file(str(file), "expected", full_check=True)

    assert caught.value.reason == "backup-integrity-failed"
    assert fake.closed is True

# ── `_event_payload` 内联钉（命名清理批）──────────────────────────────────
#
# 事件载荷是日志/诊断契约：键序固定（phase → outcome → reason → detail? → errno?），
# 可选键只在**有值**（`is not None`）时出现。下面用字面样本逐字钉形状——包括
# 空串这格：空串不是 None，照样带出，这是本函数唯一容易写反的边界。


def test_event_payload_全字段_键序与值逐字() -> None:
    event = RecoveryEvent(
        phase="backup",
        outcome="backup_saved",
        reason="healthy",
        detail="disk-pressure",
        error_code="ENOSPC",
    )
    payload = recovery_module._event_payload(event)
    assert list(payload) == ["phase", "outcome", "reason", "detail", "errno"]
    assert payload == {
        "phase": "backup",
        "outcome": "backup_saved",
        "reason": "healthy",
        "detail": "disk-pressure",
        "errno": "ENOSPC",
    }


def test_event_payload_仅必填三键() -> None:
    payload = recovery_module._event_payload(
        RecoveryEvent(phase="startup", outcome="recovered", reason="index-missing")
    )
    assert list(payload) == ["phase", "outcome", "reason"]


def test_event_payload_detail_有值_errno_缺省() -> None:
    payload = recovery_module._event_payload(
        RecoveryEvent(phase="backup", outcome="failed", reason="exception", detail="io-error")
    )
    assert list(payload) == ["phase", "outcome", "reason", "detail"]
    assert payload["detail"] == "io-error"


def test_event_payload_errno_有值_detail_缺省() -> None:
    payload = recovery_module._event_payload(
        RecoveryEvent(phase="backup", outcome="failed", reason="exception", error_code="EACCES")
    )
    assert list(payload) == ["phase", "outcome", "reason", "errno"]
    assert payload["errno"] == "EACCES"


def test_event_payload_空串不等于_None_照样带出() -> None:
    """可选键的判据是 `is not None`：空串是"有值"，必须出现在载荷里。"""
    payload = recovery_module._event_payload(
        RecoveryEvent(
            phase="startup",
            outcome="failed",
            reason="exception",
            detail="",
            error_code="",
        )
    )
    assert list(payload) == ["phase", "outcome", "reason", "detail", "errno"]
    assert payload["detail"] == ""
    assert payload["errno"] == ""
