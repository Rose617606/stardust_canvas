r"""生成账本的两个写入方（读侧在 `canvas/generation_sweep.py`）。

## 这一件在链上的位置

画布按一下 → `canvas.group_execution` 的 `dispatch_node` → `engines/comfyui_engine`
→ 发活前先过预检 → 发活成功那一刻写两条记录（在途 ＋ 队列）→ 等出活 / 取货
→ 终态按「留 / 清」表收口（留：标相位；清：两条都删）。
读侧（`canvas/generation_sweep.py` 的 `read_active_generation_ownership` /
`read_generation_queue_ownership`）拿它判“这个节点归谁在跑”，孤儿清扫按它决定不清谁。

## 终态收口：留（并标相位）还是清

`settle(handle, RecoveryOutcome(...))`：

| 判词 | 留/清 | 相位 | 判词写到记录里 |
|---|---|---|---|
| `result.ok && assetRecorded` | 清 | — | — |
| 云端成了、本地物化没落地 | 留 | `local_materialization_pending` | `local_transient` |
| 云端可能还在跑（丢了线索 / 取货失败） | 留 | `cloud_pending` | `cloud_transient` / `unknown_after_submit` |
| 判得清的终态（跑挂 / 契约外状态） | 清 | — | — |

留的那条必须标相位——读侧正是按相位判“这条还需不需要人来管”。
队列那张票与在途那条的留/清无关：一张说“这个节点归我”，一张说“我占着一个并发槽”。

## 发活前的预检

`assert_ready_for_submit()`：盘面读得出（任一份 unknown 就不许发活，“refusing cloud submit”）
＋ 两个目录建得出来且可写（`mkdir` ＋ `access(W_OK)`）。第一件复用 `_assert_writable` 与
`begin` / `settle` 同一个判据；第二件是“发完活才发现写不进去，云端那笔算力已经花掉了”。

## 两个文件、两个根

| 文件 | 落点 | 说明 |
|---|---|---|
| 在途账本 | `<工作区根>/.stardust/active-generations.json` | 每个工作区一份 |
| 队列表 | `<队列根>/.stardust/generation-queue.json` | 进程级全局，所有工作区共用 |

两个根不一样：同一个工作区的两条记录住在两棵树下。文件名与目录名从读侧 import
（`ACTIVE_GENERATIONS_FILE` / `GENERATION_QUEUE_FILE` / `GENERATION_QUEUE_DIR`）：
重写一遍就是给“两边漂开”留机会，而漂开的表现是读侧永远读不到。

## 判据复用

写入前那个“这份文件能不能覆盖”的判断直接交给读侧那两个函数：

- `is_active_ownership_record` / `is_queue_ownership_record`——自己新造的那条过不过判据，
  写之前先自查（过了才动盘）；
- `read_active_generation_ownership` / `read_generation_queue_ownership`——盘上那份能不能覆盖，
  `state == "unknown"` 就拒绝写。

Why 必须用同一个判据：读侧见“一条不合判据”的处置是整份快照 → unknown，而 unknown 会让
孤儿清扫谁都不清（fail-closed）。写入方另写一套判据，迟早出现“写得进去、读侧读成 unknown”
——账本看着有内容，清扫却全停。

## 拒绝写入而不是自愈

盘上那份坏了（不是 JSON / 信封不对 / 有一条不合判据）⇒ 抛 `GenerationLedgerError`，
一个字节都不动：那是现场证据。不写＝fail-closed（清扫停摆）；乱写＝把别人的在途记录抹掉。

## 并发策略（两层）

**第 1 层 · 进程内：本实例上的一把 `asyncio.Lock`**，把“读-改-写”整段串起来。
Python 的读-改-写中间有 `await`（读盘走线程池、写盘走 `replace_durably`），两条并发
`begin` 会在 `await` 处交错 ⇒ 后写的把先写的整条覆盖掉。

**第 2 层 · 跨进程：队列表旁边一个锁文件**（`generation-queue.lock`）。

- 内容 `"<pid>\n"`、`O_CREAT|O_EXCL`；抢不到按 50ms 重试、10s 超时后抛。
- 打破别人的锁：装着活 pid ⇒ 等；装着死 pid（`ESRCH`）⇒ 打破；问不出死活（`unknown`，
  如 EPERM/EACCES 那类“活着但发不了信号”）⇒ 与“内容不是 pid”一致：mtime 老过
  `LOCK_STALE_MS`（30s）才打破。
- 三态是锁这一侧独有的要求：把 `unknown` 塌成 `dead` 会删掉别人正握着的锁。
- 只锁队列表，不锁在途账本：在途账本按工作区一份、只走进程内那条链。
- 锁文件建不出来就抛，不做“warn 后无锁继续”的静默降级。

**两条失败路径的残留方向**：`begin` 先写队列表、后写在途账本，第二条失败就把第一条收回来
（两份必须一致）；`finish` / `settle` 反过来先处置在途账本（清 / 标相位）、后清队列表——
在途那条没人会替我们清，队列表那条会被 reader 的死 pid 跳过 ⇒ 残留留在会自愈的那一侧。
`settle` 留的那一格尤其如此：要留的相位先落定，放票失败只留痕。

## 本文件不做的

- 恢复编排本体——本文件只写/标/清。`settle` 留下来的那几格由
  `engines/generation_recovery.py` 的启动轮/周期轮按记录跑 `recover_one`，冷加载回执兜底在
  `engines/generation_receipt_recovery.py`。本文件不自己调度恢复。
- 队列表的并发槽位等待（本仓没有并发槽位缓存）；`running` 僵尸改由
  `prune_stale_queue_records` 显式出口治。
- `placeholder` / `canvasTarget` / `sessionId` 三格：载荷里没有这些身份（本仓载荷只有
  `replace_node_id`），不写假的。
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import os
import time
import uuid
from collections.abc import Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from canvas import internal_storage
from canvas.durable_write import replace_durably
from canvas.files_read_service import js_parse_int
from canvas.generation_sweep import (
    ACTIVE_GENERATIONS_FILE,
    GENERATION_QUEUE_DIR,
    GENERATION_QUEUE_FILE,
    add_generation_queue_record_node_ids,
    default_generation_queue_root,
    is_active_ownership_record,
    is_queue_ownership_record,
    read_active_generation_ownership,
    read_generation_queue_ownership,
)
from canvas.value_semantics import trim_text
from canvas.process_status import (
    PROCESS_STATUS_ALIVE,
    PROCESS_STATUS_DEAD,
    PROCESS_STATUS_UNKNOWN,
    process_status as _process_status,
)

logger = logging.getLogger(__name__)

# ── 两条记录的格（字段逐格见模块 docstring 的位置表）────────────────

# 画布三族的媒体类型（引擎三个入口各认一个）。
# ⚠ 「三族」是**本文件写的**那三族，不是**读侧认得的**那三族：读侧
# `is_active_ownership_record` / `is_queue_ownership_record`（`generation_sweep.py`）
# 对在途那条收**四族**（含 `text`），队列那条才收三族。
# 引擎的三个入口只出这三族，故写入方按三族收窄（有意，见 `_resolve_active_id`）。
MEDIA_TYPE_IMAGE: Final = "image"
MEDIA_TYPE_VIDEO: Final = "video"
MEDIA_TYPE_AUDIO: Final = "audio"
MEDIA_TYPES: Final = frozenset({MEDIA_TYPE_IMAGE, MEDIA_TYPE_VIDEO, MEDIA_TYPE_AUDIO})

# 在途与队列照旧用读侧卡死的版本；终态历史是本仓新增信封，独立从 1 起版。
SCHEMA_VERSION_ACTIVE: Final = 2
SCHEMA_VERSION_QUEUE: Final = 1
SCHEMA_VERSION_HISTORY: Final = 1
GENERATION_HISTORY_FILE: Final = "generation-history.json"
TERMINAL_STATUS_SUCCEEDED: Final = "succeeded"
TERMINAL_STATUS_FAILED: Final = "failed"
TERMINAL_STATUSES: Final = frozenset({TERMINAL_STATUS_SUCCEEDED, TERMINAL_STATUS_FAILED})

# 在途记录的 id ＝ `mediaType:taskId`。
RECORD_ID_SEPARATOR: Final = ":"

# ── 终态收口那两个字段的取值（**读侧收哪几个**是硬边界，写错一个字整份快照变 unknown）──

# 恢复相位三格（读侧 `generation_sweep.py` 的 `is_active_ownership_record` 收那三格）：
# 云端那笔还没回来 / 云端成了但本地没落地 / 要人来。
RECOVERY_PHASE_CLOUD_PENDING: Final = "cloud_pending"
RECOVERY_PHASE_LOCAL_MATERIALIZATION_PENDING: Final = "local_materialization_pending"
RECOVERY_PHASE_NEEDS_USER_ACTION: Final = "needs_user_action"
RECOVERY_PHASES: Final = frozenset(
    {
        RECOVERY_PHASE_CLOUD_PENDING,
        RECOVERY_PHASE_LOCAL_MATERIALIZATION_PENDING,
        RECOVERY_PHASE_NEEDS_USER_ACTION,
    }
)
# 失败判词四格（读侧 `canvas/generation_sweep.py` 的 `is_active_ownership_record` 里那张
# `last_failure_disposition` 集合）。★ 「留 / 清」表里还有 `terminal` / `cancelled` /
# `unknown_before_submit` 三个词，但那几格的处置都是**清掉记录**（不留），
# 所以它们**永远不会**出现在留在盘上的记录里——那三个不在这个集合里是有意的。
DISPOSITION_CLOUD_TRANSIENT: Final = "cloud_transient"
DISPOSITION_LOCAL_TRANSIENT: Final = "local_transient"
DISPOSITION_UNKNOWN_AFTER_SUBMIT: Final = "unknown_after_submit"
DISPOSITION_SHUTDOWN: Final = "shutdown"
FAILURE_DISPOSITIONS: Final = frozenset(
    {
        DISPOSITION_CLOUD_TRANSIENT,
        DISPOSITION_LOCAL_TRANSIENT,
        DISPOSITION_UNKNOWN_AFTER_SUBMIT,
        DISPOSITION_SHUTDOWN,
    }
)

# 队列表状态只收这两个字面量（`generation_sweep.py`）。
QUEUE_STATUS_QUEUED: Final = "queued"
QUEUE_STATUS_RUNNING: Final = "running"

# ★ E-09 那个过滤器（`is_queue_file_record`）认的三张白名单。⚠️ 与读侧那支**不是同一套**
# （读侧 `is_queue_ownership_record` 还看 `workspaceDir` / `placeholderId` / `replaceNodeId`
# / `canvasTarget`，并且要求 id/model/backend 非空）。
QUEUE_FILE_MEDIA_TYPES: Final = ("image", "video", "audio")
QUEUE_FILE_SOURCES: Final = ("canvas", "agent", "canvas_group", "unknown")
QUEUE_FILE_STATUSES: Final = (QUEUE_STATUS_QUEUED, QUEUE_STATUS_RUNNING)

# 在途记录上的**墓碑**字段 `cancelRequestedAt`：写入墓碑时同时把 `updatedAt`
# 抬到「原值与墓碑时间戳中的较大者」。
# ★ 它不是 `cancelTombstones`（那个数组本仓只有 `_empty_envelope` 初始化空数组，
# 没有任何写入方）。
ACTIVE_CANCEL_REQUESTED_AT_KEY: Final = "cancelRequestedAt"

# 队列 `source` 的取值（完整四格见 `QUEUE_FILE_SOURCES`；本文件只写得出 `canvas_group` 与 `unknown`）。
SOURCE_CANVAS_GROUP: Final = "canvas_group"
SOURCE_UNKNOWN: Final = "unknown"
SOURCE_TOOL_CANVAS_EXECUTE_GROUP: Final = "canvas_execute_group"

# 载荷里本文件要读的两格（`group_execution.py`）。
REQUEST_REPLACE_NODE_ID_KEY: Final = "replace_node_id"
REQUEST_SOURCE_TOOL_KEY: Final = "source_tool"

# ── 跨进程锁─────────

QUEUE_LOCK_FILE_NAME: Final = "generation-queue.lock"
LOCK_STALE_MS: Final = 30_000
LOCK_RETRY_INTERVAL_MS: Final = 50
LOCK_RETRY_TIMEOUT_MS: Final = 10_000
# 锁文件装的是 pid 文本，编解码用 utf-8。读它时还要容得下**不是 pid 的内容**
# （别人写的垃圾/坏字节），所以那一处按 ValueError 一并兜住。
LOCK_FILE_ENCODING: Final = "utf-8"

# pid 死活的三态与两平台的判活实现
# （POSIX `os.kill(pid, 0)` / Windows kernel32 ctypes）统一在
# `canvas.process_status`——P-74 的单一事实源；本模块只 import 三态常量与
# `_process_status`，不再自带第二套 ctypes / os.kill。

# 原子写的临时名（同目录，`replace_durably` 只收不带分隔符的名字）。
TMP_NAME_SUFFIX: Final = ".tmp"


class GenerationLedgerError(RuntimeError):
    """账本写入方拒绝写（盘上那份坏了、锁抢不到，或自己要写的记录不合读侧的判据）。"""


@dataclass(frozen=True)
class LedgerHandle:
    """一次生成在账本里的两条身份（在途那条 / 队列那条）——`settle` 按它们各处置。"""

    active_id: str
    queue_id: str
    task_id: str


@dataclass(frozen=True)
class RecoveryOutcome:
    """终态那一刻的判词：在途那条记录**留**还是**清**。

    - `keep_record=False`：清掉（`complete` / `terminal` 两族的出口都落在这里）；
    - `keep_record=True`：留着并在在途那条上标 `recovery_phase` ＋ `failure_disposition`
      （＋ 有就给 `error_code`）。★ 这两格**必须**落在读侧收的取值里，否则整份快照变
      unknown（`generation_sweep.py`）——所以在这里就把关，不等到写盘。

    Why 用一个值对象而不是几个裸参数：判词是"表里的一行"，三个字段是一行的全部；
    分开传等于允许出现"相位是 A、判词是 B"这种表上不存在的组合。
    """

    keep_record: bool
    recovery_phase: str | None = None
    failure_disposition: str | None = None
    error_code: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.keep_record, bool):
            raise ValueError(
                f"keep_record 必须是布尔（实际是 {type(self.keep_record).__name__}）——"
                "它是「留 / 清」那两族的开关，没有第三态"
            )
        if not self.keep_record:
            if (
                self.recovery_phase is not None
                or self.failure_disposition is not None
                or self.error_code is not None
            ):
                raise ValueError(
                    "清掉的那一格不许带恢复相位/判词/错误码：记录都要删了，"
                    "写上去的字段没人再读，留着只会让人以为「清掉也留了痕迹」"
                )
            return
        if self.recovery_phase not in RECOVERY_PHASES:
            raise ValueError(
                f"恢复相位 {self.recovery_phase!r} 不在读侧收的三格里（{sorted(RECOVERY_PHASES)}）"
                "——写下去会让整份快照变 unknown（`generation_sweep.py`）"
            )
        if self.failure_disposition not in FAILURE_DISPOSITIONS:
            raise ValueError(
                f"失败判词 {self.failure_disposition!r} 不在读侧收的四格里"
                f"（{sorted(FAILURE_DISPOSITIONS)}）——同上，写下去就是一份读侧不认的记录"
            )
        if self.error_code is not None and (
            not isinstance(self.error_code, str) or not self.error_code
        ):
            raise ValueError(
                f"错误码要么不给、要么非空字符串（实际是 {self.error_code!r}）——"
                "读侧对 `lastErrorCode` 的判据就是「非空字符串」（`generation_sweep.py`）"
            )


def is_queue_file_record(value: Any) -> bool:
    """**队列表文件自己的那条判据**（E-09 的计数口径）。

    ★ **它不是读侧那支 `is_queue_ownership_record`**（读侧在
    `canvas/generation_sweep.py`）——两者在下面几类记录上会给出**相反**的答案：

    | 格 | 本函数 | 读侧 `is_queue_ownership_record` |
    |---|---|---|
    | `id` / `model` / `backend` 是**空串** | **收**（只要求字符串类型） | 丢（要求非空） |
    | `workspaceDir: ""` | **收**（本判据**不看**这一格） | 丢 |
    | `placeholderId: ""` / `replaceNodeId: ""` | **收**（不看） | 丢 |
    | `canvasTarget` 不合形状 | **收**（不看） | 丢 |
    | `processId: 0` / 小数 / `NaN` | **收**（只要求数值类型） | 丢（要求 > 0 的整数） |

    Why 两套判据并存而不是统一：**读侧**（“这个节点归谁在跑”）要严，
    一条坏的就整份 unknown；**队列汇总自己那份**（“这份文件里有几条活”）只要形状对就算。
    E-09 走的是后者。⚠️ `processId <= 0` 那一格**还会在僵尸清扫
    （`prune_stale_queue_records`）里剪掉**——汇总面 P-344 起同剪
    （`prune_unavailable_queue_records`）；本方法只按本条判据读，不剪。

    容器那一关用 `Mapping` 表达：不是映射一律回 `False`（与「过了对象门、随后死在
    字段判据上」的结果相同）。
    """
    if not isinstance(value, Mapping):
        return False
    return (
        isinstance(value.get("id"), str)
        and isinstance(value.get("model"), str)
        and isinstance(value.get("backend"), str)
        and value.get("mediaType") in QUEUE_FILE_MEDIA_TYPES
        and value.get("source") in QUEUE_FILE_SOURCES
        and value.get("status") in QUEUE_FILE_STATUSES
        and _is_js_number(value.get("enqueuedAt"))
        and _is_js_number(value.get("updatedAt"))
        and _is_js_number(value.get("processId"))
    )


def _is_js_number(value: Any) -> bool:
    """数值判据（队列表那三个数格用的就是它）。

    ★ 与 Python 的 `isinstance(value, (int, float))` **差在布尔**：布尔不算数值 ⇒ 不收。
    `NaN` / `±inf` 都算数值 ⇒ 收（这里没有有限性那道闸——那一闸在剪枝那一侧）。
    """
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _reject_json_constant(name: str) -> Any:
    """给 `json.loads` 的 `parse_constant` 用：**拒绝** `NaN` / `Infinity` / `-Infinity`。

    Why 必须显式拒：这三个**裸字面量**不是合法 JSON——把它们按「整份文件解析失败」
    处置（回空表），而不是让 Python 的默认宽容行为读出那条记录。
    ⇒ 同一份（被手改过的）文件：挂了这个钩子 **0 条**、按默认走会**数出那条**。

    ★ 这是**文件级**的规则，与 `_is_js_number` 的**值级**规则不冲突：值级上 `NaN`
    算数值（本判据收），文件级上那份文件在**解析**那一步就已经失败、根本走不到判据。
    """
    raise ValueError(f"{name} 不是合法 JSON")


def resolve_generation_queue_source(request: Mapping[str, Any] | None) -> str:
    """从载荷判队列记录的 `source`：`source_tool == "canvas_execute_group"` ⇒ `canvas_group`。

    ★ 还有一层**上层来路标识**（网关那一侧记着“这次请求从哪儿来”）——本仓没有那个来路口，
    所以只能落 `unknown`（同 `placeholder_lifecycle` 那一族来路口缺位的处理）。

    ★ **不猜**：载荷里没有“我是画布发的”这层凭证（`source_tool` 是本仓不认识的外部字段，
    值也由发方填）；猜成 `canvas` 就是编一个读侧会信的身份。
    现实中接进本引擎的那条链就是画布群组（`source_tool: "canvas_execute_group"`，
    `group_execution.py`），所以这一条对得上。
    """
    if not isinstance(request, Mapping):
        return SOURCE_UNKNOWN
    if request.get(REQUEST_SOURCE_TOOL_KEY) == SOURCE_TOOL_CANVAS_EXECUTE_GROUP:
        return SOURCE_CANVAS_GROUP
    return SOURCE_UNKNOWN


class GenerationLedger:
    """生成账本的两个写入方（`begin` 写两条、`finish` 清两条）。

    ★ **后来追加的第三个口（A5）**：队列汇总与两条取消用的
    `read_queue_records` / `cancel_queued_by_node_id`（E-10 治**队列表**）与
    `collect_cancellation_records` / `begin_cancellation` / `finish_cancellation`
    （E-11 治**在途账本**，墓碑字段 `cancelRequestedAt`）。两族互不引用，各方法的
    docstring 里写明各自的范围与记录项。

    ★ 两个根都是**注入**的：`workspace_dir` 是工作区根（在途账本挂在它下面），
    `queue_root_dir` 缺省＝`~/StardustCanvas`（`default_generation_queue_root()`，
    与读侧同一个口子）。测试把它指到临时目录，免得真机上那份全局队列表被污染。
    """

    def __init__(
        self,
        *,
        workspace_dir: Path | str | None,
        queue_root_dir: Path | str | None = None,
    ) -> None:
        self.workspace_dir = _resolve_workspace_dir(workspace_dir)
        self.queue_root_dir = _resolve_queue_root_dir(queue_root_dir)
        # 第 1 层并发（见模块 docstring）：本实例的"读-改-写"整段串行。
        self._lock = asyncio.Lock()

    @property
    def active_path(self) -> Path:
        """在途账本写落点：`.stardust`（唯一写目录）。"""
        return internal_storage.internal_subpath(
            self.workspace_dir, ACTIVE_GENERATIONS_FILE, for_write=True
        )

    @property
    def active_read_path(self) -> Path:
        """在途账本读路径：目录级（新目录存在只读新，否则旧）。"""
        return internal_storage.internal_subpath(
            self.workspace_dir, ACTIVE_GENERATIONS_FILE
        )

    @property
    def queue_path(self) -> Path:
        """队列表写落点：全局队列根下的当前写目录。"""
        return internal_storage.internal_subpath(
            self.queue_root_dir, GENERATION_QUEUE_FILE, for_write=True
        )

    @property
    def queue_read_path(self) -> Path:
        """队列表读路径：全局队列根下按目录级选择。"""
        return internal_storage.internal_subpath(
            self.queue_root_dir, GENERATION_QUEUE_FILE
        )

    @property
    def history_path(self) -> Path:
        """终态历史写落点：与在途同一工作区、跟写开关。"""
        return internal_storage.internal_subpath(
            self.workspace_dir, GENERATION_HISTORY_FILE, for_write=True
        )

    @property
    def history_read_path(self) -> Path:
        """终态历史读路径：目录级。"""
        return internal_storage.internal_subpath(
            self.workspace_dir, GENERATION_HISTORY_FILE
        )

    # ── 发活前的预检 ───────────────────────────────────────────────────

    async def assert_ready_for_submit(self) -> None:
        """发活前预检：两份账本读得出，两个落点目录建得出且可写；任一不满足即拒发。

        预检必须在云端提交之前完成：发出去之后才发现账本写不进去，云端那笔算力
        已经花掉了，而没有归属记录的活没人认领。
        """
        async with self._lock:
            await self._assert_writable()
            for directory in (self.active_path.parent, self.queue_path.parent):
                await self._prepare_ledger_directory(directory)

    async def _prepare_ledger_directory(self, directory: Path) -> None:
        """建目录并验可写；任一步失败都 fail-closed。"""
        try:
            await asyncio.to_thread(directory.mkdir, parents=True, exist_ok=True)
        except OSError as exc:
            raise GenerationLedgerError(
                f"生成账本的目录建不出来（{directory}）：{exc}——预检不过就不发活"
            ) from exc
        if not await asyncio.to_thread(os.access, directory, os.W_OK):
            raise GenerationLedgerError(
                f"生成账本的目录不可写（{directory}）：预检不过就不发活——"
                "发完活才发现写不进去，云端那笔算力已经花掉了"
            )

    # ── 写：发活成功那一刻，两条一起写 ──────────────────────────────

    async def begin(
        self,
        *,
        media_type: str,
        backend: str,
        model_id: str,
        task_id: str,
        request: Mapping[str, Any],
    ) -> LedgerHandle:
        """写下"这个节点归我"那两条（在途 ＋ 队列）。

        `task_id` 就是云端给的任务号（本仓＝`comfyui` 的 `prompt_id`），写在
        **发活成功之后**——本文件的调用点照此。
        """
        # 外部输入先校验再处理（工程规范底线第 6 条）：不合判据的输入**一个字节都不写**。
        active_id = _resolve_active_id(media_type=media_type, task_id=task_id)
        _require_non_empty_string(backend, "backend")
        _require_non_empty_string(model_id, "model_id")
        if not isinstance(request, Mapping):
            raise GenerationLedgerError(
                f"生成载荷必须是对象（实际是 {type(request).__name__}）——它整份进账本的 "
                "`request` 那一格，形状不对就写不成一条合判据的记录"
            )
        replace_node_id = _resolve_replace_node_id(request)
        request_payload = dict(request)

        now = _now_ms()
        active_record: dict[str, Any] = {
            "schemaVersion": SCHEMA_VERSION_ACTIVE,
            "id": active_id,
            "mediaType": media_type,
            "backend": backend,
            "taskId": task_id,
            "request": request_payload,
            "startedAt": now,
            "updatedAt": now,
            "attempts": 0,
            "recoveryPhase": RECOVERY_PHASE_CLOUD_PENDING,
        }
        queue_record: dict[str, Any] = {
            # 这条 id 是随机 UUID（`uuid.uuid4().hex`）——它与在途那条 id
            # （`mediaType:taskId`）不是一个东西，所以 handle 里分开存。
            "id": uuid.uuid4().hex,
            "model": model_id,
            "backend": backend,
            "mediaType": media_type,
            "source": resolve_generation_queue_source(request),
            "workspaceDir": os.path.abspath(os.fspath(self.workspace_dir)),
            "request": request_payload,
            "status": QUEUE_STATUS_RUNNING,
            "enqueuedAt": now,
            "updatedAt": now,
            "processId": os.getpid(),
        }
        if replace_node_id is not None:
            queue_record["replaceNodeId"] = replace_node_id
            # ★ 队列表那条**必须**带 `workspaceDir`（上面那格恒在）：读侧对"有节点 id 却没
            # 工作区"的记录直接判整份 unknown（`generation_sweep.py`）。
        # ★ 写盘之前先拿**读侧那两个判据**自查（任务说明第一条）：不过就当场抛，盘上不留痕。
        _require_record(active_record, is_active_ownership_record, "在途账本那条")
        _require_record(queue_record, is_queue_ownership_record, "队列表那条")

        handle = LedgerHandle(
            active_id=active_id, queue_id=queue_record["id"], task_id=task_id
        )
        async with self._lock:
            await self._assert_writable()
            async with _queue_lock(self.queue_path):
                # 先队列表（全局那份），后在途账本：第二条失败就把第一条收回来（见模块 docstring）。
                queue_envelope = self._load_envelope(
                    self.queue_read_path, schema_version=SCHEMA_VERSION_QUEUE
                )
                _upsert_record(queue_envelope, queue_record)
                self._write(self.queue_path, queue_envelope)
                try:
                    active_envelope = self._load_envelope(
                        self.active_read_path, schema_version=SCHEMA_VERSION_ACTIVE
                    )
                    _upsert_record(active_envelope, active_record)
                    self._write(self.active_path, active_envelope)
                except GenerationLedgerError:
                    self._retract_record(
                        self.queue_path,
                        schema_version=SCHEMA_VERSION_QUEUE,
                        record_id=queue_record["id"],
                    )
                    raise
        return handle

    # ── 终态收口：按「留 / 清」表留或清 ──────────────────────────

    async def settle(
        self,
        handle: LedgerHandle,
        outcome: RecoveryOutcome,
        *,
        terminal: Mapping[str, Any] | None = None,
    ) -> None:
        """终态收口：按 `keep_record` 选择留（标相位/判词）或清（两条都删）。

        - 留：在途那条留在盘上并标恢复相位，队列那张票一律放掉；
        - 清：与 `finish` 同一处置，两条都清。

        队列票与在途记录的去留无关；放票失败只留痕，不影响已经定下的在途记录。
        """
        self._require_settle_inputs(handle, outcome)
        if not outcome.keep_record:
            await self.finish(handle, terminal=terminal)
            return
        await self._settle_keep_record(handle, outcome)

    @staticmethod
    def _require_settle_inputs(handle: Any, outcome: Any) -> None:
        """settle 只收 begin 交出的 handle 与构造好的 RecoveryOutcome。"""
        if not isinstance(handle, LedgerHandle):
            raise GenerationLedgerError(
                f"settle 要的是 begin 交出来的 LedgerHandle（实际是 {type(handle).__name__}）"
            )
        if not isinstance(outcome, RecoveryOutcome):
            raise GenerationLedgerError(
                f"settle 要的是 RecoveryOutcome（实际是 {type(outcome).__name__}）——"
                "留/清是表里的一行，不是几个随手传的字段"
            )

    async def _settle_keep_record(
        self, handle: LedgerHandle, outcome: RecoveryOutcome
    ) -> None:
        """先标在途记录，再放队列票；放票失败不影响在途记录。"""
        async with self._lock:
            await self._assert_writable()
            async with _queue_lock(self.queue_path):
                self._mark_active_record(handle, outcome)
                self._release_queue_ticket(handle)

    def _release_queue_ticket(self, handle: LedgerHandle) -> None:
        """放掉队列表那张票；失败只留痕（在途记录已经落定）。"""
        try:
            self._remove_record(
                self.queue_path,
                schema_version=SCHEMA_VERSION_QUEUE,
                record_id=handle.queue_id,
            )
        except GenerationLedgerError:
            logger.warning(
                "队列表那张票放不掉（%s，id=%s）——在途那条已经标好了，"
                "残留的票会被读侧按死 pid 跳过（放票失败只 warn）",
                self.queue_path,
                handle.queue_id,
                exc_info=True,
            )

    def _mark_active_record(self, handle: LedgerHandle, outcome: RecoveryOutcome) -> bool:
        """在途那条记上恢复相位与判词。

        ★ 记录不在就**只留痕、不凭空造**：造一条等于把"谁在跑"编出来（本仓那一句改的是
        内存里已经有的那条记录，不是新建）。返回有没有标上。

        ★ 改完还要过**读侧那个判据**再写：相位/判词写错一个字，整份快照就变 unknown
        ——那比不写更坏（清扫会整片停掉）。
        """
        envelope = self._load_envelope(self.active_read_path, schema_version=SCHEMA_VERSION_ACTIVE)
        for index, existing in enumerate(envelope["records"]):
            if not (isinstance(existing, dict) and existing.get("id") == handle.active_id):
                continue
            updated = dict(existing)
            updated["recoveryPhase"] = outcome.recovery_phase
            updated["lastFailureDisposition"] = outcome.failure_disposition
            updated["lastFailureAt"] = _now_ms()
            updated["updatedAt"] = updated["lastFailureAt"]
            if outcome.error_code is not None:
                updated["lastErrorCode"] = outcome.error_code
            _require_record(updated, is_active_ownership_record, "在途账本那条（标完相位）")
            envelope["records"][index] = updated
            self._write(self.active_path, envelope)
            return True
        logger.error(
            "生成账本里找不到要标相位的那条记录（id=%s）——可能已被别人清掉："
            "**不凭空造一条**（那等于把「谁在跑」编出来）；队列那张票照放",
            handle.active_id,
        )
        return False

    # ── 清：只清自己那两条 ──────────────────────────────────────────

    async def finish(
        self, handle: LedgerHandle, *, terminal: Mapping[str, Any] | None = None
    ) -> None:
        """清掉这次生成的两条记录（**只按 id 清自己的**，别人的原样留着）。

        两条都走 `_remove_record`：按 id 过滤掉自己那一条，别人的原样留着。

        ★ 先清**在途**那条、后清队列表那条：在途那条没人替我们清，队列表那条会被 reader
        按死 pid 跳过（见模块 docstring 的"残留方向"）。
        """
        if not isinstance(handle, LedgerHandle):
            raise GenerationLedgerError(
                f"finish 要的是 begin 交出来的 LedgerHandle（实际是 {type(handle).__name__}）"
                "——按错的身份清就等于清别人的记录"
            )
        async with self._lock:
            await self._assert_writable()
            async with _queue_lock(self.queue_path):
                # Why 先归档再清账：历史写失败时在途仍在，恢复与人工排查都有第二份线索。
                if terminal is not None:
                    self._archive_terminal_record(handle, terminal)
                self._remove_record(
                    self.active_path,
                    schema_version=SCHEMA_VERSION_ACTIVE,
                    record_id=handle.active_id,
                )
                self._remove_record(
                    self.queue_path,
                    schema_version=SCHEMA_VERSION_QUEUE,
                    record_id=handle.queue_id,
                )

    async def read_generation_history(self, task_id: str) -> dict[str, Any] | None:
        """按 taskId 读一条终态记录；查无记录回 None，不把在途记录混进来。"""
        _require_non_empty_string(task_id, "task_id")
        async with self._lock:
            envelope = self._load_envelope(
                self.history_read_path, schema_version=SCHEMA_VERSION_HISTORY
            )
        if envelope.get("schemaVersion") != SCHEMA_VERSION_HISTORY:
            raise GenerationLedgerError(
                f"终态历史的 schemaVersion={envelope.get('schemaVersion')!r}，"
                f"只认 {SCHEMA_VERSION_HISTORY}——不按有效历史读取"
            )
        for record in envelope["records"]:
            if isinstance(record, dict) and record.get("taskId") == task_id:
                return copy.deepcopy(record)
        return None

    def _archive_terminal_record(
        self, handle: LedgerHandle, terminal: Mapping[str, Any]
    ) -> None:
        """把一条在途记录与真实终态合成历史；重复收口按 id 幂等。"""
        terminal_fields = _terminal_fields(terminal)
        history_envelope = self._load_envelope(
            self.history_read_path, schema_version=SCHEMA_VERSION_HISTORY
        )
        if any(
            isinstance(record, dict) and record.get("id") == handle.active_id
            for record in history_envelope["records"]
        ):
            return

        active_envelope = self._load_envelope(
            self.active_read_path, schema_version=SCHEMA_VERSION_ACTIVE
        )
        active = next(
            (
                record
                for record in active_envelope["records"]
                if isinstance(record, dict) and record.get("id") == handle.active_id
            ),
            None,
        )
        if active is None:
            raise GenerationLedgerError(
                f"终态归档找不到在途记录（id={handle.active_id}）——不凭空编一份历史"
            )

        finished_at = _now_ms()
        history_record = copy.deepcopy(active)
        history_record["schemaVersion"] = SCHEMA_VERSION_HISTORY
        history_record["finishedAt"] = finished_at
        history_record["updatedAt"] = finished_at
        history_record.update(terminal_fields)

        node_id = record_node_id(active)
        if node_id is not None:
            history_record["sourceNodeId"] = node_id
            previous_task_id = _previous_task_id(
                history_envelope["records"],
                node_id=node_id,
                started_at=active.get("startedAt"),
            )
            if previous_task_id is not None:
                history_record["previousTaskId"] = previous_task_id

        _upsert_record(history_envelope, history_record)
        self._write(self.history_path, history_envelope)

    # ── 队列汇总与取消（A5 三条路由用到的口）─────────────────────────

    async def read_queue_records(self) -> list[dict[str, Any]]:
        """E-09 的数据源：队列表里那批**合 `is_queue_file_record`** 的记录。

        两处保留：**逐条过滤**（不合判据的那几条丢掉、其余照算，不是整份丢弃）；
        **读不出来／解析不出**（含 ENOENT）⇒ 回空表、**不抛**（GET 不该 500）。

        ★ 判据是 **`is_queue_file_record`**（它的 docstring 里有逐格对照表），
        **不是**读侧那支 `is_queue_ownership_record`——这是**两套判据**，本仓就这么分的。

        ★ **解析那一层也按「整份文件要么可读、要么不可读」处置**：`NaN` / `Infinity` /
        `-Infinity` 三个**裸字面量**不是合法 JSON，遇到就按解析失败处理 ⇒ 空表；
        Python 的 `json.loads` 默认会吃它们 ⇒ 照默认走会读出那条。所以这里挂
        `parse_constant=_reject_json_constant`，让它们落进**下面那个
        `except (OSError, ValueError)`**（出口＝空列表，**不是** 500）。
        """
        exists = await asyncio.to_thread(self.queue_read_path.exists)
        if not exists:
            return []
        try:
            raw = await asyncio.to_thread(self.queue_read_path.read_text, encoding="utf-8")
            parsed = json.loads(raw, parse_constant=_reject_json_constant)
        except (OSError, ValueError) as exc:
            # 与 `_load_envelope` 的“坏账本不许覆盖”**不一致**：这里只是读来汇总，
            # 一个字节都不写——取“warn ＋ 空表”那一侧（ENOENT 连 warn 都不打）。
            logger.warning(
                "队列表读不出来（%s）：%s——按空队列处置",
                self.queue_read_path,
                exc,
            )
            return []
        records = parsed.get("records") if isinstance(parsed, dict) else None
        if not isinstance(records, list):
            return []
        # ⚠️ 本仓不做字段归一，也不做预剪枝：这两步都不在这个读面里
        # （预剪枝 P-344 起由汇总面补；僵尸清扫见 `prune_stale_queue_records`）。
        return [record for record in records if is_queue_file_record(record)]

    async def cancel_queued_by_node_id(self, node_id: str) -> list[dict[str, Any]]:
        """E-10 主支：把队列表里指向该节点的 `queued` 记录**物理删掉**（`running` 一条不碰）。

        四处：**空 id 早退回空表**；**只删 `queued`**；**一条没删就不写盘**；
        删的是记录本身（该文件没有墓碑字段，删了就不见了）。

        ★ 本仓不做取消前的预剪枝（死 pid ＋ 指向终态节点的记录不会被先剪掉，见
        `read_queue_records`）；`running` 僵尸改由 `prune_stale_queue_records` 显式治；
        删完也不清并发槽位缓存——本仓没有并发槽位缓存。

        节点匹配走**读侧**的 `add_generation_queue_record_node_ids`（`canvas/generation_sweep.py`
        的同名函数）：它算出的节点 id 集合就是 `_record_targets_node` 认的那几个口子
        （`placeholderId` / `replaceNodeId` / `canvasTarget` 那三张卡）。
        ⚠️ `canvasTarget` 那一支今天不可达：本文件写的队列记录从不带那一格
        （本文件不写那一格）。
        """
        target = trim_text(node_id) if isinstance(node_id, str) else ""
        if not target:
            return []
        async with self._lock:
            await self._assert_writable()
            async with _queue_lock(self.queue_path):
                envelope = self._load_envelope(
                    self.queue_read_path, schema_version=SCHEMA_VERSION_QUEUE
                )
                cancelled: list[dict[str, Any]] = []
                remaining: list[Any] = []
                for record in envelope["records"]:
                    if (
                        isinstance(record, dict)
                        and record.get("status") == QUEUE_STATUS_QUEUED
                        and _record_targets_node(record, target)
                    ):
                        cancelled.append(record)
                        continue
                    remaining.append(record)
                if not cancelled:
                    # 本仓同一句 warn：没删到 = 这个节点没有排着队的活。
                    logger.warning(
                        "[generation-queue] cancel skipped node=%s reason=not_queued"
                        "",
                        target,
                    )
                    return []
                envelope["records"] = remaining
                self._write(self.queue_path, envelope)
                # 本仓同一句 log——删了几条、删的是哪几条要留痕。
                logger.info(
                    "[generation-queue] cancelled node=%s records=%d ids=%s",
                    target,
                    len(cancelled),
                    ",".join(str(record.get("id")) for record in cancelled),
                )
                return cancelled

    async def collect_cancellation_records(self, node_id: str) -> list[dict[str, Any]]:
        """E-11 第一段（读）：在途账本里指向该节点的记录。

        本文件只读**持久账本**这一半：易失任务表（`volatile_task_ids`）今天没有读者，
        这一格记录为不做。

        匹配判据：占位符 id 等于节点 id，或请求里的 `replace_node_id` 等于节点 id。

        ★ **`schemaVersion` 不是 2 的那支**：

        - `schemaVersion == 1`（legacy 迁移）⇒ **当空文件**，**盘上那份一个字节都不动**；
        - 其它非 2 ⇒ 记成 unknown，并回退到“上一份好状态或空表”；本类没有那份内存副本
          （本类是写入方，不是常驻持有者）⇒ 读成空表，并在日志里留痕。

        两处后果都要认：这两种情况下这个函数回空表 ⇒ 路由走“没有在途记录”那一格
        （201 `cancelled:false`），**不写盘**。

        ★ 这一步是**只读**：不做 unknown 前置拒绝（本仓不做隔离重建——见模块 docstring 的
        “拒绝写入而不是自愈”）。真正的 fail-closed 在下一步的 `begin_cancellation`
        （它的 `_assert_writable` 带同一条读侧判据）。
        """
        target = trim_text(node_id) if isinstance(node_id, str) else ""
        if not target:
            return []
        read_paths = [self.active_read_path]
        matched: list[dict[str, Any]] = []
        seen_ids: set[Any] = set()
        async with self._lock:
            for path in read_paths:
                envelope = self._load_envelope(
                    path, schema_version=SCHEMA_VERSION_ACTIVE
                )
                if envelope.get("schemaVersion") != SCHEMA_VERSION_ACTIVE:
                    logger.warning(
                        "在途账本的 schemaVersion=%r（要 %d）——按空账本读：%s",
                        envelope.get("schemaVersion"),
                        SCHEMA_VERSION_ACTIVE,
                        path,
                    )
                    continue
                for record in envelope["records"]:
                    if not (
                        isinstance(record, Mapping)
                        and _active_record_targets_node(record, target)
                    ):
                        continue
                    record_id = record.get("id")
                    if record_id in seen_ids:
                        continue
                    seen_ids.add(record_id)
                    matched.append(dict(record))
        return matched

    async def begin_cancellation(
        self, records: Sequence[Mapping[str, Any]], *, cancel_requested_at: int | None = None
    ) -> list[str]:
        """E-11 第二段（写）：**先落墓碑**，再把这次要请取消的 taskId 交出去。

        三处：**每条都写**；墓碑是**毫秒时间戳**；`updatedAt` 取**旧值与墓碑的大者**
        （不是直接覆盖）。返回的 taskId 表按**首次出现序**去重。

        ★ 取消拆成三步：`begin_cancellation` →（调用方请云端取消）→
        `finish_cancellation`；落墓碑与请云端取消不在同一个函数里。
        ★ 找不到对应记录 ⇒ **只留痕、不凭空造**（同 `_mark_active_record`）。
        """
        task_ids: list[str] = []
        for record in records:
            if not isinstance(record, Mapping):
                raise GenerationLedgerError(
                    f"要取消的记录必须是对象（实际是 {type(record).__name__}）——"
                    "它要按 id 与账本里那条对上，形状不对就对不上"
                )
            task_id = _require_non_empty_string(record.get("taskId"), "taskId")
            if task_id not in task_ids:
                task_ids.append(task_id)
        tombstone = _now_ms() if cancel_requested_at is None else cancel_requested_at
        record_ids = [
            record.get("id") for record in records if isinstance(record, Mapping)
        ]
        async with self._lock:
            await self._assert_writable()
            envelope = self._load_envelope(
                self.active_read_path, schema_version=SCHEMA_VERSION_ACTIVE
            )
            wrote = False
            for record_id in record_ids:
                for index, existing in enumerate(envelope["records"]):
                    if not (isinstance(existing, dict) and existing.get("id") == record_id):
                        continue
                    updated = dict(existing)
                    updated[ACTIVE_CANCEL_REQUESTED_AT_KEY] = tombstone
                    # updatedAt 取「盘上那条的值」与「墓碑时间戳」中的较大者：盘上那条的
                    # updatedAt 一定是个数（`is_active_ownership_record` 的判据）。
                    updated["updatedAt"] = max(existing["updatedAt"], tombstone)
                    # 与 `_mark_active_record` 同一条规矩：改完还要过**读侧判据**再写。
                    _require_record(
                        updated, is_active_ownership_record, "在途账本那条（落墓碑后）"
                    )
                    envelope["records"][index] = updated
                    wrote = True
                    break
                else:
                    logger.error(
                        "生成账本里找不到要落墓碑的那条记录（id=%s）——可能已被别人清掉："
                        "**不凭空造一条**（那等于把「谁在跑」编出来）",
                        record_id,
                    )
            if wrote:
                self._write(self.active_path, envelope)
        return task_ids

    async def finish_cancellation(self, task_ids: Sequence[str]) -> list[str]:
        """E-11 第三段（写）：**确认成功**的那些 taskId ⇒ 把它们的记录从账本里删掉。

        **没确认的留着**（带墓碑，重启后由恢复路径接住）。

        Why 一次读、一次写（而不是逐 id 调 `_remove_record`）：`_remove_record` 每调一次
        就整份读-改-写一遍，删 N 条就是 N 轮盘面 I/O（工程规范底线第 8 条：不在循环里
        做 I/O）。可观察结果相同：台账里那些行一并消失。
        """
        confirmed = [task_id for task_id in task_ids if isinstance(task_id, str) and task_id]
        if not confirmed:
            return []
        targets = set(confirmed)
        async with self._lock:
            await self._assert_writable()
            envelope = self._load_envelope(
                self.active_read_path, schema_version=SCHEMA_VERSION_ACTIVE
            )
            removed: list[str] = []
            remaining: list[Any] = []
            for record in envelope["records"]:
                if isinstance(record, dict) and record.get("taskId") in targets:
                    removed.append(str(record.get("id")))
                    continue
                remaining.append(record)
            if not removed:
                return []
            envelope["records"] = remaining
            self._write(self.active_path, envelope)
            logger.info(
                "[generate] canvas generation cancelled records=%d ids=%s",
                len(removed),
                ",".join(removed),
            )
            return removed

    # ── 盘面：读前判、写要原子 ──────────────────────────────────────

    async def _assert_writable(self) -> None:
        """两个文件都得是"读侧认得出的"状态，否则拒绝写（判据复用，见模块 docstring）。

        ★ 这一步在**任何写之前**跑，而且两个文件一起跑：一份坏了就两条记录都不写
        （写一半＝读侧两个快照互相矛盾）。`absent`（还没有这个文件）是合法状态——
        第一次写就会把它建出来。
        """
        active = await read_active_generation_ownership(self.workspace_dir)
        if active.state == "unknown":
            raise GenerationLedgerError(
                f"在途账本读侧判了 unknown（{self.active_read_path}）——不许覆盖：那是现场证据，"
                "而且读侧见 unknown 会停掉孤儿清扫（`generation_sweep.py`），"
                "覆盖它等于把停摆的原因一起抹掉"
            )
        queue = await read_generation_queue_ownership(
            workspace_base_dir=self.workspace_dir, queue_root_dir=self.queue_root_dir
        )
        if queue.state == "unknown":
            raise GenerationLedgerError(
                f"队列表读侧判了 unknown（{self.queue_read_path}）——同一把尺子，拒绝写"
                "（`generation_sweep.py`）"
            )

    def _load_envelope(self, path: Path, *, schema_version: int) -> dict[str, Any]:
        """读一份信封；文件不在就新建一份空的。

        跑完 `_assert_writable` 之后，盘上那份的**每一条记录都已经过了读侧的判据**
        （一条不过，读侧就整份 unknown 了）——所以这里只管把载荷原样读出来，
        保住别人的记录，不做第二遍校验。
        """
        if not path.exists():
            return _empty_envelope(schema_version=schema_version)
        try:
            raw = path.read_text(encoding="utf-8")
            parsed = json.loads(raw)
        except (OSError, ValueError) as exc:
            # 与 `_assert_writable` 之间隔着几毫秒，别人可能刚好写坏/删掉它——
            # 读不出来就照"坏账本"处置（禁止静默失败，工程规范底线第 7 条）。
            raise GenerationLedgerError(
                f"生成账本读不出来（{path}）：{exc}——刚判过可写，说明这几毫秒里有人动过它，"
                "按坏账本处置：不写"
            ) from exc
        if not isinstance(parsed, dict) or not isinstance(parsed.get("records"), list):
            raise GenerationLedgerError(
                f"生成账本的信封不对（{path}）：要是对象且带 records 数组，实际是 "
                f"{type(parsed).__name__}——拒绝覆盖"
            )
        return parsed

    def _write(self, path: Path, envelope: Mapping[str, Any]) -> None:
        """原子且耐久地落盘（临时文件 ＋ fsync ＋ rename，走 `durable_write` 那一份骨架）。

        Why 不裸 `write_text`：半截的账本读侧判 unknown ⇒ 孤儿清扫停摆；而且读写双方
        可能在不同的进程里，`rename` 是唯一能让读侧"要么看到旧的、要么看到新的"的手段。
        """
        body = json.dumps(envelope, ensure_ascii=False, indent=2).encode("utf-8")
        try:
            replace_durably(
                path,
                lambda handle: handle.write(body),
                tmp_name=f".{path.name}{TMP_NAME_SUFFIX}",
            )
        except OSError as exc:
            raise GenerationLedgerError(f"生成账本写盘失败（{path}）：{exc}") from exc

    def _remove_record(self, path: Path, *, schema_version: int, record_id: str) -> bool:
        """按 id 抹掉一条（没抹到就不写盘）。"""
        envelope = self._load_envelope(path, schema_version=schema_version)
        if not path.exists():
            return False
        records = envelope["records"]
        remaining = [
            record
            for record in records
            if not (isinstance(record, dict) and record.get("id") == record_id)
        ]
        if len(remaining) == len(records):
            return False
        envelope["records"] = remaining
        self._write(path, envelope)
        return True

    def _retract_record(self, path: Path, *, schema_version: int, record_id: str) -> None:
        """把刚写下去的那条收回来（第二条写失败时的补偿）。

        ★ 这一步自己也失败的话**只记日志不抛**：原异常必须活着带出去（它才是"为什么没写成"
        的判词），而残留的那条队列表记录会被 reader 按死 pid 跳过（自愈的一侧）。
        """
        try:
            self._remove_record(path, schema_version=schema_version, record_id=record_id)
        except GenerationLedgerError:
            logger.error(
                "生成账本补偿失败：第二条记录没写成，队列表里那条也收不回来（%s）——"
                "它会被读侧按死 pid 跳过，但本进程活着期间仍算「这个节点归我」",
                path,
                exc_info=True,
            )


    # ── 在途账本读面（E-20 任务查询口用到的口）────────────────────────

    # ★ 这一节放在**类体最后**（不是紧挨着 `read_queue_records`）：本包对账本只许
    # 「新增」——插在类中间会把别处引用本文件的 `generation_ledger.py:<行号>` 位置
    # 整体推走（`tests/server/test_generation_queue_routes.py` 那处就会变假话），
    # 而那些文件不在本包允许清单里、改不了。放末尾 ⇒ 既有引用一个都不动。

    async def read_active_records(self) -> list[dict[str, Any]]:
        """E-20 的数据源：在途账本里那批记录。

        三处行为 ＋ 两处记录的分叉：

        - **文件不在 ⇒ 空表**（第一次写之前它就是“还没有这份文件”）；
        - **读不出来／解析不出 ⇒ 空表 ＋ 留痕、不抛**：本类没有那份「上一份好状态」的
          内存副本（本类是写入方，不是常驻持有者）⇒ 一律空表。**GET 不该 500**，
          与 `read_queue_records` 同一个判据；★ 与写侧的“坏账本拒绝覆盖”**不一致**
          （那里一个字节都不许写，这里一个字节都不写）。
        - **`schemaVersion != 2` ⇒ 空表 ＋ 留痕**：v1 当空文件，其余非 2 也回空表
          （同 `collect_cancellation_records`）。
        - ★ **逐条原样、不替读侧判合规**：本方法回的就是文件里那批 records，
          过滤在读侧那几个 reader 里（`read_active_generation_ownership` 见一条不合判据就
          整份 unknown）——本方法不重判，由调用方自己挑那一条。
        - ★ 一处**防御性**分叉：一条记录不是对象时**丢掉并留痕**——若把它原样交出去，
          调用方按 `taskId` 挑那一格时会当场抛 ⇒ 500；工程规范底线第 5／7 条，方向取
          “答查不到”（fail-safe）而不是整条路由 500。

        读盘走本实例那把锁（与 `collect_cancellation_records` 同一把）：本类的
        "读-改-写"整段串行，纯读也走它，免得读到本进程另一条任务写了一半的那一版。
        """
        async with self._lock:
            exists = await asyncio.to_thread(self.active_read_path.exists)
            if not exists:
                return []
            try:
                raw = await asyncio.to_thread(self.active_read_path.read_text, encoding="utf-8")
                parsed = json.loads(raw, parse_constant=_reject_json_constant)
            except (OSError, ValueError) as exc:
                logger.warning(
                    "在途账本读不出来（%s）：%s——按空账本处置（查询口不该 500）",
                    self.active_read_path,
                    exc,
                )
                return []
        is_envelope = (
            isinstance(parsed, dict) and parsed.get("schemaVersion") == SCHEMA_VERSION_ACTIVE
        )
        if not is_envelope:
            logger.warning(
                "在途账本的信封不对（%s）：schemaVersion=%r（要 %d）⇒ 按空账本读",
                self.active_read_path,
                parsed.get("schemaVersion") if isinstance(parsed, dict) else None,
                SCHEMA_VERSION_ACTIVE,
            )
            return []
        records = parsed.get("records")
        if not isinstance(records, list):
            logger.warning(
                "在途账本的 records 不是数组（%s）：实际是 %s——按空账本读",
                self.active_read_path,
                type(records).__name__,
            )
            return []
        kept: list[dict[str, Any]] = []
        for record in records:
            if isinstance(record, dict):
                kept.append(record)
                continue
            logger.warning(
                "在途账本里有一条不是对象的记录（%s）：%r——丢掉它"
                "（查询口取「答查不到」那一侧：fail-safe）",
                self.active_read_path,
                record,
            )
        return kept

    # ── 队列僵尸清扫（e1 审计；追加在类尾，避免推走既有位置）──────

    async def prune_stale_queue_records(self, *, dry_run: bool = True) -> QueuePruneResult:
        """清掉 running、workspaceDir 不存在且 processId 确定已死的队列僵尸记录。

        安全边界：只认 running；workspaceDir 缺省/空串/相对路径、目录真实存在、
        进程活着或判活 unknown，一律保留。dry_run 也走同一把锁与可写闸；没有候选
        时不写盘。
        """
        if not isinstance(dry_run, bool):
            raise GenerationLedgerError(
                f"dry_run 必须是布尔（实际是 {type(dry_run).__name__}）——"
                "删不删是二选一，没有第三态"
            )
        async with self._lock:
            await self._assert_writable()
            async with _queue_lock(self.queue_path):
                return await self._prune_queue_locked(dry_run=dry_run)

    async def _prune_queue_locked(self, *, dry_run: bool) -> QueuePruneResult:
        """锁内读信封、整批判定，再按 dry_run 决定是否落盘。"""
        envelope = self._load_envelope(
            self.queue_read_path, schema_version=SCHEMA_VERSION_QUEUE
        )
        # stat 与进程判活都是阻塞系统调用：整批丢线程池，不在事件循环上逐条问。
        candidates, remaining = await asyncio.to_thread(
            _partition_stale_queue_records, envelope["records"]
        )
        if not candidates:
            return QueuePruneResult(dry_run=dry_run, candidates=candidates, removed=0)
        if dry_run:
            return QueuePruneResult(dry_run=True, candidates=candidates, removed=0)
        self._write_pruned_queue(
            envelope, remaining, removed_count=len(candidates)
        )
        return QueuePruneResult(dry_run=False, candidates=candidates, removed=len(candidates))

    def _write_pruned_queue(
        self,
        envelope: dict[str, Any],
        remaining: Sequence[Any],
        *,
        removed_count: int,
    ) -> None:
        """把保留记录写回队列文件，并留下删除条数。"""
        envelope["records"] = remaining
        self._write(self.queue_path, envelope)
        logger.info(
            "[generation-queue] pruned stale running records=%d",
            removed_count,
        )

    # ── 恢复编排的三个写口（追加在类尾，保住既有行号位置）─────────────────

    # 为什么要追加在类**最后**：本文件被别处按 `generation_ledger.py:<行号>` 引用位置
    # （`tests/server/test_generation_queue_routes.py` 等），插在类中间会把那些位置整体推走。
    # 与 `read_active_records` 那一节同一条规矩。

    async def mark_attempt(self, record_id: str) -> dict[str, Any] | None:
        """`attempts` 自增。

        记录不在 ⇒ 什么都不做、回 `None`，**不凭空造**。

        ★ 改完过读侧判据再写（与 `_mark_active_record` 同一个判据）：`attempts` 不是
        非负数会让整份快照变 unknown，孤儿清扫随之停摆。
        """
        if not isinstance(record_id, str) or not record_id:
            raise GenerationLedgerError(
                f"mark_attempt 要一个非空记录 id（实际是 {record_id!r}）"
            )
        async with self._lock:
            await self._assert_writable()
            envelope = self._load_envelope(
                self.active_read_path, schema_version=SCHEMA_VERSION_ACTIVE
            )
            for index, existing in enumerate(envelope["records"]):
                if not (isinstance(existing, dict) and existing.get("id") == record_id):
                    continue
                raw_attempts = existing.get("attempts")
                attempts = (
                    raw_attempts
                    if isinstance(raw_attempts, int)
                    and not isinstance(raw_attempts, bool)
                    and raw_attempts >= 0
                    else 0
                )
                updated = {
                    **existing,
                    "attempts": attempts + 1,
                    "updatedAt": _now_ms(),
                }
                _require_record(updated, is_active_ownership_record, "在途账本那条（attempts+1）")
                envelope["records"][index] = updated
                self._write(self.active_path, envelope)
                return updated
            logger.warning(
                "mark_attempt：在途账本里找不到记录 id=%s——不凭空造",
                record_id,
            )
            return None

    async def mark_recovery_state(
        self,
        record_id: str,
        *,
        recovery_phase: str,
        failure_disposition: str | None = None,
        error_code: str | None = None,
    ) -> dict[str, Any] | None:
        """标恢复相位与判词。

        四条规则：

        - `recoveryPhase`：已是 `needs_user_action` 的记录**不许**被
          `local_materialization_pending` 打回去；
        - `lastFailureDisposition`：没给就**保持原值**（不是写 null）；
        - `lastErrorCode` 同上；
        - `lastFailureAt` / `updatedAt` 都写 now。

        记录不在 ⇒ 回 `None`。写之前过读侧判据。
        """
        if not isinstance(record_id, str) or not record_id:
            raise GenerationLedgerError(
                f"mark_recovery_state 要一个非空记录 id（实际是 {record_id!r}）"
            )
        if recovery_phase not in RECOVERY_PHASES:
            raise GenerationLedgerError(
                f"恢复相位 {recovery_phase!r} 不在读侧收的三格里（{sorted(RECOVERY_PHASES)}）"
            )
        if failure_disposition is not None and failure_disposition not in FAILURE_DISPOSITIONS:
            raise GenerationLedgerError(
                f"失败判词 {failure_disposition!r} 不在读侧收的四格里"
                f"（{sorted(FAILURE_DISPOSITIONS)}）"
            )
        if error_code is not None and (
            not isinstance(error_code, str) or not error_code
        ):
            raise GenerationLedgerError(
                f"错误码要么不给、要么非空字符串（实际是 {error_code!r}）"
            )
        async with self._lock:
            await self._assert_writable()
            envelope = self._load_envelope(
                self.active_read_path, schema_version=SCHEMA_VERSION_ACTIVE
            )
            for index, existing in enumerate(envelope["records"]):
                if not (isinstance(existing, dict) and existing.get("id") == record_id):
                    continue
                previous_phase = existing.get("recoveryPhase") or RECOVERY_PHASE_CLOUD_PENDING
                next_phase = (
                    RECOVERY_PHASE_NEEDS_USER_ACTION
                    if previous_phase == RECOVERY_PHASE_NEEDS_USER_ACTION
                    and recovery_phase == RECOVERY_PHASE_LOCAL_MATERIALIZATION_PENDING
                    else recovery_phase
                )
                now = _now_ms()
                updated = {
                    **existing,
                    "recoveryPhase": next_phase,
                    "lastFailureAt": now,
                    "updatedAt": now,
                }
                if failure_disposition is not None:
                    updated["lastFailureDisposition"] = failure_disposition
                if error_code is not None:
                    updated["lastErrorCode"] = error_code
                _require_record(
                    updated, is_active_ownership_record, "在途账本那条（标恢复相位）"
                )
                envelope["records"][index] = updated
                self._write(self.active_path, envelope)
                return updated
            logger.warning(
                "mark_recovery_state：在途账本里找不到记录 id=%s——不凭空造",
                record_id,
            )
            return None

    async def upsert_active_record(self, record: Mapping[str, Any]) -> bool:
        """只写**在途账本**那一条（回执重建用；与 `store.upsert(record)` 同口径）。

        ★ 与 `begin` 的分界：`begin` 是“发活成功 → 同时占两种票（在途 ＋ 队列槽）”，
        而回执重建面对的是**已经在云端跑过**的任务——没有本进程的队列槽可占，
        所以只写在途那条，不碰队列表。

        ★ 先按**读侧判据**自查再落盘（与 `begin` 同一条核心理由）：一条读不出的记录
        会让整份快照变 unknown。返回 `True` ＝ 已落盘。
        """
        if not isinstance(record, Mapping):
            raise GenerationLedgerError(
                f"upsert_active_record 要一条对象记录（实际是 {type(record).__name__}）"
            )
        record_dict = dict(record)
        _require_record(record_dict, is_active_ownership_record, "在途账本那条（回执重建）")
        async with self._lock:
            await self._assert_writable()
            envelope = self._load_envelope(
                self.active_read_path, schema_version=SCHEMA_VERSION_ACTIVE
            )
            _upsert_record(envelope, record_dict)
            self._write(self.active_path, envelope)
        return True


# ── 纯函数与盘面小件 ────────────────────────────────────────────────────


def _resolve_workspace_dir(explicit: Path | str | None) -> Path:
    """工作区根**必填**（在途账本挂在它下面，没有它就没有落点）。

    Why 在装线期就抛（工程规范底线第 5 条）：漏传要炸在建 app 那一刻，
    不是等第一次生成回来时炸成一句"账本路径长得像 `None/.stardust/...`"。
    """
    if explicit is None:
        raise ValueError(
            "GenerationLedger 需要工作区根（workspace_dir）——在途账本落在 <工作区根>/<内部目录>/ 下"
        )
    text = os.fspath(explicit)
    if not text or text.isspace():
        raise ValueError(
            f"GenerationLedger 的工作区根不能是空串/纯空白（实际是 {text!r}）："
            "空根会拼出相对路径，那写的是**当前工作目录**，不是谁的工作区"
        )
    return Path(text)


def _resolve_queue_root_dir(explicit: Path | str | None) -> Path:
    """队列根缺省＝`~/StardustCanvas`（`default_generation_queue_root()`，读侧同一个口子）。

    空串/纯空白按"没配"处理并留痕（照 `comfyui_engine._resolve_output_root` 那三级兜底的
    判据）：它几乎总是"配置项存在但没填"的产物，而不是"队列根是空路径"。
    """
    if explicit is None:
        return default_generation_queue_root()
    text = os.fspath(explicit)
    if not text or text.isspace():
        logger.warning(
            "队列根是空串/纯空白，按「没配」处理，退回默认 %s", default_generation_queue_root()
        )
        return default_generation_queue_root()
    return Path(text)


def _empty_envelope(*, schema_version: int) -> dict[str, Any]:
    """一份空信封。

    在途账本那两份空数组（`cancelTombstones` / `turnHandoffMarkers`）一并写全：读侧对缺
    这两键是容错的，但第一次就把形状写全，省得后面每一处都得补默认值。
    """
    envelope: dict[str, Any] = {"schemaVersion": schema_version, "records": []}
    if schema_version == SCHEMA_VERSION_ACTIVE:
        envelope["cancelTombstones"] = []
        envelope["turnHandoffMarkers"] = []
    return envelope


def _resolve_active_id(*, media_type: str, task_id: str) -> str:
    """在途记录的 id ＝ `mediaType:taskId`。"""
    if media_type not in MEDIA_TYPES:
        raise GenerationLedgerError(
            f"媒体类型 {media_type!r} 不在**本件写的三族**里（{sorted(MEDIA_TYPES)}）——"
            "读侧对在途那条其实收四族（含 `text`，`generation_sweep.py`），但引擎的三个"
            "入口只出这三族；放 `text` 进来等于替文本引擎编一条归属（本件登记的有意收窄），"
            "写一条读侧不认的记录则会让整份快照变 unknown——两种都不写，一个字节都不写"
        )
    _require_non_empty_string(task_id, "task_id")
    return f"{media_type}{RECORD_ID_SEPARATOR}{task_id}"


def _resolve_replace_node_id(request: Mapping[str, Any]) -> str | None:
    """载荷里的 `replace_node_id` → 记录里那两格（在途走 `request.replace_node_id`，队列走 `replaceNodeId`）。

    判据照读侧（`canvas/generation_sweep.py` 的 `is_active_ownership_record`）：
    **给了就必须是非空字符串**——
    给了个 `None` / 空串 / 数字，读侧判这条记录无效 ⇒ 整份 unknown。
    """
    if REQUEST_REPLACE_NODE_ID_KEY not in request:
        return None
    value = request.get(REQUEST_REPLACE_NODE_ID_KEY)
    if not isinstance(value, str) or not value:
        raise GenerationLedgerError(
            f"载荷里的 {REQUEST_REPLACE_NODE_ID_KEY} 必须是非空字符串（实际是 {value!r}）："
            "读侧对「给了但不是非空串」的处置是判这条记录无效 ⇒ 整份快照 unknown"
            "（`generation_sweep.py`）"
        )
    return value


def _require_non_empty_string(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise GenerationLedgerError(
            f"{label} 必须是非空字符串（实际是 {value!r}）：它直接进记录的必填格，"
            "写空串等于写一条读侧不认的记录"
        )
    return value


def _require_record(record: Mapping[str, Any], predicate: Any, label: str) -> None:
    """★ 用**读侧那个判据**自查（任务说明第一条）：不过就不写。"""
    if not predicate(record):
        raise GenerationLedgerError(
            f"{label}过不了读侧的判据（{predicate.__name__}）：{record!r}——"
            "写下去会让整份快照变 unknown，所以一个字节都不写"
        )


def _upsert_record(envelope: dict[str, Any], record: Mapping[str, Any]) -> None:
    """按 id 就地覆盖或追加。"""
    records = envelope["records"]
    for index, existing in enumerate(records):
        if isinstance(existing, dict) and existing.get("id") == record["id"]:
            records[index] = dict(record)
            return
    records.append(dict(record))


TERMINAL_TEXT_FIELDS: Final = {
    "error": "error",
    "errorCode": "errorCode",
    "userMessage": "userMessage",
}
REQUEST_SOURCE_NODE_ID_KEY: Final = "source_node_id"


def _terminal_fields(terminal: Mapping[str, Any]) -> dict[str, Any]:
    """校验终态外部输入，只把白名单字段写进历史。"""
    if not isinstance(terminal, Mapping):
        raise GenerationLedgerError(
            f"终态结果必须是对象（实际是 {type(terminal).__name__}）"
        )
    status = terminal.get("status")
    if status not in TERMINAL_STATUSES:
        raise GenerationLedgerError(
            f"终态 status 必须是 {sorted(TERMINAL_STATUSES)} 之一（实际是 {status!r}）"
        )
    outputs = terminal.get("outputs", [])
    if not isinstance(outputs, (list, tuple)) or any(
        not isinstance(output, str) for output in outputs
    ):
        raise GenerationLedgerError("终态 outputs 必须是字符串数组")
    fields: dict[str, Any] = {"terminalStatus": status, "outputs": list(outputs)}
    for input_key, output_key in TERMINAL_TEXT_FIELDS.items():
        value = terminal.get(input_key)
        if value is None:
            continue
        if not isinstance(value, str):
            raise GenerationLedgerError(f"终态 {input_key} 必须是字符串")
        fields[output_key] = value
    return fields


def record_node_id(record: Mapping[str, Any]) -> str | None:
    """任务记录指向的画布节点 id；没有就回 `None`，**不猜**。

    提取次序：`request.source_node_id` → `request.replace_node_id` → `placeholderId`。
    历史上这是终态归档专用的判据（任务链只认真实节点身份）；P-385 起任务查询口
    也用它把节点身份带进回体（失败卡要据此重试／定位来路卡）——**两处必须共用
    这一份**，否则同一张卡在查询口和历史里会指向两个节点。
    """
    request = record.get("request")
    if isinstance(request, Mapping):
        for key in (REQUEST_SOURCE_NODE_ID_KEY, REQUEST_REPLACE_NODE_ID_KEY):
            value = request.get(key)
            if isinstance(value, str) and value:
                return value
    placeholder_id = record.get("placeholderId")
    return placeholder_id if isinstance(placeholder_id, str) and placeholder_id else None


def _previous_task_id(
    records: Sequence[Any], *, node_id: str, started_at: Any
) -> str | None:
    """取同节点已归档且不晚于本次提交的任务；同毫秒时后归档者胜，顺序不靠猜。"""
    if not isinstance(started_at, int) or isinstance(started_at, bool):
        return None
    best: tuple[int, str] | None = None
    for record in records:
        if not isinstance(record, Mapping) or record.get("sourceNodeId") != node_id:
            continue
        other_started = record.get("startedAt")
        task_id = record.get("taskId")
        if (
            isinstance(other_started, int)
            and not isinstance(other_started, bool)
            and other_started <= started_at
            and isinstance(task_id, str)
            and task_id
            and (best is None or other_started >= best[0])
        ):
            best = (other_started, task_id)
    return best[1] if best is not None else None


def _active_record_targets_node(record: Mapping[str, Any], node_id: str) -> bool:
    """在途那条记录指向这个节点？

    ★ 前半格本文件**恒为假**：本文件写的记录不带 `placeholderId`（写入方只认
    `replace_node_id`，见 `begin` 的注释）——留着这一格是为了与读侧同一判据，
    而不是因为今天能命中。
    """
    if record.get("placeholderId") == node_id:
        return True
    request = record.get("request")
    return isinstance(request, Mapping) and request.get(REQUEST_REPLACE_NODE_ID_KEY) == node_id


def _record_targets_node(record: Mapping[str, Any], node_id: str) -> bool:
    """这条队列表记录指向这个节点？

    Why 用读侧那一支算集合、而不在这里重写一遍五个口子的比较：**那条记录的节点身份
    只有一份定义**（`add_generation_queue_record_node_ids`），重写就是给"写入方与读侧
    漂开"留机会——而漂开的表现是"删了一条读侧以为还归某个节点的票"。
    """
    node_ids: set[str] = set()
    add_generation_queue_record_node_ids(node_ids, dict(record))
    return node_id in node_ids


def _now_ms() -> int:
    """当前毫秒整数（读侧对时间戳只要求数值，整数与浮点都收）。"""
    return time.time_ns() // 1_000_000


# ── 跨进程锁（协议见模块 docstring）──


@asynccontextmanager
async def _queue_lock(queue_path: Path):
    """队列表那次"读-改-写"的跨进程互斥（锁文件在队列表旁边）。"""
    lock_path = queue_path.with_name(QUEUE_LOCK_FILE_NAME)
    lock_paths = [lock_path]
    acquired: list[Path] = []
    deadline = time.monotonic() + LOCK_RETRY_TIMEOUT_MS / 1000
    for candidate in lock_paths:
        while True:
            if await asyncio.to_thread(_try_acquire_lock, candidate):
                acquired.append(candidate)
                break
            if time.monotonic() >= deadline:
                for held in reversed(acquired):
                    await asyncio.to_thread(_remove_lock_file, held)
                raise GenerationLedgerError(
                    f"抢生成队列的跨进程锁超时（等了 {LOCK_RETRY_TIMEOUT_MS}ms）：{candidate}"
                    "——锁在别人手里"
                )
            await asyncio.sleep(LOCK_RETRY_INTERVAL_MS / 1000)
    try:
        yield
    finally:
        # Why: unlink 是阻塞系统调用，挪线程避免卡住唯一的事件循环。
        for held in reversed(acquired):
            await asyncio.to_thread(_remove_lock_file, held)


def _try_acquire_lock(lock_path: Path) -> bool:
    """拿锁：能拿回 `True`（含"刚打破了一把陈旧的"），别人拿着回 `False`。

    次序：先看能不能打破已有的，再独占创建。
    """
    if lock_path.exists() and not _break_stale_lock(lock_path):
        return False
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        # 刚被别人抢走（`FileExistsError` ⇒ 回 `False` 让调用方重试）。
        return False
    except OSError as exc:
        # ★ 建不出来就抛，不做「warn 后无锁继续」的静默降级（见模块 docstring）。
        raise GenerationLedgerError(
            f"生成队列的锁文件建不出来（{lock_path}）：{exc}——不降级：这里是同一个全局文件的"
            "并发写，静默跳过锁等于假装有锁"
        ) from exc
    try:
        os.write(descriptor, f"{os.getpid()}\n".encode(LOCK_FILE_ENCODING))
    finally:
        os.close(descriptor)
    return True


def _break_stale_lock(lock_path: Path) -> bool:
    """打破一把陈旧/无主的锁？判据如下。

    - 内容解析得出正整数 pid：**活着就不打破**；死了就删掉那把锁；**问不出死活**
      （`unknown`）⇒ 与“内容不是 pid”**一致**：mtime 老过 `LOCK_STALE_MS` 才删；
    - 内容不是 pid：同样只有 mtime 老过 `LOCK_STALE_MS` 才删；
    - **读/stat 出错**（读不出来、`stat` 失败、内容是别的编码的垃圾字节 ⇒ `ValueError`）：
      整段吞掉后**照常去独占创建**（回 `True`）。
      ★ 这一句**只管"读不出来"这一格**：`unknown`（问不出 pid 死活：POSIX 的
      `os.kill` 抛 `OverflowError`／Windows 超出 DWORD 被范围闸拦下）**不是这一格**——
      那一格走 mtime 判据（上面第一条）。把"问不出
      死活"折进这一格（直接回 `True`）等于当场删掉别人正握着的锁。
    """
    try:
        content = lock_path.read_text(encoding=LOCK_FILE_ENCODING)
        modified_ms = lock_path.stat().st_mtime * 1000
    except (OSError, ValueError):
        return True
    pid = js_parse_int(trim_text(content))
    if pid is not None and pid > 0:
        status = _process_status(pid)
        if status == PROCESS_STATUS_ALIVE:
            return False
        if status == PROCESS_STATUS_DEAD:
            _remove_lock_file(lock_path)
            return True
        # `unknown`：问不出来 ≠ 死了——落到下面那条 mtime 判据（与上面那条判据一致）。
    if _now_ms() - modified_ms >= LOCK_STALE_MS:
        _remove_lock_file(lock_path)
        return True
    return False


def _remove_lock_file(lock_path: Path) -> None:
    """放锁 / 删陈旧锁：删不掉只记日志。

    Why 不抛：`finally` 里放锁失败不该把一次成功的写盘报成失败，而残留的锁文件会被
    下一个人按 mtime 陈旧打破。
    """
    try:
        lock_path.unlink(missing_ok=True)
    except OSError:
        logger.warning("生成队列的锁文件删不掉：%s（下一个人会按陈旧打破）", lock_path, exc_info=True)


# ── 队列僵尸清扫的小件（追加在尾部，避免推走既有行号位置）─────────────────


@dataclass
class QueuePruneResult:
    """一次僵尸清扫的结果（`dry_run` 也回同一形状：此时 `removed` 恒 0）。

    `candidates` 是**当次快照里**被判为僵尸的记录（dry-run 与删除两个分支给的是
    同一批）——运维据此复核；删除分支的 `removed` 就是它的长度。
    """

    dry_run: bool
    candidates: list[dict[str, Any]]
    removed: int


# `workspaceDir` 这一格的三种状态（`_workspace_directory_state` 的出口）。
WORKSPACE_DIR_STATE_PRESENT: Final = "present"
WORKSPACE_DIR_STATE_MISSING: Final = "missing"
WORKSPACE_DIR_STATE_UNKNOWN: Final = "unknown"


def _workspace_directory_state(value: Any) -> str:
    """`workspaceDir` 这一格现在是什么状态：`present` / `missing` / `unknown`。

    判据只有 `os.stat`——**不是** `Path.exists()`：后者把"没有权限看"也折成 `False`，
    而这里的 `False` 会换来一次**删除**。问不出来（`PermissionError` 等）一律
    `unknown` ⇒ 不在候选里（保留），与 `_process_status` 的"问不出死活不算死"是
    同一条安全方向。

    - 非空字符串且**绝对路径**才判：相对路径的根取决于服务进程的 CWD，拿它判
      "不存在"等于用一个偶然的工作目录决定删不删别人的记录；
    - `NotADirectoryError`（路径中间有一段是文件）⇒ `missing`：这条路径指不到目录；
    - `ValueError`（路径里嵌 NUL 之类）⇒ `unknown`（不换删除）。
    """
    if not isinstance(value, str) or not value:
        return WORKSPACE_DIR_STATE_UNKNOWN
    path = Path(value)
    if not path.is_absolute():
        return WORKSPACE_DIR_STATE_UNKNOWN
    try:
        os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return WORKSPACE_DIR_STATE_MISSING
    except (OSError, ValueError) as exc:
        logger.warning(
            "候选判定问不出 workspaceDir 的状态（%r）：%s——按 unknown 保留"
            "（不拿「问不出来」换一次删除）",
            value,
            exc,
        )
        return WORKSPACE_DIR_STATE_UNKNOWN
    return WORKSPACE_DIR_STATE_PRESENT


def _is_confirmed_dead_process(process_id: Any) -> bool:
    """这条记录的 `processId` 是否**确定已死**——只有这一格允许进剪枝候选（F-04）。

    三态映射与安全方向照 `_break_stale_lock`（锁侧）与
    `canvas/generation_sweep.py` 的 `_is_process_alive`（读侧）：

    - `dead` ⇒ `True`（唯一放行的一格）；
    - `alive` ⇒ `False`：任务可能还在跑——`workspaceDir` 一时 stat 不到不是删它的理由；
    - `unknown`（含缺省 / 非正整数）⇒ `False`：问不出死活不算死，不许拿它换一次删除。

    ★ 不把缺省/坏值直接丢给 `process_status`：它的 PID 范围闸对每个坏值都会先打一条
    warning——队列里成批的旧记录会把日志刷爆；这一格本来就不是"问不出"，是"没有可问的
    号"。
    ★ JSON 里的整数型浮点（`2.0`）先 `int()` 收窄再问——读侧 `_is_process_alive`
    也是同一个口径。
    """
    if isinstance(process_id, bool):
        return False
    if isinstance(process_id, float):
        if not process_id.is_integer():
            return False
        process_id = int(process_id)
    if not isinstance(process_id, int) or process_id <= 0:
        return False
    return _process_status(process_id) == PROCESS_STATUS_DEAD


def _queue_record_is_running(value: Mapping[str, Any]) -> bool:
    """候选第一格：只清扫 running，queued 不在本出口范围。"""
    return value.get("status") == QUEUE_STATUS_RUNNING


def _queue_record_workspace_missing(value: Mapping[str, Any]) -> bool:
    """候选第二格：workspaceDir 必须确定不存在（问不出状态保留）。"""
    return (
        _workspace_directory_state(value.get("workspaceDir"))
        == WORKSPACE_DIR_STATE_MISSING
    )


def _queue_record_process_dead(value: Mapping[str, Any]) -> bool:
    """候选第三格：processId 必须确定已死（活进程与 unknown 都保留）。"""
    return _is_confirmed_dead_process(value.get("processId"))


_QUEUE_PRUNE_RULES: Final = (
    _queue_record_is_running,
    _queue_record_workspace_missing,
    _queue_record_process_dead,
)


def _is_stale_running_queue_record(value: Any) -> bool:
    """三条判据全成立才是僵尸；判据表见 `_QUEUE_PRUNE_RULES`。

    非对象不是候选；三条按 running → 目录 → 进程的次序短路，与安全方向一致。
    """
    if not isinstance(value, Mapping):
        return False
    return all(rule(value) for rule in _QUEUE_PRUNE_RULES)


def _partition_stale_queue_records(
    records: Sequence[Any],
) -> tuple[list[dict[str, Any]], list[Any]]:
    """把记录分成（僵尸候选, 保留）两堆。

    单独成函数是为了让调用方**一次** `asyncio.to_thread` 把整批判定送进线程池：
    每条要一次 `os.stat` ＋ 一次进程判活（都是阻塞系统调用），逐条 `await`
    又会把 N 条 I/O 塞进循环（工程规范第 8 条）。返回值顺序与输入一致。
    """
    candidates: list[dict[str, Any]] = []
    remaining: list[Any] = []
    for record in records:
        if _is_stale_running_queue_record(record):
            candidates.append(dict(record))
            continue
        remaining.append(record)
    return candidates, remaining


__all__ = [
    "ACTIVE_CANCEL_REQUESTED_AT_KEY",
    "DISPOSITION_CLOUD_TRANSIENT",
    "DISPOSITION_LOCAL_TRANSIENT",
    "DISPOSITION_SHUTDOWN",
    "DISPOSITION_UNKNOWN_AFTER_SUBMIT",
    "FAILURE_DISPOSITIONS",
    "MEDIA_TYPE_AUDIO",
    "MEDIA_TYPE_IMAGE",
    "MEDIA_TYPE_VIDEO",
    "QUEUE_STATUS_QUEUED",
    "QUEUE_STATUS_RUNNING",
    "RECOVERY_PHASES",
    "RECOVERY_PHASE_CLOUD_PENDING",
    "RECOVERY_PHASE_LOCAL_MATERIALIZATION_PENDING",
    "RECOVERY_PHASE_NEEDS_USER_ACTION",
    "GenerationLedger",
    "GenerationLedgerError",
    "LedgerHandle",
    "QueuePruneResult",
    "RecoveryOutcome",
    "is_queue_file_record",
    "resolve_generation_queue_source",
]
