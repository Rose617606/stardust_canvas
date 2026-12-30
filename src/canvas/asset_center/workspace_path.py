"""工作区路径解析：`safe_resolve` 与 `safe_resolve_allow_absolute` 两方法。

为什么本包自建、不复用 `media_files.safe_resolve`：M1 那份是**记录过的差异**——
它在词法层之外多加了 `realpath` 第二层（挡目录联结），错误类型是
`PathTraversalError`；而 `appendAttachmentFromWorkspace`（#9，本包）那一路只
要**词法层**（resolve 之后用 relative 判越界），
错误文案是 `检测到路径越界：<rel>`。本模块按这两段的语义实现，
不继承 M1 的差异。

关键语义：

- `safe_resolve`：把基目录与相对路径 resolve 之后，判相对路径是否以 `..`
  开头或为绝对路径——越界抛 `检测到路径越界：<rel>`。词法层
  **只判 `..` 分量**：工作区里一个真叫 `..foo` 的文件会被误伤（语义自带，不改）。
- `safe_resolve_allow_absolute`：绝对路径直接 resolve 放行，
  相对路径仍走 `safe_resolve`。
- 绝对路径判据用 `js_is_absolute_win32`（node:path win32 `isAbsolute`：
  `/foo`、`\\foo`、`C:\foo` 都算绝对）。
"""

from __future__ import annotations

import os
from typing import Any

from canvas.asset_center import helpers
from canvas.asset_center.error_envelope import BadRequestError


def _relative_escapes(base: str, resolved: str) -> bool:
    """node:path（win32）relative 越界判据的等价物。

    JS 的 relative 跨盘返回**绝对路径**（isAbsolute 拦住）；同盘
    越界返回 `..\\...`（startsWith("..") 拦住）。Python `os.path.relpath` 跨盘
    抛 `ValueError`（同判越界），同盘越界同样返回 `..\\` 开头。
    """
    try:
        relative = os.path.relpath(resolved, base)
    except ValueError:
        return True
    return relative.startswith("..") or os.path.isabs(relative)


class WorkspacePaths:
    """工作区路径解析服务：词法层越界判（M6-c 用）。"""

    def __init__(self, base_dir: str) -> None:
        self.base_dir = base_dir

    def safe_resolve(self, rel: str) -> str:
        """相对路径解析：越界抛 `检测到路径越界：<rel>`。"""
        resolved = helpers.js_path_resolve(self.base_dir, rel)
        if _relative_escapes(self.base_dir, resolved):
            raise BadRequestError(f"检测到路径越界：{rel}")
        return resolved

    def safe_resolve_allow_absolute(self, path_value: Any) -> str:
        """绝对路径直接放行，相对路径走 `safe_resolve`。"""
        if helpers.js_is_absolute_win32(path_value):
            return helpers.js_path_resolve(path_value)
        return self.safe_resolve(path_value)
