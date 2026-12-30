r"""TTS「选轨」缝（`src/canvas/tts_synthesizer.py`）——**照 `asr_transcriber.py` 的形状接**。

## 这个文件管什么

配音五条（`POST /api/generate/speech[/submit]` ＋ 音色 `voices`／`voice_clone`／`voice_design`）
在云轨上**全走云网关**。本仓的双轨定案是——**每个音频能力同时提供
「官方 API」与「开源模型（自托管）」两条轨**。缝切在**执行体**这一层，与 ASR 那条同形：

| 层 | 归谁 | 本文件管不管 |
|---|---|---|
| 路由 / DTO / 回体 / 状态码 / 错误面 | **路由层负责** | 不管（`tests/server/test_speech_routes.py`） |
| 挑哪条轨去执行 | **本侧自定**（本文件） | 管 |

## ★ 与 ASR 那条的一处**关键区别**（必须钉住）

**TTS 两条带轨键**：`POST /api/generate/speech[/submit]` 的请求体必带 `backend`，
分派走 `speech_backend_track`（表在 `src/canvas/tts_synthesizer.py` 的 `SPEECH_BACKEND_TRACKS`）——
三项：`minimax_tts`／`local`／`cloud_worker`。**键名与必填是对外契约**，
只有**表里放什么**由本侧自定（云条目 ＋ 本地条目 ＋ 云 worker 条目）；表外键由路由层按各口各自的口径处置。

**音色三条的请求体里没有轨键**（`src/canvas/tts_synthesizer.py` 的
`VoiceCloneRequest`／`VoiceDesignRequest` 逐键核过）⇒ **那三条的选轨由本侧定**
（走 env `TTS_PROVIDER`，与 ASR 的 `ASR_PROVIDER` 同形）。

## 判据（每条都要能指到源码符号）

1. 轨名与默认值：`TTS_PROVIDER`（`cloud`／`local`）；未知值**响亮失败**，不静默回落。
2. 背键表：`minimax_tts` → 云轨（请求体认的云后端名）、`local` → 本地轨（本侧自定条目）；
   未知键由路由层按各口各自的口径折（本文件只回 `None`，不替路由定 HTTP）。
3. 接口一族一条：`synthesize` / `list_voices` / `clone_voice` / `design_voice`
   签名差得远 ⇒ 一个 `Protocol` 四个方法（一条设计约束：
   **别把三类能力塞进一个接口**，共用的是**选轨口**与**错误族**这两件）。
"""

from __future__ import annotations

import pytest

from canvas.tts_synthesizer import (
    BACKEND_AUTO,
    BACKEND_CLOUD_WORKER,
    BACKEND_LOCAL,
    BACKEND_MINIMAX_TTS,
    DEFAULT_TRACK,
    ENV_TTS_PROVIDER,
    SPEECH_BACKEND_TRACKS,
    TRACK_CLOUD,
    TRACK_CLOUD_WORKER,
    TRACK_LOCAL,
    TtsBadRequestError,
    TtsError,
    TtsNotConfiguredError,
    TtsRequest,
    TtsResult,
    TtsSynthesizer,
    TtsTrackUnsupportedError,
    TtsUpstreamError,
    TTS_UPSTREAM_STAGES,
    UPSTREAM_MESSAGE_MAX_CHARS,
    VoiceCloneRequest,
    VoiceCloneResult,
    VoiceDesignRequest,
    VoiceDesignResult,
    backend_for_track,
    is_known_speech_backend,
    resolve_tts_synthesizer,
    resolve_tts_track,
    sanitize_upstream_message,
    speech_backend_track,
)

# ── 选轨口（env）────────────────────────────────────────────────────────


def test_轨名与默认值_逐字() -> None:
    """轨名是**对外契约**（env 值、错误文案、日志都写它），漂一个字符就是两套口径。"""
    assert ENV_TTS_PROVIDER == "TTS_PROVIDER"
    assert TRACK_CLOUD == "cloud"
    assert TRACK_LOCAL == "local"
    assert TRACK_CLOUD_WORKER == "cloud_worker"
    assert DEFAULT_TRACK == TRACK_LOCAL


def test_默认轨是本地(monkeypatch: pytest.MonkeyPatch) -> None:
    """没配 `TTS_PROVIDER` ⇒ 本地轨。

    Why 默认本地而不是默认云：本树**不带云凭据**（云轨未配置时必失败），
    而"可接开源模型"这一半在本机是能真跑的（本机自带 TTS 后端，零下载）。
    这一格是**本侧自定**（云路之外新增的一层选择）。
    """
    monkeypatch.delenv(ENV_TTS_PROVIDER, raising=False)
    assert resolve_tts_synthesizer().name == TRACK_LOCAL


def test_选到云轨与本地轨(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_TTS_PROVIDER, TRACK_CLOUD)
    assert resolve_tts_synthesizer().name == TRACK_CLOUD
    monkeypatch.setenv(ENV_TTS_PROVIDER, TRACK_LOCAL)
    assert resolve_tts_synthesizer().name == TRACK_LOCAL


def test_大小写与两端空白按同一个值收(monkeypatch: pytest.MonkeyPatch) -> None:
    """`  Cloud  ` 也认——env 是手写的，前后空格是常态（**不静默**：认了就是认了）。"""
    monkeypatch.setenv(ENV_TTS_PROVIDER, "  Cloud  ")
    assert resolve_tts_synthesizer().name == TRACK_CLOUD


def test_未知轨名_响亮失败(monkeypatch: pytest.MonkeyPatch) -> None:
    """未知值**不许**悄悄回落到默认轨：那句话要带上"配的是什么、能配什么"。"""
    monkeypatch.setenv(ENV_TTS_PROVIDER, "indextts")
    with pytest.raises(TtsNotConfiguredError) as raised:
        resolve_tts_synthesizer()
    message = str(raised.value)
    assert "indextts" in message
    assert ENV_TTS_PROVIDER in message
    assert TRACK_CLOUD in message and TRACK_LOCAL in message


def test_显式参数盖过env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_TTS_PROVIDER, TRACK_CLOUD)
    assert resolve_tts_synthesizer(TRACK_LOCAL).name == TRACK_LOCAL


# ── P-49：`backend:"auto"` 的选轨口（只回轨名，不建实例）────────────────


def test_保留字auto() -> None:
    """`auto` 是体里的保留字（MCP 官方支发它）——**不是**后端名，不进轨键表。"""
    assert BACKEND_AUTO == "auto"
    assert speech_backend_track(BACKEND_AUTO) is None


def test_选轨口_只回轨名(monkeypatch: pytest.MonkeyPatch) -> None:
    """`resolve_tts_track` 与 `resolve_tts_synthesizer` 认同一套归一/缺省/校验。"""
    monkeypatch.delenv(ENV_TTS_PROVIDER, raising=False)
    assert resolve_tts_track() == TRACK_LOCAL
    monkeypatch.setenv(ENV_TTS_PROVIDER, "  Cloud  ")
    assert resolve_tts_track() == TRACK_CLOUD
    assert resolve_tts_track(TRACK_LOCAL) == TRACK_LOCAL


def test_选轨口_未知轨名响亮失败(monkeypatch: pytest.MonkeyPatch) -> None:
    """未知 env 值 ⇒ `TtsNotConfiguredError`（**不静默回落**到缺省轨）。"""
    monkeypatch.setenv(ENV_TTS_PROVIDER, "foo")
    with pytest.raises(TtsNotConfiguredError) as raised:
        resolve_tts_track()
    message = str(raised.value)
    assert "foo" in message
    assert ENV_TTS_PROVIDER in message
    assert TRACK_LOCAL in message and TRACK_CLOUD in message


def test_轨名到后端名() -> None:
    """回体 `backend_used` 用的是**体里认的后端名**，与 `SPEECH_BACKEND_TRACKS` 同源。"""
    assert backend_for_track(TRACK_LOCAL) == BACKEND_LOCAL
    assert backend_for_track(TRACK_CLOUD) == BACKEND_MINIMAX_TTS
    assert backend_for_track(TRACK_CLOUD_WORKER) == BACKEND_CLOUD_WORKER
    with pytest.raises(ValueError):
        backend_for_track("nope")


# ── 语音两条的**轨键表**（请求体必带 `backend` 键；表内容本侧自定）─────────


def test_背键表逐项() -> None:
    """表里三项：`minimax_tts` → 云轨（请求体认的云后端名，`BACKEND_MINIMAX_TTS`）；
    `local` → 本地轨（本侧自定条目）；`cloud_worker` → 云 worker 轨（本侧自定条目）。

    ⚠️ 音乐场景的名字（`minimax_music`／`elevenlabs_music` 等）**不在产品范围内**
    ⇒ 不落；`minimax_v3`（H3 音频延展）与 `seedaudio`（另一家云）**未实现** ⇒ 不落。
    表外名字由路由层按各口各自的口径处置
    （本文件只回 `None`，不替路由定 HTTP）。
    """
    assert SPEECH_BACKEND_TRACKS == {
        BACKEND_MINIMAX_TTS: TRACK_CLOUD,
        BACKEND_LOCAL: TRACK_LOCAL,
        BACKEND_CLOUD_WORKER: TRACK_CLOUD_WORKER,
    }
    assert BACKEND_MINIMAX_TTS == "minimax_tts"
    assert BACKEND_LOCAL == "local"


def test_背键查表() -> None:
    assert speech_backend_track("minimax_tts") == TRACK_CLOUD
    assert speech_backend_track("local") == TRACK_LOCAL
    assert speech_backend_track("cloud_worker") == TRACK_CLOUD_WORKER
    assert speech_backend_track("minimax_music") is None
    assert speech_backend_track("seedaudio") is None
    assert speech_backend_track(None) is None
    assert speech_backend_track(5) is None
    assert is_known_speech_backend("minimax_tts") is True
    assert is_known_speech_backend("nope") is False


# ── 接口的形状 ──────────────────────────────────────────────────────────


def test_两个实现都满足接口() -> None:
    """实例面：四个方法都可调用、`async_capable` 是布尔（`Protocol` 是静态的）。"""
    for name in (TRACK_CLOUD, TRACK_LOCAL):
        synthesizer = resolve_tts_synthesizer(name)
        assert isinstance(synthesizer, TtsSynthesizer)
        assert isinstance(synthesizer.name, str)
        assert isinstance(synthesizer.async_capable, bool)
        assert callable(synthesizer.ensure_ready)
        assert callable(synthesizer.synthesize)
        assert callable(synthesizer.list_voices)
        assert callable(synthesizer.clone_voice)
        assert callable(synthesizer.design_voice)


def test_入参与回体的默认值() -> None:
    request = TtsRequest(text="你好", voice_id="v1", model="speech-2.8-hd", output_path="C:/ws/a.mp3")
    assert request.speed == 1.0
    assert request.language_boost == "auto"
    assert request.emotion is None
    assert request.vol is None
    assert request.pitch is None
    assert request.pronunciation_dict is None
    assert request.voice_modify is None
    assert request.subtitle_enable is True
    assert request.subtitle_path is None

    result = TtsResult(audio_path="C:/ws/a.mp3")
    assert result.duration == 0.0
    assert result.subtitle_path is None

    clone = VoiceCloneRequest(audio_path="C:/ws/a.wav", voice_id="hub_x")
    assert clone.prompt_audio_path is None
    assert clone.demo_text is None
    assert clone.demo_model is None
    assert clone.need_noise_reduction is None
    assert clone.need_volume_normalization is None
    assert clone.aigc_watermark is None
    assert clone.demo_output_path is None

    clone_result = VoiceCloneResult(voice_id="hub_x")
    assert clone_result.demo_audio is None
    assert clone_result.input_sensitive_type is None

    design = VoiceDesignRequest(prompt="低沉男声", preview_text="你好")
    assert design.trial_output_path is None
    design_result = VoiceDesignResult(voice_id="v9", trial_audio_url="https://x/a.wav")
    assert design_result.voice_id == "v9"


# ── 错误族 ──────────────────────────────────────────────────────────────


def test_错误族() -> None:
    """四个错误类同根，路由层按类分格（照 ASR 那条的口径）。"""
    assert issubclass(TtsNotConfiguredError, TtsError)
    assert issubclass(TtsUpstreamError, TtsError)
    assert issubclass(TtsTrackUnsupportedError, TtsError)
    assert issubclass(TtsBadRequestError, TtsError)

    error = TtsUpstreamError("cloud boom", status_code=502)
    assert error.status_code == 502
    assert str(error) == "cloud boom"


def test_上游错误_新四格_旧构造兼容() -> None:
    """P-57：上游错误带四格结构化信息；旧的 `status_code` 构造一个字不破。"""
    error = TtsUpstreamError(
        "boom",
        status_code=429,
        upstream_status=429,
        upstream_code=1002,
        retryable=True,
        stage="cloud_response",
        upstream_message="rate limited",
    )
    assert error.status_code == 429
    assert error.upstream_status == 429
    # 统一字符串：云侧 code 是 int，出网与 MCP 都按字符串读。
    assert error.upstream_code == "1002"
    assert error.retryable is True
    assert error.stage == "cloud_response"
    assert error.upstream_message == "rate limited"

    legacy = TtsUpstreamError("cloud boom", status_code=502)
    assert legacy.status_code == 502
    assert legacy.upstream_status is None
    assert legacy.upstream_code is None
    assert legacy.retryable is None
    assert legacy.stage is None
    assert legacy.upstream_message is None


def test_上游错误的stage取值域固定() -> None:
    """stage 只许落五个诊断阶段；别把用户文本/凭据塞进来。"""
    assert TTS_UPSTREAM_STAGES == frozenset(
        {"local_request", "local_http", "cloud_request", "cloud_response", "parse"}
    )
    with pytest.raises(ValueError):
        TtsUpstreamError("boom", stage="user_text")


def test_上游错误_构造时脱敏() -> None:
    """即使调用方忘了脱敏，异常自述里也不许出现凭据（第二道防线在路由层）。"""
    error = TtsUpstreamError(
        "bad Authorization: Bearer sk-secret-123 token=abc",
        upstream_message="password=sk-secret-123",
    )
    assert "sk-secret" not in str(error)
    assert "Authorization" not in str(error)
    assert "<redacted>" in str(error)
    assert "sk-secret" not in (error.upstream_message or "")
    assert "<redacted>" in (error.upstream_message or "")


def test_脱敏_超200字截断() -> None:
    """判别器 ①：删掉/放宽截断这一格必红。"""
    message = "字" * (UPSTREAM_MESSAGE_MAX_CHARS + 50)
    sanitized = sanitize_upstream_message(message)
    assert len(sanitized) == UPSTREAM_MESSAGE_MAX_CHARS
    assert sanitized == message[:UPSTREAM_MESSAGE_MAX_CHARS]


def test_脱敏_空白折叠成单空格() -> None:
    """判别器 ②：制表/换行/连续空格都折成一个空格；删掉折叠必红。"""
    message = "第一行\t第二行\n\n第三行    第四行"
    assert sanitize_upstream_message(message) == "第一行 第二行 第三行 第四行"
