"""关停标记与进程关停事件（G-02 恢复编排 4-A 的前置件）。

## 标记文件与读写

| 这一格 | 契约 |
|---|---|
| 标记文件 | `SHUTDOWN_MARKER_FILE = "gateway-shutdown.marker"`，落点 `<工作区根>/.stardust/`，与在途账本同一个目录 |
| 写标记 | 原子写入 `{writtenAt: 毫秒时间戳, signal: 信号或 null}`；失败只 warn、不抛 |
| 读并删 | 标记在 ⇒ 删掉（删失败吞掉）⇒ 干净；标记不在且**有记录** ⇒ unclean |

## 标记只喂日志，不参与恢复决策

unclean 只记一条 warn；恢复与否看的是账本里有没有记录。

## 进程关停事件

本仓的进程模型是一个进程一个工作区，所以关停请求做成**模块级一次性的关停请求**：

- `request_shutdown()`：关停那一刻置位（lifespan 退场调）；
- `shutdown_requested()`：引擎在 `_settle_ledger` 前读它（本要清账、已关停 ⇒ 改留）；
- `reset_shutdown_request()`：进程/应用启动时清（测试里也靠它隔离）。
"""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path
from typing import Any, Final

from canvas import internal_storage
from canvas.durable_write import replace_durably

logger = logging.getLogger(__name__)

# 标记文件名。
SHUTDOWN_MARKER_FILE: Final = "gateway-shutdown.marker"

# 原子写的临时名（同目录；`replace_durably` 只收不带分隔符的名字）。
TMP_NAME_SUFFIX: Final = ".tmp"

# 标记文件的三态读取结果。
_MARKER_PRESENT: Final = "present"
_MARKER_ABSENT: Final = "absent"
_MARKER_UNKNOWN: Final = "unknown"

# 关停请求（进程级；见模块 docstring）。
_shutdown_requested = threading.Event()


def request_shutdown() -> None:
    """置位"本进程正在关停"（lifespan 退场 / 生产退出那一跳）。"""
    _shutdown_requested.set()


def reset_shutdown_request() -> None:
    """清掉关停请求（应用启动 / 测试隔离）。"""
    _shutdown_requested.clear()


def shutdown_requested() -> bool:
    """本进程是否已进入关停。"""
    return _shutdown_requested.is_set()


def shutdown_marker_path(workspace_dir: Path | str) -> Path:
    """`<工作区>/<内部目录>/gateway-shutdown.marker`（读目录级）。"""
    return internal_storage.internal_subpath(workspace_dir, SHUTDOWN_MARKER_FILE)


def write_shutdown_marker(
    workspace_dir: Path | str, *, signal: str | None = None
) -> None:
    """写干净退出的标记；写失败只 warn、不抛。"""
    target = internal_storage.internal_subpath(
        workspace_dir, SHUTDOWN_MARKER_FILE, for_write=True
    )
    body = _shutdown_marker_body(signal)
    try:
        _write_marker_atomically(target, body)
    except OSError:
        logger.warning(
            "写关停标记失败（%s）——下一轮会被判成 unclean（只有日志后果）",
            target,
            exc_info=True,
        )


def _shutdown_marker_body(signal: str | None) -> bytes:
    """标记 JSON：毫秒时间戳 ＋ 退出信号。"""
    return json.dumps(
        {"writtenAt": int(time.time() * 1000), "signal": signal},
        ensure_ascii=False,
    ).encode("utf-8")


def _write_marker_atomically(target: Path, body: bytes) -> None:
    """同目录临时文件 ＋ 原子替换。"""
    replace_durably(
        target,
        lambda handle: handle.write(body),
        tmp_name=f".{target.name}{TMP_NAME_SUFFIX}",
    )


def detect_and_clear_unclean_marker(
    workspace_dir: Path | str, *, has_records: bool
) -> bool:
    """读并删标记；只有"无标记 **且** 有记录"才判 unclean。"""
    marker = shutdown_marker_path(workspace_dir)
    state = _marker_presence(marker)
    if state == _MARKER_ABSENT:
        return has_records
    if state == _MARKER_UNKNOWN:
        return False
    _clear_marker(marker)
    return False


def _marker_presence(marker: Path) -> str:
    """标记文件存在性三态：present / absent / unknown。"""
    try:
        marker.stat()
    except FileNotFoundError:
        return _MARKER_ABSENT
    except OSError:
        logger.warning("读关停标记失败（%s）——按「有标记」处置", marker, exc_info=True)
        return _MARKER_UNKNOWN
    return _MARKER_PRESENT


def _clear_marker(marker: Path) -> None:
    """删标记；删失败只留痕。"""
    try:
        marker.unlink()
    except OSError:
        logger.warning("删关停标记失败（%s），忽略", marker, exc_info=True)


__all__: list[str] = [
    "SHUTDOWN_MARKER_FILE",
    "detect_and_clear_unclean_marker",
    "request_shutdown",
    "reset_shutdown_request",
    "shutdown_marker_path",
    "shutdown_requested",
    "write_shutdown_marker",
]
