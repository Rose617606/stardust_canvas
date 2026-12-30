"""生成闭环路由。

本文件挂载生成相关的 HTTP 路由：占位卡创建/失败/清理/对账、群组重跑、
生成任务建卡、工作流清单，以及图片、视频、语音的同步与提交两种入口。

写路由通过 Canvas 与 dto_whitelist 处理；错误响应统一走
server.http_errors.error_response。路由状态码与请求形状由本文件及
dto_whitelist 的 DTO 记录共同约束，未知字段闸在进入处理函数之前执行。
"""

import asyncio
import json
import logging
import math
import os
import re
import uuid
from typing import Any, Final, Mapping

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse

from canvas.constants import EMPTY_CANVAS_MODE, MAX_REQUEST_BODY_BYTES
from canvas.generation_lifecycle import (
    cleanup_placeholder,
    reconcile_in_flight_generation_nodes,
)
from canvas.generation_references import resolve_reference_asset_ids
# 起点那张卡的构造器与它的两条判据。判据**只此一份**——路由与构造器共用，
# 见 `is_generation_task_node_type` 的 Why。
from canvas.generation_task_card import (
    GENERATION_TASK_NODE_TYPES,
    is_generation_task_backend,
    is_generation_task_model_id,
    is_generation_task_node_type,
)
from canvas.incremental_layout import resolve_absolute_position
# 名册：`placeholder/fail` 的隐式并发重试载荷要它（见那一处调用点的注释）。
from canvas.number_parse import parse_number
from canvas.media_asset_record import (
    MediaAssetRecorder,
    generate_output_path,
    to_workspace_relative,
)
from canvas.model_registries import MODEL_REGISTRIES
# 新卡让位用的两套判据：`resolve_node_footprint` 是读侧算卡片占位的唯一口径，
# `default_node_size_for_type` 是它四级兜底的最后一级（这里当"宽度取不回来"的兜底）。
from canvas.node_size import default_node_size_for_type, resolve_node_footprint
from canvas.group_execution import (
    BadRequestError as GroupExecutionBadRequest,
    CanvasGroupExecutor,
    NodeAlreadyExecutingError,
    is_reexecutable_generation_node,
)
from canvas.placeholder_lifecycle import (
    PlaceholderSourceNotFoundError,
    add_placeholder,
    fail_placeholder,
)
# 位置那条判据与**写侧**同一条判据（`position_canonical.is_finite_canvas_position`）：
# 路由自己写一套"是不是两个数"迟早与写侧漂开，而漂开的那一格是静默的
# （写侧的 `canonicalize` 会把不合法的位置整条丢掉，一句日志都没有）。
from canvas.position_canonical import is_finite_canvas_position
from canvas.value_semantics import is_truthy, trim_text
from canvas.service import Canvas
# 配音两条的执行体那一跳（双轨缝）：选轨口 ＋ 数据形状 ＋ 错误族。
# ★ 两件事**必须分清**（用户定案）：
from canvas.tts_synthesizer import (
    BACKEND_AUTO,
    DEFAULT_SPEECH_MODEL,
    DEFAULT_VOICE_ID,
    STAGE_CLOUD_RESPONSE,
    STAGE_LOCAL_HTTP,
    STAGE_PARSE,
    TtsBadRequestError,
    TtsError,
    TtsNotConfiguredError,
    TtsRequest,
    TtsTrackUnsupportedError,
    TtsUpstreamError,
    UNKNOWN_BACKEND_CODE,
    UNKNOWN_BACKEND_TEMPLATE,
    BACKEND_NOT_ASYNC_CAPABLE_CODE,
    BACKEND_NOT_ASYNC_CAPABLE_TEMPLATE,
    backend_for_track,
    resolve_tts_synthesizer,
    resolve_tts_track,
    sanitize_upstream_message,
    speech_backend_track,
)
# 工作流库：`GET api/canvas/workflows` 列盘上那几条。它只读一个
# 目录、无状态（`WorkflowLibrary` 只揣一个 `root`），所以那条路由**每次请求**新建一个
# ——理由写在那条路由的 docstring 里（与 `Canvas` 那条"只能有一个实例"的规矩
from engines.workflow_library import WorkflowLibrary
# 同一条闸的共用件（`forbidNonWhitelisted` 的**键序**与**原型链盲区**两条规则都在
# 那里）。本文件这一批四个 DTO 类的白名单也在那里
# 记录（见模块头「这道闸现在是共享件」）——不在这里再写第二份名单、也不写第二个
# `_unknown_property`。
from engines.comfyui_engine import (
    ENGINE_BACKEND,
    ERROR_CODE_SUBMIT_UNKNOWN,
    WorkflowSubmission,
)
# 生成账本：提交口要的那一半身份（`task_id`）就写在它的在途账本里，而查询口
# （`generation_task_query.py`）只按那一份文件找 ⇒ 没账本这条口答不了实话（503）。
from engines.generation_ledger import GenerationLedger, LedgerHandle
from canvas.plugin_data import bucket_keys
from server.dto_whitelist import (
    DTO_ROUTE_EXECUTE_GROUP,
    DTO_ROUTE_GENERATE_IMAGE,
    DTO_ROUTE_GENERATE_VIDEO,
    DTO_ROUTE_GENERATION_TASK,
    DTO_ROUTE_PLACEHOLDER,
    DTO_ROUTE_PLACEHOLDER_CLEANUP,
    DTO_ROUTE_PLACEHOLDER_FAIL,
    PROTOTYPE_BLIND_KEYS,
    check_dto_gate,
    report_unknown_dto_fields,
)
from server.http_errors import error_response
# 引擎失败回表 → HTTP 的**那一张表**（与直跑口同源）。借的不是"那一条路由"，是
# **判据本体**：同一个 `error_code` 在两条口上必须折成同一个状态码与同一个码，各写一份
# 就是两份会各自漂的映射（工程规范第 4 条）。长尾那半不借——它的日志文案写着"直跑口"，
# 借过来会把这条口的事故报成另一条路由（见 `_start_submit_finish`）。
from server.routers.workflow_run import _engine_failure_response
# 提交幂等：两条 HTTP 提交口共用同一份台账与同一套键派生规则。
# 幂等落**路由层**（引擎漏斗被"两段口等价测试"钉着，且漏斗里只剩提交后才有的 id）。
from server.routers.submit_idempotency import (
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

router = APIRouter()

# 本文件要用日志（那两条生成口会记"收下但不消费"的字段）。
logger = logging.getLogger(__name__)

#
# 三条都是**本边界的约定**（`app.py` 的模块 docstring 里已经这样记录过 413 / 400 /
# 而我们这个边界的约定是"错误体必带码"。所以这里是**照旧**，不是新发明。
#
# ⚠️ 它们**不走** `http_errors.error_response`：那个函数收的是**异常**，而这三格
# 根本没有异常可给（传输层读太大 / `json.loads` 之外 / DTO 形状不符是这一层**判出来**的）。
# 兄弟包那份共享模块覆盖的是"异常 → 体"，不覆盖"判定 → 体"。
#
# ⚠️ `INVALID_REQUEST` 这个码**不是** `CANVAS_INVALID_SAVE_REJECTED` 的近义替换：
# 后者是**第一道闸**（保存路径）的合约，渲染端拿它触发"保存被拒 → 走恢复流程"。
# 一次请求形状错误借用它，会把客户端引到完全错误的恢复路径上去。
# （`app.py` 的 `_invalid_node_ids_response` 里有这条 Why 的完整版。）
PAYLOAD_TOO_LARGE_CODE = "PAYLOAD_TOO_LARGE"
INVALID_JSON_CODE = "INVALID_JSON"
INVALID_REQUEST_CODE = "INVALID_REQUEST"

# ── 同节点重入（生成口）的稳定码与用户面文案 ─────────────────────
#
# 现场：同一个节点 186ms 内收到两个 `POST /api/generate/image`，第二发撞执行器重入闸
# （`Node … is already executing …`）——用户看到的是英文内部话。
#
# 产品语义（e1 定案）：同节点并发**明确拒绝**（不做排队——排队要新定义
# 同节点队列顺序、两条 201 的排序与产物归属，是另一个尺寸的改动）。拒绝可以，
# 但必须：① 稳定码，调用方按码决策而不是从文字里猜；② 中文可读原因；
# ③ 结构化 `retryable`（语义上是"等一会儿可以重试"）；④ 在**建卡之前**拒绝，
# 不对正在跑的那张卡产生任何写入。
#
# 码名对齐本仓上层表的命名习惯（`INVALID_REQUEST` / `WORKFLOW_UNUSABLE` 一族）。
NODE_EXECUTING_CODE = "NODE_EXECUTING"
NODE_EXECUTING_REASON = "node-executing"
NODE_EXECUTING_MESSAGE = (
    "这张卡正在生成中，不能同时生成两次——等当前这次结束后再试。"
)

# 约束：`placeholderId` 须是**非空字符串**。
#
# 两条约束各管一种输入，**一条都不能少**：「是字符串」管"不是字符串"
# （数字 / 对象 / 数组 / 键整个缺席），「非空」管"是空串"。
# → **400**，不是 404——客户端该改的是入参。
#
#
# ——这是既定边界取舍（与 `app.py` 的 `NODE_IDS_REQUIRED_MESSAGE` 同源）。
PLACEHOLDER_ID_REQUIRED_MESSAGE = "placeholderId must be a non-empty string"

# ── 未知字段那道闸：**判据已经收进 `server/dto_whitelist.py`** ────────────
#
# 【欠账清理 ① · 删掉的四个本地件，留痕在这里】
#
#     UNKNOWN_PROPERTY_MESSAGE_TEMPLATE = "property {name} should not exist"
#     def _unknown_property(payload, allowed): ...   # 十行，与 small_routes /
#     ADD_PLACEHOLDER_FIELDS / FAIL_PLACEHOLDER_FIELDS /
#     CLEANUP_PLACEHOLDER_FIELDS / EXECUTE_GROUP_FIELDS
#
# 四个 DTO 类的白名单**已逐条记录**进 `server/dto_whitelist.py` 的 `DTO_ALLOWED_FIELDS`
# 本身：三处各自维护一份"什么算未知字段、哪些键名永远逃得掉"，**改一处不提醒
# 另两处**——留一份本地拷贝就是留着会漂的那一份。
#
# ⚠️ 删的是**判据**，不是**次序证据**：下面四张装饰器表留着。`_extract_*` 那一族的
# 装饰器注册调用从开启数组到 `], … void 0);` 收尾那一段，下面按这个口径写）。

# 次序就是装饰器次序**：
#
# | 键 | 装饰器 | 块 |
# |---|---|---|
#
# （单条字符串那条约定），所以次序决定了发出去的是哪一句。

# 次序同上：
#
# | 键 | 装饰器 | 块 |
# |---|---|---|
#
# ⚠️ `retryPayload` 因此**收任何值**（`5` / `"x"` / `[]` 都放行）——`@IsOptional()`
# 只跳过 `null` / `undefined`，而它没有第二个校验器可跑。别"顺手"给它加形状判：

# 两条路由的白名单；这一点已经原样搬进 `dto_whitelist`（那边也是两份条目，不合并）。

# `CleanupPlaceholderDto.placeholderId` 同形（`@IsString() @IsNotEmpty()`）。

GROUP_ID_REQUIRED_MESSAGE = "groupId must be a non-empty string"

# `@Headers(SESSION_ID_HEADER)` 读它。
SESSION_ID_HEADER_NAME = "x-session-id"

# 三个必填字段的消息各写一条（不是合成一句）：**客户端该改的入参不一样**。
SOURCE_NODE_ID_REQUIRED_MESSAGE = "sourceNodeId must be a non-empty string"
PROMPT_REQUIRED_MESSAGE = "prompt must be a non-empty string"
MODEL_REQUIRED_MESSAGE = "model must be a non-empty string"
MEDIA_TYPE_MESSAGE = "mediaType must be a string"
ASPECT_RATIO_MESSAGE = "aspectRatio must be a string"
ERROR_MESSAGE_REQUIRED_MESSAGE = "errorMessage 必须是非空字符串"
ERROR_REASON_MESSAGE = "errorReason 必须是字符串"

# `POST api/canvas/generation-task`（**本仓自造**的口）的三条消息。
#
# 它们是本边界的自有约定，形状与上面那几条一致（
# "字段名 + must be …"，客户端一眼看得出改哪个入参）。
#
# `ASPECT_RATIO_MESSAGE` **复用**上面那一条（不另写）：两条路由上它判的是同一件事
# （"给了个非字符串"），各写一份就是两处会各自漂的文案（工程规范第 4 条）。
NODE_TYPE_MESSAGE = "nodeType must be one of image, video, audio, text"
MODEL_ID_REQUIRED_MESSAGE = "modelId must be a non-empty string"
POSITION_MESSAGE = "position must be an object with finite x and y"
# 判据照上一段的约定写。`BACKEND_REQUIRED_MESSAGE` 多一条"非空"是从读侧反推的：
# 空串在 `src/canvas/group_execution.py` 的 `CanvasGroupExecutor.dispatch_node` 是 JS 假值 ⇒ 静默落到下一级。
BACKEND_REQUIRED_MESSAGE = "backend must be a non-empty string"
PROMPT_STRING_MESSAGE = "prompt must be a string"


# ——否则"未知字段 + 坏字段"两个都错时，发出去的会是后面那一句
# （真跑：`{"nodeIds":[],"foo":1}` 两个错误都在数组里，第一条是 `foo`）。
# 四条路由的调用点形状一致：`unknown = check_dto_gate(<那条路由的键>, payload)`。


def _service(request: Request) -> Canvas:
    """取这个 app 上那**唯一**一个画布服务。

    本仓库的对应物就是 `app.state.canvas_service`——`create_app` 建它一次并挂在 app 上，
    理由写在那里（"它同时是内存缓存、写入序号记忆（fence）与单写者锁的载体"）。
    """
    return request.app.state.canvas_service


def _payload_too_large() -> JSONResponse:
    """_payload_too_large."""
    return JSONResponse(status_code=413, content={"code": PAYLOAD_TOO_LARGE_CODE})


def _invalid_json(detail: str) -> JSONResponse:
    """400：body 解析不出来。

    Why 兜 `(ValueError, RecursionError)` 而不是只兜 `json.JSONDecodeError`：
    后者 ⊂ `ValueError`，但**超长整数字面量**（CPython 的 `int_max_str_digits`，默认
    4300 位）抛的是裸 `ValueError`，而深嵌套抛的是 `RecursionError`——**它不是
    ValueError**。这两种输入都到不了任何一道闸（`json.loads` 在闸之前就抛了），
    漏掉就是一次 500，而它本该是一次干净的 400。
    （`server/app.py` 里两种写法都在；`(ValueError, RecursionError)` 那份是更正过的，
    见 `app.py` 里那段 Why。这里跟更正过的那一份。）
    """
    return JSONResponse(
        status_code=400, content={"code": INVALID_JSON_CODE, "message": detail}
    )


def _invalid_request(message: str) -> JSONResponse:
    """400：形状不对（DTO 那几条约束没过）。"""
    return JSONResponse(
        status_code=400, content={"code": INVALID_REQUEST_CODE, "message": message}
    )


def _node_executing_response(node_id: str, execution_id: str | None) -> JSONResponse:
    """400：同一节点正在执行（错误体契约见 `NODE_EXECUTING_CODE` 那段注释）。

    英文文案（`Node … is already executing …`）**只留在服务端日志/执行器的异常里**：
    用户面给中文，调用方按 `code` 决策。`executionId` 放回体是给排障对日志用的，
    前端不把它上屏（内部编号不进卡面）。
    """
    return JSONResponse(
        status_code=400,
        content={
            "code": NODE_EXECUTING_CODE,
            "message": NODE_EXECUTING_MESSAGE,
            "reason": NODE_EXECUTING_REASON,
            "retryable": True,
            "nodeId": node_id,
            "executionId": execution_id,
        },
    )


async def _read_body_within_limit(request: Request) -> bytes | None:
    """读完整 body；超过上限返回 `None`（调用方回 413）。

    Why 逐块累计而不是 `await request.body()`：`content-length` 头**可以没有**（分块
    传输）。只按头判断的实现对分块请求完全不设防——body 会被整个读进内存，而那正是

    """
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_REQUEST_BODY_BYTES:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


async def _parse_json_body(request: Request) -> tuple[Any, JSONResponse | None]:
    """读 body 并解析成 JSON；失败时回 `(None, 该回的响应)`。


    Why 抽出来两条路由共用：它们的读取层**完全相同**（同一条 JSON 解析层、同一个
    DTO 家族、同一个 `ValidationPipe`）。各写一份迟早漂成两种形态。
    """
    raw = await _read_body_within_limit(request)
    if raw is None:
        return None, _payload_too_large()
    if not raw:
        return {}, None
    try:
        return json.loads(raw), None
    except (ValueError, RecursionError) as error:
        return None, _invalid_json(str(error))


def _extract_placeholder_id(payload: Any) -> tuple[str | None, JSONResponse | None]:
    """`CleanupPlaceholderDto` 的**唯一**字段；不合契约回 `(None, 400 响应)`。

    全靠 DTO 交给全局 `ValidationPipe`——所以判据照 DTO 逐条抄（见
    `PLACEHOLDER_ID_REQUIRED_MESSAGE` 上面那段）。

    ⚠️ `null` 与缺键落在**同一格**：`@IsString()` 对 `null` 与 `undefined` 都判不合格
    （不像 `@IsOptional()` 会把两者一起跳过）——所以 `{"placeholderId": null}` 是 400。
    `payload.get(...)` 对两者都回 `None`，同形。
    """
    if not isinstance(payload, dict):
        # body 不是一个对象（`[]` / `"x"` / `42`）：DTO 校验拿到的是个非对象，
        # 三个约束全落空 → 400。报的仍是那条**唯一的**必填字段。
        return None, _invalid_request(PLACEHOLDER_ID_REQUIRED_MESSAGE)
    placeholder_id = payload.get("placeholderId")
    if not isinstance(placeholder_id, str) or placeholder_id == "":
        return None, _invalid_request(PLACEHOLDER_ID_REQUIRED_MESSAGE)
    return placeholder_id, None


def _extract_add_placeholder_request(
    payload: Any,
) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    """`AddPlaceholderDto` 的五条约束；不合契约回 `(None, 400 响应)`。

    按**装饰器次序**一条条判（见 `AddPlaceholderDto` 上面那张表），
    失败当场回——本边界只发第一条消息。

    ⚠️ 三个必填字段判的是 `@IsString() @IsNotEmpty()`，两条约束合起来是
    "非空字符串"：`@IsString()` 管"不是字符串"（数字 / 对象 / 数组 / 键整个缺席 /
    `null`），`@IsNotEmpty()` 管"是空串"。

    ⚠️ 两个可选字段判的是 `@IsOptional() @IsString()`：`null` 与缺席**放行**，
    `""` 也放行（`@IsString()` 对空串为真）。只有"给了个非字符串"才 400。

    ⚠️ 提取出来的 `mediaType` / `aspectRatio` 保留 `None`（= 键不在）与 `""` 的区别：
    ——**JS 真值**，空串**不传下去**。所以这里回 `None`，由调用方决定要不要带。
    """
    if not isinstance(payload, Mapping):
        return None, _invalid_request(SOURCE_NODE_ID_REQUIRED_MESSAGE)
    source_node_id = payload.get("sourceNodeId")
    if not isinstance(source_node_id, str) or source_node_id == "":
        return None, _invalid_request(SOURCE_NODE_ID_REQUIRED_MESSAGE)
    prompt = payload.get("prompt")
    if not isinstance(prompt, str) or prompt == "":
        return None, _invalid_request(PROMPT_REQUIRED_MESSAGE)
    model = payload.get("model")
    if not isinstance(model, str) or model == "":
        return None, _invalid_request(MODEL_REQUIRED_MESSAGE)
    media_type = payload.get("mediaType")
    if media_type is not None and not isinstance(media_type, str):
        return None, _invalid_request(MEDIA_TYPE_MESSAGE)
    aspect_ratio = payload.get("aspectRatio")
    if aspect_ratio is not None and not isinstance(aspect_ratio, str):
        return None, _invalid_request(ASPECT_RATIO_MESSAGE)
    return {
        "sourceNodeId": source_node_id,
        "prompt": prompt,
        "model": model,
        "mediaType": media_type,
        "aspectRatio": aspect_ratio,
    }, None


def _group_executor(request: Request) -> CanvasGroupExecutor:
    """这个 app 上那**唯一**一个群组执行器：`app.state.canvas_group_executor`。

    正常路径：`create_app` 建 app 时就挂上**带真引擎**的那个（`src/server/app.py` 的 `create_app`，
    接的线），本函数只把它读出来（重入闸靠这份跨请求记忆）。
    ⚠️ 下面那格懒建只在**没人挂**时才走（之前它才是本仓正常路径）：
    它建的执行器只带 `canvas_service`、引擎注入点全空 ⇒ 后台 dispatch 以
    """
    executor = getattr(request.app.state, "canvas_group_executor", None)
    if executor is None:
        executor = CanvasGroupExecutor(canvas_service=_service(request))
        request.app.state.canvas_group_executor = executor
    return executor


def _extract_group_id(payload: Any) -> tuple[str | None, JSONResponse | None]:
    """`ExecuteGroupDto` 的**唯一**字段；不合契约回 `(None, 400 响应)`。

    `@IsString() @IsNotEmpty()` 两条合起来是"非空字符串"。
    """
    if not isinstance(payload, dict):
        # body 不是一个对象：DTO 校验拿到的是个非对象，两个约束全落空 → 400。
        return None, _invalid_request(GROUP_ID_REQUIRED_MESSAGE)
    group_id = payload.get("groupId")
    if not isinstance(group_id, str) or group_id == "":
        return None, _invalid_request(GROUP_ID_REQUIRED_MESSAGE)
    return group_id, None


def _extract_fail_placeholder_request(
    payload: Any,
) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    """`FailPlaceholderDto` 的四条约束；不合契约回 `(None, 400 响应)`。

    次序与理由同 `_extract_add_placeholder_request`。`placeholderId` 那一条与

    ⚠️ `retryPayload` **没有任何约束**（只有 `@IsOptional()`），所以这里不判它：
    """
    if not isinstance(payload, Mapping):
        return None, _invalid_request(PLACEHOLDER_ID_REQUIRED_MESSAGE)
    placeholder_id = payload.get("placeholderId")
    if not isinstance(placeholder_id, str) or placeholder_id == "":
        return None, _invalid_request(PLACEHOLDER_ID_REQUIRED_MESSAGE)
    error_message = payload.get("errorMessage")
    if not isinstance(error_message, str) or error_message == "":
        return None, _invalid_request(ERROR_MESSAGE_REQUIRED_MESSAGE)
    error_reason = payload.get("errorReason")
    if error_reason is not None and not isinstance(error_reason, str):
        return None, _invalid_request(ERROR_REASON_MESSAGE)
    return {
        "placeholderId": placeholder_id,
        "errorMessage": error_message,
        "errorReason": error_reason,
        "retryPayload": payload.get("retryPayload"),
    }, None


@router.post("/api/canvas/generation/reconcile", status_code=status.HTTP_201_CREATED)
async def reconcile_generation_route(request: Request) -> Any:
    """    控制器只有一行转发；服务方法见 `canvas.generation_lifecycle.reconcile_in_flight_generation_nodes`
    的 docstring（`loaded:true` 时真回收无主占位卡并返回实际 `terminalized` / `updatedNodeIds`）。

    （该处理器除请求对象外没有其他参数，控制器只做转发。）
    """
    try:
        return await reconcile_in_flight_generation_nodes(_service(request))
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="generation/reconcile")


@router.post(
    "/api/canvas/placeholder/cleanup",
    status_code=status.HTTP_204_NO_CONTENT,
    # Why 显式关掉响应模型：这条路由的**成功**分支没有 body，而处理函数的返回注解是
    # `Any`（失败分支要回 `JSONResponse`）。FastAPI 会把 `Any` 当成响应模型去建 field，
    # 于是命中它自己的那条断言 `Status code 204 must not have a response body`
    # （`fastapi/routing.py` 的 `_populate_api_route_state`）——**导入期就炸**，
    # 连路由都注册不上。`response_model=None` 是标准写法：只关推断，不改行为。
    response_model=None,
)
async def cleanup_placeholder_route(request: Request) -> Any:
    """    ——不是默认值。**成功时没有响应体**：控制器 `await` 完就结束，服务方法也没有返回值
    （`async cleanupPlaceholder(placeholderId) { return this.canvasLock.runExclusive(...) }`

    所以本函数回 `None`，**不是** `{}`——见模块头"204 的两条没有响应体"。

    幂等性归服务层：`removePlaceholder` 在"节点不在 / 不是占位符"那一格回空清单，
    `cleanup_placeholder` 见到空清单就早退（不落盘）→ 仍然 204。
    所以"清理一个不存在的 id"与"清理成功"在这一层**不可分**——这不是漏了，

    ## 第二道闸的异常今天**不可达**，但不会永远不可达

    `replace_canvas` 会跑两道闸，理论上能抛 `CanvasInvalidSaveRejectedError`（结构）/
    `CanvasDestructiveSaveRejectedError`（删除举证）/ `CanvasWriterFenceRequiredError`。
    这一刻它们都到不了：

    - **结构闸**：入站的画布就是 `get_canvas()` 刚读出来的那一份、只做了一次
      "按 id 摘节点"的删减，不可能凭空长出坏形状；
    - **删除举证闸**：这是 `source="internal"` 写的，而且意图里
      `reason="placeholder-cleanup"` 在 `HIGH_BLAST_SYSTEM_REASON_ALLOWLIST` 里
      **且** `allowHighBlast=True`、`removedNodeIds` 逐条列了——`shrink_guard` 那一支
      放行；
    - **写者栅栏**：`replace_canvas` 不带 `revision` → 按"没有序号"放行。

    但这三条**都是"当前形状下的推理"，不是"合约"**：一旦 `get_canvas()` 与
    对不上。所以这里**兜住并交给共享的错误映射**，而不是假设不会抛——静默吞掉会变成
    一次"204 了但其实没删掉"。

    ⚠️ `writer="internal_writer"` 是**必须**的：本仓库的历史落盘走
    `message` 是 *"画布变更被拦截：删除证明不完整。"
    传错就拿错句子，客户端分不出"这次清理被拒"与"全量保存被拒"。
    """
    payload, failure = await _parse_json_body(request)
    if failure is not None:
        return failure
    # 这一格起初漏了（只判了 `placeholderId` 那两条约束），于是
    unknown = check_dto_gate(DTO_ROUTE_PLACEHOLDER_CLEANUP, payload)
    if unknown is not None:
        return _invalid_request(unknown)
    placeholder_id, failure = _extract_placeholder_id(payload)
    if failure is not None:
        return failure

    try:
        await cleanup_placeholder(_service(request), placeholder_id)
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(
            error, writer="internal_writer", context="placeholder/cleanup"
        )
    # 204：**返回 None**，不是 `{}`。见模块头。
    return None


# ── POST api/canvas/placeholder（201）───────────────────────────────


@router.post(
    "/api/canvas/placeholder",
    status_code=status.HTTP_201_CREATED,
    # 出网体是 `{placeholderId}`——**不是** `{"placeholderId": None}` 那一格。
    # 而是抛一个 400；`{placeholderId: null}` 是**别的**调用点（in-process）的约定。
)
async def add_placeholder_route(request: Request) -> Any:
    """    ## 路由层**一行判据都没有**，全是 DTO

    路由只把五个字段转交给服务：`sourceNodeId` / `prompt` / `model`，以及
    给了才带的 `mediaType` / `aspectRatio`；响应体是 `{placeholderId}`。

    ⚠️ **只传五个字段**。服务方法的入参有十九个键，另外十四个是 in-process 调用点
    才给的——所以经这条路由，`reference*AssetIds` 恒为 `[]`、`backend` / `status` /
    `model_id` / `params` / `source_tool` / `popoverDraft` 恒为 `undefined`。

    ⚠️ 那两个可选字段按 **JS 真值**判：`mediaType: ""` 与
    `aspectRatio: ""` **不传下去**（于是节点上不会多一个空串键）。DTO 允许空串，
    所以这一步不能省——它是"允许"与"生效"之间的那道缝。

    ## 400 是**结构化**的五个键

    来源节点不在画布上（且当资产 id 也物化不出来）时：
    `{code: "PLACEHOLDER_SOURCE_NOT_FOUND", message, sourceNodeId, referenceAssetIds,
    ——`candidateNodeIds` 是"你手那份快照里我认出了谁"这句诊断的落点。
    """
    payload, failure = await _parse_json_body(request)
    if failure is not None:
        return failure
    unknown = check_dto_gate(DTO_ROUTE_PLACEHOLDER, payload)
    if unknown is not None:
        return _invalid_request(unknown)
    body, failure = _extract_add_placeholder_request(payload)
    if failure is not None:
        return failure
    if body is None:
        # 两个出口互斥：有 failure 就没 body、有 body 就没 failure。这一格**不可达**
        # ——留着是为了让两个出口在类型上闭合，而不是靠一句 `assert`
        # （`assert` 在 `-O` 下会被剥掉，那时这里会变成一个 AttributeError）。
        return _invalid_request(SOURCE_NODE_ID_REQUIRED_MESSAGE)

    try:
        placeholder_id = await add_placeholder(
            _service(request),
            source_node_id=body["sourceNodeId"],
            prompt=body["prompt"],
            model=body["model"],
            # 见 docstring：`""` 不传下去（JS 真值）。
            media_type=body["mediaType"] if is_truthy(body["mediaType"]) else None,
            aspect_ratio=(
                body["aspectRatio"] if is_truthy(body["aspectRatio"]) else None
            ),
        )
    except PlaceholderSourceNotFoundError as error:
        return JSONResponse(status_code=400, content=error.body())
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        # 对应本仓库 `replace_canvas(source="internal")`）——与 `group` / `ungroup` /
        # `placeholder/cleanup` 同一条判据，所以 `writer` 要传 `"internal_writer"`。
        return error_response(error, writer="internal_writer", context="placeholder")
    return {"placeholderId": placeholder_id}


# ── POST api/canvas/placeholder/fail（204）──────────────────────────


@router.post(
    "/api/canvas/placeholder/fail",
    status_code=status.HTTP_204_NO_CONTENT,
    # 与 `placeholder/cleanup` 同一个理由：成功分支没有 body，而处理函数的返回注解是
    # `Any`（失败分支要回 `JSONResponse`），FastAPI 会把 `Any` 当响应模型去建 field、
    # 撞上它自己那条 `Status code 204 must not have a response body` 断言——**导入期
    # 就炸**。`response_model=None` 只关推断，不改行为。
    response_model=None,
)
async def fail_placeholder_route(request: Request) -> Any:
    """    ——不是默认值。**成功时没有响应体**：控制器 `await` 完就结束，服务方法也没有

    > *"Flip a placeholder created by {@link addPlaceholder} into the error state.
    > Idempotent (no-op on missing id). Returns 204 — body carries no information the
    > client needs."*

    所以本函数回 `None`，**不是** `{}`。

    ## 幂等归服务层：两种"什么都没做"

    | 情况 | 出口 |
    |---|---|
    | id 找不到 | `getPlaceholderFailureSkipReason` 回 `undefined`（**不算跳过**），落到 `updatePlaceholderData` 的空清单早退 |
    | 节点不在途且不是占位符 | 跳过理由是 `already_upgraded` |
    | 认领记录里没这个 id | 不挪卡（但节点照样翻错态） |

    三条都回 **204**，且**权威文件一个字节都不动**（服务层在两个早退点都没落盘）。

    ## 路由层写死了两件事（别「顺手」扩）

    这一跳只递三样东西：`placeholderId`、`errorMessage`，以及**只在
    `errorReason` / `retryPayload` 的 JS 真值为真时**才带的 options
    （两个键：`errorReason` / `retryPayload`）；第三格 trace 恒不传。

    1. **`trace` 恒不传** → `cloudTraceId` / `cloudTaskId` 永远不写；
    2. `options` 只有两个键 → **状态恒为 `"error"`**（`recoverable` / `uncertain` /
       `billing` / `providerTaskId` / `generationAttemptId` 全走不到）。

    ⚠️ 那个 `||` 是 **JS 真值**：`errorReason: ""` 且 `retryPayload: {}` 时
    **仍然**给 options（`{}` 在 JS 里是真值）。`is_truthy` 就是这个判据。

    ## `retryPayload` 没有形状约束

    `FailPlaceholderDto.retryPayload` 只挂着 `@IsOptional()`——`5` / `"x"` / `[]`
    """
    payload, failure = await _parse_json_body(request)
    if failure is not None:
        return failure
    unknown = check_dto_gate(DTO_ROUTE_PLACEHOLDER_FAIL, payload)
    if unknown is not None:
        return _invalid_request(unknown)
    body, failure = _extract_fail_placeholder_request(payload)
    if failure is not None:
        return failure
    if body is None:
        # 同 `add_placeholder_route`：不可达，留着让两个出口在类型上闭合。
        return _invalid_request(PLACEHOLDER_ID_REQUIRED_MESSAGE)

    error_reason = body["errorReason"]
    retry_payload = body["retryPayload"]
    options = (
        {"errorReason": error_reason, "retryPayload": retry_payload}
        if is_truthy(error_reason) or is_truthy(retry_payload)
        else None
    )

    try:
        await fail_placeholder(
            _service(request),
            body["placeholderId"],
            body["errorMessage"],
            trace=None,
            options=options,
            # ⚠️ **这一行是必须的，不是装饰**：`fail_placeholder` 在没有显式
            # `errorReason` 时会拿名册池把这次失败翻译成一次可重试
            # （`buildImplicitConcurrencyRetryOptions`），而池是**按 kind 选**的
            # （`modelPoolForRetryKind`）——kind 要从占位卡的 `data.mediaType` 读，
            # **只有服务层拿得到**，路由这一层判断不出该传哪一张表。
            #
            # `modelPoolForRetryKind`）；显式写出来是为了让"名册是从这儿进来的"
            # 在调用点看得见——不写的话它走默认值，行为一样，**但看不出接线在哪**。
            # 名册缺席的那一版这里什么都没传，于是隐式重试载荷**一个键都产不出**。
            model_registries=MODEL_REGISTRIES,
        )
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(
            error, writer="internal_writer", context="placeholder/fail"
        )
    # 204：**返回 None**，不是 `{}`。见 docstring。
    return None


# ── POST api/canvas/execute-group（200）──────────────────────────────


@router.post(
    "/api/canvas/execute-group",
    # ⚠️ 这一组用的是**另一个别名** `import_common211`，泛搜 `import_common56`
    # 会整条漏掉（边界说明点名警告过的那件事）。
    status_code=status.HTTP_200_OK,
)
async def execute_group_route(request: Request) -> Any:
    """群组重跑：立刻回 plan + executionId，真正的活在后台跑完用
    `task:completed` 通知（`task_id = group-exec-<id>`）。

    路由层只做转交：把请求体里的 `groupId` 与 `sessionId` 交给群组执行器，
    立刻回它的 plan / executionId。

    服务层（`canvas.group_execution.CanvasGroupExecutor.execute`）的四处 400 闸
    与两种 payload（noop / started）见那个模块的 docstring。


    > *"Returns 200 OK on both success and noop paths; only validation
    > failures and missing groups return 4xx"*

    ## 执行器的归属：`app.state.canvas_group_executor`（建 app 时就挂上）

    `create_app` 建 app 时就挂上**带真引擎**的那个（`src/server/app.py` 的 `create_app` 接的
    线），本路由只读出来复用（重入闸靠这份记忆）。⚠️ 函数里那格懒建只在**没人挂**
    时才走（之前是正常路径）：只带 `canvas_service`、引擎注入点全空。
    """
    payload, failure = await _parse_json_body(request)
    if failure is not None:
        return failure
    unknown = check_dto_gate(DTO_ROUTE_EXECUTE_GROUP, payload)
    if unknown is not None:
        return _invalid_request(unknown)
    group_id, failure = _extract_group_id(payload)
    if failure is not None:
        return failure
    try:
        executor = _group_executor(request)
        session_id = request.headers.get(SESSION_ID_HEADER_NAME)
        return await executor.execute(group_id, session_id)
    except GroupExecutionBadRequest as error:
        return _invalid_request(str(error))
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="execute-group")


# ── GET api/canvas/execute-group/{executionId}/status（200；**本仓自定**）──
#
# 取舍（接缝网定案）：
#
#   **撤法＝删本路由并把 `GroupNode` 的轮询回退到画布变化**。
# - 语义只到**执行终态**：`completed` ＝生成收口成功（`run_layers` 的
#   `outcome.ok`；引擎 `finish_workflow` 等 ComfyUI `/history` 完成），**不是产物
#   落画布**——产物上屏仍以画布更新为准。
# - **只读**：不推进执行、不记录重入、不重发 `execute-group`。
# - 内存态有界（执行器侧 TTL ＋ 容量）；查不到 ⇒ 404 ＋ `{code,message,retryable}`
#   ——**绝不许把查不到当 done**（unknown 不是 succeeded）。
# - executionId 由服务端生成、只能作**单段路径参数**（带 `/` 的 id 匹配不到本路由）；
#   本路由只把它当字典键，**不落盘**（无路径穿越面）；不做列表口（不可枚举）。

# 只收服务端自己会生成的字符集（base36 时间戳 + `-` + 计数器，以及测试/历史 id 的
# `_`/字母数字）。**不认点段与分隔符**——宽一格就多一条没必要的回显面。
EXECUTION_ID_PATTERN: Final = re.compile(r"[A-Za-z0-9_-]{1,128}")

EXECUTION_NOT_FOUND_CODE: Final = "EXECUTION_NOT_FOUND"
EXECUTION_NOT_FOUND_MESSAGE: Final = (
    "group execution status is unknown (execution not found or expired)"
)
GROUP_EXECUTOR_NOT_WIRED_CODE: Final = "GROUP_EXECUTOR_NOT_WIRED"


def _execution_not_found_response() -> JSONResponse:
    """查不到/非法 id 的**同一把** 404。不区分两者：区分只会变成 id 猜解的回声。"""
    return JSONResponse(
        status_code=status.HTTP_404_NOT_FOUND,
        content={
            "code": EXECUTION_NOT_FOUND_CODE,
            "message": EXECUTION_NOT_FOUND_MESSAGE,
            "retryable": False,
        },
    )


@router.get("/api/canvas/execute-group/{execution_id}/status")
async def group_execution_status_route(request: Request, execution_id: str) -> Any:
    """按 executionId 查组跑状态（只读）。200 恰五键：`{status, completed, failed, pending, error_message}`。
    `status ∈ {running, succeeded, failed}`。`error_message`：成功/在途恒 `null`；失败/崩溃是当次
    `task:completed` 的**同一句错误信息**（没有就 `null`，不编）。404 是"从来没记录 / 过期 / 重启丢了"，
    **不是失败**也不是完成——UI 必须显示"状态未知，请查画布"。
    """
    if EXECUTION_ID_PATTERN.fullmatch(execution_id) is None:
        return _execution_not_found_response()
    # Why 不用 `_group_executor`：那个助手在没人挂时会**懒建**一个执行器。GET 是
    # 只读口，不该为了回答"查不到"而新建一份执行记忆（那会与挂上的真件分家）。
    executor = getattr(request.app.state, "canvas_group_executor", None)
    if executor is None or not hasattr(executor, "execution_status"):
        # 缺接线是服务端那一半的问题：503 + retryable，让客户端**有限重试**而不是
        # 把它误判成"这次执行不存在"（那会把在途说成未知/完成）。
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "code": GROUP_EXECUTOR_NOT_WIRED_CODE,
                "message": "this app has no canvas group executor wired",
                "retryable": True,
            },
        )
    snapshot = executor.execution_status(execution_id)
    if snapshot is None:
        return _execution_not_found_response()
    return JSONResponse(status_code=status.HTTP_200_OK, content=snapshot)


# ── POST api/canvas/generation-task（201）────────────────────────────


def _extract_generation_task_request(
    payload: Any,
) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    """起点那张卡的六个键；不合契约回 `(None, 400 响应)`。

    `dto_whitelist.LOCAL_ROUTE_ALLOWED_FIELDS`）。判据按"最能指认出错的入参"排：

    | 键 | 判据 | 不过时说的话 |
    |---|---|---|
    | `nodeType` | 必填，四种之一 | `NODE_TYPE_MESSAGE` |
    | `modelId` | 必填，**非空字符串**（判据与构造器共用） | `MODEL_ID_REQUIRED_MESSAGE` |
    | `position` | 可选；给了就必须是两个有限数 | `POSITION_MESSAGE` |
    | `aspectRatio` | 可选；给了就必须是字符串 | `ASPECT_RATIO_MESSAGE`（与 placeholder 那条共用） |
    | `backend` | 可选；给了就必须是**非空**字符串 | `BACKEND_REQUIRED_MESSAGE` |
    | `prompt` | 可选；给了就必须是字符串 | `PROMPT_STRING_MESSAGE` |

    `backend` / `prompt` 是**验收路径批新放行的两格**：
    backend 三级定夺的第一级与提示词那一格都长在**节点数据**上
    （`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.dispatch_node`），所以卡得能把它们带走。
    两格都**可选**——菜单那条路今天只发 `nodeType` / `modelId`，不许打红。

    Why `modelId` 的非空判**不在这里另写一份**：那是"这张卡能不能被拾起来"的
    同一格判据（构造器的 `_require_model_id` 用的是同一个谓词）。两处各写一份，
    将来会有一边收空串、另一边不收——而收了的那一边造出的卡**永远拾不起来**，
    报错的地方在几条街之外。

    ⚠️ `position` 用 `is_finite_canvas_position`（写侧那条判据），不是本文件自造的
    "是不是两个数"：`{"x":1,"y":"2"}` / `{"x":true,…}` / 缺 `y` 在写侧
    `canonicalize` 里会被**静默丢掉**（卡落在原点，且一句日志都没有）。
    在门口拒掉，客户端才知道自己写错了。

    """
    if not isinstance(payload, Mapping):
        # body 不是一个对象（`[]` / `"x"` / `42`）：约束全落空 → 400，报第一个必填字段。
        return None, _invalid_request(NODE_TYPE_MESSAGE)
    node_type = payload.get("nodeType")
    if not is_generation_task_node_type(node_type):
        return None, _invalid_request(NODE_TYPE_MESSAGE)
    model_id = payload.get("modelId")
    if not is_generation_task_model_id(model_id):
        return None, _invalid_request(MODEL_ID_REQUIRED_MESSAGE)
    position = payload.get("position")
    # 是 `props.position ?? { x: 100, y: 100 }`——`??` **只挡 null/undefined**。
    if position is not None and not is_finite_canvas_position(position):
        return None, _invalid_request(POSITION_MESSAGE)
    aspect_ratio = payload.get("aspectRatio")
    if aspect_ratio is not None and not isinstance(aspect_ratio, str):
        return None, _invalid_request(ASPECT_RATIO_MESSAGE)
    # `backend` / `prompt`（验收路径批）：两格都**可选**，判据与构造器共用
    # （`is_generation_task_backend` 与 `_require_optional_prompt` 同一条判据）——
    # 路由放行、构造器拒，就会变成"400 说什么都行"那种两边各自看起来都对。
    backend = payload.get("backend")
    if backend is not None and not is_generation_task_backend(backend):
        return None, _invalid_request(BACKEND_REQUIRED_MESSAGE)
    prompt = payload.get("prompt")
    if prompt is not None and not isinstance(prompt, str):
        return None, _invalid_request(PROMPT_STRING_MESSAGE)
    return {
        "nodeType": node_type,
        "modelId": model_id,
        "position": position,
        "aspectRatio": aspect_ratio,
        "backend": backend,
        "prompt": prompt,
    }, None


@router.post(
    "/api/canvas/generation-task",
    # 取 201——POST 默认 201，与 `POST /api/canvas` 同款。
    status_code=status.HTTP_201_CREATED,
)
async def create_generation_task_route(request: Request) -> Any:
    """在画布上**开一个生成任务**：造一张空卡，回 `{"nodeId"}`。


    改本地画布 → `persist:flush`）。本仓没有"本地画布"那一层，所以这条口是**新接的**
    接口按本文件既定约定（未知字段闸 → 形状闸 → `error_response`）。

    ## 为什么"起点"要单独有条路由

    画布空空的时候点「跑这一组」什么也不会发生：`isReexecutableGenerationNode`
    那条链（`canvas.group_execution`）要的**每一样**都得由一个节点提供，而
    **没有任何一条口能造出那个节点** ⇒ 补它。

    ## ★ 这张卡的两个硬要求（都在服务层验，本层不重复）

    1. **构造器不写 `assetId` 键**（新卡没有资产行；`validate.py` 的语义是
       "缺键放行；键在就必须是非空 `str`"）。这**不再**是
       为了绕开裁剪表——`model_id` / `prompt` / `params` 已停剪（共享键表
       `canvas/asset_projected_data_keys.json` 的 `prune=false`），带 assetId
       也不会丢；
    2. **写完之后必须在权威文件里找得到**——找不到就是 500（不是 201）。
       定义见 `service.create_generation_task_card` 的 docstring。

    ## 429 之外的三格

    | 情况 | 出口 |
    |---|---|
    | body 不是 JSON / 超 16MB | 400 `INVALID_JSON` / 413 `PAYLOAD_TOO_LARGE`（与兄弟路由同一份实现） |
    | 未知字段 | 400 `INVALID_REQUEST` + `property x should not exist`（**排在形状闸之前**） |
    | 形状不符 | 400 `INVALID_REQUEST` + 那一条消息 |
    | 写完了却找不到那张卡 | 500 `INTERNAL_ERROR`（`GenerationTaskNodeNotCreatedError` 走 `error_response` 的兜底映射） |

    ⚠️ 500 那一格**没有**单独的错误码：`map_error_to_http` 对它给的是兜底的
    `INTERNAL_ERROR`。要一个专属码就得动 `server/app.py` 那张表，而那个文件的
    ——为一个"不该发生"的分支去挪它不划算。这里**记录**这件事，不假装它有码。
    """
    payload, failure = await _parse_json_body(request)
    if failure is not None:
        return failure
    # "未知字段 + 坏字段"两个都错时，发出去的必须是前一句。
    unknown = check_dto_gate(DTO_ROUTE_GENERATION_TASK, payload)
    if unknown is not None:
        return _invalid_request(unknown)
    body, failure = _extract_generation_task_request(payload)
    if failure is not None:
        return failure
    if body is None:
        # 不可达（`_extract_*` 要么给 body 要么给 failure），留着让两个出口在类型上闭合。
        return _invalid_request(NODE_TYPE_MESSAGE)
    try:
        return await _service(request).create_generation_task_card(
            node_type=body["nodeType"],
            model_id=body["modelId"],
            position=body["position"],
            aspect_ratio=body["aspectRatio"],
            backend=body["backend"],
            prompt=body["prompt"],
        )
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="generation-task")


# ── GET api/canvas/workflows（200）───────────────────────────────────


@router.get("/api/canvas/workflows")
def list_workflows_route() -> Any:
    """盘上有哪几条工作流能开 —— `{"workflows": [{"workflowId", "displayName", "mediaType"}]}`。

    ## 它给谁用

    画布上"开一个生成任务"那一步：卡上那个 `model_id` 得**从一堆工作流里挑**，
    而在这条路由之前，没有任何一条口答得上来"盘上有什么"。挑选之后的建卡走
    `POST api/canvas/generation-task`（上面那条）。

    ## 这是**统一注册表的合并视图**（本地行 ＋ 云行）

    | 行 | 来源 | `track` | 新键缺省 |
    |---|---|---|---|
    | 本地 | `WorkflowLibrary.list_workflows()` 目录遍历 | `"local"` | `enabled:true` / `executor:{"kind":"comfyui_workflow"}` / `source:"bundled"` |
    | 云 | `<pluginDataDir>/comfyui/workflow-registry.json`（`RegistryStore`） | `"cloud"` | 文件里写什么是什么 |

    本地行在前（保持库的顺序），云行追加在尾部（保持文件顺序）。新键只追加：
    `track` / `enabled` / `executor` / `source`——键序见 `WorkflowViewRow.to_api_dict`。

    ## 可选的 `paramSchema`（参数视图）

    **只有带 schema 的行**才在行尾多一个 `paramSchema`：`version` 为 `1`，
    `source` 指向来源（本地货单 `manifest:<workflowId>`，云适配器 `cloud:<modelId>`），
    `params` 是「逻辑名 → 固定 21 键」的映射。

    - **无 schema 的行不带这个键**（不造空信封）：前端按 presence 判断走新渲染器
      还是旧白名单；空信封会被误读成"声明了参数，只是没有"。
    - 每个参数**固定 21 键**（不适用给 `null` / `false`）：`label` / `control` /
      `default` / `min` / `max` / `step` / `integer` / `options` / `group` / `order` /
      `advanced` / `unit` / `help` / `required` / `visibleWhen` / `verifiedMax` /
      `unverifiedHint` / `display` / `randomizePerRun` / `mediaKind` / `maxItems`。
    - **绑定键绝不出现**：`node` / `input` / `spots` / `index` 只活在 manifest；
      界面不认节点 id、输入名、ComfyUI 类型。
    - `source` 说明这份视图从哪来（本地 `manifest:<workflowId>`；云适配器
      `cloud:<modelId>`）。云行第一段**没有**参数视图（`paramSchema` 不出现）。
    - 版本规则：`version` 目前只认 `1`；服务端遇到 `param_schema_version` 不是
      `int 1` 的 manifest **加载期 500**（不按旧规则解释新契约）。API 返回非 1 版本时
      前端应降级不崩（C5 前端面）；`version=1` 里的未知 `control` 只读展示。
    - `step` 只作控件粒度，**不是值网格**：执行边界只有 `min`/`max`（enum 是
      `options` 的值集）。
    - `control:"seed"` 的 `default` 是**十进制整数字符串**（如 `"0"`，不是整数 `0`）：
      卡链 `data.params` 只收字符串，大整数也不能由 JS number 承载；前端/提交链
      按字符串原样传。

    ★ **用户注册表文件不在 ⇒ 先读首启 seed**：桌面壳把随包注册表放到
    `<STARDUST_DATA_DIR>/comfyui/workflow-registry.seed.json`，`RegistryStore.read()`
    在用户文件不存在时读它并**原子提拔**到 `<pluginDataDir>/comfyui/workflow-registry.json`
    （写失败按只读种子降级并记 error）。用户文件在 ⇒ 用户优先、种子不碰。
    **用户文件与种子都不在 ⇒ 回落纯遍历**：今天的行为一字不改，只是每行多四个新键。
    注册表**坏**（用户文件或种子）⇒ 500（不静默少几条云行）；
    云行与本地行撞名 ⇒ 读层拒绝云行并记 warning（本地优先，见合并函数）。


    JSON 解析层的挂载就是它），本仓把它落在 `engines/workflow_library` 这一层。
    于是：状态码取 FastAPI 对 GET 的默认值 **200**；键名照本仓的驼峰约定
    （`nodeId` / `tagId` / `groupId` 同一族），外层包一个对象与 `GET /api/assets` 的
    `{assets: […]}` 同款（将来要加"这一份是哪配的"这类字段时不必改形状）。

    ## 每次都新建一个 `WorkflowLibrary` —— Why 这里**可以**

    `Canvas` 那条"只能有一个实例"的规矩（它在 `app.py` 里被反复强调）来自它揣着
    **缓存 / 写入序号 / 单写者锁**这三件跨请求记忆。`WorkflowLibrary` 一样都不揣：它的
    `__init__` 只把根目录解析出来（参数 → env `COMFYUI_WORKFLOW_DIR` →
    env `STARDUST_DATA_DIR` 派生 → 默认），
    其余全是纯函数。所以这里新建一个与引擎那个（`app.py` 的 `_build_group_executor` 里
    同一个构造）**看到的是同一份盘**——只要两处都用同一个解析器，根目录就是同一个。

    ## 边界（边界说明第 2 段-a 签了字的）：**不做搜索 / 分组 / 缩略图 / 排序**

    所以本路由**没有任何查询参数**，清单的顺序由库那侧定死（按 id，为的是可复现，
    不是排序功能——见 `WorkflowLibrary.list_workflows`）。给它一个 `?q=` 也照原样列全部。

    ## 为什么是同步 `def`（C7）

    本路由全程同步 I/O：`WorkflowLibrary.list_workflows()` 逐条读盘并解析 JSON；
    `RegistryStore.read()` 先 `stat`/`read_bytes`，**首读**还会 `replace_durably`
    写盘（临时文件 → fsync → rename）。写成 `async def` 会把它们跑在事件循环线程上，
    卡住同进程的其它请求。FastAPI 对同步 `def` 走线程池（anyio），所以这条路由
    **故意不用 async**。将来若要在中间 `await` 别的异步依赖，必须改回 `async def`
    并把这两段同步块包进 `asyncio.to_thread(...)`——只改一半仍是事件循环阻塞。

    ## 失败面

    | 情况 | 出口 |
    |---|---|
    | 盘上文件坏了 / 目录不存在 | **500** `INTERNAL_ERROR` ＋ `message`（库那侧那句能照着办的文案） |
    | 注册表文件坏了（坏 JSON / schema 不符 / 超大 / 读不了） | **500** `INTERNAL_ERROR` ＋ 点名注册表路径的那句 |

    ★ 目录配错时**不回空清单**：空清单与"没有目录"在菜单上长得完全相同，而那句谎会把人
    引向"我是不是没放文件"——真正的原因在服务端那个配置项上。500 是实话（客户端改入参
    改不动它），与库里 `load` 的失败口径也一致。

    ⚠️ 500 这一格**没有**专属错误码（`WorkflowLibraryError` 是 `ValueError`，走
    `map_error_to_http` 的兜底）：要一个专属码就得动 `server/app.py` 那张表，而那个文件的
    行号被一条机械闸钉着（`tests/server/test_entry_boot.py`）——与 `generation-task`
    那条同一个理由，这里**记录**这件事，不假装它有码。
    """
    try:
        summaries = WorkflowLibrary().list_workflows()
        # Why 函数内 import：注册表路径归 plugin-data 那一族（`_plugin_data_dir` 是
        # 也只在这条读路由上用一次。两模块无环，导入面窄一格。
        from canvas.workflow_registry import RegistryStore, merge_workflow_rows
        from server.routers.comfyui_workflows import (
            workflow_registry_file,
            workflow_registry_seed_file,
        )

        # 用户文件不在 ⇒ 读桌面首启种子并原子提拔；两者都不在 ⇒ None ⇒ 回落纯遍历。
        # 注册表坏（用户文件或种子）⇒ WorkflowRegistryError 走 500。
        cloud_entries = RegistryStore(
            workflow_registry_file(), seed_path=workflow_registry_seed_file()
        ).read()
        rows = merge_workflow_rows(summaries, cloud_entries or ())
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="workflow-list")
    return {"workflows": [row.to_api_dict() for row in rows]}


# ════════════════════════════════════════════════════════════════════
# 生成图片 ／ 生成视频两条口
# ════════════════════════════════════════════════════════════════════
#
# **同步**的：收 DTO → `generateService.generateImage/Video` → 一路跑完再回结果。
# 本仓是两段式（建卡 → 执行组，真活在后台跑）⇒ 这两条口 = **建卡 + 起跑**，
# 回体是 `{ok, nodeId, executionId, plan}`（**本仓定**）。
#
# 两处判词点名的修补：
#      落到卡上**归一为本地引擎那一个 backend**（`ENGINE_BACKEND`）——本仓只有一个
#   ② 「修参考图上传」＝DTO 的四个 path 数组 → **资产 id** → 卡上的 `reference*Ids`
#      （执行器读的就是后者：`src/canvas/group_execution.py` 的 `CanvasGroupExecutor._reference_paths`）。
#      上传口／引擎放行 `image_paths` 两半之前已落地（★ 此处记的是**落地时点**的放行集：`video_paths` 是 F 本地件才放行——现链指称见本文件 `REFERENCE_BUCKET_BY_PATH_KEY`、链尾见 `comfyui_engine.py` 的 `_reference_params`），缺的正是这一跳。

GENERATE_IMAGE_PATH: Final = "/api/generate/image"
GENERATE_VIDEO_PATH: Final = "/api/generate/video"

# 本仓链**不消费**的那几格（收下、不生效——**记 warning**，不静默丢）：
# `source_tool`（执行器写死 `canvas_execute_group`，见 `group_execution.py` 的
# `_run_generator_inner`）、
# `new_round` / `count>1`（本仓没有批次面）、
# `filename`（文件名由执行器按节点 id 生成，见 `group_execution.py` 的 `dispatch_node`）。
#
# ★ `source_node_id` / `replace_node_id` **已移出这张表**：
# 同步口拿它们当**建卡落位锚点**——用户点的是哪张卡，新任务卡就落在哪张卡**右侧**。
# 载荷里最终送进执行器的那个 `replace_node_id` 仍然是执行器按节点 id 自己拼的
# （`group_execution.py` 的 `_run_generator_inner`），与请求里这一格不是一个东西；
# 提交口（`/submit`）另外拿它当任务回执落点（`SUBMIT_UNCONSUMED...`）。
UNCONSUMED_GENERATE_FIELDS: Final = (
    "display_prompt",
    "source_tool",
    "new_round",
    "filename",
)

# 建卡落位锚点：请求里哪几格可以指认"用户点的那张生成卡"。
# Why 两个都认：前端卡上那一下两格同值（`cardGeneration.ts` 的 `source_node_id` /
# `replace_node_id`）；重试路与时序不同步的客户端可能只带其中一格。
PLACEMENT_SOURCE_NODE_KEYS: Final = ("source_node_id", "replace_node_id")

# 新任务卡避让来源卡的固定间隙（px）：新卡落在来源卡**右侧**，水平偏移量
# ＝ 来源卡 footprint 宽度 ＋ 本间隙。宽度那一半不能省——只挪一个间隙，新卡仍压在
# 来源卡身上（默认卡宽 350 ≫ 100），画布上照样是"两张重叠的卡"。
GENERATION_TASK_CARD_GAP_PX: Final = 100

#
# 次序是**语义**（多错时先报谁）：按"属性元数据记录序"遍历，
# 而记录的次序＝**约束被施加的次序**——基类的先、子类的后。
# 所以图片那条是「基类九格 → 本类三格」，视频那条（**不继承**）就照类体写的次序。
#
# 判据种类与文案（默认模板）：
#   本仓**有真跑核过的一份**在 `canvas/asset_center/dto_adapter.py` 的 `_constraint_passes`：
#   `should not be empty` / `must be a string` /
#   `must be an object` / `must be an array` / `each value in … must be a string` /
# ⚠️ `must not be greater than n`（isMax）与 `must be a boolean value`（isBoolean）
# 是**本包第一次用到**的两种：文案取默认模板，**未在本仓真跑核过**
# ——这一格按默认模板处理。
_KIND_STRING_REQUIRED: Final = "string-required"
_KIND_STRING_OPTIONAL: Final = "string-optional"
_KIND_STRING_ARRAY: Final = "string-array-optional"
_KIND_PARAMS: Final = "params"
_KIND_BOOLEAN: Final = "boolean-optional"
_KIND_COUNT: Final = "count"

#: （"十五格"是视频那条：`GenerateVideoDto` **不继承**、整类自己写。）
IMAGE_FIELD_CHECKS: Final = (
    ("backend", _KIND_STRING_REQUIRED),
    ("model_id", _KIND_STRING_OPTIONAL),
    ("prompt", _KIND_STRING_REQUIRED),
    ("display_prompt", _KIND_STRING_OPTIONAL),
    ("params", _KIND_PARAMS),
    ("source_node_id", _KIND_STRING_OPTIONAL),
    ("replace_node_id", _KIND_STRING_OPTIONAL),
    ("source_tool", _KIND_STRING_OPTIONAL),
    ("filename", _KIND_STRING_REQUIRED),
    ("image_paths", _KIND_STRING_ARRAY),
    ("text_paths", _KIND_STRING_ARRAY),
    ("count", _KIND_COUNT),
)

#: 两处与图片那条不同：`prompt` **可选**、多 `video_paths`/`audio_paths`/`new_round`。
VIDEO_FIELD_CHECKS: Final = (
    ("backend", _KIND_STRING_REQUIRED),
    ("model_id", _KIND_STRING_OPTIONAL),
    ("prompt", _KIND_STRING_OPTIONAL),
    ("display_prompt", _KIND_STRING_OPTIONAL),
    ("params", _KIND_PARAMS),
    ("image_paths", _KIND_STRING_ARRAY),
    ("video_paths", _KIND_STRING_ARRAY),
    ("audio_paths", _KIND_STRING_ARRAY),
    ("text_paths", _KIND_STRING_ARRAY),
    ("source_node_id", _KIND_STRING_OPTIONAL),
    ("replace_node_id", _KIND_STRING_OPTIONAL),
    ("new_round", _KIND_BOOLEAN),
    ("count", _KIND_COUNT),
    ("source_tool", _KIND_STRING_OPTIONAL),
    ("filename", _KIND_STRING_REQUIRED),
)

COUNT_MAXIMUM: Final = {"image": 9, "video": 4}

# ——没它这张卡永远拾不起来。所以这一条是**本仓加闸**，
GENERATE_MODEL_ID_REQUIRED_MESSAGE: Final = "model_id must be a non-empty string"

# `count > 1` 那一格：域照 DTO 判（图片 1..9、视频 1..4），**超过 1 显式 400**——
# 本仓没有批次面（一次请求一条活），不静默降级。同一条判据在直跑口
# （`workflow_run.py` 的 `COUNT_UNSUPPORTED_MESSAGE`，同一个 `COUNT_UNSUPPORTED` 码）。
COUNT_UNSUPPORTED_CODE: Final = "COUNT_UNSUPPORTED"
COUNT_UNSUPPORTED_MESSAGE: Final = (
    "count is not supported yet: this port dispatches one generation per request "
    "(the service submits the same request count times)"
)

#
# 同步口 ＝ 400 `COUNT_UNSUPPORTED`（本仓没有批次面，显式拒，见上面那段）；
#
COUNT_GATE_SYNC: Final = "sync"
COUNT_GATE_SUBMIT: Final = "submit"
BATCH_NOT_SUPPORTED_USE_SYNC_CODE: Final = "BATCH_NOT_SUPPORTED_USE_SYNC"
BATCH_COUNT_ERROR_MESSAGE: Final = (
    "batch (count>1) is not supported by async endpoint"
)


def _batch_count_response() -> JSONResponse:
    """_batch_count_response."""
    return JSONResponse(
        status_code=409,
        content={
            "ok": False,
            "error": BATCH_COUNT_ERROR_MESSAGE,
            "error_code": BATCH_NOT_SUPPORTED_USE_SYNC_CODE,
        },
    )


def _unconsumed_fields(
    payload: Mapping[str, Any],
    fields: tuple[str, ...] = UNCONSUMED_GENERATE_FIELDS,
) -> list[str]:
    """请求里带了、但本仓链不消费的字段（**报出来，不静默丢**）。

    ⚠️ `count` 不在里面：它**过了闸**（`>1` 早已 400）⇒ 走到这儿的一律等于 1，
    而 1 与"没给"是同一件事——不是"收下不消费"，是"本来就是它"。

    `fields` 那一格给**提交口**用：那两条多消费一格 `new_round`
    （它是视频那条的 409 闸，见 `_video_submit_refusal`）——照同一份名单报日志就会
    把"已经生效的闸"说成"收下不消费"。
    """
    return [key for key in fields if key in payload]


def _read_count_gate(
    payload: Mapping[str, Any], *, media_type: str, count_gate: str = COUNT_GATE_SYNC
) -> JSONResponse | None:
    """`count` 那道闸：不过 ⇒ 回一份 400；过 ⇒ `None`。

    约束次序是 **Max → Min → IsInt**（`IsOptional` 先短路）：**先 `Max`**——所以
    `count: "x"` 报的是"不能大于 n"；三条判据都以"是数值"开头 ⇒ **非数一律先落
    `Max`**，轮不到 `Min`/`IsInt`。

    所以小数按值分两路——`count: 0.5` 过 `Max` 但落 `Min`（`must not be less than 1`）；
    `count: 1.5` 两条都过、落 `IsInt`（`must be an integer number`）。先前一律回"不能大于 n"
    是错的（真跑顺序见实体面复核记录的 40 例）。
    `1.0` 在 JS 里就是整数（JSON 只有一个 number）⇒ `1.0` **照过**，别按 Python 的
    `isinstance(1.0, int)` 判。

    域过了之后再看本仓那一格（`>1` ⇒ `COUNT_UNSUPPORTED`，见上面那段 Why）。
    """
    value = payload.get("count")
    if value is None:
        return None
    maximum = COUNT_MAXIMUM[media_type]
    # `typeof value === "number"`：bool 不是（JS `typeof true === "boolean"`）。
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or value > maximum
    ):
        return _invalid_request(f"count must not be greater than {maximum}")
    if value < 1:
        return _invalid_request("count must not be less than 1")
    # `Number.isInteger`：int 恒过；float 问的是**值**（`1.0` 过、`1.5` 不过）。
    if isinstance(value, float) and not value.is_integer():
        return _invalid_request("count must be an integer number")
    if value > 1:
        # `count>1` 在两条口上**不是同一条契约**（见 `COUNT_GATE_SYNC` 上面那段）：
        if count_gate == COUNT_GATE_SUBMIT:
            return _batch_count_response()
        return JSONResponse(
            status_code=400,
            content={
                "code": COUNT_UNSUPPORTED_CODE,
                "message": COUNT_UNSUPPORTED_MESSAGE,
            },
        )
    return None


def _extract_generate_request(
    payload: Any, *, media_type: str, count_gate: str = COUNT_GATE_SYNC
) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    """两条生成口的形状闸（照 `GenerateImageDto` / `GenerateVideoDto` 的约束）。

    字段次序＝`IMAGE_FIELD_CHECKS` / `VIDEO_FIELD_CHECKS`（**字段元数据次序**：
    基类在前、子类在后；多错时先报谁就由它定）。同一字段内多条约束的次序照
    **约束次序**（Max → Min → IsInt）。

    **第一条**——与全仓各路由同一条约定：DTO 首条消息 → 400。

    出参那五个键是本仓**消费**的那几格；其余收下的键由 `_unconsumed_fields` 报日志。

    `count_gate` 只影响 `count>1` 那一格的答案（同步口 400 / 提交口 409，见
    `COUNT_GATE_SYNC` 上面那段）——**域判据与次序两处共用**，不给提交口另写一份闸。
    """
    # body 不是一个对象（`[]` / `"x"` / `42`）：约束全落空 ⇒ 报第一个必填字段
    # （与 `_extract_generation_task_request` 同一条处置）。
    if not isinstance(payload, Mapping):
        return None, _invalid_request("backend should not be empty")

    consumed: dict[str, Any] = {
        "backend": None,
        "modelId": None,
        "prompt": None,
        "params": None,
        "referencePaths": {},
    }
    for key, kind in IMAGE_FIELD_CHECKS if media_type == "image" else VIDEO_FIELD_CHECKS:
        value = payload.get(key)
        if kind == _KIND_STRING_REQUIRED:
            # 注册序：`IsNotEmpty` 先跑 ⇒ 缺席/空串报 `should not be empty`，
            # 非字符串（`5` / `[]` / `{}`）报 `must be a string`。
            if value is None or value == "":
                return None, _invalid_request(f"{key} should not be empty")
            if not isinstance(value, str):
                return None, _invalid_request(f"{key} must be a string")
            if key == "backend":
                consumed["backend"] = value
            elif key == "prompt":
                # 图片那条的 `prompt` 是必填（`@IsString @IsNotEmpty`，
                consumed["prompt"] = value
        elif kind == _KIND_STRING_OPTIONAL:
            if value is not None and not isinstance(value, str):
                return None, _invalid_request(f"{key} must be a string")
            if key == "model_id":
                # ⇒ 再补一道本仓必填。
                if not is_generation_task_model_id(value):
                    return None, _invalid_request(
                        "model_id must be a non-empty string"
                    )
                consumed["modelId"] = value
            elif key == "prompt":
                consumed["prompt"] = value
        elif kind == _KIND_PARAMS:
            if value is not None and not isinstance(value, dict):
                return None, _invalid_request("params must be an object")
            consumed["params"] = value
        elif kind == _KIND_STRING_ARRAY:
            # 注册序：`IsOptional` → `IsString({each})` → `IsArray`。★ `IsString({each})`
            # 对**非数组直接过**（`asset_center/dto_adapter.py` 的 `_constraint_passes` 真跑那一格）⇒ 标量报的是
            # `must be an array`，不是 `each value in …`。
            if value is None:
                continue
            if not isinstance(value, list):
                return None, _invalid_request(f"{key} must be an array")
            if not all(isinstance(item, str) for item in value):
                return None, _invalid_request(
                    f"each value in {key} must be a string"
                )
            if value:
                consumed["referencePaths"][key] = list(value)
        elif kind == _KIND_BOOLEAN:
            if value is not None and not isinstance(value, bool):
                return None, _invalid_request(f"{key} must be a boolean value")
        elif kind == _KIND_COUNT:
            failure = _read_count_gate(
                payload, media_type=media_type, count_gate=count_gate
            )
            if failure is not None:
                return None, failure
        else:  # pragma: no cover —— 表里只有上面那几种
            raise AssertionError(f"unknown field kind: {kind}")
    return consumed, None


# 四个 path 桶 → 卡上那四个 id 桶（键名一一对应，只有前缀不同）。
# ⚠️ 这里**不**定义 `REFERENCE_PATH_KEYS`：那份同名元组在
# `src/engines/comfyui_engine.py` 的 `REFERENCE_PATH_KEYS` 已有、且那边才是真被读的
# （`comfyui_engine.py` 的 `_reference_params`）；本文件先前抄来的那一份全仓无人读 ⇒
# 删掉，别再长出第二份。
REFERENCE_BUCKET_BY_PATH_KEY: Final = {
    "image_paths": "referenceImageIds",
    "video_paths": "referenceVideoIds",
    "audio_paths": "referenceAudioIds",
    "text_paths": "referenceTextIds",
}


async def _resolve_generate_reference_ids(
    request: Request, reference_paths: Mapping[str, list[str]]
) -> dict[str, list[str]]:
    """四个 path 桶 → 四个 id 桶（**vault 系文件不动**，只用它的两个口：读
    `get_by_path`／入册 `enroll_asset`——"只读"说的是文件，不是"不写库"）。

    ★ **在线程里调**：`Vault` 的口是同步的、且 `enroll_asset` 会写库——
    与 `vault.py` 那条"`enroll_asset` 有五条路由在 `asyncio.to_thread` 里调"
    的既成事实同形（阻塞事件循环 = 整台服务停一拍）。
    """
    service = _service(request)
    buckets: dict[str, list[str]] = {}
    for path_key, bucket in REFERENCE_BUCKET_BY_PATH_KEY.items():
        paths = reference_paths.get(path_key)
        if not paths:
            continue
        ids = await asyncio.to_thread(
            resolve_reference_asset_ids,
            vault=service.vault,
            workspace_dir=service.workspace_dir,
            paths=paths,
        )
        if ids:
            buckets[bucket] = ids
    return buckets


def _first_placement_node_id(payload: Mapping[str, Any]) -> str | None:
    """请求里指认"用户点的那张生成卡"的 id；两格都缺/都空 ⇒ `None`。

    Why 判据是"非空字符串"而不是 JS 真值那一套：两格在 DTO 里都是
    `@IsOptional() @IsString()`（空串放行），而空串在这里的含义是"没指认"——
    与 `media_node` 对 `replace_node_id` 的空串判据同一条（`is_truthy`）。
    """
    for key in PLACEMENT_SOURCE_NODE_KEYS:
        value = payload.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _source_card_width_for_offset(
    source_node: Mapping[str, Any], mode: str
) -> float:
    """来源卡在当前模式下占多宽（px）——新任务卡向右让开它时用。

    Why 不直接读 `size.width`：来源卡可能是一张占位卡，也可能是 `sizes[mode]` 与
    旧字段 `size` 分叉的卡；`resolve_node_footprint` 是**读侧算占位**的唯一口径
    （四级兜底），让位必须与它同一条判据，否则"让开了"只在这条路上成立。

    Why 还要再过一道"有限正数"判据：`resolve_node_footprint` 对坏形状的记录口径是
    "坏形状当没给"、**不保证 `width` 键在**（`tests/canvas/test_node_size.py` 钉着
    `sizes[mode] = {}` → `{}` 那一格）。`width` 缺失/非数/≤0 会让偏移算不出一个
    能存进画布的数——这里降到类型默认宽度，与"给不出锚点就落缺省位"同一条处置：
    落位是加分项，不许把一次生成拖垮。
    """
    width: Any = None
    try:
        width = resolve_node_footprint(
            source_node,  # type: ignore[arg-type]
            mode,
        ).get("width")
    except Exception:  # noqa: BLE001 —— 坏形状只该降到下一级，不许打断生成
        logger.warning(
            "[generate] 读来源卡 %s 的尺寸失败，按类型默认宽度让位",
            source_node.get("id"),
            exc_info=True,
        )
    if (
        not isinstance(width, bool)
        and isinstance(width, (int, float))
        and math.isfinite(width)
        and width > 0
    ):
        return float(width)
    logger.warning(
        "[generate] 来源卡 %s 没有可用的宽度——按类型默认宽度让位",
        source_node.get("id"),
    )
    return float(default_node_size_for_type(source_node.get("type"))["width"])


async def _placement_position_for_source(
    request: Request, payload: Mapping[str, Any]
) -> dict[str, float] | None:
    """    ## Why 要有这一格

    `/api/generate/*` 每次新建一张任务卡，而新卡的缺省位是 `{x:100,y:100}`
    （`generation_task_card.DEFAULT_CARD_POSITION`）。产物节点是**相对这张新卡**
    派生的（`engines/canvas_materializer._materialized_canvas_or_none` →
    `media_node.build_media_node(..., sources=[新卡 id])` → `_resolve_position`
    走"贴着来源派生"）。用户点的卡若在画布另一头（自由画布上很常见），新卡与产物
    就一起落在 `(100,100)`，用户的视口里什么都没有——现场观测值：产物
    `(-1415,1988)`、用户视口在 `(0,0)` 附近。

    ## Why 只借位置、不直接执行用户那张卡

    那张卡的 `data` 是**上次落盘**的那一份，而请求体是点击这一刻前端读到的那一份
    （可能含尚未保存的编辑）。直接执行会把用户的编辑静默回退；本函数只借**位置**，
    卡内容仍以请求体为准（"建新卡"的既有契约一字不改）。

    差了整个组的偏移）。

    ## 新卡让到来源卡**右侧**，不与点击卡重叠

    用户分不清哪张是刚点的。现在新卡落在来源卡右侧
    `来源卡宽度 + GENERATION_TASK_CARD_GAP_PX` 处：两张卡矩形不相交（左右至少
    隔一个间隙），又仍在"旁边"——产物贴着新卡派生，与点击卡仍是一个卡片量级内。
    y 不动：向右让位是画布主流程方向，新卡仍在用户点的那一屏里；前端的
    视口跟随定位的是**产物**（`MediaNode.tsx` 的 `focusCanvasNode`），产物仍贴着
    新卡、离点击卡一个卡片量级内，所以跟随照旧有效。

    ## 四处"给不出"都只是**回缺省位**，不许把一次生成拖垮

    （`resolve_absolute_position` 会用 `NaN` 表示缺席的 x/y）。**四处都只留 warning、
    不抛**——排障要能看见"这次为什么又落 100,100"，而落位不该把一次生成拖垮。
    """
    source_node_id = _first_placement_node_id(payload)
    if source_node_id is None:
        return None
    try:
        canvas = await _service(request).get_canvas()
    except Exception as error:  # noqa: BLE001 —— 落位是**加分项**，不许把生成拖垮
        logger.warning(
            "[generate] 读画布失败，新卡落缺省位：%s（生成照常继续）",
            error,
            exc_info=True,
        )
        return None
    nodes = canvas.get("nodes") if isinstance(canvas, Mapping) else None
    if not isinstance(nodes, (list, tuple)):
        logger.warning("[generate] 画布没有节点表——新卡落缺省位")
        return None
    source_node = next(
        (
            node
            for node in nodes
            if isinstance(node, Mapping) and node.get("id") == source_node_id
        ),
        None,
    )
    if source_node is None:
        logger.warning(
            "[generate] 请求指向的生成卡 %s 不在画布上——新卡落缺省位", source_node_id
        )
        return None
    mode = canvas.get("mode")
    resolved_mode = mode if isinstance(mode, str) and mode else EMPTY_CANVAS_MODE
    anchor = resolve_absolute_position(
        canvas,
        source_node,  # type: ignore[arg-type]
        resolved_mode,
    )
    if not is_finite_canvas_position(anchor):
        logger.warning(
            "[generate] 生成卡 %s 没有可用的落位位置——新卡落缺省位", source_node_id
        )
        return None
    # 完全相同的卡；只让一个间隙则仍压在来源卡身上（默认卡宽 350 ≫ 100）。
    offset_x = (
        _source_card_width_for_offset(source_node, resolved_mode)
        + GENERATION_TASK_CARD_GAP_PX
    )
    return {"x": anchor["x"] + offset_x, "y": anchor["y"]}


async def _node_executing_target(
    request: Request, payload: Mapping[str, Any], *, media_type: str
) -> tuple[str, str | None] | None:
    """`replace_node_id` 指向的卡**是否正在执行**（建卡前的无副作用拒绝）。

    返回 `(nodeId, executionId)`（占位期执行号可能是 `None`）；不在跑/不会被复用回 `None`。

    ## 为什么要先读画布确认"真的会复用"

    `create_generation_task_card` 只在 `replace_node_id` 指向**同类型、可重跑**的
    生成卡时才复用它的 id；否则会**新建**一张卡（新 id，不可能撞重入闸）。
    只凭"这个 id 在 `running` 表里"就拒绝，会误伤"请求指向一张正在跑的无关卡"
    ——这正是本闸的边界要求：不同节点并发不受同节点闸影响。

    ## 为什么先问执行器、再读画布

    `running` 判据是最常见路径上的"否"（绝大多数请求没有同节点并发），先问它
    就不用多读一次画布；只有真在跑时才去核对"会不会复用"。

    ## 读画布失败为何按"在跑就拒绝"处理

    读不到画布时，紧随其后的建卡同样读不到（必 500）；此时放行只会让那条请求
    走到执行器闸再被拒一次，多一次无谓的写路径。保守拒绝是更安全的那一侧。

    ## 残余竞窗（行为边界，只记录不改变）

    本函数是**前置闸**，不是原子闸：`is_node_executing` 判断与随后的建卡/起跑
    之间仍有挂起点（参考素材解析、落位读盘、建卡写盘）。两发**同时**越到这里时，
    第二发可能先走完复用建卡（会写一次画布：正在跑那张卡的 `data` 被本次输入
    覆盖），再被 `execute_node` 的原子闸拒掉。

    因此本函数的保证是「**顺序到达**的请求零写入拒绝」（实测两发相隔 186ms
    即属此列）；真并发窗口内**绝不双跑**（由执行器闸保证），但「拒绝一定零写入」
    不绝对。彻底消除需把建卡纳入执行器闸的同一临界区——那是更大改动，未做。
    """
    node_id = payload.get("replace_node_id")
    if not isinstance(node_id, str) or node_id == "":
        return None
    executor = _group_executor(request)
    if not executor.is_node_executing(node_id):
        return None
    try:
        canvas = await _service(request).get_canvas()
    except Exception as error:  # noqa: BLE001 — 见 docstring 最后一节
        logger.warning(
            "[generate/%s] 读画布失败，按同节点重入保守拒绝 node_id=%s: %s",
            media_type,
            node_id,
            error,
            exc_info=True,
        )
        return node_id, executor.running_execution_id(node_id)
    nodes = canvas.get("nodes") if isinstance(canvas, Mapping) else None
    node = (
        next(
            (
                candidate
                for candidate in nodes
                if isinstance(candidate, Mapping) and candidate.get("id") == node_id
            ),
            None,
        )
        if isinstance(nodes, (list, tuple))
        else None
    )
    if node is None or node.get("type") != media_type:
        return None
    if not is_reexecutable_generation_node(node):
        return None
    return node_id, executor.running_execution_id(node_id)


async def _handle_generate(
    request: Request, *, media_type: str, dto_route: str, context: str
) -> Any:
    """两条生成口共用的那一段：闸 → 参考素材（四个 path 桶）→ 落位锚点 → 建卡 → 起跑。

    ## 顺序是有理由的

    2. **参考素材（四个 path 桶）解析排在建卡之前**：解析失败的条目会在服务端日志里留痕，而**卡已经
       落盘**之后再失败，画布上就会多一张永远跑不起来的卡；
    3. **落位锚点排在参考素材之后、建卡之前**：它只读一次画布，给不出就
       回缺省位——放在建卡之后没有任何好处，而放在参考素材之前会让"参考图解析失败"
       这一格多读一次盘；
    4. **建卡 → 起跑**：`execute_node` 只吃"画布上找得到、且是可重跑的生成节点"
       （`canvas/group_execution.py` 的 `execute_node`）——所以顺序反过来是必然失败。
    """
    payload, failure = await _parse_json_body(request)
    if failure is not None:
        return failure
    unknown = check_dto_gate(dto_route, payload)
    if unknown is not None:
        return _invalid_request(unknown)
    body, failure = _extract_generate_request(payload, media_type=media_type)
    if failure is not None:
        return failure
    if body is None:  # 不可达：两个出口互斥（与兄弟路由同一条留着让类型闭合）
        return _invalid_request(BACKEND_REQUIRED_MESSAGE)
    unconsumed = _unconsumed_fields(payload)
    if unconsumed:
        logger.warning(
            "[generate/%s] 请求带了本链不消费的字段 %s——收下但不生效（未消费字段，仅记录）",
            media_type,
            ", ".join(unconsumed),
        )
    try:
        # ★ 同节点重入闸**前置**到建卡之前。放在这里而不是只靠
        # `execute_node`：那一层在 `create_generation_task_card` **之后**——第二发会
        # 先把正在跑那张卡的 prompt/params 改掉，再被 400 拒掉（拒绝带副作用）。
        # 前置闸是"常见路径"的解法；并发竞窗仍由 `execute_node` 的原子闸兜底
        # （见下面的 `NodeAlreadyExecutingError` 分支，两处回同一份可读体）。
        # ⚠️ 这是**前置**闸不是原子闸：两发同时越过时，第二发仍可能先复用建卡、
        # 再被执行器闸拒（见 `_node_executing_target` 的「残余竞窗」）。绝不双跑，
        # 但「拒绝零写入」只在顺序到达时成立。
        in_flight = await _node_executing_target(request, payload, media_type=media_type)
        if in_flight is not None:
            logger.info(
                "[generate/%s] 同节点重入被拒（建卡前） node_id=%s execution_id=%s",
                context,
                in_flight[0],
                in_flight[1],
            )
            return _node_executing_response(*in_flight)
        reference_ids = await _resolve_generate_reference_ids(
            request, body["referencePaths"]
        )
        # ★ 新卡落在**用户点的那张生成卡右侧**（请求里
        # 完全相同的卡），产物随后贴着这张新卡派生——否则新卡与产物一起落在
        # 缺省 (100,100)，用户的视口里什么都没有。给不出锚点就回缺省位。
        placement_position = await _placement_position_for_source(request, payload)
        card = await _service(request).create_generation_task_card(
            node_type=media_type,
            model_id=body["modelId"],
            position=placement_position,
            # ★「放宽 backend」：客户端送什么值都收（DTO 那一条已经判过"非空字符串"），
            # 落到卡上**归一为本地引擎那一个 backend**——本仓只有一个执行者，
            # 而引擎闸只认它（`src/engines/comfyui_engine.py` 的 `ENGINE_BACKEND`）。
            backend=ENGINE_BACKEND,
            prompt=body["prompt"],
            params=body["params"],
            reference_ids=reference_ids,
            replace_node_id=payload.get("replace_node_id"),
            source_node_id=payload.get("source_node_id"),
        )
        started = await _group_executor(request).execute_node(
            card["nodeId"], request.headers.get(SESSION_ID_HEADER_NAME)
        )
    except NodeAlreadyExecutingError as error:
        # 竞窗兜底：前置闸到 `execute_node` 之间仍有挂起点（参考素材解析/建卡/落位）。
        logger.info(
            "[generate/%s] 同节点重入被拒（执行器闸） node_id=%s execution_id=%s",
            context,
            error.node_id,
            error.execution_id,
        )
        return _node_executing_response(error.node_id, error.execution_id)
    except GroupExecutionBadRequest as error:
        # `execute_node` 的四条闸（nodeId 非法／重入／找不到／不可重跑）——
        # 与本仓兄弟路由同一处置：400 ＋ `{code, message}`。
        return _invalid_request(str(error))
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context=context)
    return {
        "ok": True,
        "nodeId": card["nodeId"],
        "executionId": started["executionId"],
        "plan": {key: value for key, value in started.items() if key != "executionId"},
    }


@router.post(GENERATE_IMAGE_PATH, status_code=status.HTTP_201_CREATED)
async def generate_image_route(request: Request) -> Any:
    """    **同步**回生成结果。状态码 **201**（POST 默认 201，

    本仓形态（判词「链路已在（建卡→执行组）」）：建一张 image 卡 → 起跑 →
    `{ok, nodeId, executionId, plan}`。逐格记录见本文件说明。
    """
    return await _handle_generate(
        request, media_type="image", dto_route=DTO_ROUTE_GENERATE_IMAGE,
        context="generate/image",
    )


@router.post(GENERATE_VIDEO_PATH, status_code=status.HTTP_201_CREATED)
async def generate_video_route(request: Request) -> Any:
    """    基类；`prompt` 在它这一条上可选）→ 同一套 abort 注册 → `generateVideo(...)`。
    与图片那条的两处差：`count` 域 **1..4**、多 `video_paths` / `audio_paths` /
    `new_round` 三格——三格里**只有 `new_round` 收下不消费**（见 `UNCONSUMED_GENERATE_FIELDS`）；两个 path 键**本仓链在消费**：收下 → 卡上 id（`referenceVideoIds`／`referenceAudioIds`，本文件 `REFERENCE_BUCKET_BY_PATH_KEY`）→ 执行器装进载荷（`audio_paths` 到引擎那一层才失败——本口**先回体、真活在后台跑**，那个失败不是当场 HTTP 码）。
    """
    return await _handle_generate(
        request, media_type="video", dto_route=DTO_ROUTE_GENERATE_VIDEO,
        context="generate/video",
    )


# ════════════════════════════════════════════════════════════════════
# 重试 · POST /api/generation/retry（201）
# ════════════════════════════════════════════════════════════════════
#
# 产品要求：「失败后 重试/删除 要功能要有 要给人重试」。
# 之前前端那一格是 disabled ＋「重试接口未接（后端没有重试路由）」——不是按钮坏了，
# 是全仓**真的没有这条口**（实读零条）。本路由补上。
#
# 重发 img2image / img2video / txt2text / txt2audio 四条口）。本仓没有"渲染端直发"
# 这一层，所以落成一条服务端路由；两档判据**都由服务端自己读画布**定，不信客户端
# 递上来的"这张卡能重试"：
#
# 1. **可重跑的生成卡**（`is_reexecutable_generation_node`：image/video/audio/text、
#    `model_id` 非空、status **不在**不可重跑五态）⇒ `execute_node` 重跑**同一张卡**。
#    ★ 同一张卡是关键：现场反馈是「按下生成之后只是生成了一个相同的节点」，
#    再建一张新卡就是重演那个现场。
#    重建一张生成任务卡起跑，再清掉那张旧占位卡（本仓没有"结果回填占位卡"那一层，
#    留着它只会让画布上多一张永远不动的失败卡）。
#
# ⚠️ 两档都不自己"发明执行语义"：起跑一律交给执行器 `execute_node`（类型闸、五态闸、
# 重入闸都在那一层再验一次）。本路由只做"选哪张卡、清哪几个键"。

RETRY_PATH: Final = "/api/generation/retry"

RETRY_NODE_ID_REQUIRED_MESSAGE: Final = "node_id must be a non-empty string"
#: 不可重试的统一说法（三种走不到重试的卡共用一句：用户只需要知道"这张卡现在不行"）。
RETRY_NOT_RETRYABLE_MESSAGE: Final = (
    "这张卡现在不能重试：它要么不是可重跑的生成卡（image/video/audio/text + model_id），"
    "要么仍在不可重跑的五个状态里"
    "（pending/generating/loading/recoverable_error/status_unknown），"
    "要么占位卡上没有可用的 retryPayload"
)
#: 失败残留键：起跑成功之后必须摘掉——否则卡面一边挂着失败脸、一边说"正在生成"。
#: ⚠️ 生成入参（`model_id` / `prompt` / `params` / 参考 id）**一个都不在这张表里**：
#: 它们是这张卡的身份，不是失败痕迹。
RETRY_CLEARED_DATA_KEYS: Final = ("status", "errorMessage", "errorReason", "retryPayload")
#: `retryPayload` 里能当参考素材的四个 path 桶（载荷用 camelCase），映到生成口那套
#: snake_case 的 `referencePaths`（键名出处＝`REFERENCE_BUCKET_BY_PATH_KEY` 的定义）。
RETRY_PAYLOAD_PATH_BUCKETS: Final = {
    "imagePaths": "image_paths",
    "videoPaths": "video_paths",
    "audioPaths": "audio_paths",
    "textPaths": "text_paths",
}


def _read_retry_node_id(payload: Any) -> str:
    """`body.node_id`：非空字符串才收（与 `generation_queue.read_node_id` 同一条判据）。

    Why 不直接 import 那个函数：路由模块之间不互引（各自的常量表各自持有——
    `small_routes.py` 的 `SESSION_ID_HEADER` 也是这个做法）。判据本体只有一行，两处都不会漂。
    """
    if not isinstance(payload, Mapping):
        return ""
    value = payload.get("node_id")
    return trim_text(value) if isinstance(value, str) else ""


def _find_canvas_node(canvas: Any, node_id: str) -> Mapping[str, Any] | None:
    """按 id 找节点（画布形状不对 ⇒ `None`，由调用方按"找不到"处置）。"""
    nodes = canvas.get("nodes") if isinstance(canvas, Mapping) else None
    if not isinstance(nodes, (list, tuple)):
        return None
    for node in nodes:
        if isinstance(node, Mapping) and node.get("id") == node_id:
            return node
    return None


def _retry_payload_of(node: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """占位卡上的 `data.retryPayload`；不是对象 ⇒ `None`（没有可重试的载荷）。"""
    data = node.get("data")
    if not isinstance(data, Mapping):
        return None
    payload = data.get("retryPayload")
    return payload if isinstance(payload, Mapping) else None


def _retry_placeholder_request(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    """把 `retryPayload` 收成建卡要的那几样；形状不对 ⇒ `None`（调用方回 400，不猜）。

    判据（与 `build_retry_payload_from_placeholder` 产出的形状一一对应）：`kind` 必须
    是四种生成类型之一、`modelId` 非空；`prompt` 不是字符串就按空串（读侧同一条处置，
    `dispatch_node` 对非字符串一律按 `""` 读）；`params` 不是对象就按空对象。
    """
    kind = payload.get("kind")
    if not isinstance(kind, str) or not is_generation_task_node_type(kind):
        return None
    model_id = payload.get("modelId")
    if not is_generation_task_model_id(model_id):
        return None
    prompt = payload.get("prompt")
    params = payload.get("params")
    reference_paths: dict[str, list[str]] = {}
    for payload_key, request_key in RETRY_PAYLOAD_PATH_BUCKETS.items():
        paths = payload.get(payload_key)
        if not isinstance(paths, (list, tuple)):
            continue
        cleaned = [path for path in paths if isinstance(path, str) and path != ""]
        if cleaned:
            reference_paths[request_key] = cleaned
    return {
        "kind": kind,
        "modelId": model_id,
        "prompt": prompt if isinstance(prompt, str) else "",
        "params": params if isinstance(params, Mapping) else {},
        "referencePaths": reference_paths,
    }


async def _clear_retry_failure_marks(
    service: Canvas, node_id: str, data: Any
) -> bool:
    """摘掉失败残留键（`RETRY_CLEARED_DATA_KEYS`）；一个都没有 ⇒ **不写盘**。

    Why 走 `replace_canvas(mutate=...)`：与 force-clear 同一条写漏斗（写者栅栏、
    两道闸、耐久落盘一样不少）。Why 只摘失败族四个键：生成入参是这张卡的身份，
    一个字节都不动（见 `RETRY_CLEARED_DATA_KEYS` 上面那句）。
    """
    if not isinstance(data, Mapping) or not any(
        key in data for key in RETRY_CLEARED_DATA_KEYS
    ):
        return False
    cleared = False

    def _mutate(canvas: Any) -> Any:
        nonlocal cleared
        node = _find_canvas_node(canvas, node_id)
        current = node.get("data") if node is not None else None
        if not isinstance(current, dict):
            return canvas
        for key in RETRY_CLEARED_DATA_KEYS:
            if key in current:
                current.pop(key, None)
                cleared = True
        return canvas

    await service.replace_canvas(mutate=_mutate, source="internal")
    return cleared


@router.post(RETRY_PATH, status_code=status.HTTP_201_CREATED)
async def retry_generation_route(request: Request) -> Any:
    """`{node_id}` ⇒ 201 `{ok, nodeId, executionId, plan}`（占位卡那档多 `retriedFrom`）。

    两档判据见本节头注。错误面：

    - `node_id` 缺 / 空 / 非字符串 ⇒ 400 `INVALID_REQUEST`；
    - 节点不在画布上 ⇒ 400（与 `execute_node` 的 `Node not found` 同一口径）；
    - 可重跑闸不过（类型不对 / 没有 model_id / 仍在五态）且不是带 `retryPayload` 的
      占位卡 ⇒ 400 `INVALID_REQUEST`（`RETRY_NOT_RETRYABLE_MESSAGE`）；
    - 执行器自己的四条闸（`GroupExecutionBadRequest`）⇒ 400。
    """
    payload, failure = await _parse_json_body(request)
    if failure is not None:
        return failure
    node_id = _read_retry_node_id(payload)
    if node_id == "":
        return _invalid_request(RETRY_NODE_ID_REQUIRED_MESSAGE)
    service = _service(request)
    session_id = request.headers.get(SESSION_ID_HEADER_NAME)
    try:
        canvas = await service.get_canvas()
        node = _find_canvas_node(canvas, node_id)
        if node is None:
            return _invalid_request(f"Node not found: {node_id}")
        if is_reexecutable_generation_node(node):
            started = await _group_executor(request).execute_node(node_id, session_id)
            # 顺序：**先起跑、后清失败标记**。反过来，起跑被重入闸挡下时就会把一张
            # 失败卡改成"看起来没跑过"——那比留着一个旧失败标记坏得多。
            # 清标记失败也不许把"已起跑"报成"重试失败"（起跑才是用户要的那件事）。
            try:
                cleared = await _clear_retry_failure_marks(
                    service, node_id, node.get("data")
                )
            except Exception as error:  # noqa: BLE001 — 见上：起跑已成功
                logger.error(
                    "[generate] retry 起跑成功但清失败标记失败 node_id=%s: %s",
                    node_id,
                    error,
                    exc_info=True,
                )
                cleared = False
            logger.info(
                "[generate] retry node_id=%s executionId=%s cleared=%s",
                node_id,
                started.get("executionId"),
                cleared,
            )
            return {
                "ok": True,
                "nodeId": node_id,
                "executionId": started["executionId"],
                "plan": {
                    key: value
                    for key, value in started.items()
                    if key != "executionId"
                },
            }
        retry_payload = _retry_payload_of(node)
        shape = (
            _retry_placeholder_request(retry_payload)
            if retry_payload is not None
            else None
        )
        if shape is None:
            return _invalid_request(RETRY_NOT_RETRYABLE_MESSAGE)
        reference_ids = await _resolve_generate_reference_ids(
            request, shape["referencePaths"]
        )
        position = await _placement_position_for_source(
            request, {"source_node_id": node_id}
        )
        card = await service.create_generation_task_card(
            node_type=shape["kind"],
            model_id=shape["modelId"],
            position=position,
            # 同生成口：客户端给的 backend 一律归一成本地引擎那一个（见 `_handle_generate`）。
            backend=ENGINE_BACKEND,
            prompt=shape["prompt"],
            params=shape["params"],
            reference_ids=reference_ids,
        )
        started = await _group_executor(request).execute_node(
            card["nodeId"], session_id
        )
        # 旧占位卡：**起跑成功之后**才清（清在前面、起跑失败会留下"卡没了、活没开"）。
        # 清不掉也不许把这次重试报成失败——新卡已经在跑了，如实记日志。
        try:
            await cleanup_placeholder(service, node_id)
        except Exception as error:  # noqa: BLE001 — 见上
            logger.error(
                "[generate] retry 清旧占位卡失败 node_id=%s: %s",
                node_id,
                error,
                exc_info=True,
            )
        logger.info(
            "[generate] retry placeholder node_id=%s newNodeId=%s executionId=%s",
            node_id,
            card["nodeId"],
            started.get("executionId"),
        )
        return {
            "ok": True,
            "nodeId": card["nodeId"],
            "retriedFrom": node_id,
            "executionId": started["executionId"],
            "plan": {
                key: value
                for key, value in started.items()
                if key != "executionId"
            },
        }
    except GroupExecutionBadRequest as error:
        # `execute_node` 的四条闸（nodeId 非法／重入／找不到／不可重跑）——
        # 与兄弟路由同一处置：400 ＋ `{code, message}`。
        return _invalid_request(str(error))
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="generation/retry")


# ════════════════════════════════════════════════════════════════════
# 提交口两条：生成图片（异步提交）／ 生成视频（异步提交）
# ════════════════════════════════════════════════════════════════════
#
# `{ok, task_id, status:"processing", media_type}`。进度由**另一条口**接管——
# `GET api/generate/tasks/:task_id/query`，它按记录上的 `taskId` 全等找。
#
# 本仓形态（判词「并入任务查询口」，候选 A）：**薄路由直调引擎的 `submit_workflow`**
# （与直跑口 `workflow_run.py` 的 `run_workflow_route` 同一形态）。为什么是它：`submit_workflow` 交出来的
# `task_id` 就是云端 `prompt_id`、也是账本那条的 `taskId`，而**那一刻账本已经写下**
# 立刻可喂任务查询口。长尾（等出活／取货／回画布／账本收口）进后台任务（`_start_submit_finish`）。
#
# **零改动**（动它会撞"27 条集合相等"那条测试），路线键也复用既有那两个常量。

GENERATE_IMAGE_SUBMIT_PATH: Final = "/api/generate/image/submit"
GENERATE_VIDEO_SUBMIT_PATH: Final = "/api/generate/video/submit"

SUBMIT_STATUS_PROCESSING: Final = "processing"
SUBMIT_STATUS_COMPLETED: Final = "completed"

VIDEO_NEW_ROUND_NOT_SUPPORTED_USE_SYNC_CODE: Final = (
    "VIDEO_NEW_ROUND_NOT_SUPPORTED_USE_SYNC"
)
VIDEO_NEW_ROUND_ERROR_MESSAGE: Final = (
    "video new_round path is not supported by async endpoint"
)

INVALID_AUDIO_PATH_CODE: Final = "INVALID_AUDIO_PATH"
INVALID_AUDIO_PATH_MESSAGE_PREFIX: Final = "音频路径无效："

# 提交口多消费两格（`new_round` 是视频那条的 409 闸；`replace_node_id` 是任务回执的
# 落点）⇒ 报日志时从名单里去掉它们——照同一份名单报会把"已经生效的东西"说成
# "收下不消费"（见 `_unconsumed_fields`）。
SUBMIT_UNCONSUMED_GENERATE_FIELDS: Final = tuple(
    key
    for key in UNCONSUMED_GENERATE_FIELDS
    # `new_round` 在提交口有自己的 409 闸（`_video_submit_refusal`），不是"收下不生效"。
    # `replace_node_id` 在提交口**被消费**：提交口把它带进引擎载荷，引擎拿它当
    # 不建占位卡，所以请求里给的那个节点 id 就是唯一落点。
    if key != "new_round"
) + (
    # 同步口把它当建卡落位锚点；提交口**不建卡**，这一格在那边仍然
    # 收下不生效 ⇒ 照旧报 warning，别让"同步口已消费"把提交口的静默一并免了。
    "source_node_id",
)

# 没接引擎／账本（与直跑口同码同值；各写一份判词，因为这条口要的是**账本 id**）。
ENGINE_NOT_WIRED_CODE: Final = "ENGINE_NOT_WIRED"


class GenerateSubmitNotWiredError(RuntimeError):
    """这台 app 上没接生成引擎／账本（`app.state.canvas_group_executor.generate_engine`）。"""


def _submit_engine(request: Request) -> Any:
    """引擎＝`app.state.canvas_group_executor.generate_engine`（**既有挂点**，不另建）。

    ★ 两样都要：`submit_workflow` / `finish_workflow` 两个口（提交＋长尾），以及**账本**
    ——这条口答的就是账本那个 `task_id`（任务查询口只按它找）。缺一样都答不了实话 ⇒ 503。
    与直跑口（`workflow_run.py:_engine`）同一条判据；判词各写一份，因为两条口的
    诉求不同（那条要"跑工作流"，这条要"交出可查的 id"）。
    """
    engine = getattr(
        getattr(request.app.state, "canvas_group_executor", None), "generate_engine", None
    )
    if not callable(getattr(engine, "submit_workflow", None)) or not callable(
        getattr(engine, "finish_workflow", None)
    ):
        raise GenerateSubmitNotWiredError(
            "这台 app 上没有接上生成引擎（app.state.canvas_group_executor.generate_engine "
            "要带 submit_workflow / finish_workflow 两个口）——提交口答的 task_id 得先发得出活"
        )
    if not isinstance(getattr(engine, "ledger", None), GenerationLedger):
        raise GenerateSubmitNotWiredError(
            "这台 app 上的生成引擎没带账本（generate_engine.ledger 不是 GenerationLedger）"
            "——这条口回的那个 task_id 就是账本那条记录的 taskId，没账本就没法保证它查得到"
            "（A4 查询口按那一份文件找，`generation_task_query.py` 的 `find_active_record`）"
        )
    return engine


def _video_submit_refusal(
    body: Mapping[str, Any], payload: Mapping[str, Any], *, media_type: str
) -> JSONResponse | None:
    """    ⚠️ `new_round` 读的是**原载荷**：`_extract_generate_request` 出参那五键是本仓消费的
    那几格，`new_round` 不在里面（它在遍历里只被**判过形状**：非布尔 ⇒ 400）。
    DTO 的 `@IsBoolean` 已经在前面钉死了类型 ⇒ 到这儿只可能是 `true` / `false` / 缺键，

    resolve（引擎那条链已放行 `audio_paths`，但那要的是工作区路径，不在这条
    """
    if media_type == "image":
        return None
    new_round = payload.get("new_round")
    if new_round is True:
        return JSONResponse(
            status_code=409,
            content={
                "ok": False,
                "error": VIDEO_NEW_ROUND_ERROR_MESSAGE,
                "error_code": VIDEO_NEW_ROUND_NOT_SUPPORTED_USE_SYNC_CODE,
            },
        )
    audio_paths = body["referencePaths"].get("audio_paths")
    if audio_paths:
        return JSONResponse(
            status_code=400,
            content={
                "ok": False,
                "error": f"{INVALID_AUDIO_PATH_MESSAGE_PREFIX}{audio_paths[0]}",
                "error_code": INVALID_AUDIO_PATH_CODE,
            },
        )
    return None


def _build_submit_payload(
    body: Mapping[str, Any], *, media_type: str
) -> dict[str, Any]:
    """路由手上那五键 → 引擎的载荷（形状照执行器 `_run_generator_inner` 的两支）。

    `group_execution.py` 那两支是"画布节点 → 引擎载荷"的**既有判据**（`image` 一支、
    `video` 一支），提交口送的是同一批键 ⇒ 不发明第二套拼法：

      本仓只有一个执行者）；
    - `model_id` **恒带**（同步口那条本仓必填，形状闸已经保证非空）；
    - `prompt`：图片原样带（DTO 必填）；视频空串**省略**（执行器那句 `prompt || void 0`
      的 JS 真值语义）；
    - `params` 只在非空时带；四个参考桶**原样带走**——认哪个键是引擎那一层的事
      （四键里放行 `image_paths`／`video_paths`／`audio_paths`），在这一层悄悄丢掉就是"参考素材没了还不报错"。
    """
    payload: dict[str, Any] = {
        "backend": ENGINE_BACKEND,
        "model_id": body["modelId"],
    }
    prompt = body["prompt"]
    if media_type == "image":
        # 图片那条的 `prompt` 是 DTO 必填（`@IsString @IsNotEmpty`）⇒ 走到这儿一定是非空串。
        payload["prompt"] = prompt
    elif is_truthy(prompt):
        # 视频那条的可选 `prompt`：空串与缺键**都省略**（执行器那句 `prompt || void 0`）。
        payload["prompt"] = prompt
    params = body["params"]
    if params:
        payload["params"] = dict(params)
    for path_key, paths in body["referencePaths"].items():
        payload[path_key] = list(paths)
    return payload


# 长尾任务的**强引用**（与直跑口同一条口径：进程活着期间别让 GC 把没跑完的活收走）。
_SUBMIT_BACKGROUND_TASKS: Final[set[asyncio.Task[Any]]] = set()


def _start_submit_finish(
    *,
    engine: Any,
    payload: Mapping[str, Any],
    submission: Any,
    idempotency: IdempotencyContext | None = None,
) -> None:
    """开长尾（等出活／取货／回画布／账本收口）——**不 await**：请求到此为止。

    `mark_finish_active` 是进程内"这条长尾已经在跑"的记录：重放时靠它决定回
    `processing` 还是接回来；同一 task_id 不会起第二条长尾。

    ★ 与直跑口的 `_start_finish` **同形但不共用**：那一个的日志文案写的是
    「直跑口」（`workflow_run.py` 的那条是"跑工作流"那条口），借过来会让这条口的
    长尾事故在日志里报成另一条路由。共用的是**失败折 HTTP 那张表**
    """
    if idempotency is not None and not idempotency.store.mark_finish_active(
        submission.task_id
    ):
        logger.warning(
            "提交口：task_id=%s 的长尾已在跑——不重复开第二条", submission.task_id
        )
        return
    task = asyncio.create_task(
        _finish_submit_and_log(
            engine=engine,
            payload=payload,
            submission=submission,
            idempotency=idempotency,
        )
    )
    _SUBMIT_BACKGROUND_TASKS.add(task)
    task.add_done_callback(_SUBMIT_BACKGROUND_TASKS.discard)


async def _finish_submit_and_log(
    *,
    engine: Any,
    payload: Mapping[str, Any],
    submission: Any,
    idempotency: IdempotencyContext | None = None,
) -> None:
    """长尾：引擎的 `finish_workflow` ＋ **失败必须留痕**（禁止静默失败）。

    ★ 只收 `Exception`：`CancelledError`（进程退场）要照常往上走——它不是"这一步失败"。
    ★ 终态回写幂等台账（P1.1）：完成 ⇒ `completed`、失败 ⇒ `failed`；重放不再把
      失败任务钉成 `processing`。
    """
    try:
        try:
            result = await engine.finish_workflow(payload=payload, submission=submission)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — 长尾炸了只留痕：请求早就回了，没有第二张脸可改
            # 先记日志再回写台账：台账写盘是 await，进程/测试退场可能在它之前取消任务
            # ——现场必须先留痕（禁止静默失败优先于终态回写）。
            logger.error(
                "提交口：task_id=%s 的长尾炸了（产物可能没回画布，账本那条按「这个节点归我」留着）",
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
                "提交口：task_id=%s 的长尾回失败：%s（error_code=%r）——产物回画布那一跳没走完时，"
                "这条记录按引擎的留/清表处置",
                submission.task_id,
                result.get("error") if isinstance(result, Mapping) else result,
                result.get("error_code") if isinstance(result, Mapping) else None,
            )
    finally:
        if idempotency is not None:
            idempotency.store.mark_finish_done(submission.task_id)


def _submit_route_for_media_type(media_type: str) -> str:
    """提交口的幂等分段名：按**路由**分（图片/视频两条口不共享台账）。"""
    if media_type == "image":
        return GENERATE_IMAGE_SUBMIT_PATH
    if media_type == "video":
        return GENERATE_VIDEO_SUBMIT_PATH
    # 防御：`_handle_generate_submit` 只有两个调用点（上面两条路由），别让它静默落进
    # 一个不存在的分段——那会把两条口的键混进同一段。
    raise ValueError(f"未知的提交口 media_type：{media_type!r}")


def _submit_success_body(
    task_id: str, media_type: str, *, status: str = SUBMIT_STATUS_PROCESSING
) -> dict[str, Any]:
    """提交成功四键（`submitResponseForRecord` 的形状）——首发与幂等重放同一份。

    重放已完成的长尾时 `status` 用 `completed`（P1.1：不再把终态钉成 `processing`）。
    """
    return {
        "ok": True,
        "task_id": task_id,
        "status": status,
        "media_type": media_type,
    }


async def _handle_generate_submit(
    request: Request, *, media_type: str, dto_route: str
) -> Any:
    """两条提交口共用的那一段：闸 → 载荷 → `submit_workflow` → 立刻回 ＋ 长尾。


    1. **解析层**：JSON 解析（超限 413 / 坏 JSON 400）——同步口同一份实现；
       含 `count` 的域与"提交口那一格 409"（`COUNT_GATE_SUBMIT`）；
    4. **视频两条闸**：`new_round` 409 / 参考音频 400（`_video_submit_refusal`）；
    5. **幂等**：`Idempotency-Key`（缺省按 `route + 稳定入参 + payload_sha256`
       同键不同载荷 409 `IDEMPOTENCY_CONFLICT`；
    6. **发活 ＋ 记账**：`submit_workflow`——失败回表折 HTTP（与直跑口同一张表、
       **5xx/传输断折 502 `SUBMIT_STATUS_UNKNOWN`/`retryable=false`**）；
    7. **回 201 四键** ＋ 后台长尾。

    """
    payload, failure = await _parse_json_body(request)
    if failure is not None:
        return failure
    unknown = check_dto_gate(dto_route, payload)
    if unknown is not None:
        return _invalid_request(unknown)
    body, failure = _extract_generate_request(
        payload, media_type=media_type, count_gate=COUNT_GATE_SUBMIT
    )
    if failure is not None:
        return failure
    if body is None:  # 不可达：两个出口互斥（与兄弟路由同一条留着让类型闭合）
        return _invalid_request(BACKEND_REQUIRED_MESSAGE)
    refusal = _video_submit_refusal(body, payload, media_type=media_type)
    if refusal is not None:
        return refusal
    unconsumed = _unconsumed_fields(payload, SUBMIT_UNCONSUMED_GENERATE_FIELDS)
    if unconsumed:
        logger.warning(
            "[generate/%s/submit] 请求带了本链不消费的字段 %s——收下但不生效"
            "（与同步口同一份登记）",
            media_type,
            ", ".join(unconsumed),
        )
    try:
        engine = _submit_engine(request)
    except GenerateSubmitNotWiredError as error:
        logger.error("提交口：%s", error)
        return JSONResponse(
            status_code=503,
            content={"code": ENGINE_NOT_WIRED_CODE, "message": str(error)},
        )
    engine_payload = _build_submit_payload(body, media_type=media_type)
    #    都＝"没有落点"（引擎那一侧按同一条判据早退）。
    receipt_target = payload.get("replace_node_id")
    if isinstance(receipt_target, str) and receipt_target:
        engine_payload["replace_node_id"] = receipt_target
    try:
        store = get_submit_idempotency_store(request, engine)
        resolution = resolve_idempotency_key(
            request,
            route=_submit_route_for_media_type(media_type),
            stable_inputs=f"{media_type}\0{engine_payload.get('model_id')}",
            payload=engine_payload,
            # 参考路径的"工作区内绝对/相对"归一（引擎的 output_root 就是参考路径的根）。
            workspace_root=getattr(engine, "output_root", None),
        )
    except (InvalidIdempotencyKeyError, InvalidIdempotencyPayloadError) as error:
        logger.warning("提交口：幂等键/载荷不合规（%s）——按 400 处置", error)
        return invalid_idempotency_request_response(str(error))
    except SubmitIdempotencyStoreError as error:
        logger.error("提交口：提交幂等台账不可用：%s", error)
        return idempotency_store_unavailable_response()

    # 同键闸：并发同键双提交时，后到者等前一条落定，再按台账重放/报冲突。
    try:
        async with store.gate(resolution.storage_key):
            record = await store.lookup(resolution.storage_key)
            if record is not None and record.payload_sha256 != resolution.payload_sha256:
                logger.warning("提交口：同一个幂等键被复用到另一份载荷上——409")
                return idempotency_conflict_response()
            if record is not None:
                plan = await decide_replay(
                    store, record, resolution, engine.ledger, engine=engine
                )
                if plan.kind is ReplayKind.PROCESSING:
                    logger.info(
                        "提交口：同键同载荷命中在途记录（task_id=%s）——长尾已在跑",
                        plan.task_id,
                    )
                    return _submit_success_body(plan.task_id, media_type)
                if plan.kind is ReplayKind.COMPLETED:
                    logger.info(
                        "提交口：同键同载荷命中已完成记录（task_id=%s）", plan.task_id
                    )
                    return _submit_success_body(
                        plan.task_id, media_type, status=SUBMIT_STATUS_COMPLETED
                    )
                if plan.kind is ReplayKind.RECOVER:
                    # 账本里还在途、本进程没有长尾（重启/换实例）：用记录里的现场接回来。
                    logger.warning(
                        "提交口：task_id=%s 仍在途——按幂等记录恢复长尾", plan.task_id
                    )
                    recovered = WorkflowSubmission(
                        task_id=plan.task_id,
                        handle=LedgerHandle(
                            active_id=plan.active_id,
                            queue_id=plan.queue_id,
                            task_id=plan.task_id,
                        ),
                    )
                    _start_submit_finish(
                        engine=engine,
                        payload=plan.payload,
                        submission=recovered,
                        idempotency=IdempotencyContext(
                            store=store,
                            resolution=resolution,
                            payload=plan.payload,
                            media_type=plan.media_type or media_type,
                        ),
                    )
                    return _submit_success_body(plan.task_id, media_type)
                if plan.kind is ReplayKind.UNKNOWN:
                    logger.warning(
                        "提交口：同键记录判不了在途与否（task_id=%s）——按状态未知回",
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
                        "提交口：派生键记录已过重放窗口（%ss）——按新提交处理",
                        int(DERIVED_KEY_REPLAY_TTL_SECONDS),
                    )

            # 上下文挂在当前任务上：引擎在"注入后、预检/发活前"这个原子点把结局与
            # task_id 一起写下（路由的 per-key 闸罩住整个 await）。
            with idempotency_scope(
                IdempotencyContext(
                    store=store,
                    resolution=resolution,
                    payload=engine_payload,
                    media_type=media_type,
                )
            ) as idempotency:
                submission, engine_failure = await engine.submit_workflow(
                    engine_payload, media_type=media_type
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
                    payload=engine_payload,
                    media_type=media_type,
                    active_id=None if handle is None else handle.active_id,
                    queue_id=None if handle is None else handle.queue_id,
                )
            _start_submit_finish(
                engine=engine,
                payload=engine_payload,
                submission=submission,
                idempotency=idempotency,
            )
            return _submit_success_body(submission.task_id, media_type)
    except SubmitIdempotencyStoreError as error:
        logger.error("提交口：提交幂等台账不可用：%s", error)
        return idempotency_store_unavailable_response()


@router.post(GENERATE_IMAGE_SUBMIT_PATH, status_code=status.HTTP_201_CREATED)
async def generate_image_submit_route(request: Request) -> Any:
    """    本仓形态与逐格记录（不建画布占位卡／无 `cloud_status_polling` 两键／`backend` 归一）
    """
    return await _handle_generate_submit(
        request,
        media_type="image",
        dto_route=DTO_ROUTE_GENERATE_IMAGE,
    )


@router.post(GENERATE_VIDEO_SUBMIT_PATH, status_code=status.HTTP_201_CREATED)
async def generate_video_submit_route(request: Request) -> Any:
    """    （`new_round` ⇒ 409 `VIDEO_NEW_ROUND_NOT_SUPPORTED_USE_SYNC`；参考音频 ⇒ 400
    `prompt` 可选、`count` 域 1..4。

    ⚠️ `text_paths` / `audio_paths` 两格本仓链**收得下、跑不动**：`audio_paths` 上面那条
    参考音频闸就拦了（`INVALID_AUDIO_PATH`）；`text_paths` 载荷照原样带走（不许悄悄丢），
    引擎那一层只放行 `image_paths`／`video_paths`／`audio_paths` ⇒ 带了它会得到 400（`reference-paths-unsupported`）。
    """
    return await _handle_generate_submit(
        request,
        media_type="video",
        dto_route=DTO_ROUTE_GENERATE_VIDEO,
    )


# ════════════════════════════════════════════════════════════════════
# 配音两条· 生成语音（异步提交）／ 生成语音（同步）
# ════════════════════════════════════════════════════════════════════
#
# 不调 `rejectBatchShape`），**按体里的 `backend` 键分派**（`backends.get(req.backend)`
#
#   - ★ `backend:"auto"` 是**保留字**（MCP 官方支发它）：不算"未知后端"，而是
#     解析成**当前 env `TTS_PROVIDER`** 的那条轨（`resolve_tts_track`，与音色三条
#     同一个判据）。**绝不跨轨回退**：配置轨不可用就响亮失败（500 `SPEECH_UNAVAILABLE`）。
#     回体多一格 `backend_used`（实际生效的后端名）——新增键，旧字段不动。
#     ⚠️ **未知键那一格两条口不一样**：
#     **同步口**走 `route()` 的 else 支：**201** ＋
#     `{ok:false, error:'Backend "X" not registered', error_code:"client_error"}`
#     `_sync_unknown_backend_body` 同款形状）。
#   - ★ 两条口都**不建画布占位卡**、不做计费预检、不带 `cloud_status_polling` 两键
#   - ★ 提交口的 `task_id` 是**本地生成**的（`speech-<12hex>`）：合成在**后台任务**里真跑，
#     但 **任务查询口（`generation_task_query.py`）看不到它**（那一口只认引擎账本与
#     引擎落点）——要接得把 TTS 任务写进账本或给查询口加一张 TTS 任务表，
#     **本包未做，记录为残留**。

GENERATE_SPEECH_PATH: Final = "/api/generate/speech"
GENERATE_SPEECH_SUBMIT_PATH: Final = "/api/generate/speech/submit"

SPEECH_MEDIA_TYPE: Final = "speech"

SPEECH_DTO_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "backend",
        "model_id",
        "prompt",
        "display_prompt",
        "params",
        "source_node_id",
        "replace_node_id",
        "source_tool",
        "filename",
        "audio_paths",
        "image_paths",
        "text_paths",
    }
)

SPEECH_FIELD_CHECKS: Final = (
    ("backend", _KIND_STRING_REQUIRED),
    ("model_id", _KIND_STRING_OPTIONAL),
    ("prompt", _KIND_STRING_REQUIRED),
    ("display_prompt", _KIND_STRING_OPTIONAL),
    ("params", _KIND_PARAMS),
    ("source_node_id", _KIND_STRING_OPTIONAL),
    ("replace_node_id", _KIND_STRING_OPTIONAL),
    ("source_tool", _KIND_STRING_OPTIONAL),
    ("filename", _KIND_STRING_REQUIRED),
    ("audio_paths", _KIND_STRING_ARRAY),
    ("image_paths", _KIND_STRING_ARRAY),
    ("text_paths", _KIND_STRING_ARRAY),
)

# `source_node_id`/`replace_node_id` 建/换占位卡、`source_tool` 记来源、
# 三个路径数组走 `prepareGenerationReferences` 进参数——本仓这条链一个都没有）。
# 收下、**记 warning**，不静默丢（与图片/视频两条口同一条处置）。
SPEECH_UNCONSUMED_FIELDS: Final[tuple[str, ...]] = (
    "display_prompt",
    "source_node_id",
    "replace_node_id",
    "source_tool",
    "audio_paths",
    "image_paths",
    "text_paths",
)

# 同步口是 **201 ＋ 这个体**（码是**小写 `client_error`**，不是 `UNKNOWN_BACKEND`）。
SYNC_UNKNOWN_BACKEND_TEMPLATE: Final = 'Backend "{backend}" not registered'
SYNC_UNKNOWN_BACKEND_CODE: Final = "client_error"

# `SPEECH_FAILED_CODE` / `SPEECH_INTERNAL_ERROR_MESSAGE` 仅作历史码保留。
SPEECH_UNAVAILABLE_CODE: Final = "SPEECH_UNAVAILABLE"
SPEECH_TRACK_UNSUPPORTED_CODE: Final = "SPEECH_TRACK_UNSUPPORTED"
SPEECH_INVALID_CODE: Final = "SPEECH_INVALID"
SPEECH_FAILED_CODE: Final = "SPEECH_FAILED"

# - AUTH：云侧凭据问题（401/403）⇒ 502，**不回** 401/403（那会让调用方以为自己的登录失效）；
# - UNAVAILABLE（复用旧码）：429/5xx/传输层 ⇒ 503。
SPEECH_UPSTREAM_AUTH_CODE: Final = "SPEECH_UPSTREAM_AUTH"
SPEECH_UPSTREAM_REJECTED_CODE: Final = "SPEECH_UPSTREAM_REJECTED"

SPEECH_UPSTREAM_AUTH_MESSAGE: Final = (
    "语音服务鉴权失败：请检查 TTS 云凭据（MINIMAX_API_KEY 与网关 token）是否有效。"
)
SPEECH_UPSTREAM_INVALID_MESSAGE: Final = (
    "语音服务判为请求无效，请检查配音参数。"
)
SPEECH_UPSTREAM_REJECTED_MESSAGE: Final = (
    "语音服务拒绝了这次请求（内容或参数被服务判定为不可用）。"
)
SPEECH_UPSTREAM_UNAVAILABLE_MESSAGE: Final = "语音服务暂时不可用，请稍后重试。"
SPEECH_UPSTREAM_PARSE_MESSAGE: Final = "语音服务回执不可解析。"

SPEECH_INTERNAL_ERROR_MESSAGE: Final = "Internal server error"

SPEECH_SUBMIT_STATUS: Final = "processing"

SUBTITLE_FILE_SUFFIX: Final = "_subtitle.json"
_SUBTITLE_EXTENSION_RE: Final = re.compile(r"\.[^.]+$")

# 后台任务的**强引用**（同提交口的 `_SUBMIT_BACKGROUND_TASKS`）。
_SPEECH_BACKGROUND_TASKS: Final[set[asyncio.Task[Any]]] = set()

SPEECH_TASK_ID_PREFIX: Final = "speech-"
SPEECH_TASK_ID_LENGTH: Final = 12  # 与 `_random_id()` 同一形状（`uuid4()` 前 12 位）


def _speech_error_body(
    code: str,
    message: str,
    *,
    retryable: bool,
    upstream_status: int | None = None,
    upstream_code: str | None = None,
) -> dict[str, Any]:
    """语音失败体的**唯一形状**：`code → message → retryable → 可选两键`。

    `undefined` 的 JSON.stringify 语义，同 `response_body` 那几处）。
    """
    body: dict[str, Any] = {
        "code": code,
        "message": message,
        "retryable": retryable,
    }
    if upstream_status is not None:
        body["upstream_status"] = upstream_status
    if upstream_code is not None:
        body["upstream_code"] = upstream_code
    return body


# ── 状态码判别用的命名常量（工程规范第 1 条：函数体里不留裸状态码）──────────
# 单值优先取 `fastapi.status`；区间上下界与 starlette 缺名的 422 用模块常量。

_HTTP_SUCCESS_MIN: Final = status.HTTP_200_OK
_HTTP_SUCCESS_MAX: Final = status.HTTP_300_MULTIPLE_CHOICES - 1
_HTTP_CLIENT_ERROR_MIN: Final = status.HTTP_400_BAD_REQUEST
_HTTP_CLIENT_ERROR_MAX: Final = status.HTTP_500_INTERNAL_SERVER_ERROR - 1
_HTTP_SERVER_ERROR_MIN: Final = status.HTTP_500_INTERNAL_SERVER_ERROR
_HTTP_SERVER_ERROR_MAX: Final = 599  # RFC 9110 的 5xx 上界（starlette 无此名）
_HTTP_UNPROCESSABLE_CONTENT: Final = 422  # 旧 starlette 无 HTTP_422_UNPROCESSABLE_CONTENT


# ── 失败回体 `retryable` 的端点分档（定案）────────────
# 200＋2061 ⇒ false）；写口（clone/design/generate/speech[/submit]）**一律 false**——
# 429/5xx 也不诱导调用方重发，防双发/双计费。
RETRYABLE_POLICY_UPSTREAM: Final = "upstream"
RETRYABLE_POLICY_NEVER: Final = "never"
_RETRYABLE_POLICIES: Final = frozenset(
    {RETRYABLE_POLICY_UPSTREAM, RETRYABLE_POLICY_NEVER}
)


def _mapped_retryable(
    error: TtsUpstreamError, *, retryable_policy: str, fallback: bool
) -> bool:
    """    写口一律 `False`（防双发/双计费）；只读口采信适配器按官方码表/传输层给出的
    判断（`error.retryable`）。适配器没给判断（`None`，如旧口径）时回落到
    `fallback`——即状态表的旧值，只读口照旧。
    """
    if retryable_policy == RETRYABLE_POLICY_NEVER:
        return False
    if error.retryable is not None:
        return error.retryable
    return fallback


def _map_upstream_error(
    error: TtsUpstreamError,
    *,
    retryable_policy: str = RETRYABLE_POLICY_UPSTREAM,
) -> tuple[int, str, bool, str, int | None, str | None]:
    """`TtsUpstreamError` → `(HTTP, code, retryable, message, upstream_status, upstream_code)`。

    判据表（`retryable` 列**按端点分档**）：

    | 情境 | HTTP | code | retryable（只读口 / 写口） |
    |---|---|---|---|
    | 本地 4xx（429 除外） | 400 | `SPEECH_INVALID` | false / false |
    | 云 401/403 | 502 | `SPEECH_UPSTREAM_AUTH` | false / false |
    | 连接失败（传输层） | 503 | `SPEECH_UNAVAILABLE` | true / false |
    | 读超时（传输层） | 503 | `SPEECH_UNAVAILABLE` | false / false |
    | 其余 4xx | 400/502（参数类 400，其它 502） | 见上 | false / false |
    | 解析/缺键 | 502 | `SPEECH_UPSTREAM_REJECTED` | false / false |

    `stage` 只用于**分流**（本地/云/解析），不进出网体——它含部署诊断信息，
    对 agent 没有额外价值。
    """
    if retryable_policy not in _RETRYABLE_POLICIES:
        raise ValueError(
            f"未识别的 retryable 策略 {retryable_policy!r}；"
            f"可选值：{sorted(_RETRYABLE_POLICIES)}"
        )
    upstream_status = error.upstream_status
    stage = error.stage
    upstream_code = error.upstream_code
    human = sanitize_upstream_message(error.upstream_message or "")

    # 解析/缺键：2xx 也可能有它（回体不是 JSON / 缺 audio_url）——先于状态表判。
    if stage == STAGE_PARSE:
        return (
            status.HTTP_502_BAD_GATEWAY,
            SPEECH_UPSTREAM_REJECTED_CODE,
            _mapped_retryable(error, retryable_policy=retryable_policy, fallback=False),
            human or SPEECH_UPSTREAM_PARSE_MESSAGE,
            upstream_status,
            upstream_code,
        )

    if upstream_status is not None:
        # 401/403 **不回** 401/403：那会被调用方读成"我的会话失效"。
        # 只对云响应成立；本地 worker 的 401 按"本地 4xx"处理（它是本仓进程）。
        if stage == STAGE_CLOUD_RESPONSE and upstream_status in (
            status.HTTP_401_UNAUTHORIZED,
            status.HTTP_403_FORBIDDEN,
        ):
            return (
                status.HTTP_502_BAD_GATEWAY,
                SPEECH_UPSTREAM_AUTH_CODE,
                _mapped_retryable(
                    error, retryable_policy=retryable_policy, fallback=False
                ),
                SPEECH_UPSTREAM_AUTH_MESSAGE,
                upstream_status,
                upstream_code,
            )
        if (
            upstream_status == status.HTTP_429_TOO_MANY_REQUESTS
            or _HTTP_SERVER_ERROR_MIN <= upstream_status <= _HTTP_SERVER_ERROR_MAX
        ):
            return (
                status.HTTP_503_SERVICE_UNAVAILABLE,
                SPEECH_UNAVAILABLE_CODE,
                _mapped_retryable(error, retryable_policy=retryable_policy, fallback=True),
                human or SPEECH_UPSTREAM_UNAVAILABLE_MESSAGE,
                upstream_status,
                upstream_code,
            )
        # 云 200 ＋ 应用级 code：答复是 HTTP 成功、业务拒绝（2061 等）。
        if (
            stage == STAGE_CLOUD_RESPONSE
            and _HTTP_SUCCESS_MIN <= upstream_status <= _HTTP_SUCCESS_MAX
            and upstream_code is not None
        ):
            return (
                status.HTTP_502_BAD_GATEWAY,
                SPEECH_UPSTREAM_REJECTED_CODE,
                _mapped_retryable(
                    error, retryable_policy=retryable_policy, fallback=False
                ),
                human or SPEECH_UPSTREAM_REJECTED_MESSAGE,
                upstream_status,
                upstream_code,
            )
        if stage == STAGE_LOCAL_HTTP:
            # 本地轨：4xx 一律算"调用方请求不对"（429 已在上面被 503 接走）。
            if _HTTP_CLIENT_ERROR_MIN <= upstream_status <= _HTTP_CLIENT_ERROR_MAX:
                return (
                    status.HTTP_400_BAD_REQUEST,
                    SPEECH_INVALID_CODE,
                    False,
                    human or SPEECH_UPSTREAM_INVALID_MESSAGE,
                    upstream_status,
                    upstream_code,
                )
            # 本地 200 ＋ `ok:false`（服务自述失败）。
            return (
                status.HTTP_502_BAD_GATEWAY,
                SPEECH_UPSTREAM_REJECTED_CODE,
                False,
                human or SPEECH_UPSTREAM_REJECTED_MESSAGE,
                upstream_status,
                upstream_code,
            )
        if _HTTP_CLIENT_ERROR_MIN <= upstream_status <= _HTTP_CLIENT_ERROR_MAX:
            # 云参数类 4xx → 400；其它 4xx（端点/方法/冲突）→ 502。
            if upstream_status in (
                status.HTTP_400_BAD_REQUEST,
                _HTTP_UNPROCESSABLE_CONTENT,
            ):
                return (
                    status.HTTP_400_BAD_REQUEST,
                    SPEECH_INVALID_CODE,
                    False,
                    human or SPEECH_UPSTREAM_INVALID_MESSAGE,
                    upstream_status,
                    upstream_code,
                )
            return (
                status.HTTP_502_BAD_GATEWAY,
                SPEECH_UPSTREAM_REJECTED_CODE,
                False,
                human or SPEECH_UPSTREAM_REJECTED_MESSAGE,
                upstream_status,
                upstream_code,
            )
        return (
            status.HTTP_502_BAD_GATEWAY,
            SPEECH_UPSTREAM_REJECTED_CODE,
            False,
            human or SPEECH_UPSTREAM_REJECTED_MESSAGE,
            upstream_status,
            upstream_code,
        )

    # `retryable` 由适配器显式给（连接失败 true／读超时 false）；没给按最保守 false
    # （与 `workflow_run._FAILURE_TABLE` 的"未记录码一律 False"同一条规矩）。
    if stage is None:
        # 旧构造兼容：只有 `status_code` 一格可带。别让它掉进"一律 503"：
        # 4xx ⇒ 400（请求被拒），429/5xx ⇒ 503 可重试（缺省 502 也落在这一格），
        # 其余 ⇒ 502 拒绝。
        upstream_status = error.status_code
        if (
            upstream_status == status.HTTP_429_TOO_MANY_REQUESTS
            or _HTTP_SERVER_ERROR_MIN <= upstream_status <= _HTTP_SERVER_ERROR_MAX
        ):
            return (
                status.HTTP_503_SERVICE_UNAVAILABLE,
                SPEECH_UNAVAILABLE_CODE,
                _mapped_retryable(error, retryable_policy=retryable_policy, fallback=True),
                human or SPEECH_UPSTREAM_UNAVAILABLE_MESSAGE,
                None,
                upstream_code,
            )
        if upstream_status in (
            status.HTTP_401_UNAUTHORIZED,
            status.HTTP_403_FORBIDDEN,
        ):
            return (
                status.HTTP_502_BAD_GATEWAY,
                SPEECH_UPSTREAM_AUTH_CODE,
                False,
                SPEECH_UPSTREAM_AUTH_MESSAGE,
                None,
                upstream_code,
            )
        if _HTTP_CLIENT_ERROR_MIN <= upstream_status <= _HTTP_CLIENT_ERROR_MAX:
            return (
                status.HTTP_400_BAD_REQUEST,
                SPEECH_INVALID_CODE,
                False,
                human or SPEECH_UPSTREAM_INVALID_MESSAGE,
                None,
                upstream_code,
            )
        return (
            status.HTTP_502_BAD_GATEWAY,
            SPEECH_UPSTREAM_REJECTED_CODE,
            False,
            human or SPEECH_UPSTREAM_REJECTED_MESSAGE,
            None,
            upstream_code,
        )

    retryable = _mapped_retryable(
        error, retryable_policy=retryable_policy, fallback=False
    )
    return (
        status.HTTP_503_SERVICE_UNAVAILABLE,
        SPEECH_UNAVAILABLE_CODE,
        retryable,
        human or SPEECH_UPSTREAM_UNAVAILABLE_MESSAGE,
        None,
        upstream_code,
    )


def speech_error_response(
    error: BaseException,
    *,
    context: str,
    retryable_policy: str = RETRYABLE_POLICY_UPSTREAM,
) -> JSONResponse:
    """配音五条共用的错误面映射（音色三条那半边也 import 本文件）。

    ★ 为什么放在这个文件：五条路由分居两个 router（`generation.py` 两条、
    `voice_isolation.py` 三条），而"同一类失败 ⇒ 同一个码"这件事**只许有一处判据**
    （工程规范第 4 条）——跨 router 取件在本仓已有做法（`voice_isolation.py` 从
    `thumbnail.py` 取两个码）。

    的四格映射，**不再折成 500**。DTO 校验早退体（422/400 的 `{code, message}`）、
    `server/http_errors.py::error_response` 的兜底体**不在本笔范围**，它们不带
    `retryable`（本函数不碰共享件）。

    ★ `retryable` **按端点分档**（见 `RETRYABLE_POLICY_*`）。缺省是
    `RETRYABLE_POLICY_NEVER`——漏传会把 429/5xx 标成可重试，诱导双发/双计费。
    """
    if isinstance(error, TtsNotConfiguredError):
        logger.error("[%s] %s", context, error)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=_speech_error_body(
                SPEECH_UNAVAILABLE_CODE, str(error), retryable=False
            ),
        )
    if isinstance(error, TtsTrackUnsupportedError):
        logger.warning("[%s] %s", context, error)
        return JSONResponse(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            content=_speech_error_body(
                SPEECH_TRACK_UNSUPPORTED_CODE, str(error), retryable=False
            ),
        )
    if isinstance(error, TtsBadRequestError):
        logger.warning("[%s] %s", context, error)
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content=_speech_error_body(
                SPEECH_INVALID_CODE, str(error), retryable=False
            ),
        )
    if isinstance(error, TtsUpstreamError):
        (
            status_code,
            code,
            retryable,
            message,
            upstream_status,
            upstream_code,
        ) = _map_upstream_error(error, retryable_policy=retryable_policy)
        logger.error(
            "[%s] 语音服务失败：stage=%s status=%s code=%s retryable=%s",
            context,
            error.stage,
            upstream_status,
            upstream_code,
            retryable,
        )
        return JSONResponse(
            status_code=status_code,
            content=_speech_error_body(
                code,
                message,
                retryable=retryable,
                upstream_status=upstream_status,
                upstream_code=upstream_code,
            ),
        )
    return error_response(error, context=context)


def _speech_unknown_property(payload: Mapping[str, Any]) -> str | None:
    """未知键那一半——判据全借 `server.dto_whitelist` 公开件。

    ⚠️ 语音两条的 DTO **不在 `dto_whitelist` 的路由表里**（本包不许改那个共享件）
    ⇒ 走它那三个公开函数自己拼一遍（同 `voice_isolation.py` 的 `_unknown_property`）。
    """
    unknown = tuple(
        key
        for key in bucket_keys(payload)
        if key not in SPEECH_DTO_FIELDS and key not in PROTOTYPE_BLIND_KEYS
    )
    if not unknown:
        return None
    return report_unknown_dto_fields(unknown)


def _extract_speech_request(
    payload: Any,
) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    """语音两条的形状闸（照 `GenerateAudioDto` 的约束与**元数据次序**）。

    出参是**原样那几格**（键名＝DTO 键名）：`backend`／`model_id`／`prompt`／
    `params`／`filename`；其余收下的键由 `SPEECH_UNCONSUMED_FIELDS` 报日志。

    ⚠️ 与图片/视频那两条**不共用** `_extract_generate_request`：那一条的出参是
    "本仓消费的五键（含参考素材桶）"＋`count` 那道闸，语音这条**无 `count`**、
    """
    if not isinstance(payload, Mapping):
        return None, _invalid_request("backend should not be empty")
    consumed: dict[str, Any] = {}
    for key, kind in SPEECH_FIELD_CHECKS:
        value = payload.get(key)
        if kind == _KIND_STRING_REQUIRED:
            if value is None or value == "":
                return None, _invalid_request(f"{key} should not be empty")
            if not isinstance(value, str):
                return None, _invalid_request(f"{key} must be a string")
            consumed[key] = value
        elif kind == _KIND_STRING_OPTIONAL:
            if value is not None and not isinstance(value, str):
                return None, _invalid_request(f"{key} must be a string")
            consumed[key] = value
        elif kind == _KIND_PARAMS:
            if value is not None and not isinstance(value, dict):
                return None, _invalid_request("params must be an object")
            consumed[key] = value
        elif kind == _KIND_STRING_ARRAY:
            # 注册序：`IsOptional` → `IsString({each})` → `IsArray`（非数组报 `must be an array`）。
            if value is None:
                continue
            if not isinstance(value, list):
                return None, _invalid_request(f"{key} must be an array")
            if not all(isinstance(item, str) for item in value):
                return None, _invalid_request(f"each value in {key} must be a string")
        else:  # pragma: no cover —— 表里只有上面那几种
            raise AssertionError(f"unknown field kind: {kind}")
    return consumed, None


def _speech_params(body: Mapping[str, Any]) -> Mapping[str, Any]:
    params = body.get("params")
    return params if isinstance(params, Mapping) else {}


def _speech_string_param(params: Mapping[str, Any], key: str) -> str | None:
    """`params.<key> ?? …` 的那一格：`??` 只挡 `null`/缺键，**空串照收**。"""
    value = params.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        logger.warning("[generate/speech] params.%s 不是字符串（%r），按「没给」办", key, value)
        return None
    return value


def _speech_number_param(params: Mapping[str, Any], key: str) -> float | None:
    """_speech_number_param."""
    value = params.get(key)
    if value is None or value == "":
        return None
    number = parse_number(value)
    if number is None or not math.isfinite(number):
        logger.warning("[generate/speech] params.%s 不是有限数（%r），丢掉", key, value)
        return None
    return number


def _speech_json_param(params: Mapping[str, Any], key: str) -> Mapping[str, Any] | None:
    """_speech_json_param."""
    raw = params.get(key)
    if raw is None or raw == "":
        return None
    if not isinstance(raw, str):
        logger.warning("[generate/speech] params.%s 不是字符串（%r），丢掉", key, raw)
        return None
    try:
        parsed = json.loads(raw)
    except (ValueError, RecursionError) as error:
        logger.warning("[generate/speech] %s JSON parse failed, dropping: %s", key, error)
        return None
    if not isinstance(parsed, Mapping):
        logger.warning("[generate/speech] %s 不是对象（%r），丢掉", key, parsed)
        return None
    return parsed


def _build_tts_request(
    body: Mapping[str, Any], *, output_path: str, subtitle_path: str | None
) -> TtsRequest:
    """    ★ 解析摆在**路由层**（不是适配器）：两条轨要的是同一份解析结果，而"哪几格上线"
    是云轨的线形状（在 `canvas/tts_cloud.build_tts_body`）——分开才不会解析两遍。
    """
    params = _speech_params(body)
    model = _speech_string_param(params, "model_name")
    if model is None:
        model_id = body.get("model_id")
        model = model_id if isinstance(model_id, str) else None
    if model is None:
        model = DEFAULT_SPEECH_MODEL
    voice_id = _speech_string_param(params, "voice_id")
    if voice_id is None:
        voice_id = DEFAULT_VOICE_ID
    raw_speed = params.get("speed")
    speed = 1.0
    if raw_speed is not None:
        parsed_speed = parse_number(raw_speed)
        if parsed_speed is not None and math.isfinite(parsed_speed):
            speed = parsed_speed
        else:
            logger.warning(
                "[generate/speech] params.speed 不是有限数（%r），按 1 处理"
                "（NaN 是坏值；服务端会把它序列化成 null）",
                raw_speed,
            )
    language_boost = _speech_string_param(params, "language_boost")
    if language_boost is None:
        language_boost = "auto"
    emotion = _speech_string_param(params, "emotion")
    if emotion is not None and not is_truthy(emotion):
        emotion = None
    return TtsRequest(
        text=body.get("prompt") or "",
        voice_id=voice_id,
        model=model,
        output_path=output_path,
        speed=speed,
        language_boost=language_boost,
        emotion=emotion,
        vol=_speech_number_param(params, "vol"),
        pitch=_speech_number_param(params, "pitch"),
        pronunciation_dict=_speech_json_param(params, "pronunciation_dict"),
        voice_modify=_speech_json_param(params, "voice_modify"),
        subtitle_path=subtitle_path,
    )


def _speech_subtitle_path(output_path: str) -> str:
    """_speech_subtitle_path."""
    return _SUBTITLE_EXTENSION_RE.sub(SUBTITLE_FILE_SUFFIX, output_path)


def _speech_output_paths(body: Mapping[str, Any], workspace_dir: str) -> tuple[str, str]:
    output_path = os.fspath(
        generate_output_path(workspace_dir, "audio", body.get("filename"))
    )
    return output_path, _speech_subtitle_path(output_path)


async def _record_speech_asset(
    request: Request, *, relative_path: str, source_node_id: Any = None
) -> None:
    """_record_speech_asset."""
    service = _service(request)
    await MediaAssetRecorder(
        vault=service.vault,
        canvas_service=service,
        store=service.vault_store,
    ).record(relative_path=relative_path, source_node_id=source_node_id)


async def _speak_once(
    request: Request, *, body: Mapping[str, Any], track: str
) -> tuple[JSONResponse | None, dict[str, Any] | None]:
    """跑一趟合成并落盘 ＋ 入册。回 `(失败响应, 成功回体)`，两格恰有一个非空。

    同步口与提交口的**后台任务**共用这一段——两处各写一遍迟早漂。
    """
    service = _service(request)
    workspace_dir = os.fspath(service.workspace_dir)
    output_path, subtitle_path = _speech_output_paths(body, workspace_dir)
    tts_request = _build_tts_request(
        body, output_path=output_path, subtitle_path=subtitle_path
    )
    try:
        result = await resolve_tts_synthesizer(track).synthesize(tts_request)
    except TtsError as error:
        return (
            speech_error_response(
                error,
                context="generate/speech",
                retryable_policy=RETRYABLE_POLICY_NEVER,
            ),
            None,
        )
    relative_path = to_workspace_relative(workspace_dir, result.audio_path)
    await _record_speech_asset(
        request, relative_path=relative_path, source_node_id=body.get("source_node_id")
    )
    # `subtitle_path` 是 `undefined` 时**整个键不出现**（JSON.stringify 的语义）。
    response_body: dict[str, Any] = {
        "ok": True,
        "path": relative_path,
        "duration": result.duration,
    }
    if result.subtitle_path:
        response_body["subtitle_path"] = to_workspace_relative(
            workspace_dir, result.subtitle_path
        )
    # 实际生效的后端名（显式给的那一个，或 `auto` 解析出来的那一个）。
    # 放在旧四键之后——旧字段与键序一个字不动（新增键只往后加）。
    response_body["backend_used"] = backend_for_track(track)
    return None, response_body


def _speech_backend_track(body: Mapping[str, Any]) -> str | None:
    """体里的 `backend` → 轨名（不认识 ⇒ `None`）。**不替路由定 HTTP**——见下一条。

    ★ `auto` 是保留字 ⇒ 解析成**当前 `TTS_PROVIDER`** 的那条轨
    （`resolve_tts_track`，与音色三条同一判据）。env 值不认识 ⇒
    `TtsNotConfiguredError` 往上抛，由两条口各自翻成 500 `SPEECH_UNAVAILABLE`
    （**不跨轨回退**：配了云却缺凭据，也绝不悄悄走本地）。
    """
    backend = body.get("backend")
    if backend == BACKEND_AUTO:
        return resolve_tts_track()
    return speech_backend_track(backend)


def _submit_unknown_backend_response(backend: Any) -> JSONResponse:
    """    ⇒ **400** ＋ `{ok:false, error:"unknown backend: X", error_code:"UNKNOWN_BACKEND"}`。
    """
    return JSONResponse(
        status_code=400,
        content={
            "ok": False,
            "error": UNKNOWN_BACKEND_TEMPLATE.format(backend=backend),
            "error_code": UNKNOWN_BACKEND_CODE,
        },
    )


def _sync_unknown_backend_body(backend: Any) -> dict[str, Any]:
    """    ⇒ **不是 400**：同步口把那个对象**原样回出去**，而 POST 默认就是
    **201**；体是 `{ok:false, error:'Backend "X" not registered', error_code:"client_error"}`
    ——★ 码是**小写 `client_error`**，不是 `UNKNOWN_BACKEND`。

    ⚠️ 这一格后来**更正**过：两条口曾共用一份"未知键 ⇒ 400"，
    把同步口也折成了 400（见本文件模块头那一段的划线更正）。**两条口各有各的错误面，
    别统一**（同一条规矩的反面教材就是这里）。
    """
    return {
        "ok": False,
        "error": SYNC_UNKNOWN_BACKEND_TEMPLATE.format(backend=backend),
        "error_code": SYNC_UNKNOWN_BACKEND_CODE,
    }


def _log_speech_unconsumed(payload: Mapping[str, Any], *, context: str) -> None:
    unconsumed = [key for key in SPEECH_UNCONSUMED_FIELDS if key in payload]
    if unconsumed:
        logger.warning(
            "[%s] 请求带了本链不消费的字段 %s——收下但不生效（与 E-16/E-17 同一份登记）",
            context,
            ", ".join(unconsumed),
        )


async def _speech_body_or_error(
    request: Request, *, context: str
) -> tuple[Mapping[str, Any] | None, JSONResponse | None]:
    """_speech_body_or_error."""
    payload, failure = await _parse_json_body(request)
    if failure is not None:
        return None, failure
    unknown = _speech_unknown_property(payload) if isinstance(payload, Mapping) else None
    if unknown is not None:
        return None, _invalid_request(unknown)
    body, failure = _extract_speech_request(payload)
    if failure is not None:
        return None, failure
    if body is None:  # 不可达：两个出口互斥（与兄弟路由同一条留着让类型闭合）
        return None, _invalid_request("backend should not be empty")
    _log_speech_unconsumed(payload, context=context)
    return body, None


@router.post(GENERATE_SPEECH_PATH, status_code=status.HTTP_201_CREATED)
async def generate_speech_route(request: Request) -> Any:
    """    参考素材 → audio 占位卡 → `route(...)` → 后端 `generateAudio`）→ 云 TTS
    （`buildTTSBody` → `/api/v1/audio/tts`）→ `finalizeTTSResult` 落盘 →

    本仓形态：闸 → 按 `backend` 选轨 → 合成（适配器落盘）→ 入册 → 回那四键。
    占位卡／`metrics`／abort 三格没有对端（记录）。

    `generateService.route()` 的 else 支把 `{ok:false, error:'Backend "X" not registered',
    """
    body, failure = await _speech_body_or_error(request, context="generate/speech")
    if failure is not None:
        return failure
    if body is None:  # 不可达：两个出口互斥（与兄弟路由同一条留着让类型闭合）
        return _invalid_request("backend should not be empty")
    try:
        track = _speech_backend_track(body)
    except TtsNotConfiguredError as error:
        # `auto` 解析失败（env 不认识）⇒ 500 `SPEECH_UNAVAILABLE`，与音色三条同面。
        return speech_error_response(
            error,
            context="generate/speech",
            retryable_policy=RETRYABLE_POLICY_NEVER,
        )
    if track is None:
        return _sync_unknown_backend_body(body.get("backend"))
    failure, response_body = await _speak_once(request, body=body, track=track)
    if failure is not None:
        return failure
    return response_body


async def _finish_speech_submit(
    *, request: Request, body: Mapping[str, Any], track: str, task_id: str
) -> None:
    """提交口的长尾：真合成 ＋ 入册。**失败只留痕**（请求早就回了，没有第二张脸可改）。"""
    try:
        failure, _ = await _speak_once(request, body=body, track=track)
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 — 长尾炸了只留痕（禁止静默失败）
        logger.error("提交口：task_id=%s 的合成长尾炸了", task_id, exc_info=True)
        return
    if failure is not None:
        logger.error(
            "提交口：task_id=%s 的合成失败（HTTP %s，体 %s）",
            task_id,
            failure.status_code,
            bytes(failure.body).decode("utf-8", "replace"),
        )
        return
    logger.info("提交口：task_id=%s 合成完成并已入册", task_id)


@router.post(GENERATE_SPEECH_SUBMIT_PATH, status_code=status.HTTP_201_CREATED)
async def generate_speech_submit_route(request: Request) -> Any:
    """    `enrichFromHeaders`（session 头那半）→ 后端闸（未知 ⇒ 400 `UNKNOWN_BACKEND`；
    不支持异步 ⇒ 409 `BACKEND_NOT_ASYNC_CAPABLE`）→ 计费预检 → 建占位卡 →
    账本预检 → 发活 → 立刻回 `submitResponseForRecord`

    本仓形态：闸 → 选轨 → `ensure_ready`（凭据那一跳**同步**查，缺 ⇒ 500，别回一个
    假 `task_id`）→ 起后台合成 → 立刻回那四键。★ `task_id` 是**本地生成**的，
    任务查询口看不到它（记录为残留）。
    """
    body, failure = await _speech_body_or_error(
        request, context="generate/speech/submit"
    )
    if failure is not None:
        return failure
    if body is None:  # 不可达：两个出口互斥（与兄弟路由同一条留着让类型闭合）
        return _invalid_request("backend should not be empty")
    try:
        track = _speech_backend_track(body)
    except TtsNotConfiguredError as error:
        # `auto` 解析失败（env 不认识）⇒ 在回 `task_id` 之前响亮失败。
        return speech_error_response(
            error,
            context="generate/speech/submit",
            retryable_policy=RETRYABLE_POLICY_NEVER,
        )
    if track is None:
        return _submit_unknown_backend_response(body.get("backend"))
    try:
        synthesizer = resolve_tts_synthesizer(track)
    except TtsNotConfiguredError as error:
        return speech_error_response(
            error,
            context="generate/speech/submit",
            retryable_policy=RETRYABLE_POLICY_NEVER,
        )
    if not synthesizer.async_capable:
        return JSONResponse(
            status_code=409,
            content={
                "ok": False,
                "error": BACKEND_NOT_ASYNC_CAPABLE_TEMPLATE.format(
                    backend=body.get("backend")
                ),
                "error_code": BACKEND_NOT_ASYNC_CAPABLE_CODE,
            },
        )
    try:
        # ★ 凭据那一跳**同步**查（缺 ⇒ 500）：别先回一个 `task_id` 再在后台炸。
        await synthesizer.ensure_ready()
    except TtsError as error:
        return speech_error_response(
            error,
            context="generate/speech/submit",
            retryable_policy=RETRYABLE_POLICY_NEVER,
        )
    task_id = f"{SPEECH_TASK_ID_PREFIX}{str(uuid.uuid4())[:SPEECH_TASK_ID_LENGTH]}"
    task = asyncio.create_task(
        _finish_speech_submit(request=request, body=body, track=track, task_id=task_id)
    )
    _SPEECH_BACKGROUND_TASKS.add(task)
    task.add_done_callback(_SPEECH_BACKGROUND_TASKS.discard)
    return {
        "ok": True,
        "task_id": task_id,
        "status": SPEECH_SUBMIT_STATUS,
        "media_type": SPEECH_MEDIA_TYPE,
        # 实际生效的后端名（`auto` 解析后的那一个）；新增键往后加，旧四键不动。
        "backend_used": backend_for_track(track),
    }


__all__ = [
    "RETRYABLE_POLICY_NEVER",
    "RETRYABLE_POLICY_UPSTREAM",
    "router",
    "speech_error_response",
]
