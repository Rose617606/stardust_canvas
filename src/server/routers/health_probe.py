r"""M10-a · 健康探针——四条路由。

| 路由 | 状态码 | 处理器 | 服务体 |
|---|---|---|---|
| `GET api/health/live` | 200 | `live` | `canvas/health_probe.py` 的 `health_check_service.check([])` |
| `GET api/health/ready` | 200 | `ready` | 同上 |
| `GET api/health` | 200 | `check` | 同上 |
| `GET api/health/activity` | 200 | `activity` | `canvas/runtime_health.py` 的 `RuntimeHealth.get_activity_health()` |

`@Controller("api/health")` 是**字面前缀**，所以线上路径就是上表那四串。
网关没有 `setGlobalPrefix` ⇒ 前缀不会再变一层。

## 第四条（`activity`）与前三条**不同源、不同形状**——别把它并进那三条

| | 前三条 | 第四条 |
|---|---|---|
| 服务体 | `health_check_service.check([])` | `RuntimeHealth.get_activity_health()` |
| `app.state` | **不碰** | **要**（账本／易失票／在跑表三个挂点） |
| 入参 | 无 | `?drain`（query） |
| 副作用 | 无 | **`?drain=1` 会 acquire/release 挂起排空租约** |
| 回体 | 四条常量（`status/info/error/details`） | 活动快照（最小诚实形状） |
| `Cache-Control` | 挂 | **不挂**（该段装饰器里没有 `@HealthCheck`） |

## 三条前路各自独有什么（别统一）

| | `X-Gateway-Nonce` 头 | `Cache-Control` 头 |
|---|---|---|
| `live` | **挂**（且只有非空才挂） | 挂 |
| `ready` | 不挂 | 挂 |
| `check` | 不挂 | 挂 |
| `activity` | 不挂 | **不挂** |

★ **`Cache-Control` 前三条都有**，但同族的 `activity` / `suspend-lease` 没有
（那两条的装饰器数组里没有 `HealthCheck`）。**别顺手给 `activity` 补上**。

## 处理器体只有一件事：`health_check_service.check([])`

三条处理器都是这一句，传**空数组**。`live` 比另两条多一句：网关 nonce 非空时，
在 `return` **之前**设置 `X-Gateway-Nonce` 响应头。

`@Res({passthrough: true})` 不是"接管响应"——它让框架 **照旧发返回值**；
本仓直接返回 `Response`，两者在线上等价。

## 状态码不是恒 200：`shutting_down` 时是 **503**

**体就是 result 本身**（`{"status":"shutting_down","info":{},"error":{},"details":{}}`），
不套 `detail`。本模块用 `JSONResponse(status_code=…)` 把它落出来。

## 接线

`app.py` 的 `include_router(health_probe_router)` 由接线统一做，本模块不碰。
前三条**不依赖任何服务实例**（不碰 `app.state` / 工作区 / 盘），所以直接挂 `router`，
不是工厂函数。

★ **第四条**破了这条"零依赖"：它要从 `app.state.canvas_group_executor` 读三个源。
本文件**不为它改成工厂函数**；接缝在 `_activity_service(request)` 一处，源缺席时
按"源缺席"落（回体照样 200）。

⚠️ 接线还有第二件事：路由表 `tests/server/test_app_router_wiring_m8_m9_m10.py`
里 M10-a 这一族现在是 **4 条**，那张表是集合**相等**断言，少一条就红。

## 未实现 / 不采用（不是差异）

- `HealthModule` 的 DI 装配：④「处境不同」（构造注入 → 本模块级单例）。
- `@HealthCheck()` 的 `swaggerDocumentation` 那半：本仓无 swagger 层。
- `DELETE api/health/suspend-lease`（M10-b）：不在本文件里。
- `GET api/health/activity` 的旧判词已改为**后置**：不是"建不出来"，是"要时再补"；
  补的当刻形状仍是**裁剪过的**（本仓只出 8 键，不是 30+ 键的完整快照），逐键记录在
  `canvas/runtime_health.py` 的模块头与落地记录。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from canvas.health_probe import (
    CACHE_CONTROL_HEADER_NAME,
    CACHE_CONTROL_HEADER_VALUE,
    GATEWAY_NONCE_HEADER_NAME,
    HealthCheckOutcome,
    gateway_nonce,
    health_check_service,
)
# 挂起排空租约：`?drain=1` 那一半**真的改状态**。
# 这是本仓那个 ◐「释放的闸无消费者」的**第一个消费点**（`lease_heartbeat.py` 模块头的「消费面」表）。
from canvas.lease_heartbeat import (
    acquire_suspend_drain_lease,
    release_suspend_drain_lease,
)
from canvas.runtime_health import RuntimeHealth
from engines.generation_ledger import GenerationLedger

router = APIRouter()

# 四条路由的路径字面量。
# 前导 `/` 是框架补的（`Controller("api/health")` + `Get("live")`），本仓自己写全。
HEALTH_LIVE_PATH: Final = "/api/health/live"
HEALTH_READY_PATH: Final = "/api/health/ready"
HEALTH_CHECK_PATH: Final = "/api/health"
HEALTH_ACTIVITY_PATH: Final = "/api/health/activity"

# `@Query("drain")`按**字面量**比：字符串
# 全等，不是"真值"——`true` / `0` / 空串一律不算（见 `test_health_activity_routes.py`
# 那条参数化用例）。
DRAIN_QUERY_PARAM: Final = "drain"
DRAIN_LITERAL: Final = "1"

# 三条处理器传的都是**空数组**。
# `HealthModule` 的 providers 里没有任何 `HealthIndicator`，
# 所以这不是"暂时留空"——这三个入口**永远**是空的。
HEALTH_INDICATORS: Final = ()


def _health_response(outcome: HealthCheckOutcome, *, with_nonce: bool) -> JSONResponse:
    """把一次 `check()` 的结局落成响应。

    `Cache-Control` 无条件挂（框架的 Header 装饰器与写头动作也都是无条件的）；
    `X-Gateway-Nonce` 只有 `live` 走（`with_nonce`），且**非空才挂**。

    Why 不用 `HTTPException(status_code=503, detail=…)`：那会回
    `{"detail": …}` 而**本路由的体是 result 本身**（真值对象原样返回）。
    差一个键就是差一条契约。
    """
    response = JSONResponse(status_code=outcome.status_code, content=outcome.body)
    response.headers[CACHE_CONTROL_HEADER_NAME] = CACHE_CONTROL_HEADER_VALUE
    if with_nonce:
        nonce = gateway_nonce()
        if nonce:
            response.headers[GATEWAY_NONCE_HEADER_NAME] = nonce
    return response


# `response_model=None`：返回的是 `Response` 本体，FastAPI 不该去推一个响应模型
# （本仓没有根据返回类型自动生成响应模型的那一层）。
@router.get(HEALTH_LIVE_PATH, response_model=None)
async def health_live_route() -> Response:
    """`GET api/health/live` —— 进程存活。**唯一挂 nonce 头的一条**。"""
    return _health_response(
        await health_check_service.check(HEALTH_INDICATORS), with_nonce=True
    )


@router.get(HEALTH_READY_PATH, response_model=None)
async def health_ready_route() -> Response:
    """`GET api/health/ready` —— 就绪。**不挂 nonce 头。**"""
    return _health_response(
        await health_check_service.check(HEALTH_INDICATORS), with_nonce=False
    )


@router.get(HEALTH_CHECK_PATH, response_model=None)
async def health_check_route() -> Response:
    """`GET api/health` —— 组合探针（向后兼容的入口）。**不挂 nonce 头。**"""
    return _health_response(
        await health_check_service.check(HEALTH_INDICATORS), with_nonce=False
    )


# ── 第四条：GET api/health/activity（200，**不挂 Cache-Control**）──────


def _activity_service(request: Request) -> RuntimeHealth:
    """从**现有挂点**取那三个源（不另建账本／不另造在跑表）。

    | 源 | 挂点 | 缺了怎么办 |
    |---|---|---|
    | 在途账本 | `app.state.canvas_group_executor.generate_engine.ledger` | 那一键**不出现** ＋ `background_activity_unknown: true` |
    | 易失票 | 同引擎的 `volatile_task_ids`（`set[str]`） | 同上 |
    | 在跑执行 | `app.state.canvas_group_executor.running`（`{groupId: …}`） | 同上 |

    ★ 账本那道闸用 `isinstance(..., GenerationLedger)`：与 `generation_task_query._ledger`
    ／`generation_metrics._ledger` 同一条判据——认不出来的对象**不许**当成"我数过账本了"
    （那种做法会把一个形状像的东西读成"没有活"）。另两个源判"是不是容器"（`set` / `Mapping`），
    同样不猜。
    """
    executor = getattr(request.app.state, "canvas_group_executor", None)
    engine = getattr(executor, "generate_engine", None)
    ledger = getattr(engine, "ledger", None)
    volatile = getattr(engine, "volatile_task_ids", None)
    running = getattr(executor, "running", None)
    return RuntimeHealth(
        ledger=ledger if isinstance(ledger, GenerationLedger) else None,
        volatile_task_ids=volatile if isinstance(volatile, (set, frozenset)) else None,
        running_groups=running if isinstance(running, Mapping) else None,
    )


@router.get(HEALTH_ACTIVITY_PATH, response_model=None)
async def health_activity_route(request: Request, drain: str | None = None) -> Any:
    """`GET api/health/activity` —— 运行时活动快照＝ **200**。

    ## 处理器体（六行语义）

    1. drain 的字面量等于 1 才算 draining（不按真值）。
    2. draining 时先抬闸，acquire 挂起排空租约。
    3. 再算活动快照。
    4. draining 且快照不安全时立刻释放租约。
    5. 返回活动快照。

    ★ **先抬闸、再算快照**，所以 `safe_to_suspend=true` 的那份响应**证明**此后不会有
    外部触发的新活起来；不安全就**立刻放**，免得挡住别人
    （`DELETE api/health/suspend-lease` 那条 abort 路走的是同一个 release）。
    ★ **响应形状不因 drain 改变**——租约是否拿到只由 `safe_to_suspend` 隐含。
    ★ 本文件**不 try/except 包这一条**：这条处理链没有局部 catch，
    异常走框架的默认出口。活动快照那三个源各自已经兜过一层
    （源炸了 ⇒ 那一格计 0 ＋ `background_activity_unknown`，见新件），所以这一条
    正常路径上不抛。

    ## 状态码 200 与"不挂 `Cache-Control`"

    GET 无 `@HttpCode` ⇒ 按方法默认 200；那一段装饰器里**没有 `@HealthCheck`**
    ⇒ **不挂** `Cache-Control`（同族前三条都挂）。
    这一对是这一条最容易"顺手统一"错的地方。
    """
    draining = drain == DRAIN_LITERAL
    if draining:
        acquire_suspend_drain_lease()
    activity = await _activity_service(request).get_activity_health()
    if draining and not activity["safe_to_suspend"]:
        release_suspend_drain_lease()
    return activity


__all__ = [
    "DRAIN_LITERAL",
    "DRAIN_QUERY_PARAM",
    "HEALTH_ACTIVITY_PATH",
    "HEALTH_CHECK_PATH",
    "HEALTH_INDICATORS",
    "HEALTH_LIVE_PATH",
    "HEALTH_READY_PATH",
    "health_activity_route",
    "health_check_route",
    "health_live_route",
    "health_ready_route",
    "router",
]
