"""`mcp_server.markdown_text` 的行为契约（纯函数，无 I/O）。

这里的每个用例都是一条行为判据：这些函数的输出是 agent 拿去当**锚点**的东西——
`line` / `occurrence` / `matchedText` 差一格，编辑就落到别处。
所以断言一律逐格钉死，不"大致相等"；
每个用例的 docstring 写明改坏哪一处会红。
"""

from __future__ import annotations

import pytest

from mcp_server.markdown_text import (
    GREP_LINE_CAP,
    OUTLINE_MAX_ENTRIES,
    OUTLINE_TEXT_CAP,
    READ_TEXT_DEFAULT_LIMIT,
    READ_TEXT_MAX_CHARS,
    READ_TEXT_MAX_LIMIT,
    WINDOW_LINE_CAP,
    build_markdown_normalize_map,
    build_markdown_outline,
    collapse_rendered_text,
    count_lines,
    grep_text_content,
    read_text_window,
    utf16_length,
)


# ── 行与长度 ────────────────────────────────────────────────────


def test_空串是零行_不是一行() -> None:
    """改坏它：`count_lines` 改成 `split` 之后取 `len` —— 空文档变 1 行，红。"""
    assert count_lines("") == 0
    assert count_lines("a") == 1
    assert count_lines("a\nb") == 2
    # ⚠️ 末尾换行**算新的一行**（JS 的 `lineOfOffset(content, content.length)` 数到
    # 最后一个 `\n`）：`"a\n"` 是 2 行不是 1 行。
    assert count_lines("a\n") == 2


def test_长度按UTF16码元数() -> None:
    """改坏它：改用 `len()` —— 含 emoji 的文档会跨过不同的内联阈值，红。"""
    assert utf16_length("abc") == 3
    assert utf16_length("中文") == 2
    assert utf16_length("😀") == 2  # BMP 之外：JS 里占两个码元
    assert utf16_length("a😀b") == 4


# ── 大纲 ────────────────────────────────────────────────────────


def test_大纲只收标题行且围栏内的井号不算() -> None:
    """改坏它：去掉 `in_fence` 那两句 —— 代码块里的 `# 注释` 会混进大纲，红。"""
    content = "# 一\n\n正文\n\n```\n# 这不是标题\n```\n\n## 二\n"
    assert build_markdown_outline(content) == [
        {"line": 1, "text": "# 一"},
        {"line": 9, "text": "## 二"},
    ]


def test_大纲有两条上限() -> None:
    """改坏它：去掉任何一条上限 —— 长标题/多标题的文档会撑爆出网体，红。"""
    long_title = "#" + " " + "字" * (OUTLINE_TEXT_CAP + 10)
    assert build_markdown_outline(long_title)[0]["text"].endswith("…")
    assert len(build_markdown_outline(long_title)[0]["text"]) == OUTLINE_TEXT_CAP + 1

    many = "\n".join(f"# 标题{i}" for i in range(OUTLINE_MAX_ENTRIES + 5))
    assert len(build_markdown_outline(many)) == OUTLINE_MAX_ENTRIES


# ── 读窗口 ──────────────────────────────────────────────────────


def test_读窗口按行编号并且默认窗口是一百二十行() -> None:
    """改坏它：编号从 0 起 / 默认窗口改成别的数 —— agent 拿到的行号对不上文档实际行，红。"""
    content = "\n".join(f"第{i}行" for i in range(1, 201))
    window = read_text_window(content)
    assert window.start_line == 1
    assert window.end_line == READ_TEXT_DEFAULT_LIMIT
    assert window.total_lines == 200
    assert window.truncated is False
    first_line = window.text.split("\n")[0]
    assert first_line == "1: 第1行"


def test_读窗口起点会被钳进文档范围() -> None:
    """改坏它：起点不钳 —— `offsetLine=99` 在 5 行文档上会回一条空窗口（应回最后几行），红。"""
    content = "a\nb\nc\nd\ne"
    window = read_text_window(content, 99, 3)
    assert window.start_line == 5
    assert window.end_line == 5
    assert window.text == "5: e"


def test_读窗口字符上限会截断并置标() -> None:
    """改坏它：只看行数不看字符数 —— 一屏 60 行满字会把 3 万字灌进出网体，红。

    ⚠️ 要触发这道闸得先绕过**另一道**：单行 500 字的截断（`cap_window_line`）——
    所以这里要**很多行**而不能只是少量超长行：后者总字符数到不了上限，
    闸根本碰不着，`truncated` 会一直是 False，断言红。
    """
    content = "\n".join("x" * WINDOW_LINE_CAP for _ in range(60))
    window = read_text_window(content, 1, 100)
    assert window.truncated is True
    assert window.end_line < 60
    # 每行约占 500 字 + 编号 + 省略号；到 24000 字符就停。
    assert len(window.text) <= READ_TEXT_MAX_CHARS


def test_读窗口的超长行按五百字截断() -> None:
    """改坏它：去掉 `cap_window_line` —— 单行超长时返回体尺寸失控，红。"""
    window = read_text_window("y" * (WINDOW_LINE_CAP + 20))
    body = window.text.split(": ", 1)[1]
    assert len(body) == WINDOW_LINE_CAP + 1
    assert body.endswith("…")


def test_读窗口行数上限封顶四百() -> None:
    """改坏它：上限放开到 400 以上 —— 一次调用能拉走任意长文档，红。"""
    content = "\n".join(f"l{i}" for i in range(1000))
    window = read_text_window(content, 1, 10_000)
    assert window.end_line == READ_TEXT_MAX_LIMIT


# ── grep：源码匹配 ──────────────────────────────────────────────


def test_grep基本匹配_行号_锚点_上下文() -> None:
    """改坏它：行号改 0 基 / `occurrence` 改 1 基 —— 回填给编辑的锚点会错一格，红。"""
    content = "alpha\nbeta needle\ngamma\ndelta"
    outcome = grep_text_content(content, "needle")
    assert outcome.total_matches == 1
    assert outcome.matched_via == "source"
    match = outcome.matches[0]
    assert match["line"] == 2
    assert match["matchedText"] == "needle"
    assert match["occurrence"] == 0
    # 上下文默认前后各 2 行，编号是**全文行号**。
    assert match["snippet"].split("\n")[0] == "1: alpha"
    assert "2: beta needle" in match["snippet"]


def test_grep的occurrence是零基且可用来消歧() -> None:
    """改坏它：`occurrence` 从 1 数 —— agent 拿它回填编辑会命中**第二个**同名锚点，红。"""
    content = "same\nother\nsame\n"
    outcome = grep_text_content(content, "same")
    assert [m["line"] for m in outcome.matches] == [1, 3]
    assert [m["occurrence"] for m in outcome.matches] == [0, 1]


def test_grep智能大小写_查询里有大写才区分() -> None:
    """改坏它：一律忽略大小写 —— 搜 `Foo` 会命中 `foo`，锚点定位到别处，红。"""
    content = "foo\nFoo\n"
    assert len(grep_text_content(content, "foo").matches) == 2
    uppercase = grep_text_content(content, "Foo")
    assert [m["line"] for m in uppercase.matches] == [2]


def test_grep字面模式不吃正则元字符() -> None:
    """改坏它：字面模式不转义 —— 搜 `a.b` 会把 `axb` 也搜出来，红。"""
    content = "axb\na.b\n"
    outcome = grep_text_content(content, "a.b")
    assert [m["line"] for m in outcome.matches] == [2]


def test_grep正则模式与非法模式() -> None:
    """改坏它：非法正则不报 `invalid_pattern` —— 工具会回一条空结果而不是"模式写错了"，红。"""
    content = "abc123\n"
    outcome = grep_text_content(content, r"\d+", regex=True)
    assert outcome.matches[0]["matchedText"] == "123"
    assert outcome.invalid_pattern is False

    # ⚠️ 正则模式下**匹配不到也不回落渲染匹配**——`regex=True` 时只走源码那一趟，不走渲染兜底。
    none = grep_text_content("abc", "zzz", regex=True)
    assert none.total_matches == 0
    assert none.matched_via == "source"

    broken = grep_text_content(content, "([", regex=True)
    assert broken.invalid_pattern is True
    assert broken.matches == []


def test_grep超出上限时置truncated() -> None:
    """改坏它：`truncated` 只在"正好等于上限"时为真 —— agent 不知道还有没看到的命中，红。"""
    content = "\n".join("hit" for _ in range(5))
    outcome = grep_text_content(content, "hit", max_matches=2)
    assert outcome.total_matches == 5
    assert len(outcome.matches) == 2
    assert outcome.truncated is True


def test_grep空查询回空() -> None:
    """改坏它：空查询走正则编译 —— `re.compile("")` 会命中每一行，红。"""
    outcome = grep_text_content("abc", "")
    assert outcome.total_matches == 0
    assert outcome.matches == []


def test_grep的snippet里的超长行按二百四十字截断() -> None:
    """改坏它：snippet 不吃行上限 —— 一行超长的文档回一条巨大上下文，红。"""
    content = "x" * (GREP_LINE_CAP + 50) + "\nneedle"
    outcome = grep_text_content(content, "needle")
    snippet_first = outcome.matches[0]["snippet"].split("\n")[0]
    assert len(snippet_first) == len("1: ") + GREP_LINE_CAP + 1
    assert snippet_first.endswith("…")


# ── grep：渲染兜底 ─────────────────────────────────────────────


def test_渲染兜底_加粗标记被吃掉时仍能按渲染文本搜到() -> None:
    """改坏它：去掉渲染兜底 —— 用户在编辑器里看到的文字搜会"搜不到"，按可见文字搜索的承诺落空。

    最典型的例子：文档写作 `**班长**（瞌眼）`，
    编辑器渲染成 `班长（瞌眼）`，用户搜的是后者。
    """
    content = "**班长**（瞌眼）\n下一行"
    outcome = grep_text_content(content, "班长（瞌眼）")
    assert outcome.matched_via == "rendered"
    assert outcome.total_matches == 1
    match = outcome.matches[0]
    assert match["line"] == 1
    # `matchedText` 是 **Markdown 文本里的子串**（含那对 `**`）——它才是能直接当锚点用的东西。
    assert match["matchedText"] == "班长**（瞌眼）"
    assert match["occurrence"] == 0


def test_渲染兜底_第二趟去标记后才命中() -> None:
    """改坏它：只留"归一文本里直找"那一趟 —— 落单的 `*`（不成对、不被剥）挡住的查询搜不到，红。"""
    content = "a *b c"
    outcome = grep_text_content(content, "a b c")
    assert outcome.matched_via == "rendered"
    assert outcome.matches[0]["matchedText"] == "a *b c"


def test_渲染兜底_全都不命中仍报source() -> None:
    """改坏它：没命中时把 `matchedVia` 写成 `rendered` —— 客户端会以为"搜过渲染文本了"，红。"""
    outcome = grep_text_content("**甲**\n", "完全不存在的词")
    assert outcome.total_matches == 0
    assert outcome.matches == []
    assert outcome.matched_via == "source"


def test_渲染兜底_行号按命中起点那条算() -> None:
    """改坏它：行号按"归一文本的行号"算 —— 归一之后行结构没了，行号会全错，红。

    ⚠️ 查询必须**跨过**一个被剥掉的标记（这里 `第三` 与 `行` 之间夹着 `**`），
    否则源码那一趟就直中了、根本走不到兜底，断言
    `matched_via == "rendered"` 会红。
    """
    content = "第一行\n第二行\n**第三**行\n第四行"
    outcome = grep_text_content(content, "第三行")
    assert outcome.matched_via == "rendered"
    assert outcome.matches[0]["line"] == 3
    assert outcome.matches[0]["matchedText"] == "第三**行"


# ── 归一映射本身（也直接测，防"兜底碰巧过了"）───────────────────


def test_归一映射把标记剥成渲染文本() -> None:
    """改坏它：`_push_inline` 不再剥成对标记 —— 归一文本里会留着 `**`，兜底那一族全红。"""
    mapping = build_markdown_normalize_map("**粗** 与 `码`\n")
    assert mapping.normalized == "粗 与 码"
    assert len(mapping.norm_to_raw) == len(mapping.normalized)


def test_归一映射把图片塌成空格_链接只留文字() -> None:
    """改坏它：图片/链接那两支不塌 —— 渲染文本里会混进 URL，按可见文字搜不到，红。"""
    assert build_markdown_normalize_map("[文字](http://x)").normalized == "文字"
    # 图片整个塌成一个**空格**——而末尾那个合成空格会被收尾弹掉，
    # 所以"只有一张图"的行归一之后是空串。
    assert build_markdown_normalize_map("![图](a.png)").normalized == ""
    assert build_markdown_normalize_map("前 ![图](a.png) 后").normalized == "前 后"


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("# 标题", "标题"),
        ("> 引用", "引用"),
        ("- 项", "项"),
        ("1. 项", "项"),
        ("- [x] 项", "项"),
    ],
)
def test_归一映射剥块级前缀(content: str, expected: str) -> None:
    """改坏它：不剥块级前缀 —— 渲染文本里会留着 `# ` / `- `，按可见文字搜不到，红。"""
    assert build_markdown_normalize_map(content).normalized == expected


def test_归一映射把空白串塌成一个空格() -> None:
    """改坏它：空白折叠那两句删掉 —— 归一文本里空格数不确定，查询永远对不上，红。"""
    assert collapse_rendered_text("a   b\n\tc") == "a b c"
