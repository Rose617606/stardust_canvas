r"""P-110 接缝：3xx `Location: javascript:` 不得让 `httpx.InvalidURL` 裸穿。

## 缺口（P-97/P-98/P-99 的同族第四条）

`CloudHttpAdapterBase._download`（`src/canvas/cloud_http_common.py`）是**手动跟随**重定向：
每跳 `follow_redirects=False`。但 httpx 即使不跟随，也会在
`AsyncClient._send_handling_redirects` 里调 `_build_redirect_request`（为
`response.next_request` 做准备）；`_redirect_url` 对「有 scheme、无 authority」的
`Location`（`javascript:alert(1)`）走 `copy_with(host=...)`，在绝对 URL 路径校验时抛
`httpx.InvalidURL`。`InvalidURL` 直接继承 `Exception`，**不属于** `httpx.HTTPError`，
也不是 `UnicodeError` ⇒ 修复前它从 `_download` **裸穿**到路由层，错误面契约
（`{code, message}`、502）整个失效。

★ 既有 `tests/seam/test_cloud_download_redirect_variants.py` 用 `strict xfail` 钉了
同一契约（不改它）。本测试是配套的**非 xfail 红测**：修复后本格绿，strict xfail 届时
会 XPASS 变红，由 e1 收口。

## 本格钉什么

构造 `CloudHttpAdapterBase` 的直测子类 ＋ `httpx.MockTransport`：

1. `GET` 下载 URL → 302，`Location: javascript:alert(1)`；

期望：

- `TtsUpstreamError`（不是 `httpx.InvalidURL`），`status_code=502`；
- 消息非空、点明「下载」；消息/repr/日志都**不含** Location 原值、不含测试 API key；
- **零后续请求**（账本恰一跳：下载一发）；
- 失败路径不落半截输出文件。

修复前红点＝`pytest.raises(TtsUpstreamError)` 收到裸 `httpx.InvalidURL`
（`InvalidURL: Invalid non-printable ASCII character in URL, ...` 那一族）。

## 隔离

全部 `httpx.MockTransport`，零真网；产物只落 pytest `tmp_path`。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable, Final

import httpx
import pytest

from canvas.cloud_http_common import (
    CLOUD_TTS_DOWNLOAD_TIMEOUT_SECONDS,
    CloudHttpAdapterBase,
)
from canvas.tts_synthesizer import TtsUpstreamError

BASE_URL: Final = "https://gateway.example"
BASE_URL_RAW_HOST: Final = b"gateway.example"
API_KEY: Final = "k-p110-scheme-only-seam-test"

AUDIO_PATH: Final = "/downloads/audio.mp3"
AUDIO_URL: Final = f"{BASE_URL}{AUDIO_PATH}"
# 「有 scheme、无 authority」——httpx 在构造下一跳时抛 InvalidURL 的那一族。
SCHEME_ONLY_LOCATION: Final = "javascript:alert(1)"
NEVER_REQUESTED_PATH: Final = "/downloads/never.mp3"
REDIRECT_STATUS: Final = 302

MockHandler = Callable[[httpx.Request], httpx.Response]
SeenRequest = tuple[str, bytes, str]  # (method, raw host, path)


def _record(request: httpx.Request) -> SeenRequest:
    return (request.method, request.url.raw_host or b"", request.url.path)


class _DownloadAdapter(CloudHttpAdapterBase):
    def _base_url(self) -> str:
        return BASE_URL


def _adapter(handler: MockHandler) -> _DownloadAdapter:
    return _DownloadAdapter(
        base_url=BASE_URL,
        api_key=API_KEY,
        http=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


async def _download(handler: MockHandler, tmp_path: Path) -> None:
    await _adapter(handler)._download(
        AUDIO_URL,
        str(tmp_path / "out.mp3"),
        timeout=CLOUD_TTS_DOWNLOAD_TIMEOUT_SECONDS,
    )


async def test_3xx_location仅scheme_折成上游错误502_坏目标零出网(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """`Location: javascript:alert(1)` ⇒ 502 `TtsUpstreamError`、零后续请求、不落半截。

    修复前：`httpx.InvalidURL` 从 `synthesize` 裸穿（`pytest.raises` 当场红）。
    """
    seen: list[SeenRequest] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(_record(request))
        path = request.url.path
        if path == AUDIO_PATH:
            return httpx.Response(
                REDIRECT_STATUS, headers={"location": SCHEME_ONLY_LOCATION}
            )
        return httpx.Response(599)  # 非预期路径：计数/路径断言会先失败

    assert seen == [], f"场景开始前已经观察到请求（期望 0 次）：{seen!r}"

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(TtsUpstreamError) as exc_info:
            await _download(handler, tmp_path)

    error = exc_info.value
    assert error.status_code == 502, (
        f"坏 Location 应折成 502 上游错误，实际 status_code={error.status_code}。"
    )
    message = str(error)
    assert message.strip(), "TtsUpstreamError 消息为空，排障无从下手。"
    assert "下载" in message, (
        f"消息没有点明失败环节（未含「下载」）：{message!r}。"
        "调用方要能一眼看出是拿 CDN 产物那一跳失败。"
    )
    rendered = f"{message}\n{error!r}\n{caplog.text}"
    assert SCHEME_ONLY_LOCATION not in rendered, (
        "异常消息/repr/日志带出了坏 Location 原始文本（只报出现，不打印值）。"
    )
    assert "javascript" not in rendered.lower(), (
        "异常消息/repr/日志带出了坏 scheme 字样（只报出现，不打印值）。"
    )
    assert API_KEY not in rendered, "异常消息/repr/日志出现测试凭据（只报出现，不打印值）。"

    # 零后续请求：坏目标不得出网；账本恰一跳（下载 1）。
    assert len(seen) == 1, (
        f"请求次数不对（期望 下载1）：{seen!r}"
    )
    assert [entry[1] for entry in seen] == [BASE_URL_RAW_HOST], (
        f"坏 Location 的目标被真的发起了请求（只报 raw host）：{seen!r}"
    )
    assert [entry[2] for entry in seen] == [AUDIO_PATH], (
        f"请求路径序列不对（坏目标不得被请求）：{seen!r}"
    )
    assert NEVER_REQUESTED_PATH not in [entry[2] for entry in seen]

    output_path = tmp_path / "out.mp3"
    assert not output_path.exists(), (
        "失败路径落下了半截内容——下载未成功时不得写输出文件。"
    )
