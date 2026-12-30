"""JS 字符串语义：`.length` 与 `.slice()` 数的是 **UTF-16 码元**，不是码点。

Why 单开一份：这不是"某个函数的小脾气"，是一条**住在很多地方**的语义，而它已经
在本仓库里分岔过两次——`text_node.utf16_length`（对）与 `group_ops._slice_js_units`
（对）住在两个文件里，隔壁 `protocol.snippet` 与 `document_edit.cap_line` 却用
`len()` / `s[:n]` 在切（错），`document_edit` 的头尾探针同样（错）。
**换掉一个函数治不了另一个**——所以凡是需要 JS 字符串长度/切片语义的地方都从这里取。

三种输入会分岔（基本平面看不出差别，**星平面字符**才现形）：

| 表达式 | JS | Python 直写 |
|---|---|---|
| `"😀".length` | `2` | `len("😀")` ⇒ `1` |
| `"😀😀😀".slice(0, 3)` | `"😀" + 半个代理` | `s[:3]` ⇒ 三个整字（切在**另一个位置**） |
| `"abc😀".slice(-2)` | 最后两个码元 ⇒ `"😀"` | `s[-2:]` ⇒ `"c😀"`（**少切一个**） |

**一处记录过的差异**：切点正好落在一个代理对中间时，JS 会留下**半个代理**
（`JSON.stringify` 把它写成 `"\\ud83d"`），我们用 `errors="ignore"` 把那一半丢掉
——我们这边永远不会产出落单的代理（Python 的 `str` 装得下它，但写盘/出 JSON 时会炸）。
影响面：截断位置正好落在 emoji 中间，那种输入下我们的片段会**少半个码元**。
与 `group_ops._slice_js_units` 的 docstring 记录过的那条是同一件事。

## 只有"长度与切片"还不够：**偏移量**也是码元

`document_edit` 那一族（锚点编辑）除了长度与切片，还把**偏移量本身**回给调用方
（`resolveEdit` 的 `from`/`to`、回执里的 `newStart`/`newEnd`/`delta`/`reversePrefix`/
`reverseSuffix`），而且**出网**。那几处当年是按码点算的，于是含 emoji 的正文里
每一个偏移都小一半（17 例）。所以这里再补三件：
`char_codes`（`charCodeAt`）、`index_of`（`indexOf`）、
`starts_with`（`startsWith`）——**"凡需要 JS 字符串语义的地方都从这里取"这句话
包含偏移量，不只是片段的形状。**

⚠️ 两条夹取规则**不同**，别统一：

| 表达式 | `position` 为负 | 为什么 |
|---|---|---|
| `s.slice(a, b)` | 从**尾**数 | `_clamp_index` |
| `s.indexOf(x, p)` / `s.startsWith(x, p)` | 回 **0** | `_search_start` |

## 与 `mcp_server.text_norm` 的同名件

canvas 层的 `utf16_length` 与 `mcp_server.text_norm.utf16_length` **同名不同包**：
`str` 输入（**不含孤立代理字符**）语义等价——孤立代理本件严格编码抛错、mcp 侧
回 1（口径差异登记）；非 `str` 输入本件回 0。两边各由自己包的测试钉住，
**不做跨包 import**。
"""

from typing import Any

# UTF-16 小端：一个码元两个字节，所以"码元数 = 字节数 / 2"。
# 用 `utf-16-le`（不带 BOM）——`utf-16` 会自己加一个 BOM，那会让长度凭空多 1。
_UTF16_ENCODING = "utf-16-le"
_UTF16_UNIT_BYTES = 2


def utf16_length(value: Any) -> int:
    """JS 字符串的 `.length`：**UTF-16 码元数**。

    非字符串回 0——JS 那边会当场 `TypeError`（`.length` 只长在字符串上），
    而这几处调用点的入参都由 DTO 保证是字符串；从宽处理并在此注明。
    """
    if not isinstance(value, str):
        return 0
    return len(value.encode(_UTF16_ENCODING)) // _UTF16_UNIT_BYTES


def _code_units(value: str) -> bytes:
    """整串的 UTF-16 码元序列（小端两字节一个）。内部用，调用方别拿它当"字符串"。"""
    return value.encode(_UTF16_ENCODING)


def char_codes(value: str) -> list[int]:
    """整串的 `charCodeAt(i)` 序列。

    一次编码取全部——逐个索引重新编码是 O(n²)（`lineOfOffset` 会走满整串）。
    越界在 JS 里回 `NaN`，这里回不出（调用方先夹过 `length`，见 `line_of_offset`）。
    """
    units = _code_units(value)
    return [
        units[index] | (units[index + 1] << 8)
        for index in range(0, len(units), _UTF16_UNIT_BYTES)
    ]


def _search_start(position: Any, length: int) -> int:
    """`indexOf` / `startsWith` 对 `position` 的夹取：**负数回 0**（不是"从尾数"）。

    ⚠️ 与 `slice` 那一条**规则不同**：`slice(-1)` 是"最后一个字符"，`indexOf(x, -1)`
    是"从 0 开始找"。两条都照 JS，别统一（`_clamp_index` 才是给 `slice` 用的那个）。

    `ToIntegerOrInfinity` 的三格：`NaN` → 0、`±Infinity` → 0 / `length`、小数截断。
    """
    if isinstance(position, bool) or not isinstance(position, (int, float)):
        return 0
    if position <= 0 or position != position:
        return 0
    if position >= length:
        return length
    return int(position)


def index_of(text: str, needle: str, start: Any = 0) -> int:
    """`text.indexOf(needle, start)` 的取值规则，**按 UTF-16 码元定位**。

    与 Python 的 `str.find` 差在两处——两处都在偏移量要出网的时候现形
    （`document_edit` 的 `from` / `to` / `newStart` / `newEnd` 都是码元数）：

    1. **口径**：本函数数码元、`find` 数码点。`"😀x".indexOf("x")` 是 `2`，`find` 是 `1`。
    2. **空 needle**：本函数把 `start` 夹进 `[0, length]` 后**直接回它**——所以
       `"ab".indexOf("", 9)` 是 `2`（不是 `-1`），`collectOccurrences` 拿空串能一路
       取到 `max` 条；`find` 越界回 `-1`，那条路会提前停。

    ⚠️ 匹配只在**偶数**字节偏移上成立：`utf-16-le` 的字节序列里，奇数偏移上的两个
    字节是"跨码元"的伪窗口——`"\\u0100\\u0100"` 的字节是 `00 01 00 01`，
    偏移 1 处的 `01 00` 恰好是 `"\\u0001"` 的编码，可 JS 在 `[0x0100, 0x0100]`
    里找不到 `[0x0001]`。所以命中奇数偏移要接着往右找。
    """
    if not isinstance(text, str) or not isinstance(needle, str):
        return -1
    length = utf16_length(text)
    position = _search_start(start, length)
    if needle == "":
        return position
    units = _code_units(text)
    needle_units = _code_units(needle)
    found = units.find(needle_units, position * _UTF16_UNIT_BYTES)
    while found >= 0 and found % _UTF16_UNIT_BYTES:
        found = units.find(needle_units, found + 1)
    if found < 0:
        return -1
    return found // _UTF16_UNIT_BYTES


def starts_with(text: str, prefix: str, position: Any = 0) -> bool:
    """`text.startsWith(prefix, position)`，按 UTF-16 码元。

    `position` 的夹取与 `indexOf` 同一格（**负数回 0**）；`position` 超出长度时
    只有**空前缀**匹配得上（JS 也是：`0 + 0 <= len` 恒真，非空就超界）。
    比较走**字节**而不是先切再比——切在代理对中间时切出来的东西解不回来，
    而"逐码元相等"这件事不该被解码器吞掉半个码元这个副作用影响。
    """
    if not isinstance(text, str) or not isinstance(prefix, str):
        return False
    length = utf16_length(text)
    start = _search_start(position, length)
    prefix_length = utf16_length(prefix)
    if prefix_length == 0:
        return True
    if start + prefix_length > length:
        return False
    units = _code_units(text)
    return (
        units[start * _UTF16_UNIT_BYTES : (start + prefix_length) * _UTF16_UNIT_BYTES]
        == _code_units(prefix)
    )


def _clamp_index(index: int, length: int) -> int:
    """`String.prototype.slice` 对两个端点的夹取：负数是"从尾数"，正数夹到长度。

    （ES 的 `ToIntegerOrInfinity` ＋ 两条端点夹取：负端取 `max(len + k, 0)`，
    非负端取 `min(k, len)`）
    """
    if index < 0:
        return max(length + index, 0)
    return min(index, length)


def slice_text(value: str, start: int, end: int | None = None) -> str:
    """`value.slice(start, end)` 的取值规则（`end` 缺省 = 切到末尾）。

    按**码元**定位、按**码元**切，再解回 `str`（见模块头那条记录过的差异）。
    区间为空（`end <= start`）时回空串——不回 `None`。
    """
    if not isinstance(value, str):
        return ""
    units = value.encode(_UTF16_ENCODING)
    length = len(units) // _UTF16_UNIT_BYTES
    first = _clamp_index(start, length)
    last = length if end is None else _clamp_index(end, length)
    if last <= first:
        return ""
    return units[first * _UTF16_UNIT_BYTES : last * _UTF16_UNIT_BYTES].decode(
        _UTF16_ENCODING, errors="ignore"
    )


__all__ = [
    "char_codes",
    "index_of",
    "slice_text",
    "starts_with",
    "utf16_length",
]
