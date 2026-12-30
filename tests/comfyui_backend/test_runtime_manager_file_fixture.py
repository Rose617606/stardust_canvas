"""运行时管家的 `file://` 极小包夹具：**不真下载 3GB**。

硬要求：安装链要能用本地 `file://` 清单跑通；本文件把 tar.gz 造到几 KB，
下载/venv/pip 全部注入，证明运行时管家可以走真实「下载 → 解压 → 提交」链而不碰网络。

本文件先钉**现有底层**（`downloader`／`installer`）的 file:// 契约；manager 接上后
`test_manager_install...` 那一条转绿（当前产品 manager 未落地 ⇒ 红）。
"""

from __future__ import annotations

import hashlib
import io
import sys
import tarfile
from pathlib import Path

import pytest

from comfyui_backend.downloader import download_bundle
from comfyui_backend.installer import install_bundle
from comfyui_backend.manifest import Bundle


def _tiny_bundle(tmp_path: Path) -> tuple[Bundle, Path]:
    archive = tmp_path / "tiny-backend.tar.gz"
    payload = {
        "ComfyUI/main.py": b"print('tiny comfy')\n",
        "ComfyUI/requirements.txt": b"",
        "wheels/tiny.whl": b"wheel",
    }
    with tarfile.open(archive, "w:gz") as handle:
        for name, data in payload.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            handle.addfile(info, io.BytesIO(data))
    raw = archive.read_bytes()
    bundle = Bundle(
        target="win32-x64-nvidia-cuda12",
        version="0.0.1",
        build_id="fixture",
        file=archive.name,
        sha256=hashlib.sha256(raw).hexdigest(),
        size_bytes=len(raw),
        installed_bytes=1,
        urls={"domestic": archive.as_uri()},
        launch_args=(),
        runtime="cuda12",
    )
    return bundle, archive


def _fake_runner(argv: list[str], _cwd: Path) -> int:
    """假 venv/pip：`python -m venv` 时把解释器落出来；其余命令回 0。"""
    if "venv" in argv and "-m" in argv:
        venv_dir = Path(argv[-1])
        (venv_dir / "Scripts").mkdir(parents=True, exist_ok=True)
        (venv_dir / "Scripts" / "python.exe").write_text("", encoding="utf-8")
    return 0


def test_file_url包能下载并安装出ready与current(tmp_path: Path) -> None:
    bundle, _archive = _tiny_bundle(tmp_path)
    download = download_bundle(bundle, tmp_path / "downloads")

    installed = install_bundle(
        bundle,
        download.path,
        tmp_path / "install",
        python_exe=sys.executable,
        run_command=_fake_runner,
        platform="win32",
        home_dir=tmp_path / "home",
    )
    assert (installed / ".ready").is_file()
    pointer = tmp_path / "install" / "backend" / "current.json"
    assert pointer.is_file()
    assert "0.0.1" in pointer.read_text(encoding="utf-8")


def test_manager可注入同一file夹具而不真下载(tmp_path: Path) -> None:
    """产品 manager 落地后：把 file:// 夹具交给它，状态应走 installed，不碰 CDN。"""
    from comfyui_backend.manager import ComfyUiRuntimeManager
    from comfyui_backend.runtime_paths import resolve_runtime_paths

    bundle, _archive = _tiny_bundle(tmp_path)
    paths = resolve_runtime_paths(
        data_dir=tmp_path / "data",
        env={},
        home_dir=tmp_path / "home",
        platform="win32",
    )
    manager = ComfyUiRuntimeManager(
        paths,
        manifest_override=bundle,
        install_impl=lambda: install_bundle(
            bundle,
            download_bundle(bundle, paths.install_root / "downloads").path,
            paths.install_root,
            python_exe=sys.executable,
            run_command=_fake_runner,
            platform="win32",
            home_dir=tmp_path / "home",
        ),
    )
    manager.install()
    manager.wait(timeout=10)
    status = manager.status()
    assert status["installed"] is True
    assert status["state"] in {"installed", "starting", "running"}
