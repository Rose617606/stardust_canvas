"""E5：`/history` 回**终态 error** —— 真 HTTP、真入口 `entry.main`。

## 缺口是什么（pre-split E5 第 2 条）

`FakeComfyUI` 早就支持 `history_mode="error"`（`recovery_http_support.py`），但**没有
任何一条用例用过它**：既有 E5 用例走的是 success（`test_entry_main_recovery_http_e2e`）
与「云端成了、取货失败」（`_http_retry`）。于是「`/history` 的 `status_str="error"` ＋
`execution_error` 这条线上形状」被真引擎判成什么、账本怎么收、节点怎么写回，**一次都
没有被串联证过**——引擎那一侧只有内存假件（`tests/engines/test_comfyui_engine_receipt.py`
的 `_FakeClient`）。

本用例把这一格补上：假 ComfyUI 回 `completed=true` ＋ `status_str="error"` ＋
`execution_error.exception_message`，整条链除「云端回什么」以外全是真件：

    entry.main（真进程）→ lifespan 起真 GenerationRecovery
      → 真账本读到 cloud_pending
        → 真 ComfyUIClient.wait → GET /history/<task>（真 HTTP）
          → `_classify_entry` 判 FAILED（终态，不是"还在跑"）
            → 引擎按 `_OUTCOME_CLEAR` 清账本（终态失败不留账）
              → 恢复执行器把节点写回 `status="error"`

## 判据（一条也不能少）

1. **判成终态**：账本清空（不是留 `cloud_pending`、不是 8 次缴械）；
2. **节点写回**：占位节点 `status == "error"`、`errorMessage` 含云端给的错因；
3. **不误取货**：`GET /view` 计数 **0**（FAILED 那一支不下载它带回的产物）；
4. **不重提交**：`POST /prompt` 计数 0（恢复只查询）；
5. **无成功面残留**：没有媒体节点/边、没有落点产物、没有结果缓存行；
6. **回执保留**：终态失败不清回执（引擎只在成功那一支清）——这是冷启动链的线索；
7. **真入口证据**：服务日志有「恢复编排启动轮」「在途记录 1 条」。

## 哪一改动会让它变红

- `_classify_entry` 把 `completed=true` 当成 DONE（不看 `status_str`）⇒ 会去 `/view`
  取货 ⇒ 判据 3 红、节点变成功面；
- FAILED 那一支改成"留账/可恢复" ⇒ 判据 1 红（账本里还有那条）；
- 恢复执行器在 `record_by_id` 为空时不再写节点 ⇒ 判据 2 红；
- 引擎在失败时清回执 ⇒ 判据 6 红；
- 入口没开 `generation_recovery=True` ⇒ 全红（超时断言带日志尾）。

## 明确未覆盖（需真件，不在本用例）

「ComfyUI 自己重启后 `/history` 是否还保留旧任务」问的是**真 ComfyUI 的持久化行为**
（内存账本重启即空 vs 落盘保留），本仓没有可编排的真 ComfyUI 进程，本地假件只能证明
**本测试如何消费两种形状**，证明不了服务端那一侧。该格标注「需真件」，不在这里造绿灯。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Final

import httpx
import pytest

from tests.integration.recovery_http_support import (
    HISTORY_MODE_ERROR,
    NODE_STATUS_ERROR,
    FakeComfyUI,
    active_record,
    canvas_file,
    landed_files,
    media_nodes,
    nodes_by_id,
    placeholder_node,
    read_active_records,
    read_cache_row,
    receipt_of,
    wait_until,
    write_active_records,
    write_canvas_file,
)

pytestmark = pytest.mark.integration

CANVAS_ROUTE: Final = "/api/canvas"
TASK_ID: Final = "task-e5-http-terminal-error"
NODE_ID: Final = "node-e5-http-terminal-error"
MODEL_ID: Final = "m-e5"
LANDED_BYTES: Final = b"\x89PNG-e5-terminal-error-never-downloaded"

# 假 ComfyUI 在 `execution_error.exception_message` 里给的那句错误文案（常量值与该句完全一致）。
FAKE_EXCEPTION_MESSAGE: Final = "云端跑挂了（用例摆的）"


def _seed_crash_leftover(workspace: Path) -> None:
    """崩溃现场：一个 loading 占位（带回执）＋ 一条 cloud_pending 在途记录。"""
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


def test_真入口_云端终态error_清账本_节点写回错误_不取货不重提交(
    server_factory: Any, tmp_path: Path
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    _seed_crash_leftover(workspace)
    fake = FakeComfyUI(
        output_bytes=LANDED_BYTES,
        history_mode=HISTORY_MODE_ERROR,
    )
    try:
        server = server_factory(
            workspace,
            comfyui_base_url=fake.base_url,
            extra_env={"PYTHONIOENCODING": "utf-8"},
        )

        def terminal_state_settled() -> dict[str, Any] | None:
            records = read_active_records(workspace)
            if records != []:
                return None
            # 每一探都新建连接：Windows 上复用 keep-alive 会撞 WinError 10054
            # （夹具层噪音）——瞬时传输错误当"还没好"继续轮询。
            try:
                with server.client() as probe:
                    response = probe.get(CANVAS_ROUTE)
            except httpx.TransportError:
                return None
            assert response.status_code == 200, response.text
            canvas = response.json()
            node = nodes_by_id(canvas).get(NODE_ID)
            if node is None:
                return None
            data = node.get("data") or {}
            if data.get("status") != NODE_STATUS_ERROR:
                return None
            if FAKE_EXCEPTION_MESSAGE not in str(data.get("errorMessage") or ""):
                return None
            return {"canvas": canvas, "node": node}

        settled = wait_until(
            terminal_state_settled,
            description="账本清空、占位节点写成 error 且带云端错因",
            server=server,
        )
        canvas = settled["canvas"]
        node = settled["node"]

        # ① 终态：账本清空（终态失败不留账）。
        assert read_active_records(workspace) == [], "终态失败后账本里仍有在途记录"

        # ② 节点：真画布服务写回 error ＋ 云端错因（不是 recoverable_error）。
        data = node["data"]
        assert data["status"] == NODE_STATUS_ERROR, data
        assert data["model_id"] == MODEL_ID, data
        error_message = str(data.get("errorMessage") or "")
        assert FAKE_EXCEPTION_MESSAGE in error_message, data
        assert "cloud_pending" not in str(data.get("errorReason") or ""), data

        # ③ 无成功面残留：没有媒体节点/边、没有落点、没有缓存行。
        assert media_nodes(canvas, placeholder_id=NODE_ID) == [], canvas["nodes"]
        assert canvas["edges"] == [], canvas["edges"]
        assert landed_files(workspace, TASK_ID) == []
        assert read_cache_row(workspace, TASK_ID) is None

        # ④ 回执保留：终态失败不清回执（引擎只在成功那一支清）。
        receipt = receipt_of(node)
        assert isinstance(receipt, dict), node
        assert receipt.get("taskId") == TASK_ID, receipt

        # ⑤ HTTP 面：真查询一次（或多次），**零取货、零重提交**。
        assert fake.prompt_calls == 0, (
            f"恢复编排重新提交了任务（POST /prompt 计数 {fake.prompt_calls}）："
            f"{fake.request_paths!r}"
        )
        assert fake.history_calls >= 1, fake.request_paths
        assert fake.view_calls == 0, (
            f"FAILED 分支仍去取货了（GET /view 计数 {fake.view_calls}）——"
            f"派发简报 `:55` 明写「FAILED ⇒ 回失败」，带回的产物不取：{fake.request_paths!r}"
        )

        # ⑥ 真入口证据：这句只有 lifespan 真起恢复、启动轮真读到记录时才出现。
        log_tail = server.log_tail(lines=200)
        assert "恢复编排启动轮" in log_tail, log_tail
        assert "在途记录 1 条" in log_tail, log_tail
    finally:
        fake.close()
