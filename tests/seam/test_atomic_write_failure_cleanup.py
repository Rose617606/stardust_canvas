"""P2 原子写失败清理：每处单独钉「replace 失败 ⇒ 临时件被清、旧目标内容不变」。

这组是**绿测**：comfyui 四处与 skills 权限文件都在失败时清掉自己的临时件
（skills 的清理是 P-169 修的，原红测已并入本文件末条并转绿）。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from canvas.skills_service import SkillPermissionsPersistError, Skills
from comfyui_backend.downloader import _record_failure
from comfyui_backend.installer import InstallError, plan_install, write_install_state
from comfyui_backend.manager import ComfyUiRuntimeManager
from comfyui_backend.manifest import Bundle
from comfyui_backend.model_paths import (
    register_managed_paths,
    write_local_models_yaml,
)
from comfyui_backend.runtime_paths import resolve_runtime_paths


def _bundle() -> Bundle:
    return Bundle(
        target="win32-x64-nvidia-cuda12",
        version="0.1.11",
        build_id="20260926",
        file="backend.tar.gz",
        sha256="a" * 64,
        size_bytes=100,
        installed_bytes=300,
        urls={"domestic": "https://cdn.example.test/backend.tar.gz"},
    )


def _fail_replace(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(source: object, destination: object) -> None:
        raise OSError("injected replace failure")

    monkeypatch.setattr(os, "replace", boom)


def test_install_state写失败_清理临时件且旧内容不变(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle = _bundle()
    layout = plan_install(
        bundle, tmp_path / "install", platform="win32", home_dir=tmp_path / "home"
    )
    write_install_state(layout, bundle, "ready")
    before = layout.install_state.read_bytes()

    _fail_replace(monkeypatch)
    with pytest.raises(InstallError) as excinfo:
        write_install_state(layout, bundle, "failed", code="boom")

    assert excinfo.value.code == "state-write-failed"
    assert layout.install_state.read_bytes() == before
    assert list(layout.backend_dir.glob("*.tmp")) == []


def test_downloader冷却文件写失败_清理临时件且旧内容不变(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cooldown = tmp_path / ".download-cooldown.json"
    _record_failure(cooldown, 1000.0, "old-reason")
    before = cooldown.read_bytes()

    _fail_replace(monkeypatch)
    _record_failure(cooldown, 2000.0, "new-reason")  # 产品按约定吞掉写失败

    assert cooldown.read_bytes() == before
    assert list(tmp_path.glob("*.tmp")) == []


def test_runtime_state写失败_清理临时件且旧内容不变(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = resolve_runtime_paths(
        data_dir=tmp_path / "data",
        env={},
        home_dir=tmp_path / "home",
        platform="win32",
    )
    manager = ComfyUiRuntimeManager(paths, probe_impl=lambda *_args, **_kwargs: False)
    manager._write_runtime_state(paths, pid=1111)
    before = paths.runtime_state.read_bytes()

    _fail_replace(monkeypatch)
    manager._write_runtime_state(paths, pid=2222)  # 产品按约定吞掉写失败

    assert paths.runtime_state.read_bytes() == before
    assert list(paths.control_root.glob("*.tmp")) == []


def test_model_paths_json写失败_清理临时件且旧内容不变(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    control_root = tmp_path / "control"
    install_root = tmp_path / "install"
    control_root.mkdir()
    register_managed_paths(control_root, install_root)
    path = control_root / "model-paths.json"
    before = path.read_bytes()

    _fail_replace(monkeypatch)
    with pytest.raises(OSError):
        register_managed_paths(control_root, install_root)

    assert path.read_bytes() == before
    assert list(control_root.glob("*.tmp")) == []


def test_local_models_yaml写失败_清理临时件且旧内容不变(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    args = ([str(tmp_path / "ComfyUI")], [])
    write_local_models_yaml(tmp_path, *args)
    path = tmp_path / "local-models.yaml"
    before = path.read_bytes()

    _fail_replace(monkeypatch)
    with pytest.raises(OSError):
        write_local_models_yaml(tmp_path, *args)

    assert path.read_bytes() == before
    assert list(tmp_path.glob("*.tmp")) == []


def test_skills_permissions写失败_清理临时件且旧内容不变(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "skill-permissions.json"
    service = Skills(
        skills_dirs=[str(tmp_path / "scan")],
        permissions_file=str(target),
        base_config_path=str(tmp_path / "base.json"),
    )
    service.set_user_overrides({"demo": "allow"})
    service.persist_overrides()
    before = target.read_bytes()

    _fail_replace(monkeypatch)
    with pytest.raises(SkillPermissionsPersistError):
        service.persist_overrides()

    assert target.read_bytes() == before
    assert list(tmp_path.glob("skill-permissions.json.tmp*")) == []
