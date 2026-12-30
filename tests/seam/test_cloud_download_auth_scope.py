r"""P-36a 接缝红测：云下载把平台凭据发给**回体给的第三方 CDN 主机**（2026-10-19）。

## 这条证什么

`CloudHttpAdapterBase._download`（`src/canvas/cloud_http_common.py`）拉取上游回体里的
`audio_url`／`subtitle_url` 时，直接调用 `self._headers()`。`_headers()` 是给
**配置的 base host** 准备的平台凭据（`Authorization: Bearer`；公共底座缺省头还含
`token`）。下载 URL 的主机由上游回体决定，可以与 base host
不同（CDN 常态）——凭据跟着 URL 走，等于把凭据交给任意第三方主机。

本文件钉死两条边界：

- **跨主机**（下载 URL 的 host ≠ 配置 base 的 host）⇒ 下载请求**不带**任何凭据头；
- **同 base 主机** ⇒ 凭据头**可以**带（正控，防止修复过度收成“下载一律不带”）。

## 判据

`_download` 按目标 origin 决定是否带凭据（`_headers_for`）。MockTransport 捕获到
跨主机下载请求带 `authorization`／`token` ⇒ 跨主机断言红；同主机的正控必须带。

## 不证明

- 不证明真实 CDN 的行为（下载 URL 是否带签名、是否本来就不需要凭据）；
- 不证明重定向（httpx 缺省不跟随重定向，本测也不构造）、DNS／代理层；
- 不证明上传（`/v1/files/upload`）等其它出网点——它们的目标主机是配置的 base。

## 隔离

零真网：全部走 `httpx.MockTransport`；产物只落 pytest `tmp_path`；不建音色、不碰云端。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx

from canvas.cloud_http_common import (
    CLOUD_TTS_DOWNLOAD_TIMEOUT_SECONDS,
    CloudHttpAdapterBase,
)
from canvas.tts_cloud_platform import PlatformTtsSynthesizer
from canvas.tts_synthesizer import TtsRequest

BASE_URL = "https://gateway.example"
PLATFORM_BASE_URL = "https://platform.example"
FOREIGN_HOST = "cdn.foreign.example"
FOREIGN_AUDIO_URL = f"https://{FOREIGN_HOST}/audio/a.mp3"
SAME_HOST_DOWNLOAD_PATH = "/downloads/audio.mp3"
SAME_HOST_AUDIO_URL = f"{BASE_URL}{SAME_HOST_DOWNLOAD_PATH}"
FOREIGN_SUBTITLE_URL = f"https://{FOREIGN_HOST}/sub.json"

API_KEY = "k-auth-scope-test"
FAKE_AUDIO_BYTES = b"MP3-BYTES"
FAKE_SUBTITLE_BYTES = b'{"segments":[]}'
PLATFORM_AUDIO_HEX = "494433"  # "ID3"；平台回体是 hex，合成不经过下载。

# 已知承载凭据的头名（小写）。值里含 API key 的自定义头也由下面那只手抓。
CREDENTIAL_HEADER_NAMES = frozenset(
    {"authorization", "token", "x-api-key", "api-key", "cookie"}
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


def _tts_request(tmp_path: Path, *, subtitle: bool = False) -> TtsRequest:
    return TtsRequest(
        text="你好世界",
        voice_id="Friendly_Person",
        model="speech-2.8-hd",
        output_path=str(tmp_path / "out.mp3"),
        subtitle_path=str(tmp_path / "out_subtitle.json") if subtitle else None,
    )


class _DownloadAdapter(CloudHttpAdapterBase):
    """直测公共底座：`_download` 是这条边界唯一的被测件。"""

    def _base_url(self) -> str:
        return BASE_URL


def _adapter(handler: Any) -> _DownloadAdapter:
    return _DownloadAdapter(
        base_url=BASE_URL,
        api_key=API_KEY,
        http=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


async def _download(handler: Any, url: str, tmp_path: Path) -> None:
    await _adapter(handler)._download(
        url,
        str(tmp_path / "out.mp3"),
        timeout=CLOUD_TTS_DOWNLOAD_TIMEOUT_SECONDS,
    )


async def test_跨主机云下载不携带平台凭据(tmp_path: Path) -> None:
    """上游回体把下载 URL 指到 foreign host：下载请求不许带凭据头。"""
    foreign_download_headers: list[tuple[str, ...]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == FOREIGN_HOST:
            foreign_download_headers.append(
                _credential_header_names(request.headers, API_KEY)
            )
            return httpx.Response(200, content=FAKE_AUDIO_BYTES)
        return httpx.Response(599)

    await _download(handler, FOREIGN_AUDIO_URL, tmp_path)

    assert len(foreign_download_headers) == 1, (
        "没有观察到一次跨主机下载（期望 1 次，实际 "
        f"{len(foreign_download_headers)} 次）——场景没走通，不能当本边界证据"
    )
    leaked = foreign_download_headers[0]
    assert leaked == (), (
        f"云下载把平台凭据发给了第三方 CDN 主机 {FOREIGN_HOST}：请求头里出现 "
        f"{list(leaked)}（只列头名，未打印值）。下载 URL 来自上游回体，主机不由"
        "我方配置决定；凭据只应发往配置的 base host。"
    )


async def test_同base主机云下载允许携带凭据_正控(tmp_path: Path) -> None:
    """正控：同 base 主机的下载仍可带凭据——防修复过度收成“下载一律不带”。

    Why 这条要留：边界是“别发给第三方”，不是“下载不需要凭据”。同主机若被一并剥掉，
    说明修复越界了本需求，应在评审时显式改契约而不是由一条红测悄悄收窄。
    """
    same_host_header_names: list[tuple[str, ...]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == SAME_HOST_DOWNLOAD_PATH:
            same_host_header_names.append(
                tuple(sorted({name.lower() for name in request.headers}))
            )
            return httpx.Response(200, content=FAKE_AUDIO_BYTES)
        return httpx.Response(599)

    await _download(handler, SAME_HOST_AUDIO_URL, tmp_path)

    assert len(same_host_header_names) == 1, (
        "没有观察到同 base 主机的下载（期望 1 次，实际 "
        f"{len(same_host_header_names)} 次）"
    )
    names = same_host_header_names[0]
    assert "authorization" in names and "token" in names, (
        f"同 base 主机的下载没有携带基线凭据头：观察到 {list(names)}（只列头名）。"
        "这是正控：同主机允许带凭据，修复只该收跨主机那一侧。"
    )


async def test_平台字幕跨主机下载不携带Bearer(tmp_path: Path) -> None:
    """平台适配器同样继承 `_download`：foreign host 的字幕 URL 不许带 Bearer。"""
    foreign_download_headers: list[tuple[str, ...]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == FOREIGN_HOST:
            foreign_download_headers.append(
                _credential_header_names(request.headers, API_KEY)
            )
            return httpx.Response(200, content=FAKE_SUBTITLE_BYTES)
        return httpx.Response(
            200,
            json={
                "base_resp": {"status_code": 0, "status_msg": "success"},
                "data": {
                    "status": 2,
                    "audio": PLATFORM_AUDIO_HEX,
                    "subtitle_file": FOREIGN_SUBTITLE_URL,
                },
                "extra_info": {"audio_length": 1000},
            },
        )

    synthesizer = PlatformTtsSynthesizer(
        base_url=PLATFORM_BASE_URL,
        api_key=API_KEY,
        http=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    await synthesizer.synthesize(_tts_request(tmp_path, subtitle=True))

    assert len(foreign_download_headers) == 1, (
        "没有观察到一次平台字幕的跨主机下载（期望 1 次，实际 "
        f"{len(foreign_download_headers)} 次）"
    )
    leaked = foreign_download_headers[0]
    assert leaked == (), (
        f"平台适配器把 Bearer 发给了第三方 CDN 主机 {FOREIGN_HOST}：请求头里出现 "
        f"{list(leaked)}（只列头名，未打印值）。字幕 URL 同样来自上游回体。"
    )
