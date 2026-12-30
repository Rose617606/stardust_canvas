r"""P-461-B 接缝：`GET /api/canvas/workflows` 的参数视图 → 真工作流库注入。

## 这一条钉的是"视图不是装饰"

路由那一层给出 `paramSchema`（产品层，剥绑定）；执行那一层是 manifest 的绑定
（`115.megapixels`）。本文件把整条链走一遍：

```
路由 → 行尾 paramSchema（无 115 / 无 node / 无 input）
      → 前端按视图选一个值（这里直接取 megapixels）
      → engines.workflow_library.inject（同一份盘、同一份 manifest）
      → 工作流 115.inputs.megapixels 真的变了
```

## 边界

- 越界**不夹取**：16.1 / 0.05 响亮失败，工作流里那一格保持原值。
- 视图里不许出现内部形状：节点 id `115` / `140:` / `ResolutionSelector` / 绑定键。
- 不碰真盘：工作流目录只读；注册表与数据根都指向 `tmp_path`。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from engines.workflow_library import WorkflowLibrary, WorkflowLibraryError
from server.app import create_app

_WORKFLOWS_URL = "/api/canvas/workflows"
_REPO_WORKFLOW_DIR = Path(__file__).resolve().parents[2] / "comfyui-workflows"


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """真工作流目录 + 隔离注册表/数据根（与路由测试同一套隔离旋钮）。"""
    monkeypatch.setenv("COMFYUI_WORKFLOW_DIR", str(_REPO_WORKFLOW_DIR))
    monkeypatch.setenv("STARDUST_PLUGIN_DATA_DIR", str(tmp_path / "plugin-data"))
    monkeypatch.setenv("STARDUST_DATA_DIR", str(tmp_path / "data"))
    app = create_app(tmp_path / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


def _row(client: TestClient, workflow_id: str = "h3_t2v") -> dict[str, Any]:
    body = client.get(_WORKFLOWS_URL).json()
    rows = {row["workflowId"]: row for row in body["workflows"]}
    return rows[workflow_id]


def test_路由视图_真库注入_落_115_megapixels(client: TestClient) -> None:
    row = _row(client)
    view = row["paramSchema"]
    # 视图里选出的值（产品层只认逻辑名 megapixels）。
    megapixels = view["params"]["megapixels"]
    chosen = megapixels["default"]
    assert chosen == 0.4

    library = WorkflowLibrary(root=_REPO_WORKFLOW_DIR)
    workflow = library.load("h3_t2v")
    injected = library.inject(workflow, {"megapixels": chosen})
    assert injected["115"]["inputs"]["megapixels"] == 0.4
    # 同一张工作流里，视图没声明的其它内部输入保持不动。
    assert injected["115"]["inputs"]["aspect_ratio"] == "16:9 (Widescreen)"
    assert injected["115"]["inputs"]["multiple"] == 32


@pytest.mark.parametrize("value", [0.92, 2.07, 16, 0.1])
def test_视图范围内的每个档都能真注入(client: TestClient, value: float) -> None:
    megapixels = _row(client)["paramSchema"]["params"]["megapixels"]
    assert megapixels["min"] <= value <= megapixels["max"]
    library = WorkflowLibrary(root=_REPO_WORKFLOW_DIR)
    workflow = library.load("h3_t2v")
    injected = library.inject(workflow, {"megapixels": value})
    assert injected["115"]["inputs"]["megapixels"] == value


@pytest.mark.parametrize("value", [16.1, 0.05, "abc"])
def test_越界不夹取_原工作流保持原值(client: TestClient, value: Any) -> None:
    library = WorkflowLibrary(root=_REPO_WORKFLOW_DIR)
    workflow = library.load("h3_t2v")
    original = workflow.api["115"]["inputs"]["megapixels"]
    with pytest.raises(WorkflowLibraryError):
        library.inject(workflow, {"megapixels": value})
    # 注入不改动原对象（"拒绝"不是"悄悄改成缺省"）。
    assert workflow.api["115"]["inputs"]["megapixels"] == original == 0.4


def test_视图里没有节点内部形状(client: TestClient) -> None:
    payload = _row(client)["paramSchema"]
    serialized = json.dumps(payload, ensure_ascii=False)
    for forbidden in (
        '"node"',
        '"input"',
        '"spots"',
        '"index"',
        "115",
        "140:",
        "ResolutionSelector",
        "MiniMaxH3",
    ):
        assert forbidden not in serialized, forbidden
    # 参数名与值都是产品层的：逻辑名、档位标签、单位。
    assert list(payload["params"]) == ["aspect_ratio", "megapixels", "seed"]
    assert payload["params"]["megapixels"]["unit"] == "MP"
    assert payload["params"]["aspect_ratio"]["options"][0]["label"] == "1:1"


def test_r2v_同一条链也成立(client: TestClient) -> None:
    row = _row(client, "h3_r2v")
    assert row["paramSchema"]["params"]["megapixels"] == (
        _row(client, "h3_t2v")["paramSchema"]["params"]["megapixels"]
    )
    library = WorkflowLibrary(root=_REPO_WORKFLOW_DIR)
    workflow = library.load("h3_r2v")
    injected = library.inject(workflow, {"megapixels": 2.07})
    assert injected["115"]["inputs"]["megapixels"] == 2.07