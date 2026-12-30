"""选路缝（`MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES`）的**真接缝**集成测试。

## 为什么单开这一条

原来的集成条用 `_RecordingLibrary`——它只证明"代码把覆盖后的 id 递给了 `load()`"，
**没有证明**那条 id 真能在工作流库里取到、真货单真能装下这次作业、真路由真会走它。
本文件把这三跳接起来：

```
真路由 POST /api/edit/remove-background
  → 真 LocalMediaEditor（不是替身）
  → 真 WorkflowLibrary（仓库里真 comfyui-workflows/ 目录）
  → 真 qwen_image_outpaint.json ＋ 货单
  → 提交给 ComfyUI 的那份 prompt（判据载体）
```

替身只有两处（都是既有注入点）：**ComfyUI 网络**＝`httpx.MockTransport`；
**ffprobe**＝路由用它回产物宽高。

## 判据

`remove-background` 的产品默认是 `flux3_klein_remove_bg`（`OPERATION_SPECS`，本测试
先把它钉住）。覆盖成 `qwen_image_outpaint` 后，提交体里必须出现**只有后者才有**的
`band_mask`（`ImageColorToMask`），且不出现前者的 `reference_latents`
（`ReferenceMultiLatent`）；同时 `source` 绑定必须落在**货单声明的**
`load_source.image` 上——货单没声明它时键约定会因没有 `.` 而响亮失败，
所以"注入成功"本身就是"真货单被读了"的证据。

★ 修正说明（#35 划掉不删）：原判据写 ~~产品默认 `birefnet_remove_bg`，
覆盖后出现 `unet`（`UNETLoader`）且不出现 `bg_model`~~。全图像 lane 把去背切到
FLUX3 后，两张图的区别不吃 `unet` 了（**都有** `UNETLoader`）；改用更稳的
`reference_latents`／`band_mask` 这一对独有节点。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from canvas.media_editor import OPERATION_REMOVE_BACKGROUND, OPERATION_SPECS
from canvas.media_editor_local import ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES, LocalMediaEditor
from canvas.vault import Vault
from engines.comfyui_client import ComfyUIClient
from engines.workflow_library import WorkflowLibrary
from server.app import create_app
from server.routers import media_edit

# 仓库根：本文件在 tests/server/ 里，向上三级。
REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_DIR = REPO_ROOT / "comfyui-workflows"

REMOVE_BACKGROUND_ROUTE = "/api/edit/remove-background"
PRODUCT_WORKFLOW_ID = "flux3_klein_remove_bg"
OVERRIDE_WORKFLOW_ID = "qwen_image_outpaint"

# 两条工作流各自独有的节点/类名（判据：覆盖有没有真的换掉提交体）。
# ★ 修正说明（#35 划掉不删）：原写 ~~`PRODUCT_ONLY_NODE = "bg_model"`／
# `PRODUCT_ONLY_CLASS = "LoadBackgroundRemovalModel"`／`OVERRIDE_ONLY_NODE = "unet"`~~。
# 产品默认切 FLUX3 后，两张图**都有** `unet`（`UNETLoader`），旧标记不再能区分；
# 改取 `flux3_klein_remove_bg` 独有的 `reference_latents`（`ReferenceMultiLatent`）
# 与 `qwen_image_outpaint` 独有的 `band_mask`（`ImageColorToMask`）。
PRODUCT_ONLY_NODE = "reference_latents"
PRODUCT_ONLY_CLASS = "ReferenceMultiLatent"
OVERRIDE_ONLY_NODE = "band_mask"
OVERRIDE_ONLY_CLASS = "ImageColorToMask"
SOURCE_NODE_ID = "load_source"
SOURCE_INPUT_NAME = "image"

WORKSPACE_SOURCE_NODE_ID = "src-node"
IMAGE_RELATIVE_PATH = "media/photo.png"

PROMPT_ID = "prompt-override-seam"
PRODUCED_FILENAME = "outpaint_00001_.png"
UPLOADED_NAME = "uploaded.png"
COMFY_UPLOAD_PATH = "/upload/image"
COMFY_PROMPT_PATH = "/prompt"
COMFY_HISTORY_PATH_PREFIX = "/history/"
COMFY_VIEW_PATH = "/view"

PROBED_WIDTH = 1280
PROBED_HEIGHT = 720

# 真 1×1 PNG（与既有媒体编辑路由测试同一份夹具）。
PNG_DATA_URI = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
    "AAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


class _ComfyTransport:
    """ComfyUI 替身：`/prompt` 的请求体就是本测的判据载体。"""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        body: Any = None
        if request.content and "json" in request.headers.get("content-type", ""):
            body = json.loads(request.content)
        self.requests.append({"path": request.url.path, "body": body})
        path = request.url.path
        if path == COMFY_UPLOAD_PATH:
            return httpx.Response(
                200, json={"name": UPLOADED_NAME, "subfolder": "", "type": "input"}
            )
        if path == COMFY_PROMPT_PATH:
            return httpx.Response(200, json={"prompt_id": PROMPT_ID})
        if path == f"{COMFY_HISTORY_PATH_PREFIX}{PROMPT_ID}":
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
            return httpx.Response(200, content=b"png-bytes")
        raise AssertionError(f"没摆的 ComfyUI 路径：{path}")


class _FakeProbe:
    """ffprobe 替身：只服务产物宽高那一格（真链路里它是子进程）。"""

    async def __call__(self, args, *, timeout_ms=None, abort_event=None):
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


def _make_app(tmp_path: Path) -> tuple[Any, Vault]:
    """真工作区：先开库 → 摆带真 `assetId` 的源节点 → 再开 app（顺序承重，同 P-46 接缝）。"""
    workspace = tmp_path / "ws"
    media_dir = workspace / "media"
    media_dir.mkdir(parents=True)
    (workspace / IMAGE_RELATIVE_PATH).write_bytes(b"media-bytes")

    vault = Vault(workspace)
    source_row = vault.enroll_asset(str(workspace / IMAGE_RELATIVE_PATH)).record
    assert source_row is not None

    canvas_path = workspace / "canvas.json"
    canvas_path.write_text(
        json.dumps(
            {
                "version": 1,
                "mode": "workflow",
                "nodes": [
                    {
                        "id": WORKSPACE_SOURCE_NODE_ID,
                        "type": "image",
                        "positions": {"workflow": {"x": 0, "y": 0}},
                        "data": {},
                        "assetId": source_row["id"],
                    }
                ],
                "edges": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    app = create_app(canvas_path)
    app.include_router(media_edit.router)
    return app, vault


def test_有效覆盖_真库真货单真路由_提交体换成覆盖工作流(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """覆盖生效的三重证据：换工作流本体、货单落点注入、路由成功回体。

    改坏它：① 把 `_load_workflow` 里的 `resolve_local_workflow` 调用删掉 ⇒ 提交体
    回到 `flux3_klein_remove_bg`（`reference_latents` 出现、`band_mask` 消失）；
    ② 把货单的 `source` 声明删掉 ⇒ 绑定名 `source` 没有 `.`，注入当场失败
    （路由回配置错）。
    """
    assert OPERATION_SPECS[OPERATION_REMOVE_BACKGROUND].local_workflow == PRODUCT_WORKFLOW_ID
    assert OVERRIDE_WORKFLOW_ID != PRODUCT_WORKFLOW_ID, "覆盖 id 必须真的不同，否则判据无效"

    transport = _ComfyTransport()
    http = httpx.AsyncClient(transport=httpx.MockTransport(transport.handler))
    editor = LocalMediaEditor(
        library=WorkflowLibrary(WORKFLOW_DIR),
        client=ComfyUIClient(base_url="http://comfy.test", http=http),
    )
    app, _vault = _make_app(tmp_path)

    monkeypatch.setenv(
        ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES,
        json.dumps({OPERATION_REMOVE_BACKGROUND: OVERRIDE_WORKFLOW_ID}),
    )
    monkeypatch.setattr(media_edit, "run_ffprobe", _FakeProbe())
    monkeypatch.setattr(media_edit, "resolve_media_editor", lambda *a, **k: editor)

    try:
        with TestClient(app) as client:
            response = client.post(
                REMOVE_BACKGROUND_ROUTE,
                json={
                    "image_path": IMAGE_RELATIVE_PATH,
                    "source_node_id": WORKSPACE_SOURCE_NODE_ID,
                    "filename": "outpaint",
                },
            )
    finally:
        asyncio.run(http.aclose())

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["width"] == float(PROBED_WIDTH)
    assert body["height"] == float(PROBED_HEIGHT)

    paths = [item["path"] for item in transport.requests]
    assert paths == [
        COMFY_UPLOAD_PATH,
        COMFY_PROMPT_PATH,
        f"{COMFY_HISTORY_PATH_PREFIX}{PROMPT_ID}",
        COMFY_VIEW_PATH,
    ], "覆盖只换工作流，不许改变四跳网络形状"

    submit = next(
        item for item in transport.requests if item["path"] == COMFY_PROMPT_PATH
    )
    prompt = submit["body"]["prompt"]

    # ① 工作流本体真的换了：只有覆盖目标才有的节点在，产品默认的节点不在。
    assert prompt[OVERRIDE_ONLY_NODE]["class_type"] == OVERRIDE_ONLY_CLASS
    assert PRODUCT_ONLY_NODE not in prompt
    assert PRODUCT_ONLY_CLASS not in json.dumps(prompt, ensure_ascii=False)

    # ② 真货单的落点注入成立：`source` 绑定落在 `load_source.image`。
    assert prompt[SOURCE_NODE_ID]["inputs"][SOURCE_INPUT_NAME] == UPLOADED_NAME
