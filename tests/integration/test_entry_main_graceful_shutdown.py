"""E4：`_app_lifespan` 的**进程退出路径** —— 真入口 `entry.main` 的优雅退出。

## 缺口是什么（班表 E4）

`tests/integration/conftest.py` 的 `ManagedServer.kill()` 是 `Process.kill()`
（Windows = `TerminateProcess`）：**不跑关闭钩子、不跑 lifespan 退场、不落干净退出
标记**。已有全部集成用例都用它收场，所以 `entry.py::_run_locked` 的 `finally`
与 `app.py::_app_lifespan` 的 `finally`（先置关停请求 → 停回执 → 停恢复 → 关执行器
HTTP 客户端 → 复位关停请求 → 关运行时/模型包管理器）**从来没有在真进程里被走过**。
单测那一侧最多用 `with TestClient(app)` 走 lifespan，覆盖不到「uvicorn 收到退出信号
→ 退场 → `uvicorn.run` 返回 → `entry` 的 finally」这一串。

## 怎么优雅退出（本用例新增的最小夹具）

Windows 上 `os.kill(pid, CTRL_BREAK_EVENT)` 要求子进程以 `CREATE_NEW_PROCESS_GROUP`
起（夹具没起），所以走**产品自带的桌面壳退出路径**：`POST /api/internal/shutdown`
（P-129，只认 loopback ＋ `X-Gateway-Nonce`）。它内部 `signal.raise_signal(SIGBREAK)`，
uvicorn 0.54 的 `capture_signals` 覆盖 SIGBREAK ⇒ 置 `should_exit` ⇒ 正常退场。
夹具见 `ManagedServer.request_graceful_shutdown`。

## 盘面：让恢复编排**在飞**时退出

种子：一条 `cloud_pending` 在途记录 ＋ 一个 loading 占位（带回执）。共享夹具默认把
ComfyUI 指向只 accept 不响应的哑服务 ⇒ 启动轮会**卡在 `/history`**。此时发退出请求：

- 若 lifespan 退场真的先 `request_shutdown()` 再 `recovery.stop()`：在飞那一笔被取消、
  **不 settle**，记录保持留在 `cloud_pending`（attempts 已 +1，因为 `mark_attempt` 在
  `finish_workflow` 之前）；
- 若退场根本不跑（回到 `kill()` 那种语义）：记录也留着，但**干净退出标记不会出现**、
  进程退出码不是 0、日志没有 uvicorn 的 lifespan 收尾行——判据 3/4/5 红。

## 判据

1. 进程退出码 **0**（崩溃式终止是 1 / 0xC000013A 一类）；
2. 在飞记录**未被 settle**：仍在账本、相位 `cloud_pending`、`attempts == 1`；
3. 画布没被改写：仍只有占位节点、无媒体节点/边；
4. **lifespan 退场真跑了**：日志含 uvicorn 的 `Waiting for application shutdown.`
   与 `Application shutdown complete.`（后者只在 lifespan 关闭钩子返回后才打印）；
5. **entry 的 finally 真跑了**：`<ws>/.stardust/gateway-shutdown.marker` 存在（`entry.py`
   在 `uvicorn.run` 返回后的 finally 里写），且 `STARDUST_LOG_DIR/run-state.json` 的
   `endedAt` 非空（`mark_clean_exit`，同一 finally）；
6. 关闭口本身走通：日志含 `internal shutdown accepted`。

## 哪一改动会让它变红

- lifespan 退场不再 `recovery.stop()`（或改成先 settle）⇒ 记录面红/超时；
- `entry` 的 finally 不写关停标记或 `mark_clean_exit` ⇒ 判据 5 红；
- 关闭口不再触发 SIGBREAK ⇒ 进程不退出（夹具超时并抛日志尾）；
- `_app_lifespan` 退场被移出 uvicorn lifespan（改挂别处）⇒ 判据 4 或 2 红。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Final

import pytest

from tests.integration.recovery_http_support import (
    active_record,
    canvas_file,
    media_nodes,
    nodes_by_id,
    placeholder_node,
    read_active_records,
    read_canvas_file,
    receipt_of,
    wait_until,
    write_active_records,
    write_canvas_file,
)

pytestmark = pytest.mark.integration

TASK_ID: Final = "task-e4-graceful-exit"
NODE_ID: Final = "node-e4-graceful-exit"
MODEL_ID: Final = "m-e4"
GATEWAY_NONCE: Final = "it-nonce-e4-graceful"
ATTEMPTS_WHILE_IN_FLIGHT: Final = 1
RECOVERY_PHASE_CLOUD_PENDING: Final = "cloud_pending"
SHUTDOWN_MARKER_RELATIVE: Final = Path(".stardust") / "gateway-shutdown.marker"
RUN_STATE_FILE_NAME: Final = "run-state.json"


def _seed_in_flight_recovery(workspace: Path) -> None:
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


def test_优雅退出_恢复在飞时不settle_lifespan退场与finally标记都留下(
    server_factory: Any, tmp_path: Path
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    _seed_in_flight_recovery(workspace)
    log_dir = tmp_path / "logs"
    log_dir.mkdir()

    server = server_factory(
        workspace,
        # 默认哑 ComfyUI：启动轮会卡在 GET /history，正好制造"恢复在飞"。
        extra_env={
            "PYTHONIOENCODING": "utf-8",
            "GATEWAY_NONCE": GATEWAY_NONCE,
            # 崩溃/干净退出标记落在 tmp 里（缺省是用户真实的 %APPDATA%\Stardust\logs，
            # 用具不该往那里写；同时并行用例不会互相覆盖 run-state.json）。
            "STARDUST_LOG_DIR": str(log_dir),
        },
    )

    def recovery_in_flight() -> dict[str, Any] | None:
        records = read_active_records(workspace)
        if records is None or len(records) != 1:
            return None
        record = records[0]
        if record.get("attempts") != ATTEMPTS_WHILE_IN_FLIGHT:
            return None
        if record.get("recoveryPhase") != RECOVERY_PHASE_CLOUD_PENDING:
            return None
        if "恢复编排启动轮" not in server.log_tail(lines=100):
            return None
        return record

    in_flight = wait_until(
        recovery_in_flight,
        description="启动轮已读到记录、引擎已 mark_attempt 并卡在 /history",
        server=server,
    )

    # 经生产关闭口优雅退出（uvicorn should_exit ⇒ lifespan 退场 ⇒ entry finally）。
    exit_code = server.request_graceful_shutdown(nonce=GATEWAY_NONCE)

    # ① 退出码 0：不是 TerminateProcess 那种崩溃收场。
    assert exit_code == 0, (
        f"优雅退出后进程退出码 {exit_code!r}（应为 0）——日志尾：\n"
        f"{server.log_tail(lines=200)}"
    )

    # ② 在飞记录没被 settle：仍在账本、相位/次数就是 in-flight 那一刻的样子。
    records = read_active_records(workspace)
    assert records is not None and len(records) == 1, records
    record = records[0]
    assert record["taskId"] == in_flight["taskId"], record
    assert record["recoveryPhase"] == RECOVERY_PHASE_CLOUD_PENDING, record
    assert record["attempts"] == ATTEMPTS_WHILE_IN_FLIGHT, record

    # ③ 画布没被改写（停恢复那一步不物化、不写回）。进程已退出 ⇒ 读**盘上那一份**
    #    真画布文件（服务最后一次落盘的结果），不再发 HTTP。
    canvas = read_canvas_file(workspace)
    assert media_nodes(canvas, placeholder_id=NODE_ID) == [], canvas["nodes"]
    assert canvas["edges"] == [], canvas["edges"]
    node = nodes_by_id(canvas)[NODE_ID]
    assert node["data"]["status"] == "loading", node
    assert receipt_of(node) is not None, node

    # ④ lifespan 退场真跑了：uvicorn 这两行只在 lifespan shutdown 前后打印。
    log_tail = server.log_tail(lines=400)
    assert "internal shutdown accepted" in log_tail, log_tail
    assert "Waiting for application shutdown." in log_tail, log_tail
    assert "Application shutdown complete." in log_tail, log_tail
    # 恢复编排的启动轮确实起过（不是"没跑到"撞巧）。
    assert "恢复编排启动轮" in log_tail, log_tail

    # ⑤ entry 的 finally 真跑了：关停标记 ＋ 干净退出标记。
    marker_path = workspace / SHUTDOWN_MARKER_RELATIVE
    assert marker_path.is_file(), (
        f"关停标记不在 {marker_path}——entry.py 的 finally 没跑到？日志尾：\n{log_tail}"
    )
    marker = json.loads(marker_path.read_text(encoding="utf-8"))
    assert isinstance(marker.get("writtenAt"), int), marker

    run_state_path = log_dir / RUN_STATE_FILE_NAME
    assert run_state_path.is_file(), list(log_dir.iterdir())
    run_state = json.loads(run_state_path.read_text(encoding="utf-8"))
    assert run_state.get("endedAt"), run_state
    assert run_state.get("startedAt"), run_state
    # 干净退出不该落崩溃记录。
    assert list(log_dir.glob("crash-*.json")) == [], list(log_dir.iterdir())
