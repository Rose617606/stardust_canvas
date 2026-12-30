"""缩略图服务的行为契约：宽度解析、缓存键、并发去重、失败退占位图与作业门。

真 ffmpeg / ffprobe 的用例在**两份都没有**时 **skip**（不猜路径）：env（`FFMPEG_PATH` /
`FFPROBE_PATH`）优先，随包那份 `vendor/ffmpeg/` 兜底。
"没配"那几格要的是**两份都没有**这个状态 ⇒ 光 `delenv` 不够，还得 `hide_bundled_tools`。
"""

from __future__ import annotations

import asyncio
import hashlib
import os
from pathlib import Path

import pytest

from canvas import ffmpeg_tools, thumbnail_service
from canvas.thumbnail_service import (
    ENV_MAX_CONCURRENT_JOBS,
    ENV_MAX_QUEUED_JOBS,
    ENV_QUEUE_TIMEOUT_MS,
    PLACEHOLDER_FILE_NAME,
    THUMBNAIL_DEFAULT_MAX_CONCURRENT_JOBS,
    THUMBNAIL_DEFAULT_MAX_QUEUED_JOBS,
    THUMBNAIL_DEFAULT_QUEUE_TIMEOUT_MS,
    MAX_LOCAL_THUMBNAIL_WIDTH,
    MIN_LOCAL_THUMBNAIL_WIDTH,
    THUMBNAIL_HARD_MAX_CONCURRENT_JOBS,
    THUMBNAIL_HARD_MAX_QUEUED_JOBS,
    VIDEO_POSTER_STRATEGY_VERSION,
    ThumbnailBusyError,
    ThumbnailGenerationFailedError,
    ThumbnailPathTraversalError,
    Thumbnail,
    ThumbnailSourceNotFoundError,
    ThumbnailUnsupportedTypeError,
    ThumbnailWidthOutOfRangeError,
    number_to_text,
    js_round,
    local_thumb_dir,
    max_concurrent_jobs,
    max_queued_jobs,
    parse_capped_non_negative_integer,
    parse_blob_preview_width,
    parse_capped_positive_integer,
    parse_positive_integer,
    parse_thumbnail_width,
    poster_seek_seconds,
    queue_acquire_timeout_ms,
)
from canvas.ffmpeg_tools import (
    ENV_FFMPEG_PATH,
    ENV_FFPROBE_PATH,
    TOOL_FFMPEG,
    FfmpegFailedError,
    FfmpegNotFoundError,
    FfmpegNotConfiguredError,
)
from media_probe_support import (
    hide_bundled_tools,
    make_test_audio,
    make_test_video,
    read_jpeg_size,
    require_ffmpeg,
)

PLACEHOLDER_SIZE = (320, 180)


def _service(workspace: Path) -> Thumbnail:
    workspace.mkdir(parents=True, exist_ok=True)
    return Thumbnail(workspace)


def _fake_generator(service: Thumbnail, content: bytes = b"thumb") -> list[str]:
    """把生成那一步换成"写一个字节串"，并记下每次被调用的目标路径（顺序即调用序）。"""
    calls: list[str] = []

    async def generate(
        file_path: str,
        thumb_path: Path,
        thumb_dir: Path,
        media_type: str,
        width: int | None,
    ) -> Path:
        calls.append(str(thumb_path))
        Path(thumb_path).write_bytes(content)
        return thumb_path

    service.generate_media_thumbnail = generate  # type: ignore[method-assign]
    return calls


# ══════════════════════════════════════════════════════════════════════
# 一、纯函数
# ══════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    ("value", "expected"),
    [(0.5, 1), (1.5, 2), (-0.5, 0), (2.4, 2), (287.99999999999994, 288), (0.0, 0)],
)
def test_js_round_半数向正无穷(value: float, expected: int) -> None:
    """JS `Math.round` 的判据是"半数向正无穷"，不是 Python `round` 的银行家舍入。

    `0.5` 与 `2.5` 这两格最能分开两种实现：JS 是 1/3，Python `round` 是 0/2。
    """
    assert js_round(value) == expected


def test_js_round_与_Python_round_在_半数上不同() -> None:
    """证据性的对照：同一输入两种实现给不同值——所以这一格必须自己写。"""
    assert js_round(2.5) == 3
    assert round(2.5) == 2


@pytest.mark.parametrize(
    ("value", "expected"),
    [(1234.0, "1234"), (0.0, "0"), (0.1, "0.1"), (10.0, "10"), (2.0, "2")],
)
def test_number_to_text_整值不带小数点(value: float, expected: str) -> None:
    """整数值不带小数点：`1234.0` 输出 `"1234"`，不是 `"1234.0"`。"""
    assert number_to_text(value) == expected


@pytest.mark.parametrize(
    ("duration", "expected"),
    [
        (None, 0.1),
        (0, 0.1),
        (-3, 0.1),
        (float("nan"), 0.1),
        (float("inf"), 0.1),
        (0.5, 0.1),  # 10% 得 0.05，被下限抬到 0.1；再与 时长/2=0.25 取小
        (4, 0.4),
        (20, 2),
        (60, 6),
        (1000, 10),  # 10% 得 100，被上限压到 10
        (2000, 10),
    ],
)
def test_poster_seek_seconds_逐格(duration: float | None, expected: float) -> None:
    """`poster_seek_seconds`：`min(clamp(时长×0.1, 0.1…10), 时长/2)`。"""
    assert poster_seek_seconds(duration) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, None),  # 没给 w → 原尺寸
        ("", None),  # `?w=` 空串当没给 → `None`（**不是**下限 1）
        ([], None),
        ("abc", 1),  # 解析不出当 0 → 下限抬到 1
        ("0", 1),
        ("-5", 1),
        ("1", 1),
        ("320", 320),
        ("2048", 2048),
        ("2048.9", 2048),  # 取整截断
        ("2049", 2048),
        ("99999", 2048),
        ("  160  ", 160),  # 跳过前导空白
        (["1", "2"], 1),  # 重复参数成数组 → 按逗号拼成 "1,2" → 取整数 1
    ],
)
def test_parse_thumbnail_width_逐格(raw: object, expected: int | None) -> None:
    """宽度的解析规则：没给或空串 → `None`；否则按十进制解析，解析不出当 0，再夹到 `[1, 2048]`。"""
    assert parse_thumbnail_width(raw) == expected


# ── 环境变量解析 ──────────────────────────────────────────────────


def test_并发上限_默认2_硬顶4(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV_MAX_CONCURRENT_JOBS, raising=False)
    assert max_concurrent_jobs() == THUMBNAIL_DEFAULT_MAX_CONCURRENT_JOBS == 2
    for raw, expected in [
        ("1", 1),
        ("3", 3),
        ("4", 4),
        ("99", THUMBNAIL_HARD_MAX_CONCURRENT_JOBS),  # 硬顶
        ("0", 1),  # 下限抬到 1
        ("-2", 1),
        ("abc", THUMBNAIL_DEFAULT_MAX_CONCURRENT_JOBS),  # 解析不出回默认
        ("", THUMBNAIL_DEFAULT_MAX_CONCURRENT_JOBS),  # 空串 = 没配
    ]:
        monkeypatch.setenv(ENV_MAX_CONCURRENT_JOBS, raw)
        assert max_concurrent_jobs() == expected, raw


def test_队列上限_默认32_硬顶128_允许0(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV_MAX_QUEUED_JOBS, raising=False)
    assert max_queued_jobs() == THUMBNAIL_DEFAULT_MAX_QUEUED_JOBS == 32
    for raw, expected in [
        ("0", 0),  # 队伍可以为空（与并发上限不同：那里下限是 1）
        ("7", 7),
        ("999", THUMBNAIL_HARD_MAX_QUEUED_JOBS),
        ("abc", THUMBNAIL_DEFAULT_MAX_QUEUED_JOBS),
    ]:
        monkeypatch.setenv(ENV_MAX_QUEUED_JOBS, raw)
        assert max_queued_jobs() == expected, raw


def test_排队超时_默认30秒_非正回默认(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV_QUEUE_TIMEOUT_MS, raising=False)
    assert queue_acquire_timeout_ms() == THUMBNAIL_DEFAULT_QUEUE_TIMEOUT_MS == 30_000
    for raw, expected in [
        ("50", 50),
        ("0", THUMBNAIL_DEFAULT_QUEUE_TIMEOUT_MS),
        ("-1", THUMBNAIL_DEFAULT_QUEUE_TIMEOUT_MS),
        ("abc", THUMBNAIL_DEFAULT_QUEUE_TIMEOUT_MS),
    ]:
        monkeypatch.setenv(ENV_QUEUE_TIMEOUT_MS, raw)
        assert queue_acquire_timeout_ms() == expected, raw


def test_两个解析器的差别只在_下限抬到几() -> None:
    """`parse_capped_positive_integer`（下限 1）vs `parse_capped_non_negative_integer`（下限 0）。"""
    assert parse_capped_positive_integer("0", 9, 9) == 1
    assert parse_capped_non_negative_integer("0", 9, 9) == 0
    assert parse_positive_integer("0", 9) == 9
    assert parse_positive_integer(None, 9) == 9
    assert parse_positive_integer("5", 9) == 5


# ══════════════════════════════════════════════════════════════════════
# 二、缓存键与 ffmpeg 参数拼装
# ══════════════════════════════════════════════════════════════════════


def test_缓存键_三个分量各自能分开(tmp_path: Path) -> None:
    """缓存键 = `md5(相对路径 + 宽度 + mtime [+ 视频策略版本])`。

    判据是"同输入同键、任一输入变了就换键"——换宽度命中旧图这种事
    （客户端的可见差别）就靠这一格挡住。
    """
    service = _service(tmp_path)
    thumb_dir = tmp_path / ".stardust" / ".thumbnails"
    base = service._cache_path(str(tmp_path / "a.mp4"), "video", 320, 1.0, thumb_dir)
    assert base == service._cache_path(str(tmp_path / "a.mp4"), "video", 320, 1.0, thumb_dir)
    assert base != service._cache_path(str(tmp_path / "a.mp4"), "video", 640, 1.0, thumb_dir)
    assert base != service._cache_path(str(tmp_path / "a.mp4"), "video", 320, 2.0, thumb_dir)
    assert base != service._cache_path(str(tmp_path / "b.mp4"), "video", 320, 1.0, thumb_dir)
    assert base != service._cache_path(
        str(tmp_path / "a.mp4"), "video", None, 1.0, thumb_dir
    )
    assert base.suffix == ".jpg"
    assert len(base.stem) == 12  # md5 十六进制前 12 位


def test_缓存键_只有视频带策略版本(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """视频的键多带策略版本分量，音频不带。"""
    service = _service(tmp_path)
    thumb_dir = tmp_path / ".stardust" / ".thumbnails"
    video = service._cache_path(str(tmp_path / "a.mp4"), "video", None, 1.0, thumb_dir)
    audio = service._cache_path(str(tmp_path / "a.mp4"), "audio", None, 1.0, thumb_dir)
    assert video != audio

    # 策略版本进了**视频**的键：换了它，老帧不会被继续发出去（音频不受影响）。
    monkeypatch.setattr(thumbnail_service, "VIDEO_POSTER_STRATEGY_VERSION", "p9")
    assert (
        service._cache_path(str(tmp_path / "a.mp4"), "video", None, 1.0, thumb_dir) != video
    )
    assert (
        service._cache_path(str(tmp_path / "a.mp4"), "audio", None, 1.0, thumb_dir) == audio
    )
    assert VIDEO_POSTER_STRATEGY_VERSION == "p2"


def test_音频参数_默认320x180_指定宽度按比例(tmp_path: Path) -> None:
    """波形图滤镜串：`showwavespic=s=WxH:colors=#8b5cf6`，高度由 `Math.round` 定。"""
    service = _service(tmp_path)
    out = tmp_path / "t.jpg"
    args = service._audio_thumbnail_args("a.mp3", None, out)
    assert args == [
        "-y",
        "-i",
        "a.mp3",
        "-filter_complex",
        "showwavespic=s=320x180:colors=#8b5cf6",
        "-frames:v",
        "1",
        str(out),
    ]
    assert "showwavespic=s=512x288:colors=#8b5cf6" in service._audio_thumbnail_args(
        "a.mp3", 512, out
    )
    # 1x1 那格最能分开 round 与 floor：round(0.5625)=1、floor=0（0 高会让 ffmpeg 直接失败）。
    assert "showwavespic=s=1x1:colors=#8b5cf6" in service._audio_thumbnail_args(
        "a.mp3", 1, out
    )


async def test_视频参数_ss在i之前_带宽度才有scale(tmp_path: Path) -> None:
    """`-ss` 在 `-i` **之前**（快速定位）；`scale=W:-1` 只在给了宽度时加。"""
    service = _service(tmp_path)
    duration_calls: list[str] = []

    async def duration(file_path: str) -> float:
        duration_calls.append(file_path)
        return 2.0

    service.get_video_duration_cached = duration  # type: ignore[method-assign]
    out = tmp_path / "t.jpg"

    assert await service._video_thumbnail_args("v.mp4", 160, out) == [
        "-y",
        "-ss",
        "0.2",
        "-i",
        "v.mp4",
        "-vframes",
        "1",
        "-vf",
        "scale=160:-1",
        "-q:v",
        "2",
        str(out),
    ]
    assert await service._video_thumbnail_args("v.mp4", None, out) == [
        "-y",
        "-ss",
        "0.2",
        "-i",
        "v.mp4",
        "-vframes",
        "1",
        "-q:v",
        "2",
        str(out),
    ]
    assert duration_calls == ["v.mp4", "v.mp4"]


# ══════════════════════════════════════════════════════════════════════
# 三、get_thumbnail 的错误面（不需要 ffmpeg）
# ══════════════════════════════════════════════════════════════════════


async def test_越界路径_回那句_Path_traversal_detected(tmp_path: Path) -> None:
    """越界路径一律归一成 `检测到路径越界`，不泄露存储层的具体拒绝原因。"""
    service = _service(tmp_path)
    for rel in ("../escape.mp4", "..\\escape.mp4", str(tmp_path.parent / "x.mp4")):
        with pytest.raises(ThumbnailPathTraversalError) as caught:
            await service.get_thumbnail(rel)
        assert str(caught.value) == "检测到路径越界"


async def test_文件不在_File_not_found(tmp_path: Path) -> None:
    """源文件不存在 → `文件不存在`。"""
    service = _service(tmp_path)
    with pytest.raises(ThumbnailSourceNotFoundError) as caught:
        await service.get_thumbnail("missing.mp4")
    assert str(caught.value) == "文件不存在"


@pytest.mark.parametrize("name", ["note.txt", "data.json", "pic.png", "doc.pdf"])
async def test_只收视频与音频_其余一律_400(tmp_path: Path, name: str) -> None:
    """只收视频与音频；其余扩展名一律 400。

    ⚠️ **图片走的是另一条路**：`/files/{*path}?w=` 那条（sharp 缩放）。
    这条路由对 `.png` 就是 400 —— 不在这里"顺手支持"。
    """
    service = _service(tmp_path)
    (tmp_path / name).write_bytes(b"x")
    with pytest.raises(ThumbnailUnsupportedTypeError) as caught:
        await service.get_thumbnail(name)
    assert str(caught.value) == f"Unsupported file type for thumbnail: {Path(name).suffix}"


async def test_目录_扩展名是空串_同一条_400(tmp_path: Path) -> None:
    """目录没有扩展名 → 扩展名部分是空串 → 错误句尾保留一个空格。"""
    service = _service(tmp_path)
    (tmp_path / "folder").mkdir()
    with pytest.raises(ThumbnailUnsupportedTypeError) as caught:
        await service.get_thumbnail("folder")
    assert str(caught.value) == "Unsupported file type for thumbnail: "


@pytest.mark.parametrize("name", ["clip.MP4", "clip.Mp4"])
async def test_扩展名大小写不敏感(tmp_path: Path, name: str) -> None:
    """扩展名比较前统一转小写——大写也认。"""
    service = _service(tmp_path)
    (tmp_path / name).write_bytes(b"x")
    _fake_generator(service)
    thumb = await service.get_thumbnail(name, None)
    assert thumb.exists()


async def test_没有扩展名_也是那一句(tmp_path: Path) -> None:
    service = _service(tmp_path)
    (tmp_path / "noext").write_bytes(b"x")
    with pytest.raises(ThumbnailUnsupportedTypeError):
        await service.get_thumbnail("noext")


# ══════════════════════════════════════════════════════════════════════
# 四、缓存命中 / inflight 去重 / force
# ══════════════════════════════════════════════════════════════════════


async def test_缓存命中_不跑第二次生成(tmp_path: Path) -> None:
    """非强刷且缓存文件已存在 → 直接返回缓存路径，不再生成。"""
    service = _service(tmp_path)
    (tmp_path / "clip.mp4").write_bytes(b"x")
    calls = _fake_generator(service, b"first")

    first = await service.get_thumbnail("clip.mp4", 160)
    assert first.read_bytes() == b"first"
    assert len(calls) == 1

    second = await service.get_thumbnail("clip.mp4", 160)
    assert second == first
    assert len(calls) == 1  # 命中，没再生成


async def test_换宽度不复用上一张(tmp_path: Path) -> None:
    """命中判据是 `thumbPath`（已含宽度分量），不是"这个文件有缩略图"。"""
    service = _service(tmp_path)
    (tmp_path / "clip.mp4").write_bytes(b"x")
    calls = _fake_generator(service)

    small = await service.get_thumbnail("clip.mp4", 160)
    large = await service.get_thumbnail("clip.mp4", 640)
    assert small != large
    assert len(calls) == 2


async def test_并发同路径_生成只跑一次(tmp_path: Path) -> None:
    """同一目标路径上的并发请求共享一次生成。"""
    service = _service(tmp_path)
    (tmp_path / "clip.mp4").write_bytes(b"x")
    started = asyncio.Event()
    release = asyncio.Event()
    calls: list[str] = []

    async def generate(
        file_path: str,
        thumb_path: Path,
        thumb_dir: Path,
        media_type: str,
        width: int | None,
    ) -> Path:
        calls.append(str(thumb_path))
        started.set()
        await release.wait()
        Path(thumb_path).write_bytes(b"once")
        return thumb_path

    service.generate_media_thumbnail = generate  # type: ignore[method-assign]

    first = asyncio.create_task(service.get_thumbnail("clip.mp4", None))
    await started.wait()
    second = asyncio.create_task(service.get_thumbnail("clip.mp4", None))
    await asyncio.sleep(0)  # 让第二个请求进到 inflight 那一格
    release.set()
    results = await asyncio.gather(first, second)

    assert results[0] == results[1]
    assert len(calls) == 1


async def test_force_先等上一轮_再删再生成(tmp_path: Path) -> None:
    """强刷那一支：**先等在飞的那一次生成结束**，再删旧图重生成。

    Why 这一格的顺序是行为：少了"先等"，两个 ffmpeg 会同时往一个路径写。
    """
    service = _service(tmp_path)
    (tmp_path / "clip.mp4").write_bytes(b"x")
    started = asyncio.Event()
    release = asyncio.Event()
    calls: list[str] = []
    round_index = {"value": 0}

    async def generate(
        file_path: str,
        thumb_path: Path,
        thumb_dir: Path,
        media_type: str,
        width: int | None,
    ) -> Path:
        round_index["value"] += 1
        calls.append(str(thumb_path))
        if round_index["value"] == 1:
            started.set()
            await release.wait()
            Path(thumb_path).write_bytes(b"first")
        else:
            Path(thumb_path).write_bytes(b"second")
        return thumb_path

    service.generate_media_thumbnail = generate  # type: ignore[method-assign]

    first = asyncio.create_task(service.get_thumbnail("clip.mp4", None))
    await started.wait()
    forced = asyncio.create_task(service.get_thumbnail("clip.mp4", None, force=True))
    await asyncio.sleep(0)
    release.set()
    await asyncio.gather(first, forced)

    assert len(calls) == 2
    assert (await service.get_thumbnail("clip.mp4", None)).read_bytes() == b"second"


async def test_force_上一次失败不挡住重生成(tmp_path: Path) -> None:
    """上一次生成失败不该挡住强刷：等它结束后照常重生成。"""
    service = _service(tmp_path)
    (tmp_path / "clip.mp4").write_bytes(b"x")
    calls: list[str] = []

    async def generate(
        file_path: str,
        thumb_path: Path,
        thumb_dir: Path,
        media_type: str,
        width: int | None,
    ) -> Path:
        calls.append(str(thumb_path))
        if len(calls) == 1:
            raise RuntimeError("第一次就炸")
        Path(thumb_path).write_bytes(b"recovered")
        return thumb_path

    service.generate_media_thumbnail = generate  # type: ignore[method-assign]

    with pytest.raises(RuntimeError):
        await service.get_thumbnail("clip.mp4", None)
    forced = await service.get_thumbnail("clip.mp4", None, force=True)
    assert forced.read_bytes() == b"recovered"
    assert len(calls) == 2


# ══════════════════════════════════════════════════════════════════════
# 五、生成失败退占位图；工具不在**不退**
# ══════════════════════════════════════════════════════════════════════


async def test_生成失败_退占位图(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """生成失败退共享占位图。"""
    service = _service(tmp_path)
    (tmp_path / "clip.mp4").write_bytes(b"x")
    calls: list[list[str]] = []

    async def fake_run_ffmpeg(args: list[str], *, timeout_ms: int) -> object:
        calls.append(list(args))
        if len(calls) == 1:
            raise FfmpegFailedError(TOOL_FFMPEG, 1, "Invalid data found")
        Path(args[-1]).write_bytes(b"placeholder")
        return object()

    # 替的是**不受通用作业门约束**的 ffmpeg 出口（`run_ffmpeg_unbounded`）。
    monkeypatch.setattr(thumbnail_service, "run_ffmpeg_unbounded", fake_run_ffmpeg)

    thumb = await service.get_thumbnail("clip.mp4", None)
    assert thumb.name == PLACEHOLDER_FILE_NAME
    assert thumb.read_bytes() == b"placeholder"
    # 占位图那条 ffmpeg 命令固定为 `color=c=0x1a1a1a:s=320x180:d=0.04`。
    assert calls[1] == [
        "-y",
        "-f",
        "lavfi",
        "-i",
        "color=c=0x1a1a1a:s=320x180:d=0.04",
        "-frames:v",
        "1",
        str(thumb),
    ]


async def test_占位图也失败_回_Failed_to_generate_thumbnail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """占位图也生成失败 → `生成缩略图失败`。"""
    service = _service(tmp_path)
    (tmp_path / "clip.mp4").write_bytes(b"x")

    async def always_fail(args: list[str], *, timeout_ms: int) -> object:
        raise FfmpegFailedError(TOOL_FFMPEG, 1, "boom")

    monkeypatch.setattr(thumbnail_service, "run_ffmpeg_unbounded", always_fail)

    with pytest.raises(ThumbnailGenerationFailedError) as caught:
        await service.get_thumbnail("clip.mp4", None)
    assert str(caught.value) == "生成缩略图失败"


async def test_占位图共用一张(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`_placeholder.jpg` 是工作区共用的一张，不进缓存键。"""
    service = _service(tmp_path)
    (tmp_path / "a.mp4").write_bytes(b"x")
    (tmp_path / "b.mp4").write_bytes(b"x")

    async def fake_run_ffmpeg(args: list[str], *, timeout_ms: int) -> object:
        if any(argument.startswith("color=c=0x1a1a1a") for argument in args):
            Path(args[-1]).write_bytes(b"placeholder")
            return object()
        raise FfmpegFailedError(TOOL_FFMPEG, 1, "boom")

    monkeypatch.setattr(thumbnail_service, "run_ffmpeg_unbounded", fake_run_ffmpeg)

    first = await service.get_thumbnail("a.mp4", None)
    second = await service.get_thumbnail("b.mp4", None)
    assert first == second
    assert first.name == PLACEHOLDER_FILE_NAME


async def test_ffmpeg没配_不退占位图(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ 没配 ffmpeg 时必须**明说**，不能退成一张灰图。

    这一格是新增状态——工具找不到就报配置错误，不能套占位图那条路（否则会得到
    "一张灰图 + `生成缩略图失败`"，正是 #7 禁的那种看不见的失败）。
    所以这里断言：错误句上行、点名要设哪个环境变量、且**没有**悄悄留下占位图。
    """
    service = _service(tmp_path)
    (tmp_path / "clip.mp4").write_bytes(b"x")
    hide_bundled_tools(monkeypatch)
    monkeypatch.delenv(ENV_FFMPEG_PATH, raising=False)

    with pytest.raises(FfmpegNotConfiguredError) as caught:
        await service.get_thumbnail("clip.mp4", None)
    assert ENV_FFMPEG_PATH in str(caught.value)
    assert not (tmp_path / ".stardust" / ".thumbnails" / PLACEHOLDER_FILE_NAME).exists()


async def test_占位图早就缓存了_照样不退占位图(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ **那一格盲区**：共享占位图那一支的第一句是"文件在就直接返回"——它**先于**
    任何工具检查。

    后果：一个曾经跑过 ffmpeg、`_placeholder.jpg` 已经躺在缓存里、后来配置丢了的
    部署，如果"工具不在"走了占位图那条道，就会**静静地发一张灰图**，而人拿不到
    那句"你得设 `FFMPEG_PATH`"——正是 #7 禁的看不见的失败。
    这条用例钉住"别走那条道"。（它的动因是给 `generate_media_thumbnail`
    的外层兜底做变异测试：不预先放好占位图，那一层删掉也没人红。）
    """
    service = _service(tmp_path)
    (tmp_path / "clip.mp4").write_bytes(b"x")
    thumb_dir = tmp_path / ".stardust" / ".thumbnails"
    thumb_dir.mkdir(parents=True)
    (thumb_dir / PLACEHOLDER_FILE_NAME).write_bytes(b"a cached gray placeholder")
    hide_bundled_tools(monkeypatch)
    monkeypatch.delenv(ENV_FFMPEG_PATH, raising=False)

    with pytest.raises(FfmpegNotConfiguredError) as caught:
        await service.get_thumbnail("clip.mp4", None)
    assert ENV_FFMPEG_PATH in str(caught.value)


async def test_ffmpeg指向不存在的位置_报路径与怎么配(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ 没配的第二种形态：配了但指到空处 —— 句子要含路径 + 安装/配置指引。"""
    service = _service(tmp_path)
    (tmp_path / "clip.mp4").write_bytes(b"x")
    bogus = tmp_path / "no-such-dir" / "ffmpeg.exe"
    monkeypatch.setenv(ENV_FFMPEG_PATH, str(bogus))

    with pytest.raises(FfmpegNotFoundError) as caught:
        await service.get_thumbnail("clip.mp4", None)
    message = str(caught.value)
    assert str(bogus) in message
    assert ENV_FFMPEG_PATH in message


# ══════════════════════════════════════════════════════════════════════
# 六、run_thumbnail_job 那道门
# ══════════════════════════════════════════════════════════════════════


async def test_队伍满_回那句_busy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """队伍满与排队超时**都**归同一句 503。"""
    monkeypatch.setenv(ENV_MAX_CONCURRENT_JOBS, "1")
    monkeypatch.setenv(ENV_MAX_QUEUED_JOBS, "0")
    service = _service(tmp_path)
    assert service.thumbnail_jobs.snapshot().max_queue == 0

    holding = asyncio.Event()
    release = asyncio.Event()

    async def slow_job() -> str:
        holding.set()
        await release.wait()
        return "done"

    first = asyncio.create_task(service.run_thumbnail_job({}, slow_job))
    await holding.wait()

    with pytest.raises(ThumbnailBusyError) as caught:
        await service.run_thumbnail_job({}, slow_job)
    assert str(caught.value) == "缩略图生成繁忙，请重试"
    assert service.thumbnail_jobs.snapshot().rejected_count == 1

    release.set()
    assert await first == "done"


async def test_排队超时_也回那句_busy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_MAX_CONCURRENT_JOBS, "1")
    monkeypatch.setenv(ENV_MAX_QUEUED_JOBS, "8")
    monkeypatch.setenv(ENV_QUEUE_TIMEOUT_MS, "40")
    service = _service(tmp_path)

    release = asyncio.Event()

    async def slow_job() -> str:
        await release.wait()
        return "done"

    first = asyncio.create_task(service.run_thumbnail_job({}, slow_job))
    await asyncio.sleep(0)

    with pytest.raises(ThumbnailBusyError):
        await service.run_thumbnail_job({}, slow_job)
    assert service.thumbnail_jobs.snapshot().timed_out_count == 1

    release.set()
    assert await first == "done"


async def test_跑完必放行_异常也一样(tmp_path: Path) -> None:
    """无论成功失败都放行——失败不许把并发名额永久吃掉。"""
    service = _service(tmp_path)

    async def boom() -> str:
        raise RuntimeError("job failed")

    with pytest.raises(RuntimeError):
        await service.run_thumbnail_job({}, boom)
    assert service.thumbnail_jobs.snapshot().active_count == 0


# ══════════════════════════════════════════════════════════════════════
# 六之二、缩略图那条路**不经过**通用 ffmpeg 门
# ══════════════════════════════════════════════════════════════════════


async def test_通用门堵死_缩略图照样出真图(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ 判据：缩略图与共享占位图走的是**不受通用作业门约束**的出口
    （`run_ffmpeg_unbounded`），不是带门的那条 `run_ffmpeg`。

    手法：把通用 ffmpeg 门堵死（并发 1、队伍 0 —— 门里再来一个**当场拒**），再让
    缩略图真生成一次。若它走的是带门那条出口，这一格会当场抛
    `AsyncSemaphoreQueueFullError`（它不属 `FfmpegError`，**不会**退成占位图），
    `get_thumbnail` 直接冒出异常 ⇒ 这一条红。
    """
    require_ffmpeg()
    monkeypatch.setenv(ffmpeg_tools.ENV_FFMPEG_MAX_CONCURRENT_JOBS, "1")
    monkeypatch.setenv(ffmpeg_tools.ENV_FFMPEG_MAX_QUEUED_JOBS, "0")
    # 通用门是进程级状态：先清掉，才轮得到上面那两个 env 生效。
    monkeypatch.setattr(ffmpeg_tools, "_JOB_GATES", {})
    gate = ffmpeg_tools.job_gate(TOOL_FFMPEG)

    release = asyncio.Event()

    async def hold() -> None:
        async def job() -> None:
            await release.wait()

        await gate.run(job)

    holding = asyncio.create_task(hold())
    await asyncio.sleep(0)
    assert gate.snapshot().active_count == 1

    make_test_video(tmp_path / "clip.mp4")
    service = _service(tmp_path)
    thumb = await service.get_thumbnail("clip.mp4", 160)

    assert thumb.name != PLACEHOLDER_FILE_NAME, "退回占位图 = 这一格没走成真生成"
    assert read_jpeg_size(thumb) == (160, 120)
    assert gate.snapshot().rejected_count == 0, "缩略图没去挤那道通用门"

    release.set()
    await holding


# ══════════════════════════════════════════════════════════════════════
# 七、时长缓存
# ══════════════════════════════════════════════════════════════════════


async def test_时长记忆_同一文件只探一次(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """键是 `路径:mtime`——同键同结果，不重复探。"""
    service = _service(tmp_path)
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"x")
    probes: list[str] = []

    async def fake_probe(file_path: str) -> float:
        probes.append(file_path)
        return 2.0

    monkeypatch.setattr(thumbnail_service, "probe_duration", fake_probe)
    assert await service.get_video_duration_cached(str(clip)) == 2.0
    assert await service.get_video_duration_cached(str(clip)) == 2.0
    assert probes == [str(clip)]


async def test_时长记忆_mtime变了要重探(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _service(tmp_path)
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"x")
    probes: list[str] = []

    async def fake_probe(file_path: str) -> float:
        probes.append(file_path)
        return float(len(probes))

    monkeypatch.setattr(thumbnail_service, "probe_duration", fake_probe)
    assert await service.get_video_duration_cached(str(clip)) == 1.0
    os.utime(clip, (1_000_000, 1_000_000))  # 换个 mtime
    assert await service.get_video_duration_cached(str(clip)) == 2.0
    assert len(probes) == 2


async def test_时长缓存_超过上限淘汰最旧的(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """缓存到 256 条就淘汰最旧的一条。"""
    service = _service(tmp_path)
    monkeypatch.setattr(thumbnail_service, "VIDEO_DURATION_CACHE_MAX", 2)
    probes: list[str] = []

    async def fake_probe(file_path: str) -> float:
        probes.append(file_path)
        return 1.0

    monkeypatch.setattr(thumbnail_service, "probe_duration", fake_probe)
    for name in ("a.mp4", "b.mp4", "c.mp4"):
        (tmp_path / name).write_bytes(b"x")
        await service.get_video_duration_cached(str(tmp_path / name))
    assert len(service._video_duration_cache) == 2
    # 最旧的那个被淘汰 → 再问它要重探。
    await service.get_video_duration_cached(str(tmp_path / "a.mp4"))
    assert len(probes) == 4


async def test_时长缓存_stat失败也探_键退化(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """stat 失败就把 mtime 当 0，**不抛**。"""
    service = _service(tmp_path)
    probes: list[str] = []

    async def fake_probe(file_path: str) -> float:
        probes.append(file_path)
        return 0.0

    monkeypatch.setattr(thumbnail_service, "probe_duration", fake_probe)
    missing = str(tmp_path / "gone.mp4")
    assert await service.get_video_duration_cached(missing) == 0.0
    assert await service.get_video_duration_cached(missing) == 0.0  # 键退化后仍然命中
    assert probes == [missing]
    assert list(service._video_duration_cache) == [f"{missing}:0"]


# ══════════════════════════════════════════════════════════════════════
# 八、真跑（真 ffmpeg；FFMPEG_PATH 没配就 skip）
# ══════════════════════════════════════════════════════════════════════


async def test_真视频_w160_出_160x120_的JPEG(tmp_path: Path) -> None:
    """★ 真生成一张缩略图，**从字节里**读出宽高与格式。

    素材是 320x240 的 `testsrc`，`scale=160:-1` → 160x120。
    """
    require_ffmpeg()
    service = _service(tmp_path)
    make_test_video(tmp_path / "clip.mp4")

    thumb = await service.get_thumbnail("clip.mp4", 160)
    assert thumb.name != PLACEHOLDER_FILE_NAME
    assert thumb.parent == tmp_path / ".stardust" / ".thumbnails"
    assert read_jpeg_size(thumb) == (160, 120)
    assert thumb.stat().st_size > 0


async def test_真视频_不给宽度_保持原尺寸(tmp_path: Path) -> None:
    """不给 `w` → 不加 `-vf scale` → 原尺寸 320x240。"""
    require_ffmpeg()
    service = _service(tmp_path)
    make_test_video(tmp_path / "clip.mp4")

    thumb = await service.get_thumbnail("clip.mp4", None)
    assert read_jpeg_size(thumb) == (320, 240)


async def test_真音频_默认宽出_320x180(tmp_path: Path) -> None:
    """音频走 `showwavespic`，不给宽度用默认的 320x180。"""
    require_ffmpeg()
    service = _service(tmp_path)
    make_test_audio(tmp_path / "tone.wav")

    thumb = await service.get_thumbnail("tone.wav", None)
    assert read_jpeg_size(thumb) == PLACEHOLDER_SIZE


async def test_真音频_w512_出_512x288(tmp_path: Path) -> None:
    """`Math.round(512 * 180 / 320)` = 288 —— 比例由高宽比推。

    Why 素材用 `.wav` 而不是 `.mp3`：这里要验的是**波形图的宽高比**，而服务选分支只看
    扩展名、参数只有 `-i <path>`（`_audio_thumbnail_args`）——容器不参与。走 WAV 是因为
    `pcm_s16le` 是**内置**编码器；`.mp3` 要 libmp3lame（未编入时用 pcm 往 mp3 容器里写，
    ffmpeg 退 **-22 EINVAL**，素材就造不出来）——素材不该取决于哪个第三方库被编了进去。
    """
    require_ffmpeg()
    service = _service(tmp_path)
    make_test_audio(tmp_path / "tone.wav")

    thumb = await service.get_thumbnail("tone.wav", 512)
    assert read_jpeg_size(thumb) == (512, 288)


async def test_真_坏文件_退占位图_320x180(tmp_path: Path) -> None:
    """扩展名是视频、内容是垃圾 → ffmpeg 非零退出 → 占位图。"""
    require_ffmpeg()
    service = _service(tmp_path)
    (tmp_path / "broken.mp4").write_bytes(b"this is not a video at all")

    thumb = await service.get_thumbnail("broken.mp4", None)
    assert thumb.name == PLACEHOLDER_FILE_NAME
    assert read_jpeg_size(thumb) == PLACEHOLDER_SIZE


async def test_真_第二次请求命中缓存(tmp_path: Path) -> None:
    """同文件同宽度的第二次请求：**不重写**那张图（mtime 不变就是可观察证据）。"""
    require_ffmpeg()
    service = _service(tmp_path)
    make_test_video(tmp_path / "clip.mp4")

    first = await service.get_thumbnail("clip.mp4", 160)
    before = first.stat().st_mtime_ns
    second = await service.get_thumbnail("clip.mp4", 160)
    assert second == first
    assert second.stat().st_mtime_ns == before


async def test_真_只配了ffmpeg没配ffprobe_照样出图(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """时长探测失败回 0 → 抽帧位置退 0.1 秒，**不是**整条路失败。

    这条也是"两个环境变量各自独立"的证据：只配 `FFMPEG_PATH` 的部署仍能出图。
    ⚠️ `delenv(FFPROBE_PATH)` 单独已经造不出"没配 ffprobe"了（随包那份会兜底）
    ⇒ 用 `keep=(TOOL_FFMPEG,)` 假装"只带了 ffmpeg 没带 ffprobe"，ffmpeg 那一份仍是真货。
    """
    require_ffmpeg()
    hide_bundled_tools(monkeypatch, keep=(TOOL_FFMPEG,))
    monkeypatch.delenv(ENV_FFPROBE_PATH, raising=False)
    service = _service(tmp_path)
    make_test_video(tmp_path / "clip.mp4")

    thumb = await service.get_thumbnail("clip.mp4", 160)
    assert read_jpeg_size(thumb) == (160, 120)


async def test_真_force_重生成一张新图(tmp_path: Path) -> None:
    """强刷：删掉旧图重抽（内容可能一样，**文件被重新写过**）。"""
    require_ffmpeg()
    service = _service(tmp_path)
    make_test_video(tmp_path / "clip.mp4")

    first = await service.get_thumbnail("clip.mp4", 160)
    before = first.stat().st_mtime_ns
    forced = await service.get_thumbnail("clip.mp4", 160, force=True)
    assert forced == first
    assert forced.stat().st_mtime_ns >= before
    assert read_jpeg_size(forced) == (160, 120)


# ══════════════════════════════════════════════════════════════════════
# 五、`blobs/preview` 的宽度解析与「绝对路径 → 视频帧」
# ══════════════════════════════════════════════════════════════════════

# 缓存键那一格用的固定时间戳（整秒：`st_mtime` 不带小数，两个平台算出来同形）。
FIXED_MTIME_SECONDS = 1_700_000_000
FIXED_MTIME_MS = float(FIXED_MTIME_SECONDS) * 1000
FIXED_MTIME_MS_TEXT = "1700000000000"


def _fake_local_generator(service: Thumbnail, content: bytes = b"local-thumb") -> list[str]:
    """把生成那一步换成"写一个字节串"，记下每次的目标路径（顺序即调用序）。"""
    calls: list[str] = []

    async def generate(
        file_path: str,
        thumb_path: Path,
        thumb_dir: Path,
        media_type: str,
        width: int | None,
    ) -> Path:
        calls.append(str(thumb_path))
        Path(thumb_path).write_bytes(content)
        return thumb_path

    service.generate_media_thumbnail = generate  # type: ignore[method-assign]
    return calls


def _local_service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Thumbnail:
    """把 OS 临时目录指到 tmp_path 下的服务实例（**不**走 `get_thumbnail_service`
    那个按工作区缓存的单例——TMPDIR 是构造期读的，得现造）。"""
    monkeypatch.setenv("TMPDIR", str(tmp_path / "os-temp"))
    return Thumbnail(tmp_path / "workspace")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, 512),  # 没给
        ("", 512),  # 空串当没给
        ([], 512),  # 空数组也当没给
        ("abc", 512),  # 解析不出 ⇒ **512**（与 /api/thumbnail 那条回 1 不同）
        ("12abc", 12),  # 前缀数字截断
        ("0", 1),  # 非空串 ⇒ 走夹取 ⇒ 抬到下限 1
        ("-5", 1),
        ("1", 1),
        ("15", 15),
        ("16", 16),
        ("512", 512),
        ("2048", 2048),
        ("2048.9", 2048),
        ("2049", 2048),
        ("99999", 2048),
        ("  160  ", 160),  # 跳过前导空白
        (["1", "2"], 1),  # 重复参数成数组 → 按逗号拼成 "1,2" → 取整数 1
        ("9" * 400, 512),  # 解析成无限大 ⇒ 不有限 ⇒ 512
    ],
)
def test_parse_blob_preview_width_逐格(raw: object, expected: int) -> None:
    r"""`blobs/preview` 的宽度解析：缺省/空串 → 512；否则按十进制解析，
    解析不出（NaN 或无限大）→ 512；其余夹到 `[1, 2048]`。

    ★ 与 `/api/thumbnail` 的 `parse_thumbnail_width` **三格里有两格不同**
    （缺省/空串 → 512 不是 `None`；NaN → 512 不是 1）——共用一个函数就会两边错一格。
    """
    assert parse_blob_preview_width(raw) == expected


def test_blob_preview_width_与_thumbnail_width_的分歧逐格() -> None:
    """★ 两个解析器**必须**分开的证据：同输入、两个结局（缺省与 NaN 各一格）。"""
    for raw in (None, "", "abc"):
        assert parse_blob_preview_width(raw) == 512
        assert parse_thumbnail_width(raw) != 512
    # 一致的那几格（下限抬到 1、上限夹到 2048）——分开的是"没给/解析不出"这两格。
    for raw in ("0", "-5", "2049"):
        assert parse_blob_preview_width(raw) == parse_thumbnail_width(raw)


def test_local_thumb_dir_落在OS临时目录不是工作区(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`local_thumb_dir`：OS 临时目录下的 `stardust-thumbnails`，按
    `TMPDIR` → `TEMP` → `/tmp` 取第一个非空值。

    改坏：跟工作区那条路共用 `<ws>/.stardust/.thumbnails` → 换了工作区读别人的缓存，
    红。空串要落到下一档（Python 的 `or` 与 `||` 是同一判据）。
    """
    monkeypatch.setenv("TMPDIR", str(tmp_path / "os-temp"))
    assert local_thumb_dir() == tmp_path / "os-temp" / "stardust-thumbnails"
    monkeypatch.setenv("TMPDIR", "")  # 空串 = 没配
    monkeypatch.setenv("TEMP", str(tmp_path / "win-temp"))
    assert local_thumb_dir() == tmp_path / "win-temp" / "stardust-thumbnails"
    monkeypatch.setenv("TEMP", "")
    assert local_thumb_dir() == Path("/tmp") / "stardust-thumbnails"


def test_本地视频缩略图_宽度闸是16到2048(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ 控制器夹的是 `[1,2048]`，**协调器**那道闸是 `[16,2048]`
    （`MIN_IMAGE_THUMBNAIL_WIDTH`），两道的下限**不是一个数**。

    ⇒ `?w=1`（或 5、15）先过控制器的夹取、再被协调器拒成
    `Width must be between 16 and 2048`。改坏：把这道闸删掉 → 这一格红。
    """
    service = _local_service(tmp_path, monkeypatch)
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"not a real video")
    for bad in (1, 15, 0):
        with pytest.raises(ThumbnailWidthOutOfRangeError) as caught:
            asyncio.run(service.get_local_video_thumbnail(str(source), bad))
        assert str(caught.value) == "Width must be between 16 and 2048"
    assert (MIN_LOCAL_THUMBNAIL_WIDTH, MAX_LOCAL_THUMBNAIL_WIDTH) == (16, 2048)


def test_本地视频缩略图_缓存键五分量与落点(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """缓存键 `("<absPath>:video:<width>:<mtime_ms>:p2")` 取 md5 前 12。

    判据：同输入同键；宽度/mtime/路径任一变就换键；后缀 `.jpg`、落 `local_thumb_dir`。
    期望值是把键的五段**在测试里重写一遍**再算 md5——少一个分量立刻红。
    """
    service = _local_service(tmp_path, monkeypatch)
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"payload")
    os.utime(source, (FIXED_MTIME_SECONDS, FIXED_MTIME_SECONDS))
    base = service._local_thumb_path(str(source), 320, FIXED_MTIME_MS)

    expected = ":".join(
        [str(source), "video", "320", FIXED_MTIME_MS_TEXT, VIDEO_POSTER_STRATEGY_VERSION]
    )
    assert base.name == hashlib.md5(expected.encode("utf-8")).hexdigest()[:12] + ".jpg"
    assert base.parent == local_thumb_dir()
    assert base.suffix == ".jpg"
    assert base != service._local_thumb_path(str(source), 640, FIXED_MTIME_MS)
    assert base != service._local_thumb_path(str(source), 320, FIXED_MTIME_MS + 1)
    assert base != service._local_thumb_path(str(tmp_path / "other.mp4"), 320, FIXED_MTIME_MS)


def test_本地视频缩略图_第二条命中缓存不再生成(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """协调器命中缓存那一格：
    第二次**不再跑 ffmpeg**（可见差别：文件 mtime 不变）。"""
    service = _local_service(tmp_path, monkeypatch)
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"payload")
    calls = _fake_local_generator(service)

    first = asyncio.run(service.get_local_video_thumbnail(str(source), 320))
    stamp = first.stat().st_mtime_ns
    second = asyncio.run(service.get_local_video_thumbnail(str(source), 320))

    assert first == second
    assert len(calls) == 1
    assert second.stat().st_mtime_ns == stamp


def test_本地视频缩略图_源文件改了就重抽(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """mtime 进键：文件被换过就不许发旧帧。

    ★ 两次写的 mtime **由本用例自己钉死**（`os.utime`，与上面缓存键那格同一手法），
    不靠"写完时钟自然往前走"这个假设：键里的 mtime 分量是**浮点毫秒**
    （`st_mtime * 1000` 全精度进键、不截断，
    `src/canvas/thumbnail_service.py` 的 `Thumbnail._local_thumb_path`）
    ⇒ **键同值的充要条件是 `st_mtime` 同值**（同一整数毫秒里亚毫秒不同 ⇒ 两边键
    **不同**、第二发会重抽）；两次紧挨着写常落进**同一个时钟步进**——本机实测
    200 次双写 **`st_mtime` 同值 139 次** ⇒ 那时键不变、第二发**合法命中**旧缓存，
    本用例就会在 `first != second` 上**假红**（同一路径两发同值）。钉死自变量之后，
    本用例考的契约一点没变：**同一路径、mtime 变了 ⇒ 换键 ⇒ 重抽**（`calls` 两次）。
    """
    service = _local_service(tmp_path, monkeypatch)
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"payload")
    os.utime(source, (FIXED_MTIME_SECONDS, FIXED_MTIME_SECONDS))
    calls = _fake_local_generator(service)

    first = asyncio.run(service.get_local_video_thumbnail(str(source), 320))
    source.write_bytes(b"a completely different payload")
    os.utime(source, (FIXED_MTIME_SECONDS + 1, FIXED_MTIME_SECONDS + 1))
    second = asyncio.run(service.get_local_video_thumbnail(str(source), 320))

    assert first != second
    assert len(calls) == 2


def test_本地视频缩略图_mtime没变就发旧缓存(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """键里 mtime 那一格是 **mtime 的浮点毫秒值**（`st_mtime * 1000` 全精度进键、
    **不截断**；无文件大小、无独立纳秒**分量**）：mtime 一动不动的两次调用
    **共享同一个键** ⇒ 第二发命中旧缓存、不重抽。

    Why 单独钉这一格：它是上面那条"改了源文件"用例的**另一面**——真实文件若在同一个
    时钟步进里被改（本机 200 次双写里 `st_mtime` 同值 **139** 次），就只有"命中旧帧"
    这一种结局。这是**有意的契约**，不是本实现的 bug；本用例把它从"偶发红"变成
    **写明的行为**，别再当 flaky 修。
    改坏了它会怎么红：往键里偷偷加纳秒/文件大小/内容哈希 ⇒ 第二发重抽
    ⇒ `len(calls)` 变 2。
    """
    service = _local_service(tmp_path, monkeypatch)
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"payload")
    os.utime(source, (FIXED_MTIME_SECONDS, FIXED_MTIME_SECONDS))
    calls = _fake_local_generator(service)

    first = asyncio.run(service.get_local_video_thumbnail(str(source), 320))
    source.write_bytes(b"a completely different payload")
    os.utime(source, (FIXED_MTIME_SECONDS, FIXED_MTIME_SECONDS))  # 时钟没走：mtime 同值
    second = asyncio.run(service.get_local_video_thumbnail(str(source), 320))

    assert first == second
    assert len(calls) == 1


def test_本地视频缩略图_过的是同一道作业门(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """本地视频这一路走的是**同一道** `run_thumbnail_job` 门：另起一道门 = 并发上限
    悄悄翻倍 ⇒ 这条钉住字段与那一道门。"""
    service = _local_service(tmp_path, monkeypatch)
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"payload")
    _fake_local_generator(service)
    seen: list[dict[str, object]] = []
    original = service.run_thumbnail_job

    async def spy(fields: object, task: object) -> Path:
        seen.append(dict(fields))  # type: ignore[arg-type]
        return await original(fields, task)  # type: ignore[arg-type]

    monkeypatch.setattr(service, "run_thumbnail_job", spy)
    asyncio.run(service.get_local_video_thumbnail(str(source), 320))
    assert seen == [{"mediaType": "local-video", "width": 320}]


def test_本地视频缩略图_队伍满时冒泡忙(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """同上那道门**真的**在管这一路：只有一个名额、队伍为 0 时，第二次调用
    冒 `ThumbnailBusyError`（路由再翻成 503 + `Retry-After: 2`）。"""
    monkeypatch.setenv(ENV_MAX_CONCURRENT_JOBS, "1")
    monkeypatch.setenv(ENV_MAX_QUEUED_JOBS, "0")
    service = _local_service(tmp_path, monkeypatch)
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"payload")
    _fake_local_generator(service)

    async def run() -> None:
        release = await service.thumbnail_jobs.acquire()
        try:
            with pytest.raises(ThumbnailBusyError):
                await service.get_local_video_thumbnail(str(source), 320)
        finally:
            release()

    asyncio.run(run())
