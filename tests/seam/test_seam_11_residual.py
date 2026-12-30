r"""接缝网 #11 **残留补测**：网关 ↔ ComfyUI 协议的未覆盖格子。

## 这条文件补什么

`test_seam_11_comfyui_protocol.py` 已钉 16 条（提交体 / `/history` 三态 / `/view` /
上游 4xx-5xx / 断连 / 单次 history 500）。本文件只补**那 16 条没覆盖的格子**，
不重复它们：

| 组 | 补的格子 | 接线判据（先回源查过） |
|---|---|---|
| A | `/upload/image`、`/interrupt`、`/object_info` 的**线上形状** | 三个端点都**真有调用方**（见下） |
| B | 三条端点经**真 `create_app` 路由**的端到端 | 上传口 / 取消口 / 说明书口 |
| C | 201 之后的**长尾组合**：`/history` FAILED、`/history` 状态词不认、`/view` 500 | 已有故障件只覆盖 history 持续 500 与 view 断连 |
| D | `/prompt` **4xx 与 5xx 对照**、非 JSON 错误体、只认 `/api/prompt` 的服务端差异 | 钉**当前真实行为**，不替产品改期望 |

## 三个端点在源码里的接线（回源结论）

- `POST /upload/image`：`engines/comfyui_client.py` 的 `ComfyUIClient.upload_image`
  有两个真实调用方——`server/routers/comfyui_inputs.py` 的 `import_comfyui_input`
  （本侧新增的远端那一跳）与 `engines/comfyui_engine.py` 的 `_reference_params`
  （发活前传参考素材）。**不是未接线**。
- `POST /interrupt`：`server/routers/generation_queue.py` 的
  `cancel_canvas_generation_route` 逐 taskId 调 `client.interrupt(task_id)`。
- `GET /object_info`：`engines/object_info_store.py` 的 `ObjectInfoStore.refresh`
  调 `client.object_info()`；路由 `workflow_draft_params.py` 的
  `draft_parameters_route` 首请求现拉（`POST /api/comfyui/workflows/draft-parameters`）。

## 替身边界（没有改 `fake_comfyui.py`）

`fake_comfyui.FakeComfyUI` 只认 `/system_stats`、`/prompt`、`/history/<id>`、`/view`。
本文件用**子类**在**运行时**补三个端点（`/upload/image`、`/interrupt`、
`/object_info`）与一个模拟开关（`bare_prompt_to_404`）——`fake_comfyui.py` 一个字节
没动；网关侧仍由 `create_app` 装配，`ComfyUIClient()` 靠 env `COMFYUI_BASE_URL`
指向假服务。零真卡、零云端、零固定端口。

## 不替产品改期望

- `/prompt` 的 4xx 与 5xx 自 P-95 起**分档**：4xx ⇒ `502 SUBMIT_FAILED`／retryable=true；
  5xx/408 ⇒ `502 SUBMIT_STATUS_UNKNOWN`／retryable=false。本文件按新契约钉死。
- `/api/prompt` 那一格是**模拟**（假服务只认前缀路径），**不是**对真实 ComfyUI 的
  行为观察；客户端 `API_PREFIX` 的等价性在源码里本来就标着"未核"。
- 真实服务端的 500 语义（收下后炸、还是没收）假服务模拟不了，登记在本文件的
  "未覆盖"栏，不编造。
"""

from __future__ import annotations

import asyncio
import logging
import sys
import threading
from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

# 测试件同目录：显式插一次 sys.path（换 importmode 也不会"测不到"，本仓有前科）。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fake_comfyui import (  # noqa: E402
    FakeComfyUI,
    ScriptedResponse,
    _FakeComfyUIHandler,
    _FakeComfyUIServer,
    done_entry,
    failed_entry,
)
from fault_harness import (  # noqa: E402
    active_records,
    output_files,
    wait_until,
    write_workflow,
)

from engines.comfyui_client import (  # noqa: E402
    UNKNOWN_FAILURE_TEXT,
    ComfyUIClient,
    ComfyUIClientError,
    ComfyUIFilenameError,
    ComfyUIHTTPError,
    UploadedFile,
)
from engines.comfyui_engine import ENGINE_BACKEND  # noqa: E402
from engines.generation_ledger import GenerationLedger  # noqa: E402
from server.app import create_app  # noqa: E402

# ── 线上常量（契约字面量；不从被测模块 import 路径常量）──────────────────

PROMPT_PATH = "/prompt"
API_PROMPT_PATH = "/api/prompt"
UPLOAD_IMAGE_PATH = "/upload/image"
INTERRUPT_PATH = "/interrupt"
OBJECT_INFO_PATH = "/object_info"

SUBMIT_URL = "/api/generate/image/submit"
TASK_QUERY_URL = "/api/generate/tasks/{task_id}/query"
CANCEL_URL = "/api/generation/cancel"
UPLOAD_IMPORT_URL = "/api/comfyui/inputs/import"
DRAFT_PARAMETERS_URL = "/api/comfyui/workflows/draft-parameters"

WORKFLOW_ID = "seam-residual-probe"
PROMPT_TEXT = "残留补测探针：一只猫"
VIEW_FILENAME = "residual.png"

SUBMIT_FAILED_CODE = "SUBMIT_FAILED"
SUBMIT_STATUS_UNKNOWN_CODE = "SUBMIT_STATUS_UNKNOWN"
COMFYUI_UPLOAD_FAILED_CODE = "COMFYUI_UPLOAD_FAILED"
OBJECT_INFO_UNAVAILABLE_CODE = "OBJECT_INFO_UNAVAILABLE"
TASK_NOT_FOUND_ERROR_CODE = "TASK_NOT_FOUND"

# ── 协议面常量（断言用；避免散落的魔法数字/字符串）──────────────────────

HTTP_OK = 200
HTTP_CREATED = 201
HTTP_BAD_REQUEST = 400
HTTP_NOT_FOUND = 404
HTTP_REQUEST_TIMEOUT = 408
HTTP_INTERNAL_SERVER_ERROR = 500
HTTP_BAD_GATEWAY = 502
HTTP_SERVICE_UNAVAILABLE = 503

#: `/prompt` 4xx/5xx 对照用的上游状态码（4xx 与 5xx 各取几格）。
PROMPT_COMPARISON_STATUSES = (400, 404, 422, 500, 503)

#: 等待长尾收口 / 日志留痕的观察窗（秒）——测试侧窗口，不是产品契约。
LONGTAIL_SETTLE_TIMEOUT_SECONDS = 10.0
LOG_EVIDENCE_TIMEOUT_SECONDS = 5.0

#: httpx 编出来的 multipart 线上片段（断言真字节，不解析后猜）。
MULTIPART_BOUNDARY_PREFIX = "multipart/form-data; boundary="
MULTIPART_IMAGE_PART = b'name="image"'
MULTIPART_OVERWRITE_PART = b'name="overwrite"'
MULTIPART_OVERWRITE_TRUE = b"\r\n\r\ntrue"
MULTIPART_IMAGE_MIME = b"Content-Type: image/png"
MULTIPART_FALLBACK_MIME = b"Content-Type: application/octet-stream"

#: 账本的两格判词（照 `generation_ledger` 的线上值断言）。
RECOVERY_PHASE_CLOUD_PENDING = "cloud_pending"
DISPOSITION_CLOUD_TRANSIENT = "cloud_transient"
ERROR_CODE_DOWNLOAD_FAILED = "download-failed"

#: 说明书的最小形状：工作流里那个 `SeamProbe` 节点类要在表里，否则草稿清单会带降级标。
OBJECT_INFO_BODY: dict[str, Any] = {
    "SeamProbe": {
        "input": {"required": {"prompt": ["STRING", {"default": ""}]}},
        "output": [],
        "output_node": False,
    }
}

#: 上传用例的原始字节（断言只比内容，不比格式）。
UPLOAD_BYTES = b"\x89PNG-residual-upload-bytes"


# ══════════════════════════════════════════════════════════════════════
# 假服务扩展：在 fake_comfyui.FakeComfyUI 之上补三个端点（不动 `fake_comfyui.py`）
# ══════════════════════════════════════════════════════════════════════


class _ResidualComfyUIHandler(_FakeComfyUIHandler):
    """在基类那四条路由之前，先认本文件补的三条 ＋ 一个模拟开关。"""

    server: "_ResidualComfyUIServer"

    def _route(self, method: str, path: str) -> ScriptedResponse:
        fake = self.server.fake
        if method == "POST" and path == UPLOAD_IMAGE_PATH:
            return fake.next_upload()
        if method == "POST" and path == INTERRUPT_PATH:
            return fake.next_interrupt()
        if method == "GET" and path == OBJECT_INFO_PATH:
            return fake.next_object_info()
        if method == "POST" and path == API_PROMPT_PATH:
            # 记录一发"前缀路径"请求：用来证明当前客户端**从不**打这里。
            return fake.next_api_prompt()
        if method == "POST" and path == PROMPT_PATH and fake.bare_prompt_to_404:
            return ScriptedResponse(
                status=HTTP_NOT_FOUND,
                json_body={
                    "error": {
                        "type": "not_found",
                        "message": "假服务只提供 /api/prompt（模拟真实服务端差异）",
                    }
                },
            )
        return super()._route(method, path)


class _ResidualComfyUIServer(_FakeComfyUIServer):
    """把 handler 换成上面的子类；其余（记录、断连、重复脚本）全沿基类。"""

    def __init__(self, address: tuple[str, int], fake: "ResidualFakeComfyUI") -> None:
        super().__init__(address, fake)
        # `ThreadingHTTPServer.__init__` 把 handler 类存进 RequestHandlerClass；
        # 基类硬编码的是 `_FakeComfyUIHandler`，这里换成本文件的子类。
        self.RequestHandlerClass = _ResidualComfyUIHandler


class ResidualFakeComfyUI(FakeComfyUI):
    """补了 `/upload/image`、`/interrupt`、`/object_info` 的假 ComfyUI。

    为什么用子类而不是改 `fake_comfyui.py`：本批是**残留补测**，现有件（16 条用例
    与假服务）已被其他接缝引用，动它们会把无关用例的判据一起改掉。
    """

    def __init__(self) -> None:
        super().__init__()
        self.upload_responses: list[ScriptedResponse] = []
        self.interrupt_responses: list[ScriptedResponse] = []
        self.object_info_responses: list[ScriptedResponse] = []
        self.api_prompt_responses: list[ScriptedResponse] = []
        #: `True` ＝ 模拟"真实服务端只认 `/api/prompt`"：裸 `/prompt` 回 404。
        self.bare_prompt_to_404 = False
        self._server: _ResidualComfyUIServer | None = None

    # ── 生命周期 ────────────────────────────────────────────────────────

    def start(self) -> "ResidualFakeComfyUI":
        self._server = _ResidualComfyUIServer(("127.0.0.1", 0), self)
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="residual-fake-comfyui",
            daemon=True,
        )
        self._thread.start()
        return self

    # ── 脚本摆放 ────────────────────────────────────────────────────────

    def script_upload(self, *responses: ScriptedResponse | Any) -> None:
        self.upload_responses.extend(_as_response(item) for item in responses)

    def script_interrupt(self, *responses: ScriptedResponse | Any) -> None:
        self.interrupt_responses.extend(_as_response(item) for item in responses)

    def script_object_info(self, *responses: ScriptedResponse | Any) -> None:
        self.object_info_responses.extend(_as_response(item) for item in responses)

    def script_api_prompt(self, *responses: ScriptedResponse | Any) -> None:
        self.api_prompt_responses.extend(_as_response(item) for item in responses)

    # ── 脚本读取（队列空时的缺省行为逐端点定）──────────────────────────

    def next_upload(self) -> ScriptedResponse:
        # 上传没有"默认成功"这种便宜话：没摆脚本就是测试没准备，按脚本耗尽回 500。
        return self._next("POST /upload/image", self.upload_responses)

    def next_interrupt(self) -> ScriptedResponse:
        # ComfyUI 的 interrupt 成功时没有业务回体，空对象是线上正常形状。
        if not self.interrupt_responses:
            return ScriptedResponse(json_body={})
        return self._next("POST /interrupt", self.interrupt_responses)

    def next_object_info(self) -> ScriptedResponse:
        if not self.object_info_responses:
            return ScriptedResponse(json_body=OBJECT_INFO_BODY)
        return self._next("GET /object_info", self.object_info_responses)

    def next_api_prompt(self) -> ScriptedResponse:
        return self._next("POST /api/prompt", self.api_prompt_responses)


def _as_response(item: ScriptedResponse | Any) -> ScriptedResponse:
    return item if isinstance(item, ScriptedResponse) else ScriptedResponse(json_body=item)


# ══════════════════════════════════════════════════════════════════════
# 夹具
# ══════════════════════════════════════════════════════════════════════


@pytest.fixture
def fake_comfyui() -> Iterator[ResidualFakeComfyUI]:
    """补过三个端点的假 ComfyUI（真 TCP，127.0.0.1 随机端口）。"""
    fake = ResidualFakeComfyUI()
    fake.start()
    try:
        yield fake
    finally:
        fake.close()


@pytest.fixture
async def client(fake_comfyui: ResidualFakeComfyUI) -> Any:
    """**真** `ComfyUIClient` 打假服务（自建 httpx 连接；收尾由本侧关）。"""
    comfy = ComfyUIClient(
        base_url=fake_comfyui.base_url,
        poll_interval_seconds=0.01,
        poll_timeout_seconds=5.0,
    )
    try:
        yield comfy
    finally:
        await comfy.aclose()


@pytest.fixture
def gateway(
    tmp_path: Path, fake_comfyui: ResidualFakeComfyUI, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, Path]]:
    """**真 `create_app`** 装配的网关，ComfyUI 地址指向假服务。

    env 与 `test_seam_11_comfyui_protocol.gateway` 同一组，另加两格本文件要用的：
    `COMFYUI_WORKSPACE_DIR`（说明书缓存落点）与 `STARDUST_PLUGIN_DATA_DIR`（agent 名单文件，
    指到 tmp 免得读到真机那份）。
    """
    library_dir = tmp_path / "workflows"
    write_workflow(library_dir, WORKFLOW_ID)
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    monkeypatch.setenv("COMFYUI_BASE_URL", fake_comfyui.base_url)
    monkeypatch.setenv("COMFYUI_WORKFLOW_DIR", str(library_dir))
    monkeypatch.setenv("COMFYUI_WORKSPACE_DIR", str(workspace))
    monkeypatch.setenv("STARDUST_DATA_DIR", str(tmp_path / "hub"))
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(tmp_path / "asset-center"))
    monkeypatch.setenv("STARDUST_PLUGIN_DATA_DIR", str(tmp_path / "plugin-data"))
    # 写者栅栏身份未配时不许继承外层值（缺省关闭；与既有接缝夹具同口径）。
    monkeypatch.delenv("STARDUST_WORKSPACE_INSTANCE_ID", raising=False)
    monkeypatch.delenv("STARDUST_WORKSPACE_GENERATION", raising=False)

    app = create_app(workspace / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client, workspace


def _submit_body() -> dict[str, Any]:
    """生成图片提交口的最小合法 DTO（`IMAGE_FIELD_CHECKS`）。"""
    return {
        "backend": "comfyui",
        "model_id": WORKFLOW_ID,
        "prompt": PROMPT_TEXT,
        "filename": "seam-residual",
    }


def _ledger_record(workspace: Path, task_id: str) -> dict[str, Any] | None:
    for record in active_records(workspace):
        if record.get("taskId") == task_id:
            return record
    return None


def _seed_ledger(workspace: Path, *, node_id: str, task_id: str) -> None:
    """用**真账本写入方**摆一条在途记录（取消路由要的就是它）。

    Why 不手写 JSON：记录形状、信封版本、读侧判据全在 `GenerationLedger.begin` 里，
    手写一份等于在测试里复制一份会漂的形状。
    """

    async def _begin() -> None:
        ledger = GenerationLedger(workspace_dir=workspace)
        await ledger.begin(
            media_type="image",
            backend=ENGINE_BACKEND,
            model_id=WORKFLOW_ID,
            task_id=task_id,
            request={
                "backend": ENGINE_BACKEND,
                "model_id": WORKFLOW_ID,
                "prompt": "账本种子",
                "replace_node_id": node_id,
            },
        )

    asyncio.run(_begin())


def _upload_form() -> dict[str, Any]:
    return {
        "files": {"file": ("probe.png", UPLOAD_BYTES, "image/png")},
        "data": {"media_kind": "image"},
    }


# ══════════════════════════════════════════════════════════════════════
# A. 客户端 ↔ 假服务：三个端点的线上形状
# ══════════════════════════════════════════════════════════════════════


async def test_上传_image_真multipart形状与回执三格(
    client: ComfyUIClient, fake_comfyui: ResidualFakeComfyUI, tmp_path: Path
) -> None:
    """`/upload/image`：multipart 字段名 `image`、MIME 必带、`overwrite=true`。

    回执走 `{name, subfolder, type}`（**不是** `filename`），服务端说存成什么就叫什么。
    """
    upload = tmp_path / "probe.png"
    upload.write_bytes(UPLOAD_BYTES)
    fake_comfyui.script_upload(
        ScriptedResponse(
            json_body={"name": "hub-abc-probe.png", "subfolder": "", "type": "input"}
        )
    )

    receipt = await client.upload_image(upload)

    assert receipt == UploadedFile(name="hub-abc-probe.png", subfolder="", type="input")
    posted = fake_comfyui.requests_for("POST", UPLOAD_IMAGE_PATH)
    assert len(posted) == 1

    # 路径是裸的那一条（前缀常量 `API_PREFIX` 的口径）。
    assert fake_comfyui.requests_for("POST", "/api/upload/image") == []
    content_type = posted[0].headers.get("content-type", "")
    assert content_type.startswith(MULTIPART_BOUNDARY_PREFIX), content_type

    body = posted[0].body
    assert MULTIPART_IMAGE_PART in body
    assert b'filename="probe.png"' in body
    assert MULTIPART_IMAGE_MIME in body
    assert MULTIPART_OVERWRITE_PART in body
    assert MULTIPART_OVERWRITE_TRUE in body
    print(
        "[UPLOAD-IMAGE-WIRE-READING] "
        f"requests={len(posted)} path=/upload/image "
        "fields=image+overwrite mime=image/png receipt=name/subfolder/type"
    )


async def test_上传_image_上游400_抛带状态码的HTTPError(
    client: ComfyUIClient, fake_comfyui: ResidualFakeComfyUI, tmp_path: Path
) -> None:
    """上游 400 ⇒ `ComfyUIHTTPError`（带状态码与正文片段），不是静默返回空回执。"""
    upload = tmp_path / "probe.png"
    upload.write_bytes(UPLOAD_BYTES)
    fake_comfyui.script_upload(
        ScriptedResponse(
            status=HTTP_BAD_REQUEST,
            json_body={"error": {"type": "invalid_image", "message": "bad image（假服务）"}},
        )
    )

    with pytest.raises(ComfyUIHTTPError) as excinfo:
        await client.upload_image(upload)

    assert excinfo.value.status_code == HTTP_BAD_REQUEST
    assert "bad image（假服务）" in str(excinfo.value)


async def test_上传_image_非ASCII名_本地拒发(
    client: ComfyUIClient, fake_comfyui: ResidualFakeComfyUI, tmp_path: Path
) -> None:
    """坑②：非 ASCII 文件名**在发请求之前**就拒（云端会变乱码）。"""
    missing = tmp_path / "does-not-exist.png"

    with pytest.raises(ComfyUIFilenameError):
        await client.upload_image(missing, filename="黑金高级.png")

    # 拒在本地：一个请求都没发出去（也证明没去读那个不存在的文件）。
    assert fake_comfyui.requests_for("POST", UPLOAD_IMAGE_PATH) == []


async def test_上传_image_回执缺name_抛ClientError(
    client: ComfyUIClient, fake_comfyui: ResidualFakeComfyUI, tmp_path: Path
) -> None:
    """回执缺 `name` ⇒ 明确失败（没有名字等于没传上去），不编一个默认名。"""
    upload = tmp_path / "probe.png"
    upload.write_bytes(UPLOAD_BYTES)
    fake_comfyui.script_upload(ScriptedResponse(json_body={"subfolder": "", "type": "input"}))

    with pytest.raises(ComfyUIClientError) as excinfo:
        await client.upload_image(upload)

    assert "name" in str(excinfo.value)
    assert "回执" in str(excinfo.value)


async def test_上传_image_认不出MIME_兜底octet_stream(
    client: ComfyUIClient,
    fake_comfyui: ResidualFakeComfyUI,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """坑①：猜不出 MIME 时也必须**带一个** `content_type`（兜底 octet-stream）并留痕。"""
    upload = tmp_path / "probe.zzseamprobe"
    upload.write_bytes(UPLOAD_BYTES)
    fake_comfyui.script_upload(
        ScriptedResponse(json_body={"name": "probe.zzseamprobe", "subfolder": "", "type": "input"})
    )

    with caplog.at_level(logging.WARNING):
        await client.upload_image(upload)

    body = fake_comfyui.requests_for("POST", UPLOAD_IMAGE_PATH)[0].body
    assert MULTIPART_FALLBACK_MIME in body
    assert "认不出" in caplog.text


async def test_叫停_两种请求形状_有id带体无id不带体(
    client: ComfyUIClient, fake_comfyui: ResidualFakeComfyUI
) -> None:
    """`/interrupt` 两格：无 id ＝ **不带 body**；有 id ＝ `{"prompt_id": id}`。"""
    fake_comfyui.script_interrupt(
        ScriptedResponse(json_body={}), ScriptedResponse(json_body={})
    )

    await client.interrupt()
    await client.interrupt("p-interrupt")

    calls = fake_comfyui.requests_for("POST", INTERRUPT_PATH)
    assert len(calls) == 2
    # 无 id 那一发：空体（不是 `{"prompt_id": null}`）。
    assert calls[0].body == b""
    assert calls[0].json_body is None
    assert calls[1].json_body == {"prompt_id": "p-interrupt"}
    print(
        "[INTERRUPT-WIRE-READING] calls=2 "
        f"empty_body_bytes={len(calls[0].body)} with_id={calls[1].json_body}"
    )


async def test_叫停_上游500_抛HTTPError(
    client: ComfyUIClient, fake_comfyui: ResidualFakeComfyUI
) -> None:
    """`/interrupt` 非 2xx ⇒ 抛（调用方据此把票留在账本里）。"""
    fake_comfyui.script_interrupt(
        ScriptedResponse(
            status=HTTP_INTERNAL_SERVER_ERROR,
            json_body={"error": {"type": "server_error", "message": "interrupt exploded"}},
        )
    )

    with pytest.raises(ComfyUIHTTPError) as excinfo:
        await client.interrupt("p-interrupt-500")

    assert excinfo.value.status_code == HTTP_INTERNAL_SERVER_ERROR


async def test_object_info_裸路径回对象原样(
    client: ComfyUIClient, fake_comfyui: ResidualFakeComfyUI
) -> None:
    """`GET /object_info`（裸路径）把回执对象不做改写地交出；不回 `/api/object_info`。"""
    body = {"KSampler": {"input": {"required": {"seed": ["INT", {"default": 0}]}}}}
    fake_comfyui.script_object_info(ScriptedResponse(json_body=body))

    resolved = await client.object_info()

    assert resolved == body
    assert len(fake_comfyui.requests_for("GET", OBJECT_INFO_PATH)) == 1
    assert fake_comfyui.requests_for("GET", "/api/object_info") == []


async def test_object_info_上游500_抛HTTPError(
    client: ComfyUIClient, fake_comfyui: ResidualFakeComfyUI
) -> None:
    """`/object_info` 非 2xx ⇒ 抛（说明书拿不到不许拿空表顶上）。"""
    fake_comfyui.script_object_info(
        ScriptedResponse(
            status=HTTP_INTERNAL_SERVER_ERROR,
            json_body={"error": {"type": "server_error", "message": "object_info exploded"}},
        )
    )

    with pytest.raises(ComfyUIHTTPError) as excinfo:
        await client.object_info()

    assert excinfo.value.status_code == HTTP_INTERNAL_SERVER_ERROR


async def test_object_info_非JSON200_抛ClientError(
    client: ComfyUIClient, fake_comfyui: ResidualFakeComfyUI
) -> None:
    """2xx 但不是 JSON 对象（如连错端口回 HTML）⇒ 明确抛，不硬解析半截。"""
    fake_comfyui.script_object_info(
        ScriptedResponse(
            status=HTTP_OK,
            body=b"<html>not a comfyui</html>",
            content_type="text/html",
        )
    )

    with pytest.raises(ComfyUIClientError) as excinfo:
        await client.object_info()

    assert "不是 JSON 对象" in str(excinfo.value)


# ══════════════════════════════════════════════════════════════════════
# B. 真 `create_app` 路由：三个端点确实接上了线
# ══════════════════════════════════════════════════════════════════════


def test_网关_上传口_真打upload_image_回执与远端同源(
    gateway: tuple[TestClient, Path], fake_comfyui: ResidualFakeComfyUI
) -> None:
    """`POST /api/comfyui/inputs/import` 的**远端那一跳**真的打了 `/upload/image`。

    三件一起钉：①回执里的 `filename` 就是发给远端的名字；②multipart 里带 MIME 与
    `overwrite=true`；③工作区根那份文件也在盘上（双落）。
    """
    client, workspace = gateway
    fake_comfyui.script_upload(
        ScriptedResponse(
            json_body={"name": "stored-by-remote.png", "subfolder": "", "type": "input"}
        )
    )

    response = client.post(UPLOAD_IMPORT_URL, **_upload_form())

    assert response.status_code == HTTP_OK, response.text
    receipt = response.json()
    assert receipt["media_kind"] == "image"
    assert receipt["filename"].startswith("hub-")
    assert receipt["filename"].endswith(".png")

    posted = fake_comfyui.requests_for("POST", UPLOAD_IMAGE_PATH)
    assert len(posted) == 1
    body = posted[0].body
    assert MULTIPART_IMAGE_PART in body
    assert f'filename="{receipt["filename"]}"'.encode() in body
    assert MULTIPART_IMAGE_MIME in body
    assert MULTIPART_OVERWRITE_TRUE in body

    landed = workspace / receipt["workspace_path"]
    assert landed.is_file(), f"工作区那份没落盘：{landed}"
    assert landed.read_bytes() == UPLOAD_BYTES
    print(
        "[UPLOAD-ROUTE-READING] http=200 "
        f"remote_calls={len(posted)} filename_prefix=hub- "
        f"workspace_copy={landed.name} bytes={len(landed.read_bytes())}"
    )


def test_网关_上传口_远端500_折502_工作区那份保留(
    gateway: tuple[TestClient, Path], fake_comfyui: ResidualFakeComfyUI
) -> None:
    """远端 500 ⇒ 502 `COMFYUI_UPLOAD_FAILED`；工作区那份**已经在盘上**（可重传）。"""
    client, workspace = gateway
    fake_comfyui.script_upload(
        ScriptedResponse(
            status=HTTP_INTERNAL_SERVER_ERROR,
            json_body={"error": {"type": "server_error", "message": "upload exploded"}},
        )
    )

    response = client.post(UPLOAD_IMPORT_URL, **_upload_form())

    assert response.status_code == HTTP_BAD_GATEWAY, response.text
    body = response.json()
    assert body["code"] == COMFYUI_UPLOAD_FAILED_CODE
    assert "传图失败" in body["message"]
    assert "500" in body["message"]

    # 工作区那份是远端调用**之前**落的：失败后仍可重传。
    assert list(workspace.rglob("probe.png")), "远端失败后工作区那份也不见了（丢掉可重传的那一份）"
    print(
        "[UPLOAD-ROUTE-500-READING] http=502 "
        f"code={body['code']} workspace_copy_kept=True"
    )


def test_网关_取消口_云端确认后账本清(
    gateway: tuple[TestClient, Path], fake_comfyui: ResidualFakeComfyUI
) -> None:
    """`POST /api/generation/cancel` → 真 `interrupt` → 确认成功才摘记录。

    路径证据：账本那条的 `request.replace_node_id` 指向节点，取消口按该判据找记录；
    假服务收到的是 `{"prompt_id": <taskId>}`。
    """
    client, workspace = gateway
    node_id = "node-cancel-ok"
    task_id = "p-cancel-ok"
    _seed_ledger(workspace, node_id=node_id, task_id=task_id)
    fake_comfyui.script_interrupt(ScriptedResponse(json_body={}))

    response = client.post(CANCEL_URL, json={"node_id": node_id})

    assert response.status_code == HTTP_CREATED, response.text
    body = response.json()
    assert body == {"ok": True, "cancelled": True, "task_ids": [task_id]}

    interrupts = fake_comfyui.requests_for("POST", INTERRUPT_PATH)
    assert len(interrupts) == 1
    assert interrupts[0].json_body == {"prompt_id": task_id}

    assert _ledger_record(workspace, task_id) is None, "云端确认取消后账本记录仍在"
    print(
        "[CANCEL-CONFIRMED-READING] http=201 cancelled=True "
        f"interrupt_calls={len(interrupts)} ledger_cleared=True"
    )


def test_网关_取消口_云端未确认_墓碑留_查询仍processing(
    gateway: tuple[TestClient, Path], fake_comfyui: ResidualFakeComfyUI
) -> None:
    """`interrupt` 500 ⇒ 记录**带着墓碑留在账本里**；`cancelled` 仍按源码那一格的判据回 true。

    同时钉查询口：账本还在 ⇒ 查询口仍答 `processing`（不许把"取消没确认"说成"没这活"）。
    """
    client, workspace = gateway
    node_id = "node-cancel-unconfirmed"
    task_id = "p-cancel-unconfirmed"
    _seed_ledger(workspace, node_id=node_id, task_id=task_id)
    fake_comfyui.script_interrupt(
        ScriptedResponse(
            status=HTTP_INTERNAL_SERVER_ERROR,
            json_body={"error": {"type": "server_error", "message": "interrupt exploded"}},
        )
    )

    response = client.post(CANCEL_URL, json={"node_id": node_id})

    assert response.status_code == HTTP_CREATED, response.text
    body = response.json()
    # 源码那一格：`cancelled: records.length > 0`——与取没取消得成无关。
    assert body == {"ok": True, "cancelled": True, "task_ids": [task_id]}
    assert len(fake_comfyui.requests_for("POST", INTERRUPT_PATH)) == 1

    record = _ledger_record(workspace, task_id)
    assert record is not None, "云端未确认却把记录摘掉了（票丢了）"
    assert isinstance(record.get("cancelRequestedAt"), int), record
    assert record["updatedAt"] >= record["cancelRequestedAt"], record

    queried = client.get(TASK_QUERY_URL.format(task_id=task_id))
    assert queried.status_code == HTTP_OK, queried.text
    assert queried.json().get("status") == "processing", queried.text
    print(
        "[CANCEL-UNCONFIRMED-READING] http=201 cancelled=True "
        f"interrupt_calls=1 ledger_kept=True tombstone={record['cancelRequestedAt']} "
        f"query_status={queried.json().get('status')}"
    )


def test_网关_说明书口_首请求现拉并落盘_二请求读缓存(
    gateway: tuple[TestClient, Path], fake_comfyui: ResidualFakeComfyUI
) -> None:
    """`POST /api/comfyui/workflows/draft-parameters`：首请求真拉 `/object_info` 并落盘。

    第二次请求**不再打上游**（`ObjectInfoStore.read` 读到缓存）——这就是"面板优先读缓存"
    那条落策的线上证据。缓存落点 `<工作区>/.stardust/object_info.json`。
    """
    client, workspace = gateway

    first = client.post(DRAFT_PARAMETERS_URL, json={"workflow_id": WORKFLOW_ID})

    assert first.status_code == HTTP_OK, first.text
    body = first.json()
    assert body["workflow_id"] == WORKFLOW_ID
    assert isinstance(body["draft_parameters"], list)
    assert body["draft_parameters"], body
    first_item = body["draft_parameters"][0]
    assert first_item["node_id"] == "1"
    assert first_item["parameter"] == "prompt"
    assert "object_info_stale" not in body, body

    object_info_calls = fake_comfyui.requests_for("GET", OBJECT_INFO_PATH)
    assert len(object_info_calls) == 1

    cache_path = workspace / ".stardust" / "object_info.json"
    assert cache_path.is_file(), f"说明书缓存没落盘：{cache_path}"
    import json

    cached = json.loads(cache_path.read_text(encoding="utf-8"))
    assert cached["object_info"] == OBJECT_INFO_BODY
    assert cached["stale"] is False

    second = client.post(DRAFT_PARAMETERS_URL, json={"workflow_id": WORKFLOW_ID})

    assert second.status_code == HTTP_OK, second.text
    # 第二次读的是缓存：上游一次都没再打。
    assert len(fake_comfyui.requests_for("GET", OBJECT_INFO_PATH)) == 1
    print(
        "[OBJECT-INFO-CACHE-READING] http=200 "
        f"upstream_calls_after_two_requests={len(fake_comfyui.requests_for('GET', OBJECT_INFO_PATH))} "
        "draft_items=1 cache_written=True stale=False"
    )


def test_网关_说明书口_上游500无缓存_503_OBJECT_INFO_UNAVAILABLE(
    gateway: tuple[TestClient, Path], fake_comfyui: ResidualFakeComfyUI
) -> None:
    """`/object_info` 500 且无旧缓存 ⇒ 503 `OBJECT_INFO_UNAVAILABLE`，不拿空表顶上。"""
    client, workspace = gateway
    fake_comfyui.script_object_info(
        ScriptedResponse(
            status=HTTP_INTERNAL_SERVER_ERROR,
            json_body={"error": {"type": "server_error", "message": "object_info exploded"}},
        )
    )

    response = client.post(DRAFT_PARAMETERS_URL, json={"workflow_id": WORKFLOW_ID})

    assert response.status_code == HTTP_SERVICE_UNAVAILABLE, response.text
    body = response.json()
    assert body["code"] == OBJECT_INFO_UNAVAILABLE_CODE
    assert "取不到 ComfyUI 说明书" in body["message"]
    assert not (workspace / ".stardust" / "object_info.json").exists()
    print(
        "[OBJECT-INFO-503-READING] http=503 "
        f"code={body['code']} cache_written=False"
    )


# ══════════════════════════════════════════════════════════════════════
# C. 201 之后的长尾：补未覆盖的组合
# ══════════════════════════════════════════════════════════════════════


def test_长尾_history_FAILED_账本清_查询404_不取货(
    gateway: tuple[TestClient, Path],
    fake_comfyui: ResidualFakeComfyUI,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """201 → `/history` 判 FAILED：**终态失败**（不是"状态未知"）。

    四件一起钉：①账本按终态**清**（查询口从 processing 变 404）；②FAILED 带回的产物
    **不取货**（一个 `/view` 都不发）；③落点目录没有半截文件；④日志点名失败原因与
    "有几份没取"。
    """
    client, workspace = gateway
    prompt_id = "p-residual-history-failed"
    fake_comfyui.script_prompt(ScriptedResponse(json_body={"prompt_id": prompt_id}))
    failed = failed_entry(prompt_id, "CUDA out of memory（残留补测）")
    # 故意让 FAILED 带回一份已落盘产物：执行器不许把它取回来。
    failed[prompt_id]["outputs"] = {
        "7": {"images": [{"filename": VIEW_FILENAME, "subfolder": "", "type": "output"}]}
    }
    fake_comfyui.script_history(prompt_id, failed)

    with caplog.at_level(logging.ERROR, logger="engines.comfyui_engine"):
        submitted = client.post(SUBMIT_URL, json=_submit_body())
        assert submitted.status_code == HTTP_CREATED, submitted.text
        assert submitted.json()["task_id"] == prompt_id

        # 账本按终态清：文件里不再有这条 taskId。
        wait_until(
            lambda: _ledger_record(workspace, prompt_id) is None,
            timeout=LONGTAIL_SETTLE_TIMEOUT_SECONDS,
            description="history FAILED 后账本收口（清）",
        )
        # 日志留痕：失败判词 ＋ 未取产物的说明。
        wait_until(
            lambda: "云端跑挂了" in caplog.text and "按本件流程不取" in caplog.text,
            timeout=LOG_EVIDENCE_TIMEOUT_SECONDS,
            description="FAILED 长尾的日志判词",
        )

    final = client.get(TASK_QUERY_URL.format(task_id=prompt_id))
    assert final.status_code == HTTP_NOT_FOUND, final.text
    assert final.json().get("error_code") == TASK_NOT_FOUND_ERROR_CODE
    assert final.json().get("status") != "succeeded"

    assert fake_comfyui.requests_for("GET", "/view") == [], "FAILED 带回了产物，引擎却去取货了"
    assert output_files(workspace, prompt_id) == [], "FAILED 后落点目录出现了文件"
    print(
        "[LONGTAIL-FAILED-READING] http=201 ledger_cleared=True "
        "query=404/TASK_NOT_FOUND view_calls=0 outputs=0 "
        "log_has_云端跑挂了+按本件流程不取=True"
    )


def test_长尾_history_状态词不认_按失败收口_错因不许为空(
    gateway: tuple[TestClient, Path],
    fake_comfyui: ResidualFakeComfyUI,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """`completed=true` 但 `status_str` 不是 `success` ⇒ **FAILED**，不许当成功。

    错因有两个来源、都要留痕（不许 `error=None` 静默失败）：
    - `status_str` 是个可读字符串（如 `interrupted`）⇒ **原字符串**进判词；
    - `status_str` 为空且没有 `execution_error` ⇒ 用兜底那句话（`UNKNOWN_FAILURE_TEXT`）。
    """
    client, workspace = gateway
    first_id = "p-residual-weird-status"
    second_id = "p-residual-null-status"
    fake_comfyui.script_prompt(
        ScriptedResponse(json_body={"prompt_id": first_id}),
        ScriptedResponse(json_body={"prompt_id": second_id}),
    )
    fake_comfyui.script_history(
        first_id,
        {
            first_id: {
                "status": {"completed": True, "status_str": "interrupted", "messages": []},
                "outputs": {},
            }
        },
    )
    fake_comfyui.script_history(
        second_id,
        {
            second_id: {
                "status": {"completed": True, "status_str": None, "messages": []},
                "outputs": {},
            }
        },
    )

    with caplog.at_level(logging.ERROR, logger="engines.comfyui_engine"):
        for prompt_id in (first_id, second_id):
            submitted = client.post(SUBMIT_URL, json=_submit_body())
            assert submitted.status_code == HTTP_CREATED, submitted.text
            assert submitted.json()["task_id"] == prompt_id
            wait_until(
                lambda pid=prompt_id: _ledger_record(workspace, pid) is None,
                timeout=LONGTAIL_SETTLE_TIMEOUT_SECONDS,
                description=f"状态词不认被按 FAILED 收口（账本清，{prompt_id}）",
            )
        wait_until(
            lambda: "interrupted" in caplog.text and UNKNOWN_FAILURE_TEXT in caplog.text,
            timeout=LOG_EVIDENCE_TIMEOUT_SECONDS,
            description="两种错因来源都进日志（可读 status_str ＋ 兜底文案）",
        )

    for prompt_id in (first_id, second_id):
        final = client.get(TASK_QUERY_URL.format(task_id=prompt_id))
        assert final.status_code == HTTP_NOT_FOUND, final.text
        assert final.json().get("status") != "succeeded"
    print(
        "[LONGTAIL-WEIRD-STATUS-READING] http=201 "
        "first_status_str=interrupted second_status_str=None "
        "classified=FAILED ledger_cleared=True query=404 "
        "verbatim_status_logged=True fallback_text_logged=True"
    )


def test_长尾_view_500_账本留cloud_pending_查询processing(
    gateway: tuple[TestClient, Path],
    fake_comfyui: ResidualFakeComfyUI,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """201 → `/history` DONE → `/view` **500**（不是断连）：本地没落地 ⇒ 记录留下。

    与故障件的 view 断连那一格**不同**：这里走的是 `ComfyUIHTTPError`（5xx），
    判分器同样落 `cloud_transient`，账本相位 `cloud_pending`；查询口仍答 `processing`。
    """
    client, workspace = gateway
    prompt_id = "p-residual-view-500"
    fake_comfyui.script_prompt(ScriptedResponse(json_body={"prompt_id": prompt_id}))
    fake_comfyui.script_history(
        prompt_id,
        done_entry(
            prompt_id,
            {"7": {"images": [{"filename": VIEW_FILENAME, "subfolder": "", "type": "output"}]}},
        ),
    )
    fake_comfyui.script_view(
        ScriptedResponse(
            status=HTTP_INTERNAL_SERVER_ERROR,
            json_body={"error": {"type": "server_error", "message": "view exploded"}},
        )
    )

    with caplog.at_level(logging.ERROR, logger="engines.comfyui_engine"):
        submitted = client.post(SUBMIT_URL, json=_submit_body())
        assert submitted.status_code == HTTP_CREATED, submitted.text

        record = wait_until(
            lambda: _ledger_record(workspace, prompt_id),
            timeout=LONGTAIL_SETTLE_TIMEOUT_SECONDS,
            description="view 500 后账本仍在途（留）",
        )
        wait_until(
            lambda: (_ledger_record(workspace, prompt_id) or {}).get("lastErrorCode")
            == ERROR_CODE_DOWNLOAD_FAILED,
            timeout=LOG_EVIDENCE_TIMEOUT_SECONDS,
            description="账本标上 download-failed 判词",
        )

    record = _ledger_record(workspace, prompt_id)
    assert record is not None
    assert record["recoveryPhase"] == RECOVERY_PHASE_CLOUD_PENDING, record
    assert record["lastFailureDisposition"] == DISPOSITION_CLOUD_TRANSIENT, record
    assert record["lastErrorCode"] == ERROR_CODE_DOWNLOAD_FAILED, record

    assert output_files(workspace, prompt_id) == [], "取货失败后落点目录出现了文件"
    queried = client.get(TASK_QUERY_URL.format(task_id=prompt_id))
    assert queried.status_code == HTTP_OK, queried.text
    assert queried.json().get("status") == "processing", queried.text
    assert "取货失败" in caplog.text, "取货失败没有在日志里留痕（静默失败）"
    print(
        "[LONGTAIL-VIEW-500-READING] http=201 view_status=500 "
        f"view_calls={len(fake_comfyui.requests_for('GET', '/view'))} "
        "ledger_kept=True phase=cloud_pending disposition=cloud_transient "
        "query_status=processing outputs=0 log_has_取货失败=True"
    )


# ══════════════════════════════════════════════════════════════════════
# D. `/prompt` 4xx/5xx 分档（P-95）＋ 服务端差异模拟
# ══════════════════════════════════════════════════════════════════════


def test_发活_4xx拒收_5xx状态未知_分档(
    gateway: tuple[TestClient, Path], fake_comfyui: ResidualFakeComfyUI
) -> None:
    """P-95 起按上游状态码分档：

    - 4xx（400/404/422）＝明确拒收 ⇒ 502 `SUBMIT_FAILED`／`retryable=true`（活没接，重试安全）；
    - 5xx/408＝接没接不明 ⇒ 502 `SUBMIT_STATUS_UNKNOWN`／`retryable=false`
      （可能已进队列，盲目重发会双份算力）。
    """
    client, workspace = gateway
    statuses = PROMPT_COMPARISON_STATUSES
    for status in statuses:
        fake_comfyui.script_prompt(
            ScriptedResponse(
                status=status,
                json_body={
                    "error": {
                        "type": "upstream_status_probe",
                        "message": f"upstream {status}（残留补测）",
                    }
                },
            )
        )

    observed: list[tuple[int, str, bool]] = []
    for status in statuses:
        response = client.post(SUBMIT_URL, json=_submit_body())
        assert response.status_code == HTTP_BAD_GATEWAY, (status, response.status_code, response.text)
        body = response.json()
        assert set(body) == {"code", "message", "retryable"}, (status, body)
        unknown = status == HTTP_REQUEST_TIMEOUT or status >= HTTP_INTERNAL_SERVER_ERROR
        expected_code = SUBMIT_STATUS_UNKNOWN_CODE if unknown else SUBMIT_FAILED_CODE
        expected_retryable = not unknown
        assert body["code"] == expected_code, (status, body)
        assert body["retryable"] is expected_retryable, (
            status,
            body,
            "4xx 明确拒收可重试；5xx/408 接没接不明，不许盲目重发",
        )
        assert f"upstream {status}（残留补测）" in body["message"], (status, body)
        observed.append((status, body["code"], body["retryable"]))

    # 每次客户端请求只打一发上游（不发自动重试）。
    assert len(fake_comfyui.requests_for("POST", PROMPT_PATH)) == len(statuses)
    # 失败路径不记账、不落产物。
    assert active_records(workspace) == []
    assert output_files(workspace) == []
    print(
        "[PROMPT-4XX-5XX-READING] "
        f"upstream_statuses={list(statuses)} "
        f"http_codes=[502,502,502,502,502] "
        f"error_codes=[{', '.join(code for _, code, _ in observed)}] "
        f"retryable=[{', '.join(str(flag) for _, _, flag in observed)}] "
        "current_product_distinguishes_4xx_5xx=True"
    )


def test_发活_非JSON错误体_502状态未知_按状态码兜底文案(
    gateway: tuple[TestClient, Path], fake_comfyui: ResidualFakeComfyUI
) -> None:
    """上游 502 回 HTML（如代理挡在前面）⇒ 无结构化判词，按状态码 + 正文片段兜底；
    502 属 5xx ⇒ `SUBMIT_STATUS_UNKNOWN`／`retryable=false`（接没接不明，不许盲目重发）。
    """
    client, workspace = gateway
    fake_comfyui.script_prompt(
        ScriptedResponse(
            status=HTTP_BAD_GATEWAY,
            body="<html>bad gateway（假服务）</html>".encode("utf-8"),
            content_type="text/html",
        )
    )

    response = client.post(SUBMIT_URL, json=_submit_body())

    assert response.status_code == HTTP_BAD_GATEWAY, response.text
    body = response.json()
    assert body["code"] == SUBMIT_STATUS_UNKNOWN_CODE
    assert body["retryable"] is False
    assert "HTTP 502" in body["message"], body
    assert "bad gateway" in body["message"], body
    assert active_records(workspace) == []
    print(
        "[PROMPT-NONJSON-ERROR-READING] upstream=502/text-html "
        f"http=502 code={body['code']} retryable={body['retryable']} "
        "message_fallback=HTTP 502+body_snippet"
    )


def test_发活_服务端只认api_prompt_裸路径404_客户端不回落(
    gateway: tuple[TestClient, Path], fake_comfyui: ResidualFakeComfyUI
) -> None:
    """**模拟**真实服务端差异：只认 `/api/prompt` 时，当前客户端**不会**回落到前缀路径。

    事实边界（别读成已证实的真实服务端行为）：
    - 本侧客户端 `API_PREFIX = ""`，只打裸 `/prompt`（与源码 docstring 一致）；
    - "`/api/prompt` 与 `/prompt` 在真实服务端是否等价"在源码里本来就标着**未核**。
    本用例只钉：一旦服务端只认前缀路径，网关会响亮回 502（不是假成功、不自动换路）。
    """
    client, workspace = gateway
    fake_comfyui.bare_prompt_to_404 = True
    # 证明这台假服务确实"只认前缀路径"：给 `/api/prompt` 摆了成功响应。
    fake_comfyui.script_api_prompt(ScriptedResponse(json_body={"prompt_id": "p-api-only"}))

    response = client.post(SUBMIT_URL, json=_submit_body())

    assert response.status_code == HTTP_BAD_GATEWAY, response.text
    body = response.json()
    assert body["code"] == SUBMIT_FAILED_CODE
    assert body["retryable"] is True
    assert "假服务只提供 /api/prompt" in body["message"], body

    # 裸路径打了一发；前缀路径**一发都没有**（客户端不回落）。
    assert len(fake_comfyui.requests_for("POST", PROMPT_PATH)) == 1
    assert fake_comfyui.requests_for("POST", API_PROMPT_PATH) == []
    assert active_records(workspace) == []
    print(
        "[API-PROMPT-SIMULATION-READING] server_accepts=/api/prompt "
        "client_calls_bare=1 client_falls_back_to_api_prefix=False "
        f"http=502 code={body['code']} retryable={body['retryable']}"
    )
