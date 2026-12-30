r"""提交口幂等台账（P-95）：`Idempotency-Key` → 已提交的 task/prompt id。

## 为什么分"路由查键"与"引擎原子点"两段

`/prompt` 是 ComfyUI 的提交口，**上游没有幂等键**（契约的边界：不改上游、不假装上游幂等）。
真发 `/prompt` 的 HTTP 入口只有两条——A3 直跑口（`workflow_run.py` 的
`run_workflow_route`）与 E-21/E-22 提交口（`generation.py` 的 `_handle_generate_submit`）。

- **路由层**做键解析、台账查找、成功重放/409 冲突：这一层在打上游之前就能答，
  重放时**不再上传参考图、不再打 `/prompt`、不重开长尾**；
- **引擎层**（`ComfyUIGenerateEngine.submit_workflow` 的"注入后、预检/发活前"那一点）
  做**结局落账**：上游一收下（或一失败），`prompt_id`/状态与账本 `begin` 在同一段
  临界区里写下——路由在"上游已收下、还没来得及记"这个窗口崩溃时，台账仍有记录。
  路由的 per-key `asyncio.Lock` 罩住整个 `await submit_workflow`（预检→submit→begin），
  所以同一键的两发不会同时进这一段；上下文用 `ContextVar` 传递，**不改引擎公开签名**
  （`submit_workflow(payload, *, media_type)` 与五参构造被契约测试钉着）。

## 键怎么来（★ 缺省键的派生式与它为什么不能是任务 id）

- 调用方带 `Idempotency-Key` ⇒ 用它（按**路由**分段，见下）；
- 没带 ⇒ 派生：`sha256(canonical_json([route, "derived", 稳定入参, payload_sha256]))`。

**为什么不能"由任务 id 派生"**：任务 id（上游 `prompt_id`）是**提交成功之后**才由上游
分配的——提交前根本不存在，而幂等要挡的正是"第一次提交的结果没收到（或没来得及记下）
时，调用方重发"。用提交后才有的 id 去当"提交前"的键是循环的：重试时调用方手里没有它
（第一次的响应可能丢了），算出来的键必然对不上，幂等恰好在该失效的那一格失效。反过来，
`route + 稳定入参 + payload_sha256` 在**发第一发之前**就算得出来：同一发重试算回同一个键，
内容改了就换一个键（于是同键不同哈希必然意味着"键被复用到另一份载荷上" ⇒ 409）。

`payload_sha256` 取的是**拼给引擎的载荷**（不是原始 body），且取在 `_reference_params`
**之前**：参考上传会生成随机远端名（`hub-<uuid>`），若在后置的注入工作流上取哈希，
同参两发必不同键。`client_id`（进程级 uuid）、时间戳都不在载荷里，天然不进键。
稳定入参是操作身份里**不在载荷内**的那几格（A3 的 `workflow_id`；提交口的 `media_type`
+ `model_id`，后两者其实也在载荷里，带上是让派生式在载荷形状演进时仍能区分两条口）。

### 归一：哪些差异**进键**、哪些**记录为不生效**

| 差异 | 处置 | 理由 |
|---|---|---|
| JSON 键序/空白 | 归一（`sort_keys`、紧凑分隔符） | 同语义必须同键 |
| 参考路径 `\\` vs `/`、`./`、`..`、工作区内绝对 vs 相对 | 归一（`posixpath.normpath` ＋ 纯字面 `relpath`，不 `realpath`） | 书写差异不是不同文件；`realpath` 会把 cwd/软链带进键 |
| `params: {}` vs 缺 `params` | 归一（空表剔除） | 引擎对两者行为相同（没拧任何旋钮） |
| `image_paths: []` 等空桶 vs 缺键 | 归一（空数组剔除） | 引擎对两者行为相同（没带参考） |
| `filename` / `display_prompt` | **不进键、记录不生效** | `_build_submit_payload` 不把它们送进引擎载荷，它们不影响发出的活 |
| 宽收的未知字段 / `count:1` / `new_round:false` | **不进键、记录不生效** | 同上：不进引擎载荷 |
| 同一路径上的文件内容 | **不进键（路径即身份）** | 每发都摘要几十 MB 视频/音频代价太大；有意选的口径 |

## 记录什么、重放什么（P1.1/P1.2 收口后的完整生命周期）

记录 `{payload_sha256, task_id, status, created_at, updated_at, payload, media_type,
active_id, queue_id}`（后四格是崩溃恢复现场）：

| `status` | 何时写 | 同键同载荷再来 |
|---|---|---|
| `pending` | **发活之前**（墓碑） | 300s 内 ⇒ 502 `SUBMIT_STATUS_UNKNOWN`/false（不重发）；过期 ⇒ 允许新提交 |
| `submitted` | 上游收下、拿到 `prompt_id` 且账本 `begin` 完成 | 在途长尾在跑 ⇒ `processing`；账本里还在途 ⇒ 用现场**接回长尾**；账本已收口 ⇒ **先对账盘上产物**：有 ⇒ `completed`（P-473），没有 ⇒ 允许新提交 |
| `completed` | 长尾回 `ok` | 显式键永久回同一 task_id；派生键 TTL 内回 `completed`，过期 ⇒ 允许新提交 |
| `failed` | 长尾失败/炸了 | **先对账盘上产物**：有 ⇒ `completed`（P-473：产物落盘之后才炸的那格）；没有 ⇒ 允许新提交（失败不是"成功提交"，不缓存成 processing） |
| `rejected` | 上游 4xx（明确拒收） | 允许重发 |
| `aborted` | 发活前的本机失败（账本预检不过） | 允许重发（键未消耗） |
| `unknown` | 上游 5xx/408/传输断/拿不回 id | 允许重发；**不缓存失败结论**——调用方"先查再决定" |

**同键不同载荷一律 409 `IDEMPOTENCY_CONFLICT`**（不论上一条是什么状态）——那是键被复用，
不是重试。**成功重放不重开长尾**；在途且本进程没有长尾时，用 `payload`/`media_type`/
`active_id`/`queue_id` 重建 `WorkflowSubmission` 与 `LedgerHandle`，把长尾接回来。

### 崩溃窗（P1.2）

```
写 pending 墓碑 → 预检 → client.submit → prompt_id 校验 → 账本 begin → 写 submitted → 起长尾
```
- 在 `pending` 与 `submitted` 之间死：重放见 `pending` ⇒ 窗口内 502 未知（不双发）；
- 在 `submitted` 与起长尾之间死：重放见 `submitted` + 账本仍在途 ⇒ 接回长尾；
- 在长尾收口与写 `completed/failed` 之间死：重放见 `submitted` 但账本已收口 ⇒ 允许新提交
  （判不清成/败；不把键永久钉成 `processing`）。

### 自动派生键的重放窗口（TTL）

显式键永久重放（调用方自己声明的幂等意图）。**自动派生键只在
`DERIVED_KEY_REPLAY_TTL_SECONDS`（默认 600s）内重放**：缺省键是纯函数，若永久重放，
"同一提示词再出一张"这种**有意的再次生成**会被永远吞掉；而双击/重试风暴都在分钟级内。
窗口外同一载荷 ⇒ 新任务、新 `prompt_id`（正常重跑不被吞）。边界用例由测试线补。

## 并发与持久化

- **同键先到先得**：每个键一把进程内 `asyncio.Lock`（引用计数回收，不给自动派生键
  留永久锁）；后到的等前一条落定，再按台账重放/冲突。
- **长尾在途记录**：`SubmitIdempotencyStore` 实例上的一只 `set`（**不是模块级全局**，
  否则多 app/测试之间会串扰）；重放靠它决定"等长尾"还是"接回来"。
- **长尾终态回写**：`_finish_and_log` / `_finish_submit_and_log` 在 `finish_workflow`
  返回后写 `completed`/`failed`（先记 error 日志、再 await 写盘——退场取消不能吞掉现场）。
- **台账文件**：`<工作区根>/<内部目录>/submit-idempotency.json`（与在途账本同一棵元数据树；
  内部目录名由 `canvas.internal_storage` 统一解析，不另抄一份）。
- **原子写**：`canvas.durable_write.replace_durably`（先写同目录临时文件、fsync、再替换；
  与 `canvas/file_ops.py` 的 adopt-ledger 同一口径）。
- **不同键之间的读-改-写**由一把文件锁串起来（键锁只管"同一个键的提交段"，不挡别的键
  写台账）。
- **损坏文件不静默吞**：读不了 / 信封不合 / 某条不合判据 ⇒ 响亮 `error` 日志并抛
  `SubmitIdempotencyStoreError`，路由折 503 `IDEMPOTENCY_STORE_UNAVAILABLE`。**拒绝覆盖**
  ——那是现场证据；而一份读不懂的台账继续收提交，等于把"可能已经发过"的任务再发一遍。
- **不把键与载荷的完整值写进日志**（台账里存的是键的 sha256、载荷的 sha256）。

## 范围边界（写在这里而不是留给口头）

- **只覆盖两条 HTTP 提交口**：A3 `POST /api/comfyui/workflows/{id}/run`、
  E-21/E-22 `POST /api/generate/image|video/submit`。
- **同步口 `POST /api/generate/image|video`**（每次建新卡、`replace_node_id` 新生成）
  **不覆盖**：它的载荷每次不同，本文件也不会在画布侧去重；双击仍会双发。下轮若要把
  同步口纳入，应在建卡之前按"用户意图"取键，而不是按载荷。
- **画布同节点重跑**（`group_execution` → `_generate`）**不经过本文件**：它没有
  `Idempotency-Key` 面，本文件也没有在引擎里做全局去重（那会把正常重跑吞掉）。
  若将来要防"画布双击"，应做**在途去重/TTL**（同一节点在跑时拒绝第二发），而不是
  把已完成的任务也重放。
- **跨进程**：见下；跨进程的"同时双击"只能靠调用方显式键＋部署层串行，本文件不承诺。

## 本文件**不做**的（记录＋排期/统一口径）

- **清理出口**：台账只增不减（自动派生键每个新载荷一条）。**排期 P-95b** 加
  `purge_older_than(seconds)` 或按条数上限修剪，并在运维口记录（可靠性表 F1 同款风险）；
  本轮人工删 `.stardust/submit-idempotency.json` 可恢复（损坏/缺失由 fail-closed + 空表兜底）。
- **写失败 fail-open**：`record_pending` 写不进墓碑时只响亮留痕、**继续提交**（不阻断
  一次可能正常的活）。**统一口径**：P-95b 把"墓碑写失败"按配置改成 fail-closed（503），
  与台账读失败同一条处置；本轮保留 fail-open 并在此记录。
- **键不含工作流内容 / `COMFYUI_BASE_URL`**：键身份是 `workflow_id`/`model_id` ＋ 载荷，
  不是工作流 JSON 的内容或上游基址；同一 id 的工作流文件在 TTL 内被改、或指向另一台
  ComfyUI，会重放旧任务。**排期 P-95b**：把工作流内容摘要（不含 `client_id`/时间戳）
  与 base_url 纳入键，或在回执里明确"换工作流请换 key"。
- **跨进程互斥**：锁是进程内的；多进程同时写同一工作区时只有"原子替换"保证不写坏文件，
  不保证不丢更新（与 adopt-ledger 的进程内锁同一条边界）。
- **临时文件**：`replace_durably` 保证失败即收；进程被硬杀时可能留下
  `.submit-idempotency.tmp-*`，由既有的临时物清扫规矩处置。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import posixpath
import uuid
from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any, Final, NoReturn

from fastapi import Request
from fastapi.responses import Response

from canvas import internal_storage
from canvas.durable_write import replace_durably
from engines.comfyui_engine import (
    ERROR_CODE_BAD_PROMPT_ID,
    ERROR_CODE_SUBMIT_REJECTED,
    ERROR_CODE_SUBMIT_TRANSPORT,
    ERROR_CODE_SUBMIT_UNKNOWN,
    PARAMS_KEY,
    REFERENCE_PATH_KEYS,
    submit_idempotency_scope,
)
# 出网壳借用 A3/A1 那一份：编码口径照 JS 的 `JSON.stringify`（孤代理走
# `backslashreplace`），与两条提交口的错误体**形状一致**。无环：
# `comfyui_workflows` 不 import 本模块（它只依赖引擎/库层）。
from server.routers.comfyui_workflows import _json_response

logger = logging.getLogger(__name__)

# ── 键与落点 ────────────────────────────────────────────────────────────

# HTTP 头名（大小写不敏感由 Starlette 的 `Headers` 负责）。
IDEMPOTENCY_KEY_HEADER: Final = "Idempotency-Key"

# 调用方给的键上限：超长的"键"多半是误把载荷塞进了头里；不截断、不猜，直接 400。
MAX_IDEMPOTENCY_KEY_LENGTH: Final = 255

# 台账落点：`<工作区根>/<内部目录>/submit-idempotency.json`——与在途账本同一棵元数据树；
# 具体目录由 `canvas.internal_storage` 统一解析（写跟写开关，读按目录级）。
SUBMIT_IDEMPOTENCY_FILE: Final = "submit-idempotency.json"
SUBMIT_IDEMPOTENCY_SCHEMA_VERSION: Final = 1

# app.state 上的挂点名：一个 app 一份台账（锁与文件路径绑在同一个工作区）。
STORE_STATE_ATTRIBUTE: Final = "submit_idempotency_store"

# ── 记录状态 ────────────────────────────────────────────────────────────

STATUS_PENDING: Final = "pending"
STATUS_SUBMITTED: Final = "submitted"
STATUS_COMPLETED: Final = "completed"
STATUS_FAILED: Final = "failed"
STATUS_REJECTED: Final = "rejected"
STATUS_ABORTED: Final = "aborted"
STATUS_UNKNOWN: Final = "unknown"
_VALID_STATUSES: Final[frozenset[str]] = frozenset(
    {
        STATUS_PENDING,
        STATUS_SUBMITTED,
        STATUS_COMPLETED,
        STATUS_FAILED,
        STATUS_REJECTED,
        STATUS_ABORTED,
        STATUS_UNKNOWN,
    }
)

RECORD_KEY_PAYLOAD_SHA256: Final = "payload_sha256"
RECORD_KEY_TASK_ID: Final = "task_id"
RECORD_KEY_STATUS: Final = "status"
RECORD_KEY_CREATED_AT: Final = "created_at"
RECORD_KEY_UPDATED_AT: Final = "updated_at"
RECORD_KEY_PAYLOAD: Final = "payload"
RECORD_KEY_MEDIA_TYPE: Final = "media_type"
RECORD_KEY_ACTIVE_ID: Final = "active_id"
RECORD_KEY_QUEUE_ID: Final = "queue_id"
_ENVELOPE_KEY_VERSION: Final = "version"
_ENVELOPE_KEY_RECORDS: Final = "records"

PAYLOAD_SHA256_HEX_LENGTH: Final = 64

# ★ 自动派生键的**重放窗口**（秒）：只在这段时间内把"同键同载荷"当重试。
# Why 需要窗口：缺省键是纯函数（route＋载荷），若永久重放，**有意的再次生成**
# （同一提示词再出一张）会被当成重复永远吞掉；而双击/重试风暴都发生在分钟级内。
# 显式 `Idempotency-Key` 不受这个窗口限制——那是调用方自己声明的幂等意图。
# 边界：TTL 过后再发 = 新任务（新 prompt_id）；TTL 内重放 = 原任务。
DERIVED_KEY_REPLAY_TTL_SECONDS: Final = 600.0

# ★ 提交前墓碑（`pending`）的寿命：发活之前先写一条占位，盖住"submit 已发出、
# 但 `prompt_id` 还没记下"这个崩溃窗。窗口内同键再来 ⇒ 不回放、也不重发，回
# 502 `SUBMIT_STATUS_UNKNOWN`（调用方先查再决定）；窗口外 ⇒ 允许新提交。
# Why 不是永久：进程在"刚写完占位、还没发活"时被杀，永久墓碑会让这个键死掉；
# 300s 远大于一次 `/prompt` 的 60s HTTP 超时，足以覆盖真实在途窗口。
PENDING_TOMBSTONE_TTL_SECONDS: Final = 300.0

# ── 错误码（错误体必带码；两条在本边界新记录，`INVALID_REQUEST` 照旧用）────

IDEMPOTENCY_CONFLICT_CODE: Final = "IDEMPOTENCY_CONFLICT"
IDEMPOTENCY_CONFLICT_MESSAGE: Final = (
    "Idempotency-Key was already used with a different payload"
)
INVALID_REQUEST_CODE: Final = "INVALID_REQUEST"
IDEMPOTENCY_STORE_UNAVAILABLE_CODE: Final = "IDEMPOTENCY_STORE_UNAVAILABLE"
IDEMPOTENCY_STORE_UNAVAILABLE_MESSAGE: Final = (
    "submit idempotency ledger is unreadable; refusing to submit "
    "(fix the submit-idempotency.json ledger under the workspace internal directory first)"
)


class InvalidIdempotencyKeyError(ValueError):
    """`Idempotency-Key` 这枚外部输入不合规（空串按"没给"处理，到不了这里）。"""


class InvalidIdempotencyPayloadError(ValueError):
    """载荷算不出稳定的 sha256（非有限数 / 非 JSON 可序列化）。"""


class SubmitIdempotencyStoreError(RuntimeError):
    """台账读不了或写不了：**fail-closed**（不拿一份读不懂的台账继续收提交）。"""


@dataclass(frozen=True)
class IdempotencyRecord:
    """台账里的一条：契约要求的三格 ＋ 记录时刻 ＋ 崩溃恢复所需的现场。"""

    payload_sha256: str
    task_id: str | None
    status: str
    created_at: str
    updated_at: str | None = None
    # 下面四格只在 `pending` / `submitted` 时写：重放时用它把长尾接回来。
    # `payload` 是**拼给引擎的载荷**（不是原始 body）；`media_type` 给 `WorkflowSubmission`；
    # `active_id`/`queue_id` 用来重建 `LedgerHandle`（`settle` 需要两条身份）。
    payload: Mapping[str, Any] | None = None
    media_type: str | None = None
    active_id: str | None = None
    queue_id: str | None = None


@dataclass(frozen=True)
class IdempotencyKeyResolution:
    """一次提交的键解析结果。

    `storage_key` 是**键的 sha256**（定长、不把调用方给的键直接铺进台账）；
    `source` 只用于日志（`client` / `derived`），**不是**重放判据。
    """

    storage_key: str
    payload_sha256: str
    source: str


@dataclass
class IdempotencyContext:
    """一次提交的上下文：引擎在原子点通过 `SubmitIdempotencySink` 调它落账。

    `recorded` 是"引擎已经写过 `submitted`"的标记：真实引擎在提交点会置位，路由只在
    未置位时补写（替身引擎没有这一步，路由的补写让路由级测试仍然可用）。
    `payload`/`media_type` 是崩溃恢复现场：重放发现账本里还在途时，用它把长尾接回来。
    """

    store: SubmitIdempotencyStore
    resolution: IdempotencyKeyResolution
    payload: Mapping[str, Any]
    media_type: str
    recorded: bool = False

    async def record_pending(self) -> bool:
        """发活**之前**写墓碑：盖住"submit 已发出、prompt_id 还没记下"的崩溃窗。"""
        try:
            await self.store.remember(
                self.resolution.storage_key,
                payload_sha256=self.resolution.payload_sha256,
                status=STATUS_PENDING,
                payload=self.payload,
                media_type=self.media_type,
            )
            return True
        except Exception:  # noqa: BLE001 — 墓碑写失败＝窗口未闭，只留痕（P2 fail-open）
            logger.error(
                "提交幂等台账：提交前墓碑写不进台账（键 sha256=%s…）——"
                "本次提交的崩溃窗未闭，需人工检查台账文件",
                self.resolution.storage_key[:12],
                exc_info=True,
            )
            return False

    async def record_submitted(
        self, task_id: str, *, active_id: str | None, queue_id: str | None
    ) -> bool:
        """提交成功：把 `pending` 墓碑升级成 `submitted` 并记下恢复身份。"""
        try:
            updated = await self.store.update(
                self.resolution.storage_key,
                status=STATUS_SUBMITTED,
                task_id=task_id,
                active_id=active_id,
                queue_id=queue_id,
            )
            if not updated:
                # 墓碑不在（写失败/被清）：补一条完整记录，别让已提交的活没有键。
                await self.store.remember(
                    self.resolution.storage_key,
                    payload_sha256=self.resolution.payload_sha256,
                    status=STATUS_SUBMITTED,
                    task_id=task_id,
                    payload=self.payload,
                    media_type=self.media_type,
                    active_id=active_id,
                    queue_id=queue_id,
                )
            self.recorded = True
            return True
        except Exception:  # noqa: BLE001 — 成功不能被台账写坏翻成失败
            logger.error(
                "提交幂等台账：已提交的任务写不进台账（键 sha256=%s…，task_id=%s）"
                "——本次照常回成功，但同键重放将不再命中；台账文件需人工检查",
                self.resolution.storage_key[:12],
                task_id,
                exc_info=True,
            )
            self.recorded = False
            return False

    async def record_terminal(self, ok: bool) -> bool:
        """长尾终态回写：重放时不再把失败任务钉成 `processing`。"""
        status = STATUS_COMPLETED if ok else STATUS_FAILED
        try:
            updated = await self.store.update(
                self.resolution.storage_key, status=status
            )
            if not updated:
                logger.error(
                    "提交幂等台账：长尾终态（%s）回写时记录已不在（键 sha256=%s…）——"
                    "重放会按「账本已收口」处置",
                    status,
                    self.resolution.storage_key[:12],
                )
            return updated
        except Exception:  # noqa: BLE001 — 长尾终态回写失败只留痕，不改这次生成结局
            logger.error(
                "提交幂等台账：长尾终态（%s）写不进台账（键 sha256=%s…）",
                status,
                self.resolution.storage_key[:12],
                exc_info=True,
            )
            return False

    async def record_rejected(self) -> bool:
        return await self._record_failure(STATUS_REJECTED)

    async def record_aborted(self) -> bool:
        """发活之前的本机失败（预检不过）：活没出门，键不消耗。"""
        return await self._record_failure(STATUS_ABORTED)

    async def record_unknown(self) -> bool:
        return await self._record_failure(STATUS_UNKNOWN)

    async def _record_failure(self, status: str) -> bool:
        try:
            updated = await self.store.update(
                self.resolution.storage_key, status=status
            )
            if not updated:
                await self.store.remember(
                    self.resolution.storage_key,
                    payload_sha256=self.resolution.payload_sha256,
                    status=status,
                )
            self.recorded = True
            return True
        except Exception:  # noqa: BLE001 — 失败结论已经在回表里，台账写坏不改它
            logger.error(
                "提交幂等台账：失败尝试写不进台账（键 sha256=%s…，状态=%s）",
                self.resolution.storage_key[:12],
                status,
                exc_info=True,
            )
            self.recorded = False
            return False


@contextmanager
def idempotency_scope(context: IdempotencyContext) -> Iterator[IdempotencyContext]:
    """把上下文挂到引擎的 `ContextVar` 上；出作用域一定复位（异常/取消也一样）。"""
    with submit_idempotency_scope(context):
        yield context


@dataclass
class _GateEntry:
    """一个键的进程内闸：`users` 是引用计数，最后一个走后删掉，防止自动派生键留下永久锁。"""

    lock: asyncio.Lock
    users: int = 0


class SubmitIdempotencyStore:
    """一个工作区的提交幂等台账（进程内键锁 ＋ 文件锁 ＋ 原子写）。"""

    def __init__(self, workspace_dir: Path | str) -> None:
        text = os.fspath(workspace_dir)
        if not isinstance(text, str) or not text or text.isspace():
            # 防御：空根会拼出相对路径，写的是当前工作目录，不是谁的工作区。
            raise ValueError(
                "SubmitIdempotencyStore 需要非空的工作区根（workspace_dir）——"
                "台账落在 <工作区根>/<内部目录>/ 下"
            )
        self.workspace_dir = Path(text)
        # 写路径只拼"目标名"，不在构造期落盘。
        self.path = (
            self.workspace_dir
            / internal_storage.WRITE_INTERNAL_DIR_NAME
            / SUBMIT_IDEMPOTENCY_FILE
        )
        self._read_path = internal_storage.internal_subpath(
            self.workspace_dir, SUBMIT_IDEMPOTENCY_FILE
        )
        # 键锁：只管"同一个键的提交段"，不同键可以并行提交。
        self._gates: dict[str, _GateEntry] = {}
        self._gate_registry_lock = asyncio.Lock()
        # 文件锁：不同键的读-改-写彼此交错会丢更新，所以台账的整段读改写也串起来。
        self._file_lock = asyncio.Lock()
        # 本 app/工作区的长尾在途记录（P1.1 重放用）——**实例级**，不是模块级全局：
        # 模块级会在测试/多 app 之间串扰（同一 task_id 被前一个 app 的遗留记录挡住）。
        self._active_finish_task_ids: set[str] = set()

    # ── 长尾在途记录 ────────────────────────────────────────────────────

    def mark_finish_active(self, task_id: str) -> bool:
        """记录一条长尾；已在跑 ⇒ 返回 False（后到的重放只回 `processing`，不重开）。"""
        # 没有 await：单线程事件循环里"查 + 加"不会被其它协程打断。
        if task_id in self._active_finish_task_ids:
            return False
        self._active_finish_task_ids.add(task_id)
        return True

    def mark_finish_done(self, task_id: str) -> None:
        self._active_finish_task_ids.discard(task_id)

    def is_finish_active(self, task_id: str) -> bool:
        return task_id in self._active_finish_task_ids

    # ── 同键闸 ──────────────────────────────────────────────────────────

    @asynccontextmanager
    async def gate(self, storage_key: str) -> AsyncIterator[None]:
        """同键串行：先到者做提交，后到者等它落定再去读台账。"""
        entry = await self._acquire_gate(storage_key)
        try:
            yield
        finally:
            await self._release_gate(storage_key, entry)

    async def _acquire_gate(self, storage_key: str) -> _GateEntry:
        async with self._gate_registry_lock:
            entry = self._gates.get(storage_key)
            if entry is None:
                entry = _GateEntry(lock=asyncio.Lock())
                self._gates[storage_key] = entry
            entry.users += 1
        try:
            await entry.lock.acquire()
        except BaseException:
            # 等闸时被取消（进程退场/请求取消）：引用计数已经加过，必须还回去，
            # 否则这个键的 entry 永远删不掉（锁没被占，但表会一直长）。
            await self._release_gate_reference(storage_key, entry)
            raise
        return entry

    async def _release_gate(self, storage_key: str, entry: _GateEntry) -> None:
        entry.lock.release()
        await self._release_gate_reference(storage_key, entry)

    async def _release_gate_reference(self, storage_key: str, entry: _GateEntry) -> None:
        async with self._gate_registry_lock:
            entry.users -= 1
            if entry.users == 0:
                # 只有本表里还是这一条时才删（防"释放时已换了新 entry"的极端交错）。
                if self._gates.get(storage_key) is entry:
                    del self._gates[storage_key]

    # ── 读 / 写 ─────────────────────────────────────────────────────────

    async def lookup(self, storage_key: str) -> IdempotencyRecord | None:
        """读一条；台账读不了 ⇒ 抛 `SubmitIdempotencyStoreError`（fail-closed）。"""
        async with self._file_lock:
            records = await asyncio.to_thread(self._read_records)
        raw = records.get(storage_key)
        if raw is None:
            return None
        return IdempotencyRecord(
            payload_sha256=raw[RECORD_KEY_PAYLOAD_SHA256],
            task_id=raw[RECORD_KEY_TASK_ID],
            status=raw[RECORD_KEY_STATUS],
            created_at=raw[RECORD_KEY_CREATED_AT],
            updated_at=raw.get(RECORD_KEY_UPDATED_AT),
            payload=raw.get(RECORD_KEY_PAYLOAD),
            media_type=raw.get(RECORD_KEY_MEDIA_TYPE),
            active_id=raw.get(RECORD_KEY_ACTIVE_ID),
            queue_id=raw.get(RECORD_KEY_QUEUE_ID),
        )

    async def remember(
        self,
        storage_key: str,
        *,
        payload_sha256: str,
        status: str,
        task_id: str | None = None,
        payload: Mapping[str, Any] | None = None,
        media_type: str | None = None,
        active_id: str | None = None,
        queue_id: str | None = None,
    ) -> None:
        """写一条**新尝试**（覆盖同键上一次尝试）；写不了 ⇒ 抛 `SubmitIdempotencyStoreError`。"""
        if status not in _VALID_STATUSES:
            raise ValueError(f"未登记的幂等状态：{status!r}")
        if status in (STATUS_SUBMITTED, STATUS_COMPLETED, STATUS_FAILED) and (
            not isinstance(task_id, str) or not task_id
        ):
            raise ValueError(f"{status} 记录必须带非空 task_id")
        now = _utc_now_iso()
        record: dict[str, Any] = {
            RECORD_KEY_PAYLOAD_SHA256: payload_sha256,
            RECORD_KEY_TASK_ID: task_id,
            RECORD_KEY_STATUS: status,
            RECORD_KEY_CREATED_AT: now,
            RECORD_KEY_UPDATED_AT: now,
        }
        if payload is not None:
            record[RECORD_KEY_PAYLOAD] = dict(payload)
        if media_type is not None:
            record[RECORD_KEY_MEDIA_TYPE] = media_type
        if active_id is not None:
            record[RECORD_KEY_ACTIVE_ID] = active_id
        if queue_id is not None:
            record[RECORD_KEY_QUEUE_ID] = queue_id
        async with self._file_lock:
            records = await asyncio.to_thread(self._read_records)
            records[storage_key] = record
            await asyncio.to_thread(self._write_records, records)
        logger.info(
            "提交幂等台账：记下一条（键 sha256=%s…，状态=%s）",
            storage_key[:12],
            status,
        )

    async def update(
        self,
        storage_key: str,
        *,
        status: str | None = None,
        task_id: str | None = None,
        active_id: str | None = None,
        queue_id: str | None = None,
    ) -> bool:
        """更新已有记录的状态/身份（保留 `created_at` 与载荷）；记录不在 ⇒ 返回 False。"""
        if status is not None and status not in _VALID_STATUSES:
            raise ValueError(f"未登记的幂等状态：{status!r}")
        async with self._file_lock:
            records = await asyncio.to_thread(self._read_records)
            existing = records.get(storage_key)
            if existing is None:
                return False
            updated = dict(existing)
            if status is not None:
                updated[RECORD_KEY_STATUS] = status
            if task_id is not None:
                updated[RECORD_KEY_TASK_ID] = task_id
            if active_id is not None:
                updated[RECORD_KEY_ACTIVE_ID] = active_id
            if queue_id is not None:
                updated[RECORD_KEY_QUEUE_ID] = queue_id
            updated[RECORD_KEY_UPDATED_AT] = _utc_now_iso()
            records[storage_key] = updated
            await asyncio.to_thread(self._write_records, records)
        logger.info(
            "提交幂等台账：更新一条（键 sha256=%s…，状态=%s）",
            storage_key[:12],
            updated.get(RECORD_KEY_STATUS),
        )
        return True

    # ── 盘面（同步口，调用点一律 to_thread）────────────────────────────

    def _read_records(self) -> dict[str, dict[str, Any]]:
        try:
            raw = self._read_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        except OSError as error:
            logger.error(
                "提交幂等台账读不了（%s）：%s——拒绝继续收提交（fail-closed）",
                self._read_path,
                error,
                exc_info=True,
            )
            raise SubmitIdempotencyStoreError(str(error)) from error
        try:
            envelope = json.loads(raw)
        except (ValueError, RecursionError) as error:
            logger.error(
                "提交幂等台账不是合法 JSON（%s）：%s——目标文件不动，拒绝覆盖",
                self._read_path,
                error,
                exc_info=True,
            )
            raise SubmitIdempotencyStoreError(str(error)) from error
        if not isinstance(envelope, Mapping):
            return self._reject_invalid("信封不是对象")
        if envelope.get(_ENVELOPE_KEY_VERSION) != SUBMIT_IDEMPOTENCY_SCHEMA_VERSION:
            return self._reject_invalid(
                f"信封版本不是 {SUBMIT_IDEMPOTENCY_SCHEMA_VERSION}"
            )
        raw_records = envelope.get(_ENVELOPE_KEY_RECORDS)
        if not isinstance(raw_records, Mapping):
            return self._reject_invalid("records 不是对象")
        records: dict[str, dict[str, Any]] = {}
        for storage_key, raw_record in raw_records.items():
            if not isinstance(storage_key, str) or not storage_key:
                return self._reject_invalid("记录的键不是非空字符串")
            validated = _validated_record(raw_record)
            if validated is None:
                return self._reject_invalid(f"记录 {storage_key[:12]}… 不合判据")
            records[storage_key] = validated
        return records

    def _reject_invalid(self, reason: str) -> NoReturn:
        message = f"提交幂等台账不合判据（{self._read_path}）：{reason}"
        logger.error("%s——目标文件不动，拒绝覆盖", message)
        raise SubmitIdempotencyStoreError(message)

    def _write_records(self, records: Mapping[str, Mapping[str, Any]]) -> None:
        envelope = {
            _ENVELOPE_KEY_VERSION: SUBMIT_IDEMPOTENCY_SCHEMA_VERSION,
            _ENVELOPE_KEY_RECORDS: dict(records),
        }
        body = json.dumps(
            envelope, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False
        ).encode("utf-8")
        try:
            replace_durably(
                self.path,
                lambda handle: handle.write(body),
                tmp_name=f".submit-idempotency.tmp-{uuid.uuid4()}",
            )
        except OSError as error:
            logger.error(
                "提交幂等台账写不了（%s）：%s", self.path, error, exc_info=True
            )
            raise SubmitIdempotencyStoreError(str(error)) from error


# ── 键解析（外部输入先校验再处理）───────────────────────────────────────


def resolve_idempotency_key(
    request: Request,
    *,
    route: str,
    stable_inputs: str,
    payload: Mapping[str, Any],
    workspace_root: Path | str | None = None,
) -> IdempotencyKeyResolution:
    """请求头 → 存储键 ＋ payload sha256；没给头就按文档里的派生式算。

    ★ 键按**路由**分段：同一个调用方键在两条口上不共享台账（否则 A3 直跑口的键会与
    E-21 提交口的键撞成一条，409 会报在一件毫不相干的事上）。

    `workspace_root` 只用于参考路径的**绝对/相对归一**（不读盘）：同工作区里的
    `/ws/a.png` 与 `a.png` 是同一份参考，不该算出两个键。
    """
    payload_sha256 = canonical_payload_sha256(payload, workspace_root=workspace_root)
    header = request.headers.get(IDEMPOTENCY_KEY_HEADER)
    if header is not None and isinstance(header, str) and header and not header.isspace():
        _validate_client_key(header)
        composed: list[str] = [route, "client", header]
        source = "client"
    else:
        composed = [route, "derived", stable_inputs, payload_sha256]
        source = "derived"
    storage_key = hashlib.sha256(
        json.dumps(composed, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return IdempotencyKeyResolution(
        storage_key=storage_key, payload_sha256=payload_sha256, source=source
    )


def canonical_payload_sha256(
    payload: Mapping[str, Any],
    *,
    workspace_root: Path | str | None = None,
) -> str:
    """载荷 → 稳定 sha256（键排序、紧凑分隔符、禁 NaN/Infinity ＋ 语义归一）。

    Why 不直接 `repr` / `str`：字典序与空白都不稳定，跨进程/跨版本算出来的哈希会漂，
    而幂等的全部依据就是"同一发重试算回同一个值"。

    归一的三格：
    - `params: {}` 与"没给 params"同义 ⇒ 空表剔除；
    - 空参考桶（`image_paths: []` 等）与"没给这个桶"同义 ⇒ 空数组剔除；
    - 参考路径的分隔符、`./`/`..`、以及**工作区内绝对/相对**写法归一
      （`\\` → `/`、`posixpath.normpath`、`os.path.relpath` 纯字面），
      不做 `realpath`（那会把软链/cwd 带进键，跨机不稳定）。

    ★ 路径**只作身份**：同一路径上的文件内容变了仍算同一份载荷（不读文件字节——
    几十 MB 的视频/音频每发都摘要一遍代价太大）。这条是**有意选的口径**，见模块头。
    """
    normalized = _normalized_payload(payload, workspace_root=workspace_root)
    try:
        encoded = json.dumps(
            normalized,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise InvalidIdempotencyPayloadError(
            f"payload is not canonical JSON (must be finite, JSON-serializable): {error}"
        ) from error
    return hashlib.sha256(encoded).hexdigest()


def _normalized_payload(
    payload: Mapping[str, Any],
    *,
    workspace_root: Path | str | None = None,
) -> dict[str, Any]:
    """只给哈希用的浅归一（不改真正发给引擎的那份载荷）。"""
    normalized: dict[str, Any] = dict(payload)
    params = normalized.get(PARAMS_KEY)
    if isinstance(params, Mapping) and not params:
        normalized.pop(PARAMS_KEY, None)
    for path_key in REFERENCE_PATH_KEYS:
        if path_key not in normalized:
            continue
        value = normalized[path_key]
        if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
            continue
        if not value:
            normalized.pop(path_key, None)
            continue
        normalized[path_key] = [
            _normalized_reference_path(item, workspace_root=workspace_root)
            if isinstance(item, str)
            else item
            for item in value
        ]
    return normalized


def _normalized_reference_path(
    value: str, *, workspace_root: Path | str | None = None
) -> str:
    """参考路径的书写归一：`\\`→`/`、去 `./`、解 `..`；工作区内绝对→相对。

    ★ 只用**字面**运算（`os.path.relpath` 不碰盘）：`realpath` 会读软链，既把
    I/O 带进事件循环，也让键随机器上的软链布局漂移。
    """
    if not value:
        return value
    candidate = value.replace("\\", "/")
    if workspace_root is not None and os.path.isabs(candidate):
        try:
            root = os.path.abspath(os.fspath(workspace_root)).replace("\\", "/")
            relative = os.path.relpath(candidate, root).replace("\\", "/")
        except (OSError, ValueError):
            relative = candidate
        if relative != ".." and not relative.startswith("../"):
            candidate = relative
    return posixpath.normpath(candidate)


def _validate_client_key(header: str) -> None:
    """调用方键的形状闸：不截断、不猜，超长或带控制字符直接 400。"""
    if len(header) > MAX_IDEMPOTENCY_KEY_LENGTH:
        raise InvalidIdempotencyKeyError(
            f"{IDEMPOTENCY_KEY_HEADER} must be at most "
            f"{MAX_IDEMPOTENCY_KEY_LENGTH} characters (got {len(header)})"
        )
    for character in header:
        if ord(character) < 0x20 or ord(character) == 0x7F:
            raise InvalidIdempotencyKeyError(
                f"{IDEMPOTENCY_KEY_HEADER} must not contain control characters"
            )


def _validated_record(raw: Any) -> dict[str, Any] | None:
    """一条记录 → 规范化形状；任何一格不合判据返回 `None`（调用方统一拒绝整份台账）。"""
    if not isinstance(raw, Mapping):
        return None
    payload_sha256 = raw.get(RECORD_KEY_PAYLOAD_SHA256)
    task_id = raw.get(RECORD_KEY_TASK_ID)
    status = raw.get(RECORD_KEY_STATUS)
    created_at = raw.get(RECORD_KEY_CREATED_AT)
    if not isinstance(payload_sha256, str) or len(payload_sha256) != PAYLOAD_SHA256_HEX_LENGTH:
        return None
    if task_id is not None and (not isinstance(task_id, str) or not task_id):
        return None
    if status not in _VALID_STATUSES:
        return None
    if status in (STATUS_SUBMITTED, STATUS_COMPLETED, STATUS_FAILED) and task_id is None:
        return None
    if status in (STATUS_PENDING, STATUS_ABORTED) and task_id is not None:
        # 占位/中止是"还没拿到 prompt_id"的状态；带 id 说明写入次序错了。
        return None
    if not isinstance(created_at, str) or not created_at:
        return None
    updated_at = raw.get(RECORD_KEY_UPDATED_AT)
    if updated_at is not None and (not isinstance(updated_at, str) or not updated_at):
        return None
    payload = raw.get(RECORD_KEY_PAYLOAD)
    if payload is not None and not isinstance(payload, Mapping):
        return None
    media_type = raw.get(RECORD_KEY_MEDIA_TYPE)
    if media_type is not None and (not isinstance(media_type, str) or not media_type):
        return None
    active_id = raw.get(RECORD_KEY_ACTIVE_ID)
    queue_id = raw.get(RECORD_KEY_QUEUE_ID)
    for value in (active_id, queue_id):
        if value is not None and (not isinstance(value, str) or not value):
            return None
    validated: dict[str, Any] = {
        RECORD_KEY_PAYLOAD_SHA256: payload_sha256,
        RECORD_KEY_TASK_ID: task_id,
        RECORD_KEY_STATUS: status,
        RECORD_KEY_CREATED_AT: created_at,
    }
    if updated_at is not None:
        validated[RECORD_KEY_UPDATED_AT] = updated_at
    if payload is not None:
        validated[RECORD_KEY_PAYLOAD] = dict(payload)
    if media_type is not None:
        validated[RECORD_KEY_MEDIA_TYPE] = media_type
    if active_id is not None:
        validated[RECORD_KEY_ACTIVE_ID] = active_id
    if queue_id is not None:
        validated[RECORD_KEY_QUEUE_ID] = queue_id
    return validated


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ── 两条路由共用的"把结局记下来" ─────────────────────────────────────────


def failure_record_status(engine_failure: Mapping[str, Any]) -> str | None:
    """引擎失败回表 → 台账状态；不是"提交那一发"的失败 ⇒ `None`（不记）。

    - `submit-rejected`（上游 4xx）⇒ `rejected`（明确没接活，调用方重试安全）；
    - `submit-transport-failed` / `submit-status-unknown` / `bad-prompt-id`
      （传输断 / 上游 5xx / 拿不回 id）⇒ `unknown`；
    - 其余（载荷、库层、账本预检……）根本没走到上游提交那一发，不占键。
    """
    error_code = engine_failure.get("error_code")
    if error_code == ERROR_CODE_SUBMIT_REJECTED:
        return STATUS_REJECTED
    if error_code in (
        ERROR_CODE_SUBMIT_TRANSPORT,
        ERROR_CODE_SUBMIT_UNKNOWN,
        ERROR_CODE_BAD_PROMPT_ID,
    ):
        return STATUS_UNKNOWN
    return None


def _parse_record_time(text: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def _is_within(created_at: str, ttl_seconds: float) -> bool:
    parsed = _parse_record_time(created_at)
    if parsed is None:
        return False
    age_seconds = (datetime.now(timezone.utc) - parsed).total_seconds()
    return 0 <= age_seconds <= ttl_seconds


class ReplayKind(StrEnum):
    """重放决策：新提交 / 等长尾 / 接回长尾 / 已完成 / 状态未知。"""

    PROCEED = "proceed"
    PROCESSING = "processing"
    RECOVER = "recover"
    COMPLETED = "completed"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ReplayPlan:
    kind: ReplayKind
    task_id: str | None = None
    payload: Mapping[str, Any] | None = None
    media_type: str | None = None
    active_id: str | None = None
    queue_id: str | None = None
    message: str | None = None


REPLAY_PENDING_UNKNOWN_MESSAGE: Final = (
    "a previous submit with this Idempotency-Key may have reached upstream "
    "(pre-submit crash window); check the task before retrying"
)
REPLAY_ACTIVE_UNDECIDABLE_MESSAGE: Final = (
    "the task for this Idempotency-Key is still active upstream but its recovery "
    "data is missing; check the task before retrying"
)


async def decide_replay(
    store: SubmitIdempotencyStore,
    record: IdempotencyRecord,
    resolution: IdempotencyKeyResolution,
    ledger: Any,
    *,
    engine: Any = None,
) -> ReplayPlan:
    """同键同载荷的一条已记录尝试 ⇒ 该怎么答（P1.1/P1.2 的判据集中在这里）。

    - `submitted`：TTL 内、长尾还在跑 ⇒ `processing`；账本里还有在途 ⇒ `recover`（接回长尾）；
      账本已收口 ⇒ **先对账盘上有没有这份产物**（P-473）：有 ⇒ `completed`（回同一任务），
      没有 ⇒ `proceed`，**不把失败钉成 processing**。
    - `completed` ⇒ `completed`；`failed` ⇒ 产物已落盘则 `completed`（P-473：产物落盘之后
      取货/回画布那一跳才炸，不是"没产出"），否则 `proceed`。
    - `pending`：墓碑窗口内 ⇒ `unknown`（不重发）；窗口外 ⇒ `proceed`。
    - `rejected`/`unknown` ⇒ `proceed`（失败结论不缓存）。

    `engine` 只用于**结果对账**（落点/结果缓存）；不传 ⇒ 保持旧口径（判不了就不改判）。
    """
    if record.status == STATUS_SUBMITTED:
        if record.task_id is None:
            return ReplayPlan(ReplayKind.UNKNOWN)
        # ★ 先看在途（长视频可能跑过 600s TTL）：只要长尾在跑/账本里还在途，就
        # 接回或等它，**不能**因为超过派生键 TTL 就当成新提交（那会双发）。
        if store.is_finish_active(record.task_id):
            return ReplayPlan(ReplayKind.PROCESSING, task_id=record.task_id)
        active = await _ledger_has_active_task(ledger, record.task_id)
        if active is None:
            # 账本读不了 ⇒ 判不了在途与否；不重发（保守）。
            return ReplayPlan(
                ReplayKind.UNKNOWN,
                task_id=record.task_id,
                message=REPLAY_ACTIVE_UNDECIDABLE_MESSAGE,
            )
        if active:
            if (
                record.payload is not None
                and record.media_type
                and record.active_id
                and record.queue_id
            ):
                return ReplayPlan(
                    ReplayKind.RECOVER,
                    task_id=record.task_id,
                    payload=record.payload,
                    media_type=record.media_type,
                    active_id=record.active_id,
                    queue_id=record.queue_id,
                )
            logger.error(
                "提交幂等台账：task_id=%s 仍在途，但记录缺恢复现场（payload/media_type/"
                "active_id/queue_id）——按状态未知处置，不重发",
                record.task_id,
            )
            return ReplayPlan(
                ReplayKind.UNKNOWN,
                task_id=record.task_id,
                message=REPLAY_ACTIVE_UNDECIDABLE_MESSAGE,
            )
        # ★ P-473：账本收口 ≠ 没产出。先对账盘上有没有这条任务的产物——有 ⇒ 第一次
        # 已经成功，这次只是"客户端没收到结果"的重试，回同一任务（不再打上游）。
        if await _task_outputs_landed(engine, record.task_id):
            logger.warning(
                "提交幂等台账：task_id=%s 已不在在途账本，但产物已在盘上"
                "——按已完成重放（终态回写缺失的那格不再变成第二个任务）",
                record.task_id,
            )
            return ReplayPlan(ReplayKind.COMPLETED, task_id=record.task_id)
        # 账本已收口：终态回写缺失（崩在 settle 与 record_terminal 之间）或派生键过期。
        # 两种都判不清成/败 ⇒ 允许新提交（否则这个键会被永久钉成 processing）。
        logger.warning(
            "提交幂等台账：task_id=%s 已不在在途账本（终态回写缺失或派生键过期）"
            "——按新提交处置",
            record.task_id,
        )
        return ReplayPlan(ReplayKind.PROCEED, task_id=record.task_id)
    if record.status == STATUS_COMPLETED:
        # 显式键永久回放；派生键仍受 TTL 约束——否则"任务完成后想再出一张"会被永久吞掉。
        if resolution.source == "client" or _is_within(
            record.created_at, DERIVED_KEY_REPLAY_TTL_SECONDS
        ):
            return ReplayPlan(ReplayKind.COMPLETED, task_id=record.task_id)
        logger.info(
            "提交幂等台账：已完成记录已过派生键重放窗口——按新提交处置"
        )
        return ReplayPlan(ReplayKind.PROCEED, task_id=record.task_id)
    if record.status == STATUS_FAILED:
        # ★ P-473：长尾"失败"也可能是**产物已落盘之后**取货/回画布那一跳炸的——
        # 落点上有这份产物 ⇒ 第一次其实出了货，回放同一任务，别生成第二份。
        if record.task_id is not None and await _task_outputs_landed(
            engine, record.task_id
        ):
            logger.warning(
                "提交幂等台账：同键上一次长尾报失败，但 task_id=%s 的产物已在盘上"
                "——按已完成重放（失败不是「没产出」）",
                record.task_id,
            )
            return ReplayPlan(ReplayKind.COMPLETED, task_id=record.task_id)
        logger.info(
            "提交幂等台账：同键上一次长尾失败（task_id=%s）——允许新提交",
            record.task_id,
        )
        return ReplayPlan(ReplayKind.PROCEED, task_id=record.task_id)
    if record.status == STATUS_PENDING:
        if _is_within(record.created_at, PENDING_TOMBSTONE_TTL_SECONDS):
            return ReplayPlan(
                ReplayKind.UNKNOWN, message=REPLAY_PENDING_UNKNOWN_MESSAGE
            )
        logger.warning(
            "提交幂等台账：提交前墓碑已超过 %ss——按新提交处置",
            int(PENDING_TOMBSTONE_TTL_SECONDS),
        )
        return ReplayPlan(ReplayKind.PROCEED)
    if record.status == STATUS_ABORTED:
        return ReplayPlan(ReplayKind.PROCEED)
    return ReplayPlan(ReplayKind.PROCEED, task_id=record.task_id)


async def _task_outputs_landed(engine: Any, task_id: str) -> bool:
    """这条 `task_id` 的产物**已经在盘上**吗（P-473 结果对账的判据）。

    Why 要这一跳：重试时台账可能停在 `submitted`（崩在长尾收口与 `record_terminal`
    之间）或 `failed`（产物落盘之后取货/回画布那一跳才炸）——两种都**不是"没产出"**。
    盘上有这份产物 ⇒ 第一次已经成功，第二发是"客户端没收到结果"的重试，该回放同一
    任务而不是再生成一份。

    判据**借用 A4 查询口那一份**（`generation_task_query` 的落点遍历与结果缓存），
    不在这里另写一套"什么算产物"：查询口说成功的盘面，就是这里认的盘面。
    读不了 / 没接 `engine` ⇒ `False`（判不了不改旧口径，宁可走原路）。

    遍历都是浅判（结果缓存的 SQLite 查一次；落点目录 `rglob` 一次），且只在
    **同键重试且账本已收口**这一格调用——正常提交路径一次都不扫。
    """
    if engine is None:
        return False
    # 懒 import：查询口那一家是路由层（还会把 FastAPI 全家桶拖进来），模块级 import
    # 会把两条提交口与查询口的 import 图缠死；这一格只在极少数重试分支才走到。
    from server.routers.generation_task_query import (
        audio_landing_files,
        landed_output_files,
        read_cached_success,
        task_output_directory,
    )

    try:
        cached = read_cached_success(getattr(engine, "result_cache", None), task_id)
    except Exception:  # noqa: BLE001 — 缓存是加速件；读不了按"还没查到"处置
        logger.error(
            "提交幂等台账：结果缓存对账失败（task_id=%s）——按未命中处置",
            task_id,
            exc_info=True,
        )
        cached = None
    if cached is not None:
        return True

    output_root = getattr(engine, "output_root", None)
    if output_root is None:
        return False
    try:
        root = Path(os.fspath(output_root))
        if landed_output_files(task_output_directory(root, task_id)):
            return True
        # 语音族：成品不在 comfyui 那棵树（见查询口 `audio_landing_files` 的 Why）。
        return bool(audio_landing_files(root, task_id))
    except Exception:  # noqa: BLE001 — 盘面扫不动不该把重试打成 500
        logger.error(
            "提交幂等台账：产物落点对账失败（task_id=%s，落点根=%s）——按未落盘处置",
            task_id,
            output_root,
            exc_info=True,
        )
        return False


async def _ledger_has_active_task(ledger: Any, task_id: str) -> bool | None:
    """在途账本里还有这条 taskId 吗？读不了 ⇒ `None`（判不了）。"""
    reader = getattr(ledger, "read_active_records", None)
    if not callable(reader):
        return None
    try:
        records = await reader()
    except Exception:  # noqa: BLE001 — 读不了就判不了，调用方按"未知"保守处置
        logger.error(
            "提交幂等台账：读在途账本失败（task_id=%s）——按状态未知处置", task_id,
            exc_info=True,
        )
        return None
    return any(
        isinstance(record, Mapping) and record.get("taskId") == task_id
        for record in records
    )


async def remember_status(
    store: SubmitIdempotencyStore,
    resolution: IdempotencyKeyResolution,
    status: str,
) -> bool:
    """把一次提交尝试的状态写进台账；返回"是否真写成了"（写失败只留痕）。"""
    try:
        updated = await store.update(resolution.storage_key, status=status)
        if not updated:
            await store.remember(
                resolution.storage_key,
                payload_sha256=resolution.payload_sha256,
                status=status,
            )
        return True
    except Exception:  # noqa: BLE001 — 台账写坏不翻已经出网的结论
        logger.error(
            "提交幂等台账：尝试状态写不进台账（键 sha256=%s…，状态=%s）",
            resolution.storage_key[:12],
            status,
            exc_info=True,
        )
        return False


async def remember_submitted(
    store: SubmitIdempotencyStore,
    resolution: IdempotencyKeyResolution,
    task_id: str,
    *,
    payload: Mapping[str, Any] | None = None,
    media_type: str | None = None,
    active_id: str | None = None,
    queue_id: str | None = None,
) -> bool:
    """替身引擎路径的补写：提交成功但引擎没走原子点（真实引擎由 sink 写）。

    Why 吞异常：这一刻上游已经收下任务，回 500 只会诱导调用方重发（双份算力）。
    """
    try:
        updated = await store.update(
            resolution.storage_key, status=STATUS_SUBMITTED, task_id=task_id,
            active_id=active_id, queue_id=queue_id,
        )
        if not updated:
            await store.remember(
                resolution.storage_key,
                payload_sha256=resolution.payload_sha256,
                status=STATUS_SUBMITTED,
                task_id=task_id,
                payload=payload,
                media_type=media_type,
                active_id=active_id,
                queue_id=queue_id,
            )
        return True
    except Exception:  # noqa: BLE001 — 见 docstring
        logger.error(
            "提交幂等台账：已提交的任务写不进台账（键 sha256=%s…，task_id=%s）",
            resolution.storage_key[:12],
            task_id,
            exc_info=True,
        )
        return False


async def remember_engine_failure(
    store: SubmitIdempotencyStore,
    resolution: IdempotencyKeyResolution,
    engine_failure: Mapping[str, Any],
) -> bool:
    """提交那一发的失败落账（4xx/5xx/传输）；落账失败只留痕，不改出网结论。"""
    status = failure_record_status(engine_failure)
    if status is None:
        return False
    return await remember_status(store, resolution, status)



# ── 取件与出网体 ────────────────────────────────────────────────────────


def get_submit_idempotency_store(request: Request, engine: Any) -> SubmitIdempotencyStore:
    """从**既有挂点**（引擎的账本）取工作区根，一个 app 一份台账。

    ★ 不新开 app.py 的接线：工作区根以 `engine.ledger.workspace_dir` 为准——两条口
    在取引擎时都已经要求"账本必须是真的 `GenerationLedger`"，所以这里拿得到；
    台账挂在 `app.state` 上，锁才跨请求有效。
    """
    ledger = getattr(engine, "ledger", None)
    workspace_dir = getattr(ledger, "workspace_dir", None)
    if workspace_dir is None:
        raise SubmitIdempotencyStoreError(
            "生成引擎的账本没有 workspace_dir——提交幂等台账没有落点"
        )
    resolved = Path(os.fspath(workspace_dir))
    existing = getattr(request.app.state, STORE_STATE_ATTRIBUTE, None)
    if isinstance(existing, SubmitIdempotencyStore) and existing.workspace_dir == resolved:
        return existing
    store = SubmitIdempotencyStore(resolved)
    setattr(request.app.state, STORE_STATE_ATTRIBUTE, store)
    return store


def idempotency_conflict_response() -> Response:
    """409：同一个键被换了一份载荷（不是重试）。"""
    return _json_response(
        409,
        {"code": IDEMPOTENCY_CONFLICT_CODE, "message": IDEMPOTENCY_CONFLICT_MESSAGE},
    )


def invalid_idempotency_request_response(message: str) -> Response:
    """400：键/载荷过不了本层的形状闸（键不回显）。"""
    return _json_response(400, {"code": INVALID_REQUEST_CODE, "message": message})


def idempotency_store_unavailable_response() -> Response:
    """503：台账读不了/写不了——fail-closed，不许在"可能已经发过"的盘面上继续发。"""
    return _json_response(
        503,
        {
            "code": IDEMPOTENCY_STORE_UNAVAILABLE_CODE,
            "message": IDEMPOTENCY_STORE_UNAVAILABLE_MESSAGE,
            "retryable": False,
        },
    )
