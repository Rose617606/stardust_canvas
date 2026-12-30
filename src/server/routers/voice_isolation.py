r"""E-30 人声分离——`POST /api/speech/voice_isolation` 的路由与执行链。

| 路由 | 状态码 | DTO | 执行入口 |
|---|---|---|---|
| `POST /api/speech/voice_isolation` | **201** | `VoiceIsolationDto` | `isolate_voice` |

## 执行链

1. `resolve_input_path`（越界闸）＋ 存在性 ＋ 500MB 闸；
2. ffmpeg 频带近似分离 44.1kHz/192k mp3（参数见 `VOICE_ISOLATION_FFMPEG_ARGS`）；
3. ffprobe 探**分离产物**时长 → ≤300s；
4. 分离产物从临时目录搬到工作区落点（`canvas.file_move.move_into_place`）；
5. `canvas.media_asset_record.MediaAssetRecorder.record` 记录资产与依赖边
   （best-effort）。

`language` 字段当前收下不读（本地链没有消费点）。

## 状态码与错误面

- **201**：成功。
- **400**：体校验（缺键／类型错／多带键，`INVALID_REQUEST`）＋ 域内闸
  （不存在／超 500MB／探不出时长／超 300s／ffmpeg 失败），域内码
  `VOICE_ISOLATION_INVALID`；错误体统一两键 `{code, message}`。
- **500**：ffmpeg 没配／找不到 ⇒ `FFMPEG_UNAVAILABLE`；其余意外 ⇒ 500 通用句
  （真句只进日志）。

## 跨盘搬移修复（真机抓的跨盘缺陷 ＋ 同族三条）

| # | 是什么 | 修法 |
|---|---|---|
| 主 | **`os.replace` 跨盘必败**（tmp 在系统盘、工作区在另一只盘 ⇒ 真机 `[WinError 17]`，100% 复现） | `canvas.file_move.move_into_place`：同盘先试 `os.replace`（**原子性照旧**），`EXDEV` 才回退 `copy2` ＋ 删源 |
| b2 | `mkdtemp` 第一个**位置**形参是 `suffix` ⇒ 目录名成 `tmpXXXXXXXXvoice-iso-` | 显式 `prefix=VOICE_ISOLATION_TMP_PREFIX` |
| b3 | 搬移的 `OSError` 冒到 `app.py` 全局兜底，**异常消息（含本机绝对路径）原样回前端** | 路由收 `OSError` ⇒ 走 `_map_error`（真句只进日志、对外通用句） |
| b4 | 抢名时落的 **0 字节占位件**在失败路径（501／搬移失败）不清 | `_discard_reserved_output`：失败即清（音色克隆/创作只清"还是空的"，隔离可无条件清） |

## 复用与自建

- **复用** `canvas.media_asset_record` 公开面（`resolve_input_path` /
  `generate_output_path` / `to_workspace_relative` / `MediaAssetRecorder`）；
  资产记录把九个字段折成固化族共用 metadata。
- **复用**两件公开面（键序 `bucket_keys` 出自 `canvas.plugin_data` / 保留键名单 `PROTOTYPE_BLIND_KEYS` 出自 `server.dto_whitelist` /
  `report_unknown_dto_fields`）拼多键 400 闸（`media_edit.py` 同款）。
- **执行口走 unbounded**：两条 ffmpeg 命令不过 `FfmpegService` 的作业门 ⇒
  `ffmpeg_tools.run_ffmpeg_unbounded` / `run_ffprobe_unbounded`。

## 接线（本文件不碰 `server/app.py`）

```python
from server.routers.voice_isolation import router as voice_isolation_router
app.include_router(voice_isolation_router)
```
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import shutil
import stat
import tempfile
import uuid
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Final, Mapping

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse, Response

from canvas.asset_center.error_envelope import AssetCenterHttpError
from canvas.async_semaphore import AsyncSemaphoreError
from canvas.ffmpeg_tools import (
    FfmpegError,
    FfmpegFailedError,
    FfmpegNotConfiguredError,
    FfmpegNotFoundError,
    js_parse_float,
    run_ffmpeg_unbounded,
    run_ffprobe_unbounded,
)
from canvas.file_move import move_into_place
from canvas.number_parse import parse_number
from canvas.media_asset_record import (
    ASSET_ROLE_SOURCE,
    MediaAssetRecorder,
    generate_output_path,
    resolve_input_path,
    to_workspace_relative,
)
from canvas.value_semantics import trim_text
from canvas.thumbnail_service import number_to_text
# ★ 音色三条的**选轨**（用户定案）：
#   TTS 两条自带轨键（体里的 `backend`）；
#   音色三条 DTO **无轨键** ⇒ 选轨走 env `TTS_PROVIDER`，**本包自定**。
from canvas.tts_synthesizer import (
    TtsError,
    TtsNotConfiguredError,
    VoiceCloneRequest,
    VoiceDesignRequest,
    resolve_tts_synthesizer,
)
from canvas.voice_sample_registry import (
    merge_voice_samples,
    read_voice_samples,
    record_voice_sample,
)
from server import app as server_app
from canvas.plugin_data import bucket_keys
from server.dto_whitelist import (
    PROTOTYPE_BLIND_KEYS,
    report_unknown_dto_fields,
)
# 配音五条**共用**的错误面映射（判据只许有一处：同类的失败 ⇒ 同一个码）。
from server.routers.generation import RETRYABLE_POLICY_NEVER, RETRYABLE_POLICY_UPSTREAM, SPEECH_INVALID_CODE, speech_error_response
from server.routers.thumbnail import FFMPEG_UNAVAILABLE_CODE, PATH_TRAVERSAL_CODE

logger = logging.getLogger(__name__)

router = APIRouter()


# ── 路径（**自带 `api/`**）────────────────────────────────────────────

VOICE_ISOLATION_ROUTE: Final = "/api/speech/voice_isolation"

# ── 错误码 ─────────────────────────────────────────────────────────────

# 与 `server.app` 同值的常量（本模块自持一份，不改 `server.app`）。
INVALID_REQUEST_CODE: Final = "INVALID_REQUEST"
INVALID_JSON_CODE: Final = "INVALID_JSON"

# 域内 400 的码（本边界约定错误体必带 `code`，故自定此码）。
VOICE_ISOLATION_INVALID_CODE: Final = "VOICE_ISOLATION_INVALID"
# 500 通用句那格的码。
VOICE_ISOLATION_FAILED_CODE: Final = "VOICE_ISOLATION_FAILED"

# 500 通用句——对外只回它，真句只进日志。
INTERNAL_SERVER_ERROR_MESSAGE: Final = "服务器内部错误"

# 请求体上限：`/api/speech/*` 走全局默认 100KB。
# 本条收的是**路径**不是字节，100KB 足够。
JSON_BODY_LIMIT_BYTES: Final = 102_400

# ── 常量（数值不动）────────────────────────────────────────────────────

VOICE_ISOLATION_MAX_BYTES: Final = 500 * 1024 * 1024
VOICE_ISOLATION_MAX_DURATION_SEC: Final = 300
# 归一化参数：分离仍出 44.1kHz/192k mp3。
VOICE_ISOLATION_FFMPEG_ARGS: Final[tuple[str, ...]] = (
    "-acodec",
    "libmp3lame",
    "-ar",
    "44100",
    "-ab",
    "192k",
)
VOICE_ISOLATION_FFMPEG_TIMEOUT_MS: Final = 300_000  # 5 * 6e4 毫秒
VOICE_ISOLATION_FFPROBE_TIMEOUT_MS: Final = 30_000  # 3e4 毫秒
# 临时目录前缀（`mkdtemp(..., prefix="voice-iso-")`）。
VOICE_ISOLATION_TMP_PREFIX: Final = "voice-iso-"

# ── 分离链（用户定案：ffmpeg 实现，命令链自选）────────────
#
# 算法级源分离需要模型；纯 ffmpeg 做不到。本文件取**语音频带近似**：人声主能量
# 在 120-8000 Hz，带通强调后按既定归一化参数出 mp3。弃中置提取（`pan` 系）的
# 理由：对单声道输入直接失效，而本路由收的是任意上传音频。产物语义是
# 「频带近似的人声轨」，不是算法级分离。
VOICE_ISOLATION_AUDIO_FILTER: Final = "highpass=f=120,lowpass=f=8000"

# ── DTO 白名单（四字段；无 MaxLength、无 IsEnum）──────────────────────

VOICE_ISOLATION_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "audio_path",
        "filename",
        "language",
        "source_node_id",
    }
)

# DTO 校验器 消息模板（与 `media_edit.py` 的同名模板一致）。
MUST_BE_STRING_TEMPLATE: Final = "{property} must be a string"
SHOULD_NOT_BE_EMPTY_TEMPLATE: Final = "{property} should not be empty"


# ── 体校验（ValidationPipe 等价物，与 `media_edit.py` 同一族）──────────


def _js_is_string(value: Any) -> bool:
    return isinstance(value, str)


def _js_is_not_empty(value: Any) -> bool:
    """`isNotEmpty`：`value !== "" && value !== null && value !== undefined`。"""
    return value is not None and value != ""


def _optional_skip(value: Any) -> bool:
    """`@IsOptional()`：`value === null || undefined` ⇒ 其余校验全跳。"""
    return value is None


def _check_string(property_name: str, value: Any) -> str | None:
    if _js_is_string(value):
        return None
    return MUST_BE_STRING_TEMPLATE.format(property=property_name)


def _check_not_empty(property_name: str, value: Any) -> str | None:
    if _js_is_not_empty(value):
        return None
    return SHOULD_NOT_BE_EMPTY_TEMPLATE.format(property=property_name)


def _extract_voice_isolation_request(
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    r"""`VoiceIsolationDto` 四字段。

    **校验次序**：每个必填字段上非空校验先于字符串类型校验（缺键先中
    "should not be empty"）。属性序＝DTO 书写序：
    `audio_path` → `filename` → `language` → `source_node_id`。
    `language` 收下不读（本地链没有消费点）。
    """
    for property_name in ("audio_path", "filename"):
        value = payload.get(property_name)
        message = _check_not_empty(property_name, value)
        if message is not None:
            return None, message
        message = _check_string(property_name, value)
        if message is not None:
            return None, message

    language = payload.get("language")
    if not _optional_skip(language):
        message = _check_string("language", language)
        if message is not None:
            return None, message

    source_node_id = payload.get("source_node_id")
    if not _optional_skip(source_node_id):
        message = _check_string("source_node_id", source_node_id)
        if message is not None:
            return None, message

    return (
        {
            "audio_path": payload.get("audio_path"),
            "filename": payload.get("filename"),
            "language": language,
            "source_node_id": source_node_id,
        },
        None,
    )


# ── 域内失败（统一翻 400）──────────────────────────────────────────────


class VoiceIsolationBadRequest(Exception):
    """域内闸的载体：`message` 保持既定文案，路由层翻 400。"""


@dataclass(frozen=True)
class _FileFacts:
    """`os.stat` 结果里本文件要的两格。"""

    is_file: bool
    size: int


def _stat(path: str) -> _FileFacts:
    """`os.stat` 那一跳的模块级名字——测试的接缝（600MB 不必真落盘）。

    stat 失败按「不是文件」办，折进 not found。
    """
    try:
        raw = os.stat(path)
    except OSError:
        return _FileFacts(is_file=False, size=0)
    return _FileFacts(is_file=stat.S_ISREG(raw.st_mode), size=raw.st_size)


def _js_to_fixed(value: float, digits: int) -> str:
    r"""JS `Number.toFixed(digits)` 的**文本**形式。

    ECMA-262：平局取**较大的 n**（正数即四舍五入向上）；Python 的 `f"{x:.{d}f}"`
    是银行家舍入——`301.25.toFixed(1)` 是 `"301.3"`，Python 给 `"301.2"`。
    `Decimal(float)` 取的是那个 double 的精确值，与 JS 看的是同一个数；
    `ROUND_HALF_UP` 就是「平局远离零」，与本函数唯一的输入域（尺寸/时长，
    恒非负）取值域相同。实现见 `media_edit._js_to_fixed`（同一判据的另一个出口）。
    """
    quantized = Decimal(value).quantize(
        Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP
    )
    return f"{quantized:.{digits}f}"


def _parse_probe_duration(stdout: str) -> float:
    """探时长结果的解析半边：
    `JSON.parse(stdout)` → `Number.parseFloat(info.format?.duration ?? "0")`。

    ★ 解析对应实现是**两件拼**：`js_parse_float`（`ffmpeg_tools` 的同名公开件，
    前缀/空白语义全同，但它把 ±Infinity 折成 `None`——那是给缩略图时长那条路
    用的口径）＋ `parse_number`（`Number()` 对应实现，只为把 `"1e999"` 这一族的
    **±Infinity 捞回来**）。两件都拿不到 ⇒ `NaN`
    （`"abc"`／`""` 同样处理）。"前缀语义"与"Infinity 保留"各由一条用例钉住。
    ★ 有限性**不在这一层折**：`Infinity`／`NaN` 原样回给调用点，由那一句
    `!Number.isFinite(d) || d <= 0` 判 400。若在这里折成 NaN，`number_to_text`
    会抛 `ValueError`（生产 500）——这类失败已在后续修正中处理。

    ⚠️ `JSON.parse` 失败这一格折成 0（⇒ 400 `(got 0)`），是防御性选择：
    解析异常不外泄。
    """
    try:
        info = json.loads(stdout)
    except ValueError:
        return 0.0
    raw = info.get("format", {}).get("duration") if isinstance(info, dict) else None
    if raw is None:
        raw = "0"
    parsed = js_parse_float(raw)
    if parsed is not None:
        return parsed
    numeric = parse_number(raw)
    if isinstance(numeric, float) and math.isinf(numeric):
        return numeric
    return float("nan")


def _js_number_text(value: float) -> str:
    """JS 模板串里 `${number}` 的文本：`NaN`／`±Infinity` 显式打词。

    Why 要这一格（后续修正过这一族）：共用件 `number_to_text`
    （`canvas/thumbnail_service.py` 的 `number_to_text`）以 `str(int(value))`
    落整值——对 NaN 抛 `ValueError`、对 ±Infinity 抛 `OverflowError`。本函数补上：
    NaN → "NaN"、Infinity → "Infinity"、-Infinity → "-Infinity"。
    E-30 是它的新调用方，这一格的坑在本侧兜（不改共用件）。
    """
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "Infinity" if value > 0 else "-Infinity"
    return number_to_text(value)


# ── 服务方法（ffmpeg 分离）──────────────────────────────────────────────


async def _separate(input_abs: str, tmp_output: str) -> None:
    """一趟 ffmpeg：频带近似分离 ＋ 归一化参数（命令链见模块头）。"""
    args = [
        "-i",
        input_abs,
        "-af",
        VOICE_ISOLATION_AUDIO_FILTER,
        *VOICE_ISOLATION_FFMPEG_ARGS,
        "-y",
        tmp_output,
    ]
    try:
        # 不过作业门 ⇒ unbounded。
        await run_ffmpeg_unbounded(args, timeout_ms=VOICE_ISOLATION_FFMPEG_TIMEOUT_MS)
    except FfmpegFailedError as error:
        # 尾三行 = stderr 按 \n 切开的最后三行用 " | " 连接再 trim。
        # 空 stderr ⇒ 不带尾巴那半句。
        # trim 用 `trim_text`（JS `String.prototype.trim` 的对应件）：裸 `.strip()`
        # 会被机械闸（`test_src里不再有无参的strip调用`）拒，且去的字符集与 JS
        # 双向不同（U+FEFF / U+0085 两族）。
        tail = trim_text(" | ".join(error.stderr.split("\n")[-3:]))
        suffix = f" — {tail}" if tail else ""
        raise VoiceIsolationBadRequest(
            f"人声分离 ffmpeg 失败：{error}{suffix}"
        ) from error


async def _probe_duration(file_path: str) -> float:
    """ffprobe 探时长；**exec 层失败原样冒**（归 500 那族），
    只有「读不出数」才落 0 触发 400 闸（对应 `Number.isFinite` 那一刀）。
    """
    result = await run_ffprobe_unbounded(
        [
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            file_path,
        ],
        timeout_ms=VOICE_ISOLATION_FFPROBE_TIMEOUT_MS,
    )
    return _parse_probe_duration(result.stdout)


async def isolate_voice(
    service: Any,
    *,
    audio_path: str,
    filename: str,
    language: Any = None,
    source_node_id: Any = None,
) -> str:
    r"""人声分离的执行主体，六步形状见模块头。

    返回工作区相对 POSIX 路径。域内失败抛 `VoiceIsolationBadRequest`（⇒ 400）。
    """
    del language  # 收下不读：本地链没有消费点。
    workspace_dir = os.fspath(service.workspace_dir)
    input_abs = resolve_input_path(workspace_dir, audio_path)

    # 闸 1：存在性（错误消息带绝对路径）。
    input_stat = await asyncio.to_thread(_stat, input_abs)
    if not input_stat.is_file:
        raise VoiceIsolationBadRequest(
            f"人声分离输入不存在：{input_abs}"
        )
    # 闸 2：500MB（MB 数走与 toFixed(1) 等价的文本）。
    if input_stat.size > VOICE_ISOLATION_MAX_BYTES:
        megabytes = _js_to_fixed(input_stat.size / 1024 / 1024, 1)
        raise VoiceIsolationBadRequest(
            f"voice isolation input exceeds 500MB (got {megabytes}MB): {input_abs}"
        )

    # 六步 2/3：分离进临时目录 → 探时长 → ≤300s。
    # ★ `prefix=` 走关键字：`mkdtemp` 的第一个**位置**形参是 `suffix`——
    # 位置传参时真机目录名成了 `tmpXXXXXXXXvoice-iso-`，与常量名
    # `VOICE_ISOLATION_TMP_PREFIX` 的**前缀**语义对不上。
    tmp_dir = await asyncio.to_thread(
        tempfile.mkdtemp, prefix=VOICE_ISOLATION_TMP_PREFIX
    )
    try:
        tmp_output = os.path.join(tmp_dir, "separated.mp3")
        await _separate(input_abs, tmp_output)
        duration = await _probe_duration(tmp_output)
        if not math.isfinite(duration) or duration <= 0:
            raise VoiceIsolationBadRequest(
                "人声分离：探测时长失败："
                f"{input_abs}（得到 {_js_number_text(duration)}）"
            )
        if duration > VOICE_ISOLATION_MAX_DURATION_SEC:
            seconds = _js_to_fixed(duration, 1)
            raise VoiceIsolationBadRequest(
                f"voice isolation input exceeds {VOICE_ISOLATION_MAX_DURATION_SEC}s"
                f" (got {seconds}s): {input_abs}"
            )
        # 闸 3：分离产物尺寸（错误消息带固定提示）。
        separated_stat = await asyncio.to_thread(_stat, tmp_output)
        if separated_stat.size > VOICE_ISOLATION_MAX_BYTES:
            raise VoiceIsolationBadRequest(
                "人声分离归一化产物超过 500MB"
                "——输入文件可能已损坏"
            )

        # 六步 5：产物落点。
        # ★ 搬移走共用件 `canvas.file_move.move_into_place`（跨盘缺陷的修法，收敛到一处）
        # ——同盘 `os.replace` 保原子、跨盘 copy2＋删源；语义与 Why 见该件模块头。
        # 失败即清占位件（b4）——`generate_output_path` 抢名时落的 0 字节件不许留。
        output_path = generate_output_path(workspace_dir, "audio", filename)
        try:
            await asyncio.to_thread(move_into_place, tmp_output, os.fspath(output_path))
        except BaseException:
            # Why: unlink 是阻塞系统调用，挪线程清理占位件，不卡事件循环。
            await asyncio.to_thread(
                _discard_reserved_output, output_path, only_if_empty=False
            )
            raise
        relative_path = to_workspace_relative(workspace_dir, output_path)

        # 六步 6：记录 ＋ 依赖边（固化件形状）。整段 best-effort：
        # `record()` 内部失败只 warn 不抛。
        dependencies = [
            {
                "parent_path": audio_path,
                "role": ASSET_ROLE_SOURCE,
                "input_index": 0,
            }
        ]
        await MediaAssetRecorder(
            vault=service.vault,
            canvas_service=service,
            store=service.vault_store,
        ).record(
            relative_path=relative_path,
            source_node_id=source_node_id,
            dependencies=dependencies,
        )
        return relative_path
    finally:
        # finally rm -rf 临时目录（失败吞掉）。
        shutil.rmtree(tmp_dir, ignore_errors=True)


# ── 路由层：读体、翻信封、出网（与 `media_edit.py` 同一族）──────────────


def _bad_request(code: str, message: str) -> JSONResponse:
    """400 的体：`{code, message}` 两键（本边界约定）。"""
    return JSONResponse(status_code=400, content={"code": code, "message": message})


def _unknown_property(payload: Mapping[str, Any], allowed: frozenset[str]) -> str | None:
    """未知键那一半——判据全借公开件（键序 `bucket_keys` 出自 `canvas.plugin_data`，其余出自 `server.dto_whitelist`）。"""
    unknown = tuple(
        key
        for key in bucket_keys(payload)
        if key not in allowed and key not in PROTOTYPE_BLIND_KEYS
    )
    if not unknown:
        return None
    return report_unknown_dto_fields(unknown)


async def _read_payload(
    request: Request,
) -> tuple[Mapping[str, Any], JSONResponse | None]:
    """读体 → `json.loads`；上限 100KB（全局默认）；非对象按空对象办。"""
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > JSON_BODY_LIMIT_BYTES:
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
    """失败 → 出网体（两键；500 的真句只进日志）。"""
    if isinstance(error, (FfmpegNotConfiguredError, FfmpegNotFoundError)):
        logger.error("voice isolation cannot run: %s", error)
        return JSONResponse(
            status_code=500,
            content={"code": FFMPEG_UNAVAILABLE_CODE, "message": str(error)},
        )
    logger.error("voice isolation failed: %s", error, exc_info=True)
    return JSONResponse(
        status_code=500,
        content={
            "code": VOICE_ISOLATION_FAILED_CODE,
            "message": INTERNAL_SERVER_ERROR_MESSAGE,
        },
    )


def _discard_reserved_output(path: str | os.PathLike[str], *, only_if_empty: bool = True) -> None:
    """失败即清占位件：`generate_output_path` 的唯一化是 `O_CREAT｜O_EXCL` **抢名**，
    抢名时落的是一个 **0 字节占位件**；501（本地轨拒）／搬移失败时它会留在
    `output_files/media_edit/`（B12 真机实见：隔离两件＋clone/design 各一件，全 0 字节）。

    `only_if_empty` 的两格处境不同，不许一刀切：音色克隆/创作那两条链，适配器**可能已经把真产物
    写进这个路径**（云轨 demo）⇒ 判据是"**还是空的**"才清；隔离那条链只有本文件的搬移会写
    这个路径 ⇒ 可无条件清（半截产物也一起收掉，不留垃圾）。
    """
    try:
        if only_if_empty and os.path.getsize(path) != 0:
            return
        os.unlink(path)
    except FileNotFoundError:
        return
    except OSError:
        logger.warning("voice output placeholder cleanup failed: %s", path, exc_info=True)


@router.post(VOICE_ISOLATION_ROUTE, status_code=status.HTTP_201_CREATED)
async def voice_isolation_route(request: Request) -> Response:
    r"""`POST /api/speech/voice_isolation`。"""
    payload, failure = await _read_payload(request)
    if failure is not None:
        return failure
    unknown = _unknown_property(payload, VOICE_ISOLATION_FIELDS)
    if unknown is not None:
        return _bad_request(INVALID_REQUEST_CODE, unknown)
    body, message = _extract_voice_isolation_request(payload)
    if body is None or message is not None:
        return _bad_request(INVALID_REQUEST_CODE, message or "")
    try:
        path = await isolate_voice(
            request.app.state.canvas_service,
            audio_path=body["audio_path"],
            filename=body["filename"],
            language=body["language"],
            source_node_id=body["source_node_id"],
        )
    except AssetCenterHttpError as error:
        # 路径越界 ⇒ 400 ＋ 错误消息（同族处置）。
        logger.warning("path traversal rejected on voice isolation: %s", error)
        return _bad_request(PATH_TRAVERSAL_CODE, str(error))
    except VoiceIsolationBadRequest as error:
        # 域内闸（六个抛点）⇒ 400 ＋ 错误消息。
        logger.warning("voice isolation rejected: %s", error)
        return _bad_request(VOICE_ISOLATION_INVALID_CODE, str(error))
    except (FfmpegError, AsyncSemaphoreError) as error:
        return _map_error(error)
    except OSError as error:
        # ★ `OSError`（跨盘搬移那种）原来不在列表里 ⇒ 冒到 `app.py` 的全局兜底，
        # 把**异常消息（含本机绝对路径）**原样回给前端。收进来走 `_map_error`——
        # 真句只进日志、对外只有通用句（与 FFMPEG_* 两条同一条判据）。
        return _map_error(error)
    # 成功支回 plain dict：201 由装饰器唯一持有（同族 media_edit 的突变教训）。
    return {"ok": True, "path": path}


# ════════════════════════════════════════════════════════════════════
# 配音五条里的**音色三条**· E-⑧ 音色库／E-⑩ 音色克隆／E-⑪ 音色创作
# ════════════════════════════════════════════════════════════════════
#
# 三条路由：POST 两条 **201**、GET 一条 **200**；执行体全在云（云网关三端点）。
#
# ★ 与语音两条的**关键区别**（用户定案）：
#   `VoiceCloneDto` 与 `VoiceDesignDto` **没有任何轨键**（逐键：`audio_path`／
#   `prompt_audio_path`／`prompt_text`／`demo_text`／`demo_model`／三布尔；
#   `prompt`／`preview_text`／`source_node_id`）⇒
#   **这三条的选轨由本包自定**：走 env `TTS_PROVIDER`（与 `asr_transcriber` 的那个口同形）。
#
# 本包形态：
#   - 路由／DTO／回体／状态码／错误面 ＝ **对外契约保持不变**；
#   - 执行体 ＝ `canvas/tts_synthesizer.py` 那条缝（云轨＝云网关三端点；本地轨＝
#     本机音色库 **真列**，克隆／创作**响亮拒**）；
#   - ★ 创作那条的**占位卡**（`addPlaceholder`）**不取**——
#     同族 E-30 已记录的定案（本文件 `_separate` 那一族同样「占位卡不取」）；
#   - ★ 音色克隆那条的落盘记录在既定实现里**从不触发**（`localAbsPath` 从未赋值）
#     ⇒ 本包**不记录**（按实际行为，不按未实现的意图）；
#     创作那条的落盘记录是活支 ⇒ 本包走 `MediaAssetRecorder`。

VOICES_ROUTE: Final = "/api/speech/voices"
VOICE_CLONE_ROUTE: Final = "/api/speech/voice_clone"
VOICE_DESIGN_ROUTE: Final = "/api/speech/voice_design"

# `VoiceCloneDto` 八键（书写序）。
VOICE_CLONE_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "audio_path",
        "prompt_audio_path",
        "prompt_text",
        "demo_text",
        "demo_model",
        "need_noise_reduction",
        "need_volume_normalization",
        "aigc_watermark",
    }
)
# `VoiceDesignDto` 三键（书写序）。
VOICE_DESIGN_FIELDS: Final[frozenset[str]] = frozenset(
    {"prompt", "preview_text", "source_node_id"}
)

VOICE_CLONE_OPTIONAL_STRINGS: Final[tuple[str, ...]] = (
    "prompt_audio_path",
    "prompt_text",
    "demo_text",
    "demo_model",
)
VOICE_CLONE_OPTIONAL_BOOLEANS: Final[tuple[str, ...]] = (
    "need_noise_reduction",
    "need_volume_normalization",
    "aigc_watermark",
)

PREVIEW_TEXT_MAX_LENGTH: Final = 500  # `@MaxLength(500)`
MAX_LENGTH_MESSAGE_TEMPLATE: Final = (
    "{property} must be shorter than or equal to {count} characters"
)
BOOLEAN_MESSAGE_TEMPLATE: Final = "{property} must be a boolean value"

# `demo_text` 与 `demo_model` 的联动错误句（⇒ 400）。
DEMO_MODEL_REQUIRED_MESSAGE: Final = (
    "demo_model is required when demo_text is provided"
)

# `voice_id` **本地生成**（`hub_` ＋ UUID）——服务端拒重复 id、调用方不许自带。
VOICE_CLONE_ID_PREFIX: Final = "hub_"
# 落点文件名前缀（`voice-clone-demo`／`voice-design`）。⚠️ 创作那条需要在
# **调用之前**给出落点（适配器自己下载），而云端 voice_id 调用后才回 ⇒ 改用本地 hex。
VOICE_CLONE_DEMO_BASENAME: Final = "voice-clone-demo"
VOICE_DESIGN_BASENAME: Final = "voice-design"
LOCAL_BASENAME_ID_LENGTH: Final = 12


# ── MaxLength 的口径（validator.js `isLength`，与 `memory.py` 同一条）────
#
# `maxLength` 数的**不是**裸 `str.length`：validator.js 的 `isLength` 要减去
# 变体选择符与代理对（BMP 之外的字符）。非字符串 ⇒ **败**（不是跳过）——
# 这一条被 `lease_heartbeat` 的真跑钉死（`{}` 里 `macAddress` 报的是
# `must be shorter than or equal to 64 characters`，因为它的执行序是
# MaxLength → IsString；**执行序＝装饰器注册序的倒序**）。
# ⚠️ `memory.py` 的 `_is_length_units` 是同一件事的**第二份**（那一件是私有件，
# 本包不动它）。


def _max_length_units(value: str) -> int:
    """validator.js `isLength` 的计数：码元 − 变体选择符数 − 代理对数。"""
    units = 0
    index = 0
    while index < len(value):
        character = value[index]
        code = ord(character)
        if character in ("️", "︎"):  # 变体选择符：不计数
            index += 1
            continue
        if 0xD800 <= code <= 0xDBFF and index + 1 < len(value):
            low = ord(value[index + 1])
            if 0xDC00 <= low <= 0xDFFF:  # 代理对：算一个
                units += 1
                index += 2
                continue
        units += 1
        index += 1
    return units


def _extract_voice_clone_request(
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    r"""`VoiceCloneDto` 八键——**校验次序**：

    属性序＝DTO 书写序（`audio_path` → 四个字符串 → 三个布尔）；每个必填字段上
    非空校验先于字符串类型校验（装饰器数组倒序注册）。
    """
    value = payload.get("audio_path")
    if _check_not_empty("audio_path", value) is not None:
        return None, SHOULD_NOT_BE_EMPTY_TEMPLATE.format(property="audio_path")
    if _check_string("audio_path", value) is not None:
        return None, MUST_BE_STRING_TEMPLATE.format(property="audio_path")
    for property_name in VOICE_CLONE_OPTIONAL_STRINGS:
        optional = payload.get(property_name)
        if _optional_skip(optional):
            continue
        if _check_string(property_name, optional) is not None:
            return None, MUST_BE_STRING_TEMPLATE.format(property=property_name)
    for property_name in VOICE_CLONE_OPTIONAL_BOOLEANS:
        flag = payload.get(property_name)
        if _optional_skip(flag):
            continue
        if not isinstance(flag, bool):
            return None, BOOLEAN_MESSAGE_TEMPLATE.format(property=property_name)
    return (
        {
            "audio_path": payload.get("audio_path"),
            **{name: payload.get(name) for name in VOICE_CLONE_OPTIONAL_STRINGS},
            **{name: payload.get(name) for name in VOICE_CLONE_OPTIONAL_BOOLEANS},
        },
        None,
    )


def _extract_voice_design_request(
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    r"""`VoiceDesignDto` 三键。

    ⚠️ `preview_text` 的执行序是 **MaxLength → IsNotEmpty → IsString**（装饰器数组
    `[IsString, IsNotEmpty, MaxLength]` 倒序注册）⇒ 缺键／非字符串／超长**都先报**
    那句 500 字符（`lease_heartbeat` 的真跑同款：`macAddress` 缺键报的就是 MaxLength 那句）。
    """
    prompt = payload.get("prompt")
    if _check_not_empty("prompt", prompt) is not None:
        return None, SHOULD_NOT_BE_EMPTY_TEMPLATE.format(property="prompt")
    if _check_string("prompt", prompt) is not None:
        return None, MUST_BE_STRING_TEMPLATE.format(property="prompt")

    preview_text = payload.get("preview_text")
    if not isinstance(preview_text, str) or _max_length_units(preview_text) > PREVIEW_TEXT_MAX_LENGTH:
        return None, MAX_LENGTH_MESSAGE_TEMPLATE.format(
            property="preview_text", count=PREVIEW_TEXT_MAX_LENGTH
        )
    if not _js_is_not_empty(preview_text):
        return None, SHOULD_NOT_BE_EMPTY_TEMPLATE.format(property="preview_text")

    source_node_id = payload.get("source_node_id")
    if not _optional_skip(source_node_id):
        if _check_string("source_node_id", source_node_id) is not None:
            return None, MUST_BE_STRING_TEMPLATE.format(property="source_node_id")
    return (
        {
            "prompt": prompt,
            "preview_text": preview_text,
            "source_node_id": source_node_id,
        },
        None,
    )


def _resolve_tts_or_response(context: str) -> tuple[Any, JSONResponse | None]:
    """选轨（env `TTS_PROVIDER`）——不认识的轨名 ⇒ 500 ＋ 能照着做的那句话。"""
    try:
        return resolve_tts_synthesizer(), None
    except TtsNotConfiguredError as error:
        return None, speech_error_response(error, context=context)


def _relativize_if_local(workspace_dir: str, value: str) -> str:
    """云回的是 URL、落盘回的是**绝对路径**——只把后者折成工作区相对。

    判据是"这个串在不在本工作区里"（前缀），不探盘：URL 永远不以工作区路径开头。
    """
    if value.startswith(workspace_dir):
        return to_workspace_relative(workspace_dir, value)
    return value


@router.get(VOICES_ROUTE)
async def speech_voices_route(request: Request) -> Response:
    r"""`GET /api/speech/voices`（E-⑧）＝ **200**。

    分页拉云 `GET {base}{voices}?page&page_size`，回**云 `voices` 拼接数组**
    （裸数组、原样透传）。本包形态：选轨（env）→ 适配器列音色 → **裸数组**
    （本地轨给的是本机已装嗓音，云轨给的是云上的条目）。

    ★ 平台对 `voice_cloning` 组**不含** `sample_audio`（官方 schema
    `VoiceCloningInfo` 只有 voice_id／description／created_time）⇒ 音色克隆成功时
    已落盘的 demo 由 `voice_sample_registry` 按 voice_id 补进这一格；
    平台自己若给了样本，以它为准（`merge_voice_samples` 的判据）。
    """
    workspace_dir = os.fspath(request.app.state.canvas_service.workspace_dir)
    synthesizer, failure = _resolve_tts_or_response("speech/voices")
    if failure is not None:
        return failure
    try:
        voices = await synthesizer.list_voices()
    except TtsError as error:
        # 只读/幂等口：采信平台可重试性（429/连接失败 ⇒ true；200＋1002 ⇒ true，
        # 200＋2061 ⇒ false）——照此采信。
        return speech_error_response(
            error,
            context="speech/voices",
            retryable_policy=RETRYABLE_POLICY_UPSTREAM,
        )
    samples = await read_voice_samples(workspace_dir)
    return merge_voice_samples(voices, samples)


@router.post(VOICE_CLONE_ROUTE, status_code=status.HTTP_201_CREATED)
async def voice_clone_route(request: Request) -> Response:
    r"""`POST /api/speech/voice_clone`（E-⑩）＝ **201**。

    执行链：DTO → 计费预检 → `resolve_input_path(audio_path)` → 三闸
    （缺文件／20MB／扩展名白名单）→ `voice_id` 本地生成 `hub_<uuid>` →
    云 `/api/v1/audio/voice_clone` → `{voice_id, demo_audio, input_sensitive_type}`。

    本包形态：闸（DTO ＋ `demo_text`/`demo_model` 那句）→ 选轨 → `resolve_input_path`
    （越界 400）→ 适配器（云轨做三闸 ＋ 出网；本地轨**响亮拒**）。
    """
    payload, failure = await _read_payload(request)
    if failure is not None:
        return failure
    unknown = _unknown_property(payload, VOICE_CLONE_FIELDS)
    if unknown is not None:
        return _bad_request(INVALID_REQUEST_CODE, unknown)
    body, message = _extract_voice_clone_request(payload)
    if body is None or message is not None:
        return _bad_request(INVALID_REQUEST_CODE, message or "")
    if body["demo_text"] and not body["demo_model"]:
        # `demo_text`/`demo_model` 联动句——排在文件闸之前。
        return _bad_request(SPEECH_INVALID_CODE, DEMO_MODEL_REQUIRED_MESSAGE)
    synthesizer, failure = _resolve_tts_or_response("speech/voice_clone")
    if failure is not None:
        return failure
    workspace_dir = os.fspath(request.app.state.canvas_service.workspace_dir)
    try:
        audio_abs = resolve_input_path(workspace_dir, body["audio_path"])
        prompt_audio_abs = (
            resolve_input_path(workspace_dir, body["prompt_audio_path"])
            if body["prompt_audio_path"] and body["prompt_text"]
            else None
        )
    except AssetCenterHttpError as error:
        logger.warning("path traversal rejected on voice clone: %s", error)
        return _bad_request(PATH_TRAVERSAL_CODE, str(error))
    voice_id = f"{VOICE_CLONE_ID_PREFIX}{uuid.uuid4()}"
    demo_output_path = os.fspath(
        generate_output_path(
            workspace_dir, "audio", f"{VOICE_CLONE_DEMO_BASENAME}-{voice_id}"
        )
    )
    try:
        result = await synthesizer.clone_voice(
            VoiceCloneRequest(
                audio_path=audio_abs,
                voice_id=voice_id,
                demo_output_path=demo_output_path,
                prompt_audio_path=prompt_audio_abs,
                prompt_text=body["prompt_text"],
                demo_text=body["demo_text"],
                demo_model=body["demo_model"],
                need_noise_reduction=body["need_noise_reduction"],
                need_volume_normalization=body["need_volume_normalization"],
                aigc_watermark=body["aigc_watermark"],
            )
        )
    except TtsError as error:
        # ★ 501（本地轨拒）等失败 ⇒ 清掉抢名时落的 0 字节占位件
        # （真机实见 `voice-clone-demo-hub_….mp3` 0 字节）。
        # Why: unlink 是阻塞系统调用，挪线程清理占位件，不卡事件循环。
        await asyncio.to_thread(_discard_reserved_output, demo_output_path)
        # 写口（云端建档）：一律不可重试，防双发/双计费——写口语义。
        return speech_error_response(
            error,
            context="speech/voice_clone",
            retryable_policy=RETRYABLE_POLICY_NEVER,
        )
    except BaseException:
        # Why: unlink 是阻塞系统调用，挪线程清理占位件，不卡事件循环。
        await asyncio.to_thread(_discard_reserved_output, demo_output_path)
        raise
    demo_audio_out: str | None = None
    if result.demo_audio is None:
        # ★ 成功但没有 demo_audio ⇒ `generate_output_path` 抢名时落的 0 字节
        # 占位件没有任何人会写，留着就是垃圾（真机实见 `voice-clone-demo-hub_….mp3`）。
        # Why 用缺省 `only_if_empty=True`：适配器可能已把真产物写进同一路径（云轨 demo）；
        # 判据是"还是空的"才清，绝不误删刚下载的 demo。
        # Why: unlink 是阻塞系统调用，挪线程清理占位件，不卡事件循环。
        await asyncio.to_thread(_discard_reserved_output, demo_output_path)
        # ★ 用户定案：「直接上传的音频素材」就是该克隆音色的
        # 试听样本——记录成 `sample_audio`，**零额外 T2A**。优先级：**有 demo 优先
        # demo**（那才是真正的克隆声音，且已计费）；没有 demo 才回退到本次上传的输入
        # 素材（音色克隆输入本来就走 `POST /api/upload` 落工作区，直接复用这份已有素材，
        # 不新建上传入口）。Why 不补 `demo_text`：平台只在 clone 体带文本时才回
        # demo，而预览按 T2A 计费——偷偷多发一次计量不是本层能替用户决定的事。
        # Why 折相对：前端 `voiceAudioUrl` 只认 http(s) URL 或工作区相对 POSIX 路径。
        # best-effort：`record_voice_sample` 失败只 warn，不把已成功的音色克隆翻成失败。
        input_sample_rel = _relativize_if_local(workspace_dir, audio_abs)
        await record_voice_sample(workspace_dir, result.voice_id, input_sample_rel)
    else:
        # 适配器成功下载时回的是**工作区里的绝对路径**；前端 `voiceAudioUrl` 只认
        # http(s) URL 或工作区相对 POSIX 路径（`/files/{path}`）⇒ 这一跳必须折相对，
        # 否则回体那个绝对路径在浏览器里会拼成越界 URL（同创作那条的 `_relativize_if_local`）。
        demo_audio_out = _relativize_if_local(workspace_dir, result.demo_audio)
        # ★ 记录成按 voice_id 可查的边车，供 `GET /api/speech/voices` 把这
        # 一条克隆条目的 `sample_audio` 补上（平台 get_voice 的克隆组不含样本）。
        # 优先级：**有 demo 优先 demo**，没有 demo 才由上面那个分支回退到输入素材
        # ——两条互斥，同一次音色克隆只记录一条。
        # best-effort：记录失败只 warn，不把已成功的音色克隆翻成失败。
        await record_voice_sample(workspace_dir, result.voice_id, demo_audio_out)
    # 键序固定；`undefined` 的两格**整个键不出现**。
    response_body: dict[str, Any] = {"voice_id": result.voice_id}
    if demo_audio_out is not None:
        response_body["demo_audio"] = demo_audio_out
    if result.input_sensitive_type is not None:
        response_body["input_sensitive_type"] = result.input_sensitive_type
    return response_body


@router.post(VOICE_DESIGN_ROUTE, status_code=status.HTTP_201_CREATED)
async def voice_design_route(request: Request) -> Response:
    r"""`POST /api/speech/voice_design`（E-⑪）＝ **201**。

    执行链：DTO → 计费预检 → 云 `/api/v1/audio/voice_design` → 下载 trial 音频
    ＋ 资产记录 → `{voice_id, trial_audio_url}`。

    本包形态：闸 → 选轨 → 适配器（云轨出网＋落盘；本地轨**响亮拒**）→ 入册 → 那两键。
    ★ 占位卡不取（E-30 已记录）；`source_node_id` 收下但**这条链不消费** ⇒ 记 warning。
    """
    payload, failure = await _read_payload(request)
    if failure is not None:
        return failure
    unknown = _unknown_property(payload, VOICE_DESIGN_FIELDS)
    if unknown is not None:
        return _bad_request(INVALID_REQUEST_CODE, unknown)
    body, message = _extract_voice_design_request(payload)
    if body is None or message is not None:
        return _bad_request(INVALID_REQUEST_CODE, message or "")
    if body["source_node_id"] is not None:
        logger.warning(
            "voice design：请求带了 source_node_id——本链**不建画布占位卡**"
            "（E-30 已登记的裁定），收下但不生效"
        )
    synthesizer, failure = _resolve_tts_or_response("speech/voice_design")
    if failure is not None:
        return failure
    workspace_dir = os.fspath(request.app.state.canvas_service.workspace_dir)
    trial_output_path = os.fspath(
        generate_output_path(
            workspace_dir,
            "audio",
            f"{VOICE_DESIGN_BASENAME}-{str(uuid.uuid4())[:LOCAL_BASENAME_ID_LENGTH]}",
        )
    )
    try:
        result = await synthesizer.design_voice(
            VoiceDesignRequest(
                prompt=body["prompt"],
                preview_text=body["preview_text"],
                trial_output_path=trial_output_path,
            )
        )
    except TtsError as error:
        # ★ 同族同根因（真机实见 `voice-design-….mp3` 0 字节）。
        # Why: unlink 是阻塞系统调用，挪线程清理占位件，不卡事件循环。
        await asyncio.to_thread(_discard_reserved_output, trial_output_path)
        # 写口（云端建音色）：一律不可重试，防双发/双计费——写口语义。
        return speech_error_response(
            error,
            context="speech/voice_design",
            retryable_policy=RETRYABLE_POLICY_NEVER,
        )
    except BaseException:
        # Why: unlink 是阻塞系统调用，挪线程清理占位件，不卡事件循环。
        await asyncio.to_thread(_discard_reserved_output, trial_output_path)
        raise
    trial_out = _relativize_if_local(workspace_dir, result.trial_audio_url)
    if not trial_out.startswith(("http://", "https://")):
        # 落盘成功那一格才入册。
        await MediaAssetRecorder(
            vault=request.app.state.canvas_service.vault,
            canvas_service=request.app.state.canvas_service,
            store=request.app.state.canvas_service.vault_store,
        ).record(relative_path=trial_out)
    return {"voice_id": result.voice_id, "trial_audio_url": trial_out}


__all__: list[str] = [
    "INVALID_REQUEST_CODE",
    "VOICE_ISOLATION_AUDIO_FILTER",
    "VOICE_ISOLATION_FIELDS",
    "VOICE_ISOLATION_INVALID_CODE",
    "VOICE_ISOLATION_ROUTE",
    "VOICE_CLONE_ROUTE",
    "VOICE_DESIGN_ROUTE",
    "VOICES_ROUTE",
    "isolate_voice",
    "router",
]
