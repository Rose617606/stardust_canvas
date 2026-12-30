"""multipart 上传解析器（POST /blobs 与 POST /import 的 wire 层）。

本产品 multipart 解析的行为契约：

- 上传中间件语义：无体/非 multipart 跳过、限额注入（parts/fileSize 各 +1
  传给底层解析）、临时文件命名与落盘（`file.path` 供上传服务消费）
- multipart 状态机：parts 计数从 **-1** 起、每个边界
  匹配（含结语边界）++parts；fields/files 限额在**部件头**
  判定；fileSize/fieldSize 在数据流上截断；
  文件名链 = latin-1 解码 + `_decode_form_data_name` +
  `_basename44`；`filename*` 走 RFC 5987 扩展值
- 上传错误映射（`upload_error_to_exception`）：
  "文件过大" → 413；其余可映射错误 → 400（带 field 拼 ` - <field>`，
  含 "非预期的文件字段" 与 "字段名数组下标过大"）；
  解析器纯错误 → 400（`Multipart: ` 前缀）；**开关表之外的原样漏过** →
  路由层 warn + 500 `internal_error` 信封（现余两类 content-type 类错误
  "Malformed content type" 与 "Unsupported content type: ..."——语义候选 415，
  本波维持 500 并登记）。

**wire 层一致性测试**：`tests/fixtures/multipart_upload_cases.json`
（改名前的现解析器一次性生成：成功路径全语料 + 红线错误体逐字）+ 同一份字节
用例喂本模块，逐格全等。

**明确不实现的三类行为（另登记一项不迁移）**：
- 同名表单字段冲突抛的 INVALID_FIELD_NAME（表单字段名与已存 key 撞型）——
  POST /blobs 无表单字段消费方；
- urlencoded body 的字段限额错误（content-type 非 multipart 时按「无文件无错」
  跳过——两边都落在控制器 "No file provided" 400，仅超限格文案不同）；
- 假边界（模式后既非 CRLF 也非 "--"）的**字节级重喂**（把单字节
  "-"/"\r" 重喂进遍历，影响的是下一个边界候选的判定——对抗性构造才可见）；
- 非 `form-data` 的 multipart content-type 错误（"Unsupported content
  type: multipart/mixed; ..."）**维持 500**：语义候选 415，未在本波改；
  本波维持并登记。
"""

from __future__ import annotations

import asyncio
import base64
import os
import re
import tempfile
from dataclasses import dataclass
from typing import Any, AsyncIterator

from canvas.value_semantics import trim_text

# ── 解析常量 ──────────────────────────────────────────────────

# MULTIPART_FIELD_LIMITS 上限表
MULTIPART_FIELD_LIMITS = {
    "fieldNestingDepth": 8,
    "fieldArrayIndexLimit": 1000,
    "fields": 64,
    "files": 1,
    "parts": 65,
    "fieldNameSize": 256,
}
# 文件大小上限 200MB（POST /blobs 与 POST /import 同值）
BLOB_FILE_SIZE_LIMIT_BYTES = 200 * 1024 * 1024
# 默认字段值上限 1MiB
_MULTIPART_DEFAULT_FIELD_SIZE = 1 * 1024 * 1024
# parts/fileSize 各 +1 传给底层解析（上限比较含 +1）
_MULTIPART_PARTS_LIMIT = MULTIPART_FIELD_LIMITS["parts"] + 1
_MULTIPART_FILE_SIZE_LIMIT = BLOB_FILE_SIZE_LIMIT_BYTES + 1
# 头块上限（16KB / 2000 对）
_MAX_HEADER_PAIRS = 2000
_MAX_HEADER_SIZE = 16 * 1024
# 上传错误文案表（与客户端契约一致的文案）
_MULTIPART_MESSAGES = {
    "LIMIT_PART_COUNT": "部件过多",
    "LIMIT_FILE_SIZE": "文件过大",
    "LIMIT_FILE_COUNT": "文件过多",
    "LIMIT_FIELD_KEY": "字段名过长",
    "LIMIT_FIELD_VALUE": "字段值过长",
    "LIMIT_FIELD_COUNT": "字段过多",
    "LIMIT_UNEXPECTED_FILE": "非预期的文件字段",
    "MISSING_FIELD_NAME": "缺少字段名",
    "LIMIT_FIELD_NESTING": "字段名嵌套过深",
    "LIMIT_FIELD_ARRAY_INDEX": "字段名数组下标过大",
}
# 会翻成 400 的文案集合——错误族里除 LIMIT_FILE_SIZE（413）之外的全部；
# LIMIT_UNEXPECTED_FILE（实发文案 "非预期的文件字段"）自 C7 起并入 400 族
_TRANSFORMABLE_400_MESSAGES = frozenset(
    message
    for code, message in _MULTIPART_MESSAGES.items()
    if code != "LIMIT_FILE_SIZE"
)
_MULTIPART_PREFIX_MESSAGES = frozenset(
    {"部件头格式非法", "表单意外结束", "文件意外结束"}
)

# RFC 7230 token 字符
_TOKEN_RE = re.compile(rb"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+")
_TOKEN_CHARS = set("!#$%&'*+-.^_`|~0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz")


def _is_token_char(character: str) -> bool:
    return character in _TOKEN_CHARS


def _extname(filename: str) -> str:
    """文件名扩展名（临时文件后缀用它）：
    最后一个点起；点在最前（含下标 0）或没有 → 空串。"""
    dot_index = filename.rfind(".")
    if dot_index <= 0:
        return ""
    return filename[dot_index:]


@dataclass
class ParsedUploadFile:
    """上传完成后交给调用方的 file 对象形状（临时文件路径 + 元数据）。"""

    fieldname: str
    originalname: str
    encoding: str
    mimetype: str
    size: int
    path: str
    filename: str


@dataclass
class UploadError:
    """上传错误形状（可映射错误的 code/field/filename 与解析器纯错误文案）。"""

    message: str
    code: str | None = None
    field_name: str | None = None
    filename: str | None = None


@dataclass
class UploadOutcome:
    """一次 multipart 解析的结果：`file` 与 `error` 可同时有（如第二个文件触发
    LIMIT_FILE_COUNT 时第一个文件已完成落盘）。"""

    file: ParsedUploadFile | None = None
    error: UploadError | None = None


class _BadHeader(Exception):
    """头部字节在 FIELD_VCHAR 表外——翻成 部件头格式非法。"""


# ── 头部语法（Content-Type / Content-Disposition 解析）──


def _parse_content_type(raw: str) -> dict[str, Any] | None:
    """Content-Type 解析：type/subtype（小写）+ params。"""
    if not raw:
        return None
    latin1 = raw.encode("latin-1", errors="replace")
    match = _TOKEN_RE.match(latin1)
    if match is None or match.end() == 0:
        return None
    rest = latin1[match.end() :]
    if not rest.startswith(b"/"):
        return None
    rest = rest[1:]
    sub_match = _TOKEN_RE.match(rest)
    if sub_match is None or sub_match.end() == 0:
        return None
    type_ = latin1[: match.end()].decode("latin-1").lower()
    subtype = rest[: sub_match.end()].decode("latin-1").lower()
    params = _parse_params(rest[sub_match.end() :].decode("latin-1"))
    return {"type": type_, "subtype": subtype, "params": params}


def _parse_params(raw: str) -> dict[str, str]:
    """参数表（Content-Type / Content-Disposition 的参数形状：
    名小写、引号串与裸 token 两格）。解析失败时静默停在当前位置（只影响
    这个头，不报错）。"""
    params: dict[str, str] = {}
    index = 0
    length = len(raw)
    while index < length:
        while index < length and raw[index] in (" ", "\t"):
            index += 1
        if index >= length:
            break
        if raw[index] != ";":
            break
        index += 1
        while index < length and raw[index] in (" ", "\t"):
            index += 1
        if index >= length:
            break
        name_start = index
        while index < length and _is_token_char(raw[index]):
            index += 1
        if index >= length or raw[index] != "=":
            break
        name = raw[name_start:index].lower()
        index += 1
        if index >= length:
            break
        if raw[index] == '"':
            value, index = _parse_quoted_value(raw, index)
            if value is None:
                break
        else:
            value_start = index
            while index < length and _is_token_char(raw[index]):
                index += 1
            if index == value_start:
                break
            value = raw[value_start:index]
        if params.get(name) is None:
            params[name] = value
    return params


def _parse_quoted_value(raw: str, index: int) -> tuple[str | None, int]:
    """引号串（`\\` 转义、QDTEXT 字符集）。"""
    index += 1  # 跳过开引号
    value_parts: list[str] = []
    start = index
    escaping = False
    length = len(raw)
    while index < length:
        character = raw[index]
        if character == "\\":
            if escaping:
                start = index
                escaping = False
            else:
                value_parts.append(raw[start:index])
                escaping = True
            index += 1
            continue
        if character == '"':
            if escaping:
                start = index
                escaping = False
                index += 1
                continue
            value_parts.append(raw[start:index])
            return "".join(value_parts), index + 1
        if escaping:
            start = index - 1
            escaping = False
        # QDTEXT：0x09 / 0x20-0x21 / 0x23-0x5B / 0x5D-0x7E / 0x80-0xFF
        code = ord(character)
        if not (
            code == 9
            or 0x20 <= code <= 0x21
            or 0x23 <= code <= 0x5B
            or 0x5D <= code <= 0x7E
            or code >= 0x80
        ):
            return None, index
        index += 1
    return None, index


def _parse_extended_value(raw: str, index: int) -> tuple[str | None, int]:
    """`filename*` 的 RFC 5987 扩展值：charset'lang'值，`%XX` 按字节解进
    字符串，再按 charset 解码；解析失败回 (None, 下标)。

    入参 `index` 指向 `=` 之后的第一个字符（charset 的第一个字符）。"""
    charset_start = index
    length = len(raw)
    while index < length and raw[index] != "'":
        index += 1
    if index >= length:
        return None, index
    charset = raw[charset_start:index]
    index += 1  # 跳过 '
    while index < length and raw[index] != "'":
        index += 1
    if index >= length:
        return None, index
    index += 1  # 跳过第二个 '
    value_bytes = bytearray()
    plain_start = index
    while index < length:
        character = raw[index]
        if character == "%":
            if (
                index + 2 < length
                and raw[index + 1] in "0123456789abcdefABCDEF"
                and raw[index + 2] in "0123456789abcdefABCDEF"
            ):
                value_bytes.extend(
                    raw[plain_start:index].encode("latin-1", errors="replace")
                )
                value_bytes.append(int(raw[index + 1 : index + 3], 16))
                index += 3
                plain_start = index
                continue
            return None, index
        if ord(character) <= 0x20 or ord(character) >= 0x7F:
            break
        index += 1
    value_bytes.extend(raw[plain_start:index].encode("latin-1", errors="replace"))
    decoded = _convert_to_utf8(bytes(value_bytes), charset)
    if decoded is None:
        return None, index
    return decoded, index


def _convert_to_utf8(data: bytes, charset: str) -> str | None:
    """按 charset 解码字节串（未知 charset 回 None）。"""
    normalized = charset.lower()
    if normalized in ("utf-8", "utf8"):
        return data.decode("utf-8", errors="replace")
    if normalized in (
        "latin1", "ascii", "us-ascii", "iso-8859-1", "iso8859-1", "iso88591",
        "iso_8859-1", "windows-1252", "iso_8859-1:1987", "cp1252", "x-cp1252",
    ):
        return data.decode("latin-1", errors="replace")
    if normalized in ("utf16le", "utf-16le", "ucs2", "ucs-2"):
        return data.decode("utf-16-le", errors="replace")
    if normalized == "base64":
        try:
            return base64.b64decode(data).decode("latin-1")
        except Exception:  # noqa: BLE001 —— base64 解码对坏输入不抛错
            return ""
    # decoders.other：TextDecoder(charset) 解码
    try:
        return data.decode(normalized, errors="replace")
    except LookupError:
        return None


def _parse_disposition(raw: str) -> dict[str, Any] | None:
    """Content-Disposition 解析：type（小写）+ params。"""
    if not raw:
        return None
    latin1 = raw.encode("latin-1", errors="replace")
    match = _TOKEN_RE.match(latin1)
    if match is None or match.end() == 0:
        return None
    type_ = latin1[: match.end()].decode("latin-1").lower()
    params: dict[str, str] = {}
    index = match.end()
    length = len(raw)
    while index < length:
        while index < length and raw[index] in (" ", "\t"):
            index += 1
        if index >= length:
            break
        if raw[index] != ";":
            return None
        index += 1
        while index < length and raw[index] in (" ", "\t"):
            index += 1
        if index >= length:
            return None
        name_start = index
        while index < length and _is_token_char(raw[index]):
            index += 1
        if index >= length or raw[index] != "=":
            return None
        name = raw[name_start:index].lower()
        index += 1
        if index >= length:
            return None
        if name.endswith("*"):
            value, index = _parse_extended_value(raw, index)
            if value is None:
                return None
        elif raw[index] == '"':
            value, index = _parse_quoted_value(raw, index)
            if value is None:
                return None
        else:
            value_start = index
            while index < length and _is_token_char(raw[index]):
                index += 1
            if index == value_start:
                return None
            value = raw[value_start:index]
        if params.get(name) is None:
            params[name] = value
    return {"type": type_, "params": params}


def _decode_form_data_name(value: str) -> str:
    """表单字段名解码：只解回 %0A/%0D/%22 三个序列
    （WHATWG 规范只转义这三个字节）。"""
    return re.sub(
        r"%0A|%0D|%22",
        lambda match: {"%0A": "\n", "%0D": "\r", "%22": '"'}[
            match.group(0).upper()
        ],
        value,
        flags=re.IGNORECASE,
    )


def _basename44(path_value: str) -> str:
    """从最后一个 `/` 或 `\\` 切取文件名；结果是 "." 或 ".." 回空串。"""
    if not isinstance(path_value, str):
        return ""
    for index in range(len(path_value) - 1, -1, -1):
        if path_value[index] in ("/", "\\"):
            tail = path_value[index + 1 :]
            return "" if tail in (".", "..") else tail
    return "" if path_value in (".", "..") else path_value


def _exceeds_array_index_limit(fieldname: str, limit: int) -> bool:
    """数组下标限额判定：只有会解析成数组路径的名字才查下标。"""
    if not re.fullmatch(r"[^[]+(?:\[[^\]]+\])*(?:\[\])?", fieldname):
        return False
    for match in re.finditer(r"\[(\d+)\]", fieldname):
        if int(match.group(1)) > limit:
            return True
    return False


# ── 主解析器 ─────────────────────────────────────────────────


async def parse_multipart_upload(
    content_type: str | None,
    has_body: bool,
    stream: AsyncIterator[bytes],
) -> UploadOutcome:
    """POST /blobs 的上传解析入口（单文件字段 `file`）。

    `content_type` = 请求的 Content-Type 头原值；`has_body` = 有
    content-length 或 transfer-encoding（先于 multipart 类型判定）。
    **从不抛**——错误都在 outcome.error，由 `upload_error_to_exception`
    映射成 HTTP 异常族。
    """
    # 无体/非 multipart 跳过（无文件无错）
    if not has_body or content_type is None:
        return UploadOutcome()
    # type 提取：取 `;` 前的 media type，用 `trim_text` 去两端空白后小写——
    # `trim_text` 的空白集与 Python `str.strip` 不同（StrWhiteSpace 25 码位）
    mime_type = trim_text(content_type.split(";", 1)[0]).lower()
    if not mime_type.startswith("multipart/"):
        return UploadOutcome()
    con_type = _parse_content_type(content_type)
    if con_type is None:
        # content-type 解析失败
        return UploadOutcome(error=UploadError(message="Malformed content type"))
    if con_type["type"] != "multipart" or con_type["subtype"] != "form-data":
        # multipart/* 非 form-data → 纯错误（漏过 → 500）
        return UploadOutcome(
            error=UploadError(message=f"Unsupported content type: {content_type}")
        )
    boundary = con_type["params"].get("boundary")
    if not isinstance(boundary, str):
        # 无 boundary → 纯错误（映射为 400 "Multipart: Boundary not found"）
        return UploadOutcome(
            error=UploadError(message="Multipart: Boundary not found")
        )
    pattern = b"\r\n--" + boundary.encode("latin-1", errors="replace")

    # ── 状态（multipart 状态机）──
    parts = -1  # parts 从 -1 起
    fields_count = 0
    files_count = 0
    current_part: dict[str, Any] | None = None
    current_kind: str | None = None  # "file" | "field" | None（skipPart/丢弃态）
    tmp_path: str | None = None
    tmp_handle: Any = None
    stored_file: ParsedUploadFile | None = None
    file_size = 0
    field_value = bytearray()
    field_size = 0
    part_truncated = False
    outcome_error: UploadError | None = None
    complete = False  # 结语已见，后续字节丢弃

    def _open_tmp(originalname: str) -> None:
        nonlocal tmp_path, tmp_handle
        fd, path = tempfile.mkstemp(
            prefix="asset-center-blob-",
            suffix=_extname(originalname),
            dir=tempfile.gettempdir(),
        )
        tmp_path = path
        tmp_handle = os.fdopen(fd, "wb")

    async def _close_tmp(remove: bool) -> None:
        nonlocal tmp_path, tmp_handle
        if tmp_handle is not None:
            try:
                tmp_handle.close()
            except OSError:
                pass
            tmp_handle = None
        if remove and tmp_path is not None:
            try:
                # Why: unlink 是阻塞系统调用，挪线程避免卡住唯一的事件循环。
                await asyncio.to_thread(os.unlink, tmp_path)
            except OSError:
                pass
        tmp_path = None

    async def _fail(error: UploadError) -> UploadOutcome:
        nonlocal outcome_error
        if outcome_error is None:
            outcome_error = error
            await _close_tmp(remove=True)
        return UploadOutcome(file=stored_file, error=outcome_error)

    def _parse_headers(header_bytes: bytes) -> UploadError | dict[str, list[str]]:
        """部件头块 → {name: [values]}；坏行 → UploadError（16KB / 2000 对上限
        在流侧检查，这里逐行按头部语法验）。"""
        if len(header_bytes) > _MAX_HEADER_SIZE:
            return UploadError(message="部件头格式非法")
        headers: dict[str, list[str]] = {}
        pair_count = 0
        for raw_line in header_bytes.split(b"\r\n"):
            if not raw_line:
                continue
            if raw_line.startswith(b" ") or raw_line.startswith(b"\t"):
                # obs-fold：并入上一行的值
                if not headers:
                    return UploadError(message="部件头格式非法")
                previous_name = next(reversed(headers))
                headers[previous_name][-1] += _header_value(raw_line)
                continue
            if b":" not in raw_line:
                return UploadError(message="部件头格式非法")
            name_bytes, _, value_bytes = raw_line.partition(b":")
            name = name_bytes.decode("latin-1").lower()
            if not name or _TOKEN_RE.fullmatch(name_bytes) is None:
                return UploadError(message="部件头格式非法")
            # 冒号后的 OWS 跳过
            value_bytes = value_bytes.lstrip(b" \t")
            pair_count += 1
            if pair_count > _MAX_HEADER_PAIRS:
                return UploadError(message="部件头格式非法")
            try:
                value = _header_value(value_bytes)
            except _BadHeader:
                return UploadError(message="部件头格式非法")
            headers.setdefault(name, []).append(value)
        return headers

    def _header_value(value_bytes: bytes) -> str:
        # 头值字符表：{9} ∪ {32..126} ∪ {128..255}；
        # 其余控制符、DEL → 坏头
        for byte in value_bytes:
            if not (byte == 9 or 32 <= byte <= 126 or byte >= 128):
                raise _BadHeader()
        return value_bytes.decode("latin-1")

    def _on_part_headers(header_bytes: bytes) -> UploadError | None:
        """部件头 → 部件判定（文件/表单字段两个处理器）。"""
        nonlocal fields_count, files_count, current_part, current_kind
        parsed = _parse_headers(header_bytes)
        if isinstance(parsed, UploadError):
            current_part = None
            current_kind = None
            return parsed
        headers = parsed
        disposition_raw = headers.get("content-disposition")
        if not disposition_raw:
            current_part = None
            current_kind = None
            return None  # skipPart（无 content-disposition 头）
        disp = _parse_disposition(disposition_raw[0])
        if disp is None or disp["type"] != "form-data":
            current_part = None
            current_kind = None
            return None  # skipPart（非 form-data 的 disposition）
        params = disp["params"]
        part_name = params.get("name") if params.get("name") else None
        filename: str | None = None
        if params.get("filename*") is not None:
            filename = params["filename*"]
        elif params.get("filename"):
            filename = params["filename"]
        if filename is not None:
            filename = _basename44(filename)
        part_type = "text/plain"
        if headers.get("content-type"):
            parsed_type = _parse_content_type(headers["content-type"][0])
            if parsed_type is not None:
                part_type = f"{parsed_type['type']}/{parsed_type['subtype']}"
        part_encoding = headers.get("content-transfer-encoding", ["7bit"])[0].lower()
        # 文件判定 = octet-stream 或 filename 存在（空串也在内）
        if part_type == "application/octet-stream" or filename is not None:
            if files_count == MULTIPART_FIELD_LIMITS["files"]:
                current_part = None
                current_kind = None
                return UploadError(
                    code="LIMIT_FILE_COUNT",
                    message=_MULTIPART_MESSAGES["LIMIT_FILE_COUNT"],
                )
            files_count += 1
            current_kind = "file"
            originalname = (
                _decode_form_data_name(filename)
                if filename is not None
                else None
            )
            if part_name is None:
                return UploadError(
                    code="MISSING_FIELD_NAME",
                    message=_MULTIPART_MESSAGES["MISSING_FIELD_NAME"],
                )
            fieldname = _decode_form_data_name(part_name)
            if len(part_name) > MULTIPART_FIELD_LIMITS["fieldNameSize"]:
                return UploadError(
                    code="LIMIT_FIELD_KEY",
                    message=_MULTIPART_MESSAGES["LIMIT_FIELD_KEY"],
                )
            if not filename:
                # 空文件名（或 basename 后为空）：占用文件预算但静默跳过
                # （空文件名直接跳过数据流）
                current_part = None
                current_kind = None
                return None
            if fieldname != "file":
                # 文件字段名判定：本入口只收 "file"；其余字段名 → 400
                # （"非预期的文件字段 - <field>"，C7 起并入 400 族）
                current_part = None
                current_kind = None
                return UploadError(
                    code="LIMIT_UNEXPECTED_FILE",
                    message=_MULTIPART_MESSAGES["LIMIT_UNEXPECTED_FILE"],
                    field_name=fieldname,
                    filename=originalname,
                )
            current_part = {
                "fieldname": fieldname,
                "originalname": originalname,
                "encoding": part_encoding,
                "mimetype": part_type,
            }
            return None
        # 表单字段部件
        if fields_count == MULTIPART_FIELD_LIMITS["fields"]:
            current_part = None
            current_kind = None
            return UploadError(
                code="LIMIT_FIELD_COUNT",
                message=_MULTIPART_MESSAGES["LIMIT_FIELD_COUNT"],
            )
        fields_count += 1
        current_kind = "field"
        if part_name is None:
            return UploadError(
                code="MISSING_FIELD_NAME",
                message=_MULTIPART_MESSAGES["MISSING_FIELD_NAME"],
            )
        fieldname = _decode_form_data_name(part_name)
        if len(part_name) > MULTIPART_FIELD_LIMITS["fieldNameSize"]:
            return UploadError(
                code="LIMIT_FIELD_KEY",
                message=_MULTIPART_MESSAGES["LIMIT_FIELD_KEY"],
            )
        if (
            len(fieldname.split("[")) - 1
            > MULTIPART_FIELD_LIMITS["fieldNestingDepth"]
        ):
            return UploadError(
                code="LIMIT_FIELD_NESTING",
                message=_MULTIPART_MESSAGES["LIMIT_FIELD_NESTING"],
                field_name=fieldname,
            )
        if _exceeds_array_index_limit(
            fieldname, MULTIPART_FIELD_LIMITS["fieldArrayIndexLimit"]
        ):
            # 本就在 400 族（文案随 field 拼接 " - <field>"）
            return UploadError(
                code="LIMIT_FIELD_ARRAY_INDEX",
                message=_MULTIPART_MESSAGES["LIMIT_FIELD_ARRAY_INDEX"],
                field_name=fieldname,
            )
        current_part = {"fieldname": fieldname}
        return None

    def _feed_part_data(chunk: bytes) -> UploadError | None:
        """部件数据 → 文件流/字段缓冲。"""
        nonlocal file_size, field_size, part_truncated, current_part
        if current_kind == "file" and tmp_handle is not None and current_part is not None:
            remaining = _MULTIPART_FILE_SIZE_LIMIT - file_size
            write_len = min(len(chunk), remaining)
            if write_len > 0:
                tmp_handle.write(chunk[:write_len])
                file_size += write_len
            if file_size == _MULTIPART_FILE_SIZE_LIMIT:
                # 到上限 → LIMIT_FILE_SIZE
                return UploadError(
                    code="LIMIT_FILE_SIZE",
                    message=_MULTIPART_MESSAGES["LIMIT_FILE_SIZE"],
                    field_name=current_part["fieldname"],
                    filename=current_part["originalname"],
                )
            return None
        if current_kind == "field":
            remaining = _MULTIPART_DEFAULT_FIELD_SIZE - field_size
            write_len = min(len(chunk), remaining)
            if write_len > 0:
                field_value.extend(chunk[:write_len])
                field_size += write_len
            if field_size == _MULTIPART_DEFAULT_FIELD_SIZE:
                part_truncated = True
            return None
        return None

    def _end_part() -> UploadError | None:
        """部件结束：file 落盘收尾 / field 提交。"""
        nonlocal stored_file, field_size, part_truncated, current_part
        if current_part is None:
            return None
        if current_kind == "file" and tmp_handle is not None:
            tmp_handle.flush()
            size = os.fstat(tmp_handle.fileno()).st_size
            stored_file = ParsedUploadFile(
                fieldname=current_part["fieldname"],
                originalname=current_part["originalname"],
                encoding=current_part["encoding"],
                mimetype=current_part["mimetype"],
                size=size,
                path=tmp_path or "",
                filename=os.path.basename(tmp_path) if tmp_path else "",
            )
            current_part = None
            return None
        if current_kind == "field":
            value_truncated = part_truncated
            field_value.clear()
            field_size = 0
            part_truncated = False
            fieldname = current_part["fieldname"]
            current_part = None
            if value_truncated:
                return UploadError(
                    code="LIMIT_FIELD_VALUE",
                    message=_MULTIPART_MESSAGES["LIMIT_FIELD_VALUE"],
                    field_name=fieldname,
                )
            return None
        return None

    # ── 流式状态机 ────────────────────────────────────────────
    # 预写 "\r\n" 后按模式遍历；每处模式匹配（含结语边界）++parts
    # （parts 从 -1 起）；匹配后两字节判定："\r\n" 真边界 / "--" 结语 /
    # 其他假边界（当前部件在此截断并提交）。

    def _find_header_end(data: bytearray) -> tuple[int, UploadError | None]:
        """头部块终止符搜索：找第一个 ``\\r\\n\\r\\n``；之前若出现裸 ``\\n``
        （未跟 ``\\r``）或头部超 16KB → 部件头格式非法。找不到回 -1
        （等下一块）。"""
        terminator = data.find(b"\r\n\r\n")
        if terminator != -1:
            if terminator > _MAX_HEADER_SIZE:
                return -1, UploadError(message="部件头格式非法")
            for index in range(terminator):
                if data[index] == 0x0A and (
                    index == 0 or data[index - 1] != 0x0D
                ):
                    return -1, UploadError(message="部件头格式非法")
            return terminator, None
        if len(data) > _MAX_HEADER_SIZE + 4:
            return -1, UploadError(message="部件头格式非法")
        for index in range(len(data)):
            if data[index] == 0x0A and (index == 0 or data[index - 1] != 0x0D):
                return -1, UploadError(message="部件头格式非法")
        return -1, None

    data = bytearray(b"\r\n")  # 预写 "\r\n"，让首边界可匹配
    in_header = False  # 真边界已消费、正在攒部件头（头可能横跨多个 chunk）
    try:
        async for chunk in stream:
            data.extend(chunk)
            while True:
                if outcome_error is not None or complete:
                    data.clear()
                    break
                if in_header:
                    header_end, header_error = _find_header_end(data)
                    if header_error is not None:
                        return await _fail(header_error)
                    if header_end == -1:
                        break
                    header_bytes = bytes(data[:header_end])
                    del data[: header_end + 4]
                    error = _on_part_headers(header_bytes)
                    if error is not None:
                        return await _fail(error)
                    if (
                        current_kind == "file"
                        and tmp_handle is None
                        and current_part is not None
                    ):
                        _open_tmp(current_part["originalname"])
                    in_header = False
                    continue
                match_index = data.find(pattern)
                if match_index == -1:
                    # 结尾可能藏着半个模式——保底留 len(pattern)+2 字节等下一块
                    keep = len(pattern) + 2
                    if len(data) > keep:
                        deliver = bytes(data[: len(data) - keep])
                        del data[: len(data) - keep]
                        error = _feed_part_data(deliver)
                        if error is not None:
                            return await _fail(error)
                    break
                after = match_index + len(pattern)
                if len(data) < after + 2:
                    # 判定字节不足，等下一块
                    break
                next_two = bytes(data[after : after + 2])
                deliver = bytes(data[:match_index])
                if next_two in (b"\r\n", b"--"):
                    del data[: after + 2]
                else:
                    del data[:after]
                if deliver:
                    error = _feed_part_data(deliver)
                    if error is not None:
                        return await _fail(error)
                parts += 1  # 每个边界匹配 ++parts（结语也在内）
                if parts == _MULTIPART_PARTS_LIMIT:
                    return await _fail(
                        UploadError(
                            code="LIMIT_PART_COUNT",
                            message=_MULTIPART_MESSAGES["LIMIT_PART_COUNT"],
                        )
                    )
                if next_two == b"--":
                    # 结语：收尾当前部件，完形；
                    # 后续字节丢弃
                    data.clear()
                    error = _end_part()
                    if error is not None:
                        return await _fail(error)
                    complete = True
                    break
                if next_two == b"\r\n":
                    # 真边界：收尾上一部件，进入下一部件头
                    error = _end_part()
                    if error is not None:
                        return await _fail(error)
                    # parts 到上限后不再解析部件头（到上限已在上面 return，
                    # 这里是保险）
                    if parts >= _MULTIPART_PARTS_LIMIT:
                        current_part = None
                        current_kind = None
                        continue
                    in_header = True
                    continue
                # 假边界（模式后既非 \r\n 也非 --）：当前部件在此截断并提交，
                # 后续数据丢弃
                error = _end_part()
                if error is not None:
                    return await _fail(error)
                current_part = None
                current_kind = None
                continue
        # EOF：没看到结语 → 纯错误 "表单意外结束"（映射为 400
        # "Multipart: 表单意外结束"）；中止时把已上传文件从盘上
        # 移除、file 不设（file=None + error）。
        if outcome_error is not None:
            return UploadOutcome(file=stored_file, error=outcome_error)
        if not complete:
            await _close_tmp(remove=True)
            return UploadOutcome(
                file=None,
                error=UploadError(message="表单意外结束"),
            )
        return UploadOutcome(file=stored_file, error=None)
    finally:
        # 成功路径 tmp 留给 uploadBlob rename；错误路径 _fail 已删
        if tmp_handle is not None:
            try:
                tmp_handle.close()
            except OSError:
                pass
            tmp_handle = None


class RawUploadError(Exception):
    """400/413 开关表外**原样漏过**的上传错误（如 "Unsupported content
    type: ..." 这类 content-type 错误）——非本产品异常族，路由
    `_error_response` 记 warn + 500 internal_error 信封。

    Why 是个 Exception 而不是把 `UploadError` dataclass 直接 raise：Python
    不允许 raise 非 BaseException——直接 raise 那个 dataclass 实际抛出的是
    `TypeError: exceptions must derive from BaseException`，出网一致但 warn
    日志丢真实文案。包装后 warn 带的是真错误
    （如 `Unsupported content type: multipart/mixed; ...`）。
    """

    def __init__(self, upload_error: UploadError) -> None:
        super().__init__(
            f"{upload_error.code or 'Error'}: {upload_error.message}"
        )
        self.upload_error = upload_error


def upload_error_to_exception(error: UploadError) -> BaseException:
    """上传错误 → HTTP 异常族的映射：可映射的翻成资产中心异常族；
    开关表外**原样漏过**（`RawUploadError` → warn + 500 internal_error 信封）。"""
    from canvas.asset_center.error_envelope import (
        BadRequestError,
        PayloadTooLargeError,
    )

    if error.message == _MULTIPART_MESSAGES["LIMIT_FILE_SIZE"]:
        return PayloadTooLargeError(error.message)
    if error.message in _TRANSFORMABLE_400_MESSAGES:
        message = (
            f"{error.message} - {error.field_name}"
            if error.field_name is not None
            else error.message
        )
        return BadRequestError(message)
    if error.message == "Multipart: Boundary not found":
        return BadRequestError(error.message)
    if error.message in _MULTIPART_PREFIX_MESSAGES:
        return BadRequestError(f"Multipart: {error.message}")
    return RawUploadError(error)
