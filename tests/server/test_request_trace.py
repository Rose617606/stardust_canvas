"""请求追踪号（`server/request_trace.py` ＋ `logging_setup.py` 的那一格）的行为契约。

期望值口径（手算不算证据）：

| 期望 | 出处 |
|---|---|
| 号从请求头来、缺省自己发 | 收号门：`X-Request-Id` 合法就复用，缺失或非法则用 `secrets.token_hex(8)` 自生成（16 位十六进制） |
| 响应头回写号 | 本侧契约：除 304 外的每个响应都带 `X-Request-Id`，值与日志行里的号一致 |
| 日志每一行带 `[req:<号>]` | `logging_setup.LOG_FORMAT` 的 `req:` 格式位；`RequestIdFilter` 把当前请求号填进每条记录 |
| 客户端给的号**先校验再收** | `accept_request_id`：只收 1–128 位的字母／数字／`.`／`_`／`-`，其余一律返回 `None` |
| 304 **不**加头 | 本服务 304 响应只保留条件请求那四根头，不追加 `X-Request-Id`；咬它的是 `test_media_files_conditional.py::test_if_none_match_hit_is_304` |
| 响应行同时落盘与上屏、号一致 | 链A 基座的 stderr 与文件两条出口各取一行，`[req:…]` 里的号都与响应头相同 |

★ **边界值一律写死在本文件里**（不从实现里 import 常量）：从实现 import 的话，改常量会跟着
一起改，等于没有闸。128／129、`req:`、`X-Request-Id`、`102400`、`16`（十六进制位数）全是
本文件里的字面量。

本文件的刀刃（撤掉什么会红）：

| 用例 | 撤掉它就红的那一格 |
|---|---|
| `test_自己发的号_两次不同` | `secrets.token_hex(...)`（改成固定串当场红） |
| `test_边界_合法号沿用` | `accept_request_id` 那条"复用"分支（一律自生成） |
| `test_边界_非法号被忽略` | 校验那一句（超长／带空格的输入会被直接回写进头） |
| `test_校验_非法形态一律拒` | 正则里的字符集或 `{1,128}` 上界（换行／129 长度那两格） |
| `test_日志行_stderr与响应头同号` | 中间件的 `REQUEST_ID_VAR.set(...)` |
| `test_日志行_文件里那一行也不丢号` | ★ `RequestIdFilter` 里那句 `hasattr` 守卫——去掉它，文件链的 target 在**监听线程**里把号改写成 `-` |
| `test_复位_请求外是空号` | 中间件的 `finally: REQUEST_ID_VAR.reset(...)` |
| `test_并发_交错请求号不串` | 同上（换成"模块级全局变量"也红——那正是不用全局的理由） |
| `test_413短路响应也带号` | `create_app` 里 `install_request_trace` 的**位置**（挪到 body 限额之前即红） |
| `test_真起服务_uvicorn的行也落进文件` | `log_config=None`（撤掉＝uvicorn 自带 dictConfig 生效、行只到 stderr） |
| `test_真起服务_uvicorn的行也落进文件`（access 号那一格） | ★ 追踪中间件是**手写 ASGI**（换回 `BaseHTTPMiddleware` 形态 ⇒ `finally: reset` 早于协议层写 access 行 ⇒ `[req:-]`） |
"""

from __future__ import annotations

import asyncio
import io
import logging
import re
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any, Iterator

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from canvas.errors import CanvasWriterFenceRequiredError
from server import entry, logging_setup
from server.app import create_app
from server.http_errors import error_response
from server.request_trace import accept_request_id, install_request_trace

# 线上头名（**字面量**：外部契约，不该跟着实现里的常量走）。
REQUEST_ID_HEADER = "X-Request-Id"
# 日志里那一格的前缀（格式位在 `logging_setup.LOG_FORMAT`，这里按**渲染出来的行**咬）。
LOG_SLOT_PREFIX = "req:"
SLOT_RE = re.compile(r"\[req:(?P<id>[^\[\]]*)\]")

# 长度边界写死：128 收、129 拒（`accept_request_id` 的上界是 128）。
AT_LIMIT_ID = "a" * 128
OVER_LIMIT_ID = "a" * 129
# 合法样本：UUID 形状与 `req-…` 形状（收号门认的两种形态）。
LEGAL_IDS = ("3f1c9d70-9a4b-4f7e-8c2d-6b0a1e5f7c33", "req-0123456789abcdef")
# 自己发的号的形状：16 个十六进制字符（`token_hex(8)`），且必须过我们自己的收号门。
GENERATED_RE = re.compile(r"^[0-9a-f]{16}$")
# 默认 json 限额（`_DEFAULT_JSON_BODY_LIMIT_BYTES`）＋1——413 那条短路用它。
OVER_DEFAULT_JSON_LIMIT = 102400 + 1
# 真起服务那一条的等待上限（秒）。
START_DEADLINE_SECONDS = 30.0

_MARKER = "probe-line"


@pytest.fixture(autouse=True)
def _restore_logging_state() -> Iterator[None]:
    """`configure_logging` 是**全局**动作（往 root 挂 handler、起监听线程）：逐条收干净。

    与 `test_logging_setup.py` 的同名夹具同口径——本文件好几条要给 root 挂链，不收的话
    后面所有用例的日志都会被引到本文件这条链上（还会多写一份盘）。
    """
    root = logging.getLogger()
    handlers_before = list(root.handlers)
    level_before = root.level
    yield
    logging_setup.shutdown_logging()
    for handler in list(root.handlers):
        if handler not in handlers_before:
            root.removeHandler(handler)
    root.setLevel(level_before)


@pytest.fixture
def log_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把落盘位置指进 tmp（`STARDUST_LOG_DIR`）。

    ★ 只要调用 `configure_logging` 的用例**必须**带它：不指路的话文件链会落到用户真
    `%APPDATA%\\Stardust\\logs`（链A 记录过：一轮测试就能灌进几十 KB 的噪音日志）。
    """
    target = tmp_path / "logs"
    monkeypatch.setenv(logging_setup.LOG_DIR_ENV, str(target))
    return target


def _capture_stderr(monkeypatch: pytest.MonkeyPatch) -> io.StringIO:
    """**用例体内**先调它、**再**调 `configure_logging`：把 stderr 换成可读的字符串流。

    ★ 为什么不做成夹具（做成夹具会读到空串）：pytest 的捕获在**调用期开始时
    会再换一次** `sys.stderr`——夹具（setup 期）换上的那一份会被它盖掉，而我们的 handler 是
    在 `configure_logging` 那一刻抓 `sys.stderr` 的，抓到的就成了 pytest 的捕获对象（断言
    读到空串、那一行却出现在 `Captured stderr` 里，看着像"号没打上"）。
    对照用例＝`tests/server/test_logging_setup.py` 的 `test_脱敏_stderr侧同样扫`（同样在用例体里换）。
    """
    stream = io.StringIO()
    monkeypatch.setattr(sys, "stderr", stream)
    return stream


@pytest.fixture
def _fresh_uvicorn_loggers() -> Iterator[None]:
    """把 uvicorn 那三个 logger 恢复成"这个进程里没人配过"的样子（用完再恢复）。

    Why 需要：`uvicorn.Config` 的**缺省** `log_config` 会跑 dictConfig，把 `uvicorn.access`
    的 `propagate` 置 False 并给它装自己的 handler——那是**进程级**的。本进程里只要有人
    （例如 `tests/test_acceptance_kit.py` 起真服务那一条）跑过一次，后面就再也看不到
    "uvicorn 走 root"这条路；而本文件要证明的正是那条路。
    """
    names = ("uvicorn", "uvicorn.error", "uvicorn.access", "uvicorn.asgi")
    saved = [
        (logging.getLogger(name), list(logging.getLogger(name).handlers),
         logging.getLogger(name).propagate, logging.getLogger(name).level)
        for name in names
    ]
    for logger, _handlers, _propagate, _level in saved:
        logger.handlers = []
        logger.propagate = True
    yield
    for logger, handlers, propagate, level in saved:
        logger.handlers = handlers
        logger.propagate = propagate
        logger.setLevel(level)


class _ValidatePayload(BaseModel):
    """422 那一格用：走 FastAPI 自己的 `RequestValidationError`，**不经** `error_response`。

    选它正是因为：主应用没有 `RequestValidationError` 处理器，
    422 过去只有一条 `[req:-]` 的 access 行。这里把它固定成端到端入口。
    """

    value: str


def _probe_app() -> FastAPI:
    """最小 app：一条打日志的路由（**WARNING**——pytest 那支下 root 可能停在 WARNING）。

    `{name}` 让每条请求的日志行自带唯一标记，好把"哪一行是哪一次请求"配出来。
    """

    app = FastAPI()
    install_request_trace(app)

    @app.get("/ping/{name}")
    async def ping(name: str) -> dict[str, str]:
        logging.getLogger("tests.request_trace").warning("%s %s", _MARKER, name)
        return {"ok": name}

    @app.get("/slow/{name}")
    async def slow(name: str) -> dict[str, str]:
        logger = logging.getLogger("tests.request_trace")
        logger.warning("%s %s enter", _MARKER, name)
        await asyncio.sleep(0.05)  # 让 gather 的两个请求真的交错
        logger.warning("%s %s exit", _MARKER, name)
        return {"ok": name}

    @app.get("/reject/{name}")
    async def reject(name: str) -> Any:
        logging.getLogger("tests.request_trace").warning("%s %s", _MARKER, name)
        return error_response(CanvasWriterFenceRequiredError())

    @app.post("/validate")
    async def validate(payload: _ValidatePayload) -> dict[str, str]:
        logging.getLogger("tests.request_trace").warning("%s validate", _MARKER)
        return {"ok": payload.value}

    return app


def _slot(log_text: str, needle: str) -> str:
    """日志文本里含 `needle` 的那一行 → `[req:…]` 里的号（找不到就抛，别静默）。"""
    for line in log_text.split(chr(10)):
        if needle in line:
            match = SLOT_RE.search(line)
            assert match is not None, f"这一行没有 [req:…] 那一格：{line!r}"
            return match.group("id")
    raise AssertionError(f"日志里找不到含 {needle!r} 的行：{log_text!r}")


def _make_app_client(tmp_path: Path) -> TestClient:
    """真 `create_app` ＋ TestClient（工作区先建出来：`canvas_path.parent` 就是工作区根）。"""
    workspace = tmp_path / "ws"
    workspace.mkdir(parents=True, exist_ok=True)
    return TestClient(create_app(workspace / "canvas.json"))


# ══════════════════════════════════════════════════════════════════
# 一、号的来源与形状
# ══════════════════════════════════════════════════════════════════


def test_自己发的号_两次不同且合形状() -> None:
    """不给头 → 我们自己发：**两次不同**，且过自己的收号门（16 位十六进制）。"""
    client = TestClient(_probe_app())

    first = client.get("/ping/a").headers[REQUEST_ID_HEADER]
    second = client.get("/ping/b").headers[REQUEST_ID_HEADER]

    assert GENERATED_RE.fullmatch(first), first
    assert GENERATED_RE.fullmatch(second), second
    assert first != second, "两次请求拿到同一个号——那是常量，不是号"


@pytest.mark.parametrize("supplied", LEGAL_IDS)
def test_边界_合法号沿用(supplied: str) -> None:
    """客户端给了合法的号 → **复用该值**（响应头与日志行都用它，不改写）。"""
    client = TestClient(_probe_app())

    assert client.get("/ping/a", headers={REQUEST_ID_HEADER: supplied}).headers[
        REQUEST_ID_HEADER
    ] == supplied
    # 边界正例：刚好 128 个字符也收。
    assert client.get("/ping/b", headers={REQUEST_ID_HEADER: AT_LIMIT_ID}).headers[
        REQUEST_ID_HEADER
    ] == AT_LIMIT_ID


@pytest.mark.parametrize(
    "supplied",
    ["", AT_LIMIT_ID + "b", "has space", "semi;colon"],
)
def test_边界_非法号被忽略并自生成(supplied: str) -> None:
    """非法（超长／空／空白／非法字符）→ 忽略，自己发一个；**原始值不许进头**。

    ⚠️ 非 ASCII 与换行这两类**过不了 httpx**（客户端自己就把非法头值拦下），端到端形态
    构造不出来——那一半由下面的 `test_校验_非法形态一律拒` 直接喂函数覆盖。
    """
    client = TestClient(_probe_app())

    got = client.get("/ping/a", headers={REQUEST_ID_HEADER: supplied}).headers[REQUEST_ID_HEADER]

    assert GENERATED_RE.fullmatch(got), got
    assert got != supplied


@pytest.mark.parametrize(
    "supplied",
    ["", "a" * 129, "with\nnewline", "with\ttab", "with\x00nul", "中文号", "semi;colon", "has space"],
)
def test_校验_非法形态一律拒(supplied: str) -> None:
    """校验那一格单独咬（`\\n`／控制字符这些 HTTP 客户端根本发不出去，只能直接喂）。

    Why 非要单独测：这一串里最要紧的形态（换行）**过不了 httpx**，端到端那条覆盖不到它；
    而"号会整串进日志每一行"正好意味着换行＝能伪造出一行假日志（日志注入）。
    """
    assert accept_request_id(supplied) is None


def test_校验_合法形态原样收() -> None:
    """正例对照：不收的话上面那些断言可以靠"永远返回 None"混过去。"""
    assert accept_request_id(LEGAL_IDS[0]) == LEGAL_IDS[0]
    assert accept_request_id(AT_LIMIT_ID) == AT_LIMIT_ID
    assert accept_request_id(None) is None, "没给头＝没有号可沿用（不是'非法'）"


# ══════════════════════════════════════════════════════════════════
# 二、号的两处出口：日志行（stderr ＋ 文件）与响应头
# ══════════════════════════════════════════════════════════════════


def test_日志行_stderr与响应头同一个号(
    monkeypatch: pytest.MonkeyPatch, log_dir: Path
) -> None:
    """一次请求：stderr 那一行带号、响应头带号、**两处是同一个号**。"""
    stream = _capture_stderr(monkeypatch)
    logging_setup.configure_logging()

    response = TestClient(_probe_app()).get("/ping/stderr")

    assert _slot(stream.getvalue(), f"{_MARKER} stderr") == response.headers[
        REQUEST_ID_HEADER
    ]


def test_日志行_文件里那一行也不丢号(
    monkeypatch: pytest.MonkeyPatch, log_dir: Path
) -> None:
    """★ 咬 `RequestIdFilter` 的 `hasattr` 守卫：**文件里那一行**的号同上屏那一行一致。

    Why 单独一条：文件链的 target handler 跑在**监听线程**上（`QueueListener.handle`
    → `Handler.handle` → 它自己的 filter），那里没有请求上下文——filter 若无条件覆盖，
    号会在监听线程里被改写成 `-`，上屏看着好好的、文件里全丢（最难发现的一种）。
    """
    stream = _capture_stderr(monkeypatch)
    logging_setup.configure_logging()

    response = TestClient(_probe_app()).get("/ping/file")
    logging_setup.shutdown_logging()  # 排空队列＝等监听线程真的写下去

    text = (log_dir / logging_setup.LOG_FILE_NAME).read_text(encoding="utf-8")

    assert _slot(stream.getvalue(), f"{_MARKER} file") == response.headers[
        REQUEST_ID_HEADER
    ]
    assert _slot(text, f"{_MARKER} file") == response.headers[REQUEST_ID_HEADER], text


async def test_复位_请求外是空号(monkeypatch: pytest.MonkeyPatch, log_dir: Path) -> None:
    """`finally` 复位：请求之外的那一行是 `-`（号没有漏出去）。

    ★ **为什么走 ASGITransport 而不是 `TestClient`**：`ASGITransport` 在**调用方自己的任务**
    里 await app（`TestClient` 是丢进它自己的 portal 线程跑），所以"设号／复位"发生在**本用例
    的上下文**里——不去复位的话，号会留在本上下文，用例体里随后打的这一行就顶着上一个号
    （撤掉 `finally: reset` 这句 → 这条红）。这也是"漏复位"在生产上真正的形状：
    上下文被复用的宿主（嵌入式、portal 线程）里，下一个用户的请求会捡到上一个的号。
    """
    stream = _capture_stderr(monkeypatch)
    logging_setup.configure_logging()
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=_probe_app()), base_url="http://probe"
    )
    async with client:
        first = (await client.get("/ping/one")).headers[REQUEST_ID_HEADER]
        second = (await client.get("/ping/two")).headers[REQUEST_ID_HEADER]
    # 请求之外（本上下文里，没有请求在跑）打一行——复位没做的话这里会顶着上一个号。
    logging.getLogger("tests.request_trace").warning("%s outside", _MARKER)

    text = stream.getvalue()
    second_line = [ln for ln in text.split(chr(10)) if f"{_MARKER} two" in ln]
    assert first != second
    assert len(second_line) == 1, text
    assert first not in second_line[0], "第二个请求的行顶着第一个的号（复位没做）"
    assert _slot(text, f"{_MARKER} outside") == "-", text


async def test_并发_交错请求的号不串(
    monkeypatch: pytest.MonkeyPatch, log_dir: Path
) -> None:
    """`asyncio.gather` 两个交错请求：各自的进出两行都带**自己**的号（一行都不串）。

    Why 这条咬的不是"号存不存在"，而是"号存在哪儿"：换成模块级全局变量，B 一进门就把 A
    的号冲掉，A 的 `exit` 行当场带错号——那正是"并发不串号"要挡的事故形状。
    """
    stream = _capture_stderr(monkeypatch)
    logging_setup.configure_logging()
    app = _probe_app()
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://probe") as client:
        left, right = await asyncio.gather(client.get("/slow/left"), client.get("/slow/right"))

    text = stream.getvalue()
    for name, response in (("left", left), ("right", right)):
        expected = response.headers[REQUEST_ID_HEADER]
        assert _slot(text, f"{_MARKER} {name} enter") == expected, text
        assert _slot(text, f"{_MARKER} {name} exit") == expected, text
    assert left.headers[REQUEST_ID_HEADER] != right.headers[REQUEST_ID_HEADER]


# ══════════════════════════════════════════════════════════════════
# 三、真 app 上的接线（413 短路 / 兜底 500 / 304 例外）
# ══════════════════════════════════════════════════════════════════


def test_create_app_413短路响应也带号(tmp_path: Path) -> None:
    """`create_app` 的 413 短路路径也带头。

    **牙齿**：把 `install_request_trace(app)` 挪到 `limit_body_size` **之前**（＝挂到内层）
    → 这条红——413 是 body 限额那条中间件直接 return 的、不再往下走，内层的追踪号看不见它。
    """
    client = _make_app_client(tmp_path)

    response = client.post(
        "/api/workspace",
        content=b"x" * OVER_DEFAULT_JSON_LIMIT,
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 413, response.text
    assert GENERATED_RE.fullmatch(response.headers[REQUEST_ID_HEADER]), dict(response.headers)


def test_create_app_兜底500也带号(tmp_path: Path) -> None:
    """路由里抛出来的 500（走全局兜底）也带头——错误响应正是用户会来问的那一格。"""
    client = _make_app_client(tmp_path)

    response = client.post(
        "/api/canvas", content=b"", headers={"content-type": "application/json"}
    )

    assert response.status_code == 500, response.text
    assert response.json()["code"] == "INTERNAL_ERROR"
    assert GENERATED_RE.fullmatch(response.headers[REQUEST_ID_HEADER]), dict(response.headers)


def test_create_app_304不加号(tmp_path: Path) -> None:
    """304 **不**挂 `X-Request-Id`——条件请求命中时只返回缓存验证那几根头，不追加号头。

    **牙齿**：`test_media_files_conditional.py` 的 `test_if_none_match_hit_is_304` 那句
    `set(response.headers) == {四根}` 是整组头断言，撤掉 `request_trace` 里的豁免它就红；
    这里另起一条走"条件请求"的常规入口，免得那条头断言用例哪天被拆走。
    """
    workspace = tmp_path / "ws"
    workspace.mkdir(parents=True, exist_ok=True)
    probe_file = workspace / "probe.bin"
    probe_file.write_bytes(b"probe")
    client = TestClient(create_app(workspace / "canvas.json"))

    ok = client.get("/files/probe.bin")
    fresh = client.get(
        "/files/probe.bin", headers={"If-None-Match": ok.headers["etag"]}
    )

    assert fresh.status_code == 304
    assert REQUEST_ID_HEADER not in fresh.headers, dict(fresh.headers)
    assert REQUEST_ID_HEADER in ok.headers, dict(ok.headers)


# ══════════════════════════════════════════════════════════════════
# 四、uvicorn 自己的日志并入文件链（`log_config=None`）
# ══════════════════════════════════════════════════════════════════


def test_entry_main_把_uvicorn的日志面交给root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`entry.main` 起服务时**必须**传 `log_config=None`（替身读那一跳的实参）。

    Why 值这一跳：uvicorn 缺省那份 dictConfig 给 `uvicorn`／`uvicorn.access` 装自己的
    handler 且 `propagate: False` ⇒ 行只到 stderr、进不了文件链（链A 刻意留的口；本文件钉的就是这条缝）。
    """
    from types import SimpleNamespace

    service = SimpleNamespace(vault=object())
    app = SimpleNamespace(state=SimpleNamespace(canvas_service=service))
    seen: dict[str, Any] = {}

    monkeypatch.setattr(entry, "create_app", lambda canvas_path, **kwargs: app)
    monkeypatch.setattr(entry, "install_web_serving", lambda got: None)
    monkeypatch.setattr(entry, "start_workspace_watcher", lambda got: None)
    monkeypatch.setattr(entry, "dispose_workspace_watcher", lambda: None)
    monkeypatch.setattr(entry, "boot_workspace", lambda got: None)
    monkeypatch.setattr(entry, "shutdown_workspace", lambda: None)
    monkeypatch.setattr(entry, "shutdown_logging", lambda: None)
    # 这一条只问"传给 uvicorn 的实参"，所以不碰两样**进程级**的东西：日志面（`_configure_logging`
    # 会往 root 挂链）与信号处理器（装了会活过本用例、之后真按 Ctrl+C 会打到已恢复的实现上）。
    monkeypatch.setattr(entry, "_configure_logging", lambda: None)
    monkeypatch.setattr(entry, "install_shutdown_handlers", lambda: {})
    monkeypatch.setattr(
        entry, "uvicorn", SimpleNamespace(run=lambda *a, **k: seen.update(kwargs=k))
    )

    entry.main(tmp_path)

    # ★ 两问都要问：**"传没传"** 与 **"传的是不是 None"**。只问后者的话，"整个 kwarg 被删掉"
    #   那个变异会从缝里漏过去（`{}.get("log_config") is None` 也是真）——只问一面的断言
    #   挡不住这种删法。
    assert "log_config" in seen["kwargs"], "main() 没把 uvicorn 的日志面交出去（少那一跳）"
    assert seen["kwargs"]["log_config"] is None, seen


def _wait_for_started(server: uvicorn.Server) -> bool:
    """等 uvicorn 真起来（`server.started`），别用"端口连得上"当判据。"""
    deadline = time.monotonic() + START_DEADLINE_SECONDS
    while time.monotonic() < deadline:
        if server.started:
            return True
        time.sleep(0.05)
    return bool(server.started)


def test_真起服务_uvicorn的行也落进文件(
    log_dir: Path, monkeypatch: pytest.MonkeyPatch, _fresh_uvicorn_loggers: None
) -> None:
    """**真起一个 uvicorn**：应用行与 uvicorn 自己那些行都落进同一个文件，且号对得上。

    判据拆成三半：
    ① **落盘**——启动两行与 access 行都在文件里（`log_config=None` 生效的证据）；
    ② **应用行**——应用自己打的那些行带号、响应头带回同一个号；
    ③ ★ **access 行也带号**（现行契约）——拿响应头的 `X-Request-Id` 去文件里
       grep，`200` 与 `4xx`（本用例钉 428 与 422）的 access 行都能找到同一个号。

    ## 旧契约是什么、为什么改

    旧契约断言 `access` 行带不上号（`[req:-]`），理由是
    `BaseHTTPMiddleware` 在 `dispatch_func` 返回后就 `finally: reset`，而协议层写 access
    行发生在**之后**的 `response(scope, …, send)` 里。

    它的前提并不成立：画布 409/428 与 FastAPI 校验 422 的**应用日志 0 行**，
    唯一留痕的 access 行又是 `[req:-]` ⇒ 用户拿响应头里的号来 grep，**一行都找不到**——
    这比不给号更糟。新契约因此改成：追踪中间件是**手写 ASGI**（自己包 `send`、把 reset
    放到整条响应发完之后），协议层写 access 行时上下文变量还在，号就落得进去。
    换回 `BaseHTTPMiddleware` 形态 ⇒ 下面两条 access 断言当场红。

    ★ root 要在**用例体里**清（生产形状）：pytest 的 logging 插件会在调用期往 root 挂它自己的
    handler，在夹具 setup 期清是白清（链A 的 `test_应用INFO也落盘_…` 记过这条；调用期它还会再挂一次）。
    """
    root = logging.getLogger()
    saved_handlers = list(root.handlers)
    saved_level = root.level
    for handler in saved_handlers:
        root.removeHandler(handler)
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server: uvicorn.Server | None = None
    thread: threading.Thread | None = None
    try:
        logging_setup.configure_logging()
        assert logging_setup.current_log_file() is not None, "文件链没起来"
        # 先 bind 到 0 号端口再交给 uvicorn：挑端口与用端口之间没有缝。
        listener.bind(("127.0.0.1", 0))
        listener.listen(128)
        base_url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(
            # ★ 与 `entry.main` 同一跳：交出日志面（缺省那份 dictConfig 会把 uv 的 logger 关在 root 之外）。
            uvicorn.Config(_probe_app(), log_config=None)
        )
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        assert _wait_for_started(server), "uvicorn 30 秒内没置 started"

        with httpx.Client(base_url=base_url) as client:
            auto = client.get("/ping/auto")
            echoed = client.get("/ping/echoed", headers={REQUEST_ID_HEADER: LEGAL_IDS[0]})
            # 4xx 的两格：走 error_response 的 428，与**不经应用代码**的 FastAPI 422。
            rejected = client.get("/reject/428")
            invalid = client.post("/validate", json={})
    finally:
        if server is not None:
            server.should_exit = True
        if thread is not None:
            thread.join(timeout=15)
        listener.close()
        logging_setup.shutdown_logging()  # 排空队列＝文件此刻已写完
        for handler in list(root.handlers):
            if handler not in saved_handlers:
                root.removeHandler(handler)
        for handler in saved_handlers:
            if handler not in root.handlers:
                root.addHandler(handler)
        root.setLevel(saved_level)

    assert GENERATED_RE.fullmatch(auto.headers[REQUEST_ID_HEADER]), dict(auto.headers)
    assert echoed.headers[REQUEST_ID_HEADER] == LEGAL_IDS[0]
    assert rejected.status_code == 428, rejected.text
    assert GENERATED_RE.fullmatch(rejected.headers[REQUEST_ID_HEADER]), dict(rejected.headers)
    assert invalid.status_code == 422, invalid.text
    assert GENERATED_RE.fullmatch(invalid.headers[REQUEST_ID_HEADER]), dict(invalid.headers)
    text = (log_dir / logging_setup.LOG_FILE_NAME).read_text(encoding="utf-8")
    # ① 应用行：号真进了文件（两处与响应头一致）。
    assert _slot(text, f"{_MARKER} auto") == auto.headers[REQUEST_ID_HEADER], text
    assert _slot(text, f"{_MARKER} echoed") == LEGAL_IDS[0], text
    # ② uvicorn 自己的行：**在文件里**（`log_config=None` 生效）。
    #   ⚠️ 这里开服务是"先把套接字建好再交给 uvicorn"（挑端口与用端口之间没有缝）——
    #   那条路上 uvicorn **有意不打** `Uvicorn running on …`（`Server.startup` 里
    #   `if sockets is None:` 那一支自述"多个 worker 的情形已经在 bind_socket 里报过"），
    #   所以期望值取它真会打的几行：启动两行 ＋ 下面各条 access 行。
    assert "Started server process" in text, text
    assert "Application startup complete." in text, text
    assert '"GET /ping/auto HTTP/1.1" 200' in text, text
    assert '"GET /ping/echoed HTTP/1.1" 200' in text, text
    # ③ ★ access 行那一格**必须**与响应头同号（新契约；旧契约是 `-`，改动理由见 docstring）。
    #    200 那一格是正例对照：证明"带号"不是只给 4xx 开的小灶。
    assert _slot(text, '"GET /ping/auto HTTP/1.1" 200') == auto.headers[REQUEST_ID_HEADER], text
    assert _slot(text, '"GET /ping/echoed HTTP/1.1" 200') == LEGAL_IDS[0], text
    #    ★ 4xx 两格是用户最常回头查的路径——拿响应头的号来 grep，必须找得到这一行。
    assert _slot(text, f"{_MARKER} 428") == rejected.headers[REQUEST_ID_HEADER], text
    assert _slot(text, '"GET /reject/428 HTTP/1.1" 428') == rejected.headers[REQUEST_ID_HEADER], text
    assert _slot(text, '"POST /validate HTTP/1.1" 422') == invalid.headers[REQUEST_ID_HEADER], text
