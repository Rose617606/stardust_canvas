r"""启动守卫两件的行为契约（工作区锁 ＋ 工作流库单写者启动检查）。

## 为什么这两件合在一个文件里

用户 2026-10-17 拍板：**两件合一件，共享同一启动点与同一进程存活判定**。所以判据也
放在一起——它们都由 `server.entry.main` 在同一个窗口里调用（`_configure_logging()`
之后、`create_app(...)` 之前），「谁先谁后、失败怎么翻」是同一个契约面。

## 本文件的刀刃（撤掉什么会红）

| 用例 | 撤掉它就红的那一行 |
|---|---|
| `test_同进程重入放行` | `acquire_workspace_lock` 里的进程内登记表（重入计数） |
| `test_第二实例被拒_人话里带持有者pid` | OS 文件锁（`msvcrt.locking` / `flock`）或 pid 载荷 |
| `test_不同工作区并行` | 锁键没有按工作区隔离（退化成全局一把锁） |
| `test_杀进程后能重开` | 用「pid 文件存在与否」冒充锁（OS 句柄才是进程死亡的判据） |
| `test_锁文件里留着可读的pid` | Windows 上把锁区放在载荷字节上（读不到 pid） |
| `test_单进程零噪音` | 同 pid 的自标记被当成「另一个持有者」 |
| `test_另一个活进程持有_只警告不拒绝` / `test_进程问不出死活也算有人` | `unknown` 被塌成 `dead`（会漏报） |
| `test_死进程不告警` | 陈标记不按 pid 死活判，永远告警（假阳性） |
| `test_标记文件不以json结尾` | 标记落成 `.json`（会被 `list_workflows` 当成工作流） |
| `test_库目录不存在_不建目录也不写标记` | 为写标记而 `mkdir` 库目录 |
| `test_main_拿不到锁_拒启_退出码3` / `test_main_锁覆盖整个启动到收尾` | `entry.main` 的取锁窗口与 `try/finally` |

## 期望值从哪来

- 退出码 `3` 是**本件定的对外契约**（用户拍板「退出码可自定但要稳定」），字面量写死在
  本文件里，不从实现 import；
- 进程三态 `alive/dead/unknown` 的判定复用 `canvas.process_status`（P-74 的单一
  事实来源；三处调用方的判活单元都在那里）；本文件只咬「调用方怎么处置这三态」，
  另加一条 Windows `os.kill` tripwire。
"""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from server import entry

# TDD 红步：实现件 `server.instance_guard` 尚未创建。模块级 `importorskip` 让本件在
# 实现之前**整件 skip**（而不是收集期 ImportError 把全量门禁炸掉）；实现落地后自动启用。
instance_guard = pytest.importorskip(
    "server.instance_guard",
    reason="TDD 红步：server.instance_guard 尚未创建，实现后本件自动启用",
)

# ── 真进程子任务（跨进程锁的唯一可信判据）────────────────────────────────
#
# 用 `sys.executable`（跑测试的这个解释器）而不是另找 .venv：本仓的可编辑安装
# （`__editable__.<repo>-*.pth`）指向 `src/`，子进程 import 得到同一份代码。
# `PYTHONPATH` 再兜一层：换了宿主解释器时也还能 import。
_CHILD_SCRIPT = r"""
import os
import sys
import time

from server.instance_guard import WorkspaceInstanceBusyError, acquire_workspace_lock

workspace = sys.argv[1]
mode = sys.argv[2]
try:
    acquire_workspace_lock(workspace)
except WorkspaceInstanceBusyError as error:
    print("BUSY")
    print(str(error), flush=True)
    raise SystemExit(11)
# ★ 打印**真解释器 pid**：Windows venv 的 `python.exe` 是启动器，`Popen.pid` 不是它。
print("ACQUIRED", os.getpid(), flush=True)
if mode == "hold":
    time.sleep(120)
"""

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SOURCE_ROOT = _REPO_ROOT / "src"


def _child_env() -> dict[str, str]:
    env = os.environ.copy()
    # P-74 复核：子进程 stdout 的编码不能继承宿主（PowerShell 可能是 utf-8，
    # Git Bash 可能是 gbk）——本文件按 UTF-8 解码，所以子进程必须也按 UTF-8 输出。
    env["PYTHONIOENCODING"] = "utf-8"
    previous = env.get("PYTHONPATH")
    env["PYTHONPATH"] = (
        str(_SOURCE_ROOT) if not previous else str(_SOURCE_ROOT) + os.pathsep + previous
    )
    return env


def _spawn_child(workspace: Path, mode: str) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, "-c", _CHILD_SCRIPT, str(workspace), mode],
        cwd=str(_REPO_ROOT),
        env=_child_env(),
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )


# ── 工作区锁（#3 双实例挡板）──────────────────────────────────────────────


def test_同进程重入放行(tmp_path: Path) -> None:
    """同一进程里再取一次同一工作区 ⇒ 放行（预检／切换／测试夹具是常态）。"""
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    first = instance_guard.acquire_workspace_lock(workspace)
    try:
        second = instance_guard.acquire_workspace_lock(workspace)
        assert second is first, "同进程重入必须返回同一把（否则会自己锁自己）"

        instance_guard.release_workspace_lock(first)
        assert instance_guard.current_workspace_lock(workspace) is first, (
            "第一次 release 只该减计数，锁还必须在本进程手里"
        )
    finally:
        instance_guard.release_workspace_lock(first)

    assert instance_guard.current_workspace_lock(workspace) is None


def test_第二实例被拒_人话里带持有者pid(tmp_path: Path) -> None:
    """另一个进程持有 ⇒ 第二个进程拿不到，错误里带工作区与持有者 pid。"""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    handle = instance_guard.acquire_workspace_lock(workspace)
    try:
        child = _spawn_child(workspace, "probe")
        output, _ = child.communicate(timeout=60)
    finally:
        instance_guard.release_workspace_lock(handle)

    assert child.returncode == 11, output
    assert "BUSY" in output
    assert "工作区已被另一个网关进程占用" in output
    assert str(os.getpid()) in output, "拒启的人话里必须带持有者 pid（进程级友好提示）"
    assert "workspace-guard.lock" in output


def test_不同工作区并行(tmp_path: Path) -> None:
    """两个不同工作区可以同时持有（锁键按工作区隔离，不是全局一把）。"""
    one = tmp_path / "one"
    two = tmp_path / "two"
    one.mkdir()
    two.mkdir()

    first = instance_guard.acquire_workspace_lock(one)
    try:
        child = _spawn_child(two, "probe")
        output, _ = child.communicate(timeout=60)
        assert child.returncode == 0, output
        assert "ACQUIRED" in output

        second = instance_guard.acquire_workspace_lock(two)
        assert second is not first
        instance_guard.release_workspace_lock(second)
    finally:
        instance_guard.release_workspace_lock(first)


def test_杀进程后能重开(tmp_path: Path) -> None:
    """持有者被 `taskkill /F` 式杀掉 ⇒ 内核释放句柄，新进程能拿回来。

    Why 这条是 OS 句柄相对「pid 文件」的核心收益：被杀进程**不跑任何钩子**，
    锁文件一定残留；只有内核释放这一条路能保证重开不被永久挡死。
    """
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    child = _spawn_child(workspace, "hold")
    try:
        assert child.stdout is not None
        line = child.stdout.readline()
        parts = line.split()
        assert parts[:1] == ["ACQUIRED"], line
        holder_pid = int(parts[1])

        with pytest.raises(instance_guard.WorkspaceInstanceBusyError):
            instance_guard.acquire_workspace_lock(workspace)
    finally:
        # ★ 杀**真解释器 pid**（子进程自己打印的）：Windows venv 的 python.exe 是
        # 启动器，`child.kill()` 杀的是启动器，真进程还活着、锁不放。
        try:
            os.kill(holder_pid, signal.SIGTERM)
        except OSError:
            pass
        child.wait(timeout=30)

    handle = instance_guard.acquire_workspace_lock(workspace)
    assert instance_guard.current_workspace_lock(workspace) is handle
    instance_guard.release_workspace_lock(handle)


def test_锁文件里留着可读的pid(tmp_path: Path) -> None:
    """锁文件同时是「进程级友好提示」的读取面：持有人 pid 与工作区都在里面。

    牙齿：Windows 上若把锁区压在前 1 字节上，另一个进程读这个文件会 EACCES，
    提示面就没了——所以锁区偏移与载荷位置是**两个**常量。
    """
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    handle = instance_guard.acquire_workspace_lock(workspace)
    try:
        # ★ 定长读载荷区：Windows 的 LockFile 锁区（第 1024 字节起）连"另一个句柄的
        # 整文件读"也挡（实测 PermissionError）——整文件 read_text 会撞上锁区。
        with open(handle.lock_path, "rb", buffering=0) as stream:
            raw = stream.read(instance_guard.PAYLOAD_BYTES)
        payload = json.loads(raw.decode("utf-8").strip())
    finally:
        instance_guard.release_workspace_lock(handle)

    assert payload["pid"] == os.getpid()
    assert payload["workspace"] == os.path.realpath(str(workspace))


# ── 工作流库单写者（#2 启动检查）─────────────────────────────────────────


def _wire_marker_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把「运行目录」指到 tmp：`backend.log` 的父级的父级（= resolve_log_dir() 父级）。"""
    marker_dir = tmp_path / "run"
    marker_dir.mkdir()
    log_file = marker_dir / "logs" / "backend.log"
    log_file.parent.mkdir()
    monkeypatch.setattr(instance_guard, "current_log_file", lambda: log_file)
    return marker_dir


def _wire_library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    library = tmp_path / "library"
    library.mkdir()
    monkeypatch.setenv("COMFYUI_WORKFLOW_DIR", str(library))
    return library


def _write_owner_marker(
    marker_dir: Path, library: Path, pid: int
) -> Path:
    marker_path = instance_guard.workflow_library_marker_path(library, marker_dir)
    assert marker_path is not None
    marker_path.write_text(
        json.dumps(
            {
                "pid": pid,
                "library": instance_guard.workflow_library_identity(library),
                "startedAt": 1,
            }
        ),
        encoding="utf-8",
    )
    return marker_path


def _write_raw_owner_marker(marker_dir: Path, library: Path, raw_pid: str) -> Path:
    """pid 字面量可控的标记（`1e400` 这类科学计数法没法经 `json.dumps(float)` 产出）。"""
    marker_path = instance_guard.workflow_library_marker_path(library, marker_dir)
    marker_path.write_text(
        '{"pid": %s, "library": %s, "startedAt": 1}'
        % (raw_pid, json.dumps(instance_guard.workflow_library_identity(library))),
        encoding="utf-8",
    )
    return marker_path


def test_单进程零噪音(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """同一进程两次启动检查 ⇒ 两次都不告警（第二次看见自己的 pid）。"""
    _wire_marker_dir(tmp_path, monkeypatch)
    _wire_library(tmp_path, monkeypatch)

    with caplog.at_level(logging.WARNING, logger="server.instance_guard"):
        first = instance_guard.check_workflow_library_single_writer()
        second = instance_guard.check_workflow_library_single_writer()

    assert first.status == "first-owner"
    assert second.status == "same-process"
    assert not [record for record in caplog.records if "工作流库" in record.getMessage()]


@pytest.mark.parametrize(
    ("process_status", "expected_status", "should_warn"),
    [
        ("alive", "shared", True),
        # ★ unknown 必须算「有人」：问不出死活时告警是安全方向（漏报才是事故）。
        ("unknown", "shared", True),
        ("dead", "stale-owner", False),
    ],
)
def test_进程三态处置(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    process_status: str,
    expected_status: str,
    should_warn: bool,
) -> None:
    marker_dir = _wire_marker_dir(tmp_path, monkeypatch)
    library = _wire_library(tmp_path, monkeypatch)
    _write_owner_marker(marker_dir, library, pid=424242)
    monkeypatch.setattr(instance_guard, "_process_status", lambda pid: process_status)

    with caplog.at_level(logging.WARNING, logger="server.instance_guard"):
        result = instance_guard.check_workflow_library_single_writer()

    assert result.status == expected_status
    messages = [record.getMessage() for record in caplog.records]
    if should_warn:
        assert any("工作流库" in message and "424242" in message for message in messages), (
            "另一个活进程（或问不出死活）持有同一个库目录时必须有一句可读警告"
        )
    else:
        assert not [message for message in messages if "工作流库" in message], (
            "死 pid 的陈标记不许造成假警告"
        )


@pytest.mark.parametrize(
    ("raw_pid", "parsed_pid"),
    [
        # JSON 的 1e400 经 json.loads 变 inf：`int(inf)` 抛 OverflowError，
        # 曾让启动检查裸崩（P-77 的红格）。
        ("1e400", float("inf")),
        # 非整数 float 不许被 `int()` 截成 2（截断＝把一个坏数据问成另一个进程）。
        ("2.9", 2.9),
        # 字符串不许走 `int("12")` 变成 pid 12（docstring 的口径是类型收窄）。
        ('"12"', "12"),
        # bool 是 int 的子类，但 `true` 不是 pid。
        ("true", True),
    ],
)
def test_坏pid标记_启动检查不崩_按unknown处置(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    raw_pid: str,
    parsed_pid: Any,
) -> None:
    """标记里的坏 pid ⇒ 启动检查**不崩**、按 unknown（＝「有人」）处置、留 warning。"""
    marker_dir = _wire_marker_dir(tmp_path, monkeypatch)
    library = _wire_library(tmp_path, monkeypatch)
    marker_path = _write_raw_owner_marker(marker_dir, library, raw_pid)
    assert instance_guard._read_marker(marker_path)["pid"] == parsed_pid, (
        "前提：标记读回来必须是这格坏数据的真身（1e400 ⇒ inf）"
    )

    def _must_not_probe(value: Any) -> str:
        raise AssertionError(f"坏 pid {value!r} 不许交给共享判活")

    monkeypatch.setattr(instance_guard, "process_status", _must_not_probe)

    with caplog.at_level(logging.WARNING, logger="server.instance_guard"):
        result = instance_guard.check_workflow_library_single_writer()

    assert result.status == "shared", "unknown 必须算「有人」（安全方向：漏报才是事故）"
    messages = [record.getMessage() for record in caplog.records]
    assert any("pid" in message for message in messages), "坏 pid 必须留 warning，不许静默"
    assert any("工作流库" in message for message in messages)


@pytest.mark.parametrize(
    "pid",
    [
        pytest.param(2.9, id="非整数float"),
        pytest.param(float("inf"), id="inf"),
        pytest.param(float("-inf"), id="-inf"),
        pytest.param(float("nan"), id="nan"),
        pytest.param("12", id="字符串"),
        pytest.param(True, id="bool-true"),
        pytest.param(False, id="bool-false"),
        pytest.param(None, id="none"),
        pytest.param([], id="列表"),
    ],
)
def test_非整数pid一律unknown且记warning(
    caplog: pytest.LogCaptureFixture, pid: Any
) -> None:
    """收窄口径：只收真整数与整数值 float；其余一律 unknown＋warning（不静默、不转换）。"""
    with caplog.at_level(logging.WARNING, logger="server.instance_guard"):
        assert instance_guard._process_status(pid) == "unknown"
    assert [record for record in caplog.records if "pid" in record.getMessage()], (
        "落 unknown 必须说明原因，不许静默"
    )


@pytest.mark.parametrize("pid", [-1, 0])
def test_非正pid照原口径判dead(monkeypatch: pytest.MonkeyPatch, pid: int) -> None:
    """`pid<=0` ⇒ dead（坏数据按陈旧处理；不给它刷「另一个活进程」假警报）。"""

    def _must_not_probe(value: Any) -> str:
        raise AssertionError("非正 pid 不许进共享判活")

    monkeypatch.setattr(instance_guard, "process_status", _must_not_probe)
    assert instance_guard._process_status(pid) == "dead"


def test_超大pid交给共享范围闸折unknown(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """`2**40` 是合法整数但超出 DWORD：由 `canvas.process_status` 的范围闸折 unknown。"""
    with caplog.at_level(logging.WARNING):
        assert instance_guard._process_status(2**40) == "unknown"
    assert [record for record in caplog.records if "pid" in record.getMessage()], (
        "范围闸折 unknown 时共享助手会留 warning"
    )


def test_正常pid交共享助手判活(monkeypatch: pytest.MonkeyPatch) -> None:
    probed: list[int] = []

    def _probe(pid: int) -> str:
        probed.append(pid)
        return "alive"

    monkeypatch.setattr(instance_guard, "process_status", _probe)
    assert instance_guard._process_status(4242) == "alive"
    assert probed == [4242]


def test_整数值float按int交共享助手(monkeypatch: pytest.MonkeyPatch) -> None:
    """`4242.0` 是「整数值 float」⇒ 收成 int 后走既有路径（不是 unknown）。"""
    probed: list[Any] = []

    def _probe(pid: Any) -> str:
        probed.append(pid)
        return "dead"

    monkeypatch.setattr(instance_guard, "process_status", _probe)
    assert instance_guard._process_status(4242.0) == "dead"
    assert probed == [4242]
    assert type(probed[0]) is int, "整数值 float 要转成 int 再交出去，别把 float 漏下去"


@pytest.mark.skipif(sys.platform != "win32", reason="P-74 的 Windows 分支专属")
def test_Windows判活不调os_kill_且本进程判活(os_kill_tripwire: Any) -> None:
    """★ 真断言（tripwire，不是 grep 源码）：启动守卫判活若退回 `os.kill(pid, 0)`，
    这里当场 `AssertionError`；`kill_calls` 必须为空。

    Why 钉：`_process_status` 是第三个同源点——它曾在 Windows 上对活 pid 调
    `os.kill(pid, 0)`（signal 0 == CTRL_C_EVENT，P-74）。
    """
    assert instance_guard._process_status(os.getpid()) == "alive"
    assert os_kill_tripwire.kill_calls == []


def test_不同库目录互不告警(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    marker_dir = _wire_marker_dir(tmp_path, monkeypatch)
    library_a = tmp_path / "library-a"
    library_b = tmp_path / "library-b"
    library_a.mkdir()
    library_b.mkdir()
    _write_owner_marker(marker_dir, library_a, pid=424242)
    monkeypatch.setattr(instance_guard, "_process_status", lambda pid: "alive")
    monkeypatch.setenv("COMFYUI_WORKFLOW_DIR", str(library_b))

    with caplog.at_level(logging.WARNING, logger="server.instance_guard"):
        result = instance_guard.check_workflow_library_single_writer()

    assert result.status == "first-owner"
    assert not [record for record in caplog.records if "工作流库" in record.getMessage()]


def test_标记文件不以json结尾(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """标记不能落成 `.json`：`list_workflows` 只收 `.json`，那会让整条列表 500。"""
    marker_dir = _wire_marker_dir(tmp_path, monkeypatch)
    _wire_library(tmp_path, monkeypatch)

    result = instance_guard.check_workflow_library_single_writer()

    # 只数标记形状（`run/logs/` 是 `_wire_marker_dir` 自己建的日志目录，不是标记）
    names = sorted(
        path.name for path in marker_dir.iterdir() if path.name.endswith(".owner")
    )
    assert result.marker_path is not None
    assert names == [result.marker_path.name]
    assert names[0].startswith("workflow-library-")
    assert names[0].endswith(".owner")
    assert not names[0].endswith(".json")


def test_库目录不存在_不建目录也不写标记(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """库目录不在 ⇒ 什么都不做：**不许为写标记而 mkdir 库目录**。"""
    marker_dir = _wire_marker_dir(tmp_path, monkeypatch)
    missing = tmp_path / "not-yet-created"
    monkeypatch.setenv("COMFYUI_WORKFLOW_DIR", str(missing))

    result = instance_guard.check_workflow_library_single_writer()

    assert result.status == "library-missing"
    assert not missing.exists(), "写标记不许把库目录顺手建出来"
    assert [p for p in marker_dir.iterdir() if p.name.endswith(".owner")] == []


def test_没有运行目录就不写标记(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """日志链没起来、也没点名 `STARDUST_LOG_DIR` ⇒ 与崩溃判定同一口径：不猜落点、不写。"""
    library = _wire_library(tmp_path, monkeypatch)
    monkeypatch.setattr(instance_guard, "current_log_file", lambda: None)
    monkeypatch.delenv("STARDUST_LOG_DIR", raising=False)

    result = instance_guard.check_workflow_library_single_writer()

    assert result.status == "run-dir-unknown"
    assert result.marker_path is None
    assert not (tmp_path / "run").exists()
    assert library.is_dir(), "库目录本身不受影响"


# ── 接进 entry.main（取锁窗口 / 放锁 / 拒启）──────────────────────────────


def _working_app(workspace_dir: Path) -> Any:
    service = SimpleNamespace(workspace_dir=workspace_dir, vault=object())
    return SimpleNamespace(state=SimpleNamespace(canvas_service=service))


def test_main_拿不到锁_拒启_退出码3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    labels: list[str] = []

    def _busy(workspace_dir: Path) -> Any:
        raise instance_guard.WorkspaceInstanceBusyError(
            "工作区已被另一个网关进程占用：%s（持有者 pid=4242，锁文件 lock）" % workspace_dir
        )

    monkeypatch.setattr(entry, "_configure_logging", lambda: labels.append("configure"))
    monkeypatch.setattr(entry, "shutdown_logging", lambda: labels.append("shutdown_logging"))
    monkeypatch.setattr(entry, "acquire_workspace_lock", _busy)

    with caplog.at_level(logging.ERROR, logger="server.entry"):
        with pytest.raises(SystemExit) as excinfo:
            entry.main(tmp_path)

    assert excinfo.value.code == 3, "第二个实例的退出码必须稳定且非零"
    assert "工作区已被另一个网关进程占用" in caplog.text
    assert labels == ["configure", "shutdown_logging"], (
        "拒启前必须把日志链排空（否则那行人话留在队列里没落盘）"
    )


def test_main_锁覆盖整个启动到收尾(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """取锁在 create_app 之前、放锁在 finally（含 shutdown_logging）之后。"""
    labels: list[Any] = []
    handle = object()
    app = _working_app(tmp_path / "workspace")

    def _acquire(workspace_dir: Path) -> Any:
        labels.append(("acquire", workspace_dir))
        return handle

    monkeypatch.setattr(entry, "_configure_logging", lambda: labels.append("configure"))
    monkeypatch.setattr(entry, "acquire_workspace_lock", _acquire)
    monkeypatch.setattr(
        entry, "release_workspace_lock", lambda got: labels.append(("release", got is handle))
    )
    # 崩溃三跳不参与本用例：没有日志落点 ⇒ 整组跳过（与 test_crash_watch_wiring 同口径）。
    monkeypatch.setattr(entry, "current_log_file", lambda: None)
    monkeypatch.setattr(
        entry, "check_workflow_library_single_writer", lambda: labels.append("workflow-check")
    )
    monkeypatch.setattr(
        entry,
        "create_app",
        lambda canvas_path, **kwargs: (labels.append(("create_app", canvas_path)), app)[1],
    )
    monkeypatch.setattr(entry, "install_web_serving", lambda got: labels.append("install_web"))
    monkeypatch.setattr(
        entry, "start_workspace_watcher", lambda got: labels.append("start_watcher")
    )
    monkeypatch.setattr(entry, "boot_workspace", lambda got: labels.append("boot_workspace"))
    monkeypatch.setattr(entry, "install_shutdown_handlers", lambda: labels.append("signals"))
    monkeypatch.setattr(
        entry, "uvicorn", SimpleNamespace(run=lambda *a, **k: labels.append("uvicorn.run"))
    )
    monkeypatch.setattr(
        entry, "dispose_workspace_watcher", lambda: labels.append("dispose_watcher")
    )
    monkeypatch.setattr(entry, "shutdown_workspace", lambda: labels.append("shutdown_workspace"))
    monkeypatch.setattr(entry, "shutdown_logging", lambda: labels.append("shutdown_logging"))

    entry.main(tmp_path)

    assert labels[0] == "configure"
    assert labels[1][0] == "acquire"
    assert labels[1][1] == tmp_path.parent, "锁键取的是 canvas.json 的父目录（工作区身份）"
    assert labels[2] == "workflow-check"
    assert ("create_app", tmp_path) in labels
    assert labels.index(("create_app", tmp_path)) > labels.index(labels[1]), "取锁必须早于建 app"
    assert labels[-1] == ("release", True), "放锁必须是整个 main 的最后一步"

    order = [label for label in labels if isinstance(label, str)]
    assert order == [
        "configure",
        "workflow-check",
        "install_web",
        "start_watcher",
        "boot_workspace",
        "signals",
        "uvicorn.run",
        "dispose_watcher",
        "shutdown_workspace",
        "shutdown_logging",
    ]


def test_main_起服务抛了也放锁(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    labels: list[str] = []
    handle = object()
    app = _working_app(tmp_path / "workspace")

    monkeypatch.setattr(entry, "_configure_logging", lambda: None)
    monkeypatch.setattr(entry, "acquire_workspace_lock", lambda workspace_dir: handle)
    monkeypatch.setattr(
        entry, "release_workspace_lock", lambda got: labels.append("release")
    )
    monkeypatch.setattr(entry, "current_log_file", lambda: None)
    monkeypatch.setattr(entry, "check_workflow_library_single_writer", lambda: None)
    monkeypatch.setattr(entry, "create_app", lambda canvas_path, **kwargs: app)
    monkeypatch.setattr(entry, "install_web_serving", lambda got: None)
    monkeypatch.setattr(entry, "start_workspace_watcher", lambda got: None)
    monkeypatch.setattr(entry, "boot_workspace", lambda got: None)
    monkeypatch.setattr(entry, "install_shutdown_handlers", lambda: {})
    monkeypatch.setattr(
        entry,
        "uvicorn",
        SimpleNamespace(run=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("端口被占了"))),
    )
    monkeypatch.setattr(entry, "dispose_workspace_watcher", lambda: None)
    monkeypatch.setattr(entry, "shutdown_workspace", lambda: None)
    monkeypatch.setattr(entry, "shutdown_logging", lambda: None)

    with pytest.raises(RuntimeError, match="端口被占了"):
        entry.main(tmp_path)

    assert labels == ["release"], "create_app 之后任何一步抛了，锁都必须放掉"


def test_main_建app失败也放锁(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    labels: list[str] = []
    handle = object()

    monkeypatch.setattr(entry, "_configure_logging", lambda: None)
    monkeypatch.setattr(entry, "acquire_workspace_lock", lambda workspace_dir: handle)
    monkeypatch.setattr(
        entry, "release_workspace_lock", lambda got: labels.append("release")
    )
    monkeypatch.setattr(entry, "current_log_file", lambda: None)
    monkeypatch.setattr(entry, "check_workflow_library_single_writer", lambda: None)
    monkeypatch.setattr(
        entry,
        "create_app",
        lambda canvas_path, **kwargs: (_ for _ in ()).throw(RuntimeError("库起不来")),
    )

    with pytest.raises(RuntimeError, match="库起不来"):
        entry.main(tmp_path)

    assert labels == ["release"], (
        "create_app 就在写工作区（建目录/开库/迁移）——它抛了也必须放锁"
    )
