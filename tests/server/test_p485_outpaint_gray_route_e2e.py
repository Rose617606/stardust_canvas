"""P-485 缺口⑤：真灰图 → 真适配器 → 真路由的端到端（route pytest e2e）。

## 这份文件补什么

`tests/canvas/test_outpaint_sdxl_inpaint.py` 钉的是适配器层的「灰底⇒抛错＋不落盘」，
`tests/server/test_media_edit_image_routes.py` 的路由钉用的是**直接抛错的替身**
（看不到灰图真的走到 `_reject_unfilled_outpaint`）。二者之间缺一枪：

    灰图字节 → 真 LocalMediaEditor（真货单/真注入/真 _publish）
             → 真 POST /api/edit/outpaint → 500 三键
             → 占位卡 error / 不建资产 / 不落产品文件

本文件用 `httpx.MockTransport` 冒充 ComfyUI 四跳（零真网、零显卡），
`/view` 回一张 **1536×1536 纯中性灰** PNG；其余全是真的（真路由、真 workdir、
真 `sdxl_inpaint_outpaint` 货单、真 LocalMediaEditor、真画布/资产库）。

## 判据出处

P-485（用户口径）：请求了扩边的方向，成品那条边仍是扩图灰底 ⇒
**失败**，不许产出灰边成品。失败面的三键体、占位卡翻错、不建资产由既有
`_image_edit` 路径承担。
"""

from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from canvas.media_asset_record import MEDIA_EDIT_OUTPUT_SUBDIR
from canvas.media_editor_local import LocalMediaEditor
from engines.comfyui_client import ComfyUIClient
from engines.workflow_library import WorkflowLibrary
from server.routers import media_edit
from server.routers.media_edit import OUTPAINT_ROUTE

# 同一目录的既有现场（真工作区＋真源卡＋真 app）；只借夹具/小助手，不改它。
from test_media_edit_image_routes import (  # noqa: E402
    SOURCE_NODE_ID,
    _placeholders,
    _rel,
    scene,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_DIR = REPO_ROOT / "comfyui-workflows"

PROMPT_ID = "prompt-p485-gray"
UPLOADED_NAME = "uploaded.png"
PRODUCED_FILENAME = "p485_gray_00001_.png"
OUTPUT_FILENAME = "p485-gray-outpaint"

# 与前端 1024×768 源图 ＋ 1:1/1.5x 的目标框同形：产物 1536×1536，
# 左右各 256、上下各 384。四条边都是「请求了扩边」的方向。
OFFSETS = {
    "offset_left": 256,
    "offset_top": 384,
    "offset_right": 256,
    "offset_bottom": 384,
}
PRODUCT_WIDTH = 1536
PRODUCT_HEIGHT = 1536

PNG_DATA_URI = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
    "AAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _gray_product_png() -> bytes:
    """成品替身：整张 0.5 中性灰（`ImagePadForOutpaint` 未回填时的现场色）。"""
    image = Image.new("RGB", (PRODUCT_WIDTH, PRODUCT_HEIGHT), (128, 128, 128))
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


GRAY_BYTES = _gray_product_png()


class _ComfyTransport:
    """ComfyUI 四跳替身；`/view` 固定回灰图。"""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body: Any = None
        if request.content and "json" in request.headers.get("content-type", ""):
            body = json.loads(request.content)
        self.requests.append({"path": path, "body": body, "content": request.content})
        if path == "/upload/image":
            return httpx.Response(
                200, json={"name": UPLOADED_NAME, "subfolder": "", "type": "input"}
            )
        if path == "/prompt":
            return httpx.Response(200, json={"prompt_id": PROMPT_ID})
        if path.startswith("/history/"):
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
        if path == "/view":
            return httpx.Response(200, content=GRAY_BYTES)
        raise AssertionError(f"没摆的 ComfyUI 路径：{path}")

    def submitted_prompt(self) -> dict[str, Any]:
        bodies = [item["body"] for item in self.requests if item["path"] == "/prompt"]
        assert len(bodies) == 1, f"应当恰提交一次，实际 {len(bodies)} 次"
        return bodies[0]["prompt"]

    def viewed(self) -> int:
        return sum(1 for item in self.requests if item["path"] == "/view")


class _AutoCloseEditor:
    """`resolve_media_editor()` 的返回形态：跑完关掉 MockTransport 的客户端。"""

    def __init__(self, editor: LocalMediaEditor, http: httpx.AsyncClient) -> None:
        self._editor = editor
        self._http = http

    async def run(self, job: Any) -> Any:
        try:
            return await self._editor.run(job)
        finally:
            await self._http.aclose()


class _FakeProbe:
    """ffprobe 替身（失败路径通常走不到；摆上防止读宽高时打真命令）。"""

    async def __call__(self, args: Any, *, timeout_ms: Any = None, abort_event: Any = None) -> Any:
        from canvas.ffmpeg_tools import ToolResult

        body = json.dumps(
            {
                "streams": [
                    {"codec_type": "video", "width": PRODUCT_WIDTH, "height": PRODUCT_HEIGHT}
                ],
                "format": {},
            }
        )
        return ToolResult(executable="ffprobe", stdout=body, stderr="", returncode=0)


def _payload() -> dict[str, Any]:
    return {
        "image_data_uri": PNG_DATA_URI,
        "resolution": "2K",
        "aspect_ratio": 1.0,
        "source_node_id": SOURCE_NODE_ID,
        "filename": OUTPUT_FILENAME,
        **OFFSETS,
    }


def test_真灰图_路由500三键_占位卡翻错_不建资产_不落盘(
    scene: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    transport = _ComfyTransport()
    http = httpx.AsyncClient(transport=httpx.MockTransport(transport.handler))
    editor = LocalMediaEditor(
        library=WorkflowLibrary(WORKFLOW_DIR),
        client=ComfyUIClient(base_url="http://comfy.test", http=http),
    )
    monkeypatch.setattr(media_edit, "run_ffprobe", _FakeProbe())
    monkeypatch.setattr(
        media_edit,
        "resolve_media_editor",
        lambda *a, **k: _AutoCloseEditor(editor, http),
    )

    before = scene.canvas()["nodes"][0]
    response = scene.post(OUTPAINT_ROUTE, _payload())

    # ① 路由 500 三键：`user_message` 就是能照着做的那句。
    assert response.status_code == 500, response.text
    body = response.json()
    assert body["ok"] is False
    assert body["error"].startswith("Image outpaint failed: ")
    message = body["user_message"]
    assert "扩图失败" in message
    assert "灰底" in message
    assert "上384px" in message and "下384px" in message
    assert "左256px" in message and "右256px" in message
    assert body["error"] == f"Image outpaint failed: {message}"

    # ② 灰图真的走到了适配器：提交参数带 offsets，`/view` 被取货一次。
    prompt = transport.submitted_prompt()
    assert prompt["pad"]["inputs"] == {
        "image": ["load_source", 0],
        "left": OFFSETS["offset_left"],
        "top": OFFSETS["offset_top"],
        "right": OFFSETS["offset_right"],
        "bottom": OFFSETS["offset_bottom"],
        "feathering": 0,
    }
    assert prompt["composite"]["inputs"]["x"] == OFFSETS["offset_left"]
    assert prompt["composite"]["inputs"]["y"] == OFFSETS["offset_top"]
    assert transport.viewed() == 1

    # ③ 占位卡翻 error，错误文案上卡；它不是资产。
    placeholders = _placeholders(scene)
    assert [node["data"]["status"] for node in placeholders] == ["error"]
    assert placeholders[0]["data"]["errorMessage"] == message
    assert not placeholders[0].get("assetId")

    # ④ 源卡不被覆盖，不建资产、不补血缘。
    canvas = scene.canvas()
    source = next(node for node in canvas["nodes"] if node["id"] == SOURCE_NODE_ID)
    assert source["assetId"] == before["assetId"]
    assert source["data"] == before["data"]
    product_rel = _rel(scene, f"{OUTPUT_FILENAME}.png")
    assert scene.vault.get_by_path(product_rel) is None
    assert scene.rows("SELECT parent_id, role, input_index FROM asset_dependencies") == []

    # ⑤ 产品文件一个字节都不落盘。
    output_dir = scene.workspace / MEDIA_EDIT_OUTPUT_SUBDIR
    assert list(output_dir.glob("*")) == [] if output_dir.exists() else True
    assert not (scene.workspace / product_rel).exists()
