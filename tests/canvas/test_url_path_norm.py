r"""`canvas.url_path_norm` 的测试：`url_pathname` 与 `new URL(source, "http://stardust.local").pathname` 语义一致。

## 用例表怎样固化

用例表按标准 URL 解析语义逐条固化：`PATHNAME_CASES` 166 条／`DUPLICATE_QUERY_CASES` 4 条／
`ARRAY_CASES` 9 条／`STANDALONE_CASES` 4 条（分别来自 `playback_pathname_cases` 与
`text_units_cases`）；不从实现反推。

## 为什么这层值得单开一份测试

`url_pathname` 的输出**直接决定路由走哪一支**（`/files/` → 去工作区取文件、
`/files/id/` → 去资产库查、其余 → 400），所以它每错一格，用户看到的是另一个结局
（该播的 400、该 400 的去读盘）。166 行里每一行都对应一个实际的播放地址输入。
"""

from __future__ import annotations

from typing import Any

import pytest

from canvas.url_path_norm import InvalidUrlError, to_string, url_pathname
from text_units_cases import ARRAY_CASES, STANDALONE_CASES
from playback_pathname_cases import (
    ORACLE_BASE,
    DUPLICATE_QUERY_CASES,
    PATHNAME_CASES,
)

# ⚠️ 上面三行**平级 import**（不是 `from tests.canvas.…`）：本仓库 `tests/` 下没有
# `conftest.py` 也没有 `__init__.py`，pytest 的 prepend 导入模式把**本文件所在目录**
# 插进 `sys.path`，同目录的 `*_cases.py` 因此直接可见（与 `tests/canvas/
# test_video_stream_service.py` 借 `video_stream_support` 同一条路）。


def _pathname_or_raises(value: Any) -> str | None:
    """跑一次，抛了返回 `None`（表的约定：`None` == 期望 `new URL` 抛 ⇒ 400）。"""
    try:
        return url_pathname(value)
    except InvalidUrlError:
        return None


# ── 总表：166 行，逐行断言 ────────────────────────────────────────────────


@pytest.mark.parametrize(("source", "expected"), PATHNAME_CASES)
def test_总表逐行对位(source: str, expected: str | None) -> None:
    """每一行的期望值都由 node 执行 `new URL` 产生（见模块 docstring 的表）。

    `expected is None` 那 7 行是**会让 `new URL` 抛异常**的输入（`//`、`http://`、
    `http://exa mple.com/…`、`http://example.com:abc/…`、`http://[`、`http://[::1/…`、
    `//us er/…`）—— 路由的 `except PlaybackInvalidSourceError` 把它们收成 400
    `Invalid video playback source`。
    """
    assert _pathname_or_raises(source) == expected


def test_总表规模没缩水() -> None:
    """防"表被删瘦后测试仍然通过"：166 行 / 7 行抛，是从输出表里数出来的数。"""
    assert len(PATHNAME_CASES) == 166
    assert sum(1 for _, expected in PATHNAME_CASES if expected is None) == 7


# ── 重复查询键：查询解析结果是数组，`new URL` 先 ToString ─────────────────────


@pytest.mark.parametrize(("sources", "expected"), DUPLICATE_QUERY_CASES)
def test_重复查询键按JS数组语义先拼成一条(sources: list[str], expected: str) -> None:
    """`?source=a&source=b` 的查询解析结果是**数组**，`new URL` 收到的是 `"a,b"`。

    `pathname_oracle.cjs` 的 `DUPES` 段给出：`["/files/a.mp4","/files/b.mp4"]`
    → `"/files/a.mp4,/files/b.mp4"`。这一格**不是**边角料：不按数组处置就会拼出
    Python 形状（`['/files/a.mp4', …]`）→ 一路变成 400，而 `new URL` 的判据是"去工作区取一个
    叫 `a.mp4,/files/b.mp4` 的文件"→ 404。
    """
    assert url_pathname(sources) == expected


# ── `String(value)` 的两条支路 ───────────────────────────────────────────


@pytest.mark.parametrize(("value", "expected_text", "expected"), ARRAY_CASES)
def test_String对数组走join_元素里的空值渲染成空串(
    value: list[Any], expected_text: str, expected: str
) -> None:
    """★ 这一组专门钉住一处**推不出来**的分歧（见 `text_units_cases` 的模块 docstring）。

    `[null, "/files/a.mp4"]` 的 `String()` 是 `",/files/a.mp4"`（join 把 null 写成空），
    不是 `"null,/files/a.mp4"`。`expected_text` 是 `String(v)` 本身的值，
    钉住它是为了让"本实现拼出来的中间串"与"JS 拼出来的中间串"也完全一致
    —— 只对最终 pathname 的话，两处错误有可能互相抵消。
    """
    assert to_string(value) == expected_text
    assert url_pathname(value) == expected


@pytest.mark.parametrize(("value", "expected_text", "expected"), STANDALONE_CASES)
def test_String顶层那一支_null是null不是空串(
    value: Any, expected_text: str, expected: str
) -> None:
    """顶层 `String(null)` === `"null"` —— **与数组元素那一支不同形**。

    ⚠️ 这条路由碰不到这一支（`?source` 只可能是字符串或数组，且 `if (!source)`
    先把空值挡了）。留着是因为 `to_string` 是通用的字符串化实现；
    这两条支路分叉正是最容易被"顺手合并成一个 `str()`"合并掉的地方。
    """
    assert to_string(value) == expected_text
    assert url_pathname(value) == expected


# ── base 是写死的：这一格单独钉一下，防"通用化"顺手改坏 ────────────────────


def test_base是写死的stardust_local() -> None:
    """`url_pathname` 的 base 是**字面量** `http://stardust.local`。

    Why 值得一条用例：本模块只服务这一处调用，base 的属性（scheme = 特殊、pathname = `/`）
    已经被钉进实现（`BASE_SCHEME` / `_BASE_PATH_IS_EMPTY`）。哪天有人把它"通用化"成
    可传 base，这一格会红 —— 那正是需要重新生成输出表的时刻（166 行全绑在这个 base 上）。
    """
    assert ORACLE_BASE == "http://stardust.local"
    # base 的 pathname 是 `/`：空相对路径解析出来也是 `/`（输出表里 `""` / `" "` / `"?"` 三行）。
    assert url_pathname("") == "/"


def test_base是特殊scheme_所以反斜杠算分隔符() -> None:
    """`\\files\\a.mp4` → `/files/a.mp4`（输出表里的一行）。

    Why 单拎出来：这一格是"特殊 scheme 把 `\\` 当 `/`"的直接后果，而它决定了
    Windows 风格的路径**能不能**命中 `/files/` 那一支。普通的 `urllib.parse`
    在这里给出 `\\files\\a.mp4`。
    """
    assert url_pathname("\\files\\a.mp4") == "/files/a.mp4"


def test_scheme与base相同时走相对而不是authority() -> None:
    """★ 一位之差的两条路（输出表里 `http:files/a.mp4` 与 `https:files/a.mp4` 相邻两行）。

    ```
    http:files/a.mp4   → /files/a.mp4    （scheme == base 的 scheme ⇒ relative）
    https:files/a.mp4  → /a.mp4          （≠ ⇒ authority，`files` 被当成主机吃掉）
    ```

    漏掉这条分支，`http:files/x.mp4` 会从"取工作区的 x.mp4"变成 400
    「不是本地文件路由」。断言的是**两条固定期望值**，不是直觉推断的形状。
    """
    assert url_pathname("http:files/a.mp4") == "/files/a.mp4"
    assert url_pathname("https:files/a.mp4") == "/a.mp4"
