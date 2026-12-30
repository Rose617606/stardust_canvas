"""文本节点的**建**那一支：`.md` 落工作区根 + 一个 text 节点。

这一段只有 30 行，但**判据散在三层**，每层各自有一条会静默错的：

| 层 | 判据 | 抄平的后果 |
|---|---|---|
| 资产库（`assets.create`） | `.md` 落**工作区根**、名字走 `ensureMdName` | 落到别处 / 扩展名不对——本仓库的 `Vault.create_text_asset` 已照此实现 |
| 本模块（`createTextNode`） | `description` **只在真值时**进 metadata | 空串进 metadata，读回来像"有描述" |
| 路由（`writeTextNode` 分支 B） | `contentLength` 取 **UTF-16 码元数** | 用 Python 的 `len` 数**码点**，星平面字符差一半 |

**最后一格是这一支独有的**：改那一支（分支 A）的 `contentLength` 是**服务算出来的**
，两个源口径不同——别统一成一个。

另有两处**不是判据、是事实约束**，照此：

- 找刚插入的节点是**从末尾往前扫、命中即停**：同 `assetId` 出现
  多次时取的是数组里**最后一个**。改成从前往后找会取反。
- 找不到时直接抛错 → **500**，不是 404。
  那是"不可能发生"的断言，抄成 404 会改变契约。
"""

import hashlib
import logging
from typing import Any, Mapping

from .constants import TEXT_REVISION_KEY
from .errors import CanvasError
# Why 从 `text_units` 取而不是本模块再写一份：`.length` 是**码元**这条语义住在很多地方，
# 三处各写各的正是它分岔的源头（见 `text_units` 模块头）。
from . import text_units
from .models import CanvasFile
from .protocol import snippet

logger = logging.getLogger(__name__)

# 节点类型。
TEXT_NODE_TYPE = "text"

# 文本资产的扩展名。放在这里与 `table_node.TABLE_FILE_EXTENSION` 同一处置——
# 文件 API 直写那一跳（P-330 的 `announce_content_file_write`）按扩展名分流修订号记录。
TEXT_FILE_EXTENSION = ".md"

# 文本节点资产的源标记。两个都是固定常量，**值**照此：
# 它们进 `metadata.source_tool` 与节点的 `data.source_tool`，是"这条节点是谁写的"的凭据。
AGENT_CANVAS_TEXT_SOURCE_TOOL = "hub_canvas_write_node"
CANVAS_TEXT_AGENT_PROMPT_SOURCE = "agent"

# 找不到刚建的节点时那句话。**保持一致**。
TEXT_NODE_NOT_CREATED_MESSAGE = "创建后找不到文本节点"

# 有 `mode` 却没有 `nodeId` 时的拒绝措辞。**保持一致**——
# 客户端可能按这句话做分支。
MODE_REQUIRES_NODE_ID_MESSAGE = (
    "`mode` is only valid when patching an existing node (provide `nodeId`)."
)

# `mode` / `appendSeparator` / `review` 三个字段的取值全集。
TEXT_WRITE_MODES: tuple[str, ...] = ("replace", "append", "prepend")
APPEND_SEPARATORS: tuple[str, ...] = ("auto-newline", "none")
REVIEW_MODES: tuple[str, ...] = ("auto", "suppress")

# 路由那两个字段的缺省值：mode 缺省 replace、appendSeparator 缺省 auto-newline。
DEFAULT_WRITE_MODE = "replace"
DEFAULT_APPEND_SEPARATOR = "auto-newline"

# 两个模式的名字在**两处**被读到，写成常量免得漂：写入模式
# 与分隔符。
WRITE_MODE_REPLACE = "replace"
WRITE_MODE_APPEND = "append"
APPEND_SEPARATOR_NONE = "none"

# 自动补的那个换行。
CONCATENATION_NEWLINE = "\n"


class TextNodeError(CanvasError):
    """文本节点这一路的拒绝。"""


class TextNodeNotCreatedError(TextNodeError):
    """刚建的资产在画布上找不到对应节点（直接抛错）→ 500。

    Why 500 而不是 404：这是**"不可能发生"断言**——前一步刚把节点加进同一份
    画布，找不到说明服务端自己坏了，不是"客户端要的资源没有"。报 404 会让调用方
    去改一个没写错的入参。
    """

    def __init__(self) -> None:
        super().__init__(TEXT_NODE_NOT_CREATED_MESSAGE)


class TextNodeNotFoundError(TextNodeError):
    """画布上没有这个节点 id。→ 404。"""

    def __init__(self, node_id: object) -> None:
        self.node_id = node_id
        super().__init__(f"Canvas node not found: {node_id}")


class NotATextNodeError(TextNodeError):
    """节点在，但不是文本。→ 400。

    与"节点没了"分开的理由：**让 MCP 层分清"工具用错了"与"节点没了"**。
    """

    def __init__(self, node_id: object, node_type: object) -> None:
        self.node_id = node_id
        self.node_type = node_type
        super().__init__(
            f"Node is not a text node: {node_id} (type={node_type}). "
            "Use canvas_update_text_node only on text nodes."
        )


class NotATextNodeEditError(TextNodeError):
    """同上，但**措辞更短**——`apply-edits` / `revert-edits` 那两条路用的。

    两条路的消息分别是：带类型与工具名提示的长句，以及只带 node id 的短句。

    Why 分成两个类而不是"统一成一句"：**措辞是出网的一部分**（客户端可能按它做分支），
    而这两句**确实不一样**——一条是给"改内容"的调用方看的（所以附带工具名提示），
    一条是给锚点编辑那两条路看的。状态码与码相同，只有 `message` 不同。
    """

    def __init__(self, node_id: object) -> None:
        self.node_id = node_id
        super().__init__(f"Node is not a text node: {node_id}")


class TextNodeAssetMissingError(TextNodeError):
    """文本节点身上解不出 `assetId`。→ 404。"""

    def __init__(self, node_id: object) -> None:
        self.node_id = node_id
        super().__init__(f"Text node has no asset reference: {node_id}")


class TextNodeAssetReferenceMissingError(TextNodeError):
    """路由侧那一句**改完之后**的复核：节点解不出资产引用。→ 404。

    Why 与上面的 `TextNodeAssetMissingError` 分成两个类：它们就是两句不同的话
    （`has no asset reference` 对 `missing asset reference`），位置也不同——这一条在
    **服务返回之后**、路由层；上面那条在服务内部、动盘之前。两句话一样长但指的不是
    同一个时刻，码也分开（客户端按码分支）。
    """

    def __init__(self, node_id: object) -> None:
        self.node_id = node_id
        super().__init__(f"Text node missing asset reference: {node_id}")


class TextAssetNotFoundError(TextNodeError):
    """节点指着一行 vault 里没有的资产。→ 404。"""

    def __init__(self, node_id: object) -> None:
        self.node_id = node_id
        super().__init__(f"Asset not found for node: {node_id}")


class TextContentConflictError(TextNodeError):
    """CAS 令牌对不上：别人在你读完之后改过这份内容。→ 409。

    `current_hash` 是**服务端此刻算出来的那个哈希**——把它放进消息里，好让调用方
    知道该拿哪个值重试。
    """

    def __init__(self, current_hash: str) -> None:
        self.current_hash = current_hash
        super().__init__(
            "Text node content changed since your last read "
            f"(current contentHash: {current_hash}). "
            "Re-run canvas_grep_text or canvas_read_text and retry with fresh content."
        )


def sha256_hex(text: str) -> str:
    """SHA-256 十六进制摘要。

    Why 按 UTF-8 编码再算：字符串的统一编码是 UTF-8。文件读出来是字符串、
    写进去也是字符串，中间这一层编码必须与读端一致，否则哈希对不上（CAS 会永远冲突）。
    """
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def next_text_content(
    existing: str, content: str, mode: str, append_separator: str
) -> str:
    """三种写入模式的结果内容。

    行为：replace 直接用新内容；append 把新内容接在旧内容后面；其余值按
    prepend 处理，把旧内容接在新内容后面。append/prepend 都可能自动补一个换行。

    四处一致、抹平了会写坏文件：

    1. **`append` 与 `prepend` 看的是不同的字符串**：追加看**旧内容**的结尾，
       前插看**新内容**的结尾。抄成同一个判据，前插就会在标题与正文之间少一个换行
       （或者凭空多一个前导空行）。
    2. **空串那一格不加换行**：旧内容为空时追加**不**产生前导 `\\n`；新内容为空时
       前插**不**产生尾部 `\\n`。少了这一格，空文档上追加的第一段会以一个空行开头。
    3. **分隔符 `none` 时一个换行都不加**（两个模式都是）。
    4. **`else` 兜住一切**非 replace/append 的值（= 前插）。DTO 那层挡住别的取值，
       但这是公开的纯函数，判据照此。
    """
    if mode == WRITE_MODE_REPLACE:
        return content
    if mode == WRITE_MODE_APPEND:
        separator = (
            ""
            if append_separator == APPEND_SEPARATOR_NONE
            else (
                CONCATENATION_NEWLINE
                if existing != "" and not existing.endswith(CONCATENATION_NEWLINE)
                else ""
            )
        )
        return f"{existing}{separator}{content}"
    separator = (
        ""
        if append_separator == APPEND_SEPARATOR_NONE
        else (
            CONCATENATION_NEWLINE
            if content != "" and not content.endswith(CONCATENATION_NEWLINE)
            else ""
        )
    )
    return f"{content}{separator}{existing}"


def utf16_length(value: Any) -> int:
    """JS 字符串的 `.length`：**UTF-16 码元数**。

    这个数会出网（回执里的 `contentLength`），差一半就是合约差异——所以判据不能是
    Python 的 `len()`（它数**码点**，星平面字符差一倍）。

    实现住在 `canvas.text_units` 的 `utf16_length`：**这条语义住在很多地方**，本模块与
    `group_ops` 各存一份"对的"，而 `protocol.snippet` / `document_edit.cap_line`
    各存一份"错的"——三处各写各的正是分岔的源头。这里按公开名转出去，
    调用方（`service` / `app`）经本包装取用；`group_ops` 直接消费 `canvas.text_units`。
    """
    return text_units.utf16_length(value)


def text_node_metadata(content: Any) -> dict[str, Any]:
    """`createTextNode` 交给 `assets.create` 的那份 metadata。

    行为：description 只在真值时写入，另加 source_tool。

    两处照此：

    - **`description` 只在真值时进**（`...cond ? {k: v} : {}`）——空串/全空白时
      **键缺席**，不是 `description: ""`。这个值读回来会进节点的 `data.description`，
      而下游按**真值**判"有没有描述"（`asset_projection` 那三个文案字段），
      所以写进去一个空串等于凭空多出一句"有描述"。
    - **`description` 是摘要不是全文**：`snippet2(opts.content)`，
      截断 100 字 + U+2026。
    """
    metadata: dict[str, Any] = {}
    description = snippet(content)
    if description:
        metadata["description"] = description
    metadata["source_tool"] = AGENT_CANVAS_TEXT_SOURCE_TOOL
    return metadata


def text_node_extra_data() -> dict[str, Any]:
    """投影节点时并进 `data` 的那两个键。

    **与 `file-node` 那份不是同一份**（那边是 `viewMode`）——别复用，也别"统一"。
    """
    return {
        "source_tool": AGENT_CANVAS_TEXT_SOURCE_TOOL,
        "promptSeedSource": CANVAS_TEXT_AGENT_PROMPT_SOURCE,
    }


def last_node_with_asset(canvas: Mapping[str, Any], asset_id: Any) -> dict[str, Any] | None:
    """画布上**最后一个**指向这个资产的节点；没有则 `None`。

    三处照此：

    - **从末尾往前扫**、命中即停——同 `assetId` 在画布上出现多次时答案是**最后一个**，
      不是第一个。改成从前往后找会取反。
    - 判据是 **assetId 严格相等**：缺 `assetId` 的节点不匹配（不是"空串匹配空串"）。
    - 非对象元素（手改坏的画布）只是"不匹配"，**不是崩溃**。
    """
    nodes = canvas.get("nodes") if isinstance(canvas, Mapping) else None
    if not isinstance(nodes, list):
        return None
    for node in reversed(nodes):
        if isinstance(node, Mapping) and node.get("assetId") == asset_id:
            return dict(node)
    return None


def attach_text_revisions(
    canvas: CanvasFile, revisions: Mapping[str, int]
) -> CanvasFile:
    """把服务端内存里记录的 `textRevision` 贴回文本节点——**读面**这一跳（P-329）。

    Why 需要它：`textRevision` 是瞬时键（`constants.TRANSIENT_DATA_KEYS`），
    `prune_canvas_file_for_persist` 落盘前会摘掉它，而网关缓存装的正是**裁剪后**的
    画布（缓存直接指向修复后的画布）⇒ 只靠缓存的 GET 永远
    没有这一格。但客户端的重读 effect 判的就是**这一格的变化**
    （`TextNode.tsx` 的重读依赖表里有它），没有它，"外部改正文后卡面刷新"不成立。
    修订号本身没有持久载体（只在内存里），所以：写路径记录
    （`Canvas` 的三条文本写法）、读路径贴回（本函数）。

    Why 返回副本、**不改入参**：`Canvas.get_canvas` 交出去的就是 `self._cached`
    那一份（同一对象）。就地贴回等于把瞬时键写进缓存——下一次保存的入站画布会带着它，
    "缓存＝盘上那份"这条不变量就破了（`stable_canvas_hash` 判等价时还会多背一条与
    盘面无关的键）。没有可贴的节点时**原样返回**，不白复制一份大画布。

    Why 键是**文件路径**（节点 `data.path`）而不是节点 id：修订号描述的是**那份
    `.md` 的内容**，节点只是引用它。冷加载的 id 迁移会换节点 id、但 `data.path`
    不变——按 id 存会在迁移后失联（同 P-323 按表格的 `tablePath` 存的理由）。

    防御：非文本节点、`data` 不是对象、`path` 不是非空串、记录值不是整数
    （`bool` 是 `int` 的子类，单独挡掉）一律跳过——读面不能因为一格脏记录而崩
    （工程规范第 5 条）。
    """
    if not revisions:
        return canvas
    nodes = canvas.get("nodes") if isinstance(canvas, dict) else None
    if not isinstance(nodes, list):
        return canvas
    next_nodes: list[Any] | None = None
    for index, node in enumerate(nodes):
        if not isinstance(node, Mapping) or node.get("type") != TEXT_NODE_TYPE:
            continue
        data = node.get("data")
        if not isinstance(data, Mapping):
            continue
        text_path = data.get("path")
        # `if (!path)` 的 JS 真值判：空串与缺键同一判据——没有盘上文件的文本节点
        # 本来就没有可重读的东西（`TextNode.tsx` 对 `textPath` 缺席是直接标"已加载"）。
        if not isinstance(text_path, str) or not text_path:
            continue
        revision = revisions.get(text_path)
        if isinstance(revision, bool) or not isinstance(revision, int):
            continue
        if data.get(TEXT_REVISION_KEY) == revision:
            continue
        if next_nodes is None:
            next_nodes = list(nodes)
        next_nodes[index] = {**node, "data": {**data, TEXT_REVISION_KEY: revision}}
    if next_nodes is None:
        return canvas
    return {**canvas, "nodes": next_nodes}


__all__ = [
    "AGENT_CANVAS_TEXT_SOURCE_TOOL",
    "APPEND_SEPARATORS",
    "CANVAS_TEXT_AGENT_PROMPT_SOURCE",
    "DEFAULT_APPEND_SEPARATOR",
    "DEFAULT_WRITE_MODE",
    "MODE_REQUIRES_NODE_ID_MESSAGE",
    "NotATextNodeEditError",
    "NotATextNodeError",
    "REVIEW_MODES",
    "TEXT_FILE_EXTENSION",
    "TEXT_NODE_NOT_CREATED_MESSAGE",
    "TEXT_WRITE_MODES",
    "TextAssetNotFoundError",
    "TextContentConflictError",
    "TextNodeAssetMissingError",
    "TextNodeAssetReferenceMissingError",
    "TextNodeError",
    "TextNodeNotCreatedError",
    "TextNodeNotFoundError",
    "attach_text_revisions",
    "utf16_length",
    "last_node_with_asset",
    "next_text_content",
    "sha256_hex",
    "text_node_extra_data",
    "text_node_metadata",
]
