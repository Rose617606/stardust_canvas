r"""直跑口：`POST /api/comfyui/workflows/{workflow_id}/run`。

本口只有一个执行者：收请求 → 形状闸 → 查工作流库 → 拼载荷 → 引擎提交并记账 →
后台跑完长尾 → 回 `{"ok": true, "task_id": ...}`。向内嵌编辑器派活的 WS 形态没有调用方，
且与真跑共用同一个执行者，因此不另立一条。

| 项 | 值 | 说明 |
|---|---|---|
| 路径 | `/api/comfyui/workflows/{workflow_id}/run` | 前缀 `api/comfyui` ＋ `workflows/:workflowId/run` |
| 成功码 | **200** | 固定 200；框架对 POST 的默认 201 在本口不适用 |
| body | 宽收（多余键不报 400）；解析层要求 JSON 对象 | 标量 body 与坏 JSON 都在解析层回 400（见 `_read_body_object`） |
| 角色门 | **不加** | 本仓没有网关角色那一层 |
| 响应体 | `{"ok": true, "task_id": <账本 taskId>}` | `task_id` 即 `src/engines/comfyui_engine.py` 的 `WorkflowSubmission.task_id`，也是查询口 `src/server/routers/generation_task_query.py` 的 `find_active_record` 认的同一个 id |

## 三个入参键（其余一律不读）

| 键 | 处置 |
|---|---|
| `overrides`（参数覆盖 map） | **进注入**（`src/engines/workflow_library.py` 的 `WorkflowLibrary.inject`）——面板上拧过的值从这里进来。形状闸在此：不是对象 ⇒ 400 `overrides must be an object`；字段域不由本层限定，交给货单/键约定 |
| `count`（出几条） | 接受 1..50 的整数，越界为固定消息；**v1 只支持 1**：`>1` 显式 400 `COUNT_UNSUPPORTED`，本口没有批次面，不静默降级 |
| `image_paths`（参考图数组） | **原样进载荷**：上传与注入归引擎（`src/engines/comfyui_engine.py` 的 `_reference_params`，连同同段的 `_reference_source_file`／`_reference_upload_name`）；本层不碰 |
| `inputs` / `input_values` / `input_bindings` / `repair_operations` / `expected_source_sha256` / `target` / `session_id` / `workflow_id` / … | **不读**（宽收） |

## 执行模型：提交即回（长尾在后台）

```
收 body → 形状闸 → 库里有没有这一条（无 ⇒ 404）
  → 拼载荷（backend / model_id / [params] / [image_paths]）
  → engine.submit_workflow(...)   ← 步 1-3.5：读库→注入→预检→发活→记账
       失败 ⇒ 折成 400／502／503（`_engine_failure_response`）
  → asyncio.create_task(engine.finish_workflow(...))   ← 步 4-5：等出活→取货→回画布→收口
  → 200 {"ok": true, "task_id": ...}
```

**本路由绝不在请求里等轮询/取货**：`finish_workflow` 那条长尾（分钟级）进后台任务，
进度由查询口读账本、产物回画布走引擎既有那一跳。长尾的失败**不许静默**（error 级日志）。

## 这一层**不做**什么

- 不碰应用装配（`src/server/app.py` 的 `create_app` 负责挂载本模块的 `router`）；
- 不碰引擎内部（只调 `submit_workflow` / `finish_workflow` 两个公开口）；
- 不建编辑器／WS／会话那一套（本口不需要）；
- 不读 `source_node_id` 支、不读 agent 名单、不做精选（`template:`）支。
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Mapping
from typing import Any, Final

from fastapi import APIRouter, Request

from canvas.media_editor import (
    PRECONDITION_CODE_MODEL_MISSING,
    PRECONDITION_CODE_NODE_MISSING,
    PRECONDITION_CODE_RUNTIME_NOT_RUNNING,
)
from engines.comfyui_engine import (
    BACKEND_KEY,
    ENGINE_BACKEND,
    ERROR_CODE_BAD_PROMPT_ID,
    ERROR_CODE_H3_AIMDO_SIZE_UNSUPPORTED,
    ERROR_CODE_INVALID_PAYLOAD,
    ERROR_CODE_MODEL_ID_MISSING,
    ERROR_CODE_RECORD_PERSIST_FAILED,
    ERROR_CODE_RECORD_PREFLIGHT_FAILED,
    ERROR_CODE_REFERENCE_PATHS,
    ERROR_CODE_REFERENCE_UPLOAD,
    ERROR_CODE_SUBMIT_REJECTED,
    ERROR_CODE_SUBMIT_TRANSPORT,
    ERROR_CODE_WORKFLOW_UNUSABLE,
    MODEL_ID_KEY,
    PARAMS_KEY,
    REFERENCE_IMAGE_KEY,
    ComfyUIGenerateEngine,
    WorkflowSubmission,
)
from engines.generation_ledger import MEDIA_TYPE_VIDEO, GenerationLedger, LedgerHandle
from server.http_errors import error_response
from server.routers.comfyui_workflows import _json_response, _not_found

logger = logging.getLogger(__name__)

WORKFLOW_RUN_PATH: Final = "/api/comfyui/workflows/{workflow_id}/run"

# 成功恒 **200**：框架对 POST 的默认 201 在本口不适用。
SUCCESS_STATUS_CODE: Final = 200

# ── body 里读的三个键（其余宽收不读）────────────────────────────────────

KEY_OVERRIDES: Final = "overrides"
KEY_COUNT: Final = "count"
# `image_paths` 这一格：body 的键名与**载荷的键名**是同一个词（引擎的
# `REFERENCE_IMAGE_KEY`，也是 `group_execution` 拼载荷时用的那个）——所以只留一个名字。
KEY_IMAGE_PATHS: Final = REFERENCE_IMAGE_KEY

# 未给 `count` 与给 `null` 都取默认值 1；域是 1..50 的整数。
COUNT_DEFAULT: Final = 1
COUNT_MIN: Final = 1
COUNT_MAX: Final = 50
COUNT_INVALID_MESSAGE: Final = "count must be an integer from 1 to 50"
COUNT_UNSUPPORTED_MESSAGE: Final = (
    "count is not supported yet: this port dispatches one job per request "
    "and returns a single task_id"
)
OVERRIDES_INVALID_MESSAGE: Final = "overrides must be an object"

# ── 本边界的错误码（全仓库"错误体必带码"）────────────────────────────────

INVALID_REQUEST_CODE: Final = "INVALID_REQUEST"
INVALID_BODY_MESSAGE: Final = "request body must be a JSON object"
COUNT_INVALID_CODE: Final = "COUNT_INVALID"
COUNT_UNSUPPORTED_CODE: Final = "COUNT_UNSUPPORTED"
WORKFLOW_UNUSABLE_CODE: Final = "WORKFLOW_UNUSABLE"
SUBMIT_FAILED_CODE: Final = "SUBMIT_FAILED"
REFERENCE_UPLOAD_FAILED_CODE: Final = "REFERENCE_UPLOAD_FAILED"
RECORD_PREFLIGHT_FAILED_CODE: Final = "RECORD_PREFLIGHT_FAILED"
RECORD_PERSIST_FAILED_CODE: Final = "RECORD_PERSIST_FAILED"
ENGINE_NOT_WIRED_CODE: Final = "ENGINE_NOT_WIRED"
INTERNAL_ERROR_CODE: Final = "INTERNAL_ERROR"

ENGINE_NOT_WIRED_MESSAGE: Final = (
    "this app has no generation engine with a ledger "
    "(app.state.canvas_group_executor.generate_engine.ledger) — the run port needs it: "
    "it answers with the ledger task id and the long tail settles the same record"
)

# 引擎失败码 → 本边界的 (状态码, 码, retryable)。
# - 400：载荷/库层那一族（表里是"请求里那一份东西不对"）
# - 502：云端那一族（传输 / 被拒 / 拿不回 id / 参考图传不上去）
# - 503：本机盘面那一族（账本预检不过、记账没成且取消确认）——预检不过也折成 503
# ★ 第三格 retryable：调用方靠这个结构化信号决定要不要重试，不许它从状态码猜。
# 判据＝引擎侧真行为——
# - True  ＝ 重试安全（活确定没发出，或云端已确认取消）；
# - False ＝ 盲目重试可能双份算力/无意义（传输断＝接没接不明；请求错＝重试原样再错）。
# 未记录码按最保守处置（False）。
_FAILURE_TABLE: Final[dict[str, tuple[int, str, bool]]] = {
    ERROR_CODE_INVALID_PAYLOAD: (400, INVALID_REQUEST_CODE, False),
    ERROR_CODE_MODEL_ID_MISSING: (400, INVALID_REQUEST_CODE, False),
    ERROR_CODE_WORKFLOW_UNUSABLE: (400, WORKFLOW_UNUSABLE_CODE, False),
    ERROR_CODE_REFERENCE_PATHS: (400, INVALID_REQUEST_CODE, False),
    # 请求尺寸不可用，活没出门；原样重试会再错 ⇒ 400/False。
    ERROR_CODE_H3_AIMDO_SIZE_UNSUPPORTED: (
        400,
        ERROR_CODE_H3_AIMDO_SIZE_UNSUPPORTED,
        False,
    ),
    ERROR_CODE_SUBMIT_REJECTED: (502, SUBMIT_FAILED_CODE, True),  # 明确拒收＝没接活
    ERROR_CODE_SUBMIT_TRANSPORT: (502, SUBMIT_FAILED_CODE, False),  # 状态未知的判定见文件末尾覆盖
    ERROR_CODE_BAD_PROMPT_ID: (502, SUBMIT_FAILED_CODE, False),  # 拿不回 id≠没发出
    ERROR_CODE_REFERENCE_UPLOAD: (502, REFERENCE_UPLOAD_FAILED_CODE, True),  # 主活未提交
    ERROR_CODE_RECORD_PREFLIGHT_FAILED: (503, RECORD_PREFLIGHT_FAILED_CODE, True),  # 活没出门
    ERROR_CODE_RECORD_PERSIST_FAILED: (503, RECORD_PERSIST_FAILED_CODE, True),  # 已确认取消
    # ★ 本地前置条件没满足（运行时未启动／缺模型／缺节点）——与编辑链同一套码与 503 口径。
    # 三格都**没发出去**（活没出门）⇒ 用户把环境弄好后原样重试能成，所以
    # `retryable=true`；码原样出去，前端与 agent 都按同一个词分流。
    PRECONDITION_CODE_RUNTIME_NOT_RUNNING: (
        503,
        PRECONDITION_CODE_RUNTIME_NOT_RUNNING,
        True,
    ),
    PRECONDITION_CODE_MODEL_MISSING: (503, PRECONDITION_CODE_MODEL_MISSING, True),
    PRECONDITION_CODE_NODE_MISSING: (503, PRECONDITION_CODE_NODE_MISSING, True),
}

router = APIRouter()

# 长尾任务的**强引用**：本进程活着期间别让 GC 把没跑完的活收走
# （同形做法见 `src/canvas/audio_peaks_service.py` 的 `_inflight`：done 回调自摘）。
_BACKGROUND_TASKS: Final[set[asyncio.Task[Any]]] = set()


# ── 接缝：引擎从**既有挂点**取（与查询口同一条口径，不另建第二个）────────


class _NotWiredError(RuntimeError):
    """这台 app 上没接引擎／账本（本路由要两样都在）。"""


def _engine(request: Request) -> ComfyUIGenerateEngine:
    """`app.state.canvas_group_executor.generate_engine`（建 app 时就挂上的那个真件）。

    ★ 没接、没带账本都回 503：这条口答的是"账本 task id"，而账本不在就没法答
    （与查询口 `src/server/routers/generation_task_query.py` 的 `_ledger` 同一条判据）。
    """
    engine = getattr(
        getattr(request.app.state, "canvas_group_executor", None), "generate_engine", None
    )
    if not callable(getattr(engine, "submit_workflow", None)) or not callable(
        getattr(engine, "finish_workflow", None)
    ):
        raise _NotWiredError(ENGINE_NOT_WIRED_MESSAGE)
    if not isinstance(getattr(engine, "ledger", None), GenerationLedger):
        raise _NotWiredError(ENGINE_NOT_WIRED_MESSAGE)
    return engine


# ── 路由 ────────────────────────────────────────────────────────────────


@router.post(WORKFLOW_RUN_PATH)
async def run_workflow_route(request: Request, workflow_id: str) -> Any:
    """跑一条工作流：**提交即回**，响应带上账本 task id（进度走查询口）。"""
    try:
        engine = _engine(request)
    except _NotWiredError as error:
        logger.error("直跑口：%s", error)
        return _json_response(503, {"code": ENGINE_NOT_WIRED_CODE, "message": str(error)})

    body, failure = await _read_body_object(request)
    if failure is not None:
        return failure

    # ── 存在性：库里列出它才算在（判据只有库一处；与详情路由同一条判据）──
    try:
        known_ids = {summary.workflow_id for summary in engine.library.list_workflows()}
    except Exception as error:  # noqa: BLE001 — 盘上那份读不了 ⇒ 统一出口（500 必记日志）
        return error_response(error, context="comfyui-workflow-run")
    if workflow_id not in known_ids:
        return _not_found()

    # ── 三个键（其余宽收不读）──────────────────────────────────────────
    overrides, failure = _read_overrides(body)
    if failure is not None:
        return failure
    count_gate = _read_count(body)
    if count_gate is not None:
        return count_gate

    payload = _build_payload(workflow_id, body=body, overrides=overrides)

    # ── 幂等：键 → 台账。同键同载荷直接回已记录 task_id，不打上游 ──────────────
    try:
        store = get_submit_idempotency_store(request, engine)
        resolution = resolve_idempotency_key(
            request,
            route=WORKFLOW_RUN_PATH,
            stable_inputs=workflow_id,
            payload=payload,
            # 参考路径的"工作区内绝对/相对"归一（引擎的 output_root 就是参考路径的根）。
            workspace_root=getattr(engine, "output_root", None),
        )
    except (InvalidIdempotencyKeyError, InvalidIdempotencyPayloadError) as error:
        logger.warning("直跑口：幂等键/载荷不合规（%s）——按 400 处置", error)
        return invalid_idempotency_request_response(str(error))
    except SubmitIdempotencyStoreError as error:
        logger.error("直跑口：提交幂等台账不可用：%s", error)
        return idempotency_store_unavailable_response()

    # 同键闸：并发同键双提交时，后到者等前一条落定，再按台账重放/报冲突。
    try:
        async with store.gate(resolution.storage_key):
            record = await store.lookup(resolution.storage_key)
            if record is not None and record.payload_sha256 != resolution.payload_sha256:
                logger.warning("直跑口：同一个幂等键被复用到另一份载荷上——409")
                return idempotency_conflict_response()
            if record is not None:
                plan = await decide_replay(
                    store, record, resolution, engine.ledger, engine=engine
                )
                if plan.kind is ReplayKind.PROCESSING:
                    logger.info(
                        "直跑口：同键同载荷命中在途记录（task_id=%s）——长尾已在跑",
                        plan.task_id,
                    )
                    return _success_response(plan.task_id)
                if plan.kind is ReplayKind.COMPLETED:
                    logger.info(
                        "直跑口：同键同载荷命中已完成记录（task_id=%s）", plan.task_id
                    )
                    return _success_response(plan.task_id)
                if plan.kind is ReplayKind.RECOVER:
                    # 账本里还在途、本进程没有长尾（重启/换实例）：用记录里的现场接回来。
                    logger.warning(
                        "直跑口：task_id=%s 仍在途——按幂等记录恢复长尾",
                        plan.task_id,
                    )
                    recovered = WorkflowSubmission(
                        task_id=plan.task_id,
                        handle=LedgerHandle(
                            active_id=plan.active_id,
                            queue_id=plan.queue_id,
                            task_id=plan.task_id,
                        ),
                    )
                    _start_finish(
                        engine=engine,
                        payload=plan.payload,
                        submission=recovered,
                        idempotency=IdempotencyContext(
                            store=store,
                            resolution=resolution,
                            payload=plan.payload,
                            media_type=plan.media_type,
                        ),
                    )
                    return _success_response(plan.task_id)
                if plan.kind is ReplayKind.UNKNOWN:
                    logger.warning(
                        "直跑口：同键记录判不了在途与否（task_id=%s）——按状态未知回",
                        plan.task_id,
                    )
                    return _engine_failure_response(
                        {
                            "error_code": ERROR_CODE_SUBMIT_UNKNOWN,
                            "error": plan.message or "submit status is unknown",
                        }
                    )
                if record.status == STATUS_SUBMITTED:
                    # 派生键过了重放窗口：**按新提交处理**（有意的再次生成不被永久吞掉）。
                    logger.info(
                        "直跑口：派生键记录已过重放窗口（%ss）——按新提交处理",
                        int(DERIVED_KEY_REPLAY_TTL_SECONDS),
                    )

            # ── 提交（步 1-3.5）：失败当场折成 HTTP；成功 ⇒ 立刻拿到 task id ──────
            # 上下文挂在当前任务上：引擎在"注入后、预检/发活前"这个原子点把结局与
            # task_id 一起写下（路由的 per-key 闸罩住整个 await）。
            with idempotency_scope(
                IdempotencyContext(
                    store=store,
                    resolution=resolution,
                    payload=payload,
                    media_type=MEDIA_TYPE_VIDEO,
                )
            ) as idempotency:
                submission, engine_failure = await engine.submit_workflow(
                    payload, media_type=MEDIA_TYPE_VIDEO
                )
            if engine_failure is not None:
                if not idempotency.recorded:
                    # 替身引擎没有原子点那一写：路由补写（真实引擎已写则不重复）。
                    await remember_engine_failure(store, resolution, engine_failure)
                return _engine_failure_response(engine_failure)

            if not idempotency.recorded:
                handle = submission.handle
                await remember_submitted(
                    store,
                    resolution,
                    submission.task_id,
                    payload=payload,
                    media_type=MEDIA_TYPE_VIDEO,
                    active_id=None if handle is None else handle.active_id,
                    queue_id=None if handle is None else handle.queue_id,
                )
            _start_finish(
                engine=engine,
                payload=payload,
                submission=submission,
                idempotency=idempotency,
            )
            return _success_response(submission.task_id)
    except SubmitIdempotencyStoreError as error:
        logger.error("直跑口：提交幂等台账不可用：%s", error)
        return idempotency_store_unavailable_response()


def _success_response(task_id: str) -> Any:
    """成功体（首发与幂等重放**同一份**）：`{"ok": true, "task_id": ...}` ＋ 200。"""
    return _json_response(SUCCESS_STATUS_CODE, {"ok": True, "task_id": task_id})


# ── body 三格 ───────────────────────────────────────────────────────────


async def _read_body_object(
    request: Request,
) -> tuple[Mapping[str, Any], Any]:
    """把 body 按三层收（解析层 → 对象/数组 → 键），本口不设 DTO 校验。

    | body | 处置 |
    |---|---|
    | 空 | 按"一个键都没给"照跑 |
    | 首非空白字符不是 `{` / `[`（标量：`null`／串／数／布尔） | **400**（码 `INVALID_REQUEST`，消息用 `INVALID_BODY_MESSAGE`）：解析层就拒，到不了取键那一步 |
    | 解不开（坏 JSON，含深嵌套） | 400（同一句） |
    | 数组 | 按"一个键都没给"照跑（取键自然落空） |
    | 对象 | 正常读键 |

    ★ 标量那一格**必须**是 400 而不是"当没给键"：后者会**白发一发真活**（云端真烧算力、
    账本真起一条）——与这条口反复强调的"别双发／别白发"同族。
    """
    raw = await request.body()
    if not raw:
        # 空 body 按「一个键都没给」处理，不是"体不成立"。
        return {}, None
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError) as error:
        # `ValueError` 盖住 `JSONDecodeError` 与 `UnicodeDecodeError`；`RecursionError` 是
        # 深嵌套那格（与 `asset_tags.py` 的 `_decode_body` 收的同一族）。
        logger.warning("直跑口：请求体不是合法 JSON（%s）——按 400 处置（解析层那一格）", error)
        return {}, _json_response(
            400, {"code": INVALID_REQUEST_CODE, "message": INVALID_BODY_MESSAGE}
        )
    if isinstance(payload, list):
        logger.info(
            "直跑口：请求体是数组（strict 解析层放行）——按「一个键都没给」处置"
            "（取键落空，得 undefined）"
        )
        return {}, None
    if not isinstance(payload, Mapping):
        logger.warning(
            "直跑口：请求体是标量（%r）——strict 解析层直接 400；"
            "不许当「没给键」照跑（那会白发一发真活）",
            payload,
        )
        return {}, _json_response(
            400, {"code": INVALID_REQUEST_CODE, "message": INVALID_BODY_MESSAGE}
        )
    return payload, None


def _read_overrides(body: Mapping[str, Any]) -> tuple[dict[str, Any], Any]:
    """`overrides` 的形状闸：不是对象 ⇒ 400，消息固定。

    ★ 只判"是不是对象"：字段域由货单/键约定定（见模块 docstring），
    交给 `src/engines/workflow_library.py` 的 `WorkflowLibrary.inject` 去认——认不出就回 `workflow-unusable` ⇒ 400。
    ★ **空表 `{}` 放行**（＝"没拧任何旋钮"）：`overrides` 是任意参数图，
    空图无害 ⇒ 与"没给"同解。
    """
    if KEY_OVERRIDES not in body:
        return {}, None
    value = body[KEY_OVERRIDES]
    # 非对象（`null`／串／数／数组）都进这一格；JSON 值域里与 JS 的"非对象或数组"判据同解。
    if not isinstance(value, Mapping):
        return {}, _json_response(
            400, {"code": INVALID_REQUEST_CODE, "message": OVERRIDES_INVALID_MESSAGE}
        )
    return dict(value), None


def _read_count(body: Mapping[str, Any]) -> Any:
    """`count` 那道闸：不过 ⇒ 回一份 400；过 ⇒ `None`。

    ★ 它**只做闸**：v1 恒一条活，值本身用不上（`count == 1` 与"没给"是同一件事）。

    取值规则：`null` 与"没给"都取 1；整数才算（`true` 不是整数、`1.0` 是——本接口按数值判整）。
    """
    value = body.get(KEY_COUNT)
    if value is None:
        return None
    if not _is_js_integer(value) or value < COUNT_MIN or value > COUNT_MAX:
        return _json_response(
            400, {"code": COUNT_INVALID_CODE, "message": COUNT_INVALID_MESSAGE}
        )
    if value != COUNT_DEFAULT:
        return _json_response(
            400, {"code": COUNT_UNSUPPORTED_CODE, "message": COUNT_UNSUPPORTED_MESSAGE}
        )
    return None


def _is_js_integer(value: Any) -> bool:
    """整数判据：数是整数（含 `1.0`）、`true` 不是、别的类型不是。"""
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    if isinstance(value, float):
        return value.is_integer()
    return False


def _build_payload(
    workflow_id: str, *, body: Mapping[str, Any], overrides: Mapping[str, Any]
) -> dict[str, Any]:
    """路由手上这几格 → 引擎的载荷（形状同 `src/canvas/group_execution.py` 的 `CanvasGroupExecutor._run_generator_inner`）。

    ★ 条件键：`overrides` 给了才出现，免得多出一格空表在账本里看着像"给过一份空的"。
    """
    payload: dict[str, Any] = {BACKEND_KEY: ENGINE_BACKEND, MODEL_ID_KEY: workflow_id}
    if KEY_OVERRIDES in body:
        payload[PARAMS_KEY] = dict(overrides)
    if KEY_IMAGE_PATHS in body:
        payload[KEY_IMAGE_PATHS] = body[KEY_IMAGE_PATHS]
    return payload


# ── 失败面 ──────────────────────────────────────────────────────────────


def _engine_failure_response(failure: Mapping[str, Any]) -> Any:
    """引擎的失败回表 → 本边界的 HTTP（消息直接用引擎回表里的 `error`，本层不改写判词）。"""
    error_code = failure.get("error_code")
    status_code, code, retryable = _FAILURE_TABLE.get(
        error_code, (500, INTERNAL_ERROR_CODE, False)
    )
    message = failure.get("error")
    if not isinstance(message, str) or not message:
        # 防御：引擎的 `_failure` 恒带 `error`；真缺了也不许回一句空话（把那份回表带出去）。
        logger.error("直跑口：引擎的失败回表没有可用的 error —— 原样带出这一份：%r", failure)
        message = f"unclassified engine failure: {failure!r}"
    if status_code == 500:
        logger.error(
            "直跑口：引擎回了没登记过的失败码 %r（%s）——按 500 出网", error_code, message
        )
    return _json_response(
        status_code, {"code": code, "message": message, "retryable": retryable}
    )


def _start_finish(
    *,
    engine: ComfyUIGenerateEngine,
    payload: Mapping[str, Any],
    submission: WorkflowSubmission,
    idempotency: IdempotencyContext | None = None,
) -> None:
    """开长尾（步 4-5）——**不 await**：请求到此为止（提交即回）。

    `mark_finish_active` 是进程内的"这条长尾已经在跑"记录：重放时靠它决定回
    `processing` 还是接回来；同一 task_id 不会起第二条长尾。
    """
    if idempotency is not None and not idempotency.store.mark_finish_active(
        submission.task_id
    ):
        logger.warning(
            "直跑口：task_id=%s 的长尾已在跑——不重复开第二条", submission.task_id
        )
        return
    task = asyncio.create_task(
        _finish_and_log(
            engine=engine,
            payload=payload,
            submission=submission,
            idempotency=idempotency,
        )
    )
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)


async def _finish_and_log(
    *,
    engine: ComfyUIGenerateEngine,
    payload: Mapping[str, Any],
    submission: WorkflowSubmission,
    idempotency: IdempotencyContext | None = None,
) -> None:
    """长尾：引擎的 `finish_workflow` ＋ **失败必须留痕**（禁止静默失败）。

    ★ 只收 `Exception`：`CancelledError`（进程退场）要照常往上走——它不是"这一步失败"。
    ★ 终态回写幂等台账：完成 ⇒ `completed`、失败 ⇒ `failed`；重放不再把
      失败任务钉成 `processing`。
    """
    try:
        try:
            result = await engine.finish_workflow(payload=payload, submission=submission)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — 长尾炸了只留痕：请求早就回了，没有第二张脸可改
            # 先记日志再回写台账：台账写盘是 await，进程退场可能在它之前取消任务
            # ——现场必须先留痕（禁止静默失败优先于终态回写）。
            logger.error(
                "直跑口：task_id=%s 的长尾炸了（产物可能没回画布，账本那条按「这个节点归我」留着）",
                submission.task_id,
                exc_info=True,
            )
            if idempotency is not None:
                await idempotency.record_terminal(False)
            return
        ok = isinstance(result, Mapping) and bool(result.get("ok"))
        if idempotency is not None:
            await idempotency.record_terminal(ok)
        if not ok:
            logger.error(
                "直跑口：task_id=%s 的长尾回失败：%s（error_code=%r）——产物回画布那一跳没走完时，"
                "这条记录按引擎的留/清表处置",
                submission.task_id,
                result.get("error") if isinstance(result, Mapping) else result,
                result.get("error_code") if isinstance(result, Mapping) else None,
            )
    finally:
        if idempotency is not None:
            idempotency.store.mark_finish_done(submission.task_id)


# ══════════════════════════════════════════════════════════════════════
# 幂等
# ══════════════════════════════════════════════════════════════════════
#
# ## 幂等（重放判据见 `src/server/routers/submit_idempotency.py` 的 `decide_replay`）
#
# - 调用方带 `Idempotency-Key`；没带按 `route + 稳定入参（本口是 workflow_id）＋
#   payload_sha256` 派生（**不能由任务 id 派生**：任务 id 是提交成功后才有的，
#   重试时拿不到，见 `src/server/routers/submit_idempotency.py` 的 `resolve_idempotency_key`）。
# - 同键同载荷：回已记录 task_id；在途长尾还在跑 ⇒ `processing`，账本里还在途而本进程
#   没有长尾 ⇒ 用台账里的现场接回来；已完成 ⇒ 回同一 task_id；失败 ⇒ 允许新提交。
# - 同键不同载荷：409 `IDEMPOTENCY_CONFLICT`；台账读不了：503 fail-closed。
# - 上游 4xx ⇒ 502 `SUBMIT_FAILED`/true；5xx/408/传输断 ⇒ 502 `SUBMIT_STATUS_UNKNOWN`/false。
#
# ★ 这一块的 import 与表覆盖放文件末尾：它们在模块加载时执行一次，函数体到请求期
# 才解析这些全局名，加载完成时已全部就位。
from server.routers.submit_idempotency import (  # noqa: E402
    DERIVED_KEY_REPLAY_TTL_SECONDS,
    STATUS_SUBMITTED,
    IdempotencyContext,
    InvalidIdempotencyKeyError,
    InvalidIdempotencyPayloadError,
    ReplayKind,
    SubmitIdempotencyStoreError,
    decide_replay,
    get_submit_idempotency_store,
    idempotency_conflict_response,
    idempotency_scope,
    idempotency_store_unavailable_response,
    invalid_idempotency_request_response,
    remember_engine_failure,
    remember_submitted,
    resolve_idempotency_key,
)
from engines.comfyui_engine import ERROR_CODE_SUBMIT_UNKNOWN  # noqa: E402

# 上游 5xx / 传输断那一格——"活可能已经进队列，但本仓拿不到身份"。
# 与 `SUBMIT_FAILED`（明确拒收）分开：调用方对这两格的处置相反（后者可重试）。
SUBMIT_STATUS_UNKNOWN_CODE: Final = "SUBMIT_STATUS_UNKNOWN"

# ★ 覆盖两行：上游 **4xx** 才是"明确拒收"（`SUBMIT_FAILED`、retryable=true）；
# 上游 **5xx / 408 / 传输断**是"状态未知"（`SUBMIT_STATUS_UNKNOWN`、retryable=false）
# ——活可能已经进队列。若把 5xx 与传输断都说成 `SUBMIT_FAILED`，其中 5xx 还标可重试，
# 会诱导调用方重发一个可能已经在跑的任务。
# Why 用 update 而不是写进上面的字面量表：两行在模块加载完成前补齐，函数到请求期
# 才读表，因此覆盖与字面量等价。
_FAILURE_TABLE.update(
    {
        ERROR_CODE_SUBMIT_UNKNOWN: (502, SUBMIT_STATUS_UNKNOWN_CODE, False),  # 上游 5xx/408
        ERROR_CODE_SUBMIT_TRANSPORT: (502, SUBMIT_STATUS_UNKNOWN_CODE, False),  # 传输断
    }
)
