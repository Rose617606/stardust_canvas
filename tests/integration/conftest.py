"""真进程集成测试基础设施（两轮审查记录用例的落地）。

## 为什么是「真进程」

单元/契约测试用 TestClient（进程内），测不到三样：

1. **真启动链**——`entry.main` 的 boot 四件 + `install_web_serving` 装配；
2. **跨进程盘面**——崩溃恢复（杀进程后重启，盘上状态才是事实）；
3. **真端口并发**——重入闸竞窗、归档阻塞这类时序问题。

本目录起**真 uvicorn 子进程**打真 HTTP。

## 运行方式

    PYTHONPATH=src <装齐依赖的 python> -m pytest tests/integration -v   # 在仓库根下

子进程用的解释器 = **跑 pytest 的这一个**（`sys.executable`），不再硬钉仓内
`.venv`（它可能只是文档闸的精简环境，缺 fastapi/click）。需要换别的解释器时，
设环境变量 `STARDUST_INTEGRATION_PYTHON=<python 路径>` 显式覆盖。

⚠️ 当前**全量 `pytest tests` 也会收集本目录**（约 +30-60s，起真进程）。
「默认排除」要加 pyproject 的 `addopts = -m 'not integration'`——该文件正被
并行会话占用（未提交改动），解冻后补。marker 已注册（`-m integration` 可筛选）。

## 隔离约定（并行会话安全）

- 每个服务用**空闲端口**（bind 0 自选，不撞 8001 的 demo）；
- 队列根 `STARDUST_DATA_DIR` 与工作区都在 `tmp_path` 下——不碰真机
  `~/StardustCanvas` 与用户工作区；
- 生成链的 ComfyUI 地址默认指向**测试自建的哑服务**（只 accept 不响应：
  后台任务钉在提交阶段，绝无云支出、绝无静默完成）——`_DumbTcpServer`；
- 不碰 `src/mcp_server/`（并行会话领地）。

## 杀进程的语义

`kill()` 走 `Process.kill()`（Windows = TerminateProcess，无优雅关闭）——
对 T-2 正是「崩溃」：不跑关闭扫、不 checkpoint、WAL 残留不清理，留给下次启动。
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_STARTUP_TIMEOUT_SECONDS = 120.0
_READY_POLL_SECONDS = 0.25

# Why 子进程解释器跟着「跑 pytest 的这一个」走：集成件起的是真服务进程，它要
# fastapi/uvicorn/click 等全套运行依赖；仓内 `.venv` 可能只是文档闸的精简环境
# （3.14 且缺件），硬钉它会让每条真进程用例在 Popen 处结构性失败。
# 需要指定解释器时用 env 显式覆盖，默认 `sys.executable`。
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


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "integration: 真进程集成测试（起 uvicorn 子进程，慢；见 tests/integration/conftest.py）",
    )


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class DumbTcpServer:
    """只 accept、不响应的 TCP 服务——假 ComfyUI。

    Why 需要它：把生成链的后台任务**钉在提交阶段**（HTTP 请求发出后永远等
    响应）。重入闸/并发类用例若让后台任务立刻失败退出（如 127.0.0.1:9 的
    connection refused，毫秒级），`running` 表会被清空——第二发就能合法过闸，
    用例假绿。挂着不响应 ⇒ `running` 保持 ⇒ 并发语义可确定断言。
    """

    def __init__(self) -> None:
        self._server = socket.socket()
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server.bind(("127.0.0.1", 0))
        self._server.listen(16)
        self.port = int(self._server.getsockname()[1])
        self._connections: list[socket.socket] = []
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()

    def _accept_loop(self) -> None:
        while True:
            try:
                connection, _ = self._server.accept()
            except OSError:
                return  # close() 后 accept 抛错 —— 正常收场
            self._connections.append(connection)  # 收下不回，挂着

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def close(self) -> None:
        for connection in self._connections:
            try:
                connection.close()
            except OSError:
                pass
        self._server.close()


class ManagedServer:
    """一个跑在子进程里的真服务。"""

    def __init__(
        self, process: subprocess.Popen[bytes], port: int, workspace: Path, log_path: Path
    ) -> None:
        self.process = process
        self.port = port
        self.workspace = workspace
        self.log_path = log_path

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def client(self) -> httpx.Client:
        return httpx.Client(base_url=self.base_url, timeout=30.0)

    def kill(self) -> None:
        """崩溃式终止（对 T-2 就是「崩溃」本身；非 T-2 用例也用它收场）。"""
        if self.process.poll() is None:
            self.process.kill()
        try:
            self.process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            pass

    def request_graceful_shutdown(self, *, nonce: str, timeout: float = 30.0) -> int:
        """经生产关闭口（`POST /api/internal/shutdown`）优雅退出，返回进程退出码。

        Why 走这条口而不是自己发 CTRL_BREAK：Windows 上 `os.kill(pid, CTRL_BREAK_EVENT)`
        要求子进程以 `CREATE_NEW_PROCESS_GROUP` 起（本夹具没起）；而这条口正是桌面壳
        退出时走的生产路径（P-129，`server/routers/internal_shutdown.py`）——用它才
        是「真机怎么退，用例就怎么退」。

        Why 吞掉 POST 的传输错：进程一旦受理就可能在回包前开始关闭连接；
        **退出本身**才是判据，回包不是。
        """
        try:
            with self.client() as client:
                client.post(
                    "/api/internal/shutdown",
                    headers={"X-Gateway-Nonce": nonce},
                    timeout=10.0,
                )
        except httpx.HTTPError:
            pass
        try:
            return self.process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.kill()
            raise AssertionError(
                f"优雅退出请求后 {timeout:.0f}s 进程仍未退出——日志尾：\n"
                f"{self.log_tail(lines=120)}"
            ) from None

    def log_tail(self, lines: int = 40) -> str:
        try:
            content = self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return f"<日志读不到: {self.log_path}>"
        return "\n".join(content.splitlines()[-lines:])


@pytest.fixture
def dumb_comfyui():
    """假 ComfyUI（见 DumbTcpServer 的 Why）。"""
    server = DumbTcpServer()
    yield server
    server.close()


@pytest.fixture
def server_factory(tmp_path: Path):
    """起真服务的工厂。默认把 ComfyUI 指到哑服务（钉住后台任务）。"""
    servers: list[ManagedServer] = []
    counter = {"n": 0}
    dumb_default = DumbTcpServer()

    def _start(
        workspace: Path,
        *,
        comfyui_base_url: str | None = None,
        extra_env: dict[str, str] | None = None,
    ) -> ManagedServer:
        counter["n"] += 1
        port = _free_port()
        env = os.environ.copy()
        env["STARDUST_DATA_DIR"] = str(tmp_path / "hub")
        env["COMFYUI_BASE_URL"] = comfyui_base_url or dumb_default.base_url
        # 写者栅栏身份不配（缺省关闭）；清掉继承值防空转的外层环境带进来
        env.pop("STARDUST_WORKSPACE_INSTANCE_ID", None)
        env.pop("STARDUST_WORKSPACE_GENERATION", None)
        if extra_env:
            env.update(extra_env)
        log_path = workspace / f"it-server-{counter['n']}.log"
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
        server = ManagedServer(process, port, workspace, log_path)
        _wait_ready(server)
        servers.append(server)
        return server

    yield _start
    dumb_default.close()
    for server in servers:
        server.kill()


def _wait_ready(server: ManagedServer) -> None:
    """轮询 `GET /api/canvas` 直到 200；超时把服务日志尾巴抛出来排障。"""
    deadline = time.monotonic() + _STARTUP_TIMEOUT_SECONDS
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        if server.process.poll() is not None:
            raise AssertionError(
                f"服务进程提前退出（code={server.process.returncode}）——日志尾：\n"
                f"{server.log_tail()}"
            )
        try:
            with httpx.Client(timeout=5.0) as probe:
                response = probe.get(f"{server.base_url}/api/canvas")
            if response.status_code == 200:
                return
            last_error = AssertionError(f"就绪探针回 {response.status_code}: {response.text[:200]}")
        except httpx.HTTPError as error:
            last_error = error
        time.sleep(_READY_POLL_SECONDS)
    raise AssertionError(
        f"服务 {_STARTUP_TIMEOUT_SECONDS}s 内未就绪（{last_error}）——日志尾：\n"
        f"{server.log_tail()}"
    )
