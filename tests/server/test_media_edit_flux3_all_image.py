"""FLUX3「全图像」lane 的契约红样——**路由／服务层／真接缝**这一层。

契约：`tests/canvas/CONTRACT-flux3-all-image.md`。

两段：

1. **服务层（执行体替身）**：擦除 `prompt` 的字段校验与层间契约（C2.2–C2.5）——
   缺省句自 C4.2 起归**适配器**补，服务层只保证「没给的输入不进 `params`」；
2. **真接缝（真路由＋真货单＋真适配器）**：擦除／扩图（回退轨）／去背的提交图与回体
   （C2.2／C3），以及「钉回 IOPaint」的回退路径（C4.2–C4.4）。

零真网、零显卡：ComfyUI 走 `httpx.MockTransport`；ffprobe 用替身（它就是路由回
产物宽高的那一格，既有注入点）。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from canvas.media_editor import (
    DEFAULT_ERASE_PROMPT,
    OPERATION_OUTPAINT,
    MediaEditResult,
)
from canvas.media_editor_local import ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES, LocalMediaEditor
from canvas.vault import Vault
from engines.comfyui_client import ComfyUIClient
from engines.workflow_library import WorkflowLibrary
from server.app import create_app
from server.routers import media_edit
from server.routers.media_edit import (
    ERASE_ROUTE,
    OUTPAINT_ROUTE,
    REMOVE_BACKGROUND_ROUTE,
)

# 仓库根：本文件在 tests/server/ 里，向上两级。
REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_DIR = REPO_ROOT / "comfyui-workflows"

IOPAINT_WORKFLOW_ID = "iopaint_erase"
OUTPAINT_WORKFLOW_ID = "flux3_klein_outpaint"
REMOVE_BG_WORKFLOW_ID = "flux3_klein_remove_bg"

PROMPT_ID = "prompt-flux3all-route"
PRODUCED_FILENAME = "flux3_00001_.png"
UPLOADED_NAME = "uploaded.png"
PRODUCED_BYTES = b"produced-image-bytes"

COMFY_UPLOAD_PATH = "/upload/image"
COMFY_PROMPT_PATH = "/prompt"
COMFY_HISTORY_PREFIX = "/history/"
COMFY_VIEW_PATH = "/view"

PROBED_WIDTH = 1280
PROBED_HEIGHT = 720

IMAGE_RELATIVE_PATH = "media/photo.png"
BOX = {"x1": 10, "y1": 20, "x2": 30, "y2": 40}
SECOND_BOX = {"x1": 50, "y1": 60, "x2": 70, "y2": 80}

# 真 1×1 PNG（与既有媒体编辑测试同一份夹具）。
PNG_DATA_URI = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
    "AAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


# ── 现场：真工作区 ＋ 真 app（不摆画布节点）────────────────────────────


def _make_app(tmp_path: Path) -> Any:
    workspace = tmp_path / "ws"
    (workspace / "media").mkdir(parents=True)
    (workspace / IMAGE_RELATIVE_PATH).write_bytes(b"media-bytes")
    # 先开库再开 app（与 p46 真接缝同一顺序；否则冷加载的迁移会改源节点 id）。
    Vault(workspace)
    canvas_path = workspace / "canvas.json"
    canvas_path.write_text(
        json.dumps(
            {"version": 1, "mode": "workflow", "nodes": [], "edges": []},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    app = create_app(canvas_path)
    app.include_router(media_edit.router)
    return app


def _post(app: Any, route: str, payload: dict[str, Any]) -> Any:
    with TestClient(app) as client:
        return client.post(route, json=payload)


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


# ── 服务层替身：只记作业，不碰图 ────────────────────────────────────────


class _FakeOperator:
    name = "fake"

    def __init__(self) -> None:
        self.jobs: list[Any] = []

    async def run(self, job: Any) -> MediaEditResult:
        self.jobs.append(job)
        target = Path(job.output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"produced")
        return MediaEditResult(outputs=(job.output_path,))


def _install_fake(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[_FakeOperator, Any]:
    operator = _FakeOperator()
    monkeypatch.setattr(media_edit, "resolve_media_editor", lambda *a, **k: operator)
    monkeypatch.setattr(media_edit, "run_ffprobe", _FakeProbe())
    return operator, _make_app(tmp_path)


def _erase_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "image_data_uri": PNG_DATA_URI,
        "bboxes": [BOX],
        "resolution": "2K",
        "filename": "erased",
    }
    payload.update(overrides)
    return payload


# ── C2：提示词入口（服务层）────────────────────────────────────────────


def test_C2_擦除未给prompt_服务层补默认句(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """未给 `prompt` ⇒ 服务层**不注入**它（默认句由本地适配器补，C4.2）。

    层间契约：路由／服务层只负责「用户输入才进 `params`」；默认句在适配器
    （`canvas.media_editor_local` 注入循环后）只补给货单声明 `prompt` 的工作流。
    默认句真的落进 `pos.text` 由真接缝用例
    `test_C2_真路由FLUX3擦除_未给prompt_默认句真进pos_text` 覆盖。
    """
    operator, app = _install_fake(tmp_path, monkeypatch)
    response = _post(app, ERASE_ROUTE, _erase_payload())

    assert response.status_code == 201, response.text
    job = operator.jobs[0]
    assert "prompt" not in job.params
    assert job.params["bboxes"] == [BOX]


def test_C2_擦除显式prompt_原样落作业(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    operator, app = _install_fake(tmp_path, monkeypatch)
    response = _post(app, ERASE_ROUTE, _erase_payload(prompt="擦掉左边的人"))

    assert response.status_code == 201, response.text
    assert operator.jobs[0].params["prompt"] == "擦掉左边的人"


def test_C2_擦除纯空白prompt_按没给补默认(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """空白口径＝JS 的 `String.prototype.trim()`（含 BOM `U+FEFF`，见 `canvas.value_semantics.trim_text`）。

    纯空白＝没给 ⇒ 服务层不注入 `prompt`；默认句由适配器补（C4.2 层间契约，
    真接缝判据见 `test_C2_真路由FLUX3擦除_未给prompt_默认句真进pos_text`）。
    """
    operator, app = _install_fake(tmp_path, monkeypatch)
    response = _post(app, ERASE_ROUTE, _erase_payload(prompt=" \t\n﻿ "))

    assert response.status_code == 201, response.text
    assert "prompt" not in operator.jobs[0].params


def test_C2_擦除null_prompt_按没给补默认(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`@IsOptional()` 跳过 `null`（`_optional_skip`）⇒ 服务层按"没给"不注入 `prompt`。

    默认句由适配器补（C4.2 层间契约，真接缝判据见
    `test_C2_真路由FLUX3擦除_未给prompt_默认句真进pos_text`）。
    """
    operator, app = _install_fake(tmp_path, monkeypatch)
    response = _post(app, ERASE_ROUTE, _erase_payload(prompt=None))

    assert response.status_code == 201, response.text
    assert "prompt" not in operator.jobs[0].params


def test_C2_擦除非字符串prompt_400(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    operator, app = _install_fake(tmp_path, monkeypatch)
    response = _post(app, ERASE_ROUTE, _erase_payload(prompt=123))

    assert response.status_code == 400, response.text
    assert response.json()["message"] == "prompt must be a string"
    assert operator.jobs == [], "DTO 拒了就不许碰执行体"


def test_C2_擦除无有效框_空prompt_仍500_域内闸(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """没有有效框且没有文字 ⇒ 仍回那句 500，执行体不碰。

    ★ 域内闸（P-294）只对「无框纯文字」放行：`prompt` 非空才走无框
    分支；空 prompt 的请求保持 Seedream 语义（500＋三键体）。
    """
    operator, app = _install_fake(tmp_path, monkeypatch)
    response = _post(
        app,
        ERASE_ROUTE,
        _erase_payload(bboxes=[{"x1": 30, "y1": 40, "x2": 30, "y2": 20}]),
    )

    assert response.status_code == 500, response.text
    assert response.json() == {
        "ok": False,
        "error": "Image erase failed: SeedreamErase requires at least one valid bbox",
        "user_message": "SeedreamErase requires at least one valid bbox",
    }
    assert operator.jobs == []


def test_C2_擦除无有效框_有prompt_201_无框参数(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-294：无有效框但 `prompt` 非空 ⇒ 放行（FLUX3 无框纯指令），作业不带 bboxes/bbox。

    覆盖两种"无有效框"：完全不给 `bboxes`（前端新路径）与只给退化框（被滤空）。
    两者都必须不把框带进作业参数——FLUX3 货单不消费它，带了也只会被 ignored 上屏。
    """
    operator, app = _install_fake(tmp_path, monkeypatch)
    for bboxes in (None, [{"x1": 30, "y1": 40, "x2": 30, "y2": 20}]):
        response = _post(
            app,
            ERASE_ROUTE,
            _erase_payload(bboxes=bboxes, prompt="擦掉画面左侧的行人"),
        )
        assert response.status_code == 201, response.text

    assert len(operator.jobs) == 2
    for job in operator.jobs:
        assert job.params["prompt"] == "擦掉画面左侧的行人"
        assert "bboxes" not in job.params
        assert "bbox" not in job.params


# ── 真接缝：真路由 ＋ 真货单 ＋ 真适配器 ＋ MockTransport ──────────────


class _ComfyTransport:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body: Any = None
        if request.content and "json" in request.headers.get("content-type", ""):
            body = json.loads(request.content)
        self.requests.append({"path": path, "body": body})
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


def _install_real(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[_ComfyTransport, Any]:
    transport = _ComfyTransport()
    http = httpx.AsyncClient(transport=httpx.MockTransport(transport.handler))
    editor = LocalMediaEditor(
        library=WorkflowLibrary(WORKFLOW_DIR),
        client=ComfyUIClient(base_url="http://comfy.test", http=http),
    )
    monkeypatch.setattr(media_edit, "run_ffprobe", _FakeProbe())
    # 关掉客户端：http 的生命周期由路由那次 run 用完；这里用它收尾。
    monkeypatch.setattr(
        media_edit,
        "resolve_media_editor",
        lambda *a, **k: _AutoCloseEditor(editor, http),
    )
    return transport, _make_app(tmp_path)


class _AutoCloseEditor:
    """把 `LocalMediaEditor` 包一层：每次 `run` 之后关掉 MockTransport 的 http。

    Why 要这一层：路由一条请求只跑一次作业，而测试进程里留着未关的 `AsyncClient`
    会在 GC 时告警；关在 `run` 之后与被测生命周期一致。
    """

    def __init__(self, editor: LocalMediaEditor, http: httpx.AsyncClient) -> None:
        self._editor = editor
        self._http = http

    async def run(self, job: Any) -> MediaEditResult:
        try:
            return await self._editor.run(job)
        finally:
            await self._http.aclose()


def _manifest(workflow_id: str) -> dict[str, Any]:
    return json.loads(
        (WORKFLOW_DIR / f"{workflow_id}.manifest.json").read_text(encoding="utf-8")
    )


def _workflow_default_raw(workflow_id: str) -> str:
    """工作流模板里 raw.value 的默认值（静态测试钉的同一份模板值；这里钉路由不覆盖）。"""
    api = json.loads(
        (WORKFLOW_DIR / f"{workflow_id}.json").read_text(encoding="utf-8")
    )
    return api["raw"]["inputs"]["value"]


def test_C2_真路由真货单_FLUX3擦除_回体与提交体如实(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """默认轨（FLUX3）：`prompt` 真进 `raw.value`（上采样器输入）；框／分辨率／比例如实 ignored。"""
    transport, app = _install_real(tmp_path, monkeypatch)
    response = _post(
        app,
        ERASE_ROUTE,
        _erase_payload(aspect_ratio=1024 / 768, prompt="擦掉画面左侧的行人"),
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["applied_params"] == ["prompt"]
    assert set(body["ignored_params"]) == {"resolution", "aspect_ratio", "bboxes"}
    assert body["ignored_params"]["resolution"]
    assert body["ignored_params"]["aspect_ratio"]
    assert body["ignored_params"]["bboxes"]

    submitted = transport.submitted()
    assert submitted["raw"]["inputs"]["value"] == "擦掉画面左侧的行人"
    assert submitted["pos"]["inputs"]["text"] == ["up", 0]
    assert submitted["load_source"]["inputs"]["image"] == UPLOADED_NAME
    assert submitted["sink_bboxes"]["inputs"]["value"] == "[]"
    assert submitted["sink_bbox"]["inputs"]["value"] == ""
    assert submitted["sink_resolution"]["inputs"]["value"] == "1K"
    assert submitted["sink_aspect_ratio"]["inputs"]["value"] == 0.0
    assert json.dumps([BOX], ensure_ascii=False) not in json.dumps(
        submitted, ensure_ascii=False
    )
    # 网络只走四跳（P-81 的精确序列口径）。
    assert [item["path"] for item in transport.requests] == [
        COMFY_UPLOAD_PATH,
        COMFY_PROMPT_PATH,
        f"{COMFY_HISTORY_PREFIX}{PROMPT_ID}",
        COMFY_VIEW_PATH,
    ]


def test_C2_真路由FLUX3擦除_无框纯文字_201_提交图无框值(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-294 端到端：不框、只写文字 ⇒ 201；`raw.value` 拿到 prompt，提交图没有框值。

    这是「无框可直接提交」的真接缝判据（真路由＋真货单＋真适配器＋MockTransport）：
    路由放行只是第一半，适配器也必须不因"没有 bboxes"而卡住或虚报。
    """
    transport, app = _install_real(tmp_path, monkeypatch)
    response = _post(
        app,
        ERASE_ROUTE,
        _erase_payload(bboxes=None, aspect_ratio=1024 / 768, prompt="擦掉画面左侧的行人"),
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["applied_params"] == ["prompt"]
    # 没有发 bboxes／bbox ⇒ 它们不该出现在 ignored（那会变成"你给的框没生效"的假上屏）。
    assert set(body["ignored_params"]) == {"resolution", "aspect_ratio"}

    submitted = transport.submitted()
    assert submitted["raw"]["inputs"]["value"] == "擦掉画面左侧的行人"
    assert submitted["pos"]["inputs"]["text"] == ["up", 0]
    assert submitted["sink_bboxes"]["inputs"]["value"] == "[]"
    assert submitted["sink_bbox"]["inputs"]["value"] == ""


def test_C2_真路由FLUX3擦除_未给prompt_默认句真进raw_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """端到端判据：用户不填也能擦——默认句必须真的落进 `raw.value`（上采样器输入）。

    ★ 这条**不钉实现位置**（服务层补 or 适配器补都行）：C4.2 若选择「默认句下沉
    适配器」的修法，本用例仍是绿的；C2.2 的服务层断言才需要同步改。
    B4b-1 起 `pos.text` 是上采样器输出连线，产品提示词不再直写那里。
    """
    transport, app = _install_real(tmp_path, monkeypatch)
    response = _post(app, ERASE_ROUTE, _erase_payload())

    assert response.status_code == 201, response.text
    submitted = transport.submitted()
    assert submitted["raw"]["inputs"]["value"] == DEFAULT_ERASE_PROMPT
    assert submitted["pos"]["inputs"]["text"] == ["up", 0]


def test_C3_真路由FLUX3扩图回退轨_回体与提交体如实(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """扩图：res／ratio 被 ignored；扩图路由不发 prompt ⇒ `raw.value` 保持模板里的
    旧扩边指令（不能为空，否则上采样器收到空请求），正向编码接上采样器输出（B4b-1）。

    ★ 扩图产品默认走 SDXL（`sdxl_inpaint_outpaint`）。本用例是
    FLUX3 lane 的回退守卫 ⇒ 先经选路缝显式覆盖回 `flux3_klein_outpaint`，再走真路由。
    """
    monkeypatch.setenv(
        ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES,
        json.dumps({OPERATION_OUTPAINT: OUTPAINT_WORKFLOW_ID}),
    )
    transport, app = _install_real(tmp_path, monkeypatch)
    response = _post(
        app,
        OUTPAINT_ROUTE,
        {
            "image_data_uri": PNG_DATA_URI,
            "resolution": "2K",
            "aspect_ratio": 1024 / 768,
            "filename": "outpainted",
        },
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["applied_params"] == []
    assert set(body["ignored_params"]) == {"resolution", "aspect_ratio"}

    submitted = transport.submitted()
    expected_raw = _workflow_default_raw(OUTPAINT_WORKFLOW_ID)
    assert expected_raw.startswith("Continue the scene beyond the existing image borders")
    assert submitted["raw"]["inputs"]["value"] == expected_raw
    assert submitted["pos"]["inputs"]["text"] == ["up", 0]
    assert submitted["sink_resolution"]["inputs"]["value"] == "1K"
    assert submitted["sink_aspect_ratio"]["inputs"]["value"] == 0.0
    assert "2K" not in json.dumps(submitted, ensure_ascii=False)


def test_C3_真路由FLUX3去背_源图注入_不再走BiRefNet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """去背路由零参数：`ignored_params` 必须空表；提交图是 FLUX3（无 `bg_model`）。"""
    transport, app = _install_real(tmp_path, monkeypatch)
    response = _post(
        app,
        REMOVE_BACKGROUND_ROUTE,
        {"image_path": IMAGE_RELATIVE_PATH, "filename": "no-bg"},
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["applied_params"] == []
    assert body["ignored_params"] == {}

    submitted = transport.submitted()
    assert submitted["load_source"]["inputs"]["image"] == UPLOADED_NAME
    assert "unet" in submitted
    assert "bg_model" not in submitted
    # B4b-1：去背路由不发 prompt ⇒ raw 保持模板里的旧去背指令（不能为空）；
    # 正向编码接上采样器输出。
    expected_raw = _workflow_default_raw(REMOVE_BG_WORKFLOW_ID)
    assert expected_raw.startswith("Remove the background completely")
    assert submitted["raw"]["inputs"]["value"] == expected_raw
    assert submitted["pos"]["inputs"]["text"] == ["up", 0]
    assert submitted["up"]["class_type"] == "TextGenerate"


# ── C4：钉回 IOPaint 的回退路径 ────────────────────────────────────────


def test_C4_覆盖回IOPaint_未给prompt_回体与切轨前一致(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ 本 lane 的红点（C4.2）：用户没给提示词 ⇒ 回退轨的回体必须与切轨前完全一致。

    现状 WIP：服务层无条件把 `DEFAULT_ERASE_PROMPT` 塞进参数，IOPaint 货单又把它
    列为 ignored ⇒ 回体多出一条 `prompt`。这不是用户输入，却以"你没给的东西未生效"
    的形式上屏，同时让回退路径的回体漂移。
    """
    monkeypatch.setenv(
        ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES,
        json.dumps({"erase": IOPAINT_WORKFLOW_ID}),
    )
    manifest = _manifest(IOPAINT_WORKFLOW_ID)
    transport, app = _install_real(tmp_path, monkeypatch)
    response = _post(app, ERASE_ROUTE, _erase_payload(aspect_ratio=1024 / 768))

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["applied_params"] == ["bboxes"]
    assert body["ignored_params"] == {
        "resolution": manifest["ignored_params"]["resolution"],
        "aspect_ratio": manifest["ignored_params"]["aspect_ratio"],
    }
    submitted = transport.submitted()
    for node_id in ("bbox_x1", "bbox_y1", "bbox_x2", "bbox_y2"):
        assert submitted[node_id]["inputs"]["values.a"] == BOX


def test_C4_覆盖回IOPaint_给了prompt_如实报ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """用户真给了提示词 ⇒ IOPaint 不读它，就必须如实上屏（这条是诚实的）。"""
    monkeypatch.setenv(
        ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES,
        json.dumps({"erase": IOPAINT_WORKFLOW_ID}),
    )
    transport, app = _install_real(tmp_path, monkeypatch)
    response = _post(
        app,
        ERASE_ROUTE,
        _erase_payload(prompt="擦掉左边的人", aspect_ratio=1024 / 768),
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["applied_params"] == ["bboxes"]
    assert set(body["ignored_params"]) == {"resolution", "aspect_ratio", "prompt"}
    assert "IOPaint" in body["ignored_params"]["prompt"]
    assert "FLUX3" in body["ignored_params"]["prompt"]
    assert "擦掉左边的人" not in json.dumps(transport.submitted(), ensure_ascii=False)


def test_C4_覆盖回IOPaint_单框四落点_提交体旧口径(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(
        ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES,
        json.dumps({"erase": IOPAINT_WORKFLOW_ID}),
    )
    transport, app = _install_real(tmp_path, monkeypatch)
    response = _post(app, ERASE_ROUTE, _erase_payload(prompt="擦掉左边的人"))
    assert response.status_code == 201, response.text

    submitted = transport.submitted()
    for node_id in ("bbox_x1", "bbox_y1", "bbox_x2", "bbox_y2"):
        assert submitted[node_id]["inputs"]["values.a"] == BOX
    assert submitted["sink_resolution"]["inputs"]["value"] == "1K"
    assert "擦掉左边的人" not in json.dumps(submitted, ensure_ascii=False)


def test_C4_覆盖回IOPaint_多框出网前拒绝(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(
        ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES,
        json.dumps({"erase": IOPAINT_WORKFLOW_ID}),
    )
    transport, app = _install_real(tmp_path, monkeypatch)
    response = _post(
        app,
        ERASE_ROUTE,
        _erase_payload(bboxes=[BOX, SECOND_BOX], prompt="擦掉两块"),
    )

    assert response.status_code == 500, response.text
    body = response.json()
    assert body["ok"] is False
    assert "Image erase failed:" in body["error"]
    assert "1 个框" in body["user_message"]
    assert "云轨" in body["user_message"]
    assert transport.requests == [], "拒绝要在出网之前：零上传、零提交"
