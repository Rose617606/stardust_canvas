"""恢复编排集成用例的共用真件：假 ComfyUI **HTTP** 服务 + 盘面读写助手。

## 为什么要一个「会回话」的假 ComfyUI

`tests/integration/conftest.py` 的 `DumbTcpServer` 只 accept 不响应——它能把后台任务
钉在提交阶段，但**回不了** `GET /history/<id>` 与 `GET /view`。恢复编排的第 7 支
（`generation_recovery_task.py` 的 `GenerationRecoveryTask.recover_guarded` 第 7 步）
走的是真引擎：`finish_workflow(recovery=True)` → `ComfyUIClient.wait` → `/history`
→ `/view` → 落盘 → 物化。既有引擎用例全用 `_FakeClient` 把这一层换成内存假件，
**没有任何一条用例证明「跨重启恢复真的会走真 HTTP」**（pre-split 报告项 3／班表 E5）。

本模块把这个缺格补成可观察的真件：一个跑在测试进程里的 ThreadingHTTPServer，
按 ComfyUI 的线上形状回 `/history` 与 `/view`，并把每一次请求、每一条连接关闭
都记下来。被测服务是 `entry.main` 真子进程，经 `COMFYUI_BASE_URL` 指过来。

## 它不替产品撑腰

- 状态判定、产物展平、下载、落盘、入册、建节点、写缓存、清账、清回执**全是真件**；
- 假服务只提供「云端会回什么」这一格——那正是被替换的边界本身；
- `/prompt` 的调用计数是**负判据**：恢复只查询、不重提交（**第 3 节原句**
  「不重提交，避免重复计费」），计数器非零就是产品回归。
"""

from __future__ import annotations

import json
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlparse

from canvas.generation_sweep import GENERATION_QUEUE_DIR

ACTIVE_GENERATIONS_FILE: Final = "active-generations.json"
GENERATION_CACHE_FILE: Final = "generation-cache.sqlite"
OUTPUT_TREE_RELATIVE: Final = Path("output_files") / "comfyui"

RECOVERY_PHASE_CLOUD_PENDING: Final = "cloud_pending"
RECOVERY_PHASE_LOCAL_PENDING: Final = "local_materialization_pending"
NODE_STATUS_LOADING: Final = "loading"
NODE_STATUS_RECOVERABLE_ERROR: Final = "recoverable_error"
NODE_STATUS_ERROR: Final = "error"
RECEIPT_KEY: Final = "generationTaskReceipt"
EDGE_TYPE_DERIVATION: Final = "derivation"

HISTORY_MODE_SUCCESS: Final = "success"
HISTORY_MODE_ERROR: Final = "error"
VIEW_MODE_OK: Final = 200
VIEW_MODE_FAIL: Final = 500

DEFAULT_OUTPUT_FILENAME: Final = "recovered.png"
DEFAULT_MODEL_ID: Final = "m-1"
DEFAULT_PROMPT: Final = "一只灰猫趴在窗台上"


def now_ms() -> int:
    return int(time.time() * 1000)


def active_record(
    *,
    task_id: str,
    node_id: str,
    attempts: int = 0,
    recovery_phase: str = RECOVERY_PHASE_CLOUD_PENDING,
    model_id: str = DEFAULT_MODEL_ID,
    prompt: str = DEFAULT_PROMPT,
) -> dict[str, Any]:
    """一条合 `is_active_ownership_record` 判据的在途记录（字段缺一格读侧就判 unknown）。"""
    stamp = now_ms()
    return {
        "schemaVersion": 2,
        "id": f"image:{task_id}",
        "mediaType": "image",
        "backend": "comfyui",
        "taskId": task_id,
        "placeholderId": node_id,
        "recoveryPhase": recovery_phase,
        "request": {
            "backend": "comfyui",
            "model_id": model_id,
            "prompt": prompt,
            "replace_node_id": node_id,
        },
        "startedAt": stamp,
        "attempts": attempts,
        "updatedAt": stamp,
    }


def generation_receipt(*, task_id: str) -> dict[str, Any]:
    return {
        "taskId": task_id,
        "backend": "comfyui",
        "mediaType": "image",
        "submittedAt": now_ms(),
    }


def placeholder_node(
    *,
    node_id: str,
    task_id: str,
    status: str = NODE_STATUS_LOADING,
    model_id: str = DEFAULT_MODEL_ID,
    with_receipt: bool = True,
) -> dict[str, Any]:
    data: dict[str, Any] = {"model_id": model_id, "status": status}
    if with_receipt:
        data[RECEIPT_KEY] = generation_receipt(task_id=task_id)
    return {
        "id": node_id,
        "type": "image",
        "positions": {"workflow": {"x": 0.0, "y": 0.0}},
        "data": data,
    }


def canvas_file(*, nodes: Sequence[Mapping[str, Any]], edges: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:
    return {
        "version": 1,
        "mode": "workflow",
        "nodes": [dict(node) for node in nodes],
        "edges": [dict(edge) for edge in edges],
    }


def write_canvas_file(workspace: Path, canvas: Mapping[str, Any]) -> None:
    (workspace / "canvas.json").write_text(
        json.dumps(canvas, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def read_canvas_file(workspace: Path) -> dict[str, Any]:
    return json.loads((workspace / "canvas.json").read_text(encoding="utf-8"))


def active_ledger_path(workspace: Path) -> Path:
    return workspace / GENERATION_QUEUE_DIR / ACTIVE_GENERATIONS_FILE


def write_active_records(workspace: Path, records: Sequence[Mapping[str, Any]]) -> Path:
    path = active_ledger_path(workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schemaVersion": 2,
                "records": [dict(record) for record in records],
                "cancelTombstones": [],
                "turnHandoffMarkers": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


def read_active_records(workspace: Path) -> list[dict[str, Any]] | None:
    """读账本；文件正在替换等瞬时读失败回 `None`（调用方继续轮询）。"""
    try:
        payload = json.loads(active_ledger_path(workspace).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    records = payload.get("records")
    if not isinstance(records, list):
        return None
    return [record for record in records if isinstance(record, dict)]


def read_cache_row(
    workspace: Path, task_id: str
) -> tuple[int, dict[str, Any], dict[str, Any]] | None:
    """只读打开结果缓存库（WAL 允许跨进程并发读），回 `(hit_count, request, response)`。"""
    import sqlite3

    db_path = workspace / GENERATION_QUEUE_DIR / GENERATION_CACHE_FILE
    if not db_path.is_file():
        return None
    connection = sqlite3.connect(
        f"file:{db_path.as_posix()}?mode=ro", uri=True, timeout=10.0
    )
    try:
        row = connection.execute(
            "SELECT hit_count, request_json, response_json"
            " FROM generation_cache WHERE cache_key = ?",
            (task_id,),
        ).fetchone()
    finally:
        connection.close()
    if row is None:
        return None
    return int(row[0]), json.loads(row[1]), json.loads(row[2])


def delete_cache_row(workspace: Path, task_id: str) -> None:
    """模拟「缓存还没写」的崩溃现场：删掉这一 task 的缓存行（库文件留着）。

    Why 删行而不是删库文件：Windows 上进程刚被杀掉时 SQLite 文件句柄可能还挂着半拍，
    删文件会撞 `WinError 32`（测试清场噪音）。删行达到同一语义——重启后的
    `GenerationResultCache.lookup` 查不到这一条，恢复就会落回「扫落点产物」那一支。
    """
    import sqlite3

    db_path = workspace / GENERATION_QUEUE_DIR / GENERATION_CACHE_FILE
    if not db_path.is_file():
        return
    connection = sqlite3.connect(db_path, timeout=10.0)
    try:
        connection.execute("PRAGMA busy_timeout = 5000")
        with connection:
            connection.execute(
                "DELETE FROM generation_cache WHERE cache_key = ?", (task_id,)
            )
    finally:
        connection.close()


def landed_files(workspace: Path, task_id: str) -> list[Path]:
    root = workspace / OUTPUT_TREE_RELATIVE / task_id
    if not root.is_dir():
        return []
    return sorted(path for path in root.rglob("*") if path.is_file())


def nodes_by_id(canvas: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        node["id"]: dict(node)
        for node in canvas.get("nodes", [])
        if isinstance(node, Mapping) and isinstance(node.get("id"), str)
    }


def media_nodes(canvas: Mapping[str, Any], *, placeholder_id: str) -> list[dict[str, Any]]:
    """除占位节点外的节点（旧形态：恢复物化另起的媒体节点）。

    ★ E96-Ⅴ-8 起单结果回原卡：恢复成功后占位卡**自己**长成产物卡，这个清单
    应当为空；判"产物到了"用 `refilled_node`。
    """
    return [
        dict(node)
        for node in canvas.get("nodes", [])
        if isinstance(node, Mapping) and node.get("id") != placeholder_id
    ]


def refilled_node(
    canvas: Mapping[str, Any], *, placeholder_id: str
) -> dict[str, Any] | None:
    """E96-Ⅴ-8：占位卡**自己**回填成产物卡时返回它，否则 `None`。

    判据与产品一致：同 id、带非空 `assetId`、回执已清（执行痕迹不再留在卡上）。
    """
    node = nodes_by_id(canvas).get(placeholder_id)
    if node is None:
        return None
    asset_id = node.get("assetId")
    if not isinstance(asset_id, str) or not asset_id:
        return None
    if receipt_of(node) is not None:
        return None
    return node


def receipt_of(node: Mapping[str, Any]) -> Any:
    data = node.get("data")
    return data.get(RECEIPT_KEY) if isinstance(data, Mapping) else None


class _QuietThreadingHTTPServer(ThreadingHTTPServer):
    """客户端硬关连接是**预期行为**（服务进程被杀/连接池关闭），不是用例事故。"""

    def handle_error(self, request: Any, client_address: Any) -> None:
        error = sys.exc_info()[1]
        if isinstance(error, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


class FakeComfyUI:
    """一个会回话的假 ComfyUI：`/history/<id>` ＋ `/view`，并记录每次请求。

    - `history_mode="success"`：`status.completed=true`、`status_str="success"`、一组
      `images`（filename/subfolder/type 三格齐全——缺一格客户端会跳过该条目）；
    - `history_mode="error"`：`status_str="error"` ＋ `execution_error` 消息（终端失败）；
    - `view_status=500`：模拟「云端成了、本地取货失败」——恢复应留 `cloud_pending`；
    - `running_polls=N`：同一 prompt_id 的前 N 次 `/history` 回**空体**（ComfyUI 的
      "还没记上＝还在跑"那一态），第 N+1 次起才按 `history_mode` 回终态。用来把
      `ComfyUIClient.wait` 的「RUNNING → DONE」轮询序列**从真 HTTP 上**走一遍。

    `connections_closed` 由 `finish()` 计数：HTTP/1.1 keep-alive 下它在**客户端关连接**
    时 +1，用来观察 `_close_generation_http_client` 是否真的 `aclose()` 了旧执行器。
    """

    def __init__(
        self,
        *,
        output_bytes: bytes,
        output_filename: str = DEFAULT_OUTPUT_FILENAME,
        history_mode: str = HISTORY_MODE_SUCCESS,
        view_status: int = VIEW_MODE_OK,
        running_polls: int = 0,
    ) -> None:
        if running_polls < 0:
            raise ValueError(f"running_polls 不能为负：{running_polls!r}")
        self.output_bytes = output_bytes
        self.output_filename = output_filename
        self.history_mode = history_mode
        self.view_status = view_status
        self.running_polls = running_polls
        self.prompt_calls = 0
        self.history_calls = 0
        self.running_history_calls = 0
        self.view_calls = 0
        self.connections_closed = 0
        self.request_paths: list[str] = []
        self._history_calls_by_prompt: dict[str, int] = {}
        self._lock = threading.Lock()
        self._server = _QuietThreadingHTTPServer(
            ("127.0.0.1", 0), self._handler_class()
        )
        self._server.daemon_threads = True
        self.port = int(self._server.server_address[1])
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def _record(self, path: str) -> None:
        with self._lock:
            self.request_paths.append(path)

    def _handler_class(self) -> type[BaseHTTPRequestHandler]:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return  # 静音：用例只看计数与盘面

            def finish(self) -> None:
                try:
                    super().finish()
                finally:
                    with fake._lock:
                        fake.connections_closed += 1

            def _send_json(self, status: int, payload: Mapping[str, Any]) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _send_bytes(self, status: int, body: bytes, content_type: str) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:  # noqa: N802 —— BaseHTTPRequestHandler 的协议名
                parsed = urlparse(self.path)
                fake._record(f"POST {parsed.path}")
                if parsed.path == "/prompt":
                    with fake._lock:
                        fake.prompt_calls += 1
                    self._send_json(
                        VIEW_MODE_FAIL,
                        {"error": "恢复编排不得重新提交任务（用例的负判据）"},
                    )
                    return
                self._send_json(200, {})

            def do_GET(self) -> None:  # noqa: N802 —— BaseHTTPRequestHandler 的协议名
                parsed = urlparse(self.path)
                fake._record(f"GET {parsed.path}")
                if parsed.path.startswith("/history/"):
                    prompt_id = parsed.path[len("/history/") :]
                    self._send_json(200, fake._history_payload(prompt_id=prompt_id))
                    return
                if parsed.path == "/view":
                    with fake._lock:
                        fake.view_calls += 1
                    if fake.view_status != VIEW_MODE_OK:
                        self._send_json(
                            fake.view_status,
                            {"error": "取货失败（用例摆的）"},
                        )
                        return
                    self._send_bytes(
                        fake.view_status, fake.output_bytes, "image/png"
                    )
                    return
                self._send_json(404, {"error": f"未知路径：{parsed.path}"})

        return Handler

    def _history_payload(self, *, prompt_id: str) -> dict[str, Any]:
        with self._lock:
            self.history_calls += 1
            seen = self._history_calls_by_prompt.get(prompt_id, 0) + 1
            self._history_calls_by_prompt[prompt_id] = seen
            if seen <= self.running_polls:
                # ComfyUI 的 `/history` 是"跑完的账本"：id 不在返回体里 ⇒ 客户端判 RUNNING。
                # 回空对象就是线上那一态（`comfyui_client.py::ComfyUIClient.poll` 第 1 条）。
                self.running_history_calls += 1
                return {}
        if self.history_mode == HISTORY_MODE_ERROR:
            return {
                prompt_id: {
                    "status": {
                        "completed": True,
                        "status_str": "error",
                        "messages": [
                            [
                                "execution_error",
                                {"exception_message": "云端跑挂了（用例摆的）"},
                            ]
                        ],
                    },
                    "outputs": {},
                }
            }
        return {
            prompt_id: {
                "status": {
                    "completed": True,
                    "status_str": "success",
                    "messages": [],
                },
                "outputs": {
                    "9": {
                        "images": [
                            {
                                "filename": self.output_filename,
                                "subfolder": "",
                                "type": "output",
                            }
                        ]
                    }
                },
            }
        }

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5.0)


def wait_until(
    probe: Callable[[], Any],
    *,
    description: str,
    server: Any,
    timeout_seconds: float = 30.0,
) -> Any:
    deadline = time.monotonic() + timeout_seconds
    last_value: Any = None
    while time.monotonic() < deadline:
        last_value = probe()
        if last_value:
            return last_value
        time.sleep(0.1)
    raise AssertionError(
        f"等待「{description}」超时（{timeout_seconds:.0f}s）——"
        "生产入口的恢复编排没有收口？\n"
        f"最后读数：{last_value!r}\n"
        "服务日志尾：\n"
        f"{server.log_tail(lines=120)}"
    )


def wait_until_closed(
    probe: Callable[[], bool],
    *,
    description: str,
    timeout_seconds: float,
) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if probe():
            return
        time.sleep(0.05)
    raise AssertionError(f"等待「{description}」超时（{timeout_seconds:.1f}s）")
