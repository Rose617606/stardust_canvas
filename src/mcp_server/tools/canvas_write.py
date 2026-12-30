r"""类 1「画布读写」的**写面**五件。

| 工具 | 打哪条路由 |
|---|---|
| `canvas_apply_text_edits` | `POST /api/canvas/text-node/apply-edits`（`src/server/app.py` 的 `apply_edits_route`） |
| `canvas_group_nodes` | `POST /api/canvas/group`（`src/server/app.py` 的 `group_route`） |
| `canvas_group_recent_outputs` | `POST /api/canvas/group-recent-outputs`（`src/server/routers/small_routes.py` 的 `group_recent_outputs_route`） |
| `canvas_write_node` | `src/server/app.py` 的 `text_node_route`（text）/ `table_node_route`（table）/ `media_node_route`（media）；URL 先过 `src/server/routers/upload_import.py` 的 `import_url_route` |
| `canvas_ungroup_node` | `POST /api/canvas/ungroup`（`src/server/app.py` 的 `ungroup_route`） |

## 写**一律走路由**

服务端在路由那一层持锁、走内部写者（`error_response(..., writer="internal_writer")`），
绕过它直写 `canvas.json` 就是绕过全部并发保护。本模块没有任何一处碰画布文件。

## 写文本时的两道闸（本仓没有对应实现）

写文本前本应有下面两道检查，本仓都没有接：

1. **分阶段内容守卫**：内容像分阶段的执行安排就拒，让 agent 改走专门的规划工具。
   本仓没有这类工具，没有等价的"改走 X"可指——**不假装**，此检查缺省。
2. **内容安全闸**：网关侧的安全检查。本仓路由里没有对应端点，**不假装**，同样缺省。

## `canvas_write_node` 批量为什么是**逐条顺序**发（不是并发）

批量按 `items` 的次序逐条 `await`——**顺序**。Why 不能改成并发：同一批里后一条
常常依赖前一条建出来的东西（`sourceNodeIds` 指向前一条刚建的节点；同一节点上的多次
patch 更要求次序），并发会把这种依赖打乱成竞态。**写序是承重的**。
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from typing import Any, Final

from mcp_server.client import CanvasHttpClient
from mcp_server.errors import (
    CanvasResponseShapeError,
    CanvasRouteError,
    CanvasServerUnreachableError,
)
from canvas.value_semantics import trim_text
from mcp_server.descriptions import DESCRIPTIONS
from mcp_server.registry import ToolRegistry, ToolSpec, error_result, structured_result
from mcp_server.tools.binding import bind_client
from mcp_server.tools.edit_history import AgentEditHistory
from mcp_server.schemas import (
    APPLY_TEXT_EDITS_INPUT,
    GROUP_NODES_INPUT,
    GROUP_RECENT_OUTPUTS_INPUT,
    TEXT_WRITE_MODES,
    UNGROUP_NODE_INPUT,
    WRITE_NODE_INPUT,
)

logger = logging.getLogger(__name__)

# ── 文本写入的常量 ──────────────────────────────────────────────

# 一次内部写最多这么多个字符，超出就分块（首块建/替换，后续 append）。
TEXT_NODE_INTERNAL_CHUNK_SIZE: Final = 2800
# 分块续写时不加分隔符。
CHUNK_APPEND_SEPARATOR: Final = "none"
# 分块续写时不触发编辑器的审阅高亮。
CHUNK_REVIEW_MODE: Final = "suppress"
# 文本节点建那一支的默认写入模式。
DEFAULT_TEXT_WRITE_MODE: Final = "replace"
# 嵌套 JSON 解包时认识的键。
TEXT_NODE_KNOWN_KEYS: Final[frozenset[str]] = frozenset(
    {"content", "nodeId", "name", "position", "sourceNodeIds", "mode"}
)

# 缺失 `kind` 时的错误文案。
MISSING_KIND_MESSAGE: Final = "Provide `kind` for a single write or `items` for batch."
# 三条 kind 各自的前置检查文案。
TEXT_CONTENT_REQUIRED_MESSAGE: Final = "content is required for kind=text."
TEXT_MODE_REQUIRES_NODE_ID_MESSAGE: Final = (
    "`mode` is only valid when patching an existing text node. Provide `nodeId`, "
    "or omit `mode` to create a new text node."
)
TEXT_NAME_REQUIRED_MESSAGE: Final = "Text node name contract violation: create mode requires a name."
MEDIA_ASSET_PATH_REQUIRED_MESSAGE: Final = "assetPath is required for kind=media."


def describe_failure(error: Exception) -> str:
    """把一次失败翻成给 agent 的一句话（带 `code` 与状态码，见 `src/mcp_server/errors.py`）。"""
    if isinstance(error, (CanvasRouteError, CanvasServerUnreachableError, CanvasResponseShapeError)):
        return error.describe()
    return f"{type(error).__name__}: {error}"


def _without_none(body: dict[str, Any]) -> dict[str, Any]:
    """剔掉值为 `None` 的键。

    Why：本仓路由的 DTO 闸对**未知字段**回 400，而 `null` 与"没给"在这些字段上
    是同一支；少发一个键更贴近"没给"的语义，也让报文可读。
    """
    return {key: value for key, value in body.items() if value is not None}


def _is_http_url(value: str) -> bool:
    """判断是否 http(s) URL：前缀 `^https?://`，大小写不敏感。"""
    lowered = value.lower()
    return lowered.startswith("http://") or lowered.startswith("https://")


# ── canvas_apply_text_edits ─────────────────────────────────────


async def canvas_apply_text_edits(client: CanvasHttpClient, arguments: Mapping[str, Any]) -> Any:
    """把一批锚定编辑**原子地**套到一个文本节点上。

    只补一件事：`annotationId` 缺省时补 `chat-edit-<index>`。空串不算缺省
    （空串会被路由的 DTO 当"给了但空"拒掉），所以只有 `None` 才补。
    """
    edits = arguments.get("edits")
    if not isinstance(edits, list):
        return error_result("`edits` must be an array of edits.")

    resolved: list[dict[str, Any]] = []
    for index, edit in enumerate(edits):
        if not isinstance(edit, Mapping):
            return error_result(f"`edits[{index}]` must be an object.")
        entry = dict(edit)
        if entry.get("annotationId") is None:
            entry["annotationId"] = f"chat-edit-{index}"
        resolved.append(entry)

    body = _without_none(
        {
            "requestId": arguments.get("requestId"),
            "editSessionId": arguments.get("editSessionId"),
            "nodeId": arguments.get("nodeId"),
            "expectedContentHash": arguments.get("expectedContentHash"),
            "edits": resolved,
        }
    )
    return structured_result(await client.apply_text_edits(body))


# ── canvas_group_nodes ──────────────────────────────────────────


def _group_hint(group_id: Any, skipped: Any) -> str | None:
    """`canvas_group_nodes` 的 `hint`：**在工具层拼接**。

    只在「`groupId` 为 `null` **且** `skippedNodes` 里有 `already-grouped`」时给，
    两种措辞按"跳过的 id 落在几个已有组里"分岔：

    - 至多一个已有组 → 告诉它把那个 `parentId` 放进 `nodeIds` 重试（MERGE 形态）；
    - 跨了多个已有组 → 推不出唯一目标，让它自己挑一个。

    措辞不随意改：这段话是 agent 的**自纠错提示**，改写就是换一套提示词。
    """
    if group_id is not None or not isinstance(skipped, list) or not skipped:
        return None
    already_grouped = [
        entry
        for entry in skipped
        if isinstance(entry, Mapping) and entry.get("reason") == "already-grouped"
    ]
    if not already_grouped:
        return None

    summary = "; ".join(
        "{node}({reason}{parent})".format(
            node=entry.get("nodeId"),
            reason=entry.get("reason"),
            parent=f", parent={entry.get('parentId')}" if entry.get("parentId") else "",
        )
        for entry in skipped
        if isinstance(entry, Mapping)
    )
    distinct_parents: list[str] = []
    for entry in already_grouped:
        parent = entry.get("parentId")
        if isinstance(parent, str) and parent not in distinct_parents:
            distinct_parents.append(parent)

    skipped_count = len(skipped)
    if len(distinct_parents) <= 1:
        target = distinct_parents[0] if distinct_parents else None
        prefix = f'"{target}", ' if target else ""
        return (
            f"{skipped_count} nodeId(s) skipped: {summary}. To merge loose nodes into an "
            f"existing group, retry with MERGE mode: nodeIds=[{prefix}<loose-ids...>]"
        )
    parent_list = ", ".join(f'"{parent}"' for parent in distinct_parents)
    return (
        f"{skipped_count} nodeId(s) skipped: {summary}. Inputs span {len(distinct_parents)} "
        f"existing groups ({parent_list}); cannot infer a single MERGE target. Pick ONE group "
        f'to merge into and retry with MERGE mode: nodeIds=["<chosen-parent>", <loose-ids...>].'
    )


async def canvas_group_nodes(client: CanvasHttpClient, arguments: Mapping[str, Any]) -> Any:
    """`canvas_group_nodes`：**总是**带 `layout: "grid"`。

    `layout: "grid"` 是**写死**的——它保证"框一下"这个动作顺手把布局也摆好，
    不用再补一次布局调用。不给调用方开关。
    """
    node_ids = arguments.get("nodeIds")
    if not isinstance(node_ids, list):
        return error_result("`nodeIds` must be an array of node ids.")

    result = await client.group_nodes(
        _without_none({"nodeIds": node_ids, "label": arguments.get("label"), "layout": "grid"})
    )
    updated = result.get("updatedNodes")
    added = result.get("addedNodes")
    removed = result.get("removedNodeIds")
    if not isinstance(updated, list) or not isinstance(added, list) or not isinstance(removed, list):
        raise CanvasResponseShapeError(
            context="POST /api/canvas/group",
            detail="expected addedNodes/removedNodeIds/updatedNodes arrays",
        )

    group_id = result.get("groupId")
    slim: dict[str, Any] = {
        "groupId": group_id,
        "removedNodeIds": removed,
        "affectedNodeIds": [
            node.get("id") for node in updated if isinstance(node, Mapping)
        ],
    }
    added_group_id = added[0].get("id") if added and isinstance(added[0], Mapping) else None
    if added_group_id is not None:
        slim["addedGroupId"] = added_group_id
    skipped = result.get("skippedNodes")
    if skipped is not None:
        slim["skippedNodes"] = skipped
    hint = _group_hint(group_id, skipped)
    if hint is not None:
        slim["hint"] = hint
    return structured_result(slim)


# ── canvas_group_recent_outputs ─────────────────────────────────


async def canvas_group_recent_outputs(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> Any:
    """`canvas_group_recent_outputs`：出网体**原样**转发。

    会话作用域从**请求头** `x-session-id` 走，值来自 `STARDUST_CANVAS_SESSION_ID`
    （`src/mcp_server/config.py` 的 `CANVAS_SESSION_ID_ENV`）。没配就不发这个头——
    缺头时的分支见 `src/canvas/recent_outputs.py` 模块头那张表，不替它编一个会话。
    """
    label = arguments.get("label")
    result = await client.group_recent_outputs(label if isinstance(label, str) else None)
    return structured_result(result)


# ── canvas_ungroup_node ─────────────────────────────────────────


async def canvas_ungroup_node(client: CanvasHttpClient, arguments: Mapping[str, Any]) -> Any:
    """`canvas_ungroup_node`：把 `updatedNodes` 收成 `affectedNodeIds`。"""
    group_id = arguments.get("groupId")
    if not isinstance(group_id, str):
        return error_result("`groupId` is required.")

    result = await client.ungroup_node(group_id)
    updated = result.get("updatedNodes")
    removed = result.get("removedNodeIds")
    if not isinstance(updated, list) or not isinstance(removed, list):
        raise CanvasResponseShapeError(
            context="POST /api/canvas/ungroup",
            detail="expected removedNodeIds/updatedNodes arrays",
        )
    return structured_result(
        {
            "removed": bool(result.get("removed", False)),
            "removedNodeIds": removed,
            "affectedNodeIds": [
                node.get("id") for node in updated if isinstance(node, Mapping)
            ],
        }
    )


# ── canvas_write_node ───────────────────────────────────────────


def split_text_content(content: str, chunk_size: int = TEXT_NODE_INTERNAL_CHUNK_SIZE) -> list[str]:
    """**按字符等距硬切**。

    不找换行、不找句子边界——就是等距切。切在哪儿不影响结果（后一块是 `append` +
    无分隔符），但它决定"同一段内容分几次发"，所以切法不改动。
    """
    if chunk_size < 1:
        raise ValueError("chunkSize must be positive")
    if len(content) <= chunk_size:
        return [content]
    return [content[offset : offset + chunk_size] for offset in range(0, len(content), chunk_size)]


def _as_position(value: Any) -> dict[str, Any] | None:
    """只有 `{x: number, y: number}` 才算合法位置，否则当没给。"""
    if not isinstance(value, Mapping):
        return None
    x = value.get("x")
    y = value.get("y")
    if isinstance(x, bool) or isinstance(y, bool):
        return None
    if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
        return None
    return {"x": x, "y": y}


def _as_string_array(value: Any) -> list[str] | None:
    """全是字符串才算合法的字符串数组，否则当没给。"""
    if not isinstance(value, list) or not all(isinstance(entry, str) for entry in value):
        return None
    return list(value)


def unwrap_nested_text_node_args(args: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
    """把多包一层 JSON 的 `content` 拆开。

    Why 要有它：模型偶尔会把整个入参对象**序列化进 `content`**
    （`{"content": "…", "name": "…"}` 当成字符串发过来）。这时不报错拒收，
    而是**认出来、拆开、继续写**，并回一条 `warnings` 教它下次别这样。

    认得出来的条件四条（缺一不算）：

    1. `content` 去掉首尾空白后**以 `{` 开头、以 `}` 结尾**；
    2. 能 `JSON.parse` 成一个**非数组的对象**；
    3. 那个对象里有字符串 `content`；
    4. 它的**每一个键**都在 `TEXT_NODE_KNOWN_KEYS` 里（多一个键就退回"不拆"——
       避免把一段长得像 JSON 的**正文**误拆）。
    """
    raw = args.get("content")
    if not isinstance(raw, str):
        return dict(args), False
    # 按 JS 的空白集裁剪（`canvas/value_semantics.py` 的 `trim_text`）。
    trimmed = trim_text(raw)
    if not trimmed.startswith("{") or not trimmed.endswith("}"):
        return dict(args), False
    try:
        parsed = json.loads(trimmed)
    except (ValueError, RecursionError):
        return dict(args), False
    if not isinstance(parsed, dict):
        return dict(args), False
    if not isinstance(parsed.get("content"), str):
        return dict(args), False
    if any(key not in TEXT_NODE_KNOWN_KEYS for key in parsed):
        return dict(args), False

    inner_mode = parsed.get("mode")
    merged: dict[str, Any] = {
        "content": parsed["content"],
        "nodeId": args.get("nodeId") or (parsed.get("nodeId") if isinstance(parsed.get("nodeId"), str) else None),
        "name": args.get("name") or (parsed.get("name") if isinstance(parsed.get("name"), str) else None),
        "position": _as_position(args.get("position")) or _as_position(parsed.get("position")),
        "sourceNodeIds": _as_string_array(args.get("sourceNodeIds")) or _as_string_array(parsed.get("sourceNodeIds")),
        "mode": args.get("mode")
        or (inner_mode if isinstance(inner_mode, str) and inner_mode in TEXT_WRITE_MODES else None),
        "expectedContentHash": args.get("expectedContentHash"),
    }
    return merged, True


async def _write_text_node_chunked(client: CanvasHttpClient, args: Mapping[str, Any]) -> dict[str, Any]:
    """超长内容分块写。

    三条分支：

    | 情形 | 发法 |
    |---|---|
    | 只有一块 | 一次发给路由 |
    | 多块 + **建**新节点 | 首块建（拿 `nodeId`），其余 `append` + 无分隔符 |
    | 多块 + **改**已有节点 | `replace` / `append` 模式：首块带 CAS 令牌，其余按追加发；`prepend` 模式：**倒着发**（最后一块先发），首发的带 CAS 令牌 |

    ⚠️ `prepend` 倒着发是承重的：每次 prepend 都插到最前面，只有**从尾到头**发
    才能让最终次序正确。正着发会得到一段反过来的内容。
    """
    content = args.get("content")
    if not isinstance(content, str):
        raise CanvasResponseShapeError(context="canvas_write_node", detail="content is not a string")
    chunks = split_text_content(content)
    node_id = args.get("nodeId")

    if len(chunks) == 1:
        return await client.write_text_node(_text_node_body(args, content=content))

    if not node_id:
        first = await client.write_text_node(
            _without_none(
                {
                    "content": chunks[0],
                    "name": args.get("name"),
                    "position": args.get("position"),
                    "sourceNodeIds": args.get("sourceNodeIds"),
                }
            )
        )
        latest = first
        created_id = first.get("nodeId")
        for chunk in chunks[1:]:
            latest = await client.write_text_node(
                _without_none(
                    {
                        "content": chunk,
                        "nodeId": created_id,
                        "mode": "append",
                        "appendSeparator": CHUNK_APPEND_SEPARATOR,
                        "review": CHUNK_REVIEW_MODE,
                    }
                )
            )
        return {**first, "contentLength": latest.get("contentLength")}

    mode = args.get("mode") or DEFAULT_TEXT_WRITE_MODE
    if mode == "prepend":
        latest: dict[str, Any] | None = None
        last_index = len(chunks) - 1
        for index in range(last_index, -1, -1):
            body: dict[str, Any] = {
                "content": chunks[index],
                "nodeId": node_id,
                "mode": "prepend",
                "review": CHUNK_REVIEW_MODE,
            }
            if index == last_index:
                body["expectedContentHash"] = args.get("expectedContentHash")
            else:
                body["appendSeparator"] = CHUNK_APPEND_SEPARATOR
            latest = await client.write_text_node(_without_none(body))
        if latest is None:
            raise CanvasResponseShapeError(context="canvas_write_node", detail="no content chunks produced")
        return latest

    latest = await client.write_text_node(
        _without_none(
            {
                "content": chunks[0],
                "nodeId": node_id,
                "mode": mode,
                "review": CHUNK_REVIEW_MODE,
                "expectedContentHash": args.get("expectedContentHash"),
            }
        )
    )
    for chunk in chunks[1:]:
        latest = await client.write_text_node(
            _without_none(
                {
                    "content": chunk,
                    "nodeId": node_id,
                    "mode": "append",
                    "appendSeparator": CHUNK_APPEND_SEPARATOR,
                    "review": CHUNK_REVIEW_MODE,
                }
            )
        )
    return latest


def _text_node_body(args: Mapping[str, Any], *, content: str) -> dict[str, Any]:
    """单块那一条要发的报文（值为 `None` 的键不发）。"""
    return _without_none(
        {
            "content": content,
            "nodeId": args.get("nodeId"),
            "name": args.get("name"),
            "position": args.get("position"),
            "sourceNodeIds": args.get("sourceNodeIds"),
            "mode": args.get("mode"),
            "expectedContentHash": args.get("expectedContentHash"),
        }
    )


async def _write_text_node(client: CanvasHttpClient, item: Mapping[str, Any]) -> dict[str, Any]:
    """文本节点统一写入：三条前置检查 + 分块写。"""
    content = item.get("content")
    if content is None:
        return {"kind": "text", "ok": False, "error": TEXT_CONTENT_REQUIRED_MESSAGE}
    if not isinstance(content, str):
        return {"kind": "text", "ok": False, "error": TEXT_CONTENT_REQUIRED_MESSAGE}

    node_id = item.get("nodeId")
    if not node_id and item.get("mode"):
        return {"kind": "text", "ok": False, "error": TEXT_MODE_REQUIRES_NODE_ID_MESSAGE}
    name = item.get("name")
    # 判名字是否为空按 **JS 的空白集**：U+FEFF（BOM）算空白，`"\u0085"` 不算。
    # 用 `strip()` 两个方向都反。
    if not node_id and not trim_text(name or ""):
        return {"kind": "text", "ok": False, "error": TEXT_NAME_REQUIRED_MESSAGE}

    # ⚠️ 这里**丢掉 `position`**（下发的字段里没有它）——
    # 位置只在"嵌套 JSON 解包"那一支才可能带进来（`unwrap_nested_text_node_args` 会合并）。
    # 不"顺手"把 `item.position` 带上。
    args: dict[str, Any] = {
        "content": content,
        "nodeId": node_id,
        "name": name,
        "sourceNodeIds": item.get("sourceNodeIds")
        or ([item["sourceNodeId"]] if item.get("sourceNodeId") else None),
        "mode": item.get("mode"),
        "expectedContentHash": item.get("expectedContentHash"),
    }
    unwrapped, wrapped = unwrap_nested_text_node_args(args)
    # 写文本前本应还有两道闸（分阶段内容守卫 + 内容安全闸）——
    # 本仓没有对应实现，见模块 docstring 第 2 节。
    result = await _write_text_node_chunked(client, unwrapped)

    out: dict[str, Any] = {
        "kind": "text",
        "ok": True,
        "nodeId": result.get("nodeId"),
        "assetId": result.get("assetId"),
        "contentLength": result.get("contentLength"),
        "created": result.get("created"),
    }
    if result.get("path") is not None:
        out["path"] = result.get("path")
    if wrapped:
        out["wrapped"] = True
        out["warnings"] = [
            'Detected and unwrapped a nested {"content": ...} JSON layer. Next time, '
            "pass plain markdown directly in `content`."
        ]
    return out


async def _write_table_node(client: CanvasHttpClient, item: Mapping[str, Any]) -> dict[str, Any]:
    """表格节点统一写入：除了出网塑形，其余原样下发。"""
    result = await client.write_table_node(
        _without_none(
            {
                "nodeId": item.get("nodeId"),
                "title": item.get("title"),
                "columns": item.get("columns"),
                "rows": item.get("rows"),
                "filter": item.get("filter"),
                "rowHeight": item.get("rowHeight"),
                "sourceNodeIds": item.get("sourceNodeIds")
                or ([item["sourceNodeId"]] if item.get("sourceNodeId") else None),
            }
        )
    )
    return {
        "kind": "table",
        "ok": True,
        "nodeId": result.get("nodeId"),
        "tablePath": result.get("tablePath"),
        "columnCount": result.get("columnCount"),
        "rowCount": result.get("rowCount"),
        "created": result.get("created"),
    }


async def _write_media_node(client: CanvasHttpClient, item: Mapping[str, Any]) -> dict[str, Any]:
    """媒体节点统一写入：URL 先下载入 vault 再建卡。"""
    asset_path = item.get("assetPath")
    if not isinstance(asset_path, str) or asset_path == "":
        return {"kind": "media", "ok": False, "error": MEDIA_ASSET_PATH_REQUIRED_MESSAGE}
    resolved_path = asset_path
    if _is_http_url(asset_path):
        # http(s) 先 import-url，拿**落盘后的相对路径**去建卡；
        # 失败抛一句带 URL 的话。
        imported = await client.import_url(asset_path)
        imported_path = imported.get("path")
        if not isinstance(imported_path, str) or imported_path == "":
            raise CanvasResponseShapeError(
                context="POST /api/files/import-url",
                detail=f"导入 URL 失败：{asset_path}（导入结果里没有 path）",
            )
        resolved_path = imported_path

    result = await client.write_media_node(
        _without_none(
            {
                "assetPath": resolved_path,
                "sourceNodeIds": item.get("sourceNodeIds")
                or ([item["sourceNodeId"]] if item.get("sourceNodeId") else None),
                "allowDuplicate": item.get("allowDuplicate"),
            }
        )
    )
    return {
        "kind": "media",
        "ok": True,
        "nodeId": result.get("nodeId"),
        "assetId": result.get("assetId"),
        "assetType": result.get("assetType"),
        "assetPath": resolved_path,
        "reused": result.get("reused"),
    }


async def write_canvas_item(client: CanvasHttpClient, item: Mapping[str, Any]) -> dict[str, Any]:
    """按 `kind` 分派到文本 / 表格 / 媒体三支。"""
    kind = item.get("kind")
    if kind == "text":
        return await _write_text_node(client, item)
    if kind == "table":
        return await _write_table_node(client, item)
    if kind == "media":
        return await _write_media_node(client, item)
    # schema 把 `kind` 限成三个值；走到这里是调用方绕过了校验（或我们改 schema 忘了改这里）。
    return {"kind": kind, "ok": False, "error": f"unsupported kind: {kind!r}"}


def _is_new_node_result(result: Mapping[str, Any]) -> bool:
    """只有真新建才可撤；复用/更新旧卡不能因一次撤销被删掉。"""
    return (
        result.get("ok") is True
        and isinstance(result.get("nodeId"), str)
        and bool(result.get("nodeId"))
        and result.get("reused") is not True
        and result.get("created") is not False
    )


async def canvas_write_node(
    client: CanvasHttpClient,
    arguments: Mapping[str, Any],
    *,
    edit_history: AgentEditHistory | None = None,
) -> Any:
    """`canvas_write_node`：单写 / 批量两条路。

    出网体的三种形态（注意**都不是 `isError`**——它们是"写了但没写成"，
    agent 读 `ok:false` 与 `error` 自纠）：

    1. 批量：`{batch:true, ok, count, successCount, errorCount, results, errors?}`
       （`errors` **只在非空时出现**）；
    2. 单写缺 `kind`：`{ok:false, error:"Provide `kind` ..."}`；
    3. 单写：`{kind, ok:true, ...}` 或 `{ok:false, kind?, error}`。
    """
    items = arguments.get("items")
    if isinstance(items, list):
        results: list[dict[str, Any]] = []
        for index, item in enumerate(items):
            # Why 顺序 `await`：见模块 docstring「写序是承重的」。
            entry: dict[str, Any] = {"index": index}
            if not isinstance(item, Mapping):
                entry.update({"ok": False, "error": "each item must be an object"})
                results.append(entry)
                continue
            try:
                entry.update(await write_canvas_item(client, item))
            except Exception as error:  # noqa: BLE001 —— 逐条失败不打断整批
                logger.warning("canvas_write_node batch item %d failed: %s", index, error)
                if isinstance(item.get("kind"), str):
                    entry["kind"] = item["kind"]
                entry.update({"ok": False, "error": describe_failure(error)})
            results.append(entry)

        if edit_history is not None:
            workspace_dir = await client.get_workspace_dir()
            for result in results:
                if _is_new_node_result(result):
                    edit_history.record_create(workspace_dir, result["nodeId"])

        errors = [entry for entry in results if entry.get("ok") is not True]
        structured: dict[str, Any] = {
            "batch": True,
            "ok": not errors,
            "count": len(results),
            "successCount": len(results) - len(errors),
            "errorCount": len(errors),
            "results": results,
        }
        if errors:
            structured["errors"] = errors
        return structured_result(structured)

    if arguments.get("kind") is None:
        return structured_result({"ok": False, "error": MISSING_KIND_MESSAGE})

    try:
        result = await write_canvas_item(client, arguments)
    except Exception as error:  # noqa: BLE001 —— 单写：翻成 `{ok:false, ...}`
        logger.warning("canvas_write_node single write failed: %s", error)
        failed: dict[str, Any] = {"ok": False}
        if isinstance(arguments.get("kind"), str):
            failed["kind"] = arguments["kind"]
        failed["error"] = describe_failure(error)
        return structured_result(failed)
    if edit_history is not None and _is_new_node_result(result):
        workspace_dir = await client.get_workspace_dir()
        edit_history.record_create(workspace_dir, result["nodeId"])
    return structured_result(result)


def register_canvas_write_tools(
    registry: ToolRegistry,
    client: CanvasHttpClient,
    edit_history: AgentEditHistory | None = None,
) -> None:
    """把写面五件挂上（次序即注册表的声明次序）。"""
    write_handlers: tuple[tuple[str, dict[str, Any], Any], ...] = (
        ("canvas_apply_text_edits", APPLY_TEXT_EDITS_INPUT, canvas_apply_text_edits),
        ("canvas_group_nodes", GROUP_NODES_INPUT, canvas_group_nodes),
        ("canvas_group_recent_outputs", GROUP_RECENT_OUTPUTS_INPUT, canvas_group_recent_outputs),
        (
            "canvas_write_node",
            WRITE_NODE_INPUT,
            lambda client, arguments: canvas_write_node(
                client, arguments, edit_history=edit_history
            ),
        ),
        ("canvas_ungroup_node", UNGROUP_NODE_INPUT, canvas_ungroup_node),
    )
    for name, schema, handler in write_handlers:
        registry.register(
            ToolSpec(name=name, description=DESCRIPTIONS[name], input_schema=schema),
            bind_client(client, handler),
        )


__all__ = [
    "canvas_apply_text_edits",
    "canvas_group_nodes",
    "canvas_group_recent_outputs",
    "canvas_ungroup_node",
    "canvas_write_node",
    "describe_failure",
    "register_canvas_write_tools",
    "split_text_content",
    "unwrap_nested_text_node_args",
    "write_canvas_item",
]
