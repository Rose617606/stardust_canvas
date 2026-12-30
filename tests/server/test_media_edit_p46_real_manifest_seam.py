"""P-75：P-46 真接缝集成测试 —— 真货单 ＋ 真工作流库 ＋ 真适配器 ＋ 真路由。

零真网、零显卡。替身只有两处（都是既有注入点）：

- **ComfyUI 网络**：`httpx.MockTransport`（`ComfyUIClient.http`）；
- **ffprobe**：路由用它回产物宽高（`server.routers.media_edit.run_ffprobe`）。

另用既有依赖注入点 `server.routers.media_edit.resolve_media_editor` 把**真**
`LocalMediaEditor` 送进路由——**不是替身**：工作流库、货单解析、注入、提交、取货
全跑真实现，只有出网那一跳被 MockTransport 接住。

Why 固化：P-53 的 E599 复核用一次性实验证明过「路由 `bboxes` → 适配器 `bbox` →
货单四个落点」这条缝（E 盘 `experiments/p46_real_manifest_route.py`）；实验不入库，
货单／适配器／路由任何一处漂了都不会有人再跑。本文件把那条缝钉成每次 pytest 都跑的
一格——**判据是提交给 ComfyUI 的那份 prompt**，不是回体的 201。

★ 这里**不**手搓 manifest：`WorkflowLibrary` 直接读仓库里的
`comfyui-workflows/flux3_klein_erase.manifest.json`（擦除的产品默认轨）。
货单把 `bboxes`／`bbox`／`resolution`／`aspect_ratio` 声明为 `ignored_params`，
真消费的只有 `prompt`，所以框与分辨率**都不许**碰提交图：`pos.text` 拿提示词，
四个 `sink_*` 死端节点保持模板原值。

★ #35（划掉不删）：~~`iopaint_erase.manifest.json`，
四个 `bbox_*` 落点各拿整框~~——擦除的产品默认轨是 FLUX3 无框纯指令版，
判据是「`applied == ["prompt"]`、框不注入、resolution 仍 ignored」；
IOPaint 四落点那条口径由 `tests/canvas/test_media_editor_local.py` 的两条选路缝
覆盖用例继续钉住。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from canvas.media_editor import DEFAULT_ERASE_PROMPT
from canvas.media_editor_local import LocalMediaEditor
from canvas.vault import Vault
from engines.comfyui_client import ComfyUIClient
from engines.workflow_library import WorkflowLibrary
from server.app import create_app
from server.routers import media_edit

# 仓库根：本文件在 tests/server/ 里，向上三级。
REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_DIR = REPO_ROOT / "comfyui-workflows"

ERASE_ROUTE = "/api/edit/erase"
SOURCE_NODE_ID = "src-node"
IMAGE_RELATIVE_PATH = "media/photo.png"

PROMPT_ID = "prompt-p46"
PRODUCED_FILENAME = "erased_00001_.png"
COMFY_UPLOAD_PATH = "/upload/image"
COMFY_PROMPT_PATH = "/prompt"
COMFY_HISTORY_PATH_PREFIX = "/history/"
COMFY_VIEW_PATH = "/view"
SINK_RESOLUTION_NODE = "sink_resolution"
SINK_RESOLUTION_UNCHANGED = "1K"
SINK_BBOXES_NODE = "sink_bboxes"
SINK_BBOXES_UNCHANGED = "[]"
SINK_BBOX_NODE = "sink_bbox"
SINK_BBOX_UNCHANGED = ""
SINK_ASPECT_RATIO_NODE = "sink_aspect_ratio"
SINK_ASPECT_RATIO_UNCHANGED = 0.0
# B4b-1：产品提示词的新落点（上采样器输入）；pos.text 是上采样器输出连线。
PROMPT_NODE = "raw"
PROMPT_INPUT = "value"
POS_NODE = "pos"
POS_TEXT_LINK = ["up", 0]
# IOPaint 轨的四个框落点——FLUX3 无框版**不该有**这些节点（框不注入）。
BOX_SPOT_NODE_IDS = ("bbox_x1", "bbox_y1", "bbox_x2", "bbox_y2")
BOX = {"x1": 10, "y1": 20, "x2": 30, "y2": 40}
IGNORED_PARAM_NAME = "resolution"
IGNORED_BBOXES_NAME = "bboxes"
IGNORED_PARAM_VALUE = "2K"

# 真 1×1 PNG（与既有媒体编辑路由测试同一份夹具；擦除不需要解码画面）。
PNG_DATA_URI = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
    "AAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)

PROBED_WIDTH = 1280
PROBED_HEIGHT = 720


class _ComfyTransport:
    """ComfyUI 替身：记下每个请求，按路径回最小可用的响应。

    ★ `/prompt` 的请求体就是本测的**判据载体**——四个落点有没有拿到框、`sink_resolution`
    有没有被 ignored 参数污染，都从它上面读。
    """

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
                200, json={"name": "uploaded.png", "subfolder": "", "type": "input"}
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
    """真工作区：先开库 → 摆带真 `assetId` 的源节点 → 再开 app。

    顺序承重（同 `tests/server/test_media_edit_image_routes.py` 的 `scene` fixture）：
    源节点必须带真 `assetId`，否则冷加载的 node-id 迁移会把它改名。
    """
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
                        "id": SOURCE_NODE_ID,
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


def test_擦除单框_真货单提示词生效_框与分辨率如实ignored不注入(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """单框擦除（FLUX3 默认轨）：201／`applied_params == ["prompt"]`／框与分辨率如实 ignored
    且**不注入**提交图（`raw.value` 是默认句，`sink_*` 四个死端保持模板原值）。

    ★ #35（划掉不删）：~~`…真货单四落点拿到框_ignored
    分辨率不注入`~~、~~`applied_params == ["bboxes"]`＋四个 `bbox_*` 落点拿到整框~~——
    产品默认擦除是 `flux3_klein_erase`（无框纯指令版）⇒ 框被货单 ignored、真消费的是
    `prompt`；IOPaint 四落点那条口径由 `test_media_editor_local.py` 的选路缝覆盖用例钉住。

    改坏它：把货单里 `resolution`／`bboxes` 从 `ignored_params` 搬回 `params`（`1K` 被改
    成 `2K`／框节点被注入），或服务层不再补默认句（`raw.value` 变空）——提交体与回体
    当场变，各条断言各自红。
    """
    transport = _ComfyTransport()
    http = httpx.AsyncClient(transport=httpx.MockTransport(transport.handler))
    comfy = ComfyUIClient(base_url="http://comfy.test", http=http)
    editor = LocalMediaEditor(
        library=WorkflowLibrary(WORKFLOW_DIR),
        client=comfy,
    )
    app, _vault = _make_app(tmp_path)

    monkeypatch.setattr(media_edit, "run_ffprobe", _FakeProbe())
    monkeypatch.setattr(media_edit, "resolve_media_editor", lambda *a, **k: editor)

    try:
        with TestClient(app) as client:
            response = client.post(
                ERASE_ROUTE,
                json={
                    "image_data_uri": PNG_DATA_URI,
                    "bboxes": [BOX],
                    "resolution": IGNORED_PARAM_VALUE,
                    "source_node_id": SOURCE_NODE_ID,
                    "filename": "erased",
                },
            )
    finally:
        asyncio.run(http.aclose())

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["ok"] is True
    # 真消费的是提示词（未给 ⇒ 服务层补默认句）；框与分辨率只收下、不上屏成"生效"。
    assert body["applied_params"] == ["prompt"]
    assert body["ignored_params"][IGNORED_PARAM_NAME]
    assert body["ignored_params"][IGNORED_BBOXES_NAME]
    assert body["width"] == float(PROBED_WIDTH)
    assert body["height"] == float(PROBED_HEIGHT)

    submit = next(
        item for item in transport.requests if item["path"] == COMFY_PROMPT_PATH
    )
    prompt = submit["body"]["prompt"]
    assert prompt[PROMPT_NODE]["inputs"][PROMPT_INPUT] == DEFAULT_ERASE_PROMPT, (
        "FLUX3 无框版靠提示词描述擦除目标：未给 prompt 时必须落默认句（raw.value）"
    )
    assert prompt[POS_NODE]["inputs"]["text"] == POS_TEXT_LINK, (
        "pos.text 必须接上采样器输出，不许被注入写成字面量"
    )
    for node_id in BOX_SPOT_NODE_IDS:
        assert node_id not in prompt, f"框不注入：FLUX3 图里不该出现 {node_id}"
    # 死端节点保持模板原值：写进去＝对用户谎称"框/分辨率生效了"。
    assert prompt[SINK_BBOXES_NODE]["inputs"]["value"] == SINK_BBOXES_UNCHANGED
    assert prompt[SINK_BBOX_NODE]["inputs"]["value"] == SINK_BBOX_UNCHANGED
    assert prompt[SINK_RESOLUTION_NODE]["inputs"]["value"] == SINK_RESOLUTION_UNCHANGED
    assert prompt[SINK_ASPECT_RATIO_NODE]["inputs"]["value"] == SINK_ASPECT_RATIO_UNCHANGED
    # 框值与分辨率设置值一个都不许出现在提交图里。
    prompt_text = json.dumps(prompt, ensure_ascii=False)
    assert json.dumps([BOX], ensure_ascii=False) not in prompt_text
    assert IGNORED_PARAM_VALUE not in prompt_text


def test_擦除单框_网络只走四跳_不多打(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """真接缝的另一半：上传 → 提交 → 查历史 → 取货，**没有第五种路径**。

    改坏它：适配器／客户端多出一次出网（例如重复上传、真去探别的端点）⇒ 这里红。
    """
    transport = _ComfyTransport()
    http = httpx.AsyncClient(transport=httpx.MockTransport(transport.handler))
    editor = LocalMediaEditor(
        library=WorkflowLibrary(WORKFLOW_DIR),
        client=ComfyUIClient(base_url="http://comfy.test", http=http),
    )
    app, _vault = _make_app(tmp_path)

    monkeypatch.setattr(media_edit, "run_ffprobe", _FakeProbe())
    monkeypatch.setattr(media_edit, "resolve_media_editor", lambda *a, **k: editor)

    try:
        with TestClient(app) as client:
            response = client.post(
                ERASE_ROUTE,
                json={
                    "image_data_uri": PNG_DATA_URI,
                    "bboxes": [BOX],
                    # 路由的必填值（入参契约）；本地轨按货单声明**忽略**它。
                    "resolution": IGNORED_PARAM_VALUE,
                    "source_node_id": SOURCE_NODE_ID,
                    "filename": "erased",
                },
            )
    finally:
        asyncio.run(http.aclose())

    assert response.status_code == 201, response.text
    paths = [item["path"] for item in transport.requests]
    # ★ P-81：钉**精确序列**（条数＋次序）。旧写法只认"后面每跳属于两类"，
    # 重复 /history 或 /view 仍绿；这里多一跳、换次序都当场红。
    assert paths == [
        COMFY_UPLOAD_PATH,
        COMFY_PROMPT_PATH,
        f"{COMFY_HISTORY_PATH_PREFIX}{PROMPT_ID}",
        COMFY_VIEW_PATH,
    ]
