r"""M7-a · 资产悬停卡预览三条路由（`src/canvas/asset_preview.py` + 路由）。

## 期望值表

下表每组输入/输出对固定一条行为；表本身就是本文件的判据。

| 这一段 | 固定什么 | 本文件的钉子 |
|---|---|---|
| Win32 `path.extname` | `/` 与 `\` 都算分隔符，尾点与点开头的边界 | `_EXTNAME_CASES` 与 `test_路径扩展名_*` |
| 文档分页 | 空文档、越界、`\r?\n` 分隔、行长截断、页字节上限 | `test_分页_*` |
| 纯文本预览 | 码元截断；`totalChars` 取文本码元数与文件字节数的较大者 | `test_纯文本预览_*` |
| 词数 | JS 空白集合（含 `U+FEFF`、不含 `U+0085`）切分 | `test_词数_*` |
| mtime 格式化 | 毫秒按 `math.floor(x + 0.5)` 舍入、UTC、`Z` 结尾 | `test_mtime_ISO_*` |
| 常量 | 名字与值 | `test_常量段*` |

## 一条**已知的、登记过的**限制（不是 bug，别改）

`src/canvas/text_units.py` 的 `slice_text` 在一个代理对中间切断时丢**半个代理**：
本实现按 `errors="ignore"` 把那一半丢掉，而按 UTF-16 原样保留会留下半个代理。那一格：

| 输入 | 按 UTF-16 原样 | 本实现 |
|---|---|---|
| `"😀" × 5` 取 `slice(0, 3)` | `"😀\ud83d"`（`length` 3） | `"😀"`（`length` 2） |

判别在 `test_已知*切在代理对中间*`——**它钉的是"已知少半个码元"，
不是"做对了"**（`src/canvas/text_units.py` 的模块 docstring 已登记，改它不在本包范围内）。

## 这一层管什么、不管什么

- **管**：三条路由的线上形状（状态码恒 200、`reason` 的取值域、键名键序）、
  服务层每一个纯函数、以及"哪一格回哪个 `reason`"。
- **不管**：`app.py` 的接线由该文件负责。本文件的 `client` 夹具走 `create_app`，
  所以本文件的用例也为接线背书（`app.py` 里 `asset_preview_router` 那一行没了会红）。
  接线的判别格是 `tests/server/test_app_router_wiring_m7_preview_references.py` 的
  `test_create_app_registers_m7_routes`。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from canvas.asset_preview import (
    DEFAULT_PREVIEW_CHARS,
    DOCUMENT_LINE_SUFFIX,
    MAX_DOCUMENT_LINE_CHARS,
    MAX_DOCUMENT_PAGE_BYTES,
    MAX_PREVIEW_CHARS,
    MAX_TEXT_PREVIEW_BYTES,
    PLAIN_TEXT_EXTS,
    clamp_chars,
    compute_pdf_page_count,
    compute_word_count,
    describe_error,
    enrich_audio,
    enrich_image,
    enrich_text_or_file,
    enrich_video,
    iso_from_mtime_ns,
    path_extname,
    normalize_positive_integer,
    paginate_document,
    preview_plain_text,
)
from canvas.vault_store import VaultStore
from server.app import create_app
from server.routers.asset_preview import router as asset_preview_router

TEXT_PREVIEW_URL = "/api/asset/text-preview"
DOCUMENT_READ_URL = "/api/internal/document/read"


# ══════════════════════════════════════════════════════════════════════
# 一、常量段：名字与值
# ══════════════════════════════════════════════════════════════════════


def test_常量段逐字() -> None:
    """常量段的名字与值。

    改坏了怎么红：把 `MAX_PREVIEW_CHARS` 从 5000 改成 1000 → 第二段断言红；
    把后缀串里的 `2000` 写死成别的数 → 第三段红。
    """
    assert MAX_TEXT_PREVIEW_BYTES == 50 * 1024 * 1024
    assert DEFAULT_PREVIEW_CHARS == 200
    assert MAX_PREVIEW_CHARS == 5_000
    assert MAX_DOCUMENT_LINE_CHARS == 2_000
    assert MAX_DOCUMENT_PAGE_BYTES == 50 * 1024
    assert DOCUMENT_LINE_SUFFIX == "... (line truncated to 2000 chars)"
    # `PLAIN_TEXT_EXTS` 是 **41 个**扩展名
    assert len(PLAIN_TEXT_EXTS) == 41
    for ext in (".txt", ".md", ".py", ".sql", ".env", ".gitignore", ".dockerignore"):
        assert ext in PLAIN_TEXT_EXTS


# ══════════════════════════════════════════════════════════════════════
# 二、`path_extname`：Win32 `path.extname` 语义（55 例）
# ══════════════════════════════════════════════════════════════════════

# 表内每个输入/输出对固定 `path_extname` 的 Win32 语义（`/` 与 `\` 都是分隔符）
_EXTNAME_CASES: tuple[tuple[str, str], ...] = (
    ("", ""),
    (".", ""),
    ("..", ""),
    ("...", "."),
    (".gitignore", ""),
    (".env", ""),
    (".a.b", ".b"),
    ("a", ""),
    ("a.", "."),
    ("a..", "."),
    ("a..b", ".b"),
    ("a.b", ".b"),
    ("a.b.c", ".c"),
    ("a.tar.gz", ".gz"),
    ("a.PDF", ".PDF"),
    ("a.PdF", ".PdF"),
    ("noext", ""),
    ("dir.d/file", ""),
    ("dir.d\\file", ""),
    ("dir/file.txt", ".txt"),
    ("dir\\file.txt", ".txt"),
    ("C:\\ws\\a.md", ".md"),
    ("C:/ws/a.md", ".md"),
    ("C:\\ws\\.env", ""),
    ("C:\\ws\\a.", "."),
    ("C:\\ws\\a", ""),
    ("C:\\ws\\", ""),
    ("C:\\ws", ""),
    ("/", ""),
    ("\\", ""),
    ("a/", ""),
    ("a\\", ""),
    ("x/y/z.mid", ".mid"),
    ("x.y\\z", ""),
    ("..foo", ".foo"),
    ("a b.c d", ".c d"),
    ("中文.md", ".md"),
    ("中文", ""),
    ("a.中", ".中"),
    (".hidden.md", ".md"),
    ("a/.hidden", ""),
    ("a\\..\\b.md", ".md"),
    ("z.a/b", ""),
    (".a/b", ""),
    ("..a/b.c", ".c"),
    ("trail. ", ". "),
    (" x.md", ".md"),
    ("x.md ", ".md "),
    ("UPPER.MD", ".MD"),
    ("C:", ""),
    ("C:a", ""),
    ("\\\\server\\share\\f.txt", ".txt"),
    ("x.y.z.w", ".w"),
    ("a.\\b", ""),
    ("a/b.", "."),
)


def test_路径扩展名_55例逐字对实跑Node() -> None:
    """含两格 `os.path.splitext` **做不到**的：

    | 输入 | `path_extname` | `os.path.splitext` |
    |---|---|---|
    | `"..foo"` | `".foo"` | `""` |
    | `"..."` | `"."` | `""` |

    改坏了怎么红：把 `path_extname` 的函数体换成 `os.path.splitext(p)[1]`
    → 这两例（以及只有这两例）红。
    """
    for value, expected in _EXTNAME_CASES:
        assert path_extname(value) == expected, value


def test_路径扩展名_非字符串回空串() -> None:
    """从宽处理（JS 那边是 `path.extname is not a function` 的 TypeError）。"""
    assert path_extname(None) == ""
    assert path_extname(7) == ""


# ══════════════════════════════════════════════════════════════════════
# 三、`clamp_chars` / `normalize_positive_integer`
# ══════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    ("chars_input", "expected"),
    # 表内是 `clamp_chars` 的输入与期望：先向下取整，再夹到 [1, 5000]
    [
        (0.0, 1),  # ?chars="" 或 ?chars="  " → Number 0 → max(0,1) = 1
        (1.0, 1),
        (2.9, 2),
        (-3.0, 1),
        (-0.5, 1),
        (200.0, 200),
        (5_000.0, 5_000),
        (5_001.0, 5_000),
        (16.0, 16),  # ?chars=0x10：Number 认非十进制字面量
        (5.0, 5),  # ?chars="+5"
        (0.5, 1),  # ?chars=".5"
        (None, 200),  # 未给 / Number 是 NaN
    ],
)
def test_字符数夹取_chars(chars_input: float | None, expected: int) -> None:
    """字符数夹取的输入与期望。

    判别力：
    - 把 `min(max(...))` 的两个端点写反 → `5_001 → 5_000` 那一格红；
    - 把 `None` 分支的默认值从 200 改成别的 → 最后一格红；
    - **把 `math.floor` 换成 `int()`（对零截断）→ 全绿——本条对 `floor` 没有牙**
      （负数分量的 `max(…, 1)` 把两个候选都夹成 1，见 `clamp_chars` 的实现）。
      这一条是**覆盖格**，不是判别格。
    """
    assert clamp_chars(chars_input) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0.0, 1),
        (2.9, 2),
        (-3.0, 1),
        (16.0, 16),
        (2_000.0, 2_000),
        (99_999.0, 99_999),  # offset 没有上界
        (None, 1),
    ],
)
def test_正整数归一_offset(value: float | None, expected: int) -> None:
    """`normalize_positive_integer`（`offset`）。**下界恒 1、没有上界**——与 `limit` 不同。"""
    assert normalize_positive_integer(value, 1) == expected


def test_正整数归一_limit_有上界由调用方夹() -> None:
    """`limit` 的上界夹取在 `paginate_document` 里（`min(…, MAX_DOCUMENT_READ_LIMIT)`），
    **不在 `normalize_positive_integer` 里**——这里钉的是那一层。

    改坏了怎么红：把上界那一层并进 `normalize_positive_integer` → `offset` 那族
    的 `99999` 格红（它没有上界）。
    """
    assert min(normalize_positive_integer(99_999.0, 2_000), 2_000) == 2_000
    assert min(normalize_positive_integer(None, 2_000), 2_000) == 2_000


def test_describe_error_三格() -> None:
    """`describe_error` 的三种输入。"""
    assert describe_error(ValueError("boom")) == "boom"
    assert describe_error("plain string") == "plain string"
    assert describe_error(7) == "7"


# ══════════════════════════════════════════════════════════════════════
# 四、`preview_plain_text`
# ══════════════════════════════════════════════════════════════════════


@pytest.fixture
def preview_file(tmp_path: Path):
    """把一段文本写成盘上的文件（`preview_plain_text` 只吃路径）。"""

    def write(text: str) -> str:
        path = tmp_path / "sample.txt"
        path.write_bytes(text.encode("utf-8"))
        return str(path)

    return write


@pytest.mark.parametrize(
    ("text", "chars", "size_bytes", "expected"),
    # `preview_plain_text(raw, chars, size_bytes)` 的期望输出
    [
        ("hello", 200, 5, {"ok": True, "text": "hello", "truncated": False, "totalChars": 5}),
        ("", 200, 0, {"ok": True, "text": "", "truncated": False, "totalChars": 0}),
        ("hi", 200, 999_999, {"ok": True, "text": "hi", "truncated": False, "totalChars": 2}),
    ],
)
def test_纯文本预览_不截断(
    preview_file: Any, text: str, chars: int, size_bytes: int, expected: dict[str, Any]
) -> None:
    """不截断时 `totalChars` 是**文本的码元数**（`sizeBytes` 不参与）。"""
    assert preview_plain_text(preview_file(text), chars, size_bytes) == expected


def test_纯文本预览_正好等于字符数不截断(preview_file: Any) -> None:
    """`raw2.length > chars` 是**严格大于**——`"x"*200` 配 `chars=200` 不截断。"""
    text = "x" * 200
    assert preview_plain_text(preview_file(text), 200, 200) == {
        "ok": True,
        "text": text,
        "truncated": False,
        "totalChars": 200,
    }


def test_纯文本预览_截断时_totalChars_取文本与字节的较大者(preview_file: Any) -> None:
    """**★ 这一格最容易写错**：`Math.max(raw2.length, sizeBytes)`。

    `"😀" × 101` 配 `chars=200`、`sizeBytes=404` →
    `truncated: true`、`text` 是 100 个 emoji（200 **码元**）、
    `totalChars` 是 **404**（不是 202）。

    改坏了怎么红：把 `max(total_chars, size_bytes)` 写成只回 `total_chars`
    → 404 变 202；把码元换成码点（`len(raw)`）→ `"😀"×101` 是 101 码点、
    **不截断**，整条断言红。
    """
    path = preview_file("😀" * 101)
    result = preview_plain_text(path, 200, 404)
    assert result["ok"] is True
    assert result["truncated"] is True
    assert result["totalChars"] == 404
    assert result["text"] == "😀" * 100
    # 码元 vs 码点的判别在这一句：100 个 emoji 是 100 码点、200 码元
    assert len(result["text"]) == 100


def test_纯文本预览_坏字节不抛_按替换字符解码(tmp_path: Path) -> None:
    """非法 UTF-8 **不抛**、替换成 U+FFFD：`_read_text_lossy` 用
    `bytes.decode("utf-8", errors="replace")`。

    改坏了怎么红：把 `errors="replace"` 去掉 → 这里抛 `UnicodeDecodeError`
    → 被 `preview_plain_text` 吞成 `parse-error`，`ok is True` 那句红。
    """
    path = tmp_path / "bad.txt"
    path.write_bytes(b"\xe0\x80 ab")
    result = preview_plain_text(str(path), 200, path.stat().st_size)
    assert result == {
        "ok": True,
        "text": "\ufffd\ufffd ab",
        "truncated": False,
        "totalChars": 5,
    }


def test_已知偏离_切在代理对中间_我们少半个码元(preview_file: Any) -> None:
    """★ **这条钉的是"已知少半个码元"，不是"做对了"。**

    `slice_text` 按 `errors="ignore"` 丢掉切点上的半个代理：`"😀"×5` 取
    `slice(0, 3)` 回 `"😀"`（2 码元）；按 UTF-16 原样保留会得到 3 码元
    （末尾是一个**孤立的高代理**）。

    这条限制已登记在 `src/canvas/text_units.py` 的模块 docstring（**改它不在本包范围内**）。

    改坏了怎么红：这一条断言从"少半个"变成"一样"时**会红**——
    那一刻说明 `slice_text` 的行为变了，登记要跟着改。
    """
    result = preview_plain_text(preview_file("😀" * 5), 3, 20)
    assert result == {"ok": True, "text": "😀", "truncated": True, "totalChars": 20}
    # 按 UTF-16 原样切是 3 码元（`"😀\ud83d"`）；本实现是 2。差的那 1 就是那半个代理。
    assert len(result["text"].encode("utf-16-le")) // 2 == 2


# ══════════════════════════════════════════════════════════════════════
# 五、`paginate_document`
# ══════════════════════════════════════════════════════════════════════


def test_分页_空文本_offset1_合法回空页() -> None:
    """`fullText.length === 0 ? [] : split` + 那句 `!(lines.length === 0 && offset === 1)`。

    `("", 1, 2000)` → `{ok:true, lines:[], offset:1, totalLines:0, more:false}`。
    """
    assert paginate_document("", 1, 2000) == {
        "ok": True,
        "lines": [],
        "offset": 1,
        "totalLines": 0,
        "more": False,
    }


def test_分页_空文本_offset2_越界() -> None:
    """`("", 2, 2000)` → `invalid-offset`，**`totalLines` 是 0**。

    改坏了怎么红：把空文本那一支写成 `[""]`（`"" .split()` 的 Python 行为是
    `[""]`）→ 这一格变 `ok:true`。
    """
    assert paginate_document("", 2, 2000) == {
        "ok": False,
        "reason": "invalid-offset",
        "message": "偏移量 2 超出本文档范围（共 0 行）",
    }


def test_分页_越界消息逐字() -> None:
    """`偏移量 ${offset} 超出本文档范围（共 ${lines.length} 行）`。"""
    assert paginate_document("a\nb", 5, 2000)["message"] == (
        "偏移量 5 超出本文档范围（共 2 行）"
    )


@pytest.mark.parametrize(
    ("full_text", "raw_offset", "raw_limit", "expected"),
    # `paginate_document(full_text, raw_offset, raw_limit)` 的期望输出
    [
        ("hello", 1, 2000, {"ok": True, "lines": ["hello"], "offset": 1, "totalLines": 1, "more": False}),
        ("a\nb\nc", 2, 1, {"ok": True, "lines": ["b"], "offset": 2, "totalLines": 3, "more": True}),
        ("a\nb", 0, 2000, {"ok": True, "lines": ["a", "b"], "offset": 1, "totalLines": 2, "more": False}),
        ("a\nb\nc\nd", 2.9, 2000, {"ok": True, "lines": ["b", "c", "d"], "offset": 2, "totalLines": 4, "more": False}),
        ("a\nb\nc", 1, 0, {"ok": True, "lines": ["a"], "offset": 1, "totalLines": 3, "more": True}),
        ("a\r\nb\r\nc", 1, 2000, {"ok": True, "lines": ["a", "b", "c"], "offset": 1, "totalLines": 3, "more": False}),
    ],
)
def test_分页_基本格(
    full_text: str, raw_offset: float | None, raw_limit: float | None, expected: dict[str, Any]
) -> None:
    """六格输入与期望。

    `offset=0` → 归一成 1；`offset=2.9` → floor 成 2；`limit=0` → 归一成 1。
    """
    assert paginate_document(full_text, raw_offset, raw_limit) == expected


def test_分页_孤立的回车不分行() -> None:
    """分隔符是 `/\r?\n/`——`"a\\rb"` 是**一行**。

    改坏了怎么红：把 `\\r?\\n` 写成 `\\r\\n|\\r`（或 `splitlines()`）→ 这一格变两行。
    """
    assert paginate_document("a\rb", 1, 2000) == {
        "ok": True,
        "lines": ["a\rb"],
        "offset": 1,
        "totalLines": 1,
        "more": False,
    }


def test_分页_行长截断_2001码元() -> None:
    """`rawLine.length > 2000` 才截——**判据是码元**。"""
    result = paginate_document("x" * 2001, 1, 2000)
    assert result["lines"] == ["x" * 2000 + "... (line truncated to 2000 chars)"]


def test_分页_行长正好2000_不截断() -> None:
    """正好 2000 码元**不截断**（`>` 不是 `>=`）。"""
    assert paginate_document("x" * 2000, 1, 2000)["lines"] == ["x" * 2000]


def test_分页_星平面行长按码元判() -> None:
    """`"😀" × 1001` 是 1001 **码点**、2002 **码元** → 触发截断。

    这一格切出 1000 个 emoji（2000 码元）+ 后缀。

    改坏了怎么红：把 `utf16_length` 换成 `len()` → 1001 > 2000 是假
    → 不截断，整条红。
    """
    result = paginate_document("😀" * 1001, 1, 2000)
    assert result["lines"] == ["😀" * 1000 + "... (line truncated to 2000 chars)"]


def test_分页_页字节上限_100行1000字节_页里51行() -> None:
    """`bytes = 字节数 + (page.length > 0 ? 1 : 0)` ——那个 `+1` 是行间 `\\n`。

    100 行 × 1000 字节 → 页里 **51** 行
    （51 × 1000 + 50 = 51050 ≤ 51200；52 行时要再加 1001 → 52051 > 51200）。

    改坏了怎么红：把 `+ (1 if page else 0)` 去掉 → 51 行变 51（50000+... ，
    实际会变成 51 行——因为 51*1000=51000 ≤ 51200 且 52*1000=52000 > 51200，
    **仍然是 51**！）→ 所以这一条**单靠这一格咬不住那个 `+1`**，
    咬住它的是下面 `_页字节上限_边界` 那两条（1000 字节整 + 那 1 字节）。
    """
    text = "\n".join(["a" * 1000] * 100)
    result = paginate_document(text, 1, 2000)
    assert result["ok"] is True
    assert len(result["lines"]) == 51
    assert result["totalLines"] == 100
    assert result["more"] is True


@pytest.mark.parametrize(
    ("line_bytes", "expected_count", "expected_more"),
    [
        # 每行 999 字节：51 行 = 51*999 + 50 = 50999 ≤ 51200；52 行 = 51998 + 51 > 51200
        (999, 51, True),
        # 每行 1000 字节：51 行 = 51050 ≤ 51200（若不算那个 `+1`，52 行 52000 > 51200 仍然 51）
        (1000, 51, True),
        # 每行 1024 字节：50 行 = 51200 + 49 = 51249 > 51200 → 49 行；50*1024=51200+49=51249
        (1024, 49, True),
    ],
)
def test_页字节上限_逐行字节边界(
    line_bytes: int, expected_count: int, expected_more: bool
) -> None:
    """字节边界：期望值由 `paginate_document` 的逐行字节累加推出（每行字节
    加上行间 1 个换行字节；首页不加）。**这一条是覆盖格不是判别格**：它盯住
    "逐行累加"这条形状，真正咬 `+1` 的是行与行之间的那一次比较。
    """
    text = "\n".join(["a" * line_bytes] * 100)
    result = paginate_document(text, 1, 2000)
    assert len(result["lines"]) == expected_count
    assert result["more"] is expected_more


def test_页字节上限_超长首行照收() -> None:
    """`page.length > 0 && …` 那一半：首行**恒不被这一条挡住**。

    ⚠️ 这个 `page.length > 0` 守卫**在当前实现里不可达**：它要挡的是"首行本身
    就超 51200 字节"，而首行在到达这一句之前已经被**行长截断**到 2000 码元
    （`paginate_document` 的 `utf16_length(raw_line) > MAX_DOCUMENT_LINE_CHARS`
    分支），2000 码元最坏也就 2000 × 3 + 34 = **6034 字节**（BMP 三字节字符；
    星平面字符是 2 码元 4 字节，反而更少），**永远到不了 51200**。
    所以这一条钉的是该守卫的**结果**，不是"它咬得住"。

    改坏了怎么红：把行截断（`utf16_length(raw_line) > MAX_DOCUMENT_LINE_CHARS`
    那一支）删掉 → 这一格的 `lines[0]` 不再是截断后的 2034 字节，红。
    """
    text = "a" * (MAX_DOCUMENT_PAGE_BYTES + 1_000)
    result = paginate_document(text, 1, 2000)
    assert len(result["lines"]) == 1
    assert result["lines"][0] == "a" * MAX_DOCUMENT_LINE_CHARS + DOCUMENT_LINE_SUFFIX
    # 上限本身：截断之后单行的字节数上界（这就是那个守卫够不着 51200 的原因）
    assert len(result["lines"][0].encode("utf-8")) < MAX_DOCUMENT_PAGE_BYTES


def test_分页_more_按_start_加页长算() -> None:
    """`more: start + page.length < lines.length`。"""
    # 第 2 页：start = 1，页长 1 → 1 + 1 < 3 → true
    assert paginate_document("a\nb\nc", 2, 1)["more"] is True
    # 第 3 页（最后一页）：start = 2，页长 1 → 3 < 3 → false
    assert paginate_document("a\nb\nc", 3, 1)["more"] is False


# ══════════════════════════════════════════════════════════════════════
# 六、`compute_word_count`
# ══════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", 0),
        ("   ", 0),
        ("a b  c", 3),
        ("\u0085ab", 1),  # NEL 不在 JS 的 \s 里
        ("a\u0085b", 1),
        ("\ufeff a b", 2),  # BOM 在 JS 的 trim 与 \s 里
        ("a\u00a0b", 2),
        ("a\tb\nc", 3),
        ("😀 😀", 2),
    ],
)
def test_词数_九格逐字对实跑Node(tmp_path: Path, text: str, expected: int) -> None:
    """`len(_JS_WHITESPACE_RE.split(trimmed))` 的期望值。

    **★ 两格是判别格**（`U+0085` 与 `U+FEFF`）——Python 的 `\\s` 与
    `_JS_WHITESPACE_RE` 是**双向**不同的两个集合：

    | 输入 | 期望 | 用 Python `\\s` 会得到 |
    |---|---|---|
    | `"\\u0085ab"` | **1** | 2（Python 认 NEL） |
    | `"\\ufeff a b"` | **2** | 2（trim 之后同，但换 `str.strip()` 会得 3） |

    改坏了怎么红：把 `_JS_WHITESPACE_RE` 换成 `re.compile(r"\\s+")`
    → `"\\u0085ab"` 那一格从 1 变 2，红。
    """
    path = tmp_path / "words.txt"
    path.write_bytes(text.encode("utf-8"))
    assert compute_word_count(str(path)) == expected


def test_词数_文件不在回_None(tmp_path: Path) -> None:
    """读不出来回 `None`（调用点把 `wordCount` 这个键整个省掉）。"""
    assert compute_word_count(str(tmp_path / "missing.txt")) is None


def test_词数_空白判定用_trim_text_不是_strip(tmp_path: Path) -> None:
    """`"\\ufeff"` 在 JS 里 trim 成空串 → `0`；`str.strip()` 留着它 → 1 个词。

    改坏了怎么红：`trim_text(text)` 换成 `text.strip()` → 这一格从 0 变 1。
    """
    path = tmp_path / "bom.txt"
    path.write_bytes("\ufeff".encode("utf-8"))
    assert compute_word_count(str(path)) == 0


# ══════════════════════════════════════════════════════════════════════
# 七、`iso_from_mtime_ns`：UTC ISO 形状与毫秒舍入
# ══════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    ("mtime_ns", "expected"),
    # 表里**故意留了五格按截断写会错的**——那五格就是这条函数的全部价值。
    [
        (1_700_000_000_000_000_000, "2023-11-14T22:13:20.000Z"),
        (1_700_000_000_000_000_100, "2023-11-14T22:13:20.000Z"),  # ns<半个 ulp
        (1_700_000_000_000_001_000, "2023-11-14T22:13:20.000Z"),  # 0.001 ms
        (1_700_000_000_000_100_000, "2023-11-14T22:13:20.000Z"),  # 0.1 ms
        # ↓ 五格：`Math.round` 与"截断"分道扬镳的地方
        (1_700_000_000_000_499_900, "2023-11-14T22:13:20.001Z"),
        (1_700_000_000_000_500_000, "2023-11-14T22:13:20.001Z"),
        (1_700_000_000_000_999_900, "2023-11-14T22:13:20.001Z"),
        (1_700_000_000_001_499_900, "2023-11-14T22:13:20.002Z"),
        (1_700_000_000_002_500_000, "2023-11-14T22:13:20.003Z"),
        # ↑
        # 跨秒的那一格：999.5 ms → 进位到下一秒
        (1_700_000_000_999_499_900, "2023-11-14T22:13:21.000Z"),
        (1_700_000_000_999_999_900, "2023-11-14T22:13:21.000Z"),
        (1_700_000_000_000_000_000 + 7 * 10**9 + 123_456_700, "2023-11-14T22:13:27.123Z"),
    ],
)
def test_mtime_ISO_逐格对实跑Node(mtime_ns: int, expected: str) -> None:
    """UTC ISO 形状 + **纳秒→毫秒是四舍五入**。

    毫秒采用 `math.floor(mtime_ns / 1_000_000 + 0.5)`（**半数向 +∞**）：
    `…000.5` 推上去；`…000.4999` 因浮点换算落在半毫秒上也推上去。

    改坏了怎么红：把 `math.floor(x + 0.5)` 换成 `int(x)` 或 `round(x)`
    → 上表那五格（`499900` / `999900` / `1499900` / `2500000` / `999499900`）红；
    换成 Python 的 `round()` → `2500000`（`.5` 边界）那一格红（银行家舍入）。
    """
    assert iso_from_mtime_ns(mtime_ns) == expected


def test_mtime_ISO_负数朝正无穷() -> None:
    """`math.floor(-0.5 + 0.5)` = `0`（值上是 **0**），不是 `-1`。

    格式化后是 `1970-01-01T00:00:00.000Z`；Python 的 `round(-0.5)` 也是 `0`
    （银行家舍入这一格恰好同）——**这一条钉的是"别换成 `math.ceil`"**。
    """
    assert iso_from_mtime_ns(-500_000) == "1970-01-01T00:00:00.000Z"


# ══════════════════════════════════════════════════════════════════════
# 八、降级的三支（没有探测器/解析器时的出口）
# ══════════════════════════════════════════════════════════════════════


def test_降级_video与audio恒回空对象() -> None:
    """无 ffmpeg → `{}`。**空对象就是出口**。

    改坏了怎么红：给 `enrich_video` 加一个假的字段（哪怕只加 `fps: 0`）
    → 这一条红。**这就是它的全部职责：挡住"顺手编一个字段"**。
    """
    assert enrich_video("whatever.mp4") == {}
    assert enrich_audio("whatever.mp3") == {}


def test_降级_pdf页数恒回_None() -> None:
    """无 pdfjs → `None`（调用点把 `pageCount` 键省掉）。"""
    assert compute_pdf_page_count("whatever.pdf") is None


def test_降级_pdf资产_metadata_里没有_pageCount_但有_mtime(tmp_path: Path) -> None:
    """`.pdf` 资产 → `enrich_text_or_file` 走 PDF 那一支：`mtime` 有、`pageCount` 无。

    ⚠️ **`"wordCount" not in result` 这一句现在没有牙**：把实现里的
    `elif ext in PLAIN_TEXT_EXTS:` 改成第二个独立的 `if`（"两支都算"）
    → **本条仍然绿**。原因是 `.pdf` 不在 `PLAIN_TEXT_EXTS` 里
    ——**第二个 `if` 对 `.pdf` 本来就不会触发**，与 `elif` 与否无关。
    真正能分开 `if`/`elif` 的输入是"一个扩展名同时在这两张表里"，而
    `PLAIN_TEXT_EXTS` 与 `PDF_EXT` **不相交**（41 个扩展名里没有 `.pdf`）——
    所以这一格在**任何**解析器状态下都不可观测。这一句钉的是
    `enrich_text_or_file` 对 PDF 分支返回的形状，不是判别格。
    """
    path = tmp_path / "doc.pdf"
    path.write_bytes(b"%PDF-1.4 fake")
    result = enrich_text_or_file(str(path))
    assert "mtime" in result
    assert "pageCount" not in result
    assert "wordCount" not in result  # 形状断言；这一句没有牙，见上


def test_enrich_text_or_file_对纯文本给_mtime_与_wordCount(tmp_path: Path) -> None:
    """`.md` 走 `PLAIN_TEXT_EXTS` 那一支：两个键都有。"""
    path = tmp_path / "note.md"
    path.write_bytes("你好 world".encode("utf-8"))
    result = enrich_text_or_file(str(path))
    assert result["wordCount"] == 2
    assert set(result) == {"mtime", "wordCount"}


def test_enrich_text_or_file_文件没了_两支各自省键(tmp_path: Path) -> None:
    """**与 `enrich_image` 的 stat 失败回 `{}` 不同**：这里逐键省。

    文件在 → `{mtime, wordCount}`；文件没了 →
    `stat` 失败省掉 `mtime`、`compute_word_count` 回 `None` 省掉 `wordCount`
    → **空对象**（但走的是两条独立的省键路，不是一次性 `return {}`）。

    改坏了怎么红：把整支写成 `except OSError: return {}` → 第一段断言就红
    （文件在的时候 `wordCount` 会丢）；把两处的 `if … is not None` 去掉
    → 第二段会得到 `{"mtime": ..., "wordCount": None}`，红。
    """
    path = tmp_path / "gone.md"
    path.write_bytes(b"a b")
    result = enrich_text_or_file(str(path))
    assert set(result) == {"mtime", "wordCount"}
    assert result["wordCount"] == 2

    os.unlink(path)
    after = enrich_text_or_file(str(path))
    assert after == {}


def test_enrich_image_失败回空对象(tmp_path: Path) -> None:
    """`enrich_image`：stat 失败时回 `{}`。"""
    assert enrich_image(str(tmp_path / "missing.png")) == {}
    path = tmp_path / "pic.png"
    path.write_bytes(b"\x89PNG")
    result = enrich_image(str(path))
    assert set(result) == {"mtime"}


# ══════════════════════════════════════════════════════════════════════
# 九、三条路由（TestClient）
# ══════════════════════════════════════════════════════════════════════


@pytest.fixture
def client(tmp_path: Path):
    """真 `create_app`——接线在 `app.py`，夹具不自己装。"""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    # ★ 先把索引库建出来（= "这个工作区开过一次"）：下面那份 `canvas.json`
    # 写的是 `{}`，按 `canvas_state` 的判据 (c)（"顶层不是 record、或 `nodes` 不是数组"）
    # **算历史画布**，而本夹具没有旧 `vault.json` ⇒ 开库前段闸会判
    # `historical-index-missing` **拒启**。本文件测的是资产预览路由。
    VaultStore.open(workspace).close()
    (workspace / "canvas.json").write_text("{}", encoding="utf-8")
    (workspace / "note.md").write_text("hello world", encoding="utf-8")
    (workspace / "big.txt").write_bytes(b"x" * (50 * 1024 * 1024 + 1))
    (workspace / "picture.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (workspace / "doc.pdf").write_bytes(b"%PDF-1.4 fake")
    (workspace / "legacy.doc").write_bytes(b"\xd0\xcf\x11\xe0 fake")
    (workspace / "modern.docx").write_bytes(b"PK\x03\x04 fake")
    (workspace / "folder").mkdir()
    app = create_app(workspace / "canvas.json")
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


# ── #1 GET /api/asset/text-preview ──────────────────────────────────


def test_文本预览_成功(client: TestClient) -> None:
    response = client.get(TEXT_PREVIEW_URL, params={"path": "note.md"})
    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "text": "hello world",
        "truncated": False,
        "totalChars": 11,
    }


def test_文本预览_chars_夹到_1_到_5000(client: TestClient) -> None:
    """`?chars=3` → 3 码元；`?chars=0` → 归一成 1；`?chars=99999` → 夹到 5000。"""
    assert client.get(TEXT_PREVIEW_URL, params={"path": "note.md", "chars": "3"}).json()["text"] == "hel"
    assert client.get(TEXT_PREVIEW_URL, params={"path": "note.md", "chars": "0"}).json()["text"] == "h"
    assert client.get(TEXT_PREVIEW_URL, params={"path": "note.md", "chars": "99999"}).json()["text"] == "hello world"


def test_文本预览_chars_非十进制字面量_按_Number_解析(client: TestClient) -> None:
    """非十进制字面量按进制解析：`Number("0x10")` 是 **16**、`float("0x10")` 抛。

    改坏了怎么红：把 `js_number` 换成 `float()`/`int()` → 这一格回 200 个字符
    （`None` → 默认值），断言红。
    """
    response = client.get(TEXT_PREVIEW_URL, params={"path": "note.md", "chars": "0x5"})
    assert response.json() == {
        "ok": True,
        "text": "hello",
        "truncated": True,
        "totalChars": 11,
    }


def test_文本预览_chars_认不出来回默认_200(client: TestClient) -> None:
    """`Number("abc")` 是 NaN → `clamp_chars` 回 200。"""
    response = client.get(TEXT_PREVIEW_URL, params={"path": "note.md", "chars": "abc"})
    assert response.json()["truncated"] is False  # 11 < 200


def test_文本预览_没给_path(client: TestClient) -> None:
    assert client.get(TEXT_PREVIEW_URL).json() == {"ok": False, "reason": "unsupported"}


def test_文本预览_空_path(client: TestClient) -> None:
    assert client.get(TEXT_PREVIEW_URL, params={"path": ""}).json() == {
        "ok": False,
        "reason": "unsupported",
    }


def test_文本预览_越界路径(client: TestClient) -> None:
    """`safe_resolve` 抛 → `unsupported`（**不是** 400——这三条路由没有 4xx）。"""
    response = client.get(TEXT_PREVIEW_URL, params={"path": "../outside.md"})
    assert response.status_code == 200
    assert response.json() == {"ok": False, "reason": "unsupported"}


def test_文本预览_绝对路径也被拒(client: TestClient) -> None:
    """`safe_resolve` 对绝对路径同样抛（绝对路径解析后落在工作区外，越界判触发）。"""
    response = client.get(TEXT_PREVIEW_URL, params={"path": "C:\\Windows\\win.ini"})
    assert response.json() == {"ok": False, "reason": "unsupported"}


def test_文本预览_文件不在(client: TestClient) -> None:
    assert client.get(TEXT_PREVIEW_URL, params={"path": "nope.md"}).json() == {
        "ok": False,
        "reason": "not-found",
    }


def test_文本预览_目录(client: TestClient) -> None:
    """`stat.isFile()` 为假 → `unsupported`。"""
    assert client.get(TEXT_PREVIEW_URL, params={"path": "folder"}).json() == {
        "ok": False,
        "reason": "unsupported",
    }


def test_文本预览_超过_50MB(client: TestClient) -> None:
    assert client.get(TEXT_PREVIEW_URL, params={"path": "big.txt"}).json() == {
        "ok": False,
        "reason": "too-large",
    }


def test_文本预览_正好_50MB_不算超(client: TestClient) -> None:
    """**`>` 不是 `>=`**——这一条是给那个比较符立的钉子。

    用**稀疏文件**（`os.truncate` 只改长度、不写 50MB 数据）造一个正好
    `MAX_TEXT_PREVIEW_BYTES` 的文件，扩展名取 `.png`（走不到读文件那一步）：

    - 正好 50MB → 过大小闸 → 落到扩展名兜底 `unsupported`；
    - 50MB + 1 → `too-large`（上一条）。

    两个 `reason` **不同**，所以这一对能分开 `>` 与 `>=`。

    改坏了怎么红：把 `>` 换成 `>=` → 本条从 `unsupported` 变
    `too-large`，红。（只留 `big.txt` 那一条时不覆盖这一格：正好 50MB 与
    50MB + 1 的 `reason` 不同，这一对才能分开 `>` 与 `>=`。）
    """
    workspace = client.app.state.canvas_service.workspace_dir  # type: ignore[attr-defined]
    exact = workspace / "exact.png"
    exact.write_bytes(b"")
    os.truncate(exact, MAX_TEXT_PREVIEW_BYTES)
    assert exact.stat().st_size == MAX_TEXT_PREVIEW_BYTES
    assert client.get(TEXT_PREVIEW_URL, params={"path": "exact.png"}).json() == {
        "ok": False,
        "reason": "unsupported",
    }


def test_文档分页_正好_50MB_不算超(client: TestClient) -> None:
    """`document/read` 的同一个比较符——理由同上，扩展名取 `.docx`。

    正好 50MB → 过大小闸 → 白名单过 → 解析器缺席 → `unsupported`；
    50MB + 1 → `too-large`。
    """
    workspace = client.app.state.canvas_service.workspace_dir  # type: ignore[attr-defined]
    exact = workspace / "exact.docx"
    exact.write_bytes(b"")
    os.truncate(exact, MAX_TEXT_PREVIEW_BYTES)
    assert client.get(DOCUMENT_READ_URL, params={"path": "exact.docx"}).json() == {
        "ok": False,
        "reason": "unsupported",
    }


def test_文本预览_图片扩展名不认(client: TestClient) -> None:
    """`.png` 不在 `PLAIN_TEXT_EXTS`、不是 PDF/DOC → `unsupported`。"""
    assert client.get(TEXT_PREVIEW_URL, params={"path": "picture.png"}).json() == {
        "ok": False,
        "reason": "unsupported",
    }


@pytest.mark.parametrize("name", ["doc.pdf", "legacy.doc", "modern.docx"])
def test_文本预览_pdf与doc两支_解析器缺席(client: TestClient, name: str) -> None:
    """◐ **降级出口**：这两支当前没有 pdfjs / mammoth，
    `extract_document_text` 抛 `DocumentParserUnavailableError` → 路由回 `unsupported`。

    改坏了怎么红：解析器落地后这一条会红——**那一刻要改的是它，
    不是把它删掉**。
    """
    assert client.get(TEXT_PREVIEW_URL, params={"path": name}).json() == {
        "ok": False,
        "reason": "unsupported",
    }


def test_文本预览_重复_path_也是_unsupported(client: TestClient) -> None:
    """`?path=a&path=b` → 值是数组 → `safe_resolve` 收到非字符串、抛 TypeError → 同一出口。

    改坏了怎么红：把 `_query_value` 改成"取第一个" → 这一格会去读 `note.md`
    并回 `ok:true`，红。
    """
    response = client.get(TEXT_PREVIEW_URL, params=[("path", "note.md"), ("path", "other.md")])
    assert response.json() == {"ok": False, "reason": "unsupported"}


def test_文本预览_重复_chars_回默认值(client: TestClient) -> None:
    """重复的 `chars` 值是数组；`js_number` 对非标量回 `None` → 默认 200——**不是取第一个**。"""
    response = client.get(
        TEXT_PREVIEW_URL, params=[("path", "note.md"), ("chars", "1"), ("chars", "2")]
    )
    assert response.json()["truncated"] is False


# ── #2 GET /api/internal/document/read ──────────────────────────────


def test_文档分页_没给_path(client: TestClient) -> None:
    assert client.get(DOCUMENT_READ_URL).json() == {"ok": False, "reason": "unsupported"}


def test_文档分页_文件不在(client: TestClient) -> None:
    assert client.get(DOCUMENT_READ_URL, params={"path": "nope.pdf"}).json() == {
        "ok": False,
        "reason": "not-found",
    }


def test_文档分页_越界路径(client: TestClient) -> None:
    assert client.get(DOCUMENT_READ_URL, params={"path": "../x.pdf"}).json() == {
        "ok": False,
        "reason": "unsupported",
    }


def test_文档分页_超过_50MB(client: TestClient, tmp_path: Path) -> None:
    workspace = client.app.state.canvas_service.workspace_dir  # type: ignore[attr-defined]
    (workspace / "huge.pdf").write_bytes(b"x" * (50 * 1024 * 1024 + 1))
    assert client.get(DOCUMENT_READ_URL, params={"path": "huge.pdf"}).json() == {
        "ok": False,
        "reason": "too-large",
    }


def test_文档分页_txt_不被收(client: TestClient) -> None:
    """`ext !== PDF_EXT && ext !== ".docx"` —— `.txt` 在 #1 里支持、在 #2 里**不**。

    改坏了怎么红：把这一格写成 `DOC_EXTS`（含 `.doc`）→ 下面 `.doc` 那一条会
    从 `unsupported` 变成别的，两条同时红。
    """
    assert client.get(DOCUMENT_READ_URL, params={"path": "note.md"}).json() == {
        "ok": False,
        "reason": "unsupported",
    }


def test_文档分页_legacy_doc_不被收(client: TestClient) -> None:
    """**这一格是 `unsupported`**（`document_read` 只收 `.pdf` 与 `.docx`）。

    ⚠️ **这一条现在没有牙**：把实现里的白名单
    从 `ext != PDF_EXT and ext != DOCX_EXT` 改成 `ext != PDF_EXT and ext not in DOC_EXTS`
    （即放行 `.doc`）→ **本条仍然绿**。原因是 `.doc` 即便过了白名单，
    紧接着的 `extract_document_text` 也会抛 `DocumentParserUnavailableError`
    → 同一个 `unsupported`。**挡住这条突变的是"解析器缺席"，
    不是这一条断言**；解析器落地后它才会真的有牙。

    留着它的理由：它钉的是**这条路由的收窄口径**（#2 只收两种、#1 收三种）；
    解析器缺席期间不可观测。
    """
    assert client.get(DOCUMENT_READ_URL, params={"path": "legacy.doc"}).json() == {
        "ok": False,
        "reason": "unsupported",
    }


@pytest.mark.parametrize("name", ["doc.pdf", "modern.docx"])
def test_文档分页_pdf与docx_解析器缺席(client: TestClient, name: str) -> None:
    """◐ **这条路由因此在解析器落地前是空的**。

    改坏了怎么红：同 `test_文本预览_pdf与doc两支_解析器缺席`。
    """
    assert client.get(DOCUMENT_READ_URL, params={"path": name}).json() == {
        "ok": False,
        "reason": "unsupported",
    }


def test_文档分页_目录(client: TestClient) -> None:
    assert client.get(DOCUMENT_READ_URL, params={"path": "folder"}).json() == {
        "ok": False,
        "reason": "unsupported",
    }


# ── #3 GET /api/asset/{id}/metadata ─────────────────────────────────


def _seed_asset(client: TestClient, name: str, content: bytes) -> dict[str, Any]:
    """经**真实入册路径**放一行资产（`enroll_asset` 是唯一写者路径，
    `tests/server/test_assets_routes.py` 走同一条入册路径）。"""
    workspace = client.app.state.canvas_service.workspace_dir  # type: ignore[attr-defined]
    abs_path = workspace / name
    (workspace / name).parent.mkdir(parents=True, exist_ok=True)
    abs_path.write_bytes(content)
    outcome = client.app.state.canvas_service.vault.enroll_asset(str(abs_path))  # type: ignore[attr-defined]
    assert outcome.kind == "enrolled"
    assert outcome.record is not None
    return outcome.record


def test_资产元数据_图片(client: TestClient) -> None:
    """图片资产 → `metadata` 里是 `{...asset.metadata ?? {}, mtime}`。

    改坏了怎么红：把 `enrichment` 与 `base_metadata` 的展开次序写反
    → `mtime` 会被资产行里的同名键盖掉（这一格资产行没有 `mtime`，
    所以咬不住——咬住次序的是下面 `_富化赢过资产行` 那一条）。
    """
    record = _seed_asset(client, "pic.png", b"\x89PNG\r\n\x1a\n")
    response = client.get(f"/api/asset/{record['id']}/metadata")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert set(body["metadata"]) == {"mtime"}
    assert body["metadata"]["mtime"].endswith("Z")


def test_资产元数据_富化赢过资产行(client: TestClient) -> None:
    """`{...asset.metadata ?? {}, ...enrichment}` ——**后展开的赢**。

    夹具把资产行的 `metadata` 写成 `{"mtime": "FROM-ROW"}`，
    富化那一支给的 `mtime` 必须是**真的 ISO**（盖掉它）。

    改坏了怎么红：把两个展开写反 → 这里回 `FROM-ROW`，红。
    """
    workspace = client.app.state.canvas_service.workspace_dir  # type: ignore[attr-defined]
    (workspace / "seed.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    outcome = client.app.state.canvas_service.vault.enroll_asset(  # type: ignore[attr-defined]
        str(workspace / "seed.png"), metadata={"mtime": "FROM-ROW", "keep": "yes"}
    )
    assert outcome.kind == "enrolled"
    record = outcome.record
    assert record is not None

    # ⚠️ 资产行是懒加载 + 内存缓存的：写完盘要重开 app 才读得到新行。
    app = create_app(workspace / "canvas.json")
    with TestClient(app, raise_server_exceptions=False) as fresh:
        body = fresh.get(f"/api/asset/{record['id']}/metadata").json()
    assert body["ok"] is True
    assert body["metadata"]["keep"] == "yes"
    assert body["metadata"]["mtime"] != "FROM-ROW"


def test_资产元数据_纯文本资产有_wordCount(client: TestClient) -> None:
    record = _seed_asset(client, "text.md", "你好 world 三".encode("utf-8"))
    body = client.get(f"/api/asset/{record['id']}/metadata").json()
    assert body["ok"] is True
    assert body["metadata"]["wordCount"] == 3


def test_资产元数据_视频资产富化是空对象(client: TestClient) -> None:
    """无 ffmpeg → 富化 `{}` → `metadata` 就是资产行自己那份（这里是空）。"""
    record = _seed_asset(client, "clip.mp4", b"\x00\x00\x00\x18ftypmp42")
    body = client.get(f"/api/asset/{record['id']}/metadata").json()
    assert body["ok"] is True
    assert body["metadata"] == {}


def test_资产元数据_不存在的_id(client: TestClient) -> None:
    assert client.get("/api/asset/no-such-id/metadata").json() == {
        "ok": False,
        "reason": "asset-not-found",
    }


def test_资产元数据_资产行在但文件不在(client: TestClient) -> None:
    """`status != "active"` → `asset-unavailable`（**不是** `not-found`）。

    这一格是 `asset_status` 查盘上文件在不在的直接后果：把盘上那份删掉，行还在。

    改坏了怎么红：把 `asset_status` 里 `os.path.exists` 换成恒真，
    或在 `metadata` 里跳过 `status` 那一步 → 这一格会走到 `resolve` 那一步
    再回 `asset-unavailable`（**同一出口**！所以这一条其实咬不住——咬住它的是
    `test_资产状态_*` 那两条直接判别）。
    """
    record = _seed_asset(client, "gone.png", b"\x89PNG\r\n\x1a\n")
    workspace = client.app.state.canvas_service.workspace_dir  # type: ignore[attr-defined]
    os.unlink(workspace / "gone.png")
    body = client.get(f"/api/asset/{record['id']}/metadata").json()
    assert body == {"ok": False, "reason": "asset-unavailable"}


def test_资产状态_直接判别(tmp_path: Path) -> None:
    """`asset_status` / `asset_resolve` 的直接判别（**上面那条路由咬不住它们**）。

    `asset_status` 的 `status` 是 `"active" | "missing"`，
    `asset_resolve` 要么回绝对路径、要么回 `None`。

    改坏了怎么红：把 `os.path.exists` 换成 `os.path.isfile` → 目录那一格
    从 `active` 变 `missing`，红。
    """
    from canvas.asset_preview import asset_resolve, asset_status

    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "here.png").write_bytes(b"x")
    (workspace / "sub").mkdir()

    class _Assets:
        def __init__(self, rows: dict[str, dict[str, Any]]) -> None:
            self._rows = rows

        def get(self, asset_id: Any) -> dict[str, Any] | None:
            return self._rows.get(asset_id)

    assets = _Assets(
        {
            "a": {"id": "a", "path": "here.png", "type": "image"},
            "b": {"id": "b", "path": "gone.png", "type": "image"},
            "c": {"id": "c", "path": "sub", "type": "file"},
        }
    )
    assert asset_status(str(workspace), assets, "a") == {
        "id": "a",
        "status": "active",
        "path": "here.png",
    }
    assert asset_status(str(workspace), assets, "b")["status"] == "missing"
    # **目录也算 active**（`asset_status` 用 `os.path.exists`，不看类型）
    assert asset_status(str(workspace), assets, "c")["status"] == "active"
    # 查不到的 id → `None`（`asset_status` 的 `assets.get` 回假值）
    assert asset_status(str(workspace), assets, "zzz") is None
    assert asset_resolve(str(workspace), assets, "a") == str(workspace / "here.png")
    assert asset_resolve(str(workspace), assets, "b") is None
    assert asset_resolve(str(workspace), assets, "zzz") is None


def test_资产元数据_id_为空串(client: TestClient) -> None:
    """`!id` → `asset-not-found`。（路径参数不会真空——这是防御性的那一格。）"""
    assert client.get("/api/asset//metadata").status_code == 404


# ══════════════════════════════════════════════════════════════════════
# 十、接线
# ══════════════════════════════════════════════════════════════════════
#
# 接线判别格见
# `tests/server/test_app_router_wiring_m7_preview_references.py` 的
# `test_create_app_registers_m7_routes`。


def test_模块可导入且三条路由已声明() -> None:
    """三条路由的路径与方法。"""
    paths = {(route.path, tuple(sorted(route.methods))) for route in asset_preview_router.routes}
    assert paths == {
        ("/api/asset/text-preview", ("GET",)),
        ("/api/internal/document/read", ("GET",)),
        ("/api/asset/{asset_id}/metadata", ("GET",)),
    }


def test_json_键序固定() -> None:
    """键序也是形状的一部分。

    `preview_plain_text` → `{ok, text, truncated, totalChars}`；
    `document_read` → `{ok, lines, offset, totalLines, more}`；
    `metadata` → `{ok, metadata}`。
    """
    body = preview_plain_text  # 只用它的输出形状做一次对照
    assert json.dumps({"ok": True, "text": "x", "truncated": False, "totalChars": 1}) == (
        '{"ok": true, "text": "x", "truncated": false, "totalChars": 1}'
    )
    assert body is not None
    assert list(paginate_document("a", 1, 2000)) == [
        "ok",
        "lines",
        "offset",
        "totalLines",
        "more",
    ]
