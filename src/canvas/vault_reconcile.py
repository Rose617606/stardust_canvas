"""对账机器：把盘上文件与资产库记录对齐。

一轮对账的顺序：
- 走查工作区（忽略集 + 哨兵 + 文件预算）；超预算直接 skipped-scale；
- listAll → 分类 unchanged / dirty / orphan / missing；
- phase0 软删当前被忽略集覆盖的行；
- phase2 按 (dev_id, inode) 重绑，并跑防撞；
- 比率闸 remainingMissing / active > 0.5 → aborted；
- phase3 剩余孤儿入册；phase4 missing 翻状态并找候选；phase5 处理脏行。

忽略集：默认 glob 列表 + 工作区外部覆盖文件；内部目录、画布文件与原子改名临时件作为恒定忽略模式并入匹配器，调用方不可覆盖。匹配器同时供走查和事件源使用，两边同一规则。

单飞锁：进程内保存 (gateway_id, started_at)，语义含同持有者重入、陈旧接管、skipped-locked。对账不跨进程共享锁状态；事件批处理通过注入 emit 回调完成，默认空实现。

行数据由 canvas.vault.Vault 写入；字段名照旧用驼峰协议键，库内列名为蛇形。dev_id/inode 在 Python 侧为精确整数。时间戳由 _mtime_ms 取整后写入。
"""

from __future__ import annotations

import errno as errno_mod
import logging
import os
import re
import stat as stat_mod
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence, TypedDict

from . import internal_storage
from .value_semantics import trim_text
from .vault import (
    ASSET_FIELD_BIRTHTIME_MS,
    ASSET_FIELD_CANDIDATE_ASSET_ID,
    ASSET_FIELD_CANDIDATE_PATH,
    ASSET_FIELD_DEV_ID,
    ASSET_FIELD_INODE,
    ASSET_FIELD_MIME_TYPE,
    ASSET_FIELD_MTIME_MS,
    ASSET_FIELD_SOFT_DELETED_AT,
    ASSET_FIELD_STATUS,
    ASSET_FIELD_UPDATED_AT,
    ASSET_STATUS_ACTIVE,
    ASSET_STATUS_MISSING,
    Vault,
    _birthtime_ms,  # noqa: PLC2701 —— 同包内的行形状助手，见模块 docstring「差异」那节
    _mtime_ms,  # noqa: PLC2701
    _quick_hash,  # noqa: PLC2701 —— 指纹算法与入册同一把（`vault.QUICK_HASH_ALGORITHM`）
    infer_mime_type,
)

logger = logging.getLogger("canvas.vault_reconcile")

# ── 常量 ───────────────────────────────────────────────────────

# 工作区内部目录：`.stardust` 是唯一读写位置，也是唯一恒定排除的内部目录。
STARDUST_DIR = internal_storage.PRIMARY_INTERNAL_DIR_NAME
STARDUST_DIR_GLOB = f"**/{STARDUST_DIR}/**"
INTERNAL_DIR_GLOBS: tuple[str, ...] = (STARDUST_DIR_GLOB,)

# 索引库与画布文件位于工作区内部目录或根，走查恒定忽略；否则保存时会被当成孤儿入册。
WORKSPACE_CANVAS_FILENAME: str = "canvas.json"
WORKSPACE_CANVAS_GLOBS: tuple[str, ...] = (f"**/{WORKSPACE_CANVAS_FILENAME}",)

# 原子改名、上传与导出临时件：按记号匹配，不逐名枚举；新增落点仍会被覆盖。
ATOMIC_RENAME_TEMP_GLOBS: tuple[str, ...] = (
    "**/*.tmp-*",
    f"**/{internal_storage.PRIMARY_UPLOAD_COMMIT_TEMP_PREFIX}*.tmp",
    f"**/{internal_storage.PRIMARY_EXPORT_TEMP_PREFIX}*.part",
)

# 本仓自己的文件恒定并入匹配器，调用方不可覆盖。
STARDUST_INTERNAL_GLOBS: tuple[str, ...] = (
    *WORKSPACE_CANVAS_GLOBS,
    *ATOMIC_RENAME_TEMP_GLOBS,
)

# 相位 2.5 的比率闸：missing 占 active 的比例超过它就整轮中止。
MISSING_RATIO_ABORT_THRESHOLD = 0.5
# 走查预算：超过这么多**文件**就跳过整轮（"工作区大到不能安全索引"）。
RECONCILE_WALK_FILE_BUDGET = 5e4

# 对账的三种终局与一种未启动。
RECONCILE_COMPLETED = "completed"
RECONCILE_SKIPPED_SCALE = "skipped-scale"
RECONCILE_ABORTED = "aborted"
RECONCILE_SKIPPED_LOCKED = "skipped-locked"
# aborted 的机器可读原因。
RECONCILE_REASON_MISSING_RATIO = "missing-ratio-exceeded"

# 单飞锁。
STALE_LOCK_THRESHOLD_MS = 6e4
# 每个进程一个标识。
GATEWAY_LOCK_ID = f"gw-{os.getpid()}-{int(time.time() * 1000)}"

# 工作区级忽略覆盖文件；读侧只认 `.stardust/asset-ignore`，写侧同路。
WORKSPACE_IGNORE_RELATIVE_PATH = (
    f"{internal_storage.PRIMARY_INTERNAL_DIR_NAME}/asset-ignore"
)
WORKSPACE_IGNORE_RELATIVE_PATHS = internal_storage.internal_relative_subpaths(
    "asset-ignore"
)

# 哨兵文件名。
PYVENV_SENTINEL_FILENAME = "pyvenv.cfg"
CONDA_META_DIRNAME = "conda-meta"
SENTINEL_PYTHON_VENV = "python-venv"
SENTINEL_CONDA_ENV = "conda-env"

# 默认忽略集；不采资产中心模式族（本仓库没有该目录树）。
DEFAULT_ASSET_IGNORE_PATTERNS: tuple[str, ...] = (
    # VCS metadata
    "**/.git/**",
    "**/.svn/**",
    "**/.hg/**",
    # Dependencies / package managers
    "**/node_modules/**",
    # 任何段名里含 `venv` 的目录（覆盖 `.venv/` / `venv/` / `my-ui-venv/` / `tts_venv/` ...）
    "**/*venv*/**",
    "**/__pycache__/**",
    "**/.pytest_cache/**",
    "**/vendor/**",
    "**/.cargo/**",
    # Python 依赖锁
    "**/Pipfile.lock",
    "**/poetry.lock",
    "**/uv.lock",
    # Python 工具缓存与隔离构建环境
    "**/.tox/**",
    "**/.nox/**",
    "**/.eggs/**",
    "**/*.egg-info/**",
    "**/.mypy_cache/**",
    "**/.ruff_cache/**",
    "**/htmlcov/**",
    "**/.ipynb_checkpoints/**",
    "**/*.dist-info/**",
    "**/__pypackages__/**",
    # JS / 包管理器的其余产物
    "**/bun.lockb",
    "**/.pnp.cjs",
    "**/.pnp.loader.mjs",
    # Build / cache
    "**/dist/**",
    "**/build/**",
    "**/target/**",
    "**/.next/**",
    "**/.nuxt/**",
    "**/coverage/**",
    "**/.cache/**",
    "**/.parcel-cache/**",
    # Editor / IDE
    "**/.vscode/**",
    "**/.idea/**",
    "**/.history/**",
    # OS metadata
    "**/.DS_Store",
    "**/Thumbs.db",
    "**/desktop.ini",
    "**/.Spotlight-V100/**",
    "**/.Trashes/**",
    # Temp / swap
    "**/*.swp",
    "**/*.swo",
    "**/*~",
    "**/.#*",
    "**/#*#",
    # Hub 自己的兄弟原子改名临时件（水印服务写 `<asset>.<ext>.watermark-tmp.<ext>`）
    "**/*.watermark-tmp.*",
    # Lock 文件
    "**/*.lock",
    "**/package-lock.json",
    "**/pnpm-lock.yaml",
    "**/yarn.lock",
    # 日志
    "**/*.log",
    "**/logs/**",
    # 资产中心存储（若落进被走查的树里）
    "**/.asset-center/**",
    "**/.video-streams/**",
    # 主媒体旁边的伴生件（TTS 字幕 JSON）
    "**/*_subtitle.json",
)


# ── 忽略集：gitignore 行 → glob → 匹配器 ─────────────────────


def gitignore_line_to_glob(line: str) -> str | None:
    """忽略文件的一行 → 一条 glob；空行、注释与取消忽略行返回 `None`。"""
    raw = trim_text(line)
    if not raw:
        return None
    if raw.startswith("#"):
        return None
    if raw.startswith("!"):
        return None
    rooted = raw.startswith("/")
    dir_only = raw.endswith("/")
    body = raw
    if rooted:
        body = body[1:]
    if dir_only:
        body = body[:-1]
    if not body:
        return None
    if rooted:
        return f"{body}/**" if dir_only else body
    return f"**/{body}/**" if dir_only else f"**/{body}"


def parse_asset_ignore_file(contents: str) -> list[str]:
    """忽略文件全文 → 若干 glob。"""
    globs = [gitignore_line_to_glob(line) for line in re.split(r"\r?\n", contents)]
    return [glob for glob in globs if glob]


def read_workspace_ignore_file(workspace_dir: str | os.PathLike[str]) -> list[str]:
    """读工作区的忽略覆盖文件；文件不存在返回空表，读取失败记 warning 后返回空表。"""
    file_path = internal_storage.internal_subpath(workspace_dir, "asset-ignore")
    try:
        contents = file_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except OSError as error:
        logger.warning(
            "[ignore-loader] failed to read %s, falling back to defaults: %s",
            file_path,
            error,
        )
        return []
    return parse_asset_ignore_file(contents)


def _glob_segment_to_regex(segment: str) -> str:
    """一段 glob → 一段正则；`*` 不吃 `/`，`?` 匹配一个非 `/` 字符，点开头文件同样匹配。"""
    pieces: list[str] = []
    for char in segment:
        if char == "*":
            pieces.append("[^/]*")
        elif char == "?":
            pieces.append("[^/]")
        else:
            pieces.append(re.escape(char))
    return "".join(pieces)


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    """一条 glob → 一条锚定的正则；支持 `**`、`*`、`?` 与 gitignore 的字符类/转义。"""
    segments = pattern.split("/")
    # 连续 `**` 折成一个：picomatch 先剥连续的 `/**`（`lib/parse.js` 里那段），真跑
    # `a/**/**` ≡ `a/**`、`**/**` ≡ `**`（连裸 `a` 都命中）。不折的话，收尾那一格的
    # "前一段"会是个 `**`，两支都不对。
    collapsed: list[str] = []
    for segment in segments:
        if segment == "**" and collapsed and collapsed[-1] == "**":
            continue
        collapsed.append(segment)
    segments = collapsed
    pieces: list[str] = []
    suppress_separator = False
    # 收尾 `**` 的"零层"要看前一段怎么收尾（见上面那张表）；`**` 自己不参与这一格。
    previous_segment_ends_with_star = False
    for index, segment in enumerate(segments):
        last = index == len(segments) - 1
        if segment == "**":
            if last:
                if not pieces:
                    pieces.append(".*")
                elif previous_segment_ends_with_star:
                    pieces.append("/.*")
                else:
                    pieces.append("(?:/.*)?")
            elif pieces:
                pieces.append("/(?:[^/]+/)*")
            else:
                pieces.append("(?:[^/]+/)*")
            suppress_separator = True
            continue
        if pieces and not suppress_separator:
            pieces.append("/")
        pieces.append(_glob_segment_to_regex(segment))
        previous_segment_ends_with_star = segment.endswith("*")
        suppress_separator = False
    return re.compile("^" + "".join(pieces) + "$")


def make_ignore_matcher(patterns: Sequence[str]) -> Callable[[str], bool]:
    """若干 glob → 一个 `(rel_posix) -> bool` 的匹配器；内部目录、画布文件与原子改名临时件恒定并入。"""
    compiled: list[re.Pattern[str]] = []
    for pattern in [*patterns, *INTERNAL_DIR_GLOBS, *STARDUST_INTERNAL_GLOBS]:
        if not isinstance(pattern, str) or pattern == "":
            continue
        if any(char in pattern for char in "{}[]"):
            logger.warning(
                "[ignore-loader] pattern uses brace/bracket syntax this port treats "
                "literally: %s",
                pattern,
            )
        compiled.append(_glob_to_regex(pattern))

    def is_ignored(relative_posix_path: str) -> bool:
        if not isinstance(relative_posix_path, str):
            return False
        return any(rule.match(relative_posix_path) is not None for rule in compiled)

    return is_ignored


def load_ignore_patterns(workspace_dir: str | os.PathLike[str]) -> list[str]:
    """默认忽略集 + 工作区覆盖文件。"""
    return [*DEFAULT_ASSET_IGNORE_PATTERNS, *read_workspace_ignore_file(workspace_dir)]


# ── 哨兵：认得出"这是个虚拟环境目录"就整棵子树跳过 ─────────────────


def _errno_code(error: OSError) -> str | int | None:
    """取 errno 的字符串码：有 code 用 code，否则用 errno 名。"""
    if error.errno is None:
        return None
    return errno_mod.errorcode.get(error.errno, error.errno)


def detect_sentinel(
    dir_abs: str | os.PathLike[str],
    on_error: Callable[[str, Any, str], None] | None = None,
) -> str | None:
    """识别 Python venv 与 conda 环境标记，返回对应哨兵名或 None。"""
    python_venv_path = os.path.join(dir_abs, PYVENV_SENTINEL_FILENAME)
    try:
        info = os.stat(python_venv_path)
    except FileNotFoundError:
        pass  # 没有这个哨兵是常态
    except OSError as error:
        if on_error is not None:
            on_error("pyvenv-stat", _errno_code(error), str(dir_abs))
    else:
        if stat_mod.S_ISREG(info.st_mode):
            return SENTINEL_PYTHON_VENV
    conda_meta_path = os.path.join(dir_abs, CONDA_META_DIRNAME)
    try:
        info = os.stat(conda_meta_path)
    except FileNotFoundError:
        pass
    except OSError as error:
        if on_error is not None:
            on_error("conda-stat", _errno_code(error), str(dir_abs))
    else:
        if stat_mod.S_ISDIR(info.st_mode):
            return SENTINEL_CONDA_ENV
    return None


# ── 走查 ─────────────────────────────────────────────────────────


@dataclass(frozen=True)
class WalkEntry:
    """一个盘上文件：相对路径、绝对路径与当次 stat。"""

    posix_rel: str
    abs_path: str
    stat: os.stat_result


def _stat_int(value: Any) -> int | None:
    """`Number.isFinite(stat.dev) ? stat.dev : null` 那一族的等价物。

    Python 的 `os.stat` 恒给整数，所以这一格只在**假 stat**（测试）或平台怪相下才回 None。
    """
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def walk_workspace(
    workspace_dir: str | os.PathLike[str],
    is_ignored: Callable[[str], bool],
    file_budget: int = RECONCILE_WALK_FILE_BUDGET,
) -> tuple[list[WalkEntry], bool]:
    """走查工作区，返回 `(entries, truncated)`；按忽略集、哨兵与文件预算剪枝，符号链接不跟随。"""
    entries: list[WalkEntry] = []
    truncated = False

    def walk(dir_abs: str, dir_rel_posix: str) -> None:
        nonlocal truncated
        if truncated:
            return
        try:
            with os.scandir(dir_abs) as iterator:
                dirents = list(iterator)
        except OSError as error:
            logger.warning("[reconcile] readdir failed (%s): %s", dir_abs, error)
            return
        for dirent in dirents:
            if truncated:
                return
            child_rel_posix = f"{dir_rel_posix}/{dirent.name}" if dir_rel_posix else dirent.name
            if is_ignored(child_rel_posix):
                continue
            if dirent.is_symlink():
                continue
            child_abs = os.path.join(dir_abs, dirent.name)
            if dirent.is_dir(follow_symlinks=False):
                sentinel_kind = detect_sentinel(
                    child_abs,
                    lambda reason, errno, path: logger.warning(
                        "[reconcile] sentinel %s unexpected errno=%s at %s",
                        reason,
                        errno if errno is not None else "unknown",
                        path,
                    ),
                )
                if sentinel_kind:
                    logger.warning(
                        "[reconcile] sentinel (%s) at %s; skipping subtree",
                        sentinel_kind,
                        child_rel_posix,
                    )
                    continue
                walk(child_abs, child_rel_posix)
                continue
            if not dirent.is_file(follow_symlinks=False):
                continue
            if len(entries) >= file_budget:
                truncated = True
                return
            try:
                info = os.stat(child_abs)
            except OSError as error:
                logger.warning("[reconcile] stat failed (%s): %s", child_abs, error)
                continue
            entries.append(WalkEntry(posix_rel=child_rel_posix, abs_path=child_abs, stat=info))

    walk(os.fspath(workspace_dir), "")
    return entries, truncated


# ── 五个相位 ─────────────────────────────────────────────────────


def phase0_evict_ignored(
    rows: Sequence[Mapping[str, Any]],
    repo: Vault,
    is_ignored: Callable[[str], bool],
    emit: Callable[[dict[str, Any]], None],
    now_ms_callable: Callable[[], int],
) -> tuple[list[Mapping[str, Any]], int]:
    """相位 0：软删当前被忽略集覆盖的资产行。"""
    kept: list[Mapping[str, Any]] = []
    doomed: list[Mapping[str, Any]] = []
    for row in rows:
        if is_ignored(row.get("path") or ""):
            doomed.append(row)
        else:
            kept.append(row)
    if not doomed:
        return kept, 0
    deleted_at_ms = now_ms_callable()
    evicted = 0
    for row in doomed:
        if not repo.mark_soft_deleted(row.get("path"), deleted_at_ms):
            continue
        evicted += 1
        emit({"type": "removed", "id": row.get("id"), "path": row.get("path")})
    logger.warning(
        "[reconcile] evicted %d row(s) now covered by the ignore set (e.g. %s); "
        "these were indexed by an earlier build",
        evicted,
        ", ".join(str(row.get("path")) for row in doomed[:3]),
    )
    return kept, evicted


def classify(
    entries: Sequence[WalkEntry], rows: Sequence[Mapping[str, Any]]
) -> dict[str, list[Any]]:
    """归类盘上与库里的四种组合，返回 unchanged/dirty/orphan/missing 分桶。"""
    buckets: dict[str, list[Any]] = {
        "unchanged": [],
        "dirty": [],
        "orphan": [],
        "missing": [],
    }
    row_by_path: dict[str, Mapping[str, Any]] = {}
    for row in rows:
        path = row.get("path")
        if isinstance(path, str):
            row_by_path[path] = row
    seen_paths: set[str] = set()
    for entry in entries:
        row = row_by_path.get(entry.posix_rel)
        if row is None:
            buckets["orphan"].append(entry)
            continue
        seen_paths.add(entry.posix_rel)
        size_changed = row.get("fileSize") != entry.stat.st_size
        mtime_changed = row.get(ASSET_FIELD_MTIME_MS) != _mtime_ms(entry.stat)
        stored_dev = row.get(ASSET_FIELD_DEV_ID)
        stored_inode = row.get(ASSET_FIELD_INODE)
        live_dev = _stat_int(getattr(entry.stat, "st_dev", None))
        live_inode = _stat_int(getattr(entry.stat, "st_ino", None))
        inode_changed = (
            stored_dev is not None
            and stored_inode is not None
            and live_dev is not None
            and live_inode is not None
            and (stored_dev != live_dev or stored_inode != live_inode)
        )
        if row.get(ASSET_FIELD_STATUS) == ASSET_STATUS_MISSING or size_changed or mtime_changed or inode_changed:
            buckets["dirty"].append({"row": row, "entry": entry})
        else:
            buckets["unchanged"].append(row)
    for row in rows:
        path = row.get("path")
        if isinstance(path, str) and path not in seen_paths:
            buckets["missing"].append(row)
    return buckets


def anti_collision_pass(missing: Mapping[str, Any], orphan: WalkEntry) -> bool:
    """防止把刚被其他文件占用的 inode 误认领回来；按两级判据消解碰撞。"""
    orphan_size = orphan.stat.st_size
    orphan_mtime_ms = _mtime_ms(orphan.stat)
    orphan_birthtime_ms = _birthtime_ms(orphan.stat)
    if missing.get(ASSET_FIELD_BIRTHTIME_MS) is not None and orphan_birthtime_ms is not None:
        return missing.get(ASSET_FIELD_BIRTHTIME_MS) == orphan_birthtime_ms
    return (
        missing.get("fileSize") == orphan_size
        and missing.get(ASSET_FIELD_MTIME_MS) == orphan_mtime_ms
    )


def phase2_tier15_rebind(
    buckets: Mapping[str, list[Any]],
    repo: Vault,
    emit: Callable[[dict[str, Any]], None],
    now_ms_callable: Callable[[], int],
) -> dict[str, Any]:
    """相位 2：以 (dev_id, inode) 为键，把 missing 行重绑到孤儿文件。"""
    orphan_by_inode: dict[str, WalkEntry] = {}
    for orphan in buckets.get("orphan", []):
        dev = _stat_int(getattr(orphan.stat, "st_dev", None))
        ino = _stat_int(getattr(orphan.stat, "st_ino", None))
        if dev is None or ino is None:
            continue
        key = f"{dev}:{ino}"
        if key not in orphan_by_inode:
            orphan_by_inode[key] = orphan
    consumed_orphan_paths: set[str] = set()
    remaining_missing: list[Any] = []
    rebound = 0
    ts = now_ms_callable()
    for missing in buckets.get("missing", []):
        stored_dev = missing.get(ASSET_FIELD_DEV_ID)
        stored_inode = missing.get(ASSET_FIELD_INODE)
        if stored_dev is None or stored_inode is None:
            remaining_missing.append(missing)
            continue
        orphan = orphan_by_inode.get(f"{stored_dev}:{stored_inode}")
        if orphan is None:
            remaining_missing.append(missing)
            continue
        if not anti_collision_pass(missing, orphan):
            remaining_missing.append(missing)
            continue
        try:
            quick = _quick_hash(orphan.abs_path)
        except OSError as error:
            logger.warning(
                "[reconcile] rebind quickHash failed for %s: %s; skipping rebind",
                orphan.posix_rel,
                error,
            )
            remaining_missing.append(missing)
            continue
        mime = infer_mime_type(orphan.abs_path)
        repo.rebind_to_orphan(
            missing.get("id"),
            {
                "path": orphan.posix_rel,
                "name": os.path.basename(orphan.posix_rel),
                "size": orphan.stat.st_size,
                "mtimeMs": _mtime_ms(orphan.stat),
                "devId": _stat_int(getattr(orphan.stat, "st_dev", None)),
                "inode": _stat_int(getattr(orphan.stat, "st_ino", None)),
                "birthtimeMs": _birthtime_ms(orphan.stat),
                "quickHash": quick,
                "mimeType": mime,
            },
            ts,
        )
        consumed_orphan_paths.add(orphan.posix_rel)
        rebound += 1
        refreshed = repo.get(missing.get("id"))
        if refreshed is not None:
            emit({"type": "renamed", "row": refreshed})
    remaining_orphans = [
        orphan
        for orphan in buckets.get("orphan", [])
        if orphan.posix_rel not in consumed_orphan_paths
    ]
    return {
        "rebound": rebound,
        "remaining_orphans": remaining_orphans,
        "remaining_missing": remaining_missing,
    }


def phase3_enroll_orphans(
    remaining_orphans: Sequence[WalkEntry],
    workspace_dir: str | os.PathLike[str],
    repo: Vault,
    emit: Callable[[dict[str, Any]], None],
) -> int:
    """相位 3：把剩余孤儿入册；拒绝或异常逐条跳过并记日志。"""
    enrolled = 0
    for orphan in remaining_orphans:
        outcome = repo.enroll_asset(orphan.abs_path)
        if outcome.kind != "enrolled":
            logger.warning(
                "[reconcile] orphan enroll rejected for %s: %s",
                orphan.posix_rel,
                outcome.reason,
            )
            continue
        if outcome.inserted:
            enrolled += 1
            emit({"type": "created", "row": outcome.record})
    return enrolled


def phase4_mark_missing_with_candidates(
    remaining_missing: Sequence[Mapping[str, Any]],
    repo: Vault,
    emit: Callable[[dict[str, Any]], None],
    now_ms_callable: Callable[[], int],
) -> dict[str, int]:
    """相位 4：把 missing 行翻状态，并寻找可复用候选。"""
    marked = 0
    candidates_set = 0
    ts = now_ms_callable()
    for missing in remaining_missing:
        if missing.get(ASSET_FIELD_STATUS) != ASSET_STATUS_MISSING:
            repo.mark_missing(missing.get("id"), ts)
            marked += 1
        if not missing.get("quick_hash"):
            refreshed = repo.get(missing.get("id"))
            if refreshed is not None:
                emit(
                    {
                        "type": "status-changed",
                        "id": missing.get("id"),
                        "status": ASSET_STATUS_MISSING,
                        "row": refreshed,
                    }
                )
            continue
        candidate = repo.find_hash_size_match(
            missing.get("quick_hash"), missing.get("fileSize"), missing.get("id")
        )
        if candidate is not None:
            repo.set_candidate(
                missing.get("id"),
                candidate.get("id"),
                candidate.get("path"),
                ts,
            )
            candidates_set += 1
        elif missing.get(ASSET_FIELD_CANDIDATE_ASSET_ID) is not None:
            repo.clear_candidate(missing.get("id"), ts)
        refreshed = repo.get(missing.get("id"))
        if refreshed is not None:
            emit(
                {
                    "type": "status-changed",
                    "id": missing.get("id"),
                    "status": ASSET_STATUS_MISSING,
                    "row": refreshed,
                }
            )
    return {"marked": marked, "candidatesSet": candidates_set}


def phase5_dirty_handling(
    dirty_entries: Sequence[Mapping[str, Any]],
    repo: Vault,
    emit: Callable[[dict[str, Any]], None],
    now_ms_callable: Callable[[], int],
) -> dict[str, int]:
    """相位 5：处理脏行：同哈希刷身份、换哈希刷指纹、曾 missing 则复活。"""
    changed = 0
    touched = 0
    for item in dirty_entries:
        row = item["row"]
        entry = item["entry"]
        try:
            quick = _quick_hash(entry.abs_path)
        except OSError as error:
            logger.warning(
                "[reconcile] dirty quickHash failed for %s: %s", entry.posix_rel, error
            )
            continue
        ts = now_ms_callable()
        branch: str
        if row.get("quick_hash") and row.get("quick_hash") == quick:
            live_dev = _stat_int(getattr(entry.stat, "st_dev", None))
            live_inode = _stat_int(getattr(entry.stat, "st_ino", None))
            dev_inode_changed = (
                row.get(ASSET_FIELD_DEV_ID) != live_dev
                or row.get(ASSET_FIELD_INODE) != live_inode
            )
            if dev_inode_changed:
                branch = "identity"
                repo.mark_active(
                    row.get("id"),
                    {
                        "path": entry.posix_rel,
                        "size": entry.stat.st_size,
                        "mtimeMs": _mtime_ms(entry.stat),
                        "devId": live_dev,
                        "inode": live_inode,
                        "birthtimeMs": _birthtime_ms(entry.stat),
                        "quickHash": row.get("quick_hash"),
                        "mimeType": row.get(ASSET_FIELD_MIME_TYPE),
                        "name": row.get("name"),
                    },
                    ts,
                )
            else:
                branch = "touch"
                repo.touch_modified(
                    row.get("id"), entry.stat.st_size, _mtime_ms(entry.stat)
                )
            touched += 1
        else:
            branch = "fingerprint"
            repo.update_fingerprint(
                row.get("id"),
                {
                    "size": entry.stat.st_size,
                    "mtimeMs": _mtime_ms(entry.stat),
                    "quickHash": quick,
                },
                ts,
            )
            changed += 1
        # ★ P-304 e1 定案③：reconcile 的自愈**不许静默**。资产 watcher
        # 可能先扫到写了一半的产物（size=0），下一轮在这里修 size/mtime/指纹；
        # 留一条 INFO（backend.log 默认级），排障时能看见"这行被自愈过"。
        logger.info(
            "[reconcile] dirty healed: path=%s id=%s branch=%s size=%s→%s mtime_ms=%s→%s",
            entry.posix_rel,
            row.get("id"),
            branch,
            row.get("fileSize"),
            entry.stat.st_size,
            row.get(ASSET_FIELD_MTIME_MS),
            _mtime_ms(entry.stat),
        )
        if row.get(ASSET_FIELD_STATUS) == ASSET_STATUS_MISSING:
            repo.mark_active(
                row.get("id"),
                {
                    "path": entry.posix_rel,
                    "size": entry.stat.st_size,
                    "mtimeMs": _mtime_ms(entry.stat),
                    "devId": _stat_int(getattr(entry.stat, "st_dev", None)),
                    "inode": _stat_int(getattr(entry.stat, "st_ino", None)),
                },
                ts,
            )
            refreshed = repo.get(row.get("id"))
            if refreshed is not None:
                emit(
                    {
                        "type": "status-changed",
                        "id": row.get("id"),
                        "status": ASSET_STATUS_ACTIVE,
                        "row": refreshed,
                    }
                )
            continue
        refreshed = repo.get(row.get("id"))
        if refreshed is not None:
            emit({"type": "updated", "row": refreshed})
    return {"changed": changed, "touched": touched}


# ── 驱动：一轮对账 ───────────────────────────────────────────────


class ReconcileResult(TypedDict, total=False):
    """一次对账的终局返回体；键随 status 出现，调用方按 status 分支读取。"""

    status: str
    reason: str
    walked: int
    unchanged: int
    dirty: int
    orphan_initial: int
    missing_initial: int
    rebound: int
    enrolled: int
    evicted: int
    marked_missing: int
    candidates_set: int
    dirty_changed: int
    dirty_touched: int
    budget: int
    missingCount: int
    activeCount: int
    ratio: float
    duration_ms: int


def run_reconcile(
    *,
    workspace_dir: str | os.PathLike[str],
    repo: Vault,
    ignore_patterns: Sequence[str],
    emit: Callable[[dict[str, Any]], None] | None = None,
    now_ms_callable: Callable[[], int] | None = None,
    bypass_sanity_check: bool = False,
    walk_file_budget: int = RECONCILE_WALK_FILE_BUDGET,
) -> ReconcileResult:
    """执行一轮对账；顺序为走查、超预算返回、全量读出、相位 0、归类、相位 2、比率闸、相位 3-5。事件回调异常不打断管线。"""
    raw_emit = emit if emit is not None else (lambda _event: None)
    now = now_ms_callable if now_ms_callable is not None else _now_ms_default

    def safe_emit(event: dict[str, Any]) -> None:
        try:
            raw_emit(event)
        except Exception as error:  # noqa: BLE001 —— 异常记 warning 后继续
            logger.warning(
                "[reconcile] emit listener threw for %s; pipeline continuing: %s",
                event.get("type"),
                error,
            )

    start = now()
    is_ignored = make_ignore_matcher(ignore_patterns)
    entries, truncated = walk_workspace(workspace_dir, is_ignored, walk_file_budget)
    if truncated:
        duration = now() - start
        logger.warning(
            "[reconcile] walk budget exceeded (>%s files); skipping reconcile -- "
            "workspace too large to index safely",
            walk_file_budget,
        )
        return {
            "status": RECONCILE_SKIPPED_SCALE,
            "walked": len(entries),
            "budget": int(walk_file_budget),
            "duration_ms": duration,
        }
    # 预算闸只由上面的 truncated 承担；锚点族不在本实现范围。
    planned_rows = repo.list_all()
    rows, evicted = phase0_evict_ignored(
        planned_rows, repo, is_ignored, safe_emit, now
    )
    buckets = classify(entries, rows)
    orphan_initial = len(buckets["orphan"])
    missing_initial = len(buckets["missing"])
    phase2 = phase2_tier15_rebind(buckets, repo, safe_emit, now)
    active_count = repo.count_active()
    if not bypass_sanity_check and active_count > 0:
        ratio = len(phase2["remaining_missing"]) / active_count
        if ratio > MISSING_RATIO_ABORT_THRESHOLD:
            duration = now() - start
            logger.warning(
                "[reconcile] missing ratio %.3f > %s (%d/%d); aborting before Phase 3-4",
                ratio,
                MISSING_RATIO_ABORT_THRESHOLD,
                len(phase2["remaining_missing"]),
                active_count,
            )
            return {
                "status": RECONCILE_ABORTED,
                "reason": RECONCILE_REASON_MISSING_RATIO,
                "missingCount": len(phase2["remaining_missing"]),
                "activeCount": active_count,
                "ratio": ratio,
                "rebound": phase2["rebound"],
                "enrolled": 0,
                "marked_missing": 0,
                "dirty_changed": 0,
                "duration_ms": duration,
            }
    enrolled = phase3_enroll_orphans(
        phase2["remaining_orphans"], workspace_dir, repo, safe_emit
    )
    phase4 = phase4_mark_missing_with_candidates(
        phase2["remaining_missing"], repo, safe_emit, now
    )
    phase5 = phase5_dirty_handling(buckets["dirty"], repo, safe_emit, now)
    duration = now() - start
    return {
        "status": RECONCILE_COMPLETED,
        "walked": len(entries),
        "unchanged": len(buckets["unchanged"]),
        "dirty": len(buckets["dirty"]),
        "orphan_initial": orphan_initial,
        "missing_initial": missing_initial,
        "rebound": phase2["rebound"],
        "enrolled": enrolled,
        "evicted": evicted,
        "marked_missing": phase4["marked"],
        "candidates_set": phase4["candidatesSet"],
        "dirty_changed": phase5["changed"],
        "dirty_touched": phase5["touched"],
        "duration_ms": duration,
    }


def _now_ms_default() -> int:
    """当前毫秒时间戳。"""
    return int(time.time() * 1000)


# ── 单飞锁 ────────────────────────────────────────────────────


@dataclass
class ReconcileLockStore:
    """进程内单飞锁状态：`(gateway_id, started_at)`；支持同持有者重入、陈旧接管与 skipped-locked。"""

    gateway_id: str = GATEWAY_LOCK_ID
    _holder: str | None = None
    _started_at: int | None = None

    def acquire(
        self, gateway_id: str | None = None, *, now_ms_callable: Callable[[], int] | None = None
    ) -> bool:
        holder = gateway_id if gateway_id is not None else self.gateway_id
        now = (now_ms_callable or _now_ms_default)()
        if self._holder is not None:
            is_same_gateway = self._holder == holder
            started_at = self._started_at if self._started_at is not None else 0
            is_stale = now - started_at > STALE_LOCK_THRESHOLD_MS
            if not is_same_gateway and not is_stale:
                return False
        self._holder = holder
        self._started_at = now
        return True

    def release(self, gateway_id: str | None = None) -> None:
        holder = gateway_id if gateway_id is not None else self.gateway_id
        if self._holder == holder:
            self._holder = None
            self._started_at = None

    def force_clear_stale(self, *, now_ms_callable: Callable[[], int] | None = None) -> bool:
        if self._holder is None:
            return False
        now = (now_ms_callable or _now_ms_default)()
        started_at = self._started_at if self._started_at is not None else 0
        if now - started_at <= STALE_LOCK_THRESHOLD_MS:
            return False
        self._holder = None
        self._started_at = None
        return True

    def current(self) -> dict[str, Any] | None:
        if self._holder is None:
            return None
        return {"gateway_id": self._holder, "started_at": self._started_at}


# 进程级共享的单飞锁状态。
DEFAULT_RECONCILE_LOCK = ReconcileLockStore()


def fan_out_reconcile_events(
    events: Sequence[Mapping[str, Any]],
    workspace_dir: str | os.PathLike[str],
    emit_batch: Callable[[str, Sequence[Mapping[str, Any]]], None] | None,
) -> None:
    """把本轮积累的事件一次性发给注入的 emit 回调；默认实现为空。"""
    if not events or emit_batch is None:
        return
    emit_batch(str(workspace_dir), events)


def run_reconcile_locked(
    vault: Vault,
    workspace_dir: str | os.PathLike[str],
    *,
    emit: Callable[[dict[str, Any]], None] | None = None,
    emit_batch: Callable[[str, Sequence[Mapping[str, Any]]], None] | None = None,
    lock_store: ReconcileLockStore | None = None,
    now_ms_callable: Callable[[], int] | None = None,
    bypass_sanity_check: bool = False,
    walk_file_budget: int = RECONCILE_WALK_FILE_BUDGET,
) -> ReconcileResult:
    """带单飞锁执行一轮对账：取锁、跑管线、释放锁并扇出事件。"""
    store = lock_store if lock_store is not None else DEFAULT_RECONCILE_LOCK
    lock_now = now_ms_callable if now_ms_callable is not None else _now_ms_default
    if not store.acquire(now_ms_callable=lock_now):
        logger.warning("reconcile skipped: another gateway holds the reconcile_lock")
        return {"status": RECONCILE_SKIPPED_LOCKED, "duration_ms": 0}
    reconcile_events: list[dict[str, Any]] = []
    try:
        ignore_patterns = load_ignore_patterns(workspace_dir)
        result = run_reconcile(
            workspace_dir=workspace_dir,
            repo=vault,
            ignore_patterns=ignore_patterns,
            emit=reconcile_events.append,
            now_ms_callable=lock_now,
            bypass_sanity_check=bypass_sanity_check,
            walk_file_budget=walk_file_budget,
        )
        if result.get("status") == RECONCILE_ABORTED:
            logger.warning(
                "reconcile aborted: ratio=%.3f (%d/%d); skipped Phase 3-4",
                result.get("ratio", 0.0),
                result.get("missingCount", 0),
                result.get("activeCount", 0),
            )
        elif result.get("status") == RECONCILE_SKIPPED_SCALE:
            logger.warning(
                "reconcile skipped: workspace exceeds walk budget (walked=%s, budget=%s); "
                "asset indexing degraded",
                result.get("walked"),
                result.get("budget"),
            )
        elif result.get("status") == RECONCILE_COMPLETED:
            logger.info(
                "reconcile complete: walked=%s unchanged=%s dirty=%s rebound=%s enrolled=%s "
                "evicted=%s marked_missing=%s candidates=%s (%sms)",
                result.get("walked"),
                result.get("unchanged"),
                result.get("dirty"),
                result.get("rebound"),
                result.get("enrolled"),
                result.get("evicted"),
                result.get("marked_missing"),
                result.get("candidates_set"),
                result.get("duration_ms"),
            )
        else:
            logger.debug(
                "reconcile %s (%sms)", result.get("status"), result.get("duration_ms")
            )
        return result
    finally:
        try:
            fan_out_reconcile_events(reconcile_events, workspace_dir, emit_batch)
        finally:
            store.release()


def boot_reconcile_async(
    run: Callable[[], ReconcileResult],
) -> threading.Thread:
    """启动后的全扫：异步执行、失败只记 warning，不阻塞启动。"""

    def _target() -> None:
        try:
            run()
        except Exception as error:  # noqa: BLE001 —— 只记 warning
            logger.warning("Boot reconcile failed (non-fatal): %s", error)

    thread = threading.Thread(target=_target, name="boot-reconcile", daemon=True)
    thread.start()
    return thread


__all__ = [
    "ATOMIC_RENAME_TEMP_GLOBS",
    "CONDA_META_DIRNAME",
    "DEFAULT_ASSET_IGNORE_PATTERNS",
    "DEFAULT_RECONCILE_LOCK",
    "GATEWAY_LOCK_ID",
    "STARDUST_INTERNAL_GLOBS",
    "INTERNAL_DIR_GLOBS",
    "MISSING_RATIO_ABORT_THRESHOLD",
    "PYVENV_SENTINEL_FILENAME",
    "RECONCILE_ABORTED",
    "RECONCILE_COMPLETED",
    "RECONCILE_REASON_MISSING_RATIO",
    "RECONCILE_SKIPPED_LOCKED",
    "RECONCILE_SKIPPED_SCALE",
    "RECONCILE_WALK_FILE_BUDGET",
    "SENTINEL_CONDA_ENV",
    "SENTINEL_PYTHON_VENV",
    "STALE_LOCK_THRESHOLD_MS",
    "STARDUST_DIR_GLOB",
    "WORKSPACE_CANVAS_FILENAME",
    "WORKSPACE_CANVAS_GLOBS",
    "WORKSPACE_IGNORE_RELATIVE_PATH",
    "WORKSPACE_IGNORE_RELATIVE_PATHS",
    "ReconcileLockStore",
    "ReconcileResult",
    "WalkEntry",
    "anti_collision_pass",
    "boot_reconcile_async",
    "classify",
    "detect_sentinel",
    "fan_out_reconcile_events",
    "gitignore_line_to_glob",
    "load_ignore_patterns",
    "make_ignore_matcher",
    "parse_asset_ignore_file",
    "phase0_evict_ignored",
    "phase2_tier15_rebind",
    "phase3_enroll_orphans",
    "phase4_mark_missing_with_candidates",
    "phase5_dirty_handling",
    "read_workspace_ignore_file",
    "run_reconcile",
    "run_reconcile_locked",
    "walk_workspace",
]
