r"""创作总控的项目最小闭环（自造面，不进上游对应表）。

`project` 把已有项目路由与画布版本凭证接到同一个 agent 入口：
`current` / `list` 读项目，`save` 保存当前画布。

★ **P-386（用户拍板「只许当前项目」）：`create` / `open` 已从工具面撤掉。**
agent 不能建项目，也不能把工作区切到别的项目目录去写——那一步一旦发生，后续所有
节点/资产都会落进别人的项目里。建与切是**用户**的动作，仍保留在应用里
（`POST /api/projects` 与 `POST /api/projects/switch`，本模块一行都不碰）。
直接调用本模块的处理函数传那两个动作 ⇒ 回一句明确的话，**绝不**触达
`switch_project`（schema 只在注册表那层拦，函数级兜底防别的入口绕过去）。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from mcp import types

from mcp_server.client import CanvasHttpClient
from mcp_server.registry import ToolRegistry, ToolSpec, error_result, structured_result
from mcp_server.tools.binding import bind_client

PROJECT_TOOL_NAME: Final = "project"

#: agent 能用的动作。**建与切不在其中**（P-386）——留 `current`/`list`/`save`。
PROJECT_ACTIONS: Final = ("current", "list", "save")

#: P-386 撤掉的两个动作。留着只为给"直接调用处理函数"的人一句明确的话，不是功能。
PROJECT_DISABLED_ACTIONS: Final = ("create", "open")

#: 撤掉动作的拒绝文案（测试按字面量钉住；改它等于改对外契约）。
PROJECT_SWITCH_DISABLED_MESSAGE: Final = (
    "Project create/open is disabled: ask the user to create or switch projects in the app."
)

PROJECT_DESCRIPTION: Final = (
    "Inspect and save the current canvas project. Use `current` or `list` to see the "
    "project root, current directory, and available projects. `save` persists the "
    "current canvas using its version credential. You cannot create or switch "
    "projects: when the user asks for another project, ask them to switch it in the "
    "app. This tool never deletes projects or assets."
)

PROJECT_INPUT_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": list(PROJECT_ACTIONS),
            "description": "要执行的项目操作。",
        },
    },
    "required": ["action"],
}


async def _project_state(client: CanvasHttpClient, action: str) -> dict[str, Any]:
    payload = await client.list_projects()
    return {"action": action, **payload}


async def project(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> types.CallToolResult:
    action = arguments.get("action")

    # Why 这一支排在所有分支之前、且不依赖 schema：注册表的枚举闸只拦协议面，
    # 直接调用处理函数（内部调用、测试、将来另加的入口）绕得过——那一步会真的
    # `switch_project`，把后续写入带进别的项目。拒绝必须是函数级的。
    if action in PROJECT_DISABLED_ACTIONS:
        return error_result(PROJECT_SWITCH_DISABLED_MESSAGE)

    if action in {"current", "list"}:
        return structured_result(await _project_state(client, action))

    if action == "save":
        receipt = await client.save_current_canvas()
        result = await _project_state(client, action)
        result["save"] = receipt
        return structured_result(result)

    # 注册表已按 schema 拦下未知动作；这一格防直接调用处理函数时误入默认成功分支。
    return error_result(f"unsupported project action: {action!r}")


def register_project_tool(registry: ToolRegistry, client: CanvasHttpClient) -> None:
    registry.register(
        ToolSpec(
            name=PROJECT_TOOL_NAME,
            description=PROJECT_DESCRIPTION,
            input_schema=PROJECT_INPUT_SCHEMA,
        ),
        bind_client(client, project),
    )


__all__ = [
    "PROJECT_ACTIONS",
    "PROJECT_DESCRIPTION",
    "PROJECT_DISABLED_ACTIONS",
    "PROJECT_INPUT_SCHEMA",
    "PROJECT_SWITCH_DISABLED_MESSAGE",
    "PROJECT_TOOL_NAME",
    "project",
    "register_project_tool",
]
