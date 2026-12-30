"""★ T-6 集成用例：坏 manifest 的真路径错误体（审查记录 2026-10-07 B-5 的效果裁判）。

## 场景（B-5 报告点名的可达实例）

工作流库里一个**损坏的 manifest**（如半截写入）→ save-as/copy 整条路抛——
`_copy_manifest_if_present` 里的裸 `json.loads`（`comfyui_workflows.py` 的同名函数）就是
被点名的那一格。修复前：Starlette 裸 500 纯文本；修复后（B-5 全局兜底）：**任何
逃出路由 catch 的异常**都必须回 `{code, message}` JSON。

## 断言（契约级，不赌哪一层接住）

坏 manifest 之后这条路的失败体**必须是结构化 JSON**（content-type + 字符串
`code`）——无论它是被路由级 catch 接住（error_response）还是漏到全局兜底
（INTERNAL_ERROR），两者都是 B-5 契约要求的形状；**唯一不接受的是纯文本**。

## 形状（写测试前逐一核过）

- 库文件：`<id>.json` 提交格式（每节点一个非空 `class_type`，`workflow_library.py` 的 `_require_submission_format`）；
- 画布绑定节点：`type="file"` ＋ `data.pluginId="comfyui"` ＋ `data.currentWorkflowId`
  （`_resolve_bound_node` 的三格闸，`src/server/routers/comfyui_workflows.py` 的 `_resolve_bound_node`）；
- 路由：`POST /api/comfyui/workflows/save-node-workflow`，`{mode:"save_as", name, source_node_id}`。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration

SAVE_NODE_WORKFLOW_URL = "/api/comfyui/workflows/save-node-workflow"
WORKFLOW_ID = "it-badmanifest"
CANVAS_URL = "/api/canvas"


def _seed_library_with_corrupt_manifest(library_dir: Path) -> None:
    library_dir.mkdir(parents=True, exist_ok=True)
    (library_dir / f"{WORKFLOW_ID}.json").write_text(
        json.dumps({"1": {"class_type": "ITProbe", "inputs": {}}}),
        encoding="utf-8",
    )
    (library_dir / f"{WORKFLOW_ID}.manifest.json").write_text(
        "{ 这不是合法 JSON —— 模拟半截写入", encoding="utf-8"
    )


def _bound_canvas() -> dict:
    return {
        "version": 1,
        "mode": "workflow",
        "nodes": [
            {
                "id": "f1",
                "type": "file",
                "positions": {"workflow": {"x": 0, "y": 0}},
                "data": {
                    "name": "绑定卡",
                    "pluginId": "comfyui",
                    "currentWorkflowId": WORKFLOW_ID,
                },
            }
        ],
        "edges": [],
    }


def test_坏manifest_save_as_失败体必须是结构化JSON(server_factory, tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    library = tmp_path / "library"
    _seed_library_with_corrupt_manifest(library)
    server = server_factory(workspace, extra_env={"COMFYUI_WORKFLOW_DIR": str(library)})

    with server.client() as client:
        # 整份保存要带回版本凭证（我方延伸，裁定 #18／#21①）：缺凭证一律拒。
        version = client.get(CANVAS_URL).headers["x-stardust-canvas-version"]
        saved = client.post(
            CANVAS_URL, json=_bound_canvas(), headers={"x-stardust-canvas-base-version": version}
        )
        assert saved.status_code == 201, f"绑定卡保存失败：{saved.status_code} {saved.text}"

        response = client.post(
            SAVE_NODE_WORKFLOW_URL,
            json={"mode": "save_as", "name": "it-copy1", "source_node_id": "f1"},
        )

    # 契约级断言：失败可以（4xx/5xx 都行），但**不许是裸文本**
    assert response.status_code >= 400, (
        f"坏 manifest 居然没失败？（{response.status_code}）{response.text[:200]}"
    )
    content_type = response.headers.get("content-type", "")
    assert "application/json" in content_type, (
        f"失败体不是 JSON（B-5 回归）：content-type={content_type!r}，"
        f"body={response.text[:200]!r}"
    )
    body = response.json()
    assert isinstance(body.get("code"), str) and body["code"], (
        f"结构化错误体缺 code：{body!r}"
    )
