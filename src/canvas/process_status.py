"""进程死活的三态判定（`alive` / `dead` / `unknown`）——P-74 的单一事实源。

## 为什么放在 `canvas/process_status.py`

判活有三个消费方，分属三层：

- 写侧跨进程锁：`engines.generation_ledger` 的 `_process_status`；
- 读侧所有权快照：`canvas.generation_sweep` 的 `_is_process_alive`；
- 启动守卫：`server.instance_guard` 的 `_process_status`。

`canvas` 是三者共同依赖的**最底层**：`engines` 与 `server` 都已经 import `canvas.*`
（ledger 用 `canvas.durable_write` / `canvas.generation_sweep`，instance_guard 用
`canvas.prune`），而 `canvas` 不 import `engines` / `server`。本模块只 import stdlib，
不会制造循环。放在 `engines` 会让 `canvas` 反向依赖 `engines`；放在 `server` 更糟。

## Windows：**禁止** `os.kill(pid, 0)`（P-74）

Windows 上 `signal.CTRL_C_EVENT == 0`。`os.kill(pid, 0)` 在不同 CPython/操作系统组合下
会走 `GenerateConsoleCtrlEvent`——那不是"探测存在"，而是给控制台进程组**发 Ctrl-C**：
pytest 自己吃 KeyboardInterrupt，整目录跑到某一格就断（门禁失明）。所以 Windows
一律走 stdlib ctypes：
    OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION) → GetExitCodeProcess → CloseHandle
（不引第三方依赖；`CloseHandle` 在 finally 里，正常/异常路径都不漏句柄。）

## 返回值语义（本机 Windows 11 核对；与 POSIX `os.kill(pid, 0)` 同一安全方向）

- OpenProcess 失败 `87`（ERROR_INVALID_PARAMETER：系统里没有这个号）⇒ **dead**；
- 失败 `5`（ERROR_ACCESS_DENIED：**存在但无权打开**，如 System 进程）⇒ **alive**；
  活着才可能"存在但打不开"——绝不能当死而去打破别人正握着的锁；
- 其它失败 / `GetExitCodeProcess` 失败 ⇒ **先响亮记 warning，再按 alive 处置**
  （同一条安全方向：不确认死就不算死）；
- 打开成功：`STILL_ACTIVE(259)` ⇒ alive；其它退出码 ⇒ dead。

## 复核约束（定案，调用方别再各写一套）

1. **259 歧义**：`STILL_ACTIVE` 与"恰好以 259 退出"无法区分。POSIX 的
   `os.kill(pid, 0)` 对僵尸/已退出未回收的进程同样会成功（也判 alive）——两边都是
   "不确认死就不算死"，不会误删别人的锁；代价是极端情况下多等一个 staleMs。
2. **错误码**：87 ⇒ dead；5 ⇒ alive；其它 ⇒ warning ＋ alive。
3. **CloseHandle 成对**：`finally` 里关，正常/异常路径都关。
4. **PID 范围闸**：`pid≤0` / bool / 非整数 / 超出 DWORD ⇒ unknown，**一步都不进
   ctypes**。本机核对 ctypes 对超范围 int **静默截断**（`2**32 + <活 pid>` 真能打开
   那个活进程）——不拦就会把坏锁文件里的天文数字问成某个活进程。
5. **PID 复用**：两平台都拦不住；pid 被系统复用后，"活着"可能已是别人。锁协议本来
   就靠 staleMs 兜底，这里不为它另造机制——两种判活方式在这一格行为一致。
6. **单一事实源**：三个调用方只做各自的输入收窄 / 两态映射，不再自带
   ctypes / `os.kill`。
"""

from __future__ import annotations

import errno
import logging
import os
import sys
from typing import Any, Final

logger = logging.getLogger(__name__)

PROCESS_STATUS_ALIVE: Final = "alive"
PROCESS_STATUS_DEAD: Final = "dead"
PROCESS_STATUS_UNKNOWN: Final = "unknown"

# Windows 的 winerror 与 kernel32 常量（名字带 WIN 以免被当成跨平台语义）。
ERROR_ACCESS_DENIED_WINERROR: Final = 5
ERROR_INVALID_PARAMETER_WINERROR: Final = 87
DEAD_PROCESS_WINERRORS: Final = frozenset({ERROR_INVALID_PARAMETER_WINERROR})
PROCESS_QUERY_LIMITED_INFORMATION_WIN: Final = 0x1000
STILL_ACTIVE_WIN: Final = 259
# Windows pid 是 DWORD；POSIX 侧同样用它做"绝不进系统调用"的上界（超出必然问不出）。
PID_DWORD_MAX: Final = 0xFFFFFFFF

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.GetExitCodeProcess.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.DWORD),
    ]
    _kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL


def _pid_is_queryable(pid: Any) -> bool:
    """范围闸：只放行 `1..PID_DWORD_MAX` 的真整数（bool 是 int 的子类，单独排除）。"""
    return (
        not isinstance(pid, bool)
        and isinstance(pid, int)
        and 0 < pid <= PID_DWORD_MAX
    )


def _windows_process_status(pid: int) -> str:
    """Windows 判活：OpenProcess → GetExitCodeProcess → CloseHandle（语义见模块注释）。

    ★ 绝不退回 `os.kill(pid, 0)`：Windows 上 signal 0 == CTRL_C_EVENT，那是有名的
    "把 Ctrl-C 发进控制台进程组"（P-74）。本函数只认 kernel32 的显式返回值。
    """
    handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION_WIN, False, pid)
    if not handle:
        error = ctypes.get_last_error()
        if error in DEAD_PROCESS_WINERRORS:
            # 87：系统里没有这个号（从未分配/已回收）⇒ 死锁，可以打破。
            return PROCESS_STATUS_DEAD
        if error == ERROR_ACCESS_DENIED_WINERROR:
            # 5：存在但无权打开 ⇒ **活**（活着才可能"存在但打不开"）；
            # 绝不能当死——那会删掉别人正握着的锁。这是预期内的一格，不刷日志。
            return PROCESS_STATUS_ALIVE
        # 其余错误（含 GetLastError 没给值）：问不出确切死活 ⇒ 先留痕，再按活处置。
        logger.warning(
            "Windows 判活时 OpenProcess 失败（pid=%s，winerror=%s）："
            "按「活着」处置（不删锁）",
            pid,
            error,
        )
        return PROCESS_STATUS_ALIVE

    try:
        exit_code = wintypes.DWORD()
        if not _kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            logger.warning(
                "Windows 判活时 GetExitCodeProcess 失败（pid=%s，winerror=%s）："
                "按「活着」处置（不删锁）",
                pid,
                ctypes.get_last_error(),
            )
            return PROCESS_STATUS_ALIVE
        # 259 歧义：STILL_ACTIVE 与"恰好以 259 退出"不可区分（已知边界，见模块注释）。
        if exit_code.value == STILL_ACTIVE_WIN:
            return PROCESS_STATUS_ALIVE
        return PROCESS_STATUS_DEAD
    finally:
        # 成对关闭：正常返回与异常路径都走这里，不泄漏句柄。
        _kernel32.CloseHandle(handle)


def process_status(pid: Any) -> str:
    """进程死活的三态判定：alive / dead / unknown。

    ★ 本函数**永不抛**（catch-all）：凡是"问不出来"的，一律折成 `unknown`，一个异常都不许
    穿出去（★ Windows 的 `ERROR_ACCESS_DENIED` 与其它未知错误按"活"处置——那是锁侧
    既定的安全方向，不是 `unknown`；两者都不会当场删锁，区别只在 mtime 那一格）。

    ★ Windows 分支**不经过 `os.kill`**（P-74：signal 0 == CTRL_C_EVENT，会给控制台
    进程组发 Ctrl-C）；改走 `_windows_process_status` 的 kernel32 显式调用。POSIX
    保留 `os.kill(pid, 0)`——那里 0 号信号就是"探测存在"，没有控制台副作用。
    """
    if not _pid_is_queryable(pid):
        logger.warning(
            "pid 问不了死活（%r）：不是可查询的 pid（1..%s）——"
            "按「问不出死活」处置（锁侧落到 mtime 那一格，不删锁）",
            pid,
            PID_DWORD_MAX,
        )
        return PROCESS_STATUS_UNKNOWN

    if sys.platform == "win32":
        return _windows_process_status(pid)

    try:
        os.kill(pid, 0)
    except ProcessLookupError:  # POSIX 的"没这个进程"（errno = ESRCH）
        return PROCESS_STATUS_DEAD
    except OverflowError:
        # 号大到连 C 的整数都装不下：`os.kill` 在进系统调用**之前**就抛（本机核对
        # `os.kill(99999999999999999999, 0)` ⇒ `Python int too large to convert to C int`）。
        # ★ 这**不是**"死"——是"问都问不出去"⇒ 与 EPERM 同一格（`unknown` ⇒ mtime 判，
        # 不删锁）。
        # Why 必须在这里兜住：漏出去就是个裸的 `OverflowError`——不是
        # `GenerationLedgerError`，调用方接不住，盘上一个坏字节的锁文件会变成
        # "整个 begin 崩掉"。
        logger.warning(
            "pid 大到问不出来（%s）：os.kill 抛 OverflowError——"
            "按「问不出死活」处置（锁侧落到 mtime 那一格，不删锁）",
            pid,
        )
        return PROCESS_STATUS_UNKNOWN
    except OSError as exc:
        if exc.errno == errno.ESRCH:
            return PROCESS_STATUS_DEAD
        return PROCESS_STATUS_UNKNOWN
    return PROCESS_STATUS_ALIVE
