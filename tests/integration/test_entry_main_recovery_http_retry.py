"""E5 续：恢复失败 → 跨重启重试 → 收口——失败面必须留痕、机器码可读。

## 为什么要有这一条

「成功」只证明顺风路；恢复编排真正要扛的是「云端成了、本地取货失败」：
- 引擎把这次失败判成 **可恢复**（`cloud_pending` ＋ `lastFailureDisposition=cloud_transient`），
  账本**不删**、`attempts` 自增，节点变 `recoverable_error` 且带 `errorReason`；
- 下一轮/下次启动**重试**，而不是当成终态放弃。

这条链的每一格在单测里都有假件覆盖（`test_generation_recovery_failures.py` 用
`FakeRecoveryEngine` 的 `mode="transport"`；`test_comfyui_engine_recovery_mode.py`
用 `_FakeClient`），但**没有一条跨重启、走真 HTTP 的串联**。本用例把两次启动串起来：

    启动 #1：`/history` 说 DONE，`/view` 回 500 ⇒ 取货失败，记录留 cloud_pending、节点可恢复
    启动 #2：同一工作区、`/view` 恢复正常 ⇒ 启动轮续跑成功，产物落盘、媒体节点出现、账本清

## 判据

1. 失败面**不静默**：账本里 `lastErrorCode == "download-failed"`、`attempts == 1`、
   相位 `cloud_pending`；节点 `recoverable_error` ＋ `errorReason == "cloud_pending"`
   ＋ 文案含「取货失败」；服务日志有「有意留一条」；
2. 失败面**无副作用**：没有媒体节点、没有落点产物、没有缓存行；`POST /prompt` 计数 0；
3. 重启续跑：账本清空、恰一枚媒体节点 ＋ 一条边、回执清、产物字节与第二次假服务一致、
   资产行与缓存行各恰一份（**不重复物化**）；
4. 两次启动都走真 `entry.main`（日志各有「恢复编排启动轮」）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Final

import httpx
import pytest

from tests.integration.recovery_http_support import (
    HISTORY_MODE_SUCCESS,
    NODE_STATUS_RECOVERABLE_ERROR,
    RECOVERY_PHASE_CLOUD_PENDING,
    VIEW_MODE_FAIL,
    FakeComfyUI,
    active_record,
    canvas_file,
    landed_files,
    media_nodes,
    nodes_by_id,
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
ASSETS_ROUTE: Final = "/api/assets"
TASK_ID: Final = "task-e5-http-retry"
NODE_ID: Final = "node-e5-http-retry"
MODEL_ID: Final = "m-e5"
LANDED_FILENAME: Final = "retried.png"
LANDED_BYTES: Final = b"\x89PNG-e5-retry-after-restart"
ERROR_CODE_DOWNLOAD_FAILED: Final = "download-failed"
ERROR_REASON_CLOUD_PENDING: Final = "cloud_pending"
ATTEMPTS_AFTER_FIRST_ROUND: Final = 1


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


def _canvas_probe(server: Any) -> dict[str, Any]:
    """每一探都新建连接（Windows keep-alive 复用会撞 WinError 10054）。"""
    with server.client() as probe:
        response = probe.get(CANVAS_ROUTE)
    assert response.status_code == 200, response.text
    return response.json()


def test_恢复失败留可恢复账与节点_重启后重试成功_不重提交_不重复物化(
    server_factory: Any, tmp_path: Path
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    _seed_crash_leftover(workspace)

    failing_fake = FakeComfyUI(
        output_bytes=LANDED_BYTES,
        output_filename=LANDED_FILENAME,
        history_mode=HISTORY_MODE_SUCCESS,
        view_status=VIEW_MODE_FAIL,
    )
    try:
        first = server_factory(
            workspace,
            comfyui_base_url=failing_fake.base_url,
            extra_env={"PYTHONIOENCODING": "utf-8"},
        )

        def first_round_settled() -> dict[str, Any] | None:
            records = read_active_records(workspace)
            if records is None or len(records) != 1:
                return None
            record = records[0]
            if record.get("recoveryPhase") != RECOVERY_PHASE_CLOUD_PENDING:
                return None
            if record.get("attempts") != ATTEMPTS_AFTER_FIRST_ROUND:
                return None
            if record.get("lastErrorCode") != ERROR_CODE_DOWNLOAD_FAILED:
                return None
            try:
                canvas = _canvas_probe(first)
            except httpx.TransportError:
                return None
            node = nodes_by_id(canvas).get(NODE_ID)
            if node is None:
                return None
            data = node.get("data") or {}
            if data.get("status") != NODE_STATUS_RECOVERABLE_ERROR:
                return None
            if data.get("errorReason") != ERROR_REASON_CLOUD_PENDING:
                return None
            return {"record": record, "node": node, "canvas": canvas}

        first_round = wait_until(
            first_round_settled,
            description="取货失败后账本留 cloud_pending、节点变可恢复错误",
            server=first,
        )
        record = first_round["record"]
        node = first_round["node"]

        # ① 失败面：机器码/相位/次数/节点文案全部可读，不静默。
        assert record["lastFailureDisposition"] == "cloud_transient", record
        assert node["data"]["status"] == NODE_STATUS_RECOVERABLE_ERROR, node
        assert node["data"]["errorReason"] == ERROR_REASON_CLOUD_PENDING, node
        error_message = str(node["data"].get("errorMessage") or node["data"].get("error") or "")
        assert "取货失败" in error_message, node["data"]
        assert "cloud_transient" in first.log_tail(lines=200), first.log_tail(lines=200)

        # ② 失败面没有副作用：无媒体节点、无落点、无缓存、零重提交。
        canvas = first_round["canvas"]
        assert media_nodes(canvas, placeholder_id=NODE_ID) == [], canvas["nodes"]
        assert landed_files(workspace, TASK_ID) == []
        assert read_cache_row(workspace, TASK_ID) is None
        assert failing_fake.prompt_calls == 0, failing_fake.request_paths
        assert failing_fake.history_calls >= 1, failing_fake.request_paths
        assert failing_fake.view_calls == 1, failing_fake.request_paths
    finally:
        failing_fake.close()

    first.kill()  # 崩溃式终止：重启现场与生产崩溃同一形状

    healthy_fake = FakeComfyUI(
        output_bytes=LANDED_BYTES,
        output_filename=LANDED_FILENAME,
        history_mode=HISTORY_MODE_SUCCESS,
    )
    try:
        second = server_factory(
            workspace,
            comfyui_base_url=healthy_fake.base_url,
            extra_env={"PYTHONIOENCODING": "utf-8"},
        )

        def second_round_settled() -> dict[str, Any] | None:
            records = read_active_records(workspace)
            if records != []:
                return None
            try:
                canvas = _canvas_probe(second)
            except httpx.TransportError:
                return None
            media = media_nodes(canvas, placeholder_id=NODE_ID)
            if media != []:
                return None
            # E96-Ⅴ-8：一次出一个结果 ⇒ 占位卡自己回填成产物卡（不再另起节点）。
            refilled = refilled_node(canvas, placeholder_id=NODE_ID)
            if refilled is None:
                return None
            return {"canvas": canvas, "media_node": refilled}

        second_round = wait_until(
            second_round_settled,
            description="重启后重试成功：账本清、媒体节点落、回执清",
            server=second,
        )
        canvas = second_round["canvas"]
        media_node = second_round["media_node"]
        asset_id = media_node.get("assetId")
        assert isinstance(asset_id, str) and asset_id, media_node

        # ③ 末态：**一张卡**（同 id 原地回填、无派生边）、产物字节就是这一次取回来的。
        assert len(canvas["nodes"]) == 1, canvas["nodes"]
        assert canvas["edges"] == [], canvas["edges"]
        assert media_node["id"] == NODE_ID, media_node

        landed = landed_files(workspace, TASK_ID)
        assert len(landed) == 1, landed
        assert landed[0].read_bytes() == LANDED_BYTES, landed[0]
        relative_posix = landed[0].relative_to(workspace).as_posix()

        with second.client() as client:
            assets_response = client.get(ASSETS_ROUTE)
            assert assets_response.status_code == 200, assets_response.text
            assets = assets_response.json()["assets"]
        matching = [asset for asset in assets if asset.get("id") == asset_id]
        assert len(matching) == 1, assets
        assert matching[0]["path"] == relative_posix, matching[0]
        assert len(assets) == 1, assets  # 不重复入册 / 无孤儿行

        cached = read_cache_row(workspace, TASK_ID)
        assert cached is not None, "重试成功没有写结果缓存"
        assert cached[2]["result"]["prompt_id"] == TASK_ID, cached

        # ④ 重试同样走真 HTTP、同样不重提交。
        assert healthy_fake.prompt_calls == 0, healthy_fake.request_paths
        assert healthy_fake.history_calls >= 1, healthy_fake.request_paths
        assert healthy_fake.view_calls == 1, healthy_fake.request_paths

        # ⑤ 两次启动都是真入口恢复（第二次的启动轮确实读到了第一轮留下的记录）。
        second_log = second.log_tail(lines=200)
        assert "恢复编排启动轮" in second_log, second_log
        assert "在途记录 1 条" in second_log, second_log
    finally:
        healthy_fake.close()
