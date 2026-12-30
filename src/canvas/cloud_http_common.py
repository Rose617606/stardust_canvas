r"""云端语音适配器的公共底座：凭据、出网、下载、JSON 判读与克隆样本闸。

## 为什么单开一格

平台 TTS（`canvas/tts_cloud_platform.py`）与云端 worker（`canvas/tts_cloud_worker.py`）
的**域内形状**不同（上传是一跳、回体是 hex），但"怎么带 Bearer、怎么把传输层失败折成
`TtsUpstreamError`、怎么下载上游回体给的产物、下载 URL 的凭据作用域"是同一件事——
两处各写一份会在错误分档上漂。

## 覆盖的公共件

- 凭据两键：`MINIMAX_CLOUD_BASE_URL` / `MINIMAX_API_KEY`（平台 TTS 与平台 ASR 同一族）；
- 六档超时（生成／音色库／克隆／音色设计／下载／字幕，毫秒口径换算成秒）；
- 下载重定向：手动跟随、上限 5 跳、只认五个 3xx；
- 凭据作用域：下载 URL 来自上游回体，凭据只发往与 base URL **同 origin** 的目标；
- `CloudHttpAdapterBase`：惰性客户端（走 `engines/proxy_policy`）、出网错误分档、JSON 判读；
- 克隆样本**三闸**（存在／20MB／mp3·m4a·wav）与写字节的线程落盘；
- httpx INFO 行查询串脱敏（预签名 URL 的 `OSSAccessKeyId`／`Signature` 不进日志）。
"""

from __future__ import annotations

import asyncio
import logging
import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Final

import httpx

from canvas.value_semantics import trim_text
from canvas.tts_synthesizer import (
    STAGE_CLOUD_REQUEST,
    STAGE_CLOUD_RESPONSE,
    STAGE_PARSE,
    TRACK_CLOUD,
    TtsBadRequestError,
    TtsNotConfiguredError,
    TtsUpstreamError,
    sanitize_upstream_message,
)

logger = logging.getLogger(__name__)


# ── httpx INFO 行里的查询串脱敏 ─────────────────────────────────────────
# httpx 每次请求后按 INFO 打 `HTTP Request: GET <URL> "HTTP/1.1" 200 OK`；CDN／OSS
# 预签名 URL（如字幕）的查询串带 `OSSAccessKeyId`／`Signature` 等凭据。
# Why 挂在 "httpx" logger 上：那行是 httpx 自己打的，本层没有别的拦截点；
# 过滤器只改**日志里的文本**（`request.url` 不动，实际下载地址与参数原样保留）。
_HTTPX_LOGGER_NAME: Final = "httpx"
_HTTPX_REQUEST_LOG_PREFIX: Final = "HTTP Request:"
_QUERY_DELIMITER: Final = "?"


class _HttpxQueryRedactionFilter(logging.Filter):
    """把 httpx 请求日志里 URL 的查询串整段去掉（只脱敏日志，不改请求）。"""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.name != _HTTPX_LOGGER_NAME:
            return True
        if not isinstance(record.msg, str) or not record.msg.startswith(
            _HTTPX_REQUEST_LOG_PREFIX
        ):
            return True
        if not isinstance(record.args, tuple) or len(record.args) < 2:
            return True
        target = record.args[1]
        if not isinstance(target, httpx.URL) or not target.query:
            return True
        # URL 里第一个 `?` 之后就是查询串；签名参数都在那里。
        redacted = str(target).split(_QUERY_DELIMITER, 1)[0]
        record.args = (record.args[0], redacted, *record.args[2:])
        return True


def _install_httpx_query_redaction() -> None:
    """幂等安装（重复 import／多适配器实例都只装一次）。"""
    httpx_logger = logging.getLogger(_HTTPX_LOGGER_NAME)
    if any(
        isinstance(existing, _HttpxQueryRedactionFilter)
        for existing in httpx_logger.filters
    ):
        return
    httpx_logger.addFilter(_HttpxQueryRedactionFilter())


_install_httpx_query_redaction()


# ── 凭据（env；平台 TTS 与平台 ASR 同一族两键）─────────────────────────

ENV_TTS_CLOUD_BASE_URL: Final = "MINIMAX_CLOUD_BASE_URL"
ENV_TTS_CLOUD_API_KEY: Final = "MINIMAX_API_KEY"


# ── 期望值（体积／超时）────────────────────────────────────────────────

CLOUD_TTS_VOICE_CLONE_MAX_BYTES: Final = 20 * 1024 * 1024  # 克隆样本上限 20MB

# 克隆样本的扩展名 → MIME（只收这三档）。
CLOUD_TTS_VOICE_CLONE_EXT_TO_MIME: Final[dict[str, str]] = {
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".wav": "audio/wav",
}
CLOUD_TTS_VOICE_CLONE_EXT_LIST: Final = "mp3/m4a/wav"

# 各跳超时（毫秒 → 秒）。
CLOUD_TTS_TIMEOUT_SECONDS: Final = 600.0  # 6e5 ms
CLOUD_TTS_VOICES_TIMEOUT_SECONDS: Final = 10.0  # 1e4 ms
CLOUD_TTS_VOICE_CLONE_TIMEOUT_SECONDS: Final = 1_800.0  # 18e5 ms
CLOUD_TTS_VOICE_DESIGN_TIMEOUT_SECONDS: Final = 60.0  # 6e4 ms
CLOUD_TTS_DOWNLOAD_TIMEOUT_SECONDS: Final = 600.0
CLOUD_TTS_SUBTITLE_TIMEOUT_SECONDS: Final = 15.0  # 15e3 ms

# 下载跳转：最多跟随几次（防环）；只把下面五个状态码当跳转（300/304 不是）。
CLOUD_TTS_DOWNLOAD_MAX_REDIRECTS: Final = 5
CLOUD_TTS_REDIRECT_STATUS_CODES: Final[frozenset[int]] = frozenset(
    {301, 302, 303, 307, 308}
)

# 凭据作用域按 **origin** 判：scheme＋host＋port（缺省端口归一，
# `https://a` 与 `https://a:443` 同 origin；`http` 与 `https` 不同）。
CLOUD_TTS_DEFAULT_PORTS: Final[dict[str, int]] = {"http": 80, "https": 443}

# 可下载的 scheme 白名单：协议相对 `//host/x` 的 scheme 是空串，
# 不是可直接出网的绝对地址；只有这两档才允许。
CLOUD_TTS_ALLOWED_SCHEMES: Final[frozenset[str]] = frozenset({"http", "https"})

# 域内校验三句（运行期字符串）。
CLONE_NOT_FOUND_TEMPLATE: Final = "克隆音色音频不存在：{path}"
CLONE_TOO_LARGE_TEMPLATE: Final = (
    "voice clone audio exceeds 20MB (got {megabytes}MB): {path}"
)
CLONE_BAD_EXT_TEMPLATE: Final = (
    "voice clone audio must be mp3/m4a/wav, got {extension}: {path}"
)
NO_EXTENSION_PLACEHOLDER: Final = "(no ext)"


def _normalize_base_url(value: str) -> str:
    """末尾斜杠剪掉（`http://host/` 拼端点会出 `//api`）。**不用裸 `.strip()`**。"""
    return value.rstrip("/")


def _js_to_fixed(value: float, digits: int) -> str:
    r"""JS `Number.toFixed(digits)` 的**文本**形式（本文件只用 `(1)` 那一格）。

    ECMA-262：平局取**较大的 n**（正数即四舍五入向上）；Python 的 `f"{x:.{d}f}"`
    是银行家舍入。`src/server/routers/voice_isolation.py` 的 `_js_to_fixed` 是同一条
    实现，那一份在 server 层且是私有件——canvas 层不反向 import，两处各留一份。
    """
    quantized = Decimal(value).quantize(
        Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP
    )
    return f"{quantized:.{digits}f}"


@dataclass(frozen=True)
class VoiceCloneAudio:
    """音色克隆样本的三格（data URI 与多部件上传共用同一份域内校验）。"""

    path: str
    filename: str
    content: bytes
    mime: str


async def read_voice_clone_audio(audio_path: str) -> VoiceCloneAudio:
    """克隆样本读盘**三闸**（云轨共用）：存在／体积上限／扩展名白名单。

    返回原始字节而不是 data URI：两条线形状（`data:<mime>;base64,…` 与
    `multipart/form-data`）的域内校验（存在／20MB／扩展名白名单）只许一处。
    """
    path = Path(audio_path)
    try:
        raw_stat = await asyncio.to_thread(os.stat, audio_path)
    except OSError:
        raise TtsBadRequestError(CLONE_NOT_FOUND_TEMPLATE.format(path=audio_path)) from None
    if not stat.S_ISREG(raw_stat.st_mode):
        raise TtsBadRequestError(CLONE_NOT_FOUND_TEMPLATE.format(path=audio_path))
    if raw_stat.st_size > CLOUD_TTS_VOICE_CLONE_MAX_BYTES:
        raise TtsBadRequestError(
            CLONE_TOO_LARGE_TEMPLATE.format(
                megabytes=_js_to_fixed(raw_stat.st_size / 1024 / 1024, 1),
                path=audio_path,
            )
        )
    extension = path.suffix.lower()
    mime = CLOUD_TTS_VOICE_CLONE_EXT_TO_MIME.get(extension)
    if mime is None:
        raise TtsBadRequestError(
            CLONE_BAD_EXT_TEMPLATE.format(
                extension=extension or NO_EXTENSION_PLACEHOLDER, path=audio_path
            )
        )
    raw = await asyncio.to_thread(path.read_bytes)
    return VoiceCloneAudio(
        path=audio_path, filename=path.name, content=raw, mime=mime
    )


class CloudHttpAdapterBase:
    """云轨共用的 HTTP 底座：凭据、惰性客户端、出网／下载、JSON 判读。

    Why 单拆一层：不同云适配器的**域内形状**不同，但"怎么带 Bearer、怎么把
    传输层失败折成 `TtsUpstreamError`、怎么下载 CDN 产物"是同一件事——两处各写
    一份会在错误分档上漂。
    """

    name: Final = TRACK_CLOUD
    async_capable: Final = True

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        http: httpx.AsyncClient | None = None,
    ) -> None:
        self._explicit_base_url = base_url
        self._explicit_api_key = api_key
        self._http = http
        self._owns_http = http is None

    def _base_url(self) -> str:  # pragma: no cover —— 子类必须给
        raise NotImplementedError

    def _not_configured_message(self) -> str:
        """凭据缺失时那句"能照着做"的话；平台适配器覆写成"base 可选"。"""
        return (
            f"云端 TTS 未配置：请设置 {ENV_TTS_CLOUD_BASE_URL}（云端地址）"
            f"与 {ENV_TTS_CLOUD_API_KEY}（凭据）。"
        )

    def _api_key(self) -> str:
        for value, origin in (
            (self._explicit_api_key, "参数 api_key"),
            (os.environ.get(ENV_TTS_CLOUD_API_KEY), f"环境变量 {ENV_TTS_CLOUD_API_KEY}"),
        ):
            if value is None:
                continue
            if not trim_text(value):
                logger.warning("%s 是空串/纯空白，按「没配」处理", origin)
                continue
            return value
        raise TtsNotConfiguredError(self._not_configured_message())

    def _headers(self) -> dict[str, str]:
        """缺省请求头：`token` ＋ `Authorization: Bearer`。

        平台适配器覆写成**只带 Bearer**（平台没有 `token` 头）。
        """
        key = self._api_key()
        return {
            "Content-Type": "application/json",
            "token": key,
            "Authorization": f"Bearer {key}",
        }

    def _retryable_for_status(self, status_code: int) -> bool | None:
        """非 2xx 的可重试性；缺省 `None`（交路由按状态表判）。"""
        del status_code
        return None

    def _client(self) -> httpx.AsyncClient:
        """自建客户端：**第一次真发请求时**才建（同 `comfyui_client._client`）。

        出网口径走 `engines/proxy_policy`（env 代理 ＋ 回环豁免 ＋ 补回 SSL env）——
        云轨是**真出网**，本机在墙内时那两条 env 代理是必需的。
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
        """关掉**本仓自建**的客户端；注入进来的不碰。"""
        if not self._owns_http or self._http is None:
            return
        await self._http.aclose()

    async def ensure_ready(self) -> None:
        """凭据两件**先查**（fail fast）：缺 ⇒ `TtsNotConfiguredError`（提交口回 500 而不是空头 task_id）。"""
        self._base_url()
        self._api_key()

    # ── 出网底层（共用）─────────────────────────────────────────────────

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: Mapping[str, Any] | None,
        timeout: float,
        files: Any = None,
        data: Mapping[str, Any] | None = None,
    ) -> httpx.Response:
        """一发 JSON／multipart 请求；传输层与"回非 2xx"都折成 `TtsUpstreamError`。

        `files`/`data` 只给上传那一跳用（其余端点全是 JSON）。
        """
        url = f"{self._base_url()}{path}"
        headers = self._headers()
        try:
            response = await self._client().request(
                method,
                url,
                json=None if files is not None else json_body,
                files=files,
                data=data,
                headers=headers,
                timeout=timeout,
            )
        except httpx.HTTPError as error:
            # 连不上/超时：**响亮**（云轨没有"本地那一跳"可以退）。
            retryable = isinstance(error, (httpx.ConnectError, httpx.ConnectTimeout))
            if isinstance(error, httpx.ReadTimeout):
                message = "云端 TTS 读超时。"
            elif retryable:
                message = "云端 TTS 连接失败。"
            else:
                message = "云端 TTS 出网失败。"
            logger.error(
                "云端 TTS 出网失败：%s %s（%s, stage=%s）",
                method,
                path,
                type(error).__name__,
                STAGE_CLOUD_REQUEST,
            )
            raise TtsUpstreamError(
                message,
                status_code=502,
                retryable=retryable,
                stage=STAGE_CLOUD_REQUEST,
            ) from error
        if not response.is_success:
            body = _json_body_or_empty(response)
            code = _cloud_status_code(body)
            upstream_code = str(code) if code != 0 else None
            human = sanitize_upstream_message(_cloud_message(body))
            logger.error(
                "云端 TTS 回 %s（stage=%s, code=%s）",
                response.status_code,
                STAGE_CLOUD_RESPONSE,
                upstream_code,
            )
            raise TtsUpstreamError(
                # 异常自述只给状态；云端响应体文本绝不进来（日志也不记）。
                f"云端 TTS 失败：HTTP {response.status_code}",
                status_code=response.status_code,
                upstream_status=response.status_code,
                upstream_code=upstream_code,
                retryable=self._retryable_for_status(response.status_code),
                stage=STAGE_CLOUD_RESPONSE,
                upstream_message=human or None,
            )
        return response

    def _json_object(self, response: httpx.Response, what: str) -> dict[str, Any]:
        try:
            payload = response.json()
        except ValueError as error:
            raise TtsUpstreamError(
                f"{what}不是 JSON。",
                status_code=502,
                upstream_status=response.status_code,
                stage=STAGE_PARSE,
            ) from error
        if not isinstance(payload, Mapping):
            raise TtsUpstreamError(
                f"{what}不是对象。",
                status_code=502,
                upstream_status=response.status_code,
                stage=STAGE_PARSE,
            )
        return dict(payload)

    async def _download_or_url(
        self, url: Any, output_path: str | None, *, label: str
    ) -> str | None:
        """下载一跳：成 ⇒ 本地路径；败 ⇒ **退回 URL**（两处调用同款）。

        `url` 不是字符串（云没给）⇒ `None`（clone 的 `demo_audio` 就是"可能没有"那一格）。
        """
        if not isinstance(url, str) or not url:
            return None
        if not output_path:
            return url
        try:
            await self._download(url, output_path, timeout=CLOUD_TTS_DOWNLOAD_TIMEOUT_SECONDS)
        except TtsUpstreamError as error:
            # 日志只记结构化诊断，不记下载 URL/响应体文本（CDN URL 可能带签名凭据）。
            logger.warning(
                "%s：下载失败，退回 CDN URL（stage=%s, status=%s）",
                label,
                error.stage,
                error.upstream_status,
            )
            return url
        return output_path

    async def _download(self, url: str, output_path: str, *, timeout: float) -> None:
        """把 `url` 的字节写到 `output_path`。

        ★ 凭据作用域：下载 URL 来自云端回体，其 origin 由服务端／CDN 决定，可以与
        配置的 base URL 不同。**凭据只发往与 base URL 同 origin 的目标**（scheme＋host＋
        port，缺省端口归一）——跨 host、跨 scheme（https→http 降级）、跨 port 一律剥离，
        否则等于把云端凭据交给第三方或明文链路。重定向由本层手动跟随（每跳
        `follow_redirects=False`、按该跳目标 origin 重算头）：若交给客户端跟随，
        `Authorization` 只在跨源时被剥，而自定义头（`token`）会被原样带到跳转目标。

        传输层失败（连不上／超时）与"回非 2xx"都折成 `TtsUpstreamError`——
        调用方那一层要判的是"下载成没成"，不是 httpx 的异常族。
        """
        def _origin(target_url: str) -> tuple[str, str, int | None] | None:
            """scheme＋host＋port（缺省端口归一）；解析不出完整 origin ⇒ None。

            ★ `.host` 会做 IDNA 解码，坏 punycode（如服务端给的 `xn--a`）抛
            `idna.core.InvalidCodepoint`——它是 `UnicodeError` 子类，**不是**
            `httpx.InvalidURL`。与「URL 解析失败」同档：origin 不可信 ⇒ None。
            ★ 只有 `http`／`https` 且 netloc 非空才算 origin——协议相对
            （`//host/x`）解析出 `scheme=''`、host 非空，不是可直接出网的目标。
            """
            try:
                parsed = httpx.URL(target_url)
                scheme = parsed.scheme.lower()
                # netloc 为空（`/x`、`https:///x`）或 scheme 不在两档（协议相对
                # `//host/x`）⇒ None；下游据此在发请求前拒绝。
                if scheme not in CLOUD_TTS_ALLOWED_SCHEMES or not parsed.netloc:
                    return None
                host = parsed.host.lower()
            except (httpx.InvalidURL, UnicodeError):
                return None
            if not host:
                return None
            port = parsed.port
            if port is None:
                port = CLOUD_TTS_DEFAULT_PORTS.get(scheme)
            return (scheme, host, port)

        # 配置解析不了 ⇒ None（与任何目标都不等，宁可不带凭据，绝不放宽）。
        base_origin = _origin(self._base_url())

        def _headers_for(target_url: str) -> dict[str, str]:
            """仅当目标 origin 与 base origin 完全相同才给凭据。"""
            if base_origin is None or _origin(target_url) != base_origin:
                return {}
            return self._headers()

        try:
            current_url = url
            for _ in range(CLOUD_TTS_DOWNLOAD_MAX_REDIRECTS + 1):
                if _origin(current_url) is None:
                    # 坏 IDNA 主机/解析不了的地址在**发请求前**拦下——
                    # 坏 host 绝不出网，异常也不交 httpx 内部去炸。日志不记 URL
                    # （CDN URL 可能带签名凭据）。
                    logger.error(
                        "下载失败：地址无法解析（stage=%s）", STAGE_CLOUD_REQUEST
                    )
                    raise TtsUpstreamError(
                        "云端 TTS 下载地址无效（仅支持 http/https 绝对地址）。",
                        status_code=502,
                        stage=STAGE_CLOUD_REQUEST,
                    )
                response = await self._client().get(
                    current_url,
                    headers=_headers_for(current_url),
                    timeout=timeout,
                    follow_redirects=False,
                )
                if response.status_code not in CLOUD_TTS_REDIRECT_STATUS_CODES:
                    break
                location = response.headers.get("location")
                if not location:
                    break
                try:
                    current_url = str(httpx.URL(current_url).join(location))
                except (httpx.InvalidURL, UnicodeError):
                    # Location 坏掉（含坏 IDNA 主机）⇒ 按"非 2xx"走下面
                    # 那条响亮分支（原样报 3xx）。
                    break
            else:
                logger.error(
                    "下载重定向次数超限（上限 %s, stage=%s）",
                    CLOUD_TTS_DOWNLOAD_MAX_REDIRECTS,
                    STAGE_CLOUD_RESPONSE,
                )
                raise TtsUpstreamError(
                    "云端 TTS 下载重定向次数过多。",
                    status_code=502,
                    upstream_status=response.status_code,
                    stage=STAGE_CLOUD_RESPONSE,
                )
        except httpx.InvalidURL as error:
            # `Location: javascript:alert(1)` 这类"有 scheme、无 authority"
            # 的跳转目标，会让 httpx 在**构造下一跳**时抛 `InvalidURL`——即使
            # `follow_redirects=False`（它仍准备 `response.next_request`）。
            # `InvalidURL` 直接继承 `Exception`，**不属于** `httpx.HTTPError`，
            # 所以必须单独折成 `TtsUpstreamError`，否则会裸穿路由层。
            # 日志只记异常类型，不记 URL（CDN URL 可能带签名凭据）。
            logger.error(
                "下载失败：跳转地址无效（%s, stage=%s）",
                type(error).__name__,
                STAGE_CLOUD_REQUEST,
            )
            raise TtsUpstreamError(
                "云端 TTS 下载地址无效（仅支持 http/https 绝对地址）。",
                status_code=502,
                stage=STAGE_CLOUD_REQUEST,
            ) from error
        except UnicodeError as error:
            # 兜底：httpx 在**构造重定向下一跳**时也会读 `.host`——即使
            # `follow_redirects=False`，它仍会准备 `next_request`。坏 IDNA
            # Location 因此在 `.get()` 内部抛出，走不到本层的手动 join。
            # 日志只记异常类型，不记 URL（CDN URL 可能带签名凭据）。
            logger.error(
                "下载失败：主机名无法解析（%s, stage=%s）",
                type(error).__name__,
                STAGE_CLOUD_REQUEST,
            )
            raise TtsUpstreamError(
                "云端 TTS 下载地址无效（仅支持 http/https 绝对地址）。",
                status_code=502,
                stage=STAGE_CLOUD_REQUEST,
            ) from error
        except httpx.HTTPError as error:
            retryable = isinstance(error, (httpx.ConnectError, httpx.ConnectTimeout))
            if isinstance(error, httpx.ReadTimeout):
                message = "云端 TTS 下载读超时。"
            elif retryable:
                message = "云端 TTS 下载连接失败。"
            else:
                message = "云端 TTS 下载出网失败。"
            logger.error("下载失败（%s, stage=%s）", type(error).__name__, STAGE_CLOUD_REQUEST)
            raise TtsUpstreamError(
                message,
                status_code=502,
                retryable=retryable,
                stage=STAGE_CLOUD_REQUEST,
            ) from error
        if not response.is_success:
            logger.error(
                "下载失败：服务端回 %s（stage=%s）",
                response.status_code,
                STAGE_CLOUD_RESPONSE,
            )
            raise TtsUpstreamError(
                f"云端 TTS 下载失败（HTTP {response.status_code}）。",
                status_code=response.status_code,
                upstream_status=response.status_code,
                stage=STAGE_CLOUD_RESPONSE,
            )
        target = Path(output_path)
        await write_bytes(target, response.content)


async def write_bytes(target: Path, content: bytes) -> None:
    """写字节（**线程里**写：磁盘 I/O 不占事件循环；父目录也在线程里建）。"""

    def _write() -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)

    await asyncio.to_thread(_write)


_CLOUD_STATUS_CODE_KEYS: Final = (
    ("base", "code"),
    ("statusInfo", "code"),
    # `base_resp.status_code`：漏读 ⇒ 200＋2061 会被当成成功。
    ("base_resp", "status_code"),
)


def _cloud_status_code(body: Mapping[str, Any]) -> int:
    """`resp.base?.code ?? resp.statusInfo?.code ?? resp.base_resp?.status_code ?? 0`。"""
    for container_key, code_key in _CLOUD_STATUS_CODE_KEYS:
        container = body.get(container_key)
        if isinstance(container, Mapping):
            code = container.get(code_key)
            if isinstance(code, bool):
                continue
            if isinstance(code, (int, float)):
                return int(code)
    return 0


def _cloud_message(body: Mapping[str, Any]) -> str:
    """云端人类消息的**白名单键**：只认这三处，禁 `response.text`/任意 body。"""
    for container_key, message_key in (
        ("base", "message"),
        ("statusInfo", "message"),
        ("base_resp", "status_msg"),
    ):
        container = body.get(container_key)
        if isinstance(container, Mapping):
            message = container.get(message_key)
            if isinstance(message, str) and message:
                return message
    return ""


def _json_body_or_empty(response: httpx.Response) -> Mapping[str, Any]:
    """非 2xx 的体只用来**白名单取键**；不是对象/JSON ⇒ 空映射（绝不回显响应体文本）。"""
    try:
        payload = response.json()
    except ValueError:
        return {}
    return payload if isinstance(payload, Mapping) else {}


def _app_level_error(
    body: Mapping[str, Any],
    *,
    http_status: int,
    code: int,
    template: str,
    retryable: bool = False,
    fallback_message: str | None = None,
) -> TtsUpstreamError:
    """HTTP 2xx ＋ 应用级 code ≠ 0：云端**拒绝**（不是传输失败、不是服务器 5xx）。

    缺省 `retryable=False`：答复完整到达，原样重试只会再被拒。
    平台适配器按**官方错误码表**覆盖这两格：`retryable` 与 `fallback_message`
    （云端没给 `status_msg` 时用官方中文含义，别只回一个 `unknown`）。
    """
    human = sanitize_upstream_message(_cloud_message(body)) or sanitize_upstream_message(
        fallback_message
    )
    logger.error(
        "云端 TTS 应用级判错：code=%s（stage=%s）", code, STAGE_CLOUD_RESPONSE
    )
    return TtsUpstreamError(
        template.format(code=code, msg=human or "unknown"),
        upstream_status=http_status,
        upstream_code=str(code),
        retryable=retryable,
        stage=STAGE_CLOUD_RESPONSE,
        upstream_message=human or None,
    )


def _positive_finite(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")):
        return 0.0
    return number if number > 0 else 0.0


__all__: list[str] = [
    "CLOUD_TTS_DOWNLOAD_MAX_REDIRECTS",
    "CLOUD_TTS_DOWNLOAD_TIMEOUT_SECONDS",
    "CLOUD_TTS_REDIRECT_STATUS_CODES",
    "CLOUD_TTS_SUBTITLE_TIMEOUT_SECONDS",
    "CLOUD_TTS_TIMEOUT_SECONDS",
    "CLOUD_TTS_VOICE_CLONE_MAX_BYTES",
    "CLOUD_TTS_VOICE_CLONE_TIMEOUT_SECONDS",
    "CLOUD_TTS_VOICE_DESIGN_TIMEOUT_SECONDS",
    "CLOUD_TTS_VOICES_TIMEOUT_SECONDS",
    "CLONE_BAD_EXT_TEMPLATE",
    "CLONE_NOT_FOUND_TEMPLATE",
    "CloudHttpAdapterBase",
    "ENV_TTS_CLOUD_API_KEY",
    "ENV_TTS_CLOUD_BASE_URL",
    "VoiceCloneAudio",
    "read_voice_clone_audio",
    "write_bytes",
]
