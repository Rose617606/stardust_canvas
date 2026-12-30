"""`ComfyUiRuntimeManager` 的状态机/幂等/恢复（契约见正文各节）。

**红测骨架**：产品 `comfyui_backend/manager.py` 未落地；本文件先钉公共面，产品接线后转绿。

测试侧契约（避免真下载/真启动）：
- 构造器收 `paths` 与可选 `install_impl` / `start_impl` / `stop_impl` / `probe_impl`；
- 三个动作返回 `operationId`，后台线程跑注入实现；
- 同一时刻最多一个 operation；重复 install/start/stop 返回同一 id；
- `.ready`＋`current.json` 判安装；`runtime-state.json`＋probe 判 running。

这里只测公共状态，不测内部线程实现；真实下载/venv 在 file fixture 那件用极小包验。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import threading
from pathlib import Path

import pytest

from comfyui_backend import manager as manager_module
from comfyui_backend import model_dirs as model_dirs_module
from comfyui_backend.constants import (
    BACKEND_SUBDIR,
    COMFYUI_BASE_URL_ENV,
    CURRENT_POINTER_FILENAME,
    INSTALL_STATE_FILENAME,
    MANAGED_BACKEND_LISTEN_HOST,
    MANAGED_LAUNCH_FLAGS,
    READY_MARKER_FILENAME,
    RUNTIME_SCHEMA_VERSION,
    RUNTIME_STATE_FILENAME,
    USERDATA_SUBDIR,
)
from comfyui_backend.downloader import DownloadError, DownloadResult
from comfyui_backend.installer import InstallError
from comfyui_backend.launcher import (
    ReadyResult,
    StartResult,
    StopResult,
    build_launch_plan,
)
from comfyui_backend.manifest import Bundle
from comfyui_backend.manager import (
    MODEL_PATHS_CONFIG_FAILED_CODE,
    RUNTIME_STATES,
    ComfyUiRuntimeManager,
    is_operation_id,
)
from comfyui_backend.model_dirs import add_registered_directory
from comfyui_backend.runtime_paths import resolve_runtime_paths


@pytest.fixture(autouse=True)
def _isolate_comfyui_base_url_env():
    """每条用例前后快照/恢复 `COMFYUI_BASE_URL`（测试隔离，非产品行为）。

    Why 必须显式快照：manager 直接写 `os.environ`（`_apply_base_url_env`），
    `monkeypatch` 撤不回它。`status()` 的「采纳已在运行实例」会把 env 填成
    `18188`，而对 `owned=false` 实例 stop 返回 already-stopped、不触发恢复——
    同进程后续 engines 用例按 env 解析基址，会被污染成 `18188`
    （定向集合 3F 的根因；产品语义自洽，缺口只在测试隔离）。
    """
    previous = os.environ.get(COMFYUI_BASE_URL_ENV)
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop(COMFYUI_BASE_URL_ENV, None)
        else:
            os.environ[COMFYUI_BASE_URL_ENV] = previous


def _paths(tmp_path: Path):
    return resolve_runtime_paths(
        data_dir=tmp_path / "data",
        env={},
        home_dir=tmp_path / "home",
        platform="win32",
    )


def _manager(tmp_path: Path, **kwargs):
    return ComfyUiRuntimeManager(_paths(tmp_path), **kwargs)


def _seed_installed(paths) -> Path:
    """造「已安装」现场：backend/<id>/.ready ＋ backend/current.json（现有 installer 口径）。"""
    version_dir = paths.install_root / BACKEND_SUBDIR / "b-fixture"
    version_dir.mkdir(parents=True, exist_ok=True)
    (version_dir / READY_MARKER_FILENAME).write_text("1\n", encoding="utf-8")
    (version_dir / "ComfyUI").mkdir(parents=True, exist_ok=True)
    (version_dir / "ComfyUI" / "main.py").write_text("print('comfy')\n", encoding="utf-8")
    paths.control_root.mkdir(parents=True, exist_ok=True)
    pointer = paths.install_root / BACKEND_SUBDIR / CURRENT_POINTER_FILENAME
    pointer.write_text(
        json.dumps(
            {
                "version": "0.1.11",
                "target": "win32-x64-nvidia-cuda12",
                "buildId": "fixture",
                "directory": version_dir.name,
            }
        ),
        encoding="utf-8",
    )
    return version_dir


def test_托管启动参数独占listen且只许回环() -> None:
    """删 `--listen` 独占或改监听 host 必须红（契约 1.C）。"""
    assert "--listen" in MANAGED_LAUNCH_FLAGS
    assert MANAGED_BACKEND_LISTEN_HOST == "127.0.0.1"


def test_状态常量恰为七态() -> None:
    assert set(RUNTIME_STATES) == {
        "not-installed",
        "installing",
        "installed",
        "starting",
        "running",
        "stopping",
        "failed",
    }


def test_未安装时status形状稳定(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    status = manager.status()
    assert status["schemaVersion"] == RUNTIME_SCHEMA_VERSION
    assert status["state"] == "not-installed"
    assert status["installed"] is False
    assert status["operation"] is None
    assert status["error"] is None
    assert set(status) >= {
        "schemaVersion",
        "state",
        "installed",
        "operation",
        "paths",
        "process",
        "health",
        "generation",
        "error",
        "updatedAt",
    }
    assert status["process"]["running"] is False
    assert status["process"]["owned"] is False


def test_安装中重复install返回同一operationId(tmp_path: Path) -> None:
    release = threading.Event()

    def _install() -> None:
        release.wait(5)

    manager = _manager(tmp_path, install_impl=_install)
    first = manager.install()
    second = manager.install()
    assert first == second
    assert manager.status()["state"] == "installing"
    assert manager.status()["operation"]["phase"] == "installing"
    release.set()
    manager.shutdown()


def test_ready与current指针判安装(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    _seed_installed(paths)

    manager = _manager(tmp_path, probe_impl=lambda *_args, **_kwargs: False)
    status = manager.status()
    assert status["installed"] is True
    assert status["state"] in {"installed", "starting", "running"}


def test_ready在但指针缺失时manager判未安装(tmp_path: Path) -> None:
    """P-259：`.ready` 在、`current.json` 缺失 ⇒ 与 installer 同判未装好。"""
    paths = _paths(tmp_path)
    version_dir = _seed_installed(paths)
    (paths.install_root / BACKEND_SUBDIR / CURRENT_POINTER_FILENAME).unlink()

    manager = _manager(tmp_path, probe_impl=lambda *_args, **_kwargs: False)
    status = manager.status()

    assert (version_dir / READY_MARKER_FILENAME).is_file()
    assert status["installed"] is False
    assert status["state"] == "not-installed"


def test_runtime_state与探测判running且保留owned(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    _seed_installed(paths)
    (paths.control_root / RUNTIME_STATE_FILENAME).write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "pid": 4242,
                "baseUrl": "http://127.0.0.1:18188",
                "owned": False,
            }
        ),
        encoding="utf-8",
    )

    manager = _manager(tmp_path, probe_impl=lambda *_args, **_kwargs: True)
    status = manager.status()
    assert status["state"] == "running"
    assert status["process"] == {
        "pid": 4242,
        "baseUrl": "http://127.0.0.1:18188",
        "running": True,
        "owned": False,
        "recovered": True,
        "external": False,
    }
    # 非自有实例可采纳，但 stop 不得声称已停一个别人的进程；状态仍是 running。
    assert manager.stop() == "already-stopped"
    assert manager.status()["state"] == "running"
    assert manager.status()["process"]["owned"] is False


# ---------- P-221 H1：安装进度口径（阶段＋字节） ----------
#
# 契约（e1 验收口径）：
# 1. 下载中 `phase=downloading`，`progress`＝`.part` 字节 / 清单 size；
# 2. 下载器把 `.part` rename 成终态后，`progress` **保留最后已知值**（且不低于
#    阶段下限），不得回落 0.0；`phase` 必须离开 `downloading`；
# 3. 任一阶段失败保留最后已知进度（不回填 0），`phase=failed`＋错误码可见；
# 4. 归档已存在（无 `.part`）时整段安装不得恒 0.0；
# 5. 重试不清空：新 operation 越下载点后进度必须 > 0。
#
# 出网字段名/类型不变（`operation` 仍是那七格）；本组用假下载/假安装卡住时序，
# 不真下 3GB、不真建 venv。

DOWNLOADING_PHASE = "downloading"
FAILED_PHASE = "failed"
READY_PHASE = "ready"
# 下载完成后的任一阶段即可（任务书给的三选一）；`installing` 也是下载前初始值，
# 因此另用「不等于 downloading」把「停在下载」钉死。
POST_DOWNLOAD_PHASES = frozenset({"extracting", "creating-venv", "installing"})
OPERATION_WIRE_FIELDS = frozenset(
    {
        "operationId",
        "kind",
        "bundle",
        "phase",
        "progress",
        "startedAt",
        "finishedAt",
    }
)
FAKE_ARCHIVE_FILENAME = "tiny-backend.tar.gz"
# 下载器的续传分片后缀（`downloader.download_bundle` 内联拼出，无独立常量）。
PART_SUFFIX = ".part"
# 假归档载荷：只要够切成两个非空半段，让 `.part` 比例可观察即可。
_FAKE_ARCHIVE_PAYLOAD = b"p221-progress-fixture" * 256


def _fake_bundle(payload: bytes = _FAKE_ARCHIVE_PAYLOAD) -> Bundle:
    """构造清单形状的极小 Bundle；不落真实 tar（假安装不读归档）。"""
    return Bundle(
        target="win32-x64-nvidia-cuda12",
        version="0.0.1",
        build_id="p221-progress",
        file=FAKE_ARCHIVE_FILENAME,
        sha256=hashlib.sha256(payload).hexdigest(),
        size_bytes=len(payload),
        installed_bytes=1,
        urls={"domestic": "https://example.invalid/tiny-backend.tar.gz"},
        launch_args=(),
        runtime="cuda12",
    )


class _ScriptedDownload:
    """按下载器语义驱动 `.part` → 终态归档，供进度用例控制时序。

    Why 不用真 `download_bundle`：真链对本机极小包是毫秒级，轮询抓不到
    「下载中」那一帧。本假件只保留两条被消费的语义——先写 `.part`、完成后
    `os.replace` 成终态并返回 `DownloadResult`；校验/续传归 `test_downloader.py`。
    """

    def __init__(
        self,
        bundle: Bundle,
        payload: bytes,
        *,
        already_present: bool = False,
        error_after_part: Exception | None = None,
    ) -> None:
        self._bundle = bundle
        self._payload = payload
        self._already_present = already_present
        self._error_after_part = error_after_part
        self.part_ready = threading.Event()
        self.completed = threading.Event()
        self.release = threading.Event()
        self.calls = 0

    def __call__(
        self, bundle: Bundle, download_dir: Path, *, url: str | None = None
    ) -> DownloadResult:
        self.calls += 1
        root = Path(download_dir)
        root.mkdir(parents=True, exist_ok=True)
        final_path = root / bundle.file
        if self._already_present:
            final_path.write_bytes(self._payload)
            self.completed.set()
            return DownloadResult(
                final_path, resumed_from=0, attempts=0, already_present=True
            )

        part_path = root / f"{bundle.file}{PART_SUFFIX}"
        half = len(self._payload) // 2
        part_path.write_bytes(self._payload[:half])
        self.part_ready.set()
        if not self.release.wait(10):
            raise AssertionError("测试未释放下载闸")
        if self._error_after_part is not None:
            raise self._error_after_part
        with part_path.open("ab") as handle:
            handle.write(self._payload[half:])
        os.replace(part_path, final_path)
        self.completed.set()
        return DownloadResult(final_path, resumed_from=0, attempts=1)


class _GatedInstall:
    """卡住/立即失败的安装实现（替换 `manager.install_bundle` 模块符号）。"""

    def __init__(self, error: Exception | None = None) -> None:
        self.started = threading.Event()
        self.release = threading.Event()
        self._error = error
        self.calls = 0

    def __call__(self, *_args: object, **_kwargs: object) -> Path:
        self.calls += 1
        self.started.set()
        if not self.release.wait(10):
            raise AssertionError("测试未释放安装闸")
        if self._error is not None:
            raise self._error
        return Path("fake-version-dir")


def test_下载完成后进度不回落到0且phase离开downloading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """下载 rename 后进入解压/venv：progress ≥ 下载中最后一帧，phase 不再 downloading。"""
    payload = _FAKE_ARCHIVE_PAYLOAD
    bundle = _fake_bundle(payload)
    download = _ScriptedDownload(bundle, payload)
    install = _GatedInstall()
    monkeypatch.setattr(manager_module, "install_bundle", install)
    manager = _manager(tmp_path, manifest_override=bundle, download_impl=download)

    operation_id = manager.install()
    assert download.part_ready.wait(5), "假下载未走到半量分片"
    during = manager.status()["operation"]
    assert during is not None
    assert during["operationId"] == operation_id
    assert during["phase"] == DOWNLOADING_PHASE
    assert 0.0 < during["progress"] < 1.0

    download.release.set()
    assert install.started.wait(5), "安装阶段未开始（下载未完成或未进入后续阶段）"
    after = manager.status()["operation"]
    assert set(after) == OPERATION_WIRE_FIELDS
    assert isinstance(after["phase"], str)
    assert isinstance(after["progress"], float)
    assert after["phase"] in POST_DOWNLOAD_PHASES
    assert after["phase"] != DOWNLOADING_PHASE
    assert after["progress"] >= during["progress"]
    assert after["progress"] > 0.0

    install.release.set()
    finished = manager.wait(5)["operation"]
    assert finished["phase"] == READY_PHASE
    assert finished["progress"] == 1.0
    manager.shutdown()


def test_下载后安装失败保留最后进度且phase与错误码可见(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """解压/venv 失败不得把进度回填成 0.0（否则用户以为没开始）。"""
    payload = _FAKE_ARCHIVE_PAYLOAD
    bundle = _fake_bundle(payload)
    download = _ScriptedDownload(bundle, payload)
    download.release.set()
    install = _GatedInstall(
        error=InstallError("venv-create-failed", "假 venv 创建失败")
    )
    install.release.set()
    monkeypatch.setattr(manager_module, "install_bundle", install)
    manager = _manager(tmp_path, manifest_override=bundle, download_impl=download)

    manager.install()
    snapshot = manager.wait(5)
    operation = snapshot["operation"]
    assert snapshot["state"] == "failed"
    assert operation["phase"] == FAILED_PHASE
    assert operation["progress"] > 0.0
    assert operation["finishedAt"] is not None
    assert snapshot["error"]["code"] == "venv-create-failed"
    manager.shutdown()


def test_归档已存在无part时进度不恒为0(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """already_present：全程没有 `.part`，进入后续阶段后进度必须 > 0 且单调。"""
    payload = _FAKE_ARCHIVE_PAYLOAD
    bundle = _fake_bundle(payload)
    download = _ScriptedDownload(bundle, payload, already_present=True)
    install = _GatedInstall()
    monkeypatch.setattr(manager_module, "install_bundle", install)
    manager = _manager(tmp_path, manifest_override=bundle, download_impl=download)

    manager.install()
    assert download.completed.wait(5), "假下载未返回 already_present"
    assert install.started.wait(5), "安装阶段未开始"
    frames = [manager.status()["operation"]["progress"] for _ in range(3)]
    assert all(value > 0.0 for value in frames)
    assert frames == sorted(frames)
    assert manager.status()["operation"]["phase"] in POST_DOWNLOAD_PHASES

    install.release.set()
    manager.wait(5)
    manager.shutdown()


def test_下载中断失败保留最后进度(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """下载阶段失败：保留失败瞬间的 `.part` 比例，不回落 0.0。"""
    payload = _FAKE_ARCHIVE_PAYLOAD
    bundle = _fake_bundle(payload)
    download = _ScriptedDownload(
        bundle,
        payload,
        error_after_part=DownloadError("download-failed", "假下载中断"),
    )
    install = _GatedInstall()
    monkeypatch.setattr(manager_module, "install_bundle", install)
    manager = _manager(tmp_path, manifest_override=bundle, download_impl=download)

    manager.install()
    assert download.part_ready.wait(5), "假下载未走到半量分片"
    during = manager.status()["operation"]
    assert during["phase"] == DOWNLOADING_PHASE
    assert during["progress"] > 0.0

    download.release.set()
    snapshot = manager.wait(5)
    assert snapshot["state"] == "failed"
    assert snapshot["operation"]["phase"] == FAILED_PHASE
    assert snapshot["operation"]["progress"] >= during["progress"]
    assert snapshot["error"]["code"] == "download-failed"
    assert install.calls == 0
    manager.shutdown()


def test_失败后重试不清空进度(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """失败 → 重试：新 operation 越过下载点后进度必须 > 0（归档复用路径）。"""
    payload = _FAKE_ARCHIVE_PAYLOAD
    bundle = _fake_bundle(payload)
    download = _ScriptedDownload(bundle, payload, already_present=True)
    first_install = _GatedInstall(
        error=InstallError("venv-create-failed", "假首次失败")
    )
    first_install.release.set()
    monkeypatch.setattr(manager_module, "install_bundle", first_install)
    manager = _manager(tmp_path, manifest_override=bundle, download_impl=download)

    manager.install()
    failed = manager.wait(5)
    assert failed["state"] == "failed"
    assert failed["operation"]["progress"] > 0.0

    retry_install = _GatedInstall()
    monkeypatch.setattr(manager_module, "install_bundle", retry_install)
    manager.install()
    assert retry_install.started.wait(5), "重试未进入安装阶段"
    retry = manager.status()["operation"]
    assert retry["progress"] > 0.0
    assert retry["phase"] in POST_DOWNLOAD_PHASES

    retry_install.release.set()
    manager.wait(5)
    manager.shutdown()


# ---------- P-221 H2 / P-230：外部接管与安装态分离、可观测性 ----------
#
# 契约：
# 1. 外部接管（`already-running`，pid=None/owned=False/recovered=True）只说明
#    **有实例在跑**，不说明**托管安装物存在**：`installed` 必须按
#    `current.json + .ready + version_dir` 重新判定，不得无条件置 true；
# 2. `state=running` 与 `installed` 分离；`process.external` 明确标记
#    「不是本次托管安装提供的实例」（加字段，不改既有键）；
# 3. status 暴露 `installState`（phase/code/message/updatedAt/statePath/logPath）
#    与 `paths.logsDir/logPath`；错误体带 `logPath`；
# 4. `staging-exists` / `target-exists` 是「稍后重试」而不是永久死路。


class _AlreadyRunningLauncher:
    """固定回 already-running 的假 launcher：不 spawn、不探活。"""

    def start(self) -> StartResult:
        return StartResult(True, "already-running", detail="外部实例")


def _seed_pointer_only(paths, directory: str = "b-external") -> Path:
    """只有 current.json、没有 `.ready`/版本目录：模拟 P-230 现场。"""
    paths.control_root.mkdir(parents=True, exist_ok=True)
    pointer = paths.install_root / BACKEND_SUBDIR / CURRENT_POINTER_FILENAME
    pointer.parent.mkdir(parents=True, exist_ok=True)
    pointer.write_text(
        json.dumps(
            {
                "version": "0.1.11",
                "target": "win32-x64-nvidia-cuda12",
                "buildId": "external",
                "directory": directory,
            }
        ),
        encoding="utf-8",
    )
    return paths.install_root / BACKEND_SUBDIR / directory


def test_启动前把随包FlashVSR节点同步进userdata的custom_nodes(tmp_path: Path) -> None:
    """E96：权重在但节点代码不在时，启动前必须补齐策展插件，而非等 ComfyUI 报 not found。

    P-462（d8 现场）：ComfyUI 以 `--base-directory <install_root>/userdata` 启动，
    `folder_paths` 的自定义节点目录随之落在 `<userdata>/custom_nodes`；同步到
    `<version_dir>/ComfyUI/custom_nodes` 的节点 ComfyUI 根本看不见。本契约有意
    改变旧落点，断言新落点存在且旧落点不存在。
    """
    paths = _paths(tmp_path)
    version_dir = _seed_installed(paths)
    source = paths.manifest_path.parent / "custom_nodes" / "ComfyUI_FlashVSR"
    source.mkdir(parents=True)
    (source / "__init__.py").write_text("from .FlashVSR_node import *\n", encoding="utf-8")
    (source / "FlashVSR_node.py").write_text("# curated node\n", encoding="utf-8")
    (source / "LICENSE").write_text("Apache-2.0\n", encoding="utf-8")

    manager = _manager(
        tmp_path,
        launcher_factory=lambda *_args, **_kwargs: _AlreadyRunningLauncher(),
        probe_impl=lambda *_args, **_kwargs: True,
    )
    manager._default_start_impl()

    target = (
        paths.install_root / USERDATA_SUBDIR / "custom_nodes" / "ComfyUI_FlashVSR"
    )
    assert (target / "__init__.py").is_file()
    assert (target / "FlashVSR_node.py").read_text(encoding="utf-8") == "# curated node\n"
    assert (target / "LICENSE").is_file()
    # P-462：旧落点在 `--base-directory` 之外，ComfyUI 看不到，不得再写。
    assert not (
        version_dir / "ComfyUI" / "custom_nodes" / "ComfyUI_FlashVSR"
    ).exists()
    manager.shutdown()


def test_外部接管不得把installed置true(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """P-230：没有 current.json/.ready/版本目录时，running 与 installed 必须分开。"""
    paths = _paths(tmp_path)
    _seed_pointer_only(paths)
    manager = _manager(
        tmp_path,
        launcher_factory=lambda *_args, **_kwargs: _AlreadyRunningLauncher(),
        # P-256：status 现在每帧重探活；本条钉的是 installed/external 分离，
        # 用恒健康探针表示「这个被接管的外部实例此刻确实活着」。
        probe_impl=lambda *_args, **_kwargs: True,
    )

    with caplog.at_level(logging.WARNING, logger="comfyui_backend.manager"):
        manager._default_start_impl()
    snapshot = manager.status()

    # 接管同样不得静默：日志里要能看见「外部实例 / installed=false」。
    assert any("外部 ComfyUI 实例" in record.getMessage() for record in caplog.records)

    assert snapshot["state"] == "running"
    assert snapshot["installed"] is False
    assert snapshot["process"]["running"] is True
    assert snapshot["process"]["owned"] is False
    assert snapshot["process"]["recovered"] is True
    assert snapshot["process"]["external"] is True
    manager.shutdown()


def test_真安装完成后的接管仍报installed且非external(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    _seed_installed(paths)
    manager = _manager(
        tmp_path,
        launcher_factory=lambda *_args, **_kwargs: _AlreadyRunningLauncher(),
        # P-256：同上——接管后的每一帧 status 都会重探活，探针必须代表活实例。
        probe_impl=lambda *_args, **_kwargs: True,
    )

    manager._default_start_impl()
    snapshot = manager.status()

    assert snapshot["state"] == "running"
    assert snapshot["installed"] is True
    assert snapshot["process"]["external"] is False
    manager.shutdown()


def test_status按磁盘重判installed不沿用陈旧true(tmp_path: Path) -> None:
    """P-230：backend/ 整体消失后，status 不得继续报 installed=true。"""
    paths = _paths(tmp_path)
    _seed_installed(paths)
    manager = _manager(tmp_path)
    assert manager.status()["installed"] is True

    shutil.rmtree(paths.install_root / BACKEND_SUBDIR)
    snapshot = manager.status()

    assert snapshot["installed"] is False
    assert snapshot["state"] == "not-installed"


def test_status暴露installState阶段与日志路径(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """现场「四处找不到 backend.log」：install-state 与日志路径必须能从 status 读到。"""
    paths = _paths(tmp_path)
    _seed_installed(paths)
    state_path = paths.install_root / BACKEND_SUBDIR / INSTALL_STATE_FILENAME
    state_path.write_text(
        json.dumps(
            {
                "version": "0.1.11",
                "buildId": "fixture",
                "target": "win32-x64-nvidia-cuda12",
                "phase": "creating-venv",
                "code": "venv-create-failed",
                "message": "假失败",
                "updatedAt": 123.5,
            }
        ),
        encoding="utf-8",
    )
    gateway_log = tmp_path / "gateway-logs" / "backend.log"
    monkeypatch.setattr(manager_module, "_gateway_log_path", lambda: gateway_log)

    manager = _manager(tmp_path)
    snapshot = manager.status()

    install_state = snapshot["installState"]
    assert install_state["phase"] == "creating-venv"
    assert install_state["code"] == "venv-create-failed"
    assert install_state["message"] == "假失败"
    assert install_state["updatedAt"] == 123.5
    assert install_state["statePath"] == str(state_path)
    assert install_state["logPath"] == str(gateway_log)
    assert snapshot["paths"]["logsDir"].endswith("logs")
    assert snapshot["paths"]["logPath"] == str(gateway_log)


@pytest.mark.parametrize("code", ["staging-exists", "target-exists"])
def test_目录冲突错误在manager里可重试(tmp_path: Path, code: str) -> None:
    """staging/target 冲突不是永久死路：error.retryable=true，且带日志路径。"""

    def _install() -> None:
        raise InstallError(code, "目录冲突")

    manager = _manager(tmp_path, install_impl=_install)
    manager.install()
    snapshot = manager.wait(5)

    assert snapshot["state"] == "failed"
    assert snapshot["error"]["code"] == code
    assert snapshot["error"]["retryable"] is True
    assert "logPath" in snapshot["error"]
    manager.shutdown()

# ---------- P-220 托管基址 env 桥（start 填 / stop 恢复） ----------
#
# 契约：
# 1. `COMFYUI_BASE_URL` 原为空 ⇒ start 后指向托管 18188，stop 后回到「未设置」；
# 2. 外部显式设了基址 ⇒ start 一位不改，stop 也不恢复别人的值；
# 3. 托管期间外部把基址改成别的地址 ⇒ stop 不覆盖（外部显式值优先）。
# 缓存客户端按请求重解析 env（`engines/comfyui_client.py` 的 `_url`）——
# 不恢复就等于生成链钉在已停的 18188 上。

# 产品契约字面量：不 import 产品常量，否则端口写错时两边同错同绿。
_MANAGED_BASE_URL = "http://127.0.0.1:18188"
_EXTERNAL_BASE_URL = "http://10.0.0.5:8188"


def test_托管start为空基址时填托管地址_stop后恢复(tmp_path: Path) -> None:
    os.environ.pop(COMFYUI_BASE_URL_ENV, None)
    paths = _paths(tmp_path)
    _seed_installed(paths)
    manager = _manager(tmp_path, start_impl=lambda: None, stop_impl=lambda: None)

    manager.start()
    snapshot = manager.wait(5)

    assert snapshot["process"]["running"] is True
    assert os.environ[COMFYUI_BASE_URL_ENV] == _MANAGED_BASE_URL

    manager.stop()
    stopped = manager.wait(5)

    assert stopped["process"]["running"] is False
    assert COMFYUI_BASE_URL_ENV not in os.environ
    manager.shutdown()


def test_外部显式基址不被托管start覆盖也不被stop恢复(tmp_path: Path) -> None:
    os.environ[COMFYUI_BASE_URL_ENV] = _EXTERNAL_BASE_URL
    paths = _paths(tmp_path)
    _seed_installed(paths)
    manager = _manager(tmp_path, start_impl=lambda: None, stop_impl=lambda: None)

    manager.start()
    manager.wait(5)

    # 外接显卡机是用户的显式选择：托管实例起来也不许改。
    assert os.environ[COMFYUI_BASE_URL_ENV] == _EXTERNAL_BASE_URL

    manager.stop()
    manager.wait(5)

    assert os.environ[COMFYUI_BASE_URL_ENV] == _EXTERNAL_BASE_URL
    manager.shutdown()


def test_托管期间外部改写基址_stop不覆盖外部值(tmp_path: Path) -> None:
    os.environ.pop(COMFYUI_BASE_URL_ENV, None)
    paths = _paths(tmp_path)
    _seed_installed(paths)
    manager = _manager(tmp_path, start_impl=lambda: None, stop_impl=lambda: None)

    manager.start()
    manager.wait(5)
    assert os.environ[COMFYUI_BASE_URL_ENV] == _MANAGED_BASE_URL

    later_external = "http://10.0.0.9:8188"
    os.environ[COMFYUI_BASE_URL_ENV] = later_external

    manager.stop()
    manager.wait(5)

    # 托管期间被改成别的非空地址 ⇒ 那是用户的选择，stop 不覆盖。
    assert os.environ[COMFYUI_BASE_URL_ENV] == later_external
    manager.shutdown()


# ---------- P-256：进程态必须按「当刻证据」判活（陈旧 running/healthy） ----------
#
# 契约（E68 现场）：
# 1. 已有 `_process` 时 status/start 必须重新探活：自有进程看 `launcher.poll()`，
#    收养/外部进程（无句柄）看 `/system_stats` 探针；
# 2. 探到已死 ⇒ 清进程态与陈旧 runtime-state，`health=unknown`，state 回 `installed`；
# 3. 死后 `start()` 必须重新发起启动（返回新 operationId），不得回
#    `already-running`（HTTP 200 `accepted=false` 空转）；
# 4. 活着的收养实例保持 running/healthy，`start()` 仍幂等；
# 5. 端口被非 ComfyUI 进程占用时，start 以 `port-conflict` 明确失败，不伪装 running。


class _MutableProbe:
    """可翻转（也可抛错）的健康探针；记调用次数（证「每帧都重探」）。"""

    def __init__(self, healthy: bool) -> None:
        self.healthy = healthy
        self.error: Exception | None = None
        self.calls = 0

    def __call__(self, *_args: object, **_kwargs: object) -> bool:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.healthy


class _ScriptedManagedLauncher:
    """`ManagedBackendLauncher` 的最小同形面：start/等就绪/poll/stop。

    Why 不用真 launcher：本条只钉管家对「句柄还在不在」的判据；spawn、就绪轮询
    与进程树终止的细节归 `test_launcher.py`。
    """

    def __init__(self, *, start_result: StartResult | None = None) -> None:
        self.exit_code: int | None = None
        self._start_result = start_result or StartResult(
            True, "spawned", pid=4321
        )

    def start(self) -> StartResult:
        return self._start_result

    def wait_for_ready(self) -> ReadyResult:
        return ReadyResult(True, "started", url=_MANAGED_BASE_URL)

    def poll(self) -> int | None:
        return self.exit_code

    def stop(self) -> StopResult:
        return StopResult(True, already_stopped=True)


def _seed_runtime_state(paths, *, pid: int = 4242) -> Path:
    """落一份「重启前拉起过」的 runtime-state；P-256 要它随死亡一起清掉。"""
    paths.control_root.mkdir(parents=True, exist_ok=True)
    state_path = paths.control_root / RUNTIME_STATE_FILENAME
    state_path.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "pid": pid,
                "baseUrl": _MANAGED_BASE_URL,
                "owned": False,
            }
        ),
        encoding="utf-8",
    )
    return state_path


def test_收养实例死亡后status不再running且start重新启动(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    _seed_installed(paths)
    state_path = _seed_runtime_state(paths)
    probe = _MutableProbe(True)
    start_calls: list[None] = []

    def _restart() -> None:
        start_calls.append(None)

    manager = _manager(
        tmp_path,
        probe_impl=probe,
        start_impl=_restart,
        # 死亡判据：探针失败 + 18188 无监听（活实例不会被误判死）。
        port_probe_impl=lambda *_args, **_kwargs: False,
    )

    alive = manager.status()
    assert alive["state"] == "running"
    assert alive["health"]["status"] == "healthy"
    assert alive["process"]["running"] is True

    # ComfyUI 死了：18188 不再答 /system_stats。
    probe.healthy = False
    dead = manager.status()

    # 核心判据：再也不能同时报 running/healthy。
    assert not (dead["state"] == "running" and dead["health"]["status"] == "healthy")
    assert dead["state"] == "installed"
    assert dead["process"]["running"] is False
    assert dead["health"]["status"] == "unknown"
    assert dead["installed"] is True
    assert not state_path.exists(), "陈旧 pid 落盘必须清掉，否则下次重启继续采纳死实例"

    value = manager.start()
    assert is_operation_id(value), "死亡后 start 必须重新发起，不能回 already-running"
    snapshot = manager.wait(5)
    assert snapshot["state"] == "running"
    assert snapshot["process"]["running"] is True
    assert len(start_calls) == 1
    manager.shutdown()


def test_自有进程退出后status不再running且start重新拉起(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    _seed_installed(paths)
    probe = _MutableProbe(False)
    launchers: list[_ScriptedManagedLauncher] = []

    def _factory(*_args: object, **_kwargs: object) -> _ScriptedManagedLauncher:
        launcher = _ScriptedManagedLauncher()
        launchers.append(launcher)
        return launcher

    manager = _manager(tmp_path, launcher_factory=_factory, probe_impl=probe)

    # 先让一次性恢复跑完：此刻探针 False ⇒ 没有已在运行的实例，start 才会真拉起。
    assert manager.status()["state"] == "installed"
    probe.healthy = True

    manager.start()
    running = manager.wait(5)
    assert running["state"] == "running"
    assert running["health"]["status"] == "healthy"
    assert running["process"]["owned"] is True
    assert len(launchers) == 1

    # 进程还活着但不再答探针：只能降 health，不能谎称「进程已不在」。
    probe.healthy = False
    hung = manager.status()
    assert hung["state"] == "running"
    assert hung["health"]["status"] == "unhealthy"

    # 子进程真退出：`poll()` 是权威判据。
    launchers[0].exit_code = 1
    dead = manager.status()
    assert not (dead["state"] == "running" and dead["health"]["status"] == "healthy")
    assert dead["state"] == "installed"
    assert dead["process"]["running"] is False
    assert dead["health"]["status"] == "unknown"

    value = manager.start()
    assert is_operation_id(value), "进程死后 start 必须重新拉起，不能回 already-running"
    probe.healthy = True  # 新实例起来了
    restarted = manager.wait(5)
    assert len(launchers) == 2, "start 必须重新调用 launcher，而不是复用死句柄"
    assert restarted["state"] == "running"
    manager.shutdown()


def test_活着的收养实例保持running且start幂等并每帧重探(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    _seed_installed(paths)
    _seed_runtime_state(paths)
    probe = _MutableProbe(True)
    start_calls: list[None] = []

    def _start() -> None:
        start_calls.append(None)

    manager = _manager(tmp_path, probe_impl=probe, start_impl=_start)

    first = manager.status()
    assert first["state"] == "running"
    assert first["health"]["status"] == "healthy"
    calls_after_first = probe.calls

    second = manager.status()
    assert second["state"] == "running"
    assert second["health"]["status"] == "healthy"
    assert probe.calls > calls_after_first, "status 每帧都必须重探，不能沿用启动时缓存"

    # 活实例的幂等语义一位不改：不在 start 里把活进程误判死。
    assert manager.start() == "already-running"
    assert start_calls == []
    assert manager.status()["state"] == "running"
    manager.shutdown()


def test_收养实例探针超时但端口仍在时保持running且start幂等(tmp_path: Path) -> None:
    """E68 的第 11 条反向契约：外部 curl 200、网关自身探针超时 ≠ 实例已死。

    单次探针失败就清态，会让用户点 start 得到**误导性的 port-conflict**
    （占端口的恰是活着的 ComfyUI）。判死必须再问端口：open ⇒ 保留
    running/unhealthy、pid 落盘不删，start 仍回 already-running。
    """
    paths = _paths(tmp_path)
    _seed_installed(paths)
    state_path = _seed_runtime_state(paths)
    probe = _MutableProbe(True)
    start_calls: list[None] = []
    port_probe_calls: list[None] = []

    def _start() -> None:
        start_calls.append(None)

    def _port_probe(*_args: object, **_kwargs: object) -> bool:
        port_probe_calls.append(None)
        return True

    manager = _manager(
        tmp_path,
        probe_impl=probe,
        start_impl=_start,
        port_probe_impl=_port_probe,
    )

    assert manager.status()["state"] == "running"  # 收养一个活实例

    # 网关自身探针超时（真实现场），但端口仍有监听。
    probe.error = OSError("timed out")
    unhealthy = manager.status()

    assert unhealthy["state"] == "running"
    assert unhealthy["process"]["running"] is True
    assert unhealthy["process"]["pid"] == 4242
    assert unhealthy["health"]["status"] == "unhealthy"
    assert port_probe_calls, "探针失败时必须问端口，不能单凭探针判死"
    assert state_path.exists(), "活实例的 pid 落盘不得因单次探针失败被删"

    assert manager.start() == "already-running"
    assert start_calls == []
    assert manager.status()["state"] == "running"
    manager.shutdown()


def test_端口探测自身抛错时按实例仍在处理(tmp_path: Path) -> None:
    """端口探测异常不能当成「实例已死」的证据（宁可少杀，P-256 复审 M4）。

    现场组合：网关自身健康探针超时，端口探测又被防火墙/瞬时故障挡住——此时
    没有任何一条证据能证明实例已死，必须保持 running/unhealthy、保留 pidfile，
    start 仍幂等，而不是清态后让用户撞 port-conflict。
    """
    paths = _paths(tmp_path)
    _seed_installed(paths)
    state_path = _seed_runtime_state(paths)
    probe = _MutableProbe(True)
    start_calls: list[None] = []

    def _start() -> None:
        start_calls.append(None)

    def _port_probe(*_args: object, **_kwargs: object) -> bool:
        raise OSError("connect failed")

    manager = _manager(
        tmp_path,
        probe_impl=probe,
        start_impl=_start,
        port_probe_impl=_port_probe,
    )

    assert manager.status()["state"] == "running"  # 收养一个活实例

    probe.error = OSError("timed out")  # 健康探针超时
    snapshot = manager.status()         # 端口探测同时抛错

    assert snapshot["state"] == "running"
    assert snapshot["process"]["running"] is True
    assert snapshot["health"]["status"] == "unhealthy"
    assert state_path.exists(), "端口探测异常不得当成死亡证据去删 pidfile"

    assert manager.start() == "already-running"
    assert start_calls == []
    manager.shutdown()


def test_死亡清理只删属于自己的pid落盘(tmp_path: Path) -> None:
    """另一台网关刚写的新 pid 不得被本网关的死亡清理误删（P-256 P2）。"""
    paths = _paths(tmp_path)
    _seed_installed(paths)
    state_path = _seed_runtime_state(paths, pid=4242)
    probe = _MutableProbe(True)
    manager = _manager(
        tmp_path,
        probe_impl=probe,
        port_probe_impl=lambda *_args, **_kwargs: False,
    )

    assert manager.status()["state"] == "running"  # 收养 pid=4242
    # 另一台网关随后把 pid 落盘改成自己的。
    _seed_runtime_state(paths, pid=9999)
    probe.healthy = False
    dead = manager.status()

    assert dead["state"] == "installed"
    assert state_path.exists(), "pid 不属于已死实例时不得删除"
    assert json.loads(state_path.read_text(encoding="utf-8"))["pid"] == 9999
    manager.shutdown()


def test_死亡清理会删pid缺失的陈旧落盘(tmp_path: Path) -> None:
    """pid 缺失＝无从归属，按旧口径清理（P-256 P2 的另一半）。"""
    paths = _paths(tmp_path)
    _seed_installed(paths)
    paths.control_root.mkdir(parents=True, exist_ok=True)
    state_path = paths.control_root / RUNTIME_STATE_FILENAME
    state_path.write_text(
        json.dumps({"schemaVersion": 1, "baseUrl": _MANAGED_BASE_URL}),
        encoding="utf-8",
    )
    probe = _MutableProbe(True)
    manager = _manager(
        tmp_path,
        probe_impl=probe,
        port_probe_impl=lambda *_args, **_kwargs: False,
    )

    assert manager.status()["state"] == "running"  # 无 pid 也可收养
    probe.healthy = False
    assert manager.status()["state"] == "installed"

    assert not state_path.exists(), "pid 缺失的陈旧落盘应清理"
    manager.shutdown()


def test_探针失败只在健康跃迁时warning一次(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """P-256 P2：状态轮询每帧探活，失败日志不能每帧一条 traceback。"""
    paths = _paths(tmp_path)
    _seed_installed(paths)
    _seed_runtime_state(paths)
    probe = _MutableProbe(True)
    manager = _manager(
        tmp_path,
        probe_impl=probe,
        port_probe_impl=lambda *_args, **_kwargs: True,
    )

    with caplog.at_level(logging.DEBUG, logger="comfyui_backend.manager"):
        assert manager.status()["state"] == "running"
        probe.error = OSError("timed out")
        for _ in range(3):
            assert manager.status()["state"] == "running"
        probe.error = None
        assert manager.status()["health"]["status"] == "healthy"

    warnings = [
        record
        for record in caplog.records
        if record.levelno == logging.WARNING
        and "探针失败但端口仍在" in record.getMessage()
    ]
    recoveries = [
        record
        for record in caplog.records
        if record.levelno == logging.INFO
        and "探针恢复健康" in record.getMessage()
    ]
    assert len(warnings) == 1, "重复失败帧不得重复 warning"
    assert len(recoveries) == 1, "恢复只记一次 info"
    manager.shutdown()


def test_自有进程退出后端口被占时start明确报port_conflict(tmp_path: Path) -> None:
    """自有进程已退出、端口又被非 ComfyUI 占用：明确报错，不伪装 running。

    Why 用自有进程（而非收养）钉这条：收养实例探针失败时先看端口，端口 open
    会保留 running（P1 反向契约）；只有自有句柄 `poll()` 已证死，才会真正重新
    发起启动并走到 launcher 的 port-conflict 预检。
    """
    paths = _paths(tmp_path)
    _seed_installed(paths)
    probe = _MutableProbe(False)
    launchers: list[_ScriptedManagedLauncher] = []

    def _factory(*_args: object, **_kwargs: object) -> _ScriptedManagedLauncher:
        if not launchers:
            launcher = _ScriptedManagedLauncher()
        else:
            launcher = _ScriptedManagedLauncher(
                start_result=StartResult(
                    False,
                    "port-conflict",
                    detail="端口 18188 被非 ComfyUI 进程占用",
                )
            )
        launchers.append(launcher)
        return launcher

    manager = _manager(tmp_path, launcher_factory=_factory, probe_impl=probe)

    assert manager.status()["state"] == "installed"  # 一次性恢复：没有活实例
    probe.healthy = True
    manager.start()
    manager.wait(5)
    assert len(launchers) == 1

    # 自有进程退出，端口随后被别人占了。
    launchers[0].exit_code = 1
    probe.healthy = False
    assert manager.status()["state"] == "installed"

    value = manager.start()
    assert is_operation_id(value), "端口冲突也必须真的发起一次启动尝试"
    snapshot = manager.wait(5)

    assert snapshot["state"] == "failed"
    assert snapshot["error"]["code"] == "port-conflict"
    assert snapshot["error"]["retryable"] is False
    assert snapshot["process"]["running"] is False
    assert snapshot["health"]["status"] == "unknown"
    manager.shutdown()


# ---------- P-260：模型目录清单接入托管启动 ----------


def _isolate_detection(monkeypatch: pytest.MonkeyPatch) -> None:
    """把「本机已装 ComfyUI」探测钉成空集：测试不扫真机盘符。"""
    monkeypatch.setattr(
        model_dirs_module,
        "detect_local_comfy_bases",
        lambda **_kwargs: (),
    )


def test_默认launcher把已登记模型目录写进YAML并传给启动参数(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path)
    _seed_installed(paths)
    _isolate_detection(monkeypatch)
    models_root = tmp_path / "D-Models"
    models_root.mkdir()
    add_registered_directory(paths.control_root, paths.install_root, str(models_root))

    manager = _manager(tmp_path)
    layout, bundle = manager._read_current_pointer(paths)
    launcher = manager._default_launcher(layout, bundle)

    config = launcher.extra_model_paths_config
    assert config is not None
    assert Path(config) == paths.control_root / "local-models.yaml"
    text = Path(config).read_text(encoding="utf-8")
    # 路径用 `json.dumps` 转义（Windows 反斜杠安全），按转义后的形态找。
    assert json.dumps(str(models_root)) in text
    assert "custom_nodes" not in text
    # P-435：当前根（此处仍是产品默认托管根）必须作为 ComfyUI 的
    # `--models-directory` 传下去——与产品下载/已装判定同一个值。
    expected_active = paths.install_root / "userdata" / "models"
    assert launcher.models_directory == expected_active

    plan = build_launch_plan(
        layout,
        bundle,
        platform="win32",
        base_env={},
        extra_model_paths_config=config,
        models_directory=launcher.models_directory,
    )
    flag_index = plan.argv.index("--extra-model-paths-config")
    assert plan.argv[flag_index + 1] == str(config)
    models_index = plan.argv.index("--models-directory")
    assert plan.argv[models_index + 1] == str(expected_active)
    manager.shutdown()


def test_老配置分叉在默认launcher里先对齐一次再传参(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path)
    _seed_installed(paths)
    _isolate_detection(monkeypatch)
    legacy_active = tmp_path / "M" / "Models"
    legacy_active.mkdir(parents=True)
    paths.control_root.mkdir(parents=True, exist_ok=True)
    (paths.control_root / "model-paths.json").write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "activeDirectory": str(legacy_active),
                "directories": [str(legacy_active)],
            }
        ),
        encoding="utf-8",
    )

    manager = _manager(tmp_path)
    layout, bundle = manager._read_current_pointer(paths)
    launcher = manager._default_launcher(layout, bundle)

    expected_active = paths.install_root / "userdata" / "models"
    assert launcher.models_directory == expected_active
    payload = json.loads(
        (paths.control_root / "model-paths.json").read_text(encoding="utf-8")
    )
    assert payload["activeDirectory"] == str(expected_active)
    assert payload["directories"] == [str(legacy_active)]
    manager.shutdown()


def test_默认launcher没有模型来源时不写YAML也不挂参数(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path)
    _seed_installed(paths)
    _isolate_detection(monkeypatch)

    manager = _manager(tmp_path)
    layout, bundle = manager._read_current_pointer(paths)
    launcher = manager._default_launcher(layout, bundle)

    assert launcher.extra_model_paths_config is None
    assert not (paths.control_root / "local-models.yaml").exists()
    manager.shutdown()


def test_模型目录配置写失败时启动显式失败而不是静默不挂载(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    paths = _paths(tmp_path)
    _seed_installed(paths)
    _isolate_detection(monkeypatch)
    models_root = tmp_path / "D-Models"
    models_root.mkdir()
    add_registered_directory(paths.control_root, paths.install_root, str(models_root))

    def _fail_write(*_args: object, **_kwargs: object) -> None:
        raise OSError("磁盘写满")

    monkeypatch.setattr(
        model_dirs_module, "write_local_models_yaml", _fail_write
    )
    manager = _manager(tmp_path, probe_impl=lambda *_args, **_kwargs: False)

    with caplog.at_level(logging.ERROR, logger="comfyui_backend.manager"):
        value = manager.start()
        assert is_operation_id(value), "启动必须真的发起一次尝试"
        snapshot = manager.wait(5)

    assert snapshot["state"] == "failed"
    assert snapshot["error"]["code"] == MODEL_PATHS_CONFIG_FAILED_CODE
    assert any(
        "local-models.yaml" in record.getMessage() for record in caplog.records
    ), "写失败必须有明确日志，不许静默降级成「没挂载」"
    assert snapshot["process"]["running"] is False
    manager.shutdown()
