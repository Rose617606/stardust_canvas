r"""MiniMax **官方平台** TTS／音色适配器（P-36a）。

## 线形状

| 能力 | 端点与回体 |
|---|---|
| 上传 | `POST /v1/files/upload`（multipart `purpose=voice_clone`／提示音频 `prompt_audio`）→ `file.file_id`（int64） |
| 克隆音色 | `POST /v1/voice_clone`（`file_id` ＋ `voice_id`） |
| 音色设计 | `POST /v1/voice_design`；回 `trial_audio`（**hex**） |
| 合成 | `POST /v1/t2a_v2`；回 `data.audio`（**hex**） |
| 音色库 | `POST /v1/get_voice`（`voice_type`） |
| 鉴权 | **只** `Authorization: Bearer` |

上传是独立一跳、回体音频是 hex、音色库是 POST——不是"同一接口换域名"。

## 域名与错误码（实读 `platform.minimax.cn/docs/api-reference`）

- 缺省域名已对齐官方国内域名 **`https://api.minimax.cn`**（`MINIMAX_CLOUD_BASE_URL`
  可覆盖）。`https://api.minimax.chat` **只作显式 legacy**：老部署自己把 env 指过去，
  代码不再把它当缺省。
- 官方错误码表在 `canvas/minimax_platform.py`（与平台 ASR 共用一张）。已知码按表
  映射 `retryable`；**2061 不在表里**（`.cn` 与 `.io` 两页都实读核过），保留
  `upstream_code`、按**不可重试**处理。真网跑过 2061 的返回是
  `your current token plan not support model, voice_clone` ⇒ 账号套餐/权限问题，
  不是路径问题（同一把 key 打 `api.minimax.io` 回 2049 invalid api key，说明 key 属国内区）。

## 三条域内闸没有放宽

克隆样本仍是 mp3/m4a/wav、≤20MB、存在性三闸（共用 `cloud_http_common.read_voice_clone_audio`）；
平台的 10 秒–5 分钟时长闸**不在此层预检**（要调 ffprobe；平台会回错误码，照实映射）。

## 本仓化记录

- `voice_id` 由路由层生成为 `hub_<uuid>`（字母开头、8–256、字母数字/-/_、不以 -/_ 结尾
  ——逐条满足平台规则）；平台**不在克隆回体里回显** `voice_id`，本文件用调用方给的那个。
- `design_voice` 的平台回体是 hex、没有 URL ⇒ **必须有 `trial_output_path`**；
  没有就响亮拒绝（`TtsBadRequestError`），不编一个假 URL。
- `synthesize` 的 `data.audio` 也是 hex；`duration` 取 `extra_info.audio_length`（毫秒），
  拿不到再探盘。字幕 `data.subtitle_file` 支持 URL 与内联 JSON 两种（与主仓 `tts.ts` 同口径）。
- **上传样本不自删**：`/v1/files/upload` 回体的 `file_id` 用完即弃，本文件**不会**在
  克隆／音色设计结束后自动删除平台上的样本文件。但平台**有**清理接口：
  `POST /v1/files/delete`（JSON `{file_id, purpose}`，实读
  `platform.minimax.cn/docs/api-reference/file-management-delete`）⇒ 本文件提供
  `delete_file` 适配器方法（本文件**不接线到路由**，调用方要清就显式调）。
  ★ 更正：本模块头  早先写的"平台 OpenAPI 没有 `/v1/files/delete`"
  是**错的**（实读页面有；当时只翻了 upload 页就下了结论）。
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from canvas.ffmpeg_tools import probe_duration
from canvas.cloud_http_common import (
    CLOUD_TTS_SUBTITLE_TIMEOUT_SECONDS,
    CLOUD_TTS_TIMEOUT_SECONDS,
    CLOUD_TTS_VOICE_CLONE_TIMEOUT_SECONDS,
    CLOUD_TTS_VOICE_DESIGN_TIMEOUT_SECONDS,
    CLOUD_TTS_VOICES_TIMEOUT_SECONDS,
    ENV_TTS_CLOUD_API_KEY,
    ENV_TTS_CLOUD_BASE_URL,
    CloudHttpAdapterBase,
    _app_level_error,
    _cloud_status_code,
    _normalize_base_url,
    read_voice_clone_audio,
    write_bytes,
)
from canvas.minimax_platform import (
    DEFAULT_PLATFORM_BASE_URL,
    platform_error_info,
)
from canvas.value_semantics import trim_text
from canvas.tts_synthesizer import (
    STAGE_CLOUD_REQUEST,
    STAGE_PARSE,
    TtsBadRequestError,
    TtsRequest,
    TtsResult,
    TtsUpstreamError,
    VoiceCloneRequest,
    VoiceCloneResult,
    VoiceDesignRequest,
    VoiceDesignResult,
)

logger = logging.getLogger(__name__)


# ── 端点（平台 OpenAPI；缺省国内 `api.minimax.cn`，国际 `api.minimax.io`）──
# `DEFAULT_PLATFORM_BASE_URL` 的**唯一实现**在 `canvas/minimax_platform.py`（平台 ASR
# 共用同一域名）；这里 re-export，保持既有调用点/测试的 import 路径不变。

PLATFORM_FILES_UPLOAD_PATH: Final = "/v1/files/upload"
PLATFORM_FILES_DELETE_PATH: Final = "/v1/files/delete"
PLATFORM_VOICE_CLONE_PATH: Final = "/v1/voice_clone"
PLATFORM_VOICE_DESIGN_PATH: Final = "/v1/voice_design"
PLATFORM_T2A_PATH: Final = "/v1/t2a_v2"
PLATFORM_GET_VOICE_PATH: Final = "/v1/get_voice"

# 上传 `purpose`（官方 `.cn` 页实读）：主克隆样本 `voice_clone`；克隆**提示音频**
# 必须用 `prompt_audio`——修：早先两次上传都写死 `voice_clone`。
PLATFORM_UPLOAD_PURPOSE_VOICE_CLONE: Final = "voice_clone"
PLATFORM_UPLOAD_PURPOSE_PROMPT_AUDIO: Final = "prompt_audio"
PLATFORM_VOICE_TYPE_ALL: Final = "all"

# `/v1/files/delete` 的 `purpose` 取值（官方删除页；与上传页的视频类目的不同，别混）。
PLATFORM_DELETE_PURPOSES: Final[frozenset[str]] = frozenset(
    {
        "voice_clone",
        "prompt_audio",
        "t2a_async",
        "t2a_async_input",
        "video_generation",
    }
)

# 合成线体（`/v1/t2a_v2`）。落点扩展名是 `.mp3`（`media_asset_record.EXT_MAP["audio"]`）。
PLATFORM_TTS_AUDIO_FORMAT: Final = "mp3"
PLATFORM_TTS_SAMPLE_RATE: Final = 32000
PLATFORM_TTS_CHANNEL: Final = 1
PLATFORM_TTS_DEFAULT_VOLUME: Final = 1.0
PLATFORM_TTS_DEFAULT_PITCH: Final = 0
PLATFORM_TTS_SUCCESS_STATUS: Final = 2  # `data.status === 2` 表示合成完成
# `audio_setting.bitrate`：官方仅对 mp3 生效，可选四档，缺省 128000。
PLATFORM_TTS_DEFAULT_BITRATE: Final = 128_000
PLATFORM_TTS_ALLOWED_BITRATES: Final[frozenset[int]] = frozenset(
    {32_000, 64_000, 128_000, 256_000}
)
# 顶层 `text_normalization_mode`（官方枚举）。
PLATFORM_TEXT_NORMALIZATION_MODES: Final[frozenset[str]] = frozenset(
    {"basic", "quality"}
)


# ── 文案（异常自述只给结构化信息；上游原始响应只进白名单脱敏后的 `upstream_message`）──

PLATFORM_UPLOAD_API_ERROR_TEMPLATE: Final = (
    "[minimax-platform] upload：接口返回错误（code={code}，msg={msg}）"
)
PLATFORM_CLONE_API_ERROR_TEMPLATE: Final = (
    "[minimax-platform] cloneVoice：接口返回错误（code={code}，msg={msg}）"
)
PLATFORM_DESIGN_API_ERROR_TEMPLATE: Final = (
    "[minimax-platform] designVoice：接口返回错误（code={code}，msg={msg}）"
)
PLATFORM_TTS_API_ERROR_TEMPLATE: Final = (
    "[minimax-platform] generateTTS：接口返回错误（code={code}，msg={msg}）"
)
PLATFORM_VOICES_API_ERROR_TEMPLATE: Final = (
    "[minimax-platform] listVoices：接口返回错误（code={code}，msg={msg}）"
)
PLATFORM_DELETE_API_ERROR_TEMPLATE: Final = (
    "[minimax-platform] deleteFile：接口返回错误（code={code}，msg={msg}）"
)

PLATFORM_UPLOAD_MISSING_FILE_ID_MESSAGE: Final = (
    "[minimax-platform] upload: response missing file_id"
)
PLATFORM_DESIGN_MISSING_KEYS_MESSAGE: Final = (
    "[minimax-platform] designVoice: missing voice_id or trial_audio"
)
PLATFORM_DESIGN_BAD_HEX_MESSAGE: Final = (
    "[minimax-platform] designVoice: trial_audio is not hex"
)
PLATFORM_DESIGN_NO_OUTPUT_MESSAGE: Final = (
    "平台音色设计返回 hex 音频时，必须提供 trial_output_path"
)
PLATFORM_TTS_NO_AUDIO_MESSAGE: Final = (
    "[minimax-platform] generateTTS：没有返回 data.audio"
)
PLATFORM_TTS_BAD_HEX_MESSAGE: Final = (
    "[minimax-platform] generateTTS: data.audio is not hex"
)
# ★ P-115：协议相对 `//host/...` 是 URL，不是内联字幕——拒绝，绝不落字面量。
PLATFORM_SUBTITLE_PROTOCOL_RELATIVE_MESSAGE: Final = (
    "云端 TTS 字幕地址无效（协议相对地址不是内联字幕，仅支持 http/https 绝对地址）。"
)

# 路由层（`voice_isolation.py`）同句；平台适配器自己也守一道（防被直接调用时静默丢预览）。
DEMO_MODEL_REQUIRED_MESSAGE: Final = (
    "demo_model is required when demo_text is provided"
)

# 域内闸（官方字段约束；在出网前拦住，别让平台回一个参数错误才发现）。
PLATFORM_CLONE_PROMPT_PAIR_MESSAGE: Final = (
    "prompt_audio_path and prompt_text must be provided together"
)
PLATFORM_TEXT_VALIDATION_TOO_LONG_MESSAGE: Final = (
    "text_validation must be at most 200 characters"
)
PLATFORM_ACCURACY_RANGE_MESSAGE: Final = "accuracy must be within [0, 1]"
PLATFORM_BITRATE_INVALID_MESSAGE: Final = (
    "bitrate must be one of 32000/64000/128000/256000"
)
PLATFORM_TEXT_NORMALIZATION_INVALID_MESSAGE: Final = (
    "text_normalization_mode must be 'basic' or 'quality'"
)
PLATFORM_DELETE_INVALID_FILE_ID_MESSAGE: Final = "file_id must be a positive integer"
PLATFORM_DELETE_INVALID_PURPOSE_MESSAGE: Final = "unsupported file purpose: {purpose}"

# ⚠️ `value_semantics.trim_text` 是仓内唯一允许的 trim（机械闸禁 `src/` 里的无参 strip）。


def _platform_app_level_error(
    body: Mapping[str, Any],
    *,
    http_status: int,
    code: int,
    template: str,
) -> TtsUpstreamError:
    """平台应用级错误 ⇒ `TtsUpstreamError`，**按官方码表**补可重试性与含义。

    表外码（含 2061）⇒ `retryable=False`、无 fallback（官方表不认识它，别猜）。
    """
    info = platform_error_info(code)
    return _app_level_error(
        body,
        http_status=http_status,
        code=code,
        template=template,
        retryable=info.retryable if info is not None else False,
        fallback_message=info.meaning if info is not None else None,
    )


def _positive_number(value: Any) -> float:
    """有限正数；bool／非数字／NaN／∞ ⇒ 0（与 `cloud_http_common` 同口径）。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")):
        return 0.0
    return number if number > 0 else 0.0


def _duration_seconds(extra_info: Any) -> float:
    """`extra_info.audio_length` 是**毫秒**；缺失/非法 ⇒ 0（调用方再探盘）。"""
    if not isinstance(extra_info, Mapping):
        return 0.0
    milliseconds = _positive_number(extra_info.get("audio_length"))
    return milliseconds / 1000 if milliseconds > 0 else 0.0


def build_platform_tts_body(request: TtsRequest) -> dict[str, Any]:
    """`/v1/t2a_v2` 的线体（键序稳定：路由→适配器那条缝的证据要对得上）。

    官方字段（实读 `.cn` `speech-t2a-http`）：
    `audio_setting.bitrate`（mp3 四档，缺省 128000）与顶层
    `text_normalization_mode`（`basic|quality`，缺省不传）。
    非法值在**出网前**拦（`TtsBadRequestError`），别让平台回 2013 才发现。
    """
    bitrate = (
        request.bitrate
        if request.bitrate is not None
        else PLATFORM_TTS_DEFAULT_BITRATE
    )
    if bitrate not in PLATFORM_TTS_ALLOWED_BITRATES:
        raise TtsBadRequestError(PLATFORM_BITRATE_INVALID_MESSAGE)
    voice_setting: dict[str, Any] = {
        "voice_id": request.voice_id,
        "speed": request.speed,
        "vol": request.vol if request.vol is not None else PLATFORM_TTS_DEFAULT_VOLUME,
        "pitch": request.pitch if request.pitch is not None else PLATFORM_TTS_DEFAULT_PITCH,
    }
    if request.emotion:
        voice_setting["emotion"] = request.emotion
    payload: dict[str, Any] = {
        "model": request.model,
        "text": request.text,
        "stream": False,
        "output_format": "hex",
        "voice_setting": voice_setting,
        "audio_setting": {
            "format": PLATFORM_TTS_AUDIO_FORMAT,
            "sample_rate": PLATFORM_TTS_SAMPLE_RATE,
            "bitrate": bitrate,
            "channel": PLATFORM_TTS_CHANNEL,
        },
        "language_boost": request.language_boost,
        "subtitle_enable": request.subtitle_enable,
    }
    if request.text_normalization_mode is not None:
        if request.text_normalization_mode not in PLATFORM_TEXT_NORMALIZATION_MODES:
            raise TtsBadRequestError(PLATFORM_TEXT_NORMALIZATION_INVALID_MESSAGE)
        payload["text_normalization_mode"] = request.text_normalization_mode
    if request.pronunciation_dict is not None:
        payload["pronunciation_dict"] = dict(request.pronunciation_dict)
    if request.voice_modify is not None:
        payload["voice_modify"] = dict(request.voice_modify)
    return payload


class PlatformTtsSynthesizer(CloudHttpAdapterBase):
    """MiniMax 平台：上传 ＋ 克隆 ＋ 音色设计 ＋ 合成 ＋ 音色库。

    与其它云适配器共用 `CloudHttpAdapterBase`（凭据、惰性客户端、出网错误分档、
    CDN 下载）——不同之处只在**线体形状**与**回体解码**。
    """

    # ── 凭据与端点 ──────────────────────────────────────────────────────

    def _base_url(self) -> str:
        """参数 → env → **缺省平台域名**（平台有公开域名，不需要响亮失败）。"""
        for value, origin in (
            (self._explicit_base_url, "参数 base_url"),
            (os.environ.get(ENV_TTS_CLOUD_BASE_URL), f"环境变量 {ENV_TTS_CLOUD_BASE_URL}"),
        ):
            if value is None:
                continue
            if not trim_text(value):
                logger.warning("%s 是空串/纯空白，按「没配」处理", origin)
                continue
            return _normalize_base_url(value)
        return DEFAULT_PLATFORM_BASE_URL

    def _not_configured_message(self) -> str:
        return (
            f"MiniMax 平台 TTS 未配置：请设置 {ENV_TTS_CLOUD_API_KEY}（凭据）；"
            f"{ENV_TTS_CLOUD_BASE_URL} 可选，缺省 {DEFAULT_PLATFORM_BASE_URL}。"
        )

    def _headers(self) -> dict[str, str]:
        """平台只要 `Authorization: Bearer`；**没有** `token` 头。"""
        return {"Authorization": f"Bearer {self._api_key()}"}

    def _retryable_for_status(self, status_code: int) -> bool | None:
        """平台非 2xx 的分档：429／408／5xx 可重试；其余（400/401/403/404…）不可重试。"""
        if status_code in (408, 429):
            return True
        if 500 <= status_code <= 599:
            return True
        return False

    # ── 上传（平台独有的一跳）───────────────────────────────────────────

    async def _upload_audio(self, audio_path: str, *, purpose: str) -> int:
        """`POST /v1/files/upload`：multipart（`purpose` ＋ `file`）→ `file.file_id`。

        ★ `purpose` 是**按用途分开**的（官方 `.cn` 上传页）：主克隆样本 `voice_clone`、
        克隆提示音频 `prompt_audio`。前两处都写死 `voice_clone`——平台
        会把提示音频当主样本，克隆声音的相似度/稳定性都受影响（且违反官方契约）。
        """
        audio = await read_voice_clone_audio(audio_path)
        response = await self._request(
            "POST",
            PLATFORM_FILES_UPLOAD_PATH,
            json_body=None,
            timeout=CLOUD_TTS_VOICE_CLONE_TIMEOUT_SECONDS,
            files={"file": (audio.filename, audio.content, audio.mime)},
            data={"purpose": purpose},
        )
        body = self._json_object(response, "文件上传回执")
        status_code = _cloud_status_code(body)
        if status_code != 0:
            raise _platform_app_level_error(
                body,
                http_status=response.status_code,
                code=status_code,
                template=PLATFORM_UPLOAD_API_ERROR_TEMPLATE,
            )
        file_object = body.get("file")
        raw_file_id = (
            file_object.get("file_id") if isinstance(file_object, Mapping) else None
        )
        # 平台文档是 int64；宽容数字字符串（JS 客户端会把大整数转成串），其余一律 parse 错。
        if isinstance(raw_file_id, str) and raw_file_id.isdigit():
            file_id = int(raw_file_id)
        elif isinstance(raw_file_id, int) and not isinstance(raw_file_id, bool):
            file_id = raw_file_id
        else:
            raise TtsUpstreamError(
                PLATFORM_UPLOAD_MISSING_FILE_ID_MESSAGE,
                upstream_status=response.status_code,
                stage=STAGE_PARSE,
            )
        if file_id <= 0:
            raise TtsUpstreamError(
                PLATFORM_UPLOAD_MISSING_FILE_ID_MESSAGE,
                upstream_status=response.status_code,
                stage=STAGE_PARSE,
            )
        return file_id

    async def delete_file(self, file_id: int, *, purpose: str) -> int:
        """`POST /v1/files/delete`（JSON `{file_id, purpose}`）→ 删除平台上的样本。

        Why 现在补：官方**有**这个接口（实读 `.cn`
        `file-management-delete`）；本文件只加适配器方法，**不接线到路由**——
        上传样本目前仍是"用完即弃"，清理由调用方显式发起。

        域内闸（出网前）：`file_id` 必须是正整数；`purpose` 必须是官方删除页的
        五个取值之一。成功后回**平台回体的 `file_id`**（没有就回请求那个）。
        """
        if isinstance(file_id, bool) or not isinstance(file_id, int) or file_id <= 0:
            raise TtsBadRequestError(PLATFORM_DELETE_INVALID_FILE_ID_MESSAGE)
        if purpose not in PLATFORM_DELETE_PURPOSES:
            raise TtsBadRequestError(
                PLATFORM_DELETE_INVALID_PURPOSE_MESSAGE.format(purpose=purpose)
            )
        response = await self._request(
            "POST",
            PLATFORM_FILES_DELETE_PATH,
            json_body={"file_id": file_id, "purpose": purpose},
            timeout=CLOUD_TTS_VOICES_TIMEOUT_SECONDS,
        )
        body = self._json_object(response, "文件删除回执")
        status_code = _cloud_status_code(body)
        if status_code != 0:
            raise _platform_app_level_error(
                body,
                http_status=response.status_code,
                code=status_code,
                template=PLATFORM_DELETE_API_ERROR_TEMPLATE,
            )
        response_file_id = body.get("file_id")
        if isinstance(response_file_id, int) and not isinstance(response_file_id, bool):
            return response_file_id
        return file_id

    # ── 主干：声音克隆 ──────────────────────────────────────────────────

    async def clone_voice(self, request: VoiceCloneRequest) -> VoiceCloneResult:
        self._base_url()
        self._api_key()
        # 先判请求（fail fast）：这些闸不依赖网络，别先上传再因请求不合法白花一发。
        if request.demo_text and not request.demo_model:
            raise TtsBadRequestError(DEMO_MODEL_REQUIRED_MESSAGE)
        has_prompt_audio = bool(
            request.prompt_audio_path and trim_text(request.prompt_audio_path)
        )
        has_prompt_text = bool(request.prompt_text and trim_text(request.prompt_text))
        if has_prompt_audio != has_prompt_text:
            # 官方：`clone_prompt` 里两字段是**一对**（音频 ＋ 对应文本）。
            raise TtsBadRequestError(PLATFORM_CLONE_PROMPT_PAIR_MESSAGE)
        text_validation = (
            trim_text(request.text_validation) if request.text_validation else ""
        )
        if len(text_validation) > 200:
            raise TtsBadRequestError(PLATFORM_TEXT_VALIDATION_TOO_LONG_MESSAGE)
        if request.accuracy is not None:
            accuracy = request.accuracy
            if (
                isinstance(accuracy, bool)
                or not isinstance(accuracy, (int, float))
                or accuracy != accuracy  # NaN
                or accuracy < 0
                or accuracy > 1
            ):
                raise TtsBadRequestError(PLATFORM_ACCURACY_RANGE_MESSAGE)

        file_id = await self._upload_audio(
            request.audio_path, purpose=PLATFORM_UPLOAD_PURPOSE_VOICE_CLONE
        )
        payload: dict[str, Any] = {
            "file_id": file_id,
            "voice_id": request.voice_id,
        }
        if request.demo_text:
            # 预览按 T2A 计费 ⇒ 只有调用方明确要 demo 时才带 `text`。
            payload["text"] = request.demo_text
            payload["model"] = request.demo_model
        if has_prompt_audio and has_prompt_text:
            prompt_file_id = await self._upload_audio(
                request.prompt_audio_path or "",
                purpose=PLATFORM_UPLOAD_PURPOSE_PROMPT_AUDIO,
            )
            payload["clone_prompt"] = {
                "prompt_audio": prompt_file_id,
                "prompt_text": trim_text(request.prompt_text or ""),
            }
        # ★ 平台可选字段：只在调用方给了才带（缺省由平台决定）。
        if request.language_boost:
            payload["language_boost"] = request.language_boost
        if text_validation:
            payload["text_validation"] = text_validation
        if request.accuracy is not None:
            payload["accuracy"] = request.accuracy
        # 三开关"只带真值"（平台缺省 false）。
        if request.need_noise_reduction:
            payload["need_noise_reduction"] = True
        if request.need_volume_normalization:
            payload["need_volume_normalization"] = True
        if request.aigc_watermark:
            payload["aigc_watermark"] = True

        response = await self._request(
            "POST",
            PLATFORM_VOICE_CLONE_PATH,
            json_body=payload,
            timeout=CLOUD_TTS_VOICE_CLONE_TIMEOUT_SECONDS,
        )
        body = self._json_object(response, "音色克隆回执")
        status_code = _cloud_status_code(body)
        if status_code != 0:
            raise _platform_app_level_error(
                body,
                http_status=response.status_code,
                code=status_code,
                template=PLATFORM_CLONE_API_ERROR_TEMPLATE,
            )
        # 平台回体没有 `voice_id`（身份就是请求里那个）；若将来回显，优先用回显。
        response_voice_id = body.get("voice_id")
        voice_id = (
            response_voice_id
            if isinstance(response_voice_id, str) and response_voice_id
            else request.voice_id
        )
        demo_audio = await self._download_or_url(
            body.get("demo_audio"), request.demo_output_path, label="clone demo"
        )
        input_sensitive_type = body.get("input_sensitive_type")
        if input_sensitive_type is None:
            sensitive = body.get("input_sensitive")
            if isinstance(sensitive, Mapping):
                input_sensitive_type = sensitive.get("type")
        return VoiceCloneResult(
            voice_id=voice_id,
            demo_audio=demo_audio,
            input_sensitive_type=input_sensitive_type,
        )

    # ── 主干：音色设计（`voice_design`） ──────────────────────────────────────────────────────

    async def design_voice(self, request: VoiceDesignRequest) -> VoiceDesignResult:
        self._base_url()
        self._api_key()
        payload: dict[str, Any] = {
            "prompt": request.prompt,
            "preview_text": request.preview_text,
        }
        if request.voice_id:
            payload["voice_id"] = request.voice_id
        # 官方 `.cn` 音色设计页有 `aigc_watermark`（试听音频末尾加节奏标识，缺省 false）。
        if request.aigc_watermark:
            payload["aigc_watermark"] = True
        response = await self._request(
            "POST",
            PLATFORM_VOICE_DESIGN_PATH,
            json_body=payload,
            timeout=CLOUD_TTS_VOICE_DESIGN_TIMEOUT_SECONDS,
        )
        body = self._json_object(response, "音色设计回执")
        status_code = _cloud_status_code(body)
        if status_code != 0:
            raise _platform_app_level_error(
                body,
                http_status=response.status_code,
                code=status_code,
                template=PLATFORM_DESIGN_API_ERROR_TEMPLATE,
            )
        voice_id = body.get("voice_id")
        trial_audio_hex = body.get("trial_audio")
        if (
            not isinstance(voice_id, str)
            or not voice_id
            or not isinstance(trial_audio_hex, str)
            or not trial_audio_hex
        ):
            raise TtsUpstreamError(
                PLATFORM_DESIGN_MISSING_KEYS_MESSAGE,
                upstream_status=response.status_code,
                stage=STAGE_PARSE,
            )
        if not request.trial_output_path:
            # 平台回的是 hex，没有 URL 可退；不许编一个假 URL 或静默丢产物。
            raise TtsBadRequestError(PLATFORM_DESIGN_NO_OUTPUT_MESSAGE)
        try:
            raw = bytes.fromhex(trial_audio_hex)
        except ValueError:
            raise TtsUpstreamError(
                PLATFORM_DESIGN_BAD_HEX_MESSAGE,
                upstream_status=response.status_code,
                stage=STAGE_PARSE,
            ) from None
        if not raw:
            raise TtsUpstreamError(
                PLATFORM_DESIGN_MISSING_KEYS_MESSAGE,
                upstream_status=response.status_code,
                stage=STAGE_PARSE,
            )
        target = Path(request.trial_output_path)
        await write_bytes(target, raw)
        return VoiceDesignResult(
            voice_id=voice_id, trial_audio_url=request.trial_output_path
        )

    # ── 主干：合成 ──────────────────────────────────────────────────────

    async def synthesize(self, request: TtsRequest) -> TtsResult:
        await self.ensure_ready()
        response = await self._request(
            "POST",
            PLATFORM_T2A_PATH,
            json_body=build_platform_tts_body(request),
            timeout=CLOUD_TTS_TIMEOUT_SECONDS,
        )
        body = self._json_object(response, "TTS 回执")
        status_code = _cloud_status_code(body)
        if status_code != 0:
            raise _platform_app_level_error(
                body,
                http_status=response.status_code,
                code=status_code,
                template=PLATFORM_TTS_API_ERROR_TEMPLATE,
            )
        data = body.get("data")
        audio_hex = data.get("audio") if isinstance(data, Mapping) else None
        data_status = data.get("status") if isinstance(data, Mapping) else None
        if (
            isinstance(data_status, int)
            and not isinstance(data_status, bool)
            and data_status != PLATFORM_TTS_SUCCESS_STATUS
        ):
            # 状态与"有没有音频"不一致时留痕（不静默；仍以 audio 是否给出为准）。
            logger.warning(
                "平台 TTS 回 data.status=%s（期望 %s），按 audio 是否给出处理",
                data_status,
                PLATFORM_TTS_SUCCESS_STATUS,
            )
        if not isinstance(audio_hex, str) or not audio_hex:
            raise TtsUpstreamError(
                PLATFORM_TTS_NO_AUDIO_MESSAGE,
                upstream_status=response.status_code,
                stage=STAGE_PARSE,
            )
        try:
            raw = bytes.fromhex(audio_hex)
        except ValueError:
            raise TtsUpstreamError(
                PLATFORM_TTS_BAD_HEX_MESSAGE,
                upstream_status=response.status_code,
                stage=STAGE_PARSE,
            ) from None
        target = Path(request.output_path)
        await write_bytes(target, raw)

        duration = _duration_seconds(body.get("extra_info"))
        if duration <= 0:
            probed = await probe_duration(request.output_path)
            duration = (
                float(probed)
                if isinstance(probed, (int, float)) and not isinstance(probed, bool) and probed > 0
                else 0.0
            )
        subtitle_path = await self._write_subtitle(
            data.get("subtitle_file") if isinstance(data, Mapping) else None,
            request,
        )
        return TtsResult(
            audio_path=request.output_path,
            duration=duration,
            subtitle_path=subtitle_path,
        )

    async def _write_subtitle(self, subtitle_file: Any, request: TtsRequest) -> str | None:
        """字幕：URL 就下载、内联 JSON 就落盘；失败只 warn（音频仍可用）。"""
        if not request.subtitle_path or not isinstance(subtitle_file, str) or not subtitle_file:
            return None
        target = Path(request.subtitle_path)
        try:
            if subtitle_file.startswith("//"):
                # ★ P-115：协议相对 `//host/...` 是 URL（RFC 3986 network-path），
                # 不是内联字幕。与 P-99「直指 URL 只认 http/https 绝对地址」同一
                # 口径 ⇒ 拒绝；否则会把 URL 字面量当字幕 JSON 原样写盘（假成功）。
                # Why 不按当前 origin 解析后下载：定案——协议相对
                # 只允许出现在 302 `Location`（那里按 RFC 继承 scheme）；上游回体里
                # 的地址一律按绝对地址判，不让任意 host 变成合法字幕源。
                raise TtsUpstreamError(
                    PLATFORM_SUBTITLE_PROTOCOL_RELATIVE_MESSAGE,
                    status_code=502,
                    stage=STAGE_CLOUD_REQUEST,
                )
            if subtitle_file.startswith(("http://", "https://")):
                await self._download(
                    subtitle_file,
                    request.subtitle_path,
                    timeout=CLOUD_TTS_SUBTITLE_TIMEOUT_SECONDS,
                )
            else:
                await write_bytes(target, subtitle_file.encode("utf-8"))
        except (TtsUpstreamError, OSError) as error:
            logger.warning(
                "平台字幕落盘失败（音频仍可用, stage=%s, status=%s）",
                getattr(error, "stage", None),
                getattr(error, "upstream_status", None),
            )
            return None
        return request.subtitle_path

    # ── 主干：音色库 ────────────────────────────────────────────────────

    async def list_voices(self) -> tuple[Mapping[str, Any], ...]:
        """`POST /v1/get_voice` → 系统／克隆／生成三组**裸条目**按序拼接。"""
        self._base_url()
        self._api_key()
        response = await self._request(
            "POST",
            PLATFORM_GET_VOICE_PATH,
            json_body={"voice_type": PLATFORM_VOICE_TYPE_ALL},
            timeout=CLOUD_TTS_VOICES_TIMEOUT_SECONDS,
        )
        body = self._json_object(response, "音色库回执")
        status_code = _cloud_status_code(body)
        if status_code != 0:
            raise _platform_app_level_error(
                body,
                http_status=response.status_code,
                code=status_code,
                template=PLATFORM_VOICES_API_ERROR_TEMPLATE,
            )
        collected: list[Mapping[str, Any]] = []
        for key in ("system_voice", "voice_cloning", "voice_generation"):
            items = body.get(key)
            if isinstance(items, list):
                collected.extend(item for item in items if isinstance(item, Mapping))
        return tuple(collected)


__all__: list[str] = [
    "DEFAULT_PLATFORM_BASE_URL",
    "PLATFORM_DELETE_PURPOSES",
    "PLATFORM_FILES_DELETE_PATH",
    "PLATFORM_FILES_UPLOAD_PATH",
    "PLATFORM_GET_VOICE_PATH",
    "PLATFORM_T2A_PATH",
    "PLATFORM_TEXT_NORMALIZATION_MODES",
    "PLATFORM_TTS_ALLOWED_BITRATES",
    "PLATFORM_TTS_DEFAULT_BITRATE",
    "PLATFORM_UPLOAD_PURPOSE_PROMPT_AUDIO",
    "PLATFORM_UPLOAD_PURPOSE_VOICE_CLONE",
    "PLATFORM_VOICE_CLONE_PATH",
    "PLATFORM_VOICE_DESIGN_PATH",
    "PLATFORM_VOICE_TYPE_ALL",
    "PlatformTtsSynthesizer",
    "build_platform_tts_body",
]
