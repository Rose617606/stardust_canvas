"""表格节点：`.htable` 文档的构造、名字派生，以及"建一张表"与"换一张表"的纯逻辑。

**表格与文本的结构性分野**：

- **表格没有资产行**。`.htable` 直接落盘，节点上只有 `data.tablePath`，**没有 `assetId`**，
  全程不碰 vault。不要为了"对称"给表格补一行资产记录（建表路径里没有一处
  `assets.create` / `ensureEnrolled`）。
- **落盘用的是裸写**（`mkdir` + `writeFile`），不走文本那条路的原子写——不要"顺手升级"
  成原子写。
- **`positions` 的键写死 `Workflow`**，而算位置用的是**当前 mode**。自由画布下建表格，
  位置算在自由画布、却写进 `workflow` 键——两者并不一致，不要"统一"。
"""

import json
import logging
import math
import os
import random
import time
import uuid
from typing import Any, Mapping, Sequence

from . import internal_storage
from .constants import CANVAS_MODE_WORKFLOW, TABLE_REVISION_KEY
from .errors import CanvasError
from .incremental_layout import find_free_position
from .media_node import add_derivation_edges, add_node
from .models import CanvasFile
from .node_size import TABLE_CARD_DEFAULT_SIZE
# Why 借 `prune` 的那一个判据：本项目已经在它那里把"JS 真值 vs Python 真值"
# 的差异写清楚并测过了（空表与空对象在 JS 里是**真**）。表格这一格判的正是
# "调用方给没给 position"，而 `{}` 在 JS 里算给了、在 Python 里会被 `if not` 吞掉。
from .value_semantics import trim_text, is_truthy

logger = logging.getLogger(__name__)

# ── 常量 ────────────────────────────────────────────────────────

TABLE_NODE_TYPE = "table"

# 文档格式代际。
TABLE_DOCUMENT_VERSION = 1

# 列的类型全集。
TABLE_FIELD_TYPES: tuple[str, ...] = ("text", "number", "attachment")
DEFAULT_FIELD_TYPE = "text"
ATTACHMENT_FIELD_TYPE = "attachment"
NUMBER_FIELD_TYPE = "number"

# 行高全集。
TABLE_ROW_HEIGHTS: tuple[str, ...] = ("low", "medium", "tall", "extraTall")

# 筛选：匹配模式与运算符全集。
FILTER_MATCH_MODES: tuple[str, ...] = ("all", "any")
FILTER_OPS: tuple[str, ...] = (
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

# `.htable` 落哪：`<工作区>/<内部目录>/tables/<6 位 36 进制><6 位 36 进制>.htable`。
# 纯随机、不含任何内容线索。
TABLES_DIR = internal_storage.internal_relative_subpath("tables")
TABLE_FILE_EXTENSION = ".htable"
TABLE_PATH_TOKEN_LENGTH = 6

# 文档里三种 id 的前缀与随机段长度。
SHORT_ID_LENGTH = 8
COLUMN_ID_PREFIX = "col_"
ROW_ID_PREFIX = "row_"
CONDITION_ID_PREFIX = "cond_"

# 空表默认那一列的标题。
DEFAULT_COLUMN_TITLE = "Text"

# 列宽默认值：attachment 200、number 120、其余 200。
DEFAULT_COLUMN_WIDTH = 200
NUMBER_COLUMN_WIDTH = 120

_JSON_INDENT = 2
_ENCODING = "utf-8"


class TableNodeError(CanvasError):
    """表格节点这一路的拒绝。"""


class TableNodeNotFoundError(TableNodeError):
    """画布上没有这个节点 id → 404。"""

    def __init__(self, node_id: object) -> None:
        self.node_id = node_id
        super().__init__(f"Canvas node not found: {node_id}")


class TableNodeMissingPathError(TableNodeError):
    """节点是表格、但没有 `data.tablePath` → 404。"""

    def __init__(self, node_id: object) -> None:
        self.node_id = node_id
        super().__init__(f"Table node has no tablePath: {node_id}")


class NotATableNodeError(TableNodeError):
    """节点在，但不是表格 → 400。

    Why 与"没有这个节点"分成两个类：**让 MCP 层能分清
    "工具用错了"与"节点没了"**，修的方向完全不同。
    """

    def __init__(self, node_id: object, node_type: object) -> None:
        self.node_id = node_id
        self.node_type = node_type
        super().__init__(
            f"Node is not a table node: {node_id} (type={node_type}). "
            "Use canvas_write_node with kind=table only on table nodes."
        )


class TableColumnsRequiredError(TableNodeError):
    """换表格内容时一个列都没给 → 400。"""

    def __init__(self) -> None:
        super().__init__("Replacing a table requires at least one column in `columns`.")


# ── id 与路径派生 ────────────────────────────────────────────────


def short_id() -> str:
    """8 位 36 进制随机段。

    等价于 `Math.random().toString(36).slice(2, 10)`：把 `0.xxxx` 那个小数写成 36 进制
    再去掉 `0.`。取满 8 位（36 进制小数段几乎总是 ≥ 8 位；只有 `0.5` 这种"整齐"的
    二进制小数才会更短，概率约 2⁻⁴⁴）。
    """
    return "".join(_BASE36_ALPHABET[math.floor(_random_unit() * 36)] for _ in range(SHORT_ID_LENGTH))


def _random_unit() -> float:
    """`[0, 1)` 的均匀随机数。单独一层是为了让测试能打桩。"""
    return random.random()


def new_column_id() -> str:
    return f"{COLUMN_ID_PREFIX}{short_id()}"


def new_row_id() -> str:
    return f"{ROW_ID_PREFIX}{short_id()}"


def new_condition_id() -> str:
    return f"{CONDITION_ID_PREFIX}{short_id()}"


def new_table_path() -> str:
    """`.stardust/tables/<6 位><6 位>.htable`。"""
    first = short_id()[:TABLE_PATH_TOKEN_LENGTH]
    second = short_id()[:TABLE_PATH_TOKEN_LENGTH]
    return f"{TABLES_DIR}/{first}{second}{TABLE_FILE_EXTENSION}"


_BASE36_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyz"


def default_column_width(field_type: object) -> int:
    """列的默认像素宽。

    注意 `attachment` 与其余一样是 200，只有 `number` 是 120——不要"统一"。
    """
    if field_type == NUMBER_FIELD_TYPE:
        return NUMBER_COLUMN_WIDTH
    return DEFAULT_COLUMN_WIDTH


def create_empty_document(default_column_title: str = DEFAULT_COLUMN_TITLE) -> dict[str, Any]:
    """一张单列空表。

    这是 `columns` 缺席或空表时的默认——对齐 UI 右键"添加表格"。
    """
    return {
        "version": TABLE_DOCUMENT_VERSION,
        "columns": [
            {
                "id": new_column_id(),
                "title": default_column_title,
                "type": DEFAULT_FIELD_TYPE,
                "visible": True,
                "width": default_column_width(DEFAULT_FIELD_TYPE),
            }
        ],
        "rows": [],
    }


def serialize_table_document(doc: Mapping[str, Any]) -> str:
    """`JSON.stringify(doc, null, 2)` 的等价输出。

    Why `ensure_ascii=False`：JS 的 `JSON.stringify` 把非 ASCII 原样写出去，Python 的
    默认是转成 `\\uXXXX` 转义。列标题大多是中文，转义之后落盘字节就不一致了。

    Why 缩进 2 且不加别的空白：两边的空数组/空对象都写成 `[]` / `{}`（紧凑），
    对象成员用 `": "`、成员之间用逗号换行——Python 的 `indent=2` 与 JS 的 `null, 2`
    在这三处字节相同。
    """
    return json.dumps(doc, ensure_ascii=False, indent=_JSON_INDENT)


# ── 文档构造 ────────────────────────────────────────────────────


def build_table_document(payload: Mapping[str, Any]) -> dict[str, Any]:
    """LLM 友好的入参（无内部 id）→ 一份完整的表格文档。

    四段，每段都有各自的判据：

    1. **列**：`columns` 缺席或空表 → 单列空表。每列拿一个新
       `col_` id；`type` 用 `??` 语义（**空串照收**，只有 `null`/缺键才落 `"text"`）；
       `width` 用 `!= null` 语义（`0` 也照收）；`visible` 用 **`=== false` 严格判等**
       （`0` / `""` / 缺键都**不**写这个键）。
    2. **行**：`cells` 按**下标**对列，`columns` 决定有几格。
       值 `undefined`/`null` 直接跳过（**不是**写一个 null 进去）；数组值只有
       `attachment` 列收（其余列**整个跳过**，不是存成空）。
    3. **筛选**：只有 `conditions` 非空才进文档；
       `columnIndex` 指不到的列那条条件**丢掉**（不是整份丢掉）；一条都不剩时
       连 `filter` 键都不出现。**`value` 缺席时那个键根本不写**——见下。
    4. **行高**：真值才写。

    ⚠️ **`value` 是"缺键 ≠ 值为 null"的又一格，而且是落盘字节上的差别。**
    `value` 取自源条件的同名键，而该键缺席时是 **`undefined`**；
    `JSON.stringify`（本模块 `serialize_table_document`）把值为 `undefined` 的键
    **整个丢掉**，显式 `null` 则照写成 `"value": null`。
    照 Python 的 `condition.get("value")` 写，两者都会变成 `None` → `"value": null`，
    于是 `.htable` 里多出一个本不该有的键。触发面不小：`op: "empty"` / `"notEmpty"`
    这类条件**按定义就不需要 `value`**，正是最可能不传的那一批。

    ⚠️ **本函数只有一个调用方，且调用方已经把入参映射过一遍了。** 服务层在进
    本函数前对 `columns` / `rows` / `filter` 各做了一次 `map`，只搬
    `title` / `type` / `width` / `visible`、`cells`、`match` /
    `columnIndex` / `op` / `value` 这几格——**恰好是本函数唯一读的那几格**，所以
    那一步在行为上是空操作，本模块不再重复映射一遍。
    **哪天出现第二个调用方，这条等价性就要重新核**：那个调用方若原样把客户端对象
    递进来，多出来的键会进文档（走映射的路径不会）。
    """
    columns_input = _as_sequence(payload.get("columns"))
    if not columns_input:
        return create_empty_document()

    columns: list[dict[str, Any]] = []
    for raw_column in columns_input:
        column = raw_column if isinstance(raw_column, Mapping) else {}
        declared_type = column.get("type")
        out: dict[str, Any] = {
            "id": new_column_id(),
            "title": column.get("title"),
            # `col.type ?? "text"`——`??` 只挡 null/undefined，空串照收。
            "type": DEFAULT_FIELD_TYPE if declared_type is None else declared_type,
        }
        # `if (col.width != null)`：`0` 也照收（`!= null` 不是真值判）。
        if column.get("width") is not None:
            out["width"] = column.get("width")
        # `if (col.visible === false)`：**严格判等**，只有恰好 false 才写。
        if column.get("visible") is False:
            out["visible"] = False
        columns.append(out)

    rows: list[dict[str, Any]] = []
    for raw_row in _as_sequence(payload.get("rows")):
        row = raw_row if isinstance(raw_row, Mapping) else {}
        input_cells = _as_sequence(row.get("cells"))
        cells: dict[str, Any] = {}
        for index, column in enumerate(columns):
            value = input_cells[index] if index < len(input_cells) else None
            if value is None:
                continue
            if isinstance(value, (list, tuple)):
                # 数组值只给 attachment 列；别的列**整格不写**（不是存空数组）。
                if column["type"] != ATTACHMENT_FIELD_TYPE:
                    continue
                cells[column["id"]] = list(value)
                continue
            cells[column["id"]] = value
        rows.append({"id": new_row_id(), "cells": cells})

    doc: dict[str, Any] = {
        "version": TABLE_DOCUMENT_VERSION,
        "columns": columns,
        "rows": rows,
    }

    filter_input = payload.get("filter")
    if isinstance(filter_input, Mapping):
        conditions_input = _as_sequence(filter_input.get("conditions"))
        if conditions_input:
            conditions: list[dict[str, Any]] = []
            for raw_condition in conditions_input:
                condition = raw_condition if isinstance(raw_condition, Mapping) else {}
                column = _column_at(columns, condition.get("columnIndex"))
                if column is None:
                    continue
                row: dict[str, Any] = {
                    "id": new_condition_id(),
                    "columnId": column["id"],
                    "op": condition.get("op"),
                }
                # `value` 取自源条件的同名键——**缺键不补 null**：JS 那边缺席是 `undefined`，
                # `JSON.stringify` 会把整个键丢掉；补成 `null` 就是"给了一个值"，
                # 落盘字节就不同了（详见 docstring 第 3 条那段）。
                if "value" in condition:
                    row["value"] = condition["value"]
                conditions.append(row)
            if conditions:
                doc["filter"] = {
                    "match": filter_input.get("match"),
                    "conditions": conditions,
                }

    if payload.get("rowHeight"):
        doc["rowHeight"] = payload.get("rowHeight")

    return doc


def write_table_document(abs_path: str | os.PathLike[str], doc: Mapping[str, Any]) -> None:
    """把一份文档**裸写**到 `.htable`。

    步骤：递归建父目录 → 把序列化后的文档按 UTF-8 写盘。

    三处与文本那条路刻意不同：

    - **不建父目录之外的东西、不写临时文件、不 fsync**——这里就是一条裸 `writeFile`。
      文本节点走的是 `assets.create`（内部原子写），两条不是一条路。
    - **父目录递归建**：`.stardust/tables/` 第一次用时不存在。
    - **按字节写**：Python 的文本模式在 Windows 上会把 `\\n` 翻成 `\\r\\n`，落盘字节就
      不是 `JSON.stringify` 那一串了（`durable_write` 模块头对同一个坑有长注释）。
    """
    directory = os.path.dirname(os.fspath(abs_path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(abs_path, "wb") as handle:
        handle.write(serialize_table_document(doc).encode(_ENCODING))


def _as_sequence(value: Any) -> list[Any]:
    """JS 的 `Array.isArray` 语义：只有真数组（Python 的 list/tuple）算数，其余回空表。

    字符串**不是**数组（两处调用都先过 `??` 语义再用 `.map`；给个字符串会当场抛——
    DTO 那层已经用 `@IsArray()` 挡过，这里从宽即可）。
    """
    if isinstance(value, (list, tuple)):
        return list(value)
    return []


def _column_at(columns: Sequence[Mapping[str, Any]], index: Any) -> Mapping[str, Any] | None:
    """`columns[columnIndex]` 的取值规则。

    Why 得自己判上下界：越界取不到值 → 那条条件丢掉；Python 里
    `columns[-1]` **会绕回最后一列**（一个负数下标就能让筛选条件指到别的列上）。
    `columnIndex` 在 DTO 那层是 `@IsInt() @Min(0)`，但这是公开的纯函数——
    把负数按"指不到"处理，与越界取不到同结果。
    """
    if isinstance(index, bool) or not isinstance(index, int):
        return None
    if index < 0 or index >= len(columns):
        return None
    return columns[index]


# ── 建：节点与边 ──────────────────────────────────────────────


def build_table_node(
    canvas: Mapping[str, Any],
    *,
    table_path: str,
    title: Any = None,
    position: Any = None,
    source_node_ids: Any = None,
    node_id: str | None = None,
    time: str | None = None,
) -> dict[str, Any]:
    """算落位 → 造节点 → 追加 → 补派生边。

    回 `{canvas, node, addedEdges}`。**这一段有四格固定语义**：

    1. **`size` 恒为 `TABLE_CARD_DEFAULT_SIZE`**——表格不像图片那样按
       原始比例算尺寸，它是一张固定形状的卡片。
    2. **`positions` 的键写死 `workflow`**，而 `find_free_position` 传的是
       **当前 mode**。两者并不一致：自由画布下建表格，位置算在
       自由画布、却写进 workflow 键。改成 `[canvas["mode"]]` 就会改变行为。
    3. **`title` 用 `opts.title?.trim()` 的真值判**：空白串、
       `None`、非字符串**都不写这个键**（`data` 里没有 `title`，不是 `title: null`）。
    4. **`data` 里只有 `tablePath`（+ 可能有的 title），没有 `assetId`**——表格不碰 vault。

    `node_id` / `time` 是给测试用的接缝。
    """
    if not is_truthy(position):
        # `!position` 是 **JS 真值**：`{}` 在 JS 里是真 → 照用；在 Python 里是假 →
        # 会被吞掉并自己算一个位置。判据借 `is_truthy`（见模块头的 Why 注释）。
        position = find_free_position(
            canvas["nodes"], canvas["mode"], TABLE_CARD_DEFAULT_SIZE
        )

    data: dict[str, Any] = {"tablePath": table_path}
    # `opts.title?.trim()` 的真值判——BOM-only 标题不写这个键。
    trimmed_title = trim_text(title) if isinstance(title, str) else ""
    if trimmed_title:
        data["title"] = trimmed_title

    new_node: dict[str, Any] = {
        "id": str(uuid.uuid4()) if node_id is None else node_id,
        "type": TABLE_NODE_TYPE,
        "positions": {CANVAS_MODE_WORKFLOW: position},
        "size": dict(TABLE_CARD_DEFAULT_SIZE),
        "data": data,
    }

    updated_canvas = add_node(canvas, new_node)  # type: ignore[arg-type]
    with_edges = add_derivation_edges(updated_canvas, new_node["id"], source_node_ids, time)
    return {
        "canvas": with_edges["canvas"],
        "node": new_node,
        "addedEdges": with_edges["addedEdges"],
    }


# ── 改：定位既有表格节点 ──────────────────────────────────────


def resolve_table_target(canvas: Mapping[str, Any], node_id: Any) -> dict[str, Any]:
    """找出要替换的那张表的节点与它的 `tablePath`。

    三格拒绝，**顺序与状态码固定**（前两格决定了客户端该往哪个方向改）：

    1. 节点不在画布上 → `TableNodeNotFoundError`（404）；
    2. 节点在但不是表格 → `NotATableNodeError`（400）——分成两类
       是为了让 MCP 层分清"工具用错了"与"节点没了"；
    3. 节点是表格但没有 `tablePath` → `TableNodeMissingPathError`（404）。

    **第 4 格（`columns` 空 → 400）不在这里**：它判的是入参而不是节点，
    由调用方紧接着本函数判（顺序固定：先定位节点、再判列）。
    """
    node = None
    for candidate in canvas["nodes"]:
        if isinstance(candidate, Mapping) and candidate.get("id") == node_id:
            node = candidate
            break
    if node is None:
        raise TableNodeNotFoundError(node_id)
    if node.get("type") != TABLE_NODE_TYPE:
        raise NotATableNodeError(node_id, node.get("type"))
    data = node.get("data")
    table_path = data.get("tablePath") if isinstance(data, Mapping) else None
    # `if (!tablePath)`——JS 真值：空串也算"没有"。
    if not table_path:
        raise TableNodeMissingPathError(node_id)
    return {"node": node, "tablePath": table_path}


def now_millis() -> int:
    """`Date.now()` 的等价：epoch **毫秒**。

    单独一个函数是为了给测试留接缝（`tableRevision` 的值不落盘，但它进内存里的节点）。
    """
    return int(time.time() * 1000)


def next_table_node_data(
    node: Mapping[str, Any],
    table_path: str,
    title: Any,
    *,
    now_ms: int | None = None,
) -> dict[str, Any]:
    """换过内容之后这个表格节点的 `data`。

    步骤：把旧 `data` 整个铺开（data 为 null/undefined 时以 `{tablePath}` 兜底）
    → 写入新的 `tablePath` 与当前 `tableRevision` → 标题 `trim()` 后非空才覆盖旧 `title`。

    三处固定语义，改平了会静默错：

    1. **旧 `data` 先整个铺开**（`?? {tablePath}` 只在 data 为 null/undefined 时兜底；
       走到这里时它必然是一个带 `tablePath` 的对象，见 `resolve_table_target`）。
       于是**旧的 `title` 会被带过来**——这正是第 2 条的意义所在。
    2. **`title` 判的是 `?.trim()` 的真值**：`""` / `"   "` / 缺席**一律不动旧值**，
       所以**空标题清不掉已有标题**。这是刻意语义（要改标题只能给一个有内容的标题），
       不是漏写——别"顺手"把它改成 `title is not None`。
    3. **`tableRevision` 是当前毫秒数，照写不特判**：它在
       `constants.TRANSIENT_DATA_KEYS` 里，落盘时由既有的裁剪摘掉。这个函数**不该**
       替裁剪做决定（"这个键写不写"与"这个键存不存"是两件事，见 prune 模块）。
       摘掉之后由读面贴回（`attach_table_revisions`）——否则网关缓存里那份
       裁剪后的画布交出去时，客户端永远看不到这一格。
    """
    data = node.get("data")
    next_data: dict[str, Any] = dict(data) if isinstance(data, Mapping) else {}
    # 键次序保持：tablePath 若是新键，追加在旧键之后；已存在则原地覆盖。
    next_data["tablePath"] = table_path
    next_data[TABLE_REVISION_KEY] = now_millis() if now_ms is None else now_ms
    # `input.title?.trim()` 的真值判——BOM-only 标题**不动旧值**，
    # `strip()` 会拿一个 BOM 把已有标题盖掉。
    trimmed_title = trim_text(title) if isinstance(title, str) else ""
    if trimmed_title:
        next_data["title"] = trimmed_title
    return next_data


def apply_table_node_data(
    canvas: Mapping[str, Any], node_id: Any, data: Mapping[str, Any]
) -> dict[str, Any]:
    """把某个节点的 `data` 换成新的一份，其余键**一个不动**。

    Why 用 `dict(node, data=data)` 而不是重建节点：等价于 `{...node, data: nextData}`
    ——已有的键只换值、**不改位置**，缺的键才追加。Python 的 `dict(node, data=...)`
    语义相同，所以键次序保持不变（`fill_placeholder_node` 对同一件事有长注释）。
    节点 id 找不到时原样返回（调用方刚用它定过位，找不到属于"画布被并发改过"，
    由 `replace_canvas` 的闸去兜）。
    """
    nodes: list[Any] = []
    for node in canvas["nodes"]:
        if isinstance(node, Mapping) and node.get("id") == node_id:
            nodes.append(dict(node, data=dict(data)))
        else:
            nodes.append(node)
    return {**canvas, "nodes": nodes}


def attach_table_revisions(
    canvas: CanvasFile, revisions: Mapping[str, int]
) -> CanvasFile:
    """把服务端内存里记录的 `tableRevision` 贴回表格节点——**读面**这一跳。

    Why 需要它：`tableRevision` 是瞬时键（`constants.TRANSIENT_DATA_KEYS`），
    `prune_canvas_file_for_persist` 落盘前会摘掉它，而网关缓存装的正是**裁剪后**的
    画布（缓存里放的是修复后的画布对象）⇒ 只靠缓存的 GET 永远没有这一格。
    但客户端的重读 effect 判的就是**这一格的变化**
    （`TableNode.tsx` 的重读依赖），没有它，"外部改表后卡面刷新"不成立。
    修订号本身没有持久载体（它只存在于内存），所以：写路径记录
    （`Canvas.replace_table_node_content`）、读路径贴回（本函数）。

    Why 返回副本、**不改入参**：`Canvas.get_canvas` 交出去的就是 `self._cached`
    那一份（同一对象）。就地贴回等于把瞬时键写进缓存——下一次保存的入站画布会带着它，
    "缓存＝盘上那份"这条不变量就破了（`stable_canvas_hash` 判等价时还会多背一条与
    盘面无关的键）。没有可贴的节点时**原样返回**，不白复制一份大画布。

    Why 键是 `tablePath` 而不是节点 id：修订号描述的是**那份 `.htable` 的内容**，
    节点只是引用它。冷加载的节点 id 迁移会换节点 id、
    但 `data.tablePath` 不变——按 id 存会在迁移后失联。

    防御：非表格节点、`data` 不是对象、`tablePath` 不是非空串、记录值不是整数
    （`bool` 是 `int` 的子类，单独挡掉）一律跳过——读面不能因为一格脏记录而崩。
    """
    if not revisions:
        return canvas
    nodes = canvas.get("nodes") if isinstance(canvas, dict) else None
    if not isinstance(nodes, list):
        return canvas
    next_nodes: list[Any] | None = None
    for index, node in enumerate(nodes):
        if not isinstance(node, Mapping) or node.get("type") != TABLE_NODE_TYPE:
            continue
        data = node.get("data")
        if not isinstance(data, Mapping):
            continue
        table_path = data.get("tablePath")
        # `if (!tablePath)` 的 JS 真值判：空串与缺键同一判据（同 `resolve_table_target`）。
        if not isinstance(table_path, str) or not table_path:
            continue
        revision = revisions.get(table_path)
        if isinstance(revision, bool) or not isinstance(revision, int):
            continue
        if data.get(TABLE_REVISION_KEY) == revision:
            continue
        if next_nodes is None:
            next_nodes = list(nodes)
        next_nodes[index] = {**node, "data": {**data, TABLE_REVISION_KEY: revision}}
    if next_nodes is None:
        return canvas
    return {**canvas, "nodes": next_nodes}


def table_document_counts(doc: Mapping[str, Any]) -> tuple[int, int]:
    """回执里的 `{columnCount, rowCount}`。

    Why 从**文档**里数、不数入参：`columns` 缺席时文档是单列空表，
    数入参会把这一格数成 0 列。
    """
    return len(_as_sequence(doc.get("columns"))), len(_as_sequence(doc.get("rows")))


def table_absolute_path(workspace_dir: str | os.PathLike[str], table_path: str) -> str:
    """`.htable` 的绝对路径。

    Why 用 `os.path.join` 而不是 `Path`：`tablePath` 是我们自己拼出来的相对路径
    （`new_table_path`），拼上工作区根即可。
    """
    return os.path.join(os.fspath(workspace_dir), table_path.replace("/", os.sep))


__all__ = [
    "ATTACHMENT_FIELD_TYPE",
    "DEFAULT_COLUMN_TITLE",
    "DEFAULT_FIELD_TYPE",
    "FILTER_MATCH_MODES",
    "FILTER_OPS",
    "NUMBER_FIELD_TYPE",
    "NotATableNodeError",
    "TABLE_DOCUMENT_VERSION",
    "TABLE_FIELD_TYPES",
    "TABLE_FILE_EXTENSION",
    "TABLE_NODE_TYPE",
    "TABLE_ROW_HEIGHTS",
    "TABLES_DIR",
    "TableColumnsRequiredError",
    "TableNodeError",
    "TableNodeMissingPathError",
    "TableNodeNotFoundError",
    "apply_table_node_data",
    "attach_table_revisions",
    "build_table_document",
    "build_table_node",
    "create_empty_document",
    "default_column_width",
    "new_column_id",
    "new_condition_id",
    "new_row_id",
    "new_table_path",
    "next_table_node_data",
    "now_millis",
    "resolve_table_target",
    "serialize_table_document",
    "short_id",
    "table_absolute_path",
    "table_document_counts",
    "write_table_document",
]
