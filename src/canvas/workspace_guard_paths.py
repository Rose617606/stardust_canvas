r"""工作区守卫的**路径常量单一出处**（P-117 结构收口）。

Why 单独成一个无依赖模块：锁路径有两个消费者，而两边的 import 方向相反——

- `server/instance_guard.py`：取锁、建/开锁文件；
- `canvas/archive_bundler.py`：导出排除表（锁文件被网关持有时读不了）。

`canvas` 在 `server` 之下，`canvas` 不能在模块级 import `server`（会成环，见
`canvas/asset_missing.py` 的 `_current_echo_gate` 同名 Why）；把纯常量放在
`canvas` 侧，两边都只依赖它，谁也不依赖谁，值只有一份、不会漂。

⚠️ 改这里的值等于改**已在盘上存在的锁文件名**：旧进程持有的
`.stardust/workspace-guard.lock` 会变成无人认领的普通文件，而新进程会锁另一个名字
⇒ 同一工作区可能被两个网关同时写。改名前必须先确认没有历史版本进程还在跑。
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from canvas import internal_storage

LOCK_DIR_NAME: Final = internal_storage.WRITE_INTERNAL_DIR_NAME
LOCK_FILE_NAME: Final = "workspace-guard.lock"

# 导出排除表用的、相对项目根的 POSIX 路径（`matches_any_subpath` 的等值/前缀口径）。
# 只有 `.stardust` 一代。
WORKSPACE_GUARD_LOCK_SUBPATH: Final = internal_storage.internal_relative_subpath(
    LOCK_FILE_NAME
)
WORKSPACE_GUARD_LOCK_SUBPATHS: Final = internal_storage.internal_relative_subpaths(
    LOCK_FILE_NAME
)


def resolve_lock_path(workspace_dir: str | Path, *, for_write: bool = False) -> Path:
    """锁文件路径：只有 `.stardust`。"""
    return internal_storage.internal_subpath(
        workspace_dir, LOCK_FILE_NAME, for_write=for_write
    )
