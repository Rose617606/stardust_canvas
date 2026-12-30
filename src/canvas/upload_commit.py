r"""上传管线：`POST api/upload` 的落盘段，以及暂存提交协议（upload/commit 族四条）。

落盘、暂存提交、账本/日志与恢复都收在本模块：

| 入口 | 作用 |
|---|---|
| `store_uploaded_file` | 上传件写入暂存区 |
| `commit_staged_files` / journal / ledger / identity | 暂存提交，以及可崩溃恢复的发布 |
| `abort_upload_commit` / `finalize_upload_commit` | 中断、收尾 |
| `delete_staged_files` | 清理暂存区 |
| `recover_upload_commit_journals` / `prune_abandoned_staged_uploads` | 启动恢复、过期清理 |

## 发布流程

暂存上传的发布并非一次"复制过去"，而是一条崩溃可恢复的流程：第一步写 journal
（记下计划发布的目标），第二步做无覆盖的硬链接发布（跨盘时退化为原子复制），
第三步写 ledger（记录发布完成、目标归属哪个 operation）。三件套让 abort/finalize
在崩溃后仍能分辨"发布到一半"：**有 ledger＝已发布**，回滚不安全，只能 finalize
清掉暂存源；**只有 journal＝发布可能仍在途**，abort 回 409，让客户端重试原请求。

`UploadCommitSafePublishUnsupportedError`（422）表示该文件系统不支持无覆盖链接；
此时 journal 会记一个终态码，abort 见到该码就清掉 journal 收工。

## 实现取舍

- **同步函数 ＋ threading 锁**：HTTP 面行为不变；同 operationId 的并发去重由
  in-flight 表承担。
- **staged 装载顺序**：按序执行，结果一致，只是并行度不同。
- **符号链接判据**：Python 的 `S_ISLNK` 认不出 Windows 目录联结，因此再补
  一条 `st_reparse_tag != 0` 的判断（`os.lstat` 对联结给出 `S_IFDIR` 加 reparse tag）。
- **文件活动观察器与 media-lineage 遥测不建**：没有对应物，与全项目"遥测/观察器
  不空转"同款处置。
- **ledger 清理节奏**：24h 间隔，用进程内时间戳记录上次运行时间。
- **启动恢复接线**：`server/entry.py` 的 `boot_workspace`：它在 `create_app` 之后、
  `uvicorn.run` 之前被调用；测试路径（`create_app`）故意不调用，理由见 entry 模块 docstring。
"""

from __future__ import annotations

import errno
import hashlib
import json
import logging
import os
import posixpath
import re
import shutil
import stat as stat_module
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from canvas import internal_storage
from canvas.durable_write import replace_durably

logger = logging.getLogger(__name__)

# ── 线上常量（**名字与值保持稳定**，不随文档整理改动）──────────────────────

# 暂存目录：`.stardust/.tmp/uploads`。**值是相对工作区的 POSIX 路径**。
UPLOAD_STAGING_DIR = internal_storage.internal_relative_subpath(".tmp", "uploads")
UPLOAD_STAGING_PREFIX = f"{UPLOAD_STAGING_DIR}/"
UPLOAD_STAGING_PREFIXES = (UPLOAD_STAGING_PREFIX,)
# 聊天下文目录：带 `contextPaths` 的提交目标落这里。
CHAT_CONTEXT_DIR = internal_storage.internal_relative_subpath("chat-context")
CHAT_CONTEXT_PREFIXES = tuple(
    f"{relative}/" for relative in internal_storage.internal_relative_subpaths("chat-context")
)

# operationId 形状：UUID v1-8（版本位 [1-8]、变体位 [89ab]，大小写都收）。
UPLOAD_COMMIT_OPERATION_ID_PATTERN = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
UPLOAD_COMMIT_LEDGER_VERSION = 3
UPLOAD_COMMIT_LEDGER_DIR = internal_storage.internal_relative_subpath(
    "upload-commit-operations"
)
UPLOAD_COMMIT_LEDGER_RETENTION_MS = 30 * 24 * 60 * 60 * 1000
UPLOAD_COMMIT_LEDGER_PRUNE_INTERVAL_MS = 24 * 60 * 60 * 1000
MAX_UPLOAD_COMMIT_LEDGERS = 1024
UPLOAD_COMMIT_JOURNAL_VERSION = 3
UPLOAD_COMMIT_JOURNAL_DIR = internal_storage.internal_relative_subpath(
    ".tmp", "upload-commit-journals"
)
UPLOAD_STAGING_RETENTION_MS = 7 * 24 * 60 * 60 * 1000
MAX_UPLOAD_COMMIT_PATHS = 20
MAX_UPLOAD_COMMIT_PATH_LENGTH = 1024
MAX_UPLOAD_COMMIT_STATE_FILE_BYTES = 256 * 1024
MAX_UPLOAD_COMMIT_STATE_ENTRIES_PER_DIR = 512
MAX_UPLOAD_COMMIT_STARTUP_RECOVERY_HASH_BYTES = 64 * 1024 * 1024
UPLOAD_COMMIT_COPY_TEMP_PREFIX = internal_storage.PRIMARY_UPLOAD_COMMIT_TEMP_PREFIX
UPLOAD_COMMIT_COPY_TEMP_PREFIXES = (UPLOAD_COMMIT_COPY_TEMP_PREFIX,)

# 安全发布不支持的错误码集合。
UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED_CODES = frozenset(
    {"EACCES", "EINVAL", "ENOTSUP", "EOPNOTSUPP", "EPERM", "EXDEV"}
)
UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED = "UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED"
UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED_MESSAGE = (
    "This workspace filesystem cannot publish attachments safely. Move the workspace "
    "onto a local disk, then retry."
)

# 上传文件名清洗：`/[/\\:\0]/g` → `_`、`/^\.+/` → `_`。
_UPLOAD_NAME_FORBIDDEN_RE = re.compile(r"[/\\:\0]")
_UPLOAD_NAME_LEADING_DOTS_RE = re.compile(r"^\.+")

# 错误码串（本边界约定错误体统一带 `code`，与全仓错误体口径一致）。
CODE_INVALID_OPERATION_ID = "UPLOAD_COMMIT_INVALID_OPERATION_ID"
CODE_PATH_INVALID = "UPLOAD_COMMIT_PATH_INVALID"
CODE_BATCH_MISMATCH = "UPLOAD_COMMIT_BATCH_MISMATCH"
CODE_SOURCE_CHANGED = "UPLOAD_COMMIT_SOURCE_CHANGED"
CODE_STATE_INVALID = "UPLOAD_COMMIT_STATE_INVALID"
CODE_UNAVAILABLE = "UPLOAD_COMMIT_UNAVAILABLE"
CODE_UNSAFE_INTERNAL_DIRECTORY = "UNSAFE_WORKSPACE_INTERNAL_DIRECTORY"
CODE_PUBLICATION_PENDING = "UPLOAD_COMMIT_PUBLICATION_PENDING"
CODE_ROLLBACK_UNSAFE = "UPLOAD_COMMIT_ROLLBACK_UNSAFE"
CODE_STATE_UNAVAILABLE = "UPLOAD_COMMIT_STATE_UNAVAILABLE"
CODE_STAGING_OWNED = "UPLOAD_COMMIT_STAGING_OWNED"
CODE_TARGET_EXHAUSTED = "UPLOAD_COMMIT_TARGET_EXHAUSTED"


class UploadCommitHttpError(Exception):
    """携带 HTTP 出网意图的异常；路由层原样渲染 `{code, message}`。"""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def _bad_request(code: str, message: str) -> UploadCommitHttpError:
    return UploadCommitHttpError(400, code, message)


def _conflict(code: str, message: str) -> UploadCommitHttpError:
    return UploadCommitHttpError(409, code, message)


class UploadCommitSafePublishUnsupportedError(Exception):
    """该文件系统不支持安全发布。

    对外错误体固定为四键（`{statusCode, error, message, error_code}`，键名
    `error_code` 不变）——此处不走 `{code, message}` 约定：这是本接口已发布的
    错误形状，改它会破坏客户端解析。
    """


class UploadCommitRecoveryBudgetExceededError(Exception):
    """恢复阶段的哈希预算耗尽；只在启动恢复循环里使用。"""


# ── 文件身份──────────────────────────────────────


def _is_regular_file_stat(stat_result: os.stat_result) -> bool:
    return stat_module.S_ISREG(stat_result.st_mode) and not _is_symlink_stat(stat_result)


def _is_symlink_stat(stat_result: os.stat_result) -> bool:
    """判断一条 stat 结果是否属于符号链接。

    Node 在 Windows 上视**一切 reparse point**（无论符号链接还是目录联结）为
    symbolic link，而 Python 的 `S_ISLNK` 只认真正的符号链接。`st_reparse_tag != 0`
    用来补上联结那一半（`os.lstat` 对联结给出 `S_IFDIR` 加 reparse tag）。
    """
    if stat_module.S_ISLNK(stat_result.st_mode):
        return True
    return getattr(stat_result, "st_reparse_tag", 0) != 0


def _stat_ms(stat_result: os.stat_result) -> int:
    """毫秒时间戳取整数；Node 的 `Date` 毫秒同样按整数计。"""
    return stat_result.st_mtime_ns // 1_000_000


def _birth_ms(stat_result: os.stat_result) -> int:
    birth = getattr(stat_result, "st_birthtime", None)
    if birth is not None:
        return int(birth * 1000)
    # 平台没有 birthtime（理论不可达：3.12+ Windows/Linux 都有）——身份值只需
    # 系统内自洽，取一个确定性替身。
    return stat_result.st_ctime_ns // 1_000_000


def upload_commit_file_identity(stat_result: os.stat_result, sha256: str) -> dict[str, Any]:
    """文件身份记录：dev／ino／size／mtimeMs／birthtimeMs 加 sha256。"""
    return {
        "dev": stat_result.st_dev,
        "ino": stat_result.st_ino,
        "size": stat_result.st_size,
        "mtimeMs": _stat_ms(stat_result),
        "birthtimeMs": _birth_ms(stat_result),
        "sha256": sha256,
    }


_IDENTITY_FIELD_NAMES = ("dev", "ino", "size", "mtimeMs", "birthtimeMs")

_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$", re.IGNORECASE)


def parse_upload_commit_file_identity(value: Any) -> dict[str, Any] | None:
    """解析文件身份记录。

    五个数值字段都必须是有限数，`sha256` 必须是 64 位十六进制；任何一条不满足
    就返回 `None`。sha256 统一归一为小写。
    """
    if not isinstance(value, Mapping) or isinstance(value, (str, bytes, list, tuple)):
        return None
    for field in _IDENTITY_FIELD_NAMES:
        entry = value.get(field)
        if not isinstance(entry, (int, float)) or not isinstance(entry, int) and entry != entry:
            return None
        if isinstance(entry, float) and (entry != entry or entry in (float("inf"), float("-inf"))):
            return None
    sha = value.get("sha256")
    if not isinstance(sha, str) or not _SHA256_HEX_RE.match(sha):
        return None
    record = {field: value[field] for field in _IDENTITY_FIELD_NAMES}
    record["sha256"] = sha.lower()
    return record


def upload_commit_stat_fields_match(stat_result: os.stat_result, expected: Mapping[str, Any]) -> bool:
    """判断 stat 字段是否与既有身份记录一致。"""
    return (
        _is_regular_file_stat(stat_result)
        and stat_result.st_dev == expected["dev"]
        and stat_result.st_ino == expected["ino"]
        and stat_result.st_size == expected["size"]
        and _stat_ms(stat_result) == expected["mtimeMs"]
        and _birth_ms(stat_result) == expected["birthtimeMs"]
    )


def upload_commit_identities_match(actual: Mapping[str, Any], expected: Mapping[str, Any]) -> bool:
    """逐字段比对两份身份记录（含 sha256）。"""
    return (
        actual["dev"] == expected["dev"]
        and actual["ino"] == expected["ino"]
        and actual["size"] == expected["size"]
        and actual["mtimeMs"] == expected["mtimeMs"]
        and actual["birthtimeMs"] == expected["birthtimeMs"]
        and actual["sha256"] == expected["sha256"]
    )


def upload_commit_contents_match(actual: Mapping[str, Any], expected: Mapping[str, Any]) -> bool:
    """只比内容：size 与 sha256 同时相等。"""
    return actual["size"] == expected["size"] and actual["sha256"] == expected["sha256"]


def _is_enoent(error: BaseException) -> bool:
    return isinstance(error, FileNotFoundError)


# ── 路径判据 ──────────────────────────────────────────────────────────


def _relative_escapes(target: str, start: str) -> bool:
    """判断相对路径是否越出起点目录。

    Python 的 `os.path.relpath` 遇到跨盘符会**抛 `ValueError`**（Node 侧回一个
    绝对路径、被 `isAbsolute` 拒绝）——这里的等价处置是返回 `True`（拒）。
    """
    try:
        relative = os.path.relpath(target, start)
    except ValueError:
        return True
    return relative.startswith("..") or os.path.isabs(relative)


def _is_path_within(root: str, candidate: str) -> bool:
    """判断候选路径是否落在根目录之内。"""
    relative = os.path.relpath(candidate, root)
    return relative == "" or (not os.path.isabs(relative) and relative != ".." and not relative.startswith(".." + os.sep))


def _lexical_safe_resolve(base_dir: str, relative_path: str) -> str:
    """按**纯词法**解析并校验路径。

    与 `media_files.safe_resolve` **不是同一个函数**：后者多一层 realpath，
    属已记录的加固；上传链这里只做词法判断，不追加 realpath。
    """
    resolved = os.path.normpath(os.path.join(base_dir, relative_path))
    if _relative_escapes(resolved, base_dir):
        raise _bad_request("PATH_TRAVERSAL", "Path traversal detected")
    return resolved


def validate_upload_commit_path_batch(paths: Sequence[Any]) -> None:
    """校验一批上传提交路径的条数与形状。"""
    if len(paths) > MAX_UPLOAD_COMMIT_PATHS:
        raise _bad_request(
            CODE_PATH_INVALID, f"Too many upload commit paths (max {MAX_UPLOAD_COMMIT_PATHS})"
        )
    if any(
        not isinstance(value, str) or len(value) == 0 or len(value) > MAX_UPLOAD_COMMIT_PATH_LENGTH
        for value in paths
    ):
        raise _bad_request(CODE_PATH_INVALID, "Every upload commit path must be a non-empty string")


# ── 工作区内部目录（不跟随符号链接的逐段解析）──────


def ensure_workspace_internal_directory(
    workspace_dir: str, relative_dir: str, create: bool
) -> str | None:
    """逐段 lstat 解析内部目录；任一段是符号链接/联结或越出工作区都回 400。

    Why 不能只做词法校验：工作区里可能存在不受信任的 `.stardust` 条目，
    清理暂存必须落在**真实**目录上，否则可能越过工作区边界。
    """
    base_dir = os.path.abspath(workspace_dir)
    base_real = os.path.realpath(base_dir)
    current = base_dir
    for segment in re.split(r"[\\/]", relative_dir):
        if not segment:
            continue
        current = os.path.join(current, segment)
        try:
            stat_result = os.lstat(current)
        except OSError as error:
            if error.errno != errno.ENOENT:
                raise
            if not create:
                return None
            try:
                os.mkdir(current)
            except OSError as mkdir_error:
                if mkdir_error.errno != errno.EEXIST:
                    raise
            stat_result = os.lstat(current)
        if _is_symlink_stat(stat_result) or not stat_module.S_ISDIR(stat_result.st_mode):
            raise _bad_request(
                CODE_UNSAFE_INTERNAL_DIRECTORY,
                f"Unsafe workspace internal directory: {relative_dir}",
            )
        current_real = os.path.realpath(current)
        if not _is_path_within(base_real, current_real):
            raise _bad_request(
                CODE_UNSAFE_INTERNAL_DIRECTORY,
                f"Unsafe workspace internal directory: {relative_dir}",
            )
        if create:
            _sync_directory_best_effort(os.path.dirname(current))
    return current


def _sync_directory_best_effort(directory: str) -> None:
    """执行目录 fsync 的尽力版本：失败**不抛**。

    在 Windows 上，`os.open` 打开目录必然抛 `OSError`，这里直接收掉；目录 fsync
    只是加固，失败不影响提交结果，所以不算静默失败。
    """
    try:
        handle = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(handle)
    except OSError:
        pass
    finally:
        os.close(handle)


# ── 上传落盘 ─────────────────────────────────────


def decode_form_data_filename(original_name: str) -> str:
    """复原 form-data 头里的 filename：按 latin1 读入的字节串重新按 UTF-8 解码。

    multipart 解析器（含 Starlette）把 Content-Disposition 的文件名按 latin1 读入，
    UTF-8 名字因此变成 mojibake——这一步把它换回来。名字里若出现 >255 的码点
    （本不该有），原样返回。
    """
    try:
        raw = original_name.encode("latin-1")
    except UnicodeEncodeError:
        return original_name
    # Node `Buffer.toString("utf8")` 对坏序列放 U+FFFD；Python `errors="replace"` 同。
    return raw.decode("utf-8", errors="replace")


def sanitize_upload_filename(decoded_name: str) -> str:
    """清洗上传文件名：违禁字符换成 `_`，前导点也换成 `_`。

    与 `sanitizeFileName` **不是同一个函数**：这里只做 `_` 替换，没有折叠、
    也不 trim，别混用。
    """
    return _UPLOAD_NAME_LEADING_DOTS_RE.sub(
        "_", _UPLOAD_NAME_FORBIDDEN_RE.sub("_", decoded_name)
    )


def _write_file_exclusive(directory: str, name: str, data: bytes) -> str:
    """以 `wx` 独占方式写入，文件名冲突时按 `(1)`／`(2)`… 去重。

    连续 1000 次都撞名后落到 `<base>_<时间戳><ext>`，**不带独占旗标**：这一格
    允许覆盖同名已有文件，属已发布的回退语义，本次不附带修复。
    """
    ext = os.path.splitext(name)[1]
    base = name[: len(name) - len(ext)] if ext else name
    candidate = os.path.join(directory, name)
    for index in range(1000):
        try:
            with open(candidate, "xb") as handle:  # "x" == O_EXCL
                handle.write(data)
            return candidate
        except FileExistsError:
            candidate = os.path.join(directory, f"{base}({index + 1}){ext}")
    fallback = os.path.join(directory, f"{base}_{int(time.time() * 1000)}{ext}")
    with open(fallback, "wb") as handle:
        handle.write(data)
    return fallback


def _sha256_of_file(file_path: str) -> str:
    digest = hashlib.sha256()
    with open(file_path, "rb") as handle:
        while True:
            chunk = handle.read(64 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def read_upload_commit_file_identity(
    file_path: str, sync: bool, recovery_hash_budget: Mapping[str, int] | None
) -> dict[str, Any]:
    """经稳定句柄读取文件身份，并在三处比对 stat。

    - 路径本身必须是普通文件且非符号链接，否则回 400（错误文案以 `Not a regular upload commit file` 开头）；
    - 打开前后与读完后各查一次 stat，必须与开头身份一致，否则 400（文件被换过）；
    - `sync=True` 时先 fsync 再算哈希（源侧身份要的是"落定"后的字节）；
    - 预算只减不增，超限抛 `UploadCommitRecoveryBudgetExceededError`。
    """
    path_stat = os.lstat(file_path)
    if not _is_regular_file_stat(path_stat):
        raise _bad_request(
            CODE_PATH_INVALID, f"Not a regular upload commit file: {file_path}"
        )
    # Windows 上 `os.fsync` 对**只读句柄**抛 EBADF——需要耐久同步时必须开读写；
    # 不需要同步时用只读，减少对文件的写权限要求。
    handle = open(file_path, "rb+" if sync else "rb")
    try:
        before = os.fstat(handle.fileno())
        if not upload_commit_stat_fields_match(
            path_stat, upload_commit_file_identity(before, "")
        ):
            raise _bad_request(CODE_SOURCE_CHANGED, "Upload commit file changed while opening")
        if recovery_hash_budget is not None:
            if before.st_size > recovery_hash_budget["remainingBytes"]:
                raise UploadCommitRecoveryBudgetExceededError()
            recovery_hash_budget["remainingBytes"] -= before.st_size
        if sync:
            os.fsync(handle.fileno())
        digest = hashlib.sha256()
        position = 0
        while position < before.st_size:
            chunk = handle.read(min(64 * 1024, before.st_size - position))
            if not chunk:
                raise _bad_request(CODE_SOURCE_CHANGED, "Upload commit file changed while reading")
            digest.update(chunk)
            position += len(chunk)
        after = os.fstat(handle.fileno())
        final_path_stat = os.lstat(file_path)
        stat_identity = upload_commit_file_identity(before, "")
        if not upload_commit_stat_fields_match(after, stat_identity) or not upload_commit_stat_fields_match(
            final_path_stat, stat_identity
        ):
            raise _bad_request(CODE_SOURCE_CHANGED, "Upload commit file changed while reading")
        if sync:
            _sync_directory_best_effort(os.path.dirname(file_path))
        return upload_commit_file_identity(after, digest.hexdigest())
    finally:
        handle.close()


def _validate_upload_commit_file_stat_identity(file_path: str, expected: Mapping[str, Any]) -> None:
    """复核文件路径与句柄的 stat 身份仍与预期一致。"""
    path_stat = os.lstat(file_path)
    if not upload_commit_stat_fields_match(path_stat, expected):
        raise _bad_request(CODE_SOURCE_CHANGED, "Upload commit file changed after identity validation")
    with open(file_path, "rb") as handle:
        handle_stat = os.fstat(handle.fileno())
    final_path_stat = os.lstat(file_path)
    if not upload_commit_stat_fields_match(handle_stat, expected) or not upload_commit_stat_fields_match(
        final_path_stat, expected
    ):
        raise _bad_request(CODE_SOURCE_CHANGED, "Upload commit file changed after identity validation")


# ── 暂存路径解析 ─────────────────────────────────


def _resolve_upload_staging_path(rel_path: str, workspace_dir: str) -> str:
    posix_dirs = frozenset(
        relative.rstrip("/")
        for relative in internal_storage.internal_relative_subpaths(".tmp", "uploads")
    )
    normalized = os.path.normpath(rel_path).replace(os.sep, "/")
    segments = rel_path.split("/")
    legacy_path = len(segments) == 4
    upload_generation = None if legacy_path else segments[3]
    filename = segments[3] if legacy_path else segments[4]
    if (
        "\\" in rel_path
        or "\0" in rel_path
        or os.path.isabs(rel_path)
        or normalized != rel_path
        or len(segments) not in (4, 5)
        or "/".join(segments[:3]) not in posix_dirs
        or (not legacy_path and (not upload_generation or not UPLOAD_COMMIT_OPERATION_ID_PATTERN.match(upload_generation)))
        or not filename
        or filename == "."
        or filename == ".."
    ):
        raise _bad_request(CODE_PATH_INVALID, f"Invalid upload staging path: {rel_path}")
    resolved = os.path.normpath(os.path.join(workspace_dir, *segments))
    path_staging_root = os.path.normpath(os.path.join(workspace_dir, *segments[:3]))
    if legacy_path:
        if os.path.dirname(resolved) != path_staging_root:
            raise _bad_request(CODE_PATH_INVALID, f"Invalid upload staging path: {rel_path}")
        return resolved
    if not upload_generation:
        raise _bad_request(CODE_PATH_INVALID, f"Invalid upload staging path: {rel_path}")
    generation_dir = os.path.join(path_staging_root, upload_generation)
    if os.path.dirname(resolved) != generation_dir:
        raise _bad_request(CODE_PATH_INVALID, f"Invalid upload staging path: {rel_path}")
    try:
        generation_stat = os.lstat(generation_dir)
    except FileNotFoundError:
        generation_stat = None
    if generation_stat is None or _is_symlink_stat(generation_stat) or not stat_module.S_ISDIR(generation_stat.st_mode):
        raise _bad_request(CODE_PATH_INVALID, f"Invalid upload staging path: {rel_path}")
    staging_root_real = os.path.realpath(path_staging_root)
    generation_real = os.path.realpath(generation_dir)
    if not _is_path_within(staging_root_real, generation_real):
        raise _bad_request(CODE_PATH_INVALID, f"Invalid upload staging path: {rel_path}")
    return resolved


def _unlink_staged_upload_file(file_path: str) -> None:
    """删除暂存文件，并顺带清空空的 UUID 世代目录。"""
    try:
        os.unlink(file_path)
    except FileNotFoundError:
        pass
    generation_dir = os.path.dirname(file_path)
    if not UPLOAD_COMMIT_OPERATION_ID_PATTERN.match(os.path.basename(generation_dir)):
        return
    try:
        os.rmdir(generation_dir)
    except OSError as error:
        if error.errno not in (errno.ENOENT, errno.ENOTEMPTY):
            raise


# ── 状态文件（journal / ledger）────────────────────────────────────────


def _atomic_write_json(file_path: str, data: Mapping[str, Any]) -> None:
    """写 JSON：2 空格缩进、UTF-8、结尾不加换行。

    `JSON.stringify(data, null, 2)` 不转义非 ASCII，故用 `ensure_ascii=False` 对齐。
    原子性交给 `replace_durably`（同目录临时文件 ＋ fsync ＋ 重命名）。
    """
    payload = json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8")
    replace_durably(Path(file_path), lambda handle: handle.write(payload), tmp_name=f".tmp-{uuid.uuid4().hex[:8]}")


def _read_upload_commit_state_json(file_path: str) -> dict[str, Any]:
    """读取上传提交状态 JSON。

    lstat 必须指向普通文件、非符号链接，且不超过 256KB；打开后还要复检 stat 与
    inode；预读 256KB＋1 字节，仍超限就回 400。JSON 解析失败同样 400（解析错误
    直接上抛，`_load_upload_commit_journal` 只赦免 ENOENT）。
    """
    path_stat = os.lstat(file_path)
    if (
        not _is_regular_file_stat(path_stat)
        or path_stat.st_size > MAX_UPLOAD_COMMIT_STATE_FILE_BYTES
    ):
        raise _bad_request(CODE_STATE_INVALID, "Invalid or oversized upload commit state")
    with open(file_path, "rb") as handle:
        handle_stat = os.fstat(handle.fileno())
        if (
            not _is_regular_file_stat(handle_stat)
            or handle_stat.st_size > MAX_UPLOAD_COMMIT_STATE_FILE_BYTES
            or handle_stat.st_dev != path_stat.st_dev
            or handle_stat.st_ino != path_stat.st_ino
        ):
            raise _bad_request(CODE_STATE_INVALID, "Invalid or oversized upload commit state")
        raw = handle.read(MAX_UPLOAD_COMMIT_STATE_FILE_BYTES + 1)
    if len(raw) > MAX_UPLOAD_COMMIT_STATE_FILE_BYTES:
        raise _bad_request(CODE_STATE_INVALID, "Invalid or oversized upload commit state")
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise _bad_request(CODE_STATE_INVALID, "Invalid or oversized upload commit state") from None


def _read_state_relative_dirs(relative_dir: str) -> tuple[str, ...]:
    """列出状态目录的相对写法（单代）；非内部路径原样返回一条。"""
    split = internal_storage.split_internal_relative_path(relative_dir)
    if split is None:
        return (relative_dir,)
    return internal_storage.internal_relative_subpaths(split[1])


def _resolve_read_internal_directory(
    workspace_dir: str, relative_dir: str
) -> str | None:
    """目录级读取：仅限 `.stardust`；目录不存在时返回 `None`。"""
    for candidate in _read_state_relative_dirs(relative_dir):
        directory = ensure_workspace_internal_directory(workspace_dir, candidate, False)
        if directory:
            return directory
    return None


def _resolve_state_path(workspace_dir: str, relative_dir: str, operation_id: str, create: bool) -> str | None:
    if create:
        directory = ensure_workspace_internal_directory(workspace_dir, relative_dir, True)
        return os.path.join(directory, f"{operation_id}.json") if directory else None
    directory = _resolve_read_internal_directory(workspace_dir, relative_dir)
    return os.path.join(directory, f"{operation_id}.json") if directory else None


def _persist_upload_commit_journal(
    workspace_dir: str, operation_id: str, paths: Sequence[str],
    committed: Sequence[Mapping[str, str]], identities: Sequence[Any],
    terminal_error_code: str | None = None,
) -> None:
    """持久化提交 journal（路径、已提交映射与身份清单）。"""
    journal_path = _resolve_state_path(workspace_dir, UPLOAD_COMMIT_JOURNAL_DIR, operation_id, True)
    if not journal_path:
        raise _bad_request(CODE_UNAVAILABLE, "Upload commit journal is unavailable")
    if len(committed) != len(paths) or len(identities) != len(paths):
        raise _bad_request(CODE_STATE_INVALID, "Invalid upload commit journal")
    record: dict[str, Any] = {
        "version": UPLOAD_COMMIT_JOURNAL_VERSION,
        "operationId": operation_id,
        "paths": list(paths),
        "committed": [dict(mapping) for mapping in committed],
        "identities": list(identities),
    }
    if terminal_error_code:
        record["terminalErrorCode"] = terminal_error_code
    _atomic_write_json(journal_path, record)


def _delete_upload_commit_journal(workspace_dir: str, operation_id: str) -> None:
    journal_path = _resolve_state_path(workspace_dir, UPLOAD_COMMIT_JOURNAL_DIR, operation_id, False)
    if journal_path:
        try:
            os.unlink(journal_path)
        except FileNotFoundError:
            pass


def _load_upload_commit_journal(
    workspace_dir: str, operation_id: str, requested_paths: Sequence[str]
) -> dict[str, Any] | None:
    """读取提交 journal；缺失返回 `None`，形状不合法回 400。"""
    journal_path = _resolve_state_path(workspace_dir, UPLOAD_COMMIT_JOURNAL_DIR, operation_id, False)
    if not journal_path:
        return None
    try:
        parsed = _read_upload_commit_state_json(journal_path)
    except FileNotFoundError:
        return None
    if not isinstance(parsed, dict) or isinstance(parsed, list):
        raise _bad_request(CODE_STATE_INVALID, "Invalid upload commit journal")
    record = parsed
    if (
        record.get("version") != UPLOAD_COMMIT_JOURNAL_VERSION
        or record.get("operationId") != operation_id
        or not isinstance(record.get("paths"), list)
        or not isinstance(record.get("committed"), list)
        or not isinstance(record.get("identities"), list)
        or len(record["paths"]) != len(record["committed"])
        or len(record["paths"]) != len(record["identities"])
        or (
            record.get("terminalErrorCode") is not None
            and record.get("terminalErrorCode") != UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED
        )
        or any(not isinstance(value, str) for value in record["paths"])
    ):
        raise _bad_request(CODE_STATE_INVALID, "Invalid upload commit journal")
    paths: list[str] = record["paths"]
    validate_upload_commit_path_batch(paths)
    if len(set(paths)) != len(paths):
        raise _bad_request(CODE_STATE_INVALID, "Invalid upload commit journal")
    if requested_paths and (
        len(requested_paths) != len(paths)
        or any(value != requested_paths[index] for index, value in enumerate(paths))
    ):
        raise _bad_request(CODE_BATCH_MISMATCH, "Upload commit operation does not match the batch that created it")
    committed: list[dict[str, str]] = []
    identities: list[Any] = []
    for index, entry in enumerate(record["committed"]):
        if not isinstance(entry, dict) or isinstance(entry, list):
            raise _bad_request(CODE_STATE_INVALID, "Invalid upload commit journal")
        mapping = entry
        if mapping.get("from") != paths[index] or not isinstance(mapping.get("to"), str) or not mapping["to"]:
            raise _bad_request(CODE_STATE_INVALID, "Invalid upload commit journal")
        if mapping["from"] == mapping["to"]:
            if record["identities"][index] is not None:
                raise _bad_request(CODE_STATE_INVALID, "Invalid upload commit journal")
            committed.append({"from": mapping["from"], "to": mapping["to"]})
            identities.append(None)
            continue
        if not mapping["from"].startswith(UPLOAD_STAGING_PREFIXES):
            raise _bad_request(CODE_STATE_INVALID, "Invalid upload commit journal")
        identity = parse_upload_commit_file_identity(record["identities"][index])
        if not identity:
            raise _bad_request(CODE_STATE_INVALID, "Invalid upload commit journal")
        committed.append({"from": mapping["from"], "to": mapping["to"]})
        identities.append(identity)
    result: dict[str, Any] = {"paths": paths, "committed": committed, "identities": identities}
    if record.get("terminalErrorCode") == UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED:
        result["terminalErrorCode"] = UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED
    return result


def _load_upload_commit_ledger(
    workspace_dir: str, operation_id: str, requested_paths: Sequence[str],
    recovery_hash_budget: Mapping[str, int] | None,
) -> dict[str, Any] | None:
    """读取提交 ledger，并复核已发布目标仍与身份记录一致。"""
    ledger_path = _resolve_state_path(workspace_dir, UPLOAD_COMMIT_LEDGER_DIR, operation_id, False)
    if not ledger_path:
        return None
    try:
        parsed = _read_upload_commit_state_json(ledger_path)
    except FileNotFoundError:
        return None
    if not isinstance(parsed, dict) or isinstance(parsed, list):
        raise _bad_request(CODE_STATE_INVALID, "Invalid upload commit ledger")
    record = parsed
    if (
        record.get("version") != UPLOAD_COMMIT_LEDGER_VERSION
        or not isinstance(record.get("paths"), list)
        or not isinstance(record.get("committed"), list)
        or not isinstance(record.get("sourceIdentities"), list)
        or not isinstance(record.get("targetIdentities"), list)
        or len(record["paths"]) != len(requested_paths)
        or len(record["sourceIdentities"]) != len(requested_paths)
        or len(record["targetIdentities"]) != len(requested_paths)
        or any(value != requested_paths[index] for index, value in enumerate(record["paths"]))
    ):
        raise _bad_request(CODE_BATCH_MISMATCH, "Upload commit operation does not match the batch that created it")
    committed: list[dict[str, str]] = []
    for entry in record["committed"]:
        if not isinstance(entry, dict) or isinstance(entry, list):
            continue
        if isinstance(entry.get("from"), str) and isinstance(entry.get("to"), str):
            committed.append({"from": entry["from"], "to": entry["to"]})
    if len(committed) != len(requested_paths):
        raise _bad_request(CODE_STATE_INVALID, "Invalid upload commit ledger")
    for index, mapping in enumerate(committed):
        if mapping["from"] != requested_paths[index] or not mapping["to"]:
            raise _bad_request(CODE_STATE_INVALID, "Invalid upload commit ledger")
        if mapping["from"] == mapping["to"]:
            if record["sourceIdentities"][index] is not None or record["targetIdentities"][index] is not None:
                raise _bad_request(CODE_STATE_INVALID, "Invalid upload commit ledger")
            continue
        source_identity = parse_upload_commit_file_identity(record["sourceIdentities"][index])
        target_identity = parse_upload_commit_file_identity(record["targetIdentities"][index])
        if not source_identity or not target_identity:
            raise _bad_request(CODE_STATE_INVALID, "Invalid upload commit ledger")
        if not mapping["from"].startswith(UPLOAD_STAGING_PREFIXES):
            raise _bad_request(CODE_STATE_INVALID, "Invalid upload commit ledger")
        try:
            actual_target = read_upload_commit_file_identity(
                _resolve_published_upload_target(workspace_dir, mapping["to"]),
                False,
                recovery_hash_budget,
            )
        except UploadCommitRecoveryBudgetExceededError:
            raise
        except FileNotFoundError:
            actual_target = None
        except UploadCommitHttpError:
            actual_target = None
        if (
            not actual_target
            or not upload_commit_identities_match(actual_target, target_identity)
            or not upload_commit_contents_match(actual_target, source_identity)
        ):
            logger.warning("upload_commit_ledger_target_missing operation_id=%s", operation_id)
            return None
    return {"committed": committed}


def _read_upload_commit_ownership(workspace_dir: str, operation_id: str) -> dict[str, Any] | None:
    """读取 operation 的发布归属（映射与 identity）。"""
    ledger_path = _resolve_state_path(workspace_dir, UPLOAD_COMMIT_LEDGER_DIR, operation_id, False)
    if not ledger_path:
        return None
    try:
        parsed = _read_upload_commit_state_json(ledger_path)
    except FileNotFoundError:
        return None
    if not isinstance(parsed, dict) or isinstance(parsed, list):
        raise _bad_request(CODE_STATE_INVALID, "Invalid upload commit ledger")
    record = parsed
    if (
        record.get("version") != UPLOAD_COMMIT_LEDGER_VERSION
        or not isinstance(record.get("paths"), list)
        or not isinstance(record.get("committed"), list)
        or not isinstance(record.get("sourceIdentities"), list)
        or not isinstance(record.get("targetIdentities"), list)
        or len(record["paths"]) != len(record["committed"])
        or len(record["sourceIdentities"]) != len(record["committed"])
        or len(record["targetIdentities"]) != len(record["committed"])
        or any(not isinstance(entry, str) for entry in record["paths"])
    ):
        raise _bad_request(CODE_STATE_INVALID, "Invalid upload commit ledger")
    paths: list[str] = record["paths"]
    validate_upload_commit_path_batch(paths)
    mappings: list[dict[str, Any]] = []
    for index, entry in enumerate(record["committed"]):
        if not isinstance(entry, dict) or isinstance(entry, list):
            continue
        mapping = entry
        if (
            not isinstance(mapping.get("from"), str)
            or not isinstance(mapping.get("to"), str)
            or mapping["from"] != paths[index]
        ):
            continue
        if mapping["from"] == mapping["to"] and record["sourceIdentities"][index] is None and record["targetIdentities"][index] is None:
            mappings.append({"from": mapping["from"], "to": mapping["to"], "identity": None})
            continue
        identity = parse_upload_commit_file_identity(record["sourceIdentities"][index])
        target_identity = parse_upload_commit_file_identity(record["targetIdentities"][index])
        if not identity or not target_identity or not mapping["to"] or not mapping["from"].startswith(UPLOAD_STAGING_PREFIXES):
            continue
        _resolve_published_upload_target(workspace_dir, mapping["to"])
        mappings.append({"from": mapping["from"], "to": mapping["to"], "identity": identity})
    if len(mappings) != len(paths):
        raise _bad_request(CODE_STATE_INVALID, "Invalid upload commit ledger")
    return {"ledgerPath": ledger_path, "paths": paths, "mappings": mappings}


def _list_upload_commit_state_files(workspace_dir: str, relative_directory: str) -> dict[str, Any] | None:
    """列出状态目录下的 JSON 文件；超过 512 条时截断并置 `truncated`。"""
    directory = _resolve_read_internal_directory(workspace_dir, relative_directory)
    if not directory:
        return None
    try:
        entries = os.scandir(directory)
    except FileNotFoundError:
        return None
    files: list[dict[str, str]] = []
    entry_count = 0
    truncated = False
    with entries:
        for entry in entries:
            entry_count += 1
            if entry_count > MAX_UPLOAD_COMMIT_STATE_ENTRIES_PER_DIR:
                truncated = True
                break
            if entry.is_file() and entry.name.endswith(".json"):
                files.append({"name": entry.name, "path": os.path.join(directory, entry.name)})
    return {"files": files, "truncated": truncated}


def _collect_protected_upload_commit_sources(workspace_dir: str) -> dict[str, Any]:
    """收集受 journal/ledger 保护的暂存源路径；读取异常按 unsafe 处理。"""
    protected_paths: set[str] = set()
    unsafe = False
    state_directories = [
        (UPLOAD_COMMIT_JOURNAL_DIR, UPLOAD_COMMIT_JOURNAL_VERSION),
        (UPLOAD_COMMIT_LEDGER_DIR, UPLOAD_COMMIT_LEDGER_VERSION),
    ]
    for relative_dir, version in state_directories:
        try:
            listing = _list_upload_commit_state_files(workspace_dir, relative_dir)
        except Exception:  # noqa: BLE001 — 读取失败一律按 unsafe 处理（fail closed）
            unsafe = True
            listing = None
        if not listing:
            continue
        if listing["truncated"]:
            unsafe = True
        for entry in listing["files"]:
            operation_id = entry["name"][: -len(".json")]
            if not UPLOAD_COMMIT_OPERATION_ID_PATTERN.match(operation_id):
                continue
            try:
                parsed = _read_upload_commit_state_json(entry["path"])
            except Exception:  # noqa: BLE001 — 读取失败一律按 unsafe 处理
                unsafe = True
                continue
            if not isinstance(parsed, dict) or isinstance(parsed, list):
                unsafe = True
                continue
            record = parsed
            if record.get("version") != version or not isinstance(record.get("paths"), list):
                unsafe = True
                continue
            for source_path in record["paths"]:
                if isinstance(source_path, str) and source_path.startswith(UPLOAD_STAGING_PREFIXES):
                    protected_paths.add(source_path)
    return {"paths": protected_paths, "unsafe": unsafe}


def _release_terminal_upload_commit_journals_for_paths(
    workspace_dir: str, staged_paths: set[str]
) -> None:
    """删除已到终态且不再需要保护的 journal。"""
    listing = _list_upload_commit_state_files(workspace_dir, UPLOAD_COMMIT_JOURNAL_DIR)
    if not listing:
        return
    for entry in listing["files"]:
        operation_id = entry["name"][: -len(".json")]
        if not UPLOAD_COMMIT_OPERATION_ID_PATTERN.match(operation_id):
            continue
        try:
            journal = _load_upload_commit_journal(workspace_dir, operation_id, [])
        except Exception:  # noqa: BLE001 — 读不到 journal 时按空处理并跳过
            journal = None
        if not journal:
            continue
        if journal.get("terminalErrorCode") == UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED and any(
            source_path in staged_paths for source_path in journal["paths"]
        ):
            _delete_upload_commit_journal(workspace_dir, operation_id)


# ── 发布目标（映射规划 / 可用目标查找 / 目标解析）──────


def _resolve_published_upload_target(workspace_dir: str, relative_path: str) -> str:
    chat_context_prefix = next(
        (prefix for prefix in CHAT_CONTEXT_PREFIXES if relative_path.startswith(prefix)),
        None,
    )
    is_chat_context_target = chat_context_prefix is not None
    target_name = (
        relative_path[len(chat_context_prefix):]
        if chat_context_prefix is not None
        else relative_path
    )
    if (
        not target_name
        or "/" in target_name
        or "\\" in target_name
        or target_name == "."
        or target_name == ".."
        # POSIX 路径归一：按 POSIX 语义比较、不换分隔符。
        # 平台的 `os.path.normpath` 会把 `/` 换成 `\`，任何合法相对路径都被误拒。
        or posixpath.normpath(relative_path) != relative_path
    ):
        raise _bad_request(CODE_PATH_INVALID, "Invalid upload commit destination")
    # chat-context 路径落点归一到当前写目录（`.stardust`）。
    destination_relative = (
        f"{CHAT_CONTEXT_DIR}/{target_name}"
        if is_chat_context_target
        else relative_path
    )
    resolved = _lexical_safe_resolve(workspace_dir, destination_relative)
    expected_dir = (
        os.path.normpath(os.path.join(workspace_dir, CHAT_CONTEXT_DIR))
        if is_chat_context_target
        else os.path.normpath(workspace_dir)
    )
    if os.path.dirname(resolved) != expected_dir:
        raise _bad_request(CODE_PATH_INVALID, "Invalid upload commit destination")
    return resolved


def _find_available_upload_commit_target(
    filename: str, reserved: set[str], destination_dir: str
) -> str:
    """在目标目录里找一个未被占用的文件名。"""
    ext = os.path.splitext(filename)[1]
    base = filename[: len(filename) - len(ext)] if ext else filename
    for index in range(1000):
        candidate_name = filename if index == 0 else f"{base}({index}){ext}"
        candidate = os.path.join(destination_dir, candidate_name)
        if candidate in reserved:
            continue
        try:
            os.lstat(candidate)
        except FileNotFoundError:
            return candidate
    raise _conflict(CODE_TARGET_EXHAUSTED, f"Could not reserve an upload target for {filename}")


def _plan_upload_commit_mappings(
    workspace_dir: str,
    staging_paths: Sequence[str],
    staged_by_path: Mapping[str, Mapping[str, Any]],
    context_paths: set[str],
) -> list[dict[str, str]]:
    """规划每个暂存路径的发布目标（from→to 映射）。"""
    reserved: set[str] = set()
    committed: list[dict[str, str]] = []
    for rel_path in staging_paths:
        source = staged_by_path.get(rel_path)
        if not source:
            committed.append({"from": rel_path, "to": rel_path})
            continue
        destination_dir = (
            os.path.join(workspace_dir, CHAT_CONTEXT_DIR)
            if rel_path.replace("\\", "/") in context_paths
            else workspace_dir
        )
        if destination_dir != workspace_dir:
            os.makedirs(destination_dir, exist_ok=True)
        destination = _find_available_upload_commit_target(source["filename"], reserved, destination_dir)
        reserved.add(destination)
        committed.append(
            {"from": rel_path, "to": os.path.relpath(destination, workspace_dir).replace("\\", "/")}
        )
    return committed


# ── 发布本体（链接 + 原子复制回退 + 耐久屏障）─────────────────────────


def _sync_upload_commit_source(file_path: str) -> dict[str, Any]:
    return read_upload_commit_file_identity(file_path, True, None)


def _create_upload_commit_hard_link(source: str, destination: str) -> None:
    os.link(source, destination)


def _os_error_code(error: OSError) -> str:
    return error.strerror or errno.errorcode.get(error.errno, "")


def _safe_publish_error_code(error: OSError) -> str | None:
    for code in (error.strerror, errno.errorcode.get(error.errno, "")):
        if code in UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED_CODES:
            return code
    return None


def _copy_upload_commit_source_to_temp(source: str, temp_path: str) -> None:
    with open(source, "rb") as src_handle, open(temp_path, "xb") as dst_handle:
        shutil.copyfileobj(src_handle, dst_handle)


def _publish_upload_commit_copy_temp(temp_path: str, destination: str) -> None:
    os.link(temp_path, destination)


def _copy_upload_commit_target_atomically(
    source: str, destination: str, source_identity: Mapping[str, Any]
) -> dict[str, Any]:
    """以原子复制方式发布目标（跨盘回退路径）。

    先在同目录隐藏临时文件里复制，再无覆盖硬链接到目标（`runPublish` 闸内），
    最后复核目标身份。失败方向一律 fail closed：任何一步校验不过都不发布。
    """
    temp_path = os.path.join(
        os.path.dirname(destination), f"{UPLOAD_COMMIT_COPY_TEMP_PREFIX}{uuid.uuid4()}.tmp"
    )
    try:
        _copy_upload_commit_source_to_temp(source, temp_path)
        temp_identity = read_upload_commit_file_identity(temp_path, True, None)
        source_stat = os.lstat(source)
        if not upload_commit_stat_fields_match(source_stat, source_identity) or not upload_commit_contents_match(
            temp_identity, source_identity
        ):
            raise _bad_request(CODE_SOURCE_CHANGED, "Upload staging source changed during copy fallback")
        try:
            _publish_upload_commit_copy_temp(temp_path, destination)
        except OSError as error:
            code = _safe_publish_error_code(error)
            if code:
                raise UploadCommitSafePublishUnsupportedError() from None
            raise
        target_stat = os.lstat(destination)
        if not upload_commit_stat_fields_match(target_stat, temp_identity):
            raise _bad_request(CODE_SOURCE_CHANGED, "Upload commit copy changed during publication")
        return upload_commit_file_identity(target_stat, temp_identity["sha256"])
    finally:
        try:
            os.unlink(temp_path)
        except FileNotFoundError:
            pass
        except OSError as error:  # 只赦 ENOENT，其余记 warn 后继续
            logger.warning("Failed to remove upload commit copy temp: %s", error)


def _link_upload_commit_target(
    source: str, destination: str, source_identity: Mapping[str, Any]
) -> dict[str, Any]:
    """硬链接发布目标；跨盘时转入原子复制回退。"""
    try:
        _create_upload_commit_hard_link(source, destination)
    except OSError as error:
        if error.errno == errno.EXDEV:
            return _copy_upload_commit_target_atomically(source, destination, source_identity)
        if _safe_publish_error_code(error):
            raise UploadCommitSafePublishUnsupportedError() from None
        raise
    source_stat = os.lstat(source)
    target_stat = os.lstat(destination)
    if not upload_commit_stat_fields_match(source_stat, source_identity) or not upload_commit_stat_fields_match(
        target_stat, source_identity
    ):
        raise _bad_request(CODE_SOURCE_CHANGED, "Upload commit hard link changed during publication")
    return upload_commit_file_identity(target_stat, source_identity["sha256"])


def _read_owned_upload_commit_target_identity(
    source_path: str, target_path: str, source_identity: Mapping[str, Any]
) -> dict[str, Any] | None:
    """读取目标身份并确认它归本次提交所有。"""
    try:
        source_stat = os.lstat(source_path)
        target_stat = os.lstat(target_path)
    except FileNotFoundError:
        return None
    if not upload_commit_stat_fields_match(source_stat, source_identity):
        return None
    if upload_commit_stat_fields_match(target_stat, source_identity):
        return upload_commit_file_identity(target_stat, source_identity["sha256"])
    try:
        target = read_upload_commit_file_identity(target_path, False, None)
    except FileNotFoundError:
        return None
    except UploadCommitHttpError:
        return None
    if not upload_commit_contents_match(target, source_identity):
        return None
    return target


def _sync_upload_commit_targets(linked: Sequence[Mapping[str, Any]]) -> None:
    """对已发布目标做耐久屏障：身份复核、文件 fsync、目录 fsync。"""
    for link in linked:
        path_stat = os.lstat(link["destAbs"])
        if not upload_commit_stat_fields_match(path_stat, link["targetIdentity"]):
            raise _bad_request(CODE_SOURCE_CHANGED, "Upload commit target changed before durability barrier")
        # Windows 上 fsync 对只读句柄抛 EBADF，这里开读写做耐久同步。
        with open(link["destAbs"], "rb+") as handle:
            handle_stat = os.fstat(handle.fileno())
            if not upload_commit_stat_fields_match(handle_stat, link["targetIdentity"]):
                raise _bad_request(CODE_SOURCE_CHANGED, "Upload commit target changed before durability barrier")
            os.fsync(handle.fileno())
    for directory in {os.path.dirname(link["destAbs"]) for link in linked}:
        _sync_directory_best_effort(directory)


def _enroll_committed_uploads(
    workspace_dir: str, committed: Sequence[Mapping[str, str]], vault: Any
) -> list[dict[str, str]]:
    chat_context_prefixes = CHAT_CONTEXT_PREFIXES
    refs: list[dict[str, str]] = []
    for mapping in committed:
        if mapping["from"] == mapping["to"] or mapping["to"].startswith(chat_context_prefixes):
            continue
        target = _lexical_safe_resolve(workspace_dir, mapping["to"])
        try:
            outcome = vault.enroll_asset(target, metadata={"model": "user_uploaded"})
        except Exception as error:  # noqa: BLE001 — 单份失败记 warn 后跳过
            logger.warning("Failed to enroll committed upload: %s", error)
            continue
        if outcome.kind != "enrolled" or not outcome.record or not outcome.record.get("id"):
            logger.warning("Failed to enroll committed upload: %s", getattr(outcome, "reason", "rejected"))
            continue
        refs.append(
            {
                "path": mapping["to"],
                "attachment_source": "asset_vault",
                "attachment_id": outcome.record["id"],
            }
        )
    return refs


# ── 提交 ─────────────────────────────────────────


def _maybe_prune_upload_commit_ledgers(workspace_dir: str, preserve_operation_id: str) -> None:
    """按节流间隔清理过期 ledger。

    24h 才跑一次；保留窗口为 30 天，最多保留 1024 份（按 mtime 从新到旧排序，
    `preserve` 指定的那份始终豁免）。并发去重靠进程内锁，同一时刻只允许一个清理任务。
    """
    global _LEDGER_PRUNE_LOCK, _LAST_LEDGER_PRUNE_AT
    with _LEDGER_PRUNE_LOCK:
        now_ms = int(time.time() * 1000)
        if now_ms - _LAST_LEDGER_PRUNE_AT < UPLOAD_COMMIT_LEDGER_PRUNE_INTERVAL_MS:
            return
        listing = _list_upload_commit_state_files(workspace_dir, UPLOAD_COMMIT_LEDGER_DIR)
        if not listing:
            _LAST_LEDGER_PRUNE_AT = now_ms
            return
        if listing["truncated"]:
            logger.warning(
                "Upload commit ledger pruning capped at %d entries",
                MAX_UPLOAD_COMMIT_STATE_ENTRIES_PER_DIR,
            )
        ledgers: list[dict[str, Any]] = []
        for entry in listing["files"]:
            operation_id = entry["name"][: -len(".json")]
            if not UPLOAD_COMMIT_OPERATION_ID_PATTERN.match(operation_id):
                continue
            try:
                stat_result = os.lstat(entry["path"])
                if _is_regular_file_stat(stat_result):
                    ledgers.append(
                        {"operationId": operation_id, "filePath": entry["path"], "mtimeMs": _stat_ms(stat_result)}
                    )
            except OSError:
                continue
        ledgers.sort(key=lambda item: item["mtimeMs"], reverse=True)
        cutoff = now_ms - UPLOAD_COMMIT_LEDGER_RETENTION_MS
        for index, ledger in enumerate(ledgers):
            if ledger["operationId"] == preserve_operation_id:
                continue
            if ledger["mtimeMs"] < cutoff or index >= MAX_UPLOAD_COMMIT_LEDGERS:
                try:
                    os.unlink(ledger["filePath"])
                except OSError:
                    pass
        _LAST_LEDGER_PRUNE_AT = now_ms


_LEDGER_PRUNE_LOCK = threading.Lock()
_LAST_LEDGER_PRUNE_AT = 0


def _persist_upload_commit_ledger(
    workspace_dir: str, operation_id: str, paths: Sequence[str],
    committed: Sequence[Mapping[str, str]], expected_links: Sequence[Mapping[str, Any]],
) -> None:
    """持久化提交 ledger（含源与目标身份）。"""
    ledger_path = _resolve_state_path(workspace_dir, UPLOAD_COMMIT_LEDGER_DIR, operation_id, True)
    if not ledger_path:
        raise _bad_request(CODE_UNAVAILABLE, "Upload commit ledger is unavailable")
    expected_by_source = {link["from"]: link for link in expected_links}
    source_identities: list[Any] = []
    target_identities: list[Any] = []
    for mapping in committed:
        if mapping["from"] == mapping["to"]:
            source_identities.append(None)
            target_identities.append(None)
            continue
        destination_path = _resolve_published_upload_target(workspace_dir, mapping["to"])
        expected = expected_by_source.get(mapping["from"])
        if not expected:
            raise _bad_request(CODE_SOURCE_CHANGED, f"Invalid committed upload target: {mapping['to']}")
        try:
            _validate_upload_commit_file_stat_identity(expected["srcAbs"], expected["sourceIdentity"])
            _validate_upload_commit_file_stat_identity(destination_path, expected["targetIdentity"])
        except UploadCommitHttpError:
            raise _bad_request(CODE_SOURCE_CHANGED, f"Invalid committed upload target: {mapping['to']}") from None
        except FileNotFoundError:
            raise _bad_request(CODE_SOURCE_CHANGED, f"Invalid committed upload target: {mapping['to']}") from None
        if not upload_commit_contents_match(expected["targetIdentity"], expected["sourceIdentity"]):
            raise _bad_request(CODE_SOURCE_CHANGED, f"Invalid committed upload target: {mapping['to']}")
        source_identities.append(expected["sourceIdentity"])
        target_identities.append(expected["targetIdentity"])
    _atomic_write_json(
        ledger_path,
        {
            "version": UPLOAD_COMMIT_LEDGER_VERSION,
            "paths": list(paths),
            "committed": [dict(mapping) for mapping in committed],
            "sourceIdentities": source_identities,
            "targetIdentities": target_identities,
        },
    )


class _InFlightCommit:
    """同 operationId 的并发去重载体：后来者在此等待首提交结果。"""

    def __init__(self) -> None:
        self.done = threading.Event()
        self.result: dict[str, Any] | None = None
        self.error: BaseException | None = None


_IN_FLIGHT_LOCK = threading.Lock()
_IN_FLIGHT_COMMITS: dict[str, _InFlightCommit] = {}
_OPERATION_LOCK_GUARD = threading.Lock()
_OPERATION_LOCKS: dict[str, threading.Lock] = {}
_PUBLISH_LOCK = threading.Lock()


def _operation_lock(operation_id: str) -> threading.Lock:
    with _OPERATION_LOCK_GUARD:
        lock = _OPERATION_LOCKS.get(operation_id)
        if lock is None:
            lock = threading.Lock()
            _OPERATION_LOCKS[operation_id] = lock
        return lock


def commit_staged_files(
    workspace_dir: str,
    staging_paths: Sequence[str],
    operation_id: str | None,
    context_paths: Sequence[str],
    vault: Any,
) -> dict[str, Any]:
    """暂存提交入口。"""
    paths = list(staging_paths)
    validate_upload_commit_path_batch(paths)
    if operation_id and not UPLOAD_COMMIT_OPERATION_ID_PATTERN.match(operation_id):
        raise _bad_request(CODE_INVALID_OPERATION_ID, "Invalid upload commit operation id")
    if not operation_id and any(rel_path.startswith(UPLOAD_STAGING_PREFIXES) for rel_path in paths):
        raise _bad_request(CODE_BATCH_MISMATCH, "Staged files require an upload commit operation id")
    if len(set(paths)) != len(paths):
        raise _bad_request(CODE_BATCH_MISMATCH, "Upload commit paths must be unique")
    context_path_set = {value.replace("\\", "/") for value in context_paths}
    if any(value not in paths for value in context_path_set):
        raise _bad_request(CODE_BATCH_MISMATCH, "Upload commit context paths must be included in paths")

    if operation_id:
        with _IN_FLIGHT_LOCK:
            active = _IN_FLIGHT_COMMITS.get(operation_id)
            if active is None:
                active = _InFlightCommit()
                _IN_FLIGHT_COMMITS[operation_id] = active
                owner = True
            else:
                owner = False
        if not owner:
            active.done.wait()
            if active.error is not None:
                raise active.error
            assert active.result is not None
            return json.loads(json.dumps(active.result))
        try:
            with _operation_lock(operation_id):
                result = _commit_staged_files_task(workspace_dir, paths, operation_id, context_path_set, vault)
            active.result = result
            return result
        except BaseException as error:
            active.error = error
            raise
        finally:
            active.done.set()
            with _IN_FLIGHT_LOCK:
                _IN_FLIGHT_COMMITS.pop(operation_id, None)
    return _commit_staged_files_task(workspace_dir, paths, operation_id, context_path_set, vault)


def _commit_staged_files_task(
    workspace_dir: str, paths: Sequence[str], operation_id: str | None,
    context_path_set: set[str], vault: Any,
) -> dict[str, Any]:
    if operation_id:
        _maybe_prune_upload_commit_ledgers(workspace_dir, operation_id)
        replay = _load_upload_commit_ledger(workspace_dir, operation_id, paths, None)
        if replay:
            attachment_refs = _enroll_committed_uploads(workspace_dir, replay["committed"], vault)
            result: dict[str, Any] = dict(replay)
            if attachment_refs:
                result["attachment_refs"] = attachment_refs
            return result
    has_staged_paths = any(rel_path.startswith(UPLOAD_STAGING_PREFIXES) for rel_path in paths)
    staging_root = (
        _resolve_read_internal_directory(workspace_dir, UPLOAD_STAGING_DIR)
        if has_staged_paths
        else None
    )
    if has_staged_paths and not staging_root:
        raise _bad_request(CODE_UNAVAILABLE, "Upload staging directory is unavailable")

    staged: list[dict[str, Any]] = []
    for rel_path in paths:
        if not rel_path.startswith(UPLOAD_STAGING_PREFIXES):
            continue
        src_abs = _resolve_upload_staging_path(rel_path, workspace_dir)
        try:
            identity = _sync_upload_commit_source(src_abs)
        except UploadCommitHttpError:
            raise _bad_request(CODE_PATH_INVALID, f"Not a regular staged file: {rel_path}") from None
        except FileNotFoundError:
            raise _bad_request(CODE_PATH_INVALID, f"Not a regular staged file: {rel_path}") from None
        staged.append(
            {"relPath": rel_path, "srcAbs": src_abs, "filename": os.path.basename(rel_path), "identity": identity}
        )
    staged_by_path = {entry["relPath"]: entry for entry in staged}

    pending_journal = _load_upload_commit_journal(workspace_dir, operation_id, paths) if operation_id else None
    current_identities = [staged_by_path.get(rel_path, {}).get("identity") for rel_path in paths]
    identities = pending_journal["identities"] if pending_journal else current_identities
    if pending_journal:
        for index, rel_path in enumerate(paths):
            source = staged_by_path.get(rel_path)
            expected_identity = identities[index]
            if (source and (not expected_identity or not upload_commit_identities_match(source["identity"], expected_identity))) or (
                not source and expected_identity is not None
            ):
                raise _bad_request(CODE_SOURCE_CHANGED, "Upload staging source changed after commit intent")

    committed = (
        [dict(mapping) for mapping in pending_journal["committed"]]
        if pending_journal
        else _plan_upload_commit_mappings(workspace_dir, paths, staged_by_path, context_path_set)
    )
    linked: list[dict[str, Any]] = []
    try:
        if operation_id and (not pending_journal or pending_journal.get("terminalErrorCode")):
            _persist_upload_commit_journal(workspace_dir, operation_id, paths, committed, identities)
        for index, rel_path in enumerate(paths):
            source = staged_by_path.get(rel_path)
            if not source:
                continue
            expected_identity = identities[index]
            if not expected_identity:
                raise _bad_request(CODE_SOURCE_CHANGED, "Invalid upload commit source identity")
            while True:
                pending_destination = committed[index].get("to")
                if not pending_destination:
                    raise _bad_request(CODE_PATH_INVALID, "Invalid upload commit destination")
                dest_abs = _resolve_published_upload_target(workspace_dir, pending_destination)
                try:
                    destination_stat = os.lstat(dest_abs)
                except FileNotFoundError:
                    destination_stat = None
                existing_target_identity = (
                    _read_owned_upload_commit_target_identity(source["srcAbs"], dest_abs, expected_identity)
                    if destination_stat is not None
                    else None
                )
                if existing_target_identity:
                    linked.append(
                        {
                            "from": rel_path,
                            "srcAbs": source["srcAbs"],
                            "destAbs": dest_abs,
                            "sourceIdentity": expected_identity,
                            "targetIdentity": existing_target_identity,
                        }
                    )
                    break
                if destination_stat is not None:
                    reserved = {
                        _resolve_published_upload_target(workspace_dir, other_mapping["to"])
                        for other_index, other_mapping in enumerate(committed)
                        if other_index != index and other_mapping["from"] != other_mapping["to"]
                    }
                    reserved.add(dest_abs)
                    next_destination = _find_available_upload_commit_target(
                        source["filename"], reserved, os.path.dirname(dest_abs)
                    )
                    committed[index] = {
                        "from": rel_path,
                        "to": os.path.relpath(next_destination, workspace_dir).replace("\\", "/"),
                    }
                    if operation_id:
                        _persist_upload_commit_journal(workspace_dir, operation_id, paths, committed, identities)
                    continue
                try:
                    target_identity = _link_upload_commit_target(source["srcAbs"], dest_abs, expected_identity)
                except FileExistsError:
                    continue
                linked.append(
                    {
                        "from": rel_path,
                        "srcAbs": source["srcAbs"],
                        "destAbs": dest_abs,
                        "sourceIdentity": expected_identity,
                        "targetIdentity": target_identity,
                    }
                )
                break
        _sync_upload_commit_targets(linked)
        if operation_id:
            _persist_upload_commit_ledger(workspace_dir, operation_id, paths, committed, linked)
    except UploadCommitSafePublishUnsupportedError:
        if not linked and operation_id:
            try:
                _persist_upload_commit_journal(
                    workspace_dir, operation_id, paths, committed, identities,
                    terminal_error_code=UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED,
                )
            except Exception:  # noqa: BLE001 — 记不了终态就删 journal，避免留下坏记录
                _delete_upload_commit_journal(workspace_dir, operation_id)
                logger.warning(
                    "Failed to record the unsupported upload commit terminal state operation_id=%s: %s",
                    operation_id, paths,
                )
        if linked:
            logger.warning(
                "upload_commit_roll_forward_pending operation_id=%s count=%d",
                operation_id or "none", len(linked),
            )
        raise
    attachment_refs = _enroll_committed_uploads(workspace_dir, committed, vault)
    result = {"committed": committed}
    if attachment_refs:
        result["attachment_refs"] = attachment_refs
    return result


# ── abort / finalize───────────────────────────────


def abort_upload_commit(workspace_dir: str, operation_id: str, committed_paths: Sequence[str]) -> None:
    """中断提交。

    语义：**已发布的内容无法安全回滚**——存在 ledger 时回 409，让客户端重试原
    请求（幂等）；只有 journal（发布在途）同样回 409；仅当 journal 带终态码
    （文件系统不支持安全发布）时才清掉 journal 收工。
    """
    if not UPLOAD_COMMIT_OPERATION_ID_PATTERN.match(operation_id):
        raise _bad_request(CODE_INVALID_OPERATION_ID, "Invalid upload commit operation id")
    paths = list(committed_paths)
    validate_upload_commit_path_batch(paths)
    with _operation_lock(operation_id):
        ownership = _read_upload_commit_ownership(workspace_dir, operation_id)
        if not ownership:
            journal = _load_upload_commit_journal(workspace_dir, operation_id, [])
            if not journal:
                return
            if journal.get("terminalErrorCode") == UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED:
                _delete_upload_commit_journal(workspace_dir, operation_id)
                return
            logger.warning(
                "upload_commit_abort_deferred operation_id=%s count=%d",
                operation_id, len(paths),
            )
            raise _conflict(
                CODE_PUBLICATION_PENDING,
                "Upload publication is still pending; retry the same request",
            )
        mappings = ownership["mappings"]
        created_paths = [mapping["to"] for mapping in mappings if mapping["from"] != mapping["to"]]
        requested = set(paths)
        if len(requested) != len(paths) or any(path not in created_paths for path in paths):
            raise _bad_request(CODE_BATCH_MISMATCH, "Abort paths do not match the upload commit operation")
        logger.warning(
            "upload_commit_abort_deferred operation_id=%s count=%d", operation_id, len(requested)
        )
        raise _conflict(
            CODE_ROLLBACK_UNSAFE,
            "Published upload cannot be safely rolled back; retry the same request",
        )


def finalize_upload_commit(workspace_dir: str, operation_id: str) -> None:
    """提交收尾入口。"""
    if not UPLOAD_COMMIT_OPERATION_ID_PATTERN.match(operation_id):
        raise _bad_request(CODE_INVALID_OPERATION_ID, "Invalid upload commit operation id")
    with _operation_lock(operation_id):
        ownership = _read_upload_commit_ownership(workspace_dir, operation_id)
        if ownership:
            for mapping in ownership["mappings"]:
                _cleanup_owned_staging_source_impl(
                    workspace_dir, operation_id, mapping["from"], mapping["identity"]
                )
            try:
                os.unlink(ownership["ledgerPath"])
            except OSError:
                pass
        _delete_upload_commit_journal(workspace_dir, operation_id)


def _cleanup_owned_staging_source_impl(
    workspace_dir: str, operation_id: str, source_path: str, identity: Any
) -> None:
    """清理归本次提交所有的暂存源。

    只有身份核对通过才删；对不上说明暂存源被换过（可能另有用途），记 warn 保留。
    """
    if not identity or not source_path.startswith(UPLOAD_STAGING_PREFIXES):
        return
    staging_root = _resolve_read_internal_directory(workspace_dir, UPLOAD_STAGING_DIR)
    if not staging_root:
        return
    absolute_path = _resolve_upload_staging_path(source_path, workspace_dir)
    try:
        actual_identity = read_upload_commit_file_identity(absolute_path, False, None)
    except FileNotFoundError:
        return
    if not upload_commit_identities_match(actual_identity, identity):
        logger.warning(
            "upload_commit_staging_replacement_preserved operation_id=%s", operation_id
        )
        return
    _unlink_staged_upload_file(absolute_path)


# ── 删暂存 ───────────────────────────────────────


def delete_staged_files(workspace_dir: str, paths: Sequence[str]) -> None:
    validate_upload_commit_path_batch(list(paths))
    staged_paths = [rel_path for rel_path in paths if rel_path.startswith(UPLOAD_STAGING_PREFIXES)]
    if not staged_paths:
        return
    _release_terminal_upload_commit_journals_for_paths(workspace_dir, set(staged_paths))
    protected_sources = _collect_protected_upload_commit_sources(workspace_dir)
    if protected_sources["unsafe"]:
        raise _conflict(CODE_STATE_UNAVAILABLE, "Upload commit ownership state is unavailable")
    if any(rel_path in protected_sources["paths"] for rel_path in staged_paths):
        raise _conflict(CODE_STAGING_OWNED, "Staged upload belongs to an active commit operation")
    staging_root = _resolve_read_internal_directory(workspace_dir, UPLOAD_STAGING_DIR)
    if not staging_root:
        return
    for rel_path in paths:
        if not rel_path.startswith(UPLOAD_STAGING_PREFIXES):
            continue
        abs_path = _resolve_upload_staging_path(rel_path, workspace_dir)
        try:
            stat_result = os.lstat(abs_path)
        except FileNotFoundError:
            stat_result = None
        if stat_result is not None and _is_symlink_stat(stat_result):
            raise _bad_request(CODE_PATH_INVALID, f"Symbolic staged paths are not allowed: {rel_path}")
        _unlink_staged_upload_file(abs_path)


# ── 启动恢复（接线在 `server/entry.py` 的 `boot_workspace`）────────────────


def recover_upload_commit_journals(
    workspace_dir: str, vault: Any,
    max_hash_bytes: int = MAX_UPLOAD_COMMIT_STARTUP_RECOVERY_HASH_BYTES,
) -> None:
    """启动恢复：重放未完成的提交 journal。"""
    listing = _list_upload_commit_state_files(workspace_dir, UPLOAD_COMMIT_JOURNAL_DIR)
    if not listing:
        return
    recovery_hash_budget = {"remainingBytes": max(0, int(max_hash_bytes))}
    if listing["truncated"]:
        logger.warning(
            "Upload commit journal recovery capped at %d entries",
            MAX_UPLOAD_COMMIT_STATE_ENTRIES_PER_DIR,
        )
    for entry in listing["files"]:
        operation_id = entry["name"][: -len(".json")]
        if not UPLOAD_COMMIT_OPERATION_ID_PATTERN.match(operation_id):
            logger.warning("Discarding malformed upload commit journal %s", entry["name"])
            try:
                os.unlink(entry["path"])
            except OSError:
                pass
            continue
        try:
            journal = _load_upload_commit_journal(workspace_dir, operation_id, [])
        except UploadCommitHttpError as error:
            logger.warning("Malformed upload commit journal discarded %s: %s", operation_id, error)
            try:
                os.unlink(entry["path"])
            except OSError:
                pass
            continue
        except Exception as error:  # noqa: BLE001 — 读失败记 warn 后跳过，留待下次恢复
            logger.warning("Could not read upload commit journal %s: %s", operation_id, error)
            continue
        if not journal:
            continue
        if journal.get("terminalErrorCode") == UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED:
            logger.warning(
                "Startup recovery left unsupported upload commit operation_id=%s untouched", operation_id
            )
            continue
        try:
            commit_staged_files(workspace_dir, journal["paths"], operation_id, [], vault)
        except UploadCommitRecoveryBudgetExceededError:
            logger.warning(
                "Upload commit startup recovery paused after exhausting %s hash bytes", max_hash_bytes
            )
            break
        except Exception as error:  # noqa: BLE001 — 单份失败记 warn 后继续下一份
            logger.warning(
                "Upload commit recovery remains pending operation_id=%s: %s", operation_id, error
            )


def prune_abandoned_staged_uploads(workspace_dir: str) -> None:
    """清理超过 7 天的孤儿暂存文件与世代目录。"""
    staging_dir = _resolve_read_internal_directory(workspace_dir, UPLOAD_STAGING_DIR)
    if not staging_dir:
        return
    try:
        entries = list(os.scandir(staging_dir))
    except FileNotFoundError:
        return
    cutoff = int(time.time() * 1000) - UPLOAD_STAGING_RETENTION_MS
    protected_sources = _collect_protected_upload_commit_sources(workspace_dir)
    if protected_sources["unsafe"]:
        logger.warning("Skipping staged upload pruning because ownership state is incomplete")
        return
    protected_paths = protected_sources["paths"]
    for entry in entries:
        if entry.is_file():
            legacy_file = os.path.join(staging_dir, entry.name)
            relative_path = os.path.relpath(legacy_file, workspace_dir).replace("\\", "/")
            if relative_path in protected_paths:
                continue
            try:
                stat_result = os.lstat(legacy_file)
                if _is_regular_file_stat(stat_result) and _stat_ms(stat_result) < cutoff:
                    os.unlink(legacy_file)
            except OSError:
                continue
            continue
        if not entry.is_dir() or not UPLOAD_COMMIT_OPERATION_ID_PATTERN.match(entry.name):
            continue
        generation_dir = os.path.join(staging_dir, entry.name)
        try:
            generation_stat = os.lstat(generation_dir)
            if _is_symlink_stat(generation_stat) or not stat_module.S_ISDIR(generation_stat.st_mode):
                continue
            # Why 用 `with os.scandir(...)` 而不是 `with DirEntry`：`DirEntry` 不是
            # 上下文管理器（Python 3.14 的 `nt.DirEntry` 上直接 TypeError）；遍历器
            # 在 `os.rmdir` 前关闭，Windows 上目录句柄才不占着世代目录。
            with os.scandir(generation_dir) as scan:
                for file_entry in scan:
                    if not file_entry.is_file():
                        continue
                    file_path = os.path.join(generation_dir, file_entry.name)
                    relative_path = os.path.relpath(file_path, workspace_dir).replace("\\", "/")
                    if relative_path in protected_paths:
                        continue
                    try:
                        file_stat = os.lstat(file_path)
                        if _is_regular_file_stat(file_stat) and _stat_ms(file_stat) < cutoff:
                            os.unlink(file_path)
                    except OSError:
                        continue
            os.rmdir(generation_dir)
        except OSError as error:
            if error.errno not in (errno.ENOENT, errno.ENOTEMPTY):
                logger.warning("Failed to prune upload generation %s: %s", entry.name, error)


# ── 上传落盘入口 ─────────────────────────────────


def store_uploaded_file(
    file_bytes: bytes,
    original_name: str,
    *,
    folder: str | None,
    use_default_dir: bool,
    staging: bool,
    workspace_dir: str,
    default_base_dir: str,
    vault: Any,
) -> dict[str, Any]:
    """上传件的落盘入口。

    目标目录按四级选择：staging（且没有 folder/useDefaultDir）→ 暂存世代目录；
    folder → 词法安全解析；useDefaultDir → `default_base_dir`；否则工作区根。
    非暂存且扩展名能识别时 → 入册（`model: "user_uploaded"`）。
    """
    staging_generation_dir: str | None = None
    use_staging = staging and not folder and not use_default_dir
    if use_staging:
        upload_generation_dir = os.path.join(UPLOAD_STAGING_DIR, str(uuid.uuid4()))
        staging_dir = ensure_workspace_internal_directory(workspace_dir, upload_generation_dir, True)
        if not staging_dir:
            raise _bad_request(CODE_UNAVAILABLE, "Upload staging directory is unavailable")
        target_dir = staging_dir
        staging_generation_dir = staging_dir
    elif folder:
        target_dir = _lexical_safe_resolve(workspace_dir, folder)
    elif use_default_dir:
        target_dir = default_base_dir
    else:
        target_dir = workspace_dir
    os.makedirs(target_dir, exist_ok=True)
    decoded_name = decode_form_data_filename(original_name)
    safe_name = sanitize_upload_filename(decoded_name)
    try:
        dest = _write_file_exclusive(target_dir, safe_name, file_bytes)
    except BaseException:
        if staging_generation_dir:
            try:
                os.rmdir(staging_generation_dir)
            except OSError:
                pass
        raise
    extension = os.path.splitext(decoded_name)[1].lower()
    file_type = _file_type_for_extension(extension)
    upload_asset_meta: dict[str, Any] = {}
    relative_base = default_base_dir if use_default_dir else workspace_dir
    relative_path = os.path.relpath(dest, relative_base).replace("\\", "/")
    if not use_staging and file_type:
        # 入册探测之外没有别的包装层——入册抛错直接成为 500。
        outcome = vault.enroll_asset(dest, metadata={"model": "user_uploaded"})
        if outcome.kind == "enrolled" and outcome.record and outcome.record.get("id"):
            upload_asset_meta = {"id": outcome.record["id"]}
        else:
            upload_asset_meta = {"enrollError": outcome.reason}
            logger.warning("Failed to enroll uploaded asset: %s", outcome.reason)
    result: dict[str, Any] = {
        "ok": True,
        "path": relative_path,
        "relative": relative_path,
        **upload_asset_meta,
    }
    if use_staging:
        result["staged"] = True
    return result


def _file_type_for_extension(extension: str) -> str | None:
    """扩展名 → 文件类型；查 `EXT_TYPE_MAP` 全表。"""
    from canvas.media_file_types import EXT_TYPE_MAP

    return EXT_TYPE_MAP.get(extension)


__all__ = [
    "CHAT_CONTEXT_DIR",
    "CHAT_CONTEXT_PREFIXES",
    "CODE_BATCH_MISMATCH",
    "CODE_INVALID_OPERATION_ID",
    "CODE_PATH_INVALID",
    "CODE_PUBLICATION_PENDING",
    "CODE_ROLLBACK_UNSAFE",
    "CODE_SOURCE_CHANGED",
    "CODE_STAGING_OWNED",
    "CODE_STATE_INVALID",
    "CODE_STATE_UNAVAILABLE",
    "CODE_TARGET_EXHAUSTED",
    "CODE_UNAVAILABLE",
    "CODE_UNSAFE_INTERNAL_DIRECTORY",
    "UPLOAD_COMMIT_COPY_TEMP_PREFIX",
    "UPLOAD_COMMIT_COPY_TEMP_PREFIXES",
    "UPLOAD_COMMIT_JOURNAL_DIR",
    "UPLOAD_COMMIT_LEDGER_DIR",
    "UPLOAD_COMMIT_OPERATION_ID_PATTERN",
    "UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED",
    "UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED_MESSAGE",
    "UPLOAD_STAGING_DIR",
    "UPLOAD_STAGING_PREFIX",
    "UPLOAD_STAGING_PREFIXES",
    "UploadCommitHttpError",
    "UploadCommitRecoveryBudgetExceededError",
    "UploadCommitSafePublishUnsupportedError",
    "abort_upload_commit",
    "commit_staged_files",
    "decode_form_data_filename",
    "delete_staged_files",
    "ensure_workspace_internal_directory",
    "finalize_upload_commit",
    "parse_upload_commit_file_identity",
    "prune_abandoned_staged_uploads",
    "recover_upload_commit_journals",
    "sanitize_upload_filename",
    "store_uploaded_file",
    "upload_commit_contents_match",
    "upload_commit_file_identity",
    "upload_commit_identities_match",
    "upload_commit_stat_fields_match",
    "validate_upload_commit_path_batch",
]