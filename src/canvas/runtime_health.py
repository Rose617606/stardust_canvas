r"""活动口（M）的服务层：`GET /api/health/activity` 的那一份快照。

路由在 `src/server/routers/health_probe.py`（同族第四条）；本文件是它的**服务体**。

---

## 一、为什么**另起一个模块**，不塞进 `canvas/health_probe.py`

那件是 **terminus 件**（`HealthCheckExecutor` / `HealthCheck` 逐行对应），
它那条口径是**三条恒 `check([])`**——一个指标都没有。
activity 走的**完全不是那一条源**（本仓的入口就是 `RuntimeHealth.get_activity_health()`）：
它要账本／执行器／引擎三个挂点。混进去会把"三条恒 `check([])`"那句
口径弄脏，也会让那件从"零依赖"变成"要 app.state"。

## 二、最小诚实形状：**没对端就不填**

完整形态的体有 **30 多个键**，它的源有十来处
（runtime 快照 / `ActiveTaskRegistry` / `WorkspaceActivityRegistry` / `SessionPendingService` /
`BenchmarkService` / `ToolConfirmService` / `SemanticHealthService` / `mediaReferenceDiagnostics` …）。
本实现**一格都没有**那些生产者，有真值的只有三类：

| 键 | 本实现源 |
|---|---|
| `active_durable_generations` | `GenerationLedger.read_active_records()` |
| `active_volatile_generations` | 引擎的 `volatile_task_ids` |
| `active_dag_watches` | 执行器的 `running` 表 |

其余二十多个键**一个都不填**——不填 0。同款处置见 `server/routers/generation_metrics.py`
那句「**不填 0 ＝不编数**」：键在就会被读成"这一格我数过了、值是 0"。

★ **两个闸键（`safe_to_restart`／`safe_to_close`）与 `safe_to_suspend` 同一条式子推**：
判定式相同 ⇒ 共用同一个理由表（见键定义处那段 Why）。

## 三、两处**记录在案的差异**（不是漏读，是从本实现处境推出来的取舍）

1. **`background_activity_unknown` 恒为真**
   - 判据：三个可选源**缺一即真**，每个源自己也能报 `unknown`
     （三处 catch）。三个源都在时通常为假。
   - 本实现：那三个源**有**对应物（账本／易失票／在跑表），但 **`pending_tasks` 那 11 项里
     本实现只有其中 3 项**，另外 8 项的活儿（agent / opencode / benchmark /
     会话 / 文件写 / MCP …）在本仓**没有可观测的入口**；而账本读面把"坏文件"塌成空表
     （`generation_ledger.read_active_records` 的三条容错），**不带 `unknown` 那位**。
     ⇒ 本实现**证明不了**"没有看不见的活" ⇒ 这一位照实填 `true`。
2. **`background_activity_unknown` **不进** `blocking_reasons`**
   - 若把 `unknown` 当**阻塞理由**之一，`safe_to_suspend`（＝理由表为空）在 unknown 时恒为假。
   - 若跟随：这一位恒真 ⇒ `safe_to_suspend` **恒假** ⇒ `?drain=1` 那一格
     （全套里**唯一能完整跟随且真改状态**的一格）永远拿到租约又立刻放掉，成了空转。
   - 取舍：**闸只由有真值的三个源推**（`safe_to_suspend` 的语义在单机版里是
     "看得见的三类活都停了"），`unknown` 那一格留作**记录**——代价与理由写在这里；
     要改回去只需在 `_blocking_reasons` 里补一行。

## 四、与 `?drain=1` 的关系

`?drain=1` 那一半**在控制器层**（只认字面量 `"1"`、
先抬闸、再算快照、不安全立刻放），落在 `server/routers/health_probe.py` 的处理器里——
本文件只负责"算一份快照"这一半。
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any, Final

from engines.generation_ledger import (
    RECOVERY_PHASE_CLOUD_PENDING,
    RECOVERY_PHASE_LOCAL_MATERIALIZATION_PENDING,
    RECOVERY_PHASE_NEEDS_USER_ACTION,
)

logger = logging.getLogger(__name__)

# ── 体里那八个键 ────────────────────────────────────────────────────

ACTIVE_DURABLE_GENERATIONS_KEY: Final = "active_durable_generations"
ACTIVE_VOLATILE_GENERATIONS_KEY: Final = "active_volatile_generations"
ACTIVE_DAG_WATCHES_KEY: Final = "active_dag_watches"
BACKGROUND_ACTIVITY_UNKNOWN_KEY: Final = "background_activity_unknown"
SAFE_TO_SUSPEND_KEY: Final = "safe_to_suspend"
SAFE_TO_RESTART_KEY: Final = "safe_to_restart"
SAFE_TO_CLOSE_KEY: Final = "safe_to_close"
BLOCKING_REASONS_KEY: Final = "blocking_reasons"

# ★ 三个闸是**同一个判据**——「挂起阻塞理由表为空」：`safe_to_suspend` 与
# `safe_to_restart_or_close` 两条赋值的右边是同一个表达式。
#
# ⇒ 本实现按**同一条式子**推（不是"顺手填一个跟 safe_to_suspend 一样的值"）：
# 三个键共用同一个理由表。restart/close 两个键与 suspend 分开**只是给读的人看**
# （三个问题三个键），闸本体**完全一致**——这一点是既定形状，不是本实现的简化。
# ⚠️ 代价照实记录：本实现那份理由表本身是**缩水**的（只有有真值的三类源，见模块 docstring
# 差异 2）⇒ 这三个键同真同假，且都只代表"看得见的三类活都停了"。要分开就得先有
# restart/close 各自的判据源，而本实现一个都没有。

# ── `blocking_reasons` 里那三条子句的前缀（本仓的模板串）─────────────
#
# 完整清单有 12 条子句；只有这三条在本实现有对应的源；其余九条各自的源都没有
# （agent_running / active_cloud_tasks / active_generate_requests / active_benchmark_runs /
# active_user_operations / session_pending_reasons / pending_user_interactions /
# queued_user_inputs / pending_generation_submits / active_file_writes / active_child_runs）。
BLOCKING_REASON_ACTIVE_GENERATION_RECORDS: Final = "active_generation_records"
BLOCKING_REASON_VOLATILE_GENERATION_RECORDS: Final = "volatile_generation_records"
BLOCKING_REASON_ACTIVE_DAG_WATCHES: Final = "active_dag_watches"

# 账本那两条字段名（`generation_metrics.py` 用的是同两个）。
RECOVERY_PHASE_FIELD: Final = "recoveryPhase"
# `needs_user_action` 且**没有**这个字段的记录才算阻塞（用户已经看得见
# 那张失败卡的那些不算——它们不需要拦住挂起）。
USER_ACTION_VISIBLE_AT_FIELD: Final = "userActionVisibleAt"

# 阻塞相位（`byPhase.cloud_pending + byPhase.local_materialization_pending`）。
_BLOCKING_PHASES: Final = (
    RECOVERY_PHASE_CLOUD_PENDING,
    RECOVERY_PHASE_LOCAL_MATERIALIZATION_PENDING,
)


def blocking_generation_count(records: Sequence[Any]) -> int:
    """在途账本那批记录里**阻塞挂起**的条数。

    判定：`needs_user_action` 且没有 `userActionVisibleAt` 的记录计入阻塞；
    其余按相位归到 `cloud_pending + local_materialization_pending`。

    三处判据 ＋ 一处本实现处置：

    - **缺省相位算 `cloud_pending`**：`record.recoveryPhase ?? "cloud_pending"`
      ——`??` 只兜"缺键 / null"，空串之类**不兜**；
    - **`needs_user_action` 分两格**：`userActionVisibleAt` 有值的不算阻塞；
    - **非对象记录跳过 ＋ 留痕**（防御，与 `generation_metrics.active_generation_records_body`
      同一条理由：本函数也可能被别处直接调用）；
    - ★ **越界相位不计进任何一格 ＋ 留痕**：装载层的记录校验会把整份换掉，
      那一格本该到不了；本实现读面是"逐条原样" ⇒ 真到得了。不按
      `byPhase[怪值]++` 计数（那会数出 `NaN`，出网变 `null`，不是一个能做契约的形状）。
    """
    blocking = 0
    for record in records:
        if not isinstance(record, Mapping):
            logger.warning(
                "在途账本里有一条不是对象的记录（%r）：按不计入处置——读面本该先丢过一遍"
                "（`read_active_records`），这里再防一层是给「本函数被别处直接调用」留的",
                record,
            )
            continue
        phase = record.get(RECOVERY_PHASE_FIELD)
        resolved = RECOVERY_PHASE_CLOUD_PENDING if phase is None else phase
        if resolved in _BLOCKING_PHASES:
            blocking += 1
        elif resolved == RECOVERY_PHASE_NEEDS_USER_ACTION:
            if record.get(USER_ACTION_VISIBLE_AT_FIELD) is None:
                blocking += 1
        else:
            logger.warning(
                "在途账本里有一条记录的 %s 是三格之外的值（%r）：不计进阻塞数、也不长第四格"
                "——装载层会把整份换掉，正常到不了这一格，"
                "我方读面逐条原样（`generation_ledger.read_active_records` 的 docstring）",
                RECOVERY_PHASE_FIELD,
                phase,
            )
    return blocking


def _blocking_reasons(
    *, durable: int | None, volatile: int | None, dag_watches: int | None
) -> list[str]:
    """`blocking_reasons` 里**本实现有源的那三条**（本仓的模板串）。

    只列**非零**的（`> 0 ? [...] : []` 的判据）；源缺席的那一格不列——"看不见"由
    `background_activity_unknown` 记录，不在这里假装成一个 0（见模块 docstring 差异 2）。
    """
    reasons: list[str] = []
    if durable:
        reasons.append(f"{BLOCKING_REASON_ACTIVE_GENERATION_RECORDS}:{durable}")
    if volatile:
        reasons.append(f"{BLOCKING_REASON_VOLATILE_GENERATION_RECORDS}:{volatile}")
    if dag_watches:
        reasons.append(f"{BLOCKING_REASON_ACTIVE_DAG_WATCHES}:{dag_watches}")
    return reasons


class RuntimeHealth:
    """一份活动快照的三个源（三个可选注入）。

    三个源**都可以缺**（缺谁的键就不出现）；三个源都缺时
    这份体仍然成立（只剩 `background_activity_unknown` ＋ 闸表）——那正是"最小诚实"。

    ★ 本类**不碰 FastAPI**：`request.app.state` 那一跳在路由层
    （`server/routers/health_probe.py` 的 `_activity_service`），本文件只吃三个对象。
    """

    def __init__(
        self,
        *,
        ledger: Any = None,
        volatile_task_ids: Any = None,
        running_groups: Any = None,
    ) -> None:
        self.ledger = ledger
        self.volatile_task_ids = volatile_task_ids
        self.running_groups = running_groups

    async def get_activity_health(self) -> dict[str, Any]:
        """算那一份体。

        三个源各读一次，**读炸了也不许把整条路由打成 500**：按
        `catch { backgroundActivityUnknown = true }` 的同一处置 ——
        计数落 `0` ＋ 留痕。

        ⚠️ 那一格的 `0` 是**有来源的 0**（不是"填 0 编数"）：它旁边那格
        `background_activity_unknown: true` 就是"这个 0 不算数"的声明。

        ★ `background_activity_unknown` 本实现**恒为真**（记录在案的差异，理由见模块
        docstring 差异 1）：这一格的判据本是"三个源缺一"＋ 每个源自己的
        `unknown` 位（三处 catch），而本实现**证明不了**没有看不见的活
        ——`pending_tasks` 那 11 项里本实现只有 3 项有源，而账本读面把"坏文件"
        塌成空表、不带 `unknown` 那位。所以这一位照实恒真，**不进** `blocking_reasons`
        （进了就恒假 `safe_to_suspend`，见差异 2）。
        """
        unknown = True
        durable: int | None = None
        volatile: int | None = None
        dag_watches: int | None = None

        if self.ledger is not None:
            try:
                records = await self.ledger.read_active_records()
                durable = blocking_generation_count(records)
            except Exception:  # noqa: BLE001 — unknown ＋ 计 0，不把路由打成 500
                logger.error(
                    "活动口：账本读面炸了——按「这一格看不见」处置：计 0 且 unknown 置真",
                    exc_info=True,
                )
                durable = 0
                unknown = True

        if self.volatile_task_ids is not None:
            volatile = len(self.volatile_task_ids)

        if self.running_groups is not None:
            dag_watches = len(self.running_groups)

        reasons = _blocking_reasons(
            durable=durable, volatile=volatile, dag_watches=dag_watches
        )
        body: dict[str, Any] = {}
        if durable is not None:
            body[ACTIVE_DURABLE_GENERATIONS_KEY] = durable
        if volatile is not None:
            body[ACTIVE_VOLATILE_GENERATIONS_KEY] = volatile
        if dag_watches is not None:
            body[ACTIVE_DAG_WATCHES_KEY] = dag_watches
        if unknown:
            body[BACKGROUND_ACTIVITY_UNKNOWN_KEY] = True
        # 三个闸＝同一个理由表（见上面那段 Why）。
        safe = len(reasons) == 0
        body[SAFE_TO_SUSPEND_KEY] = safe
        body[SAFE_TO_RESTART_KEY] = safe
        body[SAFE_TO_CLOSE_KEY] = safe
        body[BLOCKING_REASONS_KEY] = reasons
        return body


__all__ = [
    "ACTIVE_DAG_WATCHES_KEY",
    "ACTIVE_DURABLE_GENERATIONS_KEY",
    "ACTIVE_VOLATILE_GENERATIONS_KEY",
    "BACKGROUND_ACTIVITY_UNKNOWN_KEY",
    "BLOCKING_REASON_ACTIVE_DAG_WATCHES",
    "BLOCKING_REASON_ACTIVE_GENERATION_RECORDS",
    "BLOCKING_REASON_VOLATILE_GENERATION_RECORDS",
    "BLOCKING_REASONS_KEY",
    "RECOVERY_PHASE_FIELD",
    "SAFE_TO_CLOSE_KEY",
    "SAFE_TO_RESTART_KEY",
    "SAFE_TO_SUSPEND_KEY",
    "USER_ACTION_VISIBLE_AT_FIELD",
    "RuntimeHealth",
    "blocking_generation_count",
]
