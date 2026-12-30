"""JS 字符串语义：`.length` / `.slice()` 数的是 **UTF-16 码元**。

**这一份是"住得最远的那条语义"的单一出处。** 本仓库为此栽过两次：`snippet` 与
`cap_line` 用码点、隔壁 `text_node.utf16_length` 与 `group_ops._slice_js_units`
用码元——**换掉一个函数治不了另一个**，所以判据集中到 `canvas.text_units`。

对照表（同一表达式在 JS 与 Python 直写下的结果）：

| 表达式 | JS | Python 直写 |
|---|---|---|
| `"😀".length` | `2` | `1` |
| `"中文".length` | `2` | `2`（基本平面两者相同） |
| `"😀😀😀".slice(0, 3)` | 2 个码元 + 半个代理 | 3 个整字 |
| `"abc😀".slice(-2)` | `"😀"` | `"c😀"` |
| `"abc".slice(5)` | `""` | `""`（`s[5:]` 也对，但 `slice(5, 2)` 才对得上） |
"""

from canvas.text_units import slice_text, utf16_length


# ── `.length` ────────────────────────────────────────────────────


def test_码元数对基本平面就是码点数():
    assert utf16_length("abc") == 3
    assert utf16_length("中文") == 2
    assert utf16_length("") == 0


def test_码元数对星平面字符算两个():
    # node -e "console.log('😀'.length)" -> 2
    assert utf16_length("😀") == 2
    assert utf16_length("a😀b") == 4
    assert utf16_length("😀" * 60) == 120


def test_码元数对非字符串回零():
    # 调用点的入参由 DTO 保证是字符串；JS 那边非字符串会当场 TypeError。
    assert utf16_length(None) == 0
    assert utf16_length(5) == 0
    assert utf16_length(["😀"]) == 0


# ── `.slice()` ───────────────────────────────────────────────────


def test_切片对基本平面等于普通切片():
    assert slice_text("abcdef", 0, 3) == "abc"
    assert slice_text("abcdef", 2) == "cdef"
    assert slice_text("abcdef", -2) == "ef"


def test_切片按码元定位():
    # `"abc😀".slice(-2)` -> "😀"（最后两个**码元**）；Python 的 s[-2:] 会给 "c😀"。
    assert slice_text("abc😀", -2) == "😀"
    assert slice_text("😀😀😀", 0, 2) == "😀"
    assert slice_text("😀😀😀", 2, 4) == "😀"
    assert slice_text("😀😀😀", -2) == "😀"


def test_切点落在代理对中间时丢掉那一半():
    """**与 JS 的一处有意差异**（见 `text_units` 模块头）。

    JS 的 `"😀😀😀".slice(0, 3)` 是 `"😀" + 一个落单的高代理`（三个码元）；
    我们丢掉落单的那一半（两个码元）——Python 的 `str` 装得下落单代理，
    但写盘与出 JSON 时会炸，所以从源头不让它出现。
    """
    assert len(slice_text("😀😀😀", 0, 3).encode("utf-16-le")) // 2 == 2


def test_切片端点按_JS_规则夹取():
    # 负数从尾数、且下限是 0；正数上限是长度；end 缺省切到末尾。
    assert slice_text("abc", 0, 99) == "abc"
    assert slice_text("abc", 5) == ""
    assert slice_text("abc", -99) == "abc"
    assert slice_text("abc", -99, -1) == "ab"


def test_区间为空或反了都回空串():
    # JS 的 `slice(2, 1)` 回 `""`，**不是** `None`、也不是把两端对调。
    assert slice_text("abcdef", 2, 1) == ""
    assert slice_text("abcdef", 3, 3) == ""
    assert slice_text("abcdef", -1, -3) == ""


def test_切片对非字符串回空串():
    # 与 `utf16_length` 同一判据：JS 那边会 TypeError，这里从宽。
    assert slice_text(None, 0, 3) == ""
    assert slice_text(5, 0, 3) == ""
