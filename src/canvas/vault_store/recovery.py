"""索引自我修复 —— 启动检查、备份与关机前保护。

开库前做文件级检查，开库后验身份；运行期在库健康时备份，关机前再备份一次。
前提是"本进程只有一个 store 实例"：没有第二个写者，也没有跨上下文协商的对端。

## 段图

1. 常量与码表域：身份键、上限、路径名、阶段与结局、reason / fault 码表、
   正则与 errno 容忍集。
2. 数据类型域：路径组、文件身份、画布状态、备份条目、清单、事件，以及内层
   故障与拒启两个错误类型。
3. 事件与报告域：事件载荷、日志出口、detail 防泄漏、错误码翻译、拒启入口。
4. 文件 IO 域：lstat 判型、目录私有化、流式哈希、fsync、原子 JSON 发布。
5. 读写与画布身份域：见证 / 清单读取与归一化、画布路径与历史状态、库内身份
   读取、备份验证连接。
6. 校验域：备份文件的存在性、旁文件、身份与完整性四项检查。
7. 路径、时钟与候选清理域：恢复目录拼接、路径组构建、毫秒时钟、文件身份
   比较、候选清洗。

## 两条路径必须按本仓布局拼

1. **画布文件**：本仓画布在 `<ws>/canvas.json`（工作区根）。若按内部子目录拼，
   `regular_file` 恒 `None` ⇒ 指纹恒 `None` ⇒ "备份前后指纹相等"恒成立 ⇒
   `canvas-changed-during-backup` 闸静默失效。实现一律走
   `resolve_workspace_canvas_path`。
2. **legacy 救场条件**：本仓旧 JSON 库是 `<ws>/vault.json`。若按 `dirname(index)`
   下的 `assets.json` 拼，救场条件恒假 ⇒ 带历史画布的工作区在迁移主路径上被拒。
   实现走 `resolve_legacy_catalog_path`。

## 两格明确不实现

- `index-shutdown-prepared`：依赖关窗前与对端协商出的封条；本仓只有一个 store、
  没有对端 ⇒ 不实现，只保留"关机前备份"这条单向路径
  （`IndexRecovery.prepare_shutdown`）。
- `index-has-live-owner`：依赖同进程多个上下文并存；本仓只有一个 store 实例 ⇒
  不实现。

## 记录差异（每条带理由与撤法）

| # | 差异 | 理由 / 撤法 |
|---|---|---|
| P4-1 | 不做写租约族（锁文件、写 epoch） | 没有第二个写者。撤法 = 出现同一库的第二个 store 实例时补 |
| P4-2 | 剪掉跨族接缝：备份快照状态、回执链、封写者、按回执钉住的备份保护 | 没有对端；`keep` 集合少"被回执钉住的那一份"是记录的行为差异 |
| P4-3 | 候选标记保留 `owner` 字段，写常量 `WRITER_OWNER` | 不保留 ⇒ owner 不是字符串 ⇒ 孤儿备份永远清不掉 ⇒ 上限闸永久开口。撤法 = 改成 `identity` + `file` 两条件式并删字段 |
| P4-4 | 不搬历史上限 4 的旧常量，但 `MAX_RECOVERY_SNAPSHOTS` 仍是 6 | 该常量没有命名路径引用；上限误设成 2 会让第二道闸几乎必抛 |
| P4-5 | `MAX_CANVAS_BYTES` 按"无历史概念的等价物"实现，五条充分条件读本仓画布 | 撤法 = 把 `historical` 换成常量 `False`，同时改 `empty-historical-index` 与 `historical-index-missing` 两处 |
| P4-6 | 备份验证新开短命连接；索引身份一律走 store 的连接 | 备份是另一个文件且可能写模式；撤法 = 让 `VaultStore` 暴露"验文件"口 |
| P4-7 | `phase` / `outcome` / `reason` 全部落常量 | 工程规范 #1 |
| P4-8 | legacy 救场条件读 `<ws>/vault.json` | 与旧 JSON 库的迁移器同一落点；改回 `assets.json` 会让这条闸失效 |
| P4-9 | 两处 defensive 分支：`preserve` 前无身份 ⇒ `recovery-identity-changed`；`_observe` 未绑定时回 `healthy` | `IndexRecovery` 可以被建起来而不 `bind()`；撤法 = 保证 `bind()` 先跑后删两支 |
| P4-10 | 启动闸拆两段：`preflight_index_files`（开库前）＋ `verify_index_identity`（开库后） | `VaultStore.open()` 的 connect 会把缺失库文件建出来（0 B → 4096 B），"库缺"整族会够不到；撤法 = 回到单入口，但"库缺"整族永久不可达 |

## 错误词表

- `fail(...)` 的 16 个 reason：实现 11 个（`REASON_*`）；不实现 5 个——
  `index-shutdown-prepared`、`index-has-live-owner`、`index-write-epoch-unavailable`、
  `index-shutdown-already-preparing`、`index-shutdown-token-mismatch`（都没有对端 /
  写租约）。
- 内层故障（`IndexRecoveryFault`）的 17 个 reason：全部实现（`FAULT_*`）。
- 族外同族 4 个：实现 3 个（`recovery-metadata-too-large` / `unsafe-or-non-file` /
  `unsafe-recovery-directory`）；`Workspace index filename must be a basename` 复用
  `store.py`。
- `report` 侧的 `closed-receipt-unavailable`：不实现（回执链整条剪掉，P4-2）。

## 启动闸拆两段

目标次序是"闸 → 开库 → 迁移 → 绑身份"；闸里唯一要读库内数据的一跳走另开只读
连接，所以整个闸跑在开库之前。本仓 `VaultStore.open()` 是"开库即迁移"，闸挂在
store 上必然后移一格。后移的代价是量出来的：

> `sqlite3.connect` 会把缺失的库文件当场建出来（0 B → 4096 B）⇒
> `regular_file(paths.index)` 恒非 `None` ⇒ "库缺"整族 4 格全部够不到：
> `verified-backup-unavailable` / `index-sidecars-require-recovery` /
> `index-restore-confirmation-required` 降级成 `index-preflight-failed`；
> `historical-index-missing` 与 `empty-historical-index` 翻成静默放行。
> 钉子用例：`test_opening_the_store_erases_the_missing_index_family`。

| 段 | 入口 | 跑在哪 | 判什么 |
|---|---|---|---|
| 开库前 | `preflight_index_files(workspace_dir, filename=…)` → `WorkspaceIndexPaths` | `VaultStore.open()` 之前 | 文件级：见证形状、库存在性、0 字节 × 画布历史、库缺三子分支、legacy 目录＋插件历史、兜底 |
| 开库后 | `verify_index_identity(store, paths)` → `None` | `VaultStore.open()` 之后 | 只判身份：库内 `workspace_meta` 的身份 vs 库外见证 |

两段可分别调用；"什么时候调哪一段"归接线层（本包不接线）。

## 接线次序

```text
workspace_dir = str(canvas_path.parent)
paths = preflight_index_files(workspace_dir)   # ① 开库前段，必须最先跑
store = VaultStore.open(workspace_dir)         # ② 开库
verify_index_identity(store, paths)            # ③ 开库后段
recovery = IndexRecovery(store)                # ④ 状态载体（构造不读库）
identity = recovery.bind()                     # ⑤ 绑身份
recovery.assert_opened()                       # ⑥ 开库后再验
```

- **① 必须先于 ②**：这是拆两段的唯一目的；① 跑在 ② 之后 ⇒ "库缺"整族静默塌掉。
- ① 与 ③ 抛的都是 `WorkspaceIndexRecoveryRequiredError`（拒启类型，带
  `[workspace_database_recovery_required]` marker）⇒ 让它抛，`entry.main` 靠 marker
  翻人话。两段都不吞异常。
- ③ 把唯一那一段只读连接（`index_identity` 读 `store._connection`）留在开库之后 ⇒
  两段都不新开连接（用例 `test_gate_never_opens_a_second_connection_to_the_index`）。
- **② 的另外两个失败类型要一起接**：`MigrationFailedError`（外来 schema 撞表）与
  `SchemaAheadError`（别人的 journal 版本更高）不是拒启类型，它们直接从
  `VaultStore.open()` 里穿出来 —— 见下一条遗留。
- 关机路径：`recovery.prepare_shutdown()` → `store.close()`；非 strict 那一跳用
  `recovery.preserve()`。

## 遗留（本包治不了、记录在账上的两条）

1. **外来 schema 撞表治不了**：这一格要的是"库内 schema 是不是我们的"，而读库内
   schema 只能靠连接——开库前段不许碰库，`VaultStore.open()` 又当场跑迁移 ⇒ 别人的
   `assets` 表把迁移撞死，抛 `MigrationFailedError`（不是拒启类型），开库后段根本没
   机会跑。量过两条数值（用例
   `test_a_foreign_schema_index_dies_inside_migrations_before_any_gate_can_run`）：
   ① 抛 `MigrationFailedError`；② 别人的库里被留下一个空的 `schema_version`。
   **撤法（归 `store.py`）**：`run_migrations` 写 journal 之前先验归属
   （没有我们的 journal 表 / 表结构与运行时对不上 ⇒ 抛拒开类型）。**接线层的临时
   对策**：把 `MigrationFailedError` / `SchemaAheadError` 一并翻成人话。
   曾试过"开库前用 `mode=ro` 探 schema"，两条都不合 ⇒ 不做：① 它是一条到索引的
   连接（破"只有一个 store 实例、一条连接"，用例
   `test_gate_never_opens_a_second_connection_to_the_index` 钉着）；② 在我们自己那种
   WAL 库上真跑会留下 `-wal` / `-shm` 侧车（只读连接照样建 shm）⇒ 也破了"拒启时
   不许往别人库里留东西"。
2. **`VaultStore.open()` 会建库**这一条本身不改（`store.py` 是存储层地盘）：本包的
   对策是"跑在它前面"，不是"让它别建"。
"""

from __future__ import annotations

import errno as errno_module
import hashlib
import json
import logging
import math
import os
import re
import sqlite3
import stat as stat_module
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, NoReturn, Sequence

from canvas import internal_storage
from canvas.vault_store.store import (
    WORKSPACE_ASSET_INDEX_FILENAME,
    VaultStore,
    resolve_workspace_asset_index_path,
)

logger = logging.getLogger(__name__)

# ── ② 常量与码表域：身份 / 上限 / 路径名 / 阶段结局 / reason 与 fault 表 ──

# -- 身份与版本 --
# workspace_meta 里存索引身份的键。
IDENTITY_KEY = "index_recovery.v1.identity"
# 清单格式版本。
MANIFEST_VERSION = 1

# -- 大小与份数上限 --
# 画布大小上限（16 MiB）；只用在 canvas_state。
MAX_CANVAS_BYTES = 16 * 1024 * 1024
# 保留的备份份数。
RETAINED_BACKUPS = 2
# 恢复快照总数上限（6）。上限值必须仍是 6：
# 第二道闸在"清完候选仍 ≥ 上限"时直接抛，误设成 2 会几乎必抛。
MAX_RECOVERY_SNAPSHOTS = 6
# 恢复元数据大小上限（64 KiB）。
MAX_METADATA_BYTES = 64 * 1024
# 流式哈希的块大小（1 MiB）。
HASH_CHUNK_BYTES = 1024 * 1024
# SQLite 三个旁文件后缀。
SQLITE_SIDECARS: tuple[str, ...] = ("-wal", "-shm", "-journal")

# -- 目录与文件名 --
# 恢复目录的目录名就是文件名——这个怪形状保留，它确实是目录不是文件。
RECOVERY_DIR_NAME = "index-recovery"
WITNESS_FILENAME = "identity.json"
MANIFEST_FILENAME = "latest.json"
# 画布文件在**工作区根**（落点理由见模块 docstring「两条路径必须按本仓布局拼」）。
WORKSPACE_CANVAS_FILENAME = "canvas.json"
# 旧 JSON 库在**工作区根**：`<ws>/vault.json`（`vault.py` 的 `VAULT_FILE_NAME`）。
JSON_CATALOG_FILENAME = "vault.json"

# 候选标记里的写者标识。取"保留 owner 字段、写常量"（记录差异 P4-3）：
# 不保留 ⇒ owner 不是字符串 ⇒ 候选永不进清洗集 ⇒ 崩在中途的孤儿备份永远清不掉
# ⇒ 上限闸永久开口。本进程只有一个 store，上一进程留下的标记与本进程同值。
WRITER_OWNER = "standalone-store"

# -- 拒启码（带方括号 marker；消费点靠 marker 把启动失败翻成具名 code）--
WORKSPACE_DATABASE_RECOVERY_REQUIRED_CODE = "workspace_database_recovery_required"
WORKSPACE_DATABASE_RECOVERY_REQUIRED_MARKER = (
    f"[{WORKSPACE_DATABASE_RECOVERY_REQUIRED_CODE}]"
)

# -- 形状正则：UUID / 备份文件名 / sha256 / 候选标记 --
ID_PATTERN = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
BACKUP_PATTERN = re.compile(r"^backup-[0-9a-f-]{36}\.sqlite$")
HASH_PATTERN = re.compile(r"^[0-9a-f]{64}$")
# 候选标记的发现正则：candidate-(backup-<uuid>.sqlite).json。
CANDIDATE_PATTERN = re.compile(r"^candidate-(backup-[0-9a-f-]{36}\.sqlite)\.json$")

# -- 阶段与结局（report 的三个字段取值：phase 两值、outcome 三值）--
PHASE_OPEN = "open"
PHASE_CLOSE = "close"
OUTCOME_BLOCKED = "blocked"
OUTCOME_BACKUP_SAVED = "backup_saved"
OUTCOME_BACKUP_FAILED = "backup_failed"

# -- 观察结论：当前索引观察结果的四种 --
# 唯一的"不用喊"组合 = backup_saved + healthy；healthy 同时是下面四种之一，
# 别把两处混成一个枚举。
REASON_HEALTHY = "healthy"
REASON_INDEX_MISSING = "index-missing"
REASON_INDEX_REPLACED = "index-replaced"
REASON_INDEX_UNREADABLE = "index-unreadable"

# -- 拒启 reason 表（fail(...) 一族）--
# 启动闸 8 个 distinct reason 里本仓实现 6 个
# （index-shutdown-prepared / index-has-live-owner 两格恒不触发，见模块 docstring）。
REASON_EMPTY_HISTORICAL_INDEX = "empty-historical-index"
REASON_VERIFIED_BACKUP_UNAVAILABLE = "verified-backup-unavailable"
REASON_INDEX_SIDECARS_REQUIRE_RECOVERY = "index-sidecars-require-recovery"
REASON_INDEX_RESTORE_CONFIRMATION_REQUIRED = "index-restore-confirmation-required"
REASON_HISTORICAL_INDEX_MISSING = "historical-index-missing"
REASON_INDEX_PREFLIGHT_FAILED = "index-preflight-failed"  # "拒启类型"的保证
REASON_INDEX_IDENTITY_UNAVAILABLE = "index-identity-unavailable"
REASON_INDEX_IDENTITY_CHANGED_DURING_OPEN = "index-identity-changed-during-open"
REASON_INDEX_IDENTITY_CHANGED_BACKUP_PRESERVED = "index-identity-changed-backup-preserved"
REASON_INDEX_SALVAGE_FAILED = "index-salvage-failed"
REASON_INDEX_SHUTDOWN_BACKUP_FAILED = "index-shutdown-backup-failed"

# -- 内层 fault 表（IndexRecoveryFault 一族）--
FAULT_INVALID_RECOVERY_IDENTITY = "invalid-recovery-identity"
FAULT_INVALID_RECOVERY_MANIFEST = "invalid-recovery-manifest"
FAULT_INVALID_RECOVERY_BACKUP_ENTRY = "invalid-recovery-backup-entry"
FAULT_BACKUP_FILE_MISSING = "backup-file-missing"
FAULT_BACKUP_HAS_UNVERIFIED_SIDECARS = "backup-has-unverified-sidecars"
FAULT_DATABASE_IDENTITY_MISMATCH = "database-identity-mismatch"
FAULT_BACKUP_INTEGRITY_FAILED = "backup-integrity-failed"
FAULT_INVALID_DATABASE_IDENTITY = "invalid-database-identity"
FAULT_INDEX_DISAPPEARED_DURING_OPEN = "index-disappeared-during-open"
FAULT_RECOVERY_IDENTITY_CHANGED = "recovery-identity-changed"
FAULT_CANNOT_BACK_UP_OPEN_TRANSACTION = "cannot-back-up-open-transaction"
FAULT_BACKUP_IDENTITY_MISMATCH = "backup-identity-mismatch"
FAULT_RECOVERY_MANIFEST_REQUIRED_BEFORE_PRUNING = (
    "recovery-manifest-required-before-pruning"
)
FAULT_RETAINED_BACKUP_CHECKSUM_MISMATCH = "retained-backup-checksum-mismatch"
FAULT_RECOVERY_CANDIDATES_REQUIRE_ATTENTION = "recovery-candidates-require-attention"
FAULT_CANVAS_CHANGED_DURING_BACKUP = "canvas-changed-during-backup"
FAULT_SHUTDOWN_BACKUP_UNAVAILABLE = "shutdown-backup-unavailable"
FAULT_RECOVERY_METADATA_TOO_LARGE = "recovery-metadata-too-large"
FAULT_UNSAFE_OR_NON_FILE = "unsafe-or-non-file"
FAULT_UNSAFE_RECOVERY_DIRECTORY = "unsafe-recovery-directory"

# -- detail 形状门槛与 errno 容忍集 --
# safe_detail 的形状门槛：只有 kebab-case reason 才外传。
# Why 这是承重件不是装饰：detail 会进日志与错误消息，任意的异常消息可能带路径 / 内容。
_SAFE_DETAIL_PATTERN = re.compile(r"^[a-z][a-z0-9-]{1,79}$")

# 不支持硬链接的 errno 集与目录 sync 容忍的 errno 集。Python 侧按 errno
# 名字取，缺哪个就少哪一条（Windows 上 ENOTSUP 不一定在）。
_UNSUPPORTED_HARDLINK_ERRNOS = frozenset(
    value
    for value in (
        getattr(errno_module, "ENOTSUP", None),
        getattr(errno_module, "EOPNOTSUPP", None),
        getattr(errno_module, "ENOSYS", None),
        getattr(errno_module, "EPERM", None),
    )
    if value is not None
)
_IGNORED_DIRECTORY_SYNC_ERRNOS = frozenset({"EINVAL", "ENOTSUP", "EOPNOTSUPP"})


# ── ③ 数据类型域：值对象一律 frozen、不持有句柄 ──────────────────────


@dataclass(frozen=True)
class WorkspaceIndexPaths:
    """`workspace_index_paths` 拼出来的那一组路径。"""

    root: str
    index: str
    recovery_dir: str
    witness: str
    manifest: str
    filename: str


@dataclass(frozen=True)
class FileIdentity:
    """`_same_file` 比的三格：`dev` / `ino` / `birthtime_ms`。"""

    dev: int
    ino: int
    birthtime_ms: float


@dataclass(frozen=True)
class CanvasState:
    """`canvas_state(root)` 的返回值。

    `plugin_history` 的 `None` = 不可解析：只有"能解析"那一支才返回布尔值
    （(a) 超 16 MiB / (b) JSON 坏 / (c) 顶层不是 record 或 `nodes` 不是数组 三条路
    上它是 `None`；文件不存在那一支同样没有可说的解析结果）。
    """

    content_hash: str | None
    historical: bool
    plugin_history: bool | None = None


@dataclass(frozen=True)
class BackupEntry:
    """manifest 里的一条（归一化结果）。落盘键名与既有清单格式保持一致。"""

    file: str
    sha256: str
    canvas_hash: str | None
    created_at: float


@dataclass(frozen=True)
class RecoveryManifest:
    """`latest.json` 的形状：`{version, identity, backups}`。"""

    version: int
    identity: str
    backups: tuple[BackupEntry, ...]


@dataclass(frozen=True)
class RecoveryEvent:
    """`report(event)` 吃的一个事件对象（不是位置参数序列）。

    序列化成 `{phase, outcome, reason, detail?, errno?}`——`errno` 是事件载荷里的
    字段名，Python 侧字段叫 `error_code`（避开与 `errno` 模块同名）。
    """

    phase: str
    outcome: str
    reason: str
    detail: str | None = None
    error_code: str | None = None


class IndexRecoveryFault(Exception):
    """内层故障类型（共 17 个 reason，全部实现）。

    `str(error)` **就是**那个 reason——`safe_detail` 的形状门槛正是拿消息本身去比的，
    所以这里不能给消息加任何前后缀，否则 detail 恒 `None`。
    """

    def __init__(self, reason: str, cause: BaseException | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        if cause is not None:
            self.__cause__ = cause


class WorkspaceIndexRecoveryRequiredError(Exception):
    """拒启类型：`code` + `reason`，**构造时就喊**。

    消息形状 = `[workspace_database_recovery_required] <reason>[: <detail>]`（marker
    在、detail 走 `safe_detail`）。消费点靠 marker 把启动失败翻成具名 code ——
    **这就是"拒启 ⇒ 就让它抛 ⇒ `entry.main` 翻成人话"那条方案的接点**。
    """

    code = WORKSPACE_DATABASE_RECOVERY_REQUIRED_CODE

    def __init__(self, reason: str, phase: str, cause: BaseException | None = None) -> None:
        detail = safe_detail(cause)
        message = f"{WORKSPACE_DATABASE_RECOVERY_REQUIRED_MARKER} {reason}"
        if detail is not None:
            message = f"{message}: {detail}"
        super().__init__(message)
        self.reason = reason
        self.name = "WorkspaceIndexRecoveryRequiredError"
        report(
            RecoveryEvent(
                phase=phase,
                outcome=OUTCOME_BLOCKED,
                reason=reason,
                detail=detail,
                error_code=_error_code(cause),
            )
        )


# ── ④ 事件与报告域 ────────────────────────────────────────────────────


def _event_payload(event: RecoveryEvent) -> dict[str, Any]:
    """`{phase, outcome, reason}`，detail / errno 有值才带（键序不变）。"""
    payload: dict[str, Any] = {}
    payload["phase"] = event.phase
    payload["outcome"] = event.outcome
    payload["reason"] = event.reason
    if event.detail is not None:
        payload["detail"] = event.detail
    if event.error_code is not None:
        payload["errno"] = event.error_code
    return payload


def report(event: RecoveryEvent) -> None:
    """发出一次恢复事件：唯一静默组合是 backup_saved + healthy，其余一律 warn。

    整段包在 `try/except` 里——连日志自身的失败也被吞：不是偷懒，是"恢复路径不许
    被日志炸掉"。except 里记一条 debug 日志（那个调用本身也在 try 内），免得真出
    问题时无从下手。
    """
    try:
        quiet = event.outcome == OUTCOME_BACKUP_SAVED and event.reason == REASON_HEALTHY
        if not quiet:
            logger.warning("[index-recovery] %s", _dumps(_event_payload(event)))
    except BaseException:  # noqa: BLE001 —— 有意吞掉异常：静默失败是契约，见 docstring
        logger.debug("[index-recovery] report() 自己也失败了", exc_info=True)


def safe_detail(error: BaseException | None) -> str | None:
    """只放行 `^[a-z][a-z0-9-]{1,79}$` 形状的消息，其余回 `None`。

    这是**防泄漏**考虑：`detail` 进日志与错误消息，任意的异常消息可能带路径 / 内容。
    """
    if error is None:
        return None
    message = str(error)
    if _SAFE_DETAIL_PATTERN.fullmatch(message) is None:
        return None
    return message


def _error_code(error: BaseException | None) -> str | None:
    """取错误的符号形态 code：字符串 code 原样，OSError 走 `errno.errorcode` 翻译。

    Python 侧 OSError 的 `errno` 是整数 ⇒ 翻回同名的符号串；日志里 `ENOENT` 比 `2`
    有用得多。
    """
    if error is None:
        return None
    code = getattr(error, "code", None)
    if isinstance(code, str):
        return code
    if not isinstance(error, OSError) or error.errno is None:
        return None
    return errno_module.errorcode.get(error.errno, str(error.errno))


def fail(reason: str, phase: str, cause: BaseException | None = None) -> NoReturn:
    """拒启入口：抛 `WorkspaceIndexRecoveryRequiredError`（构造时就喊）。"""
    raise WorkspaceIndexRecoveryRequiredError(reason, phase, cause)


# ── ⑤ 文件 IO 域 ──────────────────────────────────────────────────────


def regular_file(file: str) -> os.stat_result | None:
    """`lstat` 判普通文件：只有"文件不存在"回 `None`。

    其余情况：符号链接 / 目录 / 设备 ⇒ 抛 `unsafe-or-non-file`；别的 IO 错误 ⇒
    原样抛。★"读不出 ⇒ 当作没有"只在文件不存在那一格成立——JSON 坏、超 64 KiB、
    符号链接三种，最后都靠启动闸的兜底翻成"拒启"。
    """
    try:
        stat_result = os.lstat(file)
    except FileNotFoundError:
        return None
    if stat_module.S_ISLNK(stat_result.st_mode) or not stat_module.S_ISREG(
        stat_result.st_mode
    ):
        raise IndexRecoveryFault(FAULT_UNSAFE_OR_NON_FILE)
    return stat_result


def has_sidecars(file: str) -> bool:
    """三个 SQLite 侧车后缀，`lstat` 存在即真（不要求它是普通文件）。"""
    for suffix in SQLITE_SIDECARS:
        try:
            os.lstat(f"{file}{suffix}")
        except FileNotFoundError:
            continue
        else:
            return True
    return False


def private_directory(root: str, directory: str) -> None:
    """在 `root` 内逐段建目录，每段 mode 0700。

    两道守卫：目录必须住在 `root` 里面（`..` / 绝对路径一律拒），且每一段 `lstat`
    出来必须是目录、不是符号链接 —— 否则 `unsafe-recovery-directory`。
    """
    relative = os.path.relpath(directory, root)
    if relative.startswith("..") or os.path.isabs(relative):
        raise IndexRecoveryFault(FAULT_UNSAFE_RECOVERY_DIRECTORY)
    current = root
    for segment in relative.split(os.sep):
        if not segment:
            continue
        current = os.path.join(current, segment)
        try:
            os.mkdir(current, 0o700)
        except FileExistsError:
            pass
        stat_result = os.lstat(current)
        if stat_module.S_ISLNK(stat_result.st_mode) or not stat_module.S_ISDIR(
            stat_result.st_mode
        ):
            raise IndexRecoveryFault(FAULT_UNSAFE_RECOVERY_DIRECTORY)


def digest_file(file: str) -> str:
    """流式 sha256，1 MiB 一块（`HASH_CHUNK_BYTES`）。

    Why 不整读一把梭：备份可能是几百 MB 的库文件，整读会要一份等大的内存。
    """
    hasher = hashlib.sha256()
    with open(file, "rb") as handle:
        for chunk in iter(lambda: handle.read(HASH_CHUNK_BYTES), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def sync_file(file: str) -> None:
    """以 `r+` 打开文件后 fsync。"""
    descriptor = os.open(file, os.O_RDWR)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def sync_directory(directory: str) -> None:
    """目录 fsync；Windows 直接返回（本平台不支持对目录 fsync）。

    其余平台：`EINVAL` / `ENOTSUP` / `EOPNOTSUPP` 容忍（有些文件系统不支持目录
    fsync），别的错误照抛。
    """
    if sys.platform == "win32":
        return
    descriptor: int | None = None
    try:
        descriptor = os.open(directory, os.O_RDONLY)
        os.fsync(descriptor)
    except OSError as error:
        ignored = errno_module.errorcode.get(error.errno, "")
        if ignored not in _IGNORED_DIRECTORY_SYNC_ERRNOS:
            raise
    finally:
        if descriptor is not None:
            os.close(descriptor)


def _dumps(value: Any) -> str:
    """紧凑 JSON 序列化：无多余空格、不转义非 ASCII（输出 UTF-8 字节）。"""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def publish_json(file: str, value: Any, exclusive: bool = False) -> None:
    """把 `value` 原子地写成 `file`：自带 fsync 与目录同步。

    固定次序：临时文件（`wx` + mode 0600）→ 序列化 → `sync_file(temp)` →
    `exclusive ? link(temp, file) : rename(temp, file)` → `sync_directory(dirname)` →
    `finally` 删临时文件。⇒ 见证 / 清单 / 候选标记**都不需要调用方再 sync**——
    这条次序是承重形状，别省步。

    `exclusive` 的两条路：`os.link`（硬链接，天然 EEXIST）；不支持硬链接的文件系统
    按 errno 清单退化为"独占复制"。
    """
    directory = os.path.dirname(file)
    temp = os.path.join(directory, f"metadata-{uuid.uuid4()}.tmp")
    try:
        payload = _dumps(value)
        descriptor = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as handle:
            handle.write(payload)
        sync_file(temp)
        if not exclusive:
            os.replace(temp, file)
        else:
            try:
                os.link(temp, file)
            except OSError as error:
                if error.errno not in _UNSUPPORTED_HARDLINK_ERRNOS:
                    raise
                _copy_exclusive(temp, file)
                sync_file(file)
        sync_directory(directory)
    finally:
        try:
            os.remove(temp)
        except FileNotFoundError:
            pass


def _copy_exclusive(source: str, target: str) -> None:
    """独占创建目标（`O_EXCL`，目标已存在就抛）+ 逐块复制。"""
    descriptor = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with open(source, "rb") as handle:
            for chunk in iter(lambda: handle.read(HASH_CHUNK_BYTES), b""):
                os.write(descriptor, chunk)
    finally:
        os.close(descriptor)


def json_file(file: str) -> Any | None:
    """读 JSON 文件：只有"文件不存在"回 `None`。

    超 64 KiB ⇒ `recovery-metadata-too-large`；JSON 坏 ⇒ `json.JSONDecodeError`
    直接抛（裸异常穿出去，由启动闸的兜底翻成拒启）。
    """
    stat_result = regular_file(file)
    if stat_result is None:
        return None
    if stat_result.st_size > MAX_METADATA_BYTES:
        raise IndexRecoveryFault(FAULT_RECOVERY_METADATA_TOO_LARGE)
    text = Path(file).read_text(encoding="utf-8")
    return json.loads(text)


def _is_record(value: Any) -> bool:
    """对象判据：Python 侧就是 dict（数组/标量都不算）。"""
    return isinstance(value, dict)


def _is_finite_number(value: Any) -> bool:
    # 有限数字判据。bool 在 Python 里是 int 的子类 ⇒ 显式排除，免得 True 混过
    # "数字"这一关。
    if isinstance(value, bool):
        return False
    return isinstance(value, (int, float)) and math.isfinite(value)


# ── ⑥ 读写与画布身份域 ────────────────────────────────────────────────


def read_witness(paths: WorkspaceIndexPaths) -> str | None:
    """读库外见证里的索引身份；见证文件不在回 `None`。

    形状 fail-closed：record + version == `MANIFEST_VERSION` + identity 是 UUID 串，
    任一不合规抛 `invalid-recovery-identity`。
    """
    value = json_file(paths.witness)
    if value is None:
        return None
    if not _is_record(value):
        raise IndexRecoveryFault(FAULT_INVALID_RECOVERY_IDENTITY)
    identity = value.get("identity")
    if (
        value.get("version") != MANIFEST_VERSION
        or not isinstance(identity, str)
        or ID_PATTERN.fullmatch(identity) is None
    ):
        raise IndexRecoveryFault(FAULT_INVALID_RECOVERY_IDENTITY)
    return identity


def read_manifest(paths: WorkspaceIndexPaths) -> RecoveryManifest | None:
    """读清单并归一化，三步都 fail-closed：读 → 形状校验 → 条目逐项验证。

    形状/版本/身份不对 ⇒ `invalid-recovery-manifest`；条数超 `RETAINED_BACKUPS`
    也不对；每条 entry 任一格不合规 ⇒ `invalid-recovery-backup-entry`。
    **它不做"尽力而为"**。
    """
    raw = json_file(paths.manifest)
    if raw is None:
        return None
    if not _is_record(raw):
        raise IndexRecoveryFault(FAULT_INVALID_RECOVERY_MANIFEST)
    if raw.get("version") != MANIFEST_VERSION:
        raise IndexRecoveryFault(FAULT_INVALID_RECOVERY_MANIFEST)
    identity = raw.get("identity")
    if not isinstance(identity, str) or ID_PATTERN.fullmatch(identity) is None:
        raise IndexRecoveryFault(FAULT_INVALID_RECOVERY_MANIFEST)
    raw_backups = raw.get("backups")
    if not isinstance(raw_backups, list) or len(raw_backups) > RETAINED_BACKUPS:
        raise IndexRecoveryFault(FAULT_INVALID_RECOVERY_MANIFEST)
    entries: list[BackupEntry] = []
    for item in raw_backups:
        if not _is_record(item):
            raise IndexRecoveryFault(FAULT_INVALID_RECOVERY_BACKUP_ENTRY)
        file_name = item.get("file")
        sha256 = item.get("sha256")
        canvas_hash = item.get("canvasHash")
        created_at = item.get("createdAt")
        if not isinstance(file_name, str) or BACKUP_PATTERN.fullmatch(file_name) is None:
            raise IndexRecoveryFault(FAULT_INVALID_RECOVERY_BACKUP_ENTRY)
        if not isinstance(sha256, str) or HASH_PATTERN.fullmatch(sha256) is None:
            raise IndexRecoveryFault(FAULT_INVALID_RECOVERY_BACKUP_ENTRY)
        if canvas_hash is not None and not (
            isinstance(canvas_hash, str) and HASH_PATTERN.fullmatch(canvas_hash)
        ):
            raise IndexRecoveryFault(FAULT_INVALID_RECOVERY_BACKUP_ENTRY)
        if not _is_finite_number(created_at):
            raise IndexRecoveryFault(FAULT_INVALID_RECOVERY_BACKUP_ENTRY)
        entries.append(
            BackupEntry(
                file=file_name,
                sha256=sha256,
                canvas_hash=canvas_hash,
                created_at=created_at,
            )
        )
    return RecoveryManifest(
        version=MANIFEST_VERSION, identity=identity, backups=tuple(entries)
    )


def _entry_payload(entry: BackupEntry) -> dict[str, Any]:
    """manifest 里一条的写侧形状（键序不变）。"""
    return {
        "file": entry.file,
        "sha256": entry.sha256,
        "canvasHash": entry.canvas_hash,
        "createdAt": entry.created_at,
    }


def resolve_workspace_canvas_path(workspace_dir: str | Path) -> str:
    """**本仓**画布文件的路径 = `<ws>/canvas.json`（工作区根）。

    若按内部子目录拼，指纹会恒 `None` ⇒「备份前后指纹相等」恒成立 ⇒
    `canvas-changed-during-backup` 这条闸静默失效。
    见 `create_app`、`Canvas` 与 `entry.main` 的接线。
    """
    return os.path.join(str(workspace_dir), WORKSPACE_CANVAS_FILENAME)


def resolve_legacy_catalog_path(workspace_dir: str | Path) -> str:
    """**本仓**旧 JSON 库的路径 = `<ws>/vault.json`（工作区根）。

    旧布局的候选位置是工作区内的 `assets.json`；本仓旧库在 `<ws>/vault.json`
    （`vault.py` 的 `VAULT_FILE_NAME`，也是迁移器的源文件）。
    ⇒ 按内部子目录拼 ⇒ `legacy` 恒 `None` ⇒ 历史画布的工作区被判
    `historical-index-missing` **拒之门外**（迁移主路径上最贵的一种静默失效）。
    """
    return os.path.join(str(workspace_dir), JSON_CATALOG_FILENAME)


def canvas_fingerprint(workspace_dir: str | Path) -> str | None:
    """画布内容 sha256；没有画布文件回 `None`。

    ⇒ 备份前后各读一次，**两个 `None` 也算相等**（判据就是两次数值不等）——
    这正是"读错路径 ⇒ 闸静默失效"的机制。
    """
    file = resolve_workspace_canvas_path(workspace_dir)
    if regular_file(file) is None:
        return None
    return digest_file(file)


def _node_has_plugin_id(node: Any) -> bool:
    # 三条同时成立：节点是 record、data 是 record、data.pluginId 是非空字符串。
    if not _is_record(node):
        return False
    data = node.get("data")
    if not _is_record(data):
        return False
    plugin_id = data.get("pluginId")
    return isinstance(plugin_id, str) and plugin_id != ""


def _canvas_has_history_traces(value: Mapping[str, Any], plugin_history: bool) -> bool:
    # 历史痕迹五源：pluginHistory；hiddenAssetIds 有非空串；节点自身 assetId；
    # data.assetId；data.path —— 后三者均要求非空字符串。
    if plugin_history:
        return True
    hidden = value.get("hiddenAssetIds")
    if isinstance(hidden, list) and any(
        isinstance(item, str) and item != "" for item in hidden
    ):
        return True
    for node in value["nodes"]:
        if not _is_record(node):
            continue
        asset_id = node.get("assetId")
        if isinstance(asset_id, str) and asset_id != "":
            return True
        data = node.get("data")
        if not _is_record(data):
            continue
        data_asset_id = data.get("assetId")
        if isinstance(data_asset_id, str) and data_asset_id != "":
            return True
        path = data.get("path")
        if isinstance(path, str) and path != "":
            return True
    return False


def canvas_state(workspace_dir: str | Path) -> CanvasState:
    """画布指纹 + "历史状态"。

    文件不在 ⇒ `{hash: None, historical: False}`；有文件时 `historical` 取真只需
    任一条：(a) 大于 `MAX_CANVAS_BYTES`（**只有这一支量尺寸**）、(b) JSON 坏、
    (c) 顶层不是 record 或 `nodes` 不是数组、(d) `pluginHistory`、(e)
    `hiddenAssetIds` / `assetId` / `data.path` 有非空串。
    **`plugin_history` 只在"能解析"那一支返回**。
    """
    file = resolve_workspace_canvas_path(workspace_dir)
    stat_result = regular_file(file)
    if stat_result is None:
        return CanvasState(content_hash=None, historical=False)
    content_hash = digest_file(file)
    if stat_result.st_size > MAX_CANVAS_BYTES:
        return CanvasState(content_hash=content_hash, historical=True)
    try:
        text = Path(file).read_text(encoding="utf-8")
        value = json.loads(text)
    except Exception:  # noqa: BLE001 —— 读不成 / 解析不成**一律**算"历史"
        return CanvasState(content_hash=content_hash, historical=True)
    if not _is_record(value) or not isinstance(value.get("nodes"), list):
        return CanvasState(content_hash=content_hash, historical=True)
    plugin_history = any(_node_has_plugin_id(node) for node in value["nodes"])
    historical = _canvas_has_history_traces(value, plugin_history)
    return CanvasState(
        content_hash=content_hash,
        historical=historical,
        plugin_history=plugin_history,
    )


def _workspace_meta_value(
    connection: sqlite3.Connection, key: str
) -> str | None:
    """读 workspace_meta 的单个值；没有这一行回 `None`。"""
    row = connection.execute(
        "SELECT value FROM workspace_meta WHERE key=?", (key,)
    ).fetchone()
    return row[0] if row is not None else None


def index_identity(store: VaultStore) -> str | None:
    """从 store 的连接读库内身份；不另开连接。"""
    return _workspace_meta_value(store._connection, IDENTITY_KEY)


def _identity_of_connection(connection: sqlite3.Connection) -> str | None:
    """从任意连接读库内身份（备份验证那一跳用）。"""
    return _workspace_meta_value(connection, IDENTITY_KEY)


def _open_verification_connection(file: str, readonly: bool) -> sqlite3.Connection:
    """本模块**唯一**的开库点：只给"被验证的备份文件"用，且用完即关。

    Why 这里必须新开而索引那边不新开：备份验证验的是**另一个文件**（备份本体），
    且 `normalize_backup=True` 那一支要以**写模式**打开（`journal_mode = DELETE`）——
    那件事没法借用索引的连接。索引本身一律走 store 的连接（`index_identity`），
    所以"一条连接"那条守则在**索引**上仍然成立。
    """
    if readonly:
        # 只读 URI 模式：文件不在就抛（不给 SQLite 悄悄建一个空库的机会）。
        return sqlite3.connect(f"{Path(file).as_uri()}?mode=ro", uri=True)
    return sqlite3.connect(file)


# ── ⑦ 校验域 ──────────────────────────────────────────────────────────


def _require_backup_file(file: str) -> None:
    """备份文件必须存在（`regular_file` 判型）。"""
    if regular_file(file) is None:
        raise IndexRecoveryFault(FAULT_BACKUP_FILE_MISSING)


def _require_no_backup_sidecars(file: str) -> None:
    """备份文件不得带未验证的 SQLite 侧车。"""
    if has_sidecars(file):
        raise IndexRecoveryFault(FAULT_BACKUP_HAS_UNVERIFIED_SIDECARS)


def _normalize_backup_journal(connection: sqlite3.Connection) -> None:
    """把备份库的 journal 归一到 DELETE（写模式连接上调用）。"""
    connection.execute("PRAGMA journal_mode = DELETE")


def _require_database_identity(connection: sqlite3.Connection, identity: str) -> None:
    """连接上的库内身份必须与预期一致。"""
    if _identity_of_connection(connection) != identity:
        raise IndexRecoveryFault(FAULT_DATABASE_IDENTITY_MISMATCH)


def _require_quick_check(connection: sqlite3.Connection) -> None:
    """`PRAGMA quick_check` 必须回 `ok`。"""
    if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
        raise IndexRecoveryFault(FAULT_BACKUP_INTEGRITY_FAILED)


def verify_index_file(
    file: str, identity: str, *, full_check: bool, normalize_backup: bool = False
) -> None:
    """校验备份文件：存在、无旁文件、身份相符、quick_check 通过。

    `normalize_backup=True` 时以读写方式打开并把 journal 归一到 DELETE，便于后续
    稳定计算校验和；校验完成后连接立即关闭。
    """
    _require_backup_file(file)
    if full_check:
        _require_no_backup_sidecars(file)
    connection = _open_verification_connection(file, readonly=not normalize_backup)
    try:
        if normalize_backup:
            _normalize_backup_journal(connection)
        _require_database_identity(connection, identity)
        if full_check:
            _require_quick_check(connection)
    finally:
        connection.close()


# ── ⑧ 路径、时钟与候选清理域 ──────────────────────────────────────────


def resolve_workspace_index_recovery_dir(
    workspace_dir: str | Path, filename: str = WORKSPACE_ASSET_INDEX_FILENAME
) -> str:
    """恢复目录 = `<ws>/.stardust/index-recovery/<filename>`。

    ★ `filename` 是**文件名**，于是"恢复目录"看起来像一个 `.sqlite` 文件 —— 连这个
    怪形状一起保留（改名字会让既有工作区里的恢复目录对不上账，而它只是一个字符串）。
    第一句的 `resolve_workspace_asset_index_path` 是库路径守卫的落点。
    """
    resolve_workspace_asset_index_path(workspace_dir, filename)
    recovery_dir = internal_storage.internal_subpath(
        workspace_dir, RECOVERY_DIR_NAME, filename
    )
    return str(recovery_dir)


def workspace_index_paths(
    workspace_dir: str | Path, filename: str = WORKSPACE_ASSET_INDEX_FILENAME
) -> WorkspaceIndexPaths:
    """拼出本工作区的恢复路径组，并按私有目录纪律建目录。

    ⚠️ 两处记录差别：① 这里先做 `realpath`（归一化，消掉 `..` 与符号链接）；工作区
    不存在会先 ENOENT，而 `VaultStore` 已经 `mkdir -p` 过工作区。
    ② 建目录走 `private_directory`，mode 0700。
    """
    root = os.path.realpath(str(workspace_dir))
    index = resolve_workspace_asset_index_path(root, filename)
    recovery_dir = resolve_workspace_index_recovery_dir(root, filename)
    witness = os.path.join(recovery_dir, WITNESS_FILENAME)
    manifest = os.path.join(recovery_dir, MANIFEST_FILENAME)
    paths = WorkspaceIndexPaths(
        root=root,
        index=index,
        recovery_dir=recovery_dir,
        witness=witness,
        manifest=manifest,
        filename=filename,
    )
    private_directory(root, os.path.dirname(index))
    private_directory(root, recovery_dir)
    return paths


def now_ms() -> int:
    """当前毫秒时间戳（manifest entry 的 `createdAt`）。"""
    return int(time.time() * 1000)


def _file_identity(stat_result: os.stat_result) -> FileIdentity:
    """`_same_file` 要比的那三格。

    `st_birthtime` 在 Windows 上 Python 3.12 起可用；取不到就退到 `st_ctime`
    （同一台机器上"文件被换掉"这件事照样抓得住）。
    """
    birthtime = getattr(stat_result, "st_birthtime", None)
    if birthtime is None:
        birthtime = stat_result.st_ctime
    birthtime_ms = float(birthtime) * 1000.0
    return FileIdentity(
        dev=stat_result.st_dev, ino=stat_result.st_ino, birthtime_ms=birthtime_ms
    )


def _same_file(stat_result: os.stat_result, expected: FileIdentity) -> bool:
    """`dev` + `ino` + `birthtime_ms` 三格全同才算同一份文件。"""
    return _file_identity(stat_result) == expected


def prune_recovery_candidates(
    paths: WorkspaceIndexPaths,
    identity: str,
    previous: Sequence[BackupEntry],
    retained: Sequence[BackupEntry],
) -> None:
    """清掉不属于保留集的恢复候选（备份文件 + 候选标记）。

    三个阶段：清点（previous 已登记的候选 + 扫恢复目录补全）→ 保留集 →
    删除候选。清洗条件 = `identity` 相符 ＋ `file` 相符 ＋ `owner` 是字符串。

    ★ `owner` 子句不许省：省掉 ⇒ 孤儿备份永不进清洗集 ⇒ 上限闸（6）永久开口。
    "别的 owner 还活着就不动"那一支在"只有一个 store 实例"下**恒不成立**；
    "认不出的 owner 一律当作不活跃"正是本仓的取值。`keep` 集合只含 manifest 里的
    retained 条目，不额外保护"被回执钉住的那一份"——本仓没有回执链，这是记录在案
    的行为差异。
    """
    # ① 清点：候选表从 previous 起手，再扫恢复目录补全。
    candidates: dict[str, str | None] = {entry.file: None for entry in previous}
    for name in os.listdir(paths.recovery_dir):
        match = CANDIDATE_PATTERN.fullmatch(name)
        if match is None:
            continue
        backup_name = match.group(1)
        marker_path = os.path.join(paths.recovery_dir, name)
        marker = json_file(marker_path)  # JSON 坏就抛（`json_file` 不吞）
        if not _is_record(marker) or not isinstance(marker.get("owner"), str):
            continue
        if marker.get("identity") != identity:
            continue
        if marker.get("file") != backup_name:
            continue
        candidates[backup_name] = marker_path
    # ② 保留集：manifest 里的 retained 条目，一个都不动。
    keep = {item.file for item in retained}
    # ③ 删除候选：不在保留集里的，备份本体与标记一并清掉。
    for backup_name, marker_path in candidates.items():
        if backup_name in keep:
            continue
        target = os.path.join(paths.recovery_dir, backup_name)
        if regular_file(target) is not None:
            os.remove(target)
        if marker_path is None:
            continue
        if regular_file(marker_path) is not None:
            os.remove(marker_path)

# ── 启动闸：拆两段（开库前＝文件级 / 开库后＝身份那格）────────────────────

# 启动闸拆两段：文件级判据必须在开库之前跑。
# 本仓"开库即迁移"（`store.py` 的 `VaultStore.__init__`）⇒ 身份那格只能放
# 在 `sqlite3.connect` 之后；为什么非拆不可（含量过的数值）见模块 docstring。


def _preflight_with_index(
    paths: WorkspaceIndexPaths,
    identity: str | None,
    existing: os.stat_result,
) -> WorkspaceIndexPaths:
    """库文件在时：有见证就交给开库后段；无见证只拦"0 字节＋历史画布"。"""
    if identity is not None:
        return paths
    if existing.st_size != 0:
        return paths
    if canvas_state(paths.root).historical:
        fail(REASON_EMPTY_HISTORICAL_INDEX, PHASE_OPEN)
    return paths


def _reject_missing_index(
    paths: WorkspaceIndexPaths,
    identity: str | None,
    backups: RecoveryManifest | None,
) -> None:
    """库缺且出现见证/清单：按"备份是否可用→旁文件→需确认恢复"顺序拒绝。"""
    manifest_usable = (
        identity is not None and backups is not None and backups.identity == identity
    )
    if not manifest_usable:
        fail(REASON_VERIFIED_BACKUP_UNAVAILABLE, PHASE_OPEN)
    if has_sidecars(paths.index):
        fail(REASON_INDEX_SIDECARS_REQUIRE_RECOVERY, PHASE_OPEN)
    fail(REASON_INDEX_RESTORE_CONFIRMATION_REQUIRED, PHASE_OPEN)


def _preflight_without_index(
    paths: WorkspaceIndexPaths, identity: str | None
) -> WorkspaceIndexPaths:
    """库文件缺：先看备份证据，再看历史画布与旧库是否还在。"""
    state = canvas_state(paths.root)
    backups = read_manifest(paths)
    if identity is not None or backups is not None:
        _reject_missing_index(paths, identity, backups)
    legacy_missing = regular_file(resolve_legacy_catalog_path(paths.root)) is None
    if state.historical and (legacy_missing or state.plugin_history):
        fail(REASON_HISTORICAL_INDEX_MISSING, PHASE_OPEN)
    return paths


def preflight_index_files(
    workspace_dir: str | Path, filename: str = WORKSPACE_ASSET_INDEX_FILENAME
) -> WorkspaceIndexPaths:
    """开库前的文件级启动闸：只读文件系统与库外见证/清单，不开连接、不建库。

    库在时只拦"无见证＋0 字节＋历史画布"；库缺时按备份证据与历史状态分支拒绝。
    返回路径对象供开库后段使用；任何未归类异常统一翻成 `index-preflight-failed`。
    """
    try:
        paths = workspace_index_paths(workspace_dir, filename)
        identity = read_witness(paths)
        existing = regular_file(paths.index)
        if existing is not None:
            return _preflight_with_index(paths, identity, existing)
        return _preflight_without_index(paths, identity)
    except WorkspaceIndexRecoveryRequiredError:
        raise
    except BaseException as error:
        fail(REASON_INDEX_PREFLIGHT_FAILED, PHASE_OPEN, error)


def verify_index_identity(store: VaultStore, paths: WorkspaceIndexPaths) -> None:
    """**开库后段**：只判身份那一跳。

    这一跳要读库内身份；本仓不新开连接（D4），身份从 **store 的连接**上读
    （P4-6）⇒ 它只能跑在开库**之后**，也是整个拆分里“留在后段”的唯一一格。

    身份不符 ⇒ 内层 `database-identity-mismatch`，被兜底翻成 `index-preflight-failed`
    （detail 走 `safe_detail`）；见证缺 ⇒ 直接返回（没有要比的东西，不查库内身份——
    第一次开库的库本来就没有身份行，别自己拦自己）。
    """
    try:
        expected = read_witness(paths)
        if expected is None:
            return
        if index_identity(store) != expected:
            raise IndexRecoveryFault(FAULT_DATABASE_IDENTITY_MISMATCH)
    except WorkspaceIndexRecoveryRequiredError:
        raise
    except BaseException as error:
        fail(REASON_INDEX_PREFLIGHT_FAILED, PHASE_OPEN, error)


# ── 主角：状态机（绑身份 / 备份 / 关机）──────────────────────────────────


class IndexRecovery:
    """索引自我修复的**唯一状态载体**（身份、开库文件与备份状态集中在一个对象上）。

    可用成员（**P5/P6 按这份接线**，没有任何一个返回连接 / 游标）：

    ```text
    IndexRecovery(store: VaultStore)
      ├─ paths -> WorkspaceIndexPaths        （只读；构造时算好，含 mkdir）
      ├─ identity -> str | None             （绑身份之后才有值）
      ├─ bind() -> str                       绑身份
      ├─ assert_opened() -> None             开库后再验
      ├─ current_reason() -> str             healthy/index-missing/index-replaced/index-unreadable
      ├─ preserve(strict=False) -> BackupEntry | None   备份
      └─ prepare_shutdown() -> BackupEntry | None       关机前备份 + query_only=ON（单向版）
    ```

    ★ **启动闸不在这里**：它拆成了两个模块级入口（`preflight_index_files` 开库前段 ＋
    `verify_index_identity` 开库后段），因为**前段必须跑在 `VaultStore.open()` 之前**，
    而这个类的构造要吃一个已经开好的 store。次序见模块 docstring 那张接线清单。

    **Why 是一个类而不是七个自由函数**：这些状态需要一处共同的载体（`_identity` /
    `_opened_file` / `_sealed_backup` / `_sealed_index_hash`），且随绑身份的返回值产生。
    本仓只有一个 store 实例（D5）⇒ 与其发明一个“进程内上下文表”，不如让这个类**就是**
    那一个上下文：`_sealed_backup` 在这里，于是“一个进程一生只备一次”（早退）能成立，
    而不需要全局变量。
    """

    def __init__(self, store: VaultStore) -> None:
        # 构造不读盘也**不查库**：只拼路径
        # （含 `private_directory` 建目录，路径对象在这里一次算好）。
        self._store = store
        self._paths = workspace_index_paths(store.workspace_dir)
        self._identity: str | None = None
        self._opened_file: FileIdentity | None = None
        self._sealed_backup: BackupEntry | None = None
        self._sealed_index_hash: str | None = None
        self._observation_error: BaseException | None = None

    @property
    def paths(self) -> WorkspaceIndexPaths:
        """本工作区的恢复路径组（`<ws>/.stardust/index-recovery/index.sqlite/…`）。"""
        return self._paths

    @property
    def identity(self) -> str | None:
        """库身份（`bind()` 之后才非空）；**不返回任何句柄**，只是一个 UUID 串。"""
        return self._identity

    # -- 绑身份----------------

    def bind(self) -> str:
        """把身份写进库里、把见证发到库外（"身份两边各存一半"）。

        次序：写身份行（事务内）→ 读回 → 校验 UUID → 见证缺才发（排他发布，
        `EEXIST` 放行）→ 见证不符就抛 → 索引消失就抛。整段兜底
        `index-identity-unavailable`。

        写身份那一句包在 `store.write_transaction()` 里（D4 + D6，`BEGIN IMMEDIATE`），
        不依赖连接的自动提交。
        """
        paths = self._paths
        try:
            private_directory(paths.root, paths.recovery_dir)
            proposed = str(uuid.uuid4())
            identity = self._write_identity(proposed)
            identity = self._require_identity_shape(identity)
            self._synchronize_witness(identity)
            opened = self._require_index_present()
            self._identity = identity
            self._opened_file = _file_identity(opened)
            return identity
        except BaseException as error:
            fail(REASON_INDEX_IDENTITY_UNAVAILABLE, PHASE_OPEN, error)

    def _write_identity(self, proposed: str) -> str | None:
        """事务内写身份行并读回（`INSERT OR IGNORE` 保留已有的行）。"""
        with self._store.write_transaction():
            self._store._connection.execute(
                "INSERT OR IGNORE INTO workspace_meta(key,value) VALUES (?,?)",
                (IDENTITY_KEY, proposed),
            )
            return index_identity(self._store)

    def _require_identity_shape(self, identity: str | None) -> str:
        """身份必须是非空 UUID 串。"""
        if not identity or not ID_PATTERN.fullmatch(identity):
            raise IndexRecoveryFault(FAULT_INVALID_DATABASE_IDENTITY)
        return identity

    def _synchronize_witness(self, identity: str) -> None:
        """见证缺才发（排他写，`EEXIST` 放行）；发完核对与库内身份一致。"""
        paths = self._paths
        if read_witness(paths) is None:
            try:
                publish_json(
                    paths.witness,
                    {"version": MANIFEST_VERSION, "identity": identity},
                    True,
                )
            except FileExistsError:
                pass  # EEXIST 放行、其余抛
        if read_witness(paths) != identity:
            raise IndexRecoveryFault(FAULT_DATABASE_IDENTITY_MISMATCH)

    def _require_index_present(self) -> os.stat_result:
        """索引文件必须还在（开库过程中被搬走 ⇒ 拒启）。"""
        opened = regular_file(self._paths.index)
        if opened is None:
            raise IndexRecoveryFault(FAULT_INDEX_DISAPPEARED_DURING_OPEN)
        return opened

    # -- 开库后再验------

    def assert_opened(self) -> None:
        """防"开库的过程中被换掉"：索引不在、或见证与库内身份不符 ⇒ 拒启。

        ⚠️ 本仓在**开库之后、pragma 之前**调它；`VaultStore` 的构造器不含这一跳
        ⇒ 归 **P6** 接线时显式调（见模块 docstring 的次序说明）。
        """
        paths = self._paths
        try:
            if regular_file(paths.index) is None:
                raise IndexRecoveryFault(FAULT_INDEX_DISAPPEARED_DURING_OPEN)
            expected = read_witness(paths)
            if expected is None:
                return
            if index_identity(self._store) != expected:
                raise IndexRecoveryFault(FAULT_DATABASE_IDENTITY_MISMATCH)
        except BaseException as error:
            fail(REASON_INDEX_IDENTITY_CHANGED_DURING_OPEN, PHASE_OPEN, error)

    # -- 观察当前索引-----------

    def current_reason(self) -> str:
        """`healthy` / `index-missing` / `index-replaced` / `index-unreadable`。

        判据是 `same_file` 比 `dev`/`ino`/文件出生时间；出错时把错误记在**私有字段**上，
        由 `report` 取用（`errno` 那一格）。
        """
        return self._observe()

    def _observe(self) -> str:
        self._observation_error = None
        try:
            current = regular_file(self._paths.index)
        except BaseException as error:  # noqa: BLE001 —— 有意吞掉异常
            self._observation_error = error
            return REASON_INDEX_UNREADABLE
        if current is None:
            return REASON_INDEX_MISSING
        if self._opened_file is None:
            # 本仓 defensive 分支：没绑过身份就没有"打开时那一份"可比（正常路径里总有身份）。
            return REASON_HEALTHY
        if _same_file(current, self._opened_file):
            return REASON_HEALTHY
        return REASON_INDEX_REPLACED

    # -- 备份---------------

    def preserve(self, *, strict: bool = False) -> BackupEntry | None:
        """备份：五步 + 两道闸 + 尾部闸。

        `strict=False`＝运行时备份那一跳：库健康时失败**只喊不抛**（返回 `None`）；
        `strict=True`＝关机那一跳：失败一律抛。

        整个备份在 `store.write_lock` 里跑（进程内不许有写者交错），且**必须在事务外**
        （连接在事务中 ⇒ `cannot-back-up-open-transaction`）。
        """
        with self._store.write_lock:
            return self._preserve_locked(strict=strict)

    def _preserve_locked(self, *, strict: bool) -> BackupEntry | None:
        """持锁备份：早退复用 → 预检身份 → 五步落盘 → 事件上报 → 尾部闸。

        五步＝①目录与见证就位 ②确认在事务外 ③锚点校验与候选清洗 ④候选标记＋
        VACUUM INTO＋校验＋fsync ⑤画布指纹核对＋manifest。失败路径只做清理与
        事件上报，是否抛出由 strict 与库状态共同决定。
        """
        paths = self._paths
        # 早退：这个进程已经封过一份备份 ⇒ 按当前身份决定"直接返回"
        # 还是"备份保下了但要喊"（index-identity-changed-backup-preserved）。
        if self._sealed_backup is not None:
            return self._reuse_sealed_backup()

        identity = self._identity or read_witness(paths)
        if not identity:
            # 本仓 defensive 分支（正常路径里身份总有值）：接线层忘了先 `bind()`。
            # 放在 try **外面**：这是接线错误，不该被"非 strict 且库健康 ⇒ 吞掉"那一支盖住。
            raise IndexRecoveryFault(FAULT_RECOVERY_IDENTITY_CHANGED)

        prepared: BackupEntry | None = None
        verified: BackupEntry | None = None
        previous: tuple[BackupEntry, ...] = ()
        target: str | None = None
        candidate: str | None = None
        reason = self._observe()
        try:
            self._prepare_recovery_directory(identity)           # ① 目录与见证就位
            self._require_outside_transaction()                  # ② 备份必须在事务外
            previous = self._admit_previous_snapshots(identity)  # 闸 1：身份与 previous
            self._make_snapshot_room(identity, previous)         # ③ 锚点校验＋清洗；闸 2
            before_canvas = canvas_fingerprint(paths.root)
            file_name, target, candidate = self._candidate_paths()  # ④ 命名先定
            self._publish_candidate(candidate, identity, file_name)  # ④ 候选标记
            self._materialize_snapshot(target, identity)         # ④ VACUUM INTO → 验 → sync
            verified = self._record_snapshot(before_canvas, file_name, target)  # ⑤ 条目
            self._publish_snapshot_manifest(identity, previous, verified)
            prepared = verified
            self._prune_quietly(
                identity, previous, (verified, *previous)[:RETAINED_BACKUPS]
            )
            self._report_backup_saved()
        except BaseException as error:
            self._resolve_failed_backup(
                error, identity, previous, target, candidate, verified, strict=strict
            )
        # 尾闸 1：走完之后再看一眼——非 healthy 且什么都没备下 ⇒ 抛
        reason = self._observe()
        if reason != REASON_HEALTHY and prepared is None:
            fail(REASON_INDEX_SALVAGE_FAILED, PHASE_CLOSE, self._observation_error)
        # 尾闸 2：库被换过 ⇒ 备份（若已备下）保住了，但要喊
        if reason in (REASON_INDEX_REPLACED, REASON_INDEX_UNREADABLE):
            fail(REASON_INDEX_IDENTITY_CHANGED_BACKUP_PRESERVED, PHASE_CLOSE, self._observation_error)
        return prepared

    def _reuse_sealed_backup(self) -> BackupEntry | None:
        """本进程已封过备份：库没被换过就复用；被换过就喊
        `index-identity-changed-backup-preserved`。"""
        paths = self._paths
        reason = self._observe()
        if reason in (REASON_INDEX_REPLACED, REASON_INDEX_UNREADABLE) or (
            reason == REASON_HEALTHY
            and self._sealed_index_hash is not None
            and digest_file(paths.index) != self._sealed_index_hash
        ):
            fail(REASON_INDEX_IDENTITY_CHANGED_BACKUP_PRESERVED, PHASE_CLOSE)
        return self._sealed_backup

    def _prepare_recovery_directory(self, identity: str) -> None:
        """① 目录与见证就位：见证缺则**发**，发完核对身份。"""
        paths = self._paths
        private_directory(paths.root, paths.recovery_dir)
        if read_witness(paths) is None:
            publish_json(
                paths.witness, {"version": MANIFEST_VERSION, "identity": identity}, True
            )
        if read_witness(paths) != identity:
            raise IndexRecoveryFault(FAULT_RECOVERY_IDENTITY_CHANGED)

    def _require_outside_transaction(self) -> None:
        """② 备份必须跑在事务外。"""
        if self._store.in_transaction:
            raise IndexRecoveryFault(FAULT_CANNOT_BACK_UP_OPEN_TRANSACTION)

    def _admit_previous_snapshots(self, identity: str) -> tuple[BackupEntry, ...]:
        """闸 1：manifest 在但身份不符 ⇒ 抛；同段给出 previous。"""
        old_manifest = read_manifest(self._paths)
        if old_manifest is None:
            return ()
        if old_manifest.identity != identity:
            raise IndexRecoveryFault(FAULT_BACKUP_IDENTITY_MISMATCH)
        return old_manifest.backups

    def _make_snapshot_room(self, identity: str, previous: tuple[BackupEntry, ...]) -> None:
        """③ 到上限先验"锚点"再清洗；闸 2：清完仍有 ≥ 上限就停。"""
        if self._count_backups() < MAX_RECOVERY_SNAPSHOTS:
            return
        anchor = previous[0] if previous else None
        if anchor is None:
            raise IndexRecoveryFault(FAULT_RECOVERY_MANIFEST_REQUIRED_BEFORE_PRUNING)
        retained = os.path.join(self._paths.recovery_dir, anchor.file)
        verify_index_file(retained, identity, full_check=True)
        if digest_file(retained) != anchor.sha256:
            raise IndexRecoveryFault(FAULT_RETAINED_BACKUP_CHECKSUM_MISMATCH)
        prune_recovery_candidates(self._paths, identity, previous, (anchor,))
        if self._count_backups() >= MAX_RECOVERY_SNAPSHOTS:
            raise IndexRecoveryFault(FAULT_RECOVERY_CANDIDATES_REQUIRE_ATTENTION)

    def _candidate_paths(self) -> tuple[str, str, str]:
        """④ 本轮备份的文件名、备份目标与候选标记路径（先命名，后发布）。"""
        paths = self._paths
        file_name = f"backup-{uuid.uuid4()}.sqlite"
        target = os.path.join(paths.recovery_dir, file_name)
        candidate = os.path.join(paths.recovery_dir, f"candidate-{file_name}.json")
        return file_name, target, candidate

    def _publish_candidate(self, candidate: str, identity: str, file_name: str) -> None:
        """④ 先落候选标记（排他写）。"""
        publish_json(
            candidate,
            {
                "version": MANIFEST_VERSION,
                "identity": identity,
                "file": file_name,
                "owner": WRITER_OWNER,
            },
            True,
        )

    def _materialize_snapshot(self, target: str, identity: str) -> None:
        """④ VACUUM INTO 落盘 → 全量校验 → fsync。"""
        self._store._connection.execute("VACUUM INTO ?", (target,))
        verify_index_file(target, identity, full_check=True, normalize_backup=True)
        sync_file(target)

    def _record_snapshot(
        self, before_canvas: str | None, file_name: str, target: str
    ) -> BackupEntry:
        """⑤ 备份前后画布指纹必须相等，然后按落盘内容组装条目。"""
        after_canvas = canvas_fingerprint(self._paths.root)
        if before_canvas != after_canvas:
            raise IndexRecoveryFault(FAULT_CANVAS_CHANGED_DURING_BACKUP)
        return BackupEntry(
            file=file_name,
            sha256=digest_file(target),
            canvas_hash=after_canvas,
            created_at=now_ms(),
        )

    def _publish_snapshot_manifest(
        self, identity: str, previous: tuple[BackupEntry, ...], verified: BackupEntry
    ) -> None:
        """⑤ 把新条目排到最前、保留 2 份，写 manifest。"""
        backups = (verified, *previous)[:RETAINED_BACKUPS]
        publish_json(
            self._paths.manifest,
            {
                "version": MANIFEST_VERSION,
                "identity": identity,
                "backups": [_entry_payload(item) for item in backups],
            },
        )

    def _prune_quietly(
        self,
        identity: str,
        previous: tuple[BackupEntry, ...],
        backups: tuple[BackupEntry, ...],
    ) -> None:
        """候选清洗失败只记日志，不打断备份。"""
        try:
            prune_recovery_candidates(self._paths, identity, previous, backups)
        except Exception:  # noqa: BLE001 —— 有意吞掉异常
            logger.warning("index recovery candidate prune failed", exc_info=True)

    def _report_backup_saved(self) -> None:
        """备份成功事件：reason 取观察结果，errno 取观察错误码。"""
        reason = self._observe()
        report(
            RecoveryEvent(
                phase=PHASE_CLOSE,
                outcome=OUTCOME_BACKUP_SAVED,
                reason=reason,
                error_code=_error_code(self._observation_error),
            )
        )

    def _discard_leftovers(self, target: str | None, candidate: str | None) -> None:
        """清掉这一轮留下的半截产物；库不健康时调用方不走这里，留着证据。"""
        for leftover in (target, candidate):
            if leftover is None:
                continue
            try:
                os.remove(leftover)
            except FileNotFoundError:
                pass
            except OSError:  # noqa: BLE001 —— 有意吞掉异常
                logger.warning(
                    "index recovery leftover cleanup failed: %s", leftover, exc_info=True
                )

    def _resolve_failed_backup(
        self,
        error: BaseException,
        identity: str,
        previous: tuple[BackupEntry, ...],
        target: str | None,
        candidate: str | None,
        verified: BackupEntry | None,
        *,
        strict: bool,
    ) -> None:
        """失败路径：尽力清理 → 发失败事件 → 按 strict / 库状态决定是否抛。"""
        reason = self._observe()
        if verified is not None:
            self._prune_quietly(
                identity, previous, (verified, *previous)[:RETAINED_BACKUPS]
            )
        elif reason == REASON_HEALTHY:
            self._discard_leftovers(target, candidate)
        report(
            RecoveryEvent(
                phase=PHASE_CLOSE,
                outcome=OUTCOME_BACKUP_FAILED,
                reason=reason,
                detail=safe_detail(error),
                error_code=_error_code(error) or _error_code(self._observation_error),
            )
        )
        if strict or reason != REASON_HEALTHY:
            fail(REASON_INDEX_SALVAGE_FAILED, PHASE_CLOSE, error)

    def _count_backups(self) -> int:
        """数 `backup-<uuid>.sqlite`（候选清洗与上限判断两处同款计数）。

        ★ `candidate-*.json` **不匹配** `BACKUP_PATTERN` ⇒ 候选标记不会误伤计数。
        """
        return sum(
            1
            for name in os.listdir(self._paths.recovery_dir)
            if BACKUP_PATTERN.fullmatch(name)
        )

    # -- 关机--

    def prepare_shutdown(self) -> BackupEntry | None:
        """关机前：**备份（strict）→ `query_only = ON`** —— 只留单向路径。

        有三样不做（没有对端可协商，见模块 docstring「两格明确不实现」与 P4-2）：
        三方协商口令、额外的封条文件、关闭回执。本仓"封自己" = `query_only = ON`
        ＋随后的关连接。

        幂等：第二遍走 `preserve` 的 `_sealed_backup` 早退 ⇒ 一个进程一生只备一次。
        失败一律翻成 `index-shutdown-backup-failed`，包括内层已经抛出的拒启类型
        （内层拒启类型也这么包）。
        """
        try:
            backup = self.preserve(strict=True)
            if backup is None:
                raise IndexRecoveryFault(FAULT_SHUTDOWN_BACKUP_UNAVAILABLE)
            self._store._connection.execute("PRAGMA query_only = ON")
            self._sealed_index_hash = self._current_index_hash()
            self._sealed_backup = backup
            return backup
        except BaseException as error:
            fail(REASON_INDEX_SHUTDOWN_BACKUP_FAILED, PHASE_CLOSE, error)

    def _current_index_hash(self) -> str | None:
        """当前索引文件的内容哈希；索引已不在 ⇒ `None`。"""
        if regular_file(self._paths.index) is None:
            return None
        return digest_file(self._paths.index)


# 本模块对外**不承诺**任何"顺手"的成员：包顶层 `__init__.py` 由 P1 独家定稿，
# 子仓库一律按模块路径 import：
#     from canvas.vault_store.recovery import IndexRecovery
