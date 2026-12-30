"""缺口 #2：两个**不同 task** 并发物化。

## 缺口是什么

`GenerationRecovery.recover_one` 的去重键是 `f"{mediaType}:{taskId}"`、锁也按这个键
分（`generation_recovery.py` 的 `_in_flight` / `_task_locks`）——**只串行同一 task**。
`CanvasMaterializer.materialize` 自己无锁，物化是「读画布 → 建节点/边 → 整份写回」
三步（`canvas_materializer.py` 的 `_materialize_one`）；两条**不同 task** 的记录
若在同一窗口里读到同一份基线，后写的那份就缺前一条 task 的节点 ⇒
`replace_canvas` 的删除闸（`decide_destructive_write`，internal 写者无删除举证）
会拒它（`missing_deletion_evidence`）⇒ 那一条恢复落 `local_materialization_pending`、
节点回可恢复错误卡：**末态少一个媒体节点、账本不清**。

全仓目前只有「同一 task 三路同拍」有牙（`test_generation_recovery_orchestration.py`），
跨 task 零覆盖——本用例补这一格。

## 夹具怎么造出窗口（不替换产品逻辑）

只在**物化器那一侧**的画布读口包一层栅栏：每个物化器读完之后等一下另一条记录
也读完（`OVERLAP_GRACE_SECONDS` 有界——只为「产品已改成全局串行」时不至于挂死，
让本条继续跑完、由下面的重叠硬断言给出明确失败）。写仍然走真的 `replace_canvas`
真漏斗，入册走真 vault、账本走真 `GenerationLedger`、产物落点也按生产模板摆在盘上。
**这不是替换产品逻辑，是把产品本来的窗口确定性地打开。**

★ **重叠是硬前置**：用例先断言 `barrier.overlapped is True`。若两条读没在同一
窗口里重叠（例如 0.5s 内第二条没来、第一条先写完），后面「都成功」只说明串行
没出事，**不能**当跨 task 竞态的回归牙——那一枪必须红，提示夹具没造出重叠窗口，
绝不允许假绿。

## 判据（末态不丢、无孤儿、账本清）

1. 两条恢复都 `success`；
2. 画布上**两张在途生成卡各自原地回填**（E96-Ⅴ-8：各带非空 `assetId`、回执清掉、
   没有第二枚节点）；
3. 账本空；
4. 无孤儿：每张回填卡的 `assetId` 在资产库里都有行、每行 `path` 都指向盘上真有
   的产物、两份产物各恰好一行；
5. 回原卡路径不产派生边（画布边集为空）。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Final

import pytest

from canvas.models import CanvasFile
from canvas.service import Canvas
from canvas.vault_store import VaultStore
from engines.canvas_materializer import CanvasMaterializer
from engines.generation_ledger import GenerationLedger
from engines.generation_recovery import GenerationRecovery
from tests.canvas.recovery_support import MODEL_ID, active_record

TASK_A_ID: Final = "task-e2-cross-a"
TASK_B_ID: Final = "task-e2-cross-b"
NODE_A_ID: Final = "node-e2-cross-a"
NODE_B_ID: Final = "node-e2-cross-b"
DIGEST_SEGMENT: Final = "digest-e2"
OUTPUT_FILENAME: Final = "recovered.png"
LANDED_BYTES: Final = b"\x89PNG-e2-cross-task"
NODE_STATUS_LOADING: Final = "loading"
OUTCOME_SUCCESS: Final = "success"
RECEIPT_KEY: Final = "generationTaskReceipt"

# 栅栏等待另一条记录也来读的上限。只为「已改成全局串行」的形态留出生路：
# 串行时第二条读不会在窗口里到，等这么久就放行，产品照样能跑绿。
OVERLAP_GRACE_SECONDS: Final = 0.5


def _receipt(task_id: str) -> dict[str, Any]:
    return {
        "taskId": task_id,
        "backend": "comfyui",
        "mediaType": "image",
        "submittedAt": 1_760_000_000_123,
    }


def _canvas() -> CanvasFile:
    return {
        "version": 1,
        "mode": "workflow",
        "nodes": [
            _placeholder(NODE_A_ID, TASK_A_ID),
            _placeholder(NODE_B_ID, TASK_B_ID),
        ],
        "edges": [],
    }


def _placeholder(node_id: str, task_id: str) -> dict[str, Any]:
    return {
        "id": node_id,
        "type": "image",
        "positions": {"workflow": {"x": 0.0, "y": 0.0}},
        "data": {
            # 生产形状：恢复里的在途卡是**生成卡**（有 `model_id`）——E96-Ⅴ-8 起
            # 单结果会回填到这张卡自己身上（不再另起媒体节点）。
            "model_id": MODEL_ID,
            "status": NODE_STATUS_LOADING,
            RECEIPT_KEY: _receipt(task_id),
        },
    }


def _land_output(workspace: Path, task_id: str) -> Path:
    """按生产落点模板摆一份产物（`<ws>/output_files/comfyui/<task>/<digest>/<file>`）。"""
    landed = (
        workspace
        / "output_files"
        / "comfyui"
        / task_id
        / DIGEST_SEGMENT
        / OUTPUT_FILENAME
    )
    landed.parent.mkdir(parents=True, exist_ok=True)
    landed.write_bytes(LANDED_BYTES + task_id.encode("utf-8"))
    return landed


class _MaterializerReadBarrier:
    """让「两条记录都读过基线」发生在任何一条写回之前（有界等待）。"""

    def __init__(self, expected_readers: int) -> None:
        self._remaining = expected_readers
        self._all_read = asyncio.Event()
        self.read_count = 0
        self.overlapped = False

    async def wait_after_read(self) -> None:
        self.read_count += 1
        self._remaining -= 1
        if self._remaining <= 0:
            self.overlapped = True
            self._all_read.set()
        try:
            await asyncio.wait_for(self._all_read.wait(), timeout=OVERLAP_GRACE_SECONDS)
        except asyncio.TimeoutError:
            # 产品已全局串行：另一条记录不在这个窗口里读，放行本条的写。
            return


class _BarrierCanvasService:
    """只递给**物化器**的画布服务代理：其余口直接转发给真服务。"""

    def __init__(self, inner: Canvas, barrier: _MaterializerReadBarrier) -> None:
        self._inner = inner
        self._barrier = barrier

    async def get_canvas(self) -> dict[str, Any]:
        canvas = await self._inner.get_canvas()
        await self._barrier.wait_after_read()
        return canvas

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    # 与恢复组既有夹具同一条理由：先把索引库开出来，免得「历史画布＋没有索引」被拒启闸挡住。
    VaultStore.open(tmp_path).close()
    return tmp_path


async def _setup(
    workspace: Path,
) -> tuple[
    Canvas,
    GenerationLedger,
    GenerationRecovery,
    _MaterializerReadBarrier,
    list[dict[str, Any]],
    dict[str, Path],
]:
    service = Canvas(workspace / "canvas.json")
    await service.replace_canvas(canvas=_canvas(), source="internal")

    ledger = GenerationLedger(workspace_dir=workspace, queue_root_dir=workspace / "hub")
    for task_id, node_id in ((TASK_A_ID, NODE_A_ID), (TASK_B_ID, NODE_B_ID)):
        await ledger.upsert_active_record(active_record(task_id=task_id, node_id=node_id))

    landed = {
        TASK_A_ID: _land_output(workspace, TASK_A_ID),
        TASK_B_ID: _land_output(workspace, TASK_B_ID),
    }
    barrier = _MaterializerReadBarrier(expected_readers=2)
    materializer = CanvasMaterializer(
        vault=service.vault,
        canvas_service=_BarrierCanvasService(service, barrier),
    )
    recovery = GenerationRecovery(
        workspace_dir=workspace,
        ledger=ledger,
        # 落点产物支不碰引擎——给一个空对象即可（recover_guarded 只 getattr 两个集合）。
        engine=SimpleNamespace(),
        canvas_service=service,
        cache=None,
        materializer=materializer,
        output_root=workspace,
        tick_seconds=None,
    )
    records = await ledger.read_active_records()
    assert {record["taskId"] for record in records} == {TASK_A_ID, TASK_B_ID}, records
    return service, ledger, recovery, barrier, records, landed


async def test_两条不同task并发物化_末态不丢节点_账本清_无孤儿(workspace: Path) -> None:
    service, ledger, recovery, barrier, records, landed = await _setup(workspace)

    outcomes = await asyncio.gather(
        *(recovery.recover_one(record) for record in records),
        return_exceptions=True,
    )
    leftover_records = await ledger.read_active_records()
    canvas_after = await service.get_canvas()
    canvas_node_ids = [node["id"] for node in canvas_after["nodes"]]

    # ⓪ 重叠硬前置：这次真的把「两条读挤进同一窗口」造出来了吗？
    #    没造出来 ⇒ 后面的「都成功」只是串行没出事，不能当回归牙 ⇒ 必须红。
    #    （0.5s 有界等待只防挂死；等超时 = 没重叠 = 这一枪作废。）
    assert barrier.overlapped is True, (
        "两条记录的物化读没有在同一窗口内重叠"
        f"（read_count={barrier.read_count}）——这一枪没造出跨 task 的读-改-写窗口，"
        "不能当回归牙；请重新设计夹具后再跑（不许按假绿收）。"
    )

    # ① 两条恢复都必须成功（红时这里先响：失败那条会是 recoverable 或异常）。
    assert outcomes == [OUTCOME_SUCCESS, OUTCOME_SUCCESS], (
        f"跨 task 并发物化没有都收口（overlapped={barrier.overlapped}）："
        f"outcomes={outcomes!r}；"
        f"leftover_records={[record.get('recoveryPhase') for record in leftover_records]!r}；"
        f"nodes={canvas_node_ids!r}"
    )

    # ② 账本清，但两条恢复结果都已进入终态历史。
    assert await ledger.read_active_records() == []
    for task_id in (TASK_A_ID, TASK_B_ID):
        history = await ledger.read_generation_history(task_id)
        assert history is not None
        assert history["terminalStatus"] == "succeeded"
        assert history["outputs"] == [str(landed[task_id])]

    # ③ 末态不丢：两张在途生成卡**各自原地回填**（E96-Ⅴ-8），回执清掉、不多节点。
    canvas = await service.get_canvas()
    nodes_by_id = {node["id"]: node for node in canvas["nodes"]}
    assert set(nodes_by_id) == {NODE_A_ID, NODE_B_ID}, nodes_by_id
    refilled_nodes = [nodes_by_id[NODE_A_ID], nodes_by_id[NODE_B_ID]]
    for node, task_id in zip(refilled_nodes, (TASK_A_ID, TASK_B_ID), strict=True):
        assert isinstance(node.get("assetId"), str) and node["assetId"], (
            f"末态丢了产物（overlapped={barrier.overlapped}）："
            f"nodes={[node['id'] for node in canvas['nodes']]!r}"
        )
        data = node.get("data") or {}
        assert RECEIPT_KEY not in data, (node["id"], data)
        assert data.get("path") == landed[task_id].relative_to(workspace).as_posix(), node

    # ④ 无孤儿：两张回填卡 → 资产行 → 盘上产物，三面一一对上。
    asset_ids = [node.get("assetId") for node in refilled_nodes]
    assert len(set(asset_ids)) == 2, asset_ids

    active_rows = service.vault.list_active()
    rows_by_id = {row["id"]: row for row in active_rows}
    for asset_id in asset_ids:
        assert asset_id in rows_by_id, (asset_id, [row["id"] for row in active_rows])
    expected_paths = {
        task_id: landed_path.relative_to(workspace).as_posix()
        for task_id, landed_path in landed.items()
    }
    assert {row["path"] for row in active_rows} == set(expected_paths.values()), active_rows
    for row in active_rows:
        on_disk = workspace / row["path"]
        assert on_disk.is_file(), row
        assert on_disk.read_bytes().startswith(LANDED_BYTES), row
    # 两份产物各恰好一行（不重复入册）。
    assert len(active_rows) == 2, [row["path"] for row in active_rows]

    # ⑤ 画布边：回原卡路径不产边（两条恢复各改自己那张卡，没有新节点可连）。
    assert canvas["edges"] == [], canvas["edges"]
