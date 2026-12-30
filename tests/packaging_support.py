"""打包测试共用的机器路径解析（P-394 / P-380）。

## 为什么有这个模块

随包 CPython 3.12 与本地 TTS worker 的 site-packages 都是**构建输入**，不在仓库里，
落点由构建目录决定（见 `packaging/README.md`「随包 Python 运行时从哪拿」）。
过去三个打包测试把 `E:\\R2.3-0.1.3-20261022-fullpy\\...` 写死成默认值；那个目录
清场后，默认环境下 4+5+1 条测试必红（P-394 / P-380）。本模块把「路径从哪来」
收成一处，默认值不再指向任何具体机器的绝对路径。

## 解析顺序

1. **环境变量**（显式指定优先；空串/纯空白按未设处理，与构建脚本同口径）；
2. **仓库内约定目录**：`packaging/build-input/`、`<repo>/build-input/`、
   仓库根 `build-input/`；
3. **构建输入自动发现**：各盘根及其下一层的 `build-input`（如 `E:\\build-input`、
   `E:\\R3.1-0.3.4-20261030\\build-input`），按「完整 CPython＋workers 齐全 →
   完整 CPython → 目录更新时间」排序，取最合适的一份；
4. 都没有 → 调用方 `pytest.skip`，并点名缺什么、该设哪个环境变量。

★ 自动发现只筛「存在性」，**不代替**构建脚本的完整 CPython／3.12／版本闸：
  找到了但内容不合格时测试仍应红——不能把「能跑却失败」吞成 skip。

## 环境变量

| 变量 | 覆盖什么 |
|---|---|
| `RUNTIME_BUNDLE_TEST_PYTHON_RUNTIME_DIR` | 完整 CPython 3.12 目录（含 `python.exe`） |
| `STARDUST_PYTHON_RUNTIME_DIR` | 同上（构建脚本同款变量，测试也接受） |
| `LOCK_GATE_PYTHON_EXE` | 发版锁闸用的 3.12 解释器 |
| `STARDUST_TTS_WORKER_TEST_SITE_PACKAGES` | worker 依赖源（3.12 site-packages） |
| `STARDUST_TTS_WORKER_SITE_PACKAGES` | 同上（构建脚本同款变量） |
| `STARDUST_BUILD_INPUT_DIR` | 构建输入根（其下找 `python312/` 与 worker 目录） |
"""

from __future__ import annotations

import functools
import os
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PROJECT_ROOT.parent

BUILD_INPUT_DIR_NAME = "build-input"
PYTHON_RUNTIME_DIR_NAME = "python312"
WORKERS_DIR_NAME = "workers"
SITE_PACKAGES_DIR_NAME = "site-packages"
PYTHON_EXECUTABLE_NAME = "python.exe"
VENV_DIR_NAME = ".venv312"
VENV_SCRIPTS_DIR_NAME = "Scripts"
VENV_LIB_DIR_NAME = "Lib"

ENV_PYTHON_RUNTIME_DIR = "RUNTIME_BUNDLE_TEST_PYTHON_RUNTIME_DIR"
ENV_PYTHON_RUNTIME_DIR_BUILD = "STARDUST_PYTHON_RUNTIME_DIR"
ENV_PYTHON_EXECUTABLE = "LOCK_GATE_PYTHON_EXE"
ENV_SITE_PACKAGES_DIR = "STARDUST_TTS_WORKER_TEST_SITE_PACKAGES"
ENV_SITE_PACKAGES_DIR_BUILD = "STARDUST_TTS_WORKER_SITE_PACKAGES"
ENV_BUILD_INPUT_DIR = "STARDUST_BUILD_INPUT_DIR"

# 完整 CPython 的两个承重模块（与 build_desktop.ps1 / build_backend.ps1 的 P-160 闸同口径）。
_COMPLETE_CPYTHON_MARKERS = (
    Path("Lib") / "venv" / "__init__.py",
    Path("Lib") / "ensurepip" / "__init__.py",
)


def _read_env_path(variable_name: str) -> Path | None:
    """读环境变量里的路径。

    Why 去空白与引号：构建脚本（build_local_worker.ps1）对同名变量就是这么清洗的，
    两边口径不一致会让「同一个变量、构建能用、测试不能用」。
    """
    raw_value = os.environ.get(variable_name)
    if raw_value is None:
        return None
    cleaned = raw_value.strip().strip('"').strip("'")
    return Path(cleaned) if cleaned else None


def _looks_like_complete_cpython(runtime_dir: Path) -> bool:
    if not (runtime_dir / PYTHON_EXECUTABLE_NAME).is_file():
        return False
    return all((runtime_dir / marker).is_file() for marker in _COMPLETE_CPYTHON_MARKERS)


def _find_python_runtime_dir(build_input_dir: Path) -> Path | None:
    """在构建输入根下找 CPython 目录：优先 `python312/`，其次 `python312*`。"""
    exact = build_input_dir / PYTHON_RUNTIME_DIR_NAME
    if (exact / PYTHON_EXECUTABLE_NAME).is_file():
        return exact
    try:
        children = sorted(build_input_dir.iterdir())
    except OSError:
        return None
    for child in children:
        if (
            child.is_dir()
            and child.name.startswith(PYTHON_RUNTIME_DIR_NAME)
            and (child / PYTHON_EXECUTABLE_NAME).is_file()
        ):
            return child
    return None


def _repository_build_input_candidates() -> list[Path]:
    return [
        PROJECT_ROOT / "packaging" / BUILD_INPUT_DIR_NAME,
        PROJECT_ROOT / BUILD_INPUT_DIR_NAME,
        REPO_ROOT / BUILD_INPUT_DIR_NAME,
    ]


_WINDOWS_DRIVE_REMOVABLE = 2
_WINDOWS_DRIVE_FIXED = 3


def _is_scannable_drive_root(drive_root: Path) -> bool:
    """只扫本地固定盘/可移动盘。

    Why 跳过网络盘与光驱：断开的映射盘会让 `iterdir()` 卡到 SMB 超时，测试套件
    不该被这种环境状态拖住；构建输入放在网络盘时用 `STARDUST_BUILD_INPUT_DIR` 显式指定。
    """
    if os.name != "nt":
        return True
    try:
        import ctypes

        drive_type = ctypes.windll.kernel32.GetDriveTypeW(str(drive_root))
    except (AttributeError, OSError):
        # 取不到类型时按可扫处理：宁可多扫一次，也不要静默漏掉构建输入。
        return True
    return drive_type in (_WINDOWS_DRIVE_FIXED, _WINDOWS_DRIVE_REMOVABLE)


def _drive_roots() -> list[Path]:
    """列出本机盘根。优先 `os.listdrives()`（3.12+），否则退回 A–Z 探测。"""
    list_drives = getattr(os, "listdrives", None)
    if callable(list_drives):
        try:
            candidates = [Path(drive) for drive in list_drives()]
        except OSError:
            return []
    else:
        candidates = []
        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            root = Path(f"{letter}:\\")
            if root.is_dir():
                candidates.append(root)
    return [root for root in candidates if _is_scannable_drive_root(root)]


@functools.lru_cache(maxsize=1)
def _discovered_build_input_dirs() -> tuple[Path, ...]:
    """仓库约定目录 ＋ 各盘根/下一层的 `build-input`（结果缓存，一次会话只扫一遍）。

    Why 只扫下一层：构建输入约定是 `<发布目录>\\build-input`（如
    `E:\\R3.1-0.3.4-20261030\\build-input`）或盘根 `E:\\build-input`；再深就属于
    「全盘搜索」，测试不该有那种代价。
    """
    discovered: list[Path] = []
    for candidate in _repository_build_input_candidates():
        if candidate.is_dir():
            discovered.append(candidate)
    for drive_root in _drive_roots():
        direct = drive_root / BUILD_INPUT_DIR_NAME
        if direct.is_dir():
            discovered.append(direct)
        try:
            children = sorted(drive_root.iterdir())
        except OSError:
            continue
        for child in children:
            if not child.is_dir() or child.name == BUILD_INPUT_DIR_NAME:
                continue
            nested = child / BUILD_INPUT_DIR_NAME
            if nested.is_dir():
                discovered.append(nested)

    unique: list[Path] = []
    seen: set[str] = set()
    for path in discovered:
        key = str(path).casefold()
        if key in seen:
            continue
        seen.add(key)
        unique.append(path)
    return tuple(unique)


def _build_input_rank(build_input_dir: Path) -> tuple[int, int, float, str]:
    """排序键：完整 CPython＋workers 齐全 > 仅完整 CPython > 更新时间。

    Why 先看内容齐全再看时间：老发布目录可能因为复制晚而 mtime 更新，
    但它缺 workers 时不能抢过内容齐全的那份。
    """
    python_runtime_dir = _find_python_runtime_dir(build_input_dir)
    has_complete_python = (
        python_runtime_dir is not None
        and _looks_like_complete_cpython(python_runtime_dir)
    )
    has_worker_dependencies = (
        build_input_dir / WORKERS_DIR_NAME / SITE_PACKAGES_DIR_NAME
    ).is_dir()
    try:
        modified_time = build_input_dir.stat().st_mtime
    except OSError:
        modified_time = 0.0
    return (
        1 if has_complete_python and has_worker_dependencies else 0,
        1 if has_complete_python else 0,
        modified_time,
        str(build_input_dir),
    )


def resolve_build_input_dir() -> Path | None:
    env_build_input = _read_env_path(ENV_BUILD_INPUT_DIR)
    if env_build_input is not None and env_build_input.is_dir():
        return env_build_input
    candidates = [path for path in _discovered_build_input_dirs() if path.is_dir()]
    if not candidates:
        return None
    candidates.sort(key=_build_input_rank, reverse=True)
    return candidates[0]


def resolve_python_runtime_dir() -> Path | None:
    """完整 CPython 3.12 运行时目录：env → 构建输入发现。"""
    for variable_name in (ENV_PYTHON_RUNTIME_DIR, ENV_PYTHON_RUNTIME_DIR_BUILD):
        env_runtime_dir = _read_env_path(variable_name)
        if env_runtime_dir is not None:
            return env_runtime_dir
    build_input_dir = resolve_build_input_dir()
    if build_input_dir is not None:
        return _find_python_runtime_dir(build_input_dir)
    return None


def resolve_python_executable() -> Path | None:
    """发版锁闸的解释器：env → 完整运行时 → 仓库 `.venv312`。"""
    env_python_exe = _read_env_path(ENV_PYTHON_EXECUTABLE)
    if env_python_exe is not None:
        return env_python_exe
    python_runtime_dir = resolve_python_runtime_dir()
    if python_runtime_dir is not None:
        return python_runtime_dir / PYTHON_EXECUTABLE_NAME
    venv_python_exe = (
        PROJECT_ROOT / VENV_DIR_NAME / VENV_SCRIPTS_DIR_NAME / PYTHON_EXECUTABLE_NAME
    )
    return venv_python_exe if venv_python_exe.is_file() else None


def resolve_site_packages_dir() -> Path | None:
    """worker 的 3.12 依赖源：env → 构建输入里 worker 目录下的 venv312 → 仓库 `.venv312`。"""
    for variable_name in (ENV_SITE_PACKAGES_DIR, ENV_SITE_PACKAGES_DIR_BUILD):
        env_site_packages = _read_env_path(variable_name)
        if env_site_packages is not None:
            return env_site_packages
    build_input_dir = resolve_build_input_dir()
    if build_input_dir is not None:
        candidates = (
            build_input_dir / WORKERS_DIR_NAME / SITE_PACKAGES_DIR_NAME,
            build_input_dir / VENV_DIR_NAME / VENV_LIB_DIR_NAME / SITE_PACKAGES_DIR_NAME,
        )
        for candidate in candidates:
            if candidate.is_dir():
                return candidate
    venv_site_packages = (
        PROJECT_ROOT
        / VENV_DIR_NAME
        / VENV_LIB_DIR_NAME
        / SITE_PACKAGES_DIR_NAME
    )
    return venv_site_packages if venv_site_packages.is_dir() else None


def _searched_build_inputs() -> str:
    locations = [str(path) for path in _discovered_build_input_dirs()]
    return "、".join(locations) if locations else "（未发现任何 build-input）"


def _resolved_note(candidate: Path | None) -> str:
    return f"解析结果：{candidate}；" if candidate is not None else ""


def require_python_runtime_dir() -> Path:
    """取完整 CPython 3.12 目录；本机没有构建输入时 skip 并点名变量。"""
    candidate = resolve_python_runtime_dir()
    if candidate is None or not (candidate / PYTHON_EXECUTABLE_NAME).is_file():
        pytest.skip(
            "本机没有可用的完整 CPython 3.12 运行时（需要含 python.exe 的目录，"
            "构建脚本还会再验 venv/ensurepip）。"
            f"{_resolved_note(candidate)}"
            f"可用环境变量 {ENV_PYTHON_RUNTIME_DIR} / {ENV_PYTHON_RUNTIME_DIR_BUILD} / "
            f"{ENV_BUILD_INPUT_DIR} 指定；已查构建输入：{_searched_build_inputs()}"
        )
    return candidate


def require_python_executable() -> Path:
    """取发版锁闸用的 3.12 解释器；本机没有时 skip 并点名变量。"""
    candidate = resolve_python_executable()
    if candidate is None or not candidate.is_file():
        pytest.skip(
            "本机没有可用的 CPython 3.12 解释器。"
            f"{_resolved_note(candidate)}"
            f"可用环境变量 {ENV_PYTHON_EXECUTABLE} / {ENV_PYTHON_RUNTIME_DIR} / "
            f"{ENV_BUILD_INPUT_DIR} 指定；已查构建输入：{_searched_build_inputs()}"
        )
    return candidate


def require_site_packages_dir() -> Path:
    """取 worker 的 3.12 依赖源；本机没有时 skip 并点名变量。"""
    candidate = resolve_site_packages_dir()
    if candidate is None or not candidate.is_dir():
        pytest.skip(
            "本机没有可用的 3.12 依赖源目录（site-packages）。"
            f"{_resolved_note(candidate)}"
            f"可用环境变量 {ENV_SITE_PACKAGES_DIR} / {ENV_SITE_PACKAGES_DIR_BUILD} / "
            f"{ENV_BUILD_INPUT_DIR} 指定；已查构建输入：{_searched_build_inputs()}"
        )
    return candidate
