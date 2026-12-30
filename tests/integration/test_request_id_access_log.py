"""真机装配下：**uvicorn.access 行必须带响应头回写的那个请求号**。

## 这一条补的是哪个洞

`tests/server/test_request_trace.py::test_真起服务_uvicorn的行也落进文件`
起的是 `_probe_app()`——**`create_app` 那一层**的形状，没有 `entry.main` 的
`install_web_serving` 装配。真机（`entry.main`）多挂的那一层是
`server/entry.py` 的 `install_web_serving` 里 `_StripCanvasApiPrefix`——**纯 ASGI**
（不是 `@app.middleware("http")`），**挂在追踪中间件外面**。

**旧形态（`@app.middleware("http")` ＝ `BaseHTTPMiddleware`）的病**：
`BaseHTTPMiddleware.__call__` 用
`task_group.start_soon(coro)` 把下游 app 丢进 **anyio 子任务**（`coro` 里
`await self.app(...)`），随后在**父任务**里 `await response(scope, ..., send)`；
而 uvicorn 的 access 行是在父任务调用 `send(http.response.start)` 时打的
（`.venv/Lib/site-packages/uvicorn/protocols/http/httptools_impl.py` 的
`access_logger.info('%s - "%s %s HTTP/%s" %d', ...)`）。请求号是 `ContextVar`
（`server/logging_setup.py` 的 `REQUEST_ID_VAR`），在子任务里 `set()` 不会回流到父任务
⇒ 协议层写 access 行时上下文里是缺省 `-`。响应头那一半没问题（子任务自己包 `send`
补头），所以用户拿得到号、日志里 grep 不到——正是 P0 的形状。

## 这条证什么 / 不证什么

**证**：真 `entry.main` 装配（含 `install_web_serving`）＋真 uvicorn 子进程 ＋ 真 HTTP：
一次**应用自己判出来的** 409（`CANVAS_STALE_VERSION_REJECTED`，缺版本凭证）之后，
`<workspace>/logs/backend.log` 里必须存在**同时满足**下面两条的**同一行**：

1. 它是 `uvicorn.access` 行（日志行里 `uvicorn.access` 那个 logger 名）；
2. 它带 `[req:<响应头 X-Request-Id>]`。

★ **不许退成"文件里有这个号"**：应用行本来就带号（路由跑在子任务里），只搜全文等于
永远绿。判据必须是"**同一行**既是 access 行、又带这个号"。

**互证（挡"号串了"）**：另发一条同路由的 400（非法 JSON）。那条请求**既有应用行又有
access 行**（`server/app.py` 的 `save_canvas` 会 `logger.warning` 一句
`rejected a canvas save body that is not valid JSON`），断言两行带**同一个号**。

为什么 409 自己不承担互证：`server/http_errors.py::error_response` 只为 500 记 error，
400/404/409/428 一律不记——409/428/422 的应用日志因此是空的。所以 409 这一格
只有 access 行可咬；互证改用同一条路由的 400（它真的会打应用行），是同一机制下的同一
判据，不是放宽。

**不证**：其他 4xx 档、日志轮转后的历史可达性、脱敏完整性、日志文件本身（编码/损坏）、
access 行的其他栏位（客户端地址/协议版本）。

## 为什么 409 是合法的真 409（不是替身、不是前置层）

`POST /api/canvas` 在 `src/server/app.py` 的 `save_canvas` 里把
`x-stardust-canvas-base-version` 直接交给 `service.replace_canvas(..., require_base_version=True)`；
`canvas/service.py` 的 `_persist_pipeline` ⑦′ 对"缺凭证"**无条件拒**（`missing_version`，
不看内容是否等价）⇒ `CanvasStaleVersionRejectedError` → `error_response` 映射成
409 `CANVAS_STALE_VERSION_REJECTED`。本文件发送的是 `GET /api/canvas` 拿到的**页面快照**
且**故意不带**版本头——正是"跑旧 bundle 的陈旧页"在真机上的请求形状。

不用 404：Starlette 的默认 404 未必经过应用自己的路由/错误映射，测不到这一格。

## 宿主与隔离

复用 `tests/integration/conftest.py` 的 `server_factory`：真 `server.entry.main`
子进程＋真端口＋`it-server-N.log` 收 stdout/stderr。`STARDUST_LOG_DIR` 指向
`<workspace>/logs`，**不读也不写用户真日志**（`%APPDATA%\\Stardust\\logs`）。

## 撤掉修法就红（牙齿）

- 这一层的修法是**手写 ASGI 中间件**（让请求号在协议层写 access 行时仍在上下文里）；
  响应头与 409 契约都不改。
- **把那一层换回 `@app.middleware("http")`（`BaseHTTPMiddleware`）**：access 行落成
  `[req:-]` ⇒ 同号 access 行找不到，本文件第一条断言当场红——这正是它存在的理由。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Callable

import pytest

pytestmark = pytest.mark.integration

# ── 线上契约（**字面量**：外部契约，不从实现 import，免得改实现时闸跟着改）──
CANVAS_PATH = "/api/canvas"
REQUEST_ID_HEADER = "X-Request-Id"
STALE_VERSION_CODE = "CANVAS_STALE_VERSION_REJECTED"
INVALID_JSON_CODE = "INVALID_JSON"

# ── 日志面判据（渲染后的行）──
# access 行的 logger 名（`log_config=None` 时行里出现的是这个名字，见 `server/entry.py`）。
ACCESS_LOGGER_NAME = "uvicorn.access"
# 应用行的 logger 名（`server/app.py` 里 `logging.getLogger(__name__)`）。
APP_LOGGER_NAME = "server.app"
# 400 那条应用行的固定消息前缀（`src/server/app.py` 的 `save_canvas`）。
INVALID_JSON_APP_MESSAGE = "rejected a canvas save body that is not valid JSON"
# 两条 access 行的请求/状态片段（uvicorn 的格式串：
# `'%s - "%s %s HTTP/%s" %d'`，见 `.venv/.../httptools_impl.py`）。
CANVAS_409_ACCESS_FRAGMENT = '"POST /api/canvas HTTP/1.1" 409'
CANVAS_400_ACCESS_FRAGMENT = '"POST /api/canvas HTTP/1.1" 400'

# ── 落盘位置与等待（参考 `web/e2e/canvas-request-trace.spec.ts` 的 LOG_WAIT_MS/LOG_POLL_MS）──
LOG_DIR_NAME = "logs"
LOG_FILE_NAME = "backend.log"
LOG_WAIT_SECONDS = 15.0
LOG_POLL_SECONDS = 0.2

# 非法 JSON 的请求体（JSON 只写了一半——`json.loads` 必抛）。
INVALID_JSON_BODY = b'{"nodes": ['


def _read_new_segment(log_path: Path, offset_before: int) -> tuple[str, bool, int]:
    """读 `offset_before` **字节之后**新增的那一段；返回 `(文本, 是否轮转, 当前字节数)`。

    Why 按字节切：日志里有中文（UTF-8 多字节），按"字符下标"切会把一个字符劈成两半。
    Why 用 `errors="replace"`：日志是另一个进程并发写的，读到半行/半字符时不许让用例崩在
    解码上——判据落在"行里有没有那两个标记"，半行只会判成"还没找到"，下一轮再读。
    文件还不存在 ⇒ 返回空段（轮询继续等，不在这里判失败）。
    """
    try:
        data = log_path.read_bytes()
    except OSError:
        return "", False, offset_before
    rotated = len(data) < offset_before
    segment = data if rotated else data[offset_before:]
    return segment.decode("utf-8", errors="replace"), rotated, len(data)


def _wait_for_segment(
    log_path: Path,
    offset_before: int,
    predicate: Callable[[str], bool],
    *,
    description: str,
    diagnostics: str,
) -> tuple[str, int]:
    """轮询日志新增段，直到 `predicate(segment)` 为真；超时抛 AssertionError。

    返回 `(命中时的段, 当前文件字节数)`——字节数给下一段当起点。
    """
    deadline = time.monotonic() + LOG_WAIT_SECONDS
    segment = ""
    size = offset_before
    while True:
        segment, rotated, size = _read_new_segment(log_path, offset_before)
        if predicate(segment):
            return segment, size
        if time.monotonic() >= deadline:
            break
        time.sleep(LOG_POLL_SECONDS)

    # 超时：把"为什么没找到"的现场一并带出去（文件在不在、access 行有没有、尾巴长什么样）。
    exists = log_path.exists()
    whole = ""
    if exists:
        try:
            whole = log_path.read_text(encoding="utf-8", errors="replace")
        except OSError as error:  # pragma: no cover —— 只在排障读取失败时走到
            whole = f"<读取失败: {error}>"
    access_lines = [line for line in whole.splitlines() if ACCESS_LOGGER_NAME in line]
    raise AssertionError(
        f"等待超时：{description}（{LOG_WAIT_SECONDS:.0f}s）\n"
        f"- 日志文件：{log_path}（存在={exists}）\n"
        f"- 文件里有 uvicorn.access 行吗："
        f"{'有 ' + str(len(access_lines)) + ' 行' if access_lines else '没有'}\n"
        f"- 本次新增段（{len(segment)} 字符）：\n{segment[-4000:] or '<空>'}\n"
        f"- 全文件尾部：\n{whole[-4000:] or '<空>'}\n"
        f"- 服务进程日志尾：\n{diagnostics}"
    )


def _lines_with(segment: str, *needles: str) -> list[str]:
    """段里**同一行**同时含全部 `needles` 的行（命中行不做改写）。"""
    return [
        line for line in segment.splitlines() if all(needle in line for needle in needles)
    ]


def _request_slot(request_id: str) -> str:
    """日志格式里那一格的线上形态（`logging_setup.LOG_FORMAT` 的 `[req:…]`）。"""
    return f"[req:{request_id}]"


def _access_lines_for(segment: str, status_fragment: str) -> list[str]:
    """本次新增段里，`uvicorn.access` 且请求/状态片段匹配的行（不管有没有号）。"""
    return _lines_with(segment, ACCESS_LOGGER_NAME, status_fragment)


def test_真机装配下_409的access行必须带响应头那个请求号(
    server_factory, tmp_path: Path
) -> None:
    """真 `entry.main` ＋ 真 409：**access 行与响应头同号**（同一行）。"""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    log_path = workspace / LOG_DIR_NAME / LOG_FILE_NAME

    # ★ 日志落点归测试所有：不读不写用户真日志目录（`%APPDATA%\\Stardust\\logs`）。
    server = server_factory(
        workspace,
        extra_env={"STARDUST_LOG_DIR": str(workspace / LOG_DIR_NAME)},
    )

    # ── ① 领页面快照（真页面载入时就是这么拿画布的；也验证服务真就绪）──
    with server.client() as client:
        baseline = client.get(CANVAS_PATH)
    assert baseline.status_code == 200, baseline.text
    page_snapshot = baseline.json()

    # ★ 时间窗起点：只搜**这次 409 请求之后新增**的那段（日志是累积文件；全文件 includes
    #   会把判据绑到"历史上某处出现过"，不是"这次请求写了"）。
    try:
        offset_before = log_path.stat().st_size
    except OSError:
        offset_before = 0

    # ── ② 真 409：陈旧页的整份快照，**故意不带**版本凭证 ──
    # 缺凭证在 `_persist_pipeline` ⑦′ 是**无条件拒**（`missing_version`），不看内容等价。
    with server.client() as client:
        stale = client.post(CANVAS_PATH, json=page_snapshot)

    assert stale.status_code == 409, (
        f"期望应用判 409（陈旧页缺版本凭证），实际 {stale.status_code}：{stale.text[:500]}"
    )
    assert stale.json().get("code") == STALE_VERSION_CODE, stale.text
    request_id = stale.headers.get(REQUEST_ID_HEADER, "")
    assert request_id, (
        "409 响应头没有 X-Request-Id——追踪号根本没发出来，这条用例的前提不成立"
    )

    # ── ③ 等 access 行落盘（队列是异步的，必须轮询；一次性读完就断言＝假红/假绿）──
    segment_409, offset_after_409 = _wait_for_segment(
        log_path,
        offset_before,
        lambda text: bool(_access_lines_for(text, CANVAS_409_ACCESS_FRAGMENT)),
        description="uvicorn.access 行（POST /api/canvas → 409）落进 backend.log",
        diagnostics=server.log_tail(60),
    )

    # ── ④ ★ 刀刃：**同一行**必须既是 access 行、又带响应头那个号 ──
    # 这才是这条用例要钉的那一格：`[req:-]` 的 access 行让人拿响应头的号 grep 不到任何东西。
    # ★ 绝不许退成 `assert request_id in segment`——应用行本来就带号，那样永远绿。
    access_409 = _access_lines_for(segment_409, CANVAS_409_ACCESS_FRAGMENT)
    with_request_id = [line for line in access_409 if _request_slot(request_id) in line]
    assert with_request_id, (
        "uvicorn.access 行没带上响应头那个请求号（应用行带了不算——判据是**同一行**）。\n"
        f"- 响应头 X-Request-Id：{request_id}\n"
        f"- 这次请求的 access 行原样（{len(access_409)} 行）：\n"
        + "\n".join(access_409)
        + f"\n- 本次新增段尾部：\n{segment_409[-4000:]}\n"
        f"- 服务进程日志尾：\n{server.log_tail(60)}"
    )

    # ── ⑤ 互证：同一条路由的 400（非法 JSON）——应用行与 access 行必须同号 ──
    # Why 用另一条请求：409 按设计**没有应用行**（`error_response` 只给 500 记 error，
    # 409/428/422 的应用日志因此是空的），所以互证由这条"既有应用行、又有 access 行"的
    # 400 承担。它证明的是同一个机制：一次请求的所有行共用同一个号，不是两个巧合。
    with server.client() as client:
        invalid = client.post(
            CANVAS_PATH,
            content=INVALID_JSON_BODY,
            headers={"content-type": "application/json"},
        )
    assert invalid.status_code == 400, (
        f"期望非法 JSON 走 400 INVALID_JSON，实际 {invalid.status_code}：{invalid.text[:500]}"
    )
    assert invalid.json().get("code") == INVALID_JSON_CODE, invalid.text
    invalid_request_id = invalid.headers.get(REQUEST_ID_HEADER, "")
    assert invalid_request_id, "400 响应头没有 X-Request-Id"
    assert invalid_request_id != request_id, (
        "两次请求拿到同一个号——那是常量，不是号（追踪号失效）"
    )

    segment_400, _ = _wait_for_segment(
        log_path,
        offset_after_409,
        lambda text: bool(_access_lines_for(text, CANVAS_400_ACCESS_FRAGMENT)),
        description="uvicorn.access 行（POST /api/canvas → 400）落进 backend.log",
        diagnostics=server.log_tail(60),
    )

    app_line_hits = _lines_with(
        segment_400,
        APP_LOGGER_NAME,
        INVALID_JSON_APP_MESSAGE,
        _request_slot(invalid_request_id),
    )
    assert app_line_hits, (
        "同一请求的应用行没带上它自己的号（应用侧本身就丢了号——另一类缺陷）。\n"
        f"- 400 请求号：{invalid_request_id}\n"
        f"- 本次新增段：\n{segment_400[-4000:]}"
    )

    access_400 = _access_lines_for(segment_400, CANVAS_400_ACCESS_FRAGMENT)
    access_400_with_id = [
        line for line in access_400 if _request_slot(invalid_request_id) in line
    ]
    assert access_400_with_id, (
        "同一请求的应用行带号、access 行却不带号（两行不是同一个请求号——或这一层"
        "照旧是 `[req:-]`）。\n"
        f"- 400 请求号：{invalid_request_id}\n"
        f"- 该请求的 access 行原样（{len(access_400)} 行）：\n"
        + "\n".join(access_400)
        + "\n- 该请求的应用行：\n"
        + "\n".join(app_line_hits)
    )
