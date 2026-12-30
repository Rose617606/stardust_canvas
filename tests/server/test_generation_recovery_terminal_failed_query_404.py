"""P-166 characterization：终态 FAILED 清账之后，查询口只剩 404（失败详情不可读）。

## 当前行为（钉住，不代表它是对的）

一条在途记录走到**终态失败**（云端口 FAILED）时：

1. `GenerationRecoveryTask.recover_guarded()` 第 7 步调
   `engine.finish_workflow(recovery=True)`；引擎按终态出口
   `ledger.settle(..., keep_record=False)` **清掉在途记录**，并**不写结果缓存**
   （`tests/canvas/recovery_support.FakeRecoveryEngine` 的 `mode="failed"` 按生产出口记账：
   清掉在途记录、节点写 error、不写结果缓存，
   查询口随后读到的就是空账本与空缓存）；
2. 之后 `GET /api/generate/tasks/{task_id}/query`
   （`src/server/routers/generation_task_query.py` 的 `query_generation_task`）：
   缓存未命中 → 账本里没有这条记录 → 落点也没有产物 ⇒ **404 TASK_NOT_FOUND**。

⇒ 失败详情（`cloud_terminal` / `error` / `error_code` / `user_message`）在清账之后
**没有任何读取口**：F 支只消费"记录上已有的终态判词"，而记录已经被恢复链清掉了。
本条 characterization 把这个现状钉住（绿即现状成立）；它不表示产品已经修好。

## 前端消费方（现状）

- `web/src/canvas/generationTaskApi.ts` 只有 list/create 两条口，**没有** query；
  `CanvasView` 也没有失败详情读取。
- 真正的 query 消费方是 `web/src/generationOps/generationOpsApi.ts` 的 `queryTask`，
  调用点 `web/src/generationOps/GenerationOpsPanel.tsx` 的 `handleQueryTask`。
  但面板只渲染 `task_id` / `status` / `asset.paths`（`GenerationOpsPanel.tsx`
  任务查询一节），**不渲染** `error` / `error_code` / `cloud_terminal` / `user_message`；
  404 时只把 `GenerationOpsApiError.message`（即 `task_id 不存在`）当错误文案显示。
  ⇒ 失败详情消费方：**部分（只有状态字，没有详情）**；终态失败被清账后，
  面板读到的就是 404／`task_id 不存在`，标注为缺口。
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from engines.generation_recovery import GenerationRecovery
from server.app import create_app
from server.routers import generation_task_query as query_module
from tests.canvas.recovery_support import (
    FakeRecoveryEngine,
    TASK_ID,
    active_record,
    data_of,
    make_canvas,
)

QUEUE_ROOT_ENV = "STARDUST_DATA_DIR"
NOT_FOUND_USER_MESSAGE_EN = (
    "The upstream generation task was not found. It may have expired or been "
    "cleared; please generate again."
)


def _cache_rows(cache_path: str) -> list[tuple[Any, ...]]:
    """另开一条只读连接读缓存表（被测连接不对外递）。"""
    path = Path(cache_path)
    if not path.exists():
        return []
    connection = sqlite3.connect(path)
    try:
        return list(connection.execute("SELECT cache_key FROM generation_cache"))
    finally:
        connection.close()


async def test_终态失败清账后_查询404_无落点_无缓存行(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """恢复链跑出终态失败 → 账本清／缓存空／无落点 → GET query 是 404。"""
    # 队列根必须在 create_app 之前指进 tmp：缺省是 ~/StardustCanvas（真机全局队列表）。
    monkeypatch.setenv(QUEUE_ROOT_ENV, str(tmp_path / "hub"))
    # 语言缝：默认 env 没设 ⇒ user_language 返回空 ⇒ 回英文句（与 A4 用例族同判据）。
    monkeypatch.setattr(query_module, "user_language", lambda: "")

    app = create_app(tmp_path / "canvas.json")
    service = app.state.canvas_service
    await service.replace_canvas(
        canvas=make_canvas(data={"status": "loading"}), source="internal"
    )

    executor = app.state.canvas_group_executor
    generate_engine = executor.generate_engine
    ledger = generate_engine.ledger
    cache = generate_engine.result_cache
    output_root = Path(generate_engine.output_root)

    # 假引擎按生产终态出口记账（清账、不写缓存）；账本/缓存都是 app 上那一份真件，
    # 查询口读到的就是同两个实例写下的现场。
    fake_engine = FakeRecoveryEngine(
        ledger=ledger,
        cache=cache,
        workspace_dir=tmp_path,
        mode="failed",
    )
    recovery = GenerationRecovery(
        workspace_dir=tmp_path,
        ledger=ledger,
        engine=fake_engine,
        canvas_service=service,
        cache=cache,
        output_root=output_root,
        tick_seconds=None,  # 只手动推一拍，不起后台周期任务
    )

    await ledger.upsert_active_record(active_record(started_at=_now_ms()))
    await recovery.tick()

    # 恢复链处理了这条记录：引擎被调一次，节点被写成 error（记录不是凭空消失）。
    assert fake_engine.poll_count == 1, fake_engine.calls
    assert data_of(await service.get_canvas())["status"] == "error"

    # 终态失败的现场：账本清、缓存无行、落点无产物。
    assert await ledger.read_active_records() == []
    assert cache.lookup(TASK_ID) is None
    assert _cache_rows(cache.cache_path) == []
    assert not (output_root / "output_files" / "comfyui" / TASK_ID).exists()

    # 查询口：记录没了、产物也没了 ⇒ 404 TASK_NOT_FOUND。
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(f"/api/generate/tasks/{TASK_ID}/query")

    assert response.status_code == 404, response.text
    body = response.json()
    assert body == {
        "ok": False,
        "task_id": TASK_ID,
        "error": "task_id 不存在",
        "error_code": "TASK_NOT_FOUND",
        "user_message": NOT_FOUND_USER_MESSAGE_EN,
        "retryable": False,
    }
    # 失败详情在清账后不可读：404 体里没有 F 支那几格。
    assert "cloud_terminal" not in body
    assert body["error_code"] != "cloud.terminal"


def _now_ms() -> int:
    return int(time.time() * 1000)
