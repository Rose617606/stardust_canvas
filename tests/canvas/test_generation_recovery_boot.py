"""启动恢复的成功支与物化重试的行为契约。

两条判据：
- 启动成功：一条账本＋假引擎 DONE ⇒ 恰 1 节点/1 边、vault 1 行、缓存 1 行、两账本清、回执清；
- 物化重试：相位 `local_materialization_pending` ⇒ 重跑 1 次 materialize、缓存写、账本清；
  重复跑不新建节点/边。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from canvas.generation_result_cache import GenerationResultCache
from canvas.models import CanvasFile
from canvas.process_status import PROCESS_STATUS_DEAD, process_status
from canvas.service import Canvas
from canvas.vault_store import VaultStore
from engines.canvas_materializer import CanvasMaterializer
from engines.generation_ledger import GenerationLedger
from engines.generation_recovery import GenerationRecovery
from tests.canvas.recovery_support import (
    FakeRecoveryEngine,
    NODE_ID,
    TASK_ID,
    active_record,
    data_of,
    make_canvas,
    media_nodes,
)

_SUBMITTED_AT = 1_760_000_000_123


def _receipt(**overrides: Any) -> dict[str, Any]:
    receipt: dict[str, Any] = {
        "taskId": TASK_ID,
        "backend": "comfyui",
        "mediaType": "image",
        "submittedAt": _SUBMITTED_AT,
    }
    receipt.update(overrides)
    return receipt


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    # 与回执用例同一条理由：先把索引库开出来，免得"历史画布＋没有索引"被拒启闸挡住。
    VaultStore.open(tmp_path).close()
    return tmp_path


async def _service(workspace: Path, canvas: CanvasFile | None = None) -> Canvas:
    service = Canvas(workspace / "canvas.json")
    await service.replace_canvas(canvas=canvas or make_canvas(), source="internal")
    return service


def _ledger(workspace: Path) -> GenerationLedger:
    return GenerationLedger(workspace_dir=workspace, queue_root_dir=workspace / "hub")


async def _queue(ledger: GenerationLedger) -> list[dict[str, Any]]:
    return await ledger.read_queue_records()


def _recovery(
    *,
    workspace: Path,
    service: Canvas,
    ledger: GenerationLedger,
    engine: FakeRecoveryEngine,
    cache: GenerationResultCache,
) -> GenerationRecovery:
    return GenerationRecovery(
        workspace_dir=workspace,
        ledger=ledger,
        engine=engine,
        canvas_service=service,
        cache=cache,
        output_root=workspace,
    )


# ── 启动成功 ──────────────────────────────────────────────────────────


async def test_启动恢复_一条账本_DONE_节点边资产缓存与两账本与回执全收口(
    workspace: Path,
) -> None:
    service = await _service(workspace, make_canvas(data={"status": "loading", "prompt": "x"}))
    ledger = _ledger(workspace)
    handle = await ledger.begin(
        media_type="image",
        backend="comfyui",
        model_id="w1",
        task_id=TASK_ID,
        request={
            "backend": "comfyui",
            "model_id": "w1",
            "prompt": "画一只猫",
            "replace_node_id": NODE_ID,
        },
    )
    await service.record_generation_task_receipt(NODE_ID, _receipt())
    cache = GenerationResultCache(workspace)
    materializer = CanvasMaterializer(vault=service.vault, canvas_service=service)
    engine = FakeRecoveryEngine(
        ledger=ledger,
        cache=cache,
        materializer=materializer,
        workspace_dir=workspace,
    )
    recovery = _recovery(
        workspace=workspace, service=service, ledger=ledger, engine=engine, cache=cache
    )

    await recovery.run_boot()

    assert engine.poll_count == 1
    assert engine.calls[0]["recovery"] is True
    persisted = await service.get_canvas()
    # 在途节点 ＋ 物化出来的媒体节点；一条推导边。
    assert len(persisted["nodes"]) == 2
    assert len(persisted["edges"]) == 1
    assert media_nodes(persisted, exclude=(NODE_ID,))[0]["assetId"]
    assert len(service.vault.list_active()) == 1
    assert cache.lookup(TASK_ID) is not None
    assert await ledger.read_active_records() == []
    assert await _queue(ledger) == []
    assert "generationTaskReceipt" not in data_of(await service.get_canvas())
    # 句柄确实是账本那条（active_id 等于记录自身的 id）——顺带钉住"恢复不新造身份"。
    assert handle.active_id == record_id(TASK_ID)


def record_id(task_id: str) -> str:
    return f"image:{task_id}"


# ── 物化重试 ──────────────────────────────────────────────────────────


async def test_物化重试_相位重跑一次_缓存与清账后重复跑不新建节点边(
    workspace: Path,
) -> None:
    service = await _service(workspace, make_canvas(data={"status": "recoverable_error"}))
    ledger = _ledger(workspace)
    await ledger.upsert_active_record(
        active_record(recovery_phase="local_materialization_pending")
    )
    cache = GenerationResultCache(workspace)
    materializer = CanvasMaterializer(vault=service.vault, canvas_service=service)
    engine = FakeRecoveryEngine(
        ledger=ledger,
        cache=cache,
        materializer=materializer,
        workspace_dir=workspace,
    )
    recovery = _recovery(
        workspace=workspace, service=service, ledger=ledger, engine=engine, cache=cache
    )
    record = active_record(recovery_phase="local_materialization_pending")

    await recovery.recover_one(record)
    after_first = await service.get_canvas()
    assert engine.poll_count == 1
    assert cache.lookup(TASK_ID) is not None
    assert await ledger.read_active_records() == []
    assert len(after_first["nodes"]) == 2
    assert len(after_first["edges"]) == 1

    # 同一份记录对象再跑一次：账本那条已经不在了 ⇒ 一步都不该做（不新建节点/边）。
    await recovery.recover_one(record)
    after_second = await service.get_canvas()
    assert engine.poll_count == 1
    assert len(after_second["nodes"]) == 2
    assert len(after_second["edges"]) == 1


# ── 单条恢复异常不能打断整轮 ────────────────────────────────────────


async def test_启动轮_单条恢复抛错_其余条仍跑完(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`asyncio.gather(..., return_exceptions=True)` 必须把单条异常收在轮内。

    坏记录先入账（先被调度），好记录后入账；坏条抛错后好条仍必须跑完。
    """
    ledger = _ledger(workspace)
    await ledger.upsert_active_record(
        active_record(task_id="task-bad", node_id="node-bad")
    )
    await ledger.upsert_active_record(
        active_record(task_id="task-good", node_id="node-good")
    )
    recovery = GenerationRecovery(
        workspace_dir=workspace,
        ledger=ledger,
        engine=None,
        canvas_service=None,
    )
    completed: list[str] = []
    raised: list[str] = []

    async def fake_recover_one(record: dict[str, Any]) -> str:
        task_id = str(record.get("taskId"))
        if task_id == "task-bad":
            raised.append(task_id)
            raise RuntimeError("单条恢复失败（用例摆的）")
        completed.append(task_id)
        return "completed"

    monkeypatch.setattr(recovery, "recover_one", fake_recover_one)

    await recovery.run_boot()

    assert raised == ["task-bad"]
    assert completed == ["task-good"], "异常条之前/之后的好条都必须跑完"


# ── 启动清理的非 dry-run 必须真删僵尸票 ─────────────────────────────


def _spawn_dead_pid() -> int:
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    pid = process.pid
    process.wait(timeout=30)
    assert process_status(pid) == PROCESS_STATUS_DEAD
    return pid


async def test_启动清理_非dry_run真删僵尸队列票(workspace: Path) -> None:
    """启动轮清僵尸票时 `dry_run=False`，盘上的僵尸记录必须真的消失。"""
    ledger = _ledger(workspace)
    queue_path = ledger.queue_path
    queue_path.parent.mkdir(parents=True, exist_ok=True)
    queue_path.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "records": [
                    {
                        "id": "q-zombie",
                        "model": "MiniMax-H3",
                        "backend": "minimax_v3",
                        "mediaType": "video",
                        "source": "canvas_group",
                        "status": "running",
                        "workspaceDir": str(workspace / "gone-workspace"),
                        "enqueuedAt": 1_700_000_000_000,
                        "updatedAt": 1_700_000_000_001,
                        "processId": _spawn_dead_pid(),
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    recovery = GenerationRecovery(
        workspace_dir=workspace,
        ledger=ledger,
        engine=None,
        canvas_service=None,
    )

    await recovery.run_boot()

    records = json.loads(queue_path.read_text(encoding="utf-8"))["records"]
    assert records == [], "启动清理必须落盘删除僵尸票，不能只 dry-run"


async def test_启动轮_清僵尸票失败_恢复照跑(
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """清僵尸票失败只留 WARNING，不能把启动恢复整轮拖垮。"""
    ledger = _ledger(workspace)
    await ledger.upsert_active_record(active_record())
    recovery = GenerationRecovery(
        workspace_dir=workspace,
        ledger=ledger,
        engine=None,
        canvas_service=None,
    )
    recovered: list[str] = []

    async def fake_recover_one(record: dict[str, Any]) -> str:
        recovered.append(str(record.get("taskId")))
        return "completed"

    async def failing_prune(**_: Any) -> Any:
        raise RuntimeError("清僵尸票失败（用例摆的）")

    monkeypatch.setattr(recovery, "recover_one", fake_recover_one)
    monkeypatch.setattr(ledger, "prune_stale_queue_records", failing_prune)
    caplog.set_level("WARNING", logger="engines.generation_recovery")

    await recovery.run_boot()

    assert recovered == [TASK_ID]
    assert any(
        "启动清僵尸队列票失败" in record.getMessage() for record in caplog.records
    )
