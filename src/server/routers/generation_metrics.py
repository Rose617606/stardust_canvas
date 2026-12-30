"""E-19 指标快照口：`GET /api/generate/metrics`（一条路由）。

| 项 | 值 | 说明 |
|---|---|---|
| 路径 | `/api/generate/metrics` | 控制器空前缀，框架补前导斜杠 |
| 方法 | GET | |
| 状态码 | 200 | 未设 HttpCode，走 GET 默认码 |
| 入参 | 无 | |
| 鉴权 | 无 | 类级只有 Controller 与编译令牌拦截器；拦截器只看 body，GET 无 body ⇒ 空转 |

## v1 = 账本半边；计数器半边后置

完整响应体是两样东西拼一个对象：账本聚合（盘上）＋ 12 个进程内存计数器。
本模块只做账本半边 `active_generation_records`：数据源是已有的
`GenerationLedger.read_active_records()`，当场按 `recoveryPhase` / `lastFailureDisposition`
分组计数。计数器半边（12 个键）要新造进程内计数器并在多处埋点，本模块一格都没有；
不填 0——填 0 是编数。⇒ v1 响应体只有 ① 一个顶层键（完整形状是 13 个），这是形状裁剪，已记录。

## 聚合形状

- `total` 是记录条数，不是三格之和。
- `by_phase` 三格：`cloud_pending` / `local_materialization_pending` / `needs_user_action`；
  缺键或显式 null 折成 `cloud_pending`；空串 / 0 / false 都是"有值"，走越界值处置。
- `by_disposition` 五格：`cloud_transient` / `local_transient` / `unknown_after_submit` /
  `shutdown` / `none`；`none` 是正常格（没有 `lastFailureDisposition` 键）。
- 键名下划线、格子值原样；不要统一。
- 越界相位：不长第四格、不算进任何一格、留 warning；`total` 仍按记录条数算。
  JS 字面量那版会数出 NaN，出网变 null，不是契约形状。

## 数据源与值域

数据源 `read_active_records()`：文件不在／读不出／信封不对 ⇒ 空表 + 留痕、不抛；
账本不在时回 `{total: 0, 三组全 0}`，不是错。
`needs_user_action` 相位与 `shutdown` 判词在本仓零写入方 ⇒ 那两格恒 0（键照留）。
`none` 是常态格（begin 不写这一键）。

## 错误面

本路由在方案内没有错误支；读面仍可能遇意外异常/盘面问题 ⇒ 按本仓约定
异常走 `error_response`（`{code, message}` 500）。这一格是处境差异，已记录。

## 接线

`app.state.canvas_group_executor.generate_engine.ledger`（与 `generation_queue.py` /
`generation_task_query.py` 同一处）；不另建账本——另建就是第二个写入方，两个实例各写各的锁。
本模块不碰 `app.py`。

## 调用方

随包字节里没有消费方（三条独立查法全阴性；bundle 是打包产物，运行时拼出的路径静态 grep 抓不到）。
准确说法是「随包字节里没有消费方」，不是「接口没有调用方」。

## 方案约束

只回聚合计数，不回 task id / 路径 / prompt / 用户数据。将来不要顺手加明细 `items[]`。
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any, Final

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from engines.generation_ledger import (
    DISPOSITION_CLOUD_TRANSIENT,
    DISPOSITION_LOCAL_TRANSIENT,
    DISPOSITION_SHUTDOWN,
    DISPOSITION_UNKNOWN_AFTER_SUBMIT,
    RECOVERY_PHASE_CLOUD_PENDING,
    RECOVERY_PHASE_LOCAL_MATERIALIZATION_PENDING,
    RECOVERY_PHASE_NEEDS_USER_ACTION,
    GenerationLedger,
)
from server.http_errors import error_response

logger = logging.getLogger(__name__)

router = APIRouter()

# 完整路径就是装饰器里那串（控制器空前缀，框架自己补前导斜杠）。
METRICS_PATH: Final = "/api/generate/metrics"

# 响应体键名（与账本字段名一致）。
ACTIVE_GENERATION_RECORDS_KEY: Final = "active_generation_records"
TOTAL_KEY: Final = "total"
BY_PHASE_KEY: Final = "by_phase"
BY_DISPOSITION_KEY: Final = "by_disposition"

# 本仓盘上那两个字段名。
RECOVERY_PHASE_FIELD: Final = "recoveryPhase"
FAILURE_DISPOSITION_FIELD: Final = "lastFailureDisposition"

# 格子的键序＝出网对象的书写序。
# Why 元组而不是 frozenset：①**次序是契约**（出网键序＝书写序）；②元组的 `in` 走相等
# 比较——盘上那个字段值是任何东西（含不可哈希的，如 list）都不会当场炸。
BY_PHASE_KEYS: Final = (
    RECOVERY_PHASE_CLOUD_PENDING,
    RECOVERY_PHASE_LOCAL_MATERIALIZATION_PENDING,
    RECOVERY_PHASE_NEEDS_USER_ACTION,
)
BY_DISPOSITION_KEYS: Final = (
    DISPOSITION_CLOUD_TRANSIENT,
    DISPOSITION_LOCAL_TRANSIENT,
    DISPOSITION_UNKNOWN_AFTER_SUBMIT,
    DISPOSITION_SHUTDOWN,
    "none",
)

# ★ `"none"` 是**桶名**，不是判词值：默认分支收的就是它。
# 本仓 `FAILURE_DISPOSITIONS` 里**没有** `none` 这个判词
# （账本写不出来）——所以这一格只能在这里定义，别去账本那边"找"它。
DISPOSITION_BUCKET_NONE: Final = "none"


class GenerationMetricsNotWiredError(RuntimeError):
    """这台 app 上没接生成引擎／账本（`app.state.canvas_group_executor.generate_engine`）。"""


# ── 依赖：现有挂点（引擎上的那一个账本）──────────────────────────────


def _ledger(request: Request) -> GenerationLedger:
    """生成账本＝引擎上那一个（与 `generation_queue.py:_ledger` 同一条理由）。

    Why 不另建一份：本类揣着"读-改-写"的进程内锁与两个根——另建一份就是第二个写入方，
    两个实例各写各的锁，等于把第 1 层并发串行化撤掉（`generation_ledger.py` 模块头）。
    """
    engine = getattr(
        getattr(request.app.state, "canvas_group_executor", None), "generate_engine", None
    )
    ledger = getattr(engine, "ledger", None)
    if not isinstance(ledger, GenerationLedger):
        raise GenerationMetricsNotWiredError(
            "这台 app 上没有接上生成账本（app.state.canvas_group_executor.generate_engine"
            " 不是 GenerationLedger）——在途账本的现场数就从它那份文件里读，不能另建一份"
            "（另建就是第二个写入方，与引擎那份各写各的锁）"
        )
    return ledger


# ── 聚合那一步 ──────────────────────────────────────────────────────


def active_generation_records_body(records: Sequence[Any]) -> dict[str, Any]:
    """一遍分组计数 → `{total, by_phase, by_disposition}`。

    ★ **逐条原样数**：本函数不判记录合不合读侧的判据（那是读侧的事——`read_active_records`
    也不判）。唯一防的一层是"这一条不是对象"（本函数可能被别处直接调用，与
    `generation_task_query.find_active_record` 同一条理由）：**丢掉它 ＋ 留痕**，`total`
    按记录条数算，不是三格之和。

    ★ 相位是**越界值**（三格之外）时：不长第四格、不算进任何一格、留痕——理由与取舍写在
    模块头「聚合形状」的越界相位说明（按字面量直接相减会数出 `NaN` ⇒ 出网变 `null`，
    不是一个能拿来做契约的形状）。

    ★ **只有缺键 / null 才折成 `cloud_pending`**；空串 / `0` / `false` 都是"有值"
    （缺键 / null 之外的假值不兜）⇒ 一律走上面那一格越界处置，**不许**用 Python 的 `or` 糊过去
    （用例 `test_假值相位_不折进cloud_pending`）。
    """
    by_phase: dict[str, Any] = {key: 0 for key in BY_PHASE_KEYS}
    by_disposition: dict[str, Any] = {key: 0 for key in BY_DISPOSITION_KEYS}
    for record in records:
        if not isinstance(record, Mapping):
            logger.warning(
                "在途账本里有一条不是对象的记录（%r）：按不计数处置——读面本该先丢过一遍"
                "（`read_active_records`），这里再防一层是给「本函数被别处直接调用」留的",
                record,
            )
            continue
        # 只有缺键 / null 才折成 cloud_pending（可选值语义）：
        # Python 这一侧对应"缺键 或 显式 null"（都是 `None`）。
        phase = record.get(RECOVERY_PHASE_FIELD)
        resolved_phase = RECOVERY_PHASE_CLOUD_PENDING if phase is None else phase
        if resolved_phase in BY_PHASE_KEYS:
            by_phase[resolved_phase] += 1
        else:
            logger.warning(
                "在途账本里有一条记录的 %s 是三格之外的值（%r）：不长第四格、也不算进"
                "任何一格——装载层本会先做记录校验，"
                "本仓读面逐条原样不判合规（`generation_ledger.py` 的读面）",
                RECOVERY_PHASE_FIELD,
                phase,
            )
        # 四个值原样收；其余（缺键 / null / 越界值）一律落 default ⇒ none。
        disposition = record.get(FAILURE_DISPOSITION_FIELD)
        if disposition in BY_DISPOSITION_KEYS:
            by_disposition[disposition] += 1
        else:
            by_disposition[DISPOSITION_BUCKET_NONE] += 1
    return {
        TOTAL_KEY: len(records),
        BY_PHASE_KEY: by_phase,
        BY_DISPOSITION_KEY: by_disposition,
    }


def metrics_body(records: Sequence[Any]) -> dict[str, Any]:
    """响应体（v1）：`{active_generation_records: {...}}`。

    键序按出网对象的书写序——v1 只有后一半 ⇒ 顶层就这一个键。
    """
    return {ACTIVE_GENERATION_RECORDS_KEY: active_generation_records_body(records)}


# ── 路由（状态码 ＋ 体一起回）───────────────────────────────────────


@router.get(METRICS_PATH, response_model=None)
async def generate_metrics_route(request: Request) -> Any:
    """`GET /api/generate/metrics`。

    三步：读在途账本 → 一遍分组 → 拼对象。状态码 200 是 GET 的默认值。
    错误体分工：正常路径不可错，但读盘可能错 ⇒ 一切意外走本边界的
    `{code, message}`（见模块头「错误面」）。
    """
    try:
        records = await _ledger(request).read_active_records()
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="api/generate/metrics")
    return JSONResponse(status_code=200, content=metrics_body(records))


__all__ = [
    "ACTIVE_GENERATION_RECORDS_KEY",
    "BY_DISPOSITION_KEY",
    "BY_DISPOSITION_KEYS",
    "BY_PHASE_KEY",
    "BY_PHASE_KEYS",
    "DISPOSITION_BUCKET_NONE",
    "FAILURE_DISPOSITION_FIELD",
    "METRICS_PATH",
    "RECOVERY_PHASE_FIELD",
    "TOTAL_KEY",
    "GenerationMetricsNotWiredError",
    "active_generation_records_body",
    "metrics_body",
    "router",
]
