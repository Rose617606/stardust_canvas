"""`canvas/json_finite.py`：那条规则**只有一处**，三处调用点**产出一致**。

规则本身（非有限数 → `None`）只在 `json_finite` 一处实现，三处调用点共用：

- `persistence` 与 `backup`：`_js_json_value` 都委托给 `json_finite`；
- `plugin_data`：`_storage_number_shape` 的浮点那一支也委托给 `json_finite`。

三处谁也不自带拷贝，**改一处三处一起变**，交叉断言钉住一致性——
这个文件钉两件事：

| 钉什么 | 怎么钉 |
|---|---|
| **规则只有一处** | 把 `json_finite.finite_json_number` 换成一个返回哨兵的假函数，**三处都得把哨兵交出来**。谁再抄一份实现，它不会看那个名字 → 当场红 |
| **三处产出一致** | 同一份语料（非有限数嵌在好几层里）喂三处，逐个叶子比 |

**期望值就是本产品的落盘口径**：非有限浮点写成 `null`、其余值原样（含键序）。
逐条语料与期望另由 `tests/fixtures/json_finite_cases.json` 钉住
（见 `tests/canvas/test_json_finite_contract.py`）。
"""

import json
import math

import pytest

from canvas import backup, json_finite, persistence, plugin_data

# 三处调用点。`plugin_data` 那一处只共用**规则**（它还有整值浮点与键序两件
# 自己的口径），所以它在语料里只参加"非有限数"那一半。
THREE_CALL_SITES = (persistence, backup, plugin_data)


def _non_finite_corpus() -> list:
    """语料：非有限数嵌在**深度不同的每一种容器**里。

    ⚠️ 刻意避开"整值浮点"（`1.0` / `-0.0`）与"下标样键"（`"0"`）：
    那两格上 `plugin_data` 有它自己的口径（写整数、按 JS 键序重排），
    与这条规则无关——混进来会让"三处一致"这条断言名不副实。
    """
    return [
        math.nan,
        math.inf,
        -math.inf,
        {"a": math.nan},
        {"a": math.inf, "b": -math.inf},
        [math.nan, math.inf],
        {"a": {"b": {"c": math.nan}}},
        {"a": [{"b": math.inf}]},
        {"ok": 1.5, "bad": math.nan, "tail": [1.5, {"deep": -math.inf}]},
        [[[math.nan]]],
        (math.nan, 1.5),  # tuple 那一支（`json.dumps` 也把它当数组）
        "NaN",
        {"a": None, "b": True, "c": "x"},
    ]


def _expect_none_at_non_finite(value):
    """把语料里每个非有限数换成 `None` 之后的形状（期望值，逐个叶子现算）。"""
    if isinstance(value, dict):
        return {key: _expect_none_at_non_finite(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_expect_none_at_non_finite(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


@pytest.mark.parametrize("value", _non_finite_corpus())
def test_三处调用点产出一致(value) -> None:
    """★ 同一份语料喂三处，**逐个叶子**比。

    三处产出一致由这一条钉住：同一份语料、逐个叶子比，
    任何一处另写一份实现都会在这里露出来。

    `plugin_data` 那一路只参加这一半（它的整值浮点 / 键序是另一条口径，
    见第四个用例）——本语料已经把那两格避开了。
    """
    expected = _expect_none_at_non_finite(value)
    assert persistence._js_json_value(value) == expected
    assert backup._js_json_value(value) == expected
    assert plugin_data._storage_number_shape(value) == expected


@pytest.mark.parametrize("value", _non_finite_corpus())
def test_两处递归完全同形_且能落成合法_JSON(value) -> None:
    """`persistence` 与 `backup` 两份产出同形，而且产物是**合法 JSON**。

    Why 两者一起断：两者共用 `json_finite` 同一份递归，产出必须同形。
    再跑一遍 `json.dumps(..., allow_nan=False)` 直接验**读得回来**——
    这条规则的**唯一目的**就是让严格解析器读得回来（本产品把 `NaN` 写成 `null`，
    而 `json.dumps(NaN)` 写出的是**字面量 `NaN`**）。
    """
    ours = persistence._js_json_value(value)
    assert ours == backup._js_json_value(value)
    # `allow_nan=False` 就是"不许出现 NaN / Infinity 字面量"的闸：
    # 它若能抛，说明这条规则漏了一格。
    json.dumps(ours, allow_nan=False)


def test_整值浮点与键序是_plugin_那一路自己的口径() -> None:
    """**刻意不同**的两格，写在明面上，免得下次有人把它们"统一"掉。

    本产品的紧凑 JSON 文本里，整值浮点写成整数。

    | 输入 | `plugin_data._storage_number_shape` | `persistence` / `backup` |
    |---|---|---|
    | `{"a": 1.0}` | `{"a": 1}`（写整数） | `{"a": 1.0}`（保持 1.0） |
    | `{"b": 2, "0": 1}` | 键序重排成 `{"0": 1, "b": 2}` | 插入序不变 |

    它们各自服务一个真要落盘的东西：插件数据要的是**与紧凑文本字节一致**；
    画布文件要的是**画布这一侧的规范化字节**（那一层的整值浮点由别的闸管）。
    合并这两条口径 = 换掉其中一处的行为，不在收拢这条规则的范围内。
    """
    assert plugin_data._storage_number_shape({"a": 1.0}) == {"a": 1}
    assert persistence._js_json_value({"a": 1.0}) == {"a": 1.0}
    assert backup._js_json_value({"a": 1.0}) == {"a": 1.0}

    assert list(plugin_data._storage_number_shape({"b": 2, "0": 1})) == ["0", "b"]
    assert list(persistence._js_json_value({"b": 2, "0": 1})) == ["b", "0"]


def test_规则只有一处_哨兵钉死(monkeypatch: pytest.MonkeyPatch) -> None:
    """★★ 这条是**机制**，不是行为：把规则换掉，三处都得跟着换。

    做法：把 `json_finite.finite_json_number` 换成一个"永远回哨兵"的假函数，然后看
    三处调用点的产出里有没有那个哨兵。

    | 谁 | 怎么走到那个名字 |
    |---|---|
    | `persistence._js_json_scalar` | `json_finite.finite_json_number(value)` |
    | `persistence._js_json_value` / `backup._js_json_value` | `json_finite.finite_json_value` → 内部调它 |
    | `plugin_data._storage_number_shape` | 浮点那一支调它 |

    **谁要是再抄一份"非有限数 → None"的实现，它不会查这个被换掉的名字**，
    这条就红。这正是「规则只有一处」的含义：实现只有一份，改坏它三处一起红。
    """
    sentinel = object()
    monkeypatch.setattr(json_finite, "finite_json_number", lambda value: sentinel)

    assert persistence._js_json_scalar(math.nan) is sentinel
    assert persistence._js_json_value({"a": math.nan}) == {"a": sentinel}
    assert persistence._js_json_value([math.nan, {"b": math.inf}]) == [
        sentinel,
        {"b": sentinel},
    ]
    assert backup._js_json_value({"a": math.nan}) == {"a": sentinel}
    assert plugin_data._storage_number_shape({"a": math.nan}) == {"a": sentinel}
    # ⚠️ 被换掉之后**连 `1` 也成了哨兵**——这是对的，而且是这条测试能成立的原因：
    # `finite_json_value` 把**每一个叶子**都交给规则，规则自己决定要不要改写
    # （它只改写非有限数）。规则要是漏了一条出口，这里就看得见。
    assert persistence._js_json_value({"a": 1}) == {"a": sentinel}
    # 容器那一层不经过规则（只递归下去）——哨兵只从**叶子**那一处来
    assert persistence._js_json_value({"a": {}}) == {"a": {}}
    assert persistence._js_json_value({"a": []}) == {"a": []}


def test_规则本体_非有限数之外一个都不碰() -> None:
    """`finite_json_number` 只碰 `float` 里的非有限数——其余一律不碰（含**身份**）。"""
    assert json_finite.finite_json_number(math.nan) is None
    assert json_finite.finite_json_number(math.inf) is None
    assert json_finite.finite_json_number(-math.inf) is None
    # 有限数保持数值
    assert json_finite.finite_json_number(1.5) == 1.5
    assert json_finite.finite_json_number(0.0) == 0.0
    # `int` 不在这一支里：`10**400` 在 Python 是整数、到双精度才溢出，
    # 那个岔口由调用方（`node_size._is_unusable_size_operand` 那一族）在更前面挡。
    huge = 10**400
    assert json_finite.finite_json_number(huge) is huge
    # 布尔 / `None` / 字符串不碰（**不是**"把一切都当数字"那一套：`False` 不是 0）
    assert json_finite.finite_json_number(True) is True
    assert json_finite.finite_json_number(None) is None
    assert json_finite.finite_json_number("NaN") == "NaN"
