"""M6-d 物化与画布单元测试（不依赖 node）。

覆盖其他用例未及的分支与边界（内部支线在这里钉死）：

- symlink_dir：better_path_resolve 三格 / 1314→EPERM 映射 / _rm 的 junction 不穿目标 /
  rename_overwrite 的 EXDEV / ENOENT / 重试预算 / swap_rename / force_symlink 的
  same-path 与 overwrite=false / is_existing_symlink_up_to_date 的 "." 格 / 记忆化链；
- materializer：两跳路径 / 反物化幂等 / wire_workspace 回落（硬链接 + EXDEV 拷贝 +
  os.listdir ENOENT）/ prune / remove_materialize_link 四格 / 链接不穿目标；
- service：delete_entity_global 全格（trash 三态 / 封面三态 / 同名改名 / 空名）/
  rename_blob_for_trash 冲突后缀 / materialize 的 MaterializeStateError 翻 404；
- canvas_drop：真几何（空画布 0,0 / 占位让位 / anchor 下移）/ 前传合并 /
  回滚 / 桥的 update 缺行。

每条断言在 docstring 里写「改坏了它会怎么红」。
"""

from __future__ import annotations

import asyncio
import errno
import os
import stat as stat_module
from pathlib import Path
from typing import Any

import pytest

from canvas.asset_center import repo
from canvas.asset_center.bundle import AssetCenterBundleOps
from canvas.asset_center.canvas_drop import (
    AssetCenterCanvasDrop,
    VaultAssetsBridge,
    media_type_for_attachment_kind,
)
from canvas.asset_center.error_envelope import BadRequestError, NotFoundError
from canvas.asset_center.materializer import (
    MaterializeStateError,
    Materializer,
    compute_entity_dir,
    compute_materialize_path,
    link_attachment,
    prune_entity_dir,
    remove_materialize_link,
    safe_lstat,
    safe_unlink,
    wire_workspace,
)
from canvas.asset_center.service import AssetCenter
from canvas.asset_center import symlink_dir
from canvas.asset_center.symlink_dir import (
    _js_errno_code,
    _js_readlink,
    better_path_resolve,
    force_symlink,
    is_existing_symlink_up_to_date,
    rename_overwrite,
    rimraf,
    symlink_dir as symlink_dir_fn,
)


def _make_bundle(tmp_path: Path, monkeypatch: Any) -> AssetCenterBundleOps:
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(tmp_path / "root"))
    service = AssetCenterBundleOps()
    service.get_bundle(require_write=True)
    return service


def _seed_entity(db: Any, entity_id: str = "e-1", **overrides: Any) -> None:
    row: dict[str, Any] = {
        "id": entity_id,
        "type": "custom",
        "name": "ent",
        "description": "",
        "metadataJson": "{}",
        "deletedAt": None,
    }
    row.update(overrides)
    db.execute(
        "INSERT INTO entities (id, type, name, description, schema_json, "
        "metadata_json, use_count, created_at, updated_at, deleted_at, recycled_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            row["id"],
            row["type"],
            row["name"],
            row.get("description", ""),
            "{}",
            row.get("metadataJson", "{}"),
            0,
            1000,
            1000,
            row.get("deletedAt"),
            None,
        ),
    )
    db.commit()


def _seed_attachment(
    db: Any, attachment_id: str = "a-1", entity_id: str = "e-1", **overrides: Any
) -> None:
    row: dict[str, Any] = {
        "id": attachment_id,
        "entityId": entity_id,
        "kind": "image",
        "blobPath": f"attachments/{attachment_id}.png",
        "originalFilename": "pic.png",
        "byteSize": 4,
        "ord": 0,
        "metaJson": "{}",
    }
    row.update(overrides)
    db.execute(
        "INSERT INTO entity_attachments (id, entity_id, kind, blob_path, "
        "original_filename, byte_size, ord, meta_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            row["id"],
            row["entityId"],
            row["kind"],
            row["blobPath"],
            row["originalFilename"],
            row["byteSize"],
            row["ord"],
            row.get("metaJson", "{}"),
        ),
    )
    db.commit()


def _write_blob(root: Path, relative: str, content: str = "BLOB") -> None:
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


# ── symlink_dir ────────────────────────────────────────────────


def test_better_path_resolve_drive_uppercase_and_bare_drive(tmp_path: Path) -> None:
    """改坏：小写盘符不转大写 → `better_path_resolve("c:\\x")` 回小写，红；
    裸盘符分支删掉 → `better_path_resolve("c:")` 被 resolve 成每盘当前目录，红。"""
    assert better_path_resolve("c:\\x") == "C:\\x"
    assert better_path_resolve("c:") == "C:"
    assert better_path_resolve("C:\\already\\x") == "C:\\already\\x"


def test_js_errno_code_privilege_not_held_maps_to_eperm() -> None:
    """改坏：winerror 1314 的映射删掉 → noJunction 那一格的码从 EPERM 变
    None（errno 22 不在表里），noJunction 那一格红。"""
    error = OSError()
    error.errno = 22
    error.winerror = 1314
    assert _js_errno_code(error) == "EPERM"
    plain = OSError(errno.ENOENT, "gone")
    assert _js_errno_code(plain) == "ENOENT"
    assert _js_errno_code(RuntimeError("x")) is None


def test_rm_junction_not_followed(tmp_path: Path) -> None:
    """改坏：_rm_once 里把链接判定删掉 → rmtree 拒删 junction（3.14 抛 Cannot
    call rmtree on a symbolic link）或穿过去删掉目标，红（删除语义只删链接、不穿目标）。"""
    import _winapi

    target_dir = tmp_path / "pool"
    target_dir.mkdir()
    blob = target_dir / "a.png"
    blob.write_text("X")
    junction = tmp_path / "junc"
    _winapi.CreateJunction(str(target_dir) + "\\", str(junction))
    symlink_dir._rm(str(junction), recursive=True, force=True)
    assert not os.path.lexists(junction)
    assert blob.exists(), "junction 目标被穿过删除"


def test_rm_file_and_dir_and_enoent_force(tmp_path: Path) -> None:
    """改坏：force 的 ENOENT 吞掉 → 删不存在的路径抛错，红。"""
    symlink_dir._rm(str(tmp_path / "nope"), recursive=True, force=True)  # 不抛
    target = tmp_path / "d" / "f.txt"
    target.parent.mkdir()
    target.write_text("X")
    symlink_dir._rm(str(target), recursive=False, force=True)
    assert not target.exists()
    symlink_dir._rm(str(target.parent), recursive=False, force=True)
    assert not target.parent.exists()


def test_rimraf_enoent_returns(tmp_path: Path) -> None:
    """改坏：rimraf 的 ENOENT 早退删掉 → 删不存在路径抛错，红。"""
    rimraf(str(tmp_path / "missing"))


def test_rename_overwrite_exdev_copies(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：EXDEV 分支删掉 → 跨卷改名直接抛 EXDEV，红。"""
    source = tmp_path / "old"
    source.write_text("OLD")
    target = tmp_path / "new"
    real_rename = os.rename

    def fake_rename(src: str, dst: str) -> None:
        if dst == str(target):
            raise OSError(errno.EXDEV, "cross-device")
        real_rename(src, dst)

    monkeypatch.setattr(os, "rename", fake_rename)
    monkeypatch.setattr(symlink_dir, "_copy2", lambda src, dst: Path(dst).write_text(Path(src).read_text()))
    rename_overwrite(str(source), str(target))
    assert target.read_text() == "OLD"
    assert not source.exists()


def test_rename_overwrite_enoent_creates_parent_and_retries(tmp_path: Path) -> None:
    """改坏：ENOENT 分支的 stat 确认删掉 → 源不存在的 ENOENT 被吞、改名假成功，红。"""
    source = tmp_path / "old"
    source.write_text("OLD")
    target = tmp_path / "deep" / "nested" / "new"
    rename_overwrite(str(source), str(target))
    assert target.read_text() == "OLD"


def test_rename_overwrite_enoent_source_missing_reraises(tmp_path: Path) -> None:
    """改坏：stat 确认后不重抛原 ENOENT → 改名假成功，红。"""
    with pytest.raises(OSError) as caught:
        rename_overwrite(str(tmp_path / "ghost"), str(tmp_path / "new"))
    assert caught.value.errno == errno.ENOENT


def test_rename_overwrite_retry_budget_exhausted(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：`retry > 3` 的预算判删掉 → ENOENT 递归永不停止（RecursionError），红
    （重试上限 3 次是整条递归链共用）。"""
    source = tmp_path / "old"
    source.write_text("OLD")

    def always_enoent(src: str, dst: str) -> None:
        raise OSError(errno.ENOENT, "missing parent")

    monkeypatch.setattr(os, "rename", always_enoent)
    with pytest.raises(OSError) as caught:
        rename_overwrite(str(source), str(tmp_path / "deep" / "new"))
    assert caught.value.errno == errno.ENOENT


def test_rename_overwrite_eperm_backoff_times_out(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：EPERM 退避循环的 60s 上限删掉 → 永久重试，红。"""
    source = tmp_path / "old"
    source.write_text("OLD")
    monkeypatch.setattr(os, "rename", lambda src, dst: (_ for _ in ()).throw(OSError(errno.EPERM, "locked")))
    monkeypatch.setattr(symlink_dir, "rimraf", lambda p: None)
    ticks = iter([0.0, 61.0, 62.0, 63.0])  # 第一轮后直接超窗（不等 60s 真跑）

    def jumping_monotonic() -> float:
        return next(ticks, 120.0)

    monkeypatch.setattr(symlink_dir.time, "monotonic", jumping_monotonic)
    with pytest.raises(OSError) as caught:
        rename_overwrite(str(source), str(tmp_path / "new"))
    assert caught.value.errno == errno.EPERM


def test_swap_rename_restores_on_failure(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：失败回滚删掉 → `new_path` 停在临时名，红（`swap_rename` 的语义就是
    "失败时 `new_path` 原样保住"）。"""
    old = tmp_path / "old"
    old.write_text("OLD")
    new = tmp_path / "new"
    new.write_text("NEW")
    real_rename = os.rename
    state = {"first": True}

    def flaky(src: str, dst: str) -> None:
        if state["first"] and src == str(old):
            state["first"] = False
            raise OSError(errno.EPERM, "nope")
        real_rename(src, dst)

    monkeypatch.setattr(os, "rename", flaky)
    monkeypatch.setattr(symlink_dir, "temp_path", lambda p: str(tmp_path / "tmp-name"))
    with pytest.raises(OSError):
        symlink_dir.swap_rename(str(old), str(new))
    assert new.read_text() == "NEW", "失败后 new_path 没保住"


def test_force_symlink_same_path_message(tmp_path: Path) -> None:
    """改坏：same-path 判据删掉 → 自己链自己（junction 指向自己），红。"""
    target = tmp_path / "same"
    target.mkdir()
    with pytest.raises(OSError) as caught:
        symlink_dir_fn(str(target), str(target))
    assert str(caught.value).startswith("符号链接的路径与目标路径相同")


def test_force_symlink_overwrite_false_raises_original(tmp_path: Path) -> None:
    """改坏：overwrite=false 分支删掉 → 占位被改名（用户数据被挪走），红。"""
    target = tmp_path / "tgt"
    target.mkdir()
    occupied = tmp_path / "link"
    occupied.write_text("USER-DATA")
    with pytest.raises(OSError) as caught:
        symlink_dir_fn(str(target), str(occupied), {"overwrite": False})
    assert _js_errno_code(caught.value) in ("EEXIST", "EISDIR")
    assert occupied.read_text() == "USER-DATA", "overwrite=false 时占位者被改名"


def test_force_symlink_occupied_renamed_to_ignored(tmp_path: Path) -> None:
    """改坏：renameTried 分支的 .ignored_ 前缀删掉 → 占位者被直接 unlink（丢数据），红。"""
    target = tmp_path / "tgt"
    target.mkdir()
    occupied = tmp_path / "link"
    occupied.write_text("USER-DATA")
    result = symlink_dir_fn(str(target), str(occupied), {"overwrite": True})
    assert result.get("reused") is False
    assert "warn" in result
    assert (tmp_path / ".ignored_link").read_text() == "USER-DATA"
    assert os.path.isjunction(occupied)


def test_force_symlink_existing_up_to_date_reused(tmp_path: Path) -> None:
    """改坏：`is_existing_symlink_up_to_date` 的 "." 格删掉 → 已是同目标还重建，红。"""
    import _winapi

    target = tmp_path / "tgt"
    target.mkdir()
    link = tmp_path / "link"
    _winapi.CreateJunction(str(target) + "\\", str(link))
    result = symlink_dir_fn(str(target), str(link), {"overwrite": True})
    assert result == {"reused": True}


def test_is_existing_symlink_up_to_date_dot_and_case(tmp_path: Path) -> None:
    """改坏：relpath 结果按 `== ""` 判（漏 "."）→ 相等路径判 not up-to-date，红。"""
    assert is_existing_symlink_up_to_date("C:\\A\\b", "x", "C:\\A\\b") is True
    assert is_existing_symlink_up_to_date("C:\\A\\b", "x", "c:\\a\\B") is True
    assert is_existing_symlink_up_to_date("C:\\A\\b", "x", "C:\\A\\other") is False


def test_create_symlink_memoizes_variant(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：成功后不自换 → 每次真 symlink 都先失败一次 1314，红（一次成功后
    永久改用该变体）。"""
    monkeypatch.setattr(symlink_dir, "_symlink_variant", None)
    attempts: list[str] = []

    def fail_then_ok(target: str, path: str) -> None:
        attempts.append(path)
        raise OSError(errno.EPERM, "priv")

    monkeypatch.setattr(symlink_dir, "_create_true_symlink", fail_then_ok)
    junction_calls: list[str] = []

    def fake_junction(target: str, path: str) -> None:
        junction_calls.append(path)

    monkeypatch.setattr(symlink_dir, "_create_junction", fake_junction)
    target = tmp_path / "tgt"
    target.mkdir()
    symlink_dir_fn(str(target), str(tmp_path / "l1"))
    symlink_dir_fn(str(target), str(tmp_path / "l2"))
    assert attempts == [str(tmp_path / "l1")], "第二次还试真 symlink（没记忆化）"
    assert junction_calls == [str(tmp_path / "l1"), str(tmp_path / "l2")]


def test_js_readlink_junction_shape(tmp_path: Path) -> None:
    """改坏：`\\?\\` 前缀与尾反斜杠不剥 → `is_existing_symlink_up_to_date` 恒假，红
    （junction 经 readlink 后应回 `C:\\…\\pool` 形状）。"""
    import _winapi

    target = tmp_path / "pool"
    target.mkdir()
    junction = tmp_path / "j"
    _winapi.CreateJunction(str(target) + "\\", str(junction))
    assert _js_readlink(str(junction)) == str(target)


# ── materializer ───────────────────────────────────────────────


def test_compute_paths_join_normalizes(tmp_path: Path) -> None:
    """改坏：`js_path_join` 换回 os.path.join → 混斜杠工作区路径出网带 `/`，
    红（路径拼接段内也归一）。"""
    assert compute_entity_dir(str(tmp_path) + "/root", "e-1") == str(
        tmp_path / "root" / "entities" / "e-1"
    )
    assert compute_materialize_path(str(tmp_path) + "/ws", "e-1") == str(
        tmp_path / "ws" / ".stardust" / "materialized-entities" / "e-1"
    )


def test_materialize_full_cycle(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：use_count 的 increment 删掉 → useCount 不涨，红；refs upsert 删掉
    → refs 空，红。"""
    bundle_service = _make_bundle(tmp_path, monkeypatch)
    bundle = bundle_service.get_bundle(require_write=True)
    db = bundle.store.db
    _seed_entity(db)
    _seed_attachment(db)
    _write_blob(Path(bundle.root_path), "attachments/a-1.png")
    workspace = tmp_path / "ws"
    workspace.mkdir()
    result = bundle.materializer.materialize("e-1", str(workspace))
    materialize_path = str(workspace / ".stardust" / "materialized-entities" / "e-1")
    assert result["materializePath"] == materialize_path
    assert os.path.isjunction(materialize_path)
    payload = result["agentPayload"]
    assert payload["id"] == "e-1"
    assert payload["attachments"][0]["filename"] == "pic.png"
    assert payload["attachments"][0]["path"] == str(
        workspace / ".stardust" / "materialized-entities" / "e-1" / "pic.png"
    )
    entity_dir = Path(bundle.root_path) / "entities" / "e-1"
    pool_blob = Path(bundle.root_path) / "attachments" / "a-1.png"
    assert os.stat(entity_dir / "pic.png").st_ino == os.stat(pool_blob).st_ino
    assert bundle.ref_repo.list_by_entity("e-1")[0]["materializePath"] == materialize_path
    assert bundle.ent_repo.get("e-1")["useCount"] == 1


def test_materialize_stage_b_ignores_retired_generation_link(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """单代语义：物化只写/只清 `.stardust`；其它内部目录的残留链接不再被触碰。"""
    from canvas import internal_storage

    bundle_service = _make_bundle(tmp_path, monkeypatch)
    bundle = bundle_service.get_bundle(require_write=True)
    _seed_entity(bundle.store.db)
    _seed_attachment(bundle.store.db)
    _write_blob(Path(bundle.root_path), "attachments/a-1.png")
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / ".stardust").mkdir()
    retired_path = workspace / ".old-internal" / "materialized-entities" / "e-1"
    retired_path.mkdir(parents=True)
    (retired_path / "old.txt").write_text("old", encoding="utf-8")

    monkeypatch.setattr(internal_storage, "WRITE_INTERNAL_DIR_NAME", ".stardust")
    result = bundle.materializer.materialize("e-1", str(workspace))
    new_path = workspace / ".stardust" / "materialized-entities" / "e-1"
    assert result["materializePath"] == str(new_path)
    assert os.path.lexists(new_path)
    # 旧代残留目录不在读写面上：原样保留、内容不动。
    assert os.path.lexists(retired_path)
    assert (retired_path / "old.txt").read_text(encoding="utf-8") == "old"

    bundle.materializer.unmaterialize("e-1", str(workspace))
    assert not os.path.lexists(new_path)
    assert os.path.lexists(retired_path)
    assert (retired_path / "old.txt").read_text(encoding="utf-8") == "old"


def test_materialize_state_errors(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：软删判据换成真值（deletedAt 为 None 也拦）→ 正常实体被拦，红。

    软删实体经 `ent_repo.get`（WHERE deleted_at IS NULL）读到的是 None →
    `is soft-deleted` 那一支在真实路径上**到不了**（get 过滤在前，那一支是
    防御格）——第一断言钉这个"实际走 not found"的行为；第二断言直接驱动
    Materializer（假 repo 回带 deletedAt 的行）钉防御格的文案。
    """
    bundle_service = _make_bundle(tmp_path, monkeypatch)
    bundle = bundle_service.get_bundle(require_write=True)
    _seed_entity(bundle.store.db, entity_id="e-1", deletedAt=5)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    with pytest.raises(MaterializeStateError) as caught:
        bundle.materializer.materialize("e-1", str(workspace))
    assert str(caught.value) == "Cannot materialize: 实体 e-1 不存在"

    class _DeletedRowRepo:
        def get(self, entity_id: str) -> Any:
            return {
                "id": entity_id,
                "name": "x",
                "description": "",
                "type": "custom",
                "metadata": {},
                "deletedAt": 5,
            }

        def list_by_entity(self, entity_id: str) -> list[Any]:
            return []

    materializer = Materializer(
        _DeletedRowRepo(), bundle.att_repo, bundle.ref_repo, bundle.root_path
    )
    with pytest.raises(MaterializeStateError) as caught:
        materializer.materialize("e-1", str(workspace))
    assert str(caught.value) == "Cannot materialize: 实体 e-1 已被软删除"


def test_unmaterialize_idempotent(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：`remove_materialize_link` 的 ENOENT 早退删掉 → 无链接时反物化抛错，红。"""
    bundle_service = _make_bundle(tmp_path, monkeypatch)
    bundle = bundle_service.get_bundle(require_write=True)
    _seed_entity(bundle.store.db)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    bundle.materializer.unmaterialize("e-1", str(workspace))  # 无链接无 ref 也 ok
    assert bundle.ref_repo.list_by_entity("e-1") == []


def test_unmaterialize_all_of_entity_clears_links(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：逐 ref 的 delete 删掉 → ref 行残留，红。"""
    bundle_service = _make_bundle(tmp_path, monkeypatch)
    bundle = bundle_service.get_bundle(require_write=True)
    _seed_entity(bundle.store.db)
    _seed_attachment(bundle.store.db)
    _write_blob(Path(bundle.root_path), "attachments/a-1.png")
    ws1 = tmp_path / "ws1"
    ws2 = tmp_path / "ws2"
    ws1.mkdir()
    ws2.mkdir()
    bundle.materializer.materialize("e-1", str(ws1))
    bundle.materializer.materialize("e-1", str(ws2))
    count = bundle.materializer.unmaterialize_all_of_entity("e-1")
    assert count == 2
    assert bundle.ref_repo.list_by_entity("e-1") == []
    assert not os.path.lexists(ws1 / ".stardust" / "materialized-entities" / "e-1")
    assert not os.path.lexists(ws2 / ".stardust" / "materialized-entities" / "e-1")


def test_unmaterialize_all_in_workspace(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：`delete_by_workspace` 删掉 → 工作区 ref 行残留，红。"""
    bundle_service = _make_bundle(tmp_path, monkeypatch)
    bundle = bundle_service.get_bundle(require_write=True)
    _seed_entity(bundle.store.db, entity_id="e-1")
    _seed_entity(bundle.store.db, entity_id="e-2")
    _seed_attachment(bundle.store.db)
    _seed_attachment(bundle.store.db, attachment_id="a-2", entity_id="e-2", blobPath="attachments/a-2.png")
    _write_blob(Path(bundle.root_path), "attachments/a-1.png")
    _write_blob(Path(bundle.root_path), "attachments/a-2.png")
    workspace = tmp_path / "ws"
    workspace.mkdir()
    bundle.materializer.materialize("e-1", str(workspace))
    bundle.materializer.materialize("e-2", str(workspace))
    assert bundle.materializer.unmaterialize_all_in_workspace(str(workspace)) == 2
    assert bundle.ref_repo.list_by_workspace(str(workspace)) == []


def test_wire_workspace_fallback_hardlink(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：回落分支的 symlink 失败捕获改成只捕 OSError 之外 → 假失败（
    RuntimeError）穿透，红；EXDEV 分支删掉 → 跨卷抛错，红。"""
    from canvas.asset_center import materializer as materializer_module

    entity_dir = tmp_path / "entdir"
    entity_dir.mkdir()
    (entity_dir / "f1.png").write_text("F1")

    def boom(target: str, path: str, options: Any = None) -> Any:
        raise OSError(errno.EPERM, "no link")

    # materializer 把 symlink_dir 导进了自己的命名空间（from import）——打它的
    # 引用，不是 symlink_dir 模块的属性
    monkeypatch.setattr(materializer_module, "symlink_dir", boom)
    materialize_path = tmp_path / "ws" / ".stardust" / "materialized-entities" / "e-1"
    kind = wire_workspace(str(entity_dir), str(materialize_path))
    assert kind == "link"
    assert (materialize_path / "f1.png").read_text() == "F1"
    assert os.stat(materialize_path / "f1.png").st_ino == os.stat(entity_dir / "f1.png").st_ino


def test_wire_workspace_fallback_exdev_copies(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：EXDEV 分支删掉 → 跨卷硬链接直接抛，红（跨卷时回落到拷贝）。"""
    from canvas.asset_center import materializer as materializer_module

    entity_dir = tmp_path / "entdir"
    entity_dir.mkdir()
    (entity_dir / "f1.png").write_text("F1")
    monkeypatch.setattr(
        materializer_module, "symlink_dir",
        lambda target, path, options=None: (_ for _ in ()).throw(OSError(errno.EPERM, "no")),
    )

    def exdev_link(src: str, dst: str) -> None:
        raise OSError(errno.EXDEV, "cross-device")

    monkeypatch.setattr(os, "link", exdev_link)
    materialize_path = tmp_path / "ws" / ".stardust" / "materialized-entities" / "e-1"
    kind = wire_workspace(str(entity_dir), str(materialize_path))
    assert kind == "link"
    assert (materialize_path / "f1.png").read_text() == "F1"


def test_wire_workspace_fallback_entity_dir_enoent(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：`os.listdir` ENOENT 分支删掉 → 空派生目录时抛错，红（该分支回 "link"）。"""
    from canvas.asset_center import materializer as materializer_module

    monkeypatch.setattr(
        materializer_module, "symlink_dir",
        lambda target, path, options=None: (_ for _ in ()).throw(OSError(errno.EPERM, "no")),
    )
    kind = wire_workspace(str(tmp_path / "ghost-dir"), str(tmp_path / "ws" / "link"))
    assert kind == "link"


def test_remove_materialize_link_four_shapes(tmp_path: Path) -> None:
    """改坏：junction 判据换成 islink（不含 isjunction）→ junction 走递归删
    （3.14 抛 Cannot call rmtree），红。"""
    import _winapi

    target = tmp_path / "pool"
    target.mkdir()
    junction = tmp_path / "j"
    _winapi.CreateJunction(str(target) + "\\", str(junction))
    remove_materialize_link(str(junction))
    assert not os.path.lexists(junction)
    assert target.exists(), "junction 目标被穿"
    real_dir = tmp_path / "d"
    real_dir.mkdir()
    (real_dir / "f").write_text("X")
    remove_materialize_link(str(real_dir))
    assert not real_dir.exists()
    real_file = tmp_path / "f.txt"
    real_file.write_text("X")
    remove_materialize_link(str(real_file))
    assert not real_file.exists()
    remove_materialize_link(str(tmp_path / "missing"))  # 幂等


def test_link_attachment_swallows_eexist(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：EEXIST 吞掉删掉 → 竞争窗口的 EEXIST 抛错，红。"""
    source = tmp_path / "pool"
    source.write_text("X")
    link = tmp_path / "link"
    monkeypatch.setattr(os, "link", lambda src, dst: (_ for _ in ()).throw(OSError(errno.EEXIST, "race")))
    link_attachment(str(source), str(link))  # 不抛


def test_prune_entity_dir_removes_stale(tmp_path: Path) -> None:
    """改坏：keep 判据反掉 → 该留的被剪、该剪的留下，红。"""
    entity_dir = tmp_path / "e"
    entity_dir.mkdir()
    (entity_dir / "keep.png").write_text("K")
    (entity_dir / "stale.png").write_text("S")
    prune_entity_dir(str(entity_dir), {"keep.png"})
    assert sorted(os.listdir(entity_dir)) == ["keep.png"]
    prune_entity_dir(str(tmp_path / "missing"), set())  # ENOENT 幂等


def test_safe_lstat_and_unlink(tmp_path: Path) -> None:
    """改坏：safe_lstat 的 ENOENT→None 删掉 → 缺失路径抛错，红。"""
    assert safe_lstat(str(tmp_path / "missing")) is None
    safe_unlink(str(tmp_path / "missing"))  # 不抛
    target = tmp_path / "f"
    target.write_text("X")
    assert safe_lstat(str(target)) is not None
    safe_unlink(str(target))
    assert not target.exists()


# ── service（物化面）────────────────────────────────────────────


def test_delete_entity_global_zero_counts_when_soft_deleted(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：`deletedAt is not None` 判据换成 falsy 判 → None 也被当已删，红。"""
    bundle_service = _make_bundle(tmp_path, monkeypatch)
    bundle = bundle_service.get_bundle(require_write=True)
    _seed_entity(bundle.store.db, deletedAt=9)
    service = AssetCenter(bundle_service)
    assert service.delete_entity_global("e-1") == {
        "trashedBlobs": 0,
        "trashFailed": 0,
        "cleanedWorkspaces": 0,
    }


def test_delete_entity_global_trash_fallback_rm(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：trash_service 为 None 时 rm 换成 trash_item 必走 → 无桥直接炸，
    红（None 时回落到 rm）。"""
    bundle_service = _make_bundle(tmp_path, monkeypatch)
    bundle = bundle_service.get_bundle(require_write=True)
    _seed_entity(bundle.store.db)
    _seed_attachment(bundle.store.db)
    _write_blob(Path(bundle.root_path), "attachments/a-1.png")
    service = AssetCenter(bundle_service)
    result = service.delete_entity_global("e-1")
    assert result == {"trashedBlobs": 1, "trashFailed": 0, "cleanedWorkspaces": 0}
    assert not (Path(bundle.root_path) / "attachments").exists() or list(
        (Path(bundle.root_path) / "attachments").iterdir()
    ) == []
    assert not (Path(bundle.root_path) / "entities" / "e-1").exists()
    assert bundle.ent_repo.get_including_deleted("e-1")["deletedAt"] is not None


class _RecordingTrash:
    def __init__(self, mode: str = "record") -> None:
        self.calls: list[str] = []
        self.mode = mode

    def trash_item(self, path: str) -> None:
        self.calls.append(path)
        if self.mode == "enoent":
            raise OSError(errno.ENOENT, "gone")


def test_delete_entity_global_trash_records_human_names(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：`rename_blob_for_trash` 的调用删掉 → trash 收到 UUID 名（废纸篓里
    没有人名），红。"""
    bundle_service = _make_bundle(tmp_path, monkeypatch)
    bundle = bundle_service.get_bundle(require_write=True)
    _seed_entity(bundle.store.db)
    _seed_attachment(bundle.store.db, originalFilename="名字 图.png")
    _write_blob(Path(bundle.root_path), "attachments/a-1.png")
    trash = _RecordingTrash()
    service = AssetCenter(bundle_service, trash_service=trash)
    result = service.delete_entity_global("e-1")
    assert result["trashedBlobs"] == 1
    assert os.path.basename(trash.calls[0]) == "名字 图.png"
    assert (Path(bundle.root_path) / "attachments" / "名字 图.png").exists()


def test_delete_entity_global_trash_enoent_counted(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：ENOENT 分支删掉 → trashFailed 计数而非 trashedBlobs，红。"""
    bundle_service = _make_bundle(tmp_path, monkeypatch)
    bundle = bundle_service.get_bundle(require_write=True)
    _seed_entity(bundle.store.db)
    _seed_attachment(bundle.store.db)
    _write_blob(Path(bundle.root_path), "attachments/a-1.png")
    service = AssetCenter(bundle_service, trash_service=_RecordingTrash("enoent"))
    result = service.delete_entity_global("e-1")
    assert result == {"trashedBlobs": 1, "trashFailed": 0, "cleanedWorkspaces": 0}


def test_delete_entity_global_same_name_renames_with_suffix(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：冲突后缀循环删掉 → 第二个同名覆盖第一个（丢 blob），红。"""
    bundle_service = _make_bundle(tmp_path, monkeypatch)
    bundle = bundle_service.get_bundle(require_write=True)
    _seed_entity(bundle.store.db)
    _seed_attachment(bundle.store.db, attachment_id="a-1", originalFilename="same.png")
    _seed_attachment(
        bundle.store.db, attachment_id="a-2", blobPath="attachments/a-2.png",
        originalFilename="same.png", ord=1,
    )
    _write_blob(Path(bundle.root_path), "attachments/a-1.png", "AAA")
    _write_blob(Path(bundle.root_path), "attachments/a-2.png", "BBB")
    trash = _RecordingTrash()
    service = AssetCenter(bundle_service, trash_service=trash)
    result = service.delete_entity_global("e-1")
    assert result["trashedBlobs"] == 2
    names = sorted(os.path.basename(call) for call in trash.calls)
    assert names == ["same-2.png", "same.png"]


def test_delete_entity_global_cover_renamed(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：封面跳过判据（`cover_blob_path not in attachment_paths`）删掉 → 封面重复 trashed 两次，红。"""
    import json as json_module

    bundle_service = _make_bundle(tmp_path, monkeypatch)
    bundle = bundle_service.get_bundle(require_write=True)
    _seed_entity(
        bundle.store.db, metadataJson=json_module.dumps({"coverBlobPath": "attachments/cover.png"})
    )
    _seed_attachment(bundle.store.db)
    _write_blob(Path(bundle.root_path), "attachments/a-1.png")
    _write_blob(Path(bundle.root_path), "attachments/cover.png", "COVER")
    trash = _RecordingTrash()
    service = AssetCenter(bundle_service, trash_service=trash)
    result = service.delete_entity_global("e-1")
    assert result["trashedBlobs"] == 2
    assert os.path.basename(trash.calls[1]) == "ent-cover.png"


def test_delete_entity_global_cover_missing_enoent_counted(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：封面 ENOENT 计入 trashedBlobs 的分支删掉 → trashFailed 计数，红。"""
    import json as json_module

    bundle_service = _make_bundle(tmp_path, monkeypatch)
    bundle = bundle_service.get_bundle(require_write=True)
    _seed_entity(
        bundle.store.db, metadataJson=json_module.dumps({"coverBlobPath": "attachments/cover.png"})
    )
    _seed_attachment(bundle.store.db)
    _write_blob(Path(bundle.root_path), "attachments/a-1.png")
    service = AssetCenter(bundle_service)
    result = service.delete_entity_global("e-1")
    assert result["trashedBlobs"] == 2
    assert result["trashFailed"] == 0


def test_rename_blob_for_trash_fallbacks(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：空名/`.`/`..` 早退删掉 → 空名目标 join 出目录本身，红。"""
    bundle_service = _make_bundle(tmp_path, monkeypatch)
    service = AssetCenter(bundle_service)
    blob = tmp_path / "attachments" / "a-1.png"
    _write_blob(tmp_path, "attachments/a-1.png")
    for bad_name in ("", "  ", ".", ".."):
        assert service.rename_blob_for_trash(str(blob), bad_name) == str(blob)
    renamed = service.rename_blob_for_trash(str(blob), "nice.png")
    assert renamed == str(tmp_path / "attachments" / "nice.png")
    assert (tmp_path / "attachments" / "nice.png").exists()


def test_rename_blob_for_trash_rename_failure_falls_back(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：except 的 warn+回落删掉 → 改名失败直接抛（删除保证被破坏），红。"""
    bundle_service = _make_bundle(tmp_path, monkeypatch)
    service = AssetCenter(bundle_service)
    blob = tmp_path / "attachments" / "a-1.png"
    _write_blob(tmp_path, "attachments/a-1.png")
    monkeypatch.setattr(os, "rename", lambda src, dst: (_ for _ in ()).throw(OSError(errno.EPERM, "locked")))
    assert service.rename_blob_for_trash(str(blob), "nice.png") == str(blob)


def test_service_materialize_state_error_404_envelope(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：MaterializeStateError → NotFound 的翻译删掉 → 500 而非 404，红。"""
    bundle_service = _make_bundle(tmp_path, monkeypatch)
    bundle_service.get_bundle(require_write=True)
    service = AssetCenter(bundle_service)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    with pytest.raises(NotFoundError) as caught:
        service.materialize("ghost", str(workspace))
    assert caught.value.get_response() == {
        "code": "entity_not_found",
        "message": "Cannot materialize: 实体 ghost 不存在",
    }


def test_service_unmaterialize_missing_bundle_quirk(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：bundle None 分支删掉 → 空 bundle 时 AttributeError（应为
    NotFound entity_not_found 的反直觉格），红。

    注意：真实路径上 require_write=True 要么建库要么抛 503，None 到不了——
    这是防御格，用 _get_bundle 桩驱动它。
    """
    service = AssetCenter(AssetCenterBundleOps())
    monkeypatch.setattr(service, "_get_bundle", lambda require_write: None)
    with pytest.raises(NotFoundError) as caught:
        service.unmaterialize_from_workspace("e-1", "C:\\ws")
    assert caught.value.get_response()["code"] == "entity_not_found"


# ── canvas_drop ────────────────────────────────────────────────


def test_media_type_for_attachment_kind() -> None:
    """改坏：document → file 映射删掉 → 碰撞盒按 image 卡尺寸算（350×350 而非
    350×76），红。"""
    assert media_type_for_attachment_kind("document") == "file"
    assert media_type_for_attachment_kind("image") == "image"


class _FakeCanvas:
    def __init__(self, nodes: list[dict[str, Any]] | None = None) -> None:
        self.nodes = nodes or []
        self.deleted: list[list[str]] = []

    async def get_canvas(self) -> dict[str, Any]:
        return {"mode": "workflow", "nodes": self.nodes}

    async def add_node_by_asset(self, asset: Any, position: Any) -> str:
        return "node-1"

    async def delete_nodes(self, node_ids: list[str]) -> Any:
        self.deleted.append(node_ids)
        return {}


class _FakeFilesImport:
    def import_external(self, paths: list[str]) -> dict[str, Any]:
        return {"ok": True, "imported": [{"id": "vault-1"}], "errors": []}


class _FakeAssets:
    def __init__(self) -> None:
        self.row: Any = None
        self.updated: list[tuple[Any, Any]] = []

    def get(self, asset_id: str) -> Any:
        return self.row

    def update(self, asset_id: str, patch: dict[str, Any]) -> None:
        self.updated.append((asset_id, patch))
        self.row = {**(self.row or {}), **patch}


class _FakeGroup:
    async def group_nodes(self, node_ids: list[str], options: dict[str, Any]) -> dict[str, Any]:
        return {"groupId": "group-1"}


def _make_drop(tmp_path: Path, monkeypatch: Any, **overrides: Any) -> tuple[AssetCenterCanvasDrop, dict[str, Any]]:
    bundle_service = _make_bundle(tmp_path, monkeypatch)
    bundle = bundle_service.get_bundle(require_write=True)
    _seed_entity(bundle.store.db)
    _seed_attachment(bundle.store.db)
    _write_blob(Path(bundle.root_path), "attachments/a-1.png", "BLOB")
    from canvas.asset_center.service import AssetCenter as Service

    fakes: dict[str, Any] = {
        "canvas": _FakeCanvas(),
        "files_import": _FakeFilesImport(),
        "assets": _FakeAssets(),
        "canvas_group": _FakeGroup(),
    }
    fakes["assets"].row = {"id": "vault-1", "type": "image", "metadata": {"model": ""}}
    fakes.update(overrides)
    drop = AssetCenterCanvasDrop(
        Service(bundle_service),
        fakes["canvas"],
        fakes["files_import"],
        fakes["assets"],
        fakes["canvas_group"],
    )
    return drop, fakes


def test_drop_single_attachment_lands_at_origin(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：find_free_position 的无落点分支删掉 → 位置 None 直接炸，红。"""
    drop, fakes = _make_drop(tmp_path, monkeypatch)
    result = asyncio.run(drop.drop_entity_to_canvas("e-1", None, None))
    assert result == {"ok": True, "groupId": None, "nodeIds": ["node-1"]}


def test_drop_occupied_canvas_shifts_right(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：occupied 矩形把 size 缺省 350/200 换成 0 → 碰撞判错，落点压在
    占位节点上，红。"""
    canvas = _FakeCanvas(
        [
            {
                "id": "n-1",
                "type": "image",
                "positions": {"workflow": {"x": 0, "y": 0}},
                "size": {"width": 350, "height": 350},
            }
        ]
    )
    drop, fakes = _make_drop(tmp_path, monkeypatch, canvas=canvas)
    positions: list[Any] = []
    original = canvas.add_node_by_asset

    async def recording(asset: Any, position: Any) -> str:
        positions.append(position)
        return "node-1"

    canvas.add_node_by_asset = recording  # type: ignore[method-assign]
    asyncio.run(drop.drop_entity_to_canvas("e-1", None, None))
    assert positions[0]["x"] == 450, "没让开占位节点"


def test_drop_anchor_collision_shifts_down(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：anchor 的 shiftAxis 改成 x → 落点横移而非下移，红。"""
    canvas = _FakeCanvas(
        [
            {
                "id": "n-1",
                "type": "image",
                "positions": {"workflow": {"x": 0, "y": 0}},
                "size": {"width": 350, "height": 350},
            }
        ]
    )
    drop, fakes = _make_drop(tmp_path, monkeypatch, canvas=canvas)
    positions: list[Any] = []
    original = canvas.add_node_by_asset

    async def recording(asset: Any, position: Any) -> str:
        positions.append(position)
        return "node-1"

    canvas.add_node_by_asset = recording  # type: ignore[method-assign]
    asyncio.run(drop.drop_entity_to_canvas("e-1", {"x": 0, "y": 0}, None))
    assert positions[0] == {"x": 0, "y": 450}


def test_drop_metadata_forward_merges(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：fwd 的合并改成整份替换 → 原有 metadata.model 被冲掉，红
    （metadata 浅合并：原有键保留，同键由 fwd 覆盖）。"""
    import json as json_module

    bundle_service = _make_bundle(tmp_path, monkeypatch)
    bundle = bundle_service.get_bundle(require_write=True)
    _seed_entity(bundle.store.db)
    _seed_attachment(
        bundle.store.db,
        metaJson=json_module.dumps({"prompt": "P1", "user_desc": "D1"}),
    )
    _write_blob(Path(bundle.root_path), "attachments/a-1.png")
    from canvas.asset_center.service import AssetCenter as Service

    fakes: dict[str, Any] = {
        "canvas": _FakeCanvas(),
        "files_import": _FakeFilesImport(),
        "assets": _FakeAssets(),
        "canvas_group": _FakeGroup(),
    }
    fakes["assets"].row = {"id": "vault-1", "type": "image", "metadata": {"model": ""}}
    drop = AssetCenterCanvasDrop(
        Service(bundle_service), fakes["canvas"], fakes["files_import"],
        fakes["assets"], fakes["canvas_group"],
    )
    asyncio.run(drop.drop_entity_to_canvas("e-1", None, None))
    assert fakes["assets"].updated[0][1] == {
        "metadata": {"model": "", "prompt": "P1", "description": "D1"}
    }


def test_drop_rollback_on_second_node_failure(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：回滚的 delete_nodes 删掉 → 失败后第一张节点残留（半截状态），红。"""
    bundle_service = _make_bundle(tmp_path, monkeypatch)
    bundle = bundle_service.get_bundle(require_write=True)
    _seed_entity(bundle.store.db)
    _seed_attachment(bundle.store.db)
    _seed_attachment(
        bundle.store.db, attachment_id="a-2", blobPath="attachments/a-2.png", ord=1
    )
    _write_blob(Path(bundle.root_path), "attachments/a-1.png")
    _write_blob(Path(bundle.root_path), "attachments/a-2.png")
    from canvas.asset_center.service import AssetCenter as Service

    canvas = _FakeCanvas()
    calls: list[str] = []

    async def flaky(asset: Any, position: Any) -> str:
        calls.append(asset["id"])
        if len(calls) == 2:
            raise BadRequestError({"code": "invalid_request", "message": "boom"})
        return f"node-{len(calls)}"

    canvas.add_node_by_asset = flaky  # type: ignore[method-assign]
    fakes: dict[str, Any] = {
        "canvas": canvas,
        "files_import": _FakeFilesImport(),
        "assets": _FakeAssets(),
        "canvas_group": _FakeGroup(),
    }
    fakes["assets"].row = {"id": "vault-1", "type": "image", "metadata": {"model": ""}}
    drop = AssetCenterCanvasDrop(
        Service(bundle_service), fakes["canvas"], fakes["files_import"],
        fakes["assets"], fakes["canvas_group"],
    )
    with pytest.raises(BadRequestError):
        asyncio.run(drop.drop_entity_to_canvas("e-1", None, None))
    assert canvas.deleted == [["node-1"]]


def test_drop_missing_collaborator_raises(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：缺协作件的早退删掉 → None 协作件被调用（AttributeError 而非
    带重建提示的 RuntimeError），红。"""
    bundle_service = _make_bundle(tmp_path, monkeypatch)
    bundle_service.get_bundle(require_write=True)
    from canvas.asset_center.service import AssetCenter as Service

    drop = AssetCenterCanvasDrop(
        Service(bundle_service), None, None, None, None
    )
    with pytest.raises(RuntimeError) as caught:
        asyncio.run(drop.drop_entity_to_canvas("e-1", None, None))
    assert "需要 FilesImportService" in str(caught.value)


def test_drop_entity_not_found(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：404 翻译删掉 → None 实体继续走（AttributeError），红。"""
    drop, _ = _make_drop(tmp_path, monkeypatch)
    with pytest.raises(NotFoundError) as caught:
        asyncio.run(drop.drop_entity_to_canvas("ghost", None, None))
    assert caught.value.get_response()["code"] == "entity_not_found"


def test_vault_assets_bridge_update_missing_row(tmp_path: Path) -> None:
    """改坏：缺行判据删掉 → commit_changes 对 None 行崩溃（KeyError），红
    （bridge 的 ValueError 是"行不在库"的显式信号）。"""
    from canvas.asset_center.canvas_drop import VaultAssetsBridge as Bridge

    class _Vault:
        def get(self, asset_id: Any) -> Any:
            return None

        def commit_changes(self, rows: Any, tags: Any) -> None:  # pragma: no cover
            raise AssertionError("不该走到这里")

        def canvas_tags(self) -> Any:
            return None

    bridge = Bridge(_Vault())
    with pytest.raises(ValueError):
        bridge.update("ghost", {"metadata": {"x": 1}})
