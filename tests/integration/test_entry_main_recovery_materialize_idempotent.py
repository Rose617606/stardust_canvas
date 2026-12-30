"""「物化完成了、清账没落盘」的崩溃点：重启恢复必须**幂等**，不双写。

## 现场怎么来（真实崩溃点，不是编的）

恢复成功那一跳的次序是：取件落盘 → 物化（入册＋建节点＋连边）→ 写缓存 → 清账 →
清回执（`generation_recovery_task.py` 的 `_finish_from_landed`；
`comfyui_engine.py` 的 `finish_workflow` 成功支同序）。进程在「物化之后、清账之前」
崩溃，盘上就会留下：

- 画布：**同一张占位卡已经被回填成产物卡**（E96-Ⅴ-8：单结果回原卡，不再另起
  媒体节点、没有 derivation 边）；
- 资产库：那份产物已经入册（一行）；
- 账本：那条在途记录**还在**（相位 `local_materialization_pending`，`attempts=1`）；
- 回执：占位节点上还在（清回执在清账之后）；
- 缓存：可能还没写（真实崩溃可能停在 attach 前）。

重启后启动轮会再跑一次同一条记录。若物化不是幂等的，就会第二次入册 / 再建一枚
媒体节点 / 再连一条边 ⇒ **双写 + 孤儿记录**。本用例把这条崩溃点摆出来，让真
`entry.main` 的恢复路径去撞它。

## 判据（末态必须与崩溃前逐项相同）

1. 账本清空、卡上回执清掉（这次真收口了）；
2. 画布仍**恰一张卡**：同 id、同 assetId（没有第二枚节点）；
3. 没有派生边（回原卡路径不产边）；
4. 资产库仍恰一行（id/path 不变）——没有重复入册，也没有孤儿行；
5. 产物文件字节不变；
6. 服务日志出现节点守卫的幂等短路「已经完成或终态」——证明不是"删了重建"碰巧同形；
7. 走的是真 `entry.main`（日志有「恢复编排启动轮」）。

## 为什么不在进程内直接摆状态

入册行 / 画布节点 / 边的确切形状由产品自己产出才有意义（手抄一份＝在验自己抄的
那份）。所以第一段先让真入口跑一次**成功恢复**（落点已有产物支，零 HTTP），
得到产品自己写下的末态；再按真实崩溃点把账本/回执补回去、删掉缓存库，重启第二
次。两次都是真 uvicorn 子进程。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Final

import httpx
import pytest

from tests.integration.recovery_http_support import (
    RECEIPT_KEY,
    RECOVERY_PHASE_LOCAL_PENDING,
    active_record,
    canvas_file,
    delete_cache_row,
    generation_receipt,
    landed_files,
    nodes_by_id,
    placeholder_node,
    read_active_records,
    read_canvas_file,
    receipt_of,
    refilled_node,
    wait_until,
    write_active_records,
    write_canvas_file,
)

pytestmark = pytest.mark.integration

CANVAS_ROUTE: Final = "/api/canvas"
ASSETS_ROUTE: Final = "/api/assets"
TASK_ID: Final = "task-e5-idempotent"
NODE_ID: Final = "node-e5-idempotent"
MODEL_ID: Final = "m-e5"
DIGEST_SEGMENT: Final = "digest-idempotent"
LANDED_FILENAME: Final = "recovered.png"
LANDED_BYTES: Final = b"\x89PNG-e5-idempotent-restart"
LOCAL_FAILURE_CODE: Final = "canvas-write-failed"


def _land_output(workspace: Path) -> Path:
    landed = (
        workspace
        / "output_files"
        / "comfyui"
        / TASK_ID
        / DIGEST_SEGMENT
        / LANDED_FILENAME
    )
    landed.parent.mkdir(parents=True, exist_ok=True)
    landed.write_bytes(LANDED_BYTES)
    return landed


def _seed_first_round(workspace: Path) -> None:
    """第一段：一条普通在途记录 ＋ 落点产物（恢复走「落点已有产物」支，零云端请求）。"""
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
    with server.client() as probe:
        response = probe.get(CANVAS_ROUTE)
    assert response.status_code == 200, response.text
    return response.json()


def _assets_of(server: Any) -> list[dict[str, Any]]:
    with server.client() as probe:
        response = probe.get(ASSETS_ROUTE)
    assert response.status_code == 200, response.text
    return response.json()["assets"]


def _settled_probe(server: Any, workspace: Path, description: str) -> dict[str, Any]:
    def probe() -> dict[str, Any] | None:
        records = read_active_records(workspace)
        if records != []:
            return None
        try:
            canvas = _canvas_probe(server)
        except httpx.TransportError:
            return None
        # E96-Ⅴ-8：一次出一个结果 ⇒ 占位卡自己回填成产物卡。
        refilled = refilled_node(canvas, placeholder_id=NODE_ID)
        if refilled is None:
            return None
        return {"canvas": canvas, "media_node": refilled}

    return wait_until(probe, description=description, server=server)


def test_物化后清账前崩溃_重启恢复不双写_卡与资产各恰一份(
    server_factory: Any, tmp_path: Path
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    landed = _land_output(workspace)
    _seed_first_round(workspace)

    # ── 第一段：真入口跑一次成功恢复，让产品自己写下「物化后」的盘面 ──────────
    first = server_factory(
        workspace, extra_env={"PYTHONIOENCODING": "utf-8"}
    )
    first_settled = _settled_probe(
        first, workspace, "第一轮成功恢复：账本清、占位卡原地回填、回执清"
    )
    canvas_after_first = first_settled["canvas"]
    media_node_before = first_settled["media_node"]
    media_node_id_before = media_node_before["id"]
    asset_id_before = media_node_before["assetId"]
    assets_before = _assets_of(first)
    assert len(assets_before) == 1, assets_before
    # E96-Ⅴ-8：回原卡不产派生边。
    assert canvas_after_first["edges"] == [], canvas_after_first["edges"]
    # 模拟「attach 缓存之前崩」：删掉这一条的缓存行（进程还活着，WAL 允许并发写；
    # 删行而不是删库文件，避开 Windows 杀进程后文件句柄的半拍占用）。
    delete_cache_row(workspace, TASK_ID)
    first.kill()  # 崩溃式终止；下面按「物化后、清账前」摆回崩溃现场

    # ── 摆回崩溃现场：账本记录 + 占位回执补回 ──────────────────────────────
    record = active_record(
        task_id=TASK_ID,
        node_id=NODE_ID,
        attempts=1,
        recovery_phase=RECOVERY_PHASE_LOCAL_PENDING,
        model_id=MODEL_ID,
    )
    record["lastFailureDisposition"] = "local_transient"
    record["lastErrorCode"] = LOCAL_FAILURE_CODE
    write_active_records(workspace, [record])

    canvas = read_canvas_file(workspace)
    placeholder = nodes_by_id(canvas)[NODE_ID]
    placeholder_data = dict(placeholder.get("data") or {})
    placeholder_data[RECEIPT_KEY] = generation_receipt(task_id=TASK_ID)
    for node in canvas["nodes"]:
        if node.get("id") == NODE_ID:
            node["data"] = placeholder_data
    write_canvas_file(workspace, canvas)

    # ── 第二段：重启，启动轮会重跑同一条记录 ────────────────────────────────
    second = server_factory(
        workspace, extra_env={"PYTHONIOENCODING": "utf-8"}
    )
    second_settled = _settled_probe(
        second, workspace, "重启恢复收口：账本清、回执清"
    )
    canvas_after_second = second_settled["canvas"]

    # ① 末态节点：仍是**同一张卡**（占位卡自己回填，没有第二枚节点）。
    assert len(canvas_after_second["nodes"]) == 1, canvas_after_second["nodes"]
    media_after = refilled_node(canvas_after_second, placeholder_id=NODE_ID)
    assert media_after is not None, canvas_after_second["nodes"]
    assert media_after["id"] == media_node_id_before
    assert media_after["assetId"] == asset_id_before

    # ② 回原卡没有派生边（末态与崩溃前同形）。
    assert canvas_after_second["edges"] == [], canvas_after_second["edges"]

    # ③ 资产库：仍恰一行、同一 id/path——没有重复入册、没有孤儿行。
    assets_after = _assets_of(second)
    assert len(assets_after) == 1, assets_after
    assert assets_after[0]["id"] == assets_before[0]["id"], assets_after
    assert assets_after[0]["path"] == assets_before[0]["path"], assets_after

    # ④ 产物文件没被改写。
    landed_now = landed_files(workspace, TASK_ID)
    assert len(landed_now) == 1, landed_now
    assert landed_now[0].read_bytes() == LANDED_BYTES, landed_now[0]

    # ⑤ 这次真收口了：账本空、回执清。
    #    ★ E96-Ⅴ-8 之后回填发生在这张卡**自己**身上 ⇒ 重启时节点守卫
    #    （`generation_recovery_task._node_done`：有 assetId 即算完成）先于缓存短路
    #    命中，直接丢账、不再重物化，也就不补写缓存；查询口退回"扫落点"那一支
    #    （产品既有兜底）。这一格是回原卡的直接后果，不是丢更新。
    assert read_active_records(workspace) == []
    assert receipt_of(nodes_by_id(canvas_after_second)[NODE_ID]) is None

    # ⑥ 幂等短路留痕：回填后源卡已有 assetId ⇒ 重启时节点守卫直接丢账，
    #    **不再重物化**（E96-Ⅴ-8 之前这一步落在物化器的"本次不落盘"早退上）。
    log_tail = second.log_tail(lines=200)
    assert "已经完成或终态" in log_tail, log_tail
    assert "恢复编排启动轮" in log_tail, log_tail
