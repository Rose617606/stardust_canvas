"""
资产悬停卡预览服务（AssetPreviewService）及三条只读路由。

提供纯文本/文档预览、文档分页读取与资产元数据查询；失败统一以
`{ok: false, reason}` 返回，不使用 4xx/5xx。文本长度与切片按 UTF-16
码元计算，以匹配前端字符串语义。PDF/DOCX 解析器未随包提供时，
相关分支返回 `unsupported`；音视频富化缺少探针时返回空对象。

"""

from __future__ import annotations

import logging
import math
import os
import re
import stat as stat_module
from datetime import datetime, timedelta, timezone
from typing import Any

from canvas.asset_center import helpers
from canvas.text_units import char_codes, slice_text, utf16_length
from canvas.value_semantics import trim_text

logger = logging.getLogger(__name__)


# `50 * 1024 * 1024`
MAX_TEXT_PREVIEW_BYTES = 50 * 1024 * 1024
DEFAULT_PREVIEW_CHARS = 200
MIN_PREVIEW_CHARS = 1
# `5e3`
MAX_PREVIEW_CHARS = 5_000
DEFAULT_DOCUMENT_READ_LIMIT = 2_000
MAX_DOCUMENT_READ_LIMIT = 2_000
MAX_DOCUMENT_LINE_CHARS = 2_000
# `50 * 1024`
MAX_DOCUMENT_PAGE_BYTES = 50 * 1024
DOCUMENT_LINE_SUFFIX = f"... (line truncated to {MAX_DOCUMENT_LINE_CHARS} chars)"

#
# `.env` / `.gitignore` / `.dockerignore` 的首字符就是点、且其后没有第二个点，
# 而 `path.extname` 对"basename 的点在首位"的输入回**空串**——真跑 Node v24：
# `path.extname("C:\\ws\\.gitignore")` 是 `""`、`.dockerignore` 是 `""`、
# `.env` 是 `""`。于是这三个扩展名**永远匹配不上**。判据是 `path.extname`
# 不是"取最后一个点"，两件事在这里分叉。
# 注意：path.extname 对点开头的 basename 回空串，.env 等点前缀条目不会命中。
PLAIN_TEXT_EXTS = frozenset(
    {
        ".txt",
        ".md",
        ".markdown",
        ".json",
        ".yaml",
        ".yml",
        ".toml",
        ".ini",
        ".csv",
        ".tsv",
        ".log",
        ".html",
        ".htm",
        ".xml",
        ".css",
        ".scss",
        ".less",
        ".js",
        ".jsx",
        ".mjs",
        ".cjs",
        ".ts",
        ".tsx",
        ".py",
        ".rs",
        ".go",
        ".java",
        ".c",
        ".h",
        ".cpp",
        ".hpp",
        ".cs",
        ".rb",
        ".php",
        ".sh",
        ".bash",
        ".zsh",
        ".sql",
        ".env",
        ".gitignore",
        ".dockerignore",
    }
)

PDF_EXT = ".pdf"
DOC_EXTS = frozenset({".doc", ".docx"})
DOCX_EXT = ".docx"


REASON_UNSUPPORTED = "unsupported"
REASON_NOT_FOUND = "not-found"
REASON_TOO_LARGE = "too-large"
REASON_PARSE_ERROR = "parse-error"
REASON_INVALID_OFFSET = "invalid-offset"
REASON_ASSET_NOT_FOUND = "asset-not-found"
REASON_ASSET_UNAVAILABLE = "asset-unavailable"

STATUS_ACTIVE = "active"
STATUS_MISSING = "missing"

# ── JS 空白：`/\s+/u` 与 `String.prototype.trim()` 是**同一集** ────────
#
# `\s` 与 `trim()` 去的是同一批码位——**真跑 Node v24 扫全 BMP 逐个核对过**
# （`\s/u.test(ch)` 与 `ch.trim() === ""` 两集各 25 个、逐个相等）：
#
# ```
# 9 a b c d 20 a0 1680 2000 2001 2002 2003 2004 2005 2006 2007 2008 2009
# 200a 2028 2029 202f 205f 3000 feff
# ```
#
# Why 不能用 Python 的 `\s`（Python 的空白集与 JS 不同）：
# Python 的 `\s` **多认** `U+001C`-`U+001F` 与 `U+0085`、**不认** `U+FEFF`。
# 使用 JS 的空白集合，避免 Python \s 的多认/少认差异。
_JS_WHITESPACE_RE = re.compile(
    "[\u0009\u000a\u000b\u000c\u000d\u0020\u00a0\u1680"
    "\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]+"
)

_NANOSECONDS_PER_MILLISECOND = 1_000_000
_UTF8 = "utf-8"




def clamp_chars(value: float | None) -> int:
    """
    把预览字符数夹到 [MIN_PREVIEW_CHARS, MAX_PREVIEW_CHARS]。

    `None` 与非有限数回默认值；先向下取整，再夹上下界。
    """
    if value is None or not math.isfinite(value):
        return DEFAULT_PREVIEW_CHARS
    return min(max(math.floor(value), MIN_PREVIEW_CHARS), MAX_PREVIEW_CHARS)


def normalize_positive_integer(value: float | None, fallback: int) -> int:
    """把分页参数归一为正整数；`None` 与非有限数回退到 `fallback`。"""
    if value is None or not math.isfinite(value):
        return fallback
    return max(1, math.floor(value))


def describe_error(error: Any) -> str:
    """把异常或字符串归一成可写入 reason 的文本。"""
    if isinstance(error, str):
        return error
    return str(error)


def path_extname(path_value: Any) -> str:
    """
    按 UTF-16 码元实现 win32 `path.extname`。

    注意与 `os.path.splitext` 的差异：`..foo` 应回 `.foo`、`...` 应回 `.`；
    只有 basename 以点开头且该点是唯一分隔点时，整名才视为无扩展名。
    """
    if not isinstance(path_value, str) or path_value == "":
        return ""
    units = char_codes(path_value)
    length = len(units)
    start = 0
    start_dot = -1
    start_part = 0
    end = -1
    matched_slash = True
    pre_dot_state = 0
    index = length - 1
    while index >= start:
        code = units[index]
        if code in _SLASH_CODES:
            if not matched_slash:
                start_part = index + 1
                break
        else:
            if end == -1:
                matched_slash = False
                end = index + 1
            if code == _DOT_CODE:
                if start_dot == -1:
                    start_dot = index
                elif pre_dot_state != 1:
                    pre_dot_state = 1
            elif start_dot != -1:
                pre_dot_state = -1
        index -= 1
    if (
        start_dot == -1
        or end == -1
        or pre_dot_state == 0
        or (
            pre_dot_state == 1
            and start_dot == end - 1
            and start_dot == start_part + 1
        )
    ):
        return ""
    return slice_text(path_value, start_dot, end)


_SLASH_CODES = frozenset({0x2F, 0x5C})  # "/"、"\\"
_DOT_CODE = 0x2E  # "."




def _read_text_lossy(absolute: str) -> str:
    """读取 UTF-8 文本，坏字节替换为 U+FFFD，不抛解码异常。"""
    with open(absolute, "rb") as handle:
        data = handle.read()
    return data.decode(_UTF8, errors="replace")


def preview_plain_text(absolute: str, chars: int, size_bytes: int) -> dict[str, Any]:
    """
    生成纯文本预览。

    截断时按 UTF-16 码元取前 `chars` 个；`totalChars` 取文本码元数与
    文件字节数的较大者。
    """
    try:
        raw = _read_text_lossy(absolute)
    except Exception as error:  # noqa: BLE001 —— 有意按 reason 码降级（不向调用方抛）
        logger.debug(
            "previewPlainText failed for %s: %s", absolute, describe_error(error)
        )
        return {"ok": False, "reason": REASON_PARSE_ERROR}
    total_chars = utf16_length(raw)
    truncated = total_chars > chars
    if truncated:
        return {
            "ok": True,
            "text": slice_text(raw, 0, chars),
            "truncated": True,
            "totalChars": max(total_chars, size_bytes),
        }
    return {"ok": True, "text": raw, "truncated": False, "totalChars": total_chars}


def preview_pdf(absolute: str, chars: int) -> dict[str, Any]:
    """PDF 预览入口；解析器缺席时回 `unsupported`。"""
    try:
        full_text = extract_document_text(absolute, PDF_EXT)
    except DocumentParserUnavailableError:
        return _unsupported()
    except Exception as error:  # noqa: BLE001 —— 有意按 reason 码降级（不向调用方抛）
        logger.debug("previewPdf failed for %s: %s", absolute, describe_error(error))
        return {"ok": False, "reason": REASON_PARSE_ERROR}
    return _preview_extracted(full_text, chars)


def preview_doc(absolute: str, chars: int) -> dict[str, Any]:
    """DOC/DOCX 预览入口；解析器缺席时回 `unsupported`。"""
    try:
        full_text = extract_document_text(absolute, path_extname(absolute).lower())
    except DocumentParserUnavailableError:
        return _unsupported()
    except Exception as error:  # noqa: BLE001 —— 有意按 reason 码降级（不向调用方抛）
        logger.debug("previewDoc failed for %s: %s", absolute, describe_error(error))
        return {"ok": False, "reason": REASON_PARSE_ERROR}
    return _preview_extracted(full_text, chars)


def _preview_extracted(full_text: str, chars: int) -> dict[str, Any]:
    """PDF 与 DOC 两支共用的截断尾巴。"""
    total_chars = utf16_length(full_text)
    truncated = total_chars > chars
    return {
        "ok": True,
        "text": slice_text(full_text, 0, chars) if truncated else full_text,
        "truncated": truncated,
        "totalChars": total_chars,
    }


def text_preview(
    workspace: Any, raw_path: Any, raw_chars: float | None
) -> dict[str, Any]:
    """
    文本预览服务体，按扩展名分派并返回统一的 reason 形状。

    检查次序：路径、stat、普通文件、大小上限、扩展名。路径拒绝与
    未知扩展名都回 `unsupported`。
    """
    if raw_path is None or raw_path == "":
        return _unsupported()
    chars = clamp_chars(raw_chars)
    try:
        absolute = workspace.safe_resolve(raw_path)
    except Exception as error:  # noqa: BLE001 —— 有意按 reason 码降级（不向调用方抛）
        logger.debug(
            "textPreview path rejected: %s (%s)", raw_path, describe_error(error)
        )
        return _unsupported()
    try:
        file_stat = os.stat(absolute)
    except OSError:
        return {"ok": False, "reason": REASON_NOT_FOUND}
    if not stat_module.S_ISREG(file_stat.st_mode):
        return _unsupported()
    if file_stat.st_size > MAX_TEXT_PREVIEW_BYTES:
        return {"ok": False, "reason": REASON_TOO_LARGE}
    ext = path_extname(absolute).lower()
    if ext in PLAIN_TEXT_EXTS:
        return preview_plain_text(absolute, chars, file_stat.st_size)
    if ext == PDF_EXT:
        return preview_pdf(absolute, chars)
    if ext in DOC_EXTS:
        return preview_doc(absolute, chars)
    return _unsupported()




class DocumentParserUnavailableError(Exception):
    """
    文档解析器未随包提供时抛出的显式异常。

    保留独立类型，便于后续替换解析器实现而不改调用方。
    """

    def __init__(self, ext: str) -> None:
        super().__init__(f"当前没有可用的文档解析器：{ext or '<无扩展名>'}")
        self.ext = ext


def extract_document_text(absolute: str, ext: str) -> str:
    """提取文档全文；当前解析器缺席，恒抛 `DocumentParserUnavailableError`。"""
    raise DocumentParserUnavailableError(ext)


def paginate_document(
    full_text: str, raw_offset: float | None, raw_limit: float | None
) -> dict[str, Any]:
    """
    按 offset/limit 返回文档分页。

    offset 最小为 1；空文档的 offset=1 合法。行分隔只认 `\r?\n`；
    单行超长按 UTF-16 码元截断并加提示后缀；每页字节数含行间换行，
    首页始终至少收一行。
    """
    offset = normalize_positive_integer(raw_offset, 1)
    limit = min(
        normalize_positive_integer(raw_limit, DEFAULT_DOCUMENT_READ_LIMIT),
        MAX_DOCUMENT_READ_LIMIT,
    )
    lines = [] if full_text == "" else re.split(r"\r?\n", full_text)
    if offset > len(lines) and not (len(lines) == 0 and offset == 1):
        return {
            "ok": False,
            "reason": REASON_INVALID_OFFSET,
            "message": (
                f"偏移量 {offset} 超出本文档范围"
                f"（共 {len(lines)} 行）"
            ),
        }
    page: list[str] = []
    page_bytes = 0
    start = offset - 1
    end = min(len(lines), start + limit)
    for index in range(start, end):
        raw_line = lines[index] if index < len(lines) else ""
        if utf16_length(raw_line) > MAX_DOCUMENT_LINE_CHARS:
            line = f"{slice_text(raw_line, 0, MAX_DOCUMENT_LINE_CHARS)}{DOCUMENT_LINE_SUFFIX}"
        else:
            line = raw_line
        byte_count = len(line.encode(_UTF8)) + (1 if page else 0)
        if page and page_bytes + byte_count > MAX_DOCUMENT_PAGE_BYTES:
            break
        page.append(line)
        page_bytes += byte_count
    return {
        "ok": True,
        "lines": page,
        "offset": offset,
        "totalLines": len(lines),
        "more": start + len(page) < len(lines),
    }


def document_read(
    workspace: Any, raw_path: Any, raw_offset: float | None, raw_limit: float | None
) -> dict[str, Any]:
    """
    文档分页读取服务体；只接受 PDF 与 DOCX。

    路径、stat、大小检查后交给 `extract_document_text` 与 `paginate_document`。
    """
    if raw_path is None or raw_path == "":
        return _unsupported()
    try:
        absolute = workspace.safe_resolve(raw_path)
    except Exception as error:  # noqa: BLE001 —— 有意按 reason 码降级（不向调用方抛）
        logger.debug(
            "documentRead path rejected: %s (%s)", raw_path, describe_error(error)
        )
        return _unsupported()
    try:
        file_stat = os.stat(absolute)
    except OSError:
        return {"ok": False, "reason": REASON_NOT_FOUND}
    if not stat_module.S_ISREG(file_stat.st_mode):
        return _unsupported()
    if file_stat.st_size > MAX_TEXT_PREVIEW_BYTES:
        return {"ok": False, "reason": REASON_TOO_LARGE}
    ext = path_extname(absolute).lower()
    if ext != PDF_EXT and ext != DOCX_EXT:
        return _unsupported()
    try:
        full_text = extract_document_text(absolute, ext)
    except DocumentParserUnavailableError:
        return _unsupported()
    except Exception as error:  # noqa: BLE001 —— 有意按 reason 码降级（不向调用方抛）
        logger.debug(
            "documentRead parse failed for %s: %s", absolute, describe_error(error)
        )
        return {"ok": False, "reason": REASON_PARSE_ERROR}
    return paginate_document(full_text, raw_offset, raw_limit)




def metadata(workspace_dir: str, assets: Any, asset_id: Any) -> dict[str, Any]:
    """
    资产元数据服务体：查询资产、状态、解析路径并按类型富化。

    三次查询分别保留各自的错误出口；富化结果覆盖基础元数据中的同名键。
    """
    if not isinstance(asset_id, str) or asset_id == "":
        return {"ok": False, "reason": REASON_ASSET_NOT_FOUND}
    try:
        asset = assets.get(asset_id)
    except Exception as error:  # noqa: BLE001 —— 有意按 reason 码降级（不向调用方抛）
        logger.debug("asset metadata lookup failed: %s", describe_error(error))
        return {"ok": False, "reason": describe_error(error)}
    if not asset:
        return {"ok": False, "reason": REASON_ASSET_NOT_FOUND}
    try:
        status_info = asset_status(workspace_dir, assets, asset_id)
    except Exception as error:  # noqa: BLE001 —— 有意按 reason 码降级（不向调用方抛）
        logger.debug("asset status failed: %s", describe_error(error))
        return {"ok": False, "reason": describe_error(error)}
    if not status_info or status_info.get("status") != STATUS_ACTIVE:
        return {"ok": False, "reason": REASON_ASSET_UNAVAILABLE}
    try:
        absolute = asset_resolve(workspace_dir, assets, asset_id)
    except Exception as error:  # noqa: BLE001 —— 有意按 reason 码降级（不向调用方抛）
        logger.debug("asset resolve failed: %s", describe_error(error))
        return {"ok": False, "reason": describe_error(error)}
    if not absolute:
        return {"ok": False, "reason": REASON_ASSET_UNAVAILABLE}
    try:
        enrichment = compute_enrichment(asset.get("type"), absolute)
        raw_metadata = asset.get("metadata")
        base_metadata = {} if raw_metadata is None else raw_metadata
        # `{...base, ...enrichment}`：**enrichment 赢**（后展开的覆盖先展开的）——
        # 所以一个 PDF 资产的 `metadata.pageCount` 会被 `compute_pdf_page_count`
        merged = {**base_metadata, **enrichment}
        return {"ok": True, "metadata": merged}
    except Exception as error:  # noqa: BLE001 —— 有意按 reason 码降级（不向调用方抛）
        logger.debug("asset enrichment failed: %s", describe_error(error))
        return {"ok": False, "reason": describe_error(error)}


def asset_status(workspace_dir: str, assets: Any, asset_id: Any) -> dict[str, Any] | None:
    """
    返回资产在磁盘上的 active/missing 状态。

    只要路径存在即 active，不区分文件与目录。
    """
    asset = assets.get(asset_id)
    if not asset:
        return None
    workspace_path = helpers.js_path_join(str(workspace_dir), asset.get("path"))
    return {
        "id": asset.get("id"),
        "status": STATUS_ACTIVE if os.path.exists(workspace_path) else STATUS_MISSING,
        "path": asset.get("path"),
    }


def asset_resolve(workspace_dir: str, assets: Any, asset_id: Any) -> str | None:
    """资产记录存在且路径存在时返回工作区路径，否则回 `None`。"""
    asset = assets.get(asset_id)
    if not asset:
        return None
    workspace_path = helpers.js_path_join(str(workspace_dir), asset.get("path"))
    return workspace_path if os.path.exists(workspace_path) else None




def compute_enrichment(asset_type: Any, absolute: str) -> dict[str, Any]:
    """
    按资产类型分派富化；未知类型回空对象。

    每个分支允许独立失败并回空对象，调用方无需把异常继续上抛。
    """
    if asset_type == "video":
        return enrich_video(absolute)
    if asset_type == "audio":
        return enrich_audio(absolute)
    if asset_type == "image":
        return enrich_image(absolute)
    if asset_type == "text" or asset_type == "file":
        return enrich_text_or_file(absolute)
    return {}


def enrich_video(absolute: str) -> dict[str, Any]:  # noqa: ARG001 —— 形参保留以维持接口形状
    """视频富化；缺少探针时回空对象。"""
    return {}


def enrich_audio(absolute: str) -> dict[str, Any]:  # noqa: ARG001 —— 形参保留以维持接口形状
    """音频富化；缺少探针时回空对象。"""
    return {}


def enrich_image(absolute: str) -> dict[str, Any]:
    """图片富化：读取 mtime；stat 失败时回空对象。"""
    try:
        file_stat = os.stat(absolute)
    except OSError as error:
        logger.debug("enrichImage stat failed for %s: %s", absolute, describe_error(error))
        return {}
    return {"mtime": iso_from_mtime_ns(file_stat.st_mtime_ns)}


def enrich_text_or_file(absolute: str) -> dict[str, Any]:
    """文本/文件富化：尽量补 mtime，并按扩展名补页数或词数。"""
    out: dict[str, Any] = {}
    try:
        file_stat = os.stat(absolute)
        out["mtime"] = iso_from_mtime_ns(file_stat.st_mtime_ns)
    except OSError as error:
        logger.debug(
            "enrichTextOrFile stat failed for %s: %s", absolute, describe_error(error)
        )
    ext = path_extname(absolute).lower()
    if ext == PDF_EXT:
        page_count = compute_pdf_page_count(absolute)
        if page_count is not None:
            out["pageCount"] = page_count
    elif ext in PLAIN_TEXT_EXTS:
        word_count = compute_word_count(absolute)
        if word_count is not None:
            out["wordCount"] = word_count
    return out


def compute_pdf_page_count(absolute: str) -> int | None:
    """PDF 页数富化；缺少 PDF 解析器时回 `None`。"""
    return None


def compute_word_count(absolute: str) -> int | None:
    """按 JS 空白集合统计词数；空文本回 0，读取失败回 `None`。"""
    try:
        text = _read_text_lossy(absolute)
    except Exception as error:  # noqa: BLE001 —— 有意按 reason 码降级（不向调用方抛）
        logger.debug("wordCount failed for %s: %s", absolute, describe_error(error))
        return None
    trimmed = trim_text(text)
    if not trimmed:
        return 0
    return len(_JS_WHITESPACE_RE.split(trimmed))


def iso_from_mtime_ns(mtime_ns: int) -> str:
    """
    把纳秒 mtime 格式化为 UTC ISO 字符串（毫秒三位、Z 结尾）。

    毫秒采用 `floor(x + 0.5)` 的半数向上规则，避免 Python 银行家舍入。
    纳秒到毫秒的浮点换算在极端 ulp 边界可能差 1 毫秒，属已记录限制。
    """
    milliseconds = math.floor(mtime_ns / _NANOSECONDS_PER_MILLISECOND + 0.5)
    moment = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(
        milliseconds=milliseconds
    )
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _unsupported() -> dict[str, Any]:
    """统一的 `unsupported` 失败结果。"""
    return {"ok": False, "reason": REASON_UNSUPPORTED}


__all__ = [
    "DEFAULT_DOCUMENT_READ_LIMIT",
    "DEFAULT_PREVIEW_CHARS",
    "DOCUMENT_LINE_SUFFIX",
    "DOC_EXTS",
    "DocumentParserUnavailableError",
    "MAX_DOCUMENT_LINE_CHARS",
    "MAX_DOCUMENT_PAGE_BYTES",
    "MAX_DOCUMENT_READ_LIMIT",
    "MAX_PREVIEW_CHARS",
    "MAX_TEXT_PREVIEW_BYTES",
    "MIN_PREVIEW_CHARS",
    "PDF_EXT",
    "PLAIN_TEXT_EXTS",
    "REASON_ASSET_NOT_FOUND",
    "REASON_ASSET_UNAVAILABLE",
    "REASON_INVALID_OFFSET",
    "REASON_NOT_FOUND",
    "REASON_PARSE_ERROR",
    "REASON_TOO_LARGE",
    "REASON_UNSUPPORTED",
    "STATUS_ACTIVE",
    "STATUS_MISSING",
    "asset_resolve",
    "asset_status",
    "clamp_chars",
    "compute_enrichment",
    "compute_pdf_page_count",
    "compute_word_count",
    "describe_error",
    "document_read",
    "enrich_audio",
    "enrich_image",
    "enrich_text_or_file",
    "enrich_video",
    "extract_document_text",
    "iso_from_mtime_ns",
    "path_extname",
    "metadata",
    "normalize_positive_integer",
    "paginate_document",
    "preview_doc",
    "preview_pdf",
    "preview_plain_text",
    "text_preview",
]
