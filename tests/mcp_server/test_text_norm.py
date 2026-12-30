"""`mcp_server.text_norm`：`trimStart` / ASCII 空白 / UTF-16 码元长度。

两端 `trim` 由 `canvas.value_semantics.trim_text` 承担（B17 起本模块不再自持
第二份）。判据与 `tests/canvas/test_value_semantics.py` 同源，**双向差集**都要钉住：

| 方向 | 码位 | 后果 |
|---|---|---|
| Python 多去 | `U+001C`-`U+001F`、`U+0085` | 本来是真内容的字符被丢掉 |
| JS 多去 | `U+FEFF`（BOM） | 本来不算内容的字符被当成内容 |
"""

from __future__ import annotations

import pytest

from canvas.value_semantics import trim_text
from mcp_server.text_norm import (
    ASCII_WHITESPACE,
    TRIM_CHARACTERS,
    ascii_trim,
    trim_start_text,
    utf16_length,
)

# JS 的 `trim` 认作空白的 25 个码位（本仓 `canvas/value_semantics.py` 的
# `_TRIM_CHARACTERS` 维护的也是这一份；这里**独立写死字面量**——从被测物导入的话，
# 表被改坏会跟着一起改）。
EXPECTED_CODE_POINTS: tuple[int, ...] = (
    0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x20, 0xA0, 0x1680,
    0x2000, 0x2001, 0x2002, 0x2003, 0x2004, 0x2005, 0x2006, 0x2007, 0x2008, 0x2009, 0x200A,
    0x2028, 0x2029, 0x202F, 0x205F, 0x3000, 0xFEFF,
)


def test_trim码位表是那二十五个() -> None:
    """改坏它：表里多一个/少一个 —— 每一次 trim 都会在一个码位上与 JS 分叉。"""
    assert len(TRIM_CHARACTERS) == 25
    assert tuple(sorted(ord(char) for char in TRIM_CHARACTERS)) == EXPECTED_CODE_POINTS
    assert len(set(TRIM_CHARACTERS)) == 25


@pytest.mark.parametrize("code_point", EXPECTED_CODE_POINTS)
def test_两端每个码位都被去掉(code_point: int) -> None:
    """改坏它：漏掉表里任一个 —— 那个字符会被当成内容（两端的 BOM 是典型）。"""
    char = chr(code_point)
    assert trim_text(f"{char}abc{char}") == "abc"
    assert trim_start_text(f"{char}abc") == "abc"


@pytest.mark.parametrize("char", ["\u001c", "\u001d", "\u001e", "\u001f", "\u0085"])
def test_JS不当空白的码位_不许被去掉(char: str) -> None:
    """反方向：`U+0085`（NEL）与四个分隔符在 JS 里**不是**空白 —— 它们是内容。

    改坏它（用 `str.strip()`）：`"\\u0085"` 会被判成"没内容"，而 JS 判"有内容"。
    """
    assert trim_text(f"{char}abc") == f"{char}abc"
    assert trim_text(f"{char}") == char


def test_只去两端_中间的空白一个都不动() -> None:
    """⚠️ 删除表式实现的反例（`canvas/value_semantics.py::trim_text` 的 docstring
    也写了这条）：

    改坏它（用 `str.translate` 那种删除表）：`trim_text("hello world")` 会变成
    `"helloworld"` —— 搜索的 needle、文件路径、标签名全被静默改字。
    """
    assert trim_text("  hello  world  ") == "hello  world"
    assert trim_text("a b\tc\nd") == "a b\tc\nd"
    assert trim_text("﻿中间﻿不动﻿") == "中间﻿不动"


def test_trimStart只去开头() -> None:
    """改坏它：实现跟 `trim_text` 一样 —— 大纲/围栏判据会把行尾空白也吃掉。"""
    assert trim_start_text("  ## 标题  ") == "## 标题  "
    assert trim_start_text("﻿#") == "#"


def test_ascii_trim只认那六个ASCII空白() -> None:
    """改坏它：`ascii_trim` 退化成 `trim_text`（或 `strip()`）—— 自家环境变量的解析
    会跟着画布前端的空白集走，`STARDUST_CANVAS_TRUST_ENV="\\ufeff1"` 这种输入的行为就没人说得清。
    """
    assert ASCII_WHITESPACE == " \t\n\r\v\f"
    assert ascii_trim("  http://x  ") == "http://x"
    assert ascii_trim("\t\n1 \r") == "1"
    # 非 ASCII 空白**不去**（这是我们自己的口径，与 JS 那条无关）。
    assert ascii_trim("\u00a01\u00a0") == "\u00a01\u00a0"
    assert ascii_trim("\ufeff1") == "\ufeff1"


def test_utf16长度按码元() -> None:
    """改坏它：改用 `len()` —— 含 emoji 的文档会与 JS 的 `.length` 跨过不同的内联阈值（4000）。"""
    assert utf16_length("") == 0
    assert utf16_length("abc") == 3
    assert utf16_length("中文") == 2
    assert utf16_length("😀") == 2
    assert utf16_length("a😀b") == 4
    # astral 之外但仍在 BMP 上的（CJK 扩展 A）只占一个码元。
    assert utf16_length("㐀") == 1
