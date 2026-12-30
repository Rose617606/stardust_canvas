r"""接缝测试：坏 IDNA 主机让云端 TTS 下载抛出 `InvalidCodepoint`，须折成上游错误。

## 这条证什么

`CloudHttpAdapterBase._download`（`src/canvas/cloud_http_common.py`）在算「下载目标 origin」
时读 `httpx.URL(...).host`。httpx 的 `host` 属性会做 IDNA 解码：`xn--a` 这类坏
punycode 标签抛 `idna.core.InvalidCodepoint`——它是 `UnicodeError`，
**不是** `httpx.HTTPError`——`_download` 的 `except` 必须显式接住 `UnicodeError`，
否则异常会直接穿出 `synthesize`。

本文件钉死两条入口，都要求折成既有的 `TtsUpstreamError`，且消息清晰、不带凭据：

1. 下载 URL 直接指向坏 IDNA 主机；
2. 下载 URL 回 302，`Location` 指向坏 IDNA 主机
   （重定向由本层手动跟随：每跳 `follow_redirects=False`、按该跳目标重算头）。

## 漏接时的形态

两条都抛原始 `idna.core.InvalidCodepoint`；`pytest.raises(TtsUpstreamError)` 抓不到
（修复前第一条会从 `synthesize` 裸穿，现在直测 `_download` 同样裸穿）。

## 不证明

- 不证明真实 DNS／代理／TLS 层行为（全部走 `httpx.MockTransport`，零真网）；
- 不证明 base URL 本身坏掉的配置面（`ensure_ready` 的配置校验另算）；
- 不证明重试语义（`retryable`）与修复应选的具体 HTTP 状态码（缺省 502 即可）。

## 隔离

零真网：全部走 `httpx.MockTransport`；产物只落 pytest `tmp_path`；不建音色、不碰云端。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable

import httpx
import pytest

from canvas.cloud_http_common import (
    CLOUD_TTS_DOWNLOAD_TIMEOUT_SECONDS,
    CloudHttpAdapterBase,
)
from canvas.tts_synthesizer import TtsUpstreamError

BASE_URL = "https://gateway.example"
BASE_URL_RAW_HOST = b"gateway.example"
API_KEY = "k-bad-idna-seam-test"

# httpx 解析不报错、读 `.host` 才炸的坏 punycode 标签（`idna.core.InvalidCodepoint`）。
BAD_IDNA_URL = "https://xn--a/a.mp3"
BAD_IDNA_RAW_HOST = b"xn--a"

DOWNLOAD_PATH = "/downloads/audio.mp3"
SAME_HOST_AUDIO_URL = f"{BASE_URL}{DOWNLOAD_PATH}"
REDIRECT_STATUS = 302
FAKE_AUDIO_BYTES = b"MP3-BYTES"

MockHandler = Callable[[httpx.Request], httpx.Response]


class _DownloadAdapter(CloudHttpAdapterBase):
    def _base_url(self) -> str:
        return BASE_URL


def _adapter(handler: MockHandler) -> _DownloadAdapter:
    return _DownloadAdapter(
        base_url=BASE_URL,
        api_key=API_KEY,
        http=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


async def _download(handler: MockHandler, url: str, tmp_path: Path) -> None:
    await _adapter(handler)._download(
        url,
        str(tmp_path / "out.mp3"),
        timeout=CLOUD_TTS_DOWNLOAD_TIMEOUT_SECONDS,
    )


def _assert_no_credential(text: str, *, where: str) -> None:
    """只报「出现了」、不打印值本身（凭据不进日志/异常，同 P-97 口径）。"""
    assert API_KEY not in text, f"{where} 出现测试凭据（只报出现，不打印值）。"


def _assert_folded_upstream_error(
    exc_info: pytest.ExceptionInfo[TtsUpstreamError], *, scenario: str
) -> None:
    """坏 IDNA 主机必须折成既有上游错误：消息可读、不带凭据。

    Why 不锁 stage/status/retryable：本边界只要求「别把 UnicodeError 直接抛给
    路由层」；具体分档由修复方按既有错误表决定，测试不替产品收窄契约。
    """
    error = exc_info.value
    assert isinstance(error, TtsUpstreamError), (
        f"{scenario}：坏 IDNA 主机没有被折成 TtsUpstreamError，实际抛出 "
        f"{type(error).__module__}.{type(error).__name__}"
        f"（isinstance(httpx.HTTPError)={isinstance(error, httpx.HTTPError)}）。"
        "`_download` 的 except 只捕 httpx.HTTPError，而 idna.core.InvalidCodepoint "
        "是 UnicodeError。"
    )
    message = str(error)
    assert message.strip(), f"{scenario}：TtsUpstreamError 消息为空，排障无从下手。"
    assert "下载" in message, (
        f"{scenario}：消息没有点明失败环节（未含「下载」）：{message!r}。"
        "调用方要能一眼看出是拿 CDN 产物那一跳失败。"
    )
    _assert_no_credential(message, where=f"{scenario} 的异常消息")
    _assert_no_credential(repr(error), where=f"{scenario} 的异常 repr")


def _assert_no_bad_host_request(seen_hosts: list[bytes], *, scenario: str) -> None:
    assert BAD_IDNA_RAW_HOST not in seen_hosts, (
        f"{scenario}：坏 IDNA 主机被真的发起了请求（只报 raw host 出现，不打印 URL）。"
    )


def _assert_no_credential_in_logs(caplog: pytest.LogCaptureFixture) -> None:
    _assert_no_credential(caplog.text, where="捕获到的日志")
    for record in caplog.records:
        _assert_no_credential(record.getMessage(), where=f"日志 {record.name}")


async def test_audio_url指向坏idna主机折成上游错误(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """上游回体把下载 URL 指到坏 IDNA 主机：`_download` 必须折成上游错误。"""
    seen_hosts: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_hosts.append(request.url.raw_host or b"")
        return httpx.Response(599)

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(TtsUpstreamError) as exc_info:
            await _download(handler, BAD_IDNA_URL, tmp_path)

    _assert_folded_upstream_error(exc_info, scenario="下载 URL 指向坏 IDNA 主机")
    _assert_no_bad_host_request(seen_hosts, scenario="下载 URL 指向坏 IDNA 主机")
    assert seen_hosts == [], (
        "坏 IDNA 主机在发请求前就该被拦下（只报 raw host）："
        f"{seen_hosts!r}"
    )
    _assert_no_credential_in_logs(caplog)


async def test_302_location指向坏idna主机折成上游错误(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """下载回 302 且 `Location` 是坏 IDNA 主机：手动跟随那一跳也必须折成上游错误。"""
    seen_hosts: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_hosts.append(request.url.raw_host or b"")
        if request.url.path == DOWNLOAD_PATH:
            return httpx.Response(
                REDIRECT_STATUS, headers={"location": BAD_IDNA_URL}
            )
        return httpx.Response(404)

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(TtsUpstreamError) as exc_info:
            await _download(handler, SAME_HOST_AUDIO_URL, tmp_path)

    _assert_folded_upstream_error(exc_info, scenario="302 Location 指向坏 IDNA 主机")
    _assert_no_bad_host_request(seen_hosts, scenario="302 Location 指向坏 IDNA 主机")
    assert seen_hosts == [BASE_URL_RAW_HOST], (
        "场景没走通：期望「下载 1 次」打到配置的 base host，"
        f"实际 raw host 序列 {seen_hosts!r}"
    )
    _assert_no_credential_in_logs(caplog)
