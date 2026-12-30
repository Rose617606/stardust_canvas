"""生成路由的坏宽度兜底：两条兜底路径都必须仍回 201，而不是 500。

## 为什么要有这一条

`src/server/routers/generation.py` 的 `_source_card_width_for_offset` 有两级兜底：

- ① `resolve_node_footprint(...).get("width")` 抛错 ⇒ 该类型默认宽；
- ② 宽度不是非 bool 的有限正数 ⇒ 同一处置。

单元层（`tests/server/test_generation_width_fallback.py`）已钉住两条分支和直接调用方；
本件补的是**路由级结果**：坏宽度走进 `POST /api/generate/image`，必须回 **201**
（不是 500），且新任务卡位置仍＝来源卡 x ＋ 该类型默认宽 ＋
`GENERATION_TASK_CARD_GAP_PX`。

## 怎么红（第 20 条）

- 来源卡宽度异常（读宽抛错／宽度为 0）时，生成路由仍须 `201`；
- 若把 `_source_card_width_for_offset` 的 `except` 或“有限正数”判据去掉，异常会从
  `_handle_generate` 的兜底转成 500，或位置退回缺省 (100,100) ⇒ 本用例红。
- 正常宽度路径由既有 `tests/server/test_generate_routes.py` 覆盖，本件不重复。

## 边界

`10**400` 的 `OverflowError` 未覆盖（可达性未证，保持不立号）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from canvas.models import empty_canvas
from canvas.node_size import IMAGE_CARD_DEFAULT_SIZE
from server.app import create_app
from server.routers.generation import GENERATION_TASK_CARD_GAP_PX

IMAGE_URL = "/api/generate/image"
SOURCE_ID = "source-card-width"
SOURCE_X = 2000.0
SOURCE_Y = 1500.0
NORMAL_SOURCE_WIDTH = 350
BAD_SOURCE_WIDTH = 0
CARD_HEIGHT = 100


class _Started:
    """`execute_node` 的替身回执；路由只读 `executionId` 与 `plan`。"""

    async def execute_node(self, node_id: str, session_id: str | None = None) -> dict[str, Any]:
        return {
            "executionId": "exec-width-fallback",
            "noop": False,
            "totalLayers": 1,
            "executableCount": 1,
        }


def _seed_canvas(*, width: int) -> dict[str, Any]:
    canvas = empty_canvas()
    canvas["mode"] = "workflow"
    canvas["nodes"] = [
        {
            "id": SOURCE_ID,
            "type": "image",
            "positions": {"workflow": {"x": SOURCE_X, "y": SOURCE_Y}},
            "size": {"width": width, "height": CARD_HEIGHT},
            "data": {"name": "来源卡"},
        }
    ]
    return canvas


@pytest.fixture
def client(tmp_path: Path, request: pytest.FixtureRequest) -> TestClient:
    width = getattr(request, "param", NORMAL_SOURCE_WIDTH)
    app = create_app(tmp_path / "canvas.json")
    app.state.canvas_group_executor = _Started()
    with TestClient(app) as test_client:
        # 整份保存要带回读面换发的版本凭证（缺凭证一律 409）。
        version = test_client.get("/api/canvas").headers["x-stardust-canvas-version"]
        seeded = test_client.post(
            "/api/canvas",
            json=_seed_canvas(width=width),
            headers={"x-stardust-canvas-base-version": version},
        )
        assert seeded.status_code == 201, seeded.text
        yield test_client


@pytest.mark.parametrize(
    "client,break_read",
    [
        pytest.param(NORMAL_SOURCE_WIDTH, True, id="resolve-raises"),
        pytest.param(BAD_SOURCE_WIDTH, False, id="unusable-width"),
    ],
    indirect=["client"],
)
def test_坏宽度兜底后生成路由仍回201且落位按默认宽(
    client: TestClient,
    break_read: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if break_read:
        def raise_on_read(node: Any, mode: str) -> Any:
            raise RuntimeError("模拟 resolve_node_footprint 抛错")

        monkeypatch.setattr(
            "server.routers.generation.resolve_node_footprint", raise_on_read
        )

    response = client.post(
        IMAGE_URL,
        json={
            "backend": "nano_banana",
            "model_id": "h3_t2v",
            "prompt": "一只猫",
            "filename": "cat.png",
            "source_node_id": SOURCE_ID,
        },
    )
    assert response.status_code == 201, response.text

    node_id = response.json()["nodeId"]
    canvas = client.get("/api/canvas")
    assert canvas.status_code == 200, canvas.text
    node = next(item for item in canvas.json()["nodes"] if item["id"] == node_id)
    position = node["positions"]["workflow"]
    assert position["x"] == (
        SOURCE_X + IMAGE_CARD_DEFAULT_SIZE["width"] + GENERATION_TASK_CARD_GAP_PX
    )
    assert position["y"] == SOURCE_Y
