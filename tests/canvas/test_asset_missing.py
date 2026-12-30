"""`canvas/asset_missing.py` 三支的逐格契约测试（正常 + 边界 + 异常）。

覆盖面（三支服务函数 + 路径算术）：

| 组 | 覆盖点 |
|---|---|
| 合并候选 | 四道前置闸 + 只 warn 那一格 |
| 删除死行 | 不在册静默 / 非 missing 抛 |
| 区内改绑 | 穿越 / stat / 占位合并 / `mark_active` |
| 区外拷入 | 取名 → 标记 → 拷 → 改绑 → 回滚 |
| 路径算术 | `is_external` 怎么判（绝对路径 + 逃出工作区） |

**这些用例跑的是"服务层 + 真的 `Vault`"**（用的是 `Vault` 开的真库，不是打桩的
假 vault）：四步棋的原子性、`metadata` 的合并方向、候选列的清法都只在真存储上才看得见。
路由层那两格（DTO / 400 / 500 白名单）在 `tests/server/test_asset_tags_routes.py`。
"""

from __future__ import annotations

import os
import posixpath
from pathlib import Path
from typing import Any

import pytest

from canvas.asset_missing import (
    MissingAssetRejectedError,
    locate_missing_asset,
    merge_missing_candidate,
    remove_missing_asset,
)
from canvas.vault import ASSET_STATUS_ACTIVE, ASSET_STATUS_MISSING, Vault


def _vault(tmp_path: Path) -> Vault:
    return Vault(tmp_path / "ws")


def _enroll(vault: Vault, relative_path: str, content: bytes = b"payload") -> dict[str, Any]:
    """经真实入册路径放一行（`enroll_asset` 是唯一写者路径）。"""
    workspace = vault.workspace_dir
    abs_path = workspace / relative_path
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    abs_path.write_bytes(content)
    outcome = vault.enroll_asset(str(abs_path))
    assert outcome.kind == "enrolled"
    assert outcome.record is not None
    return outcome.record


def _make_missing(vault: Vault, asset_id: str, now_ms: int = 1_770_000_000_000) -> None:
    assert vault.mark_missing(asset_id, now_ms) is True


# ── merge_missing_candidate：四道前置闸 ─────────────────────────────


def test_merge_writes_the_merged_row_and_drops_the_candidate(tmp_path: Path) -> None:
    """正常：missing 行接管候选的路径与身份，候选行消失。"""
    vault = _vault(tmp_path)
    candidate = _enroll(vault, "media/cand.png", b"same-bytes")
    missing = _enroll(vault, "media/gone.png", b"same-bytes")
    _make_missing(vault, missing["id"])
    assert vault.set_candidate(missing["id"], candidate["id"], candidate["path"], 1) is True

    merge_missing_candidate(vault, missing["id"], candidate["id"], 1_770_000_000_999)

    assert vault.get(candidate["id"]) is None
    row = vault.get(missing["id"])
    assert row["status"] == ASSET_STATUS_ACTIVE
    assert row["path"] == candidate["path"]
    assert row["name"] == candidate["name"]
    assert row["fileSize"] == candidate["fileSize"]
    assert row["quick_hash"] == candidate["quick_hash"]
    assert row["mime_type"] == candidate["mime_type"]
    assert (row["candidate_asset_id"], row["candidate_path"]) == (None, None)
    assert row["updated_at"] == 1_770_000_000_999


def test_merge_metadata_covers_the_candidate_and_keeps_the_missing_type(tmp_path: Path) -> None:
    """合并方向：`{**候选, **missing}`（覆盖方是 missing），`type` 也是 missing 优先。"""
    vault = _vault(tmp_path)
    candidate = _enroll(vault, "media/cand.md", b"text")
    missing = _enroll(vault, "media/gone.md", b"text")
    _make_missing(vault, missing["id"])
    assert (
        vault.commit_changes(
            [{**vault.get(missing["id"]), "metadata": {"shared": "missing", "only_missing": True}}],
            vault.canvas_tags(),
        )
        is None
    )
    assert (
        vault.commit_changes(
            [{**vault.get(candidate["id"]), "metadata": {"shared": "candidate", "only_candidate": True}}],
            vault.canvas_tags(),
        )
        is None
    )
    merge_missing_candidate(vault, missing["id"], candidate["id"], 1)

    metadata = vault.get(missing["id"])["metadata"]
    assert metadata == {"shared": "missing", "only_candidate": True, "only_missing": True}
    # ★ **键序随合并展开**（`{**候选, **missing}`）：同名键留在**原位**、
    # 新键追加在后（序列化与落盘字节都吃这个序）。
    assert list(metadata) == ["shared", "only_candidate", "only_missing"]


def test_merge_type_direction_missing_wins_when_both_rows_have_one(tmp_path: Path) -> None:
    """★ `type` 的合并方向：两行都有 `type` 且**不同** ⇒ 取 missing 那一份。

    `__type` 与普通 metadata 键同路合并（**覆盖方 missing 优先**）；
    本模块的 `type` 在读口被剥成行上的独立键，等价判据是 `_merged_missing_type` 的
    "missing 有字符串 `type` 就取它"。**两行同 type 时两种写法末态一样**——所以本格把两行
    设成不同才咬得住方向（`test_merge_metadata_covers_the_candidate_and_keeps_the_missing_type`
    只断言了 metadata，那一格看不见这里）。第二对钉另一半支路：missing 没有 `type` ⇒ 继承候选的。
    """
    vault = _vault(tmp_path)
    candidate = _enroll(vault, "media/cand.png", b"one")
    missing = _enroll(vault, "media/gone.png", b"two")
    _make_missing(vault, missing["id"])
    assert (
        vault.commit_changes([{**vault.get(candidate["id"]), "type": "image"}], vault.canvas_tags())
        is None
    )
    assert (
        vault.commit_changes([{**vault.get(missing["id"]), "type": "video"}], vault.canvas_tags())
        is None
    )
    merge_missing_candidate(vault, missing["id"], candidate["id"], 1)
    assert vault.get(missing["id"])["type"] == "video"

    candidate2 = _enroll(vault, "media/cand2.png", b"three")
    missing2 = _enroll(vault, "media/gone2.png", b"four")
    _make_missing(vault, missing2["id"])
    assert (
        vault.commit_changes([{**vault.get(candidate2["id"]), "type": "audio"}], vault.canvas_tags())
        is None
    )
    assert (
        vault.commit_changes([{**vault.get(missing2["id"]), "type": None}], vault.canvas_tags())
        is None
    )
    merge_missing_candidate(vault, missing2["id"], candidate2["id"], 1)
    assert vault.get(missing2["id"])["type"] == "audio"


def test_merge_rejects_every_precondition_with_the_original_message(tmp_path: Path) -> None:
    """四道闸各自那一句（**文本完全一致**，含"候选人那句有 `(got …)`、missing 那句没有"）。"""
    vault = _vault(tmp_path)
    candidate = _enroll(vault, "media/cand.png")
    missing = _enroll(vault, "media/gone.png")
    _make_missing(vault, missing["id"])

    with pytest.raises(MissingAssetRejectedError) as raised:
        merge_missing_candidate(vault, "ghost", candidate["id"], 1)
    assert str(raised.value) == "缺失资产 ghost 不存在"

    with pytest.raises(MissingAssetRejectedError) as raised:
        merge_missing_candidate(vault, candidate["id"], candidate["id"], 1)
    assert str(raised.value) == f"asset {candidate['id']} is not in 'missing' state"

    with pytest.raises(MissingAssetRejectedError) as raised:
        merge_missing_candidate(vault, missing["id"], "ghost", 1)
    assert str(raised.value) == "候选资产 ghost 不存在"

    with pytest.raises(MissingAssetRejectedError) as raised:
        merge_missing_candidate(vault, missing["id"], missing["id"], 1)
    assert str(raised.value) == (
        f"candidate {missing['id']} is not 'active' (got {ASSET_STATUS_MISSING})"
    )


def test_merge_respects_the_caller_when_the_hint_disagrees(tmp_path: Path) -> None:
    """只 warn 不拦（日志里的 `honouring caller`）：提示与实参不同也按实参做。"""
    vault = _vault(tmp_path)
    hinted = _enroll(vault, "media/hinted.png")
    actual = _enroll(vault, "media/actual.png")
    missing = _enroll(vault, "media/gone.png")
    _make_missing(vault, missing["id"])
    assert vault.set_candidate(missing["id"], hinted["id"], hinted["path"], 1) is True

    merge_missing_candidate(vault, missing["id"], actual["id"], 1)

    assert vault.get(missing["id"])["path"] == actual["path"]
    assert vault.get(hinted["id"]) is not None  # 不是提示那一行被并掉


# ── remove_missing_asset ──────────────────────────────────────────


def test_remove_missing_deletes_the_row(tmp_path: Path) -> None:
    """正常：死行从库里消失。"""
    vault = _vault(tmp_path)
    missing = _enroll(vault, "media/gone.png")
    _make_missing(vault, missing["id"])

    remove_missing_asset(vault, missing["id"], 1_770_000_000_777)

    assert vault.get(missing["id"]) is None
    assert list(vault.list_missing()) == []


def test_remove_missing_is_silent_for_unknown_ids_and_rejects_active_rows(tmp_path: Path) -> None:
    """边界：不在册（查无行）**静默成功**（提前返回）；active 行抛那一句。"""
    vault = _vault(tmp_path)
    active = _enroll(vault, "media/alive.png")

    remove_missing_asset(vault, "ghost", 1)  # 不抛
    assert vault.get(active["id"]) is not None

    with pytest.raises(MissingAssetRejectedError) as raised:
        remove_missing_asset(vault, active["id"], 1)
    assert str(raised.value) == (
        f"asset {active['id']} is not in 'missing' state (got {ASSET_STATUS_ACTIVE})"
    )


# ── locate_missing_asset：区内那一支 ────────────────────────────────


def test_locate_inside_the_workspace_rebinds_the_same_row(tmp_path: Path) -> None:
    """正常（区内）：**同一行**改绑到新路径，`id` 不变、行回 active。"""
    vault = _vault(tmp_path)
    missing = _enroll(vault, "media/gone.png")
    _make_missing(vault, missing["id"])
    moved = vault.workspace_dir / "media" / "moved.png"
    moved.write_bytes(b"payload")

    locate_missing_asset(vault, vault.workspace_dir, missing["id"], "media/moved.png", 1)

    row = vault.get(missing["id"])
    assert row["id"] == missing["id"]
    assert row["status"] == ASSET_STATUS_ACTIVE
    assert row["path"] == "media/moved.png"
    assert row["name"] == "moved.png"
    assert row["fileSize"] == len(b"payload")
    assert row["quick_hash"] != ""
    assert row["mime_type"] == "image/png"
    assert (row["candidate_asset_id"], row["candidate_path"]) == (None, None)


def test_locate_accepts_a_windows_style_relative_path(tmp_path: Path) -> None:
    """反斜杠先归一：`media\\moved.png` 与 `media/moved.png` 落到同一条相对路径。"""
    vault = _vault(tmp_path)
    missing = _enroll(vault, "media/gone.png")
    _make_missing(vault, missing["id"])
    (vault.workspace_dir / "media" / "moved.png").write_bytes(b"payload")

    locate_missing_asset(vault, vault.workspace_dir, missing["id"], r"media\moved.png", 1)

    assert vault.get(missing["id"])["path"] == "media/moved.png"


def test_locate_rejects_a_path_that_escapes_the_workspace(tmp_path: Path) -> None:
    """穿越拒绝：消息文本完全一致，且**行一点没动**。"""
    vault = _vault(tmp_path)
    missing = _enroll(vault, "media/gone.png")
    _make_missing(vault, missing["id"])

    with pytest.raises(MissingAssetRejectedError) as raised:
        locate_missing_asset(vault, vault.workspace_dir, missing["id"], "../outside.png", 1)

    assert str(raised.value) == "manual_locate：检测到路径越界，已拒绝：../outside.png"
    assert vault.get(missing["id"])["status"] == ASSET_STATUS_MISSING


def test_locate_reports_a_missing_target_with_the_node_style_code(tmp_path: Path) -> None:
    """`stat` 失败那一句：`manual_locate: cannot stat <abs>: <err>`。

    ★ `ENOENT` 这一段**必须**在消息里（哪怕它的 errno 不在 500 白名单里）：路由层的
    两档是拿消息文本判的，格式要与 `_node_error_message` 的组法同形。
    """
    vault = _vault(tmp_path)
    missing = _enroll(vault, "media/gone.png")
    _make_missing(vault, missing["id"])

    with pytest.raises(MissingAssetRejectedError) as raised:
        locate_missing_asset(vault, vault.workspace_dir, missing["id"], "media/nowhere.png", 1)

    text = str(raised.value)
    assert text.startswith("manual_locate: cannot stat ")
    assert "ENOENT" in text


def test_locate_merges_into_an_occupant_of_the_target_path(tmp_path: Path) -> None:
    """占位那一支：目标路径已有**别人**的行 ⇒ 并进来，不新建。"""
    vault = _vault(tmp_path)
    occupant = _enroll(vault, "media/target.png", b"occupant")
    missing = _enroll(vault, "media/gone.png", b"occupant")
    _make_missing(vault, missing["id"])

    locate_missing_asset(vault, vault.workspace_dir, missing["id"], "media/target.png", 1)

    assert vault.get(occupant["id"]) is None  # 占位行被并掉了
    row = vault.get(missing["id"])
    assert row["status"] == ASSET_STATUS_ACTIVE
    assert row["path"] == "media/target.png"


def test_locate_ignores_an_occupant_that_is_the_row_itself(tmp_path: Path) -> None:
    """占位判定的边界：占位行就是本行（`occupant` 与 missing 同 `id`）时**不合并**，走正常的改绑那一支。"""
    vault = _vault(tmp_path)
    missing = _enroll(vault, "media/gone.png")
    _make_missing(vault, missing["id"])

    locate_missing_asset(vault, vault.workspace_dir, missing["id"], "media/gone.png", 1)

    assert vault.get(missing["id"])["status"] == ASSET_STATUS_ACTIVE


# ── locate_missing_asset：区外那一支 ────────────────────────────────


def test_locate_outside_copies_the_file_in_and_keeps_the_original(tmp_path: Path) -> None:
    """正常（区外）：拷进工作区（**原名不动**）、行改绑到拷贝那一份。"""
    vault = _vault(tmp_path)
    missing = _enroll(vault, "media/gone.png", b"external")
    _make_missing(vault, missing["id"])
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"external")

    locate_missing_asset(vault, vault.workspace_dir, missing["id"], str(outside), 1)

    row = vault.get(missing["id"])
    assert row["status"] == ASSET_STATUS_ACTIVE
    assert row["path"] == "media/outside.png"
    assert (vault.workspace_dir / "media" / "outside.png").read_bytes() == b"external"
    assert outside.exists()  # 拷，不是移


def test_locate_outside_uses_the_first_free_name_on_collision(tmp_path: Path) -> None:
    """撞名加 `(1)`（`Vault.unique_path` 的取名序）。"""
    vault = _vault(tmp_path)
    missing = _enroll(vault, "media/gone.png", b"external")
    _make_missing(vault, missing["id"])
    (vault.workspace_dir / "media" / "outside.png").write_bytes(b"someone-else")
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"external")

    locate_missing_asset(vault, vault.workspace_dir, missing["id"], str(outside), 1)

    assert vault.get(missing["id"])["path"] == "media/outside(1).png"
    assert (vault.workspace_dir / "media" / "outside.png").read_bytes() == b"someone-else"
    assert (vault.workspace_dir / "media" / "outside(1).png").read_bytes() == b"external"


def test_locate_outside_marks_the_echo_before_copying_and_burns_it_on_failure(tmp_path: Path) -> None:
    """**先标记后拷**＋ 失败**烧标记**——用一个假闸记录调用序。"""
    vault = _vault(tmp_path)
    missing = _enroll(vault, "media/gone.png")
    _make_missing(vault, missing["id"])
    # 造一个"拷贝失败"：**源是一个目录**（`open(source, "rb")` 在本机抛 `PermissionError`，
    # 属 `OSError` 一族）。这一格不碰目标路径，所以失败后没有半截文件要收。
    outside = tmp_path / "outside_dir"
    outside.mkdir()

    class _Echo:
        def __init__(self) -> None:
            self.consumed: list[str] = []

        def consume_expected_add(self, rel_path: str) -> bool:
            self.consumed.append(rel_path)
            return True

    class _Gate:
        def __init__(self) -> None:
            self.echo = _Echo()
            self.marks: list[str] = []

        def expect_add(self, rel_path: str) -> None:
            self.marks.append(rel_path)

    gate = _Gate()

    with pytest.raises(MissingAssetRejectedError) as raised:
        locate_missing_asset(vault, vault.workspace_dir, missing["id"], str(outside), 1, gate)

    assert gate.marks == ["media/outside_dir"]  # 标记先落（在拷贝之前）
    assert gate.echo.consumed == ["media/outside_dir"]  # 失败把它烧了
    assert str(raised.value).startswith(
        f"locate_external：复制失败：{outside} → "
    )
    assert "EACCES" in str(raised.value) or "EPERM" in str(raised.value)
    assert vault.get(missing["id"])["status"] == ASSET_STATUS_MISSING  # 行没动
    assert not (vault.workspace_dir / "media" / "outside_dir").exists()


def test_locate_outside_rolls_the_copy_back_when_the_rebind_fails(tmp_path: Path) -> None:
    """改绑失败 → 烧标记 + **把刚拷进来的那份删掉**。"""
    vault = _vault(tmp_path)
    missing = _enroll(vault, "media/gone.png")
    _make_missing(vault, missing["id"])
    # 让改绑那一支失败：`mark_active` 收到一个 `path` 为空的场景不好造 ⇒ 直接把
    # `_manual_locate` 换成抛错的桩，让拷完之后的改绑那一跳失败。
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"external")
    original_manual_locate = None

    import canvas.asset_missing as module

    original_manual_locate = module._manual_locate

    def _explode(*args: Any, **kwargs: Any) -> None:
        raise MissingAssetRejectedError("manual_locate: cannot stat boom")

    module._manual_locate = _explode  # type: ignore[assignment]
    try:
        with pytest.raises(MissingAssetRejectedError) as raised:
            locate_missing_asset(vault, vault.workspace_dir, missing["id"], str(outside), 1)
    finally:
        module._manual_locate = original_manual_locate  # type: ignore[assignment]

    assert str(raised.value) == "manual_locate: cannot stat boom"
    assert not (vault.workspace_dir / "media" / "outside.png").exists()  # 回滚掉了
    assert vault.get(missing["id"])["status"] == ASSET_STATUS_MISSING


def test_locate_outside_rejects_a_row_that_is_not_missing(tmp_path: Path) -> None:
    """区外那一支的前置闸：非 missing 态那一句**带 `(got …)`**。"""
    vault = _vault(tmp_path)
    active = _enroll(vault, "media/alive.png")
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"external")

    with pytest.raises(MissingAssetRejectedError) as raised:
        locate_missing_asset(
            vault, vault.workspace_dir, active["id"], str(outside), 1
        )

    assert str(raised.value) == (
        f"asset {active['id']} is not in 'missing' state (got {ASSET_STATUS_ACTIVE})"
    )


# ── 路径算术：is_external 怎么判 ───────────────────────────────


def test_locate_routes_an_absolute_path_inside_the_workspace_to_the_inside_branch(
    tmp_path: Path,
) -> None:
    """工作区**内**的绝对路径 ⇒ 区内那一支（`escaped_workspace` 为假）——不许当成区外。"""
    vault = _vault(tmp_path)
    missing = _enroll(vault, "media/gone.png")
    _make_missing(vault, missing["id"])
    inside_abs = vault.workspace_dir / "media" / "inside.png"
    inside_abs.write_bytes(b"payload")

    locate_missing_asset(vault, vault.workspace_dir, missing["id"], str(inside_abs), 1)

    row = vault.get(missing["id"])
    assert row["status"] == ASSET_STATUS_ACTIVE
    assert posixpath.basename(row["path"]) == "inside.png"
    assert os.path.exists(inside_abs)


def test_locate_treats_a_row_whose_own_path_left_the_workspace_as_external(tmp_path: Path) -> None:
    """区外的绝对路径 ⇒ 拷入那一支（`is_external` 为真）：行上的路径变成工作区里的相对路径。"""
    vault = _vault(tmp_path)
    missing = _enroll(vault, "media/gone.png", b"outside-bytes")
    _make_missing(vault, missing["id"])
    outside = tmp_path / "elsewhere" / "outside.png"
    outside.parent.mkdir(parents=True, exist_ok=True)
    outside.write_bytes(b"outside-bytes")

    locate_missing_asset(vault, vault.workspace_dir, missing["id"], str(outside), 1)

    row = vault.get(missing["id"])
    assert row["status"] == ASSET_STATUS_ACTIVE
    assert row["path"] == "media/outside.png"
