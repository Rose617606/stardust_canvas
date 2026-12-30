"""节点视图：列表摘要与单节点详情两种"看法"。

- **摘要**（`build_node_summary`）：给列表用，一屏要能看很多条，所以窄。
- **详情**（`compose_node_detail`）：给单个节点用，带内容与血缘，所以全；
  但详情里也有**刻意不给**的东西——资产 id、位置与尺寸。生成/编辑工具拿的是
  来源节点 id，规划时也不消费坐标与像素尺寸。**这是取舍，不是遗漏。**

两种视图的字段规则不一样，别混成一套：摘要的名称只有两级，详情的名称多一级
持久化名；摘要的 label 只对分组取，详情没有 label。

## 六个职能段

1. **声明域**：分组类型、data 键、元数据键、内容戳三因子与 LLM 投影白名单；
2. **路径与文件域**：工作区内的路径拼接与按字节原样读取文本；
3. **内容戳域**：文件内容变更的失效判据；
4. **摘要域**：列表用的窄视图；
5. **详情域**：单节点全视图（含记忆化与依赖注入面）；
6. **排序域**：分组子节点 id 的字节序排序键。
"""

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

from .constants import NODE_DETAIL_CHILD_IDS_LIMIT
from .models import CanvasNode
from .value_semantics import trim_text
from .protocol import (
    resolve_asset_id_from_node,
    resolve_canvas_node_data_path,
    resolve_file_node_data_identity,
    snippet,
    to_edge_summary,
)

# ═══════════════════════════════════════════════════════════════════
# ① 声明域：分组类型、data 键、元数据键、内容戳与 LLM 投影白名单
# ═══════════════════════════════════════════════════════════════════

# 画布里"分组"节点的类型值。
_GROUP_TYPE = "group"

# 分组节点 data 里的标签键。
_LABEL_DATA_KEY = "label"

# 资产 metadata 里的两枚提示词键：prompt 优先、description 兜底。
_PROMPT_METADATA_KEY = "prompt"
_DESCRIPTION_METADATA_KEY = "description"

# 摘要里除 name 之外、从文件身份解析结果直接铺开的字段。
# 顺序就是展开顺序（`name` 不在此列：它走"资产优先"那一级）。
_IDENTITY_PASSTHROUGH_KEYS: tuple[str, ...] = (
    "pluginId",
    "currentWorkflowId",
    "currentWorkflowName",
    "comfyuiTemplateCopyOrdinal",
    "sourceTemplateId",
    "sourceTemplateName",
    "hasWorkflowContent",
)

# 内容戳的三种类型判据：哪些节点需要戳、哪些媒体类型给 filePath、
# 以及读不到内容时缓存键用的字面量（与"不需要戳"的空串区分开）。
_CONTENT_STAMPED_TYPES = ("text", "table")
_FILE_PATH_TYPES = ("image", "video", "audio")
_CONTENT_STAMP_MISSING = "missing"

# 文本读取用的编码。
_TEXT_CONTENT_ENCODING = "utf-8"

# 给 agent 的资产元数据白名单——只放这几项，其余（云端任务号、退款状态等）不出去。
LLM_METADATA_KEYS: tuple[str, ...] = (
    "model",
    "model_id",
    "description",
    "voice_id",
    "width",
    "height",
    "duration_ms",
    "fps",
    "reference_images",
    "reference_audios",
    "reference_videos",
    "error_message",
)

# ═══════════════════════════════════════════════════════════════════
# ② 路径与文件域：工作区内的路径拼接与按字节原样读取
# ═══════════════════════════════════════════════════════════════════


def join_workspace_path(base_dir: Path, relative_path: str) -> Path:
    """工作区内的路径拼接：把相对路径接到工作区根上，**不从根上逃出去**。

    与 `Path(base) / rel` 有两处实质差别，而差别直接决定"读哪个文件"：

    | 相对路径 | 本函数 | `Path(base) / rel` |
    |---|---|---|
    | `"/a.md"` | `<base>/a.md`（**仍拼进工作区**） | 盘根 `/a.md`（顶掉左边） |
    | `"C:/a.md"` | `<base>/C:/a.md` | 换到 `C:` 盘 |
    | `"//a.md"` | `<base>/a.md` | UNC 路径 |

    第一行对应的就是 `vault.json` 里一条 `path` 写成 `/xxx` 的资产行——本函数读得到
    工作区里那个文件，`Path` 拼接读不到（实测差别：少命中一条、详情少 `textContent`
    两键）。

    Why 用**字符串拼接再交给 `Path`**、而不是 `rel.lstrip("/")`：`lstrip` 只挡住第一行，
    盘符那一行照旧会被换盘；两行在这里都只是"接起来"。

    ⚠️ **一处记录过的小差异**：`.` / `..` 段由操作系统就地归一，这里保留原样交给
    系统去解。打开的是同一个文件，所以读取与取状态的结果一致；失配只在把路径当
    字符串比的时候（本仓库没有那样的消费方）。
    """
    base_text = str(base_dir).replace("\\", "/").rstrip("/")
    relative_text = relative_path.replace("\\", "/")
    return Path(f"{base_text}/{relative_text}")


def read_text_file(path: Path) -> str:
    """按 utf-8 把文件字节**原样**解成文本（不做换行归一）。

    Why 不能写 `Path.read_text()`：那是 `io.open(newline=None)`，**通用换行**会把
    `\\r\\n` 与裸 `\\r` 都翻成 `\\n`。这里要的是"文件里什么字节、字符串里什么字符"
    （BOM 也照留）。影响面落在**哈希**上：`textContentHash` 跟着正文变，同一个 CRLF
    的 `.md` 两边会算出差值；而 Windows 编辑器存出来的 `.md` 就是 CRLF，这条输入很普通。

    Why `errors="replace"`：非法 UTF-8 是替换成 U+FFFD、不抛——三个调用点的 `except`
    都只接 `OSError`，严格解码会让一个二进制文件混进文本节点时把整次读详情/搜索
    变成 500。
    """
    raw = path.read_bytes()
    return raw.decode(_TEXT_CONTENT_ENCODING, errors="replace")


# ═══════════════════════════════════════════════════════════════════
# ③ 内容戳域：文件内容变更的失效判据
# ═══════════════════════════════════════════════════════════════════


def resolve_content_stamp(
    node: CanvasNode, asset: Mapping[str, Any] | None, base_dir: Path | None
) -> str:
    """文件内容的"内容戳"：`<mtime_ns>:<size>`；读不到时是字面量 `"missing"`。

    Why 它进缓存键：文本与表格的**内容在文件里**，节点上只有一个路径。只按节点 id
    缓存，用户改完文件再问，拿到的还是旧内容。戳一变键就变，自然不命中。

    Why 读不到时给 `"missing"` 而不是空串：空串表示"**不需要**戳"（非 text/table
    的节点）。两者混成一个，"文件刚被删掉"这件事就不会触发失效。

    判据按三因子显式分层：类型集 → 路径有效性与根目录 → 文件状态。
    """
    node_type = node.get("type")
    if node_type not in _CONTENT_STAMPED_TYPES:
        return ""

    if node_type == "text":
        asset_path = asset.get("path") if isinstance(asset, Mapping) else None
    else:  # table：路径在节点 data 上
        data = node.get("data")
        asset_path = data.get("tablePath") if isinstance(data, dict) else None

    # JS 真值判断：空串与缺失都算"没有路径"。
    if not isinstance(asset_path, str) or asset_path == "":
        return ""
    if base_dir is None:
        # 路径拼接在 base 缺失时抛 TypeError，被同一个 catch 吞成 "missing"。
        return _CONTENT_STAMP_MISSING

    try:
        info = join_workspace_path(Path(base_dir), asset_path).stat()
    except OSError:
        return _CONTENT_STAMP_MISSING
    return f"{info.st_mtime_ns}:{info.st_size}"


# ═══════════════════════════════════════════════════════════════════
# ④ 摘要域：列表用的窄视图
# ═══════════════════════════════════════════════════════════════════


def build_node_summary(
    node: CanvasNode, asset_by_id: Mapping[str, Mapping[str, Any]]
) -> dict[str, Any]:
    """一个节点的摘要：`id`、`type`、可选 `name` 与身份字段，以及可选的
    `label` / `promptSnippet`。

    **三个容易写错的点：**

    1. **`name` 只有两级**：资产名优先，文件身份名兜底。详情那一侧是三级
       （还多一个持久化名）——两边别混成一套。资产名为空串时**照收空串**，
       不退到第二级。
    2. **`label` 存的是原始值**。只有原始值是非空字符串（去空白后）才取，
       赋值用原值——**判据用 trim、赋值用原值**。混成一套会悄悄改掉用户写的标题。
       而且只对分组类型取。
    3. **缺席是键不出现**。序列化时会丢掉"没有值"的键；Python 的 `None` 同时
       可能代表缺失或显式 null，不能直接写出去。所以这里逐个判空再放。
    """

    def _asset_row() -> Mapping[str, Any] | None:
        asset_id = resolve_asset_id_from_node(node)
        # JS 真值判断：asset id 为空串时不去查资产表。
        if not asset_id:
            return None
        row = asset_by_id.get(asset_id)
        return row if isinstance(row, Mapping) else None

    def _add_group_label(out: dict[str, Any]) -> None:
        if node.get("type") != _GROUP_TYPE:
            return
        data = node.get("data")
        raw_label = data.get(_LABEL_DATA_KEY) if isinstance(data, dict) else None
        # 按去空白后的长度判：BOM-only 标签当没有，键不出现。
        if isinstance(raw_label, str) and trim_text(raw_label) != "":
            out["label"] = raw_label

    def _prompt_snippet(asset: Mapping[str, Any] | None) -> str | None:
        metadata = asset.get("metadata") if asset is not None else None
        if not isinstance(metadata, Mapping):
            return None
        picked = snippet(metadata.get(_PROMPT_METADATA_KEY))
        if picked is None:
            picked = snippet(metadata.get(_DESCRIPTION_METADATA_KEY))
        return picked

    asset = _asset_row()
    identity = resolve_file_node_data_identity(node)

    out: dict[str, Any] = {}
    # id / type 两键无条件写；没有值的那一档在序列化阶段丢掉键——
    # 写出去可能是只有 type 的对象，而不是带 null id 的对象。
    # 按"键在不在"判：Python 的 `None` 同时兼着缺失与显式 null，
    # 而这两者在这条判据上是**相反**的（缺失丢键、null 留键）。
    for key in ("id", "type"):
        if key in node:
            out[key] = node[key]

    asset_name = asset.get("name") if asset is not None else None
    name = asset_name if asset_name is not None else identity.get("name")
    if name is not None:
        out["name"] = name

    for key in _IDENTITY_PASSTHROUGH_KEYS:
        value = identity.get(key)
        if value is not None:
            out[key] = value

    _add_group_label(out)

    prompt_snippet = _prompt_snippet(asset)
    if prompt_snippet is not None:
        out["promptSnippet"] = prompt_snippet

    return out


# ═══════════════════════════════════════════════════════════════════
# ⑤ 详情域：单节点全视图（含记忆化与依赖注入面）
# ═══════════════════════════════════════════════════════════════════


@dataclass
class NodeDetailMemo:
    """详情的记忆化。

    Why 普通 dict 就够、不必自己实现 LRU：映射对**已存在的键不改插入序**，`dict`
    同样如此——所以 `next(iter(...))` 取到的正是"最先插入的那个"。**它是 FIFO，
    不是 LRU**：命中不会把键挪到最新，所以热键也可能被淘汰。
    """

    generation: int
    max_entries: int
    memo: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass
class NodeDetailDeps:
    """详情函数的依赖包（注入面）。

    Why 做成注入包而不是直接读全局：**资产行的来路是 vault**（SQLite 的 `assets`
    表），而 vault 还没落地。这一层的要求本来就只有"按 asset id 取资产行"——
    按它做成"可注入、默认空"即可：**资产行缺席时照样产出详情，只是少几个字段**
    （后面全程可选链）。这与目标行为一致，也把 vault 留到它自己的边界。
    """

    base_dir: Path | None = None
    asset_by_id: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    # 组成员索引。缺席时按 `canvas_nodes` 现场筛出子节点。
    group_child_ids_by_parent: Mapping[str, Sequence[str]] = field(default_factory=dict)
    canvas_nodes: Sequence[CanvasNode] = field(default_factory=tuple)
    memo: NodeDetailMemo | None = None

    def get_asset(self, asset_id: str) -> Mapping[str, Any] | None:
        return self.asset_by_id.get(asset_id)


def pick_llm_metadata(metadata: Any) -> dict[str, Any] | None:
    """从资产元数据里挑出给 agent 的那几项；一项都没有就是 `None`（整个字段不出现）。

    Why 是白名单而不是黑名单：元数据里有云端任务号、退款状态那类东西，**漏一个就是
    泄露**。白名单的失败方向是"少给"，黑名单的失败方向是"多给"。

    Why `null` 也跳过（不只跳过缺失）：两者在投影里同样不该出现。
    """
    if not isinstance(metadata, Mapping):
        return None
    picked = {
        key: metadata[key]
        for key in LLM_METADATA_KEYS
        if key in metadata and metadata[key] is not None
    }
    return picked if picked else None


def _group_child_ids(node: CanvasNode, deps: NodeDetailDeps) -> list[Any]:
    """分组的子节点 id。

    有兜底：索引里没有就现场按 parentId 等于节点 id 从画布节点里筛，**并且排序**。
    排序不能省——索引那条路是插入序，兜底那条路是字典序，两者不一致时同一个分组
    会给出两种顺序。

    取 id 时**不看类型**：缺 `id` 的节点留下缺失值，出网是 `null`。
    所以出口的类型是 `str | None`，不是 `str`。
    """
    node_id = node.get("id")
    if node_id is not None:
        indexed = deps.group_child_ids_by_parent.get(node_id)
        if indexed is not None:
            return list(indexed)

    children = [
        child for child in deps.canvas_nodes if child.get("parentId") == node_id
    ]
    ordered = sorted(children, key=js_sort_key_for_node_id)
    return [child["id"] if "id" in child else None for child in ordered]


def compose_node_detail(
    node: CanvasNode,
    *,
    incoming: Sequence[dict[str, Any]],
    outgoing: Sequence[dict[str, Any]],
    deps: NodeDetailDeps,
) -> dict[str, Any]:
    """一个节点的详情。

    **要点**（每条在测试里各有一例）：

    1. 资产 id / 位置 / 尺寸**刻意不给**：生成/编辑工具拿的是来源节点 id，
       规划时也不消费位置与像素尺寸。**这是刻意取舍，不是遗漏。**
    2. `name` 是**三级**兜底（资产名 → 文件身份名 → 持久化名），比摘要多一级。
    3. 内容戳 + 记忆化：键是 `世代:节点id:内容戳`；满了丢**最先插入**的那个
       （FIFO，不是 LRU）。
    4. `incomingEdges` / `outgoingEdges` **为空时键不出现**，不是空数组。
    5. 按类型分出：媒体给 `filePath`；文本给 `textContent` + sha256；
       分组给 `childIds`（超上限时另给 `childIdsTotal`）。
    6. 表格要给 `tableContent`——**本轮未实现**，理由见函数尾注。
    """
    node_type = node.get("type")
    asset_id = resolve_asset_id_from_node(node)
    needs_stamp = node_type in _CONTENT_STAMPED_TYPES

    # ① 内容戳先于缓存查找：键里必须带文件状态，顺序反了改完文件不会失效。
    asset: Mapping[str, Any] | None = None
    content_stamp = ""
    if needs_stamp:
        asset = deps.get_asset(asset_id) if asset_id else None
        content_stamp = resolve_content_stamp(node, asset, deps.base_dir)

    memo = deps.memo
    memo_key = (
        f"{memo.generation}:{node.get('id')}:{content_stamp}" if memo is not None else None
    )
    if memo is not None and memo_key is not None:
        cached = memo.memo.get(memo_key)
        if cached is not None:
            # 回副本：JS 那边调用方拿到就立刻序列化、改不到；这里把可变 dict
            # 交出去，下一个调用方一改就污染缓存。防御性差异，观测不到，已注明。
            return dict(cached)

    # ② 不需要戳的类型在缓存之后再取资产行（命中就不必取）。
    if not needs_stamp:
        asset = deps.get_asset(asset_id) if asset_id else None

    persisted_path = resolve_canvas_node_data_path(node)
    identity = resolve_file_node_data_identity(node)

    def _persisted_name() -> str | None:
        data = node.get("data")
        raw_name = data.get("name") if isinstance(data, dict) else None
        # 判空与取值都按 trim 后的值——只改一处会把"判空"与"取值"撕裂。
        trimmed = trim_text(raw_name) if isinstance(raw_name, str) else ""
        if trimmed:
            return trimmed
        if persisted_path:
            return persisted_path.rsplit("/", 1)[-1]
        return None

    persisted_name = _persisted_name()

    detail: dict[str, Any] = {}

    # ③ 基字段：id / type（缺失在序列化时丢键）、名称三级兜底、身份透传。
    for key in ("id", "type"):
        if key in node:
            detail[key] = node[key]
    asset_name = asset.get("name") if asset is not None else None
    if asset_name is not None:
        name = asset_name
    else:
        name = identity.get("name") or persisted_name
    if name is not None:
        detail["name"] = name
    for key in _IDENTITY_PASSTHROUGH_KEYS:
        value = identity.get(key)
        if value is not None:
            detail[key] = value

    # ④ LLM 元数据投影：prompt 是**无条件写键**——没有值时丢键、显式 null 留键。
    # 按"键在不在"判而不是按"值是不是 None"判：`None` 同时顶着缺失与 null 两个角色，
    # 而这两者在这里是**相反**的结果（`vault.json` 里手写 `"prompt": null` 的资产行，
    # 目标行为回的是 `"prompt": null`，不是没有这个键）。
    metadata = asset.get("metadata") if asset is not None else None
    if isinstance(metadata, Mapping) and _PROMPT_METADATA_KEY in metadata:
        detail["prompt"] = metadata[_PROMPT_METADATA_KEY]
    picked = pick_llm_metadata(metadata)
    if picked is not None:
        detail["metadata"] = picked

    # ⑤ 引用边：为空时键不出现。
    if incoming:
        detail["incomingEdges"] = [to_edge_summary(edge) for edge in incoming]
    if outgoing:
        detail["outgoingEdges"] = [to_edge_summary(edge) for edge in outgoing]

    # ⑥ 资产字段：媒体给 filePath（资产路径优先，节点自称路径兜底）。
    if node_type in _FILE_PATH_TYPES:
        asset_path = asset.get("path") if asset is not None else None
        file_path = asset_path if asset_path is not None else persisted_path
        if file_path is not None:
            detail["filePath"] = file_path

    # ⑦ 文本内容与哈希：读不到文件时静默少两样（读错误的 catch 是空的）。
    if node_type == "text" and asset is not None:
        text_asset_path = asset.get("path")
        if isinstance(text_asset_path, str) and deps.base_dir is not None:
            try:
                text = read_text_file(
                    join_workspace_path(Path(deps.base_dir), text_asset_path)
                )
            except OSError:
                pass
            else:
                detail["textContent"] = text
                # 哈希算的是**原样的字符**：`\r\n` 一旦被通用换行吃掉，值就跟着变。
                detail["textContentHash"] = hashlib.sha256(
                    text.encode(_TEXT_CONTENT_ENCODING)
                ).hexdigest()

    # ⑧ 组成员：超上限时截断并补总数。
    if node_type == "group":
        child_ids = _group_child_ids(node, deps)
        if len(child_ids) > NODE_DETAIL_CHILD_IDS_LIMIT:
            detail["childIds"] = child_ids[:NODE_DETAIL_CHILD_IDS_LIMIT]
            detail["childIdsTotal"] = len(child_ids)
        else:
            detail["childIds"] = child_ids

    # **未实现：表格的 `tableContent`。** 目标行为要走两个独立的表格解析函数，
    # 那是真解析器。**硬写半吊子比缺省更坏**——它会以"看起来对"的形状混进 agent
    # 的输入。因此这里明确不实现，也不返回半吊子结构。

    # ⑨ 记忆化落盘：满了丢最先插入的键（FIFO）；存副本、回副本，调用方摸不到缓存。
    if memo is not None and memo_key is not None:
        if len(memo.memo) >= memo.max_entries:
            oldest_key = next(iter(memo.memo), None)
            if oldest_key is not None:
                del memo.memo[oldest_key]
        memo.memo[memo_key] = dict(detail)

    return detail


# ═══════════════════════════════════════════════════════════════════
# ⑥ 排序域：分组子节点 id 的字节序排序键
# ═══════════════════════════════════════════════════════════════════


def _js_string_of(value: Any) -> str:
    """`String(x)`——排序默认比较器的第一步。

    ⚠️ 只覆盖本仓库 id 会出现的档：字符串、`None`（`null`）、布尔、整数与常规浮点。
    对象的 `"[object Object]"` 与数组的 `","` 拼接按本模块的字符串化规则写；`1e21` 以上走指数、
    这里的 `repr` 恰好也是 `1e+21`（更细的边界不在本模块的输入面上）。
    """
    if isinstance(value, str):
        return value
    if isinstance(value, Mapping):
        return "[object Object]"
    if isinstance(value, (list, tuple)):
        return ",".join(_js_string_of(item) for item in value)
    if value is None:
        return "null"
    # bool 在 int 前面判：`True` 也是 `int`。
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value.is_integer() and abs(value) < 1e21:
            return str(int(value))
        return repr(value)
    return str(value)


def js_sort_key_for_node_id(node: CanvasNode) -> bytes:
    """子节点 id 的排序键：按 **UTF-16 码元序**。

    Why 要单独算键、不能直接 `sorted(ids)`：默认排序按字符串的**码元**比，
    Python 直接比字符串是**码点**序——两者在星平面字符上**恰好相反**
    （`"😀"` 的代理对首元 `0xD83D` < `0xFFFF`，码点却 `0x1F600 > 0xFFFF`，
    真跑：`c-😀` 排在 `c-￿` **前面**、Python 排在后面）。
    编成 `utf-16-be` 再比字节，字节序即码元序（用 `le` 会在大端里翻掉高低字节）。

    Why 缺 `id` 的节点按 `"undefined"` 排、而不是当作空串：排序时把缺失当成字符串
    `"undefined"` 再比。它出网时序列化成 `null`（**排序键与出网值不是同一个东西**：
    显式 `"id": null` 的排序键是 `"null"`，两者在位次上真的不同）。
    """
    if "id" not in node:
        sort_text = "undefined"
    else:
        sort_text = _js_string_of(node["id"])
    return sort_text.encode("utf-16-be")
