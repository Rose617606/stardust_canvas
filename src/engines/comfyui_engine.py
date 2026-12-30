"""ComfyUI 生成引擎：提交、等待、取货与本地落盘。

本模块实现 GenerateEngine 边界：接收画布侧载荷，经工作流库注入参数，
调用 ComfyUI 客户端提交任务、等待结果、下载产物并写盘；可选调用注入的
materializer 回画布，并用可选账本记录在途状态。

本模块不负责队列、WebSocket、画布结构写操作与资产记录。
"""

from __future__ import annotations

import asyncio
import errno
import hashlib
import json
import logging
import os
import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol

import httpx

from canvas.media_editor import (
    MediaEditPreconditionError,
    precondition_from_submit,
)
from engines.canvas_materializer import CanvasMaterializer
from engines.comfyui_client import (
    HTTP_STATUS_REQUEST_TIMEOUT,
    HTTP_STATUS_SERVER_ERROR_MIN,
    ComfyUIClient,
    ComfyUIClientError,
    ComfyUIHTTPError,
    ComfyUITaskGoneError,
    ComfyUITimeoutError,
    GenerationState,
    OutputFile,
    SubmitResult,
)
from engines.generation_ledger import (
    DISPOSITION_CLOUD_TRANSIENT,
    DISPOSITION_LOCAL_TRANSIENT,
    DISPOSITION_SHUTDOWN,
    DISPOSITION_UNKNOWN_AFTER_SUBMIT,
    MEDIA_TYPE_AUDIO,
    MEDIA_TYPE_IMAGE,
    MEDIA_TYPE_VIDEO,
    RECOVERY_PHASE_CLOUD_PENDING,
    RECOVERY_PHASE_LOCAL_MATERIALIZATION_PENDING,
    TERMINAL_STATUS_FAILED,
    TERMINAL_STATUS_SUCCEEDED,
    GenerationLedger,
    LedgerHandle,
    RecoveryOutcome,
)
from engines.generation_shutdown import shutdown_requested
from engines.workflow_library import (
    WorkflowLibrary,
    WorkflowLibraryError,
    apply_random_seed,
)

logger = logging.getLogger(__name__)


# ── 载荷的键（形状照 `src/canvas/group_execution.py` 的 `CanvasGroupExecutor._run_generator_inner`）─────────────────────

# 本引擎只认这一个后端：不等于它就直接回失败，不许猜、不许改跑别的。
ENGINE_BACKEND: Final = "comfyui"
BACKEND_KEY: Final = "backend"
MODEL_ID_KEY: Final = "model_id"
PARAMS_KEY: Final = "params"
# ★ 一个词，两个用处，故意只定义一次：载荷里那格 `prompt`（画布上的提示词框）与交给
# 注入的**参数名** `prompt`（货单里要按这个名字声明落点）是同一个词——两处分头定义
# 迟早会漂，而漂了就是"提示词悄悄没进去"。出处：`src/canvas/group_execution.py` 的 `CanvasGroupExecutor._live_upstream_paths`／
# 见视频模型升级架构决策记录（Director 的提示词就是一格 `prompt`）。
PROMPT_KEY: Final = "prompt"
# 参考图 / 参考视频 / 参考音频 / 参考文本那四个键（即下面的 `REFERENCE_PATH_KEYS` 四元组）。
# ★ C1b 起**放行其中 `image_paths`**、F 本地件起**再放行 `video_paths`**、
# 音频件起**再放行 `audio_paths`**（常量与实现见文件末「参考素材」那一段）：
# 三个媒种共用同一个上传口——`upload_image` 打的是远端 `/upload/image`，multipart 字段名
# 就是 `FIELD_IMAGE`（`comfyui_client.py`）。`text_paths` 出现时**照旧回失败**，不是"照跑、只是不传"。
REFERENCE_PATH_KEYS: Final = ("image_paths", "video_paths", "audio_paths", "text_paths")

# 种子随机化的**判定与取值**在 `workflow_library.apply_random_seed`（与
# `canvas.media_editor_local` 共用同一套语义）；本层只负责在"本次提交"边界调它并留痕。

# ── 节点回执（`generationTaskReceipt`）：第二份任务定位 ───────────────────
# 落点：在途节点 id —— 执行器拼载荷时那一格 `"replace_node_id": node_id`
# （`group_execution.py` 的 `_run_generator_inner`）。取值格是
# `replace_node_id`；本仓今天没有 placeholder 那一格，
# 节点就是执行器给的那个。
RECEIPT_TARGET_KEY: Final = "replace_node_id"
# 可选携格：画布节点上的 attempt id（由 tracker 传）。
# 本仓画布卡今天还不写 attempt，但栅栏那一格必须能收到它——没有这一格，
# "节点换了新尝试、旧回执迟到"就只能靠 taskId 分辨。
RECEIPT_ATTEMPT_ID_KEY: Final = "generationAttemptId"
# 回执写口/清口在画布服务上的方法名（`Canvas.record/clear_generation_task_receipt`）。
# 走 `getattr` 而不是 import：引擎对画布服务只认"有这个口就行"（与 materializer 同一条口径）。
RECEIPT_RECORD_METHOD: Final = "record_generation_task_receipt"
RECEIPT_CLEAR_METHOD: Final = "clear_generation_task_receipt"


# ── 落点（实现约定 ）───────────────────────────────────────────

OUTPUT_ROOT_ENV_VAR: Final = "COMFYUI_OUTPUT_DIR"
DEFAULT_OUTPUT_ROOT_NAME: Final = "comfyui-output"
# 模板的两段目录（ 严格：`output_files/comfyui/…`）——它们**是模板的一部分**，
# 不是配置项：能配的是它们前面的"工作区根"（即上面两个环境常量）。
OUTPUT_TEMPLATE_DIR: Final = "output_files"
OUTPUT_TEMPLATE_SOURCE: Final = "comfyui"
# 只收服务端把 `type` 标成 `"output"` 的产物。
OUTPUT_TYPE_OUTPUT: Final = "output"
# 摘要取 SHA-256 十六进制串的前 12 个字符（见下面的 `DIGEST_LENGTH`）。
DIGEST_LENGTH: Final = 12
# key 用 NUL 连接。
NUL_CHARACTER: Final = "\0"
KEY_SEPARATOR: Final = NUL_CHARACTER
KEY_ENCODING: Final = "utf-8"
# 产物大小上限（256 MiB，见下面的 `MAX_OUTPUT_BYTES`）。
MAX_OUTPUT_BYTES: Final = 256 * 1024 * 1024
# 不能当路径一段的名字（`.` / `..` 的 `basename` 就等于自己，单靠 basename 判会放它们过去）。
UNSAFE_PATH_SEGMENTS: Final = frozenset({".", ".."})
PATH_SEPARATOR_CHARS: Final = ("/", "\\")


# ── 失败机器码（**诊断数据**，画布文案一律走 `error`）────────────────────

ERROR_CODE_INVALID_PAYLOAD: Final = "invalid-payload"
ERROR_CODE_UNSUPPORTED_BACKEND_PREFIX: Final = "unsupported-backend:"
ERROR_CODE_MODEL_ID_MISSING: Final = "model-id-missing"
# B2／aimdo：H3 已知大尺寸在 aimdo 下会 Fatal Aborted，提交前拦截而不是崩进程。
ERROR_CODE_H3_AIMDO_SIZE_UNSUPPORTED: Final = "h3-aimdo-size-unsupported"
H3_AIMDO_MODEL_IDS: Final = frozenset({"h3_t2v", "h3_r2v", "h3_lipsync"})
H3_AIMDO_BLOCK_DURATION_SEC: Final = 15.0
H3_AIMDO_BLOCK_MEGAPIXELS: Final = 1.0
# 参考素材路径这一格**用不了**：形态不认（不是路径数组 / 项不是非空字符串 / 不是工作区里的
# 文件）、或本文件**还没放行那个键**（四键里放行了 `image_paths`／`video_paths`／`audio_paths`）。
# 上传那一发失败是**另一格**（`ERROR_CODE_REFERENCE_UPLOAD`，定义在文件末那一段）。
ERROR_CODE_REFERENCE_PATHS: Final = "reference-paths-unsupported"
ERROR_CODE_WORKFLOW_UNUSABLE: Final = "workflow-unusable"
ERROR_CODE_SUBMIT_REJECTED: Final = "submit-rejected"
ERROR_CODE_SUBMIT_TRANSPORT: Final = "submit-transport-failed"
ERROR_CODE_BAD_PROMPT_ID: Final = "bad-prompt-id"
ERROR_CODE_EXECUTION_FAILED: Final = "execution-failed"
ERROR_CODE_WAIT_LOST_TRACK: Final = "wait-lost-track"
ERROR_CODE_OUTPUT_COLLISION: Final = "output-collision"
ERROR_CODE_OUTPUT_TOO_LARGE: Final = "output-too-large"
ERROR_CODE_DOWNLOAD_FAILED: Final = "download-failed"
ERROR_CODE_WRITE_FAILED: Final = "output-write-failed"
# 产物回画布那一跳失败（任务 4 第 3 段）：片子跑完、产物也落了，只是没回到画布上
# ——整件按失败回表（回落了但画布没变 ＝ 没干完）。
ERROR_CODE_CANVAS_WRITE_FAILED: Final = "canvas-write-failed"
# 账本预检没过（不许发活）：码叫 `RECORD_PREFLIGHT_FAILED`。
ERROR_CODE_RECORD_PREFLIGHT_FAILED: Final = "record-preflight-failed"
# 发活成功、账本却没记上，且**已经确认取消**：文案是 "generation could not be
# tracked locally; cloud cancellation was confirmed. Contact support before retrying"
# ——那一格没有给码，本码是本仓这一层用来判"哪一格"的诊断数据。
ERROR_CODE_RECORD_PERSIST_FAILED: Final = "record-persist-failed"

# 错误态取值（`error_status_from_presentation`（`group_execution.py`））。
PRESENTATION_STATUS_UNKNOWN: Final = "status_unknown"

# ★ 本地运行时"连不上"的那一族异常（与编辑链 `media_editor_local._call` 同一判据）。
# 命中它们 ⇒ 请求**没有到执行机**（不是"发出去没有不明"）：判 `runtime-not-running`，
# 不给 `status_unknown`。`ComfyUIClientError` 不在这一族里——那是"服务端回了话但不对"。
# `ConnectionError` 是内建异常（httpx 底层可能直接抛它），与三个 httpx 传输型并列。
CONNECTION_UNREACHABLE_ERRORS: Final = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.ProxyError,
    ConnectionError,
)


# 确定的终态失败（`failure_presentation: "terminal"`）
# ——它**不是**"状态未知"（画布那边按普通错误处置，不会说"系统不会自动重试"）。
PRESENTATION_TERMINAL: Final = "terminal"

# 等出活超时那一支给人看的文案——**严格沿用既有文案**（`lastError:
# "Timed out waiting for ComfyUI output"`）：实现优先，已定文案不改写。
# 本仓这句进 `_failure` 的 `error`（画布文案恒走它）；prompt_id / 轮询次数那些现场细节
# 由 `wait` 自己记进日志（`comfyui_client.py` 的 `wait` 里的 `logger.error`），不挤进这句。
TIMEOUT_LAST_ERROR: Final = "Timed out waiting for ComfyUI output"

# 任务在 `/history` 与 `/queue` 都查不到（外部终止 / ComfyUI 重启丢账）时
# 给人看的文案。**这是产品新立的退出条件**（连续查不到的判据）；
# 细节（prompt_id / 轮询次数）由 `wait` 记日志，不挤进这句。
TASK_GONE_LAST_ERROR: Final = (
    "生成任务已不在（可能被外部终止或 ComfyUI 重启），已停止等待；请重新生成。"
)

# 本地物化那一族的 errno（`LOCAL_MATERIALIZATION_ERROR_CODES`：
# EACCES/EBUSY/EIO/ENOSPC/EPERM/EROFS/EXDEV；那一套里还有个 `SQLITE_FULL`，是字符串码，
# 本仓没有 sqlite 那条路）。命中它们 ⇒ 判词 `local_transient`；判不出来的 errno 落
# `unknown_after_submit`。
LOCAL_MATERIALIZATION_ERRNOS: Final = frozenset(
    {
        errno.EACCES,
        errno.EBUSY,
        errno.EIO,
        errno.ENOSPC,
        errno.EPERM,
        errno.EROFS,
        errno.EXDEV,
    }
)


@dataclass(frozen=True)
class WorkflowSubmission:
    """提交成功返回的两格：task_id 与服务端句柄。"""

    task_id: str
    handle: LedgerHandle | None


@dataclass(frozen=True)
class _SubmitEnvelope:
    """提交前段的最小载荷视图：已校验的模型、提示词与参数。"""

    model_id: str
    prompt_present: bool
    prompt: Any
    raw_params: Mapping[str, Any]


class ComfyUIGenerateEngine:
    """GenerateEngine 的 ComfyUI 实现；三个媒种入口共用提交与收尾流程。

    客户端、工作流库与账本均为注入依赖；本模块不创建也不关闭它们。
    账本缺省为 None，表示不记录在途状态。
    """

    def __init__(
        self,
        library: WorkflowLibrary,
        client: ComfyUIClient,
        output_root: Path | str | None = None,
        materializer: CanvasMaterializer | None = None,
        ledger: GenerationLedger | None = None,
    ) -> None:
        self.library = library
        self.client = client
        # ★ `output_root` 是**工作区根**那一格（`storage.outputDir`，受限工作区时
        # `workspaceDir`），**不是** `output_files/comfyui` 那一格：
        # 模板从 `output_files/` 起五段逐段照旧，全挂在它下面。
        # （缺省也双写：`storage.outputDir` 缺省就是 `./output_files`，于是拼出
        # `…/output_files/output_files/comfyui/…`；本仓只是换了个根目录名。）
        self.output_root = _resolve_output_root(output_root)
        # ★ 产物回画布那一跳（任务 4 第 3 段）：**可选**协作件，默认 `None` ＝ 旧行为
        # （只落盘、不回画布）。与 `library` / `client` 同一条口径——它是**注入**的，
        # 本层不造也不管它的生命周期（它要 vault 与 canvas_service，都攥在上层手里）。
        self.materializer = materializer
        # ★ 生成账本（第 6 件第 3 段）：同上一条口径——注入、默认 `None` ＝ 不记账。
        self.ledger = ledger
        # ★ 易失的票：发活成功、账本却没记上、**取消也没确认**时把 taskId 留在这儿
        # （对应 `taskRegistry.register(submitted.taskId, session_id)` ＋
        # `retainVolatileRecord(record)`）。进程内才有，重启即失
        # ——"易失"就是这个意思：至少本进程活着期间别把这张票忘了。
        self.volatile_task_ids: set[str] = set()
        # ★ 正在本进程里跑长尾的 task（恢复编排的周期 tick 靠它挡"正常长尾还在跑、
        # 恢复又推一遍"）：submit 成功那一刻加入，finish 收尾（无论成败）移出。
        # 没有进程内 tick 时这一格天然不存在；本仓有了进程内 tick 就必须显式挡（进程内 tick 的判据）。
        self.in_process_task_ids: set[str] = set()
        # ★ 结果缓存（4-A）：A4 查询与恢复成功的加速件。与构造参数无关（构造签名被契约
        # 用例钉死）——由装配方 `app.py` 建好后挂上；缺省 `None` ＝ 旧行为。
        self.result_cache: Any | None = None

    # ── 三个入口（形状照 `src/canvas/group_execution.py` 的 `GenerateEngine`）─────────────────

    async def generate_image(self, payload: dict[str, Any]) -> dict[str, Any]:
        """画布上的 `image` 节点（"带视频/音频引用"那条路走 `generate_video`）。"""
        return await self._generate(payload, media_type=MEDIA_TYPE_IMAGE)

    async def generate_video(self, payload: dict[str, Any]) -> dict[str, Any]:
        """画布上的 `video` 节点，以及 image 带引用时改走的那条图生视频路。"""
        return await self._generate(payload, media_type=MEDIA_TYPE_VIDEO)

    async def generate_audio(self, payload: dict[str, Any]) -> dict[str, Any]:
        """画布上的 `audio` 节点。"""
        return await self._generate(payload, media_type=MEDIA_TYPE_AUDIO)

    # ── 五步流程 ────────────────────────────────────────────────────────

    async def _generate(
        self, payload: Mapping[str, Any], *, media_type: str
    ) -> dict[str, Any]:
        """五步流程（既定要求），**顺序不许换**。 本函数是**两段的组合**（切点在原来的 ／ 之间，见两份 docstring）： `submit_workflow`（步 1-3.5）＋ `finish_workflow`（步 4-5）——拆开是为了让 "提交即回"的那条口（A3 直跑口）能只等前半，而**行为一个字不变** （`tests/engines/test_comfyui_engine_submit_split.py` 的等价用例守着）。 每失败一步都**回失败形状**而不是甩异常：回表是画布认得的路（`outcome_from_result` 只读 `ok`），异常会走到另一条归一——同样合法，但本文件判得出是哪一步 出的错，就别把判词丢给上层。 `media_type` 由**入口**给（三个入口各认一个）：它在账本那条记录里是必填格，而 `_generate` 自己不按节点类型重新分类（同一个载荷可能从两个入口进来）。"""
        submission, failure = await self.submit_workflow(payload, media_type=media_type)
        if failure is not None:
            return failure
        return await self.finish_workflow(payload=payload, submission=submission)

    async def submit_workflow(
        self, payload: Mapping[str, Any], *, media_type: str
    ) -> tuple[WorkflowSubmission | None, dict[str, Any] | None]:
        """步 1-3.5：读载荷 → 读库/注入 → 预检/发活 → 记账。**不等出活、不取货。**

        回 `(提交结果, 失败回表)`，**两格恰有一个非空**：

        - 提交成功 ⇒ `(WorkflowSubmission(task_id, handle), None)`——`task_id` 就是云端
          `prompt_id`，且账本那条已经写下，调用方可以立刻用它查进度；
        - 任何一步失败 ⇒ `(None, 失败回表)`，回表带判词与 `error_code`，供上层折成 HTTP。

        提交点拆成四段：载荷校验、参数归并、工作流准备、发活与记录。后半（等出活 /
        取货 / 回画布 / 账本收口）是分钟级长尾，不在这里；参考素材也在前半，因为它是
        "提交什么"的一部分。
        """
        envelope, failure = self._read_submit_envelope(payload)
        if failure is not None:
            return None, failure
        assert envelope is not None

        params, failure = await self._resolve_submit_params(payload, envelope)
        if failure is not None:
            return None, failure
        assert params is not None

        injected, failure = await self._load_injected_workflow(
            model_id=envelope.model_id, params=params
        )
        if failure is not None:
            return None, failure
        assert injected is not None

        idempotency = current_submit_idempotency()
        if idempotency is not None:
            # 发活之前先写墓碑，盖住"submit 已发出、prompt_id 还没记下"的崩溃窗。
            await idempotency.record_pending()

        preflight_failure = await self._ledger_preflight_failure()
        if preflight_failure is not None:
            # 预检在发活之前 ⇒ 活没出门：不占幂等键，调用方可同键重试。
            if idempotency is not None:
                await idempotency.record_aborted()
            return None, preflight_failure

        submitted, failure = await self._dispatch_submit(
            model_id=envelope.model_id, injected=injected, idempotency=idempotency
        )
        if failure is not None:
            return None, failure
        assert submitted is not None

        prompt_id, failure = await self._accept_prompt_id(
            submitted.prompt_id, idempotency=idempotency
        )
        if failure is not None:
            return None, failure
        assert prompt_id is not None

        handle, failure = await self._register_submission(
            payload=payload,
            media_type=media_type,
            model_id=envelope.model_id,
            prompt_id=prompt_id,
            idempotency=idempotency,
        )
        if failure is not None:
            return None, failure
        return WorkflowSubmission(task_id=prompt_id, handle=handle), None

    @staticmethod
    def _read_submit_envelope(
        payload: Mapping[str, Any],
    ) -> tuple[_SubmitEnvelope | None, dict[str, Any] | None]:
        """第 1 步：校验外部载荷，收成四格（模型、提示词有无/值、参数）。"""
        if not isinstance(payload, Mapping):
            return None, _failure(
                f"生成载荷必须是对象，实际是 {type(payload).__name__}"
                "——载荷是外部输入，先校验再处理（工程规范底线第 6 条）",
                error_code=ERROR_CODE_INVALID_PAYLOAD,
            )
        backend = payload.get(BACKEND_KEY)
        if backend != ENGINE_BACKEND:
            return None, _failure(
                f"本引擎只跑 {ENGINE_BACKEND!r} 后端，这张载荷要的是 {_describe(backend)!r}"
                "——不许猜、不许默默改跑别的",
                error_code=f"{ERROR_CODE_UNSUPPORTED_BACKEND_PREFIX}{_describe(backend)}",
            )
        model_id = payload.get(MODEL_ID_KEY)
        if not isinstance(model_id, str) or not model_id:
            return None, _failure(
                f"载荷没给可用的 {MODEL_ID_KEY}（实际是 {model_id!r}）：它就是工作流库里的 id，"
                "认不出来就不能跑",
                error_code=ERROR_CODE_MODEL_ID_MISSING,
            )
        # 提示词在不在、是否空串，由调用方决定；本层照原样读，不做统一裁剪。
        prompt_present = PROMPT_KEY in payload
        prompt = payload.get(PROMPT_KEY)
        if prompt_present and not isinstance(prompt, str):
            return None, _failure(
                f"{PROMPT_KEY} 必须是字符串，实际是 {type(prompt).__name__}"
                "——提示词是给人看/给模型读的文本，不许 `str()` 一裹了事",
                error_code=ERROR_CODE_INVALID_PAYLOAD,
            )
        raw_params = payload.get(PARAMS_KEY)
        if raw_params is None:
            raw_params = {}
        if not isinstance(raw_params, Mapping):
            return None, _failure(
                f"{PARAMS_KEY} 必须是对象，实际是 {type(raw_params).__name__}"
                "（缺这格＝没有参数，但给了就不能是别的形状）",
                error_code=ERROR_CODE_INVALID_PAYLOAD,
            )
        return (
            _SubmitEnvelope(
                model_id=model_id,
                prompt_present=prompt_present,
                prompt=prompt,
                raw_params=raw_params,
            ),
            None,
        )

    async def _resolve_submit_params(
        self, payload: Mapping[str, Any], envelope: _SubmitEnvelope
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """参考素材先传远端，再并到载荷参数尾部；随后做 H3 尺寸闸与提示词归一。"""
        reference_params, reference_failure = await _reference_params(
            client=self.client, workspace_root=self.output_root, payload=payload
        )
        if reference_failure is not None:
            return None, reference_failure
        # 绑定值最后写：参考素材排在载荷自带参数之后，同一落点撞车时参考素材赢。
        params: dict[str, Any] = {**envelope.raw_params, **reference_params}
        aimdo_error = _h3_aimdo_size_error(envelope.model_id, params)
        if aimdo_error is not None:
            return None, _failure(
                aimdo_error, error_code=ERROR_CODE_H3_AIMDO_SIZE_UNSUPPORTED
            )
        if envelope.prompt_present:
            if PROMPT_KEY in params and params[PROMPT_KEY] != envelope.prompt:
                logger.warning(
                    "%s 有两个来源且不一致，以**载荷里那一格**（画布上的提示词）为准："
                    "params 里是 %r，载荷里是 %r——这一格差的是出片内容，不许静默取一个",
                    PROMPT_KEY,
                    params[PROMPT_KEY],
                    envelope.prompt,
                )
            params[PROMPT_KEY] = envelope.prompt
        return params, None

    async def _load_injected_workflow(
        self, *, model_id: str, params: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """第 2 步：读货单、补随机种子、补默认蒙版、按落点注入。"""
        try:
            workflow = self.library.load(model_id)
            # 未给种子的货单在注入前补一枚，这样这次提交的种子才会真正写进工作流。
            applied_seed = apply_random_seed(workflow, params)
            if applied_seed is not None:
                seed_name, seed = applied_seed
                logger.info(
                    "[engine] %s 未显式给种子，本次提交换随机 %s=%s",
                    workflow.workflow_id,
                    seed_name,
                    seed,
                )
            # ★ P-517：货单 params 声明 mask 落点而载荷没给 ⇒ 补全图白蒙版（Why 见 _default_mask_param）
            mask_failure = await _default_mask_param(client=self.client, workflow=workflow, params=params)
            if mask_failure is not None:
                return None, mask_failure
            # 空提示词且货单没有提示词落点时跳过注入：纯变换类工作流没有这个落点，
            # 带一个空串会被判成 workflow-unusable。判据是值是否空白，不是键在不在；
            # 非空值没有落点仍要响亮失败，不许静默丢弃。
            manifest_params = None if workflow.manifest is None else workflow.manifest.params
            prompt_text = params.get(PROMPT_KEY)
            if (
                isinstance(prompt_text, str)
                and (not prompt_text or prompt_text.isspace())
                and (manifest_params is None or PROMPT_KEY not in manifest_params)
            ):
                params.pop(PROMPT_KEY)
            injected = self.library.inject(workflow, params)
        except WorkflowLibraryError as exc:
            # 库的判词本来就是给人看的，原样带出去，避免在这一层丢掉落点信息。
            return None, _failure(
                f"工作流 {model_id!r} 读入/注入失败：{exc}",
                error_code=ERROR_CODE_WORKFLOW_UNUSABLE,
            )
        return injected, None

    async def _dispatch_submit(
        self,
        *,
        model_id: str,
        injected: Mapping[str, Any],
        idempotency: SubmitIdempotencySink | None,
    ) -> tuple[SubmitResult | None, dict[str, Any] | None]:
        """第 3 步：发活并解释回体；失败分支在这里把幂等台账一并收口。"""
        try:
            submitted = await self.client.submit(injected)
        except CONNECTION_UNREACHABLE_ERRORS as exc:
            # 连不上表示请求根本没到服务端 ⇒ 活没出门，重试安全。
            logger.error("发活前连不上本地运行时（%s）", type(exc).__name__, exc_info=True)
            if idempotency is not None:
                await idempotency.record_aborted()
            return None, _precondition_failure(
                MediaEditPreconditionError.runtime_not_running()
            )
        except (ComfyUIClientError, httpx.HTTPError) as exc:
            # 客户端判定的失败收在 ComfyUIClientError；传输层异常由 httpx 直接抛，
            # 两条都收，否则会穿到画布变成一句看不出所以然的话。
            if idempotency is not None:
                await idempotency.record_unknown()
            return None, _failure(
                f"发活失败：{exc}",
                error_code=ERROR_CODE_SUBMIT_TRANSPORT,
                presentation=_lost_track_presentation(exc),
            )
        if not submitted.ok:
            precondition = precondition_from_submit(
                submitted.error, submitted.node_errors
            )
            if precondition is not None:
                # 服务端明确没接活（校验没过）：与 submit-rejected 同样处理，不收键。
                if idempotency is not None:
                    await idempotency.record_rejected()
                return None, _precondition_failure(precondition)
            # 4xx（含 2xx 却没给 prompt_id）＝明确拒收；5xx / 408 ＝状态未知。
            submit_failure_code = _submit_failure_code(submitted.status_code)
            if idempotency is not None:
                if submit_failure_code == ERROR_CODE_SUBMIT_UNKNOWN:
                    await idempotency.record_unknown()
                else:
                    await idempotency.record_rejected()
            return None, _failure(
                _submit_error_text(
                    model_id=model_id,
                    submitted=submitted,
                    error_code=submit_failure_code,
                ),
                error_code=submit_failure_code,
                presentation=(
                    PRESENTATION_STATUS_UNKNOWN
                    if submit_failure_code == ERROR_CODE_SUBMIT_UNKNOWN
                    else None
                ),
            )
        if submitted.node_errors:
            precondition = precondition_from_submit(
                submitted.error, submitted.node_errors
            )
            if precondition is not None:
                if idempotency is not None:
                    await idempotency.record_rejected()
                return None, _precondition_failure(precondition)
            # 200 + prompt_id + 非空 node_errors 不是发活成功：ComfyUI 的 200 支表示
            # 至少一个输出仍成立，而本仓每条工作流只有一个输出；目标输出被校验拒绝
            # 时这张卡永远等不到产物。用真值判空，正常成功回体恒是空字典。
            if idempotency is not None:
                await idempotency.record_rejected()
            return None, _failure(
                _submit_error_text(
                    model_id=model_id,
                    submitted=SubmitResult(
                        ok=False,
                        prompt_id=submitted.prompt_id,
                        error=(
                            "服务端回了 2xx 并给出 prompt_id，但 node_errors 非空"
                            f"（prompt_id={submitted.prompt_id!r}）——提交的工作流没过"
                            "节点校验，本次不会产出可用结果"
                        ),
                        node_errors=submitted.node_errors,
                        status_code=submitted.status_code,
                    ),
                    error_code=ERROR_CODE_SUBMIT_REJECTED,
                ),
                error_code=ERROR_CODE_SUBMIT_REJECTED,
            )
        return submitted, None

    async def _accept_prompt_id(
        self,
        prompt_id: Any,
        *,
        idempotency: SubmitIdempotencySink | None,
    ) -> tuple[str | None, dict[str, Any] | None]:
        """发活成功后的 id 闸：非空字符串且能直接当目录名。"""
        if not isinstance(prompt_id, str) or not prompt_id:
            if idempotency is not None:
                await idempotency.record_unknown()
            return None, _failure(
                f"服务端回了发活成功，却没给可用的 prompt_id（{prompt_id!r}）"
                "——没有 id 就既等不到它、也取不回货（客户端契约本该挡住这一格，"
                "`comfyui_client.py:408-418`）",
                error_code=ERROR_CODE_BAD_PROMPT_ID,
            )
        if not _is_safe_prompt_id(prompt_id):
            if idempotency is not None:
                await idempotency.record_unknown()
            return None, _failure(
                f"服务端给的 prompt_id 不能当目录名用（{prompt_id!r}）：它直接进落点路径，"
                "带分隔符 / 写成 `..` 会把产物写到根外面"
                "（工程规范底线第 6 条）",
                error_code=ERROR_CODE_BAD_PROMPT_ID,
            )
        return prompt_id, None

    async def _register_submission(
        self,
        *,
        payload: Mapping[str, Any],
        media_type: str,
        model_id: str,
        prompt_id: str,
        idempotency: SubmitIdempotencySink | None,
    ) -> tuple[LedgerHandle | None, dict[str, Any] | None]:
        """拿到 task id 后按序写回执、账本、幂等台账。"""
        # 回执写在账本 upsert 之前，与任务启动回执的位次一致。
        self.in_process_task_ids.add(prompt_id)
        await self._record_task_receipt(
            payload=payload, task_id=prompt_id, media_type=media_type
        )

        handle = await self._begin_ledger(
            payload=payload, media_type=media_type, model_id=model_id, task_id=prompt_id
        )
        if handle is None and self.ledger is not None:
            # 云端已经在下活，本机却没有归属记录：先记录易失票，再试精确取消。
            untracked_failure = await self._resolve_untracked_task(prompt_id)
            if untracked_failure is not None:
                return None, untracked_failure

        if idempotency is not None:
            # 成功那一发：task_id 已拿到、账本那条也已写下，同一临界区落键。
            await idempotency.record_submitted(
                prompt_id,
                active_id=None if handle is None else handle.active_id,
                queue_id=None if handle is None else handle.queue_id,
            )
        return handle, None

    async def finish_workflow(
        self,
        *,
        payload: Mapping[str, Any],
        submission: WorkflowSubmission,
        recovery: bool = False,
    ) -> dict[str, Any]:
        """步 4-5：等出活 → 逐个取货落盘 →（可选）回画布 → 账本收口。回表。

        契约：`submission` 是 `submit_workflow` 交出来的成功那一支；`payload` 要与
        提交时同一份，它整份进产物回画布那一跳。长尾在这里：`client.wait` 等到云端
        收口才回（分钟级），所以"提交即回"的调用方会在后台任务里驱动本函数。

        `recovery=True` 时：恢复期超时仍是 `cloud_pending` 而不是运行期终态；成功先
        原子地写缓存、再清账；两路共用关停闸，本要清账而已请求关停时改留。
        """
        try:
            result, outcome = await self._await_and_collect(
                payload=payload, prompt_id=submission.task_id, recovery=recovery
            )
            self._cache_recovered_result(
                payload=payload,
                prompt_id=submission.task_id,
                result=result,
                recovery=recovery,
            )
            outcome = self._apply_shutdown_gate(result, outcome)
            await self._settle_ledger(submission.handle, outcome, result=result)
            # 回执只在成功且非关停终态清；失败/取消保留，作为冷加载链重建账本的线索。
            if self._should_clear_task_receipt(result, outcome):
                await self._clear_task_receipt(
                    payload=payload, task_id=submission.task_id
                )
            return result
        finally:
            # 长尾结束（成功/失败/取消）⇒ 本进程不再拥有这张票（CancelledError 也走这里）。
            self.in_process_task_ids.discard(submission.task_id)

    def _cache_recovered_result(
        self,
        *,
        payload: Mapping[str, Any],
        prompt_id: str,
        result: Mapping[str, Any],
        recovery: bool,
    ) -> None:
        """恢复成功时先写缓存、再清账：清账之后仍能从缓存答 succeeded。"""
        if not recovery or result.get("ok") is not True:
            return
        self._attach_result_cache(
            payload=payload,
            prompt_id=prompt_id,
            outputs=[str(path) for path in result.get("outputs") or []],
        )

    @staticmethod
    def _should_clear_task_receipt(
        result: Mapping[str, Any], outcome: RecoveryOutcome
    ) -> bool:
        """成功且非关停终态才清回执；关停那轮留作重启后的第二份定位。"""
        return (
            result.get("ok") is True
            and outcome.failure_disposition != DISPOSITION_SHUTDOWN
        )

    def _apply_shutdown_gate(
        self, result: Mapping[str, Any], outcome: RecoveryOutcome
    ) -> RecoveryOutcome:
        """关停闸：本要清账、而进程已在关停时改为保留记录。"""
        if outcome.keep_record or not shutdown_requested():
            return outcome
        # 两支分开写（不是三元表达式）：`tests/server/test_generation_task_query_routes.py`
        # 的结构哨兵把 `recovery_phase=` 右边**只能**是那三格白名单常量名——它守的是
        # "相位不许来自别处"。这里照办，语义就是
        # `result.ok ? "local_materialization_pending" : "cloud_pending"`。
        if result.get("ok") is True:
            return RecoveryOutcome(
                keep_record=True,
                recovery_phase=RECOVERY_PHASE_LOCAL_MATERIALIZATION_PENDING,
                failure_disposition=DISPOSITION_SHUTDOWN,
            )
        return RecoveryOutcome(
            keep_record=True,
            recovery_phase=RECOVERY_PHASE_CLOUD_PENDING,
            failure_disposition=DISPOSITION_SHUTDOWN,
        )

    def _attach_result_cache(
        self, *, payload: Mapping[str, Any], prompt_id: str, outputs: list[str]
    ) -> None:
        """恢复成功后写结果缓存；失败只留痕，不影响成功落点。"""
        cache = self.result_cache
        if cache is None:
            return
        from canvas.generation_result_cache import (
            CACHE_KIND_GENERATE,
            CACHE_MEDIA_TYPE_UNKNOWN,
            CACHE_SOURCE_UNKNOWN,
            CACHE_STATUS_SUCCEEDED,
        )

        body = {
            "result": {"ok": True, "prompt_id": prompt_id, "outputs": list(outputs)},
            "asset": {"path": outputs[0] if outputs else "", "paths": list(outputs)},
        }
        media_type = CACHE_MEDIA_TYPE_UNKNOWN
        for suffix, candidate in (
            (".png", MEDIA_TYPE_IMAGE),
            (".jpg", MEDIA_TYPE_IMAGE),
            (".jpeg", MEDIA_TYPE_IMAGE),
            (".webp", MEDIA_TYPE_IMAGE),
            (".mp4", MEDIA_TYPE_VIDEO),
            (".webm", MEDIA_TYPE_VIDEO),
            (".mp3", MEDIA_TYPE_AUDIO),
            (".wav", MEDIA_TYPE_AUDIO),
            (".m4a", MEDIA_TYPE_AUDIO),
        ):
            if any(output.lower().endswith(suffix) for output in outputs):
                media_type = candidate
                break
        try:
            cache.attach(
                cache_key=prompt_id,
                kind=CACHE_KIND_GENERATE,
                source=CACHE_SOURCE_UNKNOWN,
                media_type=media_type,
                status=CACHE_STATUS_SUCCEEDED,
                request=dict(payload),
                response=body,
            )
        except Exception:  # noqa: BLE001 —— 缓存是加速件，不改这次生成的结局
            logger.exception("恢复写结果缓存失败（task=%s）——落点仍能回答", prompt_id)

    async def _await_and_collect(
        self, *, payload: Mapping[str, Any], prompt_id: str, recovery: bool = False
    ) -> tuple[dict[str, Any], RecoveryOutcome]:
        """等出活、逐个取货落盘，并按需回画布。

        返回 (回表, 账本终态判词)；调用方按判词决定保留还是清除记录。
        """
        # ── 第 4 步：等出活 ─────────────────────────────────────────────
        try:
            polled = await self.client.wait(prompt_id)
        except ComfyUITimeoutError:
            if recovery:
                # ★ 恢复期超时 ≠ 运行期终态（恢复期的约定）：恢复那一跳本来就是在"上次没走完"
                # 的记录上继续查，等到窗口头并不意味着云端停了——恢复的 catch 一切落
                # `cloud_transient`，这里同样留 `cloud_pending`。
                return (
                    _failure(TIMEOUT_LAST_ERROR, presentation=PRESENTATION_TERMINAL),
                    _keep_cloud_pending(
                        disposition=DISPOSITION_CLOUD_TRANSIENT,
                        error_code=ERROR_CODE_WAIT_LOST_TRACK,
                    ),
                )
            # ★ 等待窗口到点 ⇒ **终态失败**（「任务年龄到上限」那一支：
            # 写 `state: "failed"` ＋ `lastError: "Timed out waiting
            # for ComfyUI output"`，**不写 `lastErrorCode`**、不落任何产物）。
            # ⇒ 判词三格：①回表给普通错误（`presentation` 是 `terminal`，不是
            # `status_unknown`——后者的画布文案是"系统不会自动重试"，而这一格重试权在人手里）；
            # ②`error_code` 不带（这一支没有码；`wait-lost-track` 那句判词也不对，
            # 线索没丢，是等到头了）；③账本按 `terminal` 那一族**清**（`_OUTCOME_CLEAR`）
            # ——不许留在 `cloud_pending`：恢复编排只接"可能还在跑"的相位，这一格已经
            # 判清（等到头＝终态），留账只会让记录永远答"还在跑"
            # （类 docstring 的特殊处理记录与 `generation_ledger.py` 的同一句）。
            # ★ 回表那句话**采用既定文案**（`TIMEOUT_LAST_ERROR`）：
            # 实现优先，文案不改写——`exc` 里那点现场细节（prompt_id / 轮询次数）
            # 不挤进画布文案，`wait` 已经把它们记进日志（`comfyui_client.py` 的 `wait` 里的 `logger.error`）。
            return (
                _failure(TIMEOUT_LAST_ERROR, presentation=PRESENTATION_TERMINAL),
                _OUTCOME_CLEAR,
            )
        except ComfyUITaskGoneError:
            # ★ 任务**已不在**（`/history` 与 `/queue` 连续查不到）⇒ 终态失败、
            # 账本清掉。Why 不学"恢复期超时留 cloud_pending"：那一格还可能重连上；
            # 这一格是**两边都没有**，重试也等不回来，留着只会让记录永远答"还在跑"
            # ——正是这个形状（前端/状态口一直看到 running）。
            # presentation 给 terminal（普通错误，不说"系统不会自动重试"）：重试权在人手里，
            # 与超时那一支同一口径。error_code 不带：这一格没有诊断码，文案恒走 error。
            return (
                _failure(TASK_GONE_LAST_ERROR, presentation=PRESENTATION_TERMINAL),
                _OUTCOME_CLEAR,
            )
        except (ComfyUIClientError, httpx.HTTPError) as exc:
            # ★ 走到这里**作业已经进队列了**：传输错 / 5xx / 4xx 都只是"本仓丢了它的线索"
            # ——判不了它还在跑还是已经出片 ⇒ 状态未知。
            # （超时不走这一格：它在上一支按终态收口。）
            return (
                _failure(
                    f"等出活时断了线索（prompt_id={prompt_id}）：{exc}",
                    error_code=ERROR_CODE_WAIT_LOST_TRACK,
                    presentation=_lost_track_presentation(exc),
                ),
                # 表：`cloud_transient || unknown_after_submit`
                # ⇒ 留、相位 `cloud_pending`、判词**照原样带下去**（传输类落
                # `cloud_transient`，判不出类别的传输错落 `unknown_after_submit`）。
                _keep_cloud_pending(
                    disposition=(
                        DISPOSITION_CLOUD_TRANSIENT
                        if _is_cloud_transient(exc)
                        else DISPOSITION_UNKNOWN_AFTER_SUBMIT
                    ),
                    error_code=ERROR_CODE_WAIT_LOST_TRACK,
                ),
            )
        if polled.state is GenerationState.FAILED:
            # 服务端给了终态判词 ⇒ 确定失败，不是"状态未知"。
            # 失败文案取服务端的判词。
            # 但也不许悄悄不提（`PollResult` 的 docstring 提醒过任何状态都可能带产物，
            # 见 `comfyui_client.py`），所以在文案里点名有几份没取。
            unfinished = len(polled.outputs)
            extra = (
                f"；它带回的 {unfinished} 份已落盘产物按本件流程不取"
                if unfinished
                else ""
            )
            return (
                _failure(
                    f"云端跑挂了（prompt_id={prompt_id}）：{polled.error or '服务端没给原因'}{extra}",
                    error_code=ERROR_CODE_EXECUTION_FAILED,
                ),
                # 服务端给了终态判词 ⇒ 判得清 ⇒ 清（表里 `terminal` 那一族）。
                _OUTCOME_CLEAR,
            )
        if polled.state is not GenerationState.DONE:
            # 防御性：`wait` 按契约只在 DONE / FAILED 收口（`comfyui_client.py`；
            # 另有两条异常出口：超时与"任务已不在"）。
            # 真回了别的状态就不许往下走——往下走＝拿一个没跑完的东西当成品。
            # ★ 账本那一侧照"判得清的终态"处置（清掉）：服务端回了个契约外的状态，
            # 这次调用到此为止（判分器分不出这一格，见类 docstring 的特殊处理记录）。
            return (
                _failure(
                    f"等出活回了契约外的状态 {polled.state!r}（只在 DONE / FAILED 收口，"
                    "`comfyui_client.py:488-633`）——不许拿没跑完的东西当成品",
                    error_code=ERROR_CODE_EXECUTION_FAILED,
                ),
                _OUTCOME_CLEAR,
            )

        # ── 第 5 步：逐个取货落盘 ───────────────────────────────────────
        # ⚠ 这里是**循环内 I/O**，而且是有意的：实现约定的措辞"逐个产物循环，
        # 注意：这里有循环内 I/O"——`/view` 一次只取一个文件，没有批量口子，
        # 工程规范第 8 条在这一格没有可批的对象（逐个是接口决定的，不是偷懒）。
        landed: list[Path] = []
        by_target: dict[Path, OutputFile] = {}
        for file in polled.outputs:
            if file.type != OUTPUT_TYPE_OUTPUT:
                # 实现约定 第一句：只收 `type` 为 `"output"` 的产物（预览那种 `temp` 不收）。
                # 跳过**要留痕**（禁止静默失败）——用 info：这是常态，不是事故。
                logger.info(
                    "产物 %r 的 type=%r 不是 %r，跳过（只收 output 类型）",
                    file.filename,
                    file.type,
                    OUTPUT_TYPE_OUTPUT,
                )
                continue
            if not _is_safe_filename(file.filename):
                logger.warning(
                    "产物文件名不安全，跳过不落盘：%r（"
                    "文件名要能直接当落点的最后一段）",
                    file.filename,
                )
                continue
            if not _is_safe_subfolder(file.subfolder):
                # 实现约定 第三句：`isSafeSubfolder`（每段非空、非 `.`、非 `..`）。
                # ★ 子目录**不进落点路径**（落点模板里没有它，它只喂 key 的第二格），
                # 所以这一条不是防穿越：整条不收的产物，本仓也不收。
                logger.warning(
                    "产物子目录不安全，跳过不落盘：%r（"
                    "子目录每段都得非空、非 `.`、非 `..`）",
                    file.subfolder,
                )
                continue
            target = self._output_target(prompt_id, file)
            previous = by_target.get(target)
            if previous is not None:
                # ★ 只有 key **五格全同**时才会走到这儿＝ 服务端把同一份产物列了两遍。
                # 若按产物 key 是否已在已物化清单里判断 ⇒ **跳过**
                # ——那是"续跑不重复取同一个 key"的账本记忆；
                # 本文件没有 receipt 账本，同一次运行里出现重复条目属于异常 ⇒ **回失败**
                # （**记录在案的特殊处理**）：盖掉先落的那份是静默丢产物，而"重复"这件事本身
                # 更可能是服务端出了问题，值得让人看一眼。
                return (
                    _failure(
                        f"两条产物撞到同一个落点 {target} 上：{previous.filename!r} 与 "
                        f"{file.filename!r}——它俩的 key 五格全同（node_id / 类别 / 子目录 / 文件名），"
                        "服务端把同一份产物列了两遍；本件没有 receipt 账本可去重，"
                        "不许把先落的那份盖掉（同一 key 重复出现属异常，本件按失败处理）",
                        error_code=ERROR_CODE_OUTPUT_COLLISION,
                    ),
                    # 本仓这一格是**有意加严**的判词（不报错会静默丢产物）⇒ 按"判得清的终态"清。
                    _OUTCOME_CLEAR,
                )
            try:
                data = await self.client.download(file)
            except (ComfyUIClientError, httpx.HTTPError) as exc:
                # ★ 片子已经跑完（服务端到了终态），失败的只是搬运 ⇒ **不给** status_unknown：
                # "为避免重复生成，系统不会自动重试"那句文案在这一格是错的话。
                return (
                    _failure(
                        f"取货失败（filename={file.filename}，prompt_id={prompt_id}）：{exc}"
                        f"；本次已落盘 {len(landed)} 份（保留不删——落了就记上、"
                        "下次续传）",
                        error_code=ERROR_CODE_DOWNLOAD_FAILED,
                    ),
                    # ★ 取货是网络那一跳 ⇒ 归"云端成了、本地没落地"那一族 ⇒ **留**；
                    # 相位按错因走判分器：超时/传输类
                    # `cloud_transient`，判不出类别的仍留 `unknown_after_submit`
                    # ——两者在表里都是 那一行（相位 `cloud_pending`）。
                    _keep_cloud_pending(
                        disposition=(
                            DISPOSITION_CLOUD_TRANSIENT
                            if _is_cloud_transient(exc)
                            else DISPOSITION_UNKNOWN_AFTER_SUBMIT
                        ),
                        error_code=ERROR_CODE_DOWNLOAD_FAILED,
                    ),
                )
            if len(data) > MAX_OUTPUT_BYTES:
                # 实现约定 ：先看 `content-length` 再看实体长度；本仓客户端只交出
                # 字节（`download` 回 `bytes`），所以这一判在**下载之后、写盘之前**——
                # 闸还在，只是晚了半步（这里按"写盘前拦"实现）。
                return (
                    _failure(
                        f"产物 {file.filename!r} 有 {len(data)} 字节，超过上限 {MAX_OUTPUT_BYTES} 字节"
                        "——不落盘",
                        error_code=ERROR_CODE_OUTPUT_TOO_LARGE,
                    ),
                    _OUTCOME_CLEAR,
                )
            try:
                # 写盘是**阻塞** I/O：丢线程池，别堵住事件循环（写法照客户端读文件那处）。
                await asyncio.to_thread(_write_bytes, target, data)
            except OSError as exc:
                return (
                    _failure(
                        f"产物 {file.filename!r} 写盘失败（落点 {target}）：{exc}",
                        error_code=ERROR_CODE_WRITE_FAILED,
                    ),
                    # ★ 写盘也是"本地没落地"那一族 ⇒ 留；相位按 errno 分两格（见那个函数）。
                    _write_failure_outcome(exc),
                )
            landed.append(target)
            by_target[target] = file

        # 成功形状：`group_execution.outcome_from_result` **只读 `ok`**，
        # `prompt_id` / `outputs` 是给下一件的——多带无害。
        # ★ 这份清单**只建一次**：交出去的与回给上层的必须是**同一个对象**（任务约定 ）
        # ——两份拷贝迟早分岔，而分岔的表现是"画布上少一个节点"。
        outputs = [str(path) for path in landed]
        if self.materializer is not None:
            try:
                await self.materializer.materialize(
                    payload=payload, prompt_id=prompt_id, outputs=outputs
                )
            except Exception as exc:
                # ★ 整件按失败回表（任务约定 ）：产物落了、画布没变 ＝ **没干完**。
                # 演了成功就等于告诉画布"东西在这儿"，而画布上什么都没有。
                # ★ 只收 `Exception`、不碰 `BaseException`：`CancelledError` 那条路要照常往上走
                # ——取消不是"这一步失败"，把它折成失败回表会让上层以为还能接着读结果。
                return (
                    _failure(
                        f"产物回画布失败（prompt_id={prompt_id}）：{exc}"
                        f"；本次已落盘 {len(landed)} 份（保留不删——落了就记上、"
                        "下次续传）；画布没变，这一件算没干完",
                        error_code=ERROR_CODE_CANVAS_WRITE_FAILED,
                    ),
                    # ★★ 这一格的钉子：云端**成了**（`result.ok`）、
                    # `recordAsset` 没记上 ⇒ `recoveryPhase: "local_materialization_pending"`
                    # ＋ `lastFailureDisposition: "local_transient"` ＋ `lastErrorCode`。
                    # 表的同一格：`result.ok || local_transient`。
                    _keep_local_materialization(error_code=ERROR_CODE_CANVAS_WRITE_FAILED),
                )
        return (
            {
                "ok": True,
                "prompt_id": prompt_id,
                "outputs": outputs,
            },
            # 干完了（`result.ok && assetRecorded` ⇒ `keepRecord: false`，`complete`）。
            _OUTCOME_CLEAR,
        )

    # ── 账本四处（预检 / 写 / 取消 / 收口；见类 docstring）───────────────

    async def _ledger_preflight_failure(self) -> dict[str, Any] | None:
        """发活前的账本预检；不通过时返回失败回表，None 表示放行。"""
        if self.ledger is None:
            return None
        try:
            await self.ledger.assert_ready_for_submit()
        except Exception as exc:  # noqa: BLE001 —— 预检自身出岔子也不许发活（fail-closed）
            return _failure(
                f"生成账本预检没过，**不发活**（Active generation ledger state is "
                f"unknown; refusing cloud submit）：{exc}",
                error_code=ERROR_CODE_RECORD_PREFLIGHT_FAILED,
                presentation=PRESENTATION_TERMINAL,
            )
        return None

    async def _begin_ledger(
        self,
        *,
        payload: Mapping[str, Any],
        media_type: str,
        model_id: str,
        task_id: str,
    ) -> LedgerHandle | None:
        """发活成功后写下那两条；**写不进去只记日志**（返回 `None` ＝ 没有可收口的身份）。

        ⚠ 返回 `None` 有两种来路，调用方按 `self.ledger is None` 分开：**没注入账本**（旧行为）
        与**写不进去**（事故，要接着走 `_resolve_untracked_task`）。
        """
        if self.ledger is None:
            return None
        try:
            return await self.ledger.begin(
                media_type=media_type,
                backend=ENGINE_BACKEND,
                model_id=model_id,
                task_id=task_id,
                request=payload,
            )
        except Exception as exc:  # noqa: BLE001 —— 记账失败**不许**拖垮这次生成
            # ★ 只收 `Exception`：`CancelledError` 要照常往上走（同第 5 步那条口径）。
            # 同一格：云端已经在下活了——账本写不成**下一步是**
            # 记录 taskId ＋ 试精确取消，不是把这次生成报成"没发"。
            logger.error(
                "生成账本写入失败（task_id=%s）：%s——云端那笔活已经发出去了，"
                "接着走「登记易失票 ＋ 试精确取消」",
                task_id,
                exc,
                exc_info=True,
            )
            return None

    async def _resolve_untracked_task(self, prompt_id: str) -> dict[str, Any] | None:
        """发活成功但账本未记录：先记录 taskId，再尝试精确取消。

        取消确认则回失败；取消未确认则保留易失票并继续等待结果。
        """
        # 易失票：本进程活着期间至少别把这张票忘了（"易失"＝重启即失；
        # 对应 `this.retainVolatileRecord(record)`——不是 `register`）。
        self.volatile_task_ids.add(prompt_id)
        try:
            await self.client.interrupt(prompt_id)
        except Exception as exc:  # noqa: BLE001 —— 取消没确认**不改判这次生成的结局**
            logger.error(
                "账本没记上这次发活（task_id=%s），精确取消也**没确认**：%s——"
                "这张易失的票留在本进程里（retained volatile ownership"
                "），这次生成照常往下跑；云端可能真的还在跑，产物回来照收",
                prompt_id,
                exc,
                exc_info=True,
            )
            return None
        # 取消得到确认 ⇒ 云端已经没有这个活了：进程内的"在跑"记录也一并撤掉。
        self.in_process_task_ids.discard(prompt_id)
        return _failure(
            f"这次生成没法在本机记账（task_id={prompt_id}）：已请求取消云端任务并**得到确认**"
            "——重试之前先联系支持",
            error_code=ERROR_CODE_RECORD_PERSIST_FAILED,
            presentation=PRESENTATION_TERMINAL,
        )

    async def _settle_ledger(
        self,
        handle: LedgerHandle | None,
        outcome: RecoveryOutcome,
        *,
        result: Mapping[str, Any] | None = None,
    ) -> None:
        """终态收口：按判词留（并标相位）或清；**收口失败只记日志**（不改这次生成的结局）。

        ★ 留的那一格要**留痕**：留下的记录交给恢复编排（`engines/generation_recovery.py`
        的启动轮/周期轮按相位续跑或缴械）。
        """
        if self.ledger is None or handle is None:
            # 没注入账本（旧行为），或记账本来就没成（`_begin_ledger` 已经留过痕）：
            # 没有身份可收口。
            return
        if outcome.keep_record:
            logger.warning(
                "账本里那两条**有意留一条**（task_id=%s，相位 %s）：%s——"
                "保留记录（keepRecord: true）；"
                "★ 留下的记录由恢复编排（generation_recovery.py）接着处置",
                handle.task_id,
                outcome.recovery_phase,
                outcome.failure_disposition,
            )
        terminal: dict[str, Any] | None = None
        if result is not None and result.get("ok") is True:
            terminal = {
                "status": TERMINAL_STATUS_SUCCEEDED,
                "outputs": list(result.get("outputs") or []),
            }
        elif result is not None:
            terminal = {
                "status": TERMINAL_STATUS_FAILED,
                "error": result.get("error"),
                "errorCode": result.get("error_code"),
                "userMessage": result.get("user_message"),
            }
        try:
            await self.ledger.settle(handle, outcome, terminal=terminal)
        except Exception as exc:  # noqa: BLE001 —— 收口失败不许改写这次生成的结局
            logger.warning(
                "生成账本收口失败（task_id=%s）：%s——结局已经定了，记账收尾失败不改判词；"
                "残留那条会被读侧按死 pid 跳过（进程还活着期间仍算「这个节点归我」）",
                handle.task_id,
                exc,
                exc_info=True,
            )

    # ── 节点回执两跳（写 / 成功清）：第二份任务定位 ─────────────────────
    #
    # 回执写在**画布在途节点**上（`data.generationTaskReceipt`），是账本之外的
    # 独立兜底：账本那条记录丢了（fsync 失败 / 损坏 / 崩溃在写盘前一瞬）时，
    # 冷加载链还能从这个节点把任务找回来。读方在 `generation_sweep.py`。
    #
    # 画布服务从哪来：引擎不新开构造参数（构造签名被契约用例钉死），借产物回画布
    # 那一跳的 `materializer.canvas_service`——它本来就握着同一个画布服务实例。
    # `materializer` 为 None 或它手上没有画布服务 ⇒ 这一跳什么都不做（旧行为）。
    #
    # 两跳都是 **best-effort**：画布写失败只 warn，不许改写这次生成的结局
    # （失败的那一次生成里，进程内的等待仍然拥有结果）。

    def _receipt_canvas_service(self) -> Any | None:
        """回执写口的来路：`materializer.canvas_service`（见上面那一段的 Why）。"""
        return getattr(self.materializer, "canvas_service", None)

    @staticmethod
    def _receipt_target(payload: Mapping[str, Any]) -> str | None:
        """载荷里的在途节点 id；空串 / 缺键 / 非字符串 ⇒ `None`（这一跳不做）。"""
        target = payload.get(RECEIPT_TARGET_KEY) if isinstance(payload, Mapping) else None
        return target if isinstance(target, str) and target else None

    def _build_task_receipt(
        self, payload: Mapping[str, Any], *, task_id: str, media_type: str
    ) -> dict[str, Any]:
        """回执五格：taskId、backend、mediaType、submittedAt 与可选 generationAttemptId。"""
        backend = payload.get(BACKEND_KEY)
        receipt: dict[str, Any] = {
            "taskId": task_id,
            "backend": backend if isinstance(backend, str) and backend else ENGINE_BACKEND,
            "mediaType": media_type,
            "submittedAt": int(time.time() * 1000),
        }
        attempt_id = payload.get(RECEIPT_ATTEMPT_ID_KEY)
        if isinstance(attempt_id, str) and attempt_id:
            receipt["generationAttemptId"] = attempt_id
        return receipt

    async def _record_task_receipt(
        self, *, payload: Mapping[str, Any], task_id: str, media_type: str
    ) -> None:
        """拿到 task id 之后的第一跳：把回执写到在途节点上。**失败只 warn**。"""
        target = self._receipt_target(payload)
        if target is None:
            return
        recorder = getattr(self._receipt_canvas_service(), RECEIPT_RECORD_METHOD, None)
        if not callable(recorder):
            return
        try:
            await recorder(target, self._build_task_receipt(
                payload, task_id=task_id, media_type=media_type
            ))
        except Exception as exc:  # noqa: BLE001 —— best-effort：回执写不上不许改结局
            logger.warning(
                "[generate] task receipt write failed node=%s task=%s: %s"
                "——画布这次不改，生成照常继续（账本仍是主存）",
                target,
                task_id,
                exc,
                exc_info=True,
            )

    async def _clear_task_receipt(
        self, *, payload: Mapping[str, Any], task_id: str
    ) -> None:
        """成功终态那一跳：抹掉本次任务写下的回执（只认 `task_id`）。**失败只 warn**。"""
        target = self._receipt_target(payload)
        if target is None:
            return
        clearer = getattr(self._receipt_canvas_service(), RECEIPT_CLEAR_METHOD, None)
        if not callable(clearer):
            return
        try:
            await clearer(target, task_id=task_id)
        except Exception as exc:  # noqa: BLE001 —— 同上：清不掉回执不改一次成功的生成
            logger.warning(
                "[generate] task receipt clear failed node=%s task=%s: %s"
                "——产物已经落画布，这一格留到冷加载链处置",
                target,
                task_id,
                exc,
                exc_info=True,
            )

    def _output_target(self, prompt_id: str, file: OutputFile) -> Path:
        """一个产物的绝对落点：五段模板拼在本机工作区根下。

        段序固定为 `output_files/comfyui/<prompt_id>/<digest>/<filename>`；`digest`
        取产物 key 的 sha256 前 12 个十六进制字符。`filename` 在调用前已过安全校验，
        这里只负责拼出本机原生绝对路径，供资产记录直接使用。
        """
        segments = (
            OUTPUT_TEMPLATE_DIR,
            OUTPUT_TEMPLATE_SOURCE,
            prompt_id,
            _output_digest(prompt_id, file),
            file.filename,
        )
        return Path(self.output_root).joinpath(*segments)

# ── 纯函数（可在测试里单独钉）────────────────────────────────────────────


def _resolve_output_root(explicit: Path | str | None) -> Path:
    """落点根三级兜底：参数 → env `COMFYUI_OUTPUT_DIR` → 默认 `comfyui-output`（既定要求）。 写法照任务 1 的 `_resolve_base_url`（`comfyui_client.py` 的同名函数）与任务 2 的 `_resolve_workflow_dir`（`workflow_library.py` 的同名函数；~~原写 ／~~ ；改符号名——引用行会随首尾帧那笔漂，符号名不漂）——两处都过了复核：空串 / 纯空白 **按"没配"处理**并打警告（它几乎总是"配置项存在但没填"的产物），参数与 env 走 **同一条判据**，不因传入类型而分岔。 ⚠ 这里没用 `str.strip`：本仓有一条扫全 `src/` 的机械闸禁止无参 `.strip` （`tests/canvas/test_bare_strip_call_sites.py`）；本处判"空 / 纯空白"就够了，用不上它。"""
    candidates: tuple[tuple[Path | str | None, str], ...] = (
        (explicit, "参数 output_root"),
        (os.environ.get(OUTPUT_ROOT_ENV_VAR), f"环境变量 {OUTPUT_ROOT_ENV_VAR}"),
    )
    for value, origin in candidates:
        if value is None:
            continue
        text = value if isinstance(value, str) else str(value)
        if not text or text.isspace():
            logger.warning("%s 是空串/纯空白，按「没配」处理，继续往下找", origin)
            continue
        return Path(value)
    return Path(DEFAULT_OUTPUT_ROOT_NAME)


def _output_digest(prompt_id: str, file: OutputFile) -> str:
    """产物摘要：按固定五段 key 计算 sha256 并取前 12 位。"""
    key = KEY_SEPARATOR.join(
        [prompt_id, file.node_id, file.category, file.subfolder, file.filename]
    )
    return hashlib.sha256(key.encode(KEY_ENCODING)).hexdigest()[:DIGEST_LENGTH]


def _is_safe_filename(filename: str) -> bool:
    """文件名能否直接作为落点最后一段。

    拒绝空串、带路径段、含 NUL，以及 "." / ".."；这些都会让落点越出目标目录。
    """
    if not filename or filename in UNSAFE_PATH_SEGMENTS:
        return False
    if NUL_CHARACTER in filename:
        return False
    return Path(filename).name == filename


def _is_safe_subfolder(subfolder: str) -> bool:
    """子目录是否可收：按 "/" 拆分后每段非空且不是 "." / ".."。

    空串视为没有子目录。反斜杠也作为分隔符，从严处理。
    """
    if not subfolder:
        return True
    for segment in subfolder.replace("\\", "/").split("/"):
        if not segment or segment in UNSAFE_PATH_SEGMENTS:
            return False
    return True


def _is_safe_prompt_id(prompt_id: str) -> bool:
    """服务端给的 id 能否作为落点中间目录：拒绝路径分隔符与 ".."。"""
    if not prompt_id or prompt_id in UNSAFE_PATH_SEGMENTS:
        return False
    return not any(character in prompt_id for character in PATH_SEPARATOR_CHARS)


def _write_bytes(target: Path, data: bytes) -> None:
    """建父目录并写入字节；阻塞 I/O，调用方负责线程池。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)


def _describe(value: Any) -> str:
    """把载荷里的值**原样**写进文案：字符串原样（空串走 `repr`，免得看起来像"没给"），其余走 `repr`。

    Why 非字符串走 `repr`：`str(42)` 与真的字符串 `"42"` 在日志里长得一样，
    而"收到的是什么"正是 `unsupported-backend:<值>` 这一格存在的意义。
    """
    if isinstance(value, str) and value:
        return value
    return repr(value)


def _positive_float_or_none(value: Any) -> float | None:
    """把货单里的 duration/megapixels 归一成非负 float；布尔/坏值回 None。"""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def _h3_aimdo_size_error(model_id: str, params: Mapping[str, Any]) -> str | None:
    """H3 已知会触发 aimdo Fatal Aborted 的大尺寸：提交前给可执行的人话。

    判据用 H3 货单真实键 `duration`＋`megapixels`（`megapixels` 本身就是面积，
    `aspect_ratio` 只用于描述画布）；不读不存在的 `resolution`。边界按用户跑过的
    768P/15s：duration≥15 且 megapixels≥1.0 拦；480P/640P 或 10s 放行（0.4MP 档不再误拦）。
    `h3_lipsync` 也走同一 H3 模型，但其 manifest 不暴露 megapixels（工作流固定
    0.4MP）；无面积参数时本预检不误拦，真机 C8 单独复测 lipsync 15s 边界。
    """
    if model_id not in H3_AIMDO_MODEL_IDS:
        return None
    duration = _positive_float_or_none(params.get("duration"))
    megapixels = _positive_float_or_none(params.get("megapixels"))
    if duration is None or megapixels is None:
        return None
    if (
        duration < H3_AIMDO_BLOCK_DURATION_SEC
        or megapixels < H3_AIMDO_BLOCK_MEGAPIXELS
    ):
        return None
    aspect = params.get("aspect_ratio")
    canvas = f"（{aspect}，{megapixels:g} MP）" if isinstance(aspect, str) else ""
    return (
        f"H3 的 {duration:g}s／{megapixels:g} MP 档{canvas}在 aimdo 下会触发已知显存崩溃；"
        "请把时长降到 10 秒或把画布降到 640P 级后重试，或关闭 aimdo 后再提交。"
    )


def _failure(
    error: str,
    *,
    error_code: str | None = None,
    presentation: str | None = None,
) -> dict[str, Any]:
    """失败回表（形状照 `GenerateEngine` 的 docstring，`src/canvas/group_execution.py` 的 `GenerateEngine`）。 - **先记日志再回**（工程规范底线第 7 条）：这一层的失败在画布上只剩一句文案， 现场细节（哪条工作流、哪个 prompt_id、哪个文件）得留在这儿； - `error` **恒在**：`normalize_group_generation_result_failure`拿它当 agentMessage；`error_code` 只在 `error` 为空时才兜底，而配套的 `errorCode` 文案是 "diagnostic data and must not be used as canvas copy" ⇒ **给人看的话只能走 `error`**； - `user_message` **一律不带**：`pick_user_message`只在本仓给了它时才顶替 `error` 当画布文案——本文件没有更软的话要说，不给自己留一个能改画布口径的旋钮； - `presentation` **只在要区分错误态时带**：`error_status_from_presentation` 只认 `recoverable` / `status_unknown`，其余（含 `terminal`、含不给）都落在普通错误上—— 所以给 `status_unknown` 是"要画布说那句话"，给 `terminal` 是"明确告诉读者这是终态 （与不给效果相同，但话讲清楚了）"。"""
    logger.error("生成引擎失败：%s（error_code=%s）", error, error_code)
    result: dict[str, Any] = {"ok": False, "error": error}
    if error_code is not None:
        result["error_code"] = error_code
    if presentation is not None:
        result["failure_presentation"] = presentation
    return result


def _precondition_failure(error: MediaEditPreconditionError) -> dict[str, Any]:
    """本地前置条件没满足（运行时／缺模型／缺节点）→ 引擎失败回表（本地运行时连不上）。

    Why 把 `message` 与 `hint` 拼成一句：画布只显示回表的 `error`，提交口也只把
    `error` 带进 `{code, message, retryable}` 的 `message`——只给 `message` 用户拿不到
    下一步动作；只给 `hint` 又丢了"哪里不对"。两句都由 `MediaEditPreconditionError`
    自带（与编辑链同一份文案），本层不重写判词。

    `error_code` 用编辑链那三个稳定码（`runtime-not-running` / `model-missing` /
    `node-missing`）：路由层据它折 503（`workflow_run._FAILURE_TABLE`），前端据它分流。
    不给 `failure_presentation`：这三格都是**确定没发出去**的终态，不是状态未知。
    """
    return _failure(f"{error.message}——{error.hint}", error_code=error.code)


# ── 账本终态判词（★ 逐格照 `decideGenerationRecovery` 的 keepRecord 表，）──

# 清：`result.ok && assetRecorded`与 `terminal` 那一族
# （**既有错、本次顺手修**：之前写的是上一支
# 的收尾两行）——两族在我们这一侧的处置**是同一个动作**（删两条），
# 差别只在回表里那句 presentation（那句由 `_failure(...)` 自己带）。
_OUTCOME_CLEAR: Final = RecoveryOutcome(keep_record=False)


def _keep_cloud_pending(*, disposition: str, error_code: str) -> RecoveryOutcome:
    """账本终态：保留记录，相位 cloud_pending。"""
    return RecoveryOutcome(
        keep_record=True,
        recovery_phase=RECOVERY_PHASE_CLOUD_PENDING,
        failure_disposition=disposition,
        error_code=error_code,
    )


def _keep_local_materialization(*, error_code: str) -> RecoveryOutcome:
    """账本终态：保留记录，相位 local_materialization_pending。"""
    return RecoveryOutcome(
        keep_record=True,
        recovery_phase=RECOVERY_PHASE_LOCAL_MATERIALIZATION_PENDING,
        failure_disposition=DISPOSITION_LOCAL_TRANSIENT,
        error_code=error_code,
    )


def _write_failure_outcome(error: OSError) -> RecoveryOutcome:
    """产物写盘失败：保留记录，按 errno 分类决定相位与判词。"""
    if error.errno in LOCAL_MATERIALIZATION_ERRNOS:
        return _keep_local_materialization(error_code=ERROR_CODE_WRITE_FAILED)
    return _keep_cloud_pending(
        disposition=DISPOSITION_UNKNOWN_AFTER_SUBMIT,
        error_code=ERROR_CODE_WRITE_FAILED,
    )


def _is_cloud_transient(error: BaseException) -> bool:
    """本次失败是否属于可重试的传输类错误。"""
    return _lost_track_presentation(error) == PRESENTATION_STATUS_UNKNOWN


def _lost_track_presentation(error: BaseException) -> str | None:
    """失去线索时的呈现：传输类或 5xx/408 判为 status_unknown，否则 terminal。"""
    if isinstance(error, ComfyUITimeoutError):
        return PRESENTATION_TERMINAL
    if isinstance(error, httpx.TransportError):
        # `httpx.TimeoutException` 也是 `TransportError` 的子类，一并收在这。
        return PRESENTATION_STATUS_UNKNOWN
    if isinstance(error, ComfyUIHTTPError):
        if (
            error.status_code == HTTP_STATUS_REQUEST_TIMEOUT
            or error.status_code >= HTTP_STATUS_SERVER_ERROR_MIN
        ):
            return PRESENTATION_STATUS_UNKNOWN
        return None
    return None


def _submit_failure_code(status_code: int | None) -> str:
    """发活失败时按状态码区分「明确拒收」与「状态未知」。"""
    if status_code is not None and 200 <= status_code < 300:
        # 2xx 却没给 prompt_id：与下面"回了空 prompt_id"同一格（`bad-prompt-id`），
        # 不再落到 `submit-rejected`/retryable=true（P2 码面统一）。
        return ERROR_CODE_BAD_PROMPT_ID
    if status_code is not None and (
        status_code == HTTP_STATUS_REQUEST_TIMEOUT
        or status_code >= HTTP_STATUS_SERVER_ERROR_MIN
    ):
        return ERROR_CODE_SUBMIT_UNKNOWN
    return ERROR_CODE_SUBMIT_REJECTED


def _submit_error_text(
    *, model_id: str, submitted: SubmitResult, error_code: str
) -> str:
    """发活失败时给人看的那句话——★ `node_errors` **原样带出去，不许吞**。

    客户端契约（`comfyui_client.py` 的 `SubmitResult`）：`node_errors` 原样带出、不改写；本层是它的
    下游，同样不许把这份判词吃掉——参数写错时，能一眼看出错在哪的就是它。

    ★ P1.4：**按码分句**——4xx 是"拒收"（没接活），5xx/408 是"状态未知"
    （可能已经进队列）。旧句对所有非 2xx 都写"发活被拒"，与新契约相反。
    """
    head = "发活被拒" if error_code == ERROR_CODE_SUBMIT_REJECTED else "发活状态未知"
    parts = [f"{head}（工作流 {model_id!r}）：{submitted.error or '服务端没给原因'}"]
    if submitted.node_errors:
        try:
            detail = json.dumps(submitted.node_errors, ensure_ascii=False, sort_keys=True)
        except (TypeError, ValueError):
            # 这东西本来就是 JSON 解析出来的产物，"理论上"都序列化得动——但"理论上"
            # 不算校验（工程规范底线第 5 条）：序列化不动就退回 repr，别让一句诊断信息
            # 把整条失败路径炸成另一类错。
            detail = repr(submitted.node_errors)
            logger.warning("node_errors 序列化失败，退回 repr：%r", submitted.node_errors)
        parts.append(f"node_errors={detail}")
    return "；".join(parts)


# ── 参考素材（图／视频／音频）：工作区路径 → 传远端 → 注入参数值（C1b／F／音频件）──
#
# ★ 这一段是**新增的私有函数与它们自己的常量**。常量落在文件末、而不是顶部常量那一块
# 里，是因为既定要求的允许清单把 ／／ 之外的行钉死了（"一个字不许动"）
# ——新码跟着它的消费者走（读法与记录见相关记录）。

# 本文件**放行**的参考键（三个）：图、视频与音频——`upload_image`
# （`comfyui_client.py`）打的是远端 `/upload/image`，multipart 字段名就是
# `FIELD_IMAGE = "image"`（`comfyui_client.py` 的常量），三个媒种走**同一发**。
# ~~⚠ 远端那个口收不收**视频**文件**未核**（本包不连云端，留作残留）。~~
# **已核：收。** 与音频那条**同一个口、同一份源码**（音频那格的完整严格引文在
# `_reference_params` docstring 里音频那一格）——`server.py` 的 `image_upload`
# **全函数没有内容白名单**。核法（可复跑）：`grep -nE
# 'endswith|mimetype|magic|imghdr|Image\.open|verify|content_type|extension' server.py`
# ——命中行**没有一行落在该函数体内**（上下最近的命中也都在别处：`/extensions`
# 那条路由的 `return web.json_response(extensions)`，以及 `upload_mask` 路由里的
# `with Image.open(file) as initial_pil:`）。
# 函数体只做三件事：非空 filename（空名回 400）、越界检查（路径不在上传目录下
# 回 400）、同名去重
# （严格 if compare_image_hash(filepath, image):`——`compare_image_hash` 是**纯字节哈希**，
# 严格 with open(filepath, "rb") as f:`＋ a.update(f.read)`，不解析内容）；
# 随即严格 with open(filepath, "wb") as f:`／ f.write(image.file.read)` 落盘
# ——`image.file.read()` 把**任何**字节原样写下去，与媒种无关；尾部 `enable_assets` 那支
# 只是把件记录成资产（在 `try` 里、失败只 warning），同样不看媒种。
# 版本面与反面边界照音频那条（同一棵树、同一次上云）：以当时的 `comfyui_version.py`
# 与 `git log -1` 为准，不在此处钉死版本号；
# 唯一硬闸＝整请求体积（默认 100MB），与媒种无关。
# **核法（照实写）**：上云端**回源逐行读源码**（`ssh` 只读，全程**没起 ComfyUI**）
# ——★ **未真跑**：没真发过一次视频件，本结论只站在源码严格上。
REFERENCE_IMAGE_KEY: Final = "image_paths"
# 该键的媒种名：进定名模板的第二参，也是"退回媒种名"那条兜底里的那个词
# （`executableMediaParameter`）。
REFERENCE_IMAGE_MEDIA_KIND: Final = "image"
# 视频那一对（F 本地件新增）：命名与注释密度照上面同族。
REFERENCE_VIDEO_KEY: Final = "video_paths"
# 同上：`"video"` 正是路由层 `MEDIA_KINDS`（`comfyui_inputs.py`）里的第三个词
# ——视频能走这条路不是新造能力，是把引擎层这道比路由层更窄的闸**对齐**过来。
REFERENCE_VIDEO_MEDIA_KIND: Final = "video"
# 音频那一对（音频件新增，F-04 lip-sync 的前置）：命名与注释密度照上面同族。
REFERENCE_AUDIO_KEY: Final = "audio_paths"
# 同上：`"audio"` 正是路由层 `MEDIA_KINDS`（`comfyui_inputs.py`）里的**第二个**词
# ——音频能走这条路不是新造能力，是把引擎层这道比路由层更窄的闸**对齐**过来。
REFERENCE_AUDIO_MEDIA_KIND: Final = "audio"
# 键名 → 传远端时的媒种名（定名模板第二参）：**放行集合就是这个表的键集**，不许另写一份
# （工程规范底线第 4 条）——`text_paths` 不在表里，出现即回失败（`_reference_params`）。
REFERENCE_UPLOAD_MEDIA_KINDS: Final[dict[str, str]] = {
    REFERENCE_IMAGE_KEY: REFERENCE_IMAGE_MEDIA_KIND,
    REFERENCE_VIDEO_KEY: REFERENCE_VIDEO_MEDIA_KIND,
    REFERENCE_AUDIO_KEY: REFERENCE_AUDIO_MEDIA_KIND,
}

# 参考素材**传远端**失败（那一发抛了，或回执里没给出可用的名字）。
# ★ 这一格是本仓处境新增：素材要经网络传到远端 ⇒
# 与上传路由的 502 `COMFYUI_UPLOAD_FAILED` 同一条理由。
ERROR_CODE_REFERENCE_UPLOAD: Final = "reference-upload-failed"


async def _reference_params(
    *, client: ComfyUIClient, workspace_root: Path, payload: Mapping[str, Any]
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """把参考素材路径转成工作流参数值并上传到服务端。

    返回 (参数项, 失败回表)；失败回表非 None 时调用方直接返回它。
    """
    # ★ 三个 import 落在函数体内（同 `_reference_upload_name` 的做法）：放文件顶部会把
    # 本文件 `library.load` 等符号所在行整体推走，而前端两处注释按行号指着它
    # （doc-coordinate 硬档）。三者只在这一条参考素材链上用到。
    import shutil
    import tempfile

    from engines.image_transparency import flatten_transparent_image_to_white

    present = [key for key in REFERENCE_PATH_KEYS if payload.get(key)]
    if not present:
        return {}, None
    unsupported = [key for key in present if key not in REFERENCE_UPLOAD_MEDIA_KINDS]
    if unsupported:
        return {}, _failure(
            f"载荷带了参考素材键 {unsupported}，而本件只放行 "
            f"{tuple(REFERENCE_UPLOAD_MEDIA_KINDS)!r}：这三个键的媒种（图 / 视频 / 音频）"
            "走同一个上传口 `upload_image`（打的是远端 `/upload/image`，multipart 字段名"
            "就是 `image`）——`text_paths` 是执行器自己吃掉的引用文本"
            "（`group_execution.py` 的 `CanvasGroupExecutor._reference_paths`），没有往远端传的道理。宁可现在报错，也不许把"
            "参考素材悄悄丢掉照跑（禁止静默失败，工程规范底线第 7 条）",
            error_code=ERROR_CODE_REFERENCE_PATHS,
        )
    # ★ 形状校验**先于任何一发上传**：外部输入先校验再处理（工程规范底线第 6 条），而上传
    # 那一发是**收不回来的副作用**（远端会真的多出一份文件）——放行的每个键各自形状都验完，
    # 才轮到传。
    values_by_key: dict[str, list[Any]] = {}
    for key in present:
        values = payload.get(key)
        # ★ 只判这一句就够：`str` 本来就不是 `list`/`tuple`（不另写 `or isinstance(values, str)`
        # ——那是**冗余子句**，突变账 M8 核对"删掉它红的条数一条不变"，与
        # `workflow_library.py` 里同类冗余子句的处理也一样；死代码不留）。
        if not isinstance(values, (list, tuple)):
            return {}, _failure(
                f"载荷里的 {key} 必须是路径数组，实际是 "
                f"{type(values).__name__}：{values!r}——四个参考键的产地都是数组"
                "（`group_execution.py` 的 `CanvasGroupExecutor._reference_paths`），不是数组就没有「逐个上传」可言"
                "（外部输入先校验，工程规范底线第 6 条）",
                error_code=ERROR_CODE_REFERENCE_PATHS,
            )
        values_by_key[key] = list(values)
    root = Path(workspace_root)
    reference_params: dict[str, Any] = {}
    # ★ 透明背景合白底（生成口）：参考图带透明背景 ⇒ 送 ComfyUI 前按显示口径合白底。
    #
    # 现场与编辑轨同一格（`canvas/media_editor_local.py` 的同一处理）：ComfyUI 的
    # `LoadImage` 只取 RGB、alpha 单独出 MASK，而参考图工作流不消费 MASK ⇒ alpha=0
    # 的区域会按 RGB `0,0,0` 当纯黑喂给模型；显示端是近白底 ⇒ 用户看到白底、模型收到黑底。
    # 实现与编辑口共用 `engines.image_transparency` 的同一把尺（不在这里另抄一份）。
    #
    # Why 只在 `present` 含 `image_paths` 时才建临时目录：视频/音频不经这条合成，
    # 别为它们付一次 mkdtemp/rmtree；循环里还有键名守卫（只有 image_paths 调 flatten）。
    transparency_tmp_dir: str | None = None
    if REFERENCE_IMAGE_KEY in present:
        transparency_tmp_dir = await asyncio.to_thread(
            tempfile.mkdtemp, prefix="stardust-gen-transparency-"
        )
    try:
        for key in present:
            remote_names: list[str] = []
            for index, value in enumerate(values_by_key[key]):
                source, reason = _reference_source_file(root, value)
                if source is None:
                    return {}, _failure(
                        f"载荷里的 {key} 有一项用不了：{reason}"
                        "——参考素材得先是**工作区里的一个文件**，本件才谈得上把它传上远端"
                        "（源必须落在工作区内、且是普通文件"
                        "）",
                        error_code=ERROR_CODE_REFERENCE_PATHS,
                    )
                upload_source = source
                if key == REFERENCE_IMAGE_KEY:
                    # ★ 守卫：只有 `image_paths` 走合底，`video_paths`／`audio_paths`
                    # 原样上传（它们不是图，也不该被重编码）。非透明/非 PNG 读不出时
                    # 函数原路径返回 ⇒ 上传字节零改动。
                    if transparency_tmp_dir is None:
                        # 防御：建目录与这里用同一判据（present 含 image_paths）；
                        # 走到这格表示两处守卫漂了——静默跳过合底正是透明背景合白底要根除的
                        # 那类黑底事故，所以响亮失败。
                        raise RuntimeError(
                            "image_paths 的合底临时目录没建（建目录守卫与合底路径漂了）"
                        )
                    upload_source = await asyncio.to_thread(
                        flatten_transparent_image_to_white,
                        source,
                        transparency_tmp_dir,
                        index,
                    )
                # ★ 定名仍用**原始 source**（保留用户文件的基名/扩展名语义）；
                # 只有上传字节换成合底后的临时文件（透明图才是临时路径）。
                upload_name = _reference_upload_name(
                    source, REFERENCE_UPLOAD_MEDIA_KINDS[key]
                )
                try:
                    receipt = await client.upload_image(
                        upload_source, filename=upload_name
                    )
                except CONNECTION_UNREACHABLE_ERRORS as exc:
                    # 连不上＝本地运行时没起／不可达。这一发在 `client.submit` **之前**，
                    # 不在这里认，运行时未启动就会被"参考素材上传失败"抢先分类（用户拿到的
                    # 还是底层连接错，且下一步该做什么看不出来）。
                    logger.error(
                        "参考素材传远端：连不上本地运行时（%s）",
                        type(exc).__name__,
                        exc_info=True,
                    )
                    return {}, _precondition_failure(
                        MediaEditPreconditionError.runtime_not_running()
                    )
                except (ComfyUIClientError, httpx.HTTPError, OSError) as exc:
                    # 收 `OSError`：读盘那一句在客户端里（`upload_image` 的 `to_thread(read_bytes)`），
                    # 它没包这个错——文件刚被删 / 没权限都是这一格。
                    return {}, _failure(
                        f"参考素材传远端失败（{value!r}）：{exc}——这一发没成，本次发活到此为止："
                        "把没传上去的素材当成传上去了，片子出来才发现缺素材（本格是同机复制（copyFile），不经网络 ⇒ "
                        "这一格是我方处境新增）",
                        error_code=ERROR_CODE_REFERENCE_UPLOAD,
                    )
                if not receipt.name:
                    # 牙与可达性：真客户端**今天挡着这一格**（`_uploaded_file_of`
                    # （`comfyui_client.py` 里的定义）要求 `name` 非空）——留着它是因为注入一个空名
                    # 是**没有报错的错**：工作流照跑，云端那边找不到文件。
                    return {}, _failure(
                        f"参考素材传上去了，回执却没给出可用的名字（{receipt!r}）——注入一个空名"
                        "等于让云端那边找不到文件（`comfyui_client.py:266-271` 的 `UploadedFile`）",
                        error_code=ERROR_CODE_REFERENCE_UPLOAD,
                    )
                if receipt.name != upload_name or receipt.subfolder:
                    logger.warning(
                        "参考素材上传：回执与我方预期不一致（送出的名字 %r、远端回的 name=%r、"
                        "subfolder=%r）——注入按回执的 name 走（UploadedFile 的约定："
                        "「服务端说存成什么就叫什么」）；subfolder 非空意味着工作流按裸名字可能"
                        "找不到它（未核，登记在案）",
                        upload_name,
                        receipt.name,
                        receipt.subfolder,
                    )
                remote_names.append(receipt.name)
            # Why 单件解包成**字符串**（钱测试现场修）：货单声明的落点都是**单值输入**
            # （`load_source.image` / `load_video.file` / `load_audio.audio`），而 ComfyUI 的
            # `LoadImage.VALIDATE_INPUTS` 对列表值当场抛 `'list' object has no attribute 'endswith'`
            # （核对：提交被 400 拒，node_errors 指 `load_source.image`）。入参侧绑定是三格
            # `{node_id, parameter, workspace_path}`（`workspace_path` 的用法见上；解析后
            # 推出去的是**值格** `{node_id, parameter, value}`）＝**逐项**落点，单件即单值；
            # 本仓落点住货单、一个桶对一个输入 ⇒ 单件解包是同一语义的最近形状。
            # ★ 多件**不解包**（原样列表）：多件落单值输入是"没有落点的项"，照旧让下游响亮失败
            # ——不静默取首项（工程规范第 7 条）。
            reference_params[key] = (
                remote_names[0] if len(remote_names) == 1 else remote_names
            )
        return reference_params, None
    finally:
        if transparency_tmp_dir is not None:
            # ★ 必须等上面所有 `upload_image` await 收完再清：真实的 `upload_image`
            # 是从这个临时文件读字节发 multipart 的——提前清＝上传读空气。
            # try/finally 的 `return` 也会先走完这一格，失败早退同样安全。
            await asyncio.to_thread(shutil.rmtree, transparency_tmp_dir, True)


def _reference_source_file(root: Path, value: Any) -> tuple[Path | None, str | None]:
    """参考值解析为工作区内的普通文件；越界或非普通文件返回失败原因。"""
    if not isinstance(value, str) or not value:
        return None, f"值 {value!r} 不是非空字符串（参考值该是路径字符串）"
    try:
        candidate = Path(value)
        root_resolved = root.resolve()
        resolved = (candidate if candidate.is_absolute() else root / candidate).resolve()
    except (OSError, ValueError, TypeError) as exc:
        # `Path()` / `resolve()` 对畸形值会抛（NUL、盘符怪写法、路径过长…）——
        # 这是外部输入，坏形状算"用不了"，不许让它穿成裸异常（工程规范底线第 6 条）。
        return None, f"路径 {value!r} 解析不了：{exc}"
    if not resolved.is_relative_to(root_resolved):
        return None, f"路径 {value!r} 落在工作区（{root}）外面"
    if not resolved.is_file():
        return None, (
            f"工作区里没有 {value!r} 这个文件（看的是 {resolved}）"
            "——它也可能是画布引用 URI（prompt 里 `@[...]` 那种、`stardust-ref:` 前缀）："
            "把 URI 变成文件是执行器那一层的事（`canvas_references.prepare`），"
            "本层没有那个服务"
        )
    return resolved, None


def _reference_upload_name(local_path: Path, media_kind: str) -> str:
    """为远端生成安全上传名，复用既有定名规则。"""
    from server.routers.comfyui_inputs import comfyui_input_name

    return comfyui_input_name(local_path.name, media_kind)


# ══════════════════════════════════════════════════════════════════════
# 提交幂等落账口—— **新块放文件末尾**
# ══════════════════════════════════════════════════════════════════════
#
# ★ 为什么整块长在文件末尾：往文件中间插会把它**后面**每一行的行号整体推走，而本文件
# 被多处「路径＋行号」引用（`web/src/generation/cardGeneration.ts` 指着
# `ENGINE_BACKEND`、`src/canvas/asr_local.py` 指着 `ComfyUIClient` 一族）——行号是
# 位置的函数，注释里的数字不会自己变。放末尾是既有做法（`comfyui_client.py` 的
# `object_info` 块、`server/routers/comfyui_workflows.py` 的 A6 导出口同样如此）。
#
# 两个 import 也因此落在这里（不是延迟加载）：放到文件顶部会推走 `ENGINE_BACKEND`
# 等锚点。`Protocol`/`Iterator` 已在顶部 import 里（加名字不增行），这里只补两个
# 新增模块的 import。
from contextlib import contextmanager  # noqa: E402 — 见上：放顶部会推走锚点行
from contextvars import ContextVar  # noqa: E402 — 同上

# 服务端 5xx / 408：请求**可能已经进队列**，但本仓拿不到它的身份
# ——与"明确拒收"是两件事。路由层把它折成 502 `SUBMIT_STATUS_UNKNOWN`、
# `retryable=false`（调用方先查再决定），见 `workflow_run.py` 的 `_FAILURE_TABLE`。
# ★ 放在末尾（而不是顶部错误码那一块）的理由同上一段：它在 `_reference_source_file`
# 之前加行会推走 `cardDuration.ts` 指着的 `library.load` 行。
ERROR_CODE_SUBMIT_UNKNOWN: Final = "submit-status-unknown"


class SubmitIdempotencySink(Protocol):
    """提交幂等的**落账口**：引擎在提交原子点把结局交给它。

    ★ 只定形状、不实现存储：实现在 `server/routers/submit_idempotency.py`（路由层），
    由路由用 `submit_idempotency_scope(...)` 挂到当前任务上。这样引擎不 import 路由层
    （`engines` 不依赖 `server.routers`），路由也不需要在引擎的公开签名上加参数
    （`submit_workflow(payload, *, media_type)` 被契约测试钉着）。

    三个方法各自返回"是否真写成了"；`recorded` 是给路由的标记（路由只在未写成时补写，
    替身引擎没有这一步时路由仍能兜住）。
    """

    recorded: bool

    async def record_pending(self) -> bool: ...

    async def record_aborted(self) -> bool: ...

    async def record_rejected(self) -> bool: ...

    async def record_unknown(self) -> bool: ...

    async def record_submitted(
        self,
        task_id: str,
        *,
        active_id: str | None,
        queue_id: str | None,
    ) -> bool: ...


_CURRENT_SUBMIT_IDEMPOTENCY: ContextVar[SubmitIdempotencySink | None] = ContextVar(
    "submit_idempotency_sink", default=None
)


@contextmanager
def submit_idempotency_scope(
    sink: SubmitIdempotencySink,
) -> Iterator[SubmitIdempotencySink]:
    """把落账口挂到当前任务上；出作用域一定复位（异常/取消也一样）。

    Why `ContextVar`：并发请求各自一份；后台长尾在 `create_task` 时复制上下文，
    不会把键带进长尾；也不会像模块级全局那样把不同 app 实例的台账串在一起。
    """
    token = _CURRENT_SUBMIT_IDEMPOTENCY.set(sink)
    try:
        yield sink
    finally:
        _CURRENT_SUBMIT_IDEMPOTENCY.reset(token)


def current_submit_idempotency() -> SubmitIdempotencySink | None:
    """引擎侧读落账口（没有挂＝画布/同步口那条路，保持旧行为）。"""
    return _CURRENT_SUBMIT_IDEMPOTENCY.get()


# ══════════════════════════════════════════════════════════════════════
# 默认蒙版（P-517）：货单 params 声明了 mask 落点、载荷却没给 ⇒ 补全图白蒙版
# ══════════════════════════════════════════════════════════════════════
#
# Why 补：`qwen_image_edit` 货单声明 `params.mask → load_mask.image`，而工作流里
# `load_mask` 的默认值 `example_mask.png` 在运行时 input 目录里不存在 ⇒ ComfyUI
# 400 `Prompt outputs failed validation`（Invalid image file）。生成链没有任何
# 传蒙版的通道（`_reference_params` 只上传 image/video/audio 三个 path 桶），
# 所以货单声明了 mask 落点却没人给值，就永远 400。
# Why 全白：生成流程没有蒙版 UI ⇒ 整图编辑＝全图白（与编辑轨无框文字编辑/移物
# 「白＝无禁区」同口径）；`SetLatentNoiseMask → prepare_mask` 会把蒙版
# interpolate 到潜空间尺寸，全白缩放仍全白。
# Why 只认 `manifest.params`（不看 `ignored_params`）：`ignored_params` 里的 `mask`
# 是「声明忽略」不算落点（`flux3_klein_redraw.manifest.json` 就有一格）；无 mask
# 落点的货单零影响（今天仅 qwen_image_edit 声明）。
# Why 整块放文件末尾（同上面「提交幂等落账口」那段）：往文件中间插会推走被引行号。
DEFAULT_MASK_PARAM_KEY: Final = "mask"


async def _default_mask_param(
    *, client: ComfyUIClient, workflow: Any, params: dict[str, Any]
) -> dict[str, Any] | None:
    """货单声明了 mask 落点而 params 没给 ⇒ 上传全图白蒙版并写进 `params["mask"]`。

    返回失败回表（None＝继续）。异常/回执处置与 `_reference_params` 同门：
    连不上运行时 ⇒ `runtime-not-running`；上传被拒/回执空名 ⇒
    `ERROR_CODE_REFERENCE_UPLOAD`。
    """
    manifest = workflow.manifest
    if (
        manifest is None
        or DEFAULT_MASK_PARAM_KEY not in manifest.params
        or DEFAULT_MASK_PARAM_KEY in params
    ):
        return None
    # ★ import 落函数体内（同 `_reference_params` 顶部的理由）：放文件顶部会把
    # `library.load` 等符号所在行整体推走。
    import shutil
    import tempfile

    def _write_mask_png(path: Path) -> None:
        # PIL 只在写默认蒙版这一格用到（模块级 `engines.image_transparency` 也用它）。
        from PIL import Image

        Image.new("RGB", (64, 64), (255, 255, 255)).save(path, format="PNG")

    mask_tmp_dir = await asyncio.to_thread(tempfile.mkdtemp, prefix="stardust-gen-mask-")
    try:
        mask_path = Path(mask_tmp_dir) / "full_white_mask.png"
        await asyncio.to_thread(_write_mask_png, mask_path)
        # 上传名走既有定名规则（ASCII、`hub-<uuid>-…png`）——客户端拒收非 ASCII 名。
        upload_name = _reference_upload_name(
            mask_path, REFERENCE_UPLOAD_MEDIA_KINDS[REFERENCE_IMAGE_KEY]
        )
        try:
            receipt = await client.upload_image(mask_path, filename=upload_name)
        except CONNECTION_UNREACHABLE_ERRORS as exc:
            logger.error(
                "全图蒙版传远端：连不上本地运行时（%s）",
                type(exc).__name__,
                exc_info=True,
            )
            return _precondition_failure(
                MediaEditPreconditionError.runtime_not_running()
            )
        except (ComfyUIClientError, httpx.HTTPError, OSError) as exc:
            logger.error("全图蒙版传远端失败：%s", exc, exc_info=True)
            return _failure(
                f"全图蒙版传远端失败：{exc}——这一发没成，本次发活到此为止："
                "货单声明了 mask 落点（load_mask.image），而生成流程没有蒙版 UI，"
                "默认全图白蒙版必须先传到远端才能提交",
                error_code=ERROR_CODE_REFERENCE_UPLOAD,
            )
        if not receipt.name:
            logger.error("全图蒙版传远端：回执没给出可用的名字（%r）", receipt)
            return _failure(
                f"全图蒙版传上去了，回执却没给出可用的名字（{receipt!r}）——注入一个空名"
                "等于让云端那边找不到蒙版文件",
                error_code=ERROR_CODE_REFERENCE_UPLOAD,
            )
        if receipt.name != upload_name or receipt.subfolder:
            logger.warning(
                "全图蒙版上传：回执与我方预期不一致（送出的名字 %r、远端回的 name=%r、"
                "subfolder=%r）——注入按回执的 name 走（UploadedFile 的约定："
                "「服务端说存成什么就叫什么」）",
                upload_name,
                receipt.name,
                receipt.subfolder,
            )
        params[DEFAULT_MASK_PARAM_KEY] = receipt.name
        return None
    finally:
        # ★ 等上面所有 `upload_image` await 收完再清：真实上传是从这个临时文件读字节。
        await asyncio.to_thread(shutil.rmtree, mask_tmp_dir, True)
