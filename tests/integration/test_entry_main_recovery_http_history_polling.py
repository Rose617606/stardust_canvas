"""E5：`/history` 先 RUNNING、后 DONE 的**轮询序列** —— 真 HTTP、真入口 `entry.main`。

## 缺口是什么（pre-split E5 第 3 条）

`ComfyUIClient.poll` 的三态判据里，「id **不在**返回体里 ⇒ RUNNING」是恢复编排最常
碰到的一格：崩溃重启时云端任务通常还在跑，第一次查询必然空手。既有 E5 用例的假
ComfyUI 一开口就是终态（success/error），**没有任何一条证明我方在"空手"之后会继续
轮询、而不是把它当成"任务没了"**。引擎单测用 `_FakeClient` 钉过 `wait` 的循环，但
「真 HTTP 往返 + 真轮询间隔 + 真恢复编排」这一串没有串起来过。

本用例让假 ComfyUI 对**同一 prompt_id** 的前 1 次 `/history` 回空体（线上那正是
"还没跑完"的形状），第 2 次起回 success。判据全部落在可观察结果上：

1. **轮询真发生了**：`GET /history/<task>` 恰 **2** 次，其中恰 **1** 次回了空体
   （`running_history_calls == 1`）——若把 RUNNING 误判成终态，第二次查询不会发生；
2. **没有重复提交**：`POST /prompt` 计数 0；
3. **收口正确**：第 2 次终态后账本清空、`GET /view` 恰 1 次、媒体节点与 derivation
   边落画布、结果缓存有行；
4. **查询口同源**：`GET /api/generate/tasks/<task>/query` 200 `succeeded`。

## 哪一改动会让它变红

- `_classify_entry` 把"条目不在"判成 FAILED/DONE（而不是 RUNNING）⇒ 要么去取不存在的
  货（`/view` 计数或超时），要么账本早清 ⇒ 判据 1/3 红；
- `wait` 的 sleep 被删成"立即重试"也不红（只是快），所以本用例不把间隔当判据；
- 恢复编排在 RUNNING 时把记录当成"已完成"丢账 ⇒ 账本被清但画布无媒体节点 ⇒ 红。

## 明确未覆盖（需真件）

「ComfyUI 自身重启后 `/history` 是否保留旧任务」需要真 ComfyUI 进程的持久化行为做
判据（内存账本重启即空 vs 落盘保留），本仓无法在本地构造；本用例只证**我方对
RUNNING/DONE 两种响应的消费**，不替 ComfyUI 的服务端行为作保。该格标注「需真件」。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Final

import httpx
import pytest

from tests.integration.recovery_http_support import (
    FakeComfyUI,
    active_record,
    canvas_file,
    placeholder_node,
    read_active_records,
    read_cache_row,
    refilled_node,
    wait_until,
    write_active_records,
    write_canvas_file,
)

pytestmark = pytest.mark.integration

CANVAS_ROUTE: Final = "/api/canvas"
TASK_QUERY_ROUTE_TEMPLATE: Final = "/api/generate/tasks/{task_id}/query"
TASK_ID: Final = "task-e5-http-polling"
NODE_ID: Final = "node-e5-http-polling"
MODEL_ID: Final = "m-e5"
LANDED_FILENAME: Final = "polled.png"
LANDED_BYTES: Final = b"\x89PNG-e5-running-then-done"
STATUS_SUCCEEDED: Final = "succeeded"

# 第一次 `/history` 空体（RUNNING），第二次起 success ⇒ 恢复编排必须查两次。
EXPECTED_RUNNING_HISTORY_CALLS: Final = 1
EXPECTED_HISTORY_CALLS: Final = 2


def _seed_crash_leftover(workspace: Path) -> None:
    write_active_records(
        workspace,
        [
            active_record(
                task_id=TASK_ID,
                node_id=NODE_ID,
                attempts=0,
                model_id=MODEL_ID,
            )
        ],
    )
    write_canvas_file(
        workspace,
        canvas_file(
            nodes=[placeholder_node(node_id=NODE_ID, task_id=TASK_ID, model_id=MODEL_ID)]
        ),
    )


def test_真入口_history先RUNNING后DONE_真轮询两次_收口成功不重提交(
    server_factory: Any, tmp_path: Path
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    _seed_crash_leftover(workspace)
    fake = FakeComfyUI(
        output_bytes=LANDED_BYTES,
        output_filename=LANDED_FILENAME,
        running_polls=EXPECTED_RUNNING_HISTORY_CALLS,
    )
    try:
        server = server_factory(
            workspace,
            comfyui_base_url=fake.base_url,
            extra_env={"PYTHONIOENCODING": "utf-8"},
        )

        def recovered() -> dict[str, Any] | None:
            records = read_active_records(workspace)
            if records != []:
                return None
            try:
                with server.client() as probe:
                    response = probe.get(CANVAS_ROUTE)
            except httpx.TransportError:
                return None
            assert response.status_code == 200, response.text
            canvas = response.json()
            # E96-Ⅴ-8：一次出一个结果 ⇒ 占位卡自己回填成产物卡。
            refilled = refilled_node(canvas, placeholder_id=NODE_ID)
            if refilled is None:
                return None
            return {"canvas": canvas, "media_node": refilled}

        # 轮询间隔是产线值 5s（`ComfyUIClient` 缺省）；一次 RUNNING 再多等一拍，
        # 所以给 90s——这不是等待故障，是等**真实测出来**的第二次查询。
        settled = wait_until(
            recovered,
            description="一次 RUNNING 之后第二次 /history 终态、恢复收口完成",
            server=server,
            timeout_seconds=90.0,
        )
        canvas = settled["canvas"]
        media_node = settled["media_node"]
        asset_id = media_node.get("assetId")
        assert isinstance(asset_id, str) and asset_id, media_node

        # ① 轮询序列：恰两次查询，恰一次空体（RUNNING）。第一次就判终态的实现在这里红。
        assert fake.running_history_calls == EXPECTED_RUNNING_HISTORY_CALLS, (
            f"假服务的空体 /history 被消费了 {fake.running_history_calls} 次（应为 "
            f"{EXPECTED_RUNNING_HISTORY_CALLS}）——请求序列：{fake.request_paths!r}"
        )
        assert fake.history_calls == EXPECTED_HISTORY_CALLS, (
            f"/history 共查了 {fake.history_calls} 次（应为 {EXPECTED_HISTORY_CALLS}："
            f"一次 RUNNING ＋ 一次 DONE）——请求序列：{fake.request_paths!r}"
        )

        # ② 不重提交、真取货恰一次。
        assert fake.prompt_calls == 0, fake.request_paths
        assert fake.view_calls == 1, fake.request_paths

        # ③ 收口：账本空、**一张卡**（占位卡原地回填、无派生边）、缓存有行。
        assert read_active_records(workspace) == []
        assert len(canvas["nodes"]) == 1, canvas["nodes"]
        assert canvas["edges"] == [], canvas["edges"]
        assert media_node["id"] == NODE_ID, media_node
        cached = read_cache_row(workspace, TASK_ID)
        assert cached is not None, "DONE 收口没有写结果缓存"

        # ④ 查询口同源：200 succeeded。
        with server.client() as client:
            query_response = client.get(TASK_QUERY_ROUTE_TEMPLATE.format(task_id=TASK_ID))
        assert query_response.status_code == 200, query_response.text
        body = query_response.json()
        assert body["ok"] is True, body
        assert body["status"] == STATUS_SUCCEEDED, body
        assert body["result"]["prompt_id"] == TASK_ID, body

        # ⑤ 真入口证据。
        log_tail = server.log_tail(lines=200)
        assert "恢复编排启动轮" in log_tail, log_tail
        assert "在途记录 1 条" in log_tail, log_tail
    finally:
        fake.close()
