"""启动 / 健康检查骨架（首启托管 MVP 第 4 件）。

本文件钉住的契约：argv 的写死参数与用户参数追加顺序、子进程 env 的强制项、
默认端口与探活/轮询/总限时常量、userdata 子目录预建、安装完整性校验、
健康探针与进程树终止。

启动流程按 spawn → 轮询 → 限时停三步走，不另造一套状态机。
★ 本文件不 spawn 真进程、不连真端口：spawn/probe/terminate 全部注入。
"""

from __future__ import annotations

import os
import urllib.request
from pathlib import Path

import pytest

from comfyui_backend.installer import InstallLayout, plan_install, venv_python
from comfyui_backend.launcher import (
    MANAGED_BACKEND_PORT,
    PROBE_TIMEOUT_SEC,
    READY_POLL_INTERVAL_SEC,
    READY_TIMEOUT_SEC,
    LaunchError,
    ManagedBackendLauncher,
    ProbeResult,
    build_launch_plan,
    filter_user_launch_args,
    port_occupied,
    prepare_userdata_directories,
    probe_system_stats,
    read_user_launch_args,
    terminate_process_tree,
    validate_install,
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


def _installed_layout(tmp_path: Path) -> InstallLayout:
    layout = plan_install(
        _bundle(), tmp_path / "install", platform="win32", home_dir=tmp_path / "home"
    )
    comfy_dir = layout.version_dir / "ComfyUI"
    comfy_dir.mkdir(parents=True)
    (comfy_dir / "main.py").write_text("print('comfy')\n", encoding="utf-8")
    python_exe = venv_python(layout.venv_dir, platform="win32")
    python_exe.parent.mkdir(parents=True)
    python_exe.write_text("", encoding="utf-8")
    layout.ready_marker.write_text("1.0", encoding="utf-8")
    layout.userdata_dir.mkdir(parents=True)
    return layout


# ---------- 常量对位 ----------

def test_探活与就绪常量的三个数() -> None:
    assert MANAGED_BACKEND_PORT == 18188
    assert PROBE_TIMEOUT_SEC == 2.0
    assert READY_POLL_INTERVAL_SEC == 2.0
    assert READY_TIMEOUT_SEC == 180.0


# ---------- argv 组装 ----------

def test_argv五枚写死参数加清单launchArgs(tmp_path: Path) -> None:
    layout = _installed_layout(tmp_path)
    bundle = _bundle()
    plan = build_launch_plan(
        layout, bundle, port=18188, platform="win32", base_env={"PATH": "C:\\Windows"}
    )
    python_exe = venv_python(layout.venv_dir, platform="win32")
    assert plan.argv == (
        str(python_exe),
        str(layout.version_dir / "ComfyUI" / "main.py"),
        "--port",
        "18188",
        "--base-directory",
        str(layout.userdata_dir),
        "--database-url",
        f"sqlite:///{layout.userdata_dir / 'user' / 'comfyui.db'}",
        "--listen",
        "127.0.0.1",
        "--enable-manager",
    )
    assert plan.cwd == layout.version_dir / "ComfyUI"
    assert plan.port == 18188
    assert plan.base_url == "http://127.0.0.1:18188"


def test_用户参数被过滤后追加(tmp_path: Path) -> None:
    layout = _installed_layout(tmp_path)
    plan = build_launch_plan(
        layout,
        _bundle(),
        port=18188,
        platform="win32",
        base_env={},
        user_args=("--port", "9999", "--foo", "bar", "--base-directory", "x", "--ok"),
    )
    assert plan.argv[-3:] == ("--foo", "bar", "--ok")


def test_额外模型路径配置只在给出时追加(tmp_path: Path) -> None:
    layout = _installed_layout(tmp_path)
    config = tmp_path / "local-models.yaml"
    plan = build_launch_plan(
        layout,
        _bundle(),
        port=18188,
        platform="win32",
        base_env={},
        extra_model_paths_config=config,
    )
    assert plan.argv[-2:] == ("--extra-model-paths-config", str(config))

    plan_without = build_launch_plan(
        layout, _bundle(), port=18188, platform="win32", base_env={}
    )
    assert "--extra-model-paths-config" not in plan_without.argv


def test_模型目录参数紧跟base_directory追加(tmp_path: Path) -> None:
    layout = _installed_layout(tmp_path)
    models_dir = tmp_path / "M" / "Models"
    plan = build_launch_plan(
        layout,
        _bundle(),
        port=18188,
        platform="win32",
        base_env={},
        models_directory=models_dir,
    )
    base_index = plan.argv.index("--base-directory")
    assert plan.argv[base_index + 2 : base_index + 4] == (
        "--models-directory",
        str(models_dir),
    )
    # 不给 models_directory 时保持旧 argv（不凭空多一枚 flag）。
    plan_without = build_launch_plan(
        layout, _bundle(), port=18188, platform="win32", base_env={}
    )
    assert "--models-directory" not in plan_without.argv


def test_用户参数不能覆盖模型目录(tmp_path: Path) -> None:
    layout = _installed_layout(tmp_path)
    plan = build_launch_plan(
        layout,
        _bundle(),
        port=18188,
        platform="win32",
        base_env={},
        user_args=("--models-directory", "D:\\Evil", "--foo", "bar"),
        models_directory=tmp_path / "Models",
    )
    assert plan.argv.count("--models-directory") == 1
    assert "D:\\Evil" not in plan.argv
    assert plan.argv[-2:] == ("--foo", "bar")


def test_启动时把额外模型路径配置带进spawn参数(tmp_path: Path) -> None:
    """整条线：构造器收配置路径 → `start()` 组 plan → 假 spawn 看到成对参数。"""
    config = tmp_path / "local-models.yaml"
    config.write_text(
        'hub_registered_models_0:\n    base_path: "D:\\\\Models"\n',
        encoding="utf-8",
    )
    launcher, _, spawn, _, _, _ = _launcher(
        tmp_path, extra_model_paths_config=config
    )

    result = launcher.start()

    assert result.kind == "spawned"
    argv = spawn.plans[0].argv
    flag_index = argv.index("--extra-model-paths-config")
    assert argv[flag_index + 1] == str(config)


def test_启动前创建模型目录并把参数带进spawn(tmp_path: Path) -> None:
    models_dir = tmp_path / "M" / "Models"
    launcher, _, spawn, _, _, _ = _launcher(tmp_path, models_directory=models_dir)

    result = launcher.start()

    assert result.kind == "spawned"
    assert models_dir.is_dir()
    argv = spawn.plans[0].argv
    flag_index = argv.index("--models-directory")
    assert argv[flag_index + 1] == str(models_dir)


def test_模型目录建不出来时启动失败且不拉起(tmp_path: Path) -> None:
    blocking_file = tmp_path / "Models"
    blocking_file.write_text("not a dir", encoding="utf-8")
    launcher, _, spawn, _, _, _ = _launcher(
        tmp_path, models_directory=blocking_file
    )

    result = launcher.start()

    assert result.ok is False
    assert result.kind == "models-directory-unavailable"
    assert spawn.plans == []


@pytest.mark.parametrize("port", [0, -1, 65536])
def test_非法端口拒绝(tmp_path: Path, port: int) -> None:
    layout = _installed_layout(tmp_path)
    with pytest.raises(LaunchError) as excinfo:
        build_launch_plan(
            layout, _bundle(), port=port, platform="win32", base_env={}
        )
    assert excinfo.value.code == "invalid-port"


def test_子进程env写VIRTUAL_ENV与PATH并强制PYTHONIOENCODING为utf8(
    tmp_path: Path,
) -> None:
    """P-462（d8 现场）：中文 Windows 子进程 stdout 是 GBK，节点 banner 的 `⚡` 会崩。

    子进程是托管启动器自己拉起的 ComfyUI，base env 里已有的 `PYTHONIOENCODING=gbk` 不该赢。
    """
    layout = _installed_layout(tmp_path)
    base_env = {
        "PATH": "C:\\Windows",
        "KEEP_ME": "1",
        "PYTHONIOENCODING": "gbk",
    }
    plan = build_launch_plan(
        layout, _bundle(), port=18188, platform="win32", base_env=base_env
    )
    python_dir = os.path.dirname(str(venv_python(layout.venv_dir, platform="win32")))
    assert plan.env["VIRTUAL_ENV"] == str(layout.venv_dir)
    assert plan.env["PATH"] == python_dir + os.pathsep + "C:\\Windows"
    assert plan.env["KEEP_ME"] == "1"
    assert plan.env["PYTHONIOENCODING"] == "utf-8"
    assert "VIRTUAL_ENV" not in base_env  # 不污染调用方字典
    assert base_env["PYTHONIOENCODING"] == "gbk"  # 覆盖不写回调用方字典
    assert plan.env is not base_env


def test_子进程env强制expandable_segments为True(tmp_path: Path) -> None:
    """B3：24G 卡跑 H3 的显存碎片命门（P-499／E100）。

    `PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True` 必须由托管启动器强制写进
    子进程 env：ComfyUI 是托管启动器拉起的进程，用户环境里的既有值（如 `False`）
    不该赢；覆盖只发生在返回的副本上，调用方传入的字典不得被改写。
    """
    layout = _installed_layout(tmp_path)

    plan_without = build_launch_plan(
        layout, _bundle(), port=18188, platform="win32", base_env={"PATH": "C:\\Windows"}
    )
    assert plan_without.env["PYTORCH_CUDA_ALLOC_CONF"] == "expandable_segments:True"

    base_env = {
        "PATH": "C:\\Windows",
        "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:False",
    }
    plan_override = build_launch_plan(
        layout, _bundle(), port=18188, platform="win32", base_env=base_env
    )
    assert plan_override.env["PYTORCH_CUDA_ALLOC_CONF"] == "expandable_segments:True"
    assert base_env["PYTORCH_CUDA_ALLOC_CONF"] == "expandable_segments:False"
    assert plan_override.env is not base_env
    assert plan_without.env is not base_env


def test_日志落在安装根的logs下(tmp_path: Path) -> None:
    layout = _installed_layout(tmp_path)
    plan = build_launch_plan(
        layout, _bundle(), port=18188, platform="win32", base_env={}
    )
    assert plan.log_path == layout.install_root / "logs" / "backend-0.1.11.log"


# ---------- 用户启动参数过滤 ----------

def test_用户参数过滤规则() -> None:
    raw = [
        "--port", "9999",
        "--foo", "bar",
        "--listen", "0.0.0.0",
        "--enable-cors-header=*",
        "--base-directory", "x",
        "--extra-model-paths-config", "y",
        "--database-url=sqlite:///z",
        "--ok",
    ]
    assert filter_user_launch_args(raw) == ["--foo", "bar", "--ok"]


def test_用户参数文件缺失或坏形态都静默降级为空(tmp_path: Path) -> None:
    assert read_user_launch_args(tmp_path) == []
    (tmp_path / "user-launch-args.json").write_text("{bad", encoding="utf-8")
    assert read_user_launch_args(tmp_path) == []
    (tmp_path / "user-launch-args.json").write_text('{"a": 1}', encoding="utf-8")
    assert read_user_launch_args(tmp_path) == []
    (tmp_path / "user-launch-args.json").write_text('["--port", "1", "--ok"]', encoding="utf-8")
    assert read_user_launch_args(tmp_path) == ["--ok"]


# ---------- userdata 预建 ----------

def test_预建六个userdata子目录且幂等(tmp_path: Path) -> None:
    userdata = tmp_path / "userdata"
    created = prepare_userdata_directories(userdata)
    assert {path.name for path in created} == {
        "custom_nodes", "models", "input", "output", "temp", "user",
    }
    assert all(path.is_dir() for path in created)
    prepare_userdata_directories(userdata)  # 第二次不抛
    assert len(list(userdata.iterdir())) == 6


# ---------- 安装完整性 ----------

def test_缺ready标记时判未安装(tmp_path: Path) -> None:
    layout = plan_install(
        _bundle(), tmp_path / "install", platform="win32", home_dir=tmp_path / "home"
    )
    with pytest.raises(LaunchError) as excinfo:
        validate_install(layout, platform="win32")
    assert excinfo.value.code == "not-installed"


def test_缺venv解释器时判未安装(tmp_path: Path) -> None:
    layout = _installed_layout(tmp_path)
    venv_python(layout.venv_dir, platform="win32").unlink()
    with pytest.raises(LaunchError) as excinfo:
        validate_install(layout, platform="win32")
    assert excinfo.value.code == "not-installed"


def test_缺main点py时判未安装(tmp_path: Path) -> None:
    layout = _installed_layout(tmp_path)
    (layout.version_dir / "ComfyUI" / "main.py").unlink()
    with pytest.raises(LaunchError) as excinfo:
        validate_install(layout, platform="win32")
    assert excinfo.value.code == "not-installed"


def test_安装完整时校验通过(tmp_path: Path) -> None:
    validate_install(_installed_layout(tmp_path), platform="win32")


# ---------- 健康探针 ----------

def test_system_stats_200算健康并带2秒超时() -> None:
    calls: list[tuple[str, float]] = []

    def fetch(url: str, timeout: float) -> int:
        calls.append((url, timeout))
        return 200

    result = probe_system_stats("http://127.0.0.1:18188", fetch_impl=fetch)
    assert result.healthy is True
    assert calls == [("http://127.0.0.1:18188/system_stats", 2.0)]


def test_system_stats_非200算不健康并带状态码() -> None:
    result = probe_system_stats(
        "http://127.0.0.1:18188", fetch_impl=lambda url, timeout: 500
    )
    assert result.healthy is False
    assert "500" in result.detail


def test_探针抛错不冒泡只回不健康() -> None:
    def fetch(url: str, timeout: float) -> int:
        raise OSError("connection refused")

    result = probe_system_stats("http://127.0.0.1:18188", fetch_impl=fetch)
    assert result.healthy is False
    assert "connection refused" in result.detail


def test_探针基址带尾斜杠也只拼一次路径() -> None:
    """P-257 根因：`/system_stats` 只许出现一次（基址带不带尾斜杠都一样）。"""
    calls: list[str] = []

    def fetch(url: str, timeout: float) -> int:
        calls.append(url)
        return 200

    probe_system_stats("http://127.0.0.1:18188/", fetch_impl=fetch)
    assert calls == ["http://127.0.0.1:18188/system_stats"]


def test_端口占用探测() -> None:
    def connect(host: str, port: int, timeout: float):
        return object()

    assert port_occupied("127.0.0.1", 18188, connect_impl=connect) is True

    def connect_refused(host: str, port: int, timeout: float):
        raise ConnectionRefusedError("refused")

    assert port_occupied("127.0.0.1", 18188, connect_impl=connect_refused) is False


# ---------- 进程树终止 ----------

def test_windows用taskkill收树() -> None:
    calls: list[tuple[str, list[str]]] = []

    def exec_impl(command: str, args: list[str]) -> None:
        calls.append((command, args))

    terminate_process_tree(4242, platform="win32", exec_impl=exec_impl)
    assert calls == [("taskkill", ["/PID", "4242", "/T", "/F"])]


def test_posix先SIGTERM强杀时SIGKILL() -> None:
    import signal

    sigterm = int(getattr(signal, "SIGTERM", 15))
    sigkill = int(getattr(signal, "SIGKILL", 9))
    calls: list[tuple[int, int]] = []

    def killpg_impl(pid: int, sig: int) -> None:
        calls.append((pid, sig))

    terminate_process_tree(4242, platform="linux", killpg_impl=killpg_impl)
    terminate_process_tree(4242, platform="linux", killpg_impl=killpg_impl, force=True)
    assert calls == [(4242, sigterm), (4242, sigkill)]


# ---------- 状态机（注入假件） ----------

class FakeClock:
    def __init__(self, start: float = 0.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class FakeChild:
    def __init__(self, exit_code: int | None = None) -> None:
        self.pid = 4242
        self._exit_code = exit_code
        self._exited = exit_code is not None

    def poll(self) -> int | None:
        return self._exit_code if self._exited else None

    def mark_exited(self, code: int = 0) -> None:
        self._exit_code = code
        self._exited = True


class RecordingProbe:
    def __init__(self, results: list[bool]) -> None:
        self._results = list(results)
        self.calls: list[tuple[str, float]] = []

    def __call__(self, url: str, timeout: float) -> ProbeResult:
        self.calls.append((url, timeout))
        healthy = self._results.pop(0) if self._results else False
        return ProbeResult(healthy=healthy, detail="" if healthy else "not ready")


class RecordingPortProbe:
    def __init__(self, occupied: bool) -> None:
        self.occupied = occupied
        self.calls: list[tuple[str, int, float]] = []

    def __call__(self, host: str, port: int, timeout: float) -> bool:
        self.calls.append((host, port, timeout))
        return self.occupied


class RecordingSpawn:
    def __init__(self, child: FakeChild) -> None:
        self.child = child
        self.plans: list[object] = []

    def __call__(self, plan) -> FakeChild:
        self.plans.append(plan)
        return self.child


class RecordingTerminate:
    def __init__(self, child: FakeChild, exit_only_on_force: bool = False) -> None:
        self.child = child
        self.exit_only_on_force = exit_only_on_force
        self.calls: list[tuple[int, bool]] = []

    def __call__(self, pid: int, force: bool) -> None:
        self.calls.append((pid, force))
        if force or not self.exit_only_on_force:
            self.child.mark_exited(0)


def _launcher(
    tmp_path: Path,
    *,
    child: FakeChild | None = None,
    probe_results: list[bool] | None = None,
    port_occupied_flag: bool = False,
    spawn: RecordingSpawn | None = None,
    terminate: RecordingTerminate | None = None,
    user_args: tuple[str, ...] = (),
    extra_model_paths_config: Path | None = None,
    models_directory: Path | None = None,
) -> tuple[ManagedBackendLauncher, FakeClock, RecordingSpawn, RecordingProbe, RecordingPortProbe, RecordingTerminate]:
    layout = _installed_layout(tmp_path)
    clock = FakeClock()
    fake_child = child or FakeChild()
    spawn = spawn or RecordingSpawn(fake_child)
    probe = RecordingProbe(probe_results or [False])
    port_probe = RecordingPortProbe(port_occupied_flag)
    terminate = terminate or RecordingTerminate(fake_child)
    launcher = ManagedBackendLauncher(
        layout=layout,
        bundle=_bundle(),
        port=18188,
        platform="win32",
        base_env={"PATH": "C:\\Windows"},
        user_args=user_args,
        extra_model_paths_config=extra_model_paths_config,
        models_directory=models_directory,
        spawn_impl=spawn,
        probe_impl=probe,
        port_probe_impl=port_probe,
        terminate_tree_impl=terminate,
        sleep_impl=clock.sleep,
        clock=clock,
    )
    return launcher, clock, spawn, probe, port_probe, terminate


# ---------- P-257：URL 只许拼一次 `/system_stats` ----------

class _FakeResponse:
    """`urlopen` 返回值的最小同形面（`with` ＋ `status`）。"""

    def __init__(self, status: int) -> None:
        self.status = status

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None


class _RecordingUrlOpen:
    """记录默认探针实际发出的 URL；按序返回给定状态码。"""

    def __init__(self, statuses: list[int]) -> None:
        self._statuses = list(statuses)
        self.urls: list[str] = []

    def __call__(self, url: str, timeout: float) -> _FakeResponse:
        self.urls.append(url)
        status = self._statuses.pop(0) if self._statuses else 200
        return _FakeResponse(status)


def _launcher_with_default_probe(tmp_path: Path) -> ManagedBackendLauncher:
    """不注入 `probe_impl`：走真 `probe_system_stats`，URL 才可被 `urlopen` 捕获。"""
    layout = _installed_layout(tmp_path)
    clock = FakeClock()
    child = FakeChild()
    return ManagedBackendLauncher(
        layout=layout,
        bundle=_bundle(),
        port=18188,
        platform="win32",
        base_env={"PATH": "C:\\Windows"},
        spawn_impl=RecordingSpawn(child),
        port_probe_impl=RecordingPortProbe(False),
        terminate_tree_impl=RecordingTerminate(child),
        sleep_impl=clock.sleep,
        clock=clock,
    )


def test_预检与轮询把基址交给探针实现(tmp_path: Path) -> None:
    """探针实现的契约是**基址**（路径由 `probe_system_stats` 只拼一次）。"""
    launcher, _, _, probe, _, _ = _launcher(
        tmp_path, probe_results=[False, True]
    )
    launcher.start()
    launcher.wait_for_ready()
    assert [url for url, _ in probe.calls] == [
        "http://127.0.0.1:18188",
        "http://127.0.0.1:18188",
    ]


def test_启动预检的实际请求URL只含一次system_stats(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opener = _RecordingUrlOpen([200])
    monkeypatch.setattr(urllib.request, "urlopen", opener)

    launcher = _launcher_with_default_probe(tmp_path)
    result = launcher.start()

    assert result.kind == "already-running"
    assert opener.urls == ["http://127.0.0.1:18188/system_stats"]


def test_就绪轮询的实际请求URL只含一次system_stats(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 第一次是 start() 预检（404，继续 spawn），第二次才是 wait_for_ready 的探针。
    opener = _RecordingUrlOpen([404, 200])
    monkeypatch.setattr(urllib.request, "urlopen", opener)

    launcher = _launcher_with_default_probe(tmp_path)
    start = launcher.start()
    assert start.ok is True
    assert start.kind == "spawned"

    ready = launcher.wait_for_ready()

    assert ready.ok is True
    assert opener.urls == [
        "http://127.0.0.1:18188/system_stats",
        "http://127.0.0.1:18188/system_stats",
    ]
    assert all(url.count("/system_stats") == 1 for url in opener.urls)


def test_就绪轮询到200即成功并每2秒一次(tmp_path: Path) -> None:
    # 第一个 False 是 start() 的预检探活；后三个才是 wait_for_ready 的轮询。
    launcher, clock, spawn, probe, _, _ = _launcher(
        tmp_path, probe_results=[False, False, False, True]
    )
    start = launcher.start()
    assert start.ok is True
    assert start.kind == "spawned"
    assert start.pid == 4242
    assert len(spawn.plans) == 1

    ready = launcher.wait_for_ready()
    assert ready.ok is True
    assert ready.kind == "started"
    assert ready.url == "http://127.0.0.1:18188"
    assert [timeout for _, timeout in probe.calls] == [2.0, 2.0, 2.0, 2.0]
    assert clock.sleeps == [2.0, 2.0]


def test_子进程提前退出报spawn_failed并带退出码(tmp_path: Path) -> None:
    child = FakeChild(exit_code=3)
    launcher, _, _, probe, _, _ = _launcher(tmp_path, child=child)
    launcher.start()
    ready = launcher.wait_for_ready()
    assert ready.ok is False
    assert ready.kind == "spawn-failed"
    assert ready.exit_code == 3
    # 一次预检 + 一次轮询
    assert len(probe.calls) == 2


def test_180秒总限到点报start_timeout(tmp_path: Path) -> None:
    launcher, clock, _, probe, _, _ = _launcher(tmp_path, probe_results=[])
    launcher.start()
    ready = launcher.wait_for_ready()
    assert ready.ok is False
    assert ready.kind == "start-timeout"
    assert clock.now == 180.0
    # 一次预检 + 90 次轮询
    assert len(probe.calls) == 91


def test_已在运行不再spawn(tmp_path: Path) -> None:
    launcher, _, spawn, _, port_probe, _ = _launcher(tmp_path, probe_results=[True])
    start = launcher.start()
    assert start.ok is True
    assert start.kind == "already-running"
    assert spawn.plans == []
    assert port_probe.calls == []


def test_端口被非ComfyUI占用报port_conflict(tmp_path: Path) -> None:
    launcher, _, spawn, _, port_probe, _ = _launcher(
        tmp_path, probe_results=[False], port_occupied_flag=True
    )
    start = launcher.start()
    assert start.ok is False
    assert start.kind == "port-conflict"
    assert spawn.plans == []
    assert port_probe.calls == [("127.0.0.1", 18188, 1.0)]


def test_spawn抛错报spawn_failed(tmp_path: Path) -> None:
    class FailingSpawn:
        def __call__(self, plan):
            raise OSError("exe 不存在")

    launcher, _, _, _, _, _ = _launcher(tmp_path, spawn=FailingSpawn())
    start = launcher.start()
    assert start.ok is False
    assert start.kind == "spawn-failed"
    assert "exe 不存在" in (start.detail or "")


def test_停止已退进程是空操作(tmp_path: Path) -> None:
    child = FakeChild(exit_code=0)
    launcher, _, _, _, _, terminate = _launcher(tmp_path, child=child)
    launcher.start()
    result = launcher.stop()
    assert result.ok is True
    assert result.already_stopped is True
    assert terminate.calls == []


def test_停止活进程走终止并幂等(tmp_path: Path) -> None:
    child = FakeChild()
    launcher, _, _, _, _, terminate = _launcher(tmp_path, child=child)
    launcher.start()
    first = launcher.stop()
    assert first.ok is True
    assert first.already_stopped is False
    assert terminate.calls == [(4242, False)]

    second = launcher.stop()
    # 幂等：第二次直接返回第一次的结果缓存，不再发终止请求。
    assert second.already_stopped is False
    assert terminate.calls == [(4242, False)]


def test_宽限不退再强杀(tmp_path: Path) -> None:
    child = FakeChild()
    terminate = RecordingTerminate(child, exit_only_on_force=True)
    launcher, clock, _, _, _, _ = _launcher(
        tmp_path, child=child, terminate=terminate
    )
    launcher.start()
    result = launcher.stop()
    assert result.ok is True
    assert result.forced is True
    assert terminate.calls == [(4242, False), (4242, True)]
    assert clock.sleeps == [1.0]


def test_未启动就等就绪直接拒绝(tmp_path: Path) -> None:
    launcher, _, _, _, _, _ = _launcher(tmp_path)
    with pytest.raises(LaunchError) as excinfo:
        launcher.wait_for_ready()
    assert excinfo.value.code == "not-started"
