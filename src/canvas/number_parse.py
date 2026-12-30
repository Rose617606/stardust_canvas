r"""宽松数字输入解析：**规则只有这一份**。

（首行那个 `r` 前缀是必须的：下面那张表要写 `\|\|` 这种转义，普通串会报
`SyntaxWarning: invalid escape sequence`。）

## 这笔账是怎么欠下的

「把外部输入宽松地读成一个数」在本仓库**有三处端口**，各自服务不同的入口：

| 出处 | 它服务的那一格 | 出口约定 | 非标量（数组/对象） |
|---|---|---|---|
| `server/app.py` 的 `_js_number` | 需要数值转换的 DTO 字段 | `None` = NaN | **非标量走同一出口**（已记录的边界取舍） |
| `canvas/gateway_telemetry.py` 的 `_js_number` | 遥测计数的「取非负整数」 | 同上 | 同上（**同义复制**） |
| `canvas/group_ops.py` 的 `_js_to_number` | 分组几何的取大/取小/加法操作数 | `math.nan` | **走文本化再解析**（空数组 → 0、单元素数组 → 该元素） |

三处**谁也不 import 谁**，于是：

- 第一对里 `gateway_telemetry` 那一份是 `app.py` 的**同义复制**，
  补 `0b`/`0o` 前缀之后**没有跟着改**——**它已经漂了**：
  实测十格里有 6 格不符（`-0x1f` → -31、`1_000` → 1000、`inf` → inf、
  `0b10`/`0o17` → `None`）。这正是"**行为一致是今天的巧合，不是机制保证**"的字面样子。
- 第二处与第一处的**字符串那一半**是同一件事（同样的跳空白 + 整串形状闸 +
  三个非十进制前缀），只是各写了一遍。

## 收的时候**只收规则，不收包装**（与 `json_finite.py` 同一条分法）

**共用的**（本模块）：

1. `trim_text` 跳空白（本产品认的空白集，25 个码位）；
2. **5 个 Python 内建认、本规则不认的空白残留** → NaN（`U+001C`-`U+001F` / `U+0085`）；
3. **空串 → `0`**；
4. **三个非十进制前缀**按各自进制（`0x`/`0b`/`0o`，**大小写都认、不带符号**）；
5. **十进制的整串形状闸**（`NUMBER_LITERAL_RE`）——`1_000` 与 `inf`/`nan` 这两格
   `float()` 比本规则**宽**；
6. 溢出不是错误（`"0x" + "F"*400` 得**无穷**，不是崩）。

**不共用的**（各调用点自己留着，见上表）：出口约定（`None` vs `math.nan`）与
**非标量的三分支**。这不是"没并干净"，是两处的**契约本来就不同**：
`app.py` 那一支服务的是 DTO 字段（非标量是对着入参校验策略的取舍，已记录）；
`group_ops` 那一支服务的是算术（取大/取小会把数组做文本化）。
——**"长得像"不等于"是同一个"**：把 `group_ops` 的非标量分支并进来会改几何；
把 `app.py` 的并成文本化分支会凭空放行一批 DTO 入参。

⚠️ **一处名字相近，别顺手统一**：`generation_sweep._js_number_text(value: float) -> str`
是**另一个函数**（数字 → 给日志用的字符串），与本模块的
`trim_number_text`（串 → 跳过空白后的串）只是**名字相近**。

`tests/canvas/test_number_parse_shared_rule.py` 钉两条：三处**产出一致**（同一份串语料，
期望值来自实测语料）与"**规则只有一处**"（把本模块的规则换成哨兵，三处都得跟着换）。
"""

from __future__ import annotations

import math
import re
from typing import Any

from .value_semantics import trim_text

# Python 的 `int()` / `float()` **多去** 5 个码位（`U+001C`-`U+001F` 与 `U+0085` NEL），
# 而本产品的宽松数字解析不认它们。`trim_text` 按本产品的口径把它们**原样留下**，紧接着内建
# 转换又自己吞掉——`float("\u008512")` 是 12，而按本规则应判 **NaN**。
# 所以数值端口在交给内建之前，先按本产品的口径判一次"串里还有没有这种残留"：
# 这 5 个码位都进不了任何合法数字字面量，出现即 NaN。
#
# Why 不禁用内建自己跳空白（那会连带破坏 `" 12 "`）：本产品认的那 25 个码位由 `trim_text`
# 负责，这里只兜住本产品**不**认、Python 却认的那 5 个。
PYTHON_ONLY_WHITESPACE = "\u001c\u001d\u001e\u001f\u0085"

# 十进制字面量认的**整个串**（**比宽松前缀解析严**：`"5abc"` 两者都拒，但 `"5 "`
# 这边拒、前缀解析收 5）。`Infinity` 单列，因为它是无穷
# 而不是 NaN。`NaN` 那个拼法**不在**表里——它同样判 NaN，
# 与本规则的出口一致（回 `None`），所以不必为它开一格。
NUMBER_LITERAL_RE = re.compile(r"^[+-]?(?:Infinity|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)$")

# 本规则认的三个非十进制前缀。**大小写都认**（`"0B10"` 是 2、
# `"0O17"` 是 15、`"0X1F"` 是 31），所以查表前先 `.lower()`。
NON_DECIMAL_RADIXES = {"0x": 16, "0b": 2, "0o": 8}

# 各进制的合法数字。**不能拿 `int()` 当形状闸**：它接受下划线（`int("1_0", 16)`
# 是 16）与符号（`int("+1", 16)` 是 1），而 `"0x1_0"` / `"0x+1"`
# **都是 NaN**。所以形状由这张表说了算，`int()` 只负责算值。
NON_DECIMAL_DIGITS = {
    16: "0123456789abcdefABCDEF",
    2: "01",
    8: "01234567",
}


def trim_number_text(value: Any) -> str | None:
    """按本产品的口径跳掉首尾空白后的字符串；含不认的空白残留则回 `None`（= NaN）。

    Why 自己兜非字符串：调用方是两条边界（写序号头、DTO 字段），两边的"没给"都是
    `None`——把 None 挡在这里，就不会把"缺一个头"变成一次 AttributeError（500）。
    """
    if not isinstance(value, str):
        return None
    text = trim_text(value)
    if any(character in text for character in PYTHON_ONLY_WHITESPACE):
        return None
    return text


def number_from_int(value: int) -> float:
    """非十进制字面量的整数值 → 本产品会得到的那一个数。

    ⚠️ **溢出不是错误**：`"0x" + "F"*400` 是 **无穷（`inf`）**
    （`0b` 那一支同理），而 `float(10**400)` 会抛 `OverflowError`——
    照直写就是"本产品回无穷、我们崩"。
    回 `inf` 与产品语义一致：下游「是不是整数」判据对无穷为假 → 400，
    同一个出口。
    """
    try:
        return float(value)
    except OverflowError:
        return math.inf


def non_decimal_literal_value(text: str) -> float | None:
    """`0x` / `0b` / `0o` 字面量的值；**不是**这种字面量回 `None`。

    非十进制字面量里**只有前缀那一支**，带符号那一支属于十进制——所以这三个前缀
    **不带符号**。实测：

    ```
    "-0b10" → NaN    "+0o17" → NaN    "-0x1f" → NaN
    ```

    也就是说 `sign * int(body, 16)` 那种写法**在两个方向上都不对**：
    `"-0x1f"` 应为 NaN、先前的写法给 -31（更宽）；`"0b10"` 应为 2、先前的写法
    给 NaN（更严）。这一支按本产品语义实现，两个方向一起抹平。

    形状由前缀表 + 数字表两步判完，所以 `int(digits, radix)` 到得了的
    只有合法输入（空串走到 `not digits` 那一句就回了）。
    """
    radix = NON_DECIMAL_RADIXES.get(text[:2].lower())
    if radix is None:
        return None
    digits = text[2:]
    if not digits or any(
        character not in NON_DECIMAL_DIGITS[radix] for character in digits
    ):
        return None
    return number_from_int(int(digits, radix))


def number_from_string(text: str) -> float | None:
    """**规则本体**：已经过 `trim_number_text` 的串 → 本产品会得到的那个数；NaN 回 `None`。

    三段（次序承重）：

    1. **空串 → `0`**（而 `float("")` 会抛）；
    2. **非十进制字面量先判，且不剥符号**——`"-0b10"` 是 NaN，
       剥符号再判会把 `"-0b10"` 收成 -2，那是本规则不认的一格；
    3. **十进制先判形状、再解析**——`float()` 比本规则宽松两处，
       而其中一处**在线上看得见**：

       | 输入 | `float()` | 本规则 | 线上 |
       |---|---|---|---|
       | `"1_000"` | `1000.0` | **`NaN`** | `?limit=1_000`：若用 `float()` 会 200、按本规则 400（PEP 515 的下划线） |
       | `"infinity"` / `"inf"` / `"nan"` | `±inf` / `NaN` | **`NaN`** | 看不见：算出来是 ±inf/NaN，下游 `is_integer()` / 区间判照样 400 |

    ⚠️ 传进来的串**要先过 `trim_number_text`**（那一步负责跳空白与 5 个残留码位）；
    本函数不重复做那件事，也不接受 `Any`——免得有人在没跳空白的地方误用。
    """
    if text == "":
        return 0.0
    literal = non_decimal_literal_value(text)
    if literal is not None:
        return literal
    if NUMBER_LITERAL_RE.match(text) is None:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def parse_number(value: Any) -> float | None:
    """宽松数字输入解析；转不出来回 `None`（= NaN）。**标量包装。**

    只有需要数值转换的 DTO 字段与遥测计数那几处走这一支。
    请求体字段允许表单式客户端送来 `"800"` 这样的字符串：它应当先被转成 `800`
    再进入整数校验——把转换漏掉，这类客户端会被 400 挡掉，而按本规则它应当被收下。

    四处与 Python 内建不同的地方，各自对应本产品的一条解析口径：

    - **空串与纯空白 → `0`**，而 `float("")` 会抛；
    - **三个非十进制前缀按各自的进制**：`0x` 十六（`"0x10"` 是 16）、
      `0b` 二（`"0b10"` 是 2）、`0o` 八（`"0o17"` 是 15）
      ——`float()` 三个都会抛。**这三个字面量不带符号**（见
      `non_decimal_literal_value`），所以判据排在剥符号**之前**；
    - **`true` / `false` → `1` / `0`**。

    ⚠️ 非标量（数组 / 对象）一律回 `None`：完整的宽松解析里 `[800]` 得 800、
    `[]` 得 0，本函数不实现那两支。这是**边界级的取舍**（与 DTO 未知字段拒绝
    的入参策略同源），记录在此，不假装全覆盖。
    ⚠️ **算术那一侧不共用这一支**（`group_ops._js_to_number` 有自己的
    文本化分支与 `math.nan` 出口）——见模块头那张表。

    Why 走 `trim_number_text` 而不是 `trim_text`：本规则跳的前导空白是 25 个码位的
    空白集（与 `trim_text` 同一集，但本函数还要判那 5 个 Python-only 残留）。所以
    `"﻿"` 是 **0**（跳掉 BOM 后是空串），直接把 `"﻿"` 交给 `float()`
    则会抛。反方向 `"\u008512"`：按本规则是 NaN（`U+0085` 不在那一集里）→ 400，
    而 `float()` 会给 12 → 收下。后一半靠残留判兜住（`float()` 自己会跳过 NEL）。
    """
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        return None
    text = trim_number_text(value)
    if text is None:
        return None
    return number_from_string(text)
