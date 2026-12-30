r"""故障注入接缝的共用夹具（2026-10-19，e1 接缝网）。

## 这条线为什么需要它

「故障注入」这一类接缝必须满足三件事，三件都不能靠 `sleep` 猜：

1. **真装配**：服务用 `server.entry.main` 起**真 uvicorn 子进程**，打**真 HTTP**，
   状态落**真 SQLite／盘**；
2. **替身只在外部服务边界**：ComfyUI 那一侧用 `fake_comfyui.FakeComfyUI`（真 TCP，
   已在 #11 用过）；盘故障用「真实文件系统错误」或测试侧注入的 `OSError`；
3. **故障窗口要能证明踩中**：每条用例都先拿读数（假服务收到的请求、栅栏 marker、
   注入 hook 的打印/标记文件），再断言末态。

## 三种测试侧注入（都只改**运行时配置/时点**，不改产品源码）

- `INJECT_SHORT_TIMEOUTS`：把 `ComfyUIClient` 的 **HTTP 超时 / 轮询间隔 / 等待窗口**
  调短。产线默认是 60s / 5s / 6h（`comfyui_client.py` 的三个常量）；测试沿用同一份
  代码路径，只把观察窗口缩到秒级——这不是替产品猜一个更短的生产契约，而是让
  「持续 500 会不会一路吞到 6h」在有限时间里可观测。
- `INJECT_DISK_FAILURE`：在 `canvas.upload_commit._write_file_exclusive` 外面包一层；
  arm 文件存在时抛 `OSError(ENOSPC)`。arm 由父进程控制，启动/恢复路径不受影响。
- `INJECT_KILL_AT_LINK`：在 `canvas.upload_commit._link_upload_commit_target` 外面包一层；
  arm 文件存在时写 marker 后**阻塞**——父进程看到 marker 立刻 `Process.kill()`。
  这就把「杀死在 journal 已落、硬链接尚未建立」这一格钉死，而不是碰运气。

**父进程先证窗口**：`hook_applied_line()` / `wait_for_marker()` 在断言末态之前先响；
栅栏没踩中就直接红，不让「没撞上」冒充绿。

## 隔离

工作区、`STARDUST_DATA_DIR`、`STARDUST_LOG_DIR`、工作流库、ComfyUI 假服务全部在 pytest
`tmp_path` 下；子进程 `cwd` 也切到 `tmp_path`（`upload_import` 的 `./output_files`
因此不会落到仓库）。不碰真实目录、不占用固定端口、不连外网、不占 GPU。
"""

from __future__ import annotations

import os
import locale
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

import httpx

# 本文件在 `<repo>/tests/seam/` 下；parents[2] = `仓库根`。
REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE_DIR = REPO_ROOT / "src"
# Why 允许覆盖：`.venv` 可能只是文档闸的精简环境（缺 fastapi/anyio/click）；
# 接缝全量必须用与 pytest 同一套依赖的解释器起真服务（缺省＝当前解释器）。
VENV_PYTHON = Path(
    os.environ.get("SEAM_SERVER_PYTHON") or sys.executable
).resolve()

READY_API_PATH = "/api/canvas"
READY_POLL_SECONDS = 0.1
SERVER_READY_TIMEOUT_SECONDS = 120.0
HTTP_TIMEOUT_SECONDS = 30.0

#: 假 ComfyUI 的替身边界。所有生成类用例都打它，不碰真 6006/8188。
COMFYUI_BASE_URL_ENV = "COMFYUI_BASE_URL"

# ── 注入用的 env 名（父进程摆，子进程 bootstrap 读）───────────────────────

FAULT_CANVAS_JSON_ENV = "FAULT_CANVAS_JSON"
FAULT_PORT_ENV = "FAULT_PORT"
FAULT_HTTP_TIMEOUT_ENV = "FAULT_HTTP_TIMEOUT_SECONDS"
FAULT_POLL_INTERVAL_ENV = "FAULT_POLL_INTERVAL_SECONDS"
FAULT_POLL_TIMEOUT_ENV = "FAULT_POLL_TIMEOUT_SECONDS"
FAULT_ARM_FILE_ENV = "FAULT_ARM_FILE"
FAULT_DISK_MARKER_ENV = "FAULT_DISK_MARKER"
FAULT_KILL_ARM_ENV = "FAULT_KILL_ARM"
FAULT_KILL_MARKER_ENV = "FAULT_KILL_MARKER"

#: bootstrap 里每装一条注入就打印这一行；父进程用它证「hook 真的生效了」。
HOOK_APPLIED_PREFIX = "[FAULT-HOOK]"


# ── bootstrap 源码（子进程）──────────────────────────────────────────────

_BOOTSTRAP_TEMPLATE = r'''
import json
import os
import sys
import time
from pathlib import Path

SOURCE_DIR = os.environ["FAULT_SOURCE_DIR"]
if SOURCE_DIR not in sys.path:
    sys.path.insert(0, SOURCE_DIR)


def _hook(name):
    print("[FAULT-HOOK] " + name, flush=True)


# ── 注入 1：缩短 ComfyUI 客户端的时间参数（只缩观察窗口，不改分支）──
_http_timeout = os.environ.get("FAULT_HTTP_TIMEOUT_SECONDS")
_poll_interval = os.environ.get("FAULT_POLL_INTERVAL_SECONDS")
_poll_timeout = os.environ.get("FAULT_POLL_TIMEOUT_SECONDS")
if _http_timeout or _poll_interval or _poll_timeout:
    import engines.comfyui_client as _client_module

    if _http_timeout:
        _client_module.DEFAULT_HTTP_TIMEOUT_SECONDS = float(_http_timeout)
    _original_client_init = _client_module.ComfyUIClient.__init__

    def _client_init(self, *args, **kwargs):
        if _poll_interval:
            kwargs.setdefault("poll_interval_seconds", float(_poll_interval))
        if _poll_timeout:
            kwargs.setdefault("poll_timeout_seconds", float(_poll_timeout))
        return _original_client_init(self, *args, **kwargs)

    _client_module.ComfyUIClient.__init__ = _client_init
    _hook(
        "comfyui-timeouts http=%s poll_interval=%s poll_timeout=%s"
        % (_http_timeout, _poll_interval, _poll_timeout)
    )


# ── 注入 2：盘写失败（ENOSPC）───────────────────────────────────────
_arm_file = os.environ.get("FAULT_ARM_FILE")
_disk_marker = os.environ.get("FAULT_DISK_MARKER")
if _arm_file and _disk_marker:
    import errno as _errno

    import canvas.upload_commit as _upload_commit

    _original_write_exclusive = _upload_commit._write_file_exclusive
    _armed_path = Path(_arm_file)
    _marker_path = Path(_disk_marker)

    def _write_exclusive_with_fault(directory, name, data):
        if _armed_path.exists():
            _marker_path.write_text(
                json.dumps({"directory": directory, "name": name, "bytes": len(data)}),
                encoding="utf-8",
            )
            raise OSError(_errno.ENOSPC, "No space left on device (fault injection)")
        return _original_write_exclusive(directory, name, data)

    _upload_commit._write_file_exclusive = _write_exclusive_with_fault
    _hook("disk-enospc armed_by=%s" % _arm_file)


# ── 注入 3：在「硬链接发布」入口挂住，父进程看到 marker 就杀进程 ──────
_kill_arm = os.environ.get("FAULT_KILL_ARM")
_kill_marker = os.environ.get("FAULT_KILL_MARKER")
if _kill_arm and _kill_marker:
    import canvas.upload_commit as _upload_commit_for_kill

    _original_link_target = _upload_commit_for_kill._link_upload_commit_target
    _kill_armed_path = Path(_kill_arm)
    _kill_marker_path = Path(_kill_marker)

    def _link_target_with_barrier(source, destination, source_identity):
        if _kill_armed_path.exists():
            _kill_marker_path.write_text(
                json.dumps(
                    {"source": source, "destination": destination},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            # 父进程看到 marker 后 kill；这里只是让窗口保持打开，不返回任何业务结果。
            time.sleep(600)
        return _original_link_target(source, destination, source_identity)

    _upload_commit_for_kill._link_upload_commit_target = _link_target_with_barrier
    _hook("kill-at-link armed_by=%s" % _kill_arm)


from server.entry import main  # noqa: E402

main(Path(os.environ["FAULT_CANVAS_JSON"]), port=int(os.environ["FAULT_PORT"]))
'''


# ── 服务进程 ─────────────────────────────────────────────────────────────


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@dataclass
class ManagedServer:
    """一个跑在子进程里的真 `server.entry.main`。"""

    process: subprocess.Popen[bytes]
    port: int
    workspace: Path
    log_path: Path

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def client(self) -> httpx.Client:
        # `trust_env=False`：Windows 上 httpx 会翻**注册表**代理（本仓 proxy_policy
        # docstring 有实测先例）。接缝用例打的是 127.0.0.1，任何代理都不该插在中间
        # ——否则“进程被杀”会变成“代理回 503”，读数就不再是产品行为。
        return httpx.Client(
            base_url=self.base_url, timeout=HTTP_TIMEOUT_SECONDS, trust_env=False
        )

    def kill(self) -> None:
        """崩溃式终止（Windows = TerminateProcess；不跑关闭扫，WAL 原样留给下次）。"""
        if self.process.poll() is None:
            self.process.kill()
        try:
            self.process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            pass

    def log_text(self) -> str:
        """读服务进程 stdout/stderr（含子进程日志）。按 UTF-8→本机编码→GBK 依次试。

        Why 不只按 UTF-8：子进程 stderr 在 Windows 控制台默认走系统编码，注入的
        bootstrap 行是 ASCII，但产品日志里的中文会是 GBK——按 UTF-8 硬读会把
        “问进度失败/等待出活超时”读成替换符，导致“日志里明明有、用例却说没有”。
        """
        try:
            raw = self.log_path.read_bytes()
        except OSError:
            return f"<日志读不到: {self.log_path}>"
        for encoding in ("utf-8", locale.getpreferredencoding(False), "gbk"):
            try:
                return raw.decode(encoding)
            except (UnicodeDecodeError, LookupError):
                continue
        return raw.decode("utf-8", errors="replace")

    def log_tail(self, lines: int = 60) -> str:
        return "\n".join(self.log_text().splitlines()[-lines:])


def start_server(
    tmp_path: Path,
    *,
    comfyui_base_url: str,
    workspace: Path | None = None,
    extra_env: dict[str, str] | None = None,
    http_timeout_seconds: float | None = None,
    poll_interval_seconds: float | None = None,
    poll_timeout_seconds: float | None = None,
    disk_fault_arm: Path | None = None,
    disk_fault_marker: Path | None = None,
    kill_arm: Path | None = None,
    kill_marker: Path | None = None,
    ready: bool = True,
) -> ManagedServer:
    """起一个真 `entry.main` 子进程；默认等 `GET /api/canvas` 200 才返回。

    `workspace` 不给就建 `tmp_path/workspace`。重启用例把同一个 `workspace` 再传进来。
    """
    workspace = workspace or (tmp_path / "workspace")
    workspace.mkdir(parents=True, exist_ok=True)
    workflow_dir = tmp_path / "workflows"
    workflow_dir.mkdir(exist_ok=True)

    port = free_port()
    bootstrap_path = tmp_path / "fault_bootstrap.py"
    bootstrap_path.write_text(_BOOTSTRAP_TEMPLATE, encoding="utf-8")
    log_path = tmp_path / f"server-{port}.log"

    env = os.environ.copy()
    env["PYTHONPATH"] = str(SOURCE_DIR)
    # 子进程 stdout/stderr 固定 UTF-8：故障用例要按原句匹配日志里的中文判词。
    env["PYTHONIOENCODING"] = "utf-8"
    env["FAULT_SOURCE_DIR"] = str(SOURCE_DIR)
    env["FAULT_CANVAS_JSON"] = str(workspace / "canvas.json")
    env["FAULT_PORT"] = str(port)
    env["STARDUST_DATA_DIR"] = str(tmp_path / "hub")
    env["STARDUST_LOG_DIR"] = str(tmp_path / "logs")
    # 前端静态目录指到不存在的位置：entry.main 不 mount 真 web/dist，减少无关装配。
    env["STARDUST_WEB_DIST_DIR"] = str(tmp_path / "no-web-dist")
    env["COMFYUI_BASE_URL"] = comfyui_base_url
    env["COMFYUI_WORKFLOW_DIR"] = str(workflow_dir)
    # 写者栅栏身份不配（缺省关闭）；清掉继承值防空转的外层环境带进来。
    env.pop("STARDUST_WORKSPACE_INSTANCE_ID", None)
    env.pop("STARDUST_WORKSPACE_GENERATION", None)
    if http_timeout_seconds is not None:
        env[FAULT_HTTP_TIMEOUT_ENV] = repr(http_timeout_seconds)
    if poll_interval_seconds is not None:
        env[FAULT_POLL_INTERVAL_ENV] = repr(poll_interval_seconds)
    if poll_timeout_seconds is not None:
        env[FAULT_POLL_TIMEOUT_ENV] = repr(poll_timeout_seconds)
    if disk_fault_arm is not None and disk_fault_marker is not None:
        env[FAULT_ARM_FILE_ENV] = str(disk_fault_arm)
        env[FAULT_DISK_MARKER_ENV] = str(disk_fault_marker)
    if kill_arm is not None and kill_marker is not None:
        env[FAULT_KILL_ARM_ENV] = str(kill_arm)
        env[FAULT_KILL_MARKER_ENV] = str(kill_marker)
    if extra_env:
        env.update(extra_env)

    with log_path.open("wb") as log_handle:
        process = subprocess.Popen(
            [str(VENV_PYTHON), str(bootstrap_path)],
            cwd=str(tmp_path),
            env=env,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
        )
    server = ManagedServer(process, port, workspace, log_path)
    if ready:
        wait_ready(server)
    return server


def wait_ready(server: ManagedServer) -> None:
    """轮询 `GET /api/canvas` 直到 200；超时把服务日志尾巴抛出来排障。"""
    deadline = time.monotonic() + SERVER_READY_TIMEOUT_SECONDS
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        if server.process.poll() is not None:
            raise AssertionError(
                f"服务进程提前退出（code={server.process.returncode}）——日志尾：\n"
                f"{server.log_tail()}"
            )
        try:
            with httpx.Client(timeout=5.0, trust_env=False) as probe:
                response = probe.get(f"{server.base_url}{READY_API_PATH}")
            if response.status_code == 200:
                return
            last_error = AssertionError(
                f"就绪探针回 {response.status_code}: {response.text[:200]}"
            )
        except httpx.HTTPError as error:
            last_error = error
        time.sleep(READY_POLL_SECONDS)
    raise AssertionError(
        f"服务 {SERVER_READY_TIMEOUT_SECONDS}s 内未就绪（{last_error}）——日志尾：\n"
        f"{server.log_tail()}"
    )


# ── 工作流库／账本读数 ───────────────────────────────────────────────────


def write_workflow(
    workflow_dir: Path,
    workflow_id: str,
    *,
    prompt_node: str = "1",
    prompt_input: str = "prompt",
) -> None:
    """摆一条可提交的工作流 ＋ 货单（形状照 `test_seam_11_comfyui_protocol._write_workflow`）。"""
    workflow_dir.mkdir(parents=True, exist_ok=True)
    (workflow_dir / f"{workflow_id}.json").write_text(
        '{"1": {"class_type": "SeamProbe", "inputs": {"prompt": ""}}}',
        encoding="utf-8",
    )
    (workflow_dir / f"{workflow_id}.manifest.json").write_text(
        '{"params": {"prompt": {"node": "%s", "input": "%s"}}}'
        % (prompt_node, prompt_input),
        encoding="utf-8",
    )


def active_records(workspace: Path) -> list[dict[str, Any]]:
    """读在途账本 `<工作区>/.stardust/active-generations.json` 的 `records`。

    文件不在 ⇒ 空表（启动初期/已被收口）；信封坏 ⇒ 空表（读侧同一口径）。
    """
    import json

    path = workspace / ".stardust" / "active-generations.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    records = payload.get("records") if isinstance(payload, dict) else None
    if not isinstance(records, list):
        return []
    return [record for record in records if isinstance(record, dict)]


def ledger_task_ids(workspace: Path) -> set[str]:
    return {
        record.get("taskId")
        for record in active_records(workspace)
        if isinstance(record.get("taskId"), str)
    }


def output_files(workspace: Path, prompt_id: str | None = None) -> list[Path]:
    """产物落点 `<工作区>/output_files/comfyui/<prompt_id>/**` 下的文件。"""
    root = workspace / "output_files" / "comfyui"
    if prompt_id is not None:
        root = root / prompt_id
    if not root.is_dir():
        return []
    return sorted(path for path in root.rglob("*") if path.is_file())


# ── 通用等待／证据断言 ───────────────────────────────────────────────────


def wait_until(
    predicate: Callable[[], Any],
    *,
    timeout: float,
    interval: float = 0.05,
    description: str,
) -> Any:
    """轮询到 `predicate()` 真值；超时抛断言（带最后一次读数的 repr 留给排障）。"""
    deadline = time.monotonic() + timeout
    last: Any = None
    while time.monotonic() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError(f"{description}：{timeout}s 内没有出现（最后一次读数 {last!r}）")


def hook_lines(server: ManagedServer, prefix: str = HOOK_APPLIED_PREFIX) -> list[str]:
    return [
        line
        for line in server.log_text().splitlines()
        if line.strip().startswith(prefix)
    ]


def require_hook(server: ManagedServer, needle: str) -> None:
    """证明测试侧注入真的装上了（没装上就不许拿后面的绿冒充）。"""
    lines = hook_lines(server)
    assert any(needle in line for line in lines), (
        f"测试侧注入没有生效（找不到 {needle!r}）——这一跑不能用来证明故障窗口：\n"
        + "\n".join(lines)
        + "\n日志尾：\n"
        + server.log_tail()
    )


def wait_for_marker(path: Path, *, timeout: float, description: str) -> dict[str, Any]:
    """等栅栏 marker 文件出现，并读回它的 JSON 读数（窗口踩中证据）。"""
    import json

    wait_until(path.exists, timeout=timeout, description=description)

    def _read() -> dict[str, Any] | None:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return payload if isinstance(payload, dict) else None

    payload = wait_until(_read, timeout=5.0, description=f"{description} 的 marker 内容")
    assert isinstance(payload, dict)
    return payload


def require_structured_error(
    response: httpx.Response,
    *,
    keys: Iterable[str] = ("code", "message"),
) -> dict[str, Any]:
    """错误体必须是对象且带给定键（本仓错误体契约）。

    `code` / `message` 必须是**非空串**；`retryable` 必须是**布尔**（它按语义
    就是三键里的布尔格，用字符串判会把它误判成“缺键”）。
    """
    try:
        payload: Any = response.json()
    except ValueError:
        raise AssertionError(
            f"错误体不是 JSON：status={response.status_code} text={response.text[:500]!r}"
        ) from None
    assert isinstance(payload, dict), (
        f"错误体不是对象：status={response.status_code} body={payload!r}"
    )
    for key in keys:
        assert key in payload, (
            f"错误体缺 {key!r}：status={response.status_code} body={payload!r}"
        )
        value = payload[key]
        if key == "retryable":
            assert isinstance(value, bool), (
                f"错误体 {key!r} 不是布尔：status={response.status_code} body={payload!r}"
            )
            continue
        assert isinstance(value, str) and value.strip(), (
            f"错误体缺非空串 {key!r}：status={response.status_code} body={payload!r}"
        )
    return payload


__all__ = [
    "HOOK_APPLIED_PREFIX",
    "ManagedServer",
    "READY_API_PATH",
    "REPO_ROOT",
    "SOURCE_DIR",
    "VENV_PYTHON",
    "active_records",
    "free_port",
    "hook_lines",
    "ledger_task_ids",
    "output_files",
    "require_hook",
    "require_structured_error",
    "start_server",
    "wait_for_marker",
    "wait_until",
    "write_workflow",
]
