"""`packaging_support` 的解析契约（P-394 / P-380 的修法本身也要有牙）。

只测解析层，不跑 PowerShell、不要求本机有构建输入：
- 环境变量优先，空串/纯空白按未设处理；
- 构建输入排序优先「完整 CPython＋workers」；
- 什么都没有时 skip 并点名环境变量（不是默默失败）。
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

import packaging_support


def _write_fake_python_runtime(build_input_dir: Path) -> Path:
    """造一棵「看起来完整」的 CPython 3.12 目录（只看文件面，不解码 PE）。"""
    python_runtime_dir = build_input_dir / packaging_support.PYTHON_RUNTIME_DIR_NAME
    (python_runtime_dir / "Lib" / "venv").mkdir(parents=True)
    (python_runtime_dir / "Lib" / "venv" / "__init__.py").write_text("", encoding="utf-8")
    (python_runtime_dir / "Lib" / "ensurepip").mkdir(parents=True)
    (python_runtime_dir / "Lib" / "ensurepip" / "__init__.py").write_text(
        "", encoding="utf-8"
    )
    (python_runtime_dir / packaging_support.PYTHON_EXECUTABLE_NAME).write_bytes(b"")
    return python_runtime_dir


def _clear_path_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for variable_name in (
        packaging_support.ENV_PYTHON_RUNTIME_DIR,
        packaging_support.ENV_PYTHON_RUNTIME_DIR_BUILD,
        packaging_support.ENV_BUILD_INPUT_DIR,
        packaging_support.ENV_PYTHON_EXECUTABLE,
        packaging_support.ENV_SITE_PACKAGES_DIR,
        packaging_support.ENV_SITE_PACKAGES_DIR_BUILD,
    ):
        monkeypatch.delenv(variable_name, raising=False)


def test_环境变量优先于自动发现(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_path_env(monkeypatch)
    explicit_runtime = tmp_path / "explicit-python312"
    explicit_runtime.mkdir()
    (explicit_runtime / packaging_support.PYTHON_EXECUTABLE_NAME).write_bytes(b"")
    monkeypatch.setenv(
        packaging_support.ENV_PYTHON_RUNTIME_DIR, str(explicit_runtime)
    )

    assert packaging_support.resolve_python_runtime_dir() == explicit_runtime


def test_空白环境变量按未设处理(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_path_env(monkeypatch)
    monkeypatch.setattr(
        packaging_support, "_discovered_build_input_dirs", lambda: ()
    )
    monkeypatch.setenv(packaging_support.ENV_PYTHON_RUNTIME_DIR, "   ")

    assert packaging_support.resolve_python_runtime_dir() is None


def test_构建输入排序优先完整CPython与workers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_path_env(monkeypatch)
    complete_build_input = tmp_path / "old-complete" / "build-input"
    workers_missing_build_input = tmp_path / "new-python-only" / "build-input"
    _write_fake_python_runtime(complete_build_input)
    (complete_build_input / "workers" / "site-packages").mkdir(parents=True)
    _write_fake_python_runtime(workers_missing_build_input)

    # 故意让「缺 workers」的那份更新：排序必须先看内容齐全，再看时间。
    future = time.time() + 60
    os.utime(workers_missing_build_input, (future, future))
    monkeypatch.setattr(
        packaging_support,
        "_discovered_build_input_dirs",
        lambda: (workers_missing_build_input, complete_build_input),
    )

    assert packaging_support.resolve_build_input_dir() == complete_build_input


def test_没有任何候选时返回None而不是硬编码路径(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """没有候选时必须回 `None`。

    Why 这条要单独钉：P-394/P-380 最初的坏法就是"找不到就退回某个机器的老基线"。
    多数机器上那个硬编码路径根本不存在，外层 `skip` 仍然绿——只有"无候选 ⇒ None"
    这条判据不依赖本机盘面，才能在任何机器上响。
    """
    _clear_path_env(monkeypatch)
    monkeypatch.setattr(
        packaging_support, "_discovered_build_input_dirs", lambda: ()
    )

    assert packaging_support.resolve_build_input_dir() is None


def test_候选返回值必须真实存在且来自候选集(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """有候选时返回的值必须真实存在，且不能是候选集之外的硬编码路径。"""
    _clear_path_env(monkeypatch)
    first = tmp_path / "first" / "build-input"
    second = tmp_path / "second" / "build-input"
    first.mkdir(parents=True)
    second.mkdir(parents=True)
    candidates = (first, second)
    monkeypatch.setattr(
        packaging_support, "_discovered_build_input_dirs", lambda: candidates
    )

    resolved = packaging_support.resolve_build_input_dir()
    assert resolved is not None
    assert resolved in candidates
    assert Path(resolved).exists()


def test_没有构建输入时skip并点名环境变量(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_path_env(monkeypatch)
    monkeypatch.setattr(
        packaging_support, "_discovered_build_input_dirs", lambda: ()
    )

    with pytest.raises(pytest.skip.Exception) as skip_info:
        packaging_support.require_python_runtime_dir()

    message = str(skip_info.value)
    assert packaging_support.ENV_PYTHON_RUNTIME_DIR in message
    assert "CPython 3.12" in message
