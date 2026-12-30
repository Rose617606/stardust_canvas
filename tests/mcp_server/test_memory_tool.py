r"""类 8 `memory` 的协议级用例（真 MCP 客户端 ↔ 工具 ↔ 真路由 ↔ 真记忆目录）。

五条 action 在**同一个 tmp 工作区**上真跑一遍（写 → 读 → 搜 → 删），另钉几句**边角
行为**的闸与分支：

- `scope` / `name` 两句闸的**次序**（在 action 分派之前）；
- user 记忆被关掉时 `read` / `write` / `delete` **三样处置**（报错 / 报错 / `{deleted:false}`）；
- `list` / `search` 的作用域折算（开/关两种）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.mcp_server.harness import mcp_against_real_canvas

ENTRY_NAME = "image-style-preference"


def _text(result: object) -> str:
    return result.content[0].text  # type: ignore[attr-defined]


async def test_五条action在一个工作区里真跑一遍(tmp_path: Path) -> None:
    """write → read → search → list → delete 全走真路由（记忆是**盘上的文件**，不是替身）。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        written = await session.call_tool(
            "memory",
            {
                "action": "write",
                "scope": "project",
                "name": ENTRY_NAME,
                "type": "media-style",
                "description": "图像风格偏好",
                "body": "偏爱冷色调、低饱和。\n",
            },
        )
        assert written.is_error is False, _text(written)
        assert written.structured_content["action"] == "write"
        assert written.structured_content["created"] is True
        assert written.structured_content["path"]

        read = await session.call_tool(
            "memory", {"action": "read", "scope": "project", "name": ENTRY_NAME}
        )
        assert read.is_error is False, _text(read)
        body = read.structured_content
        assert body["action"] == "read"
        assert body["frontmatter"]["name"] == ENTRY_NAME
        assert body["frontmatter"]["type"] == "media-style"
        assert body["body"].startswith("偏爱冷色调")

        searched = await session.call_tool(
            "memory", {"action": "search", "query": "冷色调", "scope": "project"}
        )
        assert searched.is_error is False, _text(searched)
        entries = searched.structured_content["entries"]
        assert [entry["name"] for entry in entries] == [ENTRY_NAME]
        assert entries[0]["match_in"]  # 搜索那条多一格 `match_in`

        listed = await session.call_tool("memory", {"action": "list", "scope": "project"})
        assert listed.is_error is False, _text(listed)
        assert [entry["name"] for entry in listed.structured_content["entries"]] == [
            ENTRY_NAME
        ]

        deleted = await session.call_tool(
            "memory", {"action": "delete", "scope": "project", "name": ENTRY_NAME}
        )
        assert deleted.is_error is False, _text(deleted)
        assert deleted.structured_content == {"action": "delete", "deleted": True}

        after = await session.call_tool("memory", {"action": "list", "scope": "project"})
        assert after.structured_content["entries"] == []


async def test_写第二遍是更新不是新建(tmp_path: Path) -> None:
    """`created` 那一格两值分得开（客户端靠它判"新建/更新"）。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        payload = {
            "action": "write",
            "scope": "project",
            "name": ENTRY_NAME,
            "type": "media-style",
            "description": "第一版",
            "body": "甲\n",
        }
        await session.call_tool("memory", payload)
        second = await session.call_tool(
            "memory", {**payload, "description": "第二版", "body": "乙\n"}
        )
        assert second.structured_content["created"] is False


async def test_两句闸的次序与文案(tmp_path: Path) -> None:
    """`scope` 先判、`name` 后判——两句错误文案都按全等断言。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        missing_scope = await session.call_tool("memory", {"action": "read", "name": "x"})
        assert _text(missing_scope) == (
            "Error: scope must be 'user' or 'project' for memory read"
        )
        all_scope = await session.call_tool(
            "memory", {"action": "delete", "scope": "all", "name": "x"}
        )
        assert _text(all_scope) == (
            "Error: scope must be 'user' or 'project' for memory delete"
        )
        missing_name = await session.call_tool(
            "memory", {"action": "read", "scope": "project"}
        )
        assert _text(missing_name) == "Error: name is required for memory read"


async def test_搜索与写入的自检句(tmp_path: Path) -> None:
    """`query` 与 write 字段的两句自检：query 没给或只给空白都报同一个错。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        no_query = await session.call_tool("memory", {"action": "search"})
        assert _text(no_query) == "Error: query is required for memory search"
        blank_query = await session.call_tool("memory", {"action": "search", "query": "  "})
        assert _text(blank_query) == "Error: query is required for memory search"
        no_fields = await session.call_tool(
            "memory", {"action": "write", "scope": "project", "name": ENTRY_NAME}
        )
        assert _text(no_fields) == (
            "Error: type, description, and body are required for memory write"
        )


async def test_查无时补一句怎么找对名字(tmp_path: Path) -> None:
    """MCP 服务端 memory 工具模块的 `annotate_not_found`：`记忆不存在：` 那类才补注解。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "memory", {"action": "read", "scope": "project", "name": "no-such-entry"}
        )
        assert result.is_error is True
        text = _text(result)
        assert "记忆不存在：" in text
        assert "Call memory with action=list first to see canonical names" in text


async def test_用户记忆关掉时read报错delete回false(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ 两样处置不一样：`read` 报错、`delete` 回 `{deleted:false}`。"""
    monkeypatch.setenv("STARDUST_LOAD_USER_MEMORY", "0")
    async with mcp_against_real_canvas(tmp_path) as session:
        read = await session.call_tool(
            "memory", {"action": "read", "scope": "user", "name": ENTRY_NAME}
        )
        assert read.is_error is True
        assert _text(read) == (
            "Error: 记忆不存在：user/image-style-preference"
            ". Call memory with action=list first to see canonical names — pass the "
            'frontmatter `name` (e.g. "main-character-anchor"), not the filename stem.'
        )
        deleted = await session.call_tool(
            "memory", {"action": "delete", "scope": "user", "name": ENTRY_NAME}
        )
        assert deleted.is_error is False
        assert deleted.structured_content == {"action": "delete", "deleted": False}


async def test_用户记忆关掉时write报错(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ 关闭状态下 `write` 被拒绝（user 作用域落不了盘）；project 作用域照常。"""
    monkeypatch.setenv("STARDUST_LOAD_USER_MEMORY", "0")
    # 用户域目录指进 tmp——即使守卫哪天被改坏，也不会写到开发机的真实用户记忆。
    monkeypatch.setenv("STARDUST_MEMORY_DIR", str(tmp_path / "hub-memory"))
    async with mcp_against_real_canvas(tmp_path) as session:
        user_write = await session.call_tool(
            "memory",
            {
                "action": "write",
                "scope": "user",
                "name": ENTRY_NAME,
                "type": "media-style",
                "description": "图像风格偏好",
                "body": "偏爱冷色调。\n",
            },
        )
        assert user_write.is_error is True
        assert _text(user_write) == (
            "Error: user memory is disabled: cannot write "
            "user/image-style-preference"
        )
        project_write = await session.call_tool(
            "memory",
            {
                "action": "write",
                "scope": "project",
                "name": ENTRY_NAME,
                "type": "media-style",
                "description": "图像风格偏好",
                "body": "偏爱冷色调。\n",
            },
        )
        assert project_write.is_error is False, _text(project_write)
        assert project_write.structured_content["created"] is True


async def test_用户记忆关掉时list的两种折算(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """关掉用户记忆：`scope=user` ⇒ 空清单；`scope=project` ⇒ 照常（见模块头的折算说明）。"""
    monkeypatch.setenv("STARDUST_LOAD_USER_MEMORY", "0")
    async with mcp_against_real_canvas(tmp_path) as session:
        as_user = await session.call_tool("memory", {"action": "list", "scope": "user"})
        assert as_user.is_error is False
        assert as_user.structured_content == {"action": "list", "entries": []}
        as_project = await session.call_tool(
            "memory", {"action": "list", "scope": "project"}
        )
        assert as_project.is_error is False
        assert as_project.structured_content == {"action": "list", "entries": []}
        # `scope=all` 且**没给** `projectRoot` ⇒ 折算不出目标 ⇒ 空（折算规则见模块头）。
        as_all = await session.call_tool("memory", {"action": "list", "scope": "all"})
        assert as_all.structured_content == {"action": "list", "entries": []}


async def test_工作区里那格开关优先于环境变量(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`<projectRoot>/.stardust/storage.json` 的 `preferences.loadUserMemory` 优先。

    ★ 这一格是本包里唯一**读盘**的地方（`to_thread` 包着）；关掉之后 `scope=user`
    的 read 立刻改走"被禁用"那一支。
    """
    monkeypatch.delenv("STARDUST_LOAD_USER_MEMORY", raising=False)
    storage = tmp_path / ".stardust" / "storage.json"
    storage.parent.mkdir(parents=True, exist_ok=True)
    storage.write_text(
        json.dumps({"preferences": {"loadUserMemory": False}}), encoding="utf-8"
    )
    async with mcp_against_real_canvas(tmp_path) as session:
        read = await session.call_tool(
            "memory",
            {
                "action": "read",
                "scope": "user",
                "name": ENTRY_NAME,
                "projectRoot": str(tmp_path),
            },
        )
        assert read.is_error is True
        assert "记忆不存在：user/image-style-preference" in _text(read)
