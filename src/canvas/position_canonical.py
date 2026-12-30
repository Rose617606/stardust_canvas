"""画布位置归一化：把节点上的 `positions` 收成「合法 mode 键 → `{x, y}` 两个有限数」。

归一化挂在**读写两侧**：

| 侧 | 调用点 |
|---|---|
| 读（冷加载第 ① 步） | `cold_load.py` 的 `cold_load_normalize`，经 `ColdLoadHooks.canonicalize_positions` |
| 写（保存漏斗第 ① 步，结构闸之前） | `service.py` 的 `_canonicalize_canvas_container`，由 `_persist_pipeline` 调用 |

两侧最终走的是**同一段归一化逻辑、没有读写差**——归一化入口只有一个核心函数
（`canonicalize_canvas_positions`）与一个取画布的适配器（`canonicalize_positions`）。

职责一览：

- `VALID_CANVAS_MODES`：合法 mode 键集合，取自 `constants.py` 的 `CANVAS_MODES`。
  集合里只有两个小写值——`{Freeform: …}` 这类大小写不符的键会被**丢掉**。
- `is_finite_canvas_position`：判断一个值是不是 `{x, y}` 且两个分量都是有限数。
- `sanitize_canvas_positions`：按 mode 逐个校验并重建 `{x, y}`，统计修复个数。
- `sanitize_canvas_file_node_positions`：对节点数组逐个套用，按节点/位置两个维度计数。
- `canonicalize_canvas_positions`：把节点结果套回画布对象。

## 为什么"两侧都要接"

读侧缺了，下一次保存还能盖回来；**写侧缺了，是把垃圾写进权威文件**。

## 四条容易改错的行为

1. **`positions` 不是对象时，`repaired_position_count` 是 `0` 不是 `1`。**
   而"某个 mode 键的值不是对象"那一格**计 1**。同一个函数里两个"修好了"的分支计数口径不同
   ——保持现状，别"顺手对齐"。
2. **节点缺 `positions` 键 → 被补上一个空对象。**
   即**写侧会把 `positions: {}` 写进盘**（入站字段校验因此把该字段当可选，
   见 `validate.py` 的 `validate_field_types`）。
3. **有限性判定不做隐式转换**（与 `validate.py` 的 `_is_json_number` 同一族：
   JavaScript 问值、Python 问类型）。`"1"` / `null` / `true` / `[]` / `NaN` / `±Infinity` /
   缺键 **全部判假 → 整个 mode 被丢**。注意 `-0` 是**真**，且能原样保留。
4. **`changed=false` 时返回的是入参对象本身**（含 `nodes` 数组本身、含每一个干净节点本身）。
   保持入参数组的同一性，可以让下游的干净快照不触发无谓的缓存失效。本模块同样保持
   **对象同一性**（`is`），并且**从不原地改入参**（脏输入对象里的 `z` 跑完还在）。

## 一条连锁后果

`changed=true` 时，**每一个活下来的 mode 都会被重建成 `{x, y}`**——于是
`{y:2, x:1}`（干净，两键）在**别的** mode 触发重建时，键序会从 `{y,x}` 被**归一成 `{x,y}`**。
落盘字节因此会变。反过来说，`changed=false` 时键序原样保留。

## 分组口径的边界

本模块**只**管节点上的 `positions`。分组地理另有归一化模块，不在本模块。
"""

import math
from dataclasses import dataclass
from typing import Any, Final

from .constants import CANVAS_MODES
from .models import CanvasFile, CanvasNode

# Why 从 constants 取而不是另写一份字面量：`CANVAS_MODES` 已经是 mode 取值的定义处；
# 这里再写死一份，将来两处会各自漂。
VALID_CANVAS_MODES: Final = frozenset(CANVAS_MODES)


def _is_js_finite_number(value: object) -> bool:
    """`Number.isFinite` 的**值**语义，不是 Python 的类型语义。

    三件事都要照做：
    ① **非数字一律假**（`"1"` / `null` / `true` / `[]` / `{}` 都判假——它**不做隐式转换**）；
    ② `NaN` 与 `±Infinity` 判假；
    ③ **`-0` 判真**（`math.isfinite(-0.0)` 也是真，这一格两种语言相同）。

    Why 必须显式排掉 `bool`：Python 里 `isinstance(True, int)` 为真、`math.isfinite(True)`
    也为真；而 JavaScript 里布尔是独立类型，有限性检查对布尔判假。少这一句，
    `{"freeform":{"x":true,"y":2}}` 会被我们**当成合法位置留下**（这一格应把整个 mode 丢掉并计 1）。

    Why 不直接用 `validate.py` 的 `_is_json_number`：那个判据服务入站 JSON 数字
    （只排 `bool` 与 `NaN`，**不含有限性判定**），两者服务不同的校验层，混用会把一处口径带进另一处。
    """
    if isinstance(value, bool):
        return False
    if not isinstance(value, (int, float)):
        return False
    # `NaN` / `±Infinity`：`math.isfinite` 三者都判假；`-0.0` 判真（与 JavaScript 相同）。
    return math.isfinite(value)


def is_finite_canvas_position(value: object) -> bool:
    """它是不是一个每个分量都有限的 `{x, y}` 对象。

    形状判据两条：值必须是对象（排除 `None`、数组与标量），且 `x` / `y` 都存在
    并满足有限数的值语义。

    Why 用 `isinstance(value, dict)` 一条判据就够：Python 里 `isinstance(v, dict)`
    把 `None`、标量与数组**全部**排除（`list` 不是 dict），且**不多排**任何东西。
    拆成多条判据只会多两处可能写错的地方。

    Why 用 `.get` 取 x / y：缺键与"值为 `None`"在这里同归"不合法"——两者都过不了
    有限数判据。所以这里**不需要**缺键哨兵。（`validate.py` 里有 `_MISSING`，
    它服务的是"缺键 ≠ null"的另一层语义。）
    """
    if not isinstance(value, dict):
        return False
    return _is_js_finite_number(value.get("x")) and _is_js_finite_number(value.get("y"))


@dataclass(frozen=True)
class SanitizedPositions:
    """`sanitize_canvas_positions` 的返回对象。

    `positions` 在 `changed=False` 时是**入参对象本身**（同一性，不是为了省内存——
    保持同一性可避免下游无谓地失效缓存）。
    """

    positions: dict[str, Any]
    changed: bool
    repaired_position_count: int


def sanitize_canvas_positions(value: object) -> SanitizedPositions:
    """按 mode 逐项校验并重建位置表。**不原地改入参。**

    形状与计数口径：

    - 入参不是对象时，回 `{positions: {}, changed: true, repaired_position_count: 0}`
      ——**计 0，不是 1**。
    - 每个 mode 键：不在合法集合里、或其值不是有限位置 → 丢弃并**计 1**。
    - 合法项一律重建为**新的** `{x, y}`：多余键被剥掉、**键序被归一成 `x` 在前**；
      原对象键数不等于 2 时**再计 1**。
    - 一项都没改时，`positions` 回**入参对象本身**（同一性），`changed=false`；
      改过时回新建的字典。入参一个字节都不动。

    Why `mode not in VALID_CANVAS_MODES` 而不是先做 `str(mode)`：JavaScript 的对象键
    本来就是字符串，而 Python 的 dict 可能带数字键（手造的画布）。`0` 与 `"0"` 都不在
    合法集合里 → 两边同归**丢弃**，所以不需要转换。
    """
    if value is None or not isinstance(value, dict):
        # 计数是 0 **不是** 1（见 docstring 第一条）。
        return SanitizedPositions(positions={}, changed=True, repaired_position_count=0)

    positions: dict[str, Any] = {}
    changed = False
    repaired_position_count = 0

    for mode, position in value.items():
        if mode not in VALID_CANVAS_MODES or not is_finite_canvas_position(position):
            changed = True
            repaired_position_count += 1
            continue

        # Why 直接下标取 x / y（不是 `.get`）：上面那条判据已经保证两者都是有限数，
        # 缺任何一个都走不到这里。用 `.get` 会把"不可能"写成"可能"，掩盖判据失效。
        positions[mode] = {"x": position["x"], "y": position["y"]}

        if len(position) != 2:
            changed = True
            repaired_position_count += 1

    if not changed:
        # 同一性：回入参本身，不是它的副本——让下游干净快照不触发无谓的缓存失效。
        return SanitizedPositions(positions=value, changed=False, repaired_position_count=0)

    return SanitizedPositions(
        positions=positions, changed=True, repaired_position_count=repaired_position_count
    )


@dataclass(frozen=True)
class SanitizedNodes:
    """`sanitize_canvas_file_node_positions` 的返回对象。"""

    nodes: list[CanvasNode]
    changed: bool
    repaired_node_count: int
    repaired_position_count: int


def sanitize_canvas_file_node_positions(nodes: object) -> SanitizedNodes:
    """对节点数组逐个套用位置归一化，并按节点/位置两个维度计数。

    计数口径：

    - `repaired_node_count`：**被动过的节点数**。
    - `repaired_position_count`：被动过的**位置**数之和——一个节点可以贡献 0 个
      （缺 `positions` 键：两个这种节点 → 节点数 2、位置数 0）或多个
      （一个节点同时有多余键和非法 mode → 计 2）。
    - `changed`：有没有任何一个节点被动过。

    干净节点保持**同一性**：原样放进结果数组；`changed=false` 时连 `nodes` 数组本身
    都是入参那一个。被动过的节点用 `{**node, "positions": ...}` 重建，`positions`
    原本就在节点里时，展开后**留在原来的键位**（Python 已存在的键不改位置）。

    **两处入参形状守卫**：`nodes` 不是数组、或节点元素不是对象时，直接抛 `TypeError`
    （不修复、不跳过）；格式合法的前提由上层保证。这不是"顺手加的"：Python 里对 dict
    迭代得到的是**键**、对字符串迭代得到的是**字符**——不守卫的话，`nodes` 传成对象会
    静默产出一串垃圾节点，比抛错坏得多。

    节点的标量元素（`[5]` / `["xy"]`）没有装箱与隐式转换可依赖：这里按"非对象"抛
    `TypeError`，由上层当形状错误处理。
    """
    if not isinstance(nodes, list):
        raise TypeError(f"sanitize_canvas_file_node_positions: nodes must be a list, got {type(nodes).__name__}")

    changed = False
    repaired_node_count = 0
    repaired_position_count = 0
    sanitized_nodes: list[CanvasNode] = []

    for node in nodes:
        if not isinstance(node, dict):
            raise TypeError(
                "sanitize_canvas_file_node_positions: node must be an object, "
                f"got {type(node).__name__}"
            )

        sanitized = sanitize_canvas_positions(node.get("positions"))
        if not sanitized.changed:
            sanitized_nodes.append(node)
            continue

        changed = True
        repaired_node_count += 1
        repaired_position_count += sanitized.repaired_position_count
        sanitized_nodes.append({**node, "positions": sanitized.positions})  # type: ignore[typeddict-item]

    if not changed:
        # 同一性：连 nodes 数组本身都是入参那一个。
        return SanitizedNodes(
            nodes=nodes,  # type: ignore[arg-type]
            changed=False,
            repaired_node_count=0,
            repaired_position_count=0,
        )

    return SanitizedNodes(
        nodes=sanitized_nodes,
        changed=True,
        repaired_node_count=repaired_node_count,
        repaired_position_count=repaired_position_count,
    )


@dataclass(frozen=True)
class CanvasPositionCanonicalization:
    """`canonicalize_canvas_positions` 的返回对象。

    `canvas` 在 `changed=False` 时是**入参那一份**（同一性）。
    """

    canvas: CanvasFile
    changed: bool


def canonicalize_canvas_positions(canvas: object) -> CanvasPositionCanonicalization:
    """把节点位置归一化结果套回画布对象。**函数本体。**

    没有改动时直接回入参画布（同一性）；有改动时用 `{**canvas, "nodes": ...}`
    重建——`nodes` **本来就有的键**展开后不改键位（不会被挪到末尾）。

    Why 入参形状不做"防御性处理"：`canvas` 不是对象、或缺 `nodes` 键时直接抛
    `TypeError`。这一层**故意不修形状**，合法的前提由上游给：读侧画布已过
    `validate.py` 的 `is_canvas_container`；写侧由 `service.py` 的
    `_canonicalize_canvas_container` 先做容器形状守卫（不是对象、`nodes` 不是数组、
    或混入非对象元素时直接跳过归一化）。缺 `nodes` 这一格显式转一次 `TypeError`
    ——Python 直接下标取缺键会抛 `KeyError`，类型不同，这里统一成 `TypeError`。
    这不是加防御，是把形状错误的异常类型归一。
    """
    if not isinstance(canvas, dict):
        raise TypeError(f"canonicalize_canvas_positions: canvas must be an object, got {type(canvas).__name__}")
    if "nodes" not in canvas:
        # 缺 `nodes` 键也归 `TypeError`（不是 `KeyError`），与"不是对象"同一类形状错误。
        raise TypeError("canonicalize_canvas_positions: canvas.nodes is required")

    sanitized = sanitize_canvas_file_node_positions(canvas["nodes"])
    if not sanitized.changed:
        return CanvasPositionCanonicalization(canvas=canvas, changed=False)  # type: ignore[arg-type]

    return CanvasPositionCanonicalization(
        canvas={**canvas, "nodes": sanitized.nodes},  # type: ignore[typeddict-item]
        changed=True,
    )


def canonicalize_positions(canvas: CanvasFile) -> CanvasFile:
    """取归一化后的画布对象（`canonicalize_canvas_positions` 的 `.canvas` 快捷方式）。

    调用面：

    - 读侧（`cold_load.py` 的 `cold_load_normalize`）：钩子要 `changed`，所以走核心
      函数；`service.py` 的 `_canonicalize_positions_hook` 把 dataclass 适配成
      `{canvas, changed}` 映射。结果交给 `normalize_canvas`，冷加载另存了归一化**前**
      的解析结果当写盘基线——那是接线的事，不是本函数的。
    - 写侧（`service.py` 的 `_canonicalize_canvas_container`）：只要画布，走本适配器；
      返回值继续走保存漏斗。

    不造两个长得一样的包装名：需要 `changed` 走核心函数，只需要画布走这里。
    """
    return canonicalize_canvas_positions(canvas).canvas


__all__ = [
    "VALID_CANVAS_MODES",
    "CanvasPositionCanonicalization",
    "SanitizedNodes",
    "SanitizedPositions",
    "canonicalize_canvas_positions",
    "canonicalize_positions",
    "is_finite_canvas_position",
    "sanitize_canvas_file_node_positions",
    "sanitize_canvas_positions",
]
