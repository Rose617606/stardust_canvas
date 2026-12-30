"""媒体编辑路由面。

包含拼接、嵌音、抽音三条基础接口，以及媒体编辑相关路由。

- 三条基础接口走本地 ffmpeg（随包二进制、作业门、错误分类）。
- DTO 校验复用 server.dto_whitelist，资产记录复用 canvas.media_asset_record。
- 路由自带 /api/edit 前缀；本模块不修改 server/app.py。
- 错误体统一 {code, message}；ffmpeg 失败真句只进日志，响应回通用句。
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Final, Mapping

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse, Response

from canvas import internal_storage
from canvas.async_semaphore import AsyncSemaphoreError
from canvas.asset_center.error_envelope import AssetCenterHttpError
from canvas.ffmpeg_tools import (
    FfmpegError,
    FfmpegNotConfiguredError,
    FfmpegNotFoundError,
    find_primary_video_stream,
    resolve_media_duration_sec,
    run_ffmpeg,
    run_ffprobe,
)
from canvas.number_parse import parse_number
from canvas.text_units import utf16_length
from canvas.media_asset_record import (
    ASSET_ROLE_AUDIO_TRACK,
    ASSET_ROLE_SOURCE,
    MediaAssetRecorder,
    generate_output_path,
    resolve_input_path,
    to_workspace_relative,
)
from canvas.thumbnail_service import number_to_text
from server import app as server_app
from canvas.plugin_data import bucket_keys
from server.dto_whitelist import (
    PROTOTYPE_BLIND_KEYS,
    report_unknown_dto_fields,
)
from server.routers.thumbnail import FFMPEG_UNAVAILABLE_CODE, PATH_TRAVERSAL_CODE

logger = logging.getLogger(__name__)

router = APIRouter()


# ── 路径──────────────────────────────

CONCATENATE_ROUTE: Final = "/api/edit/concatenate-videos"
EMBED_AUDIO_ROUTE: Final = "/api/edit/embed-audio"
EXTRACT_AUDIO_ROUTE: Final = "/api/edit/extract-audio"

# 本路由的完整路径就是上面那三条，无额外前缀。

# ── 错误码 ─────────────────────────────────────────────────────────────

# `server.app` 那个常量**同值**（那个文件里叫 `INVALID_REQUEST_CODE`）。
# 重抄一份的理由与本仓 `small_routes.py` 的 `INVALID_REQUEST_CODE` / `upload_import.py` 的 `INVALID_REQUEST_CODE` 同一条：
# 不能改那个文件，而模块级 `from server.app import …` 会把环画得更死
# （本模块**已经** `from server import app as server_app`——绑模块、不绑属性，
# 属性查找推迟到请求到达时）。
INVALID_REQUEST_CODE: Final = "INVALID_REQUEST"
INVALID_JSON_CODE: Final = "INVALID_JSON"

# 500 那两格的码。
MEDIA_EDIT_FAILED_CODE: Final = "MEDIA_EDIT_FAILED"

# 500 通用句——★ 500 的体里就是它，真句只进日志。
INTERNAL_SERVER_ERROR_MESSAGE: Final = "服务器内部错误"

# 请求体上限**不在这里写死**：本模块的读闸上限一律从 `server.app` 那张按路径挂载的
# 解析器上限表当场推（见 `_payload_limit_bytes`）。★ 四条 `/api/edit/` 图片编辑路由
# 在那张表里是 **256MB**，**不是**垫底全局解析器的默认。
# 本模块原来自己也写死了一份 100KB、把这四条一并按 100KB 收——>100KB 的体
# 卡在路由读闸上，根本到不了域层（真机）。**不许再抄第二份数**。

# ── 响应的键────────────────────────────────────

OK_KEY: Final = "ok"
PATH_KEY: Final = "path"
ERROR_KEY: Final = "error"
WARNINGS_KEY: Final = "warnings"

# warnings 里那一条「静音视频」警告的取值。
SILENT_VIDEO_FAILED_WARNING: Final = "silent_video_failed"

# ── ffmpeg 期望值──────────────────────────

# `FFMPEG_TIMEOUT_MS = STARDUST_FFMPEG_TIMEOUT_MS || 3e5`。
# ⚠️ `ffmpeg_tools.FFMPEG_DEFAULT_TIMEOUT_MS` 是 15e3（缩略图那族的缺省），
# 与这一族**不是一个数**——所以这里显式传。
MEDIA_EDIT_FFMPEG_TIMEOUT_MS: Final = 300_000

# `SILENT_AUDIO_SAMPLE_RATE` / `SILENT_AUDIO_CHANNEL_LAYOUT`。
SILENT_AUDIO_SAMPLE_RATE: Final = 48_000
SILENT_AUDIO_CHANNEL_LAYOUT: Final = "stereo"

# `toFixed(3)` 的那一位。
NORMALIZED_DURATION_DIGITS: Final = 3

# 抽音那趟的位深缺省（`extractAudio(videoPath, outputPath, bitrateKbps = 192)`，
# 本条调用点没传第三参）。
EXTRACT_AUDIO_BITRATE_KBPS: Final = 192

# 抽音失败那一格判"没有音轨"的正则。
NO_AUDIO_STREAM_RE: Final = re.compile(
    r"Stream map.*matches no streams|does not contain any stream", re.IGNORECASE
)

# `scale_mode` 的四个合法值。
SCALE_MODES: Final[tuple[str, ...]] = ("first", "max", "min", "custom")
DEFAULT_SCALE_MODE: Final = "first"

# `video_paths` 的最小条数。
MIN_VIDEO_PATHS: Final = 2

# 抽音产物后缀的默认命名。
EXTRACT_AUDIO_SUFFIX: Final = "-audio"
EXTRACT_MUTED_SUFFIX: Final = "-muted"
EXTRACT_FALLBACK_BASE: Final = "video"

# ── DTO 校验器的消息模板─────────────────────


MUST_BE_STRING_TEMPLATE: Final = "{property} must be a string"
EACH_VALUE_MUST_BE_STRING_TEMPLATE: Final = (
    "each value in {property} must be a string"  # ＋
)
SHOULD_NOT_BE_EMPTY_TEMPLATE: Final = "{property} should not be empty"
MUST_BE_BOOLEAN_TEMPLATE: Final = "{property} must be a boolean value"
MUST_BE_INTEGER_TEMPLATE: Final = "{property} must be an integer number"
MUST_BE_POSITIVE_TEMPLATE: Final = "{property} must be a positive number"
MUST_BE_IN_TEMPLATE: Final = (
    "{property} must be one of the following values: {values}"
)
ARRAY_MIN_SIZE_TEMPLATE: Final = (
    "{property} must contain at least {minimum} elements"
)

# ── 三条 DTO 的白名单──────────
#
# ⚠️ 为什么不走 `server.dto_whitelist.DTO_ALLOWED_FIELDS`：那张表有一条**集合相等**的
# 测试钉着，而本文件**不在允许清单里**
# 改不了那个文件。这里用的是两件公开件（键序 `bucket_keys` /
# `PROTOTYPE_BLIND_KEYS` / `report_unknown_dto_fields`）——判据同源、表是本文件自己的。
CONCATENATE_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "video_paths",
        "filename",
        "source_node_id",
        "scale_mode",
        "target_width",
        "target_height",
    }
)
EMBED_AUDIO_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "video_path",
        "audio_path",
        "replace",
        "filename",
        "source_node_id",
        "replace_node_id",
    }
)
EXTRACT_AUDIO_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "video_path",
        "filename",
        "source_node_id",
    }
)


# ── JS 那三种判据（DTO 校验器的 `typeof` 家族）────────────────────


def _js_is_string(value: Any) -> bool:
    return isinstance(value, str)


def _js_is_array(value: Any) -> bool:
    return isinstance(value, list)


def _js_is_not_empty(value: Any) -> bool:
    """`isNotEmpty`：`value !== "" && value !== null && value !== undefined`。"""
    return value is not None and value != ""


def _js_is_boolean(value: Any) -> bool:
    """
    `isBoolean`：JSON 里到得了的只有 `true` / `false`。

     Why 不能用 `isinstance(value, bool)` 之外的判据：Python 的 `1 == True`
     拿 `in (True, False)` 判会把数字 1 放过去。
    """
    return isinstance(value, bool)


def _js_is_positive(value: Any) -> bool:
    """`isPositive`：`typeof value === "number" && value > 0`。"""
    if isinstance(value, bool):
        return False
    return isinstance(value, (int, float)) and value > 0


def _optional_skip(value: Any) -> bool:
    """`@IsOptional()`：`value === null || value === undefined` ⇒ 该属性其余校验**全跳**。"""
    return value is None


# ── 体校验（ValidationPipe 的等价物）───────────────────────────────────


def _check_string(property_name: str, value: Any) -> str | None:
    if _js_is_string(value):
        return None
    return MUST_BE_STRING_TEMPLATE.format(property=property_name)


def _check_not_empty(property_name: str, value: Any) -> str | None:
    if _js_is_not_empty(value):
        return None
    return SHOULD_NOT_BE_EMPTY_TEMPLATE.format(property=property_name)


def _extract_concatenate_request(
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    """
    `ConcatenateDto` 的六条约束。

     **次序照两处**

     1. 属性按 DTO 里装饰器块的书写序（`Object.keys(groupedMetadatas)`）
     2. 每个属性上的校验器**反着注册**（注册工具走 `Reflect.decorate`
     从后往前应用）⇒ 装饰器数组里**靠后**的那个先报。
     `video_paths` 写的是 `[IsArray, IsString(each), ArrayMinSize(2)]`
     ⇒ 先报 `ArrayMinSize`。
    """
    video_paths = payload.get("video_paths")
    # ★ `@IsArray` 那一句**永远轮不到当第一条**：`@ArrayMinSize(2)` 注册在它前面
    # （装饰器数组反序），而它对**非数组**也回 false ⇒ 无论值是 3 条还是一个字符串，
    # 第一条消息都是 `must contain at least 2 elements`（真跑口径见 `dto_whitelist` 模块头）。
    if not (_js_is_array(video_paths) and len(video_paths) >= MIN_VIDEO_PATHS):
        return None, ARRAY_MIN_SIZE_TEMPLATE.format(
            property="video_paths", minimum=MIN_VIDEO_PATHS
        )
    if not all(_js_is_string(item) for item in video_paths):
        return None, EACH_VALUE_MUST_BE_STRING_TEMPLATE.format(
            property="video_paths"
        )

    filename = payload.get("filename")
    if not _optional_skip(filename):
        message = _check_string("filename", filename)
        if message is not None:
            return None, message

    source_node_id = payload.get("source_node_id")
    if not _optional_skip(source_node_id):
        message = _check_string("source_node_id", source_node_id)
        if message is not None:
            return None, message

    scale_mode = payload.get("scale_mode")
    if not _optional_skip(scale_mode):
        if scale_mode not in SCALE_MODES:
            return None, MUST_BE_IN_TEMPLATE.format(
                property="scale_mode", values=", ".join(SCALE_MODES)
            )

    for property_name in ("target_width", "target_height"):
        value = payload.get(property_name)
        if _optional_skip(value):
            continue
        if not _js_is_positive(value):
            return None, MUST_BE_POSITIVE_TEMPLATE.format(property=property_name)
        if not is_integer(value):
            return None, MUST_BE_INTEGER_TEMPLATE.format(property=property_name)

    return (
        {
            "video_paths": list(video_paths),
            "filename": filename,
            "source_node_id": source_node_id,
            "scale_mode": scale_mode,
            "target_width": payload.get("target_width"),
            "target_height": payload.get("target_height"),
        },
        None,
    )


def _extract_embed_audio_request(
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    """
    `EmbedAudioDto` 的约束。

     ★ 与拼接那条的**关键差别**：`filename` 是**必填非空**（`@IsNotEmpty`
     ）；另有 `replace`（布尔、选填）与 `replace_node_id`（选填）。
    """
    for property_name in ("video_path", "audio_path"):
        value = payload.get(property_name)
        message = _check_not_empty(property_name, value)
        if message is not None:
            return None, message
        message = _check_string(property_name, value)
        if message is not None:
            return None, message

    replace = payload.get("replace")
    if not _optional_skip(replace):
        if not _js_is_boolean(replace):
            return None, MUST_BE_BOOLEAN_TEMPLATE.format(property="replace")

    filename = payload.get("filename")
    message = _check_not_empty("filename", filename)
    if message is not None:
        return None, message
    message = _check_string("filename", filename)
    if message is not None:
        return None, message

    source_node_id = payload.get("source_node_id")
    if not _optional_skip(source_node_id):
        message = _check_string("source_node_id", source_node_id)
        if message is not None:
            return None, message

    replace_node_id = payload.get("replace_node_id")
    if not _optional_skip(replace_node_id):
        message = _check_string("replace_node_id", replace_node_id)
        if message is not None:
            return None, message

    return (
        {
            "video_path": payload.get("video_path"),
            "audio_path": payload.get("audio_path"),
            "replace": replace,
            "filename": filename,
            "source_node_id": source_node_id,
            "replace_node_id": replace_node_id,
        },
        None,
    )


def _extract_extract_audio_request(
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    """
    `ExtractAudioDto` 的约束。

     `video_path` 必填非空；`filename` 是 `@IsOptional() @IsString()`
     ——**没有 `@IsNotEmpty()`** ⇒ 空串过得了校验（走 `??` 之后落随机名那一支）。
    """
    video_path = payload.get("video_path")
    message = _check_not_empty("video_path", video_path)
    if message is not None:
        return None, message
    message = _check_string("video_path", video_path)
    if message is not None:
        return None, message

    filename = payload.get("filename")
    if not _optional_skip(filename):
        message = _check_string("filename", filename)
        if message is not None:
            return None, message

    source_node_id = payload.get("source_node_id")
    if not _optional_skip(source_node_id):
        message = _check_string("source_node_id", source_node_id)
        if message is not None:
            return None, message

    return (
        {
            "video_path": video_path,
            "filename": filename,
            "source_node_id": source_node_id,
        },
        None,
    )


# ── ffprobe──────────


def _parse_numeric(value: Any) -> float | None:
    """
    `parseNumeric`：`Number(value)` ＋ 有限判 ＋ 空值回 undefined。

    规则：`undefined` / `null` / 空串 ⇒ 没有；数值原样取，其它按 `Number()`
    强转；结果非有限 ⇒ 没有。

     ★ `Number(value)` 那一半**不自己写**：走仓里既有的 `canvas.number_parse.parse_number`
     （`StringToNumber` 的对应实现——空白用 JS 的 StrWhiteSpace 集、`"1_000"` 是 NaN
     自己 `float(value.strip())` 会撞 `test_src里不再有无参的strip调用` 那道机械闸
     且 `strip()Number(true)=1`。
     ⚠️ 与 `js_parse_float`（`Number.parseFloat`）**不是一件事**：`parseFloat("3.5x")`
     是 3.5，`Number("3.5x")` 是 NaN。
    """
    if value is None or value == "":
        return None
    parsed = parse_number(value)
    if parsed is None:
        return None
    return parsed if math.isfinite(parsed) else None


def _js_to_fixed(value: float, digits: int) -> float:
    """`Number(value.toFixed(digits))` —— **平局进位方向与 Python 的 `round()` 相反**。

    规则：把值保留 `digits` 位小数；当两个候选整数到值的距离相同时（平局），
    取**数值更大**的那一个（正数＝四舍五入向上）。Python 的 `round()` 是
    **银行家舍入**（平局向偶数）——`round(1.0625, 3)` 给 `1.062`，而本函数给
    `1.063`（与取整那条**同族**：那条管取整、这条管保留小数位；本文件按
    "平局取更大"实现，并把平局用例钉住）。

    Why 走 `Decimal` 而不是 `value * 1000 + 0.5` 那类浮点技巧：`Decimal(float)`
    取的是那个 double 的**精确值**——与 JS 看的是**同一个数**；`*1000` 会再引入
    一次舍入，平局那一格就判不准了。`ROUND_HALF_UP` 在 decimal 里就是「平局远离零」，
    与本函数唯一的输入域（`_normalize_duration` 已把非正数挡在门外）一致。
    """
    quantized = Decimal(value).quantize(
        Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP
    )
    return float(quantized)


def _normalize_duration(duration: Any) -> float:
    """
    `normalizeDuration`：非正 / 非有限 ⇒ 0，否则留三位小数。

    规则：假值 / 非有限 / `<= 0` ⇒ 0；否则按 `toFixed(3)` 取三位小数再转数值。
     ★ 第三位小数那一格是 `toFixed`，**不是** `round(…, 3)`（见 `_js_to_fixed`）。
    """
    if isinstance(duration, bool) or not isinstance(duration, (int, float)):
        return 0.0
    if not math.isfinite(duration) or duration <= 0:
        return 0.0
    return _js_to_fixed(float(duration), NORMALIZED_DURATION_DIGITS)


_ZERO_MEDIA_INFO: Final[Mapping[str, Any]] = {
    "width": 0,
    "height": 0,
    "hasAudio": False,
    "duration": 0.0,
}


async def probe_media(media_path: str) -> dict[str, Any]:
    """
    `probeMedia`：ffprobe → `{width,height,hasAudio,duration,…}`。

     失败（ffprobe 不在 / 文件坏 / 解析不了）⇒ **零值那一格**，不抛——
     `runFfprobe` 是 `catch { logger.debug(…); return null }`，`probeMedia`
     拿到 null 就回零值。
    """
    try:
        result = await run_ffprobe(
            ["-v", "quiet", "-show_streams", "-show_format", "-of", "json", media_path]
        )
    except Exception as error:  # noqa: BLE001 —— 这一格是真 catch
        logger.debug("ffprobe failed for %s: %s", media_path, error)
        return dict(_ZERO_MEDIA_INFO)
    try:
        parsed = json.loads(result.stdout)
    except ValueError as error:
        logger.debug("ffprobe returned non-JSON for %s: %s", media_path, error)
        return dict(_ZERO_MEDIA_INFO)
    if not isinstance(parsed, dict):
        return dict(_ZERO_MEDIA_INFO)
    video = find_primary_video_stream(parsed.get("streams"))
    audio = next(
        (
            stream
            for stream in (parsed.get("streams") or [])
            if isinstance(stream, Mapping) and stream.get("codec_type") == "audio"
        ),
        None,
    )
    info_format = parsed.get("format")
    format_duration = info_format.get("duration") if isinstance(info_format, Mapping) else None
    duration = resolve_media_duration_sec(
        format_duration, video.get("duration") if video else None
    )
    timeline_duration = _parse_numeric(video.get("duration") if video else None)
    width = _parse_numeric(video.get("width")) if video else None
    height = _parse_numeric(video.get("height")) if video else None
    return {
        # `parseNumeric(video?.width) ?? 0`——`??`：0 照收。
        "width": width if width is not None else 0,
        "height": height if height is not None else 0,
        "hasAudio": audio is not None,
        "duration": duration,
        "timelineDuration": (
            timeline_duration if timeline_duration is not None else duration
        ),
        "audioDuration": _parse_numeric(audio.get("duration")) if audio else None,
    }


# ── 三条命令行──────────────────────────────────


async def _run_edit_ffmpeg(args: list[str]) -> None:
    """
    过 `ffmpeg-jobs` 门跑一趟，超时 300s。

     本函数是**测试的接缝**：`run_ffmpeg` 是本模块的模块级名字
     测试 monkeypatch 掉它就整条链换成替身（本文件不真跑 ffmpeg）。
    """
    await run_ffmpeg(args, timeout_ms=MEDIA_EDIT_FFMPEG_TIMEOUT_MS)


def _escape_list_path(path_value: str) -> str:
    r"""`escapePath`：`\`→`/`、`'`→`'''`。"""
    return path_value.replace("\\", "/").replace("'", "'\\''")


async def _concatenate_with_demuxer(
    input_paths: list[str], output_path: str
) -> None:
    """分支 A：全同分辨率且音频齐 ⇒ concat demuxer。"""
    lines = [f"file '{_escape_list_path(path)}'" for path in input_paths]
    list_path = f"{output_path}.list.txt"
    await asyncio.to_thread(
        _write_text, list_path, "\n".join(lines)
    )
    try:
        await _run_edit_ffmpeg(
            [
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                list_path,
                "-c",
                "copy",
                "-movflags",
                "+faststart",
                "-y",
                output_path,
            ]
        )
    finally:
        # `finally { await unlink(listPath).catch(() => {}) }`。
        await asyncio.to_thread(_unlink_quietly, list_path)


def _write_text(path_value: str, content: str) -> None:
    with open(path_value, "w", encoding="utf-8") as handle:
        handle.write(content)


def _unlink_quietly(path_value: str) -> None:
    try:
        os.unlink(path_value)
    except OSError:
        pass


async def _concatenate_with_filter(
    input_paths: list[str],
    output_path: str,
    target_width: Any,
    target_height: Any,
    media_infos: list[dict[str, Any]],
) -> None:
    """分支 B：归一重编——等比缩放 ＋ 黑边补齐，音频三态。"""
    logger.info(
        "Filter concat required, normalizing %s clips to %sx%s",
        len(input_paths),
        target_width,
        target_height,
    )
    inputs: list[str] = []
    for path in input_paths:
        inputs += ["-i", path]
    target_w = number_to_text(target_width)
    target_h = number_to_text(target_height)
    scale_filter = (
        f"scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,"
        f"pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2,"
        "setsar=1,setpts=PTS-STARTPTS"
    )
    filter_parts: list[str] = []
    concat_inputs: list[str] = []
    any_audio = any(info.get("hasAudio") for info in media_infos)
    all_audio = all(info.get("hasAudio") for info in media_infos)
    should_concat_audio = any_audio
    should_fill_silent_audio = any_audio and not all_audio
    logger.info(
        "Filter concat audio mode: %s",
        "mixed" if should_fill_silent_audio else ("all" if should_concat_audio else "none"),
    )
    for index, _ in enumerate(input_paths):
        filter_parts.append(f"[{index}:v]{scale_filter}[v{index}]")
        if not should_concat_audio:
            concat_inputs.append(f"[v{index}]")
            continue
        info = media_infos[index] if index < len(media_infos) else {}
        timeline = info.get("timelineDuration")
        duration_text = number_to_text(
            _normalize_duration(
                timeline if timeline is not None else info.get("duration")
            )
        )
        trim_part = f",atrim=duration={duration_text}" if duration_text != "0" else ""
        if should_fill_silent_audio and not info.get("hasAudio"):
            filter_parts.append(
                f"anullsrc=channel_layout={SILENT_AUDIO_CHANNEL_LAYOUT}:"
                f"sample_rate={SILENT_AUDIO_SAMPLE_RATE}{trim_part},"
                f"asetpts=N/SR/TB[a{index}]"
            )
        else:
            pad_and_trim = (
                f",apad,atrim=duration={duration_text}"
                if duration_text != "0"
                else ""
            )
            # 有音的那几路：统一 48k/stereo ＋ 补齐到本路时长。
            filter_parts.append(
                f"[{index}:a]aformat=sample_rates={SILENT_AUDIO_SAMPLE_RATE}:"
                f"channel_layouts={SILENT_AUDIO_CHANNEL_LAYOUT},"
                f"aresample={SILENT_AUDIO_SAMPLE_RATE}{pad_and_trim},"
                f"asetpts=PTS-STARTPTS[a{index}]"
            )
        concat_inputs.append(f"[v{index}][a{index}]")
    filter_parts.append(
        f"{''.join(concat_inputs)}concat=n={len(input_paths)}:v=1:"
        f"a={1 if should_concat_audio else 0}[outv]"
        f"{'[outa]' if should_concat_audio else ''}"
    )
    args = [
        *inputs,
        "-filter_complex",
        ";".join(filter_parts),
        "-map",
        "[outv]",
    ]
    if should_concat_audio:
        args += ["-map", "[outa]"]
    args += ["-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p"]
    if should_concat_audio:
        args += ["-c:a", "aac", "-b:a", "192k"]
    args += ["-movflags", "+faststart", "-y", output_path]
    await _run_edit_ffmpeg(args)


def _resolve_target_resolution(
    valid_resolutions: list[tuple[Any, Any]],
    mode: str,
    custom_width: Any,
    custom_height: Any,
) -> list[Any] | None:
    """`resolveTargetResolution`：`custom` 缺参回落 `first`。"""
    if mode == "custom":
        if custom_width and custom_height:
            return [custom_width, custom_height]
        logger.warning(
            "scale_mode=custom but target_width/target_height missing, fallback to first"
        )
    if not valid_resolutions:
        return None
    effective = DEFAULT_SCALE_MODE if mode == "custom" else mode
    if effective == "max":
        return [
            max(width for width, _ in valid_resolutions),
            max(height for _, height in valid_resolutions),
        ]
    if effective == "min":
        return [
            min(width for width, _ in valid_resolutions),
            min(height for _, height in valid_resolutions),
        ]
    return [valid_resolutions[0][0], valid_resolutions[0][1]]


async def _concatenate(
    input_paths: list[str],
    output_path: str,
    scale_mode: Any,
    target_width: Any,
    target_height: Any,
    *,
    media_infos: list[dict[str, Any]] | None = None,
) -> None:
    """
    `FfmpegService.concatenate`：探 → 判 → 二选一。

     `media_infos` 给了就**复用**（`concatenate_videos` 为判媒体类型已经探过一轮
     同一份交下来，`probe_calls` 仍是一轮）；不给则自己探（保持本函数可单独调用）。
    """
    if media_infos is None:
        media_infos = list(await asyncio.gather(*(probe_media(p) for p in input_paths)))
    resolutions = [(info.get("width"), info.get("height")) for info in media_infos]
    valid_resolutions = [
        (width, height)
        for width, height in resolutions
        if isinstance(width, (int, float))
        and isinstance(height, (int, float))
        and width > 0
        and height > 0
    ]
    has_audio = [bool(info.get("hasAudio")) for info in media_infos]
    has_mixed_audio = any(has_audio) and not all(has_audio)
    has_incomplete_audio = False
    for info in media_infos:
        timeline = _normalize_duration(
            info.get("timelineDuration")
            if info.get("timelineDuration") is not None
            else info.get("duration")
        )
        audio_duration = _normalize_duration(info.get("audioDuration"))
        if info.get("hasAudio") and timeline > 0 and audio_duration + 0.1 < timeline:
            has_incomplete_audio = True
            break
    target = _resolve_target_resolution(
        valid_resolutions,
        scale_mode if scale_mode is not None else DEFAULT_SCALE_MODE,
        target_width,
        target_height,
    )
    needs_reencode = target is not None and any(
        width > 0 and height > 0 and (width != target[0] or height != target[1])
        for width, height in resolutions
        if isinstance(width, (int, float)) and isinstance(height, (int, float))
    )
    needs_filter = target is not None and (
        needs_reencode or has_mixed_audio or has_incomplete_audio
    )
    if needs_filter:
        await _concatenate_with_filter(
            input_paths, output_path, target[0], target[1], media_infos
        )
        return
    if has_mixed_audio:
        logger.warning(
            "Audio stream mismatch detected but resolution probe failed; fallback to concat demuxer."
        )
    await _concatenate_with_demuxer(input_paths, output_path)


async def _embed_audio_ffmpeg(
    video_path: str, audio_path: str, output_path: str, replace: bool
) -> None:
    """`FfmpegService.embedAudio`——含那格反直觉的内部改支。"""
    use_replace = replace
    if not use_replace:
        info = await probe_media(video_path)
        # ★ `replace:false` 但视频本来没音轨 ⇒ 内部改走替换支
        # 不的后果是跑一条必然失败的 `-map [0:a]`。
        if not info.get("hasAudio"):
            use_replace = True
    if use_replace:
        await _run_edit_ffmpeg(
            [
                "-i",
                video_path,
                "-i",
                audio_path,
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-shortest",
                "-movflags",
                "+faststart",
                "-y",
                output_path,
            ]
        )
        return
    await _run_edit_ffmpeg(
        [
            "-i",
            video_path,
            "-i",
            audio_path,
            "-filter_complex",
            "[0:a][1:a]amix=inputs=2:duration=shortest[aout]",
            "-map",
            "0:v:0",
            "-map",
            "[aout]",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            "-y",
            output_path,
        ]
    )


async def _extract_audio_track(video_path: str, output_path: str) -> None:
    """`FfmpegService.extractAudio`：`-vn` ＋ libmp3lame。"""
    await _run_edit_ffmpeg(
        [
            "-i",
            video_path,
            "-vn",
            "-c:a",
            "libmp3lame",
            "-b:a",
            f"{EXTRACT_AUDIO_BITRATE_KBPS}k",
            "-y",
            output_path,
        ]
    )


async def _remove_audio(video_path: str, output_path: str) -> None:
    """`FfmpegService.removeAudio`：先试无损，失败回退重编。"""
    try:
        await _run_edit_ffmpeg(
            [
                "-i",
                video_path,
                "-an",
                "-c:v",
                "copy",
                "-movflags",
                "+faststart",
                "-y",
                output_path,
            ]
        )
        return
    except Exception as error:  # noqa: BLE001 —— 这一格是 catch → 回退
        logger.warning(
            "removeAudio: stream copy failed, falling back to libx264 re-encode (%s)",
            error,
        )
    await _run_edit_ffmpeg(
        [
            "-i",
            video_path,
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-y",
            output_path,
        ]
    )


# ── 三条服务方法（媒体编辑服务层）────────────────────────────────


def _recorder(service: Any) -> MediaAssetRecorder:
    """记录三件那一跳（`tryRecordAsset` 的对应物，见 `canvas/media_asset_record.py`）。"""
    return MediaAssetRecorder(
        vault=service.vault, canvas_service=service, store=service.vault_store
    )


async def _concat_media_type(media_infos: list[dict[str, Any]]) -> str:
    """拼接产物的媒体类型＝**输入桶**（e1 定案）：全是音频 ⇒ `"audio"`。

    Why 不看扩展名：音频⊕音频的落点照既有口径仍是 `.mp4`
    （`generate_output_path(..., "video", filename)`），按扩展名会把音频判成视频；
    定案明确"**节点类型由输入桶决定、容器扩展名不参与判定**"。

    Why 判据是 ffprobe 而不是前端传参：HTTP 契约不动（`video_paths` 一个键也不加），
    后端只能从素材本身认。宽/高来自**主视频流**（`find_primary_video_stream` 已跳过
    `attached_pic` 封面图）——都为 0 且 `hasAudio` 才算纯音频。probe 失败那一格是
    零值且 `hasAudio=False` ⇒ 落回 `"video"`（保守侧：宁可当视频，不把坏文件装成音频）。

    `media_infos` 由调用方**探一次就传下去**（`_concatenate` 复用同一份）：多探一轮
    ffprobe 既慢又会让既有 `probe_calls` 观测值翻倍——那是测试看得见的接缝，不该为
    一个判定多跑一趟。
    """
    if media_infos and all(
        bool(info.get("hasAudio"))
        and info.get("width") == 0
        and info.get("height") == 0
        for info in media_infos
    ):
        return "audio"
    return "video"


async def concatenate_videos(
    service: Any,
    *,
    video_paths: list[str],
    filename: Any,
    source_node_id: Any,
    scale_mode: Any,
    target_width: Any,
    target_height: Any,
) -> str:
    """
    视频拼接：解析 → 落点 → 跑 → 记录。

     ★ 产物媒体类型按**输入桶**显式传给记录（音频⊕音频的增量改动）：全音频 ⇒ 音频卡
     其余 ⇒ 视频卡；容器扩展名（`.mp4`）不参与判定。见 `_concat_media_type`。
     探针只跑一轮，同一份 `media_infos` 交给 `_concatenate` 复用。
    """
    workspace_dir = os.fspath(service.workspace_dir)
    resolved_paths = await _validated_input_paths(workspace_dir, video_paths)
    # 增量改动：卡上改的输出名要**空格保留**（同级约定）；危险字符仍由清洗件删。
    output_path = generate_output_path(
        workspace_dir, "video", filename, preserve_spaces=True
    )
    media_infos = list(
        await asyncio.gather(*(probe_media(path) for path in resolved_paths))
    )
    product_media_type = await _concat_media_type(media_infos)
    await _concatenate(
        resolved_paths,
        str(output_path),
        scale_mode,
        target_width,
        target_height,
        media_infos=media_infos,
    )
    relative_path = to_workspace_relative(workspace_dir, output_path)
    dependencies = [
        {
            "parent_path": path,
            "role": ASSET_ROLE_SOURCE,
            "input_index": index,
        }
        for index, path in enumerate(video_paths)
    ]
    await _recorder(service).record(
        relative_path=relative_path,
        source_node_id=source_node_id,
        dependencies=dependencies,
        media_type=product_media_type,
    )
    return relative_path


async def embed_audio(
    service: Any,
    *,
    video_path: str,
    audio_path: str,
    filename: str,
    replace: Any,
    source_node_id: Any,
    replace_node_id: Any,
) -> str:
    """音轨嵌入：把音频轨并入视频，产物落盘并记录。"""
    workspace_dir = os.fspath(service.workspace_dir)
    resolved_video = await _validated_input_path(workspace_dir, video_path)
    resolved_audio = await _validated_input_path(workspace_dir, audio_path)
    # 增量改动：卡上改的输出名要**空格保留**（同级约定）。
    output_path = generate_output_path(
        workspace_dir, "video", filename, preserve_spaces=True
    )
    # `req.replace ?? false`：`??` 只挡 null/undefined。
    await _embed_audio_ffmpeg(
        resolved_video, resolved_audio, str(output_path), bool(replace)
    )
    relative_path = to_workspace_relative(workspace_dir, output_path)
    dependencies = [
        {"parent_path": video_path, "role": ASSET_ROLE_SOURCE, "input_index": 0},
        {"parent_path": audio_path, "role": ASSET_ROLE_AUDIO_TRACK, "input_index": 1},
    ]
    await _recorder(service).record(
        relative_path=relative_path,
        source_node_id=source_node_id,
        dependencies=dependencies,
        replace_node_id=replace_node_id,
    )
    return relative_path


@dataclass(frozen=True)
class ExtractAudioOutcome:
    """抽音的三格结果（成功／`ok:false` 两种理由／`warnings`）。"""

    ok: bool
    path: str | None = None
    error: str | None = None
    warnings: tuple[str, ...] = ()


def _source_base(video_path: str) -> str:
    r"""`path.basename(video_path).replace(/\.[^.]+$/, "") || "video"`。"""
    base = os.path.basename(video_path.replace("\\", "/"))
    stripped = re.sub(r"\.[^.]+$", "", base)
    return stripped or EXTRACT_FALLBACK_BASE


async def extract_audio(
    service: Any,
    *,
    video_path: str,
    filename: Any,
    source_node_id: Any,
) -> ExtractAudioOutcome:
    """
    音频提取：**一次请求两产物**。

     两趟彼此独立（第二趟整段包在自己的 try 里）；第一趟失败 ⇒ `ok:false`（仍是 201）。
    """
    workspace_dir = os.fspath(service.workspace_dir)
    resolved_video = await _validated_input_path(workspace_dir, video_path)
    source_base = _source_base(video_path)
    # `req.filename ?? \`${sourceBase}-audio\``——`??`：空串**不回落**。
    audio_filename = (
        filename if filename is not None else f"{source_base}{EXTRACT_AUDIO_SUFFIX}"
    )
    silent_filename = f"{source_base}{EXTRACT_MUTED_SUFFIX}"
    audio_output = generate_output_path(workspace_dir, "audio", audio_filename)
    try:
        await _extract_audio_track(resolved_video, str(audio_output))
    except Exception as error:  # noqa: BLE001 —— ★ 这一格是**自己 catch**
        message = str(error)
        logger.error(
            "extractAudio (audio pass) failed for %s: %s", video_path, message
        )
        friendly = (
            "视频没有音轨"
            if NO_AUDIO_STREAM_RE.search(message)
            else f"音频抽取失败：{message}"
        )
        return ExtractAudioOutcome(ok=False, error=friendly)

    audio_relative = to_workspace_relative(workspace_dir, audio_output)
    audio_dependencies = [
        {"parent_path": video_path, "role": ASSET_ROLE_SOURCE, "input_index": 0}
    ]
    await _recorder(service).record(
        relative_path=audio_relative,
        source_node_id=source_node_id,
        dependencies=audio_dependencies,
    )

    warnings: list[str] = []
    try:
        silent_output = generate_output_path(workspace_dir, "video", silent_filename)
        await _remove_audio(resolved_video, str(silent_output))
        silent_relative = to_workspace_relative(workspace_dir, silent_output)
        await _recorder(service).record(
            relative_path=silent_relative,
            source_node_id=source_node_id,
            dependencies=[
                {"parent_path": video_path, "role": ASSET_ROLE_SOURCE, "input_index": 0}
            ],
        )
    except Exception as error:  # noqa: BLE001 —— 这一格同样是 catch
        logger.warning(
            "extractAudio (silent-video pass) failed for %s: %s", video_path, error
        )
        warnings.append(SILENT_VIDEO_FAILED_WARNING)
    return ExtractAudioOutcome(
        ok=True, path=audio_relative, warnings=tuple(warnings)
    )


# ── 路由层：读体、翻信封、出网 ─────────────────────────────────────────


def _bad_request(code: str, message: str) -> JSONResponse:
    """400 的体：`{code, message}`。"""
    return JSONResponse(status_code=400, content={"code": code, "message": message})


def _unknown_property(payload: Mapping[str, Any], allowed: frozenset[str]) -> str | None:
    """
    `forbidNonWhitelisted` 那一半。

     判据三件全部借公开件：键序（`bucket_keys`，出自 `canvas.plugin_data`
     `Object.keys` 的两半）、13 个原型链盲区键（`PROTOTYPE_BLIND_KEYS`）
     消息模板。
    """
    unknown = tuple(
        key
        for key in bucket_keys(payload)
        if key not in allowed and key not in PROTOTYPE_BLIND_KEYS
    )
    if not unknown:
        return None
    return report_unknown_dto_fields(unknown)


def _payload_limit_bytes(request_path: str, content_type: str | None) -> int:
    """
    这条请求该用的体上限 —— **从挂载表推**，本模块不另立一份数。

     Why 走表而不是自己写死（本包修的就是这一漂移）：体上限只有**一处**定义——
     按路径挂载的解析器上限表。某个解析器认领了哪条路径，那条路径的体
     就按那个数收。
     ★ 四条 `/api/edit/` 图片编辑路由在那张表里是 **256MB**（该路径行
     的上限声明就是 `limit: 256 * 1024 * 1024`）；本模块其余各条不命中任何
     挂载行 ⇒ 落垫底那条无参全局解析器的默认（默认值取自
     `server_app._DEFAULT_JSON_BODY_LIMIT_BYTES`）。
     本仓那份表＝`server.app` 的 `_body_parser_mounts`（头闸按它查）——**读它、不抄它**
     读闸与头闸才同源；两边各写一个数＝下一轮必漂。

     Why `None` 退回全局默认那个数：`None` ＝ **没有任何 parser 认领**这只请求
     （缺 content-type / multipart / text/plain）。那一格的体根本不被解析；本仓
     照旧把体读进内存，上限退回全局默认——这一格的偏差已记录在案（CT 认领那一层没做）
     本包不动它，只保证**别把没认领的读成不限**。
    """
    limit = server_app._effective_parser_limit(request_path, content_type)
    if limit is None:
        return server_app._DEFAULT_JSON_BODY_LIMIT_BYTES
    return limit


async def _read_payload(
    request: Request,
) -> tuple[Mapping[str, Any], JSONResponse | None]:
    """
    读体 → `json.loads` → **非对象按空对象办**（记录在第 4 栏）。

     上限＝`_payload_limit_bytes(request.url.path, content-type)`——**按这条路由在挂载表
     里的声明**取值（四条图片编辑路由 256MB、其余落全局默认 100KB），不写死。零长度体 ⇒ `{}`
     ——strict 解析器对零长度有明确特判。
    """
    limit = _payload_limit_bytes(
        request.url.path, request.headers.get("content-type")
    )
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            return {}, server_app._payload_too_large()
        chunks.append(chunk)
    raw = b"".join(chunks)
    if not raw:
        return {}, None
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError):
        return {}, JSONResponse(status_code=400, content={"code": INVALID_JSON_CODE})
    if not isinstance(payload, Mapping):
        return {}, None
    return payload, None


def _map_error(error: BaseException) -> JSONResponse:
    """
    三种失败 → 三格出网（见模块 docstring 的"状态码与错误面"）。

     - 路径越界（`safeResolve`）⇒ 400 ＋ 那句（**带 rel 尾巴**）
     - **没配** ⇒ 500 ＋ `FFMPEG_UNAVAILABLE` ＋ 带"改哪个变量"的提示句（我们新增的状态）
     - 其余 ffmpeg 失败（找不到／非零退出／超时／门忙）⇒ 500 ＋ **通用句**
     。
    """
    if isinstance(error, AssetCenterHttpError):
        logger.warning("media edit input rejected: %s", error)
        return _bad_request(getattr(error, "error_code", PATH_TRAVERSAL_CODE), str(error))
    if isinstance(error, (FfmpegNotConfiguredError, FfmpegNotFoundError)):
        logger.error("media edit cannot run: %s", error)
        return JSONResponse(
            status_code=500,
            content={"code": FFMPEG_UNAVAILABLE_CODE, "message": str(error)},
        )
    logger.error("media edit failed: %s", error, exc_info=True)
    return JSONResponse(
        status_code=500,
        content={"code": MEDIA_EDIT_FAILED_CODE, "message": INTERNAL_SERVER_ERROR_MESSAGE},
    )


@router.post(CONCATENATE_ROUTE, status_code=status.HTTP_201_CREATED)
async def concatenate_videos_route(request: Request) -> Response:
    """`POST /api/edit/concatenate-videos`。"""
    payload, failure = await _read_payload(request)
    if failure is not None:
        return failure
    unknown = _unknown_property(payload, CONCATENATE_FIELDS)
    if unknown is not None:
        return _bad_request(INVALID_REQUEST_CODE, unknown)
    body, message = _extract_concatenate_request(payload)
    if body is None or message is not None:
        return _bad_request(INVALID_REQUEST_CODE, message or "")
    try:
        path = await concatenate_videos(
            request.app.state.canvas_service,
            video_paths=body["video_paths"],
            filename=body["filename"],
            source_node_id=body["source_node_id"],
            scale_mode=body["scale_mode"],
            target_width=body["target_width"],
            target_height=body["target_height"],
        )
    except (
        AssetCenterHttpError,
        FfmpegError,
        AsyncSemaphoreError,
    ) as error:
        return _map_error(error)
    # 成功支回 plain dict：**201 由装饰器唯一持有**（装饰器的默认状态码
    # 就是 POST 默认 201；handler 里再写一遍会让装饰器变成没人管得着的
    # 死代码——突变台账咬出来的）。
    return {OK_KEY: True, PATH_KEY: path}


@router.post(EMBED_AUDIO_ROUTE, status_code=status.HTTP_201_CREATED)
async def embed_audio_route(request: Request) -> Response:
    """`POST /api/edit/embed-audio`。"""
    payload, failure = await _read_payload(request)
    if failure is not None:
        return failure
    unknown = _unknown_property(payload, EMBED_AUDIO_FIELDS)
    if unknown is not None:
        return _bad_request(INVALID_REQUEST_CODE, unknown)
    body, message = _extract_embed_audio_request(payload)
    if body is None or message is not None:
        return _bad_request(INVALID_REQUEST_CODE, message or "")
    try:
        path = await embed_audio(
            request.app.state.canvas_service,
            video_path=body["video_path"],
            audio_path=body["audio_path"],
            filename=body["filename"],
            replace=body["replace"],
            source_node_id=body["source_node_id"],
            replace_node_id=body["replace_node_id"],
        )
    except (
        AssetCenterHttpError,
        FfmpegError,
        AsyncSemaphoreError,
    ) as error:
        return _map_error(error)
    # 同上：201 由装饰器持有。
    return {OK_KEY: True, PATH_KEY: path}


@router.post(EXTRACT_AUDIO_ROUTE, status_code=status.HTTP_201_CREATED)
async def extract_audio_route(request: Request) -> Response:
    """
    `POST /api/edit/extract-audio`。

     ★ 响应的键序照：成功有 `warnings` 时那个键**在后**。
    """
    payload, failure = await _read_payload(request)
    if failure is not None:
        return failure
    unknown = _unknown_property(payload, EXTRACT_AUDIO_FIELDS)
    if unknown is not None:
        return _bad_request(INVALID_REQUEST_CODE, unknown)
    body, message = _extract_extract_audio_request(payload)
    if body is None or message is not None:
        return _bad_request(INVALID_REQUEST_CODE, message or "")
    try:
        outcome = await extract_audio(
            request.app.state.canvas_service,
            video_path=body["video_path"],
            filename=body["filename"],
            source_node_id=body["source_node_id"],
        )
    except (
        AssetCenterHttpError,
        FfmpegError,
        AsyncSemaphoreError,
    ) as error:
        return _map_error(error)
    if not outcome.ok:
        # ★ 201 ＋ `{ok:false, error}`——不是 4xx/5xx
        # 状态码同样由装饰器持有（201）。
        return {OK_KEY: False, ERROR_KEY: outcome.error}
    content: dict[str, Any] = {OK_KEY: True, PATH_KEY: outcome.path}
    if outcome.warnings:
        content[WARNINGS_KEY] = list(outcome.warnings)
    return content


# ── ASR 段落的 import（★ 摆在**文件中部**，不是顶部）────────────────────
#
# Why：本包只许往 `media_edit.py` **追加**。新 import 若挂到顶部，本文件里
# 那三条路由的**全部行号**会整体下移，而别处（`tests/server/test_app_router_wiring.py`
# 的接线哨兵表里 `_read_payload` 与 `F1_*` 那一族）钉着这些行号——
# 闸 `tests/test_repo_coordinate_refs.py` 会当场顶红，而**那一族不归本包改**
# （接线哨兵表归调度者）。同族做法：`src/server/routers/comfyui_workflows.py` 的 `ERASE_KEY` 导入（文件中部）把
# `from canvas.placeholder_lifecycle import UNDEFINED as ERASE_KEY` 摆在文件中部 ＋ `# noqa: E402`。
from collections.abc import Sequence  # noqa: E402
from pathlib import Path  # noqa: E402
from weakref import WeakKeyDictionary  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402

from canvas.asr_transcriber import (  # noqa: E402
    PIPELINE_AUDIO,
    PIPELINE_MEDIAKIT,
    ROUTE_EDIT_ASR,
    ROUTE_EDIT_ASR_MEDIAKIT,
    ROUTE_EDIT_ASR_WHISPER,
    AsrError,
    AsrInBandError,
    AsrJob,
    AsrNotConfiguredError,
    AsrSegment,
    AsrTranscript,
    AsrUpstreamError,
    AsrWord,
    resolve_asr_transcriber,
)
from canvas.generation_lifecycle import cleanup_placeholder  # noqa: E402
from canvas.generation_sweep import (  # noqa: E402
    default_generation_queue_root,
    read_generation_ownership_snapshots,
    reclaim_orphan_placeholders,
)
from canvas.media_asset_record import (  # noqa: E402
    MEDIA_EDIT_OUTPUT_SUBDIR,
    sanitize_filename,
)
from canvas.placeholder_lifecycle import (  # noqa: E402
    add_placeholder,
    claim_placeholder_in_flight,
    fail_placeholder,
    release_placeholder_in_flight,
)
from canvas.value_semantics import is_integer, is_truthy, trim_text  # noqa: E402

# ══════════════════════════════════════════════════════════════════════
# ASR 三条（`asr` ／ `asr-mediakit` ／ `asr-whisper`）
# ══════════════════════════════════════════════════════════════════════
#
# | 路由 | | 装饰器 | DTO | 服务 |
# |---|---|---|---|---|
# | `POST /api/edit/asr` | | | `AsrDto` | 语音识别服务方法 |
# | `POST /api/edit/asr-mediakit` | | | `AsrMediaKitDto` | 语音识别（媒体工具箱）服务方法 |
# | `POST /api/edit/asr-whisper` | | | `AsrWhisperDto` | 语音识别（Whisper）服务方法 |
#
# ★ **这三条的形状是三个样，各照各的**（成功码都是 201，那是共用的一条）：
#
# - **`asr`**：只吃 `audio_path`（`safeResolveAllowAbsolute`——**绝对路径放行**，与同族
#   另外三条的 `safeResolve` **相反**）；回 `{ok,text,segments,provider}`；
# **不落盘、不记录**；失败**抛**。
# - **`asr-mediakit`**：`video_path`／`audio_path` **二选一**
#   `language` 限 `auto/zh/en`；`filename` 必填；写 SRT ＋ 记录；失败 **in-band**（201）。
# - **`asr-whisper`**：与 `asr-mediakit` 同一个 assert，但 DTO **没有 `language`**；`duration` 取自
# **本地探输入**而 `asr-mediakit` 取自**云回体**。
#
# ## 执行体那一层是**本仓自定**（选轨缝）
#
# 三条都过 `canvas.asr_transcriber.resolve_asr_transcriber()`（env `ASR_PROVIDER`）——
# 三条各自直连硬编码云路，**没有**这一层。缝的形状、为什么只切一层
# 以及"TTS 两条自带轨键而 ASR/音色没有"这个区别，全写在 `canvas/asr_transcriber.py`
# 的模块头与本文件的路线约定。
#
# ## 本包**没做**的两格（记录在案，不假装做了）
#
# 1. **占位卡三态**（`addPlaceholder`／`cleanupPlaceholder`／`failPlaceholder`，
# ／）——本包**落**了（见 `_asr_placeholder` 一族）
#    用的是本仓既有件 `canvas.placeholder_lifecycle`，不是新造的。
# 2. **任务记录表**＝取消注册表：本仓无此件
#    ⇒ 不落（只影响"能不能取消一个在跑的云任务"）。

ASR_ROUTE: Final = "/api/edit/asr"
ASR_MEDIAKIT_ROUTE: Final = "/api/edit/asr-mediakit"
ASR_WHISPER_ROUTE: Final = "/api/edit/asr-whisper"

# 500 那两格的码。
ASR_UNAVAILABLE_CODE: Final = "ASR_UNAVAILABLE"
ASR_FAILED_CODE: Final = "ASR_FAILED"

# in-band 那一格固定的码。
BACKEND_ERROR_CODE: Final = "backend_error"
# in-band 回体那个键名。
ERROR_CODE_KEY: Final = "error_code"

# 两条的 catch-all 前缀——**两句不同字面**，别统一。
MEDIAKIT_ASR_FAILED_PREFIX: Final = "MediaKit ASR 失败："
WHISPER_ASR_FAILED_PREFIX: Final = "Whisper ASR 失败："

# 落资产时的 `model` 名。
MEDIAKIT_ASR_MODEL: Final = "mediakit-asr"
WHISPER_ASR_MODEL: Final = "whisper-asr"

# 控制器级 assert 那句。
EXACTLY_ONE_PATH_MESSAGE: Final = (
    "Exactly one of video_path or audio_path must be provided"
)

# `language` 的合法值。
ASR_LANGUAGE_VALUES: Final[tuple[str, ...]] = ("auto", "zh", "en")
DEFAULT_ASR_LANGUAGE: Final = "auto"

# `record_asset === false` 时 SRT 的去处。
SUBTITLE_INTERMEDIATES_SUBDIR: Final = internal_storage.internal_relative_subpath(
    "subtitle-intermediates"
)
SRT_EXTENSION: Final = ".srt"

# 唯一化的后缀上限与随机名长度
# ——同 `canvas/media_asset_record.py` 的口径。
MAX_DEDUP_SUFFIX: Final = 1_000
RANDOM_FILENAME_ID_LENGTH: Final = 12

# SRT 时间戳那一格。
MILLIS_PER_SECOND: Final = 1_000
MILLIS_PER_HOUR: Final = 3_600_000
MILLIS_PER_MINUTE: Final = 60_000
SRT_TIMESTAMP_DIGITS: Final = 2
SRT_MILLIS_DIGITS: Final = 3

# ── ASR 三条的 DTO 白名单──────────────────

ASR_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "audio_path",
        "language",
        "total_duration",
    }
)
ASR_MEDIAKIT_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "video_path",
        "audio_path",
        "language",
        "filename",
        "source_node_id",
        "record_asset",
    }
)
ASR_WHISPER_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "video_path",
        "audio_path",
        "filename",
        "source_node_id",
        "record_asset",
    }
)


def _js_is_in(value: Any, allowed: Sequence[str]) -> bool:
    """`@IsIn([...])`：值****在表里（字符串比较，不做大小写折叠）。"""
    return isinstance(value, str) and value in allowed


def _extract_asr_request(
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    """
    `AsrDto` 三条约束。

     次序照那两处（同 `_extract_concatenate_request` 的 Why）：属性序 ⇒
     `audio_path` → `language` → `total_duration`；每个属性上的校验器**反着注册**
     ⇒ `audio_path` 先报 `IsNotEmpty` 那句。

     ★ `total_duration` **只挂了 `@IsOptional()`**（ 那一块里没有
     `IsNumberdesign:type Number` 这一条**元数据**——DTO 校验器
     不拿它当校验器 ⇒ **任何类型都放行**，原样透传给云端。，不自己加校验。
    """
    audio_path = payload.get("audio_path")
    message = _check_not_empty("audio_path", audio_path)
    if message is not None:
        return None, message
    message = _check_string("audio_path", audio_path)
    if message is not None:
        return None, message

    language = payload.get("language")
    if not _optional_skip(language):
        message = _check_string("language", language)
        if message is not None:
            return None, message

    return (
        {
            "audio_path": audio_path,
            "language": language,
            "total_duration": payload.get("total_duration"),
        },
        None,
    )


def _extract_asr_mediakit_request(
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    """
    `AsrMediaKitDto` 六条约束。

     属性序：`video_path` → `audio_path` → `language` → `filename` → `source_node_id`
     → `record_asset`。前两个都是 `@IsOptional() @IsString()`；`language` 多一道
     `@IsIn(["auto","zh","en"])`；`filename` 是 `@IsString() @IsNotEmpty()`。
    """
    for property_name in ("video_path", "audio_path"):
        value = payload.get(property_name)
        if _optional_skip(value):
            continue
        message = _check_string(property_name, value)
        if message is not None:
            return None, message

    language = payload.get("language")
    if not _optional_skip(language):
        if not _js_is_in(language, ASR_LANGUAGE_VALUES):
            return None, MUST_BE_IN_TEMPLATE.format(
                property="language", values=", ".join(ASR_LANGUAGE_VALUES)
            )

    filename = payload.get("filename")
    message = _check_not_empty("filename", filename)
    if message is not None:
        return None, message
    message = _check_string("filename", filename)
    if message is not None:
        return None, message

    source_node_id = payload.get("source_node_id")
    if not _optional_skip(source_node_id):
        message = _check_string("source_node_id", source_node_id)
        if message is not None:
            return None, message

    record_asset = payload.get("record_asset")
    if not _optional_skip(record_asset):
        if not _js_is_boolean(record_asset):
            return None, MUST_BE_BOOLEAN_TEMPLATE.format(property="record_asset")

    return (
        {
            "video_path": payload.get("video_path"),
            "audio_path": payload.get("audio_path"),
            "language": language,
            "filename": filename,
            "source_node_id": source_node_id,
            "record_asset": record_asset,
        },
        None,
    )


def _extract_asr_whisper_request(
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    """
    `AsrWhisperDto` 五条约束——★ 与 `asr-mediakit` 那条的差别**只有一处**
     **没有 `language`**（那一块里零命中）。
    """
    for property_name in ("video_path", "audio_path"):
        value = payload.get(property_name)
        if _optional_skip(value):
            continue
        message = _check_string(property_name, value)
        if message is not None:
            return None, message

    filename = payload.get("filename")
    message = _check_not_empty("filename", filename)
    if message is not None:
        return None, message
    message = _check_string("filename", filename)
    if message is not None:
        return None, message

    source_node_id = payload.get("source_node_id")
    if not _optional_skip(source_node_id):
        message = _check_string("source_node_id", source_node_id)
        if message is not None:
            return None, message

    record_asset = payload.get("record_asset")
    if not _optional_skip(record_asset):
        if not _js_is_boolean(record_asset):
            return None, MUST_BE_BOOLEAN_TEMPLATE.format(property="record_asset")

    return (
        {
            "video_path": payload.get("video_path"),
            "audio_path": payload.get("audio_path"),
            "filename": filename,
            "source_node_id": source_node_id,
            "record_asset": record_asset,
        },
        None,
    )


def _assert_exactly_one_path(video_path: Any, audio_path: Any) -> bool:
    """
    控制器级 assert。

     `typeof x === "string" && x.length > 0` **两个方向都算**（空串＝没给）——
     同真同假都不过。

     ★ 服务层**另有一份**同义检查（／ 的 in-band
     `{ok:false,error:"Exactly one of video_path or audio_path must be provided"}`）
     走 HTTP 到不了（控制器先拦），但**留着**——它要能被**直接调用服务函数**的
     场景撞到。
    """
    has_video = isinstance(video_path, str) and len(video_path) > 0
    has_audio = isinstance(audio_path, str) and len(audio_path) > 0
    return has_video != has_audio


# ── SRT 组装──


def _js_math_round(value: float) -> int:
    """
    JS `Math.round`：`.5` **一律向上**（Python `round` 是银行家舍入，差在半毫秒上）。

     `secondsToSrtTimestamp` 里那一句是 `Math.round(clamped * 1e3)`——
     这一格，别用 Python 的 `round`（同族做法：`_normalize_duration` 也按三位小数舍入）。
    """
    return math.floor(value + 0.5)


def _seconds_to_srt_timestamp(seconds: float) -> str:
    """`secondsToSrtTimestamp`：`hh:mm:ss,mmm`，负数夹到 0。"""
    clamped = max(0.0, seconds)
    total_ms = _js_math_round(clamped * MILLIS_PER_SECOND)
    hours = total_ms // MILLIS_PER_HOUR
    minutes = (total_ms % MILLIS_PER_HOUR) // MILLIS_PER_MINUTE
    seconds_part = (total_ms % MILLIS_PER_MINUTE) // MILLIS_PER_SECOND
    millis = total_ms % MILLIS_PER_SECOND
    return (
        f"{hours:0{SRT_TIMESTAMP_DIGITS}d}:{minutes:0{SRT_TIMESTAMP_DIGITS}d}:"
        f"{seconds_part:0{SRT_TIMESTAMP_DIGITS}d},{millis:0{SRT_MILLIS_DIGITS}d}"
    )


def _cues_to_srt(cues: Sequence[tuple[float, float, str]]) -> str:
    """
    `cuesToSrt`——****：块间一个空行、收尾一个换行。

     `text(cue.text ?? "").replace(/\r\n/g, "\n").trim()`
     `\r\n` 折成 `\n`，两端去空白用**仓里的 `trim_text`**（JS 的 `trim`，不是 Python 的
     `strip`——两边空白集不同，本仓有机械闸钉着这件事）。
    """
    if not cues:
        return ""
    blocks = []
    for index, (start_sec, end_sec, text) in enumerate(cues):
        start_text = _seconds_to_srt_timestamp(start_sec)
        end_text = _seconds_to_srt_timestamp(end_sec)
        cleaned = trim_text((text if isinstance(text, str) else "").replace("\r\n", "\n"))
        blocks.append(f"{index + 1}\n{start_text} --> {end_text}\n{cleaned}\n")
    return "\n".join(blocks)


# ── SRT 落点（**本仓自定**：扩展名那一格，记录在案）──────────────


def _asr_srt_directory(workspace_dir: str, *, record_asset: Any) -> Path:
    """
    SRT 的去处：记录 ⇒ 本族输出目录；不记录 ⇒ 那个中间目录。

     ★ 两处口径：`record_asset === false` 那一支****
     ；另一支本族各条
     统一落 `output_files/media_editmedia_asset_record.py`
     的模块头），SRT 跟在同一条口径上。
    """
    directory = (
        Path(workspace_dir) / SUBTITLE_INTERMEDIATES_SUBDIR
        if record_asset is False
        else Path(workspace_dir) / MEDIA_EDIT_OUTPUT_SUBDIR
    )
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _unique_srt_path(directory: Path, filename: Any) -> Path:
    """
    `generatePathIn(dir, "srt", filename)`的 `.srt` 那一支。

     ★ 为什么不在这里调 `canvas.media_asset_record.generate_output_path`：那一件
     按 `file_type` 走通用 `EXT_MAP` 并自己选落点；本函数的落点目录已由调用方按
     `record_asset` 算好（中间目录／产物目录二选一），且只服务 `.srt` 这一格 ⇒
     这里按**同一条语义**补一个 `.srt` 版
     `sanitizeFilename` →（有名字）`wx` 独占建文件唯一化 ／（没名字）随机 12 位。
    """
    base_name = sanitize_filename(filename) if filename else ""
    if not base_name:
        return directory / (
            f"{str(uuid.uuid4())[:RANDOM_FILENAME_ID_LENGTH]}{SRT_EXTENSION}"
        )
    for index in range(MAX_DEDUP_SUFFIX + 1):
        name = (
            f"{base_name}{SRT_EXTENSION}"
            if index == 0
            else f"{base_name}_{index}{SRT_EXTENSION}"
        )
        candidate = directory / name
        try:
            handle = os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            continue
        os.close(handle)
        return candidate
    return directory / (
        f"{base_name}_{str(uuid.uuid4())[:RANDOM_FILENAME_ID_LENGTH]}{SRT_EXTENSION}"
    )


def _resolve_allow_absolute(workspace_dir: str, path_value: str) -> str:
    """
    `safeResolveAllowAbsolute`——**`asr` 专用**。

     绝对路径直接放行、相对路径仍走 `safeResolve`（越界 ⇒ 那句
     `Path traversal detected: <rel>` ⇒ 400）。与同族另外三条的
     `resolve_input_path`（只有相对那一半）**故意不同**——这一格差别是自带的。
    """
    from canvas.asset_center.workspace_path import WorkspacePaths

    return WorkspacePaths(os.fspath(workspace_dir)).safe_resolve_allow_absolute(
        path_value
    )


# ── 在线回收无主占位卡（建新卡之前顺手扫一遍，节流 30s）────────────
#
# 为什么挂在这里：冷加载的 sweep 只在进程第一次读画布时跑；应用保持打开时，那种
# "请求早死了、队列/账本也没归属"的占位卡会永远停在 generating。媒体编辑/ASR 每次
# **建占位卡之前**是天然的触发点：用户下一次编辑时顺手把旧幽灵卡清掉。
#
# 节流＝每服务实例 30 秒最多一次（`time.monotonic`）；不是后台定时器——本模块没有
# 生命周期承载，起 task 会留一条无人回收的幽灵链（记入送件记录的"未解/边界"）。
_ORPHAN_PLACEHOLDER_SWEEP_INTERVAL_SECONDS: Final = 30.0
_LAST_ORPHAN_PLACEHOLDER_SWEEP: "WeakKeyDictionary[Any, float]" = WeakKeyDictionary()


async def _read_generation_ownership_for(
    service: Any,
) -> Any:
    return await read_generation_ownership_snapshots(
        workspace_base_dir=service.workspace_dir,
        queue_root_dir=default_generation_queue_root(),
    )


def _resolve_queue_idle_probe() -> Any:
    """本地轨才探 ComfyUI `/queue`；云轨/替身没有这个口 ⇒ `None`（不探）。

    Why 只有本地轨：编辑队列在 ComfyUI（18188）；云轨的任务不在那儿，探它没有意义。
    测试里 `resolve_media_editor` 被换成替身（无 `queue_is_idle`）⇒ 自动不探。
    """
    try:
        editor = resolve_media_editor()
    except Exception:  # noqa: BLE001 —— 选轨错误该由真正的编辑跳去报，这里不抢
        return None
    probe = getattr(editor, "queue_is_idle", None)
    return probe if callable(probe) else None


async def _sweep_orphan_placeholders(service: Any) -> None:
    """best-effort：回收无主占位卡。**任何失败都不许挡住这次编辑**。"""
    now = time.monotonic()
    last = _LAST_ORPHAN_PLACEHOLDER_SWEEP.get(service)
    if last is not None and now - last < _ORPHAN_PLACEHOLDER_SWEEP_INTERVAL_SECONDS:
        return
    _LAST_ORPHAN_PLACEHOLDER_SWEEP[service] = now
    try:
        result = await reclaim_orphan_placeholders(
            service,
            read_ownership=lambda: _read_generation_ownership_for(service),
            queue_is_idle=_resolve_queue_idle_probe(),
        )
        if result.get("reclaimedNodeIds"):
            logger.warning(
                "[canvas-placeholder] swept orphan placeholder(s) before add: %s",
                ",".join(str(value) for value in result["reclaimedNodeIds"]),
            )
    except Exception:  # noqa: BLE001 —— 清扫是旁路，编辑本身不许因它失败
        logger.warning("orphan placeholder sweep failed (best-effort)", exc_info=True)


# ── 占位卡三态（`addPlaceholder`／`cleanupPlaceholder`／`failPlaceholder`）──


async def _asr_add_placeholder(
    service: Any, *, source_node_id: Any, model: str
) -> str | None:
    """
    `addPlaceholder({sourceNodeId, prompt:"", model, mediaType:"file"})`
     ——**失败只 warn 折 null**。

     ★ 成功建卡后记录为本进程在途（`claim_placeholder_in_flight`）——运行期
     回收看到它就不动。收尾的 cleanup/fail 两个助手统一释放。
    """
    if source_node_id is None or source_node_id == "":
        return None
    await _sweep_orphan_placeholders(service)
    try:
        placeholder_id = await add_placeholder(
            service,
            source_node_id=source_node_id,
            prompt="",
            model=model,
            media_type="file",
        )
    except Exception as error:  # noqa: BLE001 —— 这一格是 `.catch(warn → null)`
        logger.warning("addPlaceholder failed: %s", error)
        return None
    claim_placeholder_in_flight(service, placeholder_id)
    return placeholder_id


async def _asr_cleanup_placeholder(service: Any, placeholder_id: str | None) -> None:
    """
    `cleanupPlaceholder`。

     ★ 清理失败不再只 warn——占位卡会永远停在 generating。这里升级成**转错误态**
     （显式终态 + ERROR 日志）；转错误态也失败时留一条 ERROR（带 exc_info），不静默。
    """
    if placeholder_id is None:
        return
    try:
        await cleanup_placeholder(service, placeholder_id)
    except Exception as error:  # noqa: BLE001 —— 这一格是 `.catch(warn)`
        logger.error(
            "cleanupPlaceholder failed for %s: %s——升级为错误态", placeholder_id, error,
            exc_info=True,
        )
        await _asr_fail_placeholder(
            service,
            placeholder_id,
            f"占位卡清理失败（{error}）；结果已产出，可删除此卡后重新生成。",
        )
    finally:
        release_placeholder_in_flight(service, placeholder_id)


async def _asr_fail_placeholder(
    service: Any, placeholder_id: str | None, message: str
) -> None:
    """`failPlaceholder(placeholderId, errorMessage)`——失败只 warn。"""
    if placeholder_id is None:
        return
    try:
        await fail_placeholder(service, placeholder_id, message)
    except Exception as error:  # noqa: BLE001 —— 这一格是 `.catch(warn)`
        logger.error(
            "failPlaceholder failed for %s: %s——占位卡可能停在 generating",
            placeholder_id,
            error,
            exc_info=True,
        )
    finally:
        release_placeholder_in_flight(service, placeholder_id)


async def _fail_placeholder_on_cancel(service: Any, placeholder_id: Any) -> None:
    """`CancelledError` 专用收尾：shield 住写回，再把取消继续上抛。

    Why 不能直接 `await _asr_fail_placeholder`：任务已被取消，下一拍 `await` 会再次
    拿到 `CancelledError`、把写回打断。`asyncio.shield` 让写回跑完自己的协程；外层
    仍然 rethrow 取消（取消语义不吞）。
    """
    if placeholder_id is None:
        return
    try:
        await asyncio.shield(
            _asr_fail_placeholder(service, placeholder_id, "请求已取消（生成未完成）")
        )
    except Exception:  # noqa: BLE001 —— 取消收尾是 best-effort，不许盖掉原取消
        logger.error(
            "cancel cleanup failed for placeholder %s", placeholder_id, exc_info=True
        )


# ── 三条服务方法 ────────────────────────────────────────────────────────


def _word_to_wire(word: AsrWord) -> dict[str, Any]:
    """语音识别回体里那个词的形状。"""
    return {"word": word.word, "start": word.start, "end": word.end}


def _segment_to_wire(segment: AsrSegment) -> dict[str, Any]:
    """
    语音识别回体里那个段的形状。

     ★ 键名是 `segment_description`，不是 `text`——那一行
     就这么写（`segment_description: seg.text`）。
    """
    return {
        "start": segment.start,
        "end": segment.end,
        "segment_description": segment.text,
        "words": [_word_to_wire(word) for word in segment.words],
    }


async def asr(
    service: Any,
    *,
    audio_path: str,
    language: Any,
    total_duration: Any,
) -> dict[str, Any]:
    """
    解析（**允许绝对路径**）→ 选轨 → 转写 → 回体。

     这条**不落盘、不记录**——回体就是全部产物。失败往上抛（路由层翻状态码）。

     ★ 这一跳**没有包在 try 里** ⇒
     越界是**抛**（400），不是 in-band —— 与另外两条相反（那两条的 `safeResolve`
     在 try 内，越界也变 in-band 201）。
    """
    resolved = _resolve_allow_absolute(os.fspath(service.workspace_dir), audio_path)
    transcriber = resolve_asr_transcriber()
    transcript = await transcriber.transcribe(
        AsrJob(
            media_path=resolved,
            is_video=False,
            language=language,
            total_duration=total_duration,
            route=ROUTE_EDIT_ASR,
        )
    )
    content: dict[str, Any] = {
        OK_KEY: True,
        "text": transcript.text,
        "segments": [_segment_to_wire(segment) for segment in transcript.segments],
    }
    # ★ 云轨没回 provider 时该值是 `undefined` ⇒ 序列化把这个键
    # **整个丢掉**（不是回 `null`）。
    if transcript.provider is not None:
        content["provider"] = transcript.provider
    # ★ 本地轨回的 `language` 是**生效的 culture**（如 `zh-CN`）。这一跳
    # 不回 language；本仓只在拿得到生效值时补这一格——云轨没有 ⇒ 键整个不在
    # （与上面 `provider` 同一口径：不拿 `null` 冒充"知道"）。
    if transcript.language is not None:
        content["language"] = transcript.language
    return content


async def _asr_record_srt(
    service: Any,
    *,
    relative_path: str,
    source_node_id: Any,
    input_rel_path: str,
    duration: Any,
) -> bool:
    """
    `recordSrtAsset`：记录 SRT。

     依赖边只有一条：`{parent_path: <输入那条路径>, role: Source, input_index: 0}`
     。

     ★ **本仓（记录）**：入册九字段（`model` / `duration` / `params.language`
     等）；本仓的固化件 `canvas.media_asset_record.MediaAssetRecorder.record` 把它折成
     本族共用的那份 metadata（同族定案 3，`voice_isolation.py` 模块头）。
     返回"记录成功与否"，好让占位卡走 `cleanup` 还是 `fail`。
    """
    del duration  # 折进固化件那份 metadata 里（见上）
    outcome = await _recorder(service).record(
        relative_path=relative_path,
        source_node_id=source_node_id,
        dependencies=[
            {
                "parent_path": input_rel_path,
                "role": ASSET_ROLE_SOURCE,
                "input_index": 0,
            }
        ],
    )
    return bool(getattr(outcome, "enrolled", False))


def _srt_cues(transcript: AsrTranscript) -> list[tuple[float, float, str]]:
    """
    段 → `(startSec, endSec, text)`，并过**那道过滤**。

     ★ 过滤放两层（记录）：适配器那一层对应服务里的 `.filter(…)`；这里再留一份
     ——**本地轨的引擎没有这一步**，它回的段可能零长或空文本，直接进 SRT 会写出
     `00:00:00,000 --> 00:00:00,000` 那种空块（"快乐路径"的反面）。
    """
    cues: list[tuple[float, float, str]] = []
    for segment in transcript.segments:
        text = segment.text if isinstance(segment.text, str) else ""
        if segment.end > segment.start and len(text) > 0:
            cues.append((segment.start, segment.end, text))
    return cues


async def _asr_write_srt(
    service: Any,
    *,
    filename: Any,
    record_asset: Any,
    cues: Sequence[tuple[float, float, str]],
) -> str:
    """写 SRT 落盘，回**工作区相对 POSIX 路径**。"""
    workspace_dir = os.fspath(service.workspace_dir)
    # Why 挪线程：目录拼装带 `mkdir`，是同步盘调用；本函数在 ASR 路由链上
    # 跑在事件循环线程，慢盘会卡住整条循环。
    directory = await asyncio.to_thread(
        _asr_srt_directory, workspace_dir, record_asset=record_asset
    )
    output_path = _unique_srt_path(directory, filename)
    await asyncio.to_thread(_write_text, str(output_path), _cues_to_srt(cues))
    return to_workspace_relative(workspace_dir, output_path)


async def asr_media_kit(
    service: Any,
    *,
    video_path: Any,
    audio_path: Any,
    language: Any,
    filename: Any,
    source_node_id: Any,
    record_asset: Any,
) -> dict[str, Any]:
    """语音识别（媒体工具箱）服务方法——**失败一律 in-band**。"""
    is_audio = bool(audio_path)
    input_rel_path = audio_path if is_audio else video_path
    if not input_rel_path:
        # 服务层那一份：走 HTTP 到不了（控制器先拦），留着。
        return {
            OK_KEY: False,
            ERROR_KEY: EXACTLY_ONE_PATH_MESSAGE,
            ERROR_CODE_KEY: BACKEND_ERROR_CODE,
        }
    placeholder_id = await _asr_add_placeholder(
        service, source_node_id=source_node_id, model=MEDIAKIT_ASR_MODEL
    )
    try:
        resolved = resolve_input_path(
            os.fspath(service.workspace_dir), input_rel_path
        )
        transcript = await resolve_asr_transcriber().transcribe(
            AsrJob(
                media_path=resolved,
                is_video=not is_audio,
                language=language,
                pipeline=PIPELINE_MEDIAKIT,
                route=ROUTE_EDIT_ASR_MEDIAKIT,
            )
        )
        relative_path = await _asr_write_srt(
            service,
            filename=filename,
            record_asset=record_asset,
            cues=_srt_cues(transcript),
        )
        should_record = record_asset is not False
        recorded = False
        if should_record:
            recorded = await _asr_record_srt(
                service,
                relative_path=relative_path,
                source_node_id=source_node_id,
                input_rel_path=input_rel_path,
                duration=transcript.duration,
            )
        if not should_record or recorded:
            await _asr_cleanup_placeholder(service, placeholder_id)
        else:
            await _asr_fail_placeholder(
                service, placeholder_id, "MediaKit ASR 成功但资产入册失败"
            )
        content: dict[str, Any] = {OK_KEY: True, PATH_KEY: relative_path}
        # `durationresult.duration`，`undefined` 时
        # `JSON.stringify` 把这个键**整个丢掉** ⇒ 不是数字就不写这个键。
        if isinstance(transcript.duration, (int, float)) and not isinstance(
            transcript.duration, bool
        ):
            content["duration"] = transcript.duration
        return content
    except AssetCenterHttpError:
        # ★ 这一格也在 try 里⇒ 走 catch-all
        # 变 in-band，**不是** 400 —— 与同族另外三条相反，别"统一"。
        raise
    except AsrInBandError as error:
        await _asr_fail_placeholder(service, placeholder_id, str(error))
        return {
            OK_KEY: False,
            ERROR_KEY: str(error),
            ERROR_CODE_KEY: BACKEND_ERROR_CODE,
        }
    except asyncio.CancelledError:
        await _fail_placeholder_on_cancel(service, placeholder_id)
        raise
    except Exception as error:  # noqa: BLE001 —— 这一格是 catch-all
        message = str(error)
        logger.error("MediaKit ASR failed: %s", message, exc_info=True)
        await _asr_fail_placeholder(service, placeholder_id, message)
        return {
            OK_KEY: False,
            ERROR_KEY: f"{MEDIAKIT_ASR_FAILED_PREFIX}{message}",
            ERROR_CODE_KEY: BACKEND_ERROR_CODE,
        }


async def asr_whisper(
    service: Any,
    *,
    video_path: Any,
    audio_path: Any,
    filename: Any,
    source_node_id: Any,
    record_asset: Any,
) -> dict[str, Any]:
    """
    语音识别（Whisper）服务方法——与媒体工具箱那条三处不同
     **无 `language`**、catch-all 前缀不同字面
     `duration` 取自**本地探输入**。
    """
    is_audio = bool(audio_path)
    input_rel_path = audio_path if is_audio else video_path
    if not input_rel_path:
        return {
            OK_KEY: False,
            ERROR_KEY: EXACTLY_ONE_PATH_MESSAGE,
            ERROR_CODE_KEY: BACKEND_ERROR_CODE,
        }
    placeholder_id = await _asr_add_placeholder(
        service, source_node_id=source_node_id, model=WHISPER_ASR_MODEL
    )
    try:
        resolved = resolve_input_path(os.fspath(service.workspace_dir), input_rel_path)
        transcript = await resolve_asr_transcriber().transcribe(
            AsrJob(
                media_path=resolved,
                is_video=not is_audio,
                # ★ 这一格是**空串**——
                # `??` 只挡 null ⇒ 空串一路传到云端。别写成 None（那是另一格）。
                language="",
                total_duration=0,
                pipeline=PIPELINE_AUDIO,
                route=ROUTE_EDIT_ASR_WHISPER,
            )
        )
        relative_path = await _asr_write_srt(
            service,
            filename=filename,
            record_asset=record_asset,
            cues=_srt_cues(transcript),
        )
        # duration 是**探本地输入**那一路：探不出 ⇒ 不写这个键。
        resolved_duration: float | None = None
        try:
            info = await probe_media(resolved)
            duration = info.get("duration")
            if isinstance(duration, (int, float)) and not isinstance(duration, bool):
                if duration > 0:
                    resolved_duration = float(duration)
        except Exception as error:  # noqa: BLE001 —— 这一格 warn 后继续
            logger.warning("Probe input duration failed: %s", error)
        should_record = record_asset is not False
        recorded = False
        if should_record:
            recorded = await _asr_record_srt(
                service,
                relative_path=relative_path,
                source_node_id=source_node_id,
                input_rel_path=input_rel_path,
                duration=resolved_duration,
            )
        if not should_record or recorded:
            await _asr_cleanup_placeholder(service, placeholder_id)
        else:
            await _asr_fail_placeholder(
                service, placeholder_id, "Whisper ASR 成功但资产入册失败"
            )
        content: dict[str, Any] = {OK_KEY: True, PATH_KEY: relative_path}
        if resolved_duration is not None:
            content["duration"] = resolved_duration
        return content
    except AsrInBandError as error:
        await _asr_fail_placeholder(service, placeholder_id, str(error))
        return {
            OK_KEY: False,
            ERROR_KEY: str(error),
            ERROR_CODE_KEY: BACKEND_ERROR_CODE,
        }
    except asyncio.CancelledError:
        await _fail_placeholder_on_cancel(service, placeholder_id)
        raise
    except Exception as error:  # noqa: BLE001 —— 这一格是 catch-all
        message = str(error)
        logger.error("Whisper ASR failed: %s", message, exc_info=True)
        await _asr_fail_placeholder(service, placeholder_id, message)
        return {
            OK_KEY: False,
            ERROR_KEY: f"{WHISPER_ASR_FAILED_PREFIX}{message}",
            ERROR_CODE_KEY: BACKEND_ERROR_CODE,
        }


# ── ASR 三条的路由层 ────────────────────────────────────────────────────


def _map_asr_error(error: BaseException) -> JSONResponse:
    """
    这一族的失败面（**与另外两条相反**：这条抛、带状态码）。

     - 没配（云凭据／未知轨名）⇒ 500 ＋ `ASR_UNAVAILABLE` ＋ 那句能照着做的（本仓新增状态
     对应物是同族的 `FFMPEG_UNAVAILABLE`）
     - 那一跳失败 ⇒ **云/本地那个状态码原样出网** ＋ `{ok:false,error}`
     - 其余（含 ffmpeg 那一族）⇒ 走同族既有的 `_map_error`。
    """
    if isinstance(error, AsrNotConfiguredError):
        logger.error("ASR 这一跳跑不起来：%s", error)
        return JSONResponse(
            status_code=500,
            content={"code": ASR_UNAVAILABLE_CODE, "message": str(error)},
        )
    if isinstance(error, AsrUpstreamError):
        logger.error("ASR 服务失败（状态码 %s）：%s", error.status_code, error)
        return JSONResponse(
            status_code=error.status_code,
            content={OK_KEY: False, ERROR_KEY: str(error)},
        )
    if isinstance(error, AsrError):
        logger.error("ASR 失败：%s", error, exc_info=True)
        return JSONResponse(
            status_code=500,
            content={"code": ASR_FAILED_CODE, "message": str(error)},
        )
    return _map_error(error)


@router.post(ASR_ROUTE, status_code=status.HTTP_201_CREATED)
async def asr_route(request: Request) -> Response:
    """`POST /api/edit/asr`。"""
    payload, failure = await _read_payload(request)
    if failure is not None:
        return failure
    unknown = _unknown_property(payload, ASR_FIELDS)
    if unknown is not None:
        return _bad_request(INVALID_REQUEST_CODE, unknown)
    body, message = _extract_asr_request(payload)
    if body is None or message is not None:
        return _bad_request(INVALID_REQUEST_CODE, message or "")
    try:
        content = await asr(
            request.app.state.canvas_service,
            audio_path=body["audio_path"],
            language=body["language"],
            total_duration=body["total_duration"],
        )
    except (
        AssetCenterHttpError,
        AsrError,
        FfmpegError,
        AsyncSemaphoreError,
    ) as error:
        return _map_asr_error(error)
    return content


@router.post(ASR_MEDIAKIT_ROUTE, status_code=status.HTTP_201_CREATED)
async def asr_media_kit_route(request: Request) -> Response:
    """
    `POST /api/edit/asr-mediakit`。

     ★ 控制器级 assert 在**体校验之后、服务之前**。
    """
    payload, failure = await _read_payload(request)
    if failure is not None:
        return failure
    unknown = _unknown_property(payload, ASR_MEDIAKIT_FIELDS)
    if unknown is not None:
        return _bad_request(INVALID_REQUEST_CODE, unknown)
    body, message = _extract_asr_mediakit_request(payload)
    if body is None or message is not None:
        return _bad_request(INVALID_REQUEST_CODE, message or "")
    if not _assert_exactly_one_path(body["video_path"], body["audio_path"]):
        return _bad_request(INVALID_REQUEST_CODE, EXACTLY_ONE_PATH_MESSAGE)
    content = await asr_media_kit(
        request.app.state.canvas_service,
        video_path=body["video_path"],
        audio_path=body["audio_path"],
        language=body["language"],
        filename=body["filename"],
        source_node_id=body["source_node_id"],
        record_asset=body["record_asset"],
    )
    # ★ 201 ＋ in-band（成功与失败**都是 201**）——状态码由装饰器唯一持有。
    return content


@router.post(ASR_WHISPER_ROUTE, status_code=status.HTTP_201_CREATED)
async def asr_whisper_route(request: Request) -> Response:
    """`POST /api/edit/asr-whisper`。"""
    payload, failure = await _read_payload(request)
    if failure is not None:
        return failure
    unknown = _unknown_property(payload, ASR_WHISPER_FIELDS)
    if unknown is not None:
        return _bad_request(INVALID_REQUEST_CODE, unknown)
    body, message = _extract_asr_whisper_request(payload)
    if body is None or message is not None:
        return _bad_request(INVALID_REQUEST_CODE, message or "")
    if not _assert_exactly_one_path(body["video_path"], body["audio_path"]):
        return _bad_request(INVALID_REQUEST_CODE, EXACTLY_ONE_PATH_MESSAGE)
    content = await asr_whisper(
        request.app.state.canvas_service,
        video_path=body["video_path"],
        audio_path=body["audio_path"],
        filename=body["filename"],
        source_node_id=body["source_node_id"],
        record_asset=body["record_asset"],
    )
    return content


# ══════════════════════════════════════════════════════════════════════
# 图片编辑族 8 条（卡 1–卡 8，`POST /api/edit/<slug>`）
# ══════════════════════════════════════════════════════════════════════
#
# | 路由 | 操作 | 装饰器 | DTO | 服务 |
# |---|---|---|---|---|
# | `POST /api/edit/lip-sync` | 卡 1 | | `LipSyncDto` | 口型同步服务方法 |
# | `POST /api/edit/enhance-image` | 卡 2 | | `EnhanceImageMediaKitDto` | 图片增强服务方法 |
# | `POST /api/edit/erase` | 卡 3 | | `EraseDto` | 擦除服务方法 |
# | `POST /api/edit/redraw` | 卡 4 | | `RedrawDto` | 重绘服务方法 |
# | `POST /api/edit/outpaint` | 卡 5 | | `OutpaintDto` | 扩图服务方法 |
# | `POST /api/edit/move-object` | 卡 6 | | `MoveObjectDto` ★**本仓已改**：单图＋位置描述 | 移动对象服务方法 |
# | `POST /api/edit/remove-background` | 卡 7 | | `RemoveBackgroundDto` | 去背景服务方法 |
# | `POST /api/edit/layer-decompose` | 卡 8 | | `LayerDecomposeDto` | 图层分解服务方法 |
#
# ## ★ 唯一一条**不再 DTO** 的口：卡 6 移物
#
# 用户定稿「文字描述位置＋单图」：`image_paths` 恰 1 条源图、新增 `prompt`
# （必填、trim 后非空、≤500）。两图语义（选区示意图＋源图）作废；DTO 的
# 那一格改在 `_extract_move_object_request`，撤法见
# `MOVE_OBJECT_IMAGE_COUNT` 的注释。
#
# ★ 第二处**只增不改**的：卡 3 擦除新增**可选** `prompt`
# 。Why：产品默认轨切到 FLUX3 无框擦除后，提示词
# 就是唯一的擦除目标。**只有用户输入才进 params**；缺省/空白由本地适配器在货单
# 声明 `prompt` 的工作流上补默认句（默认句不作为 ignored 上屏；真被消费时 applied
# 报 prompt）。其余七格仍，缺省语义（框是必填域内闸、500 出网）不变。
# 撤法＝删 `ERASE_FIELDS` 的 `"prompt"`、删提取/服务/路由那三处传参、
# 前端 `buildEraseCardBody` 不再发该键。
#
# 除这两处外，其余六条仍。
#
# ## ★★ 失败面：这 8 条**全抛 ⇒ 500**（与同族的 4 条「后置」**相反**，别抄成一份）
#
# 边界那一段把 12 条劈成两半：
#
# - **8 条要做（本段）**：方法内没有 in-band 兜底 ⇒ 出网**一律 500**；
# - **4 条后置**（`super-resolution`／`enhance-video-mediakit`／
#   `video-upscale`／`erase-subtitle-mediakit`）：**全 in-band ⇒ 201
#   ＋ `{ok:false,…}`**，且键数**逐处不同**（卡 9＝2／卡 10＝3,3,4／卡 11＝4／卡 12＝3）。
#   ⇒ 那四条**待接线**（插头位置在 `canvas/media_editor.py` 的记录表里）。
#
# ★ 500 的**体**逐卡不同
#
# | 卡 | 失败体 | |
# |---|---|---|
# | 1 `lip-sync`／8 `layer-decompose` | **裸抛** ⇒ 落**框架兜底** | ／ → 框架兜底 |
# | 2–7 图片编辑六条 | `{ok:false,error,user_message}` @500（`error` 前缀＝逐卡的 `label`） | |
#
# ⚠️ 两条裸抛的**兜底体形状**在两家框架里不一样：一家是 JSON
# `{"statusCode":500,"message":"Internal server error"}`，
# 本仓 ＝ **纯文本** `Internal Server Error`。这是**全局**的事
# （没有全局异常处理器），本包改不了 ⇒ **记录在案**，**不许**自己现编一个
# 与另一家同形的兜底体。
#
# 越界（`AssetCenterHttpError`）那一格不属"500 的体"：照本仓既有面走 `_map_error`（400）。
#
# ## 执行体那一层是**本仓自定**（选轨缝）
#
# 8 条都过 `canvas.media_editor.resolve_media_editor()`（env `MEDIA_EDIT_PROVIDER`）——
# 12 条各自直连云路（端点走随包配置的兜底字面），**没有**这一层。缝的形状与"再开第三个口"这件事
# 全写在 `canvas/media_editor.py` 的模块头（★ 第三口**待裁**，见本文件）。
#
# ## 本包**没做**的一格（记录在案，不假装做了）
#
# 1. **`activeGenerations` 一族**：本仓树无对应件 ⇒ 不落。
#
# ★ **`resolveSourceImagePathsFromNode`**那一半已
# 补上**同目的**的一格：data URI 那几条（卡 3/4/5/6）在 `_image_edit` 成功之后从
# 源卡的 `data.path` 补一条 `{parent_path, role: "source", input_index: 0}` 依赖行。
# 那个函数的**方法体仍未逐行读**（它还要解析画布引用 URI/项目资产），这里只做
# 画布上已有源卡这一种；canvas 派生边不补。

from canvas.generation_task_card import GENERATION_TASK_REQUEST_DATA_KEYS  # noqa: E402
from canvas.media_editor import (  # noqa: E402
    INPUT_ROLE_AUDIO,
    INPUT_ROLE_MASK,
    INPUT_ROLE_REFERENCE,
    INPUT_ROLE_SOURCE,
    MEDIA_TYPE_EXTENSIONS,
    MEDIA_TYPE_IMAGE,
    MEDIA_TYPE_VIDEO,
    OPERATION_ENHANCE_IMAGE,
    OPERATION_ERASE,
    OPERATION_VIDEO_UPSCALE,
    OPERATION_LAYER_DECOMPOSE,
    OPERATION_LIP_SYNC,
    OPERATION_MOVE_OBJECT,
    OPERATION_OUTPAINT,
    OPERATION_REDRAW,
    OPERATION_REMOVE_BACKGROUND,
    OPERATION_SUPER_RESOLUTION,
    OPERATION_TEXT_EDIT,
    TRACK_CLOUD,
    MediaEditError,
    MediaEditInvalidInputError,
    MediaEditJob,
    MediaEditResult,
    MediaEditUnsupportedError,
    MediaInput,
    allocate_output_path,
    require_runnable_operation,
    resolve_media_editor,
)
from canvas.nodes_group import add_nodes_and_group  # noqa: E402

LIP_SYNC_ROUTE: Final = "/api/edit/lip-sync"
ENHANCE_IMAGE_ROUTE: Final = "/api/edit/enhance-image"
ERASE_ROUTE: Final = "/api/edit/erase"
REDRAW_ROUTE: Final = "/api/edit/redraw"
OUTPAINT_ROUTE: Final = "/api/edit/outpaint"
MOVE_OBJECT_ROUTE: Final = "/api/edit/move-object"
# ★ **本仓新增**的第 11 条产品口。
TEXT_EDIT_ROUTE: Final = "/api/edit/text-edit"
REMOVE_BACKGROUND_ROUTE: Final = "/api/edit/remove-background"
LAYER_DECOMPOSE_ROUTE: Final = "/api/edit/layer-decompose"

# ── 图片编辑六条的失败体：三键 ＋ 逐卡的 `label` ─────────────────
#
# 失败体没有 `code` 这一格⇒ 本仓本族**不再另开
# `MEDIA_EDIT_UNAVAILABLE` 那个码**：`label` 与那句能照着做的
# 一并进三键体（见 `_image_edit_error_response`）。

OK_FALSE: Final = False  # `ok: false`
USER_MESSAGE_KEY: Final = "user_message"

# 失败句模板 `{label} failed: {message}` 里的 `label`——
# **逐卡不同**，见每行。★ 与 `MODEL_*`（占位卡上写的模型显示名）
# **不是一回事**，别拿混。
IMAGE_EDIT_LABEL_ENHANCE_IMAGE: Final = "Image enhance"
IMAGE_EDIT_LABEL_ERASE: Final = "Image erase"
IMAGE_EDIT_LABEL_REDRAW_NANO: Final = "Image redraw"
IMAGE_EDIT_LABEL_REDRAW_SEEDREAM: Final = "Image redraw"
IMAGE_EDIT_LABEL_OUTPAINT: Final = "Image outpaint"
IMAGE_EDIT_LABEL_MOVE_OBJECT: Final = "Image move-object"
# ★ 本仓新增口——label 自定，形状同本族
# `"<label> failed: <msg>"`（测试按 `Text Edit failed: …` 钉住）。
IMAGE_EDIT_LABEL_TEXT_EDIT: Final = "Text Edit"
IMAGE_EDIT_LABEL_REMOVE_BACKGROUND: Final = "Image remove background"

# 卡 4 分岔键那一眼的值
# 与 `REDRAW_MODELS[1]` 同一个值，这里给"单点比对 ＋ 选 label"起个名字（禁魔法字符串）。
REDRAW_MODEL_SEEDREAM: Final = "seedream_5_pro"

# ── DTO 校验器的另外五张模板──────────────────

MUST_BE_NUMBER_TEMPLATE: Final = (
    "{property} must be a number conforming to the specified constraints"
)
# ★ 没有 `must be an array` 那一张：`@IsArray()` 与 `@ArrayMinSize/@ArrayMaxSize` 的
# 注册序（反序）决定了非数组**先**撞上 size 那两张里的第一张（`arrayMaxSize` 对非数组
# 也回 false，）⇒ 本仓只报**第一条消息**，"不是数组"这一句**轮不到**
# （同族做法：`media_edit.py` 里 `ConcatenateDto` 那段注释的同一格）。
ARRAY_MAX_SIZE_TEMPLATE: Final = (
    "{property} must contain no more than {maximum} elements"
)
MAX_TEMPLATE: Final = "{property} must not be greater than {maximum}"
MIN_TEMPLATE: Final = "{property} must not be less than {minimum}"
MAX_LENGTH_TEMPLATE: Final = (
    "{property} must be shorter than or equal to {count} characters"
)
NESTED_OBJECT_TEMPLATE: Final = (
    "nested property {property} must be either object or array"
)

# ── 值域表──────────────────────────────────────────

IMAGE_EDIT_RESOLUTIONS: Final[tuple[str, ...]] = ("1K", "2K", "4K")
ENHANCE_IMAGE_TOOL_VERSIONS: Final[tuple[str, ...]] = (
    "standard",
    "professional",
    "max",
)
REDRAW_MODELS: Final[tuple[str, ...]] = ("nano_banana", "seedream_5_pro")

# `NormalizedBBoxDto` 的那条判据：**千分整数 0–999**——
# 与后置那条 `erase-subtitle-mediakit` 的 0–1 浮点
# 是**两套判据**，别混。
NORMALIZED_BBOX_FIELDS: Final[tuple[str, ...]] = ("x1", "y1", "x2", "y2")
NORMALIZED_BBOX_MIN: Final = 0
NORMALIZED_BBOX_MAX: Final = 999

MAX_ERASE_REGIONS: Final = 32
# ★ 用户定稿：移物改成**单图＋位置描述**——`image_paths` 恰 **1** 条源图
# （ `ArrayMinSize(2) + ArrayMaxSize(2)`，两图＝选区示意图＋
# 源图；那条语义**作废**）。撤法＝改回 2、去掉 `prompt` 字段、前端恢复 blocked
# （见 `web/src/edit/mediaEditOps.ts` 移物那一节与 `canvas/media_editor.py` 的记录）。
MOVE_OBJECT_IMAGE_COUNT: Final = 1
# 位置描述上限（前端 `MOVE_OBJECT_PROMPT_MAX_LENGTH` 同一数值；两处各钉一次测试）。
MOVE_OBJECT_PROMPT_MAX_LENGTH: Final = 500

# ── 扩图产品路径的 offsets ─────────────────────────
#
# ## 为什么路由要多收四格
#
# SDXL 扩图（`sdxl_inpaint_outpaint`）的输出尺寸由**扩边量**决定：
# `ImagePadForOutpaint.left/top/right/bottom` 直接写进提交图，
# `ImageCompositeMasked.x/y` 必须等于 `left/top`（源区逐像素回贴）。
# 早期路径（增补之前）是前端把原图贴到白底画布再整张发——模型会把白边
# 当成源图内容二次扩边，且白边烧进源区。⇒ 现在前端只发**原图 ＋ 四个扩边量**，
# 路由**只校验与透传**（扩边由前端按用户框算，路由不重算）。
#
# 字段名取 `offset_*` 而不是 `pad_*`：它们是"原图相对目标画布的四个偏移"，
# 落点由货单映射到 pad/composite 两处（见 `sdxl_inpaint_outpaint.manifest.json`）。
OUTPAINT_OFFSET_FIELDS: Final[tuple[str, ...]] = (
    "offset_left",
    "offset_top",
    "offset_right",
    "offset_bottom",
)
# `InpaintModelConditioning` 把像素居中裁到 8 的倍数 ⇒ 扩边量不是 8 的倍数时
# 回贴会错位（源区仍逐像素，但位置会差 ≤3px）。四个量一律按 8 对齐。
OUTPAINT_OFFSET_ALIGNMENT: Final = 8
# ★ 原定案：输出最长边 ≤1536（**历史记录，保留不删**）。
# ★ 用户更正：1536 判的是**输出短边**，且产品短边 1536 由**前端权威**
#（前端量得到源图，也负责把短边 >1536 的源图等比缩到 1536）；路由不知道源图尺寸，
# 原来拿 1536 挡单格/单侧之和会误伤前端合法请求（1000×100 左右各 1.5x ⇒ offset 约 1500；
# 100×2000 上下 1.5x ⇒ 3000）。⇒ 路由这两道只防**荒唐值**，放宽到 8000 并按语义改名。
MAX_OUTPAINT_OFFSET_PX: Final = 8000
MAX_OUTPAINT_OFFSET_SUM_PX: Final = 8000
OUTPAINT_OFFSET_MULTIPLE_TEMPLATE: Final = "{property} must be a multiple of 8"
OUTPAINT_OFFSET_TOGETHER_MESSAGE: Final = (
    "offset_left/offset_top/offset_right/offset_bottom must be provided together"
)

# ── 落资产时的 `model` 名与分组标签──────────────
#
# 落资产时的模型显示名与失败句里的 `label` 不是一回事：
# 占位卡上写的是**前者**，错误句里用的是**后者**。

MODEL_ENHANCE_IMAGE: Final = "Super Resolution"
MODEL_ERASE: Final = "Erase"
MODEL_REDRAW: Final = "Redraw"
MODEL_OUTPAINT: Final = "Outpaint"
MODEL_MOVE_OBJECT: Final = "Move Object"
# ★ 本仓新增口；只用于占位卡上屏。
MODEL_TEXT_EDIT: Final = "Text Edit"
MODEL_REMOVE_BACKGROUND: Final = "Remove Background"
MODEL_LAYER_DECOMPOSE: Final = "seedream-5-layer-decompose"

LAYER_DECOMPOSE_GROUP_LABEL: Final = "图层拆分"
LAYER_DECOMPOSE_GROUP_LAYOUT: Final = "grid"

# ── 域内闸那两句──
#
# ★ 两句都是**抛**（不是 in-band）⇒ 出网仍是 500。别因为"这是用户输入的问题"
# 就自作主张改成 400——那是改形状（同族做法：`_map_asr_error` 对
# `AsrUpstreamError` 照带状态码那条）。
SEEDREAM_ERASE_NEEDS_BBOX_MESSAGE: Final = (
    "SeedreamErase requires at least one valid bbox"
)
SEEDREAM_REDRAW_NEEDS_BBOX_TOKEN_MESSAGE: Final = (
    "SeedreamRedraw requires a valid <bbox>x1 y1 x2 y2</bbox> token"
)
# 那条正则的****：`/<bbox>\s*\d+\s+\d+\s+\d+\s+\d+\s*<\/bbox>/`
SEEDREAM_BBOX_TOKEN_RE: Final = re.compile(
    r"<bbox>\s*\d+\s+\d+\s+\d+\s+\d+\s*</bbox>"
)

# ── 八条的白名单─────────────────────

LIP_SYNC_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "video_path",
        "audio_path",
        "filename",
        # ★ 产品补强：可选提示词，路由只校验与透传
        # 服务层只在用户真给了非空白串时才写进 `MediaEditJob.params`。
        "prompt",
        "source_node_id",
    }
)
# ★ 本地轨口型缺能力（`MediaEditUnsupportedError`）——500＋专用 code，
# 与 `FFMPEG_UNAVAILABLE` 同族；**不用 422**（422 会被 agent/MCP 当参数错去重试）。
# message 就是用户那句中文；工程只进日志，不上网。
LIP_SYNC_CLOUD_ONLY_CODE: Final[str] = "LIP_SYNC_CLOUD_ONLY"
LIP_SYNC_CLOUD_ONLY_MESSAGE: Final[str] = "对口型需要云端版本"
ENHANCE_IMAGE_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "image_path",
        "source_node_id",
        "filename",
        "tool_version",
        "multiple",
        "target_width",
        "target_height",
        "placeholder_id",
        "skip_canvas_node",
        "aspect_ratio",
    }
)
ERASE_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "image_data_uri",
        "bboxes",
        "bbox",
        "resolution",
        "aspect_ratio",
        # ★ 本仓增补：FLUX3 无框擦除靠提示词
        # 描述擦除目标（`flux3_klein_erase` 的 `pos.text` 模板里是空串）⇒ 只增不改，
        # 其余七格仍。可缺省；**只有用户输入才进 params**，缺省/空白由本地
        # 适配器在声明 `prompt` 的工作流上补默认句（ignored 不出现 prompt）。
        "prompt",
        "source_node_id",
        "filename",
    }
)
REDRAW_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "image_data_uri",
        "bbox",
        "mask_data_uri",
        "reference_image_data_uri",
        "model",
        "resolution",
        "prompt",
        "source_node_id",
        "filename",
        "aspect_ratio",
    }
)
OUTPAINT_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "image_data_uri",
        "resolution",
        "aspect_ratio",
        # ★ 本仓增补：扩图产品路径发原图 ＋
        # 四个扩边量，路由只校验与透传（见 `OUTPAINT_OFFSET_FIELDS` 的注释）。
        # 四格**全有或全无**：只给一部分无法确定另一侧的扩边，宁可 400 也不猜。
        "offset_left",
        "offset_top",
        "offset_right",
        "offset_bottom",
        # ★ 产品补强：可选提示词，路由只校验与透传
        # 服务层只在用户真给了非空白串时才写进 `params`。
        "prompt",
        "source_node_id",
        "filename",
    }
)
MOVE_OBJECT_FIELDS: Final[frozenset[str]] = frozenset(
    {
        # ★ 本仓方向变更：`image_paths` 恰 1 条源图 ＋ `prompt`（位置描述）。
        # 四格里没有 `prompt`；旧两图语义作废（撤法见
        # `MOVE_OBJECT_IMAGE_COUNT` 的注释）。
        "image_paths",
        "prompt",
        "resolution",
        "source_node_id",
        "filename",
    }
)
# ★ 文字编辑口——**本仓新增**。
# 源图承载照重绘/擦除的 `image_data_uri`（前端框选层把图换成 PNG data URI）；
# `bbox` 可选（框出要改的字）；`prompt` 必填（改成什么）。不发明 mask 字段：
# 蒙版由本地适配器从 bbox 造（无框补全图白），路由只发用户真给的东西。
TEXT_EDIT_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "image_data_uri",
        "bbox",
        "prompt",
        "source_node_id",
        "filename",
    }
)
REMOVE_BACKGROUND_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "image_path",
        "source_node_id",
        "filename",
    }
)
LAYER_DECOMPOSE_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "image_path",
        "prompt",
        # ★ 本仓增补：最长边。
        # 它是影响图层补画清晰度的真旋钮（工作流 `82.largest_size`，文件现值 640）。
        "largest_size",
        # ★ 本仓增补：图层数。
        # 货单 `params.layers` → 工作流 `118.layers`（文件现值 2）；不给＝不写进作业参数。
        "layers",
        "source_node_id",
        "filename",
    }
)

# 最长边的合法域。与前端 `LAYER_DECOMPOSE_LARGEST_SIZE_OPTIONS` 的三档同域，
# 但后端收**任意合法整数**（1–16384）而不锁死三档：档位是前端给的快捷值，
# 接口本身没理由拒绝 2048 这类合法值。下限 1 而不是 0——0 会让
# `ImageScaleToMaxDimension` 算不出任何尺寸，不是"自动"。
LAYER_DECOMPOSE_LARGEST_SIZE_MIN: Final = 1
LAYER_DECOMPOSE_LARGEST_SIZE_MAX: Final = 16384

# 图层数的合法域。与前端 `LAYER_DECOMPOSE_LAYERS_OPTIONS` 的 2/3/4/5 同域，
# 但后端收**任意合法整数**（2–16384）而不锁死四档（同最长边的口径）。
# 下限 2 而不是 1：工作流 `118.layers` 的语义是"原图 layers，模型出 layers+1 帧"，
# 1 层拆分没有产品意义；上限取与最长边同一个 16384（不是硬件真限，是"明显错值"的闸）。
LAYER_DECOMPOSE_LAYERS_MIN: Final = 2
LAYER_DECOMPOSE_LAYERS_MAX: Final = 16384


# ── 校验小件（`__decorate` 的反序口径：数组里最后一个校验器**先报**）─────


def _js_is_number(value: Any) -> bool:
    """`isNumber`：`typeof value === "number" && !isNaN(value)`。"""
    if isinstance(value, bool):
        return False
    return isinstance(value, (int, float))


def _check_optional(payload: Mapping[str, Any], name: str) -> tuple[Any, str | None]:
    """`@IsOptional() @IsString()` 那一格：给了才校验类型（`undefined` 跳过）。"""
    value = payload.get(name)
    if _optional_skip(value):
        return value, None
    return value, _check_string(name, value)


def _check_bbox_field(property_name: str, value: Any) -> str | None:
    """
    `NormalizedBBoxDto` 四格的校验。

     ★ `@IsOptional()` 只跳"没给"**这一格自己**的校验，`@ValidateNested()` **照跑**
     （两个装饰器各自独立）⇒ 给了 `bbox` 但值是字符串时，报的是嵌套那句而不是"没给"。
    """
    if not isinstance(value, Mapping):
        return NESTED_OBJECT_TEMPLATE.format(property=property_name)
    for field in NORMALIZED_BBOX_FIELDS:
        # DTO 校验器 只校验**已定义**的属性：JSON 里键不在＝`undefined` ⇒ 跳过
        # （而 `null` 是**已定义**的 ⇒ 照报）。
        if field not in value:
            continue
        message = _check_int_in_range(field, value[field])
        if message is not None:
            return message
    return None


def _check_int_in_range(property_name: str, value: Any) -> str | None:
    """`@IsInt() @Min(0) @Max(999)`：报哪句照反序 ⇒ **Max → Min → IsInt**。"""
    if not (_js_is_number(value) and value <= NORMALIZED_BBOX_MAX):
        return MAX_TEMPLATE.format(
            property=property_name, maximum=NORMALIZED_BBOX_MAX
        )
    if not value >= NORMALIZED_BBOX_MIN:
        return MIN_TEMPLATE.format(
            property=property_name, minimum=NORMALIZED_BBOX_MIN
        )
    if not is_integer(value):
        return MUST_BE_INTEGER_TEMPLATE.format(property=property_name)
    return None


def _check_bbox_list(
    property_name: str, value: Any, *, minimum: int, maximum: int
) -> str | None:
    """
    `@IsArray() @ArrayMinSize(n) @ArrayMaxSize(m) @ValidateNested({each:true})`。

     报哪句照反序 ⇒ **MaxSize → MinSize →…**（`arrayMaxSize` 对**非数组**也回 false
     ⇒ 给它一个字符串时报的是"至多 m 个"那句）。
    """
    if not (_js_is_array(value) and len(value) <= maximum):
        return ARRAY_MAX_SIZE_TEMPLATE.format(
            property=property_name, maximum=maximum
        )
    if len(value) < minimum:
        return ARRAY_MIN_SIZE_TEMPLATE.format(
            property=property_name, minimum=minimum
        )
    for index, item in enumerate(value):
        message = _check_bbox_field(f"{property_name}.{index}", item)
        if message is not None:
            return message
    return None


def _check_string_list(
    property_name: str, value: Any, *, minimum: int, maximum: int
) -> str | None:
    """
    `@IsArray() @IsString({each:true}) @ArrayMinSize(n) @ArrayMaxSize(m)`。

     ★ 与 `_check_bbox_list` **不是同一个**：卡 6 的 `image_paths` 元素是**字符串**
     ⇒ 报的是
     `each value in image_paths must be a string`，而不是嵌套那句。
     报哪句照反序：MaxSize → MinSize → each-IsString → IsArray。
    """
    if not (_js_is_array(value) and len(value) <= maximum):
        return ARRAY_MAX_SIZE_TEMPLATE.format(
            property=property_name, maximum=maximum
        )
    if len(value) < minimum:
        return ARRAY_MIN_SIZE_TEMPLATE.format(
            property=property_name, minimum=minimum
        )
    for item in value:
        if not _js_is_string(item):
            return EACH_VALUE_MUST_BE_STRING_TEMPLATE.format(property=property_name)
    return None


# ── 八条的体校验（ValidationPipe 的等价物）──────────────────────────────


def _extract_lip_sync_request(
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    """
    `LipSyncDto` 四条约束：前三格**必填**（IsNotEmpty → IsString）。

     ★ 本仓增补：可选 `prompt`。校验口径照本族
     `@IsOptional() @IsString()` 同一格（`_check_optional`）：缺省/`None` 跳过
     给了就必须是字符串。空串/纯空白由服务层按"没给"处理（不进 `params`）。
    """
    body: dict[str, Any] = {}
    for property_name in ("video_path", "audio_path", "filename"):
        value = payload.get(property_name)
        message = _check_not_empty(property_name, value)
        if message is not None:
            return None, message
        message = _check_string(property_name, value)
        if message is not None:
            return None, message
        body[property_name] = value
    value, message = _check_optional(payload, "prompt")
    if message is not None:
        return None, message
    body["prompt"] = value
    value, message = _check_optional(payload, "source_node_id")
    if message is not None:
        return None, message
    body["source_node_id"] = value
    return body, None


def _extract_enhance_image_request(
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    """
    `EnhanceImageMediaKitDto` 十条约束。

     ★ 本条 `filename` 是**可选**。
    """
    image_path = payload.get("image_path")
    message = _check_not_empty("image_path", image_path)
    if message is not None:
        return None, message
    message = _check_string("image_path", image_path)
    if message is not None:
        return None, message

    body: dict[str, Any] = {"image_path": image_path}
    for property_name in ("source_node_id", "filename", "placeholder_id", "aspect_ratio"):
        value, message = _check_optional(payload, property_name)
        if message is not None:
            return None, message
        body[property_name] = value

    tool_version = payload.get("tool_version")
    if not _optional_skip(tool_version):
        if not _js_is_in(tool_version, ENHANCE_IMAGE_TOOL_VERSIONS):
            return None, MUST_BE_IN_TEMPLATE.format(
                property="tool_version", values=", ".join(ENHANCE_IMAGE_TOOL_VERSIONS)
            )
    body["tool_version"] = tool_version

    # `@IsNumber() @IsPositive() @IsOptional()` ⇒ 反序：IsOptional → **IsPositive → IsNumber**
    for property_name in ("multiple", "target_width", "target_height"):
        value = payload.get(property_name)
        if _optional_skip(value):
            body[property_name] = value
            continue
        if not _js_is_positive(value):
            return None, MUST_BE_POSITIVE_TEMPLATE.format(property=property_name)
        if property_name != "multiple" and not is_integer(value):
            return None, MUST_BE_INTEGER_TEMPLATE.format(property=property_name)
        if property_name == "multiple" and not _js_is_number(value):
            return None, MUST_BE_NUMBER_TEMPLATE.format(property=property_name)
        body[property_name] = value

    skip_canvas_node = payload.get("skip_canvas_node")
    if not _optional_skip(skip_canvas_node):
        if not _js_is_boolean(skip_canvas_node):
            return None, MUST_BE_BOOLEAN_TEMPLATE.format(property="skip_canvas_node")
    body["skip_canvas_node"] = skip_canvas_node
    return body, None


def _extract_erase_request(
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    """`EraseDto` 七条约束＋ 本仓可选 `prompt`（第八格）。"""
    image_data_uri = payload.get("image_data_uri")
    message = _check_not_empty("image_data_uri", image_data_uri)
    if message is not None:
        return None, message
    message = _check_string("image_data_uri", image_data_uri)
    if message is not None:
        return None, message

    body: dict[str, Any] = {"image_data_uri": image_data_uri}
    bboxes = payload.get("bboxes")
    if not _optional_skip(bboxes):
        message = _check_bbox_list(
            "bboxes", bboxes, minimum=1, maximum=MAX_ERASE_REGIONS
        )
        if message is not None:
            return None, message
    body["bboxes"] = bboxes

    bbox = payload.get("bbox")
    if not _optional_skip(bbox):
        message = _check_bbox_field("bbox", bbox)
        if message is not None:
            return None, message
    body["bbox"] = bbox

    # ★ 本仓增补：可选提示词。
    # 校验口径照本族 `@IsOptional() @IsString()` 同一格（`_check_optional`）：
    # 缺省/`undefined` 跳过；给了就必须是字符串。空串由服务层按"没给"处理
    # （不进 params；默认擦除句归本地适配器）。
    prompt, message = _check_optional(payload, "prompt")
    if message is not None:
        return None, message
    body["prompt"] = prompt

    resolution = payload.get("resolution")
    if not _js_is_in(resolution, IMAGE_EDIT_RESOLUTIONS):
        return None, MUST_BE_IN_TEMPLATE.format(
            property="resolution", values=", ".join(IMAGE_EDIT_RESOLUTIONS)
        )
    body["resolution"] = resolution

    aspect_ratio = payload.get("aspect_ratio")
    if not _optional_skip(aspect_ratio):
        if not _js_is_positive(aspect_ratio):
            return None, MUST_BE_POSITIVE_TEMPLATE.format(property="aspect_ratio")
        if not _js_is_number(aspect_ratio):
            return None, MUST_BE_NUMBER_TEMPLATE.format(property="aspect_ratio")
    body["aspect_ratio"] = aspect_ratio

    for property_name in ("source_node_id", "filename"):
        value, message = _check_optional(payload, property_name)
        if message is not None:
            return None, message
        body[property_name] = value
    return body, None


def _extract_redraw_request(
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    """
    `RedrawDto` 十条约束——★ `bbox` 是**必填的嵌套对象**
     。
    """
    image_data_uri = payload.get("image_data_uri")
    message = _check_not_empty("image_data_uri", image_data_uri)
    if message is not None:
        return None, message
    message = _check_string("image_data_uri", image_data_uri)
    if message is not None:
        return None, message

    bbox = payload.get("bbox")
    message = _check_bbox_field("bbox", bbox)
    if message is not None:
        return None, message

    body: dict[str, Any] = {"image_data_uri": image_data_uri, "bbox": bbox}
    for property_name in ("mask_data_uri", "reference_image_data_uri"):
        value, message = _check_optional(payload, property_name)
        if message is not None:
            return None, message
        body[property_name] = value

    model = payload.get("model")
    if not _optional_skip(model):
        if not _js_is_in(model, REDRAW_MODELS):
            return None, MUST_BE_IN_TEMPLATE.format(
                property="model", values=", ".join(REDRAW_MODELS)
            )
    body["model"] = model

    resolution = payload.get("resolution")
    if not _js_is_in(resolution, IMAGE_EDIT_RESOLUTIONS):
        return None, MUST_BE_IN_TEMPLATE.format(
            property="resolution", values=", ".join(IMAGE_EDIT_RESOLUTIONS)
        )
    body["resolution"] = resolution

    prompt = payload.get("prompt")
    message = _check_not_empty("prompt", prompt)
    if message is not None:
        return None, message
    message = _check_string("prompt", prompt)
    if message is not None:
        return None, message
    body["prompt"] = prompt

    for property_name in ("source_node_id", "filename"):
        value, message = _check_optional(payload, property_name)
        if message is not None:
            return None, message
        body[property_name] = value

    aspect_ratio = payload.get("aspect_ratio")
    if not _optional_skip(aspect_ratio):
        if not _js_is_positive(aspect_ratio):
            return None, MUST_BE_POSITIVE_TEMPLATE.format(property="aspect_ratio")
        if not _js_is_number(aspect_ratio):
            return None, MUST_BE_NUMBER_TEMPLATE.format(property="aspect_ratio")
    body["aspect_ratio"] = aspect_ratio
    return body, None


def _check_outpaint_offsets(
    payload: Mapping[str, Any],
) -> tuple[dict[str, int] | None, str | None]:
    """四个扩边量的校验（**全有或全无**）。

    校验次序（逐格）：整数 → 非负 → 8 的倍数 → 单格防荒唐上限 → 单侧之和防荒唐上限。
    Why 先整数：`8.5` 先报"必须是整数"，比报"不是 8 的倍数"更贴近坏值本身。
    Why 上限是 8000 而不是 1536（e1 定案）：产品短边 1536 由前端权威；
    路由只挡明显荒唐的值，否则极端长宽比下前端合法、后端 400。
    Why 单侧之和也要挡：单格各自合规但合起来荒唐的坏值不能漏过去。
    """
    present = [name for name in OUTPAINT_OFFSET_FIELDS if payload.get(name) is not None]
    if not present:
        # 旧调用形状：不传 offsets ⇒ 模板默认扩边照旧（既有 SDXL 映射测试不变）。
        return {}, None
    if len(present) != len(OUTPAINT_OFFSET_FIELDS):
        return None, OUTPAINT_OFFSET_TOGETHER_MESSAGE

    offsets: dict[str, int] = {}
    for property_name in OUTPAINT_OFFSET_FIELDS:
        value = payload.get(property_name)
        if not is_integer(value):
            return None, MUST_BE_INTEGER_TEMPLATE.format(property=property_name)
        if value < 0:
            return None, MIN_TEMPLATE.format(property=property_name, minimum=0)
        if value % OUTPAINT_OFFSET_ALIGNMENT != 0:
            return None, OUTPAINT_OFFSET_MULTIPLE_TEMPLATE.format(property=property_name)
        if value > MAX_OUTPAINT_OFFSET_PX:
            return None, MAX_TEMPLATE.format(
                property=property_name, maximum=MAX_OUTPAINT_OFFSET_PX
            )
        offsets[property_name] = int(value)

    for left_name, right_name in (
        ("offset_left", "offset_right"),
        ("offset_top", "offset_bottom"),
    ):
        if offsets[left_name] + offsets[right_name] > MAX_OUTPAINT_OFFSET_SUM_PX:
            return None, MAX_TEMPLATE.format(
                property=f"{left_name} + {right_name}",
                maximum=MAX_OUTPAINT_OFFSET_SUM_PX,
            )
    return offsets, None


def _extract_outpaint_request(
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    """
    `OutpaintDto` 五条约束——★ `aspect_ratio` **必填**
     且只挂 `@IsNumber()`。

     ★ 增补四个**可选** offsets（全有或全无），校验见
     `_check_outpaint_offsets`。它们不是 DTO 的键，是我们产品路径的传输面。

     ★ 增补可选 `prompt`，校验口径同
     本族 `@IsOptional() @IsString()`：缺省/`None` 跳过；给了就必须是字符串。
    """
    image_data_uri = payload.get("image_data_uri")
    message = _check_not_empty("image_data_uri", image_data_uri)
    if message is not None:
        return None, message
    message = _check_string("image_data_uri", image_data_uri)
    if message is not None:
        return None, message

    resolution = payload.get("resolution")
    if not _js_is_in(resolution, IMAGE_EDIT_RESOLUTIONS):
        return None, MUST_BE_IN_TEMPLATE.format(
            property="resolution", values=", ".join(IMAGE_EDIT_RESOLUTIONS)
        )

    aspect_ratio = payload.get("aspect_ratio")
    if not _js_is_number(aspect_ratio):
        return None, MUST_BE_NUMBER_TEMPLATE.format(property="aspect_ratio")

    offsets, message = _check_outpaint_offsets(payload)
    if message is not None:
        return None, message

    body: dict[str, Any] = {
        "image_data_uri": image_data_uri,
        "resolution": resolution,
        "aspect_ratio": aspect_ratio,
        # ★ 空 dict＝旧调用形状（没给 offsets）；`_present_only` 之后不会进 params。
        "offsets": offsets or None,
    }
    for property_name in ("prompt", "source_node_id", "filename"):
        value, message = _check_optional(payload, property_name)
        if message is not None:
            return None, message
        body[property_name] = value
    return body, None


def _extract_move_object_request(
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    """
    移物口的体校验。

     卡 6 的 DTO是「`image_paths` 恰 2 条 ＋ `resolution`」
     用户定案改成「**恰 1 条源图** ＋ `prompt` 位置描述 ＋ `resolution`」。⇒ 本函数
     与的差：`MOVE_OBJECT_IMAGE_COUNT` 由 2 改 1，并新增 `prompt` 三判
     （非空 → 字符串 → 最多 500 字符）。撤法见 `MOVE_OBJECT_IMAGE_COUNT` 的注释。

     `prompt` 的长度量法与前端 `.length` 同一条（`utf16_length`，UTF-16 码元）
     免得「前端放行 500 个 emoji、后端说超了」这种两边各说各话。
    """
    image_paths = payload.get("image_paths")
    message = _check_string_list(
        "image_paths",
        image_paths,
        minimum=MOVE_OBJECT_IMAGE_COUNT,
        maximum=MOVE_OBJECT_IMAGE_COUNT,
    )
    if message is not None:
        return None, message

    resolution = payload.get("resolution")
    if not _js_is_in(resolution, IMAGE_EDIT_RESOLUTIONS):
        return None, MUST_BE_IN_TEMPLATE.format(
            property="resolution", values=", ".join(IMAGE_EDIT_RESOLUTIONS)
        )

    prompt = payload.get("prompt")
    message = _check_not_empty("prompt", prompt)
    if message is not None:
        return None, message
    message = _check_string("prompt", prompt)
    if message is not None:
        return None, message
    # ★ 定稿是「**trim 后**非空」——DTO 校验器的 `@IsNotEmpty` 只挡空串，
    # 纯空白会溜过去 ⇒ 这里补一道；报的是同一句（前端也用同一判据）。
    if trim_text(prompt) == "":
        return None, SHOULD_NOT_BE_EMPTY_TEMPLATE.format(property="prompt")
    if utf16_length(prompt) > MOVE_OBJECT_PROMPT_MAX_LENGTH:
        return None, MAX_LENGTH_TEMPLATE.format(
            property="prompt", count=MOVE_OBJECT_PROMPT_MAX_LENGTH
        )

    body: dict[str, Any] = {
        "image_paths": image_paths,
        "prompt": prompt,
        "resolution": resolution,
    }
    for property_name in ("source_node_id", "filename"):
        value, message = _check_optional(payload, property_name)
        if message is not None:
            return None, message
        body[property_name] = value
    return body, None


def _extract_text_edit_request(
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    """
    文字编辑口的体校验。

     三格必填性
     - `image_data_uri`：必填非空字符串（承载口径照重绘/擦除）
     - `bbox`：**可选**的千分框（框出要改的字；不给＝整图按提示词改）
     - `prompt`：必填、trim 后非空——「改成什么」是这条口唯一的语义来路，空着等于
     没有目标（本地轨不会替用户编一个）。
    """
    image_data_uri = payload.get("image_data_uri")
    message = _check_not_empty("image_data_uri", image_data_uri)
    if message is not None:
        return None, message
    message = _check_string("image_data_uri", image_data_uri)
    if message is not None:
        return None, message

    bbox = payload.get("bbox")
    if not _optional_skip(bbox):
        message = _check_bbox_field("bbox", bbox)
        if message is not None:
            return None, message

    prompt = payload.get("prompt")
    message = _check_not_empty("prompt", prompt)
    if message is not None:
        return None, message
    message = _check_string("prompt", prompt)
    if message is not None:
        return None, message
    # 同移物那条：`@IsNotEmpty` 只挡空串，纯空白会溜过去 ⇒ 补一道 trim 判据。
    if trim_text(prompt) == "":
        return None, SHOULD_NOT_BE_EMPTY_TEMPLATE.format(property="prompt")

    body: dict[str, Any] = {
        "image_data_uri": image_data_uri,
        "bbox": bbox,
        "prompt": prompt,
    }
    for property_name in ("source_node_id", "filename"):
        value, message = _check_optional(payload, property_name)
        if message is not None:
            return None, message
        body[property_name] = value
    return body, None


def _extract_remove_background_request(
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    """`RemoveBackgroundDto` 三条约束——**全族最小**。"""
    image_path = payload.get("image_path")
    message = _check_not_empty("image_path", image_path)
    if message is not None:
        return None, message
    message = _check_string("image_path", image_path)
    if message is not None:
        return None, message

    body: dict[str, Any] = {"image_path": image_path}
    for property_name in ("source_node_id", "filename"):
        value, message = _check_optional(payload, property_name)
        if message is not None:
            return None, message
        body[property_name] = value
    return body, None


def _extract_layer_decompose_request(
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    """
    `LayerDecomposeDto` 四条约束＋ `largest_size`
     与 `layers` 两条可选约束。
    """
    image_path = payload.get("image_path")
    message = _check_not_empty("image_path", image_path)
    if message is not None:
        return None, message
    message = _check_string("image_path", image_path)
    if message is not None:
        return None, message

    body: dict[str, Any] = {"image_path": image_path}
    for property_name in ("prompt", "source_node_id", "filename"):
        value, message = _check_optional(payload, property_name)
        if message is not None:
            return None, message
        body[property_name] = value

    # 空指令不是“自动识别”，绕过前端也不能把无效拆分送进模型。
    # 与 buildLayerDecomposeCardBody 的 trim 判据同源；400 而不是产出一层假成功。
    prompt = body["prompt"]
    if not isinstance(prompt, str) or trim_text(prompt) == "":
        return None, SHOULD_NOT_BE_EMPTY_TEMPLATE.format(property="prompt")

    # ★ 可选整数，域 1–16384。顺序＝整数 → 下限 → 上限（坏值 1.5 报"必须是
    # 整数"比报"不小于 1"更贴近它自己；与 `_check_outpaint_offsets` 同一条习惯）。
    largest_size = payload.get("largest_size")
    if not _optional_skip(largest_size):
        if not is_integer(largest_size):
            return None, MUST_BE_INTEGER_TEMPLATE.format(property="largest_size")
        if largest_size < LAYER_DECOMPOSE_LARGEST_SIZE_MIN:
            return None, MIN_TEMPLATE.format(
                property="largest_size", minimum=LAYER_DECOMPOSE_LARGEST_SIZE_MIN
            )
        if largest_size > LAYER_DECOMPOSE_LARGEST_SIZE_MAX:
            return None, MAX_TEMPLATE.format(
                property="largest_size", maximum=LAYER_DECOMPOSE_LARGEST_SIZE_MAX
            )
        # `is_integer` 放行 `1024.0`（整数按数值判，不按类型）；
        # 归一成 Python int 再往下走——否则服务层 `isinstance(value, int)` 会把它
        # 当成"没给"静默丢掉（用户给了却没有生效，正是本条要修的那类假旋钮）。
        largest_size = int(largest_size)
    body["largest_size"] = largest_size

    # ★ 可选整数，域 2–16384，判序与归一化同 `largest_size` 那条。
    layers = payload.get("layers")
    if not _optional_skip(layers):
        if not is_integer(layers):
            return None, MUST_BE_INTEGER_TEMPLATE.format(property="layers")
        if layers < LAYER_DECOMPOSE_LAYERS_MIN:
            return None, MIN_TEMPLATE.format(
                property="layers", minimum=LAYER_DECOMPOSE_LAYERS_MIN
            )
        if layers > LAYER_DECOMPOSE_LAYERS_MAX:
            return None, MAX_TEMPLATE.format(
                property="layers", maximum=LAYER_DECOMPOSE_LAYERS_MAX
            )
        # 同 `largest_size`：`4.0` 按数值算整数，归一成 int 才不会被服务层静默丢掉。
        layers = int(layers)
    body["layers"] = layers
    return body, None


# ── 图像族共用的小件 ────────────────────────────────────────────────────


def _media_edit_output_dir(service: Any) -> Path:
    """本族产物的落点目录（与同族另外三条走同一条既有口径）。"""
    directory = Path(os.fspath(service.workspace_dir)) / MEDIA_EDIT_OUTPUT_SUBDIR
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _allocate_media_edit_output(
    service: Any, *, media_type: str, filename: Any, preserve_spaces: bool = False
) -> Path:
    """按**媒体类型**分配一个落点（图片 ⇒ `.png`，视频 ⇒ `.mp4`）。

    扩展名表在 `canvas/media_editor.MEDIA_TYPE_EXTENSIONS`（编辑产物按媒体类型
     取扩展名；`media_asset_record.EXT_MAP` 已覆盖五值，但那是入册侧的通用表）。
    `preserve_spaces` 透传给 `allocate_output_path`（三条连线的加工保留空格）。
    """
    return allocate_output_path(
        _media_edit_output_dir(service),
        filename,
        MEDIA_TYPE_EXTENSIONS[media_type],
        preserve_spaces=preserve_spaces,
    )


async def _media_edit_add_placeholder(
    service: Any,
    *,
    source_node_id: Any,
    model: str,
    media_type: str,
    skip_sweep: bool = False,
    prompt: Any = "",
) -> str | None:
    """
    `addPlaceholder({sourceNodeId, prompt, model, mediaType, skipPlaceholderSweep})`
     ——**失败只 warn 折 null**。

     ★ 与 ASR 段那一个（`_asr_add_placeholder`）差的两格：这里要 `media_type`（图片）
     与 `skip_placeholder_sweep`。清理与翻错两件**直接复用 ASR 段的**（它们本来就是
     通用的，只有名字带 asr）。

     ★ `skip_sweep` 的传值**逐口不同**：传
     `true` 的只有**卡 2（enhance）／卡 7（remove-bg）**（／
     ，注释「keep every failed attempt visible」）与**卡 8**
     ；**卡 3–6
     （erase／redraw／outpaint／move-object）不传**⇒
     建新卡时扫旧红卡。`False` 落到 `None`＝"键不带下去"，与 JS 真值判一致
     `is_truthy`（见 `placeholder_lifecycle.py` 的 `add_placeholder` 的 `skip_placeholder_sweep` 判据）。
    """
    if source_node_id is None or source_node_id == "":
        return None
    await _sweep_orphan_placeholders(service)
    try:
        placeholder_id = await add_placeholder(
            service,
            source_node_id=source_node_id,
            prompt=prompt,
            model=model,
            media_type=media_type,
            skip_placeholder_sweep=True if skip_sweep else None,
        )
    except Exception as error:  # noqa: BLE001 —— 这一格是 `.catch(warn → null)`
        logger.warning("addPlaceholder failed for %s: %s", model, error)
        return None
    claim_placeholder_in_flight(service, placeholder_id)
    return placeholder_id


async def _probe_output_size(absolute_path: Path) -> tuple[Any, Any]:
    """
    产物宽高：**本地探**。

     探不出 ⇒ `0`/`0`。
    """
    info = await probe_media(os.fspath(absolute_path))
    width = info.get("width")
    height = info.get("height")
    return (
        width if isinstance(width, (int, float)) and not isinstance(width, bool) else 0,
        height if isinstance(height, (int, float)) and not isinstance(height, bool) else 0,
    )


def _present_only(params: Mapping[str, Any]) -> dict[str, Any]:
    """
    **丢掉"没给"的那一段**。

    规则：只把**真的给了**（非 `undefined` / 非 `null`）的可选字段带进执行参数；
    值为 `None` 的键一律剔掉。

    Why 这一跳是承重的：工作流库的 `inject` 对**每一个**传进去的键都要找落点
    找不到就**抛**（不静默丢）。可选字段一律塞 `None` 的话，工作流就得为每个 DTO 字段
    都声明一个落点——而本实现根本不把这些"没给"的值带下去。⇒ 这一跳是**语义要求**，
    不是"帮工作流省事"。
    """
    return {name: value for name, value in params.items() if value is not None}


def _js_less(left: Any, right: Any) -> bool:
    """JS 的 `<` 在两个操作数都是 number 时才为真（`undefined < 0` 是 `false`）。"""
    if not _js_is_number(left) or not _js_is_number(right):
        return False
    return left < right


def _resolve_erase_boxes(bboxes: Any, bbox: Any) -> list[Mapping[str, Any]]:
    """
    `resolveEraseBoxes`：**挑出可用的擦除框**。

    规则：`bboxes` 非空 ⇒ 用它；否则 `bbox` 给了 ⇒ 单元素清单；都没给 ⇒ 空。
    再筛掉不满足 `x1 < x2` 且 `y1 < y2` 的项（JS 的 `<` 语义，见 `_js_less`）。
    """
    if isinstance(bboxes, list) and len(bboxes):
        candidates: list[Any] = list(bboxes)
    elif bbox:
        candidates = [bbox]
    else:
        candidates = []
    return [
        box
        for box in candidates
        if isinstance(box, Mapping)
        and _js_less(box.get("x1"), box.get("x2"))
        and _js_less(box.get("y1"), box.get("y2"))
    ]


def _persistable_source_paths(image_paths: Any) -> list[str]:
    """
    卡 6 那一条：**多 MB 的 base64／远端 URL 不进资产行**。

    规则：只留字符串路径，且**不以 `data:` 开头、不以 `http` 开头**——
    其余一律剔除。
    """
    if not isinstance(image_paths, list):
        return []
    return [
        path
        for path in image_paths
        if isinstance(path, str) and not path.startswith("data:") and not path.startswith("http")
    ]


# ── 1→1 图片编辑的产物收回源卡 ────────────────────
#
# 六类（擦除／去背景／超分／重绘／扩图／移物）共用 `_image_edit`，产物是**同一张图
# 的下一版**：再落一张新卡会让画布上多出一张孤卡。这里让产物原地填回源卡，并把
# 血缘补到源卡的 `data.path` 上。**非 1→1 的三条**（抽音 1→2／图层拆分 1→N／拼接
# N→1）不走这条函数，仍按原行为落新卡——一个字不碰。

# 原地回填一张**非空**卡时要带回去的生成身份键。`build_media_node` 的 replace 支
# 会把 `data` **整块替换**成新资产的投影（`asset_projection.build_asset_node_data`
# 只投影 name/path/model/description/宽高）；不把这几个键带过去，生成过的产物卡
# 就丢了 `model_id` / `prompt` / `params` / 参考素材，**不能再次生成**。
# ★ 绝不能带 `name` / `path` / `description`：`extra_data` 会**覆盖**资产投影，
# 带旧值等于把新卡指回旧图。只留"这张卡当初是怎么生成出来的"。
GENERATION_IDENTITY_DATA_KEYS: Final = (
    "model_id",
    "aspectRatio",
    *GENERATION_TASK_REQUEST_DATA_KEYS,
)


def _canvas_node_by_id(
    canvas: Mapping[str, Any], node_id: Any
) -> Mapping[str, Any] | None:
    """画布上按 id 找节点；id 不是非空串／画布上没有 ⇒ `None`（不抛、不猜）。"""
    if not isinstance(node_id, str) or node_id == "":
        return None
    nodes = canvas.get("nodes")
    if not isinstance(nodes, (list, tuple)):
        return None
    for node in nodes:
        if isinstance(node, Mapping) and node.get("id") == node_id:
            return node
    return None


def _node_data_path(node: Mapping[str, Any] | None) -> str | None:
    """源卡的 `data.path`（血缘行的父路径）；不是非空串就当没有。"""
    if not isinstance(node, Mapping):
        return None
    data = node.get("data")
    if not isinstance(data, Mapping):
        return None
    path = data.get("path")
    if isinstance(path, str) and path != "":
        return path
    return None


def _generation_identity_data(
    node: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    """只摘生成身份键；一格都没有 ⇒ `None`。"""
    if not isinstance(node, Mapping):
        return None
    data = node.get("data")
    if not isinstance(data, Mapping):
        return None
    identity = {
        key: data[key]
        for key in GENERATION_IDENTITY_DATA_KEYS
        if key in data and data[key] is not None
    }
    return identity or None


def _node_size_override(node: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
    """
    源卡的 `size`：新资产量不出宽高时用它保住卡面尺寸。

     Why 需要这一格：`fill_placeholder_node` 在算不出新尺寸时会**把 `size` 键摘掉**
     ；而本仓的资产行不写宽高
     （`media_asset_record` 模块头第 4 条），原地回填就会让源卡突然没有尺寸。
    """
    if not isinstance(node, Mapping):
        return None
    size = node.get("size")
    if isinstance(size, Mapping) and size:
        return dict(size)
    return None


def _has_persistable_parent_path(dependencies: Sequence[Mapping[str, Any]]) -> bool:
    """已有依赖里是否已有一条能落库的 `parent_path`（空串不算）。"""
    for dependency in dependencies:
        if not isinstance(dependency, Mapping):
            continue
        parent_path = dependency.get("parent_path")
        if isinstance(parent_path, str) and parent_path != "":
            return True
    return False


async def _read_source_card(
    service: Any, source_node_id: Any
) -> Mapping[str, Any] | None:
    """读源卡供原地回填/补血缘用；**读失败只 warn**、按"没有源卡"处理。

    Why 不往上抛：这一跳发生在编辑**已经成功**之后，记录是记账那一半
    （`MediaAssetRecorder` 的同一口径）。读画布失败不该把一次成功的产物变成 500。
    """
    try:
        canvas = await service.get_canvas()
    except Exception as error:  # noqa: BLE001 —— 记账那一半失败只 warn（同 record）
        logger.warning(
            "media edit: failed to read canvas for source node %r: %s",
            source_node_id,
            error,
        )
        return None
    return _canvas_node_by_id(canvas, source_node_id)


async def _run_media_edit(job: MediaEditJob) -> MediaEditResult:
    """过选轨口（`MEDIA_EDIT_PROVIDER`）拿执行体 —— **八条共用这一跳**。"""
    return await resolve_media_editor().run(job)


# ── 八条服务方法 ────────────────────────────────────────────────────────


async def lip_sync(
    service: Any,
    *,
    video_path: str,
    audio_path: str,
    filename: Any,
    source_node_id: Any,
    prompt: Any = "",
) -> dict[str, Any]:
    """
    卡 1：口型同步服务方法。

     依赖两条**带两种角色**——全族唯一。

     ★ 本仓增补：可选 `prompt`。只有用户真给了
     非空白串才进 `MediaEditJob.params`；缺省/空白 ⇒ 连 `params` 这个 kwarg 都不传
     旧作业形状不变。
    """
    workspace_dir = os.fspath(service.workspace_dir)
    resolved_video = resolve_input_path(workspace_dir, video_path)
    resolved_audio = resolve_input_path(workspace_dir, audio_path)
    # Why 挪线程：分配落点要 `mkdir` + 排他建文件（同步盘调用）；
    # 本函数是 async 服务方法，直跑会卡住事件循环。
    output_path = await asyncio.to_thread(
        _allocate_media_edit_output,
        service,
        media_type=MEDIA_TYPE_VIDEO,
        filename=filename,
        preserve_spaces=True,
    )
    # ★ 空白＝没给（同擦除那条的口径）——不把用户没给过的值写进作业表。
    job_fields: dict[str, Any] = {}
    if isinstance(prompt, str) and trim_text(prompt) != "":
        job_fields["params"] = {"prompt": prompt}
    result = await _run_media_edit(
        MediaEditJob(
            operation=OPERATION_LIP_SYNC,
            inputs=(
                MediaInput(role=INPUT_ROLE_SOURCE, path=resolved_video),
                MediaInput(role=INPUT_ROLE_AUDIO, path=resolved_audio),
            ),
            output_path=str(output_path),
            **job_fields,
        )
    )
    relative_path = to_workspace_relative(workspace_dir, result.outputs[0])
    await _recorder(service).record(
        relative_path=relative_path,
        source_node_id=source_node_id,
        dependencies=[
            {"parent_path": video_path, "role": ASSET_ROLE_SOURCE, "input_index": 0},
            {"parent_path": audio_path, "role": ASSET_ROLE_AUDIO_TRACK, "input_index": 1},
        ],
    )
    return {OK_KEY: True, PATH_KEY: relative_path}


async def _image_edit(
    service: Any,
    *,
    operation: str,
    model: str,
    inputs: tuple[MediaInput, ...],
    params: Mapping[str, Any],
    filename: Any,
    source_node_id: Any,
    skip_sweep: bool = False,
    placeholder_id: Any = None,
    skip_canvas_node: Any = None,
    dependencies: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """
    图片编辑族六条共用的那一跳。

     占位卡 → 跑 → 记录 → 占位卡收尾（成功清掉／记录失败翻错态／**跑失败翻错态再 rethrow**）
     → `{ok,path,width,height,applied_params,ignored_params}`（后两键：说清哪些参数
     真生效、哪些被忽略及原因）。

     ★ **清扫旋钮是逐口给的**（`skip_sweep` 由调用口显式给，
     缺省 `False`）——按逐口实读对齐（之前本函数
     恒传 `True`，erase 一类重试**积红卡**）

     - 卡 2（enhance）／卡 7（remove-bg）：传 `true`（／
     ，都带注释「Toolbar fire-and-forget: **keep every failed
     attempt visible**.」）⇒ 不扫，每次失败各留一张
     - 卡 3–6（erase／redraw／outpaint／move-object）：传 `void 0`／不传（
     、）⇒ 建新卡时扫掉**同源同 prompt**
     的旧红卡——重试不积卡。

     ★ 占位卡的**创建条件照**：`existingPlaceholderId ?? (sourceNodeId && !skipCanvasUpdate
     ? addPlaceholder(...) : null)`——调用方给了 `placeholder_id` 就用它
     不再建；`skip_canvas_node` 为真也不建。

     ★★ **成功之后把产物填回源卡**（六类 1→1 编辑的共同落地）。
     判据与次序

     1. 源卡只从**画布**上找（`service.get_canvas()`，一次编辑**只读一次**）；id 是
     空串/None、或画布上已经没有这张卡 ⇒ 维持"新建一张产物卡"的旧行为
     2. `skip_canvas_node`为真时同样
     不回填——今天它仍会新建产物卡，那是已记录的缺口，本包不动
     3. 回填时把源卡上的**生成身份键**（`GENERATION_IDENTITY_DATA_KEYS`）与 `size`
     带进 `build_media_node`，否则新资产的投影会抹掉"这张卡是怎么生成的"、并让
     `size` 键消失（`fill_placeholder_node` 的 `size: undefined` 那一格）
     4. 血缘：入参没有可持久化的 `parent_path`（data URI 那四类）时，从源卡的
     `data.path` 补一条 `{parent_path, role: "source", input_index: 0}`
     去背景/超分（走 `image_path`）已有依赖，**不重复加**
     5. 以上全发生在**编辑成功之后**：跑失败时源卡的 `assetId` / `data.path` 一个
     字节都不动，失败面照旧。

     ★★ 跑失败那一支（夜补）： catch先
     `failPlaceholder(placeholderId, userMsg, failTrace, {billing})`（**失败只 warn**）
     再 `throw` 那个三键 `HttpException`（体形状本文件在
     `_image_edit_error_response`）。本文件按它的形状接上——**参照本文件卡 8
     `layer_decompose`**（同一份 try/except→rethrow；复核时更正过
     加行后随移，`try` 在 `layer_decompose` 里）。此前这里**裸调无 try**
     ⇒ 清/翻错两扇门都到不了，占位卡会永远钉在 `status=generating`（真机留过五张
     当时连扫帚也够不到——复核记的那格 `skip_sweep=True`，逐口对齐后才按口取值，见上）。
     ⚠️ 那两格**本仓没有对应面**（已记录）：`failTrace`（云 trace
     本轨没有）与 `{billing: getErrorBilling(err)}`（无计费面）；`finally` 里的
     `begin/endInProcessGeneration` 同样没有对应件。
    """
    placeholder = None
    if placeholder_id is None and not skip_canvas_node:
        placeholder = await _media_edit_add_placeholder(
            service,
            source_node_id=source_node_id,
            model=model,
            media_type=MEDIA_TYPE_IMAGE,
            skip_sweep=skip_sweep,
        )
    try:
        # Why 挪线程：落点分配要 `mkdir` + 排他建文件（同步盘调用）；
        # 本函数是 async 服务方法，直跑会卡住事件循环。
        output_path = await asyncio.to_thread(
            _allocate_media_edit_output,
            service,
            media_type=MEDIA_TYPE_IMAGE,
            filename=filename,
        )
        result = await _run_media_edit(
            MediaEditJob(
                operation=operation,
                inputs=inputs,
                params=_present_only(params),
                output_path=str(output_path),
            )
        )
        workspace_dir = os.fspath(service.workspace_dir)
        relative_path = to_workspace_relative(workspace_dir, result.outputs[0])
        # 编辑已成功，才去读源卡（失败那条路一个字节都不碰画布）。
        source_node = (
            await _read_source_card(service, source_node_id)
            if is_truthy(source_node_id)
            else None
        )
        fill_source = source_node is not None and not is_truthy(skip_canvas_node)
        record_dependencies = list(dependencies)
        source_path = _node_data_path(source_node)
        if source_path is not None and not _has_persistable_parent_path(
            record_dependencies
        ):
            # data URI 那四类（擦除/重绘/扩图/移物）的输入不是可持久化路径 ⇒ 今天
            # 一行依赖都没有；从源卡的 data.path 补一行。去背景/超分走 image_path、
            # 移物真给了路径的那格**已有** parent_path ⇒ 不重复加。
            record_dependencies.append(
                {
                    "parent_path": source_path,
                    "role": ASSET_ROLE_SOURCE,
                    "input_index": 0,
                }
            )
        outcome = await _recorder(service).record(
            relative_path=relative_path,
            source_node_id=source_node_id,
            dependencies=tuple(record_dependencies),
            # 只有"画布上真有这张源卡、且没被要求跳过画布"时才原地回填。
            replace_node_id=source_node_id if fill_source else None,
            node_extra_data=(
                _generation_identity_data(source_node) if fill_source else None
            ),
            size_override=_node_size_override(source_node) if fill_source else None,
        )
        if placeholder is not None:
            if outcome.enrolled:
                await _asr_cleanup_placeholder(service, placeholder)
            else:
                await _asr_fail_placeholder(
                    service, placeholder, f"{model} 成功但资产入册失败"
                )
        width, height = await _probe_output_size(Path(result.outputs[0]))
        # 成功体不只回路径——**参数有没有生效**也要说真话。
        # `applied_params`：真被消费的；`ignored_params`：收下但不生效的名字 → 原因
        # （原因来自工作流货单的 `ignored_params`，用户可读）。UI 靠这两格上屏。
        return {
            OK_KEY: True,
            PATH_KEY: relative_path,
            "width": width,
            "height": height,
            "applied_params": list(result.applied_params),
            "ignored_params": dict(result.ignored_params),
        }
    except asyncio.CancelledError:
        # ★ 取消不是 `Exception`（`CancelledError` ⊂ `BaseException`）——
        # 老写法够不着它，占位卡会永远停在 generating。shield 住写回，再原样上抛取消。
        await _fail_placeholder_on_cancel(service, placeholder)
        raise
    except Exception as error:
        # ★ 跑失败 ⇒ 占位卡翻失败态，**再 rethrow**（`failPlaceholder` ＋
        # throw；形状同卡 8 那份做法）。
        # 传 `str(error)`：与 `_image_edit_error_response` 出网体的 `user_message` 同源。
        # `_asr_fail_placeholder` 自己就是 best-effort（失败只 warn）——**不许**让它把原错遮掉。
        await _asr_fail_placeholder(service, placeholder, str(error))
        raise


async def enhance_image_media_kit(
    service: Any,
    *,
    image_path: str,
    source_node_id: Any,
    filename: Any,
    tool_version: Any,
    multiple: Any,
    target_width: Any,
    target_height: Any,
    placeholder_id: Any,
    skip_canvas_node: Any,
    aspect_ratio: Any,
) -> dict[str, Any]:
    """
    卡 2：图片增强服务方法。

     ★ 那一跳还把长边/比例过一道闸——
     那是**云侧入参预处理**（重采样到暂存目录），本仓本地轨自己做归一，不在这里。
    """
    resolved = resolve_input_path(os.fspath(service.workspace_dir), image_path)
    params = {
        "tool_version": tool_version,
        "multiple": multiple,
        "target_width": target_width,
        "target_height": target_height,
        "aspect_ratio": aspect_ratio,
    }
    # 清扫旋钮：`truetrue`（，注释
    # 「Toolbar fire-and-forget: keep every failed attempt visible.」）⇒ 不扫旧红卡。
    return await _image_edit(
        service,
        operation=OPERATION_ENHANCE_IMAGE,
        model=MODEL_ENHANCE_IMAGE,
        inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path=resolved),),
        params=params,
        filename=filename,
        source_node_id=source_node_id,
        skip_sweep=True,
        placeholder_id=placeholder_id,
        skip_canvas_node=skip_canvas_node,
        dependencies=(
            {"parent_path": image_path, "role": ASSET_ROLE_SOURCE, "input_index": 0},
        ),
    )


async def erase_image(
    service: Any,
    *,
    image_data_uri: str,
    bboxes: Any,
    bbox: Any,
    resolution: Any,
    aspect_ratio: Any,
    prompt: Any,
    source_node_id: Any,
    filename: Any,
) -> dict[str, Any]:
    """
    卡 3：擦除服务方法。

     ★ 域内闸（分两支）
     - 一个有效框都没有、`prompt` 也为空 ⇒ 抛那句——
     **不许**悄悄回一个"擦了个空"的产物。
     - 一个有效框都没有、但 `prompt` 非空 ⇒ **放行**：产品默认本地轨是
     `flux3_klein_erase`（无框纯指令版），货单不消费 `bboxes`／`bbox`，只吃
     `prompt`（`comfyui-workflows/flux3_klein_erase.manifest.json`）。此时
     `params` **不带** `bboxes`／`bbox`——带了也只会被货单列成 ignored 上屏。
     Why 不在这里判工作流：路由层拿不到货单；本文件只按"有没有用户文字"分叉。
     云轨/Seedream 的代码路径未被本文件改写（云轨今天还没接真调用）。

     ★ 本仓增补：可选 `prompt`。**只有用户真给了才进
     `params`**；缺省/纯空白 ⇒ 这一格都不发。Why 默认句不在这里补：补了就会
     进 `job.params`，切回 IOPaint 时被货单列成 `ignored_params.prompt` 上屏——而用户
     根本没给过提示词，回体把"默认句没生效"说成"你给的提示词没生效"（漂移）。
     FLUX3 无框擦除要的那句默认指令由**本地适配器**在货单真声明 `prompt` 时补
     （`media_editor_local._inject`）：默认句本身不进回体（不会出现在
     `ignored_params`）；它真被消费这件事在 `applied_params` 里如实报 `prompt`。
    """
    boxes = _resolve_erase_boxes(bboxes, bbox)
    # 用户真给了文字才算"无框纯文字擦除"；纯空白＝没给（与擦除那条同一把 trim 尺）。
    user_prompt = prompt if isinstance(prompt, str) and trim_text(prompt) != "" else None
    if not boxes and user_prompt is None:
        raise MediaEditInvalidInputError(SEEDREAM_ERASE_NEEDS_BBOX_MESSAGE)
    params: dict[str, Any] = {"resolution": resolution, "aspect_ratio": aspect_ratio}
    # ★ 只把**用户输入**放进 params（空白＝没给）。默认句归本地适配器，
    # 这样 IOPaint 回切时不会多出一条"你给的 prompt 没生效"的假上屏。
    if user_prompt is not None:
        params["prompt"] = user_prompt
    # ★ 无框纯文字分支不带框；有框时保持原样。
    if boxes:
        if isinstance(bboxes, list) and bboxes:
            params["bboxes"] = bboxes
        elif bbox:
            params["bbox"] = bbox
    # 清扫旋钮：**不传**——第 7 参是 `void 0`⇒ 建新卡时扫掉
    # 同源同 prompt 的旧红卡，重试不积卡。
    return await _image_edit(
        service,
        operation=OPERATION_ERASE,
        model=MODEL_ERASE,
        inputs=(MediaInput(role=INPUT_ROLE_SOURCE, data_uri=image_data_uri),),
        params=params,
        filename=filename,
        source_node_id=source_node_id,
    )


async def redraw_image(
    service: Any,
    *,
    image_data_uri: str,
    bbox: Any,
    mask_data_uri: Any,
    reference_image_data_uri: Any,
    model: Any,
    resolution: Any,
    prompt: str,
    source_node_id: Any,
    filename: Any,
    aspect_ratio: Any,
) -> dict[str, Any]:
    """
    卡 4：重绘服务方法。

     ★ 分岔键是**用户入参 `model`**——不是 env。Seedream 支要求 prompt
     里含合法 `<bbox>` 令牌，nano 支不看。
    """
    if model == REDRAW_MODEL_SEEDREAM and not SEEDREAM_BBOX_TOKEN_RE.search(prompt):
        raise MediaEditInvalidInputError(SEEDREAM_REDRAW_NEEDS_BBOX_TOKEN_MESSAGE)
    inputs = [MediaInput(role=INPUT_ROLE_SOURCE, data_uri=image_data_uri)]
    if isinstance(mask_data_uri, str) and mask_data_uri:
        inputs.append(MediaInput(role=INPUT_ROLE_MASK, data_uri=mask_data_uri))
    if isinstance(reference_image_data_uri, str) and reference_image_data_uri:
        inputs.append(MediaInput(role=INPUT_ROLE_REFERENCE, data_uri=reference_image_data_uri))
    # 清扫旋钮：**不传**—— nano 支只传 6 参、Seedream 支第 7 参 `void 0`
    # ⇒ 重试扫旧红卡。
    return await _image_edit(
        service,
        operation=OPERATION_REDRAW,
        model=MODEL_REDRAW,
        inputs=tuple(inputs),
        params={
            "bbox": bbox,
            "model": model,
            "resolution": resolution,
            "prompt": prompt,
            "aspect_ratio": aspect_ratio,
        },
        filename=filename,
        source_node_id=source_node_id,
    )


async def outpaint_image(
    service: Any,
    *,
    image_data_uri: str,
    resolution: Any,
    aspect_ratio: Any,
    offsets: Mapping[str, int] | None = None,
    source_node_id: Any,
    filename: Any,
    prompt: Any = "",
) -> dict[str, Any]:
    """
    卡 5：扩图服务方法——全族**最简单**的形状。

     ★ 产品路径多收四个 offsets（`offset_left/top/right/bottom`）
     原样进 `params`；货单把它们同时落到 `pad.*` 与 `composite.x/y`。路由不重算扩边。
     不传 offsets ⇒ 模板默认扩边（旧调用形状与直接喂工作流的非产品验证都还能跑）。

     ★ 可选 `prompt`。只有用户真给了
     非空白串才进 `params`；缺省/空白 ⇒ `params` 与旧调用相同。
    """
    params: dict[str, Any] = {"resolution": resolution, "aspect_ratio": aspect_ratio}
    if offsets:
        params.update(offsets)
    # ★ 空白＝没给（同擦除那条的口径）——不把用户没给过的值带下去。
    if isinstance(prompt, str) and trim_text(prompt) != "":
        params["prompt"] = prompt
    # 清扫旋钮：**不传**——只传 6 参⇒ 重试扫旧红卡。
    return await _image_edit(
        service,
        operation=OPERATION_OUTPAINT,
        model=MODEL_OUTPAINT,
        inputs=(MediaInput(role=INPUT_ROLE_SOURCE, data_uri=image_data_uri),),
        params=params,
        filename=filename,
        source_node_id=source_node_id,
    )


async def move_object_image(
    service: Any,
    *,
    image_paths: list[str],
    prompt: str,
    resolution: Any,
    source_node_id: Any,
    filename: Any,
) -> dict[str, Any]:
    """
    卡 6：移动对象服务方法——**本仓改语义**。

     ★ 用户定稿：是**两图**（图 1 ＝ 带框指令图／图 2 ＝ 干净版
     ），要框选＋选区示意图；改成**单图＋位置描述**——
     `image_paths` 恰 1 条源图，`prompt` 原样进工作流参数（本地货单绑 `pos.prompt`）
     不再需要示意图。撤法见 `MOVE_OBJECT_IMAGE_COUNT` 的注释。

     依赖边只记**可持久化**的路径——
     单图时就是那一条（`input_index=0`）。
    """
    workspace_dir = os.fspath(service.workspace_dir)
    resolved = [resolve_input_path(workspace_dir, path) for path in image_paths]
    persistable = _persistable_source_paths(image_paths)
    # 清扫旋钮：**不传**——只传 6 参⇒ 重试扫旧红卡。
    return await _image_edit(
        service,
        operation=OPERATION_MOVE_OBJECT,
        model=MODEL_MOVE_OBJECT,
        inputs=tuple(
            MediaInput(role=INPUT_ROLE_SOURCE, path=path) for path in resolved
        ),
        params={"resolution": resolution, "prompt": prompt},
        filename=filename,
        source_node_id=source_node_id,
        dependencies=tuple(
            {
                "parent_path": path,
                "role": ASSET_ROLE_SOURCE,
                "input_index": index,
            }
            for index, path in enumerate(persistable)
        ),
    )


async def text_edit(
    service: Any,
    *,
    image_data_uri: str,
    bbox: Any,
    prompt: str,
    source_node_id: Any,
    filename: Any,
) -> dict[str, Any]:
    """
    ★ 图片文字编辑。

     复用 `_image_edit`——它与重绘/擦除同属 1→1 图片编辑：成功回源卡、补血缘
     失败不覆盖（六类落地自动生效）。

     ★ 蒙版不在这里造：`bbox` 只是**用户框选的原样**（可选），本地适配器
     `ensure_text_edit_mask` 负责"有框 ⇒ 框内白/框外黑；无框 ⇒ 全图白"。
     路由少造一层，云端轨将来接官方 API 时也拿得到框的原始语义。
    """
    params: dict[str, Any] = {"prompt": prompt}
    if bbox is not None:
        params["bbox"] = bbox
    # 清扫旋钮：**不传**——与擦除/重绘/扩图/移物同族 `void 0` ⇒ 重试扫旧红卡。
    return await _image_edit(
        service,
        operation=OPERATION_TEXT_EDIT,
        model=MODEL_TEXT_EDIT,
        inputs=(MediaInput(role=INPUT_ROLE_SOURCE, data_uri=image_data_uri),),
        params=params,
        filename=filename,
        source_node_id=source_node_id,
    )


async def remove_background(
    service: Any,
    *,
    image_path: str,
    source_node_id: Any,
    filename: Any,
) -> dict[str, Any]:
    """卡 7：去背景服务方法——3 键、单后端、单产物。"""
    resolved = resolve_input_path(os.fspath(service.workspace_dir), image_path)
    # 清扫旋钮：`truetrue`（，同 enhance 那条
    # 「keep every failed attempt visible」注释）⇒ 不扫旧红卡。
    return await _image_edit(
        service,
        operation=OPERATION_REMOVE_BACKGROUND,
        model=MODEL_REMOVE_BACKGROUND,
        inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path=resolved),),
        params={},
        filename=filename,
        source_node_id=source_node_id,
        skip_sweep=True,
        dependencies=(
            {"parent_path": image_path, "role": ASSET_ROLE_SOURCE, "input_index": 0},
        ),
    )


async def layer_decompose(
    service: Any,
    *,
    image_path: str,
    prompt: Any,
    largest_size: Any,
    layers: Any,
    source_node_id: Any,
    filename: Any,
) -> dict[str, Any]:
    """
    卡 8：图层分解服务方法——**全族最复杂的一条**。

     四处与其余七条不同：① **一次请求 N 个产物**；② 落点是**目录**
     ③ 多一跳**建组**（`addNodesAndGroup({label:"图层拆分", layout:"grid"})`
     ）；④ 失败时 `failPlaceholder` 之后**rethrow**。
    """
    del filename  # 图层名由执行体按**后端自己的文件名**落
    workspace_dir = os.fspath(service.workspace_dir)
    resolved = resolve_input_path(workspace_dir, image_path)
    # ★ 作业参数由"只给用户真给过的值"拼成——prompt／largest_size／
    # layers 各自判有没有给；都不给就是空表。给了就原样透传
    # （货单 `params.largest_size` → 工作流 `82.largest_size`、
    # `params.layers` → 工作流 `118.layers`，见 seam 测试）。
    job_params: dict[str, Any] = {}
    if isinstance(prompt, str):
        job_params["prompt"] = prompt
    if isinstance(largest_size, int) and not isinstance(largest_size, bool):
        job_params["largest_size"] = largest_size
    if isinstance(layers, int) and not isinstance(layers, bool):
        job_params["layers"] = layers
    placeholder = await _media_edit_add_placeholder(
        service,
        source_node_id=source_node_id,
        model=MODEL_LAYER_DECOMPOSE,
        media_type=MEDIA_TYPE_IMAGE,
        # 卡 8 的清扫旋钮传 `True`——同族里除 enhance/remove-bg
        # 外的第三个 true。
        skip_sweep=True,
    )
    try:
        # Why 挪线程：落点目录要 `mkdir`（同步盘调用）；本函数是 async 服务方法，
        # 直跑会卡住事件循环。
        output_dir = await asyncio.to_thread(_media_edit_output_dir, service)
        result = await _run_media_edit(
            MediaEditJob(
                operation=OPERATION_LAYER_DECOMPOSE,
                inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path=resolved),),
                params=job_params,
                output_dir=str(output_dir),
            )
        )
        asset_ids: list[str] = []
        for absolute in result.outputs:
            outcome = await _recorder(service).record(
                relative_path=to_workspace_relative(workspace_dir, absolute),
                source_node_id=source_node_id,
                # Why 同一源图喂出 N 个图层：每个产物都必须能独立回溯，图层序号不是输入序号。
                dependencies=(
                    {"parent_path": image_path, "role": ASSET_ROLE_SOURCE, "input_index": 0},
                ),
                attach_to_canvas=False,
            )
            if outcome.enrolled and outcome.asset_id is not None:
                asset_ids.append(outcome.asset_id)
        grouped = await add_nodes_and_group(
            service,
            source_node_id=source_node_id,
            asset_ids=asset_ids,
            label=LAYER_DECOMPOSE_GROUP_LABEL,
            layout=LAYER_DECOMPOSE_GROUP_LAYOUT,
        )
        if placeholder is not None:
            if asset_ids:
                await _asr_cleanup_placeholder(service, placeholder)
            else:
                await _asr_fail_placeholder(
                    service, placeholder, "Layer decompose returned no asset"
                )
        return {
            OK_KEY: True,
            "asset_ids": asset_ids,
            "node_ids": grouped["nodeIds"],
            "group_id": grouped["groupId"],
        }
    except asyncio.CancelledError:
        # ★ 同 `_image_edit`——取消也要把占位卡收成错误态再上抛。
        await _fail_placeholder_on_cancel(service, placeholder)
        raise
    except Exception as error:
        # catch ⇒ `failPlaceholder` 之后 **rethrow**⇒ 出网 500。
        await _asr_fail_placeholder(service, placeholder, str(error))
        raise


# ── 八条的路由层 ────────────────────────────────────────────────────────


def _image_edit_error_response(error: BaseException, label: str) -> JSONResponse:
    """
    图片编辑六条的失败体：**图片编辑执行的三键**，逐卡带自己的 `label`。

     - 本族失败⇒ 500 ＋ `{ok:false,error,user_message}`
     `error` ＝ `` `${label} failed: ${msg}` ``；`user_message` 照
     `pickUserMessage({error: msg}, msg)`——那个函数两条分支都回 `msg`
     ⇒ 就是**同一句**。
     ★ 这与"真句只进日志"的旧口径**相反**：就是把能让用户看懂的那句放进体里
     。
     ⚠️ `MediaEditUpstreamError` 自带的 `status_code` **故意不透传**：这一跳固定 500
     （`HttpException({...}, 500)`），透传会把"回 502"变成 502（ASR 那条才透传，两族不同）。
     - 非本族（越界／ffmpeg／门忙）⇒ 走既有 `_map_error`（既有面照旧；越界那一格仍是 400）。
    """
    # 三类前置是**新状态**，先于"本族 500 三键"分流。
    precondition = _precondition_error_response(error)
    if precondition is not None:
        return precondition
    if isinstance(error, MediaEditError):
        message = str(error)
        logger.error("编辑失败（%s）：%s", label, message, exc_info=True)
        content: dict[str, Any] = {
            OK_KEY: OK_FALSE,
            ERROR_KEY: f"{label} failed: {message}",
            USER_MESSAGE_KEY: message,
        }
        # 只有**带稳定码**的本族错误（今天＝`MediaEditUnreadableImageError`）
        # 多带一个 `code`——前端按码查中文表、排障按码归因。其余错误体的三键
        # 不变（既有逐卡断言照旧），所以这里是**条件追加**，不是改形状。
        code = getattr(error, "code", None)
        if isinstance(code, str) and code:
            content["code"] = code
        return JSONResponse(status_code=500, content=content)
    return _map_error(error)


async def _read_and_validate(
    request: Request, allowed: frozenset[str], extractor: Any
) -> tuple[dict[str, Any] | None, Response | None]:
    """八条路由**共用**的前三步：读体 → 多带键闸 → DTO 校验（DRY，別抄八遍）。"""
    payload, failure = await _read_payload(request)
    if failure is not None:
        return None, failure
    unknown = _unknown_property(payload, allowed)
    if unknown is not None:
        return None, _bad_request(INVALID_REQUEST_CODE, unknown)
    body, message = extractor(payload)
    if body is None or message is not None:
        return None, _bad_request(INVALID_REQUEST_CODE, message or "")
    return body, None


@router.post(LIP_SYNC_ROUTE, status_code=status.HTTP_201_CREATED)
async def lip_sync_route(request: Request) -> Response:
    """
    `POST /api/edit/lip-sync`。

     ★ 失败面＝**裸抛**： `lipSync` 方法体内**没有 try/catch**
     ⇒ 抛出去落**框架兜底**，**不手写体**。
     这里只留越界那一格（`AssetCenterHttpError` ⇒ `_map_error` 的 400，本仓既有面）。
     ★ `MediaEditUnsupportedError`（本地轨缺能力）不再裸抛——改
     500＋`LIP_SYNC_CLOUD_ONLY` 结构体（与 `FFMPEG_UNAVAILABLE` 同族）；其余异常仍裸抛。
    """
    body, failure = await _read_and_validate(request, LIP_SYNC_FIELDS, _extract_lip_sync_request)
    if failure is not None:
        return failure
    assert body is not None
    try:
        content = await lip_sync(
            request.app.state.canvas_service,
            video_path=body["video_path"],
            audio_path=body["audio_path"],
            filename=body["filename"],
            source_node_id=body["source_node_id"],
            prompt=body["prompt"],
        )
    except AssetCenterHttpError as error:
        return _map_error(error)
    except MediaEditUnsupportedError as error:
        # 本地轨缺能力：结构化 500＋专用 code；工程只进日志，不上网。
        logger.error("lip sync unsupported: %s", error, exc_info=True)
        return JSONResponse(
            status_code=500,
            content={
                "code": LIP_SYNC_CLOUD_ONLY_CODE,
                "message": LIP_SYNC_CLOUD_ONLY_MESSAGE,
            },
        )
    except Exception as error:  # noqa: BLE001 —— 其余照旧**裸抛**
        # 只有"前置没满足"这一族换成结构化 503；别的错继续裸抛落框架兜底。
        precondition = _precondition_error_response(error)
        if precondition is not None:
            return precondition
        raise
    return content


@router.post(ENHANCE_IMAGE_ROUTE, status_code=status.HTTP_201_CREATED)
async def enhance_image_route(request: Request) -> Response:
    """
    `POST /api/edit/enhance-image`（图片增强服务方法）。
    """
    body, failure = await _read_and_validate(
        request, ENHANCE_IMAGE_FIELDS, _extract_enhance_image_request
    )
    if failure is not None:
        return failure
    assert body is not None
    try:
        content = await enhance_image_media_kit(
            request.app.state.canvas_service,
            image_path=body["image_path"],
            source_node_id=body["source_node_id"],
            filename=body["filename"],
            tool_version=body["tool_version"],
            multiple=body["multiple"],
            target_width=body["target_width"],
            target_height=body["target_height"],
            placeholder_id=body["placeholder_id"],
            skip_canvas_node=body["skip_canvas_node"],
            aspect_ratio=body["aspect_ratio"],
        )
    except (AssetCenterHttpError, MediaEditError, FfmpegError, AsyncSemaphoreError) as error:
        return _image_edit_error_response(error, IMAGE_EDIT_LABEL_ENHANCE_IMAGE)
    return content


@router.post(ERASE_ROUTE, status_code=status.HTTP_201_CREATED)
async def erase_route(request: Request) -> Response:
    """`POST /api/edit/erase`。"""
    body, failure = await _read_and_validate(
        request, ERASE_FIELDS, _extract_erase_request
    )
    if failure is not None:
        return failure
    assert body is not None
    try:
        content = await erase_image(
            request.app.state.canvas_service,
            image_data_uri=body["image_data_uri"],
            bboxes=body["bboxes"],
            bbox=body["bbox"],
            resolution=body["resolution"],
            aspect_ratio=body["aspect_ratio"],
            prompt=body["prompt"],
            source_node_id=body["source_node_id"],
            filename=body["filename"],
        )
    except (AssetCenterHttpError, MediaEditError, FfmpegError, AsyncSemaphoreError) as error:
        return _image_edit_error_response(error, IMAGE_EDIT_LABEL_ERASE)
    return content


@router.post(REDRAW_ROUTE, status_code=status.HTTP_201_CREATED)
async def redraw_route(request: Request) -> Response:
    """
    `POST /api/edit/redraw`。

     ★ 卡 4 的 `label` **随入参 `model` 分岔**
     Seedream 支＝`Image redraw`，其余（含没给）＝`Image redraw`。
    """
    body, failure = await _read_and_validate(
        request, REDRAW_FIELDS, _extract_redraw_request
    )
    if failure is not None:
        return failure
    assert body is not None
    try:
        content = await redraw_image(
            request.app.state.canvas_service,
            image_data_uri=body["image_data_uri"],
            bbox=body["bbox"],
            mask_data_uri=body["mask_data_uri"],
            reference_image_data_uri=body["reference_image_data_uri"],
            model=body["model"],
            resolution=body["resolution"],
            prompt=body["prompt"],
            source_node_id=body["source_node_id"],
            filename=body["filename"],
            aspect_ratio=body["aspect_ratio"],
        )
    except (AssetCenterHttpError, MediaEditError, FfmpegError, AsyncSemaphoreError) as error:
        label = (
            IMAGE_EDIT_LABEL_REDRAW_SEEDREAM
            if body["model"] == REDRAW_MODEL_SEEDREAM
            else IMAGE_EDIT_LABEL_REDRAW_NANO
        )
        return _image_edit_error_response(error, label)
    return content


@router.post(OUTPAINT_ROUTE, status_code=status.HTTP_201_CREATED)
async def outpaint_route(request: Request) -> Response:
    """
    `POST /api/edit/outpaint`（扩图服务方法）。
    """
    body, failure = await _read_and_validate(
        request, OUTPAINT_FIELDS, _extract_outpaint_request
    )
    if failure is not None:
        return failure
    assert body is not None
    try:
        content = await outpaint_image(
            request.app.state.canvas_service,
            image_data_uri=body["image_data_uri"],
            resolution=body["resolution"],
            aspect_ratio=body["aspect_ratio"],
            offsets=body.get("offsets"),
            source_node_id=body["source_node_id"],
            filename=body["filename"],
            prompt=body["prompt"],
        )
    except (AssetCenterHttpError, MediaEditError, FfmpegError, AsyncSemaphoreError) as error:
        return _image_edit_error_response(error, IMAGE_EDIT_LABEL_OUTPAINT)
    return content


@router.post(MOVE_OBJECT_ROUTE, status_code=status.HTTP_201_CREATED)
async def move_object_route(request: Request) -> Response:
    """
    `POST /api/edit/move-object`（移动对象服务方法）。

     ★ 本仓语义变更：体是**单图＋位置描述**（`image_paths` 恰 1 条 ＋
     `prompt_extract_move_object_request`
     （含 `prompt` 的 500 字符上限），失败面仍是本族的三键 500（`user_message`）。
    """
    body, failure = await _read_and_validate(
        request, MOVE_OBJECT_FIELDS, _extract_move_object_request
    )
    if failure is not None:
        return failure
    assert body is not None
    try:
        content = await move_object_image(
            request.app.state.canvas_service,
            image_paths=body["image_paths"],
            prompt=body["prompt"],
            resolution=body["resolution"],
            source_node_id=body["source_node_id"],
            filename=body["filename"],
        )
    except (AssetCenterHttpError, MediaEditError, FfmpegError, AsyncSemaphoreError) as error:
        return _image_edit_error_response(error, IMAGE_EDIT_LABEL_MOVE_OBJECT)
    return content


@router.post(TEXT_EDIT_ROUTE, status_code=status.HTTP_201_CREATED)
async def text_edit_route(request: Request) -> Response:
    """
    `POST /api/edit/text-edit`。

     体：`image_data_uri`（必填）＋ `bbox`（可选）＋ `prompt`（必填）＋
     `source_node_id`／`filename`（可选）。校验在 `_extract_text_edit_request`
     失败面走图片编辑族三键 500（它复用 `_image_edit`）。
    """
    body, failure = await _read_and_validate(
        request, TEXT_EDIT_FIELDS, _extract_text_edit_request
    )
    if failure is not None:
        return failure
    assert body is not None
    try:
        content = await text_edit(
            request.app.state.canvas_service,
            image_data_uri=body["image_data_uri"],
            bbox=body["bbox"],
            prompt=body["prompt"],
            source_node_id=body["source_node_id"],
            filename=body["filename"],
        )
    except (AssetCenterHttpError, MediaEditError, FfmpegError, AsyncSemaphoreError) as error:
        return _image_edit_error_response(error, IMAGE_EDIT_LABEL_TEXT_EDIT)
    return content


@router.post(REMOVE_BACKGROUND_ROUTE, status_code=status.HTTP_201_CREATED)
async def remove_background_route(request: Request) -> Response:
    """
    `POST /api/edit/remove-background`（去背景服务方法）。
    """
    body, failure = await _read_and_validate(
        request, REMOVE_BACKGROUND_FIELDS, _extract_remove_background_request
    )
    if failure is not None:
        return failure
    assert body is not None
    try:
        content = await remove_background(
            request.app.state.canvas_service,
            image_path=body["image_path"],
            source_node_id=body["source_node_id"],
            filename=body["filename"],
        )
    except (AssetCenterHttpError, MediaEditError, FfmpegError, AsyncSemaphoreError) as error:
        return _image_edit_error_response(error, IMAGE_EDIT_LABEL_REMOVE_BACKGROUND)
    return content


@router.post(LAYER_DECOMPOSE_ROUTE, status_code=status.HTTP_201_CREATED)
async def layer_decompose_route(request: Request) -> Response:
    """
    `POST /api/edit/layer-decompose`（图层分解服务方法）。

     ★ 失败面＝**裸抛**： catch 里 `failPlaceholder` 之后 `throw err;`
     ⇒ 出网落**框架兜底**（同卡 1），**不手写体**。
     这里只留越界那一格（`AssetCenterHttpError` ⇒ `_map_error` 的 400，本仓既有面）。
    """
    body, failure = await _read_and_validate(
        request, LAYER_DECOMPOSE_FIELDS, _extract_layer_decompose_request
    )
    if failure is not None:
        return failure
    assert body is not None
    try:
        content = await layer_decompose(
            request.app.state.canvas_service,
            image_path=body["image_path"],
            prompt=body["prompt"],
            largest_size=body["largest_size"],
            layers=body["layers"],
            source_node_id=body["source_node_id"],
            filename=body["filename"],
        )
    except AssetCenterHttpError as error:
        return _map_error(error)
    except Exception as error:  # noqa: BLE001 —— 其余照旧**裸抛**
        # 前置没满足 ⇒ 结构化 503（占位卡的错误态已在服务层翻过，见 `layer_decompose`）。
        precondition = _precondition_error_response(error)
        if precondition is not None:
            return precondition
        raise
    return content


# ══════════════════════════════════════════════════════════════════════
# 视频超分两条轨（用户裁「双轨 双路由（API ＋ 自己的卡）」）
# ══════════════════════════════════════════════════════════════════════
#
# | 路由 | 卡 | 装饰器 | DTO | 执行者 |
# |---|---|---|---|---|
# | `POST /api/edit/super-resolution` | 卡 9 | | `SuperResolutionDto` | 云网关 tool 超分 |
# | `POST /api/edit/video-upscale` | 卡 11 | | `VideoUpscaleDto` | MiniMax H3 enhancement |
#
# ## ★★ 失败面：这两条**不是 500**（与上面那 8 条相反，别抄成一份）
#
# 本文件头那一段劈的分水岭（8 条要做＝全抛 ⇒ 500／4 条后置＝全 in-band ⇒ 201）——
# 这两条是**后置那一族的前两条**，今天**路由建起来了，失败面照旧 in-band**：
#
# | 卡 | 失败体 | 键数 | |
# |---|---|---|---|
# | 9 | `{ok:false, error:"Super resolution failed: …"}` | **2** | |
# | 11 | `{ok:false, error:"Video upscale failed: …", error_code, user_message}` | **4** | |
#
# ⇒ **不许**拿 `_image_edit_error_response`（那是 500 ＋ 三键）来收这两条。
#
# ## ★ 失败面（核对后定稿）
#
# 两条的成败体照上面那张表：卡 9 两键、卡 11 四键，都是 in-band 201。
#
# - 卡 9 `super_resolution`：成功体**恰两键** `{ok: true, path: <工作区相对路径>}`；
#   失败体两键，`error` 前缀 `Super resolution failed: `。本地轨前置没满足那一格
#   另走结构化 503（`_precondition_error_response`）。
# - 卡 11 `video_upscale`：成功体同两键；失败体四键（多 `error_code` /
#   `user_message`），`error` 前缀 `Video upscale failed: `；`user_message` 就是
#   原始错误串，不加工。
# - 卡 11 的 DTO 五格见 `_extract_video_upscale_request`；提交体（`submitEnhancement`）
#   的两个键是 `source_task_id` / `resolution`。
#
# 同一口径也落在 `web/src/edit/mediaEditApi.ts`／`mediaEditOps.ts`／
# `mediaEditOps.test.ts` 与 `tests/server/test_media_edit_super_resolution_routes.py`。
#
# ## 那两枚钮的挂点（前端那一半在 `web/src/edit/mediaEditOps.ts`）
#
# 视频工具条第 1 项那枚钮（label「H3 2K 超分」）打的是**卡 11**
# 卡 9 那条在渲染端**零消费者**（只有常量行）。本仓按用户定案把两条都用上：
# 本地轨（FlashVSR，卡 9）＋ 云轨（H3 原生超分，卡 11），选轨口在前端。


SUPER_RESOLUTION_ROUTE: Final = "/api/edit/super-resolution"
VIDEO_UPSCALE_ROUTE: Final = "/api/edit/video-upscale"

# 两条的体键白名单（逐块照 DTO；见上面那两个 extractor）。
SUPER_RESOLUTION_FIELDS: Final[frozenset[str]] = frozenset(
    {"video_path", "resolution", "filename", "source_node_id"}
)
VIDEO_UPSCALE_FIELDS: Final[frozenset[str]] = frozenset(
    {"video_path", "provider_task_id", "resolution", "filename", "source_node_id"}
)

# 卡 11 的 `resolution` 取值域。
VIDEO_UPSCALE_RESOLUTIONS: Final[tuple[str, ...]] = ("2K",)

# 卡 11 失败体里那一格。
# 两条的 `error` 外壳＝``f"{label} failed: {message}"``。
VIDEO_UPSCALE_ERROR_LABEL: Final = "Video upscale"
SUPER_RESOLUTION_ERROR_LABEL: Final = "Super resolution"

# ── 本地轨超分的 `resolution` → 工作流宽高（本仓自定映射）──
#
# ## 配方出处（成功枪，E 盘原始记录）
#
# E 盘测试产物里 1080p 复跑目录的记录（枪 13；与枪 12
# 同参、产物节相同）
#   - 工作流参数 `576×1024 / scale=2` ⇒ 输出 `1152×2048`；
#   - 源片实体 `768×1376`（管线内部先降到 LQ `576×1024`，再 ×2）；
#   - 峰值显存 29,158 MiB（卡 32,607 MiB，余量 ≈3,450 MiB）。
# `11-超分-1080p-BSA-1152x2048\` 目录的记录另记：该档是"≥1080×1920"的**最小 64 倍数档**
#（`w`／`h` 必须是 64 的倍数，否则目标边长被 128 向下取整会多裁一次）。
#
# ## 映射规则（默认目标 1080p；2K 只作显式选项）
#
# 按用户的 UX 标准：**全幅不裁，选最接近源比例的 64 倍数对**。
# 工作流的 `width/height` 是**先中心裁切、再放大**的 LQ 输入尺寸——参数比例与源片
# 不同就会裁掉边缘，所以选档先看比例，但不得低于分辨率下限。
#
# 1. **以源片宽高为基准**（工作流的 `width/height` 本就是 LQ 输入尺寸），`scale=2`；
# 2. ★ 硬上限＝成功枪的**输出像素数 1152×2048**（32GB 卡已验证的预算），即参数面积
#    ≤ 589,824。源片再大也只在这个预算内取档，防 24.20+6.46 GiB > 31.36 GiB 重演；
# 3. 预算内枚举 `width`（64 的倍数）；每个 `width` 按源比例算理想高度，
#    向下／向上各取最近 64 倍数，再各 ±64 作为候选高度；
# 4. 比例误差用整数交叉相乘 `|width×源高 - height×源宽|`（0＝完全同比例）；
#    跨档比较按候选面积归一化（＝比较 `|源高/height - 源宽/width|`），
#    否则同比例的小档误差更小，会偏向小尺寸；
# 5. **先筛达标＋预算内**：1080p 达标＝输出短边≥1080（`_super_resolution_target_edges`
#    对 1080p 回 `(1080, None)`，长边不参与门控，4:3 的 1536×1152 靠这条成立）；
#    2K 达标＝短边≥1080 且长边≥2048。
#    达标候选里取归一化误差最小；同误差取面积最大（同比例时输出更大，
#    1024×1024⇒768×768 的金值也靠这条成立）；
# 6. 2K 预算内没有达标候选 ⇒ 回 1080p 最佳（不降到低于 1080p 的误差档）；
#    达标候选为空 ⇒ 全预算里取误差最小（同误差取面积最大）。
#
# 金值（用户给定）：640×360 ⇒ 1024×576（输出 2048×1152）；
# 360×640 ⇒ 576×1024（输出 1152×2048）；4:3 源 ⇒ 768×576（输出 1536×1152）；
# 1920×1200 ⇒ 896×576（输出 1792×1152；达标候选里归一化误差 0.0595 最小）。
# "目标边等比放大再封顶"的算法会给出 16:9 源 960×576（5:3）、4:3 源 1792×1280
# （★ 7:5，不是 4:3——复核时旧标注有误；相对 4:3 源裁约 4.76%）。
#
# ★ 本仓自定＋撤法：目标档与像素预算（第 2、5 条）不是"行业标准"，是把成功枪的观测值当预算。
#   要撤／改：删掉本段两个常量与该函数，`super_resolution` 回到"不递尺寸参数、
#   用工作流默认档"（旧行为），工作流默认档仍是安全档。
SUPER_RESOLUTION_DEFAULT_TARGET: Final = "1080p"
SUPER_RESOLUTION_TARGET_2K: Final = "2K"
SUPER_RESOLUTION_TARGET_SHORT_EDGE: Final = 1080
SUPER_RESOLUTION_2K_LONG_EDGE: Final = 2048
SUPER_RESOLUTION_SUCCESS_WIDTH: Final = 576
SUPER_RESOLUTION_SUCCESS_HEIGHT: Final = 1024
SUPER_RESOLUTION_SUCCESS_SCALE: Final = 2
SUPER_RESOLUTION_SUCCESS_OUTPUT_WIDTH: Final = 1152
SUPER_RESOLUTION_SUCCESS_OUTPUT_HEIGHT: Final = 2048
# Why 用输出像素做预算而不是 `width×height`：显存 ∝ 输出的像素总量
#。
SUPER_RESOLUTION_MAX_OUTPUT_PIXELS: Final = (
    SUPER_RESOLUTION_SUCCESS_OUTPUT_WIDTH * SUPER_RESOLUTION_SUCCESS_OUTPUT_HEIGHT
)
# `FlashVSR_node.py` 的 `width/height` 是 `step=64`；64 的倍数 ×2 后是 128 的倍数。
SUPER_RESOLUTION_DIMENSION_STEP: Final = 64


def _super_resolution_target_edges(
    resolution: Any,
) -> tuple[int, int | None] | None:
    """
    `resolution` →（目标短边, 目标长边）；不认识／没给 ⇒ `None`。

     取值域是**本仓自定**：`1080p`（默认）与
     `2K`（显式选项）。大小写不敏感；`2K` 是前端今天发的那个字面量，保留兼容。

     ★ 1080p 只给短边（达标＝输出短边≥1080，长边不参与门控）⇒ 长边回 `None`
     2K 才带长边 2048。
    """
    if not isinstance(resolution, str):
        return None
    key = resolution.lower()
    if key == SUPER_RESOLUTION_DEFAULT_TARGET:
        return (SUPER_RESOLUTION_TARGET_SHORT_EDGE, None)
    if key == SUPER_RESOLUTION_TARGET_2K.lower():
        return (
            SUPER_RESOLUTION_TARGET_SHORT_EDGE,
            SUPER_RESOLUTION_2K_LONG_EDGE,
        )
    return None


def _positive_dimension(value: Any) -> int | None:
    """源尺寸 → 正整数；`bool`／非有限值／≤0 一律 `None`（算不出）。

    `probe_media` 的宽高走 `parseNumeric`，可能是 `768.0` 这种整数值 float
    （ffprobe 也会给 `N/A`／0），所以这里放宽到 float 但要求有限、为正。
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value):
        return None
    rounded = int(value)
    return rounded if rounded > 0 else None


def _super_resolution_target_params(
    *, resolution: Any, source_width: Any, source_height: Any
) -> dict[str, int]:
    r"""把 `resolution` 翻成本地轨工作流的 `width/height/scale`。

    ## 规则（按用户的 UX 标准：全幅、最接近源比例的 64 倍数对）

    1. 基准＝**源片宽高**，`scale=2`；`width/height` 是工作流的 LQ 输入尺寸，
       工作流会**先中心裁切再放大**——两维必须尽量与源片同比例，才能全幅不裁；
    2. 硬上限＝成功枪的输出像素数 `1152×2048`（参数面积 ≤ 589,824，防 OOM）；
    3. 预算内枚举 `width`（64 的倍数）；每个 `width` 按源比例算理想高度，
       向下／向上各取最近 64 倍数，再各 ±64 作候选高度；
    4. 比例误差＝`|width×源高 - height×源宽|`（整数交叉相乘，0＝完全同比例）；
       跨档比较按候选面积归一化（整数交叉相乘比较 `误差/面积`，等价于
       `|源高/height - 源宽/width|`），否则会偏向同比例的小档；
    5. **先筛达标＋预算内**：1080p 达标＝输出短边≥1080（长边 `None`）；
       2K 达标＝短边≥1080 且长边≥2048。达标候选里取归一化误差最小；
       同误差取面积最大（同比例时输出更大，1024×1024⇒768×768 也靠这条成立）；
    6. 2K 预算内没有达标候选 ⇒ 回 1080p 最佳（不降到低于 1080p 的误差档）；
       达标候选为空 ⇒ 全预算里取误差最小（同误差取面积最大）。

    算不出源尺寸／不认识 `resolution`／预算内无候选 ⇒ 返回 `{}`——调用方**不递**
    尺寸参数，由工作流自己的安全默认档（`comfyui-workflows/flashvsr_upscale.json`：
    576×1024/scale=2）兜底。
    """
    edges = _super_resolution_target_edges(resolution)
    if edges is None:
        return {}
    width = _positive_dimension(source_width)
    height = _positive_dimension(source_height)
    if width is None or height is None:
        return {}

    scale = SUPER_RESOLUTION_SUCCESS_SCALE
    short_edge, long_edge = edges
    step = SUPER_RESOLUTION_DIMENSION_STEP
    # 输出像素 = 参数像素 × scale²（成功枪：576×1024×2² = 1152×2048）。
    max_params_pixels = SUPER_RESOLUTION_MAX_OUTPUT_PIXELS // (scale * scale)

    # 候选＝(width, height, 误差分子, 面积)
    def _is_better(
        current: tuple[int, int, int, int] | None,
        candidate: tuple[int, int, int, int],
    ) -> bool:
        """归一化误差更小者胜；同误差取面积最大（同比例时输出更大）。"""
        if current is None:
            return True
        _, _, error_numerator, area = candidate
        _, _, best_error, best_area = current
        # `误差/面积` 交叉相乘（纯整数）；不归一化会偏向同比例的小档。
        left = error_numerator * best_area
        right = best_error * area
        return left < right if left != right else area > best_area

    best_ratio: tuple[int, int, int, int] | None = None
    best_1080: tuple[int, int, int, int] | None = None
    best_2k: tuple[int, int, int, int] | None = None

    # `width` 最多到"高度取最小一格"为止；再大就必然超预算。
    for param_width in range(step, max_params_pixels // step + 1, step):
        ideal_numerator = param_width * height
        floor_height = max(step, (ideal_numerator // width // step) * step)
        ceil_raw = -(-ideal_numerator // width)
        ceil_height = max(step, ((ceil_raw + step - 1) // step) * step)
        candidates = {
            floor_height - step,
            floor_height,
            floor_height + step,
            ceil_height - step,
            ceil_height,
            ceil_height + step,
        }
        for param_height in sorted(candidates):
            if param_height < step:
                continue
            area = param_width * param_height
            if area > max_params_pixels:
                continue
            # 比例误差分子：0 = 与源片完全同比例（工作流不会裁掉任何边）。
            error_numerator = abs(param_width * height - param_height * width)
            candidate: tuple[int, int, int, int] = (
                param_width,
                param_height,
                error_numerator,
                area,
            )
            output_short = min(param_width, param_height) * scale
            output_long = max(param_width, param_height) * scale

            if _is_better(best_ratio, candidate):
                best_ratio = candidate
            if output_short >= short_edge:
                if _is_better(best_1080, candidate):
                    best_1080 = candidate
                # `long_edge is None`＝1080p（只看短边）⇒ 不参与 2K 门控。
                if long_edge is not None and output_long >= long_edge:
                    if _is_better(best_2k, candidate):
                        best_2k = candidate

    # 2K 无达标候选时回 1080p 最佳（`best_1080`），而不是低于 1080p 的误差档。
    # 1080p 的长边是 `None` ⇒ `best_2k` 永远为空，自然走 `best_1080`。
    selected = best_2k if best_2k is not None else best_1080
    if selected is None:
        selected = best_ratio
    if selected is None:
        # 源片比例极端到预算内没有任何候选（如 1×10000）⇒ 回默认档。
        return {}
    param_width, param_height, _, _ = selected
    return {"width": param_width, "height": param_height, "scale": scale}


def _extract_super_resolution_request(
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    """
    `SuperResolutionDto` 五条约束。

     ★ 与的差（记录）：那一格**同时**收 `video_path` 与 `image_path`

     本口**只收视频**——图片轨的「超分」走另一条（`enhance-image`，见前端
     `cardEdit.ts` 的 `sr`），而本地轨唯一那条工作流（`flashvsr_upscale`）吃的是视频。
     发了 `image_path` 会被"多带的键"闸当 400 挡掉（**响亮**，不是静默丢）。
    """
    body: dict[str, Any] = {}
    for property_name in ("video_path", "resolution", "filename"):
        value = payload.get(property_name)
        message = _check_not_empty(property_name, value)
        if message is not None:
            return None, message
        message = _check_string(property_name, value)
        if message is not None:
            return None, message
        body[property_name] = value
    value, message = _check_optional(payload, "source_node_id")
    if message is not None:
        return None, message
    body["source_node_id"] = value
    return body, None


def _extract_video_upscale_request(
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    """
    `VideoUpscaleDto` 五格。

    - `video_path` / `provider_task_id` / `filename`：必填的非空字符串；
    - `resolution`：可选，取值域**只有 `"2K"`**；
    - `source_node_id`：可选字符串。

     ★ `provider_task_id` 是**本口独有**的一格（指回那次云端生成）；`resolution`
     是本族里少见的"可选 ＋ 取值域恰一枚"。
    """
    body: dict[str, Any] = {}
    for property_name in ("video_path", "provider_task_id", "filename"):
        value = payload.get(property_name)
        message = _check_not_empty(property_name, value)
        if message is not None:
            return None, message
        message = _check_string(property_name, value)
        if message is not None:
            return None, message
        body[property_name] = value
    value = payload.get("resolution")
    if not _optional_skip(value):
        message = _check_string("resolution", value)
        if message is not None:
            return None, message
        if not _js_is_in(value, VIDEO_UPSCALE_RESOLUTIONS):
            return None, MUST_BE_IN_TEMPLATE.format(
                property="resolution", values=VIDEO_UPSCALE_RESOLUTIONS
            )
    body["resolution"] = value
    node_id, message = _check_optional(payload, "source_node_id")
    if message is not None:
        return None, message
    body["source_node_id"] = node_id
    return body, None


async def super_resolution(
    service: Any,
    *,
    video_path: str,
    filename: Any,
    source_node_id: Any,
    resolution: Any = None,
) -> dict[str, Any]:
    """
    卡 9：超分服务方法——**全 in-band**。

     那条走云（上传 → 提交 → 轮询 → 下载 → 入册），本仓这一口接的是**本地轨**
     （`flashvsr_upscale`，用户定案里的"自己的卡"）——"挑哪条轨"是本仓自定的缝
     （`canvas/media_editor.py` 模块头）。

     ## `resolution` 现在**真的进作业参数**（不再是记录里的空格）

     - `resolution=1080p`（默认目标）：按源片宽高映射出 `width/height`（`scale=2`）
     输出不低于 1080p、且不超过成功枪的 1152×2048 像素预算
     - `resolution=2K`：显式选项（前端今天发的那个字面量），只把目标长边抬到 2048
     - 算不出源尺寸（ffprobe 失败／坏文件／零值）或不认识的值 ⇒ **不递**尺寸参数
     工作流自己的安全默认档（576×1024/scale=2）兜底；每次都留一条日志。

     ★ 那一格是递给云厂家的串。
     本地轨没有对应概念——档位由工作流的 `width`／`height`／`scale` 定，这一层映射
     **是本仓自定**（公式与出处见 `_super_resolution_target_params`）。**响应里也不回
     一个假的 resolution**。
    """
    resolved = resolve_input_path(os.fspath(service.workspace_dir), video_path)
    # Why 挪线程：分配落点要 `mkdir` + 排他建文件（同步盘调用）；
    # 本函数是 async 服务方法，直跑会卡住事件循环。
    output_path = await asyncio.to_thread(
        _allocate_media_edit_output,
        service,
        media_type=MEDIA_TYPE_VIDEO,
        filename=filename,
    )
    params: dict[str, Any] = {}
    if _super_resolution_target_edges(resolution) is not None:
        probe = await probe_media(resolved)
        params = _super_resolution_target_params(
            resolution=resolution,
            source_width=probe.get("width"),
            source_height=probe.get("height"),
        )
        if not params:
            # 兜底不是静默：说清回的是哪一档（576×1024/scale=2 是工作流默认）。
            logger.warning(
                "视频超分：resolution=%r 的源尺寸算不出（ffprobe 回 %s×%s），"
                "回工作流安全默认档 %d×%d/scale=%d",
                resolution,
                probe.get("width"),
                probe.get("height"),
                SUPER_RESOLUTION_SUCCESS_WIDTH,
                SUPER_RESOLUTION_SUCCESS_HEIGHT,
                SUPER_RESOLUTION_SUCCESS_SCALE,
            )
    elif resolution is not None:
        logger.warning(
            "视频超分：resolution=%r 不在映射表里（可选 %r／%r），回工作流安全默认档",
            resolution,
            SUPER_RESOLUTION_DEFAULT_TARGET,
            SUPER_RESOLUTION_TARGET_2K,
        )
    result = await _run_media_edit(
        MediaEditJob(
            operation=OPERATION_SUPER_RESOLUTION,
            inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path=resolved),),
            params=params,
            output_path=str(output_path),
        )
    )
    workspace_dir = os.fspath(service.workspace_dir)
    relative_path = to_workspace_relative(workspace_dir, result.outputs[0])
    # 入册 ＋ 依赖边：那一跳是 `tryRecordAsset(relativePath, mediaType
    # source_node_id, inputRef, void 0, dependencies)`。
    await _recorder(service).record(
        relative_path=relative_path,
        source_node_id=source_node_id,
        dependencies=(
            {"parent_path": video_path, "role": ASSET_ROLE_SOURCE, "input_index": 0},
        ),
    )
    # 卡 9 的成功体**恰两键**：没有 width／height／duration。
    return {OK_KEY: True, PATH_KEY: relative_path}


async def video_upscale(
    service: Any,
    *,
    video_path: str,
    provider_task_id: str,
    resolution: Any,
    filename: Any,
    source_node_id: Any,
) -> dict[str, Any]:
    """
    卡 11：`VideoUpscaleService.enhance`——**全 in-band**。

     ## 这一发**只走云轨**（与 env `MEDIA_EDIT_PROVIDER` 无关）

     前端那两条路由是**按选轨口分岔**的（判据在 `web/src/edit/mediaEditOps.ts`）
     够格走云轨的卡打这一条，其余打本地轨那条。⇒ 本条**显式**取云轨
     （`resolve_media_editor(TRACK_CLOUD)`），不读 env——否则把选轨口拨到 `local`
     就会让"云轨那枚钮"悄悄落到 FlashVSR 上（静默换后端）。

     ## 今天必然响亮失败（两种情况、两句不同的话；都不是静默）

     `CloudMediaEditor.run` 进门三跳，缺哪样说哪样（`canvas/media_editor_cloud.py`）

     1. `require_runnable_operation` —— `deferred` 那一格已随本包挪走（过了）
     2. **凭据闸**（`base_url`／`api_key`，在**出网之前**）⇒ 缺则
     `MediaEditNotConfiguredError`，句子写清改哪两个变量
     3. 端点已记录（`_CLOUD_ENDPOINTS` 有本条：minimax_v3 提交
     `/api/v1/video/minimax-v3/enhancement/generate` ＋ 查询
     `/api/v1/video/minimax-v3/tasks`）但**真调用未接** ⇒ `MediaEditUnsupportedError`。

     ⇒ 两种情况都折进卡 11 那个 in-band 四键体，**不假装跑过**。

     ★ 记录：`resolution` 与 `provider_task_id` 递进 `job.params`——接上真调用那一天
     要的就是这两格（ `submitEnhancement` 的体 `{source_task_id, resolution}`
     ）。
    """
    require_runnable_operation(OPERATION_VIDEO_UPSCALE)
    resolved = resolve_input_path(os.fspath(service.workspace_dir), video_path)
    # Why 挪线程：分配落点要 `mkdir` + 排他建文件（同步盘调用）；
    # 本函数是 async 服务方法，直跑会卡住事件循环。
    output_path = await asyncio.to_thread(
        _allocate_media_edit_output,
        service,
        media_type=MEDIA_TYPE_VIDEO,
        filename=filename,
    )
    result = await resolve_media_editor(TRACK_CLOUD).run(
        MediaEditJob(
            operation=OPERATION_VIDEO_UPSCALE,
            inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path=resolved),),
            params={"resolution": resolution, "provider_task_id": provider_task_id},
            output_path=str(output_path),
        )
    )
    workspace_dir = os.fspath(service.workspace_dir)
    relative_path = to_workspace_relative(workspace_dir, result.outputs[0])
    await _recorder(service).record(
        relative_path=relative_path,
        source_node_id=source_node_id,
        dependencies=(
            {"parent_path": video_path, "role": ASSET_ROLE_SOURCE, "input_index": 0},
        ),
    )
    content: dict[str, Any] = {OK_KEY: True, PATH_KEY: relative_path}
    return content


def _super_resolution_failure_response(
    error: BaseException, *, label: str, with_user_message: bool
) -> JSONResponse:
    """
    卡 9／卡 11 的失败体：**in-band 201**，`error` 外壳逐卡不同（见上面那张表）。

     `error` ＝ ``f"{label} failed: {message}"`` —— 与那句模板同形
     （卡 9 的 ``Super resolution failed: ${msg}``／卡 11 的
     ``Video upscale failed: ${agentMsg}``）。

     ★ `user_message` ＋ `error_code` 那两格**只有卡 11 有**（四键；卡 9 是两键）——
     那一句 `const userMsg = agentMsg;`就是**同一个串**，不是加工过的。
    """
    message = str(error)
    logger.error("视频超分失败（%s）：%s", label, message, exc_info=True)
    content: dict[str, Any] = {OK_KEY: False, ERROR_KEY: f"{label} failed: {message}"}
    if with_user_message:
        content["error_code"] = BACKEND_ERROR_CODE
        content["user_message"] = message
    return JSONResponse(status_code=status.HTTP_201_CREATED, content=content)


@router.post(SUPER_RESOLUTION_ROUTE, status_code=status.HTTP_201_CREATED)
async def super_resolution_route(request: Request) -> Response:
    """
    `POST /api/edit/super-resolution`。

     ★ 失败面**照那个 catch-all**：**除越界那一格外全都
     折进 in-band 两键体**——写的是
     `catch (err) { if (err instanceof HttpException) throw err; … return {ok:false, error} }`
     即"框架异常往上抛、**其余一律收进体里**"。⇒ 这里**故意不窄收**
     （真机逮到过：本地轨的 `httpx.ConnectError` 没被适配器翻成本族错误
     窄收 `MediaEditError` 会让它漏成 500 `{code:"INTERNAL_ERROR"}`——与卡 9 的
     契约面不是一件事）。越界那一格照往上抛（落本仓既有的 `_map_error` ⇒ 400）。
    """
    body, failure = await _read_and_validate(
        request, SUPER_RESOLUTION_FIELDS, _extract_super_resolution_request
    )
    if failure is not None:
        return failure
    assert body is not None
    try:
        content = await super_resolution(
            request.app.state.canvas_service,
            video_path=body["video_path"],
            filename=body["filename"],
            source_node_id=body["source_node_id"],
            resolution=body["resolution"],
        )
    except AssetCenterHttpError as error:
        # 那一格：路由内的 `HttpException` 原样抛出、其余走映射。
        return _map_error(error)
    except Exception as error:  # noqa: BLE001 —— 这一格就是 catch-all
        # 本地轨前置没满足 ⇒ 结构化 503（新状态，不塞进 in-band 两键体）。
        precondition = _precondition_error_response(error)
        if precondition is not None:
            return precondition
        return _super_resolution_failure_response(
            error, label=SUPER_RESOLUTION_ERROR_LABEL, with_user_message=False
        )
    return JSONResponse(status_code=status.HTTP_201_CREATED, content=content)


@router.post(VIDEO_UPSCALE_ROUTE, status_code=status.HTTP_201_CREATED)
async def video_upscale_route(request: Request) -> Response:
    """
    `POST /api/edit/video-upscale`。

     ★ 失败面**照那个 catch-all**：卡 11 那个 catch 里
     **没有** `instanceof HttpException` 那一句 ⇒ **一切**（含越界）都折进 in-band
     四键体。这里按它的形状写，**不另加**一道没有的分流。
    """
    body, failure = await _read_and_validate(
        request,
        VIDEO_UPSCALE_FIELDS,
        _extract_video_upscale_request,
    )
    if failure is not None:
        return failure
    assert body is not None
    try:
        content = await video_upscale(
            request.app.state.canvas_service,
            video_path=body["video_path"],
            provider_task_id=body["provider_task_id"],
            resolution=body["resolution"],
            filename=body["filename"],
            source_node_id=body["source_node_id"],
        )
    except Exception as error:  # noqa: BLE001 —— 这一格就是 catch-all（无 HttpException 分流）
        return _super_resolution_failure_response(
            error, label=VIDEO_UPSCALE_ERROR_LABEL, with_user_message=True
        )
    return JSONResponse(status_code=status.HTTP_201_CREATED, content=content)


# ── 超分只读预览（**本仓新增**）──────────────────────
#
# 那一层只有一支只读 Select，**不显示实际输出尺寸**。
# 本口让弹层打开时问一次「这一档实际会输出多大」，上屏「实际输出 W×H」。
#
# ★ 同源契约：本口与 `POST /api/edit/super-resolution` 共用
#   `probe_media` ＋ `_super_resolution_target_params`（同一个函数、同一条映射），
# 所以同一 `video_path+resolution` 下预览的 `params` 与提交递给引擎的参数相等。
#   ⇒ 两边**不许**各算一套；要改映射只改 `_super_resolution_target_params`。
#
# ★ 撤法（本仓新增的退出通道）：删本路由＋删前端弹层里那一行显示
#   （超分浮层组件的预览态与 `SUPER_RESOLUTION_PREVIEW_*`）。
#   POST 的成功体「恰两键 ok/path」**一分不动**（本口不碰它）。
#
# ★ 失败面两张，别混：
#   - 外部输入不合法（路径/查询参数）⇒ 400 ＋ `{code,message,retryable}`（三键）；
#   - 探测失败／算不出源尺寸／不认识的档 ⇒ **200 ＋ `{ok:false,error}`**（in-band，
#     与提交"算不出就不递尺寸参数"同一支兜底）。前端据此回落，不编造尺寸。
# **不许回显**绝对路径或异常（`str(error)` 里有工作区路径，只进日志）。

SUPER_RESOLUTION_PREVIEW_ROUTE: Final = "/api/edit/super-resolution/preview"

SUPER_RESOLUTION_PREVIEW_INVALID_PATH_MESSAGE: Final = (
    "video_path 必须是工作区内的相对路径（不允许绝对路径／UNC／..／数据流／设备名）。"
)
SUPER_RESOLUTION_PREVIEW_INVALID_QUERY_MESSAGE: Final = (
    "查询参数不合法（只收 video_path 与 resolution，且各只一次）。"
)
SUPER_RESOLUTION_PREVIEW_UNAVAILABLE_MESSAGE: Final = (
    "输出尺寸算不出（探测失败或源尺寸无效），以实际产物为准。"
)
SUPER_RESOLUTION_PREVIEW_FAILED_MESSAGE: Final = "输出尺寸探测失败，请重试。"

#: 本口只收这两格；多带的查询参数一律 400（与 POST 那条"多带键"闸同一口径）。
SUPER_RESOLUTION_PREVIEW_QUERY_FIELDS: Final[frozenset[str]] = frozenset(
    {"video_path", "resolution"}
)

#: Windows 设备名（`CON`／`NUL` 一族）：它们指向设备而不是文件，`media/CON.mp4`
#: 在 Win32 上会落到控制台设备——交给 ffprobe 就是把"读文件"变成"碰设备"。
#: 判据照微软的保留名表（含扩展名形式：`CON.txt` 同样保留）。
_WINDOWS_RESERVED_DEVICE_NAMES: Final[frozenset[str]] = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CLOCK$"}
    | {f"COM{index}" for index in range(1, 10)}
    | {f"LPT{index}" for index in range(1, 10)}
)


def _preview_error_response(
    message: str, *, code: str = INVALID_REQUEST_CODE, retryable: bool = False
) -> JSONResponse:
    """
    预览的**边界错误体**（恰三键 `{code,message,retryable}`）。

     Why 单独一个助手：本口三处拒绝要同形；抄三遍就是"今天改一处、明天漂一处"。
    """
    return JSONResponse(
        status_code=status.HTTP_400_BAD_REQUEST,
        content={"code": code, "message": message, "retryable": retryable},
    )


def _validate_super_resolution_preview_path(value: Any) -> str | None:
    r"""外部输入 → 工作区相对路径；不合法回 `None`（调用方回三键错误体）。

    ## Why 每一条都挡（这一口会把路径交给 ffprobe）

    - **绝对路径／UNC**（`/x`、`\\server\share`、`C:\…`）：会把"读工作区"变成
      "读整台机器"；
    - **冒号**（ADS `x.mp4:stream`、URL scheme、盘符）：Windows 数据流不是文件本身；
      URL 会让这一口变成 SSRF 的取数入口（本口只读本地文件，不取网）；
    - **`..`**：穿越；
    - **设备名**（`CON`／`NUL`／`COM1`…）：指向设备而不是文件；
    - **空段／`.` 段**：`a//b` 与 `a/./b` 会让"同一条路径"有多个写法，口径不唯一；
    - **控制字符**：会让 ffprobe 的参数边界变得不直观。

    ★ 这里只做**词法**校验；落在盘上的真实越界（符号链接）由调用方的
    `realpath` 包含检查兜（两道一起才完整）。
    """
    if not isinstance(value, str):
        return None
    # Why 用 strip 判空但不静默 strip 后放行：带首尾空白的路径在 Windows 上会被
    # 系统悄悄裁掉——同一个串在不同层看到两个路径，是排障黑洞。一律拒。
    if value == "" or value != value.strip():
        return None
    if any(ord(character) < 32 for character in value):
        return None
    if value.startswith(("/", "\\")):
        return None
    if ":" in value:
        return None
    for segment in re.split(r"[\\/]", value):
        if segment in ("", ".", ".."):
            return None
        # 设备名判据：扩展名不豁免（`CON.txt` 仍是设备名）。
        stem = segment.split(".", 1)[0].rstrip(" .").upper()
        if stem in _WINDOWS_RESERVED_DEVICE_NAMES:
            return None
    return value


def _is_within_workspace(workspace_dir: str, resolved_path: str) -> bool:
    """
    真实路径包含检查（挡符号链接把"工作区内"指到工作区外）。

     Why 用 `os.path.realpath` 而不是 `resolve_input_path`：后者是**词法**层
     ，只看 `..` 分量；一个工作区内的软链接可以
     在词法上合法、实际指向盘外。本口是新增的只读面，多这一道不改变既有口径。
    """
    try:
        workspace_root = os.path.realpath(workspace_dir)
        target = os.path.realpath(resolved_path)
        return os.path.commonpath([workspace_root, target]) == workspace_root
    except (OSError, ValueError):
        # 跨盘（commonpath 的 ValueError）或 realpath 失败 ⇒ 一律按越界处理。
        return False


@router.get(SUPER_RESOLUTION_PREVIEW_ROUTE)
async def super_resolution_preview_route(request: Request) -> Response:
    """`GET /api/edit/super-resolution/preview`（**本仓新增**）。

    查询两格：`video_path`（必填）＋ `resolution`（缺省 1080p）。
    成功：`{ok, output_width, output_height, params:{width,height,scale}}`；
    探测失败：200 ＋ `{ok:false,error}`；输入不合法：400 ＋ `{code,message,retryable}`。

    ★ 只读：不建占位卡、不落产物、不写库（`probe_media` 只读文件元数据）。
    """
    query = request.query_params
    # ① 多带／重复的查询参数先挡（与 POST 的"多带键"闸同一口径）。
    seen: set[str] = set()
    for key, _value in query.multi_items():
        if key not in SUPER_RESOLUTION_PREVIEW_QUERY_FIELDS or key in seen:
            return _preview_error_response(SUPER_RESOLUTION_PREVIEW_INVALID_QUERY_MESSAGE)
        seen.add(key)

    # ② 路径是外部输入：先校验，再解析（越界那一步也折成同一张三键体）。
    video_path = _validate_super_resolution_preview_path(query.get("video_path"))
    if video_path is None:
        return _preview_error_response(SUPER_RESOLUTION_PREVIEW_INVALID_PATH_MESSAGE)

    resolution = query.get("resolution")
    if resolution is None:
        resolution = SUPER_RESOLUTION_DEFAULT_TARGET
    elif resolution != resolution.strip() or resolution == "":
        # 空串／带空白：不猜用户想要哪档（提交那条 DTO 也会拒空串）。
        return _preview_error_response(SUPER_RESOLUTION_PREVIEW_INVALID_QUERY_MESSAGE)

    service = request.app.state.canvas_service
    try:
        resolved = resolve_input_path(os.fspath(service.workspace_dir), video_path)
    except AssetCenterHttpError:
        # 不回显 `str(error)`（它带着 rel 尾巴）——路径内容只进日志。
        logger.warning("视频超分预览：路径越界被拒")
        return _preview_error_response(SUPER_RESOLUTION_PREVIEW_INVALID_PATH_MESSAGE)

    # Why 走 to_thread：`os.path.realpath` 会摸盘（stat），本模块规矩是
    # "async 体内不许直调阻塞 I/O"（同族哨兵＋异步阻塞 I/O 检查脚本）。
    within_workspace = await asyncio.to_thread(
        _is_within_workspace, os.fspath(service.workspace_dir), resolved
    )
    if not within_workspace:
        logger.warning("视频超分预览：解析后的真实路径越出工作区")
        return _preview_error_response(SUPER_RESOLUTION_PREVIEW_INVALID_PATH_MESSAGE)

    try:
        # ③ 与提交**同源**：同一个探针入口、同一个映射函数。
        probe = await probe_media(resolved)
        params = _super_resolution_target_params(
            resolution=resolution,
            source_width=probe.get("width"),
            source_height=probe.get("height"),
        )
        if not params:
            # ④ 算不出就如实说算不出（不编造尺寸）；提交同参也走工作流安全默认档。
            logger.warning(
                "视频超分预览：resolution=%r 的源尺寸算不出（ffprobe 回 %s×%s）",
                resolution,
                probe.get("width"),
                probe.get("height"),
            )
            content: dict[str, Any] = {
                OK_KEY: False,
                ERROR_KEY: SUPER_RESOLUTION_PREVIEW_UNAVAILABLE_MESSAGE,
            }
            return JSONResponse(status_code=status.HTTP_200_OK, content=content)
        scale = params["scale"]
        # `output_*` 是参数像素 × scale（成功枪：576×1024 ×2 ⇒ 1152×2048）。
        content = {
            OK_KEY: True,
            "output_width": params["width"] * scale,
            "output_height": params["height"] * scale,
            "params": {
                "width": params["width"],
                "height": params["height"],
                "scale": scale,
            },
        }
        return JSONResponse(status_code=status.HTTP_200_OK, content=content)
    except Exception:  # noqa: BLE001 —— 探测链任何意外都折成可重试体，不裸抛
        # 只记日志（含栈），**体里不回显**异常与路径。
        logger.error("视频超分预览探测失败", exc_info=True)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "code": MEDIA_EDIT_FAILED_CODE,
                "message": SUPER_RESOLUTION_PREVIEW_FAILED_MESSAGE,
                "retryable": True,
            },
        )


__all__: list[str] = [
    "ASR_MEDIAKIT_ROUTE",
    "ASR_ROUTE",
    "ASR_UNAVAILABLE_CODE",
    "ASR_WHISPER_ROUTE",
    "BACKEND_ERROR_CODE",
    "IMAGE_EDIT_RESOLUTIONS",
    "CONCATENATE_ROUTE",
    "EMBED_AUDIO_ROUTE",
    "ENHANCE_IMAGE_ROUTE",
    "ENHANCE_IMAGE_TOOL_VERSIONS",
    "ERASE_ROUTE",
    "EXTRACT_AUDIO_ROUTE",
    "FFMPEG_UNAVAILABLE_CODE",
    "INTERNAL_SERVER_ERROR_MESSAGE",
    "INVALID_REQUEST_CODE",
    "LAYER_DECOMPOSE_ROUTE",
    "LIP_SYNC_ROUTE",
    "MEDIA_EDIT_FAILED_CODE",
    "MOVE_OBJECT_ROUTE",
    "OUTPAINT_ROUTE",
    "PATH_TRAVERSAL_CODE",
    "REDRAW_ROUTE",
    "REDRAW_MODELS",
    "REMOVE_BACKGROUND_ROUTE",
    "SUBTITLE_INTERMEDIATES_SUBDIR",
    "SUPER_RESOLUTION_PREVIEW_ROUTE",
    "TEXT_EDIT_ROUTE",
    "asr",
    "asr_media_kit",
    "asr_whisper",
    "concatenate_videos",
    "embed_audio",
    "enhance_image_media_kit",
    "erase_image",
    "extract_audio",
    "layer_decompose",
    "lip_sync",
    "move_object_image",
    "outpaint_image",
    "probe_media",
    "redraw_image",
    "remove_background",
    "router",
    "text_edit",
]


# ── 输入路径先校验再读帧────────────────────────────
#
# Why 追加在文件末尾：本文件中部/顶部每插一行，下面被别处引用的行号就整体下移
# （见 ASR 段前那段注记）；这里只追加定义，既有行号不动。
#
# 事故：带引号的绝对路径被词法解析当成本工作区下的字面文件名，
# ffmpeg 打不开 ⇒ 落进 500 通用句。这里在读帧/跑 ffmpeg 之前把"不是文件"挡成
# 400 PATH_INVALID；`../` 越界仍由 `resolve_input_path` 抛 400 PATH_TRAVERSAL。

# 契约名：测试按 `PATH_INVALID` 钉细码，产品里保留同名常量。
PATH_INVALID: Final = "PATH_INVALID"
PATH_INVALID_CODE: Final = PATH_INVALID

INPUT_PATH_INVALID_TEMPLATE: Final = (
    "输入文件不存在或不可读：{path}。请填写工作区内的相对路径（例如 media/a.mp4）。"
)


class InputPathInvalidError(AssetCenterHttpError):
    """输入路径词法通过、但不是可读文件。"""

    error_code = PATH_INVALID_CODE

    def __init__(self, path_value: str) -> None:
        super().__init__(INPUT_PATH_INVALID_TEMPLATE.format(path=path_value), 400)


async def _validated_input_path(workspace_dir: str, path_value: str) -> str:
    """解析一个输入路径，并在读帧前确认它真的是文件。"""
    resolved = resolve_input_path(workspace_dir, path_value)
    if not await asyncio.to_thread(os.path.isfile, resolved):
        raise InputPathInvalidError(path_value)
    return resolved


async def _validated_input_paths(
    workspace_dir: str, path_values: Sequence[str]
) -> list[str]:
    """一批输入：先全部词法解析，再并发 stat（不在循环里逐个阻塞事件循环）。"""
    resolved_paths = [resolve_input_path(workspace_dir, path) for path in path_values]
    is_file = await asyncio.gather(
        *(asyncio.to_thread(os.path.isfile, resolved) for resolved in resolved_paths)
    )
    for path_value, ok in zip(path_values, is_file):
        if not ok:
            raise InputPathInvalidError(path_value)
    return resolved_paths


# ── 本地轨前置错误的出网面────────
def _precondition_error_response(error: BaseException) -> JSONResponse | None:
    """
    本地轨**前置条件**没满足（运行时／缺模型／缺节点）⇒ 503 ＋ 同一套四键体。

     Why 单独一张体、且四键**不含** `error` / `user_message`：没有这一格（它全走云）
     这是本仓本地轨的新状态。前端只认结构字段（`code` 分流、`message`+`hint` 上屏）
     不解析自由文本；`message`/`hint` 由错误对象自带。
     不是这一族就回 `None`，调用方照旧走原契约（本函数不吞别的错）。
    """
    from canvas.media_editor import MediaEditPreconditionError

    if not isinstance(error, MediaEditPreconditionError):
        return None
    logger.error("编辑前置未满足（%s）：%s", error.code, error.message)
    return JSONResponse(
        status_code=error.status_code,
        content={
            OK_KEY: OK_FALSE,
            "code": error.code,
            "message": error.message,
            "hint": error.hint,
        },
    )

