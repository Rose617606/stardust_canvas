"""流程库导出图：每条随包工作流都答得出「模型输入」与「标量输入」（契约哨兵）。

## 为什么要有这一条

前端 `web/src/comfyui/workflowProfile.ts` 的「要什么 / 能调什么 / 产出什么」全部从
`GET /api/comfyui/workflows/{id}/export` 的提交格式图里解析：

- 模型输入：入参值是非空字符串且以模型后缀结尾（`workflowProfile.ts` 的
  `MODEL_FILE_SUFFIXES`，本文件的白名单与它同源，见下方常量注释）；
- 标量参数：`inputs` 里的 string / number / boolean；**模型文件名不算标量**
  （否则模型路径自己就满足了第二条判据，两条判据退化成一条）。

后端若把导出形状换掉（不再是 `{"<节点id>": {"class_type", "inputs"}}`），前端不会报错，
只会静默答“没有”——页面三问答空。本件只钉**图里有没有可解析的东西**，
**不抄前端解析规则**（两套实现互相印证＝假绿）。

## 怎么红（第 20 条）

对 `comfyui-workflows/` 里**真实存在**的随包工作流（枚举，不写死一两条）：

1. `GET /api/comfyui/workflows/{id}/export` 必须 200，且体是提交格式图；
2. 图中至少一处模型输入（后缀白名单见 `MODEL_SUFFIXES`）；
3. 图中至少一处标量输入（string / number / boolean）；
4. 任一工作流解析不到图／缺上述任一种 ⇒ 消息里点名**哪个工作流、缺哪种形状**。

## 两个来源

- 路由：`src/server/routers/comfyui_workflows.py` 的 `export_workflow_route`；
- 后缀白名单：`web/src/comfyui/workflowProfile.ts` 的 `MODEL_SUFFIXES`
  （`.safetensors` / `.ckpt` / `.pt` / `.pth` / `.bin` / `.gguf` / `.sft` / `.onnx`）。

## 边界

真 `create_app` ＋ `COMFYUI_WORKFLOW_DIR` 指向随包目录；不 mock 路由，不 import 引擎。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from server.app import create_app

PROJECT_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_DIR = PROJECT_ROOT / "comfyui-workflows"
WORKFLOW_DIR_ENV = "COMFYUI_WORKFLOW_DIR"
EXPORT_URL = "/api/comfyui/workflows/{workflow_id}/export"

# 与 `web/src/comfyui/workflowProfile.ts` 的 `MODEL_FILE_SUFFIXES` 同源（测试不 import TS）。
# 顺序无关；比较时统一 lower()。
MODEL_SUFFIXES: tuple[str, ...] = (
    ".safetensors",
    ".ckpt",
    ".pt",
    ".pth",
    ".bin",
    ".gguf",
    ".sft",
    ".onnx",
)


def _bundled_workflow_ids() -> list[str]:
    """随包目录里的工作流 id（排除 `.manifest.json` 货单）。"""
    ids = sorted(
        path.stem
        for path in WORKFLOW_DIR.glob("*.json")
        if not path.name.endswith(".manifest.json")
    )
    assert ids, f"随包工作流目录里没有 .json 工作流：{WORKFLOW_DIR}"
    return ids


def _graph_shape_errors(workflow_id: str, graph: Any) -> list[str]:
    """逐节点核提交格式形状；返回错误描述（空＝形状成立）。"""
    if not isinstance(graph, dict) or not graph:
        return [f"{workflow_id}: 导出体不是非空节点对象（{type(graph).__name__}）"]
    errors: list[str] = []
    for node_id, node in graph.items():
        if not isinstance(node, dict):
            errors.append(f"{workflow_id}: 节点 {node_id!r} 不是对象")
            continue
        if not isinstance(node.get("class_type"), str) or node["class_type"] == "":
            errors.append(f"{workflow_id}: 节点 {node_id!r} 缺非空 class_type")
        if not isinstance(node.get("inputs"), dict):
            errors.append(f"{workflow_id}: 节点 {node_id!r} 缺 inputs 对象")
    return errors


def _has_model_input(graph: dict[str, Any]) -> bool:
    for node in graph.values():
        inputs = node.get("inputs") if isinstance(node, dict) else None
        if not isinstance(inputs, dict):
            continue
        for value in inputs.values():
            if isinstance(value, str) and value.lower().endswith(MODEL_SUFFIXES):
                return True
    return False


def _has_scalar_input(graph: dict[str, Any]) -> bool:
    """至少一处非模型文件的标量输入；模型路径不重复算作“可调项”。"""
    for node in graph.values():
        inputs = node.get("inputs") if isinstance(node, dict) else None
        if not isinstance(inputs, dict):
            continue
        for value in inputs.values():
            if isinstance(value, str) and value.lower().endswith(MODEL_SUFFIXES):
                continue
            if isinstance(value, (str, int, float, bool)):
                return True
    return False


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv(WORKFLOW_DIR_ENV, str(WORKFLOW_DIR))
    app = create_app(tmp_path / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


def test_每条随包工作流的导出图都有模型输入与标量输入(client: TestClient) -> None:
    """枚举全部随包工作流；缺形状的逐条点名，不静默跳过。"""
    bad_status: list[str] = []
    bad_json: list[str] = []
    shape_errors: list[str] = []
    missing_model: list[str] = []
    missing_scalar: list[str] = []

    for workflow_id in _bundled_workflow_ids():
        response = client.get(EXPORT_URL.format(workflow_id=workflow_id))
        if response.status_code != 200:
            bad_status.append(
                f"{workflow_id}: 导出路由不是 200，实际 {response.status_code}：{response.text}"
            )
            continue
        try:
            graph = response.json()
        except ValueError as error:
            bad_json.append(f"{workflow_id}: 导出体不是合法 JSON（{error}）")
            continue
        errors = _graph_shape_errors(workflow_id, graph)
        if errors:
            shape_errors.extend(errors)
            continue
        if not _has_model_input(graph):
            missing_model.append(workflow_id)
        if not _has_scalar_input(graph):
            missing_scalar.append(workflow_id)

    assert not bad_status, "导出路由失败：\n" + "\n".join(bad_status)
    assert not bad_json, "导出体不是 JSON：\n" + "\n".join(bad_json)
    assert not shape_errors, "导出图形状不对：\n" + "\n".join(shape_errors)
    assert not missing_model, (
        "以下工作流的导出图里没有模型输入（前端会答“没有模型”）：\n"
        + "\n".join(f"  - {workflow_id}" for workflow_id in missing_model)
    )
    assert not missing_scalar, (
        "以下工作流的导出图里没有标量输入（前端会答“0 项可调”）：\n"
        + "\n".join(f"  - {workflow_id}" for workflow_id in missing_scalar)
    )
