"""文本版本 diff 引擎——行级 hunk 的 Myers 与 coarse 两条路径。

生产调用方只有一个：`src/canvas/text_versions.py` 的 `TextVersion.diff`，
固定传 `ignoreWhitespace: True` + `coalesceBlankGaps: True`：

- **ignoreWhitespace**：编辑器每次保存都会重排 markdown 格式（表格对齐、空行
  摆放），按字节比对会把用户真正的编辑埋在从未做过的改动下面；
- **coalesceBlankGaps**：markdown 段落改写会把段间的空行全部保留，不桥接的话
  一次编辑会被拆成每段一对 `-/+`。

辅助函数全部保留（不因为当前唯一调用方的参数而砍分支）：空白折叠键、两个差分器
（Myers 与 coarse 兜底）、空行桥接、相邻分组、渲染等价判定、预算内拼接、只删
分类，出口 `compute_line_diff_hunks` 把它们串成一条链。

## 语义口径（两处必须写明的 JS↔Python 边界）

1. **JS 正则的 `\\s` 字符类**：含 `\\ufeff`（BOM）与 `\\u00a0` 等 Unicode
   空白，Python `re` 的 `\\s` **不含** `\\ufeff`。这里显式拼出 JS 的字符类
   （ECMA-262 WhiteSpace + LineTerminator），否则一行带 BOM 的文本在
   whitespace 折叠时两侧结果不同。
2. **字符串长度**：JS 的 `length` / `slice` 数 **UTF-16 码元**，Python 数字符。
   本模块不模拟码元长度：所有长度比较都在 Python 字符串上自洽
   （`len(old_chunk) <= len(new_chunk)` 这类判据两侧同源），分页与字符预算按
   Python 字符计数即可。

## 测试

`tests/canvas/test_text_versions_service.py` 经服务出口覆盖本模块（分页、
上下文档位与预算分支）。
"""

from __future__ import annotations

import re

from .value_semantics import trim_text

# myers 的编辑距离预算（D 的上限）。超过就回 `None`，由调用方落到 coarse 单 hunk。
MYERS_MAX_D = 2000

# deletion-only 分类时读进内存的字符预算（新旧两段合计）。
DELETE_ONLY_CLASSIFY_MAX_CHARS = 256 * 1024

# 两个 hunk 之间隔着最多几条**空行**就桥接成一个。
BLANK_GAP_COALESCE_MAX_LINES = 2

# 分页时各内容档（S/M/L）的 hunk 数上限。
TEXT_VERSION_DIFF_HUNK_LIMIT = {"S": 2000, "M": 500, "L": 200}

# 各内容档的上下文行数：S/M 档 3 行，L 档 1 行。
TEXT_VERSION_DIFF_CONTEXT_LINES = {"S": 3, "M": 3, "L": 1}

# JS 正则 `\\s` 的完整字符类：ECMA-262 的 WhiteSpace + LineTerminator。
# 与 Python `re` 的 `\\s` 差在 `\\ufeff`（BOM）——见模块 docstring 第 1 条。
_JS_WHITESPACE = "\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
_JS_WHITESPACE_RE = re.compile(f"[{_JS_WHITESPACE}]")
# 整行只由空白、`|`、`:`、`-` 组成（表格装饰行）。
_WS_PIPE_COLON_DASH_RE = re.compile(f"^[{_JS_WHITESPACE}|:-]+$")


def whitespace_insensitive_key(line: str) -> str:
    """把一行折成忽略空白差异的键。

    剥行尾空白、取缩进，正文里 `{2,}` 连续空格塌成一个；整行是
    "空白/|/:/—"（表格装饰行）时另走"删全部空白 + 长横线塌成单横线"那一支。
    """
    without_trailing = re.sub(r"[ \t]+$", "", line)
    indent_match = re.match(r"^[ \t]*", without_trailing)
    # `^[ \\t]*` 恒匹配（空也算），indent 至少是空串。
    indent = indent_match.group(0) if indent_match is not None else ""
    body = without_trailing[len(indent) :]
    if len(body) > 0 and _WS_PIPE_COLON_DASH_RE.fullmatch(body) is not None:
        # 删全部空白，再把连续 `-` 塌成单个。
        return indent + re.sub(r"-{2,}", "-", _JS_WHITESPACE_RE.sub("", body))
    # 连续空格/制表塌成一个空格。
    return indent + re.sub(r"[ \t]{2,}", " ", body)


def myers_line_hunks(old_lines: list[str], new_lines: list[str]) -> list[dict] | None:
    """Myers O(ND) 行级 diff。

    输入是**键**（`ignoreWhitespace` 时是 `whitespace_insensitive_key` 的结果）。
    返回 `{oldStart, oldCount, newStart, newCount}` 的 hunk 表（0 基、闭开区间）；
    编辑距离超过 `MYERS_MAX_D` 时回 `None`（调用方落 coarse）。
    """
    start = 0
    old_len = len(old_lines)
    new_len = len(new_lines)
    while start < old_len and start < new_len and old_lines[start] == new_lines[start]:
        start += 1
    old_end = old_len
    new_end = new_len
    while old_end > start and new_end > start and old_lines[old_end - 1] == new_lines[new_end - 1]:
        old_end -= 1
        new_end -= 1
    a = old_lines[start:old_end]
    b = new_lines[start:new_end]
    n = len(a)
    m = len(b)
    if n == 0 and m == 0:
        return []
    if n == 0:
        return [{"oldStart": start, "oldCount": 0, "newStart": start, "newCount": m}]
    if m == 0:
        return [{"oldStart": start, "oldCount": n, "newStart": start, "newCount": 0}]
    max_d = min(n + m, MYERS_MAX_D)
    offset = max_d
    v = [0] * (2 * max_d + 2)
    trace: list[list[int]] = []
    found_d = -1
    d = 0
    while d <= max_d:
        trace.append(list(v))
        next_v = list(v)
        k = -d
        while k <= d:
            if -max_d <= k <= max_d:
                if k == -d or (k != d and v[k - 1 + offset] < v[k + 1 + offset]):
                    x = v[k + 1 + offset]
                else:
                    x = v[k - 1 + offset] + 1
                y = x - k
                while x < n and y < m and a[x] == b[y]:
                    x += 1
                    y += 1
                next_v[k + offset] = x
                if x >= n and y >= m:
                    found_d = d
                    break
            k += 2
        v = next_v
        if found_d >= 0:
            break
        d += 1
    if found_d < 0:
        return None
    ops: list[str] = []
    x = n
    y = m
    d = found_d
    while d > 0:
        prev = trace[d]
        k = x - y
        if k == -d or (k != d and prev[k - 1 + offset] < prev[k + 1 + offset]):
            prev_k = k + 1
        else:
            prev_k = k - 1
        prev_x = prev[prev_k + offset]
        prev_y = prev_x - prev_k
        while x > prev_x and y > prev_y:
            ops.append("equal")
            x -= 1
            y -= 1
        if x == prev_x:
            ops.append("insert")
            y -= 1
        else:
            ops.append("delete")
            x -= 1
        d -= 1
    while x > 0 and y > 0:
        ops.append("equal")
        x -= 1
        y -= 1
    while x > 0:
        ops.append("delete")
        x -= 1
    while y > 0:
        ops.append("insert")
        y -= 1
    ops.reverse()
    hunks: list[dict] = []
    old_line = start
    new_line = start
    current: dict | None = None
    for op in ops:
        if op == "equal":
            if current is not None:
                hunks.append(current)
                current = None
            old_line += 1
            new_line += 1
            continue
        if current is None:
            current = {"oldStart": old_line, "oldCount": 0, "newStart": new_line, "newCount": 0}
        if op == "delete":
            current["oldCount"] += 1
            old_line += 1
        else:
            current["newCount"] += 1
            new_line += 1
    if current is not None:
        hunks.append(current)
    return hunks


def coarse_line_hunk(old_lines: list[str], new_lines: list[str]) -> dict | None:
    """前后缀夹逼出**单** hunk。

    与 `myers_line_hunks` 同一套前后缀剥法；中段完全没差
    （`old_end == start and new_end == start`）回 `None`。myers 超预算时它造的
    那个单 hunk 就叫 coarse。
    """
    start = 0
    old_len = len(old_lines)
    new_len = len(new_lines)
    while start < old_len and start < new_len and old_lines[start] == new_lines[start]:
        start += 1
    old_end = old_len
    new_end = new_len
    while old_end > start and new_end > start and old_lines[old_end - 1] == new_lines[new_end - 1]:
        old_end -= 1
        new_end -= 1
    if old_end == start and new_end == start:
        return None
    return {
        "oldStart": start,
        "oldCount": old_end - start,
        "newStart": start,
        "newCount": new_end - start,
    }


def hunk_has_content(hunk: dict, old_lines: list[str], new_lines: list[str]) -> bool:
    """hunk 两侧有没有**非空**行。

    给 blank-gap 桥接用：两个都只有空行的 hunk 不桥（桥了会把空行挪动吞掉）。
    判空走 `trim_text`（JS `trim` 语义，空白集与 Python `str.strip` 不同；见
    `src/canvas/value_semantics.py` 的 `trim_text`）。
    """
    for i in range(hunk["oldCount"]):
        if trim_text(old_lines[hunk["oldStart"] + i] if hunk["oldStart"] + i < len(old_lines) else "") != "":
            return True
    for i in range(hunk["newCount"]):
        if trim_text(new_lines[hunk["newStart"] + i] if hunk["newStart"] + i < len(new_lines) else "") != "":
            return True
    return False


def coalesce_blank_gap_hunks(
    hunks: list[dict], old_lines: list[str], new_lines: list[str]
) -> list[dict]:
    """桥接只隔着空行的相邻 hunk。

    相邻两个 hunk 之间只有 ≤2 行**空行**、且两侧 hunk 都有实质内容时，并成一个。
    """
    out: list[dict] = []
    for hunk in hunks:
        prev = out[-1] if out else None
        if prev is not None:
            gap_start = prev["oldStart"] + prev["oldCount"]
            gap = hunk["oldStart"] - gap_start
            bridge = gap <= BLANK_GAP_COALESCE_MAX_LINES
            i = 0
            while bridge and i < gap:
                if trim_text(old_lines[gap_start + i] if gap_start + i < len(old_lines) else "") != "":
                    bridge = False
                i += 1
            if bridge and hunk_has_content(prev, old_lines, new_lines) and hunk_has_content(
                hunk, old_lines, new_lines
            ):
                prev["oldCount"] = hunk["oldStart"] + hunk["oldCount"] - prev["oldStart"]
                prev["newCount"] = hunk["newStart"] + hunk["newCount"] - prev["newStart"]
                continue
        out.append({**hunk})
    return out


def group_adjacent_hunks(hunks: list[dict], context_lines: int) -> list[list[dict]]:
    """把间隔足够近的 hunk 并成一组。

    间隔 `<= contextLines * 2` 的 hunk 并进同一组——一组内的 hunk 之间的上下文行
    会**整段**渲染（不是各带各的 context）。
    """
    groups: list[list[dict]] = []
    for hunk in hunks:
        current = groups[-1] if groups else None
        previous = current[-1] if current else None
        gap = hunk["oldStart"] - (previous["oldStart"] + previous["oldCount"]) if previous is not None else float("nan")
        if current is not None and previous is not None and gap <= context_lines * 2:
            current.append(hunk)
        else:
            groups.append([hunk])
    return groups


def canonical_blank_shape(
    lines: list[str], start: int, end: int, trim_tail: bool
) -> list[str]:
    """一段行的"渲染等价形状"。

    空行塌成**一个** `""`（连续空行算一个）、非空行走
    `whitespace_insensitive_key`；`trim_tail` 时去掉尾部的空行哨兵。
    """
    out: list[str] = []
    for i in range(max(0, start), min(len(lines), end)):
        line = lines[i]
        # 判空走 `trim_text`（JS `trim` 语义）。
        if trim_text(line) == "":
            if not out or out[-1] != "":
                out.append("")
            continue
        out.append(whitespace_insensitive_key(line))
    if trim_tail:
        while out and out[-1] == "":
            out.pop()
    return out


def is_rendering_equivalent_change(
    group: list[dict], old_lines: list[str], new_lines: list[str]
) -> bool:
    """这组 hunk 是否只改了空白、渲染上前后没变。

    一组 hunk 改的全是**空白**、且按 canonical 形状看前后没变 → 渲染等价，
    这组 hunk 从结果里**整组摘掉**。
    """
    for hunk in group:
        for i in range(hunk["oldCount"]):
            if trim_text(old_lines[hunk["oldStart"] + i] if hunk["oldStart"] + i < len(old_lines) else "") != "":
                return False
        for i in range(hunk["newCount"]):
            if trim_text(new_lines[hunk["newStart"] + i] if hunk["newStart"] + i < len(new_lines) else "") != "":
                return False
    first = group[0]
    last = group[-1]
    old_end = last["oldStart"] + last["oldCount"]
    new_end = last["newStart"] + last["newCount"]
    trim_tail = old_end + 1 >= len(old_lines) and new_end + 1 >= len(new_lines)
    before = canonical_blank_shape(old_lines, first["oldStart"] - 1, old_end + 1, trim_tail)
    after = canonical_blank_shape(new_lines, first["newStart"] - 1, new_end + 1, trim_tail)
    return len(before) == len(after) and all(
        left == right for left, right in zip(before, after)
    )


def join_line_range_within_budget(
    lines: list[str], start: int, count: int, max_chars: int
) -> str | None:
    """把一段行接成字符串，并守住字符预算。

    把 `count` 行接成一段（`count-1` 个换行 + 行长）；超 `maxChars` 回 `None`。
    """
    if count <= 0:
        return ""
    chars = count - 1
    for i in range(count):
        chars += len(lines[start + i])
        if chars > max_chars:
            return None
    if count == 1:
        return lines[start]
    return "\n".join(lines[start : start + count])


def classify_deletion_only_change(
    hunk: dict, old_lines: list[str], new_lines: list[str]
) -> dict | None:
    """把"只删了一段"的改 hunk 渲染成删除 + 保留两截。

    一个改 hunk 如果**只删了一段**（新内容 = 旧内容的真子串：公共前后缀吃掉整段
    新内容），就把它渲染成 `del`（删掉的那些行）+ `retained`（保留行的行号）——
    编辑器视角的"删掉第 N 行之后的内容"。
    """
    if hunk["oldCount"] == 0 or hunk["newCount"] == 0:
        return None
    old_chunk = join_line_range_within_budget(
        old_lines, hunk["oldStart"], hunk["oldCount"], DELETE_ONLY_CLASSIFY_MAX_CHARS
    )
    if old_chunk is None:
        return None
    new_chunk = join_line_range_within_budget(
        new_lines,
        hunk["newStart"],
        hunk["newCount"],
        DELETE_ONLY_CLASSIFY_MAX_CHARS - len(old_chunk),
    )
    if new_chunk is None or len(old_chunk) <= len(new_chunk):
        return None
    prefix_length = 0
    while (
        prefix_length < len(new_chunk) and old_chunk[prefix_length] == new_chunk[prefix_length]
    ):
        prefix_length += 1
    suffix_length = 0
    max_suffix = len(new_chunk) - prefix_length
    while (
        suffix_length < max_suffix
        and old_chunk[len(old_chunk) - suffix_length - 1]
        == new_chunk[len(new_chunk) - suffix_length - 1]
    ):
        suffix_length += 1
    if prefix_length + suffix_length != len(new_chunk):
        return None
    deleted_start_line = hunk["oldStart"]
    for i in range(prefix_length):
        if old_chunk[i] == "\n":
            deleted_start_line += 1
    deleted_text = old_chunk[prefix_length : len(old_chunk) - suffix_length]
    deleted_lines = [
        {"kind": "del", "oldLine": deleted_start_line + index + 1, "text": text}
        for index, text in enumerate(deleted_text.split("\n"))
    ]
    retained_lines = [
        {"kind": "retained", "newLine": hunk["newStart"] + index + 1, "text": new_lines[hunk["newStart"] + index]}
        for index in range(hunk["newCount"])
    ]
    return {"deletedLines": deleted_lines, "retainedLines": retained_lines}


def compute_line_diff_hunks(
    old_text: str, new_text: str, options: dict
) -> dict:
    """行级 diff 的出口：算 hunk、分组、分类、分页。

    `options` 的键：`ignoreWhitespace` / `coalesceBlankGaps` /
    `contextLines` / `hunkOffset` / `maxHunks`。

    返回 `{hunks, total, truncated, coarse, addedLines, removedLines}`：
    `hunks` 是**分页后**的那一页，`total` 是**分组后**的组数，
    `addedLines` / `removedLines` 是**分页前**全量的统计。
    """
    old_lines: list[str] = [] if len(old_text) == 0 else old_text.split("\n")
    new_lines: list[str] = [] if len(new_text) == 0 else new_text.split("\n")
    old_keys = [whitespace_insensitive_key(line) for line in old_lines] if options["ignoreWhitespace"] else old_lines
    new_keys = [whitespace_insensitive_key(line) for line in new_lines] if options["ignoreWhitespace"] else new_lines
    coarse = False
    raw_hunks = myers_line_hunks(old_keys, new_keys)
    if raw_hunks is None:
        coarse = True
        fallback = coarse_line_hunk(old_keys, new_keys)
        raw_hunks = [fallback] if fallback is not None else []
    if not coarse and options["coalesceBlankGaps"] and len(raw_hunks) > 1:
        raw_hunks = coalesce_blank_gap_hunks(raw_hunks, old_lines, new_lines)
    context = max(0, options["contextLines"])
    entries: list[list[dict]] = []
    for group in group_adjacent_hunks(raw_hunks, context):
        if options["ignoreWhitespace"] and is_rendering_equivalent_change(
            group, old_lines, new_lines
        ):
            continue
        first = group[0]
        last = group[-1]
        combined_hunk = {
            "oldStart": first["oldStart"],
            "oldCount": last["oldStart"] + last["oldCount"] - first["oldStart"],
            "newStart": first["newStart"],
            "newCount": last["newStart"] + last["newCount"] - first["newStart"],
        }
        group_deletion_only = None if coarse else classify_deletion_only_change(combined_hunk, old_lines, new_lines)
        if group_deletion_only is not None:
            entries.append([{"hunk": combined_hunk, "deletionOnly": group_deletion_only}])
            continue
        entries.append(
            [
                {
                    "hunk": hunk,
                    # coarse 区段可能横跨全文档：既不够细、并组也会击穿大文件预算。
                    "deletionOnly": None if coarse else classify_deletion_only_change(hunk, old_lines, new_lines),
                }
                for hunk in group
            ]
        )
    added_lines = 0
    removed_lines = 0
    for group in entries:
        for entry in group:
            if entry["deletionOnly"] is not None:
                removed_lines += len(entry["deletionOnly"]["deletedLines"])
                continue
            added_lines += entry["hunk"]["newCount"]
            removed_lines += entry["hunk"]["oldCount"]
    total = len(entries)
    offset = max(0, options["hunkOffset"] if options["hunkOffset"] is not None else 0)
    page = entries[offset : offset + max(0, options["maxHunks"])]
    hunks: list[dict] = []
    for group in page:
        first_hunk = group[0]["hunk"]
        last_hunk = group[-1]["hunk"]
        lines: list[dict] = []
        leading = min(context, first_hunk["oldStart"], first_hunk["newStart"])
        for i in range(first_hunk["oldStart"] - leading, first_hunk["oldStart"]):
            lines.append(
                {
                    "kind": "context",
                    "oldLine": i + 1,
                    "newLine": first_hunk["newStart"] - (first_hunk["oldStart"] - i) + 1,
                    "text": old_lines[i],
                }
            )
        for index, entry in enumerate(group):
            hunk = entry["hunk"]
            deletion_only = entry["deletionOnly"]
            if deletion_only is not None:
                lines.extend(deletion_only["deletedLines"])
                lines.extend(deletion_only["retainedLines"])
            else:
                for i in range(hunk["oldCount"]):
                    lines.append(
                        {
                            "kind": "del",
                            "oldLine": hunk["oldStart"] + i + 1,
                            "text": old_lines[hunk["oldStart"] + i],
                        }
                    )
                for i in range(hunk["newCount"]):
                    lines.append(
                        {
                            "kind": "add",
                            "newLine": hunk["newStart"] + i + 1,
                            "text": new_lines[hunk["newStart"] + i],
                        }
                    )
            next_hunk = group[index + 1]["hunk"] if index + 1 < len(group) else None
            if next_hunk is None:
                continue
            gap_old = hunk["oldStart"] + hunk["oldCount"]
            gap_new = hunk["newStart"] + hunk["newCount"]
            for i in range(next_hunk["oldStart"] - gap_old):
                lines.append(
                    {
                        "kind": "context",
                        "oldLine": gap_old + i + 1,
                        "newLine": gap_new + i + 1,
                        "text": old_lines[gap_old + i],
                    }
                )
        tail_start_old = last_hunk["oldStart"] + last_hunk["oldCount"]
        tail_start_new = last_hunk["newStart"] + last_hunk["newCount"]
        trailing = min(
            context,
            max(0, len(old_lines) - tail_start_old),
            max(0, len(new_lines) - tail_start_new),
        )
        for i in range(trailing):
            lines.append(
                {
                    "kind": "context",
                    "oldLine": tail_start_old + i + 1,
                    "newLine": tail_start_new + i + 1,
                    "text": old_lines[tail_start_old + i],
                }
            )
        hunks.append(
            {
                "oldStart": first_hunk["oldStart"] - leading + 1,
                "oldCount": tail_start_old + trailing - (first_hunk["oldStart"] - leading),
                "newStart": first_hunk["newStart"] - leading + 1,
                "newCount": tail_start_new + trailing - (first_hunk["newStart"] - leading),
                "lines": lines,
            }
        )
    return {
        "hunks": hunks,
        "total": total,
        "truncated": offset + len(hunks) < total,
        "coarse": coarse,
        "addedLines": added_lines,
        "removedLines": removed_lines,
    }


__all__ = [
    "BLANK_GAP_COALESCE_MAX_LINES",
    "DELETE_ONLY_CLASSIFY_MAX_CHARS",
    "MYERS_MAX_D",
    "TEXT_VERSION_DIFF_CONTEXT_LINES",
    "TEXT_VERSION_DIFF_HUNK_LIMIT",
    "canonical_blank_shape",
    "classify_deletion_only_change",
    "coalesce_blank_gap_hunks",
    "coarse_line_hunk",
    "compute_line_diff_hunks",
    "group_adjacent_hunks",
    "hunk_has_content",
    "is_rendering_equivalent_change",
    "join_line_range_within_budget",
    "myers_line_hunks",
    "whitespace_insensitive_key",
]
