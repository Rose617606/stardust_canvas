"""锚点编辑：按"精确串 + 前后锚"定位、整批套用、以及回溯阶梯。

主线是三组函数：`resolve_edit` / `select_occurrence` / `resolve_insertion_point`
把一条编辑的锚点解析成区间；`apply_anchored_document_text_edits` 一次套用整批；
`build_revert_anchor_ladder` 生成由严到松的回溯候选。

**`revert-edits` 与 `apply-edits` 共用这一套**，两条路的差别只在**怎么调用**它：

- `apply` 一次传整批 → 任一冲突整批不落地（`ok:false`）；
- `revert` **逐条**传（每条在阶梯上试到第一个能用的变体为止）→ 一条失败不影响别人。

编辑对象在这一层**保持线上形状**（`annotationId` / `targetIndex` / `exact` / `prefix` /
`suffix` / `occurrence` / `replacement`）：`results` 与 `applied` 会**原样把它们回给客户端**，
换成蛇形还得在出网前换回来（与资产行、节点 `data` 同一套约定）。这也是
`{...edit}` 这种展开能成立的原因——本模块用 `dict(edit)` 对应它。

⚠️ **`revert-edits` 这一支用不到** `attach_conflict_hints` / `hint_snippet` /
`format_numbered_lines`（冲突时的"最近匹配提示"）——它们服务 `apply-edits` 那一支；
revert 取的是 `apply` 回执里那条 `results[0]` 原样。
"""

import logging
from typing import Any, Mapping, Sequence

from .text_units import (
    char_codes,
    index_of,
    slice_text,
    starts_with,
    utf16_length,
)
from .value_semantics import trim_text

logger = logging.getLogger(__name__)

# 精确串找不到 / 找到多处（没给 occurrence）时回给调用方的那两个字符串。
# 它们是**判据的返回值**，不是异常——两条分岔路径各回一个。
REASON_NOT_FOUND = "not_found"
REASON_AMBIGUOUS = "ambiguous"

# 回执里反查锚用的窗口宽度：前后各 32 个字符。
REVERSE_ANCHOR_WINDOW = 32

# 重号键里 `targetIndex` 的缺省值：缺键或为 `null` 时取 0。
DEFAULT_TARGET_INDEX = 0

# `"\n"` 的**码元值**：行号统计按码元逐个比较。
_LINE_FEED_CODE = ord("\n")


class _Undefined:
    """缺键哨兵：代表"没有这个键"。（`occurrence` / `targetIndex` 两条语义都靠它分岔）

    **缺键（或显式 `undefined`）与"值为 `null`"是两回事**——这是本模块最要命的一条，
    也是本项目已经写进 `models.py` 模块头的那条约定。Python 的 `dict.get(k)` 把两者
    都回成 `None`，所以那两处判据一律走 `edit.get(k, UNDEFINED)`：

    | 输入 | Python 里的对等物 | 是否缺键 | 是否非缺键 |
    |---|---|---|---|
    | 请求里没这个键 | **键缺席** | 真 | 假 |
    | `"occurrence": null` | 键在、值是 `None` | **假** | **真** |

    `select_occurrence` 的缺键判据与 `build_revert_anchor_ladder` 第 4 级的前提用的
    正是这两列——`null` 在两处都走**另一支**（一处回 `not_found`、一处**生成**阶梯）。
    """

    __slots__ = ()

    def __repr__(self) -> str:  # pragma: no cover —— 只为人读日志
        return "UNDEFINED"


# **单例**：判据一律用 `is` / `is not`，不用 `==`。
UNDEFINED = _Undefined()


def line_of_offset(content: str, offset: Any) -> int:
    """偏移量落在第几行（**1 起**）。

    数的是 `offset` **之前**的换行符个数再加一——所以 `offset` 正好指在换行符上时，
    算的是**它自己那一行**（不是下一行）。

    ⚠️ **`offset` 与 `content.length` 都按 UTF-16 码元数**（先把偏移夹到内容长度，
    再逐码元比对换行符）。同一段正文里 `"😀\\nb"` 的偏移 2 仍算第一行（emoji 占两个
    码元），按码点数会数到第二行。这一格**出网**：回执的 `startLine`、冲突提示的
    `nearest[].line`。

    非整数偏移按数值夹取：`min(1.5, n)` 之后 `i < 1.5` 会跑 `i = 0, 1` 两轮。
    """
    codes = char_codes(content)
    end = min(offset, len(codes))
    line = 1
    index = 0
    while index < end:
        if codes[index] == _LINE_FEED_CODE:
            line += 1
        index += 1
    return line


def occurrence_index_at(haystack: str, needle: str, before: Any) -> int:
    """`needle` 在 `before` **之前**出现过几次。

    空 needle 回 0——它没有"出现"可言。
    只统计**整个**落在 `before` 之前的那些出现（`idx >= before` 就停）。

    位置走 `index_of`（**码元**）：`"😀😀x".indexOf("x")` 是 `4` 不是 `2`，
    所以"`before=3` 之前出现过几次"这个问题的答案取决于按码元还是按码点计数。
    """
    if not needle:
        return 0
    count = 0
    cursor = 0
    while cursor < before:
        index = index_of(haystack, needle, cursor)
        if index < 0 or index >= before:
            break
        count += 1
        cursor = index + 1
    return count


def _js_array_at(positions: Sequence[int], index: Any) -> Any:
    """`positions[index]` 的 JS 取法：**取不到回 `UNDEFINED`**。

    Why 不能直接写 `positions[index]`：JS 的数组下标先把键 `ToString` 再查，
    于是这几格**全是取不到**（`undefined`），而 Python 各有各的绕法——

    | 表达式 | JS | Python（直接写会怎样） |
    |---|---|---|
    | `positions[-1]` | `positions["-1"]` ⇒ `undefined` | **绕回最后一个**（静默给错候选） |
    | `positions[true]` | `positions["true"]` ⇒ `undefined` | `positions[1]`（`True == 1`） |
    | `positions[1.5]` | `positions["1.5"]` ⇒ `undefined` | `TypeError` |
    | `positions["abc"]` | `positions["abc"]` ⇒ `undefined` | `TypeError` |

    越界那两格（负数、超长）本来就该回 `undefined`，与上面同一格；
    这一条函数是**公开的**，DTO 那层的 `@IsInt() @Min(0)` 挡不住外部调用者。
    """
    if isinstance(index, bool) or not isinstance(index, int):
        return UNDEFINED
    if 0 <= index < len(positions):
        return positions[index]
    return UNDEFINED


def select_occurrence(positions: Sequence[int], occurrence: Any = UNDEFINED) -> Any:
    """在候选位置里挑一个；挑不出来就回 `"ambiguous"` / `"not_found"`。

    判据四步：缺键时，候选多于一个回 `"ambiguous"`、否则回唯一候选；给了
    `occurrence` 时先按数组下标取，取得到就直接回；取不到且候选只有一个，仍回
    那一个；否则回 `"not_found"`。

    三处判据，每一处都有一格真实输入：

    1. **缺键那一支只挡 `undefined`**（对 `null` **为假**）。所以
       `occurrence: null` 走**下标那一支**——`positions[null]` 是 `positions["null"]`，
       取不到 ⇒ 落到宽松兜底 ⇒ **候选多处时回 `not_found`**。
       把"缺键"与"值为 `null`"当成同一件事（都按未给处理）就会在这一格回
       `ambiguous`，而 `reason` 决定 `attach_conflict_hints` 走哪一支
       （`ambiguous` 给"前 5 处出现"、`not_found` 给"去空白重找 / 头尾探针"），
       **出网的 `nearest` 形状都不同**。
    2. **越界兜底是这一族里最反直觉的一格**：`occurrence` 越界、但候选**只有一个**时，
       **仍然用那一个**。写成"越界就拒绝"会把一条本来能用的编辑判成失败。
       这么做的意图是：只有一个候选时，"第几个"这个问题没有歧义。
    3. **"取不到"与"没给"是两个出口**：取不到（越界 / `null` / 非整数）走兜底那两条，
       **不是**缺键那一支的"歧义"。
    """
    if occurrence is UNDEFINED:
        return REASON_AMBIGUOUS if len(positions) > 1 else positions[0]
    at = _js_array_at(positions, occurrence)
    if at is not UNDEFINED:
        return at
    if len(positions) == 1:
        return positions[0]
    return REASON_NOT_FOUND


def resolve_insertion_point(content: str, edit: Mapping[str, Any]) -> Any:
    """`exact` 为空时的定位：靠前后锚找**一个点**。

    回 `{**edit, "from": pos, "to": pos}`（空区间 = 插入），或那两个原因字符串。
    **`from` / `to` 是 UTF-16 码元偏移**（`indexOf` / `length` / `startsWith`
    都按码元计数），它们会进 `appliedEdits[].newStart/newEnd` → **出网**。

    两处判据：

    - **两个锚都没有 → `not_found`**（无处可插）；
    - 有 prefix 时取的是 `idx + len(prefix)`（紧跟前缀之后）；**只有 suffix 时取的是
      suffix 自己的起点**（紧跟后缀之前）。两个方向都能插，判据不同。
    """
    prefix = edit.get("prefix") if isinstance(edit.get("prefix"), str) else ""
    suffix = edit.get("suffix") if isinstance(edit.get("suffix"), str) else ""
    if not prefix and not suffix:
        return REASON_NOT_FOUND

    content_length = utf16_length(content)
    positions: list[int] = []
    if prefix:
        prefix_length = utf16_length(prefix)
        cursor = 0
        while cursor <= content_length:
            index = index_of(content, prefix, cursor)
            if index < 0:
                break
            position = index + prefix_length
            if not suffix or starts_with(content, suffix, position):
                positions.append(position)
            cursor = index + 1
    else:
        cursor = 0
        while cursor <= content_length:
            index = index_of(content, suffix, cursor)
            if index < 0:
                break
            positions.append(index)
            cursor = index + 1

    if not positions:
        return REASON_NOT_FOUND
    # 缺键回 `UNDEFINED`、`null` 回 `None`——两者在 `select_occurrence` 里走不同分支。
    position = select_occurrence(positions, edit.get("occurrence", UNDEFINED))
    if position in (REASON_NOT_FOUND, REASON_AMBIGUOUS):
        return position
    return {**edit, "from": position, "to": position}


def resolve_edit(content: str, edit: Mapping[str, Any]) -> Any:
    """把一条编辑的锚点解析成区间。

    回 `{**edit, "from": from, "to": from + len(exact)}`，或 `"not_found"` / `"ambiguous"`。
    **`from` / `to` 是 UTF-16 码元偏移**——这一路全是 JS 字符串方法
    （`indexOf` / `length` / `startsWith`），按码点数出来的偏移会小一半，
    而它进的是 `appliedEdits[].newStart/newEnd` 与 `reversePrefix/reverseSuffix`
    （**出网**，客户端拿后者反着找锚）。含 surrogate pair 的正文里，按码点与按码元
    会得出不同偏移。

    四处判据（每一处都有用例）：

    1. **`!edit.exact` 是 JS 真值**：`exact: ""` 与缺键**同一格** → 走插入点那一支。
       这不是"找不到"——它的用途是**插入式回溯**（原来那条编辑删掉了文字）。
    2. prefix 的匹配位置是 `index - len(prefix)`，**但先判 `index >= len(prefix)`**
       ——少这一句，JS 的 `startsWith(prefix, 负数)` 会退化成"从 0 比"，
       把文档开头当成了前缀。`starts_with` 按 JS 把负数夹回 0，所以这一句
       在两个语言里都是承重的。
    3. **两个早退**：没给 `occurrence` 时攒到第 2 个就停（够判歧义了）；
       给了时攒到 `occurrence + 1` 个就停（够判取得到/取不到了）。
    4. prefix/suffix 都是**真值判**：空串等于没给。
    """
    exact = edit.get("exact")
    if not isinstance(exact, str) or exact == "":
        return resolve_insertion_point(content, edit)

    prefix = edit.get("prefix") if isinstance(edit.get("prefix"), str) else ""
    suffix = edit.get("suffix") if isinstance(edit.get("suffix"), str) else ""
    # 缺键回 `UNDEFINED`（JS 的 `undefined`）、`null` 回 `None`——两句早退各认一种。
    occurrence = edit.get("occurrence", UNDEFINED)

    content_length = utf16_length(content)
    exact_length = utf16_length(exact)
    prefix_length = utf16_length(prefix)
    cursor = 0
    positions: list[int] = []
    while cursor <= content_length - exact_length:
        index = index_of(content, exact, cursor)
        if index < 0:
            break
        cursor = index + 1
        prefix_matches = not prefix or (
            index >= prefix_length
            and starts_with(content, prefix, index - prefix_length)
        )
        suffix_matches = not suffix or starts_with(content, suffix, index + exact_length)
        if not prefix_matches or not suffix_matches:
            continue
        positions.append(index)
        if occurrence is UNDEFINED and len(positions) > 1:
            break
        if occurrence is not UNDEFINED and len(positions) > _occurrence_plus_one(occurrence):
            break

    if not positions:
        return REASON_NOT_FOUND
    start = select_occurrence(positions, occurrence)
    if start in (REASON_NOT_FOUND, REASON_AMBIGUOUS):
        return start
    return {**edit, "from": start, "to": start + exact_length}


def _occurrence_plus_one(occurrence: Any) -> int:
    """`edit.occurrence + 1` 的取值规则。

    为什么要单独一条：`occurrence: null` 时下标按 **1** 处理（缺省取第一次出现），
    而这句判据在 `occurrence: null` 时**真的会执行**。直接写
    `occurrence + 1` 会在那一格当场抛（`None + 1` 是 TypeError）。

    非整数（字符串等）进不来——`@IsInt()` 挡在管道里；这里从宽取 1，
    与 `null` 同一判据（都是"取不到下标"那一类）。
    """
    if isinstance(occurrence, bool) or not isinstance(occurrence, int):
        return 1
    return occurrence + 1


def _target_index_or_zero(entry: Mapping[str, Any]) -> Any:
    """`entry.targetIndex ?? 0`：缺键或 `null` 都回 0。

    Why 不能写成 `entry.get("targetIndex", 0)`：**键在、值是 `null`** 时 `get` 回
    `None`，而 `??` 要把它也换成 0——`null` 是 DTO 放行（`@IsOptional()`）并原样
    传到服务层的合法值，不是"不可能出现的输入"。
    Why 也不用 `or`：`0 or 0` 与 `0 ?? 0` 在这条域里恰好同结果，但名字骗人，
    下一个读到的人会以为这里是真值判。
    """
    target_index = entry.get("targetIndex")
    return DEFAULT_TARGET_INDEX if target_index is None else target_index


def _edit_key(edit: Mapping[str, Any]) -> str:
    """重号判据的键：`<annotationId>:<targetIndex ?? 0>`。

    缺省值是 **0**（不是 undefined）——同一注释的两条 target（缺省那条与 `targetIndex: 0`
    那条）在这里是**同一个键**，会被判重号。
    """
    return f"{edit.get('annotationId')}:{_target_index_or_zero(edit)}"


def edit_result_row(edit: Mapping[str, Any], **extra: Any) -> dict[str, Any]:
    """一条 `results`：`{annotationId, targetIndex?, ...}`。

    `targetIndex` 是**条件键**——**只挡缺键**。显式 `null` 会**带着这个键**出网
    （值就是 `null`），与"没给"不是一回事（见 `UNDEFINED` 那张表）。
    """
    row: dict[str, Any] = {"annotationId": edit.get("annotationId")}
    target_index = edit.get("targetIndex", UNDEFINED)
    if target_index is not UNDEFINED:
        row["targetIndex"] = target_index
    row.update(extra)
    return row


def apply_anchored_document_text_edits(
    content: str, edits: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    """整批套用锚点编辑。

    回 `{ok, content, results}` 或 `{ok, content, results, applied}`。六段，顺序承重：

    1. **重号**：同键的**每一条**都记 `duplicate_id`；
    2. **逐条解析**：**都在原始内容上解析**——位置是绝对偏移，
       不是"改一条再算下一条"；
    3. **重叠**：按 `from` 再按 `to` 排序后单趟扫，相交的两条**都**记 `overlap`；
    4. **有冲突整批不落地**：`ok:false`，**形状只有三个键**
       （`{ok, content, results}`）——`applied` 那一个键**只在成功路径上存在**。
       失败时它不该出现；`service.py` 在 `not ok` 时也只读 `results`；
    5. **一次性拼接**：`delta` 累计长度差，算出**新内容偏移**里的 `newStart`；
    6. **回执**：`startLine`（1 起）+ 前后 32 字的反向锚 + 反向出现次数
       ——**这三样正是 revert 用来反着找的锚**。

    ⚠️ **这一族里的长度与偏移全按 UTF-16 码元**：`newStart` / `newEnd` / `delta` /
    `reversePrefix` / `reverseSuffix` 都出自 JS 的 `slice` / `length`。
    它们**出网**（`appliedEdits[]`）——含 emoji 的正文里，按码点算出来的窗口
    与按码元算的不是同一段文字。
    """
    duplicate_keys: set[str] = set()
    seen_keys: set[str] = set()
    for edit in edits:
        key = _edit_key(edit)
        if key in seen_keys:
            duplicate_keys.add(key)
        seen_keys.add(key)

    resolved: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []
    for edit in edits:
        if _edit_key(edit) in duplicate_keys:
            results.append(edit_result_row(edit, status="conflict", reason="duplicate_id"))
            continue
        match = resolve_edit(content, edit)
        if isinstance(match, str):
            results.append(edit_result_row(edit, status="conflict", reason=match))
            continue
        resolved.append(match)
        results.append(edit_result_row(edit, status="applied"))

    by_position = sorted(resolved, key=lambda item: (item["from"], item["to"]))
    if by_position:
        active = by_position[0]
        for current in by_position[1:]:
            if active["to"] > current["from"]:
                for edit in (active, current):
                    for result in results:
                        if (
                            result["annotationId"] == edit.get("annotationId")
                            and _target_index_or_zero(result)
                            == _target_index_or_zero(edit)
                        ):
                            result["status"] = "conflict"
                            result["reason"] = "overlap"
            # 只在区间更靠右时才推进游标——写成无条件推进会漏掉"第三条又压回第一条"的那种重叠。
            if current["to"] > active["to"]:
                active = current

    if any(result["status"] == "conflict" for result in results):
        # 失败回执**没有 `applied` 键**——只有 `{ok, content, results}`。
        return {"ok": False, "content": content, "results": results}

    parts: list[str] = []
    cursor = 0
    delta = 0
    applied: list[dict[str, Any]] = []
    for edit in by_position:
        replacement = edit.get("replacement")
        replacement = replacement if isinstance(replacement, str) else ""
        replacement_length = utf16_length(replacement)
        parts.append(slice_text(content, cursor, edit["from"]))
        parts.append(replacement)
        new_start = edit["from"] + delta
        receipt: dict[str, Any] = {
            "annotationId": edit.get("annotationId"),
            "originalText": slice_text(content, edit["from"], edit["to"]),
            "replacement": replacement,
            "newStart": new_start,
            "newEnd": new_start + replacement_length,
            "startLine": 0,
            "reversePrefix": "",
            "reverseSuffix": "",
        }
        # 与 `edit_result_row` 同一套判据：条件键只挡**缺键**，`null` 要带着走。
        target_index = edit.get("targetIndex", UNDEFINED)
        if target_index is not UNDEFINED:
            receipt["targetIndex"] = target_index
        applied.append(receipt)
        # `delta` 也是**码元**差：替换串长度减去被替换区间的长度。
        delta += replacement_length - (edit["to"] - edit["from"])
        cursor = edit["to"]
    parts.append(slice_text(content, cursor, None))
    next_content = "".join(parts)

    for receipt in applied:
        receipt["startLine"] = line_of_offset(next_content, receipt["newStart"])
        receipt["reversePrefix"] = slice_text(
            next_content,
            max(0, receipt["newStart"] - REVERSE_ANCHOR_WINDOW),
            receipt["newStart"],
        )
        receipt["reverseSuffix"] = slice_text(
            next_content,
            receipt["newEnd"],
            receipt["newEnd"] + REVERSE_ANCHOR_WINDOW,
        )
        if receipt["replacement"]:
            receipt["reverseOccurrence"] = occurrence_index_at(
                next_content, receipt["replacement"], receipt["newStart"]
            )
    return {"ok": True, "content": next_content, "results": results, "applied": applied}


# 提示的条数上限：歧义那一支最多列 5 个候选，
# 而最终交出去的 `nearest` 再截到 `HINT_MAX_CANDIDATES + 2`。
HINT_MAX_CANDIDATES = 3
HINT_MAX_AMBIGUOUS = 5

# 片段里单行的截断长度（240 码元），由 `cap_line` 使用。
GREP_LINE_CAP = 240
_ELLIPSIS = "…"


def cap_line(line: str) -> str:
    """单行超过 240 **码元**就截断并加省略号。

    Why 判 `>`：正好 240 码元**不截断**（与 `protocol.snippet` 同一条判据）。
    Why 是码元不是码点：`line.length` 与 `line.slice(0, GREP_LINE_CAP)` 都数 UTF-16
    码元——`"😀" × 130` 是 130 个码点、**260 个码元**，按码点判就一个字都不截。
    落点是冲突响应里的 `nearest[].snippet`（经 `hint_snippet` → `format_numbered_lines`）。
    """
    if utf16_length(line) > GREP_LINE_CAP:
        return f"{slice_text(line, 0, GREP_LINE_CAP)}{_ELLIPSIS}"
    return line


def format_numbered_lines(lines: Sequence[str], start_line: int) -> str:
    """带行号的片段：`<行号>: <内容>`，行号从 `start_line` 起。"""
    return "\n".join(
        f"{start_line + index}: {cap_line(line)}" for index, line in enumerate(lines)
    )


def hint_snippet(content: str, offset: Any) -> str:
    """命中位置附近的三行片段（**上一行、本行、下一行**）。

    `start = max(0, line - 2)`、`end = min(总行数, line + 1)`——`line` 是 1 起，
    所以这三个下标正好是"上一行 / 本行 / 下一行"；行号从 `start + 1` 编起。
    首行命中时 `start` 被夹到 0，窗口退化成两行（不越界）。

    `split("\\n")` 按 Python 的字符切就行：`"\\n"` 是 BMP 字符，**永远不会**是
    代理对的一半，所以"按码点切"与"按码元切"在这里同一结果。真正决定窗口是哪三行的是
    `line_of_offset` 那个**码元**口径——模块里三个调用点喂进去的都是**真命中位置**
    （码元），所以行号与片段本身始终一致。
    """
    lines = content.split("\n")
    line = line_of_offset(content, offset)
    start = max(0, line - 2)
    end = min(len(lines), line + 1)
    return format_numbered_lines(lines[start:end], start + 1)


def collect_occurrences(content: str, needle: str, maximum: int) -> list[int]:
    """`needle` 的前 `maximum` 处位置。

    到达上限即停——它服务的是"给几个候选"，不是"数全"。
    位置走 `index_of`（**码元**），返回值会经 `hint_snippet` 变成 `nearest[].snippet`
    里的内容窗口，所以口径错了窗口就是另一段文字。
    """
    found: list[int] = []
    cursor = 0
    while len(found) < maximum:
        index = index_of(content, needle, cursor)
        if index < 0:
            break
        found.append(index)
        cursor = index + 1
    return found


def _hint_key(entry: Mapping[str, Any]) -> tuple[Any, Any]:
    """找编辑/对结果用的键：`(annotationId, targetIndex ?? 0)`。

    `?? 0` 那条替换走 `_target_index_or_zero`——`null` 要换成 0，与缺键同一判据
    （这里与重号判据**共用同一个键的形状**，两处必须同源，否则提示对不上行）。
    """
    return (entry.get("annotationId"), _target_index_or_zero(entry))


def attach_conflict_hints(
    content: str,
    edits: Sequence[Mapping[str, Any]],
    results: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """给冲突行补"最近匹配"提示。

    用途：让 agent 只凭冲突回执就能修正锚点，不必重读整篇文档。

    五道闸，每道都决定"这一行加不加提示"：

    1. **非冲突行原样返回**（返回的是**同一个对象**，不是副本）；
    2. **只有 `not_found` / `ambiguous` 两种原因有提示**——`duplicate_id` 与 `overlap`
       没有"该指哪儿"可言；
    3. **空 `exact`（插入型）不加**；
    4. 找不到对应的那条编辑（键对不上）→ 不加；
    5. 攒不出任何候选 → **这个键根本不出现**（不是空数组）。

    三种候选策略：

    | 情形 | 给什么 | 每条带哪些键 |
    |---|---|---|
    | `ambiguous` | 前 5 处出现 | `line` / `occurrence`（**列表下标**）/ `sourceExact` / `snippet` |
    | `not_found` 且**去了首尾空白就不一样** | 用去了空白的串再找**一处** | 同上，但 `occurrence` 是**该处之前它出现过几次** |
    | `not_found` 且精确串**长于 24 字**且前两支都没结果 | 头 20 字、尾 20 字各找一处 | **只有 `line` / `snippet`**（形状不同，别统一） |

    ⚠️ **还有一支没实现（`not_found` 时走 markdown 归一化映射），
    本模块没有实现**——它依赖一整套字符级 markdown 归一化（把渲染后的锚点映射回
    源文，约 330 行）。
    **后果**：某些只在归一化之后才对得上的锚，冲突行回来时**没有 `nearest` 键**
    （而不是给一个错的）。这是"少给一个尽力而为的提示"，不是契约缺口——
    `nearest` 本来就可能缺席，这是已知限制。
    """
    hinted: list[dict[str, Any]] = []
    for result in results:
        if result.get("status") != "conflict" or result.get("reason") not in (
            REASON_NOT_FOUND,
            REASON_AMBIGUOUS,
        ):
            hinted.append(result)
            continue
        edit = next(
            (candidate for candidate in edits if _hint_key(candidate) == _hint_key(result)),
            None,
        )
        exact = edit.get("exact") if isinstance(edit, Mapping) else None
        if not isinstance(exact, str) or not exact:
            hinted.append(result)
            continue

        nearest: list[dict[str, Any]] = []
        if result.get("reason") == REASON_AMBIGUOUS:
            for index, offset in enumerate(
                collect_occurrences(content, exact, HINT_MAX_AMBIGUOUS)
            ):
                nearest.append(
                    {
                        "line": line_of_offset(content, offset),
                        "occurrence": index,
                        "sourceExact": exact,
                        "snippet": hint_snippet(content, offset),
                    }
                )
        else:
            # Why trim_text：判的是"去了首尾空白
            # 之后还一样吗"，所以这一格的分叉会**多给或少给一条提示**（`\ufeff` 打头时
            # `trim_text` 去得掉、`strip()` 去不掉）。只影响 hint 列表，不落盘。
            trimmed = trim_text(exact)
            if trimmed and trimmed != exact:
                for offset in collect_occurrences(content, trimmed, 1):
                    nearest.append(
                        {
                            "line": line_of_offset(content, offset),
                            "occurrence": occurrence_index_at(content, trimmed, offset),
                            "sourceExact": trimmed,
                            "snippet": hint_snippet(content, offset),
                        }
                    )
            # ⚠️ 这里还有一支 markdown 归一化没实现（见 docstring 末尾）。
            # 头尾探针：各只取**一处**（`collect_occurrences(..., 1)`），所以这一支最多两条候选
            # ——上限 `>= HINT_MAX_CANDIDATES` 的早退在这里**够不着**（2 < 3）。
            # 保持这个判据，不"修正"成多取几处。
            # 门槛与两个探针都数**码元**（`exact` 长度 > 24、取头 20 / 尾 20）
            # ——`"😀" × 13` 是 13 个码点、26 个码元，按码点判整支都不跑。
            if not nearest and utf16_length(exact) > _LONG_EXACT_THRESHOLD:
                for probe in (
                    slice_text(exact, 0, _PROBE_CHARS),
                    slice_text(exact, -_PROBE_CHARS),
                ):
                    trimmed_probe = trim_text(probe)  # 去首尾空白后为空则跳过
                    if not trimmed_probe:
                        continue
                    for offset in collect_occurrences(content, trimmed_probe, 1):
                        nearest.append(
                            {
                                "line": line_of_offset(content, offset),
                                "snippet": hint_snippet(content, offset),
                            }
                        )
                        if len(nearest) >= HINT_MAX_CANDIDATES:
                            break
                    if len(nearest) >= HINT_MAX_CANDIDATES:
                        break

        if nearest:
            hinted.append({**result, "nearest": nearest[: HINT_MAX_CANDIDATES + 2]})
        else:
            hinted.append(result)
    return hinted


# 头尾探针那一支的门槛与探针长度：`exact` 超过 24 码元才启用，头尾各取 20 码元。
# 三个数都是**码元**，所以探针走 `slice_text`（见 `text_units` 模块头）。
_LONG_EXACT_THRESHOLD = 24
_PROBE_CHARS = 20


def build_revert_anchor_ladder(edit: Mapping[str, Any]) -> list[dict[str, Any]]:
    """回溯的锚点阶梯：**由严到松**，第一个能用的即停。

    阶梯共四级：1 原样（整条编辑）；两个锚都存在时追加 2 只留前缀、3 只留后缀；
    `exact` 非空且至少有一个别的锚时再追加 4 纯基座（锚全丢，只留
    `annotationId` / `targetIndex?` / `exact` / `replacement`）。

    三处判据：

    - `hasPrefix = !!edit.prefix` —— **真值判**，空串等于没有；
    - 第 2、3 个变体**要求两个锚都存在**（只有一个时不生成）；
    - 第 4 个变体的前提是 `exact` 非空**且**至少有一个别的锚——一个锚都没有时
      "放宽"没有意义（原样就是基座）。**"有别的锚"里的 `occurrence` 只挡缺键**：
      显式 `null` 也算数，所以
      `occurrence: null` 且两个锚都是空串时**仍然生成**这一级。

    ⚠️ 第 4 级在**出网**上唯一可观察的地方是全梯失败时交出去的 `lastFailure`：
    多这一级，最后交出去的就是"基座"那一跳的
    `reason`（没有 occurrence → 候选多处时 `ambiguous`），少这一级则停在前一跳的
    `not_found`。它**不会**把 `conflict` 变成 `applied`——基座与原样那一跳只差
    `prefix: ""` / `suffix: ""` / `occurrence` 三格，前两格本来就为假，第三格取不到时
    两个变体都定位失败、取得到时两个变体都成功。

    这条阶梯的理由：回溯一条改动会**挪动它邻居的
    前缀/后缀快照**，所以逐级放宽；而每条编辑**独立**套用（`revert` 那边逐条调用），
    一条失败不影响别人。
    """
    base: dict[str, Any] = {"annotationId": edit.get("annotationId")}
    # 条件键那条只挡**缺键**——显式 `null` 要带进基座。
    target_index = edit.get("targetIndex", UNDEFINED)
    if target_index is not UNDEFINED:
        base["targetIndex"] = target_index
    base["exact"] = edit.get("exact")
    base["replacement"] = edit.get("replacement")

    prefix = edit.get("prefix")
    suffix = edit.get("suffix")
    has_prefix = bool(prefix)
    has_suffix = bool(suffix)

    variants: list[dict[str, Any]] = [dict(edit)]
    if has_prefix and has_suffix:
        variants.append({**base, "prefix": prefix})
        variants.append({**base, "suffix": suffix})
    # `occurrence` 那条——**只挡缺键**：显式 `null` 也算"有别的锚"（要生成
    # 这一级）。判据写成键在不在，正是因为 `null` 与缺键在这一格上答案相反。
    if edit.get("exact") and (
        has_prefix or has_suffix or edit.get("occurrence", UNDEFINED) is not UNDEFINED
    ):
        variants.append(base)
    return variants


__all__ = [
    "DEFAULT_TARGET_INDEX",
    "GREP_LINE_CAP",
    "HINT_MAX_AMBIGUOUS",
    "HINT_MAX_CANDIDATES",
    "REASON_AMBIGUOUS",
    "REASON_NOT_FOUND",
    "REVERSE_ANCHOR_WINDOW",
    "apply_anchored_document_text_edits",
    "attach_conflict_hints",
    "build_revert_anchor_ladder",
    "cap_line",
    "collect_occurrences",
    "edit_result_row",
    "format_numbered_lines",
    "hint_snippet",
    "line_of_offset",
    "occurrence_index_at",
    "resolve_edit",
    "resolve_insertion_point",
    "select_occurrence",
]
