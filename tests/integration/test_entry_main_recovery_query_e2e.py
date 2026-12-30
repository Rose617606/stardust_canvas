"""真入口下的「恢复成功 → 结果缓存 → GET 查询 200」串联（缺口 #5，2026-10-22）。

## 缺口是什么

`pre-split` 报告缺口 #5：恢复成功时写结果缓存（`comfyui_engine.py` 的
`_attach_result_cache`／`GenerationRecoveryTask._attach_cache`）与 A4 查询口读缓存
（`generation_task_query.py` 的 `read_cached_success`）**各自都有测试**，但没有一条
「恢复成功 → `GET /api/generate/tasks/{task_id}/query` 得 200」的串联用例。
两件各自绿、接线断了照样全绿——这正是本用例要堵的那一格。

## 为什么走「落点已有产物」这一支（零云端请求）

恢复编排的第 6 支（`GenerationRecoveryTask._finish_from_landed`）是**生产路径**：
盘上 `<落点根>/output_files/comfyui/<task_id>/...` 已有产物 ⇒ 不重下载、直接物化
回画布、写结果缓存、清账本、清回执。它不发任何 HTTP——所以本用例不需要给 ComfyUI
搭假上游（`server_factory` 默认那个只 accept 不响应的哑服务一次都不会被用到），
整条链上除了「云端取件」以外全是真件：

    entry.main（真进程）
      → lifespan 起 GenerationRecovery（真调度器）
        → 启动轮读真账本（<ws>/.stardust/active-generations.json）
          → 落点产物支：真 CanvasMaterializer（真 vault ＋ 真画布服务）
            → 真 GenerationResultCache（<ws>/.stardust/generation-cache.sqlite）
              → 清真账本、清节点回执
    → GET /api/generate/tasks/<task_id>/query（真路由，缓存命中）
    → GET /api/canvas（真画布服务）
    → GET /api/assets（真资产库）

## 判据（三面内容必须指同一份文件）

1. **查询面**：200 ＋ `succeeded` ＋ `result.outputs` / `asset.path` / `asset.paths`
   都等于盘上那份产物；
2. **画布面**：200 ＋ **同一张占位卡**（E96-Ⅴ-8 起单结果回原卡：`assetId` 非空、
   `generationTaskReceipt` 已清、没有派生边、画布上只有它一张卡）；
3. **资产面**：`GET /api/assets` 里 `assetId` 那一行的 `path` 正是产物的
   **工作区相对 POSIX 路径**（三者指向同一份文件）；账本文件里 `records` 为空。

## 哪一改动会让它变红

- 恢复不再写缓存 ⇒ 查询会退回「扫落点」那一支。**本用例仍可能绿**（落点还在）——
  这是产品既有的兜底，不是本用例的判据；要单独钉「缓存那一跳」的是
  `test_generation_task_query_routes.py` 的缓存用例（此处不重复）。
- 恢复不物化 / 不清回执 ⇒ 画布面红；
- 查询口的缓存形状与恢复写入的形状分岔（键名、prompt_id 自证）⇒ 查询面红；
- 入口没开 `generation_recovery=True` ⇒ 启动轮什么都不做，三面全红（超时断言带日志尾）。
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

import httpx
import pytest

from canvas.generation_sweep import GENERATION_QUEUE_DIR

pytestmark = pytest.mark.integration

CANVAS_ROUTE: Final = "/api/canvas"
ASSETS_ROUTE: Final = "/api/assets"
TASK_QUERY_ROUTE_TEMPLATE: Final = "/api/generate/tasks/{task_id}/query"
ACTIVE_LEDGER_RELATIVE: Final = Path(GENERATION_QUEUE_DIR) / "active-generations.json"
CACHE_DB_RELATIVE: Final = Path(GENERATION_QUEUE_DIR) / "generation-cache.sqlite"
OUTPUT_TREE_RELATIVE: Final = (
    Path("output_files") / "comfyui"
)  # 与 comfyui_engine 的落点模板同形

SETTLE_TIMEOUT_SECONDS: Final = 30.0
POLL_INTERVAL_SECONDS: Final = 0.1

TASK_ID: Final = "task-e3-recovery-success"
NODE_ID: Final = "node-e3-target"
DIGEST_SEGMENT: Final = "digest-e3"
LANDED_FILENAME: Final = "recovered.png"
LANDED_BYTES: Final = b"\x89PNG-e3-recovery-e2e"
MODEL_ID: Final = "m-1"
RECOVERY_PHASE_CLOUD_PENDING: Final = "cloud_pending"
PLACEHOLDER_STATUS_LOADING: Final = "loading"
NODE_TYPE_IMAGE: Final = "image"
STATUS_SUCCEEDED: Final = "succeeded"


def _now_ms() -> int:
    return int(time.time() * 1000)


def _receipt() -> dict[str, Any]:
    return {
        "taskId": TASK_ID,
        "backend": "comfyui",
        "mediaType": "image",
        "submittedAt": _now_ms(),
    }


def _record() -> dict[str, Any]:
    """一条合 `is_active_ownership_record` 判据的在途记录（字段缺一格读侧就判 unknown）。"""
    now_ms = _now_ms()
    return {
        "schemaVersion": 2,
        "id": f"image:{TASK_ID}",
        "mediaType": "image",
        "backend": "comfyui",
        "taskId": TASK_ID,
        "placeholderId": NODE_ID,
        "recoveryPhase": RECOVERY_PHASE_CLOUD_PENDING,
        "request": {
            "backend": "comfyui",
            "model_id": MODEL_ID,
            "prompt": "一只灰猫趴在窗台上",
            "replace_node_id": NODE_ID,
        },
        "startedAt": now_ms,
        "attempts": 0,
        "updatedAt": now_ms,
    }


def _landed_path(workspace: Path) -> Path:
    return (
        workspace
        / OUTPUT_TREE_RELATIVE
        / TASK_ID
        / DIGEST_SEGMENT
        / LANDED_FILENAME
    )


def _seed_crash_leftover(workspace: Path) -> Path:
    """崩溃后的盘面：一个在途节点 ＋ 一条在途记录 ＋ 一份已落盘产物。"""
    ledger_path = workspace / ACTIVE_LEDGER_RELATIVE
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    ledger_path.write_text(
        json.dumps(
            {
                "schemaVersion": 2,
                "records": [_record()],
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
                    {
                        "id": NODE_ID,
                        "type": NODE_TYPE_IMAGE,
                        "positions": {"workflow": {"x": 0.0, "y": 0.0}},
                        "data": {
                            "model_id": MODEL_ID,
                            "status": PLACEHOLDER_STATUS_LOADING,
                            "generationTaskReceipt": _receipt(),
                        },
                    }
                ],
                "edges": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    landed = _landed_path(workspace)
    landed.parent.mkdir(parents=True, exist_ok=True)
    landed.write_bytes(LANDED_BYTES)
    return landed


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


def _read_cache_row(
    workspace: Path, task_id: str
) -> tuple[int, dict[str, Any], dict[str, Any]] | None:
    """只读打开结果缓存库（WAL 允许跨进程并发读），回 `(hit_count, request, response)`。

    Why 直接读库：这是**唯一**能区分「查询口走了缓存」与「查询口退回落点扫描」的
    持久痕——后者会把 `request_json` 覆盖成 `{}` 且不动 `hit_count`。
    """
    db_path = workspace / CACHE_DB_RELATIVE
    connection = sqlite3.connect(
        f"file:{db_path.as_posix()}?mode=ro", uri=True, timeout=10.0
    )
    try:
        row = connection.execute(
            "SELECT hit_count, request_json, response_json"
            " FROM generation_cache WHERE cache_key = ?",
            (task_id,),
        ).fetchone()
    finally:
        connection.close()
    if row is None:
        return None
    return int(row[0]), json.loads(row[1]), json.loads(row[2])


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
        "生产入口的恢复编排没有把「落点已有产物」这条记录收口？\n"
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


def _refilled_node(canvas: dict[str, Any]) -> dict[str, Any] | None:
    """E96-Ⅴ-8：占位卡自己回填成产物卡时返回它（带 assetId、回执已清）。"""
    node = _nodes_by_id(canvas).get(NODE_ID)
    if node is None:
        return None
    asset_id = node.get("assetId")
    if not isinstance(asset_id, str) or not asset_id:
        return None
    data = node.get("data") or {}
    if "generationTaskReceipt" in data:
        return None
    return node


def test_真入口恢复成功_缓存物化清账之后_查询与画布与资产三面同指一份产物(
    server_factory: Any, tmp_path: Path
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    landed = _seed_crash_leftover(workspace)

    server = server_factory(workspace)  # 起的就是 entry.main 真进程

    def recovery_settled() -> dict[str, Any] | None:
        records = _read_active_records(workspace)
        if records != []:
            return None
        # 每一探都**新建连接**：Windows 上复用 keep-alive 连接会撞 WinError 10054
        # （夹具层噪音，不是产品行为）——瞬时传输错误当"还没好"继续轮询。
        try:
            with server.client() as probe:
                canvas_response = probe.get(CANVAS_ROUTE)
        except httpx.TransportError:
            return None
        assert canvas_response.status_code == 200, canvas_response.text
        canvas = canvas_response.json()
        # E96-Ⅴ-8：一次出一个结果 ⇒ 占位卡自己回填成产物卡（不再另起节点）。
        refilled = _refilled_node(canvas)
        if refilled is None:
            return None
        return {"canvas": canvas, "media_node": refilled}

    settled = _wait_until(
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
    assert media_node.get("type") == NODE_TYPE_IMAGE, media_node
    assert media_node["id"] == NODE_ID, media_node
    assert canvas["edges"] == [], canvas["edges"]

    # ② 查询面：缓存命中 ⇒ 200 succeeded；产物清单就是盘上那一份。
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
    assert body["result"]["ok"] is True, body
    assert body["result"]["prompt_id"] == TASK_ID, body
    assert body["result"]["outputs"] == [str(landed)], body
    assert body["asset"]["path"] == str(landed), body
    assert body["asset"]["paths"] == [str(landed)], body

    # ③ 资产面：画布节点指的那条资产行，path 就是产物的工作区相对 POSIX 路径。
    matching = [asset for asset in assets if asset.get("id") == asset_id]
    assert len(matching) == 1, assets
    relative_posix = landed.relative_to(workspace).as_posix()
    assert matching[0]["path"] == relative_posix, matching[0]
    assert matching[0]["type"] == NODE_TYPE_IMAGE, matching[0]
    assert _landed_file_unchanged(landed), f"产物被恢复路径改写/删掉了：{landed}"

    # ④ 缓存面：查询口**走的是缓存**（hit_count 恰 1 次），且那条缓存行就是恢复写下的
    #    （request 是账本里那份；查询口的落点兜底会把它覆盖成 `{}`）。
    cached = _read_cache_row(workspace, TASK_ID)
    assert cached is not None, (
        "恢复成功没有写结果缓存（<ws>/.stardust/generation-cache.sqlite 无这一行）"
    )
    hit_count, cached_request, cached_response = cached
    assert hit_count == 1, (hit_count, cached)
    assert cached_request == _record()["request"], cached_request
    assert cached_response["result"]["outputs"] == [str(landed)], cached_response
    assert cached_response["asset"]["path"] == str(landed), cached_response

    # ⑤ 账本最终为空（recovery_settled 已读空，这里再钉一次终态）。
    assert _read_active_records(workspace) == []


def _landed_file_unchanged(landed: Path) -> bool:
    """产物文件仍在且字节未被改写（恢复只读它，不该动它）。"""
    try:
        return landed.read_bytes() == LANDED_BYTES
    except OSError:
        return False
