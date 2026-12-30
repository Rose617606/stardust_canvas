"""ASR「选轨」缝（`src/canvas/asr_transcriber.py`）——**本代码面自己定的一条路线**。

## 这个文件管什么

这个文件验证的是一条选轨缝：同一个调用点既能走云、也能走本地；三条 ASR 路由
（F-05 / F-14 / F-15）都从这里取执行体，于是「可接 api 可接开源模型」
这个要求就落在**执行体**这一层：

| 层 | 归谁 | 这里管不管 |
|---|---|---|
| 路由 / DTO / 回体 / 状态码 / 错误面 | 路由件 | 不管（`tests/server/test_media_edit_routes.py`） |
| 挑哪条轨去执行 | 本代码面（`src/canvas/asr_transcriber.py`） | 管 |

## 判据（每条都在源码里指得出对应做法）

1. 轨名与默认值：`ASR_PROVIDER`；未知值**响亮失败**（`AsrNotConfiguredError`），
   不静默回落——静默回落会让"我配错了"表现成"我配的那条没生效"
   （错配必须当场可见，而不是被默认值盖过去）。
2. 缝的形状：一个 `Protocol` ＋ 两个实现 ＋ 一个选轨口（同一仓库里
   `IMAGE_PROVIDER` 与 `COMFYUI_BASE_URL` 那族 env 也是这个形状）；
   接口签名由本代码面自己定。
3. 抽音件：单出一份带编码参数的公开件（云轨与本地轨都要用），argv 与既有
   `src/server/routers/media_edit.py` 的 `_extract_audio_track` 同形。
"""

from __future__ import annotations

from typing import Any

import pytest

from canvas.asr_transcriber import (
    DEFAULT_ROUTE,
    DEFAULT_TRACK,
    ENV_ASR_PROVIDER,
    PIPELINE_AUDIO,
    PIPELINE_MEDIAKIT,
    ROUTE_EDIT_ASR,
    TRACK_CLOUD,
    TRACK_LOCAL,
    TRACK_PLATFORM,
    VALID_ROUTES,
    VALID_TRACKS,
    AsrJob,
    AsrNotConfiguredError,
    AsrSegment,
    AsrTranscript,
    AsrUpstreamError,
    AsrWord,
    extract_asr_audio,
    resolve_asr_transcriber,
)

# ── 选轨口 ──────────────────────────────────────────────────────────────


def test_轨名与默认值_逐字() -> None:
    """轨名是**对外契约**（env 值、日志、对外响应都写它），漂一个字符就是两套口径。

    对外两值 `local|platform`；`cloud` 只作旧值别名（按 platform 处理），
    不在 `VALID_TRACKS` 里。
    """
    assert ENV_ASR_PROVIDER == "ASR_PROVIDER"
    assert TRACK_LOCAL == "local"
    assert TRACK_PLATFORM == "platform"
    assert TRACK_CLOUD == "cloud"
    assert DEFAULT_TRACK == TRACK_LOCAL
    assert VALID_TRACKS == (TRACK_LOCAL, TRACK_PLATFORM)


def test_默认轨是本地(monkeypatch: pytest.MonkeyPatch) -> None:
    """没配 `ASR_PROVIDER` ⇒ 本地轨。

    Why 默认本地：本树**不带云凭据**（云轨未配置时必失败），而本地轨在本机
    能直接跑起来。选哪条轨由 `resolve_asr_transcriber` 一处决定，默认值是这个
    函数的对外行为。
    """
    monkeypatch.delenv(ENV_ASR_PROVIDER, raising=False)
    assert resolve_asr_transcriber().name == TRACK_LOCAL


def test_选到平台轨与本地轨(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_ASR_PROVIDER, TRACK_PLATFORM)
    assert resolve_asr_transcriber().name == TRACK_PLATFORM
    monkeypatch.setenv(ENV_ASR_PROVIDER, TRACK_LOCAL)
    assert resolve_asr_transcriber().name == TRACK_LOCAL


def test_旧值cloud按平台处理并留日志(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """旧值 `cloud` 现在按 platform 处理；**不许静默**——要留一条 deprecation。"""
    monkeypatch.setenv(ENV_ASR_PROVIDER, TRACK_CLOUD)
    with caplog.at_level("WARNING"):
        transcriber = resolve_asr_transcriber()
    assert transcriber.name == TRACK_PLATFORM
    assert "旧值" in caplog.text
    assert TRACK_PLATFORM in caplog.text


def test_大小写与两端空白按同一个值收(monkeypatch: pytest.MonkeyPatch) -> None:
    """`  Platform  ` 也认——env 是手写的，前后空格是常态（**不静默**：认了就是认了）。"""
    monkeypatch.setenv(ENV_ASR_PROVIDER, "  Platform  ")
    assert resolve_asr_transcriber().name == TRACK_PLATFORM


def test_未知轨名_响亮失败(monkeypatch: pytest.MonkeyPatch) -> None:
    """未知值**不许**悄悄回落到默认轨：那句话要带上"配的是什么、能配什么"。"""
    monkeypatch.setenv(ENV_ASR_PROVIDER, "whisper-local")
    with pytest.raises(AsrNotConfiguredError) as raised:
        resolve_asr_transcriber()
    message = str(raised.value)
    assert "whisper-local" in message
    assert ENV_ASR_PROVIDER in message
    assert TRACK_PLATFORM in message and TRACK_LOCAL in message


def test_显式参数盖过env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_ASR_PROVIDER, TRACK_PLATFORM)
    assert resolve_asr_transcriber(TRACK_LOCAL).name == TRACK_LOCAL


# ── 接口的形状 ──────────────────────────────────────────────────────────


def test_两个实现都满足接口() -> None:
    """实例面：`name` 是字符串、`transcribe` 可调用（`Protocol` 是静态的，这里是运行面）。"""
    for name in (TRACK_PLATFORM, TRACK_LOCAL):
        transcriber = resolve_asr_transcriber(name)
        assert isinstance(transcriber.name, str)
        assert callable(transcriber.transcribe)


def test_入参与回体的默认值() -> None:
    """三格默认值：`is_video` 假、`language` **None（≠ 空串）**、`pipeline` 是音频那条。

    `language` 的 None / "" 之分是**承重的**：F-15 硬编码传空串，F-05 传
    `req.language ?? "auto"`——`??` 只挡 null，空串仍会传下去。
    """
    job = AsrJob(media_path="C:/ws/media/a.mp3")
    assert job.is_video is False
    assert job.language is None
    assert job.total_duration is None
    assert job.pipeline == PIPELINE_AUDIO
    assert PIPELINE_MEDIAKIT == "mediakit"
    # ★ 第二维：**哪条路由在问**（缺省 F-05）——这一维只影响文案，
    # 不改变请求本身（F-05-audio 与 F-15-audio 打同一个端点、各带各的字）。
    assert job.route == ROUTE_EDIT_ASR
    assert DEFAULT_ROUTE == ROUTE_EDIT_ASR

    transcript = AsrTranscript(text="你好", segments=())
    assert transcript.provider is None
    assert transcript.duration is None
    assert transcript.language is None

    segment = AsrSegment(start=0.0, end=1.5, text="你好")
    assert segment.words == ()
    assert segment.speaker is None  # 平台 `verbose_json` 才有；本地没有
    assert AsrWord("你好", 0.0, 1.5).word == "你好"


def test_上游错误带状态码() -> None:
    """F-05 那条路的错误面是"**抛、带上面那一跳的状态码**"。"""
    error = AsrUpstreamError("Cloud ASR failed: boom", status_code=502)
    assert error.status_code == 502
    assert error.upstream_code is None
    assert str(error) == "Cloud ASR failed: boom"


def test_平台上游错误保留应用级码() -> None:
    """平台 ASR 的应用级码（如 2013）不占 `status_code`，另走 `upstream_code`。"""
    error = AsrUpstreamError(
        "API error (code=2013)", status_code=400, upstream_code=2013
    )
    assert error.status_code == 400
    assert error.upstream_code == "2013"


# ── 抽音件 ──────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_抽音命令行_逐字(monkeypatch: pytest.MonkeyPatch) -> None:
    """argv 与既有 F-03 私有件同形（`src/server/routers/media_edit.py` 的 `_extract_audio_track`：`-vn` ＋ libmp3lame ＋ `{n}k`）。

    位深这一格是**参数**：F-14 传 64、F-15 不传 ⇒ 192；抽音件本身只把
    `codec_args` 拼进 argv，取什么值由各路由自己定。
    """
    calls: list[dict[str, Any]] = []

    async def fake_run_ffmpeg(args: list[str], **kwargs: Any) -> None:
        calls.append({"args": list(args), "kwargs": kwargs})

    monkeypatch.setattr("canvas.asr_transcriber.run_ffmpeg", fake_run_ffmpeg)

    await extract_asr_audio(
        "C:/ws/media/a.mp4",
        "C:/tmp/audio.mp3",
        codec_args=("-c:a", "libmp3lame", "-b:a", "64k"),
    )

    assert calls == [
        {
            "args": [
                "-i",
                "C:/ws/media/a.mp4",
                "-vn",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "64k",
                "-y",
                "C:/tmp/audio.mp3",
            ],
            "kwargs": {"timeout_ms": 300_000},
        }
    ]


def test_未知route_响亮失败() -> None:
    """★ `route` 那一维**只影响文案** ⇒ 写错了不会有别的症状，只会**静默换成 F-05 的字**
    （上传失败那句从 `Whisper ASR audio upload failed: …` 变成 `Audio upload failed: …`，
    而 HTTP 一切照常）⇒ 必须在**构造期**就响亮拦下，不能拖到运行期。

    Why 不是"服务端再去查表"：三条路由都从**常量**传值（`ROUTE_EDIT_ASR*`），
    漏写／写错只可能发生在**改动现场**——构造期抛的那一下，现场就在报错栈里。
    """
    with pytest.raises(ValueError) as raised:
        AsrJob(media_path="C:/ws/a.mp3", route="edit-asr-whisper-typo")

    message = str(raised.value)
    assert "edit-asr-whisper-typo" in message
    for valid in VALID_ROUTES:
        assert valid in message


def test_三条route都能构造() -> None:
    """正控：三个常量都能过（免得校验把好值也挡了）。"""
    for route in VALID_ROUTES:
        assert AsrJob(media_path="C:/ws/a.mp3", route=route).route == route
