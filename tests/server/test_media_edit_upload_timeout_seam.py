"""P-43：上传那一跳的**传输异常**——真接缝集成测试（真 app／真路由／真货单／真适配器）。

零真网、零显卡。唯一替身是 ComfyUI 的网络（`httpx.MockTransport`，既有注入点
`ComfyUIClient.http`）。`/upload/image` 直接**抛** `httpx.ReadTimeout`——不是回
500：回 500 是 HTTP 状态错，`ComfyUIClient` 本来就包成 `ComfyUIClientError`；
本测试钉的是**传输层原值穿出**的那一格（`upload_image` 的契约：传输层不包）。

Why 必须走真接缝：单测适配器只能证明"翻成了本族错"，证明不了路由真的把它接住并
按图片编辑族三键出网。`httpx.ReadTimeout` 穿到全局兜底时会变成
`{"code":"INTERNAL_ERROR",...}`——前端 `readFailure` 优先读 `user_message`，
那张体里没有，用户看到的就是一句裸内部错误。本测试把"用户看到什么"钉死。

判据（每条都咬在用户可见面上）：

- 500（这一类**固定 500**，`MediaEditUpstreamError.status_code` 故意不透传）；
- 体**只有** `{ok, error, user_message}` 三键（无 `code`）；
- `error` ＝ `` `${label} failed: ...` ``；
- `user_message` 含"传输入"与超时说明——用户能照着判断是哪一跳挂了；
- 体里**不许**出现全局兜底的 `INTERNAL_ERROR`；
- 传图失败后**不许**再打 `/prompt`（失败即止，不带着空回执继续提交）。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from canvas.media_editor_local import LocalMediaEditor
from canvas.vault import Vault
from engines.comfyui_client import ComfyUIClient
from engines.workflow_library import WorkflowLibrary
from server.app import create_app
from server.routers import media_edit

# 仓库根：本文件在 tests/server/ 里，向上三级。
REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_DIR = REPO_ROOT / "comfyui-workflows"

SOURCE_NODE_ID = "src-node"
IMAGE_RELATIVE_PATH = "media/photo.png"

COMFY_UPLOAD_PATH = "/upload/image"
COMFY_PROMPT_PATH = "/prompt"
TIMEOUT_MESSAGE = "timed out"

IMAGE_EDIT_BODY_KEYS = {"ok", "error", "user_message"}
INTERNAL_ERROR_MARKER = "INTERNAL_ERROR"


class _UploadTimeoutTransport:
    """ComfyUI 替身：上传那一跳**抛读超时**；其余任何一跳都是越界（记下来再炸）。"""

    def __init__(self) -> None:
        self.requests: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.requests.append(path)
        if path == COMFY_UPLOAD_PATH:
            # Why 从 handler 里抛（而不是回 500）：这条用例要复现的是**真网络**上
            # 连接／读超时的表现——`httpx.ReadTimeout` 从 `client.post` 那一跳穿出，
            # `ComfyUIClient.upload_image` 没有 try 包它，直接交给调用方。
            raise httpx.ReadTimeout(TIMEOUT_MESSAGE)
        raise AssertionError(f"传图失败之后不该再出网：{path}")


def _make_app(tmp_path: Path) -> Any:
    """真工作区：先开库 → 摆带真 `assetId` 的源节点 → 再开 app。

    顺序承重（同 `tests/server/test_media_edit_p46_real_manifest_seam.py`）：源节点
    必须带真 `assetId`，否则冷加载的 node-id 迁移会把它改名。
    """
    workspace = tmp_path / "ws"
    media_dir = workspace / "media"
    media_dir.mkdir(parents=True)
    # ★ P-395：源图要先过 `_source_image_size` 的 `PIL.Image.open`（读尺寸落点）；
    # 假字节会当场抛 `UnidentifiedImageError`，测试根本走不到"上传读超时"那一跳。
    # 1×1 真 PNG 足够——本测试只关心传输入，不关心画面内容。
    Image.new("RGB", (1, 1), (0, 0, 0)).save(
        workspace / IMAGE_RELATIVE_PATH, format="PNG"
    )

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
    return app


@pytest.mark.parametrize(
    ("route", "label", "payload"),
    [
        (
            media_edit.REMOVE_BACKGROUND_ROUTE,
            "Image remove background",
            {
                "image_path": IMAGE_RELATIVE_PATH,
                "source_node_id": SOURCE_NODE_ID,
                "filename": "cutout",
            },
        ),
        (
            media_edit.ENHANCE_IMAGE_ROUTE,
            "Image enhance",
            {
                "image_path": IMAGE_RELATIVE_PATH,
                "source_node_id": SOURCE_NODE_ID,
                "filename": "enhanced",
            },
        ),
    ],
)
def test_上传读超时_回图片编辑族三键体(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    route: str,
    label: str,
    payload: dict[str, Any],
) -> None:
    """`/upload/image` 读超时 ⇒ 500 三键体，用户可读句说清"传输入"＋超时说明。

    改坏它（回到 P-43 的现状）：把 `_call` 新加的两支 catch 去掉 ⇒ 读超时穿到
    全局兜底，体变成 `{code:"INTERNAL_ERROR",...}`，键集合与 `error` 前缀同时红。
    """
    transport = _UploadTimeoutTransport()
    http = httpx.AsyncClient(transport=httpx.MockTransport(transport.handler))
    editor = LocalMediaEditor(
        library=WorkflowLibrary(WORKFLOW_DIR),
        client=ComfyUIClient(base_url="http://comfy.test", http=http),
    )
    app = _make_app(tmp_path)
    monkeypatch.setattr(media_edit, "resolve_media_editor", lambda *a, **k: editor)

    try:
        # ★ `raise_server_exceptions=False`：现状（裸 `httpx.ReadTimeout`）会走
        # `create_app` 的全局兜底；本测要看**用户实际收到的那张体**，不是测试
        # 客户端替框架重新抛出的异常。
        with TestClient(app, raise_server_exceptions=False) as client:
            response = client.post(route, json=payload)
    finally:
        asyncio.run(http.aclose())

    assert response.status_code == 500, response.text
    body = response.json()
    assert set(body) == IMAGE_EDIT_BODY_KEYS, f"失败体必须是图片编辑族三键，实收：{body}"
    assert body["ok"] is False
    assert body["error"].startswith(f"{label} failed: "), body["error"]
    assert "传输入" in body["user_message"], body["user_message"]
    assert TIMEOUT_MESSAGE in body["user_message"], body["user_message"]
    assert INTERNAL_ERROR_MARKER not in response.text
    assert COMFY_PROMPT_PATH not in transport.requests, (
        f"传图失败后不许再提交：{transport.requests}"
    )
