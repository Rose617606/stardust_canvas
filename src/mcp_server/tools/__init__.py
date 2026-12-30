r"""工具面的**装配点**：一处说清"这个服务器现在有哪些工具"。

## 现状：**36 件契约面 ＋ 24 件本包新增＝60 件**

| 类 | 件数 | 模块 |
|---|---|---|
| 类 4 · 生成与能力发现 | 6 | `generation.py` |
| 类 5 · 媒体与语音编辑 | 7 | `image_recipe.py`（1）／ `media_v2.py`（3）／ `media_edit.py`（3） |
| 类 1 · 画布读写 | 9 | `canvas_read.py`（4）/ `canvas_write.py`（5） |
| 类 8 · 知识·记忆 | 1 | `memory.py` |
| 类 6 · ComfyUI | 10 | `comfyui.py` |
| 类 2 · 资产中心 | 2 | `asset_center.py` |
| 类 3 · 工具与文档 | 1 | `web_media.py` |
| **契约面合计** | **36** | — |
| **本包新增合计** | **24** | 项目、资产、节点、执行与媒体操作 |
| **合计** | **60** | — |

★ 36 件契约面的注册次序固定不变；本包新增件只追加在后面（最新为 `project_archive`）。
本包新增件的描述/入参 schema **不走**契约面的 `DESCRIPTIONS` 表 /
`schemas.INPUT_SCHEMAS`（那两张表定义的是 36 件契约面——混进一件本来没有的
工具等于把契约面弄假）；出处与理由见 `mcp_server/manual.py` 模块头。

## 新增一族工具只需三件事

**写族模块**（每件一个 `ToolSpec` ＋ 一个 handler）、**在本文件加一行 `register_*`**、
**在 `tests/mcp_server/` 补用例**。`registry.py` / `server.py` / `client.py` 不用改装配
逻辑——这正是"底座"的意思（接线变化只在 `client.py` 里**加方法**）。

## 次序是承重的

注册次序 = 客户端在 `tools` 的 `list` 里看到的次序，也是本包对外契约的一部分。固定次序如下
（新增族只追加，不动上面的行）：

| # | 本包的注册调用 | 工具族 |
|---|---|---|
| 1 | `register_generation_tools` | 类 4 的前五件（4 件能力工具 ＋ `list_capabilities`） |
| 2 | `register_image_recipe_tools` | `select_image_recipe`（归类 5，但排在这里） |
| 3 | `register_audio_meta_tool` | `audio_meta`（类 4 第 6 件） |
| 4 | `register_media_v2_tools` | 媒体与语音编辑（3 件） |
| 5 | `register_media_edit_tools` | 媒体编辑（3 件） |
| 6 | `register_canvas_read_tools` | 画布读（4 件） |
| 7 | `register_canvas_write_tools` | 画布写（5 件） |
| 8 | `register_memory_tools` | 记忆（1 件） |
| 9 | `register_comfyui_tools` | ComfyUI（10 件） |
| 10 | `register_asset_center_tools` | 资产中心（2 件） |
| 11 | `register_web_media_tools` | 工具与文档（1 件） |

★ **类号不等于次序**：`select_image_recipe` 在全表里归类 5，但排在第 2 位——夹在
`list_capabilities` 与 `audio_meta` **之间**；`memory`（类 8）排在 canvas 族与 ComfyUI
族之间。`tests/mcp_server/test_protocol_smoke.py` 钉住这张 36 件的整表。
"""

from __future__ import annotations

from mcp_server.client import CanvasHttpClient
from mcp_server.registry import ToolRegistry
from mcp_server.tools.asset_center import register_asset_center_tools
from mcp_server.tools.asset_import import register_asset_import_tool
from mcp_server.tools.asset_lineage import register_asset_lineage_tool
from mcp_server.tools.canvas_read import register_canvas_read_tools
from mcp_server.tools.canvas_write import register_canvas_write_tools
from mcp_server.tools.comfyui import register_comfyui_tools
from mcp_server.tools.comfyui_runtime import register_comfyui_runtime_tools
from mcp_server.tools.execution_snapshot import register_execution_snapshot_tool
from mcp_server.tools.edit_history import AgentEditHistory, register_edit_history_tool
from mcp_server.tools.generation import register_audio_meta_tool, register_generation_tools
from mcp_server.tools.generation_history import register_generation_history_tool
from mcp_server.tools.generation_record import register_generation_record_tool
from mcp_server.tools.image_recipe import register_image_recipe_tools
from mcp_server.tools.manual import register_manual_tool
from mcp_server.tools.media_edit import register_media_edit_tools
from mcp_server.tools.media_actions import register_media_edit_action_tool
from mcp_server.tools.media_v2 import register_media_v2_tools
from mcp_server.tools.memory import register_memory_tools
from mcp_server.tools.model_directories import register_model_directory_tools
from mcp_server.tools.model_packs import register_model_pack_tools
from mcp_server.tools.node import register_node_tool
from mcp_server.tools.plan import register_plan_tool
from mcp_server.tools.project import register_project_tool
from mcp_server.tools.project_archive import register_project_archive_tool
from mcp_server.tools.project_asset_edit import register_project_asset_edit_tool
from mcp_server.tools.project_assets import register_project_assets_tool
from mcp_server.tools.web_media import register_web_media_tools
from mcp_server.tools.workflow_delete import register_workflow_delete_tool
from mcp_server.tools.workflow_metadata_edit import register_workflow_metadata_edit_tool
from mcp_server.tools.workflow_preflight import register_workflow_preflight_tool


def register_all_tools(
    registry: ToolRegistry,
    client: CanvasHttpClient,
    edit_history: AgentEditHistory | None = None,
) -> None:
    """把本包的全部工具挂到 `registry` 上。

    调用次序 = 模块 docstring 那张表定下的固定族次序，不按实现先后调整。
    """
    # 类 4 · 生成与能力发现（前五件）＋ 类 5 的 `select_image_recipe` ＋ `audio_meta`。
    # ★ `select_image_recipe` 夹在 `list_capabilities` 与 `audio_meta` **之间**，
    # 所以这三步的次序不能换（`tests/mcp_server/test_protocol_smoke.py` 钉住整表）。
    register_generation_tools(registry, client)
    register_image_recipe_tools(registry, client)
    register_audio_meta_tool(registry, client)
    # 类 5 · 媒体与语音编辑的其余 6 件——先媒体/字幕（3 件），再编辑（3 件）。
    register_media_v2_tools(registry, client)
    register_media_edit_tools(registry, client)
    # 类 1 · 画布读写（9 件）——读面先、写面后。
    register_canvas_read_tools(registry, client)
    register_canvas_write_tools(registry, client, edit_history)
    # 类 8 · 记忆（1 件）。
    register_memory_tools(registry, client)
    # 类 6 · ComfyUI（10 件）。
    register_comfyui_tools(registry, client)
    # 类 2 · 资产中心（2 件）＋ 类 3 · 工具与文档（1 件）。
    register_asset_center_tools(registry, client)
    register_web_media_tools(registry, client)
    # ★ 本包新增的对外面：手册、项目、资产、节点、执行快照、规划、预检、在途记录、媒体操作、终态历史、编辑撤销、模型目录、模型包与运行时。
    register_manual_tool(registry, client)
    register_project_tool(registry, client)
    register_asset_lineage_tool(registry, client)
    register_asset_import_tool(registry, client)
    register_node_tool(registry, client, edit_history)
    register_execution_snapshot_tool(registry, client)
    register_plan_tool(registry, client)
    register_workflow_preflight_tool(registry, client)
    register_generation_record_tool(registry, client)
    register_media_edit_action_tool(registry, client)
    register_generation_history_tool(registry, client)
    if edit_history is not None:
        register_edit_history_tool(registry, client, edit_history)
    register_model_directory_tools(registry, client)
    register_model_pack_tools(registry, client)
    register_comfyui_runtime_tools(registry, client)
    register_project_assets_tool(registry, client)
    register_project_asset_edit_tool(registry, client)
    register_workflow_delete_tool(registry, client)
    register_workflow_metadata_edit_tool(registry, client)
    register_project_archive_tool(registry, client)


__all__ = ["register_all_tools"]
