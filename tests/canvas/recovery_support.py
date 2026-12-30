"""恢复编排用例的共用假件（**只给测试**，不是生产代码）。

为什么有一份假引擎：恢复编排的契约是"交给引擎的 `finish_workflow(recovery=True)`"，而
真正的引擎那一侧（真 ComfyUI 客户端、真等待、真下载）已经在
`tests/engines/test_comfyui_engine.py` 与 `test_comfyui_engine_receipt.py` 里钉过。
编排这一层要验的是**触发、去重、守卫、收口后的节点写回**——那些都在编排与账本/画布之间，
一个按契约记账的假引擎能把它们与"云端怎么跑"隔开。

假引擎仍然**走真账本与真缓存**（不是记一把调用就算了）：它按生产引擎的成功/失败出口
settle 账本、attach 缓存、清回执——否则"两账本清、缓存一行、回执清"这些断言就只是在
验假件自己。
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from canvas.generation_result_cache import GenerationResultCache
from canvas.models import CanvasFile, CanvasNode
from engines.generation_ledger import (
    DISPOSITION_CLOUD_TRANSIENT,
    DISPOSITION_LOCAL_TRANSIENT,
    RECOVERY_PHASE_CLOUD_PENDING,
    RECOVERY_PHASE_LOCAL_MATERIALIZATION_PENDING,
    GenerationLedger,
    LedgerHandle,
    RecoveryOutcome,
)

TASK_ID = "task-recovery-1"
NODE_ID = "node-target"
MODEL_ID = "w1"
PROMPT = "画一只猫"
BACKEND = "comfyui"


def make_canvas(
    *,
    node_id: str = NODE_ID,
    data: Mapping[str, Any] | None = None,
    node_type: str = "image",
) -> CanvasFile:
    node: CanvasNode = {
        "id": node_id,
        "type": node_type,
        "positions": {"freeform": {"x": 0.0, "y": 0.0}},
        "data": dict(data or {}),
    }
    return {"version": 1, "mode": "freeform", "nodes": [node], "edges": []}


def recovery_request(*, node_id: str = NODE_ID, prompt: str = PROMPT) -> dict[str, Any]:
    return {
        "backend": BACKEND,
        "model_id": MODEL_ID,
        "prompt": prompt,
        "replace_node_id": node_id,
    }


def active_record(
    *,
    task_id: str = TASK_ID,
    node_id: str = NODE_ID,
    media_type: str = "image",
    attempts: int = 0,
    recovery_phase: str = RECOVERY_PHASE_CLOUD_PENDING,
    started_at: int | None = None,
) -> dict[str, Any]:
    import time

    now = int(time.time() * 1000)
    return {
        "schemaVersion": 2,
        "id": f"{media_type}:{task_id}",
        "mediaType": media_type,
        "backend": BACKEND,
        "taskId": task_id,
        "request": recovery_request(node_id=node_id),
        "startedAt": now if started_at is None else started_at,
        "updatedAt": now,
        "attempts": attempts,
        "recoveryPhase": recovery_phase,
    }


class FakeRecoveryEngine:
    """按生产引擎的三个出口记账：成功 / 终态失败 / 可恢复失败。

    - `mode="done"`：落产物 →（可选）materialize → attach 缓存 → 清账本 → 清回执；
    - `mode="failed"`：清账本（终态）→ 回失败体；
    - `mode="transport"`：留 `cloud_pending`（可恢复）→ 回失败体；
    - `mode="local_pending"`：留 `local_materialization_pending` → 回失败体。
    """

    def __init__(
        self,
        *,
        ledger: GenerationLedger,
        cache: GenerationResultCache | None = None,
        materializer: Any = None,
        workspace_dir: Path | str | None = None,
        mode: str = "done",
        hold: asyncio.Event | None = None,
    ) -> None:
        self.ledger = ledger
        self.result_cache = cache
        self.materializer = materializer
        self.workspace_dir = Path(workspace_dir) if workspace_dir is not None else None
        self.mode = mode
        self.hold = hold
        self.poll_count = 0
        self.settle_count = 0
        self.calls: list[dict[str, Any]] = []
        self.in_process_task_ids: set[str] = set()
        self.volatile_task_ids: set[str] = set()

    async def finish_workflow(
        self,
        *,
        payload: Mapping[str, Any],
        submission: Any,
        recovery: bool = False,
    ) -> dict[str, Any]:
        self.calls.append(
            {"payload": dict(payload), "task_id": submission.task_id, "recovery": recovery}
        )
        self.poll_count += 1
        if self.hold is not None:
            await self.hold.wait()
        if self.mode == "done":
            outputs = await self._land_outputs(submission.task_id, payload)
            if self.result_cache is not None:
                self.result_cache.attach(
                    cache_key=submission.task_id,
                    kind="generate",
                    source="unknown",
                    media_type="image",
                    status="succeeded",
                    request=dict(payload),
                    response={
                        "result": {
                            "ok": True,
                            "prompt_id": submission.task_id,
                            "outputs": outputs,
                        },
                        "asset": {
                            "path": outputs[0] if outputs else "",
                            "paths": outputs,
                        },
                    },
                )
            self.settle_count += 1
            await self.ledger.settle(submission.handle, RecoveryOutcome(keep_record=False))
            await self._clear_receipt(payload, submission.task_id)
            return {"ok": True, "prompt_id": submission.task_id, "outputs": outputs}

        if self.mode == "failed":
            self.settle_count += 1
            await self.ledger.settle(submission.handle, RecoveryOutcome(keep_record=False))
            return {
                "ok": False,
                "prompt_id": submission.task_id,
                "error": "云端跑挂了（用例摆的）",
                "error_code": "execution-failed",
            }

        if self.mode == "transport":
            self.settle_count += 1
            await self.ledger.settle(
                submission.handle,
                RecoveryOutcome(
                    keep_record=True,
                    recovery_phase=RECOVERY_PHASE_CLOUD_PENDING,
                    failure_disposition=DISPOSITION_CLOUD_TRANSIENT,
                    error_code="wait-lost-track",
                ),
            )
            return {
                "ok": False,
                "prompt_id": submission.task_id,
                "error": "等出活时断了线索（用例摆的）",
                "error_code": "wait-lost-track",
            }

        if self.mode == "local_pending":
            self.settle_count += 1
            await self.ledger.settle(
                submission.handle,
                RecoveryOutcome(
                    keep_record=True,
                    recovery_phase=RECOVERY_PHASE_LOCAL_MATERIALIZATION_PENDING,
                    failure_disposition=DISPOSITION_LOCAL_TRANSIENT,
                    error_code="canvas-write-failed",
                ),
            )
            return {
                "ok": False,
                "prompt_id": submission.task_id,
                "error": "产物回画布失败（用例摆的）",
                "error_code": "canvas-write-failed",
            }

        raise AssertionError(f"假引擎不认识 mode={self.mode!r}")

    async def _land_outputs(self, task_id: str, payload: Mapping[str, Any]) -> list[str]:
        if self.materializer is None or self.workspace_dir is None:
            return []
        target = (
            self.workspace_dir
            / "output_files"
            / "comfyui"
            / task_id
            / "digest-fixture"
            / "out.png"
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            target.write_bytes(b"\x89PNG-recovery-fake")
        outputs = [str(target)]
        await self.materializer.materialize(
            payload=payload, prompt_id=task_id, outputs=outputs
        )
        return outputs

    async def _clear_receipt(self, payload: Mapping[str, Any], task_id: str) -> None:
        canvas_service = getattr(self.materializer, "canvas_service", None)
        node_id = payload.get("replace_node_id")
        clearer = getattr(canvas_service, "clear_generation_task_receipt", None)
        if callable(clearer) and isinstance(node_id, str) and node_id:
            await clearer(node_id, task_id=task_id)


def node_from(canvas: Mapping[str, Any], node_id: str = NODE_ID) -> dict[str, Any]:
    for node in canvas["nodes"]:
        if isinstance(node, Mapping) and node.get("id") == node_id:
            return dict(node)
    raise AssertionError(f"画布上没有节点 {node_id}")


def data_of(canvas: Mapping[str, Any], node_id: str = NODE_ID) -> dict[str, Any]:
    data = node_from(canvas, node_id).get("data")
    return dict(data) if isinstance(data, Mapping) else {}


def media_nodes(canvas: Mapping[str, Any], *, exclude: Sequence[str] = ()) -> list[dict[str, Any]]:
    return [
        dict(node)
        for node in canvas["nodes"]
        if isinstance(node, Mapping) and node.get("id") not in set(exclude)
    ]
