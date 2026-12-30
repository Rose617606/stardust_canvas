"""画布协议层的纯函数：标识符解析与资产索引。

共同点是**纯、小、每个都有边界**——正因如此最容易"看着像就写"。
它们被画布操作面几乎每一处调用，判错一处会静默地影响一大片：

- `is_clone_node` 决定去重认不认这个节点；
- `build_asset_index` 决定"同一个资产被摆上画布两次"会不会被认出来；
- `parse_node_id` 决定三级兜底里最后那一级能不能解出 assetId。

**每个与 Python 默认语义不同的判据逐处注明。**
"""

import re
from collections.abc import Mapping, Sequence
from typing import Any

from .constants import PROMPT_SNIPPET_LIMIT
from .text_units import slice_text, utf16_length
from .models import CanvasNode
from .value_semantics import trim_text

# `meta` 里标记"我是克隆节点"的那个键。写盘裁剪必须保留它——之前每次保存都会把它
# 抹掉，索引于是把克隆节点当成 origin。
_CLONE_OF_KEY = "cloneOf"

# 边 id 的形状：`<source>-><target>`。
_EDGE_ID_SEPARATOR = "->"

# 节点 id 里分隔"资产 id"与"克隆节点 id"的字符。
_NODE_ID_CLONE_SEPARATOR = "~"

# 懒创建的空卡（还没落到真实资产上的占位槽）的 id 前缀。
EMPTY_PLACEHOLDER_PREFIX = "empty-"

# comfyui 插件的 `pluginId` 取值。
# 画布层把它当**数据里的一个字符串值**用（节点 data 的 `pluginId` 字段），
# 与 `plugin_storage` 里那个同名的存储域标识是两回事。
COMFYUI_PLUGIN_ID = "comfyui"

# 路径安全闸认的两种"绝对形状"：盘符前缀与 URL 前缀，各一个不区分大小写的正则。
_DRIVE_LETTER_PREFIX = re.compile(r"^[a-z]:/", re.IGNORECASE)
_URL_PREFIX = re.compile(r"^https?://", re.IGNORECASE)


def is_clone_node(node: CanvasNode) -> bool:
    """这个节点是不是某个 origin 的克隆节点。

    Why 判"不是 `null` 也不是 `undefined`"（**宽松**）而不是"键在不在"：JS 的宽松相等
    同时排除这两者，但对其他假值（`0` / `""`）是**真**——所以 `cloneOf: ""` 也算克隆节点。
    Python 的 `is not None` 恰好等价：缺键 → None → 假；显式 `None` → 假；
    `""` / `0` → 真。
    """
    meta = node.get("meta")
    if not isinstance(meta, dict):
        return False
    return meta.get(_CLONE_OF_KEY) is not None


def build_asset_index(nodes: list[CanvasNode]) -> dict[str, str]:
    """`assetId → 节点 id`；**克隆节点不进索引**。

    Why 跳过克隆：同一资产可以对应多个节点——第一个上画布的是 **origin**，后续的
    是 **clone**（同 `assetId` + `meta.cloneOf`）。去重只认 origin，否则同一个
    assetId 会被索引两遍，去重失效。

    Why 是**后写覆盖**而不是"第一个赢"：JS `Map` 的 `set` 遇到同键覆盖旧值。
    现实里两个非克隆节点共享 assetId 属于别名异常
    （别处有自愈逻辑），但**判据本身是覆盖**——按 `setdefault` 写出来在这份输入上
    结果不同。

    Why 判 `assetId` 的**真值**而不是键在不在：空串为假。
    写成 `if "assetId" in n` 会把 `assetId: ""` 也索引进去，得到一个空串键。
    """
    index: dict[str, str] = {}
    for node in nodes:
        if is_clone_node(node):
            continue
        asset_id = node.get("assetId")
        # Why 判真值而不是判键在不在：见上。字段类型层保证这里是字符串或缺失，
        # 所以 Python 的 bool() 与 JS 真值在这个取值域上同结果。
        if not asset_id:
            continue
        node_id = node.get("id")
        # 防御：字段类型层保证 id 是非空字符串（`string().min(1)`），所以这一句
        # 在入站路径上不可达。留着是因为本函数是公开的纯函数，别的调用方未必先过那道闸
        # ——一个 None 键会静默污染索引，比在这里多问一句贵得多。
        if not isinstance(node_id, str) or node_id == "":
            continue
        index[asset_id] = node_id
    return index


def derive_edge_id(source_id: str, target_id: str) -> str:
    """边的 id 由两个端点推出。

    Why 边 id 是推导的而不是随机的：同一条 derivation 边在任何写者手里都得到同一个 id，
    于是"这条边已经有了"是一句可以算的话——不必靠查重来决定建不建。
    """
    return f"{source_id}{_EDGE_ID_SEPARATOR}{target_id}"


def parse_node_id(node_id: str) -> dict[str, str]:
    """从节点 id 里解出 `assetId`（可能还有 `cloneId`）。

    没有分隔符 ⇒ 整个 id 就是资产 id；否则**最后一个** `~` 之前是 `assetId`、
    之后是 `cloneId`。

    Why 切**最后一个**分隔符：资产 id 本身可能含 `~`，从第一个切会把资产 id 切断。
    """
    separator = node_id.rfind(_NODE_ID_CLONE_SEPARATOR)
    if separator == -1:
        return {"assetId": node_id}
    return {
        "assetId": node_id[:separator],
        "cloneId": node_id[separator + 1 :],
    }


def is_empty_placeholder_id(node_id: str) -> bool:
    """它是不是懒创建的空卡（还没落到真实资产上的生成槽）。"""
    return node_id.startswith(EMPTY_PLACEHOLDER_PREFIX)


def resolve_asset_id_from_node(node: CanvasNode) -> str | None:
    """从节点解出它的 assetId——**三级兜底**。

    三级依次是：顶层 `assetId` → `data.assetId`（**非空字符串**才算）→ 从节点 id
    解出来的。顶层 `assetId` 只要不是 `None` 就到此为止：字符串原样返回，非字符串
    回 `None`，不再回落到下一级。

    Why 最后一级不能省：`id === assetId` 是资产对应节点的既有形状，
    没有它的节点（以及 `assetId~cloneId` 形状的克隆节点）只能靠 id 反解。
    """
    top_level = node.get("assetId")
    if top_level is not None:
        return top_level if isinstance(top_level, str) else None
    data = node.get("data")
    data_asset_id = data.get("assetId") if isinstance(data, dict) else None
    if isinstance(data_asset_id, str) and data_asset_id != "":
        return data_asset_id
    node_id = node.get("id")
    if not isinstance(node_id, str):
        return None
    return parse_node_id(node_id)["assetId"]


def to_edge_summary(edge: dict[str, Any]) -> dict[str, Any]:
    """边的摘要——**只有三个字段**。

    三个键 `source`、`target`、`type` 都从边上取；缺键时值是 `undefined`，JSON
    序列化再把那个键丢掉。

    Why 值得单独一个函数：边上还有 `id` 与 `data`（里面有 time / prompt / model
    ——当次生成的血缘快照）。摘要**一个都不给**。顺手把整个边对象丢出去，会把血缘
    快照一并漏给 agent，而那是资产行的东西、不是该从这里出的。

    Why 按"**键在不在**"判、不按"值是不是 `None`"判：边上**没有**这个键时值是
    `undefined`，由 `JSON.stringify` **丢掉那个键**；键在、值是 `null` 时**留下
    `"type": null`**。两者结果相反，而 Python 的 `None` 一个人兼着 `undefined` 与
    `null` 两个角色（`src/canvas/document_edit.py` 的 `UNDEFINED` 就是为了这同一区分），
    所以判据只能是 `key in edge`。这正是本项目栽过的那个形状：`"value": null` 与
    "没有 value" 被合成了一个判据。

    ⚠️ 这一条只影响**键在、值是 `null`** 那一格：键缺席仍然丢键、
    非 `null` 的值原样带出——原本在的键一个不丢。
    """
    out: dict[str, Any] = {}
    for key in ("source", "target", "type"):
        if key in edge:
            out[key] = edge[key]
    return out


def resolve_canvas_node_data_path(node: CanvasNode) -> str | None:
    """节点自称的数据文件路径，收敛成**相对工作区**的相对路径。

    这是一道**路径安全闸**，不是格式化。它把"节点自称文件在哪"收敛成工作区内的
    相对路径：反斜杠统一成 `/`、开头的 `./` 去掉；空值、绝对路径、盘符、URL、任何
    `..` 段一律不认，因为下一步就是拿它去拼路径读文件。

    Why `..` 只在**自成一段**时才算越界：`a..b.md` 与 `notes/..hidden.md` 都是正常
    文件名。按子串判会把它们挡掉。
    """
    data = node.get("data")
    value = data.get("path") if isinstance(data, dict) else None
    if not isinstance(value, str):
        return None
    normalized = trim_text(value).replace("\\", "/")
    if normalized.startswith("./"):
        normalized = normalized[2:]
    if not normalized:
        return None
    if normalized.startswith("/"):
        return None
    if _DRIVE_LETTER_PREFIX.match(normalized) or _URL_PREFIX.match(normalized):
        return None
    if any(segment == ".." for segment in normalized.split("/")):
        return None
    return normalized


def snippet(text: object) -> str | None:
    """提示词的短摘要——给列表用，截断到 PROMPT_SNIPPET_LIMIT。

    空值、空串、纯空白 ⇒ `None`；超过上限时截到上限再补一个省略号。

    Why 截断后补的是 **U+2026（…）** 而不是三个点：那是一个字符，`len` 会差 2。
    Why 判据是 `>` 而不是 `>=`：正好达到上限个**码元**不截断。

    ⚠️ **`length` 与 `slice` 数的都是 UTF-16 码元**
    （`src/canvas/text_units.py` 的 `utf16_length`、`slice_text` 都按码元计数）：
    `"😀" × 60` 是 60 个码点、**120 个码元**，按码点判就"不超上限"→ **一个字都不截**。
    落点是节点摘要的 `promptSnippet`（`src/canvas/node_views.py` 的 `build_node_summary`）
    与节点 `data.description`；本模块与 `src/canvas/text_node.py` 的 `utf16_length`
    必须按 UTF-16 码元计数。

    防御：非字符串一律回 None。非字符串且为真值时，JS 会走到 `text.trim()` 抛 TypeError（500）——
    那对一份读接口不是可接受的结果；这里从宽处理并在此注明（属我们的收紧，
    入站路径上 `metadata.prompt` 由表单写死，不可达）。
    """
    if not isinstance(text, str):
        return None
    # Why 用 trim_text 而不是 strip()：JS 那一步是 `text.trim()`——
    # `"\ufeff"` 在 JS 里判成"没有摘要"、`strip()` 判成有一条 BOM 摘要。
    trimmed = trim_text(text)
    # Why 用 trim 判空而不用 `if not text`：JS 的 `!text` 只管空串与 null，
    # `"   "` 是**真**——它要靠下一步的判空才被挡掉。两句都在。
    if trimmed == "":
        return None
    if utf16_length(trimmed) > PROMPT_SNIPPET_LIMIT:
        return slice_text(trimmed, 0, PROMPT_SNIPPET_LIMIT) + "…"
    return trimmed


def _is_positive_integer(value: object) -> bool:
    """它算不算 JS 眼里的"正整数"。

    Why 要单独一个判据：JS 的 `Number.isInteger(2.0)` 是**真**（JS 只有一种数字类型），
    而 Python 的 `isinstance(2.0, int)` 是**假**。JSON 里写 `2.0` 是合法的，
    直接按 Python 的类型判会把它挡在门外。
    Why 排掉 bool：`isinstance(True, int)` 在 Python 里是真。
    """
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return value > 0
    if isinstance(value, float):
        return value.is_integer() and value > 0
    return False


def resolve_file_node_data_identity(node: CanvasNode) -> dict[str, Any]:
    """文件节点从 `data` 里带出来的身份信息。

    只有 `type` 为 `"file"` 的节点才参与，其余类型一律空表。

    **七个字段的出现条件不一样**，这是最容易抹平的地方：

    | 字段 | 条件 |
    |---|---|
    | `name` | 非空白字符串（**只这一条不看 pluginId**） |
    | `pluginId` | 非空白字符串 |
    | `currentWorkflowId` / `currentWorkflowName` / `sourceTemplateId` / `sourceTemplateName` | **要有 pluginId**，且自身非空白 |
    | `comfyuiTemplateCopyOrdinal` | **要有 pluginId 且等于 `"comfyui"`**，且是正整数 |
    | `hasWorkflowContent` | **要有 pluginId**，且**严格等于 `true`** |

    缺席的字段是**键不出现**，不是值为 `null`。
    """
    if node.get("type") != "file":
        return {}
    data = node.get("data")
    if not isinstance(data, dict):
        data = {}

    def non_blank(key: str) -> str | None:
        # 这一族是**七处**"非空白字符串"判据——BOM-only 的值丢键、`strip()` 会留键。
        value = data.get(key)
        if isinstance(value, str) and trim_text(value) != "":
            return value
        return None

    out: dict[str, Any] = {}
    name = non_blank("name")
    if name is not None:
        out["name"] = name

    plugin_id = non_blank("pluginId")
    if plugin_id is None:
        return out
    out["pluginId"] = plugin_id
    for key in ("currentWorkflowId", "currentWorkflowName"):
        value = non_blank(key)
        if value is not None:
            out[key] = value
    if plugin_id == COMFYUI_PLUGIN_ID:
        ordinal = data.get("comfyuiTemplateCopyOrdinal")
        if _is_positive_integer(ordinal):
            out["comfyuiTemplateCopyOrdinal"] = int(ordinal)  # type: ignore[arg-type]
    for key in ("sourceTemplateId", "sourceTemplateName"):
        value = non_blank(key)
        if value is not None:
            out[key] = value
    # **严格等于** `True`：其余一切值（包括 `1`）都不带这个键。
    if data.get("hasWorkflowContent") is True:
        out["hasWorkflowContent"] = True
    return out


def read_comfyui_workflow_identity(data: Mapping[str, Any]) -> str | None:
    """这段 data 认的是**哪一个** ComfyUI 工作流。

    两个键**按序**试：`currentWorkflowId` 先、`sourceTemplateId` 兜底；第一个
    "是字符串、且 `trim()` 后非空"的值就是身份。两个都拿不出 ⇒ `None`。

    Why 认两个键：从模板派生出来的节点不一定有 `currentWorkflowId`，但一定带
    `sourceTemplateId`——副本计数（`assign_comfyui_copy_ordinal`）要在两种节点上都成立。

    Why 非字符串直接跳过而不是转成字符串：数字 `1` 与字符串 `"1"` 在这里**不等价**。
    """
    for key in ("currentWorkflowId", "sourceTemplateId"):
        value = data.get(key)
        if not isinstance(value, str):
            continue
        # 用 `trim_text` 而不是 `strip()`：**JS 的 `trim()` 多去一个 BOM（`U+FEFF`）**，
        # Python 的 `strip()` 不去（差集见 `src/canvas/value_semantics.py` 的 `trim_text` 说明）。
        # 方向别记反：是 `trim_text` 更宽，不是更窄。`"\uFEFF"`（转义文本）trim 成空 ⇒ 视为"没有身份"。
        identity = trim_text(value)
        if identity:
            return identity
    return None


def read_copy_ordinal(data: Mapping[str, Any]) -> int | None:
    """`data.comfyuiTemplateCopyOrdinal` 里的副本序号；不是正整数就当没有。

    判据是 **JS 眼里的正整数**，不是 Python 的 `isinstance(..., int)`——JSON 里写
    `2.0` 会被收下、按 Python 类型判会挡在门外（见 `_is_positive_integer` 的 Why）。
    """
    ordinal = data.get("comfyuiTemplateCopyOrdinal")
    if not _is_positive_integer(ordinal):
        return None
    return int(ordinal)  # type: ignore[arg-type]


def assign_comfyui_copy_ordinal(
    nodes: Sequence[CanvasNode],
    node_id: str,
    plugin_id: str,
    current_data: Mapping[str, Any],
    patch: Mapping[str, Any],
) -> dict[str, Any]:
    """给"同一工作流的第 N 份副本"编号——**补一份 patch**，不返回整个节点。

    三句早退、一句兜底，顺序是承重的：

    1. **只管 comfyui**，且只在这条 patch **动了工作流身份键**（`currentWorkflowId`）
       时才算。判的是**键在不在**，不是值真不真——带一个 `undefined` 也算"动过"；
    2. 合完之后**认不出身份** ⇒ 不算（连 `sourceTemplateId` 也没有）；
    3. **身份没变、而且这一格本来就有序号** ⇒ 原样透传。
       Why：反复把同一个 workflow 写回同一个节点（例如清绑定的反向操作）不该把
       序号一次次往上顶；
    4. 否则数一遍**别的**节点里同身份的最大序号，取 `+1`（自己跳过）。

    ⚠️ **它只补 `comfyuiTemplateCopyOrdinal` 这一个键**，其余原样透传；返回值可能是
    入参 `patch` 的**同一份内容**（早退那三支），调用方别拿身份判"变没变"。
    """
    if plugin_id != COMFYUI_PLUGIN_ID or "currentWorkflowId" not in patch:
        return dict(patch)
    # 先合出"补丁落地之后"的那份 data，后面两句都拿它算——身份是**改完**那一边的。
    next_data = {**current_data, **patch}
    workflow_identity = read_comfyui_workflow_identity(next_data)
    if not workflow_identity:
        return dict(patch)
    current_workflow_identity = read_comfyui_workflow_identity(current_data)
    if current_workflow_identity == workflow_identity and read_copy_ordinal(next_data):
        return dict(patch)

    highest_ordinal = 0
    for node in nodes:
        if node.get("id") == node_id:
            continue
        node_data = node.get("data")
        if not isinstance(node_data, Mapping):
            # `node.data` 为 `null`/缺失时当空表；非对象同理够不到
            # `pluginId === "comfyui"` 那一句。
            continue
        if node_data.get("pluginId") != COMFYUI_PLUGIN_ID:
            continue
        if read_comfyui_workflow_identity(node_data) != workflow_identity:
            continue
        # 没序号/序号非法都按 0 参与取最大。
        highest_ordinal = max(highest_ordinal, read_copy_ordinal(node_data) or 0)
    return {**patch, "comfyuiTemplateCopyOrdinal": highest_ordinal + 1}
