r"""ASR **本地轨**适配器——跟一台**自托管 ASR 服务**说话（**本仓自定路线**）。

## 为什么会有这一半

云轨的三条 ASR 路由全走托管服务，本地这一半在云轨之外单独实现。
用户提出的要求是
「**语音识别 做的，你负责把本地这块做好，做成可接 api 可接开源模型**」
⇒ 本文件就是"可接开源模型"那一半：**一个 HTTP 客户端**，指向一台**自托管**服务。

## 形状借谁

| 借的这一格 | 来路 |
|---|---|
| "跟一台自托管服务说话"（`base_url` 三级兜底 ＋ 惰性 `httpx` ＋ `http` 注入点） | `src/engines/comfyui_client.py` 的 `ComfyUIClient` docstring（`__init__` 的注入点／`_client` 的惰性客户端／`_resolve_base_url` 的三级兜底） |
| "本地模型 worker 长什么样"（FastAPI 常驻 `127.0.0.1` ＋ `POST /<能力>` ＋ 未装 ⇒ 503） | 同机 worker 的接口约定 |

⇒ 本轨的**服务侧**是同机常驻的本地 ASR worker（缺省 `127.0.0.1:7861`）。
换引擎（whisper.cpp／faster-whisper／FunASR／SenseVoice…）**只改 worker**，
本适配器与三条路由都不用改——这正是"可接开源模型"的落点。

## 为什么先归一化再调服务（**本仓自定，记录**）

本机现在能跑的引擎是 Windows 自带语音识别（`System.Speech`，zh-CN；**零下载**），
它要 **16k 单声道 PCM WAV**；而本地开源 ASR（whisper 一族）同样吃这一格式
（16 kHz mono 是它们的公共入口）。⇒ 定成**共同分母**：适配器先用 ffmpeg
（既有 `canvas.ffmpeg_tools` 那一层）把输入归一成 16k/单声道/PCM，
再把**绝对路径**交给同机的服务（同机 ⇒ 不需要上传，这是本地轨与云轨最大的结构差）。

## 失败面

- 服务没起／连不上 ⇒ `AsrUpstreamError(503)`（**不静默**）；
- 服务回非 2xx ⇒ `AsrUpstreamError(<那个状态码>)`，消息带服务自述的 `error`；
- 回 2xx 但体里 `ok` 不是真 ⇒ `AsrUpstreamError(502)`（本地服务自述失败那一格）。
三条路由按**各自那一族**的错误面翻（F-05 抛带状态码、F-14／F-15 in-band，见路由层）。
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import tempfile
from pathlib import Path
from typing import Any, Final

import httpx

from canvas.asr_transcriber import (
    AsrJob,
    AsrSegment,
    AsrTranscript,
    AsrUpstreamError,
    extract_asr_audio,
)
from canvas.value_semantics import trim_text

logger = logging.getLogger(__name__)


# ── 服务地址（env；缺省是**本机** worker 的常驻口）──────────────────────

ENV_ASR_LOCAL_BASE_URL: Final = "ASR_LOCAL_BASE_URL"
DEFAULT_ASR_LOCAL_BASE_URL: Final = "http://127.0.0.1:7861"

LOCAL_ASR_PATH: Final = "/asr"
LOCAL_ASR_HEALTH_PATH: Final = "/health"

# 归一化那三格（**本仓自定**：本机引擎与 whisper 一族的公共入口）。
LOCAL_ASR_CHANNELS: Final = "1"
LOCAL_ASR_SAMPLE_RATE: Final = "16000"
LOCAL_ASR_SAMPLE_FORMAT: Final = "pcm_s16le"

# 一次转写最多等多久：本地 CPU 引擎慢于实时是常态（**慢不等于挂**），
# 给足 30 分钟；真挂了由服务端的 503 + 这条超时兜。
LOCAL_ASR_TIMEOUT_SECONDS: Final = 1_800.0

# 临时目录前缀（同族 `stardust-asr-`，见 `canvas/asr_cloud.py`）。
ASR_TMP_PREFIX: Final = "stardust-asr-"

UNREACHABLE_TEMPLATE: Final = "本地 ASR 服务不可达（{base_url}）：{error}"
STATUS_TEMPLATE: Final = "本地 ASR 服务回 {status}：{detail}"
IN_BAND_TEMPLATE: Final = "本地 ASR 服务自述失败：{detail}"
BAD_REPLY_TEMPLATE: Final = "本地 ASR 服务回执不可用：{detail}"


def _normalize_base_url(value: str) -> str:
    """末尾斜杠剪掉（`http://host:7861/` 拼端点会出 `//asr`）。**不用裸 `.strip()`**。"""
    return value.rstrip("/")


class LocalAsrTranscriber:
    """本地轨：归一化 → `POST {base}/asr` → 转写结果（形状见模块头）。"""

    name: Final = "local"

    def __init__(
        self,
        *,
        base_url: str | None = None,
        http: httpx.AsyncClient | None = None,
        timeout_seconds: float = LOCAL_ASR_TIMEOUT_SECONDS,
    ) -> None:
        if timeout_seconds <= 0:
            raise ValueError(f"timeout_seconds 必须为正：{timeout_seconds!r}")
        self._explicit_base_url = base_url
        self._http = http
        self._owns_http = http is None
        self._timeout_seconds = timeout_seconds

    # ── 地址与客户端 ────────────────────────────────────────────────────

    def _base_url(self) -> str:
        """三级：参数 → env → **缺省的本机口**（同 `comfyui_client._resolve_base_url`）。

        本地轨**没有"没配"这一格**——它的缺省就是一个真地址（本机 worker）；
        空串/纯空白按"没配"往下找（几乎总是"配了但没填"的产物）。
        """
        import os

        for value, origin in (
            (self._explicit_base_url, "参数 base_url"),
            (os.environ.get(ENV_ASR_LOCAL_BASE_URL), f"环境变量 {ENV_ASR_LOCAL_BASE_URL}"),
        ):
            if value is None:
                continue
            if not trim_text(value):
                logger.warning("%s 是空串/纯空白，按「没配」处理，继续往下找", origin)
                continue
            return _normalize_base_url(value)
        return DEFAULT_ASR_LOCAL_BASE_URL

    def _client(self) -> httpx.AsyncClient:
        """自建客户端（惰性 ＋ `trust_env=False`）。

        ★ 与云轨**故意不同**：本地轨打的是**回环**，代理一律不沾（`trust_env=False`
        就够——不需要 `proxy_policy` 那套 env 代理＋豁免）。这与 `comfyui_client`
        的结论同向：回环走注册表里的代理会把"根本没连上"读成"营业性拒绝"。
        """
        if self._http is None:
            self._http = httpx.AsyncClient(trust_env=False)
        return self._http

    async def aclose(self) -> None:
        """关掉**本仓自建**的客户端；注入进来的不碰（同 `comfyui_client.aclose`）。"""
        if not self._owns_http or self._http is None:
            return
        await self._http.aclose()

    # ── 主干 ────────────────────────────────────────────────────────────

    async def transcribe(self, job: AsrJob) -> AsrTranscript:
        base_url = self._base_url()
        tmp_dir = await asyncio.to_thread(tempfile.mkdtemp, f"{ASR_TMP_PREFIX}local-")
        try:
            audio_path = str(Path(tmp_dir) / "audio.wav")
            await extract_asr_audio(
                job.media_path,
                audio_path,
                codec_args=(
                    "-ac",
                    LOCAL_ASR_CHANNELS,
                    "-ar",
                    LOCAL_ASR_SAMPLE_RATE,
                    "-c:a",
                    LOCAL_ASR_SAMPLE_FORMAT,
                ),
            )
            body: dict[str, Any] = {
                "audio_path": audio_path,
                "language": job.language,
            }
            try:
                response = await self._client().post(
                    f"{base_url}{LOCAL_ASR_PATH}",
                    json=body,
                    timeout=self._timeout_seconds,
                )
            except httpx.HTTPError as error:
                logger.error("本地 ASR 出网失败：%s（%s）", base_url, error)
                raise AsrUpstreamError(
                    UNREACHABLE_TEMPLATE.format(base_url=base_url, error=error),
                    status_code=503,
                ) from error

            if not response.is_success:
                detail = _reply_error_text(response)
                logger.error("本地 ASR 服务回 %s：%s", response.status_code, detail)
                raise AsrUpstreamError(
                    STATUS_TEMPLATE.format(status=response.status_code, detail=detail),
                    status_code=response.status_code,
                )

            payload = _reply_object(response)
            if payload.get("ok") is not True:
                detail = (
                    payload.get("error")
                    if isinstance(payload.get("error"), str)
                    else repr(payload)
                )
                logger.error("本地 ASR 服务自述失败：%s", detail)
                raise AsrUpstreamError(
                    IN_BAND_TEMPLATE.format(detail=detail), status_code=502
                )
            return _transcript_from_payload(payload)
        finally:
            await asyncio.to_thread(shutil.rmtree, tmp_dir, True)


def _reply_error_text(response: httpx.Response) -> str:
    """非 2xx 时把服务自述那句捞出来（`{ok:false,error}` 优先，退原始文本）。"""
    try:
        payload = response.json()
    except (json.JSONDecodeError, ValueError):
        return response.text
    if isinstance(payload, dict) and isinstance(payload.get("error"), str):
        return payload["error"]
    return response.text


def _reply_object(response: httpx.Response) -> dict[str, Any]:
    try:
        payload = response.json()
    except (json.JSONDecodeError, ValueError) as error:
        raise AsrUpstreamError(
            BAD_REPLY_TEMPLATE.format(detail=response.text[:200]), status_code=502
        ) from error
    if not isinstance(payload, dict):
        raise AsrUpstreamError(
            BAD_REPLY_TEMPLATE.format(detail=repr(payload)), status_code=502
        )
    return payload


def _optional_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _transcript_from_payload(payload: dict[str, Any]) -> AsrTranscript:
    """本地服务的回体 → `AsrTranscript`（段是 `{start,end,text}` 三键）。

    容错照**不用信任外部输入**那条（规范第 6 条）：段/词缺时间戳就丢，
    类型不对就丢——本地服务是**另一个进程**，它的回体同样是外部输入。
    """
    segments: list[AsrSegment] = []
    raw_segments = payload.get("segments")
    if isinstance(raw_segments, list):
        for raw in raw_segments:
            if not isinstance(raw, dict):
                continue
            start = _optional_number(raw.get("start"))
            end = _optional_number(raw.get("end"))
            if start is None or end is None:
                continue
            text = raw.get("text")
            segments.append(
                AsrSegment(
                    start=start,
                    end=end,
                    text=text if isinstance(text, str) else "",
                )
            )
    text = payload.get("text")
    provider = payload.get("provider")
    # ★ P-51 语义变更：worker 回的 `language` 是**本次生效的 culture**（如 `zh-CN`），
    # 原请求值另在 `language_requested`（本适配器只消费生效值——F-05 回体、MCP
    # 歌词支、F-14 记录都靠这一格）。★ 混版要求：旧 worker **也回 `language`**，但那是
    # **请求值原样回显**（不是生效值）、且没有 `language_requested` ⇒ 新网关连旧 worker
    # 会把请求值当生效值上报。网关与 worker 必须**同版本升级**（本仓同包发布）。
    language = payload.get("language")
    return AsrTranscript(
        text=text if isinstance(text, str) else "",
        segments=tuple(segments),
        provider=provider if isinstance(provider, str) else "local",
        duration=_optional_number(payload.get("duration")),
        language=language if isinstance(language, str) else None,
    )


__all__: list[str] = [
    "DEFAULT_ASR_LOCAL_BASE_URL",
    "ENV_ASR_LOCAL_BASE_URL",
    "LOCAL_ASR_HEALTH_PATH",
    "LOCAL_ASR_PATH",
    "LocalAsrTranscriber",
]
