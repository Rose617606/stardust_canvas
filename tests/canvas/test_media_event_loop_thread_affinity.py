"""事件循环约定：audio_peaks / video_stream 的**跨文件同步调用**必须在 worker 线程跑。

## 为什么单独一个文件

P2「阻塞 I/O 六类残留」第三类：这两条服务里的

- `thumbnail_service._safe_resolve`（内部两次 `os.path.realpath`，lstat 语义）；
- `ffmpeg_executable()`（包内目录 `Path.is_file()` ＋ `shutil.which` 探 PATH）；
- `_require_ffmpeg()` → 上面那一格；

改前都直接写在 `async def` 体内。`异步阻塞 I/O 检查脚本` 的
docstring 明说**跨文件同步方法不追**（AST 不解接收者类型），所以机器闸
对这两个文件改前改后都是 clean——`clean` 不能当"这一格已经清了"的证据。

这五个哨兵钉的是**线程归属**本身：进函数时记下 `threading.get_ident()`，
与**事件循环线程**（测试协程里取的 id）比。谁把 `await asyncio.to_thread(...)`
改回直调（或把实参在循环线程上先算掉），这里立刻红。

## 怎么红（变异核对）

- 把任一格改回 `func()` 直调 ⇒ 记录到的 id == 循环线程 id ⇒ 断言失败；
- 把这格删掉不再调用 ⇒ `records` 为空 ⇒ "哨兵无牙"断言失败（不会静默通过）；
- 改成别的线程承载（`run_in_executor` 等）⇒ 仍然合法：判据是"不在循环线程上"，
  不是"必须走 to_thread"。

## 与产品的关系

只测试，不改产品。五个用例对应五个调用点：

| # | 入口 | 被观察的同步函数 |
|---|---|---|
| 1 | `AudioPeaks.get_audio_peaks` | `Thumbnail._safe_resolve` |
| 2 | `AudioPeaks._generate_audio_peaks`（经 `get_audio_peaks`） | `ffmpeg_executable` |
| 3 | `VideoStream.get_video_stream` | `VideoStream._safe_resolve` |
| 4 | `VideoStream.get_video_playback_for_absolute_path` | `_require_ffmpeg` |
| 5 | `VideoStream.generate_video_stream` | `_require_ffmpeg` |

另有一条 **ticker/barrier**（第六个用例）：ident 只证明"函数在别的线程"，
不证明"await 真的把控制权还给了 loop"。那条把 `_safe_resolve` 换成 sleep 0.06
的假件，loop 上开 ticker，断言 await 期间 ticks >= 3——直调版本会把 loop 卡满
60ms，ticks 为 0。
"""

from __future__ import annotations

import asyncio
import os
import struct
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from canvas import audio_peaks_service, video_stream_service
from canvas.audio_peaks_service import AudioPeaks
from canvas.ffmpeg_tools import ENV_FFMPEG_PATH
from canvas.thumbnail_service import Thumbnail, ThumbnailSourceNotFoundError
from canvas.video_stream_service import (
    MODE_TRANSCODE,
    VideoPlaybackStrategy,
    VideoStream,
    VideoStreamSourceNotFoundError,
)

# `run_ffmpeg_pcm` 的假货：5 个样本，够 `bucket_pcm_int16` 切一遍。
_PCM_SAMPLES = [0, 1000, -1000, 32767, -32768]
_FAKE_FFMPEG = "fake-ffmpeg-for-tests"


def _assert_all_off_loop(
    records: list[int], loop_thread_id: int, label: str
) -> None:
    """`records` 必须非空（哨兵真的被调用过），且每一次都不在循环线程上。"""
    assert records, f"{label} 没被调用——哨兵无牙，这一格不能算过"
    assert all(thread_id != loop_thread_id for thread_id in records), (
        f"{label} 仍在事件循环线程上执行：calls={records} loop={loop_thread_id}"
    )


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "workspace"
    (ws / "media").mkdir(parents=True)
    return ws


@pytest.fixture
def audio_service(workspace: Path) -> AudioPeaks:
    return AudioPeaks(Thumbnail(workspace))


@pytest.fixture
def video_service(workspace: Path) -> VideoStream:
    return VideoStream(workspace)


# ══════════════════════════════════════════════════════════════════════
# 波形：两格
# ══════════════════════════════════════════════════════════════════════


async def test_波形_get_audio_peaks_的_safe_resolve_在worker线程(
    monkeypatch: pytest.MonkeyPatch, audio_service: AudioPeaks
) -> None:
    """`get_audio_peaks` 里的 `_safe_resolve`（跨文件 → `media_files.safe_resolve`）。

    源文件故意不存在：`_safe_resolve` 跑完紧接着 stat 就 404，用例不必碰 ffmpeg。
    """
    records: list[int] = []
    loop_thread_id = threading.get_ident()
    original = Thumbnail._safe_resolve

    def spy(self, rel_path: str) -> str:  # noqa: ANN001 —— 与原型同形
        records.append(threading.get_ident())
        return original(self, rel_path)

    monkeypatch.setattr(Thumbnail, "_safe_resolve", spy)

    with pytest.raises(ThumbnailSourceNotFoundError):
        await audio_service.get_audio_peaks("media/missing.wav", 200)

    _assert_all_off_loop(records, loop_thread_id, "Thumbnail._safe_resolve")


async def test_波形_generate_的_ffmpeg_executable_在worker线程(
    monkeypatch: pytest.MonkeyPatch, audio_service: AudioPeaks
) -> None:
    """`_generate_audio_peaks` 里的 `ffmpeg_executable()`（跨文件 → PATH 探测）。

    解码那一层换成"直接回 PCM"的假货（与既有服务层用例同一手法）：
    本用例只问 `ffmpeg_executable` 在哪个线程被调用。
    """
    source = audio_service._thumbnails.base_dir / "media" / "tone.wav"  # noqa: SLF001
    source.write_bytes(b"seeded-not-really-audio")
    monkeypatch.setenv(ENV_FFMPEG_PATH, _FAKE_FFMPEG)

    records: list[int] = []
    loop_thread_id = threading.get_ident()
    original = audio_peaks_service.ffmpeg_executable

    def spy() -> str:
        records.append(threading.get_ident())
        return original()

    async def fake_pcm(executable: str, args, *, timeout_ms: int = 0):  # noqa: ANN001, ARG001
        return struct.pack(f"<{len(_PCM_SAMPLES)}h", *_PCM_SAMPLES)

    monkeypatch.setattr(audio_peaks_service, "ffmpeg_executable", spy)
    monkeypatch.setattr(audio_peaks_service, "run_ffmpeg_pcm", fake_pcm)

    payload = await audio_service.get_audio_peaks("media/tone.wav", 200)

    assert payload["duration"] == len(_PCM_SAMPLES) / audio_peaks_service.PEAKS_SAMPLE_RATE
    _assert_all_off_loop(records, loop_thread_id, "ffmpeg_executable")


# ══════════════════════════════════════════════════════════════════════
# ticker/barrier：await 期间事件循环必须还在转（第六个用例）
# ══════════════════════════════════════════════════════════════════════

_TICKER_INTERVAL_SECONDS = 0.01
_SLOW_RESOLVE_SECONDS = 0.06
_MIN_TICKS_DURING_AWAIT = 3


async def test_波形_safe_resolve_慢件期间事件循环仍在转(
    monkeypatch: pytest.MonkeyPatch, audio_service: AudioPeaks
) -> None:
    """把 `_safe_resolve` 换成 sleep 0.06 的假件：await 期间 loop 上的 ticker 必须转。

    Why 与 ident 用例并存：ident 只证明"函数在别的线程"，不证明"await 真的把控制权
    还给 loop"（例如把慢件当实参先在某处同步算掉，ident 可能仍不同而 loop 照样被卡）。
    这里的窗口是**假件自己**量出来的：假件睡满 60ms 才置 `slow_call_done`，ticker
    只在这之前计数 ⇒ 直调版本（假件占着 loop）必然是 0 tick；只有真正被线程承载、
    期间 loop 能自由调度，才会攒到 >= 3。
    """
    original = Thumbnail._safe_resolve
    slow_call_done = threading.Event()

    def slow_spy(self, rel_path: str) -> str:  # noqa: ANN001 —— 与原型同形
        time.sleep(_SLOW_RESOLVE_SECONDS)
        slow_call_done.set()
        return original(self, rel_path)

    monkeypatch.setattr(Thumbnail, "_safe_resolve", slow_spy)

    ticks = 0

    async def ticker() -> None:
        nonlocal ticks
        while not slow_call_done.is_set():
            await asyncio.sleep(_TICKER_INTERVAL_SECONDS)
            if slow_call_done.is_set():
                break  # 窗口已关：假件返回之后的 tick 不算
            ticks += 1

    ticker_task = asyncio.create_task(ticker())
    await asyncio.sleep(0)  # 让 ticker 先进入第一段 sleep，再开始计窗口

    try:
        with pytest.raises(ThumbnailSourceNotFoundError):
            await audio_service.get_audio_peaks("media/missing.wav", 200)
    finally:
        slow_call_done.set()  # 兜底：异常路径也要关窗口，别让 ticker 常驻
        await ticker_task

    assert slow_call_done.is_set()  # 假件真的被调用了（否则这条哨兵无牙）
    assert ticks >= _MIN_TICKS_DURING_AWAIT, (
        f"_safe_resolve 的 {_SLOW_RESOLVE_SECONDS}s 里事件循环只转了 {ticks} 次"
        f"（期望 >= {_MIN_TICKS_DURING_AWAIT}）——await 没有真正让出循环"
    )


# ══════════════════════════════════════════════════════════════════════
# 视频流：三格
# ══════════════════════════════════════════════════════════════════════


async def test_视频流_get_video_stream_的_safe_resolve_在worker线程(
    monkeypatch: pytest.MonkeyPatch, video_service: VideoStream
) -> None:
    """`get_video_stream` 里的 `_safe_resolve`（跨文件 → `safe_resolve`）。

    源文件不存在：解析完紧接着 stat 就 404，不触发 ffmpeg 那条链。
    """
    records: list[int] = []
    loop_thread_id = threading.get_ident()
    original = VideoStream._safe_resolve

    def spy(self, rel_path: str) -> str:  # noqa: ANN001 —— 与原型同形
        records.append(threading.get_ident())
        return original(self, rel_path)

    monkeypatch.setattr(VideoStream, "_safe_resolve", spy)

    with pytest.raises(VideoStreamSourceNotFoundError):
        await video_service.get_video_stream("media/missing.mp4", 480)

    _assert_all_off_loop(records, loop_thread_id, "VideoStream._safe_resolve")


async def test_视频流_播放路径的_require_ffmpeg_在worker线程(
    monkeypatch: pytest.MonkeyPatch, video_service: VideoStream, workspace: Path
) -> None:
    """`get_video_playback_for_absolute_path` 里的 `_require_ffmpeg()`。

    探测结果走 `direct`（源文件本身可播）：`_require_ffmpeg` 在探测**之前**，
    这里既钉线程归属，也顺带确认它没有把正常出片拦住。
    """
    monkeypatch.setenv(ENV_FFMPEG_PATH, _FAKE_FFMPEG)
    source = workspace / "media" / "clip.mp4"
    source.write_bytes(b"source-bytes")

    records: list[int] = []
    loop_thread_id = threading.get_ident()
    original = video_stream_service._require_ffmpeg

    def spy() -> None:
        records.append(threading.get_ident())
        return original()

    async def direct_probe(file_path: str):  # noqa: ANN202, ARG001
        return video_stream_service.MediaProbe(
            has_video=True,
            has_audio=False,
            format=video_stream_service.FormatInfo(
                format_name="mov,mp4,m4a,3gp,3g2,mj2",
                duration=2.0,
                bit_rate=None,
                size=None,
            ),
            video=video_stream_service.VideoStreamInfo(
                codec="h264",
                pixel_format="yuv420p",
                width=1280.0,
                height=720.0,
                fps=30.0,
                bit_rate=None,
                duration=2.0,
            ),
        )

    monkeypatch.setattr(video_stream_service, "_require_ffmpeg", spy)
    monkeypatch.setattr(video_stream_service, "probe_media_file", direct_probe)

    result = await video_service.get_video_playback_for_absolute_path(
        str(source), video_stream_service.MAX_MAX_HEIGHT
    )

    assert result == source  # direct：一个字节都不落盘
    _assert_all_off_loop(records, loop_thread_id, "_require_ffmpeg（播放路径）")


async def test_视频流_generate_video_stream_的_require_ffmpeg_在worker线程(
    monkeypatch: pytest.MonkeyPatch, video_service: VideoStream, workspace: Path
) -> None:
    """`generate_video_stream` 自己的那句 `_require_ffmpeg()`（转码那条）。

    `run_ffmpeg` 换成"写临时产物"的假货：本用例只问 `_require_ffmpeg` 在哪个线程。
    """
    monkeypatch.setenv(ENV_FFMPEG_PATH, _FAKE_FFMPEG)
    source = workspace / "media" / "clip.mp4"
    source.write_bytes(b"source-bytes")
    out_path = workspace / "media" / "stream.mp4"

    records: list[int] = []
    loop_thread_id = threading.get_ident()
    original = video_stream_service._require_ffmpeg

    def spy() -> None:
        records.append(threading.get_ident())
        return original()

    async def fake_ffmpeg(args, *, timeout_ms: int = 0):  # noqa: ANN001, ARG001
        Path(args[-1]).write_bytes(b"stream-bytes")

    monkeypatch.setattr(video_stream_service, "_require_ffmpeg", spy)
    monkeypatch.setattr(video_stream_service, "run_ffmpeg", fake_ffmpeg)

    result = await video_service.generate_video_stream(
        str(source),
        out_path,
        video_stream_service.DEFAULT_MAX_HEIGHT,
        None,
        VideoPlaybackStrategy(mode=MODE_TRANSCODE),
    )

    assert result == out_path
    assert out_path.read_bytes() == b"stream-bytes"
    _assert_all_off_loop(records, loop_thread_id, "_require_ffmpeg（generate）")


# ══════════════════════════════════════════════════════════════════════
# P-172 lane：三格剩余阻塞 I/O
#
# 名单来自《未闭合清单》P-172：video_stream 的 `os.utime`（缓存命中触摸）与
# `os.rename`（生成落盘的临名→正式名）、audio 的 `bucket_pcm_int16`（纯 CPU，
# 但整段 PCM 分桶同样占满唯一的事件循环）。判据照旧：在**标准库/现成缝**上记录
# 执行线程，`!= 事件循环线程` 才算过；bucket 另加 ticker 证明 `await` 真的让出循环。
# ══════════════════════════════════════════════════════════════════════

_SLOW_CALL_SECONDS = 0.06


def _transcode_probe_1080p() -> video_stream_service.MediaProbe:
    """源高 1080 > 请求高 480 ⇒ `select_video_playback_strategy` 走 transcode。"""
    return video_stream_service.MediaProbe(
        has_video=True,
        has_audio=False,
        format=video_stream_service.FormatInfo(
            format_name="mov,mp4,m4a,3gp,3g2,mj2",
            duration=2.0,
            bit_rate=None,
            size=None,
        ),
        video=video_stream_service.VideoStreamInfo(
            codec="h264",
            pixel_format="yuv420p",
            width=1920.0,
            height=1080.0,
            fps=30.0,
            bit_rate=None,
            duration=2.0,
        ),
    )


async def test_视频流_缓存命中的_utime_在worker线程(
    monkeypatch: pytest.MonkeyPatch, video_service: VideoStream, workspace: Path
) -> None:
    """资产中心缓存命中时的 `os.utime` 触摸。

    先按 `_stream_path` 的同一算法预置缓存文件，让请求走到"命中 → 触摸"那一支；
    `utime` 是读盘元数据写，不许留在循环线程上。
    """
    monkeypatch.setenv(ENV_FFMPEG_PATH, _FAKE_FFMPEG)
    source = workspace / "media" / "clip.mp4"
    source.write_bytes(b"source-bytes")
    cache_root = workspace / "asset-center" / ".video-streams"
    cache_root.mkdir(parents=True)

    stat_result = source.stat()
    stream_path = video_service._stream_path(  # noqa: SLF001 —— 只为预置缓存键
        cache_root,
        str(source),
        stat_result.st_size,
        stat_result.st_mtime * 1000,
        video_stream_service.DEFAULT_MAX_HEIGHT,
        cache_root=cache_root,
    )
    stream_path.write_bytes(b"cached-stream")

    async def transcode_probe(file_path: str) -> video_stream_service.MediaProbe:
        return _transcode_probe_1080p()

    records: list[int] = []
    original_utime = os.utime

    def spy_utime(path: Any, *args: Any, **kwargs: Any) -> None:  # noqa: ANN401
        records.append(threading.get_ident())
        return original_utime(path, *args, **kwargs)

    monkeypatch.setattr(video_stream_service, "probe_media_file", transcode_probe)
    monkeypatch.setattr(video_stream_service.os, "utime", spy_utime)

    result = await video_service.get_video_playback_for_absolute_path(
        str(source), video_stream_service.DEFAULT_MAX_HEIGHT, cache_root=cache_root
    )

    assert result == stream_path
    _assert_all_off_loop(records, threading.get_ident(), "video os.utime")


async def test_视频流_生成落盘的_rename_在worker线程(
    monkeypatch: pytest.MonkeyPatch, video_service: VideoStream, workspace: Path
) -> None:
    """生成完成后 `os.rename(临时名 → 正式名)`。

    `run_ffmpeg` 换成"写临时产物"的假货：本用例只问 `os.rename` 在哪个线程。
    """
    monkeypatch.setenv(ENV_FFMPEG_PATH, _FAKE_FFMPEG)
    source = workspace / "media" / "clip.mp4"
    source.write_bytes(b"source-bytes")
    out_path = workspace / "media" / "stream.mp4"

    async def fake_ffmpeg(args: Any, *, timeout_ms: int = 0) -> None:  # noqa: ARG001
        Path(args[-1]).write_bytes(b"stream-bytes")

    records: list[int] = []
    original_rename = os.rename

    def spy_rename(src: Any, dst: Any) -> None:
        records.append(threading.get_ident())
        return original_rename(src, dst)

    monkeypatch.setattr(video_stream_service, "run_ffmpeg", fake_ffmpeg)
    monkeypatch.setattr(video_stream_service.os, "rename", spy_rename)

    result = await video_service.generate_video_stream(
        str(source),
        out_path,
        video_stream_service.DEFAULT_MAX_HEIGHT,
        _transcode_probe_1080p(),
        VideoPlaybackStrategy(mode=MODE_TRANSCODE),
    )

    assert result == out_path
    assert out_path.read_bytes() == b"stream-bytes"
    _assert_all_off_loop(records, threading.get_ident(), "video os.rename")


async def test_波形_bucket_pcm_int16_在worker线程(
    monkeypatch: pytest.MonkeyPatch, audio_service: AudioPeaks
) -> None:
    """解码之后的分桶（纯 CPU，整段 PCM）也不许占着事件循环。"""
    source = audio_service._thumbnails.base_dir / "media" / "tone.wav"  # noqa: SLF001
    source.write_bytes(b"seeded-not-really-audio")
    monkeypatch.setenv(ENV_FFMPEG_PATH, _FAKE_FFMPEG)

    async def fake_pcm(executable: str, args: Any, *, timeout_ms: int = 0):  # noqa: ARG001
        return struct.pack(f"<{len(_PCM_SAMPLES)}h", *_PCM_SAMPLES)

    records: list[int] = []
    original_bucket = audio_peaks_service.bucket_pcm_int16

    def spy_bucket(samples: bytes, total_samples: int, buckets: int) -> list[float]:
        records.append(threading.get_ident())
        return original_bucket(samples, total_samples, buckets)

    monkeypatch.setattr(audio_peaks_service, "ffmpeg_executable", lambda: _FAKE_FFMPEG)
    monkeypatch.setattr(audio_peaks_service, "run_ffmpeg_pcm", fake_pcm)
    monkeypatch.setattr(audio_peaks_service, "bucket_pcm_int16", spy_bucket)

    payload = await audio_service.get_audio_peaks("media/tone.wav", 200)

    assert payload["duration"] == len(_PCM_SAMPLES) / audio_peaks_service.PEAKS_SAMPLE_RATE
    _assert_all_off_loop(records, threading.get_ident(), "bucket_pcm_int16")


async def test_波形_bucket_pcm_int16_慢件期间事件循环仍在转(
    monkeypatch: pytest.MonkeyPatch, audio_service: AudioPeaks
) -> None:
    """分桶替身 sleep 0.06；窗口只计它**在跑**的那段：直调版本 ticks=0。"""
    source = audio_service._thumbnails.base_dir / "media" / "tone.wav"  # noqa: SLF001
    source.write_bytes(b"seeded-not-really-audio")
    monkeypatch.setenv(ENV_FFMPEG_PATH, _FAKE_FFMPEG)

    async def fake_pcm(executable: str, args: Any, *, timeout_ms: int = 0):  # noqa: ARG001
        return struct.pack(f"<{len(_PCM_SAMPLES)}h", *_PCM_SAMPLES)

    original_bucket = audio_peaks_service.bucket_pcm_int16
    slow_started = threading.Event()
    slow_done = threading.Event()

    def slow_bucket(samples: bytes, total_samples: int, buckets: int) -> list[float]:
        slow_started.set()
        time.sleep(_SLOW_CALL_SECONDS)
        slow_done.set()
        return original_bucket(samples, total_samples, buckets)

    monkeypatch.setattr(audio_peaks_service, "ffmpeg_executable", lambda: _FAKE_FFMPEG)
    monkeypatch.setattr(audio_peaks_service, "run_ffmpeg_pcm", fake_pcm)
    monkeypatch.setattr(audio_peaks_service, "bucket_pcm_int16", slow_bucket)

    ticks = 0

    async def ticker() -> None:
        nonlocal ticks
        while not slow_done.is_set():
            await asyncio.sleep(_TICKER_INTERVAL_SECONDS)
            if slow_started.is_set() and not slow_done.is_set():
                ticks += 1

    ticker_task = asyncio.create_task(ticker())
    await asyncio.sleep(0)

    try:
        await audio_service.get_audio_peaks("media/tone.wav", 200)
    finally:
        slow_done.set()
        await ticker_task

    assert slow_started.is_set(), "慢件没被调用——这条哨兵无牙"
    assert ticks >= _MIN_TICKS_DURING_AWAIT, (
        f"bucket_pcm_int16 的 {_SLOW_CALL_SECONDS}s 里事件循环只转了 {ticks} 次"
        f"（期望 >= {_MIN_TICKS_DURING_AWAIT}）——await 没有真正让出循环"
    )
