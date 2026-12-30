r"""接缝测试：协议相对下载 URL 两格——直指拒绝、302 按 RFC 跟随。

## 契约口径

同一个字符串 `//cloud.example/x` 在两个位置上的契约不同：

1. **直指**（下载 URL 本身就是协议相对）：拒绝——折成 `TtsUpstreamError`
   （消息含「下载」、不带 URL/凭据），且不发请求。`_origin()` 只拒空 host，
   `httpx.URL("//cloud.example/x")` 解析出 `scheme=''`、`host='cloud.example'`，
   于是返回 `("", "cloud.example", None)`——**非 None**，预检放行。
   随后 `httpx.AsyncClient.get` 在 `cookies.extract_cookies` 里用 `urllib.request`
   解析 `str(URL("//cloud.example/x")) == "/x"`，抛裸
   `ValueError: unknown url type: '/x'`（非 `httpx.HTTPError`/`UnicodeError`），
   直接穿出 `synthesize`。**测试据此断言必须折成 `TtsUpstreamError`。**
2. **302 `Location`**：按 RFC 3986 network-path reference 处理——本层
   `httpx.URL(current_url).join(location)` 继承当前 scheme，得到
   `https://cloud.example/x`，**跟随**；因为是跨 origin，按 P-97/P-97b 该请求
   **不带** `authorization`/`token`（`_headers_for` 按 origin 剥离）。

## 不证明

- 不证明真实 DNS／代理／TLS 层行为（全部走 `httpx.MockTransport`，零真网）；
- 不证明直指格的修复应选的具体状态码／`stage`／`retryable`（缺省 502 即可，
  测试不替产品收窄）；
- 不证明普通路径相对 `Location`（如 `/downloads/b.mp3`）的处理——它不在本用例的断言范围；
- 不证明 302 外站请求的失败路径（外站 5xx 等），本格只钉「跟随 + 无凭据」。

## 隔离

零真网：全部走 `httpx.MockTransport`；产物只落 pytest `tmp_path`；不建音色、不碰云端。
302 格成功路径会调一次本地 ffprobe（失败回 0，不影响断言）。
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
API_KEY = "k-protocol-relative-seam-test"

# RFC 3986 network-path reference：scheme 缺失、host 存在。
# `httpx.URL(...)` 解析为 scheme='' / host='cloud.example'，不报错。
PROTOCOL_RELATIVE_URL = "//cloud.example/x"
PROTOCOL_RELATIVE_PATH = "/x"
BAD_HOST = "cloud.example"
BAD_RAW_HOST = b"cloud.example"

DOWNLOAD_PATH = "/downloads/audio.mp3"
SAME_HOST_AUDIO_URL = f"{BASE_URL}{DOWNLOAD_PATH}"
REDIRECT_STATUS = 302
FAKE_AUDIO_BYTES = b"MP3-BYTES"

# 已知承载凭据的头名（小写）。值里含 API key 的自定义头也由下面那只手抓。
CREDENTIAL_HEADER_NAMES = frozenset(
    {"authorization", "token", "x-api-key", "api-key", "cookie"}
)

MockHandler = Callable[[httpx.Request], httpx.Response]

# (scheme, raw host, path, 可能承载凭据的头名)
SeenRequest = tuple[str, bytes, str, tuple[str, ...]]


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


def _credential_header_names(headers: httpx.Headers, api_key: str) -> tuple[str, ...]:
    """请求里**可能承载凭据**的头名（小写、去重、排序）；绝不返回值本身。

    Why 同时按值查一遍：修复若把凭据改名（如自定义头）而不是删掉，按名字枚举会漏。
    """
    names = {
        name.lower()
        for name, value in headers.multi_items()
        if name.lower() in CREDENTIAL_HEADER_NAMES or api_key in value
    }
    return tuple(sorted(names))


def _assert_folded_upstream_error(
    exc_info: pytest.ExceptionInfo[TtsUpstreamError], *, scenario: str
) -> None:
    """直指格的协议相对目标必须折成既有上游错误：消息可读、不带凭据／URL。

    Why 不锁 stage/status/retryable：本边界只要求「别把裸 ValueError 抛给路由层」；
    具体分档由修复方按既有错误表决定，测试不替产品收窄契约。
    """
    error = exc_info.value
    assert isinstance(error, TtsUpstreamError), (
        f"{scenario}：协议相对下载 URL 没有被折成 TtsUpstreamError，实际抛出 "
        f"{type(error).__module__}.{type(error).__name__}"
        f"（isinstance(httpx.HTTPError)={isinstance(error, httpx.HTTPError)}）。"
        "`_download` 只捕 httpx.HTTPError 与 UnicodeError，而 httpx 对 "
        "`//cloud.example/x` 抛的是 urllib 的裸 ValueError。"
    )
    message = str(error)
    assert message.strip(), f"{scenario}：TtsUpstreamError 消息为空，排障无从下手。"
    assert "下载" in message, (
        f"{scenario}：消息没有点明失败环节（未含「下载」）：{message!r}。"
        "调用方要能一眼看出是拿 CDN 产物那一跳失败。"
    )
    rendered = f"{message}\n{error!r}"
    assert PROTOCOL_RELATIVE_URL not in rendered, (
        f"{scenario}：异常消息/repr 带出了完整下载 URL（只报出现，不打印值）。"
    )
    assert BAD_HOST not in rendered, (
        f"{scenario}：异常消息/repr 带出了下载目标主机（只报出现，不打印值）。"
    )
    assert API_KEY not in rendered, (
        f"{scenario}：异常消息/repr 出现测试凭据（只报出现，不打印值）。"
    )


def _assert_no_bad_target_request(seen_hosts: list[bytes], *, scenario: str) -> None:
    assert BAD_RAW_HOST not in seen_hosts, (
        f"{scenario}：协议相对目标被真的发起了请求（只报 raw host 出现，不打印 URL）。"
    )


def _assert_no_credential_in_logs(caplog: pytest.LogCaptureFixture) -> None:
    assert API_KEY not in caplog.text, "捕获到的日志出现测试凭据（只报出现，不打印值）。"
    for record in caplog.records:
        assert API_KEY not in record.getMessage(), (
            f"日志 {record.name} 出现测试凭据（只报出现，不打印值）。"
        )


async def test_协议相对audio_url折成上游错误(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """直指格：下载 URL 是协议相对 URL ⇒ 拒绝且不出网。"""
    seen_hosts: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_hosts.append(request.url.raw_host or b"")
        return httpx.Response(599)

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(TtsUpstreamError) as exc_info:
            await _download(handler, PROTOCOL_RELATIVE_URL, tmp_path)

    _assert_folded_upstream_error(exc_info, scenario="下载 URL 是协议相对 URL")
    _assert_no_bad_target_request(seen_hosts, scenario="下载 URL 是协议相对 URL")
    assert seen_hosts == [], (
        "协议相对目标在发请求前就该被拦下（只报 raw host）："
        f"{seen_hosts!r}"
    )
    _assert_no_credential_in_logs(caplog)


async def test_302_location协议相对按rfc跟随且不带凭据(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """302 格：`Location` 协议相对 ⇒ 继承当前 scheme 跟随，且跨 origin 不带凭据。"""
    seen: list[SeenRequest] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            (
                request.url.scheme,
                request.url.raw_host or b"",
                request.url.path,
                _credential_header_names(request.headers, API_KEY),
            )
        )
        if request.url.path == DOWNLOAD_PATH:
            return httpx.Response(
                REDIRECT_STATUS, headers={"location": PROTOCOL_RELATIVE_URL}
            )
        return httpx.Response(200, content=FAKE_AUDIO_BYTES)

    with caplog.at_level(logging.DEBUG):
        await _download(handler, SAME_HOST_AUDIO_URL, tmp_path)

    output_path = tmp_path / "out.mp3"
    assert output_path.read_bytes() == FAKE_AUDIO_BYTES, (
        "外站下载的字节没有落到输出文件——跟随没有真正完成。"
    )

    external = [entry for entry in seen if entry[1] == BAD_RAW_HOST]
    assert len(external) == 1, (
        "期望恰好一次外站下载请求（只报 raw host/头名）："
        f"{[(host, names) for _, host, _, names in seen]!r}"
    )
    scheme, _, path, credential_names = external[0]
    assert scheme == httpx.URL(BASE_URL).scheme, (
        f"协议相对 Location 应继承当前 scheme（{httpx.URL(BASE_URL).scheme!r}），"
        f"实际 {scheme!r}。"
    )
    assert path == PROTOCOL_RELATIVE_PATH, (
        f"外站请求路径不对：{path!r}（期望 {PROTOCOL_RELATIVE_PATH!r}）。"
    )
    assert credential_names == (), (
        f"外站下载请求带了凭据头（只报头名）：{credential_names!r}。"
        "按 P-97/P-97b，跨 origin 必须剥离 authorization/token。"
    )

    # 正控：同 origin 的下载请求必须带凭据——否则「外站不带」可能只是「一律没带」。
    same_origin_download = [
        entry
        for entry in seen
        if entry[1] == BASE_URL_RAW_HOST and entry[2] == DOWNLOAD_PATH
    ]
    assert len(same_origin_download) == 1, (
        f"期望恰好一次同 origin 下载请求，实际 {same_origin_download!r}。"
    )
    assert same_origin_download[0][3] != (), (
        "同 origin 下载请求没带凭据——正控失败：需确认 _headers_for 仍给同 origin 发凭据。"
    )
    _assert_no_credential_in_logs(caplog)
