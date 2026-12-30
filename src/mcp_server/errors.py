"""路由错误 → 工具错误文本（**不裸抛崩会话**）。

## 契约

画布路由的错误体是 `{code, message}`（工程规范第 3 条：这个形状
到最后一格，`server/http_errors.py::error_response` 与全局兜底都遵守它）。MCP 这一侧
把它翻成一句 agent 读得懂的话，**并且保留 `code`**：

```
Error: <message> (code: <CODE>, status: <N>)
```

`code` 必须在——它对 agent 是"能不能重试、换什么参数"的分流依据；我们多给
一个码是**刻意的**增量。
没有码（框架级 404/405 之类）时省掉那一段，但不许省掉状态码。

## 为什么工具**不抛**出去

MCP 的一次 `tools` 的 `call` 崩成协议级错误，会话就断了：agent 看不到"为什么"，
只会看到一个传输层异常。工具层的**每一个**工具都先捕获错误、再把错误当结果返回
——错误是**工具的结果**（`isError: true`），不是协议事件。本模块按这个形状处理。

网络层失败（连不上、超时）同样落到这里：`CanvasServerUnreachableError`，
文案里点名基址——"服务器没起"与"路由拒绝了我"是两种处置，agent 得能分开。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Final

from mcp_server.text_norm import ascii_trim

# 错误文本的前缀（后面接 message 文本，agent 读得懂、也方便 grep）。
ERROR_PREFIX: Final = "Error: "

# 错误体里 message 缺位时的兜底句（路由体不合契约时不许静默给一句空话）。
MISSING_MESSAGE_FALLBACK: Final = "the canvas route returned an error body without a message"


@dataclass(frozen=True)
class ErrorBodyDetails:
    """一个路由错误体的白名单视图（P-57）。

    旧两键 `(code, message)` 是既有契约；三格结构化字段**只增**：
    `retryable`（bool）、`upstream_status`（int，非 bool）、`upstream_code`（统一字符串）。
    白名单的意义：路由体是外部输入，多余键/错类型一律当"没给"。
    """

    code: str | None
    message: str
    retryable: bool | None = None
    upstream_status: int | None = None
    upstream_code: str | None = None


def parse_error_details(status_code: int, raw_text: str) -> ErrorBodyDetails:
    """把路由错误体解成**白名单**结构（旧的 `parse_error_body` 走本函数）。

    三条防御与旧口径一致（非 JSON/非对象/缺 message），另加三格类型白名单：
    - `retryable` 只认 `bool`（`1`/`"true"` 一律不认）；
    - `upstream_status` 只认 `int` 且**非 bool**；
    - `upstream_code` 接受 `str`/`int`（int → str），空串/bool/其它 → `None`。
    """
    # 这是**我们自己的** HTTP 响应体解析（没有要对应的外部语义），按 ASCII 空白去两端。
    stripped = ascii_trim(raw_text)
    if stripped == "":
        return ErrorBodyDetails(None, f"HTTP {status_code} with an empty body")
    try:
        payload: Any = json.loads(stripped)
    except (ValueError, RecursionError):
        # `ValueError` 盖住 JSONDecodeError；超长整数字面量也是 ValueError。
        return ErrorBodyDetails(None, f"HTTP {status_code}: {_preview(stripped)}")
    if not isinstance(payload, dict):
        return ErrorBodyDetails(None, f"HTTP {status_code}: {_preview(stripped)}")
    code = payload.get("code")
    message = payload.get("message")
    resolved_code = code if isinstance(code, str) and code != "" else None
    if isinstance(message, str) and message != "":
        # message 是**字符串**（不是对象）：路由这一层契约就是人话，
        # 不把 `str(dict)` 那种 Python 字面量塞进给 agent 的文案里。
        resolved_message = message
    else:
        resolved_message = MISSING_MESSAGE_FALLBACK
    return ErrorBodyDetails(
        code=resolved_code,
        message=resolved_message,
        retryable=_whitelisted_retryable(payload.get("retryable")),
        upstream_status=_whitelisted_upstream_status(payload.get("upstream_status")),
        upstream_code=_whitelisted_upstream_code(payload.get("upstream_code")),
    )


def parse_error_body(status_code: int, raw_text: str) -> tuple[str | None, str]:
    """把路由的错误体解成 `(code, message)`。

    ★ 签名与返回值**一个字不破**（P-57）：结构化三键请走 `parse_error_details`。

    三条防御（工程规范第 5/6 条——外部输入先校验再处理）：

    - body 不是 JSON / 不是对象 → `code` 为 `None`、message 用**原始响应文本**
      （截断到 `RAW_BODY_PREVIEW_CHARS`）——排障时那截文本是唯一线索，丢掉它等于静默；
    - 是对象但 `message` 不是字符串 → 同上（`code` 仍取得到就取）；
    - 是对象但连 `code` 也不是字符串 → `code` 为 `None`。
    """
    details = parse_error_details(status_code, raw_text)
    return details.code, details.message


def _whitelisted_retryable(value: Any) -> bool | None:
    """只认真正的 bool；`1`/`0`/`"true"` 都是"没给"（Python 的 bool 是 int 子类，用 `is`）。"""
    return value if isinstance(value, bool) else None


def _whitelisted_upstream_status(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _whitelisted_upstream_code(value: Any) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str) and value != "":
        return value
    return None


def _preview(text: str, limit: int = 200) -> str:
    """把一段原始文本截成可放进错误文案的一行（超长截断并标出来）。"""
    collapsed = " ".join(text.split())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[:limit] + "…"


class CanvasRouteError(Exception):
    """画布路由回了一个 4xx/5xx。

    `status_code` / `code` / `message` 三样都留着：`describe()` 拼给 agent 看，
    用例则逐样断言（只看状态码会让"理由是错的而用例照样绿"）。

    P-57 起另带三格结构化信息（缺省 `None`）：`retryable` / `upstream_status` /
    `upstream_code`。它们**不进 `describe()`**（旧文案一字不破），由工具层决定
    要不要放进失败体。
    """

    def __init__(
        self,
        *,
        status_code: int,
        code: str | None,
        message: str,
        retryable: bool | None = None,
        upstream_status: int | None = None,
        upstream_code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.retryable = retryable
        self.upstream_status = upstream_status
        self.upstream_code = upstream_code

    def describe(self) -> str:
        """给 agent 的那一句：`<message> (code: <CODE>, status: <N>)`。"""
        parts = [f"status: {self.status_code}"]
        if self.code is not None:
            parts.insert(0, f"code: {self.code}")
        return f"{self.message} ({', '.join(parts)})"


class CanvasServerUnreachableError(Exception):
    """连不上画布网关（连接被拒 / 超时 / DNS）。

    **与 `CanvasRouteError` 分开**：那一种是"服务器在、它拒绝了你"，这一种是
    "服务器不在"。两者的下一步完全不同（改参数 vs 起服务），文案里必须分得开。
    """

    def __init__(self, *, base_url: str, detail: str) -> None:
        super().__init__(detail)
        self.base_url = base_url
        self.detail = detail

    def describe(self) -> str:
        return f"the canvas server at {self.base_url} could not be reached: {self.detail}"


class CanvasResponseShapeError(Exception):
    """服务器回了 2xx，但响应体不是工具期待的形状。

    Why 单列一类：这是**契约破裂**（对面是本仓的网关，形状本该是约定的），
    混进"路由拒绝"里会让 agent 去调参数，而真正要做的是看一眼网关。
    """

    def __init__(self, *, context: str, detail: str) -> None:
        super().__init__(detail)
        self.context = context
        self.detail = detail

    def describe(self) -> str:
        return f"unexpected canvas response shape in {self.context}: {self.detail}"


__all__ = [
    "CanvasResponseShapeError",
    "CanvasRouteError",
    "CanvasServerUnreachableError",
    "ERROR_PREFIX",
    "ErrorBodyDetails",
    "MISSING_MESSAGE_FALLBACK",
    "parse_error_body",
    "parse_error_details",
]
