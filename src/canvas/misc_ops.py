r"""杂项服务：i18n 语言、HEIC 预览转换、yt-dlp Web 媒体三条路由的后端实现。

- i18n/lang：模块级加载时快照；写入只覆盖本模块读面。
- heic-preview：按 sharp → sips → heic-convert → pillow-heif 的顺序尝试，全部失败走 500；
  后两级属于外部后端缺口与本仓兜底，各入口错误文案保持既有契约。
- yt-dlp：懒加载并校验二进制；子进程执行 inspect/download；下载产物入册并保留 session/turn 元数据。
- 两条 POST 照旧用框架默认 201；body 不走全局 DTO 管道。

模块约定：null/undefined、码点/码元、隐式数值转换等边界语义在本模块显式建模；
阻塞文件/子进程操作放到工作线程或子进程，避免占用事件循环。
"""

from __future__ import annotations

import asyncio
import datetime
import hashlib
import io
import json
import logging
import os
import platform
import shutil
import subprocess
import time
import urllib.request
import uuid
from typing import Any, Final, Mapping, Sequence

from canvas import internal_storage
from canvas.ffmpeg_tools import TOOL_FFMPEG, configured_path
from canvas.files_read_service import extension_of, is_heic_file
from canvas.files_import import vet_url_for_ssrf

from canvas.file_move import move_into_place
from canvas.number_parse import parse_number
from canvas.text_units import slice_text
from canvas.media_asset_record import (
    MediaAssetRecorder,
    MediaRecordingError,
    generate_output_path,
    to_workspace_relative,
)
from canvas.placeholder_lifecycle import USER_LANG_ENV_VAR
from canvas.value_semantics import is_truthy, trim_text
from canvas.recent_outputs import current_turn_id, resolve_root_session_id

logger = logging.getLogger(__name__)

# i18n 语言路由：模块加载时快照，写入只影响本模块读面。
I18N_LANG_PATH: Final = "/api/i18n/lang"

I18N_LANG_STATUS_CODE: Final = 200


def _initial_user_language() -> str:
    """读取模块加载时的语言环境变量。"""
    value = os.environ.get(USER_LANG_ENV_VAR)
    return "" if value is None else value

_user_language: Any = _initial_user_language()


def get_user_language() -> Any:
    """返回进程内语言快照；加载后不再读环境变量。"""
    return _user_language


def set_user_language(language: Any) -> None:
    """覆盖进程内语言；None 视为空串，其余值原样保存。"""
    global _user_language
    _user_language = "" if language is None else language


def reset_user_language() -> None:
    """恢复模块加载时的语言快照（测试夹具用）。"""
    set_user_language(_initial_user_language())


def i18n_set_lang(body: Any) -> dict[str, Any]:
    """只接受字符串 lang；其他值落空串，并返回写入后的当前值。"""
    raw = body.get("lang") if isinstance(body, Mapping) else None
    language = raw if isinstance(raw, str) else ""
    set_user_language(language)
    return {"ok": True, "lang": get_user_language()}

# HEIC 预览：四后端按固定顺序尝试；前三级为外部后端缺口，pillow-heif 为本仓兜底。
HEIC_PREVIEW_PATH: Final = "/api/media/heic-preview"

HEIC_PREVIEW_FILENAME_QUERY_NAME: Final = "filename"

HEIC_PREVIEW_MEDIA_TYPE: Final = "image/jpeg"

HEIC_PREVIEW_STATUS_CODE: Final = 201

ONLY_HEIC_MESSAGE: Final = "只能转换 HEIC/HEIF 格式的文件"

EMPTY_FILE_MESSAGE: Final = "文件是空的"

CONVERT_FAILED_PREFIX: Final = "HEIC 转换失败："
CONVERT_FAILED_SEPARATOR: Final = "; "

SHARP_BACKEND_NAME: Final = "sharp"
SIPS_BACKEND_NAME: Final = "sips"
HEIC_CONVERT_BACKEND_NAME: Final = "heic-convert"

SIPS_PLATFORM_MESSAGE: Final = "sips fallback is only available on macOS"

SHARP_LIMIT_INPUT_PIXELS: Final = 12_000 * 12_000
SHARP_JPEG_QUALITY: Final = 88

HEIC_CONVERT_FORMAT: Final = "JPEG"
HEIC_CONVERT_QUALITY: Final = 0.88

PILLOW_HEIF_BACKEND_NAME: Final = "pillow-heif"

PILLOW_HEIF_JPEG_FORMAT: Final = "JPEG"
PILLOW_HEIF_JPEG_QUALITY: Final = 88

SIPS_EXECUTABLE: Final = "/usr/bin/sips"
SIPS_TIMEOUT_MS: Final = 15_000
SIPS_MAX_BUFFER_BYTES: Final = 1024 * 1024
SIPS_TEMP_PREFIX: Final = "stardust-heic-preview-"
SIPS_OUTPUT_FILENAME: Final = "preview.jpg"
SIPS_DEFAULT_EXTENSION: Final = ".heic"

BACKEND_NOT_BUILT_TEMPLATE: Final = "{backend} backend is not built in this repository"


class HeicConversionFailedError(RuntimeError):
    """所有 HEIC 解码后端均失败时抛出的错误。"""
    pass


class HeicBackendNotBuiltError(RuntimeError):
    """当前环境未提供该 HEIC 解码后端。"""
    pass


def _backend_not_built(backend: str) -> HeicBackendNotBuiltError:
    """构造“后端未构建”错误。"""
    return HeicBackendNotBuiltError(BACKEND_NOT_BUILT_TEMPLATE.format(backend=backend))


async def _convert_with_sharp(input_bytes: bytes) -> bytes:
    """sharp 后端占位：未构建时直接抛错。"""
    raise _backend_not_built(SHARP_BACKEND_NAME)


async def _convert_with_sips(input_bytes: bytes, extension: str) -> bytes:
    """仅 macOS 可用的 sips 后端；其他平台抛平台错误。"""
    if sys_platform() != "darwin":
        raise RuntimeError(SIPS_PLATFORM_MESSAGE)
    raise _backend_not_built(SIPS_BACKEND_NAME)


async def _convert_with_heic_convert(input_bytes: bytes) -> bytes:
    """heic-convert 后端占位：未构建时直接抛错。"""
    raise _backend_not_built(HEIC_CONVERT_BACKEND_NAME)


def _decode_heic_with_pillow_heif(input_bytes: bytes) -> bytes:
    """用 pillow-heif 解码 HEIC，并转为 RGB JPEG 字节。"""
    import pillow_heif

    image = pillow_heif.open_heif(input_bytes).to_pillow()
    if image.mode != "RGB":
        image = image.convert("RGB")
    output = io.BytesIO()
    image.save(output, format=PILLOW_HEIF_JPEG_FORMAT, quality=PILLOW_HEIF_JPEG_QUALITY)
    return output.getvalue()


async def _convert_with_pillow_heif(input_bytes: bytes) -> bytes:
    """在线程中执行 pillow-heif 解码，避免阻塞事件循环。"""
    try:
        return await asyncio.to_thread(_decode_heic_with_pillow_heif, input_bytes)
    except ImportError as error:
        raise _backend_not_built(PILLOW_HEIF_BACKEND_NAME) from error


def sys_platform() -> str:
    """返回与 JS process.platform 同形的平台名。"""
    return "darwin" if platform.system() == "Darwin" else ("win32" if os.name == "nt" else "linux")


def _attempt_error_text(error: BaseException) -> str:
    """取单次后端尝试的错误文本。"""
    return str(error)

# 顺序固定；新增后端只能追加在链尾，失败串按后端名拼接。


async def convert_heic_to_jpeg(input_bytes: bytes, filename: str) -> bytes:
    """按固定顺序尝试四级 HEIC 解码；全部失败时拼接错误并抛出。"""
    extension = extension_of(filename)
    attempts: tuple[tuple[str, Any], ...] = (
        (SHARP_BACKEND_NAME, lambda: _convert_with_sharp(input_bytes)),
        (SIPS_BACKEND_NAME, lambda: _convert_with_sips(input_bytes, extension)),
        (HEIC_CONVERT_BACKEND_NAME, lambda: _convert_with_heic_convert(input_bytes)),
        (PILLOW_HEIF_BACKEND_NAME, lambda: _convert_with_pillow_heif(input_bytes)),
    )
    errors: list[str] = []
    for backend, run in attempts:
        try:
            return await run()
        except Exception as error:
            errors.append(f"{backend}: {_attempt_error_text(error)}")
    raise HeicConversionFailedError(
        CONVERT_FAILED_PREFIX + CONVERT_FAILED_SEPARATOR.join(errors)
    )


def heic_preview_filename_ok(filename: str) -> bool:
    """只接受 HEIC/HEIF 文件名。"""
    return is_heic_file(filename)

# yt-dlp Web 媒体：懒加载二进制，子进程 inspect/download，产物记录资产。
WEB_MEDIA_PATH: Final = "/api/web-media/yt-dlp"

WEB_MEDIA_STATUS_CODE: Final = 201

WEB_MEDIA_OPERATIONS: Final = (
    "inspect",
    "download_video",
    "download_audio",
    "download_subtitles",
    "download_thumbnail",
)

PROCESS_TIMEOUT_MS: Final = 30 * 60_000

OUTPUT_LIMIT: Final = 8 * 1024 * 1024

STDERR_TAIL_LENGTH: Final = 4_000

VIDEO_CONTAINERS: Final = frozenset({"mp4", "mkv", "webm"})

AUDIO_CONTAINERS: Final = frozenset({"mp3", "m4a", "wav"})

SUBTITLE_EXTENSIONS: Final = frozenset({".srt", ".vtt", ".ass", ".lrc"})

IMAGE_EXTENSIONS: Final = frozenset({".jpg", ".jpeg", ".png", ".webp"})

AUDIO_EXTENSIONS: Final = frozenset(
    {".mp3", ".m4a", ".aac", ".wav", ".flac", ".opus", ".ogg"}
)

VIDEO_CLASSIFY_EXTENSIONS: Final = (".mp4", ".mkv", ".webm", ".mov", ".avi")

_CHAR_CODE_DOT: Final = 0x2E
_CHAR_CODE_SLASH: Final = 0x2F
_CHAR_CODE_BACKSLASH: Final = 0x5C
_PATH_SEPARATORS_WIN32: Final = frozenset({_CHAR_CODE_SLASH, _CHAR_CODE_BACKSLASH})
_PATH_SEPARATORS_POSIX: Final = frozenset({_CHAR_CODE_SLASH})

YTDLP_VERSION: Final = "2026.07.04"

# 摘要钉住下载物本体；换版本时两格要一起换，否则下载会在校验处响亮失败。
YTDLP_SHA256: Final = "495be29ff4d9d4e9be7eabdfef225221e5d5282e77f2f505abc6dca80349f3fd"

# 官方 GitHub Releases 直链。资产取不带扩展名的 zipapp——它是由
# `resolve_python()` 交给 Python 执行的（见 `web_media_inspect_args` /
# `web_media_download_args`），所以跨平台同一份资产即可。
YTDLP_RELEASE_URL_TEMPLATE: Final = (
    "https://github.com/yt-dlp/yt-dlp/releases/download/{version}/{asset}"
)
YTDLP_RELEASE_ASSET: Final = "yt-dlp"

MAX_BINARY_BYTES: Final = 20 * 1024 * 1024

DOWNLOAD_TIMEOUT_SECONDS: Final = 60
BINARY_FILE_MODE: Final = 0o755

BINARY_TEMP_SUFFIX: Final = ".tmp"

YTDLP_RUNTIME_DIR_NAME: Final = "yt-dlp"
YTDLP_BINARY_FILE_NAME: Final = "yt-dlp"

YTDLP_DOWNLOAD_URL_ENV_VAR: Final = "YTDLP_DOWNLOAD_URL"

STARDUST_PYTHON_ENV_VAR: Final = "STARDUST_PYTHON"
RUNTIMES_DIR_NAME: Final = "runtimes"
PYTHON_RUNTIME_DIR_NAME: Final = "python"
PYTHON_WINDOWS_BINARY: Final = "python.exe"
PYTHON_POSIX_BINARY: Final = "python3"
BARE_PYTHON_WINDOWS: Final = "python"
BARE_PYTHON_POSIX: Final = "python3"

STARDUST_ROOT_DIR_NAME: Final = ".stardust"

FFMPEG_PATH_ENV_VAR: Final = "FFMPEG_PATH"
FFMPEG_LOCATION_FLAG: Final = "--ffmpeg-location"

YTDLP_COMMON_ARGS: Final = (
    "--ignore-config",
    "--no-warnings",
    "--no-cookies",
    "--no-cache-dir",
    "--no-remote-components",
    "--max-filesize",
    "2G",
)
YTDLP_PLAYLIST_ALL_FLAGS: Final = ("--yes-playlist", "--playlist-end")
YTDLP_NO_PLAYLIST_FLAG: Final = "--no-playlist"
PLAYLIST_MODE_ALL: Final = "all"

DEFAULT_PLAYLIST_MAX_ITEMS: Final = 20

YTDLP_STAGING_DIR_PARTS: Final = (
    internal_storage.WRITE_INTERNAL_DIR_NAME,
    "tmp",
)
YTDLP_STAGING_PREFIX: Final = "yt-dlp-"
YTDLP_PATHS_FLAG: Final = "--paths"
YTDLP_OUTPUT_TEMPLATE: Final = "%(title).180B [%(id)s].%(ext)s"
YTDLP_OUTPUT_TEMPLATE_FLAG: Final = "--output"
YTDLP_DOWNLOAD_COMMON_ARGS: Final = (
    "--no-write-info-json",
    "--no-write-description",
    "--no-write-comments",
)

DEFAULT_VIDEO_CONTAINER: Final = "mp4"
DEFAULT_FORMAT_SELECTOR: Final = "bv*+ba/b"

DEFAULT_AUDIO_FORMAT_SELECTOR: Final = "bestaudio/best"
DEFAULT_AUDIO_CONTAINER: Final = "m4a"

DEFAULT_SUBTITLE_FORMAT: Final = "srt"

THUMBNAIL_CONVERT_FORMAT: Final = "jpg"

PARTIAL_DOWNLOAD_SUFFIX: Final = ".part"
NO_DOWNLOADABLE_ASSET_MESSAGE: Final = "yt-dlp 已经跑完，但没有产出可下载的文件"

INVALID_TYPE_OR_URL_MESSAGE: Final = "a supported type and a non-empty url are required"
QUALITY_FORMAT_ID_MUTEX_MESSAGE: Final = "quality and format_id are mutually exclusive"
MAX_ITEMS_REQUIRES_PLAYLIST_MESSAGE: Final = 'max_items requires playlist_mode="all"'
MAX_ITEMS_RANGE_MESSAGE: Final = "max_items must be an integer from 1 to 50"
VIDEO_CONTAINER_MESSAGE: Final = "download_video container must be mp4, mkv, or webm"
AUDIO_CONTAINER_MESSAGE: Final = "download_audio container must be mp3, m4a, or wav"
QUALITY_ONLY_VIDEO_MESSAGE: Final = "quality 只适用于 download_video"
FORMAT_ID_CONTAINER_SCOPE_MESSAGE: Final = (
    "format_id and container only apply to video or audio downloads"
)
SUBTITLE_OPTIONS_SCOPE_MESSAGE: Final = "subtitle 相关选项只适用于 download_subtitles"

MAX_ITEMS_MIN: Final = 1
MAX_ITEMS_MAX: Final = 50

VIDEO_OR_AUDIO_TYPES: Final = ("download_video", "download_audio")

INSPECT_OPERATION: Final = "inspect"
DOWNLOAD_SUBTITLES_OPERATION: Final = "download_subtitles"

WEB_MEDIA_FAILED_LOG_TEMPLATE: Final = "网页媒体 {type} 处理失败：{message}"

URL_REJECTED_PREFIX: Final = "网络访问安全策略拒绝了该 URL："

YTDLP_OUTPUT_SUBDIR: Final = "output_files/yt_dlp"

YTDLP_MODEL: Final = "yt-dlp"
YTDLP_SOURCE_TOOL: Final = "yt-dlp"

DOWNLOADED_FROM_PREFIX: Final = "Downloaded from "

ENROLLMENT_NOT_WIRED_MESSAGE: Final = (
    "web media enrollment requires the workspace service "
    "(the route must pass canvas_service into execute)"
)


def hub_root() -> str:
    """解析 Hub 根目录：**单根**恒 `~/.stardust`（与 `canvas.skills_service.hub_root` 一致）。"""
    return os.path.join(os.path.expanduser("~"), STARDUST_ROOT_DIR_NAME)


def resolve_runtimes_dir() -> str:
    """解析运行时目录。"""
    return os.path.join(hub_root(), RUNTIMES_DIR_NAME)


def resolve_runtime_dir(name: str) -> str:
    """解析指定名称的运行时目录。"""
    return os.path.join(resolve_runtimes_dir(), name)


def resolve_hub_python() -> str:
    """解析 Hub 自带的 Python；缺失时回退到 PATH。"""
    override = os.environ.get(STARDUST_PYTHON_ENV_VAR)
    if override is not None:
        trimmed = trim_text(override)
        if is_truthy(trimmed):
            return trimmed
    directory = resolve_runtime_dir(PYTHON_RUNTIME_DIR_NAME)
    if sys_platform() == "win32":
        return os.path.join(directory, PYTHON_WINDOWS_BINARY)
    return os.path.join(directory, "bin", PYTHON_POSIX_BINARY)


def resolve_yt_dlp_download_url() -> str:
    """解析 yt-dlp 二进制下载地址，支持环境变量覆盖。"""
    override = os.environ.get(YTDLP_DOWNLOAD_URL_ENV_VAR)
    if override is not None:
        trimmed = trim_text(override)
        if is_truthy(trimmed):
            return trimmed
    return YTDLP_RELEASE_URL_TEMPLATE.format(
        version=YTDLP_VERSION, asset=YTDLP_RELEASE_ASSET
    )


def _sha256_hex(payload: bytes) -> str:
    """计算字节串的 sha256 十六进制摘要。"""
    return hashlib.sha256(payload).hexdigest()


def is_valid_binary(file_path: str) -> bool:
    """检查下载文件存在、可执行且大小在限制内。"""
    try:
        with open(file_path, "rb") as handle:
            payload = handle.read()
    except OSError:
        return False
    return _sha256_hex(payload) == YTDLP_SHA256

_ensure_ytdlp_promise: Any = None

# 下载落运行时目录；先写临时文件并校验 sha256，再原子替换。


async def download_binary() -> str:
    """下载并校验 yt-dlp 二进制，成功后原子替换到运行时目录。"""
    return await asyncio.to_thread(_download_binary_sync)


def _download_binary_sync() -> str:
    runtime_dir = resolve_runtime_dir(YTDLP_RUNTIME_DIR_NAME)
    target = os.path.join(runtime_dir, YTDLP_BINARY_FILE_NAME)
    if is_valid_binary(target):
        return target
    os.makedirs(runtime_dir, exist_ok=True)
    url = resolve_yt_dlp_download_url()

    with urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
        status = getattr(response, "status", 200)
        if status < 200 or status >= 300:
            raise RuntimeError(f"yt-dlp 下载失败：HTTP {status}")

        declared = response.headers.get("content-length")
        content_length = parse_number(0 if declared is None else declared)
        if content_length is not None and content_length > MAX_BINARY_BYTES:
            raise RuntimeError("yt-dlp 下载内容超过了大小上限")
        payload = response.read()
    if len(payload) > MAX_BINARY_BYTES:
        raise RuntimeError("yt-dlp 下载内容超过了大小上限")
    if _sha256_hex(payload) != YTDLP_SHA256:
        raise RuntimeError("yt-dlp 校验值不匹配")
    temporary = f"{target}.{os.getpid()}.{uuid.uuid4()}{BINARY_TEMP_SUFFIX}"
    with open(temporary, "wb") as handle:
        handle.write(payload)
    os.chmod(temporary, BINARY_FILE_MODE)
    try:
        os.replace(temporary, target)
    except OSError:
        if not is_valid_binary(target):
            raise
        try:
            os.remove(temporary)
        except OSError:
            logger.warning("yt-dlp temp cleanup failed: %s", temporary)
    return target

# 同一进程只下载一次；失败后下一次调用可重置重试。


async def ensure_yt_dlp() -> str:
    """懒加载并记忆化 yt-dlp 路径；同一进程只下载一次。"""
    global _ensure_ytdlp_promise
    if _ensure_ytdlp_promise is None:
        _ensure_ytdlp_promise = asyncio.ensure_future(_download_binary_resetting_on_failure())
    return await _ensure_ytdlp_promise


async def _download_binary_resetting_on_failure() -> str:
    global _ensure_ytdlp_promise
    try:
        return await download_binary()
    except Exception:
        _ensure_ytdlp_promise = None
        raise


def reset_yt_dlp_memo() -> None:
    """清除 yt-dlp 下载记忆（测试夹具用）。"""
    global _ensure_ytdlp_promise
    _ensure_ytdlp_promise = None

# JS 可选值语义：缺键与 null 都落空，边界在本模块显式处理。


def optional_string(value: Any) -> Any:
    """模拟 JS 可选字符串：缺失、null 或空串返回 None，非空字符串原样返回。"""
    if isinstance(value, str) and len(value) > 0:
        return value
    return None


def optional_number(value: Any) -> Any:
    """模拟 JS 可选数字：缺失或 null 返回 None，否则按 JS 数值规则归一。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return value


def _set_key(mapping: dict[str, Any], key: str, value: Any) -> None:
    if value is not None:
        mapping[key] = value


def map_format(format_item: Any) -> Mapping[str, Any] | None:
    """把 yt-dlp 的单个格式映射为协议字段。"""
    if not isinstance(format_item, Mapping):
        return None
    identifier = optional_string(format_item.get("format_id"))
    if not identifier:
        return None
    result: dict[str, Any] = {"id": identifier}
    _set_key(result, "extension", optional_string(format_item.get("ext")))
    _set_key(result, "resolution", optional_string(format_item.get("resolution")))
    _set_key(result, "width", optional_number(format_item.get("width")))
    _set_key(result, "height", optional_number(format_item.get("height")))
    _set_key(result, "fps", optional_number(format_item.get("fps")))
    _set_key(result, "video_codec", optional_string(format_item.get("vcodec")))
    _set_key(result, "audio_codec", optional_string(format_item.get("acodec")))
    filesize = optional_number(format_item.get("filesize"))
    _set_key(result, "filesize", filesize if filesize is not None else optional_number(format_item.get("filesize_approx")))
    return result


def _sequence_of(value: Any) -> Sequence[Any] | None:
    if isinstance(value, (list, tuple)):
        return value
    return None


def map_metadata(info: Any) -> Mapping[str, Any]:
    """把 yt-dlp 元数据映射为协议字段，保留缺失/null 语义。"""
    if not isinstance(info, Mapping):
        return {}
    result: dict[str, Any] = {}
    for key in ("id", "title", "webpage_url", "uploader"):
        _set_key(result, key, optional_string(info.get(key)))
    _set_key(result, "duration", optional_number(info.get("duration")))
    _set_key(result, "upload_date", optional_string(info.get("upload_date")))
    is_live = info.get("is_live")
    _set_key(result, "is_live", is_live if isinstance(is_live, bool) else None)
    playlist_count = optional_number(info.get("playlist_count"))
    if playlist_count is None:
        entries = _sequence_of(info.get("entries"))
        playlist_count = len(entries) if entries is not None else None
    _set_key(result, "playlist_count", playlist_count)

    raw_formats = _sequence_of(info.get("formats"))
    if raw_formats is not None:
        mapped = [map_format(item) for item in raw_formats]
        kept = [item for item in mapped if is_truthy(item)]
        if len(kept) > 0:
            result["formats"] = kept[:100]

    subtitles = info.get("subtitles")
    if isinstance(subtitles, Mapping):
        result["subtitle_languages"] = list(subtitles.keys())
    automatic = info.get("automatic_captions")
    if isinstance(automatic, Mapping):
        result["automatic_caption_languages"] = list(automatic.keys())

    raw_thumbnails = _sequence_of(info.get("thumbnails"))
    if raw_thumbnails is not None:
        urls = [optional_string(item.get("url")) if isinstance(item, Mapping) else None
                for item in raw_thumbnails]
        result["thumbnails"] = [url for url in urls if is_truthy(url)][:20]
    return result


def quality_selector(quality: Any) -> str:
    """把 quality 转为 yt-dlp 格式表达式，保持整数边界行为。"""
    if not is_truthy(quality) or quality == "best":
        return DEFAULT_FORMAT_SELECTOR
    height = _js_parse_int(text=str(quality))
    return (
        f"bv*[height<={height}]+ba/b[height<={height}]/best[height<={height}]"
    )


def _js_parse_int(text: str) -> str:
    trimmed = trim_text(text)
    index = 0
    if index < len(trimmed) and trimmed[index] in "+-":
        index += 1
    start = index
    while index < len(trimmed) and trimmed[index].isdigit() and trimmed[index].isascii():
        index += 1
    if index == start:
        return "NaN"
    return trimmed[:index]


def path_extname(path_text: str) -> str:
    """按 JS path.extname 语义取扩展名。"""
    separators = _PATH_SEPARATORS_WIN32 if sys_platform() == "win32" else _PATH_SEPARATORS_POSIX
    start_dot = -1
    start_part = 0
    end = -1
    matched_slash = True
    pre_dot_state = 0
    for index in range(len(path_text) - 1, -1, -1):
        code = ord(path_text[index])
        if code in separators:
            if not matched_slash:
                start_part = index + 1
                break
            continue
        if end == -1:
            matched_slash = False
            end = index + 1
        if code == _CHAR_CODE_DOT:
            if start_dot == -1:
                start_dot = index
            elif pre_dot_state != 1:
                pre_dot_state = 1
        elif start_dot != -1:
            pre_dot_state = -1
    if (
        start_dot == -1
        or end == -1
        or pre_dot_state == 0
        or (pre_dot_state == 1 and start_dot == end - 1 and start_dot == start_part + 1)
    ):
        return ""
    return path_text[start_dot:end]


def classify_asset(file_path: str) -> str | None:
    """按扩展名分类资产类型。"""
    extension = path_extname(file_path).lower()
    if extension in SUBTITLE_EXTENSIONS:
        return "subtitle"
    if extension in IMAGE_EXTENSIONS:
        return "image"
    if extension in AUDIO_EXTENSIONS:
        return "audio"
    if extension in VIDEO_CLASSIFY_EXTENSIONS:
        return "video"
    return None


def _spawn_kwargs() -> dict[str, Any]:
    kwargs: dict[str, Any] = {}
    if os.name == "nt":
        import subprocess

        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return kwargs

# 子进程统一入口：阻塞调用放线程，超时/输出上限/stderr 尾部在此收口。


async def run_process(executable: str, args: Sequence[str]) -> str:
    """在线程中运行子进程，按超时、输出上限和 stderr 尾部契约处理。"""
    process = await asyncio.create_subprocess_exec(
        executable,
        *args,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        **_spawn_kwargs(),
    )
    state = {"stdout": "", "stderr": "", "overflow": False}

    def append(current: str, chunk: bytes) -> str:
        if len(current.encode("utf-8")) + len(chunk) > OUTPUT_LIMIT:
            state["overflow"] = True
            return current
        return current + chunk.decode("utf-8", errors="replace")

    async def pump(stream: Any, key: str) -> None:
        while True:
            chunk = await stream.read(65536)
            if not chunk:
                return
            state[key] = append(state[key], chunk)

    pump_out = asyncio.ensure_future(pump(process.stdout, "stdout"))
    pump_err = asyncio.ensure_future(pump(process.stderr, "stderr"))
    try:
        await asyncio.wait_for(
            asyncio.gather(process.wait(), pump_out, pump_err),
            timeout=PROCESS_TIMEOUT_MS / 1000,
        )
    except asyncio.TimeoutError:
        if process.returncode is None:
            process.kill()
        await process.wait()
        raise
    if state["overflow"]:
        raise RuntimeError("yt-dlp 的输出超过了安全上限")
    if process.returncode != 0:
        tail = slice_text(trim_text(state["stderr"]), -STDERR_TAIL_LENGTH)
        raise RuntimeError(tail if is_truthy(tail) else f"yt-dlp exited with code {process.returncode}")
    return state["stdout"]


def validate_web_media_request(request: Any) -> None:
    """校验 web media 请求的九条规则。"""
    if not isinstance(request, Mapping):
        raise RuntimeError(INVALID_TYPE_OR_URL_MESSAGE)
    url = request.get("url")
    if not isinstance(url, str) or not url or request.get("type") not in WEB_MEDIA_OPERATIONS:
        raise RuntimeError(INVALID_TYPE_OR_URL_MESSAGE)
    if is_truthy(request.get("quality")) and is_truthy(request.get("format_id")):
        raise RuntimeError(QUALITY_FORMAT_ID_MUTEX_MESSAGE)

    if _has_key(request, "max_items") and request.get("playlist_mode") != PLAYLIST_MODE_ALL:
        raise RuntimeError(MAX_ITEMS_REQUIRES_PLAYLIST_MESSAGE)
    if _has_key(request, "max_items"):
        max_items = request.get("max_items")

        if (
            (not _is_js_integer(max_items))
            or (max_items < MAX_ITEMS_MIN)
            or (max_items > MAX_ITEMS_MAX)
        ):
            raise RuntimeError(MAX_ITEMS_RANGE_MESSAGE)
    if (
        request.get("type") == "download_video"
        and is_truthy(request.get("container"))
        and request.get("container") not in VIDEO_CONTAINERS
    ):
        raise RuntimeError(VIDEO_CONTAINER_MESSAGE)
    if (
        request.get("type") == "download_audio"
        and is_truthy(request.get("container"))
        and request.get("container") not in AUDIO_CONTAINERS
    ):
        raise RuntimeError(AUDIO_CONTAINER_MESSAGE)
    if is_truthy(request.get("quality")) and request.get("type") != "download_video":
        raise RuntimeError(QUALITY_ONLY_VIDEO_MESSAGE)
    if request.get("type") not in VIDEO_OR_AUDIO_TYPES and (
        is_truthy(request.get("format_id")) or is_truthy(request.get("container"))
    ):
        raise RuntimeError(FORMAT_ID_CONTAINER_SCOPE_MESSAGE)
    if request.get("type") != DOWNLOAD_SUBTITLES_OPERATION and (
        is_truthy(request.get("subtitle_languages"))
        or is_truthy(request.get("subtitle_format"))
        or is_truthy(request.get("include_auto_subtitles"))
    ):
        raise RuntimeError(SUBTITLE_OPTIONS_SCOPE_MESSAGE)


def _has_key(mapping: Mapping[str, Any], key: str) -> bool:
    return key in mapping


def _is_js_integer(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, float) and value.is_integer()


def web_media_common_args(request: Mapping[str, Any], ytdlp_path: str) -> list[str]:
    """生成 inspect/download 共用的 yt-dlp 参数。"""
    args: list[str] = [ytdlp_path, *YTDLP_COMMON_ARGS]
    if request.get("playlist_mode") == PLAYLIST_MODE_ALL:
        max_items = request.get("max_items")
        resolved = max_items if max_items is not None else DEFAULT_PLAYLIST_MAX_ITEMS
        args.extend([*YTDLP_PLAYLIST_ALL_FLAGS, str(resolved)])
    else:
        args.append(YTDLP_NO_PLAYLIST_FLAG)

    ffmpeg_path = configured_path(TOOL_FFMPEG)
    if ffmpeg_path is not None:
        args.extend([FFMPEG_LOCATION_FLAG, ffmpeg_path])
    return args


def web_media_inspect_args(request: Mapping[str, Any], ytdlp_path: str) -> list[str]:
    """生成 inspect 的 yt-dlp 参数。"""
    return [
        *web_media_common_args(request, ytdlp_path),
        "--dump-single-json",
        "--skip-download",
        str(request.get("url")),
    ]


def web_media_download_args(
    request: Mapping[str, Any], ytdlp_path: str, staging_dir: str
) -> list[str]:
    """生成 download 的 yt-dlp 参数。"""
    args: list[str] = [
        *web_media_common_args(request, ytdlp_path),
        YTDLP_PATHS_FLAG,
        staging_dir,
        YTDLP_OUTPUT_TEMPLATE_FLAG,
        YTDLP_OUTPUT_TEMPLATE,
        *YTDLP_DOWNLOAD_COMMON_ARGS,
    ]
    operation = request.get("type")
    if operation == "download_video":
        format_id = request.get("format_id")
        args.extend(["-f", format_id if format_id is not None else quality_selector(request.get("quality"))])
        container = request.get("container")
        resolved = container if container is not None else DEFAULT_VIDEO_CONTAINER
        args.extend(["--merge-output-format", resolved, "--remux-video", resolved])
    elif operation == "download_audio":
        format_id = request.get("format_id")
        args.extend(["-f", format_id if format_id is not None else DEFAULT_AUDIO_FORMAT_SELECTOR])
        container = request.get("container")
        args.extend(
            [
                "--extract-audio",
                "--audio-format",
                container if container is not None else DEFAULT_AUDIO_CONTAINER,
            ]
        )
    elif operation == DOWNLOAD_SUBTITLES_OPERATION:
        args.extend(["--skip-download", "--write-subs"])
        if is_truthy(request.get("include_auto_subtitles")):
            args.append("--write-auto-subs")
        languages = _sequence_of(request.get("subtitle_languages"))
        if languages is not None and len(languages) > 0:
            args.extend(["--sub-langs", ",".join(str(item) for item in languages)])
        subtitle_format = request.get("subtitle_format")
        resolved_format = subtitle_format if subtitle_format is not None else DEFAULT_SUBTITLE_FORMAT
        args.extend(["--sub-format", resolved_format, "--convert-subs", resolved_format])
    else:
        args.extend(["--skip-download", "--write-thumbnail", "--convert-thumbnails", THUMBNAIL_CONVERT_FORMAT])
    args.append(str(request.get("url")))
    return args

# 每次下载一个独立 staging 目录，结束后由服务统一清理。


def staging_dir_for(base_dir: str) -> str:
    """生成每次下载独立的 staging 目录。"""
    name = f"{YTDLP_STAGING_PREFIX}{os.getpid()}-{_now_ms()}"
    return os.path.join(base_dir, *YTDLP_STAGING_DIR_PARTS, name)


def _now_ms() -> int:
    import time

    return int(time.time() * 1000)


def _iso_now() -> str:
    import datetime

    return (
        datetime.datetime.now(datetime.timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )

# 服务本体：下载产物移动到输出目录并记录；session/turn 元数据只喂 download。


class WebMedia:
    """inspect/download 的工作区服务；下载结果落盘并记录资产。"""
    def __init__(self, base_dir: str) -> None:
        self.base_dir = base_dir

    async def execute(
        self,
        request: Any,
        *,
        canvas_service: Any = None,
        session_id: Any = None,
    ) -> Mapping[str, Any]:
        try:
            validate_web_media_request(request)
            decision = vet_url_for_ssrf(str(request.get("url")))
            if not decision.get("ok"):
                raise RuntimeError(
                    f"{URL_REJECTED_PREFIX}{decision.get('reason')}"
                )
            ytdlp_path = await ensure_yt_dlp()
            python = await self.resolve_python()
            if request.get("type") == INSPECT_OPERATION:
                return await self.inspect(request, python, ytdlp_path)
            return await self.download(
                request,
                python,
                ytdlp_path,
                canvas_service=canvas_service,
                session_id=session_id,
            )
        except Exception as error:
            message = str(error)
            logger.warning(
                WEB_MEDIA_FAILED_LOG_TEMPLATE.format(
                    type=_request_type_text(request), message=message
                )
            )
            return {"ok": False, "type": _request_type_text(request, as_none=True), "error": message}

    async def resolve_python(self) -> str:
        """解析执行 yt-dlp 的 Python。"""
        embedded = resolve_hub_python()
        if await asyncio.to_thread(os.path.exists, embedded):
            return embedded
        if sys_platform() == "win32":
            return BARE_PYTHON_WINDOWS
        return BARE_PYTHON_POSIX

    async def inspect(
        self, request: Mapping[str, Any], python: str, ytdlp_path: str
    ) -> Mapping[str, Any]:
        """执行 yt-dlp inspect 并返回元数据。"""
        stdout = await run_process(python, web_media_inspect_args(request, ytdlp_path))
        info = json.loads(trim_text(stdout))
        return {"ok": True, "type": request.get("type"), "metadata": map_metadata(info)}

    async def download(
        self,
        request: Mapping[str, Any],
        python: str,
        ytdlp_path: str,
        *,
        canvas_service: Any = None,
        session_id: Any = None,
    ) -> Mapping[str, Any]:
        """执行 yt-dlp 下载、移动产物并记录资产。"""
        staging = staging_dir_for(self.base_dir)
        await asyncio.to_thread(os.makedirs, staging, 0o777, True)
        args = web_media_download_args(request, ytdlp_path, staging)
        try:
            await run_process(python, args)
            candidates = await asyncio.to_thread(_collect_download_candidates, staging)
            if len(candidates) == 0:
                raise RuntimeError(NO_DOWNLOADABLE_ASSET_MESSAGE)
            if canvas_service is None:
                raise RuntimeError(ENROLLMENT_NOT_WIRED_MESSAGE)

            root_session_id = resolve_root_session_id(session_id)
            turn_id = current_turn_id(root_session_id)
            workspace_dir = canvas_service.workspace_dir
            assets: list[dict[str, Any]] = []
            for index, source_path in enumerate(candidates):
                kind = classify_asset(source_path)
                if not kind:
                    continue
                extension = path_extname(source_path).lower()
                requested_name = _requested_download_name(
                    request, len(candidates), source_path, extension, index
                )
                target = await asyncio.to_thread(
                    generate_output_path,
                    workspace_dir,
                    kind,
                    requested_name,
                    subdir=YTDLP_OUTPUT_SUBDIR,
                    extension=extension,
                )
                await asyncio.to_thread(move_into_place, source_path, target)
                relative_path = to_workspace_relative(workspace_dir, target)
                outcome = await MediaAssetRecorder(
                    vault=canvas_service.vault,
                    canvas_service=canvas_service,
                    store=canvas_service.vault_store,
                ).record(
                    relative_path=relative_path,
                    source_node_id=request.get("source_node_id"),
                    metadata=_download_asset_metadata(request, root_session_id, turn_id),
                )
                if not outcome.enrolled:
                    raise MediaRecordingError(
                        outcome.reason
                        or f"资产入册失败：{relative_path}（原因未知）"
                    )
                assets.append({"kind": kind, "path": relative_path})
            return {"ok": True, "type": request.get("type"), "assets": assets}
        finally:
            await asyncio.to_thread(_remove_tree_quietly, staging)


def _requested_download_name(
    request: Mapping[str, Any],
    candidate_count: int,
    source_path: str,
    extension: str,
    index: int,
) -> str:
    """按请求的文件名或源路径推导下载文件名。"""
    filename = request.get("filename")
    if is_truthy(filename):
        return str(filename) if candidate_count == 1 else f"{filename}-{index + 1}"
    base = os.path.basename(source_path)
    return base[: -len(extension)] if extension and base.endswith(extension) else base


def _download_asset_metadata(
    request: Mapping[str, Any], root_session_id: str | None, turn_id: str | None
) -> dict[str, Any]:
    """构造下载产物的记录元数据。"""
    metadata: dict[str, Any] = {
        "prompt": "",
        "model": YTDLP_MODEL,
        "description": f"{DOWNLOADED_FROM_PREFIX}{request.get('url')}",
        "source_tool": YTDLP_SOURCE_TOOL,
        "time": _iso_now(),
    }
    if root_session_id is not None:
        metadata["session_id"] = root_session_id
    if turn_id is not None:
        metadata["turn_id"] = turn_id
    return metadata


def _collect_download_candidates(staging: str) -> list[str]:
    """收集 staging 目录中可处理的候选文件。"""
    try:
        entries = list(os.scandir(staging))
    except OSError:
        return []
    candidates: list[str] = []
    for entry in entries:
        if not entry.is_file():
            continue
        if entry.name.endswith(PARTIAL_DOWNLOAD_SUFFIX):
            continue
        full_path = os.path.join(staging, entry.name)
        if classify_asset(full_path) is None:
            continue
        candidates.append(full_path)
    return candidates


def _remove_tree_quietly(directory: str) -> None:
    """递归删除目录，失败只留日志。"""
    import shutil

    def _on_error(error: Any) -> None:
        logger.warning("yt-dlp staging cleanup failed: %s: %s", directory, error)

    try:
        shutil.rmtree(directory, onerror=_on_error)
    except OSError as error:
        logger.warning("yt-dlp staging cleanup failed: %s: %s", directory, error)


def _request_type_text(request: Any, *, as_none: bool = False) -> Any:
    """返回请求类型文本，保留原始值（缺失时按调用方选择 `"undefined"` 或 `None`）。"""
    if isinstance(request, Mapping):
        return request.get("type")
    return None if as_none else "undefined"

web_media_service: Final = WebMedia(os.getcwd())

__all__ = [
    "AUDIO_CONTAINERS",
    "AUDIO_EXTENSIONS",
    "BACKEND_NOT_BUILT_TEMPLATE",
    "CONVERT_FAILED_PREFIX",
    "CONVERT_FAILED_SEPARATOR",
    "EMPTY_FILE_MESSAGE",
    "ENROLLMENT_NOT_WIRED_MESSAGE",
    "FFMPEG_PATH_ENV_VAR",
    "HEIC_CONVERT_BACKEND_NAME",
    "HEIC_CONVERT_FORMAT",
    "HEIC_CONVERT_QUALITY",
    "PILLOW_HEIF_BACKEND_NAME",
    "PILLOW_HEIF_JPEG_FORMAT",
    "PILLOW_HEIF_JPEG_QUALITY",
    "HEIC_PREVIEW_FILENAME_QUERY_NAME",
    "HEIC_PREVIEW_MEDIA_TYPE",
    "HEIC_PREVIEW_PATH",
    "HEIC_PREVIEW_STATUS_CODE",
    "STARDUST_PYTHON_ENV_VAR",
    "I18N_LANG_PATH",
    "I18N_LANG_STATUS_CODE",
    "IMAGE_EXTENSIONS",
    "MAX_BINARY_BYTES",
    "NO_DOWNLOADABLE_ASSET_MESSAGE",
    "ONLY_HEIC_MESSAGE",
    "OUTPUT_LIMIT",
    "PROCESS_TIMEOUT_MS",
    "SHARP_BACKEND_NAME",
    "SHARP_LIMIT_INPUT_PIXELS",
    "SIPS_BACKEND_NAME",
    "SIPS_PLATFORM_MESSAGE",
    "SUBTITLE_EXTENSIONS",
    "USER_LANG_ENV_VAR",
    "VIDEO_CONTAINERS",
    "WEB_MEDIA_OPERATIONS",
    "WEB_MEDIA_PATH",
    "WEB_MEDIA_STATUS_CODE",
    "YTDLP_MODEL",
    "YTDLP_OUTPUT_SUBDIR",
    "YTDLP_SHA256",
    "YTDLP_SOURCE_TOOL",
    "YTDLP_VERSION",
    "HeicBackendNotBuiltError",
    "HeicConversionFailedError",
    "WebMedia",
    "classify_asset",
    "convert_heic_to_jpeg",
    "download_binary",
    "ensure_yt_dlp",
    "get_user_language",
    "heic_preview_filename_ok",
    "hub_root",
    "i18n_set_lang",
    "is_valid_binary",
    "map_format",
    "map_metadata",
    "optional_number",
    "optional_string",
    "quality_selector",
    "reset_user_language",
    "reset_yt_dlp_memo",
    "resolve_hub_python",
    "resolve_runtime_dir",
    "resolve_runtimes_dir",
    "resolve_yt_dlp_download_url",
    "run_process",
    "set_user_language",
    "staging_dir_for",
    "sys_platform",
    "validate_web_media_request",
    "web_media_common_args",
    "web_media_download_args",
    "web_media_inspect_args",
    "web_media_service",
]
