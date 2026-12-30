"""运行时路径解析（运行时管家）。

## 这一件回答什么

「安装根在哪、控制面在哪、清单与基础 Python 从哪来、Windows venv 的 home 是谁。」
只做**纯解析**：不建目录、不探测设备、不读清单内容、不启动进程。

## 契约（测试线定；实现按这个形状对齐）

```python
resolve_runtime_paths(data_dir, *, env, home_dir, platform) -> RuntimePaths
RuntimePaths.install_root / control_root / runtime_state /
             manifest_path / base_python / venv_home
```

- 安装根 = `<data_dir>/comfyui`；`data_dir` 缺省时取 `env["STARDUST_DATA_DIR"]`。
- 控制面 = `<install_root>/control`。
- 运行态 = `<control_root>/runtime-state.json`。
- 清单 = `env["STARDUST_COMFYUI_MANIFEST"]`，否则 `<install_root>/backend-bundle.json`。
- 基础 Python = `env["STARDUST_COMFYUI_BASE_PYTHON"]`，否则开发态
  仓库根 `.venv312`（存在才用）；打包态用随包
  `<resources>/python312/python.exe`（存在才用）；最后回落**当前解释器**。
  ★ 开发态不探测随包候选、打包态不探测 `.venv312`——两条优先级互不串味。
- `venv_home` = `<home>/.stardust-c`（Windows 布局；`installer.plan_install`
  要的是它的父目录，别把这一层搞反）。

★ 解析阶段**不校验文件是否存在**：清单/解释器是「候选路径」，缺失由 manager
在动作时给稳定 code（`manifest-missing` / `python-missing`）。只有 `data_dir`
缺失/相对路径会在这里直接拒绝（`data-dir-missing` / `data-dir-not-absolute`）。
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from .constants import (
    COMFYUI_RUNTIME_DIRNAME,
    STARDUST_DATA_DIR_ENV,
    MANIFEST_FILENAME,
    RUNTIME_BASE_PYTHON_ENV,
    RUNTIME_CONTROL_SUBDIR,
    RUNTIME_CURATED_NODES_ENV,
    RUNTIME_MANIFEST_ENV,
    RUNTIME_STATE_FILENAME,
    WINDOWS_VENV_ROOT_DIRNAME,
)

DATA_DIR_MISSING_CODE: Final = "data-dir-missing"
DATA_DIR_NOT_ABSOLUTE_CODE: Final = "data-dir-not-absolute"
MANIFEST_MISSING_CODE: Final = "manifest-missing"
PYTHON_MISSING_CODE: Final = "python-missing"

# 开发态基础 Python 的相对位置（3.12：ComfyUI wheels 的 ABI 目标）。
_DEV_VENV_DIRNAME: Final = ".venv312"
_WINDOWS_PYTHON_RELATIVE: Final = Path("Scripts") / "python.exe"
_POSIX_PYTHON_RELATIVE: Final = Path("bin") / "python"
# 打包态随包 CPython 的固定落点（`build_desktop.ps1` 复制到 `<resources>/python312`）。
_PACKAGED_PYTHON_DIRNAME: Final = "python312"
_PACKAGED_PYTHON_EXE_NAME: Final = "python.exe"
_USERPROFILE_ENV: Final = "USERPROFILE"


class RuntimePathError(Exception):
    """路径解析失败；`code` 是稳定判据，路由层不按 HTTP 码猜。"""

    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        self.message = message or code
        super().__init__(self.message)


@dataclass(frozen=True)
class RuntimePaths:
    """一次解析的全部落点（字段即测试线钉住的公共面）。"""

    install_root: Path
    control_root: Path
    runtime_state: Path
    manifest_path: Path
    curated_nodes_dir: Path
    base_python: Path
    venv_home: Path


def _env_value(environ: Mapping[str, str], name: str) -> str | None:
    """trim 后非空才算设了；空串与纯空白按「没设」处理（防御外部注入）。"""
    value = environ.get(name)
    if value is None:
        return None
    trimmed = value.strip()
    return trimmed or None


def _environment(env: Mapping[str, str] | None) -> Mapping[str, str]:
    """`env=None` 才读进程环境；显式 `{}` 表示「这次不带任何 env 覆盖」。"""
    return os.environ if env is None else env


def _repository_root() -> Path | None:
    """开发态仓库根；打包态返回 `None`。

    Why 用 `__file__` 回溯：`src/comfyui_backend/runtime_paths.py` → parents[2]
    就是仓库根。打包后路径在临时解包目录，回溯出的目录缺
    `packaging/` 或 `src/` ⇒ 视为非开发态。
    """
    candidate = Path(__file__).resolve().parents[2]
    if (candidate / "packaging").is_dir() and (candidate / "src").is_dir():
        return candidate
    return None


def resolve_data_root(environ: Mapping[str, str] | None = None) -> Path:
    """`$STARDUST_DATA_DIR` → 绝对路径；缺失/空值/相对路径都是稳定拒绝。"""
    raw = _env_value(_environment(environ), STARDUST_DATA_DIR_ENV)
    if raw is None:
        raise RuntimePathError(
            DATA_DIR_MISSING_CODE,
            f"缺少 {STARDUST_DATA_DIR_ENV}：无法确定运行时安装根（桌面壳启动时会注入）",
        )
    return _absolute_data_dir(raw)


def _absolute_data_dir(raw: str | Path) -> Path:
    root = Path(raw).expanduser()
    if not root.is_absolute():
        raise RuntimePathError(
            DATA_DIR_NOT_ABSOLUTE_CODE,
            f"{STARDUST_DATA_DIR_ENV} 必须是绝对路径：{raw}",
        )
    return Path(os.path.abspath(str(root)))


def resolve_manifest_path(
    install_root: str | Path,
    environ: Mapping[str, str] | None = None,
) -> Path:
    """清单候选：env 注入优先，否则安装根下的 `backend-bundle.json`。"""
    override = _env_value(_environment(environ), RUNTIME_MANIFEST_ENV)
    if override is not None:
        return Path(override).expanduser()
    return Path(install_root) / MANIFEST_FILENAME


def _packaged_base_python(*, platform: str) -> Path | None:
    """打包态随包解释器候选：`<resources>/python312/python.exe`。

    Why 从 `sys.executable` 反推：打包后网关位于
    `<resources>/backend/canvas-gateway.exe`，向上两级就是 `<resources>`。
    只有文件存在才采用——打包态 `sys.executable` 是 Nuitka 网关 exe，不是
    可建 venv 的 `python.exe`。开发态不会走到这里（由 `_repository_root` 分流）。
    """
    if platform != "win32":
        return None
    candidate = (
        Path(sys.executable).resolve().parent.parent
        / _PACKAGED_PYTHON_DIRNAME
        / _PACKAGED_PYTHON_EXE_NAME
    )
    return candidate if candidate.is_file() else None


def resolve_base_python(
    environ: Mapping[str, str] | None = None,
    *,
    platform: str = sys.platform,
) -> Path:
    """基础解释器候选：env 注入 → 开发态 `.venv312`／打包态随包 CPython → 当前解释器。

    Why 回落 `sys.executable`：开发态它就是运行本模块的解释器。打包态由桌面壳
    注入 `STARDUST_COMFYUI_BASE_PYTHON`（指向随包 python.exe）——那份缺失时 manager
    会回 `python-missing` 并点名路径。只有「裸起网关且随包 Python 缺失」才会落到
    网关 exe；保持原有回落，不在这里新增第二种拒绝形状。
    """
    override = _env_value(_environment(environ), RUNTIME_BASE_PYTHON_ENV)
    if override is not None:
        return Path(override).expanduser()

    root = _repository_root()
    if root is not None:
        relative = (
            _WINDOWS_PYTHON_RELATIVE
            if platform == "win32"
            else _POSIX_PYTHON_RELATIVE
        )
        candidate = root / _DEV_VENV_DIRNAME / relative
        if candidate.is_file():
            return candidate
    else:
        packaged = _packaged_base_python(platform=platform)
        if packaged is not None:
            return packaged
    return Path(sys.executable)


def resolve_venv_home(
    environ: Mapping[str, str] | None = None,
    *,
    platform: str = sys.platform,
    home_dir: str | Path | None = None,
) -> Path:
    """Windows venv 的 home（`.stardust-c` 根）：显式入参 → `%USERPROFILE%` → `Path.home()`。"""
    if home_dir is not None:
        base = Path(home_dir).expanduser()
    else:
        environment = _environment(environ)
        profile = (
            _env_value(environment, _USERPROFILE_ENV)
            if platform == "win32"
            else None
        )
        base = Path(profile).expanduser() if profile is not None else Path.home()
    return base / WINDOWS_VENV_ROOT_DIRNAME


def resolve_runtime_paths(
    data_dir: str | Path | None = None,
    *,
    env: Mapping[str, str] | None = None,
    home_dir: str | Path | None = None,
    platform: str = sys.platform,
) -> RuntimePaths:
    """一次解析全部落点；只有 `data_dir` 缺失/相对会直接抛。"""
    environment = _environment(env)
    if data_dir is None:
        raw = _env_value(environment, STARDUST_DATA_DIR_ENV)
        if raw is None:
            raise RuntimePathError(
                DATA_DIR_MISSING_CODE,
                f"缺少 {STARDUST_DATA_DIR_ENV}：无法确定运行时安装根（桌面壳启动时会注入）",
            )
        install_data_dir = _absolute_data_dir(raw)
    else:
        install_data_dir = _absolute_data_dir(data_dir)

    install_root = install_data_dir / COMFYUI_RUNTIME_DIRNAME
    control_root = install_root / RUNTIME_CONTROL_SUBDIR
    manifest_path = resolve_manifest_path(install_root, environment)
    curated_override = _env_value(environment, RUNTIME_CURATED_NODES_ENV)
    curated_nodes_dir = (
        Path(curated_override).expanduser()
        if curated_override is not None
        else manifest_path.parent / "custom_nodes"
    )
    return RuntimePaths(
        install_root=install_root,
        control_root=control_root,
        runtime_state=control_root / RUNTIME_STATE_FILENAME,
        manifest_path=manifest_path,
        curated_nodes_dir=curated_nodes_dir,
        base_python=resolve_base_python(environment, platform=platform),
        venv_home=resolve_venv_home(
            environment, platform=platform, home_dir=home_dir
        ),
    )


__all__ = [
    "DATA_DIR_MISSING_CODE",
    "DATA_DIR_NOT_ABSOLUTE_CODE",
    "MANIFEST_MISSING_CODE",
    "PYTHON_MISSING_CODE",
    "RuntimePathError",
    "RuntimePaths",
    "resolve_base_python",
    "resolve_data_root",
    "resolve_manifest_path",
    "resolve_runtime_paths",
    "resolve_venv_home",
]
