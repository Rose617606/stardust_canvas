"""opencode 脑接线的行为契约——网关侧。

被测件：
- `src/server/agent_gateway.py`：`submit_to_brain` / `_ensure_runtime_session`（发给脑那两跳 ＋
  10 s grace）、SSE 泵到 WS 的推帧（`part_delta` / `session_idle` / `error`）、脑地址优先级；
- `src/server/routers/runtime.py`：`POST /api/runtime/opencode-url` 的运行时告知。

本文件**不联网**：所有出网请求都打本机回环上的 stub（`_StubBrain`，`ThreadingHTTPServer`）；
超时那一格用 monkeypatch（真实连接超时依赖黑洞地址，本机不可控）。

★ 10 s 宽限那一格（SB-05）**按真实 10 s 跑，不缩短**：实现没有超时注入点。
  回归时可 `-k "not 10秒"` 跳过它。

★ 帧里的错误码/文案是合约：本文件写**字面量**，不从被测件 import（改实现不会把断言一起改绿）。
"""

from __future__ import annotations

import asyncio
import json
import logging
import socket
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketState

from server.agent_gateway import (
    ACCEPTED_BY_GRACE_WINDOW,
    ACCEPTED_BY_OPENCODE_HTTP,
    DEFAULT_OPENCODE_URL,
    SEND_ACCEPT_TIMEOUT_SECONDS,
    WS_PATH,
    AgentGateway,
    BrainDeliveryError,
    ChatSession,
)
from server.app import create_app

# ── 合约字面量（见文件头；别改成从被测件 import）────────────────────────────
NETWORK_TIMEOUT = "NETWORK_TIMEOUT"
NETWORK_UNREACHABLE = "NETWORK_UNREACHABLE"
RUNTIME_SESSION_ERROR = "RUNTIME_SESSION_ERROR"
RUNTIME_STREAM_ERROR = "RUNTIME_STREAM_ERROR"
NETWORK_TIMEOUT_MESSAGE = "The request timed out. Please retry."
NETWORK_UNAVAILABLE_MESSAGE = "The connection was interrupted. Please retry."
GENERIC_RUNTIME_MESSAGE = "The agent runtime returned an error. Please retry."

OPENCODE_URL_ROUTE_PATH = "/api/runtime/opencode-url"
NEW_SESSION_AGENT = "media-agent"
DEFAULT_OPENCODE_URL_LITERAL = "http://127.0.0.1:4096"

# 时间判据（秒）：10 s 是 `SEND_ACCEPT_TIMEOUT_SECONDS` 的常量值，测试按真实值验，不开后门。
GRACE_WINDOW_LOWER_BOUND_SECONDS = 9.9
GRACE_WINDOW_UPPER_BOUND_SECONDS = 12.0

_WAIT_TICK_SECONDS = 0.01


# ══════════════════════════════════════════════════════════════════════
# 本机 stub 脑（回环 HTTP；不联网）
# ══════════════════════════════════════════════════════════════════════


@dataclass
class _RecordedRequest:
    method: str
    path: str
    headers: dict[str, str]
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))

    def header(self, name: str) -> str | None:
        lowered = name.lower()
        for key, value in self.headers.items():
            if key.lower() == lowered:
                return value
        return None


Responder = Callable[[_RecordedRequest], "tuple[int | None, Any]"]


class _StubBrain:
    """本机回环上的假 opencode：记录每一次请求，按 responder 回包。

    - `POST /session` 与 `POST /session/{id}/message` 走 `responder`；
    - `GET /global/event` 是 SSE：默认把 `sse_lines` 写完**保持连接**（`sse_hold_seconds`），
      避免泵在测试中途重连造成重复帧；
    - `sse_truncate=True`：声明一个很大的 `Content-Length` 却只写几行就断——制造**传输层断流**
      （SE-07 用）；第二次及以后的 GET 回 500（让重连不再"连上又断"刷帧）。
    """

    def __init__(
        self,
        responder: Responder | None = None,
        *,
        sse_lines: "list[str] | tuple[str, ...]" = (),
        sse_truncate: bool = False,
        sse_hold_seconds: float = 5.0,
    ) -> None:
        self.requests: list[_RecordedRequest] = []
        self._responder = responder or (lambda record: (200, {}))
        self._sse_lines = list(sse_lines)
        self._sse_truncate = sse_truncate
        self._sse_hold_seconds = sse_hold_seconds
        self._sse_requests = 0
        self._sse_stop = threading.Event()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._make_handler())
        self._server.daemon_threads = True
        # Why 关掉：SSE handler 会在 `_sse_stop` 上等，收尾时不该让 server_close 阻塞。
        self._server.block_on_close = False
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def count(self, method: str, path: str) -> int:
        return sum(
            1 for request in self.requests if request.method == method and request.path == path
        )

    def posts(self) -> list[_RecordedRequest]:
        return [request for request in self.requests if request.method == "POST"]

    def __enter__(self) -> "_StubBrain":
        self._thread.start()
        return self

    def __exit__(self, *_exc_info: Any) -> None:
        self._sse_stop.set()
        self._server.shutdown()
        self._server.server_close()

    # ── HTTP 派发 ─────────────────────────────────────────────────────
    def _make_handler(self) -> type[BaseHTTPRequestHandler]:
        stub = self

        class _Handler(BaseHTTPRequestHandler):
            # Why HTTP/1.0：SSE 用「连接关闭」界定 body，省掉 chunked 编码；
            # 固定体仍带 Content-Length。
            protocol_version = "HTTP/1.0"

            def do_GET(self) -> None:  # noqa: N802 —— BaseHTTPRequestHandler 的协议名
                stub._dispatch(self, "GET")

            def do_POST(self) -> None:  # noqa: N802
                stub._dispatch(self, "POST")

            def log_message(self, _format: str, *_args: Any) -> None:
                return

        return _Handler

    def _dispatch(self, handler: BaseHTTPRequestHandler, method: str) -> None:
        raw_length = handler.headers.get("Content-Length")
        length = int(raw_length) if raw_length else 0
        body = handler.rfile.read(length) if length else b""
        record = _RecordedRequest(method, handler.path, dict(handler.headers.items()), body)
        self.requests.append(record)

        if method == "GET" and record.path == "/global/event":
            self._serve_sse(handler)
            return

        status, payload = self._responder(record)
        if status is None:
            # responder 自己写过响应了（本文件的用例都不走这一支，留作扩展口）。
            return
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(raw)))
        handler.end_headers()
        handler.wfile.write(raw)

    def _serve_sse(self, handler: BaseHTTPRequestHandler) -> None:
        self._sse_requests += 1
        if self._sse_truncate and self._sse_requests > 1:
            # 重连那一发直接失败：让"每个失败期只播报一次"可观测（不刷屏）。
            raw = b'{"error":"sse unavailable"}'
            handler.send_response(500)
            handler.send_header("Content-Type", "application/json")
            handler.send_header("Content-Length", str(len(raw)))
            handler.end_headers()
            handler.wfile.write(raw)
            return
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.send_header("Cache-Control", "no-cache")
        if self._sse_truncate:
            # 声明远超实际写入的长度 ⇒ 客户端读到 EOF 时抛传输层错误（不是正常流结束）。
            handler.send_header("Content-Length", "100000")
        handler.end_headers()
        try:
            for line in self._sse_lines:
                handler.wfile.write((line + "\n\n").encode("utf-8"))
                handler.wfile.flush()
            if self._sse_truncate:
                time.sleep(0.05)
                return
            self._sse_stop.wait(self._sse_hold_seconds)
        except (BrokenPipeError, ConnectionResetError, OSError):
            return


def _brain_responder(
    *,
    session_status: int = 200,
    session_payload: Any = None,
    session_id: str = "rs-1",
    message_status: int = 200,
) -> Responder:
    """默认脑：建会话回 `{"id": <session_id>}`，发消息回 200 `{}`。"""

    def respond(record: _RecordedRequest) -> tuple[int, Any]:
        if record.path == "/session":
            if session_payload is not None:
                return session_status, session_payload
            return session_status, {"id": session_id}
        if record.path.endswith("/message"):
            return message_status, {}
        return 404, {"error": "unexpected path"}

    return respond


def _closed_port() -> int:
    """拿一个当前**没有监听者**的回环端口（连接失败那一格用）。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _sse_event(payload: dict[str, Any]) -> str:
    return "data: " + json.dumps(payload, ensure_ascii=False)


# ══════════════════════════════════════════════════════════════════════
# 夹具与小工具
# ══════════════════════════════════════════════════════════════════════


class _RecordingSocket:
    """够 `agent_gateway.send_json` 用的最小桩（先例：`test_canvas_broadcast.py`）。"""

    def __init__(self) -> None:
        self.client_state = WebSocketState.CONNECTED
        self.frames: list[dict[str, Any]] = []

    async def send_text(self, text: str) -> None:
        self.frames.append(json.loads(text))


@pytest.fixture(autouse=True)
def _no_ambient_opencode_url(monkeypatch: pytest.MonkeyPatch) -> None:
    """默认环境里没有 `OPENCODE_URL`——每个用例自己决定要不要设（决定构造时的基址）。"""
    monkeypatch.delenv("OPENCODE_URL", raising=False)


def _new_session(
    ui_session_id: str = "s-1", runtime_session_id: str | None = None
) -> ChatSession:
    return ChatSession(
        ui_session_id=ui_session_id,
        created_at="2026-10-23T00:00:00.000Z",
        runtime_session_id=runtime_session_id,
    )


async def _wait_for(predicate: Callable[[], bool], *, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        await asyncio.sleep(_WAIT_TICK_SECONDS)
    raise AssertionError(f"等待超时（{timeout:.1f}s）：{predicate}")


async def _close_gateway(gateway: AgentGateway) -> None:
    """测试收尾：停 SSE 泵（生产由最后一个连接注销触发，见 `unregister_connection`）。"""
    gateway._stop_sse_pump()  # noqa: SLF001 —— 收尾专用；生产路径见 docstring
    await asyncio.sleep(0)


async def _bind_session_over_http(
    gateway: AgentGateway,
    sock: _RecordingSocket,
    stub: _StubBrain,
    *,
    ui_session_id: str = "s-1",
    runtime_session_id: str = "rs-1",
    mark_running: bool = False,
) -> ChatSession:
    """走真 `submit_to_brain` 绑一个运行时会话（顺带把 SSE 泵拉起来）。

    `mark_running=True` 在**泵启动之前**置忙——SSE 事件可能在 `submit_to_brain` 返回前
    就已派发，事后再置真会把"本轮结束复位"的断言弄成竞态（本文件踩过一次）。
    """
    connection = gateway.register_connection(sock)
    session = _new_session(ui_session_id)
    connection.sessions[ui_session_id] = session
    if mark_running:
        session.agent_running = True
    accepted_by = await gateway.submit_to_brain(session, "启动 SSE 泵", "normal")
    assert accepted_by == ACCEPTED_BY_OPENCODE_HTTP, accepted_by
    assert session.runtime_session_id == runtime_session_id
    await _wait_for(lambda: stub.count("GET", "/global/event") >= 1)
    return session


# ══════════════════════════════════════════════════════════════════════
# §1 submit_to_brain：真 POST ＋ 10 s grace
# ══════════════════════════════════════════════════════════════════════


async def test_建会话与发消息_请求形状逐字() -> None:
    """SB-01／SB-02：先 `POST /session`，再 `POST /session/{id}/message`。

    请求形状：建会话体为 `{title, agent}`，`agent` 取 `_ensure_runtime_session` 的
    `RUNTIME_SESSION_AGENT_NAME`；发消息体以 `parts` 起头；两跳都是 `POST` 且带
    `Content-Type`。
    """
    stub = _StubBrain(_brain_responder())
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        try:
            session = _new_session("s-1")
            accepted_by = await gateway.submit_to_brain(session, "你好", "normal")

            assert accepted_by == ACCEPTED_BY_OPENCODE_HTTP
            assert session.runtime_session_id == "rs-1"

            posts = stub.posts()
            assert [request.path for request in posts] == [
                "/session",
                "/session/rs-1/message",
            ], posts
            create, message = posts
            assert create.method == "POST"
            assert create.header("content-type") == "application/json"
            assert create.header("authorization") is None
            assert create.json() == {"title": "s-1", "agent": NEW_SESSION_AGENT}

            assert message.method == "POST"
            assert message.header("content-type") == "application/json"
            assert message.header("authorization") is None
            assert message.json() == {"parts": [{"type": "text", "text": "你好"}]}
        finally:
            await _close_gateway(gateway)


async def test_运行时会话_id_按_path_段转义() -> None:
    """SB-02（转义）：id 含 `/` 与空格时，URL 路径段必须是 `rs%2F1%202`（不转义会拆成两段路径）。

    本包对 id 做 URL 路径段转义（防御性收紧）。
    """
    stub = _StubBrain(_brain_responder(session_id="rs/1 2"))
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        try:
            session = _new_session("s-1")
            accepted_by = await gateway.submit_to_brain(session, "hi", "normal")
            assert accepted_by == ACCEPTED_BY_OPENCODE_HTTP
            posts = stub.posts()
            assert [request.path for request in posts] == [
                "/session",
                "/session/rs%2F1%202/message",
            ], posts
        finally:
            await _close_gateway(gateway)


async def test_凭据成对设置后_两跳都带_Basic_头() -> None:
    """SB-03：`set_opencode_url(url, u, p)` 之后，建会话与发消息两跳都带 Basic 认证。

    判据：凭据参数成对生效后，两跳请求都带 `Authorization: Basic`。
    """
    stub = _StubBrain(_brain_responder())
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url, "u", "p")
        try:
            session = _new_session("s-1")
            await gateway.submit_to_brain(session, "hi", "normal")
            expected = "Basic dTpw"  # base64("u:p")
            posts = stub.posts()
            assert len(posts) == 2, posts
            for request in posts:
                assert request.header("authorization") == expected, request
        finally:
            await _close_gateway(gateway)


async def test_窗口内2xx_回opencode_http_且收帧带真值() -> None:
    """SB-04：窗口内 2xx ⇒ 收帧 `message_accepted.accepted_by == "opencode_http"`。
    """
    stub = _StubBrain(_brain_responder())
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        sock = _RecordingSocket()
        gateway.register_connection(sock)
        try:
            await gateway.handle_chat_message(
                sock,
                {
                    "type": "message",
                    "content": "你好",
                    "session_id": "s-1",
                    "client_message_id": "c-1",
                },
            )
            assert [frame["type"] for frame in sock.frames] == [
                "message_received",
                "message_accepted",
            ], sock.frames
            accepted = sock.frames[1]
            assert list(accepted.keys()) == [
                "type",
                "client_message_id",
                "session_id",
                "runtime_session_id",
                "accepted_by",
            ], accepted
            assert accepted["client_message_id"] == "c-1"
            assert accepted["session_id"] == "s-1"
            assert accepted["runtime_session_id"] == "rs-1"
            assert accepted["accepted_by"] == ACCEPTED_BY_OPENCODE_HTTP
            sessions = gateway.all_sessions()
            assert len(sessions) == 1
            assert sessions[0].agent_running is True
        finally:
            gateway.unregister_connection(sock)
            await asyncio.sleep(0)


async def test_10秒宽限窗口_不判失败_回grace_window_且后台失败落日志(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """SB-05：脑在 10 s 内不回 ⇒ `grace_window`（**不判失败**）；之后的后台失败必须落日志。

    判据：`SEND_ACCEPT_TIMEOUT_SECONDS` 为 10 s；宽限窗口内回 `ACCEPTED_BY_GRACE_WINDOW`；
    之后的后台失败落 `background rejected` 日志。

    ★ 按真实 10 s 跑（实现没有超时注入点，不许改小常量当通过）。
    """

    def slow_responder(record: _RecordedRequest) -> tuple[int, Any]:
        if record.path.endswith("/message"):
            time.sleep(10.6)
            return 500, {"error": "boom"}
        return 200, {"id": "rs-1"}

    stub = _StubBrain(slow_responder)
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        try:
            session = _new_session("s-1", runtime_session_id="rs-1")
            started = time.monotonic()
            with caplog.at_level(logging.INFO, logger="server.agent_gateway"):
                accepted_by = await gateway.submit_to_brain(session, "慢消息", "normal")
                elapsed = time.monotonic() - started
                assert accepted_by == ACCEPTED_BY_GRACE_WINDOW
                assert SEND_ACCEPT_TIMEOUT_SECONDS == 10.0, SEND_ACCEPT_TIMEOUT_SECONDS
                assert GRACE_WINDOW_LOWER_BOUND_SECONDS <= elapsed < GRACE_WINDOW_UPPER_BOUND_SECONDS, (
                    f"10 s grace 的返回时刻不对：{elapsed:.2f}s"
                )
                await _wait_for(
                    lambda: any(
                        "background rejected" in record.getMessage()
                        for record in caplog.records
                    ),
                    timeout=5.0,
                )
        finally:
            await _close_gateway(gateway)


def test_连接失败_错误帧_NETWORK_UNREACHABLE_可重试_且会话忙态复位(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """SB-06／SB-10：连接失败 ⇒ 错误帧（`NETWORK_UNREACHABLE`、retryable、通用文案、带会话 id）；
    会话忙态与投递记录复位；失败有 ERROR 日志；连接不死。
    """
    closed_port = _closed_port()
    monkeypatch.setenv("OPENCODE_URL", f"http://127.0.0.1:{closed_port}")
    workspace = tmp_path / "ws"
    workspace.mkdir(parents=True, exist_ok=True)
    client = TestClient(create_app(workspace / "canvas.json"))

    with caplog.at_level(logging.ERROR, logger="server.agent_gateway"):
        with client.websocket_connect(WS_PATH) as websocket:
            websocket.send_text(
                json.dumps(
                    {
                        "type": "message",
                        "content": "hi",
                        "session_id": "s-1",
                        "client_message_id": "c-1",
                    }
                )
            )
            assert json.loads(websocket.receive_text())["type"] == "message_received"
            error = json.loads(websocket.receive_text())

            assert list(error.keys()) == ["type", "content", "session_id", "error"], error
            assert error["type"] == "error"
            assert error["session_id"] == "s-1"
            assert error["content"] == NETWORK_UNAVAILABLE_MESSAGE
            assert error["error"] == {
                "error_code": NETWORK_UNREACHABLE,
                "user_message": NETWORK_UNAVAILABLE_MESSAGE,
                "retryable": True,
            }
            sessions = client.app.state.agent_gateway.all_sessions()
            assert len(sessions) == 1
            assert sessions[0].agent_running is False
            assert sessions[0].active_delivery is None

            # 连接不死：再来一条（同样失败）仍然先回 message_received。
            websocket.send_text(
                json.dumps(
                    {
                        "type": "message",
                        "content": "第二次",
                        "session_id": "s-1",
                        "client_message_id": "c-2",
                    }
                )
            )
            assert json.loads(websocket.receive_text())["type"] == "message_received"

    assert any(
        record.levelno == logging.ERROR and "NETWORK_UNREACHABLE" in record.getMessage()
        for record in caplog.records
    ), [record.getMessage() for record in caplog.records]


async def test_超时_映射_NETWORK_TIMEOUT(monkeypatch: pytest.MonkeyPatch) -> None:
    """SB-07：连接超时 ⇒ `NETWORK_TIMEOUT`／`The request timed out. Please retry.`／retryable。

    monkeypatch 的理由见文件头（黑洞地址不可控）。

    ★ 产品 2026-10-23（`ea1a84be`）在发消息前加了 **SSE 流就绪闸**：流没就绪就先回
      `RUNTIME_STREAM_ERROR`，根本到不了 POST。本格用本机 stub 把
      `/global/event` 拉就绪（真连接，不走私有事件），再只把 POST 那一跳换成超时——
      测的仍是「POST 超时 → NETWORK_TIMEOUT」的映射。
    """
    stub = _StubBrain(_brain_responder())
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        try:
            async def _raise_timeout(*_args: Any, **_kwargs: Any) -> httpx.Response:
                raise httpx.ConnectTimeout("simulated connect timeout")

            monkeypatch.setattr(gateway, "_post_brain_message", _raise_timeout)
            session = _new_session("s-1", runtime_session_id="rs-1")
            with pytest.raises(BrainDeliveryError) as excinfo:
                await gateway.submit_to_brain(session, "hi", "normal")
            error = excinfo.value
            assert error.error_code == NETWORK_TIMEOUT
            assert error.user_message == NETWORK_TIMEOUT_MESSAGE
            assert error.retryable is True
            # 就绪闸确实被 stub SSE 满足过：这一格不是被"流没就绪"提前挡下的假绿。
            assert stub.count("GET", "/global/event") >= 1
        finally:
            await _close_gateway(gateway)


async def test_非2xx_4xx会话错误_5xx流错误_文案逐字() -> None:
    """SB-08：4xx → `RUNTIME_SESSION_ERROR`；5xx → `RUNTIME_STREAM_ERROR`；两档都可重试、文案通用。

    建会话那一跳与发消息那一跳同表。
    """
    cases = [
        ("建会话 404", _brain_responder(session_status=404), None, RUNTIME_SESSION_ERROR),
        ("建会话 500", _brain_responder(session_status=500), None, RUNTIME_STREAM_ERROR),
        (
            "发消息 500",
            _brain_responder(message_status=500),
            "rs-1",
            RUNTIME_STREAM_ERROR,
        ),
        (
            "发消息 404",
            _brain_responder(message_status=404),
            "rs-1",
            RUNTIME_SESSION_ERROR,
        ),
    ]
    for label, responder, runtime_session_id, expected_code in cases:
        stub = _StubBrain(responder)
        with stub:
            gateway = AgentGateway()
            gateway.set_opencode_url(stub.url)
            try:
                session = _new_session("s-1", runtime_session_id=runtime_session_id)
                with pytest.raises(BrainDeliveryError) as excinfo:
                    await gateway.submit_to_brain(session, "hi", "normal")
                error = excinfo.value
                assert error.error_code == expected_code, (label, error.error_code)
                assert error.user_message == GENERIC_RUNTIME_MESSAGE, label
                assert error.retryable is True, label
            finally:
                await _close_gateway(gateway)


def test_非2xx_错误帧带对应错误码与可重试(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SB-08（帧面）：脑回 500 ⇒ 客户端看到 `RUNTIME_STREAM_ERROR` ＋ `retryable: true`。

    5xx 归一到 `RUNTIME_STREAM_ERROR`，失败翻成 error 帧。上一格验异常对象，
    这一格验**出网的那一帧**。
    """
    stub = _StubBrain(_brain_responder(session_status=500))
    with stub:
        monkeypatch.setenv("OPENCODE_URL", stub.url)
        workspace = tmp_path / "ws"
        workspace.mkdir(parents=True, exist_ok=True)
        client = TestClient(create_app(workspace / "canvas.json"))
        with client.websocket_connect(WS_PATH) as websocket:
            websocket.send_text(
                json.dumps(
                    {
                        "type": "message",
                        "content": "hi",
                        "session_id": "s-1",
                        "client_message_id": "c-1",
                    }
                )
            )
            assert json.loads(websocket.receive_text())["type"] == "message_received"
            frame = json.loads(websocket.receive_text())
            assert frame["type"] == "error"
            assert frame["session_id"] == "s-1"
            assert frame["content"] == GENERIC_RUNTIME_MESSAGE
            assert frame["error"] == {
                "error_code": RUNTIME_STREAM_ERROR,
                "user_message": GENERIC_RUNTIME_MESSAGE,
                "retryable": True,
            }


async def test_建会话坏JSON或缺id_会话错误_可重试() -> None:
    """SB-09：建会话 200 但体不是 JSON／缺 `id` ⇒ `RUNTIME_SESSION_ERROR`（不许拿 None 继续）。

    判据：`_ensure_runtime_session` 对建会话返回体的校验。
    """
    cases = [
        ("坏 JSON", b"not-json"),
        ("缺 id", {"ok": 1}),
    ]
    for label, payload in cases:
        stub = _StubBrain(_brain_responder(session_payload=payload))
        with stub:
            gateway = AgentGateway()
            gateway.set_opencode_url(stub.url)
            try:
                session = _new_session("s-1")
                with pytest.raises(BrainDeliveryError) as excinfo:
                    await gateway.submit_to_brain(session, "hi", "normal")
                error = excinfo.value
                assert error.error_code == RUNTIME_SESSION_ERROR, label
                assert error.user_message == GENERIC_RUNTIME_MESSAGE, label
                assert error.retryable is True, label
                assert session.runtime_session_id is None, label
                # 建会话失败后不许再打 `/message`。
                assert not any(
                    request.path.endswith("/message") for request in stub.posts()
                ), label
            finally:
                await _close_gateway(gateway)


# ══════════════════════════════════════════════════════════════════════
# §2 SSE → WS 推帧
# ══════════════════════════════════════════════════════════════════════


async def test_SSE转WS_三类帧_键序与顺序() -> None:
    """SE-01／SE-02／SE-05／SE-08：`part_delta` → `part_delta` → `session_idle` 保序、键序固定。

    判据：SSE 只认 `data:` 行；`part_delta` 出 `type`/`partId`/`delta` 三键；根
    `session_idle` 出 `type`/`session_id` 两键，`session_id` 由 gateway 补为末键。
    """
    lines = [
        _sse_event(
            {
                "payload": {
                    "type": "message.part.delta",
                    "properties": {"sessionID": "rs-1", "partID": "p-1", "delta": "你"},
                }
            }
        ),
        "event: message.part.delta",  # 非 data: 行 ⇒ 跳过
        _sse_event(
            {
                "payload": {
                    "type": "message.part.delta",
                    "properties": {"sessionID": "rs-1", "partID": "p-1", "delta": "好"},
                }
            }
        ),
        _sse_event(
            {"payload": {"type": "session.idle", "properties": {"sessionID": "rs-1"}}}
        ),
    ]
    stub = _StubBrain(_brain_responder(), sse_lines=lines)
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        sock = _RecordingSocket()
        try:
            session = await _bind_session_over_http(
                gateway, sock, stub, mark_running=True
            )
            await _wait_for(lambda: len(sock.frames) >= 3)

            first, second, idle = sock.frames[:3]
            assert list(first.keys()) == ["type", "partId", "delta", "session_id"], first
            assert first == {
                "type": "part_delta",
                "partId": "p-1",
                "delta": "你",
                "session_id": "s-1",
            }
            assert second == {
                "type": "part_delta",
                "partId": "p-1",
                "delta": "好",
                "session_id": "s-1",
            }
            assert list(idle.keys()) == ["type", "session_id"], idle
            assert idle == {"type": "session_idle", "session_id": "s-1"}
            assert session.agent_running is False
            assert session.active_delivery is None

            # 保序且不多发：给泵一点时间，帧数仍是 3。
            await asyncio.sleep(0.15)
            assert len(sock.frames) == 3, sock.frames
        finally:
            gateway.unregister_connection(sock)
            await asyncio.sleep(0)


async def test_SSE降级_坏行_未知事件_空delta_无会话id_不发帧() -> None:
    """SE-06／SE-08：坏 JSON／未知事件／空 delta／缺 partID／未绑定会话 ⇒ 一条帧都不发；
    后续合法事件照常。

    判据：坏 JSON 行跳过；空 delta／空 partId 有守卫；无可认 session 的事件丢弃。
    """
    empty_delta = _sse_event(
        {
            "payload": {
                "type": "message.part.delta",
                "properties": {"sessionID": "rs-1", "partID": "p-1", "delta": ""},
            }
        }
    )
    missing_part = _sse_event(
        {
            "payload": {
                "type": "message.part.delta",
                "properties": {"sessionID": "rs-1", "delta": "x"},
            }
        }
    )
    foreign_session = _sse_event(
        {
            "payload": {
                "type": "message.part.delta",
                "properties": {"sessionID": "rs-未知", "partID": "p-2", "delta": "x"},
            }
        }
    )
    unknown_event = _sse_event(
        {
            "payload": {
                "type": "message.updated",
                "properties": {"sessionID": "rs-1"},
            }
        }
    )
    lines = [
        "data: 这不是 JSON",
        unknown_event,
        empty_delta,
        missing_part,
        foreign_session,
        ": 注释行不是 data:",
        "data:",
        _sse_event(
            {
                "payload": {
                    "type": "message.part.delta",
                    "properties": {"sessionID": "rs-1", "partID": "p-9", "delta": "OK"},
                }
            }
        ),
    ]
    stub = _StubBrain(_brain_responder(), sse_lines=lines)
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        sock = _RecordingSocket()
        try:
            await _bind_session_over_http(gateway, sock, stub)
            await _wait_for(lambda: len(sock.frames) >= 1)
            await asyncio.sleep(0.2)
            assert sock.frames == [
                {
                    "type": "part_delta",
                    "partId": "p-9",
                    "delta": "OK",
                    "session_id": "s-1",
                }
            ], sock.frames
        finally:
            gateway.unregister_connection(sock)
            await asyncio.sleep(0)


async def test_SSE子会话_入册后推childSessionId_子idle不清根忙态() -> None:
    """SE-03：`session.created` 入册子会话；子 idle 带 `childSessionId`，**不清根忙态**。

    判据：子会话 idle 帧带 `childSessionId`；`session_id` 由 gateway 补。
    """
    lines = [
        _sse_event(
            {
                "payload": {
                    "type": "session.created",
                    "properties": {"info": {"id": "child-1", "parentID": "rs-1"}},
                }
            }
        ),
        _sse_event(
            {
                "payload": {
                    "type": "message.part.delta",
                    "properties": {"sessionID": "child-1", "partID": "p-1", "delta": "子"},
                }
            }
        ),
        _sse_event(
            {"payload": {"type": "session.idle", "properties": {"sessionID": "child-1"}}}
        ),
    ]
    stub = _StubBrain(_brain_responder(), sse_lines=lines)
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        sock = _RecordingSocket()
        try:
            session = await _bind_session_over_http(
                gateway, sock, stub, mark_running=True
            )
            await _wait_for(lambda: len(sock.frames) >= 2)

            delta, child_idle = sock.frames[:2]
            assert delta == {
                "type": "part_delta",
                "partId": "p-1",
                "delta": "子",
                "session_id": "s-1",
            }
            assert list(child_idle.keys()) == [
                "type",
                "childSessionId",
                "session_id",
            ], child_idle
            assert child_idle == {
                "type": "session_idle",
                "childSessionId": "child-1",
                "session_id": "s-1",
            }
            # 子 idle 不是本轮结束：根忙态必须不变。
            assert session.agent_running is True, "子会话 idle 不许清根会话忙态"
        finally:
            gateway.unregister_connection(sock)
            await asyncio.sleep(0)


async def test_SSE_session_error_只出通用文案_原始错误只进日志(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """SE-04：`session.error` → `session_error` 帧（通用文案）；provider 原始错误**不出网**、只进日志。

    判据：`session_error` 帧带 `RUNTIME_SESSION_ERROR` ＋ 通用文案 ＋ retryable；渲染端
    消费者也认这一型。

    ★ 产品 2026-10-23（`ea1a84be`）把 `error` 口径改为帧名 `session_error`
      （`error` 那型留给连接级/重启级失败）——
      本用例随产品改为新帧形；键序＝`type/content/error` 后由 gateway 补 `session_id`。
    """
    private_text = "provider boom 私有内容"
    lines = [
        _sse_event(
            {
                "payload": {
                    "type": "session.error",
                    "properties": {
                        "sessionID": "rs-1",
                        "error": {"data": {"message": private_text}},
                    },
                }
            }
        )
    ]
    stub = _StubBrain(_brain_responder(), sse_lines=lines)
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        sock = _RecordingSocket()
        try:
            session = await _bind_session_over_http(
                gateway, sock, stub, mark_running=True
            )
            with caplog.at_level(logging.WARNING, logger="server.agent_gateway"):
                await _wait_for(lambda: len(sock.frames) >= 1)
            frame = sock.frames[0]
            assert list(frame.keys()) == ["type", "content", "error", "session_id"], frame
            assert frame["type"] == "session_error"
            assert frame["content"] == GENERIC_RUNTIME_MESSAGE
            assert frame["session_id"] == "s-1"
            assert frame["error"] == {
                "error_code": RUNTIME_SESSION_ERROR,
                "user_message": GENERIC_RUNTIME_MESSAGE,
                "retryable": True,
            }
            assert private_text not in json.dumps(frame, ensure_ascii=False), frame
            assert any(
                private_text in record.getMessage() for record in caplog.records
            ), [record.getMessage() for record in caplog.records]
            assert session.agent_running is False
            assert session.active_delivery is None
        finally:
            gateway.unregister_connection(sock)
            await asyncio.sleep(0)


async def test_SSE断线_只播报一次_NETWORK_UNREACHABLE_且复位忙态() -> None:
    """SE-07：SSE 传输层断流 ⇒ 每个失败期**一条** `error`（`NETWORK_UNREACHABLE`、可重试）；
    **带 `session_id`**（渲染端只处理解析得出 sid 的 error 帧）；会话忙态复位；
    退避重连期间不刷屏。

    判据：断线计数/日志；每个失败期只播报一次；只通知正在跑的会话。

    ★ 产品 2026-10-23（`ea1a84be`）把旧口径（连接级、**不带** `session_id`）改为
      **按会话播报**：不带 sid 的 error 到不了渲染端 `handleRootErrorMessage`，忙态解不开。
      注意此帧仍是 `error` 型（连接级失败那一型），不是 `session_error`。
    """
    stub = _StubBrain(
        _brain_responder(),
        sse_lines=[
            _sse_event(
                {
                    "payload": {
                        "type": "message.part.delta",
                        "properties": {"sessionID": "rs-1", "partID": "p-1", "delta": "x"},
                    }
                }
            )
        ],
        sse_truncate=True,
    )
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        sock = _RecordingSocket()
        try:
            session = await _bind_session_over_http(
                gateway, sock, stub, mark_running=True
            )
            # 第一帧是 part_delta；断流之后应有一条连接级 error。
            await _wait_for(
                lambda: any(frame.get("type") == "error" for frame in sock.frames),
                timeout=5.0,
            )
            errors = [frame for frame in sock.frames if frame.get("type") == "error"]
            assert len(errors) == 1, sock.frames
            error = errors[0]
            assert list(error.keys()) == ["type", "content", "session_id", "error"], error
            assert error["session_id"] == "s-1", error
            assert error["content"] == NETWORK_UNAVAILABLE_MESSAGE
            assert error["error"] == {
                "error_code": NETWORK_UNREACHABLE,
                "user_message": NETWORK_UNAVAILABLE_MESSAGE,
                "retryable": True,
            }
            assert session.agent_running is False
            assert session.active_delivery is None

            # 退避重连期间（1 s 起）不许刷屏：再等 1.5 s，error 仍只有一条。
            await asyncio.sleep(1.5)
            assert len([f for f in sock.frames if f.get("type") == "error"]) == 1, sock.frames
        finally:
            gateway.unregister_connection(sock)
            await asyncio.sleep(0)


async def test_SSE重复事件_不本地去重_原样按序转发() -> None:
    """SE-09：同一事件重复到达（同 `partID` 同 `delta`）⇒ 两帧都转发、顺序不变。

    本包**不本地去重**——`part_delta` 是增量语义，合并/去重属渲染端的 `partStore`
    （渲染端 WS 客户端＝缺口单 #1，未建）。这一条钉住"网关不做假设性丢弃"：
    宁可重复，不可吞字。
    """
    duplicate = _sse_event(
        {
            "payload": {
                "type": "message.part.delta",
                "properties": {"sessionID": "rs-1", "partID": "p-1", "delta": "重"},
            }
        }
    )
    stub = _StubBrain(_brain_responder(), sse_lines=[duplicate, duplicate])
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        sock = _RecordingSocket()
        try:
            await _bind_session_over_http(gateway, sock, stub)
            await _wait_for(lambda: len(sock.frames) >= 2)
            assert sock.frames == [
                {"type": "part_delta", "partId": "p-1", "delta": "重", "session_id": "s-1"},
                {"type": "part_delta", "partId": "p-1", "delta": "重", "session_id": "s-1"},
            ], sock.frames
        finally:
            gateway.unregister_connection(sock)
            await asyncio.sleep(0)


async def test_SSE乱序_idle先到_按到达顺序转发不重排() -> None:
    """SE-10：`session_idle` 先于 `part_delta` 到达 ⇒ **按到达顺序**转发，网关不重排。

    网关是透传层，没有"这一轮属于谁"的排序依据；重排会把"晚到的增量"吞掉或挪到
    下一轮。降级方式＝照到达顺序发（渲染端按帧序自处）。
    """
    lines = [
        _sse_event(
            {"payload": {"type": "session.idle", "properties": {"sessionID": "rs-1"}}}
        ),
        _sse_event(
            {
                "payload": {
                    "type": "message.part.delta",
                    "properties": {"sessionID": "rs-1", "partID": "p-1", "delta": "晚"},
                }
            }
        ),
    ]
    stub = _StubBrain(_brain_responder(), sse_lines=lines)
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        sock = _RecordingSocket()
        try:
            session = await _bind_session_over_http(
                gateway, sock, stub, mark_running=True
            )
            await _wait_for(lambda: len(sock.frames) >= 2)
            assert [frame["type"] for frame in sock.frames[:2]] == [
                "session_idle",
                "part_delta",
            ], sock.frames
            assert sock.frames[1]["delta"] == "晚"
            assert session.agent_running is False, "idle 已经清忙态；晚到的增量照发"
        finally:
            gateway.unregister_connection(sock)
            await asyncio.sleep(0)


# ══════════════════════════════════════════════════════════════════════
# §3 优先级：OPENCODE_URL env vs POST /api/runtime/opencode-url
# ══════════════════════════════════════════════════════════════════════


def test_OPENCODE_URL_env_构造时生效_非法值被忽略并落日志(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """PR-01：env 在构造时生效（去尾斜杠）；非法 env **忽略＋ERROR 日志**，回落缺省。

    判据：缺省 `http://127.0.0.1:4096`；非法值忽略并落 ERROR 日志。
    """
    monkeypatch.setenv("OPENCODE_URL", "http://127.0.0.1:4998/")
    assert AgentGateway().opencode_url == "http://127.0.0.1:4998"

    monkeypatch.setenv("OPENCODE_URL", "file:///etc/passwd")
    with caplog.at_level(logging.ERROR, logger="server.agent_gateway"):
        gateway = AgentGateway()
    assert gateway.opencode_url == DEFAULT_OPENCODE_URL == DEFAULT_OPENCODE_URL_LITERAL
    assert any(
        record.levelno == logging.ERROR and "OPENCODE_URL" in record.getMessage()
        for record in caplog.records
    ), [record.getMessage() for record in caplog.records]


def test_OPENCODE_URL_env_只在构造时读一次_运行时入口是路由(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PR-08：env 是**构造时快照**；进程内改 env 不影响已建网关。

    运行时唯一入口是 `POST /api/runtime/opencode-url`（桌面壳在脑健康后调它）；
    `os.environ` 的后续变化不参与裁决。
    """
    gateway = AgentGateway()
    assert gateway.opencode_url == DEFAULT_OPENCODE_URL_LITERAL

    monkeypatch.setenv("OPENCODE_URL", "http://127.0.0.1:4997")
    assert gateway.opencode_url == DEFAULT_OPENCODE_URL_LITERAL, "构造后改 env 不许生效"

    gateway.set_opencode_url("http://127.0.0.1:4996")
    assert gateway.opencode_url == "http://127.0.0.1:4996", "运行时入口必须立即生效"


async def test_路由_覆盖env_切换后下一跳与SSE泵都走新地址() -> None:
    """PR-02／PR-03：路由设置覆盖 env；已绑定会话时切换 ⇒ 泵重启、下一发立即走新地址。

    判据：`set_opencode_url` 生效；已绑定会话时泵重启。
    """
    responder = _brain_responder()
    with _StubBrain(responder) as env_stub, _StubBrain(responder) as route_stub:
        # env 指 A；路由设置指 B ⇒ 构造后立即是 B（路由 > env）。
        gateway = AgentGateway()
        gateway.set_opencode_url(route_stub.url)
        sock = _RecordingSocket()
        try:
            session = await _bind_session_over_http(gateway, sock, route_stub)
            assert gateway.opencode_url == route_stub.url
            assert route_stub.count("POST", "/session") == 1
            assert env_stub.posts() == [], env_stub.posts

            # 切回 A：已绑定会话 ⇒ 泵必须重启到 A，下一发消息也走 A。
            gateway.set_opencode_url(env_stub.url)
            assert gateway.opencode_url == env_stub.url
            await _wait_for(lambda: env_stub.count("GET", "/global/event") >= 1, timeout=3.0)

            accepted_by = await gateway.submit_to_brain(session, "第二条", "normal")
            assert accepted_by == ACCEPTED_BY_OPENCODE_HTTP
            assert env_stub.count("POST", "/session/rs-1/message") == 1
            # 切换后的这一发**没有**再打到旧地址：旧 stub 上仍只有绑会话时那一发。
            assert route_stub.count("POST", "/session/rs-1/message") == 1
        finally:
            gateway.unregister_connection(sock)
            await asyncio.sleep(0)


def test_路由_非法URL与凭据形状_回400(tmp_path: Path) -> None:
    """PR-04／PR-05：非法 URL、凭据不成对/空串/非字符串 ⇒ 400 `INVALID_REQUEST`，且地址不变。

    判据：`normalize_opencode_url` 与 `set_opencode_url` 的校验。
    """
    workspace = tmp_path / "ws"
    workspace.mkdir(parents=True, exist_ok=True)
    client = TestClient(create_app(workspace / "canvas.json"))
    gateway = client.app.state.agent_gateway
    before = gateway.opencode_url

    bad_bodies: list[tuple[str, dict[str, Any]]] = [
        ("空串", {"url": ""}),
        ("非 http(s)", {"url": "file:///etc/passwd"}),
        ("javascript", {"url": "javascript:alert(1)"}),
        ("无 host", {"url": "http://"}),
        ("带 query", {"url": "http://127.0.0.1:4096/?q=1"}),
        ("非字符串", {"url": 42}),
        ("只给用户名", {"url": "http://127.0.0.1:4999", "username": "u"}),
        ("只给密码", {"url": "http://127.0.0.1:4999", "password": "p"}),
        ("空凭据", {"url": "http://127.0.0.1:4999", "username": "", "password": ""}),
        ("凭据非字符串", {"url": "http://127.0.0.1:4999", "username": 5, "password": "p"}),
    ]
    for label, body in bad_bodies:
        response = client.post(OPENCODE_URL_ROUTE_PATH, json=body)
        assert response.status_code == 400, (label, response.status_code, response.text)
        assert response.json()["code"] == "INVALID_REQUEST", (label, response.json())
        assert gateway.opencode_url == before, label

    ok = client.post(
        OPENCODE_URL_ROUTE_PATH,
        json={"url": "http://127.0.0.1:4999", "username": "u", "password": "p"},
    )
    assert ok.status_code == 201, ok.text
    assert ok.json() == {"ok": True}
    assert gateway.opencode_url == "http://127.0.0.1:4999"


def test_路由_畸形JSON_非对象_超大body(tmp_path: Path) -> None:
    """PR-06：畸形 JSON → 400 `INVALID_JSON`；非对象 → 400 `INVALID_REQUEST`；
    体 > 64 KiB → 413 `PAYLOAD_TOO_LARGE`。

    判据：`src/server/routers/runtime.py` 的输入校验；限额
    `RUNTIME_OPENCODE_URL_BODY_LIMIT_BYTES`。
    """
    workspace = tmp_path / "ws"
    workspace.mkdir(parents=True, exist_ok=True)
    client = TestClient(create_app(workspace / "canvas.json"))

    malformed = client.post(
        OPENCODE_URL_ROUTE_PATH,
        content=b"{not json",
        headers={"Content-Type": "application/json"},
    )
    assert malformed.status_code == 400, malformed.text
    assert malformed.json() == {"code": "INVALID_JSON"}

    not_object = client.post(OPENCODE_URL_ROUTE_PATH, json=[1, 2])
    assert not_object.status_code == 400, not_object.text
    assert not_object.json()["code"] == "INVALID_REQUEST"

    oversized = client.post(
        OPENCODE_URL_ROUTE_PATH,
        content=b" " * (64 * 1024 + 1),
        headers={"Content-Type": "application/json"},
    )
    assert oversized.status_code == 413, oversized.text
    assert oversized.json() == {"code": "PAYLOAD_TOO_LARGE"}


# ══════════════════════════════════════════════════════════════════════
# P-234 终态兜底：脑的回合结束了，但 SSE 没给终态
# ══════════════════════════════════════════════════════════════════════
#
# 场景：模型回空流 ⇒ assistant 只有 `step-finish`，没有
# text / tool / error；OpenCode 当正常结束（`POST /message` 200 返回），
# **SSE 上没有 `session.idle`** ⇒ 网关一条终态都没发 ⇒ UI 永久忙。
#
# 判据：回合结束有两个可观测信号——
#   ① 脑的 `POST /session/{id}/message` 返回（整轮 turn 结束，见
#      `_post_brain_message` docstring：`read=None`，一直挂到回合结束）；
#   ② SSE 上游正常 EOF / 异常（`_consume_brain_stream` 的出口）。
# 两者都要兜底：**有内容→完成；无内容→空回复（不是失败）；异常→失败**；
# 已有终态时**不许重复发**。

# 空回复的空态文案（产品面字符串；测试写字面量，不从被测件 import）。
P234_EMPTY_REPLY_NOTICE = "模型这次没有返回内容。"
P234_TERMINAL_TYPES = frozenset({"session_idle", "session_cancelled", "done", "error"})


def _step_finish_event() -> str:
    """`message.part.updated` 的 step-finish（空流回合里 assistant 只有这一型）。"""
    return _sse_event(
        {
            "payload": {
                "type": "message.part.updated",
                "properties": {
                    "sessionID": "rs-1",
                    "part": {"id": "step-1", "type": "step-finish", "reason": "stop"},
                },
            }
        }
    )


def _text_part_event(text: str) -> str:
    """一条助手 text part（有内容的那一档）。"""
    return _sse_event(
        {
            "payload": {
                "type": "message.part.updated",
                "properties": {
                    "sessionID": "rs-1",
                    "part": {"id": "p-text", "type": "text", "text": text},
                },
            }
        }
    )


def _session_idle_event() -> str:
    return _sse_event(
        {"payload": {"type": "session.idle", "properties": {"sessionID": "rs-1"}}}
    )


def _terminal_frames(frames: "list[dict[str, Any]]") -> "list[dict[str, Any]]":
    return [frame for frame in frames if frame.get("type") in P234_TERMINAL_TYPES]


async def test_P234_回合结束仍无终态_无内容补空回复_且只补一次() -> None:
    """P-234 主案：`POST /message` 返回（回合结束）＋ 流里只有 `step-finish` ⇒ 必须补终态。

    场景顺序：SSE 只有 step-finish、没有 text/error/idle；POST 在 2 s 内 200。
    期望：给一条**空回复**终态（明确的空态，不是失败）——
    一条 text part 承载空态文案，随后 `session_idle` 收口；只发一次。
    """
    message_gate = threading.Event()

    def responder(record: _RecordedRequest) -> "tuple[int, Any]":
        if record.path == "/session":
            return 200, {"id": "rs-1"}
        if record.path.endswith("/message"):
            # 挂住，模拟 OpenCode「POST 一直挂到整轮 turn 结束」。
            message_gate.wait(10.0)
            return 200, {}
        return 200, {}

    stub = _StubBrain(responder, sse_lines=[_step_finish_event()], sse_hold_seconds=30.0)
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        gateway.send_accept_timeout_seconds = 0.05
        gateway.turn_end_finalize_grace_seconds = 0.1
        sock = _RecordingSocket()
        try:
            connection = gateway.register_connection(sock)
            session = _new_session("s-1")
            connection.sessions["s-1"] = session
            session.agent_running = True
            accepted_by = await gateway.submit_to_brain(session, "你好", "normal")
            assert accepted_by == ACCEPTED_BY_GRACE_WINDOW, accepted_by
            await _wait_for(lambda: stub.count("GET", "/global/event") >= 1)
            # 先让 step-finish 到：整轮里就这一条 part，**没有任何终态**。
            await _wait_for(
                lambda: any(
                    frame.get("part", {}).get("type") == "step-finish"
                    for frame in sock.frames
                    if isinstance(frame.get("part"), dict)
                )
            )
            message_gate.set()  # 回合结束（POST 返回）

            await _wait_for(
                lambda: any(frame.get("type") == "session_idle" for frame in sock.frames),
                timeout=5.0,
            )
            terminals = _terminal_frames(sock.frames)
            assert len(terminals) == 1, sock.frames
            assert terminals[0] == {"type": "session_idle", "session_id": "s-1"}
            notices = [
                frame
                for frame in sock.frames
                if frame.get("type") == "part_updated"
                and isinstance(frame.get("part"), dict)
                and frame["part"].get("type") == "text"
                and frame["part"].get("text") == P234_EMPTY_REPLY_NOTICE
            ]
            assert len(notices) == 1, sock.frames
            assert session.agent_running is False
            assert session.active_delivery is None
            # 兜底只补一次：再等一个窗口，终态仍然只有一条。
            await asyncio.sleep(0.4)
            assert len(_terminal_frames(sock.frames)) == 1, sock.frames
        finally:
            message_gate.set()
            gateway.unregister_connection(sock)
            await asyncio.sleep(0)


async def test_P234_回合结束仍无终态_有内容补完成终态() -> None:
    """有内容 → 补**完成**终态（不冒空回复）。"""
    message_gate = threading.Event()

    def responder(record: _RecordedRequest) -> "tuple[int, Any]":
        if record.path == "/session":
            return 200, {"id": "rs-1"}
        if record.path.endswith("/message"):
            message_gate.wait(10.0)
            return 200, {}
        return 200, {}

    stub = _StubBrain(
        responder,
        sse_lines=[_text_part_event("你好呀"), _step_finish_event()],
        sse_hold_seconds=30.0,
    )
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        gateway.send_accept_timeout_seconds = 0.05
        gateway.turn_end_finalize_grace_seconds = 0.1
        sock = _RecordingSocket()
        try:
            connection = gateway.register_connection(sock)
            session = _new_session("s-1")
            connection.sessions["s-1"] = session
            session.agent_running = True
            assert (
                await gateway.submit_to_brain(session, "你好", "normal")
                == ACCEPTED_BY_GRACE_WINDOW
            )
            await _wait_for(
                lambda: any(
                    frame.get("part", {}).get("type") == "text"
                    for frame in sock.frames
                    if isinstance(frame.get("part"), dict)
                )
            )
            message_gate.set()
            await _wait_for(
                lambda: any(frame.get("type") == "session_idle" for frame in sock.frames),
                timeout=5.0,
            )
            terminals = _terminal_frames(sock.frames)
            assert len(terminals) == 1, sock.frames
            assert terminals[0] == {"type": "session_idle", "session_id": "s-1"}
            assert not any(
                frame.get("part", {}).get("text") == P234_EMPTY_REPLY_NOTICE
                for frame in sock.frames
                if isinstance(frame.get("part"), dict)
            ), sock.frames
        finally:
            message_gate.set()
            gateway.unregister_connection(sock)
            await asyncio.sleep(0)


async def test_P234_上游正常EOF_没有终态_补终态() -> None:
    """SSE 上游**正常 EOF**（服务端关流）⇒ 本轮不会再有终态：按"无内容→空回复"补。

    与上一条分开测：这里把 POST 兜底窗口调到很大，只让 EOF 那一跳生效。
    """
    stub = _StubBrain(
        _brain_responder(),
        sse_lines=[_step_finish_event()],
        sse_hold_seconds=0.2,
    )
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        gateway.turn_end_finalize_grace_seconds = 30.0
        sock = _RecordingSocket()
        try:
            session = await _bind_session_over_http(
                gateway, sock, stub, mark_running=True
            )
            await _wait_for(
                lambda: any(frame.get("type") == "session_idle" for frame in sock.frames),
                timeout=5.0,
            )
            assert session.turn_terminal_sent is True
            terminals = _terminal_frames(sock.frames)
            assert len(terminals) == 1, sock.frames
            assert terminals[0] == {"type": "session_idle", "session_id": "s-1"}
            assert any(
                frame.get("part", {}).get("text") == P234_EMPTY_REPLY_NOTICE
                for frame in sock.frames
                if isinstance(frame.get("part"), dict)
            ), sock.frames
        finally:
            gateway.unregister_connection(sock)
            await asyncio.sleep(0)


async def test_P234_已有终态时_兜底不补_终态只有一条() -> None:
    """正常回合（SSE 有 `session.idle`）⇒ 兜底不许再补一条终态。"""
    stub = _StubBrain(
        _brain_responder(),
        sse_lines=[_step_finish_event(), _session_idle_event()],
        sse_hold_seconds=30.0,
    )
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        gateway.turn_end_finalize_grace_seconds = 0.05
        sock = _RecordingSocket()
        try:
            await _bind_session_over_http(gateway, sock, stub, mark_running=True)
            await _wait_for(
                lambda: any(frame.get("type") == "session_idle" for frame in sock.frames),
                timeout=5.0,
            )
            # 超过兜底窗口，终态仍只有一条（不重复发）。
            await asyncio.sleep(0.3)
            terminals = _terminal_frames(sock.frames)
            assert len(terminals) == 1, sock.frames
            assert not any(
                frame.get("part", {}).get("text") == P234_EMPTY_REPLY_NOTICE
                for frame in sock.frames
                if isinstance(frame.get("part"), dict)
            ), sock.frames
        finally:
            gateway.unregister_connection(sock)
            await asyncio.sleep(0)


async def test_P234_上一轮的兜底窗口不许收口新一轮() -> None:
    """兜底带回合序号：第一轮排的收尾窗口在新一轮开始后必须作废。

    Why：POST 返回后要留收尾窗口（默认 2 s）；用户在这段窗口内又发一条时，旧窗口
    到点后看到的已经是**新一轮**——若收口，就会在新回合刚开时把它判结束（UI 提前解忙）。
    """
    second_message_gate = threading.Event()
    message_calls: list[int] = []

    def responder(record: _RecordedRequest) -> "tuple[int, Any]":
        if record.path == "/session":
            return 200, {"id": "rs-1"}
        if record.path.endswith("/message"):
            index = len(message_calls)
            message_calls.append(index)
            # 第一发立即返回（兜底窗口在 `submit_to_brain` 返回前就排好，确定性地
            # 属于第一轮）；第二发挂住，模拟第二轮还在跑。
            if index >= 1:
                second_message_gate.wait(10.0)
            return 200, {}
        return 200, {}

    stub = _StubBrain(responder, sse_lines=[], sse_hold_seconds=30.0)
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        gateway.send_accept_timeout_seconds = 0.5
        gateway.turn_end_finalize_grace_seconds = 0.3
        sock = _RecordingSocket()
        try:
            connection = gateway.register_connection(sock)
            session = _new_session("s-1")
            connection.sessions["s-1"] = session
            session.agent_running = True
            await gateway.submit_to_brain(session, "第一轮", "normal")
            # 第一轮的收尾窗口已排定（此时 turn_seq 仍是 1）——用实现自己的登记面
            # 等它落地，避免用 accepted_by 的时序去赌本地 stub 的响应快慢。
            await _wait_for(lambda: len(gateway._turn_finalize_handles) == 1)  # noqa: SLF001
            # 窗口还没到，第二轮已经开始（turn_seq 递增）。
            assert (
                await gateway.submit_to_brain(session, "第二轮", "normal")
                == ACCEPTED_BY_GRACE_WINDOW
            )
            # 等过第一轮的窗口：旧窗口必须作废，一条终态都不许发。
            await asyncio.sleep(0.4)
            assert sock.frames == [], sock.frames

            second_message_gate.set()  # 第二轮回合结束 ⇒ 它自己的兜底才收口
            await _wait_for(
                lambda: any(frame.get("type") == "session_idle" for frame in sock.frames),
                timeout=5.0,
            )
            assert len(_terminal_frames(sock.frames)) == 1, sock.frames
        finally:
            second_message_gate.set()
            gateway.unregister_connection(sock)
            await asyncio.sleep(0)


class _BlockingPartUpdatedSocket(_RecordingSocket):
    """第一条 `part_updated` 卡在 `send_text` 里（制造"兜底发帧中途"的确定性窗口，P2-2）。

    Why：真实终态要插在"认领/检查之后、第一条帧写出之前"；用阻塞写把这一刻钉住，
    测试线程此时调 `_push_session_idle`，就能确定性复现"检查与发送之间被插入"的竞态。
    """

    def __init__(self) -> None:
        super().__init__()
        self.blocked = asyncio.Event()
        self.release = asyncio.Event()
        self._blocked_once = False

    async def send_text(self, text: str) -> None:
        payload = json.loads(text)
        if not self._blocked_once and payload.get("type") == "part_updated":
            self._blocked_once = True
            self.blocked.set()
            await self.release.wait()
        await super().send_text(text)


async def test_P234_宽限回调晚于下一轮开始_不许把上一轮记到新轮上() -> None:
    """P1-1：第 1 轮的 POST 在**第 2 轮已开始之后**才返回 ⇒ 它的兜底窗口必须作废。

    场景：空流回合的 `POST /message` 在 10 s 宽限之后才回（走
    `_log_grace_window_result`）；若回调在回调执行时才读 `session.turn_seq`，就会读到
    **第 2 轮**的号，2 s 后把仍在跑的第 2 轮按"空回复"收口
    （复现帧序 `frames=['part_updated','session_idle']`）。
    """
    message_gates = [threading.Event(), threading.Event()]
    message_calls: list[int] = []

    def responder(record: _RecordedRequest) -> "tuple[int, Any]":
        if record.path == "/session":
            return 200, {"id": "rs-1"}
        if record.path.endswith("/message"):
            index = len(message_calls)
            message_calls.append(index)
            if index < len(message_gates):
                message_gates[index].wait(10.0)
            return 200, {}
        return 200, {}

    stub = _StubBrain(responder, sse_lines=[], sse_hold_seconds=30.0)
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        gateway.send_accept_timeout_seconds = 0.05
        gateway.turn_end_finalize_grace_seconds = 0.2
        sock = _RecordingSocket()
        try:
            connection = gateway.register_connection(sock)
            session = _new_session("s-1")
            connection.sessions["s-1"] = session
            session.agent_running = True
            # 两轮都走宽限窗口（POST 都被挂住）。
            assert (
                await gateway.submit_to_brain(session, "第一轮", "normal")
                == ACCEPTED_BY_GRACE_WINDOW
            )
            assert (
                await gateway.submit_to_brain(session, "第二轮", "normal")
                == ACCEPTED_BY_GRACE_WINDOW
            )
            # 第 1 轮的 POST 现在才返回——此时 turn_seq 已经是 2。
            message_gates[0].set()
            await asyncio.sleep(0.5)  # 过第 1 轮的兜底窗口
            assert sock.frames == [], (
                "第 1 轮的宽限回调把终态记到了第 2 轮头上：" + repr(sock.frames)
            )

            # 第 2 轮自己结束 （POST 返回）才允许它自己的兜底收口。
            message_gates[1].set()
            await _wait_for(
                lambda: any(frame.get("type") == "session_idle" for frame in sock.frames),
                timeout=5.0,
            )
            assert len(_terminal_frames(sock.frames)) == 1, sock.frames
            assert session.agent_running is False
        finally:
            for gate in message_gates:
                gate.set()
            gateway.unregister_connection(sock)
            await asyncio.sleep(0)


async def test_P234_取消失败已标终态_兜底到点只许有error帧() -> None:
    """P2-1：「已有终态不补」闸要有牙。

    场景：POST 200（兜底定时器在途）→ 用户取消、abort 500 ⇒ 错误帧已把 UI 收口
    （终态标记置真，但网关内部忙态保留）→ 定时器到点**只许**保留那条 error，
    不许再补空回复 `part_updated` / `session_idle`。
    """

    def responder(record: _RecordedRequest) -> "tuple[int, Any]":
        if record.path == "/session":
            return 200, {"id": "rs-1"}
        if record.path.endswith("/abort"):
            return 500, {"error": "abort failed"}
        return 200, {}

    stub = _StubBrain(responder, sse_lines=[], sse_hold_seconds=30.0)
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        # 窗口给足：abort 那一跳要走一次真 HTTP（本机回环），必须在定时器到点前完成，
        # 否则测的就不是"取消失败已标终态"而是"兜底先到"。
        gateway.turn_end_finalize_grace_seconds = 2.0
        sock = _RecordingSocket()
        try:
            connection = gateway.register_connection(sock)
            session = _new_session("s-1")
            connection.sessions["s-1"] = session
            session.agent_running = True
            assert (
                await gateway.submit_to_brain(session, "你好", "normal")
                == ACCEPTED_BY_OPENCODE_HTTP
            )
            await _wait_for(lambda: len(gateway._turn_finalize_handles) == 1)  # noqa: SLF001
            await gateway.handle_cancel(
                sock, {"type": "cancel", "session_id": "s-1"}
            )
            assert [frame["type"] for frame in sock.frames] == ["error"], sock.frames
            assert session.agent_running is True, "取消失败：忙态保留"

            # 过兜底窗口：终态闸已经关了，定时器不许再补。
            await asyncio.sleep(2.3)
            assert [frame["type"] for frame in sock.frames] == ["error"], sock.frames
            assert not any(
                frame.get("part", {}).get("type") == "text"
                for frame in sock.frames
                if isinstance(frame.get("part"), dict)
            ), sock.frames
        finally:
            gateway.unregister_connection(sock)
            await asyncio.sleep(0)


async def test_P234_兜底发帧中途到达的真实终态不许再发一遍() -> None:
    """P2-2：兜底发了第一条帧（await 中）时真实 `session.idle` 插入 ⇒ 首终态唯一。

    用阻塞 socket 把"认领之后、第一条帧写出之前"钉住，此时喂一条真实 idle：
    认领闸必须让它静默（不重复发），否则客户端会收到两条 `session_idle`。
    """
    stub = _StubBrain(_brain_responder(), sse_lines=[], sse_hold_seconds=30.0)
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        gateway.turn_end_finalize_grace_seconds = 0.1
        sock = _BlockingPartUpdatedSocket()
        try:
            connection = gateway.register_connection(sock)
            session = _new_session("s-1")
            connection.sessions["s-1"] = session
            session.agent_running = True
            assert (
                await gateway.submit_to_brain(session, "你好", "normal")
                == ACCEPTED_BY_OPENCODE_HTTP
            )
            # 兜底到点，卡在第一条帧（空态 part_updated）的发送里。
            await asyncio.wait_for(sock.blocked.wait(), timeout=5.0)
            # 真实终态在 await 之间到达（等价于 SSE 的 session.idle 派发）。
            await gateway._push_session_idle(  # noqa: SLF001 —— 竞态注入点
                "rs-1", False, [(sock, session)]
            )
            sock.release.set()
            await _wait_for(
                lambda: any(frame.get("type") == "session_idle" for frame in sock.frames),
                timeout=5.0,
            )
            await asyncio.sleep(0.2)
            types = [frame.get("type") for frame in sock.frames]
            assert types.count("session_idle") == 1, sock.frames
            assert len(sock.frames) == 2, sock.frames  # 空态 part_updated ＋ 一条 idle
        finally:
            sock.release.set()
            gateway.unregister_connection(sock)
            await asyncio.sleep(0)


async def test_P234_宽限窗口后脑回失败_补失败终态_带session_id() -> None:
    """宽限窗口之后 POST 才失败（原来只落日志）⇒ 必须给**失败**终态，UI 不能永久忙。

    "异常→失败"那一档：帧形取连接级 `error`（带 `session_id`，渲染端只认带 sid 的
    error 帧），码/文案取 `RUNTIME_STREAM_ERROR` ＋ 通用文案。
    """

    def responder(record: _RecordedRequest) -> "tuple[int, Any]":
        if record.path == "/session":
            return 200, {"id": "rs-1"}
        if record.path.endswith("/message"):
            time.sleep(0.3)  # 超过下面 0.05 s 的受理窗口
            return 500, {"error": "boom"}
        return 200, {}

    stub = _StubBrain(responder, sse_lines=[], sse_hold_seconds=30.0)
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        gateway.send_accept_timeout_seconds = 0.05
        sock = _RecordingSocket()
        try:
            connection = gateway.register_connection(sock)
            session = _new_session("s-1")
            connection.sessions["s-1"] = session
            session.agent_running = True
            accepted_by = await gateway.submit_to_brain(session, "你好", "normal")
            assert accepted_by == ACCEPTED_BY_GRACE_WINDOW, accepted_by

            await _wait_for(
                lambda: any(frame.get("type") == "error" for frame in sock.frames),
                timeout=5.0,
            )
            errors = [frame for frame in sock.frames if frame.get("type") == "error"]
            assert len(errors) == 1, sock.frames
            error = errors[0]
            assert error["session_id"] == "s-1", error
            assert error["error"]["error_code"] == RUNTIME_STREAM_ERROR, error
            assert error["error"]["retryable"] is True, error
            assert session.agent_running is False
            assert session.active_delivery is None
        finally:
            gateway.unregister_connection(sock)
            await asyncio.sleep(0)


# ══════════════════════════════════════════════════════════════════════
# P-250 跨连接取消：终态路由到**发起连接**
# ══════════════════════════════════════════════════════════════════════
#
# 协议口径：
#   ① `session_cancelled` 是**广播**（本仓 `_emit_cancel_end` 的实现形状）⇒ 属主 A 与
#      发起者 B 都收到。
#   ② `done` 是**单发**，按项目契约「只发发起连接」⇒ 只该发起者 B 收到；这是有意的
#      口径选择（不是漏实现）。


async def test_P250_跨连接取消_done发发起连接_属主只收广播() -> None:
    """B 取消 A 的会话 ⇒ B 收 `session_cancelled` + `done`；A 只收广播的 `session_cancelled`。"""

    def responder(record: _RecordedRequest) -> "tuple[int, Any]":
        if record.path == "/session":
            return 200, {"id": "rs-owner"}
        if record.path.endswith("/abort"):
            return 200, {}
        return 200, {}

    stub = _StubBrain(responder)
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        sock_owner = _RecordingSocket()
        sock_canceller = _RecordingSocket()
        owner_connection = gateway.register_connection(sock_owner)
        owner_session = _new_session("s-owner", runtime_session_id="rs-owner")
        owner_connection.sessions["s-owner"] = owner_session
        owner_session.agent_running = True
        gateway.register_connection(sock_canceller)
        try:
            await gateway.handle_cancel(
                sock_canceller,
                {
                    "type": "cancel",
                    "session_id": "s-owner",
                    "source": "message_stop_button",
                },
            )
            assert [frame["type"] for frame in sock_canceller.frames] == [
                "session_cancelled",
                "done",
            ], sock_canceller.frames
            assert sock_canceller.frames[1] == {
                "type": "done",
                "session_id": "s-owner",
            }, sock_canceller.frames
            # 属主只收广播那一帧；`done` 是发起连接专属（协议口径见本节头注）。
            assert [frame["type"] for frame in sock_owner.frames] == [
                "session_cancelled"
            ], sock_owner.frames
            assert stub.count("POST", "/session/rs-owner/abort") == 1
            assert owner_session.agent_running is False
            assert owner_session.active_delivery is None
        finally:
            gateway.unregister_connection(sock_owner)
            gateway.unregister_connection(sock_canceller)
            await asyncio.sleep(0)


async def test_P250_跨连接取消失败_错误帧也发发起连接_忙态保留() -> None:
    """跨连接取消的 abort 失败：错误帧是**发起请求的答复** ⇒ 发 B，不发 A；忙态保留。"""

    def responder(record: _RecordedRequest) -> "tuple[int, Any]":
        if record.path == "/session":
            return 200, {"id": "rs-owner"}
        if record.path.endswith("/abort"):
            return 500, {"error": "abort failed"}
        return 200, {}

    stub = _StubBrain(responder)
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        sock_owner = _RecordingSocket()
        sock_canceller = _RecordingSocket()
        owner_connection = gateway.register_connection(sock_owner)
        owner_session = _new_session("s-owner", runtime_session_id="rs-owner")
        owner_connection.sessions["s-owner"] = owner_session
        owner_session.agent_running = True
        gateway.register_connection(sock_canceller)
        try:
            await gateway.handle_cancel(
                sock_canceller,
                {"type": "cancel", "session_id": "s-owner"},
            )
            assert [frame["type"] for frame in sock_canceller.frames] == ["error"], (
                sock_canceller.frames
            )
            assert sock_canceller.frames[0]["session_id"] == "s-owner"
            assert sock_owner.frames == [], sock_owner.frames
            assert owner_session.agent_running is True, "取消失败不许清忙态"
        finally:
            gateway.unregister_connection(sock_owner)
            gateway.unregister_connection(sock_canceller)
            await asyncio.sleep(0)


async def test_P250_跨连接取消失败_属主真idle仍能收口且只一条终态() -> None:
    """P1-a：跨连接取消失败**不许**标属主终态；属主随后的真实 idle 必须能收口。

    早期实现：错误帧只发 B，却在属主 A 的会话上标 `turn_terminal_sent` ⇒ A 的真 idle
    被认领闸吞掉，A 永远无终态（复合路径可到永久忙）。
    """

    def responder(record: _RecordedRequest) -> "tuple[int, Any]":
        if record.path == "/session":
            return 200, {"id": "rs-owner"}
        if record.path.endswith("/abort"):
            return 500, {"error": "abort failed"}
        return 200, {}

    stub = _StubBrain(responder)
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        sock_owner = _RecordingSocket()
        sock_canceller = _RecordingSocket()
        owner_connection = gateway.register_connection(sock_owner)
        owner_session = _new_session("s-owner", runtime_session_id="rs-owner")
        owner_connection.sessions["s-owner"] = owner_session
        owner_session.agent_running = True
        gateway.register_connection(sock_canceller)
        try:
            await gateway.handle_cancel(
                sock_canceller, {"type": "cancel", "session_id": "s-owner"}
            )
            assert [frame["type"] for frame in sock_canceller.frames] == ["error"]
            assert sock_owner.frames == [], sock_owner.frames
            # ★ 两格分开：属主 UI 没收到任何终态 ⇒ terminal 必须仍是 False；
            # 只压兜底（别人的失败答复不能替 A 造终态）。
            assert owner_session.turn_terminal_sent is False, (
                "跨连接取消失败不许标属主终态（P1-a）"
            )
            assert owner_session.turn_finalize_suppressed is True

            # 脑侧真终态到了：属主必须且只能收到一条，忙态清。
            await gateway._push_session_idle(  # noqa: SLF001 —— 竞态注入点
                "rs-owner", False, [(sock_owner, owner_session)]
            )
            assert [frame["type"] for frame in sock_owner.frames] == ["session_idle"], (
                sock_owner.frames
            )
            assert owner_session.agent_running is False
            # 重复 idle：认领闸吞掉，仍只有一条。
            await gateway._push_session_idle(  # noqa: SLF001
                "rs-owner", False, [(sock_owner, owner_session)]
            )
            assert [frame["type"] for frame in sock_owner.frames] == ["session_idle"]
        finally:
            gateway.unregister_connection(sock_owner)
            gateway.unregister_connection(sock_canceller)
            await asyncio.sleep(0)


async def test_P250_跨连接取消失败_SSE断线仍能收口不永久忙() -> None:
    """P1-a 复合路径：跨连接取消失败后 SSE 断线 ⇒ 属主仍能收到失败终态、忙态清。

    早期实现标了属主终态 ⇒ 断线播报被认领闸吞掉 ⇒ "abort 500 → SSE 断线 → 再点停止"
    也救不回来，永久忙。
    """

    def responder(record: _RecordedRequest) -> "tuple[int, Any]":
        if record.path == "/session":
            return 200, {"id": "rs-owner"}
        if record.path.endswith("/abort"):
            return 500, {"error": "abort failed"}
        return 200, {}

    stub = _StubBrain(responder)
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        sock_owner = _RecordingSocket()
        sock_canceller = _RecordingSocket()
        owner_connection = gateway.register_connection(sock_owner)
        owner_session = _new_session("s-owner", runtime_session_id="rs-owner")
        owner_connection.sessions["s-owner"] = owner_session
        owner_session.agent_running = True
        gateway.register_connection(sock_canceller)
        try:
            await gateway.handle_cancel(
                sock_canceller, {"type": "cancel", "session_id": "s-owner"}
            )
            assert sock_owner.frames == []

            # SSE 异常断流（等价于 `_sse_loop` 的异常分支）：忙会话必须收到一条
            # 带 session_id 的 error，忙态复位。
            await gateway._notify_brain_disconnected_once()  # noqa: SLF001
            assert [frame["type"] for frame in sock_owner.frames] == ["error"], (
                sock_owner.frames
            )
            assert sock_owner.frames[0]["session_id"] == "s-owner"
            assert owner_session.agent_running is False
        finally:
            gateway.unregister_connection(sock_owner)
            gateway.unregister_connection(sock_canceller)
            await asyncio.sleep(0)


async def test_P250_跨连接取消失败_只压兜底_定时器到点不补终态() -> None:
    """P1-a：跨连接取消失败只置 `turn_finalize_suppressed` ⇒ 兜底定时器不替属主收口。"""

    def responder(record: _RecordedRequest) -> "tuple[int, Any]":
        if record.path == "/session":
            return 200, {"id": "rs-owner"}
        if record.path.endswith("/abort"):
            return 500, {"error": "abort failed"}
        return 200, {}

    stub = _StubBrain(responder, sse_lines=[], sse_hold_seconds=30.0)
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        # 窗口给足：abort 那一跳要走一次真 HTTP，必须先于定时器完成。
        gateway.turn_end_finalize_grace_seconds = 2.0
        sock_owner = _RecordingSocket()
        sock_canceller = _RecordingSocket()
        owner_connection = gateway.register_connection(sock_owner)
        owner_session = _new_session("s-owner", runtime_session_id="rs-owner")
        owner_connection.sessions["s-owner"] = owner_session
        owner_session.agent_running = True
        gateway.register_connection(sock_canceller)
        try:
            assert (
                await gateway.submit_to_brain(owner_session, "你好", "normal")
                == ACCEPTED_BY_OPENCODE_HTTP
            )
            await _wait_for(lambda: len(gateway._turn_finalize_handles) == 1)  # noqa: SLF001
            await gateway.handle_cancel(
                sock_canceller, {"type": "cancel", "session_id": "s-owner"}
            )
            assert [frame["type"] for frame in sock_canceller.frames] == ["error"]
            assert sock_owner.frames == []

            # 过兜底窗口：suppressed 必须让定时器不作声（真终态仍可从 idle/断线来）。
            await asyncio.sleep(2.3)
            assert sock_owner.frames == [], (
                "跨连接取消失败后兜底不许替属主补终态：" + repr(sock_owner.frames)
            )
        finally:
            gateway.unregister_connection(sock_owner)
            gateway.unregister_connection(sock_canceller)
            await asyncio.sleep(0)


async def test_P250_取消收尾与真实idle竞态_只一条终态() -> None:
    """P2-2／P1-a：真实 idle 已先收口时，`_emit_cancel_end` 不许再广播取消终态。

    `done` 是取消请求的答复，仍回发起连接；本轮的「回合终态」只能有一条
    （早期实现会发 idle + session_cancelled + done 三条）。
    """
    stub = _StubBrain(_brain_responder())
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        sock = _RecordingSocket()
        connection = gateway.register_connection(sock)
        session = _new_session("s-1", runtime_session_id="rs-1")
        connection.sessions["s-1"] = session
        session.agent_running = True
        try:
            # 真实 idle 先到并认领。
            await gateway._push_session_idle(  # noqa: SLF001 —— 竞态注入点
                "rs-1", False, [(sock, session)]
            )
            assert [frame["type"] for frame in sock.frames] == ["session_idle"]

            await gateway._emit_cancel_end(sock, session)  # noqa: SLF001
            types = [frame["type"] for frame in sock.frames]
            turn_terminals = [
                frame_type
                for frame_type in types
                if frame_type in ("session_idle", "session_cancelled", "session_error")
            ]
            assert len(turn_terminals) == 1, sock.frames
            assert types == ["session_idle", "done"], sock.frames
        finally:
            gateway.unregister_connection(sock)
            await asyncio.sleep(0)


# ══════════════════════════════════════════════════════════════════════
# P-520 取消标记必须在 abort await 之前预置（R4-45）
# ══════════════════════════════════════════════════════════════════════
#
# R4-45：脑收到 abort 会立刻经 SSE 推 `session.error`（MessageAbortedError）。
# 早期实现把 `cancelled_by_user = True` 写在 `_emit_cancel_end`（abort 返回之后）⇒
# 错误帧在 abort 的 await 窗口先到并抢走 `_claim_turn_terminal` ⇒ 客户端收到
# `session_error`，`session_cancelled` 被跳过。


async def test_P520_取消abort窗口内先到session_error_被抑制且仍广播session_cancelled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """取消受理即置标记：abort await 窗口内到的 `session.error` 被抑制，取消收尾照常广播。"""

    def responder(record: _RecordedRequest) -> "tuple[int, Any]":
        if record.path == "/session":
            return 200, {"id": "rs-1"}
        if record.path.endswith("/abort"):
            return 200, {}
        return 200, {}

    stub = _StubBrain(responder)
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        sock = _RecordingSocket()
        connection = gateway.register_connection(sock)
        session = _new_session("s-1", runtime_session_id="rs-1")
        connection.sessions["s-1"] = session
        session.agent_running = True
        original_abort = gateway._abort_brain_session  # noqa: SLF001 —— 竞态注入点

        async def abort_then_push_session_error(runtime_session_id: str) -> None:
            await original_abort(runtime_session_id)
            # 确定性模拟脑在 abort 的 await 窗口内推来的 session.error（不依赖线程时序）。
            await gateway._push_session_error(  # noqa: SLF001 —— 竞态注入点
                {
                    "error": {
                        "name": "MessageAbortedError",
                        "data": {"message": "Aborted"},
                    }
                },
                "rs-1",
                False,
                [(sock, session)],
            )

        monkeypatch.setattr(
            gateway, "_abort_brain_session", abort_then_push_session_error
        )
        try:
            await gateway.handle_cancel(
                sock, {"type": "cancel", "session_id": "s-1"}
            )
            assert [frame["type"] for frame in sock.frames] == [
                "session_cancelled",
                "done",
            ], sock.frames
            assert session.agent_running is False
            assert stub.count("POST", "/session/rs-1/abort") == 1
        finally:
            gateway.unregister_connection(sock)
            await asyncio.sleep(0)


async def test_P520_取消abort失败_撤销抑制_属主后续session_error照常() -> None:
    """abort 失败＝取消未成功：撤销预置标记，属主后续真实的 `session.error` 照常放行。"""

    def responder(record: _RecordedRequest) -> "tuple[int, Any]":
        if record.path == "/session":
            return 200, {"id": "rs-owner"}
        if record.path.endswith("/abort"):
            return 500, {"error": "abort failed"}
        return 200, {}

    stub = _StubBrain(responder)
    with stub:
        gateway = AgentGateway()
        gateway.set_opencode_url(stub.url)
        sock_owner = _RecordingSocket()
        sock_canceller = _RecordingSocket()
        owner_connection = gateway.register_connection(sock_owner)
        owner_session = _new_session("s-owner", runtime_session_id="rs-owner")
        owner_connection.sessions["s-owner"] = owner_session
        owner_session.agent_running = True
        gateway.register_connection(sock_canceller)
        try:
            await gateway.handle_cancel(
                sock_canceller, {"type": "cancel", "session_id": "s-owner"}
            )
            assert [frame["type"] for frame in sock_canceller.frames] == ["error"], (
                sock_canceller.frames
            )
            assert sock_owner.frames == [], sock_owner.frames
            assert owner_session.agent_running is True, "取消失败不许清忙态"
            assert owner_session.cancelled_by_user is False, "abort 失败必须撤销取消标记"

            # 属主后续真实到达的 session.error：标记已撤销 ⇒ 照常放行且只有一条。
            await gateway._push_session_error(  # noqa: SLF001 —— 竞态注入点
                {
                    "error": {
                        "name": "MessageAbortedError",
                        "data": {"message": "Aborted"},
                    }
                },
                "rs-owner",
                False,
                [(sock_owner, owner_session)],
            )
            assert [frame["type"] for frame in sock_owner.frames] == [
                "session_error"
            ], sock_owner.frames
        finally:
            gateway.unregister_connection(sock_owner)
            gateway.unregister_connection(sock_canceller)
            await asyncio.sleep(0)


def test_路由_挂真create_app_成功回201_ok_true(tmp_path: Path) -> None:
    """PR-07 ＋ PR-06（成功路径）：路由在**真** `create_app` 的路由表里；成功回 201 `{"ok": true}`。

    ★ 夹具不自装路由：`include_router(runtime_router)` 是唯一接线来源（接线断了这条就红）。
    """
    from tests.server.router_wiring_support import _iter_registered_routes

    workspace = tmp_path / "ws"
    workspace.mkdir(parents=True, exist_ok=True)
    client = TestClient(create_app(workspace / "canvas.json"))

    registered = [
        route
        for route in _iter_registered_routes(client.app.routes)
        if getattr(route, "path", None) == OPENCODE_URL_ROUTE_PATH
    ]
    assert len(registered) == 1, registered
    assert "POST" in registered[0].methods, registered[0].methods

    response = client.post(OPENCODE_URL_ROUTE_PATH, json={"url": "http://127.0.0.1:4321"})
    assert response.status_code == 201, response.text
    assert response.json() == {"ok": True}
    assert client.app.state.agent_gateway.opencode_url == "http://127.0.0.1:4321"
