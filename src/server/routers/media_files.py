r"""按路径读取工作区文件的只读服务。

| 路由 | 状态码 |
|---|---|
| `GET|HEAD /files/{*path}` | 200 / 400 / 404 |

路径先做百分号解码，再做越界判定。Starlette 在路由匹配前已经解码过一次，原始字节
可能已经丢失，所以本模块只从 `request.scope["raw_path"]` 取输入。解码失败回 400。

`safe_resolve` 先做词法越界判定，再做 `realpath` 包含判定，防止工作区里的目录联结
指向区外。第二层是本模块额外加的加固，代价是这类输入回 400。

成功响应按扩展名给 content-type，并带 `Accept-Ranges`、`Cache-Control`、
`Last-Modified`、`ETag`；文件不在或不是普通文件回 404 空体；越界回 400
`无效路径`；坏转义回 400 `Malformed URL encoding`。错误体按本仓约定带 code。

本模块只注册 GET/HEAD，不写工作区。路由由 `server/app.py` 接入；服务实例从
`app.state.canvas_service` 取，不在此另建 `Canvas`，避免第二个写者和两份缓存。
"""

import asyncio
import calendar
import logging
import os
import re
from email.utils import formatdate, parsedate_to_datetime
from pathlib import Path
from stat import S_ISREG

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.types import Receive, Scope, Send

from canvas.ffmpeg_tools import FfmpegNotFoundError, FfmpegNotConfiguredError
from canvas.files_read_service import is_image_file
from canvas.image_thumbnail_service import (
    get_image_thumbnail_service,
    parse_image_thumbnail_width,
    workspace_thumbnail_dir,
)
from canvas.service import Canvas
from canvas.thumbnail_service import (
    MIN_LOCAL_THUMBNAIL_WIDTH,
    THUMBNAIL_CONTENT_TYPE,
    ThumbnailBusyError,
    ThumbnailGenerationFailedError,
    ThumbnailWidthOutOfRangeError,
    get_thumbnail_service,
)

logger = logging.getLogger(__name__)

# ── 常量 ─────────────────────────────────────────────────────────────

# 路由前缀：文件服务不挂在 `api` 前缀下。
FILES_ROUTE_PREFIX = "/files/"

# 两句 message 原样照旧。客户端可能按它们做分支，
# 意译一句"意思差不多"的就断了那条链。
PATH_TRAVERSAL_MESSAGE = "无效路径"
MALFORMED_URL_ENCODING_MESSAGE = "Malformed URL encoding"

# 本边界补的两个码（错误体按本仓约定带 code，见模块 docstring）。
INVALID_PATH_CODE = "INVALID_PATH"
MALFORMED_URL_ENCODING_CODE = "MALFORMED_URL_ENCODING"

# 未显式指定 maxAge 时的缓存时长。Starlette 的 `FileResponse` **不写**这个头，
# 所以这一格由本模块补上。
CACHE_CONTROL_VALUE = "public, max-age=0"

# 仍未实现的查询参数。`w` 已实现（图片走 Pillow；非图片带 w 仍发原字节），
# 只有 `panorama_preview=clean` 未建。
UNSUPPORTED_PANORAMA_PARAM = "panorama_preview"
UNSUPPORTED_PANORAMA_CLEAN_VALUE = "clean"

# ── 条件请求与 Range ────────────────────────────────────────────────

# 412/416 的体：本仓库错误体约定是 `{code, message}`（与 400 两格同源），
# message 照旧现有文案，码是本边界新定的。
PRECONDITION_FAILED_CODE = "PRECONDITION_FAILED"
PRECONDITION_FAILED_MESSAGE = "前置条件失败"
RANGE_NOT_SATISFIABLE_CODE = "RANGE_NOT_SATISFIABLE"
RANGE_NOT_SATISFIABLE_MESSAGE = "Range Not Satisfiable"

# 412/416 最终 Content-Type（真 uvicorn + curl 已核对）。
JSON_ERROR_CONTENT_TYPE = "application/json; charset=utf-8"

# fresh 的请求 `Cache-Control` 压过判据：`no-cache` 词出现在
# 请求头里 → 命中的 INM/IMS 也按不新鲜处理。
_CACHE_CONTROL_NO_CACHE_REGEXP = re.compile(r"(?:^|,)\s*?no-cache\s*?(?:,|$)")

# send 的 Range 门禁：只认 `bytes=` 紧贴、可选前导空格——
# **大小写敏感**、非 bytes 单位不认、`bytes =0-1`（等号前空格）不认 → 全量 200。
_BYTES_RANGE_REGEXP = re.compile(r"^ *bytes=")

# `parseInt(s, 10)` 的语义：前导空白 → 可选符号 → 连续数字，其余截断；无数字 → 无匹配。
_JS_PARSE_INT_REGEXP = re.compile(r"\s*([+-]?)(\d+)")

# range-parser 的哨兵返回值：-2 格式坏（串里没有 `=`）；
# -1 无可满足段 → 416；否则段列表。send 把 If-Range 过期也置成 -2，
# 两者出口都是全量 200——值相同、来路不同，各立一名。
_RANGE_NO_EQUALS = -2
_RANGE_STALE = -2
_RANGE_UNSATISFIABLE = -1


class MalformedUrlEncodingError(Exception):
    """URL 转义坏掉 —— 与 `decodeURIComponent` 抛 `URIError` 同一处置。

    Why 不继承 `ValueError`：本模块另有一处**内部不一致**（`raw_path` 前缀对不上）
    确实抛 `ValueError`，而那个是"到不了的断言"，不是客户端错误。两者在测试里
    要能分开断言，继承关系会把它们混成一格。
    """


class PathTraversalError(Exception):
    """路径越界 —— 与 `safeResolve` 抛 `BadRequestError` 同一处置。"""


# ── 路径判据 ────────────────────────────────────────────────────────

_PERCENT = 0x25  # b"%"
_HEX_DIGITS = b"0123456789abcdefABCDEF"


def decode_files_path(raw_path: bytes) -> str:
    r"""`raw_path` → 工作区相对路径。与 `decodeURIComponent(req.path.replace(/^\/files\//, ""))` 同一处置。

    两处与"随手 `urllib.parse.unquote`"不同的地方，各自都对应一种真实输入：

    1. **坏转义要抛，不能原样留下**：`decodeURIComponent("%zz")` 抛 `URIError`。
       `unquote("%zz")` 一声不吭地回 `"%zz"` —— 那会让后续 `stat` 去查一个
       名叫 `%zz` 的文件，把 400 变成 404。
    2. **非法 UTF-8 序列也要抛**：`decodeURIComponent("%FF")` 抛；Python 的
       `bytes.decode("utf-8")` 严格模式同样抛 —— 但**必须**是严格模式，
       `errors="replace"` 会把 `%FF` 悄悄变成 `\ufffd`。

    Why 走字节而不是字符串：Node 的 `req.path` 是原始字节的 latin-1 字符串，
    `decodeURIComponent` 只认 `%XX`、其余字符原样保留。先在 **bytes** 上剥 `%XX`、
    最后整体做一次严格 UTF-8 解码，两者逐格同形。

    `raw_path` 不以 `/files/` 开头 → `ValueError`：这一格到不了（路由保证），
    到了就是内部不一致。**响亮地抛**，不猜。
    """
    if not isinstance(raw_path, bytes):
        raise ValueError(f"raw_path must be bytes, got {type(raw_path).__name__}")
    prefix = FILES_ROUTE_PREFIX.encode("ascii")
    if not raw_path.startswith(prefix):
        raise ValueError(
            f"raw_path {raw_path!r} does not start with {FILES_ROUTE_PREFIX!r}"
        )

    body = raw_path[len(prefix) :]
    decoded = bytearray()
    index = 0
    while index < len(body):
        byte = body[index]
        if byte != _PERCENT:
            decoded.append(byte)
            index += 1
            continue
        pair = body[index + 1 : index + 3]
        # `%` 后面必须跟**两个**十六进制位 —— 这是 `decodeURIComponent` 的 `URIError` 那一格。
        if len(pair) != 2 or pair[0] not in _HEX_DIGITS or pair[1] not in _HEX_DIGITS:
            raise MalformedUrlEncodingError(
                f"malformed percent-escape at offset {index} of {raw_path!r}"
            )
        decoded.append(int(pair.decode("ascii"), 16))
        index += 3

    try:
        return decoded.decode("utf-8")
    except UnicodeDecodeError as error:
        raise MalformedUrlEncodingError(
            f"percent-escapes are not valid UTF-8: {raw_path!r}"
        ) from error


def _relative_escapes(target: str, start: str) -> bool:
    """`target` 从 `start` 出发是否越界。

    本产品判据按**路径片段**走，两条任一命中即越界：

    1. 算出的相对路径**第一段是 `..`**（`../x`、`..` 本身）；
    2. 算出的相对路径**是绝对路径**（跨盘符时会出现，见下）。

    按片段判而不是按字符串前缀判：`..foo` 是一个**合法文件名**（工作区里真叫
    `..foo` 的文件必须取得到），字符串前缀 `startswith("..")` 会误伤它。

    ⚠️ **跨盘符要单独兜**：`os.path.relpath("C:\\x", "D:\\ws")` 抛 `ValueError`，
    没有这一兜，一个 `C:\\` 开头的输入会变成一次 **500**。处置：回 `True`（拒）。
    """
    try:
        relative = os.path.relpath(target, start)
    except ValueError:
        return True
    if os.path.isabs(relative):
        return True
    segments = Path(relative).parts
    return bool(segments) and segments[0] == os.pardir


def safe_resolve(base_dir: Path, relative_path: str) -> Path:
    """工作区相对路径 → 绝对路径；越界抛 `PathTraversalError`。（对应 `safeResolve`）

    两层：第一层是**词法层**——把 `base` 与 `rel` 拼成绝对路径并归一，再用
    `_relative_escapes` 判越界；越界即拒。

    `os.path.join(base, rel)` 对**绝对** `rel` 会丢掉 `base`（与 `path.resolve` 同），
    随后 `normpath` 归一（与 `path.resolve` 同）。所以 `C:\\Windows\\win.ini`、
    `/etc/passwd`、`..\\outside\\x` 三类都在第一层被拒。

    ## Why 第二层（`realpath`）——**本仓新增的一道**

    第一层是纯字符串/分量的。工作区里一个指向区外的目录联结，其词法路径
    完全合法，第一层判它"在里面"。核对（探针）：`mklink /J` 建出的联结
    `os.path.islink()` 回 **False**（所以"查 islink"这条路走不通），
    只有 `os.path.realpath()` 解得开。

    Why 两侧都 `realpath`：工作区**根自身**可能就在一个联结/符号链接之下
    （核对本仓库的 worktree 路径不是），只解一侧会把所有正常文件判成越界。
    """
    base = os.path.abspath(str(base_dir))
    resolved = os.path.normpath(os.path.join(base, relative_path))
    if _relative_escapes(resolved, base):
        raise PathTraversalError(relative_path)

    real_base = os.path.realpath(base)
    real_resolved = os.path.realpath(resolved)
    if _relative_escapes(real_resolved, real_base):
        raise PathTraversalError(relative_path)

    return Path(resolved)


# ── 路由 ────────────────────────────────────────────────────────────

router = APIRouter()


def _service(request: Request) -> Canvas:
    """这个 app 上那**唯一**一个画布服务（`workspace_dir` == 工作区根）。

    本仓库每条路由从 `app.state.canvas_service` 取服务——理由与 `generation.py`
    的同名助手一致。
    """
    return request.app.state.canvas_service


def _bad_request(code: str, message: str) -> JSONResponse:
    """400 的体：`{code, message}`（本边界约定，见模块 docstring）。"""
    return JSONResponse(status_code=400, content={"code": code, "message": message})


def _not_found() -> Response:
    """404 的体：**空**。

    Why 用裸 `Response` 而不是 `JSONResponse({"detail": ...})`：这一格
    一个字节都不发。补一个 `detail` 会造出一条客户端可以开始依赖的通道。
    """
    return Response(status_code=404)


def _stat_regular_file(resolved: Path) -> os.stat_result | None:
    """`stat` + `isFile()`。任何 `OSError` 都读作"不是文件"。

    Why 不区分"不存在"与"没权限"：两者收在同一格（404）。分成 403 会让
    "工作区里有没有这个文件"
    变成一次可探测的查询。

    Why 返回 stat 结果而不是布尔：ETag / Last-Modified / Content-Length 全都从
    它派生，再 stat 一次就多一次竞态窗口。

    Why 这个 stat 不能省：Starlette 的 `FileResponse` 在文件不存在时抛
    `RuntimeError`（真跑：`File at path … does not exist.`）→ **500**，
    而本接口的契约是 404。
    """
    try:
        stat_result = os.stat(resolved)
    except OSError:
        return None
    return stat_result if S_ISREG(stat_result.st_mode) else None


async def _serve_image_thumbnail(
    request: Request,
    source_path: str | Path,
    width: int,
    cache_dir: Path,
) -> Response | None:
    """尝试用 Pillow 出缩略图字节；`None` = 调用方发原图。

    Why 收在这里：四条读路由 + 资产中心两处共六处调用，缓存目录、失败回退、
    条件请求尾巴只能有一份判据。缩略图侧失败只记 warning（服务层已记），
    不把"取文件"路由变成 5xx。
    """
    try:
        thumb_path = await get_image_thumbnail_service(cache_dir).get(
            str(source_path), width
        )
    except Exception as error:  # noqa: BLE001 —— 缩略图侧失败一律回退原图
        logger.warning(
            "image thumbnail helper failed for %s: %s",
            source_path,
            error,
            exc_info=True,
        )
        return None
    if thumb_path is None:
        return None
    stat_result = await asyncio.to_thread(_stat_regular_file, thumb_path)
    if stat_result is None:
        # 到不了：刚生成/命中的文件。到了就是竞态（缓存被清）——按失败回退原图。
        logger.warning("image thumbnail vanished before serving: %s", thumb_path)
        return None
    return _serve_static_file(request, thumb_path, stat_result)


async def _serve_local_video_thumbnail(
    request: Request,
    workspace_dir: str | Path,
    source_path: str | Path,
    width: int,
) -> Response | None:
    """绝对路径视频抽帧（复用 `get_local_video_thumbnail`）；`None` = 发原图。

    Why 吞掉忙/失败/ffmpeg 没配：`/api/local-file` 与附件 blob 的主职责是发文件，
    缩略图生成失败不该把它们变成 5xx；真正的配置错误在 warning/error 里看得见。
    `ThumbnailWidthOutOfRangeError` 也归这一格：宽度闸 [16,2048] 是协调器的
    口径，路由层夹取后仍越界（例如 `w=1`）就发原图。
    """
    if width < MIN_LOCAL_THUMBNAIL_WIDTH:
        logger.warning(
            "video thumbnail width %s is below the local-thumbnail floor %s; "
            "serving the original file",
            width,
            MIN_LOCAL_THUMBNAIL_WIDTH,
        )
        return None
    try:
        thumb_path = await get_thumbnail_service(
            Path(str(workspace_dir))
        ).get_local_video_thumbnail(str(source_path), width)
    except (
        ThumbnailBusyError,
        ThumbnailWidthOutOfRangeError,
        ThumbnailGenerationFailedError,
        FfmpegNotConfiguredError,
        FfmpegNotFoundError,
    ) as error:
        logger.warning(
            "video thumbnail generation failed for %s: %s", source_path, error
        )
        return None
    except Exception as error:  # noqa: BLE001 —— 同上：读文件路由不回退成 5xx
        logger.warning(
            "unexpected video thumbnail failure for %s: %s",
            source_path,
            error,
            exc_info=True,
        )
        return None
    stat_result = await asyncio.to_thread(_stat_regular_file, thumb_path)
    if stat_result is None:
        logger.warning("video thumbnail vanished before serving: %s", thumb_path)
        return None
    response = _serve_static_file(request, thumb_path, stat_result)
    if response.status_code != 304:
        response.headers["content-type"] = THUMBNAIL_CONTENT_TYPE
    return response


def _warn_unsupported_query(request: Request) -> None:
    """`panorama_preview=clean` 在本仓不改变行为 —— **记 warning**，不静默。

    Why 不再对 `w` 记：`w` 已实现（图片 Pillow；`/api/local-file` 的视频走 ffmpeg），
    且本路由的 `maybeSendThumbnail` 只认图片——非图片带 `w` 本就照发原字节。
    """
    if (
        request.query_params.get(UNSUPPORTED_PANORAMA_PARAM)
        == UNSUPPORTED_PANORAMA_CLEAN_VALUE
    ):
        logger.warning(
            "panorama clean preview is not implemented; serving the original file "
            "(requested %s=%s)",
            UNSUPPORTED_PANORAMA_PARAM,
            UNSUPPORTED_PANORAMA_CLEAN_VALUE,
        )


# ── 条件请求判据（send / fresh / etag / range-parser 的逐行等价实现）────────


def _build_weak_etag(stat_result: os.stat_result) -> str:
    """ETag：etag `stattag`+ 弱前缀。

    形状 `W/"<size16>-<mtime16>"`：size 与 mtime **毫秒** 各转 16 进制、小写、无补零。
    JS 的 `stat.mtime` 是毫秒 Date；Python `st_mtime` 是秒浮点 → 乘 1000 取整
    （int 截断，与 JS 的 Date 毫秒截断同向）。
    """
    size_hex = format(stat_result.st_size, "x")
    mtime_millis_hex = format(int(stat_result.st_mtime * 1000), "x")
    return f'W/"{size_hex}-{mtime_millis_hex}"'


def _parse_http_date(value: str | None) -> int | None:
    """JS `Date.parse` 的收窄等价实现：认 RFC 5322 / 850 / asctime 三种 HTTP 日期格式。

    返回 UTC 秒（只用于比较，量纲不影响大小关系）；解析失败 → None（与 JS NaN 同一处置）。

    收窄代价（已记录）：ISO-8601 等格式的输入本仓读作 NaN
    （IUS → 跳过不判 412；IMS/If-Range → 恒不新鲜/过期）。
    """
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if parsed is None:
        return None
    return calendar.timegm(parsed.utctimetuple())


def _parse_token_list(text: str, *, skip_empty: bool) -> list[str]:
    """空格/逗号切词。两处旧行为只有一处不同：send 的版本**跳过空 token**，
    fresh 的版本**保留**。

    `If-Match` 走 send 版、`If-None-Match` 走 fresh 版——两种切法各自保留。
    ⚠️ 核对这面旗在本流程**不可观测**：空 token 对任何 etag 都弱比较失配，
    `every([])` 与 `every(全失配)` 同真、INM 空列表两种切法都不命中。留着只为
    保持两种切法的既有形状，不是行为开关（改动它不会让任何用例变红——如实记下）。

    空格只在 token 为空时前移起点（跳过前导空格）；token 中途的空格算 token 的一部分
    。
    """
    tokens: list[str] = []
    start = 0
    end = 0
    for index, char in enumerate(text):
        if char == " ":
            if start == end:
                start = end = index + 1
        elif char == ",":
            if not skip_empty or start != end:
                tokens.append(text[start:end])
            start = end = index + 1
        else:
            end = index + 1
    if not skip_empty or start != end:
        tokens.append(text[start:end])
    return tokens


def _weak_etag_match(candidate: str, etag: str) -> bool:
    """弱比较三向：`W/` 允许出现在任一侧。"""
    return candidate == etag or candidate == "W/" + etag or "W/" + candidate == etag


def _is_precondition_failure(
    if_match: str | None,
    if_unmodified_since: str | None,
    etag: str,
    last_modified: str,
) -> bool:
    """`isPreconditionFailure` 的等价实现。

    - 有 `If-Match`：`*` 恒过；否则**每个候选都弱比较失配**才败（`every`）。
      空列表陷阱：`If-Match: ","` 在 send 版 parseTokenList 下切出空表，
      JS `every()` 空真 → **412**（已核对）。
    - 无 `If-Match` 但 `If-Unmodified-Since` 可解析：LM 缺失或 LM > IUS → 412。
      IUS 解析失败（NaN）→ 跳过，不判 412。
    """
    if if_match:
        if not etag:
            return True
        if if_match == "*":
            return False
        candidates = _parse_token_list(if_match, skip_empty=True)
        return all(not _weak_etag_match(candidate, etag) for candidate in candidates)
    unmodified_since = _parse_http_date(if_unmodified_since)
    if unmodified_since is not None:
        last_modified_at = _parse_http_date(last_modified)
        if last_modified_at is None or last_modified_at > unmodified_since:
            return True
    return False


def _is_fresh(
    if_none_match: str | None,
    if_modified_since: str | None,
    request_cache_control: str | None,
    etag: str,
    last_modified: str,
) -> bool:
    """fresh 全文的等价实现。

    - 两个头都没有 → 不新鲜。
    - 请求带 `no-cache`→ **压过命中的 INM/IMS**，恒不新鲜。
    - INM 优先于 IMS：INM 存在就只看 INM。
    - `*` 必须**整串严格等于**；弱比较三向；不命中 → 立即不新鲜。
    - IMS：LM <= IMS（秒级比较）；IMS 解析失败（NaN）→ 恒不新鲜。
    """
    if not if_modified_since and not if_none_match:
        return False
    if request_cache_control and _CACHE_CONTROL_NO_CACHE_REGEXP.search(
        request_cache_control
    ):
        return False
    if if_none_match:
        if if_none_match == "*":
            return True
        if not etag:
            return False
        for candidate in _parse_token_list(if_none_match, skip_empty=False):
            if _weak_etag_match(candidate, etag):
                return True
        return False
    if if_modified_since:
        last_modified_at = _parse_http_date(last_modified)
        modified_since_at = _parse_http_date(if_modified_since)
        if (
            last_modified_at is None
            or modified_since_at is None
            or not (last_modified_at <= modified_since_at)
        ):
            return False
    return True


def _is_range_fresh(if_range: str | None, etag: str, last_modified: str) -> bool:
    """send `isRangeFresh`的等价实现。

    - 无 If-Range → 恒新鲜。
    - 值含 `"` → ETag 路径：**子串匹配**（`indexOf`，不是等值！`W/"a-…"` 里的
      强形式 `"a-…"` 也算新鲜）。
    - 否则日期路径：`Date.parse(LM) <= Date.parse(If-Range)`；任一解析失败（NaN）→ 过期。
    """
    if not if_range:
        return True
    if '"' in if_range:
        return bool(etag and etag in if_range)
    last_modified_at = _parse_http_date(last_modified)
    if_range_at = _parse_http_date(if_range)
    return bool(
        last_modified_at is not None
        and if_range_at is not None
        and last_modified_at <= if_range_at
    )


def _parse_js_int(text: str) -> int | None:
    """`parseInt(s, 10)` 的语义：前导空白 → 可选符号 → 连续数字，其余截断；
    无数字 → None（NaN）。

    Why 不直接用 int()：range-parser 靠 parseInt 的截断语义分格（`3abc`→3、`0x10`→0、
    `3.5`→3），int() 对这些输入抛 ValueError，会把 206 变成 416。
    """
    match = _JS_PARSE_INT_REGEXP.match(text)
    if match is None:
        return None
    magnitude = int(match.group(2))
    return -magnitude if match.group(1) == "-" else magnitude


def _combine_ranges(ranges: list[dict[str, int]]) -> list[dict[str, int]]:
    """range-parser `combineRanges`的等价实现：按起点排、相邻/重叠合并、
    再按原下标排回，去掉下标。"""
    ordered = [
        {"start": r["start"], "end": r["end"], "index": index}
        for index, r in enumerate(ranges)
    ]
    ordered.sort(key=lambda r: r["start"])
    merged_end_index = 0
    for index in range(1, len(ordered)):
        if ordered[index]["start"] > ordered[merged_end_index]["end"] + 1:
            merged_end_index += 1
            ordered[merged_end_index] = ordered[index]
        elif ordered[index]["end"] > ordered[merged_end_index]["end"]:
            ordered[merged_end_index]["end"] = ordered[index]["end"]
            ordered[merged_end_index]["index"] = min(
                ordered[merged_end_index]["index"], ordered[index]["index"]
            )
    del ordered[merged_end_index + 1 :]
    ordered.sort(key=lambda r: r["index"])
    return [{"start": r["start"], "end": r["end"]} for r in ordered]


def _parse_byte_range(size: int, header: str) -> int | list[dict[str, int]]:
    """range-parser的等价实现，含 combine。

    - 串里没有 `=` → `_RANGE_NO_EQUALS`（-2）——此路由不可达：门禁正则
      保证有 `bytes=`，留哨兵只为保持分格表完整。
    - 没有可用段（start>end、start<0、非数字、start 越界）→ `_RANGE_UNSATISFIABLE`
      （-1）→ 416。
    - combine 把相邻/重叠段合并；合并后仍多段 → 列表长度 > 1 → 全量 200。
    """
    equals_index = header.find("=")
    if equals_index == -1:
        return _RANGE_NO_EQUALS
    ranges: list[dict[str, int]] = []
    for part in header[equals_index + 1 :].split(","):
        pieces = part.split("-")
        start = _parse_js_int(pieces[0])
        end = _parse_js_int(pieces[1]) if len(pieces) > 1 else None
        if start is None:
            # `-suffix`：isNaN(start) → start = size - end；end 同样 NaN 时 start 仍是 NaN
            start = None if end is None else size - end
            end = size - 1
        elif end is None:
            end = size - 1
        if end > size - 1:
            end = size - 1
        if start is None or start > end or start < 0:
            continue
        ranges.append({"start": start, "end": end})
    if len(ranges) == 0:
        return _RANGE_UNSATISFIABLE
    return _combine_ranges(ranges)


# ── 出网响应 ──────────────────────────────────────────────────────────


def _cache_headers(
    etag: str,
    last_modified: str,
    *,
    content_type: str | None = None,
    content_range: str | None = None,
) -> dict[str, str]:
    """setHeader已设、上游错误链不清掉的那组头——304/412/416 全带。"""
    headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": CACHE_CONTROL_VALUE,
        "ETag": etag,
        "Last-Modified": last_modified,
    }
    if content_type is not None:
        headers["Content-Type"] = content_type
    if content_range is not None:
        headers["Content-Range"] = content_range
    return headers


def _not_modified_response(etag: str, last_modified: str) -> Response:
    """304：`notModified`——只留 setHeader 那四个头，Content-* 全摘，
    `res.statusCode = 304; res.end()`，空体。"""
    return Response(status_code=304, headers=_cache_headers(etag, last_modified))


class _HeadSuppressedJsonResponse(JSONResponse):
    """412/416 的 HEAD 版：头与 GET 完全一致（含 Content-Length），体恒空。

    Why 要单列：Node http 层对 HEAD 一律不送体；starlette 的裸
    `Response.__call__` 不管方法，会照发 JSON 体。FileResponse 自己处理了 HEAD
    （responses.py:343），这里给 JSON 族补同一刀。
    """

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"].upper() == "HEAD":
            await send(
                {
                    "type": "http.response.start",
                    "status": self.status_code,
                    "headers": self.raw_headers,
                }
            )
            await send({"type": "http.response.body", "body": b"", "more_body": False})
            return
        await super().__call__(scope, receive, send)


def _precondition_failed_response(etag: str, last_modified: str) -> JSONResponse:
    """412：返回 JSON 错误体 + `application/json; charset=utf-8` + 四个缓存头（已核对）。"""
    return _HeadSuppressedJsonResponse(
        status_code=412,
        content={
            "code": PRECONDITION_FAILED_CODE,
            "message": PRECONDITION_FAILED_MESSAGE,
        },
        headers=_cache_headers(etag, last_modified, content_type=JSON_ERROR_CONTENT_TYPE),
    )


def _range_not_satisfiable_response(
    size: int, etag: str, last_modified: str
) -> JSONResponse:
    """416：`Content-Range: bytes */size` 先 set 在 res 上，走 412 同一条
    上游错误链——JSON 体 + 五个头（四个缓存头 + Content-Range）。
    """
    return _HeadSuppressedJsonResponse(
        status_code=416,
        content={
            "code": RANGE_NOT_SATISFIABLE_CODE,
            "message": RANGE_NOT_SATISFIABLE_MESSAGE,
        },
        headers=_cache_headers(
            etag,
            last_modified,
            content_type=JSON_ERROR_CONTENT_TYPE,
            content_range=f"bytes */{size}",
        ),
    )


# Why GET/HEAD 拆成两个装饰器而不是 `api_route(methods=["GET", "HEAD"])`：
# FastAPI 的 `generate_unique_id` 取 `route.methods[0]`（fastapi/utils.py:99），
# 多方法路由会生成两个同 operation_id 的操作 → openapi() 打 Duplicate Operation ID
# warning。拆开则 GET（在 schema，与原来一致）与 HEAD（OpenAPI 3.0 没有 HEAD，
# 按 FastAPI 自身约定不进 schema）各得各的 id。
@router.get("/files/{requested_path:path}")
@router.head("/files/{requested_path:path}", include_in_schema=False)
async def serve_workspace_file(request: Request) -> Response:
    r"""`GET|HEAD /files/{*path}` → 工作区里的那个文件的字节。

    ⚠️ **路径参数 `requested_path` 故意不进签名**：它已经被 Starlette 解码过一遍，
    信息丢过（见模块 docstring 那张真跑表），所以判据只认 `request.scope["raw_path"]`。
    声明一个用不到的参数比不声明更容易误导下一个读代码的人。FastAPI 允许路径参数
    不出现在签名里（真跑：`/files/a.png` 200）。

    ⚠️ **HEAD 是既有行为的一部分**：路由族有 HEAD→GET 回退
    让同一处理链服务 HEAD（头与 GET 一致、体恒空），所以本路由显式 `methods=["GET",
    "HEAD"]`——原来的只认 GET 回 405，是没记录的差异（条件请求语义包已修）。
    """
    try:
        relative_path = decode_files_path(request.scope["raw_path"])
    except MalformedUrlEncodingError:
        logger.warning("malformed url encoding rejected on /files route")
        return _bad_request(MALFORMED_URL_ENCODING_CODE, MALFORMED_URL_ENCODING_MESSAGE)

    try:
        resolved = safe_resolve(_service(request).workspace_dir, relative_path)
    except PathTraversalError:
        # Why 记 warning：这是一次**被拒的攻击面**，不是普通 404。日志里看不见它，
        # 就没人知道有人在扫这个口子。
        logger.warning("path traversal rejected: %r", relative_path)
        return _bad_request(INVALID_PATH_CODE, PATH_TRAVERSAL_MESSAGE)

    # Why 挪线程：`stat` 是同步盘调用（网络盘可能几十毫秒）；本路由是 async，
    # 直跑会把整个事件循环卡住。
    stat_result = await asyncio.to_thread(_stat_regular_file, resolved)
    if stat_result is None:
        return _not_found()

    # Why 懒 import：`files_read` 在模块顶层 import 本文件的助手，顶层互相 import
    # 会成环；`_query_value` 只在请求期需要，函数内取一次即可。
    from server.routers.files_read import _query_value

    width = parse_image_thumbnail_width(_query_value(request, "w"))
    if width is not None and is_image_file(str(resolved)):
        # `maybeSendThumbnail` 只认图片；视频/音频带 w 照发原字节。
        response = await _serve_image_thumbnail(
            request,
            resolved,
            width,
            workspace_thumbnail_dir(_service(request).workspace_dir),
        )
        if response is not None:
            return response

    _warn_unsupported_query(request)
    return _serve_static_file(request, resolved, stat_result)


# ── 同名请求头的合并 ────────────────────────────────────────────────
# 同名请求头按名字分档：
#   ① `set-cookie`           → 数组（保持多条）；
#   ② `cookie`               → `"; "` 拼；
#   ③ 下面那张 18 个名字的表  → **第一条胜出、其余丢弃**；
#   ④ 其余（含 `range` / `if-range` / `if-match` / `if-none-match` / `cache-control`
#      以及一切未知头）       → `", "` 拼成一条。
# Why 必须逐名分档、不许"一律 `, ` 拼"：`if-modified-since` 与 `if-unmodified-since`
# 就在 ③ 里——一律并会把这两格**反向**推偏。
DUPLICATE_HEADER_VALUE_SEPARATOR = b", "
COOKIE_HEADER_VALUE_SEPARATOR = b"; "
COOKIE_HEADER_NAME = b"cookie"
SET_COOKIE_HEADER_NAME = b"set-cookie"

# ③ 那张表 = `matchKnownFields` 里**不带 `\u0000` / `\u0001` / `\u0002` 前缀**的名字
# （共 18 个；名字匹配不分大小写，我们手上的 scope 头已被 Starlette 小写化）。
FIRST_INSTANCE_WINS_HEADER_NAMES = frozenset(
    {
        b"age",
        b"authorization",
        b"content-length",
        b"content-type",
        b"etag",
        b"expires",
        b"from",
        b"host",
        b"if-modified-since",
        b"if-unmodified-since",
        b"last-modified",
        b"location",
        b"max-forwards",
        b"proxy-authorization",
        b"referer",
        b"retry-after",
        b"server",
        b"user-agent",
    }
)


def _merge_duplicate_headers(request: Request) -> None:
    """把**同名的请求头**按 HTTP 层的归并规则整形（`_addHeaderLine` 式归并规则）。

    Why 落在共享实现里而不是各路由：`/files/`、~~`/api/files/{id}`~~**`/files/id/{asset_id}`**（`src/server/routers/files_by_id.py` 的 `ASSET_FILE_ROUTE`）、`/api/thumbnail/`、视频流、
    视频播放**五条路由**都从 `_serve_static_file` 出去——整形在 HTTP 层统一做一次
    （抄一份 = 两处会各自漂）。

    Why 只改**输入**、不碰判据：条件块与 Range 块
    一个字不动，判据仍只有 `_serve_static_file` 那一份。

    Why 必须 `pop("_headers")`：Starlette 的 `Request.headers` 是**缓存属性**（首次访问
    把 `Headers(scope)` 塞进 `self.__dict__["_headers"]`，请求周期内不再回看 scope）。
    只改 `scope["headers"]` 而不丢缓存，后面 `request.headers` 用的还是旧那份——
    **静默无效**（不是推的：收口包真跑过，先只改 scope 时用例仍红在 `assert 206 == 200`）。
    """
    scope_headers = request.scope["headers"]
    values_by_name: dict[bytes, list[bytes]] = {}
    for name, value in scope_headers:
        # Why 按小写归组：名字匹配**不分大小写**（`matchKnownFields` 两种写法都收）。
        # 出网仍用**第一次出现时的原样字节**——本函数不顺手改大小写、也不动顺序。
        values_by_name.setdefault(name.lower(), []).append(value)
    if all(len(values) < 2 for values in values_by_name.values()):
        # 常态：没有同名头 ⇒ 一个字节都不动。
        return

    merged_headers: list[tuple[bytes, bytes]] = []
    emitted_names: set[bytes] = set()
    for name, _value in scope_headers:
        lowered = name.lower()
        if lowered in emitted_names:
            continue  # 同名头只在**第一次出现的位置**留一条
        emitted_names.add(lowered)
        values = values_by_name[lowered]
        if len(values) < 2:
            merged_headers.append((name, values[0]))
        elif lowered == SET_COOKIE_HEADER_NAME:
            # ①：这一格给的是**数组**——在 scope 里"留多条"就是同一个形状。
            merged_headers.extend((name, value) for value in values)
        else:
            merged_headers.append((name, _merged_header_value(lowered, values)))

    request.scope["headers"] = merged_headers
    request.__dict__.pop("_headers", None)


def _merged_header_value(lowered_name: bytes, values: list[bytes]) -> bytes:
    """一个名字的多条值 → 按 `_addHeaderLine` 的归并规则拼。"""
    if lowered_name in FIRST_INSTANCE_WINS_HEADER_NAMES:
        return values[0]  # ③ 第一条胜出，其余丢弃
    if lowered_name == COOKIE_HEADER_NAME:
        return COOKIE_HEADER_VALUE_SEPARATOR.join(values)  # ②
    return DUPLICATE_HEADER_VALUE_SEPARATOR.join(values)  # ④


def _serve_static_file(
    request: Request, resolved: Path, stat_result: os.stat_result
) -> Response:
    """send 主流程的等价实现：setHeader → type → 条件块 → Range 块。

    **顺序钉死**：条件请求判在 Range 之前——
    INM 命中 + Range → 304（不是 206）；If-Match 不符 + INM 命中 → 412。

    **输入整形在门口**：同名头先按 HTTP 层归并规则合并（`_merge_duplicate_headers`）
    ——判据在进 `send` 之前就并完了，四条路共用这一步。
    """
    _merge_duplicate_headers(request)

    size = stat_result.st_size
    etag = _build_weak_etag(stat_result)
    last_modified = formatdate(stat_result.st_mtime, usegmt=True)

    headers = request.headers
    if_match = headers.get("if-match")
    if_unmodified_since = headers.get("if-unmodified-since")
    if_none_match = headers.get("if-none-match")
    if_modified_since = headers.get("if-modified-since")

    # ── 条件请求块：四个头任一存在即进入 ──
    if if_match or if_unmodified_since or if_none_match or if_modified_since:
        if _is_precondition_failure(
            if_match, if_unmodified_since, etag, last_modified
        ):
            return _precondition_failed_response(etag, last_modified)
        if _is_fresh(
            if_none_match,
            if_modified_since,
            headers.get("cache-control"),
            etag,
            last_modified,
        ):
            return _not_modified_response(etag, last_modified)

    # ── Range 块──
    range_header = headers.get("range")
    byte_range: tuple[int, int] | None = None  # None → 全量 200
    if range_header and _BYTES_RANGE_REGEXP.match(range_header):
        parsed = _parse_byte_range(size, range_header)
        if not _is_range_fresh(headers.get("if-range"), etag, last_modified):
            #：过期**无条件**把解析结果（含 -1）置 -2 → 全量 200
            parsed = _RANGE_STALE
        if parsed == _RANGE_UNSATISFIABLE:
            return _range_not_satisfiable_response(size, etag, last_modified)
        if isinstance(parsed, list) and len(parsed) == 1:
            byte_range = (parsed[0]["start"], parsed[0]["end"])

    # ── 交棒给 FileResponse 的只有已定案的单段/全量 ──
    # Why 改写 scope 头：Starlette 的 Range 解析规则不同（多段→multipart、
    # 非 bytes→400、空段→400、`bytes =0-1` 认），自己接管会掉 pathsend/HEAD 等
    # FileResponse 现有行为。这里已按本仓定案裁完，把原始 range/if-range 摘掉、
    # 单段写成规范形式（start<=end<size，星标解析必然一致）——FileResponse
    # 只看得到我们定案的结果。
    scope_headers = [
        (name, value)
        for name, value in request.scope["headers"]
        if name not in (b"range", b"if-range")
    ]
    if byte_range is not None:
        scope_headers.append(
            (b"range", f"bytes={byte_range[0]}-{byte_range[1]}".encode("latin-1"))
        )
    request.scope["headers"] = scope_headers

    # 出网头：ETag/Last-Modified
    # 是我们按既定形状算的（FileResponse 的 setdefault 不会覆盖传入值）；Accept-Ranges
    # 与 Content-Type/Content-Length 由 FileResponse 按原路径出。
    return FileResponse(
        resolved,
        headers={
            "Cache-Control": CACHE_CONTROL_VALUE,
            "ETag": etag,
            "Last-Modified": last_modified,
        },
    )


__all__: list[str] = [
    "CACHE_CONTROL_VALUE",
    "FILES_ROUTE_PREFIX",
    "INVALID_PATH_CODE",
    "MALFORMED_URL_ENCODING_CODE",
    "MALFORMED_URL_ENCODING_MESSAGE",
    "MalformedUrlEncodingError",
    "PATH_TRAVERSAL_MESSAGE",
    "PRECONDITION_FAILED_CODE",
    "PRECONDITION_FAILED_MESSAGE",
    "PathTraversalError",
    "RANGE_NOT_SATISFIABLE_CODE",
    "RANGE_NOT_SATISFIABLE_MESSAGE",
    "decode_files_path",
    "router",
    "safe_resolve",
    "serve_workspace_file",
]
