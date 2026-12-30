"""网关遥测：一行 `__STARDUST_TELEMETRY__` 前缀的 **stderr** 记录。

本模块是这条行协议的 Python 实现：`emit_gateway_telemetry` 写行，
`non_negative_rounded_count` 供画布恢复事件取非负整数。

## 为什么这一行值得一个模块

它**不是日志**，是一条**被结构化消费的**行协议：`TELEMETRY_PREFIX` 是为了让
**父进程**（网关是被 spawn 出来的子进程）能从子进程的 stderr 里把事件挑出来
（协议要求：*"Child output is line-delimited; never let an error stack split an event."*）。
所以三处都必须严格对齐：

1. **前缀** `__STARDUST_TELEMETRY__ `（一个空格分隔）；
2. **一行**——`errorMessage` 里的换行先被替换成空格，
   否则一条带栈的遥测会被下游当成事件 + 若干垃圾行；
3. `errorMessage` 被截断到 500——**按 UTF-16 码元**计长，
   所以走 `text_units.slice_text`，不是 Python 的切片。

## 键序

`{v, component, timestamp, ...event, errorMessage}`——`errorMessage` **恒在最后**，
且**值为 `undefined` 时那一键整个不出现**（`JSON.stringify` 丢掉 undefined 值的键）。
`attrs` 里的次序是 `result` → `preservedCandidateNodes` → `preservedCandidateEdges`。

## `Number()` 那一层：**共用一份**（欠账清理②）

三处 `Math.max(0, Math.round(Number(x) || 0))` 走的是 JS 的 `Number()` 语义。

本模块的 `_js_number` 之前是 **`server/app.py` 里那份的同义复制**（当时的记录写着
"那个文件本轮不许改，也不宜反向 import——`app.py` 将来要 include 本路由，会成环"）。
**那一份漂了**：后来给 `app.py` 补了 `0b`/`0o` 前缀与十进制形状闸，本模块这份
没跟着改，核过十格里有六格与 JS 的 `Number()` 不符（`-0x1f` → -31、`1_000` → 1000、`inf` → inf、
`0b10`/`0o17` → `None`）——**"行为一致是巧合"这句话在这里当场兑现了**。

现在规则住在叶子模块 `canvas/number_parse.py`（它只 import `value_semantics.trim_text`，
**不成环**——原来的"成环"担心是对 `server.app` 的，不是对这个模块的），
三处端口共用它。本模块的 `_js_number` 只剩一层薄壳（留住名字，调用点不动）。
"""

from __future__ import annotations

import json
import logging
import math
import re
import sys
from datetime import datetime, timezone
from typing import Any, Mapping

from canvas.number_parse import parse_number
from canvas.text_units import slice_text
from canvas.node_size import js_round

logger = logging.getLogger(__name__)

_NEWLINE_RE = re.compile(r"\r?\n")

TELEMETRY_PREFIX = "__STARDUST_TELEMETRY__"

# `slice(0, 500)` 的 500：按 UTF-16 码元计。
TELEMETRY_ERROR_MESSAGE_LIMIT = 500

TELEMETRY_COMPONENT = "gateway"
TELEMETRY_VERSION = 1

# 编码失败时的那一条兜底——**写成一行定死的字面量**，
# 不拼任何变量：它出现的时候，拼字符串这件事本身可能就是坏的。
TELEMETRY_ENCODE_FAILED_LINE = (
    '{"component":"gateway","event":"telemetry_encode_failed","severity":"warn"}'
)

# 画布恢复事件的事件名与两档严重度。
CANVAS_RECOVERY_EVENT = "canvas_last_good_recovery_result"
CANVAS_RECOVERY_SEVERITY_OK = "info"
CANVAS_RECOVERY_SEVERITY_FAILED = "error"

def _js_number(value: Any) -> float | None:
    """JS 的 `Number(value)`；转不出来回 `None`（= `NaN`）。

    ⚠️ **本函数是 `canvas/number_parse.py::parse_number` 的薄壳**（欠账清理②）：
    这里之前自己写着一份（见模块头"那一份漂了"），与 `server/app.py` 那份**同义**，
    但补 `0b`/`0o` 前缀之后**没有跟着改**——真跑十格里有六格与 JS 的
    `Number()` 不符：

    | 输入 | JS `Number()` | 本模块旧那份 |
    |---|---|---|
    | `"0b10"` / `"0o17"` | `2` / `15` | `None` |
    | `"-0x1f"` | `NaN` | **`-31.0`**（旧那句 `sign * int(body, 16)`） |
    | `"1_000"` | `NaN` | **`1000.0`**（PEP 515 的下划线） |
    | `"inf"` | `NaN` | **`inf`** |

    现在三处端口（本模块 / `server/app.py` / 算术那一侧的 `group_ops._js_to_number`）
    问的是**同一个函数**，`tests/canvas/test_number_parse_shared_rule.py` 钉着。
    """
    return parse_number(value)


def non_negative_rounded_count(value: Any) -> int:
    """`Math.max(0, Math.round(Number(value) || 0))` 的 Python 实现。

    三步各有各的坑，缺一步都会得到别的数：

    - `Number(x) || 0`：`NaN` 与 `0` 都落 0（JS 的 `||` 判真值，`NaN` 为假）；
    - `Math.round`：**半值向上**，不是 Python 的银行家舍入；
    - `Math.max(0, …)`：负数夹到 0（`-3.5` → `Math.round` 得 `-3` → `0`）。
    """
    number = _js_number(value)
    if number is None or not math.isfinite(number):
        return 0
    return max(0, js_round(number))


def emit_gateway_telemetry(event: Mapping[str, Any], *, stream: Any = None) -> None:
    """把一条事件写成**一行 stderr**。

    `stream` 只在测试里给（默认 `sys.stderr`）——这一行必须与真日志**同一条流**，
    因为下游读的就是那条流；给它换个 logger 就等于把事件藏起来了。

    Why `logger` 只在编码失败时用：成功那一路是**行协议**，不是给人读的日志；
    走 logging 会被加上时间戳与级别前缀，`TELEMETRY_PREFIX` 就不再是行首了。
    """
    payload: dict[str, Any] = {
        "v": TELEMETRY_VERSION,
        "component": TELEMETRY_COMPONENT,
        "timestamp": _now_iso(),
        **event,
    }
    raw_error = event.get("errorMessage")
    if raw_error is not None:
        # `String.prototype.replace(/\r?\n/g, " ")` 之后 `slice(0, 500)`。
        # 先替换再截断——顺序反了会把一个换行留在最后 500 个码元里，
        # 那一行就会被下游切成两行。
        collapsed = _NEWLINE_RE.sub(" ", raw_error if isinstance(raw_error, str) else str(raw_error))
        payload["errorMessage"] = slice_text(collapsed, 0, TELEMETRY_ERROR_MESSAGE_LIMIT)
    target = sys.stderr if stream is None else stream
    try:
        line = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        target.write(f"{TELEMETRY_PREFIX} {line}\n")
    except Exception:  # noqa: BLE001 — 遥测不许把调用方拖垮
        logger.error("gateway telemetry encode failed", exc_info=True)
        target.write(f"{TELEMETRY_PREFIX} {TELEMETRY_ENCODE_FAILED_LINE}\n")


def _now_iso() -> str:
    """`new Date().toISOString()`：`2026-09-20T12:34:56.789Z`。

    与 `media_node._now_iso` 同一形状——**遥测的时间戳与资产的 createdAt 长得一样**，
    下游那条行协议解析器按 ISO 读它。用 `isoformat()` 的默认形状会多出
    `+00:00` 与 6 位微秒，那是另一个串。
    """
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )
