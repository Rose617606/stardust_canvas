r"""E-01 水印执行体——进程内的水印叠加与音频尾接。

职责三块：
- **开关**：只存进程内存、默认开；本类不读写任何 config 文件。
- **素材**：logo 与音频标记按「环境变量覆盖 → 素材目录 → 文件名序」解析；
  logo 是 SVG 时开机栅格化一次，缺栅格化器则 image/video 自动 no-op。
- **执行体**：给落盘前（staging）的文件打标——图/视频右下角叠 logo，
  音频尾接一段节奏标记；临时名写完再 `rename` 原地覆盖。

## 三条不变量

1. **开关只存进程内存、默认开**。
2. **临时名 `<path>.watermark-tmp<ext>` → `rename` 原地覆盖**
   —— watcher 的忽略集 `**/*.watermark-tmp.*`（见
   `vault_reconcile.py` 的 `DEFAULT_ASSET_IGNORE_PATTERNS`）靠这个形状认半成品。
3. **best-effort 永不抛**：失败 warn ＋ 清 tmp ＋ 源文件原样
   （宁可留下一处漏标，也不中断整条生成链）。

## 边界

- **SVG 栅格化**：本仓没有 SVG 栅格化器（Pillow 本身不支持 SVG）；装了 cairosvg
  即生效，缺栅格化器时 `cached_logo_path=None` ⇒ image/video 自动 no-op。
- **素材目录**：唯一落点 `vendor/watermark/`；目录不存在或素材缺失时保持
  best-effort 语义——image/video/audio 各自 no-op，不抛错。
- **挂链不做**：本文件只给「开关路由 ＋ 执行体 ＋ 素材」三样，往产物链上接是后续件。
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import tempfile
from pathlib import Path
from typing import Any, Final

from canvas.ffmpeg_tools import (
    FFPROBE_TIMEOUT_MS,
    find_primary_video_stream,
    run_ffmpeg,
    run_ffprobe,
)

logger = logging.getLogger(__name__)

# ── 环境变量（覆盖区域与素材路径）────────────────────────────────────────

ENV_RELEASE_REGION: Final = "STARDUST_RELEASE_REGION"  # 未设时回退 "domestic"
ENV_LOGO_PATH: Final = "STARDUST_WATERMARK_LOGO_PATH"  # logo 绝对路径覆盖
ENV_LOGO_DIR: Final = "STARDUST_WATERMARK_LOGO_DIR"  # logo 目录覆盖
ENV_MARKER_PATH: Final = "STARDUST_WATERMARK_AUDIO_MARKER_PATH"  # marker 绝对路径覆盖

# ── 素材目录（本仓唯一落点）────────────────────────────────────────────

WATERMARK_VENDOR_DIR: Final = Path(__file__).resolve().parents[2] / "vendor" / "watermark"

DEFAULT_REGION: Final = "domestic"

# 文件名序：同一组素材名在两个区域通用。
_LOGO_NAMES: Final[tuple[str, ...]] = (
    "stardust-watermark.svg",
    "stardust-watermark.png",
    "stardust-watermark.jpg",
)

# 音频标记文件序：单个标准名。
MARKER_NAMES: Final[tuple[str, ...]] = ("stardust-audio-marker.wav",)

# 直接可用的位图扩展：命中即 cached_logo_path，跳过栅格化。
RASTER_FREE_EXTENSIONS: Final[frozenset[str]] = frozenset({".png", ".jpg", ".jpeg"})

# ── 栅格化（目标宽 1024，栅格密度 300）──────────────────────────────

RASTER_CACHE_DIRNAME: Final = "stardust-watermark-cache"  # 缓存目录名（系统临时目录下）
RASTER_WIDTH: Final = 1024
RASTER_DENSITY_NOTE: Final = (
    "density=300 由 sharp 独有；cairosvg 路线以 output_width 等效（同为 1024 宽）。"
)


class RasterizerUnavailable(RuntimeError):
    """本环境没有能把 SVG 变位图的库（常态：未装 cairosvg）。"""


def _rasterize_svg(svg_path: str, png_path: str, *, width: int) -> None:
    """SVG → PNG：按目标宽重采样后写 PNG。

    Why 延迟导入：缺件是常态（本仓 venv 就没有），不占启动成本；一旦装上
    cairosvg 本函数自动生效，服务层一行不用改。
    """
    try:
        import cairosvg  # noqa: PLC0415 —— 见上
    except ImportError as error:  # pragma: no cover - 本仓环境恒走这一支
        raise RasterizerUnavailable(
            "没有可用的 SVG 光栅化器（请安装 cairosvg，或把预栅格化的 "
            "stardust-watermark.png 放到 vendor/watermark/ 目录）"
        ) from error
    Path(png_path).parent.mkdir(parents=True, exist_ok=True)
    cairosvg.svg2png(url=svg_path, write_to=png_path, output_width=width)


# ── 两条命令的滤镜与默认宽 ──────────────────────────────────────────

OVERLAY_DEFAULT_WIDTH: Final = 391  # 叠标默认宽（像素）
OVERLAY_MIN_RATIO: Final = 0.25  # 宽度目标下限比例
OVERLAY_MAX_RATIO: Final = 0.35  # 宽度目标上限比例

_OVERLAY_FILTER_BASE: Final = (
    "[1:v]scale={width}:-1:flags=lanczos[wm];[0:v][wm]overlay=W-w:H-h"
)
# image 支不带尾巴；video 支带 `[v]`。
FILTER_IMAGE: Final = _OVERLAY_FILTER_BASE
FILTER_VIDEO: Final = _OVERLAY_FILTER_BASE + "[v]"
# 音频尾接的滤镜。
FILTER_AUDIO: Final = "[0:a][1:a]concat=n=2:v=0:a=1[a]"

# 三种媒体类别（`kind` 的值域；audio 走尾接那一支）。
TOOL_KIND_IMAGE: Final = "image"
TOOL_KIND_VIDEO: Final = "video"
TOOL_KIND_AUDIO: Final = "audio"

# 半成品后缀（临时名 `<path>.watermark-tmp<ext>`）。
TMP_INFIX: Final = ".watermark-tmp"

# 超时：两条命令过 ffmpeg 作业门，与作业门缺省一致（300000ms）。
WATERMARK_FFMPEG_TIMEOUT_MS: Final = 300_000


# ── 值语义小件 ─────────────────────────────────────────────────────────


def js_boolean(value: Any) -> bool:
    r"""JS `Boolean(value)` 的真值语义。

    假值只有 `false / 0 / NaN / "" / null / undefined`；**空数组与空对象都真**、
    `"0"` 真——与 Python `bool()` 在这三格相反，所以不直接用 `bool()`。
    """
    if value is None or value is False:
        return False
    if value is True:
        return True
    if isinstance(value, (int, float)):
        if isinstance(value, float) and math.isnan(value):
            return False
        return value != 0
    if isinstance(value, str):
        return value != ""
    return True  # list / dict / 其余对象恒真


def _js_round(value: float) -> int:
    r"""JS `Math.round`：平局（`.5`）向**大**取整。

    Python `round()` 是银行家舍入——`Math.round(304.5)` 是 305，`round(304.5)`
    是 304。宽度目标必须按 JS 走。
    """
    return math.floor(value + 0.5)


def _js_text(value: Any) -> str:
    """JS 模板串里的 `${x ?? "null"}`：None 打成 `"null"`，其余 `str()`。"""
    return "null" if value is None else str(value)


# ── 素材解析（logo 与音频标记）──────────────────────────────────────────


def _logo_filenames(region: str) -> tuple[str, ...]:
    """logo 文件名序（与区域无关；`region` 保留在签名里供调用方标注来源）。"""
    del region
    return _LOGO_NAMES


def _candidate_dirs(dir_env: str | None) -> list[str]:
    """目录序：`STARDUST_WATERMARK_LOGO_DIR` → vendor。"""
    directories: list[str] = []
    if dir_env:
        directories.append(dir_env)
    directories.append(str(WATERMARK_VENDOR_DIR))
    return directories


def resolve_logo_path(region: str) -> str | None:
    """logo 素材解析：绝对路径覆盖（须存在）→ 目录序 × 文件名序。"""
    override = os.environ.get(ENV_LOGO_PATH)
    if override and os.path.exists(override):
        return override
    for directory in _candidate_dirs(os.environ.get(ENV_LOGO_DIR)):
        for name in _logo_filenames(region):
            candidate = os.path.join(directory, name)
            if os.path.exists(candidate):
                return candidate
    return None


def resolve_marker_path() -> str | None:
    """音频标记解析：覆盖 → 目录序 × `stardust-audio-marker.wav`。"""
    override = os.environ.get(ENV_MARKER_PATH)
    if override and os.path.exists(override):
        return override
    for directory in _candidate_dirs(os.environ.get(ENV_LOGO_DIR)):
        for name in MARKER_NAMES:
            candidate = os.path.join(directory, name)
            if os.path.exists(candidate):
                return candidate
    return None


# ── 执行口（ffmpeg 调用，过作业门）──────────────────────────────────────


async def probe_media_width(media_path: str) -> int:
    """只取媒体宽（用于计算宽度目标）。

    本函数**永不失败**（ffprobe 挂了回零值）⇒ 吞掉一切，失败回 0
    （上层保持默认宽 391）。
    """
    try:
        result = await run_ffprobe(
            ["-v", "quiet", "-show_streams", "-show_format", "-of", "json", media_path],
            timeout_ms=FFPROBE_TIMEOUT_MS,
        )
        parsed = json.loads(result.stdout)
    except Exception:  # noqa: BLE001 —— 宽 catch：探测失败一律回 0
        logger.debug("watermark probe failed for %s", media_path)
        return 0
    video = find_primary_video_stream(parsed.get("streams") if isinstance(parsed, dict) else None)
    width = video.get("width") if video else None
    if isinstance(width, bool) or not isinstance(width, (int, float)):
        return 0
    return int(width) if width > 0 else 0


# ── 服务本体 ───────────────────────────────────────────────────────────


class WatermarkApply:
    """开关（进程内存）＋ 素材（vendor/env）＋ 执行体（两条 ffmpeg 命令）。

    装配为单例：每网关进程一份；由路由层懒建挂 `app.state`
    （asset_center 族同一装配法），进程内只有一份。
    """

    def __init__(self) -> None:
        # 区域缺省：只有「没设」才回退 "domestic"；空串不是 nullish，
        # 按 JS `??` 语义保留空串。
        raw_region = os.environ.get(ENV_RELEASE_REGION)
        region = DEFAULT_REGION if raw_region is None else raw_region
        self.enabled: bool = True  # 开关默认开
        self.logo_source_path: str | None = resolve_logo_path(region)
        self.cached_logo_path: str | None = None
        # region 随 logo：找不到 logo 时连同 region 置空
        # （summary 里那一格打印 "overseas/none"）。
        self.region: str | None = region if self.logo_source_path else None
        if self.logo_source_path is not None:
            logger.info("watermark logo source: %s", self.logo_source_path)
            extension = os.path.splitext(self.logo_source_path)[1].lower()
            if extension in RASTER_FREE_EXTENSIONS:
                self.cached_logo_path = self.logo_source_path
        else:
            logger.warning(
                "watermark logo not found; image/video overlay disabled. Provide "
                "stardust-watermark.svg / .png at vendor/watermark/ or set "
                "%s env to override.",
                ENV_LOGO_PATH,
            )
        self.marker_path: str | None = resolve_marker_path()
        if self.marker_path is not None:
            logger.info("watermark audio marker loaded: %s", self.marker_path)
        else:
            logger.warning(
                "watermark stardust-audio-marker.wav not found; audio watermark disabled. "
                "Provide a wav (1-2s tone) at vendor/watermark/"
                "stardust-audio-marker.wav or set %s env to override.",
                ENV_MARKER_PATH,
            )
        self._rasterize_logo()
        # 开机摘要：[summary] region/enabled/imageVideo/audio 四格。
        logger.info(
            "[summary] region=%s enabled=%s imageVideo=%s audio=%s",
            self.region if self.region is not None else "overseas/none",
            self.enabled,
            "READY" if self.cached_logo_path else "OFF",
            "READY" if self.marker_path else "OFF",
        )

    # ── 素材（开机栅格化）─────────────────────────────────────────────

    def _rasterize_logo(self) -> None:
        """SVG 开机栅格化一次；失败 warn ＋ cached 保持 None（image/video 自动 OFF）。"""
        if self.logo_source_path is None or self.cached_logo_path is not None:
            return
        if os.path.splitext(self.logo_source_path)[1].lower() != ".svg":
            return
        try:
            cache_dir = os.path.join(tempfile.gettempdir(), RASTER_CACHE_DIRNAME)
            os.makedirs(cache_dir, exist_ok=True)
            out_path = os.path.join(
                cache_dir, f"{self.region or DEFAULT_REGION}-{RASTER_WIDTH}.png"
            )
            _rasterize_svg(self.logo_source_path, out_path, width=RASTER_WIDTH)
            self.cached_logo_path = out_path
            logger.info("watermark svg rasterised to: %s", out_path)
        except Exception as error:  # noqa: BLE001 —— 栅格化失败是常态：warn 后保持 OFF
            logger.warning(
                "watermark svg rasterise failed: %s; image/video overlay disabled "
                "(provide pre-rasterised stardust-watermark.png to skip this step).",
                error,
            )

    # ── 开关 ──────────────────────────────────────────────────────────

    def set_enabled(self, value: bool) -> None:
        """只在**值变化**时记日志（同值直接返回）。"""
        if self.enabled == value:
            return
        self.enabled = bool(value)
        # 日志形状：watermark enabled=<value> (region=<region 或 "none">)。
        logger.info(
            "watermark enabled=%s (region=%s)",
            self.enabled,
            self.region if self.region is not None else "none",
        )

    def is_enabled(self) -> bool:
        return self.enabled

    # ── precheck（五道拒格＋固定句子）─────────────────────────────────

    def precheck(self, absolute_path: str, kind: str) -> bool:
        """该不该打。False ＝ 跳过（带 debug/warn 日志）。"""
        if not self.enabled:
            logger.debug("watermark skipped (%s): enabled=false", kind)
            return False
        if not os.path.isabs(absolute_path):
            logger.warning("watermark expects absolute path, got: %s", absolute_path)
            return False
        if not os.path.exists(absolute_path):
            logger.warning("watermark: source file missing: %s", absolute_path)
            return False
        if kind == TOOL_KIND_AUDIO and self.marker_path is None:
            logger.warning(
                'watermark skipped (audio): stardust-audio-marker.wav not loaded — check '
                'boot log for "watermark stardust-audio-marker.wav not found"'
            )
            return False
        if kind != TOOL_KIND_AUDIO and self.cached_logo_path is None:
            logger.warning(
                "watermark skipped (%s): logo not ready — logoSource=%s, cached=%s. "
                'Check boot log for "watermark svg rasterise failed" or "watermark '
                'logo not found".',
                kind,
                _js_text(self.logo_source_path),
                _js_text(self.cached_logo_path),
            )
            return False
        return True

    # ── apply_staged（临时名 → ffmpeg → 原地覆盖）────────────────────────

    async def apply_staged(self, staged_path: str, kind: str) -> bool:
        """给落盘前（staging）的文件打标：临时名 → ffmpeg → **原地 rename**。

        **best-effort 永不抛**：失败 warn ＋ 清 tmp ＋ 源文件原样，返回 False；
        成功返回 True。跳过（precheck 不过）也返回 False。
        """
        if not self.precheck(staged_path, kind):
            return False
        source_extension = os.path.splitext(staged_path)[1]
        tmp_path = f"{staged_path}{TMP_INFIX}{source_extension}"
        try:
            if kind == TOOL_KIND_AUDIO:
                await self._append_audio_marker(
                    staged_path, str(self.marker_path), tmp_path
                )
            else:
                await self._overlay_watermark(
                    staged_path, str(self.cached_logo_path), tmp_path, kind
                )
            # 用 rename 而不是读回写回：staged 还没进 watcher 视野、
            # 保 inode 无意义，rename 是同目录原子操作。
            # Why 挪线程：rename 是盘上调用，失败清理路径也不该卡事件循环。
            await asyncio.to_thread(os.replace, tmp_path, staged_path)
            logger.info("watermark applied@staging (%s): %s", kind, staged_path)
            return True
        except Exception as error:  # noqa: BLE001 —— 契约是"不抛"
            logger.warning(
                "watermark apply_staged failed (%s) for %s: %s; asset will be saved "
                "without visible/audible marker (AIGC meta unaffected).",
                kind,
                staged_path,
                error,
            )
            try:
                if await asyncio.to_thread(os.path.exists, tmp_path):
                    # Why: unlink 是阻塞系统调用，挪线程清理失败残留，不卡事件循环。
                    await asyncio.to_thread(os.unlink, tmp_path)
            except OSError:
                pass
            return False

    # ── 两条命令（图/视频叠标、音频尾接）────────────────────────────

    async def _overlay_watermark(
        self,
        input_path: str,
        logo_path: str,
        output_path: str,
        kind: str,
        default_width: int = OVERLAY_DEFAULT_WIDTH,
    ) -> None:
        """图/视频叠标。宽度目标：`max(round(W*0.25), min(391, round(W*0.35)))`。"""
        media_width = await probe_media_width(input_path)
        target_width = default_width
        if media_width > 0:
            minimum_width = _js_round(media_width * OVERLAY_MIN_RATIO)
            maximum_width = _js_round(media_width * OVERLAY_MAX_RATIO)
            target_width = max(minimum_width, min(default_width, maximum_width))
        # image 支滤镜不带尾巴，video 支带 `[v]`。
        filter_complex = (
            FILTER_IMAGE if kind == TOOL_KIND_IMAGE else FILTER_VIDEO
        ).format(width=target_width)
        # image 支 `-q:v 2 -frames:v 1` 收尾（mjpeg 质量）；
        # video 支 `-map [v] -map 0:a? -c:v libx264 -preset veryfast -c:a copy`。
        if kind == TOOL_KIND_IMAGE:
            args = [
                "-y",
                "-i",
                input_path,
                "-i",
                logo_path,
                "-filter_complex",
                filter_complex,
                "-q:v",
                "2",
                "-frames:v",
                "1",
                output_path,
            ]
        else:
            args = [
                "-y",
                "-i",
                input_path,
                "-i",
                logo_path,
                "-filter_complex",
                filter_complex,
                "-map",
                "[v]",
                "-map",
                "0:a?",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-c:a",
                "copy",
                output_path,
            ]
        await run_ffmpeg(args, timeout_ms=WATERMARK_FFMPEG_TIMEOUT_MS)

    async def _append_audio_marker(
        self, input_path: str, marker_path: str, output_path: str
    ) -> None:
        """音频尾接标记（TC260 式显式 AI 水印）。"""
        args = [
            "-y",
            "-i",
            input_path,
            "-i",
            marker_path,
            "-filter_complex",
            FILTER_AUDIO,
            "-map",
            "[a]",
            output_path,
        ]
        await run_ffmpeg(args, timeout_ms=WATERMARK_FFMPEG_TIMEOUT_MS)


__all__: list[str] = [
    "ENV_LOGO_DIR",
    "ENV_LOGO_PATH",
    "ENV_MARKER_PATH",
    "FILTER_AUDIO",
    "FILTER_IMAGE",
    "FILTER_VIDEO",
    "OVERLAY_DEFAULT_WIDTH",
    "TOOL_KIND_AUDIO",
    "TOOL_KIND_IMAGE",
    "TOOL_KIND_VIDEO",
    "WatermarkApply",
    "js_boolean",
    "resolve_logo_path",
    "resolve_marker_path",
]
