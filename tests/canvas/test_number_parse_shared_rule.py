"""`canvas/number_parse.py`：那条 `Number()` 规则**只有一处**，三处端口**产出一致**。

这个文件补上原先缺的交叉断言：`_js_number` 与 `canvas.group_ops._js_to_number`
是第二对同源实现——两处各自维护一份"什么算合法数字字面量"，没有交叉断言，
两处会各自漂。

**"会各自漂"不是假设——它已经发生了**：`canvas/gateway_telemetry._js_number` 是
`server/app.py` 那份的同义复制，补 `0b`/`0o` 之后没跟着改：

| 输入 | JS `Number()` | `gateway_telemetry` 旧那份 |
|---|---|---|
| `"0b10"` / `"0o17"` | `2` / `15` | `None` |
| `"-0x1f"` | `NaN` | **`-31.0`** |
| `"1_000"` | `NaN` | **`1000.0`** |
| `"inf"` | `NaN` | **`inf`** |

这个文件补两件原先没有的东西：

| 钉什么 | 怎么钉 |
|---|---|
| **规则只有一处**（机制） | 把 `number_parse.number_from_string` 换成一个回哨兵的假函数，**三处都得把哨兵交出来**。谁再抄一份"串 → 数"的实现，它不会看那个名字 → 当场红 |
| **三处产出一致** | 同一份串语料喂三处，把出口约定（`None` / `math.nan`）归一到同一个记号后逐个比 |
| **与 JS `Number()` 一致** | 同一份语料另有 **Node 运行时**的期望值（见 `ORIGINAL_NUMBER` 那张表） |

**期望值的来源**：在 Node 运行时里对 `ORIGINAL_NUMBER` 的每个键调用 `Number()`
取值（`NaN` 记为 `NaN`，其余取字符串形式），结果即那张表。

**四处刻意不同**的两支写在明面上（见最后两个用例）：出口约定与非标量处理——
**"长得像"不等于"是同一个"**，把它们统一会改几何或放行一批 DTO 入参。
"""

from __future__ import annotations

import math
from typing import Any

import pytest

from canvas import gateway_telemetry, group_ops, number_parse
from server.app import _js_number as app_py_number

# Node `Number(s)` 的运行时结果（`NaN` 用 `None` 表示，与我们的出口约定对齐）。
ORIGINAL_NUMBER: dict[str, float | None] = {
    "0b10": 2.0,
    "0B10": 2.0,
    "0o17": 15.0,
    "0O17": 15.0,
    "0x10": 16.0,
    "0X1F": 31.0,
    "-0x1f": None,
    "+0o17": None,
    "-0b10": None,
    "0x1_0": None,
    "0x": None,
    "1_000": None,
    "1e3": 1000.0,
    "1E3": 1000.0,
    "1.": 1.0,
    ".5": 0.5,
    "+5": 5.0,
    "inf": None,
    "infinity": None,
    "nan": None,
    "NaN": None,
    "Infinity": math.inf,
    "-Infinity": -math.inf,
    "5abc": None,
    "5 ": 5.0,
    "\u008512": None,
    "": 0.0,
    " ": 0.0,
    "﻿": 0.0,
    "﻿12": 12.0,
    "\u001c12": None,
}

CORPUS: list[str] = list(ORIGINAL_NUMBER)


def _as_nan_or_value(value: Any) -> Any:
    """把两套出口约定归一到同一种记号：`None`（app.py / telemetry）与 `math.nan`
    （group_ops）都表示"JS 的 NaN"。**只在本文件里归一**——三处的真出口不动。"""
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    return value


def _three_ports(text: str) -> tuple[Any, Any, Any]:
    return (
        _as_nan_or_value(app_py_number(text)),
        _as_nan_or_value(gateway_telemetry._js_number(text)),
        _as_nan_or_value(group_ops._js_to_number(text)),
    )


@pytest.mark.parametrize("text", CORPUS)
def test_三处端口一致(text: str) -> None:
    """★ 同一份串语料：**三处 + Node `Number()`** 四个值必须相等（期望值来自 Node 运行时）。"""
    app_value, telemetry_value, group_value = _three_ports(text)
    expected = ORIGINAL_NUMBER[text]
    assert app_value == expected, (text, "app.py", app_value, expected)
    assert telemetry_value == expected, (text, "gateway_telemetry", telemetry_value, expected)
    assert group_value == expected, (text, "group_ops", group_value, expected)


@pytest.mark.parametrize("text", CORPUS)
def test_三处端口彼此一致(text: str) -> None:
    """★ 交叉断言：三处**互相**也得一致（Node `Number()` 那一列是另一条独立证据）。

    这一条就是那笔账缺的那半句"我们怎么知道三处一致"——原先是三份拷贝、
    没有断言；现在三处都过 `number_parse`，这条把它钉成机制。
    """
    app_value, telemetry_value, group_value = _three_ports(text)
    assert app_value == telemetry_value == group_value, (
        text,
        app_value,
        telemetry_value,
        group_value,
    )


def test_规则只有一处_哨兵钉死(monkeypatch: pytest.MonkeyPatch) -> None:
    """★★ 这条是**机制**，不是行为：把规则换掉，三处都得跟着换。

    做法：把 `number_parse.number_from_string` 换成一个"永远回哨兵"的假函数，
    然后看三处对**一个合法数字串**的产出里有没有那个哨兵。

    | 谁 | 怎么走到那个名字 |
    |---|---|
    | `server/app.py._js_number` | 薄壳 → `number_parse.parse_number` → 字符串那一支调它 |
    | `canvas/gateway_telemetry._js_number` | 同上（薄壳） |
    | `canvas/group_ops._js_to_number` | 字符串那一支直接调它 |

    **谁要是再抄一份"串 → 数"的实现，它不会查这个被换掉的名字**，这条就红。
    这正是原来那三份拷贝缺的东西：那时把 `gateway_telemetry` 那份改坏，
    `app.py` 那份照样绿——而它们**真的就这么漂了**（见模块 docstring 那张表）。
    """
    sentinel = object()
    monkeypatch.setattr(number_parse, "number_from_string", lambda text: sentinel)

    assert app_py_number("800") is sentinel
    assert gateway_telemetry._js_number("800") is sentinel
    assert group_ops._js_to_number("800") is sentinel
    # 非字符串**不走**那条规则（三处各自的包装那一半）——所以它们不受影响：
    assert app_py_number(True) == 1.0
    assert group_ops._js_to_number(True) == 1.0
    # 归一那一层也看得见：group_ops 把 `None` 折成 `nan`，而哨兵不是 `None`
    assert group_ops._js_to_number("0x10") is sentinel


def test_规则本体_三段次序承重() -> None:
    """`number_from_string` 的三段：空串 → 非十进制 → 十进制形状闸。"""
    # 1) 空串是 0（`float("")` 会抛，所以这一支排在最前）
    assert number_parse.number_from_string("") == 0.0
    # 2) 非十进制先判，且**不剥符号**（`Number("-0b10")` 是 NaN）
    assert number_parse.number_from_string("0b10") == 2.0
    assert number_parse.number_from_string("-0b10") is None
    # 3) 十进制先判形状再解析（`float()` 比 `Number()` 宽的那两处）
    assert number_parse.number_from_string("1_000") is None
    assert number_parse.number_from_string("inf") is None
    assert number_parse.number_from_string("1e3") == 1000.0


def test_串那一层_只吃跳过空白的串() -> None:
    """`number_from_string` 的入参**必须先过 `trim_number_text`**（跳空白 + 残留判）。

    两半分开是一条**契约**（docstring 写明）：`trim_number_text` 管"JS 认哪些空白"，
    `number_from_string` 管"这个串是不是合法数字字面量"。所以这里钉住
    "带着空白直接喂会判成 NaN"，免得有人把两步并成一步、静默丢掉空白口径。
    """
    assert number_parse.trim_number_text(" 800 ") == "800"
    assert number_parse.number_from_string(" 800 ") is None  # 没跳空白 → 形状闸不过
    assert number_parse.number_from_string(number_parse.trim_number_text(" 800 ")) == 800.0
    # 5 个 Python 认、JS 不认的码位：`trim_number_text` 那一关就拦掉了
    assert number_parse.trim_number_text("\u008512") is None
    assert number_parse.trim_number_text("\u001c12") is None
    # 而 JS 认的那一集（含 BOM）照跳
    assert number_parse.trim_number_text("﻿12") == "12"


def test_出口约定与非标量_三处刻意不同() -> None:
    """**刻意不同**的两格，写在明面上，免得下次有人把它们"统一"掉。

    | 输入 | `app.py` / `gateway_telemetry` | `group_ops` | 依据 |
    |---|---|---|---|
    | `"1_000"`（非有限数的表现） | `None` | `math.nan` | 出口约定：DTO 侧要"没给"，算术侧要 NaN |
    | `None` | `None` | `0.0` | JS `Number(null)` 是 `0`——**算术那一侧才是对的**，而 DTO 侧 `null` 走不到这里（`@IsOptional` 先挡） |
    | `[5]` | `None` | `5.0` | JS `Number([5])` 是 `5`——算术侧跟着 `String()` 那一支走；DTO 侧**有意不做** ToNumber 的数组分支 |

    这三格**不是没并干净**，是两处的契约本来就不同（见 `number_parse.py` 模块头）。
    谁要把它们统一，先回答：DTO 侧放行 `[800]` 会不会凭空多收下一批入参？
    """
    assert app_py_number("1_000") is None
    assert math.isnan(group_ops._js_to_number("1_000"))
    assert gateway_telemetry._js_number("1_000") is None

    assert app_py_number(None) is None
    assert group_ops._js_to_number(None) == 0.0

    assert app_py_number([5]) is None
    assert group_ops._js_to_number([5]) == 5.0


def test_两个名字撞车的那个函数不是这一族() -> None:
    """`generation_sweep._js_number_text(value: float) -> str` 是**另一个函数**。

    它做的是"数字 → 给日志用的字符串"（相当于 JS 的 `String(n)`），与本模块的
    `trim_number_text`（串 → 跳过空白后的串）只是**名字相近**。这条钉住"它们是两个对象"，
    免得哪天有人看见同名就"顺手合并"。
    """
    from canvas import generation_sweep

    assert generation_sweep._js_number_text is not number_parse.trim_number_text
    assert generation_sweep._js_number_text(1.0) == "1"
    assert number_parse.trim_number_text("1.0") == "1.0"
