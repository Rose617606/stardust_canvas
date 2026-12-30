"""冷加载时把生成闭环的读取侧三步一起做掉：读一次画布，顺手把生成状态治好。

三个动作各自回答一个问题：

- `expire_stale_placeholders` 回答"谁还在跑"：取 active / queue 两份所有权快照，
  凡是无人认领、且已超过宽限窗的在途占位符，统一判为状态未知。
- `sweep_stale_loading_slots_on_load` 回答"跑完没有"：把 loading 状态的媒体卡与
  生成台账对账，receipt 孤儿交给 sink。
- `heal_deterministic_rejection_cards_on_load` 回答"失败要不要补"：按"确定性输入
  拒绝"规则，把状态未知卡重新归类成终局错误卡；该步幂等，每次冷加载都会执行。

外部依赖尚未接线，因此都做成注入点，不另造一套形状：

- **事件总线**：需发画布更新、receipt 孤儿、退款复核三类通知。本仓库没有总线，
  故用 `event_bus: EventBus | None`；传 None 就不发，载荷仍照常拼好。
- **遥测**：错误卡日志的源标识没有上报口，复用
  `placeholder_lifecycle.log_generation_card_error_state`（源标识固定为 `unknown`）。
- **在途生成引用计数**：执行器的 refcount 没有接进服务，留 `in_process_refcount`
  注入位置；None 表示空集。
- **队列表根目录**：进程级全局路径（`homedir()/StardustCanvas`）。用
  `queue_root_dir` 注入，默认值按同一套算法算。
- **announced 去重集**：正常应随进程存活；本模块工厂每次 build 都新建一份
  （服务接入时没有传入持久集），注入位置保留。
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Container, Final, MutableMapping, MutableSet, Sequence

from . import internal_storage
from .asset_center.paths import data_root
from .generation_lifecycle import remove_placeholder
from .models import CanvasFile, CanvasNode
from .placeholder_lifecycle import (
    in_flight_placeholder_ids,
    log_generation_card_error_state,
    user_language,
)
from .value_semantics import is_truthy, trim_text
from .process_status import PROCESS_STATUS_DEAD, process_status
from .recent_outputs import js_date_parse_ms

logger = logging.getLogger(__name__)

# ── 常量──

PLACEHOLDER_STALE_ERROR: Final = "生成已中断（应用已重启）"
GENERATION_STATE_UNKNOWN_ERROR: Final = (
    "无法确认生成状态。任务标识符已保留。"
    "请在重试前联系技术支持。"
)
ACTIVE_GENERATIONS_FILE = "active-generations.json"
GENERATION_QUEUE_FILE = "generation-queue.json"
GENERATION_QUEUE_DIR = internal_storage.WRITE_INTERNAL_DIR_NAME
STARDUST_ROOT_SEGMENTS = ("StardustCanvas",)
MAX_REFUND_RECHECKS_PER_BOOT = 20
PLACEHOLDER_STALE_MS = 30 * 60_000
PLACEHOLDER_ORPHAN_GRACE_MS = 2 * 60_000
# 运行期回收的宽限窗。比冷加载那 2 分钟更宽——冷加载时进程里**不可能**有在途
# 请求（判据干净）；运行期则有"请求刚建卡、还没写所有权记录"的窗口，还有 agent 先
# 建占位卡、隔一会儿才提交生成的合法用法。10 分钟既覆盖这些窗口，又能在用户注意
# 之前把那种 25 分钟的僵尸卡收掉。
RUNTIME_PLACEHOLDER_ORPHAN_GRACE_MS = 10 * 60_000
# 回收时落进日志 / 系统意图的那句话。卡片**直接被摘掉**（不是转 status_unknown）：
# 运行期判定依据比冷加载多两道（本进程认领 + 所有权快照），四道全过仍无主 ⇒ 它不可能
# 还有人在等；留着只会变成用户抱怨的那张"生成中"幽灵卡。证据由
# `[generation-card-error-state] writer=canvas-placeholder-sweep` 日志留。
PLACEHOLDER_ORPHAN_RECLAIMED_ERROR = (
    "生成已中断：该占位卡没有任何任务在运行，"
    "因此已关闭。请重试。"
)
# 冷加载扫 loading 卡的宽限窗（10 分钟）。
LOADING_GRACE_WINDOW_MS = 10 * 60_000
MAX_CLOUD_TASK_ID = 9223372036854775807

_IMAGE_TYPE = "image"
_VIDEO_TYPE = "video"
_AUDIO_TYPE = "audio"
_TEXT_TYPE = "text"
_PLACEHOLDER_TYPE = "placeholder"

# ── JS 值语义小件 ────────────────────────

_MISSING = object()
"""哨兵：区分"这个键没给"与"值就是 `None`"（与 placeholder_lifecycle._UNAVAILABLE 同义）。"""


def _js_member(source: Any, key: str) -> Any:
    """等价于 JS 的 `source?.[key]`，但必须分清"键根本不在"与"键在、值是 null"。

    JS 对非对象做成员取值（`[].foo`、`"abc".foo`、`5.foo`）拿到的是 `undefined`；
    因此此处非 dict 统一返回 `_MISSING`，dict 里缺键也返回 `_MISSING`；只有键存在、
    值恰为 `None` 时才返回 `None`（对应 JS 的 `null`）。凡靠 `=== void 0` 的判定依据都以这个区分为前提。
    """
    if isinstance(source, dict):
        return source[key] if key in source else _MISSING
    return _MISSING


def _spread_record(value: Any) -> dict[str, Any]:
    """对应 JS 的 `{...value}` 展开：dict 原样复制，list 展开成 `{下标: 元素}` 的映射，
    其它值得到空 `{}`。"""
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, list):
        return {str(index): item for index, item in enumerate(value)}
    return {}


def _strip_keys(value: Any, keys: tuple[str, ...]) -> dict[str, Any]:
    """先浅拷贝，再把列出的键剔除；本来就没有的键无需处理。"""
    record = _spread_record(value)
    for key in keys:
        record.pop(key, None)
    return record


def _nullish_or_empty(value: Any) -> dict[str, Any]:
    """空值归一（`value ?? {}` 语义）：只把 `undefined` / `null` 换成空对象，空数组、空串和 0 都不动。"""
    return {} if value is _MISSING or value is None else _spread_record(value)


def _js_is_number(value: Any) -> bool:
    """对应 `typeof value === "number"`：JSON 里没有 NaN，bool 也不算 number（JS 的 `typeof true` 得到 boolean）。"""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _js_number_is_integer(value: Any) -> bool:
    """判断值是否为整数，而非它的声明类型。（`Number.isInteger` 语义）"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if isinstance(value, float):
        return value.is_integer()
    return True


def _js_number_is_finite(value: Any) -> bool:
    """对应 `Number.isFinite(value)`：先过 `typeof`，再看是否有限（JSON 场景下等价于
    `_js_is_number` 与 `math.isfinite` 的组合；此处按同一判定顺序实现）。"""
    if not _js_is_number(value):
        return False
    return math.isfinite(value)


def is_non_empty_string(value: Any) -> bool:
    """非空字符串判定：`typeof === "string" && length > 0`。"""
    return isinstance(value, str) and len(value) > 0


def add_non_empty_string(ids: set[str], value: Any) -> None:
    """集合追加：非空字符串才收进集合。"""
    if is_non_empty_string(value):
        ids.add(value)


def _is_process_alive(pid: Any) -> bool:
    """存活探测按"两态"解读。

    探测本身抛错、或返回 `unknown`，都不当作进程已死。★ 判定依据边界：读取侧只跳过确定
    `dead` 的记录；`alive` 与 `unknown` 都按活处理——若把"问不出结果"当成死，会误
    跳过仍在运行的进程，方向正好反了。锁侧沿用同一安全方向（`unknown` 不破锁）。
    ★ Windows 的 `ERROR_ACCESS_DENIED(5)` 在共享辅助函数里会被折算成 `alive`，读取侧
    据此保留记录。★ 判活的唯一实现在 `canvas.process_status`（Windows 不走 `os.kill`）；
    pid 可能以 JSON 浮点形式出现（`Number.isInteger(2.0)` 为真），`int()` 收窄后再交给它。
    """
    if not _js_number_is_integer(pid) or pid <= 0:
        return False
    # 两态映射：只有 dead 才判死；alive / unknown ⇒ True。
    return process_status(int(pid)) != PROCESS_STATUS_DEAD


# ── 所有权快照───────────────────


@dataclass
class OwnerRecord:
    """所有权快照中的单条 owner 记录。"""

    node_ids: set[str]
    task_id: str
    attempt_id: str | None = None


@dataclass
class OwnershipSnapshot:
    """所有权快照的数据形状。"""

    state: str  # "absent" | "present" | "unknown"
    node_ids: set[str] = field(default_factory=set)
    owners: list[OwnerRecord] = field(default_factory=list)


def create_generation_ownership_snapshot(state: str = "absent") -> OwnershipSnapshot:
    return OwnershipSnapshot(state=state)


def default_generation_queue_root() -> Path:
    """生成队列表的根目录：优先 `STARDUST_DATA_DIR`，没有就回退 `~/StardustCanvas`。

    环境变量先 trim：空串和纯空白都视为未设置。写入侧 `engines/generation_ledger.py`
    的默认值继承本函数——这一处一改，读写两侧一起变，未来迁移数据根时不会出现两边各算一套的情况。
    """
    override = data_root()
    if override is not None:
        return Path(override)
    return Path(Path.home(), *STARDUST_ROOT_SEGMENTS)


async def _read_utf8_or_missing(file_path: Path, label: str) -> tuple[str | None, str | None]:
    """读 UTF-8 文本：文件不存在给 `(None, None)`（视为快照缺失）；读取失败给 `(None, err)`。"""
    try:
        return (await asyncio.to_thread(file_path.read_text, encoding="utf-8")), None
    except FileNotFoundError:
        return None, None
    except OSError as error:
        return None, str(error)


def _parse_ownership_json(raw: str, label: str) -> tuple[Any, str | None]:
    """对应 `JSON.parse`：解析失败返回 `(None, err)`；调用方据此记录 warn 并判 unknown。"""
    try:
        return json.loads(raw), None
    except (ValueError, RecursionError) as error:
        return None, str(error)


def is_queue_canvas_target(value: Any) -> bool:
    """队列记录校验：判断队列记录里的 canvasTarget 是否合法。

    三种 `kind` 各有自己的校验分支，未知 `kind` 直接 False。`=== void 0` 与
    `=== null` 须区分：`canvasTarget` 若显式为 `null`，按现有契约判假，整条记录随之无效。
    """
    if not isinstance(value, dict):
        return False
    kind = value.get("kind")
    if kind == "placeholder":
        placeholder_id = _js_member(value, "placeholderId")
        replace_node_id = _js_member(value, "replaceNodeId")
        return (
            placeholder_id is _MISSING or placeholder_id is None or is_non_empty_string(placeholder_id)
        ) and (
            replace_node_id is _MISSING or replace_node_id is None or is_non_empty_string(replace_node_id)
        )
    if kind == "image_slot":
        return (
            is_non_empty_string(value.get("nodeId"))
            and is_non_empty_string(value.get("slotId"))
            and value.get("mediaType") in (_IMAGE_TYPE, _VIDEO_TYPE)
        )
    if kind == "midjourney_batch":
        return (
            is_non_empty_string(value.get("nodeId"))
            and isinstance(value.get("slotIds"), list)
            and all(is_non_empty_string(item) for item in value["slotIds"])
        )
    return False


def is_queue_ownership_record(value: Any) -> bool:
    """队列所有权记录校验：校验一条队列所有权记录的字段形状。"""
    if not isinstance(value, dict):
        return False
    canvas_target = _js_member(value, "canvasTarget")
    valid_canvas_target = canvas_target is _MISSING or is_queue_canvas_target(canvas_target)
    process_id = value.get("processId")
    return (
        is_non_empty_string(value.get("id"))
        and is_non_empty_string(value.get("model"))
        and is_non_empty_string(value.get("backend"))
        and value.get("mediaType") in (_IMAGE_TYPE, _VIDEO_TYPE, _AUDIO_TYPE)
        and value.get("source") in ("canvas", "agent", "canvas_group", "unknown")
        and value.get("status") in ("queued", "running")
        and (_js_member(value, "workspaceDir") is _MISSING or is_non_empty_string(value.get("workspaceDir")))
        and (
            _js_member(value, "placeholderId") is _MISSING
            or value.get("placeholderId") is None
            or is_non_empty_string(value.get("placeholderId"))
        )
        and (_js_member(value, "replaceNodeId") is _MISSING or is_non_empty_string(value.get("replaceNodeId")))
        and valid_canvas_target
        and _js_is_number(value.get("enqueuedAt"))
        and _js_is_number(value.get("updatedAt"))
        and _js_number_is_integer(process_id)
        and (0 if process_id is None else process_id) > 0
    )


def is_active_telemetry(value: Any) -> bool:
    """active 记录校验：校验 active 记录里的 telemetry 形状。"""
    if not isinstance(value, dict):
        return False
    source_tool = _js_member(value, "sourceTool")
    terminal_outcome = _js_member(value, "terminalOutcome")
    terminal_claimed_at = _js_member(value, "terminalClaimedAt")
    return (
        value.get("source") in ("canvas", "canvas_group", "agent", "mcp", "unknown")
        and (source_tool is _MISSING or isinstance(source_tool, str))
        and isinstance(value.get("batchId"), str)
        and _js_is_number(value.get("outputIndex"))
        and _js_is_number(value.get("outputCount"))
        and _js_is_number(value.get("startedAt"))
        and (
            terminal_outcome is _MISSING
            or terminal_outcome in ("success", "failed", "cancel")
        )
        and (terminal_claimed_at is _MISSING or _js_is_number(terminal_claimed_at))
    )


def is_active_ownership_record(value: Any) -> bool:
    """校验一条 active 所有权记录。"""
    if not isinstance(value, dict):
        return False
    request = value.get("request")
    replace_node_id = _js_member(request, "replace_node_id") if isinstance(request, dict) else _MISSING
    placeholder_id = _js_member(value, "placeholderId")
    generation_attempt_id = _js_member(value, "generationAttemptId")
    recovery_phase = _js_member(value, "recoveryPhase")
    last_failure_disposition = _js_member(value, "lastFailureDisposition")
    last_error_code = _js_member(value, "lastErrorCode")
    last_failure_at = _js_member(value, "lastFailureAt")
    telemetry = _js_member(value, "telemetry")
    return (
        value.get("schemaVersion") == 2
        and is_non_empty_string(value.get("id"))
        and value.get("mediaType") in (_VIDEO_TYPE, _IMAGE_TYPE, _AUDIO_TYPE, _TEXT_TYPE)
        and is_non_empty_string(value.get("backend"))
        and is_non_empty_string(value.get("taskId"))
        and is_truthy(request)
        and isinstance(request, dict)
        and (replace_node_id is _MISSING or is_non_empty_string(replace_node_id))
        and (placeholder_id is _MISSING or placeholder_id is None or is_non_empty_string(placeholder_id))
        and (generation_attempt_id is _MISSING or is_non_empty_string(generation_attempt_id))
        and (
            recovery_phase is _MISSING
            or recovery_phase in ("cloud_pending", "local_materialization_pending", "needs_user_action")
        )
        and (
            last_failure_disposition is _MISSING
            or last_failure_disposition in (
                "cloud_transient",
                "local_transient",
                "unknown_after_submit",
                "shutdown",
            )
        )
        and (last_error_code is _MISSING or is_non_empty_string(last_error_code))
        and (last_failure_at is _MISSING or _js_is_number(last_failure_at))
        and (telemetry is _MISSING or is_active_telemetry(telemetry))
        and _js_is_number(value.get("startedAt"))
        and _js_is_number(value.get("updatedAt"))
        and _js_is_number(value.get("attempts"))
    )


def add_generation_queue_record_node_ids(ids: set[str], record: Any) -> None:
    """节点 id 收集：把一条队列记录涉及的节点 id 收进集合。"""
    if not isinstance(record, dict):
        return
    add_non_empty_string(ids, record.get("placeholderId"))
    add_non_empty_string(ids, record.get("replaceNodeId"))
    target = record.get("canvasTarget")
    if not isinstance(target, dict):
        return
    if target.get("kind") == "placeholder":
        add_non_empty_string(ids, target.get("placeholderId"))
        add_non_empty_string(ids, target.get("replaceNodeId"))
    if target.get("kind") == "image_slot":
        add_non_empty_string(ids, target.get("nodeId"))
        add_non_empty_string(ids, target.get("slotId"))
    if target.get("kind") == "midjourney_batch":
        add_non_empty_string(ids, target.get("nodeId"))
        for slot_id in target.get("slotIds") or []:
            add_non_empty_string(ids, slot_id)


async def read_active_generation_ownership(workspace_base_dir: Path | str) -> OwnershipSnapshot:
    """读取 active-generations 所有权快照。"""
    snapshot = create_generation_ownership_snapshot()
    file_path = internal_storage.internal_subpath(
        workspace_base_dir, ACTIVE_GENERATIONS_FILE
    )
    raw, error = await _read_utf8_or_missing(file_path, ACTIVE_GENERATIONS_FILE)
    if raw is None:
        if error is not None:
            logger.warning("Failed to read active-generations.json: %s", error)
            return create_generation_ownership_snapshot("unknown")
        return snapshot
    parsed, error = _parse_ownership_json(raw, ACTIVE_GENERATIONS_FILE)
    if error is not None:
        logger.warning("Failed to parse active-generations.json: %s", error)
        return create_generation_ownership_snapshot("unknown")
    if not isinstance(parsed, dict) or parsed.get("schemaVersion") != 2 or not isinstance(
        parsed.get("records"), list
    ):
        return create_generation_ownership_snapshot("unknown")
    snapshot.state = "present"
    for value in parsed["records"]:
        if not is_active_ownership_record(value):
            return create_generation_ownership_snapshot("unknown")
        node_ids: set[str] = set()
        add_non_empty_string(node_ids, value.get("placeholderId"))
        request = value.get("request")
        if isinstance(request, dict):
            add_non_empty_string(node_ids, request.get("replace_node_id"))
        snapshot.node_ids.update(node_ids)
        attempt_id = value.get("generationAttemptId")
        snapshot.owners.append(
            OwnerRecord(
                node_ids=node_ids,
                task_id=value["taskId"],
                attempt_id=attempt_id if is_non_empty_string(attempt_id) else None,
            )
        )
    return snapshot


async def read_generation_queue_ownership(
    *, workspace_base_dir: Path | str, queue_root_dir: Path | str
) -> OwnershipSnapshot:
    """读取队列所有权快照。

    队列文件所在根目录被提升为注入位置 `queue_root_dir`；默认值由
    `default_generation_queue_root` 给出，算法与默认路径保持一致。测试可把根目录
    指向临时目录，避免本机真实队列表干扰判定结果。
    """
    snapshot = create_generation_ownership_snapshot()
    # 队列是跨工作区的进程级全局表：两代目录都要读，旧进程写的在跑票不能由于
    # 写开关翻转就凭空消失。任一份文件坏掉仍按 fail-closed 判 unknown。
    seen_file = False
    normalized_workspace = os.path.abspath(os.fspath(workspace_base_dir))
    for relative_path in internal_storage.internal_relative_subpaths(
        GENERATION_QUEUE_FILE
    ):
        file_path = Path(queue_root_dir) / relative_path
        raw, error = await _read_utf8_or_missing(file_path, GENERATION_QUEUE_FILE)
        if raw is None:
            if error is not None:
                logger.warning(
                    "Failed to read generation-queue.json (%s): %s", file_path, error
                )
                return create_generation_ownership_snapshot("unknown")
            continue
        seen_file = True
        parsed, error = _parse_ownership_json(raw, GENERATION_QUEUE_FILE)
        if error is not None:
            logger.warning(
                "Failed to parse generation-queue.json (%s): %s", file_path, error
            )
            return create_generation_ownership_snapshot("unknown")
        if not isinstance(parsed, dict) or parsed.get("schemaVersion") != 1 or not isinstance(
            parsed.get("records"), list
        ):
            return create_generation_ownership_snapshot("unknown")
        # `path.resolve`（不解析符号链接、不要求存在）——不是 `realpath`。
        for value in parsed["records"]:
            if not is_queue_ownership_record(value):
                return create_generation_ownership_snapshot("unknown")
            if value["processId"] != os.getpid() and not _is_process_alive(value["processId"]):
                continue
            record_node_ids: set[str] = set()
            add_generation_queue_record_node_ids(record_node_ids, value)
            if record_node_ids and not is_non_empty_string(value.get("workspaceDir")):
                return create_generation_ownership_snapshot("unknown")
            if value.get("workspaceDir") and os.path.abspath(value["workspaceDir"]) != normalized_workspace:
                continue
            snapshot.node_ids.update(record_node_ids)
    if seen_file:
        snapshot.state = "present"
    return snapshot


async def read_generation_ownership_snapshots(
    *, workspace_base_dir: Path | str, queue_root_dir: Path | str | None = None
) -> tuple[OwnershipSnapshot, OwnershipSnapshot]:
    """双快照读取：同时给出 active 与 queue 两份快照。

    行为契约原本用 `Promise.all` 并发读两个文件；此处改成顺序 await——两边各自兜错、
    互不取消，可观察到的结果一致。
    """
    active = await read_active_generation_ownership(workspace_base_dir)
    queue = await read_generation_queue_ownership(
        workspace_base_dir=workspace_base_dir,
        queue_root_dir=queue_root_dir
        if queue_root_dir is not None
        else default_generation_queue_root(),
    )
    return active, queue


# ── 所有权 / receipt 纯函数───────────────────────


def owns_generation_node(
    node: Any, active: OwnershipSnapshot, queue: OwnershipSnapshot, in_process: Container[str]
) -> bool:
    """归属判断：判断某个节点是否被当前所有权认领。

    先看两条快捷路径（inProcess 与 queue.nodeIds）；不命中时改用 attemptId 认主，
    若节点没有 attemptId，则以节点 id 或 taskId 去匹配任意 owner。
    """
    if not isinstance(node, dict):
        return False
    node_id = node.get("id")
    if node_id in in_process or node_id in queue.node_ids:
        return True
    data = _js_member(node, "data")
    attempt_id = (
        data.get("generationAttemptId")
        if isinstance(data, dict) and is_non_empty_string(data.get("generationAttemptId"))
        else None
    )
    task_id = (
        data.get("cloudTaskId")
        if isinstance(data, dict) and is_non_empty_string(data.get("cloudTaskId"))
        else None
    )
    for owner in active.owners:
        if attempt_id is not None:
            if owner.attempt_id == attempt_id:
                return True
            continue
        if node_id in owner.node_ids or (task_id is not None and owner.task_id == task_id):
            return True
    return False


_SETTLED_UNKNOWN_STRIPPED_KEYS: Final = ("retryPayload", "error")


def _node_without_data(node: Any) -> dict[str, Any]:
    """取节点除 data 之外的其余键；传入非对象时返回空对象。"""
    if not isinstance(node, dict):
        return {}
    return {key: value for key, value in node.items() if key != "data"}


def _unknown_state_data(data: dict[str, Any], error_message: str) -> dict[str, Any]:
    """构造未知态 data：移除重试与错误两个键，再写 status_unknown 和错误消息。"""
    return {
        **_strip_keys(data, _SETTLED_UNKNOWN_STRIPPED_KEYS),
        "status": "status_unknown",
        "errorMessage": error_message,
    }


def settle_generation_state_unknown(node: Any, error_message: str) -> dict[str, Any]:
    """把节点转为“状态未知”：去掉 retryPayload 与 error，写入 status_unknown 和消息。

    除 data 内的这两处变化外，节点其余键保持原样，不增不减。
    """
    data = _nullish_or_empty(_js_member(node, "data"))
    return {**_node_without_data(node), "data": _unknown_state_data(data, error_message)}


def has_durable_generation_identity(node: Any) -> bool:
    """持久身份判定：三个持久身份字段里只要有一个非空字符串即为真。"""
    data = _js_member(node if isinstance(node, dict) else None, "data")
    if not isinstance(data, dict):
        return False
    return any(
        is_non_empty_string(data.get(key))
        for key in ("generationAttemptId", "cloudTaskId", "providerTaskId")
    )


def read_generation_task_receipt(node: Any) -> dict[str, Any] | None:
    """从节点 data 里读出合法的生成任务回执。"""
    if not isinstance(node, dict):
        return None
    data = _js_member(node, "data")
    if not isinstance(data, dict):
        return None
    raw = data.get("generationTaskReceipt")
    if not isinstance(raw, dict):
        return None
    if not is_non_empty_string(raw.get("taskId")) or not is_non_empty_string(raw.get("backend")):
        return None
    if raw.get("mediaType") not in (_IMAGE_TYPE, _VIDEO_TYPE, _AUDIO_TYPE):
        return None
    if not _js_is_number(raw.get("submittedAt")) or not _js_number_is_finite(raw.get("submittedAt")):
        return None
    current_attempt_id = data.get("generationAttemptId")
    receipt_attempt_id = raw.get("generationAttemptId")
    if (
        is_non_empty_string(current_attempt_id)
        and is_non_empty_string(receipt_attempt_id)
        and current_attempt_id != receipt_attempt_id
    ):
        return None
    receipt: dict[str, Any] = {
        "taskId": raw["taskId"],
        "backend": raw["backend"],
        "mediaType": raw["mediaType"],
        "submittedAt": raw["submittedAt"],
    }
    if is_non_empty_string(receipt_attempt_id):
        receipt["generationAttemptId"] = receipt_attempt_id
    return receipt


def matches_generation_refund_fence(node: Any, fence: Any) -> bool:
    """这次退款是否仍属于
    当前尝试；若不属于，就**禁止写入**。

    ## 调用方

    退款对账服务有两个调用方：一处写退款状态（不匹配时记录 warn，且**不写退款
    状态**）；另一处标记补查无结论（不匹配时把节点视为已了结，不再补查）。终局
    恢复逻辑则从未调用它——那边比较的是自己的 cloudTaskId 字段。

    ⚠️ 因此本函数在**本仓库今天没有调用方**：上述两个服务方法对应的路由（写退款
    状态 / 标记补查无结论）尚未实现。把它落地的理由是"原行为有调用方，且那两条
    路由属于生成闭环的剩余工作"，而非"当前就需它"——这一笔是**补上欠账**，并非新开通路。

    ## 三条判据

    1. 假值按 JS 真值判断：`0` / `""` / `null` / `undefined` 都视为"没给"，
       `[]` / `{}` 视为"给了"——因此空数组 fence 不会触发早退；
    2. 三个不等判断都是严格不等：左侧一定已是字符串（前面用非空字符串筛过），
       Python 的 `!=` 与 JS 结果一致；危险的那格（`True == 1` 而 JS 判不等）到不了
       此处；
    3. 读取从 `node.data` 起步、不带可选链：`node` 若是 `null` 就抛 TypeError，
       此处同样照抛。**顺序承重**：fence 的早退发生在它此前，因此 fence 为假值时
       `node: null` 不会抛。

    ⚠️ 另一处读 receipt 的函数对非映射 node 返回 `None`，与本函数不同；回归语料没有 `null` 这一处，
    仅作记录。本函数不受影响：`node.data` 那一句在前，同一输入会先抛。
    """
    attempt_fence = _js_member(fence, "generationAttemptId")
    task_fence = _js_member(fence, "taskId")
    # `undefined` 在 JS 里是**假值**，而本模块的哨兵不是——先归一成 `None`
    # （`is_truthy(_MISSING)` 会回 True，那与既有行为相反）。
    if attempt_fence is _MISSING:
        attempt_fence = None
    if task_fence is _MISSING:
        task_fence = None
    if not is_truthy(fence) or (
        not is_truthy(attempt_fence) and not is_truthy(task_fence)
    ):
        return True
    if node is None:
        raise TypeError("Cannot read properties of null (reading 'data')")
    data = _js_member(node, "data")
    raw_attempt_id = data.get("generationAttemptId") if isinstance(data, dict) else None
    current_attempt_id = raw_attempt_id if is_non_empty_string(raw_attempt_id) else None
    receipt = read_generation_task_receipt(node)
    if is_truthy(attempt_fence):
        if current_attempt_id is not None and current_attempt_id != attempt_fence:
            return False
        if current_attempt_id is None:
            receipt_attempt_id = _js_member(receipt, "generationAttemptId")
            if is_truthy(receipt_attempt_id):
                if receipt_attempt_id != attempt_fence:
                    return False
            elif not is_truthy(task_fence) or _js_member(receipt, "taskId") != task_fence:
                return False
    if (
        is_truthy(task_fence)
        and receipt is not None
        and receipt.get("taskId") != task_fence
    ):
        return False
    if (
        is_truthy(task_fence)
        and receipt is None
        and (not is_truthy(attempt_fence) or current_attempt_id is None)
    ):
        return False
    return True


def is_receipt_without_ledger_record(receipt: Any, active: OwnershipSnapshot) -> bool:
    """无账本回执判定：回执的 taskId 不在当前 owner 里。"""
    if not isinstance(receipt, dict):
        return False
    return not any(owner.task_id == receipt.get("taskId") for owner in active.owners)


def collect_generation_receipt_orphan(
    node: Any, active: OwnershipSnapshot, sink: list[dict[str, Any]]
) -> bool:
    """孤儿收集：把无账本归属的回执收进孤儿清单。"""
    receipt = read_generation_task_receipt(node)
    if receipt is None or not is_receipt_without_ledger_record(receipt, active):
        return False
    data = _js_member(node, "data")
    retry_payload = data.get("retryPayload") if isinstance(data, dict) else None
    orphan: dict[str, Any] = {"nodeId": node.get("id") if isinstance(node, dict) else None, "receipt": receipt}
    if is_truthy(retry_payload):
        orphan["retryPayload"] = retry_payload
    sink.append(orphan)
    return True


def collect_refund_recheck_candidate(
    node: Any, active: OwnershipSnapshot, sink: list[dict[str, Any]]
) -> None:
    """补查候选收集：收集需要补查退款状态的候选。"""
    if not isinstance(node, dict):
        return
    data = _js_member(node, "data")
    if not isinstance(data, dict):
        return
    if data.get("status") != "error":
        return
    refund = data.get("refundStatus")
    if refund == "refunded" or refund == "none":
        return
    if refund is None and _js_is_number(data.get("refundRecheckedAt")):
        return
    receipt = read_generation_task_receipt(node)
    if receipt is None or not is_receipt_without_ledger_record(receipt, active):
        return
    retry_payload = _js_member(data, "retryPayload")
    if retry_payload is _MISSING:
        return
    sink.append({"nodeId": node.get("id"), "receipt": receipt, "retryPayload": retry_payload})


def decide_settled_generation_node_action(
    node: Any, active: OwnershipSnapshot, queue: OwnershipSnapshot, in_process: Container[str]
) -> str | None:
    """决定已结算节点该怎么处理。

    `retryPayload` 的键不存在、或者值是 `undefined` 时**跳过**；显式写 `null` 仍会
    进入 reclaim（`null` 与 `undefined` 不是一回事）。
    """
    data = _js_member(node if isinstance(node, dict) else None, "data")
    if not isinstance(data, dict):
        return None
    status = data.get("status")
    if status != "recoverable_error" and status != "status_unknown":
        return None
    receipt = read_generation_task_receipt(node)
    retry_payload = _js_member(data, "retryPayload")
    if receipt is not None and is_receipt_without_ledger_record(receipt, active) and retry_payload is not _MISSING:
        return "reclaim_receipt"
    if status == "recoverable_error" and not owns_generation_node(node, active, queue, in_process):
        return "demote_to_unknown"
    return "keep"


def has_generation_ownership_conflict(node: Any, active: OwnershipSnapshot) -> bool:
    """所有权冲突判定：同一节点是否被另一个 attempt 同时认领。"""
    if not isinstance(node, dict):
        return False
    data = _js_member(node, "data")
    if not isinstance(data, dict):
        return False
    attempt_id = data.get("generationAttemptId") if is_non_empty_string(data.get("generationAttemptId")) else None
    if attempt_id is None:
        return False
    task_id = data.get("cloudTaskId") if is_non_empty_string(data.get("cloudTaskId")) else None
    for owner in active.owners:
        if owner.attempt_id is not None and owner.attempt_id != attempt_id and (
            node.get("id") in owner.node_ids
            or (task_id is not None and owner.task_id == task_id)
        ):
            return True
    return False


# ── 退款 / 终态迁移───────────────────────────────


def legacy_terminal_candidate(
    node: Any, active: OwnershipSnapshot, queue: OwnershipSnapshot, in_process: Container[str]
) -> dict[str, Any] | None:
    """终态迁移候选须同时满足六道判定依据，否则返回 `None`：退款状态成对出现
    （`status_unknown`＋`refunded`，或 `error`＋`pending`）；所有权快照不得为 `unknown`，
    且节点无归属（被 id 表、所有权冲突或在跑任一命中就排除）；没有生成台账回执；
    `cloudTaskId` 是正整数串且不超过上限；`generationAttemptId` 不得为空；
    `cloudTraceId` 须是 32 位十六进制；`params.model_name` 不能为空，媒体类型限图、视频或音频。"""
    if not isinstance(node, dict):
        return None
    data = _nullish_or_empty(_js_member(node, "data"))
    status = data.get("status")
    refund_status = data.get("refundStatus")
    if not (
        status == "status_unknown" and refund_status == "refunded"
        or status == "error" and refund_status == "pending"
    ):
        return None
    if (
        active.state == "unknown"
        or queue.state == "unknown"
        or node.get("id") in active.node_ids
        or has_generation_ownership_conflict(node, active)
        or owns_generation_node(node, active, queue, in_process)
        or read_generation_task_receipt(node) is not None
        or not isinstance(data.get("cloudTaskId"), str)
        or re.fullmatch(r"[1-9][0-9]{0,18}", data.get("cloudTaskId")) is None
        or int(data["cloudTaskId"]) > MAX_CLOUD_TASK_ID
        or not isinstance(data.get("generationAttemptId"), str)
        or not trim_text(data["generationAttemptId"])
        or not isinstance(data.get("cloudTraceId"), str)
        or re.fullmatch(r"[a-fA-F0-9]{32}", data.get("cloudTraceId")) is None
    ):
        return None
    params = data.get("params")
    model_name = params.get("model_name") if isinstance(params, dict) else None
    media_type = data.get("mediaType") if data.get("mediaType") is not None else node.get("type")
    if (
        not isinstance(model_name, str)
        or not trim_text(model_name)
        or media_type not in (_IMAGE_TYPE, _VIDEO_TYPE, _AUDIO_TYPE)
    ):
        return None
    return {
        "nodeId": node.get("id"),
        "cloudTaskId": data["cloudTaskId"],
        "generationAttemptId": data["generationAttemptId"],
        "modelName": model_name,
        "mediaType": media_type,
    }


def is_string_array(value: Any) -> bool:
    """判断是否为列表，且其中每个元素都是字符串。"""
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def read_retry_payload(value: Any, receipt: dict[str, Any]) -> dict[str, Any] | None:
    """重试载荷校验：校验并整理重试载荷。"""
    if not isinstance(value, dict):
        return None
    kind = value.get("kind")
    source_node_id = value.get("sourceNodeId")
    prompt = value.get("prompt")
    model_id = value.get("modelId")
    params = value.get("params")
    backend = _js_member(value, "backend")
    if (
        kind != receipt["mediaType"]
        or not isinstance(source_node_id, str)
        or not source_node_id
        or not isinstance(prompt, str)
        or not isinstance(model_id, str)
        or not model_id
        or not is_truthy(params)
        or not isinstance(params, dict)
        or (backend is not _MISSING and backend != receipt["backend"])
    ):
        return None
    cleaned_params: dict[str, str] = {}
    for key, item in params.items():
        if not isinstance(item, str):
            return None
        cleaned_params[key] = item
    for key in ("imagePaths", "videoPaths", "audioPaths", "textPaths"):
        if _js_member(value, key) is not _MISSING and not is_string_array(value.get(key)):
            return None
    base: dict[str, Any] = {
        "sourceNodeId": source_node_id,
        "prompt": prompt,
        "modelId": model_id,
        "params": cleaned_params,
    }
    if isinstance(value.get("displayPrompt"), str):
        base["displayPrompt"] = value["displayPrompt"]
    if is_string_array(value.get("textPaths")):
        base["textPaths"] = value["textPaths"]
    if kind == "image" and is_string_array(value.get("imagePaths")):
        return {**base, "kind": "image", "imagePaths": value["imagePaths"]}
    if (
        kind == "video"
        and is_string_array(value.get("imagePaths"))
        and is_string_array(value.get("videoPaths"))
        and is_string_array(value.get("audioPaths"))
    ):
        return {
            **base,
            "kind": "video",
            "imagePaths": value["imagePaths"],
            "videoPaths": value["videoPaths"],
            "audioPaths": value["audioPaths"],
        }
    if kind == "audio":
        audio_payload: dict[str, Any] = {**base, "kind": "audio"}
        if is_string_array(value.get("imagePaths")):
            audio_payload["imagePaths"] = value["imagePaths"]
        if is_string_array(value.get("audioPaths")):
            audio_payload["audioPaths"] = value["audioPaths"]
        return audio_payload
    return None


def is_in_flight_generation_node(node: Any) -> bool:
    """节点类型与状态是否属于在途生成。"""
    if not isinstance(node, dict):
        return False
    if node.get("type") not in (_PLACEHOLDER_TYPE, _IMAGE_TYPE, _VIDEO_TYPE, _AUDIO_TYPE):
        return False
    data = _js_member(node, "data")
    if not isinstance(data, dict):
        return False
    status = data.get("status")
    return isinstance(status, str) and status in ("pending", "generating", "loading")


def plan_refunded_generation_reconciliation(
    node: Any,
    active: OwnershipSnapshot,
    queue: OwnershipSnapshot,
    in_process: Container[str],
    unknown_message: str,
) -> dict[str, Any] | None:
    """为已退款节点规划一次对账。"""
    receipt = read_generation_task_receipt(node)
    node_data = _js_member(node if isinstance(node, dict) else None, "data")
    refund_status = node_data.get("refundStatus") if isinstance(node_data, dict) else None
    if (
        active.state == "unknown"
        or queue.state == "unknown"
        or not is_in_flight_generation_node(node)
        or not has_durable_generation_identity(node) and receipt is None
        or refund_status != "refunded"
        or node.get("id") in active.node_ids
        or has_generation_ownership_conflict(node, active)
        or receipt is not None and any(owner.task_id == receipt["taskId"] for owner in active.owners)
        or owns_generation_node(node, active, queue, in_process)
    ):
        return None
    retry_payload = (
        read_retry_payload(node_data.get("retryPayload"), receipt) if receipt is not None else None
    )
    recovery = (
        {"nodeId": node.get("id"), "receipt": receipt, "retryPayload": retry_payload}
        if receipt is not None and retry_payload is not None
        else None
    )
    next_data = _strip_keys(_nullish_or_empty(node_data), ("error", "retryPayload"))
    next_data["status"] = "status_unknown"
    next_data["errorMessage"] = unknown_message
    if recovery is not None:
        next_data["retryPayload"] = retry_payload
    next_node = dict(node)
    next_node["data"] = next_data
    return {**{"node": next_node}, **({"recovery": recovery} if recovery is not None else {})}


# ── 时间戳────────────────────────────────────────


def read_timestamp_ms(value: Any) -> float | None:
    """把时间值读成毫秒时间戳。"""
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return None
    timestamp = js_date_parse_ms(value) if isinstance(value, str) else float(value)
    return timestamp if math.isfinite(timestamp) else None


def _find_target_edge(edges: Any, node_id: Any) -> dict[str, Any] | None:
    """从边表里取出第一条 target 等于该节点的边；边表不是数组或找不到时返回 None。"""
    if not isinstance(edges, list):
        return None
    for candidate in edges:
        if isinstance(candidate, dict) and candidate.get("target") == node_id:
            return candidate
    return None


def read_placeholder_started_at_ms(data: Any, edge: Any) -> float | None:
    """占位卡起始时间读取：优先读 data.createdAt，缺失时改读边的 data.time。

    ⚠️ 开头直接取 `data.createdAt`（不经可选链）：若 `data` 是 `null`，就会抛
    TypeError（回归真跑抓到过，记为 THREW），此处保持照抛。数组、字符串等装箱取值
    得到 undefined，于是改走边那一支。两个调用点（text / placeholder）都先过了 status
    判定依据，null 到不了此处；照抛是为让函数契约与调用侧语义一致。
    """
    if data is None:
        raise TypeError("Cannot read properties of null (reading 'createdAt')")
    created_at_ms = read_timestamp_ms(data.get("createdAt")) if isinstance(data, dict) else None
    if created_at_ms is not None:
        return created_at_ms
    edge_data = _js_member(edge, "data") if isinstance(edge, dict) else _MISSING
    return read_timestamp_ms(edge_data.get("time")) if isinstance(edge_data, dict) else None


# ── 清扫规划器────────────────────────────────────


@dataclass(frozen=True)
class SweepPlan:
    """清扫规划的结果类型，由 `plan_stale_generation_sweep` 产出。"""

    nodes: list[Any]
    stale_count: int
    orphan_count: int
    timestamp_backfill_count: int
    receipt_orphans: list[dict[str, Any]]
    refund_rechecks: list[dict[str, Any]]
    settled_nodes: list[dict[str, Any]]
    legacy_terminal_candidates: list[dict[str, Any]]


@dataclass
class _SweepState:
    """单次清扫的累计状态，包含三个计数器和三份清单。"""

    now: float
    now_iso: str
    stale_count: int = 0
    orphan_count: int = 0
    timestamp_backfill_count: int = 0
    receipt_orphans: list[dict[str, Any]] = field(default_factory=list)
    refund_rechecks: list[dict[str, Any]] = field(default_factory=list)
    settled_nodes: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class _SweepContext:
    """逐节点清扫时共享的注入点与判定函数。"""

    state: _SweepState
    allow_orphan_sweep: bool
    active_ownership: OwnershipSnapshot
    queue_ownership: OwnershipSnapshot
    in_process: Container[str]
    unknown_message: str
    stale_message: str
    log_error_state: Callable[[MutableMapping[str, Any]], None]
    edges: Any

    def claim_by_receipt(self, node: Any) -> bool:
        return collect_generation_receipt_orphan(
            node, self.active_ownership, self.state.receipt_orphans
        )

    def is_owned(self, node: Any) -> bool:
        return owns_generation_node(
            node, self.active_ownership, self.queue_ownership, self.in_process
        ) or self.claim_by_receipt(node)

    def has_recoverable_identity(self, node: Any) -> bool:
        return has_durable_generation_identity(
            node
        ) and not has_generation_ownership_conflict(node, self.active_ownership)

    def mark_state_unknown(self, node: Any) -> dict[str, Any]:
        self.state.orphan_count += 1
        next_node = settle_generation_state_unknown(node, self.unknown_message)
        self.state.settled_nodes.append(next_node)
        return next_node

    def started_age_extra(self, started_at_ms: float | None) -> str:
        started_text = (
            _js_number_text(started_at_ms) if started_at_ms is not None else "<none>"
        )
        age_text = (
            str(int(self.state.now - started_at_ms))
            if started_at_ms is not None
            else "<unknown>"
        )
        return (
            f"startedAtMs={started_text} ageMs={age_text} "
            f"active={len(self.active_ownership.node_ids)} "
            f"queue={len(self.queue_ownership.node_ids)}"
        )

    def log_error(
        self,
        writer: str,
        node: Any,
        message: str,
        extra: str,
        data: Any = _MISSING,
    ) -> None:
        payload: dict[str, Any] = {
            "writer": writer,
            "nodeId": node.get("id") if isinstance(node, dict) else None,
            "node": node,
            "errorMessage": message,
            "extra": extra,
        }
        if data is not _MISSING:
            payload["data"] = data
        self.log_error_state(payload)

    def demote_stale(
        self,
        node: dict[str, Any],
        data: dict[str, Any],
        *,
        started_at_ms: float | None,
        writer: str,
        data_for_log: Any,
        strip_error: bool,
        count_orphan: bool = True,
    ) -> dict[str, Any]:
        """把无人认领的在途节点转为 status_unknown（可顺带去掉 error 键）并登记。"""
        if count_orphan:
            self.state.orphan_count += 1
        base_data = _strip_keys(data, ("error",)) if strip_error else data
        next_node = {
            **_node_without_data(node),
            "data": {
                **base_data,
                "status": "status_unknown",
                "errorMessage": self.stale_message,
            },
        }
        self.log_error(
            writer,
            node,
            self.stale_message,
            self.started_age_extra(started_at_ms),
            data=data_for_log,
        )
        self.state.settled_nodes.append(next_node)
        return next_node

    def sweep_node(self, node: Any) -> Any:
        """按节点类型分派清扫动作；refunded、recheck、settled 三段公共前置先执行。"""
        if not isinstance(node, dict):
            return node
        settled = self.apply_shared_sweep_steps(node)
        if settled is not None:
            return settled
        node_type = node.get("type")
        if node_type == _TEXT_TYPE:
            return self.sweep_text_node(node)
        if node_type in (_IMAGE_TYPE, _VIDEO_TYPE, _AUDIO_TYPE):
            return self.sweep_media_node(node)
        if node_type == _PLACEHOLDER_TYPE:
            return self.sweep_placeholder_node(node)
        return node

    def apply_shared_sweep_steps(self, node: dict[str, Any]) -> dict[str, Any] | None:
        """执行三段公共前置；命中则返回处理后的节点，否则返回 None。"""
        refunded = (
            plan_refunded_generation_reconciliation(
                node,
                self.active_ownership,
                self.queue_ownership,
                self.in_process,
                self.unknown_message,
            )
            if self.allow_orphan_sweep
            else None
        )
        if refunded is not None:
            self.state.orphan_count += 1
            self.state.settled_nodes.append(refunded["node"])
            if refunded.get("recovery") is not None:
                self.state.receipt_orphans.append(refunded["recovery"])
            return refunded["node"]

        if self.allow_orphan_sweep:
            collect_refund_recheck_candidate(
                node, self.active_ownership, self.state.refund_rechecks
            )

        settled_action = (
            decide_settled_generation_node_action(
                node, self.active_ownership, self.queue_ownership, self.in_process
            )
            if self.allow_orphan_sweep
            else None
        )
        if settled_action is None:
            return None
        if settled_action == "reclaim_receipt":
            self.claim_by_receipt(node)
        if settled_action == "demote_to_unknown":
            self.log_error(
                "canvas-sweep-demote-recoverable",
                node,
                self.unknown_message,
                f"active={len(self.active_ownership.node_ids)} "
                f"queue={len(self.queue_ownership.node_ids)}",
            )
            return self.mark_state_unknown(node)
        return node

    def sweep_text_node(self, node: dict[str, Any]) -> Any:
        if not self.allow_orphan_sweep:
            return node
        node_data = _js_member(node, "data")
        data = node_data if isinstance(node_data, dict) else None
        if data is None or data.get("status") != "generating":
            return node
        if self.is_owned(node):
            return node
        started_at_ms = read_placeholder_started_at_ms(data, None)
        if (
            started_at_ms is not None
            and self.state.now - started_at_ms <= PLACEHOLDER_ORPHAN_GRACE_MS
        ):
            return node
        if self.has_recoverable_identity(node):
            return self.mark_state_unknown(node)
        return self.demote_stale(
            node,
            data,
            started_at_ms=started_at_ms,
            writer="canvas-sweep-orphan-text",
            data_for_log=data,
            strip_error=False,
        )

    def sweep_media_node(self, node: dict[str, Any]) -> Any:
        if not self.allow_orphan_sweep:
            return node
        node_data = _js_member(node, "data")
        data = _nullish_or_empty(node_data)
        status = data.get("status")
        if status != "generating" and status != "pending":
            return node
        if self.is_owned(node):
            return node
        started_at_ms = read_placeholder_started_at_ms(data, None)
        if (
            started_at_ms is not None
            and self.state.now - started_at_ms <= PLACEHOLDER_ORPHAN_GRACE_MS
        ):
            return node
        if self.has_recoverable_identity(node):
            return self.mark_state_unknown(node)
        return self.demote_stale(
            node,
            data,
            started_at_ms=started_at_ms,
            writer="canvas-sweep-orphan-media",
            data_for_log=node_data,
            strip_error=True,
        )

    def sweep_placeholder_node(self, node: dict[str, Any]) -> Any:
        node_id = node.get("id")
        node_data = _js_member(node, "data")
        if not is_truthy(node_data):
            return node
        status = _js_member(node_data, "status")
        if status != "generating" and status != "pending":
            return node
        data = node_data if isinstance(node_data, dict) else {}
        started_at_ms = read_placeholder_started_at_ms(
            data, _find_target_edge(self.edges, node_id)
        )
        if self.is_owned(node):
            return node
        if self.allow_orphan_sweep and started_at_ms is not None:
            if self.state.now - started_at_ms > PLACEHOLDER_ORPHAN_GRACE_MS:
                if self.has_recoverable_identity(node):
                    return self.mark_state_unknown(node)
                return self.demote_stale(
                    node,
                    data,
                    started_at_ms=started_at_ms,
                    writer="canvas-sweep-orphan-placeholder",
                    data_for_log=data,
                    strip_error=True,
                )
            return node
        if started_at_ms is None:
            self.state.timestamp_backfill_count += 1
            return {**node, "data": {**data, "createdAt": self.state.now_iso}}
        if self.state.now - started_at_ms > PLACEHOLDER_STALE_MS:
            self.state.stale_count += 1
            return self.demote_stale(
                node,
                data,
                started_at_ms=started_at_ms,
                writer="canvas-sweep-stale-placeholder",
                data_for_log=data,
                strip_error=True,
                count_orphan=False,
            )
        return node


def _collect_legacy_terminal_candidates(
    nodes: Sequence[Any],
    active_ownership: OwnershipSnapshot,
    queue_ownership: OwnershipSnapshot,
    in_process: Container[str],
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for node in nodes:
        candidate = legacy_terminal_candidate(
            node, active_ownership, queue_ownership, in_process
        )
        if candidate is not None:
            candidates.append(candidate)
    return candidates


def _assemble_sweep_plan(
    state: _SweepState,
    mapped_nodes: list[Any],
    active_ownership: OwnershipSnapshot,
    queue_ownership: OwnershipSnapshot,
    in_process: Container[str],
) -> SweepPlan:
    return SweepPlan(
        nodes=mapped_nodes,
        stale_count=state.stale_count,
        orphan_count=state.orphan_count,
        timestamp_backfill_count=state.timestamp_backfill_count,
        receipt_orphans=state.receipt_orphans,
        refund_rechecks=state.refund_rechecks,
        settled_nodes=state.settled_nodes,
        legacy_terminal_candidates=_collect_legacy_terminal_candidates(
            mapped_nodes, active_ownership, queue_ownership, in_process
        ),
    )


def plan_stale_generation_sweep(
    canvas: CanvasFile,
    allow_orphan_sweep: bool,
    *,
    active_ownership: OwnershipSnapshot,
    queue_ownership: OwnershipSnapshot,
    in_process: Container[str],
    unknown_message: str,
    stale_message: str,
    log_error_state: Callable[[MutableMapping[str, Any]], None],
) -> SweepPlan:
    """清扫规划入口：先跑公共前置，再按节点类型分派，最后汇总成一份 SweepPlan。

    判定按固定次序推进：先 refunded，再 reclaim/refund 候选，然后是 settled 动作，
    最后按节点类型分派（text、media、placeholder）。有可恢复身份的节点优先写 unknownMessage；
    其余节点写 status_unknown 加 staleMessage。
    """
    now = time.time() * 1000
    state = _SweepState(now=now, now_iso=_js_now_iso_ms(now))
    context = _SweepContext(
        state=state,
        allow_orphan_sweep=allow_orphan_sweep,
        active_ownership=active_ownership,
        queue_ownership=queue_ownership,
        in_process=in_process,
        unknown_message=unknown_message,
        stale_message=stale_message,
        log_error_state=log_error_state,
        edges=canvas.get("edges") if isinstance(canvas, dict) else None,
    )
    mapped_nodes = [context.sweep_node(node) for node in canvas["nodes"]]
    return _assemble_sweep_plan(
        state, mapped_nodes, active_ownership, queue_ownership, in_process
    )


# ── 运行期回收无主占位卡（在线、不重载）────────────────────────
#
# 冷加载的 `expire_stale_placeholders` 只在进程第一次读画布时跑一次；应用保持打开时，
# 一张请求早已死掉、队列/台账里也没有归属的占位卡会永远停在 `generating`（出现时的样子：
# 25 分钟、`/queue` 0/0、日志只有 `added`）。这一组函数补的是"运行中的第二触发点"。


@dataclass(frozen=True)
class OrphanPlaceholderSweepPlan:
    """运行期孤儿占位卡清扫的结果：更新后的画布与回收清单，均为纯数据（由 `plan_orphan_placeholder_sweep` 产出）。"""

    canvas: CanvasFile
    reclaimed_node_ids: list[str]
    removed_edge_ids: list[Any]
    kept_in_flight_count: int


def _ownership_is_unknown(
    active_ownership: OwnershipSnapshot, queue_ownership: OwnershipSnapshot
) -> bool:
    return (
        active_ownership.state == "unknown" or queue_ownership.state == "unknown"
    )


def _runtime_orphan_candidate_id(
    node: Any,
    edges: Any,
    *,
    active_ownership: OwnershipSnapshot,
    queue_ownership: OwnershipSnapshot,
    in_process_ids: Container[str],
    now_ms: float,
    grace_ms: float,
) -> str | None:
    """检查占位卡能否通过运行期回收的四道闸；通过时返回节点 id。"""
    if not isinstance(node, dict):
        return None
    if node.get("type") != _PLACEHOLDER_TYPE:
        return None
    data = _js_member(node, "data")
    if not isinstance(data, dict):
        return None
    if data.get("status") not in ("generating", "pending"):
        return None
    node_id = node.get("id")
    if not isinstance(node_id, str) or node_id == "":
        return None
    if node_id in in_process_ids:
        return None
    if owns_generation_node(node, active_ownership, queue_ownership, in_process_ids):
        return None
    started_at_ms = read_placeholder_started_at_ms(
        data, _find_target_edge(edges, node_id)
    )
    if started_at_ms is None:
        return None
    if now_ms - started_at_ms <= grace_ms:
        return None
    return node_id


def _reclaim_placeholders(
    canvas: CanvasFile, candidates: Sequence[str]
) -> tuple[CanvasFile, list[str], list[Any]]:
    """依次移除候选占位卡，返回更新后的画布和回收清单。"""
    working: CanvasFile = canvas
    reclaimed: list[str] = []
    removed_edge_ids: list[Any] = []
    for placeholder_id in candidates:
        outcome = remove_placeholder(working, placeholder_id)
        if not outcome["removedNodeIds"]:
            continue
        working = outcome["canvas"]
        reclaimed.extend(outcome["removedNodeIds"])
        removed_edge_ids.extend(outcome["removedEdgeIds"])
    return working, reclaimed, removed_edge_ids


def plan_orphan_placeholder_sweep(
    canvas: CanvasFile,
    *,
    active_ownership: OwnershipSnapshot,
    queue_ownership: OwnershipSnapshot,
    in_process_ids: Container[str],
    now_ms: float,
    grace_ms: float = RUNTIME_PLACEHOLDER_ORPHAN_GRACE_MS,
) -> OrphanPlaceholderSweepPlan:
    """规划运行期可回收的无主占位卡；纯函数，不产生任何 I/O。

    两份所有权快照只要有一份是 unknown，整批都不动（fail-closed）。否则每张卡依次
    过四道闸：形态、本进程未认领、所有权快照未认领、年龄超过宽限窗；没有时间戳的
    卡同样不动。回收统一走 `remove_placeholder`（连同两端边一起移除），不会把卡改成 status_unknown。
    """
    if _ownership_is_unknown(active_ownership, queue_ownership):
        return OrphanPlaceholderSweepPlan(
            canvas=canvas,
            reclaimed_node_ids=[],
            removed_edge_ids=[],
            kept_in_flight_count=_count_in_flight_placeholders(canvas),
        )

    edges = canvas.get("edges") if isinstance(canvas, dict) else None
    candidates: list[str] = []
    for node in canvas["nodes"]:
        candidate_id = _runtime_orphan_candidate_id(
            node,
            edges,
            active_ownership=active_ownership,
            queue_ownership=queue_ownership,
            in_process_ids=in_process_ids,
            now_ms=now_ms,
            grace_ms=grace_ms,
        )
        if candidate_id is not None:
            candidates.append(candidate_id)

    working, reclaimed, removed_edge_ids = _reclaim_placeholders(canvas, candidates)
    return OrphanPlaceholderSweepPlan(
        canvas=working,
        reclaimed_node_ids=reclaimed,
        removed_edge_ids=removed_edge_ids,
        kept_in_flight_count=_count_in_flight_placeholders(working),
    )


def _count_in_flight_placeholders(canvas: Any) -> int:
    """统计在途占位卡：类型为 `placeholder`，且状态属于 `pending/generating/loading`。"""
    if not isinstance(canvas, dict) or not isinstance(canvas.get("nodes"), list):
        return 0
    count = 0
    for node in canvas["nodes"]:
        if not isinstance(node, dict) or node.get("type") != _PLACEHOLDER_TYPE:
            continue
        data = _js_member(node, "data")
        status = data.get("status") if isinstance(data, dict) else None
        if status in ("pending", "generating", "loading"):
            count += 1
    return count


async def reclaim_orphan_placeholders(
    service: Any,
    *,
    read_ownership: Callable[[], Awaitable[tuple[OwnershipSnapshot, OwnershipSnapshot]]],
    now_ms: float | None = None,
    grace_ms: float = RUNTIME_PLACEHOLDER_ORPHAN_GRACE_MS,
    queue_is_idle: Callable[[], Awaitable[Any]] | None = None,
    workspace_dir: Path | str | None = None,
    extra_in_process_ids: Container[str] = frozenset(),
) -> dict[str, Any]:
    """运行期回收无主占位卡：读一次画布、规划一次、落盘一次（带系统意图）。

    注入位置与 `expire_stale_placeholders` 同形：`read_ownership` 给出所有权快照；
    `queue_is_idle` 是**可选**的真实队列探针——只有它对"队列空闲"给出 `True` 才继续；
    遇到 `False`、`None`、抛错、超时之一，统一**不回收**（队列忙或探不出结果时，宁可把卡留下）。

    Why 这一步只把探针当否决票，而非必要条件：网关自己的在途请求已由本进程认领
    （第 2 道闸）兜住；探针针对的是所有权文件尚未记录的外部任务与竞态窗口，效果只会
    让回收更保守。

    返回 `{reclaimedNodeIds, removedEdgeIds, keptInFlight, skipped}`；`skipped` 取 `ownership_unknown`
    / `queue_busy` / `queue_probe_failed` / `no_candidate`，调用方按它定日志口径；重复调用天然幂等。
    """
    resolved_now = time.time() * 1000 if now_ms is None else now_ms
    active_ownership, queue_ownership = await read_ownership()
    if active_ownership.state == "unknown" or queue_ownership.state == "unknown":
        logger.warning(
            "[canvas-placeholder-sweep] ownership snapshot unavailable; preserving in-flight placeholders"
        )
        return {
            "reclaimedNodeIds": [],
            "removedEdgeIds": [],
            "keptInFlight": 0,
            "skipped": "ownership_unknown",
        }

    canvas = await service.get_canvas()
    in_process: set[str] = set()
    for value in in_flight_placeholder_ids(service):
        if isinstance(value, str):
            in_process.add(value)
    for value in extra_in_process_ids:
        if isinstance(value, str):
            in_process.add(value)
    plan = plan_orphan_placeholder_sweep(
        canvas,
        active_ownership=active_ownership,
        queue_ownership=queue_ownership,
        in_process_ids=in_process,
        now_ms=resolved_now,
        grace_ms=grace_ms,
    )
    if not plan.reclaimed_node_ids:
        return {
            "reclaimedNodeIds": [],
            "removedEdgeIds": [],
            "keptInFlight": plan.kept_in_flight_count,
            "skipped": "no_candidate",
        }

    # Why 探针排在"确实有候选"之后：没有候选时（绝大多数调用）一个网络包都不发；
    # 只有真要删卡时才去问队列，且探针失败/队列忙一律不删（fail-closed）。
    if queue_is_idle is not None:
        try:
            idle = await queue_is_idle()
        except Exception:  # noqa: BLE001 —— 探针失败 = fail-closed，不影响请求
            logger.warning(
                "[canvas-placeholder-sweep] queue probe error; leaving placeholders untouched",
                exc_info=True,
            )
            return {
                "reclaimedNodeIds": [],
                "removedEdgeIds": [],
                "keptInFlight": plan.kept_in_flight_count,
                "skipped": "queue_probe_failed",
            }
        if idle is not True:
            return {
                "reclaimedNodeIds": [],
                "removedEdgeIds": [],
                "keptInFlight": plan.kept_in_flight_count,
                "skipped": "queue_busy",
            }

    await service.replace_canvas(
        canvas=plan.canvas,
        source="internal",
        system_mutation_intent={
            "operationId": str(uuid.uuid4()),
            "reason": "placeholder-cleanup",
            "removedNodeIds": list(plan.reclaimed_node_ids),
            "removedEdgeIds": list(plan.removed_edge_ids),
            # Why 直接放行：这一笔是**我们自己**发起的无主回收（不是渲染端漏交举证），
            # 与 `generation_lifecycle.cleanup_placeholder` 同一条 high-blast 白名单。
            "allowHighBlast": True,
        },
    )
    address = workspace_dir if workspace_dir is not None else getattr(service, "workspace_dir", None)
    for placeholder_id in plan.reclaimed_node_ids:
        log_generation_card_error_state(
            writer="canvas-placeholder-sweep",
            node_id=placeholder_id,
            node=None,
            error_message=PLACEHOLDER_ORPHAN_RECLAIMED_ERROR,
            trace=None,
            error_reason=None,
            workspace=str(address) if address is not None else None,
            extra=(
                f"active={len(active_ownership.node_ids)} queue={len(queue_ownership.node_ids)} "
                f"inProcess={len(in_process)} graceMs={int(grace_ms)}"
            ),
        )
    logger.warning(
        "[canvas-placeholder] reaped %d orphan placeholder(s): %s",
        len(plan.reclaimed_node_ids),
        ",".join(plan.reclaimed_node_ids),
    )
    return {
        "reclaimedNodeIds": list(plan.reclaimed_node_ids),
        "removedEdgeIds": list(plan.removed_edge_ids),
        "keptInFlight": plan.kept_in_flight_count,
        "skipped": None,
    }


def _js_number_text(value: float) -> str:
    """对应 `Number.prototype.toString()` 的整数形态：整数值不写小数点（`1577836800000`，
    而不是 `1577836800000.0`）——extra 日志串沿用这一形态。"""
    return str(int(value)) if value == int(value) else str(value)


def _js_now_iso_ms(now_ms: float) -> str:
    """对应 `new Date(now).toISOString()`：UTC 时间、毫秒保留三位（与 group_execution._utc_iso_ms 同形）。"""
    moment = datetime.fromtimestamp(now_ms / 1000, tz=timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


# ── 广播─────────────


# `EventBus` / `NullEventBus` 从叶子模块来（欠账清理⑤：与
# `group_execution` 那一份合并成一份，理由与两处当年的差异见那个模块的头）。
# 本模块之前各有一份同名副本，现已删掉——**这两个名字还在这里**（import 提供），
# 所以下面那些注解与调用点一个字都不用改。
from .event_bus import EventBus, NullEventBus


def make_emit_receipt_orphans(
    announced: MutableSet[str], event_bus: EventBus
) -> Callable[[list[Any]], None]:
    """对 receipt 孤儿逐条去重、写日志，再经事件总线发出。"""

    def emit(orphans: list[Any]) -> None:
        for orphan in orphans:
            if orphan["nodeId"] in announced:
                continue
            announced.add(orphan["nodeId"])
            receipt = orphan["receipt"]
            logger.warning(
                "[canvas-receipt-recovery] %s",
                json.dumps(
                    {
                        "node": orphan["nodeId"],
                        "task": receipt["taskId"],
                        "backend": receipt["backend"],
                        "mediaType": receipt["mediaType"],
                        "ageMs": int(time.time() * 1000) - receipt["submittedAt"],
                        "hasRetryPayload": is_truthy(orphan.get("retryPayload")),
                    },
                    separators=(",", ":"),
                ),
            )
            event_bus.emit("generation:receipt-orphaned", orphan)

    return emit


def make_emit_refund_rechecks(
    announced: MutableSet[str], event_bus: EventBus
) -> Callable[[list[Any]], None]:
    """对退款复核候选逐条去重、写日志，再经事件总线发出。"""

    def emit(candidates: list[Any]) -> None:
        emitted = 0
        skipped = 0
        for candidate in candidates:
            if candidate["nodeId"] in announced:
                continue
            if emitted >= MAX_REFUND_RECHECKS_PER_BOOT:
                skipped += 1
                continue
            announced.add(candidate["nodeId"])
            emitted += 1
            logger.info(
                "[canvas-refund-recheck] node=%s task=%s backend=%s",
                candidate["nodeId"],
                candidate["receipt"]["taskId"],
                candidate["receipt"]["backend"],
            )
            event_bus.emit("generation:refund-recheck", candidate)
        if skipped > 0:
            logger.info(
                "[canvas-refund-recheck] deferred %d candidate(s) over the per-boot cap of %d",
                skipped,
                MAX_REFUND_RECHECKS_PER_BOOT,
            )

    return emit


# ── 治愈规则──────────────────────────────────────


@dataclass(frozen=True)
class _RejectionRule:
    id: str
    match: re.Pattern[str]
    zh: str
    en: str
    error_reasons: tuple[str, ...] | None = None


def _js_regex(pattern: str, *, ascii_boundary: bool = False) -> re.Pattern[str]:
    """把原先带 `i` 标志的正则字面量改写成 Python 正则。`\\b` 的方言差异（JS 非 /u 模式下
    `\\w` 是 ASCII，而 Python 是 Unicode）只出现在 `vis-gateway` 那一条规则上，因此只有它
    额外挂 `re.ASCII`。"""
    flags = re.IGNORECASE | (re.ASCII if ascii_boundary else 0)
    return re.compile(pattern, flags)


DETERMINISTIC_REJECTION_RULES: tuple[_RejectionRule, ...] = (
    _RejectionRule(
        id="media_input_constraint",
        match=_js_regex(r"^media-prepare:"),
        zh="该模型不接受这份素材，请调整后再试。",
        en="The input media does not meet this model’s requirements. Adjust it and try again.",
    ),
    _RejectionRule(
        id="missing_reference_image",
        match=_js_regex(r"image_paths\[0\] is required"),
        zh="这个模型必须带一张参考图片才能出图，请先添加图片再重试。",
        en="A reference image is required by this model. Add one and try again.",
    ),
    _RejectionRule(
        id="seedaudio_reference_shape",
        match=_js_regex(r"^\[seedaudio\] (audio and image references cannot be mixed|at most )"),
        zh="参考素材的个数或搭配方式不被该模型接受，请调整后重试。",
        en="This model does not support that count or combination of reference media. Adjust it and try again.",
    ),
    _RejectionRule(
        id="seedance_input_validation",
        match=_js_regex(
            r"^\[Seedance\] (.*does not support (duration|resolution)=|reference_(images|videos|audios) "
            r"accepts at most|first_frame_image \/ last_frame_image cannot be combined|output format "
            r"invalid|reference media type mismatch|reference audio format unsupported|reference "
            r"(audio|video) duration invalid|seedance2\.0-fast and seedance2\.0-mini support)"
        ),
        zh="当前生成参数或参考素材不符合这个模型的要求，请调整后再试。",
        en="This model cannot accept those parameters or that reference media. Adjust them and try again.",
    ),
    _RejectionRule(
        id="minimax_h3_input_validation",
        match=_js_regex(
            r"^\[minimax_v3\] (prompt must be at most|first-last-frame (requires|cannot)|video extension "
            r"(only accepts|requires exactly|only supports|is not enabled|requires prompt)|each reference "
            r"video (duration|average frame rate) must be|each reference audio duration must be|reference "
            r"(video|audio) total duration must be|reference (images|videos|audios) supports at most|"
            r"reference videos and audios support at most|source (video|audio) duration must be|final "
            r"duration must be|resolution (is required|must be)|audio continuation (is not enabled|requires))"
        ),
        zh="这些生成参数不在该模型接受的范围内，请调整后重试。",
        en="This model cannot accept those parameters. Adjust them and try again.",
    ),
    _RejectionRule(
        id="localized_input_safety_block",
        match=_js_regex(
            r"^(输入的图片未通过安全审核，请检查图片内容后重试|Your input image failed safety check\. "
            r"Please check your image and try again\.)$"
        ),
        zh="安全审核拦下了这张图片，请检查内容后重新尝试",
        en="Your input image did not pass the safety check. Inspect the image and try again.",
        error_reasons=("client_error", "content_policy_violation"),
    ),
    _RejectionRule(
        id="kling_malformed_params",
        match=_js_regex(r"^\[kling\] (image_types_json|video_list_json) is not valid JSON"),
        zh="参考素材的参数格式有问题，请重新选择素材后再试。",
        en="The reference media parameters are invalid. Choose the references again and try again.",
    ),
    _RejectionRule(
        id="music_cover_missing_reference",
        match=_js_regex(r"generateMusicCover: either params\.cover_feature_id or params\.audio is required"),
        zh="做音乐翻唱需要先准备一段参考音频或一个音色，选好后再试。",
        en="A music cover requires a reference audio clip or a voice. Pick one and try again.",
    ),
    _RejectionRule(
        id="cloud_submit_vendor_4xx_rejection",
        match=_js_regex(r"vis-gateway error: status=(?:400|413|422)\b", ascii_boundary=True),
        zh="模型服务拒绝了这次生成请求（可能是提示词太长，或素材不符合要求），请调整后再试。",
        en=(
            "The model service refused this request (perhaps the prompt is too long or the media "
            "is unsupported). Adjust the input and retry."
        ),
    ),
)


def plan_deterministic_rejection_heal(node: Any, lang: str) -> dict[str, Any] | None:
    """确定性拒绝治愈规划：为状态未知卡规划一次治愈。

    只接受 `status_unknown` 卡；errorMessage 须是非空字符串。命中某条规则后，还要
    通过 `errorReasons` 闸：规则若声明了理由清单，节点的 errorReason 须落在清单内。

    ⚠️ 第一句直接读 `node.data`（没有可选链）：node 为 null 会抛 TypeError（回归真跑
    抓到过），此处保持照抛；数组、字符串等装箱取值得到 undefined，于是返回 None。
    """
    if node is None:
        raise TypeError("Cannot read properties of null (reading 'data')")
    data = node.get("data") if isinstance(node, dict) else None
    if not isinstance(data, dict):
        return None
    if data.get("status") != "status_unknown":
        return None
    message = data.get("errorMessage")
    if not isinstance(message, str):
        return None
    if not message:
        return None
    for rule in DETERMINISTIC_REJECTION_RULES:
        if rule.match.search(message) is None:
            continue
        if rule.error_reasons is not None and not (
            isinstance(data.get("errorReason"), str)
            and data.get("errorReason") in rule.error_reasons
        ):
            continue
        return {
            "ruleId": rule.id,
            "userMessage": rule.zh if lang == "zh" else rule.en,
        }
    return None


def apply_deterministic_rejection_heal(node: Any, heal: dict[str, Any]) -> dict[str, Any]:
    """把治愈结果写回节点。"""
    data = dict(node.get("data")) if isinstance(node, dict) and isinstance(node.get("data"), dict) else {}
    next_node = dict(node) if isinstance(node, dict) else {}
    next_node["data"] = {
        **data,
        "status": "error",
        "errorMessage": heal["userMessage"],
    }
    return next_node


# ── 三步本体──


def _heal_deterministic_rejection_node(
    node: Any, lang: str
) -> tuple[Any, str | None]:
    heal = plan_deterministic_rejection_heal(node, lang)
    if heal is None:
        return node, None
    return apply_deterministic_rejection_heal(node, heal), heal["ruleId"]


async def heal_deterministic_rejection_cards_on_load(
    canvas: CanvasFile,
    *,
    persist: Callable[[CanvasFile], Awaitable[None]],
    event_bus: EventBus | None = None,
) -> CanvasFile:
    """冷加载补治：把命中确定性拒绝规则的状态未知卡改判为终局错误卡。

    每次冷加载都会执行（不依赖 firstColdLoad）：改写是幂等的——治好的卡状态变成
    `error`，此后不会再命中。只有确实发生改动才写盘；写完广播 `canvas:updated`。
    """
    lang = "zh" if user_language().startswith("zh") else "en"
    outcomes = [
        _heal_deterministic_rejection_node(node, lang) for node in canvas["nodes"]
    ]
    healed = [(node, rule_id) for node, rule_id in outcomes if rule_id is not None]
    if not healed:
        return canvas
    healed_nodes = [node for node, _ in healed]
    updated = {**canvas, "nodes": [node for node, _ in outcomes]}
    await persist(updated)
    logger.warning(
        "[canvas-status-unknown-heal] reclassified %d legacy status-unknown card(s) "
        "as terminal input rejections rules=%s",
        len(healed_nodes),
        ",".join(rule_id for _, rule_id in healed),
    )
    if event_bus is not None:
        event_bus.emit(
            "canvas:updated",
            {"type": "canvas_updated", "updatedNodes": healed_nodes},
        )
    return updated


async def expire_stale_placeholders(
    canvas: CanvasFile,
    allow_orphan_sweep: bool = True,
    recovery: MutableMapping[str, list[Any]] | None = None,
    *,
    read_ownership: Callable[[], Awaitable[tuple[OwnershipSnapshot, OwnershipSnapshot]]],
    in_process_refcount: Container[str] | None = None,
    persist: Callable[[CanvasFile], Awaitable[None]],
    event_bus: EventBus | None = None,
    workspace_dir: Path | str | None = None,
    emit_receipt_orphans: Callable[[list[Any]], None] | None = None,
    emit_refund_rechecks: Callable[[list[Any]], None] | None = None,
) -> CanvasFile:
    """过期在途占位符的冷加载清扫。

    所有权快照不可得（两份里任一 state=unknown）时，**整体保留在途节点**（fail-closed）。
    快照可得时交给 `plan_stale_generation_sweep` 规划；传入 `recovery`（链路上恒定会传）
    时，把三个台账（legacyTerminalCandidates / receiptOrphans / refundRechecks）推进去，
    广播由调用链收尾；未传时由本函数自行广播（原先 `if (!recovery)` 两条分支，链上是
    死路径，契约保持）。只有确实发生改动才写盘。
    """

    def log_error(args: MutableMapping[str, Any]) -> None:
        log_generation_card_error_state(
            writer=args["writer"],
            node_id=args["nodeId"],
            node=args.get("node"),
            data=args.get("data"),
            error_message=args["errorMessage"],
            trace=None,
            error_reason=None,
            workspace=str(workspace_dir) if workspace_dir is not None else None,
            extra=args.get("extra"),
        )

    active_ownership, queue_ownership = await read_ownership()
    if active_ownership.state == "unknown" or queue_ownership.state == "unknown":
        logger.warning("[canvas-orphan-sweep] ownership snapshot unavailable; preserving in-flight nodes")
        return canvas
    plan = plan_stale_generation_sweep(
        canvas,
        allow_orphan_sweep,
        active_ownership=active_ownership,
        queue_ownership=queue_ownership,
        in_process=in_process_refcount if in_process_refcount is not None else frozenset(),
        unknown_message=GENERATION_STATE_UNKNOWN_ERROR,
        stale_message=PLACEHOLDER_STALE_ERROR,
        log_error_state=log_error,
    )
    if recovery is not None:
        recovery["legacyTerminalCandidates"].extend(plan.legacy_terminal_candidates)
        recovery["receiptOrphans"].extend(plan.receipt_orphans)
        recovery["refundRechecks"].extend(plan.refund_rechecks)
    if plan.stale_count == 0 and plan.orphan_count == 0 and plan.timestamp_backfill_count == 0:
        if recovery is None:
            if emit_receipt_orphans is not None:
                emit_receipt_orphans(plan.receipt_orphans)
            if emit_refund_rechecks is not None:
                emit_refund_rechecks(plan.refund_rechecks)
        return canvas
    if plan.stale_count > 0:
        logger.warning("Marked %d stale in-flight placeholder(s) as status unknown", plan.stale_count)
    if plan.orphan_count > 0:
        logger.warning(
            "Marked %d unowned generation node(s) as state unknown (active=%d, queue=%d)",
            plan.orphan_count,
            len(active_ownership.node_ids),
            len(queue_ownership.node_ids),
        )
    updated = {**canvas, "nodes": plan.nodes}
    await persist(updated)
    if len(plan.settled_nodes) > 0 and event_bus is not None:
        event_bus.emit(
            "canvas:updated",
            {"type": "canvas_updated", "updatedNodes": plan.settled_nodes},
        )
    if recovery is None:
        if emit_receipt_orphans is not None:
            emit_receipt_orphans(plan.receipt_orphans)
        if emit_refund_rechecks is not None:
            emit_refund_rechecks(plan.refund_rechecks)
    return updated


async def sweep_stale_loading_slots_on_load(
    canvas: CanvasFile,
    receipt_orphans_sink: list[Any] | None = None,
    *,
    read_ownership: Callable[[], Awaitable[tuple[OwnershipSnapshot, OwnershipSnapshot]]],
    in_process_refcount: Container[str] | None = None,
    persist: Callable[[CanvasFile], Awaitable[None]],
    event_bus: EventBus | None = None,
    workspace_dir: Path | str | None = None,
    emit_receipt_orphans: Callable[[list[Any]], None] | None = None,
) -> CanvasFile:
    """冷启动时清扫卡在 `loading` 的媒体槽位。

    崩溃或重启后，一个 loading 媒体槽位要同时过三道闸：所有权快照、receipt 对账
    （孤儿写入 sink）、宽限窗（`LOADING_GRACE_WINDOW_MS`）。三道都过不去才判
    status_unknown：带持久身份的用 UNKNOWN 消息，没有的用 STALE 消息。
    """

    def log_error(args: MutableMapping[str, Any]) -> None:
        log_generation_card_error_state(
            writer=args["writer"],
            node_id=args["nodeId"],
            node=args.get("node"),
            data=args.get("data"),
            error_message=args["errorMessage"],
            trace=None,
            error_reason=None,
            workspace=str(workspace_dir) if workspace_dir is not None else None,
            extra=args.get("extra"),
        )

    changed_count = 0
    skipped_active = 0
    skipped_grace = 0
    settled_nodes: list[dict[str, Any]] = []
    active_ownership, queue_ownership = await read_ownership()
    if active_ownership.state == "unknown" or queue_ownership.state == "unknown":
        logger.warning("[canvas-loading-sweep] ownership snapshot unavailable; preserving loading nodes")
        return canvas
    now = time.time() * 1000
    receipt_orphans: list[dict[str, Any]] = []
    nodes: list[Any] = []
    for node in canvas["nodes"]:
        if not isinstance(node, dict):
            nodes.append(node)
            continue
        if node.get("type") not in (_IMAGE_TYPE, _VIDEO_TYPE, _AUDIO_TYPE, _PLACEHOLDER_TYPE):
            nodes.append(node)
            continue
        data_view = _nullish_or_empty(_js_member(node, "data"))
        if data_view.get("status") != "loading":
            nodes.append(node)
            continue
        if owns_generation_node(
            node, active_ownership, queue_ownership, in_process_refcount or frozenset()
        ):
            skipped_active += 1
            nodes.append(node)
            continue
        if collect_generation_receipt_orphan(node, active_ownership, receipt_orphans):
            skipped_active += 1
            nodes.append(node)
            continue
        recoverable_identity = has_durable_generation_identity(node) and not has_generation_ownership_conflict(
            node, active_ownership
        )
        created_at_ms = read_timestamp_ms(data_view.get("createdAt"))
        if created_at_ms is not None and now - created_at_ms < LOADING_GRACE_WINDOW_MS:
            skipped_grace += 1
            nodes.append(node)
            continue
        changed_count += 1
        next_data = _strip_keys(data_view, ("retryPayload", "error"))
        error_message = (
            GENERATION_STATE_UNKNOWN_ERROR if recoverable_identity else PLACEHOLDER_STALE_ERROR
        )
        next_node = {
            **{key: value for key, value in node.items() if key != "data"},
            "data": {**next_data, "status": "status_unknown", "errorMessage": error_message},
        }
        log_error(
            {
                "writer": "canvas-sweep-loading",
                "nodeId": node.get("id"),
                "node": node,
                "data": data_view,
                "errorMessage": error_message,
                "extra": (
                    f"createdAtMs={_js_number_text(created_at_ms) if created_at_ms is not None else '<none>'} "
                    f"ageMs={int(now - created_at_ms) if created_at_ms is not None else '<unknown>'} "
                    f"active={len(active_ownership.node_ids) + len(queue_ownership.node_ids)}"
                ),
            }
        )
        settled_nodes.append(next_node)
        nodes.append(next_node)
    if skipped_active > 0 or skipped_grace > 0:
        logger.debug(
            "[sweepStaleLoadingSlots] skipped %d active/queued + %d within-grace loading node(s)",
            skipped_active,
            skipped_grace,
        )
    if receipt_orphans_sink is not None:
        receipt_orphans_sink.extend(receipt_orphans)
    elif emit_receipt_orphans is not None:
        emit_receipt_orphans(receipt_orphans)
    if changed_count == 0:
        return canvas
    logger.warning("Marked %d unowned loading media node(s) as state unknown", changed_count)
    updated = {**canvas, "nodes": nodes}
    await persist(updated)
    if len(settled_nodes) > 0 and event_bus is not None:
        event_bus.emit(
            "canvas:updated",
            {"type": "canvas_updated", "updatedNodes": settled_nodes},
        )
    return updated


# ── 读链接线件（service.py 读路径用）────────────────────────────────


@dataclass(frozen=True)
class GenerationClosureHooks:
    """三步的挂接件：函数签名与 `ColdLoadHooks` 的三个槽位一一对应。"""

    expire_stale_placeholders: Callable[..., Awaitable[CanvasFile]]
    sweep_stale_loading_slots_on_load: Callable[..., Awaitable[CanvasFile]]
    heal_deterministic_rejection_cards_on_load: Callable[[CanvasFile], Awaitable[CanvasFile]]


def build_generation_closure_hooks(
    *,
    workspace_dir: Path | str,
    persist: Callable[[CanvasFile], Awaitable[None]],
    event_bus: EventBus | None = None,
    in_process_refcount: Container[str] | None = None,
    queue_root_dir: Path | str | None = None,
    announced_receipt_orphans: MutableSet[str] | None = None,
    announced_refund_rechecks: MutableSet[str] | None = None,
) -> GenerationClosureHooks:
    """把三步需要的注入点（workspace 目录、persist、总线、在途计数）绑好，
    产出 `ColdLoadHooks` 三个槽位所需形状。

    注入语义：`event_bus=None` 表示本仓库没有总线；
    `in_process_refcount=None` 表示生成执行器尚未接进服务（原行为靠它给出计数）；
    `queue_root_dir=None` 时按原先的 `generationQueueRoot()`（`~/StardustCanvas`）计算；
    announced 两个集合不传则每次 build 新建一份（原行为放在服务字段上，进程级持久）。
    """
    bus: EventBus = event_bus if event_bus is not None else NullEventBus()
    announced_orphans = (
        announced_receipt_orphans if announced_receipt_orphans is not None else set()
    )
    announced_rechecks = (
        announced_refund_rechecks if announced_refund_rechecks is not None else set()
    )
    resolved_queue_root = queue_root_dir if queue_root_dir is not None else default_generation_queue_root()
    emit_orphans = make_emit_receipt_orphans(announced_orphans, bus)
    emit_rechecks = make_emit_refund_rechecks(announced_rechecks, bus)

    async def read_ownership() -> tuple[OwnershipSnapshot, OwnershipSnapshot]:
        return await read_generation_ownership_snapshots(
            workspace_base_dir=workspace_dir,
            queue_root_dir=resolved_queue_root,
        )

    return GenerationClosureHooks(
        expire_stale_placeholders=lambda canvas, allow_orphan_sweep=True, recovery=None: expire_stale_placeholders(  # type: ignore[call-arg]
            canvas,
            allow_orphan_sweep,
            recovery,
            read_ownership=read_ownership,
            in_process_refcount=in_process_refcount,
            persist=persist,
            event_bus=event_bus,
            workspace_dir=workspace_dir,
            emit_receipt_orphans=emit_orphans,
            emit_refund_rechecks=emit_rechecks,
        ),
        sweep_stale_loading_slots_on_load=lambda canvas, receipt_orphans_sink=None: sweep_stale_loading_slots_on_load(  # type: ignore[call-arg]
            canvas,
            receipt_orphans_sink,
            read_ownership=read_ownership,
            in_process_refcount=in_process_refcount,
            persist=persist,
            event_bus=event_bus,
            workspace_dir=workspace_dir,
            emit_receipt_orphans=emit_orphans,
        ),
        heal_deterministic_rejection_cards_on_load=lambda canvas: heal_deterministic_rejection_cards_on_load(  # type: ignore[call-arg]
            canvas,
            persist=persist,
            event_bus=event_bus,
        ),
    )
