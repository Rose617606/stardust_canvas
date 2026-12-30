r"""配音五条的线上契约（E-①⑧⑨⑩⑪，2026-10-03）。

| 路由 | 状态码 | 回体 |
|---|---|---|
| `POST /api/generate/speech/submit` | **201** | `{ok, task_id, status:"processing", media_type}` |
| `POST /api/generate/speech` | **201** | `{ok, path, duration, subtitle_path?}` |
| `GET /api/speech/voices` | **200** | **裸数组** |
| `POST /api/speech/voice_clone` | **201** | `{voice_id, demo_audio, input_sensitive_type}` |
| `POST /api/speech/voice_design` | **201** | `{voice_id, trial_audio_url}` |

两条语音口的请求体＝九个公共键 ＋ 三个路径数组，**无 `count`**——speech 支不做批量形状拒绝。

## 两个"轨键"的区别（本文件同时钉住它）

- 语音两条：**体里的 `backend`**；`minimax_tts` → 云轨、`local` → 本地轨
  （**表内容我方自定**）。**两条口不是一个面**（#35）：**提交口** 400 `UNKNOWN_BACKEND`／
  **同步口** **201** ＋ `Backend "X" not registered` ＋ 小写 `client_error`。
  两条各有一条用例钉住。
- 音色三条：**env `TTS_PROVIDER`**（无轨键 ⇒ 我方自定）。

## 夹具

`create_app` 起真 app（两个 router 都由 `app.py` 注册，本文件**不再 include_router**）；
两个适配器的出网方法在用例里换成**替身**（本仓红线：测试不连网）。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from canvas import tts_cloud_platform, tts_local
from canvas.media_asset_record import MEDIA_EDIT_OUTPUT_SUBDIR
from canvas.tts_synthesizer import (
    ENV_TTS_PROVIDER,
    STAGE_CLOUD_REQUEST,
    STAGE_CLOUD_RESPONSE,
    STAGE_LOCAL_HTTP,
    STAGE_PARSE,
    TtsBadRequestError,
    TtsNotConfiguredError,
    TtsRequest,
    TtsResult,
    TtsTrackUnsupportedError,
    TtsUpstreamError,
    VoiceCloneResult,
    VoiceDesignResult,
    speech_backend_track,
)
from server.app import create_app
from server.routers.generation import (
    SPEECH_INVALID_CODE,
    SPEECH_TRACK_UNSUPPORTED_CODE,
    SPEECH_UNAVAILABLE_CODE,
    SPEECH_UPSTREAM_AUTH_CODE,
    SPEECH_UPSTREAM_AUTH_MESSAGE,
    SPEECH_UPSTREAM_REJECTED_CODE,
    speech_error_response,
)

SPEECH_SYNC_URL = "/api/generate/speech"
SPEECH_SUBMIT_URL = "/api/generate/speech/submit"
VOICES_URL = "/api/speech/voices"
VOICE_CLONE_URL = "/api/speech/voice_clone"
VOICE_DESIGN_URL = "/api/speech/voice_design"

CLEAN_SPEECH_BODY: dict[str, Any] = {
    "backend": "local",
    "prompt": "你好世界",
    "filename": "speech.mp3",
}


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    app = create_app(tmp_path / "speech-canvas.json")
    with TestClient(app) as test_client:
        yield test_client


class TrackRecorder:
    """两个轨的替身：记录"谁被调到"＋收到的 `TtsRequest`。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    # ── 本地轨 ──
    async def local_synthesize(self, request: TtsRequest) -> TtsResult:
        self.calls.append(("local", request))
        Path(request.output_path).write_bytes(b"LOCAL-AUDIO")
        return TtsResult(audio_path=request.output_path, duration=1.25)

    # ── 云轨 ──
    async def cloud_synthesize(self, request: TtsRequest) -> TtsResult:
        self.calls.append(("cloud", request))
        Path(request.output_path).write_bytes(b"CLOUD-AUDIO")
        return TtsResult(
            audio_path=request.output_path,
            duration=2.5,
            subtitle_path=request.subtitle_path,
        )

    async def cloud_synthesize_no_subtitle(self, request: TtsRequest) -> TtsResult:
        self.calls.append(("cloud", request))
        Path(request.output_path).write_bytes(b"CLOUD-AUDIO")
        return TtsResult(audio_path=request.output_path, duration=2.5)


@pytest.fixture
def tracks(monkeypatch: pytest.MonkeyPatch) -> TrackRecorder:
    # 本夹具的替身打在**平台适配器**上（`TTS_PROVIDER=cloud` ⇒ 平台）。
    recorder = TrackRecorder()
    monkeypatch.setattr(tts_local.LocalTtsSynthesizer, "synthesize", recorder.local_synthesize)
    monkeypatch.setattr(
        tts_cloud_platform.PlatformTtsSynthesizer,
        "synthesize",
        recorder.cloud_synthesize,
    )
    return recorder


# ── E-⑨ 同步口 ────────────────────────────────────────────────────────


def test_同步口_本地轨_201与回体键序(
    client: TestClient, tracks: TrackRecorder, tmp_path: Path
) -> None:
    response = client.post(SPEECH_SYNC_URL, json=CLEAN_SPEECH_BODY)

    assert response.status_code == 201
    body = response.json()
    assert list(body) == ["ok", "path", "duration", "backend_used"]
    assert body["ok"] is True
    assert body["duration"] == 1.25
    assert body["backend_used"] == "local"
    # 落点在**工作区里**（相对路径回出网体），盘上真有那个字节
    assert body["path"].startswith("output_files/")
    assert tracks.calls[0][0] == "local"
    landed = Path(client.app.state.canvas_service.workspace_dir) / body["path"]
    assert landed.read_bytes() == b"LOCAL-AUDIO"


def test_同步口_云轨_换到了另一条轨并带subtitle(
    client: TestClient, tracks: TrackRecorder
) -> None:
    """`backend: minimax_tts` ⇒ 走**云轨**（该后端名映射到云实现），且 `subtitle_path` 出现在回体。"""
    response = client.post(
        SPEECH_SYNC_URL,
        json={**CLEAN_SPEECH_BODY, "backend": "minimax_tts"},
    )
    assert response.status_code == 201
    body = response.json()
    assert list(body) == ["ok", "path", "duration", "subtitle_path", "backend_used"]
    assert [name for name, _ in tracks.calls] == ["cloud"]
    assert body["subtitle_path"].endswith("_subtitle.json")
    assert body["backend_used"] == "minimax_tts"


# ── P-49：`backend:"auto"` ＝ 按 env 选轨（绝不跨轨回退）────────────────


def test_同步口_auto_按env选轨到本地(
    client: TestClient, tracks: TrackRecorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`auto` 是保留字：解析为当前 `TTS_PROVIDER`（缺省本地），回体带实际后端名。"""
    monkeypatch.delenv(ENV_TTS_PROVIDER, raising=False)
    response = client.post(
        SPEECH_SYNC_URL, json={**CLEAN_SPEECH_BODY, "backend": "auto"}
    )

    assert response.status_code == 201
    body = response.json()
    assert body["ok"] is True
    assert body["path"].startswith("output_files/")
    assert body["duration"] == 1.25
    assert body["backend_used"] == "local"
    assert [name for name, _ in tracks.calls] == ["local"]


def test_同步口_auto_配到云且没凭据_响亮失败不回退本地(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """配置轨不可用 ⇒ **500 响亮失败**；不许悄悄回退到本地轨。"""
    local_calls: list[TtsRequest] = []

    async def local_synthesize(self: Any, request: TtsRequest) -> TtsResult:
        local_calls.append(request)
        raise AssertionError("配置的是云轨，不该回退到本地")

    monkeypatch.setattr(
        tts_local.LocalTtsSynthesizer, "synthesize", local_synthesize
    )
    monkeypatch.setenv(ENV_TTS_PROVIDER, "cloud")
    monkeypatch.delenv("MINIMAX_CLOUD_BASE_URL", raising=False)
    monkeypatch.delenv("MINIMAX_API_KEY", raising=False)

    response = client.post(
        SPEECH_SYNC_URL, json={**CLEAN_SPEECH_BODY, "backend": "auto"}
    )

    assert response.status_code == 500
    assert response.json()["code"] == "SPEECH_UNAVAILABLE"
    assert local_calls == []


def test_同步口_auto_env不认识_500且消息含两条轨名(
    client: TestClient, tracks: TrackRecorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """未知 env ⇒ 500 `SPEECH_UNAVAILABLE`，那句话要带上能配的两个值。"""
    monkeypatch.setenv(ENV_TTS_PROVIDER, "foo")
    response = client.post(
        SPEECH_SYNC_URL, json={**CLEAN_SPEECH_BODY, "backend": "auto"}
    )

    assert response.status_code == 500
    body = response.json()
    assert body["code"] == "SPEECH_UNAVAILABLE"
    assert "local" in body["message"]
    assert "cloud" in body["message"]
    assert tracks.calls == []


def test_同步口_显式轨不读env(
    client: TestClient, tracks: TrackRecorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """只有 `auto` 读 env；显式 `local`（与 `minimax_tts`）的行为一个字不变。"""
    monkeypatch.setenv(ENV_TTS_PROVIDER, "foo")
    response = client.post(SPEECH_SYNC_URL, json=CLEAN_SPEECH_BODY)

    assert response.status_code == 201
    assert response.json()["backend_used"] == "local"
    assert [name for name, _ in tracks.calls] == ["local"]


def test_同步口_params逐格透传() -> None:
    """`params` 的解析在**路由层**做完后交给适配器。"""
    from server.routers.generation import _build_tts_request

    request = _build_tts_request(
        {
            "backend": "local",
            "model_id": "speech-2.8-turbo",
            "prompt": "文本",
            "filename": "a.mp3",
            "params": {
                "voice_id": "voice-x",
                "speed": "1.2",
                "emotion": "happy",
                "vol": "2",
                "pitch": "",
                "language_boost": "zh",
                "pronunciation_dict": '{"你好": "ni hao"}',
                "voice_modify": "不是 JSON",
            },
        },
        output_path="C:/ws/a.mp3",
        subtitle_path=None,
    )

    assert request.model == "speech-2.8-turbo"
    assert request.text == "文本"
    assert request.voice_id == "voice-x"
    assert request.speed == 1.2
    assert request.emotion == "happy"
    assert request.vol == 2.0
    assert request.pitch is None  # 空串 ⇒ **不带**
    assert request.language_boost == "zh"
    assert request.pronunciation_dict == {"你好": "ni hao"}
    assert request.voice_modify is None  # parse 失败只 warn 丢掉


def test_同步口_缺省值照缺省() -> None:
    """`params` 缺省：`voice_id` ⇒ `Friendly_Person`、`model` ⇒ `speech-2.8-hd`、
    `speed` ⇒ `1`、`language_boost` ⇒ `auto`。"""
    from server.routers.generation import _build_tts_request

    request = _build_tts_request(
        {"backend": "local", "prompt": "文本", "filename": "a.mp3"},
        output_path="C:/ws/a.mp3",
        subtitle_path=None,
    )
    assert request.voice_id == "Friendly_Person"
    assert request.model == "speech-2.8-hd"
    assert request.speed == 1.0
    assert request.language_boost == "auto"
    assert request.subtitle_enable is True


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({}, "backend should not be empty"),
        ({"backend": "local"}, "prompt should not be empty"),
        ({"backend": "local", "prompt": "x"}, "filename should not be empty"),
        ({"backend": 5, "prompt": "x", "filename": "a.mp3"}, "backend must be a string"),
        (
            {"backend": "local", "prompt": "x", "filename": "a.mp3", "params": []},
            "params must be an object",
        ),
        (
            {"backend": "local", "prompt": "x", "filename": "a.mp3", "model_id": 5},
            "model_id must be a string",
        ),
        (
            {
                "backend": "local",
                "prompt": "x",
                "filename": "a.mp3",
                "audio_paths": "not-array",
            },
            "audio_paths must be an array",
        ),
        (
            {
                "backend": "local",
                "prompt": "x",
                "filename": "a.mp3",
                "audio_paths": [1],
            },
            "each value in audio_paths must be a string",
        ),
        (
            {"backend": "local", "prompt": "x", "filename": "a.mp3", "foo": 1},
            "property foo should not exist",
        ),
    ],
)
def test_同步口_形状闸(
    client: TestClient, payload: dict[str, Any], message: str
) -> None:
    response = client.post(SPEECH_SYNC_URL, json=payload)
    assert response.status_code == 400
    assert response.json() == {"code": "INVALID_REQUEST", "message": message}


def test_同步口_未知后端_201那句固定体(client: TestClient, tracks: TrackRecorder) -> None:
    """★ **两条口的未知后端不是一个错误面**：

    - **同步口**（本条）：**201**（POST 默认）＋
      `{ok:false, error:'Backend "X" not registered', error_code:"client_error"}`；
      码是**小写 `client_error`**，**不是** 400。
    - 提交口（下一条）：**400** ＋ `UNKNOWN_BACKEND`。
    """
    response = client.post(
        SPEECH_SYNC_URL, json={**CLEAN_SPEECH_BODY, "backend": "nope"}
    )
    assert response.status_code == 201
    assert response.json() == {
        "ok": False,
        "error": 'Backend "nope" not registered',
        "error_code": "client_error",
    }
    assert tracks.calls == []


def test_同步口_云未配置_500响亮(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MINIMAX_CLOUD_BASE_URL", raising=False)
    monkeypatch.delenv("MINIMAX_API_KEY", raising=False)
    response = client.post(
        SPEECH_SYNC_URL, json={**CLEAN_SPEECH_BODY, "backend": "minimax_tts"}
    )
    assert response.status_code == 500
    body = response.json()
    assert body["code"] == "SPEECH_UNAVAILABLE"
    assert "MINIMAX_CLOUD_BASE_URL" in body["message"]


# ── E-① 提交口 ────────────────────────────────────────────────────────


def test_提交口_201与回体键序(client: TestClient, tracks: TrackRecorder) -> None:
    response = client.post(SPEECH_SUBMIT_URL, json=CLEAN_SPEECH_BODY)

    assert response.status_code == 201
    body = response.json()
    assert list(body) == ["ok", "task_id", "status", "media_type", "backend_used"]
    assert body["ok"] is True
    assert isinstance(body["task_id"], str) and body["task_id"]
    assert body["status"] == "processing"
    assert body["media_type"] == "speech"
    assert body["backend_used"] == "local"


def test_提交口_auto_按env选轨(
    client: TestClient, tracks: TrackRecorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """提交口的保留字 `auto` 与同步口同一套解析；回体同样是**实际生效**的后端名。"""
    monkeypatch.delenv(ENV_TTS_PROVIDER, raising=False)
    response = client.post(
        SPEECH_SUBMIT_URL, json={**CLEAN_SPEECH_BODY, "backend": "auto"}
    )

    assert response.status_code == 201
    assert response.json()["backend_used"] == "local"


def test_提交口_auto_env不认识_500(
    client: TestClient, tracks: TrackRecorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """未知 env ⇒ 500 `SPEECH_UNAVAILABLE`（在回 `task_id` 之前就响亮失败）。"""
    monkeypatch.setenv(ENV_TTS_PROVIDER, "foo")
    response = client.post(
        SPEECH_SUBMIT_URL, json={**CLEAN_SPEECH_BODY, "backend": "auto"}
    )

    assert response.status_code == 500
    body = response.json()
    assert body["code"] == "SPEECH_UNAVAILABLE"
    assert "local" in body["message"]
    assert "cloud" in body["message"]


def test_提交口_后台真把音频落了盘(
    client: TestClient, tracks: TrackRecorder
) -> None:
    response = client.post(SPEECH_SUBMIT_URL, json=CLEAN_SPEECH_BODY)
    assert response.status_code == 201
    workspace = Path(client.app.state.canvas_service.workspace_dir)
    deadline = time.monotonic() + 3.0
    landed: list[Path] = []
    while time.monotonic() < deadline:
        landed = [
            path
            for path in (workspace / "output_files").rglob("speech.*")
            if path.read_bytes() == b"LOCAL-AUDIO"
        ]
        if landed:
            break
        time.sleep(0.05)
    assert landed, "后台合成任务没把音频落到工作区"


def test_提交口_未知后端_400原句(client: TestClient, tracks: TrackRecorder) -> None:
    response = client.post(
        SPEECH_SUBMIT_URL, json={**CLEAN_SPEECH_BODY, "backend": "nope"}
    )
    assert response.status_code == 400
    assert response.json()["error_code"] == "UNKNOWN_BACKEND"


def test_未知后端_seedaudio_轨表不认且两口各回各的面(
    client: TestClient, tracks: TrackRecorder
) -> None:
    """P-58：服务端轨表**保持无 seedaudio**；两条口各按自己的未知后端面回。

    - 轨表：`speech_backend_track("seedaudio") is None`（本包不落地这条轨）；
    - 同步口：201 ＋ `Backend "seedaudio" not registered` ＋ 小写 `client_error`；
    - 提交口：400 ＋ `未知的后端：seedaudio` ＋ `UNKNOWN_BACKEND`。
    """
    assert speech_backend_track("seedaudio") is None

    sync = client.post(
        SPEECH_SYNC_URL, json={**CLEAN_SPEECH_BODY, "backend": "seedaudio"}
    )
    assert sync.status_code == 201
    assert sync.json() == {
        "ok": False,
        "error": 'Backend "seedaudio" not registered',
        "error_code": "client_error",
    }

    submit = client.post(
        SPEECH_SUBMIT_URL, json={**CLEAN_SPEECH_BODY, "backend": "seedaudio"}
    )
    assert submit.status_code == 400
    assert submit.json() == {
        "ok": False,
        "error": "未知的后端：seedaudio",
        "error_code": "UNKNOWN_BACKEND",
    }
    assert tracks.calls == []


def test_提交口_非异步轨_409原句(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """后端不支持异步 ⇔ 409。

    我方两条轨都 `async_capable=True` ⇒ 这一格**只在替身下可达**（闸留着，
    将来某条轨只做同步时它就在）。
    """

    class SyncOnly:
        name = "local"
        async_capable = False

    # 换的是**路由模块**里那一个名字（`server.routers.generation` 是 `from … import`
    # 进来的，改被导入方模块的属性对已经绑好的名字无效）。
    monkeypatch.setattr(
        "server.routers.generation.resolve_tts_synthesizer",
        lambda provider=None: SyncOnly(),
    )
    response = client.post(SPEECH_SUBMIT_URL, json=CLEAN_SPEECH_BODY)
    assert response.status_code == 409
    assert response.json() == {
        "ok": False,
        "error": "后端 local 未实现异步提交/查询",
        "error_code": "BACKEND_NOT_ASYNC_CAPABLE",
    }


def test_提交口_云未配置_500响亮(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MINIMAX_CLOUD_BASE_URL", raising=False)
    monkeypatch.delenv("MINIMAX_API_KEY", raising=False)
    response = client.post(
        SPEECH_SUBMIT_URL, json={**CLEAN_SPEECH_BODY, "backend": "minimax_tts"}
    )
    assert response.status_code == 500
    assert response.json()["code"] == "SPEECH_UNAVAILABLE"


# ── E-⑧ 音色库 ────────────────────────────────────────────────────────

LOCAL_VOICES: list[dict[str, Any]] = [
    {
        "voice_id": "Microsoft Huihui Desktop",
        "name": "Microsoft Huihui Desktop",
        "language": "zh-CN",
        "gender": "Female",
    }
]
CLOUD_VOICES: list[dict[str, Any]] = [{"voice_id": "Friendly_Person", "name": "云音色"}]


@pytest.fixture
def voice_tracks(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[str]]:
    # 同 `tracks`：三条音色口的替身也在平台适配器上。
    calls: dict[str, list[str]] = {"local": [], "cloud": [], "clone": [], "design": []}

    async def local_list(self: Any) -> tuple[Any, ...]:
        calls["local"].append("list_voices")
        return tuple(LOCAL_VOICES)

    async def cloud_list(self: Any) -> tuple[Any, ...]:
        calls["cloud"].append("list_voices")
        return tuple(CLOUD_VOICES)

    async def cloud_clone(self: Any, request: Any) -> VoiceCloneResult:
        calls["clone"].append(request.voice_id)
        return VoiceCloneResult(
            voice_id=request.voice_id, demo_audio="https://cdn.example/demo.mp3", input_sensitive_type=0
        )

    async def cloud_design(self: Any, request: Any) -> VoiceDesignResult:
        calls["design"].append(request.prompt)
        return VoiceDesignResult(voice_id="v-9", trial_audio_url="https://cdn.example/t.wav")

    monkeypatch.setattr(tts_local.LocalTtsSynthesizer, "list_voices", local_list)
    monkeypatch.setattr(
        tts_cloud_platform.PlatformTtsSynthesizer, "list_voices", cloud_list
    )
    monkeypatch.setattr(
        tts_cloud_platform.PlatformTtsSynthesizer, "clone_voice", cloud_clone
    )
    monkeypatch.setattr(
        tts_cloud_platform.PlatformTtsSynthesizer, "design_voice", cloud_design
    )
    return calls


def test_音色库_本地轨_200裸数组(
    client: TestClient, voice_tracks: dict[str, list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(ENV_TTS_PROVIDER, raising=False)
    response = client.get(VOICES_URL)
    assert response.status_code == 200
    assert response.json() == LOCAL_VOICES
    assert voice_tracks["local"] == ["list_voices"]


def test_音色库_切到云轨(
    client: TestClient, voice_tracks: dict[str, list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """音色三条 DTO **无轨键** ⇒ 选轨走 env `TTS_PROVIDER`（**我方自定**）。"""
    monkeypatch.setenv(ENV_TTS_PROVIDER, "cloud")
    response = client.get(VOICES_URL)
    assert response.status_code == 200
    assert response.json() == CLOUD_VOICES
    assert voice_tracks["cloud"] == ["list_voices"]
    assert voice_tracks["local"] == []


def test_音色库_轨名不认识_500响亮(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_TTS_PROVIDER, "indextts")
    response = client.get(VOICES_URL)
    assert response.status_code == 500
    body = response.json()
    assert body["code"] == "SPEECH_UNAVAILABLE"
    assert "indextts" in body["message"]


# ── E-⑩ 音色克隆 ──────────────────────────────────────────────────────


def test_声音克隆_本地轨_501明确不支持(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv(ENV_TTS_PROVIDER, raising=False)
    sample = tmp_path / "s.wav"
    sample.write_bytes(b"RIFF")
    response = client.post(VOICE_CLONE_URL, json={"audio_path": str(sample)})
    assert response.status_code == 501
    body = response.json()
    assert body["code"] == "SPEECH_TRACK_UNSUPPORTED"
    assert "音色克隆" in body["message"]


def test_声音克隆_云轨_201与三键(
    client: TestClient, voice_tracks: dict[str, list[str]], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(ENV_TTS_PROVIDER, "cloud")
    sample = tmp_path / "s.wav"
    sample.write_bytes(b"RIFF")
    response = client.post(
        VOICE_CLONE_URL,
        json={"audio_path": str(sample), "demo_text": "试听", "demo_model": "speech-2.8-hd"},
    )
    assert response.status_code == 201
    body = response.json()
    assert list(body) == ["voice_id", "demo_audio", "input_sensitive_type"]
    assert body["voice_id"].startswith("hub_")
    assert voice_tracks["clone"] == [body["voice_id"]]
    assert body["demo_audio"] == "https://cdn.example/demo.mp3"
    assert body["input_sensitive_type"] == 0


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({}, "audio_path should not be empty"),
        ({"audio_path": 5}, "audio_path must be a string"),
        ({"audio_path": "a.wav", "demo_model": 5}, "demo_model must be a string"),
        (
            {"audio_path": "a.wav", "aigc_watermark": "yes"},
            "aigc_watermark must be a boolean value",
        ),
        ({"audio_path": "a.wav", "foo": 1}, "property foo should not exist"),
    ],
)
def test_声音克隆_形状闸(client: TestClient, payload: dict[str, Any], message: str) -> None:
    response = client.post(VOICE_CLONE_URL, json=payload)
    assert response.status_code == 400
    assert response.json() == {"code": "INVALID_REQUEST", "message": message}


def test_声音克隆_demo_text无demo_model_400原句(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`demo_text` 给了就必须带 `demo_model` ⇒ 400 `SPEECH_INVALID` 与固定消息。"""
    monkeypatch.setenv(ENV_TTS_PROVIDER, "cloud")
    sample = tmp_path / "s.wav"
    sample.write_bytes(b"RIFF")
    response = client.post(
        VOICE_CLONE_URL, json={"audio_path": str(sample), "demo_text": "只看不听"}
    )
    assert response.status_code == 400
    assert response.json() == {
        "code": "SPEECH_INVALID",
        "message": "demo_model is required when demo_text is provided",
    }


def test_声音克隆_云未配置_500响亮(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(ENV_TTS_PROVIDER, "cloud")
    monkeypatch.delenv("MINIMAX_CLOUD_BASE_URL", raising=False)
    monkeypatch.delenv("MINIMAX_API_KEY", raising=False)
    sample = tmp_path / "s.wav"
    sample.write_bytes(b"RIFF")
    response = client.post(VOICE_CLONE_URL, json={"audio_path": str(sample)})
    assert response.status_code == 500
    assert response.json()["code"] == "SPEECH_UNAVAILABLE"


# ── E-⑪ 音色设计 ──────────────────────────────────────────────────────


def test_设计_本地轨_501明确不支持(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(ENV_TTS_PROVIDER, raising=False)
    response = client.post(VOICE_DESIGN_URL, json={"prompt": "低沉男声", "preview_text": "你好"})
    assert response.status_code == 501
    assert response.json()["code"] == "SPEECH_TRACK_UNSUPPORTED"
    assert "音色设计" in response.json()["message"]


def test_设计_云轨_201与两键(
    client: TestClient, voice_tracks: dict[str, list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_TTS_PROVIDER, "cloud")
    response = client.post(
        VOICE_DESIGN_URL, json={"prompt": "低沉男声", "preview_text": "你好", "source_node_id": "n1"}
    )
    assert response.status_code == 201
    assert response.json() == {"voice_id": "v-9", "trial_audio_url": "https://cdn.example/t.wav"}
    assert voice_tracks["design"] == ["低沉男声"]


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({}, "prompt should not be empty"),
        # ★ `preview_text` 的校验执行序是 **MaxLength → IsNotEmpty → IsString**
        # （装饰器倒序注册）⇒ 缺键**先报** MaxLength 那句。
        (
            {"prompt": "x"},
            "preview_text must be shorter than or equal to 500 characters",
        ),
        (
            {"prompt": "x", "preview_text": 5},
            "preview_text must be shorter than or equal to 500 characters",
        ),
        (
            {"prompt": "x", "preview_text": ""},
            "preview_text should not be empty",
        ),
        (
            {"prompt": "x", "preview_text": "字" * 501},
            "preview_text must be shorter than or equal to 500 characters",
        ),
        (
            {"prompt": "x", "preview_text": "你好", "source_node_id": 5},
            "source_node_id must be a string",
        ),
        ({"prompt": "x", "preview_text": "你好", "foo": 1}, "property foo should not exist"),
    ],
)
def test_设计_形状闸(client: TestClient, payload: dict[str, Any], message: str) -> None:
    response = client.post(VOICE_DESIGN_URL, json=payload)
    assert response.status_code == 400
    assert response.json() == {"code": "INVALID_REQUEST", "message": message}


# ── P2 b4（2026-10-11）：501 之前预占位的 0 字节件必须失败即清 ─────────────


def test_声音克隆_501不留空占位(client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """★ b4（声音克隆那格）：路由在调适配器**之前**先 `generate_output_path`
    抢名（`O_CREAT｜O_EXCL` ⇒ 先落一个 0 字节占位件）；本地轨随后 501 ⇒ 占位件
    不许留在 `output_files/media_edit/`。失败即清。"""
    monkeypatch.delenv(ENV_TTS_PROVIDER, raising=False)
    sample = tmp_path / "s.mp3"
    sample.write_bytes(b"RIFF")
    response = client.post(VOICE_CLONE_URL, json={"audio_path": str(sample)})
    assert response.status_code == 501
    leftovers = sorted(p.name for p in (tmp_path / MEDIA_EDIT_OUTPUT_SUBDIR).glob("*"))
    assert leftovers == [], f"501 路径留了空占位：{leftovers}"


def test_设计_501不留空占位(client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """★ b4（设计那格，同一根因）：501 后不许留 0 字节占位件。"""
    monkeypatch.delenv(ENV_TTS_PROVIDER, raising=False)
    response = client.post(VOICE_DESIGN_URL, json={"prompt": "低沉男声", "preview_text": "你好"})
    assert response.status_code == 501
    leftovers = sorted(p.name for p in (tmp_path / MEDIA_EDIT_OUTPUT_SUBDIR).glob("*"))
    assert leftovers == [], f"501 路径留了空占位：{leftovers}"


# ── P-57：上游错误单点映射（五条路由共用 `speech_error_response`）────────


def _error_body(error: BaseException) -> tuple[int, dict[str, Any]]:
    response = speech_error_response(error, context="p57-test")
    return response.status_code, json.loads(bytes(response.body).decode("utf-8"))


def test_上游映射_本地4xx回400而非500() -> None:
    status_code, body = _error_body(
        TtsUpstreamError(
            "本地 TTS 服务回 400：bad voice",
            status_code=400,
            upstream_status=400,
            stage=STAGE_LOCAL_HTTP,
            upstream_message="bad voice",
        )
    )
    assert status_code == 400
    assert list(body) == ["code", "message", "retryable", "upstream_status"]
    assert body == {
        "code": SPEECH_INVALID_CODE,
        "message": "bad voice",
        "retryable": False,
        "upstream_status": 400,
    }


def test_上游映射_云端401回502固定鉴权句且不带上游消息() -> None:
    status_code, body = _error_body(
        TtsUpstreamError(
            "cloud auth failed",
            status_code=401,
            upstream_status=401,
            upstream_code="1004",
            stage=STAGE_CLOUD_RESPONSE,
            upstream_message="invalid api key sk-secret",
        )
    )
    assert status_code == 502
    assert list(body) == [
        "code",
        "message",
        "retryable",
        "upstream_status",
        "upstream_code",
    ]
    assert body == {
        "code": SPEECH_UPSTREAM_AUTH_CODE,
        "message": SPEECH_UPSTREAM_AUTH_MESSAGE,
        "retryable": False,
        "upstream_status": 401,
        "upstream_code": "1004",
    }
    assert "invalid api key" not in body["message"]


def test_上游映射_云端403同401() -> None:
    status_code, body = _error_body(
        TtsUpstreamError(
            "forbidden",
            status_code=403,
            upstream_status=403,
            stage=STAGE_CLOUD_RESPONSE,
            upstream_message="forbidden detail",
        )
    )
    assert status_code == 502
    assert body["code"] == SPEECH_UPSTREAM_AUTH_CODE
    assert body["message"] == SPEECH_UPSTREAM_AUTH_MESSAGE
    assert body["retryable"] is False


def test_上游映射_云端200加2061回502拒绝() -> None:
    status_code, body = _error_body(
        TtsUpstreamError(
            "API error (code=2061)",
            upstream_status=200,
            upstream_code="2061",
            retryable=False,
            stage=STAGE_CLOUD_RESPONSE,
            upstream_message="sensitive content",
        )
    )
    assert status_code == 502
    assert body == {
        "code": SPEECH_UPSTREAM_REJECTED_CODE,
        "message": "sensitive content",
        "retryable": False,
        "upstream_status": 200,
        "upstream_code": "2061",
    }


@pytest.mark.parametrize("upstream_status", [429, 500, 502, 503, 599])
def test_上游映射_429与5xx回503可重试(upstream_status: int) -> None:
    status_code, body = _error_body(
        TtsUpstreamError(
            "upstream busy",
            status_code=upstream_status,
            upstream_status=upstream_status,
            stage=STAGE_CLOUD_RESPONSE,
            upstream_message="busy",
        )
    )
    assert status_code == 503
    assert body["code"] == SPEECH_UNAVAILABLE_CODE
    assert body["retryable"] is True
    assert body["upstream_status"] == upstream_status


def test_上游映射_连接失败503可重试() -> None:
    status_code, body = _error_body(
        TtsUpstreamError(
            "connect failed",
            status_code=502,
            retryable=True,
            stage=STAGE_CLOUD_REQUEST,
        )
    )
    assert status_code == 503
    assert body["code"] == SPEECH_UNAVAILABLE_CODE
    assert body["retryable"] is True
    # 传输层没有 HTTP 状态：缺省不写 null。
    assert list(body) == ["code", "message", "retryable"]


def test_上游映射_读超时503不可重试() -> None:
    status_code, body = _error_body(
        TtsUpstreamError(
            "read timeout",
            status_code=502,
            retryable=False,
            stage=STAGE_CLOUD_REQUEST,
        )
    )
    assert status_code == 503
    assert body["code"] == SPEECH_UNAVAILABLE_CODE
    assert body["retryable"] is False


@pytest.mark.parametrize("upstream_status", [400, 422])
def test_上游映射_云端参数类4xx回400(upstream_status: int) -> None:
    status_code, body = _error_body(
        TtsUpstreamError(
            "bad params",
            status_code=upstream_status,
            upstream_status=upstream_status,
            stage=STAGE_CLOUD_RESPONSE,
            upstream_message="bad params",
        )
    )
    assert status_code == 400
    assert body["code"] == SPEECH_INVALID_CODE
    assert body["retryable"] is False


@pytest.mark.parametrize("upstream_status", [404, 409, 418])
def test_上游映射_云端其它4xx回502(upstream_status: int) -> None:
    status_code, body = _error_body(
        TtsUpstreamError(
            "upstream rejected",
            status_code=upstream_status,
            upstream_status=upstream_status,
            stage=STAGE_CLOUD_RESPONSE,
        )
    )
    assert status_code == 502
    assert body["code"] == SPEECH_UPSTREAM_REJECTED_CODE
    assert body["retryable"] is False


def test_上游映射_解析失败回502拒绝() -> None:
    status_code, body = _error_body(
        TtsUpstreamError(
            "不是 JSON",
            status_code=502,
            upstream_status=200,
            stage=STAGE_PARSE,
        )
    )
    assert status_code == 502
    assert body["code"] == SPEECH_UPSTREAM_REJECTED_CODE
    assert body["retryable"] is False
    assert body["upstream_status"] == 200


def test_上游映射_本地200自述失败回502拒绝() -> None:
    status_code, body = _error_body(
        TtsUpstreamError(
            "本地 TTS 服务自述失败",
            status_code=502,
            upstream_status=200,
            retryable=False,
            stage=STAGE_LOCAL_HTTP,
        )
    )
    assert status_code == 502
    assert body["code"] == SPEECH_UPSTREAM_REJECTED_CODE
    assert body["retryable"] is False


def test_上游映射_没有人类消息时给固定句() -> None:
    for error, expected_status, expected_code in (
        (
            TtsUpstreamError(
                "x", upstream_status=400, stage=STAGE_LOCAL_HTTP
            ),
            400,
            SPEECH_INVALID_CODE,
        ),
        (
            TtsUpstreamError(
                "x", upstream_status=200, upstream_code="2061", stage=STAGE_CLOUD_RESPONSE
            ),
            502,
            SPEECH_UPSTREAM_REJECTED_CODE,
        ),
        (
            TtsUpstreamError(
                "x", retryable=True, stage=STAGE_CLOUD_REQUEST
            ),
            503,
            SPEECH_UNAVAILABLE_CODE,
        ),
    ):
        status_code, body = _error_body(error)
        assert status_code == expected_status
        assert body["code"] == expected_code
        assert isinstance(body["message"], str) and body["message"]


def test_回体脱敏_tripwire() -> None:
    """回体里不许出现 `sk-...`/`Authorization`（异常自述已脱敏，路由再脱一层）。"""
    status_code, body = _error_body(
        TtsUpstreamError(
            "bad Authorization: Bearer sk-secret-123 token=abc",
            status_code=500,
            upstream_status=500,
            stage=STAGE_CLOUD_RESPONSE,
            upstream_message="Authorization: Bearer sk-secret-123 token=abc",
        )
    )
    assert status_code == 503
    serialized = json.dumps(body, ensure_ascii=False)
    assert "sk-secret" not in serialized
    assert "Authorization" not in serialized
    assert "<redacted>" in body["message"]


def test_语音错误体三档也带retryable() -> None:
    """P-57 之后 `speech_error_response` 的**每一档**都带结构化 retryable。"""
    for error, expected_status, expected_code in (
        (TtsNotConfiguredError("未配置"), 500, SPEECH_UNAVAILABLE_CODE),
        (
            TtsTrackUnsupportedError("本地轨不支持"),
            501,
            SPEECH_TRACK_UNSUPPORTED_CODE,
        ),
        (TtsBadRequestError("请求不对"), 400, SPEECH_INVALID_CODE),
    ):
        status_code, body = _error_body(error)
        assert status_code == expected_status
        assert body == {
            "code": expected_code,
            "message": str(error),
            "retryable": False,
        }


def test_上游映射_旧status_code构造仍能用() -> None:
    """P-57 之前只有 `status_code` 一格：别让旧代码掉进"一律 503"。"""
    for status_code_value, expected_status, expected_code, expected_retryable in (
        (400, 400, SPEECH_INVALID_CODE, False),
        (429, 503, SPEECH_UNAVAILABLE_CODE, True),
        (503, 503, SPEECH_UNAVAILABLE_CODE, True),
        # 缺省 502 与真 5xx 同表（旧构造没有 stage，分不开"默认"与"上游真的回 502"）。
        (502, 503, SPEECH_UNAVAILABLE_CODE, True),
    ):
        status_code, body = _error_body(
            TtsUpstreamError("legacy", status_code=status_code_value)
        )
        assert status_code == expected_status
        assert body["code"] == expected_code
        assert body["retryable"] is expected_retryable
        assert "upstream_status" not in body


def test_未预期异常仍走全局500兜底() -> None:
    status_code, body = _error_body(RuntimeError("boom"))
    assert status_code == 500
    assert body["code"] == "INTERNAL_ERROR"
