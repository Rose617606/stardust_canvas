"""资产中心小工具（附件元数据映射与 path 族辅助函数）。

| 符号 | 职责 |
|---|---|
| `content_type_for_filename` | 按扩展名给出 Content-Type |
| `parse_attachment_id_from_blob_path` | 从 blobPath 取附件 id |
| `map_vault_metadata_to_attachment_meta` | vault 元数据映射成附件元数据 |
| `read_non_empty_string` | trim 后非空才算有效字符串 |
| `js_is_absolute_win32` | win32 绝对路径判据 |
| `js_path_join` | win32 路径拼接 |
| `js_path_resolve` | win32 路径解析 |
| `path_extname` | win32 扩展名提取 |
| `decode_form_data_filename` | multipart 文件名解码 |

关键语义：

- MIME 表由 `mime-types` 包的 `lookup()` 按附件扩展白名单生成。
  `jsonl` 特判在查表**之前**。表外扩展一律 `application/octet-stream`——
  与 mime-db 全表不一致，仅当数据绕过封面校验直写 DB（封面必须 image kind）
  时才可见（记录项）。
- `parse_attachment_id_from_blob_path` 用 **posix** basename：
  入库的 blobPath 恒为 `attachments/<id>.<ext>`（正斜杠），不随平台变。
- `read_non_empty_string` 的 trim 是 **JS trim**（`canvas.value_semantics.trim_text`），
  不是 Python `str.strip`（两者的空白集不同）。
"""

from __future__ import annotations

import ntpath
import os
import posixpath
from typing import Any

from canvas.text_units import char_codes, slice_text
from canvas.value_semantics import trim_text

# MIME 表由 `mime-types` 包的 `lookup()` 按附件扩展白名单生成。
MIME_TYPES_V3: dict[str, str] = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "gif": "image/gif",
    "heic": "image/heic",
    "heif": "image/heif",
    "mp4": "video/mp4",
    "webm": "video/webm",
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
    "m4a": "audio/mp4",
    "ogg": "audio/ogg",
    "txt": "text/plain",
    "md": "text/markdown",
    "json": "application/json",
    "yaml": "text/yaml",
    "yml": "text/yaml",
    "csv": "text/csv",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "ppt": "application/vnd.ms-powerpoint",
    "pot": "application/vnd.ms-powerpoint",
    "potx": "application/vnd.openxmlformats-officedocument.presentationml.template",
    "pps": "application/vnd.ms-powerpoint",
    "ppsx": "application/vnd.openxmlformats-officedocument.presentationml.slideshow",
    "pptm": "application/vnd.ms-powerpoint.presentation.macroenabled.12",
    "potm": "application/vnd.ms-powerpoint.template.macroenabled.12",
    "ppsm": "application/vnd.ms-powerpoint.slideshow.macroenabled.12",
    "doc": "application/msword",
    "dot": "application/msword",
    "wps": "application/vnd.ms-works",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "dotx": "application/vnd.openxmlformats-officedocument.wordprocessingml.template",
    "docm": "application/vnd.ms-word.document.macroenabled.12",
    "dotm": "application/vnd.ms-word.template.macroenabled.12",
    "xls": "application/vnd.ms-excel",
    "xlt": "application/vnd.ms-excel",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "xltx": "application/vnd.openxmlformats-officedocument.spreadsheetml.template",
    "xlsb": "application/vnd.ms-excel.sheet.binary.macroenabled.12",
    "xlsm": "application/vnd.ms-excel.sheet.macroenabled.12",
    "xltm": "application/vnd.ms-excel.template.macroenabled.12",
    "pdf": "application/pdf",
}

JSONL_CONTENT_TYPE = "application/x-ndjson; charset=utf-8"
OCTET_STREAM_CONTENT_TYPE = "application/octet-stream"


def content_type_for_filename(filename: str) -> str:
    """按扩展名给出 Content-Type：jsonl 特判、查表、表外回 octet-stream。"""
    from canvas.asset_center.attachment_validator import extension_of

    extension = extension_of(filename)
    if extension == "jsonl":
        return JSONL_CONTENT_TYPE
    from_database = MIME_TYPES_V3.get(extension)
    if isinstance(from_database, str):
        return from_database
    return OCTET_STREAM_CONTENT_TYPE


def parse_attachment_id_from_blob_path(blob_path: str) -> str:
    """从 blobPath 取附件 id：posix basename 去掉最后一个点之后的部分。"""
    base = posixpath.basename(blob_path)
    dot_index = base.rfind(".")
    return base if dot_index == -1 else base[:dot_index]


def read_non_empty_string(value: Any) -> str | None:
    """非字符串回 None；JS trim 后为空回 None，否则回 trim 结果。"""
    if not isinstance(value, str):
        return None
    trimmed = trim_text(value)
    return trimmed if len(trimmed) > 0 else None


def map_vault_metadata_to_attachment_meta(input_: dict[str, Any]) -> dict[str, Any]:
    """把 vault 元数据映射成附件元数据：只搬非空 prompt，否则空表。"""
    metadata = input_.get("metadata")
    if not isinstance(metadata, dict):
        metadata = {}
    prompt = read_non_empty_string(metadata.get("prompt"))
    if not prompt:
        return {}
    return {"prompt": prompt}


def js_is_absolute_win32(path_value: str) -> bool:
    """win32 绝对路径判据：首个字符是 `/` 或 `\\`，或 `[A-Za-z]:` 后跟分隔符；
    非字符串/空串回假。"""
    if not isinstance(path_value, str) or len(path_value) == 0:
        return False
    first = path_value[0]
    if first in ("/", "\\"):
        return True
    return (
        len(path_value) > 2
        and path_value[0].isascii()
        and path_value[0].isalpha()
        and path_value[1] == ":"
        and path_value[2] in ("/", "\\")
    )


def js_path_join(*parts: str) -> str:
    """win32 路径拼接：段内 `/` 也归一成 `\\`，不解析 `..`。

    Why 不是 `os.path.join` 直用：`path.join` 会把**段内**的 `/` 也归一成
    `\\`，而 `ntpath.join` 只处理段间；且拼接**不解析** `..`（只有 resolve 才
    解析）——两个语义都不能拿 `normpath` 混过去。调用方的段都是普通名字（无点
    段），段内混斜杠来自用户输入的 workspacePath（如 `C:/ws`）。
    """
    return ntpath.join(*parts).replace("/", "\\")


def js_path_resolve(*parts: str) -> str:
    """win32 路径解析：空串/无参回 cwd，相对路径按 cwd 解析。

    Why 自写而不是 `os.path.abspath`：测试钉住了 `attachments/C:/evil.png`
    这一格——中间的 `C:` 段当**普通目录名**接进结果
    （`<root>\\attachments\\C:\\evil.png`）；`ntpath.join + normpath`
    对普通段落行为相同；abspath 还会碰 CWD，与「逐段从左往右」的口径不同。

    完整契约（按目标语义与测试钉住）：
    ① 空串/无参 → cwd；② **裸相对**（`relvault`/`a/b`）→ **cwd 拼接**
    （初版裸相对原样返回时，`workspaceRootForVault` 传相对路径会让富化静默
    失效）；③ 根式无盘符（`/foo`/`\\foo`）→ 取 cwd 盘符；④ 盘符相对
    （`C:foo`）→ 该盘根上解析（`C:\\foo`）。单参调用点（`upload_service.py`
    的 `create_entity_from_paths` 的 `wsRoot`）依赖 ②：调用方是单参、无
    isAbsolute 守卫——相对值必须按 cwd 解析。
    """
    joined = os.path.join(*parts)
    resolved = os.path.normpath(joined)
    if resolved == "":
        return os.path.normpath(os.getcwd())
    drive, tail = os.path.splitdrive(resolved)
    if drive and not tail:
        # 只有盘符（"C:"）→ Node 回 "C:\\"
        return drive + "\\"
    if drive and not tail.startswith(("\\", "/")):
        # 盘符相对（"C:foo"）→ 按进程的**每盘当前目录**解析：Node 走
        # GetFullPathNameW（libuv），`os.path.abspath` 走同一条 Win32 调用
        # （探针核过：父进程 chdir 到 C: 盘又离开后，两侧都给
        # "C:\\<每盘当前目录>\\foo"；隐藏的 "=C:" 变量 os.environ 看不见，
        # 只有这条调用读得到）
        return os.path.abspath(resolved)
    if not os.path.isabs(resolved):
        # 裸相对 → 以进程 cwd 为起点（Node 核过 "cwd\\relvault"）
        return os.path.normpath(os.path.join(os.getcwd(), resolved))
    if not drive:
        # 根式无盘符（"/foo"/"\\foo"）→ 取 cwd 盘符（lib/path.js：resolvedDevice
        # 为空串 → 用 cwd 的 device；Node 核过 "D:\\foo"）
        return os.path.splitdrive(os.getcwd())[0] + resolved
    return resolved


def decode_form_data_filename(originalname: str) -> str:
    """解回 form-data 头 filename 值的原始 UTF-8 字节。

    Why 这个函数的形状：multipart 解析器把 filename 的**原始字节**按 latin1
    解成一串「每字节一码元」的文本（UTF-8 名变成乱码），上传入口需要把它
    解回 UTF-8。做法：每个码元截到低 8 位，再按 UTF-8 解码、对非法序列回
    U+FFFD——`ord(c) & 0xFF` 截低 8 位，`errors="replace"` 出替换符。
    """
    raw_bytes = bytes(ord(character) & 0xFF for character in originalname)
    return raw_bytes.decode("utf-8", errors="replace")


# ── `path.extname` 等价物 ────────────────────────────────────────────────
#
# **Why 它住在这里**：扩展名分派族（预览的 `?w=` 分支与后续引用方）都按扩展名
# 走同一套判据，各写一份就是多个写者。这里与 `js_path_join` / `js_path_resolve` /
# `js_is_absolute_win32` 同住，是 node:path 这一族的家。

# 遍历只看 `/`、`\`、`.` 三个 ASCII 字符，所以逐**码元**比较是安全的。
_SLASH_CODES = frozenset({0x2F, 0x5C})  # "/"、"\\"
_DOT_CODE = 0x2E  # "."

# 扩展名判据用例表（win32 语义；55 条，逐条与目标行为一致）。
#
# ⚠️ **条目数是 55**：之前按「56 例」记过，逐条核对是 55 条且无重复输入；本表按
# 量出来的数记。
JS_PATH_EXTNAME_CASES: tuple[tuple[str, str], ...] = (
    ("", ""),
    (".", ""),
    ("..", ""),
    ("...", "."),
    (".gitignore", ""),
    (".env", ""),
    (".a.b", ".b"),
    ("a", ""),
    ("a.", "."),
    ("a..", "."),
    ("a..b", ".b"),
    ("a.b", ".b"),
    ("a.b.c", ".c"),
    ("a.tar.gz", ".gz"),
    ("a.PDF", ".PDF"),
    ("a.PdF", ".PdF"),
    ("noext", ""),
    ("dir.d/file", ""),
    ("dir.d\\file", ""),
    ("dir/file.txt", ".txt"),
    ("dir\\file.txt", ".txt"),
    ("C:\\ws\\a.md", ".md"),
    ("C:/ws/a.md", ".md"),
    ("C:\\ws\\.env", ""),
    ("C:\\ws\\a.", "."),
    ("C:\\ws\\a", ""),
    ("C:\\ws\\", ""),
    ("C:\\ws", ""),
    ("/", ""),
    ("\\", ""),
    ("a/", ""),
    ("a\\", ""),
    ("x/y/z.mid", ".mid"),
    ("x.y\\z", ""),
    ("..foo", ".foo"),
    ("a b.c d", ".c d"),
    ("中文.md", ".md"),
    ("中文", ""),
    ("a.中", ".中"),
    (".hidden.md", ".md"),
    ("a/.hidden", ""),
    ("a\\..\\b.md", ".md"),
    ("z.a/b", ""),
    (".a/b", ""),
    ("..a/b.c", ".c"),
    ("trail. ", ". "),
    (" x.md", ".md"),
    ("x.md ", ".md "),
    ("UPPER.MD", ".MD"),
    ("C:", ""),
    ("C:a", ""),
    ("\\\\server\\share\\f.txt", ".txt"),
    ("x.y.z.w", ".w"),
    ("a.\\b", ""),
    ("a/b.", "."),
)


def path_extname(path_value: Any) -> str:
    r"""win32 扩展名提取。

    判据三条——前导点不算、尾点不算、仅最后分隔符之后的点才算——与
    `canvas/asset_center/attachment_validator.py` 的 `_js_extname` 同口径。

    ⚠️ **不能换成 `os.path.splitext`**——用例表那 55 例里差 2 格
    （按目标语义核对）：

    | 输入 | 本函数 | `os.path.splitext` |
    |---|---|---|
    | `"..foo"` | `".foo"` | `""` |
    | `"..."` | `"."` | `""` |

    两格都是"basename 以点开头、且那不是唯一的点"。判据（本函数变量）：
    `pre_dot_state == 1` 且 `start_dot == end - 1` 且 `start_dot == start_part + 1`
    ——**只有"点在 basename 的首位**（`start_part + 1`）**且是最后一个点**"
    才整名当基名回空串（`.gitignore`）；`..foo` 的首位是第一个点、最后一个是
    第二个，两个条件不同时成立，于是回 `.foo`。

    ⚠️ 另一个近同符号是 `vault.detect_file_type`——**那是"整个字符串的最后一个
    点"、不是 `path.extname`**，`a.b/c` 在它眼里是 `.b/c`。两者不可互换。

    遍历走 **UTF-16 码元**（`char_codes`）而不是 Python 的码点——
    `end = index + 1` 这个下标会随索引基准改变单位（`"a.😀"` 是按码元扫才对）。
    非字符串回空串（从宽：调用方拿空串走兜底，不让类型错误炸穿这一层）。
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

