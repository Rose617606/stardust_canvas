r"""`canvas.generation_references.resolve_reference_asset_ids` 的逐条判据。

判据按 `canvas.generation_references` 模块 docstring 的判定表逐格展开：
空表回空表、URL 跳过、画布引用 URI 跳过、物化目录与临时目录跳过、
越界跳过、查库命中用已有行、未命中入册、入册被拒记 warning、
单条抛错不带走整批——每一格都有一条用例钉住。
"""

from __future__ import annotations

import logging
import posixpath
from pathlib import Path
from typing import Any

import pytest

from canvas.generation_references import resolve_reference_asset_ids
from canvas.vault import EnrollOutcome


class FakeVault:
    """只实现这一跳用到的两个口（`get_by_path` / `enroll_asset`）。"""

    def __init__(
        self,
        rows: dict[str, dict[str, Any]] | None = None,
        *,
        enroll_ok: bool = True,
        raise_on: str | None = None,
    ) -> None:
        self.rows = rows or {}
        self.enroll_ok = enroll_ok
        self.raise_on = raise_on
        self.enrolled: list[str] = []
        self.looked_up: list[str] = []

    def get_by_path(self, rel: str) -> dict[str, Any] | None:
        self.looked_up.append(rel)
        if self.raise_on == "get":
            raise RuntimeError("boom")
        return self.rows.get(rel)

    def enroll_asset(self, abs_path: str) -> EnrollOutcome:
        self.enrolled.append(abs_path)
        if self.raise_on == "enroll":
            raise RuntimeError("boom")
        if not self.enroll_ok:
            return EnrollOutcome.rejected("outside-workspace")
        record = {"id": f"asset-{len(self.enrolled)}", "path": "x"}
        self.rows[posixpath.basename(abs_path).replace("\\", "/")] = record
        return EnrollOutcome.enrolled(record, inserted=True)


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    return tmp_path


def resolve(vault: FakeVault, workspace: Path, paths: list[Any]) -> list[str]:
    return resolve_reference_asset_ids(
        vault=vault, workspace_dir=workspace, paths=paths
    )


def test_空表回空表() -> None:
    """入参为空表 ⇒ 直接回空表，不查库、不入册。"""
    assert resolve_reference_asset_ids(
        vault=FakeVault(), workspace_dir=Path("/nonexistent"), paths=[]
    ) == []


@pytest.mark.parametrize(
    "raw",
    ["http://x/a.png", "https://x/a.png", "HTTPS://X/A.PNG"],
    ids=["http", "https", "大小写混写"],
)
def test_http_url_跳过(workspace: Path, raw: str) -> None:
    """`http://` / `https://` 开头（大小写不敏感）的引用跳过：CDN 引用走 params，不进资产库。"""
    vault = FakeVault()
    assert resolve(vault, workspace, [raw]) == []
    assert vault.looked_up == []
    assert vault.enrolled == []


def test_画布引用_uri_跳过(workspace: Path) -> None:
    """画布引用 URI 跳过：判据是 `group_execution.is_canvas_reference_uri`，
    前缀是 `group_execution.CANVAS_REFERENCE_PREFIX`（`stardust-ref:`）。"""
    from canvas.group_execution import is_canvas_reference_uri

    vault = FakeVault()
    assert resolve(vault, workspace, ["stardust-ref:%7B%22kind%22%3A%22image%22%7D"]) == []
    assert vault.enrolled == []
    # 非 stardust 前缀不当作画布引用。
    assert is_canvas_reference_uri("bogus-ref:%7B%22kind%22%3A%22image%22%7D") is False


def test_物化目录下的路径_跳过(workspace: Path) -> None:
    """落在物化目录（`canvas_references.CANVAS_REFERENCE_MATERIALIZED_DIRS`）下的路径跳过。"""
    vault = FakeVault()
    assert resolve(vault, workspace, [".stardust/canvas-references/aa/bb.png"]) == []
    assert vault.enrolled == []


def test_临时目录下的路径_跳过(workspace: Path) -> None:
    """落在 `.stardust/.tmp/` 下的临时件跳过。"""
    vault = FakeVault()
    assert resolve(vault, workspace, [".stardust/.tmp/scratch.png"]) == []
    assert vault.enrolled == []


def test_工作区外的路径_跳过(workspace: Path) -> None:
    """越界路径（`..` 开头／绝对路径／解析抛错）跳过，不入册。"""
    vault = FakeVault()
    assert resolve(vault, workspace, ["../../etc/passwd"]) == []
    assert vault.enrolled == []


def test_命中已有行_不入户(workspace: Path) -> None:
    """`Vault.get_by_path` 命中 ⇒ 直接用那一行的 id，不触发入册（**先查库、后入册**）。"""
    vault = FakeVault(rows={"pic.png": {"id": "asset-hit"}})
    assert resolve(vault, workspace, ["pic.png"]) == ["asset-hit"]
    assert vault.enrolled == []


def test_没命中_入册后用新行的_id(workspace: Path) -> None:
    """查库未命中 ⇒ `Vault.enroll_asset` 入册，用新行的 id 作为结果。"""
    vault = FakeVault()
    assert resolve(vault, workspace, ["pic.png"]) == ["asset-1"]
    # 入册拿的是**绝对路径**（与 vault 那一侧的契约一致）。
    assert Path(vault.enrolled[0]).is_absolute()


def test_入册被拒_这一条丢掉并记_warning(
    workspace: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """入册被拒 ⇒ 这一条丢掉、不补位，出参只装真正可用的 id；
    **丢要出声**——被拒记 warning（禁止静默失败）。"""
    vault = FakeVault(enroll_ok=False)
    with caplog.at_level(logging.WARNING, logger="canvas.generation_references"):
        assert resolve(vault, workspace, ["pic.png"]) == []
    assert any("入册被拒" in record.message for record in caplog.records)


def test_查库抛错_只丢这一条(workspace: Path) -> None:
    """逐条 best-effort：单条查库／入册抛错只丢这一条，不带走整批。"""
    vault = FakeVault(raise_on="get")
    assert resolve(vault, workspace, ["pic.png", "two.png"]) == []


def test_非字符串项_跳过(workspace: Path) -> None:
    """非字符串项跳过：调用方 DTO 的数组校验之外，这里再防御一道，不猜、不纠。"""
    vault = FakeVault()
    assert resolve(vault, workspace, [5, None, ""]) == []
    assert vault.enrolled == []


def test_次序保留且不去重(workspace: Path) -> None:
    """出参保留入参次序、不去重：两个调用点都没有要求去重。"""
    vault = FakeVault(rows={"a.png": {"id": "id-a"}, "b.png": {"id": "id-b"}})
    assert resolve(vault, workspace, ["b.png", "a.png", "b.png"]) == [
        "id-b",
        "id-a",
        "id-b",
    ]


def test_绝对路径在同一工作区_可用(workspace: Path) -> None:
    """`to_posix_relative` 会把绝对路径折回工作区相对（Windows 上带盘符也一样）。"""
    vault = FakeVault(rows={"pic.png": {"id": "id-abs"}})
    absolute = str(workspace / "pic.png")
    assert resolve(vault, workspace, [absolute]) == ["id-abs"]
