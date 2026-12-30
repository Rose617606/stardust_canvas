r"""TTS **本地轨**适配器——跟一台**自托管 TTS 服务**说话（**本仓自定路线**）。

## 这一半的由来

既有配音五条全走云，"本地"那一半之前没有落点。轨 379 的双轨定案
（「每个音频能力同时提供开源模型（自托管）与官方 API 两条轨」）里，
本文件就是"开源模型"那一半：**一个 HTTP 客户端**，指向一台**自托管**服务。

## 形状参照（与 `asr_local.py` 同形）

| 借的这一格 | 参照 |
|---|---|
| "跟一台自托管服务说话"（`base_url` 三级兜底 ＋ 惰性 `httpx` ＋ `http` 注入点） | `canvas/asr_local.py`（它自己又是参照 `engines/comfyui_client` 的） |
| "本地模型 worker 长什么样"（FastAPI 常驻 `127.0.0.1` ＋ `POST /<能力>` ＋ 未装 ⇒ 503） | 早期本地 worker 记录（已移除，另起本地 TTS worker） |

⇒ 本轨的**服务侧**是同机常驻的本地 TTS worker（缺省 `127.0.0.1:7862`）。
换引擎（IndexTTS／VoxCPM2／Kokoro／CosyVoice…）**只改 worker**，
本适配器与五条路由无需改动——这正是"可接开源模型"的落点。

## 本地轨的两格"不支持"

`clone_voice`／`design_voice` 抛 `TtsTrackUnsupportedError`（**不假装**）：
本机没有可零下载跑起来的克隆／音色设计引擎（仓内记录过的早期本地 worker
需要 GPU ＋ 15GB 权重，记录态＝已移除）。要换成真能跑的声音克隆引擎，
那一跳在 **worker**（加一个 `_clone_<engine>()`），本适配器签名不动。

## 失败面（P-57：结构化四格跟着异常走）

- 服务没起／连不上 ⇒ `TtsUpstreamError(503, stage="local_request", retryable=True)`；
  读超时同一状态但 `retryable=False`（上游可能已接活）；
- 服务回非 2xx ⇒ `TtsUpstreamError(<那个状态码>, upstream_status=<那个状态码>,
  stage="local_http")`，消息只取服务自述的 `detail`／`error`（已知键）；
- 回 2xx 但体里 `ok` 不是真 ⇒ `upstream_status=200` ＋ `stage="local_http"`；
- 回执不是 JSON/对象 ⇒ `stage="parse"`（绝不把 body 原始内容塞进异常）。
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

import httpx

from canvas.ffmpeg_tools import FfmpegError, run_ffmpeg
from canvas.value_semantics import trim_text
from canvas.tts_synthesizer import (
    DEFAULT_VOICE_ID,
    STAGE_LOCAL_HTTP,
    STAGE_LOCAL_REQUEST,
    STAGE_PARSE,
    TRACK_LOCAL,
    TtsNotConfiguredError,
    TtsRequest,
    TtsResult,
    TtsTrackUnsupportedError,
    TtsUpstreamError,
    VoiceCloneRequest,
    VoiceCloneResult,
    VoiceDesignRequest,
    VoiceDesignResult,
    sanitize_upstream_message,
)

logger = logging.getLogger(__name__)


# ── 服务地址（env；缺省是**本机** worker 的常驻口）──────────────────────

ENV_TTS_LOCAL_BASE_URL: Final = "TTS_LOCAL_BASE_URL"
DEFAULT_TTS_LOCAL_BASE_URL: Final = "http://127.0.0.1:7862"

LOCAL_TTS_PATH: Final = "/tts"
LOCAL_TTS_VOICES_PATH: Final = "/voices"
LOCAL_TTS_HEALTH_PATH: Final = "/health"

# 一次合成最多等多久：本地 CPU 引擎慢于实时是常态（**慢不等于挂**），给足 10 分钟。
LOCAL_TTS_TIMEOUT_SECONDS: Final = 600.0

# 临时目录前缀（同族 `asr_local.py` 的 `stardust-asr-`）。
TTS_TMP_PREFIX: Final = "stardust-tts-"

# 落点转码：本机引擎只出 WAV（`SetOutputToWaveFile`），而落点那一格是 `.mp3`
# （`media_asset_record.EXT_MAP["audio"]`）⇒ 这一跳用既有 ffmpeg 层转一道。
# Why 不把 wav 直接改名叫 mp3：文件名进的是**路径**，扩展名与容器不符就是个假名。
LOCAL_TTS_WAV_SUFFIX: Final = ".wav"
LOCAL_TTS_MP3_SUFFIX: Final = ".mp3"
LOCAL_TTS_MP3_BITRATE: Final = "192k"
LOCAL_TTS_FFMPEG_TIMEOUT_MS: Final = 300_000

UNREACHABLE_TEMPLATE: Final = "本地 TTS 服务不可达（{base_url}）：{error}"
STATUS_TEMPLATE: Final = "本地 TTS 服务回 {status}：{detail}"
STATUS_FALLBACK_TEMPLATE: Final = "本地 TTS 服务回 {status}。"
IN_BAND_TEMPLATE: Final = "本地 TTS 服务自述失败：{detail}"
IN_BAND_FALLBACK_TEMPLATE: Final = "本地 TTS 服务自述失败。"
BAD_REPLY_TEMPLATE: Final = "本地 TTS 服务回执不可用：{detail}"

CLONE_UNSUPPORTED_MESSAGE: Final = (
    "本地轨不支持音色克隆：本机没有可零下载跑起来的克隆引擎"
    "（仓内登记的开源声音克隆件需要 GPU 与 15GB 权重，登记态＝已移除）。"
    "要开这一格：换一台带声音克隆能力的本地引擎（改本地 TTS worker），"
    "或把 TTS_PROVIDER 切到 cloud 用官方 API 轨。"
)
DESIGN_UNSUPPORTED_MESSAGE: Final = (
    "本地轨不支持音色设计：本机没有可零下载跑起来的音色设计引擎"
    "（voice-design 是上游算法）。要开这一格：接一台本地设计引擎，"
    "或把 TTS_PROVIDER 切到 cloud 用官方 API 轨。"
)


def _normalize_base_url(value: str) -> str:
    """末尾斜杠剪掉（`http://host:7862/` 拼端点会出 `//tts`）。**不用裸 `.strip()`**。"""
    return value.rstrip("/")


def _local_voice_preference(voice_id: str) -> str:
    """本地引擎的嗓音**偏好**：云端缺省那把云嗓子 ⇒ 空串（＝没指定）。"""
    if voice_id == DEFAULT_VOICE_ID:
        return ""
    return voice_id


class LocalTtsSynthesizer:
    """本地轨：`POST {base}/tts` 合成、`GET {base}/voices` 列音色（形状见模块头）。"""

    name: Final = TRACK_LOCAL
    async_capable: Final = True

    def __init__(
        self,
        *,
        base_url: str | None = None,
        http: httpx.AsyncClient | None = None,
        timeout_seconds: float = LOCAL_TTS_TIMEOUT_SECONDS,
    ) -> None:
        if timeout_seconds <= 0:
            raise ValueError(f"timeout_seconds 必须为正：{timeout_seconds!r}")
        self._explicit_base_url = base_url
        self._http = http
        self._owns_http = http is None
        self._timeout_seconds = timeout_seconds

    # ── 地址与客户端 ────────────────────────────────────────────────────

    def _base_url(self) -> str:
        """三级：参数 → env → **缺省的本机口**（同 `asr_local._base_url`）。

        空串/纯空白按"没配"往下找（几乎总是"配了但没填"的产物）。
        """
        for value, origin in (
            (self._explicit_base_url, "参数 base_url"),
            (os.environ.get(ENV_TTS_LOCAL_BASE_URL), f"环境变量 {ENV_TTS_LOCAL_BASE_URL}"),
        ):
            if value is None:
                continue
            if not trim_text(value):
                logger.warning("%s 是空串/纯空白，按「没配」处理，继续往下找", origin)
                continue
            return _normalize_base_url(value)
        return DEFAULT_TTS_LOCAL_BASE_URL

    def _client(self) -> httpx.AsyncClient:
        """自建客户端（惰性 ＋ `trust_env=False`）：本地轨打的是**回环**，代理一律不沾。"""
        if self._http is None:
            self._http = httpx.AsyncClient(trust_env=False)
        return self._http

    async def aclose(self) -> None:
        """关掉**本仓自建**的客户端；注入进来的不碰（同 `asr_local.aclose`）。"""
        if not self._owns_http or self._http is None:
            return
        await self._http.aclose()

    # ── 主干 ────────────────────────────────────────────────────────────

    async def ensure_ready(self) -> None:
        """本地轨**没有"没配"这一格**（缺省就是本机口）⇒ 无事可查。

        服务没起这一格**故意不在这里探**：探一次就多一跳 HTTP（提交口要同步等它），
        而"服务不在"会在后台任务里**响亮失败**（`TtsUpstreamError(503)` ＋ 日志）
        ——照实记录，不假装探过。
        """
        return None

    async def synthesize(self, request: TtsRequest) -> TtsResult:
        """`POST {base}/tts`（worker 写 WAV）→ **转码到落点** → `TtsResult`。

        worker 只出 WAV、落点是 `.mp3` ⇒ 中间那一跳转码在**适配器**（不是 worker）：
        换引擎（出 mp3 的引擎）时只改 worker 的返回约定，这一跳按扩展名跳过。
        """
        tmp_dir = await asyncio.to_thread(tempfile.mkdtemp, f"{TTS_TMP_PREFIX}local-")
        try:
            wav_path = str(Path(tmp_dir) / "speech.wav")
            payload = await self._request_json(
                "POST",
                LOCAL_TTS_PATH,
                json_body={
                    "text": request.text,
                    # ★ 云端那格缺省音色是**云侧名字**（`Friendly_Person`）——
                    # 本机引擎没有它。按"**没指定**"办（空串），由 worker 挑本机缺省嗓音；
                    # **客户端显式点名**的未知嗓音仍然会在 worker 那侧响亮失败
                    # （`voice not installed: X`）。本仓自定语义，记录在案。
                    "voice_id": _local_voice_preference(request.voice_id),
                    "speed": request.speed,
                    "output_path": wav_path,
                },
            )
            if payload.get("ok") is not True:
                raise _in_band_error(payload, context="合成")
            path = payload.get("path")
            produced = path if isinstance(path, str) and path else wav_path
            await self._publish(produced, request.output_path)
            return TtsResult(
                audio_path=request.output_path,
                duration=_optional_number(payload.get("duration")) or 0.0,
                subtitle_path=None,
            )
        finally:
            await asyncio.to_thread(shutil.rmtree, tmp_dir, True)

    async def _publish(self, produced_path: str, output_path: str) -> None:
        """把引擎产物摆到落点：`.wav` ⇒ 直接搬；`.mp3` ⇒ ffmpeg 转一道。"""
        suffix = Path(output_path).suffix.lower()
        target = Path(output_path)
        # Why 挪线程：落点父目录可能是网络盘/大目录，`mkdir` 是同步盘调用；
        # 本方法在 `synthesize` 的请求链上跑在事件循环线程，慢盘会卡住整个循环。
        await asyncio.to_thread(target.parent.mkdir, parents=True, exist_ok=True)
        if suffix == LOCAL_TTS_WAV_SUFFIX:
            await asyncio.to_thread(os.replace, produced_path, output_path)
            return
        if suffix != LOCAL_TTS_MP3_SUFFIX:
            raise TtsNotConfiguredError(
                f"本地轨只出 {LOCAL_TTS_WAV_SUFFIX}／{LOCAL_TTS_MP3_SUFFIX}，"
                f"落点是 {output_path!r}——换落点或给 worker 接一个能出该格式的引擎。"
            )
        try:
            await run_ffmpeg(
                [
                    "-i",
                    produced_path,
                    "-c:a",
                    "libmp3lame",
                    "-b:a",
                    LOCAL_TTS_MP3_BITRATE,
                    "-y",
                    output_path,
                ],
                timeout_ms=LOCAL_TTS_FFMPEG_TIMEOUT_MS,
            )
        except FfmpegError as error:
            # 转码这一跳跑不起来 ⇒ 与"服务没起"同一族：本地轨的环境没配好（响亮）。
            logger.error("本地 TTS 转码失败：%s", error)
            raise TtsNotConfiguredError(
                f"本地轨转码需要 ffmpeg（把 WAV 转成 {LOCAL_TTS_MP3_SUFFIX}）：{error}"
            ) from error

    async def list_voices(self) -> tuple[Mapping[str, Any], ...]:
        payload = await self._request_json("GET", LOCAL_TTS_VOICES_PATH, json_body=None)
        if payload.get("ok") is not True:
            raise _in_band_error(payload, context="音色库")
        raw = payload.get("voices")
        if not isinstance(raw, list):
            # 另一个进程的回体同样是**外部输入**：形状不对就丢，别把它塞进回体。
            logger.warning("本地 TTS 音色库回体不是数组：%r", raw)
            return ()
        return tuple(item for item in raw if isinstance(item, Mapping))

    async def clone_voice(self, request: VoiceCloneRequest) -> VoiceCloneResult:
        """本地轨**做不了**这件事 ⇒ 响亮失败（见模块头那两格"不支持"）。"""
        del request
        raise TtsTrackUnsupportedError(CLONE_UNSUPPORTED_MESSAGE)

    async def design_voice(self, request: VoiceDesignRequest) -> VoiceDesignResult:
        """本地轨**做不了**这件事 ⇒ 响亮失败（见模块头那两格"不支持"）。"""
        del request
        raise TtsTrackUnsupportedError(DESIGN_UNSUPPORTED_MESSAGE)

    # ── 底层 ────────────────────────────────────────────────────────────

    async def _request_json(
        self, method: str, path: str, *, json_body: Mapping[str, Any] | None
    ) -> dict[str, Any]:
        base_url = self._base_url()
        url = f"{base_url}{path}"
        try:
            response = await self._client().request(
                method, url, json=json_body, timeout=self._timeout_seconds
            )
        except httpx.HTTPError as error:
            # 连接失败＝请求确定没到上游 ⇒ 可重试；读超时＝上游可能已接活 ⇒ 不盲目重试。
            retryable = isinstance(error, (httpx.ConnectError, httpx.ConnectTimeout))
            if isinstance(error, httpx.ReadTimeout):
                message = f"本地 TTS 服务读超时（{base_url}）"
            elif retryable:
                message = UNREACHABLE_TEMPLATE.format(base_url=base_url, error="连接失败")
            else:
                message = UNREACHABLE_TEMPLATE.format(
                    base_url=base_url, error=type(error).__name__
                )
            # 日志只留 stage/类型：异常原始内容可能带代理地址等外部信息。
            logger.error(
                "本地 TTS 出网失败：%s（%s, stage=%s）",
                method,
                type(error).__name__,
                STAGE_LOCAL_REQUEST,
            )
            raise TtsUpstreamError(
                message,
                status_code=503,
                retryable=retryable,
                stage=STAGE_LOCAL_REQUEST,
            ) from error
        if not response.is_success:
            detail = sanitize_upstream_message(_error_text(response))
            logger.error(
                "本地 TTS 服务回 %s（stage=%s）", response.status_code, STAGE_LOCAL_HTTP
            )
            raise TtsUpstreamError(
                STATUS_TEMPLATE.format(status=response.status_code, detail=detail)
                if detail
                else STATUS_FALLBACK_TEMPLATE.format(status=response.status_code),
                status_code=response.status_code,
                upstream_status=response.status_code,
                stage=STAGE_LOCAL_HTTP,
                upstream_message=detail or None,
            )
        return _reply_object(response)


def _in_band_error(payload: Mapping[str, Any], *, context: str) -> TtsUpstreamError:
    """HTTP 200 ＋ 体里 `ok` 不是真：本地服务**自述**失败（仍是一次上游答复）。

    `upstream_status=200` 是事实，路由层据此走"上游拒绝"那一格；`retryable=False`
    因为响应已经完整到达、重试原样再错（与传输层失败区分开）。
    """
    detail = sanitize_upstream_message(_payload_error(payload))
    logger.error("本地 TTS %s 自述失败（stage=%s）", context, STAGE_LOCAL_HTTP)
    return TtsUpstreamError(
        IN_BAND_TEMPLATE.format(detail=detail)
        if detail
        else IN_BAND_FALLBACK_TEMPLATE,
        status_code=502,
        upstream_status=200,
        retryable=False,
        stage=STAGE_LOCAL_HTTP,
        upstream_message=detail or None,
    )


def _error_text(response: httpx.Response) -> str:
    """非 2xx 时把服务自述那句捞出来（只认**已知键** `detail`／`error`）。

    为什么不再退 `response.text`：任意 body 是外部输入，可能夹带凭据/HTML；
    P-57 只允许已知键的人类消息进入回体。
    """
    try:
        payload = response.json()
    except ValueError:
        return ""
    if isinstance(payload, Mapping):
        for key in ("detail", "error"):
            value = payload.get(key)
            if isinstance(value, str) and value:
                return value
    return ""


def _reply_object(response: httpx.Response) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError as error:
        raise TtsUpstreamError(
            BAD_REPLY_TEMPLATE.format(detail="不是 JSON"),
            status_code=502,
            upstream_status=response.status_code,
            stage=STAGE_PARSE,
        ) from error
    if not isinstance(payload, Mapping):
        raise TtsUpstreamError(
            BAD_REPLY_TEMPLATE.format(detail="不是对象"),
            status_code=502,
            upstream_status=response.status_code,
            stage=STAGE_PARSE,
        )
    return dict(payload)


def _payload_error(payload: Mapping[str, Any]) -> str:
    for key in ("error", "detail"):
        value = payload.get(key)
        if isinstance(value, str) and value:
            return value
    # 不把整个 body 的 repr 当消息（任意 body ≠ 人类消息）。
    return ""


def _optional_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


__all__: list[str] = [
    "DEFAULT_TTS_LOCAL_BASE_URL",
    "ENV_TTS_LOCAL_BASE_URL",
    "LOCAL_TTS_HEALTH_PATH",
    "LOCAL_TTS_PATH",
    "LOCAL_TTS_VOICES_PATH",
    "LocalTtsSynthesizer",
]
