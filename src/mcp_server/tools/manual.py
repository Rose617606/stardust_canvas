r"""本包新增的一件工具 `read_manual`：agent 自己去取手册。

## 它打哪儿

不打路由——读的是**服务器自己那份 checkout 里的文档**（`mcp_server/manual.py` 那张
目录表）。所以本模块是本包第二个**不经过网关**的落点（第一个是纯文本处理那一族，
见 `mcp_server/__init__.py` 的「三处进程内」）：它只读盘、不改盘、不碰画布，
绕不开任何并发保护。

## 入参出参

| | |
|---|---|
| 入参 | `path?`（**可选**，仓库根相对路径）。不带 = 取目录表 |
| 出参（目录表） | `{manual: [{path, title, summary, available}, …]}` |
| 出参（文件） | `{path, kind:"file", bytes, text}` |
| 出参（目录） | `{path, kind:"directory", entries:[{name, kind, bytes}, …]}` |
| 失败 | `Error: <message>` ＋ `isError`（照本包统一形状 `registry.error_result`） |

成功一律 `structured_content` ＋ 同一份紧凑 JSON 文本（`registry.structured_result`），
与其余 36 件同形——**agent 不必学第二套读法**。

## 为什么处理函数收 client 却不用它

`bind_client`（绑定模块）要的是 `(client, arguments)` 签名，注册表也只认那一种。
本文件与网关无关，签名照样带上、收下不用——**不为此在注册表里开第二条签名路**：
一条签名路是"36 件 + 1 件都归 `ToolRegistry.call` 一处翻异常"的前提。

## 事件循环规矩

`manual.py` 那几个函数是同步的（stat / read 都阻塞）⇒ 这里整体包 `asyncio.to_thread`
（工程规范第 1 条，机器闸（异步阻塞 I/O 检查脚本））。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from typing import Any, Final

from mcp import types

from mcp_server.client import CanvasHttpClient
from mcp_server.manual import (
    MANUAL_TOOL_NAME,
    manual_index,
    read_manual_entry,
)
from mcp_server.registry import (
    ToolRegistry,
    ToolSpec,
    error_result,
    structured_result,
)
from mcp_server.tools.binding import bind_client

logger = logging.getLogger(__name__)

#: 工具描述。本包新增，按规范写工具描述：说什么、什么时候用、
#: 入参怎么给。既有工具面的描述表里没有本文件，这是刻意的
#: （那张表的合约是"逐项等同既定工具面"，见 `mcp_server/manual.py` 模块头）。
MANUAL_DESCRIPTION: Final = (
    "Read this canvas server's manual: the agent-facing guide shipped in the server's own "
    "checkout — what the canvas expects of an agent, its conventions, and where the "
    "coordinate rules live. Call with no arguments for the table of contents, then pass "
    "one of the listed `path` values to read that entry; a directory `path` lists what it "
    "contains. Entries are the repository's own documents, read verbatim — this tool "
    "returns their current text, it does not summarize them."
)

#: 入参 schema。照 2026-07-28 的 MUST：根必须是 `type: "object"`（`Skill` 记的
#: 规范要点："no-arg tools: {"type":"object","additionalProperties":false}"）；
#: 这里有一个**可选**属性，照本包其余 36 件的对应形状写（`properties` 里出现、
#: 不进 `required`）。
MANUAL_INPUT_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "path": {
            "type": "string",
            "description": (
                "目录表中某一项的仓库相对路径（文件或目录）；"
                "省略时返回目录表本身。"
            ),
        }
    },
}


def _text(value: Any) -> str | None:
    """非字符串当"没给"（与资产中心工具的 `_text` 同一落法）。"""
    return value if isinstance(value, str) else None


async def read_manual(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> types.CallToolResult:
    """`read_manual`：不带 `path` 回目录表，带了回那一条（文件正文 / 目录清单）。"""
    del client  # 本文件不走网关（模块头有 Why）；签名照注册表那一种。
    requested = _text(arguments.get("path"))
    if requested is None:
        # 目录表要 stat 每一行（`available` 是现测的）⇒ 同样是阻塞 I/O，一起进线程。
        entries = await asyncio.to_thread(manual_index)
        return structured_result({"manual": entries})
    payload, problem = await asyncio.to_thread(read_manual_entry, requested)
    if problem is not None:
        return error_result(problem)
    assert payload is not None  # `problem is None` ⇒ payload 必在（两个返回值同生同灭）
    return structured_result(payload)


def register_manual_tool(registry: ToolRegistry, client: CanvasHttpClient) -> None:
    """把 `read_manual` 挂上。

    **挂在既有 36 件工具之后**：前 36 件的次序由 `register_all_tools` 那张表钉住；
    本文件不在契约面内，只能追加在末尾。
    """
    registry.register(
        ToolSpec(
            name=MANUAL_TOOL_NAME,
            description=MANUAL_DESCRIPTION,
            input_schema=MANUAL_INPUT_SCHEMA,
        ),
        bind_client(client, read_manual),
    )


__all__ = [
    "MANUAL_DESCRIPTION",
    "MANUAL_INPUT_SCHEMA",
    "read_manual",
    "register_manual_tool",
]
