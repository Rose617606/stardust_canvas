"""索引文件的只读打开口（保留的包内接缝）。

本仓不提供只读降级打开：索引库只经由 `VaultStore.open` 按 `.stardust` 路径打开。
本模块保留同名符号，供包内导入面与哨兵测试引用；调用即抛 `RuntimeError`。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path


def _open_index_read_only(
    path: str | Path, *, workspace_dir: str | Path
) -> sqlite3.Connection:
    """只读降级不开：调用即抛 `RuntimeError`。"""
    raise RuntimeError(
        "read-only index opening is not supported; open the workspace index "
        f"through VaultStore ({workspace_dir!r})"
    )
