r"""E620 移物（`move-object`）真接缝——真 `entry.main` ＋ 真 HTTP ＋ 真 SQLite/盘。

## 这条接缝查什么

移物（文字描述位置、单图契约）的**网关 → 本地轨 → ComfyUI → 产物落盘 → 源卡原地回填**
整条链，判据是 E620 的定稿口径：

- `POST /api/edit/move-object` 真 **201**；
- 请求体 `image_paths` **恰 1 条**、`prompt` 按字面进工作流（`pos.prompt`）；
- 产物**真落盘**（字节数 ＋ sha256；PNG 魔数）；
- `canvas.json` 出现产物卡，`data.path` 与回体 `path` 一致；
- 源卡原地回填：仍是那张源卡（id 不变）、卡面换成新资产，**派生边一条不多**；新资产的 `source` 记录仍在上游依赖视图里（`parent_path`／`role:"source"`／`input_index:0`）；
- 上游拒绝时 **500 `{ok:false,error,user_message}`**，占位卡翻错误态，**无假成功卡**；
- 同一发请求只产生**一次** ComfyUI 提交与**一张**卡；同源同 prompt 的失败重试扫旧红卡。

## 两种上游，别混

| 档 | 上游 | 能证明什么 |
|---|---|---|
| 管道档 | 本文件的 `FakeComfyUI`（真 TCP、按脚本回） | **只证管线不证模型**：201／字节／卡／边／失败体。不能记 E620 通过。 |
| 真机档 | env `E620_COMFYUI_BASE_URL` 指向的真 ComfyUI | E620 的**唯一**判据。 |

真机档需要真 ComfyUI（本机 `nvidia-smi` 不可用时，用显卡机上的实例并经 `COMFYUI_BASE_URL`
指过去）。未配置/不可达 ⇒ 两条真机档 `skip`，**不伪造通过**。

## P-101 已修

- `ensure_move_object_mask` 按源图同尺寸补**全图白 mask**，工作流/manifest 一字未动。
  P-101（`load_mask` 引用不存在的 `example_mask.png` ⇒ 真 ComfyUI `/prompt` 400
  ⇒ 网关 500）因此消失。
- 带 `E620_COMFYUI_BASE_URL` 时 `5 passed, 1 skipped`（跳过的是已退役的 P-101 诊断），
  真机档真 201／真产物字节/sha／画布卡／ derivation 边／依赖上游全部成立；不带 env 时
  `4 passed, 2 skipped`（两条真机档 skip）。证据在 `e620/run2-real/`、`e620/run3-real/`。
- **正式 E620 仍由 e1 复核后记录**；本文件的跑数只算"候选证据"，不自行写"通过"。
- `test_e620_p101_reproduction_*` 是阻塞期诊断：上游仍 400 时它绿（断言响亮失败、
  无假成功卡）；修好后自动 skip 并退役。本文件只写/跑测试，不改产品。

## 运行

```powershell
# 管道档（不需要 GPU）
.venv/Scripts/python.exe -m pytest tests/seam/test_e620_move_object_seam.py -v -k "not real"

# 真机档（现成的 16006 是远端口转发；别启停任何服务）
$env:E620_COMFYUI_BASE_URL = "http://127.0.0.1:16006"
.venv/Scripts/python.exe -m pytest tests/seam/test_e620_move_object_seam.py -v
```

证据落一次性临时工作区（`<run-tag>/<test>/`，不占 E 盘 GPU 号；
E620 正式记录由 e1/2c 落）。
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterator
from urllib.parse import urlparse

import httpx
import pytest

# ── 路径与常量 ──────────────────────────────────────────────────────────

SEAM_DIR = Path(__file__).resolve().parent
MINIMAX_ROOT = SEAM_DIR.parents[1]
REPO_ROOT = MINIMAX_ROOT.parent
# Why 允许覆盖：`.venv` 可能只是文档闸的精简环境（缺 fastapi/anyio/click）；
# 接缝全量必须用与 pytest 同一套依赖的解释器起真服务（缺省＝当前解释器）。
VENV_PYTHON = Path(
    os.environ.get("SEAM_SERVER_PYTHON") or sys.executable
).resolve()
SOURCE_FIXTURE = SEAM_DIR / "fixtures" / "move-object-source-512.png"
EVIDENCE_ROOT = (
    REPO_ROOT / "temp" / "2c-ab" / "controls" / "move-object-20261019" / "e620"
)

API_MOVE_OBJECT = "/api/edit/move-object"
API_IMPORT_EXTERNAL = "/api/files/import-external"
API_MEDIA_NODE = "/api/canvas/media-node"
API_CANVAS = "/api/canvas"
API_ASSETS = "/api/assets"
API_HEALTH_READY = "/api/health/ready"
API_UPSTREAM = "/api/dependencies/{asset_id}/upstream"

SOURCE_FILENAME = "move-object-source-512.png"
OUTPUT_FILENAME = "e620-move-object"
PROMPT_TEXT = "把画面里的红方块移到右上角"
RESOLUTION_2K = "2K"
PROMPT_MAX_LENGTH = 500
OUTPUT_SUBDIR = "output_files/media_edit"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
MOVE_OBJECT_LABEL = "Image move-object"
FAILURE_KEYS = frozenset({"ok", "error", "user_message"})
INVALID_REQUEST_CODE = "INVALID_REQUEST"

FAKE_PROMPT_ID = "e620-fake-prompt-1"
FAKE_OUTPUT_FILENAME = "e620-fake.png"
FAKE_REJECT_MESSAGE = "Prompt outputs failed validation"
FAKE_PNG_SIZE = (64, 64)
FAKE_PNG_COLOR = (200, 30, 30)

# 本地轨上传名（`media_editor_local._upload_filename`）：序号＝输入在 job.inputs 的
# 下标；移物作业 source 是 0、`ensure_move_object_mask` 追加的 mask 是 1。
UPLOAD_SOURCE_NAME_PREFIX = "media_edit_00."
UPLOAD_MASK_NAME_PREFIX = "media_edit_01."
# 工作流节点键（`comfyui-workflows/qwen_image_edit.json`）：适配器按 manifest 把
# `load_mask.inputs.image` 改写成上传回执的 name。
WORKFLOW_NODE_LOAD_SOURCE = "load_source"
WORKFLOW_NODE_LOAD_MASK = "load_mask"
WORKFLOW_MASK_DEFAULT_FILENAME = "example_mask.png"
# 移物分辨率那一格：`resolution` 由本地适配器映射到
# `output_scale.inputs.largest_size`（`media_editor_local.MOVE_OBJECT_RESOLUTION_LONGEST_EDGE`）。
# 这里钉的是**映射后的值**，不是"进没进 applied 桶"——见成功档那条断言。
WORKFLOW_NODE_OUTPUT_SCALE = "output_scale"
WORKFLOW_INPUT_LARGEST_SIZE = "largest_size"
#: 契约字面量（**不从实现 import**：两侧一起改就没人守约了）。
EXPECTED_LARGEST_SIZE_2K = 2048

REQUEST_TIMEOUT_SECONDS = 600.0
STARTUP_TIMEOUT_SECONDS = 90.0
READY_POLL_SECONDS = 0.2
TEARDOWN_TIMEOUT_SECONDS = 20.0
SYSTEM_STATS_TIMEOUT_SECONDS = 5.0
MULTIPART_FILENAME_RE = re.compile(rb'filename="([^"]+)"')
SLUG_RE = re.compile(r"[^0-9A-Za-z_.-]+")


# ── 小工具 ──────────────────────────────────────────────────────────────


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _slug(value: str) -> str:
    slug = SLUG_RE.sub("_", value).strip("_")
    return slug or "test"


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _png_bytes(width: int = FAKE_PNG_SIZE[0], height: int = FAKE_PNG_SIZE[1]) -> bytes:
    """一张真 PNG（管道档的取货字节；`PNG` 魔数与尺寸都要过）。"""
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (width, height), FAKE_PNG_COLOR).save(buffer, format="PNG")
    return buffer.getvalue()


def _multipart_filename(body: bytes) -> str | None:
    match = MULTIPART_FILENAME_RE.search(body)
    if match is None:
        return None
    name = match.group(1).decode("utf-8", "replace")
    return name if name.isascii() and name else None


# ── 脚本化假 ComfyUI（管道档专用；真 TCP）───────────────────────────────


@dataclass
class _RecordedUpstreamRequest:
    method: str
    path: str
    body: bytes


class _FakeComfyUIServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], owner: "FakeComfyUI") -> None:
        self.owner = owner
        super().__init__(address, _FakeComfyUIHandler)

    def handle_error(self, request: Any, client_address: Any) -> None:
        # 客户端收尾/reset 是预期动作（同 tests/seam/fake_comfyui.py 的处置）；
        # 其余异常照常打 traceback，别把真 bug 静默掉。
        error = sys.exc_info()[1]
        if isinstance(error, (ConnectionError, OSError)):
            return
        super().handle_error(request, client_address)


class _FakeComfyUIHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: _FakeComfyUIServer

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - 固定签名
        return

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 固定名
        self._handle("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._handle("POST")

    def _handle(self, method: str) -> None:
        parsed = urlparse(self.path)
        body = self._read_body()
        self.server.owner.record(method, parsed.path, body)
        status, payload, content_type = self.server.owner.route(
            method, parsed.path, body
        )
        self._send(status, payload, content_type)

    def _read_body(self) -> bytes:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            return b""
        try:
            length = int(raw_length)
        except ValueError:
            return b""
        return self.rfile.read(length) if length > 0 else b""

    def _send(self, status: int, payload: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if payload:
            self.wfile.write(payload)
        self.wfile.flush()


class FakeComfyUI:
    """按脚本回的假 ComfyUI（真 TCP，随机端口）。

    只实现本地轨用到的四端点：`/upload/image`、`/prompt`、`/history/<id>`、`/view`。
    `prompt_status=200` 时给成功账本；`400` 时返回与 ComfyUI 校验拒绝体同形的响应。
    """

    def __init__(self, *, prompt_status: int = 200) -> None:
        self.prompt_status = prompt_status
        self.output_png = _png_bytes()
        self.requests: list[_RecordedUpstreamRequest] = []
        self._lock = threading.Lock()
        self._server: _FakeComfyUIServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> "FakeComfyUI":
        self._server = _FakeComfyUIServer(("127.0.0.1", 0), self)
        self._thread = threading.Thread(
            target=self._server.serve_forever, name="e620-fake-comfyui", daemon=True
        )
        self._thread.start()
        return self

    def close(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None

    @property
    def base_url(self) -> str:
        if self._server is None:
            raise AssertionError("假 ComfyUI 还没 start()")
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def record(self, method: str, path: str, body: bytes) -> None:
        with self._lock:
            self.requests.append(_RecordedUpstreamRequest(method, path, body))

    def counts(self) -> dict[str, int]:
        with self._lock:
            snapshot = list(self.requests)
        counts: dict[str, int] = {}
        for item in snapshot:
            counts[item.path] = counts.get(item.path, 0) + 1
        return counts

    def route(self, method: str, path: str, body: bytes) -> tuple[int, bytes, str]:
        if method == "POST" and path == "/upload/image":
            name = _multipart_filename(body) or "uploaded.png"
            return _json_route(200, {"name": name, "subfolder": "", "type": "input"})
        if method == "POST" and path == "/prompt":
            if self.prompt_status == 200:
                return _json_route(200, {"prompt_id": FAKE_PROMPT_ID, "node_errors": {}})
            return _json_route(
                400,
                {
                    "error": {
                        "type": "prompt_outputs_failed_validation",
                        "message": FAKE_REJECT_MESSAGE,
                    },
                    "node_errors": {
                        "load_mask": {
                            "errors": [
                                {
                                    "type": "custom_validation_failed",
                                    "message": "Custom validation failed for node",
                                    "details": "image - Invalid image file: example_mask.png",
                                }
                            ],
                            "class_type": "LoadImage",
                        }
                    },
                },
            )
        if method == "GET" and path.startswith("/history/"):
            return _json_route(
                200,
                {
                    FAKE_PROMPT_ID: {
                        "status": {
                            "completed": True,
                            "status_str": "success",
                            "messages": [],
                        },
                        "outputs": {
                            "save": {
                                "images": [
                                    {
                                        "filename": FAKE_OUTPUT_FILENAME,
                                        "subfolder": "",
                                        "type": "output",
                                    }
                                ]
                            }
                        },
                    }
                },
            )
        if method == "GET" and path == "/view":
            return 200, self.output_png, "image/png"
        if method == "GET" and path == "/system_stats":
            return _json_route(
                200,
                {
                    "system": {"os": "fake", "comfyui_version": "e620-fake"},
                    "devices": [{"name": "fake-gpu", "type": "cuda"}],
                },
            )
        return _json_route(404, {"error": {"message": f"unhandled {method} {path}"}})


def _json_route(status: int, payload: Any) -> tuple[int, bytes, str]:
    return (
        status,
        json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        "application/json; charset=utf-8",
    )


@pytest.fixture
def fake_success() -> Iterator[FakeComfyUI]:
    fake = FakeComfyUI(prompt_status=200).start()
    try:
        yield fake
    finally:
        fake.close()


@pytest.fixture
def fake_reject() -> Iterator[FakeComfyUI]:
    fake = FakeComfyUI(prompt_status=400).start()
    try:
        yield fake
    finally:
        fake.close()


# ── 真 `entry.main` 栈 ──────────────────────────────────────────────────


@dataclass
class Stack:
    base_url: str
    workspace: Path
    log_path: Path
    evidence_dir: Path
    comfyui_base_url: str
    process: subprocess.Popen[bytes]
    log_file: Any = field(repr=False)

    @property
    def log_tail(self) -> str:
        try:
            content = self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return "<日志不可读>"
        return "\n".join(content.splitlines()[-60:])


def _wait_ready(stack: Stack) -> None:
    deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
    last_error: str | None = None
    url = f"{stack.base_url}{API_HEALTH_READY}"
    while time.monotonic() < deadline:
        if stack.process.poll() is not None:
            raise AssertionError(
                f"服务进程提前退出（code={stack.process.returncode}）——日志尾：\n"
                f"{stack.log_tail}"
            )
        try:
            with httpx.Client(timeout=5.0) as probe:
                response = probe.get(url)
            if response.status_code == 200:
                return
            last_error = f"{response.status_code}: {response.text[:200]}"
        except httpx.HTTPError as error:
            last_error = repr(error)
        time.sleep(READY_POLL_SECONDS)
    raise AssertionError(
        f"服务 {STARTUP_TIMEOUT_SECONDS}s 内未就绪（last={last_error}）——日志尾：\n"
        f"{stack.log_tail}"
    )


def _stop(stack: Stack) -> None:
    try:
        if stack.process.poll() is None:
            stack.process.terminate()
            try:
                stack.process.wait(timeout=TEARDOWN_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                stack.process.kill()
                stack.process.wait(timeout=TEARDOWN_TIMEOUT_SECONDS)
    finally:
        try:
            stack.log_file.close()
        except OSError:
            pass


@pytest.fixture
def start_stack() -> Iterator[Callable[[str], Stack]]:
    """按给定 ComfyUI 地址起一个真 `server.entry.main`（隔离工作区/端口）。"""
    run_tag = os.environ.get("E620_RUN_TAG") or time.strftime("%Y%m%d-%H%M%S")
    counter = {"n": 0}
    started: list[Stack] = []

    def _start(comfyui_base_url: str, *, label: str | None = None) -> Stack:
        counter["n"] += 1
        slug = f"{_slug(label or 'stack')}-{counter['n']:02d}"
        evidence_dir = EVIDENCE_ROOT / run_tag / slug
        workspace_root = evidence_dir / "ws"
        workspace_root.mkdir(parents=True, exist_ok=True)
        canvas_path = workspace_root / "canvas.json"
        log_path = evidence_dir / "server.log"
        port = _free_port()
        env = os.environ.copy()
        env["STARDUST_DATA_DIR"] = str(evidence_dir / "hub")
        env["STARDUST_LOG_DIR"] = str(evidence_dir / "logs")
        env["COMFYUI_BASE_URL"] = comfyui_base_url
        # P-254：工作流库用仓内固定目录，不依赖单机 STARDUST_DATA_DIR 里的副本。
        env["COMFYUI_WORKFLOW_DIR"] = str(MINIMAX_ROOT / "comfyui-workflows")
        env.pop("STARDUST_WORKSPACE_INSTANCE_ID", None)
        env.pop("STARDUST_WORKSPACE_GENERATION", None)
        bootstrap = (
            "from pathlib import Path; "
            "from server.entry import main; "
            f"main(Path({str(canvas_path)!r}), port={port})"
        )
        log_file = open(log_path, "wb")
        process = subprocess.Popen(
            [str(VENV_PYTHON), "-c", bootstrap],
            cwd=str(MINIMAX_ROOT),
            env=env,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
        stack = Stack(
            base_url=f"http://127.0.0.1:{port}",
            workspace=workspace_root,
            log_path=log_path,
            evidence_dir=evidence_dir,
            comfyui_base_url=comfyui_base_url,
            process=process,
            log_file=log_file,
        )
        started.append(stack)
        try:
            _wait_ready(stack)
        except BaseException:
            _stop(stack)
            raise
        return stack

    try:
        yield _start
    finally:
        for stack in started:
            _stop(stack)


@pytest.fixture(scope="module")
def real_comfyui_base_url() -> str:
    """真 ComfyUI 的基址（未配置/不可达 ⇒ skip，不伪造）。"""
    base = os.environ.get("E620_COMFYUI_BASE_URL") or os.environ.get("COMFYUI_BASE_URL")
    if base is None or base.strip() == "":
        pytest.skip(
            "E620 阻塞在 GPU/服务：未设置 E620_COMFYUI_BASE_URL（真 ComfyUI 基址）"
        )
    base = base.rstrip("/")
    try:
        with httpx.Client(timeout=SYSTEM_STATS_TIMEOUT_SECONDS) as probe:
            response = probe.get(f"{base}/system_stats")
    except httpx.HTTPError as error:
        pytest.skip(f"E620 阻塞在 GPU/服务：{base}/system_stats 不可达（{error!r}）")
    if response.status_code != 200:
        pytest.skip(
            f"E620 阻塞在 GPU/服务：{base}/system_stats 回 {response.status_code}"
        )
    return base


# ── 网关 API 小件 ──────────────────────────────────────────────────────


def _client(stack: Stack) -> httpx.Client:
    return httpx.Client(base_url=stack.base_url, timeout=REQUEST_TIMEOUT_SECONDS)


def _seed_source_card(
    client: httpx.Client, stack: Stack
) -> tuple[str, str]:
    """真 API 造一张图片产品卡：import-external → canvas/media-node。"""
    if not SOURCE_FIXTURE.is_file():
        raise AssertionError(f"E620 源图夹具缺失：{SOURCE_FIXTURE}")
    fixture_copy = stack.evidence_dir / "fixtures" / SOURCE_FILENAME
    fixture_copy.parent.mkdir(parents=True, exist_ok=True)
    fixture_copy.write_bytes(SOURCE_FIXTURE.read_bytes())

    imported = client.post(
        API_IMPORT_EXTERNAL, json={"paths": [str(fixture_copy)]}
    )
    assert imported.status_code == 201, imported.text
    imported_body = imported.json()
    rows = imported_body.get("imported")
    assert isinstance(rows, list) and len(rows) == 1, imported_body
    asset_path = rows[0].get("path")
    assert isinstance(asset_path, str) and asset_path, rows[0]

    node = client.post(
        API_MEDIA_NODE,
        json={"assetPath": asset_path, "position": {"x": 240, "y": 220}},
    )
    assert node.status_code == 201, node.text
    node_body = node.json()
    node_id = node_body.get("nodeId")
    assert isinstance(node_id, str) and node_id, node_body
    _write_json(
        stack.evidence_dir / "seed.json",
        {"imported": imported_body, "media_node": node_body},
    )
    return asset_path, node_id


def _move_object_payload(
    source_path: str,
    source_node_id: str,
    *,
    prompt: str = PROMPT_TEXT,
    filename: str = OUTPUT_FILENAME,
) -> dict[str, Any]:
    return {
        "image_paths": [source_path],
        "prompt": prompt,
        "resolution": RESOLUTION_2K,
        "source_node_id": source_node_id,
        "filename": filename,
    }


def _get_canvas(client: httpx.Client) -> dict[str, Any]:
    response = client.get(API_CANVAS)
    assert response.status_code == 200, response.text
    body = response.json()
    assert isinstance(body, dict), body
    return body


def _assets_by_path(client: httpx.Client, relative_path: str) -> list[dict[str, Any]]:
    response = client.get(API_ASSETS, params={"path": relative_path})
    assert response.status_code == 200, response.text
    body = response.json()
    assets = body.get("assets")
    assert isinstance(assets, list), body
    return [asset for asset in assets if isinstance(asset, dict)]


def _capture_source_baseline(
    client: httpx.Client, source_node_id: str
) -> tuple[list[Any], str]:
    """填回前的基线：全画布边表＋源卡当前 assetId（成功档要断「换了资产、没加边」）。"""
    canvas = _get_canvas(client)
    edges = canvas.get("edges")
    assert isinstance(edges, list), canvas
    source_asset_id = next(
        (
            node.get("assetId")
            for node in canvas.get("nodes", [])
            if isinstance(node, dict) and node.get("id") == source_node_id
        ),
        None,
    )
    assert isinstance(source_asset_id, str) and source_asset_id, canvas
    return edges, source_asset_id


def _get_upstream(client: httpx.Client, asset_id: str) -> dict[str, Any]:
    response = client.get(API_UPSTREAM.format(asset_id=asset_id))
    assert response.status_code == 200, response.text
    body = response.json()
    assert isinstance(body, dict), body
    return body


def _failed_placeholders(canvas: dict[str, Any]) -> list[dict[str, Any]]:
    nodes = canvas.get("nodes")
    assert isinstance(nodes, list), canvas
    return [
        node
        for node in nodes
        if isinstance(node, dict)
        and node.get("type") == "placeholder"
        and isinstance(node.get("data"), dict)
        and node["data"].get("status") == "error"
    ]


def _output_files(stack: Stack) -> list[Path]:
    directory = stack.workspace / OUTPUT_SUBDIR
    if not directory.is_dir():
        return []
    return [path for path in directory.iterdir() if path.is_file()]


def _assert_failure_body(body: dict[str, Any]) -> str:
    assert set(body) == FAILURE_KEYS, body
    assert body["ok"] is False, body
    error = body.get("error")
    user_message = body.get("user_message")
    assert isinstance(error, str) and error, body
    assert error.startswith(f"{MOVE_OBJECT_LABEL} failed:"), error
    assert isinstance(user_message, str) and user_message, body
    return user_message


def _assert_success_contract(
    client: httpx.Client,
    stack: Stack,
    response: httpx.Response,
    *,
    source_path: str,
    source_node_id: str,
    model_backed: bool,
    edges_before: list[Any],
    source_asset_id_before: str,
) -> dict[str, Any]:
    """E620 成功档判据：201 → 产物字节/sha → 画布卡（原地回填源卡，不新增派生边）。"""
    assert response.status_code == 201, (
        f"E620 要真 201，实际 {response.status_code}：{response.text}"
    )
    body = response.json()
    assert body.get("ok") is True, body
    relative_path = body.get("path")
    assert isinstance(relative_path, str) and relative_path, body
    parent = PurePosixPath(relative_path).parent.as_posix()
    assert parent == OUTPUT_SUBDIR, relative_path

    absolute_path = stack.workspace / relative_path
    assert absolute_path.is_file(), f"产物没有落盘：{absolute_path}"
    payload = absolute_path.read_bytes()
    assert payload.startswith(PNG_MAGIC), "产物不是 PNG"
    assert len(payload) > len(PNG_MAGIC), "产物是空文件"
    digest = _sha256(payload)

    width = body.get("width")
    height = body.get("height")
    # `probe_media` 回的宽高是数值（浮点也算）；只判"正数"，不替它挑 int/float。
    assert isinstance(width, (int, float)) and not isinstance(width, bool) and width > 0, body
    assert isinstance(height, (int, float)) and not isinstance(height, bool) and height > 0, body
    assert "prompt" in body.get("applied_params", []), body
    # ★ 判据改：「移物分辨率接入输出最长边」把 move_object 的
    # `resolution` 从**忽略**改成**消费**——`media_editor_local.py` 的
    # `MOVE_OBJECT_RESOLUTION_LONGEST_EDGE` 把它映射成 `output_scale.largest_size`
    # 并 `applied.append("resolution")`，**根本不走 ignored 分支**。
    # 旧断言「resolution 在 ignored_params」是产品改对之前的语义，故改判：
    # 生效要报 applied，同时**不许**再出现在 ignored 里（两者互斥，都断才算钉住）。
    assert "resolution" in body.get("applied_params", []), body
    assert "resolution" not in body.get("ignored_params", {}), body

    canvas = _get_canvas(client)
    nodes = canvas.get("nodes")
    edges = canvas.get("edges")
    assert isinstance(nodes, list) and isinstance(edges, list), canvas
    success_nodes = [
        node
        for node in nodes
        if isinstance(node, dict)
        and isinstance(node.get("data"), dict)
        and node["data"].get("path") == relative_path
    ]
    assert len(success_nodes) == 1, f"产物卡应恰一张，实际 {len(success_nodes)}"
    node = success_nodes[0]
    assert node.get("type") == "image", node
    # ★ E96-Ⅴ-9：成功档改为**原地回填源卡**——不去新建一张卡、
    # 也不补派生边（`build_media_node` 的 `replace_node_id` 支在补边之前 return）。
    # 判据三条互为咬合：卡还是那张源卡（退回"新开一张"⇒ 第 1 条红）、
    # 卡面换成了新资产（填充没生效 / 换了别的 id ⇒ 第 2 条红）、
    # 边一条不多（又补边 ⇒ 第 3 条红）。
    assert node.get("id") == source_node_id, (
        f"成功档应原地回填源卡（{source_node_id}），实际节点 id={node.get('id')}"
    )
    # 产物卡按 `data.path` 筛选且恰一张 ⇒「卡面路径 == 回体 path」由筛选条件保证，不单列断言。
    assets = _assets_by_path(client, relative_path)
    assert len(assets) == 1, assets
    asset_id = assets[0].get("id")
    assert isinstance(asset_id, str) and asset_id, assets[0]
    asset_id_on_card = node.get("assetId")
    assert isinstance(asset_id_on_card, str) and asset_id_on_card, node
    assert asset_id_on_card == asset_id, (
        "填回后的 assetId 应是新资产："
        f"卡面 {asset_id_on_card}，新资产 {asset_id}"
    )
    assert asset_id_on_card != source_asset_id_before, (
        "填回后的 assetId 应换成新资产："
        f"编辑前 {source_asset_id_before}，现在还是它"
    )
    assert edges == edges_before, (
        "原地回填不应新增派生边（E96-Ⅴ-9）："
        f"编辑前 {len(edges_before)} 条，编辑后 {len(edges)} 条"
    )
    assert _failed_placeholders(canvas) == [], "成功档不许留失败占位卡"

    upstream = _get_upstream(client, asset_id)
    matches = [
        item
        for item in upstream.get("nodes", [])
        if isinstance(item, dict)
        and item.get("parent_path") == source_path
        and item.get("role") == "source"
        and item.get("input_index") == 0
    ]
    assert matches, upstream

    evidence = {
        "model_backed": model_backed,
        "http_status": response.status_code,
        "response": body,
        "artifact": {
            "absolute_path": str(absolute_path),
            "bytes": len(payload),
            "sha256": digest,
            "width": width,
            "height": height,
        },
        "canvas_node": node,
        "canvas_edges_before": edges_before,
        "canvas_edges_after": edges,
        "asset_upstream": upstream,
    }
    _write_json(stack.evidence_dir / "success-evidence.json", evidence)
    return evidence


# ── 测试：管道档（假 ComfyUI；只证管线不证模型）─────────────────────────


def test_e620_fake_upstream_success_pipeline(
    start_stack: Callable[[str], Stack], fake_success: FakeComfyUI
) -> None:
    """管道档：假上游成功 ⇒ 201 → 真字节/sha → 画布卡原地回填（不新增派生边；**不证模型**）。"""
    stack = start_stack(fake_success.base_url, label="fake-success")
    with _client(stack) as client:
        source_path, source_node_id = _seed_source_card(client, stack)
        edges_before, source_asset_id_before = _capture_source_baseline(client, source_node_id)
        before = fake_success.counts()
        response = client.post(
            API_MOVE_OBJECT,
            json=_move_object_payload(source_path, source_node_id),
        )
        after = fake_success.counts()
        _write_json(
            stack.evidence_dir / "request-response.json",
            {
                "model_backed": False,
                "status": response.status_code,
                "body": response.json(),
            },
        )
        _assert_success_contract(
            client,
            stack,
            response,
            source_path=source_path,
            source_node_id=source_node_id,
            model_backed=False,
            edges_before=edges_before,
            source_asset_id_before=source_asset_id_before,
        )
        # Why 钉 `/prompt` 体（独立审计：假上游对 `/prompt` 无条件回 200
        # ⇒ 变异「`ensure_move_object_mask` 恒不补 mask」下本档仍绿）：假 ComfyUI 不
        # 校验工作流，只有把「本轮上传的 mask 名」钉进 `load_mask.inputs.image`，
        # 才能证明移物真补了蒙版并注入，而不是让工作流继续引用不存在的
        # `example_mask.png`（真 ComfyUI 在校验阶段就 400）。
        upload_names = [
            filename
            for request in fake_success.requests
            if request.method == "POST" and request.path == "/upload/image"
            for filename in (_multipart_filename(request.body),)
            if filename is not None
        ]
        mask_upload_names = [
            name for name in upload_names if name.startswith(UPLOAD_MASK_NAME_PREFIX)
        ]
        source_upload_names = [
            name for name in upload_names if name.startswith(UPLOAD_SOURCE_NAME_PREFIX)
        ]
        assert len(mask_upload_names) == 1, (
            f"移物必须上传本轮补的 mask（{UPLOAD_MASK_NAME_PREFIX}*），"
            f"实际上传：{upload_names}"
        )
        assert len(source_upload_names) == 1, (
            f"移物必须上传源图（{UPLOAD_SOURCE_NAME_PREFIX}*），"
            f"实际上传：{upload_names}"
        )
        mask_upload_name = mask_upload_names[0]
        source_upload_name = source_upload_names[0]

        prompt_requests = [
            request
            for request in fake_success.requests
            if request.method == "POST" and request.path == "/prompt"
        ]
        assert len(prompt_requests) == 1, (
            f"一发移物应恰一次 `/prompt` 提交，实际 {len(prompt_requests)}"
        )
        prompt_body = prompt_requests[0].body.decode("utf-8")
        workflow = json.loads(prompt_body)["prompt"]
        mask_node_image = workflow[WORKFLOW_NODE_LOAD_MASK]["inputs"]["image"]
        source_node_image = workflow[WORKFLOW_NODE_LOAD_SOURCE]["inputs"]["image"]
        assert mask_node_image == mask_upload_name, (
            "`load_mask` 必须引用本轮上传的 mask 名，实际 "
            f"{mask_node_image!r}（上传名 {mask_upload_name!r}）"
        )
        assert source_node_image == source_upload_name, (
            "`load_source` 必须引用本轮上传的源图名，实际 "
            f"{source_node_image!r}（上传名 {source_upload_name!r}）"
        )
        assert WORKFLOW_MASK_DEFAULT_FILENAME not in prompt_body, (
            "`/prompt` 体里不许残留工作流自带的 "
            f"{WORKFLOW_MASK_DEFAULT_FILENAME}"
        )
        assert source_upload_name in prompt_body, (
            f"`/prompt` 体里必须出现本轮源图上传名 {source_upload_name!r}"
        )
        # ★ 补测 #4：`resolution` 不只"进了 applied 桶"，**桶里的值**也要对。
        # 已证数值：`MOVE_OBJECT_RESOLUTION_LONGEST_EDGE["2K"]` 2048→1024 时，本文件
        # 原来的断言（`applied_params` 有 `resolution`、`ignored_params` 没有）**全绿**——
        # 只见桶不见数，输出尺寸悄悄缩一半没人知道。这里钉**提交给 `/prompt` 的那个数**。
        assert WORKFLOW_NODE_OUTPUT_SCALE in workflow, sorted(workflow)
        injected_largest_size = workflow[WORKFLOW_NODE_OUTPUT_SCALE]["inputs"][
            WORKFLOW_INPUT_LARGEST_SIZE
        ]
        assert isinstance(injected_largest_size, int) and not isinstance(
            injected_largest_size, bool
        ), injected_largest_size
        assert injected_largest_size == EXPECTED_LARGEST_SIZE_2K, (
            f"{RESOLUTION_2K} 档必须映射到输出最长边 {EXPECTED_LARGEST_SIZE_2K}，"
            f"实际提交的是 {injected_largest_size!r}"
            "（`MOVE_OBJECT_RESOLUTION_LONGEST_EDGE` 漂了）"
        )
        _write_json(
            stack.evidence_dir / "upstream-counts.json",
            {
                "before": before,
                "after": after,
                "prompt_delta": after.get("/prompt", 0) - before.get("/prompt", 0),
                "upload_delta": after.get("/upload/image", 0)
                - before.get("/upload/image", 0),
            },
        )
    # "一发"的判据是**一次 /prompt 提交**；upload 是输入（源图＋移物补的白蒙版），
    # 数量随适配器内部件走，不在这里钉死。
    assert after.get("/prompt", 0) - before.get("/prompt", 0) == 1


def test_e620_upstream_rejection_is_loud_and_leaves_no_success_card(
    start_stack: Callable[[str], Stack], fake_reject: FakeComfyUI
) -> None:
    """失败档：上游 `/prompt` 400 ⇒ 500 三键、占位卡翻错误态、无假成功卡。"""
    stack = start_stack(fake_reject.base_url, label="fake-reject")
    with _client(stack) as client:
        source_path, source_node_id = _seed_source_card(client, stack)
        before = fake_reject.counts()
        response = client.post(
            API_MOVE_OBJECT,
            json=_move_object_payload(source_path, source_node_id),
        )
        after = fake_reject.counts()
        _write_json(
            stack.evidence_dir / "request-response.json",
            {
                "model_backed": False,
                "status": response.status_code,
                "body": response.json(),
            },
        )
        assert response.status_code == 500, response.text
        user_message = _assert_failure_body(response.json())
        assert user_message.startswith("本地轨提交被拒："), user_message
        assert FAKE_REJECT_MESSAGE in user_message, user_message

        assert _output_files(stack) == [], "失败档不许落下产物文件"
        canvas = _get_canvas(client)
        failed = _failed_placeholders(canvas)
        assert len(failed) == 1, f"失败应恰一张错误占位卡，实际 {len(failed)}"
        placeholder = failed[0]
        assert placeholder["data"].get("errorMessage") == user_message, placeholder
        assert placeholder["data"].get("model") == "Move Object", placeholder
        assert not [
            node
            for node in canvas.get("nodes", [])
            if isinstance(node, dict)
            and isinstance(node.get("data"), dict)
            and str(node["data"].get("path", "")).startswith(OUTPUT_SUBDIR)
        ], "失败档不许出现产物卡"
        incoming = [
            edge
            for edge in canvas.get("edges", [])
            if isinstance(edge, dict) and edge.get("target") == placeholder.get("id")
        ]
        assert len(incoming) == 1, incoming
        assert incoming[0].get("source") == source_node_id, incoming[0]
        _write_json(
            stack.evidence_dir / "upstream-counts.json",
            {
                "before": before,
                "after": after,
                "prompt_delta": after.get("/prompt", 0) - before.get("/prompt", 0),
                "upload_delta": after.get("/upload/image", 0)
                - before.get("/upload/image", 0),
            },
        )
    assert after.get("/prompt", 0) - before.get("/prompt", 0) == 1


def test_e620_invalid_requests_rejected_before_upstream(
    start_stack: Callable[[str], Stack], fake_success: FakeComfyUI
) -> None:
    """入参档：坏体 400 `INVALID_REQUEST`，**不发** ComfyUI、**不建**卡。"""
    stack = start_stack(fake_success.base_url, label="invalid-requests")
    with _client(stack) as client:
        source_path, source_node_id = _seed_source_card(client, stack)
        baseline = _get_canvas(client)
        baseline_nodes = len(baseline.get("nodes", []))
        before = fake_success.counts()

        valid = _move_object_payload(source_path, source_node_id)
        cases: list[tuple[str, dict[str, Any]]] = [
            ("image_paths 缺失", {k: v for k, v in valid.items() if k != "image_paths"}),
            ("image_paths 空数组", {**valid, "image_paths": []}),
            ("image_paths 两条", {**valid, "image_paths": [source_path, source_path]}),
            ("prompt 缺失", {k: v for k, v in valid.items() if k != "prompt"}),
            ("prompt 空串", {**valid, "prompt": ""}),
            ("prompt 纯空白", {**valid, "prompt": "   "}),
            ("prompt 超长", {**valid, "prompt": "x" * (PROMPT_MAX_LENGTH + 1)}),
            ("resolution 非法", {**valid, "resolution": "8K"}),
            ("未知字段", {**valid, "bbox": {"x1": 0, "y1": 0, "x2": 1, "y2": 1}}),
        ]
        results: list[dict[str, Any]] = []
        for name, payload in cases:
            response = client.post(API_MOVE_OBJECT, json=payload)
            body = response.json()
            assert response.status_code == 400, f"{name}: {response.status_code} {response.text}"
            assert body.get("code") == INVALID_REQUEST_CODE, f"{name}: {body}"
            assert isinstance(body.get("message"), str) and body["message"], f"{name}: {body}"
            results.append({"case": name, "status": response.status_code, "body": body})

        after = fake_success.counts()
        assert after.get("/prompt", 0) == before.get("/prompt", 0), after
        assert after.get("/upload/image", 0) == before.get("/upload/image", 0), after
        canvas = _get_canvas(client)
        assert len(canvas.get("nodes", [])) == baseline_nodes, "坏体不许建卡"
        _write_json(stack.evidence_dir / "invalid-requests.json", results)


def test_e620_single_submission_and_retry_sweeps_failed_card(
    start_stack: Callable[[str], Stack], fake_reject: FakeComfyUI
) -> None:
    """一发请求＝一次提交＋一张卡；同源同 prompt 失败重试扫旧红卡（不积卡）。"""
    stack = start_stack(fake_reject.base_url, label="retry")
    with _client(stack) as client:
        source_path, source_node_id = _seed_source_card(client, stack)
        payload = _move_object_payload(source_path, source_node_id)

        before_first = fake_reject.counts()
        first = client.post(API_MOVE_OBJECT, json=payload)
        after_first = fake_reject.counts()
        assert first.status_code == 500, first.text
        canvas_first = _get_canvas(client)
        failed_first = _failed_placeholders(canvas_first)
        assert len(failed_first) == 1, len(failed_first)
        first_id = failed_first[0].get("id")
        assert isinstance(first_id, str) and first_id

        before_second = fake_reject.counts()
        second = client.post(API_MOVE_OBJECT, json=payload)
        after_second = fake_reject.counts()
        assert second.status_code == 500, second.text
        canvas_second = _get_canvas(client)
        failed_second = _failed_placeholders(canvas_second)
        assert len(failed_second) == 1, f"重试不许积卡，实际 {len(failed_second)}"
        second_id = failed_second[0].get("id")
        assert isinstance(second_id, str) and second_id
        assert second_id != first_id, "旧红卡应被扫掉，新卡应是新 id"

        assert after_first.get("/prompt", 0) - before_first.get("/prompt", 0) == 1
        assert after_second.get("/prompt", 0) - before_second.get("/prompt", 0) == 1
        _write_json(
            stack.evidence_dir / "retry-evidence.json",
            {
                "first_id": first_id,
                "second_id": second_id,
                "failed_card_count_after_first": len(failed_first),
                "failed_card_count_after_second": len(failed_second),
                "prompt_delta_first": after_first.get("/prompt", 0)
                - before_first.get("/prompt", 0),
                "prompt_delta_second": after_second.get("/prompt", 0)
                - before_second.get("/prompt", 0),
            },
        )


# ── 测试：真机档（真 ComfyUI；E620 的唯一判据）─────────────────────────


def test_e620_real_201_artifact_card_and_edge(
    start_stack: Callable[[str], Stack], real_comfyui_base_url: str
) -> None:
    """E620 真机档：真 ComfyUI 真 201 → 真产物 → 画布卡原地回填（不新增派生边）。

    P-101（`load_mask` 引用不存在的 `example_mask.png`）曾使上游 400 ⇒ 本测试**红**；
    修复后转绿。修前不许把 fake 档当 E620 通过。
    """
    stack = start_stack(real_comfyui_base_url, label="real-comfyui")
    with _client(stack) as client:
        source_path, source_node_id = _seed_source_card(client, stack)
        edges_before, source_asset_id_before = _capture_source_baseline(client, source_node_id)
        response = client.post(
            API_MOVE_OBJECT,
            json=_move_object_payload(source_path, source_node_id),
        )
        _write_json(
            stack.evidence_dir / "request-response.json",
            {
                "model_backed": True,
                "comfyui_base_url": real_comfyui_base_url,
                "status": response.status_code,
                "body": response.json(),
            },
        )
        _assert_success_contract(
            client,
            stack,
            response,
            source_path=source_path,
            source_node_id=source_node_id,
            model_backed=True,
            edges_before=edges_before,
            source_asset_id_before=source_asset_id_before,
        )


def test_e620_p101_reproduction_real_comfyui(
    start_stack: Callable[[str], Stack], real_comfyui_base_url: str
) -> None:
    """P-101 诊断：真 ComfyUI 缺 `example_mask.png` 时，移物必须**响亮失败**。

    这不是 E620 成功档：它只记录阻塞。修复后（上游 `/prompt` 不再 400）本测试 skip
    并退役，成功判据由 `test_e620_real_201_artifact_card_and_edge` 承担。
    """
    try:
        with httpx.Client(timeout=SYSTEM_STATS_TIMEOUT_SECONDS) as probe:
            mask_probe = probe.get(
                f"{real_comfyui_base_url}/view",
                params={
                    "filename": "example_mask.png",
                    "subfolder": "",
                    "type": "input",
                },
            )
        mask_probe_status: int | None = mask_probe.status_code
    except httpx.HTTPError as error:
        mask_probe_status = None
        mask_probe_error = repr(error)
    else:
        mask_probe_error = None

    stack = start_stack(real_comfyui_base_url, label="p101")
    with _client(stack) as client:
        source_path, source_node_id = _seed_source_card(client, stack)
        response = client.post(
            API_MOVE_OBJECT,
            json=_move_object_payload(source_path, source_node_id),
        )
        body = response.json()
        evidence = {
            "comfyui_base_url": real_comfyui_base_url,
            "example_mask_file_status": mask_probe_status,
            "example_mask_probe_error": mask_probe_error,
            "gateway_status": response.status_code,
            "gateway_body": body,
        }
        _write_json(stack.evidence_dir / "p101-evidence.json", evidence)

        if response.status_code == 201:
            pytest.skip("P-101 已修：真 ComfyUI 已走通成功档，本诊断测试退役")
        assert response.status_code == 500, response.text
        user_message = _assert_failure_body(body)
        assert FAKE_REJECT_MESSAGE in user_message, user_message
        assert "本地轨提交被拒" in user_message, user_message
        assert _output_files(stack) == [], "失败档不许落下产物文件"
        canvas = _get_canvas(client)
        failed = _failed_placeholders(canvas)
        assert len(failed) == 1, len(failed)
        assert failed[0]["data"].get("errorMessage") == user_message, failed[0]
        assert not [
            node
            for node in canvas.get("nodes", [])
            if isinstance(node, dict)
            and isinstance(node.get("data"), dict)
            and str(node["data"].get("path", "")).startswith(OUTPUT_SUBDIR)
        ], "失败档不许出现产物卡"
