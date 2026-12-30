"""图层拆分「提示词真到模型」的**真接缝**测试（P-318）。

## 为什么单开这一条

P-318 的判据是「**填了要有用，不能做摆设**」。前端把提示词写进请求体只是第一半；
**真正决定"有用"的是：后端把它送进工作流的那个输入口**。

本文件把后一半接起来：

```
真路由 POST /api/edit/layer-decompose
  → 真 LocalMediaEditor（不是替身）
  → 真 WorkflowLibrary（仓库里真 comfyui-workflows/ 目录）
  → 真 qwen_image_layered.json ＋ 货单（params.prompt → 节点 "116" 的 "value"）
  → 提交给 ComfyUI 的那份 prompt（判据载体）
```

替身只有一处：**ComfyUI 网络**＝`httpx.MockTransport`（既有注入点）。

## 判据（第 20 条：写清"怎么红"）

- **主格**：请求体带 `prompt` ⇒ 提交体 `["116"]["inputs"]["value"]` **明确包含**它。
- **反格**：请求体不带 `prompt` ⇒ 提交体那一格**不等于**我们的哨兵串
  （证明"不是写死的常量碰巧对上"）。

改坏它会怎样：
- 删掉 manifest 的 `prompt` 映射 ⇒ 主格红（`116.value` 停在默认值）。
- 后端把 prompt 钉死成常量 ⇒ 反格红（不带 prompt 时也出现了哨兵串）。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from canvas.media_editor import OPERATION_LAYER_DECOMPOSE, OPERATION_SPECS
from canvas.media_editor_local import LocalMediaEditor
from canvas.vault import Vault
from engines.comfyui_client import ComfyUIClient
from engines.workflow_library import WorkflowLibrary
from server.app import create_app
from server.routers import media_edit

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_DIR = REPO_ROOT / "comfyui-workflows"

LAYER_DECOMPOSE_ROUTE = "/api/edit/layer-decompose"
EXPECTED_WORKFLOW_ID = "qwen_image_layered"
# 货单 `params.prompt` 的落点：节点 "116" 的输入 "value"。
PROMPT_NODE_ID = "116"
PROMPT_INPUT_NAME = "value"
# 货单 `params.largest_size` 的落点：节点 "82"（ImageScaleToMaxDimension）的
# `largest_size`。工作流文件现值 640——太小 ⇒ 图层补画区放大后发虚（P-314 原因②）。
LARGEST_SIZE_NODE_ID = "82"
LARGEST_SIZE_INPUT_NAME = "largest_size"
WORKFLOW_DEFAULT_LARGEST_SIZE = 640
# 货单 `params.layers` 的落点：节点 "118"（EmptyQwenImageLayeredLatentImage）的
# `layers`。工作流文件现值 2（原图 layers=2，模型出 layers+1 帧）。
LAYERS_NODE_ID = "118"
LAYERS_INPUT_NAME = "layers"
WORKFLOW_DEFAULT_LAYERS = 2

# 哨兵串：**故意不是一个"顺手的值"**，写死常量不可能碰巧对上。
SEAM_PROMPT_SENTINEL = "把背景换成盛夏的海边，礁石上有一只橘猫"

WORKSPACE_SOURCE_NODE_ID = "src-node"
IMAGE_RELATIVE_PATH = "media/photo.png"

PROMPT_ID = "prompt-layer-decompose-seam"
PRODUCED_FILENAME = "layer_00001_.png"
UPLOADED_NAME = "uploaded.png"
COMFY_UPLOAD_PATH = "/upload/image"
COMFY_PROMPT_PATH = "/prompt"
COMFY_HISTORY_PATH_PREFIX = "/history/"
COMFY_VIEW_PATH = "/view"

PNG_DATA_URI = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
    "AAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


class _ComfyTransport:
    """ComfyUI 替身：`/prompt` 的请求体就是本测的判据载体。"""

    def __init__(self, output_count: int = 1) -> None:
        self.output_count = output_count
        self.submitted: list[dict[str, Any]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == COMFY_UPLOAD_PATH:
            return httpx.Response(
                200, json={"name": UPLOADED_NAME, "subfolder": "", "type": "input"}
            )
        if path == COMFY_PROMPT_PATH:
            self.submitted.append(json.loads(request.content))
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
                                        "filename": f"layer_{index:05d}_.png",
                                        "subfolder": "",
                                        "type": "output",
                                    }
                                    for index in range(1, self.output_count + 1)
                                ]
                            }
                        },
                    }
                },
            )
        if path == COMFY_VIEW_PATH:
            return httpx.Response(200, content=b"png-bytes")
        raise AssertionError(f"没摆的 ComfyUI 路径：{path}")


def _make_app(tmp_path: Path) -> Any:
    workspace = tmp_path / "ws"
    (workspace / "media").mkdir(parents=True)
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
    return app


def _run_layer_decompose(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    body: dict[str, Any],
    output_count: int = 1,
) -> tuple[Any, list[dict[str, Any]]]:
    assert OPERATION_SPECS[OPERATION_LAYER_DECOMPOSE].local_workflow == EXPECTED_WORKFLOW_ID, (
        "产品默认工作流变了，本测的判据落点要跟着改"
    )

    transport = _ComfyTransport(output_count)
    http = httpx.AsyncClient(transport=httpx.MockTransport(transport.handler))
    editor = LocalMediaEditor(
        library=WorkflowLibrary(WORKFLOW_DIR),
        client=ComfyUIClient(base_url="http://comfy.test", http=http),
    )
    app = _make_app(tmp_path)
    monkeypatch.setattr(media_edit, "resolve_media_editor", lambda *a, **k: editor)

    try:
        with TestClient(app) as client:
            response = client.post(LAYER_DECOMPOSE_ROUTE, json=body)
    finally:
        asyncio.run(http.aclose())
    return response, transport.submitted


def test_带提示词_真路由真货单_提示词落进工作流输入口(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """主格：请求体带 prompt ⇒ 提交体 `116.value` 明确包含它。"""
    response, submitted = _run_layer_decompose(
        tmp_path,
        monkeypatch,
        {
            "image_path": IMAGE_RELATIVE_PATH,
            "prompt": SEAM_PROMPT_SENTINEL,
            "source_node_id": WORKSPACE_SOURCE_NODE_ID,
            "filename": "layer",
        },
    )

    assert response.status_code == 201, f"路由没成：{response.status_code}"
    assert submitted, "没有提交给 ComfyUI 的 /prompt 请求，判据载体缺失"
    workflow = submitted[0]["prompt"]
    assert PROMPT_NODE_ID in workflow, f"提交体里没有节点 {PROMPT_NODE_ID}"
    actual = workflow[PROMPT_NODE_ID]["inputs"][PROMPT_INPUT_NAME]
    assert SEAM_PROMPT_SENTINEL in actual, (
        f"提示词没到模型输入口：期望包含 {SEAM_PROMPT_SENTINEL!r}，实际 {actual!r}"
    )


def test_不带提示词_后端同样拒绝_不再放空指令进模型(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """E96：绕过前端发空 prompt 也必须 400，不能产出“只有一层”的无效结果。"""
    response, submitted = _run_layer_decompose(
        tmp_path,
        monkeypatch,
        {
            "image_path": IMAGE_RELATIVE_PATH,
            "source_node_id": WORKSPACE_SOURCE_NODE_ID,
            "filename": "layer",
        },
    )

    assert response.status_code == 400, response.text
    assert response.json()["message"] == "prompt should not be empty"
    assert submitted == []


def test_纯空白提示词_后端同样拒绝且不进模型(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """H10：`"   \\n  "` 与缺键同判；trim 后为空不能送到模型。"""
    response, submitted = _run_layer_decompose(
        tmp_path,
        monkeypatch,
        {
            "image_path": IMAGE_RELATIVE_PATH,
            "prompt": "   \n  ",
            "source_node_id": WORKSPACE_SOURCE_NODE_ID,
            "filename": "layer",
        },
    )

    assert response.status_code == 400, response.text
    assert response.json()["message"] == "prompt should not be empty"
    assert submitted == []


# ── P-314：最长边（可调那条）真到工作流 ────────────────────────────────
#
# 判据载体同上一组：提交给 ComfyUI 的 `/prompt` 请求。主格证明"选的档位真落进
# `ImageScaleToMaxDimension.largest_size`"，反格证明"没选时仍是工作流文件的 640
# （不是被适配器偷偷改写成别的值）"。

def test_带最长边_真路由真货单_档位落进工作流输入口(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    response, submitted = _run_layer_decompose(
        tmp_path,
        monkeypatch,
        {
            "image_path": IMAGE_RELATIVE_PATH,
            "prompt": SEAM_PROMPT_SENTINEL,
            "largest_size": 1024,
            "source_node_id": WORKSPACE_SOURCE_NODE_ID,
            "filename": "layer",
        },
    )

    assert response.status_code == 201, f"路由没成：{response.status_code}"
    assert submitted, "没有提交给 ComfyUI 的 /prompt 请求，判据载体缺失"
    workflow = submitted[0]["prompt"]
    actual = workflow[LARGEST_SIZE_NODE_ID]["inputs"][LARGEST_SIZE_INPUT_NAME]
    assert actual == 1024, f"最长边没到模型输入口：期望 1024，实际 {actual!r}"


def test_不带最长边_提交体保持工作流默认值(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """反格：不传 ⇒ 640（工作流文件现值），证明不是把 1024 写死。"""
    response, submitted = _run_layer_decompose(
        tmp_path,
        monkeypatch,
        {
            "image_path": IMAGE_RELATIVE_PATH,
            "prompt": SEAM_PROMPT_SENTINEL,
            "source_node_id": WORKSPACE_SOURCE_NODE_ID,
            "filename": "layer",
        },
    )

    assert response.status_code == 201, f"路由没成：{response.status_code}"
    assert submitted, "没有提交给 ComfyUI 的 /prompt 请求，判据载体缺失"
    workflow = submitted[0]["prompt"]
    actual = workflow[LARGEST_SIZE_NODE_ID]["inputs"][LARGEST_SIZE_INPUT_NAME]
    assert actual == WORKFLOW_DEFAULT_LARGEST_SIZE, (
        f"没传最长边却变成了别的值：{actual!r}"
    )


# ── P-372：图层数真到工作流 ──────────────────────────────
#
# 判据载体同上：提交给 ComfyUI 的 `/prompt` 请求。主格证明"选的层数真落进
# `EmptyQwenImageLayeredLatentImage.layers`"；反格证明"没选时仍是工作流文件的 2
# （不是被适配器偷偷改写成别的值）"。


def test_带图层数_真路由真货单_层数落进工作流输入口(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    response, submitted = _run_layer_decompose(
        tmp_path,
        monkeypatch,
        {
            "image_path": IMAGE_RELATIVE_PATH,
            "prompt": SEAM_PROMPT_SENTINEL,
            "layers": 3,
            "source_node_id": WORKSPACE_SOURCE_NODE_ID,
            "filename": "layer",
        },
    )

    assert response.status_code == 201, f"路由没成：{response.status_code}"
    assert submitted, "没有提交给 ComfyUI 的 /prompt 请求，判据载体缺失"
    workflow = submitted[0]["prompt"]
    actual = workflow[LAYERS_NODE_ID]["inputs"][LAYERS_INPUT_NAME]
    assert actual == 3, f"图层数没到模型输入口：期望 3，实际 {actual!r}"


def test_不带图层数_提交体保持工作流默认值(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """反格：不传 ⇒ 2（工作流文件现值），证明不是把 3 写死。"""
    response, submitted = _run_layer_decompose(
        tmp_path,
        monkeypatch,
        {
            "image_path": IMAGE_RELATIVE_PATH,
            "prompt": SEAM_PROMPT_SENTINEL,
            "source_node_id": WORKSPACE_SOURCE_NODE_ID,
            "filename": "layer",
        },
    )

    assert response.status_code == 201, f"路由没成：{response.status_code}"
    assert submitted, "没有提交给 ComfyUI 的 /prompt 请求，判据载体缺失"
    workflow = submitted[0]["prompt"]
    actual = workflow[LAYERS_NODE_ID]["inputs"][LAYERS_INPUT_NAME]
    assert actual == WORKFLOW_DEFAULT_LAYERS, (
        f"没传图层数却变成了别的值：{actual!r}"
    )


def test_两个产物_只落两张图卡_record与建组不再各写一遍(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """E96 重复节点：API 回 2 个 node_ids 时，画布也只能有这 2 张产物卡。"""
    response, _submitted = _run_layer_decompose(
        tmp_path,
        monkeypatch,
        {
            "image_path": IMAGE_RELATIVE_PATH,
            "prompt": SEAM_PROMPT_SENTINEL,
            "layers": 2,
            "largest_size": 1024,
            "source_node_id": WORKSPACE_SOURCE_NODE_ID,
            "filename": "layer",
        },
        output_count=2,
    )

    assert response.status_code == 201, response.text
    returned_node_ids = set(response.json()["node_ids"])
    assert len(returned_node_ids) == 2
    canvas = json.loads((tmp_path / "ws" / "canvas.json").read_text(encoding="utf-8"))
    product_nodes = [
        node
        for node in canvas["nodes"]
        if node.get("type") == "image" and node.get("id") != WORKSPACE_SOURCE_NODE_ID
    ]
    assert len(product_nodes) == 2
    assert {node["id"] for node in product_nodes} == returned_node_ids
    assert len({node.get("assetId") for node in product_nodes}) == 2
