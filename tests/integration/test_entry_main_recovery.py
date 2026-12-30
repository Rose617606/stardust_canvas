"""真入口 `entry.main` 下的恢复编排接线（缺口 #1）。

## 为什么必须走 `entry.main`

`generation_recovery=True` 只在生产入口 `server/entry.py::_run_locked` 的
`create_app(...)` 那一句打开；`create_app` 缺省是 `False`。只在 `entry.main`
装配的接线，走 `create_app` 的用例看不见——因此本用例从 `entry.main` 起服务
（宿主＝本目录 `conftest.py` 的 `server_factory`），断言生产入口在启动时真的
打开恢复编排：两条崩溃遗留都按启动轮判据处置，一次云端请求都不发，
账本与节点都出现对应的本地可观察结果。

## 判据：启动轮处置两条「崩溃遗留」，全部是本地可观察结果

盘面（起服务之前就摆在 `tmp_path` 里）：

| 记录 | 目标节点 | 启动轮该走哪支 | 可观察结果 |
|---|---|---|---|
| `task-it-stale` | `node-stale`，`data.status == "error"`（终态） | 守卫「节点已完成/终态 ⇒ 丢账」 | 账本里**不再有它**；节点保持不动 |
| `task-it-aged`，`attempts == 8` | `node-aged`，`status == "loading"` | 缴械「8 次 ⇒ needs_user_action」 | 账本相位变 `needs_user_action`；节点变 `recoverable_error` ＋ `errorReason=recovery_needs_user_action` |

两条都只走启动轮（`boot_limit` 内），**一次云端请求都不发**——共享夹具默认把
ComfyUI 指向只 accept 不响应的哑服务，若恢复没在本地收口，本用例会超时红。

## 哪一改动会让它变红

把 `entry.main` 的 `generation_recovery=True` 去掉（或恢复不再在 lifespan 启动）⇒
两条记录都不被处置、节点钉在 `loading` ⇒ 本用例红（超时断言里带服务日志尾）。
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

import httpx
import pytest

from canvas.generation_sweep import GENERATION_QUEUE_DIR

pytestmark = pytest.mark.integration

# ★ 阈值与状态文案取**字面量**（不从实现 import）——本用例是契约哨兵：实现把阈值
# 改成别的数，下面的"attempts=8 ⇒ 缴械"必须当场红。8 取自 `engines/generation_recovery_task.py`
# 的 `RECOVERY_NEEDS_ACTION_ATTEMPTS`；相位与错误原因文案取自同模块及 `engines/generation_ledger.py`。
NEEDS_ACTION_ATTEMPT_LIMIT: Final = 8
NODE_STATUS_ERROR: Final = "error"
NODE_STATUS_RECOVERABLE_ERROR: Final = "recoverable_error"
RECOVERY_PHASE_CLOUD_PENDING: Final = "cloud_pending"
RECOVERY_PHASE_NEEDS_USER_ACTION: Final = "needs_user_action"
ERROR_REASON_NEEDS_USER_ACTION: Final = "recovery_needs_user_action"

CANVAS_ROUTE: Final = "/api/canvas"
ACTIVE_LEDGER_RELATIVE: Final = Path(GENERATION_QUEUE_DIR) / "active-generations.json"
SETTLE_TIMEOUT_SECONDS: Final = 30.0
POLL_INTERVAL_SECONDS: Final = 0.1

STALE_TASK_ID: Final = "task-it-stale"
STALE_NODE_ID: Final = "node-stale"
AGED_TASK_ID: Final = "task-it-aged"
AGED_NODE_ID: Final = "node-aged"


def _now_ms() -> int:
    return int(time.time() * 1000)


def _record(*, task_id: str, node_id: str, attempts: int) -> dict[str, Any]:
    """一条合 `is_active_ownership_record` 判据的在途记录（字段缺一格读侧就判 unknown）。"""
    now_ms = _now_ms()
    return {
        "schemaVersion": 2,
        "id": f"image:{task_id}",
        "mediaType": "image",
        "backend": "comfyui",
        "taskId": task_id,
        "placeholderId": node_id,
        "recoveryPhase": RECOVERY_PHASE_CLOUD_PENDING,
        "request": {"prompt": "一朵玫瑰在窗台"},
        "startedAt": now_ms,
        "attempts": attempts,
        "updatedAt": now_ms,
    }


def _node(*, node_id: str, status: str) -> dict[str, Any]:
    return {
        "id": node_id,
        "type": "image",
        "positions": {"workflow": {"x": 0.0, "y": 0.0}},
        "data": {"model_id": "m-1", "status": status},
    }


def _seed_crash_leftovers(workspace: Path) -> None:
    """崩溃后的盘面：两节点画布 ＋ 两条在途记录（一条过时、一条到缴械线）。"""
    ledger_path = workspace / ACTIVE_LEDGER_RELATIVE
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    ledger_path.write_text(
        json.dumps(
            {
                "schemaVersion": 2,
                "records": [
                    _record(
                        task_id=STALE_TASK_ID,
                        node_id=STALE_NODE_ID,
                        attempts=1,
                    ),
                    _record(
                        task_id=AGED_TASK_ID,
                        node_id=AGED_NODE_ID,
                        attempts=NEEDS_ACTION_ATTEMPT_LIMIT,
                    ),
                ],
                "cancelTombstones": [],
                "turnHandoffMarkers": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (workspace / "canvas.json").write_text(
        json.dumps(
            {
                "version": 1,
                "mode": "workflow",
                "nodes": [
                    # 终态节点 ⇒ 启动轮守卫「节点已完成/终态 ⇒ 丢账」。
                    _node(node_id=STALE_NODE_ID, status=NODE_STATUS_ERROR),
                    # 在途节点 ⇒ 缴械支把它翻成可恢复错误卡。
                    _node(node_id=AGED_NODE_ID, status="loading"),
                ],
                "edges": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def _read_active_records(workspace: Path) -> list[dict[str, Any]] | None:
    """读账本；文件正在替换等瞬时读失败回 `None`（调用方继续轮询）。"""
    try:
        payload = json.loads(
            (workspace / ACTIVE_LEDGER_RELATIVE).read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return None
    records = payload.get("records")
    if not isinstance(records, list):
        return None
    return [record for record in records if isinstance(record, dict)]


def _wait_until(
    probe: Callable[[], Any],
    *,
    description: str,
    server: Any,
) -> Any:
    deadline = time.monotonic() + SETTLE_TIMEOUT_SECONDS
    last_value: Any = None
    while time.monotonic() < deadline:
        last_value = probe()
        if last_value:
            return last_value
        time.sleep(POLL_INTERVAL_SECONDS)
    raise AssertionError(
        f"等待「{description}」超时（{SETTLE_TIMEOUT_SECONDS:.0f}s）——"
        "生产入口的恢复编排没有处置盘面上的崩溃遗留？\n"
        f"最后读数：{last_value!r}\n"
        "服务日志尾：\n"
        f"{server.log_tail()}"
    )


def _nodes_by_id(canvas: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        node["id"]: node
        for node in canvas.get("nodes", [])
        if isinstance(node, dict) and isinstance(node.get("id"), str)
    }


def test_真入口启动_恢复编排真实接线_过时记录丢账_缴械记录写回节点(
    server_factory: Any, tmp_path: Path
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    _seed_crash_leftovers(workspace)

    server = server_factory(workspace)  # 起的就是 entry.main 真进程

    def aged_record_settled() -> dict[str, Any] | None:
        records = _read_active_records(workspace)
        if records is None:
            return None
        # 过时那条必须已被摘掉；缴械那条留账并换相位。
        if len(records) != 1:
            return None
        record = records[0]
        if record.get("taskId") != AGED_TASK_ID:
            return None
        if record.get("recoveryPhase") != RECOVERY_PHASE_NEEDS_USER_ACTION:
            return None
        return record

    settled_record = _wait_until(
        aged_record_settled,
        description="账本只剩 needs_user_action 那条（过时记录已丢、缴械记录已标相位）",
        server=server,
    )

    # 每一探都**新建连接**：复用 keep-alive 连接在 Windows 上会撞到
    # `WinError 10054`（服务端关空闲连接与客户端复用同拍）——那是夹具层噪音，
    # 不是产品行为。探针把瞬时传输错误当"还没好"继续轮询。
    def aged_node_settled() -> dict[str, Any] | None:
        try:
            with server.client() as probe:
                response = probe.get(CANVAS_ROUTE)
        except httpx.TransportError:
            return None
        assert response.status_code == 200, response.text
        canvas = response.json()
        node = _nodes_by_id(canvas)[AGED_NODE_ID]
        if node["data"].get("status") != NODE_STATUS_RECOVERABLE_ERROR:
            return None
        return {"node": node, "canvas": canvas}

    settled_canvas = _wait_until(
        aged_node_settled,
        description="缴械记录的节点被写回可恢复错误卡",
        server=server,
    )
    aged_node = settled_canvas["node"]
    canvas = settled_canvas["canvas"]

    # ① 账本：过时那条真被摘掉，缴械那条留账、相位与 attempts 保持不变。
    assert settled_record["id"] == f"image:{AGED_TASK_ID}", settled_record
    assert settled_record["recoveryPhase"] == RECOVERY_PHASE_NEEDS_USER_ACTION, (
        settled_record
    )
    assert settled_record["attempts"] == NEEDS_ACTION_ATTEMPT_LIMIT, settled_record

    # ② 节点：缴械那条被真实画布服务写回（不是只改账本）。
    assert aged_node["data"]["status"] == NODE_STATUS_RECOVERABLE_ERROR, aged_node
    assert aged_node["data"]["errorReason"] == ERROR_REASON_NEEDS_USER_ACTION, aged_node
    assert aged_node["data"]["model_id"] == "m-1", aged_node

    # ③ 过时记录的目标节点不该被恢复路径改写（丢账只清账，不动节点）。
    stale_node = _nodes_by_id(canvas)[STALE_NODE_ID]
    assert stale_node["data"]["status"] == NODE_STATUS_ERROR, stale_node
    assert stale_node["data"]["model_id"] == "m-1", stale_node
