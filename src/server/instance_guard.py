"""启动守卫：工作区级单实例锁 ＋ 工作流库单写者启动检查。

用户定案「工作区级锁为主」、后续确认「按你说的」：

- **工作区锁**：同一工作区（`canvas.json` 的父目录）只许一个网关进程写；第二个进程
  **响亮拒绝**（人话，退出码 3），两个不同工作区照常并行。
- **工作流库检查**：同一个库目录被第二个活进程打开时**只警告、不拒启**（合法共享库）。

## 为什么用 OS 文件句柄，不用 pid 文件

`taskkill /F` 不跑任何钩子 ⇒ 进程被杀时锁文件一定残留。只有 OS 句柄（Windows
`msvcrt.locking` / POSIX `flock`）能靠内核在进程死亡时**自动释放**——pid 文件只作
"友好提示"的读取面（里面写着持有者 pid 与工作区）。

## 两个偏移常量（Windows 的坑）

Windows `LockFile` 锁住的字节区**其他进程读不了**。所以载荷（JSON）写在前 512 字节，
锁区放在第 1024 字节——读提示的人不会被锁区挡出 EACCES。`truncate` 会削掉锁区那个
字节，所以 payload 用定长填充、不截断。

## 锁文件常驻不删

释放只解锁，不删文件——删除会与"另一个进程刚打开、还没锁上"的窗口赛跑。文件里残留的
pid 只是提示；真正的互斥是 OS 锁。
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from canvas.process_status import (
    PROCESS_STATUS_DEAD,
    PROCESS_STATUS_UNKNOWN,
    process_status,
)
from canvas.value_semantics import trim_text
from canvas.workspace_guard_paths import LOCK_DIR_NAME, LOCK_FILE_NAME, resolve_lock_path

logger = logging.getLogger(__name__)

# 锁路径的两个名字是**单一来源**（`canvas/workspace_guard_paths.py`）：
# 导出排除表用的是同一条路径，两处各存一份同值常量会漂（P-117 结构收口）。
# 载荷区（JSON + 空格填充）与锁区（Windows LockFile 的 1 字节）**必须分开**：
# 锁区被别的进程读会 EACCES，压在载荷上等于把友好提示弄瞎。
PAYLOAD_BYTES = 512
LOCK_REGION_OFFSET = 1024
LOCK_REGION_BYTES = 1

MARKER_PREFIX = "workflow-library-"
MARKER_SUFFIX = ".owner"
MARKER_IDENTITY_HEX = 16

# 标记文件是外部 JSON：坏 pid 落 unknown 时必须说明原因（不许静默）。两句分开是因为
# 处置相同、病根不同——类型不对 vs. float 不是有限整数。
PID_NOT_INTEGER_WARNING = (
    "工作流库标记里的 pid 不是整数（%r）：按「问不出死活」处置（当作有人）"
)
PID_NOT_FINITE_INTEGER_WARNING = (
    "工作流库标记里的 pid 不是有限整数（%r）：按「问不出死活」处置（当作有人）"
)

EXIT_CODE_WORKSPACE_BUSY = 3


class WorkspaceInstanceBusyError(RuntimeError):
    """同一工作区已有另一个网关进程在写。"""


@dataclass
class WorkspaceLockHandle:
    """进程内的一把锁。`count` 是同进程重入计数（预检／切换／测试夹具是常态）。"""

    workspace_key: str
    lock_path: Path
    stream: Any
    count: int = 1


@dataclass
class WorkflowLibraryCheck:
    """启动检查的结果（写账用，不参与拒启）。"""

    status: str
    marker_path: Path | None = None


_registry_lock = threading.RLock()
_held_locks: dict[str, WorkspaceLockHandle] = {}


# ── 工作区锁 ────────────────────────────────────────────────────────────


def _workspace_key(workspace: Any) -> str:
    """锁键：realpath 归一（`..`／大小写／短名不许把同一工作区分裂成两把钥匙）。"""
    return os.path.normcase(os.path.realpath(os.fspath(workspace)))


def _try_lock(stream: Any) -> None:
    """非阻塞拿 OS 锁；拿不到抛 `OSError`。"""
    if sys.platform == "win32":
        import msvcrt

        # ★ 锁区只 seek、**不写**：Windows 的 `LockFile` 允许锁 EOF 之外的区域；
        # 而先写那个字节会在"第一个进程已持锁"时让第二个进程的 flush 吃 PermissionError
        #（锁区连写也挡）。锁文件长度停在载荷区（512 字节）即可。
        stream.seek(LOCK_REGION_OFFSET)
        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, LOCK_REGION_BYTES)
        return
    import fcntl

    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(stream: Any) -> None:
    if sys.platform == "win32":
        import msvcrt

        stream.seek(LOCK_REGION_OFFSET)
        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, LOCK_REGION_BYTES)
        return
    import fcntl

    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _write_payload(stream: Any, key: str) -> None:
    """把 pid ＋ 工作区写进载荷区（定长填充，**不 truncate**——锁区在 1024）。"""
    payload = json.dumps(
        {"pid": os.getpid(), "workspace": key}, ensure_ascii=False
    ).encode("utf-8")
    padded = payload[:PAYLOAD_BYTES].ljust(PAYLOAD_BYTES, b" ")
    stream.seek(0)
    stream.write(padded)
    stream.flush()


def _read_holder_pid(lock_path: Path) -> Any:
    """读提示载荷：**定长读前 PAYLOAD_BYTES 字节**，不碰锁区。

    Windows `LockFile` 锁住的字节区连"另一个句柄的读"也挡（核对 PermissionError），
    整文件 `read_bytes()` 会撞上第 1024 字节的锁区 ⇒ 友好提示读不出来。
    """
    try:
        # ★ `buffering=0`：BufferedReader 的 `.read(n)` 会向底层要 8KB——请求范围
        # 一越过第 1024 字节的锁区就 PermissionError（Windows 连读都挡）。
        with open(lock_path, "rb", buffering=0) as stream:
            raw = stream.read(PAYLOAD_BYTES).decode("utf-8", errors="replace")
        return json.loads(trim_text(raw) or "{}").get("pid")
    except (OSError, ValueError):
        return None


def acquire_workspace_lock(workspace: Any) -> WorkspaceLockHandle:
    """取工作区锁；同进程重入返回同一把（`count` 加一）。

    拿不到 ⇒ `WorkspaceInstanceBusyError`，消息里带工作区、持有者 pid、锁文件名。
    """
    key = _workspace_key(workspace)
    with _registry_lock:
        existing = _held_locks.get(key)
        if existing is not None:
            existing.count += 1
            return existing
        lock_path = resolve_lock_path(key, for_write=True)
        lock_dir = lock_path.parent
        lock_dir.mkdir(parents=True, exist_ok=True)
        # `r+b` 而不是 `a+b`：追加模式里 `seek(0)` 后的 write 仍会写到文件末尾
        #（载荷就跑出载荷区了）；`r+b` 允许覆盖写。文件不在就先建空文件。
        if not lock_path.exists():
            lock_path.touch()
        stream = open(lock_path, "r+b")
        try:
            _try_lock(stream)
        except OSError:
            holder = _read_holder_pid(lock_path)
            stream.close()
            raise WorkspaceInstanceBusyError(
                f"工作区已被另一个网关进程占用：{key}"
                f"（持有者 pid={holder if holder is not None else 'unknown'}，"
                f"锁文件 {LOCK_FILE_NAME}）"
            ) from None
        # 载荷存 **realpath 原样**（不做 normcase）：那是给人读的提示，不是锁键。
        _write_payload(stream, os.path.realpath(os.fspath(workspace)))
        handle = WorkspaceLockHandle(
            workspace_key=key,
            lock_path=lock_path,
            stream=stream,
        )
        _held_locks[key] = handle
        logger.info("[instance-guard] workspace lock acquired: %s", key)
        return handle


def release_workspace_lock(handle: WorkspaceLockHandle) -> None:
    """放锁：计数减一；归零时解锁并关文件（**不删文件**）。"""
    with _registry_lock:
        current = _held_locks.get(handle.workspace_key)
        if current is not handle:
            return
        handle.count -= 1
        if handle.count > 0:
            return
        _held_locks.pop(handle.workspace_key, None)
        try:
            _unlock(handle.stream)
        except OSError as error:  # 退出路径：解锁失败只告警
            logger.warning("[instance-guard] unlock failed: %s", error)
        finally:
            handle.stream.close()
        logger.info("[instance-guard] workspace lock released: %s", handle.workspace_key)


def current_workspace_lock(workspace: Any) -> WorkspaceLockHandle | None:
    """本进程当前持有的那把（没有就是 None）。"""
    with _registry_lock:
        return _held_locks.get(_workspace_key(workspace))


# ── 工作流库单写者（启动检查，只警告不拒启）──────────────────────────────


def current_log_file() -> Path | None:
    """日志链今天真的在写的那个文件（没有就 None）。测试可替换。"""
    from server.logging_setup import current_log_file as _current

    return _current()


def _resolve_run_dir() -> Path | None:
    """运行目录＝`<run>/logs/backend.log` 的父级的父级；env `STARDUST_LOG_DIR` 是第二来源。

    与崩溃留痕同一口径（`entry._crash_trace_dir`）：**不猜落点**，两处都取不到就不写。
    """
    log_file = current_log_file()
    if log_file is not None:
        return Path(log_file).parent.parent
    log_dir = trim_text(os.environ.get("STARDUST_LOG_DIR") or "")
    if log_dir:
        return Path(log_dir).parent
    return None


def workflow_library_identity(library: Any) -> str:
    """库目录的唯一身份：realpath ＋ normcase 的 sha256 前 16 位。"""
    normalized = os.path.normcase(os.path.realpath(os.fspath(library)))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:MARKER_IDENTITY_HEX]


def workflow_library_marker_path(library: Any, marker_dir: Any) -> Path:
    """标记落点：运行目录下 `workflow-library-<sha16>.owner`。

    ★ **不能以 `.json` 结尾**：`list_workflows` 只收 `.json`，标记会被当成工作流、
    格式闸失败让整条列表路由 500。
    """
    return Path(marker_dir) / f"{MARKER_PREFIX}{workflow_library_identity(library)}{MARKER_SUFFIX}"


def _process_status(pid: Any) -> str:
    """进程三态：alive / dead / unknown（OS 探测委托 `canvas.process_status`）。

    ★ `unknown` **必须算"有人"**——问不出死活时告警是安全方向（漏报才是事故）。
    ★ 输入收窄留在本函数：标记文件是外部 JSON，可能给非整数 / ≤0。
      - 只收真整数与**整数值** float（`2.0` ≡ `2`）；`bool` 是 int 子类但 `true`
        不是 pid，单独排除；字符串 / `None` / 容器一律不收——口径是**类型收窄**，
        `int("12")` 不算数；
      - `2.9` ⇒ unknown：`int()` 会把它截成 2，等于把坏数据问成另一个进程；
      - 非有限 float（`inf`/`NaN`）⇒ unknown：JSON 的 `1e400` 经 `json.loads`
        就是 `inf`，而 `int(inf)` 抛 `OverflowError`（P-77：曾让启动检查裸崩）；
      - 以上每一格都记 warning，不静默；
      - `pid<=0` ⇒ dead（坏数据按陈旧处理，照旧原口径；不给它刷"另一个活进程"假警报）；
      - 超大整数（如 `2**40`）交给 `canvas.process_status` 的范围闸折成 unknown。
    ★ Windows 分支不再经过 `os.kill`（P-74：signal 0 == CTRL_C_EVENT）；判活唯一
      实现在 `canvas.process_status`（kernel32 `OpenProcess`）。
    """
    if isinstance(pid, bool) or not isinstance(pid, (int, float)):
        logger.warning(PID_NOT_INTEGER_WARNING, pid)
        return PROCESS_STATUS_UNKNOWN
    if isinstance(pid, float):
        # ★ 先判有限再判整数：`int(inf)` / `int(nan)` 都会抛（OverflowError /
        # ValueError），而 `is_integer()` 本身安全。两步都不许对坏值抛出去。
        if not math.isfinite(pid) or not pid.is_integer():
            logger.warning(PID_NOT_FINITE_INTEGER_WARNING, pid)
            return PROCESS_STATUS_UNKNOWN
        value = int(pid)
    else:
        value = pid
    if value <= 0:
        return PROCESS_STATUS_DEAD
    return process_status(value)


def _read_marker(marker_path: Path) -> dict[str, Any] | None:
    try:
        payload = json.loads(marker_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _write_marker(marker_path: Path, identity: str) -> None:
    try:
        marker_path.write_text(
            json.dumps(
                {"pid": os.getpid(), "library": identity, "startedAt": int(time.time())},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    except OSError as error:  # 标记写不进去只 warn——检查不许挡启动
        logger.warning("[instance-guard] workflow library marker write failed: %s", error)


def check_workflow_library_single_writer() -> WorkflowLibraryCheck:
    """启动检查：同一库目录被另一个活进程持有 ⇒ 打一句可读警告（**不拒启**）。"""
    from engines.workflow_library import _resolve_workflow_dir

    library = _resolve_workflow_dir(None)
    if not library.is_dir():
        # 库目录还没建 ⇒ 什么都不做：**不许为写标记而 mkdir 库目录**
        #（那会把"配错盘"伪装成"空库"）。
        return WorkflowLibraryCheck(status="library-missing")
    run_dir = _resolve_run_dir()
    if run_dir is None:
        return WorkflowLibraryCheck(status="run-dir-unknown")

    marker_path = workflow_library_marker_path(library, run_dir)
    identity = workflow_library_identity(library)
    previous = _read_marker(marker_path)
    if previous is not None:
        pid = previous.get("pid")
        if pid == os.getpid():
            return WorkflowLibraryCheck(status="same-process", marker_path=marker_path)
        status = _process_status(pid)
        if status in ("alive", "unknown"):
            logger.warning(
                "工作流库正被另一个网关进程使用（持有者 pid=%s，库=%s）：两个写者"
                "同时导入同名工作流可能丢文件——本次只警告、不拒绝启动",
                pid,
                library,
            )
            return WorkflowLibraryCheck(status="shared", marker_path=marker_path)
    _write_marker(marker_path, identity)
    return WorkflowLibraryCheck(
        status="stale-owner" if previous is not None else "first-owner",
        marker_path=marker_path,
    )


__all__ = [
    "EXIT_CODE_WORKSPACE_BUSY",
    "WorkspaceInstanceBusyError",
    "WorkspaceLockHandle",
    "WorkflowLibraryCheck",
    "acquire_workspace_lock",
    "check_workflow_library_single_writer",
    "current_log_file",
    "current_workspace_lock",
    "release_workspace_lock",
    "workflow_library_identity",
    "workflow_library_marker_path",
]
