r"""`memory` 工具：一个 `action` 取代一族 CRUD 调用（`list` / `read` / `write` /
`delete` / `search`），执行落到本仓**既有**的记忆五条路由上
（`src/server/routers/memory.py`）。

| action | 路由 | 回体 |
|---|---|---|
| `list` | `GET /api/memory?scope=` | `{action:"list", entries}` |
| `search` | `GET /api/memory/search?q&scope&type` | `{action:"search", entries}` |
| `read` | `GET /api/memory/{scope}/{name}` | `{action:"read", frontmatter, body, path}` |
| `write` | `POST /api/memory` | `{action:"write", path, created}` |
| `delete` | `DELETE /api/memory/{scope}/{name}` | `{action:"delete", deleted}` |

## 三项决定 agent 看到哪一句的次序

1. `list` / `search` 先过**作用域折算**（本文件 `resolve_list_search_scope`）：
   user 记忆被关掉时，`scope="user"` ⇒ 空清单、`scope="all"` ⇒ 退成 `project`
   （没有工作区则空清单）——**都是 200 的空结果，不是错误**；
2. `read` / `delete` / `write` 先过两句闸：`scope` 必须是 `user`/`project`、
   `name` 必填，**次序在 action 分派之前**；
3. 用户记忆被关掉时的分支**三样处置**：`read` ⇒ 报错
   （`记忆不存在：user/<name>` ＋ 一句"先用 list 看规范名"的注解）；
   `write` ⇒ 报错（`user memory is disabled: cannot write user/<name>`，
   开关关着就不落 user 条目）；`delete` ⇒ `{deleted:false}`（不是错）。

## 写路径的禁用闸

`read` / `delete` / `write` 三处共用同一个判据（`_user_memory_scope_disabled`：
`scope="user"` 且开关关着）。`write` 在字段自检之前就拒——关闭状态下不碰路由，
不给"开关关着却仍能写出一份用户记忆"留口子。

## 四处刻意的行为选择

| 处 | 行为 | 为什么 |
|---|---|---|
| 用户记忆开关的判据来路 | 读 `<projectRoot>/<内部目录>/storage.json` 的 `preferences.loadUserMemory`，缺省看 `STARDUST_LOAD_USER_MEMORY !== "0"`（本文件 `read_workspace_load_user_memory`） | `projectRoot` 是工具入参，本机读一个小 JSON 即可；读盘走 `to_thread`（事件循环规矩） |
| `projectRoot` 的**默认值** | **不注入**（缺省就是"没给"） | 外部调用方不提供这一格；它只影响上面的用户记忆开关与路由目标——本仓路由的工作区由**服务端**定，所以缺省时行为＝只看环境变量那一支 |
| `write` 的 `source` / `extracted_at` | **带不进去**（记 warning） | 本仓 `POST /api/memory` 的 DTO 白名单只收七键（`src/server/routers/memory.py` 的 `_WRITE_BODY_SPEC`）。写入本身照常发生 |
| `write` 后那条"手工写入"通知 | **不发** | 那是一条会话面路由，本仓没有对应实现（也不影响记忆内容本身） |
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import Mapping
from typing import Any, Final

from canvas import internal_storage
from mcp_server.client import CanvasHttpClient
from mcp_server.errors import CanvasRouteError
from canvas.value_semantics import trim_text
from mcp_server.descriptions import DESCRIPTIONS
from mcp_server.registry import ToolRegistry, ToolSpec, error_result, structured_result
from mcp_server.schemas import MEMORY_INPUT
from mcp_server.tools.binding import bind_client

logger = logging.getLogger(__name__)

ACTION_LIST: Final = "list"
ACTION_READ: Final = "read"
ACTION_WRITE: Final = "write"
ACTION_DELETE: Final = "delete"
ACTION_SEARCH: Final = "search"

# 作用域三值；`all` 只在 list/search 的折算里有特殊处理。
SCOPE_USER: Final = "user"
SCOPE_PROJECT: Final = "project"
SCOPE_ALL: Final = "all"

# 用户记忆开关：`<projectRoot>/<内部目录>/storage.json` 的
# `preferences.loadUserMemory`。
LOAD_USER_MEMORY_ENV: Final = "STARDUST_LOAD_USER_MEMORY"
# 环境变量判据 `STARDUST_LOAD_USER_MEMORY != "0"`——**只认这个字面量**。
LOAD_USER_MEMORY_DISABLING_VALUE: Final = "0"

# 两句参数闸与两条必填消息的文案模板。
SCOPE_REQUIRED_TEMPLATE: Final = "scope must be 'user' or 'project' for memory {action}"
NAME_REQUIRED_TEMPLATE: Final = "name is required for memory {action}"
QUERY_REQUIRED_MESSAGE: Final = "query is required for memory search"
WRITE_FIELDS_REQUIRED_MESSAGE: Final = (
    "type, description, and body are required for memory write"
)
# 「记忆不存在：」的补注文案；注意破折号两侧的空格。
NOT_FOUND_HINT: Final = (
    ". Call memory with action=list first to see canonical names — pass the frontmatter "
    '`name` (e.g. "main-character-anchor"), not the filename stem.'
)
NOT_FOUND_PREFIX: Final = "记忆不存在："
# 用户记忆被关掉时 write 的拒绝文案（read 那一支用 not-found 掩蔽，write 必须明说）。
USER_MEMORY_DISABLED_WRITE_TEMPLATE: Final = (
    "user memory is disabled: cannot write {scope}/{name}"
)


def _text(value: Any) -> str | None:
    """非字符串一律当"没给"（只认 `str`）。"""
    return value if isinstance(value, str) else None


def read_workspace_load_user_memory(project_root: str | None) -> bool | None:
    """读工作区的用户记忆开关：那个布尔或 `None`。

    四条防御（读不到/不是对象/`preferences` 不是对象/值不是布尔 ⇒ `None`），
    另加一条：**读盘异常也回 `None`**（读不到不算数）。
    """
    if not project_root:
        return None
    path = str(internal_storage.internal_subpath(project_root, "storage.json"))
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            parsed = json.load(handle)
    except (OSError, ValueError, RecursionError) as error:
        logger.debug("memory：读工作区 storage.json 失败（按没配处理）：%s", error)
        return None
    if not isinstance(parsed, dict):
        return None
    preferences = parsed.get("preferences")
    if not isinstance(preferences, dict):
        return None
    value = preferences.get("loadUserMemory")
    return value if isinstance(value, bool) else None


def user_memory_enabled(configured: bool | None) -> bool:
    """用户记忆开关：工作区那格优先，否则看环境变量。"""
    if configured is not None:
        return configured
    return os.environ.get(LOAD_USER_MEMORY_ENV) != LOAD_USER_MEMORY_DISABLING_VALUE


async def _user_memory_enabled(project_root: str | None) -> bool:
    """上面两件的异步门（读盘走 `to_thread`——事件循环规矩）。"""
    configured = await asyncio.to_thread(
        read_workspace_load_user_memory, project_root
    )
    return user_memory_enabled(configured)


def resolve_list_search_scope(
    scope: str | None, project_root: str | None, *, user_enabled: bool
) -> tuple[str | None, bool]:
    """作用域折算：回 `(作用域, 是否空)`

    - 用户记忆开着 ⇒ 原样透传 `scope`（`None` 就是"没给"，路由按 `all` 解）；
    - 关着且要 `user` ⇒ **空**（200 空清单）；
    - 关着且要 `all` ⇒ 退成 `project`（**没有** `projectRoot` 时才是空）；
    - 关着且要 `project` ⇒ 原样。
    """
    requested = scope if isinstance(scope, str) else SCOPE_ALL
    if user_enabled:
        return scope, False
    if requested == SCOPE_USER:
        return None, True
    if requested == SCOPE_ALL:
        if not project_root:
            return None, True
        return SCOPE_PROJECT, False
    return requested, False


def _user_memory_scope_disabled(scope: Any, *, user_enabled: bool) -> bool:
    """被关掉的用户记忆作用域：`scope="user"` 且开关关着时为真。"""
    return scope == SCOPE_USER and not user_enabled


def disabled_user_memory_read_error(scope: Any, name: str, *, user_enabled: bool) -> str | None:
    """被关掉的用户记忆读：只有 `scope="user"` 那一支会响。"""
    if not _user_memory_scope_disabled(scope, user_enabled=user_enabled):
        return None
    return f"{NOT_FOUND_PREFIX}{SCOPE_USER}/{name}"


def annotate_not_found(message: str) -> str:
    """`记忆不存在：` 那类错误补一句怎么找对名字。"""
    if not message.startswith(NOT_FOUND_PREFIX):
        return message
    return f"{message}{NOT_FOUND_HINT}"


def _error_text(error: Exception) -> str:
    """把异常翻成一句（路由错误带码；其余用 `str`）。"""
    describe = getattr(error, "describe", None)
    if callable(describe):
        return str(describe())
    return str(error)


async def memory(client: CanvasHttpClient, arguments: Mapping[str, Any]) -> Any:
    """`memory` 工具入口：一个 action 分派五条路。

    失败一律 `error_result`（`Error: <message>` ＋ `isError`）；
    `read` 那一支的"查无"多一句注解（`annotate_not_found`）。
    """
    action = arguments.get("action")
    scope = _text(arguments.get("scope"))
    name = _text(arguments.get("name"))
    project_root = _text(arguments.get("projectRoot"))
    user_enabled = await _user_memory_enabled(project_root)

    if action == ACTION_LIST:
        resolved_scope, empty = resolve_list_search_scope(
            scope, project_root, user_enabled=user_enabled
        )
        if empty:
            return structured_result({"action": ACTION_LIST, "entries": []})
        result = await client.list_memories(scope=resolved_scope)
        return structured_result(
            {"action": ACTION_LIST, "entries": _entries(result)}
        )

    if action == ACTION_SEARCH:
        query = _text(arguments.get("query")) or ""
        if trim_text(query) == "":
            return error_result(QUERY_REQUIRED_MESSAGE)
        resolved_scope, empty = resolve_list_search_scope(
            scope, project_root, user_enabled=user_enabled
        )
        if empty:
            return structured_result({"action": ACTION_SEARCH, "entries": []})
        result = await client.search_memories(
            query=query, scope=resolved_scope, memory_type=_text(arguments.get("type"))
        )
        return structured_result(
            {"action": ACTION_SEARCH, "entries": _entries(result)}
        )

    # 下面三条共用的两句闸（次序：scope 先、name 后）。
    if scope is None or scope == SCOPE_ALL:
        return error_result(SCOPE_REQUIRED_TEMPLATE.format(action=action))
    if name is None or name == "":
        return error_result(NAME_REQUIRED_TEMPLATE.format(action=action))

    if action == ACTION_READ:
        disabled = disabled_user_memory_read_error(
            scope, name, user_enabled=user_enabled
        )
        if disabled is not None:
            return error_result(annotate_not_found(disabled))
        try:
            result = await client.read_memory(scope, name)
        except Exception as error:  # noqa: BLE001 —— 只把记忆层错误转成结果，其余继续抛
            if not _is_memory_error(error):
                raise
            return error_result(annotate_not_found(_error_text(error)))
        return structured_result(
            {
                "action": ACTION_READ,
                "frontmatter": result.get("frontmatter") or {},
                "body": result.get("body"),
                "path": result.get("path"),
            }
        )

    if action == ACTION_DELETE:
        disabled = disabled_user_memory_read_error(
            scope, name, user_enabled=user_enabled
        )
        if disabled is not None:
            # ★ 与 `read` **不同**：这一支回 `{deleted:false}`，不是错。
            return structured_result({"action": ACTION_DELETE, "deleted": False})
        result = await client.delete_memory(scope, name)
        return structured_result(
            {"action": ACTION_DELETE, "deleted": result.get("deleted")}
        )

    if action == ACTION_WRITE:
        if _user_memory_scope_disabled(scope, user_enabled=user_enabled):
            return error_result(
                USER_MEMORY_DISABLED_WRITE_TEMPLATE.format(scope=scope, name=name)
            )
        memory_type = _text(arguments.get("type"))
        description = _text(arguments.get("description"))
        body = arguments.get("body")
        if memory_type is None or description is None or body is None:
            return error_result(WRITE_FIELDS_REQUIRED_MESSAGE)
        if memory_type != "asset-pin":
            # 模块头那张表记录的行为选择：非 asset-pin 写入不带 `source` /
            # `extracted_at`——本仓那条 DTO 收不下它们，写入照常但这两格不进盘。
            logger.warning(
                "memory：write 的 source/extracted_at 收下但不生效——本仓 POST /api/memory "
                "的 DTO 只收七键（见 routers/memory.py 的模块头）"
            )
        payload: dict[str, Any] = {
            "scope": scope,
            "name": name,
            "type": memory_type,
            "description": description,
            "body": body,
        }
        for key in ("asset_uri", "asset_modality"):
            value = _text(arguments.get(key))
            if value is not None:
                payload[key] = value
        result = await client.write_memory(payload)
        return structured_result(
            {
                "action": ACTION_WRITE,
                "path": result.get("path"),
                "created": result.get("created"),
            }
        )

    # schema 把 action 限成五值；走到这里是调用方绕过了校验（与其余非法入参同处置）。
    return error_result(f"unsupported action: {action!r}")


def _entries(result: Mapping[str, Any]) -> list[Any]:
    """路由回的 `{entries}` → 一列（缺/非数组 ⇒ 空列，不静默编条目）。"""
    entries = result.get("entries")
    return entries if isinstance(entries, list) else []


def _is_memory_error(error: Exception) -> bool:
    """这条异常是不是"记忆那一层"的（本包只认 `CanvasRouteError` 那一族）。

    Why 不引 `src/server/routers/memory.py` 的 `MemoryStoreError`：本包**不 import**
    既有 `server/` 代码（零接触隔离）。判据落回"路由拒绝"这一格——该路由模块的
    `_store_error_response` 把 store 两类错都翻成 `{code, message}` 的 4xx。
    """
    return isinstance(error, CanvasRouteError)


def register_memory_tools(registry: ToolRegistry, client: CanvasHttpClient) -> None:
    """挂 `memory`（**一件**）。"""
    registry.register(
        ToolSpec(
            name="memory",
            description=DESCRIPTIONS["memory"],
            input_schema=MEMORY_INPUT,
        ),
        bind_client(client, memory),
    )


__all__ = [
    "annotate_not_found",
    "disabled_user_memory_read_error",
    "memory",
    "read_workspace_load_user_memory",
    "register_memory_tools",
    "resolve_list_search_scope",
    "user_memory_enabled",
]
