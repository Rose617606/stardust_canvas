r"""项目归档的打包与解包。

导出：收集工作区文件、按排除表剔除内部/运行时件、把活库经单读事务快照成包内槽位、
写清单后在临时文件上完成 zip，再原子发布到目标路径。

导入：预检归档与磁盘余量，安全解压到工作区外的暂存目录，按需消毒文件名、重写路径
引用、剪枝垃圾件，最后整体改名到新目录；不合并、不替换当前工作区。

关键约束：
- 活库本体与伴生 `-wal`/`-shm`/`-journal` 不进包；包内槽位装的是快照，不带伴生文件。
- 导出侧用完整排除表（含活库与运行时锁）；导入剪枝只用归档垃圾表，避免误删快照。
- 解包落点必须在当前工作区之外，词法与 realpath 两道都判，防目录联结绕行。
- 导出不静默覆盖已存在目标；发布失败回滚临时文件与快照。
- 归档里同时出现两代内部目录时按歧义包拒绝，不猜测该读哪一代。

对外只依赖 `canvas.vault_archive` 的服务函数，不在本模块直接开 SQLite 连接。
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
import tempfile
import time
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Final, Mapping, Sequence

from canvas import internal_storage, vault_archive
# `trim_text`（JS `String.prototype.trim()` 的副本）：本文件两处名字处理（`normalize_portable_basename`
# 的三处、`project_name_override` 的一处）统一走它，不能走 `str.strip()`；两个方向的
# 差集都是静默的，见 `value_semantics.trim_text` 与 `test_bare_strip_call_sites.py`。
from canvas.value_semantics import trim_text
from canvas.workspace_guard_paths import WORKSPACE_GUARD_LOCK_SUBPATHS

logger = logging.getLogger(__name__)


# ── 常量表──────

ARCHIVE_MAGIC: Final = "stardust-project"
MANIFEST_NAME: Final = "manifest.json"
MANIFEST_VERSION: Final = 2
ARCHIVE_FORMAT_DEDUP: Final = 2
MAX_MANIFEST_BYTES: Final = 1 * 1024 * 1024
OPENCODE_PAYLOAD_NAME: Final = ".hub/opencode-export.json"
MAX_OPENCODE_PAYLOAD_BYTES: Final = 256 * 1024 * 1024
ALIASES_NAME: Final = ".hub/aliases.json"
MAX_ALIASES_BYTES: Final = 4 * 1024 * 1024
DEDUP_MIN_BYTES: Final = 256
SELF_HASH_MAX_BYTES: Final = 32 * 1024 * 1024

# 活库槽位：导出时写 `.stardust/index.sqlite`；导入也只认这个槽位。
VAULT_SLOT_NAME: Final = internal_storage.internal_relative_subpath("index.sqlite")

EOCD_SIGNATURE: Final = b"PK\x05\x06"
EOCD_SCAN_BYTES: Final = 70 * 1024
DISK_SPACE_MARGIN_BYTES: Final = 64 * 1024 * 1024
STAGING_STALE_MS: Final = 24 * 60 * 60 * 1000
PROJECTS_STAGING_DIR_NAME: Final = ".staging"
PROJECT_DIR_NAME_MAX_CHARS: Final = 20

# 暂存目录名前缀（`fsp.mkdtemp(path.join(stagingParent, "import-"))`）。
STAGING_DIR_PREFIX: Final = "import-"
STAGING_EXTRACTED_DIR_NAME: Final = "extracted"

# 导出临时件前缀：只认当前代。
EXPORT_TEMP_PREFIX: Final = internal_storage.PRIMARY_EXPORT_TEMP_PREFIX
EXPORT_TEMP_PREFIXES: Final = (EXPORT_TEMP_PREFIX,)

# 临时文件发布。
MAX_TEMP_ID_LENGTH: Final = 64
RETRYABLE_RENAME_CODES: Final = frozenset({"EBUSY", "EPERM", "EACCES"})
DEFAULT_RENAME_RETRIES: Final = 3
DEFAULT_RETRY_DELAY_MS: Final = 100
# ★ 目标已存在的归因格——`FilePublishError.reason` 与路由取码共用。
DESTINATION_EXISTS_REASON: Final = "destination_exists"

# 哈希与拷贝的块大小：大文件（视频）**不许整个读进内存**。
IO_CHUNK_BYTES: Final = 1024 * 1024

# 解压的权限位。
# ⚠️ 这三个必须是**数值常量**：Python 的 `stat.S_IFMT`/`S_IFDIR`/`S_IFLNK` 是**函数**
# （取掩码用），拿它们做位与会 TypeError。数值按 ZIP 外部属性的权限位定义
# （61440 / 16384 / 40960）。
_S_IFMT: Final = 0o170000
_S_IFDIR: Final = 0o040000
_S_IFLNK: Final = 0o120000
_PERMISSION_MASK: Final = 0o777
_DEFAULT_FILE_MODE: Final = 0o644
_DEFAULT_DIRECTORY_MODE: Final = 0o755
_PRIVATE_DIRECTORY_MODE: Final = 0o700
_DOS_DIRECTORY_ATTRIBUTE: Final = 0x10
_DOS_HOST_SYSTEM: Final = 0  # ZIP 的"创建主机"字节，MS-DOS/FAT


# ── 排除表────────────────────────────────────────────────────

EXCLUDED_NAMES: Final = frozenset(
    {
        "node_modules",
        ".git",
        ".DS_Store",
        ".cache",
        ".turbo",
        "dist",
        "build",
        "coverage",
        ".next",
        ".vite",
        # Python 字节码／虚拟环境：可重建、且 `.venv` 常以 100MB+ 计。
        "__pycache__",
        ".venv",
    }
)

# 内部目录里"永不进包"的相对片段（不含目录名前缀）。片段在 `.stardust` 下展开，
# 不把活库、缓存或垃圾打进包。
_INTERNAL_JUNK_SUBPATHS: Final = (
    "cache",
    "logs",
    # 活库的伴生文件：`VACUUM INTO` 从不产出它们，但若活的那几份在盘上，
    # 不许落到快照槽位旁边。
    "index.sqlite-wal",
    "index.sqlite-shm",
    "index.sqlite-journal",
    # ★ 生成结果缓存（`generation_result_cache.py` 的
    # `GENERATION_CACHE_FILENAME`）是**派生件**——7 天 TTL、可按任务重算 ⇒ 进包只会
    # 污染导出，还可能带上 WAL 残留。主库与伴生三件同排。
    # 这张表同时是**导入剪枝**的判据（`is_archive_junk`）⇒ 旧包里若带过它们，
    # 解包时一并剪掉；缓存不是事实源，删了由首次查询按需重建。
    "generation-cache.sqlite",
    "generation-cache.sqlite-wal",
    "generation-cache.sqlite-shm",
    "generation-cache.sqlite-journal",
    # 在途下载的暂存区 **＋ prepare-export 的快照产出地**：每次调用一个临时目录，
    # 排除它是为了 zip 确定性。
    ".tmp",
    # 半写的文本版本对象；`text-versions/objects/` 下的**成品随包**
    # （文档历史内容属于项目），`.tmp` 是未引用碎片。
    "text-versions/.tmp",
    # 缩略图缓存：纯派生数据，每工作区可到几十/几百 MB。
    ".thumbnails",
    # HLS/转码缓存：同上。
    ".video-streams",
    # 删除缓冲（`TrashBuffer`，~10s 后进系统回收站）：导出它＝把已删内容
    # 打进包。
    "trash",
)

EXCLUDED_SUBPATHS: Final = (
    ".opencode/cache",
    ".opencode/logs",
    *(
        relative_subpath
        for suffix in _INTERNAL_JUNK_SUBPATHS
        for relative_subpath in internal_storage.internal_relative_subpaths(suffix)
    ),
    # ★ 整目录排除的 Why：`logs/opencode-trace-*.jsonl` 含 LLM API token，
    # 进包＝凭据泄漏。
    "logs",
)

# 活库本体永不进包；槽位由快照填。
# 导出槽位名跟写目录（`VAULT_SLOT_NAME`），导入也只认这个槽位。
EXPORT_LIVE_ONLY_SUBPATHS: Final = internal_storage.internal_relative_subpaths(
    "index.sqlite"
)

# 工作区运行时锁：网关进程运行期间用 OS 字节区锁占住该文件
# （路径单一来路＝`canvas/workspace_guard_paths.py`；`server/instance_guard.py`
# 与这里共用的就是那份常量。Windows `msvcrt.locking` 连别的进程**读**都挡）⇒
# 它一旦被收进导出列表，`streaming_hash_file` 与 `archive.write` 都会
# `PermissionError [Errno 13]`，整次导出 500。它是运行时互斥件、不是项目内容
# ⇒ 导出排除。
# 仅导出排除、不参与导入剪枝（`is_archive_junk` 不含它）：锁是运行时状态，包里不该有；
# 万一旧包带了它，导入时留着也无害（下一个网关会把它当锁文件重新占用）。
EXPORT_RUNTIME_ONLY_SUBPATHS: Final = WORKSPACE_GUARD_LOCK_SUBPATHS

# store 不压缩的 28 种扩展名：它们已经被压过，再走 deflate 只烧 CPU。
STORE_ONLY_EXTENSIONS: Final = frozenset(
    {
        # images
        ".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".heic", ".heif",
        # video
        ".mp4", ".m4v", ".mov", ".webm", ".mkv",
        # audio
        ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".flac",
        # archives / compressed
        ".zip", ".gz", ".zst", ".br", ".7z", ".rar", ".jar",
        # fonts
        ".woff", ".woff2",
    }
)


# ── 错误族 ───────────────────────────────────────────────────────────────


class ArchiveBundlerError(Exception):
    """本文件错误族的根（调用方一个 `except` 就能收口）。"""


class InvalidProjectArchiveError(ArchiveBundlerError):
    """"不是本产品的项目归档"——preflight／三件读法的拒收文案（ 等）。"""


class ArchiveDiskSpaceError(ArchiveBundlerError):
    """磁盘闸不过。"""


class ZipExtractionError(ArchiveBundlerError):
    """安全解压的根级守卫不过。"""


class FilePublishError(ArchiveBundlerError):
    """`FilePublishError`：`reason` 是机器可判的归因格，`name` 按原因拼。

    `reason` 取值：`invalid_destination` / `parent_not_directory` / `root_unavailable` /
    `verification_failed` / `disk_full` / `destination_busy` / `permission_denied` /
    `publish_failed`。
    """

    def __init__(
        self,
        reason: str,
        message: str,
        *,
        phase: str = "prepare",
        code: str | None = None,
        path: str | None = None,
    ) -> None:
        super().__init__(message)
        self.name = "FilePublishError"
        self.reason = reason
        self.phase = phase
        self.code = code
        self.path = path


class ProjectExportDestinationError(ArchiveBundlerError):
    """`ProjectExportDestinationError`——导出目的地落在了项目内。"""

    def __init__(self, destination_path: Any) -> None:
        super().__init__("Export destination must be outside the project folder")
        self.name = "ProjectExportDestinationError"
        self.reason = "destination_inside_project"
        self.path = destination_path


class ProjectExportDestinationExistsError(ArchiveBundlerError):
    """目标已存在，拒绝静默覆盖。

    覆盖确认原本由保存对话框承担；服务层没有对话框 ⇒ 由这里拒绝，路由映射成 400。
    **理由**：导出产物是整份备份，用户把旧备份留在那里是有意的——静默替换等于让
    一次误操作吃掉上次的数据。
    """

    def __init__(self, destination_path: Any) -> None:
        super().__init__(f"导出目标已存在同名文件，不能覆盖：{destination_path}")
        self.name = "ProjectExportDestinationExistsError"
        self.reason = DESTINATION_EXISTS_REASON
        self.path = destination_path


class ProjectImportDestinationError(ArchiveBundlerError):
    """解包落点落在工作区内，拒绝。

    `destDir` 是调用方给的入参；解包会往落点写整棵归档内容，落进工作区＝外部归档
    可以覆盖或污染当前项目，所以这个安全面必须由服务层自己守。
    """

    def __init__(self, destination_path: Any) -> None:
        super().__init__("Import destination must be outside the workspace folder")
        self.name = "ProjectImportDestinationError"
        self.reason = "destination_inside_workspace"
        self.path = destination_path


# ── JS 内建的对应物 ──────────────────────────────────────────────────────


def js_iso_string(moment: datetime | None = None) -> str:
    """`new Date().toISOString()`：UTC、三位毫秒、`Z` 结尾。

    Why 不用 `isoformat()`：aware 时间给 `+00:00`、naive 时间连时区都不给，两种都
    不是目标形状；naive 时间按本机时区理解（与 JS 的行为一致）。
    """
    current = moment if moment is not None else datetime.now().astimezone()
    if current.tzinfo is None:
        current = current.astimezone()
    utc = current.astimezone(timezone.utc)
    return f"{utc.strftime('%Y-%m-%dT%H:%M:%S')}.{utc.microsecond // 1000:03d}Z"


def _error_code(error: BaseException) -> str | None:
    """`getErrorCode`：只有字符串 `code` 才算数（`errno` 数字不算）。"""
    code = getattr(error, "code", None)
    return code if isinstance(code, str) else None


def _os_error_code(error: BaseException) -> str | None:
    """`OSError` 的 `errno` → Node 错误码串（给 `RETRYABLE_RENAME_CODES` 用）。"""
    number = getattr(error, "errno", None)
    if not isinstance(number, int):
        return None
    return errno.errorcode.get(number)


def _js_basename(path_text: str) -> str:
    """Node `path.basename`：先剥尾部分隔符再取最后一段（与 `vault_archive._js_basename` 同形）。"""
    stripped = path_text.rstrip("/\\")
    if stripped == "":
        return "" if path_text == "" else path_text[-1]
    return os.path.basename(stripped)


def _looks_like_symlink(stat_result: os.stat_result) -> bool:
    """`Dirent.isSymbolicLink()` 的等价物（与 `upload_commit._is_symlink_stat` 同一判据）。

    Node 在 Windows 上把**一切 reparse point**（符号链接与目录联结）都判成 symbolic
    link；Python 的 `S_ISLNK` 只认前者，`st_reparse_tag != 0` 补上联结那一半。
    """
    if stat_module.S_ISLNK(stat_result.st_mode):
        return True
    return getattr(stat_result, "st_reparse_tag", 0) != 0


# ── 排除判据──────────────────────────────────────────────────


def should_store_uncompressed(rel_posix_path: str) -> bool:
    """`shouldStoreUncompressed`：按扩展名（小写）查 28 张清单。"""
    return posixpath.splitext(rel_posix_path)[1].lower() in STORE_ONLY_EXTENSIONS


def matches_any_subpath(rel_posix_path: str, subpaths: Sequence[str]) -> bool:
    """`matchesAnySubpath`：**等值或前缀加 `/`**（不是裸字符串前缀）。"""
    for sub in subpaths:
        if rel_posix_path == sub or rel_posix_path.startswith(f"{sub}/"):
            return True
    return False


def is_archive_junk(rel_posix_path: str) -> bool:
    """`isArchiveJunk`：路径**任一分量**命中黑名单名，或命中子路径表。

    ★ 导入剪枝用的就是它——**不含** `EXPORT_LIVE_ONLY_SUBPATHS`（ 的判据分家）。
    """
    if not rel_posix_path:
        return False
    for segment in rel_posix_path.split("/"):
        if segment in EXCLUDED_NAMES:
            return True
    return matches_any_subpath(rel_posix_path, EXCLUDED_SUBPATHS)


def is_excluded(rel_posix_path: str) -> bool:
    """`isExcluded`：`isArchiveJunk` ＋ 活库那条 ＋ 运行时锁。

    **导出**用这个；导入剪枝用 `is_archive_junk`（判据分家见模块头）。
    """
    if not rel_posix_path:
        return False
    return (
        is_archive_junk(rel_posix_path)
        or matches_any_subpath(rel_posix_path, EXPORT_LIVE_ONLY_SUBPATHS)
        or matches_any_subpath(rel_posix_path, EXPORT_RUNTIME_ONLY_SUBPATHS)
    )


# ── 清单与默认文件名──────────────────────────────────────────


def build_manifest(
    folder_path: str,
    opencode_session_count: int,
    app_version: str,
    archive_format: int,
    dedup_alias_count: int,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """构造 9 键清单；键按固定顺序插入，序列化后即为线上字节顺序。"""
    manifest: dict[str, Any] = {}
    manifest["magic"] = ARCHIVE_MAGIC
    manifest["manifestVersion"] = MANIFEST_VERSION
    manifest["name"] = _js_basename(folder_path) or "project"
    manifest["appVersion"] = app_version
    manifest["exportedAt"] = js_iso_string(now)
    manifest["sourceDirectory"] = folder_path
    manifest["opencodeSessionCount"] = opencode_session_count
    manifest["archiveFormat"] = archive_format
    manifest["dedupAliasCount"] = dedup_alias_count
    return manifest


def get_default_export_file_name(folder_path: str, *, now: datetime | None = None) -> str:
    """`getDefaultExportFileName`：`<名>-<ISO 前 19 位，: 与 . 换 ->.zip`。"""
    name = _js_basename(folder_path) or "project"
    stamp = js_iso_string(now)[:19].replace(":", "-").replace(".", "-")
    return f"{name}-{stamp}.zip"


# ── 临时文件＋原子替换──────────────────────────────────────────


def _publish_reason(phase: str, code: str | None) -> str:
    """发布失败的 reason：校验阶段优先，再按错误码分盘满/忙/权限，其余兜底。"""
    if phase == "verify":
        return "verification_failed"
    if code == "ENOSPC":
        return "disk_full"
    if phase == "commit" and code == "EBUSY":
        return "destination_busy"
    if code in ("EACCES", "EPERM"):
        return "permission_denied"
    return "publish_failed"


class StreamingFilePublisher:
    """`StreamingFilePublisher`：写到临时文件、验过再 `rename` 落位。

    Why 要这一层：导出是"长流 + 可能中途炸（盘满/被中断）"的操作。直接往目标路径写，
    炸了就留一个**半成品 zip**在用户眼皮底下；这一层的契约是
    **目的地永远只出现完整产物**。
    """

    def __init__(
        self,
        *,
        rename_retries: int = DEFAULT_RENAME_RETRIES,
        retry_delay_ms: int = DEFAULT_RETRY_DELAY_MS,
        create_temp_id: Callable[[], str] | None = None,
    ) -> None:
        self.rename_retries = max(0, rename_retries)
        self.retry_delay_ms = max(0, retry_delay_ms)
        self._create_temp_id = create_temp_id or (lambda: str(uuid.uuid4()))

    # 归一目的地。
    def normalize_destination(self, destination_path: Any) -> str:
        if not isinstance(destination_path, str) or destination_path == "":
            raise FilePublishError(
                "invalid_destination", "Invalid export destination", path=destination_path
            )
        try:
            normalized = os.path.abspath(destination_path)
        except ValueError as error:
            raise FilePublishError(
                "invalid_destination",
                "Invalid export destination",
                code=_os_error_code(error),
                path=destination_path,
            ) from error
        if _js_basename(normalized) == "":
            # `path.parse(p).base` 为空 ＝ 纯根。
            raise FilePublishError(
                "invalid_destination", "Invalid export destination", path=normalized
            )
        return normalized

    def prepare(self, destination_path: Any) -> dict[str, str]:
        """`prepare`：归一路径 → 建父目录 → 生成 `<parent>/.stardust-export-<pid>-<id>.part`。"""
        try:
            return self._prepare(destination_path)
        except FilePublishError:
            raise
        except Exception as error:  # noqa: BLE001 — 所有异常统一过归因表
            raise self.to_publish_error(error, "prepare", destination_path) from error

    def _prepare(self, destination_path: Any) -> dict[str, str]:
        target_path = self.normalize_destination(destination_path)
        parent_path = os.path.dirname(target_path)
        self._prepare_parent(parent_path)
        temp_path = self._allocate_temp_path(parent_path, target_path)
        return {"destinationPath": target_path, "tempPath": temp_path}

    def _allocate_temp_path(self, parent_path: str, target_path: str) -> str:
        """生成 `<parent>/.stardust-export-<pid>-<safe-id>.part`；空 id 拒绝。"""
        raw_temp_id = self._create_temp_id()
        temp_id = re.sub(r"[^a-zA-Z0-9_-]", "", raw_temp_id)[:MAX_TEMP_ID_LENGTH]
        if not temp_id:
            raise FilePublishError(
                "invalid_destination", "无法分配导出临时文件", path=target_path
            )
        return os.path.join(
            parent_path, f"{EXPORT_TEMP_PREFIX}{os.getpid()}-{temp_id}.part"
        )

    def commit(
        self, publication: Mapping[str, str], validator: Callable[[str], None] | None = None
    ) -> None:
        """先跑 validator，再改名落位；任一步失败都删临时文件并按阶段归因。"""
        if validator is not None:
            self._verify_publication(publication, validator)
        self._commit_publication(publication)

    def _verify_publication(
        self, publication: Mapping[str, str], validator: Callable[[str], None]
    ) -> None:
        try:
            validator(publication["tempPath"])
        except Exception as error:  # noqa: BLE001 —— 校验失败走归因表
            self._remove_temp_file(publication["tempPath"])
            raise self.to_publish_error(
                error, "verify", publication["tempPath"]
            ) from error

    def _commit_publication(self, publication: Mapping[str, str]) -> None:
        try:
            if os.path.lexists(publication["destinationPath"]):
                raise FilePublishError(
                    DESTINATION_EXISTS_REASON,
                    f"文件发布失败：{DESTINATION_EXISTS_REASON}："
                    f"{publication['destinationPath']}",
                    phase="commit",
                    code="EEXIST",
                    path=publication["destinationPath"],
                )
            self._rename_with_retry(
                publication["tempPath"], publication["destinationPath"]
            )
        except Exception as error:  # noqa: BLE001 —— 落位失败走归因表
            self._remove_temp_file(publication["tempPath"])
            raise self.to_publish_error(
                error, "commit", publication["destinationPath"]
            ) from error

    def rollback(self, publication: Mapping[str, str]) -> None:
        """`rollback`：删临时文件，**吞掉错误**（幂等）。"""
        self._remove_temp_file(publication["tempPath"])

    def normalize_write_error(self, error: BaseException, affected_path: str) -> FilePublishError:
        """`normalizeWriteError`：给"自己管流"的调用方用。"""
        return self.to_publish_error(error, "write", affected_path)

    def _prepare_parent(self, parent_path: str) -> None:
        """`prepareParent`。"""
        try:
            parent_stat = os.stat(parent_path)
        except OSError as error:
            code = _os_error_code(error)
            if code == "ENOTDIR":
                raise FilePublishError(
                    "parent_not_directory",
                    "Export destination parent is not a directory",
                    code=code,
                    path=parent_path,
                ) from error
            if code != "ENOENT":
                raise
            if os.path.dirname(parent_path) == parent_path:
                # 父就是文件系统根，且它不存在。
                raise FilePublishError(
                    "root_unavailable",
                    "导出目的地的文件系统根不可用",
                    code="ENOENT",
                    path=parent_path,
                ) from error
        else:
            if not stat_module.S_ISDIR(parent_stat.st_mode):
                raise FilePublishError(
                    "parent_not_directory",
                    "Export destination parent is not a directory",
                    path=parent_path,
                )
            return
        os.makedirs(parent_path, exist_ok=True)

    def _rename_with_retry(self, source_path: str, destination_path: str) -> None:
        """`renameWithRetry`：`EBUSY/EPERM/EACCES` 指数退避重试。"""
        attempt = 0
        while True:
            try:
                os.replace(source_path, destination_path)
                return
            except OSError as error:
                code = _os_error_code(error)
                if code not in RETRYABLE_RENAME_CODES or attempt >= self.rename_retries:
                    raise
                time.sleep((self.retry_delay_ms * (2**attempt)) / 1000)
                attempt += 1

    @staticmethod
    def _remove_temp_file(temp_path: str) -> None:
        try:
            os.remove(temp_path)
        except OSError:
            pass  # `rm(..., {force:true})` 吞掉一切

    @staticmethod
    def to_publish_error(
        error: BaseException, phase: str, affected_path: str
    ) -> FilePublishError:
        """按阶段与错误码归因；文案恒为 `文件发布失败：<reason>：<detail>`。"""
        if isinstance(error, FilePublishError):
            return error
        code = _os_error_code(error)
        reason = _publish_reason(phase, code)
        detail = str(error)
        error_path = getattr(error, "filename", None)
        return FilePublishError(
            reason,
            f"文件发布失败：{reason}：{detail}",
            phase=phase,
            code=code,
            path=error_path if isinstance(error_path, str) else affected_path,
        )


# ── 导出目的地守卫────────────────────────────────────────────


def is_same_or_within_directory(directory_path: str, candidate_path: str) -> bool:
    """`isSameOrWithinDirectory`：**`path.relative` 判据**，不是字符串前缀。

    Why 不用 `startswith`：`ws2` 与 `ws` 是兄弟目录，前缀判据会把 `ws2` 误判成
    "在 ws 内"——那正好是这道守卫最该拦住的一类。
    """
    try:
        relative = os.path.relpath(
            os.path.abspath(candidate_path), os.path.abspath(directory_path)
        )
    except ValueError:
        # 跨盘符：Node 的 `path.win32.relative` 回绝对路径 ⇒ 落 `isAbsolute` 那支被拒；
        # Python 直接抛。等价处置：**在里面**（被拒）。
        return True
    if relative == "":
        return True
    if relative == ".." or relative.startswith(f"..{os.sep}"):
        return False
    return not os.path.isabs(relative)


def assert_project_export_destination(project_path: str, destination_path: str) -> None:
    """`assertProjectExportDestination`：**两道**判据。

    第一道对 `resolve` 后的词法路径；第二道对 **realpath 规范化后**的路径（防
    symlink／目录联结绕过）。realpath 失败 ⇒ `FilePublishError`
    （`EACCES/EPERM` ⇒ `permission_denied`，否则 `invalid_destination`）。
    """
    resolved_project = os.path.abspath(project_path)
    resolved_destination = os.path.abspath(destination_path)
    if is_same_or_within_directory(resolved_project, resolved_destination):
        raise ProjectExportDestinationError(resolved_destination)
    try:
        canonical_project = os.path.realpath(resolved_project)
        canonical_destination = _resolve_canonical_destination(resolved_destination)
    except OSError as error:
        code = _os_error_code(error)
        raise FilePublishError(
            "permission_denied" if code in ("EACCES", "EPERM") else "invalid_destination",
            "导出目的地无法验证",
            code=code,
            path=resolved_destination,
        ) from error
    if is_same_or_within_directory(canonical_project, canonical_destination):
        raise ProjectExportDestinationError(resolved_destination)


def _assert_export_destination_absent(destination_path: str) -> None:
    """目标存在就拒绝——导出**绝不**静默覆盖。

    用 `lexists`（不是 `exists`）：悬空符号链接本身也是一个"已存在的目标"，
    `os.replace` 会把它换掉；这里按"会被覆盖的东西"一视同仁地拒。
    """
    if os.path.lexists(destination_path):
        raise ProjectExportDestinationExistsError(destination_path)


def assert_import_destination_outside_workspace(
    workspace_dir: str, destination_dir: str
) -> None:
    """解包落点不许落在工作区内。

    两道判据：① 对 `abspath` 后的词法路径；② 对 realpath 规范化后的路径
    （防 symlink／目录联结把"外面"的路径解析回工作区）。

    Why 是硬守卫而不是提示：`destDir` 是调用方给的入参，而解包会把整棵归档内容
    写进去——落进工作区等于让外部归档覆盖或污染当前项目。
    """
    resolved_workspace = os.path.abspath(os.fspath(workspace_dir))
    resolved_destination = os.path.abspath(os.fspath(destination_dir))
    if is_same_or_within_directory(resolved_workspace, resolved_destination):
        raise ProjectImportDestinationError(resolved_destination)
    try:
        canonical_workspace = os.path.realpath(resolved_workspace)
        canonical_destination = _resolve_canonical_destination(resolved_destination)
    except OSError as error:
        # ★ 解析不了 ⇒ 无法证明目的地在工作区外，**拒绝**（fail-closed）。
        # 旧口径放行等于把安全判断交给一个未知状态；保留日志（工程规范第 7 条）再抛，
        # 路由按既有映射回 400 `IMPORT_DEST_INSIDE_WORKSPACE`。
        logger.warning(
            "import destination canonical check failed for %s: %s",
            resolved_destination,
            error,
        )
        raise ProjectImportDestinationError(resolved_destination) from error
    if is_same_or_within_directory(canonical_workspace, canonical_destination):
        raise ProjectImportDestinationError(resolved_destination)


def _resolve_canonical_destination(destination_path: str) -> str:
    """`resolveCanonicalDestination`（-...`）：目标已存在 ⇒ 对**目标自身** realpath；
    不存在 ⇒ 逐段向上找**已存在的祖先**做 realpath，再把缺失的尾段拼回去——因为目的地
    文件通常还不存在（`realpath` 对不存在的路径在 Windows 上会原样返回，判不出 symlink
    绕行）。

    Why 先判目标自身（复核补网）：祖先 realpath ＋ 拼 basename 只解析了父链；
    末段自己就是目录联结时（`destDir` 直接指向工作区），拼出来的仍是词法路径——词法
    在外、真身在里，守卫会漏。用 `lexists` 与导出侧的"已存在"判据同口径：悬空链接
    本身也是一条会被写穿的路径。
    """
    if os.path.lexists(destination_path):
        return os.path.realpath(destination_path)
    existing_ancestor = os.path.dirname(destination_path)
    missing_segments = [os.path.basename(destination_path)]
    while True:
        try:
            canonical_ancestor = os.path.realpath(existing_ancestor)
        except OSError:
            raise
        if os.path.exists(canonical_ancestor) or os.path.dirname(existing_ancestor) == existing_ancestor:
            return os.path.join(canonical_ancestor, *reversed(missing_segments))
        missing_segments.append(os.path.basename(existing_ancestor))
        existing_ancestor = os.path.dirname(existing_ancestor)


def resolve_default_project_export_path(project_path: str, file_name: str) -> str:
    """默认导出落点。

    候选只有"项目目录的兄弟目录"这一档，且它恒在项目之外；导出不落在项目内部，
    也不依赖调用方另传下载目录。
    """
    return os.path.join(os.path.dirname(os.path.abspath(project_path)), file_name)


# ── 收集与哈希────────────────────────────────────────────────


def collect_files(root_dir: str, log: logging.Logger) -> list[dict[str, Any]]:
    """`collectFiles`：递归收文件，**目录项按 `readdir` 序**。

    两道跳：路径命中 `is_excluded`（排除表 ＋ 活库）、条目是 symlink（跳过＋warn，
    ——导出侧不跟链接，否则会把工作区外的整棵树装进包）。
    """
    collected: list[dict[str, Any]] = []
    _collect_into(root_dir, "", log, collected)
    return collected


def _collect_into(
    root_dir: str, rel_dir: str, log: logging.Logger, collected: list[dict[str, Any]]
) -> None:
    """★ **fail-closed**：`readdir` / `stat` 抛就让它抛出去（这里**没有** try）。

    Why 这一格必须是 fail-closed：`collectFiles` 在 `performProjectExport` 的 try 里，
    抛出去 ⇒ 外层 catch 走 `publisher.rollback` ＋ 删快照 ⇒ **包不落盘**。若在这里
    静默跳过读不了的子树，产出的包会"看着成功、实际少一棵"——那是**备份/迁移场景里
    最坏的一种失败**（用户以为备好了，恢复时才发现缺文件）。宁可整次导出失败。
    """
    absolute_dir = os.path.join(root_dir, rel_dir) if rel_dir else root_dir
    with os.scandir(absolute_dir) as scan:
        entries = list(scan)
    for entry in entries:
        rel_posix = f"{rel_dir}/{entry.name}" if rel_dir else entry.name
        if is_excluded(rel_posix):
            continue
        # 同上：`stat` 无 try——读不到大小就别猜。
        entry_stat = entry.stat(follow_symlinks=False)
        if _looks_like_symlink(entry_stat):
            log.warning(f"skip symlink: {rel_posix}")
            continue
        if stat_module.S_ISDIR(entry_stat.st_mode):
            _collect_into(root_dir, rel_posix, log, collected)
        elif stat_module.S_ISREG(entry_stat.st_mode):
            collected.append(
                {"relPosix": rel_posix, "absPath": entry.path, "size": entry_stat.st_size}
            )


def streaming_hash_file(abs_path: str) -> str:
    """`streamingHashFile`：流式 sha256，取 **hex 前 16 位**。

    Why 流式：这条路会撞上几百 MB 的视频文件；整个读进内存是没必要的峰值。
    """
    digest = hashlib.sha256()
    with open(abs_path, "rb") as stream:
        while True:
            chunk = stream.read(IO_CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()[:16]


def zip_has_eocd(zip_path: str) -> bool:
    """`zipHasEocd`：末 `min(70KB, size)` 里找 `PK\\x05\\x06`。

    ⚠️ 它**不是"扫中央目录"**，只是"末尾出现过这个签名"——判据可以这么宽。
    """
    with open(zip_path, "rb") as handle:
        size = os.fstat(handle.fileno()).st_size
        if size < len(EOCD_SIGNATURE):
            return False
        read_length = min(EOCD_SCAN_BYTES, size)
        handle.seek(size - read_length)
        tail = handle.read(read_length)
    return tail.rfind(EOCD_SIGNATURE) != -1


# ── 导出器────────────────────────────────────────────────────


def _require_export_source(folder_path: str) -> None:
    stat_result = os.stat(folder_path)
    if not stat_module.S_ISDIR(stat_result.st_mode):
        raise ArchiveBundlerError(f"Not a directory: {folder_path}")


def _resolve_export_destination(folder_path: str, dest_path: Any) -> str:
    """解析导出落点并立即做守卫与“目标必须不存在”检查。"""
    resolved_dest = (
        dest_path
        if dest_path is not None
        else resolve_default_project_export_path(
            folder_path, get_default_export_file_name(folder_path)
        )
    )
    assert_project_export_destination(folder_path, resolved_dest)
    _assert_export_destination_absent(os.path.abspath(resolved_dest))
    return resolved_dest


def _take_export_snapshot(
    service: Any, folder_path: str
) -> tuple[str, str | None]:
    """返回 (快照文件, None)。

    快照恒落工作区的 `.stardust/.tmp`，没有系统临时目录的降级支路。
    """
    snapshot_dir = str(internal_storage.internal_dir_for_write(folder_path) / ".tmp")
    snapshot_abs_path = os.path.join(
        snapshot_dir, f"vault-snapshot-{uuid.uuid4()}.sqlite"
    )
    os.makedirs(snapshot_dir, exist_ok=True)
    vault_archive.snapshot_vault(service, snapshot_abs_path, folder_path)
    return snapshot_abs_path, None


def _collect_export_asset_hashes(
    service: Any, folder_path: str, log: logging.Logger
) -> dict[str, str]:
    """资产哈希失败只降级为空表（去重裸奔），不阻断导出。"""
    try:
        rows = vault_archive.list_all_vault_rows_for_workspace(service, folder_path)
        return vault_archive.build_asset_hashes(rows)
    except Exception as error:  # noqa: BLE001 —— 去重是增强，不是导出前提
        log.warning(
            f"asset-hashes failed for {folder_path}: {error} (continuing without dedup)"
        )
        return {}


def _recheck_export_destination(
    folder_path: str,
    resolved_dest: str,
    snapshot_abs_path: str,
    snapshot_temp_dir: str | None,
    log: logging.Logger,
) -> None:
    try:
        assert_project_export_destination(folder_path, resolved_dest)
        _assert_export_destination_absent(os.path.abspath(resolved_dest))
    except Exception:
        _remove_export_snapshot(snapshot_abs_path, snapshot_temp_dir, log)
        raise


def _prepare_export_publication(
    resolved_dest: str,
    snapshot_abs_path: str,
    snapshot_temp_dir: str | None,
    log: logging.Logger,
) -> tuple[StreamingFilePublisher, dict[str, str]]:
    publisher = StreamingFilePublisher()
    try:
        return publisher, publisher.prepare(resolved_dest)
    except Exception:
        _remove_export_snapshot(snapshot_abs_path, snapshot_temp_dir, log)
        raise


def _remove_export_snapshot(
    snapshot_abs_path: str, temp_dir: str | None, log: logging.Logger
) -> None:
    """删快照文件；只有本轮自建的系统临时目录才整目录清掉，永不按名字删。"""
    _remove_quietly(snapshot_abs_path, log)
    if temp_dir is not None:
        shutil.rmtree(temp_dir, ignore_errors=True)


def export_project_to_zip(
    service: Any,
    dest_path: Any,
    app_version: str,
    log: logging.Logger,
    *,
    source_dir: str | None = None,
) -> dict[str, Any]:
    """导出项目 zip：目录闸 → 目的地守卫 → 快照 → 哈希 → 再守卫 → 写包 → 落位。

    快照失败是致命错误；资产哈希失败降级为空表；写包失败回滚临时文件并删快照。
    """
    folder_path = source_dir if source_dir is not None else os.fspath(service.workspace_dir)
    _require_export_source(folder_path)
    resolved_dest = _resolve_export_destination(folder_path, dest_path)

    snapshot_abs_path, snapshot_temp_dir = _take_export_snapshot(service, folder_path)
    asset_hashes = _collect_export_asset_hashes(service, folder_path, log)
    _recheck_export_destination(
        folder_path, resolved_dest, snapshot_abs_path, snapshot_temp_dir, log
    )

    publisher, publication = _prepare_export_publication(
        resolved_dest, snapshot_abs_path, snapshot_temp_dir, log
    )
    try:
        result = _write_archive(
            folder_path,
            publication,
            app_version,
            log,
            snapshot_abs_path=snapshot_abs_path,
            asset_hashes=asset_hashes,
        )
    except Exception:
        publisher.rollback(publication)
        _remove_export_snapshot(snapshot_abs_path, snapshot_temp_dir, log)
        raise

    _remove_export_snapshot(snapshot_abs_path, snapshot_temp_dir, log)
    return result


def _dedup_key_for_file(
    file: Mapping[str, Any],
    asset_hashes: Mapping[str, str],
    log: logging.Logger,
) -> str | None:
    """给大于阈值且有可用指纹的文件算去重键；算不出回 None。"""
    if file["size"] <= DEDUP_MIN_BYTES:
        return None
    vault_hash = asset_hashes.get(file["relPosix"])
    if vault_hash:
        return vault_hash
    if file["size"] > SELF_HASH_MAX_BYTES:
        return None
    try:
        return f"sha:{streaming_hash_file(file['absPath'])}"
    except OSError as error:
        log.warning(
            f"hash failed for {file['relPosix']}: {error}; writing without dedup"
        )
        return None


def _write_collected_file(
    archive: zipfile.ZipFile, file: Mapping[str, Any]
) -> None:
    archive.write(
        file["absPath"],
        arcname=file["relPosix"],
        compress_type=(
            zipfile.ZIP_STORED
            if should_store_uncompressed(file["relPosix"])
            else zipfile.ZIP_DEFLATED
        ),
    )


def _write_opencode_payload(
    archive: zipfile.ZipFile,
    folder_path: str,
    log: logging.Logger,
) -> int:
    """写入会话 payload；失败仅 warn 并回 0（导出纯文件包）。"""
    try:
        payload = vault_archive.export_opencode_data(folder_path, log)
        if not payload:
            return 0
        archive.writestr(OPENCODE_PAYLOAD_NAME, _compact_json(payload))
        return payload["sessionCount"]
    except Exception as error:  # noqa: BLE001 —— 会话数据是增强，失败不回滚
        log.warning(
            f"OpenCode session export failed for {folder_path}; "
            f"continuing with files only: {error}"
        )
        return 0


def _validate_export_archive(candidate: str) -> None:
    if not zip_has_eocd(candidate):
        raise ArchiveBundlerError(
            "导出没有生成完整的归档包（缺少中央目录结束记录）。"
            "导出中断的可能性最大——应用退出、磁盘写满或工作区"
            "在中途被关闭，都会造成这个结果。"
            "这次没有写出任何文件，请重新导出。"
        )


def _write_archive(
    folder_path: str,
    publication: Mapping[str, str],
    app_version: str,
    log: logging.Logger,
    *,
    snapshot_abs_path: str,
    asset_hashes: Mapping[str, str],
) -> dict[str, Any]:
    """写 zip 内容：文件与去重 alias → 快照 → 会话 payload → manifest → commit。"""
    temp_path = publication["tempPath"]
    aliases: list[dict[str, str]] = []
    seen_by_key: dict[str, str] = {}
    opencode_session_count = 0

    with zipfile.ZipFile(temp_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for file in collect_files(folder_path, log):
            key = _dedup_key_for_file(file, asset_hashes, log)
            if key is not None:
                existing = seen_by_key.get(key)
                if existing is not None:
                    aliases.append({"from": file["relPosix"], "to": existing})
                    continue
                seen_by_key[key] = file["relPosix"]
            _write_collected_file(archive, file)

        archive.write(snapshot_abs_path, arcname=VAULT_SLOT_NAME)
        opencode_session_count = _write_opencode_payload(archive, folder_path, log)

        if aliases:
            archive.writestr(
                ALIASES_NAME, _compact_json({"version": 1, "entries": aliases})
            )

        manifest = build_manifest(
            folder_path,
            opencode_session_count,
            app_version,
            ARCHIVE_FORMAT_DEDUP,
            len(aliases),
        )
        archive.writestr(MANIFEST_NAME, json.dumps(manifest, indent=2, ensure_ascii=False))

    publisher = StreamingFilePublisher()
    publisher.commit(publication, _validate_export_archive)

    final_size = os.stat(publication["destinationPath"]).st_size
    return {
        "filePath": publication["destinationPath"],
        "size": final_size,
        "opencodeSessionCount": opencode_session_count,
        "dedupAliasCount": len(aliases),
    }


def _compact_json(value: Any) -> str:
    """`JSON.stringify(value)`（**紧凑**）——aliases 与 payload 用它。"""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _remove_quietly(target: str, log: logging.Logger) -> None:
    """`rm(..., {force:true}).catch(warn)`：删不掉只 warn。"""
    try:
        os.remove(target)
    except FileNotFoundError:
        pass
    except OSError as error:
        log.warning(f"cleanup failed for {target}: {error}")


# ── preflight─────────────────────────────────────────────────

_MANIFEST_ENTRY_RE: Final = re.compile(r"^[^/]+/manifest\.json$")

_INCOMPLETE_ARCHIVE_MESSAGE: Final = (
    "这个归档包不完整或已损坏（缺少中央目录结束记录）。"
    "多半是导出或传输途中被截断了。"
    "请重新导出项目，再试一次。"
)

# 换文案的判据是 `/end of central directory/i`；CPython 的对应文案是
# `File is not a zip file`——两条都收，其余 `BadZipFile` 原样透出。
_EOCD_MISSING_RE: Final = re.compile(
    r"not a zip file|end of central directory", re.IGNORECASE
)


def _is_manifest_entry_name(name: str) -> bool:
    return name == MANIFEST_NAME or _MANIFEST_ENTRY_RE.match(name) is not None


def _scan_archive_entries(zip_path: str) -> tuple[int, int, bytes | None]:
    """扫一遍 zip：返回 (条目数, 声明解压总量, 第一条 manifest 原字节)。"""
    with zipfile.ZipFile(zip_path) as archive:
        infos = archive.infolist()
        total_uncompressed_bytes = 0
        manifest_raw: bytes | None = None
        for info in infos:
            total_uncompressed_bytes += info.file_size
            if manifest_raw is not None or not _is_manifest_entry_name(info.filename):
                continue
            if info.file_size > MAX_MANIFEST_BYTES:
                raise InvalidProjectArchiveError("清单文件过大，已拒绝解析")
            manifest_raw = archive.read(info)
    return len(infos), total_uncompressed_bytes, manifest_raw


def _raise_preflight_zip_error(error: zipfile.BadZipFile) -> None:
    """EOCD 缺失族换人话；其余 BadZipFile 原样透出。"""
    if _EOCD_MISSING_RE.search(str(error)):
        raise InvalidProjectArchiveError(_INCOMPLETE_ARCHIVE_MESSAGE) from error
    raise InvalidProjectArchiveError(str(error)) from error


def preflight_scan_archive(zip_path: str) -> dict[str, Any]:
    """预检归档：统计条目数与声明解压总量，定位并解析第一条 manifest。

    manifest 可是根部的 `manifest.json` 或单层包裹的 `<dir>/manifest.json`；没有条目数
    上限。EOCD 缺失给“归档不完整”的人话，其余 BadZipFile 原样透出。
    """
    try:
        entry_count, total_uncompressed_bytes, manifest_raw = _scan_archive_entries(
            zip_path
        )
    except zipfile.BadZipFile as error:
        _raise_preflight_zip_error(error)

    if manifest_raw is None:
        raise InvalidProjectArchiveError(
            "不是本产品的项目归档：缺少 manifest.json"
        )
    return {
        "manifest": parse_manifest_raw(manifest_raw.decode("utf-8")),
        "totalUncompressedBytes": total_uncompressed_bytes,
        "entryCount": entry_count,
    }


# ── 磁盘闸与暂存清扫──────────────────────────────────────────


def _free_bytes_for_path(target_dir: str) -> int:
    """`getDiskSpaceForPath` 的取数格。

    Why `shutil.disk_usage` 而不是 `os.statvfs`：前者跨平台（Windows 也有），后者在
    本机不存在。这里不做 Windows PowerShell 回退，探盘失败按调用方策略降级跳过。
    口径差异记录：Node 用 `bavail`（当前用户真能分配的块），`shutil.disk_usage().free`
    在 POSIX 上取的是同一族量；这一格**不追逐位相等**。
    """
    return shutil.disk_usage(_nearest_existing_ancestor(target_dir)).free


def _nearest_existing_ancestor(target_dir: str) -> str:
    """`nearestExistingAncestor`（`X:...`）：逐段向上找第一个存在的祖先。"""
    current = os.path.abspath(target_dir)
    while not os.path.exists(current):
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return current


def assert_disk_space(target_dir: str, required_bytes: int, log: logging.Logger) -> None:
    """`assertDiskSpace`：`free < 需要 + 64MB` ⇒ 抛。

    ★ **探盘失败要降级跳过**：闸是"尽力而为"的一道，探不到盘不能
    把导入卡死——这是有意的降级，不是漏了异常处理。
    """
    try:
        free_bytes = _free_bytes_for_path(target_dir)
    except (OSError, ValueError) as error:
        log.warning(
            f"disk-space probe failed for {target_dir}: {error}; skipping disk-space check"
        )
        return
    needed = required_bytes + DISK_SPACE_MARGIN_BYTES
    if free_bytes < needed:
        def _gib(value: float) -> str:
            return f"{value / 1024**3:.2f} GiB"

        raise ArchiveDiskSpaceError(
            f"磁盘空间不足，无法导入：归档包解压后大约要占 "
            f"{_gib(required_bytes)}，而可用空间只有 {_gib(free_bytes)}（位置：{target_dir}）。"
            f"请先腾出空间再试。"
        )


def sweep_stale_staging(
    staging_parent: str, log: logging.Logger, *, now_ms: float | None = None
) -> int:
    """`sweepStaleStaging`：扫 `.staging` 的**每个子项**（不挑前缀），
    `mtime` 超过 24h 就 `rm -r -f`。

    清扫在 `mkdtemp` **之前**跑，所以不会扫掉自己这一次的（ 的调用序）。
    """
    try:
        names = os.listdir(staging_parent)
    except OSError:
        return 0  # `readdir` 失败即 return
    now = time.time() * 1000 if now_ms is None else now_ms
    swept = 0
    for name in names:
        absolute = os.path.join(staging_parent, name)
        try:
            mtime_ms = os.stat(absolute).st_mtime * 1000
            if now - mtime_ms > STAGING_STALE_MS:
                shutil.rmtree(absolute, ignore_errors=True)
                log.info(f"Swept stale import staging dir: {absolute}")
                swept += 1
        except OSError as error:
            log.warning(f"Staging sweep failed for {absolute}: {error}")
    return swept


def prune_excluded_paths(root_dir: str, log: logging.Logger) -> int:
    """`pruneExcludedPaths`：递归删件，判据是 **`is_archive_junk`**。

    ★ 判据分家是承重的：这里**不含** `EXPORT_LIVE_ONLY`，所以包里那份
    `.stardust/index.sqlite` 快照**不会被删掉**。
    """
    pruned = 0

    def _walk(rel_dir: str) -> None:
        nonlocal pruned
        absolute_dir = os.path.join(root_dir, rel_dir) if rel_dir else root_dir
        try:
            entries = list(os.scandir(absolute_dir))
        except OSError:
            return  # 读目录失败即静默 return
        for entry in entries:
            rel_posix = f"{rel_dir}/{entry.name}" if rel_dir else entry.name
            if is_archive_junk(rel_posix):
                try:
                    if entry.is_dir(follow_symlinks=False):
                        shutil.rmtree(entry.path, ignore_errors=False)
                    else:
                        os.remove(entry.path)
                    pruned += 1
                except OSError as error:
                    log.warning(f"prune failed for {rel_posix}: {error}")
                continue
            if entry.is_dir(follow_symlinks=False):
                _walk(rel_posix)

    _walk("")
    return pruned


# ── 消毒改名──────────────────────────────────────────────────


def has_fs_hostile_codepoint(value: str) -> bool:
    """`hasFsHostileCodepoint`：段里有**码点 > 0xFFFF** 的字符（代理对）。

    为什么它是"敌意"：这类字符在 UTF-16 之外的某些文件系统／API 上表达不出来，
    Windows 的窄口径路径 API 会回 `EILSEQ`。
    """
    return any(ord(char) > 0xFFFF for char in value)


def sanitize_rel_posix_for_fs(rel_posix: str) -> str:
    """`sanitizeRelPosixForFs`：**按 `/` 分段**消毒。

    段内 > 0xFFFF 的字符换成 `_`，再在扩展名点前插 `-<sha1(原段) 前 8 hex>`
    （无扩展名则直接后缀）。**哈希吃的是原段的 UTF-8 字节**——两段不同的原名若
    只差敌意字符，仍会被区分开。
    """
    sanitized_segments = []
    for segment in rel_posix.split("/"):
        if not has_fs_hostile_codepoint(segment):
            sanitized_segments.append(segment)
            continue
        cleaned = "".join("_" if ord(char) > 0xFFFF else char for char in segment)
        short = hashlib.sha1(segment.encode("utf-8")).hexdigest()[:8]
        dot = cleaned.rfind(".")
        if dot > 0:
            sanitized_segments.append(f"{cleaned[:dot]}-{short}{cleaned[dot:]}")
        else:
            sanitized_segments.append(f"{cleaned}-{short}")
    return "/".join(sanitized_segments)


def hard_ascii_fallback(rel_posix: str) -> str:
    """`hardAsciiFallback`：**只换最后一段**为 `asset-<sha1(整条) 前 12 hex><原扩展名>`。

    Why 要有这一手：消毒后与原名**完全相同**时，说明 EILSEQ 不是"超 BMP"引起的
    （比如某些非法字节序列）——那时按段消毒等于没改，必须整段换成纯 ASCII。
    """
    segments = rel_posix.split("/")
    base = segments[-1]
    dot = base.rfind(".")
    extension = base[dot:] if dot > 0 else ""
    short = hashlib.sha1(rel_posix.encode("utf-8")).hexdigest()[:12]
    segments[-1] = f"asset-{short}{extension}"
    return "/".join(segments)


def is_eilseq_error(error: BaseException) -> bool:
    """`isEilseqError`：`errno == EILSEQ` **或**文案匹配
    `/illegal byte sequence/i`（两格都收——不同运行时给的信息不一样）。"""
    if getattr(error, "errno", None) == errno.EILSEQ:
        return True
    return re.search(r"illegal byte sequence", str(error), re.IGNORECASE) is not None


def normalize_zip_entry_name(name: str) -> str:
    """`normalizeZipEntryName`：反斜杠转 `/`、**去前导 `/`**。"""
    return re.sub(r"^/+", "", name.replace("\\", "/"))


def safe_join_under(root_resolved: str, rel_posix: str) -> str | None:
    """`safeJoinUnder`：`resolve` 后必须**等于 root 或以其 + 分隔符开头**。

    不通过回 `None`（调用方按 `zip-slip` 跳过）。**绝对路径在这里被吃掉**：
    `os.path.join` 对绝对 `rel` 会丢掉 root，随后前缀判据必然不过。
    """
    absolute = os.path.normpath(os.path.join(root_resolved, rel_posix))
    if absolute != root_resolved and not absolute.startswith(root_resolved + os.sep):
        return None
    return absolute


# ── 安全解压──────────────────────────────────────────────


def _entry_mode(info: zipfile.ZipInfo) -> int:
    """`entryMode`：`externalFileAttributes >>> 16 & 0xFFFF`。"""
    return (info.external_attr >> 16) & 0xFFFF


def _is_directory_entry(info: zipfile.ZipInfo, mode: int) -> bool:
    """`isDirectoryEntry`：三种认法之一。

    ① 权限位的 `S_IFMT` 段是目录；② 条目名以 `/` 结尾；③ **创建主机是 DOS** 且
    DOS 目录属性位（0x10）立着——老式 zip 工具只给这一位。
    """
    if (mode & _S_IFMT) == _S_IFDIR:
        return True
    if info.filename.endswith("/"):
        return True
    return (
        getattr(info, "create_system", None) == _DOS_HOST_SYSTEM
        and (info.external_attr & _DOS_DIRECTORY_ATTRIBUTE) != 0
    )


def _current_umask() -> int:
    """取当前 umask 而不改它（ 的 `~process.umask()`）。"""
    current = os.umask(0)
    os.umask(current)
    return current


def _extracted_mode(mode: int, *, directory: bool) -> int:
    """`extractedMode`：mode 为 0 ⇒ 用默认值，再 `& 0o777 & ~umask`。"""
    fallback = _DEFAULT_DIRECTORY_MODE if directory else _DEFAULT_FILE_MODE
    selected = mode if mode != 0 else fallback
    return selected & _PERMISSION_MASK & ~_current_umask()


def _is_inside_root(root: str, candidate: str) -> bool:
    """`isInside`：`relative` 不是 `..`、不以 `..<sep>` 开头、不是绝对。"""
    try:
        relative = os.path.relpath(candidate, root)
    except ValueError:
        return False  # 跨盘符：Node 回绝对路径 ⇒ 被拒；Python 抛 ⇒ 等价处置是拒。
    if relative == ".." or relative.startswith(f"..{os.sep}"):
        return False
    return not os.path.isabs(relative)


def _prepare_root(target_dir: str) -> dict[str, Any]:
    """`prepareRoot`：目标必须**已存在／建得出、是目录、不是 symlink、且空**。

    Why 要"空 + 调用方独占"：解压是往一个刚刚由自己造出来的目录里灌不可信内容；
    非空目录意味着两件事之一——路径拼错了，或者有别人也在写。两种都不该继续。
    """
    target = os.path.abspath(target_dir)
    os.makedirs(target, mode=_PRIVATE_DIRECTORY_MODE, exist_ok=True)
    target_stat = os.lstat(target)
    if _looks_like_symlink(target_stat) or not stat_module.S_ISDIR(target_stat.st_mode):
        raise ZipExtractionError("ZIP extraction target must be a directory, not a symlink")
    if len(os.listdir(target)) != 0:
        raise ZipExtractionError("ZIP 解压只认调用方独占的空目录")
    return {
        "path": os.path.realpath(target),
        "dev": target_stat.st_dev,
        "ino": target_stat.st_ino,
    }


def _assert_root_unchanged(root: Mapping[str, Any]) -> None:
    """`assertRootUnchanged`：比对 dev/ino/realpath 防根被换。"""
    root_stat = os.lstat(root["path"])
    if (
        _looks_like_symlink(root_stat)
        or not stat_module.S_ISDIR(root_stat.st_mode)
        or root_stat.st_dev != root["dev"]
        or root_stat.st_ino != root["ino"]
        or os.path.realpath(root["path"]) != root["path"]
    ):
        raise ZipExtractionError("解压根目录已被替换")


def _ensure_directory(root: Mapping[str, Any], directory: str) -> None:
    """`ensureDirectory`：**逐段**建目录并验真。

    每一段都要过三关：不许是 symlink、必须是目录、`realpath` 之后仍在 root 内。
    Why 逐段：只验最终路径的话，中间任何一段被换成指向区外的链接都查不出来——
    而那正是解压器最经典的一类逃逸。
    """
    _assert_root_unchanged(root)
    if not _is_inside_root(root["path"], directory):
        raise ZipExtractionError("目标目录跑到了解压根目录之外")
    current = root["path"]
    relative = os.path.relpath(directory, root["path"])
    for segment in [part for part in relative.split(os.sep) if part and part != "."]:
        current = os.path.join(current, segment)
        try:
            os.mkdir(current, _DEFAULT_DIRECTORY_MODE)
        except FileExistsError:
            pass
        current_stat = os.lstat(current)
        if _looks_like_symlink(current_stat) or not stat_module.S_ISDIR(
            current_stat.st_mode
        ):
            raise ZipExtractionError(
                "解压目标里混入了符号链接或非目录成分"
            )
        if not _is_inside_root(root["path"], os.path.realpath(current)):
            raise ZipExtractionError("目录的真实位置落在解压根目录之外")


def _entry_rel_posix(info: zipfile.ZipInfo) -> str:
    """条目名先只换反斜杠；前导 `/` 留给 zip-slip 判据去拒（不在这里“修好”）。"""
    return info.filename.replace("\\", "/")


def _entry_absolute_target(root_path: str, rel_posix: str) -> str:
    return os.path.normpath(os.path.join(root_path, rel_posix))


def _is_zip_slip(root_path: str, rel_posix: str, absolute: str) -> bool:
    return os.path.isabs(rel_posix) or not _is_inside_root(root_path, absolute)


def _write_file_entry(
    archive: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    absolute: str,
    mode: int,
) -> None:
    """以 O_EXCL 新建并流式复制一个文件条目。"""
    descriptor = os.open(
        absolute,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        _extracted_mode(mode, directory=False),
    )
    try:
        with archive.open(info) as reader:
            with os.fdopen(descriptor, "wb") as writer:
                descriptor = -1
                shutil.copyfileobj(reader, writer, IO_CHUNK_BYTES)
    finally:
        if descriptor != -1:
            os.close(descriptor)


def _apply_directory_modes(
    root: Mapping[str, Any],
    directory_modes: Sequence[tuple[str, int]],
    log: logging.Logger,
) -> None:
    """最后统一补目录权限：由深到浅，先确认路径仍在 root 内。"""
    for directory, mode in sorted(directory_modes, key=lambda item: -len(item[0])):
        _ensure_directory(root, directory)
        try:
            os.chmod(directory, mode)
        except OSError as error:
            log.warning(f"chmod failed for {directory}: {error}")


def extract_zip_safe(
    zip_path: str,
    target_dir: str,
    log: logging.Logger,
    *,
    on_skipped: Callable[[str, str], None] | None = None,
    on_entry: Callable[[zipfile.ZipInfo, int], None] | None = None,
) -> None:
    """安全解压：跳过 `__MACOSX`、拒绝 zip-slip/symlink、独占新建文件。

    目录逐段建并验真；文件用 `O_EXCL`；目录权限在所有写入完成后由深到浅补。
    `on_entry` 只为被接受的条目触发，第二个参数是整包条目数。
    """
    root = _prepare_root(target_dir)
    directory_modes: list[tuple[str, int]] = []

    with zipfile.ZipFile(zip_path) as archive:
        infos = archive.infolist()
        entries_total = len(infos)
        for info in infos:
            if info.filename.startswith("__MACOSX/"):
                continue
            rel_posix = _entry_rel_posix(info)
            absolute = _entry_absolute_target(root["path"], rel_posix)
            if _is_zip_slip(root["path"], rel_posix, absolute):
                _notify_skipped(on_skipped, "zip-slip", info.filename, log)
                continue
            mode = _entry_mode(info)
            if (mode & _S_IFMT) == _S_IFLNK:
                _notify_skipped(on_skipped, "symlink", info.filename, log)
                continue
            if _is_directory_entry(info, mode):
                _ensure_directory(root, absolute)
                if absolute != root["path"]:
                    directory_modes.append(
                        (absolute, _extracted_mode(mode, directory=True))
                    )
                _notify_entry(on_entry, info, entries_total)
                continue
            _ensure_directory(root, os.path.dirname(absolute))
            _write_file_entry(archive, info, absolute, mode)
            _notify_entry(on_entry, info, entries_total)

    _apply_directory_modes(root, directory_modes, log)


def _notify_skipped(
    on_skipped: Callable[[str, str], None] | None,
    reason: str,
    entry_name: str,
    log: logging.Logger,
) -> None:
    log.warning(f"import archive entry rejected ({reason}): {entry_name}")
    if on_skipped is not None:
        on_skipped(reason, entry_name)


def _notify_entry(
    on_entry: Callable[[zipfile.ZipInfo, int], None] | None,
    info: zipfile.ZipInfo,
    entries_total: int,
) -> None:
    if on_entry is not None:
        on_entry(info, entries_total)


# ── 两趟解包──────────────────────────────────────────────────


def extract_archive(
    zip_path: str,
    staging_dir: str,
    log: logging.Logger,
    on_progress: Callable[[dict[str, int]], None] | None = None,
    *,
    open_write_target: Callable[[str], Any] | None = None,
) -> list[dict[str, str]]:
    """`extractArchive`：先走安全底；撞 EILSEQ 就**清空重来**再逐段消毒。

    Why 是两趟而不是一开始就消毒：消毒会**改名**（`alias.bin` → `asset-<hash>.bin`），
    改名要连带改 `.stardust/*.json` 里所有引用与暂存库里的 `path`。那是有代价的——
    只在第一趟真撞上 EILSEQ 时才付（ 的那句 warn 就是这个意思）。
    """
    entries_processed = 0

    def _progress(_info: zipfile.ZipInfo, entries_total: int) -> None:
        """：`entriesProcessed` 是本趟**已接受**的条目数，`entriesTotal` 是
        整包条目数（`zipfile.entryCount` 的对应物）——两个数**都**要报，别把分母写死 0。"""
        nonlocal entries_processed
        entries_processed += 1
        if on_progress is not None:
            on_progress(
                {"entriesProcessed": entries_processed, "entriesTotal": entries_total}
            )

    try:
        extract_zip_safe(zip_path, staging_dir, log, on_entry=_progress)
        return []
    except Exception as error:  # noqa: BLE001 — 只有 EILSEQ 才降级，其余原样抛
        if not is_eilseq_error(error):
            raise
        log.warning(
            "Import extraction hit EILSEQ (target filesystem rejects some filenames); "
            "retrying with per-file filename sanitization"
        )
        shutil.rmtree(staging_dir, ignore_errors=True)
        os.makedirs(staging_dir, exist_ok=True)
        return extract_archive_sanitizing(
            zip_path, staging_dir, log, on_progress, open_write_target=open_write_target
        )


def _default_open_write_target(abs_target: str) -> Any:
    """`createWriteStream` 的默认实现。"""
    os.makedirs(os.path.dirname(abs_target) or ".", exist_ok=True)
    return open(abs_target, "wb")


def extract_archive_sanitizing(
    zip_path: str,
    staging_dir: str,
    log: logging.Logger,
    on_progress: Callable[[dict[str, int]], None] | None = None,
    *,
    open_write_target: Callable[[str], Any] | None = None,
) -> list[dict[str, str]]:
    """`extractArchiveSanitizing`：第二趟，逐文件消毒。

    与第一趟的三处差别（都是承重的）：

    1. 条目名过 `normalize_zip_entry_name`（**去前导 `/`**）；目录项的判据
       仍看**原条目名**是否以 `/` 结尾。
    2. 打开写流报 EILSEQ ⇒ 消毒改名并记 `rewrites`；**消毒只对文件做**
       ——目录项遇到 EILSEQ 只吞掉、不改名。
    3. 目录项用 `mkdir -p`（不做 `ensure_directory` 的逐段验真）——第一趟已经建过一次，
       这一步只补漏。
    """
    rewrites: list[dict[str, str]] = []
    root_resolved = os.path.realpath(os.path.abspath(staging_dir))
    opener = open_write_target or _default_open_write_target
    entries_processed = 0

    with zipfile.ZipFile(zip_path) as archive:
        infos = archive.infolist()
        entries_total = len(infos)  # 分母只算一次（`zipfile.entryCount` 在 open 时就定死）
        for info in infos:
            rel_posix = normalize_zip_entry_name(info.filename)
            entries_processed += 1
            if on_progress is not None:
                on_progress(
                    {
                        "entriesProcessed": entries_processed,
                        "entriesTotal": entries_total,
                    }
                )

            if info.filename.endswith("/"):
                absolute_dir = safe_join_under(root_resolved, rel_posix)
                if absolute_dir:
                    try:
                        os.makedirs(absolute_dir, exist_ok=True)
                    except OSError as error:
                        if not is_eilseq_error(error):
                            raise
                continue

            absolute = safe_join_under(root_resolved, rel_posix)
            if absolute is None:
                log.warning(f"skip entry outside staging dir (zip-slip): {info.filename}")
                continue

            try:
                writer = opener(absolute)
            except OSError as open_error:
                if not is_eilseq_error(open_error):
                    raise
                sanitized_rel = sanitize_rel_posix_for_fs(rel_posix)
                if sanitized_rel == rel_posix:
                    # 消毒没改动 ⇒ 不是"超 BMP"引起的 ⇒ 整段换纯 ASCII。
                    sanitized_rel = hard_ascii_fallback(rel_posix)
                sanitized_abs = safe_join_under(root_resolved, sanitized_rel)
                if sanitized_abs is None:
                    raise
                writer = opener(sanitized_abs)
                rewrites.append({"from": rel_posix, "to": sanitized_rel})
                log.info(
                    f'sanitized incompatible filename: "{rel_posix}" -> "{sanitized_rel}"'
                )

            try:
                with archive.open(info) as reader:
                    shutil.copyfileobj(reader, writer, IO_CHUNK_BYTES)
            finally:
                writer.close()

    return rewrites


# ── rebase 与引用改写─────────────────────────────────────────


def rebase_rewrites(
    rewrites: Sequence[Mapping[str, str]], staging_dir: str, source_dir: str
) -> list[dict[str, str]]:
    """`rebaseRewrites`：把 `from`/`to` 剥掉"内容根相对暂存根的前缀"。

    只保留**两边都带该前缀**的条目——单边命中的那种是"消毒把一个
    内容根外的名字改进了根内"之类的不一致态，留着会在下一环制造假命中。
    """
    staging_resolved = os.path.abspath(staging_dir)
    source_resolved = os.path.abspath(source_dir)
    if not rewrites or staging_resolved == source_resolved:
        return [{"from": item["from"], "to": item["to"]} for item in rewrites]
    prefix = (
        "/".join(
            source_resolved[len(staging_resolved) + 1 :].split(os.sep)
        )
        + "/"
    )
    out: list[dict[str, str]] = []
    for item in rewrites:
        if item["from"].startswith(prefix) and item["to"].startswith(prefix):
            out.append(
                {"from": item["from"][len(prefix) :], "to": item["to"][len(prefix) :]}
            )
    return out


def rewrite_json_tree(value: Any, full_map: Mapping[str, str]) -> int:
    """`rewriteJsonTree`：树改写，**只换字符串值全等**的格。

    两条实现细节：

    - **数组元素不做键名判断**（数组没有键）；
    - 对象里**键名是 `name` 的字符串值跳过**——那是"文件名/标题"字段，
      不是路径引用；改了会把显示名也一起改掉。
    """
    if isinstance(value, list):
        changed = 0
        for index, item in enumerate(value):
            if isinstance(item, str):
                replacement = full_map.get(item)
                if replacement is not None:
                    value[index] = replacement
                    changed += 1
            elif isinstance(item, (dict, list)):
                changed += rewrite_json_tree(item, full_map)
        return changed
    if isinstance(value, dict):
        changed = 0
        for key in list(value.keys()):
            item = value[key]
            if isinstance(item, str):
                if key == "name":
                    continue
                replacement = full_map.get(item)
                if replacement is not None:
                    value[key] = replacement
                    changed += 1
            elif isinstance(item, (dict, list)):
                changed += rewrite_json_tree(item, full_map)
        return changed
    return 0


def rewrite_references(
    source_dir: str, rewrites: Sequence[Mapping[str, str]], log: logging.Logger
) -> int:
    """`rewriteReferences`：扫 `<sourceDir>/.stardust/`**一层**的 `.json`。

    一处刻意保留的粗放处：命中就用紧凑 JSON 覆写 ⇒ **文件格式会被压平**——这是
    既定行为，不是 bug，别"顺手修好"。

    **跳过与读失败可观测**：非 `.json`/非普通文件记 debug；打开或解析失败记
    warning 并在收尾记一条计数——坏文件**不**让整包失败，但必须留下痕迹；
    目录读不到也记 debug。返回值仍是"改写过的引用条数"。
    """
    if not rewrites:
        return 0
    full_map = {item["from"]: item["to"] for item in rewrites}
    read_dir_name = internal_storage.internal_dir_name_for_read(source_dir)
    read_internal_dir = os.path.join(source_dir, read_dir_name)
    try:
        entries = list(os.scandir(read_internal_dir))
    except OSError as error:
        log.debug(f"rewriteReferences: cannot scan {read_internal_dir}: {error}")
        return 0
    total = 0
    skipped = 0
    unreadable = 0
    for entry in entries:
        if not entry.is_file() or not entry.name.endswith(".json"):
            skipped += 1
            log.debug(f"rewriteReferences: skip non-json entry: {entry.name}")
            continue
        try:
            with open(entry.path, "r", encoding="utf-8") as handle:
                parsed = json.load(handle)
        except (OSError, ValueError) as error:
            unreadable += 1
            log.warning(
                f"rewriteReferences: unreadable json left untouched: "
                f"{entry.name}: {error}"
            )
            continue
        changed = rewrite_json_tree(parsed, full_map)
        if changed > 0:
            with open(entry.path, "w", encoding="utf-8") as handle:
                handle.write(_compact_json(parsed))
            total += changed
            log.info(
                f"rewrote {changed} reference(s) in "
                f"{os.path.basename(read_internal_dir)}/{entry.name}"
            )
    if skipped or unreadable:
        log.debug(
            f"rewriteReferences: scanned {len(entries)} entries; skipped {skipped} "
            f"non-json, {unreadable} unreadable"
        )
    return total


def post_vault_path_rewrite(
    source_dir: str, rewrites: Sequence[Mapping[str, str]], log: logging.Logger
) -> int:
    """`postVaultPathRewrite`——**best-effort，绝不抛**。

    ★ 直调 `vault_archive.rewrite_vault_paths`：同进程内直接调用，省掉一次自 HTTP
    往返。**文案/计数口径不变**（`rewritten` 只累计 `path` 的命中数，`candidate_path`
    同步跑不计数）。
    """
    if not rewrites:
        return 0
    vault_db_path = str(
        internal_storage.internal_subpath(source_dir, "index.sqlite", for_write=True)
    )
    if not os.path.exists(vault_db_path):
        return 0  # `existsSync` 那一道
    try:
        result = vault_archive.rewrite_vault_paths(
            vault_db_path, list(rewrites), log
        )
        return int(result.get("rewritten", 0))
    except Exception as error:  # noqa: BLE001 — 全程 best-effort
        log.warning(f"vault path rewrite failed: {error}")
        return 0


# ── 内容根与三件读法───────────────────────────────────────


def detect_content_root(staging_dir: str) -> str:
    """`detectContentRoot`：**恰好一个目录项、且是目录、且内含 manifest**
    才下钻一层；否则原样返回。

    ⚠️ 这与 `canvas/asset_center/zip_helpers.py` 的 `find_manifest_entry`（"根优先，
    否则字典序最小子目录"）**不是同一条判据**，别互换。

    ★ **fail-closed**：`readdir` 抛就让它抛（无 try）——"探不出内容根"与
    "读不了这个目录"是两件事，后者必须响亮，不许悄悄按"没有包裹层"处理。
    **只有 `manifest` 那一句 stat 带 catch**：它问的是
    "包裹层里有没有 manifest"，答案"没有"与"读不了"在这一格语义相同（都是不下钻）。
    """
    with os.scandir(staging_dir) as scan:
        entries = list(scan)
    if len(entries) != 1 or not entries[0].is_dir(follow_symlinks=False):
        return staging_dir
    candidate = entries[0].path
    try:
        wrapped_stat = os.stat(os.path.join(candidate, MANIFEST_NAME))
    except OSError:
        return staging_dir  # `fsp.stat(...).catch(() => null)`
    return candidate if stat_module.S_ISREG(wrapped_stat.st_mode) else staging_dir


def read_manifest(source_dir: str) -> dict[str, Any]:
    """`readManifest`：三格错误文案。"""
    manifest_path = os.path.join(source_dir, MANIFEST_NAME)
    try:
        manifest_stat = os.stat(manifest_path)
    except FileNotFoundError as error:
        raise InvalidProjectArchiveError(
            "不是本产品的项目归档：缺少 manifest.json"
        ) from error
    if not stat_module.S_ISREG(manifest_stat.st_mode):
        raise InvalidProjectArchiveError("manifest.json is not a regular file")
    if manifest_stat.st_size > MAX_MANIFEST_BYTES:
        raise InvalidProjectArchiveError("清单文件过大，已拒绝解析")
    with open(manifest_path, "r", encoding="utf-8") as handle:
        return parse_manifest_raw(handle.read())


def parse_manifest_raw(raw: str) -> dict[str, Any]:
    """`parseManifestRaw`：JSON 闸 → schema 闸 → magic 闸 → 版本闸。"""
    try:
        parsed = json.loads(raw)
    except ValueError as error:
        raise InvalidProjectArchiveError("Manifest is not valid JSON") from error
    if not is_manifest(parsed):
        raise InvalidProjectArchiveError(
            "清单结构不匹配，不是本产品的项目归档"
        )
    if parsed["magic"] != ARCHIVE_MAGIC:
        raise InvalidProjectArchiveError(
            "归档标识不匹配，不是本产品的项目归档"
        )
    if parsed["manifestVersion"] > MANIFEST_VERSION:
        raise InvalidProjectArchiveError(
            f"这个归档包由更新版本的应用生成"
            f"（清单版本 v{parsed['manifestVersion']}），请先升级"
        )
    return parsed


def is_manifest(value: Any) -> bool:
    """`isManifest`：非 null 对象 ＋ 五键型别（`manifestVersion` 是数）。"""
    if not isinstance(value, Mapping):
        return False
    return (
        isinstance(value.get("magic"), str)
        and isinstance(value.get("manifestVersion"), (int, float))
        and not isinstance(value.get("manifestVersion"), bool)
        and isinstance(value.get("name"), str)
        and isinstance(value.get("appVersion"), str)
        and isinstance(value.get("exportedAt"), str)
    )


def read_opencode_payload(source_dir: str) -> dict[str, Any] | None:
    """`readOpenCodePayload`：`ENOENT`／非普通文件 ⇒ `None`。

    ★ 本应用导出的 zip **恒无此件**（导出侧恒走空支），但**读侧保留**——它决定
    "能不能读旧格式导出的包"。
    """
    payload_path = os.path.join(source_dir, OPENCODE_PAYLOAD_NAME)
    try:
        payload_stat = os.stat(payload_path)
    except FileNotFoundError:
        return None
    if not stat_module.S_ISREG(payload_stat.st_mode):
        return None
    if payload_stat.st_size > MAX_OPENCODE_PAYLOAD_BYTES:
        raise InvalidProjectArchiveError(
            f"会话数据过大（{payload_stat.st_size}B，上限 "
            f"{MAX_OPENCODE_PAYLOAD_BYTES}B），已拒绝解析"
        )
    with open(payload_path, "r", encoding="utf-8") as handle:
        raw = handle.read()
    try:
        parsed = json.loads(raw)
    except ValueError as error:
        raise InvalidProjectArchiveError("Session payload is not valid JSON") from error
    if not is_opencode_payload(parsed):
        raise InvalidProjectArchiveError("会话数据结构不匹配")
    return parsed


def is_opencode_payload(value: Any) -> bool:
    """`isOpenCodePayload`：七键型别 ＋ **每族只看首行**。"""
    if not isinstance(value, Mapping):
        return False
    if (
        not isinstance(value.get("format"), str)
        or not isinstance(value.get("sourceDirectory"), str)
        or not isinstance(value.get("sessionCount"), (int, float))
        or isinstance(value.get("sessionCount"), bool)
        or not isinstance(value.get("sessions"), list)
        or not isinstance(value.get("messages"), list)
        or not isinstance(value.get("parts"), list)
        or not isinstance(value.get("todos"), list)
    ):
        return False
    if value["sessions"] and not _is_session_row(value["sessions"][0]):
        return False
    if value["messages"] and not _is_message_row(value["messages"][0]):
        return False
    if value["parts"] and not _is_part_row(value["parts"][0]):
        return False
    if value["todos"] and not _is_todo_row(value["todos"][0]):
        return False
    return True


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_session_row(value: Any) -> bool:
    """`isSessionRow`。"""
    return (
        isinstance(value, Mapping)
        and isinstance(value.get("id"), str)
        and isinstance(value.get("directory"), str)
        and isinstance(value.get("title"), str)
        and _is_number(value.get("time_created"))
    )


def _is_message_row(value: Any) -> bool:
    """`isMessageRow`。"""
    return (
        isinstance(value, Mapping)
        and isinstance(value.get("id"), str)
        and isinstance(value.get("session_id"), str)
        and isinstance(value.get("data"), str)
        and _is_number(value.get("time_created"))
    )


def _is_part_row(value: Any) -> bool:
    """`isPartRow`。"""
    return (
        isinstance(value, Mapping)
        and isinstance(value.get("id"), str)
        and isinstance(value.get("message_id"), str)
        and isinstance(value.get("session_id"), str)
        and isinstance(value.get("data"), str)
    )


def _is_todo_row(value: Any) -> bool:
    """`isTodoRow`。"""
    return (
        isinstance(value, Mapping)
        and isinstance(value.get("session_id"), str)
        and isinstance(value.get("content"), str)
        and _is_number(value.get("position"))
    )


def read_alias_manifest(source_dir: str) -> dict[str, Any] | None:
    """`readAliasManifest`：`ENOENT`／非普通文件 ⇒ `None`。"""
    aliases_path = os.path.join(source_dir, ALIASES_NAME)
    try:
        aliases_stat = os.stat(aliases_path)
    except FileNotFoundError:
        return None
    if not stat_module.S_ISREG(aliases_stat.st_mode):
        return None
    if aliases_stat.st_size > MAX_ALIASES_BYTES:
        raise InvalidProjectArchiveError(
            f"别名清单过大（{aliases_stat.st_size}B，上限 "
            f"{MAX_ALIASES_BYTES}B），已拒绝解析"
        )
    with open(aliases_path, "r", encoding="utf-8") as handle:
        raw = handle.read()
    try:
        parsed = json.loads(raw)
    except ValueError as error:
        raise InvalidProjectArchiveError("Aliases manifest is not valid JSON") from error
    if not is_alias_manifest(parsed):
        raise InvalidProjectArchiveError("别名清单结构不匹配")
    return parsed


def is_alias_manifest(value: Any) -> bool:
    """`isAliasManifest`：`version === 1`、`entries` 是数组、
    每项 `from`/`to` 都是**非空字符串**。"""
    if not isinstance(value, Mapping):
        return False
    if value.get("version") != 1:
        return False
    entries = value.get("entries")
    if not isinstance(entries, list):
        return False
    for entry in entries:
        if not isinstance(entry, Mapping):
            return False
        if not isinstance(entry.get("from"), str) or not isinstance(entry.get("to"), str):
            return False
        if not entry["from"] or not entry["to"]:
            return False
    return True


# ── 别名重化────────────────────────────────────────────────


def rematerialize_aliases(
    source_dir: str,
    manifest: Mapping[str, Any],
    log: logging.Logger,
    rename_map: Mapping[str, str] | None = None,
    record_rewrite: Callable[[str, str], None] | None = None,
) -> int:
    """`rematerializeAliases`：把去重省掉的那份**重新变出来**。

    六步：① 过改名映射（`from` 若仍含敌意码点，就地消毒并**补记
    rewrite**——`to` 只消毒不记）；② 路径必须都在 `sourceRoot + sep` 之下（逃逸则
    warn 跳过）；③ 目标缺失跳过；④ 源已存在跳过；⑤ `mkdir -p` 父目录 →
    **`os.link` 硬链接优先**；⑥ 链接失败**统一回退 copy**（非 `EXDEV/EPERM` 的码
    先 warn 一句），copy 也失败只 warn。

    Why 硬链接优先：去重省下的就是磁盘字节，copy 会把省下的空间又还回去。
    """
    source_root = os.path.abspath(source_dir)
    expected_prefix = source_root + os.sep
    materialized = 0

    for entry in manifest["entries"]:
        from_rel = entry["from"]
        to_rel = entry["to"]
        if rename_map is not None:
            from_rel = rename_map.get(from_rel, from_rel)
            to_rel = rename_map.get(to_rel, to_rel)
            if has_fs_hostile_codepoint(from_rel):
                sanitized = sanitize_rel_posix_for_fs(from_rel)
                if sanitized != from_rel:
                    if record_rewrite is not None:
                        record_rewrite(entry["from"], sanitized)
                    from_rel = sanitized
            if has_fs_hostile_codepoint(to_rel):
                to_rel = sanitize_rel_posix_for_fs(to_rel)

        from_abs = os.path.normpath(os.path.join(source_dir, from_rel))
        to_abs = os.path.normpath(os.path.join(source_dir, to_rel))
        if not from_abs.startswith(expected_prefix) or not to_abs.startswith(
            expected_prefix
        ):
            log.warning(f"alias skipped (path escape): from={from_rel} to={to_rel}")
            continue
        if not os.path.isfile(to_abs):
            log.warning(f"alias skipped (target missing): from={from_rel} to={to_rel}")
            continue
        if os.path.exists(from_abs):
            log.warning(f"alias skipped (already present): from={from_rel}")
            continue

        os.makedirs(os.path.dirname(from_abs) or ".", exist_ok=True)
        try:
            os.link(to_abs, from_abs)
            materialized += 1
        except OSError as link_error:
            code = _os_error_code(link_error)
            if code not in ("EXDEV", "EPERM"):
                log.warning(
                    f"alias hardlink failed ({code or 'unknown'}): "
                    f"from={from_rel} to={to_rel}; falling back to copy"
                )
            try:
                shutil.copyfile(to_abs, from_abs)
                materialized += 1
            except OSError as copy_error:
                log.warning(
                    f"alias copy failed: from={from_rel} to={to_rel}: {copy_error}"
                )
    return materialized


# ── 落位命名─────────────────────────────────────


_WINDOWS_RESERVED_BASENAME = re.compile(
    r"^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?$", re.IGNORECASE
)
_FORBIDDEN_NAME_CHARS = re.compile(r'[\\/:*?"<>|\u0000-\u001f\u007f]')
_WHITESPACE_RUN = re.compile(r"\s+")
_LEADING_DOTS = re.compile(r"^\.+")
_TRAILING_DOTS_OR_SPACES = re.compile(r"[. ]+$")


def normalize_portable_basename(name: str) -> str:
    """`normalizePortableBasename`：trim → 去前导 `.` → trim → 去尾部
    `.` 与空格 → trim；空或**命中 Windows 保留名** ⇒ 回空串。

    Why 保留名要挡：`CON`/`NUL` 这些在 Windows 上根本建不出文件，留着会在 rename
    落位那一格炸；挡在这里是"早失败、能兜底"（调用方回日期兜底名）。

    ★ **三处 trim 全是 `trim_text`，不是 `.strip()`**：
    本模块的 `trim_text` 去的是**一张固定的空白码位表**，与 Python `str.strip()`
    **双向都不同**——`trim_text` 多去 `U+FEFF`（ZWNBSP／BOM），Python 多去 `U+001C`-`U+001F`
    与 `U+0085`(NEL)。两个方向都**静默**：`"\ufeff"` 会被 `trim_text` 清洗成空 ⇒ 回 `""` 走日期
    兜底名（`Project-<MMDD>`），照 `.strip()` 会产出一个**真的不可见目录名**；
    `"\u0085"` 在 `trim_text` 的判据下是**有内容**的合法名，照 `.strip()` 会被当成空丢掉。
    机械闸 `tests/canvas/test_bare_strip_call_sites.py` 罩着这一族。
    """
    cleaned = trim_text(name)
    cleaned = trim_text(_LEADING_DOTS.sub("", cleaned))
    cleaned = trim_text(_TRAILING_DOTS_OR_SPACES.sub("", cleaned))
    if not cleaned or _WINDOWS_RESERVED_BASENAME.match(cleaned):
        return ""
    return cleaned


def sanitize_prompt_to_name(seed: str) -> str:
    """`sanitizePromptToName`：禁字集换空格 → 折叠空白 → 过
    `normalizePortableBasename` → 超 **20 码点**截断再过一次。

    ⚠️ **不复用** `canvas/asset_center/zip_helpers.py` 的 `sanitize_for_filename`：那套
    禁字集窄、上限 100 **UTF-16 码元**、也没有保留名判据——两条规则不可互换。
    """
    if not seed:
        return ""
    replaced = _FORBIDDEN_NAME_CHARS.sub(" ", seed)
    collapsed = _WHITESPACE_RUN.sub(" ", replaced)
    cleaned = normalize_portable_basename(collapsed)
    if not cleaned:
        return ""
    if len(cleaned) > PROJECT_DIR_NAME_MAX_CHARS:
        cleaned = normalize_portable_basename(cleaned[:PROJECT_DIR_NAME_MAX_CHARS])
    return cleaned


def get_date_based_fallback(*, now: datetime | None = None) -> str:
    """`getDateBasedFallback`：`Project-<MM><DD>`（**本地**月日）。"""
    current = now if now is not None else datetime.now()
    return f"Project-{current.month:02d}{current.day:02d}"


def generate_project_dir_name(seed: str, root: str) -> str:
    """`generateProjectDirName`：sanitize → 日期兜底 → `-N` 撞名。

    撞名比较**小写**且**无上限**——与 `asset_center` 那套（999 封顶）
    不同，别互换。
    """
    base_name = sanitize_prompt_to_name(seed) or get_date_based_fallback()
    os.makedirs(root, exist_ok=True)
    existing: set[str] = set()
    try:
        existing = {name.lower() for name in os.listdir(root)}
    except OSError:
        pass
    if base_name.lower() not in existing:
        return os.path.join(root, base_name)
    suffix = 2
    while f"{base_name}-{suffix}".lower() in existing:
        suffix += 1
    return os.path.join(root, f"{base_name}-{suffix}")


def resolve_destination_root(workspace_dir: str) -> str:
    """导入/导出的**缺省落点根**＝工作区目录的**同级目录**。

    ★ 不碰当前工作区，一律落在它隔壁；调用方也可以显式给落点覆盖此缺省。
    """
    return os.path.dirname(os.path.abspath(workspace_dir))


# ── 解包器──────────────────────────────────────────────────


def import_project_from_zip(
    service: Any,
    zip_path: str,
    log: logging.Logger,
    *,
    dest_dir: str | None = None,
    project_name_override: str | None = None,
    on_progress: Callable[[dict[str, int]], None] | None = None,
) -> dict[str, Any]:
    """`importProjectFromZip`：preflight → 磁盘闸 → 暂存 → 解压 → 三件 → 落位。

    逐步：

    1. preflight（找 manifest／量总量）；2. 定落点根 ＋ `mkdir -p`；3. **磁盘闸**
    （探盘失败降级跳过）；4. 暂存父 `<根>/.staging`；5. **24h 陈旧清扫**；
    6. `mkdtemp(<staging>/import-)` → 其下 `extracted/`；7. 安全解压（两趟）；
    8. 探内容根；9. 读三件；10. rebase；11. 别名重化；12. 有改名才做引用改写
    ＋ 暂存库路径改写；13. 剪枝（**不删快照**）；14. 删三件标记；15. `rename` 落位
    （`EXDEV` 回退 copy＋rm）；16. `import`（本应用空支）；17. 回体。

    ★ 产品约定：**解到一个新目录，之后自己打开**——不合并、不替换当前工作区，
    进程也不去开它。
    """
    resolved_zip_path = os.path.abspath(zip_path)
    preflight = preflight_scan_archive(resolved_zip_path)

    workspace_dir = os.fspath(service.workspace_dir)
    landing_root = dest_dir if dest_dir is not None else resolve_destination_root(workspace_dir)
    # ★ **在任何写入之前**拒绝"落工作区内"——连 `.staging` 都不许建。
    assert_import_destination_outside_workspace(workspace_dir, landing_root)
    os.makedirs(landing_root, exist_ok=True)
    assert_disk_space(landing_root, preflight["totalUncompressedBytes"], log)

    staging_parent = os.path.join(landing_root, PROJECTS_STAGING_DIR_NAME)
    # ★ `.staging` 本身也可能是预置联结——`destDir` 在外、解包暂存却
    # 被重定向进工作区。与落点同一条判据、同一取码；必须在创建/清扫/解包之前。
    assert_import_destination_outside_workspace(workspace_dir, staging_parent)
    os.makedirs(staging_parent, exist_ok=True)
    sweep_stale_staging(staging_parent, log)
    staging_root = _make_temp_staging_dir(staging_parent)
    staging_dir = os.path.join(staging_root, STAGING_EXTRACTED_DIR_NAME)
    os.makedirs(staging_dir, exist_ok=True)

    try:
        raw_renames = extract_archive(
            resolved_zip_path, staging_dir, log, on_progress
        )
        source_dir = detect_content_root(staging_dir)
        manifest = read_manifest(source_dir)
        opencode_payload = read_opencode_payload(source_dir)
        alias_manifest = read_alias_manifest(source_dir)

        renames = rebase_rewrites(raw_renames, staging_dir, source_dir)
        rename_map = {item["from"]: item["to"] for item in renames}

        def _record_rewrite(original: str, sanitized: str) -> None:
            # 别名重化新起的改名也要进同一张表——否则它改出来的
            # 文件名没人知道。
            if original not in rename_map:
                rename_map[original] = sanitized
                renames.append({"from": original, "to": sanitized})

        rematerialized_alias_count = 0
        if alias_manifest is not None:
            rematerialized_alias_count = rematerialize_aliases(
                source_dir,
                alias_manifest,
                log,
                rename_map if rename_map else None,
                _record_rewrite,
            )

        if renames:
            rewritten = rewrite_references(source_dir, renames, log)
            vault_rewritten = post_vault_path_rewrite(source_dir, renames, log)
            log.info(
                f"Sanitized {len(renames)} incompatible filename(s); rewrote "
                f"{rewritten} metadata reference(s) and {vault_rewritten} vault path(s)"
            )

        pruned_count = prune_excluded_paths(source_dir, log)
        if pruned_count > 0:
            log.info(f"Pruned {pruned_count} excluded path(s) from imported archive")

        # ★ 这里同样走 **JS trim**，不是 `.strip()`：一个只含 `U+FEFF` 的覆盖名，
        # trim 后为空 ⇒ 退回 manifest 的名字；照 `.strip()` 会把它当成一个**真名字**，
        # 解出来的目录名就成了一个不可见的 BOM。同族理由见 `normalize_portable_basename`。
        override = trim_text(project_name_override) if project_name_override else ""
        manifest_name = manifest.get("name")
        seed_name = override or (
            manifest_name if isinstance(manifest_name, str) and manifest_name else "imported"
        )
        target_dir = generate_project_dir_name(seed_name, landing_root)

        # 步 14：删三件标记。
        _remove_quietly(os.path.join(source_dir, MANIFEST_NAME), log)
        _remove_quietly(os.path.join(source_dir, OPENCODE_PAYLOAD_NAME), log)
        _remove_quietly(os.path.join(source_dir, ALIASES_NAME), log)
        try:
            os.rmdir(os.path.join(source_dir, ".hub"))
        except OSError:
            pass  # 失败吞

        _move_into_place(source_dir, target_dir)

        (
            opencode_session_count,
            opencode_import_error,
        ) = _run_opencode_import(
            service, manifest, opencode_payload, target_dir, log
        )

        expected_opencode_session_count = manifest.get("opencodeSessionCount")
        if not _is_number(expected_opencode_session_count):
            expected_opencode_session_count = (
                len(opencode_payload["sessions"]) if opencode_payload else 0
            )

        log.info(
            f'Imported project: zip={zip_path} target={target_dir} '
            f"sessions={opencode_session_count}/{expected_opencode_session_count} "
            f'aliases={rematerialized_alias_count} (manifest name="{manifest_name}")'
        )
        return {
            "targetDir": target_dir,
            "name": _js_basename(target_dir),
            "originalName": manifest_name,
            "opencodeSessionCount": opencode_session_count,
            "expectedOpencodeSessionCount": expected_opencode_session_count,
            "opencodeImportError": opencode_import_error,
            "rematerializedAliasCount": rematerialized_alias_count,
        }
    finally:
        # 步 —：finally 删暂存壳——与第 15 步的落位是**两处**：
        # rename 只搬 `extracted/`，mkdtemp 那层壳最后删。
        shutil.rmtree(staging_root, ignore_errors=True)


def _make_temp_staging_dir(staging_parent: str) -> str:
    """`mkdtemp(path.join(stagingParent, "import-"))`。

    Python 的 `tempfile.mkdtemp` 给一段随机后缀——与 Node 的 `XXXXXX` 同形，
    目的也一样（同秒内的并发导入不互相踩）。
    """
    return tempfile.mkdtemp(prefix=STAGING_DIR_PREFIX, dir=staging_parent)


def _move_into_place(source_dir: str, target_dir: str) -> None:
    """`rename(sourceDir, targetDir)` ＋ `EXDEV` 回退。

    Why 要回退：源是暂存区、目标是落位区，两者**可能跨盘**（用户把 `.staging`
    放在另一个卷上时）；`os.rename` 跨盘会 `EXDEV`，那时只能复制＋删源。
    """
    try:
        os.rename(source_dir, target_dir)
    except OSError as error:
        if _os_error_code(error) != "EXDEV":
            raise
        shutil.copytree(source_dir, target_dir, dirs_exist_ok=False)
        shutil.rmtree(source_dir, ignore_errors=True)


def _run_opencode_import(
    service: Any,
    manifest: Mapping[str, Any],
    opencode_payload: Mapping[str, Any] | None,
    target_dir: str,
    log: logging.Logger,
) -> tuple[int, str | None]:
    """步 16：会话回填——**失败仅 warn，不回滚已落盘文件**。

    只走 `import_opencode_data` 的**空支**：本应用暂不保存会话；
    `opencodePayload` 非空时那一支会抛 503 语义的错，这里收进 `opencodeImportError`。

    ⚠️ `oldDir` 用的是 `payload.sourceDirectory || manifest.sourceDirectory`——不是
    在回填时报错就跳过，而是先判"原工作区路径未知"。
    """
    if not opencode_payload or not opencode_payload.get("sessions"):
        return 0, None
    old_dir = opencode_payload.get("sourceDirectory") or manifest.get("sourceDirectory")
    if not old_dir:
        message = (
            "Original workspace path unknown; skipped session import to avoid "
            "path-rewrite breakage"
        )
        log.warning(f"OpenCode session import skipped: {message}")
        return 0, message
    try:
        result = vault_archive.import_opencode_data(
            opencode_payload,
            new_workspace_dir=target_dir,
            old_workspace_dir=old_dir,
            db_path=None,
            log=log,
        )
        return int(result.get("insertedSessions", 0)), None
    except Exception as error:  # noqa: BLE001 — 仅 warn
        message = str(error)
        log.warning(f"OpenCode session import failed: {message}")
        return 0, message


__all__ = [
    "ALIASES_NAME",
    "ARCHIVE_FORMAT_DEDUP",
    "ARCHIVE_MAGIC",
    "ArchiveBundlerError",
    "ArchiveDiskSpaceError",
    "DESTINATION_EXISTS_REASON",
    "DEDUP_MIN_BYTES",
    "DISK_SPACE_MARGIN_BYTES",
    "EOCD_SCAN_BYTES",
    "EOCD_SIGNATURE",
    "EXCLUDED_NAMES",
    "EXCLUDED_SUBPATHS",
    "EXPORT_LIVE_ONLY_SUBPATHS",
    "EXPORT_RUNTIME_ONLY_SUBPATHS",
    "EXPORT_TEMP_PREFIX",
    "EXPORT_TEMP_PREFIXES",
    "FilePublishError",
    "InvalidProjectArchiveError",
    "MANIFEST_NAME",
    "MANIFEST_VERSION",
    "MAX_ALIASES_BYTES",
    "MAX_MANIFEST_BYTES",
    "MAX_OPENCODE_PAYLOAD_BYTES",
    "OPENCODE_PAYLOAD_NAME",
    "PROJECTS_STAGING_DIR_NAME",
    "PROJECT_DIR_NAME_MAX_CHARS",
    "ProjectExportDestinationError",
    "ProjectExportDestinationExistsError",
    "ProjectImportDestinationError",
    "SELF_HASH_MAX_BYTES",
    "STAGING_STALE_MS",
    "STORE_ONLY_EXTENSIONS",
    "STAGING_DIR_PREFIX",
    "STAGING_EXTRACTED_DIR_NAME",
    "StreamingFilePublisher",
    "VAULT_SLOT_NAME",
    "ZipExtractionError",
    "assert_disk_space",
    "assert_import_destination_outside_workspace",
    "assert_project_export_destination",
    "build_manifest",
    "collect_files",
    "detect_content_root",
    "export_project_to_zip",
    "extract_archive",
    "extract_archive_sanitizing",
    "extract_zip_safe",
    "generate_project_dir_name",
    "get_date_based_fallback",
    "get_default_export_file_name",
    "hard_ascii_fallback",
    "has_fs_hostile_codepoint",
    "import_project_from_zip",
    "is_alias_manifest",
    "is_archive_junk",
    "is_eilseq_error",
    "is_excluded",
    "is_manifest",
    "is_opencode_payload",
    "is_same_or_within_directory",
    "js_iso_string",
    "matches_any_subpath",
    "normalize_portable_basename",
    "normalize_zip_entry_name",
    "parse_manifest_raw",
    "post_vault_path_rewrite",
    "preflight_scan_archive",
    "prune_excluded_paths",
    "read_alias_manifest",
    "read_manifest",
    "read_opencode_payload",
    "rebase_rewrites",
    "rematerialize_aliases",
    "resolve_default_project_export_path",
    "resolve_destination_root",
    "rewrite_json_tree",
    "rewrite_references",
    "safe_join_under",
    "sanitize_prompt_to_name",
    "sanitize_rel_posix_for_fs",
    "should_store_uncompressed",
    "streaming_hash_file",
    "sweep_stale_staging",
    "zip_has_eocd",
]
