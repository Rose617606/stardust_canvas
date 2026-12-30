"""安装布局（首启托管 MVP 第 3 件）：`backend/<id>.tmp` → 原子改名 → venv 路径规划。

期望值（下列各条即断言的直接依据）：
- 版本目录名 = `"b" + base64url(sha256(f"{version}\\0{buildId}\\0{target}")[:4]).rstrip("=")`；
- Windows venv 在 `%USERPROFILE%\\.stardust-c\\<bundle-id>`，其他平台 `<install>/backend/<id>/.venv`；
- 解压中转目录 `backend/<id>.tmp`，成功后 `os.replace` 原子改名；
- 包结构硬要求：根下必须有 `ComfyUI/` 目录；
- `.ready` 是就绪标记（文件在即认为装好），`current.json` 记 `{version,target,buildId,directory,launchArgs}`。

★ 本文件只验证布局与拒绝分支：**不跑 pip、不建 venv、不下载**。
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import socket
import stat
import sys
import tarfile
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from comfyui_backend import installer
from comfyui_backend.constants import (
    DIRECTML_TARGET,
    INSTALL_PHASE_CREATING_VENV,
    INSTALL_PHASE_EXTRACTING,
    INSTALL_PHASE_FAILED,
    INSTALL_PHASE_INSTALLING,
    INSTALL_PHASE_READY,
    INSTALL_PHASE_VERIFYING,
    XPU_TARGET,
)
from comfyui_backend.installer import (
    InstallError,
    InstallLayout,
    assert_bundle_tree,
    bundle_directory,
    commit_install,
    create_venv,
    extract_bundle,
    install_bundle,
    is_installed,
    plan_install,
    venv_directory,
    venv_python,
    write_current_pointer,
    write_install_state,
)
from comfyui_backend.manifest import Bundle


def _bundle(**overrides: object) -> Bundle:
    fields: dict[str, object] = {
        "target": "win32-x64-nvidia-cuda12",
        "version": "0.1.11",
        "build_id": "20260926",
        "file": "backend.tar.gz",
        "sha256": "a" * 64,
        "size_bytes": 100,
        "installed_bytes": 300,
        "urls": {"domestic": "https://cdn.example.test/backend.tar.gz"},
        "launch_args": ("--enable-manager",),
        "runtime": "cuda12",
    }
    fields.update(overrides)
    return Bundle(**fields)  # type: ignore[arg-type]


# ---------- 目录名 / venv 路径 ----------

@pytest.mark.parametrize(
    ("version", "build_id", "target", "expected"),
    [
        ("0.1.11", "20260926", "win32-x64-nvidia-cuda12", "blDQasw"),
        ("0.1.11", "build-13", "win32-x64-nvidia-cuda13", "bW5Kx2A"),
        ("0.1.7", "build-7", "win32-x64-amd-directml", "b3tjt3Q"),
        ("0.1.12", "legacy", "darwin-arm64", "bwHRitw"),
    ],
)
def test_版本目录名按既定算法(
    version: str, build_id: str, target: str, expected: str
) -> None:
    assert bundle_directory(version, build_id, target) == expected


def test_windows的venv落在用户目录下的hub_c(tmp_path: Path) -> None:
    home = tmp_path / "home"
    venv = venv_directory(
        tmp_path / "install", "blDQasw", platform="win32", home_dir=home
    )
    assert venv == home / ".stardust-c" / "blDQasw"


def test_其他平台的venv落在版本目录内(tmp_path: Path) -> None:
    venv = venv_directory(
        tmp_path / "install", "blDQasw", platform="linux", home_dir=tmp_path / "home"
    )
    assert venv == tmp_path / "install" / "backend" / "blDQasw" / ".venv"


def test_venv解释器路径按平台分叉(tmp_path: Path) -> None:
    assert venv_python(tmp_path / "v", platform="win32") == (
        tmp_path / "v" / "Scripts" / "python.exe"
    )
    assert venv_python(tmp_path / "v", platform="linux") == (
        tmp_path / "v" / "bin" / "python"
    )


# ---------- 布局规划 ----------

def test_布局规划给出全部落点(tmp_path: Path) -> None:
    install_root = tmp_path / "install"
    layout = plan_install(
        _bundle(), install_root, platform="win32", home_dir=tmp_path / "home"
    )
    assert isinstance(layout, InstallLayout)
    assert layout.bundle_id == "blDQasw"
    assert layout.downloads_dir == install_root / "downloads"
    assert layout.version_dir == install_root / "backend" / "blDQasw"
    assert layout.staging_dir == install_root / "backend" / "blDQasw.tmp"
    assert layout.userdata_dir == install_root / "userdata"
    assert layout.ready_marker == install_root / "backend" / "blDQasw" / ".ready"
    assert layout.current_pointer == install_root / "backend" / "current.json"
    assert layout.venv_dir == tmp_path / "home" / ".stardust-c" / "blDQasw"


def test_安装根必须是绝对路径(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    with pytest.raises(InstallError) as excinfo:
        plan_install(_bundle(), Path("relative-install"))
    assert excinfo.value.code == "install-root-not-absolute"


# ---------- 包结构 ----------

def test_包结构缺ComfyUI目录时拒绝(tmp_path: Path) -> None:
    root = tmp_path / "tree"
    (root / "wheels").mkdir(parents=True)
    with pytest.raises(InstallError) as excinfo:
        assert_bundle_tree(root)
    assert excinfo.value.code == "missing-comfyui-dir"


def test_包结构有ComfyUI目录就通过(tmp_path: Path) -> None:
    root = tmp_path / "tree"
    (root / "ComfyUI").mkdir(parents=True)
    assert_bundle_tree(root)  # 不抛即通过


# ---------- 原子改名 ----------

def _layout_with_staging(tmp_path: Path) -> tuple[InstallLayout, Path]:
    layout = plan_install(
        _bundle(),
        tmp_path / "install",
        platform="win32",
        home_dir=tmp_path / "home",
    )
    staging = layout.staging_dir
    (staging / "ComfyUI").mkdir(parents=True)
    (staging / "ComfyUI" / "main.py").write_text("print('ok')\n", encoding="utf-8")
    return layout, staging


def test_提交安装原子改名并写ready(tmp_path: Path) -> None:
    layout, staging = _layout_with_staging(tmp_path)
    committed = commit_install(layout)

    assert committed == layout.version_dir
    assert (layout.version_dir / "ComfyUI" / "main.py").is_file()
    assert not staging.exists()
    assert layout.ready_marker.is_file()
    # P-259：`.ready` 只是完成判据的一半——指针缺失时仍不算装好。
    assert is_installed(layout) is False
    write_current_pointer(layout, _bundle())
    assert is_installed(layout) is True


def test_没有中转目录时拒绝(tmp_path: Path) -> None:
    layout = plan_install(
        _bundle(), tmp_path / "install", platform="win32", home_dir=tmp_path / "home"
    )
    with pytest.raises(InstallError) as excinfo:
        commit_install(layout)
    assert excinfo.value.code == "staging-missing"


def test_中转目录缺ComfyUI时拒绝且不改名(tmp_path: Path) -> None:
    layout = plan_install(
        _bundle(), tmp_path / "install", platform="win32", home_dir=tmp_path / "home"
    )
    layout.staging_dir.mkdir(parents=True)
    (layout.staging_dir / "wheels").mkdir()
    with pytest.raises(InstallError) as excinfo:
        commit_install(layout)
    assert excinfo.value.code == "missing-comfyui-dir"
    assert layout.staging_dir.exists()
    assert not layout.version_dir.exists()


def test_目标目录已存在时拒绝且保留中转目录(tmp_path: Path) -> None:
    layout, staging = _layout_with_staging(tmp_path)
    layout.version_dir.mkdir(parents=True)
    with pytest.raises(InstallError) as excinfo:
        commit_install(layout)
    assert excinfo.value.code == "target-exists"
    assert staging.exists()


def test_is_installed要求版本目录_ready_和指向本目录的指针(
    tmp_path: Path,
) -> None:
    """P-259：`.ready` 单独存在不是「装好」；指针必须指向本版本目录。"""
    layout = plan_install(
        _bundle(), tmp_path / "install", platform="win32", home_dir=tmp_path / "home"
    )
    assert is_installed(layout) is False
    layout.version_dir.mkdir(parents=True)
    assert is_installed(layout) is False
    layout.ready_marker.write_text("1.0", encoding="utf-8")
    assert is_installed(layout) is False

    write_current_pointer(layout, _bundle())
    assert is_installed(layout) is True

    # 指针被改成别的版本目录：本目录不再算装好。
    pointer = json.loads(layout.current_pointer.read_text(encoding="utf-8"))
    pointer["directory"] = "b-other"
    layout.current_pointer.write_text(
        json.dumps(pointer), encoding="utf-8"
    )
    assert is_installed(layout) is False


# ---------- current.json 指针 ----------

def test_写current指针的五个键(tmp_path: Path) -> None:
    layout = plan_install(
        _bundle(), tmp_path / "install", platform="win32", home_dir=tmp_path / "home"
    )
    layout.current_pointer.parent.mkdir(parents=True, exist_ok=True)
    pointer = write_current_pointer(layout, _bundle())
    assert pointer == layout.current_pointer
    import json

    payload = json.loads(pointer.read_text(encoding="utf-8"))
    assert payload == {
        "version": "0.1.11",
        "target": "win32-x64-nvidia-cuda12",
        "buildId": "20260926",
        "directory": "blDQasw",
        "launchArgs": ["--enable-manager"],
    }
    assert not list(pointer.parent.glob("*.tmp"))


# ---------- 解压执行链 ----------
#
# 生产清单的 `file` 是 `.tar.gz`；验收同时
# 要求 zip 形态，因此实现按**内容嗅探**分派，两条链路共用同一套路径安检。


def _bundle_for(archive: Path, **overrides: object) -> Bundle:
    fields: dict[str, object] = {
        "file": archive.name,
        "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "size_bytes": archive.stat().st_size,
    }
    fields.update(overrides)
    return _bundle(**fields)


def _layout_for(bundle: Bundle, tmp_path: Path) -> InstallLayout:
    return plan_install(
        bundle, tmp_path / "install", platform="win32", home_dir=tmp_path / "home"
    )


def _write_zip(archive: Path, entries: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(archive, "w") as handle:
        for name, payload in entries.items():
            handle.writestr(name, payload)
    return archive


def _write_targz(archive: Path, entries: dict[str, bytes]) -> Path:
    with tarfile.open(archive, "w:gz") as handle:
        for name, payload in entries.items():
            info = tarfile.TarInfo(name)
            info.size = len(payload)
            handle.addfile(info, io.BytesIO(payload))
    return archive


def _zip_with_link(archive: Path, link_name: str) -> Path:
    link_info = zipfile.ZipInfo(link_name)
    link_info.external_attr = (stat.S_IFLNK | 0o777) << 16
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("ComfyUI/main.py", b"print('ok')\n")
        handle.writestr(link_info, "../../outside")
    return archive


def _targz_with_link(archive: Path, link_type: bytes) -> Path:
    with tarfile.open(archive, "w:gz") as handle:
        main = tarfile.TarInfo("ComfyUI/main.py")
        main.size = 1
        handle.addfile(main, io.BytesIO(b"x"))
        link = tarfile.TarInfo("ComfyUI/link")
        link.type = link_type
        link.linkname = "../../outside"
        handle.addfile(link)
    return archive


def test_校验字节数不符时不落staging(tmp_path: Path) -> None:
    archive = _write_zip(tmp_path / "bundle.zip", {"ComfyUI/main.py": b"x"})
    bundle = _bundle_for(archive, size_bytes=archive.stat().st_size + 1)
    layout = _layout_for(bundle, tmp_path)

    with pytest.raises(InstallError) as excinfo:
        extract_bundle(archive, layout, bundle, platform="win32")

    assert excinfo.value.code == "archive-verify-failed"
    assert "size-mismatch" in excinfo.value.message
    assert not layout.staging_dir.exists()
    assert not layout.version_dir.exists()


def test_校验sha不符时不落staging(tmp_path: Path) -> None:
    archive = _write_zip(tmp_path / "bundle.zip", {"ComfyUI/main.py": b"x"})
    bundle = _bundle_for(archive, sha256="b" * 64)
    layout = _layout_for(bundle, tmp_path)

    with pytest.raises(InstallError) as excinfo:
        extract_bundle(archive, layout, bundle, platform="win32")

    assert excinfo.value.code == "archive-verify-failed"
    assert "sha256-mismatch" in excinfo.value.message
    assert not layout.staging_dir.exists()


def test_正常zip解压到staging并写解压中状态(tmp_path: Path) -> None:
    archive = _write_zip(
        tmp_path / "bundle.zip",
        {
            "ComfyUI/main.py": b"print('ok')\n",
            "ComfyUI/requirements.txt": b"",
            "wheels/torch.whl": b"wheel",
        },
    )
    bundle = _bundle_for(archive)
    layout = _layout_for(bundle, tmp_path)

    staging = extract_bundle(archive, layout, bundle, platform="win32")

    assert staging == layout.staging_dir
    assert (staging / "ComfyUI" / "main.py").read_text(encoding="utf-8") == "print('ok')\n"
    assert (staging / "wheels" / "torch.whl").read_bytes() == b"wheel"
    state = json.loads(layout.install_state.read_text(encoding="utf-8"))
    assert state["phase"] == INSTALL_PHASE_EXTRACTING
    assert not list(layout.backend_dir.glob("install-state.json.*.tmp"))


def test_顶层comfyui_backend目录被展平(tmp_path: Path) -> None:
    archive = _write_zip(
        tmp_path / "bundle.zip",
        {
            "comfyui-backend/ComfyUI/main.py": b"print('ok')\n",
            "comfyui-backend/wheels/torch.whl": b"wheel",
        },
    )
    bundle = _bundle_for(archive)
    layout = _layout_for(bundle, tmp_path)

    staging = extract_bundle(archive, layout, bundle, platform="win32")

    assert (staging / "ComfyUI" / "main.py").is_file()
    assert (staging / "wheels" / "torch.whl").is_file()
    assert not (staging / "comfyui-backend").exists()


@pytest.mark.parametrize(
    "bad_name",
    [
        "../evil.txt",
        "/absolute.txt",
        "C:\\evil.txt",
        "\\\\server\\share\\evil.txt",
        "ComfyUI/../../evil.txt",
        "ComfyUI/..\\..\\evil.txt",
    ],
)
def test_路径穿越一律拒绝(tmp_path: Path, bad_name: str) -> None:
    archive = _write_zip(
        tmp_path / "bundle.zip",
        {"ComfyUI/main.py": b"x", bad_name: b"evil"},
    )
    bundle = _bundle_for(archive)
    layout = _layout_for(bundle, tmp_path)

    with pytest.raises(InstallError) as excinfo:
        extract_bundle(archive, layout, bundle, platform="win32")

    assert excinfo.value.code == "archive-unsafe-path"
    assert not layout.staging_dir.exists()
    assert not (tmp_path / "evil.txt").exists()
    assert not (tmp_path / "install" / "evil.txt").exists()


def test_zip符号链接拒绝(tmp_path: Path) -> None:
    archive = _zip_with_link(tmp_path / "bundle.zip", "ComfyUI/link")
    bundle = _bundle_for(archive)
    layout = _layout_for(bundle, tmp_path)

    with pytest.raises(InstallError) as excinfo:
        extract_bundle(archive, layout, bundle, platform="win32")

    assert excinfo.value.code == "archive-unsafe-link"
    assert not layout.staging_dir.exists()


@pytest.mark.parametrize("link_type", [tarfile.SYMTYPE, tarfile.LNKTYPE])
def test_tar符号链接与硬链接拒绝(tmp_path: Path, link_type: bytes) -> None:
    archive = _targz_with_link(tmp_path / "bundle.tar.gz", link_type)
    bundle = _bundle_for(archive)
    layout = _layout_for(bundle, tmp_path)

    with pytest.raises(InstallError) as excinfo:
        extract_bundle(archive, layout, bundle, platform="win32")

    assert excinfo.value.code == "archive-unsafe-link"
    assert not layout.staging_dir.exists()


def test_生产形态targz正常解压(tmp_path: Path) -> None:
    archive = _write_targz(
        tmp_path / "backend.tar.gz",
        {
            "comfyui-backend/ComfyUI/main.py": b"print('ok')\n",
            "comfyui-backend/ComfyUI/requirements.txt": b"",
            "comfyui-backend/wheels/torch.whl": b"wheel",
        },
    )
    bundle = _bundle_for(archive)
    layout = _layout_for(bundle, tmp_path)

    staging = extract_bundle(archive, layout, bundle, platform="win32")

    assert (staging / "ComfyUI" / "main.py").is_file()
    assert not (staging / "comfyui-backend").exists()


def test_包缺ComfyUI目录时拒绝并清理staging(tmp_path: Path) -> None:
    archive = _write_zip(tmp_path / "bundle.zip", {"wheels/torch.whl": b"wheel"})
    bundle = _bundle_for(archive)
    layout = _layout_for(bundle, tmp_path)

    with pytest.raises(InstallError) as excinfo:
        extract_bundle(archive, layout, bundle, platform="win32")

    assert excinfo.value.code == "missing-comfyui-dir"
    assert not layout.staging_dir.exists()


def test_staging有活锁时拒绝且不动残留(tmp_path: Path) -> None:
    """持有者（当前进程）还活着：不删、不隔离，报明确的 staging-exists。"""
    archive = _write_zip(tmp_path / "bundle.zip", {"ComfyUI/main.py": b"x"})
    bundle = _bundle_for(archive)
    layout = _layout_for(bundle, tmp_path)
    layout.staging_dir.mkdir(parents=True)
    marker = layout.staging_dir / "leftover.txt"
    marker.write_text("previous attempt", encoding="utf-8")
    _write_claim(_claim_path(layout), os.getpid())

    with pytest.raises(InstallError) as excinfo:
        extract_bundle(archive, layout, bundle, platform="win32")

    assert excinfo.value.code == "staging-exists"
    assert marker.read_text(encoding="utf-8") == "previous attempt"
    assert not _stale_staging_dirs(layout)


def test_extract把无锁staging按无主隔离后继续(tmp_path: Path) -> None:
    """没有锁文件的 staging（历史版本残留/崩溃窗口）不能永久挡路；只改名保留现场。"""
    archive = _write_zip(tmp_path / "bundle.zip", {"ComfyUI/main.py": b"x"})
    bundle = _bundle_for(archive)
    layout = _layout_for(bundle, tmp_path)
    layout.staging_dir.mkdir(parents=True)
    marker = layout.staging_dir / "leftover.txt"
    marker.write_text("previous attempt", encoding="utf-8")

    staging = extract_bundle(archive, layout, bundle, platform="win32")

    assert staging == layout.staging_dir
    assert (staging / "ComfyUI" / "main.py").is_file()
    isolated = _stale_staging_dirs(layout)
    assert len(isolated) == 1
    assert (isolated[0] / "leftover.txt").read_text(encoding="utf-8") == "previous attempt"


def test_不认识的包格式拒绝(tmp_path: Path) -> None:
    archive = tmp_path / "bundle.bin"
    archive.write_bytes(b"not an archive at all")
    bundle = _bundle_for(archive)
    layout = _layout_for(bundle, tmp_path)

    with pytest.raises(InstallError) as excinfo:
        extract_bundle(archive, layout, bundle, platform="win32")

    assert excinfo.value.code == "unsupported-archive"
    assert not layout.staging_dir.exists()


# ---------- 安装状态文件 ----------


def test_状态文件字段齐全且原子写(tmp_path: Path) -> None:
    bundle = _bundle()
    layout = _layout_for(bundle, tmp_path)

    path = write_install_state(
        layout,
        bundle,
        INSTALL_PHASE_EXTRACTING,
        code="demo-code",
        message="演示消息",
    )

    assert path == layout.install_state
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["version"] == "0.1.11"
    assert payload["buildId"] == "20260926"
    assert payload["target"] == "win32-x64-nvidia-cuda12"
    assert payload["phase"] == INSTALL_PHASE_EXTRACTING
    assert payload["code"] == "demo-code"
    assert payload["message"] == "演示消息"
    assert payload["archiveSha256"] == "a" * 64
    assert isinstance(payload["updatedAt"], float)
    assert not list(layout.backend_dir.glob("*.tmp"))


def test_状态文件写失败时旧内容不被半截覆盖(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle = _bundle()
    layout = _layout_for(bundle, tmp_path)
    write_install_state(layout, bundle, "ready")
    before = layout.install_state.read_text(encoding="utf-8")

    def boom(source: object, destination: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(installer.os, "replace", boom)
    with pytest.raises(InstallError) as excinfo:
        write_install_state(layout, bundle, "failed", code="boom")

    assert excinfo.value.code == "state-write-failed"
    assert layout.install_state.read_text(encoding="utf-8") == before
    assert not list(layout.backend_dir.glob("*.tmp"))


# ---------- venv + pip 执行链 ----------


class _FakeRunner:
    """记录 argv/cwd，并在 venv 命令时伪造出 venv 解释器。"""

    def __init__(
        self,
        *,
        venv_returncode: int = 0,
        pip_returncode: int = 0,
        create_python: bool = True,
        platform: str = "win32",
        state_path: Path | None = None,
    ) -> None:
        self.venv_returncode = venv_returncode
        self.pip_returncode = pip_returncode
        self.create_python = create_python
        self.platform = platform
        self.state_path = state_path
        self.calls: list[tuple[list[str], Path]] = []
        self.phases: list[str] = []

    def __call__(self, argv: object, cwd: Path) -> int:
        args = [str(part) for part in argv]  # type: ignore[union-attr]
        self.calls.append((args, Path(cwd)))
        if self.state_path is not None and self.state_path.is_file():
            payload = json.loads(self.state_path.read_text(encoding="utf-8"))
            self.phases.append(payload["phase"])

        if args[1:3] == ["-m", "venv"]:
            if self.create_python:
                python = venv_python(Path(args[-1]), platform=self.platform)
                python.parent.mkdir(parents=True, exist_ok=True)
                python.write_bytes(b"fake-python")
            return self.venv_returncode
        if args[1:4] == ["-m", "pip", "install"]:
            return self.pip_returncode
        raise AssertionError(f"未预期的命令：{args}")


def _dep_staging(
    layout: InstallLayout,
    *,
    requirements: tuple[str, ...] = ("requirements.txt",),
    manager: bool = False,
    wheels: bool = True,
) -> Path:
    staging = layout.staging_dir
    comfyui = staging / "ComfyUI"
    comfyui.mkdir(parents=True)
    for name in requirements:
        (comfyui / name).write_text("", encoding="utf-8")
    if manager:
        (comfyui / "manager_requirements.txt").write_text("", encoding="utf-8")
    if wheels:
        (staging / "wheels").mkdir()
    return staging


def test_venv与pip离线命令序列(tmp_path: Path) -> None:
    bundle = _bundle()
    layout = _layout_for(bundle, tmp_path)
    staging = _dep_staging(layout, manager=True)
    runner = _FakeRunner(state_path=layout.install_state)
    python_exe = tmp_path / "runtime" / "python.exe"

    venv = create_venv(
        layout,
        bundle,
        python_exe=python_exe,
        run_command=runner,
        platform="win32",
    )

    assert venv == layout.venv_dir
    assert len(runner.calls) == 2

    venv_argv, venv_cwd = runner.calls[0]
    assert venv_argv == [str(python_exe), "-m", "venv", str(layout.venv_dir)]
    assert venv_cwd == layout.venv_dir.parent

    pip_argv, pip_cwd = runner.calls[1]
    assert pip_argv == [
        str(venv_python(layout.venv_dir, platform="win32")),
        "-m",
        "pip",
        "install",
        "--no-index",
        "--find-links",
        str(staging / "wheels"),
        "-r",
        str(staging / "ComfyUI" / "requirements.txt"),
        "-r",
        str(staging / "ComfyUI" / "manager_requirements.txt"),
    ]
    assert pip_cwd == staging
    assert runner.phases == [
        INSTALL_PHASE_CREATING_VENV,
        INSTALL_PHASE_INSTALLING,
    ]


# ---------------------------------------------------------------- 随包 git 后端


def test_包内带pygit2轮子时pip追加安装pygit2(tmp_path: Path) -> None:
    """P-249 残余：Manager 的 git_compat 在无 git 时回退 pygit2。

    Why：ComfyUI 0.42.1 的 `manager_requirements.txt` 只有 `comfyui_manager==4.2.2`，
    其元数据只声明 GitPython/PyGithub（pygit2 仅在 dev extra）。候选 tar 里
    `wheels/pygit2-*.whl` 随包，但 `pip install -r` 永远不会选中它 ⇒ 干净机
    没有 git.exe，GitPython 导入即 `Bad git executable`。installer 必须把随包
    轮子显式补进同一发 pip 命令（`--no-index --find-links wheels` 会就地解析，
    pygit2 的 cffi 依赖也在 wheels 里）。
    """
    bundle = _bundle()
    layout = _layout_for(bundle, tmp_path)
    staging = _dep_staging(layout, manager=True)
    (staging / "wheels" / "pygit2-1.20.1-cp312-cp312-win_amd64.whl").write_bytes(
        b"wheel-placeholder"
    )
    runner = _FakeRunner()

    create_venv(
        layout,
        bundle,
        python_exe=tmp_path / "python.exe",
        run_command=runner,
        platform="win32",
    )

    pip_argv = runner.calls[1][0]
    assert "pygit2" in pip_argv, (
        f"随包 pygit2 轮子没有进 pip 命令（干净机会 Bad git executable）：{pip_argv}"
    )
    # 必须仍在同一条离线 pip 命令里、且在 -r 清单之后（同一次解析依赖）。
    assert pip_argv.index("pygit2") > pip_argv.index("-r")


def test_包内无pygit2轮子时pip不追加(tmp_path: Path) -> None:
    """老包/无 pygit2 轮子的包保持原依赖面，不凭空多装。"""
    bundle = _bundle()
    layout = _layout_for(bundle, tmp_path)
    staging = _dep_staging(layout, manager=True)
    runner = _FakeRunner()

    create_venv(
        layout,
        bundle,
        python_exe=tmp_path / "python.exe",
        run_command=runner,
        platform="win32",
    )

    assert "pygit2" not in runner.calls[1][0]


def test_directml有专属清单时优先且不回退通用清单(tmp_path: Path) -> None:
    bundle = _bundle(target=DIRECTML_TARGET)
    layout = _layout_for(bundle, tmp_path)
    staging = _dep_staging(
        layout, requirements=("requirements.txt", "requirements-directml.txt")
    )
    runner = _FakeRunner()

    create_venv(
        layout, bundle, python_exe=tmp_path / "python.exe", run_command=runner
    )

    pip_argv = runner.calls[1][0]
    assert "-r" in pip_argv
    requirement_args = [
        pip_argv[index + 1]
        for index, part in enumerate(pip_argv)
        if part == "-r"
    ]
    assert requirement_args == [
        str(staging / "ComfyUI" / "requirements-directml.txt")
    ]


def test_directml专属清单缺失时回退requirements(tmp_path: Path) -> None:
    bundle = _bundle(target=DIRECTML_TARGET)
    layout = _layout_for(bundle, tmp_path)
    staging = _dep_staging(layout)
    runner = _FakeRunner()

    create_venv(
        layout, bundle, python_exe=tmp_path / "python.exe", run_command=runner
    )

    assert str(staging / "ComfyUI" / "requirements.txt") in runner.calls[1][0]


def test_xpu_target无条件使用xpu清单(tmp_path: Path) -> None:
    bundle = _bundle(target=XPU_TARGET)
    layout = _layout_for(bundle, tmp_path)
    staging = _dep_staging(layout, requirements=("requirements-xpu.txt",))
    runner = _FakeRunner()

    create_venv(
        layout, bundle, python_exe=tmp_path / "python.exe", run_command=runner
    )

    assert str(staging / "ComfyUI" / "requirements-xpu.txt") in runner.calls[1][0]


def test_xpu_target缺xpu清单时报错且不建venv(tmp_path: Path) -> None:
    bundle = _bundle(target=XPU_TARGET)
    layout = _layout_for(bundle, tmp_path)
    _dep_staging(layout, requirements=("requirements.txt",))
    runner = _FakeRunner()

    with pytest.raises(InstallError) as excinfo:
        create_venv(
            layout, bundle, python_exe=tmp_path / "python.exe", run_command=runner
        )

    assert excinfo.value.code == "requirements-missing"
    assert runner.calls == []
    assert not layout.venv_dir.exists()


def test_缺requirements时报错且不建venv(tmp_path: Path) -> None:
    bundle = _bundle()
    layout = _layout_for(bundle, tmp_path)
    _dep_staging(layout, requirements=())
    runner = _FakeRunner()

    with pytest.raises(InstallError) as excinfo:
        create_venv(
            layout, bundle, python_exe=tmp_path / "python.exe", run_command=runner
        )

    assert excinfo.value.code == "requirements-missing"
    assert runner.calls == []


def test_缺wheels时报错且不建venv(tmp_path: Path) -> None:
    bundle = _bundle()
    layout = _layout_for(bundle, tmp_path)
    _dep_staging(layout, wheels=False)
    runner = _FakeRunner()

    with pytest.raises(InstallError) as excinfo:
        create_venv(
            layout, bundle, python_exe=tmp_path / "python.exe", run_command=runner
        )

    assert excinfo.value.code == "wheels-missing"
    assert runner.calls == []


def test_staging缺失时报错(tmp_path: Path) -> None:
    bundle = _bundle()
    layout = _layout_for(bundle, tmp_path)
    runner = _FakeRunner()

    with pytest.raises(InstallError) as excinfo:
        create_venv(
            layout, bundle, python_exe=tmp_path / "python.exe", run_command=runner
        )

    assert excinfo.value.code == "staging-missing"
    assert runner.calls == []


def test_venv创建非零时清理半成品(tmp_path: Path) -> None:
    bundle = _bundle()
    layout = _layout_for(bundle, tmp_path)
    _dep_staging(layout)
    runner = _FakeRunner(venv_returncode=7)

    with pytest.raises(InstallError) as excinfo:
        create_venv(
            layout, bundle, python_exe=tmp_path / "python.exe", run_command=runner
        )

    assert excinfo.value.code == "venv-create-failed"
    assert len(runner.calls) == 1
    assert not layout.venv_dir.exists()


def test_pip非零时清理venv(tmp_path: Path) -> None:
    bundle = _bundle()
    layout = _layout_for(bundle, tmp_path)
    staging = _dep_staging(layout)
    runner = _FakeRunner(pip_returncode=9)

    with pytest.raises(InstallError) as excinfo:
        create_venv(
            layout, bundle, python_exe=tmp_path / "python.exe", run_command=runner
        )

    assert excinfo.value.code == "pip-install-failed"
    assert len(runner.calls) == 2
    assert not layout.venv_dir.exists()
    assert staging.exists()


def test_venv命令假装成功但解释器不存在时拒绝(tmp_path: Path) -> None:
    bundle = _bundle()
    layout = _layout_for(bundle, tmp_path)
    _dep_staging(layout)
    runner = _FakeRunner(create_python=False)

    with pytest.raises(InstallError) as excinfo:
        create_venv(
            layout, bundle, python_exe=tmp_path / "python.exe", run_command=runner
        )

    assert excinfo.value.code == "venv-python-missing"
    assert not layout.venv_dir.exists()


def test_真venv与空依赖离线安装(tmp_path: Path) -> None:
    """真跑 `-m venv` + 空 requirements 的 `pip --no-index`（不联网）。"""
    bundle = _bundle()
    layout = plan_install(
        bundle,
        tmp_path / "install",
        platform=sys.platform,
        home_dir=tmp_path / "home",
    )
    _dep_staging(layout)

    venv = create_venv(
        layout, bundle, python_exe=Path(sys.executable), platform=sys.platform
    )

    assert venv_python(venv, platform=sys.platform).is_file()


# ---------- 总编排 ----------


class _FailIfCalledRunner:
    def __call__(self, argv: object, cwd: Path) -> int:
        raise AssertionError("幂等路径不应再执行任何命令")


def _install_archive(
    tmp_path: Path, *, target: str = "win32-x64-nvidia-cuda12"
) -> tuple[Bundle, Path]:
    archive = _write_zip(
        tmp_path / "bundle.zip",
        {
            "ComfyUI/main.py": b"print('ok')\n",
            "ComfyUI/requirements.txt": b"",
            "wheels/torch.whl": b"wheel",
        },
    )
    return _bundle_for(archive, target=target), archive


def _install(
    tmp_path: Path,
    bundle: Bundle,
    archive: Path,
    runner: object,
) -> Path:
    return install_bundle(
        bundle,
        archive,
        tmp_path / "install",
        python_exe=tmp_path / "runtime" / "python.exe",
        run_command=runner,  # type: ignore[arg-type]
        platform="win32",
        home_dir=tmp_path / "home",
    )


def test_安装编排成功并写ready与指针(tmp_path: Path) -> None:
    bundle, archive = _install_archive(tmp_path)
    layout = _layout_for(bundle, tmp_path)
    runner = _FakeRunner(state_path=layout.install_state)

    version_dir = _install(tmp_path, bundle, archive, runner)

    assert version_dir == layout.version_dir
    assert (version_dir / "ComfyUI" / "main.py").is_file()
    assert layout.ready_marker.is_file()
    assert not layout.staging_dir.exists()

    pointer = json.loads(layout.current_pointer.read_text(encoding="utf-8"))
    assert pointer == {
        "version": "0.1.11",
        "target": "win32-x64-nvidia-cuda12",
        "buildId": "20260926",
        "directory": layout.bundle_id,
        "launchArgs": ["--enable-manager"],
    }

    state = json.loads(layout.install_state.read_text(encoding="utf-8"))
    assert state["phase"] == INSTALL_PHASE_READY
    assert state["code"] == ""
    assert state["message"] == ""
    assert state["archiveSha256"] == bundle.sha256
    assert runner.phases == [
        INSTALL_PHASE_CREATING_VENV,
        INSTALL_PHASE_INSTALLING,
    ]


def test_安装时下载加速轮子并显式加入离线pip(tmp_path: Path) -> None:
    """E96：不重打整个运行时，也能用版本化 wheel override 解锁 cu130。"""
    bundle, archive = _install_archive(tmp_path)
    override = SimpleNamespace(
        package="torch",
        file="torch-2.14.0+cu130-cp312-cp312-win_amd64.whl",
        sha256="b" * 64,
        size_bytes=5,
        urls={"domestic": "https://download.example/torch-cu130.whl"},
    )
    bundle = _bundle_for(
        archive,
        wheel_overrides=(override,),
    )
    downloaded: list[Path] = []

    def _download(item: object, wheels_dir: Path) -> None:
        assert item is override
        target = wheels_dir / override.file
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"wheel")
        downloaded.append(target)

    layout = _layout_for(bundle, tmp_path)
    runner = _FakeRunner()
    version_dir = install_bundle(
        bundle,
        archive,
        tmp_path / "install",
        python_exe=tmp_path / "runtime" / "python.exe",
        run_command=runner,  # type: ignore[arg-type]
        platform="win32",
        home_dir=tmp_path / "home",
        wheel_download_impl=_download,
    )

    assert downloaded == [layout.staging_dir / "wheels" / override.file]
    assert (version_dir / "wheels" / override.file).is_file()
    pip_call = next(args for args, _cwd in runner.calls if args[1:4] == ["-m", "pip", "install"])
    assert "torch" in pip_call


def test_安装默认路径调用download_bundle处理WheelOverride(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """H10：不注入 `wheel_download_impl` 时，默认必须走 `download_bundle`。"""
    bundle, archive = _install_archive(tmp_path)
    override = SimpleNamespace(
        package="torch",
        file="torch-2.14.0+cu130-cp312-cp312-win_amd64.whl",
        sha256="b" * 64,
        size_bytes=5,
        urls={"domestic": "https://download.example/torch-cu130.whl"},
    )
    bundle = _bundle_for(archive, wheel_overrides=(override,))
    calls: list[tuple[object, Path]] = []

    def _download(item: object, wheels_dir: Path) -> None:
        calls.append((item, wheels_dir))
        wheels_dir.mkdir(parents=True, exist_ok=True)
        (wheels_dir / override.file).write_bytes(b"wheel")

    monkeypatch.setattr(installer, "download_bundle", _download)
    layout = _layout_for(bundle, tmp_path)
    version_dir = install_bundle(
        bundle,
        archive,
        tmp_path / "install",
        python_exe=tmp_path / "runtime" / "python.exe",
        run_command=_FakeRunner(),  # type: ignore[arg-type]
        platform="win32",
        home_dir=tmp_path / "home",
        wheel_download_impl=None,
    )

    assert calls == [(override, layout.staging_dir / "wheels")]
    assert (version_dir / "wheels" / override.file).is_file()


def test_幂等第二次不重复建也不改ready(tmp_path: Path) -> None:
    bundle, archive = _install_archive(tmp_path)
    layout = _layout_for(bundle, tmp_path)
    first = _install(tmp_path, bundle, archive, _FakeRunner())
    ready_before = layout.ready_marker.read_text(encoding="utf-8")

    second = _install(tmp_path, bundle, archive, _FailIfCalledRunner())

    assert second == first == layout.version_dir
    assert layout.ready_marker.read_text(encoding="utf-8") == ready_before
    state = json.loads(layout.install_state.read_text(encoding="utf-8"))
    assert state["phase"] == INSTALL_PHASE_READY
    assert not layout.staging_dir.exists()


def test_ready在但指针缺失时补写指针而不是假成功(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-259：`.ready` 在但 `current.json` 缺失 ⇒ 不许直接返回成功，要补指针。"""
    bundle, archive = _install_archive(tmp_path)
    layout = _layout_for(bundle, tmp_path)
    _install(tmp_path, bundle, archive, _FakeRunner())
    layout.current_pointer.unlink()

    def _boom_extract(*args: object, **kwargs: object) -> Path:
        raise AssertionError("半残自愈不应重新解包")

    monkeypatch.setattr(installer, "extract_bundle", _boom_extract)

    repaired = _install(tmp_path, bundle, archive, _FailIfCalledRunner())

    assert repaired == layout.version_dir
    assert layout.ready_marker.is_file()
    assert layout.current_pointer.is_file()
    pointer = json.loads(layout.current_pointer.read_text(encoding="utf-8"))
    assert pointer == {
        "version": bundle.version,
        "target": bundle.target,
        "buildId": bundle.build_id,
        "directory": layout.bundle_id,
        "launchArgs": list(bundle.launch_args),
    }
    state = json.loads(layout.install_state.read_text(encoding="utf-8"))
    assert state["phase"] == INSTALL_PHASE_READY

    # 指针补上后再调：真幂等，不重解包、不执行命令。
    assert (
        _install(tmp_path, bundle, archive, _FailIfCalledRunner())
        == layout.version_dir
    )


def test_ready在但指针指向别的版本时改指向本版本(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-259：`.ready` 在 + 指针指向别的版本 ⇒ 不许假成功，也不许留旧指针。"""
    bundle_old, archive_old = _install_archive(tmp_path)
    layout_old = _layout_for(bundle_old, tmp_path)
    _install(tmp_path, bundle_old, archive_old, _FakeRunner())
    old_pointer = json.loads(
        layout_old.current_pointer.read_text(encoding="utf-8")
    )
    assert old_pointer["directory"] == layout_old.bundle_id

    archive_new = _write_zip(
        tmp_path / "bundle-new.zip",
        {
            "ComfyUI/main.py": b"print('new')\n",
            "ComfyUI/requirements.txt": b"",
            "wheels/torch.whl": b"wheel",
        },
    )
    bundle_new = _bundle_for(archive_new, version="0.1.12", build_id="20260927")
    layout_new = _layout_for(bundle_new, tmp_path)
    assert layout_new.version_dir != layout_old.version_dir
    (layout_new.version_dir / "ComfyUI").mkdir(parents=True)
    (layout_new.version_dir / "ComfyUI" / "main.py").write_text(
        "print('new')\n", encoding="utf-8"
    )
    layout_new.ready_marker.write_text("2.0", encoding="utf-8")

    def _boom_extract(*args: object, **kwargs: object) -> Path:
        raise AssertionError("半残自愈不应重新解包")

    monkeypatch.setattr(installer, "extract_bundle", _boom_extract)

    repaired = _install(tmp_path, bundle_new, archive_new, _FailIfCalledRunner())

    assert repaired == layout_new.version_dir
    pointer = json.loads(layout_new.current_pointer.read_text(encoding="utf-8"))
    assert pointer["directory"] == layout_new.bundle_id
    assert pointer["version"] == bundle_new.version
    assert pointer["target"] == bundle_new.target
    assert pointer["buildId"] == bundle_new.build_id
    assert layout_old.version_dir.is_dir()  # 历史版本目录不被删


@pytest.mark.parametrize(
    ("stale_field", "stale_value"),
    [
        ("buildId", "stale-build-id"),
        ("version", "stale-version"),
        ("target", "stale-target"),
    ],
    ids=["buildId", "version", "target"],
)
def test_指针目录相同但身份字段不符时重写指针(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stale_field: str,
    stale_value: str,
) -> None:
    """P-259 补牙：目录指向本版本、但 `version`/`target`/`buildId` 任一陈旧 ⇒ 仍要重写指针。

    Why 构造「目录相同、身份不同」：`bundle_directory` 是 version/buildId/target 的
    哈希，正常 bundle 不会撞目录；但 `current.json` 可能被历史版本/人工/崩溃写坏，
    留下「directory 对、其余身份旧」的半残指针。只比对目录（`_pointer_points_at`）
    会把它当已装好直接返回，旧身份永远留着——本用例对三个身份字段逐个上牙，
    每个字段单独陈旧都必须触发补写。
    """
    bundle, archive = _install_archive(tmp_path)
    layout = _layout_for(bundle, tmp_path)
    _install(tmp_path, bundle, archive, _FakeRunner())

    stale_pointer = json.loads(layout.current_pointer.read_text(encoding="utf-8"))
    stale_pointer[stale_field] = stale_value
    # 前提校验：只有目标身份字段被改，directory 保持指向本版本。
    assert stale_pointer["directory"] == layout.bundle_id
    layout.current_pointer.write_text(
        json.dumps(stale_pointer), encoding="utf-8"
    )

    def _boom_extract(*args: object, **kwargs: object) -> Path:
        raise AssertionError("身份不符只补指针，不应重新解包")

    monkeypatch.setattr(installer, "extract_bundle", _boom_extract)

    repaired = _install(tmp_path, bundle, archive, _FailIfCalledRunner())

    assert repaired == layout.version_dir
    pointer = json.loads(layout.current_pointer.read_text(encoding="utf-8"))
    assert pointer["version"] == bundle.version
    assert pointer["target"] == bundle.target
    assert pointer["buildId"] == bundle.build_id
    assert pointer["directory"] == layout.bundle_id


def test_指针与ready匹配时幂等不再解包(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-259 正常路径：指针 + `.ready` 匹配 ⇒ 幂等返回，不重解包、不重写指针。"""
    bundle, archive = _install_archive(tmp_path)
    layout = _layout_for(bundle, tmp_path)
    _install(tmp_path, bundle, archive, _FakeRunner())

    def _boom_extract(*args: object, **kwargs: object) -> Path:
        raise AssertionError("已装好时不应重新解包")

    def _boom_pointer(*args: object, **kwargs: object) -> Path:
        raise AssertionError("已装好时不应重写指针")

    monkeypatch.setattr(installer, "extract_bundle", _boom_extract)
    monkeypatch.setattr(installer, "write_current_pointer", _boom_pointer)

    second = _install(tmp_path, bundle, archive, _FailIfCalledRunner())

    assert second == layout.version_dir


def test_目标目录已存在但未ready时拒绝覆盖(tmp_path: Path) -> None:
    bundle, archive = _install_archive(tmp_path)
    layout = _layout_for(bundle, tmp_path)
    layout.version_dir.mkdir(parents=True)
    (layout.version_dir / "user-data.txt").write_text("keep", encoding="utf-8")
    runner = _FakeRunner()

    with pytest.raises(InstallError) as excinfo:
        _install(tmp_path, bundle, archive, runner)

    assert excinfo.value.code == "target-exists"
    assert runner.calls == []
    assert (layout.version_dir / "user-data.txt").read_text(encoding="utf-8") == "keep"
    assert not layout.current_pointer.exists()
    assert not layout.staging_dir.exists()
    state = json.loads(layout.install_state.read_text(encoding="utf-8"))
    assert state["phase"] == INSTALL_PHASE_FAILED
    assert state["code"] == "target-exists"


def test_pip失败时状态failed且无指针且清理半成品(tmp_path: Path) -> None:
    bundle, archive = _install_archive(tmp_path)
    layout = _layout_for(bundle, tmp_path)
    runner = _FakeRunner(pip_returncode=3)

    with pytest.raises(InstallError) as excinfo:
        _install(tmp_path, bundle, archive, runner)

    assert excinfo.value.code == "pip-install-failed"
    assert not layout.current_pointer.exists()
    assert not layout.version_dir.exists()
    assert not layout.staging_dir.exists()
    assert not layout.venv_dir.exists()
    state = json.loads(layout.install_state.read_text(encoding="utf-8"))
    assert state["phase"] == INSTALL_PHASE_FAILED
    assert state["code"] == "pip-install-failed"
    assert state["message"]


def test_包校验失败写failed状态且不落staging(tmp_path: Path) -> None:
    bundle, archive = _install_archive(tmp_path)
    bundle = Bundle(
        target=bundle.target,
        version=bundle.version,
        build_id=bundle.build_id,
        file=bundle.file,
        sha256="c" * 64,
        size_bytes=bundle.size_bytes,
        installed_bytes=bundle.installed_bytes,
        urls=bundle.urls,
        launch_args=bundle.launch_args,
        runtime=bundle.runtime,
    )
    layout = _layout_for(bundle, tmp_path)

    with pytest.raises(InstallError) as excinfo:
        _install(tmp_path, bundle, archive, _FakeRunner())

    assert excinfo.value.code == "archive-verify-failed"
    assert not layout.staging_dir.exists()
    assert not layout.current_pointer.exists()
    state = json.loads(layout.install_state.read_text(encoding="utf-8"))
    assert state["phase"] == INSTALL_PHASE_FAILED
    assert state["code"] == "archive-verify-failed"


def test_解压前先写verifying状态(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle, archive = _install_archive(tmp_path)
    layout = _layout_for(bundle, tmp_path)
    observed: list[str] = []

    def fake_extract(
        archive_path: object,
        extract_layout: InstallLayout,
        extract_bundle_meta: Bundle,
        *,
        platform: str,
    ) -> Path:
        payload = json.loads(
            extract_layout.install_state.read_text(encoding="utf-8")
        )
        observed.append(payload["phase"])
        raise InstallError("boom", "测试用解压失败")

    monkeypatch.setattr(installer, "extract_bundle", fake_extract)

    with pytest.raises(InstallError) as excinfo:
        _install(tmp_path, bundle, archive, _FakeRunner())

    assert excinfo.value.code == "boom"
    assert observed == [INSTALL_PHASE_VERIFYING]
    state = json.loads(layout.install_state.read_text(encoding="utf-8"))
    assert state["phase"] == INSTALL_PHASE_FAILED
    assert state["code"] == "boom"


def test_指针写失败时不伪装ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle, archive = _install_archive(tmp_path)
    layout = _layout_for(bundle, tmp_path)

    def fake_pointer(pointer_layout: InstallLayout, pointer_bundle: Bundle) -> Path:
        raise InstallError("current-pointer-failed", "写指针失败")

    monkeypatch.setattr(installer, "write_current_pointer", fake_pointer)

    with pytest.raises(InstallError) as excinfo:
        _install(tmp_path, bundle, archive, _FakeRunner())

    assert excinfo.value.code == "current-pointer-failed"
    assert not layout.current_pointer.exists()
    state = json.loads(layout.install_state.read_text(encoding="utf-8"))
    assert state["phase"] == INSTALL_PHASE_FAILED
    assert state["code"] == "current-pointer-failed"
    assert state["phase"] != INSTALL_PHASE_READY


def test_指针写失败回滚版本目录且重试成功(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """commit 成功但指针失败：不许留假 ready，下次同 bundle 必须能重装。"""
    bundle, archive = _install_archive(tmp_path)
    layout = _layout_for(bundle, tmp_path)

    def fake_pointer(pointer_layout: InstallLayout, pointer_bundle: Bundle) -> Path:
        raise InstallError("current-pointer-failed", "写指针失败")

    monkeypatch.setattr(installer, "write_current_pointer", fake_pointer)

    with pytest.raises(InstallError) as excinfo:
        _install(tmp_path, bundle, archive, _FakeRunner())

    assert excinfo.value.code == "current-pointer-failed"
    assert not layout.ready_marker.exists()
    assert not layout.current_pointer.exists()
    assert not layout.version_dir.exists()
    assert not layout.staging_dir.exists()
    assert not layout.venv_dir.exists()
    assert is_installed(layout) is False
    state = json.loads(layout.install_state.read_text(encoding="utf-8"))
    assert state["phase"] == INSTALL_PHASE_FAILED
    assert state["code"] == "current-pointer-failed"

    # 去掉故障注入后重装：证明回滚把磁盘退回了「可重新 staging」的状态。
    monkeypatch.undo()
    version_dir = _install(tmp_path, bundle, archive, _FakeRunner())

    assert version_dir == layout.version_dir
    assert layout.ready_marker.is_file()
    assert is_installed(layout) is True
    pointer = json.loads(layout.current_pointer.read_text(encoding="utf-8"))
    assert pointer["directory"] == layout.bundle_id
    ready_state = json.loads(layout.install_state.read_text(encoding="utf-8"))
    assert ready_state["phase"] == INSTALL_PHASE_READY


def test_就绪标记写失败时恢复安装前的指针(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """指针已写成功、`.ready` 失败：旧 current.json 按写入前的字节还回去，不留半成品指向。"""
    bundle, archive = _install_archive(tmp_path)
    layout = _layout_for(bundle, tmp_path)
    layout.backend_dir.mkdir(parents=True, exist_ok=True)
    old_pointer = b'{"version": "0.0.9", "directory": "bold"}'
    layout.current_pointer.write_bytes(old_pointer)

    def boom_ready(ready_layout: InstallLayout) -> Path:
        raise InstallError("ready-marker-failed", "写就绪标记失败")

    monkeypatch.setattr(installer, "_write_ready_marker", boom_ready)

    with pytest.raises(InstallError) as excinfo:
        _install(tmp_path, bundle, archive, _FakeRunner())

    assert excinfo.value.code == "ready-marker-failed"
    assert not layout.ready_marker.exists()
    assert not layout.version_dir.exists()
    assert not layout.staging_dir.exists()
    assert not layout.venv_dir.exists()
    assert is_installed(layout) is False
    assert layout.current_pointer.read_bytes() == old_pointer
    assert not list(layout.backend_dir.glob("*.tmp"))
    state = json.loads(layout.install_state.read_text(encoding="utf-8"))
    assert state["phase"] == INSTALL_PHASE_FAILED
    assert state["code"] == "ready-marker-failed"


# ---------- P-221 H2：staging / 目标目录的所有权与隔离 ----------
#
# 契约：
# 1. 锁文件记录的 pid 已死 ⇒ 自动改名隔离（`stale-staging-*` / `stale-version-*`）
#    后继续安装；**不直接删**，现场保留；
# 2. pid 存活 / 无法判定 ⇒ 报 `staging-exists`（上层映射 retryable），
#    **不删不隔离**，绝不误伤另一进程；
# 3. 目标版本目录不完整且可判定是本安装的残留 ⇒ 隔离后重装；
#    用户数据（无 ComfyUI 树且无锁）⇒ 继续 `target-exists`，不覆盖；
# 4. 成功路径释放锁文件；旧锁文件随残留一起改名保留。

# 必然不存在的 pid：Windows `OpenProcess` 会回 ERROR_INVALID_PARAMETER，
# POSIX `kill` 回 ESRCH（Linux 的 pid_max 远小于该值）。
DEAD_PID = 2**31 - 1


def _claim_path(layout: InstallLayout) -> Path:
    """staging 所有权锁：`backend/<id>.tmp.lock`（与 staging 同目录的兄弟文件）。"""
    return layout.staging_dir.with_name(f"{layout.staging_dir.name}.lock")


def _write_claim(path: Path, pid: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "pid": pid,
                "host": socket.gethostname(),
                "createdAt": time.time(),
            }
        ),
        encoding="utf-8",
    )


def _stale_staging_dirs(layout: InstallLayout) -> list[Path]:
    return [
        path
        for path in layout.backend_dir.glob("stale-staging-*")
        if path.is_dir()
    ]


def _stale_version_dirs(layout: InstallLayout) -> list[Path]:
    return [
        path
        for path in layout.backend_dir.glob("stale-version-*")
        if path.is_dir()
    ]


def test_pid存活探测识别当前进程与不存在的pid() -> None:
    assert installer.pid_is_alive(os.getpid()) is True
    assert installer.pid_is_alive(DEAD_PID) is False


def test_死staging锁自动隔离并继续安装(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    bundle, archive = _install_archive(tmp_path)
    layout = _layout_for(bundle, tmp_path)
    layout.staging_dir.mkdir(parents=True)
    marker = layout.staging_dir / "leftover.txt"
    marker.write_text("previous attempt", encoding="utf-8")
    _write_claim(_claim_path(layout), DEAD_PID)
    runner = _FakeRunner()

    with caplog.at_level(logging.WARNING, logger="comfyui_backend.installer"):
        version_dir = _install(tmp_path, bundle, archive, runner)

    # 隔离不得静默：现场/日志里要能看见「谁被改名到什么」。
    assert any("已隔离" in record.getMessage() for record in caplog.records)

    assert version_dir == layout.version_dir
    assert layout.ready_marker.is_file()
    assert not layout.staging_dir.exists()
    # 现场保留：旧 staging 只改名、没有删。
    isolated = _stale_staging_dirs(layout)
    assert len(isolated) == 1
    assert (isolated[0] / "leftover.txt").read_text(encoding="utf-8") == "previous attempt"
    # 旧锁同样保留成隔离名，新锁在成功后被释放。
    assert list(layout.backend_dir.glob("stale-staging-*.lock"))
    assert not _claim_path(layout).exists()
    state = json.loads(layout.install_state.read_text(encoding="utf-8"))
    assert state["phase"] == INSTALL_PHASE_READY


def test_隔离后的staging证据在后续失败清理中仍保留(tmp_path: Path) -> None:
    """隔离是「保留现场」：本次安装后续失败只清本次 staging，不碰 stale-*。"""
    bundle, archive = _install_archive(tmp_path)
    layout = _layout_for(bundle, tmp_path)
    layout.staging_dir.mkdir(parents=True)
    marker = layout.staging_dir / "leftover.txt"
    marker.write_text("previous attempt", encoding="utf-8")
    _write_claim(_claim_path(layout), DEAD_PID)
    runner = _FakeRunner(pip_returncode=3)

    with pytest.raises(InstallError) as excinfo:
        _install(tmp_path, bundle, archive, runner)

    assert excinfo.value.code == "pip-install-failed"
    isolated = _stale_staging_dirs(layout)
    assert len(isolated) == 1
    assert (isolated[0] / "leftover.txt").read_text(encoding="utf-8") == "previous attempt"
    assert not layout.staging_dir.exists()
    assert not _claim_path(layout).exists()


def test_staging锁无法判定时保守拒绝且不动残留(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle, archive = _install_archive(tmp_path)
    layout = _layout_for(bundle, tmp_path)
    layout.staging_dir.mkdir(parents=True)
    marker = layout.staging_dir / "leftover.txt"
    marker.write_text("previous attempt", encoding="utf-8")
    _write_claim(_claim_path(layout), 424242)
    monkeypatch.setattr(installer, "pid_is_alive", lambda *_args, **_kwargs: None)
    runner = _FakeRunner()

    with pytest.raises(InstallError) as excinfo:
        _install(tmp_path, bundle, archive, runner)

    assert excinfo.value.code == "staging-exists"
    assert marker.read_text(encoding="utf-8") == "previous attempt"
    assert not _stale_staging_dirs(layout)
    assert runner.calls == []
    state = json.loads(layout.install_state.read_text(encoding="utf-8"))
    assert state["phase"] == INSTALL_PHASE_FAILED
    assert state["code"] == "staging-exists"


def test_staging锁内容损坏按无法判定保守拒绝(tmp_path: Path) -> None:
    """读不懂的锁绝不能落进 DEAD 分支（否则会把可能活着的 staging 隔离掉）。"""
    bundle, archive = _install_archive(tmp_path)
    layout = _layout_for(bundle, tmp_path)
    layout.staging_dir.mkdir(parents=True)
    marker = layout.staging_dir / "leftover.txt"
    marker.write_text("previous attempt", encoding="utf-8")
    _claim_path(layout).write_text('{"schemaVersion": 1}', encoding="utf-8")
    runner = _FakeRunner()

    with pytest.raises(InstallError) as excinfo:
        _install(tmp_path, bundle, archive, runner)

    assert excinfo.value.code == "staging-exists"
    assert marker.read_text(encoding="utf-8") == "previous attempt"
    assert not _stale_staging_dirs(layout)
    assert runner.calls == []


def test_staging有活锁时第二次install拒绝且不误伤(tmp_path: Path) -> None:
    bundle, archive = _install_archive(tmp_path)
    layout = _layout_for(bundle, tmp_path)
    layout.staging_dir.mkdir(parents=True)
    marker = layout.staging_dir / "leftover.txt"
    marker.write_text("previous attempt", encoding="utf-8")
    _write_claim(_claim_path(layout), os.getpid())
    runner = _FakeRunner()

    with pytest.raises(InstallError) as excinfo:
        _install(tmp_path, bundle, archive, runner)

    assert excinfo.value.code == "staging-exists"
    assert layout.staging_dir.is_dir()
    assert marker.read_text(encoding="utf-8") == "previous attempt"
    assert not _stale_staging_dirs(layout)
    assert _claim_path(layout).is_file()
    assert runner.calls == []


@pytest.mark.parametrize("with_claim", [True, False])
def test_不完整目标目录按所有权或历史残留隔离后重装(
    tmp_path: Path, with_claim: bool
) -> None:
    """目标目录没 `.ready`：本安装残留（死锁）或历史版本残留（有 ComfyUI 树）都不能永久挡死。"""
    bundle, archive = _install_archive(tmp_path)
    layout = _layout_for(bundle, tmp_path)
    stale_target = layout.version_dir
    (stale_target / "ComfyUI").mkdir(parents=True)
    (stale_target / "ComfyUI" / "main.py").write_text("old", encoding="utf-8")
    (stale_target / "half-installed.txt").write_text("keep me", encoding="utf-8")
    if with_claim:
        _write_claim(_claim_path(layout), DEAD_PID)
    runner = _FakeRunner()

    version_dir = _install(tmp_path, bundle, archive, runner)

    assert version_dir == layout.version_dir
    assert layout.ready_marker.is_file()
    isolated = _stale_version_dirs(layout)
    assert len(isolated) == 1
    assert (isolated[0] / "half-installed.txt").read_text(encoding="utf-8") == "keep me"
    assert not _claim_path(layout).exists()


# ---------------------------------------------------------------- 加速件自检


def _acceleration_staging(layout: InstallLayout) -> Path:
    staging = _dep_staging(layout, manager=True)
    (staging / "wheels" / "acceleration-requirements.txt").write_text(
        "block-sparse-attn==0.0.0\n", encoding="utf-8"
    )
    return staging


def test_有加速闭包时pip追加清单并回调状态(tmp_path: Path) -> None:
    from comfyui_backend.acceleration_check import AccelerationStatus

    bundle = _bundle()
    layout = _layout_for(bundle, tmp_path)
    staging = _acceleration_staging(layout)
    runner = _FakeRunner()
    status = AccelerationStatus(bsa=True, sage=True, triton=True, detail="ok")
    captured: list[AccelerationStatus] = []

    create_venv(
        layout,
        bundle,
        python_exe=tmp_path / "python.exe",
        run_command=runner,
        platform="win32",
        acceleration_check_impl=lambda *_args, **_kwargs: status,
        acceleration_status_callback=captured.append,
    )

    pip_argv = runner.calls[1][0]
    requirements = staging / "wheels" / "acceleration-requirements.txt"
    assert pip_argv.count("-r") == 3
    assert str(requirements) in pip_argv
    assert captured == [status]


def test_能力探测false仍安装成功并回调状态(tmp_path: Path) -> None:
    from comfyui_backend.acceleration_check import AccelerationStatus

    bundle = _bundle()
    layout = _layout_for(bundle, tmp_path)
    _acceleration_staging(layout)
    runner = _FakeRunner()
    captured: list[AccelerationStatus] = []

    create_venv(
        layout,
        bundle,
        python_exe=tmp_path / "python.exe",
        run_command=runner,
        platform="win32",
        acceleration_check_impl=lambda *_args, **_kwargs: AccelerationStatus(
            bsa=True, sage=False, triton=False, detail="opt-in unavailable"
        ),
        acceleration_status_callback=captured.append,
    )

    assert layout.venv_dir.exists()
    assert captured[0].sage is False
    assert captured[0].triton is False


def test_自检进程失败删venv且不写状态(tmp_path: Path) -> None:
    from comfyui_backend.acceleration_check import ACCELERATION_STATUS_FILENAME

    bundle = _bundle()
    layout = _layout_for(bundle, tmp_path)
    _acceleration_staging(layout)
    runner = _FakeRunner()

    def _crash(*_args, **_kwargs):
        raise RuntimeError("self-check crashed")

    with pytest.raises(InstallError) as raised:
        create_venv(
            layout,
            bundle,
            python_exe=tmp_path / "python.exe",
            run_command=runner,
            platform="win32",
            acceleration_check_impl=_crash,
        )

    assert raised.value.code == "acceleration-selfcheck-failed"
    assert not layout.venv_dir.exists()
    assert not (layout.install_root / "backend" / ACCELERATION_STATUS_FILENAME).exists()


def test_commit失败不覆盖旧加速状态(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """P2：状态文件必须在 commit/ready 成功后落盘；失败安装不许覆盖旧运行时状态。"""
    from comfyui_backend.acceleration_check import (
        ACCELERATION_STATUS_FILENAME,
        AccelerationStatus,
    )

    archive = _write_zip(
        tmp_path / "bundle.zip",
        {
            "ComfyUI/main.py": b"print('ok')\n",
            "ComfyUI/requirements.txt": b"",
            "wheels/torch.whl": b"wheel",
            "wheels/acceleration-requirements.txt": b"block-sparse-attn==0.0.0\n",
        },
    )
    bundle = _bundle_for(archive)
    layout = _layout_for(bundle, tmp_path)
    status_path = layout.install_root / "backend" / ACCELERATION_STATUS_FILENAME
    status_path.parent.mkdir(parents=True, exist_ok=True)
    old_bytes = b'{"bsa": false, "sage": false, "triton": false, "detail": "old"}'
    status_path.write_bytes(old_bytes)

    def _boom(*_args, **_kwargs):
        raise InstallError("commit-failed", "commit boom")

    monkeypatch.setattr(installer, "commit_install", _boom)

    with pytest.raises(InstallError):
        install_bundle(
            bundle,
            archive,
            tmp_path / "install",
            python_exe=tmp_path / "runtime" / "python.exe",
            run_command=_FakeRunner(),  # type: ignore[arg-type]
            platform="win32",
            home_dir=tmp_path / "home",
            acceleration_check_impl=lambda *_args, **_kwargs: AccelerationStatus(
                bsa=True, sage=True, triton=True, detail="new"
            ),
        )

    assert status_path.read_bytes() == old_bytes


def _acceleration_archive(tmp_path: Path) -> tuple[Bundle, Path]:
    archive = _write_zip(
        tmp_path / "bundle.zip",
        {
            "ComfyUI/main.py": b"print('ok')\n",
            "ComfyUI/requirements.txt": b"",
            "wheels/torch.whl": b"wheel",
            "wheels/acceleration-requirements.txt": b"block-sparse-attn==0.0.0\n",
        },
    )
    return _bundle_for(archive), archive


def test_install_bundle成功后写加速状态(tmp_path: Path) -> None:
    from comfyui_backend.acceleration_check import (
        ACCELERATION_STATUS_FILENAME,
        AccelerationStatus,
    )

    bundle, archive = _acceleration_archive(tmp_path)
    layout = _layout_for(bundle, tmp_path)
    version_dir = install_bundle(
        bundle,
        archive,
        tmp_path / "install",
        python_exe=tmp_path / "runtime" / "python.exe",
        run_command=_FakeRunner(),  # type: ignore[arg-type]
        platform="win32",
        home_dir=tmp_path / "home",
        acceleration_check_impl=lambda *_args, **_kwargs: AccelerationStatus(
            bsa=True, sage=False, triton=False, detail="partial"
        ),
    )

    assert version_dir == layout.version_dir
    raw = json.loads(
        (layout.install_root / "backend" / ACCELERATION_STATUS_FILENAME).read_text(
            encoding="utf-8"
        )
    )
    assert raw == {"bsa": True, "sage": False, "triton": False, "detail": "partial"}


def test_ready失败保留旧加速状态(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from comfyui_backend.acceleration_check import (
        ACCELERATION_STATUS_FILENAME,
        AccelerationStatus,
    )

    bundle, archive = _acceleration_archive(tmp_path)
    layout = _layout_for(bundle, tmp_path)
    status_path = layout.install_root / "backend" / ACCELERATION_STATUS_FILENAME
    status_path.parent.mkdir(parents=True, exist_ok=True)
    old_bytes = b'{"bsa": true, "sage": true, "triton": true, "detail": "old"}'
    status_path.write_bytes(old_bytes)

    def _boom(_layout: InstallLayout) -> Path:
        raise InstallError("ready-marker-failed", "ready boom")

    monkeypatch.setattr(installer, "_write_ready_marker", _boom)

    with pytest.raises(InstallError):
        install_bundle(
            bundle,
            archive,
            tmp_path / "install",
            python_exe=tmp_path / "runtime" / "python.exe",
            run_command=_FakeRunner(),  # type: ignore[arg-type]
            platform="win32",
            home_dir=tmp_path / "home",
            acceleration_check_impl=lambda *_args, **_kwargs: AccelerationStatus(
                bsa=False, sage=True, triton=True, detail="new should not land"
            ),
        )

    assert status_path.read_bytes() == old_bytes
