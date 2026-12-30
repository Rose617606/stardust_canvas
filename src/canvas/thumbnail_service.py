"""视频/音频缩略图服务。

负责视频与音频的缩略图生成、缓存、并发限流与占位图兜底：输入路径先做安全解析，
按扩展名筛选媒体类型；缓存键由相对路径、宽度、mtime（视频另含抽帧策略版本）构成。
只处理视频与音频，图片缩略图由另一条文件读取路径负责。
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable, Final, Mapping

from canvas import internal_storage
from canvas.async_semaphore import (
    AsyncSemaphore,
    AsyncSemaphoreAcquireTimeoutError,
    AsyncSemaphoreQueueFullError,
)
from canvas.ffmpeg_tools import (
    FFMPEG_DEFAULT_TIMEOUT_MS,
    FFMPEG_PLACEHOLDER_TIMEOUT_MS,
    FfmpegError,
    FfmpegNotFoundError,
    FfmpegNotConfiguredError,
    probe_duration,
    # ★ 缩略图/占位图走的是**不过通用作业门**那条出口：这两处调的是
    # `run_ffmpeg_unbounded`，不是限流的 `run_ffmpeg`。
    # 换成 `run_ffmpeg` 会让缩略图去挤那道"同时最多 2 个 ffmpeg"的通用门——
    # 而通用门是留给转码那种一占几分钟的活的。
    run_ffmpeg_unbounded,
)
from canvas.media_file_types import EXT_TYPE_MAP

logger = logging.getLogger(__name__)


async def _stat_mtime_ms(path: str) -> float:
    'Why 挪线程：stat 是盘上调用，缓存键不该靠它卡住全站唯一的事件循环。'
    return (await asyncio.to_thread(os.stat, path)).st_mtime * 1000


async def _path_exists(path: Path) -> bool:
    '`Path.exists` 走 stat 系统调用（含网络盘），同样挪线程。'
    return await asyncio.to_thread(path.exists)


# ── 线上常量──────────────────────────────────

# 缓存目录：`path.join(storage.baseDir, "<内部目录>", ".thumbnails")`。
# 目录名跟当前写开关；读旧缓存没有产品语义（纯派生件），可直接重建。
THUMBNAIL_DIR_NAME: Final = internal_storage.WRITE_INTERNAL_DIR_NAME
THUMBNAIL_CACHE_DIR_NAME: Final = ".thumbnails"

# 占位图文件名。
PLACEHOLDER_FILE_NAME: Final = "_placeholder.jpg"

# 缩略图一律 JPEG：`res.type("image/jpeg")`。
THUMBNAIL_CONTENT_TYPE: Final = "image/jpeg"

# 音频波形颜色与几何。
WAVEFORM_COLOR: Final = "#8b5cf6"
WAVEFORM_DEFAULT_WIDTH: Final = 320
WAVEFORM_ASPECT_NUMERATOR: Final = 180
WAVEFORM_ASPECT_DENOMINATOR: Final = 320

# 视频抽帧的画质档。
VIDEO_POSTER_QUALITY: Final = "2"

# 海报策略版本：进了缓存键。改抽帧策略**必须**动它，
# 否则老缓存会继续发旧策略的帧。
VIDEO_POSTER_STRATEGY_VERSION: Final = "p2"

# 宽度闸：`min(max(parseInt(w,10) || 0, 1), 2048)`。
MIN_THUMBNAIL_WIDTH: Final = 1
MAX_THUMBNAIL_WIDTH: Final = 2048

# ★ **协调器**那道闸是**另一对数**（`MIN_IMAGE_THUMBNAIL_WIDTH` / `MAX_IMAGE_THUMBNAIL_WIDTH`）：
# `getLocalThumbnail` 门口判 `width < 16 || width > 2048`。
# 下限与控制器那个 1 **不是一个数** —— 所以
# `blobs/preview?w=1` 先过控制器的夹取、再被这里拒成 400。保持此行为，别"顺手对齐"成 1。
MIN_LOCAL_THUMBNAIL_WIDTH: Final = 16
MAX_LOCAL_THUMBNAIL_WIDTH: Final = 2048

# 本地缩略图缓存目录名（落在 OS 临时目录下）。
# Why 落 OS 临时目录而不是工作区 `.stardust/`：这条路的输入是**绝对路径**
# ——工作区卡片刻的是**别人的**工作区的文件，缓存跟工作区走会让"A 工作区读不到 B 的帧"
# 变成必然。
LOCAL_THUMB_DIR_NAME: Final = "stardust-thumbnails"

# `blobs/preview` 的 `w` 缺省值——与 `/api/thumbnail` 那条的"原尺寸"不同档。
BLOB_PREVIEW_DEFAULT_WIDTH: Final = 512

# 时长缓存的条数上限。
VIDEO_DURATION_CACHE_MAX: Final = 256

# 慢日志阈值。
THUMBNAIL_GENERATE_SLOW_MS: Final = 3_000
THUMBNAIL_WAIT_SLOW_MS: Final = 1_000
THUMBNAIL_QUEUE_WAIT_SLOW_MS: Final = 500

# 信号量配置。
THUMBNAIL_DEFAULT_MAX_CONCURRENT_JOBS: Final = 2
THUMBNAIL_HARD_MAX_CONCURRENT_JOBS: Final = 4
THUMBNAIL_DEFAULT_MAX_QUEUED_JOBS: Final = 32
THUMBNAIL_HARD_MAX_QUEUED_JOBS: Final = 128
THUMBNAIL_DEFAULT_QUEUE_TIMEOUT_MS: Final = 30_000

ENV_MAX_CONCURRENT_JOBS: Final = "STARDUST_THUMBNAIL_MAX_CONCURRENT_JOBS"
ENV_MAX_QUEUED_JOBS: Final = "STARDUST_THUMBNAIL_MAX_QUEUED_JOBS"
ENV_QUEUE_TIMEOUT_MS: Final = "STARDUST_THUMBNAIL_QUEUE_TIMEOUT_MS"

# 进缓存键与日志的那句"我配了但没有"，`LOG_WORKSPACE_PROFILING`——
# 置 1 时无论快慢都记一行 perf。
ENV_LOG_WORKSPACE_PROFILING: Final = "LOG_WORKSPACE_PROFILING"


# ── 拒绝错误：异常类型与**句子**一一对应 ────────────────────────────────


class ThumbnailError(Exception):
    '缩略图这一路的拒绝基类；每条对应一个异常。'


class ThumbnailPathTraversalError(ThumbnailError):
    '`检测到路径越界`。'

    def __init__(self) -> None:
        super().__init__("检测到路径越界")


class ThumbnailSourceNotFoundError(ThumbnailError):
    '`文件不存在`。'

    def __init__(self) -> None:
        super().__init__("文件不存在")


class ThumbnailUnsupportedTypeError(ThumbnailError):
    '`Unsupported file type for thumbnail: <ext>`。\n\n    ⚠️ `<ext>` 是**小写**、**带点**，没有扩展名时是空串；响应句尾因此会拖一个空格（保持该形状）。'

    def __init__(self, extension: str) -> None:
        self.extension = extension
        super().__init__(f"Unsupported file type for thumbnail: {extension}")


class ThumbnailGenerationFailedError(ThumbnailError):
    '`生成缩略图失败`。'

    def __init__(self) -> None:
        super().__init__("生成缩略图失败")


class ThumbnailBusyError(ThumbnailError):
    '`缩略图生成繁忙，请重试`。队伍满或等超时都归这一句。'

    def __init__(self) -> None:
        super().__init__("缩略图生成繁忙，请重试")


class ThumbnailWidthOutOfRangeError(ThumbnailError):
    '`Width must be between 16 and 2048`。\n\n    ⚠️ 那两个数是 `MIN_IMAGE_THUMBNAIL_WIDTH` / `MAX_IMAGE_THUMBNAIL_WIDTH`，**不是**控制器那对 `[1, 2048]`——见文件头那两个常量的注释。\n    出手的只有"绝对路径"那条协调器（`getLocalThumbnail`），工作区那条不走它。'

    def __init__(self) -> None:
        super().__init__(
            f"Width must be between {MIN_LOCAL_THUMBNAIL_WIDTH} "
            f"and {MAX_LOCAL_THUMBNAIL_WIDTH}"
        )


# ── 纯函数（都能单独测，不需要 ffmpeg）──────────────────────────────


def js_round(value: float) -> int:
    'JS `Math.round`：**半数向 +∞**（`Math.round(0.5) === 1`、`(-0.5) === -0`）。\n\n    与 Python `round` 的差别不是学术问题：`round(0.5)` 是 0（银行家舍入），\n    拿它算波形高度会差一个像素。`math.floor(x + 0.5)` 两种输入结果一致。\n\n    ★ **同族三份**：本份、`canvas/node_size.py` 的 `js_round`、\n    `canvas/file_node.py` 的 `_js_round`——收编要改代码，暂不合并。'
    return math.floor(value + 0.5)


def number_to_text(value: float) -> str:
    'JS `String(number)`：**整值不带小数点**（`String(1234)` = `"1234"`）。\n\n    Why 要这一格：它要拼进 ffmpeg 参数（`-ss`）与缓存键。`str(1234.0)` 是\n    `"1234.0"`，ffmpeg 两种都收，但缓存键必须固定形状：整值不带小数点。\n\n    ⚠️ `canvas/generation_sweep.py` 的 `_js_number_text` 与本文件同名同义\n    （那里只喂日志）。两份都是两行、被各自的模块边界挡着；合并落点是\n    `canvas/js_number.py`。'
    return str(int(value)) if value == int(value) else str(value)


def poster_seek_seconds(duration_seconds: float | None) -> float:
    '`posterSeekSeconds`：抽帧位置。\n\n    时长缺失 / 非有限数 / ≤ 0 ⇒ 兜底 **0.1** 秒；否则取\n    `min(max(durationSeconds * 0.1, 0.1), 10)`，再取 `min(target, durationSeconds / 2)`。\n\n    Why 兜到 `min(target, duration/2)`：一段 0.1 秒的视频按 10% 算只到 0.01 秒，\n    抽帧会抽在编码器还没吐出关键帧的地方（黑帧）。取半是这一格的兜法。'
    fallback = 0.1
    if (
        duration_seconds is None
        or isinstance(duration_seconds, bool)
        or not isinstance(duration_seconds, (int, float))
        or not math.isfinite(duration_seconds)
        or duration_seconds <= 0
    ):
        return fallback
    target = min(max(duration_seconds * 0.1, fallback), 10)
    return min(target, duration_seconds / 2)


def parse_thumbnail_width(raw_value: object) -> int | None:
    '控制器那一格：`w` → `1…2048` 的整数；没给 → `None`（= 原尺寸）。\n\n    三处 JS 值语义各自对应一种真实输入：\n    - **`w2` 假值 → 原尺寸**：`?w=`（空串）在 JS 里是**假值**，不是"0"——\n      它落"没给"那一支，**不进**下限 1；\n    - **`parseInt(...) || 0`**：`?w=abc` → NaN → `|| 0` → 0 → 被下限抬成 **1**；\n    - **`parseInt` 截断**：`?w=2048.9` → 2048；`?w=0` → 0 → **1**；`?w=-5` → 1。'
    from canvas.files_read_service import js_parse_int

    if raw_value is None or raw_value == "" or raw_value == []:
        return None
    parsed = js_parse_int(raw_value)
    if parsed is None:
        parsed = 0
    return min(max(parsed, MIN_THUMBNAIL_WIDTH), MAX_THUMBNAIL_WIDTH)


def parse_blob_preview_width(raw_value: object) -> int:
    '`blobs/preview` 的 `w` → `1…2048`；没给/解析不出 → **512**。\n\n    ★ **与 `parse_thumbnail_width` 不是同一个函数**——缺省与 `?w=abc` 两格判据不同：\n\n    | 输入 | 本函数 | `parse_thumbnail_width` |\n    |---|---|---|\n    | 缺省 / `?w=` / `?w[]=` | 512 | `None`（原尺寸） |\n    | `?w=abc` | **512** | **1** |\n    | `?w=0` / `?w=-5` | 1 | 1 |\n\n    Why 不参数化共用：两处"没给"的语义一个是 `None`、一个是 `512`，共用就得在两个调用点\n    各自补默认值——那才是真正的漂点。两份各写一份，互不牵连。\n\n    ⚠️ `"9"×400` 那一格：`parseInt` 给 `Infinity` ⇒ 不是有限数 ⇒ 512；本仓库共用的\n    `js_parse_int` 在 `int(float(...))` 上抛 `OverflowError`。接住当"解析不出"，\n    **结果一致**（与 `video_playback_service.parse_playback_max_height` 同一手法）。'
    from canvas.files_read_service import js_parse_int

    if raw_value is None or raw_value == "" or raw_value == []:
        return BLOB_PREVIEW_DEFAULT_WIDTH
    try:
        parsed = js_parse_int(raw_value)
    except OverflowError:
        # 见 docstring：这一格按 Infinity → 不是有限数 → 512 办。
        logger.debug("blob preview width overflowed float64: %r", raw_value)
        return BLOB_PREVIEW_DEFAULT_WIDTH
    if parsed is None:
        return BLOB_PREVIEW_DEFAULT_WIDTH
    return min(max(parsed, MIN_THUMBNAIL_WIDTH), MAX_THUMBNAIL_WIDTH)


def local_thumb_dir() -> Path:
    '本地缩略图缓存目录：OS 临时目录下的 `stardust-thumbnails`。\n\n    `TMPDIR || TEMP || "/tmp"` 是**短路或**：\n    `undefined` 与**空串**都落到下一档（Python 的 `or` 同判据，`_falsy_env` 也是这个判据）。'
    return (
        Path(os.environ.get("TMPDIR") or os.environ.get("TEMP") or "/tmp")
        / LOCAL_THUMB_DIR_NAME
    )


# ── 环境变量解析──────────────────────────────────


def _falsy_env(raw: str | None) -> bool:
    '按 JS 真值口径：`undefined` 与 `""` 都算没配；`"0"` **算配了**。'
    return raw is None or raw == ""


def parse_capped_positive_integer(
    raw: str | None, fallback: int, hard_cap: int
) -> int:
    '`parseThumbnailConcurrencyLimit`：下限 1、上限硬顶。'
    from canvas.files_read_service import js_parse_int

    if _falsy_env(raw):
        return fallback
    parsed = js_parse_int(raw)
    if parsed is None:
        return fallback
    return min(hard_cap, max(1, math.floor(parsed)))


def parse_capped_non_negative_integer(
    raw: str | None, fallback: int, hard_cap: int
) -> int:
    '`parseThumbnailQueueLimit`：下限 0（队伍可以为空）、上限硬顶。'
    from canvas.files_read_service import js_parse_int

    if _falsy_env(raw):
        return fallback
    parsed = js_parse_int(raw)
    if parsed is None:
        return fallback
    return min(hard_cap, max(0, math.floor(parsed)))


def parse_positive_integer(raw: str | None, fallback: int) -> int:
    '`parsePositiveInteger`：非正数/解析不出 → 回兜底。'
    from canvas.files_read_service import js_parse_int

    if _falsy_env(raw):
        return fallback
    parsed = js_parse_int(raw)
    if parsed is None or parsed <= 0:
        return fallback
    return math.floor(parsed)


def max_concurrent_jobs() -> int:
    return parse_capped_positive_integer(
        os.environ.get(ENV_MAX_CONCURRENT_JOBS),
        THUMBNAIL_DEFAULT_MAX_CONCURRENT_JOBS,
        THUMBNAIL_HARD_MAX_CONCURRENT_JOBS,
    )


def max_queued_jobs() -> int:
    return parse_capped_non_negative_integer(
        os.environ.get(ENV_MAX_QUEUED_JOBS),
        THUMBNAIL_DEFAULT_MAX_QUEUED_JOBS,
        THUMBNAIL_HARD_MAX_QUEUED_JOBS,
    )


def queue_acquire_timeout_ms() -> int:
    return parse_positive_integer(
        os.environ.get(ENV_QUEUE_TIMEOUT_MS), THUMBNAIL_DEFAULT_QUEUE_TIMEOUT_MS
    )


# ── 服务 ────────────────────────────────────────────────────────────


@dataclass
class _DurationCacheEntry:
    '`videoDurationCache` 的一行。\n\n    Why 缓存的是**任务**而不是结果：同一文件的并发请求\n    只探一次；换成"存结果"就要自己写去重，多一处能漂的地方。'

    task: asyncio.Task[float]


class Thumbnail:
    '一个工作区一个实例（`thumbnailJobs` 信号量 + 两张缓存都是**进程级**状态）。'

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir)
        self.thumbnail_jobs = AsyncSemaphore(
            max_concurrent_jobs(),
            name="thumbnail-jobs",
            max_queue=max_queued_jobs(),
            acquire_timeout_ms=queue_acquire_timeout_ms(),
        )
        self._inflight: dict[str, asyncio.Task[Path]] = {}
        self._video_duration_cache: dict[str, asyncio.Task[float]] = {}
        # 绝对路径那条路的两件。★ 去重表是**另一张**：
        # 两条路的键空间不同
        # （一个以工作区根算相对路径、一个直接用绝对路径），合成一张会互相误命中。
        self.local_thumb_dir: Path = local_thumb_dir()
        self._inflight_local_thumbs: dict[str, asyncio.Task[Path]] = {}

    # ── 主入口 ──────────────────────────────────────────────────────

    async def get_thumbnail(
        self, rel_path: str, width: int | None = None, force: bool = False
    ) -> Path:
        '`getThumbnail(relPath, width, force)`→ 缩略图文件路径。'
        file_path = self._safe_resolve(rel_path)

        # `fs.stat`：只有 ENOENT 归 404，其它错误照抛
        # （权限错、路径过长都该是 500——把它们收进 404 会让"文件在不在"变成
        # 一次查不出来的问题）。
        mtime_ms = 0.0
        try:
            mtime_ms = await _stat_mtime_ms(file_path)
        except FileNotFoundError as error:
            raise ThumbnailSourceNotFoundError() from error

        extension = os.path.splitext(str(file_path))[1].lower()
        media_type = EXT_TYPE_MAP.get(extension)
        if media_type not in ("video", "audio"):
            raise ThumbnailUnsupportedTypeError(extension)

        thumb_dir = self.base_dir / THUMBNAIL_DIR_NAME / THUMBNAIL_CACHE_DIR_NAME
        await asyncio.to_thread(thumb_dir.mkdir, parents=True, exist_ok=True)
        thumb_path = self._cache_path(
            file_path, media_type, width, mtime_ms, thumb_dir
        )

        thumb_exists = await _path_exists(thumb_path) and not force
        if thumb_exists:
            return thumb_path

        inflight = self._inflight.get(str(thumb_path))
        if inflight is not None:
            if force:
                # 强刷：先等上一次跑完（它可能在写同一个文件），再删掉重生成。
                # 少了这个"先等"，两个 ffmpeg 会同时往一个路径写。
                try:
                    await asyncio.shield(inflight)
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001 —— 上一次任务失败不挡强刷重建
                    logger.debug("in-flight thumbnail failed before a forced rebuild")
                try:
                    # Why: unlink 是阻塞系统调用，强刷前挪线程删旧图，不卡事件循环。
                    await asyncio.to_thread(thumb_path.unlink)
                except OSError:
                    logger.debug("could not remove %s before a forced rebuild", thumb_path)
            else:
                started_at = time.perf_counter()
                try:
                    return await asyncio.shield(inflight)
                finally:
                    self._log_thumbnail_perf(
                        "wait",
                        started_at,
                        {"mediaType": media_type, "width": width},
                        THUMBNAIL_WAIT_SLOW_MS,
                    )

        task = asyncio.get_running_loop().create_task(
            self.run_thumbnail_job(
                {"mediaType": media_type, "width": width},
                lambda: self.generate_media_thumbnail(
                    file_path, thumb_path, thumb_dir, media_type, width
                ),
            )
        )
        self._inflight[str(thumb_path)] = task
        task.add_done_callback(lambda _: self._forget_inflight(thumb_path, task))
        return await asyncio.shield(task)

    async def get_local_video_thumbnail(self, abs_path: str, width: int) -> Path:
        '`getLocalVideoThumbnail(absPath, width)`→ 视频帧 JPEG。\n\n        Why 与 `get_thumbnail` 分开两条而不是把路径解析参数化：这一条收的是**绝对\n        路径**（不 `safe_resolve`、不判扩展名、不判 kind），缓存落 **OS 临时目录**、\n        键的构造也不同。合成一条就要在每个分叉上补参数——那才是漂点（同\n        `parse_blob_preview_width` 的取舍）。\n\n        ⚠️ **不判 kind**（文件都不是视频也照样送 ffmpeg）：这一格没有类型闸，\n        取不出帧就退共享占位图（`generate_media_thumbnail` 的 `getSharedPlaceholder`）。\n        加一道 kind 闸会改变 `blobs/preview` 对图片 blob 的行为——该行为要保持。\n        ⚠️ `VideoStreamGenerationFailedError` 那一族**不到这里**：失败退占位图而不是报错。\n        工具**没配**（`FfmpegNotConfiguredError` / `FfmpegNotFoundError`）照旧上抛，\n        由路由换成带配置指引的 500——与 `get_thumbnail` 同一条取舍。'
        return await self._get_local_thumbnail(
            abs_path,
            width,
            job_type="local-video",
            generate=lambda thumb_path: self.generate_media_thumbnail(
                abs_path, thumb_path, self.local_thumb_dir, "video", width
            ),
        )

    async def _get_local_thumbnail(
        self,
        abs_path: str,
        width: int,
        *,
        job_type: str,
        generate: Callable[[Path], Awaitable[Path]],
    ) -> Path:
        '`ThumbnailCacheCoordinator.getLocalThumbnail`的实现。\n\n        五步，顺序固定：**宽度闸 → 备缓存目录 → 取 mtime 算键 → 命中直接回 →\n        去重/过门生成**。\n\n        **没实现的两支**：\n        ① `requestSweep` / `requestHitTouch`——缓存 GC 与命中触摸，\n        本仓库没有那套 `ThumbnailCacheMaintenance`，租约因此不装；\n        ② `cacheDirReady` 那张 Map——它只是"mkdir 只跑一次"的\n        优化，`mkdir(exist_ok=True)` 每次跑一遍是幂等的同一结局。'
        if (
            isinstance(width, bool)
            or not isinstance(width, (int, float))
            or not math.isfinite(width)
            or width < MIN_LOCAL_THUMBNAIL_WIDTH
            or width > MAX_LOCAL_THUMBNAIL_WIDTH
        ):
            # `!Number.isFinite(width)`**不做强制转换**：字符串、undefined、
            # NaN、Infinity 一律进这一格。bool 在 Python 里是 int 的子类，但
            # `Number.isFinite(true)` 在 JS 里是 false ⇒ 显式排掉，两边同判。
            raise ThumbnailWidthOutOfRangeError()
        await asyncio.to_thread(
            self.local_thumb_dir.mkdir, parents=True, exist_ok=True
        )
        try:
            # stat 失败不挡缩略图：拿不到 mtime 就当 0
            # ——键退化成"只有路径"，随后 ffmpeg 那一趟会失败并退占位图。
            mtime_ms = await _stat_mtime_ms(abs_path)
        except OSError:
            mtime_ms = 0.0
        thumb_path = self._local_thumb_path(abs_path, width, mtime_ms)
        if await _path_exists(thumb_path):
            return thumb_path

        inflight = self._inflight_local_thumbs.get(str(thumb_path))
        if inflight is not None:
            return await asyncio.shield(inflight)

        task = asyncio.get_running_loop().create_task(
            self.run_thumbnail_job(
                {"mediaType": job_type, "width": width},
                lambda: generate(thumb_path),
            )
        )
        self._inflight_local_thumbs[str(thumb_path)] = task
        task.add_done_callback(lambda _: self._forget_local_inflight(thumb_path, task))
        return await asyncio.shield(task)

    async def run_thumbnail_job(
        self,
        fields: Mapping[str, object],
        task: Callable[[], Awaitable[Path]],
    ) -> Path:
        '`runThumbnailJob(fields, task)`：过门，队满/超时 → 503。'
        queued_at = time.perf_counter()
        try:
            release = await self.thumbnail_jobs.acquire()
        except (
            AsyncSemaphoreQueueFullError,
            AsyncSemaphoreAcquireTimeoutError,
        ) as error:
            snapshot = self.thumbnail_jobs.snapshot()
            self._log_thumbnail_perf(
                "queue",
                queued_at,
                {
                    **fields,
                    "activeJobs": snapshot.active_count,
                    "queuedJobs": snapshot.queued_count,
                    "error": error,
                },
                0,
            )
            # **只有这两格**归 503：被 abort 那一格照抛。
            raise ThumbnailBusyError() from error
        snapshot = self.thumbnail_jobs.snapshot()
        self._log_thumbnail_perf(
            "queue",
            queued_at,
            {
                **fields,
                "activeJobs": snapshot.active_count,
                "queuedJobs": snapshot.queued_count,
            },
            THUMBNAIL_QUEUE_WAIT_SLOW_MS,
        )
        try:
            return await task()
        finally:
            release()

    async def generate_media_thumbnail(
        self,
        file_path: str,
        thumb_path: Path,
        thumb_dir: Path,
        media_type: str,
        width: int | None,
    ) -> Path:
        '`generateMediaThumbnail`：跑 ffmpeg；**失败退占位图**。\n\n        Why 失败不抛：一张生成不出来的缩略图不该让整个画布节点报错——这里给它一张\n        深灰占位图（`0x1a1a1a`），缩略图位置至少不是破图。真正的失败信息在\n        `logger.warning` 里（**不是**无声：失败必须留日志）。\n\n        ⚠️ **两个"工具不在"的错误不吞**（`FfmpegNotConfiguredError` /\n        `FfmpegNotFoundError`）：本仓有"没配"这个状态（`FFMPEG_PATH` 可以缺失），\n        这一格应显式报错。退回占位图的话，一个没配\n        ffmpeg 的部署会拿到一张灰图 + 「生成缩略图失败」——\n        那正是**"看不见的失败"**：人只看到"生成失败"，\n        看不到"你得设 `FFMPEG_PATH`"。所以这两类原样上抛，由路由换成\n        带配置指引的 500（见 `server/routers/thumbnail.py`）。'
        started_at = time.perf_counter()
        result = "generated"
        error: Exception | None = None
        if media_type == "audio":
            args = self._audio_thumbnail_args(file_path, width, thumb_path)
        else:
            args = await self._video_thumbnail_args(file_path, width, thumb_path)
        try:
            await run_ffmpeg_unbounded(args, timeout_ms=FFMPEG_DEFAULT_TIMEOUT_MS)
            return thumb_path
        except (FfmpegNotConfiguredError, FfmpegNotFoundError):
            # 工具不在：**不走占位图那条道**（理由见 docstring），原样上抛给路由。
            result = "ffmpeg-unavailable"
            raise
        except FfmpegError as ffmpeg_error:
            error = ffmpeg_error
            result = "placeholder"
            return await self.get_shared_placeholder(thumb_dir)
        except OSError as os_error:
            # ffmpeg 之外的失败（写不进目标目录、路径太长）一样退占位图
            # ——这里收窄到 OSError：那才是"目标写不了"这一类；
            # 真出了别的异常，宁可 500 也不能假装成功。
            error = os_error
            result = "placeholder"
            return await self.get_shared_placeholder(thumb_dir)
        finally:
            self._log_thumbnail_perf(
                "generate",
                started_at,
                {
                    "mediaType": media_type,
                    "width": width,
                    "result": result,
                    "error": error,
                },
                THUMBNAIL_GENERATE_SLOW_MS,
            )

    async def get_shared_placeholder(self, thumb_dir: Path) -> Path:
        '`getSharedPlaceholder`：一张 320x180 的深灰图，全工作区共用。\n\n        Why 共用一张而不是每个文件一张：占位图的内容与源文件无关，\n        按文件存只会把同一个字节复制 N 份。它是 `_placeholder.jpg`，\n        **不进缓存键**——所以下一次请求还会重试真生成。'
        placeholder_path = thumb_dir / PLACEHOLDER_FILE_NAME
        if await _path_exists(placeholder_path):
            return placeholder_path
        try:
            await run_ffmpeg_unbounded(
                [
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=0x1a1a1a:s=320x180:d=0.04",
                    "-frames:v",
                    "1",
                    str(placeholder_path),
                ],
                timeout_ms=FFMPEG_PLACEHOLDER_TIMEOUT_MS,
            )
            return placeholder_path
        except (FfmpegNotConfiguredError, FfmpegNotFoundError):
            # 占位图也生不出来、且原因是"工具不在" → 同上，让路由给出配置指引。
            raise
        except Exception as error:  # noqa: BLE001 —— 占位图失败一律转生成失败
            logger.warning(
                "thumbnail placeholder generation failed: %s", error, exc_info=True
            )
            raise ThumbnailGenerationFailedError() from error

    async def get_video_duration_cached(self, file_path: str) -> float:
        '`getVideoDurationCached(filePath)`：按 `路径:mtime` 记忆。'
        mtime_ms = 0.0
        try:
            # 这里 stat 失败是**静默**的：拿不到 mtime 就当成 0，
            # 键退化成"只有路径"（保持该行为）。
            mtime_ms = await _stat_mtime_ms(file_path)
        except OSError:
            pass
        key = f"{file_path}:{number_to_text(mtime_ms)}"
        hit = self._video_duration_cache.get(key)
        if hit is not None:
            return await asyncio.shield(hit)
        task = asyncio.get_running_loop().create_task(probe_duration(file_path))
        if len(self._video_duration_cache) >= VIDEO_DURATION_CACHE_MAX:
            # `Map` 的插入序 = 淘汰序（取 `keys.next.value`）。
            oldest = next(iter(self._video_duration_cache), None)
            if oldest is not None:
                self._video_duration_cache.pop(oldest, None)
        self._video_duration_cache[key] = task
        return await asyncio.shield(task)

    # ── 内部 ────────────────────────────────────────────────────────

    def _safe_resolve(self, rel_path: str) -> str:
        '工作区相对路径 → 绝对路径；越界改抛 400 那句话。\n\n        Why 借 `media_files.safe_resolve` 而不是重抄一份：判据（词法 + 本仓库加的\n        `realpath` 层）只能有一份，两条读路径对同一个输入**必须**同判。\n        `canvas/file_ops.py` 是同一手法（懒 import、同一句 message）——\n        这里不复用那个函数本身，两条读路径各自独立。'
        from server.routers.media_files import safe_resolve

        try:
            return str(safe_resolve(self.base_dir, rel_path))
        except Exception as error:  # noqa: BLE001 —— 路径拒绝一律转 400 那句话
            logger.warning("thumbnail path rejected: %r", rel_path)
            raise ThumbnailPathTraversalError() from error

    def _cache_path(
        self,
        file_path: str,
        media_type: str,
        width: int | None,
        mtime_ms: float,
        thumb_dir: Path,
    ) -> Path:
        '缓存键。三个分量：相对路径 / 宽度 / mtime(+视频策略版本)。'
        relative = os.path.relpath(file_path, self.base_dir)
        width_part = f":w{width}" if width else ""
        strategy_part = (
            f":{VIDEO_POSTER_STRATEGY_VERSION}" if media_type == "video" else ""
        )
        digest = hashlib.md5(  # noqa: S324 —— md5 只当缓存键用，不用于安全
            f"{relative}{width_part}:{number_to_text(mtime_ms)}{strategy_part}".encode(
                "utf-8"
            )
        ).hexdigest()
        return thumb_dir / f"{digest[:12]}.jpg"

    def _local_thumb_path(self, abs_path: str, width: int, mtime_ms: float) -> Path:
        '绝对路径那条的缓存键。\n\n        缓存键拼的是 `<绝对路径>:video:<宽度>:<mtimeMs>:<策略版本>`\n        ——**绝对路径**（不是相对路径，这条路压根没有工作区根）、**带策略版本**\n        （改抽帧策略必须动它，否则老缓存继续发旧帧）。宽度与 mtime 走\n        `number_to_text`（JS 的 `String(number)`）：整值不带小数点，与缓存键拼出来的串同形。'
        cache_key = ":".join(
            [
                abs_path,
                "video",
                number_to_text(float(width)),
                number_to_text(mtime_ms),
                VIDEO_POSTER_STRATEGY_VERSION,
            ]
        )
        digest = hashlib.md5(  # noqa: S324 —— md5 只当缓存键用，不用于安全
            cache_key.encode("utf-8")
        ).hexdigest()
        return self.local_thumb_dir / f"{digest[:12]}.jpg"

    def _forget_local_inflight(self, thumb_path: Path, task: asyncio.Task[Path]) -> None:
        '`finally() => inflightLocalThumbs.delete(thumbPath))`。\n\n        顺手把异常"读"一次，理由与 `_forget_inflight` 同（请求中途断开时没人接）。'
        self._inflight_local_thumbs.pop(str(thumb_path), None)
        if not task.cancelled():
            task.exception()

    def _audio_thumbnail_args(
        self, file_path: str, width: int | None, thumb_path: Path
    ) -> list[str]:
        '音轨 → 波形图。'
        effective_width = width if width is not None else WAVEFORM_DEFAULT_WIDTH
        height = js_round(
            effective_width * WAVEFORM_ASPECT_NUMERATOR / WAVEFORM_ASPECT_DENOMINATOR
        )
        return [
            "-y",
            "-i",
            file_path,
            "-filter_complex",
            f"showwavespic=s={effective_width}x{height}:colors={WAVEFORM_COLOR}",
            "-frames:v",
            "1",
            str(thumb_path),
        ]

    async def _video_thumbnail_args(
        self, file_path: str, width: int | None, thumb_path: Path
    ) -> list[str]:
        '视频 → 抽一帧。`-ss` 在 `-i` **之前**（快速定位）。'
        seek_seconds = poster_seek_seconds(
            await self.get_video_duration_cached(file_path)
        )
        args = [
            "-y",
            "-ss",
            number_to_text(seek_seconds),
            "-i",
            file_path,
            "-vframes",
            "1",
        ]
        if width:
            args += ["-vf", f"scale={width}:-1"]
        args += ["-q:v", VIDEO_POSTER_QUALITY, str(thumb_path)]
        return args

    def _forget_inflight(self, thumb_path: Path, task: asyncio.Task[Path]) -> None:
        '`finally() => this.inflightThumbs.delete(thumbPath))`。\n\n        Why 顺手把异常"读"一次（`task.exception`）：任务创建它的那个请求如果\n        中途断开，没人 await 它，Python 会在 GC 时打一条\n        "Task exception was never retrieved" 的噪音日志。读一次只为让日志干净，\n        异常照旧原样发给每一个在等的请求。'
        self._inflight.pop(str(thumb_path), None)
        if not task.cancelled():
            task.exception()

    def _log_thumbnail_perf(
        self,
        phase: str,
        started_at: float,
        fields: Mapping[str, object],
        threshold_ms: float,
    ) -> None:
        '`logThumbnailPerf`的收窄实现：过了阈值才记。\n\n        ⚠️ 这是**进程日志**，不是响应体：快路径上（未过阈值）一个字节都不记，\n        短路条件是"未开 profiling、没有 error、且未过阈值"三者同时成立。'
        elapsed_ms = (time.perf_counter() - started_at) * 1000
        profiling = os.environ.get(ENV_LOG_WORKSPACE_PROFILING) == "1"
        if not profiling and fields.get("error") is None and elapsed_ms < threshold_ms:
            return
        parts = [
            f"[perf] stardust:thumbnail:{phase} {js_round(elapsed_ms * 10) / 10}ms",
            f"mediaType={fields.get('mediaType')}",
        ]
        if fields.get("width") is not None:
            parts.append(f"width={fields['width']}")
        for name in ("result", "activeJobs", "queuedJobs"):
            if fields.get(name) is not None:
                parts.append(f"{name}={fields[name]}")
        if fields.get("error") is not None:
            parts.append(f"error={fields['error']}")
        logger.warning(" ".join(parts))


# ── 一个工作区一个实例 ──────────────────────────────────────────────


_SERVICES: dict[str, Thumbnail] = {}


def get_thumbnail_service(base_dir: Path) -> Thumbnail:
    '按工作区根取（必要时建）那**唯一**一个服务实例。\n\n    Why 不是每个请求建一个：`thumbnailJobs` 信号量必须**跨请求**存在，否则\n    "同时最多 2 个 ffmpeg"这条线根本不存在（每个请求各自一个信号量 = 无限并发）；\n    两张缓存同理。键用 `realpath`：同一个工作区经不同写法（`..`、大小写、\n    worktree 别名）进来必须落到同一个实例。'
    key = os.path.realpath(str(base_dir))
    service = _SERVICES.get(key)
    if service is None:
        service = Thumbnail(Path(key))
        _SERVICES[key] = service
    return service


__all__: list[str] = [
    "ENV_LOG_WORKSPACE_PROFILING",
    "ENV_MAX_CONCURRENT_JOBS",
    "ENV_MAX_QUEUED_JOBS",
    "BLOB_PREVIEW_DEFAULT_WIDTH",
    "ENV_QUEUE_TIMEOUT_MS",
    "LOCAL_THUMB_DIR_NAME",
    "MAX_LOCAL_THUMBNAIL_WIDTH",
    "MAX_THUMBNAIL_WIDTH",
    "MIN_LOCAL_THUMBNAIL_WIDTH",
    "MIN_THUMBNAIL_WIDTH",
    "PLACEHOLDER_FILE_NAME",
    "THUMBNAIL_CACHE_DIR_NAME",
    "THUMBNAIL_CONTENT_TYPE",
    "THUMBNAIL_DIR_NAME",
    "THUMBNAIL_DEFAULT_MAX_CONCURRENT_JOBS",
    "THUMBNAIL_DEFAULT_MAX_QUEUED_JOBS",
    "THUMBNAIL_HARD_MAX_CONCURRENT_JOBS",
    "THUMBNAIL_HARD_MAX_QUEUED_JOBS",
    "VIDEO_POSTER_STRATEGY_VERSION",
    "WAVEFORM_COLOR",
    "ThumbnailBusyError",
    "ThumbnailError",
    "ThumbnailGenerationFailedError",
    "ThumbnailPathTraversalError",
    "Thumbnail",
    "ThumbnailSourceNotFoundError",
    "ThumbnailUnsupportedTypeError",
    "ThumbnailWidthOutOfRangeError",
    "get_thumbnail_service",
    "number_to_text",
    "js_round",
    "local_thumb_dir",
    "max_concurrent_jobs",
    "max_queued_jobs",
    "parse_blob_preview_width",
    "parse_capped_non_negative_integer",
    "parse_capped_positive_integer",
    "parse_positive_integer",
    "parse_thumbnail_width",
    "poster_seek_seconds",
    "queue_acquire_timeout_ms",
]
