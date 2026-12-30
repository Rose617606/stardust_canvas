"""锚点编辑算法：解析、套用、回溯阶梯。

`revert-edits` 与 `apply-edits` **共用这一套算法**；revert 是更简单的调用方，
两条入口的行为由同一份算法决定。

**这一族里有五格是"看着像、其实各是一条判据"**，每格都有用例：

| 格 | 判据 | 处理不当的后果 |
|---|---|---|
| `!edit.exact` | **JS 真值**：`exact: ""` 与缺键同样处理 → 走**插入点**那一支 | 空串被当成"找不到"，删改的回溯直接失败 |
| `index >= prefix.length` | prefix 的位置是 `index - prefix.length`，**先判够不够长** | JS 的 `startsWith(x, 负数)` 会从 0 比，文档开头被当成了前缀 |
| `positions[occurrence]` 越界 | **只有一处候选时仍然用它** | 一条本来能用的编辑被判成 `not_found` |
| `targetIndex ?? 0` | 重号键里的缺省值是 **0**，不是 undefined | 同一注释的不同 target 各自成键，重号检测失效 |
| `current.to > active.to` | 重叠扫描只在区间更靠右时才推进游标 | 三个互相重叠的区间里会漏报 |

编辑对象**保持线上形状（驼峰）**：`annotationId` / `targetIndex` / `exact` / `prefix` /
`suffix` / `occurrence` / `replacement`——它们是**原样回给客户端的**（`results` 与
`applied` 里都带着），私下换成蛇形会在出网前又得换回来（与资产行、节点 data 的处理方式一致）。
"""

import pytest

from canvas.document_edit import (
    HINT_MAX_CANDIDATES,
    HINT_MAX_AMBIGUOUS,
    apply_anchored_document_text_edits,
    attach_conflict_hints,
    build_revert_anchor_ladder,
    cap_line,
    edit_result_row,
    line_of_offset,
    occurrence_index_at,
    resolve_edit,
    select_occurrence,
)


def _edit(**overrides: object) -> dict:
    edit: dict = {"annotationId": "a1", "exact": "目标", "replacement": "替换"}
    edit.update(overrides)
    return edit


# ── 解析：resolveEdit ──────────────────────────────────────────


def test_唯一一处匹配给出区间():
    resolved = resolve_edit("前面目标后面", _edit())
    assert resolved["from"] == 2
    assert resolved["to"] == 4


def test_找不到就是_not_found():
    assert resolve_edit("没有这一段", _edit()) == "not_found"


def test_多处匹配且没给出现次数就是歧义():
    # `positions.length > 1 ? "ambiguous" : positions[0]`
    assert resolve_edit("目标 目标", _edit()) == "ambiguous"


def test_给了出现次数就取第几个():
    # `occurrence` 是 **0 起**的。`"目标 目标"` 里第二处从下标 3 开始。
    second = resolve_edit("目标 目标", _edit(occurrence=1))
    assert second["from"] == 3


def test_出现次数越界但只有一处候选时仍然用它():
    """`selectOccurrence` 的宽松兜底：先取 `positions[occurrence]`，取到就用；
    取不到时，只有一处候选就用那一处，否则 `not_found`。

    `occurrence: 5` 而全文只匹配到一处 → **还是那一处**。
    """
    resolved = resolve_edit("只有一处目标", _edit(occurrence=5))
    assert resolved["from"] == 4


def test_出现次数越界且有多处就是_not_found():
    assert resolve_edit("目标 目标", _edit(occurrence=5)) == "not_found"


# ── `occurrence`：**缺键（undefined）与值为 null 是两回事** ─────────
#
# `selectOccurrence` 的第一行是 `if (occurrence === void 0)`——**严格判 undefined**。
# JSON 里的 `null` 走**第二行**：`positions[null]` 是 `positions["null"]`
# （JS 的数组下标先 `ToString`）⇒ 取不到 ⇒ 落到那句宽松兜底。
#
# 两种输入的答案因此不同：
#
# | 输入 | 候选多处 | 候选一处 |
# |---|---|---|
# | 没给 `occurrence`（undefined） | `ambiguous` | `positions[0]` |
# | `occurrence: null` | **`not_found`** | `positions[0]` |
#
# `reason` 决定 `attachConflictHints` 走哪一支（`ambiguous` 给"前 5 处出现"、
# `not_found` 给"去空白重找 / 头尾探针"），所以**出网的 `nearest` 形状不同**。


def test_出现次数显式_null_且有多处候选是_not_found():
    """★ `positions[null]` 取不到 → 宽松兜底；候选多于一个就是 `not_found`。

    前端判据：`[1,2,3][null]` → `undefined`（数组下标先 `ToString` 成 `"null"`）。
    """
    assert select_occurrence([1, 2, 3], None) == "not_found"


def test_出现次数显式_null_但只有一处候选仍然用它():
    """同一条规则的另一半：**候选只有一个时"第几个"没有歧义**，仍然用它。"""
    assert select_occurrence([7], None) == 7


def test_出现次数没给时才是歧义():
    """缺键 = JS 的 `undefined`——这一格才走第一行。"""
    assert select_occurrence([1, 2, 3]) == "ambiguous"
    assert select_occurrence([7]) == 7


def test_出现次数取不到下标的一律走宽松兜底():
    """越界 / 负数 / 非整数 / 布尔在 JS 里**都是取不到**（`positions[-1]` 是
    `positions["-1"]` ⇒ `undefined`，`positions[true]` 是 `positions["true"]`）。

    Why 这一条要有：Python 的负数下标**会绕回尾部**（`positions[-1]` 拿到最后一个），
    照 `positions[occurrence]` 直接写就会把"越界"读成"最后一个候选"。
    """
    assert select_occurrence([1, 2, 3], -1) == "not_found"
    assert select_occurrence([1, 2, 3], 5) == "not_found"
    assert select_occurrence([1, 2, 3], 1.5) == "not_found"
    assert select_occurrence([1, 2, 3], True) == "not_found"
    # 宽松兜底那一半照旧：候选只有一个时仍然用它
    assert select_occurrence([7], -1) == 7
    assert select_occurrence([7], "abc") == 7


def test_走解析这一层时_null_与缺键也分开():
    """端到端：同一条输入只差 `occurrence` 那一格，答案一个是 `not_found`、一个是 `ambiguous`。"""
    assert resolve_edit("目标 目标", _edit(occurrence=None)) == "not_found"
    assert resolve_edit("目标 目标", _edit()) == "ambiguous"


def test_回执行里的_targetIndex_条件键也认_null():
    """`...edit.targetIndex !== void 0 ? {targetIndex} : {}`。

    **显式 `null` 会出现在出网体里**（`targetIndex: null`），缺键才整个键不出现——
    与 `occurrence` 同一判据（`null` 能穿到服务层：`@IsOptional()` 跳过校验、
    `@Type(() => Number)` 对 `null` 原样返回，见 class-transformer 的
    `if (value === null || value === undefined) return value`）。
    """
    assert "targetIndex" not in edit_result_row(_edit(), status="applied")
    assert edit_result_row(_edit(targetIndex=0), status="applied")["targetIndex"] == 0
    explicit_null = edit_result_row(_edit(targetIndex=None), status="applied")
    assert "targetIndex" in explicit_null
    assert explicit_null["targetIndex"] is None


def test_前缀约束把不匹配的候选挡掉():
    plain = "A目标 B目标"
    assert resolve_edit(plain, _edit()) == "ambiguous"
    resolved = resolve_edit(plain, _edit(prefix="B"))
    assert resolved["from"] == 5


def test_后缀约束把不匹配的候选挡掉():
    resolved = resolve_edit("甲目标1 乙目标2", _edit(suffix="2"))
    assert resolved["from"] == 6


def test_前缀正好贴在文档开头也算匹配():
    """`index >= prefix.length` 这一格——边界要能过，且不能靠
    JS 的 `startsWith(x, 负数)` 兜底。"""
    resolved = resolve_edit("前缀目标", _edit(prefix="前缀"))
    assert resolved["from"] == 2


def test_前缀比文档还长时不匹配():
    assert resolve_edit("目标", _edit(prefix="很长的前缀")) == "not_found"


def test_空前缀等于没给():
    # `!edit.prefix` 是真值判：空串与缺键同样处理。
    assert resolve_edit("目标", _edit(prefix=""))["from"] == 0


def test_精确串为空串时走插入点那一支():
    # `if (!edit.exact) return resolveInsertionPoint(content, edit);`
    # ——空串**不是**"找不到"，是"纯插入"。
    resolved = resolve_edit("甲乙", _edit(exact="", prefix="甲", replacement="X"))
    assert resolved["from"] == resolved["to"] == 1


def test_插入点可以用后缀定位():
    # 只有后缀时取的是**后缀的起点**。
    resolved = resolve_edit("甲乙", _edit(exact="", prefix="", suffix="乙"))
    assert resolved["from"] == resolved["to"] == 1


def test_插入点两个锚都没有就是_not_found():
    assert resolve_edit("甲乙", _edit(exact="", prefix="", suffix="")) == "not_found"


def test_插入点也会判歧义():
    assert resolve_edit("甲甲", _edit(exact="", suffix="甲")) == "ambiguous"


# ── 套用：applyAnchoredDocumentTextEdits ────────────────────────


def test_单条替换():
    outcome = apply_anchored_document_text_edits("前面目标后面", [_edit()])
    assert outcome["ok"] is True
    assert outcome["content"] == "前面替换后面"
    assert outcome["results"][0]["status"] == "applied"


def test_多条替换的位移算得对():
    # 第二条的 newStart 要在**新内容**的坐标里。
    edits = [
        _edit(annotationId="a", exact="甲", replacement="甲甲"),
        _edit(annotationId="b", exact="乙", replacement="乙"),
    ]
    outcome = apply_anchored_document_text_edits("甲乙", edits)
    assert outcome["content"] == "甲甲乙"
    # 第二条在新内容里的起点是 2（不是 1）：第一条把 1 个字符换成了 2 个。
    assert [item["newStart"] for item in outcome["applied"]] == [0, 2]


def test_替换成空串就是删除():
    outcome = apply_anchored_document_text_edits("前中后", [_edit(exact="中", replacement="")])
    assert outcome["content"] == "前后"


def test_重号的两条都判冲突():
    # 键是 `annotationId:targetIndex ?? 0`——两条同键的**都会**被标冲突。
    edits = [_edit(exact="甲"), _edit(exact="乙")]
    outcome = apply_anchored_document_text_edits("甲乙", edits)
    assert outcome["ok"] is False
    assert [item["reason"] for item in outcome["results"]] == ["duplicate_id", "duplicate_id"]


def test_重号判据里_targetIndex_缺省当零():
    # `a` 与 `a:0` 撞键；`a` 与 `a:1` 不撞。
    same = apply_anchored_document_text_edits(
        "甲乙", [_edit(exact="甲"), _edit(exact="乙", targetIndex=0)]
    )
    assert same["ok"] is False
    different = apply_anchored_document_text_edits(
        "甲乙", [_edit(exact="甲"), _edit(exact="乙", targetIndex=1)]
    )
    assert different["ok"] is True


def test_同一条注释的不同_target_不算重号():
    edits = [
        _edit(annotationId="a", targetIndex=0, exact="甲", replacement="X"),
        _edit(annotationId="a", targetIndex=1, exact="乙", replacement="Y"),
    ]
    assert apply_anchored_document_text_edits("甲乙", edits)["ok"] is True


def test_重叠的两条都判冲突():
    edits = [
        _edit(annotationId="a", exact="甲乙", replacement="X"),
        _edit(annotationId="b", exact="乙丙", replacement="Y"),
    ]
    outcome = apply_anchored_document_text_edits("甲乙丙", edits)
    assert outcome["ok"] is False
    assert [item["reason"] for item in outcome["results"]] == ["overlap", "overlap"]


def test_首尾相接不算重叠():
    # `active.to > current.from` 是**严格大于**：`[0,2)` 与 `[2,4)` 相接但不重叠。
    edits = [
        _edit(annotationId="a", exact="甲乙", replacement="X"),
        _edit(annotationId="b", exact="丙丁", replacement="Y"),
    ]
    assert apply_anchored_document_text_edits("甲乙丙丁", edits)["ok"] is True


def test_三条重叠时游标推进的判据():
    """`if (current.to > active.to) active = current`——

    无条件推进会漏掉第三段与第一段的重叠。
    `[0,4)` / `[2,3)` / `[3,5)`：第三条与第一条重叠（4 > 3），必须报出来。
    """
    edits = [
        _edit(annotationId="a", exact="0123", replacement="X"),
        _edit(annotationId="b", exact="23", replacement="Y"),
        _edit(annotationId="c", exact="345", replacement="Z"),
    ]
    outcome = apply_anchored_document_text_edits("012345", edits)
    assert outcome["ok"] is False
    assert outcome["results"][0]["reason"] == "overlap"
    assert outcome["results"][2]["reason"] == "overlap"


def test_有冲突时整批不落地():
    edits = [
        _edit(annotationId="a", exact="甲", replacement="X"),
        _edit(annotationId="b", exact="找不到的串", replacement="Y"),
    ]
    outcome = apply_anchored_document_text_edits("甲乙", edits)
    assert outcome["ok"] is False
    assert outcome["content"] == "甲乙"  # 原样
    # 失败分支只回 `{ ok: false, content, results }`——**没有 `applied` 键**，
    # 该键只在成功路径上存在。若按"空列表"断言，等于把失败分支
    # 描述成"套用了零条"，与真实形状不符。
    # 所以这里断言的是"键不在"。
    assert "applied" not in outcome


def test_回执字段齐备():
    outcome = apply_anchored_document_text_edits("0123456789", [_edit(exact="456", replacement="XY")])
    receipt = outcome["applied"][0]
    assert receipt["annotationId"] == "a1"
    assert receipt["originalText"] == "456"
    assert receipt["replacement"] == "XY"
    assert receipt["newStart"] == 4
    assert receipt["newEnd"] == 6
    assert receipt["startLine"] == 1
    assert receipt["reversePrefix"] == "0123"
    assert receipt["reverseSuffix"] == "789"


def test_回执里的反查出现次数():
    # `occurrenceIndexAt(nextContent, replacement, newStart)`
    outcome = apply_anchored_document_text_edits("X X 目标", [_edit(exact="目标", replacement="X")])
    receipt = outcome["applied"][0]
    assert receipt["reverseOccurrence"] == 2  # 新内容 "X X X" 里，位置 4 之前已有两个 X


def test_回执里的起始行是一起的():
    outcome = apply_anchored_document_text_edits("一\n二\n目标", [_edit()])
    assert outcome["applied"][0]["startLine"] == 3


# ── 行号与出现次数的小工具 ───────────────────────────────────────


def test_行号从一起算():
    assert line_of_offset("abc", 0) == 1
    assert line_of_offset("a\nbc", 0) == 1
    assert line_of_offset("a\nbc", 2) == 2
    assert line_of_offset("a\nb\nc", 4) == 3


def test_出现次数数的是该位置之前的():
    assert occurrence_index_at("X X X", "X", 4) == 2
    assert occurrence_index_at("X X X", "X", 0) == 0
    assert occurrence_index_at("abc", "", 3) == 0


# ── 回溯阶梯：buildRevertAnchorLadder ───────────────────────────


def test_阶梯的第一个变体是原样():
    edit = _edit(prefix="前", suffix="后", occurrence=1)
    assert build_revert_anchor_ladder(edit)[0] == edit


def test_前缀后缀都有时给出四个变体():
    edit = _edit(prefix="前", suffix="后")
    ladder = build_revert_anchor_ladder(edit)
    assert len(ladder) == 4
    assert ladder[1]["prefix"] == "前" and "suffix" not in ladder[1]
    assert ladder[2]["suffix"] == "后" and "prefix" not in ladder[2]
    assert "prefix" not in ladder[3] and "suffix" not in ladder[3]


def test_只有前缀时两个变体():
    ladder = build_revert_anchor_ladder(_edit(prefix="前"))
    assert len(ladder) == 2
    assert "prefix" not in ladder[1]


def test_只有出现次数时也补一个纯基座():
    # `edit.exact && (hasPrefix || hasSuffix || edit.occurrence !== void 0)`
    ladder = build_revert_anchor_ladder(_edit(occurrence=3))
    assert len(ladder) == 2
    assert "occurrence" not in ladder[1]


def test_什么锚都没有时只有原样一个():
    assert len(build_revert_anchor_ladder(_edit())) == 1


def test_出现次数显式_null_也算有别的锚_所以要补纯基座():
    """★ 第 4 级的前提是 `edit.exact && (hasPrefix || hasSuffix || edit.occurrence !== void 0)`
    ——`occurrence: null` 时 `null !== undefined` 为**真**，**要**生成。

    两个锚都是空串（真值判为假），所以第 2、3 级都不生成；能分开这一格的只有第 4 级：
    缺 `occurrence` 时 1 个变体、`occurrence: null` 时 **2 个**。
    """
    bare = {"annotationId": "a1", "exact": "目标", "replacement": "", "prefix": "", "suffix": ""}

    assert len(build_revert_anchor_ladder(dict(bare))) == 1
    assert len(build_revert_anchor_ladder(dict(bare, occurrence=None))) == 2
    # 第 4 级是**纯基座**：锚与 occurrence 全丢，只留那四个键。
    assert set(build_revert_anchor_ladder(dict(bare, occurrence=None))[1]) == {
        "annotationId",
        "exact",
        "replacement",
    }


def test_基座只留四个键():
    # `base` = `{annotationId, targetIndex?, exact, replacement}`——别的键一律不带。
    ladder = build_revert_anchor_ladder(_edit(prefix="前", suffix="后", targetIndex=2))
    assert set(ladder[3]) == {"annotationId", "targetIndex", "exact", "replacement"}


# ── 冲突提示：attachConflictHints ───────────────────────────────


def test_提示只加在冲突行上():
    results = [{"annotationId": "a1", "status": "applied"}]
    assert attach_conflict_hints("正文", [_edit()], results) == results


def test_提示只认_not_found_与_ambiguous_两种原因():
    # `duplicate_id` / `overlap` 那两种**没有可指的位置**，所以不加提示。
    for reason in ("duplicate_id", "overlap"):
        results = [{"annotationId": "a1", "status": "conflict", "reason": reason}]
        assert attach_conflict_hints("目标", [_edit()], results) == results


def test_插入型编辑不加提示():
    # `if (!edit?.exact) return result`——空 exact 是插入型，没有"匹配位置"可指。
    results = [{"annotationId": "a1", "status": "conflict", "reason": "not_found"}]
    assert attach_conflict_hints("正文", [_edit(exact="")], results) == results


def test_歧义时列出各候选位置():
    content = "目标 甲\n目标 乙"
    results = [{"annotationId": "a1", "status": "conflict", "reason": "ambiguous"}]
    hinted = attach_conflict_hints(content, [_edit()], results)[0]
    assert [item["line"] for item in hinted["nearest"]] == [1, 2]
    assert [item["occurrence"] for item in hinted["nearest"]] == [0, 1]
    assert hinted["nearest"][0]["sourceExact"] == "目标"


def test_歧义候选最多五个():
    content = "\n".join("目标" for _ in range(HINT_MAX_AMBIGUOUS + 3))
    results = [{"annotationId": "a1", "status": "conflict", "reason": "ambiguous"}]
    hinted = attach_conflict_hints(content, [_edit()], results)[0]
    assert len(hinted["nearest"]) == HINT_MAX_AMBIGUOUS


def test_片段带行号且窗口是上下各一行():
    # `hintSnippet`：从 `max(0, 行号-2)` 开始取三行，行号从"上一行"编起。
    content = "一\n二\n目标\n四\n五"
    results = [{"annotationId": "a1", "status": "conflict", "reason": "ambiguous"}]
    hint = attach_conflict_hints(content, [_edit()], results)[0]["nearest"][0]
    assert hint["snippet"] == "2: 二\n3: 目标\n4: 四"


def test_首行命中时窗口不越界():
    content = "目标\n二"
    results = [{"annotationId": "a1", "status": "conflict", "reason": "ambiguous"}]
    hint = attach_conflict_hints(content, [_edit()], results)[0]["nearest"][0]
    assert hint["snippet"] == "1: 目标\n2: 二"


def test_找不到时用去了首尾空白的探针():
    """`const trimmed = edit.exact.trim(); if (trimmed && trimmed !== edit.exact)`

    ——精确串带着空白对不上，就用去掉空白的版本再找一次。**这是最常见的"锚脏了"场景。**
    """
    content = "前\n目标\n后"
    results = [{"annotationId": "a1", "status": "conflict", "reason": "not_found"}]
    hinted = attach_conflict_hints(content, [_edit(exact="  目标  ")], results)[0]
    assert len(hinted["nearest"]) == 1
    assert hinted["nearest"][0]["sourceExact"] == "目标"
    assert hinted["nearest"][0]["line"] == 2


def test_长串找不到时用头尾各二十字探针():
    """`if (nearest.length === 0 && edit.exact.length > 24)`

    ⚠️ 这一支给出的提示**只有 line 与 snippet**（没有 occurrence / sourceExact）
    ——形状与前面几支不同，别统一。
    """
    long_exact = "开" * 20 + "中间这段完全不一样" + "尾" * 20
    content = "起\n" + "开" * 20 + "别的\n" + "尾" * 20 + "最后"
    results = [{"annotationId": "a1", "status": "conflict", "reason": "not_found"}]
    hinted = attach_conflict_hints(content, [_edit(exact=long_exact)], results)[0]
    # 头、尾各探一处（`collectOccurrences(content, probe, 1)`）——所以这一支**最多两条**，
    # 上限判断 `if (nearest.length >= HINT_MAX_CANDIDATES) break;` 在这里**够不着**
    # （2 永远到不了 3）。这属于既有行为，不"修正"。
    assert len(hinted["nearest"]) == 2
    assert set(hinted["nearest"][0]) == {"line", "snippet"}


def test_一个候选都没有时不加_nearest_键():
    results = [{"annotationId": "a1", "status": "conflict", "reason": "not_found"}]
    assert attach_conflict_hints("完全无关的内容", [_edit(exact="找不到")], results) == results


def test_头尾探针的门槛数的是码元():
    """★ `edit.exact.length > 24` 数的是 **UTF-16 码元**。

    `"😀" × 13` 是 13 个**码点**、**26 个码元**——按码点判"不超 24"就整支都不跑，
    按码元判才进得来。头探针是 `exact.slice(0, 20)` = 前 20 个码元 = 10 个整 emoji。
    """
    edit = _edit(exact="😀" * 13, replacement="改")
    content = "起\n" + "😀" * 10 + "别的"
    results = [{"annotationId": "a1", "status": "conflict", "reason": "not_found"}]

    hinted = attach_conflict_hints(content, [edit], results)[0]

    assert "nearest" in hinted
    assert set(hinted["nearest"][0]) == {"line", "snippet"}


def test_头尾探针_正好_24_个码元不触发():
    """边界另一半：`"😀" × 12` 是 24 个码元——判据是 `>`，**不进**这一支。"""
    edit = _edit(exact="😀" * 12, replacement="改")
    content = "起\n" + "😀" * 10 + "别的"
    results = [{"annotationId": "a1", "status": "conflict", "reason": "not_found"}]

    assert "nearest" not in attach_conflict_hints(content, [edit], results)[0]


# ── 片段截断：capLine ──────────────────────────────────────────


def test_单行截断数的是码元不是码点():
    """★ `line.length > 240 ? line.slice(0, 240) + "…" : line`——两处都是**码元**。

    `"😀" × 130` 是 130 个码点、**260 个码元**：按码点判"不超 240"就一个字都不截。
    JS 截到前 240 个码元 = 120 个 emoji。
    """
    line = "😀" * 130
    result = cap_line(line)

    assert result == "😀" * 120 + "…"
    assert len(result.encode("utf-16-le")) // 2 == 241


def test_单行正好到码元上限时不截():
    line = "😀" * 120  # 240 个码元
    assert cap_line(line) == line


def test_单行码元超一位就截():
    assert cap_line("😀" * 120 + "a") == "😀" * 120 + "…"


def test_提示按_annotationId_与_targetIndex_找回那条编辑():
    # 找的是 `annotationId:targetIndex ?? 0` 那条（与重号判据同一个键）。
    edits = [
        _edit(annotationId="a1", targetIndex=0, exact="甲"),
        _edit(annotationId="a1", targetIndex=1, exact="目标"),
    ]
    results = [{"annotationId": "a1", "targetIndex": 1, "status": "conflict", "reason": "ambiguous"}]
    hinted = attach_conflict_hints("目标 目标", edits, results)[0]
    assert hinted["nearest"][0]["sourceExact"] == "目标"


def test_阶梯确实能救回相邻改动挪过的锚():
    """相邻改动各自挪动锚点：撤回其中一段会移动其余段的 prefix/suffix 快照，
    所以逐级放宽。"""
    content = "标题\n正文一\n正文二"
    edit = _edit(exact="正文一", prefix="标题\n", replacement="")
    # 原样那一条够用；放宽到只留 exact 也够用。这里验"原样失败时下一级能成"：
    broken = dict(edit, prefix="不存在的锚\n")
    assert resolve_edit(content, broken) == "not_found"
    ladder = build_revert_anchor_ladder(broken)
    assert any(resolve_edit(content, variant) != "not_found" for variant in ladder)
