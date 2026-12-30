r"""图片缩略图 —— `getLocalImageThumbnail` / `maybeSendThumbnail` 两路能力的 Pillow 实现。

## 服务谁

四条读路由的 `?w=` 图片分支（「缩略图宽度链」）：

- `/api/local-file?path=<绝对路径>&w=`（`files_read.serve_local_file`）；
- `/files/{path}?w=`（`media_files.serve_workspace_file`）；
- `/files/id/{id}?w=`（`files_by_id.serve_asset_file_by_id`）；
- `/api/asset-center/attachments/{id}/blob?w=` 与 `entities/{id}/cover?w=`
  （`asset_center` 两条，走 `getLocalImageThumbnail` 一路）。

缩略图编码用 Pillow（`pyproject.toml` 的 `pillow>=10` 是直依赖）。
**只做“缩小”**：源图不比目标宽时原字节直出（不放大）。

## 缓存

两档目录：

- 工作区图 → `<workspace>/.stardust/.thumbnails`（`maybeSendThumbnail` 与
  `/api/local-file` 的 `?w=` 都写这里）；
- 绝对路径图（资产中心附件/封面）→ OS 临时目录 `stardust-thumbnails`
  （`getLocalImageThumbnail` 的 `localThumbDir`）。

键 = `realpath(源) + 目标宽 + 源 mtime + 输出格式 + 策略版本` 的 md5 前 12 位。
mtime 进键 ⇒ 源文件一改，旧缓存不再命中；**没有 GC**（与视频缩略图服务同一条
记录：本仓库未实现缩略图清理器）。

缓存文件用“同目录临时名 + `os.replace`”落盘：进程在写一半时被杀，读者不会
拿到半张图（下一次请求会重新生成）。

## 实现取舍（记录，不藏）

1. **编码由 Pillow 承担**：JPEG/PNG/WebP 保格式；其余（BMP/GIF/TIFF/HEIC/SVG）
   一律转 JPEG。HEIC/动画 GIF 这里会退原图或只取首帧——
   前端卡片的用途下可接受。
2. **不放大**：`w` 大于源图宽时回原图。缩略图放大只增加字节、不增加信息；
   本实现明确取“只缩不放”。
3. **解码失败回原图**：坏图/不支持格式不报错，只记 warning，路由照发原字节。
   这样四条“取文件”路由不会因为缩略图生成失败而整体 5xx。

## 为什么在 `canvas/` 而不是路由层

四条路由 + 两处资产中心调用共六处；Pillow 的打开/缩放/编码是 CPU-密集的同步
调用，必须统一走 `asyncio.to_thread`。把缓存键、并发去重、原子写收在一个服务里，
六处调用才不会各自漂。
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from PIL import Image, ImageOps, UnidentifiedImageError

from canvas.thumbnail_service import (
    THUMBNAIL_CACHE_DIR_NAME,
    THUMBNAIL_DIR_NAME,
    number_to_text,
    js_round,
    local_thumb_dir,
)

logger = logging.getLogger(__name__)

# ── 线上常量 ─────────────────────────────────────────────────────────

#: 宽度闸（与 asset-center 控制器那条 `[1, 2048]` 同款）。
MIN_IMAGE_THUMBNAIL_WIDTH: Final = 1
MAX_IMAGE_THUMBNAIL_WIDTH: Final = 2048

#: 缓存键里的策略版本。**改缩放/编码策略必须动它**，否则老缓存会继续发旧图。
IMAGE_THUMBNAIL_STRATEGY_VERSION: Final = "v1"

#: 编码参数。JPEG/WebP 的质量取 sharp 默认档附近；PNG 只开无损优化。
IMAGE_THUMBNAIL_JPEG_QUALITY: Final = 85
IMAGE_THUMBNAIL_WEBP_QUALITY: Final = 85
#: WebP 的 method（0-6，越大越慢越小）；4 是 Pillow 文档的中档。
IMAGE_THUMBNAIL_WEBP_METHOD: Final = 4

#: 缓存文件名取 md5 前 12 位（与视频缩略图服务同形）。
IMAGE_THUMBNAIL_CACHE_KEY_CHARS: Final = 12


@dataclass(frozen=True)
class _ImageOutputFormat:
    """一种输出格式的两件：Pillow 格式名 / 文件后缀。"""

    pillow_format: str
    suffix: str


_JPEG_FORMAT: Final = _ImageOutputFormat("JPEG", ".jpg")
_PNG_FORMAT: Final = _ImageOutputFormat("PNG", ".png")
_WEBP_FORMAT: Final = _ImageOutputFormat("WEBP", ".webp")

#: 保格式的白名单；表外一律 JPEG（与 sharp 的默认行为不完全一致，见模块头第 1 条）。
_IMAGE_OUTPUT_FORMATS: Final[dict[str, _ImageOutputFormat]] = {
    ".jpg": _JPEG_FORMAT,
    ".jpeg": _JPEG_FORMAT,
    ".png": _PNG_FORMAT,
    ".webp": _WEBP_FORMAT,
}


# ── 纯函数 ───────────────────────────────────────────────────────────


def parse_image_thumbnail_width(raw_value: object) -> int | None:
    """`w` → `1…2048` 的目标像素宽；没给/解析不出 → `None`（不缩，原字节直出）。

    JS `parseInt` 语义走共用的 `js_parse_int`（截断前缀、前导空白、重复参数数组）。
    与 `parse_thumbnail_width` 的差别只有一处：**`?w=abc` 回 `None` 而不是 1**——
    这一族是“缩略图宽度链”，一个拼错的宽度不该悄悄变成 1px 图。
    """
    from canvas.files_read_service import js_parse_int

    if raw_value is None or raw_value == "" or raw_value == []:
        return None
    try:
        parsed = js_parse_int(raw_value)
    except OverflowError:
        # `parseInt("9"*400)` 在 JS 里是 Infinity；夹到上限而不是回 None。
        logger.debug("image thumbnail width overflowed float64: %r", raw_value)
        return MAX_IMAGE_THUMBNAIL_WIDTH
    if parsed is None:
        return None
    return min(max(parsed, MIN_IMAGE_THUMBNAIL_WIDTH), MAX_IMAGE_THUMBNAIL_WIDTH)


def workspace_thumbnail_dir(base_dir: str | Path) -> Path:
    """工作区图的缩略图缓存目录（`<base>/.stardust/.thumbnails`）。"""
    return Path(base_dir) / THUMBNAIL_DIR_NAME / THUMBNAIL_CACHE_DIR_NAME


def local_image_thumbnail_dir() -> Path:
    """绝对路径图的缩略图缓存目录（OS 临时目录）。"""
    return local_thumb_dir()


def _output_format_for_path(source_path: str) -> _ImageOutputFormat:
    """按源扩展名选输出格式；表外一律 JPEG。"""
    return _IMAGE_OUTPUT_FORMATS.get(
        os.path.splitext(source_path)[1].lower(), _JPEG_FORMAT
    )


def _encode_digest(cache_key: str) -> str:
    """缓存键 → 文件名主体（md5 前 12 位；只当键用，不是安全摘要）。"""
    return hashlib.md5(  # noqa: S324 —— 与视频缩略图服务同一条：只当缓存键
        cache_key.encode("utf-8")
    ).hexdigest()[:IMAGE_THUMBNAIL_CACHE_KEY_CHARS]


# ── 服务 ────────────────────────────────────────────────────────────


class ImageThumbnail:
    """一个缓存目录一个实例：缓存键命中去重表是**进程级**状态。"""

    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = Path(cache_dir)
        # Why 键是缓存文件路径而不是源路径：同一张源图在不同缓存目录（工作区 /
        # OS 临时）下是两个独立的作业，合成一张表会让后到的调用拿到别的目录的路径。
        self._inflight: dict[str, asyncio.Task[Path | None]] = {}

    async def get(self, source_path: str, width: int) -> Path | None:
        """源图 → 缩略图文件路径；`None` = 调用方应发原图（不放大/解码失败/源不在）。

        Why 回 `None` 而不是抛：四条读路由的主职责是“把文件发出去”，缩略图只是
        省字节的增强；任何缩略图侧的失败都不该让整个请求变成 5xx。真正的失败
        原因在 warning 里（工程规范第 7 条：不许静默）。
        """
        if (
            isinstance(width, bool)
            or not isinstance(width, int)
            or width < MIN_IMAGE_THUMBNAIL_WIDTH
            or width > MAX_IMAGE_THUMBNAIL_WIDTH
        ):
            logger.warning("image thumbnail width out of range: %r", width)
            return None

        try:
            stat_result = await asyncio.to_thread(os.stat, source_path)
            real_source = await asyncio.to_thread(os.path.realpath, source_path)
        except OSError:
            # 路由已经 stat 过；到不了（竞态）。按“源没了”回 None，由路由原图/404。
            return None

        output_format = _output_format_for_path(source_path)
        cache_path = self._cache_path(
            real_source, width, stat_result.st_mtime * 1000, output_format
        )

        if await self._has_usable_cache(cache_path):
            return cache_path

        await asyncio.to_thread(self.cache_dir.mkdir, parents=True, exist_ok=True)

        key = str(cache_path)
        inflight = self._inflight.get(key)
        if inflight is not None:
            return await asyncio.shield(inflight)

        task = asyncio.get_running_loop().create_task(
            self._generate_safely(source_path, cache_path, width, output_format)
        )
        self._inflight[key] = task
        task.add_done_callback(lambda _: self._forget_inflight(key, task))
        return await asyncio.shield(task)

    # ── 内部 ────────────────────────────────────────────────────────

    def _cache_path(
        self,
        real_source: str,
        width: int,
        mtime_ms: float,
        output_format: _ImageOutputFormat,
    ) -> Path:
        """缓存键（见模块头「缓存」）：路径 + 宽 + mtime + 格式 + 策略版本。"""
        cache_key = ":".join(
            [
                os.path.normcase(real_source),
                f"w{width}",
                number_to_text(mtime_ms),
                output_format.pillow_format,
                IMAGE_THUMBNAIL_STRATEGY_VERSION,
            ]
        )
        return self.cache_dir / f"{_encode_digest(cache_key)}{output_format.suffix}"

    async def _has_usable_cache(self, cache_path: Path) -> bool:
        """命中判据：文件在且**非零字节**（半截文件当没命中，重新生成）。"""
        try:
            return (await asyncio.to_thread(os.stat, cache_path)).st_size > 0
        except OSError:
            return False

    async def _generate_safely(
        self,
        source_path: str,
        cache_path: Path,
        width: int,
        output_format: _ImageOutputFormat,
    ) -> Path | None:
        """把 Pillow 的同步解码/缩放/编码挪进线程；失败回 `None` 并留 warning。"""
        try:
            return await asyncio.to_thread(
                self._generate, source_path, cache_path, width, output_format
            )
        except Exception as error:  # noqa: BLE001 —— 缩略图侧失败一律回退原图
            # Why 裸 catch：Pillow 会从原生解码栈抛各种 OSError/ValueError；四条
            # “取文件”路由不该因为一张坏图整体 5xx。异常必须留痕（下面这条 warning）。
            logger.warning(
                "image thumbnail generation failed for %s: %s",
                source_path,
                error,
                exc_info=True,
            )
            return None

    def _generate(
        self,
        source_path: str,
        cache_path: Path,
        width: int,
        output_format: _ImageOutputFormat,
    ) -> Path | None:
        """同步生成：打开 → 纠 EXIF 方向 → 只缩不放 → 原子替换。"""
        temp_path = cache_path.with_name(
            f".{cache_path.name}.tmp-{uuid.uuid4().hex[:8]}"
        )
        try:
            with Image.open(source_path) as opened:
                # 手机照片常带 EXIF Orientation；不转正会让缩略图横躺（sharp 默认转）。
                transposed = ImageOps.exif_transpose(opened)
                image = transposed if transposed is not None else opened
                source_width, source_height = image.size
                if source_width <= width:
                    # 只缩不放：源图已经够小，回 None 让路由发原字节（不重编码）。
                    return None

                target_height = max(
                    1, js_round(source_height * width / source_width)
                )
                resized = image.resize(
                    (width, target_height), Image.Resampling.LANCZOS
                )
                self._save(resized, temp_path, output_format)
            os.replace(temp_path, cache_path)
            return cache_path
        except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError) as error:
            logger.warning(
                "image thumbnail decode failed for %s: %s", source_path, error
            )
            return None
        finally:
            # Why 无条件清理：成功时 temp_path 已被 replace 移走（不存在）；
            # 失败/提前 return 时会留下半截临时文件，必须删掉。
            try:
                temp_path.unlink()
            except OSError:
                pass

    def _save(
        self,
        image: Image.Image,
        target_path: Path,
        output_format: _ImageOutputFormat,
    ) -> None:
        """按输出格式编码；JPEG 不支持透明通道，先转 RGB。"""
        if output_format.pillow_format == "JPEG":
            if image.mode not in ("RGB", "L"):
                image = image.convert("RGB")
            image.save(
                target_path,
                format="JPEG",
                quality=IMAGE_THUMBNAIL_JPEG_QUALITY,
                optimize=True,
            )
            return
        if output_format.pillow_format == "PNG":
            image.save(target_path, format="PNG", optimize=True)
            return
        if image.mode not in ("RGB", "RGBA"):
            image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
        image.save(
            target_path,
            format="WEBP",
            quality=IMAGE_THUMBNAIL_WEBP_QUALITY,
            method=IMAGE_THUMBNAIL_WEBP_METHOD,
        )

    def _forget_inflight(
        self, key: str, task: asyncio.Task[Path | None]
    ) -> None:
        """去重表清理；顺手读一次异常，免得 GC 打 “Task exception was never retrieved”。"""
        self._inflight.pop(key, None)
        if not task.cancelled():
            task.exception()


# ── 一个缓存目录一个实例 ────────────────────────────────────────────


_SERVICES: dict[str, ImageThumbnail] = {}


def get_image_thumbnail_service(cache_dir: str | Path) -> ImageThumbnail:
    """按缓存目录取（必要时建）那**唯一**一个服务实例。

    Why 不是每个请求建一个：并发去重表要跨请求存在，否则同一张图会被多张卡片
    同时解码/编码（CPU 翻倍，且多个 Pillow 作业会互相挤内存）。
    """
    key = os.path.realpath(str(cache_dir))
    service = _SERVICES.get(key)
    if service is None:
        service = ImageThumbnail(Path(key))
        _SERVICES[key] = service
    return service


__all__: list[str] = [
    "IMAGE_THUMBNAIL_STRATEGY_VERSION",
    "ImageThumbnail",
    "MAX_IMAGE_THUMBNAIL_WIDTH",
    "MIN_IMAGE_THUMBNAIL_WIDTH",
    "get_image_thumbnail_service",
    "local_image_thumbnail_dir",
    "parse_image_thumbnail_width",
    "workspace_thumbnail_dir",
]
