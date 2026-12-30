r"""MiniMax **官方平台**语音克隆适配器（`src/canvas/tts_cloud_platform.py`）。

这是 P-36a 的证人：三条平台路径（上传／克隆／设计）＋ 合成／音色库两条协议面。

零真网：全部走 `httpx.MockTransport`（同族先例 `tests/canvas/test_tts_cloud.py`）。
每条断言对着 MiniMax 官方平台文档：

| 这一段 | 平台文档 |
|---|---|
| `POST /v1/files/upload`（multipart `purpose=voice_clone`／`prompt_audio` ＋ `file`；回 `file.file_id` int64） | `platform.minimax.cn/docs/api-reference/file-management-upload` |
| `POST /v1/voice_clone`（`file_id` ＋ `voice_id`；`text` 才计费） | `.../voice-cloning-clone` |
| `POST /v1/voice_design`（`prompt` ＋ `preview_text`；回 `trial_audio` 是 **hex**） | `.../voice-design-design` |
| `POST /v1/t2a_v2`（`voice_setting.voice_id`；回 `data.audio` 是 **hex**） | `.../speech-t2a-http` |
| `POST /v1/get_voice`（`voice_type`） | `.../voice-management-get` |
| 鉴权：`Authorization: Bearer <key>`（**不带** `token` 头） | 平台 OpenAPI `bearerAuth` |
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import httpx
import pytest

from canvas.cloud_http_common import ENV_TTS_CLOUD_API_KEY, ENV_TTS_CLOUD_BASE_URL
from canvas.minimax_platform import DEPRECATED_PLATFORM_BASE_URL
from canvas.tts_cloud_platform import (
    DEFAULT_PLATFORM_BASE_URL,
    PLATFORM_DELETE_PURPOSES,
    PLATFORM_FILES_DELETE_PATH,
    PLATFORM_FILES_UPLOAD_PATH,
    PLATFORM_GET_VOICE_PATH,
    PLATFORM_T2A_PATH,
    PLATFORM_TTS_DEFAULT_BITRATE,
    PLATFORM_UPLOAD_PURPOSE_PROMPT_AUDIO,
    PLATFORM_UPLOAD_PURPOSE_VOICE_CLONE,
    PLATFORM_VOICE_CLONE_PATH,
    PLATFORM_VOICE_DESIGN_PATH,
    PLATFORM_VOICE_TYPE_ALL,
    PlatformTtsSynthesizer,
    build_platform_tts_body,
)
from canvas.tts_synthesizer import (
    ENV_TTS_PROVIDER,
    STAGE_CLOUD_REQUEST,
    STAGE_CLOUD_RESPONSE,
    STAGE_PARSE,
    TRACK_CLOUD,
    TtsBadRequestError,
    TtsNotConfiguredError,
    TtsRequest,
    TtsUpstreamError,
    VoiceCloneRequest,
    VoiceDesignRequest,
    resolve_tts_synthesizer,
)

BASE = "https://platform.example"
KEY = "k-platform-test"
SECRET_IN_MESSAGE = "sk-secret-123"
VOICE_ID = "p36aVoice01"
FILE_ID = 123_456_789_012_345_680
TRIAL_BYTES = b"ID3-TRIAL-AUDIO"
AUDIO_BYTES = b"MP3-AUDIO-BYTES"


def _synthesizer(handler: Any) -> PlatformTtsSynthesizer:
    return PlatformTtsSynthesizer(
        base_url=BASE,
        api_key=KEY,
        http=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


def _json_body(request: httpx.Request) -> dict[str, Any]:
    return json.loads(request.content.decode("utf-8"))


def _upload_reply(file_id: int | str | None = FILE_ID) -> httpx.Response:
    file: dict[str, Any] = {
        "bytes": 16,
        "created_at": 1_700_000_000,
        "filename": "sample.wav",
        "purpose": "voice_clone",
    }
    if file_id is not None:
        file["file_id"] = file_id
    return httpx.Response(
        200,
        json={"file": file, "base_resp": {"status_code": 0, "status_msg": "success"}},
    )


def _clone_reply(**overrides: Any) -> httpx.Response:
    body: dict[str, Any] = {
        "input_sensitive": False,
        "input_sensitive_type": 0,
        "demo_audio": "",
        "base_resp": {"status_code": 0, "status_msg": "success"},
    }
    body.update(overrides)
    return httpx.Response(200, json=body)


# ── 常量与凭据 ─────────────────────────────────────────────────────────


def test_常量逐字() -> None:
    assert ENV_TTS_CLOUD_BASE_URL == "MINIMAX_CLOUD_BASE_URL"
    assert ENV_TTS_CLOUD_API_KEY == "MINIMAX_API_KEY"
    assert DEFAULT_PLATFORM_BASE_URL == "https://api.minimax.cn"
    assert DEPRECATED_PLATFORM_BASE_URL == "https://api.minimax.chat"
    assert PLATFORM_FILES_UPLOAD_PATH == "/v1/files/upload"
    assert PLATFORM_FILES_DELETE_PATH == "/v1/files/delete"
    assert PLATFORM_VOICE_CLONE_PATH == "/v1/voice_clone"
    assert PLATFORM_VOICE_DESIGN_PATH == "/v1/voice_design"
    assert PLATFORM_T2A_PATH == "/v1/t2a_v2"
    assert PLATFORM_GET_VOICE_PATH == "/v1/get_voice"
    assert PLATFORM_VOICE_TYPE_ALL == "all"
    assert PLATFORM_UPLOAD_PURPOSE_VOICE_CLONE == "voice_clone"
    assert PLATFORM_UPLOAD_PURPOSE_PROMPT_AUDIO == "prompt_audio"
    assert PLATFORM_TTS_DEFAULT_BITRATE == 128_000
    assert "prompt_audio" in PLATFORM_DELETE_PURPOSES


def test_缺省base是官方国内域名(monkeypatch: pytest.MonkeyPatch) -> None:
    """`MINIMAX_CLOUD_BASE_URL` 没配 ⇒ 缺省 `https://api.minimax.cn`（平台有公开域名）。

    `.chat` 只在显式配置时出现（legacy 部署自己指过去；代码不把它当缺省）。
    """
    monkeypatch.delenv(ENV_TTS_CLOUD_BASE_URL, raising=False)
    assert PlatformTtsSynthesizer(api_key="k")._base_url() == DEFAULT_PLATFORM_BASE_URL
    monkeypatch.setenv(ENV_TTS_CLOUD_BASE_URL, "https://custom.example/")
    assert (
        PlatformTtsSynthesizer(api_key="k")._base_url() == "https://custom.example"
    )
    # 空串/纯空白按"没配"处理（回落缺省）
    monkeypatch.setenv(ENV_TTS_CLOUD_BASE_URL, "   ")
    assert PlatformTtsSynthesizer(api_key="k")._base_url() == DEFAULT_PLATFORM_BASE_URL
    # `.chat` 是显式旧域名：设了就用（不静默改写）
    monkeypatch.setenv(ENV_TTS_CLOUD_BASE_URL, DEPRECATED_PLATFORM_BASE_URL)
    assert (
        PlatformTtsSynthesizer(api_key="k")._base_url() == DEPRECATED_PLATFORM_BASE_URL
    )


def test_缺key响亮失败(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV_TTS_CLOUD_API_KEY, raising=False)
    with pytest.raises(TtsNotConfiguredError) as raised:
        PlatformTtsSynthesizer()._api_key()
    assert ENV_TTS_CLOUD_API_KEY in str(raised.value)


async def test_四个方法都先查凭据(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """fail fast：没 key 就**先抛**，别先读盘、别先出网。"""
    monkeypatch.delenv(ENV_TTS_CLOUD_API_KEY, raising=False)
    synthesizer = PlatformTtsSynthesizer(base_url=BASE)
    with pytest.raises(TtsNotConfiguredError):
        await synthesizer.ensure_ready()
    with pytest.raises(TtsNotConfiguredError):
        await synthesizer.synthesize(
            TtsRequest(
                text="你好",
                voice_id=VOICE_ID,
                model="speech-2.8-hd",
                output_path=str(tmp_path / "out.mp3"),
            )
        )
    with pytest.raises(TtsNotConfiguredError):
        await synthesizer.list_voices()
    with pytest.raises(TtsNotConfiguredError):
        await synthesizer.clone_voice(
            VoiceCloneRequest(audio_path=str(tmp_path / "nope.wav"), voice_id=VOICE_ID)
        )
    with pytest.raises(TtsNotConfiguredError):
        await synthesizer.design_voice(
            VoiceDesignRequest(prompt="低沉男声", preview_text="你好")
        )


# ── 上传 ＋ 声音克隆：两条请求的形状 ───────────────────────────────────────


def _sample(tmp_path: Path, name: str = "sample.wav") -> Path:
    path = tmp_path / name
    path.write_bytes(b"RIFF-WAV-BYTES!")
    return path


async def test_声音克隆_先上传再克隆_请求形状逐字(tmp_path: Path) -> None:
    sample = _sample(tmp_path)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == PLATFORM_FILES_UPLOAD_PATH:
            return _upload_reply()
        if request.url.path == PLATFORM_VOICE_CLONE_PATH:
            return _clone_reply()
        raise AssertionError(f"没预设过的出网：{request.method} {request.url}")

    result = await _synthesizer(handler).clone_voice(
        VoiceCloneRequest(audio_path=str(sample), voice_id=VOICE_ID)
    )

    # ① 上传那一发：POST /v1/files/upload，multipart 两格，Bearer 鉴权，**没有** token 头
    upload = seen[0]
    assert upload.method == "POST"
    assert str(upload.url) == f"{BASE}{PLATFORM_FILES_UPLOAD_PATH}"
    assert upload.headers["authorization"] == f"Bearer {KEY}"
    assert "token" not in upload.headers
    assert upload.headers["content-type"].startswith("multipart/form-data; boundary=")
    content = upload.content
    assert b'name="purpose"' in content
    assert b"voice_clone" in content
    assert b'name="file"; filename="sample.wav"' in content
    assert b"RIFF-WAV-BYTES!" in content

    # ② 声音克隆那一发：POST /v1/voice_clone，JSON 两键；**不带 text**（不触发 T2A 计费）
    clone = seen[1]
    assert clone.method == "POST"
    assert str(clone.url) == f"{BASE}{PLATFORM_VOICE_CLONE_PATH}"
    assert clone.headers["authorization"] == f"Bearer {KEY}"
    assert clone.headers["content-type"] == "application/json"
    assert _json_body(clone) == {"file_id": FILE_ID, "voice_id": VOICE_ID}

    # ③ 回程：平台不回声 voice_id（文档回体无此键）⇒ 用调用方给的那个
    assert result.voice_id == VOICE_ID
    assert result.demo_audio is None
    assert result.input_sensitive_type == 0


async def test_声音克隆_input_sensitive对象折算成type(tmp_path: Path) -> None:
    """平台两种回体形态：`input_sensitive_type` 平铺，或 `input_sensitive:{type}`。"""
    sample = _sample(tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == PLATFORM_FILES_UPLOAD_PATH:
            return _upload_reply()
        return _clone_reply(
            input_sensitive={"type": 1}, input_sensitive_type=None
        )

    result = await _synthesizer(handler).clone_voice(
        VoiceCloneRequest(audio_path=str(sample), voice_id=VOICE_ID)
    )
    assert result.input_sensitive_type == 1


async def test_声音克隆_带demo_text才带text与model_并下载demo(tmp_path: Path) -> None:
    sample = _sample(tmp_path)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == PLATFORM_FILES_UPLOAD_PATH:
            return _upload_reply()
        if request.url.path == PLATFORM_VOICE_CLONE_PATH:
            return _clone_reply(demo_audio="https://cdn.example/demo.mp3")
        if request.url.host == "cdn.example":
            return httpx.Response(200, content=b"DEMO-MP3")
        raise AssertionError(f"没预设过的出网：{request.method} {request.url}")

    result = await _synthesizer(handler).clone_voice(
        VoiceCloneRequest(
            audio_path=str(sample),
            voice_id=VOICE_ID,
            demo_text="试听文本",
            demo_model="speech-2.8-hd",
            demo_output_path=str(tmp_path / "demo.mp3"),
            need_noise_reduction=True,
            need_volume_normalization=False,
            aigc_watermark=True,
        )
    )

    clone = next(item for item in seen if item.url.path == PLATFORM_VOICE_CLONE_PATH)
    body = _json_body(clone)
    assert body["text"] == "试听文本"
    assert body["model"] == "speech-2.8-hd"
    # 三开关"只带真值"（缺省不传）
    assert body["need_noise_reduction"] is True
    assert "need_volume_normalization" not in body
    assert body["aigc_watermark"] is True
    assert result.demo_audio == str(tmp_path / "demo.mp3")
    assert (tmp_path / "demo.mp3").read_bytes() == b"DEMO-MP3"


async def test_声音克隆_demo_text缺model_响亮拒绝(tmp_path: Path) -> None:
    sample = _sample(tmp_path)
    synthesizer = _synthesizer(lambda request: httpx.Response(500))
    with pytest.raises(TtsBadRequestError) as raised:
        await synthesizer.clone_voice(
            VoiceCloneRequest(audio_path=str(sample), voice_id=VOICE_ID, demo_text="试听")
        )
    assert "demo_model is required when demo_text is provided" in str(raised.value)


async def test_克隆_prompt音频也上传并走clone_prompt(tmp_path: Path) -> None:
    sample = _sample(tmp_path, "sample.wav")
    prompt = _sample(tmp_path, "prompt.mp3")
    uploads: list[httpx.Request] = []
    clone_body: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == PLATFORM_FILES_UPLOAD_PATH:
            uploads.append(request)
            # 两份文件给两个不同 file_id
            if b'filename="prompt.mp3"' in request.content:
                return _upload_reply(987_654_321)
            return _upload_reply()
        if request.url.path == PLATFORM_VOICE_CLONE_PATH:
            clone_body.update(_json_body(request))
            return _clone_reply()
        raise AssertionError(f"没预设过的出网：{request.method} {request.url}")

    await _synthesizer(handler).clone_voice(
        VoiceCloneRequest(
            audio_path=str(sample),
            voice_id=VOICE_ID,
            prompt_audio_path=str(prompt),
            prompt_text="示范文本",
        )
    )

    assert len(uploads) == 2
    # ★ 两次上传的 `purpose` 必须分开——主样本 `voice_clone`、
    # 提示音频 `prompt_audio`（平台按用途区分）。
    assert b'name="purpose"' in uploads[0].content
    assert b"voice_clone" in uploads[0].content
    assert b"prompt_audio" not in uploads[0].content
    assert b'name="purpose"' in uploads[1].content
    assert b"prompt_audio" in uploads[1].content
    assert b"voice_clone" not in uploads[1].content
    assert clone_body["clone_prompt"] == {
        "prompt_audio": 987_654_321,
        "prompt_text": "示范文本",
    }


async def test_声音克隆_平台可选字段逐字(tmp_path: Path) -> None:
    """官方 `/v1/voice_clone` 可选字段：language_boost／text_validation／accuracy。

    ★ `text_validation` 会触发平台 ASR 相似度校验（官方：低于 accuracy ⇒ 1043）。
    """
    sample = _sample(tmp_path)
    clone_body: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == PLATFORM_FILES_UPLOAD_PATH:
            return _upload_reply()
        if request.url.path == PLATFORM_VOICE_CLONE_PATH:
            clone_body.update(_json_body(request))
            return _clone_reply()
        raise AssertionError(f"没预设过的出网：{request.method} {request.url}")

    await _synthesizer(handler).clone_voice(
        VoiceCloneRequest(
            audio_path=str(sample),
            voice_id=VOICE_ID,
            language_boost="Chinese",
            text_validation="这是样本的逐字稿。",
            accuracy=0.8,
        )
    )

    assert clone_body["language_boost"] == "Chinese"
    assert clone_body["text_validation"] == "这是样本的逐字稿。"
    assert clone_body["accuracy"] == 0.8


async def test_声音克隆_clone_prompt必须成对(tmp_path: Path) -> None:
    """官方：`clone_prompt` 的音频与文本是一对；只给一半必须**出网前**拒绝。"""
    sample = _sample(tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("请求不合法时不该出网")

    synthesizer = _synthesizer(handler)
    with pytest.raises(TtsBadRequestError) as raised:
        await synthesizer.clone_voice(
            VoiceCloneRequest(
                audio_path=str(sample),
                voice_id=VOICE_ID,
                prompt_audio_path=str(sample),
            )
        )
    assert "prompt_audio_path and prompt_text" in str(raised.value)

    with pytest.raises(TtsBadRequestError):
        await synthesizer.clone_voice(
            VoiceCloneRequest(
                audio_path=str(sample),
                voice_id=VOICE_ID,
                prompt_text="只有文本",
            )
        )


async def test_声音克隆_平台字段域内闸(tmp_path: Path) -> None:
    """`text_validation` ≤200 字、`accuracy` ∈ [0,1]——官方约束，出网前拦。"""
    sample = _sample(tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("请求不合法时不该出网")

    synthesizer = _synthesizer(handler)
    with pytest.raises(TtsBadRequestError) as raised:
        await synthesizer.clone_voice(
            VoiceCloneRequest(
                audio_path=str(sample),
                voice_id=VOICE_ID,
                text_validation="字" * 201,
            )
        )
    assert "at most 200" in str(raised.value)

    for bad_accuracy in (-0.1, 1.1, float("nan")):
        with pytest.raises(TtsBadRequestError):
            await synthesizer.clone_voice(
                VoiceCloneRequest(
                    audio_path=str(sample),
                    voice_id=VOICE_ID,
                    accuracy=bad_accuracy,
                )
            )


async def test_声音克隆_域内三闸照旧(tmp_path: Path) -> None:
    synthesizer = _synthesizer(lambda request: httpx.Response(500))
    with pytest.raises(TtsBadRequestError):
        await synthesizer.clone_voice(
            VoiceCloneRequest(audio_path=str(tmp_path / "nope.wav"), voice_id=VOICE_ID)
        )
    weird = tmp_path / "sample.flac"
    weird.write_bytes(b"fLaC")
    with pytest.raises(TtsBadRequestError):
        await synthesizer.clone_voice(
            VoiceCloneRequest(audio_path=str(weird), voice_id=VOICE_ID)
        )


# ── 上传回体的防御面 ──────────────────────────────────────────────────


async def test_上传回体缺file_id_响亮(tmp_path: Path) -> None:
    sample = _sample(tmp_path)
    with pytest.raises(TtsUpstreamError) as raised:
        await _synthesizer(lambda request: _upload_reply(file_id=None)).clone_voice(
            VoiceCloneRequest(audio_path=str(sample), voice_id=VOICE_ID)
        )
    error = raised.value
    assert error.stage == STAGE_PARSE
    assert error.upstream_status == 200
    assert "missing file_id" in str(error)


async def test_上传回体file_id非整数_响亮(tmp_path: Path) -> None:
    sample = _sample(tmp_path)
    with pytest.raises(TtsUpstreamError) as raised:
        await _synthesizer(lambda request: _upload_reply(file_id="not-a-number")).clone_voice(
            VoiceCloneRequest(audio_path=str(sample), voice_id=VOICE_ID)
        )
    assert raised.value.stage == STAGE_PARSE


# ── 音色设计：平台回的是 hex，不是 URL ─────────────────────────────────


async def test_设计_请求形状与hex落盘(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "voice_id": "ttv-voice-20261019123000-abcd",
                "trial_audio": TRIAL_BYTES.hex(),
                "base_resp": {"status_code": 0, "status_msg": "success"},
            },
        )

    result = await _synthesizer(handler).design_voice(
        VoiceDesignRequest(
            prompt="低沉男声",
            preview_text="你好世界",
            trial_output_path=str(tmp_path / "trial.mp3"),
            voice_id="p36aDesign01",
            aigc_watermark=True,
        )
    )

    request = seen[0]
    assert request.method == "POST"
    assert str(request.url) == f"{BASE}{PLATFORM_VOICE_DESIGN_PATH}"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert _json_body(request) == {
        "prompt": "低沉男声",
        "preview_text": "你好世界",
        "voice_id": "p36aDesign01",
        "aigc_watermark": True,
    }
    assert (tmp_path / "trial.mp3").read_bytes() == TRIAL_BYTES
    assert result.voice_id == "ttv-voice-20261019123000-abcd"
    assert result.trial_audio_url == str(tmp_path / "trial.mp3")


async def test_设计_缺voice_id或trial_audio_响亮(tmp_path: Path) -> None:
    with pytest.raises(TtsUpstreamError) as raised:
        await _synthesizer(
            lambda request: httpx.Response(
                200, json={"voice_id": "v-9", "base_resp": {"status_code": 0}}
            )
        ).design_voice(
            VoiceDesignRequest(
                prompt="p", preview_text="t", trial_output_path=str(tmp_path / "t.mp3")
            )
        )
    assert raised.value.stage == STAGE_PARSE
    assert "missing voice_id or trial_audio" in str(raised.value)


async def test_设计_hex非法_响亮(tmp_path: Path) -> None:
    with pytest.raises(TtsUpstreamError) as raised:
        await _synthesizer(
            lambda request: httpx.Response(
                200,
                json={
                    "voice_id": "v-9",
                    "trial_audio": "zz-not-hex",
                    "base_resp": {"status_code": 0},
                },
            )
        ).design_voice(
            VoiceDesignRequest(
                prompt="p", preview_text="t", trial_output_path=str(tmp_path / "t.mp3")
            )
        )
    assert raised.value.stage == STAGE_PARSE
    assert "not hex" in str(raised.value)


async def test_设计_没有落点_响亮拒绝(tmp_path: Path) -> None:
    """平台回的是 hex，没有 URL 可退 ⇒ 没落点必须响亮，不许编一个路径。"""
    with pytest.raises(TtsBadRequestError) as raised:
        await _synthesizer(
            lambda request: httpx.Response(
                200,
                json={
                    "voice_id": "v-9",
                    "trial_audio": TRIAL_BYTES.hex(),
                    "base_resp": {"status_code": 0},
                },
            )
        ).design_voice(VoiceDesignRequest(prompt="p", preview_text="t"))
    assert "trial_output_path" in str(raised.value)


# ── 合成与音色库：协议另外两格 ─────────────────────────────────────────


async def test_合成_请求形状与hex落盘(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "base_resp": {"status_code": 0, "status_msg": "success"},
                "data": {"audio": AUDIO_BYTES.hex(), "status": 2},
                "extra_info": {"audio_length": 1500},
            },
        )

    result = await _synthesizer(handler).synthesize(
        TtsRequest(
            text="你好世界",
            voice_id=VOICE_ID,
            model="speech-2.8-hd",
            output_path=str(tmp_path / "out.mp3"),
            speed=1.0,
            emotion="happy",
            vol=2.0,
            pitch=0.5,
            subtitle_enable=False,
        )
    )

    request = seen[0]
    assert request.method == "POST"
    assert str(request.url) == f"{BASE}{PLATFORM_T2A_PATH}"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert _json_body(request) == {
        "model": "speech-2.8-hd",
        "text": "你好世界",
        "stream": False,
        "output_format": "hex",
        "voice_setting": {
            "voice_id": VOICE_ID,
            "speed": 1.0,
            "vol": 2.0,
            "pitch": 0.5,
            "emotion": "happy",
        },
        "audio_setting": {
            "format": "mp3",
            "sample_rate": 32000,
            "bitrate": PLATFORM_TTS_DEFAULT_BITRATE,
            "channel": 1,
        },
        "language_boost": "auto",
        "subtitle_enable": False,
    }
    assert (tmp_path / "out.mp3").read_bytes() == AUDIO_BYTES
    assert result.audio_path == str(tmp_path / "out.mp3")
    assert result.duration == 1.5
    assert result.subtitle_path is None


def test_合成_平台可选线体字段(tmp_path: Path) -> None:
    """`bitrate`（mp3 四档）与 `text_normalization_mode`（basic|quality）走官方字段；
    `voice_modify` 是透传字段，这里一起钉住。"""
    body = build_platform_tts_body(
        TtsRequest(
            text="你好",
            voice_id=VOICE_ID,
            model="speech-2.8-hd",
            output_path=str(tmp_path / "out.mp3"),
            bitrate=64_000,
            text_normalization_mode="quality",
            voice_modify={"pitch": 10, "intensity": -5},
        )
    )

    assert body["audio_setting"]["bitrate"] == 64_000
    assert body["text_normalization_mode"] == "quality"
    assert body["voice_modify"] == {"pitch": 10, "intensity": -5}


def test_合成_平台可选字段非法值_响亮(tmp_path: Path) -> None:
    def request_with(**kwargs: Any) -> TtsRequest:
        return TtsRequest(
            text="你好",
            voice_id=VOICE_ID,
            model="speech-2.8-hd",
            output_path=str(tmp_path / "out.mp3"),
            **kwargs,
        )

    with pytest.raises(TtsBadRequestError) as raised:
        build_platform_tts_body(request_with(bitrate=123_000))
    assert "32000/64000/128000/256000" in str(raised.value)

    with pytest.raises(TtsBadRequestError) as raised:
        build_platform_tts_body(request_with(text_normalization_mode="fast"))
    assert "basic" in str(raised.value) and "quality" in str(raised.value)


async def test_合成_内联字幕落盘(tmp_path: Path) -> None:
    subtitle_text = '[{"text":"你好","time_begin":0,"time_end":500}]'

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "base_resp": {"status_code": 0},
                "data": {
                    "audio": AUDIO_BYTES.hex(),
                    "status": 2,
                    "subtitle_file": subtitle_text,
                },
                "extra_info": {"audio_length": 500},
            },
        )

    result = await _synthesizer(handler).synthesize(
        TtsRequest(
            text="你好",
            voice_id=VOICE_ID,
            model="speech-2.8-hd",
            output_path=str(tmp_path / "out.mp3"),
            subtitle_path=str(tmp_path / "out_subtitle.json"),
        )
    )
    assert result.subtitle_path == str(tmp_path / "out_subtitle.json")
    assert (tmp_path / "out_subtitle.json").read_text(encoding="utf-8") == subtitle_text


# ── P-97：字幕下载的凭据作用域（继承 `CloudHttpAdapterBase._download`）──


async def test_字幕_同base主机下载带Bearer_正控(tmp_path: Path) -> None:
    """正控：同 base 主机的字幕下载仍带 Bearer——跨主机才该收凭据。"""
    seen: list[tuple[str, ...]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/subs/a.json":
            seen.append(tuple(sorted(name.lower() for name in request.headers)))
            return httpx.Response(200, content=b'{"segments":[]}')
        return httpx.Response(
            200,
            json={
                "base_resp": {"status_code": 0},
                "data": {
                    "audio": AUDIO_BYTES.hex(),
                    "status": 2,
                    "subtitle_file": f"{BASE}/subs/a.json",
                },
                "extra_info": {"audio_length": 1500},
            },
        )

    result = await _synthesizer(handler).synthesize(
        TtsRequest(
            text="你好",
            voice_id=VOICE_ID,
            model="speech-2.8-hd",
            output_path=str(tmp_path / "out.mp3"),
            subtitle_path=str(tmp_path / "out_subtitle.json"),
        )
    )

    assert len(seen) == 1
    assert "authorization" in seen[0]
    assert "token" not in seen[0]  # 平台没有 token 头
    assert result.subtitle_path == str(tmp_path / "out_subtitle.json")


async def test_字幕_跨主机下载不带Bearer(tmp_path: Path) -> None:
    """字幕 URL 指向第三方主机 ⇒ 下载请求不带 Bearer（URL 来自上游回体）。"""
    leaked: list[tuple[str | None, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "cdn.example":
            leaked.append(
                (
                    request.headers.get("authorization"),
                    request.headers.get("token"),
                )
            )
            return httpx.Response(200, content=b'{"segments":[]}')
        return httpx.Response(
            200,
            json={
                "base_resp": {"status_code": 0},
                "data": {
                    "audio": AUDIO_BYTES.hex(),
                    "status": 2,
                    "subtitle_file": "https://cdn.example/sub.json",
                },
                "extra_info": {"audio_length": 1500},
            },
        )

    result = await _synthesizer(handler).synthesize(
        TtsRequest(
            text="你好",
            voice_id=VOICE_ID,
            model="speech-2.8-hd",
            output_path=str(tmp_path / "out.mp3"),
            subtitle_path=str(tmp_path / "out_subtitle.json"),
        )
    )

    assert leaked == [(None, None)], f"跨主机字幕下载带了凭据：{leaked}"
    assert result.subtitle_path == str(tmp_path / "out_subtitle.json")


async def test_合成_没有data_audio_响亮(tmp_path: Path) -> None:
    with pytest.raises(TtsUpstreamError) as raised:
        await _synthesizer(
            lambda request: httpx.Response(
                200,
                json={
                    "base_resp": {"status_code": 0},
                    "data": {"status": 2},
                },
            )
        ).synthesize(
            TtsRequest(
                text="t",
                voice_id=VOICE_ID,
                model="m",
                output_path=str(tmp_path / "o.mp3"),
            )
        )
    assert raised.value.stage == STAGE_PARSE
    assert "没有返回 data.audio" in str(raised.value)


async def test_音色库_get_voice三组拼接() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "system_voice": [{"voice_id": "sys-1"}],
                "voice_cloning": [{"voice_id": "clone-1"}],
                "voice_generation": [{"voice_id": "gen-1"}],
                "base_resp": {"status_code": 0, "status_msg": "success"},
            },
        )

    voices = await _synthesizer(handler).list_voices()

    request = seen[0]
    assert request.method == "POST"
    assert str(request.url) == f"{BASE}{PLATFORM_GET_VOICE_PATH}"
    assert _json_body(request) == {"voice_type": PLATFORM_VOICE_TYPE_ALL}
    assert [voice["voice_id"] for voice in voices] == ["sys-1", "clone-1", "gen-1"]


# ── 错误映射：401／200+2061／404／5xx／传输层 ─────────────────────────


async def test_声音克隆_401_映射与脱敏(tmp_path: Path) -> None:
    sample = _sample(tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={
                "base_resp": {
                    "status_code": 1004,
                    "status_msg": f"invalid api key {SECRET_IN_MESSAGE}",
                }
            },
        )

    with pytest.raises(TtsUpstreamError) as raised:
        await _synthesizer(handler).clone_voice(
            VoiceCloneRequest(audio_path=str(sample), voice_id=VOICE_ID)
        )
    error = raised.value
    assert error.status_code == 401
    assert error.upstream_status == 401
    assert error.upstream_code == "1004"
    assert error.stage == STAGE_CLOUD_RESPONSE
    assert error.retryable is False
    assert SECRET_IN_MESSAGE not in str(error)
    assert SECRET_IN_MESSAGE not in (error.upstream_message or "")
    assert KEY not in str(error)


async def test_声音克隆_200_2061_映射为应用级拒绝(tmp_path: Path) -> None:
    """HTTP 200 ＋ `base_resp.status_code=2061`：**不是成功**，必须响亮。"""
    sample = _sample(tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == PLATFORM_FILES_UPLOAD_PATH:
            return _upload_reply()
        return httpx.Response(
            200,
            json={
                "base_resp": {
                    "status_code": 2061,
                    "status_msg": f"rejected {SECRET_IN_MESSAGE}",
                }
            },
        )

    with pytest.raises(TtsUpstreamError) as raised:
        await _synthesizer(handler).clone_voice(
            VoiceCloneRequest(audio_path=str(sample), voice_id=VOICE_ID)
        )
    error = raised.value
    assert error.upstream_status == 200
    assert error.upstream_code == "2061"
    assert error.stage == STAGE_CLOUD_RESPONSE
    assert error.retryable is False
    assert "code=2061" in str(error)
    assert SECRET_IN_MESSAGE not in str(error)
    assert SECRET_IN_MESSAGE not in (error.upstream_message or "")


async def test_声音克隆_404_映射为不可重试(tmp_path: Path) -> None:
    sample = _sample(tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, text="<html>not found</html>")

    with pytest.raises(TtsUpstreamError) as raised:
        await _synthesizer(handler).clone_voice(
            VoiceCloneRequest(audio_path=str(sample), voice_id=VOICE_ID)
        )
    error = raised.value
    assert error.upstream_status == 404
    assert error.stage == STAGE_CLOUD_RESPONSE
    assert error.retryable is False
    assert "HTTP 404" in str(error)


async def test_声音克隆_500_映射为可重试(tmp_path: Path) -> None:
    sample = _sample(tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    with pytest.raises(TtsUpstreamError) as raised:
        await _synthesizer(handler).clone_voice(
            VoiceCloneRequest(audio_path=str(sample), voice_id=VOICE_ID)
        )
    error = raised.value
    assert error.upstream_status == 500
    assert error.retryable is True


async def test_连接失败_可重试(tmp_path: Path) -> None:
    sample = _sample(tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with pytest.raises(TtsUpstreamError) as raised:
        await _synthesizer(handler).clone_voice(
            VoiceCloneRequest(audio_path=str(sample), voice_id=VOICE_ID)
        )
    error = raised.value
    assert error.upstream_status is None
    assert error.stage == STAGE_CLOUD_REQUEST
    assert error.retryable is True


async def test_读超时_不可重试(tmp_path: Path) -> None:
    sample = _sample(tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("read timeout", request=request)

    with pytest.raises(TtsUpstreamError) as raised:
        await _synthesizer(handler).clone_voice(
            VoiceCloneRequest(audio_path=str(sample), voice_id=VOICE_ID)
        )
    error = raised.value
    assert error.upstream_status is None
    assert error.stage == STAGE_CLOUD_REQUEST
    assert error.retryable is False


async def test_回执不是JSON_归parse且不带原始文本(tmp_path: Path) -> None:
    sample = _sample(tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=f"<html>{SECRET_IN_MESSAGE}</html>")

    with pytest.raises(TtsUpstreamError) as raised:
        await _synthesizer(handler).clone_voice(
            VoiceCloneRequest(audio_path=str(sample), voice_id=VOICE_ID)
        )
    error = raised.value
    assert error.stage == STAGE_PARSE
    assert error.upstream_status == 200
    assert SECRET_IN_MESSAGE not in str(error)


async def test_日志里不出现key(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """日志与错误消息里不出现 key（异常消息里也不许）。"""
    sample = _sample(tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={"base_resp": {"status_code": 1004, "status_msg": "bad key"}},
        )

    caplog.set_level(logging.DEBUG)
    with pytest.raises(TtsUpstreamError):
        await _synthesizer(handler).clone_voice(
            VoiceCloneRequest(audio_path=str(sample), voice_id=VOICE_ID)
        )
    assert KEY not in caplog.text
    assert SECRET_IN_MESSAGE not in caplog.text


# ── 文件删除（官方 `/v1/files/delete`；暂不接线到路由）──────────────


async def test_删除文件_请求形状与回体() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "file_id": FILE_ID,
                "base_resp": {"status_code": 0, "status_msg": "success"},
            },
        )

    deleted = await _synthesizer(handler).delete_file(
        FILE_ID, purpose=PLATFORM_UPLOAD_PURPOSE_PROMPT_AUDIO
    )

    request = seen[0]
    assert request.method == "POST"
    assert str(request.url) == f"{BASE}/v1/files/delete"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert _json_body(request) == {
        "file_id": FILE_ID,
        "purpose": PLATFORM_UPLOAD_PURPOSE_PROMPT_AUDIO,
    }
    assert deleted == FILE_ID


async def test_删除文件_应用级错误按官方码表映射() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"base_resp": {"status_code": 2048, "status_msg": ""}},
        )

    with pytest.raises(TtsUpstreamError) as raised:
        await _synthesizer(handler).delete_file(
            FILE_ID, purpose=PLATFORM_UPLOAD_PURPOSE_PROMPT_AUDIO
        )

    error = raised.value
    assert error.upstream_code == "2048"
    assert error.retryable is False
    assert "语音克隆提示音频太长" in str(error)


async def test_删除文件_域内闸() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("请求不合法时不该出网")

    synthesizer = _synthesizer(handler)
    for bad_file_id in (0, -1, True):  # bool 是 int 子类，也必须挡
        with pytest.raises(TtsBadRequestError):
            await synthesizer.delete_file(
                bad_file_id, purpose=PLATFORM_UPLOAD_PURPOSE_VOICE_CLONE
            )
    with pytest.raises(TtsBadRequestError) as raised:
        await synthesizer.delete_file(FILE_ID, purpose="not-a-purpose")
    assert "unsupported file purpose" in str(raised.value)


# ── 官方错误码表：可重试性按码走，2061 表外不可重试 ────────────────────


async def _clone_error_with_code(code: int, tmp_path: Path) -> TtsUpstreamError:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == PLATFORM_FILES_UPLOAD_PATH:
            return _upload_reply()
        return httpx.Response(
            200, json={"base_resp": {"status_code": code, "status_msg": ""}}
        )

    sample = _sample(tmp_path)
    synthesizer = _synthesizer(handler)
    with pytest.raises(TtsUpstreamError) as raised:
        await synthesizer.clone_voice(
            VoiceCloneRequest(audio_path=str(sample), voice_id=VOICE_ID)
        )
    return raised.value


async def test_错误码表_2056可重试_2038不可重试_2061表外不可重试(
    tmp_path: Path,
) -> None:
    error = await _clone_error_with_code(2056, tmp_path)
    assert error.upstream_code == "2056"
    assert error.retryable is True
    assert "超出 M Plan 资源限制" in str(error)

    error = await _clone_error_with_code(2038, tmp_path)
    assert error.upstream_code == "2038"
    assert error.retryable is False
    assert "用户语音克隆功能被禁用" in str(error)

    # 2061 不在官方表里：保留码、按不可重试处理，不编一个官方含义。
    error = await _clone_error_with_code(2061, tmp_path)
    assert error.upstream_code == "2061"
    assert error.retryable is False
    assert "2061" in str(error)


# ── 选轨：云轨只有平台适配器 ───────────────────────────────────────────


def test_云轨走平台适配器(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_TTS_PROVIDER, TRACK_CLOUD)
    assert type(resolve_tts_synthesizer()).__name__ == "PlatformTtsSynthesizer"


# ── 客户端生命周期 ─────────────────────────────────────────────────────


async def test_注入的客户端不归我关() -> None:
    injected = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200))
    )
    synthesizer = PlatformTtsSynthesizer(base_url=BASE, api_key="k", http=injected)
    await synthesizer.aclose()
    assert injected.is_closed is False
    await injected.aclose()
