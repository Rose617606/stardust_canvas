r"""TTS「选轨」缝——**照 `asr_transcriber.py` 的形状接**（本仓自定路线）。

## 缝切在哪一层（与 ASR 那条同一个答案）

配音五条都**跑在云上**（本模块之前没有"云／本地二选一"这一格）：

- 配音五条**全走云**：TTS 两条走云网关 MiniMax TTS（同步／异步），音色三条走云网关
  `voices`／`voice_clone`／`voice_design`；
- ★ **但 TTS 两条自带轨键**：`GenerateBaseDto.backend` 必填，
  分派点 `backends.get(req.backend)`，
  注册表 `AUDIO_BACKENDS`（6 项、**全云**）。

⇒ **上层契约不变、下层自定**：

| 层 | 归谁 |
|---|---|
| 路由 / DTO / 回体 / 状态码 / 错误面 | **契约不变**（落 `server/routers/generation.py` 与 `voice_isolation.py`） |
| "挑哪条轨去执行" | **本文件**（一个 Protocol ＋ 三个实现 ＋ 一个选轨口） |

## ★ 两条 TTS 与三条音色的**区别**（用户定案的那一条）

| 族 | DTO 里有没有轨键 | 选轨归谁 | 怎么选 |
|---|---|---|---|
| `POST /api/generate/speech/submit`／`POST /api/generate/speech` | **有**（`backend` 必填） | **契约不变**：键名／必填不放宽；**表里放什么**由本仓定（`SPEECH_BACKEND_TRACKS`） | 体里的 `backend` |
| `GET /api/speech/voices`／`POST /api/speech/voice_clone`／`POST /api/speech/voice_design` | **没有**（`VoiceCloneDto`／`VoiceDesignDto` 逐键核过） | **本仓自定** | env `TTS_PROVIDER` |

★ **未知键那一格不在这张表里管**（更正）：
~~"两条 TTS 的未知键都 ⇒ 400 `UNKNOWN_BACKEND`"~~ ⇒ **只有提交口**是 400；
**同步口**走 `route()` 的 else 支：**201** ＋
`{ok:false, error:'Backend "X" not registered', error_code:"client_error"}`
（见 `server/routers/generation.py::_sync_unknown_backend_body`）。

## 一个 Protocol 四个方法（不是四族一个接口）

`synthesize` / `list_voices` / `clone_voice` / `design_voice` 的签名差得远——
共用的是**选轨口**与**错误族**这两件（与 `asr_transcriber.py` 的选轨口同一套约束）。

## 本地轨的两格"不支持"（响亮，不假装）

`clone_voice`／`design_voice` 在**本地轨**上抛 `TtsTrackUnsupportedError`
（`TtsError` 子类）：本机没有可零下载跑起来的克隆／音色设计引擎（仓内记录的开源克隆件
早期本地 worker 需要 GPU ＋ 15GB 权重，记录态＝已移除）。
**这不是"接口没写"，是"这条轨做不了这件事"**——路由层照实回 501（记录）。

## 云 worker 轨（第三轨，G-02 第 4 步-B）

`cloud_worker` 是 G-02 的**云端 worker**执行体，适配器
`canvas/tts_cloud_worker.py`：文本 → `POST /v1/jobs`（`kind=tts`）→ 轮询 → 下载结果
字节落盘。基址/凭据是 env `CLOUD_WORKER_URL`／`CLOUD_WORKER_TOKEN`，**缺就响亮失败**
（`TtsNotConfiguredError`），不回落本地/云轨。

worker 契约只有 job 三跳，**没有音色库/克隆/音色设计端点** ⇒ 那三个方法**一律**
`TtsTrackUnsupportedError`（不返回空表、不假装成功）。该轨也不产字幕（结果只有一份
音频字节）——与本地轨同一格记录。

★ **选轨面**：env `TTS_PROVIDER=cloud_worker`（音色三条与语音两条的 `backend:"auto"`
都走它）；语音两条也可显式 `backend:"cloud_worker"`（`SPEECH_BACKEND_TRACKS` 的
**本仓自定条目**，与 `local` 同档）——回体 `backend_used` 就是 `cloud_worker`。
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final, Protocol, runtime_checkable

from canvas.value_semantics import trim_text

logger = logging.getLogger(__name__)

# ── 上游错误的诊断阶段───────────────────────────────────────────
#
# 只放**结构化的、可安全落日志**的阶段名。为什么固定取值域：这四格要进
# 出网体与 MCP 失败体，agent 按它分流；一旦允许随手填，用户文本/凭据就会
# 顺着"看起来像诊断信息"的字段漏出去。

STAGE_LOCAL_REQUEST: Final = "local_request"
STAGE_LOCAL_HTTP: Final = "local_http"
STAGE_CLOUD_REQUEST: Final = "cloud_request"
STAGE_CLOUD_RESPONSE: Final = "cloud_response"
STAGE_PARSE: Final = "parse"

TTS_UPSTREAM_STAGES: Final[frozenset[str]] = frozenset(
    {
        STAGE_LOCAL_REQUEST,
        STAGE_LOCAL_HTTP,
        STAGE_CLOUD_REQUEST,
        STAGE_CLOUD_RESPONSE,
        STAGE_PARSE,
    }
)

# 上游人类消息的上限与脱敏标记：折叠空白、截 200、命中凭据模式折掉。
UPSTREAM_MESSAGE_MAX_CHARS: Final = 200
REDACTED_PLACEHOLDER: Final = "<redacted>"

# 先折 `sk-...` 这种独立密钥，再折 `key: value` 形式，最后折裸露的关键字。
# Why 三层：`Authorization: Bearer sk-x` 里 sk 与关键字不在同一段，"一次替换"盖不全；
# 而只折值不折关键字，`token=abc` 这种会把值留下半截。
_SECRET_SK_PATTERN: Final = re.compile(r"sk-[A-Za-z0-9][A-Za-z0-9._-]*")
_SECRET_ASSIGNMENT_PATTERN: Final = re.compile(
    r"(?i)\b(?:proxy-authorization|authorization|api[_-]?key|access[_-]?key|"
    r"secret[_-]?key|x-api-key|token|secret|password|key)\b\s*[:=]\s*[^\s,;]+"
)
_SECRET_KEYWORD_PATTERN: Final = re.compile(
    r"(?i)\b(?:proxy-authorization|authorization|api[_-]?key|access[_-]?key|"
    r"secret[_-]?key|x-api-key|token|secret|password|key)\b"
)


def sanitize_upstream_message(value: Any) -> str:
    """外部/上游的人类消息 → 可出网的一行（非字符串 ⇒ 空串）。

    规则：
    - 只接受**已经由调用方从已知键取出的**消息；本函数不碰 response.text；
    - 凭据模式（`sk-...`、`Authorization`、`token`、`key` …）一律折成 `<redacted>`；
    - 折叠空白；截 `UPSTREAM_MESSAGE_MAX_CHARS` 字符。

    Why 在构造异常时也调一次：适配器是**唯一**知道消息从哪来的一层，
    但日志/回体路径不止一条；把脱敏钉在异常对象上，第二条路径忘了折也不会漏。
    """
    if not isinstance(value, str):
        return ""
    sanitized = _SECRET_SK_PATTERN.sub(REDACTED_PLACEHOLDER, value)
    sanitized = _SECRET_ASSIGNMENT_PATTERN.sub(REDACTED_PLACEHOLDER, sanitized)
    sanitized = _SECRET_KEYWORD_PATTERN.sub(REDACTED_PLACEHOLDER, sanitized)
    collapsed = " ".join(sanitized.split())
    return collapsed[:UPSTREAM_MESSAGE_MAX_CHARS]


# ── 选轨口（env；与 `asr_transcriber.ENV_ASR_PROVIDER` 同形）────────────

ENV_TTS_PROVIDER: Final = "TTS_PROVIDER"

TRACK_CLOUD: Final = "cloud"
TRACK_LOCAL: Final = "local"
# 第三轨：G-02 云端 worker（上传/轮询/下载的无状态 job 面）。
# 轨名进 `TTS_PROVIDER` 的取值域；与 `cloud`（MiniMax 官方平台）不是同一条路。
TRACK_CLOUD_WORKER: Final = "cloud_worker"

# 缺省轨＝本地。Why 不以"只有云"来定缺省：本树**不带云凭据**（云轨必然失败），
# 而"可接开源模型"那一半在本机是能真跑的（本机自带 TTS 引擎）⇒ 开箱可用的是本地轨。
# **本仓自定，记录**。
DEFAULT_TRACK: Final = TRACK_LOCAL

VALID_TRACKS: Final[tuple[str, ...]] = (TRACK_LOCAL, TRACK_CLOUD, TRACK_CLOUD_WORKER)


# ── 语音两条的轨键表（键＝后端名／本仓自定条目；值＝轨名）─────────────────
#
# 完整的音频后端表有 6 项：`minimax_v3`／`minimax_tts`／
# `minimax_music`／`minimax_music_cover`／`elevenlabs_music`／`seedaudio`——**全云**。
# 本仓只落**语音能用且本文件实现了的三条**：
#   - `minimax_tts`（后端名）→ 云轨；
#   - `local`（**本仓自定条目**）→ 本地轨；
#   - `cloud_worker`（**本仓自定条目**，G-02 云端 worker）→ 云 worker 轨。
# 其余四个名字（音乐两条按用户令不做音乐场景；`minimax_v3` 是 H3 音频延展、
# `seedaudio` 是另一家云）**未实现** ⇒ 落各口**各自**的"不认识这个 backend"那一格
# （~~400 `未知的后端`~~ ——**只对提交口成立**；同步口是 201 ＋ `client_error`，
# 见上面那张表下面那段划线更正）。
SPEECH_BACKEND_TRACKS: Final[dict[str, str]] = {
    "minimax_tts": TRACK_CLOUD,
    "local": TRACK_LOCAL,
    "cloud_worker": TRACK_CLOUD_WORKER,
}

BACKEND_MINIMAX_TTS: Final = "minimax_tts"
BACKEND_LOCAL: Final = "local"
BACKEND_CLOUD_WORKER: Final = "cloud_worker"
# 体里 `backend` 的**保留字**（MCP 官方支发它）：不是后端名、不进
# `SPEECH_BACKEND_TRACKS`，由路由层解析成**当前 `TTS_PROVIDER`** 的那条轨
# （`resolve_tts_track`）——选轨留在部署侧，调用方只说"用配置好的那条"。
BACKEND_AUTO: Final = "auto"

# **提交口**那句 400（固定字面量；路由层套 `{ok, error, error_code}` 壳）。
# ⚠️ **同步口不是这一句**（`Backend "X" not registered` ＋ 201）——
# 两套都摆在路由层，见 `server/routers/generation.py` 的两个常量。
UNKNOWN_BACKEND_TEMPLATE: Final = "未知的后端：{backend}"
UNKNOWN_BACKEND_CODE: Final = "UNKNOWN_BACKEND"

# 409 那句（固定字面量）。
BACKEND_NOT_ASYNC_CAPABLE_TEMPLATE: Final = (
    "后端 {backend} 未实现异步提交/查询"
)
BACKEND_NOT_ASYNC_CAPABLE_CODE: Final = "BACKEND_NOT_ASYNC_CAPABLE"

# TTS 的两格缺省（`DEFAULT_VOICE_ID`；`speechModel`）。
DEFAULT_VOICE_ID: Final = "Friendly_Person"
DEFAULT_SPEECH_MODEL: Final = "speech-2.8-hd"
DEFAULT_LANGUAGE_BOOST: Final = "auto"


def speech_backend_track(backend: Any) -> str | None:
    """体里的 `backend` → 轨名；不认识 ⇒ `None`（**由路由层按各口各自的面翻**）。

    ★ 划掉更正（极窄核对）：
    ~~"不认识 ⇒ `None`（路由层折成提交口那句 400）"~~ —— 400 那句**只属提交口**；
    同步口是 **201 ＋ `client_error`**。
    所以本函数**只回 `None`、不替路由定 HTTP**。


    只认字符串键：`None`／数字／数组一律当"不认识"（那张 Map 的键也只有
    字符串这几种后端名）。
    """
    if not isinstance(backend, str):
        return None
    return SPEECH_BACKEND_TRACKS.get(backend)


def is_known_speech_backend(backend: Any) -> bool:
    return speech_backend_track(backend) is not None


# ── 失败面（照 ASR 那族分格）────────────────────────────────────────────


class TtsError(Exception):
    """本族所有失败的基类。路由层按它分格出网。"""


class TtsNotConfiguredError(TtsError):
    """这一段根本跑不起来（轨名不认识／云凭据没配）。句子必须能照着做。"""


class TtsUpstreamError(TtsError):
    """上游那一跳失败了：**状态码与结构化诊断跟着一起走**。

    缺省 502："云上判错"（`base.code != 0`／回体缺键）没有"上游 HTTP 状态"可带
    （HTTP 本身是 200），502 表示"上游给的答复不能用"；真带 HTTP 状态的那几处
    （非 2xx／连不上）一律**显式**传自己的状态码。

    ★ 诊断四格（路由层按它们映射，**不许再从 `status_code` 猜**）：

    | 字段 | 含义 |
    |---|---|
    | `upstream_status` | 上游真实 HTTP 状态；传输层失败没有它 ⇒ `None` |
    | `upstream_code` | 上游应用级 code，**统一字符串** |
    | `retryable` | 适配器**已经知道**的可重试性（连接失败 true／读超时 false）；`None` ＝ 交路由按状态表判 |
    | `stage` | 固定取值域（`TTS_UPSTREAM_STAGES`），不含用户文本/凭据 |

    `upstream_message` 只装**从已知键取出并脱敏后**的人类消息（`base.message` 等），
    出网用它；异常自述 `str(error)` 是给日志/排障的另一条线，两者都不许带原始消息文本。
    """

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 502,
        upstream_status: int | None = None,
        upstream_code: str | int | None = None,
        retryable: bool | None = None,
        stage: str | None = None,
        upstream_message: str | None = None,
    ) -> None:
        if upstream_status is not None and (
            isinstance(upstream_status, bool) or not isinstance(upstream_status, int)
        ):
            raise TypeError(f"upstream_status 必须是 int|None：{upstream_status!r}")
        if upstream_code is not None:
            if isinstance(upstream_code, bool) or not isinstance(
                upstream_code, (int, str)
            ):
                raise TypeError(f"upstream_code 必须是 str|int|None：{upstream_code!r}")
            upstream_code = str(upstream_code) or None
        if retryable is not None and not isinstance(retryable, bool):
            raise TypeError(f"retryable 必须是 bool|None：{retryable!r}")
        if stage is not None and stage not in TTS_UPSTREAM_STAGES:
            raise ValueError(
                f"未识别的上游阶段 {stage!r}；可选值：{sorted(TTS_UPSTREAM_STAGES)}"
            )
        self.status_code = status_code
        self.upstream_status = upstream_status
        self.upstream_code = upstream_code
        self.retryable = retryable
        self.stage = stage
        self.upstream_message = sanitize_upstream_message(upstream_message) or None
        super().__init__(sanitize_upstream_message(message))


class TtsTrackUnsupportedError(TtsError):
    """这条轨做不了这件事（本地轨的 `clone_voice`／`design_voice`）。

    本仓新增的一格（本地轨没有云路）——**必须响亮**，不许假装成功。
    """


class TtsBadRequestError(TtsError):
    """域内闸（那几句 400）：句子**用固定字面量**。"""


# ── 接口的数据形状（**本仓自定**）─────────────────────────────────────────


@dataclass(frozen=True)
class TtsRequest:
    """一次语音合成。字段是 `buildTTSBody` 读的那几格。

    `output_path` 是**绝对路径**：路由层算好落点（工作区里那一个），适配器负责
    把音频**落到它上面**（本地轨交给 worker；云轨下载到它）。
    """

    text: str
    voice_id: str
    model: str
    output_path: str
    # `Number(req.params.speed ?? "1")`——`??` 只挡 null/undefined。
    speed: float = 1.0
    language_boost: str = DEFAULT_LANGUAGE_BOOST
    # 三格"有才带"：`emotion` 真值才带；`vol`／`pitch` 非空串
    # 且 `Number.isFinite` 才带（解析失败**丢掉**，不是报错）。
    emotion: str | None = None
    vol: float | None = None
    pitch: float | None = None
    # 两格 JSON 字符串：parse 失败只 warn 丢掉。
    pronunciation_dict: Mapping[str, Any] | None = None
    voice_modify: Mapping[str, Any] | None = None
    # `subtitle_enable: true` 是**写死**的。
    subtitle_enable: bool = True
    # 字幕下载落点（云轨要它；本地轨不产字幕 ⇒ 不用）。
    subtitle_path: str | None = None
    # ★ 平台独有（官方 `audio_setting.bitrate`，可选 32000/64000/128000/256000；
    # 仅对 mp3 生效）。`None` ⇒ 平台缺省 128000（由平台适配器补）。
    bitrate: int | None = None
    # ★ 平台独有（官方顶层 `text_normalization_mode`，`basic|quality`）。
    # `None` ⇒ 不传，平台缺省（关闭）。
    text_normalization_mode: str | None = None


@dataclass(frozen=True)
class TtsResult:
    """一次合成的产出。`audio_path` 是**盘上那个绝对路径**（落点）。"""

    audio_path: str
    duration: float = 0.0
    subtitle_path: str | None = None


@dataclass(frozen=True)
class VoiceCloneRequest:
    """一次音色克隆。`audio_path` 是**绝对路径**（调用方已过 `resolveMedia` 那一族）。"""

    audio_path: str
    voice_id: str
    demo_output_path: str | None = None
    prompt_audio_path: str | None = None
    prompt_text: str | None = None
    demo_text: str | None = None
    demo_model: str | None = None
    need_noise_reduction: bool | None = None
    need_volume_normalization: bool | None = None
    aigc_watermark: bool | None = None
    # ★ 平台独有（官方 `/v1/voice_clone`）：
    # - `language_boost`：小语种/方言增强（`auto` 让模型判断）；
    # - `text_validation`：克隆样本的预期文本（≤200 字），触发 ASR 相似度校验；
    # - `accuracy`：相似度阈值 `[0,1]`，缺省/0 ⇒ 平台按 0.7。
    language_boost: str | None = None
    text_validation: str | None = None
    accuracy: float | None = None


@dataclass(frozen=True)
class VoiceCloneResult:
    """回体那三键：`voice_id` ＋ `demo_audio` ＋ `input_sensitive_type`。"""

    voice_id: str
    demo_audio: str | None = None
    input_sensitive_type: Any = None


@dataclass(frozen=True)
class VoiceDesignRequest:
    """一次音色设计（`designVoice` 只把这两键传给云）。

    `voice_id` 是平台的可选键（调用方想自己命名时带上）。
    """

    prompt: str
    preview_text: str
    trial_output_path: str | None = None
    voice_id: str | None = None
    # 平台独有（官方 `/v1/voice_design`）：试听音频末尾是否加 AIGC 节奏标识。
    # 缺省 False。
    aigc_watermark: bool | None = None


@dataclass(frozen=True)
class VoiceDesignResult:
    """回体那两键。"""

    voice_id: str
    trial_audio_url: str


@runtime_checkable
class TtsSynthesizer(Protocol):
    """一个"能合成语音、能列音色、能克隆/音色设计音色"的执行体。

    ★ 这个接口由**本仓**定，三个实现（云／本地／云 worker）各一份。
    路由层只认这个接口，不认实现——再加新轨时，路由一个字都不用改。

    `async_capable` 对应 `isAsyncCapableForMedia(backend, "audio")`：
    两条轨都是 `True`（后台任务跑得起来）；留这一格是为了
    "将来某条轨只做同步"时**闸还在**（保持 409 的形状，别现拆）。
    """

    name: str
    async_capable: bool

    async def ensure_ready(self) -> None:  # pragma: no cover
        """**同步**能查的那点前置条件（云轨＝凭据两件；本地轨＝没有这一格）。

        Why 要它：提交口（E-①）先回 `{status:"processing"}` 再在后台真跑——
        若凭据没配，那个 `task_id` 就是一张**空头支票**。预检（计费／账本）
        都在回体之前 ⇒ 本仓把"跑不跑得起来"也摆在回体之前（**不假装**）。
        """
        ...

    async def synthesize(self, request: TtsRequest) -> TtsResult:  # pragma: no cover
        ...

    async def list_voices(self) -> tuple[Mapping[str, Any], ...]:  # pragma: no cover
        """音色库的**裸条目**（把云 `voices` 原样拼接）。"""
        ...

    async def clone_voice(
        self, request: VoiceCloneRequest
    ) -> VoiceCloneResult:  # pragma: no cover
        ...

    async def design_voice(
        self, request: VoiceDesignRequest
    ) -> VoiceDesignResult:  # pragma: no cover
        ...


# ── 选轨口 ──────────────────────────────────────────────────────────────


def _normalize_track(value: str) -> str:
    """轨名归一：`trim_text` ＋ 小写。**不用裸 `.strip()`**（本仓机械闸
    `tests/canvas/test_bare_strip_call_sites.py` 禁 `src/` 里的无参 strip）。
    """
    return trim_text(value).lower()


def resolve_tts_track(provider: str | None = None) -> str:
    """选轨口（**只回轨名**）：参数 → env `TTS_PROVIDER` → 缺省本地轨。

    Why 单拆这一格：配音两条的 `backend:"auto"` 与音色三条的 env 选轨必须认**同一套**
    归一／缺省／校验——`resolve_tts_synthesizer` 改成先调本函数再建实例，两条入口
    只剩一个判据。未知值 ⇒ `TtsNotConfiguredError`（**不静默回落**，见模块头）。
    """
    raw = provider if provider is not None else os.environ.get(ENV_TTS_PROVIDER, "")
    track = _normalize_track(raw) if raw else DEFAULT_TRACK
    if track in VALID_TRACKS:
        return track
    raise TtsNotConfiguredError(
        f"未识别的 TTS 轨名：{raw!r}（来自 {ENV_TTS_PROVIDER}）。"
        f"可选值：{TRACK_LOCAL}（本地自托管服务）／{TRACK_CLOUD}（云网关）／"
        f"{TRACK_CLOUD_WORKER}（G-02 云端 worker）。"
    )


def resolve_tts_synthesizer(provider: str | None = None) -> TtsSynthesizer:
    """选轨口：参数 → env `TTS_PROVIDER` → 缺省本地轨。

    未知值 ⇒ `TtsNotConfiguredError`（**不静默回落**，见模块头）。
    三个实现**懒导入**：`tts_cloud_platform` / `tts_local` / `tts_cloud_worker` 都要
    import 本文件的数据形状，模块级互相 import 会把环画死（同款处置见
    `canvas/asr_transcriber.py` 的同名口）。

    云轨只走 MiniMax 官方平台（`tts_cloud_platform`）；`cloud_worker` 是独立的
    第三轨（G-02 云端 worker）。
    """
    track = resolve_tts_track(provider)
    if track == TRACK_LOCAL:
        from canvas.tts_local import LocalTtsSynthesizer

        return LocalTtsSynthesizer()
    if track == TRACK_CLOUD:
        from canvas.tts_cloud_platform import PlatformTtsSynthesizer

        return PlatformTtsSynthesizer()
    if track == TRACK_CLOUD_WORKER:
        from canvas.tts_cloud_worker import CloudWorkerTtsSynthesizer

        return CloudWorkerTtsSynthesizer()
    # `resolve_tts_track` 只回 `VALID_TRACKS` 里的值 ⇒ 到这里是编程错误（不静默）。
    raise AssertionError(f"resolve_tts_track 回了表外的轨：{track!r}")  # pragma: no cover


def backend_for_track(track: str) -> str:
    """轨名 → 体里认的后端名（三条轨的语音口回体 `backend_used`，即**实际生效**的那个）。

    Why 反查 `SPEECH_BACKEND_TRACKS` 而不是另写一张正向表：两处各存一份映射迟早漂；
    表外轨名说明调用方给了非法值（内部编程错误）⇒ `ValueError` 响亮，不猜。
    """
    for backend, mapped in SPEECH_BACKEND_TRACKS.items():
        if mapped == track:
            return backend
    raise ValueError(
        f"未识别的 TTS 轨名：{track!r}（不在 {list(SPEECH_BACKEND_TRACKS.values())!r} 里）"
    )


__all__: list[str] = [
    "BACKEND_AUTO",
    "BACKEND_CLOUD_WORKER",
    "BACKEND_LOCAL",
    "BACKEND_MINIMAX_TTS",
    "DEFAULT_LANGUAGE_BOOST",
    "DEFAULT_SPEECH_MODEL",
    "DEFAULT_TRACK",
    "DEFAULT_VOICE_ID",
    "ENV_TTS_PROVIDER",
    "REDACTED_PLACEHOLDER",
    "SPEECH_BACKEND_TRACKS",
    "STAGE_CLOUD_REQUEST",
    "STAGE_CLOUD_RESPONSE",
    "STAGE_LOCAL_HTTP",
    "STAGE_LOCAL_REQUEST",
    "STAGE_PARSE",
    "TRACK_CLOUD",
    "TRACK_CLOUD_WORKER",
    "TRACK_LOCAL",
    "TTS_UPSTREAM_STAGES",
    "UNKNOWN_BACKEND_CODE",
    "UNKNOWN_BACKEND_TEMPLATE",
    "UPSTREAM_MESSAGE_MAX_CHARS",
    "VALID_TRACKS",
    "TtsBadRequestError",
    "TtsError",
    "TtsNotConfiguredError",
    "TtsRequest",
    "TtsResult",
    "TtsSynthesizer",
    "TtsTrackUnsupportedError",
    "TtsUpstreamError",
    "VoiceCloneRequest",
    "VoiceCloneResult",
    "VoiceDesignRequest",
    "VoiceDesignResult",
    "backend_for_track",
    "is_known_speech_backend",
    "resolve_tts_synthesizer",
    "resolve_tts_track",
    "sanitize_upstream_message",
    "speech_backend_track",
]
