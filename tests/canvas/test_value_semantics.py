"""`trim_text` —— `String.prototype.trim()` 的等价物。

Why 这个文件存在：`str.strip()` 与 `String.trim()` **去的不是同一批字符，而且
是双向不同**。两个方向的后果都是**静默的**（不报错、不失败，只是字段悄悄多一个
或少一个），所以只能靠测试钉住，不能靠读。

期望值**不是手算的**：下表按 BMP 全范围（U+0000-U+FFFF）逐个判
`String.fromCodePoint(cp).trim() === ""` 得来——手算的期望值同样是推断，
而空白字符集正是背不全的那类规范。
"""

import pytest

from canvas.group_ops import normalize_group_label
from canvas.value_semantics import trim_text

# 按 BMP 全范围逐个判 `trim` 得到的全集，25 个。
JS_TRIM_CODE_POINTS: tuple[int, ...] = (
    0x0009, 0x000A, 0x000B, 0x000C, 0x000D, 0x0020, 0x00A0, 0x1680,
    0x2000, 0x2001, 0x2002, 0x2003, 0x2004, 0x2005, 0x2006, 0x2007, 0x2008,
    0x2009, 0x200A, 0x2028, 0x2029, 0x202F, 0x205F, 0x3000, 0xFEFF,
)

# Python `str.strip()` 多去的那 5 个——JS 的 trim 对它们**无动于衷**。
PYTHON_ONLY_CODE_POINTS: tuple[int, ...] = (
    0x001C, 0x001D, 0x001E, 0x001F,  # 文件 / 组 / 记录 / 单元分隔符
    0x0085,                          # NEL
)


def test_全集逐码位固定() -> None:
    """两边都去：全集里每一个都该被 `trim_text` 去掉。"""
    for code_point in JS_TRIM_CODE_POINTS:
        character = chr(code_point)
        assert trim_text(character) == "", f"U+{code_point:04X} 应被去掉"
        # ⚠️ 中间的那一个**不许动**：`String.prototype.trim()` 只管两端。
        # 若写成 `== "ab"`，就是把"去首尾空白"写成了"删除所有空白"，
        # 于是 `trim_text("hello world")` 会变成 `"helloworld"`（搜索、路径、文件名
        # 全被静默改字）。这一行是这条边界的钉子。
        assert trim_text(f"a{character}b") == f"a{character}b", (
            f"U+{code_point:04X} 夹在中间不该被去掉——trim 只管两端"
        )


def test_只管两端_中间的空白原样留下() -> None:
    """★ `String.prototype.trim()` 去的是**首尾**，不是"所有空白"。

    判据：`"hello world".trim() === "hello world"`、
    `"  a b  ".trim() === "a b"`。

    Why 这条单独列出来：删掉中间空白**不报错、不失败**，只是字符串悄悄变短——
    而这一族的调用点全是"判空 / 取值"（搜索的 needle、文件路径、标签名、文件名）。
    搜索的 needle 少一个空格 = 换了一批结果集；路径少一个空格 = 找不到文件。
    """
    assert trim_text("hello world") == "hello world"
    assert trim_text("  a b  ") == "a b"
    assert trim_text("\ta\tb\t") == "a\tb"
    # 全空白串仍然归零（两端都是空白时，中间没有东西可留）
    assert trim_text(" 　﻿ ") == ""
    # 多字文本里带 BOM：BOM 在中间**不动**
    assert trim_text("note﻿book") == "note﻿book"


def test_不在全集里的一个都不去() -> None:
    """扫全 BMP：除了那 25 个，其余一律不动。

    Why 扫全而不是抽样：`str.strip()` 多去的那 5 个恰恰**不在**直觉里的"空白"上
    （`U+001C` 是文件分隔符、`U+0085` 是 NEL），抽样正好会漏掉它们。
    """
    expected = set(JS_TRIM_CODE_POINTS)
    stripped = {
        code_point
        for code_point in range(0x10000)
        if trim_text(chr(code_point)) == ""
    }
    assert stripped == expected, (
        f"多去：{sorted(stripped - expected)}；少去：{sorted(expected - stripped)}"
    )


def test_Python多去的那五个必须原样留下() -> None:
    """★ 这一条就是那个 bug 的另一面。

    照 `str.strip()` 走，`U+0085` 会被当成空白丢掉——而 `trim_text` 把它当**真字符**。
    """
    for code_point in PYTHON_ONLY_CODE_POINTS:
        character = chr(code_point)
        assert trim_text(character) == character, f"U+{code_point:04X} 不该被去掉"
        # 反面：Python 原生确实会去掉它——这就是分叉本身。
        assert character.strip() == "", f"U+{code_point:04X} 是 str.strip() 会多去的那个"


def test_BOM那一格与原生相反() -> None:
    """★ 另一面：`U+FEFF` JS 去、Python 不去。

    判据：`"\\ufeff".strip()` 返回原串，`"\\ufeff".trim()` 得到空串。
    """
    assert "﻿".strip() == "﻿", "前提：Python 原生不去 BOM"
    assert trim_text("﻿") == "", "trim_text 必须去 BOM"


@pytest.mark.parametrize("blank", [" ", "\t", "\n", "　", "﻿"])
def test_normalize_group_label把全空白标签当成没有(blank: str) -> None:
    """端到端：`label` 归一化之后为空 → 回 `None`（= `void 0`）。

    `\\ufeff` 那一格是回归钉子：改回 `str.strip()` 时它会红。
    """
    assert normalize_group_label(blank) is None


@pytest.mark.parametrize("kept", ["\u0085", "\u001c"])
def test_normalize_group_label不把原始文本的真字符丢掉(kept: str) -> None:
    """反方向：归一化认为这是**真标签**，不能把它吞掉。

    `U+0085` 只有一码元、长度 1，不触发截断；它该完整穿过。
    """
    assert normalize_group_label(kept) == kept


def test_截断仍然按码元且等于上限时不截() -> None:
    """钉住上限判据是 `>` 不是 `>=`。"""
    at_limit = "a" * 40
    assert normalize_group_label(at_limit) == at_limit
    assert normalize_group_label("a" * 41) == "a" * 40
