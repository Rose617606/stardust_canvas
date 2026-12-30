r"""视频流服务 —— 浏览器可播 MP4 的 direct／remux／transcode 三条路线。

| 这层的函数 | 对应行为 |
|---|---|
| `VideoStream.get_video_stream` | 工作区相对路径 → 可出网的视频流文件 |
| `VideoStream.get_video_playback_for_absolute_path` | 绝对路径 → 可出网的视频流文件（可选缓存根） |
| `VideoStream.generate_video_stream` | 用 ffmpeg 生成换容器／转码产物 |
| `select_video_playback_strategy` | 按容器、编码、像素格式、音轨选模式 |
| `probe_media_file` | 用 ffprobe 探测媒体元数据 |
| `run_ffprobe_json` | 跑 ffprobe 并解析 JSON |
| `parse_max_height` | 解析并夹取 `maxHeight` |
| `ffmpeg_timeout_ms` | ffmpeg 超时毫秒数 |

## 三条模式：direct / remux / transcode

`select_video_playback_strategy` 是这条路线的**大脑**，判据四步：

- **h264Compatible**：编解码器是 h264、像素格式在 {yuv420p, yuvj420p}、
  高度大于 0 且不超过上限；
- **audioCompatible**：没有音轨，或音轨编解码器在 {aac, mp3}；
- **isMp4Container**：扩展名是 `.mp4`，且格式名集合为空或含 `mp4`；
- **分派**：三者全真 → `direct`（源文件直接发，不落缓存）；只有 h264Compatible 真
  → `remux`（只换容器，视频流 copy）；其余 → `transcode`（重编码）。

⚠️ **`h264Compatible` 里含着"高度不超过上限"**：高过上限的 mp4/h264 **不是** remux
而是 **transcode**（ffmpeg 要先缩放）。这一格是**真跑核对过**的
（`测试数据`，证据在实现说明），不是照着读代码推的
——第一版我自己把它猜成了 remux。

## 缓存：一份落在 `.stardust/.video-streams/`

- 目录：工作区根下的 `.stardust/.video-streams`。
- 键：把相对路径、文件字节数、mtimeMs、`h<maxHeight>` 与播放策略版本五段
 用 `:` 连接后取 md5 的前 12 位。`mtimeMs` 与字节数**一起进键**：文件被改过就该重转。
- `direct` 那一条**不落任何文件**，直接把源文件路径交给路由。

## 并发：**共用缩略图那道门**

`get_video_playback_for_absolute_path` 走的是缩略图任务的同一道门
——即**同一个**信号量（一个实例同时服务缩略图、视频流、波形三条路）。
所以这里落的是 `get_thumbnail_service(base_dir).run_thumbnail_job(...)`，
**不是**另起一道门：另起一道会让"同时最多 2 个 ffmpeg"变成 4 个。
同一份去重表（`inflightVideoStreams`）也按工作区一份，故本模块与 `thumbnail_service`
同一形状：一个工作区一个实例（`get_video_stream_service`）。

## 只 import、不修改的三处

① `canvas/ffmpeg_tools.py`（媒体-1 的接入层，已过独立复核）；
② `canvas/thumbnail_service.py`（门与去重表在那里）；③ `server/routers/media_files.py`
的 `safe_resolve`（越界判据只能有一份）。本模块**一个旧文件都没改**。

## `cacheRoot` 支（已装齐）——它的真入口是 D 族 A 组

`get_video_playback_for_absolute_path` 的签名里有 `cacheRoot` 与 `signal` 两个可选参数：

- **`cacheRoot`**（资产中心的缓存根）：设了它才走
 「缓存落到它下面 ＋ 命中时触摸 `utimes` ＋ `pruneAssetCenterVideoCache`（只留 5 条、
 清 24 小时前的废弃 tmp）」。**★ 全 bundle 三个调用点**（逐处核过）：
 （`videoPlayback`，媒体-3 **不传**）、（`getVideoStream`，
 不传）、**（`serveCompatibleVideo`，传 `<assetCenterRoot>/.video-streams`）**
 ⇒ **真入口是资产中心那两条 `blobs/playback` 与 `attachments/:aid/playback`**
 （`asset_center.py` 的三条 A 组路由）。
 ~~本文档旧话：「它的主人在 `videoPlayback`（媒体-3）」~~——**那句指错了对象**：
 媒体-3 恰恰是**唯一**明确不传的那个，正是它的**反例**。
 （D8-A 组更正；更正前的判断依据是"没看见调用点"，不是"看见了别的调用点"。）
 没设 `cacheRoot` 的老路（媒体-2 / 媒体-3）**一条缓存都不动**——工作区 `.stardust/.video-streams`
 是用户的，按"只留 5 条"删会真丢东西，所以 prune 的门口是"只在设了 `cacheRoot` 时清"。
- **`signal`**（客户端断开中止，等 `throwIfAborted`）：本仓库还没有那条链
 （全仓一致，不是本包的特例）。

`signal` 写进了实现说明。**它今天仍然没有调用方**——现在搬过来只能配一套
没有入口的测试，那正是"看起来覆盖了、其实没跑过"的那类假绿。

## ~~一笔已知欠账（继承了媒体-1 的第 4 栏第 4 条）~~ → 已还

~~本仓库的 `ffmpeg_tools.run_tool` 没有第二道门。~~
**【媒体补牙小件批】门装好了**：
两道通用门落在 `ffmpeg_tools`（`run_ffmpeg` / `run_ffprobe` 过门，`run_*_unbounded` 不过门），
位置与"哪几条路走门"的对照表在那个模块的 docstring 里。本模块的两处调用
（`run_ffprobe_json` 的 ffprobe、`generate_video_stream` 的 ffmpeg）**自动**落在门内
——它们 import 的就是带门那两个名字，一行没改。
补的那一格：`run_ffprobe_json` 现在连 `AsyncSemaphoreError` 一起吞（这里的 `catch`
是裸的），否则"队伍满了"会从"没有元数据"变成一次 500。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import re
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from stat import S_ISREG
from typing import Any, Awaitable, Callable, Final

from canvas.asset_center.helpers import path_extname
from canvas.async_semaphore import AsyncSemaphoreError
from canvas.ffmpeg_tools import (
    FfmpegError,
    FfmpegNotFoundError,
    FfmpegNotConfiguredError,
    ffmpeg_executable,
    run_ffmpeg,
    run_ffprobe,
)
from canvas.number_parse import parse_number
from canvas.media_file_types import EXT_TYPE_MAP
# 用 `trim_text` 而不是 `str.strip`：`formatNames` 那一格要的是 JS 的
# `String.prototype.trim` 口径，两边去的空白集**双向不同**（见 `value_semantics.trim_text`
# 的差集表）。`asset_preview.py` 也这么借。
from canvas.value_semantics import trim_text
from canvas.thumbnail_service import (
    THUMBNAIL_DIR_NAME,
    THUMBNAIL_GENERATE_SLOW_MS,
    get_thumbnail_service,
    number_to_text,
    js_round,
)

logger = logging.getLogger(__name__)

# ── 常量（按调用位置逐条核对）─────────────────────────────────────

# 缓存目录相对工作区根的路径——`.stardust` 与缩略图共用。
VIDEO_STREAM_CACHE_DIR_NAME: Final = ".video-streams"

# 播放策略版本 `browser-mp4-v1`——进缓存键，策略一变旧缓存就全部失效。
VIDEO_PLAYBACK_PROFILE_VERSION: Final = "browser-mp4-v1"

# 控制器那两行的三个数。
DEFAULT_MAX_HEIGHT: Final = 480
MIN_MAX_HEIGHT: Final = 144
MAX_MAX_HEIGHT: Final = 1080

# `BROWSER_SAFE_PIXEL_FORMATS`/ `MP4_SAFE_AUDIO_CODECS`。
BROWSER_SAFE_PIXEL_FORMATS: Final = frozenset({"yuv420p", "yuvj420p"})
MP4_SAFE_AUDIO_CODECS: Final = frozenset({"aac", "mp3"})

# 三种模式名。
MODE_DIRECT: Final = "direct"
MODE_REMUX: Final = "remux"
MODE_TRANSCODE: Final = "transcode"

# 出网内容类型——路由用；放这里是为了"内容类型"只有一个出处。
VIDEO_STREAM_CONTENT_TYPE: Final = "video/mp4"

# 四条出网句子。
FILE_NOT_FOUND_MESSAGE: Final = "文件不存在"
UNSUPPORTED_TYPE_TEMPLATE: Final = "Unsupported file type for video stream: {extension}"
FFMPEG_UNAVAILABLE_MESSAGE: Final = "ffmpeg 服务不可用"
GENERATION_FAILED_TEMPLATE: Final = "视频流生成失败：{message}"

# 资产中心缓存的两条阈值——只在 `cacheRoot` 设了时才用得上。
# 5 与"24 小时"是既定数值：留 5 条是因为回看列表里通常只有最近几条会被再打开；
# 废弃 tmp 隔一天清，是因为**在飞的转码**可能正占着它（清早了就是把别人的活删了）。
ASSET_CENTER_VIDEO_CACHE_MAX_ENTRIES: Final = 5
ASSET_CENTER_VIDEO_TEMP_MAX_AGE_MS: Final = 24 * 60 * 60 * 1_000

# 两类文件名的判据：已完成的 12 位十六进制 + `.mp4`；
# 废弃的中间产物 = 在它后面再挂 `.<uuid>.tmp.mp4`（落盘两段）。
COMPLETED_STREAM_NAME_PATTERN: Final = re.compile(r"^[a-f\d]{12}\.mp4$", re.IGNORECASE)
ABANDONED_STREAM_TEMP_PATTERN: Final = re.compile(
    r"^[a-f\d]{12}\.mp4\.[0-9a-f-]+\.tmp\.mp4$", re.IGNORECASE
)

# `FFMPEG_TIMEOUT_MS`：转码的超时，**不是**缩略图那 15 秒。
ENV_FFMPEG_TIMEOUT_MS: Final = "STARDUST_FFMPEG_TIMEOUT_MS"
FFMPEG_TIMEOUT_FALLBACK_MS: Final = 300_000

# ffmpeg 参数里的字面量。抽出来是为了让"有没有偷偷改过参数"
# 在代码里一眼可查，也让测试能对整条 argv 断言。
_WEB_SAFE_AUDIO_ARGS: Final = ("-c:a", "aac", "-b:a", "160k", "-ac", "2")
_COPY_AUDIO_ARGS: Final = ("-c:a", "copy")
_NO_AUDIO_ARGS: Final = ("-an",)
_H264_ARGS: Final = ("-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p")
_COPY_VIDEO_ARGS: Final = ("-c:v", "copy")
_TAIL_ARGS: Final = ("-movflags", "+faststart", "-avoid_negative_ts", "make_zero")
# 缩放那一格：**偶数对齐**（`trunc(oh*a/2)*2`），因为 yuv420p 要求宽高是偶数。
SCALE_TO_MAX_HEIGHT_TEMPLATE: Final = "scale='trunc(oh*a/2)*2:{even_height}'"
SCALE_EVEN_ONLY: Final = "scale='trunc(iw/2)*2:trunc(ih/2)*2'"
EVEN_ALIGNMENT: Final = 2
MIN_SCALE_HEIGHT: Final = 2

# ── 域异常（这一族与缩略图那一族同形，但句子不同）────────────────────

class VideoStreamError(Exception):
    """这条路线所有"已知失败"的基类。"""

class VideoStreamPathTraversalError(VideoStreamError):
    """`safeResolve` 拒了 → 400 `检测到路径越界`。"""

    def __init__(self) -> None:
        super().__init__("检测到路径越界")

class VideoStreamSourceNotFoundError(VideoStreamError):
    """`stat` 说没这个人 → 404 `文件不存在`。"""

    def __init__(self) -> None:
        super().__init__(FILE_NOT_FOUND_MESSAGE)

class VideoStreamUnsupportedTypeError(VideoStreamError):
    """扩展名不是视频 → 400（句子里带扩展名）。"""

    def __init__(self, extension: str) -> None:
        super().__init__(UNSUPPORTED_TYPE_TEMPLATE.format(extension=extension))
        self.extension = extension

class VideoStreamGenerationFailedError(VideoStreamError):
    """ffmpeg 没能产出 → 404（句子里带 ffmpeg 的表述）。"""

    def __init__(self, message: str) -> None:
        super().__init__(GENERATION_FAILED_TEMPLATE.format(message=message))
        self.detail = message

# ── 纯函数：控制器那一格 ────────────────────────────────────────────

def parse_max_height(raw_value: object) -> int:
    r"""`maxHeight` → `144…1080` 的整数；没给/解析不出 → **480**。

 解析口径：按十进制取整，缺省 480；结果不是有限数也回 480；有限数再夹到
 `[144, 1080]`。三处与缩略图那一格**故意不同**，各有依据：

 - **没给是 480，不是"原尺寸"**（缩略图那格的 `w` 没给是 `undefined`）——
 视频流永远有一个上限，因为它要给浏览器一个可播的码率；
 - **十进制取整失败也回 480**（不是缩略图那样的"抬到下限 1"）：
 `?maxHeight=abc` 在旧行为里就是 480；
 - **`?maxHeight=`（空串）是假值** → 480（空串不进取整那一支）。

 ⚠️ **超长数字串这一格是我们兜的**：400 位数字串在 JS 里取整得 `Infinity` →
 不是有限数 → 480（真跑核对过）；而本仓库共用的 `js_parse_int`
 在最后一步转浮点时溢出会抛 `OverflowError`（→ 500）。
 这里把它接住当 `None` 处理，**结果落在 480**。共用的那个函数本身
 不在本文件可改范围，没改——记录在实现说明。
 """
    from canvas.files_read_service import js_parse_int

    if raw_value is None or raw_value == "" or raw_value == []:
        return DEFAULT_MAX_HEIGHT
    try:
        requested = js_parse_int(raw_value)
    except OverflowError:
        # 见 docstring：这一格按 Infinity → 不有限 → 480。
        logger.debug("maxHeight overflowed float64: %r", raw_value)
        return DEFAULT_MAX_HEIGHT
    if requested is None:
        return DEFAULT_MAX_HEIGHT
    return min(max(requested, MIN_MAX_HEIGHT), MAX_MAX_HEIGHT)

def ffmpeg_timeout_ms() -> int:
    """`FFMPEG_TIMEOUT_MS`：环境变量取整为正数就用它，否则 **300 秒**。

 ⚠️ 与缩略图那条路的 15 秒**不是同一个数**：缩略图那层按 15 秒超时调，
 视频流走 `FFMPEG_TIMEOUT_MS`。
 一段十分钟的视频转码长得过 15 秒——把它俩当成一个数，转码会被自己的超时杀掉。

 Why 这个函数在本模块而不是 `ffmpeg_tools`：它是**调用方**的旋钮（媒体-1 那一层
 的 `FFMPEG_DEFAULT_TIMEOUT_MS` 是缩略图传的那个 15 秒）。并回去的落点是
 `ffmpeg_tools`，但那不在本文件可改范围——记录在实现说明。
 """
    from canvas.files_read_service import js_parse_int

    raw = os.environ.get(ENV_FFMPEG_TIMEOUT_MS)
    if raw is None or raw == "":
        return FFMPEG_TIMEOUT_FALLBACK_MS
    try:
        parsed = js_parse_int(raw)
    except OverflowError:
        parsed = None
    if parsed is None or parsed <= 0:
        return FFMPEG_TIMEOUT_FALLBACK_MS
    return parsed

# ── 纯函数：探测结果的形状（`probe`）────────────────

@dataclass(frozen=True)
class VideoStreamInfo:
    """`probe.video`。字段名按本仓库的 snake_case。"""

    codec: str | None
    pixel_format: str | None
    width: float | None
    height: float | None
    fps: float | None
    bit_rate: float | None
    duration: float | None

@dataclass(frozen=True)
class AudioStreamInfo:
    """`probe.audio`。"""

    codec: str | None
    sample_rate: float | None
    channels: float | None
    bit_rate: float | None
    duration: float | None

@dataclass(frozen=True)
class FormatInfo:
    """`probe.format`——**六个字段全缺时整块不出**。"""

    format_name: str | None
    duration: float | None
    bit_rate: float | None
    size: float | None

@dataclass(frozen=True)
class MediaProbe:
    """`probe` 的返回。

 `format` 是 `None` 表示"四个字段一个都没有"（整块不挂）。
 `video` / `audio` 是 `None` 表示**这个流不存在**——与"流在、字段空"是两回事，
 策略那一格读的正是这个区别（探测结果里视频流的高度，可能整块缺失）。
 """

    has_video: bool
    has_audio: bool
    format: FormatInfo | None = None
    video: VideoStreamInfo | None = None
    audio: AudioStreamInfo | None = None

@dataclass(frozen=True)
class VideoPlaybackStrategy:
    """`selectVideoPlaybackStrategy` 的返回。

 `copy_audio` 只在 `remux` 上有意义（`direct` 不落文件、`transcode` 一定重编码音轨）。
 """

    mode: str
    copy_audio: bool = False

def _parse_numeric(value: object) -> float | None:
    """`parseNumeric(value)`：转不出有限数 → `None`。

 口径：空值（`undefined` / `null` / 空串）→ `None`；数字原样取，其余按 JS 的
 `Number` 规则转，再要求有限。
 ⚠️ **是 `Number` 不是 `parseFloat`**：ffprobe 回的是 JSON，`"N/A"` → NaN、
 `"0x10"` → **16**（`Number` 认十六进制）、`"720x"` → NaN（`parseFloat` 会收 720）。
 三条都真跑 node 核对过（实现说明）。`Number` 的规则本体在 `canvas/number_parse.py`，
 这里只做"标量 + 有限性"这层包装——**规则只有一份**。
 """
    if value is None or value == "":
        return None
    parsed = parse_number(value)
    if parsed is None or not math.isfinite(parsed):
        return None
    return parsed

def _parse_fps(value: object) -> float | None:
    """`parseFps(value)`：`"分子/分母"` → 三位小数的帧率。

 三处对齐：**没有斜杠 → `None`**（`"24"` 这种裸帧率不认）；
 **分母 0 / 非数 → `None`**；**四舍五入到三位小数**（半数向 +∞，
 故用 `js_round` 而不是 Python 的银行家舍入）。
 """
    if not value or not isinstance(value, str):
        return None
    parts = value.split("/")
    if len(parts) != 2:
        return None
    num = parse_number(parts[0])
    den = parse_number(parts[1])
    if num is None or den is None or not math.isfinite(num) or not math.isfinite(den):
        return None
    if den == 0:
        return None
    fps = num / den
    if not math.isfinite(fps) or fps <= 0:
        return None
    return js_round(fps * 1e3) / 1e3

def _stream_text(stream: dict[str, Any], key: str) -> str | None:
    """流里的一个**文本**字段（`codec_name` / `pix_fmt`）：不是字符串就是"没给"。

 Why 要挡一层：这两个字段直接取自流对象，正常只会是字符串或 `undefined`
（ffprobe 的 JSON 就这么回）；我们这层面对的是**同一个 JSON**，
挡的只是"畸形输入"——它进去以后会在取小写时抛，
而抛在 `probe` 里会被调用方的 catch 吞成 `null`（一个字段坏 → 整份探测作废）。
 这里按"没给"处理：策略那一格反正要拿它跟 `"h264"` 比。
 """
    value = stream.get(key)
    return value if isinstance(value, str) else None

def _find_stream(
    streams: list[Any], *, codec_type: str, skip_attached_pic: bool
) -> dict[str, Any] | None:
    """按流类型取第一条。

 ⚠️ 这一格与 `ffmpeg_tools.find_primary_video_stream` **不是同一个判据**：
 那个服务的是 `probeMedia`，跳过 `attached_pic` 的判法
 是"`disposition.attached_pic in (1, "1")`"，而 `probe` 这一格只认数字 1——
 **字符串 "1" 在 `probe` 里不算封面**。
 两处行为对 ffprobe 的真实输出（数字 1）相同，对畸形输入不同；
 把 `probe` 接到那个函数上会悄悄改掉一条我们没测过的格。
 """
    for stream in streams:
        if not isinstance(stream, dict):
            continue
        if stream.get("codec_type") != codec_type:
            continue
        if skip_attached_pic:
            disposition = stream.get("disposition")
            attached_pic = disposition.get("attached_pic") if isinstance(disposition, dict) else None
            if attached_pic == 1:
                continue
        return stream
    return None

def build_probe(parsed: object) -> MediaProbe:
    """`runFfprobe` 解出来的 JSON → `MediaProbe`。

 **非字典的 JSON 不抛**：对数组同样取不到流（缺省回退成空表），
 所以这里按"没有流"处理——行为一致，且这条路线上任何异常都会被
 调用方的 `catch` 吞成 `null`，抛反而会**多**出一种行为。
 """
    streams = parsed.get("streams") if isinstance(parsed, dict) else None
    if not isinstance(streams, list):
        streams = []
    video_stream = _find_stream(streams, codec_type="video", skip_attached_pic=True)
    audio_stream = _find_stream(streams, codec_type="audio", skip_attached_pic=False)

    format_block = parsed.get("format") if isinstance(parsed, dict) else None
    format_name = format_block.get("format_name") if isinstance(format_block, dict) else None
    format_duration = _parse_numeric(
        format_block.get("duration") if isinstance(format_block, dict) else None
    )
    format_bit_rate = _parse_numeric(
        format_block.get("bit_rate") if isinstance(format_block, dict) else None
    )
    format_size = _parse_numeric(
        format_block.get("size") if isinstance(format_block, dict) else None
    )
    # 门是"四个里**任一个**不是 undefined 就挂上 format"。
    has_format = isinstance(format_block, dict) and (
        "format_name" in format_block
        or format_duration is not None
        or format_bit_rate is not None
        or format_size is not None
    )

    video: VideoStreamInfo | None = None
    if video_stream is not None:
        video_duration = _parse_numeric(video_stream.get("duration"))
        video = VideoStreamInfo(
            codec=_stream_text(video_stream, "codec_name"),
            pixel_format=_stream_text(video_stream, "pix_fmt"),
            width=_parse_numeric(video_stream.get("width")),
            height=_parse_numeric(video_stream.get("height")),
            # `avg_frame_rate` 为空时回退 `r_frame_rate`：**空串也算没给**（空值回退
            # 不收空串，而 ffprobe 回的空串在 `parseFps` 里第一句就被假值判断挡掉，两处一致）。
            fps=_parse_fps(video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate")),
            bit_rate=_parse_numeric(video_stream.get("bit_rate")),
            # 流上的时长缺省时回退到格式块的时长。
            duration=video_duration if video_duration is not None else format_duration,
        )

    audio: AudioStreamInfo | None = None
    if audio_stream is not None:
        audio_duration = _parse_numeric(audio_stream.get("duration"))
        audio = AudioStreamInfo(
            codec=_stream_text(audio_stream, "codec_name"),
            sample_rate=_parse_numeric(audio_stream.get("sample_rate")),
            channels=_parse_numeric(audio_stream.get("channels")),
            bit_rate=_parse_numeric(audio_stream.get("bit_rate")),
            duration=audio_duration if audio_duration is not None else format_duration,
        )

    return MediaProbe(
        has_video=video is not None,
        has_audio=audio is not None,
        format=(
            FormatInfo(
                format_name=format_name if isinstance(format_name, str) else None,
                duration=format_duration,
                bit_rate=format_bit_rate,
                size=format_size,
            )
            if has_format
            else None
        ),
        video=video,
        audio=audio,
    )

def select_video_playback_strategy(
    extension: str, probe: MediaProbe | None, max_height: int
) -> VideoPlaybackStrategy:
    """`selectVideoPlaybackStrategy(extension, probe, maxHeight)`。

 每一格的期望值由用例逐条钉住（策略表按容器、编码、像素格式、音轨分行覆盖），
 不是照着读代码推出来的。
 """
    video = probe.video if probe is not None else None
    codec = video.codec.lower() if video is not None and video.codec is not None else None
    pixel_format = (
        video.pixel_format.lower()
        if video is not None and video.pixel_format is not None
        else None
    )
    height = video.height if video is not None and video.height is not None else 0

    h264_compatible = (
        codec == "h264"
        and pixel_format is not None
        and pixel_format in BROWSER_SAFE_PIXEL_FORMATS
        and height > 0
        and height <= max_height
    )

    audio_codec = (
        probe.audio.codec.lower()
        if probe is not None and probe.audio is not None and probe.audio.codec is not None
        else None
    )
    has_audio = probe.has_audio if probe is not None else False
    audio_compatible = (not has_audio) or (
        audio_codec is not None and audio_codec in MP4_SAFE_AUDIO_CODECS
    )

    format_names = _format_name_set(probe)
    is_mp4_container = extension == ".mp4" and (len(format_names) == 0 or "mp4" in format_names)

    if is_mp4_container and h264_compatible and audio_compatible:
        return VideoPlaybackStrategy(mode=MODE_DIRECT)
    if h264_compatible:
        return VideoPlaybackStrategy(mode=MODE_REMUX, copy_audio=bool(audio_compatible))
    return VideoPlaybackStrategy(mode=MODE_TRANSCODE)

def _format_name_set(probe: MediaProbe | None) -> set[str]:
    """`formatName` 那一格：小写、按 `,` 切、逐段 trim、去掉空串。

 分三步："切分 → 逐段 trim → 丢空串"；`trim` 是 **JS 的
 `String.prototype.trim`**（25 个码位，`U+FEFF` 在内、
 `U+0085`/`U+001C`-`U+001F` 不在内），所以这里用 `trim_text` 而不是 `str.strip`。
 差别是**真的会分叉**：`"mp4,\\ufeffwebm"` 按 JS 口径得 `{mp4, webm}`，
 用 `str.strip` 会得 `{mp4, \\ufeffwebm}` —— 而这一格的结果直接决定
 `isMp4Container`（→ direct 还是 remux），错一格就是"能直接播的走了转码"。

 `"mov,mp4,m4a,3gp,3g2,mj2"` → 6 个名字；空串/缺失 → **空集合**
 （而空集合在 `isMp4Container` 那一格算"容器没意见"，见那半句判据）。
 """
    if probe is None or probe.format is None or probe.format.format_name is None:
        return set()
    names: set[str] = set()
    for name in probe.format.format_name.lower().split(","):
        trimmed = trim_text(name)
        if trimmed:  # 真值判断：空串被丢
            names.add(trimmed)
    return names

# ── ffprobe 那一格 ──────────────────────────────────────────────────

async def run_ffprobe_json(file_path: str) -> object | None:
    """`runFfprobe(filePath, signal)`：**任何失败都回 `None`**。

 `execFile` 与 `JSON.parse` 一起包在 `try` 里，`catch` 只留一条 debug 日志。
 我们对齐这个出口（`FfmpegError` 与 JSON 坏都收成 `None`），但把日志留在 debug 级
 ——`probe` 的调用方会把它当"没有元数据"，这**不是**要人半夜爬起来的那种错。

 ⚠️ 两个异常家族都收（补）：`run_ffprobe` 现在**过通用 ffprobe 门**
 ，门满/等超时抛的是 `AsyncSemaphore*Error`——这一格的
 `catch` 是**裸的**，照样吞成 `null`。
 少收一族就会让"队伍满了"从"没有元数据"变成一次 500。
 """
    args = ["-v", "quiet", "-show_streams", "-show_format", "-of", "json", file_path]
    try:
        result = await run_ffprobe(args)
    except (FfmpegError, AsyncSemaphoreError) as error:
        logger.debug("ffprobe failed for %s: %s", file_path, error)
        return None
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as error:
        logger.debug("ffprobe returned non-JSON for %s: %s", file_path, error)
        return None

async def probe_media_file(file_path: str) -> MediaProbe | None:
    """`probe(filePath, signal)`；`ffprobe` 失败 → `None`。

 ⚠️ **`None` 不等于"文件坏了"**：它是"没有元数据"，策略那一格据此走 `transcode`
 兜底（探测失败按"没有元数据"处理，就是这个意思）。所以这条路上
 **不许**把 `None` 升级成 500——那会把一个能播的文件拦在门外。
 """
    parsed = await run_ffprobe_json(file_path)
    if parsed is None:
        return None
    return build_probe(parsed)

# ── 服务 ────────────────────────────────────────────────────────────

class VideoStream:
    """一个工作区一个实例（去重表 `inflightVideoStreams` 是**进程级**状态）。

 Why 去重表必须跨请求：同一段视频被三个客户端同时打开时，只跑一次 ffmpeg
 ，另外两个等同一份结果——不这样，一次"边下边播"会变成三次转码。
 """

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir)
        self._inflight: dict[str, asyncio.Task[Path]] = {}

    # ── 主入口 ──────────────────────────────────────────────────────

    async def get_video_stream(self, rel_path: str, max_height: int) -> Path:
        """`getVideoStream(relPath, maxHeight)`→ 可出网的文件路径。

 返回的可能是**源文件本身**（`direct`），也可能是 `.stardust/.video-streams/` 里的
 转码产物。调用方（路由）只负责把它发出去——路由**不分**这两种情形，
 （路由一视同仁地把路径发出去）。
 """
        # Why 挪线程：`_safe_resolve` 走 `realpath`（两次 lstat），是盘上调用；
        # 判据落在跨文件的 `media_files.safe_resolve`，机器闸不解这一格。
        resolved_path = await asyncio.to_thread(self._safe_resolve, rel_path)
        return await self.get_video_playback_for_absolute_path(
            resolved_path, max_height
        )

    async def get_video_playback_for_absolute_path(
        self, file_path: str, max_height: int, cache_root: Path | None = None
    ) -> Path:
        """`getVideoPlaybackForAbsolutePath(filePath, maxHeight, cacheRoot)`。

 `cache_root`（资产中心的缓存根；那条路由传 `<assetCenterRoot>/.video-streams`）
 设了才走三支：缓存落它下面、键的路径分量改用**绝对路径**、
 命中时触摸 `utimes` ＋ 生成完 `prune`。
 没设就与老路（媒体-2 / 媒体-3）**行为一致**——那两条路由不动别人的缓存目录。

 ⚠️ 签名后面还有一个 `signal`（客户端断开中止），**本包不实现**
 （无入口，见模块 docstring 末节）。
 """
        mtime_ms = 0.0
        file_size = 0
        try:
            stat_result = await asyncio.to_thread(os.stat, file_path)
            if not S_ISREG(stat_result.st_mode):
                # 非普通文件 → 404——目录、设备文件都走这格。
                raise VideoStreamSourceNotFoundError()
            mtime_ms = stat_result.st_mtime * 1000
            file_size = stat_result.st_size
        except VideoStreamSourceNotFoundError:
            raise
        except FileNotFoundError as error:
            # 只把 ENOENT 收成 404；权限错、路径过长照抛（→500）。
            raise VideoStreamSourceNotFoundError() from error

        # 扩展名按 `path.extname` 口径取再小写，**不是** `os.path.splitext`：
        # 两者对点打头的文件名判据不同（`path.extname`：`"..mp4" → ".mp4"`、`"..." → "."`；splitext 给空串）。
        # 用 splitext 会让 `..mp4` 被误拒成 400「Unsupported file type」——按前者是过闸的
        # （`.mp4` 在 MEDIA_EXTENSIONS 里）。`path_extname` 是本仓库既有的
        # 共同实现件（55 例语料），收口更正。
        extension = path_extname(file_path).lower()
        if EXT_TYPE_MAP.get(extension) != "video":
            raise VideoStreamUnsupportedTypeError(extension)

        # Why 挪线程：`_require_ffmpeg` → `ffmpeg_executable` 探包内目录与系统
        # PATH（一串 `is_file` / `which`），是阻塞盘调用；跨文件调用，机器闸追不到。
        # 位置不变 = "没配 ffmpeg"仍然先于任何子进程报出来。
        await asyncio.to_thread(_require_ffmpeg)

        # 探测失败不是错误，是"没有元数据"。
        probe = await probe_media_file(file_path)
        strategy = select_video_playback_strategy(extension, probe, max_height)

        if strategy.mode == MODE_DIRECT:
            # 源文件本身就能播：一个字节都不落盘，交给路由直接发（Range 也照发）。
            return Path(file_path)

        # 缓存目录：设了 `cacheRoot` 就用它，否则用工作区下的 `.stardust/.video-streams`。
        stream_dir = (
            cache_root
            if cache_root is not None
            else self.base_dir / THUMBNAIL_DIR_NAME / VIDEO_STREAM_CACHE_DIR_NAME
        )
        await asyncio.to_thread(stream_dir.mkdir, parents=True, exist_ok=True)

        stream_path = self._stream_path(
            stream_dir, file_path, file_size, mtime_ms, max_height, cache_root=cache_root
        )
        if await asyncio.to_thread(stream_path.exists):
            if cache_root is not None:
                # 命中就触摸 mtime——prune 按 mtime 排"最近 5 条"，
                # 不触摸的话**刚被读过的那份**会被当成最老的删掉，下一次请求又要重转。
                touched_at = time.time()
                try:
                    # 触摸时间用 `os.utime`（Python 里没有 `os.utimes` 这个名字）。
                    # Why 挪线程：utime 写盘元数据；命中缓存这条快路不该卡事件循环。
                    await asyncio.to_thread(
                        os.utime, stream_path, (touched_at, touched_at)
                    )
                except OSError:
                    # 触摸失败不该拦住出片，但也不能不吭声（吞异常、记一条 debug）。
                    logger.debug("could not touch the cached stream: %s", stream_path)
                await self.prune_asset_center_video_cache(cache_root, stream_path)
            return stream_path

        inflight = self._inflight.get(str(stream_path))
        if inflight is not None:
            return await asyncio.shield(inflight)

        async def generate_then_prune() -> Path:
            """prune 在**同一段等待链**里——等结果的人一起等 prune 跑完；
 且此刻 `stream_path` 还在 `_inflight` 里（清理回调尚未跑），
 prune 的"受保护路径"因此罩得住它。"""
            result = await self._run_video_stream_job(
                max_height,
                lambda: self.generate_video_stream(
                    file_path, stream_path, max_height, probe, strategy
                ),
            )
            if cache_root is not None:
                await self.prune_asset_center_video_cache(cache_root, stream_path)
            return result

        task = asyncio.get_running_loop().create_task(generate_then_prune())
        self._inflight[str(stream_path)] = task
        task.add_done_callback(lambda _: self._forget_inflight(stream_path, task))
        return await asyncio.shield(task)

    def _stream_path(
        self,
        stream_dir: Path,
        file_path: str,
        file_size: int,
        mtime_ms: float,
        max_height: int,
        cache_root: Path | None = None,
    ) -> Path:
        """缓存键：路径、字节数、mtimeMs、`h<max>` 与版本五段连接后取 md5 前 12 位。

 五个分量各自管一件事：改了文件（字节数或 mtime）→ 重转；
 换了 `maxHeight` → 另存一份（`h480` 与 `h1080` 是两个文件）；
 换了播放策略（`VIDEO_PLAYBACK_PROFILE_VERSION`）→ 整批作废。

 ★ **第 1 分量按 `cacheRoot` 分两格**：设了 `cacheRoot` 走**绝对路径**，
 没设才走相对工作区的路径。
 Why 不能统一：资产中心那条的源文件在**库根**下（`baseDir` 之外），
 `relpath` 会吐一串 `..\\..\\` —— 那个串在同一个工作区里是稳定的，但换个工作区
 开同一个库就变了，缓存会无谓地重转；更要紧的是它与媒体-3 的相对路径缓存
 **分居两个目录**（`cacheRoot` vs `<ws>/.stardust/.video-streams`），键不同才分得开。

 `mtimeMs` 走 `number_to_text`（JS 的 `String` 数字转字符串口径）：整值不带小数点，
 按 JS 口径拼出来的串**同形**——同形是为了将来核对"两边的键对不对得上"
（本仓库的 mtime 精度与 Node 不完全一致，见实现说明）。
 """
        path_component = (
            os.path.abspath(file_path)
            if cache_root is not None
            else os.path.relpath(file_path, self.base_dir)
        )
        hash_input = ":".join(
            [
                path_component,
                number_to_text(float(file_size)),
                number_to_text(mtime_ms),
                f"h{max_height}",
                VIDEO_PLAYBACK_PROFILE_VERSION,
            ]
        )
        digest = hashlib.md5(  # noqa: S324 —— 这里只当缓存键，md5 够用
            hash_input.encode("utf-8")
        ).hexdigest()
        return stream_dir / f"{digest[:12]}.mp4"

    async def prune_asset_center_video_cache(
        self, cache_root: Path, current_path: Path
    ) -> None:
        """`pruneAssetCenterVideoCache(cacheRoot, currentPath)`。

 只服务资产中心那条缓存（`cacheRoot` 设了才被调）。两件事：

 1. **已完成的那批只留 5 条**（按 mtime 降序，只留前 5 条）——
 回看列表里通常只有最近几条会被再打开；
 2. **清掉 24 小时前的废弃中间产物**（`^<12hex>.mp4.<uuid>.tmp.mp4$`）——
 在飞的转码可能正占着它，所以门槛是一整天，不是"立刻"。

 **受保护集合**：当前这份 ＋ 所有在飞的 —— 少了它，
 一次并发请求会把自己或邻居正在写的文件删掉。

 ⚠️ 整段一个 `try` 包住、**任何**失败只记一条 debug：
 GC 失败绝不该让出片失败。这不是"静默失败"——它在进程日志里留了痕，
 只是不进响应体。
 """
        try:
            now_ms = time.time() * 1000
            # `Dirent.isFile` 在 Node 里是 **lstat 语义**（不跟符号链接），
            # 本仓库用 `follow_symlinks=False` 对齐。
            # Why: scandir/lstat/is_file 全是阻塞盘调用，整段一次挪线程——别只把
            # scandir 挪走、把同步尾巴留在事件循环上。
            scanned = await asyncio.to_thread(_scan_cache_entries, cache_root)
            completed = sorted(
                (
                    item
                    for item in scanned
                    if COMPLETED_STREAM_NAME_PATTERN.match(item["name"])
                ),
                key=lambda item: item["mtime_ms"],
                reverse=True,
            )
            stale_temps = [
                item
                for item in scanned
                if ABANDONED_STREAM_TEMP_PATTERN.match(item["name"])
                and now_ms - item["mtime_ms"] >= ASSET_CENTER_VIDEO_TEMP_MAX_AGE_MS
            ]
            protected = {os.path.abspath(str(current_path))}
            protected.update(
                os.path.abspath(stream_path) for stream_path in self._inflight
            )
            obsolete = completed[ASSET_CENTER_VIDEO_CACHE_MAX_ENTRIES:] + stale_temps
            pending_unlinks = [
                item["file_path"]
                for item in obsolete
                if os.path.abspath(str(item["file_path"])) not in protected
            ]
            # Why: 批量 unlink 一次挪线程；循环里逐个 to_thread 会变成 N 次线程跳转。
            await asyncio.to_thread(_unlink_many_quietly, pending_unlinks)
        except Exception as error:  # noqa: BLE001 —— 裸 catch：GC 失败不该盖住主流程
            logger.debug(
                "[asset-center-video-cache] prune failed code=%s error=%s",
                getattr(error, "errno", None) or "UNKNOWN",
                error,
            )

    async def _run_video_stream_job(
        self, max_height: int, task: Callable[[], Awaitable[Path]]
    ) -> Path:
        """缩略图任务同一道门（媒体类型 `video-stream`）。

 ⚠️ **共用缩略图那道门**：同一个服务实例同时服务三条路线，
 视频流排的是同一个 `thumbnailJobs`。另起一道门 = 并发上限悄悄翻倍。
 队满/等超时 → `ThumbnailBusyError`。
 """
        return await get_thumbnail_service(self.base_dir).run_thumbnail_job(
            {"mediaType": "video-stream", "maxHeight": max_height}, task
        )

    def _forget_inflight(self, stream_path: Path, task: asyncio.Task[Path]) -> None:
        """任务结束时从去重表里删掉这一格（finally 语义）。

 顺手把异常"读"一次（理由与 `thumbnail_service._forget_inflight` 同）：
 发起它的那个请求若中途断开，异常就没人接，Python 会在 GC 时打一条噪音日志。
 """
        self._inflight.pop(str(stream_path), None)
        if not task.cancelled():
            task.exception()

    # ── 生成 ────────────────────────────────────────────────────────

    async def generate_video_stream(
        self,
        src_path: str,
        out_path: Path,
        max_height: int,
        probe: MediaProbe | None,
        strategy: VideoPlaybackStrategy,
    ) -> Path:
        """`generateVideoStream(src, out, maxHeight, probe, strategy)`。

 ffmpeg 参数逐条对齐（顺序也对齐）：
 `-y -hide_banner -loglevel error -i <src> -map 0:v:0 -map 0:a:0?`，
 接着是视频那组与音频那组，再是
 `-movflags +faststart -avoid_negative_ts make_zero <临时文件>`
 - **视频那组**：`remux` 是 `-c:v copy`；其余是 `-vf <缩放> -c:v libx264 -preset
 veryfast -crf 22 -pix_fmt yuv420p`。缩放只在**源高 > 上限**时带高度，
 否则只做偶数对齐；
 - **音频那组**三选一：探测说**没有音轨** → `-an`；
 `remux` 且音轨可 copy → `-c:a copy`；其余 → `-c:a aac -b:a 160k -ac 2`。
 ⚠️ 第一句只看探测结果里的"没有音轨"（**不信 remux 那个 copyAudio**）：
 探测不到音轨时宁可不出声，也不留一条空音轨；
 - **落盘两段**：先写 `<out>.<uuid>.tmp.mp4` 再改名为 `<out>`
 ——半个文件被浏览器读走，就是一次"播到一半卡死"，比慢几秒坏得多。

 ⚠️ **`fs.rename` → `os.rename`，不用 `os.replace`**：`fs.rename` 在
 Windows 上**目标存在就失败**（POSIX 上会覆盖），这里正是吃这个差异：
 改名失败 → 看一眼"赢家是不是已经在那儿了" → 是就把自己的临时文件删掉、
 返回赢家。换成 `os.replace` 会让那段容错变成死代码
 ——死代码既测不到，也就没人知道它是不是对的。
 """
        # Why 挪线程：与 `get_video_playback_for_absolute_path` 同一格——PATH 探测
        # 是阻塞盘调用，跨文件的 `ffmpeg_executable` 不在机器闸的视野里。
        await asyncio.to_thread(_require_ffmpeg)

        temp_path = out_path.with_name(f"{out_path.name}.{uuid.uuid4()}.tmp.mp4")
        args = self._ffmpeg_args(src_path, temp_path, max_height, probe, strategy)

        started_at = time.perf_counter()
        error: BaseException | None = None
        try:
            await run_ffmpeg(args, timeout_ms=ffmpeg_timeout_ms())
            try:
                # Why 挪线程：rename 是盘上动作；紧随其后的「赢家已存在」判定已是线程。
                await asyncio.to_thread(os.rename, temp_path, out_path)
            except OSError:
                if not await asyncio.to_thread(out_path.exists):
                    raise
                # 有人抢先写成了：用他的，把自己的临时文件收掉。
                await asyncio.to_thread(_unlink_quietly, temp_path)  # Why: unlink 阻塞，挪线程
                logger.debug("kept the stream another request published: %s", out_path)
            return out_path
        except (FfmpegNotConfiguredError, FfmpegNotFoundError) as unavailable:
            # 工具不在：**不套那层"生成失败"的外壳**。"没配"要单独报出来——
            # 套上外壳的话人会看到 404「生成失败」，
            # 而真正该看的那句（设哪个变量）被裹在里层——正是规矩 #7 禁的
            # 看不见的失败。同族取舍与媒体-1 `generate_media_thumbnail` 一致。
            error = unavailable
            await asyncio.to_thread(_unlink_quietly, temp_path)  # Why: unlink 阻塞，挪线程
            raise
        except Exception as raised:  # noqa: BLE001 —— 裸 catch（统一转生成失败）
            error = raised
            await asyncio.to_thread(_unlink_quietly, temp_path)  # Why: unlink 阻塞，挪线程
            raise VideoStreamGenerationFailedError(str(raised)) from raised
        except BaseException as cancelled:
            # 取消（请求中断 / 进程收尾）：临时文件一样要收掉——这一格的 catch
            # 对取消也同样走。**不包装**：吞掉
            # 取消会把"这个请求已经没人要了"变成一次正常的 404。
            error = cancelled
            await asyncio.to_thread(_unlink_quietly, temp_path)  # Why: unlink 阻塞，挪线程
            raise
        finally:
            # 与缩略图那条路**共用**这一格（阈值判据只有一份）：形态
            # `[perf] stardust:thumbnail:generate …ms mediaType=video-stream result=…`。
            get_thumbnail_service(self.base_dir)._log_thumbnail_perf(
                "generate",
                started_at,
                {
                    "mediaType": "video-stream",
                    "maxHeight": max_height,
                    "result": "failed" if error is not None else "generated",
                    "error": error,
                },
                THUMBNAIL_GENERATE_SLOW_MS,
            )

    def _ffmpeg_args(
        self,
        src_path: str,
        temp_path: Path,
        max_height: int,
        probe: MediaProbe | None,
        strategy: VideoPlaybackStrategy,
    ) -> list[str]:
        """`generateVideoStream` 里那四段 argv 的拼装。"""
        common = ["-y", "-hide_banner", "-loglevel", "error", "-i", src_path,
                  "-map", "0:v:0", "-map", "0:a:0?"]
        if probe is not None and probe.has_audio is False:
            audio_args = list(_NO_AUDIO_ARGS)
        elif strategy.mode == MODE_REMUX and strategy.copy_audio:
            audio_args = list(_COPY_AUDIO_ARGS)
        else:
            audio_args = list(_WEB_SAFE_AUDIO_ARGS)

        if strategy.mode == MODE_REMUX:
            video_args = list(_COPY_VIDEO_ARGS)
        else:
            video_args = ["-vf", _scale_filter(probe, max_height), *_H264_ARGS]

        return [*common, *video_args, *audio_args, *_TAIL_ARGS, str(temp_path)]

    # ── 路径安全 ────────────────────────────────────────────────────

    def _safe_resolve(self, rel_path: str) -> str:
        """工作区相对路径 → 绝对路径；越界改抛 400 那句话。

 Why 借 `media_files.safe_resolve` 而不是另写一份：判据（词法 + 本仓库加的
 `realpath` 层）只能有一份，三条读路径对同一个输入**必须**同判。
 `thumbnail_service._safe_resolve` 是同一手法、同一句 message。
 """
        from server.routers.media_files import safe_resolve

        try:
            return str(safe_resolve(self.base_dir, rel_path))
        except Exception as error:  # noqa: BLE001 —— 裸 catch（统一转路径越界）
            logger.warning("video stream path rejected: %r", rel_path)
            raise VideoStreamPathTraversalError() from error

def _require_ffmpeg() -> None:
    """ffmpeg 未配置时抛「ffmpeg 服务不可用」的对应物。

 ⚠️ 按兜底路径那句**到不了**：`FFMPEG_PATH` 有兜底（环境变量缺省回退 `"ffmpeg.exe"`），
 所以那个句柄永远是真值，这一格会变成"配了没配都照跑"。
 本仓库取"**显式解析**"（媒体-1 实现说明已记录；后扩成四档）：
 env → 包内 `vendor/ffmpeg` → 系统 PATH，三档都没有才抛
 `FfmpegNotConfiguredError`，句子里点名三条修法——**不静默**。

 Why 放在这两处（而不是干脆删掉）：位置就在这两个点——过了扩展名那关、
 进探测之前，所以"没配 ffmpeg"**先于**任何子进程报出来；探测失败本就会被
 `catch` 吞成 `null`（那样一个 4K 的 mov 会一路走到转码才失败，人看到的是
 "转换失败"而不是"你没配 ffmpeg"）。
 """
    ffmpeg_executable()

def _scale_filter(probe: MediaProbe | None, max_height: int) -> str:
    """缩放滤镜那一格：源高 > 上限 → 收到上限（偶数对齐），否则只对齐偶数。

 源高度这一格是**两个**判断：前一个是真值判断（`0` / 缺字段都不算），
 后一个才是比大小——合成一个 `height > max_height` 会把高度为 0 那格
 从"只对齐"变成"按上限缩"。
 """
    source_height = probe.video.height if probe is not None and probe.video is not None else None
    if source_height and source_height > max_height:
        even_height = max(
            MIN_SCALE_HEIGHT, math.floor(max_height / EVEN_ALIGNMENT) * EVEN_ALIGNMENT
        )
        return SCALE_TO_MAX_HEIGHT_TEMPLATE.format(even_height=even_height)
    return SCALE_EVEN_ONLY

def _scan_cache_entries(cache_root: Path) -> list[dict[str, Any]]:
    """扫缓存目录（`scandir` ＋ `lstat` ＋ `is_file` 都在线程里一次跑完）。

 Why 整段一个同步助手：只挪 `scandir` 会把 `lstat`／`is_file` 两个同步盘调用
 留在事件循环上——线程跳转省了，卡顿没省。
 """
    with os.scandir(cache_root) as iterator:
        return [
            {
                "name": entry.name,
                "file_path": Path(entry.path),
                "mtime_ms": os.lstat(entry.path).st_mtime * 1000,
            }
            for entry in iterator
            if entry.is_file(follow_symlinks=False)
        ]

def _unlink_quietly(path: Path) -> None:
    """删临时文件失败被吞掉。

 删临时文件失败**不该**盖掉真正的失败原因——两处都是裸吞，
 但这里留一条 debug（工程规范第 7 条：不静默）。
 """
    try:
        path.unlink()
    except OSError as error:
        logger.debug("could not remove the temp stream %s: %s", path, error)

def _unlink_many_quietly(paths: list[Path]) -> None:
    """批量版 `_unlink_quietly`：一次线程跳转删完整批（不在循环里逐个 to_thread）。"""
    for path in paths:
        _unlink_quietly(path)

# ── 一个工作区一个实例 ──────────────────────────────────────────────

_SERVICES: dict[str, VideoStream] = {}

def get_video_stream_service(base_dir: Path) -> VideoStream:
    """按工作区根取（必要时建）那**唯一**一个服务实例。

 Why 与 `get_thumbnail_service` 同一条理由：去重表必须跨请求存在，否则
 "同一段视频三个客户端各转一次"就不是偶发而是必然。键同样用 `realpath`
 ——同一个工作区经不同写法（`..`、大小写、worktree 别名）进来必须落到同一个实例。
 """
    key = os.path.realpath(str(base_dir))
    service = _SERVICES.get(key)
    if service is None:
        service = VideoStream(Path(key))
        _SERVICES[key] = service
    return service

__all__: list[str] = [
    "ASSET_CENTER_VIDEO_CACHE_MAX_ENTRIES",
    "ASSET_CENTER_VIDEO_TEMP_MAX_AGE_MS",
    "BROWSER_SAFE_PIXEL_FORMATS",
    "DEFAULT_MAX_HEIGHT",
    "ENV_FFMPEG_TIMEOUT_MS",
    "FFMPEG_TIMEOUT_FALLBACK_MS",
    "FFMPEG_UNAVAILABLE_MESSAGE",
    "FILE_NOT_FOUND_MESSAGE",
    "GENERATION_FAILED_TEMPLATE",
    "MAX_MAX_HEIGHT",
    "MIN_MAX_HEIGHT",
    "MODE_DIRECT",
    "MODE_REMUX",
    "MODE_TRANSCODE",
    "MP4_SAFE_AUDIO_CODECS",
    "MediaProbe",
    "AudioStreamInfo",
    "FormatInfo",
    "UNSUPPORTED_TYPE_TEMPLATE",
    "VIDEO_PLAYBACK_PROFILE_VERSION",
    "VIDEO_STREAM_CACHE_DIR_NAME",
    "VIDEO_STREAM_CONTENT_TYPE",
    "VideoPlaybackStrategy",
    "VideoStreamError",
    "VideoStreamGenerationFailedError",
    "VideoStreamPathTraversalError",
    "VideoStream",
    "VideoStreamSourceNotFoundError",
    "VideoStreamUnsupportedTypeError",
    "VideoStreamInfo",
    "build_probe",
    "ffmpeg_timeout_ms",
    "get_video_stream_service",
    "parse_max_height",
    "probe_media_file",
    "run_ffprobe_json",
    "select_video_playback_strategy",
]
