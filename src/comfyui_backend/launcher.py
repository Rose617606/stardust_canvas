"""托管 ComfyUI 后端的启动 / 健康检查 / 停止（首启托管 MVP 第 4 件）。

## 这一件回答什么

「参数怎么拼、进程怎么拉、什么时候算就绪、怎么停。」
与 `desktop/backend.js` 同一节奏：**spawn → 轮询探活 → 限时停**，不另造一套状态机。

## 语义要点

- argv：写死参数（`--port` / `--listen` / `--base-directory` / `--database-url`）
  ＋（P-435）`--models-directory <当前根>` ＋ 清单 `launchArgs` ＋ 过滤后的用户参数；
  `--extra-model-paths-config` 仅在有 YAML 时追加。
  **安全修正**：删 `--enable-cors-header *`（网关是 Python 客户端，
  不需要浏览器直连；任意网页可跨源打 `/prompt` 是实打实的风险），并显式
  `--listen 127.0.0.1`；`--listen` 已进独占参数表，用户参数覆盖不了。
- 子进程 env：整体继承，写 `VIRTUAL_ENV` / `PATH` 两枚；
  另**强制**写 `PYTHONIOENCODING=utf-8`（P-462：中文 Windows 下 GBK 写节点 banner
  的 `⚡` 会崩，见 `build_launch_plan`）。
  Windows 的 `PATH` 先补 SYSTEMROOT 下的 System32 与 SYSTEMROOT 根目录（桌面壳给的是
  白名单 env，缺系统目录时 ComfyUI 找不到 `where`/`taskkill` 一类工具）。
- 就绪：`GET /system_stats` 200；单次 2s、轮询 2s、总限 180s。
- 提前退出 → `spawn-failed` 带 exit code；端口能连但不答 `/system_stats` →
  `port-conflict`；总超时 → `start-timeout`。
- 停：宽限 1s、强杀后再等 1s（与 `desktop/backend.js` 同形）；Windows 用
  `taskkill /PID <pid> /T /F` 收树，POSIX 走进程组信号。
- 启动前预建 6 个 userdata 子目录。

## 测试边界

spawn / 探活 / 端口探测 / 终止全部是注入点；单测不 spawn、不监听端口、不杀真进程。
"""

from __future__ import annotations

import json
import logging
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol

from .constants import (
    BACKEND_LOG_FILENAME_TEMPLATE,
    COMFYUI_DATABASE_FILENAME,
    COMFYUI_DATABASE_SUBDIR,
    COMFYUI_DIRNAME,
    HEALTH_HOST,
    KILL_WAIT_SEC,
    MANAGED_BACKEND_LISTEN_HOST,
    MANAGED_BACKEND_PORT,
    MANAGED_LAUNCH_FLAGS,
    MODELS_DIRECTORY_FLAG,
    MODELS_DIRECTORY_UNAVAILABLE_CODE,
    PORT_PROBE_TIMEOUT_SEC,
    PROBE_TIMEOUT_SEC,
    PYTHON_EDGE_WHITESPACE,
    PYTORCH_CUDA_ALLOC_CONF_ENV,
    PYTORCH_CUDA_ALLOC_CONF_VALUE,
    READY_POLL_INTERVAL_SEC,
    READY_TIMEOUT_SEC,
    STOP_GRACE_SEC,
    STOP_POLL_INTERVAL_SEC,
    SYSTEM_STATS_PATH,
    USER_LAUNCH_ARGS_FILENAME,
    USERDATA_SUBDIRS,
)
from .installer import InstallLayout, venv_python, version_dir_entry
from .manifest import Bundle

logger = logging.getLogger(__name__)

_TASKKILL_COMMAND: Final = "taskkill"
_TASKKILL_TIMEOUT_SEC: Final = 10.0
# Windows 的 signal 模块没有 SIGKILL；这段只在 POSIX 生产路径上执行，
# 数字兜底让测试能在 Windows 本机上跑同一套判定。
_SIGTERM: Final = int(getattr(signal, "SIGTERM", 15))
_SIGKILL: Final = int(getattr(signal, "SIGKILL", 9))


class LaunchError(Exception):
    """启动/校验失败；`code` 是稳定判据。"""

    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        self.message = message or code
        super().__init__(self.message)


class ChildProcessLike(Protocol):
    """`subprocess.Popen` 的最小同形面：测试假件只需这两格。"""

    pid: int

    def poll(self) -> int | None: ...


@dataclass(frozen=True)
class LaunchPlan:
    argv: tuple[str, ...]
    cwd: Path
    env: Mapping[str, str]
    log_path: Path
    port: int
    base_url: str


@dataclass(frozen=True)
class ProbeResult:
    healthy: bool
    detail: str = ""


@dataclass(frozen=True)
class StartResult:
    ok: bool
    kind: str
    pid: int | None = None
    detail: str | None = None


@dataclass(frozen=True)
class ReadyResult:
    ok: bool
    kind: str
    url: str | None = None
    exit_code: int | None = None
    detail: str | None = None
    log_path: str | None = None


@dataclass(frozen=True)
class StopResult:
    ok: bool
    forced: bool = False
    already_stopped: bool = False
    reason: str | None = None


# ---------- 用户启动参数 ----------

def filter_user_launch_args(raw: Sequence[str]) -> list[str]:
    """丢掉托管实例独占的 flag（连同紧随的取值）；`--flag=value` 只丢自己。"""
    result: list[str] = []
    drop_next_value = False
    for arg in raw:
        if drop_next_value:
            drop_next_value = False
            if not arg.startswith("--"):
                continue
        flag = arg.split("=", 1)[0]
        if flag in MANAGED_LAUNCH_FLAGS:
            drop_next_value = "=" not in arg
            continue
        result.append(arg)
    return result


def read_user_launch_args(root: str | Path) -> list[str]:
    """读 `<root>/user-launch-args.json`；缺失/坏 JSON/非字符串数组一律静默降级为空。"""
    path = Path(root) / USER_LAUNCH_ARGS_FILENAME
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(raw, list) or not all(isinstance(arg, str) for arg in raw):
        return []
    return filter_user_launch_args(raw)


# ---------- userdata / 安装完整性 ----------

def prepare_userdata_directories(userdata_dir: str | Path) -> tuple[Path, ...]:
    """预建 6 个 userdata 子目录（缺了就建；用户误删后下次启动自愈）。"""
    root = Path(userdata_dir)
    created: list[Path] = []
    for name in USERDATA_SUBDIRS:
        path = root / name
        path.mkdir(parents=True, exist_ok=True)
        created.append(path)
    return tuple(created)


def validate_install(layout: InstallLayout, *, platform: str = sys.platform) -> None:
    """就绪标记 / venv 解释器 / ComfyUI 入口三者缺一即 `not-installed`。"""
    if not layout.ready_marker.is_file():
        raise LaunchError(
            "not-installed", f"安装不完整（缺 .ready 标记）：{layout.version_dir}"
        )
    python_exe = venv_python(layout.venv_dir, platform=platform)
    if not python_exe.is_file():
        raise LaunchError("not-installed", f"安装不完整（缺 venv 解释器）：{python_exe}")
    entry = version_dir_entry(layout)
    if not entry.is_file():
        raise LaunchError("not-installed", f"安装不完整（缺入口）：{entry}")


# ---------- argv / env 组装 ----------

def _system_path_entries(
    env: Mapping[str, str], *, platform: str
) -> tuple[str, ...]:
    """Windows 必备的系统目录；从调用方给的 base env 里读 SYSTEMROOT/WINDIR。

    Why 不回落 `os.environ`：`build_launch_plan` 的 env 唯一来路是 `base_env`
    （缺省才复制 `os.environ`）。测试传一份小 env 时，行为必须只由它决定。
    """
    if platform != "win32":
        return ()
    system_root = env.get("SYSTEMROOT") or env.get("WINDIR")
    if not system_root:
        return ()
    return (str(Path(system_root) / "System32"), str(Path(system_root)))


def _compose_subprocess_path(
    venv_bin: Path,
    inherited_path: str,
    *,
    platform: str,
    env: Mapping[str, str],
) -> str:
    """venv 解释器目录 → 系统目录 → 继承 PATH；去空段、按序去重。"""
    entries = [
        str(venv_bin),
        *_system_path_entries(env, platform=platform),
        inherited_path,
    ]
    seen: set[str] = set()
    ordered: list[str] = []
    for entry in entries:
        if entry == "":
            continue
        key = entry.lower() if platform == "win32" else entry
        if key in seen:
            continue
        seen.add(key)
        ordered.append(entry)
    return os.pathsep.join(ordered)


def build_launch_plan(
    layout: InstallLayout,
    bundle: Bundle,
    *,
    port: int = MANAGED_BACKEND_PORT,
    platform: str = sys.platform,
    base_env: Mapping[str, str] | None = None,
    user_args: Sequence[str] = (),
    extra_model_paths_config: str | Path | None = None,
    models_directory: str | Path | None = None,
) -> LaunchPlan:
    """把安装布局与清单落成一次 spawn 所需的 argv / env / cwd / 日志 / 基址。

    argv 顺序即契约：解释器 → 入口脚本 → 托管参数（端口 / userdata / 模型根 /
    数据库 / 监听）→ 清单参数 → 过滤后的用户参数 → 可选模型路径配置。用户参数
    排在托管参数之后，且独占 flag 在过滤时已被剔除，覆盖不了托管边界。
    """
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise LaunchError("invalid-port", f"端口非法：{port!r}")

    def _provided(value: str | Path | None) -> bool:
        # 空白串等同未提供：宁可少给一个 flag，也不把空值递给子进程。
        if value is None:
            return False
        return bool(str(value).strip(PYTHON_EDGE_WHITESPACE))

    python_exe = venv_python(layout.venv_dir, platform=platform)
    comfy_dir = layout.version_dir / COMFYUI_DIRNAME
    userdata_dir = layout.userdata_dir
    database_path = (
        userdata_dir / COMFYUI_DATABASE_SUBDIR / COMFYUI_DATABASE_FILENAME
    )

    argv: list[str] = [
        str(python_exe),
        str(version_dir_entry(layout)),
        "--port",
        str(port),
        "--base-directory",
        str(userdata_dir),
    ]
    # 模型根紧跟 --base-directory：后者仍只承载 userdata 下的
    # input、output、temp、user、db、custom_nodes，模型读写统一收敛到一个根。
    if _provided(models_directory):
        argv.extend([MODELS_DIRECTORY_FLAG, str(models_directory)])
    argv.extend(
        [
            "--database-url",
            f"sqlite:///{database_path}",
            "--listen",
            MANAGED_BACKEND_LISTEN_HOST,
        ]
    )
    argv.extend(bundle.launch_args)
    argv.extend(filter_user_launch_args(list(user_args)))
    if _provided(extra_model_paths_config):
        argv.extend(["--extra-model-paths-config", str(extra_model_paths_config)])

    # 整体继承调用方给的 base env，只覆写下面几项；调用方字典不被改写。
    env: dict[str, str] = dict(base_env) if base_env is not None else dict(os.environ)
    env["VIRTUAL_ENV"] = str(layout.venv_dir)
    env["PATH"] = _compose_subprocess_path(
        python_exe.parent, env.get("PATH", ""), platform=platform, env=env
    )
    # 子进程是我们自己的 ComfyUI：中文 Windows 的 stdout 默认 GBK，节点 banner
    # 里的闪电符号（U+26A1）会 UnicodeEncodeError 直接崩；旧值不该赢。
    env["PYTHONIOENCODING"] = "utf-8"
    # 24G 卡跑 H3 的显存碎片命门：让 torch 分配器按需扩段，避免固定段预留提前
    # 撑满；ComfyUI 子进程继承该 env，旧值（如 False）不该赢。
    env[PYTORCH_CUDA_ALLOC_CONF_ENV] = PYTORCH_CUDA_ALLOC_CONF_VALUE

    return LaunchPlan(
        argv=tuple(argv),
        cwd=comfy_dir,
        env=env,
        log_path=layout.logs_dir
        / BACKEND_LOG_FILENAME_TEMPLATE.format(version=bundle.version),
        port=port,
        base_url=f"http://{HEALTH_HOST}:{port}",
    )


# ---------- 健康探针 ----------

def _default_fetch_status(url: str, timeout: float) -> int:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return int(getattr(response, "status", 200))
    except urllib.error.HTTPError as exc:
        return int(exc.code)


def probe_system_stats(
    base_url: str,
    *,
    timeout: float = PROBE_TIMEOUT_SEC,
    fetch_impl: Callable[[str, float], int] | None = None,
) -> ProbeResult:
    """`GET {base_url}/system_stats`；200 即就绪。"""
    url = f"{base_url.rstrip('/')}{SYSTEM_STATS_PATH}"
    fetch = fetch_impl or _default_fetch_status
    try:
        status = fetch(url, timeout)
    except (OSError, ValueError) as exc:
        return ProbeResult(False, f"探测失败：{exc}")
    if status == 200:
        return ProbeResult(True, "HTTP 200")
    return ProbeResult(False, f"HTTP {status}")


def port_occupied(
    host: str,
    port: int,
    *,
    timeout: float = PORT_PROBE_TIMEOUT_SEC,
    connect_impl: Callable[[str, int, float], object] | None = None,
) -> bool:
    """端口能不能连上——用来和「连上了但不是 ComfyUI」区分。"""
    connect = connect_impl or (
        lambda host_value, port_value, timeout_value: socket.create_connection(
            (host_value, port_value), timeout=timeout_value
        )
    )
    try:
        connection = connect(host, port, timeout)
    except OSError:
        return False
    close = getattr(connection, "close", None)
    if callable(close):
        close()
    return True


# ---------- 进程树终止 ----------

def _default_exec(command: str, args: Sequence[str]) -> None:
    completed = subprocess.run(
        [command, *args],
        capture_output=True,
        text=True,
        timeout=_TASKKILL_TIMEOUT_SEC,
        check=False,
    )
    if completed.returncode != 0:
        raise OSError(
            f"{command} 退出码 {completed.returncode}："
            f"{(completed.stderr or '').strip(PYTHON_EDGE_WHITESPACE)}"
        )


def terminate_process_tree(
    pid: int,
    *,
    platform: str = sys.platform,
    force: bool = False,
    exec_impl: Callable[[str, Sequence[str]], None] | None = None,
    killpg_impl: Callable[[int, int], None] | None = None,
) -> None:
    """收整棵进程树；force 只决定信号强度，不改变失败语义。

    Windows 没有进程组信号，taskkill /T /F 是唯一能连子孙一起收的口子；
    POSIX 向进程组发信号：进程组已不存在说明目标已经退出，目的达成，不报错。
    """
    if platform == "win32":
        execute = exec_impl or _default_exec
        execute(_TASKKILL_COMMAND, ["/PID", str(pid), "/T", "/F"])
        return

    signal_number = _SIGKILL if force else _SIGTERM
    try:
        if killpg_impl is not None:
            killpg_impl(pid, signal_number)
        else:
            os.killpg(os.getpgid(pid), signal_number)
    except ProcessLookupError:
        return


def _default_spawn(plan: LaunchPlan) -> subprocess.Popen[bytes]:
    plan.log_path.parent.mkdir(parents=True, exist_ok=True)
    # 以追加二进制开日志：多次启动不覆盖旧日志。
    log_file = plan.log_path.open("ab")
    try:
        return subprocess.Popen(
            list(plan.argv),
            cwd=str(plan.cwd),
            env=dict(plan.env),
            stdout=log_file,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            # 关键：独立会话，拉起方返回后后端继续活着。
            start_new_session=True,
        )
    finally:
        log_file.close()


# ---------- 状态机（spawn → 轮询 → 停） ----------

class ManagedBackendLauncher:
    """一次托管后端启动周期的状态机；所有副作用都可注入。"""

    def __init__(
        self,
        *,
        layout: InstallLayout,
        bundle: Bundle,
        port: int = MANAGED_BACKEND_PORT,
        platform: str = sys.platform,
        base_env: Mapping[str, str] | None = None,
        user_args: Sequence[str] = (),
        extra_model_paths_config: str | Path | None = None,
        models_directory: str | Path | None = None,
        spawn_impl: Callable[[LaunchPlan], ChildProcessLike] | None = None,
        probe_impl: Callable[[str, float], ProbeResult] | None = None,
        port_probe_impl: Callable[[str, int, float], bool] | None = None,
        terminate_tree_impl: Callable[[int, bool], None] | None = None,
        sleep_impl: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        logger_impl: logging.Logger | None = None,
    ) -> None:
        self.layout = layout
        self.bundle = bundle
        self.port = port
        self.platform = platform
        self.base_env = dict(base_env) if base_env is not None else None
        self.user_args = tuple(user_args)
        self.extra_model_paths_config = extra_model_paths_config
        self.models_directory = (
            Path(models_directory) if models_directory is not None else None
        )

        self._spawn_impl = spawn_impl or _default_spawn
        self._probe_impl = probe_impl or (
            lambda url, timeout: probe_system_stats(url, timeout=timeout)
        )
        self._port_probe_impl = port_probe_impl or (
            lambda host, port_value, timeout: port_occupied(
                host, port_value, timeout=timeout
            )
        )
        self._terminate_impl = terminate_tree_impl or (
            lambda pid, force: terminate_process_tree(
                pid, platform=platform, force=force
            )
        )
        self._sleep = sleep_impl
        self._clock = clock
        self._logger = logger_impl or logger

        self._child: ChildProcessLike | None = None
        self._plan: LaunchPlan | None = None
        self._stop_result: StopResult | None = None

    @property
    def base_url(self) -> str:
        return f"http://{HEALTH_HOST}:{self.port}"

    def poll(self) -> int | None:
        """子进程退出码；未拉起或仍在跑回 `None`（与 `Popen.poll` 同义）。

        Why 需要它：运行时管家要在不持有 `Popen` 的情况下判断「拉起的这棵树
        还在不在」，用来区分 running / 已退出（重启恢复与状态快照都靠它）。
        """
        child = self._child
        return None if child is None else child.poll()

    def start(self) -> StartResult:
        """预检（已在运行 / 端口被占）→ 安装完整性 → spawn。"""
        # 探针只收基址：probe_system_stats 自己拼 SYSTEM_STATS_PATH。这里再拼
        # 一次就成了 /system_stats/system_stats，后端只会回 404 或挂住。
        probe = self._probe_impl(self.base_url, PROBE_TIMEOUT_SEC)
        if probe.healthy:
            return StartResult(True, "already-running", detail=probe.detail)
        if self._port_probe_impl(HEALTH_HOST, self.port, PORT_PROBE_TIMEOUT_SEC):
            return StartResult(
                False,
                "port-conflict",
                detail=f"端口 {self.port} 被非 ComfyUI 进程占用（{probe.detail}）",
            )

        def _fail(code: str, detail: str | None = None) -> StartResult:
            return StartResult(False, code, detail=detail)

        try:
            validate_install(self.layout, platform=self.platform)
        except LaunchError as exc:
            return _fail(exc.code, exc.message)

        try:
            prepare_userdata_directories(self.layout.userdata_dir)
        except OSError as exc:
            return _fail("prepare-failed", str(exc))

        # 策展节点导入会往模型根下写；根建不出来必须在拉起前失败，否则
        # ComfyUI 会半途崩，调用方只能拿到一个无解的退出码。
        models_root = self.models_directory
        if models_root is not None:
            try:
                models_root.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                self._logger.error(
                    "模型目录不可用，本次不拉起 ComfyUI：%s（%s）",
                    models_root,
                    exc,
                )
                return _fail(
                    MODELS_DIRECTORY_UNAVAILABLE_CODE,
                    f"模型目录不可用：{models_root}（{exc}）",
                )

        try:
            plan = build_launch_plan(
                self.layout,
                self.bundle,
                port=self.port,
                platform=self.platform,
                base_env=self.base_env,
                user_args=self.user_args,
                extra_model_paths_config=self.extra_model_paths_config,
                models_directory=self.models_directory,
            )
        except LaunchError as exc:
            return _fail(exc.code, exc.message)
        self._plan = plan
        try:
            child = self._spawn_impl(plan)
        except OSError as exc:
            self._logger.warning("拉起 ComfyUI 后端失败：%s", exc)
            return _fail("spawn-failed", str(exc))

        self._child = child
        self._logger.info(
            "拉起 ComfyUI 后端 pid=%s url=%s log=%s",
            getattr(child, "pid", None),
            self.base_url,
            plan.log_path,
        )
        return StartResult(True, "spawned", pid=getattr(child, "pid", None))

    def wait_for_ready(self) -> ReadyResult:
        """轮询 `/system_stats` 到就绪 / 子进程退出 / 180s 总限。"""
        if self._child is None or self._plan is None:
            raise LaunchError("not-started", "尚未拉起后端，不能等就绪")
        plan = self._plan
        # P-257：同 `start()`——只交基址，路径由 `probe_system_stats` 拼一次。
        probe_url = plan.base_url
        deadline = self._clock() + READY_TIMEOUT_SEC

        while self._clock() < deadline:
            probe = self._probe_impl(probe_url, PROBE_TIMEOUT_SEC)
            if probe.healthy:
                self._logger.info("ComfyUI 后端就绪 %s", plan.base_url)
                return ReadyResult(
                    True, "started", url=plan.base_url, log_path=str(plan.log_path)
                )
            exit_code = self._child.poll()
            if exit_code is not None:
                return ReadyResult(
                    False,
                    "spawn-failed",
                    exit_code=exit_code,
                    detail=f"后端在就绪前退出（exit {exit_code}），请查看日志",
                    log_path=str(plan.log_path),
                )
            self._sleep(READY_POLL_INTERVAL_SEC)

        # 超时瞬间的竞态：退出码优先于「超时」。
        exit_code = self._child.poll()
        if exit_code is not None:
            return ReadyResult(
                False,
                "spawn-failed",
                exit_code=exit_code,
                detail=f"后端在就绪前退出（exit {exit_code}），请查看日志",
                log_path=str(plan.log_path),
            )
        return ReadyResult(
            False,
            "start-timeout",
            detail=f"等待 {READY_TIMEOUT_SEC:.0f}s 仍未就绪，请查看日志",
            log_path=str(plan.log_path),
        )

    def stop(self) -> StopResult:
        """幂等停止：宽限一次终止 → 未退再强杀；结果缓存后不再发终止请求。"""
        if self._stop_result is not None:
            return self._stop_result
        child = self._child
        if child is None or child.poll() is not None:
            self._stop_result = StopResult(True, already_stopped=True)
            return self._stop_result

        pid = int(child.pid)
        self._logger.info("停止 ComfyUI 后端 pid=%s", pid)
        try:
            self._terminate_impl(pid, False)
        except OSError as exc:
            self._logger.warning("终止请求失败（继续等）：%s", exc)

        # 宽限窗口内退出即正常停；没退再强杀，强杀后仍不退出才报失败。
        if self._wait_for_exit(STOP_GRACE_SEC):
            self._stop_result = StopResult(True, forced=False, already_stopped=False)
            return self._stop_result

        try:
            self._terminate_impl(pid, True)
        except OSError as exc:
            self._logger.warning("强杀失败：%s", exc)
        if self._wait_for_exit(KILL_WAIT_SEC):
            self._stop_result = StopResult(True, forced=True, already_stopped=False)
        else:
            self._stop_result = StopResult(
                False,
                forced=True,
                already_stopped=False,
                reason=f"进程 {pid} 在强杀后仍未退出",
            )
        return self._stop_result

    def _wait_for_exit(self, timeout: float) -> bool:
        child = self._child
        if child is None:
            return True
        deadline = self._clock() + timeout
        while self._clock() < deadline:
            if child.poll() is not None:
                return True
            remaining = deadline - self._clock()
            self._sleep(min(STOP_POLL_INTERVAL_SEC, remaining))
        return child.poll() is not None


__all__ = [
    "KILL_WAIT_SEC",
    "MANAGED_BACKEND_PORT",
    "PROBE_TIMEOUT_SEC",
    "READY_POLL_INTERVAL_SEC",
    "READY_TIMEOUT_SEC",
    "STOP_GRACE_SEC",
    "LaunchError",
    "LaunchPlan",
    "ManagedBackendLauncher",
    "ProbeResult",
    "ReadyResult",
    "StartResult",
    "StopResult",
    "build_launch_plan",
    "filter_user_launch_args",
    "port_occupied",
    "prepare_userdata_directories",
    "probe_system_stats",
    "read_user_launch_args",
    "terminate_process_tree",
    "validate_install",
]
