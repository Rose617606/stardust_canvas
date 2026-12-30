r"""36 件工具的 **inputSchema** 都集中在这一份文件里。

工具级的说明文字另由 `mcp_server.descriptions` 维护；这里放的是每个参数的
契约形状，加上属性级描述。下面几条规则由本仓的 schema 测试盯着：

1. 属性叫什么、按什么顺序排列：以本仓 schema 测试为准。
2. 参数描述：跟着本仓的实际行为走。
3. 必填与可选的表达："可选"参数只出现在 `properties` 中，不会进 `required`；
   `required` 这个键只在确实有必填项时才出现——九件工具里有五件根本没有 `required` 键；
   `.min/.max` 分别写成 `minimum` / `maximum`；数组和字符串的长度边界写成
   `minItems` / `maxItems` / `minLength` / `maxLength`；
   枚举的参数写成 `{"type": "string", "enum": [...]}`；
   可为 null 的字符串写成 `{"type": ["string", "null"]}`
   （`groupId` 就属于这种，位于输出面）。

## 本次不提供输出 schema

每个工具本来还可以配一张 `outputSchema`，这次一律不发。
两条理由：

- 它牵连到几张本次没有逐字段核实过的内部结构——`LlmAssetMetadataSchema`、
  `EdgeSummarySchema`，以及 `NodeDetailOutputSchema` 里的 `metadata` 分支。
  靠猜测拼出来的输出校验契约对客户端是误导，还不如没有；
- 验收只看 name、description、参数名、必填与默认值这五项，
  它们全部落在 `inputSchema` 上。

返回结果不受影响：工具照旧给出 `structuredContent`
（具体形状由 `registry.py` 决定），只是不附带 schema 声明。
将来补输出面时，把结论记在这一节。
"""

from __future__ import annotations

from typing import Any, Final

from mcp_server.markdown_text import (
    GREP_HARD_MAX_MATCHES,
    READ_TEXT_DEFAULT_LIMIT,
    READ_TEXT_MAX_LIMIT,
)

# ── 几张共享词表（各条注释给出用法）─────────────────────────

# 画布节点类型：`Object.values(CanvasNodeType)`。
CANVAS_NODE_TYPES: Final[tuple[str, ...]] = (
    "image",
    "video",
    "audio",
    "text",
    "file",
    "placeholder",
    "table",
    "group",
    "sticker",
)


CANVAS_WRITE_KINDS: Final[tuple[str, ...]] = ("text", "table", "media")
# 文本写入模式（两处同名同值）。
TEXT_WRITE_MODES: Final[tuple[str, ...]] = ("replace", "append", "prepend")

TABLE_ROW_HEIGHTS: Final[tuple[str, ...]] = ("low", "medium", "tall", "extraTall")

TABLE_FIELD_TYPES: Final[tuple[str, ...]] = ("text", "number", "attachment")

TABLE_FILTER_OPS: Final[tuple[str, ...]] = (
    "equals",
    "notEquals",
    "contains",
    "notContains",
    "gt",
    "gte",
    "lt",
    "lte",
    "empty",
    "notEmpty",
)

TABLE_ATTACHMENT_KINDS: Final[tuple[str, ...]] = ("image", "video", "audio", "text")


LIST_NODES_MAX_LIMIT: Final = 500

GET_NODE_MAX_IDS: Final = 50

GREP_CONTEXT_MAX: Final = 50

APPLY_EDITS_MIN_EDITS: Final = 1
APPLY_EDITS_MAX_EDITS: Final = 100
# 分组与标签边界。
GROUP_MIN_NODE_IDS: Final = 2
GROUP_LABEL_MAX_CHARS: Final = 40

WRITE_ITEMS_BATCH_MAX: Final = 20

TABLE_COLUMN_MIN_WIDTH: Final = 40
TABLE_COLUMN_MAX_WIDTH: Final = 2000


def _object(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    """构造一张 JSON Schema 对象；`required` 键仅在至少有一项必填时才落（规则见模块 docstring 第 3 条）。"""
    schema: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        schema["required"] = list(required)
    return schema


def _string_array(*, max_items: int | None = None, min_items: int | None = None) -> dict[str, Any]:
    items: dict[str, Any] = {"type": "string"}
    schema: dict[str, Any] = {"type": "array", "items": items}
    if min_items is not None:
        schema["minItems"] = min_items
    if max_items is not None:
        schema["maxItems"] = max_items
    return schema


def _integer(*, minimum: int | None = None, maximum: int | None = None) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": "integer"}
    if minimum is not None:
        schema["minimum"] = minimum
    if maximum is not None:
        schema["maximum"] = maximum
    return schema


def _with(schema: dict[str, Any], description: str) -> dict[str, Any]:
    """就地给一张属性 schema 补上描述（不重排键序：`type` 在前、`description` 殿后）。"""
    schema["description"] = description
    return schema


def _number(*, minimum: float | None = None, maximum: float | None = None) -> dict[str, Any]:
    """生成一张 JSON Schema `number`（覆盖浮点与整数两族写法）。"""
    schema: dict[str, Any] = {"type": "number"}
    if minimum is not None:
        schema["minimum"] = minimum
    if maximum is not None:
        schema["maximum"] = maximum
    return schema


def _any_of(*branches: dict[str, Any]) -> dict[str, Any]:
    """联合类型的落法：各分支原样收进 `anyOf` 数组。"""
    return {"anyOf": list(branches)}


def _enum(values: tuple[str, ...]) -> dict[str, Any]:
    """枚举落成 `{"type": "string", "enum": [...]}`，值的排列按传入次序。"""
    return {"type": "string", "enum": list(values)}


def _scalar_parameter() -> dict[str, Any]:
    """`scalarParameterSchema` 的四种形态：串（≤2e4 字符）/ 数 / 布尔 / null。"""
    return _any_of(
        {"type": "string", "maxLength": RUN_SCALAR_MAX_CHARS},
        {"type": "number"},
        {"type": "boolean"},
        {"type": "null"},
    )


def _boolish() -> dict[str, Any]:
    """`BoolishSchema`：既接受布尔值，也接受字面量 `"true"`、`"false"`。"""
    return _any_of({"type": "boolean"}, _enum(("true", "false")))


def _default(schema: dict[str, Any], value: Any) -> dict[str, Any]:
    """就地补 `default` 键；按键序它落在末尾那条描述之前。"""
    schema["default"] = value
    return schema


# ── 表格那四张小 schema─────────────────────────

TABLE_ATTACHMENT_SCHEMA: Final = _object(
    {
        "assetId": {"type": "string"},
        "name": {"type": "string"},
        "kind": {"type": "string", "enum": list(TABLE_ATTACHMENT_KINDS)},
    },
    ["assetId", "name", "kind"],
)

# `TableCellInputSchema`：字符串 / 数字 / 附件数组 / null。
# zod 的 `z.union` 在 `strictUnions: true` 下出 `anyOf`。
TABLE_CELL_SCHEMA: Final = {
    "anyOf": [
        {"type": "string"},
        {"type": "number"},
        {"type": "array", "items": TABLE_ATTACHMENT_SCHEMA},
        {"type": "null"},
    ]
}

TABLE_COLUMN_SCHEMA: Final = _object(
    {
        # `title` **没有描述**（本仓有意不补 `.describe()`）——
        # 别"顺手补一句"，那会让对应哨兵的两张表对不上。
        "title": {"type": "string", "minLength": 1},
        "type": _with(
            {"type": "string", "enum": list(TABLE_FIELD_TYPES)},
            "该列的值类型：text | number | attachment（省略时按 \"text\" 处理）。",
        ),
        "visible": {"type": "boolean"},
        "width": _integer(minimum=TABLE_COLUMN_MIN_WIDTH, maximum=TABLE_COLUMN_MAX_WIDTH),
    },
    ["title"],
)

TABLE_ROW_SCHEMA: Final = _object(
    {
        "cells": _with(
            {"type": "array", "items": TABLE_CELL_SCHEMA},
            "每个单元格按位置与 `columns` 对齐。普通列接受字符串、"
            "数字或 null；附件列接受由 {assetId,name,kind}"
            " 对象组成的数组。行尾为 null 的单元格可以省略。",
        )
    },
    ["cells"],
)

TABLE_FILTER_SCHEMA: Final = _object(
    {
        "match": {"type": "string", "enum": ["all", "any"]},
        "conditions": {
            "type": "array",
            "items": _object(
                {
                    "columnIndex": _integer(minimum=0),
                    "op": {"type": "string", "enum": list(TABLE_FILTER_OPS)},
                    "value": {"anyOf": [{"type": "string"}, {"type": "number"}]},
                },
                ["columnIndex", "op"],
            ),
        },
    },
    ["match", "conditions"],
)

# ── `canvas_write_node` 的入参──────────────────

# `CanvasWriteItemInputSchema`：批量模式每一项的形状。
# 与单写那组字段的**差别只有两处描述**（`assetPath` 少了"不要传网页 URL"那一句，
# `mode` 的收尾是 "omit for create"）——两处描述保持独立，别合并成一份。
WRITE_ITEM_SCHEMA: Final = _object(
    {
        "kind": _with(
            {"type": "string", "enum": list(CANVAS_WRITE_KINDS)},
            "本次写入要创建或更新的节点类型：text | table | media。",
        ),
        "content": _with(
            {"type": "string"}, "[text] Markdown 正文。只要 kind=text 就必填。"
        ),
        "nodeId": _with(
            {"type": "string"},
            "[text/table] 要打补丁或替换的目标节点；省略则新建一个节点。",
        ),
        "name": _with(
            {"type": "string"},
            "[text create] 期望的文件名，不含扩展名；"
            "若未提供或为空白，文件保存为 untitled.md。",
        ),
        "title": _with({"type": "string"}, "[table] 可选标题，仅供预览时显示。"),
        "columns": _with(
            {"type": "array", "items": TABLE_COLUMN_SCHEMA}, "[table] 列定义。"
        ),
        "rows": _with({"type": "array", "items": TABLE_ROW_SCHEMA}, "[table] 行数据。"),
        "filter": _with(TABLE_FILTER_SCHEMA, "[table] 表格的可选筛选条件。"),
        "rowHeight": _with(
            {"type": "string", "enum": list(TABLE_ROW_HEIGHTS)},
            "[table] 控制行高的预设。",
        ),
        "assetPath": _with(
            {"type": "string"},
            "[media] 可以是工作区相对路径指向的已跟踪媒体文件，"
            "也可以是指向媒体本身的 http(s) URL；使用 URL 时，"
            "会先把内容导入本工作区再生成卡片。kind=media 时必填。",
        ),
        "sourceNodeId": _with(
            {"type": "string"}, "[create/media] 作为来源记下一条派生边的节点 id。"
        ),
        "sourceNodeIds": _with(
            _string_array(), "[create] 本次创建所派生的来源节点 id 列表。"
        ),
        "mode": _with(
            {"type": "string", "enum": list(TEXT_WRITE_MODES)},
            "[text patch only] 取值之一：replace | append | prepend。"
            "只能与 `nodeId` 同时使用；创建节点时不要传。只给模式而不给 nodeId 会被拒绝。",
        ),
        "expectedContentHash": _with(
            {"type": "string"},
            "[text patch only] 比较并交换（CAS）用的令牌："
            "你最近一次读取时该节点的内容哈希——`contentHash`（来自 canvas_grep_text / "
            "canvas_read_text）或 `textContentHash`（来自 canvas_get_node）。"
            "若在读取之后文档已发生变动，这次补丁会被拒绝（409），且不会写入任何内容。",
        ),
        "allowDuplicate": _with(
            {"type": "boolean"}, "[media] 即使同一文件已有对应卡片，也额外再建一张卡片。默认关闭。"
        ),
    },
    ["kind"],
)

# ── 类 1 那九个工具的 inputSchema ─────────────────────────────

LIST_NODES_INPUT: Final = _object(
    {
        "type": _with(
            {"type": "string", "enum": list(CANVAS_NODE_TYPES)},
            "仅限某一种画布节点类型的结果",
        ),
        "limit": _with(
            _integer(minimum=1, maximum=LIST_NODES_MAX_LIMIT),
            "返回摘要条数的上限（默认 50，最多 500）。响应里的"
            " count 字段是筛选后的节点总数，不是这一页的条数。",
        ),
        "offset": _with(
            _integer(minimum=0),
            "开头要跳过的摘要条数（默认 0）。配合"
            " limit 使用，可以按页遍历大画布。",
        ),
    }
)

GET_NODE_INPUT: Final = _object(
    {
        "nodeId": _with({"type": "string"}, "单个画布节点 ID"),
        "nodeIds": _with(
            _string_array(max_items=GET_NODE_MAX_IDS),
            f"一次传入多个画布节点 ID（需要不止一个时优先用这种写法，最多 {GET_NODE_MAX_IDS} 个）",
        ),
    }
)

GREP_TEXT_INPUT: Final = _object(
    {
        "nodeId": _with({"type": "string", "minLength": 1}, "要操作的画布文本节点 id"),
        "query": _with(
            {"type": "string", "minLength": 1},
            "默认按普通子串匹配；设置 regex=true "
            "则把查询当作 Python 正则表达式处理。"
            "匹配默认忽略大小写，除非查询里含有大写 ASCII 字母。",
        ),
        "regex": _with({"type": "boolean"}, "把查询当作正则表达式来解释"),
        "contextBefore": _with(
            _integer(minimum=0, maximum=GREP_CONTEXT_MAX),
            "每个匹配之前额外显示的上文行数（默认 2，最多 50）。",
        ),
        "contextAfter": _with(
            _integer(minimum=0, maximum=GREP_CONTEXT_MAX),
            "每个匹配之后额外显示的下文行数（默认 2，最多 50）。",
        ),
        "maxMatches": _with(
            _integer(minimum=1, maximum=GREP_HARD_MAX_MATCHES),
            "返回匹配条数的上限（默认 20，最多 100）。当实际匹配更多时，会置 "
            "truncated=true，而 totalMatches 仍给出完整总数。",
        ),
    },
    ["nodeId", "query"],
)

READ_TEXT_INPUT: Final = _object(
    {
        "nodeId": _with({"type": "string", "minLength": 1}, "要读取的文本节点 id"),
        "offsetLine": _with(
            _integer(minimum=1),
            "读取窗口的起始行，从 1 开始计数（默认 "
            "1）。超出范围的值会被收拢到文档的行范围内。",
        ),
        "limitLines": _with(
            _integer(minimum=1, maximum=READ_TEXT_MAX_LIMIT),
            f"要返回的行数（默认 {READ_TEXT_DEFAULT_LIMIT}，最多 {READ_TEXT_MAX_LIMIT}）。"
            "返回窗口还要受 24000 字符的限制；一旦触发该限制，会置 truncated=true。",
        ),
    },
    ["nodeId"],
)

APPLY_TEXT_EDITS_INPUT: Final = _object(
    {
        "requestId": _with(
            {"type": "string", "minLength": 1},
            "document_edit_request 发出的那个 request_id，须逐字一致。在 "
            "<document_edit_task> 轮次中必填；自由形式的聊天编辑可以不传（服务器会自行创建一个）。",
        ),
        "editSessionId": _with(
            {"type": "string"},
            "document_edit_request 发出的那个 edit_session_id，须逐字一致；自由形式的编辑无需传入。",
        ),
        "nodeId": _with({"type": "string", "minLength": 1}, "要编辑的画布文本节点 id"),
        "expectedContentHash": _with(
            {"type": "string", "minLength": 1},
            "最近一次 canvas_get_node 读取得到的 textContentHash",
        ),
        # `edits` **没有描述**（本仓有意留空 `.describe()`），
        # 描述长在它内部那几个字段上。
        "edits": {
            "type": "array",
            "minItems": APPLY_EDITS_MIN_EDITS,
            "maxItems": APPLY_EDITS_MAX_EDITS,
            "items": _object(
                {
                    "annotationId": _with(
                        {"type": "string", "minLength": 1},
                        "<document_edit_task> 载荷里携带的"
                        " annotation id；自由形式的编辑不要传。",
                    ),
                    "targetIndex": _integer(minimum=0),
                    "exact": {"type": "string", "minLength": 1},
                    "prefix": {"type": "string"},
                    "suffix": {"type": "string"},
                    "occurrence": _with(
                        _integer(minimum=0),
                        "`exact` 在自身各匹配项中的位置，"
                        "采用从零起的索引（首次出现即 0）。这个数字请取 "
                        "canvas_grep_text 的结果；"
                        "锚点只出现一次时可以不填。切勿为了表示「第一个」而传 1。",
                    ),
                    "replacement": {"type": "string"},
                },
                ["exact", "replacement"],
            ),
        },
    },
    ["nodeId", "expectedContentHash", "edits"],
)

GROUP_NODES_INPUT: Final = _object(
    {
        "nodeIds": _with(
            _string_array(min_items=GROUP_MIN_NODE_IDS),
            "要组成该分组的画布节点 ID（至少 2 个）。在 MERGE"
            " 模式下顺序有意义：列表中排在最前面的分组就是合并目标。",
        ),
        "label": _with(
            {"type": "string", "maxLength": GROUP_LABEL_MAX_CHARS},
            "分组标题，可选（仅 CREATE 模式会用到，MERGE"
            " 模式忽略它）。首尾空白会被去掉，且长度上限为 40 "
            "个字符；若结果为空，分组节点会改用内置的 '分组' 标签。"
            "批量整理画布时强烈建议设置标题，好让各分组保持可分辨。",
        ),
    },
    ["nodeIds"],
)

GROUP_RECENT_OUTPUTS_INPUT: Final = _object(
    {
        "label": _with(
            {"type": "string", "maxLength": GROUP_LABEL_MAX_CHARS},
            "为本轮输出命名的分组标题。首尾空白会去掉，长度上限 "
            "40 个字符；若为空，分组节点改用内置的 '分组' "
            "标签；设置标题后，用户就能看出该分组是哪一轮产出的。",
        )
    }
)

WRITE_NODE_INPUT: Final = _object(
    {
        "items": _with(
            {
                "type": "array",
                "minItems": 1,
                "maxItems": WRITE_ITEMS_BATCH_MAX,
                "items": WRITE_ITEM_SCHEMA,
            },
            "一次调用执行多次写入；每个条目都支持与单次写入相同的字段。最多 20 个条目。",
        ),
        "kind": _with(
            {"type": "string", "enum": list(CANVAS_WRITE_KINDS)},
            "单次写入形式的节点类型：text | table | media。使用 items 时不要传它。",
        ),
        "content": _with(
            {"type": "string"}, "[text] 节点的 Markdown 正文。kind=text 时必填。"
        ),
        "nodeId": _with(
            {"type": "string"},
            "[text/table] 将被打补丁或替换的节点；省略则新建节点。",
        ),
        "name": _with(
            {"type": "string"},
            "[text create] 不含扩展名的文件名；"
            "省略或为空时，文件名取 untitled.md。",
        ),
        "title": _with({"type": "string"}, "[table] 可选的预览标题，会随表格一起缓存。"),
        "columns": _with(
            {"type": "array", "items": TABLE_COLUMN_SCHEMA}, "[table] 表格的各列。"
        ),
        "rows": _with({"type": "array", "items": TABLE_ROW_SCHEMA}, "[table] 表格的各行。"),
        "filter": _with(TABLE_FILTER_SCHEMA, "[table] 可选，要应用的筛选条件。"),
        "rowHeight": _with(
            {"type": "string", "enum": list(TABLE_ROW_HEIGHTS)},
            "[table] 行高的预设。",
        ),
        "assetPath": _with(
            {"type": "string"},
            "[media] 相对工作区的已跟踪媒体路径，或直接指向图片/视频/音频文件的"
            " http(s) 链接。不要传入网页 URL；请先调用 "
            "web_media（type=\"inspect\"），再从结果里取出直链媒体 URL。",
        ),
        "sourceNodeId": _with(
            {"type": "string"}, "[create/media] 记录为一条派生边来源的节点 id。"
        ),
        "sourceNodeIds": _with(_string_array(), "[create] 本次写入所派生的来源节点 id。"),
        "mode": _with(
            {"type": "string", "enum": list(TEXT_WRITE_MODES)},
            "[text patch only] 允许的取值：replace | append | "
            "prepend。必须同时提供 nodeId；创建时省略。只给 mode 不给 nodeId 会被拒绝。",
        ),
        "expectedContentHash": _with(
            {"type": "string"},
            "[text patch only] 比较并交换（CAS）令牌："
            "你最近一次读取时该节点的内容哈希——`contentHash`（canvas_grep_text / "
            "canvas_read_text）或 `textContentHash`（canvas_get_node）。"
            "若读取之后文档发生了变化，请求会被拒绝（409），不会写入任何东西。",
        ),
        "allowDuplicate": _with(
            {"type": "boolean"}, "[media] 允许为已有卡片的文件再建一张额外卡片。默认 false。"
        ),
    }
)

UNGROUP_NODE_INPUT: Final = _object(
    {
        "groupId": _with(
            {"type": "string", "minLength": 1},
            "要解散的分组的画布节点 ID。",
        )
    },
    ["groupId"],
)

# ════════════════════════════════════════════════════════════════════
# 类 6（ComfyUI 十件）与类 4（生成与能力发现六件）的 inputSchema
# ════════════════════════════════════════════════════════════════════

# ## 对应判据与前文同一套（`对应哨兵测试` 守三条）

# 名字 / 次序 / 描述逐项 / 必填与可选——本组新增的只有"**可选**"那一条的判据
# （`.default(…)` 与"跨行属性"两种，见对应模块的 `_is_optional` 说明）。

# ## 五处**刻意不对齐**的落法（结论如下）

# | 常见写法 | 本仓落法 | 为什么 |
# |---|---|---|
# | `z.string().regex(/^[a-f0-9]{64}$/)` | **不带 pattern** | 本校验器不认 `pattern`（加它要引一套正则方言），而挡住坏值的下一道闸在路由（它比 sha，不符即 400） |
# | `z.record(z.string, X)` / `z.object({…}).strict` | 只落 `{"type": "object"}` | 本校验器不认 `additionalProperties` / `patternProperties`；`.strict` 的"多余键报错"本仓**更宽**（照 zod 的 strip 口径丢键），记录 |
# | `z.tuple([num, num])`（`position`） | `array` + `items: number` + `minItems/maxItems: 2` | 本校验器不认"`items` 是数组"那种写法；二元素约束由 min/maxItems 表达，语义等价 |
# | `z.number.gt(0).max(10)`（`vols` 下界） | 只留 `maximum: 10` | 不认 `exclusiveMinimum`；下界那一格由合成轨自己判 |
# | `.describe()` 挂在**变量定义**上（`ImageVendorParamsSchema` 一族） | 描述**对齐在属性上** | 客户端看到的 JSON 是同一份（描述到位），只是落点不同；窗口内那几条仍逐项受哨兵守 |

# ## 引用的那几张表：取值见下表

# | 名字 | 值 |
# |---|---|
# | `IMAGE_VENDOR_ENUM` | 4 个 |
# | `VIDEO_VENDOR_ENUM` | 6 个 |
# | `VIDEO_MODE_ENUM` | 9 个 |
# | `MIDJOURNEY_MODEL_IDS` | 4 个 |
# | `IMAGE_MODEL_ID_ENUM` | 13 个 |
# | `VIDEO_MODEL_ID_ENUM` | 16 个 |
# | `EMOTION_ENUM` | 8 个 |
# | `LANGUAGE_BOOST_ENUM` | 41 个 |
# | `AUDIO_SPEECH_MODEL_ENUM` | 3 个 |
# | `AspectRatioSourceSchema` | 6 个 |
# | `ImageVendorParamsSchema.aspect_ratio` | 12 个 |

# ── 枚举表（值见上表）────────────────────────────────────────────────

# `local`：本地工作流 id 那一轨——它没有出现在早期实现目录里，是**本仓追加**的
# 一档（早期实现 `model_id` 是云模型 id；本仓生成链的 `model_id` 是工作流 id，见
# 生成工具模块头第 3 条）。追加在表尾：云端 vendor 的次序一格不动。
IMAGE_VENDORS: Final[tuple[str, ...]] = (
    "gpt-image",
    "banana",
    "seedream",
    "midjourney",
    "local",
)
VIDEO_VENDORS: Final[tuple[str, ...]] = (
    "MiniMax",
    "veo3",
    "seedance",
    "jimeng",
    "kling",
    "wan",
    "local",
)
VIDEO_MODES: Final[tuple[str, ...]] = (
    "t2v",
    "i2v",
    "first-last-frame",
    "multimodal",
    "video-edit",
    "video-extend",
    "motion-control",
    "avatar",
    "omni",
)
IMAGE_MODEL_IDS: Final[tuple[str, ...]] = (
    "banana_2",
    "banana_pro",
    "nano_banana_2_flash",
    "nano_banana_2",
    "doubao-seedream-5-0-pro-260628",
    "doubao-seedream-4-5-251128",
    "g-image-2",
    "gpt-image-2",
    "gpt-image-2.5-flare",
    "gpt-image-2.5-sunburst",
    # `...MIDJOURNEY_MODEL_IDS`——展开在表尾。
    "midjourney-8.2",
    "midjourney-8.1",
    "midjourney-7",
    "midjourney-niji7",
)
VIDEO_MODEL_IDS: Final[tuple[str, ...]] = (
    "MiniMax-H3",
    "MiniMax-H3-Max",
    "MiniMax-H3-Max-Turbo",
    "beta_fast",
    "beta_pro",
    "veo-3.1-fast-generate-001",
    "veo-3.1-generate-001",
    "seedance2.0",
    "seedance2.0-fast",
    "seedance2.0-mini",
    "seedance2.5",
    "jimeng_motion_control",
    "kling-video-o1",
    "kling-v3-omni",
    "wan3.0-video",
    "wan3.0-video-prime",
)
SPEECH_EMOTIONS: Final[tuple[str, ...]] = (
    "happy",
    "sad",
    "angry",
    "fearful",
    "disgusted",
    "surprised",
    "calm",
    "fluent",
)
SPEECH_LANGUAGE_BOOSTS: Final[tuple[str, ...]] = (
    "Chinese",
    "Chinese,Yue",
    "English",
    "Arabic",
    "Russian",
    "Spanish",
    "French",
    "Portuguese",
    "German",
    "Turkish",
    "Dutch",
    "Ukrainian",
    "Vietnamese",
    "Indonesian",
    "Japanese",
    "Italian",
    "Korean",
    "Thai",
    "Polish",
    "Romanian",
    "Greek",
    "Czech",
    "Finnish",
    "Hindi",
    "Bulgarian",
    "Danish",
    "Hebrew",
    "Malay",
    "Persian",
    "Slovak",
    "Swedish",
    "Croatian",
    "Filipino",
    "Hungarian",
    "Norwegian",
    "Slovenian",
    "Catalan",
    "Nynorsk",
    "Tamil",
    "Afrikaans",
    "auto",
)
SPEECH_MODEL_IDS: Final[tuple[str, ...]] = ("speech-2.8-hd", "speech-2.8-turbo", "seed-audio-1.0")
SPEECH_VENDORS: Final[tuple[str, ...]] = ("official", "seedaudio")
VOICE_ID_SOURCES: Final[tuple[str, ...]] = ("user", "catalog", "tool")
ASPECT_RATIO_SOURCES: Final[tuple[str, ...]] = (
    "explicit_user",
    "platform_target",
    "source_ref",
    "canvas_source",
    "project_lock",
    "domain_default",
)
IMAGE_ASPECT_RATIOS: Final[tuple[str, ...]] = (
    "",
    "1:1",
    "2:3",
    "3:2",
    "3:4",
    "4:3",
    "16:9",
    "9:16",
    "21:9",
    "4:5",
    "5:4",
    "auto",
)
IMAGE_RESOLUTIONS: Final[tuple[str, ...]] = ("1K", "2K", "4K", "1k", "2k", "4k")
IMAGE_QUALITIES: Final[tuple[str, ...]] = ("low", "medium", "high", "xhigh", "max")
IMAGE_BACKGROUNDS: Final[tuple[str, ...]] = ("auto", "transparent", "opaque")
SPEECH_SAMPLE_RATES: Final[tuple[str, ...]] = (
    "8000",
    "16000",
    "24000",
    "32000",
    "44100",
    "48000",
)
SPEECH_FORMATS: Final[tuple[str, ...]] = ("wav", "mp3", "pcm", "ogg_opus")
SOUND_EFFECTS: Final[tuple[str, ...]] = (
    "spacious_echo",
    "auditorium_echo",
    "lofi_telephone",
    "robotic",
)

# ── 各表里的边界 ─────────────────────────────────────────────────────

# 语音两族的边界。
SPEECH_SPEED_MIN: Final = 0.5
SPEECH_SPEED_MAX: Final = 2
SPEECH_VOL_MAX: Final = 10
SPEECH_PITCH_MIN: Final = -12
SPEECH_PITCH_MAX: Final = 12
SPEECH_REFERENCE_AUDIO_MAX: Final = 3
# 标量参数串长上界。
RUN_SCALAR_MAX_CHARS: Final = 20_000
# overrides 边界。
OVERRIDE_TEXT_MAX_CHARS: Final = 20_000
OVERRIDE_ID_MAX_CHARS: Final = 200
OVERRIDE_STEPS_MAX: Final = 10_000
OVERRIDE_CFG_MAX: Final = 1_000
# count 域与 seed 上界。
RUN_COUNT_MAX: Final = 50
RUN_SEED_MAX: Final = 2**53 - 1
# 三个数组的条数上限。
RUN_LIST_MAX_ITEMS: Final = 100
# max_wait_seconds 的域。
STATUS_MAX_WAIT_SECONDS: Final = 3300
STATUS_MIN_WAIT_SECONDS: Final = 5
WORKFLOW_NAME_MAX_CHARS: Final = 200
# add_comfyui_workflow.workflow_id 的上界。
WORKFLOW_ID_MAX_CHARS: Final = 1_000
# （`node_ref` / `node_id` 那一族的上界）
EDIT_SLOT_MAX_CHARS: Final = 200

# `LANGUAGE_AWARE_FILENAME_DESCRIPTION`——`generate_image` 的
# `filename` / `filenames` 两条描述都以它为主体。
FILENAME_DESCRIPTION: Final = (
    "输出文件名，不带扩展名，按用户所用的语言书写。用户或上下文是中文时 -> "
    "用简短的中文名，例如 \"雨夜街景\"；用户或上下文是英文时 -> 用简短的英文名，"
    "采用 kebab-case 写法，例如 \"rainy-night-street\"。"
    "名称要针对资产本身，不要带上集数 / 场景 / 项目之类的语境。"
)

# ── 类 6 · ComfyUI 十件 ─────────────────────────────────────────

LIST_COMFYUI_TEMPLATE_INPUT: Final = _object(
    {
        "locale": {"type": "string", "enum": ["zh", "en"], "default": "zh"},
    }
)

# `inputSchema: {}`——**空对象**：这个工具没有任何入参。
# 客户端看到的就是 `{"type": "object", "properties": {}}`。
LIST_COMFYUI_WORKFLOW_INPUT: Final = _object({})

GET_COMFYUI_WORKFLOW_INPUT: Final = _object(
    {
        "workflow_id": {"type": "string", "minLength": 1},
        "source_node_id": {"type": "string", "minLength": 1},
        "include_graph": {"type": "boolean", "default": False},
        "include_parameters": {"type": "boolean", "default": False},
    }
)

# `overrides`：九个可选字段 + 对象自己那条描述。
RUN_OVERRIDES_SCHEMA: Final = _with(
    _object(
        {
            "sampler_node_id": {
                "type": "string",
                "minLength": 1,
                "maxLength": OVERRIDE_ID_MAX_CHARS,
            },
            "positive_prompt": {"type": "string", "maxLength": OVERRIDE_TEXT_MAX_CHARS},
            "negative_prompt": {"type": "string", "maxLength": OVERRIDE_TEXT_MAX_CHARS},
            "seed": _integer(minimum=0, maximum=RUN_SEED_MAX),
            "steps": _integer(minimum=1, maximum=OVERRIDE_STEPS_MAX),
            "cfg": _number(minimum=0, maximum=OVERRIDE_CFG_MAX),
            "sampler_name": {
                "type": "string",
                "minLength": 1,
                "maxLength": OVERRIDE_ID_MAX_CHARS,
            },
            "scheduler": {
                "type": "string",
                "minLength": 1,
                "maxLength": OVERRIDE_ID_MAX_CHARS,
            },
            "denoise": _number(minimum=0, maximum=1),
        }
    ),
    "适用于兼容 ComfyUI 工作流中各采样器的语义覆盖项。可接受的键为 positive_prompt、"
    "negative_prompt、sampler_node_id、seed、steps、"
    "cfg、denoise、sampler_name、scheduler。每个键都必须落到真实存在的东西上："
    "要么是该工作流 manifest 中声明过的参数，要么是名为 "
    "`<node_id>.<input_name>` 的槽位。映射不到任何东西的键会让本次运行直接失败，而不是悄悄消失。",
)

# `input_values[]` / `input_bindings[]` / `repair_operations[]`。
RUN_INPUT_VALUE_SCHEMA: Final = _object(
    {
        "node_id": {"type": "string", "minLength": 1, "maxLength": EDIT_SLOT_MAX_CHARS},
        "parameter": {"type": "string", "minLength": 1, "maxLength": EDIT_SLOT_MAX_CHARS},
        "value": _scalar_parameter(),
    },
    ["node_id", "parameter", "value"],
)

RUN_INPUT_BINDING_SCHEMA: Final = _object(
    {
        "node_id": {"type": "string", "minLength": 1, "maxLength": EDIT_SLOT_MAX_CHARS},
        "parameter": {"type": "string", "minLength": 1, "maxLength": EDIT_SLOT_MAX_CHARS},
        # 的上界是 2e3（**不是** `EDIT_SLOT_MAX_CHARS`）。
        "workspace_path": {"type": "string", "minLength": 1, "maxLength": 2_000},
    },
    ["node_id", "parameter", "workspace_path"],
)

RUN_REPAIR_OPERATION_SCHEMA: Final = _object(
    {
        "type": _enum(("set_node_parameter",)),
        "node_id": {"type": "string", "minLength": 1, "maxLength": EDIT_SLOT_MAX_CHARS},
        "parameter": {"type": "string", "minLength": 1, "maxLength": EDIT_SLOT_MAX_CHARS},
        "value": _scalar_parameter(),
    },
    ["type", "node_id", "parameter", "value"],
)

RUN_COMFYUI_WORKFLOW_INPUT: Final = _object(
    {
        "workflow_id": _with(
            {"type": "string", "minLength": 1},
            "list_comfyui_workflow 返回的不透明 id。",
        ),
        "source_node_id": _with(
            {"type": "string", "minLength": 1},
            "来自 canvas_list_nodes 的画布节点 id。",
        ),
        "expected_source_sha256": _with(
            {"type": "string"},
            "生效后的计算图哈希，由参数检查上报，"
            "或由执行审查卡片提供。",
        ),
        "count": {"type": "integer", "minimum": 1, "maximum": RUN_COUNT_MAX, "default": 1},
        "review_mode": _with(
            {"type": "string", "enum": ["auto", "summary", "detailed"], "default": "summary"},
            "为兼容性而接受，但在本部署中不起作用："
            "运行端口会忽略它，提交前是否放行由确认门决定。auto"
            " / summary / detailed"
            " 三个值仍会被接受；默认值为 summary。",
        ),
        "overrides": RUN_OVERRIDES_SCHEMA,
        "input_values": _with(
            {
                "type": "array",
                "minItems": 1,
                "maxItems": RUN_LIST_MAX_ITEMS,
                "items": RUN_INPUT_VALUE_SCHEMA,
            },
            "只应用一次的标量值，用精确的可执行节点 id 加输入名来定位。"
            "不要把 KSampler 的假设套到其他节点类型上。",
        ),
        "input_bindings": _with(
            {
                "type": "array",
                "minItems": 1,
                "maxItems": RUN_LIST_MAX_ITEMS,
                "items": RUN_INPUT_BINDING_SCHEMA,
            },
            "为 schema 兼容性而接受，但在本部署中不起作用："
            "直接运行端口不会读取媒体绑定。该 schema "
            "仍记录服务器对一次性工作区媒体绑定的约定：路径须逐字取自用户提供的附件、"
            "确认卡片或画布节点详情；允许的键只有 node_id、"
            "parameter、workspace_path；绝不能编造路径。",
        ),
        "repair_operations": _with(
            {
                "type": "array",
                "minItems": 1,
                "maxItems": RUN_LIST_MAX_ITEMS,
                "items": RUN_REPAIR_OPERATION_SCHEMA,
            },
            "仅在运行时使用的修复操作，由服务器在用户确认之后准备（op 为"
            " set_node_parameter，字段为 node_id、"
            "parameter、value）。为兼容性保留，但在本部署中不生效："
            "直接运行端口不会读取修复操作，因此既不会应用也不会保存。",
        ),
    }
)

# `editOperationSchema` 五支。`slotSchema` 是
# "串(1..200) 或 非负整数"的联合。
EDIT_NODE_SELECTOR_SHAPE: Final = {
    "node_id": {"type": "string", "minLength": 1, "maxLength": EDIT_SLOT_MAX_CHARS},
    "node_ref": {"type": "string", "minLength": 1, "maxLength": EDIT_SLOT_MAX_CHARS},
}
EDIT_SLOT_SCHEMA: Final = _any_of(
    {"type": "string", "minLength": 1, "maxLength": EDIT_SLOT_MAX_CHARS},
    _integer(minimum=0),
)
EDIT_OPERATION_SCHEMAS: Final[list[dict[str, Any]]] = [
    _object(
        {
            "type": _enum(("set_node_parameter",)),
            **EDIT_NODE_SELECTOR_SHAPE,
            "parameter": {"type": "string", "minLength": 1, "maxLength": EDIT_SLOT_MAX_CHARS},
            "value": _scalar_parameter(),
        },
        ["type", "parameter", "value"],
    ),
    _object(
        {
            "type": _enum(("add_node",)),
            "ref": {"type": "string", "minLength": 1, "maxLength": EDIT_SLOT_MAX_CHARS},
            "node_type": {"type": "string", "minLength": 1, "maxLength": EDIT_SLOT_MAX_CHARS},
            "title": {"type": "string", "minLength": 1, "maxLength": EDIT_SLOT_MAX_CHARS},
            # `z.tuple([num, num])`——见本节头那张表的 `z.tuple` 一条。
            "position": {
                "type": "array",
                "items": {"type": "number"},
                "minItems": 2,
                "maxItems": 2,
            },
            # `z.record(z.string().min(1).max(200), scalar)`——见 `z.record` 一条。
            "parameters": {"type": "object"},
        },
        ["type", "ref", "node_type"],
    ),
    _object(
        {
            "type": _enum(("remove_node",)),
            "node_id": {"type": "string", "minLength": 1, "maxLength": EDIT_SLOT_MAX_CHARS},
        },
        ["type", "node_id"],
    ),
    _object(
        {
            "type": _enum(("connect",)),
            "from_node_id": {
                "type": "string",
                "minLength": 1,
                "maxLength": EDIT_SLOT_MAX_CHARS,
            },
            "from_node_ref": {
                "type": "string",
                "minLength": 1,
                "maxLength": EDIT_SLOT_MAX_CHARS,
            },
            "from_output": EDIT_SLOT_SCHEMA,
            "to_node_id": {"type": "string", "minLength": 1, "maxLength": EDIT_SLOT_MAX_CHARS},
            "to_node_ref": {"type": "string", "minLength": 1, "maxLength": EDIT_SLOT_MAX_CHARS},
            "to_input": EDIT_SLOT_SCHEMA,
        },
        ["type", "from_output", "to_input"],
    ),
    _object(
        {
            "type": _enum(("disconnect",)),
            "node_id": {"type": "string", "minLength": 1, "maxLength": EDIT_SLOT_MAX_CHARS},
            "input": EDIT_SLOT_SCHEMA,
        },
        ["type", "node_id", "input"],
    ),
]

EDIT_COMFYUI_WORKFLOW_INPUT: Final = _object(
    {
        "workflow_id": {"type": "string", "minLength": 1},
        "source_node_id": {"type": "string", "minLength": 1},
        "expected_source_sha256": {"type": "string"},
        "operations": {
            "type": "array",
            "minItems": 1,
            "maxItems": RUN_LIST_MAX_ITEMS,
            "items": _any_of(*EDIT_OPERATION_SCHEMAS),
        },
        "input_bindings": _with(
            {
                "type": "array",
                "minItems": 1,
                "maxItems": RUN_LIST_MAX_ITEMS,
                "items": RUN_INPUT_BINDING_SCHEMA,
            },
            "Draft 确认界面提供的精确工作区媒体绑定。"
            "绝不要自行编造工作区路径。",
        ),
    }
)

SAVE_COMFYUI_WORKFLOW_INPUT: Final = _object(
    {
        "source_node_id": {"type": "string", "minLength": 1},
        "mode": {"type": "string", "enum": ["save", "save_as"], "default": "save"},
        "name": {"type": "string", "minLength": 1, "maxLength": WORKFLOW_NAME_MAX_CHARS},
        "expected_source_sha256": {"type": "string"},
        "overwrite_existing": _with(
            {"type": "boolean", "default": False},
            "仅在 Save As 模式下使用。"
            "只有当用户明确同意替换名称完全相同的现有工作流时才可打开；没有该确认，"
            "重名会被拒绝（409）。在 save 模式下该标志被忽略。",
        ),
    },
    ["source_node_id"],
)

SAVE_COMFYUI_RUN_AS_WORKFLOW_INPUT: Final = _object(
    {
        "run_id": _with(
            {"type": "string", "minLength": 1}, "一次已完成运行的 ComfyUI prompt/run id。"
        ),
        "output_node_id": _with(
            {"type": "string", "minLength": 1},
            "该次已完成运行产出的画布输出节点 id。",
        ),
        "mode": {"type": "string", "enum": ["copy", "overwrite"], "default": "copy"},
        "name": _with(
            {"type": "string", "minLength": 1, "maxLength": WORKFLOW_NAME_MAX_CHARS},
            "copy 模式下必填：新建本地工作流的名称。",
        ),
        "overwrite_existing": _with(
            {"type": "boolean", "default": False},
            "仅用于 copy 模式。只有在用户明确同意替换名字完全一致的现有工作流后才可打开；"
            "没有这份确认，重名会被拒绝（409）。"
            "在 overwrite 模式下该标志被忽略。",
        ),
    }
)

GET_COMFYUI_RUN_STATUS_INPUT: Final = _object(
    {
        # taskId 词表不锁 UUID——本仓校验器不要求 UUID 格式（有意放宽）。
        "batch_id": {"type": "string"},
        "max_wait_seconds": {
            "type": "integer",
            "minimum": STATUS_MIN_WAIT_SECONDS,
            "maximum": STATUS_MAX_WAIT_SECONDS,
            "default": STATUS_MAX_WAIT_SECONDS,
        },
    },
    ["batch_id"],
)

ADD_COMFYUI_WORKFLOW_INPUT: Final = _object(
    {
        "workflow_id": _with(
            {"type": "string", "minLength": 1, "maxLength": WORKFLOW_ID_MAX_CHARS},
            "通过 ComfyUI 列表或提及得到的不透明 Workflow id，须逐字传入。",
        )
    },
    ["workflow_id"],
)

OPEN_COMFYUI_INPUT: Final = _object(
    {
        "workflow": _with(
            {"type": "string", "minLength": 1, "maxLength": WORKFLOW_NAME_MAX_CHARS},
            "用户点名要的工作流或模板名称，须逐字一致，例如"
            " “文生图最简”。用户没有指定工作流时不要传。",
        )
    }
)

# ── 类 4 · 生成与能力发现六件 ───────────────────────────────────

GET_MODEL_CONCURRENCY_INPUT: Final = _object(
    {
        "models": _with(
            _string_array(min_items=1, max_items=50),
            "用于查询并发额度的规范 model_id 列表。图像/视频请传 "
            "generate_image/generate_video 所用的 model_id；语音请传 "
            "model_name；固定模型的音乐工具请传该工具描述里点名的 model_id。",
        )
    },
    ["models"],
)

# `AspectRatioEvidenceSchema`：十格，全部可选。
ASPECT_RATIO_EVIDENCE_SCHEMA: Final = _with(
    _object(
        {
            "tool": _with(
                {
                    "type": "string",
                    "enum": [
                        "hub_analyse_media",
                        "analyse_media",
                        "canvas_get_node",
                        "hub_canvas_get_node",
                        "user",
                        "platform",
                        "project",
                        "workflow",
                    ],
                },
                "提供宽高比证据的来源。",
            ),
            "file_path": _with(
                {"type": "string"},
                "本地源媒体文件的路径。canvas_get_node "
                "可以提供 width/height 证据；该字段目前会被接受，"
                "但生成时会忽略它。这里不接受 CDN URL。",
            ),
            "width": _integer(minimum=1),
            "height": _integer(minimum=1),
            "aspect_ratio": {"type": "string"},
            "exact_aspect_ratio": {"type": "string"},
            "ok": {"type": "boolean"},
            "media_type": {"type": "string", "enum": ["image", "video", "audio", "unknown"]},
            "duration_sec": {"type": "number"},
            "orientation": {
                "type": "string",
                "enum": ["landscape", "portrait", "square"],
            },
            "error": {"type": "string"},
        }
    ),
    "支撑 vendor_params.aspect_ratio 的证据。"
    "canvas_get_node 可以提供 width/height 证据；"
    "该字段目前会被接受，但生成时会被忽略。文件名、画面描述或 CDN URL 都不算证据。",
)

# `ImageVendorParamsSchema`：七格，`aspect_ratio` 必填。
IMAGE_VENDOR_PARAMS_SCHEMA: Final = _with(
    _object(
        {
            "aspect_ratio": _with(
                _enum(IMAGE_ASPECT_RATIOS),
                "图像的宽高比，必填且必须显式给出。各厂商支持哪些取值可查 "
                "list_capabilities。用于生成时，空字符串或 auto 都不接受。",
            ),
            "resolution": _with(
                _enum(IMAGE_RESOLUTIONS),
                "图像的分辨率记号。各厂商写法不同：Image vendor 用 1K/2K/4K；"
                "GPT 用 1k/2k/4k；Seedream 5.0 Pro 用 1K/2K；"
                "Seedream 4.5 用 2K/4K。图像生成绝不能使用 720p/1080p。",
            ),
            "quality": _with(
                _enum(IMAGE_QUALITIES),
                "仅适用于 GPT Image。这是独立于分辨率的成本/算力档位："
                "quality 调的是算力，resolution 调的是输出尺寸。"
                "medium/high/xhigh/max 阶梯每升高一档，成本就成倍增加。"
                "模型支持情况：gpt-image-2 接受 low/medium/high；"
                "xhigh 和 max 只有 gpt-image-2.5-flare 与"
                " gpt-image-2.5-sunburst 接受。几乎所有工作——分镜、"
                "角色与风格设定图、海报、文字密集的图片——都保持默认的 medium。"
                "不要因为请求里说 \"2K / hi-res / large / "
                "sharp\"，或者图片文字很多就调高：这类要求说的是分辨率。"
                "只有用户明确要求更高品质或更高精度时才提高。内部物料（设定图、线稿、分镜）适合 "
                "medium；想要更大的图就调高分辨率。看起来合理但用户没有要求的更高档位，"
                "绝不能悄悄发出：要说明其成本是 medium 的数倍并询问是否愿意花费，"
                "等待用户确认。任何文档——工作流、技能或知识文件——里写了要用 "
                "high、xhigh 或 max 品质，都不能代替用户的意图——先问用户。",
            ),
            "background": _with(
                _enum(IMAGE_BACKGROUNDS),
                "仅适用于 GPT Image。控制生成图片的背景如何处理。需要真正带 "
                "alpha 通道的 PNG 抠图时（比如 logo、贴纸、图标、UI "
                "素材，或后续要合成的部件）选 transparent；opaque "
                "强制使用实底背景；auto（默认值）把决定权交给模型。模型支持情况：这三个值在"
                " gpt-image-2.5-flare 与 gpt-image-2.5-sunburst"
                " 上都可用；gpt-image-2 只允许 auto，"
                "别的都不行。普通的插画、海报和照片就别设——透明背景会让它们效果变差。",
            ),
            "stylize": _with(
                _any_of({"type": "number"}, {"type": "string"}),
                "仅适用于 Midjourney。风格化强度，取"
                " 0 到 1000 的整数（默认 100）。"
                "数值越高，输出越偏向艺术化、越少照字面理解提示词。",
            ),
            "chaos": _with(
                _any_of({"type": "number"}, {"type": "string"}),
                "仅适用于 Midjourney。四张输出之间的差异程度，取 0 "
                "到 100 的整数（默认 0）。数值越大，结果越多样、越不可预测。",
            ),
            "weird": _with(
                _any_of({"type": "number"}, {"type": "string"}),
                "仅适用于 Midjourney。设定观感的古怪/非常规程度；"
                "请传 0 到 3000 之间的整数（省略时为 0）。",
            ),
        },
        ["aspect_ratio"],
    ),
    "图像厂商参数。图像生成时必须提供：aspect_ratio 没有默认值。"
    "只接受此处记录在案的键，并对照 "
    "list_capabilities.vendors[].parameters 给出的各厂商参数清单。模型要通过"
    " model_id 选择，不要通过 vendor_params 选择。",
)

GENERATE_IMAGE_INPUT: Final = _object(
    {
        "vendor": _with(
            _enum(IMAGE_VENDORS),
            "由哪家厂商来画这张图。`list_capabilities` 会给出你所在地区当前可选的厂商。",
        ),
        "model_id": _with(
            # 不再钉云端 id 枚举。理由（对应判据的**有意差异**，记录在
            # `tests/mcp_server/test_generation_local.py` 模块头）：本仓生成链的
            # `model_id` **就是工作流 id**（`engines/comfyui_engine.py` 拿它
            # `library.load(...)`），本地工作流 id 不可能穷举在这张静态表里。
            # 未知 id 由引擎已有的 `library.load` 闸给出可读的 `workflow-unusable`
            # ——不在这里另造第二套判据（会与磁盘状态各自漂）。
            {"type": "string", "minLength": 1},
            "list_capabilities.vendors[].models 下列出的规范"
            " model_id。省略则使用该厂商的默认模型。不接受显示名称或选择器里的 id。",
        ),
        "prompt": _with(
            {"type": "string"},
            "本次调用产出的那一张图像应包含什么内容。由本字段或 "
            "prompts[] 二者之一提供；如果两边都有，优先取 "
            "prompts[] 的第一项。本部署每次调用只产出一个产物，"
            "所以用户期望的每个结果都应单独调用一次。当多次调用需要共用同一身份时，"
            "把 image_paths 指向同一个公共锚点，"
            "或指向之前已批准的产物；如果还没有这样的锚点，先把它建出来。",
        ),
        "prompts": _with(
            _string_array(),
            "逐输出说明的数组形式，是 prompt 的替代写法。"
            "只有第一项会被采用。若提供它，长度必须与 count 一致，"
            "而本部署中 count 为 1——所以恰好给一条说明。",
        ),
        "count": _with(
            _default(_integer(minimum=1, maximum=10), 1),
            "要产出多少张图像。默认值为 1。schema 接受"
            " 1..10，但这里只会执行 1：任何大于 1 "
            "的值都会被拒绝；不存在批量端点。每张图各用一次调用。",
        ),
        "image_paths": _with(
            _string_array(),
            "用作编辑、改风格或多图引导的参考图片。可以用 HTTP(S)"
            " URL、工作区相对路径，或指向用户、项目、会话媒体资产的绝对路径来指定。"
            "这里只能放真正的媒体位置——绝不能放 agent"
            " 掌握的知识、工作流定义、技能文件或应用安装目录下的路径。",
        ),
        "filename": _with(
            {"type": "string"},
            FILENAME_DESCRIPTION
            + "在未提供 filenames[] 时必须给出；完全不带文件名的提交会被拒绝。"
            "此处给一个名字就够了——filenames[] 只是它的数组形式。",
        ),
        "filenames": _with(
            _string_array(),
            "逐输出文件名组成的数组，每项都不带扩展名。"
            "只有第一个条目会被消费，且数组长度必须等于 count；"
            "由于本部署中 count 为 1，请恰好给出一个条目。"
            + FILENAME_DESCRIPTION,
        ),
        "vendor_params": IMAGE_VENDOR_PARAMS_SCHEMA,
        "aspect_ratio_source": _with(
            _enum(ASPECT_RATIO_SOURCES),
            "为兼容性而保留，但在本部署中不起作用：提交路径会忽略宽高比的来源，"
            "image_paths 也不要求此键。真正决定比例的是 "
            "vendor_params.aspect_ratio——请显式设置那一个。",
        ),
        "aspect_ratio_evidence": ASPECT_RATIO_EVIDENCE_SCHEMA,
        "order": _with(
            _integer(),
            "为兼容性而保留，但在本部署中不起作用：提交路径没有排序字段，"
            "所以既不能靠它排同级节点，也不能排画布分组。不要设置它。",
        ),
        "orders": _with(
            {"type": "array", "items": {"type": "integer"}},
            "为兼容性而保留，但在本部署中不起作用："
            "任何排序信息都不会传到提交路径。若你仍提供它，数组长度必须等于 "
            "count（这里为 1）；因此唯一合法的形状是只含一个元素。",
        ),
    },
    ["vendor", "vendor_params"],
)

# `VIDEO_VENDOR_PARAM_SCHEMA_SHAPE`：二十格，全部可选。
VIDEO_VENDOR_PARAMS_SCHEMA: Final = _with(
    _object(
        {
            "resolution": _with(
                _enum(
                    ("480p", "720p", "1080p", "4k", "480P", "720P", "768P", "1080P", "2K")
                ),
                "视频分辨率记号。MiniMax-H3 支持 768P/2K；用户未指定分辨率时，用 "
                "resolution=2K。MiniMax-H3-Max 与 MiniMax-H3-Max-Turbo"
                " 支持 480P/768P；未指定时用 resolution=480P。"
                "Seedance 支持 480p/720p/1080p/4k；veo3 支持 720p/1080p；"
                "Kling 支持 720P/768P/1080P；wan 支持 "
                "480P/720P/1080P。其余请遵循 list_capabilities 中针对所选模型的规则。",
            ),
            "aspect_ratio": _with(
                _enum(("adaptive", "16:9", "9:16", "1:1", "4:3", "3:4", "21:9")),
                "所有支持画幅设定的厂商共用这一个宽高比控件。MiniMax-H3 的 "
                "t2v/multimodal 要求显式给出非 adaptive 的比例；MiniMax-H3-Max"
                " 的 multimodal 额外容许 adaptive，但它的 "
                "t2v 仍要求固定比例。对 MiniMax-H3 的 i2v/first-last-frame"
                " 以及 MiniMax-H3-Max 系列的 first-last-frame，"
                "请省略此键：这些模式继承你所提供画面的比例，传固定比例会被拒绝。",
            ),
            "mode": _with(_enum(("std", "pro", "4k")), "Kling 画质预设。"),
            "sound": _with(_enum(("on", "off")), "开关 Kling 的原生音频。"),
            "multi_shot": _with(_boolish(), "启用 Kling 的多镜头（multi-shot）。"),
            "generate_audio": _with(
                _boolish(), "Seedance / MiniMax-H3 / wan 的音频开关。"
            ),
            "prompt_extend": _with(
                _boolish(),
                "wan 上游提示词改写开关。默认开启；"
                "传 false 可把提示词原样送出。",
            ),
            "watermark": _with(_boolish(), "wan 水印开关；不设置时为关闭。"),
            "seed": _with(
                _any_of(_integer(), {"type": "string"}),
                "wan 随机种子：-1 表示随机；其他任何值都必须在 0..2147483647 范围内。",
            ),
            "file_url": _with(
                {"type": "string"},
                "wan 的源文档，格式为 docx、pdf、pptx、xlsx、txt、md "
                "之一，以公开 URL 或本地路径给出；可配合 mode=multimodal 使用。",
            ),
            "prompt_expansion_mode": _with(
                _enum(("disabled", "balanced", "quality")),
                "MiniMax-H3-Max 系列的提示词扩展模式。",
            ),
            "output_format": _with(
                _enum(("mp4", "mov")), "Seedance 2.5 写出的封装容器格式。"
            ),
            "image_types_json": _with({"type": "string"}, "供 Kling 使用的 JSON 数组字符串。"),
            "video_list_json": _with({"type": "string"}, "Kling 所要求的 JSON 数组字符串。"),
            "video_refer_type": _enum(("feature", "base")),
            "keep_original_sound": _enum(("yes", "no")),
            "character_orientation": _with(
                _enum(("video", "image")),
                "仅用于 Kling motion-control。接受的值为 "
                "'video' 和 'image'；其他厂商和其他模式下不要设置。",
            ),
        }
    ),
    "视频厂商参数。只接受此处记录在案的键，并对照 "
    "list_capabilities.vendors[].parameters 给出的各厂商参数清单。"
    "模型要通过 model_id 选择，不要通过 vendor_params 选择。",
)

GENERATE_VIDEO_INPUT: Final = _object(
    {
        "vendor": _with(
            _enum(VIDEO_VENDORS),
            "由哪家厂商来渲染这段视频。`list_capabilities` 会显示你所在地区当前可用的厂商。",
        ),
        "mode": _with(
            _enum(VIDEO_MODES),
            "生成模式。支持情况按 (vendor, model_id, mode) "
            "三元组各不相同；若该清单存在，请查 `list_capabilities` 的 "
            "vendors[].model_modes，否则查 vendors[].modes。",
        ),
        "model_id": _with(
            # 同 image 那条——`model_id` 是本仓工作流 id，不钉云端枚举。
            {"type": "string", "minLength": 1},
            "list_capabilities.vendors[].models 下列出的规范 "
            "model_id。省略则采用该厂商与该模式组合的默认值。不接受显示名称或选择器里的 id。",
        ),
        "prompt": _with(
            {"type": "string"},
            "为最终的一个视频产物给出的单条说明。"
            "要保持交付物的拓扑结构完整；用户期望的不同结果单元应分别调用。",
        ),
        "filename": _with({"type": "string"}, "输出文件名，不含扩展名。"),
        "duration": _with(
            {"type": "number"},
            "时长，单位为秒。允许范围因厂商而异，请查阅 list_capabilities "
            "的 parameters。kling 的 mode=avatar "
            "会忽略它（时长由输入音频决定，每次生成最长约 60s）；注意 kling 的 "
            "mode=motion-control 同样忽略它（由源动作视频决定）——这两种模式都不要传。",
        ),
        "first_frame_image": _with(
            {"type": "string"},
            "显式的开场/首帧关键帧，用路径或 URL 给出。关键帧不能与任何参考媒体混用——只要给了关键帧，"
            "reference_image_paths、reference_video_urls"
            " 和 reference_audio_urls 就都不能用。"
            "仅当用户明确要由这张图来开头时才用它；人物、风格或场景之类的常规参考应放到 "
            "reference_image_paths 里。不接受内部的 asset 前缀 URI。",
        ),
        "last_frame_image": _with(
            {"type": "string"},
            "显式给出的尾帧关键帧，适用于支持首尾帧的厂商/模式；"
            "若与参考媒体（reference_image_paths、reference_video_urls、"
            "reference_audio_urls）同时提供，会被拒绝。MiniMax-H3-Max"
            " 和 MiniMax-H3-Max-Turbo 要求提供 first_frame_image，"
            "并把 last_frame_image 纯粹当作可选的收尾帧。",
        ),
        "reference_image_paths": _with(
            _string_array(),
            "用于引导身份、风格、设计、世界观或动作的参考图片——用户上传的或此前生成的参考图通常都放这里。"
            "这里只收图片文件；视频和音频请分别放到 reference_video_urls"
            " / reference_audio_urls。不能与 "
            "first_frame_image 或 last_frame_image 混用。",
        ),
        "reference_video_urls": _with(
            _string_array(),
            "用于多模态输入的视频参考 URL。另外，Seedance 在做 "
            "video-edit / video-extend 时也用这个字段。",
        ),
        "reference_audio_urls": _with(
            _string_array(),
            "音频参考 URL（MiniMax-H3 的 multimodal 以及 Seedance 的 multimodal"
            " / video-edit 会用到）。Seedance 只支持 mp3 和 wav，其他格式请先转换。",
        ),
        "audio_path": _with(
            {"type": "string"},
            "供 avatar 及其他支持音频驱动的模式使用的驱动音频文件。"
            "接受工作区相对路径、绝对路径或 URL。",
        ),
        "video_url": _with(
            {"type": "string"}, "motion-control 模式所使用的驱动视频 URL。"
        ),
        "vendor_params": VIDEO_VENDOR_PARAMS_SCHEMA,
        "order": _with(
            _integer(),
            "为兼容性而接受，但在本部署中不起作用："
            "提交路径上没有排序字段，这里填的镜头/场景编号无法调整输出次序。"
            "每个镜头请单独调用一次，不要设置 order。",
        ),
    },
    ["vendor", "mode", "prompt", "filename"],
)

# `PRONUNCIATION_DICT_SCHEMA`与 `VOICE_MODIFY_SCHEMA`。
PRONUNCIATION_DICT_DESCRIPTION: Final = (
    "发音覆盖。每个条目写成 '<source>/<replacement>'。"
    "替换部分可以用以下四种形式：(1) 普通词组，例如 'omg/oh my god'；(2) "
    "粤语拼音，声调数字 1-6 写在括号内，例如 '(sung3)'；(3) IPA，"
    "用括号括起，例如 'resume/(rɪˈzjuːm)'；(4) 普通话拼音，"
    "声调数字放在括号内，例如 '处理/(chu3)(li3)'。这些规则适用于整批中的每一段文本。"
)

PRONUNCIATION_DICT_SCHEMA: Final = _object(
    {"tone": _with(_string_array(), PRONUNCIATION_DICT_DESCRIPTION)},
    ["tone"],
)

VOICE_MODIFY_SCHEMA: Final = _object(
    {
        "pitch": _with(
            _integer(minimum=-100, maximum=100),
            "音高调节；取值范围 [-100, 100]。-100 为最低音，100 为最亮。",
        ),
        "intensity": _with(
            _integer(minimum=-100, maximum=100),
            "强度调节；取值范围 [-100, 100]。-100 最有力，100 最柔和。",
        ),
        "timbre": _with(
            _integer(minimum=-100, maximum=100),
            "音色调节；取值范围 [-100, 100]。-100 最温暖，100 最清亮。",
        ),
        "sound_effects": _with(
            _enum(SOUND_EFFECTS),
            "选择单个效果：spacious_echo 为开阔的回声，auditorium_echo "
            "为扩音广播般的听感，lofi_telephone 为电话线路失真，robotic 为电子合成音色。",
        ),
    }
)

# `speeds` / `vols` / `volumes` / `pitches` 四格：单值 或 逐条数组（元素可 null）。
def _per_text_number(
    *, minimum: float | None = None, maximum: float | None = None, integer: bool = False
) -> dict[str, Any]:
    """标量或「逐条标量数组」二选一的落法：数组元素允许 null。"""
    single: dict[str, Any] = {"type": "integer"} if integer else {"type": "number"}
    if minimum is not None:
        single["minimum"] = minimum
    if maximum is not None:
        single["maximum"] = maximum
    element = dict(single)
    return _any_of(
        dict(single),
        {"type": "array", "items": _any_of(element, {"type": "null"})},
    )


GENERATE_AUDIO_SPEECH_INPUT: Final = _object(
    {
        "texts": _with(
            _any_of({"type": "string"}, _string_array()),
            "要合成的一段或多段文本：字符串表示单条，数组表示一批。",
        ),
        "vendor": _with(
            _enum(SPEECH_VENDORS),
            "TTS 厂商。省略时由服务器推断：speech-2.8 系列模型对应 "
            "official，seed-audio-1.0 对应 seedaudio。",
        ),
        "voice_ids": _with(
            _any_of({"type": "string"}, _string_array()),
            "一个或多个音色 ID：可以是单个字符串，或长度必须与 texts "
            "一致的数组。省略时，每段文本使用 `Friendly_Person`。"
            "只要显式给出了音色 ID，voice_id_source 也会变为必填。",
        ),
        "voice_id": _with(
            {"type": "string"},
            "单文本调用时的单音色快捷写法。不能与"
            " `voice_ids` 同时使用。",
        ),
        "voice_id_source": _with(
            _enum(VOICE_ID_SOURCES),
            "当显式给出 official 的 voice_id 时必填：user=用户提供的那个确切 "
            "ID；catalog=voice_prepare 的结果；tool=音色克隆/设计得到的结果。",
        ),
        "filenames": _with(
            _any_of({"type": "string"}, _string_array()),
            "输出文件名（单个或多个），不含扩展名。",
        ),
        "filename": _with(
            {"type": "string"},
            "单文本调用时的单文件名快捷写法。不能与"
            " `filenames` 同时使用。",
        ),
        "speeds": _with(
            _per_text_number(minimum=SPEECH_SPEED_MIN, maximum=SPEECH_SPEED_MAX),
            "逐段文本应用的语速倍率；范围 [0.5, 2]，默认 1.0。",
        ),
        "vols": _with(
            _per_text_number(maximum=SPEECH_VOL_MAX),
            "official 语音下逐段文本的音量；范围 (0, 10]，默认 1.0。",
        ),
        "volumes": _with(
            _per_text_number(minimum=SPEECH_SPEED_MIN, maximum=SPEECH_SPEED_MAX),
            "仅 SeedAudio 使用的音量倍率。本部署中 SeedAudio"
            " 不可用，因此这个键会被接受但不产生任何效果。SeedAudio"
            " 原本要求的取值范围：0.5 到 2 之间的倍率，默认 1.0。",
        ),
        "pitches": _with(
            _per_text_number(
                minimum=SPEECH_PITCH_MIN, maximum=SPEECH_PITCH_MAX, integer=True
            ),
            "逐段文本的变调量，单位为半音；范围 [-12, 12]，默认 0。",
        ),
        "emotions": _any_of(
            _with(
                _enum(SPEECH_EMOTIONS),
                "这段文本要带的情绪；"
                "省略时采用模型的默认表达。",
            ),
            {
                "type": "array",
                "items": _any_of(
                    _enum(SPEECH_EMOTIONS), {"type": "null"}
                ),
            },
        ),
        "language_boost": {
            "type": "string",
            "enum": list(SPEECH_LANGUAGE_BOOSTS),
            "default": "auto",
            "description": "仅用于 official 语音：给语音语种识别的提示。"
            "单语种文本填对应的确切语言标签（例如 Chinese）；粤语填 "
            "Chinese,Yue；其他情况可以用 auto（默认值）交给自动识别。",
        },
        "model_name": _with(
            _enum(SPEECH_MODEL_IDS),
            "语音模型：'speech-2.8-hd'（保真度最高，也是默认值）或 "
            "'speech-2.8-turbo'（适合更快出草稿）。'seed-audio-1.0'"
            " 在本部署中不可用——传它会在任何合成开始之前就被拒绝。",
        ),
        "pronunciation_dict": _with(
            PRONUNCIATION_DICT_SCHEMA,
            "作用于整批每段文本的发音覆盖。",
        ),
        "voice_modify": _with(
            VOICE_MODIFY_SCHEMA,
            "仅用于 official 语音：可选的后期效果链，在合成之后施加。pitch、"
            "intensity 和 timbre 各取 -100 到 100 的整数；"
            "sound_effects 可选 spacious_echo、auditorium_echo、"
            "lofi_telephone 或 robotic。只建议偶尔用它做风格点缀。",
        ),
        "reference_audio_paths": _with(
            {"type": "array", "items": {"type": "string"}, "maxItems": SPEECH_REFERENCE_AUDIO_MAX},
            "仅 SeedAudio 使用的参考音频。由于本部署中 SeedAudio 不可用，"
            "这个键会被容忍但不做任何事——model_name 填 seed-audio-1.0 或 "
            "vendor 填 seedaudio 会在合成前被拒绝。SeedAudio 原本可接受的是："
            "最多 3 个文件（wav、mp3、pcm 或 ogg_opus；每个 <=30s"
            " 且 <=10MB），绝不能与 reference_image_path 同时使用。",
        ),
        "reference_image_path": _with(
            {"type": "string"},
            "仅 SeedAudio 使用的参考图片。本部署中 SeedAudio 不可用，"
            "因此这个键会被接受但不产生任何效果。它原本接受：单个 jpeg、png 或 webp "
            "文件，最大 10MB，绝不能与 reference_audio_paths 一起使用。",
        ),
        "sample_rate": _with(
            _enum(SPEECH_SAMPLE_RATES),
            "SeedAudio 输出的采样率，单位为 Hz；默认 24000。"
            "本部署中 SeedAudio 不可用，因此这个键会被容忍但不生效。",
        ),
        "format": _with(
            _enum(SPEECH_FORMATS),
            "SeedAudio 原本会写出的采样格式，默认 wav。本部署中"
            " SeedAudio 不可用，因此这个键会被容忍但不生效。",
        ),
    },
    ["texts"],
)

LIST_CAPABILITIES_INPUT: Final = _object(
    {
        "modality": _with(
            _enum(("image", "video", "audio.tts", "audio.music", "all")),
            "把结果限定为单一模态。省略它，或传 \"all\"，则返回完整清单。",
        )
    }
)

AUDIO_META_INPUT: Final = _object(
    {"audio_path": _with({"type": "string"}, "音频文件路径。")},
    ["audio_path"],
)

# ════════════════════════════════════════════════════════════════════
# 类 5（媒体与语音编辑 7 件）＋ 类 2（资产中心 2 件）
# ＋ 类 3（工具与文档 1 件）＋ 类 8（记忆 1 件）的 inputSchema
# ════════════════════════════════════════════════════════════════════

# ## 对应判据与前文同一套（`对应哨兵测试` 守三条）

# 名字 / 次序 / 描述逐项 / 必填与可选——一处不新增判据。

# ## 五处**刻意不对齐**的落法（结论如下；其中四条沿用前文口径）

# | 常见写法 | 本仓落法 | 为什么 |
# |---|---|---|
# | `z.string().regex(/^\d{2,5}x\d{2,5}$/)` | **不带 pattern** | 本校验器不认 `pattern`（补它得另引一套正则方言） |
# | `z.string().url()` | **不带 format** | JSON Schema 的 `format` 默认是**注解**（不校验），本校验器不认它；坏 URL 的下一道闸在**路由**（SSRF 那道，`canvas/files_import.py` 的 `vet_url_for_ssrf`） |
# | `z.number().int().positive()` | 只留 `{"type": "integer"}` | 本校验器不认 `exclusiveMinimum`；下界由**路由**判（拼接那条走 `media_edit` 的 `ConcatenateDto`） |
# | `z.preprocess(caseInsensitiveEnumLookup, z.enum(…))` | `anyOf(内层 enum, string)` | 预处理是**行为**不是形状；对应枚举支原样保留，另加一支裸字符串放行本地轨词汇（`zh-CN` / `Female`）——归一由处理函数做（`mcp_server/voice_language_canon.py`） |
# | `z.union([z.literal(1), z.literal(2)])` | `anyOf` ＋ **各支 `{"type":"integer","enum":[N]}`** | 本校验器不认 `const`；单值 `enum` 的接受集合与 `literal` **逐值相同**（1 / 2），只是写法不同 |

# ## 引用的那几张表：取值见下表

# | 名字 | 值 |
# |---|---|
# | `IMAGE_RECIPE_MODALITY_ENUM` | 5 个 |
# | `DOMESTIC_LANGUAGES` | 39 个 |
# | `DOMESTIC_GENDERS` | 2 个（女 / 男） |
# | `OPERATIONS` | 5 个 |
# | `ENTITY_TYPES` | 5 个 |
# | `MEMORY_TYPES` | 6 个 |
# | `ASSET_MODALITIES` | 3 个 |
# | `SubtitleFormatSchema` / `SubtitleStylePresetSchema` / `SubtitleSafeAreaSchema` | 3 / 5 / 3 个 |
# | `SourceNodeIdSchema` | 串（可选）；描述那一句 |

# ── 枚举表（值见上表）────────────────────────────────────────────────


IMAGE_RECIPE_MODALITIES: Final[tuple[str, ...]] = (
    "image",
    "video",
    "audio",
    "postprocess",
    "unknown",
)
# （**domestic** 那一支；`OVERSEAS_LANGUAGES` 是另一份 39 个）
DOMESTIC_VOICE_LANGUAGES: Final[tuple[str, ...]] = (
    "中文",
    "英语",
    "葡萄牙语",
    "日语",
    "韩语",
    "法语",
    "德语",
    "西班牙语",
    "意大利语",
    "俄语",
    "阿拉伯语",
    "印尼语",
    "荷兰语",
    "泰语",
    "越南语",
    "印地语",
    "波兰语",
    "罗马尼亚语",
    "捷克语",
    "芬兰语",
    "马来语",
    "土耳其语",
    "乌克兰语",
    "保加利亚语",
    "丹麦语",
    "希伯来语",
    "波斯语",
    "斯洛伐克语",
    "瑞典语",
    "克罗地亚语",
    "菲律宾语",
    "匈牙利语",
    "挪威语",
    "斯洛文尼亚语",
    "加泰罗尼亚语",
    "希腊语",
    "泰米尔",
    "阿非利卡语",
    "尼诺斯克",
)

DOMESTIC_VOICE_GENDERS: Final[tuple[str, ...]] = ("女", "男")

WEB_MEDIA_OPERATIONS: Final[tuple[str, ...]] = (
    "inspect",
    "download_video",
    "download_audio",
    "download_subtitles",
    "download_thumbnail",
)

ASSET_ENTITY_TYPES: Final[tuple[str, ...]] = (
    "character",
    "scene",
    "style_pack",
    "prop",
    "custom",
)
# 与本仓记忆路由的类型枚举同值。
MEMORY_ENTRY_TYPES: Final[tuple[str, ...]] = (
    "user",
    "feedback",
    "project",
    "reference",
    "media-style",
    "asset-pin",
)
MEMORY_ASSET_MODALITIES: Final[tuple[str, ...]] = ("image", "video", "audio")

SUBTITLE_FORMATS: Final[tuple[str, ...]] = ("ass", "srt", "vtt")
SUBTITLE_STYLE_PRESETS: Final[tuple[str, ...]] = (
    "social_safe",
    "minimal",
    "large",
    "top_caption",
    "custom",
)
SUBTITLE_SAFE_AREAS: Final[tuple[str, ...]] = ("auto", "social", "none")

# 本组各表里的边界。
# 搜索与条数上限（两条都按 Min(1)/Max(50)）。
SEARCH_LIMIT_MIN: Final = 1
SEARCH_LIMIT_MAX: Final = 50

VOICE_PREPARE_ITEMS_MIN: Final = 1
VOICE_PREPARE_ITEMS_MAX: Final = 30
# 记忆名长度上限（`NameSchema.max(64)`）。
MEMORY_NAME_MAX_CHARS: Final = 64
# 记忆描述长度上限。
MEMORY_DESCRIPTION_MAX_CHARS: Final = 200
# 语音预览文本上限（`preview_text: z.string().max(500)`）。
VOICE_PREVIEW_TEXT_MAX_CHARS: Final = 500
# 视频拼接至少两条路径。
MERGE_VIDEO_PATHS_MIN: Final = 2

# `SourceNodeIdSchema`——三件共用那**一句描述**，写成常量免得漂。
SOURCE_NODE_ID_DESCRIPTION: Final = (
    "可选的画布 nodeId，用于在编辑或重新生成节点时记录来源（例如 "
    "canvas_list_nodes 返回的节点）。服务器会把输出标记为派生自该节点。"
)


def _source_node_id() -> dict[str, Any]:
    """`SourceNodeIdSchema`：一个**可选**的字符串，外加共享的那一句描述。

 ★ 落到 JSON Schema 时就是 `{"type": "string", "description": …}`，而且**不进
 `required`——它的可选性与书写位置无关（共享这张 schema 的三处工具里，
 有两处把它排在必填字段中间）。
"""
    return _with({"type": "string"}, SOURCE_NODE_ID_DESCRIPTION)


# ── 类 5 · `select_image_recipe`────────────────────

SELECT_IMAGE_RECIPE_INPUT: Final = _object(
    {
        "user_request": _with(
            {"type": "string", "minLength": 1},
            "用户当前的请求，或对这次图像任务的简短概括。",
        ),
        "modality": _with(
            _enum(IMAGE_RECIPE_MODALITIES),
            "已知时的任务模态。默认为 unknown；除 image"
            " 以外的取值都会得到 selected=false。",
        ),
    },
    ["user_request"],
)


# ── 类 5 · `media_transcribe`──────────────────────

MEDIA_TRANSCRIBE_INPUT: Final = _object(
    {
        "mode": _with(
            _enum(("lyrics", "subtitle")),
            "要产出的内容：歌词文本，或纯 SRT 字幕。",
        ),
        "audio_path": _with({"type": "string"}, "[lyrics] 源音频的路径。"),
        "total_duration": _with(
            {"type": "number"},
            "[lyrics] 源音频的时长，单位为秒。mode=lyrics "
            "时它和 audio_path 都必填——缺了它们，转写请求会被拒绝。",
        ),
        "file_path": _with({"type": "string"}, "[subtitle] 源视频或源音频的路径。"),
        "language": _with(
            _default({"type": "string"}, "auto"),
            "[lyrics] zh 或 auto；[subtitle] auto、zh、en 或其他。",
        ),
        "filename": _with({"type": "string"}, "[subtitle] 输出 SRT 文件的可选名称。"),
    },
    ["mode"],
)


# ── 类 5 · `voice_prepare`──

# `VoicePrepareItemSchema`：13 条属性，次序＝书写序。
# `language` / `gender` 的 `z.preprocess(caseInsensitiveEnumLookup, …)` 落成**内层
# enum**（见本节头那张表的最后一条）。
VOICE_PREPARE_ITEM_SCHEMA: Final = _object(
    {
        "id": _with(
            {"type": "string"},
            "调用方给出的可选 id；"
            "这一项的结果会把它原样回传（例如角色 id 或资产 id）。",
        ),
        "action": _enum(("search_catalog", "clone", "design")),
        # 本地轨回 `zh-CN` / `Female`，对应枚举只认中文标签 ⇒ 另加裸字符串支，
        # 由处理函数归一（`voice_language_canon.normalize_*`）。描述与参数名不动。
        "language": _with(
            _any_of(_enum(DOMESTIC_VOICE_LANGUAGES), {"type": "string"}),
            "[search_catalog] 音色的语言。默认值应跟随用户对话所用的语言。",
        ),
        "gender": _with(
            _any_of(_enum(DOMESTIC_VOICE_GENDERS), {"type": "string"}),
            "[search_catalog] 可选。只在用户明确提到性别时才提供；"
            "目录里使用的标签是 女 和 男，而 Female 和 Male 会被归一成这两者。",
        ),
        "audio_path": _with(
            {"type": "string"},
            "[clone] 参考音频文件的路径（mp3/m4a/wav，<=20MB，"
            "且文件必须存在）。平台期望样本时长在 10 秒到 5 分钟之间。",
        ),
        "prompt_audio_path": _with(
            {"type": "string"},
            "[clone] 可选的简短提示音频片段（<8s，<=20MB）。只有 "
            "`prompt_audio_path` 和 `prompt_text` "
            "两者都提供时，平台才会收到这对提示音频；只给其中一个会被丢弃，不产生任何效果。",
        ),
        "prompt_text": _with(
            {"type": "string"}, "[clone] 与提示音频所说内容一致的文本。"
        ),
        "demo_text": _with(
            {"type": "string"},
            "[clone] 可选的试听长度预览文本（<=1000 字符）。"
            "设置后，音色克隆还会额外返回 demo_audio 预览；预览所用模型由"
            " demo_model 指定（默认 speech-2.8-hd）。",
        ),
        "demo_model": _with(
            _default(_enum(("speech-2.8-hd", "speech-2.8-turbo")), "speech-2.8-hd"),
            "[clone] 预览所用的模型。",
        ),
        "need_noise_reduction": _with(
            {"type": "boolean"}, "[clone] 是否施加降噪。"
        ),
        "need_volume_normalization": _with(
            {"type": "boolean"}, "[clone] 是否施加音量归一化。"
        ),
        "prompt": _with(
            {"type": "string"},
            "[design] 用于设计新音色的目标音色描述；"
            "与 preview_text 一起必填。",
        ),
        "preview_text": _with(
            {"type": "string", "maxLength": VOICE_PREVIEW_TEXT_MAX_CHARS},
            "[design] 试听所用的文本。",
        ),
    },
    ["action"],
)

VOICE_PREPARE_INPUT: Final = _object(
    {
        "items": _with(
            {
                "type": "array",
                "items": VOICE_PREPARE_ITEM_SCHEMA,
                "minItems": VOICE_PREPARE_ITEMS_MIN,
                "maxItems": VOICE_PREPARE_ITEMS_MAX,
            },
            "一批语音准备请求；每批可含 1-30 项。"
            "即使一次调用只准备一个角色，也必须包在 items[] 里。",
        )
    },
    ["items"],
)


# ── 类 5 · `subtitle_format`──────────────────────

SUBTITLE_FORMAT_INPUT: Final = _object(
    {
        "source_srt_path": _with(
            {"type": "string"},
            "待格式化的 SRT 文件路径。本部署未实现 subtitle_format："
            "每次调用都会以可读的错误结束，不产出任何文件，因此这个输入不会带来任何变化。"
            "请基于 media_transcribe 返回的 SRT 继续处理。",
        ),
        # `z.string().regex(/^\d{2,5}x\d{2,5}$/)`——`pattern` 不落（见本节头那张表）。
        "output_size": _with(
            {"type": "string"},
            "目标视频的最终尺寸，写成 \"WxH\"。必填，"
            "因为画幅分类、安全区边距和每行字数预算都依赖它。",
        ),
        "format": _with(
            _default(_enum(SUBTITLE_FORMATS), "ass"),
            "输出字幕的格式。要做烧录时，推荐选择 ASS。",
        ),
        "style_preset": _with(
            _default(_enum(SUBTITLE_STYLE_PRESETS), "social_safe"),
            "要应用的样式预设。默认是 social_safe；"
            "custom 供用户明确给出样式要求时使用。"
            "本部署未实现 subtitle_format："
            "每次调用都会失败且不产出文件，因此这个预设不起作用。",
        ),
        "position": _with(
            _default(_enum(("bottom", "top", "middle")), "bottom"),
            "字幕所在的位置。用户明确要求置顶时，以用户要求为准，优先于预设的位置。",
        ),
        "font_name": _with(
            {"type": "string"},
            "可选的 ASS 字体族。不设置时，"
            "会自动挑一款已安装且支持 CJK 的字体。",
        ),
        "font_size": _with(
            {"type": "integer"},
            "ASS 的显式字号，单位为像素。如果要求是相对变化（例如 "
            "\"bigger\"），请改用 font_scale。本部署未实现 "
            "subtitle_format：每次调用都会失败且没有输出，所以这个值不起作用。",
        ),
        "font_scale": _with(
            {"type": "number"},
            "字号的相对倍率，例如 \"larger\" 对应 "
            "1.2。本部署未实现 subtitle_format："
            "每次调用都会失败且没有输出，所以这个值不起作用。",
        ),
        "margin_v": _with(
            {"type": "integer", "minimum": 0},
            "显式的垂直边距，单位为像素；除非 unsafe_override=true，否则 "
            "safe_area 本应把它收拢到安全范围内。本部署未实现 subtitle_format："
            "每次调用都会失败且不写任何文件，所以不会发生收拢，这个值也就没有意义。",
        ),
        "margin_l": _with(
            {"type": "integer", "minimum": 0},
            "显式的左边距，单位为像素。除非 unsafe_override=true，"
            "否则它应落在 7% 安全区以内。本部署未实现 subtitle_format："
            "每次调用都会失败且不写任何文件，所以不会发生收拢，这个值也就没有意义。",
        ),
        "margin_r": _with(
            {"type": "integer", "minimum": 0},
            "显式的右边距，单位为像素。除非 unsafe_override=true，"
            "否则它应落在 7% 安全区以内。本部署未实现 subtitle_format："
            "每次调用都会失败且不写任何文件，所以不会发生收拢，这个值也就没有意义。",
        ),
        "cjk_chars_per_line": _with(
            {"type": "integer"},
            "覆盖每行的 CJK 字符数；原本的默认值会按画幅档位决定。"
            "本部署未实现 subtitle_format："
            "每次调用都会失败且没有输出，所以这个值不起作用。",
        ),
        "english_words_per_line": _with(
            {"type": "integer"},
            "覆盖每行可容纳的英文单词数。默认值按画幅档位决定。",
        ),
        # `z.union([z.literal(1), z.literal(2)]).default(2)`——单值 `enum` 代 `const`。
        "max_lines": _with(
            _default(
                _any_of(
                    {"type": "integer", "enum": [1]}, {"type": "integer", "enum": [2]}
                ),
                2,
            ),
            "一条字幕 cue 内渲染行数的预设上限（1 或 2，默认 2），"
            "超出后文本会顺延到下一条 cue。本部署未实现 "
            "subtitle_format：每次调用都会失败且没有输出，所以这个值不起作用。",
        ),
        "safe_area": _with(
            _default(_enum(SUBTITLE_SAFE_AREAS), "social"),
            "除非用户明确要求忽略安全区，否则保持 auto/social 即可。",
        ),
        "unsafe_override": _with(
            _default({"type": "boolean"}, False),
            "原本用于允许不安全的边距/位置摆放的开关，"
            "且仅在用户明确要求时才可使用。本部署未实现 subtitle_format："
            "每次调用都会失败且没有输出，所以这个值不起作用。",
        ),
        "filename": _with(
            {"type": "string"},
            "可选的输出名称，不含扩展名；默认会把 .srt"
            " 后缀替换成输出格式的扩展名。本部署未实现"
            " subtitle_format：每次调用都会失败，"
            "不会出现任何文件，这个值也就没有意义。",
        ),
    },
    ["source_srt_path", "output_size"],
)


# ── 类 5 · `ffmpeg`────────────────────────────────

FFMPEG_INPUT: Final = _object(
    {
        "args": _with(
            {"type": "array", "items": {"type": "string"}},
            "CLI 参数，不含输出路径。每个选项及其取值各占一个数组元素；绝不接受 "
            "`-filter_complex=...` 这种写法。视频拼接请改用 "
            "merge_videos。每个 `-i` 输入都必须是本地绝对路径，不能是展示用的文件名。"
            "输出路径由服务器自行追加。做 dry-run / 探测性运行（不产出文件）时，"
            "在 args 里加上 `-f null`。示例：[\"-i\", "
            "\"/absolute/path/input.mp4\", \"-c\", \"copy\"]",
        ),
        "output_type": _with(
            _default(_enum(("video", "audio", "image")), "video"),
            "NORMAL 模式下输出的媒体类别：video | audio | image。"
            "它决定默认使用哪种容器（.mp4、.mp3 或 .png）。类别为 audio"
            " 时，如果 args 里指定了 `-c:a` 编码器，容器就由它决定：mp3"
            " 对应 .mp3，aac 或 alac 对应 .m4a，pcm_* 对应 "
            ".wav，flac 对应 .flac，opus 对应 .opus，vorbis "
            "对应 .ogg——选好编码器，扩展名会随之而定。如果所选容器装不下该编码器（例如"
            " `-c:a pcm_s16le` 配 .mp4 的视频输出），"
            "请求会在开跑前就被拒绝，并提示如何修正。DRY-RUN 模式忽略容器选择（不产出文件）。",
        ),
        "replace_node_id": _with(
            {"type": "string"},
            "这次成品输出要就地替换其卡片的画布 nodeId。当命令只是给"
            " generate_video 产出的临时视频做混音或替换音频时，"
            "此项为必填；请把那次结果里的 node_id"
            " 传过来，这样中间视频与最终视频就不会同时出现在画布上。",
        ),
        "preserve_source_canvas_node": _with(
            _default({"type": "boolean"}, False),
            "只有用户明确希望画布上同时保留源片段与混音后的衍生物时才打开。"
            "常规的生成收尾应保持 false 并传 "
            "replace_node_id。"
            "当一次纯替换音频的混音要收尾一段临时画布视频时，除非同时给出 "
            "replace_node_id 或这个标志，否则请求会被拒绝。",
        ),
        "metadata": _with(
            _object(
                {
                    "prompt": {"type": "string"},
                    "model": {"type": "string"},
                    "description": {"type": "string"},
                }
            ),
            "可选的元数据对象，包含 prompt、model 和 "
            "description。为兼容性而接受，但在本部署中不会影响入库的资产："
            "导入路径不记录溯源信息，所以这些值会被丢弃。"
            "音频保留守卫仍会检查其中的文本，"
            "并可能拒绝一条声称保留片段音频的音频重采样拼接命令。DRY-RUN 模式忽略它。",
        ),
        "filename": _with(
            {"type": "string"},
            "输出文件名，不含扩展名。2-3 个 kebab-case "
            "单词，例如 \"guo-portrait\" 或 "
            "\"rain-scene\"。名称应描述资产本身，不要带上集数 / 场景 "
            "/ 项目之类的语境。不安全字符会被移除，长度上限 60 "
            "个字符。DRY-RUN 模式忽略这个字段，占位值随便写即可。",
        ),
    },
    ["args", "filename"],
)


# ── 类 5 · `merge_videos`─────────────────────────

MERGE_VIDEOS_INPUT: Final = _object(
    {
        "video_paths": _with(
            {
                "type": "array",
                "items": {"type": "string"},
                "minItems": MERGE_VIDEO_PATHS_MIN,
            },
            "待拼接视频文件的路径，按最终合并视频应播放的顺序给出。",
        ),
        "filename": _with(
            {"type": "string"},
            "输出文件名，不含扩展名。2-3 个 kebab-case 单词，"
            "例如 \"guo-portrait\" 或 \"rain-scene\"。"
            "名称应描述资产本身，不要带上集数、场景或项目之类的语境。",
        ),
        "source_node_id": _source_node_id(),
        "scale_mode": _with(
            _default(_enum(("first", "max", "min", "custom")), "first"),
            "不同尺寸片段的缩放策略：first（默认）以列表中第一个视频为准；"
            "max / min 在每个轴上分别取最大/最小尺寸；custom"
            " 依赖 target_width 与 target_height。"
            "如果分辨率不一致，请询问用户或编排者该用哪种策略。"
            "custom 缺少其中一个维度时，API 会静默回退到 first。",
        ),
        "target_width": _with(
            {"type": "integer"},
            "scale_mode=\"custom\" 时目标画面的像素宽度。须与 "
            "target_height 一起给出；缺少任一维度时，API 会不告警地回退到 first。",
        ),
        "target_height": _with(
            {"type": "integer"},
            "scale_mode=\"custom\" 时目标画面的像素高度。须与 "
            "target_width 一起给出；缺少任一维度时，API 会不告警地回退到 first。",
        ),
    },
    ["video_paths", "filename"],
)


# ── 类 5 · `image_remove_background`───────────────

IMAGE_REMOVE_BACKGROUND_INPUT: Final = _object(
    {
        "image_path": _with({"type": "string"}, "源图片文件的本地路径。"),
        "source_node_id": _source_node_id(),
        "filename": _with(
            {"type": "string"},
            "输出文件名，不含扩展名。2-3 个 kebab-case 单词，例如 "
            "\"guo-portrait\" 或 \"rain-scene\"。"
            "名称应描述资产本身，省略集数 / 场景 / 项目之类的语境。输出始终为 PNG。",
        ),
    },
    ["image_path", "filename"],
)


# ── 类 8 · `memory`───────────────────────────────

MEMORY_INPUT: Final = _object(
    {
        "action": _enum(("list", "read", "write", "delete", "search")),
        "scope": _with(
            _enum(("user", "project", "all")), "筛选时使用的作用域，或操作要针对的作用域。"
        ),
        # `NameSchema`：`min(1).max(64).regex(/^[a-z0-9][a-z0-9-]{0,63}$/)`
        # ——`pattern` 不落（见本节头那张表），描述用它的 `NAME_DESCRIPTION`。
        "name": _with(
            {"type": "string", "minLength": 1, "maxLength": MEMORY_NAME_MAX_CHARS},
            "记忆条目的名称，即其 frontmatter 里写的名字；长度上限为 64 "
            "个字符。示例：\"image-style-preference\"。请按注入的记忆索引里显示的纯"
            " frontmatter 名称逐字填写，不要用磁盘上的文件名主干。",
        ),
        "type": _with(_enum(MEMORY_ENTRY_TYPES), "[write/search] 记忆条目的类型。"),
        "description": _with(
            {
                "type": "string",
                "minLength": 1,
                "maxLength": MEMORY_DESCRIPTION_MAX_CHARS,
            },
            "[write] 一行摘要，最多 200 个字符。",
        ),
        "body": _with(
            {"type": "string"}, "[write] Markdown 正文内容，最大 30720 字节（30 KiB）。"
        ),
        "asset_uri": _with(
            {"type": "string"},
            "[write asset-pin] 当 type='asset-pin' 时必填；格式为 stardust://asset/<id>。",
        ),
        "asset_modality": _with(
            _enum(MEMORY_ASSET_MODALITIES),
            "[write asset-pin] 当 type='asset-pin' 时必填。",
        ),
        "query": _with({"type": "string"}, "[search] 条目必须包含的子串。"),
        "projectRoot": _with(
            {"type": "string"},
            "当前活跃项目根目录的绝对路径。"
            "本部署中没有任何东西会自动注入它：省略时，"
            "服务器会按工作区规则路由，剩下的唯一切换手段就是环境变量；"
            "只有要指向另一个项目时，才需显式提供。",
        ),
    },
    ["action"],
)


# ── 类 2 · 资产中心两件──────────

ASSET_CENTER_SEARCH_INPUT: Final = _object(
    {
        "q": _with(
            {"type": "string", "minLength": 1},
            "搜索查询，会匹配实体名称、"
            "实体描述以及其附件上传时的文件名。",
        ),
        "type": _with(
            _enum(ASSET_ENTITY_TYPES),
            "限定为同一个 Subject Library（主体库）内的某一种主体类型。",
        ),
        "limit": _with(
            _integer(minimum=SEARCH_LIMIT_MIN, maximum=SEARCH_LIMIT_MAX),
            "返回实体数量的上限（默认 50）。",
        ),
    },
    ["q"],
)

ASSET_CENTER_USE_ENTITY_INPUT: Final = _object(
    {
        "entity_id": _with(
            {"type": "string", "minLength": 1},
            "实体 ID（UUID v7）。有两种获取方式：取自 `asset_center_search` "
            "返回的 `id` 字段，或取自用户 @ 提及实体时创建的 "
            "`<asset_entity>` 推送块里的 `entity_id=<uuid>` "
            "行内标签。如果已经有这样的推送块，优先用它——可以省掉一次额外的搜索往返。",
        ),
        "workspace_path": _with(
            {"type": "string", "minLength": 1},
            "当前活跃工作区的绝对路径。物化出的符号链接会出现在该工作区下的内部目录"
            " materialized-entities/<eid>/ 中。",
        ),
    },
    ["entity_id", "workspace_path"],
)


# ── 类 3 · `web_media`────────────────────────────

WEB_MEDIA_INPUT: Final = _object(
    {
        "type": _with(_enum(WEB_MEDIA_OPERATIONS), "要执行的操作。"),
        # `z.string().url()`——`format: "uri"` 不落（见本节头那张表）。
        "url": _with(
            {"type": "string"},
            "供 yt-dlp 使用的公网 HTTP(S) 媒体页面 URL；直接的图片 "
            "URL 应改走 canvas_write_node(kind=\"media\")。",
        ),
        "quality": _with(
            _enum(("best", "2160p", "1080p", "720p", "480p")),
            "仅用于 download_video 的画质上限：best（默认）或"
            " 2160p / 1080p / 720p / 480p。"
            "不能与 format_id 同时使用，其他操作类型传它会被拒绝。",
        ),
        "format_id": _with(
            {"type": "string", "minLength": 1},
            "inspect 返回的那个确切格式 id。不能与 quality 同时使用。",
        ),
        "container": _with(
            _enum(("mp4", "mkv", "webm", "mp3", "m4a", "wav")),
            "下载视频或音频所用的容器。视频请选 mp4、mkv 或 "
            "webm（省略时为 mp4）；音频请选 mp3、m4a 或"
            " wav（省略时为 m4a）。其他任何操作类型都会拒绝。",
        ),
        "subtitle_languages": _with(
            {
                "type": "array",
                "items": {"type": "string", "minLength": 1},
                "minItems": 1,
            },
            "字幕语言代码，例如 [\"zh-CN\", \"en\"]。",
        ),
        "subtitle_format": _with(
            _enum(("srt", "vtt")), "字幕输出的格式；不改动时为 srt。"
        ),
        "include_auto_subtitles": _with(
            {"type": "boolean"}, "让字幕下载包含自动生成的字幕。"
        ),
        "playlist_mode": _with(
            _enum(("single", "all")),
            "single（默认）只处理那一个条目；all 则处理受限范围内的整个播放列表（见"
            " max_items）。对 inspect 与各类下载都适用。",
        ),
        "max_items": _with(
            _integer(minimum=SEARCH_LIMIT_MIN, maximum=SEARCH_LIMIT_MAX),
            "播放列表条目的上限，取 1-50（默认 20）。仅在 "
            "playlist_mode=\"all\" 时有效；single 会拒绝它。",
        ),
        "filename": _with(
            {"type": "string", "minLength": 1},
            "下载文件的可选基础名称，不含扩展名；下载多个条目时，"
            "每个文件会加上 -N 后缀。inspect "
            "和直接图片路径会忽略它（它们使用由 URL 推导出的名称）。",
        ),
        "source_node_id": _with(
            {"type": "string", "minLength": 1},
            "可选的画布节点，用作记录派生边的来源。",
        ),
    },
    ["type", "url"],
)


# 工具名 → inputSchema。**次序固定为 36 件工具的登记次序**
# （工具描述注册表同此次序），客户端 `tools/list` 拿到的也就是这个次序。
INPUT_SCHEMAS: Final[dict[str, dict[str, Any]]] = {
    # 类 4 · 生成与能力发现（6 件；次序：能力四件 → 元件 → 音频元数据件）
    "get_model_concurrency": GET_MODEL_CONCURRENCY_INPUT,
    "generate_image": GENERATE_IMAGE_INPUT,
    "generate_video": GENERATE_VIDEO_INPUT,
    "generate_audio_speech": GENERATE_AUDIO_SPEECH_INPUT,
    "list_capabilities": LIST_CAPABILITIES_INPUT,
    # 类 5 的 `select_image_recipe` 挂在元工具组（list_capabilities 同组）的第三件上
    "select_image_recipe": SELECT_IMAGE_RECIPE_INPUT,
    "audio_meta": AUDIO_META_INPUT,
    # 类 5 · 媒体与语音编辑（7 件；次序：MediaV2 → SubtitleV2 → Editing）
    "media_transcribe": MEDIA_TRANSCRIBE_INPUT,
    "voice_prepare": VOICE_PREPARE_INPUT,
    "subtitle_format": SUBTITLE_FORMAT_INPUT,
    "ffmpeg": FFMPEG_INPUT,
    "merge_videos": MERGE_VIDEOS_INPUT,
    "image_remove_background": IMAGE_REMOVE_BACKGROUND_INPUT,
    # 类 1 · 画布读写（9 件）
    "canvas_list_nodes": LIST_NODES_INPUT,
    "canvas_get_node": GET_NODE_INPUT,
    "canvas_grep_text": GREP_TEXT_INPUT,
    "canvas_read_text": READ_TEXT_INPUT,
    "canvas_apply_text_edits": APPLY_TEXT_EDITS_INPUT,
    "canvas_group_nodes": GROUP_NODES_INPUT,
    "canvas_group_recent_outputs": GROUP_RECENT_OUTPUTS_INPUT,
    "canvas_write_node": WRITE_NODE_INPUT,
    "canvas_ungroup_node": UNGROUP_NODE_INPUT,
    # 类 8 · 记忆（1 件；排在 canvas 与 ComfyUI 之间）
    "memory": MEMORY_INPUT,
    # 类 6 · ComfyUI（10 件）
    "list_comfyui_template": LIST_COMFYUI_TEMPLATE_INPUT,
    "list_comfyui_workflow": LIST_COMFYUI_WORKFLOW_INPUT,
    "get_comfyui_workflow": GET_COMFYUI_WORKFLOW_INPUT,
    "run_comfyui_workflow": RUN_COMFYUI_WORKFLOW_INPUT,
    "edit_comfyui_workflow": EDIT_COMFYUI_WORKFLOW_INPUT,
    "save_comfyui_workflow": SAVE_COMFYUI_WORKFLOW_INPUT,
    "save_comfyui_run_as_workflow": SAVE_COMFYUI_RUN_AS_WORKFLOW_INPUT,
    "get_comfyui_run_status": GET_COMFYUI_RUN_STATUS_INPUT,
    "add_comfyui_workflow": ADD_COMFYUI_WORKFLOW_INPUT,
    "open_comfyui": OPEN_COMFYUI_INPUT,
    # 类 2 · 资产中心（2 件）＋ 类 3 · 工具与文档（1 件）
    "asset_center_search": ASSET_CENTER_SEARCH_INPUT,
    "asset_center_use_entity": ASSET_CENTER_USE_ENTITY_INPUT,
    "web_media": WEB_MEDIA_INPUT,
}


def top_level_params(schema: dict[str, Any]) -> list[tuple[str, bool]]:
    """列出顶层属性：`(名字, 是否可选)`，按书写次序。

 "可选"的判据只有一条：**名字不在 `required` 里**。本仓的落法与之一致，
 因此两种说法指的是同一件事。
"""
    required = schema.get("required") or []
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        return []
    return [(name, name not in required) for name in properties]


def described_strings(schema: dict[str, Any]) -> list[str]:
    """按遍历次序，把一张 inputSchema 里**所有** `description` 收集成列表。

 本仓 schema 测试依赖这份结果：它据此断言每件工具的契约面至少带一条属性描述。

 遍历规则：对象的 `properties` 按书写次序；遇到数组下潜到 `items`；`anyOf` 逐支下潜。
"""
    found: list[str] = []

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            description = node.get("description")
            if isinstance(description, str) and description != "":
                found.append(description)
            properties = node.get("properties")
            if isinstance(properties, dict):
                for value in properties.values():
                    _walk(value)
            items = node.get("items")
            if isinstance(items, dict):
                _walk(items)
            for branch in node.get("anyOf") or ():
                _walk(branch)
        elif isinstance(node, list):
            for entry in node:
                _walk(entry)

    _walk(schema)
    return found


__all__ = [
    "APPLY_TEXT_EDITS_INPUT",
    "CANVAS_NODE_TYPES",
    "CANVAS_WRITE_KINDS",
    "GET_NODE_INPUT",
    "GREP_TEXT_INPUT",
    "GROUP_NODES_INPUT",
    "GROUP_RECENT_OUTPUTS_INPUT",
    "INPUT_SCHEMAS",
    "LIST_NODES_INPUT",
    "READ_TEXT_INPUT",
    "UNGROUP_NODE_INPUT",
    "WRITE_NODE_INPUT",
    "described_strings",
    "top_level_params",
]
