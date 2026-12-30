"""P2 临时名唯一（本次只覆盖 5 个报告点，静态名未改）。

判定方式：`os.replace` 探针记录每次原子写的**临时源名**；同一目标 8 线程
并发时，源名必须两两不同。修复前这些落点都是 `<目标>.<pid>.tmp` 族 ⇒ 八次
同名（后到的 `write_text`／`os.replace` 当场失败）。

★ 覆盖范围：只含 installer.write_install_state、downloader._record_failure、
manager._write_runtime_state、model_paths 两函数、skills.persist_overrides
这 5 个报告点。`src/comfyui_backend/installer.py` 的 `_write_current_pointer_payload` /
`_restore_previous_pointer` 里 `<指针名>.tmp` 仍是**静态名**，
本次未改；同族其它静态临时名（以及跨进程/共享数据根）不在本件覆盖内。

真实 replace 在探针里串行化：本件只验临时命名这一层；Windows 上多线程同时
`os.replace` 到同一目标另有 WinError 5 风险（P-120 已记），属另一层，不在本件。
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from canvas.skills_service import Skills
from comfyui_backend.downloader import _record_failure
from comfyui_backend.installer import plan_install, write_install_state
from comfyui_backend.manager import ComfyUiRuntimeManager
from comfyui_backend.manifest import Bundle
from comfyui_backend.model_paths import (
    register_managed_paths,
    write_local_models_yaml,
)
from comfyui_backend.runtime_paths import resolve_runtime_paths

WRITER_COUNT = 8


class _ReplaceProbe:
    """记录每次原子写的临时源名；真实 replace 串行执行（见模块 docstring）。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._real_replace = os.replace
        self.sources: list[str] = []

    def __call__(self, source: object, destination: object) -> None:
        with self._lock:
            self.sources.append(Path(str(source)).name)
            self._real_replace(source, destination)


@pytest.fixture()
def replace_probe(monkeypatch: pytest.MonkeyPatch) -> _ReplaceProbe:
    probe = _ReplaceProbe()
    monkeypatch.setattr(os, "replace", probe)
    return probe


def _run_concurrently(action: Callable[[int], None]) -> list[BaseException]:
    barrier = threading.Barrier(WRITER_COUNT)
    errors: list[BaseException] = []

    def worker(index: int) -> None:
        try:
            barrier.wait(timeout=10)
            action(index)
        except BaseException as error:  # noqa: BLE001 —— 收集后统一断言
            errors.append(error)

    with ThreadPoolExecutor(max_workers=WRITER_COUNT) as pool:
        list(pool.map(worker, range(WRITER_COUNT)))
    return errors


def _assert_unique_temp_names(
    probe: _ReplaceProbe, errors: list[BaseException]
) -> None:
    assert len(probe.sources) == WRITER_COUNT, (
        f"只有 {len(probe.sources)} 次走到 replace（其余在写临时件就失败了）："
        f"{probe.sources!r}；错误={[type(error).__name__ for error in errors]!r}"
    )
    assert len(set(probe.sources)) == WRITER_COUNT, (
        f"临时名撞车：{sorted(probe.sources)!r}"
    )
    assert errors == [], (
        f"并发原子写抛错：{[type(error).__name__ for error in errors]!r}"
    )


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


def test_install_state_temp_name_unique_under_concurrency(
    tmp_path: Path, replace_probe: _ReplaceProbe
) -> None:
    bundle = _bundle()
    layout = plan_install(
        bundle, tmp_path / "install", platform="win32", home_dir=tmp_path / "home"
    )

    errors = _run_concurrently(
        lambda _index: write_install_state(layout, bundle, "extracting")
    )

    _assert_unique_temp_names(replace_probe, errors)
    payload = json.loads(layout.install_state.read_text(encoding="utf-8"))
    assert payload["phase"] == "extracting"
    assert not list(layout.backend_dir.glob("*.tmp"))


def test_downloader_cooldown_temp_name_unique_under_concurrency(
    tmp_path: Path, replace_probe: _ReplaceProbe
) -> None:
    cooldown = tmp_path / ".download-cooldown.json"

    errors = _run_concurrently(
        lambda index: _record_failure(cooldown, 1000.0 + index, f"reason-{index}")
    )

    _assert_unique_temp_names(replace_probe, errors)
    payload = json.loads(cooldown.read_text(encoding="utf-8"))
    assert payload["reason"] in {f"reason-{index}" for index in range(WRITER_COUNT)}
    assert not list(tmp_path.glob("*.tmp"))


def test_manager_runtime_state_temp_name_unique_under_concurrency(
    tmp_path: Path, replace_probe: _ReplaceProbe
) -> None:
    paths = resolve_runtime_paths(
        data_dir=tmp_path / "data",
        env={},
        home_dir=tmp_path / "home",
        platform="win32",
    )
    manager = ComfyUiRuntimeManager(paths, probe_impl=lambda *_args, **_kwargs: False)

    errors = _run_concurrently(
        lambda index: manager._write_runtime_state(paths, pid=1000 + index)
    )

    _assert_unique_temp_names(replace_probe, errors)
    payload = json.loads(paths.runtime_state.read_text(encoding="utf-8"))
    assert payload["pid"] in {1000 + index for index in range(WRITER_COUNT)}
    assert not list(paths.control_root.glob("*.tmp"))


def test_model_paths_json_temp_name_unique_under_concurrency(
    tmp_path: Path, replace_probe: _ReplaceProbe
) -> None:
    control_root = tmp_path / "control"
    install_root = tmp_path / "install"
    control_root.mkdir()

    errors = _run_concurrently(
        lambda _index: register_managed_paths(control_root, install_root)
    )

    _assert_unique_temp_names(replace_probe, errors)
    payload = json.loads((control_root / "model-paths.json").read_text(encoding="utf-8"))
    assert payload["schemaVersion"] == 1
    assert not list(control_root.glob("*.tmp"))


def test_local_models_yaml_temp_name_unique_under_concurrency(
    tmp_path: Path, replace_probe: _ReplaceProbe
) -> None:
    errors = _run_concurrently(
        lambda _index: write_local_models_yaml(
            tmp_path, [str(tmp_path / "ComfyUI")], []
        )
    )

    _assert_unique_temp_names(replace_probe, errors)
    assert (tmp_path / "local-models.yaml").read_text(encoding="utf-8")
    assert not list(tmp_path.glob("*.tmp"))


def test_skills_persist_overrides_temp_name_unique_under_concurrency(
    tmp_path: Path, replace_probe: _ReplaceProbe
) -> None:
    target = tmp_path / "skill-permissions.json"
    service = Skills(
        skills_dirs=[str(tmp_path / "scan")], permissions_file=str(target)
    )
    service.set_user_overrides({"demo": "allow"})

    errors = _run_concurrently(lambda _index: service.persist_overrides())

    _assert_unique_temp_names(replace_probe, errors)
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload == {"demo": "allow"}
    assert not list(tmp_path.glob("skill-permissions.json.tmp*"))
