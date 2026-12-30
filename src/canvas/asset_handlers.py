"""资产事件源：把归一化文件事件转成资产库动作，并处理改名配对。

主要职责：
- 新增、删除、改动、移动四类事件的入库处置；
- 按 (dev, inode) 识别改名，避免依赖事件先后；
- 延迟删除的宽限、重试与盘面复核；
- 发出 created / updated / renamed / removed 四类库变更事件。

关键取舍：
- 改名配对靠文件身份而不是事件时序：删除时记录 (dev, inode)，新增时命中同一身份
  才视为改名。配对窗口 5000 ms，延迟删除宽限 5500 ms；两者相差 500 ms，保证配对失败
  时“新建入册 + 稍后删旧行”一定跑得完。
- 移动事件按“先删后加”处理，让同目录改名与跨目录移动走同一条配对路径。
- 延迟删除到点前先做盘面复核：路径上仍有文件时不删行，避免恢复/原子替换把自己
  的资产行和版本史一起带走。
- 写完成闸、回声抑制与去重都在本模块外层完成，模块本身只处理已归一化的事件。"""

from __future__ import annotations

import errno
import logging
import math
import os
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final, Protocol

from .asset_watcher import (
    KIND_ADDED,
    KIND_DELETED,
    KIND_MODIFIED,
    KIND_MOVED,
    AssetEvent,
    classify_sentinel_event_path,
)
from .vault import (
    ASSET_FIELD_DEV_ID,
    ASSET_FIELD_INODE,
    ENROLL_THREW_PREFIX,
    EnrollOutcome,
    Vault,
    _mtime_ms,  # noqa: PLC2701 —— 与 classify 比的就是这一格，自己算会永远判"脏"
    _now_ms,  # noqa: PLC2701 —— 与 touch_modified 内用的是同一个墙上钟
    _quick_hash,  # noqa: PLC2701 —— 指纹算法与入册同一把（`vault.QUICK_HASH_ALGORITHM`）
)
from .vault_echo import RENAME_GRACE_MS
from .vault_reconcile import PYVENV_SENTINEL_FILENAME

logger = logging.getLogger("canvas.asset_handlers")


# 改名配对窗口；它与延迟删除宽限是两个不同的数。
RENAME_WINDOW_MS: Final = 5_000

# 延迟删除的重试阶梯；加上最后一次不退避的尝试，总次数是 4。
DEFERRED_DELETE_RETRY_DELAYS_MS: Final[tuple[int, ...]] = (50, 200, 1_000)

# 新增侧遇到 EBUSY 时的短暂等待。
STAT_BUSY_RETRY_DELAY_MS: Final = 100

# EnrollOutcome.kind 的两个值。
ENROLL_KIND_ENROLLED: Final = "enrolled"
ENROLL_KIND_REJECTED: Final = "rejected"

# RowMoveOutcome.kind 的三个值。
ROW_MOVE_KIND_MOVED: Final = "moved"
ROW_MOVE_KIND_NO_SUCH_ROW: Final = "no-such-row"
ROW_MOVE_KIND_PATH_TAKEN: Final = "path-taken"

# 四种库变更事件名。
CHANGE_CREATED: Final = "created"
CHANGE_UPDATED: Final = "updated"
CHANGE_RENAMED: Final = "renamed"
CHANGE_REMOVED: Final = "removed"

# 资产行上的字段名，集中在这里避免散落字符串。
ROW_FIELD_ID: Final = "id"
ROW_FIELD_QUICK_HASH: Final = "quick_hash"

# update_fingerprint 的入参键使用 camelCase，与资产行上的列名不是同一套拼法。
FINGERPRINT_FIELD_SIZE: Final = "size"
FINGERPRINT_FIELD_MTIME_MS: Final = "mtimeMs"
FINGERPRINT_FIELD_QUICK_HASH: Final = "quickHash"




def rename_key(dev_id: Any, inode: Any) -> str:
    """生成改名配对的键：`<dev>:<inode>`。"""
    return f"{dev_id}:{inode}"


def _is_finite_identity(value: Any) -> bool:
    """身份值必须是有限数字；布尔值也不接受（避免 True 被当作 1）。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(value)


@dataclass(frozen=True)
class PendingRename:
    """一条刚被删掉、可能只是改了名的记录。"""

    rel_path: str
    unlinked_at: int


class PendingRenameTable:
    """按 (dev, inode) 配对改名；新鲜判据与清扫判据分开。"""

    def __init__(
        self,
        *,
        window_ms: int = RENAME_WINDOW_MS,
        now_ms_callable: Callable[[], int] | None = None,
    ) -> None:
        self.window_ms = window_ms
        self._now = now_ms_callable if now_ms_callable is not None else _now_ms
        self._entries: dict[str, PendingRename] = {}

    def __len__(self) -> int:
        return len(self._entries)

    def keys(self) -> frozenset[str]:
        """当前配对键集合，只读，供日志与测试查看。"""
        return frozenset(self._entries)

    def record(self, dev_id: Any, inode: Any, rel_path: str) -> bool:
        """记一条待配对记录；身份无效或路径非法时不记，返回是否记上。"""
        if not isinstance(rel_path, str) or not rel_path:
            logger.warning("[asset-handlers] pending rename rejected: bad path: %r", rel_path)
            return False
        if not _is_finite_identity(dev_id) or not _is_finite_identity(inode):
            return False
        self._entries[rename_key(dev_id, inode)] = PendingRename(
            rel_path=rel_path, unlinked_at=self._now()
        )
        return True

    def take_fresh(self, dev_id: Any, inode: Any) -> PendingRename | None:
        """查表、判新鲜并消费；一次改名只能被消费一次，过期项留给清扫。"""
        if not _is_finite_identity(dev_id) or not _is_finite_identity(inode):
            return None
        key = rename_key(dev_id, inode)
        pending = self._entries.get(key)
        if pending is None:
            return None
        if self._now() - pending.unlinked_at > self.window_ms:
            return None
        del self._entries[key]
        return pending

    def purge_stale(self) -> int:
        """清掉过期条目；防止 inode 复用把陈旧记录误提升为改名。"""
        if not self._entries:
            return 0
        cutoff = self._now() - self.window_ms
        stale = [key for key, value in self._entries.items() if value.unlinked_at < cutoff]
        for key in stale:
            del self._entries[key]
        return len(stale)


# ── 延迟删除的定时器池（`pendingDeletions`）────────────────────────


class TimerHandle(Protocol):
    """定时器句柄；真实实现是 threading.Timer，测试可注入不会自响的替身。"""

    def cancel(self) -> None:
        """取消定时器；已经响过的再取消是无操作。"""


class DeferredDeleteTimers:
    """延迟删除的定时器池；同路径旧定时器先取消，避免两个定时器竞争。"""

    def __init__(
        self,
        *,
        grace_ms: int = RENAME_GRACE_MS,
        timer_factory: Callable[[int, Callable[[], None]], TimerHandle] | None = None,
    ) -> None:
        self.grace_ms = grace_ms
        self._timer_factory = timer_factory if timer_factory is not None else _threading_timer
        self._timers: dict[str, TimerHandle] = {}

    def __len__(self) -> int:
        return len(self._timers)

    def pending_paths(self) -> frozenset[str]:
        return frozenset(self._timers)

    def schedule(self, rel_path: str, callback: Callable[[], None]) -> None:
        """排一个宽限到点回调；同路径旧定时器先取消。"""
        self.cancel(rel_path)
        self._timers[rel_path] = self._timer_factory(self.grace_ms, callback)

    def cancel(self, rel_path: str) -> bool:
        """取消某路径上的定时器，返回之前是否存在。"""
        handle = self._timers.pop(rel_path, None)
        if handle is None:
            return False
        handle.cancel()
        return True

    def cancel_all(self) -> None:
        """取消全部定时器；关闭或销毁时调用。"""
        for handle in list(self._timers.values()):
            handle.cancel()
        self._timers.clear()

    def forget(self, rel_path: str) -> None:
        """只摘掉记录，不取消定时器；用于定时器已经响过的路径。"""
        self._timers.pop(rel_path, None)


def _threading_timer(delay_ms: int, callback: Callable[[], None]) -> TimerHandle:
    """创建 daemon 定时器，避免拖住进程退出。"""
    timer = threading.Timer(delay_ms / 1000.0, callback)
    timer.daemon = True
    timer.start()
    return timer


# ── 发出去的事件（与对账管线同形状）────────────────────────


def asset_changed_created(row: Mapping[str, Any]) -> dict[str, Any]:
    """构造 created 事件；只在新建了资产行时发出。"""
    return {"type": CHANGE_CREATED, "row": dict(row)}


def asset_changed_updated(row: Mapping[str, Any]) -> dict[str, Any]:
    """构造 updated 事件；携带刷新后重查到的行。"""
    return {"type": CHANGE_UPDATED, "row": dict(row)}


def asset_changed_renamed(row: Mapping[str, Any], old_path: str) -> dict[str, Any]:
    """构造 renamed 事件；同时给出旧路径，画布侧才能完整迁移。"""
    return {"type": CHANGE_RENAMED, "row": dict(row), "old_path": old_path}


def asset_changed_removed(asset_id: Any, path: str) -> dict[str, Any]:
    """构造 removed 事件；形状与对账驱逐事件一致。"""
    return {"type": CHANGE_REMOVED, "id": asset_id, "path": path}




@dataclass(frozen=True)
class UnlinkOutcome:
    """删除 handler 的四格返回值；deleted 表示已排上延迟删除。"""

    deleted: bool
    dev_id: Any = None
    inode: Any = None
    asset_id: Any = None

    @classmethod
    def nothing(cls) -> "UnlinkOutcome":
        """没有对应行时返回的空结果。"""
        return cls(deleted=False)


class RuntimeIgnoreRegistry(Protocol):
    """运行期忽略目录集合的协议；结构匹配即可，不需要继承。"""

    def register_runtime_ignore_dir(self, posix_relative: Any) -> bool:
        """记录需要临时忽略的目录，返回是否为新记录。"""

    def unregister_runtime_ignore_dir(self, posix_relative: Any) -> bool:
        """反注册临时忽略目录，返回是否真的移除。"""


class AssetHandlers:
    """归一化事件到库动作的入口；闸门在调用方外层。"""

    def __init__(
        self,
        vault: Vault,
        emit: Callable[[dict[str, Any]], None],
        *,
        runtime_ignore: RuntimeIgnoreRegistry | None = None,
        now_ms_callable: Callable[[], int] | None = None,
        sleep_callable: Callable[[float], None] | None = None,
        rename_table: PendingRenameTable | None = None,
        deletion_timers: DeferredDeleteTimers | None = None,
    ) -> None:
        self._vault = vault
        self._emit = emit
        # 哨兵目录的持有者。给 `None` 不是"合法配置"，是"这个实例没接监听器"——哨兵那两条
        # handler 会当场 warn（见 `_register_sentinel_dir`），不静默。
        self._runtime_ignore = runtime_ignore
        self._now = now_ms_callable if now_ms_callable is not None else _now_ms
        self._sleep = sleep_callable if sleep_callable is not None else time.sleep
        self.pending_renames = (
            rename_table
            if rename_table is not None
            else PendingRenameTable(now_ms_callable=self._now)
        )
        self.pending_deletions = (
            deletion_timers if deletion_timers is not None else DeferredDeleteTimers()
        )

    # ── 事件入口（写完成/回声/去重闸在本方法外面）─────────────────

    def handle_event(self, event: Any) -> None:
        """按事件 kind 分发：added/deleted/modified/moved。moved 先删后加，保证改名配对顺序。"""
        if not isinstance(event, AssetEvent):
            # 防御：这是回调入口，外层闸、接线方或测试都可能传入错误对象。
            logger.warning("[asset-handlers] not an AssetEvent, dropped: %r", event)
            return
        if event.kind == KIND_ADDED:
            self.handle_vault_add(event.absolute_path, event.posix_relative)
        elif event.kind == KIND_DELETED:
            self.handle_vault_unlink(event.posix_relative)
        elif event.kind == KIND_MODIFIED:
            self.handle_change(event.absolute_path, event.posix_relative)
        elif event.kind == KIND_MOVED:
            # 顺序承重：先记身份（删除侧）再提升（新增侧）。反过来就是"新路径先入册成
            # 新行、旧行 5.5 秒后被删"——同一个文件在库里变成两行，其中一行是幽灵。
            self.handle_vault_unlink(event.posix_relative)
            if event.dest_absolute_path is not None and event.dest_posix_relative is not None:
                self.handle_vault_add(event.dest_absolute_path, event.dest_posix_relative)
        else:
            logger.debug("[asset-handlers] unknown event kind dropped: %r", event.kind)

    # ── watcher 侧两条（哨兵 + stat + 提升）────────────────────────

    def handle_vault_add(self, abs_path: str, posix_relative: str) -> None:
        """新建：哨兵短路 → stat → 清扫并提升改名 → 入册。"""
        sentinel = classify_sentinel_event_path(posix_relative)
        if sentinel is not None:
            self._register_sentinel_dir(sentinel.kind, sentinel.env_root)
            return
        stat_result = self._stat_for_add(abs_path)
        if stat_result is None:
            return
        self.pending_renames.purge_stale()
        pending = self.pending_renames.take_fresh(
            getattr(stat_result, "st_dev", None), getattr(stat_result, "st_ino", None)
        )
        if pending is not None:
            self.handle_rename(pending.rel_path, posix_relative)
            return
        self.handle_add(abs_path, posix_relative)

    def handle_vault_unlink(self, posix_relative: str) -> None:
        """删除：哨兵反注册 → 延迟删除并记录身份。"""
        if posix_relative is not None and os.path.basename(posix_relative) == PYVENV_SENTINEL_FILENAME:
            env_root = os.path.dirname(posix_relative)
            if env_root and env_root != ".":
                self._unregister_sentinel_dir(env_root)
            return
        outcome = self.handle_unlink(posix_relative)
        if not outcome.deleted:
            return
        self.pending_renames.record(outcome.dev_id, outcome.inode, posix_relative)

    # ── 三个 handler ─────────────────────────────────────────────

    def handle_add(self, abs_path: str, posix_relative: str) -> EnrollOutcome:
        """入册；只有新建了资产行才发 created，异常按 rejected 兜底。"""
        try:
            outcome = self._vault.enroll_asset(abs_path)
        except Exception as error:
            logger.error("vault onAdd failed: %s: %s", abs_path, error, exc_info=True)
            return EnrollOutcome.rejected(f"{ENROLL_THREW_PREFIX}{error}")
        if outcome.kind == ENROLL_KIND_REJECTED:
            logger.warning("vault onAdd rejected: %s: %s", abs_path, outcome.reason)
            return outcome
        if outcome.inserted and outcome.record is not None:
            self._emit(asset_changed_created(outcome.record))
        del posix_relative  # 行里的 path 由 enroll 自己归一，事件用的是行上的那一份
        return outcome

    def handle_unlink(self, posix_relative: str) -> UnlinkOutcome:
        """按路径查有效行，排上延迟删除，并返回该行身份。"""
        existing = self._vault.get_by_path(posix_relative)
        if existing is None:
            return UnlinkOutcome.nothing()
        expected_id = existing.get(ROW_FIELD_ID)
        self.pending_deletions.cancel(posix_relative)
        self.pending_deletions.schedule(
            posix_relative, lambda: self._guarded_deferred_delete(posix_relative, expected_id)
        )
        return UnlinkOutcome(
            deleted=True,
            dev_id=existing.get(ASSET_FIELD_DEV_ID),
            inode=existing.get(ASSET_FIELD_INODE),
            asset_id=expected_id,
        )

    def handle_change(self, abs_path: str, posix_relative: str) -> None:
        """改动：按 quickHash 分支刷新指纹，重查后发 updated。"""
        existing = self._vault.get_by_path(posix_relative)
        if existing is None:
            return
        stat_result = self._stat_for_change(abs_path)
        if stat_result is None:
            return
        size = getattr(stat_result, "st_size", None)
        mtime_ms = _mtime_ms(stat_result)
        try:
            quick = _quick_hash(abs_path)
        except Exception as error:
            logger.debug(
                "vault onChange quickHash failed; clearing stale quick_hash and falling back "
                "to size/mtime touch: %s: %s",
                abs_path,
                error,
            )
            quick = None
        asset_id = existing.get(ROW_FIELD_ID)
        if quick is None:
            self._vault.update_fingerprint(
                asset_id,
                {
                    FINGERPRINT_FIELD_SIZE: size,
                    FINGERPRINT_FIELD_MTIME_MS: mtime_ms,
                    FINGERPRINT_FIELD_QUICK_HASH: None,
                },
                self._now(),
            )
        elif existing.get(ROW_FIELD_QUICK_HASH) != quick:
            self._vault.update_fingerprint(
                asset_id,
                {
                    FINGERPRINT_FIELD_SIZE: size,
                    FINGERPRINT_FIELD_MTIME_MS: mtime_ms,
                    FINGERPRINT_FIELD_QUICK_HASH: quick,
                },
                self._now(),
            )
        else:
            self._vault.touch_modified(asset_id, size, mtime_ms)
        refreshed = self._vault.get_by_path(posix_relative)
        if refreshed is None:
            return
        self._emit(asset_changed_updated(refreshed))

    def handle_rename(self, old_rel_path: str, new_rel_path: str) -> None:
        """改名：取消旧路径延迟删除，搬行并发出 renamed。"""
        self.pending_deletions.cancel(old_rel_path)
        existing = self._vault.get_by_path(old_rel_path)
        if existing is None:
            return
        outcome = self._vault.move_row_to_path(old_rel_path, new_rel_path)
        if outcome.kind == ROW_MOVE_KIND_PATH_TAKEN:
            logger.warning(
                "vault onRename updatePath failed (likely UNIQUE collision): %s -> %s",
                old_rel_path,
                new_rel_path,
            )
            return
        if outcome.kind == ROW_MOVE_KIND_NO_SUCH_ROW:
            # `get_by_path` 已经保证有行，这一格是那道保证被破坏时的兜底（两条查法的
            # 差别只在软删过滤上，走到这里说明中间有人把它删了）。
            logger.debug("vault onRename: row vanished before the move: %s", old_rel_path)
            return
        refreshed = self._vault.get_by_path(new_rel_path)
        if refreshed is None:
            return
        self._emit(asset_changed_renamed(refreshed, old_rel_path))

    # ── 延迟删除本体 ─────────────────────────────────────────────

    def _guarded_deferred_delete(self, rel_path: str, expected_id: Any) -> None:
        """定时器回调兜底：异常必须落日志，不能静默丢失。"""
        try:
            self._run_deferred_delete(rel_path, expected_id)
        except Exception as error:
            logger.error("vault deferred delete failed: %s: %s", rel_path, error, exc_info=True)

    def _run_deferred_delete(self, rel_path: str, expected_id: Any) -> None:
        """宽限到点：盘面复核、重试删除，并按结果发 removed。"""
        self.pending_deletions.forget(rel_path)
        still_there = self._vault.get_by_path(rel_path)
        if still_there is None or still_there.get(ROW_FIELD_ID) != expected_id:
            return
        if self._path_is_present(rel_path):
            logger.debug(
                "vault deferred delete skipped: %s is still on disk; keeping row %s",
                rel_path,
                expected_id,
            )
            return
        deleted = False
        last_error: Exception | None = None
        attempts = len(DEFERRED_DELETE_RETRY_DELAYS_MS) + 1
        for attempt in range(attempts):
            try:
                deleted = bool(self._vault.delete_row_by_path(rel_path))
                last_error = None
                break
            except Exception as error:
                last_error = error
                if attempt < len(DEFERRED_DELETE_RETRY_DELAYS_MS):
                    delay_ms = DEFERRED_DELETE_RETRY_DELAYS_MS[attempt]
                    logger.warning(
                        "vault onUnlink delete failed (attempt %d/%d); retrying in %dms: %s: %s",
                        attempt + 1,
                        attempts,
                        delay_ms,
                        rel_path,
                        error,
                    )
                    self._sleep(delay_ms / 1000.0)
        if last_error is not None:
            logger.error(
                "vault onUnlink delete failed after %d attempts; emitting forced 'removed' to "
                "unblock UI: %s: %s",
                attempts,
                rel_path,
                last_error,
            )
            self._emit(asset_changed_removed(expected_id, rel_path))
            return
        if deleted:
            self._emit(asset_changed_removed(expected_id, rel_path))

    def _path_is_present(self, rel_path: str) -> bool:
        """检查路径上是否仍有文件；无法判断时按仍存在处理。"""
        try:
            os.stat(self._vault.workspace_dir / rel_path)
        except (FileNotFoundError, NotADirectoryError):
            return False
        except OSError as error:
            logger.warning(
                "vault deferred delete: stat failed for %s (%s); treating the path as still present",
                rel_path,
                error,
            )
            return True
        return True

    def cancel_all_pending_deletions(self) -> None:
        """取消全部待删除定时器。"""
        self.pending_deletions.cancel_all()

    # ── 内部：哨兵记录与两种 stat ────────────────────────────────

    def _register_sentinel_dir(self, kind: str, env_root: str) -> None:
        """把哨兵目录加入运行时忽略集，并在新记录时告警。"""
        if self._runtime_ignore is None:
            logger.warning(
                "[asset-handlers] sentinel (%s) at %s: no runtime-ignore host wired; "
                "subsequent adds under it will NOT be ignored",
                kind,
                env_root,
            )
            return
        was_registered = self._runtime_ignore.register_runtime_ignore_dir(env_root)
        if was_registered:
            logger.warning(
                "[asset-watcher] sentinel (%s) detected live at %s; subsequent adds will be "
                "ignored (existing enrolls may need restart to clean)",
                kind,
                env_root,
            )

    def _unregister_sentinel_dir(self, env_root: str) -> None:
        """把哨兵目录移出运行时忽略集，并在实际移除时告警。"""
        if self._runtime_ignore is None:
            logger.warning(
                "[asset-handlers] sentinel (python-venv) removed at %s: no runtime-ignore host "
                "wired; nothing to unregister",
                env_root,
            )
            return
        was_registered = self._runtime_ignore.unregister_runtime_ignore_dir(env_root)
        if was_registered:
            logger.warning(
                "[asset-watcher] sentinel (python-venv) removed at %s (pyvenv.cfg unlinked); "
                "subsequent adds will resume normal enrollment",
                env_root,
            )

    def _stat_for_add(self, abs_path: str) -> os.stat_result | None:
        """新增侧 stat：ENOENT 静默忽略，EBUSY 短暂重试，其余告警。"""
        try:
            return os.stat(abs_path)
        except OSError as error:
            error_number = error.errno
            if error_number == errno.ENOENT:
                return None
            if error_number != errno.EBUSY:
                logger.warning(
                    "[asset-watcher] stat failed: path=%s errno=%s msg=%s",
                    abs_path,
                    error_number if error_number is not None else "unknown",
                    error,
                )
                return None
            self._sleep(STAT_BUSY_RETRY_DELAY_MS / 1000.0)
            try:
                return os.stat(abs_path)
            except OSError as retry_error:
                retry_number = retry_error.errno
                if retry_number == errno.ENOENT:
                    return None
                logger.warning(
                    "[asset-watcher] stat retry failed: path=%s errno=%s msg=%s",
                    abs_path,
                    retry_number if retry_number is not None else "unknown",
                    retry_error,
                )
                return None

    def _stat_for_change(self, abs_path: str) -> os.stat_result | None:
        """改动侧 stat：只静默忽略 ENOENT，其余告警，不做 EBUSY 重试。"""
        try:
            return os.stat(abs_path)
        except OSError as error:
            error_number = error.errno
            if error_number != errno.ENOENT:
                logger.warning(
                    "vault onChange stat failed: path=%s errno=%s msg=%s",
                    abs_path,
                    error_number if error_number is not None else "unknown",
                    error,
                )
            return None


__all__ = [
    "CHANGE_CREATED",
    "CHANGE_REMOVED",
    "CHANGE_RENAMED",
    "CHANGE_UPDATED",
    "DEFERRED_DELETE_RETRY_DELAYS_MS",
    "ENROLL_KIND_ENROLLED",
    "ENROLL_KIND_REJECTED",
    "FINGERPRINT_FIELD_MTIME_MS",
    "FINGERPRINT_FIELD_QUICK_HASH",
    "FINGERPRINT_FIELD_SIZE",
    "RENAME_WINDOW_MS",
    "ROW_FIELD_ID",
    "ROW_FIELD_QUICK_HASH",
    "ROW_MOVE_KIND_MOVED",
    "ROW_MOVE_KIND_NO_SUCH_ROW",
    "ROW_MOVE_KIND_PATH_TAKEN",
    "STAT_BUSY_RETRY_DELAY_MS",
    "AssetHandlers",
    "DeferredDeleteTimers",
    "PendingRename",
    "PendingRenameTable",
    "RuntimeIgnoreRegistry",
    "TimerHandle",
    "UnlinkOutcome",
    "asset_changed_created",
    "asset_changed_removed",
    "asset_changed_renamed",
    "asset_changed_updated",
    "rename_key",
]
