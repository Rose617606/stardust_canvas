r"""类 4「生成与能力发现」六件如下 —— `generate_image` / `generate_video` /
`generate_audio_speech` / `list_capabilities` / `get_model_concurrency` / `audio_meta`。

| 工具名 | 路由 |
|---|---|
| `get_model_concurrency` | 先 `GET /api/v1/models/concurrency/limits`，再 `POST …/usage`（见 `model_catalog.py` 的 `concurrency_limits_route` / `concurrency_usage_route`） |
| `generate_image` | 先 `POST /api/generate/image/submit`，再轮询 `GET /api/generate/tasks/{id}/query` 取结果 |
| `generate_video` | 先 `POST /api/generate/video/submit`，再走同一套轮询 |
| `generate_audio_speech` | 走 `POST /api/generate/speech`（**同步口**），另用 `GET /api/speech/voices` |
| `list_capabilities` | 分别打 `GET /api/models`，再看 `GET /api/models/speech` 与 `GET /api/v1/models/concurrency/limits` 三处 |
| `audio_meta` | **不走路由**：本地 ffprobe（`audio_probe.py`） |

## 三个**结构要点**

### 1. 图像与视频两件走"提交 ＋ 轮询"

本仓的提交口**提交即回**（回账本 `task_id`），因此工具内补一段等待循环
（`_await_generation_task`）——轮询打查询口（`generation_task_query.py`），终态判定
沿用查询口自带的三格：`processing`、`succeeded` 与 404 查无。

### 2. `generate_audio_speech` 改走**同步口**（并非提交口）

提交口的 `task_id` 由**本地生成**，而查询口看不到 TTS 任务——工具因此拿不到结果。
同步口回的体 `{ok, path, duration, subtitle_path?}` 即工具的出参形态。
批量的做法是"每个 text 调一次"（`asyncio.gather`），失败逐条落
`{ok:false, error, error_code}`。
⚠️ 代价也照实讲：同步合成属于一次**长 HTTP 调用**，受 `STARDUST_CANVAS_TIMEOUT_SECONDS`
（默认 30s）约束——长文本得把它调大。

### 3. `model_id` 用哪个**词表**、`vendor_params` 落到**哪里**

本仓库生成链里的 `model_id` **就是工作流 id**（`engines/comfyui_engine.py` 用它
`library.load(...)`）。schema 仅把它收成非空字符串、不钉静态枚举；具体值由下游
引擎那道闸来判——认不出会给一条可读的 `workflow-unusable` 400，而非"模型不可用"。

`vendor_params`（schema 里**必填**的 `aspect_ratio` 亦在其中）会被映射到提交体的 `params`——
那是生成链认的"旋钮表"（`library.inject`）。落点由**工作流自己的货单**决定：
名字要么在货单里声明过，要么落成 `<节点id>.<输入名>`（见 `workflow_library.py` 的
`_resolve_landings`）；**找不到落点它会抛错，绝不悄悄丢**。本工具**不替它兜**
（悄悄丢掉一个旋钮＝"用户以为改了、其实没改"）——认不出的旋钮会得到引擎那条可读的
`workflow-unusable`，其中写明它按哪两条路找落点。

## 失败面的分工

| 情形 | 出网形态 |
|---|---|
| 路由**拒收**（400、409 与 502/503 状态，带 `{code,message}`） | 回 `{ok:false, error:<message>, error_code:<code>}`，并带 `isError: true`（终态） |
| 连不上 / 超时 / 查无 / 仍在跑 | `ok:false` 带 `failure_presentation:"status_unknown"` 与 `do_not_resubmit:true`，再加 **`isError: false`**（非终态：状态不明，切勿重发） |
| 入参自检不过（长度不对齐、互斥项同时给等） | **裸消息** ＋ `isError: true` |

## `list_capabilities` 取不到目录时**不降级**

目录取不到时**决不许降级成空清单**：本仓库目录就是**本地四张表**（`GET /api/models`），
取不到只可能意味着"网关坏了 / 契约破了" ⇒ 此处返回一条**带码的失败**，绝不假装"一个模型都
没有"（那样会让 agent 当成"没有可用 vendor"，直接放弃）。
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Mapping, Sequence
from typing import Any, Final

from mcp_server.audio_probe import AudioProbeError, probe_audio_metadata
from mcp_server.client import CanvasHttpClient
from mcp_server.errors import (
    CanvasResponseShapeError,
    CanvasRouteError,
    CanvasServerUnreachableError,
)
from canvas.value_semantics import trim_text
from mcp_server.descriptions import DESCRIPTIONS
from mcp_server.registry import (
    ToolRegistry,
    ToolSpec,
    compact_json,
    generation_error_result,
    plain_error_result,
    structured_result,
)
from mcp_server.schemas import (
    AUDIO_META_INPUT,
    GENERATE_AUDIO_SPEECH_INPUT,
    GENERATE_IMAGE_INPUT,
    GENERATE_VIDEO_INPUT,
    GET_MODEL_CONCURRENCY_INPUT,
    LIST_CAPABILITIES_INPUT,
    VIDEO_VENDOR_PARAMS_SCHEMA,
)
from mcp_server.tools.binding import bind_client

logger = logging.getLogger(__name__)

# ── 轮询那一族的常数 ─────────────────────────────────────────────────
#
# "等多久"只有一个口径：等待上限与轮询间隔固定在这里，两件生成工具共用。
# 调用方不各自传一套数，免得同一件事出现两种超时。
GENERATION_WAIT_DEADLINE_SECONDS: Final = 3300.0
GENERATION_POLL_INTERVAL_SECONDS: Final = 5.0

# 查询口（`generation_task_query.py`）的三格（`STATUS_PROCESSING` / `STATUS_SUCCEEDED` / `TASK_NOT_FOUND_ERROR_CODE`）。
TASK_STATUS_PROCESSING: Final = "processing"
TASK_STATUS_SUCCEEDED: Final = "succeeded"
HTTP_NOT_FOUND: Final = 404
HTTP_CONFLICT: Final = 409

# 统一注册表里云条的 `track` 值（P-474）。与 `canvas/workflow_registry.py` 的
# `TRACK_CLOUD` 同值；MCP 进程**不 import 服务端 canvas 包**（独立进程的依赖面），
# 所以这里留一份字面量，同值关系由 `tests/mcp_server/test_generation_local.py` 的
# 云条过滤用例守。
CLOUD_WORKFLOW_TRACK: Final = "cloud"

# 出网那几格的字面量（客户端按 `failure_presentation` 分流）。
FAILURE_PRESENTATION_STATUS_UNKNOWN: Final = "status_unknown"
DO_NOT_RESUBMIT_KEY: Final = "do_not_resubmit"
ERROR_CODE_UNKNOWN: Final = "unknown"
# 本工具自有的两条码：等超时 / 账本里查无。
ERROR_CODE_TIMEOUT: Final = "timeout"
ERROR_CODE_TASK_MISSING: Final = "task_not_found"

# ── 语音那一族的常数 ────────────────────────────────────────────────
DEFAULT_VOICE_ID: Final = "Friendly_Person"
DEFAULT_SPEECH_MODEL: Final = "speech-2.8-hd"
SEEDAUDIO_MODEL: Final = "seed-audio-1.0"
VENDOR_OFFICIAL: Final = "official"
VENDOR_SEEDAUDIO: Final = "seedaudio"
# P-80：直接调 handler 时可能收到下划线写法（`seed_audio_1.0`）；规范键去掉
# `-`/`_` 再比——正常 MCP 入口先被 schema 枚举挡住，但 handler 不能依赖那道门。
SEEDAUDIO_MODEL_KEY: Final = SEEDAUDIO_MODEL.replace("-", "").replace("_", "")
SEEDAUDIO_VENDOR_KEY: Final = VENDOR_SEEDAUDIO.replace("-", "").replace("_", "")
# P-49：**保留字**——"用服务端配好的那条轨"（服务端按 env `TTS_PROVIDER` 解析）。
# 官方支发它：选轨留在部署侧，工具不把轨名写死（`backend` 在云后端与本地轨上
# 各有各的名字，写死哪一个都会在另一种部署里错）。
BACKEND_AUTO: Final = "auto"
# 音色校验收到的两条前缀：`hub_` 与 `ttv` 开头的 id 直接放行。
TRUSTED_VOICE_ID_PREFIXES: Final = ("hub_", "ttv")

# `voice_id_source` 三档。
VOICE_ID_SOURCE_USER: Final = "user"

# P-58：SeedAudio 那条轨本包**没有落地**（服务端 `SPEECH_BACKEND_TRACKS`
# 只有 `minimax_tts` / `local`）。工具层在**任何 HTTP 之前**早退拒绝，消息点名当前
# 唯一可用的 vendor——别让 agent 按描述去选一条必然失败的轨。
# 两个 vendor 名用常量拼：消息是对 agent 的契约，字面量只在这里出现一次。
SEEDAUDIO_UNAVAILABLE_MESSAGE: Final = (
    f'Only vendor="{VENDOR_OFFICIAL}" is available; omit vendor or pass '
    f'vendor="{VENDOR_OFFICIAL}".'
)

# 官方支缺 `voice_id_source` 时的拒绝消息（对 agent 是契约）。
VOICE_SOURCE_REQUIRED_MESSAGE: Final = (
    "voice_id_source is required with explicit official voice_id(s)."
)

# 并发那一族的两句（注意它们**自带 `Error: ` 前缀**）。
MODELS_REQUIRED_MESSAGE: Final = "Error: models 里至少要有一个规范的 model_id。"
CONCURRENCY_QUERY_PREFIX: Final = "Error: 模型并发查询失败："

# `list_capabilities` 的外层那几格与本仓的 region 常量
# （`model_catalog.py` 的 `SINGLE_REGION`：本仓只有一个区域）。
CAPABILITIES_REGION: Final = "domestic"
MODALITY_ALL: Final = "all"

# ── P-405：本地工作流那一轨（`vendor="local"`）──────────────────────
#
# 背景：`model_id` 在本仓生成链里**就是工作流 id**（`engines/comfyui_engine.py` 拿它
# `library.load(...)`）。而本地货单声明的旋钮名与云端 `vendor_params` 的词表**不是
# 一套**：云端是 `16:9` 这样的短串、`quality`/`background`/`mode` 这类云专有键；货单
# 是节点落点名（`aspect_ratio` 在 `ResolutionSelector` 上要整串 `16:9 (Widescreen)`），
# 不认识的键 `WorkflowLibrary.inject` 会**响亮抛错**（`_resolve_landings` 找不到落点）。
#
# ★ 为什么这张表在本包、不在运行时读货单：本工具是网关的 HTTP 客户端，货单在网关那
#   一侧，而现有路由没有"读一份货单"的口（`GET /api/canvas/workflows` 只回
#   id/displayName/mediaType）。所以这里持一份静态表，一致性由
#   `tests/mcp_server/test_generation_local.py` 的**读盘对照用例**守着——货单改了表没跟上
#   就红（与 `web/src/canvas/cardParams.ts` 的 `CARD_PARAM_SPECS` 同一条规矩）。
LOCAL_VENDOR: Final = "local"

#: 云端短串 → `ResolutionSelector` 节点认的整串（8 档，源＝
#: `.stardust/object_info.json` 的 `ResolutionSelector.input.required.aspect_ratio[1].options`）。
#: 这张表只覆盖**本地**提交体；云 vendor 的 `vendor_params` 原样透传，一个字节不动。
LOCAL_ASPECT_RATIO_BY_SHORT: Final[dict[str, str]] = {
    "1:1": "1:1 (Square)",
    "2:3": "2:3 (Portrait Photo)",
    "3:2": "3:2 (Photo)",
    "3:4": "3:4 (Portrait Standard)",
    "4:3": "4:3 (Standard)",
    "9:16": "9:16 (Portrait Widescreen)",
    "16:9": "16:9 (Widescreen)",
    "21:9": "21:9 (Ultrawide)",
}

#: 本地工作流 id → 它的货单 `params` 声明的参数名（**逐项相等**由对照用例守着）。
#: `ignored_params` 里的名字**不在**这里：它们不生效，转发过去只会在 `inject` 那层
#: 撞"找不到落点"（例：`qwen_image_edit` 的 `aspect_ratio`）。
#:
#: ★ 覆盖面＝盘上**全部** `media_type` ∈ image/video 的货单，而不是只写 P-405 点名的
#: 四条：`list_capabilities` 会把它们全列进 image/video 菜单，agent 选中任何一条都会
#: 走到这两个提交体——表缺一行，它的旋钮就被静默丢（菜单里看得到、传参却没了）。
#: 四条验收件（`flux3_klein_t2i` / `qwen_image_edit` / `h3_t2v` / `h3_r2v`）在
#: `tests/mcp_server/test_generation_local.py` 里有各自的提交体用例。
LOCAL_WORKFLOW_PARAM_KEYS: Final[dict[str, frozenset[str]]] = {
    "birefnet_remove_bg": frozenset({"source", "image_paths"}),
    "flashvsr_upscale": frozenset(
        {
            "source",
            "width",
            "height",
            "seed",
            "scale",
            "kv_ratio",
            "local_range",
            "steps",
            "cfg",
            "sparse_ratio",
            "offload",
            "tiny_long",
            "output_prefix",
            "video_paths",
        }
    ),
    "flux3_klein_erase": frozenset(
        {"source", "image_paths", "prompt", "seed", "width", "height"}
    ),
    "flux3_klein_outpaint": frozenset({"source", "image_paths", "prompt", "seed"}),
    "flux3_klein_redraw": frozenset({"source", "image_paths", "prompt", "seed"}),
    "flux3_klein_remove_bg": frozenset({"source", "image_paths", "prompt"}),
    "flux3_klein_t2i": frozenset({"prompt", "aspect_ratio", "megapixels", "seed"}),
    "h3_lipsync": frozenset(
        {"seed", "source", "prompt", "duration", "audio", "video_paths", "audio_paths"}
    ),
    "h3_r2v": frozenset(
        {"seed", "prompt", "duration", "aspect_ratio", "megapixels", "image_paths"}
    ),
    "h3_t2v": frozenset(
        {"seed", "prompt", "duration", "aspect_ratio", "megapixels", "image_paths"}
    ),
    "iopaint_erase": frozenset({"source", "bbox", "image_paths"}),
    "qwen_image_edit": frozenset(
        {"source", "prompt", "mask", "image_paths", "largest_size"}
    ),
    "qwen_image_layered": frozenset(
        {
            "source",
            "prompt",
            "largest_size",
            "layers",
            "seed",
            "steps",
            "cfg",
            "unet_name",
            "clip_name",
            "vae_name",
            "output_prefix",
            "image_paths",
        }
    ),
    "qwen_image_outpaint": frozenset({"source", "image_paths"}),
    "realesrgan_enhance": frozenset(
        {"source", "image_paths", "target_width", "target_height"}
    ),
    "sdxl_inpaint_outpaint": frozenset(
        {
            "source",
            "image_paths",
            "prompt",
            "seed",
            "offset_left",
            "offset_top",
            "offset_right",
            "offset_bottom",
        }
    ),
}

#: `aspect_ratio` 这个键在本地轨的**唯一**名字（映射与丢弃都按它分叉）。
LOCAL_ASPECT_RATIO_KEY: Final = "aspect_ratio"


# ── 通用小件 ────────────────────────────────────────────────────────


def _text(value: Any) -> str | None:
    """非字符串按"没给"处理。"""
    return value if isinstance(value, str) else None


def _string_list(value: Any) -> list[str]:
    """把"串或串数组"摊成一维字符串列表（非串元素跳过）。"""
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [entry for entry in value if isinstance(entry, str)]
    return []


def _local_aspect_ratio(value: Any) -> str | None:
    """云端的短串 → 节点侧 `ResolutionSelector` 认的整串；若映射不了（`adaptive` / 空串 / 非串）⇒ `None`。

    Why 整串也收：直接调 handler（不经 schema）的路径可能已把值归一过；整串本身
    就是节点认得的形状，再拦一次只会制造"同一件事两种说法"。
    """
    if not isinstance(value, str):
        return None
    mapped = LOCAL_ASPECT_RATIO_BY_SHORT.get(value)
    if mapped is not None:
        return mapped
    return value if value in LOCAL_ASPECT_RATIO_BY_SHORT.values() else None


def _local_submit_params(
    tool: str, model_id: str | None, candidates: Mapping[str, Any]
) -> dict[str, Any]:
    """本地轨的 `params`：**只保留货单声明过的键**，`aspect_ratio` 顺带映射成整串。

    - 货单未声明的键（云端专有：`quality` / `background` / `stylize` / `mode` /
      `resolution` …）⇒ **丢弃并记一条 warning**（不悄悄：不能让"用户以为传了、实际
      没传"的口子留着）。warning 只报**键名**、不报值——值可能含用户提示词/凭据。
    - `aspect_ratio` 映射不了的情形（云端存在、本地节点没有的 `adaptive` / 空串）同样丢弃。
    - 未知本地 id（不在 `LOCAL_WORKFLOW_PARAM_KEYS`）⇒ 允许集为空：全部旋钮都丢弃并
      留痕。它仍会走到引擎的 `library.load` 闸，由该层给出可读的 `workflow-unusable`。
    """
    allowed = LOCAL_WORKFLOW_PARAM_KEYS.get(model_id or "", frozenset())
    params: dict[str, Any] = {}
    dropped: list[str] = []
    for key, value in candidates.items():
        if key not in allowed:
            dropped.append(key)
            continue
        if key == LOCAL_ASPECT_RATIO_KEY:
            mapped = _local_aspect_ratio(value)
            if mapped is None:
                dropped.append(key)
                continue
            params[key] = mapped
            continue
        params[key] = value
    if dropped:
        logger.warning(
            "%s：本地工作流 %r 的货单不认这些旋钮，已丢弃（警告只列键名，不带值）：%s",
            tool,
            model_id,
            ", ".join(sorted(dropped)),
        )
    return params


def _normalized_identifier(value: str | None) -> str:
    """`trim_text` 之后接 lower、再剥掉 `-` 与 `_`（P-58 与 P-80 的规范化比较口径；`None` ⇒ 空串）。

    Why 三步缺一：`trim_text` 与 JavaScript 的 `trim()` 对齐（覆盖那 25 个码位）；`lower` 会把
    `SeedAudio` 与 `SEED-AUDIO-1.0` 归一成同一个规范值；去掉分隔符后，直接调 handler 时
    收到的 `seed_audio_1.0` 也能认出是同一条轨——schema 枚举管不到直接调函数的路径，
    而"只差大小写/下划线便悄悄落回 official"正是 P-58/P-80 要堵的洞。
    """
    if value is None:
        return ""
    return trim_text(value).lower().replace("-", "").replace("_", "")


def _failure_from_route(error: Exception) -> dict[str, Any]:
    """路由拒绝 → 失败体（**终态**：`isError: true`）。

    两族错误各具形状（见 `errors.py`）：路由拒绝带的是 `{code, message}`、形状破裂带的是
    `{context, detail}`——**分开取**，不要用 `getattr` 抹成一格（抹平会误把"契约破裂"
    报成一条没有码的路由拒绝）。
    """
    if isinstance(error, CanvasRouteError):
        failure: dict[str, Any] = {
            "ok": False,
            "error": error.message,
            "error_code": error.code or ERROR_CODE_UNKNOWN,
        }
        # P-57：旧三键保持不变，结构化三键**只增**（缺省不写 null）。
        if error.retryable is not None:
            failure["retryable"] = error.retryable
        if error.upstream_status is not None:
            failure["upstream_status"] = error.upstream_status
        if error.upstream_code is not None:
            failure["upstream_code"] = error.upstream_code
        return failure
    if isinstance(error, CanvasResponseShapeError):
        return {
            "ok": False,
            "error": error.describe(),
            "error_code": ERROR_CODE_UNKNOWN,
        }
    return {"ok": False, "error": str(error), "error_code": ERROR_CODE_UNKNOWN}


def _warn_unconsumed(
    tool: str, arguments: Mapping[str, Any], keys: Sequence[str]
) -> None:
    """给"收下却不生效"的键记一条 warning（与路由那批 `_unconsumed_fields` 同一规矩）。

    Why 不静默：被悄悄丢掉的旋钮，在 agent 那边会表现为"我明明传了"——而那是要
    看片才能发现的。这里至少让服务端日志留一句话。
    """
    present = [key for key in keys if arguments.get(key) is not None]
    if present:
        logger.warning(
            "%s：%s 收下但不生效（见工具模块头的说明）", tool, ", ".join(present)
        )


def _unknown_failure(message: str) -> dict[str, Any]:
    """未知失败所出的体：`unknown` ＋ `status_unknown`（状态不明，不要重发）。"""
    return {
        "ok": False,
        "error": message,
        "error_code": ERROR_CODE_UNKNOWN,
        "failure_presentation": FAILURE_PRESENTATION_STATUS_UNKNOWN,
        DO_NOT_RESUBMIT_KEY: True,
    }


def _generation_reply(structured: Mapping[str, Any]) -> Any:
    """把一份失败体翻成结果：`status_unknown` 一族 **`isError: false`**。

    Why：非终态的判据正是 `recoverable` / `status_unknown` 两档——"状态不明、别重发"
    并不是"这次失败了"，客户端对两者的处置不同（前者等着看，后者改参数/换模型）。
    """
    is_error = structured.get("failure_presentation") != FAILURE_PRESENTATION_STATUS_UNKNOWN
    return generation_error_result(structured, is_error=is_error)


# ── 轮询（生成两件共用）──────────────────────────────────────────────


async def _await_generation_task(
    client: CanvasHttpClient,
    task_id: str,
    *,
    deadline_seconds: float = GENERATION_WAIT_DEADLINE_SECONDS,
    poll_interval_seconds: float = GENERATION_POLL_INTERVAL_SECONDS,
) -> dict[str, Any]:
    """轮询 A4 查询口直到终态（或到达时限）。

    回五格之一：`{"state": "succeeded"|"timeout"|"not_found"|"conflict"|"error", …}`。
    **每一步判据都可读**：

    | 查询口返回 | 判读 |
    |---|---|
    | 200 且 `status=="succeeded"` | 判定为终态成功（带 `outputs`） |
    | 200 且 `status=="processing"` | 仍在跑（继续等） |
    | 200 ＋ 其他 `status`（含缺键） | **继续等**（没有证据说它停了，就不当终态） |
    | 404 | 台账与落点皆无它 ⇒ 查无（很可能"失败已被清账"，见下） |
    | 409 | 属终态拒绝（同步后端 / 文本任务），并带原因 |
    """
    deadline = time.monotonic() + deadline_seconds
    while True:
        status_code, payload = await client.query_task(task_id)
        body: Mapping[str, Any] = payload if isinstance(payload, Mapping) else {}
        if status_code == HTTP_NOT_FOUND:
            return {"state": "not_found"}
        if status_code == HTTP_CONFLICT:
            return {
                "state": "conflict",
                "error": body.get("error"),
                "error_code": body.get("error_code"),
            }
        if status_code // 100 == 2:
            status = body.get("status")
            if status == TASK_STATUS_SUCCEEDED:
                return {"state": "succeeded", "outputs": _task_outputs(body)}
            if status != TASK_STATUS_PROCESSING:
                logger.warning(
                    "生成轮询：task_id=%s 的查询口回了没见过的 status=%r——按「还在跑」处置",
                    task_id,
                    status,
                )
        else:
            return {"state": "error", "http_status": status_code}
        if time.monotonic() >= deadline:
            return {"state": "timeout"}
        await asyncio.sleep(
            min(poll_interval_seconds, max(0.0, deadline - time.monotonic()))
        )


def _task_outputs(body: Mapping[str, Any]) -> list[str]:
    """从 A4 成功体中提取产物路径（`result.outputs`，缺失时再看 `asset.paths`）。"""
    result = body.get("result")
    if isinstance(result, Mapping):
        outputs = result.get("outputs")
        if isinstance(outputs, list):
            return [entry for entry in outputs if isinstance(entry, str)]
    asset = body.get("asset")
    if isinstance(asset, Mapping):
        paths = asset.get("paths")
        if isinstance(paths, list):
            return [entry for entry in paths if isinstance(entry, str)]
    return []


def _await_failure(task_id: str, outcome: Mapping[str, Any]) -> dict[str, Any]:
    """把等待结果里那几格翻成失败体（三种"没有好结果"的落法）。"""
    state = outcome.get("state")
    if state == "timeout":
        return {
            "ok": False,
            "error": (
                f"generation did not finish within {int(GENERATION_WAIT_DEADLINE_SECONDS)}s; "
                f"task_id={task_id} is still running — poll again later rather than "
                "resubmit."
            ),
            "error_code": ERROR_CODE_TIMEOUT,
            "failure_presentation": FAILURE_PRESENTATION_STATUS_UNKNOWN,
            DO_NOT_RESUBMIT_KEY: True,
        }
    if state == "not_found":
        return {
            "ok": False,
            "error": (
                f"generation task {task_id} has departed the ledger — neither a record nor a landed "
                "output remains: the run either failed and got settled, or never started. "
                "Never resubmit blindly — inspect the canvas plus the server log first."
            ),
            "error_code": ERROR_CODE_TASK_MISSING,
            "failure_presentation": FAILURE_PRESENTATION_STATUS_UNKNOWN,
            DO_NOT_RESUBMIT_KEY: True,
        }
    if state == "conflict":
        return {
            "ok": False,
            "error": _text(outcome.get("error")) or "生成任务被拒绝",
            "error_code": _text(outcome.get("error_code")) or ERROR_CODE_UNKNOWN,
        }
    return _unknown_failure(
        f"生成任务 {task_id} 查询失败（HTTP {outcome.get('http_status')}）"
    )


async def _submit_and_wait(
    client: CanvasHttpClient, *, submit: Any, task_id_key: str = "task_id"
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """提交 → 取 `task_id` → 等终态。回 `(成功体, 失败体)`（恰有一个非 `None`）。

    提交那一跳失败（路由拒绝 / 连不上）会当场折成失败体；成功则进入终态等待。
    """
    try:
        submission = await submit()
    except CanvasServerUnreachableError as error:
        return None, _unknown_failure(f"生成任务提交失败：{error.describe()}")
    except (CanvasRouteError, CanvasResponseShapeError) as error:
        return None, _failure_from_route(error)
    task_id = submission.get(task_id_key)
    if not isinstance(task_id, str) or task_id == "":
        raise CanvasResponseShapeError(
            context="generation submit",
            detail=f"the submit route answered without a usable {task_id_key!r}",
        )
    outcome = await _await_generation_task(client, task_id)
    if outcome.get("state") != "succeeded":
        return None, _await_failure(task_id, outcome)
    return {"task_id": task_id, "outputs": outcome.get("outputs") or []}, None


# ── `generate_image` / `generate_video` ─────────────────────────────


def _image_submit_body(arguments: Mapping[str, Any]) -> dict[str, Any]:
    """入参怎么落到提交口的载荷（映射逐条见模块头第 3 节）。

    - `vendor` 归一后写 `backend`（本仓库链的轨键；引擎后端由路由负责）
    - `model_id` → `model_id`（⚠️ 本仓库链里它表示**工作流 id**）
    - `prompt` / `prompts[]` 归一为 `prompt`（当 `count>1` 时交由路由自行拒：此处只支持一条活）
    - `filename` 或 `filenames[]` → `filename`
    - `vendor_params`（其中含 `aspect_ratio` 等）映射到 `params`（本仓库链的旋钮表：
      落点取决于工作流货单 / `<节点id>.<输入名>` 约定，找不到则由引擎抛可读错误，
      见模块头第 3 节）
    - `image_paths` 原样进 `image_paths`
    - `count` 原样进 `count`（>1 那条由路由回 409 `BATCH_NOT_SUPPORTED_USE_SYNC`）

    ★ 本地轨的 P-405：`vendor="local"` 时 `params` 仅保留**工作流货单声明过的键**（表见
    `LOCAL_WORKFLOW_PARAM_KEYS`），`aspect_ratio` 短串映射成节点认的整串；云端专有
    旋钮记 warning 此后丢弃。`image_paths` / `prompt` / `filename` 仍走 body——它们
    属于提交口的通用格，并非 vendor 旋钮。

    ⚠️ **收下但不生效**（写 debug 日志，不静默丢弃）：`aspect_ratio_source` /
    `aspect_ratio_evidence`（网关侧"证据链"的闸，本仓生成链没有这一层）、
    `order` / `orders`（用于给画布分组自动排序；提交口没有这一格）。
    """
    body: dict[str, Any] = {}
    vendor = _text(arguments.get("vendor"))
    if vendor is not None:
        body["backend"] = vendor
    model_id = _text(arguments.get("model_id"))
    if model_id is not None:
        body["model_id"] = model_id
    prompts = arguments.get("prompts")
    if isinstance(prompts, list) and prompts and isinstance(prompts[0], str):
        body["prompt"] = prompts[0]
    elif isinstance(arguments.get("prompt"), str):
        body["prompt"] = arguments["prompt"]
    filenames = arguments.get("filenames")
    if isinstance(filenames, list) and filenames and isinstance(filenames[0], str):
        body["filename"] = filenames[0]
    elif isinstance(arguments.get("filename"), str):
        body["filename"] = arguments["filename"]
    vendor_params = arguments.get("vendor_params")
    if isinstance(vendor_params, Mapping):
        if vendor == LOCAL_VENDOR:
            local_params = _local_submit_params(
                "generate_image", model_id, vendor_params
            )
            if local_params:
                body["params"] = local_params
        else:
            body["params"] = dict(vendor_params)
    image_paths = arguments.get("image_paths")
    if isinstance(image_paths, list):
        body["image_paths"] = list(image_paths)
    count = arguments.get("count")
    if count is not None:
        body["count"] = count
    _warn_unconsumed(
        "generate_image",
        arguments,
        ("aspect_ratio_source", "aspect_ratio_evidence", "order", "orders"),
    )
    return body


def _image_length_problems(arguments: Mapping[str, Any]) -> list[str]:
    """三条长度对齐闸（`prompts` / `filenames` / `orders` 的长度都必须等于 `count`）。

    `count` 缺省取 1。
    """
    count = arguments.get("count")
    resolved_count = count if isinstance(count, int) and not isinstance(count, bool) else 1
    problems: list[str] = []
    for key, label in (("prompts", "prompts"), ("filenames", "filenames"), ("orders", "orders")):
        value = arguments.get(key)
        if isinstance(value, list) and len(value) != resolved_count:
            problems.append(
                f"{label} length ({len(value)}) must match count ({resolved_count})."
            )
    return problems


async def generate_image(client: CanvasHttpClient, arguments: Mapping[str, Any]) -> Any:
    """`generate_image`：翻译入参 → 提交 → 等待出图。"""
    problems = _image_length_problems(arguments)
    if problems:
        return plain_error_result(problems[0])

    body = _image_submit_body(arguments)
    success, failure = await _submit_and_wait(
        client, submit=lambda: client.submit_image(body)
    )
    if failure is not None:
        return _generation_reply(failure)
    outputs = list(success["outputs"]) if success else []
    structured: dict[str, Any] = {"ok": True}
    if outputs:
        structured["path"] = outputs[0]
        if len(outputs) > 1:
            structured["paths"] = outputs
    return structured_result(structured)


def _video_reference_conflict(arguments: Mapping[str, Any]) -> str | None:
    """`first_frame_image`/`last_frame_image` 与参考媒体字段互斥。"""
    if not arguments.get("first_frame_image") and not arguments.get("last_frame_image"):
        return None
    conflicting = [
        field
        for field in ("reference_image_paths", "reference_video_urls", "reference_audio_urls")
        if isinstance(arguments.get(field), list) and arguments.get(field)
    ]
    if not conflicting:
        return None
    listed = ", ".join(f"`{field}`" for field in conflicting)
    return (
        "`first_frame_image`/`last_frame_image` cannot be combined with reference media "
        f"fields: {listed}. Remove the reference media when using explicit keyframes, or "
        "remove the frame inputs and use a reference-media mode."
    )


def _video_misplaced_params(arguments: Mapping[str, Any]) -> str | None:
    """供应商旋钮被写到了顶层。

    判据面 = `VIDEO_VENDOR_PARAMS_SCHEMA` 的键；`mode` 被刻意排除（它在顶层与
    `vendor_params` 里含义不同）。
    """
    known = set(VIDEO_VENDOR_PARAMS_SCHEMA.get("properties") or {})
    known.discard("mode")
    misplaced = sorted(key for key in arguments if key in known)
    if not misplaced:
        return None
    listed = ", ".join(f"`{key}`" for key in misplaced)
    targets = ", ".join(
        f"`vendor_params.aspect_ratio`" if key == "ratio" else f"`vendor_params.{key}`"
        for key in misplaced
    )
    return (
        "Video vendor parameters must be nested under `vendor_params`; received top-level "
        f"{listed}. Move them to {targets}. Generation was not submitted."
    )


def _video_submit_body(arguments: Mapping[str, Any]) -> dict[str, Any]:
    """入参 → 提交口的载荷。

    | 入参 | 进入提交体的哪一格 |
    |---|---|
    | `vendor` | 归一后写 `backend` |
    | `model_id` | 原样写 `model_id`（⚠️ 工作流 id） |
    | `prompt` | 原样写 `prompt` |
    | `filename` | 原样写 `filename` |
    | `mode` / `duration` / `vendor_params` | 合并进 `params`（同一张旋钮表） |
    | `first_frame_image` ＋ `reference_image_paths` | 合流到 `image_paths` |
    | `reference_video_urls` ＋ `video_url` | 合流到 `video_paths` |
    | `reference_audio_urls` ＋ `audio_path` | 合流到 `audio_paths`（⚠️ 此口对音频参考回 400，见路由那道闸） |

    ★ P-405 `vendor="local"`：`params` 仅保留**工作流货单声明过的键**（表见
    `LOCAL_WORKFLOW_PARAM_KEYS`），`aspect_ratio` 的短串会映射成节点认得的整串；h3 货单
    未含的 `mode` / `resolution` 等云端键记 warning 此后丢弃。三个 path 桶仍走 body：
    它们属于引擎的参考素材通路（上传后按货单落点注入），并非 vendor 旋钮。
    """
    body: dict[str, Any] = {}
    vendor = _text(arguments.get("vendor"))
    if vendor is not None:
        body["backend"] = vendor
    model_id = _text(arguments.get("model_id"))
    if model_id is not None:
        body["model_id"] = model_id
    if isinstance(arguments.get("prompt"), str):
        body["prompt"] = arguments["prompt"]
    if isinstance(arguments.get("filename"), str):
        body["filename"] = arguments["filename"]
    params: dict[str, Any] = {}
    vendor_params = arguments.get("vendor_params")
    if vendor == LOCAL_VENDOR:
        candidates: dict[str, Any] = {}
        if isinstance(vendor_params, Mapping):
            candidates.update(vendor_params)
        if isinstance(arguments.get("mode"), str):
            candidates["mode"] = arguments["mode"]
        if arguments.get("duration") is not None:
            candidates["duration"] = arguments["duration"]
        local_params = _local_submit_params("generate_video", model_id, candidates)
        if local_params:
            body["params"] = local_params
    else:
        if isinstance(vendor_params, Mapping):
            params.update(vendor_params)
        if isinstance(arguments.get("mode"), str):
            params["mode"] = arguments["mode"]
        if arguments.get("duration") is not None:
            params["duration"] = arguments["duration"]
        if params:
            body["params"] = params
    image_paths = _video_image_paths(arguments)
    if image_paths:
        body["image_paths"] = image_paths
    video_paths = _video_paths(arguments)
    if video_paths:
        body["video_paths"] = video_paths
    audio_paths = _video_audio_paths(arguments)
    if audio_paths:
        body["audio_paths"] = audio_paths
    _warn_unconsumed("generate_video", arguments, ("order",))
    return body


def _video_image_paths(arguments: Mapping[str, Any]) -> list[str]:
    """首帧/尾帧与参考图两个桶汇合（顺序：首帧、尾帧、参考图）。"""
    paths: list[str] = []
    for key in ("first_frame_image", "last_frame_image"):
        value = _text(arguments.get(key))
        if value:
            paths.append(value)
    paths.extend(_string_list(arguments.get("reference_image_paths")))
    return paths


def _video_paths(arguments: Mapping[str, Any]) -> list[str]:
    """驱动视频与参考视频两个桶汇合。"""
    paths = _string_list(arguments.get("reference_video_urls"))
    value = _text(arguments.get("video_url"))
    if value:
        paths.append(value)
    return paths


def _video_audio_paths(arguments: Mapping[str, Any]) -> list[str]:
    """驱动音频与参考音频两个桶汇合。"""
    paths = _string_list(arguments.get("reference_audio_urls"))
    value = _text(arguments.get("audio_path"))
    if value:
        paths.append(value)
    return paths


async def generate_video(client: CanvasHttpClient, arguments: Mapping[str, Any]) -> Any:
    """`generate_video`：先过两道入参闸 → 翻译 → 提交 → 等待出片。"""
    conflict = _video_reference_conflict(arguments)
    if conflict is not None:
        return plain_error_result(conflict)
    misplaced = _video_misplaced_params(arguments)
    if misplaced is not None:
        return plain_error_result(misplaced)

    body = _video_submit_body(arguments)
    success, failure = await _submit_and_wait(
        client, submit=lambda: client.submit_video(body)
    )
    if failure is not None:
        return _generation_reply(failure)
    outputs = list(success["outputs"]) if success else []
    structured: dict[str, Any] = {"ok": True}
    if outputs:
        structured["path"] = outputs[0]
    params = body.get("params")
    if isinstance(params, Mapping) and params:
        structured["effective_params"] = {
            key: value for key, value in params.items() if isinstance(value, str)
        }
    return structured_result(structured)


# ── `generate_audio_speech` ─────────────────────────────────────────


async def _loud_voice_ids(client: CanvasHttpClient) -> list[dict[str, Any]]:
    """拉取一次音色目录。"""
    voices = await client.list_voices()
    return [dict(voice) for voice in voices if isinstance(voice, Mapping)]


def _voice_error(voice_id: str, voices: Sequence[Mapping[str, Any]]) -> str | None:
    """音色校验的判据：带建议句。

    三档放行：`Friendly_Person`、`hub_` / `ttv` 开头、或目录里确实存在。
    目录是空表 ⇒ **不校验**。
    """
    if not voices:
        return None
    if voice_id == DEFAULT_VOICE_ID or voice_id.startswith(TRUSTED_VOICE_ID_PREFIXES):
        return None
    known: list[Mapping[str, Any]] = [
        voice
        for voice in voices
        if isinstance(voice.get("voice_id"), str)
    ]
    if any(voice.get("voice_id") == voice_id for voice in known):
        return None
    needle = voice_id.lower()
    suggestions = [
        voice
        for voice in known
        if needle in str(voice.get("voice_id")).lower()
        or str(voice.get("voice_id")).lower() in needle
    ][:5]
    suggestion_text = (
        "\n猜你要找："
        + ", ".join(
            f"{voice.get('voice_id')} ({voice.get('name')}, {voice.get('language')})"
            for voice in suggestions
        )
        if suggestions
        else "\n可调用 get_voice_id 查找可用音色。"
    )
    # 找不到音色时的返回文案（对 agent 是契约）。
    return (
        f'Error: voice_id "{voice_id}" 不在当前音色目录中。'
        f"{suggestion_text}"
    )


def _speech_array(
    name: str, value: Any, fallback: Any, length: int
) -> tuple[list[Any], str | None]:
    """把"单值或数组"摊成定长数组：缺失 ⇒ 用 fallback 填满；数组 ⇒ 长度必须一致。"""
    if value is None:
        return [fallback] * length, None
    if isinstance(value, list):
        if len(value) != length:
            return [], (
                f"{name} length ({len(value)}) does not match texts length ({length})."
            )
        return list(value), None
    return [value] * length, None


def _speech_params_body(
    *, text: str, model: str, voice_id: str, filename: str, index: int,
    count: int, arguments: Mapping[str, Any],
) -> dict[str, Any]:
    """单条 text 的提交体。

    `backend` 一律发保留字 `auto`（P-49：由服务端按 env `TTS_PROVIDER` 选择轨道）。
    P-58 之后 SeedAudio 支已在工具层早退拒绝，这里只剩官方支这一条路。
    """
    speeds, _ = _speech_array("speeds", arguments.get("speeds"), None, count)
    vols, _ = _speech_array("vols", arguments.get("vols"), None, count)
    pitches, _ = _speech_array("pitches", arguments.get("pitches"), None, count)
    emotions, _ = _speech_array("emotions", arguments.get("emotions"), None, count)

    params: dict[str, Any] = {
        "model_name": model,
        "voice_id": voice_id,
        "speed": str(speeds[index] if index < len(speeds) and speeds[index] is not None else 1),
        "language_boost": _text(arguments.get("language_boost")) or "auto",
    }
    emotion = emotions[index] if index < len(emotions) else None
    if isinstance(emotion, str) and emotion:
        params["emotion"] = emotion
    if index < len(vols) and vols[index] is not None:
        params["vol"] = str(vols[index])
    if index < len(pitches) and pitches[index] is not None:
        params["pitch"] = str(pitches[index])
    # 两格 JSON 串（路由那侧按 JSON 串解）。
    pronunciation = arguments.get("pronunciation_dict")
    if isinstance(pronunciation, Mapping):
        params["pronunciation_dict"] = compact_json(pronunciation)
    voice_modify = arguments.get("voice_modify")
    if isinstance(voice_modify, Mapping):
        params["voice_modify"] = compact_json(voice_modify)
    return {
        "backend": BACKEND_AUTO,
        "prompt": text,
        "filename": filename,
        "params": params,
    }


async def generate_audio_speech(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> Any:
    """`generate_audio_speech`：自检 → 逐条合成 → 产出 `{ok, path, duration, subtitle_path?}`。"""
    raw_texts = arguments.get("texts")
    if isinstance(raw_texts, str):
        texts = [raw_texts]
    elif isinstance(raw_texts, list) and all(isinstance(item, str) for item in raw_texts):
        texts = list(raw_texts)
    else:
        return plain_error_result("texts must be provided as a string or as a list of strings.")
    if not texts:
        return plain_error_result("texts must include at least one item.")
    count = len(texts)

    model_name = _text(arguments.get("model_name"))
    vendor = _text(arguments.get("vendor"))

    # P-58：**规范化后**（trim_text + lower）认出 SeedAudio 就早退拒绝。
    # Why 放在这里、早于一切校验与副作用：服务端轨表 `SPEECH_BACKEND_TRACKS` 没有
    # seedaudio，若把它静默归一到 `backend:"minimax_tts"` 发出去，那是一次
    # 必然失败的合成尝试，还先拉了音色目录。拒绝点必须在**任何 HTTP 之前**：
    # 零请求、零占位卡、零账本、零上传。
    if (
        _normalized_identifier(vendor) == SEEDAUDIO_VENDOR_KEY
        or _normalized_identifier(model_name) == SEEDAUDIO_MODEL_KEY
    ):
        return plain_error_result(SEEDAUDIO_UNAVAILABLE_MESSAGE)

    resolved_model = model_name or DEFAULT_SPEECH_MODEL

    # ── 官方支 ─────────────────────────────────────────────────
    has_explicit_voice = arguments.get("voice_ids") is not None or arguments.get("voice_id") is not None
    voice_source = _text(arguments.get("voice_id_source"))
    if has_explicit_voice and not voice_source:
        return plain_error_result(VOICE_SOURCE_REQUIRED_MESSAGE)

    if arguments.get("voice_ids") is not None:
        voices, error = _speech_array(
            "voice_ids", arguments.get("voice_ids"), None, count
        )
        if error is not None:
            return plain_error_result(error)
        voices = [
            entry if isinstance(entry, str) else DEFAULT_VOICE_ID for entry in voices
        ]
    elif _text(arguments.get("voice_id")):
        voices = [_text(arguments.get("voice_id"))] * count
    else:
        voices = [DEFAULT_VOICE_ID] * count

    filenames_value = arguments.get("filenames")
    if filenames_value is not None:
        filenames, error = _speech_array("filenames", filenames_value, None, count)
        if error is not None:
            return plain_error_result(error)
    elif _text(arguments.get("filename")):
        filenames = [_text(arguments.get("filename"))] * count
    else:
        filenames = []
    if len(filenames) != count:
        return plain_error_result(
            f"filenames length ({len(filenames)}) does not match texts length ({count}). "
            "Pass either `filename` (single) or `filenames` (length=texts)."
        )

    for name in ("speeds", "vols", "pitches", "emotions"):
        _, error = _speech_array(name, arguments.get(name), None, count)
        if error is not None:
            return plain_error_result(error)

    if voice_source != VOICE_ID_SOURCE_USER:
        try:
            catalog = await _loud_voice_ids(client)
        except (CanvasRouteError, CanvasResponseShapeError, CanvasServerUnreachableError) as error:
            # 取不到音色表时**照旧用空表语义**（不校验、不失败）；这里同样不拦，
            # 但**留痕**（禁止静默失败）——校验是增强，不是通行证。
            logger.warning("音色目录取不到，本次跳过音色校验：%s", error)
        else:
            for unique_voice in dict.fromkeys(voices):
                problem = _voice_error(unique_voice, catalog)
                if problem is not None:
                    return plain_error_result(problem)

    # P-49：官方支发保留字 `auto`（服务端按 env `TTS_PROVIDER` 选轨）。
    # P-58 之后 SeedAudio 支已在上面的早退点消失，这里只剩官方支一条路。
    results = await asyncio.gather(
        *(
            _speak_one(
                client,
                text=texts[index],
                filename=filenames[index],
                index=index,
                count=count,
                arguments=arguments,
                model=resolved_model,
                voice_id=voices[index],
            )
            for index in range(count)
        ),
        return_exceptions=True,
    )
    normalized = [
        entry if isinstance(entry, Mapping) else _unknown_failure(f"语音生成失败：{entry}")
        for entry in results
    ]
    if count == 1:
        entry = normalized[0]
        if entry.get("ok") is True:
            return structured_result(entry)
        return _generation_reply(entry)
    failures = [entry for entry in normalized if not entry.get("ok")]
    structured: dict[str, Any] = {"ok": not failures, "results": normalized}
    if any(
        entry.get("error_code") == "billing_insufficient_balance" for entry in failures
    ):
        structured["error_code"] = "billing_insufficient_balance"
    if failures:
        # 失败一律按终态收口："recoverable" 那一档要网关的判词，本仓这条链不回
        # 那种东西。
        structured["failure_presentation"] = "terminal"
    return structured_result(structured)


async def _speak_one(
    client: CanvasHttpClient,
    *,
    text: str,
    filename: str,
    index: int,
    count: int,
    arguments: Mapping[str, Any],
    model: str,
    voice_id: str,
) -> dict[str, Any]:
    """单条 text 的合成（提交 ＋ 失败体翻译）。"""
    body = _speech_params_body(
        text=text,
        model=model,
        voice_id=voice_id,
        filename=filename,
        index=index,
        count=count,
        arguments=arguments,
    )
    try:
        result = await client.generate_speech(body)
    except CanvasServerUnreachableError as error:
        return _unknown_failure(f"语音生成失败：{error.describe()}")
    except (CanvasRouteError, CanvasResponseShapeError) as error:
        return _failure_from_route(error)
    if result.get("ok") is not True:
        # 同步口的"未知后端"那一支就是 **201 ＋ `{ok:false, error, error_code}`**
        # ——码照原样出网，不改写成别的句子。
        failure = _failure_from_route(
            CanvasRouteError(
                status_code=201,
                code=_text(result.get("error_code")),
                message=_text(result.get("error")) or "语音合成失败",
            )
        )
        return failure
    structured: dict[str, Any] = {
        "ok": True,
        "path": result.get("path"),
        "duration": result.get("duration") if result.get("duration") is not None else 0,
    }
    subtitle_path = result.get("subtitle_path")
    if isinstance(subtitle_path, str) and subtitle_path:
        structured["subtitle_path"] = subtitle_path
    # P-49：服务端回的实际生效后端名（`local`／`minimax_tts`），透传不改写；
    # 旧字段（ok/path/duration/subtitle_path）一个字不动，新增键往后加。
    backend_used = result.get("backend_used")
    if isinstance(backend_used, str) and backend_used:
        structured["backend_used"] = backend_used
    return structured


# ── `list_capabilities` ─────────────────────────────────────────────


def _without_seedaudio(entries: Sequence[Any]) -> list[Any]:
    """P-58：把 `backend == "seedaudio"` 的条目从 `audio.tts` 清单里滤掉。

    ★ 能力清单**不得列出** seedaudio：这条轨还没落地（`generate_audio_speech` 对
    seedaudio 早退拒绝）。若仍把 `seed-audio-1.0` 列进"可用 vendor"，agent 就会选到
    一条必败的路。`/api/models/speech` 本身保持不变——改的是能力清单的说法，
    而非模型表。
    """
    return [
        entry
        for entry in entries
        if not (isinstance(entry, Mapping) and entry.get("backend") == VENDOR_SEEDAUDIO)
    ]


def _vendor_entries(
    entries: Sequence[Any], limits: Mapping[str, int]
) -> list[dict[str, Any]]:
    """一串模型条目 → `[{vendor, models, task_concurrency}]`（以 backend 分组，保持首次出现序）。

    ★ 分组键使用 `backend`：本地条目自带的后端名直接作为组名——没有独立的
    vendor 分组表需要对齐。
    `models` 用条目的 `id`——它**正是** `/api/v1/models/concurrency/usage` 认的键
    （`model_catalog.py` 的 `concurrency_limit_items` 以 `entry["id"]` 充当 `model`），同源。
    """
    grouped: dict[str, list[str]] = {}
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        vendor = entry.get("backend")
        model = entry.get("id")
        if not isinstance(vendor, str) or not isinstance(model, str):
            continue
        grouped.setdefault(vendor, []).append(model)
    return [
        {
            "vendor": vendor,
            "models": models,
            # 并发格的形状：未记录的模型 ⇒ `limit = 0`、`limited = false`。
            "task_concurrency": {
                "usage_is_dynamic": True,
                "models": {
                    model: {
                        "limited": limits.get(model, 0) > 0,
                        "limit": limits.get(model, 0),
                    }
                    for model in models
                },
            },
        }
        for vendor, models in grouped.items()
    ]


def _limits_map(items: Sequence[Any]) -> dict[str, int]:
    """把并发上限条目转成 `{model: max(0, trunc(total_concurrency))}`。"""
    limits: dict[str, int] = {}
    for item in items:
        if not isinstance(item, Mapping):
            continue
        model = item.get("model")
        if not isinstance(model, str) or trim_text(model) == "":
            continue
        raw = item.get("total_concurrency")
        number = raw if isinstance(raw, (int, float)) and not isinstance(raw, bool) else 0
        limits[trim_text(model)] = max(0, int(number))
    return limits


def _local_workflow_ids_by_media(workflows: Sequence[Any]) -> dict[str, list[str]]:
    """把 `GET /api/canvas/workflows` 的清单整理成 `{"image": [id…], "video": [id…]}`（P-405）。

    仅收 `mediaType` **恰好**为 `image` 或 `video` 的条目：其他类型归别的口消费，不进入
    生成面。`mediaType` 缺失 / 非字符串 / 空串 ⇒ **跳过并留痕**——不替它猜类型
    （猜错就把音频工作流摆进图片菜单，而整条链上不会有任何一处报错）。

    ★ P-474：`track:"cloud"` 的条目要**跳过**。选型面（`node` 工具的 `modelId`）虽已
    放行云条目，但**执行器尚未接**；本清单的 vendor 是 `"local"`，列进云模型等于
    谎报"本地可执行"（agent 会在 `generate_*` 上撞到 workflow-unusable）。
    云条目的发现面就是 `GET /api/canvas/workflows` 本身（供前端菜单），不在本工具里。
    """
    grouped: dict[str, list[str]] = {"image": [], "video": []}
    for item in workflows:
        if not isinstance(item, Mapping):
            logger.warning(
                "list_capabilities：本地工作流清单里有一条不是对象（%s），跳过",
                type(item).__name__,
            )
            continue
        if item.get("track") == CLOUD_WORKFLOW_TRACK:
            continue
        workflow_id = item.get("workflowId")
        if not isinstance(workflow_id, str) or trim_text(workflow_id) == "":
            logger.warning(
                "list_capabilities：本地工作流条目没有可用的 workflowId（%r），跳过",
                workflow_id,
            )
            continue
        media_type = item.get("mediaType")
        if not isinstance(media_type, str) or trim_text(media_type) == "":
            logger.warning(
                "list_capabilities：本地工作流 %s 没有声明 mediaType，跳过", workflow_id
            )
            continue
        if media_type in grouped:
            grouped[media_type].append(workflow_id)
    return grouped


def _with_local_vendors(
    entries: list[dict[str, Any]], workflow_ids: Sequence[str], limits: Mapping[str, int]
) -> list[dict[str, Any]]:
    """在云 vendor 之后追加一条 `vendor: "local"`（没有本地工作流则不追加）。

    `models` 使用 `workflowId`（即 `generate_image` / `generate_video` 的 `model_id`）；
    并发格沿用 `_vendor_entries` 的相同形状——本地 id 若不在 `/api/models` 的并发表中
    ⇒ `limited: false` / `limit: 0`（未记录的那格）。
    """
    if not workflow_ids:
        return entries
    local_entries = [
        {"backend": LOCAL_VENDOR, "id": workflow_id} for workflow_id in workflow_ids
    ]
    return [*entries, *_vendor_entries(local_entries, limits)]


async def list_capabilities(client: CanvasHttpClient, arguments: Mapping[str, Any]) -> Any:
    """`list_capabilities`：探当前能力面（模型 ＋ 静态并发）。

    ★ 清单中**只放**两件真事："有哪些模型"与"各自的静态并发上限"；选择策略、
    知识卡、别名、模式、参数那类静态表一概不编——本仓库没有对应数据源。`filter`
    的判定依据为 `modality != "all"` 时按档收窄。

    ★ P-405：image 与 video 两档**合进本地工作流**（`GET /api/canvas/workflows` 中
    `mediaType` 属于 image 与 video 的那几条），`vendor: "local"`，并用 `models: [workflowId]`。
    本仓的 `model_id` 本来就等于工作流 id；agent 若看不见这些 id 便只能猜。
    `mediaType` 缺失的条目跳过并留痕。
    """
    try:
        catalog = await client.list_models()
        speech_models = await client.list_speech_models()
        limits_body = await client.concurrency_limits()
        generation_workflows = await client.list_generation_workflows()
    except (CanvasRouteError, CanvasResponseShapeError) as error:
        return _generation_reply(_failure_from_route(error))
    except CanvasServerUnreachableError as error:
        return _generation_reply(_unknown_failure(error.describe()))

    limits = _limits_map(_as_list(limits_body.get("items")))
    local_by_media = _local_workflow_ids_by_media(
        _as_list(generation_workflows.get("workflows"))
    )
    modalities: list[dict[str, Any]] = [
        {
            "modality": "image",
            "tool": "generate_image",
            "vendors": _with_local_vendors(
                _vendor_entries(_as_list(catalog.get("imageModels")), limits),
                local_by_media["image"],
                limits,
            ),
        },
        {
            "modality": "video",
            "tool": "generate_video",
            "vendors": _with_local_vendors(
                _vendor_entries(_as_list(catalog.get("videoModels")), limits),
                local_by_media["video"],
                limits,
            ),
        },
        {
            "modality": "audio.tts",
            "tool": "generate_audio_speech",
            "vendors": _vendor_entries(_without_seedaudio(speech_models), limits),
        },
        # 音乐那条线**没有**（不做音乐场景）⇒ 这一档在清单里**空着看得见**：宁可让
        # agent 看到空档，也不凭空编一条不存在的线。
        {"modality": "audio.music", "tool": None, "vendors": []},
    ]
    modality = _text(arguments.get("modality"))
    if modality is not None and modality != MODALITY_ALL:
        modalities = [item for item in modalities if item["modality"] == modality]
    return structured_result(
        {"ok": True, "region": CAPABILITIES_REGION, "modalities": modalities}
    )


def _as_list(value: Any) -> list[Any]:
    """非列表一律当空表（防御：路由返回别的形状时不许在此炸掉）。"""
    return value if isinstance(value, list) else []


# ── `get_model_concurrency` ─────────────────────────────────────────


def _normalized_models(value: Any) -> list[str]:
    """模型名归一：trim、跳过空项、去重，且保持原序。"""
    if not isinstance(value, list):
        return []
    seen: set[str] = set()
    out: list[str] = []
    for raw in value:
        if not isinstance(raw, str):
            continue
        model = trim_text(raw)
        if model == "" or model in seen:
            continue
        seen.add(model)
        out.append(model)
    return out


async def get_model_concurrency(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> Any:
    """`get_model_concurrency`：静态上限与当前占用 → 可用额度。"""
    models = _normalized_models(arguments.get("models"))
    if not models:
        return plain_error_result(MODELS_REQUIRED_MESSAGE)
    try:
        limits_body = await client.concurrency_limits()
        usage_body = await client.concurrency_usage(models)
    except (CanvasRouteError, CanvasResponseShapeError) as error:
        return plain_error_result(
            f"{CONCURRENCY_QUERY_PREFIX}{error.describe()}"
        )
    except CanvasServerUnreachableError as error:
        return plain_error_result(f"{CONCURRENCY_QUERY_PREFIX}{error.describe()}")

    limits = _limits_map(_as_list(limits_body.get("items")))
    used: dict[str, int] = {}
    for item in _as_list(usage_body.get("items")):
        if not isinstance(item, Mapping):
            continue
        model = item.get("model")
        if not isinstance(model, str):
            continue
        raw = item.get("used_concurrency")
        number = raw if isinstance(raw, (int, float)) and not isinstance(raw, bool) else 0
        used[trim_text(model)] = max(0, int(number))

    rows: list[dict[str, Any]] = []
    for model in models:
        limit = limits.get(model, 0)
        used_count = used.get(model, 0)
        rows.append(
            {
                "model_id": model,
                "limited": limit > 0,
                "limit": limit,
                "used": used_count,
                "available": max(0, limit - used_count) if limit > 0 else None,
            }
        )
    return structured_result({"models": rows})


# ── `audio_meta` ────────────────────────────────────────────────────


async def audio_meta(client: CanvasHttpClient, arguments: Mapping[str, Any]) -> Any:
    """`audio_meta`：用本地 ffprobe 取 `duration` 那一族信息。

    `client` 收下但不使用（本文件不打路由）——签名与同族其它件保持一致，注册表那层
    不必为它开特例（`bind_client` 一个形状走到底）。
    """
    del client  # 本文件是进程内能力：本地 ffprobe，不经网关（见 audio_probe 模块头）
    audio_path = arguments.get("audio_path")
    try:
        metadata = await probe_audio_metadata(audio_path if isinstance(audio_path, str) else "")
    except AudioProbeError as error:
        return plain_error_result(str(error))
    return structured_result(metadata.to_body())


# ── 注册 ────────────────────────────────────────────────────────────


#: 本族里**要不要人批**的三件 —— 三个生成类工具（图像 / 视频 / 语音）。
#: 同族的 `run_comfyui_workflow` / `edit_comfyui_workflow` 在 ComfyUI 工具模块
#: 那一族，不在这张名单里。
#: Why 名单**摆在这一族的花名册旁边**：它是"这一件是什么"的一部分，不是另一张会漂的表
#: （漂了会**静默**少一件防呆）；最终答案由 `test_confirm_gate.py` 对着**装配好的注册表**钉死。
CONFIRMABLE_TOOLS: Final = frozenset(
    {"generate_image", "generate_video", "generate_audio_speech"}
)


def register_generation_tools(registry: ToolRegistry, client: CanvasHttpClient) -> None:
    """把类 4 的**前五件**一次挂上（**次序即 `tools` 的 `list` 的次序**）。

    并发额度、图像、视频、语音、能力清单这前五件，在同一个注册器里一次挂完；
    `audio_meta` 不在其中——它位于类 5 的 `select_image_recipe` **之后**，
    详见 `register_audio_meta_tool`。

    ★ 拆开的原因：`tools` 的 `list` 次序是对 agent 的稳定契约；若把 `audio_meta` 挤进
    这个 `register_*`，它会跑到 `select_image_recipe` 之前，次序便错位了。
    """
    handlers: tuple[tuple[str, dict[str, Any], Any], ...] = (
        ("get_model_concurrency", GET_MODEL_CONCURRENCY_INPUT, get_model_concurrency),
        ("generate_image", GENERATE_IMAGE_INPUT, generate_image),
        ("generate_video", GENERATE_VIDEO_INPUT, generate_video),
        ("generate_audio_speech", GENERATE_AUDIO_SPEECH_INPUT, generate_audio_speech),
        ("list_capabilities", LIST_CAPABILITIES_INPUT, list_capabilities),
    )
    for name, schema, handler in handlers:
        registry.register(
            ToolSpec(
                name=name,
                description=DESCRIPTIONS[name],
                input_schema=schema,
                requires_confirmation=name in CONFIRMABLE_TOOLS,
            ),
            bind_client(client, handler),
        )


def register_audio_meta_tool(registry: ToolRegistry, client: CanvasHttpClient) -> None:
    """装载 `audio_meta`（**一件**）。

    为何单列一个函数，见 `register_generation_tools` 的 Why（它位于
    `select_image_recipe` **之后**）。
    """
    registry.register(
        ToolSpec(
            name="audio_meta",
            description=DESCRIPTIONS["audio_meta"],
            input_schema=AUDIO_META_INPUT,
        ),
        bind_client(client, audio_meta),
    )


__all__ = [
    "audio_meta",
    "generate_audio_speech",
    "generate_image",
    "generate_video",
    "get_model_concurrency",
    "list_capabilities",
    "register_audio_meta_tool",
    "register_generation_tools",
]
