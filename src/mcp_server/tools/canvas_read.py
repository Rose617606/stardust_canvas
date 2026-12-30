r"""类 1「画布读写」的**读面**四件。

| 工具 | 打哪条路由 |
|---|---|
| `canvas_list_nodes` | `GET /api/canvas/nodes` 的处理函数＝`server/app.py` 的 `list_nodes` |
| `canvas_get_node` | `POST /api/canvas/nodes/detail`（`src/server/app.py` 的 `node_details`） |
| `canvas_grep_text` | 同上（取全文，本地 grep） |
| `canvas_read_text` | 同上（取全文，本地开窗） |

## 三条'读'为什么只压成两条路由

grep / 开窗两条先取全文（`client.get_node_details`），再在**工具进程里**跑纯文本
grep / 开窗——那两件是纯文本函数、不碰网关。本包同一分工：详情路由给全文
（本仓那条路由**不裁**文本，裁剪只发生在 `canvas_get_node` 这一层），
grep / 开窗在本地跑（`markdown_text.py`）。

## 失败怎么出网

失败文案**固定不变**（`Provide at least one of ...` / `Canvas node
not found: ...` / `Node is not a readable text node: ...` / `Invalid regex
pattern: ...`）——它们是 agent 的自纠错提示，改写就等于换一套提示词；与
"路由拒绝了我"一样走 `isError` 结果，不走异常。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from mcp_server.client import CanvasHttpClient
from mcp_server.errors import CanvasResponseShapeError
from mcp_server.markdown_text import (
    READ_TEXT_DEFAULT_LIMIT,
    build_markdown_outline,
    count_lines,
    grep_text_content,
    read_text_window,
)
from mcp_server.node_views import read_text_node_content, shape_node_details_for_llm
from mcp_server.descriptions import DESCRIPTIONS
from mcp_server.tools.binding import bind_client
from mcp_server.registry import ToolRegistry, ToolSpec, error_result, structured_result
from mcp_server.schemas import (
    GET_NODE_INPUT,
    GREP_TEXT_INPUT,
    LIST_NODES_INPUT,
    READ_TEXT_INPUT,
)


def _optional_int(arguments: Mapping[str, Any], key: str) -> int | None:
    """取一个可选整数参数（`bool` 不算——它是 `int` 的子类，`true` 会冒充 1）。"""
    value = arguments.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


async def _fetch_single_node(
    client: CanvasHttpClient, node_id: str
) -> tuple[dict[str, Any] | None, list[str]]:
    """取一个节点的详情（grep / 读窗口共用）。

    回 `(节点 or None, missing 名单)`；**只认第一条 id 那条**（`result.nodes[0]`），
    不去别处找——`missing` 少一条与"不在画布上"是两句不同的话，见
    `read_text_node_content` 的三个出口。
    """
    detail = await client.get_node_details([node_id])
    nodes = detail.get("nodes")
    if not isinstance(nodes, list):
        raise CanvasResponseShapeError(
            context="POST /api/canvas/nodes/detail", detail="`nodes` is not an array"
        )
    raw_missing = detail.get("missing")
    missing = (
        [entry for entry in raw_missing if isinstance(entry, str)]
        if isinstance(raw_missing, list)
        else []
    )
    first = nodes[0] if nodes and isinstance(nodes[0], dict) else None
    return first, missing


async def canvas_list_nodes(client: CanvasHttpClient, arguments: Mapping[str, Any]) -> Any:
    """`canvas_list_nodes`：`{count, nodes}` 原样出网。"""
    result = await client.list_nodes(
        node_type=arguments.get("type"),
        limit=_optional_int(arguments, "limit"),
        offset=_optional_int(arguments, "offset"),
    )
    count = result.get("count")
    nodes = result.get("nodes")
    # 形状闸：这两个键是这条路由的契约（`canvas/read_surface.list_node_summaries`）。
    # 缺了就是契约破裂——静默给 `None` 会让 agent 以为"画布上没有节点"。
    if not isinstance(count, int) or isinstance(count, bool) or not isinstance(nodes, list):
        raise CanvasResponseShapeError(
            context="GET /api/canvas/nodes",
            detail=f"expected {{count: int, nodes: []}}, got keys {sorted(result)}",
        )
    return structured_result({"count": count, "nodes": nodes})


async def canvas_get_node(client: CanvasHttpClient, arguments: Mapping[str, Any]) -> Any:
    """`canvas_get_node`：`nodeId` 与 `nodeIds` **合起来**用。

    先 `nodeId` 后 `nodeIds`；**不去重**（去重会改变 `nodes` 的长度与次序）。
    """
    ids: list[str] = []
    single = arguments.get("nodeId")
    if isinstance(single, str) and single != "":
        ids.append(single)
    batch = arguments.get("nodeIds")
    if isinstance(batch, list):
        ids.extend(entry for entry in batch if isinstance(entry, str))
    if not ids:
        # 错误文案固定。
        return error_result("Provide at least one of `nodeId` or `nodeIds`.")

    detail = await client.get_node_details(ids)
    nodes = detail.get("nodes")
    if not isinstance(nodes, list):
        raise CanvasResponseShapeError(
            context="POST /api/canvas/nodes/detail", detail="`nodes` is not an array"
        )
    structured: dict[str, Any] = {"nodes": nodes}
    missing = detail.get("missing")
    if isinstance(missing, list):
        structured["missing"] = missing
    return structured_result(shape_node_details_for_llm(structured))


async def canvas_grep_text(client: CanvasHttpClient, arguments: Mapping[str, Any]) -> Any:
    """`canvas_grep_text`：取全文 → 本地 grep。"""
    node_id = arguments.get("nodeId")
    query = arguments.get("query")
    if not isinstance(node_id, str) or not isinstance(query, str):
        # schema 已把这两条标成必填；走到这里是调用方的 bug，给一句能自查的话。
        return error_result("`nodeId` and `query` are required.")

    node, missing = await _fetch_single_node(client, node_id)
    fetched = read_text_node_content(node, node_id, missing)
    if not fetched.ok:
        return error_result(fetched.error or f"Canvas node unavailable: {node_id}")

    outcome = grep_text_content(
        fetched.content or "",
        query,
        regex=bool(arguments.get("regex", False)),
        context_before=_optional_int(arguments, "contextBefore"),
        context_after=_optional_int(arguments, "contextAfter"),
        max_matches=_optional_int(arguments, "maxMatches"),
    )
    if outcome.invalid_pattern:
        # 错误文案固定。
        return error_result(f"Invalid regex pattern: {query}")

    structured: dict[str, Any] = {
        "contentHash": fetched.content_hash,
        "totalLines": count_lines(fetched.content or ""),
        "totalMatches": outcome.total_matches,
        "truncated": outcome.truncated,
        # `matchedVia` 在本实现**总是**给值（两趟都走过），所以这个键总在。
        "matchedVia": outcome.matched_via,
        "matches": outcome.matches,
    }
    return structured_result(structured)


async def canvas_read_text(client: CanvasHttpClient, arguments: Mapping[str, Any]) -> Any:
    """`canvas_read_text`：取全文 → 本地开窗。"""
    node_id = arguments.get("nodeId")
    if not isinstance(node_id, str):
        return error_result("`nodeId` is required.")

    node, missing = await _fetch_single_node(client, node_id)
    fetched = read_text_node_content(node, node_id, missing)
    if not fetched.ok:
        return error_result(fetched.error or f"Canvas node unavailable: {node_id}")

    content = fetched.content or ""
    limit_lines = _optional_int(arguments, "limitLines")
    window = read_text_window(
        content,
        _optional_int(arguments, "offsetLine") or 1,
        limit_lines if limit_lines is not None else READ_TEXT_DEFAULT_LIMIT,
    )
    structured: dict[str, Any] = {
        "contentHash": fetched.content_hash,
        "totalLines": window.total_lines,
        "startLine": window.start_line,
        "endLine": window.end_line,
        "truncated": window.truncated,
        "outline": build_markdown_outline(content),
        "text": window.text,
    }
    return structured_result(structured)


def register_canvas_read_tools(registry: ToolRegistry, client: CanvasHttpClient) -> None:
    """把读面四件挂上（次序固定，见 `schemas.INPUT_SCHEMAS`）。"""
    read_handlers: tuple[tuple[str, dict[str, Any], Any], ...] = (
        ("canvas_list_nodes", LIST_NODES_INPUT, canvas_list_nodes),
        ("canvas_get_node", GET_NODE_INPUT, canvas_get_node),
        ("canvas_grep_text", GREP_TEXT_INPUT, canvas_grep_text),
        ("canvas_read_text", READ_TEXT_INPUT, canvas_read_text),
    )
    for name, schema, handler in read_handlers:
        registry.register(
            ToolSpec(name=name, description=DESCRIPTIONS[name], input_schema=schema),
            bind_client(client, handler),
        )


__all__ = [
    "canvas_get_node",
    "canvas_grep_text",
    "canvas_list_nodes",
    "canvas_read_text",
    "register_canvas_read_tools",
]
