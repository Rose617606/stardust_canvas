r"""平台 ASR 适配器（`src/canvas/asr_cloud_platform.py`）——零真网。

每条断言对着 MiniMax 官方 `.cn` 文档（2026-10-19 实读
`platform.minimax.cn/docs/api-reference/speech-to-text`）：

| 这一段 | 官方事实 |
|---|---|
| 端点 | `POST /v1/speech_to_text`，Bearer 鉴权 |
| 体 | multipart `model=asr-1.0` ＋ `file`；`response_format=verbose_json` |
| 语言 | **请求头** `language`（BCP-47；不传/空 = 混合语言识别） |
| 回体 | `{text, duration, n_speakers, segments:[{id,start,end,speaker,text}]}` |
| 错误 | HTTP 状态即真码；体 `{error:{message:"… (2013)"}}` |
| 文件闸 | ≤500s（400）／≤50MB（413） |

`httpx.MockTransport` 注入；ffmpeg 一律替身。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import httpx
import pytest

import canvas.asr_cloud_platform as platform_module
from canvas.asr_cloud_platform import (
    ENV_ASR_CLOUD_API_KEY,
    ENV_ASR_CLOUD_BASE_URL,
    PLATFORM_ASR_CHANNELS,
    PLATFORM_ASR_MODEL,
    PLATFORM_ASR_SAMPLE_FORMAT,
    PLATFORM_ASR_SAMPLE_RATE,
    PLATFORM_ASR_PATH,
    PLATFORM_ASR_RESPONSE_FORMAT,
    PlatformAsrTranscriber,
)
from canvas.asr_transcriber import (
    AsrInBandError,
    AsrJob,
    AsrNotConfiguredError,
    AsrUpstreamError,
)
from canvas.minimax_platform import DEFAULT_PLATFORM_BASE_URL

BASE_URL = "https://platform.example.test"
API_KEY = "sk-platform-test"
SECRET_IN_MESSAGE = "sk-secret-abc"


class _Recorder:
    """记录每一跳（方法/路径/头/体），按预设回体。"""

    def __init__(self, reply: Any) -> None:
        self.reply = reply
        self.calls: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        return self.reply(request) if callable(self.reply) else self.reply


def _client(handler: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _transcriber(handler: Any, **kwargs: Any) -> PlatformAsrTranscriber:
    return PlatformAsrTranscriber(
        base_url=BASE_URL,
        api_key=API_KEY,
        http=_client(handler),
        **kwargs,
    )


def _json_reply(payload: dict[str, Any], status_code: int = 200) -> httpx.Response:
    return httpx.Response(status_code, json=payload)


VERBOSE_REPLY = {
    "text": "你好世界。再见。",
    "duration": 3.5,
    "n_speakers": 2,
    "segments": [
        {"id": 0, "start": 0.0, "end": 1.5, "speaker": "S1", "text": "你好世界。"},
        {"id": 1, "start": 1.5, "end": 3.5, "speaker": "S2", "text": "再见。"},
        # 类型不对/缺时间戳的段要被丢掉（外部输入不许信任）。
        {"id": 2, "start": "0", "end": 2.0, "text": "字符串起点丢"},
        {"id": 3, "start": 2.0, "text": "缺 end 丢"},
    ],
    "trace_id": "trace-1",
}


# ── 常量与凭据 ─────────────────────────────────────────────────────────


def test_常量与缺省域名逐字() -> None:
    assert PLATFORM_ASR_PATH == "/v1/speech_to_text"
    assert PLATFORM_ASR_MODEL == "asr-1.0"
    assert PLATFORM_ASR_RESPONSE_FORMAT == "verbose_json"
    assert PLATFORM_ASR_CHANNELS == "1"
    assert PLATFORM_ASR_SAMPLE_RATE == "16000"
    assert PLATFORM_ASR_SAMPLE_FORMAT == "pcm_s16le"
    assert DEFAULT_PLATFORM_BASE_URL == "https://api.minimax.cn"


def test_缺省base是官方国内域名_env可覆盖(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(ENV_ASR_CLOUD_BASE_URL, raising=False)
    assert PlatformAsrTranscriber(api_key="k")._base_url() == DEFAULT_PLATFORM_BASE_URL
    monkeypatch.setenv(ENV_ASR_CLOUD_BASE_URL, "https://custom.example/")
    assert PlatformAsrTranscriber(api_key="k")._base_url() == "https://custom.example"
    # 空串/纯空白按"没配"处理（回落官方缺省）
    monkeypatch.setenv(ENV_ASR_CLOUD_BASE_URL, "   ")
    assert PlatformAsrTranscriber(api_key="k")._base_url() == DEFAULT_PLATFORM_BASE_URL


def test_缺key响亮失败(monkeypatch: pytest.MonkeyPatch) -> None:
    """平台有公开域名（base 可缺省），但**没有凭据就跑不起来** ⇒ 响亮、说清改哪个变量。"""
    monkeypatch.delenv(ENV_ASR_CLOUD_API_KEY, raising=False)

    with pytest.raises(AsrNotConfiguredError) as raised:
        PlatformAsrTranscriber(base_url=BASE_URL)._api_key()

    message = str(raised.value)
    assert ENV_ASR_CLOUD_API_KEY in message
    assert ENV_ASR_CLOUD_BASE_URL in message  # 说明 base 可选、缺省是什么


# ── 主干：multipart ＋ 回体 ────────────────────────────────────────────


async def test_音频直传_请求形状与回体映射(tmp_path: Path) -> None:
    audio = tmp_path / "narration.mp3"
    audio.write_bytes(b"MP3-BYTES")
    recorder = _Recorder(_json_reply(VERBOSE_REPLY))

    transcript = await _transcriber(recorder).transcribe(
        AsrJob(media_path=str(audio), language="zh")
    )

    request = recorder.calls[0]
    assert request.method == "POST"
    assert request.url.path == PLATFORM_ASR_PATH
    assert request.headers["authorization"] == f"Bearer {API_KEY}"
    assert "token" not in request.headers  # 平台没有 Stardust 的 token 头
    assert request.headers["language"] == "zh"
    assert request.headers["content-type"].startswith("multipart/form-data; boundary=")
    content = request.content
    assert b'name="model"' in content
    assert PLATFORM_ASR_MODEL.encode() in content
    assert b'name="response_format"' in content
    assert PLATFORM_ASR_RESPONSE_FORMAT.encode() in content
    assert b'name="file"; filename="narration.mp3"' in content
    assert b"MP3-BYTES" in content

    assert transcript.text == "你好世界。再见。"
    assert transcript.duration == 3.5
    assert transcript.provider is None
    assert transcript.language is None
    assert [(s.start, s.end, s.speaker, s.text) for s in transcript.segments] == [
        (0.0, 1.5, "S1", "你好世界。"),
        (1.5, 3.5, "S2", "再见。"),
    ]


@pytest.mark.parametrize("language", [None, "", "auto", "  AUTO  "])
async def test_auto或空_不传language头(
    tmp_path: Path, language: str | None
) -> None:
    """官方：不传该请求头或传空值 ⇒ 混合语言识别。`auto` 是我方枚举，映射成"不传"。"""
    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"x")
    recorder = _Recorder(_json_reply({"text": "x", "duration": 1.0, "segments": []}))

    await _transcriber(recorder).transcribe(
        AsrJob(media_path=str(audio), language=language)
    )

    assert "language" not in recorder.calls[0].headers


async def test_平台支持的BCP47原样透传(tmp_path: Path) -> None:
    """路由层只放 auto/zh/en，但适配器别把平台支持的 `yue` 等语言卡死。"""
    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"x")
    recorder = _Recorder(_json_reply({"text": "x", "duration": 1.0, "segments": []}))

    await _transcriber(recorder).transcribe(
        AsrJob(media_path=str(audio), language=" yue ")
    )

    assert recorder.calls[0].headers["language"] == "yue"


async def test_segments里的words也映射(tmp_path: Path) -> None:
    """官方 `verbose_json` 的段没有嵌套 words；若服务端将来带，就按同一口径映射。"""
    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"x")
    recorder = _Recorder(
        _json_reply(
            {
                "text": "你好",
                "segments": [
                    {
                        "start": 0.0,
                        "end": 1.0,
                        "speaker": "S1",
                        "text": "你好",
                        "words": [
                            {"word": "你", "start": 0.0, "end": 0.4},
                            {"text": "好", "start": 0.4, "end": 1.0},
                            {"word": "丢", "end": 1.0},
                        ],
                    }
                ],
            }
        )
    )

    transcript = await _transcriber(recorder).transcribe(AsrJob(media_path=str(audio)))

    assert [(w.word, w.start, w.end) for w in transcript.segments[0].words] == [
        ("你", 0.0, 0.4),
        ("好", 0.4, 1.0),
    ]


# ── 视频：先抽音，再 multipart ────────────────────────────────────────


async def test_视频先归一成wav再上传(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"v")
    converted: list[tuple[str, str, tuple[str, ...]]] = []

    async def fake_extract(source: str, output: str, *, codec_args: tuple[str, ...]) -> None:
        converted.append((source, output, tuple(codec_args)))
        Path(output).write_bytes(b"WAV-FROM-VIDEO")

    monkeypatch.setattr(platform_module, "extract_asr_audio", fake_extract)
    recorder = _Recorder(_json_reply({"text": "x", "duration": 2.0, "segments": []}))

    await _transcriber(recorder).transcribe(
        AsrJob(media_path=str(video), is_video=True)
    )

    assert converted[0][0] == str(video)
    assert converted[0][2] == ("-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le")
    assert converted[0][1].endswith("audio.wav")
    assert not Path(converted[0][1]).exists()  # 临时目录收工要清
    assert b'filename="audio.wav"' in recorder.calls[0].content
    assert b"WAV-FROM-VIDEO" in recorder.calls[0].content


async def test_抽音失败_无音轨友好句(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"v")

    async def failing_extract(source: str, output: str, *, codec_args: tuple[str, ...]) -> None:
        raise RuntimeError("Stream map '0:a' matches no streams.")

    monkeypatch.setattr(platform_module, "extract_asr_audio", failing_extract)

    with pytest.raises(AsrInBandError) as raised:
        await _transcriber(_Recorder(_json_reply({}))).transcribe(
            AsrJob(media_path=str(video), is_video=True)
        )

    assert str(raised.value) == "视频无音轨"


# ── 失败面：HTTP 状态 ＋ 应用级码 ─────────────────────────────────────


async def test_HTTP400_应用码解析并保留(tmp_path: Path) -> None:
    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"x")
    recorder = _Recorder(
        httpx.Response(
            400,
            json={
                "type": "error",
                "error": {
                    "type": "bad_request_error",
                    "message": "invalid params, audio duration 623.4s exceeds the limit of 500s (2013)",
                    "http_code": "400",
                },
                "request_id": "trace-1",
            },
        )
    )

    with pytest.raises(AsrUpstreamError) as raised:
        await _transcriber(recorder).transcribe(AsrJob(media_path=str(audio)))

    error = raised.value
    assert error.status_code == 400
    assert error.upstream_code == "2013"
    assert "2013" in str(error)
    assert "500s" in str(error)


async def test_HTTP401_码与key都不漏(tmp_path: Path) -> None:
    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"x")
    recorder = _Recorder(
        httpx.Response(
            401,
            json={
                "error": {
                    "type": "authorized_error",
                    "message": f"invalid api key {SECRET_IN_MESSAGE} (1004)",
                    "http_code": "401",
                }
            },
        )
    )

    with pytest.raises(AsrUpstreamError) as raised:
        await _transcriber(recorder).transcribe(AsrJob(media_path=str(audio)))

    error = raised.value
    assert error.status_code == 401
    assert error.upstream_code == "1004"
    assert SECRET_IN_MESSAGE not in str(error)
    assert API_KEY not in str(error)


async def test_200_但base_resp非零_按应用级失败(tmp_path: Path) -> None:
    """官方 ASR 用 HTTP 状态；但若某个代理回 200 ＋ base_resp 非零，也不能当成功。"""
    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"x")
    recorder = _Recorder(
        _json_reply(
            {
                "base_resp": {"status_code": 1008, "status_msg": ""},
                "text": "",
            }
        )
    )

    with pytest.raises(AsrUpstreamError) as raised:
        await _transcriber(recorder).transcribe(AsrJob(media_path=str(audio)))

    error = raised.value
    assert error.status_code == 502
    assert error.upstream_code == "1008"
    assert "余额不足" in str(error)  # 官方码表的中文含义兜底


async def test_回体不是JSON_响亮(tmp_path: Path) -> None:
    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"x")
    recorder = _Recorder(httpx.Response(200, text=f"<html>{SECRET_IN_MESSAGE}</html>"))

    with pytest.raises(AsrUpstreamError) as raised:
        await _transcriber(recorder).transcribe(AsrJob(media_path=str(audio)))

    assert raised.value.status_code == 502
    assert SECRET_IN_MESSAGE not in str(raised.value)


async def test_连接失败_响亮且不记URL查询串(tmp_path: Path) -> None:
    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"x")

    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with pytest.raises(AsrUpstreamError) as raised:
        await _transcriber(boom).transcribe(AsrJob(media_path=str(audio)))

    assert raised.value.status_code == 502
    assert "?" not in str(raised.value)
    assert API_KEY not in str(raised.value)


async def test_日志不出现key(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"x")
    recorder = _Recorder(
        httpx.Response(
            401,
            json={"error": {"message": f"invalid api key {SECRET_IN_MESSAGE} (1004)"}},
        )
    )

    caplog.set_level(logging.DEBUG)
    with pytest.raises(AsrUpstreamError):
        await _transcriber(recorder).transcribe(AsrJob(media_path=str(audio)))

    assert API_KEY not in caplog.text
    assert SECRET_IN_MESSAGE not in caplog.text


# ── 客户端生命周期 ─────────────────────────────────────────────────────


async def test_注入的客户端不归我关() -> None:
    injected = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200))
    )
    transcriber = PlatformAsrTranscriber(
        base_url=BASE_URL, api_key="k", http=injected
    )
    await transcriber.aclose()
    assert injected.is_closed is False
    await injected.aclose()
