r"""音频波形（peaks）服务：把音频文件解码成等距分桶的峰值数组，并落盘缓存。

对外载荷是 `{"peaks": [[...]], "duration": <秒>}`：`peaks` 外面多包一层数组，
这是给波形组件的 `peaks: [Float32Array]` 入参用的；少一层括号，前端拿到的就整体错位。

## 与另外三条媒体接口的关系

| | 缩略图 | 视频流 | 播放 | 波形（本模块） |
|---|---|---|---|---|
| 输入 | 图/视频/音频 | 视频 | 视频 | **只有音频** |
| 类型判据 | 扩展名属 video/audio | 扩展名是 video | 同视频流 | **扩展名不是 audio 就拒** |
| 输出 | 图片字节（缓存文件） | 视频字节（缓存文件 / 源文件） | 同视频流 | **JSON**（`{peaks, duration}`） |
| 走作业门 | 走 | 走 | 走 | **走** |
| 参数 | `w` / `force` | `maxHeight` | `source` / `maxHeight` | **`path` / `buckets`** |

共用的只是作业门（同一个并发信号量），不是判据：扩展名判据、缓存目录、产物形状
三样都各自独立；把它当成缩略图的兄弟去套判据会套错——`buckets` 与 `w` 的解析
规则也只有一点相似。

## 缓存

路径 `<baseDir>/.stardust/.peaks/<md5前12>.json`；键是
`` `<工作区相对路径>:b<buckets>:<mtimeMs>` ``，与缩略图那条路的键结构相近但字符串
不同（多了 `b` 前缀那一格，少了宽度/策略那两格）。命中条件不是"文件在不在"，而是
**文件读得回来、且形状对**：外层 `peaks` 是数组、`duration` 是有限数字。

## 落盘：先写临时名再 `rename`

临时名是 `<目标名>.tmp-<pid>-<毫秒>`——**两个并发请求不会读到半个文件**。
写完用 `os.replace` 落到目标名。

## 三处数值与文本取舍

| 格子 | 做法 | 为什么 |
|---|---|---|
| 采样率进 argv | 常量写成 **int**，`str()` 拼进 `-ar` | 写成 float 时 `str(8000.0)` 是 `"8000.0"`：ffmpeg 能收，但 argv 形状不稳定 |
| 分桶取峰的打平 | `max(chunk, key=abs)` | 取第一个最大值——打平时"先来的赢" |
| 峰值文本形状 | `canvas.plugin_data.storage_json_text` | 整值浮点写成整数（静音桶就是 `0`）；`1/32768` 的指数形式与 ECMA-262 文本不同（**数值恒等，文本异形**，见下） |

## 两处已知的不做项

1. **小数文本形状**（`1e-7`…`1e-4` 一带）：`storage_json_text` 的模块头记着同一件事
   （`1e-7` vs `1e-07`）。数值是同一个 double，解析回来完全相等；要修得实现
   一整套 ECMA-262 `Number::toString` 规则，本模块不做。
2. **PCM 解码跑在自带的 runner 上**：`ffmpeg_tools.run_tool` 把 stdout 当 **utf-8
   文本**解出来，二进制 s16le 过它一次就被替换字符啃烂。`ffmpeg_tools` 不在本模块
   的改动范围，所以 runner 落在这里；后续做法是给 `ffmpeg_tools` 增加一条
   `run_tool_bytes`。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import time
from array import array
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final, TypedDict, cast

from canvas.ffmpeg_tools import (
    TOOL_FFMPEG,
    FfmpegError,
    FfmpegFailedError,
    FfmpegNotFoundError,
    ffmpeg_executable,
)
from canvas.thumbnail_service import (
    THUMBNAIL_DIR_NAME,
    THUMBNAIL_GENERATE_SLOW_MS,
    ThumbnailBusyError,
    ThumbnailPathTraversalError,
    Thumbnail,
    ThumbnailSourceNotFoundError,
    get_thumbnail_service,
    number_to_text,
)

logger = logging.getLogger(__name__)


async def _stat_mtime_ms(path: str) -> float:
    """Why 挪线程：stat 是盘上调用，缓存键不该靠它卡住全站唯一的事件循环。"""
    return (await asyncio.to_thread(os.stat, path)).st_mtime * 1000


# ── 常量 ──────────────────────────────────────────────────────────

# `MIN_PEAKS_BUCKETS` / `MAX_PEAKS_BUCKETS`：允许的分桶数下限与上限。
MIN_PEAKS_BUCKETS: Final = 50
MAX_PEAKS_BUCKETS: Final = 4096

# 查询串缺省分桶数：`buckets` 缺席或为空串时用 200。
DEFAULT_PEAKS_BUCKETS: Final = 200

# 解码采样率：8000 Hz。⚠️ **写成 int**：它要拼进 ffmpeg 的 `-ar`，而
# `str(8000.0)` 是 `"8000.0"`——虽然 ffmpeg 能收，argv 形状却不受控。
PEAKS_SAMPLE_RATE: Final = 8000

# 波形缓存的子目录名，落在工作区缓存根（`.stardust`）之下。
PEAKS_DIR_NAME: Final = ".peaks"

# 作业门日志里标识波形任务的 mediaType；
# 日志按这个字段分流。
PEAKS_MEDIA_TYPE: Final = "audio-peaks"

# PCM 解码骨架的三个上限：总时长、stdout 上限、stderr 保留上限。
FFMPEG_PCM_TIMEOUT_MS: Final = 30_000
FFMPEG_PCM_MAX_BYTES: Final = 64 * 1024 * 1024
FFMPEG_PCM_STDERR_MAX_BYTES: Final = 2_000

# 一个 s16le 样本占 2 字节；字节数除以它得到样本数。
PCM_BYTES_PER_SAMPLE: Final = 2
# s16le 满量程 32768：峰值除以它归一化到 [-1, 1]。
INT16_FULL_SCALE: Final = 32768

# 一次读多少字节（我们自己的选择：只影响"多久发现超限"，不影响产出）。
_PCM_READ_CHUNK_BYTES: Final = 256 * 1024


# ── 拒绝错误（HTTP 状态码由路由层补）────────────────────────────────


class AudioPeaksError(Exception):
    """波形这一路的拒绝基类；每种拒绝各有一个子类。"""


class AudioPeaksInvalidBucketsError(AudioPeaksError):
    """`buckets must be between 50 and 4096`（`BadRequestError` 同义，路由层映射为 400）。

    ⚠️ **从 HTTP 路由到不了这一格**：控制器已经把它夹进 `[50, 4096]` 且把 NaN
    替成 200，所以服务层这道防御只对**直接调服务**的调用方成立（路由入口触发不到）。
    """

    def __init__(self) -> None:
        super().__init__(
            f"buckets must be between {MIN_PEAKS_BUCKETS} and {MAX_PEAKS_BUCKETS}"
        )


class AudioPeaksUnsupportedTypeError(AudioPeaksError):
    """`Unsupported file type for audio peaks: <ext>`（`BadRequestError` 同义，路由层映射为 400）。

    ⚠️ `<ext>` 是**小写**、**带点**，没有扩展名时是空串（消息末尾会拖一个空格）——
    与缩略图那一路的同类拒绝保持同一形状。
    """

    def __init__(self, extension: str) -> None:
        self.extension = extension
        super().__init__(f"Unsupported file type for audio peaks: {extension}")


class FfmpegPcmOutputTooLargeError(FfmpegError):
    """`ffmpeg PCM 输出超出 64 MiB`（路由层映射为 500）。

    ⚠️ 句里那个数字是**算出来的**：`Math.round(FFMPEG_PCM_MAX_BYTES / 1024 / 1024)`
    ——上限常量和句子绑在一起，改常量句子跟着变。
    """

    def __init__(self, limit_bytes: int) -> None:
        self.limit_bytes = limit_bytes
        super().__init__(
            f"ffmpeg PCM 输出超出 {math.floor(limit_bytes / 1024 / 1024 + 0.5)} MiB"
        )


class FfmpegPcmTimeoutError(FfmpegError):
    """`ffmpeg PCM 解码在 30000ms 后超时`（路由层映射为 500）。

    ⚠️ 与 `ffmpeg_tools.FfmpegTimeoutError` 的句子**不同**（那句是
    `ffmpeg timed out after …ms and was killed.`）——PCM 这一路单独一条消息，
    不套用同族那一个。
    """

    def __init__(self, timeout_ms: int) -> None:
        self.timeout_ms = timeout_ms
        super().__init__(f"ffmpeg PCM 解码在 {timeout_ms}ms 后超时")


# ── 载荷形状 ────────────────────────────────────────────────────────


class PeaksPayload(TypedDict):
    """`{ peaks: [ number[] ], duration: number }`。

    ⚠️ **`peaks` 是"装着一条数组的数组"**，不是一条数组：外面那层是给
    wavesurfer.js 的 `peaks: [Float32Array]` 形状用的。少写一层括号，
    前端拿到的东西就整个不对。
    """

    peaks: list[list[float]]
    duration: float


# ── 控制器那一格：`buckets` 查询串 → 夹进 [50, 4096] ─────────────────


def parse_peaks_buckets(raw_value: object) -> int:
    """把查询串里的 `buckets` 解析成整数，再夹进 `[50, 4096]`。

    四格各对应一种真实输入：
    - **假值 → 200**：`?buckets`（`None`）与 `?buckets=`（空串）都落这一支，
      **不进**整数解析，也**不进**下限；
    - **解析不出 → 200**：`?buckets=abc`；
    - **整数前缀截断**：`?buckets=3.7` → 3 → 下限抬成 50；
      `?buckets=0x20` → **0**（radix 10，`x` 不是十进制数字就停）；
    - **夹紧**：`?buckets=10` → 50、`?buckets=9999` → 4096。

    ⚠️ **超长数字串要单独兜**：十进制数字会被收进 float64，310 位以上溢出成
    `±Infinity`——`Math.max/min` 于是给出 4096 / 50。本仓库的 `js_parse_int`
    在那一格走 `int(float(…))` 会抛 `OverflowError`；这一支把它按**符号**收口
    （结果只与符号有关，与具体的数无关）。
    """
    from canvas.files_read_service import _JS_WHITESPACE, js_parse_int

    if not raw_value:
        # JS 假值：`undefined` / `""`（`0` 与 `NaN` 到不了——查询串给的是字符串）
        return DEFAULT_PEAKS_BUCKETS
    try:
        parsed = js_parse_int(raw_value)
    except OverflowError:
        text = (
            ",".join(str(item) for item in raw_value)
            if isinstance(raw_value, list)
            else str(raw_value)
        )
        for character in text:
            if character in _JS_WHITESPACE:
                continue
            return (
                MIN_PEAKS_BUCKETS if character == "-" else MAX_PEAKS_BUCKETS
            )
        return DEFAULT_PEAKS_BUCKETS
    if parsed is None:
        parsed = DEFAULT_PEAKS_BUCKETS
    return min(max(parsed, MIN_PEAKS_BUCKETS), MAX_PEAKS_BUCKETS)


# ── 分桶取峰 ──────────────────────────────────────────────────────


def bucket_pcm_int16(
    samples: bytes, total_samples: int, buckets: int
) -> list[float]:
    """s16le 字节 → 每桶一个峰值（归一化到 [-1, 1]）。

    规则逐条：

    - `totalSamples <= 0` → `[]`（空文件不是"50 个 0"）；
    - `effectiveBuckets = Math.min(buckets, totalSamples)`——样本比桶少时，
      **桶数降到样本数**（不会出现空桶）；
    - 桶边界 `floor(b * spb)` 到 `floor((b+1) * spb)`，**最后一桶一律收到
      `totalSamples`**（`samplesPerBucket` 不是整数时，少了这一句会漏掉尾巴）；
    - 桶内取"绝对值最大"的那个样本，打平时**先来的赢**（严格大于才替换；
      `max(chunk, key=abs)` 就是"取第一个最大值"）；
    - 归一化 `peak / 32768`——注意 `-32768 / 32768` 正好是 `-1`，
      而 `32767 / 32768` 是 `0.999969482421875`（不是 1）。
    """
    if total_samples <= 0:
        return []
    effective_buckets = min(buckets, total_samples)
    samples_per_bucket = total_samples / effective_buckets
    readable = samples[: total_samples * PCM_BYTES_PER_SAMPLE]
    if len(readable) != total_samples * PCM_BYTES_PER_SAMPLE:
        # 到不了：调用方按 `len(samples) // 2` 算的 totalSamples。到了就是内部不一致，
        # **响亮地抛**（静默按短的算会给出"看着像对"的波形）。
        raise ValueError(
            f"need {total_samples * PCM_BYTES_PER_SAMPLE} bytes for {total_samples} "
            f"samples, got {len(samples)}"
        )
    values = array("h")
    values.frombytes(readable)
    if os.sys.byteorder != "little":  # s16le 是**小端**，与宿主字节序无关
        values.byteswap()
    peaks: list[float] = []
    for bucket_index in range(effective_buckets):
        start = math.floor(bucket_index * samples_per_bucket)
        end = (
            total_samples
            if bucket_index == effective_buckets - 1
            else math.floor((bucket_index + 1) * samples_per_bucket)
        )
        chunk = values[start:end]
        peak = max(chunk, key=abs) if chunk else 0
        peaks.append(peak / INT16_FULL_SCALE)
    return peaks


# ── 载荷 → JSON 文本（落盘与出网**同一串**）──────────────────────────


def peaks_json(payload: Mapping[str, Any]) -> str:
    """载荷 → JSON 文本（落盘与出网**同一串**）。

    Why 借 `plugin_data.storage_json_text` 而不是 `json.dumps`：前者把
    **整值浮点写成整数**（`0.0` → `0`）。波形里这个不是边角料——
    **静音桶就是 0**，而 `json.dumps` 写的是 `0.0`；`duration` 是整秒时同理。
    两份文本都合法、解析回来也相等，但缓存文件会留在盘上供其他消费方读：
    能保持的形状就别让它漂。

    ⚠️ 指数形状那一格**没有**对齐（`1e-7` vs `e-07`），见模块头。
    """
    from canvas.plugin_data import storage_json_text

    return storage_json_text(payload)


# ── ffmpeg 参数 ────────────────────────────────────────────────────


def build_peaks_argv(file_path: str) -> list[str]:
    """构造 ffmpeg 解码参数：单声道、8 kHz、s16le 输出到 stdout。

    `-` 是"写到 stdout"；顺序不能换：`-i` 之后才收输出选项。
    """
    return [
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        file_path,
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(PEAKS_SAMPLE_RATE),
        "-map",
        "0:a",
        "-c:a",
        "pcm_s16le",
        "-f",
        "s16le",
        "-",
    ]


# ── 二进制 PCM 解码骨架 ────────────────────────────────────────────


async def _drain(
    stream: asyncio.StreamReader | None,
    limit: int,
    *,
    on_overflow: Any = None,
) -> tuple[bytes, bool]:
    """读干一条管道，**最多留下 `limit` 字节**；越限时回调一次（调用方据此 kill）。

    两个 Why：

    - **读到 EOF 而不是"满了就停"**：不排空管道，子进程会卡在写上（正是
      `ffmpeg_tools.run_tool` 用 `communicate()` 要躲开的那一类死锁）。
      超限之后我们**继续读、只是不再留**——内存照样有界。
    - **回调而不是在这里 kill**："已经退出就别再 kill"的判断
      （`exitCode !== null`）归调用方（`_kill_if_running`），这里只报"满了"。
    """
    if stream is None:
        return b"", False
    kept: list[bytes] = []
    kept_bytes = 0
    overflowed = False
    while True:
        chunk = await stream.read(_PCM_READ_CHUNK_BYTES)
        if not chunk:
            return b"".join(kept), overflowed
        room = limit - kept_bytes
        if len(chunk) > room:
            if room > 0:
                kept.append(chunk[:room])
                kept_bytes += room
            if not overflowed:
                overflowed = True
                if on_overflow is not None:
                    on_overflow()
        else:
            kept.append(chunk)
            kept_bytes += len(chunk)


def _kill_if_running(process: asyncio.subprocess.Process) -> None:
    """已经退出就**别再 kill**；进程刚好消失时吞掉 `ProcessLookupError`。"""
    if process.returncode is not None:
        return
    try:
        process.kill()
    except (ProcessLookupError, OSError):  # 进程可能在这一刻刚好退出
        logger.debug("ffmpeg PCM child was already gone when we tried to kill it")


async def run_ffmpeg_pcm(
    executable: str,
    args: Sequence[str],
    *,
    timeout_ms: int = FFMPEG_PCM_TIMEOUT_MS,
) -> bytes:
    """跑 ffmpeg 拿**二进制** stdout。

    Why 不能用 `ffmpeg_tools.run_tool`：它把 stdout 当 utf-8 文本解出来
    （内部的 `decode("utf-8", errors="replace")`）——
    s16le 里几乎每个字节序列都会撞上替换字符，**解出来的不是 PCM**。
    这个 runner 是那一条的二进制形态（另有 stdout 上限与"越限即杀"）。

    失败五种：

    | 情形 | 异常 | 句子 |
    |---|---|---|
    | 可执行文件不在 | `FfmpegNotFoundError` | `ffmpeg not found at "<path>". Install ffmpeg or set FFMPEG_PATH env variable.` |
    | 退出码非 0 | `FfmpegFailedError` | `ffmpeg exited with code <code>: <stderr>` |
    | 超 64 MiB | `FfmpegPcmOutputTooLargeError` | `ffmpeg PCM 输出超出 64 MiB` |
    | 超时 | `FfmpegPcmTimeoutError` | `ffmpeg PCM 解码在 30000ms 后超时` |
    | 事件循环不支持子进程 | `FfmpegError` | 本模块新增的消息（Windows 的 SelectorEventLoop） |
    """
    if timeout_ms <= 0:
        raise ValueError(f"timeout_ms must be positive, got {timeout_ms}")
    argv = [str(argument) for argument in args]
    try:
        process = await asyncio.create_subprocess_exec(
            executable,
            *argv,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError as error:
        raise FfmpegNotFoundError(TOOL_FFMPEG, executable) from error
    except NotImplementedError as error:
        # ⚠️ 与 `ffmpeg_tools._EVENT_LOOP_TEMPLATE` 的文案同义（那句是它的私有常量，
        # 本模块不改 `ffmpeg_tools`）。后续做法是把这条消息收拢到 `ffmpeg_tools`。
        raise FfmpegError(
            f"ffmpeg PCM 无法启动：当前运行的 asyncio 事件循环不支持子进程"
            f"（{error}）。在 Windows 上请使用默认的 "
            f"ProactorEventLoop。"
        ) from error
    except OSError as error:
        raise FfmpegNotFoundError(TOOL_FFMPEG, executable) from error

    try:
        drained = await asyncio.wait_for(
            asyncio.gather(
                _drain(
                    process.stdout,
                    FFMPEG_PCM_MAX_BYTES,
                    on_overflow=lambda: _kill_if_running(process),
                ),
                _drain(process.stderr, FFMPEG_PCM_STDERR_MAX_BYTES),
            ),
            timeout=timeout_ms / 1000,
        )
    except asyncio.TimeoutError as error:
        _kill_if_running(process)
        # Why 必须 wait：kill() 只是发信号，不等它退出会留下未回收的子进程
        # （与 `ffmpeg_tools.run_tool` 同一条理由）。
        await process.wait()
        raise FfmpegPcmTimeoutError(timeout_ms) from error
    except asyncio.CancelledError:
        _kill_if_running(process)
        await process.wait()
        raise

    (stdout, stdout_overflowed), (stderr, _) = drained
    await process.wait()
    if stdout_overflowed:
        raise FfmpegPcmOutputTooLargeError(FFMPEG_PCM_MAX_BYTES)
    if process.returncode != 0:
        raise FfmpegFailedError(
            TOOL_FFMPEG,
            process.returncode if process.returncode is not None else 0,
            stderr.decode("utf-8", errors="replace"),
        )
    return stdout


# ── 服务 ────────────────────────────────────────────────────────────


def _read_cached_payload(peaks_path: Path) -> PeaksPayload | None:
    """读缓存文件并做形状校验：读不到、解析失败或形状不对都返回 `None`。

    ⚠️ 形状校验**只判外层** `peaks` 是数组（`Array.isArray(parsed.peaks)`），
    里层那一圈是不是数字数组**不判**。文件坏了就当没有，重算。

    ⚠️ `duration` 判成数字时要**排掉 bool**
    （`isinstance(True, int)` 为真，而布尔不是有效的时长）。
    """
    try:
        parsed = json.loads(peaks_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(parsed, dict):
        return None
    if not isinstance(parsed.get("peaks"), list):
        return None
    duration = parsed.get("duration")
    if isinstance(duration, bool) or not isinstance(duration, (int, float)):
        return None
    if not math.isfinite(duration):
        return None
    return cast("PeaksPayload", parsed)


class AudioPeaks:
    """一个工作区一个实例（去重表是**进程级**状态）。

    ⚠️ **组合而不是继承**：波形与缩略图共用同一个作业门与同一个工作区根目录，
    这两样都由 `Thumbnail` 提供（已实现，不改）。所以这里把那个实例
    **注进来**，而不是复制一份门与根目录的字段。
    """

    def __init__(self, thumbnails: Thumbnail) -> None:
        self._thumbnails = thumbnails
        self._inflight: dict[str, asyncio.Task[PeaksPayload]] = {}

    # ── 主入口 ──────────────────────────────────────────────────────

    async def get_audio_peaks(self, rel_path: str, buckets: int) -> PeaksPayload:
        """取波形载荷 `{peaks, duration}`：先查缓存，再做进程内去重，最后过作业门生成。"""
        # 分桶数必须是限定范围内的整数。控制器出来的**永远是整数**
        # （解析 → 下限 → 上限），非整数从 HTTP 入口到不了；这里一并拒掉。
        if (
            isinstance(buckets, bool)
            or not isinstance(buckets, int)
            or not MIN_PEAKS_BUCKETS <= buckets <= MAX_PEAKS_BUCKETS
        ):
            raise AudioPeaksInvalidBucketsError()

        # Why 挪线程：`_safe_resolve` 走 `realpath`（两次 lstat），是盘上调用；
        # 它由跨文件的 `thumbnail_service` 提供，机器闸不解接收者类型、不追这一格。
        file_path = await asyncio.to_thread(
            self._thumbnails._safe_resolve,  # noqa: SLF001 —— 判据只有一份
            rel_path,
        )

        # stat 失败只有"文件不存在"归 404，其它照抛
        # （与缩略图那条路同一条取舍）。
        mtime_ms = 0.0
        try:
            mtime_ms = await _stat_mtime_ms(file_path)
        except FileNotFoundError as error:
            raise ThumbnailSourceNotFoundError() from error

        extension = path_extname(file_path).lower()
        if EXT_TYPE_MAP.get(extension) != "audio":
            raise AudioPeaksUnsupportedTypeError(extension)

        peaks_dir = (
            self._thumbnails.base_dir / THUMBNAIL_DIR_NAME / PEAKS_DIR_NAME
        )
        await asyncio.to_thread(peaks_dir.mkdir, parents=True, exist_ok=True)
        peaks_path = self._cache_path(file_path, buckets, mtime_ms, peaks_dir)

        cached = await asyncio.to_thread(_read_cached_payload, peaks_path)
        if cached is not None:
            return cached

        inflight = self._inflight.get(str(peaks_path))
        if inflight is not None:
            return await asyncio.shield(inflight)

        task = asyncio.get_running_loop().create_task(
            self._run_peaks_job(peaks_path, buckets, file_path)
        )
        self._inflight[str(peaks_path)] = task
        task.add_done_callback(lambda _: self._forget_inflight(peaks_path, task))
        return await asyncio.shield(task)

    # ── 内部 ────────────────────────────────────────────────────────

    async def _run_peaks_job(
        self, peaks_path: Path, buckets: int, file_path: str
    ) -> PeaksPayload:
        """过作业门 + 生成波形载荷。

        ⚠️ `run_thumbnail_job` 的注解写的是 `-> Path`（它另外三个调用方都回路径），
        而这一格回的是一份 peaks 载荷。所以这里显式收窄并说明——后续做法是给
        它加 `TypeVar`。
        """
        result = await self._thumbnails.run_thumbnail_job(
            {"mediaType": PEAKS_MEDIA_TYPE, "buckets": buckets},
            lambda: self._generate_audio_peaks(file_path, buckets, peaks_path),
        )
        return cast("PeaksPayload", result)

    async def _generate_audio_peaks(
        self, file_path: str, buckets: int, peaks_path: Path
    ) -> PeaksPayload:
        """解码音频、分桶取峰、原子落盘，返回 `{peaks, duration}`。"""
        started_at = time.perf_counter()
        result = "generated"
        error: BaseException | None = None
        temp_path: Path | None = None
        try:
            # 「ffmpeg 没配」是一个显式失败分支：句子由 `ffmpeg_tools` 给，
            # 点名要设哪个环境变量。
            # Why 挪线程：`ffmpeg_executable()` 要探包内目录与系统 PATH（一串
            # `is_file` / `which`），是阻塞盘调用；跨文件调用，机器闸追不到这一格。
            executable = await asyncio.to_thread(ffmpeg_executable)
            samples = await run_ffmpeg_pcm(
                executable, build_peaks_argv(file_path)
            )
            total_samples = len(samples) // PCM_BYTES_PER_SAMPLE
            # Why 挪线程：整段 PCM 分桶是长 CPU 段（非盘 I/O）；不占唯一的事件循环。
            peaks = await asyncio.to_thread(
                bucket_pcm_int16, samples, total_samples, buckets
            )
            payload = PeaksPayload(
                peaks=[peaks], duration=total_samples / PEAKS_SAMPLE_RATE
            )
            # 先写临时名再 rename：并发请求读不到半个文件。
            temp_path = peaks_path.with_name(
                f"{peaks_path.name}.tmp-{os.getpid()}-{_now_ms()}"
            )
            await asyncio.to_thread(
                temp_path.write_text, peaks_json(payload), encoding="utf-8"
            )
            await asyncio.to_thread(os.replace, temp_path, peaks_path)
            return payload
        except BaseException as caught:
            error = caught
            result = "failed"
            if temp_path is not None:
                try:
                    # Why: unlink 是阻塞系统调用，挪线程避免卡住唯一的事件循环。
                    await asyncio.to_thread(temp_path.unlink)
                except OSError:
                    logger.debug("could not remove %s after a failed run", temp_path)
            raise
        finally:
            # 性能日志字段：mediaType/buckets/result/error（另带阈值与耗时）。
            # ⚠️ `_log_thumbnail_perf` 的实现只打印
            # mediaType/width/result/activeJobs/queuedJobs/error——`buckets` 传进去了
            # 但印不出来。这是**进程日志**，不是响应体。
            self._thumbnails._log_thumbnail_perf(  # noqa: SLF001 —— 日志格式只有一份
                "generate",
                started_at,
                {
                    "mediaType": PEAKS_MEDIA_TYPE,
                    "buckets": buckets,
                    "result": result,
                    "error": error,
                },
                THUMBNAIL_GENERATE_SLOW_MS,
            )

    def _cache_path(
        self,
        file_path: str,
        buckets: int,
        mtime_ms: float,
        peaks_dir: Path,
    ) -> Path:
        """缓存键：`` `<相对路径>:b<buckets>:<mtimeMs>` ``。

        `mtimeMs` 那一格用 `number_to_text`（= `String(number)` 的文本规则，
        整值不带小数点）——与缩略图那条路的键同一条取舍：键的文本形状要稳定。
        """
        relative = os.path.relpath(file_path, self._thumbnails.base_dir)
        digest = hashlib.md5(  # noqa: S324 —— 只当缓存键用，不用于安全场景
            f"{relative}:b{buckets}:{number_to_text(mtime_ms)}".encode("utf-8")
        ).hexdigest()
        return peaks_dir / f"{digest[:12]}.json"

    def _forget_inflight(
        self, peaks_path: Path, task: asyncio.Task[PeaksPayload]
    ) -> None:
        """任务结束后把去重表里那一格删掉。

        Why 顺手把异常"读"一次（`task.exception()`）：理由与
        `thumbnail_service._forget_inflight` 相同（免得 GC 时打
        "Task exception was never retrieved"；异常照旧原样发给每个在等的请求）。
        """
        self._inflight.pop(str(peaks_path), None)
        if not task.cancelled():
            task.exception()


def _now_ms() -> int:
    """当前时间的毫秒值——临时文件名的第三个分量。"""
    return int(time.time() * 1000)


# ── 一个工作区一个实例 ──────────────────────────────────────────────


_SERVICES: dict[str, AudioPeaks] = {}


def get_audio_peaks_service(base_dir: Path) -> AudioPeaks:
    """按工作区根取（必要时建）那**唯一**一个服务实例。

    键用 `realpath`，与 `get_thumbnail_service` 同一把钥匙——同一个工作区经不同
    写法进来必须落到同一个实例（去重表 + 那道门都在实例里）。它**包着**
    `get_thumbnail_service(base_dir)` 那个对象：于是波形与缩略图用的是
    **同一道作业门**。
    """
    key = os.path.realpath(str(base_dir))
    service = _SERVICES.get(key)
    if service is None:
        service = AudioPeaks(get_thumbnail_service(Path(key)))
        _SERVICES[key] = service
    return service


__all__: list[str] = [
    "DEFAULT_PEAKS_BUCKETS",
    "FFMPEG_PCM_MAX_BYTES",
    "FFMPEG_PCM_STDERR_MAX_BYTES",
    "FFMPEG_PCM_TIMEOUT_MS",
    "INT16_FULL_SCALE",
    "MAX_PEAKS_BUCKETS",
    "MIN_PEAKS_BUCKETS",
    "PCM_BYTES_PER_SAMPLE",
    "PEAKS_DIR_NAME",
    "PEAKS_MEDIA_TYPE",
    "PEAKS_SAMPLE_RATE",
    "AudioPeaksError",
    "AudioPeaksInvalidBucketsError",
    "AudioPeaks",
    "AudioPeaksUnsupportedTypeError",
    "FfmpegPcmOutputTooLargeError",
    "FfmpegPcmTimeoutError",
    "PeaksPayload",
    "bucket_pcm_int16",
    "build_peaks_argv",
    "get_audio_peaks_service",
    "parse_peaks_buckets",
    "peaks_json",
    "run_ffmpeg_pcm",
]

# ⚠️ 这两件来自其他模块（只 import，不改）：
#   - `EXT_TYPE_MAP`（`canvas.media_file_types`：扩展名 → 媒体类型）；
#   - `path_extname`（`canvas.asset_center.helpers`：取扩展名，语义同 `extname`）。
# 放在文件末是因为上面的 docstring/常量先要能读——import 位置不影响语义。
from canvas.asset_center.helpers import path_extname  # noqa: E402
from canvas.media_file_types import EXT_TYPE_MAP  # noqa: E402
