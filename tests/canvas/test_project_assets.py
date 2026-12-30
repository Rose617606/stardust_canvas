r"""M4 · 项目资产锚定族服务层（`canvas/project_assets.py`）——锚定/传播/登记三件。

期望值判定口径：以可执行基准的实际输出为准，不靠手算。

覆盖范围：锚点族、传播、入册、常量与账本辅助、路径归一、
工作区路径安全解析。

已明确的边界：

- **账本由 `Vault` 的 `project_asset_anchors` 持久化**：带身份锚定时写入，
  另起实例仍读得回。
- **`sourceRelFor` 的基准目录 = 工作区根**：工作区内文件回相对路径，
  越界回 basename。
- **track 的锚点支不建**（`materializeProjectAssetReference` 是 M3 的物化，本仓库
  未建）→ 抛 `TrackAnchorMaterializeUnavailableError`。
- **`noteDocumentCreated`（→ textVersions 首版本记账）不建**（与 M1-c 一致，
  `ensureInitialVersion` 未建）。
- **`probeMedia` 不建**（与 M1-c 一致）→ track 回执无 width/height/durationMs。
- **track 的 safeResolve = 词法**（`WorkspacePaths.safeResolve`）：
  只做词法路径解析，不做 realpath 加固（后者属于媒体面）。
"""

from __future__ import annotations

import copy
import json
import os
import stat as stat_module
from pathlib import Path
from typing import Any, Callable

import pytest

from canvas import internal_storage
from canvas.errors import ProjectAssetAnchorUnavailableError
from canvas.project_assets import (
    ANCHOR_LOG,
    MAX_ANCHOR_DEDUP_SUFFIX,
    TrackAnchorMaterializeUnavailableError,
    TrackEnrollFailedError,
    TrackFileNotFoundError,
    anchor_ledgered,
    anchor_one_project_asset,
    anchor_project_assets,
    atomic_relink,
    claim_anchor_candidate,
    delete_anchor_by_path,
    get_anchor_by_identity,
    get_anchor_by_path,
    has_provenance,
    is_anchor_stale,
    is_safe_project_folder_name,
    list_all_anchors,
    normalize_project_asset_anchor_path,
    propagate_project_asset_events,
    source_rel_for,
    track_existing,
    upsert_anchor,
)
from canvas.vault import Vault

ANCHOR_DIR_NAME = internal_storage.internal_relative_subpath("project-assets")


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    ws.mkdir()
    return ws


def _vault(workspace: Path) -> Vault:
    return Vault(workspace)


def _anchor_dir(workspace: Path) -> Path:
    return internal_storage.internal_subpath(
        workspace, "project-assets", for_write=True
    )


def _source_file(
    tmp_path: Path, name: str = "photo.png", content: bytes = b"hello"
) -> Path:
    source = tmp_path / name
    source.write_bytes(content)
    return source


def _no_link(*args: Any, **kwargs: Any) -> None:
    del args, kwargs
    raise OSError("simulated link failure (EXDEV)")


# ── normalizeProjectAssetAnchorPath：锚点路径归一


def test_normalize_锚点路径回归一后的路径() -> None:
    assert normalize_project_asset_anchor_path(".stardust/project-assets/a.png") == ".stardust/project-assets/a.png"
    # 单代：其它内部目录不再被识别为锚点。
    assert normalize_project_asset_anchor_path(".old-internal/project-assets/a.png") is None


def test_normalize_反斜杠先归一() -> None:
    assert normalize_project_asset_anchor_path(r".stardust\project-assets\a.png") == ".stardust/project-assets/a.png"


def test_normalize_带点斜杠也认() -> None:
    assert normalize_project_asset_anchor_path("./.stardust//project-assets/a.png") == ".stardust/project-assets/a.png"


def test_normalize_四类非锚点回_None() -> None:
    assert normalize_project_asset_anchor_path("C:/x/.stardust/project-assets/a.png") is None
    assert normalize_project_asset_anchor_path("") is None
    assert normalize_project_asset_anchor_path("images/a.png") is None
    assert normalize_project_asset_anchor_path(".stardust/project-assets") is None
    assert normalize_project_asset_anchor_path(".stardust/project-assets/") is None


# ── isSafeProjectFolderName：项目目录名安全校验


def test_is_safe_project_folder_name_五格() -> None:
    assert is_safe_project_folder_name("proj") is True
    assert is_safe_project_folder_name("") is False
    assert is_safe_project_folder_name(".") is False
    assert is_safe_project_folder_name("..") is False
    assert is_safe_project_folder_name("a/b") is False
    assert is_safe_project_folder_name("a\\b") is False
    assert is_safe_project_folder_name("a\0b") is False


# ── hasProvenance：来源四键判定


def test_has_provenance_四键任一非空真值() -> None:
    assert has_provenance({"model": "imported"}) is True
    assert has_provenance({"source_tool": "x"}) is True
    assert has_provenance({"backend": "x"}) is True
    assert has_provenance({"model_id": "x"}) is True
    assert has_provenance({"model": ""}) is False
    assert has_provenance({"model": "   "}) is False
    assert has_provenance({"other": "x"}) is False
    assert has_provenance({}) is False


# ── 账本行函数：按身份/路径增删查 ──────────────────────────────────────


def _ledger_row(
    anchor_rel_path: str, asset_id: str, project_folder: str, **overrides: Any
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "anchorRelPath": anchor_rel_path,
        "assetId": asset_id,
        "projectFolder": project_folder,
        "sourceRelPath": "photo.png",
        "srcIno": 1,
        "srcSize": 5,
        "srcMtimeMs": 1000,
        "linkMode": "hardlink",
    }
    row.update(overrides)
    return row


def test_upsert_同身份不同锚点_旧行被删() -> None:
    rows: dict[str, dict[str, Any]] = {
        "a": _ledger_row("a", "asset-1", "proj"),
        "b": _ledger_row("b", "asset-2", "proj"),
    }
    upsert_anchor(rows, _ledger_row("c", "asset-1", "proj"), now_ms=5000)
    assert set(rows) == {"b", "c"}
    assert rows["c"]["createdAt"] == 5000
    assert rows["c"]["updatedAt"] == 5000


def test_upsert_锚点路径冲突_更新但不覆盖_created_at() -> None:
    rows = {"a": _ledger_row("a", "asset-1", "proj", createdAt=100, updatedAt=100)}
    upsert_anchor(rows, _ledger_row("a", "asset-9", "proj2", srcSize=99), now_ms=5000)
    assert rows["a"]["assetId"] == "asset-9"
    assert rows["a"]["srcSize"] == 99
    # 路径冲突时只更新可变列，**不覆盖** created_at
    assert rows["a"]["createdAt"] == 100
    assert rows["a"]["updatedAt"] == 5000


def test_get_anchor_by_identity_按身份查() -> None:
    rows = {"a": _ledger_row("a", "asset-1", "proj")}
    assert get_anchor_by_identity(rows, "asset-1", "proj") is rows["a"]
    assert get_anchor_by_identity(rows, "asset-1", "other") is None
    assert get_anchor_by_identity(rows, "asset-2", "proj") is None


def test_get_anchor_by_path_与删除() -> None:
    rows = {"a": _ledger_row("a", "asset-1", "proj")}
    assert get_anchor_by_path(rows, "a") is rows["a"]
    assert delete_anchor_by_path(rows, "a") is True
    assert delete_anchor_by_path(rows, "a") is False


def test_list_all_anchors_按_project_folder_asset_id_排() -> None:
    rows = {
        "x": _ledger_row("x", "asset-2", "proj-b"),
        "y": _ledger_row("y", "asset-1", "proj-a"),
        "z": _ledger_row("z", "asset-1", "proj-b"),
    }
    ordered = list_all_anchors(rows)
    assert [(row["projectFolder"], row["assetId"]) for row in ordered] == [
        ("proj-a", "asset-1"),
        ("proj-b", "asset-1"),
        ("proj-b", "asset-2"),
    ]


# ── anchorOneProjectAsset / claimAnchorCandidate：单件锚定与候选抢占


def test_anchor_one_硬链接成功_mode_hardlink(workspace: Path, tmp_path: Path) -> None:
    source = _source_file(tmp_path)
    src_stat = os.stat(source)
    anchor, mode = anchor_one_project_asset(str(source), src_stat, str(workspace))
    assert anchor == {"path": f"{ANCHOR_DIR_NAME}/photo.png", "filename": "photo.png"}
    assert mode == "hardlink"
    link_stat = os.lstat(_anchor_dir(workspace) / "photo.png")
    assert (link_stat.st_dev, link_stat.st_ino) == (src_stat.st_dev, src_stat.st_ino)


def test_anchor_one_同一文件再锚定_同路径(workspace: Path, tmp_path: Path) -> None:
    source = _source_file(tmp_path)
    src_stat = os.stat(source)
    anchor_one_project_asset(str(source), src_stat, str(workspace))
    anchor2, mode2 = anchor_one_project_asset(str(source), os.stat(source), str(workspace))
    assert anchor2["path"] == f"{ANCHOR_DIR_NAME}/photo.png"
    assert mode2 == "hardlink"


def test_anchor_one_同名不同文件_加括号序号(workspace: Path, tmp_path: Path) -> None:
    first = _source_file(tmp_path, name="same.png", content=b"first")
    second = tmp_path / "other" / "same.png"
    second.parent.mkdir()
    second.write_bytes(b"second")
    anchor_one_project_asset(str(first), os.stat(first), str(workspace))
    anchor2, _ = anchor_one_project_asset(str(second), os.stat(second), str(workspace))
    assert anchor2["path"] == f"{ANCHOR_DIR_NAME}/same(1).png"


def test_anchor_one_链接失败退_copy_且对齐_mtime(workspace: Path, tmp_path: Path) -> None:
    source = _source_file(tmp_path, content=b"content-bytes")
    src_stat = os.stat(source)
    anchor, mode = anchor_one_project_asset(
        str(source), src_stat, str(workspace), link=_no_link
    )
    assert anchor == {"path": f"{ANCHOR_DIR_NAME}/photo.png", "filename": "photo.png"}
    assert mode == "copy"
    copy_stat = os.lstat(_anchor_dir(workspace) / "photo.png")
    assert copy_stat.st_size == src_stat.st_size
    assert copy_stat.st_mtime_ns == src_stat.st_mtime_ns


def test_anchor_one_copy_后同一文件再锚定_同路径同_mode(workspace: Path, tmp_path: Path) -> None:
    source = _source_file(tmp_path, content=b"content-bytes")
    src_stat = os.stat(source)
    _, mode1 = anchor_one_project_asset(str(source), src_stat, str(workspace), link=_no_link)
    anchor2, mode2 = anchor_one_project_asset(
        str(source), os.stat(source), str(workspace), link=_no_link
    )
    assert mode1 == "copy"
    assert anchor2["path"] == f"{ANCHOR_DIR_NAME}/photo.png"
    assert mode2 == "copy"


def test_claim_候选已存在回_None(workspace: Path, tmp_path: Path) -> None:
    source = _source_file(tmp_path)
    candidate = _anchor_dir(workspace) / "taken.png"
    candidate.parent.mkdir(parents=True)
    candidate.write_bytes(b"occupied")
    result = claim_anchor_candidate(str(source), str(candidate), os.stat(source))
    assert result is None


def test_claim_链接失败退_exclusive_copy(workspace: Path, tmp_path: Path) -> None:
    source = _source_file(tmp_path, content=b"bytes")
    candidate = _anchor_dir(workspace) / "new.png"
    candidate.parent.mkdir(parents=True)
    mode = claim_anchor_candidate(
        str(source), str(candidate), os.stat(source), link=_no_link
    )
    assert mode == "copy"
    assert candidate.read_bytes() == b"bytes"


# ── atomicRelink：原子重链接


def test_atomic_relink_硬链接路径(workspace: Path, tmp_path: Path) -> None:
    source = _source_file(tmp_path, content=b"new-bytes")
    anchor = _anchor_dir(workspace) / "a.png"
    anchor.parent.mkdir(parents=True)
    anchor.write_bytes(b"old")
    mode = atomic_relink(str(source), str(anchor), os.stat(source))
    assert mode == "hardlink"
    assert anchor.read_bytes() == b"new-bytes"
    assert not list(anchor.parent.glob("*.tmp-relink"))


def test_atomic_relink_链接失败退_copy_且_utimes(workspace: Path, tmp_path: Path) -> None:
    source = _source_file(tmp_path, content=b"new-bytes")
    src_stat = os.stat(source)
    anchor = _anchor_dir(workspace) / "a.png"
    anchor.parent.mkdir(parents=True)
    anchor.write_bytes(b"old")
    mode = atomic_relink(str(source), str(anchor), src_stat, link=_no_link)
    assert mode == "copy"
    replaced = os.stat(anchor)
    assert replaced.st_size == src_stat.st_size
    assert replaced.st_mtime_ns == src_stat.st_mtime_ns


def test_atomic_relink_rename_失败_tmp被清且抛(workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = _source_file(tmp_path)
    anchor = _anchor_dir(workspace) / "a.png"
    anchor.parent.mkdir(parents=True)
    real_rename = os.replace

    def failing_rename(src: str, dst: str) -> None:
        del src, dst
        raise OSError("simulated rename failure")

    monkeypatch.setattr(os, "replace", failing_rename)
    with pytest.raises(OSError, match="simulated rename failure"):
        atomic_relink(str(source), str(anchor), os.stat(source))
    monkeypatch.setattr(os, "replace", real_rename)
    # tmp 已被清理（rename 失败后 unlink）
    assert list(anchor.parent.glob("*.tmp-relink")) == []


# ── isAnchorStale：锚点陈旧判定


def test_is_anchor_stale_锚点缺失(workspace: Path) -> None:
    row = _ledger_row("a", "asset-1", "proj")
    stale = is_anchor_stale(row, str(_anchor_dir(workspace) / "a.png"), os.stat(workspace))
    assert stale == "anchor-missing"


def test_is_anchor_stale_hardlink_inode_漂移(workspace: Path, tmp_path: Path) -> None:
    source = _source_file(tmp_path, content=b"v1")
    anchor, _ = anchor_one_project_asset(str(source), os.stat(source), str(workspace))
    anchor_abs = _anchor_dir(workspace) / "photo.png"
    # 源被替换（删了重建）→ inode 漂移
    source.unlink()
    source.write_bytes(b"v2")
    row = _ledger_row(anchor["path"], "asset-1", "proj", linkMode="hardlink")
    stale = is_anchor_stale(row, str(anchor_abs), os.stat(source))
    assert stale == "inode-drift"


def test_is_anchor_stale_hardlink_未漂移回_None(workspace: Path, tmp_path: Path) -> None:
    source = _source_file(tmp_path, content=b"v1")
    anchor, _ = anchor_one_project_asset(str(source), os.stat(source), str(workspace))
    row = _ledger_row(anchor["path"], "asset-1", "proj", linkMode="hardlink")
    assert is_anchor_stale(row, str(_anchor_dir(workspace) / "photo.png"), os.stat(source)) is None


def test_is_anchor_stale_copy_漂移与未漂移(workspace: Path, tmp_path: Path) -> None:
    source = _source_file(tmp_path, content=b"v1")
    anchor, _ = anchor_one_project_asset(str(source), os.stat(source), str(workspace), link=_no_link)
    anchor_abs = _anchor_dir(workspace) / "photo.png"
    row = _ledger_row(anchor["path"], "asset-1", "proj", linkMode="copy")
    assert is_anchor_stale(row, str(anchor_abs), os.stat(source)) is None
    source.write_bytes(b"changed-content")
    stale = is_anchor_stale(row, str(anchor_abs), os.stat(source))
    assert stale == "copy-drift"


# ── sourceRelFor：源相对路径


def test_source_rel_for_工作区内回相对路径(workspace: Path) -> None:
    inner = workspace / "assets" / "x.png"
    inner.parent.mkdir()
    inner.write_bytes(b"x")
    assert source_rel_for("proj", str(inner), str(workspace)) == "assets/x.png"


def test_source_rel_for_越界回_basename(workspace: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"x")
    assert source_rel_for("proj", str(outside), str(workspace)) == "outside.png"


# ── anchorProjectAssets：批量锚定


def test_anchor_batch_空输入(workspace: Path) -> None:
    result = anchor_project_assets([], str(workspace), _vault(workspace))
    assert result == {"ok": True, "anchored": []}
    assert list(result) == ["ok", "anchored"]


def test_anchor_batch_非绝对路径入_errors(workspace: Path) -> None:
    result = anchor_project_assets(
        [{"path": "relative/thing.png"}], str(workspace), _vault(workspace)
    )
    assert result["ok"] is True
    assert result["anchored"] == []
    assert result["errors"] == [{"path": "relative/thing.png", "error": "Path must be absolute"}]


def test_anchor_batch_目录入_errors(workspace: Path, tmp_path: Path) -> None:
    folder = tmp_path / "folder"
    folder.mkdir()
    result = anchor_project_assets(
        [{"path": str(folder)}], str(workspace), _vault(workspace)
    )
    assert result["errors"] == [
        {"path": str(folder), "error": "只能锚定常规文件"}
    ]


def test_anchor_batch_文件缺失入_errors(workspace: Path, tmp_path: Path) -> None:
    missing = tmp_path / "missing.png"
    result = anchor_project_assets(
        [{"path": str(missing)}], str(workspace), _vault(workspace)
    )
    assert result["anchored"] == []
    assert len(result["errors"]) == 1
    assert result["errors"][0]["path"] == str(missing)


def test_anchor_batch_不安全项目名入_errors(workspace: Path, tmp_path: Path) -> None:
    source = _source_file(tmp_path)
    result = anchor_project_assets(
        [{"path": str(source), "assetId": "a1", "projectFolderName": "../bad"}],
        str(workspace),
        _vault(workspace),
    )
    assert result["errors"] == [
        {"path": str(source), "error": "Invalid projectFolderName"}
    ]


def test_anchor_batch_带身份_锚定且写账本(workspace: Path, tmp_path: Path) -> None:
    source = _source_file(tmp_path, name="photo.png", content=b"bytes")
    vault = _vault(workspace)
    result = anchor_project_assets(
        [{"path": str(source), "assetId": "asset-1", "projectFolderName": "proj"}],
        str(workspace),
        vault,
    )
    assert result == {
        "ok": True,
        "anchored": [{"path": f"{ANCHOR_DIR_NAME}/photo.png", "filename": "photo.png"}],
    }
    rows = vault.project_asset_anchors()
    assert isinstance(rows, dict)
    assert f"{ANCHOR_DIR_NAME}/photo.png" in rows
    row = rows[f"{ANCHOR_DIR_NAME}/photo.png"]
    assert row["assetId"] == "asset-1"
    assert row["projectFolder"] == "proj"
    assert row["linkMode"] in ("hardlink", "copy")
    assert row["srcSize"] == 5


def test_anchor_batch_无身份_锚定但不写账本(workspace: Path, tmp_path: Path) -> None:
    source = _source_file(tmp_path)
    vault = _vault(workspace)
    result = anchor_project_assets([{"path": str(source)}], str(workspace), vault)
    assert len(result["anchored"]) == 1
    # 未带身份时账本无行 ⇒ 读口回 `{}`（空表统一回空对象）。
    assert not vault.project_asset_anchors()


def test_anchor_batch_账本重启后仍在(workspace: Path, tmp_path: Path) -> None:
    source = _source_file(tmp_path)
    anchor_project_assets(
        [{"path": str(source), "assetId": "asset-1", "projectFolderName": "proj"}],
        str(workspace),
        _vault(workspace),
    )
    fresh = Vault(workspace)
    assert get_anchor_by_identity(fresh.project_asset_anchors(), "asset-1", "proj") is not None
    # 另起一个 `Vault` 实例仍读得回同一行（「重启后仍在」的判据）。
    assert f"{ANCHOR_DIR_NAME}/photo.png" in fresh.project_asset_anchors()


def test_anchor_ledgered_再锚定_路径稳定且行更新(workspace: Path, tmp_path: Path) -> None:
    source = _source_file(tmp_path, content=b"version-one")
    vault = _vault(workspace)
    first = anchor_ledgered(
        str(source), os.stat(source), "asset-1", "proj", str(workspace), vault
    )
    assert first == {"path": f"{ANCHOR_DIR_NAME}/photo.png", "filename": "photo.png"}
    rows = vault.project_asset_anchors()
    assert rows[f"{ANCHOR_DIR_NAME}/photo.png"]["srcSize"] == 11
    # 内容替换（新 inode）→ 重新锚定 → 同一路径、行更新
    source.unlink()
    source.write_bytes(b"version-two")
    second = anchor_ledgered(
        str(source), os.stat(source), "asset-1", "proj", str(workspace), vault
    )
    assert second == first
    rows = vault.project_asset_anchors()
    assert rows[f"{ANCHOR_DIR_NAME}/photo.png"]["srcSize"] == 11
    # 锚点字节跟着源走
    assert (_anchor_dir(workspace) / "photo.png").read_bytes() == b"version-two"


# ── propagateProjectAssetEvents：事件传播


def _propagate(events: list[dict[str, Any]], workspace: Path, vault: Vault) -> dict[str, Any]:
    return propagate_project_asset_events(events, str(workspace), vault)


def test_propagate_空事件_全零(workspace: Path) -> None:
    result = _propagate([], workspace, _vault(workspace))
    assert result == {"ok": True, "relinked": 0, "rekeyed": 0, "removed": 0, "noop": 0, "failed": 0}
    assert list(result) == ["ok", "relinked", "rekeyed", "removed", "noop", "failed"]


def _anchored_world(workspace: Path, tmp_path: Path) -> tuple[Path, Vault]:
    source = _source_file(tmp_path, content=b"payload")
    vault = _vault(workspace)
    anchor_project_assets(
        [{"path": str(source), "assetId": "asset-1", "projectFolderName": "proj"}],
        str(workspace),
        vault,
    )
    return source, vault


def test_propagate_deleted_拆锚点删行(workspace: Path, tmp_path: Path) -> None:
    _, vault = _anchored_world(workspace, tmp_path)
    anchor_abs = _anchor_dir(workspace) / "photo.png"
    assert anchor_abs.exists()
    result = _propagate(
        [{"type": "deleted", "assetId": "asset-1", "projectFolderName": "proj"}],
        workspace,
        vault,
    )
    assert result["removed"] == 1
    assert not anchor_abs.exists()
    assert (vault.project_asset_anchors() or {}) == {}


def test_propagate_deleted_锚点文件已不在_ENOENT_照删行(workspace: Path, tmp_path: Path) -> None:
    _, vault = _anchored_world(workspace, tmp_path)
    (_anchor_dir(workspace) / "photo.png").unlink()
    result = _propagate(
        [{"type": "deleted", "assetId": "asset-1", "projectFolderName": "proj"}],
        workspace,
        vault,
    )
    assert result["removed"] == 1
    assert get_anchor_by_identity(vault.project_asset_anchors(), "asset-1", "proj") is None


def test_propagate_查无此行_noop(workspace: Path) -> None:
    result = _propagate(
        [{"type": "deleted", "assetId": "ghost", "projectFolderName": "proj"}],
        workspace,
        _vault(workspace),
    )
    assert result["noop"] == 1
    assert result["removed"] == 0


def test_propagate_畸形事件_failed(workspace: Path) -> None:
    result = _propagate(
        [{"type": "deleted", "projectFolderName": "proj"}], workspace, _vault(workspace)
    )
    assert result["failed"] == 1


def test_propagate_rekeyed_缺_previousAssetId_failed(workspace: Path) -> None:
    result = _propagate(
        [{"type": "rekeyed", "assetId": "a", "projectFolderName": "proj"}],
        workspace,
        _vault(workspace),
    )
    assert result["failed"] == 1


def test_propagate_content_replaced_缺源路径_failed(workspace: Path, tmp_path: Path) -> None:
    _, vault = _anchored_world(workspace, tmp_path)
    result = _propagate(
        [{"type": "content-replaced", "assetId": "asset-1", "projectFolderName": "proj"}],
        workspace,
        vault,
    )
    assert result["failed"] == 1


def test_propagate_content_replaced_相对源路径_failed(workspace: Path, tmp_path: Path) -> None:
    _, vault = _anchored_world(workspace, tmp_path)
    result = _propagate(
        [
            {
                "type": "content-replaced",
                "assetId": "asset-1",
                "projectFolderName": "proj",
                "sourcePath": "relative/p.png",
            }
        ],
        workspace,
        vault,
    )
    assert result["failed"] == 1


def test_propagate_content_replaced_重链接并更新行(workspace: Path, tmp_path: Path) -> None:
    source, vault = _anchored_world(workspace, tmp_path)
    source.write_bytes(b"replaced-content")
    result = _propagate(
        [
            {
                "type": "content-replaced",
                "assetId": "asset-1",
                "projectFolderName": "proj",
                "sourcePath": str(source),
            }
        ],
        workspace,
        vault,
    )
    assert result["relinked"] == 1
    assert (_anchor_dir(workspace) / "photo.png").read_bytes() == b"replaced-content"
    row = get_anchor_by_identity(vault.project_asset_anchors(), "asset-1", "proj")
    assert row is not None
    assert row["srcSize"] == len(b"replaced-content")


def test_propagate_rekeyed_身份搬移(workspace: Path, tmp_path: Path) -> None:
    _, vault = _anchored_world(workspace, tmp_path)
    result = _propagate(
        [
            {
                "type": "rekeyed",
                "assetId": "asset-9",
                "previousAssetId": "asset-1",
                "projectFolderName": "proj",
            }
        ],
        workspace,
        vault,
    )
    assert result["rekeyed"] == 1
    rows = vault.project_asset_anchors()
    assert get_anchor_by_identity(rows, "asset-1", "proj") is None
    moved = get_anchor_by_identity(rows, "asset-9", "proj")
    assert moved is not None
    assert moved["anchorRelPath"] == f"{ANCHOR_DIR_NAME}/photo.png"


def test_propagate_rekeyed_撞车_旧行退役文件保留(workspace: Path, tmp_path: Path) -> None:
    source, vault = _anchored_world(workspace, tmp_path)
    # 新身份已有一条锚点（不同路径）→ 旧行退役、文件保留
    other = tmp_path / "other.png"
    other.write_bytes(b"other")
    anchor_project_assets(
        [{"path": str(other), "assetId": "asset-9", "projectFolderName": "proj"}],
        str(workspace),
        vault,
    )
    result = _propagate(
        [
            {
                "type": "rekeyed",
                "assetId": "asset-9",
                "previousAssetId": "asset-1",
                "projectFolderName": "proj",
            }
        ],
        workspace,
        vault,
    )
    assert result["rekeyed"] == 1
    rows = vault.project_asset_anchors()
    assert f"{ANCHOR_DIR_NAME}/photo.png" not in rows
    # 文件保留（rekey 不 unlink）
    assert (_anchor_dir(workspace) / "photo.png").exists()


def test_propagate_未知事件类型_failed(workspace: Path, tmp_path: Path) -> None:
    _, vault = _anchored_world(workspace, tmp_path)
    result = _propagate(
        [{"type": "mystery", "assetId": "asset-1", "projectFolderName": "proj"}],
        workspace,
        vault,
    )
    assert result["failed"] == 1


def test_propagate_单条失败不炸批(workspace: Path, tmp_path: Path) -> None:
    _, vault = _anchored_world(workspace, tmp_path)
    result = _propagate(
        [
            {"type": "deleted", "projectFolderName": "proj"},
            {"type": "deleted", "assetId": "asset-1", "projectFolderName": "proj"},
        ],
        workspace,
        vault,
    )
    assert result["failed"] == 1
    assert result["removed"] == 1


# ── trackExisting：已有文件入册


def test_track_新文件入册(workspace: Path) -> None:
    target = workspace / "images" / "pic.png"
    target.parent.mkdir()
    target.write_bytes(b"pixels")
    vault = _vault(workspace)
    result = track_existing("images/pic.png", {}, str(workspace), vault)
    assert result["ok"] is True
    assert result["path"] == "images/pic.png"
    assert result["type"] == "image"
    assert result["metadata"] == {"model": "imported"}
    assert list(result) == ["ok", "id", "path", "type", "metadata"]
    row = vault.get_by_path("images/pic.png")
    assert row is not None
    assert row["metadata"].get("model") == "imported"


def test_track_带描述入_metadata(workspace: Path) -> None:
    target = workspace / "file.txt"
    target.write_bytes(b"text")
    vault = _vault(workspace)
    result = track_existing(
        "file.txt", {"description": "a note"}, str(workspace), vault
    )
    assert result["metadata"] == {"model": "imported", "description": "a note"}
    # 空描述串（JS 真值语义）不写
    result2 = track_existing("file.txt", {"description": ""}, str(workspace), vault)
    assert result2["metadata"] == {"model": "imported", "description": "a note"}


def test_track_已有行无来源_合并_model与描述(workspace: Path) -> None:
    target = workspace / "file.txt"
    target.write_bytes(b"text")
    vault = _vault(workspace)
    vault.enroll_asset(str(target), metadata={"width": 3})
    result = track_existing(
        "file.txt", {"description": "note"}, str(workspace), vault
    )
    assert result["metadata"] == {"width": 3, "model": "imported", "description": "note"}
    assert result["type"] == vault.get_by_path("file.txt")["type"]
    assert result["id"] == vault.get_by_path("file.txt")["id"]


def test_track_已有行有来源_原样回(workspace: Path) -> None:
    target = workspace / "file.txt"
    target.write_bytes(b"text")
    vault = _vault(workspace)
    vault.enroll_asset(str(target), metadata={"model": "generated"})
    result = track_existing(
        "file.txt", {"description": "note"}, str(workspace), vault
    )
    assert result["metadata"] == {"model": "generated"}
    assert result["id"] == vault.get_by_path("file.txt")["id"]


def test_track_文件缺失_404消息逐字(workspace: Path) -> None:
    with pytest.raises(TrackFileNotFoundError) as exc_info:
        track_existing("nope.png", {}, str(workspace), _vault(workspace))
    assert str(exc_info.value) == "文件不存在：nope.png"


def test_track_锚点路径_物化未建_响亮失败(workspace: Path) -> None:
    with pytest.raises(TrackAnchorMaterializeUnavailableError):
        track_existing(
            f"{ANCHOR_DIR_NAME}/x.png", {}, str(workspace), _vault(workspace)
        )
    # 按基类归入 ProjectAssetAnchorUnavailableError 一族：错误响应走同一条处理支路
    assert issubclass(TrackAnchorMaterializeUnavailableError, ProjectAssetAnchorUnavailableError)


def test_track_越界路径_词法拒(workspace: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"x")
    with pytest.raises(Exception) as exc_info:
        track_existing("../outside.png", {}, str(workspace), _vault(workspace))
    assert "检测到路径越界" in str(exc_info.value)


def test_track_入册被拒_500消息逐字(workspace: Path) -> None:
    # 目录无法计算内容哈希，入册失败（抛 TrackEnrollFailedError）
    folder = workspace / "adir"
    folder.mkdir()
    with pytest.raises(TrackEnrollFailedError) as exc_info:
        track_existing("adir", {}, str(workspace), _vault(workspace))
    assert str(exc_info.value).startswith("资产入册失败：adir（")


def test_track_反斜杠路径_按原样查表_入册支回归一后路径(workspace: Path) -> None:
    # getByPath 是精确匹配，track 不做 toPosix 归一
    # ——反斜杠查不到行 → 走入册支；入册按 abs 路径命中已有行，回**归一后**的 path。
    target = workspace / "dir" / "pic.png"
    target.parent.mkdir()
    target.write_bytes(b"p")
    vault = _vault(workspace)
    vault.enroll_asset(str(target))
    result = track_existing(r"dir\pic.png", {}, str(workspace), vault)
    assert result["ok"] is True
    assert result["path"] == "dir/pic.png"
