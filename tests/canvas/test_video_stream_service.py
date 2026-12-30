"""视频流服务的行为契约：`maxHeight` 归一、转码超时、`parseNumeric` / `parseFps`、
`build_probe`、播放策略、direct/remux/transcode 三条模式、缓存键与去重、拒绝一族、
真 ffmpeg 转码。

期望值以"输入 → 期望输出"的表逐行钉住：第一、三、五节的表
每行都可用公开语义独立核对（十进制取整、`Number()`、`Math.round`、集合成员与上下界比较）。

真 ffmpeg / ffprobe 的用例在**两份都没有**时 **skip**（不猜路径）：env 优先，
随包那份 `vendor/ffmpeg/` 兜底。
"没配"那几格要的是**两份都没有**这个状态 ⇒ 光 `delenv` 不够，还得 `hide_bundled_tools`。
"""

from __future__ import annotations

import asyncio
import errno
import hashlib
import logging
import os
import time
from pathlib import Path

import pytest

from canvas import ffmpeg_tools, video_stream_service
from canvas.async_semaphore import AsyncSemaphoreQueueFullError
from canvas.ffmpeg_tools import (
    ENV_FFMPEG_PATH,
    ENV_FFPROBE_PATH,
    TOOL_FFMPEG,
    TOOL_FFPROBE,
    configured_path,
    FfmpegError,
    FfmpegNotFoundError,
    FfmpegNotConfiguredError,
)
from canvas.thumbnail_service import (
    ENV_MAX_CONCURRENT_JOBS,
    ENV_MAX_QUEUED_JOBS,
    ThumbnailBusyError,
    get_thumbnail_service,
)
from canvas.video_stream_service import (
    ASSET_CENTER_VIDEO_CACHE_MAX_ENTRIES,
    ASSET_CENTER_VIDEO_TEMP_MAX_AGE_MS,
    DEFAULT_MAX_HEIGHT,
    ENV_FFMPEG_TIMEOUT_MS,
    FFMPEG_TIMEOUT_FALLBACK_MS,
    MAX_MAX_HEIGHT,
    MIN_MAX_HEIGHT,
    MODE_DIRECT,
    MODE_REMUX,
    MODE_TRANSCODE,
    VIDEO_PLAYBACK_PROFILE_VERSION,
    VIDEO_STREAM_CACHE_DIR_NAME,
    AudioStreamInfo,
    FormatInfo,
    MediaProbe,
    VideoStreamGenerationFailedError,
    VideoStreamInfo,
    VideoStreamPathTraversalError,
    VideoStream,
    VideoStreamSourceNotFoundError,
    VideoStreamUnsupportedTypeError,
    build_probe,
    ffmpeg_timeout_ms,
    parse_max_height,
    select_video_playback_strategy,
)
from canvas.video_stream_service import _parse_fps, _parse_numeric
from media_probe_support import (
    hide_bundled_tools,
    make_test_video,
    require_ffmpeg,
    require_ffprobe,
)
from video_stream_support import make_h264_video, mp4_top_level_boxes, mp4_video_size

# 假的配置值：`_require_ffmpeg` 只看"配没配"，不看文件在不在（那是 `run_tool` 的事）。
FAKE_FFMPEG = "ffmpeg-from-tests.exe"

# ★ 这台机器**导入时**解析到的那一对——走产品同一条链（env 优先 → 随包兜底）。
# Why：下面那道 autouse fixture 会给全模块塞上假路径（快组用例不许碰真工具），
# 于是"这台机器到底有没有 ffmpeg"这个事实在 fixture 跑过之后就查不出来了。
# 第八节那几格要的就是这个事实：没有就 skip，而不是拿假路径去跑真进程。
# 用 `configured_path` 而不是 `os.environ.get(...)`：没配的机器上 env 是 None，
# 而随包兜底上线后真跑组会被集体 skip——`configured_path` 与产品同一个口径。
REAL_FFMPEG_PATH = configured_path(TOOL_FFMPEG)
REAL_FFPROBE_PATH = configured_path(TOOL_FFPROBE)

# 缓存键那一格用的固定时间戳（整秒：`st_mtime` 不带小数，两个平台算出来同形）。
FIXED_MTIME_SECONDS = 1_700_000_000
FIXED_MTIME_MS = float(FIXED_MTIME_SECONDS) * 1000
FIXED_MTIME_MS_TEXT = "1700000000000"

# 缓存键里那份源文件的字节数（内容是什么不重要，键里只进**长度**）。
FIXED_SOURCE_BYTES = b"0123456789"


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "workspace"
    (ws / "media").mkdir(parents=True)
    return ws


@pytest.fixture(autouse=True)
def _configured_ffmpeg(monkeypatch: pytest.MonkeyPatch) -> None:
    """让 `_require_ffmpeg` 过闸；真跑那条路用的是 `run_ffmpeg`，被各用例自己换掉。"""
    monkeypatch.setenv(ENV_FFMPEG_PATH, FAKE_FFMPEG)


def _service(workspace: Path) -> VideoStream:
    workspace.mkdir(parents=True, exist_ok=True)
    return VideoStream(workspace)


def _source_video(
    workspace: Path, name: str = "clip.mp4", payload: bytes = b"source-bytes"
) -> Path:
    """一个"够 stat 的源文件"（内容不是真视频；要真视频的用例在第八节）。"""
    path = workspace / "media" / name
    path.write_bytes(payload)
    return path


def _probe(
    *,
    has_audio: bool = True,
    format_name: str | None = "mov,mp4,m4a,3gp,3g2,mj2",
    video: str | None = "h264",
    pixel_format: str | None = "yuv420p",
    height: float | None = 720,
    audio: str | None = "aac",
    audio_codec_missing: bool = False,
) -> MediaProbe:
    """按 `probe()` 的形状拼一份探测结果（`None` = 那一格没有）。

    ⚠️ `has_audio` 与 `audio` 在 `build_probe` 里**是同一件事**（`has_audio=audio is not None`），
    所以这里也绑着——"hasAudio 真但音轨流缺失"那个形状**造不出来**，
    真要它只能绕过 `build_probe` 直接拼 `MediaProbe`。
    `audio_codec_missing` 才是能到的邻居：音轨在、编码名缺失。
    """
    return MediaProbe(
        has_video=video is not None,
        has_audio=has_audio and audio is not None,
        format=FormatInfo(format_name=format_name, duration=2.0, bit_rate=None, size=None),
        video=(
            VideoStreamInfo(
                codec=video,
                pixel_format=pixel_format,
                width=1280.0,
                height=height,
                fps=30.0,
                bit_rate=None,
                duration=2.0,
            )
            if video is not None
            else None
        ),
        audio=(
            AudioStreamInfo(
                codec=None if audio_codec_missing else audio,
                sample_rate=48000.0,
                channels=2.0,
                bit_rate=None,
                duration=2.0,
            )
            if has_audio and audio is not None
            else None
        ),
    )


def _fake_ffmpeg_writer(calls: list[list[str]], payload: bytes = b"stream-bytes"):
    """把 `run_ffmpeg` 换成"往最后一个参数（临时文件）写字节"并记下 argv。"""

    async def run(args, *, timeout_ms: int = 0):  # noqa: ANN001, ARG001
        calls.append([str(argument) for argument in args])
        Path(args[-1]).write_bytes(payload)

    return run


def _force_transcode(monkeypatch: pytest.MonkeyPatch) -> None:
    """让探测结果落进 `transcode` 那一支（源是无音轨的 mpeg4 —— 仓库测试素材的常态）。"""

    async def probe(file_path: str):  # noqa: ANN202, ARG001
        return _probe(
            has_audio=False, format_name="mp4", video="mpeg4", pixel_format="yuv420p", height=240
        )

    monkeypatch.setattr(video_stream_service, "probe_media_file", probe)


def _stream_dir(workspace: Path) -> Path:
    return workspace / ".stardust" / VIDEO_STREAM_CACHE_DIR_NAME


def _pre_compute_stream_path(
    service: VideoStream, source: Path, max_height: int
) -> Path:
    """不跑 ffmpeg 先算出"会落到哪个路径"（赢家那一格要用）。"""
    stat_result = os.stat(source)
    return service._stream_path(
        _stream_dir(Path(service.base_dir)),
        str(source),
        stat_result.st_size,
        stat_result.st_mtime * 1000,
        max_height,
    )


# ══════════════════════════════════════════════════════════════════════
# 一、`maxHeight`（`parseInt(..., 10)` 语义；缺省 480、下限 144、上限 1080）
# ══════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, DEFAULT_MAX_HEIGHT),  # 没给 → 480
        ("", DEFAULT_MAX_HEIGHT),  # 空串是 JS 假值 → 480
        ("480", 480),
        ("abc", DEFAULT_MAX_HEIGHT),  # parseInt → NaN → 480
        ("1e3", MIN_MAX_HEIGHT),  # parseInt 只吃 "1" → 1 → 抬到下限 144
        ("  144 ", 144),  # 前导空白照跳
        ("9" * 400, DEFAULT_MAX_HEIGHT),  # parseInt → Infinity → 不有限 → 480
        ("-5", MIN_MAX_HEIGHT),
        ("0", MIN_MAX_HEIGHT),
        ("144.9", MIN_MAX_HEIGHT),  # 截断成 144
        ("2048", MAX_MAX_HEIGHT),
        ("1080", 1080),
        (["480", "720"], DEFAULT_MAX_HEIGHT),  # 重复参数 → 数组 → parseInt("480,720") → 480
        ("0x10", MIN_MAX_HEIGHT),  # radix 10，停在 x → 0 → 144
    ],
)
def test_maxHeight_逐格(raw: object, expected: int) -> None:
    """`?maxHeight=` → `144…1080`；**没给与解析不出都是 480**（不是"原尺寸"）。

    表的每一行是一对输入/期望，判据见 `canvas.video_stream_service.parse_max_height`。
    """
    assert parse_max_height(raw) == expected


def test_maxHeight_超长数字串不崩成500() -> None:
    """★ 这一格是 `parse_max_height` **自己兜**的：共用的 `js_parse_int` 在 `int(float("9"*400))` 上抛
    `OverflowError`；`parse_max_height` 接住它并按"解析不出"处理 → 480。
    """
    assert parse_max_height("9" * 400) == DEFAULT_MAX_HEIGHT
    # 对照：直接走那个共用函数确实会抛（这就是"这里为什么要兜"的判据）。
    from canvas.files_read_service import js_parse_int

    with pytest.raises(OverflowError):
        js_parse_int("9" * 400)


# ══════════════════════════════════════════════════════════════════════
# 二、转码超时（`FFMPEG_TIMEOUT_MS`；`parseInt(env ?? "", 10) > 0 ? 它 : 3e5`）
# ══════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, FFMPEG_TIMEOUT_FALLBACK_MS),
        ("", FFMPEG_TIMEOUT_FALLBACK_MS),  # 空串：parseInt("") 是 NaN → 兜底
        ("abc", FFMPEG_TIMEOUT_FALLBACK_MS),
        ("0", FFMPEG_TIMEOUT_FALLBACK_MS),  # `> 0` 不成立
        ("-1", FFMPEG_TIMEOUT_FALLBACK_MS),
        ("120000", 120_000),
        ("90000.7", 90_000),  # parseInt 截断
    ],
)
def test_转码超时_可配且默认300秒(
    monkeypatch: pytest.MonkeyPatch, raw: str | None, expected: int
) -> None:
    """`parseInt(env ?? "", 10) > 0 ? 它 : 3e5`。

    Why 单独钉：缩略图那条路用的是 `{timeout: 15e3}`
    （`canvas.ffmpeg_tools.FFMPEG_DEFAULT_TIMEOUT_MS`），把这两个数混成一个，
    十分钟的视频会在转码中途被自己的超时杀掉。
    """
    if raw is None:
        monkeypatch.delenv(ENV_FFMPEG_TIMEOUT_MS, raising=False)
    else:
        monkeypatch.setenv(ENV_FFMPEG_TIMEOUT_MS, raw)
    assert ffmpeg_timeout_ms() == expected


def test_转码超时_与缩略图的15秒不是一个数() -> None:
    """**要单看的对照**：本模块用的是 5 分钟那档，不是缩略图那条路的缺省 15 秒
    （`canvas.ffmpeg_tools.FFMPEG_DEFAULT_TIMEOUT_MS`）。"""
    from canvas.ffmpeg_tools import FFMPEG_DEFAULT_TIMEOUT_MS

    assert FFMPEG_TIMEOUT_FALLBACK_MS == 300_000
    assert FFMPEG_TIMEOUT_FALLBACK_MS != FFMPEG_DEFAULT_TIMEOUT_MS


# ══════════════════════════════════════════════════════════════════════
# 三、`parseNumeric` / `parseFps`（`Number()` 语义 + 有限性闸；`a/b` 帧率取整到三位小数）
# ══════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (720, 720.0),
        ("720", 720.0),
        ("720.5", 720.5),
        (" 720 ", 720.0),
        ("", None),
        (None, None),
        ("N/A", None),
        # ⚠️ 这一格分得开 `Number()` 与 `parseFloat()`：前者 NaN，后者给 720。
        ("720x", None),
        # 而这一格 **只有** `Number()` 认：`Number("0x10")` 是 16。
        ("0x10", 16.0),
        ("-1", -1.0),
        (True, 1.0),  # `Number(true)` 是 1
        (float("inf"), None),  # `Number.isFinite` 假
        ("1e3", 1000.0),
        (0, 0.0),
    ],
)
def test_parseNumeric_逐格(value: object, expected: float | None) -> None:
    """`parseNumeric`：`Number()` 语义 + 有限性闸（非有限 → `None`）。"""
    assert _parse_numeric(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("30/1", 30.0),
        ("30000/1001", 29.97),
        ("0/0", None),
        ("60/0", None),
        ("", None),
        ("abc", None),
        ("24", None),  # ⚠️ 没有斜杠 → 分母是 NaN → 不认裸帧率
        (None, None),
        ("1/3", 0.333),  # `Math.round(fps*1e3)/1e3`
        ("24000/1001", 23.976),
    ],
)
def test_parseFps_逐格(value: object, expected: float | None) -> None:
    """`parseFps`：`a/b` 形式；无斜杠、分母 0、非数 → `None`；结果取整到三位小数。"""
    assert _parse_fps(value) == expected


# ══════════════════════════════════════════════════════════════════════
# 四、`build_probe`（`probe()` 的返回形状：流/格式字段各自落位）
# ══════════════════════════════════════════════════════════════════════

REAL_FFPROBE_JSON = {
    "streams": [
        {
            "codec_name": "h264",
            "codec_type": "video",
            "pix_fmt": "yuv420p",
            "width": 1280,
            "height": 720,
            "avg_frame_rate": "30000/1001",
            "r_frame_rate": "30/1",
            "duration": "2.000000",
            "bit_rate": "1200000",
        },
        {
            "codec_name": "aac",
            "codec_type": "audio",
            "sample_rate": "48000",
            "channels": 2,
            "duration": "2.000000",
        },
    ],
    "format": {
        "format_name": "mov,mp4,m4a,3gp,3g2,mj2",
        "duration": "2.000000",
        "bit_rate": "1300000",
        "size": "325000",
    },
}


def test_build_probe_真ffprobe形状() -> None:
    """一份真的 `ffprobe -of json` 输出 → 字段各自落到该去的位置。"""
    probe = build_probe(REAL_FFPROBE_JSON)

    assert probe.has_video is True
    assert probe.has_audio is True
    assert probe.format is not None
    assert probe.format.format_name == "mov,mp4,m4a,3gp,3g2,mj2"
    assert probe.format.size == 325000.0
    assert probe.video is not None
    assert probe.video.codec == "h264"
    assert probe.video.pixel_format == "yuv420p"
    assert probe.video.height == 720.0
    assert probe.video.fps == 29.97  # avg_frame_rate 优先于 r_frame_rate
    assert probe.audio is not None
    assert probe.audio.codec == "aac"
    assert probe.audio.sample_rate == 48000.0


def test_build_probe_没有音轨流就是hasAudio假() -> None:
    """`hasAudio` 判的是"音轨流在不在"，不是"字段有没有"。"""
    probe = build_probe(
        {"streams": [REAL_FFPROBE_JSON["streams"][0]], "format": {"format_name": "mp4"}}
    )

    assert probe.has_audio is False
    assert probe.audio is None


def test_build_probe_四个格式字段全缺_整块format不挂() -> None:
    """`format_name`/`duration`/`bit_rate`/`size` **一个都没有** → 不挂 format。"""
    assert build_probe({"streams": [], "format": {}}).format is None


def test_build_probe_只有size也算挂上format() -> None:
    """反方向：**任一个**在就挂上（这里只给 size）。"""
    probe = build_probe({"streams": [], "format": {"size": "10"}})

    assert probe.format is not None
    assert probe.format.size == 10.0
    assert probe.format.format_name is None


def test_build_probe_封面流不算主视频流() -> None:
    """`disposition.attached_pic !== 1`：mp3 里嵌的封面不算视频流。"""
    probe = build_probe(
        {
            "streams": [
                {"codec_type": "video", "codec_name": "mjpeg", "disposition": {"attached_pic": 1}},
                {"codec_type": "audio", "codec_name": "mp3"},
            ]
        }
    )

    assert probe.has_video is False
    assert probe.audio is not None and probe.audio.codec == "mp3"


def test_build_probe_非字典JSON_按没有流处理不抛() -> None:
    """`parsed.streams ?? []` 对数组同样成立——不抛，按没有流处理。"""
    probe = build_probe(["not", "an", "object"])

    assert probe.has_video is False
    assert probe.has_audio is False
    assert probe.format is None


def test_build_probe_流时长缺失时退回格式时长() -> None:
    """`parseNumeric(stream.duration) ?? formatDuration`：流时长缺失时退回格式时长。"""
    probe = build_probe(
        {
            "streams": [{"codec_type": "video", "codec_name": "h264"}],
            "format": {"format_name": "mp4", "duration": "7.5"},
        }
    )

    assert probe.video is not None
    assert probe.video.duration == 7.5


# ══════════════════════════════════════════════════════════════════════
# 五、选策略（输入 → 期望 mode / copy_audio 表）
# ══════════════════════════════════════════════════════════════════════

# 判据（`canvas.video_stream_service.select_video_playback_strategy`）：
# `h264_compatible` = 编码 h264 + 像素格式在安全集 + `0 < height <= maxHeight`（上界含）；
# mp4 容器 + 兼容 + 音轨兼容 → direct；兼容 → remux（copy_audio = 音轨兼容）；
# 其余 → transcode。末两行是"分段 trim 的两个方向"，见下。
# 一处**形状说明**：`build_probe` 里 `has_audio` 就是 `audio is not None`——
# "hasAudio 真但音轨流缺失"那个形状**造不出来**，所以用能到的邻居
# "音轨在、编码名缺失"覆盖：同样是 remux + copy_audio 假。
STRATEGY_CASES = [
    # (说明, 扩展名, maxHeight, probe 参数, 期望 mode, 期望 copy_audio)
    ("mp4/h264/yuv420p/720<=1080/aac", ".mp4", 1080, {}, MODE_DIRECT, False),
    ("第二种安全像素格式 yuvj420p", ".mp4", 1080, {"pixel_format": "yuvj420p"}, MODE_DIRECT, False),
    (
        "编解码名与像素格式大写也算（都 lower 过）",
        ".mp4",
        1080,
        {"video": "H264", "pixel_format": "YUV420P", "format_name": "MOV,MP4", "audio": "AAC"},
        MODE_DIRECT,
        False,
    ),
    ("没有音轨", ".mp4", 1080, {"has_audio": False}, MODE_DIRECT, False),
    (
        "格式名缺失（formatNames.size===0 也算 mp4）",
        ".mp4",
        1080,
        {"format_name": None},
        MODE_DIRECT,
        False,
    ),
    ("高正好等于上限（上界含）", ".mp4", 480, {"height": 480}, MODE_DIRECT, False),
    # ★ 这一格最容易读错：481 > 480 ⇒ h264Compatible 假 ⇒ **transcode**（不是 remux）。
    ("高 481 > 上限 480 → transcode", ".mp4", 480, {"height": 481}, MODE_TRANSCODE, False),
    ("mov 容器 + h264 → remux", ".mov", 1080, {}, MODE_REMUX, True),
    (
        "mp4 但主格式名是 matroska,webm → remux",
        ".mp4",
        1080,
        {"format_name": "matroska,webm"},
        MODE_REMUX,
        True,
    ),
    (
        "像素格式 yuv444p（不在安全集）→ transcode",
        ".mp4",
        1080,
        {"pixel_format": "yuv444p"},
        MODE_TRANSCODE,
        False,
    ),
    ("像素格式缺失 → transcode", ".mp4", 1080, {"pixel_format": None}, MODE_TRANSCODE, False),
    ("高 0 → transcode", ".mp4", 1080, {"height": 0}, MODE_TRANSCODE, False),
    ("音轨 opus + mp4 → remux 且 copyAudio 假", ".mp4", 1080, {"audio": "opus"}, MODE_REMUX, False),
    ("音轨 mp3 也在安全集 → direct", ".mp4", 1080, {"audio": "mp3"}, MODE_DIRECT, False),
    (
        "音轨在但编码名缺失 → remux 且 copyAudio 假",
        ".mp4",
        1080,
        {"audio_codec_missing": True},
        MODE_REMUX,
        False,
    ),
    ("hevc → transcode", ".mp4", 1080, {"video": "hevc"}, MODE_TRANSCODE, False),
    ("450p 配 480 上限 → direct", ".mp4", 480, {"height": 450}, MODE_DIRECT, False),
    # 扩展名归一在服务层做（`path_extname(...).lower()`，见
    # `VideoStream.get_video_playback_for_absolute_path`），策略这一格拿到的是小写。
    ("大写 .MP4 直接喂给策略 → 不是 mp4 容器 → remux", ".MP4", 1080, {}, MODE_REMUX, True),
    # ★ `formatName` 分段 `trim` 的**两个方向**：`trim_text` 去 BOM、不去 NEL。
    # 这两格是 `trim_text` 与 `str.strip()` 的**分水岭**——照 `strip()` 走，两格都会翻转。
    (
        "格式名 BOM 打头 → JS trim 去它 → 仍是 mp4 容器 → direct",
        ".mp4",
        1080,
        {"format_name": "﻿mp4"},
        MODE_DIRECT,
        False,
    ),
    (
        "格式名尾部 NEL → JS trim 不去它 → 不是 mp4 容器 → remux",
        ".mp4",
        1080,
        {"format_name": "mp4\u0085"},
        MODE_REMUX,
        True,
    ),
]


@pytest.mark.parametrize(
    ("label", "extension", "max_height", "fields", "mode", "copy_audio"), STRATEGY_CASES
)
def test_选策略_逐格(
    label: str, extension: str, max_height: int, fields: dict, mode: str, copy_audio: bool
) -> None:
    """`select_video_playback_strategy`：扩展名 + 探测结果 + 上限 → (mode, copy_audio)。"""
    strategy = select_video_playback_strategy(extension, _probe(**fields), max_height)

    assert (strategy.mode, strategy.copy_audio) == (mode, copy_audio), label


@pytest.mark.parametrize("probe", [None, MediaProbe(has_video=False, has_audio=False)])
def test_选策略_探测为空走transcode(probe: MediaProbe | None) -> None:
    """`probe` 是 `None`（ffprobe 失败）时仍往下走，落到最后一支 `transcode`。"""
    assert select_video_playback_strategy(".mp4", probe, 1080).mode == MODE_TRANSCODE


def test_选策略_没有音轨时audioCompatible为真() -> None:
    """`!probe?.hasAudio` 对 `probe === null` 也是真（`undefined` 取反）——两条路都 copy_audio。"""
    assert select_video_playback_strategy(".mov", _probe(has_audio=False), 1080).copy_audio is True


# ══════════════════════════════════════════════════════════════════════
# 六、三条模式 / 缓存 / 去重
# ══════════════════════════════════════════════════════════════════════


async def test_direct_直接回源文件且不落盘(
    monkeypatch: pytest.MonkeyPatch, workspace: Path
) -> None:
    """`if (strategy.mode === "direct") return filePath`——**一个字节都不写**。

    Why 钉：direct 是"边下边播"最想要的那一格（秒开、零转码）。要是哪天它悄悄
    变成"先转一份再说"，功能还在、体验没了，而没有用例的话没人看得见。
    """

    async def probe(file_path: str):  # noqa: ANN202, ARG001
        return _probe()

    monkeypatch.setattr(video_stream_service, "probe_media_file", probe)
    source = _source_video(workspace)

    result = await _service(workspace).get_video_playback_for_absolute_path(str(source), 1080)

    assert result == source
    assert not (workspace / ".stardust").exists()


async def test_remux_只换容器且argv里是copy(
    monkeypatch: pytest.MonkeyPatch, workspace: Path
) -> None:
    """`.mov + h264` → remux：argv 里 `-c:v copy`，产物落在 `.stardust/.video-streams/`。"""

    async def probe(file_path: str):  # noqa: ANN202, ARG001
        return _probe(format_name="mov")

    monkeypatch.setattr(video_stream_service, "probe_media_file", probe)
    calls: list[list[str]] = []
    monkeypatch.setattr(video_stream_service, "run_ffmpeg", _fake_ffmpeg_writer(calls))
    source = _source_video(workspace, "clip.mov")

    result = await _service(workspace).get_video_playback_for_absolute_path(str(source), 1080)

    argv = calls[0]
    assert argv[argv.index("-c:v") + 1] == "copy"
    assert "-vf" not in argv
    assert argv[argv.index("-c:a") + 1] == "copy"
    # 收尾参数是 `-movflags +faststart -avoid_negative_ts make_zero`——**别数错**：末位是临时文件路径。
    assert argv[-5:-1] == ["-movflags", "+faststart", "-avoid_negative_ts", "make_zero"]
    assert result.parent == _stream_dir(workspace)
    assert len(result.stem) == 12  # md5 前 12 位
    assert result.read_bytes() == b"stream-bytes"


async def test_transcode_argv里是libx264且带偶数对齐的缩放(
    monkeypatch: pytest.MonkeyPatch, workspace: Path
) -> None:
    """`mpeg4/720p` 配上限 481 → transcode：`-vf` 的高度是 **480**（偶数对齐）。"""

    async def probe(file_path: str):  # noqa: ANN202, ARG001
        return _probe(video="mpeg4", height=720)

    monkeypatch.setattr(video_stream_service, "probe_media_file", probe)
    calls: list[list[str]] = []
    monkeypatch.setattr(video_stream_service, "run_ffmpeg", _fake_ffmpeg_writer(calls))
    source = _source_video(workspace)

    await _service(workspace).get_video_playback_for_absolute_path(str(source), 481)

    argv = calls[0]
    assert argv[argv.index("-c:v") + 1] == "libx264"
    assert argv[argv.index("-preset") + 1] == "veryfast"
    assert argv[argv.index("-crf") + 1] == "22"
    assert argv[argv.index("-pix_fmt") + 1] == "yuv420p"
    # 缩放的高度分量取 480 且对齐偶数（`trunc(oh*a/2)*2`）：481 往下收到 480。
    assert argv[argv.index("-vf") + 1] == "scale='trunc(oh*a/2)*2:480'"


async def test_transcode_源不高过上限时只做偶数对齐(
    monkeypatch: pytest.MonkeyPatch, workspace: Path
) -> None:
    """`probe.video.height > maxHeight` 不成立 → 只对齐偶数。"""

    async def probe(file_path: str):  # noqa: ANN202, ARG001
        return _probe(video="mpeg4", height=240)

    monkeypatch.setattr(video_stream_service, "probe_media_file", probe)
    calls: list[list[str]] = []
    monkeypatch.setattr(video_stream_service, "run_ffmpeg", _fake_ffmpeg_writer(calls))
    source = _source_video(workspace)

    await _service(workspace).get_video_playback_for_absolute_path(str(source), 1080)

    assert calls[0][calls[0].index("-vf") + 1] == "scale='trunc(iw/2)*2:trunc(ih/2)*2'"


async def test_没有音轨时argv是_an(monkeypatch: pytest.MonkeyPatch, workspace: Path) -> None:
    """`probe?.hasAudio === false` → `-an`（不写 `-c:a`）。"""
    _force_transcode(monkeypatch)
    calls: list[list[str]] = []
    monkeypatch.setattr(video_stream_service, "run_ffmpeg", _fake_ffmpeg_writer(calls))
    source = _source_video(workspace)

    await _service(workspace).get_video_playback_for_absolute_path(str(source), 480)

    assert "-an" in calls[0]
    assert "-c:a" not in calls[0]


async def test_remux但音轨不安全时重编码音轨(
    monkeypatch: pytest.MonkeyPatch, workspace: Path
) -> None:
    """`copyAudio` 假 → `-c:a aac -b:a 160k -ac 2`。"""

    async def probe(file_path: str):  # noqa: ANN202, ARG001
        return _probe(format_name="mov", audio="opus")

    monkeypatch.setattr(video_stream_service, "probe_media_file", probe)
    calls: list[list[str]] = []
    monkeypatch.setattr(video_stream_service, "run_ffmpeg", _fake_ffmpeg_writer(calls))
    source = _source_video(workspace, "clip.mov")

    await _service(workspace).get_video_playback_for_absolute_path(str(source), 1080)

    argv = calls[0]
    assert argv[argv.index("-c:a") + 1] == "aac"
    assert argv[argv.index("-b:a") + 1] == "160k"
    assert argv[argv.index("-ac") + 1] == "2"


async def test_argv的公共前缀固定(
    monkeypatch: pytest.MonkeyPatch, workspace: Path
) -> None:
    """argv 公共前缀：`-y -hide_banner -loglevel error -i <src>`，再两条 `-map` 取首条视频流与首条音频流。

    音频那条末尾带可选标记（问号），让没有音轨的源文件不因这一句失败。
    """
    _force_transcode(monkeypatch)
    calls: list[list[str]] = []
    monkeypatch.setattr(video_stream_service, "run_ffmpeg", _fake_ffmpeg_writer(calls))
    source = _source_video(workspace)

    await _service(workspace).get_video_playback_for_absolute_path(str(source), 480)

    assert calls[0][:2] == ["-y", "-hide_banner"]
    assert calls[0][2:4] == ["-loglevel", "error"]
    assert calls[0][4] == "-i"
    assert calls[0][5] == str(source)
    assert calls[0][6:10] == ["-map", "0:v:0", "-map", "0:a:0?"]


async def test_第二条请求命中缓存不再跑ffmpeg(
    monkeypatch: pytest.MonkeyPatch, workspace: Path
) -> None:
    """缓存命中那一格：**探测还会再跑**，转码不会。

    ⚠️ 别顺手把探测也缓存了：`probe` 在算键**之前**跑（见
    `VideoStream.get_video_playback_for_absolute_path`），
    而算键要用 stat 出来的字节数/mtime、能不能 direct 要探测结论。
    """
    probes: list[str] = []

    async def probe(file_path: str):  # noqa: ANN202
        probes.append(file_path)
        return _probe(video="mpeg4", height=240)

    monkeypatch.setattr(video_stream_service, "probe_media_file", probe)
    calls: list[list[str]] = []
    monkeypatch.setattr(video_stream_service, "run_ffmpeg", _fake_ffmpeg_writer(calls))
    source = _source_video(workspace)
    service = _service(workspace)

    first = await service.get_video_playback_for_absolute_path(str(source), 480)
    second = await service.get_video_playback_for_absolute_path(str(source), 480)

    assert first == second
    assert len(calls) == 1
    assert len(probes) == 2


async def test_上限变了就是另一个缓存条目(
    monkeypatch: pytest.MonkeyPatch, workspace: Path
) -> None:
    """缓存键里的 `h<maxHeight>`：480 与 1080 是两个文件。"""
    _force_transcode(monkeypatch)
    calls: list[list[str]] = []
    monkeypatch.setattr(video_stream_service, "run_ffmpeg", _fake_ffmpeg_writer(calls))
    source = _source_video(workspace)
    service = _service(workspace)

    low = await service.get_video_playback_for_absolute_path(str(source), 480)
    high = await service.get_video_playback_for_absolute_path(str(source), 1080)

    assert low != high
    assert len(calls) == 2


async def test_文件改过就重转(monkeypatch: pytest.MonkeyPatch, workspace: Path) -> None:
    """缓存键里的"字节数 + mtime"——改了内容必须重来。"""
    _force_transcode(monkeypatch)
    calls: list[list[str]] = []
    monkeypatch.setattr(video_stream_service, "run_ffmpeg", _fake_ffmpeg_writer(calls))
    source = _source_video(workspace)
    service = _service(workspace)

    first = await service.get_video_playback_for_absolute_path(str(source), 480)
    source.write_bytes(b"a different payload entirely")
    os.utime(source, (FIXED_MTIME_SECONDS, FIXED_MTIME_SECONDS))
    second = await service.get_video_playback_for_absolute_path(str(source), 480)

    assert first != second
    assert len(calls) == 2


def test_缓存键的五个分量与分隔符逐字(workspace: Path) -> None:
    """★ 缓存键**本体的形状**：`md5([相对路径, 字节数, mtimeMs, "h<max>", 版本].join(":"))` 的十六进制取前 12 位。

    期望值是在测试里把五个分量按同一格式拼起来再算 md5——
    少一个分量、换一个分隔符、`h` 前缀丢了、版本变了、切片长度变了，这条立刻红。
    mtime 取整秒，两个平台上算出来同形。
    """
    source = _source_video(workspace, payload=FIXED_SOURCE_BYTES)
    os.utime(source, (FIXED_MTIME_SECONDS, FIXED_MTIME_SECONDS))
    service = _service(workspace)
    _stream_dir(workspace).mkdir(parents=True, exist_ok=True)

    path = service._stream_path(
        _stream_dir(workspace), str(source), len(FIXED_SOURCE_BYTES), FIXED_MTIME_MS, 480
    )

    expected_input = ":".join(
        [
            os.path.relpath(str(source), workspace),
            str(len(FIXED_SOURCE_BYTES)),
            FIXED_MTIME_MS_TEXT,
            "h480",
            VIDEO_PLAYBACK_PROFILE_VERSION,
        ]
    )
    assert VIDEO_PLAYBACK_PROFILE_VERSION == "browser-mp4-v1"
    assert path.name == hashlib.md5(expected_input.encode("utf-8")).hexdigest()[:12] + ".mp4"
    # 反方向：分量里任一个变了就换键（"相对路径"这一维换个文件就够）。
    other = _source_video(workspace, "other.mp4", FIXED_SOURCE_BYTES)
    assert (
        service._stream_path(
            _stream_dir(workspace),
            str(other),
            len(FIXED_SOURCE_BYTES),
            FIXED_MTIME_MS,
            480,
        )
        != path
    )


# ══════════════════════════════════════════════════════════════════════
# 四之二、`cacheRoot` 支（`streamDir` 选择 / 命中触摸 / prune 两条）
#    ——资产中心的播放路由从这里进来
# ══════════════════════════════════════════════════════════════════════


def _asset_center_root(tmp_path: Path) -> Path:
    """资产中心根：`cacheRoot = join(root, ".video-streams")`。"""
    root = tmp_path / "asset-center-root"
    root.mkdir(parents=True, exist_ok=True)
    return root


def test_cacheRoot_键的路径分量改走绝对路径(workspace: Path, tmp_path: Path) -> None:
    """缓存键的第 1 分量：**设了 `cacheRoot` 用 `path.resolve(filePath)`
    （绝对），没设才用 `path.relative(baseDir, filePath)`**。

    改坏：两个都算相对路径 → 同一个源经两条路落同一份缓存，红。
    期望值是在测试里把五个分量按同一格式拼起来再算 md5。
    """
    source = _source_video(workspace, payload=FIXED_SOURCE_BYTES)
    os.utime(source, (FIXED_MTIME_SECONDS, FIXED_MTIME_SECONDS))
    service = _service(workspace)

    with_root = service._stream_path(
        tmp_path / "cache",
        str(source),
        len(FIXED_SOURCE_BYTES),
        FIXED_MTIME_MS,
        480,
        cache_root=Path(tmp_path / "cache"),
    )
    expected_abs = ":".join(
        [
            os.path.abspath(str(source)),
            str(len(FIXED_SOURCE_BYTES)),
            FIXED_MTIME_MS_TEXT,
            "h480",
            VIDEO_PLAYBACK_PROFILE_VERSION,
        ]
    )
    assert with_root.name == (
        hashlib.md5(expected_abs.encode("utf-8")).hexdigest()[:12] + ".mp4"
    )
    # 不设 `cacheRoot` 时走相对路径那一支。
    without_root = service._stream_path(
        _stream_dir(workspace), str(source), len(FIXED_SOURCE_BYTES), FIXED_MTIME_MS, 480
    )
    assert without_root.name != with_root.name


async def test_cacheRoot_产物落cacheRoot不落工作区(
    monkeypatch: pytest.MonkeyPatch, workspace: Path, tmp_path: Path
) -> None:
    """`streamDir = cacheRoot ?? join(baseDir, ".stardust", ".video-streams")`。

    改坏：设了 `cacheRoot` 还往工作区写 → 资产中心的缓存混进用户工作区，红。
    """
    _force_transcode(monkeypatch)
    calls: list[list[str]] = []
    monkeypatch.setattr(video_stream_service, "run_ffmpeg", _fake_ffmpeg_writer(calls))
    source = _source_video(workspace)
    service = _service(workspace)
    cache_root = tmp_path / "asset-center-root" / ".video-streams"

    produced = await service.get_video_playback_for_absolute_path(
        str(source), 480, cache_root=cache_root
    )

    assert produced.parent == cache_root
    assert produced.exists()
    assert not _stream_dir(workspace).exists()


async def test_cacheRoot_命中时触摸mtime(
    monkeypatch: pytest.MonkeyPatch, workspace: Path, tmp_path: Path
) -> None:
    """命中那支的 `os.utime(stream_path, (now, now))`（触摸 mtime）。

    Why 要触摸：prune 按 mtime 排"最近 5 条"，不触摸的话**刚被读过的**那份会被
    当成最老的删掉——删完下一次请求又要重转，正是 LRU 该防的事。
    """
    _force_transcode(monkeypatch)
    calls: list[list[str]] = []
    monkeypatch.setattr(video_stream_service, "run_ffmpeg", _fake_ffmpeg_writer(calls))
    source = _source_video(workspace)
    service = _service(workspace)
    cache_root = tmp_path / "asset-center-root" / ".video-streams"
    old = FIXED_MTIME_SECONDS - 10_000

    produced = await service.get_video_playback_for_absolute_path(
        str(source), 480, cache_root=cache_root
    )
    os.utime(produced, (old, old))
    before = produced.stat().st_mtime

    again = await service.get_video_playback_for_absolute_path(
        str(source), 480, cache_root=cache_root
    )

    assert again == produced
    assert len(calls) == 1  # 第二次没重转
    assert again.stat().st_mtime > before


async def test_cacheRoot_prune只留5条最新(
    monkeypatch: pytest.MonkeyPatch, workspace: Path, tmp_path: Path
) -> None:
    """`pruneAssetCenterVideoCache`：`completed.slice(5)` 全删（只留 5 条最新）。

    造 7 份已完成的缓存（mtime 依次递增）→ 走一次请求 → 只剩**5** 条，
    且删掉的是最老的 3 份里除当前那份之外的两份。
    """
    _force_transcode(monkeypatch)
    calls: list[list[str]] = []
    monkeypatch.setattr(video_stream_service, "run_ffmpeg", _fake_ffmpeg_writer(calls))
    source = _source_video(workspace)
    service = _service(workspace)
    cache_root = tmp_path / "asset-center-root" / ".video-streams"
    cache_root.mkdir(parents=True, exist_ok=True)
    for index in range(7):
        old = cache_root / f"{index:012x}.mp4"
        old.write_bytes(b"old")
        os.utime(old, (FIXED_MTIME_SECONDS + index, FIXED_MTIME_SECONDS + index))

    produced = await service.get_video_playback_for_absolute_path(
        str(source), 480, cache_root=cache_root
    )

    remaining = sorted(path.name for path in cache_root.glob("*.mp4"))
    assert len(remaining) == ASSET_CENTER_VIDEO_CACHE_MAX_ENTRIES == 5
    assert produced.name in remaining  # 当前这一份受保护
    assert "000000000000.mp4" not in remaining  # 最老的那份被删


async def test_cacheRoot_prune清二十四小时前的废弃tmp(
    monkeypatch: pytest.MonkeyPatch, workspace: Path, tmp_path: Path
) -> None:
    """`staleTemps`：`^[a-f\\d]{12}\\.mp4\\.[0-9a-f-]+\\.tmp\\.mp4$` 且
    `now - mtimeMs >= 24h`。**不到 24 小时的 tmp 不许动**（可能在飞）。"""
    _force_transcode(monkeypatch)
    calls: list[list[str]] = []
    monkeypatch.setattr(video_stream_service, "run_ffmpeg", _fake_ffmpeg_writer(calls))
    source = _source_video(workspace)
    service = _service(workspace)
    cache_root = tmp_path / "asset-center-root" / ".video-streams"
    cache_root.mkdir(parents=True, exist_ok=True)
    now = time.time()
    stale = cache_root / "abcdef012345.mp4.11111111-2222-3333-4444-555555555555.tmp.mp4"
    fresh = cache_root / "abcdef012345.mp4.99999999-2222-3333-4444-555555555555.tmp.mp4"
    stale.write_bytes(b"stale")
    fresh.write_bytes(b"fresh")
    os.utime(stale, (now - 90_000, now - 90_000))  # 25 小时前
    os.utime(fresh, (now - 60, now - 60))

    await service.get_video_playback_for_absolute_path(
        str(source), 480, cache_root=cache_root
    )

    assert not stale.exists()
    assert fresh.exists()
    assert ASSET_CENTER_VIDEO_TEMP_MAX_AGE_MS == 24 * 60 * 60 * 1_000


async def test_cacheRoot没设就不跑prune(
    monkeypatch: pytest.MonkeyPatch, workspace: Path
) -> None:
    """★ 那两支的**门**是 `if (cacheRoot)`：没设 `cacheRoot` 时不跑 prune，
    **一条缓存都不该动**——工作区 `.stardust/.video-streams` 是用户的，
    按"只留 5 条"删会真丢东西。改坏：无条件 prune → 这一格红。"""
    _force_transcode(monkeypatch)
    calls: list[list[str]] = []
    monkeypatch.setattr(video_stream_service, "run_ffmpeg", _fake_ffmpeg_writer(calls))
    source = _source_video(workspace)
    service = _service(workspace)
    stream_dir = _stream_dir(workspace)
    stream_dir.mkdir(parents=True, exist_ok=True)
    keepers = [stream_dir / f"{index:012x}.mp4" for index in range(7)]
    for index, keeper in enumerate(keepers):
        keeper.write_bytes(b"old")
        os.utime(keeper, (FIXED_MTIME_SECONDS + index, FIXED_MTIME_SECONDS + index))

    await service.get_video_playback_for_absolute_path(str(source), 480)

    assert all(keeper.exists() for keeper in keepers)  # 一条都没被删


async def test_并发同一段视频只转一次(
    monkeypatch: pytest.MonkeyPatch, workspace: Path
) -> None:
    """去重表（`inflightVideoStreams`）——**这是"边下边播"的前提**。

    三个客户端同时打开同一段视频、跑三次 ffmpeg，会把机器吃干：只跑一次，
    另外两个等同一份结果。这里用一道闸把第一次生成卡住，第二个请求必须在等。
    """
    _force_transcode(monkeypatch)
    calls: list[list[str]] = []
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_ffmpeg(args, *, timeout_ms: int = 0):  # noqa: ANN001, ARG001
        calls.append([str(argument) for argument in args])
        started.set()
        await release.wait()
        Path(args[-1]).write_bytes(b"stream-bytes")

    monkeypatch.setattr(video_stream_service, "run_ffmpeg", slow_ffmpeg)
    source = _source_video(workspace)
    service = _service(workspace)

    first = asyncio.create_task(service.get_video_playback_for_absolute_path(str(source), 480))
    await started.wait()
    second = asyncio.create_task(service.get_video_playback_for_absolute_path(str(source), 480))
    await asyncio.sleep(0)  # 让第二个请求走到去重表
    release.set()
    first_result, second_result = await asyncio.gather(first, second)

    assert first_result == second_result
    assert len(calls) == 1


async def test_去重表用过就删(monkeypatch: pytest.MonkeyPatch, workspace: Path) -> None:
    """`finally(() => delete)`：失败也要删，否则这段视频**永远**走不到生成。"""
    _force_transcode(monkeypatch)

    async def failing_ffmpeg(args, *, timeout_ms: int = 0):  # noqa: ANN001, ARG001
        raise FfmpegNotFoundError("ffmpeg", "nope.exe")

    monkeypatch.setattr(video_stream_service, "run_ffmpeg", failing_ffmpeg)
    source = _source_video(workspace)
    service = _service(workspace)

    with pytest.raises(FfmpegNotFoundError):
        await service.get_video_playback_for_absolute_path(str(source), 480)

    # 删掉是在任务收尾的回调里做的，而那个回调**先于**在等的请求被唤醒
    # （`add_done_callback` 早于 `asyncio.shield` 注册），所以这里读到的就是终态。
    assert service._inflight == {}


async def test_转码走的是缩略图那道作业门(
    monkeypatch: pytest.MonkeyPatch, workspace: Path
) -> None:
    """★ `this.runThumbnailJob(...)`——**共用**缩略图那道作业门，不另起一道。

    手法：把并发压到 1、队伍压到 0，先占住那唯一一个名额，再发视频流请求
    ——它必须拿到忙（= 它排的是**同一个**信号量）。另起一道门的世界里，
    这条用例会**绿着走过去**（拿到 200）。
    """
    monkeypatch.setenv(ENV_MAX_CONCURRENT_JOBS, "1")
    monkeypatch.setenv(ENV_MAX_QUEUED_JOBS, "0")
    _force_transcode(monkeypatch)
    monkeypatch.setattr(video_stream_service, "run_ffmpeg", _fake_ffmpeg_writer([]))
    source = _source_video(workspace)
    service = _service(workspace)

    release = await get_thumbnail_service(workspace).thumbnail_jobs.acquire()
    try:
        with pytest.raises(ThumbnailBusyError):
            await service.get_video_playback_for_absolute_path(str(source), 480)
    finally:
        release()


async def test_生成失败时临时文件被清掉(
    monkeypatch: pytest.MonkeyPatch, workspace: Path
) -> None:
    """`unlink(tempPath).catch(() => {})`——半截文件不许留在缓存目录里。

    Why 钉：`*.tmp.mp4` 不会被当缓存命中（名字不同），但它会一直躺在那儿，
    下一次生成再添一个——攒起来没人清。
    """
    _force_transcode(monkeypatch)

    async def failing_ffmpeg(args, *, timeout_ms: int = 0):  # noqa: ANN001, ARG001
        Path(args[-1]).write_bytes(b"half a stream")
        raise FfmpegNotFoundError("ffmpeg", "nope.exe")

    monkeypatch.setattr(video_stream_service, "run_ffmpeg", failing_ffmpeg)
    source = _source_video(workspace)

    with pytest.raises(FfmpegNotFoundError):
        await _service(workspace).get_video_playback_for_absolute_path(str(source), 480)

    assert list(_stream_dir(workspace).iterdir()) == []


async def test_生成失败会记一条日志(
    monkeypatch: pytest.MonkeyPatch, workspace: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """失败**不许静默**——`logThumbnailPerf` 那格在 `error` 非空时必记。"""
    _force_transcode(monkeypatch)

    async def failing_ffmpeg(args, *, timeout_ms: int = 0):  # noqa: ANN001, ARG001
        raise FfmpegNotFoundError("ffmpeg", "nope.exe")

    monkeypatch.setattr(video_stream_service, "run_ffmpeg", failing_ffmpeg)
    source = _source_video(workspace)

    with caplog.at_level("WARNING"):
        with pytest.raises(FfmpegNotFoundError):
            await _service(workspace).get_video_playback_for_absolute_path(str(source), 480)

    messages = [record.getMessage() for record in caplog.records]
    assert any("[perf] stardust:thumbnail:generate" in message for message in messages)
    assert any("mediaType=video-stream" in message for message in messages)


async def test_赢家已经在了就用自己的临时文件换他的(
    monkeypatch: pytest.MonkeyPatch, workspace: Path
) -> None:
    """`os.rename` 目标存在就失败 → 看一眼赢家在不在。

    Why 用 `os.rename` 而不是 `os.replace`：Windows 上 `os.rename` 目标存在就
    报 EEXIST（`os.replace` 则静默覆盖），`generate_video_stream` 正是吃这个差异。那条
    Linux 上不会自己发生，所以这里把"改名撞上已存在的目标"**显式**造出来
    （按 Windows 那条语义 patch），否则这条用例只在 Windows 上才有意义、在别处是假绿。
    """
    _force_transcode(monkeypatch)
    source = _source_video(workspace)
    service = _service(workspace)
    winner = _pre_compute_stream_path(service, source, 480)
    real_rename = os.rename

    async def ffmpeg_that_loses_the_race(args, *, timeout_ms: int = 0):  # noqa: ANN001, ARG001
        Path(args[-1]).write_bytes(b"loser bytes")
        winner.write_bytes(b"winner bytes")  # 对手抢在这一刻落地

    def rename_like_node(src, dst):  # noqa: ANN001
        if Path(dst).exists():
            raise OSError(errno.EEXIST, "File exists", str(dst))
        real_rename(src, dst)

    monkeypatch.setattr(video_stream_service, "run_ffmpeg", ffmpeg_that_loses_the_race)
    monkeypatch.setattr(video_stream_service.os, "rename", rename_like_node)

    result = await service.get_video_playback_for_absolute_path(str(source), 480)

    assert result == winner
    assert result.read_bytes() == b"winner bytes"  # 用他的，不用我的
    assert [path.name for path in _stream_dir(workspace).iterdir()] == [winner.name]


async def test_改名失败但赢家也不在_照抛(
    monkeypatch: pytest.MonkeyPatch, workspace: Path
) -> None:
    """反方向：改名失败**且**目标不在 → 那是真失败，不许假装成功。"""

    async def ffmpeg(args, *, timeout_ms: int = 0):  # noqa: ANN001, ARG001
        Path(args[-1]).write_bytes(b"stream-bytes")

    def rename_always_fails(src, dst):  # noqa: ANN001, ARG001
        raise OSError(errno.EACCES, "Permission denied", str(dst))

    _force_transcode(monkeypatch)
    monkeypatch.setattr(video_stream_service, "run_ffmpeg", ffmpeg)
    monkeypatch.setattr(video_stream_service.os, "rename", rename_always_fails)
    source = _source_video(workspace)

    with pytest.raises(VideoStreamGenerationFailedError):
        await _service(workspace).get_video_playback_for_absolute_path(str(source), 480)


# ══════════════════════════════════════════════════════════════════════
# 七、拒绝那一族
# ══════════════════════════════════════════════════════════════════════


async def test_文件不在与不是文件都是404(workspace: Path) -> None:
    """`stat` 那一段：ENOENT 与"不是普通文件"都抛 `VideoStreamSourceNotFoundError`。"""
    service = _service(workspace)
    (workspace / "media" / "a-directory.mp4").mkdir()

    with pytest.raises(VideoStreamSourceNotFoundError):
        await service.get_video_playback_for_absolute_path(str(workspace / "nope.mp4"), 480)

    with pytest.raises(VideoStreamSourceNotFoundError):
        await service.get_video_playback_for_absolute_path(
            str(workspace / "media" / "a-directory.mp4"), 480
        )


async def test_越界那句是去掉路径的版本(workspace: Path) -> None:
    """`VideoStreamPathTraversalError` 的文案是 `检测到路径越界`——**不是**带路径那句。

    `canvas.asset_center.workspace_path.WorkspacePaths.safe_resolve` 抛的是
    `检测到路径越界：<rel>`；`VideoStream._safe_resolve` 收成固定这一句。
    两句只差一个冒号——写错了没人看得出。
    """
    with pytest.raises(VideoStreamPathTraversalError) as raised:
        await _service(workspace).get_video_stream("../../etc/passwd", 480)

    assert str(raised.value) == "检测到路径越界"


async def test_重复path参数也走越界那一格(workspace: Path) -> None:
    """`?path=a&path=b` → 数组 → `path.resolve(baseDir, ["a","b"])` 抛 `TypeError`
    → 被 `VideoStream._safe_resolve` 的 catch 收成 400「检测到路径越界」。
    """
    with pytest.raises(VideoStreamPathTraversalError):
        await _service(workspace).get_video_stream(["a", "b"], 480)  # type: ignore[arg-type]


async def test_扩展名不是视频_句子里带扩展名(workspace: Path) -> None:
    """`Unsupported file type for video stream: ${ext}`。"""
    note = workspace / "media" / "note.txt"
    note.write_text("hello", encoding="utf-8")

    with pytest.raises(VideoStreamUnsupportedTypeError) as raised:
        await _service(workspace).get_video_playback_for_absolute_path(str(note), 480)

    assert str(raised.value) == "Unsupported file type for video stream: .txt"


async def test_图片也不走这条路由(workspace: Path) -> None:
    """★ `.png` 不是这条路的输入（`EXT_TYPE_MAP` 只认 video 那几个）。"""
    picture = workspace / "media" / "picture.png"
    picture.write_bytes(b"\x89PNG\r\n\x1a\n")

    with pytest.raises(VideoStreamUnsupportedTypeError) as raised:
        await _service(workspace).get_video_playback_for_absolute_path(str(picture), 480)

    assert str(raised.value) == "Unsupported file type for video stream: .png"


async def test_ffmpeg没配_在探测之前就报错(
    monkeypatch: pytest.MonkeyPatch, workspace: Path
) -> None:
    """★ 没配 ffmpeg → **明确报错 + 告诉人改哪个变量**，绝不静默。

    Why 卡在"探测之前"：`probe` 的失败会被吞成 `None`——
    要是没配 ffmpeg 也从那条路走，一个能直接播的 mp4 会一路走到转码才失败，
    人看到的是"转换失败"，看不到"你得设 `FFMPEG_PATH`"。
    """
    hide_bundled_tools(monkeypatch)
    monkeypatch.delenv(ENV_FFMPEG_PATH, raising=False)
    probed: list[str] = []

    async def probe(file_path: str):  # noqa: ANN202
        probed.append(file_path)
        return _probe()

    monkeypatch.setattr(video_stream_service, "probe_media_file", probe)
    source = _source_video(workspace)

    with pytest.raises(FfmpegNotConfiguredError) as raised:
        await _service(workspace).get_video_playback_for_absolute_path(str(source), 480)

    assert "FFMPEG_PATH" in str(raised.value)
    assert probed == []  # 一次探测都没发出去


async def test_ffmpeg路径没了_原样上抛不裹成生成失败(
    monkeypatch: pytest.MonkeyPatch, workspace: Path
) -> None:
    """工具不在**不套**"视频流生成失败"那层壳（直接上抛 `FfmpegNotFoundError`）。

    裹上去的世界里，出网是 404「生成失败」，而"该设哪个变量"被埋在里层——
    那种看不见的失败正是要防的。
    """
    _force_transcode(monkeypatch)

    async def missing_ffmpeg(args, *, timeout_ms: int = 0):  # noqa: ANN001, ARG001
        raise FfmpegNotFoundError("ffmpeg", "nope.exe")

    monkeypatch.setattr(video_stream_service, "run_ffmpeg", missing_ffmpeg)
    source = _source_video(workspace)

    with pytest.raises(FfmpegNotFoundError):
        await _service(workspace).get_video_playback_for_absolute_path(str(source), 480)


async def test_ffmpeg跑失败_裹成生成失败且带原话(
    monkeypatch: pytest.MonkeyPatch, workspace: Path
) -> None:
    r"""`NotFoundError(\`视频流生成失败：${err.message}\`)`。"""
    _force_transcode(monkeypatch)

    async def broken_ffmpeg(args, *, timeout_ms: int = 0):  # noqa: ANN001, ARG001
        raise RuntimeError("Invalid data found when processing input")

    monkeypatch.setattr(video_stream_service, "run_ffmpeg", broken_ffmpeg)
    source = _source_video(workspace)

    with pytest.raises(VideoStreamGenerationFailedError) as raised:
        await _service(workspace).get_video_playback_for_absolute_path(str(source), 480)

    assert str(raised.value) == (
        "视频流生成失败：Invalid data found when processing input"
    )


async def test_探测失败不拦住出片(monkeypatch: pytest.MonkeyPatch, workspace: Path) -> None:
    """★ `probe` 回 `None` 是"没有元数据"，**不是**错误：仍走 transcode 兜底出片。

    Why 钉：把 `None` 升级成 500 是最顺手、也最贵的那个错——它会把一批
    能播的文件拦在门外（而对它们只是"多转一次"）。
    """

    async def probe(file_path: str):  # noqa: ANN202, ARG001
        return None

    monkeypatch.setattr(video_stream_service, "probe_media_file", probe)
    calls: list[list[str]] = []
    monkeypatch.setattr(video_stream_service, "run_ffmpeg", _fake_ffmpeg_writer(calls))
    source = _source_video(workspace)

    result = await _service(workspace).get_video_playback_for_absolute_path(str(source), 480)

    assert result.exists()
    assert "-c:v" in calls[0]


async def test_通用ffprobe门满_探测也回None不是500(
    monkeypatch: pytest.MonkeyPatch, workspace: Path
) -> None:
    """★ `run_ffprobe` 过通用 ffprobe 门之后，"队伍满了/等超时"必须与"ffprobe 跑失败"
    **同一个出口** —— 回 `None`。

    Why 钉：`run_ffprobe_json` 的 catch 收两族异常（`FfmpegError` 与门那一族的
    `AsyncSemaphoreError`），门里那一族同样被吞成 `None`。只收 `FfmpegError` 的话，
    "队伍满了"会从"没有元数据"变成一次 500——一次排队就能把能播的文件拦在门外
    （同 `test_探测失败不拦住出片`）。

    改坏了怎么红：把 `run_ffprobe_json` 的 `except` 改回 `(FfmpegError,)` ⇒
    这里当场冒 `AsyncSemaphoreQueueFullError`（它不是 `FfmpegError` 的子类）。
    """
    # 两道通用门是进程级状态：先清掉，上面那两个 env 才轮得到生效。
    monkeypatch.setattr(ffmpeg_tools, "_JOB_GATES", {})
    monkeypatch.setenv(ffmpeg_tools.ENV_FFPROBE_MAX_CONCURRENT_JOBS, "1")
    monkeypatch.setenv(ffmpeg_tools.ENV_FFPROBE_MAX_QUEUED_JOBS, "0")
    gate = ffmpeg_tools.job_gate(TOOL_FFPROBE)
    assert (gate.limit, gate.max_queue) == (1, 0)
    # 为什么"两族都要收"不是啰嗦：门那一族**不是** `FfmpegError` 的子类。
    assert not issubclass(AsyncSemaphoreQueueFullError, FfmpegError)

    release = asyncio.Event()

    async def hold() -> None:
        async def job() -> None:
            await release.wait()

        await gate.run(job)

    holding = asyncio.create_task(hold())
    await asyncio.sleep(0)
    assert gate.snapshot().active_count == 1

    source = _source_video(workspace)
    assert await video_stream_service.run_ffprobe_json(str(source)) is None
    assert await video_stream_service.probe_media_file(str(source)) is None
    # 两枪都是"当场拒"（队限 0），不是"等"。
    assert gate.snapshot().rejected_count == 2

    release.set()
    await holding
    assert gate.snapshot().active_count == 0


# ══════════════════════════════════════════════════════════════════════
# 八、真 ffmpeg（没配好那两三个变量就 skip）
# ══════════════════════════════════════════════════════════════════════


def _require_real(configured: str | None, env_name: str) -> str:
    """导入本模块时解析出来了吗 —— 没有就 **skip**（不猜路径、不回落 PATH）。"""
    if configured is None:
        pytest.skip(f"{env_name} is unset and no bundled copy; the real-run cases are skipped")
    return configured


def _real_ffmpeg(monkeypatch: pytest.MonkeyPatch) -> None:
    """把 ffmpeg 指回机器上真配的那一份（覆盖 autouse 塞进来的假路径）。"""
    monkeypatch.setenv(ENV_FFMPEG_PATH, _require_real(REAL_FFMPEG_PATH, ENV_FFMPEG_PATH))


def _real_ffprobe(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_FFPROBE_PATH, _require_real(REAL_FFPROBE_PATH, ENV_FFPROBE_PATH))


async def test_真ffmpeg_转码出真mp4且moov在前(
    monkeypatch: pytest.MonkeyPatch, workspace: Path
) -> None:
    """★ 真跑：h264/240p 素材 + 上限 144 → **真转码** → 产物结构与缩放都验。

    缩放用 `mp4_video_size`（纯 Python 读 `avc1`）验：只看 argv 带了 `-vf` 不等于
    它真的生效了。`moov` 在 `mdat` 前面是 `-movflags +faststart` 的全部意义
    ——也是"边下边播"能秒开的前提。
    """
    require_ffmpeg()
    _real_ffmpeg(monkeypatch)
    source = make_h264_video(workspace / "media" / "real.mp4")

    result = await _service(workspace).get_video_playback_for_absolute_path(str(source), 144)

    assert result != source
    assert result.parent == _stream_dir(workspace)
    data = result.read_bytes()
    assert len(data) > 1000
    box_names = [name for name, _ in mp4_top_level_boxes(data)]
    assert box_names[0] == "ftyp", box_names
    assert "moov" in box_names and "mdat" in box_names
    assert box_names.index("moov") < box_names.index("mdat"), box_names
    # 320x240 收到高 144：`trunc(oh*a/2)*2` 里的 `a` 是**源**的显示宽高比
    # ⇒ 宽 = trunc(144 * (320/240) / 2) * 2 = **192**（保比例，不是 320）。
    # 期望值来自对真实产物的测量（`mp4_video_size`），不是按公式推的。
    assert mp4_video_size(data) == (192, 144)


async def test_真ffmpeg_能直接播的源文件原样出(
    monkeypatch: pytest.MonkeyPatch, workspace: Path
) -> None:
    """★ `direct` 那一格真跑：h264/yuv420p/mp4 且高 ≤ 上限 → **源文件直接返回，零落盘**。

    这条要真 ffprobe（判 direct 靠探测结论）：没配 `FFPROBE_PATH` 就 skip。
    """
    require_ffmpeg()
    _real_ffmpeg(monkeypatch)
    _real_ffprobe(monkeypatch)
    source = make_h264_video(workspace / "media" / "h264.mp4")

    result = await _service(workspace).get_video_playback_for_absolute_path(str(source), 1080)

    assert result == source
    assert not (workspace / ".stardust").exists()


async def test_真ffmpeg_探测真出结论(monkeypatch: pytest.MonkeyPatch, workspace: Path) -> None:
    """真 ffprobe 的探测结论本身：mpeg4 素材要被认成 video / 无音轨 / 320x240 / 10fps。

    Why 单开一格：这条只问"探测到的东西对不对"（`probe_media_file` 的出口形状），
    失败时一眼看得出是探测错还是策略错。
    """
    require_ffprobe()
    _real_ffmpeg(monkeypatch)  # 素材也得用真 ffmpeg 造
    _real_ffprobe(monkeypatch)
    source = make_test_video(workspace / "media" / "mpeg4.mp4")

    probe = await video_stream_service.probe_media_file(str(source))

    assert probe is not None
    assert probe.has_video is True
    assert probe.has_audio is False
    assert probe.video is not None
    assert probe.video.codec == "mpeg4"
    assert probe.video.pixel_format == "yuv420p"
    assert (probe.video.width, probe.video.height) == (320.0, 240.0)
    assert probe.video.fps == 10.0
    assert probe.format is not None
    assert "mp4" in probe.format.format_name


async def test_真ffmpeg_源是真垃圾字节时探测吞掉失败但转码会真失败(
    monkeypatch: pytest.MonkeyPatch, workspace: Path
) -> None:
    """★ 两格一起钉：① 探测失败**不抛**（吞成 `None`）；② 真转不了 → 404 + 清场。

    源是垃圾字节：ffprobe 什么都解不出来 → `probe` 回 `None` → `transcode` 兜底
    → libx264 也不认这段输入 → `VideoStreamGenerationFailedError`（出网 404
    「视频流生成失败：<ffmpeg 的报错文案>」）。
    """
    require_ffmpeg()
    _real_ffmpeg(monkeypatch)
    _real_ffprobe(monkeypatch)
    junk = workspace / "media" / "junk.mp4"
    junk.write_bytes(b"this is not a video at all" * 4)

    assert await video_stream_service.probe_media_file(str(junk)) is None

    with pytest.raises(VideoStreamGenerationFailedError):
        await _service(workspace).get_video_playback_for_absolute_path(str(junk), 480)

    # 真失败之后：缓存目录是空的（临时文件被收掉，也没有别的残留）。
    assert list(_stream_dir(workspace).iterdir()) == []


def test_没配ffprobe时那格会走成没有元数据(
    monkeypatch: pytest.MonkeyPatch, workspace: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """★ 已知形态：`FFPROBE_PATH` 没配 → `run_ffprobe` 抛的那句「要设 FFPROBE_PATH」
    被 `run_ffprobe_json` 的 `except FfmpegError` 收成
    **一条 debug 日志 + `None`**（= 没有元数据）。

    ⚠️ 这条用例钉的是**形态**、不是理想行为：它与"文件解不开"在这一格长得一样
    （区别只在 debug 日志里）。为什么现在这样收：`run_ffprobe_json` 把"未配置"
    与"解不开"收进同一个出口（都回 `None`）。本仓库的 ffmpeg 那格是在**进探测之前**
    就拦（`_require_ffmpeg`），ffprobe 这一格拦不住。
    **哪天把它改掉（改成响亮报错），这条用例就该翻红并改写。**
    """
    # `delenv` 单独造不出"没配 ffprobe"（随包那份会兜底）⇒ 只把 ffprobe 藏掉。
    hide_bundled_tools(monkeypatch, keep=(TOOL_FFMPEG,))
    monkeypatch.delenv(ENV_FFPROBE_PATH, raising=False)
    source = _source_video(workspace)

    with caplog.at_level(logging.DEBUG):
        assert asyncio.run(video_stream_service.probe_media_file(str(source))) is None

    messages = [record.getMessage() for record in caplog.records]
    # "为什么是 None"必须留在某处：日志里得看得出缺的是哪个变量。
    assert any("FFPROBE_PATH" in message for message in messages), messages
