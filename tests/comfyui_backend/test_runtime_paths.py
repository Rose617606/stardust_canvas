"""运行时管家的路径解析（`2026-10-22-运行时管家接线设计.md` 第 3／6.5 节）。

**这是红测骨架**：产品 `comfyui_backend/runtime_paths.py` 尚未落地（dev-runtime-backend
在写），本文件先钉住路径契约，产品接线后应转绿。

约定（测试侧即契约）：
- 安装根＝`STARDUST_DATA_DIR/comfyui`；
- 控制面＝`<install_root>/control`；
- 运行态＝`<control_root>/runtime-state.json`（`RUNTIME_STATE_FILENAME`）；
- 清单可由 `STARDUST_COMFYUI_MANIFEST` 覆盖，否则落安装根下 `backend-bundle.json`；
- 基础 Python 可由 `STARDUST_COMFYUI_BASE_PYTHON` 覆盖，否则当前解释器；
- venv home＝`<home>/.stardust-c`（Windows 布局，复用 installer 的既有口径）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import comfyui_backend.runtime_paths as runtime_paths
from comfyui_backend.constants import (
    COMFYUI_RUNTIME_DIRNAME,
    RUNTIME_BASE_PYTHON_ENV,
    RUNTIME_CONTROL_SUBDIR,
    RUNTIME_MANIFEST_ENV,
    RUNTIME_STATE_FILENAME,
)
from comfyui_backend.runtime_paths import (
    RuntimePaths,
    resolve_base_python,
    resolve_runtime_paths,
)


def test_默认路径按数据目录与hub_c解析(tmp_path: Path) -> None:
    paths = resolve_runtime_paths(
        data_dir=tmp_path / "data",
        env={},
        home_dir=tmp_path / "home",
        platform="win32",
    )
    assert isinstance(paths, RuntimePaths)
    assert paths.install_root == tmp_path / "data" / COMFYUI_RUNTIME_DIRNAME
    assert paths.control_root == paths.install_root / RUNTIME_CONTROL_SUBDIR
    assert paths.runtime_state == paths.control_root / RUNTIME_STATE_FILENAME
    assert paths.manifest_path == paths.install_root / "backend-bundle.json"
    assert paths.curated_nodes_dir == paths.install_root / "custom_nodes"
    assert paths.base_python == Path(sys.executable)
    assert paths.venv_home == tmp_path / "home" / ".stardust-c"


def test_清单与基础Python可由env覆盖(tmp_path: Path) -> None:
    manifest = tmp_path / "fixtures" / "bundle.json"
    python = tmp_path / "python312" / "python.exe"
    paths = resolve_runtime_paths(
        data_dir=tmp_path / "data",
        env={
            RUNTIME_MANIFEST_ENV: str(manifest),
            RUNTIME_BASE_PYTHON_ENV: str(python),
        },
        home_dir=tmp_path / "home",
        platform="win32",
    )
    assert paths.manifest_path == manifest
    assert paths.base_python == python


def test_策展节点目录可由桌面壳env注入(tmp_path: Path) -> None:
    curated = tmp_path / "resources" / "runtime-bundle" / "custom_nodes"
    paths = resolve_runtime_paths(
        data_dir=tmp_path / "data",
        env={"STARDUST_COMFYUI_CURATED_NODES": str(curated)},
        home_dir=tmp_path / "home",
        platform="win32",
    )
    assert paths.curated_nodes_dir == curated


# ── 基础 Python：env → 打包资源 → 开发态回退（随包 runtime） ──


def _simulate_packaged_layout(
    monkeypatch, tmp_path: Path, *, with_packaged_python: bool = True
) -> Path:
    """把模块位置与 `sys.executable` 摆成打包后的形状，返回 `<resources>`。

    Why 只改这两处环境事实而不是 mock `resolve_base_python`：
    打包态的真实差异就是「模块不在开发仓库」＋「sys.executable 是网关 exe」。
    `_repository_root()` 据此判开发/打包，`_packaged_base_python()` 从
    `sys.executable` 向上两级反推 `<resources>`——摆好这两个事实，被测逻辑
    （含候选存在性检查）完整执行。

    布局：`<resources>/backend/canvas-gateway.exe`（网关）＋
    `<resources>/python312/python.exe`（随包 CPython，可选）。
    """
    resources = tmp_path / "resources"
    (resources / "backend").mkdir(parents=True)
    if with_packaged_python:
        python_dir = resources / "python312"
        python_dir.mkdir(parents=True)
        (python_dir / "python.exe").write_bytes(b"")
    monkeypatch.setattr(
        runtime_paths,
        "__file__",
        str(tmp_path / "unpacked" / "runtime_paths.py"),
    )
    monkeypatch.setattr(
        sys, "executable", str(resources / "backend" / "canvas-gateway.exe")
    )
    return resources


def test_打包态缺省env时用随包Python(monkeypatch, tmp_path: Path) -> None:
    """打包态不再探测开发仓 `.venv312`；随包 candidate 存在即采用。"""
    resources = _simulate_packaged_layout(monkeypatch, tmp_path)
    assert resolve_base_python({}, platform="win32") == (
        resources / "python312" / "python.exe"
    )


def test_基础Python的env注入优先于随包候选(monkeypatch, tmp_path: Path) -> None:
    """env 仍最高优先：随包 candidate 存在也不得盖过显式注入（含首尾空白）。"""
    _simulate_packaged_layout(monkeypatch, tmp_path)
    override = tmp_path / "custom-runtime" / "python.exe"
    assert resolve_base_python(
        {RUNTIME_BASE_PYTHON_ENV: f"  {override}  "}, platform="win32"
    ) == override


def test_打包态随包Python缺失时回落当前解释器(monkeypatch, tmp_path: Path) -> None:
    """随包 candidate 只在 `is_file()` 时采用；缺失时保持原回落（网关 exe）。"""
    _simulate_packaged_layout(monkeypatch, tmp_path, with_packaged_python=False)
    assert resolve_base_python({}, platform="win32") == Path(sys.executable)


def test_无env且非打包态保持开发态回退() -> None:
    """开发仓内没有 env 注入时不串到随包候选：仍走 `.venv312`（存在才用）→ 当前解释器。"""
    repo_root = Path(runtime_paths.__file__).resolve().parents[2]
    dev_python = repo_root / ".venv312" / "Scripts" / "python.exe"
    expected = dev_python if dev_python.is_file() else Path(sys.executable)
    assert resolve_base_python({}, platform="win32") == expected
