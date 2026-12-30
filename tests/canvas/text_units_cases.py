"""JS `String(value)` 的**跑出来的**输入表（`Array.prototype.join` 那一族）。

★★ 这张表和 `playback_pathname_cases.py` 同源：逐行转录自独立跑出的输出表
（`node` 脚本；生成脚本不入本仓）。**不是**照着语义推的 —— 这张表存在的唯一原因就是它抓出过一处推不出来的分歧：
数组元素里的 `null` / `undefined` 渲染成**空串**（join 的语义），而顶层 `String(null)`
是 `"null"`。

| 字段 | 是什么 |
|---|---|
| `ORACLE_NODE_VERSION` | 跑出这张表的 node 版本 |
| `ORACLE_BASE` | 写死的 base |
| `ARRAY_CASES` | `(数组, String(数组), 期望 pathname)` |
| `STANDALONE_CASES` | `(值, String(值), 期望 pathname)` —— 顶层那一支 |

⚠️ `None` 在这张表里对位 JS 的 `null`（Python 没有 `undefined`；join 对两者同处置，
这张表已覆盖）。
"""

from __future__ import annotations

from typing import Any

ORACLE_NODE_VERSION: str = "v24.12.0"
ORACLE_BASE: str = "http://stardust.local"

# 原始 JSON 里的 `undefined` 落到 Python 的 None（join 对 null / undefined 同处置）。
ARRAY_CASES: list[tuple[list[Any], str, str]] = [
    (["/files/a.mp4", "/files/b.mp4"], "/files/a.mp4,/files/b.mp4", "/files/a.mp4,/files/b.mp4"),
    ([], "", "/"),
    ([["/files/a.mp4"]], "/files/a.mp4", "/files/a.mp4"),
    ([[]], "", "/"),
    (["/files/a.mp4", None], "/files/a.mp4,", "/files/a.mp4,"),
    ([None, "/files/a.mp4"], ",/files/a.mp4", "/,/files/a.mp4"),
    ([None], "", "/"),
    (["/files/", 1], "/files/,1", "/files/,1"),
    ([True, "/files/a.mp4"], "true,/files/a.mp4", "/true,/files/a.mp4"),
]

# 顶层：`String(value)` —— **与数组元素那一支不同形**（null 是 "null" 不是 ""）。
STANDALONE_CASES: list[tuple[Any, str, str]] = [
    (None, "null", "/null"),
    (True, "true", "/true"),
    (False, "false", "/false"),
    (0, "0", "/0"),
]
