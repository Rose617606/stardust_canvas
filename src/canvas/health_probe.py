r"""健康探针 —— `live` / `ready` / `check` 三条健康路由的服务层。

本模块是**服务层**；路由与控制器层在 `src/server/routers/health_probe.py`。

## 三条路由

| # | 路由路径 | 处理器 | 行为 |
|---|---|---|---|
| 1 | `GET api/health/live` | `live` | 有 `GATEWAY_NONCE` 就先挂 `X-Gateway-Nonce` 头，再 `health.check([])` |
| 2 | `GET api/health/ready` | `ready` | `health.check([])` |
| 3 | `GET api/health` | `check` | `health.check([])`（组合式、向后兼容的入口） |

三条**传的都是空数组** `[]`——这是本模块里唯一被三条路由走过的输入。
非空那半边（指标成功 / 失败 / 关停）只在直接调用服务层时才可达（见末节）。

## 响应体契约

`HealthCheckExecutor.execute` 必须逐格产出下面的形状（每一行都由
`tests/health_probe_test.py` 钉住）：

| 输入 | 输出 |
|---|---|
| `HealthCheckExecutor().execute([])` | `{"status":"ok","info":{},"error":{},"details":{}}` |
| 同上 + `before_application_shutdown()` | `{"status":"shutting_down","info":{},"error":{},"details":{}}` |
| `execute([memory up])` | `{"status":"ok","info":{"memory":{"status":"up","heap":1}},"error":{},"details":{"memory":{"status":"up","heap":1}}}` |
| `execute([db down])` | `{"status":"error","info":{},"error":{"db":{"status":"down","reason":"x"}},"details":{"db":{"status":"down","reason":"x"}}}` |
| `execute([db up, redis down])` | `{"status":"error","info":{"db":{"status":"up"}},"error":{"redis":{"status":"down"}},"details":{"db":{"status":"up"},"redis":{"status":"down"}}}` |
| `execute([db up(n=1), db up(n=2)])` | `{"status":"ok","info":{"db":{"status":"up","n":2}},…}`（**后写赢**） |
| `execute([probe status:"degraded"])` | `{"status":"ok","info":{},"error":{},"details":{}}`（**既非 up 也非 down 的条目被静默丢掉**） |
| `execute([抛 HealthCheckError])` | `{"status":"error","error":{"db":{"status":"down"}},…}`（**`causes` 原样进 errors，没有再套一层键**） |
| `execute([抛普通异常])` | **抛出**（`boom`）——`execute` 自己不做兜底 |
| `execute([db down])` + 关停中 | `{"status":"shutting_down",…}`（**关停盖过 error**） |

★ **`error` 是空对象不是 `null`**、**四个键的键序是 `status`/`info`/`error`/`details`**
——两样都在上面那张表里，改一个就红。

## 状态码：`check()` 的三个出口

`health.check([])` 的结局由 `HealthCheck.check` 翻成一对 `(状态码, 响应体)`：

| 汇总 `status` | 状态码 | 响应体 | 日志 |
|---|---|---|---|
| `ok` | 200 | 那个 result 本身 | 不打 |
| `error` | 503 | 那个 result 本身 | 先 `logger.error(紧凑 JSON)` |
| `shutting_down` | 503 | 那个 result 本身 | **不打** |
| 其它（不可达） | 500 | `{"message":"服务器内部错误","statusCode":500}` | 不打 |

∴ **503 的体就是 `check` 回的那个 result 本身**，不需要任何包装
（`detail` 那种包装是 FastAPI 的，本模块**没有**）。本模块把「抛」翻成
「回 `(status_code, body)`」这一件事写在 `HealthCheck.check` 的 docstring 里
——**FastAPI 没有 router 级的异常处理器，而 `app.py` 是共用件（不在这里改），不许碰**，
所以映射以**值**的形式表达。

## `Cache-Control`：**三条都有**，且 `activity` / `suspend-lease` **没有**

`live` / `ready` / `check` 三条统一挂
`Cache-Control: no-cache, no-store, must-revalidate`（本模块的两个常量供路由层使用）。

★ **`activity` 与 `suspend-lease` 这两条不带那个头**。五条健康路由里**只有三条带**，
别顺手统一。

## `X-Gateway-Nonce`：未设置与空串都等于「不启用」

- 环境变量 `GATEWAY_NONCE` 取不到 ⇒ `""`；**设成空串也还是 `""`**。
  `os.environ.get(名, "")` 就是同一语义。
- 空串在真假判断里是**假**，所以 `if value:` 已精确覆盖「空串 / 非空串」两格，
  不需要写 `!= ""`。
- 只有 `live` 挂这个头；`ready` / `check` 都不挂。

处理器返回 `Response` 对象，路由层直接把它发出去（`passthrough` 语义的等效写法）。

## ★ 上下文（`[]` 之外的东西）都**不经过**这三条路由

本仓库**没有任何 `HealthIndicator` 生产者**，而控制器那三处又写死 `[]`。
∴ `error` / 500 那两个出口**从 HTTP 路由进不去**；它们的形状保留在服务层，
但只在直接调服务层时才可达。`tests/health_probe_test.py` 的
`test_健康探针还没有生产者_已登记` 是这条边界的哨兵。
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
from dataclasses import dataclass
from typing import Any, Final, Iterable, Mapping

logger = logging.getLogger(__name__)

# ── 常量段 ──────────────────────────────────────────────────────────────
#
# 每一条都是线上协议/响应契约要求的字面量，没有一个是"顺手加的"。

# 环境变量名；未设置或空串都视为未启用。
GATEWAY_NONCE_ENV_VAR: Final = "GATEWAY_NONCE"
# `live` 响应头名字面量。
GATEWAY_NONCE_HEADER_NAME: Final = "X-Gateway-Nonce"

# 三条健康路由统一的 `Cache-Control` 值。
CACHE_CONTROL_HEADER_NAME: Final = "Cache-Control"
CACHE_CONTROL_HEADER_VALUE: Final = "no-cache, no-store, must-revalidate"

# 汇总结果的三个 `status` 字面量。
HEALTH_STATUS_OK: Final = "ok"
HEALTH_STATUS_ERROR: Final = "error"
HEALTH_STATUS_SHUTTING_DOWN: Final = "shutting_down"

# 单个指标的两个 `status` 字面量。
INDICATOR_STATUS_UP: Final = "up"
INDICATOR_STATUS_DOWN: Final = "down"

# 指标结算结果的两个状态字面量。
SETTLED_STATUS_FULFILLED: Final = "fulfilled"
SETTLED_STATUS_REJECTED: Final = "rejected"

# HTTP 状态码：成功 200、服务不可用 503。
HTTP_STATUS_OK: Final = 200
HTTP_STATUS_SERVICE_UNAVAILABLE: Final = 503
# ★ 这一格**在当前实现里不可达**（见模块 docstring 末节）：`get_result` 只会产出
# ok / error / shutting_down 三个值，500 分支只是保留了完整的三出口形状。
HTTP_STATUS_INTERNAL_SERVER_ERROR: Final = 500

# 失败日志文案的字面量。
HEALTH_CHECK_FAILED_MESSAGE: Final = "健康检查未通过！"
# 500 出口的默认 description；落成 `{message, statusCode}` 形状的体。
INTERNAL_SERVER_ERROR_MESSAGE: Final = "服务器内部错误"


@dataclass(frozen=True)
class HealthCheckOutcome:
    """一次 `check()` 的**线上结局**：状态码 + 响应体。

    `check()` 的三个出口统一收敛成 `(status_code, body)` 这一对值：
    HTTP 层只需要这一对，返回路径与异常路径在这里合流。

    ★ **为什么是 `@dataclass(frozen=True)` 而不是 `typing.NamedTuple`**（核对，不是口味）
    ——`tests/test_annotation_names_resolve.py` 那道注解闸会红。
    `typing.NamedTuple` 的 `__new__` 是标准库用 `exec` 合成的，那个命名空间里
    `__builtins__` 是**空字典**，于是字段注解里的内建名（这里就是 `dict`）求值不到，
    被闸判成「命名空间产物」。该闸的存量清单 `_KNOWN_NAMESPACE_ARTIFACTS` 可以
    登记这类产物，
    **而那份清单不是本包能碰的文件**（允许清单外）。所以本包换一个不生成那种
    `__new__` 的类型——`@dataclass` 的注解在**本模块**的命名空间里求值，内建名可用。

    核对：改前那道闸报 `命名空间产物: 6` 并**判红**（多出来的正是
    `canvas.health_probe::HealthCheckOutcome.__new__ : NameError: name 'dict' is not defined`）；
    改成 `@dataclass` 之后回到存量 `5`、全绿。
    """

    status_code: int
    body: dict[str, Any]


def gateway_nonce() -> str:
    """读 `GATEWAY_NONCE` 环境变量：未设置与空串都返回 `""`（都视为未启用）。

    `os.environ.get(名, "")` 的语义：取不到 → `""`，值本身是空串 → `""`。
    """
    return os.environ.get(GATEWAY_NONCE_ENV_VAR, "")


def is_health_check_error(err: Any) -> Any:
    """读 `err.isHealthCheckError` 属性本身，不把它规整成布尔。

    - `err` 为 `None` → 返回 `None`；
    - `err` 没有该属性（含不是对象）→ 返回 `None`；
    - 有该属性 → 原值返回（可能是 `False` / `0` / `None` 等假值）。

    调用点靠真假取反（`if not ...`），所以返回非布尔值也正确。
    """
    if err is None:
        return None
    return getattr(err, "isHealthCheckError", None)


class HealthCheckError(Exception):
    """健康检查失败时由指标抛出的异常：携带 `causes` 供执行器原样收集。

    - `is_health_check_error` 读的就是本类实例的 `isHealthCheckError` 属性
      （真值），所以该属性名是跨模块契约，不能改；
    - `causes` **原样收、不包装**：执行器把它直接推进 `errors` 列表，
      不会再套一层键；
    - `str(exc)` 是消息文本；Python 的异常类名天然是 `HealthCheckError`。

    本仓库目前**没有生产者**（没有任何指标抛它）。`tests/health_probe_test.py`
    的 `test_健康探针还没有生产者_已登记` 是哨兵：哪天 `src/` 里出现第二个
    引用本类的文件，它会变红，提示回来核对「生产者到来后这条链是否仍然成立」。
    """

    def __init__(self, message: str, causes: Any) -> None:
        super().__init__(message)
        self.isHealthCheckError = True
        self.causes = causes


def json_error_message(message: str, causes: Any) -> str:
    """把 `message` 与 `causes` 的紧凑 JSON 拼成一行日志文本。

    输出形如 `"<message> <紧凑JSON>"`：`separators=(",", ":")` 去掉 Python
    默认的空格，让 `{"db":{"status":"down"}}` 这类结果保持紧凑。
    空 `dict` 序列化为 `{}`。
    """
    return f"{message} {json.dumps(causes, separators=(',', ':'))}"


async def _settle_indicator(indicator: Any) -> tuple[str, Any]:
    """单个指标的结算格：**永不抛**，把结局包成 `(status, 值)`。

    指标既可以是同步函数也可以是协程函数：
    - 同步调用抛出的异常 → `(rejected, 异常)`，不会炸掉整批结算；
    - 返回值是 awaitable → 先 `await` 再结算；
    - 返回值是普通值 → 原样作为成功值。

    ⚠️ 只捕 `Exception`（不捕 `BaseException`）：把 `KeyboardInterrupt` /
    `CancelledError` 吞成"一个失败的健康指标"会破坏 `asyncio` 的取消语义。
    """
    try:
        value = indicator()
        if inspect.isawaitable(value):
            value = await value
        return (SETTLED_STATUS_FULFILLED, value)
    except Exception as exc:  # noqa: BLE001 —— 故意的：批量结算的语义就是接住单个失败
        return (SETTLED_STATUS_REJECTED, exc)


class HealthCheckExecutor:
    """健康检查执行器：并发结算指标，再按三态汇总。

    `is_shutting_down` 是**实例状态**。本模块底下的 `health_check_service` 是
    **模块级单例**——`shutting_down` 那格依赖这个单例状态；改成"每请求新建一个"
    会让它**永远不可达**。
    """

    def __init__(self) -> None:
        # 新执行器默认不在关停中。
        self.is_shutting_down: bool = False

    async def execute(self, health_indicators: Iterable[Any]) -> dict[str, Any]:
        """先结算全部指标，再汇总。

        **不是** try/except：这里没有兜底，指标抛出的非 `HealthCheckError`
        会一路穿出去（测试钉住：`execute` 抛 `boom`）。
        """
        results, errors = await self.execute_health_indicators(health_indicators)
        return self.get_result(results, errors)

    def before_application_shutdown(self) -> None:
        """标记进入关停中：此后 `get_result` 的 `status` 一律为 `shutting_down`。

        ★ 本仓库当前**没有任何调用点**；它保留为服务层的公开能力，
        由未来的关停编排接线。
        """
        self.is_shutting_down = True

    async def execute_health_indicators(
        self, health_indicators: Iterable[Any]
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """并发结算全部指标，分拣出 up / down 两组，并收集 `HealthCheckError.causes`。

        | 语义 | 这里的实现 |
        |---|---|
        | 所有指标并发执行，单个失败不影响其它 | `asyncio.gather(*(_settle_indicator(h) …))`——`_settle_indicator` 永不抛，所以 `gather` 不用 `return_exceptions` 也不会炸 |
        | 遍历每个指标结果对象的键值对 | `value.items()`（见下方 ⚠️） |
        | `status` 为 `"up"` 进 `results`，为 `"down"` 进 `errors` | `value.get("status")`——**必须用 `.get`**：缺键应视为"两格都不命中"，用 `[]` 会 `KeyError` |
        | 非 `HealthCheckError` 的失败直接抛出 | `raise payload` |
        | `HealthCheckError` 的 `causes` 原样进 `errors` | `errors.append(getattr(payload, "causes"))`（**不套键**） |

        ⚠️ `value` 必须是 `Mapping`：非映射结果（比如字符串）直接抛 `TypeError`，
        不猜"下标对"那种隐式行为。
        """
        results: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        settled = await asyncio.gather(
            *(_settle_indicator(indicator) for indicator in health_indicators)
        )
        for status, payload in settled:
            if status == SETTLED_STATUS_FULFILLED:
                for key, value in _entries(payload).items():
                    # status 为 "up" → 成功组
                    if _inner_status(value) == INDICATOR_STATUS_UP:
                        results.append({key: value})
                    # status 为 "down" → 失败组
                    elif _inner_status(value) == INDICATOR_STATUS_DOWN:
                        errors.append({key: value})
                continue
            # 失败原因不是 HealthCheckError → 原样抛出；
            # 是 HealthCheckError → 收集它的 causes。
            if not is_health_check_error(payload):
                raise payload
            errors.append(getattr(payload, "causes"))
        return results, errors

    def get_summary(self, results: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
        """把若干结果对象合并成一个：按键逐一覆盖，**后写赢**。"""
        summary: dict[str, Any] = {}
        for entry in results:
            summary.update(entry)
        return summary

    def get_result(
        self,
        results: Iterable[Mapping[str, Any]],
        errors: Iterable[Mapping[str, Any]],
    ) -> dict[str, Any]:
        """汇总成 `{status, info, error, details}`。**两个易错的格子**：

        1. `error` / `info` / `details` 是**空对象 `{}`**，不是 `None`；
        2. `status` 是**两次覆盖**——先 `len(errors) > 0 → "error"`，再
           `is_shutting_down → "shutting_down"`。所以**关停盖过 error**
           （`execute([db down])` + 关停中 → `"shutting_down"`，而 `error` 里仍有那条）。
        """
        result_list = list(results)
        error_list = list(errors)
        info_error_combined = result_list + error_list
        info = self.get_summary(result_list)
        error = self.get_summary(error_list)
        details = self.get_summary(info_error_combined)
        status = HEALTH_STATUS_OK
        status = HEALTH_STATUS_ERROR if len(error_list) > 0 else status
        status = HEALTH_STATUS_SHUTTING_DOWN if self.is_shutting_down else status
        # 键序固定为 status / info / error / details（响应契约的一部分）。
        return {
            "status": status,
            "info": info,
            "error": error,
            "details": details,
        }


def _entries(value: Any) -> Mapping[str, Any]:
    """取指标结果对象键值对的那一层。**只吃 `Mapping`**（见 `executeHealthIndicators`
    的 ⚠️）——非 `Mapping` 直接抛，不当成"下标对"去猜。"""
    if not isinstance(value, Mapping):
        raise TypeError(
            f"health indicator result must be a mapping, got {type(value).__name__}"
        )
    return value


def _inner_status(value: Any) -> Any:
    """读指标结果对象的 `status`——**用 `.get` 而不是 `[]`**：缺键应视为"两格都不命中"。"""
    if not isinstance(value, Mapping):
        return None
    return value.get("status")


class HealthCheck:
    """健康检查服务：把执行器的汇总结果翻成 `(状态码, 响应体)`。

    ★ **一处形状改写（唯一一处）**：异常路径在这里收敛成值——`check()` 回一个
    `HealthCheckOutcome`。**三个出口逐条对上**：

    | 汇总 `status` | 状态码 | 响应体 | 日志 |
    |---|---|---|---|
    | `ok` | 200 | 汇总结果本身 | 不打 |
    | `error` | 503 | 汇总结果本身 | 先打 `error` 级日志再返回 |
    | `shutting_down` | 503 | 汇总结果本身 | **不打** |
    | 其它（不可达） | 500 | `{"message": "服务器内部错误", "statusCode": 500}` | 不打 |

    **503 的体就是 result 本身**——不做任何包装。
    **所以体里没有 `detail`。**

    ★ 另外两处**有意保持简单、不"顺手改成更好"的地方**：

    - **失败日志走紧凑 JSON**：`error` 出口的日志文本是
      `message + " " + json.dumps(details, separators=(",", ":"))`，
      与 `json_error_message` 一致。
    - **`shutting_down` 那条不打日志**：只有返回，没有 `logger.error`。
      别"为了对称"给它补一条。

    日志用模块级 `logging`，不引入依赖注入层。
    """

    def __init__(self, executor: HealthCheckExecutor) -> None:
        self.health_check_executor = executor

    async def check(self, health_indicators: Iterable[Any]) -> HealthCheckOutcome:
        """跑一遍指标并给出**线上结局** `(状态码, 体)`。三格都是常量，见类 docstring。"""
        result = await self.health_check_executor.execute(health_indicators)
        status = result["status"]
        if status == HEALTH_STATUS_OK:
            return HealthCheckOutcome(HTTP_STATUS_OK, result)
        if status == HEALTH_STATUS_ERROR:
            # 先拼 "健康检查未通过！ <details 的紧凑 JSON>"，再打 error 日志。
            logger.error(json_error_message(HEALTH_CHECK_FAILED_MESSAGE, result["details"]))
            return HealthCheckOutcome(HTTP_STATUS_SERVICE_UNAVAILABLE, result)
        if status == HEALTH_STATUS_SHUTTING_DOWN:
            return HealthCheckOutcome(HTTP_STATUS_SERVICE_UNAVAILABLE, result)
        # `get_result` 只会给上面三个值，**这一格在当前实现里不可达**；
        # 保留完整的三出口形状，不省略。
        return HealthCheckOutcome(
            HTTP_STATUS_INTERNAL_SERVER_ERROR,
            {
                "message": INTERNAL_SERVER_ERROR_MESSAGE,
                "statusCode": HTTP_STATUS_INTERNAL_SERVER_ERROR,
            },
        )


# 进程级单例：`is_shutting_down` 因此是全局状态（`shutting_down` 依赖它）。
health_check_service: Final = HealthCheck(HealthCheckExecutor())


__all__ = [
    "CACHE_CONTROL_HEADER_NAME",
    "CACHE_CONTROL_HEADER_VALUE",
    "GATEWAY_NONCE_ENV_VAR",
    "GATEWAY_NONCE_HEADER_NAME",
    "HEALTH_CHECK_FAILED_MESSAGE",
    "HEALTH_STATUS_ERROR",
    "HEALTH_STATUS_OK",
    "HEALTH_STATUS_SHUTTING_DOWN",
    "HTTP_STATUS_INTERNAL_SERVER_ERROR",
    "HTTP_STATUS_OK",
    "HTTP_STATUS_SERVICE_UNAVAILABLE",
    "HealthCheckError",
    "HealthCheckExecutor",
    "HealthCheckOutcome",
    "HealthCheck",
    "INDICATOR_STATUS_DOWN",
    "INDICATOR_STATUS_UP",
    "INTERNAL_SERVER_ERROR_MESSAGE",
    "SETTLED_STATUS_FULFILLED",
    "SETTLED_STATUS_REJECTED",
    "gateway_nonce",
    "health_check_service",
    "is_health_check_error",
    "json_error_message",
]
