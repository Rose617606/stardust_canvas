r"""★ IT-6 集成用例：`/ws` 端点的**真 socket** 链（真 uvicorn 子进程 ＋ 真 websocket 客户端）。

## 这一层单测测不到什么

`tests/server/test_agent_chat_ws.py`（26 例）走 `fastapi.testclient.TestClient` →
starlette 的 `WebSocketTestSession`（`.venv/.../starlette/testclient.py` 那个类）——
**进程内 ASGI ＋ portal**：没有真 socket、没有 WS 握手、没有 uvicorn 接线。本文件补的
正是这三样：真 `uvicorn` 子进程（`tests/integration/conftest.py` 的 `server_factory`，
真端口 ＋ 哑 ComfyUI ＋ tmp 工作区）与真 `websockets` 客户端（`websockets.sync`）。

## 判据（每一条都对着聊天窗口帧协议契约的文案）

1. **三种收帧**：`message_received` / `message_accepted` / `error`——键集、**键序**、值
   精确匹配（`JSON.stringify` 的插入序是契约的一部分）；
2. **六道闸**（契约 2.2 节 ①–⑥）各一帧，加解析层那条（坏 JSON）与闸③的边界（正好
   10 万 UTF-16 码元放行）；
3. **排水守卫**走**真 HTTP 抬闸**（`GET /api/health/activity?drain=1` → 租约留住，
   因为空转服务上 `safe_to_suspend=true`）→ `RUNTIME_DRAINING`（`retryable:true`），
   再 `DELETE /api/health/suspend-lease` 放闸 → 恢复受理；
4. **不淹不丢**：排水窗内连发 40 条 = 40 条回帧；放行面连发 20 条 = 40 条回帧**按序成对**；
5. **断连/重连**：断开后重连，同一 `session_id` 照样受理；
6. **「没连上」与「收了但不对」分得开**（判据出处：这两类失败要拆开；
   一次性真链探针（不入本仓）的五分类 `ok/no_reply/wrong_reply/connect_failed`
   是它的 WS 面版本）：连接期失败**抛异常**（`test_没连上_是连接期异常`），帧期不符
   由 `_expect_frames` 判红（`test_...` 末尾的"自检"——故意错的期望**必须**红）。

## 脑（opencode）桩

脑接线后，`message` 的受理链会真连 `${OPENCODE_URL}`：建运行时会话 →
等 `/global/event` SSE 就绪 → `POST /session/{id}/message`。本文件起一个本机回环
stub 脑（`_StubBrain`）并把 `OPENCODE_URL` 指过去；它立即回 2xx ⇒ `accepted_by`
走 `opencode_http` 档（契约 9 节的真值）。另一档 `grace_window` 要等满 10 s，由
`tests/server/test_opencode_brain.py` 的慢 responder 覆盖，本文件不重复。

## 撤掉什么会红

- 拿 `TestClient` 替掉真服务 ⇒ 本文件整个红（它没有真端口、`server.base_url` 不存在）；
- 别解开 `src/server/routers/agent_chat_ws.py` 的 `router`（`create_app` 不再带 `/ws`）
  ⇒ 握手全都 404/500；
- 改任何一句错误文案 / 键序（`src/server/agent_gateway.py` 的 `send_error` 一族）
  ⇒ 对应那一格红；
- 把排水守卫从 `route_message` 的 `message` 分支上摘掉 ⇒ 第 ③ 组红。

## 两处**有意砍掉**的（取舍写在案）

1. **租约 TTL（20s 自过期）**：TTL 是模块级常量 `SUSPEND_DRAIN_LEASE_TTL_MS`，
   `acquire_suspend_drain_lease` 虽可注入 `ttl_ms`，但**HTTP 路由那条调用点不传参**
   ⇒ 从服务外面**没法把窗口调短**，验它要真睡 21s——与"单文件 < 20s"冲突，砍掉。
   它的两条**已由本文件覆盖**：抬闸生效（③）、`DELETE` 放闸生效（③）。TTL 那一格留在
   一次性真链探针（不入本仓）的证据里（那里验证过：21s 后不发 release 也恢复）。
2. **闸③的两帧爆破**（ASCII 与星平面各一发 10 万码元）：只保留 ASCII 那发
   （星平面那发测的是 `utf16_length` 的码元口径，`tests/server/test_agent_chat_ws.py`
   已有专测），省一次 5 万字符的过网。

依赖：`websockets`（`uvicorn[standard]` 的 extra 带来）与 `httpx`（主依赖）——本仓
**不用** `importorskip` 跳过缺件，缺件就照红（与 `tests/mcp_server/*` 直 import `mcp` 同处置）。
"""

from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect as ws_connect

pytestmark = pytest.mark.integration

WS_PATH = "/ws"

# ── 精确文案（合约；**故意不从被测件 import**：改名要在这里当场红）──────────────
INVALID_JSON = "Invalid JSON"
CONTENT_REQUIRED = "Message content is required."
PAYLOAD_REQUIRED = "Message content or attachments required."
CONTENT_TOO_LONG = "Message content is too long."
DELIVERY_INVALID = "Invalid message delivery policy."
CLIENT_MESSAGE_ID_INVALID = "Invalid client message id."
QUEUE_ANCHOR_INVALID = "Queued message anchor is invalid."
NO_ACTIVE_SESSION = "No active session. Create or switch to a session first."
DRAINING = "Runtime is being suspended. Retry shortly."
NOT_IMPLEMENTED = "Not implemented yet: "
UNKNOWN_TYPE = "Unknown message type: "

GATEWAY_BAD_REQUEST = "GATEWAY_BAD_REQUEST"
GATEWAY_NOT_IMPLEMENTED = "GATEWAY_NOT_IMPLEMENTED"
RUNTIME_DRAINING = "RUNTIME_DRAINING"

# 脑侧真值（契约 9 节：`pending_brain` 是已收口的旧占位值，不许再断言）。
# 本文件的 stub 脑立即回包 ⇒ 实际走 HTTP 受理档；`grace_window` 要等满 10 s，
# 不在本文件射程（`tests/server/test_opencode_brain.py` 的慢 responder 专测那一档）。
ACCEPTED_BY_OPENCODE_HTTP = "opencode_http"
STUB_RUNTIME_SESSION_ID = "rs-stub-1"

#: `timestamp` 那一格是 `Date.now()` 口径（正整数毫秒）——只判"是正整数"，不判具体值。
ANY_MS = "«int ms»"

FRAME_TIMEOUT_SECONDS = 5.0
MAX_CONTENT_CODE_UNITS = 100_000


def _ws_url(server) -> str:
    return server.base_url.replace("http://", "ws://") + WS_PATH


def _message_frame(**overrides) -> dict:
    """渲染端主聊天窗那条 `message`（契约 2.1 节；只含本测试用到的字段子集）。"""
    frame = {
        "type": "message",
        "content": "你好",
        "agent_type": "general",
        "session_id": "s-1",
        "client_message_id": "c-1",
    }
    frame.update(overrides)
    return frame


def _received(*, client_message_id: str = "c-1", session_id: str = "s-1") -> dict:
    return {"type": "message_received", "client_message_id": client_message_id,
            "session_id": session_id, "timestamp": ANY_MS}


def _accepted(*, client_message_id: str = "c-1", session_id: str = "s-1") -> dict:
    """受理帧的精确形状：`runtime_session_id` 是 stub 脑建出来的 id，
    `accepted_by` 是本文件实际走的 HTTP 档（契约 9 节；旧占位已禁止断言）。"""
    return {"type": "message_accepted", "client_message_id": client_message_id,
            "session_id": session_id, "runtime_session_id": STUB_RUNTIME_SESSION_ID,
            "accepted_by": ACCEPTED_BY_OPENCODE_HTTP}


def _error(content: str, error_code: str, retryable: bool) -> dict:
    """`sendError` 的形状（契约 3.5 节）——`session_id`/`request_id` 不给则**整个键不在**。"""
    return {"type": "error", "content": content,
            "error": {"error_code": error_code, "user_message": content,
                      "retryable": retryable}}


def _recv_frames(ws, count: int, timeout: float = FRAME_TIMEOUT_SECONDS) -> list[str]:
    """最多收 `count` 帧；超时即停（**靠时钟，不靠猜**）。"""
    frames: list[str] = []
    while len(frames) < count:
        try:
            frames.append(ws.recv(timeout=timeout))
        except TimeoutError:
            break
    return frames


def _expect_frames(received: list[str], expected: list[dict]) -> None:
    """逐帧比：**帧数、键序、键值**（`ANY_MS` 那位只判正整数毫秒）。

    帧数不符 / 不是 JSON / 键序不符 / 值不符 —— 四种都抛 `AssertionError` 并带实收帧内容
    （这四句就是「收了但不对」的**判据**，见文件头第 6 条）。
    """
    assert len(received) == len(expected), (
        f"帧数不符：收到 {len(received)}，期望 {len(expected)}；原文：{received}")
    for index, (raw, want) in enumerate(zip(received, expected)):
        got = json.loads(raw)
        assert isinstance(got, dict), f"第 {index} 帧不是对象：{raw!r}"
        assert list(got.keys()) == list(want.keys()), (
            f"第 {index} 帧键序不符：收到 {list(got.keys())}，期望 {list(want.keys())}")
        for key, expected_value in want.items():
            actual = got[key]
            if expected_value is ANY_MS:
                assert isinstance(actual, int) and not isinstance(actual, bool) and actual > 0, (
                    f"第 {index} 帧的 {key} 不是正整数毫秒：{actual!r}")
            else:
                assert actual == expected_value, (
                    f"第 {index} 帧值不符（{key}）：收到 {actual!r}，期望 {expected_value!r}")


def _drain(server) -> None:
    """抬闸：`GET /api/health/activity?drain=1`（空转服务 ⇒ `safe_to_suspend=true` ⇒ 租约留住）。"""
    with server.client() as client:
        response = client.get("/api/health/activity", params={"drain": "1"})
    assert response.status_code == 200, f"{response.status_code}: {response.text[:200]}"
    assert response.json().get("safe_to_suspend") is True, (
        f"服务不空转 ⇒ 这条抬闸会立刻自我放掉，用例前提不成立：{response.text[:200]}")


def _release(server) -> None:
    """放闸：`DELETE /api/health/suspend-lease`。"""
    with server.client() as client:
        response = client.delete("/api/health/suspend-lease")
    assert response.status_code == 200, f"{response.status_code}: {response.text[:200]}"
    assert response.json() == {"released": True}, response.text


class _StubBrain:
    """本机回环上的假 opencode：让 `message_accepted` 那条链真走通。

    Why 需要它：没有脑时 `submit_to_brain` 先挂 `POST /session`（连接拒绝 ⇒
    `NETWORK_UNREACHABLE`），`message_accepted` 根本不会出现。本桩三格够用：
    `POST /session` 回一个运行时会话 id、`GET /global/event` 回 200 并保持连接
    （网关拿到 200 即置 SSE 就绪闸）、`POST /session/{id}/message` 立即回 2xx
    ⇒ 走 `opencode_http` 档。
    """

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._make_handler())
        self._server.daemon_threads = True
        # Why 关掉：SSE 处理线程在 `_stop` 上等，收尾时不该让 server_close 阻塞。
        self._server.block_on_close = False
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def __enter__(self) -> "_StubBrain":
        self._thread.start()
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self._stop.set()
        self._server.shutdown()
        self._server.server_close()

    def _make_handler(self) -> type[BaseHTTPRequestHandler]:
        stub = self

        class _Handler(BaseHTTPRequestHandler):
            # Why HTTP/1.0：SSE 用「连接关闭」界定 body，省掉 chunked 编码；
            # 固定体仍带 Content-Length。
            protocol_version = "HTTP/1.0"

            def do_GET(self) -> None:  # noqa: N802 —— BaseHTTPRequestHandler 的协议名
                if self.path != "/global/event":
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                self.wfile.flush()
                # 网关拿到 200 即认为 SSE 就绪；本文件不消费脑侧事件，挂到夹具收场。
                stub._stop.wait()

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                if self.path == "/session":
                    payload: dict[str, str] = {"id": STUB_RUNTIME_SESSION_ID}
                elif self.path.startswith("/session/") and self.path.endswith("/message"):
                    payload = {}
                else:
                    self.send_error(404)
                    return
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, _format: str, *_args: object) -> None:
                return

        return _Handler


@pytest.fixture
def stub_brain():
    with _StubBrain() as brain:
        yield brain


def test_ws真链_三种收帧与六道闸与排水与突发与重连(
    stub_brain: _StubBrain, server_factory, tmp_path: Path
) -> None:
    """主干一镜到底（**一个真服务**，帧量小、全部是毫秒级往返）。"""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    server = server_factory(workspace, extra_env={"OPENCODE_URL": stub_brain.url})
    url = _ws_url(server)

    # ① 三种收帧：message → message_received + message_accepted（键序与值精确）
    with ws_connect(url, open_timeout=10.0) as ws:
        ws.send(json.dumps(_message_frame(), ensure_ascii=False))
        _expect_frames(_recv_frames(ws, 2), [_received(), _accepted()])

    # ② 解析层 ＋ 六道闸各一帧（一发一连，互不串味）
    gates: list[tuple[str, str, dict]] = [
        ("解析层", "{不是 JSON", _error(INVALID_JSON, GATEWAY_BAD_REQUEST, False)),
        ("闸①", json.dumps(_message_frame(content=123)),
         _error(CONTENT_REQUIRED, GATEWAY_BAD_REQUEST, False)),
        ("闸②", json.dumps(_message_frame(content="   ")),
         _error(PAYLOAD_REQUIRED, GATEWAY_BAD_REQUEST, False)),
        ("闸③", json.dumps(_message_frame(content="a" * (MAX_CONTENT_CODE_UNITS + 1))),
         _error(CONTENT_TOO_LONG, GATEWAY_BAD_REQUEST, False)),
        ("闸④", json.dumps(_message_frame(delivery="whenever")),
         _error(DELIVERY_INVALID, GATEWAY_BAD_REQUEST, False)),
        ("闸⑤", json.dumps(_message_frame(client_message_id=42)),
         _error(CLIENT_MESSAGE_ID_INVALID, GATEWAY_BAD_REQUEST, False)),
        ("闸⑥", json.dumps(_message_frame(queue_insert_before=[])),
         _error(QUEUE_ANCHOR_INVALID, GATEWAY_BAD_REQUEST, False)),
    ]
    for label, payload, expected in gates:
        with ws_connect(url, open_timeout=10.0) as ws:
            ws.send(payload)
            _expect_frames(_recv_frames(ws, 1), [expected])
        assert expected["error"]["retryable"] is False, label

    # ③ 边界（闸③ 的 `>` 是严格大于）＋ 二进制帧走同一个解析口
    with ws_connect(url, open_timeout=10.0) as ws:
        ws.send(json.dumps(_message_frame(content="a" * MAX_CONTENT_CODE_UNITS)))
        _expect_frames(_recv_frames(ws, 1), [_received()])
    with ws_connect(url, open_timeout=10.0) as ws:
        ws.send(json.dumps(_message_frame(client_message_id="c-bin"),
                           ensure_ascii=False).encode("utf-8"))
        _expect_frames(_recv_frames(ws, 1),
                       [_received(client_message_id="c-bin")])

    # ④ 分派面：缺 session_id（拒）／未建类型（响亮的一个码）／未知类型
    no_session = _message_frame()
    del no_session["session_id"]
    for payload, expected in [
        (json.dumps(no_session, ensure_ascii=False),
         _error(NO_ACTIVE_SESSION, GATEWAY_BAD_REQUEST, False)),
        (json.dumps({"type": "create_session", "session_id": "s-1"}),
         _error(f"{NOT_IMPLEMENTED}create_session", GATEWAY_NOT_IMPLEMENTED, False)),
        (json.dumps({"type": "nope"}),
         _error(f"{UNKNOWN_TYPE}nope", GATEWAY_BAD_REQUEST, False)),
    ]:
        with ws_connect(url, open_timeout=10.0) as ws:
            ws.send(payload)
            _expect_frames(_recv_frames(ws, 1), [expected])

    # ⑤ 排水守卫（**真 HTTP 抬闸**）＋ 排水窗内不淹（40 连发 = 40 回帧）
    _drain(server)
    with ws_connect(url, open_timeout=10.0) as ws:
        ws.send(json.dumps(_message_frame()))
        _expect_frames(_recv_frames(ws, 1),
                       [_error(DRAINING, RUNTIME_DRAINING, True)])
    with ws_connect(url, open_timeout=10.0) as ws:
        for index in range(40):
            ws.send(json.dumps(_message_frame(client_message_id=f"c-burst-{index}")))
        burst = _recv_frames(ws, 40)
        assert len(burst) == 40, f"排水窗内丢了帧：40 进 {len(burst)} 出"
        for raw in burst:
            _expect_frames([raw], [_error(DRAINING, RUNTIME_DRAINING, True)])
    _release(server)
    with ws_connect(url, open_timeout=10.0) as ws:
        ws.send(json.dumps(_message_frame(client_message_id="c-after-release"),
                           ensure_ascii=False))
        _expect_frames(_recv_frames(ws, 2),
                       [_received(client_message_id="c-after-release"),
                        _accepted(client_message_id="c-after-release")])

    # ⑥ 放行面不丢帧：一条连接连发 20 条 = 40 条收帧（按序、成对）
    with ws_connect(url, open_timeout=10.0) as ws:
        for index in range(20):
            ws.send(json.dumps(_message_frame(client_message_id=f"c-ok-{index}",
                                              session_id="s-burst"),
                               ensure_ascii=False))
        frames = _recv_frames(ws, 40, timeout=10.0)
        _expect_frames(
            frames,
            [
                item
                for index in range(20)
                for item in (_received(client_message_id=f"c-ok-{index}",
                                       session_id="s-burst"),
                             _accepted(client_message_id=f"c-ok-{index}",
                                       session_id="s-burst"))
            ],
        )

    # ⑦ 断连 / 重连：同一 session_id 在新连接上照样受理（会话挂连接）
    with ws_connect(url, open_timeout=10.0) as ws:
        ws.send(json.dumps(_message_frame(client_message_id="c-r1",
                                          session_id="s-reconnect"),
                           ensure_ascii=False))
        _expect_frames(_recv_frames(ws, 2),
                       [_received(client_message_id="c-r1", session_id="s-reconnect"),
                        _accepted(client_message_id="c-r1", session_id="s-reconnect")])
    with ws_connect(url, open_timeout=10.0) as ws:
        ws.send(json.dumps(_message_frame(client_message_id="c-r2",
                                          session_id="s-reconnect"),
                           ensure_ascii=False))
        _expect_frames(_recv_frames(ws, 2),
                       [_received(client_message_id="c-r2", session_id="s-reconnect"),
                        _accepted(client_message_id="c-r2", session_id="s-reconnect")])

    # ⑧ 判据自检：**故意错的期望必须判红**——否则上面所有 `_expect_frames` 都可能是空转的
    with ws_connect(url, open_timeout=10.0) as ws:
        ws.send(json.dumps({"type": "nope"}))
        real = _recv_frames(ws, 1)
    with pytest.raises(AssertionError, match="键序不符|值不符"):
        _expect_frames(real, [_error(f"{UNKNOWN_TYPE}别的类型", GATEWAY_BAD_REQUEST, False)])


def test_没连上_是连接期异常_与帧期不符分得开() -> None:
    """「没连上」的签名＝**连接期异常**（这里断言异常类型），与「收了但不对」不同路。

    帧期不符那条路由 `_expect_frames` 的 `AssertionError` 表达（上一条用例第 ⑧ 格做了
    自检）。两条路一个在**拿到任何帧之前**就抛，一个在**拿到帧之后**才判——这就是
    那条判据在 WS 面的落点（前端那一半在 `web/src`，不在本文件射程）。

    连一个刚关掉的端口：`ConnectionRefusedError`（`OSError` 子类，Windows 上立刻回）。
    """
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed_port = int(probe.getsockname()[1])
    # 出了 with 就关了 —— 这个端口此刻没有监听者
    with pytest.raises(OSError) as refused:
        ws_connect(f"ws://127.0.0.1:{closed_port}{WS_PATH}", open_timeout=3.0)
    assert not isinstance(refused.value, InvalidStatus), (
        "连不上与'对面不是 WS'是两种签名，别混："
        f"{type(refused.value).__name__}: {refused.value}")
