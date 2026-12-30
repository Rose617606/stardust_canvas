r"""把 `(client, arguments)` 的处理函数收成注册表要的 `(arguments)` —— **一处**。

## 为什么单独一个模块

最初 `canvas_read.py` 与 `canvas_write.py` 各写了一份同形的 `_bind`（那时只有两个
调用方，各自那份的 docstring 写着"同另一个模块的 `_bind`"）。后来又进两个族（类 6 / 类 4）
⇒ **四份同形副本**，而它们内容完全相同（工程规范底线第 4 条：重复 >3 行必须抽取）。

这里只放这一个工厂：注册表要的是"收一个 `arguments`、回一个结果"的协程，而每个工具
处理函数都还要 client —— 收口一处，改只改这里。

## 为什么是显式工厂、不是闭包字面量

闭包在循环里会**晚绑定**（第一版正是那样：四个工具全指向最后一个 handler）。
拆成一个显式工厂就没有这个坑——这一点在四个模块里都得成立，所以它属于共享件。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from mcp import types

from mcp_server.client import CanvasHttpClient

# 一个工具处理函数的签名：收 client 与**原始** arguments（已过 schema 校验）。
BoundHandler = Callable[[CanvasHttpClient, Mapping[str, Any]], Awaitable[types.CallToolResult]]


def bind_client(client: CanvasHttpClient, handler: BoundHandler) -> Callable[..., Any]:
    """把 client 收进闭包，交出注册表要的 `(arguments) -> 结果`。"""

    async def bound(arguments: Mapping[str, Any]) -> types.CallToolResult:
        return await handler(client, arguments)

    return bound


__all__ = ["BoundHandler", "bind_client"]
