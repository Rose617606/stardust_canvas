r"""类 5「媒体与语音编辑」的三件 —— `media_transcribe` / `voice_prepare` /
`subtitle_format`。

| 工具 | 打哪条路由（或本仓实现状态） |
|---|---|
| `media_transcribe` | `POST /api/edit/asr`（lyrics）／ `/api/edit/asr-mediakit`（subtitle）｜`/api/edit/asr-whisper`（`language="other"` 那一支） |
| `voice_prepare` | `GET /api/speech/voices` ＋ `POST /api/speech/voice_clone` ／ `/api/speech/voice_design` |
| `subtitle_format` | **无对应实现**（见下） |

## 三件共用的两条形状规矩

1. **失败是结果、不是异常**：`media_transcribe` / `voice_prepare` 的失败体统一为
   `{isError:true, content:[{type:"text", text:"Error: …"}]}`（也就是 `error_result`）；
   `voice_prepare` 还有第三种形态——**逐条失败体**（结果里 `ok:false` 的那几条），
   它**不是** `isError`（批次里有成功就是 `ok:false` ＋ 200 语义的形状）。
2. **出网体与文本同一份字节**（`structured_result`）。

## `subtitle_format`：**无对应实现、不假装**

它要的那套 v2 字幕样式系统在本仓一片都没有：没有 SRT 样式解析、没有 CJK/英文
行折叠、没有 ASS/VTT 写出、也没有随包 CJK 字体。

⇒ 只做一个"SRT→ASS"的空壳会**静默**产出一份与描述不符的产物（描述里写死了
portrait CJK≤10 / landscape ≤12 / square ≤13、MarginV=H*10%、字号 H/24 那一整套），
而 agent 会拿它去烧字幕——那是"假装做过"，比一条可读的失败更坏。所以这一件：
**工具在 `tools` 的 `list` 里照发（名字/描述/schema 原样注册），调用时回一条可读失败**
（`字幕格式化失败：…`，不补 `Error: ` 头）。

★ 这是本仓**主动的缺口**，不是"没做完"：要补齐就是实现字体表、CJK 折叠、
样式解析、ASS 写出四件事。
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Mapping, Sequence
from typing import Any, Final

from mcp_server.client import CanvasHttpClient
from mcp_server.descriptions import DESCRIPTIONS
from mcp_server.registry import (
    ToolRegistry,
    ToolSpec,
    error_result,
    plain_error_result,
    structured_result,
)
from mcp_server.schemas import (
    MEDIA_TRANSCRIBE_INPUT,
    SUBTITLE_FORMAT_INPUT,
    VOICE_PREPARE_INPUT,
)
from mcp_server.tools.binding import bind_client
from mcp_server.voice_language_canon import (
    is_known_gender,
    normalize_gender,
    normalize_language,
)

logger = logging.getLogger(__name__)

# ── `media_transcribe` ──────────────────────────────────────────────

MODE_LYRICS: Final = "lyrics"
MODE_SUBTITLE: Final = "subtitle"
# 按扩展名判"这条输入要不要当音频送"。
AUDIO_EXTENSIONS_FOR_SRT: Final = frozenset(
    {"mp3", "wav", "m4a", "flac", "aac", "ogg", "opus"}
)
# 字幕那一支认的三个语言值（不在表里的一律按 `auto` 解）。
SUBTITLE_LANGUAGES: Final = frozenset({"zh", "en", "other"})
LANGUAGE_AUTO: Final = "auto"
# `other` ⇒ 走 whisper。
WHISPER_LANGUAGE: Final = "other"
PROVIDER_WHISPER: Final = "whisper"
PROVIDER_MEDIAKIT: Final = "mediakit"
PROVIDER_UNKNOWN: Final = "unknown"
# 歌词文本的落点后缀（`${audioName}_lyrics.txt`）。
LYRICS_SUFFIX: Final = "_lyrics.txt"
# 时间戳两位小数；缺值时的占位。
TIME_UNKNOWN_PLACEHOLDER: Final = "?.??"
TIMESTAMP_DECIMALS: Final = 2
# cue 计数的那条判据（行里含 `-->`）。
CUE_MARKER: Final = "-->"
# 两句入参自检。
# ★ 这两句**自带** `Error: ` 前缀（整句就是返回文本），而 `error_result` 会补
# 同一个前缀 ⇒ 用的时候把前缀切掉（`ERROR_PREFIX_LENGTH`），**不**改写这两句本身
# （它们是固定文案）。
ERROR_PREFIX_LENGTH: Final = len("Error: ")
LYRICS_REQUIRED_MESSAGE: Final = (
    "Error: 歌词模式需要 audio_path 和 total_duration。"
)
SUBTITLE_REQUIRED_MESSAGE: Final = "Error: 字幕模式需要 file_path。"


def _text(value: Any) -> str | None:
    """非字符串当"没给"（`typeof x === "string"` 那一族的落法）。"""
    return value if isinstance(value, str) else None


def _fixed2(value: Any) -> str:
    """把数字格式化成两位小数（非数字回 `?.??`）。

    ⚠️ 只在**出文本**这一处用；四舍五入、`-0.00` 那类边角不构成判据——
    这两格是秒数，两位小数足够。
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return TIME_UNKNOWN_PLACEHOLDER
    return f"{value:.{TIMESTAMP_DECIMALS}f}"


def _lyrics_lines(segments: Sequence[Any], text: Any) -> list[str]:
    """有 segments 就逐段成行，否则退回整段 `text`。"""
    lines: list[str] = []
    if segments:
        for index, segment in enumerate(segments):
            entry = segment if isinstance(segment, Mapping) else {}
            lines.append(
                f"{index + 1}. [{_fixed2(entry.get('start'))}-{_fixed2(entry.get('end'))}] "
                f"{entry.get('segment_description')}"
            )
    elif isinstance(text, str) and text:
        lines.append(text)
    return lines


def _lyric_count(segments: Sequence[Any]) -> int:
    """**不以 `[` 开头**的段才算歌词（`[` 开头的是标注/口白那一类）。

    ⚠️ 非串 `segment_description` 按"算歌词"处置并记 warning（不静默、也不让
    一条脏段把整次转写打成异常）。
    """
    count = 0
    for segment in segments:
        entry = segment if isinstance(segment, Mapping) else {}
        description = entry.get("segment_description")
        if not isinstance(description, str):
            logger.warning("media_transcribe：转写段缺 segment_description，按歌词计：%r", entry)
            count += 1
            continue
        if not description.startswith("["):
            count += 1
    return count


def _lyrics_path(audio_path: str) -> str:
    """把输入路径换成同目录下的 `<原名去末后缀>_lyrics.txt`。

    只削**最后一个**后缀（`a.b.mp3` → `a.b`），前面的点保留。
    """
    directory, name = os.path.split(audio_path)
    stripped = name[: -len(os.path.splitext(name)[1])] if os.path.splitext(name)[1] else name
    return os.path.join(directory, f"{stripped}{LYRICS_SUFFIX}")


async def _transcribe_lyrics(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> Any:
    """`mode="lyrics"` 那一支：转写并落歌词文件。"""
    audio_path = _text(arguments.get("audio_path"))
    total_duration = arguments.get("total_duration")
    if audio_path is None or isinstance(total_duration, bool) or not isinstance(
        total_duration, (int, float)
    ):
        return error_result(LYRICS_REQUIRED_MESSAGE[ERROR_PREFIX_LENGTH:])
    language = _text(arguments.get("language")) or LANGUAGE_AUTO
    result = await client.asr(
        {"audio_path": audio_path, "language": language, "total_duration": total_duration}
    )
    segments = result.get("segments")
    segment_list = segments if isinstance(segments, list) else []
    lyrics = _lyrics_lines(segment_list, result.get("text"))
    lyrics_path = _lyrics_path(audio_path)
    # 歌词文件在工具进程里写（UTF-8），走 to_thread：事件循环上不许同步 I/O。
    await asyncio.to_thread(_write_text, lyrics_path, "\n".join(lyrics))
    provider = _text(result.get("provider"))
    structured: dict[str, Any] = {
        "mode": MODE_LYRICS,
        "provider": provider if provider is not None else PROVIDER_UNKNOWN,
        "segment_count": len(segment_list),
        "lyric_count": _lyric_count(segment_list),
        "lyrics_path": lyrics_path,
    }
    # ★ 回体带**生效 language**（本地轨＝culture，如 zh-CN）时同步出网；
    # 云端拿不到就不放这个键（与 provider 缺省时整个键不在同一口径）。
    effective_language = _text(result.get("language"))
    if effective_language is not None:
        structured["language"] = effective_language
    return structured_result(structured)


def _write_text(path: str, text: str) -> None:
    """写一个小文本文件（UTF-8，不转换换行）。"""
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)


async def _transcribe_subtitle(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> Any:
    """`mode="subtitle"` 那一支：按语言选 mediakit / whisper 路由取字幕。"""
    file_path = _text(arguments.get("file_path"))
    if file_path is None:
        return error_result(SUBTITLE_REQUIRED_MESSAGE[ERROR_PREFIX_LENGTH:])
    requested = _text(arguments.get("language")) or LANGUAGE_AUTO
    subtitle_language = requested if requested in SUBTITLE_LANGUAGES else LANGUAGE_AUTO
    extension = (file_path.rsplit(".", 1)[-1] if "." in file_path else "").lower()
    is_audio = extension in AUDIO_EXTENSIONS_FOR_SRT
    body: dict[str, Any] = {
        "audio_path" if is_audio else "video_path": file_path,
        # 字幕在这条链上是**中间件**，不入册。
        "record_asset": False,
    }
    filename = _text(arguments.get("filename"))
    if filename is not None:
        body["filename"] = filename
    use_whisper = subtitle_language == WHISPER_LANGUAGE
    if not use_whisper and subtitle_language != LANGUAGE_AUTO:
        body["language"] = subtitle_language
    result = (
        await client.asr_whisper(body) if use_whisper else await client.asr_mediakit(body)
    )
    if result.get("ok") is False:
        return error_result(_text(result.get("error")) or "ASR 失败")
    path = result.get("path")
    if not isinstance(path, str) or path == "":
        return error_result("ASR succeeded without returning a subtitle path")
    cue_count = await _count_cues(client, path)
    return structured_result(
        {
            "mode": MODE_SUBTITLE,
            "path": path,
            "source_srt_path": path,
            "provider": PROVIDER_WHISPER if use_whisper else PROVIDER_MEDIAKIT,
            "cue_count": cue_count,
        }
    )


async def _count_cues(client: CanvasHttpClient, path: str) -> int:
    """数 SRT 里含 `-->` 的行数。

    ⚠️ 三点行为：① 读之前先问一次 `GET /api/workspace` 拿工作区根，把**工作区
    相对路径**拼成绝对路径再在工具进程里读；② 读**失败**时给 `0` **但记一条
    warning**（不让"读不到"静默变成"零条 cue"）；③ 坏字节按 `errors="replace"`
    解，每个坏字节换 U+FFFD（非法 UTF-8 不让整次计数失败）。**不能**走
    `/api/files/content`：那条口对 `.stardust/**` 是 403，而 SRT 的中间落点正好在
    `.stardust/subtitle-intermediates/`。
    """
    try:
        workspace_dir = await client.get_workspace_dir()
        content = await asyncio.to_thread(
            _read_text, os.path.join(workspace_dir, path)
        )
    except Exception as error:  # noqa: BLE001 —— 读不到 ⇒ 0（另记 warning）
        logger.warning("media_transcribe：读 SRT 失败（cue_count 记 0）：%s", error)
        return 0
    normalized = content.replace("\r\n", "\n")
    return sum(1 for line in normalized.split("\n") if CUE_MARKER in line)


def _read_text(path: str) -> str:
    """读一个小文本文件（UTF-8，坏字节换 U+FFFD）。"""
    with open(path, encoding="utf-8", errors="replace") as handle:
        return handle.read()


async def media_transcribe(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> Any:
    """`media_transcribe`：两模式分派 ＋ 入参自检。"""
    if arguments.get("mode") == MODE_LYRICS:
        return await _transcribe_lyrics(client, arguments)
    if arguments.get("mode") == MODE_SUBTITLE:
        return await _transcribe_subtitle(client, arguments)
    # schema 把 `mode` 限成两值；走到这里是调用方绕过了校验（与 `canvas_write` 同处置）。
    return error_result(f"unsupported mode: {arguments.get('mode')!r}")


# ── `voice_prepare` ───────────────────────────────────────────────

ACTION_SEARCH_CATALOG: Final = "search_catalog"
ACTION_CLONE: Final = "clone"
ACTION_DESIGN: Final = "design"

# 入参自检那三句（带 `items[i].` 前缀）。
SEARCH_LANGUAGE_REQUIRED_TEMPLATE: Final = (
    "items[{index}].language is required for action=search_catalog."
)
CLONE_AUDIO_REQUIRED_TEMPLATE: Final = "items[{index}].audio_path is required for action=clone."
DESIGN_FIELDS_REQUIRED_TEMPLATE: Final = (
    "items[{index}].prompt and preview_text are required for action=design."
)
# 批内有一条不合规时，**其余各条**拿到的那一句。
NOT_RUN_BECAUSE_BATCH_INVALID: Final = "not run because batch validation failed"
# `items[]` 为空那一句（schema 已限 `minItems: 1`，留着是防御）。
ITEMS_REQUIRED_MESSAGE: Final = "items[] is required."
# 音色库拉不到那一条。
VOICE_LIST_FAILED_MESSAGE: Final = "failed to fetch voice list from gateway"
# 克隆音频被判风险那条（`{type}` 是网关返回的风险码）。
VOICE_RISK_TEMPLATE: Final = (
    "reference audio was flagged for risk (type={type}); ask the user before using it"
)
CLONE_ERROR_PREFIX: Final = "克隆音色失败："
DESIGN_ERROR_PREFIX: Final = "设计音色失败："
# 试听预览模型缺省（`item.demo_model` 没给时用它）。
DEFAULT_DEMO_MODEL: Final = "speech-2.8-hd"
# 对外只出的八个键。
PUBLIC_VOICE_KEYS: Final = (
    "voice_id",
    "name",
    "language",
    "gender",
    "age",
    "accent",
    "description",
    "sample_audio",
)
# 查询值归一不了时**响亮失败**（不再静默回 `ok:true,total:0`）。
# 不列出全部 39 个标签（消息太长），给两个示例 + 词汇口径足够 agent 自纠。
UNSUPPORTED_VOICE_LANGUAGE_TEMPLATE: Final = (
    "unsupported voice language {language!r}: use one of the 39 catalog labels "
    "(e.g. 中文 / 英语) or an ISO code (e.g. zh-CN / en-US)"
)
UNSUPPORTED_VOICE_GENDER_TEMPLATE: Final = (
    "unsupported voice gender {gender!r}: use 女 / 男 (Female / Male)"
)


def _voice_item_failure(
    item: Mapping[str, Any], index: int, message: str, **extra: Any
) -> dict[str, Any]:
    """逐条失败体。

    键序：`index` →（有 `id` 才 `id`）→ `action` → `ok:false` → `error` → 额外键。
    """
    body: dict[str, Any] = {"index": index}
    item_id = _text(item.get("id"))
    if item_id is not None:
        body["id"] = item_id
    body["action"] = item.get("action")
    body["ok"] = False
    body["error"] = message
    body.update(extra)
    return body


def _with_canonical_fields(entry: Mapping[str, Any]) -> dict[str, Any]:
    """给每条结果补 `languageCanonical` / `genderCanonical`（缺失为 null）。

    Why 放在结果出账前统一补，而不是每个分支各写一遍：`search_catalog` 成功体自己
    带真实值，其余（clone / design / 逐条失败）走 `setdefault` 补 null——分支再多也
    不会漏一条。
    """
    enriched = dict(entry)
    enriched.setdefault("languageCanonical", None)
    enriched.setdefault("genderCanonical", None)
    return enriched


def _voice_prepare_response(
    results: Sequence[Mapping[str, Any]], *, catalog_size: int = 0
) -> Any:
    """批次总账 ＋ 逐条结果。

    顶层带一格 `catalogSize`（本次调用实际拉到的目录条目数；没跑
    `search_catalog` 的批次为 0）。其余键序不动，这一格排在最后。
    """
    failed = [entry for entry in results if not entry.get("ok")]
    return structured_result(
        {
            "ok": len(failed) == 0,
            "total": len(results),
            "successCount": len(results) - len(failed),
            "errorCount": len(failed),
            "results": list(results),
            "failed": failed,
            "catalogSize": catalog_size,
        }
    )


def _voice_prepare_input_error(message: str) -> Any:
    """整批都没跑起来那一支。

    ★ 回**裸消息**（无 `Error: ` 前缀）＋ 一份"空账本"的 `structuredContent`——
    `registry.plain_error_result` 只给文本那一半，所以这里手工拼（错误体也要带
    structuredContent，别少给）。
    """
    result = plain_error_result(message)
    result.structured_content = {
        "ok": False,
        "total": 0,
        "successCount": 0,
        "errorCount": 1,
        "results": [],
        "failed": [
            {
                "index": 0,
                "action": ACTION_SEARCH_CATALOG,
                "ok": False,
                "error": message,
                "languageCanonical": None,
                "genderCanonical": None,
            }
        ],
        "catalogSize": 0,
    }
    return result


def validate_voice_item(item: Mapping[str, Any], index: int) -> str | None:
    """三条按 action 的自检。"""
    action = item.get("action")
    if action == ACTION_SEARCH_CATALOG and not item.get("language"):
        return SEARCH_LANGUAGE_REQUIRED_TEMPLATE.format(index=index)
    if action == ACTION_CLONE and not item.get("audio_path"):
        return CLONE_AUDIO_REQUIRED_TEMPLATE.format(index=index)
    if action == ACTION_DESIGN and (
        not item.get("prompt") or not item.get("preview_text")
    ):
        return DESIGN_FIELDS_REQUIRED_TEMPLATE.format(index=index)
    return None


def public_voice(voice: Mapping[str, Any]) -> dict[str, Any]:
    """只出那八个键（其余全丢）。"""
    return {key: voice.get(key) for key in PUBLIC_VOICE_KEYS}


def filter_by_language(
    voices: Sequence[Mapping[str, Any]], language: str
) -> list[Mapping[str, Any]]:
    """按语言筛音色，两端先归一。

    直接做小写前缀比较会失配：本地轨回 `zh-CN`、查询侧写 `中文`，永远不命中。
    所以：

    1. 查询值与目录值都先经 `normalize_language` 折成中文标签再比；
    2. **任一侧归一不了**（云目录表外语种 / 直接调用传了表外查询）⇒ 退回
       `lower/startswith`，避免表外词汇回归成"一条都不剩"；
    3. 两侧都归一但不同 ⇒ 不匹配（不拿兜底去放宽已知语种）。

    ⚠️ 缺/非串 `language` 按"不匹配"处置并记 warning（一条脏音色条目不该把
    整次查询打成异常）。
    """
    requested = str(language)
    target = normalize_language(requested)
    kept: list[Mapping[str, Any]] = []
    for voice in voices:
        raw = voice.get("language")
        if not isinstance(raw, str):
            logger.warning("voice_prepare：音色条目缺 language，按不匹配跳过：%r", voice)
            continue
        voice_canonical = normalize_language(raw)
        if target is not None and voice_canonical is not None:
            if voice_canonical == target:
                kept.append(voice)
            continue
        if voice_canonical is None:
            # 单条归一失败不拖垮目录：raw 保留、按原词兜底，只记一条 warning。
            logger.warning(
                "voice_prepare：音色 %r 的 language=%r 归一不了，退回原词匹配（raw 保留）",
                voice.get("voice_id"),
                raw,
            )
        if raw.lower().startswith(requested.lower()):
            kept.append(voice)
    return kept


def matches_gender(voice_gender: Any, query_gender: str) -> bool:
    """按性别筛音色，两端先归一。

    `Female/女`、`Male/男` 折成同一侧再比；任一端归一不了（表外写法）退回
    "相等 / 任一方向前缀"。`Neutral` / `NotSet` 是已知的无性别值，不会命中任何一侧。
    """
    if not isinstance(voice_gender, str):
        return False
    requested = str(query_gender)
    voice_canonical = normalize_gender(voice_gender)
    query_canonical = normalize_gender(requested)
    if voice_canonical is not None and query_canonical is not None:
        return voice_canonical == query_canonical
    if voice_canonical is None and not is_known_gender(voice_gender):
        # 单条归一失败不拖垮目录：raw 保留、按原词兜底，只记一条 warning。
        logger.warning(
            "voice_prepare：音色 gender=%r 归一不了，退回原词匹配（raw 保留）",
            voice_gender,
        )
    left = voice_gender.lower()
    right = requested.lower()
    return left == right or left.startswith(right) or right.startswith(left)


class _VoiceListCache:
    """音色目录缓存：整批只拉一次。

    Why 不用 `functools.lru_cache`：它按参数缓存、跨调用常驻；这里要的是
    **单次工具调用**内的缓存，生命周期跟着一次调用走——一次调用一个实例。
    """

    def __init__(self, client: CanvasHttpClient) -> None:
        self._client = client
        self._voices: list[Mapping[str, Any]] | None = None

    async def get(self) -> list[Mapping[str, Any]]:
        """拉一次、之后复用。

        ⚠️ 拉失败（路由拒绝/连不上）**不吞**：它会从 `_voice_search_catalog` 里抛出去，
        `asyncio.gather` 随之整体失败。**逐条失败**那条路只覆盖"拉到了但是空的"
        （`VOICE_LIST_FAILED_MESSAGE` 就在那个分支上）。
        """
        if self._voices is None:
            voices = await self._client.list_voices()
            self._voices = [voice for voice in voices if isinstance(voice, Mapping)]
        return self._voices

    @property
    def catalog_size(self) -> int:
        """本次调用拉到的目录条目数（没拉过目录 ⇒ 0）。"""
        return len(self._voices) if self._voices is not None else 0


async def _voice_search_catalog(
    item: Mapping[str, Any], index: int, cache: _VoiceListCache
) -> Mapping[str, Any]:
    """`search_catalog` 那一支，查询值先归一。

    归一不了 ⇒ 该条 **`ok:false`**（响亮），不是静默 `total:0`。性别里的
    `Neutral` / `NotSet` 是已知的"没有性别偏好"⇒ 不做性别过滤，不报错。
    """
    voices = await cache.get()
    if not voices:
        return _voice_item_failure(item, index, VOICE_LIST_FAILED_MESSAGE)
    requested_language = item.get("language")
    canonical_language = normalize_language(requested_language)
    if canonical_language is None:
        return _voice_item_failure(
            item,
            index,
            UNSUPPORTED_VOICE_LANGUAGE_TEMPLATE.format(language=requested_language),
        )
    requested_gender = item.get("gender")
    canonical_gender: str | None = None
    if requested_gender:
        canonical_gender = normalize_gender(requested_gender)
        if canonical_gender is None and not is_known_gender(requested_gender):
            return _voice_item_failure(
                item,
                index,
                UNSUPPORTED_VOICE_GENDER_TEMPLATE.format(gender=requested_gender),
            )
    selected = filter_by_language(voices, str(requested_language))
    if canonical_gender is not None:
        selected = [
            voice
            for voice in selected
            if matches_gender(voice.get("gender"), canonical_gender)
        ]
    rows = [public_voice(voice) for voice in selected]
    body: dict[str, Any] = {"index": index}
    item_id = _text(item.get("id"))
    if item_id is not None:
        body["id"] = item_id
    body.update(
        {
            "action": ACTION_SEARCH_CATALOG,
            "ok": True,
            "total": len(rows),
            "voices": rows,
            "languageCanonical": canonical_language,
            "genderCanonical": canonical_gender,
        }
    )
    return body


async def _voice_clone(
    client: CanvasHttpClient, item: Mapping[str, Any], index: int
) -> Mapping[str, Any]:
    """`clone` 那一支——七个键的**条件落键**。"""
    body: dict[str, Any] = {"audio_path": item.get("audio_path")}
    for source, target in (
        ("prompt_audio_path", "prompt_audio_path"),
        ("prompt_text", "prompt_text"),
        ("demo_text", "demo_text"),
    ):
        value = item.get(source)
        if value:
            body[target] = value
    demo_text = item.get("demo_text")
    demo_model = item.get("demo_model")
    if demo_text:
        body["demo_model"] = demo_model or DEFAULT_DEMO_MODEL
    elif demo_model:
        body["demo_model"] = demo_model
    if item.get("need_noise_reduction"):
        body["need_noise_reduction"] = True
    if item.get("need_volume_normalization"):
        body["need_volume_normalization"] = True
    try:
        result = await client.clone_voice(body)
    except Exception as error:  # noqa: BLE001 —— 单条失败只记在该条，不拖垮整批
        return _voice_item_failure(
            item, index, f"{CLONE_ERROR_PREFIX}{_error_text(error)}"
        )
    sensitive = result.get("input_sensitive_type")
    if isinstance(sensitive, (int, float)) and not isinstance(sensitive, bool):
        if sensitive != 0:
            return _voice_item_failure(
                item,
                index,
                VOICE_RISK_TEMPLATE.format(type=int(sensitive)),
                voice_id=result.get("voice_id"),
                input_sensitive_type=sensitive,
            )
    response: dict[str, Any] = {"index": index}
    item_id = _text(item.get("id"))
    if item_id is not None:
        response["id"] = item_id
    response["action"] = ACTION_CLONE
    response["ok"] = True
    response["voice_id"] = result.get("voice_id")
    demo_audio = _text(result.get("demo_audio"))
    if demo_audio is not None:
        response["demo_audio"] = demo_audio
    if isinstance(sensitive, (int, float)) and not isinstance(sensitive, bool):
        response["input_sensitive_type"] = sensitive
    return response


async def _voice_design(
    client: CanvasHttpClient, item: Mapping[str, Any], index: int
) -> Mapping[str, Any]:
    """`design` 那一支。"""
    try:
        result = await client.design_voice(
            {"prompt": item.get("prompt"), "preview_text": item.get("preview_text")}
        )
    except Exception as error:  # noqa: BLE001
        return _voice_item_failure(
            item, index, f"{DESIGN_ERROR_PREFIX}{_error_text(error)}"
        )
    response: dict[str, Any] = {"index": index}
    item_id = _text(item.get("id"))
    if item_id is not None:
        response["id"] = item_id
    response.update(
        {
            "action": ACTION_DESIGN,
            "ok": True,
            "voice_id": result.get("voice_id"),
            "trial_audio_url": result.get("trial_audio_url"),
        }
    )
    return response


def _error_text(error: Exception) -> str:
    """把异常翻成错误文案里的 `msg`（路由错误带码，其余用 `str`）。"""
    describe = getattr(error, "describe", None)
    if callable(describe):
        return str(describe())
    return str(error)


async def voice_prepare(client: CanvasHttpClient, arguments: Mapping[str, Any]) -> Any:
    """`voice_prepare`：逐条自检 → 逐条执行 → 批次总账。

    各条并发跑（`asyncio.gather`）；**逐条失败被 catch 在条目里**，所以一条挂不会
    带走整批（`return_exceptions=False` 仍然安全：三个分支各自 try/catch）。
    """
    items = arguments.get("items")
    if not isinstance(items, list) or len(items) == 0:
        return _voice_prepare_input_error(ITEMS_REQUIRED_MESSAGE)
    validation_errors: dict[int, str] = {}
    for index, item in enumerate(items):
        entry = item if isinstance(item, Mapping) else {}
        problem = validate_voice_item(entry, index)
        if problem is not None:
            validation_errors[index] = problem
    if validation_errors:
        results = [
            _with_canonical_fields(
                _voice_item_failure(
                    item if isinstance(item, Mapping) else {},
                    index,
                    validation_errors.get(index, NOT_RUN_BECAUSE_BATCH_INVALID),
                )
            )
            for index, item in enumerate(items)
        ]
        return _voice_prepare_response(results)
    cache = _VoiceListCache(client)
    tasks = []
    for index, item in enumerate(items):
        entry = item if isinstance(item, Mapping) else {}
        if entry.get("action") == ACTION_SEARCH_CATALOG:
            tasks.append(_voice_search_catalog(entry, index, cache))
        elif entry.get("action") == ACTION_CLONE:
            tasks.append(_voice_clone(client, entry, index))
        else:
            tasks.append(_voice_design(client, entry, index))
    results = [
        _with_canonical_fields(entry)
        for entry in await asyncio.gather(*tasks)
    ]
    return _voice_prepare_response(results, catalog_size=cache.catalog_size)


# ── `subtitle_format`：无对应实现、不假装 ─────────────────────────

# 失败文案：`字幕格式化失败：<原因>`（"格式化这一步没建"）。
# **不补 `Error: ` 头**：改名后这串以中文起头（不再是 `Error `），所以这里用
# `plain_error_result`，不是 `error_result`。
SUBTITLE_FAIL_PREFIX: Final = "字幕格式化失败："
SUBTITLE_NOT_BUILT_REASON: Final = (
    "本仓尚未实现 v2 字幕样式系统：没有 SRT 解析器，没有 "
    "CJK/英文行折叠，没有样式解析，没有 ASS/VTT 写出，也没有随包 CJK "
    "字体。补齐它意味着实现字幕字体、CJK 行折叠、样式"
    "解析和 ASS/VTT 写出（约 750 行）。在那之前，本工具无法产出"
    "与文档默认值一致的文件（竖版 CJK<=10 / 横版 CJK<=12 / "
    "方版 CJK<=13，MarginV=H*10%，字号取自 H/24）——所以它宁可响亮报错，也不"
    "写出貌似相仿的产物。请直接用 media_transcribe 产出的 SRT，或经由 ffmpeg 工具"
    "用一条手写的 ffmpeg `subtitles=` 滤镜烧录。"
)


async def subtitle_format(client: CanvasHttpClient, arguments: Mapping[str, Any]) -> Any:
    """`subtitle_format`：**无对应实现**——回一条可读失败。

    本文件在 `tools` 的 `list` 里照发（名字 / 描述 / schema 原样注册），但执行面没有对应实现：
    理由写在模块 docstring 里。
    """
    del client, arguments  # 这条路不写任何字节
    logger.warning(
        "subtitle_format：本仓没有 v2 字幕样式系统，回可读失败"
    )
    return plain_error_result(f"{SUBTITLE_FAIL_PREFIX}{SUBTITLE_NOT_BUILT_REASON}")


# ── 注册 ────────────────────────────────────────────────────────────


def register_media_v2_tools(registry: ToolRegistry, client: CanvasHttpClient) -> None:
    """把类 5 的三件挂上（次序：media_transcribe → voice_prepare → subtitle_format）。"""
    handlers: tuple[tuple[str, dict[str, Any], Any], ...] = (
        ("media_transcribe", MEDIA_TRANSCRIBE_INPUT, media_transcribe),
        ("voice_prepare", VOICE_PREPARE_INPUT, voice_prepare),
        ("subtitle_format", SUBTITLE_FORMAT_INPUT, subtitle_format),
    )
    for name, schema, handler in handlers:
        registry.register(
            ToolSpec(name=name, description=DESCRIPTIONS[name], input_schema=schema),
            bind_client(client, handler),
        )


__all__ = [
    "media_transcribe",
    "register_media_v2_tools",
    "subtitle_format",
    "voice_prepare",
]
