"""分组：把若干节点框成一个组（或并进已有的组），并把几何收口。

本模块提供建组（`group_nodes_in_canvas`）、几何收口（`reconcile_group_geometry_for_mode`）、
播种临时坐标（`seed_missing_positions_for_layout`）、组碰撞避让（`dodge_group_collision`）
与建组后的三趟几何流水线（`run_group_layout_pipeline`）。

## 这是"框组"，不是"槽位组"

组是一个 `type:"group"` 的**节点**，子节点靠 **`parentId`** 挂在它下面、坐标**相对组**。
另一套是 `groupId` 的"多图槽位组"（`slot_group.py`）——**两套共用画布，不共用代码**
（建组逻辑一次都没读节点上的 `groupId`）。

## 全纯函数

进画布出画布：不碰路由、不落盘、不发广播。落盘与广播在 `service.py` / 路由那一层。

## 两处"看着可以统一、其实不能"

1. **`manual` 帧只扩不缩**：用户手动摆过的框，孩子缩回去了框也不缩；
   `auto` 帧则一律收到"孩子包围盒 + 内边距"。
2. **CREATE 与 MERGE 是两条路**：CREATE 造一个新组节点、把孩子收进去；
   MERGE 拿选中的**第一个**组当靶子、把其余组**解散**、把外面的节点**认领**进来，
   并用 `dx/dy` **平移**已有的孩子（不是重排）。
"""

import logging
import math
import re
import uuid
from typing import Any, Callable, Mapping, Sequence

from .errors import CanvasError
# `Number(str)` 的规则（形状表 + 空白口径 + 三个非十进制前缀）。**只有一份**：
# 本模块与其他两处端口共用同一份"什么算合法数字字面量"的定义。
#
# ⚠️ **走模块属性调用**（`number_parse_rule.number_from_string(...)`），不把函数名
# 绑到本模块：绑过来之后，"规则只有一处"这件事就只对**导入那一刻**成立——
# 换掉 `number_parse` 里那个函数，本模块这份绑定还指着旧的（`test_number_parse_shared_rule.py`
# 的哨兵用例当场抓到过这一格）。走模块属性 = 三处永远看同一个名字。
from . import number_parse as number_parse_rule
from .number_parse import NUMBER_LITERAL_RE
from .group_layout import (
    read_group_frame_mode,
    read_group_size,
    relayout_group_children,
)
from .incremental_layout import find_free_position
from .node_size import (
    GROUP_NODE_PADDING_BOTTOM,
    GROUP_NODE_PADDING_TOP,
    GROUP_NODE_PADDING_X,
    default_node_size_for_type,
    js_round,
    resolve_node_footprint,
)
from .placement import (
    DEFAULT_MAX_DERIVED_COLLISION_SHIFT,
    find_free_position_from_anchor,
)

logger = logging.getLogger(__name__)
from .text_units import slice_text, utf16_length
from .value_semantics import is_integer, is_truthy, trim_text

# ── 常量 ──────────────────────────────────────────────────────────

GROUP_NODE_PREFIX = "group-"
# 组节点的 z 序：**负数**，排在所有内容之后（画布节点里的一个固定层级）。
GROUP_Z_INDEX = -100
# 标签的**码元**上限（不是码点数——见 `_slice_js_units`）。
GROUP_LABEL_MAX_LENGTH = 40

GROUP_NODE_TYPE = "group"

# 播种临时坐标时的格子间距。**与那两个 relayout 间距不是一回事**：
# 这一处是固定写死的 24。
SEED_GRID_GAP = 24

# `incomplete-positions` 那条结构化错误的 code。
INCOMPLETE_POSITIONS_CODE = "incomplete-positions"
# `incomplete-sizes`：参与者**一个可用尺寸都没有**时那条结构化错误的 code。
INCOMPLETE_SIZES_CODE = "incomplete-sizes"

# 被跳过的两种原因。
SKIP_UNKNOWN = "unknown"
SKIP_ALREADY_GROUPED = "already-grouped"

# 组布局的**外层**合法值（`GROUP_LAYOUT_KINDS`）：只有这两个。
# ⚠️ 内层的 `relayout_group_children` **还认 `"horizontal"`**（且拿它当
# `transpose`）——**内层合法、外层不合法**。这正是最容易被"顺手统一"掉的那类：
# 把 `horizontal` 补进这个元组，"看起来更一致"，实际是把 DTO 放开到外层没收的值。
GROUP_LAYOUT_KINDS: tuple[str, ...] = ("grid", "vertical")


# ── 几何尺寸判据 ──────────────────────────────────────────────────────
#
# 包围盒与帧收口要节点**记录的** `size`：宽高必须是有限正数。解析分两级：
#
# 1. **缺键 / `null`** → 按节点类型走 `default_node_size_for_type` 兜底——文本节点
#    经 `build_media_node` 落盘不带 `size` 键，真机靠这个兜底才分得成组（产品的
#    真实行为，不是补丁）。
# 2. **存在但不可用**（非对象 / 宽高不是数字、非有限、≤0、布尔）→ 跳过并记
#    warning，不替它编一个默认框，也不让 `NaN` 流进画布字节。
#
# 一个可用节点都没有时，几何算不出结果：建组/合组给明确失败（`incomplete-sizes`），
# 收口那一趟跳过该组（画布原样保留）。**只有「存在但不可用」会走到这条出口**——
# 缺省已被第一级兜底，坏值不该被静默当成某个像样的框。
#
# ⚠️ 与 `group_layout` 里那几个同名的小工具有意各留一份：那个模块被本模块 import，
# 反过来 import 成环（与 `incremental_layout._mode_position` 那条同一条理由）。


class _JsUndefined:
    """JS 的 `undefined`。**与 `None`（JS 的 `null`）不是一回事**：

    `5 + undefined` 是 `NaN`，而 `5 + null` 是 `5`；`Number(undefined)` 是 `NaN`，
    `Number(null)` 是 `0`。JS 这一族里两格都会碰到（`size` 缺键 vs `size: null`）。
    """

    __slots__ = ()

    def __repr__(self) -> str:  # pragma: no cover —— 只为人读报错
        return "undefined"


_UNDEFINED = _JsUndefined()

# "数组下标样"的键：规范十进制串（`"0"` / `"12"` 是，`"01"` / `"-1"` / `"1.0"` 不是）。
_ARRAY_INDEX_RE = re.compile(r"^(?:0|[1-9][0-9]*)$")

# `Number(str)` 认的整个串（**比 `parseFloat` 严**：`"5abc"` 两边都拒，但 `"5 "` 这边拒、
# `parseFloat` 收 5）。`Infinity` 单列，因为 `Number("Infinity")` 是无穷而不是 NaN。
#
# ⚠️ 形状表**本体已搬到 `canvas/number_parse.py`**（那条规则之前是
# 三份端口各维护一份，`gateway_telemetry` 那份就是这么漂掉的）。这里留住
# `_JS_NUMBER_RE` 这个名字是**兼容别名**——`node_size.py` 的注释还指着它。
_JS_NUMBER_RE = NUMBER_LITERAL_RE


def _js_property_key(key: Any) -> str:
    """属性名：JS 的对象键**永远是字符串**（`obj[undefined]` 是 `obj["undefined"]`）。

    `canvas.mode` 缺键那一格真的会发生——键不能直接拿 `None` 去查：
    `positions.get(None)` 与 JS 的 `positions["undefined"]` 不是同一格，
    而写出来的是画布文件的**字节**。
    """
    if key is None:
        return "null"
    if key is _UNDEFINED:
        return "undefined"
    if isinstance(key, bool):
        return "true" if key else "false"
    if isinstance(key, float) and key.is_integer():
        return str(int(key))
    return str(key)


def _js_read_mode(container: Mapping[str, Any]) -> Any:
    """`container.mode`——**缺键回哨兵，不回 `None`**。

    Why 不能写 `container.get("mode")`：`undefined` 与 `null` 在这里**分岔**——
    JS 的 `positions[undefined]` 查的是 `"undefined"` 这个键，`positions[null]` 查的是
    `"null"`。两者都要落到**画布文件的字节**上（一份缺 `mode` 的画布，
    播出来的坐标挂在 `"undefined"` 键下面）。`dict.get` 把两者都回 `None`，
    等于把这一格抹平。

    出网的地方（结构化错误体里的 `mode`）再走 `_js_nullish_value` 归一成 `None`
    ——那是**已声明的等价**（`undefined` 与我们这边的"没有值"同一格）。
    """
    return container.get("mode", _UNDEFINED)


def _js_nullish_value(value: Any) -> Any:
    """把哨兵归一成 `None`。**只用在进 JSON / 回给调用方的地方。**"""
    return None if value is _UNDEFINED else value


def _js_member(target: Any, key: Any) -> Any:
    """`target?.[key]`：**任何值上都能写**，取不到回 `_UNDEFINED`。

    三条规则，缺一条就会在脏输入上分岔：

    - **对象**（`Mapping`）：键在就是值（**值是 `null` 也算在**），不在就是 `undefined`；
    - **数组**：键是"规范数字串"时按下标取——`[1,2,3]["0"]` 在 JS 里是 `1`
      （属性名先 `ToString` 再查，数字下标与字符串下标是同一格）；
    - **别的**（数字 / 布尔 / 字符串 / `null`）：一律 `undefined`（`(0).width` 也是）。
    """
    if isinstance(target, Mapping):
        return target.get(_js_property_key(key), _UNDEFINED)
    if isinstance(target, (list, tuple)) and isinstance(key, str):
        if _ARRAY_INDEX_RE.match(key) is not None:
            index = int(key)
            if index < len(target):
                return target[index]
    return _UNDEFINED


def _js_to_string(value: Any) -> str:
    """`String(value)`——`+` 的字符串那一半。

    数组按 `join(",")`（`String([1,2])` 是 `"1,2"`、`String([])` 是 `""`）、
    对象一律 `"[object Object]"`（本模块碰不到带自定义 `toString` 的东西）。
    数字按 JS 的十进制写法：`1.0` 写成 `"1"`、`NaN` 写成 `"NaN"`。
    """
    if isinstance(value, str):
        return value
    if value is _UNDEFINED:
        return "undefined"
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "Infinity" if value > 0 else "-Infinity"
        if value.is_integer():
            return str(int(value))
        return repr(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, (list, tuple)):
        return ",".join(_js_to_string(item) for item in value)
    return "[object Object]"


def _js_to_number(value: Any) -> float:
    """`Number(value)`——`Math.max` / `Math.min` / 算术运算符对参数做的就是它。

    四格逐一对齐：`undefined` → `NaN`、`null` → `0`、布尔 → `0/1`、字符串按**整个串**解析
    （`"510"` 与 `" 510 "` 是 `510`，`"5abc"` 是 `NaN`、`""` 是 `0`）。
    数组/对象先过 `String()` 再解析（`Number([])` 是 `0`、`Number([5])` 是 `5`）。

    ## 字符串那一步走共享规则

    之前这里自己写着 `trim_text` + 整串形状闸，与 `server/app.py._js_number`、
    `canvas/gateway_telemetry._js_number` 各一份"什么算合法数字字面量"。现在
    **"串 → 数"这一步只有一份**（`canvas/number_parse.py`），本函数只包装：
    出口折成 `math.nan`、非标量走 `String()`。

    ⚠️ **合并抹平了一处真分叉**：本仓此前的实现不认 `0x`/`0b`/`0o` 前缀（回 `NaN`），
    而 JS 的 `Number("0x10")` 是 **16**（真跑）——也就是说这一格之前"我们 NaN、JS 16"。
    收进来之后两边一致。**本函数与 `app.py` 那一支仍然不是同一个函数**：出口
    （`nan` vs `None`）与非标量那两支**本来就不同**，只是共用"串 → 数"这一步
    ——分法的理由见 `canvas/number_parse.py` 的模块头。
    """
    if value is _UNDEFINED:
        return math.nan
    if value is None:
        return 0.0
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = number_parse_rule.trim_number_text(value)
        if text is None:
            return math.nan
        number = number_parse_rule.number_from_string(text)
        return math.nan if number is None else number
    return _js_to_number(_js_to_string(value))


def _js_add(left: Any, right: Any) -> Any:
    """JS 的 `+`：**只要有一边是字符串就是拼接**——`5 + "10"` 是 `"510"`（不是 15）。

    这一格是那段算术里最反直觉的一条：一个 `size.width` 被手改成字符串的节点，
    JS 算出的是 `553`（`"510"` 被 `Math.max` 强转回数字）而不是 `15`。
    """
    if isinstance(left, str) or isinstance(right, str):
        return _js_to_string(left) + _js_to_string(right)
    return _js_to_number(left) + _js_to_number(right)


def _js_max(current: float, value: Any) -> float:
    """`Math.max(current, value)`——**`NaN` 会传染**（`Math.max(x, NaN)` 是 `NaN`）。"""
    number = _js_to_number(value)
    if math.isnan(current) or math.isnan(number):
        return math.nan
    return current if current > number else number


def _js_min(current: float, value: Any) -> float:
    """`Math.min(current, value)`。（`NaN` 同样传染）"""
    number = _js_to_number(value)
    if math.isnan(current) or math.isnan(number):
        return math.nan
    return current if current < number else number


def _js_ge(left: Any, right: Any) -> bool:
    """JS 的 `>=`。**`undefined` / `NaN` 参与的比较一律为假**（Python 直写会 `TypeError`）。

    只在"至少有一边是数字"时与 JS 同结果，而本模块的调用点左边都是 `Math.min` 的产物
    ——那一边永远是数字，所以右边是字符串时 JS 走的也是 `ToNumber` 那一条。
    """
    return _js_to_number(left) >= _js_to_number(right)


def _js_gt(left: Any, right: Any) -> bool:
    """JS 的 `>`。同上。"""
    return _js_to_number(left) > _js_to_number(right)


class GroupNodesRefusedError(CanvasError):
    """分组被拒：参与者里有人在**当前模式**下没有坐标。→ 400。

    Why 不复用 `graph_ops.GroupIncompletePositionsError`：那是**解组**那一格的错误。
    两者都是 400、都带 `{code, mode, missingNodeIds}`，但
    **多出来的那个字段不同**——解组给 `availableModes`（这个组在哪些模式里有坐标），
    分组给**可选的** `skippedNodes`（哪些 id 被跳过了、为什么）。合成一个类就得给每
    一格编一个"另一个字段恰好为空"的假值，而那正是本仓库最忌讳的那种说谎。

    Why 住在纯函数层而不是 `errors.py`：这三个字段是 `group_nodes_in_canvas` 回的
    `result["error"]` 原样搬过来的——错误体与产生它的地方放在一起，路由那一层只搬运
    （`graph_ops.ungroup_in_canvas` 与它的错误类是同一种摆法）。

    `skipped_nodes` 允许为空：出网时只在**非空**时把它展开，
    所以"没有可跳过的"与"跳过了两个"必须是可区分的两件事。
    """

    def __init__(
        self,
        error: Mapping[str, Any],
        skipped_nodes: Sequence[Mapping[str, Any]] = (),
    ) -> None:
        self.code = error.get("code") or INCOMPLETE_POSITIONS_CODE
        self.mode = error.get("mode")
        self.missing_node_ids = list(error.get("missingNodeIds") or [])
        # 逐项 `dict(...)` 而不是 `list(...)`：键序是出网字节（`nodeId, reason[, parentId]`），
        # 引擎那边就是按这个顺序造的，别在中途换成别的容器把它搅乱。
        self.skipped_nodes = [dict(item) for item in skipped_nodes]
        super().__init__(
            f"group refused ({self.code}) mode={self.mode} "
            f"missing={len(self.missing_node_ids)} participant(s)"
        )


def _slice_js_units(value: str, limit: int) -> str:
    """按 **UTF-16 码元**切——JS 的 `str.slice(0, n)` 数的就是这个。

    实现搬到 `text_units.slice_text` 了（`slice(0, limit)`）。这里留着这个名字是因为它
    在本模块里读了三次（标签那一条），改名的收益抵不上三处调用点加测试的噪音。
    代理对被切一半那件事在 `text_units` 模块头统一记录。
    """
    return slice_text(value, 0, limit)


def normalize_group_label(label: Any) -> str | None:
    """组标签：trim → 空则没有 → 超长截断。

    规则：非字符串 ⇒ 没有；trim 后为空 ⇒ 没有；长度超过
    `GROUP_LABEL_MAX_LENGTH` ⇒ 按 JS 码元截到该长度，否则原样返回。

    两处 `.length` 都是**码元**（`utf16_length` / `_slice_js_units`）。
    长度**等于** 40 时不截（判据是 `>`）。

    ⚠️ **trim 走 `trim_text` 不走 `str.strip()`**：
    两边去的不是同一批字符，而且是**双向不同**——Python 多去
    `U+001C`-`U+001F` 与 `U+0085`，JS 多去 `U+FEFF`。照 `str.strip()` 走，
    `label="\\ufeff"` 会被写成一个**真的标签**（JS 视为"没有标签"）。
    """
    if not isinstance(label, str):
        return None
    trimmed = trim_text(label)
    if utf16_length(trimmed) == 0:
        return None
    if utf16_length(trimmed) > GROUP_LABEL_MAX_LENGTH:
        return _slice_js_units(trimmed, GROUP_LABEL_MAX_LENGTH)
    return trimmed


def create_group_node_id() -> str:
    """`group-<uuid v4>`。"""
    return f"{GROUP_NODE_PREFIX}{uuid.uuid4()}"


def _usable_size(size: Any) -> tuple[float, float] | None:
    """从节点记录的 `size` 取可用宽高 `(width, height)`；取不到回 `None`。

    判据（全中才算可用）：`size` 是对象、`width`/`height` 是数字（布尔不算）、
    有限、且都大于 0。**本函数不兜默认框**——缺键 / `null` 的兜底由调用方在调用前
    补（见 `compute_group_bounds_from_children` 的解析两级）。
    """
    if not isinstance(size, Mapping):
        return None
    width = size.get("width")
    height = size.get("height")
    if isinstance(width, bool) or isinstance(height, bool):
        return None
    if not isinstance(width, (int, float)) or not isinstance(height, (int, float)):
        return None
    width_number = float(width)
    height_number = float(height)
    if not math.isfinite(width_number) or not math.isfinite(height_number):
        return None
    if width_number <= 0 or height_number <= 0:
        return None
    return width_number, height_number


def compute_group_bounds_from_children(
    children: Sequence[Mapping[str, Any]],
) -> dict[str, dict[str, float]] | None:
    """孩子包围盒 + 内边距；**一个可用尺寸的孩子都没有时回 `None`**。

    尺寸只认节点记录的 `size`（见 `_usable_size` 的判据），解析分两级：**缺键 /
    `null`** 按 `default_node_size_for_type(child 的 type)` 兜底（产品的真实行为：
    文本节点落盘不带 `size`，真机靠该兜底才分得成组）；**存在但不可用**的坏值才跳过
    ——跳过时记一条 warning（带节点 id），不替它编默认框，也不让 `NaN` 参与算术。

    按模式分的 `sizes` **不参与**——这一层只认 `size`。写成 `resolve_node_footprint`
    会让一个只有 `sizes[mode]` 的孩子用错误的尺寸去撑包围盒。（`relayout_group_children`
    那边用的**是** footprint，两处刻意不同。）

    调用方拿 `None` 才知道"这一组算不出包围盒"，才能给明确失败或跳过——给个编出来的
    框会把"不知道"伪装成"知道"。

    回的是**位置与尺寸**（不是矩形）：位置已扣掉内边距——组的原点在孩子的左上角
    往里 `(24, 48)` 处。
    """
    min_x = float("inf")
    min_y = float("inf")
    max_x = float("-inf")
    max_y = float("-inf")
    measured = 0
    for child in children:
        raw_size = child.get("size")
        if raw_size is None:
            # 缺键 / null 走类型默认表（产品的真实行为）；只有「存在但不可用」才是缺陷修复面。
            raw_size = default_node_size_for_type(child.get("type"))
        size = _usable_size(raw_size)
        if size is None:
            logger.warning(
                "group bounds: node %r has no usable size; excluded from the bounding box",
                child.get("id"),
            )
            continue
        width, height = size
        position = child["position"]
        measured += 1
        min_x = min(min_x, float(position["x"]))
        min_y = min(min_y, float(position["y"]))
        max_x = max(max_x, float(position["x"]) + width)
        max_y = max(max_y, float(position["y"]) + height)
    if measured == 0:
        return None
    return {
        "position": {
            "x": min_x - GROUP_NODE_PADDING_X,
            "y": min_y - GROUP_NODE_PADDING_TOP,
        },
        "size": {
            "width": max_x - min_x + GROUP_NODE_PADDING_X * 2,
            "height": max_y - min_y + GROUP_NODE_PADDING_TOP + GROUP_NODE_PADDING_BOTTOM,
        },
    }


def _node_position(node: Mapping[str, Any], mode: Any) -> Any:
    """`node.positions?.[mode]`——**JS 真值**：位置是 `0` 那种坏值也当没有。

    `mode` 走 `_js_member`（键先按 JS 口径 `ToString`）——`canvas.mode` 缺键时
    `positions[undefined]` 在 JS 里查的是 `"undefined"` 这个键。

    ⚠️ `_js_member` 取不到时回的是**哨兵** `_UNDEFINED`，不是 `None`——而哨兵在
    `is_truthy` 眼里是**真**（它是一个普通对象）。所以这里必须先认哨兵，
    否则"没有这个模式的坐标"会被当成"有坐标"，整条缺坐标的闸门就废了。
    """
    value = _js_member(node.get("positions"), mode)
    if value is _UNDEFINED or not is_truthy(value):
        return None
    return value


def _positions_with(node: Mapping[str, Any], mode: Any, value: Any) -> dict[str, Any]:
    """`{...node.positions ?? {}, [mode]: value}`——**先拷再写**（原节点不能被动到）。

    ⚠️ `?? {}` 而不是 `or {}`：JS 的 `{...node.positions ?? {}}`——`positions` 是 `[]`
    那种非空值时会**原样展开**（空数组展开等于什么都没有，结果一样；但 `0` / `""`
    展开也不报错）。这里 `or` 与 `??` 在可达输入上同结果，写法按 `??` 的语义走。
    """
    positions = node.get("positions")
    next_positions = dict(positions) if isinstance(positions, Mapping) else {}
    next_positions[_js_property_key(mode)] = value
    return next_positions


def _sizes_with(node: Mapping[str, Any], mode: Any, value: Any) -> dict[str, Any]:
    """`{...node.sizes ?? {}, [mode]: value}`——与 `_positions_with` 同一条规则。

    `reconcile` 只写 `sizes[mode]`（**不动旧字段 `size`**）：那个取的是当前模式，
    在这里改它会把另一个模式的框弄坏。
    """
    sizes = node.get("sizes")
    next_sizes = dict(sizes) if isinstance(sizes, Mapping) else {}
    next_sizes[_js_property_key(mode)] = value
    return next_sizes


def _with_parent_id(node: Mapping[str, Any], parent_id: str) -> dict[str, Any]:
    """`{...node, parentId}`——**键的次序必须保持**。

    原来**没有**这个键就**追加在最后**，有就**原地覆盖**。
    这进的是画布文件的字节（键序 = 字节序），别改成"先删再放"。
    """
    return {**node, "parentId": parent_id}


def _no_op(canvas: Mapping[str, Any], skipped: list[dict[str, Any]]) -> dict[str, Any]:
    """什么都不做的返回值；`skippedNodes` 只在非空时出现。"""
    result: dict[str, Any] = {
        "canvas": canvas,
        "addedNodes": [],
        "removedNodeIds": [],
        "updatedNodes": [],
        "groupId": None,
    }
    if skipped:
        result["skippedNodes"] = skipped
    return result


def _incomplete_positions(
    canvas: Mapping[str, Any],
    mode: Any,
    missing_node_ids: list[str],
    skipped: list[dict[str, Any]],
    *,
    code: str = INCOMPLETE_POSITIONS_CODE,
) -> dict[str, Any]:
    """`incomplete-positions` / `incomplete-sizes` 那一格（同一形状，`code` 分两档）。

    `missing_node_ids` 是**没能参与几何**的节点：位置那一档是缺坐标的，
    尺寸那一档是尺寸存在但不可用的（缺省已按类型默认框兜底，不进这一档）。

    ⚠️ **键序：`error` 在 `skippedNodes` **之前**。构造顺序是

    `canvas` → `addedNodes` → `removedNodeIds` → `updatedNodes` → `groupId`（`null`）
    → `error` → `skipFields`。

    而 `skippedNodes` 住在 `skipFields` 里——**最后**展开。先 `_no_op`
    （它已经把 `skippedNodes` 放进去了）再追加 `error`，两个键的**集合相同、次序相反**。
    键序进的是画布文件的字节（`_with_parent_id` 那条 docstring 就是为这件事写的），
    所以这一格必须按上面的顺序构造。

    `mode` 是**未归一的值**：缺键时回到的是 `mode: undefined`（不是字符串 `"undefined"`）,
    它进的是结构化错误体，不当键用。
    """
    result: dict[str, Any] = {
        "canvas": canvas,
        "addedNodes": [],
        "removedNodeIds": [],
        "updatedNodes": [],
        "groupId": None,
        "error": {
            "code": code,
            "mode": _js_nullish_value(mode),
            "missingNodeIds": missing_node_ids,
        },
    }
    if skipped:
        result["skippedNodes"] = skipped
    return result


def group_nodes_in_canvas(
    canvas: Mapping[str, Any],
    node_ids: Sequence[str],
    options: Mapping[str, Any] | None = None,
    *,
    new_group_id: Callable[[], str] = create_group_node_id,
) -> dict[str, Any]:
    """把给定的节点框成一个组，或并进选中的第一个组。

    **两条完全不同的路**：

    - **CREATE**（选中的全是外散节点）：算包围盒 → 造组节点 → 把孩子坐标改成**相对**；
    - **MERGE**（选中里有组）：第一个组当靶子，其余组**解散**（从画布上消失、
      它们的子节点被**认领**进靶子），外面的节点也认领进来，靶子里原有的孩子
     **按 `dx/dy` 平移**（不重排）。

    入参里每个 id 都会先分诊：**画布上没有 → `unknown`、
    已有 `parentId` → `already-grouped`**，两种都进 `skippedNodes` 而被跳过
    （报出来，不静默吞）。重复 id 只算一次。

    没建组的三格（都由 `groupId: null` 表达，**不是错误**）：外散节点不足 2 个、
    选中的只有组而没有第二件事可做、以及**缺坐标**（那一格是唯一带 `error` 的，
    结构化 `{code, mode, missingNodeIds}`）。

    ⚠️ **坐标是跨模式处理的**：有几种模式就转几种。某个模式缺任何一个参与者的坐标，
    那个模式**整个跳过**（不给它编一个原点）；当前模式缺就报 `incomplete-positions`。

    `new_group_id` 是**测试接缝**（与 `Vault(now=…, new_asset_id=…)` 同一套做法）：
    测试要拿一个确定的 id 做断言。
    """
    opts = options or {}
    # `const mode = canvas.mode;`——**没有兜底**。加一层 `or "workflow"` 的后果是
    # 实打实的：一份缺 `mode` 的画布，正确行为只会报个 `incomplete-positions` 把画布原样退回，
    # 写成兜底却会**继续建组并改掉它的几何**。
    mode = _js_read_mode(canvas)
    # `new Map(canvas.nodes.map((n) => [n.id, n]))`——没有 `id` 的节点 key 是
    # `undefined`，**不抛**；重复 id 后写赢（`Map` 的 set 语义）。硬取 `node["id"]`
    # 会在第一种情况下 `KeyError`。
    node_by_id = {node.get("id"): node for node in canvas["nodes"]}

    selected_groups: list[Mapping[str, Any]] = []
    outsiders: list[Mapping[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    seen: set[str] = set()
    for node_id in node_ids:
        if node_id in seen:
            continue
        seen.add(node_id)
        node = node_by_id.get(node_id)
        if node is None:
            skipped.append({"nodeId": node_id, "reason": SKIP_UNKNOWN})
            continue
        if node.get("type") == GROUP_NODE_TYPE:
            selected_groups.append(node)
            continue
        if node.get("parentId"):
            skipped.append(
                {
                    "nodeId": node_id,
                    "reason": SKIP_ALREADY_GROUPED,
                    "parentId": node["parentId"],
                }
            )
            continue
        outsiders.append(node)

    if not selected_groups:
        return _create_group(canvas, mode, outsiders, skipped, opts, new_group_id)
    return _merge_groups(canvas, mode, selected_groups, outsiders, skipped, opts)


def _create_group(
    canvas: Mapping[str, Any],
    mode: Any,
    outsiders: Sequence[Mapping[str, Any]],
    skipped: list[dict[str, Any]],
    options: Mapping[str, Any],
    new_group_id: Callable[[], str],
) -> dict[str, Any]:
    """CREATE 那一支。"""
    if len(outsiders) < 2:
        return _no_op(canvas, skipped)

    # 有哪些模式可以用：当前模式 + 这些节点自己带过的模式。
    # `all_modes` 装的是**未归一的键值**（JS 是 `Set`）：`mode` 可能是 `undefined`，而
    # `Object.keys` 那一路给的一定是字符串——两者在 `Set` 里是不同的成员。
    # 只有落到 `positions` / `sizes` 这两个 JSON 字典上时才转成属性名（`_js_property_key`）。
    all_modes: list[Any] = [mode]
    for outsider in outsiders:
        for candidate in (outsider.get("positions") or {}):
            if candidate not in all_modes:
                all_modes.append(candidate)
    bounds_by_mode: dict[Any, dict[str, Any]] = {}
    for candidate in all_modes:
        if not all(_node_position(outsider, candidate) is not None for outsider in outsiders):
            # 这个模式缺人 → **整个模式不参与**（不给它编坐标）。
            continue
        bounds = compute_group_bounds_from_children(
            [
                {
                    "id": outsider.get("id"),
                    "type": outsider.get("type"),
                    "position": _node_position(outsider, candidate),
                    "size": outsider.get("size"),
                }
                for outsider in outsiders
            ]
        )
        if bounds is None:
            # 尺寸都是坏值 → 这个模式算不出包围盒（不给它编框）。
            continue
        bounds_by_mode[candidate] = bounds

    active_bounds = bounds_by_mode.get(mode)
    if active_bounds is None:
        if any(_node_position(outsider, mode) is None for outsider in outsiders):
            missing = [
                outsider.get("id")
                for outsider in outsiders
                if _node_position(outsider, mode) is None
            ]
            return _incomplete_positions(canvas, mode, missing, skipped)
        # 位置都在、尺寸都是坏值：给**明确失败**，不是编一个默认框。
        missing_sizes = [
            outsider.get("id")
            for outsider in outsiders
            if _usable_size(outsider.get("size")) is None
        ]
        return _incomplete_positions(
            canvas, mode, missing_sizes, skipped, code=INCOMPLETE_SIZES_CODE
        )

    group_id = new_group_id()
    child_ids = {outsider.get("id") for outsider in outsiders}
    positions_record: dict[str, Any] = {}
    sizes_record: dict[str, Any] = {}
    for candidate, bounds in bounds_by_mode.items():
        positions_record[_js_property_key(candidate)] = bounds["position"]
        sizes_record[_js_property_key(candidate)] = bounds["size"]

    normalized_label = normalize_group_label(options.get("label"))
    group_node: dict[str, Any] = {
        "id": group_id,
        "type": GROUP_NODE_TYPE,
        "positions": positions_record,
        # 旧字段 `size` 跟随**当前模式**的包围盒；`sizes` 带全模式，供切视图时读。
        "size": active_bounds["size"],
        "sizes": sizes_record,
        "data": {"label": normalized_label} if normalized_label else {},
        "meta": {"zIndex": GROUP_Z_INDEX},
    }

    updated_children: list[dict[str, Any]] = []
    next_nodes: list[dict[str, Any]] = []
    for node in canvas["nodes"]:
        if node.get("id") not in child_ids:
            next_nodes.append(node)
            continue
        next_positions: dict[str, Any] = dict(node.get("positions") or {})
        for candidate, bounds in bounds_by_mode.items():
            absolute = _node_position(node, candidate)
            if absolute is None:
                continue
            next_positions[_js_property_key(candidate)] = {
                "x": absolute["x"] - bounds["position"]["x"],
                "y": absolute["y"] - bounds["position"]["y"],
            }
        child = _with_parent_id({**node, "positions": next_positions}, group_id)
        next_nodes.append(child)
        updated_children.append(child)
    # 组节点**追加在最后**（`nextNodes[i] = groupNode`）。
    next_nodes.append(group_node)

    result = _no_op({**canvas, "nodes": next_nodes}, skipped)
    result["addedNodes"] = [group_node]
    result["updatedNodes"] = updated_children
    result["groupId"] = group_id
    return result


def _merge_groups(
    canvas: Mapping[str, Any],
    mode: Any,
    selected_groups: Sequence[Mapping[str, Any]],
    outsiders: Sequence[Mapping[str, Any]],
    skipped: list[dict[str, Any]],
    options: Mapping[str, Any],
) -> dict[str, Any]:
    """MERGE 那一支。

    靶子是**选中的第一个组**，其余全部解散。三件事同时发生：
    解散组的子节点被认领、外面的节点被认领、靶子原有的孩子整体平移。
    """
    merge_target = selected_groups[0]
    dissolving = list(selected_groups[1:])
    dissolving_by_id = {group.get("id"): group for group in dissolving}

    cross_group_children: list[tuple[Mapping[str, Any], Mapping[str, Any]]] = []
    if dissolving_by_id:
        for node in canvas["nodes"]:
            parent = dissolving_by_id.get(node.get("parentId"))
            if node.get("parentId") and parent is not None:
                cross_group_children.append((node, parent))

    if not outsiders and not dissolving:
        return _no_op(canvas, skipped)

    existing_children = [
        node for node in canvas["nodes"] if node.get("parentId") == merge_target.get("id")
    ]

    all_modes: list[Any] = [mode]
    for source in (
        # Why 这里必须带 `*`：漏了的话**整个列表**被当成一个模式塞进
        # `all_modes`，`candidate` 变成 `["workflow"]`，往下 `positions.get(mode)` 当场
        # `TypeError: unhashable type: 'list'`。其余三行本来就带了 `*`——只有第一行漏。
        # 「组 + 外散节点」走到的是 MERGE 那一支，建组那一支不经过这里。
        *list(merge_target.get("positions") or {}),
        *[m for outsider in outsiders for m in (outsider.get("positions") or {})],
        *[m for child in existing_children for m in (child.get("positions") or {})],
        *[
            m
            for node, parent_group in cross_group_children
            for m in (
                list(node.get("positions") or {})
                + list(parent_group.get("positions") or {})
            )
        ],
    ):
        if source not in all_modes:
            all_modes.append(source)

    data_by_mode: dict[Any, dict[str, Any]] = {}
    for candidate in all_modes:
        old_target_position = _node_position(merge_target, candidate)
        if old_target_position is None:
            continue
        all_present = all(
            _node_position(child, candidate) is not None for child in existing_children
        )
        if all_present:
            all_present = all(
                _node_position(outsider, candidate) is not None for outsider in outsiders
            )
        if all_present:
            all_present = all(
                _node_position(node, candidate) is not None
                and _node_position(parent_group, candidate) is not None
                for node, parent_group in cross_group_children
            )
        if not all_present:
            continue

        survivors: list[dict[str, Any]] = []
        adoption_map: dict[str, dict[str, Any]] = {}
        for child in existing_children:
            relative = _node_position(child, candidate)
            survivors.append(
                {
                    "id": child.get("id"),
                    "type": child.get("type"),
                    "position": {
                        "x": old_target_position["x"] + relative["x"],
                        "y": old_target_position["y"] + relative["y"],
                    },
                    "size": child.get("size"),
                }
            )
        for outsider in outsiders:
            absolute = dict(_node_position(outsider, candidate))
            survivors.append(
                {
                    "id": outsider.get("id"),
                    "type": outsider.get("type"),
                    "position": absolute,
                    "size": outsider.get("size"),
                }
            )
            adoption_map[outsider.get("id")] = absolute
        for node, parent_group in cross_group_children:
            parent_absolute = _node_position(parent_group, candidate)
            relative = _node_position(node, candidate)
            absolute = {
                "x": parent_absolute["x"] + relative["x"],
                "y": parent_absolute["y"] + relative["y"],
            }
            survivors.append(
                {
                    "id": node.get("id"),
                    "type": node.get("type"),
                    "position": absolute,
                    "size": node.get("size"),
                }
            )
            adoption_map[node.get("id")] = absolute

        # `read_group_size(target, m) ?? target.size ?? default_node_size_for_type(...)`
        # ——三级 `??`，**只挡 null / undefined**。写成 `or` 会把 `sizes[mode] = 0`
        # 那一格（记的是 `0`）吞掉往下走。
        target_size = read_group_size(merge_target, _js_property_key(candidate))
        if target_size is None:
            target_size = merge_target.get("size")
        if target_size is None:
            target_size = default_node_size_for_type(merge_target.get("type"))
        if survivors:
            new_bounds = compute_group_bounds_from_children(survivors)
            if new_bounds is None:
                # 幸存者尺寸都是坏值 → 这个模式算不出结果（不给它编框）。
                continue
        else:
            new_bounds = {"position": old_target_position, "size": target_size}
        data_by_mode[candidate] = {
            "old_target_position": old_target_position,
            "new_position": new_bounds["position"],
            "new_size": new_bounds["size"],
            # `dx/dy` 是"靶子原点移动了多少"——已有孩子要**反着**平移回去，
            # 这样它们在屏幕上的绝对位置不动。
            "dx": old_target_position["x"] - new_bounds["position"]["x"],
            "dy": old_target_position["y"] - new_bounds["position"]["y"],
            "adoption_map": adoption_map,
        }

    active_data = data_by_mode.get(mode)
    if active_data is None:
        candidates: list[Mapping[str, Any]] = [
            merge_target,
            *existing_children,
            *outsiders,
            *[node for node, _ in cross_group_children],
            *[parent_group for _, parent_group in cross_group_children],
        ]
        seen_ids: set[Any] = set()
        missing: list[Any] = []
        for node in candidates:
            if node.get("id") in seen_ids:
                continue
            seen_ids.add(node.get("id"))
            if _node_position(node, mode) is None:
                missing.append(node.get("id"))
        if missing:
            return _incomplete_positions(canvas, mode, missing, skipped)
        # 位置都在、幸存者尺寸都是坏值：给**明确失败**，不是编一个默认框。
        survivors_for_mode: list[Mapping[str, Any]] = [
            *existing_children,
            *outsiders,
            *[node for node, _ in cross_group_children],
        ]
        missing_sizes = [
            node.get("id")
            for node in survivors_for_mode
            if _usable_size(node.get("size")) is None
        ]
        return _incomplete_positions(
            canvas, mode, missing_sizes, skipped, code=INCOMPLETE_SIZES_CODE
        )

    active_new_size = active_data["new_size"]
    adoption_ids = {outsider.get("id") for outsider in outsiders} | {
        node.get("id") for node, _ in cross_group_children
    }

    updated_nodes: list[dict[str, Any]] = []
    next_nodes: list[dict[str, Any]] = []
    for node in canvas["nodes"]:
        if node.get("id") in dissolving_by_id:
            # 解散的组从画布上消失（id 进 `removedNodeIds`）。
            continue
        if node.get("id") == merge_target.get("id"):
            next_positions: dict[str, Any] = dict(node.get("positions") or {})
            next_sizes: dict[str, Any] = dict(node.get("sizes") or {})
            for candidate, data in data_by_mode.items():
                next_positions[_js_property_key(candidate)] = data["new_position"]
                next_sizes[_js_property_key(candidate)] = data["new_size"]
            next_node = {
                **node,
                "positions": next_positions,
                "size": active_new_size,
                "sizes": next_sizes,
                # 并组之后帧是自动收口的——**手动帧在这里被刷掉**。
                "data": {**(node.get("data") or {}), "frameMode": "auto"},
            }
            next_nodes.append(next_node)
            updated_nodes.append(next_node)
            continue
        if node.get("parentId") == merge_target.get("id"):
            next_positions = dict(node.get("positions") or {})
            modified = False
            for candidate, data in data_by_mode.items():
                if data["dx"] == 0 and data["dy"] == 0:
                    continue
                relative = _node_position(node, candidate)
                if relative is None:
                    continue
                next_positions[_js_property_key(candidate)] = {
                    "x": relative["x"] + data["dx"],
                    "y": relative["y"] + data["dy"],
                }
                modified = True
            if modified:
                updated = {**node, "positions": next_positions}
                next_nodes.append(updated)
                updated_nodes.append(updated)
            else:
                next_nodes.append(node)
            continue
        if node.get("id") in adoption_ids:
            next_positions = dict(node.get("positions") or {})
            for candidate, data in data_by_mode.items():
                absolute = data["adoption_map"].get(node.get("id"))
                if absolute is None:
                    continue
                next_positions[_js_property_key(candidate)] = {
                    "x": absolute["x"] - data["new_position"]["x"],
                    "y": absolute["y"] - data["new_position"]["y"],
                }
            updated = _with_parent_id(
                {**node, "positions": next_positions}, merge_target.get("id")
            )
            next_nodes.append(updated)
            updated_nodes.append(updated)
            continue
        next_nodes.append(node)

    result = _no_op({**canvas, "nodes": next_nodes}, skipped)
    result["removedNodeIds"] = [group.get("id") for group in dissolving]
    result["updatedNodes"] = updated_nodes
    result["groupId"] = merge_target.get("id")
    return result


def reconcile_group_geometry_for_mode(
    canvas: Mapping[str, Any], mode: Any
) -> dict[str, Any]:
    """把每个组的框收到它的孩子上。

    三种情形，**处理顺序固定**：

    1. 组自己**没有**这个模式的坐标 → 用孩子的包围盒补一个原点，并把孩子全改成相对；
    2. 孩子与组框**完全不重叠**（`disjoint`）且帧**不是手动** → 整个框重新收口；
    3. 其余 → 按帧模式收边。

    ⚠️ **第 3 步里 `manual` 帧只扩不缩**：
    `newLeft = relMinX < 0 ? relMinX - PADDING.x : 0` —— 左边只在孩子**溢出**时才动，
    否则钉在 0；右/下同理。`auto` 帧则一律"孩子包围盒 + 内边距"。
    **这一条是本文件最容易写反的地方**：统一成"一律收口"的话，用户手动摆过的框
    会被自动缩回去。

    只写 `sizes[mode]`，**不动旧字段 `size`**（那个取的是
    当前模式，在这里改它会把另一个模式的框弄坏）。
    """
    children_by_parent: dict[str, list[Mapping[str, Any]]] = {}
    for node in canvas["nodes"]:
        parent_id = node.get("parentId")
        if not parent_id:
            continue
        children_by_parent.setdefault(parent_id, []).append(node)
    if not children_by_parent:
        return {"canvas": canvas, "updatedNodes": [], "changed": False}

    updated_by_id: dict[str, dict[str, Any]] = {}
    for node in canvas["nodes"]:
        if node.get("type") != GROUP_NODE_TYPE:
            continue
        children = children_by_parent.get(node.get("id"))
        if not children:
            continue
        if any(_node_position(child, mode) is None for child in children):
            continue
        group_position = _node_position(node, mode)
        if group_position is None:
            bounds = compute_group_bounds_from_children(
                [
                    {
                        "id": child.get("id"),
                        "type": child.get("type"),
                        "position": _node_position(child, mode),
                        "size": child.get("size"),
                    }
                    for child in children
                ]
            )
            if bounds is None:
                # 孩子的尺寸都是坏值 → 这一组这一趟无法收口（画布原样保留）。
                logger.warning(
                    "group reconcile: group %r has no child with a usable size; skipped",
                    node.get("id"),
                )
                continue
            updated_by_id[node.get("id")] = {
                **node,
                "positions": _positions_with(node, mode, bounds["position"]),
                "sizes": _sizes_with(node, mode, bounds["size"]),
            }
            for child in children:
                absolute = _node_position(child, mode)
                updated_by_id[child.get("id")] = {
                    **child,
                    "positions": _positions_with(
                        child,
                        mode,
                        {
                            "x": absolute["x"] - bounds["position"]["x"],
                            "y": absolute["y"] - bounds["position"]["y"],
                        },
                    ),
                }
            continue

        # 组自己记的尺寸为"空"时整个收口被跳过（一个字节不该动；按"有没有值"判
        # 却会把组框搬到别处并改成算出来的尺寸）。`is_truthy` 把 `{}` / `[]` 当**存在**
        # （盘上可能出现这种形状），所以那一格继续往下走，再由 `_usable_size` 判可用性。
        group_size = read_group_size(node, _js_property_key(mode))
        if not is_truthy(group_size):
            continue
        group_dimensions = _usable_size(group_size)
        if group_dimensions is None:
            # 组自己记的宽高不是一个可用尺寸 → 这一组这一趟无法收口（不编框）。
            logger.warning(
                "group reconcile: group %r has an unusable size %r; skipped",
                node.get("id"),
                group_size,
            )
            continue
        group_width, group_height = group_dimensions
        rel_min_x = float("inf")
        rel_min_y = float("inf")
        rel_max_x = float("-inf")
        rel_max_y = float("-inf")
        measured_children = 0
        for child in children:
            position = _node_position(child, mode)
            raw_size = child.get("size")
            if raw_size is None:
                # 缺键 / null 走类型默认表（产品的真实行为）；存在但不可用才是坏值。
                raw_size = default_node_size_for_type(child.get("type"))
            child_dimensions = _usable_size(raw_size)
            if child_dimensions is None:
                # 尺寸是坏值的孩子不进相对包围盒（缺省已在上一格兜底）。
                logger.warning(
                    "group reconcile: child %r of group %r has no usable size; excluded",
                    child.get("id"),
                    node.get("id"),
                )
                continue
            child_width, child_height = child_dimensions
            measured_children += 1
            rel_min_x = min(rel_min_x, float(position["x"]))
            rel_min_y = min(rel_min_y, float(position["y"]))
            rel_max_x = max(rel_max_x, float(position["x"]) + child_width)
            rel_max_y = max(rel_max_y, float(position["y"]) + child_height)
        if measured_children == 0:
            logger.warning(
                "group reconcile: group %r has no child with a usable size; skipped",
                node.get("id"),
            )
            continue

        disjoint = (
            rel_max_x <= 0
            or rel_min_x >= group_width
            or rel_max_y <= 0
            or rel_min_y >= group_height
        )
        frame_mode = read_group_frame_mode(node)
        if disjoint and frame_mode != "manual":
            bounds = compute_group_bounds_from_children(
                [
                    {
                        "id": child.get("id"),
                        "type": child.get("type"),
                        "position": _node_position(child, mode),
                        "size": child.get("size"),
                    }
                    for child in children
                ]
            )
            if bounds is None:
                continue
            # 位置与尺寸逐字段相等 ⇒ 几何本来就是这个框，不产生一条空的更新记录。
            same_geometry = (
                bounds["position"]["x"] == group_position["x"]
                and bounds["position"]["y"] == group_position["y"]
                and bounds["size"]["width"] == group_width
                and bounds["size"]["height"] == group_height
            )
            if same_geometry:
                continue
            updated_by_id[node.get("id")] = {
                **node,
                "positions": _positions_with(node, mode, bounds["position"]),
                "sizes": _sizes_with(node, mode, bounds["size"]),
            }
            for child in children:
                absolute = _node_position(child, mode)
                updated_by_id[child.get("id")] = {
                    **child,
                    "positions": _positions_with(
                        child,
                        mode,
                        {
                            "x": absolute["x"] - bounds["position"]["x"],
                            "y": absolute["y"] - bounds["position"]["y"],
                        },
                    ),
                }
            continue

        if frame_mode == "manual":
            # **只扩不缩**：孩子没溢出的那一边钉在原处。
            new_left = (
                rel_min_x - GROUP_NODE_PADDING_X if rel_min_x < 0 else 0
            )
            new_top = rel_min_y - GROUP_NODE_PADDING_TOP if rel_min_y < 0 else 0
            # 孩子溢出了才扩（`rel_max > 组宽`），否则保留组自己记的那一边。
            new_right = (
                rel_max_x + GROUP_NODE_PADDING_X
                if rel_max_x > group_width
                else group_width
            )
            new_bottom = (
                rel_max_y + GROUP_NODE_PADDING_BOTTOM
                if rel_max_y > group_height
                else group_height
            )
        else:
            new_left = rel_min_x - GROUP_NODE_PADDING_X
            new_top = rel_min_y - GROUP_NODE_PADDING_TOP
            new_right = rel_max_x + GROUP_NODE_PADDING_X
            new_bottom = rel_max_y + GROUP_NODE_PADDING_BOTTOM
        shift_x = new_left
        shift_y = new_top
        new_size = {
            "width": new_right - new_left,
            "height": new_bottom - new_top,
        }
        same_frame = (
            shift_x == 0
            and shift_y == 0
            and new_size["width"] == group_width
            and new_size["height"] == group_height
        )
        if same_frame:
            continue
        updated_by_id[node.get("id")] = {
            **node,
            "positions": _positions_with(
                node,
                mode,
                {
                    "x": group_position["x"] + shift_x,
                    "y": group_position["y"] + shift_y,
                },
            ),
            "sizes": _sizes_with(node, mode, new_size),
        }
        if shift_x != 0 or shift_y != 0:
            # 组框挪了，孩子的**相对**坐标要反着挪回去（屏幕位置不动）。
            for child in children:
                relative = _node_position(child, mode)
                updated_by_id[child.get("id")] = {
                    **child,
                    "positions": _positions_with(
                        child,
                        mode,
                        {"x": relative["x"] - shift_x, "y": relative["y"] - shift_y},
                    ),
                }

    if not updated_by_id:
        return {"canvas": canvas, "updatedNodes": [], "changed": False}
    next_nodes = [updated_by_id.get(node.get("id"), node) for node in canvas["nodes"]]
    return {
        "canvas": {**canvas, "nodes": next_nodes},
        "updatedNodes": list(updated_by_id.values()),
        "changed": True,
    }


def seed_missing_positions_for_layout(
    canvas: Mapping[str, Any], node_ids: Sequence[str], layout: str | None
) -> Mapping[str, Any]:
    """给"没有当前模式坐标"的自由节点播一批**临时**坐标。

    为什么要有它：自动排布（`layout` 非空）要算包围盒，而算包围盒要求**人人都有坐标**。
    渲染端算得出坐标但**故意不落盘**（重存会跟一次重载打架），
    所以这一步落在**读侧**——分组真正要用坐标的地方。

    四道闸**缺一不可**：

    1. **只有 `layout` 非空才做**（渲染端手动分组不走这条路，不该被塞假坐标）；
    2. 只在**活跃模式**里播，不读也不混别的模式；
    3. **全有或全无**：只要有一个 eligible 节点已有坐标，整件事不做——
       绝不让一个编出来的坐标挨着一个真的坐标；
    4. **选中里只要有一个组节点就整个不做**（那是 MERGE，merge 的几何不值得为它编坐标）。

    播出来的坐标只会用来过包围盒那道闸——`relayout_group_children` 随后会**覆盖**它们。
    """
    if not layout:
        return canvas
    # `const mode = canvas.mode;`——**没有兜底**。加了兜底就会把坐标播到
    # `"workflow"` 这个键上，而正确行为播的是 **`"undefined"`**（JS 的对象键会
    # `String(undefined)`）。
    mode = _js_read_mode(canvas)
    node_by_id = {node.get("id"): node for node in canvas["nodes"]}
    eligible: list[Mapping[str, Any]] = []
    seen: set[Any] = set()
    for node_id in node_ids:
        if node_id in seen:
            continue
        seen.add(node_id)
        node = node_by_id.get(node_id)
        if node is None:
            continue
        if node.get("type") == GROUP_NODE_TYPE:
            return canvas
        if node.get("parentId"):
            continue
        eligible.append(node)
    if len(eligible) < 2:
        return canvas
    missing = [node for node in eligible if _node_position(node, mode) is None]
    if not missing:
        return canvas
    if len(missing) != len(eligible):
        return canvas

    # 播种格子的尺寸：缺键 / null 按类型默认表兜底；只有「存在但不可用」的坏值
    # 才放弃播种（画布原样返回，交给位置那道闸）——不给坏值编默认框去撑格子。
    max_width = 0.0
    max_height = 0.0
    for node in missing:
        raw_size = node.get("size")
        if raw_size is None:
            raw_size = default_node_size_for_type(node.get("type"))
        dimensions = _usable_size(raw_size)
        if dimensions is None:
            logger.warning(
                "seed positions: node %r has no usable size; seeding skipped",
                node.get("id"),
            )
            return canvas
        max_width = max(max_width, dimensions[0])
        max_height = max(max_height, dimensions[1])
    cols = js_round_ceil(len(missing) ** 0.5)
    block_width = cols * max_width + (cols - 1) * SEED_GRID_GAP
    rows = js_round_ceil(len(missing) / cols)
    block_height = rows * max_height + (rows - 1) * SEED_GRID_GAP
    anchor = find_free_position(
        canvas["nodes"], mode, {"width": block_width, "height": block_height}
    )
    missing_ids = {node.get("id") for node in missing}
    seeded: list[Mapping[str, Any]] = []
    for node in canvas["nodes"]:
        if node.get("id") not in missing_ids:
            seeded.append(node)
            continue
        index = next(
            i for i, candidate in enumerate(missing) if candidate.get("id") == node.get("id")
        )
        col = index % cols
        row = index // cols
        seeded.append(
            {
                **node,
                "positions": _positions_with(
                    node,
                    mode,
                    {
                        "x": anchor["x"] + col * (max_width + SEED_GRID_GAP),
                        "y": anchor["y"] + row * (max_height + SEED_GRID_GAP),
                    },
                ),
            }
        )
    return {**canvas, "nodes": seeded}


def js_round_ceil(value: float) -> int:
    """`Math.ceil`。**单独拿出来**是因为 `math.ceil` 对"刚好是整数"的浮点回同一个值，
    但这里真正想表达的是"JS 的 Math.ceil"——与 `js_round` 一家。"""
    import math

    return math.ceil(value)


def dodge_group_collision(
    canvas: Mapping[str, Any], group_id: str
) -> dict[str, Any]:
    """刚建好的组撞上了已有的顶层节点 → 把它挪开。

    为什么要这一步：建组把组的原点钉在孩子的包围盒左上角，而
    `relayout_group_children` 随后把孩子**收紧**成网格——收紧后靠下的几行可能**绕回到**
    之前避开的那些内容底下。所以把**成品组**当成一个
    大矩形，与其它顶层节点再避一次。

    **挡住它的只有其它顶层节点**：`!n.parentId` 既排掉自己的子节点（它们坐标是相对的，
    拿它比等于跨坐标系），也排掉别的组的子节点。

    移动的是**组自己的位置**，孩子的相对坐标一个都不改——它们在屏幕上跟着组走 ✓。

    没动就回 `changed: False`（原位置原样），动了才回新组节点。
    """
    # `const mode = canvas.mode;`——**没有兜底**。差一格很实：一份缺 `mode` 的
    # 画布，`positions?.[undefined]` 取不到 → `!pos` → **原地不动**；
    # 当成 `"workflow"` → 把组从 `x=0` 挪到了 `x=200`。
    mode = _js_read_mode(canvas)
    group = next((node for node in canvas["nodes"] if node.get("id") == group_id), None)
    if group is None or group.get("type") != GROUP_NODE_TYPE:
        return {"canvas": canvas, "changed": False}
    position = _node_position(group, mode)
    # `read_group_size` 的函数体**内联**（`group.sizes?.[mode] ?? group.size`），
    # 所以直接调它——同一表达式只有一处实现，改一处不会漏另一处。
    size = read_group_size(group, _js_property_key(mode))
    # 组没有位置或没有尺寸（`0` / 空串 / 空对象这类"空"值）→ 原地不动；
    # 尺寸存在但宽高不是一个可用数 → 同样不动（不拿 NaN 去比矩形）。
    if position is None or not is_truthy(size):
        return {"canvas": canvas, "changed": False}
    group_dimensions = _usable_size(size)
    if group_dimensions is None:
        logger.warning(
            "group dodge: group %r has an unusable size %r; not moved", group_id, size
        )
        return {"canvas": canvas, "changed": False}
    group_box = {"width": group_dimensions[0], "height": group_dimensions[1]}

    occupied: list[dict[str, float]] = []
    for node in canvas["nodes"]:
        if node.get("id") == group_id or node.get("parentId"):
            continue
        node_position = _node_position(node, mode)
        if node_position is None:
            continue
        footprint = resolve_node_footprint(node, mode)
        # 键名用 `width`/`height`——`placement.Rect` 的形状（`rects_overlap` 读的就是它们）。
        # 写成 `w`/`h` 不会当场报错，只在**真去比矩形时** KeyError；第一次跑到这格才炸。
        #
        # ⚠️ footprint 取不到可用宽高（节点 `size` 是坏形状）时不把这个节点算进障碍物
        # ——不拿 NaN 去比矩形（NaN 参与的比较恒假，等同于"不挡"，这里写成显式跳过）。
        footprint_dimensions = _usable_size(footprint)
        if footprint_dimensions is None:
            continue
        occupied.append(
            {
                "x": node_position["x"],
                "y": node_position["y"],
                "width": footprint_dimensions[0],
                "height": footprint_dimensions[1],
            }
        )
    free = find_free_position_from_anchor(
        position,
        group_box,
        occupied,
        # 预算探测：往右挪到预算上限就**换行到障碍物下面**，不是无限往右滑
        # （那是"画布无限向右长"那个 bug 的一条腿）。
        {"shiftAxis": "x", "maxShift": DEFAULT_MAX_DERIVED_COLLISION_SHIFT},
    )
    if free["x"] == position["x"] and free["y"] == position["y"]:
        return {"canvas": canvas, "changed": False}
    group_node = {
        **group,
        "positions": _positions_with(group, mode, free),
    }
    return {
        "canvas": {
            **canvas,
            "nodes": [
                group_node if node.get("id") == group_id else node
                for node in canvas["nodes"]
            ],
        },
        "changed": True,
        "groupNode": group_node,
    }


def _merge_pass(
    base_nodes: list[dict[str, Any]],
    added_nodes: list[dict[str, Any]],
    updated_nodes: list[dict[str, Any]],
    pass_updated: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """把一趟几何的产物并进 `{addedNodes, updatedNodes}`。

    两条固定规则：

    - `addedNodes` 里已有的项**按 id 换成新版本**（保序）；
    - `updatedNodes` 里已有的项**原地换**、新的**追加**；`addedNodes` 里出现过的 id
      **不进 updatedNodes**（同一帧里既 added 又 updated 是自相矛盾的）。
    """
    # 键一律 `.get("id")`——`new Map([...].map(n => [n.id, n]))` 的语义，
    # 没有 `id` 的节点 key 是 `undefined`（不抛），重复 id 后写赢（`Map` 的 set 语义）。
    by_id = {node.get("id"): node for node in pass_updated}
    merged_added = [by_id.get(node.get("id"), node) for node in added_nodes]
    added_ids = {node.get("id") for node in merged_added}
    merged_updated: dict[Any, dict[str, Any]] = {}
    for node in updated_nodes:
        merged_updated[node.get("id")] = node
    for node in pass_updated:
        if node.get("id") in added_ids:
            continue
        merged_updated[node.get("id")] = node
    return merged_added, list(merged_updated.values())


def run_group_layout_pipeline(
    canvas: Mapping[str, Any],
    group_id: str,
    layout: str | None,
    added_nodes: Sequence[Mapping[str, Any]],
    updated_nodes: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """建组之后的三趟几何，**每一趟都在 try/catch 里**。

    1. `reconcile_group_geometry_for_mode`——把组框收到孩子上；
    2. `relayout_group_children`（**只在 `layout` 非空时**）——按网格/竖排重排孩子；
    3. `dodge_group_collision`——成品组避开其它顶层节点。

    每一趟都包在 try/catch 里，理由是：
    **几何出错不许挡住一次成功的分组**——广播一份没修过的画布，
    渲染端下一次改动时会自己收紧。这里同样：出错就记一条 warning 并跳过那一趟。
    （只记 warning，没有异常出口——所以这一层不该把异常漏出去。）

    `addedNodes` / `updatedNodes` 是**建组那一趟的产物**，三趟的更新会并进它们。
    """
    final_canvas = canvas
    merged_added = list(added_nodes)
    merged_updated = list(updated_nodes)

    try:
        # `final_canvas.mode`——缺键时是 `undefined`（不是 `KeyError`），
        # 与其余三处的取值口径一致。
        reconciled = reconcile_group_geometry_for_mode(final_canvas, _js_read_mode(final_canvas))
        if reconciled["changed"]:
            final_canvas = reconciled["canvas"]
            merged_added, merged_updated = _merge_pass(
                [], merged_added, merged_updated, reconciled["updatedNodes"]
            )
    except Exception:  # noqa: BLE001 — 几何不许挡住一次成功的分组
        logger.warning("post-group reconcile failed, broadcasting unfit canvas", exc_info=True)
    if layout:
        try:
            relayout = relayout_group_children(final_canvas, group_id, layout)
            if relayout["changed"]:
                final_canvas = relayout["canvas"]
                merged_added, merged_updated = _merge_pass(
                    [], merged_added, merged_updated, relayout["updatedNodes"]
                )
        except Exception:  # noqa: BLE001
            logger.warning("post-group relayout failed, skipping", exc_info=True)
    try:
        dodge = dodge_group_collision(final_canvas, group_id)
        if dodge["changed"]:
            final_canvas = dodge["canvas"]
            if any(node.get("id") == group_id for node in merged_added):
                merged_added = [
                    dodge["groupNode"] if node.get("id") == group_id else node
                    for node in merged_added
                ]
            else:
                merged_updated = [
                    node for node in merged_updated if node.get("id") != group_id
                ] + [dodge["groupNode"]]
    except Exception:  # noqa: BLE001
        logger.warning("post-group collision dodge failed, skipping", exc_info=True)
    return {
        "canvas": final_canvas,
        "addedNodes": merged_added,
        "updatedNodes": merged_updated,
    }


__all__ = [
    "GROUP_LABEL_MAX_LENGTH",
    "GROUP_LAYOUT_KINDS",
    "GROUP_NODE_PREFIX",
    "GROUP_NODE_TYPE",
    "GROUP_Z_INDEX",
    "INCOMPLETE_POSITIONS_CODE",
    "INCOMPLETE_SIZES_CODE",
    "GroupNodesRefusedError",
    "compute_group_bounds_from_children",
    "create_group_node_id",
    "dodge_group_collision",
    "group_nodes_in_canvas",
    "normalize_group_label",
    "reconcile_group_geometry_for_mode",
    "run_group_layout_pipeline",
    "seed_missing_positions_for_layout",
]
