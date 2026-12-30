r"""类 5「媒体与语音编辑」的三件**编辑**工具 —— `ffmpeg` / `merge_videos` /
`image_remove_background`。

| 工具 | 打哪条路由（或自持） |
|---|---|
| `ffmpeg` | **本机执行**（`ffmpeg_runner.py`）＋ 产物走 `/api/files/import-external` 入册、`/api/canvas/media-node` 上画布 |
| `merge_videos` | `POST /api/edit/concatenate-videos`（`routers/media_edit.py` 的 `concatenate_videos_route`） |
| `image_remove_background` | `POST /api/edit/remove-background`（`routers/media_edit.py` 的 `remove_background_route`） |

## 三件的失败面（三件同型）

这三件**都是**失败捕获（异常／响应 `ok` 为假）之后回
`{"isError": true, "content": [{"type": "text", "text": "Error: …"}]}`——也就是本包的
`error_result`（带 `Error: ` 前缀）。护栏不过、命令跑挂、路由拒绝，
一律落 `error_result`，**不抛**（会话不断）。

★ 与生成族（类 4）不同：类 4 的失败体是**紧凑 JSON ＋ `isError`**，这三件是
**一句话 ＋ `isError`**——两族各有各的形状，别合并。

## `ffmpeg` 这一件：**自持**的那半与**走路由**的那半

ffmpeg 做成 MCP 工具、**不做 HTTP 版**，五道护栏齐全。所以：

- **跑**在本进程里（`ffmpeg_runner.run_ffmpeg`，三级兜底找可执行文件，同
  `audio_probe.py` 的做法）；
- **输出路径**由本包拼（护栏 1：`output_type` ＋ `-c:a` 推容器、装不下当场拒；
  尾参数像输出路径就丢掉）；
- **产物**仍走**既有路由**入册上画布（护栏 5 的一半）：`/api/files/import-external`
  → `/api/canvas/media-node`；`replace_node_id` 的"原位替换"落地为
  **建新节点 ＋ 删旧节点**（画布面没有真·节点替换口）。

### `ffmpeg` 的四处**刻意取舍**

| 处 | 做法 | 为什么 |
|---|---|---|
| 产物的落点 | 先写**临时目录**，再 `import-external` 落进工作区（那一步**拷贝**） | 本包拿不到"工作区根"（没有那条路由）；这条既有路由是记录口，拷进去的落点与文件名规则由 `canvas/vault.py` 的 `Vault.unique_path` 决定。**净效果**：工作区多一份已入册的产物 |
| `metadata`（出处） | **收下不生效**（记 warning） | `import-external` 的元数据是写死的 `{"model": ""}`（见 `canvas/files_import.py` 的 `_import_one_external` 的 `enroll_asset` 元数据参数），没有能带它的口 |
| `input_paths` / 派生边 | **不收集、不发送** | 本仓没有对应的依赖图记录口；`media-node` 的 `sourceNodeIds` 只吃**画布节点 id**，而这里手里是文件路径（发了也是错的边） |
| `replace_node_id` | 建新节点 ＋ `POST /api/canvas/nodes/delete` 删旧节点（节点 id 会变） | 画布面没有节点替换口；"只留成品一张卡"这个**用户可见目的**照旧达成。`preserve_source_canvas_node=true` 时**不删**（两张都留 = 该开关的本意），并记 warning 说明它盖过了替换请求 |

★ 上面那张表只讲 `ffmpeg` 这一件。同族另两件（`merge_videos` /
`image_remove_background`）的 `source_node_id` **照常发给路由**（那两条路由的请求体自己认它，
落点由服务层定）。

### dry-run 那一支的行为

`-f null` ⇒ 自动补尾 `-` ⇒ 跑完把 `stderr` 与 `stdout` 合并成 `probe` 出网
——**不产文件、不入册、不上画布**。合并后为空时回
`(ffmpeg produced no probe output)`。
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import tempfile
import uuid
from collections.abc import Mapping
from typing import Any, Final

from mcp_server.client import CanvasHttpClient
from mcp_server.errors import CanvasResponseShapeError
from mcp_server.ffmpeg_runner import (
    AUDIO_REPLACEMENT_MUX_MESSAGE,
    FfmpegError,
    check_ffmpeg_audio_preserve,
    check_ffmpeg_drawtext,
    failed_message,
    inject_bundled_cjk_font,
    is_dry_run,
    is_pure_audio_replacement_mux,
    parse_ffmpeg_codecs,
    resolve_output_ext,
    run_ffmpeg,
    strip_dash_y,
    strip_output_path_argument,
)
from mcp_server.descriptions import DESCRIPTIONS
from mcp_server.registry import ToolRegistry, ToolSpec, error_result, structured_result
from mcp_server.schemas import (
    FFMPEG_INPUT,
    IMAGE_REMOVE_BACKGROUND_INPUT,
    MERGE_VIDEOS_INPUT,
)
from mcp_server.tools.binding import bind_client

logger = logging.getLogger(__name__)

# ── `ffmpeg` 的常数 ─────────────────────────────────────────────────

# 探针两路都空时回的那句兜底。
NO_PROBE_OUTPUT_MESSAGE: Final = "(ffmpeg produced no probe output)"
# `-f null` 要求的尾位：null muxer 需要一枚结尾的 `-` 占位，缺了就自动补上。
NULL_MUXER_PLACEHOLDER: Final = "-"
# 服务端统一补的覆盖位（拼在输出路径之前，免交互确认覆盖）。
OVERWRITE_FLAG: Final = "-y"

# 文件名清洗：非法字符表 ＋ 长度上限 ＋ 空白折成 `-`。
UNSAFE_FILENAME_CHARS: Final = re.compile(r'[/\\:*?"<>|\0]')
MAX_FILENAME_LENGTH: Final = 60
# 无 `filename` 时用随机短名（长度见 `FILENAME_ID_LENGTH`）。
FILENAME_ID_LENGTH: Final = 12

# 临时落点目录前缀（**本包自定**：先落临时再入册——见模块头）。
TEMPFILE_PREFIX: Final = "stardust-ffmpeg-"

# `merge_videos` / `image_remove_background` 的出网键。
PATH_KEY: Final = "path"

# 三件共用的"没有 `ok` 就当成功"的判据：只有显式假值才算失败。
_OK_KEY: Final = "ok"
_ERROR_KEY: Final = "error"


def _text(value: Any) -> str | None:
    """非字符串当"没给"（只认字符串类型）。"""
    return value if isinstance(value, str) else None


def _argument_strings(arguments: Mapping[str, Any]) -> list[str]:
    """`args` 摊成一列串（schema 已限成 string[]；非串元素防御性丢掉）。

    Why 还要防一遍：schema 是**客户端**的说明书，服务端这道闸（`validation.py`）
    只保证"是数组且元素是串"——处理函数不该假设校验器永远跑在它前面。
    """
    raw = arguments.get("args")
    if not isinstance(raw, list):
        return []
    return [entry for entry in raw if isinstance(entry, str)]


def _path_from_route(body: Mapping[str, Any], context: str) -> str:
    """从路由回体里取 `path`（取不到 ⇒ `CanvasResponseShapeError`，不静默给空串）。

    ⚠️ 两条路由的失败体**也可能是 2xx**（`remove-background` 的 in-band 那一支）——
    所以先看 `ok`：显式为假时按失败抛（文案用体里的 `error`），把"路由说它失败了"
    这件事交给 `registry` 翻成 `Error: …`。
    """
    if body.get(_OK_KEY) is False:
        raise CanvasResponseShapeError(
            context=context,
            detail=_text(body.get(_ERROR_KEY)) or "the route reported ok=false",
        )
    path = body.get(PATH_KEY)
    if not isinstance(path, str) or path == "":
        raise CanvasResponseShapeError(
            context=context, detail="the route answered without a usable path"
        )
    return path


# ── `merge_videos` ──────────────────────────────────────────────────


def _merge_body(arguments: Mapping[str, Any]) -> dict[str, Any]:
    """六个入参 → `POST /api/edit/concatenate-videos` 的请求体（**键名与次序**固定如下）。

    键值缺席时**不写这个键**：路由的 DTO 闸对未知字段是 400，而"给了 `null`"与
    "没给"在它那里是两支（同 `canvas_write` 的处置）。
    """
    body: dict[str, Any] = {
        "video_paths": arguments.get("video_paths"),
        "filename": arguments.get("filename"),
    }
    for key in ("source_node_id", "scale_mode", "target_width", "target_height"):
        value = arguments.get(key)
        if value is not None:
            body[key] = value
    return body


async def merge_videos(client: CanvasHttpClient, arguments: Mapping[str, Any]) -> Any:
    """`merge_videos`：拼接 → `{path}`。

    这一跳**不做任何自检**（schema 管形状，路由管语义）：路由拒了就回
    `Error: <message> (code: …, status: …)`（本包的加码是那个 `code`）。
    """
    body = _merge_body(arguments)
    result = await client.concatenate_videos(body)
    return structured_result({PATH_KEY: _path_from_route(result, "concat videos")})


# ── `image_remove_background` ───────────────────────────────────────


async def image_remove_background(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> Any:
    """`image_remove_background`：抠图 → `{path}`（固定后端，没得选）。"""
    body: dict[str, Any] = {"image_path": arguments.get("image_path")}
    for key in ("source_node_id", "filename"):
        value = arguments.get(key)
        if value is not None:
            body[key] = value
    result = await client.remove_background(body)
    return structured_result({PATH_KEY: _path_from_route(result, "remove background")})


# ── `ffmpeg` ────────────────────────────────────────────────────────


def sanitize_filename(name: str) -> str:
    """文件名清洗：去非法字符 → 空白折 `-` → 截长度。

    五步的**次序**（先删字符、再把 `\\r\\n\\t` 折成空格、再 `\\s+`→`-`、
    再折叠重复横线、再去两端横线），最后截到 `MAX_FILENAME_LENGTH` 并再削一次尾 `-`。
    """
    sanitized = UNSAFE_FILENAME_CHARS.sub("", name)
    sanitized = re.sub(r"[\r\n\t]+", " ", sanitized)
    sanitized = re.sub(r"\s+", "-", sanitized)
    sanitized = re.sub(r"-{2,}", "-", sanitized)
    sanitized = re.sub(r"^-+|-+$", "", sanitized)
    if len(sanitized) > MAX_FILENAME_LENGTH:
        sanitized = re.sub(r"-+$", "", sanitized[:MAX_FILENAME_LENGTH])
    return sanitized


def output_basename(filename: Any) -> str:
    """`filename` → 落盘用的基名（空/非串 ⇒ 随机短名）。

    ★ 走**本包自己的** `sanitize_filename`——同样的
    五步，所以 `filename="../etc/passwd"` 这类输入会先被删掉分隔符再截断，
    **不会**把产物写出目录之外（防御性编程，工程规范第 5/6 条）。
    """
    resolved = sanitize_filename(filename) if isinstance(filename, str) else ""
    if resolved == "":
        return uuid.uuid4().hex[:FILENAME_ID_LENGTH]
    return resolved


def _new_output_path(basename: str, ext: str) -> tuple[str, str]:
    """临时落点，回 `(临时目录, 产物绝对路径)`。

    文件**名**就用 `basename`：`import-external` 是按**源文件基名**取工作区落点的
    （见 `canvas/files_import.py` 的 `_import_one_external` 的 `source_name`），所以临时件叫什么，
    工作区里就叫什么——这一步决定了 `{path}` 那一格长什么样。
    """
    directory = tempfile.mkdtemp(prefix=TEMPFILE_PREFIX)
    return directory, os.path.join(directory, f"{basename}{ext}")


def _remove_quietly(path: str) -> None:
    """删残件/中间件（删不掉只记 warning——不许让清理失败盖住真正的结果）。"""
    try:
        os.remove(path)
    except OSError as error:
        logger.warning("ffmpeg 产物清理失败（文件可能已被占用）：%s (%s)", path, error)


async def _drop_temp_output(directory: str, output_path: str) -> None:
    """清掉临时产物与它那个目录（在事件循环外跑）。"""
    await asyncio.to_thread(_remove_quietly, output_path)
    try:
        await asyncio.to_thread(os.rmdir, directory)
    except OSError as error:
        # 目录里还有别的（或本来就没了）：不是错，但要说一声（不静默）。
        logger.debug("ffmpeg 临时目录未删净：%s (%s)", directory, error)


async def _enroll_and_place(
    client: CanvasHttpClient,
    arguments: Mapping[str, Any],
    output_path: str,
) -> str:
    """护栏 5：把产物**入册**（`import-external`）再**上画布**（`media-node`）。

    回**工作区相对路径**。`replace_node_id` 那一半
    在调用方（它要知道结果之后才删旧节点）。

    ⚠️ 入册失败时**不删**那个临时产物（调用方的清理在入册**成功之后**才跑）：一次长转码
    的成果不该因为我们这半跳没接通就消失——错误文案里带着它的绝对路径，日志里也有。
    """
    imported = await client.import_external([output_path])
    rows = imported.get("imported")
    first = rows[0] if isinstance(rows, list) and rows else None
    relative = first.get(PATH_KEY) if isinstance(first, Mapping) else None
    if not isinstance(relative, str) or relative == "":
        detail = _first_import_error_text(imported) or "imported[] was empty"
        raise CanvasResponseShapeError(
            context="POST /api/files/import-external",
            detail=(
                f"{detail} — the ffmpeg output is still on disk at {output_path!r} "
                "(nothing was deleted)"
            ),
        )
    if _text(arguments.get("replace_node_id")) is not None:
        logger.warning(
            "ffmpeg：replace_node_id 收下——我方没有原位替换口，落地为「建新节点 + "
            "删旧节点」（节点 id 会变；取舍见本模块头的表）"
        )
    await client.write_media_node({"assetPath": relative})
    return relative


def _first_import_error_text(imported: Mapping[str, Any]) -> str | None:
    """`import-external` 体里第一条 `errors[].error`（没有回 `None`）。"""
    errors = imported.get("errors")
    if not isinstance(errors, list) or not errors:
        return None
    first = errors[0]
    if isinstance(first, Mapping):
        message = first.get(_ERROR_KEY)
        if isinstance(message, str) and message != "":
            return message
    return None


async def _drop_replaced_node(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> None:
    """`replace_node_id` 的"删旧节点"那一半（`preserve_source_canvas_node` 为真时不删）。"""
    replace_node_id = _text(arguments.get("replace_node_id"))
    if replace_node_id is None:
        return
    if arguments.get("preserve_source_canvas_node") is True:
        logger.warning(
            "ffmpeg：replace_node_id 与 preserve_source_canvas_node=true 同时给了——"
            "该开关的本意是**两张都留**（不删 %s）",
            replace_node_id,
        )
        return
    await client.delete_nodes([replace_node_id])


async def ffmpeg(client: CanvasHttpClient, arguments: Mapping[str, Any]) -> Any:
    """`ffmpeg`：五道护栏 → 本地跑 → 入册上画布。

    次序**固定**：CJK 注入 → drawtext 检查 → 音轨检查 →
    纯嵌音那一跳的拒绝 → 交给执行体 → 探针支 / 产物支。
    """
    raw_args = _argument_strings(arguments)
    output_type = _text(arguments.get("output_type")) or "video"
    metadata = arguments.get("metadata")

    # ① 护栏 4a：CJK 字体注入
    injected = inject_bundled_cjk_font(raw_args)
    if not injected.ok:
        return error_result(injected.error or "")
    guarded_args = list(injected.args)

    # ② 护栏 4b：drawtext（坏换行转义 / 指空的 fontfile）
    drawtext = check_ffmpeg_drawtext(guarded_args)
    if not drawtext.ok:
        return error_result(drawtext.error or "")

    # ③ 护栏 4c：音轨
    audio = check_ffmpeg_audio_preserve(guarded_args, metadata, output_type)
    if not audio.ok:
        return error_result(audio.error or "")

    # ④ 纯嵌音那一跳必须有"收尾对象"（否则回固定提示）
    if (
        is_pure_audio_replacement_mux(guarded_args, output_type)
        and _text(arguments.get("replace_node_id")) is None
        and arguments.get("preserve_source_canvas_node") is not True
    ):
        return error_result(AUDIO_REPLACEMENT_MUX_MESSAGE)

    cleaned = strip_dash_y(guarded_args)

    # ⑤ 护栏 3：dry-run 探针
    if is_dry_run(cleaned):
        probe_args = (
            cleaned
            if cleaned and cleaned[-1] == NULL_MUXER_PLACEHOLDER
            else [*cleaned, NULL_MUXER_PLACEHOLDER]
        )
        try:
            run = await run_ffmpeg(probe_args)
        except FfmpegError as error:
            return error_result(failed_message(str(error)))
        if run.returncode != 0:
            return error_result(failed_message(run.merged_output() or "non-zero exit"))
        merged = run.merged_output()
        return structured_result({"probe": merged if merged else NO_PROBE_OUTPUT_MESSAGE})

    # ⑥ 护栏 1：丢掉尾输出路径 → 推容器 → 拼输出路径
    cleaned = strip_output_path_argument(cleaned)
    try:
        extension = resolve_output_ext(output_type, parse_ffmpeg_codecs(cleaned))
    except FfmpegError as error:
        return error_result(str(error))

    basename = output_basename(arguments.get("filename"))
    directory, output_path = await asyncio.to_thread(
        _new_output_path, basename, extension
    )
    run = await run_ffmpeg([*cleaned, OVERWRITE_FLAG, output_path])
    if run.returncode != 0:
        await _drop_temp_output(directory, output_path)
        return error_result(failed_message(run.merged_output() or "non-zero exit"))
    if metadata is not None:
        # 记录在案：`metadata` 这一格本包没有能带它的口（模块头那张表）。
        logger.warning(
            "ffmpeg：metadata 收下但不生效——import-external 的 metadata 是写死的 "
            "{'model': ''}，本仓没有能带出处的登记口"
        )
    try:
        relative = await _enroll_and_place(client, arguments, output_path)
    except Exception:
        # 入册没接通：临时产物**留着**（异常文案/日志里带着它的路径，别让活白干）。
        logger.error("ffmpeg：产物入册失败，文件留在 %s", output_path, exc_info=True)
        raise
    await _drop_temp_output(directory, output_path)
    try:
        await _drop_replaced_node(client, arguments)
    except Exception as error:  # noqa: BLE001 —— 删旧节点失败不该抹掉"产物已入册"这件事
        logger.error("ffmpeg：删旧节点失败（产物已入册：%s）", relative, exc_info=True)
        return error_result(
            f"{PATH_KEY}={relative} 已入册并放到画布上，但替换 "
            f"replace_node_id 失败：{error}"
        )
    return structured_result({PATH_KEY: relative})


# ── 注册 ────────────────────────────────────────────────────────────


def register_media_edit_tools(
    registry: ToolRegistry, client: CanvasHttpClient
) -> None:
    """把类 5 的三件**编辑**工具挂上（次序：`ffmpeg` → `merge_videos` → `image_remove_background`）。"""
    handlers: tuple[tuple[str, dict[str, Any], Any], ...] = (
        ("ffmpeg", FFMPEG_INPUT, ffmpeg),
        ("merge_videos", MERGE_VIDEOS_INPUT, merge_videos),
        ("image_remove_background", IMAGE_REMOVE_BACKGROUND_INPUT, image_remove_background),
    )
    for name, schema, handler in handlers:
        registry.register(
            ToolSpec(name=name, description=DESCRIPTIONS[name], input_schema=schema),
            bind_client(client, handler),
        )


__all__ = [
    "ffmpeg",
    "image_remove_background",
    "merge_videos",
    "output_basename",
    "register_media_edit_tools",
    "sanitize_filename",
]
