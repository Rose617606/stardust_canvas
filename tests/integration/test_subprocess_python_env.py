"""P-375：`_subprocess_python()` 的环境覆盖语义（直接单测，不起子进程）。

这一段是集成夹具的**解释器选择口**：默认跟跑 pytest 的 `sys.executable` 走，
`STARDUST_INTEGRATION_PYTHON` 可以显式覆盖。覆盖路径写错时必须当场报错，不能静默
退回默认解释器——否则用户明明指定了另一个解释器，子进程却跑在另一个环境里，
诊断成本极高（P-375 的改动原因见 `tests/integration/conftest.py` 头注）。

Why 在这里动态加载 conftest：`tests/integration` 不是包（没有 `__init__.py`），
而 pytest 对 conftest 的模块名由收集器管理；用文件路径加载可以把**这一个函数**
当普通模块测，不依赖收集顺序，也不会被别的 `conftest` 同名模块串掉。
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import sys
from pathlib import Path
from types import ModuleType

import pytest

_CONFTEST_PATH = Path(__file__).with_name("conftest.py")
_SUBPROCESS_PYTHON_ENV = "STARDUST_INTEGRATION_PYTHON"


def _load_integration_conftest() -> ModuleType:
    """按文件路径加载本目录的 conftest，避免包导入歧义。"""
    spec = importlib.util.spec_from_file_location(
        "_p375_integration_conftest_under_test", _CONFTEST_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_INTEGRATION_CONFTEST = _load_integration_conftest()


def _alternate_python_path(tmp_path: Path) -> Path:
    """找一个**真实存在、但路径不同于 `sys.executable`** 的解释器。

    Why 不直接用 `sys.executable` 当覆盖值：那样「整个忽略 env」的实现仍会返回
    同一个字符串，用例 2 会假绿。优先用仓内 `.venv` 或 PATH 上的另一个真解释器；
    找不到时再硬链接当前解释器（同一份二进制、不同路径），保证这条用例在任何
    环境都有牙。
    """
    current = Path(sys.executable).resolve()
    repo_python = Path(__file__).resolve().parents[2] / ".venv" / (
        "Scripts/python.exe" if os.name == "nt" else "bin/python"
    )
    candidates = [
        repo_python,
        *(Path(found) for found in (shutil.which("python3"), shutil.which("python")) if found),
    ]
    for candidate in candidates:
        if candidate.is_file() and candidate.resolve() != current:
            return candidate

    suffix = ".exe" if os.name == "nt" else ""
    alternate = tmp_path / f"alternate-python{suffix}"
    try:
        os.link(sys.executable, alternate)
    except OSError:
        # 极少数文件系统不支持硬链接：退回复制（本函数只校验路径存在性）。
        alternate.write_bytes(Path(sys.executable).read_bytes())
    return alternate


def test_覆盖路径不存在时抛_runtime_error_不静默回退(monkeypatch, tmp_path):
    missing = tmp_path / "missing-python.exe"
    monkeypatch.setenv(_SUBPROCESS_PYTHON_ENV, str(missing))

    with pytest.raises(RuntimeError, match="不存在"):
        _INTEGRATION_CONFTEST._subprocess_python()


def test_显式覆盖到真实存在的解释器时返回该路径(monkeypatch, tmp_path):
    alternate = _alternate_python_path(tmp_path)
    monkeypatch.setenv(_SUBPROCESS_PYTHON_ENV, str(alternate))

    assert _INTEGRATION_CONFTEST._subprocess_python() == str(alternate)
    # 防「忽略 env、直接回 sys.executable」的假绿：两条路径必须不同。
    assert Path(alternate) != Path(sys.executable)


def test_未设置覆盖时回退到当前测试解释器(monkeypatch):
    monkeypatch.delenv(_SUBPROCESS_PYTHON_ENV, raising=False)

    assert _INTEGRATION_CONFTEST._subprocess_python() == sys.executable
