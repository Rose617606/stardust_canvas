"""请求追踪号（链E·可观测性包 第二笔）。

## 这一件补的是什么

"出事时你手上有什么"的第一个问题就是**"哪一次请求"**。在这之前，日志每一行都长得一样：
用户截一张报错图回来，没有人在几千行里指得出"就是那一次"。本文件给每个 HTTP 请求发一个号，
并让它同时在**两处**出现：

| 去哪 | 形状 | 谁看 |
|---|---|---|
| 日志每一行 | `[req:<号>]`（`logging_setup.LOG_FORMAT` 里那一格） | 排障的人 grep |
| 响应头 | `X-Request-Id: <号>` | 用户/前端——报错时"把屏幕上那个号告诉我们"就行 |

号由本模块发；日志侧只**读**（`logging_setup.RequestIdFilter` 从 `REQUEST_ID_VAR` 取、
没有请求上下文时填 `-`）。方向只能是"高层 import 低层那个 Var"，反向就成环。

## 号从哪来：客户端给就照旧用、不给就自己发

请求入口的规矩是 `requestId = 客户端给的 x-request-id 或现发一个`；
头名就是它的线上名字（HTTP 头名大小写不敏感）。客户端给过号就照旧用那个号——
调用方重试时把多次请求绑在同一个号上，日志就能串成一条线。

**客户端给的号先校验再收**——长度与字符集都在 `accept_request_id` 里挡。理由是全局工程
规范第 6 条（外部输入先校验再处理）：这个值会原样进日志每一行、还会被贴进工单，一个带
`\\n` 的头就能伪造出一行假日志（日志注入）。

**响应头回写号是我们的延伸**：用户看得见的那一半靠它（报错时"把屏幕上那个号
告诉我们"就行）。

## 三条判据（各自都有理由，别改）

1. **必须排在 body 限额那层之外**（★ **不是"绝对最外层"**：`entry.py` 的
   `_StripCanvasApiPrefix` 在 `create_app` **之后**挂、比本文件更外，但只改 path、不短路）：body
   限额那条中间件（`server/app.py` 的 `limit_body_size`）会**直接 return 413**、不再往下走。
   挂在它里面，413 那条响应就出不了号（"请求被拒"正是用户最可能来问的一格）；`app.add_middleware`
   同样是**后挂的在外层**（往 `user_middleware` 头部插）⇒ 调用点落在 body 限额**之后**。
2. **号走上下文变量、`finally` 复位，且复位必须在整条响应发完之后**：日志调用散在全仓 143 处
   `getLogger`，唯一"不改调用点就把号带进每一行"的载体就是 `REQUEST_ID_VAR`；而号是
   "这一次请求"的——漏复位＝下一个请求的行顶着上一个的号，并发下还会串号，排障时比没有号更坏。
   ★ 复位点不能放在"路由返回之后、协议层写 access 行之前"（那正是 `BaseHTTPMiddleware` 的形态，
   见下面「access 行也要带号」一节）。
3. **客户端给的号要校验**（见上）。

## 有意**不加号**的那一格：304（不是漏，是有意不加）

**304 不挂 `X-Request-Id`**。304 是"没变"的缓存路径：那一跳在线的头**恰好四根**
（Accept-Ranges／Cache-Control／Last-Modified／ETag，条件请求那一族）——多挂一根就是
改动这条缓存路径的可观测形状，而它**不是给人排障的路径**；这一跳的服务端日志照旧带号，
关联不受影响。
**咬它的牙齿在** `tests/server/test_media_files_conditional.py` 的
`test_if_none_match_hit_is_304`（那句 `set(response.headers) == {四根}` 钉的就是这个
形状）：去掉这个豁免，那条当场红。

## access 行也要带号（改契约）

**旧契约**（第一版）：uvicorn access 行"机制上带不上号"，只能是 `[req:-]`。
理由是 `BaseHTTPMiddleware.__call__` 在 `dispatch_func(...)` 返回**之后**才
`await response(scope, …, send)`（`starlette/middleware/base.py`），而 access 行是协议层在
`send(http.response.start)` 里打的（`uvicorn/protocols/http/httptools_impl.py` 的
`RequestResponseCycle.send`）⇒ 我们的 `finally: reset` 比它早一步。

**日志审计推翻了这个取舍**：画布 409/428 与 FastAPI 校验 422 的**应用日志 0 行**，
唯一留痕的 access 行又是 `[req:-]` ⇒ 用户拿响应头的号去日志里 grep，**一行都找不到**——
这比不给号更糟（它让人以为能查）。新契约因此改成：

* 本中间件是**手写 ASGI 中间件**（不是 `BaseHTTPMiddleware`）：自己包 `send`，在
  `http.response.start` 那一格补 `X-Request-Id`，并把 `REQUEST_ID_VAR.reset(...)` 放到
  `await self.app(...)` **之后**——也就是整条响应发完之后。协议层写 access 行时上下文变量
  还在，号就落得进去。
* 于是**凡经过本文件的响应**（正常路径的 200／4xx／5xx，含应用兜底 500）的 access 行都能用
  响应头的号 grep 到；4xx 不必在每个抛点各补一条日志。★ **例外有两格，都记录在下面那节**：
  ① 中间件自身抛错（响应由最外层 `ServerErrorMiddleware` 产出，不经本文件包装）；
  ② 304（按既有形状**不挂** `X-Request-Id`，没有"响应头的号"可对，但服务端日志照旧带号）。
  `server/http_errors.py` 的 4xx **仍然不记 error 级**——旧契约那一半
  （"被拒不是故障"）不动，见 `tests/server/test_http_errors.py` 的
  `test_被拒的四条不记_error_只记_500`。
* 咬它的是 `tests/server/test_request_trace.py` 的
  `test_真起服务_uvicorn的行也落进文件`：真起 uvicorn，发 200／428／422，access 行与响应头
  必须同号。把本文件换回 `BaseHTTPMiddleware` 形态，断言当场红。

## 剩下一处**带不上号**的地方（核对记录，别当 bug 修）

* **中间件自己抛错那一格**（★ 核对）：本文件在 `await self.app(...)` 的 `finally` 里
  复位；异常穿出本文件后由最外层的 `ServerErrorMiddleware` 产出响应（Starlette 默认纯文本 500），
  那条响应的 `send` 不经过本文件的包装 ⇒ **没有**这个头。**不动它**：那一格本来就是
  `server/app.py` 的 B-5 记录过的缺口（"中间件自身抛错"落默认纯文本 500），属另一笔；
  路由里的异常不在此列——那些走内层的 `ExceptionMiddleware`，兜底响应照样带号
  （`test_create_app_兜底500也带号` 钉着）。
"""

from __future__ import annotations

import logging
import re
import secrets
from typing import Final

from fastapi import FastAPI, status
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from server.logging_setup import REQUEST_ID_VAR

logger = logging.getLogger(__name__)

# 响应头名：**线上名字**，用户报错时"屏幕上那个号"就是它（HTTP 头名大小写不敏感）。
REQUEST_ID_HEADER: Final = "X-Request-Id"

# 自己生成的号的长短：`secrets.token_hex(8)` → 16 个十六进制字符（64 bit 随机）。
# Why secrets 不是 random：这个号会出现在响应头里，可预测的号等于让客户端猜别人的号。
# Why 不是 uuid4：它要进日志每一行、还要被用户念出来/贴进工单，短一半更好认也更好 grep。
REQUEST_ID_BYTES: Final = 8

# 客户端能照旧用的号：**外部输入**的判据（长度上限 ＋ 字符集，见模块 docstring 的判据 3）。
# 字符集只留"进日志不会坏事"的那几样：字母数字与 `._-`（UUID／hex／`req-…` 一族都覆盖得到）；
# 换行、控制字符、空格、非 ASCII 一律拒——它们要么能伪造出一行假日志，要么让 grep 变得不可靠。
REQUEST_ID_MAX_LENGTH: Final = 128
_REQUEST_ID_PATTERN: Final = re.compile(
    rf"^[A-Za-z0-9._-]{{1,{REQUEST_ID_MAX_LENGTH}}}$"
)

# 拒掉一个客户端给的号时留的那条痕（**不静默**；只报长度、不回显内容——那个内容正是
# 不可信的输入，回显它等于把脏东西原样抄进日志）。
REJECTED_REQUEST_ID_MESSAGE: Final = "ignoring an unusable %s header (length %d); minting our own"

# ASGI 线上形态（协议字面量，抽成常量：它们不是"随便一个字符串"）。
_HTTP_SCOPE: Final = "http"
_RESPONSE_START: Final = "http.response.start"
# ASGI 要求头名小写字节；`X-Request-Id` 大小写不敏感，线上比对用它的小写形态。
_REQUEST_ID_HEADER_BYTES: Final = REQUEST_ID_HEADER.lower().encode("ascii")


def generate_request_id() -> str:
    """发一个新号（`secrets.token_hex(REQUEST_ID_BYTES)` 那一句有名字了）。"""
    return secrets.token_hex(REQUEST_ID_BYTES)


def accept_request_id(raw: str | None) -> str | None:
    """客户端给的号 → **可照旧用就原样返回，否则 `None`**（判据：长度与字符集）。

    为什么单独成函数：它是外部输入的**唯一**入口门，值得被单独测（用例直接喂一串形态，
    不必每个形态都绕一遍 HTTP）。
    """
    if raw is None:
        return None
    # 正则同时管住长度与字符集（`{1,128}` 那个上界与 `REQUEST_ID_MAX_LENGTH` 同源）。
    if _REQUEST_ID_PATTERN.fullmatch(raw) is None:
        return None
    return raw


def _request_id_from_scope(scope: Scope) -> str | None:
    """从 ASGI scope 的头表里取客户端给的号（**第一根**，与 Starlette `Headers.get` 同口径）。

    Why 手写而不是构造 `Request(scope).headers`：本文件是 ASGI 中间件，读一根头不值得再包
    一层 Starlette 请求；scope 里的头名已经是小写字节，直接比对最省。值用 latin-1 解
    （对任意字节 1:1 可逆）；它合不合法由 `accept_request_id` 判，不在这里放宽。
    """
    for name, value in scope.get("headers", ()):
        if name.lower() == _REQUEST_ID_HEADER_BYTES:
            return value.decode("latin-1")
    return None


class _RequestTrace:
    """每请求一个号的 ASGI 中间件（**手写**，见模块 docstring「access 行也要带号」）。

    Why 不用 `BaseHTTPMiddleware`：它把 `dispatch` 与"真正把响应写出去"分成两步，
    `finally: reset` 落在两步之间 ⇒ 协议层随后写 access 行时号已复位成 `-`。
    手写这一层能把 reset 放到 `await self.app(...)` 之后（整条响应发完），access 行才
    拿得到号。其余行为不变：413 短路照样带号、304 照样不加头、兜底 500 照样带号。
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != _HTTP_SCOPE:
            # WS 握手那条链不在本笔范围内：原样放行（与第一版 `@app.middleware("http")` 同口径）。
            await self.app(scope, receive, send)
            return

        raw = _request_id_from_scope(scope)
        request_id = accept_request_id(raw)
        if request_id is None:
            if raw is not None:
                # 客户端确实给了、只是不能用——留痕（长度而已，不回显内容）。
                logger.debug(REJECTED_REQUEST_ID_MESSAGE, REQUEST_ID_HEADER, len(raw))
            request_id = generate_request_id()
        header_value = request_id.encode("ascii")

        async def send_with_request_id(message: Message) -> None:
            if (
                message["type"] == _RESPONSE_START
                and message["status"] != status.HTTP_304_NOT_MODIFIED
            ):
                # 304 例外：那一跳一根头都不多挂（判据见模块 docstring「304」一节），
                # 多挂一根就是改动缓存路径的可观测形状；服务端日志照旧带号，关联不受影响。
                # 其余响应：先摘掉下游可能已经写上的同名头（与 `response.headers[...] =`
                # 的"覆盖"语义一致），再补我们这一根——不制造重复头。
                headers = [
                    (name, value)
                    for name, value in message.get("headers", [])
                    if name.lower() != _REQUEST_ID_HEADER_BYTES
                ]
                headers.append((_REQUEST_ID_HEADER_BYTES, header_value))
                message["headers"] = headers
            await send(message)

        # 设号 → 下游（含路由与服务）打的每一行都带它。手写中间件与下游在同一个任务里，
        # 上下文变量天然可见；协议层写 access 行的那一跳也在 `send_with_request_id` 内，
        # 所以那一行同样带号（旧 `BaseHTTPMiddleware` 形态带不上的正是这一格）。
        token = REQUEST_ID_VAR.set(request_id)
        try:
            await self.app(scope, receive, send_with_request_id)
        finally:
            # ★ 复位：号是"这一次请求"的。复位点必须在**整条响应发完之后**——提前到
            #   dispatch 返回那一刻，协议层的 access 行就会落到 `-`（审计
            #   核对的正是这个形状）。漏复位则下一个请求顶着上一个的号。
            REQUEST_ID_VAR.reset(token)


def install_request_trace(app: FastAPI) -> None:
    """给 app 挂上"每请求一个号"的中间件（**调用点必须在 body 限额那段之后**，见下）。

    Why 排在 body 限额那层之外（**不是"绝对最外层"**：`entry.py` 的
    `_StripCanvasApiPrefix` 在 `create_app` **之后**挂、比本文件更外，但只改 path、不短路）：
    `server/app.py` 的 `limit_body_size` 会在超限时**直接 return 413**（短路，不再往下走），
    排在里面的话，413 那条响应就出不了号——"请求被拒"恰恰是用户最可能来问的一格。
    `app.add_middleware` 同样是**后挂的在外层**（往 `user_middleware` 头部插）⇒ 调用点
    落在 body 限额之后；`test_create_app_413短路响应也带号`（本文件那条用例）钉着它。

    只吃 http scope：非 http 原样放行（WS 握手那条链不在本笔范围内）。
    """
    app.add_middleware(_RequestTrace)


__all__ = [
    "REQUEST_ID_BYTES",
    "REQUEST_ID_HEADER",
    "REQUEST_ID_MAX_LENGTH",
    "accept_request_id",
    "generate_request_id",
    "install_request_trace",
]
