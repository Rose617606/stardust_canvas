from __future__ import annotations

import json
from pathlib import Path

import pytest

from engines.generation_ledger import GenerationLedger, RecoveryOutcome


@pytest.fixture
def ledger(tmp_path: Path) -> GenerationLedger:
    # Why 队列根也隔离：历史测试不应碰本机全局队列表。
    return GenerationLedger(workspace_dir=tmp_path, queue_root_dir=tmp_path / "queue")


async def _begin(
    ledger: GenerationLedger,
    task_id: str,
    *,
    node_id: str = "node-1",
) -> object:
    return await ledger.begin(
        media_type="image",
        backend="comfyui",
        model_id="w",
        task_id=task_id,
        request={
            "backend": "comfyui",
            "model_id": "w",
            "source_node_id": node_id,
            "prompt": f"prompt for {task_id}",
            "params": {"seed": 7},
        },
    )


async def test成功终态归档后才清在途(ledger: GenerationLedger) -> None:
    handle = await _begin(ledger, "task-success")

    await ledger.settle(
        handle,
        RecoveryOutcome(keep_record=False),
        terminal={"status": "succeeded", "outputs": ["output/a.png"]},
    )

    assert await ledger.read_active_records() == []
    history = await ledger.read_generation_history("task-success")
    assert history is not None
    assert history["taskId"] == "task-success"
    assert history["terminalStatus"] == "succeeded"
    assert history["outputs"] == ["output/a.png"]
    assert history["request"]["prompt"] == "prompt for task-success"
    assert history["request"]["params"] == {"seed": 7}
    assert history["attempts"] == 0
    assert history["sourceNodeId"] == "node-1"
    assert "previousTaskId" not in history
    assert isinstance(history["finishedAt"], int)


async def test失败终态保留错误且重复收口不重复写(ledger: GenerationLedger) -> None:
    handle = await _begin(ledger, "task-failed")
    terminal = {
        "status": "failed",
        "error": "cloud failed",
        "errorCode": "execution-failed",
        "userMessage": "生成失败",
    }

    await ledger.settle(handle, RecoveryOutcome(keep_record=False), terminal=terminal)
    await ledger.settle(handle, RecoveryOutcome(keep_record=False), terminal=terminal)

    history = await ledger.read_generation_history("task-failed")
    assert history is not None
    assert history["terminalStatus"] == "failed"
    assert history["error"] == "cloud failed"
    assert history["errorCode"] == "execution-failed"
    assert history["userMessage"] == "生成失败"
    envelope = json.loads(ledger.history_path.read_text(encoding="utf-8"))
    assert len(envelope["records"]) == 1


async def test同节点后续任务记录上一任务号(ledger: GenerationLedger) -> None:
    first = await _begin(ledger, "task-first", node_id="node-shared")
    await ledger.settle(
        first,
        RecoveryOutcome(keep_record=False),
        terminal={"status": "succeeded", "outputs": []},
    )
    second = await _begin(ledger, "task-second", node_id="node-shared")
    await ledger.settle(
        second,
        RecoveryOutcome(keep_record=False),
        terminal={"status": "failed", "error": "retry failed"},
    )
    unrelated = await _begin(ledger, "task-other", node_id="node-other")
    await ledger.finish(unrelated, terminal={"status": "succeeded", "outputs": ["output/b.png"]})

    second_history = await ledger.read_generation_history("task-second")
    other_history = await ledger.read_generation_history("task-other")
    assert second_history is not None and second_history["previousTaskId"] == "task-first"
    assert other_history is not None and "previousTaskId" not in other_history


async def test同毫秒连续任务按已有历史顺序链接(
    ledger: GenerationLedger, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("engines.generation_ledger._now_ms", lambda: 1000)
    first = await _begin(ledger, "task-same-ms-first", node_id="node-shared")
    await ledger.settle(
        first,
        RecoveryOutcome(keep_record=False),
        terminal={"status": "succeeded", "outputs": []},
    )
    second = await _begin(ledger, "task-same-ms-second", node_id="node-shared")
    await ledger.settle(
        second,
        RecoveryOutcome(keep_record=False),
        terminal={"status": "succeeded", "outputs": []},
    )

    history = await ledger.read_generation_history("task-same-ms-second")
    assert history is not None and history["previousTaskId"] == "task-same-ms-first"


async def test历史写失败时保留在途记录(ledger: GenerationLedger, monkeypatch: pytest.MonkeyPatch) -> None:
    handle = await _begin(ledger, "task-keep-on-error")
    original_write = ledger._write

    def fail_history_write(path: Path, envelope: object) -> None:
        if path == ledger.history_path:
            raise OSError("history disk full")
        original_write(path, envelope)

    monkeypatch.setattr(ledger, "_write", fail_history_write)
    with pytest.raises(OSError, match="history disk full"):
        await ledger.settle(
            handle,
            RecoveryOutcome(keep_record=False),
            terminal={"status": "succeeded", "outputs": []},
        )

    active = await ledger.read_active_records()
    assert [record["taskId"] for record in active] == ["task-keep-on-error"]
    assert await ledger.read_generation_history("task-keep-on-error") is None


async def test仍需恢复的记录不提前写入终态历史(ledger: GenerationLedger) -> None:
    handle = await _begin(ledger, "task-pending")
    outcome = RecoveryOutcome(
        keep_record=True,
        recovery_phase="cloud_pending",
        failure_disposition="cloud_transient",
        error_code="wait-lost-track",
    )

    await ledger.settle(handle, outcome)

    assert await ledger.read_generation_history("task-pending") is None
    active = await ledger.read_active_records()
    assert [record["taskId"] for record in active] == ["task-pending"]
