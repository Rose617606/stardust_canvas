"""恢复编排**单条执行器**：守卫 → 缴械 → 引擎恢复 → 节点写回。

调度器（`generation_recovery.py` 的 `GenerationRecovery`）持有 in_flight/锁/退避/起停；
本文件只管"一条记录怎么跑到收口"。公共 API 仍是 `GenerationRecovery`，调用点不动。"""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from canvas.generation_result_cache import (
    CACHE_KIND_GENERATE,
    CACHE_MEDIA_TYPE_UNKNOWN,
    CACHE_SOURCE_UNKNOWN,
    CACHE_STATUS_SUCCEEDED,
    GenerationResultCache,
)
from canvas.generation_sweep import read_active_generation_ownership
from canvas.placeholder_lifecycle import (
    fail_placeholder,
    generation_failed_fallback_message,
    user_language,
)
from engines.comfyui_engine import WorkflowSubmission
from engines.generation_ledger import (
    RECOVERY_PHASE_CLOUD_PENDING,
    RECOVERY_PHASE_LOCAL_MATERIALIZATION_PENDING,
    RECOVERY_PHASE_NEEDS_USER_ACTION,
    TERMINAL_STATUS_FAILED,
    TERMINAL_STATUS_SUCCEEDED,
    GenerationLedger,
    LedgerHandle,
)

logger = logging.getLogger(__name__)

RECOVERY_NEEDS_ACTION_AGE_MS: Final = 48 * 60 * 60 * 1000
RECOVERY_NEEDS_ACTION_ATTEMPTS: Final = 8
TERMINAL_NODE_STATUSES: Final = ("error", "queue_paused")
ERROR_REASON_CLOUD_PENDING: Final = "cloud_pending"
ERROR_REASON_LOCAL_PENDING: Final = "local_materialization_pending"
ERROR_REASON_NEEDS_ACTION: Final = "recovery_needs_user_action"
OUTCOME_SUCCESS: Final = "success"
OUTCOME_TERMINAL: Final = "terminal"
OUTCOME_RECOVERABLE: Final = "recoverable"
OUTCOME_NEEDS_USER_ACTION: Final = "needs_user_action"
OUTCOME_SKIPPED: Final = "skipped"
REQUEST_REPLACE_NODE_ID_KEY: Final = "replace_node_id"


def recovery_needs_action_message(record: Mapping[str, Any]) -> str:
    """needs_user_action 的节点文案：本地那一族换一句。"""
    local_failure = (
        record.get("recoveryPhase") == RECOVERY_PHASE_LOCAL_MATERIALIZATION_PENDING
        or record.get("lastFailureDisposition") == "local_transient"
    )
    if user_language().startswith("zh"):
        return (
            "生成结果已保留，但仍无法保存到本地。请检查磁盘空间、项目目录权限或文件占用，"
            "处理后重新打开项目恢复。"
            if local_failure
            else "生成任务仍已保留，但多次恢复未完成。请检查网络连接，处理后重新打开项目继续恢复，"
            "请勿重新生成。"
        )
    return (
        "The generated result is still retained but cannot be saved locally. Check disk "
        "space, project-folder permissions, or file locks, then reopen the project to "
        "recover it."
        if local_failure
        else "The generation task is still retained after repeated recovery failures. "
        "Check the network and reopen the project to continue recovery; do not submit it again."
    )



class GenerationRecoveryTask:
    """一条在途记录的恢复执行器（无状态以外的唯一状态是 clock）。"""

    def __init__(
        self,
        *,
        workspace_dir: Path | str,
        ledger: GenerationLedger,
        engine: Any,
        canvas_service: Any,
        cache: GenerationResultCache | None = None,
        materializer: Any = None,
        output_root: Path | str | None = None,
        clock: Any = None,
    ) -> None:
        self.workspace_dir = Path(workspace_dir)
        self.ledger = ledger
        self.engine = engine
        self.canvas_service = canvas_service
        self.cache = cache
        self.materializer = materializer
        self.output_root = (
            Path(output_root) if output_root is not None else Path(workspace_dir)
        )
        self._now_ms = clock if clock is not None else _now_ms

    async def recover_guarded(self, record: Mapping[str, Any]) -> str:
        task_id = str(record["taskId"])
        record_id = str(record["id"])
        target = _target_node_id(record)
        # 1) fail-closed：账本 unknown ⇒ 三路都不恢复（`generation_sweep.py` 的 `read_active_generation_ownership` 同一判据）。
        if (await read_active_generation_ownership(self.workspace_dir)).state == "unknown":
            logger.warning("在途账本状态 unknown——本轮不恢复（fail-closed）")
            return OUTCOME_SKIPPED
        # 2) 本进程的活（正常长尾 / 易失票）不重复推（tick 与重启之间没有天然隔离，必须显式挡）。
        if task_id in getattr(self.engine, "in_process_task_ids", set()):
            return OUTCOME_SKIPPED
        if task_id in getattr(self.engine, "volatile_task_ids", set()):
            return OUTCOME_SKIPPED
        # 3) 缴械：8 次 / 48h ⇒ needs_user_action，账本不删。
        phase = record.get("recoveryPhase") or RECOVERY_PHASE_CLOUD_PENDING
        if phase != RECOVERY_PHASE_NEEDS_USER_ACTION and self._crossed_threshold(record):
            updated = await self.ledger.mark_recovery_state(
                record_id,
                recovery_phase=RECOVERY_PHASE_NEEDS_USER_ACTION,
                failure_disposition=_opt_str(record, "lastFailureDisposition"),
                error_code=_opt_str(record, "lastErrorCode"),
            )
            if updated is not None:
                logger.warning(
                    "[active-generations] recovery-needs-user-action record=%s task=%s attempts=%s",
                    record_id, task_id, record.get("attempts"),
                )
                await self._expose_needs_action(updated)
            return OUTCOME_NEEDS_USER_ACTION
        if phase == RECOVERY_PHASE_NEEDS_USER_ACTION:
            await self._expose_needs_action(record)
            return OUTCOME_NEEDS_USER_ACTION
        # 4) 节点守卫：已完成 / 已终态 ⇒ 丢账。
        node = await self._node(target) if target is not None else None
        if node is not None and _node_done(node):
            logger.warning("丢一条过时在途记录 %s：节点 %s 已经完成或终态", record_id, target)
            await self._drop_record(record, target)
            return OUTCOME_SKIPPED
        # 5) 缓存短路：结果已在缓存 ⇒ 只清账/清回执。
        if self._cache_hit(task_id):
            await self._drop_record(record, target)
            return OUTCOME_SUCCESS
        # 6) 落点守卫（**记录差异**）：盘上已有产物 ⇒ 直接物化，不重下载。
        landed = self._landed_outputs(task_id)
        if landed:
            return await self._finish_from_landed(record, landed)
        # 7) 真恢复：attempts+1 → 引擎 finish（查询 + 取件 + 回画布 + 收口）。
        handle = await self._handle_for(record, target)
        await self.ledger.mark_attempt(record_id)
        result = await self.engine.finish_workflow(
            payload=record["request"],
            submission=WorkflowSubmission(task_id=task_id, handle=handle),
            recovery=True,
        )
        return await self._settle_node_after_engine(record, target, result)

    def _crossed_threshold(self, record: Mapping[str, Any]) -> bool:
        attempts = record.get("attempts")
        attempt_count = attempts if isinstance(attempts, int) and not isinstance(attempts, bool) else 0
        started_at = record.get("startedAt")
        aged_out = (
            isinstance(started_at, (int, float))
            and not isinstance(started_at, bool)
            and (self._now_ms() - started_at) > RECOVERY_NEEDS_ACTION_AGE_MS
        )
        return attempt_count >= RECOVERY_NEEDS_ACTION_ATTEMPTS or aged_out

    async def _settle_node_after_engine(
        self, record: Mapping[str, Any], target: str | None, result: Mapping[str, Any]
    ) -> str:
        remaining = await self.record_by_id(str(record["id"]))
        if remaining is None:
            if result.get("ok") is True:
                return OUTCOME_SUCCESS
            await self._fail_node(target, _failure_text(result), recoverable=False)
            return OUTCOME_TERMINAL
        phase = remaining.get("recoveryPhase") or RECOVERY_PHASE_CLOUD_PENDING
        if phase == RECOVERY_PHASE_NEEDS_USER_ACTION:
            await self._expose_needs_action(remaining)
            return OUTCOME_NEEDS_USER_ACTION
        reason = (ERROR_REASON_LOCAL_PENDING
                  if phase == RECOVERY_PHASE_LOCAL_MATERIALIZATION_PENDING
                  else ERROR_REASON_CLOUD_PENDING)
        await self._fail_node(target, _failure_text(result), recoverable=True, error_reason=reason)
        return OUTCOME_RECOVERABLE

    async def _finish_from_landed(self, record: Mapping[str, Any], landed: list[str]) -> str:
        task_id = str(record["taskId"])
        target = _target_node_id(record)
        try:
            if self.materializer is not None:
                await self.materializer.materialize(
                    payload=record["request"], prompt_id=task_id, outputs=landed
                )
        except Exception:  # noqa: BLE001 —— 物化失败按可恢复处置（记录留 local_pending）
            logger.exception("落点产物物化失败（task=%s）", task_id)
            await self.ledger.mark_recovery_state(
                str(record["id"]),
                recovery_phase=RECOVERY_PHASE_LOCAL_MATERIALIZATION_PENDING,
                failure_disposition="local_transient",
                error_code="canvas-write-failed",
            )
            await self._fail_node(target, generation_failed_fallback_message(),
                                  recoverable=True, error_reason=ERROR_REASON_LOCAL_PENDING)
            return OUTCOME_RECOVERABLE
        self._attach_cache(task_id, record["request"], landed)
        try:
            await self.ledger.finish(
                await self._handle_for(record, target),
                terminal={"status": TERMINAL_STATUS_SUCCEEDED, "outputs": list(landed)},
            )
        except Exception:  # noqa: BLE001 —— 清账失败下一轮缓存短路会再清
            logger.warning("落点产物恢复后清账失败（task=%s）", task_id, exc_info=True)
        await self._clear_receipt(target, task_id)
        return OUTCOME_SUCCESS

    async def record_by_id(self, record_id: str) -> dict[str, Any] | None:
        for record in await self.ledger.read_active_records():
            if isinstance(record, dict) and record.get("id") == record_id:
                return record
        return None

    async def _handle_for(self, record: Mapping[str, Any], target: str | None) -> LedgerHandle:
        queue_id = ""
        try:
            for ticket in await self.ledger.read_queue_records():
                if (
                    isinstance(ticket, Mapping)
                    and ticket.get("status") == "running"
                    and target is not None
                    and ticket.get("replaceNodeId") == target
                ):
                    candidate = ticket.get("id")
                    if isinstance(candidate, str) and candidate:
                        queue_id = candidate
                        break
        except Exception:  # noqa: BLE001 —— 找票失败只意味着队列票留着（读侧按死 pid 跳过）
            logger.warning("恢复时读队列表失败（只能清在途那条）", exc_info=True)
        return LedgerHandle(active_id=str(record.get("id")), queue_id=queue_id,
                            task_id=str(record.get("taskId")))

    async def _drop_record(self, record: Mapping[str, Any], target: str | None) -> None:
        try:
            await self.ledger.finish(
                await self._handle_for(record, target),
                terminal={
                    "status": TERMINAL_STATUS_FAILED,
                    "error": record.get("error") or record.get("lastError") or "Recovery record expired",
                    "errorCode": record.get("lastErrorCode") or "recovery-expired",
                    "userMessage": record.get("userMessage"),
                },
            )
        except Exception:  # noqa: BLE001 —— 下一轮还会看到它，继续尝试
            logger.warning("丢过时记录时清账失败（id=%s）", record.get("id"), exc_info=True)
        await self._clear_receipt(target, str(record.get("taskId")))

    def _cache_hit(self, task_id: str) -> bool:
        if self.cache is None:
            return False
        try:
            return self.cache.lookup(task_id) is not None
        except Exception:  # noqa: BLE001 —— 缓存坏了按未命中（加速件，不该停恢复）
            logger.exception("恢复时读结果缓存失败（task=%s）——按未命中", task_id)
            return False

    def _attach_cache(self, task_id: str, request: Mapping[str, Any], landed: list[str]) -> None:
        if self.cache is None:
            return
        try:
            self.cache.attach(
                cache_key=task_id,
                kind=CACHE_KIND_GENERATE,
                source=CACHE_SOURCE_UNKNOWN,
                media_type=_media_type_of(landed),
                status=CACHE_STATUS_SUCCEEDED,
                request=dict(request),
                response={"result": {"ok": True, "prompt_id": task_id, "outputs": list(landed)},
                          "asset": {"path": landed[0] if landed else "", "paths": list(landed)}},
            )
        except Exception:  # noqa: BLE001 —— 缓存是加速件（best-effort 同一纪律）
            logger.exception("恢复写结果缓存失败（task=%s）——落点仍能回答", task_id)

    async def _clear_receipt(self, target: str | None, task_id: str) -> None:
        if target is None:
            return
        clearer = getattr(self.canvas_service, "clear_generation_task_receipt", None)
        if not callable(clearer):
            return
        try:
            await clearer(target, task_id=task_id)
        except Exception:  # noqa: BLE001 —— best-effort
            logger.warning("清回执失败 node=%s task=%s", target, task_id, exc_info=True)

    async def _fail_node(self, target: str | None, message: str, *,
                         recoverable: bool, error_reason: str | None = None) -> None:
        if target is None:
            return
        options: dict[str, Any] = {"recoverable": True} if recoverable else {}
        if error_reason is not None:
            options["errorReason"] = error_reason
        try:
            await fail_placeholder(self.canvas_service, target, message, options=options or None)
        except Exception:  # noqa: BLE001 —— 节点写回失败只留痕，不改账本判词
            logger.warning("恢复失败写回节点失败 node=%s", target, exc_info=True)

    async def _expose_needs_action(self, record: Mapping[str, Any]) -> None:
        target = _target_node_id(record)
        if target is None:
            return
        options: dict[str, Any] = {"recoverable": True, "errorReason": ERROR_REASON_NEEDS_ACTION}
        attempt_id = record.get("generationAttemptId")
        if isinstance(attempt_id, str) and attempt_id and not record.get("placeholderId"):
            options["generationAttemptId"] = attempt_id
        try:
            await fail_placeholder(
                self.canvas_service, target, recovery_needs_action_message(record), options=options
            )
        except Exception:  # noqa: BLE001 —— 同一处置：只留痕
            logger.warning("needs_user_action 写回节点失败 node=%s", target, exc_info=True)

    async def _node(self, node_id: str) -> dict[str, Any] | None:
        getter = getattr(self.canvas_service, "get_canvas", None)
        if not callable(getter):
            return None
        try:
            canvas = await getter()
        except Exception:  # noqa: BLE001 —— 读画布失败不挡恢复（按没有节点继续，恢复流程不中止）
            logger.warning("恢复读画布失败（按没有节点继续）", exc_info=True)
            return None
        for node in canvas.get("nodes", []):
            if isinstance(node, Mapping) and node.get("id") == node_id:
                return dict(node)
        return None

    def _landed_outputs(self, task_id: str) -> list[str]:
        if not _is_safe_path_segment(task_id):
            return []
        root = self.output_root / "output_files" / "comfyui" / task_id
        if not root.is_dir():
            return []
        try:
            return sorted(str(path) for path in root.rglob("*") if path.is_file())
        except OSError:
            logger.warning("扫落点产物失败（%s）", root, exc_info=True)
            return []



def _now_ms() -> int:
    return int(time.time() * 1000)


def _failure_text(result: Mapping[str, Any]) -> str:
    message = result.get("error")
    return message if isinstance(message, str) and message else generation_failed_fallback_message()


def _media_type_of(landed: list[str]) -> str:
    for path in landed:
        suffix = Path(path).suffix.lower()
        if suffix in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"):
            return "image"
        if suffix in (".mp4", ".webm", ".mov", ".mkv"):
            return "video"
        if suffix in (".mp3", ".wav", ".m4a", ".flac", ".ogg"):
            return "audio"
    return CACHE_MEDIA_TYPE_UNKNOWN




def _target_node_id(record: Mapping[str, Any]) -> str | None:
    placeholder = record.get("placeholderId")
    if isinstance(placeholder, str) and placeholder:
        return placeholder
    request = record.get("request")
    if isinstance(request, Mapping):
        candidate = request.get(REQUEST_REPLACE_NODE_ID_KEY)
        if isinstance(candidate, str) and candidate:
            return candidate
    return None


def _node_done(node: Mapping[str, Any]) -> bool:
    asset = node.get("assetId")
    data = node.get("data")
    return (isinstance(asset, str) and bool(asset)) or (
        isinstance(data, Mapping) and data.get("status") in TERMINAL_NODE_STATUSES
    )


def _opt_str(record: Mapping[str, Any], key: str) -> str | None:
    value = record.get(key)
    return value if isinstance(value, str) and value else None


def _is_safe_path_segment(value: str) -> bool:
    return bool(value) and value not in (".", "..") and not any(
        separator in value for separator in ("/", "\\", "\0")
    )

