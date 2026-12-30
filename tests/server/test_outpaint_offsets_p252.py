"""P-252 扩图产品路径：路由透传 offsets ＋ SDXL 工作流多点落位。

## 判据出处（用户拍板的产品口径）

- **输出＝扩边后的画布尺寸**（不是原图尺寸）；
- **offsets 由前端算好传给路由；后端只校验与透传**（不在这里算扩边）；
- **扩边量必须是 8 的倍数**（`InpaintModelConditioning` 会把像素居中裁到 8 的倍数）；
- **输出短边 ≤ 1536**（原拍板写「最长边」，用户更正为短边）——
  产品短边口径由前端权威；后端 offsets 上限只防荒唐值：单格/单侧之和 **≤ 8000**
  （e1 的决定，常量 `MAX_OUTPAINT_OFFSET_PX`/`MAX_OUTPAINT_OFFSET_SUM_PX`）。

## 本文件守什么

1. 路由把四个 offsets **逐个**放进作业 `params`，**输入仍是请求里的原图 data URI**
   （不是前端预合成的白底整图——那是 P-252 要根除的二次扩边/白边烧进源区）；
2. 真接缝（真路由＋真货单＋真适配器＋ComfyUI MockTransport）：offsets 落到
   `pad.left/top/right/bottom` 与 `composite.x/y`，`load_source` 拿到的是原图字节；
3. 坏值边界：非整数／负数／非 8 倍数／超过 1536／只给一部分 ⇒ 400，执行体一次都不碰；
4. 不传 offsets 的旧调用形状仍可跑（模板固定 256 扩边），既有 SDXL 工作流/映射测试不变。

零真网、零显卡：ComfyUI 走 `httpx.MockTransport`；ffprobe 用替身。
"""

from __future__ import annotations

import base64
import json
from io import BytesIO
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from canvas.media_editor import INPUT_ROLE_SOURCE, MediaEditResult
from canvas.media_editor_local import LocalMediaEditor
from canvas.vault import Vault
from engines.comfyui_client import ComfyUIClient
from engines.workflow_library import WorkflowLibrary
from server.app import create_app
from server.routers import media_edit
from server.routers.media_edit import OUTPAINT_ROUTE

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_DIR = REPO_ROOT / "comfyui-workflows"

PROMPT_ID = "prompt-p252-outpaint"
PRODUCED_FILENAME = "sdxl_outpaint_00001_.png"
UPLOADED_NAME = "uploaded.png"


def _produced_png_bytes() -> bytes:
    """替身产物：**四边有内容的真 PNG**。

    Why 不再用 `b"produced-image-bytes"`：P-485 起，本地适配器对扩图产物会判
    「请求了扩边的方向还是不是扩图灰底」——产物连图都解不开会按失败拦下
    （这正是新兜底要的行为）。本文件守的是 offsets 落位，替身产物得像一张
    真扩图成品（四边都有非灰内容）才跑得到那条断言。
    """
    image = Image.new("RGB", (256, 128), (30, 60, 180))
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


PRODUCED_BYTES = _produced_png_bytes()

COMFY_UPLOAD_PATH = "/upload/image"
COMFY_PROMPT_PATH = "/prompt"
COMFY_HISTORY_PREFIX = "/history/"
COMFY_VIEW_PATH = "/view"

# ffprobe 替身回的是**产物**尺寸：扩图产物是扩边后的画布，不是原图尺寸。
PROBED_WIDTH = 1536
PROBED_HEIGHT = 1024

# 真 1×1 PNG（与既有媒体编辑测试同一份夹具）。
PNG_DATA_URI = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
    "AAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
ORIGINAL_PNG_BYTES = base64.b64decode(PNG_DATA_URI.split(",", 1)[1])

OFFSETS = {
    "offset_left": 64,
    "offset_top": 16,
    "offset_right": 128,
    "offset_bottom": 32,
}


# ── 现场与替身 ─────────────────────────────────────────────────────────


def _make_app(tmp_path: Path) -> Any:
    workspace = tmp_path / "ws"
    workspace.mkdir(parents=True, exist_ok=True)
    Vault(workspace)
    canvas_path = workspace / "canvas.json"
    canvas_path.write_text(
        json.dumps({"version": 1, "mode": "workflow", "nodes": [], "edges": []}),
        encoding="utf-8",
    )
    app = create_app(canvas_path)
    app.include_router(media_edit.router)
    return app


def _post(app: Any, payload: dict[str, Any]) -> Any:
    with TestClient(app) as client:
        return client.post(OUTPAINT_ROUTE, json=payload)


class _FakeProbe:
    """ffprobe 替身：只服务产物宽高那一格。"""

    async def __call__(self, args: Any, *, timeout_ms: Any = None, abort_event: Any = None) -> Any:
        from canvas.ffmpeg_tools import ToolResult

        body = json.dumps(
            {
                "streams": [
                    {
                        "codec_type": "video",
                        "width": PROBED_WIDTH,
                        "height": PROBED_HEIGHT,
                    }
                ],
                "format": {},
            }
        )
        return ToolResult(executable="ffprobe", stdout=body, stderr="", returncode=0)


class _FakeOperator:
    """只记作业，不碰图。"""

    name = "fake"

    def __init__(self) -> None:
        self.jobs: list[Any] = []

    async def run(self, job: Any) -> MediaEditResult:
        self.jobs.append(job)
        target = Path(job.output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"produced")
        return MediaEditResult(outputs=(job.output_path,))


def _install_fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[_FakeOperator, Any]:
    operator = _FakeOperator()
    monkeypatch.setattr(media_edit, "resolve_media_editor", lambda *a, **k: operator)
    monkeypatch.setattr(media_edit, "run_ffprobe", _FakeProbe())
    return operator, _make_app(tmp_path)


def _payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "image_data_uri": PNG_DATA_URI,
        "resolution": "2K",
        "aspect_ratio": 1.5,
        "filename": "outpaint-offsets",
        **OFFSETS,
    }
    payload.update(overrides)
    return payload


class _ComfyTransport:
    """ComfyUI 四跳替身；`/upload/image` 的 multipart 字节也留证。"""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body: Any = None
        if request.content and "json" in request.headers.get("content-type", ""):
            body = json.loads(request.content)
        self.requests.append({"path": path, "body": body, "content": request.content})
        if path == COMFY_UPLOAD_PATH:
            return httpx.Response(
                200, json={"name": UPLOADED_NAME, "subfolder": "", "type": "input"}
            )
        if path == COMFY_PROMPT_PATH:
            return httpx.Response(200, json={"prompt_id": PROMPT_ID})
        if path.startswith(COMFY_HISTORY_PREFIX):
            return httpx.Response(
                200,
                json={
                    PROMPT_ID: {
                        "status": {"completed": True, "status_str": "success"},
                        "outputs": {
                            "save": {
                                "images": [
                                    {
                                        "filename": PRODUCED_FILENAME,
                                        "subfolder": "",
                                        "type": "output",
                                    }
                                ]
                            }
                        },
                    }
                },
            )
        if path == COMFY_VIEW_PATH:
            return httpx.Response(200, content=PRODUCED_BYTES)
        raise AssertionError(f"没摆的 ComfyUI 路径：{path}")

    def submitted(self) -> dict[str, Any]:
        bodies = [item["body"] for item in self.requests if item["path"] == COMFY_PROMPT_PATH]
        assert len(bodies) == 1, f"应当恰提交一次，实际 {len(bodies)} 次"
        return bodies[0]["prompt"]

    def uploaded_bytes(self) -> bytes:
        uploads = [
            item["content"] for item in self.requests if item["path"] == COMFY_UPLOAD_PATH
        ]
        assert len(uploads) == 1, f"应当恰上传一次，实际 {len(uploads)} 次"
        return uploads[0]


class _AutoCloseEditor:
    def __init__(self, editor: LocalMediaEditor, http: httpx.AsyncClient) -> None:
        self._editor = editor
        self._http = http

    async def run(self, job: Any) -> MediaEditResult:
        try:
            return await self._editor.run(job)
        finally:
            await self._http.aclose()


def _install_real(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[_ComfyTransport, Any]:
    transport = _ComfyTransport()
    http = httpx.AsyncClient(transport=httpx.MockTransport(transport.handler))
    editor = LocalMediaEditor(
        library=WorkflowLibrary(WORKFLOW_DIR),
        client=ComfyUIClient(base_url="http://comfy.test", http=http),
    )
    monkeypatch.setattr(media_edit, "run_ffprobe", _FakeProbe())
    monkeypatch.setattr(
        media_edit, "resolve_media_editor", lambda *a, **k: _AutoCloseEditor(editor, http)
    )
    return transport, _make_app(tmp_path)


# ── 1. 路由：offsets 进 params，输入仍是原图 ────────────────────────────


def test_offsets原样进作业参数_输入仍是原图(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    operator, app = _install_fake(tmp_path, monkeypatch)
    response = _post(app, _payload())

    assert response.status_code == 201, response.text
    job = operator.jobs[0]
    assert job.params == {
        "resolution": "2K",
        "aspect_ratio": 1.5,
        "offset_left": 64,
        "offset_top": 16,
        "offset_right": 128,
        "offset_bottom": 32,
    }
    assert len(job.inputs) == 1
    assert job.inputs[0].role == INPUT_ROLE_SOURCE
    assert job.inputs[0].data_uri == PNG_DATA_URI, (
        "输入必须是请求里的原图 data URI，不是前端预合成的白底整图"
    )


def test_回体width_height取自产物_不是原图(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    operator, app = _install_fake(tmp_path, monkeypatch)
    response = _post(app, _payload())

    assert response.status_code == 201, response.text
    body = response.json()
    # 回体宽高来自产物探测（扩边后的画布），不是请求里的原图尺寸。
    assert (body["width"], body["height"]) == (PROBED_WIDTH, PROBED_HEIGHT)


def test_不传offsets_旧调用形状仍可跑(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    operator, app = _install_fake(tmp_path, monkeypatch)
    response = _post(
        app,
        {
            "image_data_uri": PNG_DATA_URI,
            "resolution": "2K",
            "aspect_ratio": 1.5,
            "filename": "outpaint-legacy",
        },
    )

    assert response.status_code == 201, response.text
    assert operator.jobs[0].params == {"resolution": "2K", "aspect_ratio": 1.5}


# ── 2. 坏值边界（400，执行体一次都不碰）─────────────────────────────────


def _assert_400(app: Any, operator: _FakeOperator, payload: dict[str, Any], message: str) -> None:
    response = _post(app, payload)
    assert response.status_code == 400, response.text
    assert response.json()["message"] == message
    assert operator.jobs == [], "DTO 拒了就不许碰执行体"


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"offset_left": 100}, "offset_left must be a multiple of 8"),
        ({"offset_top": 12}, "offset_top must be a multiple of 8"),
        ({"offset_right": -8}, "offset_right must not be less than 0"),
        ({"offset_bottom": 8.5}, "offset_bottom must be an integer number"),
        ({"offset_left": 8008}, "offset_left must not be greater than 8000"),
        ({"offset_right": 16000}, "offset_right must not be greater than 8000"),
    ],
)
def test_offsets坏值400(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    override: dict[str, Any],
    message: str,
) -> None:
    operator, app = _install_fake(tmp_path, monkeypatch)
    _assert_400(app, operator, _payload(**override), message)


def test_offsets放宽到8000_1544合法(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-452 G3：1544 在旧口径下是坏值（>1536），新口径只防荒唐值（≤8000）⇒ 必须放行。"""
    operator, app = _install_fake(tmp_path, monkeypatch)
    response = _post(app, _payload(offset_bottom=1544))

    assert response.status_code == 201, response.text
    assert operator.jobs[0].params["offset_bottom"] == 1544


def test_offsets只给一部分400(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    operator, app = _install_fake(tmp_path, monkeypatch)
    payload = _payload()
    payload.pop("offset_bottom")
    _assert_400(
        app,
        operator,
        payload,
        "offset_left/offset_top/offset_right/offset_bottom must be provided together",
    )


def test_offsets双侧之和超过上限400(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    operator, app = _install_fake(tmp_path, monkeypatch)
    _assert_400(
        app,
        operator,
        _payload(offset_left=4096, offset_right=4096),
        "offset_left + offset_right must not be greater than 8000",
    )


# ── 3. 真接缝：offsets 落到 pad.* 与 composite.x/y，源图是原图字节 ──────


def test_真接缝_offsets落到pad与composite_原图字节真的上传(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    transport, app = _install_real(tmp_path, monkeypatch)
    response = _post(app, _payload())

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["applied_params"] == [
        "offset_left",
        "offset_top",
        "offset_right",
        "offset_bottom",
    ]
    assert (body["width"], body["height"]) == (PROBED_WIDTH, PROBED_HEIGHT)

    submitted = transport.submitted()
    assert submitted["pad"]["class_type"] == "ImagePadForOutpaint"
    assert submitted["pad"]["inputs"]["left"] == 64
    assert submitted["pad"]["inputs"]["top"] == 16
    assert submitted["pad"]["inputs"]["right"] == 128
    assert submitted["pad"]["inputs"]["bottom"] == 32
    assert submitted["composite"]["class_type"] == "ImageCompositeMasked"
    assert submitted["composite"]["inputs"]["x"] == submitted["pad"]["inputs"]["left"]
    assert submitted["composite"]["inputs"]["y"] == submitted["pad"]["inputs"]["top"]
    assert submitted["load_source"]["inputs"]["image"] == UPLOADED_NAME

    # 上传的 multipart 里必须是**原图字节**——不是前端预合成的白底整图。
    assert ORIGINAL_PNG_BYTES in transport.uploaded_bytes()


def test_真接缝_不传offsets_模板256扩边原样(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    transport, app = _install_real(tmp_path, monkeypatch)
    response = _post(
        app,
        {
            "image_data_uri": PNG_DATA_URI,
            "resolution": "2K",
            "aspect_ratio": 1.5,
            "filename": "outpaint-template",
        },
    )

    assert response.status_code == 201, response.text
    assert response.json()["applied_params"] == []
    submitted = transport.submitted()
    assert submitted["pad"]["inputs"]["left"] == 256
    assert submitted["pad"]["inputs"]["top"] == 0
    assert submitted["pad"]["inputs"]["right"] == 256
    assert submitted["pad"]["inputs"]["bottom"] == 0
    assert submitted["composite"]["inputs"]["x"] == 256
    assert submitted["composite"]["inputs"]["y"] == 0
