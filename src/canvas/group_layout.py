"""布局内核：把 N 个盒子按它们之间的关系排紧。

**这一层不认识"分组"**：

- 输入是 `[{id, size}] + edges`（边只用来表达"谁依赖谁"）；
- 输出是 `[{id, relX, relY, width, height}] + contentSize`；
- 一处都不读 `parentId` / `type:"group"`——分组的概念只出现在最外面的
  `relayout_group_children`（它取某个组的子节点、调内核、把 `relX/relY` 加上组框
  内边距写回 `positions[mode]`）。

## 三种打包器，三种对齐方式（别统一）

| | 沿主轴 | 沿另一轴 |
|---|---|---|
| `place_grid` | 格子原点 + 间距 | **水平居中于格子**、**垂直贴顶** |
| `place_vertical_linear`（不转置） | 依次紧排 + 间距 | 垂直居中于该行 |
| `place_vertical_layered` | 层原点 + 层间距 | **居中于该层** |

三处各对应一种真实的观感。写成同一个居中规则，每张卡都会歪。

## 数字形状：整数值写成整数

画布文件按字节比对：`24 + (100 - 100) / 2` 会算出 `24.0`，
而 `24.0` 与 `24` 是两个字节序列。所以出口统一过 `_js_number`：
**整数值收成 int，真的半数（`24.5`）原样留着**。
"""

import math
import re
from dataclasses import dataclass
from functools import cmp_to_key
from typing import Any, Callable, Mapping, Sequence

from .node_size import (
    GROUP_NODE_PADDING_BOTTOM,
    GROUP_NODE_PADDING_TOP,
    GROUP_NODE_PADDING_X,
    js_round,
    resolve_node_footprint,
)
from .placement import DEFAULT_WORKFLOW_LAYER_SPACING, DEFAULT_WORKFLOW_NODE_SPACING
from .value_semantics import is_integer, is_truthy, trim_text

# ── 间距 ──────────────────────────────────────────────────────────
#
# 后两个**不是新数字**——它们就是落位那一层的两个常量（都是 100）。
# 三个独立常量合并成一个会让"以后只想调层间距"没法调。保持三份。

GROUP_RELAYOUT_GAP = DEFAULT_WORKFLOW_NODE_SPACING
GROUP_RELAYOUT_VERTICAL_COL_GAP = DEFAULT_WORKFLOW_LAYER_SPACING
GROUP_RELAYOUT_VERTICAL_ROW_GAP = 100

# `Number.parseFloat` 认的那一段前缀（`Number.parseFloat(String(...))`）。
#
# Why 要手写：JS 的 `parseFloat` 取**最长合法前缀**——`"3abc"` 是 3、
# `" 2.5 "` 是 2.5、`"abc"` 是 NaN。Python 的 `float()` 对前两个直接抛。
#
# Why 正则里**没有**前导空白类：数字解析前的空白跳转与 `trim_text` 是
# **同一集 25 个码位**——所以那一跳交给 `trim_text`
# 做，正则只管数字本身。之前这里写的是 Python 的 `\s*`，那个集合与本判据**双向不同**
# （多 `U+001C`-`U+001F` / `U+0085`，少 `U+FEFF`）：NEL 开头的数字串会被解析成数，
# 而按本判据是 NaN（`U+0085` 不在那 25 个码位里）。
_JS_PARSE_FLOAT_PREFIX = re.compile(
    r"^[+-]?(?:Infinity|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)"
)


@dataclass(frozen=True)
class Tile:
    """`packTilesIntoGrid` 眼里的"一块"：一个宽高，和一个"请把我摆到 (x, y)"。

    形状是 `{ width, height }` ＋ 一个 `place(originX, originY)` 回调——
    回调自己知道要把哪几个子节点平移多少。用回调而不是在数据里带上子节点，
    是因为**只有调用方知道这一块里装的是什么**（工作流分量、还是孤立节点的网格）。
    """

    width: float
    height: float
    place: Callable[[float, float], None]


# `Number.isInteger` 的等价物——**问的是值，不是类型**。住在 `value_semantics`
# （与 `is_truthy` 一家），因为同族的坑不止这一处。那个 Why 是真跑抓出来的：
# 泳道号是 `(min + max) / 2` 算出来的，`(0+0)/2` 在 JS 里算整数、在 Python 里是 float。


def _js_number(value: float) -> float:
    """JS 那样的数字：**整数值就是 int**。（见模块 docstring 最后一段）

    只处理"算出来是整数值"的那些（`/2` 的产物）；真的半数原样留着。
    """
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _js_parse_float(value: Any) -> float | None:
    """`Number.parseFloat(String(value))` 的近似。解析不出来回 `None`（JS 那边是 NaN）。

    ⚠️ **一处记录过的差异**：JS 会先 `String(value)`，于是 `[1]` 会变成 `"1"`、
    解析出 `1`。我们**不做这种强转**——数组/对象/布尔一律回 `None`。
    影响面：`data.params.order` 只有在被手改成数组时才有区别，而我们自己只写字符串。
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        # 前导空白先按 JS 的 StrWhiteSpace 跳掉（`parseFloat` 的第一件事），再取数字前缀。
        match = _JS_PARSE_FLOAT_PREFIX.match(trim_text(value))
        if match is None:
            return None
        number = float(match.group(0))
    else:
        return None
    return number if math.isfinite(number) else None


class _JsUndefined:
    """JS 的 `undefined`。本模块只用来给"取不到"一个**与 `null` 不同**的名字。"""

    __slots__ = ()

    def __repr__(self) -> str:  # pragma: no cover —— 只为人读报错
        return "undefined"


UNDEFINED = _JsUndefined()


def _js_property_key(key: Any) -> str:
    """属性名：JS 的对象键**永远是字符串**（`obj[undefined]` 是 `obj["undefined"]`）。

    `canvas.mode` 缺键那一格真的会发生（真跑现场），所以键不能直接拿
    `None` 去查——`positions.get(None)` 与 `positions["undefined"]` 不是同一格。
    """
    if key is None:
        return "null"
    if key is UNDEFINED:
        return "undefined"
    if isinstance(key, bool):
        return "true" if key else "false"
    if isinstance(key, float) and key.is_integer():
        return str(int(key))
    return str(key)


# "数组下标样"的键：规范十进制串（`"0"` / `"12"` 是，`"01"` / `"-1"` / `"1.0"` 不是）。
# 与 `plugin_storage` 的数组下标样键枚举那条是同一个口径。
_ARRAY_INDEX_RE = re.compile(r"^(?:0|[1-9][0-9]*)$")


def _js_member(target: Any, key: Any) -> Any:
    """`target?.[key]`：**任何值上都能写**，取不到回 `UNDEFINED`。

    三条 JS 规则，缺一条就会在脏输入上分岔：

    - **对象**（我们这边的 `Mapping`）：键在就是值（**值是 `null` 也算在**），不在就是
      `undefined`；
    - **数组**：键是"规范数字串"时按下标取——`[1,2,3]["0"]` 在 JS 里是 `1`（属性名先
      `ToString` 再查，数字下标与字符串下标是同一格）。`readGroupSize` 的输入集里
      真的有一格是 `sizes: [1,2,3]` + `mode: "0"`；
    - **别的**（数字 / 布尔 / 字符串 / `null`）：一律 `undefined`（`(0).width` 也是）。

    Why 不是 `target.get(key)`：`read_group_size` 会**原样**回出 `sizes[mode]` 记的
    东西（见那条 docstring），于是调用方拿到手的可能是 `0` / `""` / `{}` / 数组。
    JS 那边 `.width` 长在任何值上（取不到就是 `undefined`），Python 的直接成员访问
    会当场 `AttributeError`。

    Why 与 `group_ops` 那一份各留一条：本模块被 `group_ops` import，反过来 import 成环。
    十来行的取值访问器不值得为它开第三个模块（与 `incremental_layout._mode_position`
    那条同一条判据）。
    """
    if isinstance(target, Mapping):
        return target.get(_js_property_key(key), UNDEFINED)
    if isinstance(target, (list, tuple)) and isinstance(key, str):
        if _ARRAY_INDEX_RE.match(key) is not None:
            index = int(key)
            if index < len(target):
                return target[index]
    return UNDEFINED


def _js_nullish(value: Any) -> bool:
    """`??` 挡的那两个值：`null` 与 `undefined`。**别的都不挡**（`0` / `""` / `{}`）。"""
    return value is None or value is UNDEFINED


def _js_strict_equal(left: Any, right: Any) -> bool:
    """`===`。Why 不用 Python 的 `==`：`True == 1` 在那一边是**真**，在 JS 里是假。

    差别只在一格上现形（`sizes[mode].width` 被手改成 `true`），但那一格正是本函数
    存在的理由：判"尺寸变了没有"要是把 `true` 与 `1` 当成同一个，重排就会被跳过。
    """
    if isinstance(left, bool) != isinstance(right, bool):
        return False
    return left == right


def read_group_size(node: Mapping[str, Any], mode: Any) -> Any:
    """组在某个模式下记录的尺寸。（`readGroupSize`）

    判据：取 `sizes` 里以 `mode` 为键的那一格；该格为 `null` / `undefined` 时才回落到
    `size`，其余值（含 `0` / `""` / `{}`）原样返回。

    ⚠️ **`??` 只挡 `null` / `undefined`**——`sizes[mode]` **记的是 `0` 也回 `0`**，
    不会掉到 `node.size`。这一条之前抄反过（写成"是不是字典"的类型判），后果不只是
    这一个函数的返回值：`reconcileGroupGeometryForMode` 那边 `if (!groupSize) continue`
    会因此**跳过整个重排**，而我们却拿 `node.size` 把一个本该不动的组框**改写**了
    （真跑现场）。

    所以本函数回的是**记的那个值本身**，类型不定（字典 / `0` / `""` / `{}` / 数组
    都可能），**不是** `dict | None`。调用方一律按值语义处理它：

    - 判"有没有"用 `not is_truthy(x)`（`!groupSize`），**不是** `is None`；
    - 取 `.width` / `.height` 走 `_js_member`，**不是** 直接下标。

    两种"没有"（`null` 与 `undefined`）都归一成 `None`——调用方在两格上的行为一致
    （`??` 把两者合流），这也是 `readGroupSize` 唯一被读的地方。

    **没有第三级兜底**——与 `resolve_node_footprint` 刻意不同：那个会一路落到
    "按类型的默认表"，这个只回答"组自己记的是多少"。
    """
    per_mode = _js_member(node.get("sizes"), mode)
    if not _js_nullish(per_mode):
        return per_mode
    size = node.get("size")
    return None if _js_nullish(size) else size


def resolve_child_size(node: Mapping[str, Any], mode: str) -> dict[str, Any]:
    """子节点在当前模式下占多大。（`resolveChildSize`）

    这一层是 `resolve_node_footprint(child, mode)` 的一行别名。**没有单开一个实现**：
    别名不携带任何判据，多一层只是让"这个尺寸是怎么来的"多绕一次
    （与 4a 里省掉的那次重复读同一个理由）。
    """
    return resolve_node_footprint(node, mode)


def pick_grid_cols(count: int) -> int:
    """网格列数：`max(1, round(sqrt(n)))`。（`pickGridCols`）

    ⚠️ **`n = 2` 得到的是 1 列**（√2≈1.41 舍到 1）——"两个节点"是**竖着**排的。
    这一格是整个网格布局最容易想当然的地方。

    Why 用 `js_round` 而不是 Python 的 `round`：后者是银行家舍入，
    `round(2.5) == 2`。整数的平方根不会恰好落在 `.5` 上，所以两条路**目前**同结果
    ——但那是运气，不是判据（与 `node_size.js_round` 的 docstring 同一条理由）。
    """
    if count < 0:
        # 防御：负数开方得到 NaN、`max(1, NaN)` 还是 NaN。
        # 我们没有 NaN 这个值可回，回 1（"一列"）总比回 NaN 强。调用方传的是长度，
        # 走不到这里。
        return 1
    return max(1, js_round(math.sqrt(count)))


def place_grid(
    children: Sequence[Mapping[str, Any]],
    cols: int,
    cell: Mapping[str, float],
    gap: float,
) -> dict[str, Any]:
    """把子节点码进一个 `cols` 列的网格。（`placeGrid`）

    三条细节：

    - **目标格子是调用方给的 `cell`**，不是"子节点的最大宽高"——内容宽度按
      `cols * cell.width + (cols-1) * gap` 算。子节点比格子窄时留白留在右边，
      不缩格子（组框因此不会随某个窄卡片忽宽忽窄）。
    - **行高取该行最高的那个**，行与行之间才加 `gap`（最后一行后面不加）。
    - **格子内水平居中、垂直贴顶**：`relX = cellX + (cell.width - w)/2`，而
      `relY = rowYs[row]`。这一条与另外两个打包器都不一样，别统一。

    空表回 `{children: [], contentSize: {0, 0}}`——**不是**按 `cols` 算一个空网格。
    """
    placed: list[dict[str, Any]] = []
    if not children:
        return {"children": placed, "contentSize": {"width": 0, "height": 0}}
    # 防御：除零会得到 Infinity。调用方传的是 `pick_grid_cols` 的产物。
    safe_cols = max(1, cols)
    row_count = math.ceil(len(children) / safe_cols)
    row_heights = [0.0] * row_count
    for index, child in enumerate(children):
        row = index // safe_cols
        row_heights[row] = max(row_heights[row], child["size"]["height"])
    row_ys: list[float] = [0.0] * row_count
    cursor = 0.0
    for row in range(row_count):
        row_ys[row] = cursor
        cursor += row_heights[row] + (gap if row < row_count - 1 else 0)
    total_height = cursor
    for index, child in enumerate(children):
        row = index // safe_cols
        col = index % safe_cols
        cell_x = col * (cell["width"] + gap)
        width = child["size"]["width"]
        placed.append(
            {
                "id": child["id"],
                "relX": _js_number(cell_x + (cell["width"] - width) / 2),
                "relY": _js_number(row_ys[row]),
                "width": width,
                "height": child["size"]["height"],
            }
        )
    return {
        "children": placed,
        "contentSize": {
            "width": _js_number(safe_cols * cell["width"] + (safe_cols - 1) * gap),
            "height": _js_number(total_height),
        },
    }


def place_vertical_linear(
    children: Sequence[Mapping[str, Any]], gap: float, transpose: bool = False
) -> dict[str, Any]:
    """一行或一列，**沿主轴居中**。（`placeVerticalLinear`）

    | `transpose` | 形状 | 主轴 | 另一轴 |
    |---|---|---|---|
    | 假（默认） | **一行** | x 依次紧排 | 垂直居中于该行（行高取最高） |
    | 真 | **一列** | y 依次紧排 | 水平居中于该列（列宽取最宽） |

    尾随间距要去掉（`cursor - gap`），否则每一行/列尾部都白留一个 `gap`。
    空表两个方向都回 `{0, 0}`。
    """
    placed: list[dict[str, Any]] = []
    if transpose:
        col_width = max((child["size"]["width"] for child in children), default=0)
        cursor = 0.0
        for child in children:
            width = child["size"]["width"]
            placed.append(
                {
                    "id": child["id"],
                    "relX": _js_number((col_width - width) / 2),
                    "relY": _js_number(cursor),
                    "width": width,
                    "height": child["size"]["height"],
                }
            )
            cursor += child["size"]["height"] + gap
        total_height = cursor - (gap if children else 0)
        return {
            "children": placed,
            "contentSize": {
                "width": _js_number(col_width),
                "height": _js_number(max(0, total_height)),
            },
        }
    row_height = max((child["size"]["height"] for child in children), default=0)
    cursor = 0.0
    for child in children:
        height = child["size"]["height"]
        placed.append(
            {
                "id": child["id"],
                "relX": _js_number(cursor),
                "relY": _js_number((row_height - height) / 2),
                "width": child["size"]["width"],
                "height": height,
            }
        )
        cursor += child["size"]["width"] + gap
    total_width = cursor - (gap if children else 0)
    return {
        "children": placed,
        "contentSize": {
            "width": _js_number(max(0, total_width)),
            "height": _js_number(row_height),
        },
    }


def place_vertical_layered(
    children: Sequence[Mapping[str, Any]],
    edges: Sequence[Mapping[str, Any]],
    col_gap: float,
    row_gap: float,
    transpose: bool = False,
) -> dict[str, Any]:
    """按依赖分层：**层**沿主轴推进，**泳道**在层里错开。（`placeVerticalLayered`）

    四步：

    1. **Kahn 拓扑分层**算出每个节点的 `depth`。
       图里有环 → 队列耗尽 → **退回线性**（间距取 `colGap`），
       不是死循环、也不是"剩下的节点没位置"。
    2. **泳道分配**：后序 DFS，叶子按访问顺序拿整数泳道号；
       一个节点的泳道号是它所有子节点泳道号的**中点**——**可以是小数**
       （菱形依赖的父节点就落在两条泳道之间）。
    3. 层高/泳道宽各取该层/该泳道的最大值，外加 `colGap` / `rowGap`。
    4. 落位：**层方向居中于该层**，泳道方向取泳道原点；泳道号是小数时在两条泳道
       原点之间**线性插值**。

    ⚠️ 与 `place_grid_clustered` 的一处**刻意不同**：这里的 `innerEdges` 只判
    "两端都在组内"，**不过滤自环**。一条自环会把入度永远压在 1，
    于是整组退化成线性；而 `place_grid_clustered` 那边是过滤掉的。
    两处都保持，别统一。

    `transpose` 把两个轴对调：层沿 y 推进、泳道沿 x 铺开。
    """
    order_index = {child["id"]: index for index, child in enumerate(children)}
    ids = {child["id"] for child in children}
    inner_edges = [
        edge
        for edge in edges
        if edge.get("source") in ids and edge.get("target") in ids
    ]
    adj: dict[str, list[str]] = {child_id: [] for child_id in ids}
    in_degree: dict[str, int] = {child_id: 0 for child_id in ids}
    for edge in inner_edges:
        targets = adj.get(edge["source"])
        if targets is None:
            continue
        if edge["target"] not in targets:
            targets.append(edge["target"])
            in_degree[edge["target"]] = in_degree.get(edge["target"], 0) + 1
    for targets in adj.values():
        targets.sort(key=lambda target: order_index.get(target, 0))

    depth: dict[str, int] = {}
    remaining = dict(in_degree)
    queue = [child["id"] for child in children if remaining.get(child["id"], 0) == 0]
    for node_id in queue:
        depth[node_id] = 0
    visited = 0
    while queue:
        current = queue.pop(0)
        visited += 1
        current_depth = depth.get(current, 0)
        for target in adj.get(current, []):
            depth[target] = max(depth.get(target, 0), current_depth + 1)
            left = remaining.get(target, 0) - 1
            remaining[target] = left
            if left == 0:
                queue.append(target)
    if visited < len(children):
        # 有环：退回线性。间距取 **colGap**（不是 rowGap）。
        return place_vertical_linear(
            children, row_gap if transpose else col_gap, transpose
        )

    # ── 泳道分配（后序 DFS）──────────────────────────────────────
    row_index: dict[str, float] = {}
    visited_ids: set[str] = set()
    cursor = 0

    def assign(node_id: str) -> None:
        nonlocal cursor
        if node_id in visited_ids:
            return
        visited_ids.add(node_id)
        all_children = adj.get(node_id, [])
        unvisited = [target for target in all_children if target not in visited_ids]
        for target in unvisited:
            assign(target)
        if not all_children or not unvisited:
            row_index[node_id] = cursor
            cursor += 1
            return
        known = [
            row_index[target] for target in all_children if target in row_index
        ]
        if not known:
            row_index[node_id] = cursor
            cursor += 1
            return
        # 中点——**可以是 x.5**，落位那一侧按插值处理。
        row_index[node_id] = (min(known) + max(known)) / 2

    for child in children:
        if in_degree.get(child["id"], 0) == 0:
            assign(child["id"])
    for child in children:
        assign(child["id"])

    layer_size_of = (
        (lambda c: c["size"]["height"]) if transpose else (lambda c: c["size"]["width"])
    )
    lane_size_of = (
        (lambda c: c["size"]["width"]) if transpose else (lambda c: c["size"]["height"])
    )
    layer_count = max((depth.get(child["id"], 0) for child in children), default=0) + 1
    layer_extents = [0.0] * layer_count
    for child in children:
        layer = depth.get(child["id"], 0)
        layer_extents[layer] = max(layer_extents[layer], layer_size_of(child))
    layer_origins: list[float] = [0.0] * layer_count
    accumulated = 0.0
    for layer in range(layer_count):
        layer_origins[layer] = accumulated
        accumulated += layer_extents[layer] + (col_gap if layer < layer_count - 1 else 0)
    total_layer = (
        layer_origins[layer_count - 1] + layer_extents[layer_count - 1]
        if layer_count > 0
        else 0
    )

    lane_count = max(1, cursor)
    lane_extents = [0.0] * lane_count
    for child in children:
        lane = row_index.get(child["id"], 0)
        # `Number.isInteger(r)`——**整数值**就算整数泳道（见 `_is_js_integer`）。
        if is_integer(lane) and 0 <= lane < lane_count:
            lane_extents[int(lane)] = max(lane_extents[int(lane)], lane_size_of(child))
    fallback_lane = max((lane_size_of(child) for child in children), default=0)
    for index in range(lane_count):
        if lane_extents[index] == 0:
            lane_extents[index] = fallback_lane
    lane_origins: list[float] = [0.0] * lane_count
    accumulated = 0.0
    for index in range(lane_count):
        lane_origins[index] = accumulated
        accumulated += lane_extents[index] + (row_gap if index < lane_count - 1 else 0)
    total_lane = (
        lane_origins[lane_count - 1] + lane_extents[lane_count - 1]
        if lane_count > 0
        else 0
    )

    placed: list[dict[str, Any]] = []
    for child in children:
        layer = depth.get(child["id"], 0)
        lane = row_index.get(child["id"], 0)
        layer_coord = layer_origins[layer] + (layer_extents[layer] - layer_size_of(child)) / 2
        if is_integer(lane):
            clamped = max(0, min(lane_count - 1, int(lane)))
            lane_coord = lane_origins[clamped]
        else:
            low = max(0, min(lane_count - 1, math.floor(lane)))
            high = max(0, min(lane_count - 1, math.ceil(lane)))
            fraction = lane - low
            lane_coord = lane_origins[low] + fraction * (lane_origins[high] - lane_origins[low])
        placed.append(
            {
                "id": child["id"],
                "relX": _js_number(lane_coord if transpose else layer_coord),
                "relY": _js_number(layer_coord if transpose else lane_coord),
                "width": child["size"]["width"],
                "height": child["size"]["height"],
            }
        )
    return {
        "children": placed,
        "contentSize": {
            "width": _js_number(total_lane if transpose else total_layer),
            "height": _js_number(total_layer if transpose else total_lane),
        },
    }


def pack_tiles_into_grid(
    tiles: Sequence[Tile], gap: float, origin_y: float
) -> dict[str, float]:
    """把若干"块"码成网格，并**替你摆好**。（`packTilesIntoGrid`）

    与 `place_grid` 的差别：那一层要求所有子节点一样大（用同一个 `cell`），
    这一层**逐列逐行各取各的最大宽高**——因为每一块是"一整棵工作流分量"，
    宽高差得很远。列宽/行高不齐的话，块与块会叠在一起。

    `origin_y` 只加一次（整个网格的纵向起点），x 从 0 起。
    """
    if not tiles:
        return {"width": 0, "height": 0}
    cols = max(1, js_round(math.sqrt(len(tiles))))
    rows = math.ceil(len(tiles) / cols)
    col_widths = [0.0] * cols
    row_heights = [0.0] * rows
    for index, tile in enumerate(tiles):
        col = index % cols
        row = index // cols
        col_widths[col] = max(col_widths[col], tile.width)
        row_heights[row] = max(row_heights[row], tile.height)
    col_x = [0.0] * cols
    for col in range(1, cols):
        col_x[col] = col_x[col - 1] + col_widths[col - 1] + gap
    row_y = [0.0] * rows
    for row in range(1, rows):
        row_y[row] = row_y[row - 1] + row_heights[row - 1] + gap
    for index, tile in enumerate(tiles):
        col = index % cols
        row = index // cols
        tile.place(col_x[col], origin_y + row_y[row])
    return {
        "width": col_x[cols - 1] + col_widths[cols - 1],
        "height": row_y[rows - 1] + row_heights[rows - 1],
    }


def place_grid_clustered(
    children: Sequence[Mapping[str, Any]],
    edges: Sequence[Mapping[str, Any]],
    cell: Mapping[str, float],
    gap: float,
) -> dict[str, Any]:
    """先按连通性分堆，再决定每堆怎么摆。（`placeGridClustered`）

    分两档：

    - **有内部边的连通分量**（2 个节点以上）→ 每一堆用 `place_vertical_layered`
      排成一条工作流，再把这些"瓦片"用 `pack_tiles_into_grid` 码成网格；
    - **孤立节点**（没有内部边的那些）→ 用 `place_grid` 排成网格，**放在工作流那一档下面**。

    两档之间的间距只在两档都非空时才加（`bothTiers`）——否则底部白留一条缝。

    ⚠️ 这里的 `innerEdges` **过滤自环**（`e.source !== e.target`），
    与 `place_vertical_layered` 刻意不同（见那条 docstring）。
    """
    ids = {child["id"] for child in children}
    inner_edges = [
        edge
        for edge in edges
        if edge.get("source") in ids
        and edge.get("target") in ids
        and edge.get("source") != edge.get("target")
    ]
    if not inner_edges:
        return place_grid(children, pick_grid_cols(len(children)), cell, gap)

    adjacency: dict[str, list[str]] = {child_id: [] for child_id in ids}
    for edge in inner_edges:
        adjacency.get(edge["source"], []).append(edge["target"])
        adjacency.get(edge["target"], []).append(edge["source"])
    by_id = {child["id"]: child for child in children}
    order_index = {child["id"]: index for index, child in enumerate(children)}
    visited: set[str] = set()
    workflow_components: list[list[Mapping[str, Any]]] = []
    discrete: list[Mapping[str, Any]] = []
    for child in children:
        if child["id"] in visited:
            continue
        visited.add(child["id"])
        member_ids: list[str] = []
        queue = [child["id"]]
        while queue:
            current = queue.pop(0)
            member_ids.append(current)
            for neighbour in adjacency.get(current, []):
                if neighbour not in visited:
                    visited.add(neighbour)
                    queue.append(neighbour)
        if len(member_ids) == 1:
            discrete.append(child)
            continue
        member_ids.sort(key=lambda node_id: order_index.get(node_id, 0))
        workflow_components.append([by_id[node_id] for node_id in member_ids])

    placed: list[dict[str, Any]] = []
    tiles: list[Tile] = []
    for members in workflow_components:
        laid = place_vertical_layered(
            members,
            inner_edges,
            GROUP_RELAYOUT_VERTICAL_COL_GAP,
            GROUP_RELAYOUT_VERTICAL_ROW_GAP,
            False,
        )
        laid_children = laid["children"]

        def place(origin_x: float, origin_y: float, laid=laid_children) -> None:
            for item in laid:
                placed.append(
                    {
                        **item,
                        "relX": item["relX"] + origin_x,
                        "relY": item["relY"] + origin_y,
                    }
                )

        tiles.append(
            Tile(
                width=laid["contentSize"]["width"],
                height=laid["contentSize"]["height"],
                place=place,
            )
        )
    workflow_size = pack_tiles_into_grid(tiles, gap, 0)

    discrete_size: dict[str, float] = {"width": 0, "height": 0}
    if discrete:
        discrete_cell = {
            "width": max(child["size"]["width"] for child in discrete),
            "height": max(child["size"]["height"] for child in discrete),
        }
        laid = place_grid(discrete, pick_grid_cols(len(discrete)), discrete_cell, gap)
        origin_y = workflow_size["height"] + gap if workflow_size["height"] > 0 else 0
        for item in laid["children"]:
            placed.append({**item, "relY": item["relY"] + origin_y})
        discrete_size = laid["contentSize"]

    both_tiers = workflow_size["height"] > 0 and len(discrete) > 0
    return {
        "children": placed,
        "contentSize": {
            "width": max(workflow_size["width"], discrete_size["width"]),
            "height": workflow_size["height"]
            + (gap if both_tiers else 0)
            + discrete_size["height"],
        },
    }


def extract_order_value(node: Mapping[str, Any]) -> float | None:
    """节点上写下的"第几个"。（`extractOrderValue`）

    判据：沿 `data` → `params` → `order` 逐级取键；`null` / 缺键 ⇒ 没有；数字原样，
    其余先转字符串再按浮点解析（`parseFloat`）——解析不出有限数也是没有。

    它存在是因为**批量建节点时写下去的就是字符串**（`String(assetIndex)`）：
    排布要先按调用方给的格子顺序，再按位置。

    `null` 与"没有这个键"同一格（`=== void 0 || === null`）。非有限值
    （`"Infinity"` 那种）也不认。
    """
    data = node.get("data")
    if not isinstance(data, Mapping):
        return None
    params = data.get("params")
    if not isinstance(params, Mapping):
        return None
    raw = params.get("order")
    if raw is None:
        return None
    return _js_parse_float(raw)


def sorted_by_row_band(
    raw_children: Sequence[Mapping[str, Any]], mode: str, row_band: float
) -> list[Mapping[str, Any]]:
    """排子节点：**先写下单号，再按 `(y 行带, x)`**。（`sortedByRowBand`）

    三格（顺序保持）：

    - 两个都有下单号 → 按下单号；相同则退回位置比较；
    - **只有一个有** → 有的那个在前（`-1`）；
    - 都没有 → 位置比较。

    位置比较是**两级的**：`|ay - by| > rowBand` 时按 y 排；否则**只比 x**——
    "同一行里抖动的 y 不该改变左右顺序"。行带宽度由调用方给
    （`relayout_group_children` 传 `max(1, 行高 * 0.5)`）。

    缺位置的当 **(0,0)**（`pa?.y ?? 0`），不是"排最后"。

    回的是**新列表**，入参不动。
    """
    def coordinate(item: Mapping[str, Any], axis: str) -> float:
        """`pa?.y ?? 0`——**缺位置与位置是 `null` 同一格**，都当 0。

        Why 要挡一层：`positions[mode]` 是手改坏过的文件里最可能出现脏值的地方。
        直接 `abs(None - 0)` 会当场 `TypeError`，而排布不该因为一个坏节点整个崩掉
        （与 `read_surface._created_sort_key` 那条"容错"同一条判据）。
        """
        position = (item["node"].get("positions") or {}).get(mode)
        if not isinstance(position, Mapping):
            return 0
        value = position.get(axis)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return 0
        return value

    def positional(left: Mapping[str, Any], right: Mapping[str, Any]) -> float:
        left_y = coordinate(left, "y")
        right_y = coordinate(right, "y")
        if abs(left_y - right_y) > row_band:
            return left_y - right_y
        return coordinate(left, "x") - coordinate(right, "x")

    def compare(left: Mapping[str, Any], right: Mapping[str, Any]) -> int:
        left_order = extract_order_value(left["node"])
        right_order = extract_order_value(right["node"])
        if left_order is not None and right_order is None:
            return -1
        if left_order is None and right_order is not None:
            return 1
        if left_order is not None and right_order is not None:
            if left_order != right_order:
                return -1 if left_order < right_order else 1
            return _sign(positional(left, right))
        return _sign(positional(left, right))

    return sorted(raw_children, key=cmp_to_key(compare))


def _sign(value: float) -> int:
    """比较函数的返回：只要符号。"""
    if value > 0:
        return 1
    if value < 0:
        return -1
    return 0


def relayout_group_children(
    canvas: Mapping[str, Any], group_id: str, layout: str | None
) -> dict[str, Any]:
    """把一个组的子节点重排，并把组框收到内容大小。（`relayoutGroupChildren`）

    **这是分组那一层与内核之间唯一的一道缝**：它取 `parentId === group_id` 的子节点、
    调内核、把 `relX/relY` 加上组框内边距写回 `positions[mode]`。

    五处判据：

    1. 组不存在 / 不是组 / 没有子节点 → 原样回，`changed: False`；
    2. `layout` 是 `"vertical"` 或 `"horizontal"` → 走分层（后者转置）；
       **其余一切值（含 `None`）→ 走网格**。注意外层 DTO 只放行
       `grid` / `vertical` 两个值——`"horizontal"` 是
       **内层合法、外层不合法**的那个值，别顺手统一；
    3. 组框尺寸 = 内容尺寸 + 内边距（左/右 24、上 48、下 24）；
    4. **`changed` 的判据里含 `frameMode`**：几何没变但原来是 `"manual"` 时**也要**
       报变过——不给这一格，用户手动摆过的框永远收不了口；
    5. 写回时**把 `frameMode` 刷成 `"auto"`**，并更新 `sizes[mode]` 与旧字段 `size`。

    组的**自己的位置不动**（子节点位置本来就是相对它的）。
    """
    mode = canvas.get("mode")
    group_node = next(
        (node for node in canvas.get("nodes", []) if node.get("id") == group_id), None
    )
    if group_node is None or group_node.get("type") != "group":
        return {"canvas": canvas, "updatedNodes": [], "changed": False}
    raw_children = [
        {"node": node, "size": resolve_child_size(node, mode)}
        for node in canvas.get("nodes", [])
        if node.get("parentId") == group_id
    ]
    if not raw_children:
        return {"canvas": canvas, "updatedNodes": [], "changed": False}

    cell_width = max(item["size"]["width"] for item in raw_children)
    cell_height = max(item["size"]["height"] for item in raw_children)
    cell = {"width": cell_width, "height": cell_height}
    row_band = max(1, cell_height * 0.5)
    children = sorted_by_row_band(raw_children, mode, row_band)
    inputs = [{"id": item["node"]["id"], "size": item["size"]} for item in children]
    if layout in ("vertical", "horizontal"):
        laid = place_vertical_layered(
            inputs,
            canvas.get("edges", []),
            GROUP_RELAYOUT_VERTICAL_COL_GAP,
            GROUP_RELAYOUT_VERTICAL_ROW_GAP,
            layout == "horizontal",
        )
    else:
        laid = place_grid_clustered(inputs, canvas.get("edges", []), cell, GROUP_RELAYOUT_GAP)
    content_size = laid["contentSize"]
    new_group_size = {
        "width": _js_number(content_size["width"] + GROUP_NODE_PADDING_X * 2),
        "height": _js_number(
            content_size["height"] + GROUP_NODE_PADDING_TOP + GROUP_NODE_PADDING_BOTTOM
        ),
    }
    previous_group_size = read_group_size(group_node, mode)
    new_child_positions = {
        item["id"]: {
            "x": _js_number(GROUP_NODE_PADDING_X + item["relX"]),
            "y": _js_number(GROUP_NODE_PADDING_TOP + item["relY"]),
        }
        for item in laid["children"]
    }

    # 判据：`!prevGroupSize || prevGroupSize.width !== …`——
    # 第一项是**真值判**（`0` / `""` 也算"没记尺寸"），后两项是**取成员再全等比**。
    # `read_group_size` 现在会原样回出 `0` / `{}` / 数组，所以两处都不能走 Python 的
    # 直接写法（`is None` 会漏掉 `0`；`.get(...)` 会在非字典上 `AttributeError`）。
    changed = (
        not is_truthy(previous_group_size)
        or not _js_strict_equal(
            _js_member(previous_group_size, "width"), new_group_size["width"]
        )
        or not _js_strict_equal(
            _js_member(previous_group_size, "height"), new_group_size["height"]
        )
    )
    if not changed:
        for item in children:
            wanted = new_child_positions.get(item["node"]["id"])
            current = (item["node"].get("positions") or {}).get(mode)
            if (
                wanted is None
                or not isinstance(current, Mapping)
                or current.get("x") != wanted["x"]
                or current.get("y") != wanted["y"]
            ):
                changed = True
                break
    if not changed and read_group_frame_mode(group_node) == "manual":
        changed = True
    if not changed:
        return {"canvas": canvas, "updatedNodes": [], "changed": False}

    updated_children: list[dict[str, Any]] = []
    next_nodes: list[dict[str, Any]] = []
    for node in canvas.get("nodes", []):
        if node.get("id") == group_id:
            next_node = {
                **node,
                "positions": {**(node.get("positions") or {})},
                "sizes": {**(node.get("sizes") or {}), mode: new_group_size},
                "size": new_group_size,
                "data": {**(node.get("data") or {}), "frameMode": "auto"},
            }
            next_nodes.append(next_node)
            continue
        wanted = new_child_positions.get(node.get("id"))
        if wanted is None:
            next_nodes.append(node)
            continue
        updated = {
            **node,
            "positions": {**(node.get("positions") or {}), mode: wanted},
        }
        updated_children.append(updated)
        next_nodes.append(updated)
    group_out = next(
        (node for node in next_nodes if node.get("id") == group_id), None
    )
    updated_nodes = [group_out, *updated_children] if group_out is not None else updated_children
    next_canvas: dict[str, Any] = {**canvas, "nodes": next_nodes}
    # 这里写的是 `edges: canvas.edges`——**原样带回，不是补一个空表**。
    # 输入没有这个键时，补 `[]` 就是往画布里发明一个凭空多出来的键
    # （画布文件是按字节比对的，"字段缺失 ≠ 值为 null"是本项目的立身约定）。
    if "edges" in canvas:
        next_canvas["edges"] = canvas["edges"]
    return {
        "canvas": next_canvas,
        "updatedNodes": updated_nodes,
        "changed": True,
    }


def read_group_frame_mode(node: Mapping[str, Any]) -> str:
    """`data.frameMode`；只有写死的 `"manual"` 才算手动。（`readGroupFrameMode`）

    Why 公开（首修）：它在两侧都要用——`relayout_group_children` 里判"要不要重排"，
    `group_ops` 里判"框和子节点脱开时要不要重算包围盒"。**私有名会让第二处只能再抄一份**
    （与 `_js_round` → `js_round` 同一个理由：第三份同名实现不该再抄）。
    """
    data = node.get("data")
    raw = data.get("frameMode") if isinstance(data, Mapping) else None
    return "manual" if raw == "manual" else "auto"


__all__ = [
    "GROUP_RELAYOUT_GAP",
    "GROUP_RELAYOUT_VERTICAL_COL_GAP",
    "GROUP_RELAYOUT_VERTICAL_ROW_GAP",
    "Tile",
    "extract_order_value",
    "pack_tiles_into_grid",
    "pick_grid_cols",
    "place_grid",
    "place_grid_clustered",
    "place_vertical_layered",
    "place_vertical_linear",
    "read_group_size",
    "relayout_group_children",
    "resolve_child_size",
    "sorted_by_row_band",
]
