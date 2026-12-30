r"""文本节点内的**纯文本**工具：grep、行窗口、标题大纲、markdown 归一。

这些函数服务同一条链路：agent 在文本节点里检索、读窗口，再把结果（`line` /
`occurrence` / `matchedText` / `snippet`）当作**锚点**回填给
`canvas_apply_text_edits`——锚点差一格，编辑就落到别处。所以输出字段的形状与计数
口径是**对外契约**，改动必须连带下游。

## 四条实现约定（方言差与切片口径）

1. **`regex: true` 走 Python 的 `re`**。正则方言与 ECMAScript 不同（反向引用写法、
   `\d` 的 Unicode 语义、命名组语法、`$` 对行尾的处理）。这一格**不可能完全等价**
   （要么嵌一个 JS 引擎，要么接受方言差），所以：对外字段形状不变，行为按 Python
   方言实现，差异按本条记录。
2. **字符计数按 UTF-16 码元**（`mcp_server.text_norm` 的 `utf16_length`），与 JS 字符串的 `.length`
   同尺——这直接决定"短文档是否内联"那个 4000 的闸与 `textTotalChars` 的数字。
3. **`textPreview` 按 Python 码位切**（前 600 个字符）。差别只在"第 600 个码元处
   正好是一个代理对的一半"这一格：按 UTF-16 码元切会切出一个孤立代理（JSON 里是
   `\udXXX`），Python 不能表示那种半字符。**选安全的那一边**：按码位切可能多带一个
   astral 字符，不会产出非法 JSON。
4. **正则里的 `\s` 仍是 Python 的 `\s`**（`trim` 那几处**不在此列**——它们走
   `canvas.value_semantics.trim_text` / `mcp_server.text_norm.trim_start_text`）。Python `str` 模式与 ECMAScript 的 `\s`
   双向不同：Python 多含 `U+001C`-`U+001F` 与 `U+0085`，ECMAScript 多含
   `U+FEFF`（BOM）。差别只在这些**罕见控制字符/不可见字符**当空白用时；水平线判据
   与块前缀判据（两条正则）都受影响，但都只在那一格里。照 Python 的正则语义走，
   不改（要改得把 `\s` 全换成自带字符类，不值得）。

## 事件循环

全部是 CPU 纯函数、零 I/O——直接在事件循环上跑（不用 `to_thread`）；文件读盘那一步
由 `client.py` 的 HTTP 调用承担，不在这里。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Final

from canvas.value_semantics import trim_text
from mcp_server.text_norm import trim_start_text, utf16_length

# ── 常量 ──────────────────────────

OUTLINE_MAX_ENTRIES: Final = 40
OUTLINE_TEXT_CAP: Final = 96

GREP_DEFAULT_CONTEXT: Final = 2
GREP_DEFAULT_MAX_MATCHES: Final = 20
GREP_HARD_MAX_MATCHES: Final = 100
GREP_LINE_CAP: Final = 240

READ_TEXT_DEFAULT_LIMIT: Final = 120
READ_TEXT_MAX_LIMIT: Final = 400
READ_TEXT_MAX_CHARS: Final = 24_000

WINDOW_LINE_CAP: Final = 500

FENCE_RE: Final = re.compile(r"^(\s*)(```|~~~)")
TABLE_DELIM_RE: Final = re.compile(r"^\s*\|?[\s:|-]+\|?\s*$")
BLOCK_PREFIX_RE: Final = re.compile(
    r"^(\s*)((?:>\s*)*)((?:[-*+]|\d{1,9}[.)])\s+(?:\[[ xX]\]\s+)?|#{1,6}\s+)?"
)
WHITESPACE_RUN_RE: Final = re.compile(r"\s+")
# 水平线判据：三个以上 `-` / `*` / `_`（允许其间空白）
HORIZONTAL_RULE_RE: Final = re.compile(r"^\s*(?:[-*_]\s*){3,}$")
# `<br>` / `<br/>` / `<br />`（大小写不敏感）
BREAK_TAG_RE: Final = re.compile(r"^<br\s*/?>", re.IGNORECASE)
# 反斜杠转义的可转义字符集（`\x` 形态里的 `x` 属于这一集时吐回它本身）
ESCAPABLE_CHARS: Final = frozenset("\\`*_{}[]()#+-.!|~>")
# 行内标记字符（去标记时去掉这一集）
INLINE_MARK_CHARS: Final = frozenset("*~`")
# 判"这个位置的标记是否成对、可以跳过"时的那一集——**比上面多一个 `_`**：
# `_` 不成对时不跳（`__x__` 才跳），而 `*` / `` ` `` / `~` 的成对判据在
# `_find_strippable_delimiters` 里。两集不同是刻意的，别合并。
STRIPPABLE_MARK_CHARS: Final = frozenset("*_~`")
# 智能大小写：查询里出现 ASCII 大写字母时区分大小写
UPPERCASE_ASCII_RE: Final = re.compile(r"[A-Z]")


# `utf16_length`（JS 的 `.length`）住在 `text_norm.py`——那是"JS 字符串语义"的叶子模块，
# 本文件按名转出（`__all__` 里保留它），免得调用方为了一个长度函数多 import 一个模块。


# ── 行/偏移 ─────────────────────────────────────


def line_of_offset(content: str, offset: int) -> int:
    """第 `offset` 个字符落在第几行（1 基）。

    Why 只在切片上数 `\n`：行号只由 `offset` **之前**的换行决定。`content[:offset]`
    在 `offset` 超长时靠切片自动钳位。
    """
    return content[: max(0, min(offset, len(content)))].count("\n") + 1


def count_lines(content: str) -> int:
    """**空串是 0 行**（不是 1）。"""
    if content == "":
        return 0
    return line_of_offset(content, len(content))


# ── 行截断与编号 ───────────────


def cap_line(line: str, limit: int) -> str:
    """超长行截断并加省略号（两处调用方的上限不同）。"""
    if len(line) <= limit:
        return line
    return line[:limit] + "…"


def format_numbered_lines(lines: list[str], start_line: int) -> str:
    """`序号: 内容`，按 `\n` 连。"""
    return "\n".join(
        f"{start_line + index}: {cap_line(line, GREP_LINE_CAP)}"
        for index, line in enumerate(lines)
    )


# ── 大纲 ────────────────────────────────────────


def build_markdown_outline(content: str, max_entries: int = OUTLINE_MAX_ENTRIES) -> list[dict[str, Any]]:
    """标题行 + 1 基行号，**围栏代码块内的 `#` 不算**。

    围栏的翻转由 `FENCE_RE` 命中即翻——没有配对检查，所以一个落单的围栏会把后面
    整段都当代码。这个行为同时决定 `canvas_read_text` 的 `outline` 与长文档详情的
    `textOutline` 两处输出。
    """
    entries: list[dict[str, Any]] = []
    in_fence = False
    for index, line in enumerate(content.split("\n")):
        # 用 `trim_start_text` 而不是 `lstrip()`：
        # 两家去掉的字符集双向不同（见 `text_norm` 模块 docstring）。
        trimmed = trim_start_text(line)
        if FENCE_RE.match(trimmed):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if re.match(r"^#{1,6}\s", trimmed):
            text = trimmed if len(trimmed) <= OUTLINE_TEXT_CAP else trimmed[:OUTLINE_TEXT_CAP] + "…"
            entries.append({"line": index + 1, "text": text})
            if len(entries) >= max_entries:
                break
    return entries


# ── 行窗口 ──────────────────────────────────────


@dataclass(frozen=True)
class TextWindow:
    """行窗口的结果：起止行、总行数、文本、是否截断。"""

    start_line: int
    end_line: int
    total_lines: int
    text: str
    truncated: bool


def read_text_window(
    content: str,
    offset_line: int = 1,
    limit_lines: int = READ_TEXT_DEFAULT_LIMIT,
) -> TextWindow:
    """从 `offset_line` 起读 `limit_lines` 行，带两层上限。

    两层截断：
    ① 行数 `min(limit, READ_TEXT_MAX_LIMIT)`（400）；
    ② 字符数 `READ_TEXT_MAX_CHARS`（24000）——逐行累加，**下一行放不下就停并把
       `truncated` 置真**（不是"放下半行"）。所以 `endLine` 是**最后放进去的那一行**。

    `start` 钳到 `[1, max(1, total_lines)]`：空文档（0 行）也回得到
    `startLine = 1`，不是 0。
    """
    lines = content.split("\n")
    total_lines = len(lines)
    start = min(max(1, int(offset_line)), max(1, total_lines))
    limit = min(max(1, int(limit_lines)), READ_TEXT_MAX_LIMIT)
    end = min(total_lines, start + limit - 1)

    out: list[str] = []
    chars = 0
    truncated = False
    last_included = start - 1
    index = start - 1
    while index <= end - 1:
        numbered = f"{index + 1}: {cap_line(lines[index], WINDOW_LINE_CAP)}"
        # `+ 1` 是拼接时的 `\n` 连接符。
        if chars + len(numbered) + 1 > READ_TEXT_MAX_CHARS:
            truncated = True
            break
        out.append(numbered)
        chars += len(numbered) + 1
        last_included = index + 1
        index += 1
    return TextWindow(
        start_line=start,
        end_line=max(start, last_included),
        total_lines=total_lines,
        text="\n".join(out),
        truncated=truncated,
    )


# ── markdown 归一 ─────────


def _push_char(buffer: "_NormalizeBuffer", char: str, raw_offset: int, synthetic: bool) -> None:
    """压一个字符，并处理**空格折叠**。

    折叠规则：字符是空格时，若"缓冲区为空且这个空格是合成的"，或
    "缓冲区最后一个字符也是空格"，就**丢掉它**。所以连续空白在归一文本里总是一个
    空格，且**行首那个真实的空格会留下**（合成空格不会）。
    """
    if char == " ":
        last = len(buffer.normalized) - 1
        if last < 0 or buffer.normalized[last] == " ":
            if last >= 0 or synthetic:
                return
    buffer.normalized.append(char)
    buffer.norm_to_raw.append(raw_offset)
    buffer.synthetic.append(synthetic)


class _NormalizeBuffer:
    """归一化的三个平行数组（`normalized` / `norm_to_raw` / `synthetic`）。"""

    __slots__ = ("normalized", "norm_to_raw", "synthetic")

    def __init__(self) -> None:
        self.normalized: list[str] = []
        self.norm_to_raw: list[int] = []
        self.synthetic: list[bool] = []


@dataclass(frozen=True)
class NormalizeMap:
    """归一化的产物：归一文本 + 它到源文本的位置映射。"""

    normalized: str
    norm_to_raw: tuple[int, ...]
    synthetic: tuple[bool, ...]


def _find_bracket_close(line: str, open_index: int) -> int:
    """配平的 `]` 位置，找不到回 -1。"""
    depth = 0
    for index in range(open_index, len(line)):
        char = line[index]
        if char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
            if depth == 0:
                return index
    return -1


def _match_paren(line: str, at: int) -> int:
    """配平的 `)` 位置，找不到回 -1。"""
    if at >= len(line) or line[at] != "(":
        return -1
    depth = 0
    for index in range(at, len(line)):
        char = line[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index
    return -1


def _find_strippable_delimiters(line: str) -> list[bool]:
    """标出**成对**的行内标记字符。

    只有配到对的 `**` / `__` / `~~` / `*` / `` ` `` 才标（`_` 单独出现不标，
    `~` 单独出现也不标）——token 表就是这几种，别"顺手补全"。
    """
    strip = [False] * len(line)
    open_by_token: dict[str, int] = {}
    index = 0
    while index < len(line):
        char = line[index]
        if char == "\\":
            index += 2
            continue
        if char not in "*_~`":
            index += 1
            continue
        two = line[index : index + 2]
        if two in ("**", "__", "~~"):
            token = two
        elif char in ("*", "`"):
            token = char
        else:
            index += 1
            continue
        opened = open_by_token.get(token)
        if opened is None:
            open_by_token[token] = index
        else:
            for offset in range(len(token)):
                strip[opened + offset] = True
                strip[index + offset] = True
            del open_by_token[token]
        index += len(token)
    return strip


def _push_inline(
    buffer: _NormalizeBuffer,
    line: str,
    line_start: int,
    from_index: int,
    strippable: list[bool] | None = None,
) -> None:
    r"""把一行里"渲染后会显示出来的"字符压进缓冲区。

    五条特例：
    ① 成对标记字符（`**` 之类）**不显示**，跳过；
    ② `![alt](url)` 整个塌成**一个空格**（图片）；
    ③ `[text](url)` 只保留 `text`（链接文字），括号部分跳过；
    ④ `<br>` / `<br/>` 塌成一个空格；
    ⑤ 表格竖线 `|` 塌成一个空格；反斜杠转义（`\x` 形态）吐回 `x`；制表符按空格处理。
    """
    strip = strippable if strippable is not None else _find_strippable_delimiters(line)
    index = from_index
    while index < len(line):
        char = line[index]
        nxt = line[index + 1] if index + 1 < len(line) else ""
        if char in STRIPPABLE_MARK_CHARS and index < len(strip) and strip[index]:
            index += 1
            continue
        if char == "!" and nxt == "[":
            close = _find_bracket_close(line, index + 1)
            if close >= 0:
                paren = _match_paren(line, close + 1)
                if paren >= 0:
                    _push_char(buffer, " ", line_start + index, True)
                    index = paren + 1
                    continue
        if char == "[":
            close = _find_bracket_close(line, index)
            if close >= 0:
                paren = _match_paren(line, close + 1)
                if paren >= 0:
                    # 链接文字从 `[` 之后到 `]` 之前。
                    _push_inline(buffer, line[:close], line_start, index + 1, strip)
                    index = paren + 1
                    continue
        if char == "<":
            matched = BREAK_TAG_RE.match(line[index:])
            if matched is not None:
                _push_char(buffer, " ", line_start + index, True)
                index += len(matched.group(0))
                continue
        if char == "|":
            _push_char(buffer, " ", line_start + index, True)
            index += 1
            continue
        if char == "\\" and nxt and nxt in ESCAPABLE_CHARS:
            _push_char(buffer, nxt, line_start + index + 1, False)
            index += 2
            continue
        _push_char(buffer, " " if char == "\t" else char, line_start + index, char == "\t")
        index += 1


def build_markdown_normalize_map(raw: str) -> NormalizeMap:
    """markdown 源 → "渲染后文本" + 位置映射。

    逐行分类：
    - 围栏行（```/~~~）→ 翻 `in_fence`，该行只吐一个合成空格；
    - 围栏内 → 原样吐字符（代码块内容**是**显示出来的）；
    - 表格分隔行（同时含 `|`、`-` 且整行只由 `|:- ` 组成）→ 只吐一个合成空格；
    - 水平线（`---` / `***` / `___` 三个以上）→ 只吐一个合成空格；
    - 其余 → 剥块级前缀（`# ` / `> ` / `- ` / `1. ` / `- [x] `）后走 `_push_inline`，
      行尾补一个合成空格。

    收尾把**尾部那些合成空格**逐个弹掉。
    """
    buffer = _NormalizeBuffer()
    lines = raw.split("\n")
    in_fence = False
    offset = 0
    for line in lines:
        line_start = offset
        offset += len(line) + 1
        if FENCE_RE.match(line):
            in_fence = not in_fence
            _push_char(buffer, " ", line_start, True)
            continue
        if in_fence:
            for index, char in enumerate(line):
                _push_char(buffer, char, line_start + index, False)
            _push_char(buffer, " ", line_start + len(line), True)
            continue
        if "|" in line and "-" in line and TABLE_DELIM_RE.match(line):
            _push_char(buffer, " ", line_start, True)
            continue
        # 还要求去掉两端空白后至少 3 个字符（见 `canvas.value_semantics` 的 `trim_text`）。
        if HORIZONTAL_RULE_RE.match(line) and len(trim_text(line)) >= 3:
            _push_char(buffer, " ", line_start, True)
            continue
        prefix = BLOCK_PREFIX_RE.match(line)
        content_from = len(prefix.group(0)) if prefix is not None else 0
        _push_inline(buffer, line, line_start, content_from)
        _push_char(buffer, " ", line_start + len(line), True)

    while len(buffer.normalized) > 0 and buffer.normalized[-1] == " " and buffer.synthetic[-1]:
        buffer.normalized.pop()
        buffer.norm_to_raw.pop()
        buffer.synthetic.pop()
    return NormalizeMap(
        normalized="".join(buffer.normalized),
        norm_to_raw=tuple(buffer.norm_to_raw),
        synthetic=tuple(buffer.synthetic),
    )


def collapse_rendered_text(text: str) -> str:
    """空白串归一成一个空格。"""
    return WHITESPACE_RUN_RE.sub(" ", text)


def _count_occurrences_before(haystack: str, needle: str, before: int) -> int:
    """`needle` 在 `before` 之前出现几次。

    步进是 `index + 1`（**允许重叠**），别改成 `+ len(needle)`：`occurrence`
    是回填给编辑的锚点，重叠计数必须稳定。
    """
    count = 0
    cursor = 0
    while cursor < before:
        found = haystack.find(needle, cursor)
        if found < 0 or found >= before:
            break
        count += 1
        cursor = found + 1
    return count


def _map_norm_range_to_source(
    raw: str, mapping: NormalizeMap, start_norm: int, end_norm: int
) -> dict[str, Any] | None:
    """归一区间 → 源文本区间。

    两端先各自跳过合成字符（那些位置在源文本里没有对应字符），再取
    `norm_to_raw` 的首尾。全空白的结果按"没找到"处理。
    """
    # 防御：区间必须落在映射表内（调用方今天保证得到，但这是纯函数、会被复用——
    # 越界在这里是 IndexError，在调用方那边就成了一条没有上下文的崩溃）。
    if start_norm < 0 or end_norm >= len(mapping.norm_to_raw) or end_norm < start_norm:
        return None
    low = start_norm
    high = end_norm
    while low <= high and mapping.synthetic[low]:
        low += 1
    while high >= low and mapping.synthetic[high]:
        high -= 1
    if high < low:
        return None
    start = mapping.norm_to_raw[low]
    end = mapping.norm_to_raw[high] + 1
    if end <= start:
        return None
    source_exact = raw[start:end]
    # 全空白的结果按"没找到"处理。
    if trim_text(source_exact) == "":
        return None
    return {
        "start": start,
        "end": end,
        "sourceExact": source_exact,
        "occurrence": _count_occurrences_before(raw, source_exact, start),
    }


def _strip_inline_marks_with_map(text: str) -> tuple[str, list[int]]:
    """去掉行内标记字符，留位置映射。"""
    chars: list[str] = []
    positions: list[int] = []
    for index, char in enumerate(text):
        if char in INLINE_MARK_CHARS:
            continue
        chars.append(char)
        positions.append(index)
    return "".join(chars), positions


def _strip_inline_marks(text: str) -> str:
    """去掉行内标记字符（`*` / `~` / 反引号）。"""
    return "".join(char for char in text if char not in INLINE_MARK_CHARS)


def find_rendered_text_in_source(
    raw: str, mapping: NormalizeMap, query: str, max_matches: int = GREP_DEFAULT_MAX_MATCHES
) -> list[dict[str, Any]]:
    """在归一文本里找回源文本锚点。

    两趟：先在归一文本里直找；**一趟没命中**才去掉行内标记再找一趟
    （`**班长**（瞌眼）` 这种：用户搜的是渲染后的 `班长（瞌眼）`，源文本里却夹着
    `**`）。第二趟的 `matchedText` 仍是**源文本子串**（由映射反查出来的），所以
    agent 拿它当锚点可以直接使用。

    去重按 `(start, end)`——同一处被两趟各命中一次只算一条。
    """
    # 检索前先归一空白、再去两端空白（`trim_text`）。
    needle = trim_text(collapse_rendered_text(query))
    if needle == "":
        return []

    def _collect(haystack: str, probe: str, to_norm_range: Any) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        cursor = 0
        while len(found) < max_matches and cursor <= len(haystack) - len(probe):
            index = haystack.find(probe, cursor)
            if index < 0:
                break
            cursor = index + 1
            norm_range = to_norm_range(index)
            if norm_range is None:
                continue
            resolved = _map_norm_range_to_source(raw, mapping, norm_range[0], norm_range[1])
            if resolved is None:
                continue
            if any(prev["start"] == resolved["start"] and prev["end"] == resolved["end"] for prev in found):
                continue
            found.append(resolved)
        return found

    direct = _collect(mapping.normalized, needle, lambda index: (index, index + len(needle) - 1))
    if direct:
        return direct

    stripped_haystack, positions = _strip_inline_marks_with_map(mapping.normalized)
    # 去标记后的检索词同样要去两端空白。
    stripped_needle = trim_text(_strip_inline_marks(needle))
    if stripped_needle == "":
        return []

    def _to_norm_range(index: int) -> tuple[int, int] | None:
        low = positions[index] if index < len(positions) else None
        high_index = index + len(stripped_needle) - 1
        high = positions[high_index] if high_index < len(positions) else None
        if low is None or high is None:
            return None
        return (low, high)

    return _collect(stripped_haystack, stripped_needle, _to_norm_range)


# ── grep ───────────────────────────────────────


@dataclass(frozen=True)
class GrepOutcome:
    """grep 的结果：匹配总数、匹配列表、截断标志、命中通道（另带正则编译失败标志）。"""

    total_matches: int
    matches: list[dict[str, Any]]
    truncated: bool
    matched_via: str
    invalid_pattern: bool = False


def grep_text_content(
    content: str,
    query: str,
    *,
    regex: bool = False,
    context_before: int | None = None,
    context_after: int | None = None,
    max_matches: int | None = None,
) -> GrepOutcome:
    """节点内 grep（含"渲染后文本"兜底）。

    四条判断：

    - **智能大小写**：`query` 里有 ASCII 大写字母 → 区分大小写，否则不区分。
      **regex 模式也走同一条**（判定在选模式之前完成）。
    - **零长匹配**：跳过，否则 `**` 这类模式会在一个位置上死循环。
    - **`truncated`**：一旦有匹配被 `maxMatches` 挡下就置真（**不是**"正好等于上限"）。
    - **`matchedVia`**：`totalMatches > 0 || regex` 时为 `source`；否则跑渲染兜底，
      有命中给 `rendered`，没命中仍回 `source`。

    `regex=True` 用 Python 的 `re`（方言差见模块 docstring 第 1 条）；编译失败
    → `invalid_pattern=True`（调用方翻成 `Invalid regex pattern: <query>`）。
    """
    effective_max = min(
        max_matches if max_matches is not None else GREP_DEFAULT_MAX_MATCHES,
        GREP_HARD_MAX_MATCHES,
    )
    before = max(0, context_before if context_before is not None else GREP_DEFAULT_CONTEXT)
    after = max(0, context_after if context_after is not None else GREP_DEFAULT_CONTEXT)
    if query == "":
        return GrepOutcome(total_matches=0, matches=[], truncated=False, matched_via="source")

    case_sensitive = bool(UPPERCASE_ASCII_RE.search(query))
    flags = 0 if case_sensitive else re.IGNORECASE
    pattern_text = query if regex else re.escape(query)
    try:
        pattern = re.compile(pattern_text, flags)
    except re.error:
        return GrepOutcome(
            total_matches=0,
            matches=[],
            truncated=False,
            matched_via="source",
            invalid_pattern=True,
        )

    lines = content.split("\n")
    line_starts: list[int] = []
    accumulator = 0
    for line in lines:
        line_starts.append(accumulator)
        accumulator += len(line) + 1

    matches: list[dict[str, Any]] = []
    total_matches = 0
    truncated = False
    for index, line in enumerate(lines):
        for found in pattern.finditer(line):
            matched_text = found.group(0)
            if len(matched_text) == 0:
                continue
            total_matches += 1
            if len(matches) >= effective_max:
                truncated = True
                continue
            absolute_offset = line_starts[index] + found.start()
            first = max(0, index - before)
            last = min(len(lines) - 1, index + after)
            matches.append(
                {
                    "line": index + 1,
                    "matchedText": matched_text,
                    "occurrence": _count_occurrences_before(content, matched_text, absolute_offset),
                    "snippet": format_numbered_lines(lines[first : last + 1], first + 1),
                }
            )

    if total_matches > 0 or regex:
        return GrepOutcome(
            total_matches=total_matches,
            matches=matches,
            truncated=truncated,
            matched_via="source",
        )

    mapping = build_markdown_normalize_map(content)
    recovered = find_rendered_text_in_source(content, mapping, query, effective_max)
    if not recovered:
        return GrepOutcome(total_matches=0, matches=[], truncated=False, matched_via="source")

    rendered_matches: list[dict[str, Any]] = []
    for hit in recovered:
        start_line = line_of_offset(content, hit["start"])
        end_line = line_of_offset(content, max(hit["start"], hit["end"] - 1))
        first = max(0, start_line - 1 - before)
        last = min(len(lines) - 1, end_line - 1 + after)
        rendered_matches.append(
            {
                "line": start_line,
                "matchedText": hit["sourceExact"],
                "occurrence": hit["occurrence"],
                "snippet": format_numbered_lines(lines[first : last + 1], first + 1),
            }
        )
    return GrepOutcome(
        total_matches=len(rendered_matches),
        matches=rendered_matches,
        truncated=len(rendered_matches) >= effective_max,
        matched_via="rendered",
    )


__all__ = [
    "GREP_DEFAULT_CONTEXT",
    "GREP_DEFAULT_MAX_MATCHES",
    "GREP_HARD_MAX_MATCHES",
    "GREP_LINE_CAP",
    "GrepOutcome",
    "NormalizeMap",
    "OUTLINE_MAX_ENTRIES",
    "OUTLINE_TEXT_CAP",
    "READ_TEXT_DEFAULT_LIMIT",
    "READ_TEXT_MAX_CHARS",
    "READ_TEXT_MAX_LIMIT",
    "STRIPPABLE_MARK_CHARS",
    "TextWindow",
    "WINDOW_LINE_CAP",
    "build_markdown_normalize_map",
    "build_markdown_outline",
    "cap_line",
    "collapse_rendered_text",
    "count_lines",
    "find_rendered_text_in_source",
    "format_numbered_lines",
    "grep_text_content",
    "line_of_offset",
    "read_text_window",
    "utf16_length",
]
