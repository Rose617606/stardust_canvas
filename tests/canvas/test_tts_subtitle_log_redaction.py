r"""P-103：字幕预签名 URL 的查询串不得进日志。

## 缺口（E622 路由级真网观察）

平台 T2A 的 `data.subtitle_file` 可能是 OSS/CDN 预签名 URL（查询串带
`OSSAccessKeyId` / `Signature`）。httpx 每次请求后按 **INFO** 打一行
`HTTP Request: GET <完整 URL> "HTTP/1.1" 200 OK`——真机上那行进了服务端日志，
等于把预签名凭据写进保存期远长于一次请求的文件里（`route-level/server-log-slice.txt`）。

## 本格钉什么

直接打 `PlatformTtsSynthesizer.synthesize`（canvas 层，不经路由）：

1. T2A 回 `subtitle_file = https://<cdn>/sub.json?OSSAccessKeyId=…&Signature=…`；
2. 字幕下载 200，字节落盘（**正控**：证明那一跳真的发生了，否则"日志干净"不算证据）；
3. 用 `caplog` 在 INFO 档捕获日志，断言两个参数值**都不出现**。

修复前应红：httpx INFO 行把完整查询串写进 `caplog.text`。
修复后应绿：查询串被整段剥掉（或等价的日志脱敏）——请求本身不变。

## 不证明

- 不证明日志文件落盘路径/轮转（那是 logging 配置，不在本适配器）；
- 不证明非字幕 URL 的查询串是否也被脱敏（实现可按 logger 统一处理，本格只钉安全后果）；
- 不证明真实 OSS 签名算法——值都是假常量，判据是"值不出现在日志"。

## 隔离

全部 `httpx.MockTransport`，零真网；产物只落 pytest `tmp_path`。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Callable, Final

import httpx
import pytest

from canvas.tts_cloud_platform import (
    PLATFORM_T2A_PATH,
    PLATFORM_TTS_SUCCESS_STATUS,
    PlatformTtsSynthesizer,
)
from canvas.tts_synthesizer import TtsRequest

# ── 常量（不许魔法串）──────────────────────────────────────────────────

PLATFORM_HOST: Final = "platform.tts-log-redaction.invalid"
CDN_HOST: Final = "cdn.tts-log-redaction.invalid"
API_KEY: Final = "sk-tts-log-redaction-fake-key"

ACCESS_KEY_PARAM: Final = "OSSAccessKeyId"
ACCESS_KEY_VALUE: Final = "LTAI5tFakeAccessKeyForRedactionTest"
SIGNATURE_PARAM: Final = "Signature"
SIGNATURE_VALUE: Final = "c2lnbmF0dXJlLWZha2UtdmFsdWUtZm9yLXJlZGFjdGlvbg"
EXPIRES_PARAM: Final = "Expires"
EXPIRES_VALUE: Final = "1893456000"

SUBTITLE_PATH: Final = "/subtitle/presigned.json"
SUBTITLE_URL: Final = (
    f"https://{CDN_HOST}{SUBTITLE_PATH}"
    f"?{ACCESS_KEY_PARAM}={ACCESS_KEY_VALUE}"
    f"&{EXPIRES_PARAM}={EXPIRES_VALUE}"
    f"&{SIGNATURE_PARAM}={SIGNATURE_VALUE}"
)

AUDIO_BYTES: Final = b"PLATFORM-TTS-LOG-REDACTION-AUDIO"
AUDIO_HEX: Final = AUDIO_BYTES.hex()
AUDIO_LENGTH_MS: Final = 900
SUBTITLE_OBJECT: Final[dict[str, Any]] = {
    "segments": [{"text": "日志脱敏", "time_begin": 0, "time_end": 900}]
}
SUBTITLE_BYTES: Final = json.dumps(
    SUBTITLE_OBJECT, ensure_ascii=False, separators=(",", ":")
).encode("utf-8")

RouteKey = tuple[str, str, str]  # (method, host, path)
HttpHandler = httpx.Response | Callable[[httpx.Request], httpx.Response]


# ── 假上游：按 (method, host, path) 回体，并把每一跳记下 ─────────────


class _HttpLedger:
    def __init__(self, routes: dict[RouteKey, HttpHandler]) -> None:
        self._routes = dict(routes)
        self.calls: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        key = (request.method, request.url.host or "", request.url.path)
        handler = self._routes.get(key)
        if handler is None:
            return httpx.Response(
                404, json={"error": f"unexpected request {list(key)}"}
            )
        return handler(request) if callable(handler) else handler

    @property
    def entries(self) -> list[RouteKey]:
        return [
            (request.method, request.url.host or "", request.url.path)
            for request in self.calls
        ]


def _t2a_reply(request: httpx.Request) -> httpx.Response:
    del request
    return httpx.Response(
        200,
        json={
            "base_resp": {"status_code": 0, "status_msg": "success"},
            "data": {
                "audio": AUDIO_HEX,
                "status": PLATFORM_TTS_SUCCESS_STATUS,
                "subtitle_file": SUBTITLE_URL,
            },
            "extra_info": {"audio_length": AUDIO_LENGTH_MS},
        },
    )


def _subtitle_reply(request: httpx.Request) -> httpx.Response:
    del request
    return httpx.Response(
        200,
        content=SUBTITLE_BYTES,
        headers={"content-type": "application/json"},
    )


def _synthesizer(ledger: _HttpLedger) -> PlatformTtsSynthesizer:
    return PlatformTtsSynthesizer(
        base_url=f"https://{PLATFORM_HOST}",
        api_key=API_KEY,
        http=httpx.AsyncClient(transport=httpx.MockTransport(ledger)),
    )


def _request(tmp_path: Path) -> TtsRequest:
    return TtsRequest(
        text="日志脱敏接缝：这句话必须原样上线。",
        voice_id="voice-log-redaction",
        model="speech-2.8-hd",
        output_path=str(tmp_path / "out.mp3"),
        subtitle_path=str(tmp_path / "out_subtitle.json"),
    )


def _assert_secret_absent(text: str, *, where: str) -> None:
    """只报"出现"，不打印值本身（失败信息也不许二次泄漏）。"""
    assert ACCESS_KEY_VALUE not in text, (
        f"{where} 出现 OSSAccessKeyId 的值（预签名凭据进了日志）。"
    )
    assert SIGNATURE_VALUE not in text, (
        f"{where} 出现 Signature 的值（预签名凭据进了日志）。"
    )


# ── 1. 字幕下载成功（正控）＋ 日志里无查询串凭据 ────────────────────────


async def test_字幕预签名URL查询串不进日志(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """修复前：httpx INFO 行含 `OSSAccessKeyId=…&…&Signature=…` ⇒ 红。"""
    ledger = _HttpLedger(
        {
            ("POST", PLATFORM_HOST, PLATFORM_T2A_PATH): _t2a_reply,
            ("GET", CDN_HOST, SUBTITLE_PATH): _subtitle_reply,
        }
    )
    synthesizer = _synthesizer(ledger)
    request = _request(tmp_path)

    assert ledger.calls == []

    with caplog.at_level(logging.INFO):
        result = await synthesizer.synthesize(request)

    # ── 正控：字幕那一跳真的发生了、字节真的落盘（否则"日志干净"是空证）。──
    assert result.subtitle_path == request.subtitle_path
    landed = Path(request.subtitle_path)
    assert landed.read_bytes() == SUBTITLE_BYTES, (
        "字幕下载没有真的落盘——本格不能作为「日志已脱敏」的证据。"
    )
    assert ledger.entries == [
        ("POST", PLATFORM_HOST, PLATFORM_T2A_PATH),
        ("GET", CDN_HOST, SUBTITLE_PATH),
    ], f"上游请求序列不对：{ledger.entries!r}"

    # ── 判据：两个参数值都不许出现在任何一条日志里。──
    _assert_secret_absent(caplog.text, where="捕获到的日志")
    for record in caplog.records:
        _assert_secret_absent(record.getMessage(), where=f"日志 {record.name}")
