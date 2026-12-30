"""回执兜底：账本丢了、画布上还留着回执 → 重建记录并驱动恢复（G-02 4-A 第二份定位）。

覆盖四段：从回执恢复、请求重建、账本已有同 taskId
则回执照跳、重建不出走不可恢复 settle。与 `generation_recovery.py` 分件：一个读账本、一个读画布。
跨重启去重落在节点 `data.generationTaskRecoverySettledAt`。
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Mapping, MutableSet
from pathlib import Path
from typing import Any, Callable, Final

from canvas.generation_sweep import read_retry_payload
from canvas.model_registries import MODEL_REGISTRIES
from canvas.placeholder_lifecycle import (
    build_retry_payload_from_placeholder,
    fail_placeholder,
    is_retry_media_kind,
    model_pool_for_retry_kind,
    resolve_retry_reference_paths,
    update_placeholder_data,
    user_language,
)
from engines.generation_ledger import (
    RECOVERY_PHASE_CLOUD_PENDING,
    GenerationLedger,
)

logger = logging.getLogger(__name__)

RECOVERY_SETTLED_KEY: Final = "generationTaskRecoverySettledAt"
ERROR_REASON_RECEIPT_UNRESTORABLE: Final = "receipt_restore_no_retry_payload"
FILENAME_PREFIX_RECOVERED: Final = "recovered-"

RETRY_KIND_KEY: Final = "kind"
RETRY_SOURCE_NODE_ID_KEY: Final = "sourceNodeId"
RETRY_MODEL_ID_KEY: Final = "modelId"
RETRY_DISPLAY_PROMPT_KEY: Final = "displayPrompt"
REQUEST_BACKEND_KEY: Final = "backend"
REQUEST_MODEL_ID_KEY: Final = "model_id"
REQUEST_PROMPT_KEY: Final = "prompt"
REQUEST_PARAMS_KEY: Final = "params"
REQUEST_FILENAME_KEY: Final = "filename"
REQUEST_REPLACE_NODE_ID_KEY: Final = "replace_node_id"

OUTCOME_UNRESTORABLE: Final = "unrestorable"
OUTCOME_SKIPPED: Final = "skipped"


def receipt_unrestorable_message() -> str:
    """不可恢复回执的节点文案。"""
    if user_language().startswith("zh"):
        return "这次生成的任务记录缺了关键内容，结果没法自动恢复；系统不会自动重试，免得重复生成。"
    return ("The generation task record is incomplete, so the result cannot be "
            "recovered automatically. To avoid duplicate generation, the system will not retry.")


def build_request_from_retry_payload(
    retry_payload: Any, receipt: Mapping[str, Any]
) -> dict[str, Any] | None:
    """从回执与重试载荷重建请求。

    ★ `replace_node_id` 取 `retryPayload.sourceNodeId`：回执挂在在途节点，
    连边源节点是重试载荷那一个（正常路径同，替换模式可能不同）。
    """
    if not isinstance(retry_payload, Mapping):
        return None
    if retry_payload.get(RETRY_KIND_KEY) == "text":
        return None
    backend = receipt.get("backend") or retry_payload.get(REQUEST_BACKEND_KEY)
    if not isinstance(backend, str) or not backend:
        return None
    source_node_id = retry_payload.get(RETRY_SOURCE_NODE_ID_KEY)
    if not isinstance(source_node_id, str) or not source_node_id:
        return None
    params = retry_payload.get(REQUEST_PARAMS_KEY)
    if not isinstance(params, Mapping):
        return None
    base: dict[str, Any] = {
        REQUEST_BACKEND_KEY: backend,
        REQUEST_PROMPT_KEY: retry_payload.get(REQUEST_PROMPT_KEY, ""),
        REQUEST_PARAMS_KEY: dict(params),
        REQUEST_FILENAME_KEY: f"{FILENAME_PREFIX_RECOVERED}{receipt.get('taskId')}",
        REQUEST_REPLACE_NODE_ID_KEY: source_node_id,
    }
    display_prompt = retry_payload.get(RETRY_DISPLAY_PROMPT_KEY)
    if isinstance(display_prompt, str) and display_prompt:
        base["display_prompt"] = display_prompt
    model_id = retry_payload.get(RETRY_MODEL_ID_KEY)
    if isinstance(model_id, str) and model_id:
        base[REQUEST_MODEL_ID_KEY] = model_id
    for snake_key, camel_key in (
        ("image_paths", "imagePaths"),
        ("video_paths", "videoPaths"),
        ("audio_paths", "audioPaths"),
        ("text_paths", "textPaths"),
    ):
        value = retry_payload.get(camel_key)
        if isinstance(value, list):
            base[snake_key] = list(value)
    return base


class ReceiptRecovery:
    """冷加载回执孤儿的后台恢复（同步钩子进、异步任务出）。"""

    def __init__(
        self,
        *,
        ledger: GenerationLedger,
        recover_one: Callable[[Mapping[str, Any]], Any],
        canvas_service: Any,
        clock: Any = None,
    ) -> None:
        self.ledger = ledger
        self._recover_one = recover_one
        self.canvas_service = canvas_service
        self._now_ms = clock if clock is not None else _now_ms
        self._announced_tasks: MutableSet[str] = set()
        self._background: MutableSet[asyncio.Task[Any]] = set()
        self._started = False
        self._stopping = False

    @property
    def is_running(self) -> bool:
        return self._started

    def start(self) -> None:
        self._started = True
        self._stopping = False

    async def stop(self) -> None:
        """停：取消在飞任务并等它们退出（不 settle，账本保持原相位）。"""
        self._started = False
        self._stopping = True
        tasks = list(self._background)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._background.clear()
        self._stopping = False

    def handle_receipt_orphans(self, orphans: list[Any]) -> None:
        """`emit_receipt_orphans` 同步落点：每份孤儿起一条后台任务（不能挡 GET 画布）。"""
        if not self._started or self._stopping:
            return
        for orphan in orphans:
            if not isinstance(orphan, Mapping):
                continue
            try:
                task = asyncio.create_task(self._recover_logged(orphan))
            except RuntimeError:
                logger.warning("回执恢复：没有事件循环，这一批跳过", exc_info=True)
                return
            self._background.add(task)
            task.add_done_callback(self._background.discard)

    async def _recover_logged(self, orphan: Mapping[str, Any]) -> None:
        try:
            await self.recover_receipt_orphan(orphan)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 —— 单份回执崩了不影响其他
            logger.exception("回执孤儿恢复崩了（node=%r）", orphan.get("nodeId"))

    async def recover_receipt_orphan(self, orphan: Mapping[str, Any]) -> str:
        """从回执重建账本记录并立刻恢复。"""
        node_id = orphan.get("nodeId")
        receipt = orphan.get("receipt")
        if not isinstance(node_id, str) or not node_id or not isinstance(receipt, Mapping):
            return OUTCOME_SKIPPED
        task_id = receipt.get("taskId")
        if not isinstance(task_id, str) or not task_id:
            return OUTCOME_SKIPPED
        if task_id in self._announced_tasks:
            return OUTCOME_SKIPPED
        if await self._receipt_already_settled(node_id):
            self._announced_tasks.add(task_id)
            return OUTCOME_SKIPPED

        # 账本为主、回执为第二份：同 taskId 已在账本 ⇒ 回执照跳。
        if any(
            record.get("taskId") == task_id
            for record in await self.ledger.read_active_records()
        ):
            self._announced_tasks.add(task_id)
            return OUTCOME_SKIPPED

        request = await self._request_from_orphan(orphan, receipt, node_id)
        if request is None:
            self._announced_tasks.add(task_id)
            await self._settle_unrestorable_receipt(node_id, receipt)
            return OUTCOME_UNRESTORABLE

        record = self._record_from_receipt(node_id, receipt, request)
        try:
            await self.ledger.upsert_active_record(record)
        except Exception:  # noqa: BLE001 —— 写不进就没有身份可收口，不恢复
            logger.exception("回执重建账本记录失败（node=%s task=%s）", node_id, task_id)
            return OUTCOME_SKIPPED
        self._announced_tasks.add(task_id)
        logger.warning(
            "[receipt-restore] 从画布回执重建账本记录 node=%s task=%s backend=%s media=%s",
            node_id,
            task_id,
            receipt.get("backend"),
            receipt.get("mediaType"),
        )
        return await self._recover_one(record)

    async def _request_from_orphan(
        self,
        orphan: Mapping[str, Any],
        receipt: Mapping[str, Any],
        node_id: str,
    ) -> dict[str, Any] | None:
        """请求重建两档：① 节点 retryPayload；② 节点 data 走
        `build_retry_payload_from_placeholder`。两档都无 ⇒ None。"""
        normalized = read_retry_payload(orphan.get("retryPayload"), dict(receipt))
        if normalized is not None:
            return build_request_from_retry_payload(normalized, receipt)

        kind = receipt.get("mediaType")
        if not is_retry_media_kind(kind):
            return None
        canvas = await self._canvas()
        if canvas is None:
            return None
        node = _find_node(canvas, node_id)
        data = node.get("data") if node is not None else None
        if not isinstance(data, Mapping):
            return None
        reference_paths = await resolve_retry_reference_paths(
            self.canvas_service, canvas, node_id, data, kind
        )
        rebuilt = build_retry_payload_from_placeholder(
            canvas,
            node_id,
            data,
            kind,
            reference_paths,
            model_pool_for_retry_kind(MODEL_REGISTRIES, kind),
            # 独立卡没有入边：sourceNodeId 回退到节点自身（否则 builder 直接回 None）。
            fallback_source_node_id=node_id,
        )
        if rebuilt is None:
            return None
        return build_request_from_retry_payload(rebuilt, receipt)

    def _record_from_receipt(
        self, node_id: str, receipt: Mapping[str, Any], request: Mapping[str, Any]
    ) -> dict[str, Any]:
        """账本记录的最小构造。

        `startedAt` 取现在：拿回执 `submittedAt` 当起点会让旧回执一上来就越过 48h 缴械线。
        """
        now = self._now_ms()
        record: dict[str, Any] = {
            "schemaVersion": 2,
            "id": f"{receipt.get('mediaType')}:{receipt.get('taskId')}",
            "mediaType": receipt.get("mediaType"),
            "backend": receipt.get("backend"),
            "taskId": receipt.get("taskId"),
            "request": dict(request),
            "placeholderId": node_id,
            "startedAt": now,
            "updatedAt": now,
            "attempts": 0,
            "recoveryPhase": RECOVERY_PHASE_CLOUD_PENDING,
        }
        attempt_id = receipt.get("generationAttemptId")
        if isinstance(attempt_id, str) and attempt_id:
            record["generationAttemptId"] = attempt_id
        return record

    async def _receipt_already_settled(self, node_id: str) -> bool:
        node = await self._node(node_id)
        data = node.get("data") if node is not None else None
        settled_at = data.get(RECOVERY_SETTLED_KEY) if isinstance(data, Mapping) else None
        return isinstance(settled_at, (int, float)) and not isinstance(settled_at, bool)

    async def _settle_unrestorable_receipt(
        self, node_id: str, receipt: Mapping[str, Any]
    ) -> None:
        """回执在、请求重建不出：`status_unknown` ＋ settled 标记。"""
        await self._mark_receipt_settled(node_id)
        options: dict[str, Any] = {
            "uncertain": True,
            "errorReason": ERROR_REASON_RECEIPT_UNRESTORABLE,
        }
        attempt_id = receipt.get("generationAttemptId")
        if isinstance(attempt_id, str) and attempt_id:
            options["generationAttemptId"] = attempt_id
        try:
            await fail_placeholder(
                self.canvas_service, node_id, receipt_unrestorable_message(), options=options
            )
        except Exception:  # noqa: BLE001 —— 节点写回失败只留痕
            logger.warning(
                "[receipt-restore] 不可恢复回执的节点写回失败 node=%s task=%s",
                node_id,
                receipt.get("taskId"),
                exc_info=True,
            )

    async def _mark_receipt_settled(self, node_id: str) -> None:
        now = self._now_ms()

        def mutate(canvas: Any) -> Any:
            outcome = update_placeholder_data(canvas, node_id, {RECOVERY_SETTLED_KEY: now})
            return outcome["canvas"] if outcome["updatedNodes"] else None

        try:
            await self.canvas_service.replace_canvas(mutate=mutate, source="internal")
        except Exception:  # noqa: BLE001 —— best-effort 去重标记
            logger.warning("写回执 settled 标记失败 node=%s", node_id, exc_info=True)

    async def _node(self, node_id: str) -> dict[str, Any] | None:
        canvas = await self._canvas()
        return _find_node(canvas, node_id) if canvas is not None else None

    async def _canvas(self) -> Mapping[str, Any] | None:
        getter = getattr(self.canvas_service, "get_canvas", None)
        if not callable(getter):
            return None
        try:
            return await getter()
        except Exception:  # noqa: BLE001 —— 读画布失败按"没有节点"处置
            logger.warning("回执恢复读画布失败", exc_info=True)
            return None


def _find_node(canvas: Mapping[str, Any], node_id: str) -> dict[str, Any] | None:
    for node in canvas.get("nodes", []):
        if isinstance(node, Mapping) and node.get("id") == node_id:
            return dict(node)
    return None


def _now_ms() -> int:
    return int(time.time() * 1000)


__all__: list[str] = [
    "ERROR_REASON_RECEIPT_UNRESTORABLE",
    "RECOVERY_SETTLED_KEY",
    "ReceiptRecovery",
    "build_request_from_retry_payload",
    "receipt_unrestorable_message",
]
