"""GET /api/canvas 的生成闭环三步（读链三钩子）：**读前脏、读后干净**（端到端行为测试）。

钉的是一件事：这三步的意义是"读的时候顺手治一下"——把脏画布（崩溃遗留）写到盘上，
GET 一次，**响应与磁盘双双干净**。

- 夹具**不装任何东西**：`create_app(canvas_path)` 直接建应用——三步的接线在
  `service.py` 的读路径里，被删掉一步，这里立刻红（"没接就红"的判别用例）。
- 期望值全部是行为断言（三条治愈规则各自的响应形态）：
  消息常量 = `PLACEHOLDER_STALE_ERROR` / `GENERATION_STATE_UNKNOWN_ERROR` /
  治愈规则的 en 文案（`DETERMINISTIC_REJECTION_RULES`）。
- 队列根目录默认在 `~/StardustCanvas`——把 `USERPROFILE` 指到临时目录，
  免得真机上的队列表污染判定；语言判据固定为 en（语言读面是**加载时快照**，
  夹具钉的是那一格，不再清 env）。
"""

import asyncio
import json
import os
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from canvas import placeholder_lifecycle
from canvas.service import Canvas
from server.app import create_app

OLD = "2020-01-01T00:00:00.000Z"

STALE_MESSAGE = "生成已中断（应用已重启）"
UNKNOWN_MESSAGE = (
    "无法确认生成状态。任务标识符已保留。"
    "请在重试前联系技术支持。"
)
HEAL_EN_MESSAGE = (
    "The input media does not meet this model’s requirements. Adjust it and try again."
)


@pytest.fixture
def read_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # Why 把语言钉成 en：heal 的 zh/en 分支由语言读面驱动，而那个读面是
    # **加载时快照**（`USER_LANGUAGE_AT_LOAD` 在模块导入时取一次值）——`setenv`
    # 只在导入前生效，所以直接改快照那一格；真机上的 STARDUST_USER_LANG 会让断言漂，
    # 语言分支必须显式钉住。
    monkeypatch.setattr(placeholder_lifecycle, "USER_LANGUAGE_AT_LOAD", "")
    # Why 重指队列根目录：队列表默认在 homedir 下（~/"StardustCanvas"/.stardust/...），
    # 真机上那份文件会让"谁在跑"的判定不确定。
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    app = create_app(tmp_path / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


def _dirty_canvas() -> dict[str, Any]:
    """崩溃遗留：三张卡各归一步治——expire（占位符）/ sweep-loading / heal。"""
    return {
        "version": 1,
        "mode": "freeform",
        "nodes": [
            {
                "id": "ph1",
                "type": "placeholder",
                "data": {"status": "generating", "createdAt": OLD},
            },
            {
                "id": "img1",
                "type": "image",
                "data": {"status": "loading", "createdAt": OLD},
            },
            {
                "id": "img2",
                "type": "image",
                "data": {
                    "status": "status_unknown",
                    "errorMessage": "media-prepare: bytes exceed limit",
                },
            },
        ],
        "edges": [],
    }


def _seed_dirty(tmp_path: Path) -> dict[str, Any]:
    canvas = _dirty_canvas()
    (tmp_path / "canvas.json").write_text(json.dumps(canvas), encoding="utf-8")
    return canvas


def _disk_canvas(tmp_path: Path) -> dict[str, Any]:
    return json.loads((tmp_path / "canvas.json").read_text(encoding="utf-8"))


def _by_id(canvas: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {node["id"]: node for node in canvas["nodes"]}


def test_读前脏_读后干净_三步各治一张卡(read_client: TestClient, tmp_path: Path):
    _seed_dirty(tmp_path)

    response = read_client.get("/api/canvas")

    assert response.status_code == 200
    healed = _by_id(response.json())
    # expire_stale_placeholders：无主陈旧占位符（无人认领且超宽限窗）→ status_unknown + STALE
    assert healed["ph1"]["data"]["status"] == "status_unknown"
    assert healed["ph1"]["data"]["errorMessage"] == STALE_MESSAGE
    # sweep_stale_loading_slots_on_load：无身份 loading 卡 → status_unknown + STALE
    # （无身份 = active / queue 两份所有权快照都没有认领它）
    assert healed["img1"]["data"]["status"] == "status_unknown"
    assert healed["img1"]["data"]["errorMessage"] == STALE_MESSAGE
    # heal_deterministic_rejection_cards_on_load：确定性拒绝 → error + 规则文案
    # （命中 `DETERMINISTIC_REJECTION_RULES` 的规则即确定性拒绝）
    assert healed["img2"]["data"]["status"] == "error"
    assert healed["img2"]["data"]["errorMessage"] == HEAL_EN_MESSAGE

    # 读前脏、读后干净的另一半：**盘上也是干净的**（三步各自 persist）
    disk = _by_id(_disk_canvas(tmp_path))
    assert disk["ph1"]["data"]["status"] == "status_unknown"
    assert disk["img1"]["data"]["status"] == "status_unknown"
    assert disk["img2"]["data"]["status"] == "error"

    # 第二次 GET 走缓存，同样干净
    second = read_client.get("/api/canvas")
    assert _by_id(second.json())["img2"]["data"]["status"] == "error"


def test_所有权快照_谁在跑_不动(read_client: TestClient, tmp_path: Path):
    # active 账本认领 ph1 与 img1（owners[].nodeIds）——"谁在跑"就不动
    (tmp_path / ".stardust").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".stardust" / "active-generations.json").write_text(
        json.dumps(
            {
                "schemaVersion": 2,
                "records": [
                    {
                        "schemaVersion": 2,
                        "id": "a1",
                        "mediaType": "image",
                        "backend": "b",
                        "taskId": "task-1",
                        "request": {"replace_node_id": "img1"},
                        "placeholderId": "ph1",
                        "startedAt": 1,
                        "updatedAt": 2,
                        "attempts": 1,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    _seed_dirty(tmp_path)

    healed = _by_id(read_client.get("/api/canvas").json())

    assert healed["ph1"]["data"]["status"] == "generating"  # 认领 → 保留
    assert healed["img1"]["data"]["status"] == "loading"
    assert healed["img2"]["data"]["status"] == "error"  # heal 不看所有权，照治


def test_所有权快照_unavailable_保留在途(read_client: TestClient, tmp_path: Path):
    # 快照不可得 → expire / sweep 整体保留在途（fail-closed：读不出所有权
    # 就当有人在跑，宁可少治不可错治）；heal 独立照跑。
    (tmp_path / ".stardust").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".stardust" / "active-generations.json").write_text(
        json.dumps({"schemaVersion": 99, "records": []}), encoding="utf-8"
    )
    _seed_dirty(tmp_path)

    healed = _by_id(read_client.get("/api/canvas").json())

    assert healed["ph1"]["data"]["status"] == "generating"
    assert healed["img1"]["data"]["status"] == "loading"
    assert healed["img2"]["data"]["status"] == "error"


def test_队列所有权_本进程记录_不动(read_client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    home = tmp_path / "home"
    queue_file = home / "StardustCanvas" / ".stardust" / "generation-queue.json"
    queue_file.parent.mkdir(parents=True, exist_ok=True)
    queue_file.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "records": [
                    {
                        "id": "q1",
                        "model": "m",
                        "backend": "b",
                        "mediaType": "image",
                        "source": "canvas",
                        "status": "queued",
                        "placeholderId": "ph1",
                        "workspaceDir": str(tmp_path),
                        "enqueuedAt": 1,
                        "updatedAt": 2,
                        "processId": os.getpid(),
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    _seed_dirty(tmp_path)

    healed = _by_id(read_client.get("/api/canvas").json())

    assert healed["ph1"]["data"]["status"] == "generating"  # 队列认领 → 保留
    assert healed["img1"]["data"]["status"] == "status_unknown"  # 没人认领的 loading 照扫
    assert healed["img2"]["data"]["status"] == "error"


def test_读路径把三步挂进冷加载链(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """判别用例：接线被删，这一条立刻红（不需要等行为测试）。

    钉的是"三步真的挂进了 GET 的冷加载链"——不塞恒等函数假装做了
    （与 ColdLoadHooks 的 None=未接 约定一致）。
    """
    from canvas import service as service_module
    from canvas.cold_load import ColdLoadResult

    captured: dict[str, Any] = {}

    async def spy(parsed: Any, **kwargs: Any) -> ColdLoadResult:
        captured["hooks"] = kwargs.get("hooks")
        return ColdLoadResult(
            canvas=parsed,
            baseline={},
            last_persisted_hash=None,
            cached_canvas_swept_for_sizes=False,
        )

    monkeypatch.setattr(service_module, "cold_load_normalize", spy)
    (tmp_path / "canvas.json").write_text(json.dumps(_dirty_canvas()), encoding="utf-8")

    service = Canvas(tmp_path / "canvas.json")
    asyncio.run(service.get_canvas())

    hooks = captured["hooks"]
    assert hooks is not None
    assert hooks.expire_stale_placeholders is not None
    assert hooks.sweep_stale_loading_slots_on_load is not None
    assert hooks.heal_deterministic_rejection_cards_on_load is not None
