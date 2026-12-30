r"""P-117 接缝：网关持锁时 `export-zip` 必须把 `workspace-guard.lock` 排除出包。

## 这条证什么（真栈，不是推测）

真栈行为：`server.entry.main` 启动即在工作区根持有
`.stardust/workspace-guard.lock`（`server/instance_guard.py` 的
`acquire_workspace_lock`，OS 文件句柄锁；Windows 锁区在第 1024 字节）。
`canvas/archive_bundler.py` 的导出收集器 `collect_files` 走 `is_excluded`，
排除判据 = `EXCLUDED_NAMES` / `EXCLUDED_SUBPATHS` / `EXPORT_LIVE_ONLY_SUBPATHS`
＋ `EXPORT_RUNTIME_ONLY_SUBPATHS`（＝`canvas/workspace_guard_paths.py` 的
`WORKSPACE_GUARD_LOCK_SUBPATHS`）——锁文件靠这一条被排除；该表若漏了它，
Windows 上打包归档读被锁字节区就吃 `PermissionError [Errno 13]` ⇒ `export-zip` 返回 500；只要网关在跑，整条归档族被阻塞。

这条测试是**整栈接缝**格：起真 `server.entry.main` 子进程（真入口、真 HTTP、真磁盘
临时工作区、空闲端口），等它就绪（此刻工作区锁已在子进程手里），再调
`POST /api/projects/archive/export-zip`。

## 本条钉什么（红测契约）

1. 响应 **200**；
2. 响应里的 `filePath` 是合法 zip（`zipfile.ZipFile` 能打开）；
3. 包内含项目文件 `canvas.json`；
4. 包内**不含** `workspace-guard.lock`（任何层级都不许出现）。

排除表漏掉锁文件时本条应红：路由 500，消息里带
`PermissionError [Errno 13]`。

## 为什么必须真进程

`create_app` 本身**不取**工作区锁——锁在 `entry.main`（`main` 的第一跳），
进程内 `TestClient` 起不出"网关持锁"这个状态。只有真入口子进程能复现。

## 隔离

- 工作区、日志、数据目录、导出目的地全在 `tmp_path`；
- 端口用空闲回环端口（bind 0），不撞本机服务；
- 子进程 env 里的 `STARDUST_*` 全部清掉再显式给值（不继承开发机残留）；
- 收尾：terminate + wait（超时 kill），再证端口不再可连；零后台进程。
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import httpx

# ── 路径与入口 ──────────────────────────────────────────────────────────

# 本文件位于 <repo>/tests/seam/ ⇒ parents[2] = <repo>。
MINIMAX_ROOT: Final[Path] = Path(__file__).resolve().parents[2]

# ── 契约字面量（与路由器/守卫同源；刻意不 import，保持真进程边界）────────

EXPORT_ZIP_PATH: Final = "/api/projects/archive/export-zip"
READY_PROBE_PATH: Final = "/api/canvas"

WORKSPACE_DIR_NAME: Final = "ws"
CANVAS_FILE_NAME: Final = "canvas.json"
PROJECT_FILE_NAME: Final = CANVAS_FILE_NAME
LOCK_RELATIVE_PATH: Final = Path(".stardust") / "workspace-guard.lock"
LOCK_FILE_BASENAME: Final = "workspace-guard.lock"

HTTP_OK: Final = 200
HTTP_TIMEOUT_SECONDS: Final = 30.0
STARTUP_TIMEOUT_SECONDS: Final = 120.0
READY_POLL_SECONDS: Final = 0.25
TERMINATE_TIMEOUT_SECONDS: Final = 10.0
PORT_RELEASE_TIMEOUT_SECONDS: Final = 5.0
LOG_TAIL_LINES: Final = 80

# 子进程 env 常量（全部具名；不许在断言/调用处散写魔法串）。
ENV_STARDUST_PREFIX: Final = "STARDUST_"
ENV_STARDUST_DATA_DIR: Final = "STARDUST_DATA_DIR"
ENV_STARDUST_ASSET_CENTER_DIR: Final = "STARDUST_ASSET_CENTER_DIR"
ENV_STARDUST_LOG_DIR: Final = "STARDUST_LOG_DIR"
ENV_STARDUST_WEB_DIST_DIR: Final = "STARDUST_WEB_DIST_DIR"
ENV_PYTHONPATH: Final = "PYTHONPATH"
ENV_PYTHONUNBUFFERED: Final = "PYTHONUNBUFFERED"
SRC_DIR_NAME: Final = "src"


# ── 真进程夹具 ──────────────────────────────────────────────────────────


@dataclass(slots=True)
class GatewayProcess:
    """一个跑在子进程里的真网关及其盘面坐标。"""

    process: subprocess.Popen[bytes]
    port: int
    workspace: Path
    log_path: Path

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def log_tail(self, lines: int = LOG_TAIL_LINES) -> str:
        """读子进程 stdout/stderr 尾巴（失败时给人话，不给人猜）。"""
        try:
            raw = self.log_path.read_bytes()
        except OSError:
            return f"<日志读不到: {self.log_path}>"
        text = raw.decode("utf-8", errors="replace")
        return "\n".join(text.splitlines()[-lines:])

    def shutdown(self) -> None:
        """terminate + wait（超时 kill）；退出路径不许把子进程留在后台。"""
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=TERMINATE_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=TERMINATE_TIMEOUT_SECONDS)

    def assert_port_released(self) -> None:
        """退出后端口不再可连；不通过就带日志尾巴报错。"""
        deadline = time.monotonic() + PORT_RELEASE_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            try:
                with socket.create_connection(
                    ("127.0.0.1", self.port), timeout=0.25
                ):
                    pass
            except OSError:
                return
            time.sleep(READY_POLL_SECONDS)
        raise AssertionError(
            f"网关子进程已退出但 {self.base_url} 仍可连接；端口未释放\n"
            f"{self.log_tail()}"
        )


def _free_port() -> int:
    """让 OS 选一个空闲回环端口（不写死 8001，避免并行会话/本机服务冲突）。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _gateway_environment(case_dir: Path) -> dict[str, str]:
    """组装子进程 env：清掉继承的 `STARDUST_*`，只让本用例显式值生效。

    Why 全清：开发机上可能残留 `STARDUST_WORKSPACE_INSTANCE_ID` / 真实数据目录，
    带进子进程会让"临时工作区"名不副实（写者栅栏、日志落点、数据目录全漂）。
    """
    env = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith(ENV_STARDUST_PREFIX)
    }
    inherited_pythonpath = env.get(ENV_PYTHONPATH, "")
    env.update(
        {
            ENV_STARDUST_DATA_DIR: str(case_dir / "hub"),
            ENV_STARDUST_ASSET_CENTER_DIR: str(case_dir / "asset-center"),
            ENV_STARDUST_LOG_DIR: str(case_dir / "logs"),
            # 指向不存在的目录 ⇒ 不挂静态站（本条只走 API，装配面越干净越好）。
            ENV_STARDUST_WEB_DIST_DIR: str(case_dir / "no-web-dist"),
            # 显式给出包根：`-c` 的 cwd 已是项目根，但别让本测试依赖 cwd 的隐式行为。
            ENV_PYTHONPATH: str(MINIMAX_ROOT / SRC_DIR_NAME)
            + (os.pathsep + inherited_pythonpath if inherited_pythonpath else ""),
            ENV_PYTHONUNBUFFERED: "1",
        }
    )
    return env


def _seed_workspace(case_dir: Path) -> Path:
    """种最小工作区：`canvas.json` 是导出必须含的那个项目文件。"""
    workspace = case_dir / WORKSPACE_DIR_NAME
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / CANVAS_FILE_NAME).write_text(
        json.dumps(
            {"version": 1, "mode": "workflow", "nodes": [], "edges": []},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return workspace


def _wait_until_ready(gateway: GatewayProcess) -> None:
    """轮询 `GET /api/canvas` 直到 200；超时/早退把日志尾巴带进断言消息。

    Why 拿 `/api/canvas` 当就绪口：`entry.main` 的顺序是
    `acquire_workspace_lock → create_app → install_web_serving →
    start_workspace_watcher → boot_workspace → uvicorn.run`。该口回 200 时，
    **工作区锁已在子进程手里**（锁是 `main()` 的第一跳）。
    """
    deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
    last_error = "<尚未发出请求>"
    with httpx.Client(
        base_url=gateway.base_url,
        timeout=HTTP_TIMEOUT_SECONDS,
        # 回环请求不经过环境变量里的任何代理（真机代理会污染就绪判据）。
        trust_env=False,
    ) as client:
        while time.monotonic() < deadline:
            exit_code = gateway.process.poll()
            if exit_code is not None:
                raise AssertionError(
                    f"网关子进程启动即退出（exit={exit_code}）\n"
                    f"{gateway.log_tail()}"
                )
            try:
                response = client.get(READY_PROBE_PATH)
            except httpx.HTTPError as error:
                last_error = f"{type(error).__name__}: {error}"
            else:
                if response.status_code == HTTP_OK:
                    return
                last_error = (
                    f"就绪探针回 {response.status_code}: {response.text[:200]}"
                )
            time.sleep(READY_POLL_SECONDS)
    raise AssertionError(
        f"网关未在 {STARTUP_TIMEOUT_SECONDS}s 内就绪；最后错误={last_error}\n"
        f"{gateway.log_tail()}"
    )


@contextmanager
def running_gateway(tmp_path: Path) -> Iterator[GatewayProcess]:
    """起真 `server.entry.main` 子进程，就绪后交出；收尾杀进程并证端口释放。"""
    case_dir = tmp_path / "p117-export-zip"
    workspace = _seed_workspace(case_dir)

    if not (MINIMAX_ROOT / SRC_DIR_NAME / "server" / "entry.py").is_file():
        raise AssertionError(
            f"找不到真入口: {MINIMAX_ROOT / SRC_DIR_NAME / 'server' / 'entry.py'}"
        )

    port = _free_port()
    log_path = case_dir / "gateway.log"
    # 路径用 repr 拼进 `-c`：Windows 反斜杠不会在字符串字面量里被当转义。
    bootstrap = (
        "from pathlib import Path; "
        "from server.entry import main; "
        f"main(Path({str(workspace / CANVAS_FILE_NAME)!r}), port={port})"
    )
    env = _gateway_environment(case_dir)
    gateway: GatewayProcess | None = None
    try:
        with open(log_path, "wb") as log_file:
            process = subprocess.Popen(
                [sys.executable, "-c", bootstrap],
                cwd=str(MINIMAX_ROOT),
                env=env,
                stdout=log_file,
                stderr=subprocess.STDOUT,
            )
        gateway = GatewayProcess(
            process=process,
            port=port,
            workspace=workspace,
            log_path=log_path,
        )
        _wait_until_ready(gateway)
        try:
            yield gateway
        except BaseException:
            # Why 先杀再抛：断言红点时，清理失败不许盖住真正的红点。
            gateway.shutdown()
            raise
        else:
            gateway.shutdown()
            gateway.assert_port_released()
    finally:
        if gateway is not None:
            gateway.shutdown()
        shutil.rmtree(case_dir, ignore_errors=True)


# ── 判据 ────────────────────────────────────────────────────────────────


def _assert_zip_excludes_workspace_lock(
    zip_path: Path, *, response_text: str
) -> None:
    """合法 zip ＋ 内含项目文件 ＋ 不含工作区锁文件。"""
    with zipfile.ZipFile(zip_path) as archive:
        names = archive.namelist()

    assert PROJECT_FILE_NAME in names, (
        "导出包缺项目文件 "
        f"{PROJECT_FILE_NAME!r}；实际条目={names!r}；响应={response_text}"
    )

    lock_entries = [
        name
        for name in names
        if name == LOCK_FILE_BASENAME or name.endswith(f"/{LOCK_FILE_BASENAME}")
    ]
    assert lock_entries == [], (
        "导出包把网关运行时工作区锁打进去了（Windows 上这正是 "
        "PermissionError [Errno 13] 的来源）；实际条目="
        f"{lock_entries!r}；全部条目={names!r}"
    )


# ── 唯一一格：真入口持锁 → export-zip 200 → 包内无锁 ─────────────────────


def test_网关持锁时_export_zip_200_且包内无workspace_guard_lock(
    tmp_path: Path,
) -> None:
    """红测契约：网关在跑（工作区锁被持有）时，导出仍是 200 且包内无锁文件。

    排除表漏掉锁文件时本条应红：路由 500，消息带
    `PermissionError [Errno 13]`。
    """
    with running_gateway(tmp_path) as gateway:
        # 前置：锁文件真的躺在工作区里（`main()` 第一跳建的），否则本格测的
        # 不是"持锁时导出"这件事，直接判夹具失效。
        lock_path = gateway.workspace / LOCK_RELATIVE_PATH
        assert lock_path.is_file(), (
            "网关已就绪但工作区里没有 "
            f"{LOCK_RELATIVE_PATH.as_posix()}——锁夹具没生效，"
            f"工作区文件面={list(gateway.workspace.rglob('*'))!r}\n"
            f"{gateway.log_tail()}"
        )

        export_dir = tmp_path / "export-destination"
        export_path = export_dir / "project.zip"
        export_dir.mkdir(parents=True, exist_ok=True)

        with httpx.Client(
            base_url=gateway.base_url,
            timeout=HTTP_TIMEOUT_SECONDS,
            trust_env=False,
        ) as client:
            response = client.post(
                EXPORT_ZIP_PATH, json={"destPath": str(export_path)}
            )

        # 判据 1：200（未修复时这里是 500 ＋ PermissionError）。
        assert response.status_code == HTTP_OK, (
            "网关持锁时 export-zip 应回 200，实际 "
            f"{response.status_code}：{response.text}\n"
            f"{gateway.log_tail()}"
        )

        body: Any = response.json()
        assert body.get("filePath") == str(export_path), (
            f"导出落点与请求不一致：{body!r}（请求 {str(export_path)!r}）"
        )
        assert export_path.is_file(), f"响应 200 但盘上没有导出包: {export_path}"

        # 判据 2/3/4：合法 zip、内含项目文件、不含 workspace-guard.lock。
        _assert_zip_excludes_workspace_lock(
            export_path, response_text=response.text
        )
