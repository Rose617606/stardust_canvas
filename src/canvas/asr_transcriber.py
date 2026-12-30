r"""ASR「选轨」缝：在云轨与本地轨之间选一个执行体。

## 缝切在哪一层（为什么只切一层、为什么切在这里）

上层（路由 / DTO / 回体 / 状态码 / 错误面）已经定死；本文件只决定**"挑哪条轨去执行"**：

- 三条 ASR 路由各自直连一条**硬编码**云路 —— F-05（`/api/v1/audio/asr`）、
  F-14（MediaKit 异步入队＋轮询）、F-15（与 F-05 **同一条**）；
- 只有 TTS 那两条自带轨键（`backend`），而那张表里**全是云实现**；
- 音色三条同样没有轨键。

| 层 | 归谁 |
|---|---|
| 路由 / DTO / 回体 / 状态码 / 错误面 | **既有契约**（落 `server/routers/media_edit.py`） |
| "挑哪条轨去执行" | **本文件**（一个 Protocol ＋ 两个实现 ＋ 一个选轨口） |

**为什么只切一层、且切在"能力接口"上**：① 上层保持既有契约；
② 下层共用一个口＝**选轨逻辑只写一遍**——将来加第三条轨（比如 whisper.cpp 服务、
  或某家云）、换模型，都只改**一处**（本文件 ＋ 新实现件），改动点不随路由数增长；
③ ★ 备选「把轨键塞进每个 DTO」**已否**：那会**改既有 DTO 形状**（`AsrDto` 只有 3 键），
  且撞 `forbidNonWhitelisted` 那条白名单闸（本仓等价实现是 `server/dto_whitelist.py` 的 `check_dto_gate`）。

**与 TTS 的区别（必须写清）**：TTS 两条自带轨键 ⇒ 那两条的轨键是既有形状、
只是把注册表里那条云条目换成"云／本地两条"；**ASR 三条与音色三条没有轨键**
⇒ 这三族的选轨层是**本文件自定**。本文件只服务 ASR 三条；TTS／音色将来共用**同一个口**
（那时加实现件即可，本文件的接口签名不必动）。

## 选轨口（env；与 canvas 侧 `COMFYUI_BASE_URL` 那族同形）

| 取值 | 含义 |
|---|---|
| `local` | 缺省：本地轨（自托管服务，见 `canvas/asr_local.py`） |
| `platform` | 云轨：MiniMax 官方平台（见 `canvas/asr_cloud_platform.py`） |

旧值 `cloud` 仍被接受，但**按 `platform` 处理**并打 deprecation 日志。

未知值**不许静默回落**：`AsrNotConfiguredError`（多一条轨就必须把"配错了"说清楚，
防御性编程）。

## 本地轨与本仓的既有姿态不冲突

本仓另有一处**明确的"这条不做"**：`engines/text_engine.py`（文本生成交上层智能体）。
ASR 不是那种"外层本来就会"的活——需求是「**语音识别 做的，你负责把
本地这块做好，做成可接 api 可接开源模型**」⇒ 本地这一半是**要做**的，而且要有能真跑
的一条（见 `canvas/asr_local.py`）。
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Protocol

from canvas.ffmpeg_tools import run_ffmpeg
from canvas.value_semantics import trim_text

logger = logging.getLogger(__name__)


# ── 选轨口（env）───────────────────────────────────────────────────────

ENV_ASR_PROVIDER: Final = "ASR_PROVIDER"

TRACK_LOCAL: Final = "local"
TRACK_PLATFORM: Final = "platform"
# 旧值：历史上 `cloud` 指云网关。现在它只作**兼容别名**（按平台处理，
# 见 `resolve_asr_transcriber`）。
TRACK_CLOUD: Final = "cloud"

# 缺省轨＝本地。Why 缺省走本地：本树**不带云凭据**（云轨必然失败），
# 而"可接开源模型"那一半在本机是能真跑的 ⇒ 开箱可用的是本地轨。**本文件自定**。
DEFAULT_TRACK: Final = TRACK_LOCAL

# 对外可配的轨名（`cloud` 不在表里：它是别名，不是新契约）。
VALID_TRACKS: Final[tuple[str, ...]] = (
    TRACK_LOCAL,
    TRACK_PLATFORM,
)
DEPRECATED_CLOUD_ALIAS: Final = TRACK_CLOUD


# ── 云端流水线（**云侧**的概念，本地轨两条都落同一个本地调用）───────────
#
# 三条云路由走的点不是一个：
#   - F-05 与 F-15 **同一条** `/api/v1/audio/asr`（同步单跳）；
#   - F-14 走 MediaKit：提交 `/api/v1/video/mediakit/asr/generate` ＋
#     轮询 `/api/v1/video/mediakit/asr/tasks/{id}`（异步任务制）。
# 这一格是**云端流水线**的选择（把各 service 类里写死的选择摆成一个显式入参）。
# ★ 本地轨**不分这两条**：本地没有"另一条流水线"这回事，两条都落到同一个本地引擎调用。

PIPELINE_AUDIO: Final = "audio"
PIPELINE_MEDIAKIT: Final = "mediakit"


# ── 哪条路由在问（**本文件自定的第二维**）──────────────────────────────
#
# Why 非有这一维不可：三条路由各住在**各自的 service 类**里，**各带各的字**——
# F-05-audio 与 F-15-audio 打的是**同一个云端点、同一套上传口**，差别**只在文案**：
#
# | 跳 | F-05 | F-14 | F-15 |
# |---|---|---|---|
# | 上传失败 | `Audio upload failed: <体>` | `MediaKit ASR audio upload failed: <状态> <体>` | `Whisper ASR audio upload failed: <状态> <体>` |
# | ASR 那一跳失败 | `Cloud ASR failed: <体>`（**不拼状态**） | （任务制，无这一跳） | `Cloud Whisper ASR failed: <状态> <体>`（**拼状态**） |
#
# ⚠️ 这一维就是为了避免"按 `is_video` 分文案"：那会让 F-15 拿 `audio_path`
# 时错出 F-05 的句子（`is_video=False` 那一支）。

ROUTE_EDIT_ASR: Final = "edit-asr"  # F-05
ROUTE_EDIT_ASR_MEDIAKIT: Final = "edit-asr-mediakit"  # F-14
ROUTE_EDIT_ASR_WHISPER: Final = "edit-asr-whisper"  # F-15

DEFAULT_ROUTE: Final = ROUTE_EDIT_ASR

VALID_ROUTES: Final[tuple[str, ...]] = (
    ROUTE_EDIT_ASR,
    ROUTE_EDIT_ASR_MEDIAKIT,
    ROUTE_EDIT_ASR_WHISPER,
)


# ── 失败面 ──────────────────────────────────────────────────────────────
#
# 三种，对应三条路由**各自不同**的错误面（保持三份，别统一）：
#   1. `AsrNotConfiguredError`：这一段根本跑不起来（轨选错、云凭据没配）。
#      本文件新增这一格 ⇒ 必须响亮、且句子要说清**改哪个变量**。
#   2. `AsrUpstreamError`：**带状态码**——与 F-05 同形：远端失败时把云那一跳的
#      HTTP 状态码一起带出。
#   3. `AsrInBandError`：**不带状态码**，消息即最终句——与 F-14／F-15 同形：
#      in-band 失败体（HTTP 仍 201，那一族六处）。


class AsrError(Exception):
    """本族所有失败的基类。路由层按它分格出网。"""


class AsrNotConfiguredError(AsrError):
    """这一段跑不起来（轨名不认识／云凭据没配）。句子必须能照着做。"""


class AsrUpstreamError(AsrError):
    """远端那一跳失败了：**状态码跟着一起走**（与 F-05 同形）。

    `upstream_code` 是**平台应用级错误码**（官方 `error.message` 尾部的 `(2013)`
    或 `base_resp.status_code`）；本地轨没有这一格 ⇒ `None`。保留它是为了
    排障与调用方分流——状态码只能说明"HTTP 那层怎么了"，应用级原因在码里。
    """

    def __init__(
        self,
        message: str,
        *,
        status_code: int,
        upstream_code: str | int | None = None,
    ) -> None:
        self.status_code = status_code
        self.upstream_code = (
            None if upstream_code is None else str(upstream_code) or None
        )
        super().__init__(message)


class AsrInBandError(AsrError):
    """in-band 失败：消息就是出网那句（与 F-14／F-15 同形，HTTP 仍 201）。"""


# 抽音失败判"视频没有音轨"的正则——覆盖 F-14／F-15 同样的报错形状。
# ⚠️ `server/routers/media_edit.py` 里已有一份同样的正则（F-03 那一格）；
# 那一件是**已验收件**、本包不动它 ⇒ 这里是**第二份**（两份各自服务各自的调用点，
# 记录在案）。
NO_AUDIO_STREAM_RE: Final = re.compile(
    r"Stream map.*matches no streams|does not contain any stream", re.IGNORECASE
)
# 抽音失败那两句（F-14／F-15 同一套文案）。两条云轨共用：
# 平台 ASR 也从视频抽音，失败面应当一致（"视频无音轨"比 ffmpeg 的原始报文更能照着办）。
NO_AUDIO_TRACK_MESSAGE: Final = "视频无音轨"
EXTRACTION_FAILED_TEMPLATE: Final = "音频抽取失败：{message}"


def extraction_failure_message(error: BaseException) -> str:
    """抽音失败 → 用户面一句；命中"无音轨"正则 ⇒ 中文友好句，否则带原始报文。"""
    message = str(error)
    if NO_AUDIO_STREAM_RE.search(message):
        return NO_AUDIO_TRACK_MESSAGE
    return EXTRACTION_FAILED_TEMPLATE.format(message=message)


# ── 接口的数据形状（本文件自定）──────────────────────────────────────────


@dataclass(frozen=True)
class AsrWord:
    """词级时间戳（F-05 回体里有它；F-14／F-15 不用）。"""

    word: str
    start: float
    end: float


@dataclass(frozen=True)
class AsrSegment:
    """一段转写：`start` / `end` 单位秒，`text` 是该段文本。

    ★ 与三条路由回体的对应关系（三个样，各自成立）：
      - F-05：段里有 `start` / `end` / `segment_description`（文本）/ `words`；
      - F-14：`startSec` / `endSec` / `text` → SRT；
      - F-15：`startSec` / `endSec` / `text` → SRT。
    """

    start: float
    end: float
    text: str
    words: tuple[AsrWord, ...] = ()
    # 平台 ASR 的 `verbose_json` 每段带 `speaker`（如 `S1`/`S2`，官方文档
    # `segments.items[].speaker`）。本地轨没有这一格 ⇒ 缺省 `None`。
    speaker: str | None = None


@dataclass(frozen=True)
class AsrTranscript:
    """一次转写的全部产出。字段是**三条回体的并集**，各路由只取自己那几格。"""

    text: str
    segments: tuple[AsrSegment, ...]
    # F-05 回体要它（原样透传云端 `data.provider`）。
    provider: str | None = None
    # F-14 回体要它（来自 MediaKit 任务的 `data.duration`）。
    duration: float | None = None
    # F-14 记录资产用（`params.language`：云端回的 `data.language`）。
    language: str | None = None


@dataclass(frozen=True)
class AsrJob:
    """一次转写的输入。`media_path` 是**绝对路径**（调用方已过 `safeResolve` 那一族）。"""

    media_path: str
    is_video: bool = False
    # ★ None 与 "" 是两格：F-05 的语言参数缺省 `auto`、
    # F-15 硬编码传空串——空值合并只挡 null/undefined，空串照传。
    language: str | None = None
    # F-05 的总时长缺省 0；F-14 传**探出来的**时长（计费用）。
    total_duration: Any = None
    pipeline: str = PIPELINE_AUDIO
    # 哪条路由在问（只影响**文案**，见上面那张表）。
    route: str = DEFAULT_ROUTE
    extra: dict[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """构造期校验 `route`（★ **不许静默回落**）。

        Why 非在校验不可：这一维**只影响文案** ⇒ 写错了 HTTP 一切照常，只会悄悄换成
        F-05 的字（"看起来对、其实换了人说话"）。三条路由都从常量传值，漏写/写错只可能
        发生在改动现场 ⇒ 让那一下**当场炸在改动者脸上**（同族做法：
        `engines/comfyui_client.py` 构造期校验参数、先记日志再抛）。
        """
        if self.route not in VALID_ROUTES:
            logger.error("ASR 路由名不认识：%r（可选：%s）", self.route, VALID_ROUTES)
            raise ValueError(
                f"未识别的 ASR 路由：{self.route!r}；可选值：{', '.join(VALID_ROUTES)}"
            )


class AsrTranscriber(Protocol):
    """一个"能把一段媒体转成带时间轴的文本"的执行体。

    ★ 这个接口由本文件定义；签名由**本文件**定，两个实现（云／本地）各一份。
    路由层只认这个接口，不认实现——将来加第三条轨时，路由无需改动。
    """

    name: str

    async def transcribe(self, job: AsrJob) -> AsrTranscript:  # pragma: no cover
        ...


# ── 选轨口 ──────────────────────────────────────────────────────────────


def _normalize_track(value: str) -> str:
    """轨名归一：`trim_text` ＋ 小写。**不用裸 `.strip()`**（本仓机械闸
    `tests/canvas/test_bare_strip_call_sites.py` 禁 `src/` 里的无参 strip）。
    """
    return trim_text(value).lower()


def resolve_asr_transcriber(provider: str | None = None) -> AsrTranscriber:
    """选轨口：参数 → env `ASR_PROVIDER` → 缺省本地轨。

    未知值 ⇒ `AsrNotConfiguredError`（**不静默回落**，见模块头）。
    两个实现**懒导入**：`asr_cloud_platform` / `asr_local` 都要 import
    本文件的数据形状，模块级互相 import 会把环画死（同族做法：
    `canvas/media_asset_record.py` 的函数内 import）。

    `cloud` 是**旧值别名**：按平台处理，并打一条 deprecation 日志。
    """
    raw = provider if provider is not None else os.environ.get(ENV_ASR_PROVIDER, "")
    track = _normalize_track(raw) if raw else DEFAULT_TRACK
    if track == TRACK_LOCAL:
        from canvas.asr_local import LocalAsrTranscriber

        return LocalAsrTranscriber()
    if track == TRACK_PLATFORM:
        from canvas.asr_cloud_platform import PlatformAsrTranscriber

        return PlatformAsrTranscriber()
    if track == DEPRECATED_CLOUD_ALIAS:
        logger.warning(
            "ASR_PROVIDER=%s 是旧值，现按 %s 处理",
            TRACK_CLOUD,
            TRACK_PLATFORM,
        )
        from canvas.asr_cloud_platform import PlatformAsrTranscriber

        return PlatformAsrTranscriber()
    raise AsrNotConfiguredError(
        f"未识别的 ASR 轨名：{raw!r}（来自 {ENV_ASR_PROVIDER}）。"
        f"可选值：{TRACK_LOCAL}（本地自托管服务）／{TRACK_PLATFORM}（MiniMax 官方平台）。"
    )


# ── 抽音件（两条轨共用）────────────────────────────────────────────────
#
# ★ 与既有件的关系：`server/routers/media_edit.py` 的 `_extract_audio_track`
# 是 **F-03 的私有件**（argv 写死 192k、无位深参数），而本文件要的是**带编码参数**的
# 同一件事（F-14 要 64k、F-15 要 192k、本地轨要 16k 单声道 PCM）。那一件在 **server 层**
# 且是已验收件 —— canvas 层的适配器**不许反向 import**，动它又等于改 F-03 ⇒
# 这里单出一份**公开件**（argv 形状与它同形，只是把编码参数摆出来）。

ASR_FFMPEG_TIMEOUT_MS: Final = 300_000


# 音频扩展名 → MIME。云轨要给 multipart 填 `Content-Type`，表只留一份——
# 两处各抄一份迟早漂（同族教训见 `tests/canvas/test_bare_strip_call_sites.py`
# 的"唯一实现"规矩）。
AUDIO_MIME_BY_EXT: Final[dict[str, str]] = {
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
    "m4a": "audio/mp4",
    "flac": "audio/flac",
    "aac": "audio/aac",
    "ogg": "audio/ogg",
    "opus": "audio/opus",
}
DEFAULT_AUDIO_MIME: Final = "audio/mpeg"


def audio_mime_for_path(audio_path: str) -> str:
    """按扩展名查 MIME；未知扩展名 ⇒ `audio/mpeg`（本模块的统一兜底）。"""
    extension = os.path.splitext(audio_path)[1].lstrip(".").lower()
    return AUDIO_MIME_BY_EXT.get(extension, DEFAULT_AUDIO_MIME)


async def extract_asr_audio(
    source_path: str,
    output_path: str,
    *,
    codec_args: Sequence[str],
) -> None:
    """抽音：`-i <源> -vn <编码参数…> -y <落点>`（`FfmpegService.extractAudio`
    的 argv 形状）。

    失败照原样抛 `canvas.ffmpeg_tools` 那一族（没配 / 找不到 / 非零退出 / 超时）——
    调用方按各自那一族的错误面翻（F-05 抛、F-14／F-15 in-band）。
    """
    await run_ffmpeg(
        ["-i", source_path, "-vn", *codec_args, "-y", output_path],
        timeout_ms=ASR_FFMPEG_TIMEOUT_MS,
    )


__all__: list[str] = [
    "AUDIO_MIME_BY_EXT",
    "DEFAULT_AUDIO_MIME",
    "DEFAULT_ROUTE",
    "EXTRACTION_FAILED_TEMPLATE",
    "NO_AUDIO_TRACK_MESSAGE",
    "DEFAULT_TRACK",
    "DEPRECATED_CLOUD_ALIAS",
    "ENV_ASR_PROVIDER",
    "NO_AUDIO_STREAM_RE",
    "PIPELINE_AUDIO",
    "PIPELINE_MEDIAKIT",
    "ROUTE_EDIT_ASR",
    "ROUTE_EDIT_ASR_MEDIAKIT",
    "ROUTE_EDIT_ASR_WHISPER",
    "TRACK_CLOUD",
    "TRACK_LOCAL",
    "TRACK_PLATFORM",
    "VALID_ROUTES",
    "VALID_TRACKS",
    "AsrError",
    "AsrInBandError",
    "AsrJob",
    "AsrNotConfiguredError",
    "AsrSegment",
    "AsrTranscript",
    "AsrTranscriber",
    "AsrUpstreamError",
    "AsrWord",
    "audio_mime_for_path",
    "extract_asr_audio",
    "extraction_failure_message",
    "resolve_asr_transcriber",
]
