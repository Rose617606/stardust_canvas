r"""真进程验收：启动守卫两件（#3 工作区双实例挡板 / #2 工作流库单写者启动检查）。

## 为什么必须走真进程

两件都只在 `entry.main` 上挂；而且判据本身是**跨进程**的：

- 工作区锁的"第二个实例被拒"只有真起两个进程才看得见（同进程是重入放行）；
- 工作流库的"第二个进程有警告"只有两个活进程先后启动才成立（同进程看见的是自己的 pid，
  按设计零噪音）。

## 与 `tests/integration/conftest.py` 的分工（**不改它的定义**）

就绪的服务一律走共享夹具 `server_factory`；「预期被拒」的那一发不能走它——它会
`_wait_ready` 并因进程提前退出而判红。所以本文件自带一个**只在本文件使用**的
`_spawn_expected_refusal`：同样的 bootstrap、同样的环境隔离、动态端口（`bind(0)`），
只是不轮询就绪。

## 判据（逐条对应用户 2026-10-17 拍板）

| 用例 | 判据 |
|---|---|
| `test_同工作区第二实例被拒` | 第二进程退出码 **3**，stderr 有一句人话并带持有者 pid；第一个仍健康 |
| `test_不同工作区并行` | 两个工作区各自就绪（锁键按工作区隔离） |
| `test_杀进程后同工作区能重开` | `kill()` 不跑钩子 ⇒ 锁文件残留，但 OS 句柄随进程死释放，第二发仍能就绪 |
| `test_切换工作区_旧锁放新锁取` | 目标被别人持有 ⇒ 409；杀掉别人再切 ⇒ 200；切走后旧工作区可再开、新工作区被本进程挡住 |
| `test_工作流库_两进程串行第二有警告` | 第二进程日志里有一句可读警告（含第一进程 pid）；第一进程零噪音；标记不是 `.json` |
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[2]
_STARTUP_TIMEOUT_SECONDS = 120.0

# 与 `conftest.py` 的同名助手同一语义（本文件自带副本：避免 pytest 的 `conftest`
# 模块名在不同目录间撞名）。Why 不钉仓内 `.venv`：那份解释器可能只是文档闸的
# 精简环境（3.14 且缺 fastapi/click），真进程会在 Popen 处结构性失败。
_SUBPROCESS_PYTHON_ENV = "STARDUST_INTEGRATION_PYTHON"


def _subprocess_python() -> str:
    """子进程用的 Python 解释器：env 覆盖优先，默认当前测试解释器。"""
    override = os.environ.get(_SUBPROCESS_PYTHON_ENV)
    if override:
        override_path = Path(override)
        # 显式覆盖给错路径时立刻报清楚，别让子进程以 FileNotFoundError 糊掉
        if not override_path.is_file():
            raise RuntimeError(
                f"{_SUBPROCESS_PYTHON_ENV} 指向的解释器不存在: {override_path}"
            )
        return str(override_path)
    return sys.executable

BUSY_MESSAGE_MARKER = "工作区已被另一个网关进程占用"
WORKFLOW_WARNING_MARKER = "正被另一个网关进程使用"
REFUSED_EXIT_CODE = 3


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _read_log_tail(log_path: Path, lines: int = 200) -> str:
    """读子进程 stdout/stderr 日志尾巴：**逐行**先 UTF-8、失败回退 GBK。

    Why 两种编码并存：子进程的 `logging` 文件 handler 写 UTF-8（`logging_setup`），
    而 StreamHandler 走系统 locale——中文 Windows ＝ cp936。按整文件选一种编码会让
    另一半变乱码；逐行试才两头都对。
    """
    try:
        raw = log_path.read_bytes()
    except OSError:
        return f"<日志读不到: {log_path}>"
    decoded: list[str] = []
    for line in raw.splitlines():
        try:
            decoded.append(line.decode("utf-8"))
        except UnicodeDecodeError:
            decoded.append(line.decode("gbk", errors="replace"))
    return "\n".join(decoded[-lines:])


@dataclass
class _RefusedServer:
    process: subprocess.Popen[bytes]
    workspace: Path
    log_path: Path

    def log_tail(self, lines: int = 200) -> str:
        return _read_log_tail(self.log_path, lines)


def _spawn_expected_refusal(
    workspace: Path, log_name: str, extra_env: dict[str, str]
) -> _RefusedServer:
    """起一个**预期会自己退出**的实例（不轮询就绪；只用于拒启用例）。"""
    port = _free_port()
    env = os.environ.copy()
    env.setdefault("STARDUST_DATA_DIR", str(workspace.parent / "hub"))
    # 写者栅栏身份不配（与共享夹具同一口径：清掉继承值防空转的外层环境带进来）
    env.pop("STARDUST_WORKSPACE_INSTANCE_ID", None)
    env.pop("STARDUST_WORKSPACE_GENERATION", None)
    # 子进程 stdout/stderr 统一 UTF-8：默认 locale（cp936）下"先试 UTF-8"会把某些
    # GBK 字节序列误判成合法 UTF-8（解出乱码而不抛），断言就找不到中文了。
    env["PYTHONIOENCODING"] = "utf-8"
    env.update(extra_env)
    log_path = workspace / log_name
    bootstrap = (
        "from pathlib import Path; "
        "from server.entry import main; "
        f"main(Path(r'{workspace / 'canvas.json'}'), port={port})"
    )
    with open(log_path, "wb") as log_file:
        process = subprocess.Popen(
            [_subprocess_python(), "-c", bootstrap],
            cwd=str(REPO_ROOT),
            env=env,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
    return _RefusedServer(process, workspace, log_path)


def _log_env(tmp_path: Path, tag: str) -> dict[str, str]:
    """每个进程一份日志目录：互不抢 `backend.log`。
    父级共用一处 ⇒ 工作流库标记落点（`resolve_log_dir()` 的父级）也共用。"""
    return {"STARDUST_LOG_DIR": str(tmp_path / f"logs-{tag}")}


def test_同工作区第二实例被拒(tmp_path: Path, server_factory) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    first = server_factory(workspace, extra_env=_log_env(tmp_path, "first"))

    second = _spawn_expected_refusal(
        workspace, "second-instance.log", _log_env(tmp_path, "second")
    )
    exit_code = second.process.wait(timeout=_STARTUP_TIMEOUT_SECONDS)

    assert exit_code == REFUSED_EXIT_CODE, (
        f"第二实例的退出码必须稳定为 {REFUSED_EXIT_CODE}；实际 {exit_code}\n"
        f"{second.log_tail()}"
    )
    log = second.log_tail(400)
    assert BUSY_MESSAGE_MARKER in log, f"拒启必须是一句人话：\n{log}"
    # ★ 持有者 pid 取锁文件载荷里的真 pid：Windows venv 的 `python.exe` 是启动器，
    # `first.process.pid` 是启动器、不是持有锁的那个解释器。
    with open(
        workspace / ".stardust" / "workspace-guard.lock", "rb", buffering=0
    ) as lock_stream:
        holder_pid = json.loads(lock_stream.read(512).decode("utf-8").strip())["pid"]
    assert str(holder_pid) in log, f"人话里要带持有者 pid（{holder_pid}）：\n{log}"

    # 第一个实例完全不受影响（拒启发生在它建 app 之前之后都无所谓，但服务必须还活着）
    with first.client() as client:
        assert client.get("/api/canvas").status_code == 200


def test_不同工作区并行(tmp_path: Path, server_factory) -> None:
    one = tmp_path / "one"
    two = tmp_path / "two"
    one.mkdir()
    two.mkdir()

    first = server_factory(one, extra_env=_log_env(tmp_path, "one"))
    second = server_factory(two, extra_env=_log_env(tmp_path, "two"))

    with first.client() as client:
        assert client.get("/api/canvas").status_code == 200
    with second.client() as client:
        assert client.get("/api/canvas").status_code == 200


def test_杀进程后同工作区能重开(tmp_path: Path, server_factory) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    first = server_factory(workspace, extra_env=_log_env(tmp_path, "first"))
    # `kill()` = TerminateProcess：不跑任何关闭钩子 ⇒ 锁文件一定残留（孤儿锁现场）。
    first.kill()

    second = server_factory(workspace, extra_env=_log_env(tmp_path, "second"))
    with second.client() as client:
        assert client.get("/api/canvas").status_code == 200


def test_切换工作区_旧锁放新锁取(tmp_path: Path, server_factory) -> None:
    projects = tmp_path / "projects"
    one = projects / "one"
    two = projects / "two"
    one.mkdir(parents=True)
    two.mkdir(parents=True)
    projects_env = {"STARDUST_PROJECTS_DIR": str(projects)}

    first = server_factory(
        one, extra_env={**_log_env(tmp_path, "first"), **projects_env}
    )
    holder_of_two = server_factory(two, extra_env=_log_env(tmp_path, "holder"))

    # ① 目标被另一个进程持有 ⇒ 拒绝换绑，且旧工作区继续服役
    with first.client() as client:
        refused = client.post("/api/projects/switch", json={"dir": str(two)})
        assert refused.status_code == 409, refused.text
        body = refused.json()
        assert body["code"] == "PROJECT_SWITCH_FAILED"
        assert BUSY_MESSAGE_MARKER in body["message"], body

    # ② 杀掉持有者 ⇒ 同一个口再切就成
    holder_of_two.kill()
    with first.client() as client:
        switched = client.post("/api/projects/switch", json={"dir": str(two)})
        assert switched.status_code == 200, switched.text
        assert switched.json()["changed"] is True
        assert switched.json()["dir"] == str(two.resolve())

    # ③ 新锁已取：第三个实例打不开 two
    third = _spawn_expected_refusal(two, "third-on-two.log", _log_env(tmp_path, "third"))
    assert third.process.wait(timeout=_STARTUP_TIMEOUT_SECONDS) == REFUSED_EXIT_CODE, (
        third.log_tail()
    )

    # ④ 旧锁已放：原来的 one 可以被新实例打开
    reopened_one = server_factory(one, extra_env=_log_env(tmp_path, "reopened-one"))
    with reopened_one.client() as client:
        assert client.get("/api/canvas").status_code == 200


def test_工作流库_两进程串行第二有警告(tmp_path: Path, server_factory) -> None:
    library = tmp_path / "library"
    library.mkdir()
    shared_env = {"COMFYUI_WORKFLOW_DIR": str(library)}

    first_workspace = tmp_path / "ws-first"
    first_workspace.mkdir()
    # 两个进程都强制 stdout/stderr 为 UTF-8（同上：cp936 与"先试 UTF-8"会误判）。
    utf8_env = {"PYTHONIOENCODING": "utf-8"}
    first = server_factory(
        first_workspace, extra_env={**shared_env, **_log_env(tmp_path, "first"), **utf8_env}
    )

    # 串行：A 已就绪之后才起 B（同时启动会双双漏报——无 O_EXCL，登记在案）
    second_workspace = tmp_path / "ws-second"
    second_workspace.mkdir()
    second = server_factory(
        second_workspace, extra_env={**shared_env, **_log_env(tmp_path, "second"), **utf8_env}
    )

    # ★ 不用共享夹具的 `log_tail`（UTF-8 单一编码）：stderr 那半是 cp936，会乱码。
    second_log = _read_log_tail(second.log_path, 800)
    assert WORKFLOW_WARNING_MARKER in second_log, (
        "第二个进程必须有一句可读警告（只警告、不拒启）：\n" + second_log
    )
    # 同上：真 pid 在标记文件里（`Popen.pid` 是 venv 启动器）。
    owner_markers = [
        path
        for path in tmp_path.iterdir()
        if path.name.startswith("workflow-library-") and path.suffix == ".owner"
    ]
    assert owner_markers, "没找到工作流库标记文件"
    holder_pid = json.loads(owner_markers[0].read_text(encoding="utf-8"))["pid"]
    assert str(holder_pid) in second_log, (
        f"警告里要指出另一个进程的 pid（{holder_pid}）：\n{second_log}"
    )
    assert WORKFLOW_WARNING_MARKER not in _read_log_tail(first.log_path, 800), (
        "单进程启动必须零噪音（第一个进程不该告警）"
    )

    # 标记落点＝运行目录（本测试里两个进程共用 `tmp_path` 这一级），且不以 .json 结尾。
    markers = sorted(path for path in tmp_path.iterdir() if path.is_file())
    marker_names = [path.name for path in markers]
    assert any(name.startswith("workflow-library-") for name in marker_names), marker_names
    assert not [name for name in marker_names if name.endswith(".json")], (
        "标记不能落成 .json——list_workflows 会把它当工作流，整条列表 500"
    )
    assert any(name.endswith(".owner") for name in marker_names), marker_names
