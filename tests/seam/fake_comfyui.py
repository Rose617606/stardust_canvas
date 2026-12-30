r"""脚本化假 ComfyUI HTTP 服务——接缝网 #11 的唯一替身。

## 它是什么

一个真跑在 `127.0.0.1:0`（端口由内核选）的 HTTP/1.1 服务，按 ComfyUI 的
**机器接口**回话，供真 `ComfyUIClient`（`engines/comfyui_client.py`）与真网关
（`server.app.create_app`）打过来。零真卡、零云端、零 `6006/8188`。

协议面（照 `engines/comfyui_client.py` 的端点常量）：

| 端点 | 行为 |
|---|---|
| `GET /system_stats` | 固定 `{system, devices}`（本链不消费，协议面要全） |
| `POST /prompt` | 按脚本回：成功 `{prompt_id}`／400／500／延迟／直接断连 |
| `GET /history/<prompt_id>` | 按**该 id 的脚本队列**回；队列只剩最后一条时**重复**它（让“永远未完成”可测） |
| `GET /view` | 按脚本回二进制（默认一段假字节） |

## 脚本模型

每条脚本是一条 `ScriptedResponse`：
`status` / `json_body` / `body` / `delay_seconds` / `drop`。
`drop=True` 表示**不回任何字节直接掐断连接**——真 `httpx` 会看到
`RemoteProtocolError`（`TransportError` 子类），正是“连接断”那一格。

## 记录

所有请求都记进 `requests`（方法、路径、查询串、头、原始体、解析后的 JSON 体），
断言用 `requests_for(...)` 取，避免在 handler 里 assert（handler 抛错会被
`http.server` 吞成一条 stderr，测试读不到）。

## 为什么用真 TCP 而不是 `httpx.MockTransport`

`MockTransport` 已经在 `tests/engines/test_comfyui_client.py` 里钉客户端契约；
这条接缝要验的是**线上形状**（真 URL、真查询串、真 multipart 前缀、真断连/超时）
与**网关装配**（`create_app` 里的 `ComfyUIClient()` 靠 env 指向这里）。假服务在
进程内起线程，仍然不碰外网。
"""

from __future__ import annotations

import json
import socket
import sys
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

JSON_CONTENT_TYPE = "application/json; charset=utf-8"
OCTET_STREAM_CONTENT_TYPE = "application/octet-stream"

DEFAULT_VIEW_BYTES = b"fake-comfyui-view-bytes"

SYSTEM_STATS_BODY: dict[str, Any] = {
    "system": {
        "os": "nt",
        "comfyui_version": "0.34.0-fake",
        "python_version": "3.12-fake",
    },
    "devices": [
        {
            "name": "fake-gpu",
            "type": "cuda",
            "vram_total": 0,
            "vram_free": 0,
        }
    ],
}

SCRIPT_EXHAUSTED_STATUS = 500


@dataclass
class ScriptedResponse:
    """一条脚本化回话。`json_body` 与 `body` 二选一（`body` 优先）。"""

    status: int = 200
    json_body: Any = None
    body: bytes | None = None
    content_type: str = JSON_CONTENT_TYPE
    delay_seconds: float = 0.0
    drop: bool = False

    def encode(self) -> bytes:
        if self.body is not None:
            return self.body
        if self.json_body is None:
            return b""
        return json.dumps(self.json_body, ensure_ascii=False).encode("utf-8")


@dataclass(frozen=True)
class RecordedRequest:
    """假服务收到的一发请求（事后断言用）。"""

    method: str
    path: str
    raw_query: str
    headers: dict[str, str]
    body: bytes
    json_body: Any

    @property
    def query(self) -> dict[str, str]:
        parsed = parse_qs(self.raw_query, keep_blank_values=True)
        return {key: values[0] for key, values in parsed.items()}


def running_entry() -> dict[str, Any]:
    """`/history` 尚未记账的形状：id 不在返回体里 ⇒ 客户端判 RUNNING。"""
    return {}


def done_entry(prompt_id: str, outputs: dict[str, Any]) -> dict[str, Any]:
    """`/history` 完成且成功的形状（`completed` ＋ `status_str=success` 两条都要）。"""
    return {
        prompt_id: {
            "status": {"completed": True, "status_str": "success", "messages": []},
            "outputs": outputs,
        }
    }


def failed_entry(prompt_id: str, exception_message: str) -> dict[str, Any]:
    """`/history` 失败态：`status_str=error` ＋ `status.messages` 里的错因。"""
    return {
        prompt_id: {
            "status": {
                "completed": True,
                "status_str": "error",
                "messages": [
                    ["execution_error", {"exception_message": exception_message}]
                ],
            },
            "outputs": {},
        }
    }


class FakeComfyUI:
    """一个可脚本化的假 ComfyUI（真 TCP，后台线程）。

    用法：

    ```python
    fake = FakeComfyUI(); fake.start()
    fake.script_prompt(ScriptedResponse(json_body={"prompt_id": "p1"}))
    fake.script_history("p1", running_entry(), done_entry("p1", {...}))
    ...
    fake.close()
    ```
    """

    def __init__(self) -> None:
        self.prompt_responses: list[ScriptedResponse] = []
        self.history_responses: dict[str, list[ScriptedResponse]] = {}
        self.view_responses: list[ScriptedResponse] = [
            ScriptedResponse(body=DEFAULT_VIEW_BYTES, content_type=OCTET_STREAM_CONTENT_TYPE)
        ]
        self.system_stats_response = ScriptedResponse(json_body=SYSTEM_STATS_BODY)
        self.requests: list[RecordedRequest] = []
        self._lock = threading.Lock()
        self._server: _FakeComfyUIServer | None = None
        self._thread: threading.Thread | None = None

    # ── 生命周期 ────────────────────────────────────────────────────────

    def start(self) -> "FakeComfyUI":
        self._server = _FakeComfyUIServer(("127.0.0.1", 0), self)
        self._thread = threading.Thread(
            target=self._server.serve_forever, name="fake-comfyui", daemon=True
        )
        self._thread.start()
        return self

    def close(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5.0)

    @property
    def base_url(self) -> str:
        if self._server is None:
            raise AssertionError("假 ComfyUI 还没 start()")
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    # ── 脚本摆放 ────────────────────────────────────────────────────────

    def script_prompt(self, *responses: ScriptedResponse | Any) -> None:
        self.prompt_responses.extend(_as_response(item) for item in responses)

    def script_history(self, prompt_id: str, *responses: ScriptedResponse | Any) -> None:
        """摆 history 脚本；除 `ScriptedResponse` 外也收**裸响应体 dict**。

        Why 收裸 dict：`/history` 的脚本九成是 `running_entry()` / `done_entry(...)`
        这种“体形状”，让调用方每条再包一层 `ScriptedResponse(json_body=…)` 只是噪声。
        裸 dict 一律当 200 JSON 响应。
        """
        self.history_responses.setdefault(prompt_id, []).extend(
            _as_response(item) for item in responses
        )

    def script_view(self, response: ScriptedResponse | Any) -> None:
        self.view_responses = [_as_response(response)]

    # ── 记录读取 ────────────────────────────────────────────────────────

    def requests_for(self, method: str, path: str | None = None) -> list[RecordedRequest]:
        """按方法与**精确路径**筛（`path=None` ＝ 只要方法对）。"""
        with self._lock:
            snapshot = list(self.requests)
        return [
            request
            for request in snapshot
            if request.method == method and (path is None or request.path == path)
        ]

    # ── 内部：取脚本 ────────────────────────────────────────────────────

    def _next(self, name: str, responses: list[ScriptedResponse]) -> ScriptedResponse:
        """取队首；队列只剩一条时**重复**它（“永远未完成”/重复取货可测）。"""
        with self._lock:
            if not responses:
                return ScriptedResponse(
                    status=SCRIPT_EXHAUSTED_STATUS,
                    json_body={
                        "error": {
                            "type": "fake_script_exhausted",
                            "message": f"假服务没有为 {name} 摆响应",
                        }
                    },
                )
            if len(responses) > 1:
                return responses.pop(0)
            return responses[0]

    def next_prompt(self) -> ScriptedResponse:
        return self._next("POST /prompt", self.prompt_responses)

    def next_history(self, prompt_id: str) -> ScriptedResponse:
        responses = self.history_responses.get(prompt_id)
        if responses is None:
            # ComfyUI 的 history 是“跑完的账本”：没有这个 id ⇒ 还没轮到/还在跑。
            # 没摆脚本时按 RUNNING 回，而不是炸——让“忘了摆”表现为超时而非假成功。
            return ScriptedResponse(json_body=running_entry())
        return self._next(f"GET /history/{prompt_id}", responses)

    def next_view(self) -> ScriptedResponse:
        return self._next("GET /view", self.view_responses)

    def record(self, request: RecordedRequest) -> None:
        with self._lock:
            self.requests.append(request)


class _FakeComfyUIServer(ThreadingHTTPServer):
    """把假服务实例挂在 server 上，handler 通过 `self.server.fake` 取。"""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], fake: FakeComfyUI) -> None:
        self.fake = fake
        super().__init__(address, _FakeComfyUIHandler)

    def handle_error(self, request: Any, client_address: Any) -> None:
        # 脚本化的“断连”会让 `wfile.flush()`/关闭连接抛 OSError——那是预期动作，
        # 不是测试事故；其余异常照常打 traceback（别把真 bug 静默掉）。
        error = sys.exc_info()[1]
        if isinstance(error, (ConnectionError, OSError)):
            return
        super().handle_error(request, client_address)


class _FakeComfyUIHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: _FakeComfyUIServer

    def log_message(self, format: str, *args: Any) -> None:
        # 测试不需要逐请求访问日志；请求本身已进 `fake.requests`。
        return

    def do_GET(self) -> None:  # noqa: N802 —— BaseHTTPRequestHandler 的固定名
        self._handle("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._handle("POST")

    def _handle(self, method: str) -> None:
        parsed = urlparse(self.path)
        body = self._read_body()
        self.server.fake.record(
            RecordedRequest(
                method=method,
                path=parsed.path,
                raw_query=parsed.query,
                headers={key.lower(): value for key, value in self.headers.items()},
                body=body,
                json_body=_try_json(body),
            )
        )
        self._send(self._route(method, parsed.path))

    def _route(self, method: str, path: str) -> ScriptedResponse:
        fake = self.server.fake
        if method == "GET" and path == "/system_stats":
            return fake.system_stats_response
        if method == "POST" and path == "/prompt":
            return fake.next_prompt()
        if method == "GET" and path.startswith("/history/"):
            return fake.next_history(unquote(path[len("/history/") :]))
        if method == "GET" and path == "/view":
            return fake.next_view()
        return ScriptedResponse(
            status=404,
            json_body={
                "error": {
                    "type": "not_found",
                    "message": f"假服务不认这个端点：{method} {path}",
                }
            },
        )

    def _read_body(self) -> bytes:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            return b""
        try:
            length = int(raw_length)
        except ValueError:
            return b""
        if length <= 0:
            return b""
        return self.rfile.read(length)

    def _send(self, response: ScriptedResponse) -> None:
        if response.delay_seconds > 0:
            time.sleep(response.delay_seconds)
        if response.drop:
            self.close_connection = True
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self.connection.close()
            except OSError:
                pass
            return
        payload = response.encode()
        self.send_response(response.status)
        self.send_header("Content-Type", response.content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if payload:
            self.wfile.write(payload)
        self.wfile.flush()


def _as_response(item: ScriptedResponse | Any) -> ScriptedResponse:
    """脚本项归一：`ScriptedResponse` **保持原对象**，裸 dict/list 当 200 的 JSON 体。"""
    if isinstance(item, ScriptedResponse):
        return item
    return ScriptedResponse(json_body=item)


def _try_json(body: bytes) -> Any:
    if not body:
        return None
    try:
        return json.loads(body)
    except (ValueError, RecursionError):
        return None


__all__ = [
    "DEFAULT_VIEW_BYTES",
    "FakeComfyUI",
    "RecordedRequest",
    "ScriptedResponse",
    "done_entry",
    "failed_entry",
    "running_entry",
]
