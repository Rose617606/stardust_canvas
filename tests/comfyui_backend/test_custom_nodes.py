"""策展 FlashVSR 节点同步器的边界与异常契约。"""

from __future__ import annotations

from pathlib import Path

import pytest

from comfyui_backend.custom_nodes import sync_flashvsr_custom_node
from comfyui_backend.launcher import LaunchError


def _source(root: Path) -> Path:
    source = root / "ComfyUI_FlashVSR"
    source.mkdir(parents=True)
    (source / "__init__.py").write_text("from .FlashVSR_node import *\n", encoding="utf-8")
    (source / "FlashVSR_node.py").write_text("# new\n", encoding="utf-8")
    (source / "LICENSE").write_text("Apache-2.0\n", encoding="utf-8")
    return source


def test_老包没有节点源目录时跳过(tmp_path: Path) -> None:
    assert sync_flashvsr_custom_node(tmp_path / "missing", tmp_path / "ComfyUI") is None


def test_有目录但缺节点主文件时响亮拒绝(tmp_path: Path) -> None:
    source = _source(tmp_path)
    (source / "FlashVSR_node.py").unlink()

    with pytest.raises(LaunchError) as raised:
        sync_flashvsr_custom_node(tmp_path, tmp_path / "ComfyUI")

    assert raised.value.code == "custom-nodes-invalid"
    assert "FlashVSR_node.py" in raised.value.message


def test_更新策展文件但不删用户其它节点_缓存不进运行时(tmp_path: Path) -> None:
    source = _source(tmp_path)
    (source / "__pycache__").mkdir()
    (source / "__pycache__" / "stale.pyc").write_bytes(b"bytecode")
    target = tmp_path / "ComfyUI" / "custom_nodes" / "ComfyUI_FlashVSR"
    target.mkdir(parents=True)
    (target / "FlashVSR_node.py").write_text("# old\n", encoding="utf-8")
    (target / "user_notes.txt").write_text("keep\n", encoding="utf-8")

    sync_flashvsr_custom_node(tmp_path, tmp_path / "ComfyUI")

    assert (target / "FlashVSR_node.py").read_text(encoding="utf-8") == "# new\n"
    assert (target / "user_notes.txt").read_text(encoding="utf-8") == "keep\n"
    assert not (target / "__pycache__").exists()


def _mark_symlink(monkeypatch: pytest.MonkeyPatch, predicate: object) -> None:
    """Windows 无 symlink 权限时，只把命中的 Path 的 is_symlink 置真，验证拒绝分支。"""
    real_is_symlink = Path.is_symlink

    def fake(self: Path) -> bool:
        return bool(predicate(self)) or real_is_symlink(self)  # type: ignore[operator]

    monkeypatch.setattr(Path, "is_symlink", fake)


@pytest.mark.parametrize("which", ["source", "required", "entry", "target"])
def test_符号链接拒绝分支逐格(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, which: str
) -> None:
    """H10：源目录 / 必需文件 / 全树 entry / 目标落点，四条符号链接都要拒绝。"""
    source = _source(tmp_path)
    target = tmp_path / "ComfyUI" / "custom_nodes" / "ComfyUI_FlashVSR"
    if which == "source":
        _mark_symlink(
            monkeypatch,
            lambda path: path.name == "ComfyUI_FlashVSR" and path.parent == tmp_path,
        )
    elif which == "required":
        _mark_symlink(monkeypatch, lambda path: path.name == "FlashVSR_node.py")
    elif which == "entry":
        entry = source / "linked.py"
        entry.write_text("# link\n", encoding="utf-8")
        _mark_symlink(monkeypatch, lambda path: path.name == "linked.py")
    else:
        _mark_symlink(
            monkeypatch,
            lambda path: path.name == "ComfyUI_FlashVSR" and path.parent.name == "custom_nodes",
        )

    with pytest.raises(LaunchError) as raised:
        sync_flashvsr_custom_node(tmp_path, tmp_path / "ComfyUI")

    assert raised.value.code == "custom-nodes-invalid"
    assert "符号链接" in raised.value.message


def test_必需文件符号链接_由必需文件检查单独拒绝(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """隔离必需文件那一支：把全树扫描关掉，只有必需文件检查能挡住。"""
    source = _source(tmp_path)
    _mark_symlink(monkeypatch, lambda path: path.name == "FlashVSR_node.py")
    real_rglob = Path.rglob

    def fake_rglob(self: Path, pattern: str):  # type: ignore[no-untyped-def]
        if self == source:
            return iter(())
        return real_rglob(self, pattern)

    monkeypatch.setattr(Path, "rglob", fake_rglob)
    with pytest.raises(LaunchError) as raised:
        sync_flashvsr_custom_node(tmp_path, tmp_path / "ComfyUI")

    assert raised.value.code == "custom-nodes-invalid"
    assert "FlashVSR_node.py" in raised.value.message
