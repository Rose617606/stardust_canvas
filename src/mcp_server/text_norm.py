r"""文本归一（叶子模块）：`trimStart` / ASCII 空白 / UTF-16 码元长度。

## 为什么单独一个模块

`trimStart` / `utf16_length` 是"看着一样、跑起来差一格"的端口，散在各处就会
各处漂。本模块放这三个与 JS 文本口径相关的归一助手；**两端 `trim` 不在这里**
——B17 起它归 `canvas/value_semantics.py` 的 `trim_text`（全仓唯一一份实现，
本模块不再自持第二份）。

## 两端 `trim` 的差集去哪了

`trim_text` 与 `str.strip()` 的双向差集（Python 多去 `U+001C`-`U+001F`、
`U+0085`；JS 多去 `U+FEFF`，即 BOM）由 `canvas/value_semantics.py` 的
`trim_text` 承担，并附 golden 逐条比对。本模块的 `trim_start_text` 用**同一张
25 码位表**，只是方向不同（只去开头）。

⚠️ 本仓还有一条**机械闸**：`tests/canvas/test_bare_strip_call_sites.py` 扫
`src/` 里的**无参** `.strip()`（隐式空白语义；`_BARE_STRIP_ALLOWED` 白名单
51 条位既有豁免）。本模块的 `trim_start_text` 用 `str.lstrip(字符集)`
（带参形态）实现——带参形态不属该闸面，且是正确实现：
`String.prototype.trimStart()` **只去开头**。

## `ascii_trim` 是给"我们自己的"解析用的

解析**自家**的环境变量 / HTTP 响应头时不该套用宽空白集（那些输入不按文本语义处理），
要的是明确的一张 ASCII 空白表。名字里点明 `ascii`，读代码的人一眼能分出
"这一处在处理外部文本" 还是 "这一处在读我们自己的东西"。
"""

from __future__ import annotations

from typing import Final

# ECMAScript `String.prototype.trimStart()` 去掉的 **25 个码位**。
#
# 这张表**不是背出来的**：真跑扫全 BMP 的语料在 `canvas/value_semantics.py`
# 生成（单字符输入归一后为空串即收录），本模块沿用同一份（逐码位比对过：
# `0x9 0xa 0xb 0xc 0xd 0x20 0xa0 0x1680 0x2000-0x200a 0x2028 0x2029
# 0x202f 0x205f 0x3000 0xfeff`，共 25 个）。
TRIM_CHARACTERS: Final = (
    "\u0009\u000a\u000b\u000c\u000d\u0020\u00a0\u1680"
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007"
    "\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
    "\ufeff"
)

# 我们自己的解析要的那张表（ASCII 空白六件）。**不套用**宽空白集，见模块 docstring。
ASCII_WHITESPACE: Final = " \t\n\r\v\f"


def trim_start_text(value: str) -> str:
    """`String.prototype.trimStart()`（同一条码位表，只去开头）。"""
    return value.lstrip(TRIM_CHARACTERS)


def ascii_trim(value: str) -> str:
    """去掉两端的 **ASCII** 空白（我们自己的解析用；**不对应任何 JS 行为**）。"""
    return value.strip(ASCII_WHITESPACE)


def utf16_length(text: str) -> int:
    """JS `String.prototype.length`：**UTF-16 码元**数。

    Why 非它不可：BMP 之外的字符（emoji、CJK 扩展 B）在 JS 里占**两个**码元。
    `textContent.length <= 4000` 那个内联闸与 `textTotalChars` 都是同一个判据——
    换成 `len()`，一篇塞满 emoji 的文档在两边会跨过不同的边（一边内联、一边截断）。

    ⚠️ 另一条同族的差别（**本次未实现，记录在此**）：JS 的字符串下标也是码元偏移，
    所以 `slice(0, 600)` 可能切在代理对中间。本包按码位切（见 `node_views`），
    宁可多带一个 astral 字符，也不产出 JS 那种孤立代理（Python 侧表示不了，且 JSON 非法）。
    """
    return len(text) + sum(1 for char in text if ord(char) > 0xFFFF)


__all__ = [
    "ASCII_WHITESPACE",
    "TRIM_CHARACTERS",
    "ascii_trim",
    "trim_start_text",
    "utf16_length",
]
