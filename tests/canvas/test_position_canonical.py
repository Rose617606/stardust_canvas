"""位置归一化（`canvas.position_canonical`）的行为契约。

## 期望值以常量固化

本文件把每个用例的期望值写成常量：断言拿常量与返回值比较，运行时不启动外部进程、
不重新计算期望值。常量不随被测实现自动更新——契约变化时必须同步改本文件。

## 为什么"后果在盘上"

函数返回什么**不是**判据。真正的后果是：写侧少了这一句，盘上就会留下
`bogusmode` 这种非法 mode 键与 `{x,y,z}` 这种三字段位置——而画布是权威文件。
所以本文件的核心用例断言的是 **`canvas.json` 落盘后的字节**，走的是**真实的
`Canvas.replace_canvas`**，不是函数的返回值。

⚠️ **显式调用适配器的用例测不了"接线被漏掉"**：它把适配器摆在调用点上，测的是
适配器本身与落盘效果。`test_接线落地_不显式调用适配器_落盘字节同样归一化` 覆盖
真正的写路径（`src/canvas/service.py` 的 `_persist_pipeline` 经
`_canonicalize_canvas_container` 调归一化）。
"""

import json
import math
from pathlib import Path
from typing import Any

import pytest

from canvas.position_canonical import (
    VALID_CANVAS_MODES,
    canonicalize_canvas_positions,
    canonicalize_positions,
    is_finite_canvas_position,
    sanitize_canvas_file_node_positions,
    sanitize_canvas_positions,
)
from canvas.service import Canvas

# ══════════════════════════════════════════════════════════════════════
# 各分组用例的期望返回值（JSON 形状）
# ══════════════════════════════════════════════════════════════════════

# ### A1 node.positions 缺键 (undefined)
# {"positions":{},"changed":true,"repairedPositionCount":0}
# ### F1 {freeform:{x,y,z},bogusmode:{x,y}}
# {"positions":{"freeform":{"x":1,"y":2}},"changed":true,"repairedPositionCount":2}
# ### G2 节点无 positions 键
# {"nodes":[{"id":"n1","type":"text","positions":{}}],"changed":true,
#  "repairedNodeCount":1,"repairedPositionCount":0}
# ### G6 两个脏节点·计数相加
# {"nodes":[{"id":"n1","type":"text","positions":{"freeform":{"x":1,"y":2}}},
#           {"id":"n2","type":"text","positions":{}}],
#  "changed":true,"repairedNodeCount":2,"repairedPositionCount":3}
# ### G7 节点无 positions（计数看 repairedPositionCount）
# {"nodes":[{"id":"n1","type":"text","positions":{}},{"id":"n2","type":"text","positions":{}}],
#  "changed":true,"repairedNodeCount":2,"repairedPositionCount":0}
# ### J3 {freeform干净,bogus} 丢弃键在后·freeform 键序反
# {"positions":{"freeform":{"x":1,"y":2}},"changed":true,"repairedPositionCount":1}
# ### L1 canvas.nodes 不是数组 (undefined)
# "THREW: TypeError: Cannot read properties of undefined (reading 'map')"


# ── 位置级：`src/canvas/position_canonical.py` 的 `sanitize_canvas_positions` ──
# 每一格：(标签, 入参, 期望的 positions, 期望的 changed, 期望的 repairedPositionCount)
_POSITION_CASES: list[tuple[str, Any, dict[str, Any], bool, int]] = [
    # ── A 组：`positions` 本身不是对象 → 回空对象、计 **0**（不是 1）──
    # Why 只有一格：`undefined` 与 `null` 在 Python 侧都对应 `None`，期望值完全一样，
    # 而 `node.get("positions")` 把两者都回成 `None`——所以一条用例覆盖两格。
    # （这不是"我们合并了两种情况"：两种入参在 `sanitize_canvas_positions` 里走同一个分支。）
    ("A1/A2 positions 缺键（JS undefined）或为 null", None, {}, True, 0),
    ("A3 positions = []", [], {}, True, 0),
    ("A4 positions = 'x'", "x", {}, True, 0),
    ("A5 positions = 5", 5, {}, True, 0),
    ("A6 positions = true", True, {}, True, 0),
    # ── B 组：某个 mode 键的值不是对象 → 丢该键、计 1 ──────────────
    ("B1 {freeform:null}", {"freeform": None}, {}, True, 1),
    ("B2 {freeform:[]}", {"freeform": []}, {}, True, 1),
    ("B3 {freeform:'x'}", {"freeform": "x"}, {}, True, 1),
    ("B4 {freeform:5}", {"freeform": 5}, {}, True, 1),
    # ── C 组：x / y 不是有限数 → 丢该键、计 1。★ 判据不做隐式转换 ──
    ("C1 {x:'1',y:2} 字符串", {"freeform": {"x": "1", "y": 2}}, {}, True, 1),
    ("C2 {x:NaN,y:2}", {"freeform": {"x": float("nan"), "y": 2}}, {}, True, 1),
    ("C3 {x:1,y:Infinity}", {"freeform": {"x": 1, "y": float("inf")}}, {}, True, 1),
    ("C4 {x:1} 缺 y", {"freeform": {"x": 1}}, {}, True, 1),
    ("C5 {} 两者都缺", {"freeform": {}}, {}, True, 1),
    ("C6 {x:null,y:2}", {"freeform": {"x": None, "y": 2}}, {}, True, 1),
    ("C7 {x:true,y:2} ★ Python 的 bool 是 int", {"freeform": {"x": True, "y": 2}}, {}, True, 1),
    ("C8 {x:[],y:2}", {"freeform": {"x": [], "y": 2}}, {}, True, 1),
    ("C9 {x:-0,y:2} ★ -0 是有限数", {"freeform": {"x": -0.0, "y": 2}}, {"freeform": {"x": -0.0, "y": 2}}, False, 0),
    # ── D 组：多余键 / 干净 ────────────────────────────────────────
    ("D1 {x:1,y:2,z:9} 多余键", {"freeform": {"x": 1, "y": 2, "z": 9}}, {"freeform": {"x": 1, "y": 2}}, True, 1),
    ("D2 {x:1,y:2} 干净", {"freeform": {"x": 1, "y": 2}}, {"freeform": {"x": 1, "y": 2}}, False, 0),
    ("D3 {y:2,x:1} 干净·键序反", {"freeform": {"y": 2, "x": 1}}, {"freeform": {"y": 2, "x": 1}}, False, 0),
    # ── E 组：mode 键的合法性 ──────────────────────────────────────
    ("E1 {bogusmode:{x:5,y:6}} 非法键", {"bogusmode": {"x": 5, "y": 6}}, {}, True, 1),
    ("E2 {workflow:{x:1,y:2}} 合法键", {"workflow": {"x": 1, "y": 2}}, {"workflow": {"x": 1, "y": 2}}, False, 0),
    ("E3 {} 空对象 → **没变**", {}, {}, False, 0),
    ("J4 {0:{x:1,y:2}} 数字键", {0: {"x": 1, "y": 2}}, {}, True, 1),
    ("J5 {Freeform:{x:1,y:2}} 大小写不符", {"Freeform": {"x": 1, "y": 2}}, {}, True, 1),
    ("J6 {x:1.0,y:2} 整数值浮点", {"freeform": {"x": 1.0, "y": 2}}, {"freeform": {"x": 1.0, "y": 2}}, False, 0),
    ("J7 {x:1e21,y:2} 巨数", {"freeform": {"x": 1e21, "y": 2}}, {"freeform": {"x": 1e21, "y": 2}}, False, 0),
    # ── F / J 组：混合输入与键序 ──────────────────────────────────
    (
        "F1 混合输入 {freeform:{x,y,z}, bogusmode:{x,y}}",
        {"freeform": {"x": 1, "y": 2, "z": 9}, "bogusmode": {"x": 5, "y": 6}},
        {"freeform": {"x": 1, "y": 2}},
        True,
        2,
    ),
    (
        "J1 丢弃键在前",
        {"bogus": {"x": 5, "y": 6}, "freeform": {"x": 1, "y": 2, "z": 9}},
        {"freeform": {"x": 1, "y": 2}},
        True,
        2,
    ),
    (
        "J2 两个 mode 都活·插入序保留",
        {"workflow": {"x": 1, "y": 2, "z": 3}, "freeform": {"x": 4, "y": 5}},
        {"workflow": {"x": 1, "y": 2}, "freeform": {"x": 4, "y": 5}},
        True,
        1,
    ),
    (
        "J3 ★ 别的键触发重建 → freeform 的键序被归一成 {x,y}",
        {"freeform": {"y": 2, "x": 1}, "bogus": {"x": 5, "y": 6}},
        {"freeform": {"x": 1, "y": 2}},
        True,
        1,
    ),
]


@pytest.mark.parametrize(
    "label, value, expected_positions, expected_changed, expected_count",
    _POSITION_CASES,
    ids=[case[0] for case in _POSITION_CASES],
)
def test_位置归一化逐格对上固化表(
    label: str,
    value: object,
    expected_positions: dict[str, Any],
    expected_changed: bool,
    expected_count: int,
) -> None:
    result = sanitize_canvas_positions(value)
    assert dict(result.positions) == expected_positions
    assert result.changed is expected_changed
    assert result.repaired_position_count == expected_count


def test_C9_负零被保留而不是折成零() -> None:
    """`-0.0` 是有限数（用例 C9 期望 `changed:false`），所以 -0 要原样留下。

    Why 单开一条：`-0.0 == 0.0` 在 Python 里为真，上面那张表的 `==` 断言
    **区分不出**它俩。判据必须落在符号位上。
    """
    result = sanitize_canvas_positions({"freeform": {"x": -0.0, "y": 2}})
    assert result.changed is False
    kept = result.positions["freeform"]["x"]
    assert kept == 0.0
    assert math.copysign(1.0, kept) == -1.0


def test_J3_键序被归一_而_D3_键序原样() -> None:
    """重建是无条件的：只要**别的** mode 触发了重建，活下来的 mode 也换成新的 `{x,y}`。

    用例 J3：`{freeform:{y:2,x:1}, bogus:{...}}` → `{"freeform":{"x":1,"y":2}}`（键序 `x` 在前）。
    用例 D3：`{freeform:{y:2,x:1}}` 单独出现 → `changed:false`，键序仍是 `y` 在前。
    """
    rebuilt = sanitize_canvas_positions({"freeform": {"y": 2, "x": 1}, "bogus": {"x": 5, "y": 6}})
    assert list(rebuilt.positions["freeform"].keys()) == ["x", "y"]

    untouched = sanitize_canvas_positions({"freeform": {"y": 2, "x": 1}})
    assert untouched.changed is False
    assert list(untouched.positions["freeform"].keys()) == ["y", "x"]


def test_入参一个字节都不动() -> None:
    """`sanitize_canvas_positions` 与 `sanitize_canvas_file_node_positions` 都**不原地改入参**。

    这不是"顺手保证"——`prune` 与哈希去重都拿入参对象当基线，被就地改过会让
    "这次保存变没变"失去依据。
    """
    value = {"freeform": {"x": 1, "y": 2, "z": 9}, "bogusmode": {"x": 5, "y": 6}}
    sanitize_canvas_positions(value)
    assert list(value["freeform"].keys()) == ["x", "y", "z"]
    assert list(value.keys()) == ["freeform", "bogusmode"]

    node = {"id": "n1", "type": "text", "positions": {"freeform": {"x": 1, "y": 2, "z": 9}}}
    sanitize_canvas_file_node_positions([node])
    assert list(node["positions"]["freeform"].keys()) == ["x", "y", "z"]
    assert list(node.keys()) == ["id", "type", "positions"]


def test_干净时返回的是入参对象本身() -> None:
    """同一性，不是"内容相等的新对象"：`changed=False` 时回的是入参对象本身
    （`SanitizedPositions` / `SanitizedNodes` / `CanvasPositionCanonicalization`
    的 docstring 都写明这一点）。

    干净快照不应触发无谓的缓存失效——判据必须是 `is`。
    """
    clean_value = {"freeform": {"x": 1, "y": 2}}
    assert sanitize_canvas_positions(clean_value).positions is clean_value

    clean_node = {"id": "n2", "type": "text", "positions": {"freeform": {"x": 3, "y": 4}}}
    nodes = [{"id": "n1", "type": "text"}, clean_node]
    result = sanitize_canvas_file_node_positions(nodes)
    assert result.nodes is not nodes
    assert result.nodes[1] is clean_node  # 干净节点没被换掉

    all_clean = [clean_node]
    assert sanitize_canvas_file_node_positions(all_clean).nodes is all_clean

    canvas = {"version": 1, "mode": "workflow", "nodes": all_clean, "edges": []}
    outcome = canonicalize_canvas_positions(canvas)
    assert outcome.changed is False
    assert outcome.canvas is canvas


# ── 节点级：`src/canvas/position_canonical.py` 的 `sanitize_canvas_file_node_positions` ──


def _node_result(nodes: object) -> tuple[list[Any], bool, int, int]:
    result = sanitize_canvas_file_node_positions(nodes)
    return (
        [dict(node) for node in result.nodes],
        result.changed,
        result.repaired_node_count,
        result.repaired_position_count,
    )


def test_G2_节点缺_positions_键_会被补上空对象() -> None:
    """用例 G2 —— **这一格会改盘**：一个从没放过位置的节点，写盘后会多出 `positions: {}`。

    连带后果：写盘后每个节点都带 `positions` 键。这是契约的一部分
    （`src/canvas/position_canonical.py` 模块 docstring 的「四条容易改错的行为」第 2 条），
    别把它当"多余的补丁"删掉。
    """
    nodes, changed, node_count, position_count = _node_result([{"id": "n1", "type": "text"}])
    assert nodes == [{"id": "n1", "type": "text", "positions": {}}]
    assert (changed, node_count, position_count) == (True, 1, 0)


def test_G7_缺_positions_计数落在节点上而不是位置上() -> None:
    """用例 G7：两个这种节点 → `repairedNodeCount=2` 而 `repairedPositionCount=0`。

    Why 值得单钉：两个计数被当成同一个东西时，日志里的"修了 0 个位置"会被读成"什么都没修"。
    """
    nodes, changed, node_count, position_count = _node_result(
        [{"id": "n1", "type": "text"}, {"id": "n2", "type": "text"}]
    )
    assert nodes == [
        {"id": "n1", "type": "text", "positions": {}},
        {"id": "n2", "type": "text", "positions": {}},
    ]
    assert (changed, node_count, position_count) == (True, 2, 0)


def test_G6_位置计数按位置累加而不是按节点() -> None:
    """用例 G6：两个脏节点，一个贡献 2 个位置、一个贡献 1 个 → `nodeCount=2, positionCount=3`。"""
    nodes, changed, node_count, position_count = _node_result(
        [
            {"id": "n1", "type": "text", "positions": {"freeform": {"x": 1, "y": 2, "z": 9}, "bogusmode": {"x": 5, "y": 6}}},
            {"id": "n2", "type": "text", "positions": {"freeform": {"x": "1", "y": 4}}},
        ]
    )
    assert nodes == [
        {"id": "n1", "type": "text", "positions": {"freeform": {"x": 1, "y": 2}}},
        {"id": "n2", "type": "text", "positions": {}},
    ]
    assert (changed, node_count, position_count) == (True, 2, 3)


def test_G4_空_positions_对象算干净() -> None:
    """用例 G4：`positions: {}` 不触发任何修补（没有任何 mode 键可迭代）。"""
    nodes, changed, node_count, position_count = _node_result(
        [{"id": "n1", "type": "text", "positions": {}}]
    )
    assert nodes == [{"id": "n1", "type": "text", "positions": {}}]
    assert (changed, node_count, position_count) == (False, 0, 0)


def test_G1_空_nodes_数组算干净() -> None:
    nodes, changed, node_count, position_count = _node_result([])
    assert (nodes, changed, node_count, position_count) == ([], False, 0, 0)


def test_节点上_positions_的位置保持原键位() -> None:
    """用例 H4：`{**node, "positions": ...}` 重建后节点键序是 `["id","type","data","positions"]`
    —— `positions` **没被挪到末尾**。落盘字节因此可预测。"""
    nodes, _, _, _ = _node_result(
        [{"id": "n1", "type": "text", "data": {"a": 1}, "positions": {"freeform": {"x": 1, "y": 2, "z": 9}}}]
    )
    assert list(nodes[0].keys()) == ["id", "type", "data", "positions"]


# ── 上游坏形状（这一层**不校验**，直接抛 `TypeError`）─────────────────


def test_nodes_不是数组时抛_TypeError() -> None:
    """`nodes` 不是数组时抛 `TypeError`。

    Why 必须守卫而不是"让它自然失败"：Python 里对 dict 迭代得到的是**键**、
    对字符串迭代得到的是**字符**——不守卫会静默产出一串垃圾节点，比抛错坏得多。
    """
    with pytest.raises(TypeError):
        sanitize_canvas_file_node_positions({"a": 1})
    with pytest.raises(TypeError):
        sanitize_canvas_file_node_positions("ab")


def test_节点元素不是对象时抛_TypeError() -> None:
    """节点元素不是对象时抛 `TypeError`——`null` 与**标量**（`5` / `"xy"`）一视同仁。

    Why 标量也抛：Python 的属性访问没有装箱与隐式转换可依赖（`5` 展不成 `{}`、
    `"xy"` 展不成 `{0:"x",1:"y"}`）。模拟那层转换等于手写一套强制转换规则，
    所以标量元素按"非对象"抛 `TypeError`（见 `sanitize_canvas_file_node_positions`
    的 docstring 末段）。
    """
    with pytest.raises(TypeError):
        sanitize_canvas_file_node_positions([None])
    with pytest.raises(TypeError):
        sanitize_canvas_file_node_positions([5])


def test_canvas_坏形状时抛_TypeError() -> None:
    """`canvas` 不是对象、或 `canvas.nodes` 取不到时抛 `TypeError`。

    含 `nodes` **缺键**那一格：Python 直写 `canvas["nodes"]` 会抛 `KeyError`
    （类型不同），所以显式对齐成 `TypeError`（见 `canonicalize_canvas_positions`
    的 docstring）。
    """
    with pytest.raises(TypeError):
        canonicalize_canvas_positions({"version": 1, "mode": "workflow"})
    with pytest.raises(TypeError):
        canonicalize_canvas_positions(None)
    with pytest.raises(TypeError):
        canonicalize_canvas_positions({"version": 1, "mode": "workflow", "nodes": None})


def test_画布脏时_nodes_的键位不挪() -> None:
    """用例 H1：`{**canvas, "nodes": ...}` 重建后键序是 `version, mode, edges, nodes`
    —— `nodes` **没被挪到末尾**（它本来就是已有的键）。落盘字节因此可预测。"""
    canvas = {
        "version": 1,
        "mode": "workflow",
        "edges": [],
        "nodes": [{"id": "n1", "type": "text", "positions": {"freeform": {"x": 1, "y": 2, "z": 9}}}],
    }
    outcome = canonicalize_canvas_positions(canvas)
    assert outcome.changed is True
    assert list(outcome.canvas.keys()) == ["version", "mode", "edges", "nodes"]
    assert outcome.canvas["nodes"][0]["positions"] == {"freeform": {"x": 1, "y": 2}}


def test_原_canvas_的_nodes_数组不被换掉() -> None:
    """用例 K5：脏输入下会造一份**新的**画布对象，但**入参**的 `nodes` 一个字都没动。"""
    nodes = [{"id": "n1", "type": "text"}]
    canvas = {"version": 1, "mode": "workflow", "nodes": nodes, "edges": []}
    canonicalize_canvas_positions(canvas)
    assert canvas["nodes"] is nodes
    assert list(nodes[0].keys()) == ["id", "type"]


def test_合法_mode_集合就是_CanvasMode_的两个值() -> None:
    """`VALID_CANVAS_MODES` 取自 `src/canvas/constants.py` 的 `CANVAS_MODES`：只有两个
    小写值（`freeform` / `workflow`），没有枚举反向映射的成员名。用例 J5 钉住"大小写敏感"。"""
    assert VALID_CANVAS_MODES == frozenset({"freeform", "workflow"})


@pytest.mark.parametrize(
    "value, expected",
    [
        ({"x": 1, "y": 2}, True),
        ({"x": -0.0, "y": 2}, True),
        ({"x": 1e21, "y": 2}, True),
        ({"x": "1", "y": 2}, False),
        ({"x": True, "y": 2}, False),
        ({"x": None, "y": 2}, False),
        ({"x": float("nan"), "y": 2}, False),
        ({"x": 1, "y": float("inf")}, False),
        ({"x": 1}, False),
        ({"x": [], "y": 2}, False),
        (None, False),
        ([], False),
        ("x", False),
        (5, False),
        (True, False),
    ],
    ids=[
        "整数",
        "负零",
        "巨数",
        "字符串",
        "布尔★",
        "null",
        "NaN",
        "Infinity",
        "缺y",
        "数组",
        "null容器",
        "数组容器",
        "字符串容器",
        "数字容器",
        "布尔容器",
    ],
)
def test_is_finite_canvas_position_逐格对上固化表(value: object, expected: bool) -> None:
    """用例 C1-C9 与 A2-A6 的那条前置判据。"""
    assert is_finite_canvas_position(value) is expected


# ══════════════════════════════════════════════════════════════════════
# ★ 后果在盘上：走真实的写路径，断言 canvas.json 的字节
# ══════════════════════════════════════════════════════════════════════


async def test_落盘后没有_bogusmode_也没有_z(tmp_path: Path) -> None:
    """存一份含 `{"freeform":{"x":1,"y":2,"z":9}, "bogusmode":{"x":5,"y":6}}` 的画布，
    落盘后 `bogusmode` 被剥掉、`{x,y,z}` 被压成 `{x,y}`。

    为什么断言**字节**而不是返回值：这条的后果长在盘上——权威画布文件里多了非法 mode 键
    与三字段位置，返回值对不对根本不改变这件事。

    ⚠️ 这里把适配器**显式**摆在调用点上，测的是适配器 + 写路径；"不显式调用"的
    端到端路径由 `test_接线落地_不显式调用适配器_落盘字节同样归一化` 覆盖。
    """
    canvas_path = tmp_path / "canvas.json"
    canvas: dict[str, Any] = {
        "version": 1,
        "mode": "workflow",
        "nodes": [
            {
                "id": "n1",
                "type": "text",
                "positions": {"freeform": {"x": 1, "y": 2, "z": 9}, "bogusmode": {"x": 5, "y": 6}},
            }
        ],
        "edges": [],
    }

    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=canonicalize_positions(canvas), source="renderer")

    # 先断言盘上真的有东西（不然下面的"没有 X"会以"文件不存在"的方式假绿）
    assert canvas_path.exists()
    raw = canvas_path.read_bytes()
    text = raw.decode("utf-8")

    assert "bogusmode" not in text
    assert '"z"' not in text

    persisted = json.loads(text)
    assert persisted["nodes"][0]["positions"] == {"freeform": {"x": 1, "y": 2}}


async def test_接线落地_不显式调用适配器_落盘字节同样归一化(tmp_path: Path) -> None:
    """★ 接线钉子：**不显式调用** `canonicalize_positions` 的端到端用例。

    上面那条落盘用例把适配器摆在调用点上，测不出"接线被删掉"——`replace_canvas`
    自己在结构闸之前调归一化（`src/canvas/service.py` 的 `_persist_pipeline` 经
    `_canonicalize_canvas_container`）。这一条喂**原始**脏画布，断言盘上字节归一：
    如果哪一天接线被删，本文件其余用例照样全绿，只有这一条红。
    """
    canvas_path = tmp_path / "canvas.json"
    canvas: dict[str, Any] = {
        "version": 1,
        "mode": "workflow",
        "nodes": [
            {
                "id": "n1",
                "type": "text",
                "positions": {"freeform": {"x": 1, "y": 2, "z": 9}, "bogusmode": {"x": 5, "y": 6}},
            }
        ],
        "edges": [],
    }

    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=canvas, source="renderer")

    assert canvas_path.exists()
    text = canvas_path.read_bytes().decode("utf-8")
    assert "bogusmode" not in text
    assert '"z"' not in text
    assert json.loads(text)["nodes"][0]["positions"] == {"freeform": {"x": 1, "y": 2}}


async def test_落盘后缺_positions_的节点被补上空对象(tmp_path: Path) -> None:
    """用例 G2 的**盘上后果**：节点没有 `positions` 键 → 写盘后多出 `positions: {}`。

    这一格容易被当成"多写了字段"，但它是归一化的契约：写侧在结构闸之前跑
    `canonicalize_positions`（`src/canvas/service.py` 的 `_persist_pipeline` 第 ① 步，
    经 `_canonicalize_canvas_container`）。
    """
    canvas_path = tmp_path / "canvas.json"
    canvas: dict[str, Any] = {
        "version": 1,
        "mode": "workflow",
        "nodes": [{"id": "n1", "type": "text"}],
        "edges": [],
    }

    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=canonicalize_positions(canvas), source="renderer")

    persisted = json.loads(canvas_path.read_text(encoding="utf-8"))
    assert persisted["nodes"][0] == {"id": "n1", "type": "text", "positions": {}}


async def test_落盘后键序被归一为_x_在前(tmp_path: Path) -> None:
    """用例 J3 的**盘上后果**：`{y:2,x:1}` 本身是干净的（2 键、两个有限数），
    但**同一个节点里另一个 mode 触发重建**时，它会被一并重建成 `{x,y}`。

    Why 钉字节序：JSON 的键序在 `json.dumps` 里就是**写入顺序**，落盘字节因此不同。
    只看"值相等"的用例对这格是瞎的（`{y:2,x:1}` 与 `{x:1,y:2}` 解析后相等）。
    """
    canvas_path = tmp_path / "canvas.json"
    canvas: dict[str, Any] = {
        "version": 1,
        "mode": "workflow",
        "nodes": [
            {
                "id": "n1",
                "type": "text",
                "positions": {"freeform": {"y": 2, "x": 1}, "bogusmode": {"x": 5, "y": 6}},
            }
        ],
        "edges": [],
    }

    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=canonicalize_positions(canvas), source="renderer")

    text = canvas_path.read_text(encoding="utf-8")
    persisted = json.loads(text)
    assert persisted["nodes"][0]["positions"] == {"freeform": {"x": 1, "y": 2}}
    assert list(persisted["nodes"][0]["positions"]["freeform"].keys()) == ["x", "y"]
    # 键序在**落盘文本**里也必须一样。Why 不走"缩进对齐"的字面量：缩进是
    # `atomic_write_json` 的事，跟着它变会让这条断言在无关的改动上假红。
    # 真正要钉的是"x 出现在 y 之前"。
    positions_block = text[text.index('"freeform"') :]
    assert positions_block.index('"x"') < positions_block.index('"y"')
