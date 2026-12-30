r"""类 2「资产中心」两件 —— `asset_center_search` / `asset_center_use_entity`。

| 工具 | 打哪条路由 |
|---|---|
| `asset_center_search` | `GET /api/asset-center/search`（`src/server/routers/asset_center.py` 的 `search`） |
| `asset_center_use_entity` | `POST /api/asset-center/entities/{id}/materialize`（`src/server/routers/asset_center.py` 的 `materialize`） |

## 三件保持的形状

1. **成功 = 路由回体原样出网**：把网关回的
   `{entities: […]}` / 实体全文**原样**装进 `structuredContent` 与文本。
   本包同样**不裁剪、不改名**：路由给什么就出什么（`{entities}` 里的每一格由
   `canvas/asset_center` 那一族定义，不是本包该重排的东西）。
2. **失败 = `Error: <message>` ＋ `isError`**。
   本包把路由的 `{code, message}` 翻成带码的那一句（`registry.error_result` 的统一形状）。
3. **参数名逐个照 DTO**：`q` / `type` / `limit`（搜索）与 `entity_id` / `workspace_path`
   （物化）——`asset_center_use_entity` 的 `workspace_path` 落到路由体里叫 `workspacePath`
   （路由体只认驼峰），这一格**必须**改名，
   记录在案的「上游↔本仓」对照。
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from mcp_server.client import CanvasHttpClient
from mcp_server.descriptions import DESCRIPTIONS
from mcp_server.registry import ToolRegistry, ToolSpec, structured_result
from mcp_server.schemas import (
    ASSET_CENTER_SEARCH_INPUT,
    ASSET_CENTER_USE_ENTITY_INPUT,
)
from mcp_server.tools.binding import bind_client

logger = logging.getLogger(__name__)


def _text(value: Any) -> str | None:
    """非字符串当"没给"（是字符串才收那一族的落法）。"""
    return value if isinstance(value, str) else None


async def asset_center_search(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> Any:
    """`{entities: […]}` 原样出网。

    三个入参都**可选键**（`q` 必填由路由那层判：缺了回 400 `q is required`，
    `src/server/routers/asset_center.py` 的 `controller_search`）——本包不替它编默认值。
    """
    limit = arguments.get("limit")
    result = await client.search_entities(
        q=_text(arguments.get("q")) or "",
        entity_type=_text(arguments.get("type")),
        # 路由的 `limit` 是 query 串：给的必须是**整数**（`Number.isInteger` 那条闸）。
        limit=int(limit) if isinstance(limit, (int, float)) and not isinstance(limit, bool) else None,
    )
    return structured_result(result)


async def asset_center_use_entity(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> Any:
    """物化一个实体、回它的全文。

    调用形参是 `entity_id` 与 `workspace_path`——本仓那条路由把
    `entity_id` 放在**路径**上、把 `workspace_path` 放在体里（键名 `workspacePath`），
    效果同（落点是 `<workspace>/.stardust/materialized-entities/<eid>/` 下的软链）。
    """
    entity_id = _text(arguments.get("entity_id")) or ""
    workspace_path = _text(arguments.get("workspace_path")) or ""
    result = await client.materialize_entity(entity_id, workspace_path)
    return structured_result(result)


def register_asset_center_tools(
    registry: ToolRegistry, client: CanvasHttpClient
) -> None:
    """把类 2 两件挂上（次序保持 search 在前、use_entity 在后）。"""
    handlers: tuple[tuple[str, dict[str, Any], Any], ...] = (
        ("asset_center_search", ASSET_CENTER_SEARCH_INPUT, asset_center_search),
        (
            "asset_center_use_entity",
            ASSET_CENTER_USE_ENTITY_INPUT,
            asset_center_use_entity,
        ),
    )
    for name, schema, handler in handlers:
        registry.register(
            ToolSpec(name=name, description=DESCRIPTIONS[name], input_schema=schema),
            bind_client(client, handler),
        )


__all__ = [
    "asset_center_search",
    "asset_center_use_entity",
    "register_asset_center_tools",
]
