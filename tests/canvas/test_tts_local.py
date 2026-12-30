r"""TTS **本地轨**适配器（`src/canvas/tts_local.py`）——形状照 `asr_local.py`。

零真网：全部走 `httpx.MockTransport`（同族**同类件**的做法见 `tests/canvas/test_asr_cloud.py`）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from canvas.tts_local import (
    DEFAULT_TTS_LOCAL_BASE_URL,
    ENV_TTS_LOCAL_BASE_URL,
    LOCAL_TTS_PATH,
    LOCAL_TTS_VOICES_PATH,
    LocalTtsSynthesizer,
)
from canvas.tts_synthesizer import (
    STAGE_LOCAL_HTTP,
    STAGE_LOCAL_REQUEST,
    STAGE_PARSE,
    TRACK_LOCAL,
    TtsRequest,
    TtsTrackUnsupportedError,
    TtsUpstreamError,
    VoiceCloneRequest,
    VoiceDesignRequest,
)


def _synthesizer(handler: Any, *, base_url: str = "http://127.0.0.1:9999") -> LocalTtsSynthesizer:
    return LocalTtsSynthesizer(
        base_url=base_url, http=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )


def _request(tmp_path: Any) -> TtsRequest:
    return TtsRequest(
        text="你好世界",
        voice_id="Microsoft Huihui Desktop",
        model="speech-2.8-hd",
        output_path=str(tmp_path / "out.mp3"),
        speed=1.0,
    )


# ── 常数与地址 ─────────────────────────────────────────────────────────


def test_地址与端点_逐字(monkeypatch: pytest.MonkeyPatch) -> None:
    assert ENV_TTS_LOCAL_BASE_URL == "TTS_LOCAL_BASE_URL"
    assert DEFAULT_TTS_LOCAL_BASE_URL == "http://127.0.0.1:7862"
    assert LOCAL_TTS_PATH == "/tts"
    assert LOCAL_TTS_VOICES_PATH == "/voices"


def test_轨名与异步能力() -> None:
    synthesizer = LocalTtsSynthesizer()
    assert synthesizer.name == TRACK_LOCAL
    assert synthesizer.async_capable is True


def test_地址三级_参数盖env_缺省是本机口(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV_TTS_LOCAL_BASE_URL, raising=False)
    assert LocalTtsSynthesizer()._base_url() == DEFAULT_TTS_LOCAL_BASE_URL
    monkeypatch.setenv(ENV_TTS_LOCAL_BASE_URL, "http://127.0.0.1:7000/")
    assert LocalTtsSynthesizer()._base_url() == "http://127.0.0.1:7000"
    assert (
        LocalTtsSynthesizer(base_url="http://127.0.0.1:8000/")._base_url()
        == "http://127.0.0.1:8000"
    )
    # 空串/纯空白按"没配"往下找（几乎总是"配了但没填"的产物）
    monkeypatch.setenv(ENV_TTS_LOCAL_BASE_URL, "   ")
    assert LocalTtsSynthesizer()._base_url() == DEFAULT_TTS_LOCAL_BASE_URL


def test_超时必须为正() -> None:
    with pytest.raises(ValueError):
        LocalTtsSynthesizer(timeout_seconds=0)


# ── synthesize ─────────────────────────────────────────────────────────


async def test_合成_请求与回体_转码到落点(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """worker 只出 WAV ⇒ 适配器把它**转码**到落点（`.mp3`），argv **固定写死**。"""
    seen: list[dict[str, Any]] = []
    ffmpeg_calls: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen.append(
            {"method": request.method, "url": str(request.url), "body": body}
        )
        Path(body["output_path"]).write_bytes(b"WAV-BYTES")
        return httpx.Response(
            200,
            json={"ok": True, "path": body["output_path"], "duration": 1.25, "engine": "windows-sapi"},
        )

    async def fake_run_ffmpeg(args: list[str], **kwargs: Any) -> None:
        ffmpeg_calls.append({"args": list(args), "kwargs": kwargs})
        Path(args[-1]).write_bytes(b"MP3-BYTES")

    monkeypatch.setattr("canvas.tts_local.run_ffmpeg", fake_run_ffmpeg)

    result = await _synthesizer(handler).synthesize(_request(tmp_path))

    assert seen[0]["method"] == "POST"
    assert seen[0]["url"] == "http://127.0.0.1:9999/tts"
    assert seen[0]["body"]["text"] == "你好世界"
    assert seen[0]["body"]["voice_id"] == "Microsoft Huihui Desktop"
    assert seen[0]["body"]["speed"] == 1.0
    # worker 拿到的落点是**临时 WAV**（本机引擎只吃/只出 wav）
    assert seen[0]["body"]["output_path"].endswith("speech.wav")
    # 转码那一跳：源是刚才那个临时 WAV、落点是路由算好的 mp3
    assert ffmpeg_calls[0]["args"][0] == "-i"
    assert ffmpeg_calls[0]["args"][1] == seen[0]["body"]["output_path"]
    assert ffmpeg_calls[0]["args"][-4:] == ["-b:a", "192k", "-y", str(tmp_path / "out.mp3")]
    assert (tmp_path / "out.mp3").read_bytes() == b"MP3-BYTES"
    assert result.audio_path == str(tmp_path / "out.mp3")
    assert result.duration == 1.25
    assert result.subtitle_path is None


async def test_合成_缺省音色按没指定办(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`Friendly_Person` 是**云侧**缺省，本机没有 ⇒ 传空串让 worker 挑本机缺省。

    显式点名的别的嗓音照传（worker 那侧不认识就响亮失败）。
    """
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen.append(body)
        Path(body["output_path"]).write_bytes(b"WAV")
        return httpx.Response(200, json={"ok": True, "path": body["output_path"]})

    async def fake_run_ffmpeg(args: list[str], **kwargs: Any) -> None:
        Path(args[-1]).write_bytes(b"MP3")

    monkeypatch.setattr("canvas.tts_local.run_ffmpeg", fake_run_ffmpeg)
    synthesizer = _synthesizer(handler)
    await synthesizer.synthesize(
        TtsRequest(text="t", voice_id="Friendly_Person", model="m", output_path=str(tmp_path / "a.mp3"))
    )
    await synthesizer.synthesize(
        TtsRequest(text="t", voice_id="Microsoft Zira Desktop", model="m", output_path=str(tmp_path / "b.mp3"))
    )
    assert seen[0]["voice_id"] == ""
    assert seen[1]["voice_id"] == "Microsoft Zira Desktop"


async def test_合成_落点就是wav_不转码(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """落点本来就是 `.wav` ⇒ **不叫 ffmpeg**（直接搬）。"""
    calls: list[Any] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        Path(body["output_path"]).write_bytes(b"WAV-BYTES")
        return httpx.Response(200, json={"ok": True, "path": body["output_path"]})

    async def fake_run_ffmpeg(args: list[str], **kwargs: Any) -> None:  # pragma: no cover
        calls.append(args)

    monkeypatch.setattr("canvas.tts_local.run_ffmpeg", fake_run_ffmpeg)
    request = TtsRequest(
        text="你好", voice_id="v", model="m", output_path=str(tmp_path / "out.wav")
    )
    result = await _synthesizer(handler).synthesize(request)
    assert calls == []
    assert (tmp_path / "out.wav").read_bytes() == b"WAV-BYTES"
    assert result.audio_path == str(tmp_path / "out.wav")


async def test_服务不可达_响亮失败(tmp_path: Any) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with pytest.raises(TtsUpstreamError) as raised:
        await _synthesizer(handler).synthesize(_request(tmp_path))
    assert raised.value.status_code == 503
    assert "本地 TTS 服务不可达" in str(raised.value)


async def test_非2xx_带那个状态码(tmp_path: Any) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"detail": "本地引擎未落地"})

    with pytest.raises(TtsUpstreamError) as raised:
        await _synthesizer(handler).synthesize(_request(tmp_path))
    assert raised.value.status_code == 503
    assert "本地引擎未落地" in str(raised.value)


async def test_体里自述失败_502(tmp_path: Any) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": False, "error": "没有那个音色"})

    with pytest.raises(TtsUpstreamError) as raised:
        await _synthesizer(handler).synthesize(_request(tmp_path))
    assert raised.value.status_code == 502
    assert "没有那个音色" in str(raised.value)


# ── P-57：上游错误的结构化四格 ─────────────────────────────────────────


async def test_非2xx_填真实HTTP与阶段(tmp_path: Any) -> None:
    """本地 worker 回 400 ⇒ 路由层据此判 `SPEECH_INVALID`（不是一律 500）。"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"detail": "voice not installed: X"})

    with pytest.raises(TtsUpstreamError) as raised:
        await _synthesizer(handler).synthesize(_request(tmp_path))
    error = raised.value
    assert error.status_code == 400
    assert error.upstream_status == 400
    assert error.upstream_code is None
    assert error.stage == STAGE_LOCAL_HTTP
    # HTTP 状态那一族的可重试性交给路由层按表判（429/5xx 才是 true）。
    assert error.retryable is None
    assert error.upstream_message == "voice not installed: X"


async def test_连接失败_可重试(tmp_path: Any) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with pytest.raises(TtsUpstreamError) as raised:
        await _synthesizer(handler).synthesize(_request(tmp_path))
    error = raised.value
    assert error.status_code == 503
    assert error.upstream_status is None
    assert error.stage == STAGE_LOCAL_REQUEST
    assert error.retryable is True


async def test_读超时_不可重试(tmp_path: Any) -> None:
    """读超时 ≠ 连接失败：上游可能已经把活接走了，盲目重试不安全。"""

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("read timeout", request=request)

    with pytest.raises(TtsUpstreamError) as raised:
        await _synthesizer(handler).synthesize(_request(tmp_path))
    error = raised.value
    assert error.status_code == 503
    assert error.upstream_status is None
    assert error.stage == STAGE_LOCAL_REQUEST
    assert error.retryable is False


async def test_体里自述失败_200与脱敏(tmp_path: Any) -> None:
    """HTTP 200 ＋ `ok:false` 也是**上游答复**（status=200），并把凭据字样折掉。"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": False, "error": "bad key sk-secret-123"})

    with pytest.raises(TtsUpstreamError) as raised:
        await _synthesizer(handler).synthesize(_request(tmp_path))
    error = raised.value
    assert error.upstream_status == 200
    assert error.stage == STAGE_LOCAL_HTTP
    assert error.retryable is False
    assert "sk-secret" not in str(error)
    assert "<redacted>" in str(error)


async def test_回执不是JSON_归parse阶段(tmp_path: Any) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>not json</html>")

    with pytest.raises(TtsUpstreamError) as raised:
        await _synthesizer(handler).synthesize(_request(tmp_path))
    error = raised.value
    assert error.upstream_status == 200
    assert error.stage == STAGE_PARSE
    # 禁把任意 body **原内容**塞进异常/日志。
    assert "not json" not in str(error)


# ── list_voices ────────────────────────────────────────────────────────


async def test_音色库_裸条目() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert str(request.url) == "http://127.0.0.1:9999/voices"
        return httpx.Response(
            200,
            json={
                "ok": True,
                "voices": [
                    {
                        "voice_id": "Microsoft Huihui Desktop",
                        "name": "Microsoft Huihui Desktop",
                        "language": "zh-CN",
                        "gender": "Female",
                    }
                ],
            },
        )

    voices = await _synthesizer(handler).list_voices()
    assert len(voices) == 1
    assert voices[0]["voice_id"] == "Microsoft Huihui Desktop"


async def test_音色库_回体形状不对_响亮(tmp_path: Any) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True, "voices": "不是数组"})

    voices = await _synthesizer(handler).list_voices()
    assert voices == ()


# ── 本地轨的两格"不支持"（响亮，不假装）────────────────────────────────


async def test_确保就绪_本地轨无事可查() -> None:
    """本地轨没有"没配"这一格（缺省就是本机口）⇒ `ensure_ready()` 直接过、不发请求。"""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        calls.append(str(request.url))
        return httpx.Response(500)

    await _synthesizer(handler).ensure_ready()
    assert calls == []


async def test_声音克隆与设计_本地轨明确不支持() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        calls.append(str(request.url))
        return httpx.Response(500)

    synthesizer = _synthesizer(handler)
    with pytest.raises(TtsTrackUnsupportedError) as clone_error:
        await synthesizer.clone_voice(
            VoiceCloneRequest(audio_path="C:/ws/a.wav", voice_id="hub_x")
        )
    with pytest.raises(TtsTrackUnsupportedError) as design_error:
        await synthesizer.design_voice(
            VoiceDesignRequest(prompt="低沉男声", preview_text="你好")
        )
    assert "音色克隆" in str(clone_error.value)
    assert "音色设计" in str(design_error.value)
    # 两格都**没有发请求**：不支持是本地轨的能力事实，不是"打了再失败"。
    assert calls == []


# ── 客户端生命周期 ─────────────────────────────────────────────────────


async def test_注入的客户端不归我关() -> None:
    injected = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    synthesizer = LocalTtsSynthesizer(http=injected)
    await synthesizer.aclose()
    assert injected.is_closed is False
    await injected.aclose()
