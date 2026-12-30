r"""节点详情的 **LLM 裁剪**（长文本内联上限 / 预览 + 大纲）。

## 为什么在 MCP 这一层

这两个 shaping 函数与两个常量长在 **MCP 工具层**，不在 HTTP 路由上——路由回的是
完整详情（本仓 `canvas/node_views.py::compose_node_detail` 就是全文本，
**没有** 4000 字符上限）。所以我们照原位实现：路由给全量，我们在这里裁。

## 裁法（三格）

| 文档长度（**UTF-16 码元**） | 出网 |
|---|---|
| `<= 4000` | 原样 + `textTotalLines` + `textTotalChars` |
| `> 4000` | **去掉** `textContent`，改给 `textPreview`（前 600 字）+ `textOutline`（标题大纲） |

⚠️ `textTotalChars` 与那个 4000 的闸都用 **UTF-16 码元**（JS 的 `.length`）——
见 `markdown_text.utf16_length` 的 Why。用 `len()` 会让塞满 emoji 的文档跨过不同的边。

⚠️ `textContentHash` **两种长度都保留**（它是 `canvas_apply_text_edits` 的 CAS 令牌，
裁掉就等于把"改这份文档"的路堵死）——它不在被删的键里。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from mcp_server.markdown_text import build_markdown_outline, count_lines, utf16_length

# 内联上限与预览字数。
TEXT_CONTENT_INLINE_MAX: Final = 4000
TEXT_PREVIEW_CHARS: Final = 600

# 承载正文的键名（「不是字符串就当没有正文」那句判据用的键）。
TEXT_CONTENT_KEY: Final = "textContent"
TEXT_CONTENT_HASH_KEY: Final = "textContentHash"


def shape_node_detail_for_llm(node: dict[str, Any]) -> dict[str, Any]:
    """一个节点的详情 → 给模型看的形状。

    非文本节点（没有 `textContent` 字符串）**原样返回**——不去猜它有没有别的长字段。
    """
    text_content = node.get(TEXT_CONTENT_KEY)
    if not isinstance(text_content, str):
        return dict(node)

    stats = {
        "textTotalLines": count_lines(text_content),
        "textTotalChars": utf16_length(text_content),
    }
    if utf16_length(text_content) <= TEXT_CONTENT_INLINE_MAX:
        shaped = dict(node)
        shaped.update(stats)
        return shaped

    shaped = {key: value for key, value in node.items() if key != TEXT_CONTENT_KEY}
    shaped.update(stats)
    # `textPreview` 按码位切（不是 UTF-16 码元切片）——理由见
    # `markdown_text` 模块 docstring 第 3 条：宁可多带一个 astral 字符，
    # 也不产出孤立代理（`str` 表示不了，且 JSON 会非法）。
    shaped["textPreview"] = text_content[:TEXT_PREVIEW_CHARS]
    shaped["textOutline"] = build_markdown_outline(text_content)
    return shaped


def shape_node_details_for_llm(structured: dict[str, Any]) -> dict[str, Any]:
    """批量版。

    `missing` **只在非空时出现**——
    空数组与"没有这个键"对 agent 是两种意思（前者是"我查了、都在"，后者是
    "这次没这个信息"）。
    """
    nodes = structured.get("nodes")
    if not isinstance(nodes, list):
        raise ValueError("node details response has no nodes[] array")
    shaped: dict[str, Any] = {
        "nodes": [
            shape_node_detail_for_llm(node) if isinstance(node, dict) else node
            for node in nodes
        ]
    }
    missing = structured.get("missing")
    if isinstance(missing, list) and missing:
        shaped["missing"] = missing
    return shaped


@dataclass(frozen=True)
class TextNodeRead:
    """一次"取文本节点全文"的结果：要么 `(content, content_hash)`，要么 `error`。

    Why 不用 `(content, error)` 那种两元组：两个都是字符串，调用方很容易把错误文案
    当成正文哈希用（本包的第一版就是这么写的，读起来完全看不出哪个是哪个）。
    """

    content: str | None = None
    content_hash: str | None = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        """取到了吗。"""
        return self.error is None and self.content is not None and self.content_hash is not None


def read_text_node_content(
    node: dict[str, Any] | None, node_id: str, missing: list[str]
) -> TextNodeRead:
    """从一条详情里取出**全文**与它的哈希（grep / 读窗口共用）。

    取不到就回一个带 `error` 的结果。判据：

    - 节点不在 → `Canvas node not found: <id>`（在 `missing` 里）或
      `Canvas node unavailable: <id>`（不在 `missing` 里——"查不到"与"不在画布上"
      是两句不同的话）；
    - 不是文本节点（没有 `textContent` 字符串，或没有 `textContentHash`）→
      `Node is not a readable text node: <id> (type=<type>)`。

    ⚠️ 我们读的是**路由给的全量详情**，所以这里的 `textContent` 对长文档也在
    （不像 `canvas_get_node` 的出网那样被裁成 preview）——grep/读窗口要的正是全文。
    """
    if node is None:
        if node_id in missing:
            return TextNodeRead(error=f"Canvas node not found: {node_id}")
        return TextNodeRead(error=f"Canvas node unavailable: {node_id}")
    content = node.get(TEXT_CONTENT_KEY)
    content_hash = node.get(TEXT_CONTENT_HASH_KEY)
    if not isinstance(content, str) or not isinstance(content_hash, str) or content_hash == "":
        node_type = node.get("type")
        return TextNodeRead(
            error=f"Node is not a readable text node: {node_id} (type={node_type})"
        )
    return TextNodeRead(content=content, content_hash=content_hash)


__all__ = [
    "TEXT_CONTENT_HASH_KEY",
    "TEXT_CONTENT_INLINE_MAX",
    "TEXT_CONTENT_KEY",
    "TEXT_PREVIEW_CHARS",
    "TextNodeRead",
    "read_text_node_content",
    "shape_node_detail_for_llm",
    "shape_node_details_for_llm",
]
