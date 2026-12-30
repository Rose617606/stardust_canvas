r"""文件读与列目录的服务面：列表、递归媒体遍历、汇总、冲突探测与文本读取。

本模块的排序、数字解析、URI 编码与错误格按 JavaScript 语义实现。三处 JS 与
Python 语义不同、且会改变结果的地方：

1. **名称排序**：本模块用 Python 码位序（`A` < `a`）——ASCII 小写/同大小写名字
   下与 ICU 排序一致；大小写混排的次序不同，接口不承诺 ICU 口径。
2. **mtime 精度**：`st_mtime_ns / 1e9` 直接给秒浮点。整秒 mtime 无精度损失；
   亚毫秒时间戳只在最末位 ulp 可能差。
3. **UTF-8 解码**：本模块用 `errors="replace"`（非法字节换成 U+FFFD），
   不抛异常——二进制文件按可读文本返回 200，而不是把读路由炸成 500。

## 两条"读路由带幂等写副作用"

- `list_files` / `list_dirs` 体内先 `fs.mkdir(baseDir, {recursive: true})`：
  工作区根不存在时这两条 GET 会**建出它**。幂等，是接口契约的一部分。
"""

from __future__ import annotations

import errno
import logging
import os
import stat as stat_module
import urllib.parse
from pathlib import Path
from typing import Any

from canvas import internal_storage

logger = logging.getLogger(__name__)

# ── 常量：扩展名表与工作区判据 ─────────────────────────────────────────

MEDIA_EXTENSIONS: dict[str, str] = {
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".webp": "image",
    ".gif": "image",
    ".bmp": "image",
    ".svg": "image",
    ".heic": "image",
    ".heif": "image",
    ".mp4": "video",
    ".mov": "video",
    ".avi": "video",
    ".mkv": "video",
    ".webm": "video",
    ".mp3": "audio",
    ".wav": "audio",
    ".aac": "audio",
    ".flac": "audio",
    ".ogg": "audio",
    ".m4a": "audio",
    ".txt": "text",
    ".md": "text",
    ".json": "text",
    ".pdf": "file",
    ".docx": "file",
    ".csv": "file",
    ".xlsx": "file",
    ".pptx": "file",
    ".htable": "file",
}

# 先写六条字面量、再展开 MEDIA_EXTENSIONS（后者覆盖不了前六条的名字，顺序无关；
# 合并后的键集就是扩展名表全集）。
EXT_TYPE_MAP: dict[str, str] = {
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".webp": "image",
    ".mp4": "video",
    ".mov": "video",
    ".avi": "video",
    ".mp3": "audio",
    ".wav": "audio",
    ".m4a": "audio",
    **MEDIA_EXTENSIONS,
}

# MEDIA_EXTENSIONS 里值为 image/video/audio 的键。
SCAN_MEDIA_EXTENSIONS: frozenset[str] = frozenset(
    extension
    for extension, media_type in MEDIA_EXTENSIONS.items()
    if media_type in ("image", "video", "audio")
)

# 汇总/遍历时整棵跳过的目录名。
WORKSPACE_SUMMARY_IGNORED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        *internal_storage.INTERNAL_DIR_NAMES,
        "cache",
        "node_modules",
        "thumbnails",
        "trash",
    }
)

# `scan_media_files` 的递归深度上限：根＝0，最多再下钻 8 层。
# Why 是 8：与 `canvas/mention_search.py` 的 `MAX_DEPTH` 同值——项目目录常见的
# `素材/<子类>/<日期>/…` 远到不了；再深多半是缓存或误放。它同时是防环的第二道
# （第一道是符号链接/目录联结不跟），即使遇到 bind mount 之类的怪环也不会无限下钻。
SCAN_MEDIA_MAX_DEPTH: int = 8

# 需要 HEIC 特判的后缀。
HEIC_EXTENSIONS: frozenset[str] = frozenset({".heic", ".heif"})

# `.stardust/` 下两条可读白名单：tables/<id>.htable 与 texts/<name>.md。
STARDUST_TABLE_PATH_RE = internal_storage.internal_relative_path_regex(
    r"tables/[A-Za-z0-9_-]+\.htable"
)
STARDUST_TEXTS_PATH_RE = internal_storage.internal_relative_path_regex(
    r"texts/[^\\/]+\.md"
)

# 文件服务 URL 前缀；完整形状（`/files/` + `encode_path(path)`）见
# `serve_file_url`。
SERVE_FILE_URL_PREFIX = "/files/"


class PathTraversalDetectedError(Exception):
    """路径越界。message 固定为 `检测到路径越界`，**没有**相对路径
    尾巴；调用方只看到这一句。"""


class StardustPathRestrictedError(Exception):
    """`.stardust/` 下的受限路径不可读（403）。"""


class ReadContentNotFoundError(Exception):
    """读内容失败（404）。message 固定为 `文件不存在：<relPath>`；
    **任何** read 错误都收进这一格。"""


# ── 值语义原语 ─────────────────────────────────────────────────────────

# 空白表：比 Python `str.strip` 少 U+001C-001F / U+0085、多 U+00A0；
# `_JS_WHITESPACE` 按这张表实现。
_JS_WHITESPACE = "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"


def js_parse_int(value: Any) -> int | None:
    """JS `parseInt(value, 10)`；读不出数字回 `None`（= NaN）。

    调用方用它解析 `limit` 查询参数。三条与 `int()` 不同的地方各自对应一个
    真实输入：

    1. **前缀截断**：`"3x"` → 3、`"1.5"` → 1、`"0x10"` → **0**（radix 10，
       `x` 不是十进制数字就停）；
    2. **前导空白**：JS 先跳 StrWhiteSpaceChar，`"  -3"` → -3；
    3. **数组强转**：查询参数给两次（`?limit=3&limit=5`）在查询串解析里是数组，
       JS 会先 `String(["3","5"])` = `"3,5"` 再解析 → **3**。
    """
    if isinstance(value, list):
        text = ",".join(str(item) for item in value)
    else:
        text = str(value)
    index = 0
    length = len(text)
    while index < length and text[index] in _JS_WHITESPACE:
        index += 1
    sign = 1
    if index < length and text[index] in "+-":
        if text[index] == "-":
            sign = -1
        index += 1
    digits_start = index
    while index < length and "0" <= text[index] <= "9":
        index += 1
    if index == digits_start:
        return None
    # JS parseInt 把十进制数字**收进 float64**（真跑：parseInt("9"*20) === 1e20，
    # 不是精确整数）——Python int 无上界，所以这里必须先过一遍 float 再取整，
    # 否则超 2^53 的输入两边数值不等。
    return sign * int(float(text[digits_start:index]))


def encode_uri_component(text: str) -> str:
    """JS `encodeURIComponent`：除 `A-Z a-z 0-9 - _ . ! ~ * ' ( )` 外全部
    UTF-8 百分号编码（大写十六进制）。"""
    return urllib.parse.quote(text, safe="-_.!~*'()")


def encode_path(path: str) -> str:
    """路径编码：按 `/` 切段，每段走 `encodeURIComponent` 再拼回。

    Why 先按 `/` 切：Windows 上 `path.relative` 给出**反斜杠**，反斜杠切不动 →
    整个串被当成**一个段**编码（`a%5Cb.png`）——这是该编码定义下应有的形状。
    ★ 工作区出口 `list_files` 先用 `_to_posix_relative` 归一再调本函数。
    """
    return "/".join(encode_uri_component(part) for part in path.split("/"))


def serve_file_url(relative_path: str) -> str:
    """文件服务 URL：`/files/` + `encode_path(path)`。"""
    return f"{SERVE_FILE_URL_PREFIX}{encode_path(relative_path)}"


# ── 路径判据（**纯词法**，与 media_files.safe_resolve 不同）─────────────────

def _workspace_safe_resolve(base_dir: str, relative_path: Any) -> str:
    """把工作区相对路径解析成绝对路径；越界一律拒。

    判据是 `path.relative` 的分量判（`..` 前缀或绝对路径 → 拒），不是字符串前缀。
    越界与非字符串输入都抛 `PathTraversalDetectedError`——调用方看到的是同一句
    终点错误 `检测到路径越界`。

    ⚠️ 与 `media_files.safe_resolve` **故意不同**：那条路由在词法判据之后多了一层
    realpath 加固（reparse point 逃逸），本模块不加那层，保持**纯词法**语义。
    """
    try:
        resolved = os.path.normpath(os.path.join(str(base_dir), relative_path))
        relative = os.path.relpath(resolved, str(base_dir))
    except (ValueError, TypeError):
        # ValueError：跨盘符（`os.path.relpath("C:\\x", "D:\\ws")` 抛），等同于
        # `path.win32.relative` 的"绝对路径"分支 → 拒。TypeError：非字符串输入，
        # `path.resolve` 抛错后同样收进这一格。
        raise PathTraversalDetectedError("检测到路径越界") from None
    if relative.startswith("..") or os.path.isabs(relative):
        raise PathTraversalDetectedError("检测到路径越界")
    return resolved


def _files_safe_resolve(base_dir: str, relative_path: Any) -> str:
    """上面那层的 catch-all 包装：任何越界输入都归一成同一句错误。"""
    return _workspace_safe_resolve(base_dir, relative_path)


# ── 文件/目录列 ─────────────────────────────────────────────────────────

def _rglob(directory: str) -> list[str]:
    """递归列文件，目录读失败静默回空。

    Why 不跳过隐藏文件：`list_files` 只在**顶层**跳过 `.` 开头，递归段里
    **不跳**——`folder/.secret.png` 会进结果。这是接口契约，不"顺手修"。
    符号链接的目录/文件不进结果（dirent 的 isFile/isDirectory 对链接回 false，
    `follow_symlinks=False` 即该判据）。
    """
    results: list[str] = []
    try:
        entries = list(os.scandir(directory))
    except OSError:
        return results
    for entry in entries:
        if entry.is_dir(follow_symlinks=False):
            results.extend(_rglob(entry.path))
        elif entry.is_file(follow_symlinks=False):
            results.append(entry.path)
    return results


def list_files(
    base_dir: str,
    type_filter: Any,
    sort: Any,
) -> dict[str, Any]:
    """列工作区文件与目录。返回 `{files, folders}`。

    - `type` / `sort` 传**数组**（查询参数重复）时的行为：type 数组恒真、
      与任何 `fileType` 都不等 → 全部被滤掉；sort 数组既不等于 "time" 也不等于
      "name" → 不排序（readdir 序）。
    - `sort` 为 "time"/缺席 → mtime 降序；"name" → 按名字码位序（见模块头第 1 条）；
      其余值 → 不排序。
    - `folders` 恒为 readdir 序。
    """
    files: list[dict[str, Any]] = []
    folders: list[str] = []
    os.makedirs(base_dir, exist_ok=True)
    try:
        entries = list(os.scandir(base_dir))
    except OSError:
        return {"files": [], "folders": []}
    for entry in entries:
        entry_name = entry.name
        if entry_name.startswith("."):
            continue
        if entry.is_dir(follow_symlinks=False):
            folders.append(entry_name)
            for file_path in _rglob(os.path.join(base_dir, entry_name)):
                extension = os.path.splitext(file_path)[1].lower()
                file_type = EXT_TYPE_MAP.get(extension)
                if file_type is None:
                    continue
                if type_filter and file_type != type_filter:
                    continue
                stat_result = os.stat(file_path)
                relative = _to_posix_relative(os.path.relpath(file_path, base_dir))
                files.append(
                    {
                        "name": os.path.basename(file_path),
                        "path": relative,
                        "type": file_type,
                        "folder": entry.name,
                        "size": stat_result.st_size,
                        "url": serve_file_url(relative),
                        "mtime": stat_result.st_mtime_ns / 1e9,
                    }
                )
        elif entry.is_file(follow_symlinks=False):
            extension = os.path.splitext(entry_name)[1].lower()
            file_type = EXT_TYPE_MAP.get(extension)
            if file_type is None:
                continue
            if type_filter and file_type != type_filter:
                continue
            file_path = os.path.join(base_dir, entry_name)
            stat_result = os.stat(file_path)
            files.append(
                {
                    "name": entry_name,
                    "path": entry_name,
                    "type": file_type,
                    "folder": "",
                    "size": stat_result.st_size,
                    "url": serve_file_url(entry_name),
                    "mtime": stat_result.st_mtime_ns / 1e9,
                }
            )
    if sort == "time" or not sort:
        files.sort(key=lambda file: file["mtime"], reverse=True)
    elif sort == "name":
        files.sort(key=lambda file: file["name"])
    return {"files": files, "folders": folders}


# ── 目录遍历 / 汇总 ─────────────────────────────────────────────────────

def scan_media_files(
    directory: str, limit: int = 3, *, include_mtime: bool = False
) -> list[dict[str, Any]]:
    """扫任意绝对目录**及子目录**的媒体文件，音频优先于视频优先于图片
    （见 `_media_priority`），同级按 mtime 降序，取前 `limit` 个
    （`limit` 可为 0/负数，负数 = 去尾，按 JS `slice` 语义）。

    `include_mtime` 是**本模块新增的 opt-in**（默认 False，基础回体只有
    `{name, absolutePath}`）：首页「最近作品」卡要显示真实修改时间。
    只有显式要详情的消费者（`includeMtime=1`）才多收一个 `mtimeMs`，其余调用点
    的回体形状不变。

    遍历覆盖子目录：子目录里的媒体对项目封面/资产页同样可见；排序与回体形状不变。

    递归口径（本文件的契约）：

    - **全局排序**：整棵树收齐后统一按 (优先级, mtime 降序) 排，不是逐层各取前 N；
      同优先级同 mtime 用规范化绝对路径作稳定 tie-break（readdir 序本就未定义；
      显式定序才可复现）。
    - **深度**：根＝0，最多下钻 `SCAN_MEDIA_MAX_DEPTH` 层。
    - **排除目录**：名字以 `.` 开头的目录与 `WORKSPACE_SUMMARY_IGNORED_DIRS`
      （`cache`/`node_modules`/`thumbnails`/`trash`…）整棵跳过。**文件**不按隐藏名
      过滤——顶层也不过滤，保持一致。
    - **链接**：符号链接与 Windows 目录联结都不跟（`is_symlink` / `is_junction`），
      既避免把链接目标算进本目录，也断掉最常见的环。
    - **读不动的子目录**：记 debug 后跳过该子树（与 `_walk_workspace_media` 同口径）；
      根目录读不动回空表。

    性能：一次 `os.scandir` 深度遍历；只对扩展名命中的文件取
    `DirEntry.stat(follow_symlinks=False)`（Windows 上来自 readdir 缓存；POSIX 每个
    媒体文件仍是一次 stat——排序要 mtime，这是下限），不再"先收路径、再按路径二次
    stat"。
    """
    collected: list[dict[str, Any]] = []
    _collect_media_files(directory, 0, collected)
    if not collected:
        return []
    collected.sort(
        key=lambda item: (
            item["priority"],
            -item["mtime_ns"],
            os.path.normcase(item["file_path"]),
        )
    )
    rows: list[dict[str, Any]] = []
    for item in collected[:limit]:
        row: dict[str, Any] = {
            "name": os.path.basename(item["file_path"]),
            "absolutePath": item["file_path"],
        }
        if include_mtime:
            # `mtime_ns` 是整数纳秒；前端 `Date` 吃毫秒整数。整除不丢精度到毫秒以下
            # （卡上只显示到分钟，也不需要更高精度）。
            row["mtimeMs"] = item["mtime_ns"] // 1_000_000
        rows.append(row)
    return rows


def _collect_media_files(
    directory: str, depth: int, out: list[dict[str, Any]]
) -> None:
    """`scan_media_files` 的递归体：把 `directory` 子树里的媒体文件收进 `out`。

    Why 单独一层而不是内嵌：深度与排除判据要在**每一层**重复判，内嵌递归会把
    契约散进闭包；这里保持"一个入口 = 一份口径"。
    """
    if depth > SCAN_MEDIA_MAX_DEPTH:
        return
    try:
        # 按名字排序：recursive 之后 readdir 序不再够用——同一份盘内容两次要给出
        # 同一顺序，排序是最便宜的做法（后续的全局 sort 是稳定排序，靠它定 tie）。
        with os.scandir(directory) as iterator:
            entries = sorted(iterator, key=lambda entry: entry.name)
    except OSError as error:
        logger.debug("scan_media_files readdir(%s) failed: %s", directory, error)
        return
    for entry in entries:
        try:
            # Why 先判链接：Windows 目录联结在 Python 里不算 symlink，单靠
            # `is_dir(follow_symlinks=False)` 会把它当普通目录下钻，形成环。
            if entry.is_symlink() or entry.is_junction():
                continue
            if entry.is_dir(follow_symlinks=False):
                name = entry.name
                if name.startswith(".") or name in WORKSPACE_SUMMARY_IGNORED_DIRS:
                    continue
                _collect_media_files(entry.path, depth + 1, out)
                continue
            if not entry.is_file(follow_symlinks=False):
                continue
        except OSError as error:
            logger.debug(
                "scan_media_files cannot classify %s: %s", entry.path, error
            )
            continue
        if os.path.splitext(entry.name)[1].lower() not in SCAN_MEDIA_EXTENSIONS:
            continue
        try:
            stat_result = entry.stat(follow_symlinks=False)
        except OSError as error:
            # 遍历期间被删/被占用：滤掉这一条，但留 debug 日志（不静默）。
            logger.debug("scan_media_files stat(%s) failed: %s", entry.path, error)
            continue
        out.append(
            {
                "file_path": entry.path,
                "mtime_ns": stat_result.st_mtime_ns,
                "priority": _media_priority(entry.path),
            }
        )


def _media_priority(file_path: str) -> int:
    """媒体优先级：audio=0、video=1、其余=2（升序排）。"""
    media_type = MEDIA_EXTENSIONS.get(os.path.splitext(file_path)[1].lower())
    if media_type == "audio":
        return 0
    if media_type == "video":
        return 1
    return 2


def summarize_workspace_media_files(directory: str) -> dict[str, dict[str, int]]:
    """汇总工作区媒体数量：`{counts: {image, video, audio, text}}`。
    任何一级 readdir 失败 = 该子树静默省略。"""
    counts: dict[str, int] = {"image": 0, "video": 0, "audio": 0, "text": 0}
    _walk_workspace_media(directory, counts)
    return {"counts": counts}


def _walk_workspace_media(directory: str, counts: dict[str, int]) -> None:
    """`summarize_workspace_media_files` 的递归体。隐藏名与
    `WORKSPACE_SUMMARY_IGNORED_DIRS` 逐级跳过；符号链接不跟不数。"""
    try:
        entries = list(os.scandir(directory))
    except OSError:
        return
    for entry in entries:
        name = entry.name
        if name.startswith(".") or name in WORKSPACE_SUMMARY_IGNORED_DIRS:
            continue
        if entry.is_dir(follow_symlinks=False):
            _walk_workspace_media(entry.path, counts)
            continue
        if not entry.is_file(follow_symlinks=False):
            continue
        media_type = MEDIA_EXTENSIONS.get(os.path.splitext(name)[1].lower())
        if media_type in ("image", "video", "audio", "text"):
            counts[media_type] += 1


# ── 冲突探测（纯 stat）──────────────────────────────────────────────────

def check_conflicts(
    base_dir: str,
    items: list[dict[str, Any]],
    target_dir: Any,
) -> dict[str, Any]:
    """纯 stat 探测 `targetDir`（缺席/空串 → 工作区根）下哪些名字已被占用。
    **不写不读内容**。

    - `targetDir` 越界 → `PathTraversalDetectedError`；
    - 名字非法（缺席/`.`/`..`/含分隔符/含 NUL）→ 该条**不进** conflicts；
      stat 失败（ENOENT 或其它）→ 同样不进。
    """
    target_abs = _files_safe_resolve(base_dir, target_dir) if target_dir else str(base_dir)
    conflicts: list[dict[str, Any]] = []
    for item in items:
        name = item.get("name")
        if (
            not name
            or name in (".", "..")
            or "/" in name
            or "\\" in name
            or "\0" in name
        ):
            continue
        candidate = os.path.join(target_abs, name)
        try:
            stat_result = os.stat(candidate)
        except OSError:
            continue
        conflict: dict[str, Any] = {"name": name}
        # JS 假值判（`item.sourcePath ? {...} : {}`）：""/None 都省略键。
        if item.get("sourcePath"):
            conflict["sourcePath"] = item["sourcePath"]
        conflict["existingKind"] = (
            "folder" if stat_module.S_ISDIR(stat_result.st_mode) else "file"
        )
        conflicts.append(conflict)
    return {"ok": True, "conflicts": conflicts}


# ── 目录树快照 ──────────────────────────────────────────────────────────

def list_dirs(base_dir: str) -> dict[str, Any]:
    """工作区全部（非隐藏、非链接）目录的工作区相对 POSIX 路径，深度优先。
    EACCES 记入 `errors`、其余读失败只记 debug（单个权限墙目录不许清空整棵树）。"""
    dirs: list[str] = []
    errors: list[dict[str, str]] = []
    os.makedirs(base_dir, exist_ok=True)
    _walk_dirs(base_dir, "", dirs, errors)
    result: dict[str, Any] = {"ok": True, "dirs": dirs}
    if errors:
        result["errors"] = errors
    return result


def _walk_dirs(
    base_dir: str, rel_prefix: str, out: list[str], errors: list[dict[str, str]]
) -> None:
    """`list_dirs` 的递归体。"""
    abs_dir = os.path.join(base_dir, rel_prefix) if rel_prefix else str(base_dir)
    try:
        entries = list(os.scandir(abs_dir))
    except OSError as error:
        code = errno.errorcode.get(error.errno, "UNKNOWN")
        if code == "EACCES":
            logger.warning(
                "list_dirs readdir(%s) EACCES — subtree omitted", abs_dir
            )
            errors.append({"path": rel_prefix or "/", "code": code})
        else:
            logger.debug(
                "list_dirs readdir(%s) failed (%s): %s", abs_dir, code, error
            )
        return
    for entry in entries:
        name = entry.name
        if name.startswith("."):
            continue
        if entry.is_symlink():
            continue
        if not entry.is_dir(follow_symlinks=False):
            continue
        child_rel = f"{rel_prefix}/{name}" if rel_prefix else name
        out.append(child_rel)
        _walk_dirs(base_dir, child_rel, out, errors)


# ── 文本内容读 ──────────────────────────────────────────────────────────

def _assert_readable_stardust_path(relative_path: Any) -> None:
    """`.stardust/` 下只有 `tables/<id>.htable` 与 `texts/<name>.md` 可读，其余 403。"""
    normalized = relative_path.replace("\\", "/")
    if internal_storage.split_internal_relative_path(normalized) is None:
        return
    if STARDUST_TABLE_PATH_RE.match(normalized):
        return
    if STARDUST_TEXTS_PATH_RE.match(normalized):
        return
    raise StardustPathRestrictedError(
        internal_storage.internal_path_restriction_message(relative_path)
    )


def read_content(base_dir: str, relative_path: Any) -> str:
    """读 UTF-8 文本。

    三个拒绝/错误格的次序固定：Stardust 403 → 越界 400 → 读失败 404
    （**任何**读失败——包括目录、无权限——都收进 404 那一格）。
    """
    _assert_readable_stardust_path(relative_path)
    abs_path = _files_safe_resolve(base_dir, relative_path)
    try:
        data = Path(abs_path).read_bytes()
    except OSError:
        raise ReadContentNotFoundError(f"文件不存在：{relative_path}") from None
    # errors="replace"：Node 的 readFile utf-8 不抛、按字节换 U+FFFD（模块头第 3 条）。
    return data.decode("utf-8", errors="replace")


# ── 文件类型判（`?w=` 缩略图分支的判据，本地文件服务用）──────────────────

def extension_of(file_path: Any) -> str:
    """取 basename 最后一个点起的小写后缀；没有点 → `""`。先按 `/` 与 `\\`
    归一后取 basename（先 replace 再 split，对 Windows 绝对路径也成立）。"""
    text = str(file_path)
    basename = text.replace("\\", "/").split("/")[-1]
    dot = basename.rfind(".")
    return basename[dot:].lower() if dot >= 0 else ""


def is_heic_file(file_path: Any) -> bool:
    """路径是否 HEIC 后缀。"""
    return extension_of(file_path) in HEIC_EXTENSIONS


def _is_media_type(file_path: Any, media_type: str) -> bool:
    """`is_image_file`/`is_video_file`/`is_audio_file` 的共同实现。"""
    return MEDIA_EXTENSIONS.get(extension_of(file_path)) == media_type


def is_image_file(file_path: Any) -> bool:
    """扩展名属于图片类型。"""
    return _is_media_type(file_path, "image")


def is_video_file(file_path: Any) -> bool:
    """扩展名属于视频类型。"""
    return _is_media_type(file_path, "video")


def is_audio_file(file_path: Any) -> bool:
    """扩展名属于音频类型。"""
    return _is_media_type(file_path, "audio")


def detect_file_type(filename: Any) -> str:
    """按扩展名 → image/video/audio/text/file。"""
    text = str(filename)
    dot = text.rfind(".")
    if dot < 0:
        return "file"
    extension = text[dot:].lower()
    return MEDIA_EXTENSIONS.get(extension, "file")


def classify_kind(filename: Any) -> str:
    """四类媒体原样、其余 → "other"。"""
    file_type = detect_file_type(filename)
    if file_type in ("image", "video", "audio", "text"):
        return file_type
    return "other"


# ── 出口路径归一（`list_files` 用）──────────────────────────────────────


def _to_posix_relative(relative_path: str) -> str:
    """工作区相对路径 → POSIX 分隔（Windows 的 `\\` 换成 `/`）。

    Why 在**出口**归一：`os.path.relpath` 在 Windows 回反斜杠；`list_files` 的
    `path` 直接上屏、`url` 走 `serve_file_url` → `encode_path`（只按 `/` 切段），
    反斜杠会让整条嵌套路径缩成一段（`folder%5Cinner.jpg`），前端树按 `/` 切就把
    嵌套文件摆到根。

    ★ 这是**有意的接口选择**：出口对外统一 POSIX，不把 Windows 的反斜杠形状
    透给前端——`web/src/files/fileTree.ts` 的 `normalizeWorkspacePath` 是同一
    判据的第二道。
    """
    return relative_path.replace("\\", "/")


__all__ = [
    "EXT_TYPE_MAP",
    "HEIC_EXTENSIONS",
    "STARDUST_TABLE_PATH_RE",
    "STARDUST_TEXTS_PATH_RE",
    "StardustPathRestrictedError",
    "MEDIA_EXTENSIONS",
    "PathTraversalDetectedError",
    "ReadContentNotFoundError",
    "SCAN_MEDIA_EXTENSIONS",
    "SCAN_MEDIA_MAX_DEPTH",
    "WORKSPACE_SUMMARY_IGNORED_DIRS",
    "check_conflicts",
    "classify_kind",
    "detect_file_type",
    "encode_path",
    "encode_uri_component",
    "is_audio_file",
    "is_heic_file",
    "is_image_file",
    "is_video_file",
    "js_parse_int",
    "list_dirs",
    "list_files",
    "read_content",
    "scan_media_files",
    "serve_file_url",
    "summarize_workspace_media_files",
]
