"""回执兜底重建、回执不可重建两条路径。

- 回执孤儿 → 从 `retryPayload` 重建请求与账本记录再驱动恢复；
- 重建不出 ⇒ `failPlaceholder(..., {uncertain:true, errorReason:"receipt_restore_no_retry_payload"})`；
- 账本里已有同 taskId ⇒ 回执直接让位。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

from canvas.generation_result_cache import GenerationResultCache
from canvas.service import Canvas
from canvas.vault_store import VaultStore
from engines.canvas_materializer import CanvasMaterializer
from engines.generation_ledger import GenerationLedger
from engines.generation_receipt_recovery import ReceiptRecovery
from engines.generation_recovery import GenerationRecovery
from tests.canvas.recovery_support import (
    FakeRecoveryEngine,
    NODE_ID,
    TASK_ID,
    data_of,
    make_canvas,
)

_SUBMITTED_AT = 1_760_000_000_123
RETRY_PAYLOAD: dict[str, Any] = {
    "kind": "image",
    "sourceNodeId": NODE_ID,
    "prompt": "画一只猫",
    "modelId": "w1",
    "params": {"steps": "20"},
    # `read_retry_payload` 对 image 这一族要求 `imagePaths` 是字符串数组（可空）。
    "imagePaths": [],
}


def receipt(**overrides: Any) -> dict[str, Any]:
    value: dict[str, Any] = {
        "taskId": TASK_ID,
        "backend": "comfyui",
        "mediaType": "image",
        "submittedAt": int(time.time() * 1000),
    }
    value.update(overrides)
    return value


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    VaultStore.open(tmp_path).close()
    return tmp_path


async def _setup(
    workspace: Path, *, node_data: dict[str, Any], mode: str = "done"
) -> tuple[
    Canvas,
    GenerationLedger,
    GenerationResultCache,
    FakeRecoveryEngine,
    GenerationRecovery,
    ReceiptRecovery,
]:
    service = Canvas(workspace / "canvas.json")
    await service.replace_canvas(canvas=make_canvas(data=node_data), source="internal")
    ledger = GenerationLedger(workspace_dir=workspace, queue_root_dir=workspace / "hub")
    cache = GenerationResultCache(workspace)
    materializer = CanvasMaterializer(vault=service.vault, canvas_service=service)
    engine = FakeRecoveryEngine(
        ledger=ledger,
        cache=cache,
        materializer=materializer,
        workspace_dir=workspace,
        mode=mode,
    )
    recovery = GenerationRecovery(
        workspace_dir=workspace,
        ledger=ledger,
        engine=engine,
        canvas_service=service,
        cache=cache,
        output_root=workspace,
    )
    receipt_recovery = ReceiptRecovery(
        ledger=ledger, recover_one=recovery.recover_one, canvas_service=service
    )
    receipt_recovery.start()
    return service, ledger, cache, engine, recovery, receipt_recovery


# ── 可重建：从 retryPayload 重建 ──────────────────────────────────────────────────────


async def test_回执兜底_无账本_可重建请求_重建并恢复且账本无残留(
    workspace: Path,
) -> None:
    service, ledger, cache, engine, recovery, receipt_recovery = await _setup(
        workspace,
        node_data={
            "status": "loading",
            "generationTaskReceipt": receipt(),
            "retryPayload": RETRY_PAYLOAD,
        },
    )
    orphan = {"nodeId": NODE_ID, "receipt": receipt(), "retryPayload": RETRY_PAYLOAD}

    outcome = await receipt_recovery.recover_receipt_orphan(orphan)

    assert outcome == "success"
    assert engine.poll_count == 1
    # 重建出来的请求按契约映射：sourceNodeId → replace_node_id，modelId → model_id。
    rebuilt = engine.calls[0]["payload"]
    assert rebuilt["replace_node_id"] == NODE_ID
    assert rebuilt["model_id"] == "w1"
    assert rebuilt["prompt"] == "画一只猫"
    assert rebuilt["params"] == {"steps": "20"}
    assert await ledger.read_active_records() == []


# ── 节点上没 retryPayload 时，从节点数据重建 ────────────────


async def test_回执兜底_无retryPayload_从节点数据重建_独立卡source回退自身(
    workspace: Path,
) -> None:
    """回执在、节点数据还在（model_id/prompt/params）、**没有** `retryPayload`。

    `buildRetryPayloadFromPlaceholder` 能从占位卡数据重建；
    这张卡**没有任何入边** ⇒ `firstIncomingSourceNodeId` 回 None，`sourceNodeId` 必须
    回退到节点自己（否则 builder 直接回 None，这条任务再也回不来）。
    """
    service, ledger, cache, engine, recovery, receipt_recovery = await _setup(
        workspace,
        node_data={
            "status": "loading",
            "generationTaskReceipt": receipt(),
            "model_id": "w1",
            "prompt": "画一只猫",
            "params": {"steps": "20"},
        },
    )
    orphan = {"nodeId": NODE_ID, "receipt": receipt()}

    outcome = await receipt_recovery.recover_receipt_orphan(orphan)

    assert outcome == "success"
    assert engine.poll_count == 1
    rebuilt = engine.calls[0]["payload"]
    assert rebuilt["replace_node_id"] == NODE_ID  # 独立卡：sourceNodeId 回退到自身
    assert rebuilt["model_id"] == "w1"
    assert rebuilt["prompt"] == "画一只猫"
    assert rebuilt["params"] == {"steps": "20"}
    assert await ledger.read_active_records() == []
    assert cache.lookup(TASK_ID) is not None
    # E96-Ⅴ-8：一次出一个结果 ⇒ 回原卡（这张卡自己就是产物落点）。
    canvas = await service.get_canvas()
    assert len(canvas["nodes"]) == 1
    refilled = canvas["nodes"][0]
    assert refilled["id"] == NODE_ID
    assert isinstance(refilled.get("assetId"), str) and refilled["assetId"]
    assert refilled["data"]["path"] == (
        f"output_files/comfyui/{TASK_ID}/digest-fixture/out.png"
    )
    # 生成身份保留；执行痕迹（status / 回执）清掉。
    assert refilled["data"]["model_id"] == "w1"
    assert refilled["data"]["prompt"] == "画一只猫"
    assert refilled["data"]["params"] == {"steps": "20"}
    assert "status" not in refilled["data"]
    assert "generationTaskReceipt" not in refilled["data"]
    assert canvas["edges"] == []


# ── 不可重建：落状态未知并标记 settled ────────────────────────────────────────────────────


async def test_回执不可重建_落状态未知与settled标记_第二次触发一次poll都没有(
    workspace: Path,
) -> None:
    service, ledger, cache, engine, recovery, receipt_recovery = await _setup(
        workspace,
        node_data={"status": "loading", "generationTaskReceipt": receipt()},
    )
    orphan = {"nodeId": NODE_ID, "receipt": receipt()}

    outcome = await receipt_recovery.recover_receipt_orphan(orphan)

    assert outcome == "unrestorable"
    assert engine.poll_count == 0
    assert await ledger.read_active_records() == []
    data = data_of(await service.get_canvas())
    assert data["status"] == "status_unknown"
    assert "不完整" in data["errorMessage"] or "incomplete" in data["errorMessage"]
    assert isinstance(data.get("generationTaskRecoverySettledAt"), int)
    assert data.get("errorReason") == "receipt_restore_no_retry_payload"

    # 换一个恢复服务实例（＝下一次冷加载/重启）再触发：settled 标记必须挡住它。
    second = GenerationRecovery(
        workspace_dir=workspace,
        ledger=ledger,
        engine=engine,
        canvas_service=service,
        cache=cache,
        output_root=workspace,
    )
    second_receipt = ReceiptRecovery(
        ledger=ledger, recover_one=second.recover_one, canvas_service=service
    )
    second_receipt.start()
    assert await second_receipt.recover_receipt_orphan(orphan) == "skipped"
    assert engine.poll_count == 0


# ── 冷加载把回执孤儿交给恢复钩子 ────────────────────────────


async def test_冷加载把回执孤儿交给恢复钩子(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`ColdLoadHooks.emit_receipt_orphans` 就是冷加载外发回执孤儿的那一跳——这里钉住它真的被调。

    回执写在节点上、账本里没有同 taskId 的记录（`is_receipt_without_ledger_record`），
    冷加载收集到孤儿后必须外发给恢复服务。
    """
    monkeypatch.setenv("STARDUST_DATA_DIR", str(workspace / "hub"))
    canvas_path = workspace / "canvas.json"
    canvas_path.write_text(
        json.dumps(
            make_canvas(
                data={
                    "status": "loading",
                    "generationTaskReceipt": receipt(),
                    "retryPayload": RETRY_PAYLOAD,
                }
            ),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    service = Canvas(canvas_path)
    seen: list[Any] = []
    service.set_receipt_orphan_handler(seen.extend)

    await service.get_canvas()

    assert seen, "冷加载收集到回执孤儿却没有外发（emit_receipt_orphans 仍是死端）"
    assert seen[0]["nodeId"] == NODE_ID
    assert seen[0]["receipt"]["taskId"] == TASK_ID
    assert seen[0]["retryPayload"]["sourceNodeId"] == NODE_ID
