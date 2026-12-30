r"""ASR **MiniMax 官方平台**适配器（P-36a 姊妹件）。

## 平台接口形状

- 上传：**无独立上传**——multipart 直接把文件塞进 ASR 请求；
- 端点：`POST /v1/speech_to_text`；
- 体：`multipart/form-data`：`model=asr-1.0` ＋ `file`；`response_format`；
- 语言：**请求头** `language`（BCP-47；不传/空 = 混合语言识别）；
- 回体：`{text, duration, segments:[{id,start,end,speaker,text}], n_speakers}`。

## 官方事实（实读 `platform.minimax.cn/docs/api-reference/speech-to-text`）

- 端点：`POST https://api.minimax.cn/v1/speech_to_text`；鉴权 `Authorization: Bearer`。
- multipart：`model`（必填，`asr-1.0`）＋ `file`（必填）；可选 `response_format`
  （`json|verbose_json|srt|vtt`）与 `timestamp_level`（`""|sentence|word`）。
- 文件闸：≤ **500 秒**（超了回 400）、≤ **50 MB**（超了回 413）；格式
  wav/aiff/flac/alac(m4a)/mp3/aac/opus/ogg；裸 PCM 不支持。
- `response_format=verbose_json` 回 `text` ＋ `duration` ＋ `n_speakers` ＋
  `segments[]`；每段 `{id, start, end, speaker, text}`（秒）。
- 错误体是 OpenAI 风格：HTTP 状态就是真错误码；体
  `{type:"error", error:{type, message, http_code}, request_id}`，
  `error.message` 末尾带内部错误码（如 `... (2013)`）。

## 输入形态（本文件只做**文件上传**）

- **只接受文件上传**：调用方给的是工作区/上传后的**文件路径**；本文件把媒体读成
  multipart 的 `file` 发给 `POST /v1/speech_to_text`。
  - 视频输入：先由 `extract_asr_audio` 归一成 **16 kHz 单声道 PCM WAV** 再上传；
  - 音频输入：在平台支持格式内**原样**作为 `file` 上传（不额外转码）。
- **不支持 URL 输入**：本文件不会下载/转发远程 URL。给一个 URL 字符串只会被当作
  **本地路径**去读盘 ⇒ 读不到就响亮失败（路由层 500），**不静默回退**。
- **不支持 `stream` 流式**：官方 `stream=true`／SSE 类能力本文件**未实现**；入口上
  没有 `stream` 这一格，调用方即便想传也不会走流式（且 `verbose_json` 本来就不能
  与 `stream=true` 并用）。
- 约束按官方：音频 **≤500 秒**、**≤50 MB**；`model=asr-1.0`；
  `response_format=verbose_json`；语言走 **`language` 请求头**（BCP-47，
  `auto`／空 = 混合语言识别）。
- 失败口径：非 2xx 与 HTTP 200＋`base_resp.status_code != 0` 一律折成
  `AsrUpstreamError`（带 HTTP 状态与应用级 `upstream_code`）；抽音失败折成
  `AsrInBandError`（与 Stardust F-14／F-15 同族）。**不新增静默回退**、不猜成功。

## 本文件的取舍

1. **`response_format=verbose_json`**：只有它带 `segments`（时间戳/说话人）。
   `timestamp_level` 用官方缺省（句/段级）——`AsrSegment` 是"段"这一层，
   word 级会把每段拆成字/词，写 SRT 会变成每个字/词一行。
2. **语言映射**：现有 ASR 语言档是 `auto/zh/en`（路由层 `ASR_LANGUAGE_VALUES`）。
   平台要的是 BCP-47 请求头：`auto`／`None`／空串 ⇒ **不传**（启用混合语言识别）；
   其余原样透传（`zh`/`en`/`yue`/… 都是官方支持值）。
3. **抽音**：视频输入先用既有 `extract_asr_audio` 归一成 **16 kHz 单声道 PCM WAV**
   再 multipart 上传（与本地轨同一个共同分母；官方明说"识别不依赖高采样率与
   立体声"，且 wav 在平台支持格式里）。**不新造临时格式**：只换编码参数，
   落点仍是 `extract_asr_audio` 的产物。
4. **时长/大小不预检**：官方会回 400/413，本文件照实映射成 `AsrUpstreamError`
   （预检要 ffprobe 拿时长；多一跳只会让"文件没读到"之类的错误更早、更绕）。
5. **失败面**：非 2xx ⇒ `AsrUpstreamError(status_code=那一个)`；HTTP 200 但
   `base_resp.status_code != 0` ⇒ `AsrUpstreamError(502)`（与本地轨的"自述失败"
   同口径）。应用级码保留在 `upstream_code` 里；官方表外码（含 2061）按
   **不可重试**处理（`canvas/minimax_platform.py`）。
6. **日志**：只记方法、路径、HTTP 状态与应用码；**不记** key、完整 URL（含查询串）
   与上游原始响应。

★ 与 Stardust 一样，本文件不做 MediaKit 异步任务：平台的 `speech_to_text` 是同步一跳，
`AsrJob.pipeline` 只对 Stardust 的 MediaKit 支有意义；本文件两条 pipeline 都走同一端点。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

import httpx

from canvas.asr_transcriber import (
    AsrInBandError,
    AsrJob,
    AsrNotConfiguredError,
    AsrSegment,
    AsrTranscript,
    AsrUpstreamError,
    AsrWord,
    audio_mime_for_path,
    extract_asr_audio,
    extraction_failure_message,
)
from canvas.minimax_platform import (
    DEFAULT_PLATFORM_BASE_URL,
    platform_error_info,
)
from canvas.value_semantics import trim_text
from canvas.tts_synthesizer import sanitize_upstream_message

logger = logging.getLogger(__name__)


# ── 凭据（与平台 TTS 同一族两键）────────────────────────────────────────

ENV_ASR_CLOUD_BASE_URL: Final = "MINIMAX_CLOUD_BASE_URL"
ENV_ASR_CLOUD_API_KEY: Final = "MINIMAX_API_KEY"


# ── 端点与线体（官方 OpenAPI）──────────────────────────────────────────

PLATFORM_ASR_PATH: Final = "/v1/speech_to_text"
PLATFORM_ASR_MODEL: Final = "asr-1.0"
PLATFORM_ASR_RESPONSE_FORMAT: Final = "verbose_json"
# 官方缺省是句/段级；本文件不传 `timestamp_level`（见模块头取舍 1）。

# 平台 ASR 是同步一跳：官方上限 500 秒，给足 10 分钟（含上传/排队）。
PLATFORM_ASR_TIMEOUT_SECONDS: Final = 600.0

# 视频抽音的归一化参数（模块头取舍 3）：16 kHz 单声道 PCM WAV——平台支持 wav，
# 官方也说识别结果不受高采样率/立体声影响；与本地轨共用同一个共同分母。
PLATFORM_ASR_CHANNELS: Final = "1"
PLATFORM_ASR_SAMPLE_RATE: Final = "16000"
PLATFORM_ASR_SAMPLE_FORMAT: Final = "pcm_s16le"

# 临时目录前缀（与既有 ASR 两件同族；平台件用 minimax 前缀便于落盘现场辨认）。
PLATFORM_ASR_TMP_PREFIX: Final = "minimax-asr-"

# 平台错误体里 `error.message` 尾部的内部码，如 `invalid params ... (2013)`。
_TRAILING_ERROR_CODE_RE: Final = re.compile(r"\((\d{3,6})\)\s*$")

PLATFORM_ASR_API_ERROR_TEMPLATE: Final = (
    "[minimax-platform] speech_to_text：接口返回错误（code={code}，msg={msg}）"
)
PLATFORM_ASR_HTTP_ERROR_TEMPLATE: Final = (
    "[minimax-platform] speech_to_text：HTTP 请求失败（状态码 {status}）"
)
PLATFORM_ASR_BAD_REPLY_TEMPLATE: Final = (
    "[minimax-platform] speech_to_text: response is not a JSON object"
)


def _normalize_base_url(value: str) -> str:
    """末尾斜杠剪掉（`http://host/` 拼端点会出 `//v1`）。**不用裸 `.strip()`**。"""
    return value.rstrip("/")


def _language_header(language: str | None) -> str | None:
    """ASR 语言档 → BCP-47 请求头；`auto`/空 ⇒ `None`（不传，启用混合语言识别）。

    路由层只放 `auto/zh/en`；这里额外容忍 `yue` 等官方值，避免平台能力被本地
    枚举卡死（多语言是平台卖点，不是我们要挡的东西）。
    """
    if language is None:
        return None
    normalized = trim_text(language)
    if not normalized or normalized.lower() == "auto":
        return None
    return normalized


def _optional_number(value: Any) -> float | None:
    """有限数字才收（bool 不算）；平台文档的 `start`/`end`/`duration` 都是 number。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _error_detail(payload: Mapping[str, Any]) -> tuple[int | None, str]:
    """从平台错误体取 `(应用级码, 人类消息)`；两种官方形状都认。

    - OpenAI 风格（ASR 用这个）：`{error:{message:"... (2013)"}}` ⇒ 尾码解析；
    - `base_resp` 风格（上传/音色克隆等）：`{base_resp:{status_code, status_msg}}`。
    """
    error = payload.get("error")
    if isinstance(error, Mapping):
        message = error.get("message")
        if isinstance(message, str) and message:
            match = _TRAILING_ERROR_CODE_RE.search(message)
            code = int(match.group(1)) if match else None
            return code, message
    base_resp = payload.get("base_resp")
    if isinstance(base_resp, Mapping):
        raw_code = base_resp.get("status_code")
        code = (
            int(raw_code)
            if isinstance(raw_code, int) and not isinstance(raw_code, bool)
            else None
        )
        message = base_resp.get("status_msg")
        return code, message if isinstance(message, str) else ""
    return None, ""


def _error_message(status_code: int, code: int | None, detail: str) -> str:
    """拼一句**可出网**的失败话：状态 ＋ 应用码 ＋ 官方含义/上游消息（已脱敏）。"""
    info = platform_error_info(code) if code is not None else None
    human = sanitize_upstream_message(detail) or (info.meaning if info else "unknown")
    if code is None:
        return f"{PLATFORM_ASR_HTTP_ERROR_TEMPLATE.format(status=status_code)}（{human}）"
    return PLATFORM_ASR_API_ERROR_TEMPLATE.format(code=code, msg=human)


def _segments_from_payload(payload: Mapping[str, Any]) -> tuple[AsrSegment, ...]:
    """`segments[]` → `AsrSegment`（含 `speaker` 与可选词级时间戳）。

    容错照"外部输入不许信任"：段/词缺时间戳或类型不对就丢；`text` 不是字符串
    就按空串。平台的 `verbose_json` 段自带 `speaker`（`S1`/`S2`）；若服务端将来
    在段里再嵌 `words[]`，也按同一口径映射成 `AsrWord`。
    """
    raw_segments = payload.get("segments")
    if not isinstance(raw_segments, list):
        return ()
    segments: list[AsrSegment] = []
    for raw in raw_segments:
        if not isinstance(raw, Mapping):
            continue
        start = _optional_number(raw.get("start"))
        end = _optional_number(raw.get("end"))
        if start is None or end is None:
            continue
        words: list[AsrWord] = []
        raw_words = raw.get("words")
        if isinstance(raw_words, list):
            for raw_word in raw_words:
                if not isinstance(raw_word, Mapping):
                    continue
                word_start = _optional_number(raw_word.get("start"))
                word_end = _optional_number(raw_word.get("end"))
                if word_start is None or word_end is None:
                    continue
                word_text = raw_word.get("word")
                if not isinstance(word_text, str):
                    word_text = raw_word.get("text")
                words.append(
                    AsrWord(
                        word=word_text if isinstance(word_text, str) else "",
                        start=word_start,
                        end=word_end,
                    )
                )
        text = raw.get("text")
        speaker = raw.get("speaker")
        segments.append(
            AsrSegment(
                start=start,
                end=end,
                text=text if isinstance(text, str) else "",
                words=tuple(words),
                speaker=speaker if isinstance(speaker, str) and speaker else None,
            )
        )
    return tuple(segments)


class PlatformAsrTranscriber:
    """平台轨：multipart 直传 → `POST /v1/speech_to_text` → `AsrTranscript`。

    与 `CloudAsrTranscriber` 同形：`http` 是**注入点**（测试塞 `MockTransport`），
    自建客户端**惰性**建、`aclose()` 只关自建的那一个。
    """

    name: Final = "platform"

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        http: httpx.AsyncClient | None = None,
        timeout_seconds: float = PLATFORM_ASR_TIMEOUT_SECONDS,
    ) -> None:
        if timeout_seconds <= 0:
            raise ValueError(f"timeout_seconds 必须为正：{timeout_seconds!r}")
        self._explicit_base_url = base_url
        self._explicit_api_key = api_key
        self._http = http
        self._owns_http = http is None
        self._timeout_seconds = timeout_seconds

    # ── 凭据与客户端 ────────────────────────────────────────────────────

    def _base_url(self) -> str:
        """参数 → env → **缺省官方域名**（平台有公开域名，不需要像 Stardust 那样响亮失败）。"""
        for value, origin in (
            (self._explicit_base_url, "参数 base_url"),
            (os.environ.get(ENV_ASR_CLOUD_BASE_URL), f"环境变量 {ENV_ASR_CLOUD_BASE_URL}"),
        ):
            if value is None:
                continue
            if not trim_text(value):
                logger.warning("%s 是空串/纯空白，按「没配」处理", origin)
                continue
            return _normalize_base_url(value)
        return DEFAULT_PLATFORM_BASE_URL

    def _api_key(self) -> str:
        for value, origin in (
            (self._explicit_api_key, "参数 api_key"),
            (os.environ.get(ENV_ASR_CLOUD_API_KEY), f"环境变量 {ENV_ASR_CLOUD_API_KEY}"),
        ):
            if value is None:
                continue
            if not trim_text(value):
                logger.warning("%s 是空串/纯空白，按「没配」处理", origin)
                continue
            return value
        raise AsrNotConfiguredError(
            f"平台 ASR 未配置：请设置 {ENV_ASR_CLOUD_API_KEY}（凭据）；"
            f"{ENV_ASR_CLOUD_BASE_URL} 可选，缺省 {DEFAULT_PLATFORM_BASE_URL}。"
        )

    def _headers(self, language: str | None) -> dict[str, str]:
        """平台鉴权只要 Bearer；语言是**请求头**（不是体字段）。"""
        headers = {"Authorization": f"Bearer {self._api_key()}"}
        language_header = _language_header(language)
        if language_header is not None:
            headers["language"] = language_header
        return headers

    def _client(self) -> httpx.AsyncClient:
        """自建客户端：**第一次真发请求时**才建（同 `asr_cloud._client`）。

        出网口径走 `engines/proxy_policy`（env 代理 ＋ 回环豁免 ＋ 补回 SSL env）——
        平台 ASR 是**真出网**。
        """
        if self._http is None:
            from engines.proxy_policy import (  # noqa: PLC0415 —— 惰性：不建客户端就不读环境
                build_proxy_mounts,
                resolve_proxy_settings,
                resolve_tls_verify,
            )

            verify = resolve_tls_verify()
            self._http = httpx.AsyncClient(
                trust_env=False,
                verify=verify,
                mounts=build_proxy_mounts(resolve_proxy_settings(), verify=verify),
            )
        return self._http

    async def aclose(self) -> None:
        """关掉**本仓自建**的客户端；注入进来的不碰（同 `asr_cloud.aclose`）。"""
        if not self._owns_http or self._http is None:
            return
        await self._http.aclose()

    # ── 主干 ────────────────────────────────────────────────────────────

    async def transcribe(self, job: AsrJob) -> AsrTranscript:
        # ★ 凭据先查（fail fast）：别先读盘、先抽音——那样失败现场会变成
        # 一个跟"没配凭据"毫无关系的异常。
        self._base_url()
        self._api_key()
        tmp_dir: str | None = None
        try:
            upload_path = job.media_path
            if job.is_video:
                tmp_dir = await asyncio.to_thread(
                    tempfile.mkdtemp, f"{PLATFORM_ASR_TMP_PREFIX}extract-"
                )
                upload_path = str(Path(tmp_dir) / "audio.wav")
                try:
                    await extract_asr_audio(
                        job.media_path,
                        upload_path,
                        codec_args=(
                            "-ac",
                            PLATFORM_ASR_CHANNELS,
                            "-ar",
                            PLATFORM_ASR_SAMPLE_RATE,
                            "-c:a",
                            PLATFORM_ASR_SAMPLE_FORMAT,
                        ),
                    )
                except Exception as error:  # noqa: BLE001 —— 这一格按用户面折成友好句
                    logger.warning("平台 ASR 抽音失败：%s（%s）", job.media_path, error)
                    raise AsrInBandError(extraction_failure_message(error)) from error
            return await self._call_speech_to_text(job, upload_path)
        finally:
            if tmp_dir is not None:
                await asyncio.to_thread(shutil.rmtree, tmp_dir, True)

    async def _call_speech_to_text(
        self, job: AsrJob, upload_path: str
    ) -> AsrTranscript:
        raw = await asyncio.to_thread(Path(upload_path).read_bytes)
        files = {
            "file": (
                Path(upload_path).name,
                raw,
                audio_mime_for_path(upload_path),
            )
        }
        data = {
            "model": PLATFORM_ASR_MODEL,
            "response_format": PLATFORM_ASR_RESPONSE_FORMAT,
        }
        response = await self._request(
            "POST",
            PLATFORM_ASR_PATH,
            files=files,
            data=data,
            headers=self._headers(job.language),
            timeout=self._timeout_seconds,
        )
        if not response.is_success:
            payload = _json_mapping_or_empty(response)
            code, detail = _error_detail(payload)
            logger.error(
                "平台 ASR 失败：HTTP %s（code=%s）", response.status_code, code
            )
            raise AsrUpstreamError(
                _error_message(response.status_code, code, detail),
                status_code=response.status_code,
                upstream_code=code,
            )
        payload = self._json_object(response)
        base_resp = payload.get("base_resp")
        if isinstance(base_resp, Mapping):
            raw_code = base_resp.get("status_code")
            if isinstance(raw_code, int) and not isinstance(raw_code, bool) and raw_code != 0:
                code, detail = _error_detail(payload)
                logger.error("平台 ASR 应用级判错：code=%s", code)
                raise AsrUpstreamError(
                    _error_message(200, code, detail),
                    status_code=502,
                    upstream_code=code,
                )
        segments = _segments_from_payload(payload)
        text = payload.get("text")
        if not isinstance(text, str) or not text:
            # 平台契约里 `text` 等于 segments 的时间序拼接；缺了就自己拼（不假装知道更多）。
            text = "\n".join(segment.text for segment in segments)
        return AsrTranscript(
            text=text,
            segments=segments,
            provider=None,
            duration=_optional_number(payload.get("duration")),
            language=None,
        )

    async def _request(
        self,
        method: str,
        path: str,
        *,
        files: Mapping[str, tuple[str, bytes, str]] | None,
        data: Mapping[str, Any] | None,
        headers: Mapping[str, str],
        timeout: float,
    ) -> httpx.Response:
        url = f"{self._base_url()}{path}"
        try:
            return await self._client().request(
                method,
                url,
                files=files,
                data=data,
                headers=headers,
                timeout=timeout,
            )
        except httpx.HTTPError as error:
            # ★ 不记完整 URL／key：URL 可能带查询串，key 在头里。
            logger.error(
                "平台 ASR 出网失败：%s %s（%s）", method, path, type(error).__name__
            )
            raise AsrUpstreamError(
                f"平台 ASR 请求失败：{method} {path}",
                status_code=502,
            ) from error

    def _json_object(self, response: httpx.Response) -> dict[str, Any]:
        try:
            payload = response.json()
        except (json.JSONDecodeError, ValueError) as error:
            raise AsrUpstreamError(
                PLATFORM_ASR_BAD_REPLY_TEMPLATE, status_code=502
            ) from error
        if not isinstance(payload, Mapping):
            raise AsrUpstreamError(PLATFORM_ASR_BAD_REPLY_TEMPLATE, status_code=502)
        return dict(payload)


def _json_mapping_or_empty(response: httpx.Response) -> Mapping[str, Any]:
    """非 2xx 的体只用来**白名单取键**；不是对象 ⇒ 空映射（绝不回显原始响应）。"""
    try:
        payload = response.json()
    except (json.JSONDecodeError, ValueError):
        return {}
    return payload if isinstance(payload, Mapping) else {}


__all__: list[str] = [
    "ENV_ASR_CLOUD_API_KEY",
    "ENV_ASR_CLOUD_BASE_URL",
    "PLATFORM_ASR_CHANNELS",
    "PLATFORM_ASR_MODEL",
    "PLATFORM_ASR_SAMPLE_FORMAT",
    "PLATFORM_ASR_SAMPLE_RATE",
    "PLATFORM_ASR_PATH",
    "PLATFORM_ASR_RESPONSE_FORMAT",
    "PLATFORM_ASR_TIMEOUT_SECONDS",
    "PlatformAsrTranscriber",
]
