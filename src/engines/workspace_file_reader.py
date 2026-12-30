r"""`read_file` 实现：工作区里一个文本文件的读口（引擎边界的接缝）。

## 这一件在链上的位置

画布按一下 → `canvas.group_execution` 的 `CanvasGroupExecutor.compose_media_prompt`
→（提示词里带文本引用时）：

```python
resolved = self.workspace_path.safe_resolve(prepared_path)
contents.append(trim_text(await self.read_file(resolved)))
```

→ **本文件** → 盘上那个文件。

## 期望值从哪来（每一格都有出处，复核可逐格对照）

| 这一段 | 出处 |
|---|---|
| 契约形状：一个 `(str) -> Awaitable[str]` 的**可调用件**（不是对象上的方法） | `src/canvas/group_execution.py` 的 `CanvasGroupExecutor.read_file` |
| 传进来的是**已经 `safe_resolve` 过的绝对路径** | 同上 |
| `.trim()` 是**执行器**的活（`trim_text(...)`）——读口原样回全文 | 同上 |
| 读不到（不存在 / 越界）由执行器那一格吞成空串并记 warning（引用 URI 除外，原样上抛） | 同上 |
| 越界判据与异常（`Path traversal detected`） | `src/canvas/asset_center/workspace_path.py` 的 `safe_resolve` |

## 两个决定，都有理由

1. **本读口自己再闸一次**（`safe_resolve`），不裸开：执行器虽然已经解析过，但"能读盘上
   任何文件"是个太锋利的契约——将来多一个调用方（接缝就是给人接的），锋利的那一面
   会先咬人。底座用的是**同一个** `WorkspacePaths`（接线里传的就是执行器那一份），
   所以这一次再闸在可达输入上与上一跳同判。
2. **编码按 Node 的 utf8 语义**：`errors="replace"`。Node 的
   `readFile(path, "utf8")` 遇到非法字节是换成 U+FFFD，**不抛**；严格解码会把
   "这个文件不是 UTF-8"变成一次异常，于是执行器把它当"读不到"吞成空串——参考文本
   **静默消失**（禁止静默失败，工程规范底线第 7 条）。两边一样地坏，但一样地**看得见**。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

__all__ = ["WorkspaceFileReader"]

TEXT_ENCODING = "utf-8"
# Node 的 utf8 解码语义（见模块 docstring 第 2 条）。
TEXT_DECODE_ERRORS = "replace"


def _read_text(path: str) -> str:
    """阻塞读（调用方丢线程池）：整篇读进内存，**不截断、不转换**。"""
    return Path(path).read_text(encoding=TEXT_ENCODING, errors=TEXT_DECODE_ERRORS)


class WorkspaceFileReader:
    """`CanvasGroupExecutor.read_file` 的实现（引擎边界上的工作区读口）。

    `workspace_path` 只要求有一个 `safe_resolve(rel)`（同 `WorkspacePaths` 的形状）
    ——与 `engines/vault_assets.py` 同一条口径：不为了注解引一条反向依赖。
    """

    def __init__(self, workspace_path: Any) -> None:
        if workspace_path is None:
            raise ValueError(
                "WorkspaceFileReader requires a WorkspacePaths instance — got None"
            )
        self.workspace_path = workspace_path

    async def __call__(self, path: str) -> str:
        """读一个文件（`path` 可以是绝对路径，执行器传的就是；越界抛，见模块 docstring）。"""
        # 路径是**外部输入**（画布上的引用路径最终来自用户）：先校验再处理（规范第 6 条）。
        if not isinstance(path, str) or path == "":
            raise ValueError(
                f"file path must be a non-empty string, got {type(path).__name__}"
            )
        resolved = self.workspace_path.safe_resolve(path)
        return await asyncio.to_thread(_read_text, resolved)
