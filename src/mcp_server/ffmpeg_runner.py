r"""`ffmpeg` 工具的本机执行体：在工具进程内跑命令，并设五道护栏。

## 为什么在工具进程里跑

本仓库 `ffmpeg` 分三层形态。第一层是固化通路：HTTP 路由承担拼装、嵌音、抽音，命令写死、
产出物进资产库；第二层是自由通路，即本 MCP 工具：args 由调用方自由拼、靠五道防护栏兜底；
第三层是引导层，把高频形态引回固化通路。本模块实现第二层：**不做 HTTP 版**；输出路径
由本模块拼好，产出物再交给**既有路由**——先入册（`/api/files/import-external`），再上画布（`/api/canvas/media-node`），不绕锁。

`audio_probe.py` 的 `ffprobe_executable` 用同一套做法：本包与画布路由面/运行时保持
零接触（`__init__.py` 的隔离约定；canvas 侧仅用 `value_semantics` 这类无状态叶模块），
因此"找到可执行文件并跑一次"在此有第二份实现（四档解析规则与
`canvas/ffmpeg_tools.py` 的 `configured_path` 相仿）。

## 五道护栏（挡什么、落在哪个函数）

| # | 防护栏 | 落点 |
|---|---|---|
| 1 | **输出路径由服务端拼** | 尾部若是一个"像输出路径"的参数就直接**丢弃**（`_strip_output_path_argument`）；扩展名从 `output_type` 与 `-c:a` 编码器推得（`resolve_output_ext`），容器装不下时**当场拒**并给出修复提示 |
| 2 | **禁 `-filter_complex`** | `check_ffmpeg_command` 负责：filter 脚本类选项整族拒绝；`-filter_complex=…` 这种**等号写法**也拒；视频拼装（`concat` 滤镜或 `concat:` 协议输入）同样拒 |
| 3 | **dry-run 探针** | 见到 `-f null` 就自动补尾 `-`，跑完把 stdout/stderr 合成 `probe`，不落任何文件 |
| 4 | **CJK 注入＋drawtext＋音轨检查** | 分别由 `inject_bundled_cjk_font`、`check_ffmpeg_drawtext`、`check_ffmpeg_audio_preserve` 承担 |
| 5 | **画布回写＋出处** | 入册、建节点与 `replace_node_id` 都在媒体编辑工具模块里完成（本模块只负责执行命令） |

★ 防护栏 1 故意宽容：尾参数里的输出路径统一剥掉而非报错——反正服务端会重拼。
这贴合**托管**取向；工具描述里「不要在 args 里放输出路径」只是劝导，并非闸。

## 事件循环规矩

`asyncio.create_subprocess_exec` ＋ `asyncio.wait_for` 是唯一执行方式（工程规范第 1 条）；
文件系统那几处（探 fontfile 存在、删残件）都是**同步小件**，由调用处用
`asyncio.to_thread` 包住（本模块函数自身保持纯执行）。
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Mapping, Sequence

from canvas.value_semantics import trim_text

# ── 可执行文件（三级兜底，与 `canvas/ffmpeg_tools.py` 的 `configured_path` 同形）─────

# 环境变量名与画布侧共用（`canvas/ffmpeg_tools.py` 的 `ENV_FFMPEG_PATH`）。
ENV_FFMPEG_PATH: Final = "FFMPEG_PATH"
VENDOR_SUBDIR: Final = Path("vendor") / "ffmpeg"
VENDOR_DIR: Final = Path(__file__).resolve().parents[2] / VENDOR_SUBDIR
FFMPEG_BASENAME: Final = "ffmpeg"
EXECUTABLE_SUFFIX: Final = ".exe" if sys.platform == "win32" else ""

# 超时：`STARDUST_FFMPEG_TIMEOUT_MS` > 0 才认，否则 300000。
ENV_FFMPEG_TIMEOUT_MS: Final = "STARDUST_FFMPEG_TIMEOUT_MS"
DEFAULT_FFMPEG_TIMEOUT_MS: Final = 300_000

# 合并进 `probe` 的那两格各自的上限（防一条探针把上下文塞满）。本模块补的。
PROBE_LIMIT_CHARS: Final = 200_000

# ── 容器/编码器表 ───────────────────────────────────────────────────

DEFAULT_OUTPUT_EXT: Final[Mapping[str, str]] = {
    "video": ".mp4",
    "audio": ".mp3",
    "image": ".png",
}

# 编码器 → `(首选扩展名, 装得下它的容器表)`
AUDIO_CODECS: Final[Mapping[str, tuple[str, frozenset[str]]]] = {
    "aac": (".m4a", frozenset({".m4a", ".mp4", ".mov", ".mkv", ".aac"})),
    "libfdk_aac": (".m4a", frozenset({".m4a", ".mp4", ".mov", ".mkv", ".aac"})),
    "alac": (".m4a", frozenset({".m4a", ".mov", ".mkv"})),
    "flac": (".flac", frozenset({".flac", ".mkv", ".ogg"})),
    "opus": (".opus", frozenset({".opus", ".ogg", ".mkv", ".webm"})),
    "libopus": (".opus", frozenset({".opus", ".ogg", ".mkv", ".webm"})),
    "vorbis": (".ogg", frozenset({".ogg", ".mkv", ".webm"})),
    "libvorbis": (".ogg", frozenset({".ogg", ".mkv", ".webm"})),
    "mp3": (".mp3", frozenset({".mp3", ".mp4", ".mov", ".mkv", ".avi"})),
    "libmp3lame": (".mp3", frozenset({".mp3", ".mp4", ".mov", ".mkv", ".avi"})),
    "libshine": (".mp3", frozenset({".mp3", ".mp4", ".mov", ".mkv", ".avi"})),
}
# 七个 PCM 变体共用同一组扩展名与容器。
_PCM_CODECS: Final = (
    "pcm_s16le",
    "pcm_s24le",
    "pcm_s32le",
    "pcm_f32le",
    "pcm_u8",
    "pcm_s16be",
    "pcm_s24be",
)
AUDIO_CODECS = {
    **AUDIO_CODECS,
    **{
        codec: (".wav", frozenset({".wav", ".mov", ".mkv", ".avi"}))
        for codec in _PCM_CODECS
    },
}

# 扩展名集合：**只用来认"尾参数像不像输出路径"**，值本身不用。
MIME_MAP_EXTENSIONS: Final[frozenset[str]] = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".bmp",
        ".mp3",
        ".wav",
        ".aac",
        ".flac",
        ".m4a",
        ".opus",
        ".ogg",
        ".mp4",
        ".mov",
        ".mkv",
        ".webm",
        ".avi",
        ".txt",
        ".json",
    }
)

# ── 护栏 2：过滤图那几张表 ──────────────────────────────────────────

FILTER_OPTIONS: Final[frozenset[str]] = frozenset(
    {"filter_complex", "lavfi", "vf", "af", "filter"}
)
FILTER_SCRIPT_OPTIONS: Final[frozenset[str]] = frozenset(
    {"filter_complex_script", "filter_script"}
)
# `MERGE_ERROR`：视频拼接被拒时给 agent 的文案（点名 `merge_videos` 这条路）。
MERGE_ERROR: Final = (
    "Video concatenation inside ffmpeg is rejected: Generic video concat is not allowed. "
    "Pass ordered video_paths to merge_videos instead; it checks that every audio stream "
    "spans its whole video timeline. A concat: protocol source is not how MP4 files join."
)

# ── 护栏 4：drawtext / 音轨那几张表 ────────────────────────────────

# CJK 码位（日文假名／扩展 A／基本区／谚文／兼容表意）。
CJK_TEXT_PATTERN: Final = re.compile(
    "[぀-ヿ㐀-䶿一-鿿가-힯豈-﫿]"
)
# 随包 CJK 字体路径的环境变量名。
ENV_BUNDLED_CJK_FONT_PATH: Final = "STARDUST_BUNDLED_CJK_FONT_PATH"
# `AUDIO_FILTER_TOKENS`：出现这些 = "**故意**在处理音频"。
AUDIO_FILTER_TOKENS: Final = (
    "amix",
    "sidechaincompress",
    "loudnorm",
    "volume",
    "afade",
    "atrim",
    "adelay",
    "compand",
    "afftdn",
)
# 坏换行转义：`\n` 会被逐层吃掉反斜杠、渲染成一个 `n`。
BROKEN_NEWLINE_ESCAPE_RE: Final = re.compile(r"\\+n")
# 嵌音形状的两条 `-map` 判据（视频在前、音频来自第二输入）。
MAP_VIDEO_THEN_AUDIO_RE: Final = re.compile(r"^0:v(?::0)?\??$")
MAP_AUDIO_SECOND_RE: Final = re.compile(r"^1:a(?::0)?\??$")
SECOND_INPUT_AUDIO_RE: Final = re.compile(r"\.(?:aac|flac|m4a|mp3|ogg|opus|wav)$", re.I)

# 失败文案：每一条都是给 agent 看的那一句。
CJK_FONT_UNAVAILABLE_MESSAGE: Final = (
    "CJK `drawtext` needs a renderable font, but the bundled Noto Sans CJK SC font is "
    "unavailable. Repair the app resources before rendering."
)
BROKEN_NEWLINE_MESSAGE: Final = (
    'ffmpeg `drawtext` cannot see real newlines: it renders `\\n` as a literal letter n, '
    "because every escaping layer (JSON, shell, filtergraph) eats the backslash. "
    "For multi-line overlays, either feed `textfile=` real newlines or stack several "
    "`drawtext` filters. Timed per-cue captions go through `subtitle_format`: feed its "
    '`absolute_path` to `-vf "subtitles=<absolute .ass>"`; `ass=<absolute .ass>` is equivalent.'
)
MISSING_FONTFILE_MESSAGE_TEMPLATE: Final = (
    "'{path}' is not there: the `fontfile` does not exist on disk, so ffmpeg has nothing "
    "to render with. An on-demand or absent font (macOS PingFang is one: it is downloaded "
    "lazily and stays missing until then) renders every glyph as tofu (□). When the "
    "`drawtext` overlay text is Chinese, Japanese, or Korean, drop the `font`/`fontfile` "
    "options and retry; the Desktop runtime then injects the font it bundles, Noto Sans "
    "CJK SC, instead. Or point `fontfile` at a path that is present on the rendering host."
)
AUDIO_PRESERVE_MESSAGE: Final = (
    "The command claims to preserve source audio, but the concat filter decodes and "
    "resamples the inputs and then maps the filtered audio. Clean generated clip audio "
    "can pick up hiss or noise that way. For plain ordered concatenation, use "
    "`merge_videos`: compatible streams are copied and audio is never re-encoded. If a "
    "black tail is required, keep the source audio copy and leave the video tail silent, "
    "or append a silence segment at the same sample rate before stream-copy "
    "muxing. "
    "Reach for generic `ffmpeg` audio filters only when replacement, mixing, "
    "normalization, or denoising is intended, and record that intent in the metadata."
)
AUDIO_REPLACEMENT_MUX_MESSAGE: Final = (
    "The audio-replacement mux must finalize the temporary canvas video in-place; retry "
    "setting replace_node_id to the node_id that generate_video returned. Only set "
    "preserve_source_canvas_node=true when the user explicitly asked to keep both versions."
)


class FfmpegError(RuntimeError):
    """执行失败。文案已是给 agent 看的那一句（调用方原样出网）。"""


@dataclass(frozen=True)
class GuardOutcome:
    """单道护栏的返回：`ok=False` 时，`error` 就是给 agent 的原文。"""

    ok: bool
    error: str | None = None
    args: tuple[str, ...] = ()


# ── 护栏 1：容器/编码器 ─────────────────────────────────────────────


def parse_ffmpeg_codecs(args: Sequence[str]) -> dict[str, str]:
    """把 `-c:a`／`-c:v` 一族读成音视频编码器名（小写）。"""
    codecs: dict[str, str] = {}
    for index in range(len(args) - 1):
        flag = args[index]
        value = args[index + 1]
        if flag in ("-c:a", "-codec:a", "-acodec"):
            codecs["audio"] = value.lower()
        elif flag in ("-c:v", "-codec:v", "-vcodec"):
            codecs["video"] = value.lower()
    return codecs


def resolve_output_ext(output_type: str, codecs: Mapping[str, str]) -> str:
    """推导容器扩展名；装不下时**当场拒**。

    返回扩展名；装不下则抛 `FfmpegError`（文案给出可用的修法）。
    """
    audio_codec = codecs.get("audio")
    info = AUDIO_CODECS.get(audio_codec) if audio_codec else None
    ext = DEFAULT_OUTPUT_EXT.get(output_type, ".bin")
    if output_type == "audio" and info is not None:
        ext = info[0]
    if info is not None and ext not in info[1]:
        raise FfmpegError(
            f'ffmpeg 编解码器/容器不兼容：容器 {ext} 装不下音频编码 '
            f'"{audio_codec}"。请用 output_type=audio（自动选 {info[0]}），或 '
            f"把音轨重新编码（例如 {ext} 容器用 -c:a aac）。"
        )
    return ext


def strip_output_path_argument(args: Sequence[str]) -> list[str]:
    """尾参数像输出路径就**丢掉**（输出路径由服务端拼）。

    判据：尾参数不属于任何 `-i` 的值、不以 `-` 起头、且扩展名落在 `MIME_MAP_EXTENSIONS` 里。
    """
    cleaned = list(args)
    input_value_indices = {
        index + 1 for index in range(len(cleaned)) if cleaned[index] == "-i"
    }
    if not cleaned:
        return cleaned
    last_index = len(cleaned) - 1
    if last_index in input_value_indices:
        return cleaned
    last = cleaned[last_index]
    if last.startswith("-"):
        return cleaned
    if _extension_of(last) in MIME_MAP_EXTENSIONS:
        return cleaned[:last_index]
    return cleaned


def _extension_of(value: str) -> str:
    """取最后一段后缀（没有点则回空串）。

    ⚠️ 只认**最后一段**：`a.b/c` 的后缀是 `""`（按最后一个路径分隔符切；
    与 `os.path.splitext` 同解）。
    """
    return os.path.splitext(value)[1].lower()


def strip_dash_y(args: Sequence[str]) -> list[str]:
    """去掉调用方传入的 `-y`：该标志由服务端统一补。"""
    return [arg for arg in args if arg != "-y"]


# ── 护栏 2：命令面 ──────────────────────────────────────────────────


def is_dry_run(args: Sequence[str]) -> bool:
    """`-f null` 相邻成对才算（保守地只认这一形态）。"""
    for index in range(len(args) - 1):
        if args[index] == "-f" and args[index + 1] == "null":
            return True
    return False


def input_count(args: Sequence[str]) -> int:
    """统计 `-i` 出现的次数。"""
    return sum(
        1 for index in range(len(args) - 1) if args[index] == "-i"
    )


def input_paths(args: Sequence[str]) -> list[str]:
    """按出现顺序收集 `-i` 后面的值。"""
    collected: list[str] = []
    for index in range(len(args) - 1):
        if args[index] == "-i" and isinstance(args[index + 1], str):
            collected.append(args[index + 1])
    return collected


def has_ffmpeg_option_pair(args: Sequence[str], option: str, value: str) -> bool:
    """判断相邻成对的 `-x value` 是否出现。"""
    return any(
        args[index] == option and args[index + 1] == value
        for index in range(len(args) - 1)
    )


def check_ffmpeg_command(args: Sequence[str], output_type: str = "video") -> GuardOutcome:
    """护栏 2 的总闸。"""
    graphs: list[str] = []
    dry_run = False
    concat_input = False
    concat_format = False
    index = 0
    while index < len(args):
        arg = args[index]
        if not arg.startswith("-"):
            index += 1
            continue
        equals = arg.find("=")
        option = arg if equals < 0 else arg[:equals]
        base_option = re.sub(r"^-[/]?", "", option).split(":")[0]
        is_filter_option = base_option in FILTER_OPTIONS
        if base_option in FILTER_SCRIPT_OPTIONS or (
            option.startswith("-/") and is_filter_option
        ):
            return GuardOutcome(
                ok=False,
                error=(
                    "File-based FFmpeg filter graphs are rejected: ffmpeg cannot validate "
                    "what they contain. Filters that are not merges go inline, as separate "
                    "argv entries; video combining belongs to merge_videos."
                ),
            )
        if is_filter_option:
            if equals >= 0:
                return GuardOutcome(
                    ok=False,
                    error=(
                        f'Invalid FFmpeg option syntax: pass "{option}" and its filter '
                        f'expression. Pass the option and its value as two separate argv '
                        f'entries, never as a single "{option}=..." token. For video merging use merge_videos.'
                    ),
                )
            index += 1
            graph = args[index] if index < len(args) else None
            if not graph or graph.startswith("-"):
                return GuardOutcome(
                    ok=False, error=f'Missing filter expression after "{option}".'
                )
            graphs.append(graph)
        elif arg == "-i":
            following = args[index + 1] if index + 1 < len(args) else ""
            concat_input = concat_input or concat_format or following.startswith("concat:")
            concat_format = False
            index += 1
        elif arg == "-f":
            index += 1
            fmt = args[index] if index < len(args) else ""
            dry_run = dry_run or fmt == "null"
            concat_format = fmt == "concat"
        index += 1
    if not dry_run and (
        any(_has_video_concat(graph) for graph in graphs)
        or (output_type == "video" and concat_input)
    ):
        return GuardOutcome(ok=False, error=MERGE_ERROR)
    return GuardOutcome(ok=True)


def _split_graph(value: str, separators: str, decode: bool = False) -> list[str]:
    """按分隔符切分，**引号与反斜杠都感知**。"""
    parts: list[str] = []
    token = ""
    quoted = False
    index = 0
    while index < len(value):
        char = value[index]
        if quoted:
            if char == "'":
                quoted = False
            if char != "'" or not decode:
                token += char
        elif char == "\\" and index + 1 < len(value):
            if not decode:
                token += char
            index += 1
            token += value[index]
        elif char == "'":
            quoted = True
            if not decode:
                token += char
        elif char in separators:
            parts.append(token)
            token = ""
        else:
            token += char
        index += 1
    parts.append(token)
    return parts


def _has_video_concat(graph: str) -> bool:
    """判断图里是否存在**在拼视频**的 `concat` 滤镜。"""
    for raw_filter in _split_graph(graph, ",;"):
        body = re.sub(r"^(?:\[[^\]]*\]\s*)+", "", trim_text(raw_filter))
        segments = _split_graph(body, "=")
        raw_name, *raw_options = segments
        name = trim_text(_split_graph(raw_name, "[", True)[0]).split("@")[0]
        if name != "concat":
            continue
        expression = _split_graph("=".join(raw_options), "[", True)[0]
        options = [trim_text(part) for part in _split_graph(expression, ":", True)]
        named_video = next(
            (part for part in reversed(options) if re.match(r"^v\s*=", part)), None
        )
        if named_video is not None:
            video = re.sub(r"^v\s*=\s*", "", named_video)
        elif len(options) > 1 and "=" not in options[1]:
            video = options[1]
        else:
            video = "1"
        if video == "":
            return True
        try:
            return float(video) != 0
        except ValueError:
            return True
    return False


# ── 护栏 4：CJK 注入 / drawtext / 音轨 ──────────────────────────────


def extract_option_values(filter_text: str, key: str) -> list[str]:
    """在滤镜串里按键取值（引号感知）。"""
    out: list[str] = []
    needle = f"{key}="
    index = filter_text.find(needle)
    while index != -1:
        cursor = index + len(needle)
        quote = filter_text[cursor] if cursor < len(filter_text) else ""
        if quote in ("'", '"'):
            cursor += 1
            value = ""
            while cursor < len(filter_text) and filter_text[cursor] != quote:
                if filter_text[cursor] == "\\" and cursor + 1 < len(filter_text):
                    value += filter_text[cursor : cursor + 2]
                    cursor += 2
                    continue
                value += filter_text[cursor]
                cursor += 1
            out.append(value)
        else:
            value = ""
            while cursor < len(filter_text):
                char = filter_text[cursor]
                if char == "\\" and cursor + 1 < len(filter_text):
                    value += filter_text[cursor : cursor + 2]
                    cursor += 2
                    continue
                if char in (":", ",", "]"):
                    break
                value += char
                cursor += 1
            out.append(value)
        index = filter_text.find(needle, cursor)
    return out


def unescape_filter_value(value: str) -> str:
    r"""`\x` → `x`（去掉一层反斜杠）。"""
    return re.sub(r"\\(.)", r"\1", value, flags=re.DOTALL)


def escape_filter_value(value: str) -> str:
    """对 `\\` `:` `'` 三个字符做转义。"""
    return value.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def _drawtext_ranges(filter_text: str) -> list[tuple[int, int]]:
    """给出每段 `drawtext=…` 的起止下标。"""
    ranges: list[tuple[int, int]] = []
    start = filter_text.find("drawtext=")
    while start != -1:
        end = start
        quote = ""
        while end < len(filter_text):
            char = filter_text[end]
            if char == "\\":
                end += 2
                continue
            if quote:
                if char == quote:
                    quote = ""
            elif char in ("'", '"'):
                quote = char
            elif char in (",", ";", "["):
                break
            end += 1
        ranges.append((start, end))
        start = filter_text.find("drawtext=", end)
    return ranges


def inject_bundled_cjk_font(
    args: Sequence[str],
    *,
    font_path: str | None = None,
    file_exists: Any = None,
) -> GuardOutcome:
    """CJK `drawtext` 且未给字体 ⇒ 补 `fontfile=`。

    `font_path` 默认读环境变量 `STARDUST_BUNDLED_CJK_FONT_PATH`。未配置就跳过注入；
    配了却指向不存在的文件 ⇒ 直接拒——"配置了却指空"比"没配置"更应当立刻报出来。
    """
    exists = file_exists if file_exists is not None else os.path.exists
    resolved_font = font_path if font_path is not None else os.environ.get(
        ENV_BUNDLED_CJK_FONT_PATH
    )
    output = list(args)
    for index, arg in enumerate(output):
        if "drawtext" not in arg:
            continue
        rewritten = arg
        for start, end in reversed(_drawtext_ranges(arg)):
            drawtext = arg[start:end]
            texts = extract_option_values(drawtext, "text")
            has_cjk = any(CJK_TEXT_PATTERN.search(text) for text in texts)
            has_font = any(
                trim_text(value) != ""
                for key in ("fontfile", "font")
                for value in extract_option_values(drawtext, key)
            )
            if not (has_cjk and not has_font):
                continue
            if not resolved_font:
                continue
            if not exists(resolved_font):
                return GuardOutcome(ok=False, error=CJK_FONT_UNAVAILABLE_MESSAGE)
            injected = drawtext.replace(
                "drawtext=",
                f"drawtext=fontfile='{escape_filter_value(resolved_font)}':",
                1,
            )
            rewritten = f"{rewritten[:start]}{injected}{rewritten[end:]}"
        output[index] = rewritten
    return GuardOutcome(ok=True, args=tuple(output))


def check_ffmpeg_drawtext(args: Sequence[str], *, file_exists: Any = None) -> GuardOutcome:
    """检查坏换行转义与指空的 `fontfile`。"""
    exists = file_exists if file_exists is not None else os.path.exists
    for arg in args:
        if not isinstance(arg, str) or arg == "":
            continue
        if "drawtext" in arg:
            texts = extract_option_values(arg, "text")
            if any(BROKEN_NEWLINE_ESCAPE_RE.search(text) for text in texts):
                return GuardOutcome(ok=False, error=BROKEN_NEWLINE_MESSAGE)
        for raw_font in extract_option_values(arg, "fontfile"):
            font_path = trim_text(unescape_filter_value(raw_font))
            if font_path == "":
                continue
            if not exists(font_path):
                return GuardOutcome(
                    ok=False,
                    error=MISSING_FONTFILE_MESSAGE_TEMPLATE.format(path=font_path),
                )
    return GuardOutcome(ok=True)


def metadata_text(metadata: Any) -> str:
    """把 `description` / `prompt` / `model` 三格拼起来。"""
    if not isinstance(metadata, Mapping):
        return ""
    return "\n".join(
        str(metadata[key])
        for key in ("description", "prompt", "model")
        if metadata.get(key)
    )


def declares_preserve_clip_audio(metadata: Any) -> bool:
    """四张正则任意一张命中即为真。"""
    text = metadata_text(metadata)
    if text == "":
        return False
    return bool(
        re.search(r"preserve(?:\s+(?:clip|original|native|source))?\s+audio", text, re.I)
        or re.search(r"copy(?:\s+(?:clip|original|native|source))?\s+audio", text, re.I)
        or re.search(r"保留[^。；;，,]{0,16}(?:clip|片段|视频|原生|原始)[^。；;，,]{0,16}音频", text)
        or re.search(r"原样保留[^。；;，,]{0,16}音频", text)
    )


def check_ffmpeg_audio_preserve(
    args: Sequence[str], metadata: Any, output_type: str = "video"
) -> GuardOutcome:
    """声称“保音轨”，却让 concat 重采样。

    入口先跑护栏 2（`check_ffmpeg_command`），随后是四条早退。
    """
    command = check_ffmpeg_command(args, output_type)
    if not command.ok:
        return command
    if is_dry_run(args):
        return GuardOutcome(ok=True)
    if input_count(args) < 2:
        return GuardOutcome(ok=True)
    if not declares_preserve_clip_audio(metadata):
        return GuardOutcome(ok=True)
    filters = [
        args[index + 1]
        for index in range(len(args) - 1)
        if args[index] in ("-filter_complex", "-vf", "-af")
    ]
    unsafe = next(
        (
            graph
            for graph in filters
            if re.search(r"concat\s*=\s*n\s*=\s*\d+[^;]*:a\s*=\s*1", graph)
            and re.search(r"\[\d+:a\][^;]*(?:aresample|aformat=)", graph)
            and not any(token in graph for token in AUDIO_FILTER_TOKENS)
        ),
        None,
    )
    if unsafe is None:
        return GuardOutcome(ok=True)
    if not _maps_filtered_audio(args):
        return GuardOutcome(ok=True)
    return GuardOutcome(ok=False, error=AUDIO_PRESERVE_MESSAGE)


def _maps_filtered_audio(args: Sequence[str]) -> bool:
    """`-map` 的值是否为 `[…a…]` 形状。"""
    for index in range(len(args) - 1):
        if args[index] != "-map":
            continue
        value = args[index + 1] if index + 1 < len(args) else ""
        if re.fullmatch(r"\[[^\]]*a[^\]]*\]", value):
            return True
    return False


def is_pure_audio_replacement_mux(args: Sequence[str], output_type: str) -> bool:
    """识别嵌音那种高频形状。"""
    paths = input_paths(args)
    map_values = [
        args[index + 1]
        for index in range(len(args) - 1)
        if args[index] == "-map" and isinstance(args[index + 1], str)
    ]
    maps_video_then_audio = any(
        MAP_VIDEO_THEN_AUDIO_RE.match(value) for value in map_values
    ) and any(MAP_AUDIO_SECOND_RE.match(value) for value in map_values)
    second_input_is_audio = bool(
        SECOND_INPUT_AUDIO_RE.search(paths[1] if len(paths) > 1 else "")
    )
    copies_video = (
        has_ffmpeg_option_pair(args, "-c:v", "copy")
        or has_ffmpeg_option_pair(args, "-codec:v", "copy")
        or has_ffmpeg_option_pair(args, "-vcodec", "copy")
    )
    return (
        output_type == "video"
        and len(paths) == 2
        and copies_video
        and (maps_video_then_audio or second_input_is_audio)
    )


# ── 可执行文件 ＋ 执行 ──────────────────────────────────────────────


# 三档都没有时给 agent 的那一句（不许回裸名让 spawn 去猜）。
FFMPEG_NOT_FOUND_TEMPLATE: Final = (
    "ffmpeg was not found. Any one of these fixes will do: (1) point {env_name} at a "
    "full path to the ffmpeg binary; (2) drop ffmpeg{suffix} into the bundled "
    "vendor/ffmpeg directory beside the application (searched: {searched}); (3) install "
    "ffmpeg so it is available on PATH."
)


def _executable_dir() -> Path:
    """本进程可执行文件所在目录（打包产物中 exe 旁边就是 `vendor/ffmpeg`）。"""
    return Path(sys.executable).resolve().parent


def bundled_dirs() -> tuple[Path, ...]:
    """随包那份 ffmpeg 可能出现的位置，按优先级排序。

    形态与 `canvas/ffmpeg_tools.py` 的 `bundled_dirs` 一致。本包**不 import** 画布
    路由面/运行时（`__init__.py` 的零接触隔离；canvas 侧只取 `value_semantics` 这类
    无状态叶模块），而 `ffmpeg_tools.py` 自带运行时状态——这段重复是有意为之。
    两份的顺序与落点须保持一致，否则会出现"网关找得到、MCP 工具找不到"。
    """
    module_dir = Path(__file__).resolve().parent
    candidates = (
        _executable_dir() / VENDOR_SUBDIR,
        VENDOR_DIR,
        module_dir.parent / VENDOR_SUBDIR,
    )
    return tuple(dict.fromkeys(candidates))


def bundled_path() -> str | None:
    """包内那份 ffmpeg（`bundled_dirs()` 的第一个命中）；没有则 `None`。"""
    for directory in bundled_dirs():
        candidate = directory / f"{FFMPEG_BASENAME}{EXECUTABLE_SUFFIX}"
        if candidate.is_file():
            return str(candidate)
    return None


def path_on_system() -> str | None:
    """在系统 PATH 上找 ffmpeg（第三档）；找不到返回 `None`。"""
    return shutil.which(FFMPEG_BASENAME)


def ffmpeg_executable() -> str:
    """按 env → 包内 vendor → 系统 PATH → 人话报错 四档解析 `ffmpeg`。

    这是用户拍板的形态（随包＋程序按索引找）。早先的写法最后一档只回裸名、让 spawn
    去 PATH 碰运气，碰不上就只剩 `FileNotFoundError`；现在的做法是**先解析再报错**，
    在错误里点名三条可行路径，agent 读到的是可直接照做的修复说明。
    """
    configured = os.environ.get(ENV_FFMPEG_PATH)
    if configured:
        return configured
    bundled = bundled_path()
    if bundled is not None:
        return bundled
    on_path = path_on_system()
    if on_path is not None:
        return on_path
    raise FfmpegError(
        FFMPEG_NOT_FOUND_TEMPLATE.format(
            env_name=ENV_FFMPEG_PATH,
            suffix=EXECUTABLE_SUFFIX,
            searched=", ".join(str(directory) for directory in bundled_dirs()),
        )
    )


def ffmpeg_timeout_ms() -> int:
    """超时读 `STARDUST_FFMPEG_TIMEOUT_MS`：正整数才采用，缺省 300000。

    解析不出整数（如 `abc`）或值 ≤ 0 都回默认——配了却没生效，与未设置同值。
    """
    raw = os.environ.get(ENV_FFMPEG_TIMEOUT_MS)
    if raw is None:
        return DEFAULT_FFMPEG_TIMEOUT_MS
    matched = re.match(r"^\s*([+-]?\d+)", raw)
    if matched is None:
        return DEFAULT_FFMPEG_TIMEOUT_MS
    value = int(matched.group(1))
    return value if value > 0 else DEFAULT_FFMPEG_TIMEOUT_MS


@dataclass(frozen=True)
class FfmpegRun:
    """一次执行的结果：`returncode` ＋ 两路输出。"""

    returncode: int
    stdout: str
    stderr: str

    def merged_output(self) -> str:
        """把两路输出合并（跳过空的那一路）。

        Why 先给 stderr：ffmpeg 的流信息和 `showinfo` 都写在 stderr，把它排在前面
        等于"最有用的内容最早出现"。
        """
        parts = [part for part in (self.stderr, self.stdout) if part]
        return "\n".join(parts)


async def run_ffmpeg(args: Sequence[str], *, timeout_ms: int | None = None) -> FfmpegRun:
    """跑一次 `ffmpeg`：异步子进程，带超时。

    四道防护（工程规范第 5/6/7 条）：空的 args 直接拒；解析不到可执行文件时给一句
    带安装/配置提示的可读错误；等待超时先 kill 再 `wait()`，不留僵尸进程；两路输出
    都按 `PROBE_LIMIT_CHARS` 截短——否则一条 `-f null` 的 `showinfo` 足以塞满上下文。
    """
    if not args:
        raise FfmpegError("ffmpeg requires at least one argv entry")
    # Why 挪线程：解析要探包内候选并扫 PATH（同步盘调用）；本函数在 MCP 工具
    # 的事件循环里被 await，慢盘会把整条循环卡住。
    executable = await asyncio.to_thread(ffmpeg_executable)
    limit = timeout_ms if timeout_ms is not None else ffmpeg_timeout_ms()
    try:
        process = await asyncio.create_subprocess_exec(
            executable,
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except (FileNotFoundError, OSError) as error:
        raise FfmpegError(
            f'未找到 ffmpeg："{executable}"。请安装 ffmpeg，或设置 FFMPEG_PATH '
            f"环境变量。（{error}）"
        ) from error
    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(
            process.communicate(), timeout=limit / 1000
        )
    except asyncio.TimeoutError as error:
        process.kill()
        # kill() 只发信号——不等它退出会留未回收的子进程（同 `audio_probe.py` 的 `probe_audio_metadata`）。
        await process.wait()
        raise FfmpegError(f"ffmpeg timed out after {limit}ms") from error
    return FfmpegRun(
        returncode=process.returncode if process.returncode is not None else -1,
        stdout=_truncate(stdout_bytes.decode("utf-8", errors="replace")),
        stderr=_truncate(stderr_bytes.decode("utf-8", errors="replace")),
    )


def _truncate(text: str) -> str:
    """超长输出截短（并**明说**截短——悄悄截短会让 agent 以为那就是全部）。"""
    if len(text) <= PROBE_LIMIT_CHARS:
        return text
    return text[:PROBE_LIMIT_CHARS] + f"\n… (truncated at {PROBE_LIMIT_CHARS} chars)"


def failed_message(detail: str) -> str:
    """失败文案的固定前缀：`ffmpeg failed: <msg>`。"""
    return f"ffmpeg failed: {trim_text(detail)}"


__all__ = [
    "AUDIO_CODECS",
    "AUDIO_FILTER_TOKENS",
    "AUDIO_PRESERVE_MESSAGE",
    "AUDIO_REPLACEMENT_MUX_MESSAGE",
    "CJK_TEXT_PATTERN",
    "DEFAULT_FFMPEG_TIMEOUT_MS",
    "DEFAULT_OUTPUT_EXT",
    "ENV_BUNDLED_CJK_FONT_PATH",
    "ENV_FFMPEG_PATH",
    "ENV_FFMPEG_TIMEOUT_MS",
    "FfmpegError",
    "FfmpegRun",
    "GuardOutcome",
    "MERGE_ERROR",
    "check_ffmpeg_audio_preserve",
    "check_ffmpeg_command",
    "check_ffmpeg_drawtext",
    "declares_preserve_clip_audio",
    "escape_filter_value",
    "extract_option_values",
    "failed_message",
    "ffmpeg_executable",
    "ffmpeg_timeout_ms",
    "has_ffmpeg_option_pair",
    "inject_bundled_cjk_font",
    "input_count",
    "input_paths",
    "is_dry_run",
    "is_pure_audio_replacement_mux",
    "metadata_text",
    "parse_ffmpeg_codecs",
    "resolve_output_ext",
    "run_ffmpeg",
    "strip_dash_y",
    "strip_output_path_argument",
    "unescape_filter_value",
]
