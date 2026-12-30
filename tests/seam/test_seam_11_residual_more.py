r"""接缝网 #11 **残留补测·第二件**：`/object_info` 上限、`GET /queue` 真身、
两个 `upload_image` 调用点。

## 这条文件补什么

`test_seam_11_comfyui_protocol.py`（16 条）与 `test_seam_11_residual.py`（22 条）
已钉提交体、`/history` 三态、`/view`、上传口的**客户端单点**与网关上传口。
本文件补它们没覆盖的三格：

| 组 | 格子 | 回源结论（先读源码再写断言） |
|---|---|---|
| A | `/object_info` 的 **16MB 上限**（两道：`content-length` 预检 ＋ 实读字节） | `comfyui_client._object_info` **两道都抛** `ComfyUIClientError`，**不截断、不硬解析**（`MAX_OBJECT_INFO_BYTES = 16 * 1024 * 1024`，与 `MAX_EXECUTABLE_SNAPSHOT_BYTES` 同值） |
| B | `GET /queue` | ★ **P-456 起已实现**：`comfyui_client.queue_contains` 在 `wait` 里只读判活（history 查不到时才打；两边都没有 ⇒ `ComfyUITaskGoneError`）。这一格防的就是任务被外部杀掉后判不出来（d8 39 分钟 412 次）。本组钉：方法面存在、正常链（`poll` 直接 DONE）零请求、判活有界 |
| C | 两个 `upload_image` 调用点**实打** | `canvas.media_editor_local.LocalMediaEditor._upload_inputs`、`engines.comfyui_engine._reference_params`（经 `ComfyUIGenerateEngine.submit_workflow` 驱动） |

## 替换面（一个字节都不改 `fake_comfyui.py`）

`fake_comfyui.FakeComfyUI` 只认 `/system_stats`、`/prompt`、`/history/<id>`、`/view`。
本文件用**子类**在运行时补 `/upload/image`、`/object_info`、`/queue`，并加一种
「不带 `Content-Length`、靠关连接定界」的回话（走客户端的"实读"那道检查）。
其余（记录、断连、脚本耗尽）全沿基类。

## 零真网

真 `ComfyUIClient` ＋ 真 TCP 假 ComfyUI（`127.0.0.1:0`，内核选端口）。没有云端、
没有固定端口、没有 GPU。C 组另用真 `WorkflowLibrary`（tmp 目录里的真 JSON）与
真 `LocalMediaEditor` / 真 `ComfyUIGenerateEngine`——只有网络那一头是替身。

## 不替产品改期望

- `GET /queue` 的旧口径（"未测"与"没实现"两种说法对不上）**已由 P-456 关闭**：
  客户端补上只读判活（`queue_contains`），本文件按**新源码**钉（方法存在 ＋ 正常链
  零请求 ＋ 判活有界）。"队列编排/取消"仍不归客户端——那一条没变。
- `/object_info` 超限**抛错**（不是截断返回半截）——这是源码当前真行为，照钉。
"""

from __future__ import annotations

import json
import re
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

import pytest

# 测试件同目录：显式插一次 sys.path（换 importmode 也不会"测不到"，本仓有前科）。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fake_comfyui import (  # noqa: E402
    DEFAULT_VIEW_BYTES,
    FakeComfyUI,
    ScriptedResponse,
    _FakeComfyUIHandler,
    _FakeComfyUIServer,
    done_entry,
)

from canvas.media_editor import (  # noqa: E402
    INPUT_ROLE_SOURCE,
    OPERATION_REMOVE_BACKGROUND,
    OPERATION_SPECS,
    MediaEditJob,
    MediaInput,
)
from canvas.media_editor_local import LocalMediaEditor  # noqa: E402
from engines import comfyui_client as comfyui_client_module  # noqa: E402
from engines.comfyui_client import (  # noqa: E402
    MAX_OBJECT_INFO_BYTES,
    QUEUE_GONE_CONFIRM_POLLS,
    ComfyUIClient,
    ComfyUIClientError,
    ComfyUIHTTPError,
    ComfyUITaskGoneError,
)
from engines.comfyui_engine import ENGINE_BACKEND, ComfyUIGenerateEngine  # noqa: E402
from engines.workflow_library import WorkflowLibrary  # noqa: E402

# ── 线上常量（契约字面量；不从被测模块 import 路径常量）──────────────────

UPLOAD_IMAGE_PATH = "/upload/image"
OBJECT_INFO_PATH = "/object_info"
QUEUE_PATH = "/queue"
PROMPT_PATH = "/prompt"
API_OBJECT_INFO_PATH = "/api/object_info"

# ── 用例数据（不是产品契约）────────────────────────────────────────────

#: 说明书最小形状：对象里有一个节点类就够证明"解成对象并完整交出"。
OBJECT_INFO_SMALL_BODY: dict[str, Any] = {
    "KSampler": {
        "input": {"required": {"seed": ["INT", {"default": 0}]}},
        "output": [],
        "output_node": False,
    }
}

#: 假的 `/queue` 形状（真服务形如 `{queue_running, queue_pending}`）。P-456 起客户端
#: 只读判活会消费它：空表＝任务不在（判丢失）；正常链仍不该打它。
QUEUE_SHAPE_BODY: dict[str, Any] = {
    "queue_running": [],
    "queue_pending": [],
}

#: 上传回执的 `name` **故意与送出的名字不同**：注入必须听回执的
#: （`UploadedFile` docstring「服务端说存成什么就叫什么」）。
MEDIA_EDIT_RECEIPT_NAME = "remote-media-echo-0001.png"
REFERENCE_RECEIPT_NAME = "remote-ref-echo-0001.png"

MEDIA_EDIT_PROMPT_ID = "p-media-edit-upload-1"
REFERENCE_PROMPT_ID = "p-reference-upload-1"
QUEUE_PROMPT_ID = "p-queue-zero-calls-1"

MEDIA_EDIT_WORKFLOW_NODE = "9"
REFERENCE_WORKFLOW_NODE = "3"
REFERENCE_WORKFLOW_ID = "seam-ref-upload-probe"
REFERENCE_RELATIVE_PATH = "assets/cat.png"

MEDIA_EDIT_PRODUCED_NAME = "media-edit-produced.png"
SOURCE_BYTES = b"\x89PNG-seam-upload-source"
REFERENCE_BYTES = b"\x89PNG-seam-upload-reference"
RECEIPT_SUBFOLDER = ""
RECEIPT_INPUT_TYPE = "input"

#: 上传输入那一路的原始文件名**故意非 ASCII**：`_upload_filename` 不保留原件名，
#: 必须换成 ASCII 的 `media_edit_00.png`（坑②：非 ASCII 到云端会变乱码）。
NON_ASCII_SOURCE_NAME = "源图.png"
EXPECTED_MEDIA_EDIT_UPLOAD_NAME = "media_edit_00.png"

#: 参考素材的上传名由 `comfyui_input_name` 定：`hub-<uuid>-<safeBase><ext>`。
REFERENCE_UPLOAD_NAME_PREFIX = "hub-"
PNG_EXTENSION = ".png"

#: httpx 编出来的 multipart 线上片段（断言真字节，不解析后猜）。
MULTIPART_BOUNDARY_PREFIX = "multipart/form-data; boundary="
MULTIPART_IMAGE_PART = b'name="image"'
MULTIPART_OVERWRITE_PART = b'name="overwrite"'
MULTIPART_IMAGE_MIME = b"Content-Type: image/png"
MULTIPART_FILENAME_RE = re.compile(rb'filename="([^"]*)"')


# ══════════════════════════════════════════════════════════════════════
# 假服务扩展：在 fake_comfyui.FakeComfyUI 之上补三个端点（不改 `fake_comfyui.py`）
# ══════════════════════════════════════════════════════════════════════


@dataclass
class _CloseDelimitedResponse(ScriptedResponse):
    """**不带 `Content-Length`**、靠关连接定界的 200 JSON 回话。

    Why 需要它：`_object_info` 的第二道检查看的是 `len(response.content)`。假服务基类
    总会带 `Content-Length`，于是预检那道先响，**实读那道永远走不到**。这一种回话让
    客户端只能读到 EOF 才知道体有多长——正好把第二道检查单独咬住。
    """


class _ResidualMoreHandler(_FakeComfyUIHandler):
    """在基类四条路由之前，先认本文件补的三条端点。"""

    server: "_ResidualMoreServer"

    def _route(self, method: str, path: str) -> ScriptedResponse:
        fake = self.server.fake
        if method == "POST" and path == UPLOAD_IMAGE_PATH:
            return fake.next_upload()
        if method == "GET" and path == OBJECT_INFO_PATH:
            return fake.next_object_info()
        if method == "GET" and path == QUEUE_PATH:
            # 摆得出来：若有人调用，这里会回一个**可解析**的 queue 形状。
            return fake.next_queue()
        return super()._route(method, path)

    def _send(self, response: ScriptedResponse) -> None:
        if isinstance(response, _CloseDelimitedResponse):
            payload = response.encode()
            self.send_response(response.status)
            self.send_header("Content-Type", response.content_type)
            self.send_header("Connection", "close")
            self.close_connection = True
            self.end_headers()
            if payload:
                self.wfile.write(payload)
            self.wfile.flush()
            return
        super()._send(response)


class _ResidualMoreServer(_FakeComfyUIServer):
    """把 handler 换成上面的子类；其余（记录、断连、重复脚本）全沿基类。"""

    def __init__(self, address: tuple[str, int], fake: "ResidualMoreFakeComfyUI") -> None:
        super().__init__(address, fake)
        # 基类硬编码 `_FakeComfyUIHandler`，这里换成本文件的子类。
        self.RequestHandlerClass = _ResidualMoreHandler


class ResidualMoreFakeComfyUI(FakeComfyUI):
    """补了 `/upload/image`、`/object_info`、`/queue` 的假 ComfyUI。

    为什么用子类而不是改 `fake_comfyui.py`：现有件已被 #11 的 16＋22 条用例与
    故障注入族引用，动它会把无关用例的判据一起改掉。
    """

    def __init__(self) -> None:
        super().__init__()
        self.upload_responses: list[ScriptedResponse] = []
        self.object_info_responses: list[ScriptedResponse] = []
        self.queue_responses: list[ScriptedResponse] = []
        self._server: _ResidualMoreServer | None = None

    # ── 生命周期 ────────────────────────────────────────────────────────

    def start(self) -> "ResidualMoreFakeComfyUI":
        self._server = _ResidualMoreServer(("127.0.0.1", 0), self)
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="residual-more-fake-comfyui",
            daemon=True,
        )
        self._thread.start()
        return self

    # ── 脚本摆放 ────────────────────────────────────────────────────────

    def script_upload(self, *responses: ScriptedResponse | Any) -> None:
        self.upload_responses.extend(_as_response(item) for item in responses)

    def script_object_info(self, *responses: ScriptedResponse | Any) -> None:
        self.object_info_responses.extend(_as_response(item) for item in responses)

    def script_queue(self, *responses: ScriptedResponse | Any) -> None:
        self.queue_responses.extend(_as_response(item) for item in responses)

    # ── 脚本读取（队列空时的缺省行为逐端点定）──────────────────────────

    def next_upload(self) -> ScriptedResponse:
        # 上传没有"默认成功"这种便宜话：没摆脚本就是测试没准备，按脚本耗尽回 500。
        return self._next("POST /upload/image", self.upload_responses)

    def next_object_info(self) -> ScriptedResponse:
        # 没摆脚本就按脚本耗尽回 500——说明书拿不到必须响亮，不许默认回空表。
        return self._next("GET /object_info", self.object_info_responses)

    def next_queue(self) -> ScriptedResponse:
        return self._next("GET /queue", self.queue_responses)


def _as_response(item: ScriptedResponse | Any) -> ScriptedResponse:
    return item if isinstance(item, ScriptedResponse) else ScriptedResponse(json_body=item)


# ══════════════════════════════════════════════════════════════════════
# 夹具与小工具
# ══════════════════════════════════════════════════════════════════════


@pytest.fixture
def fake_comfyui() -> Iterator[ResidualMoreFakeComfyUI]:
    """补过三个端点的假 ComfyUI（真 TCP，127.0.0.1 随机端口）。"""
    fake = ResidualMoreFakeComfyUI()
    fake.start()
    try:
        yield fake
    finally:
        fake.close()


@pytest.fixture
async def client(fake_comfyui: ResidualMoreFakeComfyUI) -> Any:
    """**真** `ComfyUIClient` 打假服务（自建 httpx 连接；收尾由夹具关闭）。"""
    comfy = ComfyUIClient(
        base_url=fake_comfyui.base_url,
        poll_interval_seconds=0.01,
        poll_timeout_seconds=5.0,
    )
    try:
        yield comfy
    finally:
        await comfy.aclose()


def _write_workflow(
    root: Path,
    workflow_id: str,
    *,
    workflow: dict[str, Any],
    manifest: dict[str, Any],
) -> None:
    """摆一条真提交格式工作流 ＋ 真货单（形状照 `workflow_library` 的契约）。"""
    root.mkdir(parents=True, exist_ok=True)
    (root / f"{workflow_id}.json").write_text(
        json.dumps(workflow, ensure_ascii=False), encoding="utf-8"
    )
    (root / f"{workflow_id}.manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )


def _multipart_filename(body: bytes) -> str:
    """取 multipart 里的 `filename="..."`（断言线上真字节，不解析后猜）。"""
    match = MULTIPART_FILENAME_RE.search(body)
    assert match is not None, f"multipart 里没有 filename：{body[:200]!r}"
    return match.group(1).decode("utf-8", "replace")


def _request_index_by_identity(requests: list[Any], target: Any) -> int:
    """按对象身份取下标（`RecordedRequest` 是 dataclass，`list.index` 会按值撞车）。"""
    for index, item in enumerate(requests):
        if item is target:
            return index
    raise AssertionError(f"请求不在记录里：{target!r}")


def _reading(tag: str, **fields: Any) -> None:
    """打印一行明细（回传里要每格的请求/回体/错误）。"""
    rendered = " ".join(f"{key}={value}" for key, value in fields.items())
    print(f"[{tag}] {rendered}")


# ══════════════════════════════════════════════════════════════════════
# A. `/object_info`：16MB 上限（两道）＋ 非法 JSON ＋ 正常小回体
# ══════════════════════════════════════════════════════════════════════


async def test_object_info_小回体_解析成功且裸路径恰一次(
    client: ComfyUIClient, fake_comfyui: ResidualMoreFakeComfyUI
) -> None:
    """正常小回体：解成对象后完整交出；打的是裸 `/object_info`，恰一次。"""
    # 先证 0：这一格开始前假服务没收到过 `/object_info`。
    assert fake_comfyui.requests_for("GET", OBJECT_INFO_PATH) == []

    fake_comfyui.script_object_info(ScriptedResponse(json_body=OBJECT_INFO_SMALL_BODY))

    resolved = await client.object_info()

    calls = fake_comfyui.requests_for("GET", OBJECT_INFO_PATH)
    assert resolved == OBJECT_INFO_SMALL_BODY
    assert len(calls) == 1
    assert fake_comfyui.requests_for("GET", API_OBJECT_INFO_PATH) == []
    _reading(
        "OBJECT-INFO-SMALL",
        requests=len(calls),
        path=OBJECT_INFO_PATH,
        nodes=len(resolved),
    )


async def test_object_info_回体非法JSON_响亮失败(
    client: ComfyUIClient, fake_comfyui: ResidualMoreFakeComfyUI
) -> None:
    """2xx 但不是 JSON（连错端口回 HTML）⇒ `ComfyUIClientError`，不硬解析半截。"""
    assert fake_comfyui.requests_for("GET", OBJECT_INFO_PATH) == []

    fake_comfyui.script_object_info(
        ScriptedResponse(
            status=200,
            body=b"<html>not a comfyui</html>",
            content_type="text/html",
        )
    )

    with pytest.raises(ComfyUIClientError) as excinfo:
        await client.object_info()

    message = str(excinfo.value)
    assert "不是 JSON 对象" in message
    calls = fake_comfyui.requests_for("GET", OBJECT_INFO_PATH)
    assert len(calls) == 1
    _reading(
        "OBJECT-INFO-BAD-JSON",
        requests=len(calls),
        error_type=type(excinfo.value).__name__,
        error=message[:80],
    )


async def test_object_info_超过16MB_content_length预检_响亮失败不截断(
    client: ComfyUIClient, fake_comfyui: ResidualMoreFakeComfyUI
) -> None:
    """回体 > 16MB（带 `Content-Length`）⇒ 预检那道**抛错**，不截断后硬解析。

    钉的真行为（源码 `comfyui_client._object_info`）：两道上限检查都 `raise
    ComfyUIClientError`；**没有**"截到 16MB 再 parse"这种路径。
    """
    assert fake_comfyui.requests_for("GET", OBJECT_INFO_PATH) == []

    oversized = b"x" * (MAX_OBJECT_INFO_BYTES + 1)
    fake_comfyui.script_object_info(ScriptedResponse(body=oversized))

    with pytest.raises(ComfyUIClientError) as excinfo:
        await client.object_info()

    message = str(excinfo.value)
    # 错误取自**预检**那道（消息里带 content-length）：说明没有先截断/解析。
    assert "超过" in message
    assert "content-length" in message
    assert str(MAX_OBJECT_INFO_BYTES) in message
    assert not isinstance(excinfo.value, ComfyUIHTTPError), "这不是 HTTP 状态错"
    calls = fake_comfyui.requests_for("GET", OBJECT_INFO_PATH)
    assert len(calls) == 1
    _reading(
        "OBJECT-INFO-OVERSIZE-CONTENT-LENGTH",
        requests=len(calls),
        response_bytes=len(oversized),
        limit=MAX_OBJECT_INFO_BYTES,
        error_type=type(excinfo.value).__name__,
        error=message[:120],
    )


async def test_object_info_声明缺失但实读超限_第二道检查同样响亮失败(
    client: ComfyUIClient, fake_comfyui: ResidualMoreFakeComfyUI
) -> None:
    """服务端不带 `Content-Length`（关连接定界）但实读 > 16MB ⇒ 第二道检查抛错。

    这一格专咬「实读字节数二次检查」——预检拿不到声明时不许放行。
    """
    assert fake_comfyui.requests_for("GET", OBJECT_INFO_PATH) == []

    oversized = b"x" * (MAX_OBJECT_INFO_BYTES + 1)
    fake_comfyui.script_object_info(_CloseDelimitedResponse(body=oversized))

    with pytest.raises(ComfyUIClientError) as excinfo:
        await client.object_info()

    message = str(excinfo.value)
    assert "超过" in message
    # 预检那道读的是 "content-length"；这一道读的是 "实读"——两条判词别混。
    assert "实读" in message
    assert str(MAX_OBJECT_INFO_BYTES) in message
    calls = fake_comfyui.requests_for("GET", OBJECT_INFO_PATH)
    assert len(calls) == 1
    _reading(
        "OBJECT-INFO-OVERSIZE-ACTUAL-READ",
        requests=len(calls),
        response_bytes=len(oversized),
        limit=MAX_OBJECT_INFO_BYTES,
        error_type=type(excinfo.value).__name__,
        error=message[:120],
    )


# ══════════════════════════════════════════════════════════════════════
# B. `GET /queue`：只读判活口 `queue_contains`（不是队列管理）
# ══════════════════════════════════════════════════════════════════════


async def test_queue_已实现_只读判活且正常链零请求(
    client: ComfyUIClient,
    fake_comfyui: ResidualMoreFakeComfyUI,
    tmp_path: Path,
) -> None:
    """钉 P-456 之后的 `GET /queue` 真身：**只读判活**，不是队列管理。

    两格分开钉（别把"正常链零请求"和"判活会打"读成矛盾）：

    1. **正常链零请求**：`object_info` / 上传 / 提交 / `poll`（history 直接 DONE）——
       `poll` **不**查队列；只有 `wait` 在"history 查不到"时才查（见第 3 格）。
    2. **判活有界**：history 恒空 ＋ queue 恒空 ⇒ `ComfyUITaskGoneError`，且只在
       `QUEUE_PROBE_AFTER_MISSING_POLLS` 之后开始探、`QUEUE_GONE_CONFIRM_POLLS`
       次确认后收手——不是问到 6 小时（P-456 的现场：39 分钟 412 次）。

    `queue` / `get_queue` 这两个"队列管理"旧名仍不存在——判活口叫 `queue_contains`。
    """
    fake_comfyui.script_queue(ScriptedResponse(json_body=QUEUE_SHAPE_BODY))

    # ① 方法面：只读判活口存在；排程/取消的旧名不存在。
    assert hasattr(ComfyUIClient, "queue_contains")
    assert comfyui_client_module.ENDPOINT_QUEUE == QUEUE_PATH
    assert not hasattr(ComfyUIClient, "queue")
    assert not hasattr(ComfyUIClient, "get_queue")

    # ② 正常链跑一遍（每格先证 0 后断）。
    upload = tmp_path / "probe.png"
    upload.write_bytes(SOURCE_BYTES)
    assert fake_comfyui.requests_for("POST", UPLOAD_IMAGE_PATH) == []
    assert fake_comfyui.requests_for("POST", PROMPT_PATH) == []
    assert fake_comfyui.requests_for("GET", OBJECT_INFO_PATH) == []
    assert fake_comfyui.requests_for("GET", QUEUE_PATH) == []

    fake_comfyui.script_object_info(ScriptedResponse(json_body=OBJECT_INFO_SMALL_BODY))
    fake_comfyui.script_upload(
        ScriptedResponse(
            json_body={
                "name": MEDIA_EDIT_RECEIPT_NAME,
                "subfolder": RECEIPT_SUBFOLDER,
                "type": RECEIPT_INPUT_TYPE,
            }
        )
    )
    fake_comfyui.script_prompt(ScriptedResponse(json_body={"prompt_id": QUEUE_PROMPT_ID}))
    fake_comfyui.script_history(QUEUE_PROMPT_ID, done_entry(QUEUE_PROMPT_ID, {}))

    await client.object_info()
    await client.upload_image(upload)
    submitted = await client.submit({"1": {"class_type": "SeamProbe", "inputs": {}}})
    polled = await client.poll(QUEUE_PROMPT_ID)

    assert submitted.ok is True and submitted.prompt_id == QUEUE_PROMPT_ID
    assert polled.state.value == "done"
    assert len(fake_comfyui.requests_for("GET", OBJECT_INFO_PATH)) == 1
    assert len(fake_comfyui.requests_for("POST", UPLOAD_IMAGE_PATH)) == 1
    assert len(fake_comfyui.requests_for("POST", PROMPT_PATH)) == 1
    # ★ 零请求：正常链（含直接拿 DONE 的 poll）一次都没打 `/queue`。
    assert fake_comfyui.requests_for("GET", QUEUE_PATH) == []

    # ③ 判活：另一个 prompt——history 恒空 ＋ queue 恒空 ⇒ 收手。
    gone_prompt_id = "p-queue-gone-1"
    fake_comfyui.script_history(gone_prompt_id, ScriptedResponse(json_body={}))
    with pytest.raises(ComfyUITaskGoneError):
        await client.wait(gone_prompt_id)

    queue_calls = fake_comfyui.requests_for("GET", QUEUE_PATH)
    # ★ 有界：连续 2 次"队列里也没有"就收手（默认 5s 间隔下≈10s）。
    assert len(queue_calls) == QUEUE_GONE_CONFIRM_POLLS
    _reading(
        "QUEUE-READONLY-LIVENESS",
        queue_requests=len(queue_calls),
        object_info=1,
        upload=1,
        prompt=1,
        history=len(fake_comfyui.requests_for("GET", "/history")),
        has_queue_method=hasattr(ComfyUIClient, "queue_contains"),
    )


# ══════════════════════════════════════════════════════════════════════
# C. 两个 `upload_image` 调用点：实打（真 TCP 记录 multipart）
# ══════════════════════════════════════════════════════════════════════


async def test_本地轨_上传输入_真multipart_回执名注入prompt(
    client: ComfyUIClient,
    fake_comfyui: ResidualMoreFakeComfyUI,
    tmp_path: Path,
) -> None:
    """`media_editor_local._upload_inputs` 实打：真上传一次，回执 `name` 进 `/prompt`。

    驱动的是**真** `LocalMediaEditor.run`（真工作流库、真货单、真注入、真客户端），
    只把 ComfyUI 那一头换成假服务。原始文件名故意非 ASCII：上传名必须是
    `media_edit_00.png`（ASCII）。
    """
    workflow_id = OPERATION_SPECS[OPERATION_REMOVE_BACKGROUND].local_workflow
    _write_workflow(
        tmp_path / "workflows",
        workflow_id,
        workflow={
            MEDIA_EDIT_WORKFLOW_NODE: {
                "class_type": "LoadImage",
                "inputs": {"image": "placeholder.png", "steps": 20},
            }
        },
        manifest={
            "title": workflow_id,
            "media_type": "image",
            "params": {
                "source": {"node": MEDIA_EDIT_WORKFLOW_NODE, "input": "image"},
                "prompt": {"node": MEDIA_EDIT_WORKFLOW_NODE, "input": "steps"},
            },
        },
    )
    source = tmp_path / NON_ASCII_SOURCE_NAME
    source.write_bytes(SOURCE_BYTES)
    output_path = tmp_path / "out" / "result.png"

    fake_comfyui.script_upload(
        ScriptedResponse(
            json_body={
                "name": MEDIA_EDIT_RECEIPT_NAME,
                "subfolder": RECEIPT_SUBFOLDER,
                "type": RECEIPT_INPUT_TYPE,
            }
        )
    )
    fake_comfyui.script_prompt(
        ScriptedResponse(json_body={"prompt_id": MEDIA_EDIT_PROMPT_ID})
    )
    fake_comfyui.script_history(
        MEDIA_EDIT_PROMPT_ID,
        done_entry(
            MEDIA_EDIT_PROMPT_ID,
            {
                MEDIA_EDIT_WORKFLOW_NODE: {
                    "images": [
                        {
                            "filename": MEDIA_EDIT_PRODUCED_NAME,
                            "subfolder": "",
                            "type": "output",
                        }
                    ]
                }
            },
        ),
    )

    # 先证 0：上传与提交都还没发生。
    assert fake_comfyui.requests_for("POST", UPLOAD_IMAGE_PATH) == []
    assert fake_comfyui.requests_for("POST", PROMPT_PATH) == []

    editor = LocalMediaEditor(
        library=WorkflowLibrary(tmp_path / "workflows"),
        client=client,
    )
    job = MediaEditJob(
        operation=OPERATION_REMOVE_BACKGROUND,
        inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path=str(source)),),
        output_path=str(output_path),
    )

    result = await editor.run(job)

    # 上传恰一次、提交恰一次；产物真落盘（取货那一跳也真走了）。
    uploads = fake_comfyui.requests_for("POST", UPLOAD_IMAGE_PATH)
    prompts = fake_comfyui.requests_for("POST", PROMPT_PATH)
    assert len(uploads) == 1
    assert len(prompts) == 1
    assert result.outputs == (str(output_path),)
    assert output_path.read_bytes() == DEFAULT_VIEW_BYTES

    # multipart：字段名 `image`、ASCII 文件名、MIME 必带、`overwrite=true`。
    upload_body = uploads[0].body
    upload_name = _multipart_filename(upload_body)
    assert upload_name == EXPECTED_MEDIA_EDIT_UPLOAD_NAME
    assert upload_name.isascii()
    assert MULTIPART_IMAGE_PART in upload_body
    assert MULTIPART_IMAGE_MIME in upload_body
    assert MULTIPART_OVERWRITE_PART in upload_body
    assert MULTIPART_BOUNDARY_PREFIX in uploads[0].headers.get("content-type", "")

    # 回执名被注入后续 `/prompt` 体（不是送出的 `media_edit_00.png`）。
    prompt_body = prompts[0].json_body
    assert isinstance(prompt_body, dict), prompts[0].body[:200]
    injected = prompt_body["prompt"][MEDIA_EDIT_WORKFLOW_NODE]["inputs"]["image"]
    assert injected == MEDIA_EDIT_RECEIPT_NAME
    assert injected != upload_name
    # 上传先于提交（`_upload_inputs` 在 `_generate` 之前）。
    snapshot = list(fake_comfyui.requests)
    assert _request_index_by_identity(snapshot, uploads[0]) < _request_index_by_identity(
        snapshot, prompts[0]
    )
    _reading(
        "MEDIA-EDIT-UPLOAD-CALLSITE",
        upload_requests=len(uploads),
        prompt_requests=len(prompts),
        sent_name=upload_name,
        receipt_name=injected,
        mime="image/png",
        output_bytes=len(output_path.read_bytes()),
    )


async def test_引擎参考图_上传参考图_回执名注入prompt(
    client: ComfyUIClient,
    fake_comfyui: ResidualMoreFakeComfyUI,
    tmp_path: Path,
) -> None:
    """`comfyui_engine._reference_params` 实打：参考图上传一次，回执 `name` 进 `/prompt`。

    驱动的是真 `ComfyUIGenerateEngine.submit_workflow`（真工作流库、真注入、真客户端）；
    它只做步 1-3.5（上传参考素材 → 注入 → 发活），不等长尾，所以本用例无需摆 history/view。
    """
    workspace = tmp_path / "ws"
    reference = workspace / REFERENCE_RELATIVE_PATH
    reference.parent.mkdir(parents=True)
    reference.write_bytes(REFERENCE_BYTES)

    _write_workflow(
        tmp_path / "workflows",
        REFERENCE_WORKFLOW_ID,
        workflow={
            REFERENCE_WORKFLOW_NODE: {
                "class_type": "LoadImage",
                "inputs": {"image": "none.png"},
            }
        },
        manifest={
            "title": REFERENCE_WORKFLOW_ID,
            "media_type": "image",
            "params": {"image_paths": {"node": REFERENCE_WORKFLOW_NODE, "input": "image"}},
        },
    )
    fake_comfyui.script_upload(
        ScriptedResponse(
            json_body={
                "name": REFERENCE_RECEIPT_NAME,
                "subfolder": RECEIPT_SUBFOLDER,
                "type": RECEIPT_INPUT_TYPE,
            }
        )
    )
    fake_comfyui.script_prompt(
        ScriptedResponse(json_body={"prompt_id": REFERENCE_PROMPT_ID})
    )

    # 先证 0：上传与提交都还没发生。
    assert fake_comfyui.requests_for("POST", UPLOAD_IMAGE_PATH) == []
    assert fake_comfyui.requests_for("POST", PROMPT_PATH) == []

    engine = ComfyUIGenerateEngine(
        library=WorkflowLibrary(tmp_path / "workflows"),
        client=client,
        output_root=workspace,
    )

    submission, failure = await engine.submit_workflow(
        {
            "backend": ENGINE_BACKEND,
            "model_id": REFERENCE_WORKFLOW_ID,
            "image_paths": [REFERENCE_RELATIVE_PATH],
        },
        media_type="image",
    )

    assert failure is None, failure
    assert submission is not None
    assert submission.task_id == REFERENCE_PROMPT_ID

    uploads = fake_comfyui.requests_for("POST", UPLOAD_IMAGE_PATH)
    prompts = fake_comfyui.requests_for("POST", PROMPT_PATH)
    assert len(uploads) == 1
    assert len(prompts) == 1

    upload_body = uploads[0].body
    upload_name = _multipart_filename(upload_body)
    # 定名由 `comfyui_input_name` 给：`hub-<uuid>-cat.png`（ASCII、带扩展名）。
    assert upload_name.startswith(REFERENCE_UPLOAD_NAME_PREFIX)
    assert upload_name.endswith(PNG_EXTENSION)
    assert upload_name.isascii()
    assert MULTIPART_IMAGE_PART in upload_body
    assert MULTIPART_IMAGE_MIME in upload_body
    assert MULTIPART_OVERWRITE_PART in upload_body

    prompt_body = prompts[0].json_body
    assert isinstance(prompt_body, dict), prompts[0].body[:200]
    injected = prompt_body["prompt"][REFERENCE_WORKFLOW_NODE]["inputs"]["image"]
    # 注入听回执的 `name`（`UploadedFile` docstring），不自己拼远端名。
    assert injected == REFERENCE_RECEIPT_NAME
    assert injected != upload_name
    assert _request_index_by_identity(
        list(fake_comfyui.requests), uploads[0]
    ) < _request_index_by_identity(list(fake_comfyui.requests), prompts[0])
    _reading(
        "REFERENCE-UPLOAD-CALLSITE",
        upload_requests=len(uploads),
        prompt_requests=len(prompts),
        sent_name=upload_name,
        receipt_name=injected,
        mime="image/png",
        task_id=submission.task_id,
    )
