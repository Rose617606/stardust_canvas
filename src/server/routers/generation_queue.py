r"""「队列汇总 ＋ 两条取消 ＋ 管理员清账 ＋ 僵尸清扫」五条生成队列路由。

| 路由 | 状态码 | 读哪张表 |
|---|---|---|
| `GET /api/generation-queue/summary` | **200** | 队列表（`generation-queue.json`，全局一份） |
| `POST /api/generation-queue/cancel` | **201** | 队列表 |
| `POST /api/generation/cancel` | **201** | 在途账本（`active-generations.json`，按工作区一份） |
| `POST /api/generation/ledger/force-clear` | **201** | 在途账本 |
| `POST /api/generation-queue/prune-stale` | **201** | 队列表 |

状态码约定：GET 恒 **200**；POST 一律 **201**（包括早退支）。

## 三条查询/取消路由的请求体

请求体**不带 schema**：全局 body 解析器已开 `strict`（只接受对象或数组），解析成功后
原样交给处理函数——**不剥字段、多余键不报 400**。因此读 `node_id` 用一句防御式写法
（`typeof body.node_id === "string" ? body.node_id.trim() : ""`），非字符串一律按"没给"。

## 两表分工（★ 别合并、别互相调用）

| | 队列取消（`/api/generation-queue/cancel`） | 在途取消（`/api/generation/cancel`） |
|---|---|---|
| 治哪张表 | **队列表**（`generation-queue.json`，全局一份） | **在途账本**（`active-generations.json`，按工作区一份） |
| 主支做什么 | 物理删掉该节点的 `queued` 记录（`running` 一条不碰）＋ 画布节点打 `queue_paused` | 先落墓碑 `cancelRequestedAt` → 逐 taskId 请云端取消 → **确认成功才 remove** |
| 回什么 | `{ok, paused}` | `{ok, cancelled, dismissed?, task_ids}` |
| 错误面 | 锁超时/画布写失败 ⇒ 500 | 同上 ＋ 账本写不进去 ⇒ 500 |

两条**互不引用**（在途取消的实现里零处出现队列记录），本文件也**不合并**：
一个节点若"队列里排着"＋"账本里有在途记录"，只点一条治不了另一条。

## 本实现的取舍

- **云端取消**＝`comfyui_client.interrupt(prompt_id)`（`engines/comfyui_client.py` 的
  `interrupt`）；**失败即抛**（`ComfyUIClientError` 族），没有 `"unconfirmed"`
  这个非异常第三态。
- **退款与退款对账 不做**（本仓无计费面）。
- **进程内 `abortByNode` 无对端**（本仓发活即返，没有挂着的 canvas 请求）⇒
  `requestAborted` 恒 `False`；`volatile_task_ids` 当前无读者 ⇒ 不在途。
- `preserve_original === true` 那一支要的"清空状态但保留原资产"**本仓没有对应能力**
  ⇒ 按"dismiss 没成功"那一格**原样早退**
  （`{ok:true, cancelled:false, dismissed:false, task_ids:[]}`），**本支未实现**。

## 接线

`app.include_router(generation_queue.router)` —— 本路由的三件依赖全从现成挂点读：
`app.state.canvas_service`（画布）与 `app.state.canvas_group_executor.generate_engine`
（`.ledger` ＝ 账本、`.client` ＝ 云端客户端）。**不在这里另建**：另建一份账本会与
引擎那份各写各的锁与缓存，另建一个客户端会多一条没人关的连接池。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse

from canvas.constants import MAX_REQUEST_BODY_BYTES
from canvas.generation_lifecycle import PLACEHOLDER_NODE_TYPE
from canvas.generation_sweep import add_generation_queue_record_node_ids
from canvas.group_execution import (
    NODE_TYPE_AUDIO,
    NODE_TYPE_IMAGE,
    NODE_TYPE_VIDEO,
    NON_RESUBMITTABLE_STATUS,
)
from canvas.model_registries import MODEL_REGISTRIES
from canvas.placeholder_lifecycle import (
    UNDEFINED,
    build_generation_refund_patch,
    update_placeholder_data,
)
from canvas.process_status import PROCESS_STATUS_ALIVE, process_status
from canvas.value_semantics import is_truthy, trim_text
from canvas.service import Canvas
from engines.generation_ledger import (
    QUEUE_STATUS_QUEUED,
    QUEUE_STATUS_RUNNING,
    GenerationLedger,
)
from server.http_errors import error_response
from server.projects import CANVAS_FILE_NAME

logger = logging.getLogger(__name__)

router = APIRouter()

# 分组键的分隔符：`${model}\0${mediaType}\0${source}`。
GROUP_KEY_SEPARATOR: Final = "\0"

# 队列暂停态的字面量（`constants.GUARDED_GENERATION_STATUSES` / `DRAFT_PROTECTED_GENERATION_STATUSES`
# 都在用；⚠️ 它**不在** `ERROR_STATUSES` 里——"排队暂停"不是"出错"）。
QUEUE_PAUSED_STATUS: Final = "queue_paused"

# 能打 `queue_paused` 的节点类型：四类
# （`Placeholder` / `Image` / `Video` / `Audio`），别的类型只 warn 不写。
MARKABLE_NODE_TYPES: Final = frozenset(
    {PLACEHOLDER_NODE_TYPE, NODE_TYPE_IMAGE, NODE_TYPE_VIDEO, NODE_TYPE_AUDIO}
)

# 两个**非异常**错误码（与 `generation.py` 的同名错误码同形——本边界自己的约定：
# 传输层读太大 / `json.loads` 之外，本来就没有异常可给）。
PAYLOAD_TOO_LARGE_CODE: Final = "PAYLOAD_TOO_LARGE"
INVALID_JSON_CODE: Final = "INVALID_JSON"

# strict 那一格的文案：不回传底层解析器的原始报错（各运行时措辞不一），统一用自己这句
# （与 `model_catalog.py` 的 `STRICT_BODY_MESSAGE` / `workflow_run.py` 的
# `INVALID_BODY_MESSAGE` 同一句、同一条理由）。
STRICT_BODY_MESSAGE: Final = "request body must be a JSON object"

# 显示名要查的那三张名册（`MODEL_REGISTRIES` 的键）。`text` 不在里面：
# 文本模型走另一支显示名解析，本实现没有那支——退回 raw id。
REGISTRY_MEDIA_TYPES: Final = ("image", "video", "audio")


class GenerationQueueNotWiredError(RuntimeError):
    """这台 app 上没有生成引擎/账本/云端客户端（`app.state.canvas_group_executor` 那一串）。"""


# ── 依赖：三件现成挂点 ──────────────────────────────────────────────


def _service(request: Request) -> Canvas:
    """`app.state.canvas_service`（与 `generation.py:_service` 同一处挂点）。"""
    return request.app.state.canvas_service


def _ledger(request: Request) -> GenerationLedger:
    """生成账本＝引擎上那一个（`server/app.py` 里 `ComfyUIGenerateEngine(...)` 构造时建的那份）。

    Why 不另建一份：本类揣着"读-改-写"的进程内锁与两个根——另建一份就是第二个写入方，
    两个实例各写各的锁，等于把并发串行化撤掉（`generation_ledger.py` 的模块说明）。
    """
    engine = getattr(
        getattr(request.app.state, "canvas_group_executor", None), "generate_engine", None
    )
    ledger = getattr(engine, "ledger", None)
    if not isinstance(ledger, GenerationLedger):
        raise GenerationQueueNotWiredError(
            "这台 app 上没有接上生成账本（app.state.canvas_group_executor.generate_engine"
            " 不是 GenerationLedger）——队列汇总与取消都读它那两份文件，不能另建一份"
            "（另建就是第二个写入方，与引擎那份各写各的锁）"
        )
    return ledger


# ── body 读取（所有 POST 路由共用）──────────────────────────────────


async def _read_body_within_limit(request: Request) -> bytes | None:
    """读完整 body；超过上限回 `None`（调用方回 413）。

    Why 逐块累计而不是 `await request.body()`：`content-length` 头**可以没有**（分块传输），
    只按头判断的实现对分块请求完全不设防。与 `generation.py` 的
    `_read_body_within_limit` 同一份实现（本仓的路由各带一份，理由见那个模块说明里的
    "一处刻意的重复"）。
    """
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_REQUEST_BODY_BYTES:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _payload_too_large() -> JSONResponse:
    """413 的响应体（与 `generation.py` 的 413 响应体同形）。"""
    return JSONResponse(status_code=413, content={"code": PAYLOAD_TOO_LARGE_CODE})


def _invalid_json(detail: str) -> JSONResponse:
    """400：body 解析不出来（兜 `(ValueError, RecursionError)`，理由同 `generation.py` 的同一处理）。"""
    return JSONResponse(
        status_code=400, content={"code": INVALID_JSON_CODE, "message": detail}
    )


async def _json_body(request: Request) -> tuple[Any, JSONResponse | None]:
    """读 body 并解析成 JSON；失败时回 `(None, 该回的响应)`。

    零长度 body ⇒ `{}`（body 解析器对零长度 body 有特判）。★ 解析出来**不剥字段、
    不因多余键报 400**——本文件的请求体都不带 schema（见模块头）。

    ★ **strict 那一格**：这几条 POST 落在**全局** body 解析器上（`app.use(json())`，
    不带 options ⇒ `strict` 默认**开**），那一支对"首非空白字符不是 `{`/`[` 的非空体"
    **在解析层先抛 400**——标量体（`null`／`5`／`"x"`／`true`）到不了处理函数，
    所以这里也拒。数组（首字符 `[`）**放行**：处理函数取键得 `undefined` ⇒ 按"没给"。
    """
    raw = await _read_body_within_limit(request)
    if raw is None:
        return None, _payload_too_large()
    if not raw:
        return {}, None
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError) as error:
        return None, _invalid_json(str(error))
    if not isinstance(payload, (dict, list)):
        logger.warning(
            "生成队列：请求体是标量（%r）——strict body 解析器在解析层就 400（只接受对象或数组），不许当「没给键」照跑",
            payload,
        )
        return None, _invalid_json(STRICT_BODY_MESSAGE)
    return payload, None


# ── GET api/generation-queue/summary（200）────────────────────────────


@router.get("/api/generation-queue/summary")
async def generation_queue_summary_route(request: Request) -> Any:
    """在跑什么：`{queued, running, total, updatedAt, items[]}`。

    无请求参数、无角色门：结果原样出网（不包壳、不裁剪）。状态码 **200**。

    数据源＝*队列表*（`generation-queue.json`）：汇总只读它；`active-generations.json`
    是在途取消那一侧的表，本路由不碰。

    ★ **先剪枝再计数**：汇总前先跑 `prune_unavailable_queue_records`，丢掉死进程
    记录与画布目标已终态的记录。不剪的话，崩溃重启后的僵尸 `running` 会永久
    计进「生成中」与「生成 N 合计 N」（真机曾见：完成 50 分钟仍算生成中；
    一个组记成「生成 2 合计 2」）。剪枝**只读**——结果不写盘，清理由
    `POST /api/generation-queue/prune-stale`（管理员出口）承担。
    """
    try:
        queue_records = await _ledger(request).read_queue_records()
        retained_records = await prune_unavailable_queue_records(queue_records)
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="generation-queue/summary")
    return summarize_queue_records(retained_records)


def summarize_queue_records(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """把队列记录汇总成 `{queued, running, total, updatedAt, items[]}`：一遍分组计数 ＋ 三级排序。

    三个计数口径：

    1. **分组键用 raw `model_id`、`items[].model` 用显示名**——显示名只影响出网展示，
       不影响分组；
    2. **顶层 `total` 是 `queued + running`**，**不是**记录条数——组内那个 `total`
       反而是逐条 `+= 1` 数出来的（同一遍循环，两者在正常数据下恒等）；
    3. **三级字典序**：model → mediaType → source。按**码点序**（Python 的 `str`
       比较）而非语言相关排序；用例里钉了一格两种序会分岔的。
    """
    items_by_key: dict[str, dict[str, Any]] = {}
    queued = 0
    running = 0
    for record in records:
        record_status = record.get("status")
        if record_status == QUEUE_STATUS_QUEUED:
            queued += 1
        if record_status == QUEUE_STATUS_RUNNING:
            running += 1
        key = GROUP_KEY_SEPARATOR.join(
            str(record.get(field)) for field in ("model", "mediaType", "source")
        )
        item = items_by_key.get(key)
        if item is None:
            item = {
                "model": resolve_model_display_name(
                    record.get("backend"), record.get("model"), record.get("mediaType")
                ),
                "mediaType": record.get("mediaType"),
                "source": record.get("source"),
                "queued": 0,
                "running": 0,
                "total": 0,
            }
            items_by_key[key] = item
        if record_status == QUEUE_STATUS_QUEUED:
            item["queued"] += 1
        if record_status == QUEUE_STATUS_RUNNING:
            item["running"] += 1
        item["total"] += 1
    items = sorted(
        items_by_key.values(),
        key=lambda item: (str(item["model"]), str(item["mediaType"]), str(item["source"])),
    )
    return {
        "queued": queued,
        "running": running,
        "total": queued + running,
        "updatedAt": _now_ms(),
        "items": items,
    }


def resolve_model_display_name(backend: Any, model_id: Any, media_type: Any) -> Any:
    """按名册把 `model_id` 换成对外显示名。

    字段对齐：`_matches_model_id` 比的四个键（`model_name` / `id` / `publicToken` /
    `pricingId`）逐个都在 `canvas.model_registries` 的名册里；`name` 就是出网的那个
    显示名；**先按 backend 找、找不到再放宽到不限 backend**（两级查找）。

    ★ **本仓不支持的配置面**：`region` 过滤（本仓没有 `app.region`）；
    旧模型 id 归一与旧显示名表（本仓没有这两个符号）；
    `text` 媒体类型那一支（本仓没有对应的文本显示名解析）——文本模型退回 raw id。
    """
    if not is_truthy(model_id):
        # JS 真值："" / null / undefined / 0 都算没有。
        return backend
    if media_type not in REGISTRY_MEDIA_TYPES:
        # 媒体类型不在名册里 ⇒ 回 modelId（text 那条另走一支，本实现没有）。
        return model_id
    pool = MODEL_REGISTRIES.get(media_type) or []
    match = next(
        (
            entry
            for entry in pool
            if entry.get("backend") == backend and _matches_model_id(entry, model_id)
        ),
        None,
    )
    if match is None:
        match = next((entry for entry in pool if _matches_model_id(entry, model_id)), None)
    if match is None:
        return model_id
    name = match.get("name")
    return model_id if name is None else name


def _matches_model_id(entry: Mapping[str, Any], model_id: Any) -> bool:
    """四个匹配键——`model_name` 在最前，任一相等即命中。"""
    return (
        entry.get("model_name") == model_id
        or entry.get("id") == model_id
        or entry.get("publicToken") == model_id
        or entry.get("pricingId") == model_id
    )


def _now_ms() -> int:
    """`Date.now()`：毫秒整数（与 `generation_ledger._now_ms` 同一个量具）。"""
    return time.time_ns() // 1_000_000


# ── POST api/generation-queue/cancel（201）──────────────────────────


def read_node_id(payload: Any) -> str:
    """需要 `node_id` 的路由共用这一句：`typeof body.node_id === "string" ? body.node_id.trim() : ""`。

    非映射体、缺键、非字符串一律按"没给"（空串）处理。

    ★ 去空白**只能**用 `trim_text`，不能用 `str.strip()`：两者去的不是同一批字符
    （`canvas/value_semantics.py` 的 `trim_text`——Python 多去 `U+001C`-`U+001F` 与 `U+0085`，
    JS 多去 `U+FEFF`）。这个 id 直接拿去比节点 id：多去或漏去一个字符，就是
    静默地"取消了一个不存在的节点"。
    """
    if isinstance(payload, Mapping):
        candidate = payload.get("node_id")
        if isinstance(candidate, str):
            return trim_text(candidate)
    return ""


@router.post("/api/generation-queue/cancel", status_code=status.HTTP_201_CREATED)
async def generation_queue_cancel_route(request: Request) -> Any:
    """叫停一个**还排着队**的节点。

    请求体只读 `node_id`（字符串，`trim_text` 后为空 ⇒ 早退 `{ok: true, paused: false}`）。
    状态码 **201**（POST 默认）；早退支与主支**同码**。

    ## `paused` 的语义

    `paused === true` ＝ **删到了排着队的记录**，不是"节点现在暂停中"。
    没有排队记录 ⇒ 回 `paused:false` 且**一个字节都不动**——若此时还把节点
    打成 `queue_paused` 落盘，用户看到 `paused:false` 会以为没生效、实际节点
    已被暂停，产品上是反向陷阱。

    ## 这条路由**只治队列表**

    已经发出去的在途记录归 `POST /api/generation/cancel`——两条互不引用
    （见模块头）。所以这个函数里**一处都不会**出现 `active_path`。
    """
    payload, failure = await _json_body(request)
    if failure is not None:
        return failure
    node_id = read_node_id(payload)
    if not node_id:
        return {"ok": True, "paused": False}
    try:
        service = _service(request)
        deleted_records = await _ledger(request).cancel_queued_by_node_id(node_id)
        if not deleted_records:
            # 没有排队记录 ⇒ 一个字节都不动（见 docstring 的反向陷阱）。
            return {"ok": True, "paused": False}
        # 被删记录覆盖的节点逐个打标；"记录 → 节点 id"的推导与读侧共用
        # `add_generation_queue_record_node_ids`，口径只写一份。
        marked_node_ids: dict[str, None] = {}
        for record in deleted_records:
            record_node_ids: set[str] = set()
            add_generation_queue_record_node_ids(record_node_ids, record)
            for record_node_id in record_node_ids:
                marked_node_ids[record_node_id] = None
        for marked_node_id in marked_node_ids:
            await mark_generation_queue_paused(service, marked_node_id)
        return {"ok": True, "paused": True}
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        # 这一条会落盘，落的是**内部写者**那条路（`replace_canvas(source="internal")`），
        # 与 `placeholder/fail` 同一处置。
        return error_response(
            error, writer="internal_writer", context="generation-queue/cancel"
        )


async def mark_generation_queue_paused(service: Canvas, node_id: str) -> bool:
    """把节点打成 `queue_paused`：**留 `retryPayload`、清错误族与退款三键**。

    这一段**本该**住在画布那一侧（`canvas/placeholder_lifecycle.py` 或 `Canvas`），
    本路由不往那两个模块加代码，所以在路由器里用它们**现有的公开面**合成：
    `update_placeholder_data`（浅合并 ＋ `UNDEFINED` ＝ 抹键）＋
    `build_generation_refund_patch` ＋ `service.replace_canvas(source="internal")`。
    接线时应当搬进 `Canvas`。

    补丁的取值规则（`opts` 恒为"没给"那一支）：

    - `retryPayload` 取节点上那份（只认对象/数组，其余抹键）；
    - `prompt` / `model` 的兜底是**空串**（不是抹键）；
    - `mediaType` / `backend` / `model_id` 的兜底是 `void 0`（**抹键**）；
    - `params` 走 `??`：缺键 ⇒ 抹键；节点上那份**哪怕是 `null` 也照写 `null`**
      （`??` 只在 `opts` 那一侧落空时才取右边，取到的 `null` 照样进补丁）；
    - 错误族与退款三键（`errorMessage` / `errorReason` / `cloudTraceId` /
      `cloudTaskId` / `estimatedRemainingWaitMinutes` ＋ 退款补丁）一律抹键。

    返回有没有真的落盘（节点不在 / 类型不在那四类里 ⇒ `warn` ＋ 不写，**不抛**）。
    """
    current_canvas = await service.get_canvas()
    target_node = next(
        (
            node
            for node in current_canvas.get("nodes", [])
            if isinstance(node, Mapping) and node.get("id") == node_id
        ),
        None,
    )
    node_type = target_node.get("type") if isinstance(target_node, Mapping) else None
    if target_node is None or node_type not in MARKABLE_NODE_TYPES:
        logger.warning(
            "[canvas-placeholder] queue pause skipped id=%s reason=%s",
            node_id,
            f"unsupported_type:{node_type}" if target_node is not None else "not_found",
        )
        return False
    raw_data = target_node.get("data")
    existing_data: Mapping[str, Any] = raw_data if isinstance(raw_data, Mapping) else {}
    existing_retry_payload = existing_data.get("retryPayload")
    retry_payload = (
        existing_retry_payload
        if is_truthy(existing_retry_payload) and isinstance(existing_retry_payload, (dict, list))
        else UNDEFINED
    )
    patch: dict[str, Any] = {
        "status": QUEUE_PAUSED_STATUS,
        "prompt": _existing_string(existing_data, "prompt", ""),
        "model": _existing_string(existing_data, "model", ""),
        "mediaType": _existing_string(existing_data, "mediaType", UNDEFINED),
        "backend": _existing_string(existing_data, "backend", UNDEFINED),
        "model_id": _existing_string(existing_data, "model_id", UNDEFINED),
        # `params`：缺键 ⇒ undefined ⇒ 抹键；`null` 照写。
        "params": existing_data["params"] if "params" in existing_data else UNDEFINED,
        "errorMessage": UNDEFINED,
        "errorReason": UNDEFINED,
        "cloudTraceId": UNDEFINED,
        "cloudTaskId": UNDEFINED,
        "estimatedRemainingWaitMinutes": UNDEFINED,
        **build_generation_refund_patch(None),
        "retryPayload": retry_payload,
    }
    updated = update_placeholder_data(current_canvas, node_id, patch)
    if not updated["updatedNodes"]:
        logger.warning("[canvas-placeholder] queue pause skipped id=%s reason=not_found", node_id)
        return False
    # 落盘：内部写者（`replace_canvas` 不带任何选项）。
    await service.replace_canvas(
        canvas=updated["canvas"], source="internal", system_mutation_intent=None
    )
    logger.info(
        "[canvas-placeholder] queue paused id=%s media=%s retry=%s",
        node_id,
        existing_data.get("mediaType", "<unknown>"),
        "present" if retry_payload is not UNDEFINED else "missing",
    )
    # ⚠️ 状态变化后不发事件——本仓没有事件总线，这一段没有对应物。不假装有。
    return True


def _existing_string(data: Mapping[str, Any], key: str, fallback: Any) -> Any:
    """`typeof data.<key> === "string" ? data.<key> : <fallback>`。"""
    value = data.get(key)
    return value if isinstance(value, str) else fallback


# ── POST api/generation/cancel（201）：取消在途生成 ────────────────


def _generation_client(request: Request) -> Any:
    """云端客户端＝引擎上那一个（`server/app.py` 里 `ComfyUIGenerateEngine(...)`
    构造时传入的 `client=ComfyUIClient()`）。

    Why 不另建一个：它揣着一个惰性建的 httpx 连接池，而退场时只有引擎那一个会被
    `aclose()`（`server/app.py` 的退场钩子）——另建一个就是漏一个没人关的连接池。
    """
    engine = getattr(
        getattr(request.app.state, "canvas_group_executor", None), "generate_engine", None
    )
    client = getattr(engine, "client", None)
    if not callable(getattr(client, "interrupt", None)):
        raise GenerationQueueNotWiredError(
            "这台 app 上没有接上云端客户端（app.state.canvas_group_executor.generate_engine"
            ".client 没有 interrupt）——取消要打它那一跳"
        )
    return client


def read_preserve_original(payload: Any) -> bool:
    """`body.preserve_original === true`——**严格全等**。

    `"true"` / `1` / 缺省一律 `false`：它们走的是**真取消**那支，不是"丢弃"那支。
    别写成 JS 真值（`is_truthy`）——那是另一条判据，会把 `"true"` 判成真。
    """
    if not isinstance(payload, Mapping):
        return False
    return payload.get("preserve_original") is True


@router.post("/api/generation/cancel", status_code=status.HTTP_201_CREATED)
async def cancel_canvas_generation_route(request: Request) -> Any:
    """叫停一个**已经发出去**的节点。

    请求体读 `node_id`（字符串，trim 后为空 ⇒ 早退
    `{ok: true, cancelled: false, task_ids: []}`）与 `preserve_original`（严格全等 `true`）。

    状态码 **201**（POST 默认）；早退支与主支同码。
    ★ **键序** `ok, cancelled, dismissed?, task_ids`——`dismissed` 是**条件键**，只有
    `preserve_original === true` 时才出现，且位置在 `task_ids` **之前**。

    ## 主支三段

    ① **先落墓碑**（`cancelRequestedAt` ＋ `updatedAt = max(旧, 墓碑)`）→ ② **逐 taskId
    请云端取消**（`comfyui_client.interrupt`）→ ③ **确认成功才把记录 remove 掉**。
    取消失败/不确认 ⇒ 记录**带着墓碑留在账本里**（票还在），而 `cancelled` 仍然是
    `true`：`cancelled` 只表示"有在途记录被处理"，**与云端确认与否无关**。

    ## `cancelled` 的三路或在本实现里是什么

    `durable.cancelled || requestAborted || preserveRequestAborted`：

    - `durable.cancelled`：有在途记录 ⇒ `true`；没有记录那一格是 `false`
      （本实现不做"结算未知生成"）；
    - `requestAborted`：进程内 abort 那一层**没有对端**（本实现发活即返，没有挂着的
      canvas 请求）⇒ 恒 `false`；
    - `preserveRequestAborted`：只在丢弃支且 dismiss 成功时才有——**本支未实现**（见下）。

    ## `preserve_original === true` 那一支：**本支未实现**

    该支语义是"清空节点状态但保留原资产"，成功才继续，没成功就原样早退
    （`{cancelled:false, taskIds:[], dismissed:false}`）。本仓画布侧**没有这个能力**
    （`placeholder_lifecycle` 里没有对应物）⇒ 按"dismiss 没成功"那一格**原样早退**，
    账本一个字节都不动。**不发明**一个"清状态"出来。
    """
    payload, failure = await _json_body(request)
    if failure is not None:
        return failure
    node_id = read_node_id(payload)
    if not node_id:
        return {"ok": True, "cancelled": False, "task_ids": []}
    preserve_original = read_preserve_original(payload)
    if preserve_original:
        # 本支未实现（见 docstring）：dismissed 恒 False ⇒ 直接早退。
        return {"ok": True, "cancelled": False, "dismissed": False, "task_ids": []}
    try:
        ledger = _ledger(request)
        records = await ledger.collect_cancellation_records(node_id)
        if not records:
            # 没有在途记录 ⇒ 只回形状，不动作画布（本实现不做"结算未知生成"）。
            return {"ok": True, "cancelled": False, "task_ids": []}
        # ① 先落墓碑（票先立住：取消失败时它还在）。
        task_ids = await ledger.begin_cancellation(records)
        # ② 逐 taskId 请云端取消；③ 确认成功的那批才摘记录。
        client = _generation_client(request)
        confirmed: list[str] = []
        for task_id in task_ids:
            try:
                await client.interrupt(task_id)
            except Exception as exc:  # noqa: BLE001 —— 取消没确认**不改判这次取消的结局**
                logger.error(
                    "云端取消没确认（task_id=%s）：%s——这条记录带着墓碑留在账本里；`cancelled` 仍按有在途记录这一路回 true",
                    task_id,
                    exc,
                    exc_info=True,
                )
                continue
            confirmed.append(task_id)
        await ledger.finish_cancellation(confirmed)
        return {"ok": True, "cancelled": True, "task_ids": task_ids}
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        # 这一条在本映射里**不写画布**（不把卡片翻成"已取消"）
        # ⇒ `writer` 用默认的"控制器直落"那一支。
        return error_response(error, context="generation/cancel")


# ══ force-clear（管理员级清账）══════════════════════════════════════
#
# 钉死链：崩溃后账本记录残留 → 所有权快照无条件保留节点（fail-closed，
# `canvas/generation_sweep.py` 的所有权判据）→ 节点永久在途；常规取消出口
# `POST /api/generation/cancel` 需云端 interrupt 确认，云端死了就删不掉；
# 节点被扫成 status_unknown 后仍在不可重跑五态里——全链无 API 可救回。
# 恢复编排已接上，但这条管理员出口仍保留：跳过云端确认是它的语义。
#
# 与 `POST /api/generation/cancel` 的差别就一格：**跳过云端确认**。适用于崩溃
# 恢复（云端任务已随实例消失，没什么可确认的）。这是管理员的显式出口：常规
# 取消要求云端确认，崩溃场景下那条路走不通，所以补这一条；它不碰任何取消
# 路由的判据，fail-closed 的清扫判据一格没动。


FORCE_CLEAR_PATH: Final = "/api/generation/ledger/force-clear"


@router.post(FORCE_CLEAR_PATH, status_code=status.HTTP_201_CREATED)
async def force_clear_ledger_route(request: Request) -> Any:
    """`{node_id}` ⇒ 201 `{ok, clearedRecords, nodeReset}`。

    两步都**幂等**：账本没记录 ⇒ clearedRecords=0；节点不在/不在五态 ⇒
    nodeReset=False。空场景给结构化 201 而不是 404/500——崩溃后手工排查
    常按着记忆里的 id 乱试，炸了对排障没有帮助。

    画布复位走 `replace_canvas(mutate=…)`——唯一的写漏斗入口（栅栏、两道闸、
    耐久落盘一样不少）。复位动作 = 摘 `data.status`
    一格（回「从未跑过」形态，model_id 还在 ⇒ `is_reexecutable_generation_node`
    放行）；其余在途残留键（startedAt 之类）不碰——它们不在钉死链上，多动
    一格就多一格要解释。
    """
    payload, failure = await _json_body(request)
    if failure is not None:
        return failure
    node_id = read_node_id(payload)
    if not node_id:
        return JSONResponse(
            status_code=400,
            content={"code": "INVALID_REQUEST", "message": "node_id is required"},
        )
    try:
        ledger = _ledger(request)

        # ① 摘账本记录（复用取消路由的读/写两段——collect 只读、finish 不问云端）
        records = await ledger.collect_cancellation_records(node_id)
        task_ids = [
            record["taskId"]
            for record in records
            if isinstance(record, Mapping) and isinstance(record.get("taskId"), str)
        ]
        removed = await ledger.finish_cancellation(task_ids)

        # ② 复位节点：status 在不可重跑五态里 ⇒ 摘掉
        canvas_service = getattr(request.app.state, "canvas_service", None)
        node_reset = False
        if canvas_service is not None:

            def _reset_node(canvas: Any) -> Any:
                nonlocal node_reset
                nodes = canvas.get("nodes") if isinstance(canvas, dict) else []
                for node in nodes:
                    if not isinstance(node, dict) or node.get("id") != node_id:
                        continue
                    data = node.get("data")
                    if not isinstance(data, dict):
                        continue
                    if data.get("status") in NON_RESUBMITTABLE_STATUS:
                        # 活对象就地改 + 回同一对象 = 正常提交（分叉只在
                        # "就地改 + 回 None"那一格）
                        data.pop("status", None)
                        node_reset = True
                    break
                return canvas

            await canvas_service.replace_canvas(mutate=_reset_node, source="internal")

        logger.info(
            "[generate] force-clear node_id=%s removed=%d nodeReset=%s",
            node_id,
            len(removed),
            node_reset,
        )
        return {"ok": True, "clearedRecords": len(removed), "nodeReset": node_reset}
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="generation/force-clear")


# ══ prune-stale（队列僵尸清扫）════════════════════════════════════════
#
# 问题现场：真机 `~/StardustCanvas/.stardust/generation-queue.json` 曾攒 **1,086 条
# `running`**，`workspaceDir` **1086/1086 不存在**。现有出口一个都够不着：
# `cancel_queued_by_node_id` 只删 `queued`；`force-clear` 只清在途账本。
# 通用的"死进程／终态节点"两道判据都**不剪**"workspaceDir 没了"这一格
# （理由见 `GenerationLedger.prune_stale_queue_records` 的 docstring）。
#
# 所以这里补一个**显式管理员出口**：默认 dry-run，只删"`running`、
# `workspaceDir` 指不到目录、且 `processId` 确定已死"的记录；`workspaceDir`
# 真实存在的 `running`、以及进程还活着／问不出死活的记录一条不碰（目录一时
# stat 不到不等于任务死了）。不改任何现有删除入口的语义。


PRUNE_STALE_PATH: Final = "/api/generation-queue/prune-stale"

# 候选只回排查要的几格：`request` 载荷可能很大（上千条会撑爆响应）。
STALE_CANDIDATE_FIELDS: Final = (
    "id",
    "model",
    "backend",
    "mediaType",
    "status",
    "workspaceDir",
    "processId",
    "enqueuedAt",
    "updatedAt",
)

# 本边界自己的入参错误码（与 force-clear 那句 `"INVALID_REQUEST"` 同一个字面量）。
INVALID_REQUEST_CODE: Final = "INVALID_REQUEST"


def read_dry_run(payload: Any) -> bool | None:
    """`body.dry_run`：缺省 `True`；给了就必须是布尔，否则回 `None`（调用方 400）。

    Why 缺省是 True：这是删除面——漏传一次参数应当"只看不删"，不该"看都没看就删了"。
    Why 不用 `is_truthy`：这是**开关**不是 JS 真值场；`"false"` / `0` / `null`
    按真值猜会把"停"当成"删"。
    """
    if not isinstance(payload, Mapping):
        return None
    if "dry_run" not in payload:
        return True
    value = payload["dry_run"]
    return value if isinstance(value, bool) else None


def _stale_candidate_summary(record: Mapping[str, Any]) -> dict[str, Any]:
    """候选的对外投影（键序＝`STALE_CANDIDATE_FIELDS` 的次序）。"""
    return {field: record.get(field) for field in STALE_CANDIDATE_FIELDS}


@router.post(PRUNE_STALE_PATH, status_code=status.HTTP_201_CREATED)
async def prune_stale_queue_route(request: Request) -> Any:
    """`{dry_run?}` ⇒ 201 `{ok, dryRun, candidates[], removed}`。

    - `dry_run` 缺省 `true`：只列候选、一个字节都不写；
    - `dry_run: false`：删掉候选（`running` ＋ `workspaceDir` 指不到目录 ＋
      `processId` 确定已死），`workspaceDir` 真实存在、进程还活着或问不出死活的
      `running` 记录**必须保留**（目录一时问不到不等于任务死了）；
    - 一条候选都没有 ⇒ `removed=0` 且**不写盘**（与既有删除入口同一个早退）。

    ## 为什么不开 GET

    删除面放在 POST 上，dry-run 只是同一动作的"不落盘"分支；两条路径共用一次
    快照（同一把进程内锁 ＋ 跨进程锁），不会出现"看完的列表和删的不是同一批"。
    """
    payload, failure = await _json_body(request)
    if failure is not None:
        return failure
    dry_run = read_dry_run(payload)
    if dry_run is None:
        return JSONResponse(
            status_code=400,
            content={
                "code": INVALID_REQUEST_CODE,
                "message": "dry_run must be a boolean when provided",
            },
        )
    try:
        result = await _ledger(request).prune_stale_queue_records(dry_run=dry_run)
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="generation-queue/prune-stale")
    return {
        "ok": True,
        "dryRun": result.dry_run,
        "candidates": [
            _stale_candidate_summary(record) for record in result.candidates
        ],
        "removed": result.removed,
    }


# ── 读侧剪枝（`prune_unavailable_queue_records`：汇总前丢掉不可用记录）────────
#
# 追加在文件尾：新增读侧能力不改动文件前中段的组织，复用时整块取走即可。

#: 画布节点上算「这一票已经没用了」的状态词：`error` 与 `queue_paused`。
#: `queue_paused` 不在 `ERROR_STATUSES` 里（"排队暂停"不是"出错"），但两种状态下
#: 队列记录都不该再算"在跑"。
GENERATION_ERROR_STATUS: Final = "error"
TERMINAL_CANVAS_QUEUE_STATUSES: Final = frozenset(
    {GENERATION_ERROR_STATUS, QUEUE_PAUSED_STATUS}
)

#: 画布文件在工作区根（`server.projects.CANVAS_FILE_NAME`）；放在私有目录里的
#: 布局已不再支持。


def _js_integer(value: Any) -> int | None:
    """JS `Number.isInteger` 的收窄：真整数与整数型浮点都算，bool 不算。

    Why 不直接用 `isinstance(value, int)`：盘上的 JSON 可能是 `2.0`（JS 里
    `Number.isInteger(2.0)` 为真）；bool 是 Python `int` 的子类，必须单独挡掉。
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, int):
        return value
    return None


def _queue_record_process_is_live(record: Mapping[str, Any]) -> bool:
    """`record.processId === process.pid` 或进程确认活着。

    ★ 判据：非整数 / `≤0` / 问不出死活一律**不算活**；只有 `alive` 才保留。
    这条是"僵尸票"的第一道判据——应用重启后，上一进程留下的 `running`
    记录在这里被剪掉（汇总时曾见「完成 50 分钟仍算生成中」正是这一类）。
    """
    process_id = _js_integer(record.get("processId"))
    if process_id is None or process_id <= 0:
        return False
    if process_id == os.getpid():
        return True
    return process_status(process_id) == PROCESS_STATUS_ALIVE


def _record_workspace_dir(record: Mapping[str, Any]) -> str | None:
    """`record.workspaceDir`：只认非空字符串（JS 真值语义）。

    Why 只认非空字符串：后续要用它拼 `canvas.json` 路径——数字/对象不能当路径；
    这里直接按"没有工作区"处置。

    ★ 防御性收窄：**只认绝对路径**。相对路径的去向取决于服务进程的
    CWD（写这条记录的人和我们启动时的工作目录未必是同一个）——拿它拼出来的
    `canvas.json` 可能根本是另一个目录的文件，据此剪记录就是拿错证据做删除/隐瞒。
    判不了 ⇒ 不剪（下一条 `_record_target_is_terminal` 直接回 `False`）。
    """
    value = record.get("workspaceDir")
    if not isinstance(value, str) or value == "":
        return None
    return value if os.path.isabs(value) else None


def _read_canvas_status_map(workspace_dir: str) -> dict[str, Any] | None:
    """读画布的 `节点 id → data.status`（**同步**，由 to_thread 调）。

    画布文件在工作区根（`<ws>/canvas.json`）。

    ★ 读不出来一律回 `None`（＝"判不了"）：读不到画布**不许**当作"目标已终态"
    去剪记录。
    """
    workspace_path = Path(workspace_dir)
    raw: str | None = None
    candidate = workspace_path / CANVAS_FILE_NAME
    try:
        raw = candidate.read_text(encoding="utf-8")
    except (OSError, ValueError):
        # `ValueError` 收 `UnicodeDecodeError`（`read_text` 解码失败会抛它）——
        # 解码失败与读失败都归到"判不了"，不当作"目标已终态"。
        return None
    try:
        parsed = json.loads(raw)
    except (ValueError, RecursionError):
        # 嵌套过深（`RecursionError`）同样归到"判不了"。
        return None
    nodes = parsed.get("nodes") if isinstance(parsed, Mapping) else None
    if not isinstance(nodes, list):
        return None
    status_by_id: dict[str, Any] = {}
    for node in nodes:
        if not isinstance(node, Mapping):
            continue
        node_id = node.get("id")
        if not isinstance(node_id, str):
            continue
        data = node.get("data")
        status_by_id[node_id] = data.get("status") if isinstance(data, Mapping) else None
    return status_by_id


def _record_target_is_terminal(
    record: Mapping[str, Any],
    status_by_workspace: Mapping[str, Mapping[str, Any] | None],
) -> bool:
    """目标节点**全部**处于终态才剪。

    `found` 记"至少命中一个目标节点"；任一命中节点不是终态 ⇒ `return false`；
    最后 `return found`（一个目标节点都没命中 ⇒ 保记录）。
    """
    workspace_dir = _record_workspace_dir(record)
    if workspace_dir is None:
        return False
    status_by_id = status_by_workspace.get(workspace_dir)
    if not status_by_id:
        return False
    target_ids: set[str] = set()
    add_generation_queue_record_node_ids(target_ids, dict(record))
    if not target_ids:
        return False
    found = False
    for node_id in target_ids:
        if node_id not in status_by_id:
            continue
        found = True
        if str(status_by_id[node_id]) not in TERMINAL_CANVAS_QUEUE_STATUSES:
            return False
    return found


def _partition_unavailable_queue_records(
    records: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """把"不可用"的队列记录挑出来（同步；整批进一次 `asyncio.to_thread`）。

    Why 整批进线程池：每个 workspace 一次文件读、每条记录一次进程判活——都是阻塞
    调用，放在事件循环上逐条问会卡住全站。

    Why 按 workspace 缓存：同一工作区的多条记录读的是同一份 `canvas.json`，
    逐条重读是 N 倍 I/O。
    """
    status_by_workspace: dict[str, dict[str, Any] | None] = {}
    retained: list[dict[str, Any]] = []
    dropped = 0
    for record in records:
        if not _queue_record_process_is_live(record):
            dropped += 1
            continue
        workspace_dir = _record_workspace_dir(record)
        if workspace_dir is not None and workspace_dir not in status_by_workspace:
            status_by_workspace[workspace_dir] = _read_canvas_status_map(workspace_dir)
        if _record_target_is_terminal(record, status_by_workspace):
            dropped += 1
            continue
        retained.append(dict(record))
    return retained, dropped


async def prune_unavailable_queue_records(
    records: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """`GET /api/generation-queue/summary` 的**只读**前置跳：剪掉不可用的队列记录。

    两道判据：

    1. **进程已死/问不出死活**的记录——应用重启或崩溃后，上一进程留下的
       `running` 票永远等不到收口，读这一跳就把它丢掉；
    2. **画布目标节点已终态**（`error` / `queue_paused`）的记录——卡片已经报错或被
       暂停，队列里那一票不再算"在跑"。

    ★ **只读**：剪枝结果不回写队列表——清理由 `POST /api/generation-queue/prune-stale`
    （管理员出口）承担。这样 GET 不引入跨进程写锁，读侧不会因为写盘失败变 500。

    ★ 不改变出网形状：返回值仍交给 `summarize_queue_records`，键序/计数口径不动。
    """
    retained, dropped = await asyncio.to_thread(
        _partition_unavailable_queue_records, list(records)
    )
    if dropped:
        # 不静默：剪掉了多少条进日志，运维才追得到"为什么计数变少"。
        logger.warning(
            "[generation-queue] pruned %d unavailable record(s) from summary "
            "(dead process or terminal canvas target)",
            dropped,
        )
    return retained
