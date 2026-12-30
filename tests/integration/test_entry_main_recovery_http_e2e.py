"""E5：跨重启恢复走**真 ComfyUI HTTP**（`/history` ＋ `/view`）——真入口 `entry.main`。

## 缺口是什么（班表 E5 ／ pre-split 报告项 3）

恢复编排的第 7 支是「云端已经跑完、本地还没收口」：`GenerationRecoveryTask` 调
`engine.finish_workflow(recovery=True)` → `ComfyUIClient.wait`（`GET /history/<id>`）
→ `download`（`GET /view`）→ 落盘 → 物化 → 缓存 → 清账。既有恢复用例（boot /
failures / orchestration）与引擎恢复模式用例**全部**把 client 换成内存假件
（`tests/canvas/recovery_support.py` 的 `FakeRecoveryEngine`、
`tests/engines/test_comfyui_engine_receipt.py` 的 `_FakeClient`）——所以
「真实 HTTP 形状对不对」「跨重启后真引擎还能不能取件」从来没有被一条用例串起来过。
pre-split 遗留的这两问——真 HTTP 的应答形状、跨重启后真引擎取件——
在下面这条用例里都落成断言，内存假件不再参与任何一格。

本用例补这一格：假 ComfyUI 是一个**会回话**的 HTTP 服务（`FakeComfyUI`），
从 `entry.main` 真子进程经 `COMFYUI_BASE_URL` 连过来。整条链上除「云端回什么」以外
全是真件：真 uvicorn、真 lifespan、真 `GenerationRecovery`、真 `ComfyUIClient`、
真落盘、真 `CanvasMaterializer`、真 vault、真结果缓存、真画布服务。

## 判据（一条也不能少）

1. **没有重提交**：假服务 `POST /prompt` 计数 **0**（恢复只查询、不重发，重提交会重复计费）；
2. **真查询＋真取货**：`/history/<task>` 至少 1 次、`/view` 恰 1 次；
3. **产物真落盘**：`<ws>/output_files/comfyui/<task>/<digest>/<filename>` 字节与假服务
   发出的完全一致；
4. **真物化**：画布上占位节点 ＋ 一枚媒体节点、一条 `derivation` 边、回执已清、
   `assetId` 指回资产行；资产行 `path` 就是产物的工作区相对 POSIX 路径；
5. **真收口**：账本清空、结果缓存有这一行；`GET /api/generate/tasks/<task>/query`
   200 `succeeded`，`result.outputs` / `asset.path` 与盘上那份同源；
6. **真入口**：服务日志里有「恢复编排启动轮：在途记录 1 条」——这句只在
   `entry.main` 传 `generation_recovery=True` 且 lifespan 真起恢复时才会出现。

## 哪一改动会让它变红

- `entry.main` 不再传 `generation_recovery=True` ⇒ 账本不清、画布不动 ⇒ 超时红；
- 恢复路径误走 `submit_workflow` / 重提交 ⇒ `prompt_calls != 0`；
- `/history` 的解析与真 HTTP 形状分岔（状态三态、outputs 展平）⇒ 超时或产物缺失；
- `/view` 取货/落盘/物化任一跳断 ⇒ 产物或画布面红；
- 清账/清回执漏掉 ⇒ 账本/回执面红。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Final

import httpx
import pytest

from tests.integration.recovery_http_support import (
    FakeComfyUI,
    active_record,
    landed_files,
    placeholder_node,
    read_active_records,
    read_cache_row,
    refilled_node,
    wait_until,
    write_active_records,
    write_canvas_file,
    canvas_file,
)

pytestmark = pytest.mark.integration

CANVAS_ROUTE: Final = "/api/canvas"
ASSETS_ROUTE: Final = "/api/assets"
TASK_QUERY_ROUTE_TEMPLATE: Final = "/api/generate/tasks/{task_id}/query"
TASK_ID: Final = "task-e5-http-success"
NODE_ID: Final = "node-e5-http-success"
MODEL_ID: Final = "m-e5"
LANDED_FILENAME: Final = "recovered.png"
LANDED_BYTES: Final = b"\x89PNG-e5-real-http-recovery"
STATUS_SUCCEEDED: Final = "succeeded"


def _seed_crash_leftover(workspace: Path) -> None:
    """崩溃现场：一个 loading 占位（带回执）＋ 一条 cloud_pending 在途记录，无落点产物。"""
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


def test_真入口跨重启恢复_经真HTTP查询与取货_不重提交_画布与查询与资产三面同源(
    server_factory: Any, tmp_path: Path
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    _seed_crash_leftover(workspace)
    fake = FakeComfyUI(
        output_bytes=LANDED_BYTES, output_filename=LANDED_FILENAME
    )
    try:
        server = server_factory(
            workspace,
            comfyui_base_url=fake.base_url,
            # 子进程 stdout 默认按系统 cp936 写，而 `log_tail` 按 UTF-8 读；
            # 不锁 UTF-8 的话中文日志会成乱码，断言就变成"看编码"而不是"看行为"。
            extra_env={"PYTHONIOENCODING": "utf-8"},
        )

        def recovery_settled() -> dict[str, Any] | None:
            records = read_active_records(workspace)
            if records != []:
                return None
            # 每一探都**新建连接**：Windows 上复用 keep-alive 会撞 WinError 10054
            # （夹具层噪音）——瞬时传输错误当"还没好"继续轮询。
            try:
                with server.client() as probe:
                    response = probe.get(CANVAS_ROUTE)
            except httpx.TransportError:
                return None
            assert response.status_code == 200, response.text
            canvas = response.json()
            # E96-Ⅴ-8：一次出一个结果 ⇒ 占位卡自己回填成产物卡（不再另起节点）。
            refilled = refilled_node(canvas, placeholder_id=NODE_ID)
            if refilled is None:
                return None
            return {"canvas": canvas, "media_node": refilled}

        settled = wait_until(
            recovery_settled,
            description="账本清空、占位卡已原地回填、回执已清",
            server=server,
        )
        canvas = settled["canvas"]
        media_node = settled["media_node"]
        asset_id = media_node.get("assetId")
        assert isinstance(asset_id, str) and asset_id, media_node

        # ① 画布面：**一张卡**（同 id 原地回填）、没有派生边。
        assert len(canvas["nodes"]) == 1, canvas["nodes"]
        assert canvas["edges"] == [], canvas["edges"]
        assert media_node["id"] == NODE_ID, media_node

        # ② 产物面：真 HTTP 取货落到生产模板路径，字节与假服务发出的完全一致。
        landed = landed_files(workspace, TASK_ID)
        assert len(landed) == 1, landed
        landed_path = landed[0]
        assert landed_path.name == LANDED_FILENAME, landed_path
        assert landed_path.read_bytes() == LANDED_BYTES, landed_path
        relative_posix = landed_path.relative_to(workspace).as_posix()

        # ③ 查询面：恢复写缓存 → A4 200 succeeded；产物清单就是盘上那一份。
        with server.client() as client:
            query_response = client.get(TASK_QUERY_ROUTE_TEMPLATE.format(task_id=TASK_ID))
            assert query_response.status_code == 200, query_response.text
            body = query_response.json()
            assets_response = client.get(ASSETS_ROUTE)
            assert assets_response.status_code == 200, assets_response.text
            assets = assets_response.json()["assets"]

        assert body["ok"] is True, body
        assert body["task_id"] == TASK_ID, body
        assert body["status"] == STATUS_SUCCEEDED, body
        assert body["result"]["prompt_id"] == TASK_ID, body
        assert body["result"]["outputs"] == [str(landed_path)], body
        assert body["asset"]["path"] == str(landed_path), body
        assert body["asset"]["paths"] == [str(landed_path)], body

        # ④ 资产面：节点那条 assetId 在资产库里有行，path 就是产物相对路径。
        matching = [asset for asset in assets if asset.get("id") == asset_id]
        assert len(matching) == 1, assets
        assert matching[0]["path"] == relative_posix, matching[0]
        assert matching[0]["type"] == "image", matching[0]

        # ⑤ 缓存面：恢复写下的那一行在（查询口走了缓存）。
        cached = read_cache_row(workspace, TASK_ID)
        assert cached is not None, "恢复成功没有写结果缓存（generation-cache.sqlite 无行）"
        hit_count, cached_request, cached_response = cached
        assert hit_count >= 1, cached
        assert cached_request["replace_node_id"] == NODE_ID, cached_request
        assert cached_response["result"]["outputs"] == [str(landed_path)], cached_response

        # ⑥ HTTP 面：真查询、真取货、**零重提交**。
        assert fake.prompt_calls == 0, (
            f"恢复编排重新提交了任务（POST /prompt 计数 {fake.prompt_calls}）——"
            f"设计 §3 明写「不重提交，避免重复计费」；请求序列：{fake.request_paths!r}"
        )
        assert fake.history_calls >= 1, fake.request_paths
        assert fake.view_calls == 1, fake.request_paths

        # ⑦ 真入口证据：这句日志只在 entry.main 开恢复且 lifespan 真起服务时出现。
        log_tail = server.log_tail(lines=200)
        assert "恢复编排启动轮" in log_tail, log_tail
        assert "在途记录 1 条" in log_tail, log_tail
    finally:
        fake.close()
