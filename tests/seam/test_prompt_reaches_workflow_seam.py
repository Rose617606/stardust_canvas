"""扩图／对口型「提示词真到模型」的**真接缝**（P-318）。

## 为什么单开这一条

P-318 的判据是「填了要有用」。前端把 prompt 写进请求体只是第一半；
后一半是**后端把它送进工作流的那个输入口**。现有覆盖里：

- 扩图的真路由用例（`tests/server/test_media_edit_flux3_all_image.py`）验的是
  **FLUX3 回退轨 + 不带用户提示词**（模板那句不被改写）——**产品默认轨
  `sdxl_inpaint_outpaint` 带用户提示词**这一格没人验；
- 对口型**没有任何真货单接缝**。

⇒ 本文件补这两格：真路由 → 真 `LocalMediaEditor` → 真 `WorkflowLibrary` →
真货单 → 提交给 ComfyUI 的那份 prompt（判据载体）。替身只有 ComfyUI 网络。

## 判据（第 20 条：写清"怎么红"）

- **扩图主格**：请求体带 `prompt` ⇒ 提交体 `["pos"]["inputs"]["text"]` **完整包含**它；
  反格：不带 ⇒ 那一格**不含**哨兵串（是模板那句）。
- **对口型主格**：请求体带 `prompt` ⇒ 提交体 `["140:131"]["inputs"]["prompt"]`
  **完整包含**它；反格：不带 ⇒ 不含哨兵串。

改坏它会怎样：货单 `params.prompt` 的落点被改掉 / 服务层不再把非空 prompt 放进
`params` ⇒ 主格红；服务层把 prompt 钉死成常量 ⇒ 反格红。

## 口径边界

- 扩图／对口型都是「**空串不发键**」（与擦除同口径；**图层拆分是特例，空串也发**）。
- 工作流 id 先断言、再测：产品默认轨变了，本测要**响亮地**提醒换判据落点。

## ★ 为什么本文件**只有扩图**，没有对口型

写过一版对口型接缝，**跑起来在本地轨就被拦下**：

    本地轨 MediaEditLocal._reject_audio_inputs(job)
    → MediaEditUnsupportedError（"本地轨没有音频输入的上传通道"，
      ComfyUIClient 只有 upload_image）

⇒ **对口型的本地执行路径不存在**：`h3_lipsync` 货单在本机形态下**从未被走到**。
P-318 给它加的 `prompt` 在前端与路由层都接通了，但**没有一个能跑到货单的执行体**。
⇒ 此处**不写"对口型提示词到了模型"的接缝**——写出来只能是假的；也不写 `xfail`
掩盖它。事实见问题总表 **P-318 条目**（对口型＝云端形态，云端未实现）。
等云端媒体编辑真做起来，再按同样的形状补一条。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from canvas.media_editor import (
    OPERATION_OUTPAINT,
    OPERATION_SPECS,
    MediaEditResult,
)
from canvas.media_editor_local import LocalMediaEditor
from canvas.vault import Vault
from engines.comfyui_client import ComfyUIClient
from engines.workflow_library import WorkflowLibrary
from server.app import create_app
from server.routers import media_edit
from server.routers.media_edit import OUTPAINT_ROUTE

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_DIR = REPO_ROOT / "comfyui-workflows"

OUTPAINT_WORKFLOW_ID = "sdxl_inpaint_outpaint"
OUTPAINT_PROMPT_NODE_ID = "pos"
OUTPAINT_PROMPT_INPUT = "text"

# 哨兵串刻意不取顺手值：写死常量不可能碰巧对上。
OUTPAINT_SENTINEL = "__p318_outpaint_x7__ 把画面向右延展"
PROMPT_ID = "prompt-seam-p318"
PRODUCED_FILENAME = "seam_00001_.png"
UPLOADED_NAME = "uploaded.png"
PRODUCED_BYTES = b"produced-bytes"

COMFY_UPLOAD_PATH = "/upload/image"
COMFY_PROMPT_PATH = "/prompt"
COMFY_HISTORY_PREFIX = "/history/"
COMFY_VIEW_PATH = "/view"

PNG_DATA_URI = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
    "AAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)

PROBED_WIDTH = 1280
PROBED_HEIGHT = 720


class _ComfyTransport:
    """ComfyUI 替身：`/prompt` 的请求体就是本测的判据载体。"""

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
        bodies = [
            item["body"] for item in self.requests if item["path"] == COMFY_PROMPT_PATH
        ]
        assert len(bodies) == 1, f"应当恰提交一次 ComfyUI 作业，实际 {len(bodies)} 次"
        return bodies[0]["prompt"]


class _FakeProbe:
    """ffprobe 替身：只服务产物宽高那一格（既有注入点）。"""

    async def __call__(
        self, args: Any, *, timeout_ms: Any = None, abort_event: Any = None
    ) -> Any:
        from canvas.ffmpeg_tools import ToolResult

        body = json.dumps(
            {
                "streams": [
                    {"codec_type": "video", "width": PROBED_WIDTH, "height": PROBED_HEIGHT}
                ],
                "format": {},
            }
        )
        return ToolResult(executable="ffprobe", stdout=body, stderr="", returncode=0)


class _AutoCloseEditor:
    """每条请求只跑一次作业；`run` 之后关掉 MockTransport 的 http（同既有夹具）。"""

    def __init__(self, editor: LocalMediaEditor, http: httpx.AsyncClient) -> None:
        self._editor = editor
        self._http = http

    async def run(self, job: Any) -> MediaEditResult:
        try:
            return await self._editor.run(job)
        finally:
            await self._http.aclose()


def _make_app(tmp_path: Path) -> Any:
    workspace = tmp_path / "ws"
    (workspace / "media").mkdir(parents=True)
    # 先开库再开 app（与 p46 真接缝同一顺序）。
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


def _run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, route: str, payload: dict[str, Any]
) -> tuple[int, dict[str, Any] | None]:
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
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        response = client.post(route, json=payload)
    submitted = transport.submitted() if transport.requests else None
    return response.status_code, submitted


# ── 扩图 ─────────────────────────────────────────────────────────────


def test_扩图_带提示词_真路由真货单_提示词落进pos_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = OPERATION_SPECS[OPERATION_OUTPAINT]
    assert spec.local_workflow == OUTPAINT_WORKFLOW_ID, (
        f"产品默认扩图工作流变了（现为 {spec.local_workflow!r}），本测的判据落点要跟着改"
    )

    status, submitted = _run(
        tmp_path,
        monkeypatch,
        OUTPAINT_ROUTE,
        {
            "image_data_uri": PNG_DATA_URI,
            "resolution": "2K",
            "aspect_ratio": 1024 / 768,
            "prompt": OUTPAINT_SENTINEL,
            "filename": "outpainted",
        },
    )

    assert status == 201, f"路由没成：{status}"
    assert submitted is not None, "没有提交给 ComfyUI 的 /prompt 请求，判据载体缺失"
    assert OUTPAINT_PROMPT_NODE_ID in submitted, f"提交体里没有节点 {OUTPAINT_PROMPT_NODE_ID}"
    actual = submitted[OUTPAINT_PROMPT_NODE_ID]["inputs"][OUTPAINT_PROMPT_INPUT]
    assert OUTPAINT_SENTINEL in actual, (
        f"扩图提示词没到模型输入口：期望包含 {OUTPAINT_SENTINEL!r}，实际 {actual!r}"
    )


def test_扩图_不带提示词_pos_text里不出现哨兵串(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    status, submitted = _run(
        tmp_path,
        monkeypatch,
        OUTPAINT_ROUTE,
        {
            "image_data_uri": PNG_DATA_URI,
            "resolution": "2K",
            "aspect_ratio": 1024 / 768,
            "filename": "outpainted",
        },
    )

    assert status == 201, f"路由没成：{status}"
    assert submitted is not None
    actual = submitted[OUTPAINT_PROMPT_NODE_ID]["inputs"][OUTPAINT_PROMPT_INPUT]
    assert OUTPAINT_SENTINEL not in str(actual), (
        f"没传提示词却出现了哨兵串（说明它是写死的）：{actual!r}"
    )
