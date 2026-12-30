r"""TTS **云 worker 轨**适配器——G-02 的云端 worker。

## 这条轨是什么（与 `cloud`／`local` 的区别）

| 轨 | 执行体 | 契约 |
|---|---|---|
| `local` | 同机常驻的本地 TTS worker | `POST /tts` 一发同步回 WAV |
| `cloud` | MiniMax 官方平台 | 平台自己的 JSON 端点 |
| **`cloud_worker`** | **GPU 机上的 G-02 worker** | **上传 → 轮询 → 下载**的无状态 job 面 |

`cloud_worker` 的契约**只**来自云端 worker 的 README 的「契约」节：

1. 提交：`POST {CLOUD_WORKER_URL}/v1/jobs`，`multipart/form-data`：
   `file`（TTS 文本字节）、`kind=tts`、`params`（JSON 对象文本）→ `202 {job_id,status}`；
   幂等重放 `200`；
2. 轮询：`GET /v1/jobs/{job_id}` → `200 {job_id,status,progress,error?}`；
   `status` ∈ `queued/running/succeeded/failed/cancelled/expired`；
3. 结果：`GET /v1/jobs/{job_id}/result` → `200 application/octet-stream`；
   `409 JOB_NOT_READY`／`410 JOB_EXPIRED`／`404 JOB_NOT_FOUND`。
4. 鉴权：`Authorization: Bearer <CLOUD_WORKER_TOKEN>`，`/v1/*` 全部要 token。

★ **不扩契约**：worker 只有 `tts`／`asr` 两种 kind、只有 job 三跳；本文件只做 TTS，
不碰图片/视频，也不替 worker 发明音色库端点。

## 选轨与配置

- 轨名 `cloud_worker`（`TTS_PROVIDER` 的第三个取值，见 `canvas/tts_synthesizer.py`）；
- 基址/凭据：env `CLOUD_WORKER_URL`／`CLOUD_WORKER_TOKEN`。**缺 ⇒ 响亮失败**
  （`TtsNotConfiguredError`，句子能照着做），**不回落**本地或云轨——"以为在打 GPU
  worker、其实在打本机引擎"正是选轨口要杀的那类静默。
- `ensure_ready` 只查这两件配置（与云轨同口径）：不在提交口同步探一次网络——
  worker 不在会在后台任务里**响亮失败**（`TtsUpstreamError` ＋ 日志），不假装探过。

## 三格"不支持"（响亮，不假装）

worker 契约没有音色库／克隆／音色设计端点 ⇒ `list_voices`／`clone_voice`／
`design_voice` 一律抛 `TtsTrackUnsupportedError`（路由层照实回 501）。
**不返回空表、不静默降级**：空表会让前端以为"这台 worker 一个音色都没有"，
而不是"这条轨根本没有这个能力"。

## 合成结果的形状

结果口只回**一份音频字节**（没有时长、没有字幕）。本文件：

- 字节非空校验后落 `request.output_path`（`asyncio.to_thread` 写盘）；
- `duration` 用既有 `probe_duration` 探盘（探不出 ⇒ 0.0，与云轨同口径）；
- **不产字幕**（`subtitle_path=None`）——worker 契约没有字幕通道，与本地轨同一格记录。

★ 缺省云音色 `Friendly_Person` 按"**没指定**"办（不发给 worker）：GPU 机上的开源
TTS 大多没有这把云侧名字的嗓音；客户端显式点名的未知嗓音仍由 worker 响亮失败。

## 幂等键：**不发**（有意）

worker 的幂等键**失败不释放**（README：同键重投仍是同一条 `failed`）。若本文件按文本
哈希自动发键，一次模型失败就会把"重试同一段文本"永久钉死；而按每次请求随机生成
键，单发调用又没有重放收益。⇒ 本文件**不传** `Idempotency-Key`；要幂等的调用方
（将来的网关重试层）自己决定键的粒度。

## 失败面（P-57：结构化四格跟着异常走）

| 情形 | 映射 |
|---|---|
| 连不上／超时（传输层） | `TtsUpstreamError(503, stage=cloud_request, retryable=连接失败 true／读超时 false)` |
| 非 2xx（401/403/400/413/429/5xx…） | `upstream_status=<真实状态>` ＋ `stage=cloud_response`；worker 的 `code`／`message` 只取**已知键**并脱敏 |
| 状态口/结果口 `404` | 明确句（`JOB_NOT_FOUND`：worker 重启会丢内存 job 表） |
| 状态口/结果口 `410` | 明确句（`JOB_EXPIRED`：结果按 TTL 清理） |
| `succeeded` 但结果字节为空 | `stage=parse`（拒绝把空文件当成功） |
| job `failed` | 抛出带 worker `error` 的异常（脱敏后） |
| job `cancelled`／`expired` | 明确句 |
| 轮询超过上限 | `stage=cloud_request` ＋ `retryable=False`（job 可能仍在跑，但本适配器不再等） |

## 轮询上限

`CLOUD_WORKER_POLL_TIMEOUT_SECONDS`（缺省 600s，与本地轨的 10 分钟同一把尺）是
**整次合成**的等待上限；间隔 `CLOUD_WORKER_POLL_INTERVAL_SECONDS`（缺省 1s）。
两者都可从构造函数注入（测试不需要真睡）。轮询中的 429/5xx 与连接失败**在期限内**
继续重试（GET 幂等）；401/403/408 与读超时立刻失败。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final
from urllib.parse import quote, urlsplit

import httpx

from canvas.ffmpeg_tools import probe_duration
from canvas.cloud_http_common import write_bytes
from canvas.value_semantics import trim_text
from canvas.tts_synthesizer import (
    DEFAULT_VOICE_ID,
    STAGE_CLOUD_REQUEST,
    STAGE_CLOUD_RESPONSE,
    STAGE_PARSE,
    TRACK_CLOUD_WORKER,
    TtsBadRequestError,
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


# ── 配置（env；worker 是远端，**没有**可用的缺省地址）────────────────────

ENV_CLOUD_WORKER_URL: Final = "CLOUD_WORKER_URL"
ENV_CLOUD_WORKER_TOKEN: Final = "CLOUD_WORKER_TOKEN"
CLOUD_WORKER_URL_SCHEMES: Final[frozenset[str]] = frozenset({"http", "https"})

BASE_URL_MISSING_MESSAGE: Final = (
    f"cloud_worker 轨未配置：请设置 {ENV_CLOUD_WORKER_URL}"
    "（GPU 机上 G-02 worker 的基址，例如 https://gpu-host.tailnet.ts.net）"
    f"与 {ENV_CLOUD_WORKER_TOKEN}（Bearer 凭据）。"
)
TOKEN_MISSING_MESSAGE: Final = (
    f"cloud_worker 轨未配置：请设置 {ENV_CLOUD_WORKER_TOKEN}"
    f"（与 worker 侧同一个值）；基址见 {ENV_CLOUD_WORKER_URL}。"
)
BASE_URL_INVALID_TEMPLATE: Final = (
    "cloud_worker 轨的基址不可用（来自 {origin}）：只接受 http/https 绝对地址"
    f"（带主机名，不带查询串/片段）。请检查 {ENV_CLOUD_WORKER_URL}。"
)
TOKEN_INVALID_MESSAGE: Final = (
    f"cloud_worker 轨的凭据不可用：{ENV_CLOUD_WORKER_TOKEN} 必须是 ASCII、"
    "且不含换行/控制字符（HTTP 头装不下非 ASCII 与换行）。请重新生成 token。"
)
_TOKEN_FORBIDDEN_CHARS: Final[tuple[str, ...]] = ("\r", "\n", "\0")


# ── worker 契约（只读云端 worker 的 README「契约」节）────────

CLOUD_WORKER_JOBS_PATH: Final = "/v1/jobs"
CLOUD_WORKER_RESULT_SUFFIX: Final = "/result"
CLOUD_WORKER_TTS_KIND: Final = "tts"
CLOUD_WORKER_TTS_INPUT_FILENAME: Final = "input.txt"
CLOUD_WORKER_TTS_INPUT_MIME: Final = "text/plain; charset=utf-8"

JOB_STATUS_QUEUED: Final = "queued"
JOB_STATUS_RUNNING: Final = "running"
JOB_STATUS_SUCCEEDED: Final = "succeeded"
JOB_STATUS_FAILED: Final = "failed"
JOB_STATUS_CANCELLED: Final = "cancelled"
JOB_STATUS_EXPIRED: Final = "expired"
ACTIVE_JOB_STATUSES: Final[frozenset[str]] = frozenset(
    {JOB_STATUS_QUEUED, JOB_STATUS_RUNNING}
)

ERROR_JOB_NOT_FOUND: Final = "JOB_NOT_FOUND"
ERROR_JOB_EXPIRED: Final = "JOB_EXPIRED"

# 三格"做不了"的句子都带**下一步**（切哪条轨／补哪个端点），否则调用方只能猜。
VOICES_UNSUPPORTED_MESSAGE: Final = (
    "cloud_worker 轨不支持列音色：G-02 worker 契约只有 /v1/jobs（提交/轮询/下载），"
    "没有音色库端点。要列音色：把 TTS_PROVIDER 切到 cloud（官方 API 轨）"
    "或 local（本机 worker）。"
)
CLONE_UNSUPPORTED_MESSAGE: Final = (
    "cloud_worker 轨不支持音色克隆：G-02 worker 契约没有克隆端点。"
    "要开这一格：把 TTS_PROVIDER 切到 cloud（官方 API 轨），"
    "或先在 worker 里加一个声音克隆 kind（本适配器只做 tts，不替 worker 扩契约）。"
)
DESIGN_UNSUPPORTED_MESSAGE: Final = (
    "cloud_worker 轨不支持音色设计：G-02 worker 契约没有设计端点。"
    "要开这一格：把 TTS_PROVIDER 切到 cloud（官方 API 轨），"
    "或先在 worker 里加一个设计 kind（本适配器只做 tts，不替 worker 扩契约）。"
)

EMPTY_TEXT_MESSAGE: Final = "cloud_worker 轨拒绝空文本：TTS 文本不能为空或纯空白。"
EMPTY_OUTPUT_MESSAGE: Final = "cloud_worker 轨需要非空的 output_path（落盘位置）。"
EMPTY_RESULT_MESSAGE: Final = (
    "云端 worker 回了空结果字节（拒绝把 0 字节当成功落盘）。"
)
MISSING_JOB_ID_MESSAGE: Final = (
    "云端 worker 的提交回执缺 job_id（或不是非空字符串）。"
)
UNKNOWN_JOB_STATUS_TEMPLATE: Final = (
    "云端 worker 回了未识别的 job 状态 {status!r}（契约取值："
    "queued/running/succeeded/failed/cancelled/expired）。"
)
HTTP_FAILED_TEMPLATE: Final = "云端 worker {action}失败：HTTP {status}{code_suffix}。"
JOB_NOT_FOUND_MESSAGE: Final = (
    "云端 worker 找不到本次 job（JOB_NOT_FOUND）：worker 的 job 表只在内存，"
    "进程重启即丢。请重新提交合成。"
)
JOB_EXPIRED_MESSAGE: Final = (
    "云端 worker 的 job 结果已过期（JOB_EXPIRED）：结果按 TTL 清理。请重新提交合成。"
)
JOB_FAILED_TEMPLATE: Final = "云端 worker 的 TTS job 失败：{detail}"
JOB_FAILED_NO_DETAIL_MESSAGE: Final = (
    "云端 worker 的 TTS job 失败（worker 没给 error）。"
)
JOB_CANCELLED_MESSAGE: Final = "云端 worker 的 TTS job 已被取消（cancelled）。"
JOB_STATUS_EXPIRED_MESSAGE: Final = (
    "云端 worker 的 TTS job 已过期（expired，结果按 TTL 清理）。"
)
POLL_TIMEOUT_TEMPLATE: Final = (
    "云端 worker 的 TTS job 轮询超时（{seconds:g}s）：job 可能仍在 worker 上跑，"
    "但本适配器不再等。结果按 TTL 保留；重新合成会新建一个 job。"
)

# ── 超时（秒）──────────────────────────────────────────────────────────

# 提交只是"落盘 + 入队"，worker 立刻回 202；但隧道/反代可能慢，给 60s。
CLOUD_WORKER_SUBMIT_TIMEOUT_SECONDS: Final = 60.0
# 状态轮询是轻量 JSON；单发 30s（单发超时不等于整次上限，整次上限见下）。
CLOUD_WORKER_STATUS_TIMEOUT_SECONDS: Final = 30.0
# 结果下载是音频字节（几 MB 量级），给 300s。
CLOUD_WORKER_RESULT_TIMEOUT_SECONDS: Final = 300.0
# 整次合成的等待上限：与本地轨的 10 分钟同一把尺（慢不等于挂）。
CLOUD_WORKER_POLL_TIMEOUT_SECONDS: Final = 600.0
CLOUD_WORKER_POLL_INTERVAL_SECONDS: Final = 1.0


def _normalize_base_url(value: str) -> str:
    """末尾斜杠剪掉（`http://host:7870/` 拼端点会出 `//v1/jobs`）。

    **不用裸 `.strip()`**：本仓机械闸禁 `src/` 里的无参 strip；空串判定用 `trim_text`。
    """
    return value.rstrip("/")


def _worker_code(payload: Mapping[str, Any]) -> str | None:
    """worker 错误体的 `code`（已知键，字符串）；没有 ⇒ `None`。"""
    value = payload.get("code")
    if isinstance(value, str) and value:
        return value
    return None


def _worker_message(payload: Mapping[str, Any]) -> str:
    """worker 错误体的人类消息（**只认** `message`／`error` 两个已知键）。"""
    for key in ("message", "error"):
        value = payload.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _json_mapping_or_empty(response: httpx.Response) -> Mapping[str, Any]:
    """非 2xx 的体只用来**白名单取键**；不是 JSON/对象 ⇒ 空映射（绝不回显原始响应）。"""
    try:
        payload = response.json()
    except ValueError:
        return {}
    return payload if isinstance(payload, Mapping) else {}


def _retryable_for_status(status_code: int, payload: Mapping[str, Any]) -> bool:
    """可重试性：**worker 自述优先**（体里 `retryable` 是布尔就采信），否则按状态。

    429／408／5xx ⇒ true；其余 4xx（含 404/410/409 非就绪）⇒ false。
    `JOB_NOT_READY` 的 retryable 由 worker 给（未完成 true、failed/cancelled false）。
    """
    body_value = payload.get("retryable")
    if isinstance(body_value, bool):
        return body_value
    return status_code in (408, 429) or 500 <= status_code <= 599


def _is_transient_poll_error(error: TtsUpstreamError) -> bool:
    """轮询期间**值得在期限内再试**的失败：连接失败／429／5xx（GET 幂等）。

    读超时（`retryable=False`）不在此列——与云轨同一条：上游可能已接活，
    盲目重试是"看起来稳、其实把双发藏起来"。
    """
    if error.retryable is not True:
        return False
    status = error.upstream_status
    if status is None:
        return True  # 传输层连接失败
    return status in (408, 429) or 500 <= status <= 599


def build_cloud_worker_tts_params(request: TtsRequest) -> dict[str, Any]:
    """一次合成的 `params`（JSON 对象文本；**文本本体走 `file`**，不在这里重复）。

    - 缺省云音色 `Friendly_Person` 按"没指定"办（见模块头）；
    - 三格"有才带"照 `buildTTSBody` 的口径：`emotion` 真值才带，`vol`／`pitch`
      非 `None` 才带（`None`＝路由没给）；
    - `subtitle_enable`／`bitrate`／`text_normalization_mode` **不发**：前者的
      worker 没有字幕通道，后两者是平台独有字段（G-02 契约不认）。
    """
    params: dict[str, Any] = {
        "model": request.model,
        "speed": request.speed,
        "language_boost": request.language_boost,
    }
    if request.voice_id and request.voice_id != DEFAULT_VOICE_ID:
        params["voice_id"] = request.voice_id
    if request.emotion:
        params["emotion"] = request.emotion
    if request.vol is not None:
        params["vol"] = request.vol
    if request.pitch is not None:
        params["pitch"] = request.pitch
    if request.pronunciation_dict is not None:
        params["pronunciation_dict"] = dict(request.pronunciation_dict)
    if request.voice_modify is not None:
        params["voice_modify"] = dict(request.voice_modify)
    return params


class CloudWorkerTtsSynthesizer:
    """G-02 云端 worker：`POST /v1/jobs` → 轮询 → 下载结果字节。

    只实现 `TtsSynthesizer` 协议的 `synthesize`；三条音色能力**响亮不支持**
    （worker 契约没有那些端点，见模块头）。
    """

    name: Final = TRACK_CLOUD_WORKER
    async_capable: Final = True

    def __init__(
        self,
        *,
        base_url: str | None = None,
        token: str | None = None,
        http: httpx.AsyncClient | None = None,
        submit_timeout_seconds: float = CLOUD_WORKER_SUBMIT_TIMEOUT_SECONDS,
        status_timeout_seconds: float = CLOUD_WORKER_STATUS_TIMEOUT_SECONDS,
        result_timeout_seconds: float = CLOUD_WORKER_RESULT_TIMEOUT_SECONDS,
        poll_timeout_seconds: float = CLOUD_WORKER_POLL_TIMEOUT_SECONDS,
        poll_interval_seconds: float = CLOUD_WORKER_POLL_INTERVAL_SECONDS,
    ) -> None:
        for label, value in (
            ("submit_timeout_seconds", submit_timeout_seconds),
            ("status_timeout_seconds", status_timeout_seconds),
            ("result_timeout_seconds", result_timeout_seconds),
            ("poll_timeout_seconds", poll_timeout_seconds),
            ("poll_interval_seconds", poll_interval_seconds),
        ):
            if value <= 0:
                raise ValueError(f"{label} 必须为正：{value!r}")
        self._explicit_base_url = base_url
        self._explicit_token = token
        self._http = http
        self._owns_http = http is None
        self._submit_timeout_seconds = submit_timeout_seconds
        self._status_timeout_seconds = status_timeout_seconds
        self._result_timeout_seconds = result_timeout_seconds
        self._poll_timeout_seconds = poll_timeout_seconds
        self._poll_interval_seconds = poll_interval_seconds

    # ── 配置与客户端 ────────────────────────────────────────────────────

    def _base_url(self) -> str:
        """参数 → env `CLOUD_WORKER_URL`；**没有缺省**（worker 是远端，猜一个地址最坏）。

        空串/纯空白按"没配"处理（几乎总是"配了但没填"）；末尾斜杠剪掉；
        只接受 http/https 绝对地址（拼端点前就拦住，别让 httpx 在出网时才炸）。
        """
        origin = "参数 base_url"
        value = self._explicit_base_url
        if value is None:
            origin = f"环境变量 {ENV_CLOUD_WORKER_URL}"
            value = os.environ.get(ENV_CLOUD_WORKER_URL)
        if value is None:
            raise TtsNotConfiguredError(BASE_URL_MISSING_MESSAGE)
        if not trim_text(value):
            logger.warning("%s 是空串/纯空白，按「没配」处理", origin)
            raise TtsNotConfiguredError(BASE_URL_MISSING_MESSAGE)
        normalized = _normalize_base_url(value)
        # 空白/换行不许进 URL：`urlsplit` 会**静默**剥掉 tab/换行（WHATWG 口径），
        # 那正是"配错了却看起来能用"的形状——在这里拦住。
        if any(char.isspace() for char in normalized):
            raise TtsNotConfiguredError(
                BASE_URL_INVALID_TEMPLATE.format(origin=origin)
            )
        try:
            parsed = urlsplit(normalized)
            hostname = parsed.hostname
            _ = parsed.port  # 非法端口在这里抛 ValueError（httpx 会在出网时才炸）
        except ValueError:
            raise TtsNotConfiguredError(
                BASE_URL_INVALID_TEMPLATE.format(origin=origin)
            ) from None
        if (
            parsed.scheme not in CLOUD_WORKER_URL_SCHEMES
            or not hostname
            or parsed.query
            or parsed.fragment
        ):
            raise TtsNotConfiguredError(
                BASE_URL_INVALID_TEMPLATE.format(origin=origin)
            )
        return normalized

    def _token(self) -> str:
        """参数 → env `CLOUD_WORKER_TOKEN`；缺 ⇒ `TtsNotConfiguredError`（句子能照着做）。"""
        origin = "参数 token"
        value = self._explicit_token
        if value is None:
            origin = f"环境变量 {ENV_CLOUD_WORKER_TOKEN}"
            value = os.environ.get(ENV_CLOUD_WORKER_TOKEN)
        if value is None:
            raise TtsNotConfiguredError(TOKEN_MISSING_MESSAGE)
        if not trim_text(value):
            logger.warning("%s 是空串/纯空白，按「没配」处理", origin)
            raise TtsNotConfiguredError(TOKEN_MISSING_MESSAGE)
        if not value.isascii() or any(
            char in value for char in _TOKEN_FORBIDDEN_CHARS
        ):
            raise TtsNotConfiguredError(TOKEN_INVALID_MESSAGE)
        return value

    def _client(self) -> httpx.AsyncClient:
        """自建客户端（惰性）：`trust_env=False` ＋ 代理判定（同云轨那一份）。

        Why 不 `trust_env=True`：httpx 在 Windows 上取代理会翻注册表且**不豁免回环**
        （见 `engines/proxy_policy`）；worker 可能经 Tailscale/WireGuard 私网进来，
        也可能在**同机** 127.0.0.1:7870——两条路都不该被一台系统代理悄悄截走。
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
        """关掉**本仓自建**的客户端；注入进来的不碰（同族三口）。"""
        if not self._owns_http or self._http is None:
            return
        await self._http.aclose()

    async def ensure_ready(self) -> None:
        """两件配置**先查**（fail fast）：缺 ⇒ `TtsNotConfiguredError`。

        Why 不探网络：提交口要同步等这一跳（回 `task_id` 之前），探一次就多一跳；
        "worker 不在"会在真合成时**响亮失败**（照实记录，不假装探过）。
        """
        self._base_url()
        self._token()

    # ── 协议：合成 ──────────────────────────────────────────────────────

    async def synthesize(self, request: TtsRequest) -> TtsResult:
        """提交 → 轮询（有上限）→ 下载 → 落盘 → `TtsResult`（不产字幕）。"""
        await self.ensure_ready()
        if not trim_text(request.text):
            raise TtsBadRequestError(EMPTY_TEXT_MESSAGE)
        if not trim_text(request.output_path):
            raise TtsBadRequestError(EMPTY_OUTPUT_MESSAGE)

        job_id = await self._submit(request)
        deadline = time.monotonic() + self._poll_timeout_seconds
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                logger.error(
                    "云端 worker TTS 轮询超时（stage=%s, 未等到终态）",
                    STAGE_CLOUD_REQUEST,
                )
                raise TtsUpstreamError(
                    POLL_TIMEOUT_TEMPLATE.format(seconds=self._poll_timeout_seconds),
                    status_code=504,
                    retryable=False,
                    stage=STAGE_CLOUD_REQUEST,
                )
            try:
                payload = await self._job_status(job_id)
            except TtsUpstreamError as error:
                if not _is_transient_poll_error(error):
                    raise
                logger.warning(
                    "云端 worker 状态查询暂时失败，期限内重试（stage=%s, status=%s）",
                    error.stage,
                    error.upstream_status,
                )
                await asyncio.sleep(min(self._poll_interval_seconds, remaining))
                continue

            status = payload.get("status")
            if status == JOB_STATUS_SUCCEEDED:
                try:
                    result = await self._download_result(job_id, request)
                except TtsUpstreamError as error:
                    if not _is_transient_poll_error(error):
                        raise
                    logger.warning(
                        "云端 worker 结果下载暂时失败，期限内重试（stage=%s, status=%s）",
                        error.stage,
                        error.upstream_status,
                    )
                    result = None
                if result is not None:
                    return result
                # `409 JOB_NOT_READY (retryable)` 或可重试的下载失败 ⇒ 回到轮询顶。
            elif status == JOB_STATUS_FAILED:
                raise self._job_failed_error(payload)
            elif status == JOB_STATUS_CANCELLED:
                logger.error("云端 worker TTS job 被取消（stage=%s）", STAGE_CLOUD_RESPONSE)
                raise TtsUpstreamError(
                    JOB_CANCELLED_MESSAGE,
                    status_code=502,
                    upstream_status=200,
                    retryable=False,
                    stage=STAGE_CLOUD_RESPONSE,
                    upstream_message=JOB_CANCELLED_MESSAGE,
                )
            elif status == JOB_STATUS_EXPIRED:
                logger.error("云端 worker TTS job 已过期（stage=%s）", STAGE_CLOUD_RESPONSE)
                raise TtsUpstreamError(
                    JOB_STATUS_EXPIRED_MESSAGE,
                    status_code=502,
                    upstream_status=200,
                    retryable=False,
                    stage=STAGE_CLOUD_RESPONSE,
                    upstream_message=JOB_STATUS_EXPIRED_MESSAGE,
                )
            elif status not in ACTIVE_JOB_STATUSES:
                # 外部输入（worker 回体）形状不对：丢进 parse 档，不猜语义。
                raise TtsUpstreamError(
                    UNKNOWN_JOB_STATUS_TEMPLATE.format(status=status),
                    status_code=502,
                    upstream_status=200,
                    retryable=False,
                    stage=STAGE_PARSE,
                )

            remaining = deadline - time.monotonic()
            if remaining > 0:
                await asyncio.sleep(min(self._poll_interval_seconds, remaining))

    async def _submit(self, request: TtsRequest) -> str:
        """`POST /v1/jobs`（multipart）→ `job_id`。"""
        params = build_cloud_worker_tts_params(request)
        response = await self._request(
            "POST",
            CLOUD_WORKER_JOBS_PATH,
            json_body=None,
            files={
                "file": (
                    CLOUD_WORKER_TTS_INPUT_FILENAME,
                    request.text.encode("utf-8"),
                    CLOUD_WORKER_TTS_INPUT_MIME,
                )
            },
            data={
                "kind": CLOUD_WORKER_TTS_KIND,
                "params": json.dumps(params, ensure_ascii=False),
            },
            timeout=self._submit_timeout_seconds,
            action="提交 TTS job",
        )
        payload = self._json_object(response, "提交回执")
        job_id = payload.get("job_id")
        if not isinstance(job_id, str) or not trim_text(job_id):
            raise TtsUpstreamError(
                MISSING_JOB_ID_MESSAGE,
                status_code=502,
                upstream_status=response.status_code,
                stage=STAGE_PARSE,
            )
        logger.info(
            "云端 worker TTS job 已提交（stage=%s）", STAGE_CLOUD_REQUEST
        )
        return job_id

    async def _job_status(self, job_id: str) -> dict[str, Any]:
        """`GET /v1/jobs/{job_id}` → 状态回体（404/410 在这里翻成明确句）。"""
        response = await self._request(
            "GET",
            self._job_path(job_id),
            json_body=None,
            timeout=self._status_timeout_seconds,
            action="查询 TTS job 状态",
            allow_statuses=frozenset({404, 410}),
        )
        if not response.is_success:
            raise self._job_gone_error(response.status_code)
        return self._json_object(response, "job 状态回执")

    async def _download_result(
        self, job_id: str, request: TtsRequest
    ) -> TtsResult | None:
        """`GET /v1/jobs/{job_id}/result` → 落盘；`409 (retryable)` ⇒ `None`（继续轮询）。"""
        response = await self._request(
            "GET",
            f"{self._job_path(job_id)}{CLOUD_WORKER_RESULT_SUFFIX}",
            json_body=None,
            timeout=self._result_timeout_seconds,
            action="下载 TTS 结果",
            allow_statuses=frozenset({409, 404, 410}),
        )
        if response.status_code in (404, 410):
            raise self._job_gone_error(response.status_code)
        if response.status_code == 409:
            payload = _json_mapping_or_empty(response)
            if payload.get("retryable") is True:
                # 状态口说 succeeded、结果口还没就绪：契约允许的竞态 ⇒ 继续等。
                logger.warning(
                    "云端 worker 结果尚未就绪（409 JOB_NOT_READY, stage=%s）",
                    STAGE_CLOUD_RESPONSE,
                )
                return None
            raise self._http_failure(response, action="下载 TTS 结果")
        if not response.content:
            raise TtsUpstreamError(
                EMPTY_RESULT_MESSAGE,
                status_code=502,
                upstream_status=response.status_code,
                retryable=False,
                stage=STAGE_PARSE,
            )
        await write_bytes(Path(request.output_path), response.content)
        duration = await probe_duration(request.output_path)
        return TtsResult(
            audio_path=request.output_path,
            duration=float(duration) if duration > 0 else 0.0,
            subtitle_path=None,
        )

    # ── 协议：三格"不支持"（响亮）──────────────────────────────────────

    async def list_voices(self) -> tuple[Mapping[str, Any], ...]:
        """worker 契约没有音色库端点 ⇒ 响亮不支持（**不返回空表**）。"""
        raise TtsTrackUnsupportedError(VOICES_UNSUPPORTED_MESSAGE)

    async def clone_voice(self, request: VoiceCloneRequest) -> VoiceCloneResult:
        """worker 契约没有克隆音频端点 ⇒ 响亮不支持（**不假装成功**）。"""
        del request
        raise TtsTrackUnsupportedError(CLONE_UNSUPPORTED_MESSAGE)

    async def design_voice(self, request: VoiceDesignRequest) -> VoiceDesignResult:
        """worker 契约没有音色设计端点 ⇒ 响亮不支持（**不假装成功**）。"""
        del request
        raise TtsTrackUnsupportedError(DESIGN_UNSUPPORTED_MESSAGE)

    # ── 底层 ────────────────────────────────────────────────────────────

    def _job_path(self, job_id: str) -> str:
        """job_id 来自 worker 回体（外部输入）⇒ 拼路径前转义，别让它改路径形状。"""
        return f"{CLOUD_WORKER_JOBS_PATH}/{quote(job_id, safe='')}"

    def _headers(self) -> dict[str, str]:
        """只带 Bearer（worker 的 `/v1/*` 只认这一种）；**不打印 token**。"""
        return {"Authorization": f"Bearer {self._token()}"}

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: Mapping[str, Any] | None,
        timeout: float,
        action: str,
        files: Mapping[str, tuple[str, bytes, str]] | None = None,
        data: Mapping[str, str] | None = None,
        allow_statuses: frozenset[int] = frozenset(),
    ) -> httpx.Response:
        """一发请求；传输层失败与非 2xx 都折成 `TtsUpstreamError`。

        `allow_statuses` 里的状态原样交回调用方（结果口的 409 要按 `retryable`
        分流）；其余非 2xx 在这里统一翻。
        """
        url = f"{self._base_url()}{path}"
        try:
            response = await self._client().request(
                method,
                url,
                # multipart 与 json 二选一（httpx 同时给会拼出怪体）。
                json=None if files is not None else json_body,
                files=files,
                data=data,
                headers=self._headers(),
                timeout=timeout,
            )
        except httpx.HTTPError as error:
            # 连接失败＝请求确定没到上游 ⇒ 可重试；读超时＝上游可能已接活 ⇒ 不盲目重试。
            retryable = isinstance(error, (httpx.ConnectError, httpx.ConnectTimeout))
            if isinstance(error, httpx.ReadTimeout):
                message = "云端 worker 读超时。"
            elif retryable:
                message = "云端 worker 连接失败。"
            else:
                message = "云端 worker 出网失败。"
            # 日志只留阶段/类型：异常原始文本可能带代理地址等外部信息。
            logger.error(
                "云端 worker 出网失败：%s %s（%s, stage=%s）",
                method,
                path,
                type(error).__name__,
                STAGE_CLOUD_REQUEST,
            )
            raise TtsUpstreamError(
                message,
                status_code=503,
                retryable=retryable,
                stage=STAGE_CLOUD_REQUEST,
            ) from error
        if response.status_code in allow_statuses:
            return response
        if not response.is_success:
            raise self._http_failure(response, action=action)
        return response

    def _http_failure(self, response: httpx.Response, *, action: str) -> TtsUpstreamError:
        """非 2xx ⇒ `TtsUpstreamError`（真实状态 ＋ worker 的 code/message 白名单）。"""
        payload = _json_mapping_or_empty(response)
        code = _worker_code(payload)
        human = sanitize_upstream_message(_worker_message(payload))
        logger.error(
            "云端 worker %s 回 %s（code=%s, stage=%s）",
            action,
            response.status_code,
            code,
            STAGE_CLOUD_RESPONSE,
        )
        return TtsUpstreamError(
            HTTP_FAILED_TEMPLATE.format(
                action=action,
                status=response.status_code,
                code_suffix=f"（{code}）" if code else "",
            ),
            status_code=502,
            upstream_status=response.status_code,
            upstream_code=code,
            retryable=_retryable_for_status(response.status_code, payload),
            stage=STAGE_CLOUD_RESPONSE,
            upstream_message=human or None,
        )

    def _job_gone_error(self, status_code: int) -> TtsUpstreamError:
        """状态口/结果口的 404／410：两句**能照着做**的话（都要求重新提交）。"""
        if status_code == 410:
            return TtsUpstreamError(
                JOB_EXPIRED_MESSAGE,
                status_code=502,
                upstream_status=410,
                upstream_code=ERROR_JOB_EXPIRED,
                retryable=False,
                stage=STAGE_CLOUD_RESPONSE,
                upstream_message=JOB_EXPIRED_MESSAGE,
            )
        return TtsUpstreamError(
            JOB_NOT_FOUND_MESSAGE,
            status_code=502,
            upstream_status=404,
            upstream_code=ERROR_JOB_NOT_FOUND,
            retryable=False,
            stage=STAGE_CLOUD_RESPONSE,
            upstream_message=JOB_NOT_FOUND_MESSAGE,
        )

    def _job_failed_error(self, payload: Mapping[str, Any]) -> TtsUpstreamError:
        """job `failed`：异常**必须带 worker 的 error**（脱敏后），不吞成"未知失败"。"""
        detail = sanitize_upstream_message(_worker_message(payload))
        logger.error("云端 worker TTS job 失败（stage=%s）", STAGE_CLOUD_RESPONSE)
        return TtsUpstreamError(
            JOB_FAILED_TEMPLATE.format(detail=detail)
            if detail
            else JOB_FAILED_NO_DETAIL_MESSAGE,
            status_code=502,
            upstream_status=200,
            retryable=False,
            stage=STAGE_CLOUD_RESPONSE,
            upstream_message=detail or None,
        )

    def _json_object(self, response: httpx.Response, what: str) -> dict[str, Any]:
        """2xx 回体必须是 JSON 对象；不是 ⇒ `stage=parse`（绝不回显 body 原始响应）。"""
        try:
            payload = response.json()
        except ValueError as error:
            raise TtsUpstreamError(
                f"云端 worker {what}不是 JSON。",
                status_code=502,
                upstream_status=response.status_code,
                stage=STAGE_PARSE,
            ) from error
        if not isinstance(payload, Mapping):
            raise TtsUpstreamError(
                f"云端 worker {what}不是对象。",
                status_code=502,
                upstream_status=response.status_code,
                stage=STAGE_PARSE,
            )
        return dict(payload)


__all__: list[str] = [
    "CloudWorkerTtsSynthesizer",
    "ENV_CLOUD_WORKER_TOKEN",
    "ENV_CLOUD_WORKER_URL",
    "build_cloud_worker_tts_params",
]
