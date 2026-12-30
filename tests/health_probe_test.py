r"""健康探针路由（`src/canvas/health_probe.py` + `src/server/routers/health_probe.py`）。

★ 本文件只管**前三条**（`live` / `ready` / `check`——一个指标都没有，恒 `check([])`）。
**第四条 `GET /api/health/activity` 不在本文件**：它的服务体是
`RuntimeHealth.get_activity_health()`，判据在
`tests/server/test_health_activity_routes.py`；本文件只剩一处提到它——
`test_路由表就是那四条` 那张路由表（条数闸，加路由归它管）。

## 期望值

下面每一条用例钉的都是一项线上可观测的契约：状态码、响应体的四个键与键序、
两个响应头、日志文本、以及服务层与执行器的每个分支。期望值写在用例里，
`HealthCheckExecutor` / `HealthCheckError` / `HealthCheck` 的行为在
`src/canvas/health_probe.py` 的模块 docstring 与类 docstring 里另有对应说明。

## 一处**改写**（唯一一处）

`HealthCheck.check` 的 `error` / `shutting_down` / `default` 三个出口
收敛成 `HealthCheckOutcome(状态码, 体)`，不再是抛异常。**线上观测量相同**：
两个失败出口最终都是 `(503, result 本身)`，`default` 是 `(500, {message, statusCode})`。
理由：FastAPI 没有 router 级的异常处理器，而 `app.py` 是共用件（不在这里改）不许碰。
判别在 `test_check_四个出口`。

## 这一层管什么、不管什么

- **管**：**前三条**路由的线上形状（状态码、四个键、键序、两个响应头）、服务层每一个纯函数、
  执行器每一条分支。
- **不管**：`app.py` 的接线（本包不许碰 `src/server/app.py`，注册由「接线包」做）。
  本文件的 `client` 夹具自己 `include_router`，所以它管**路由体**；接线的判别格在
  `tests/server/test_app_router_wiring_m8_m9_m10.py` 那一族（**这一族现在是 4 条**）。
- **夹具是裸 `FastAPI()`**，不是 `create_app`：这三条**不碰 `app.state`、不碰工作区、
  不碰盘**（不许打会建真目录的路）。这是这三条的边界特征，不是偷懒——
  `asset_preview_test.py` 用 `create_app` 是因为它**要**那个服务实例。
  ⚠️ 第四条（`activity`）**要 `app.state`**，所以它不在本文件那套夹具里（见上面的开篇注）。
"""

from __future__ import annotations

import ast
import json
import logging
from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from canvas.health_probe import (
    CACHE_CONTROL_HEADER_NAME,
    CACHE_CONTROL_HEADER_VALUE,
    GATEWAY_NONCE_ENV_VAR,
    GATEWAY_NONCE_HEADER_NAME,
    HEALTH_CHECK_FAILED_MESSAGE,
    HEALTH_STATUS_ERROR,
    HEALTH_STATUS_OK,
    HEALTH_STATUS_SHUTTING_DOWN,
    HTTP_STATUS_INTERNAL_SERVER_ERROR,
    HTTP_STATUS_OK,
    HTTP_STATUS_SERVICE_UNAVAILABLE,
    INDICATOR_STATUS_DOWN,
    INDICATOR_STATUS_UP,
    INTERNAL_SERVER_ERROR_MESSAGE,
    SETTLED_STATUS_FULFILLED,
    SETTLED_STATUS_REJECTED,
    HealthCheckError,
    HealthCheckExecutor,
    HealthCheck,
    gateway_nonce,
    health_check_service,
    is_health_check_error,
    json_error_message,
)
from server.routers.health_probe import (
    HEALTH_ACTIVITY_PATH,
    HEALTH_CHECK_PATH,
    HEALTH_INDICATORS,
    HEALTH_LIVE_PATH,
    HEALTH_READY_PATH,
    router as health_probe_router,
)

# ── 响应体的四个键与它们的序（`src/canvas/health_probe.py` 的 `get_result` 返回字典）
BODY_KEYS = ["status", "info", "error", "details"]

# execute([]) 的期望输出（空指标即默认）
OK_BODY: dict[str, Any] = {"status": "ok", "info": {}, "error": {}, "details": {}}
# 同一实例调用 `before_application_shutdown()` 之后的期望输出
SHUTTING_DOWN_BODY: dict[str, Any] = {
    "status": "shutting_down",
    "info": {},
    "error": {},
    "details": {},
}


# ══════════════════════════════════════════════════════════════════════
# 一、常量段：字面量契约
# ══════════════════════════════════════════════════════════════════════


def test_常量段逐字() -> None:
    """常量段的字面量：环境变量名、响应头名、`Cache-Control` 值、三个汇总状态、
    两个指标状态、两个结算状态、三个 HTTP 状态码、两条错误文案。

    改坏了怎么红：把 `CACHE_CONTROL_HEADER_VALUE` 里的 `must-revalidate` 删掉 →
    对应断言红；把 `HEALTH_STATUS_SHUTTING_DOWN` 写成 `"shutting down"`（空格）→
    对应断言红。
    """
    assert GATEWAY_NONCE_ENV_VAR == "GATEWAY_NONCE"
    assert GATEWAY_NONCE_HEADER_NAME == "X-Gateway-Nonce"
    assert CACHE_CONTROL_HEADER_NAME == "Cache-Control"
    assert CACHE_CONTROL_HEADER_VALUE == "no-cache, no-store, must-revalidate"
    assert HEALTH_STATUS_OK == "ok"
    assert HEALTH_STATUS_ERROR == "error"
    assert HEALTH_STATUS_SHUTTING_DOWN == "shutting_down"
    assert INDICATOR_STATUS_UP == "up"
    assert INDICATOR_STATUS_DOWN == "down"
    assert SETTLED_STATUS_FULFILLED == "fulfilled"
    assert SETTLED_STATUS_REJECTED == "rejected"
    # 状态码字面量：200（GET 的默认）/ 503（服务不可用）
    assert HTTP_STATUS_OK == 200
    assert HTTP_STATUS_SERVICE_UNAVAILABLE == 503
    assert HTTP_STATUS_INTERNAL_SERVER_ERROR == 500
    assert HEALTH_CHECK_FAILED_MESSAGE == "健康检查未通过！"
    assert INTERNAL_SERVER_ERROR_MESSAGE == "服务器内部错误"


def test_三条处理器传的都是空数组() -> None:
    """三条路由传的都是空数组：`HEALTH_INDICATORS` 是空元组。

    **不是"暂时留空"**：本仓没有任何 `HealthIndicator` 生产者，三条处理器都写死
    `HEALTH_INDICATORS`（见 `src/server/routers/health_probe.py`）。

    改坏了怎么红：把这个常量改成任何一个非空元组 → 红（那时三条路由传的就不再是
    空数组了）。
    """
    assert HEALTH_INDICATORS == ()
    assert isinstance(HEALTH_INDICATORS, tuple)


# ══════════════════════════════════════════════════════════════════════
# 二、`GATEWAY_NONCE`
# ══════════════════════════════════════════════════════════════════════


def test_gateway_nonce_未设与空的都回空串(monkeypatch: pytest.MonkeyPatch) -> None:
    """**未设**与**设成空串**都回 `""`。

    `os.environ.get(名, "")` 的语义：取不到 → `""`，值本身是空串 → `""`。两个入口
    都落到 `""`。

    改坏了怎么红：写成 `os.environ[名]` → 第一格 `KeyError`（红）；写成
    `os.environ.get(名) or ""` → 三格仍绿（**这一格不咬 `or`**，见下一条）。
    """
    monkeypatch.delenv(GATEWAY_NONCE_ENV_VAR, raising=False)
    assert gateway_nonce() == ""
    monkeypatch.setenv(GATEWAY_NONCE_ENV_VAR, "")
    assert gateway_nonce() == ""


def test_gateway_nonce_非空原样回(monkeypatch: pytest.MonkeyPatch) -> None:
    """非空就是它本身。`if (GATEWAY_NONCE)` 那一格的判据在路由层，见下。"""
    monkeypatch.setenv(GATEWAY_NONCE_ENV_VAR, "abc-123")
    assert gateway_nonce() == "abc-123"


# ══════════════════════════════════════════════════════════════════════
# 三、`isHealthCheckError`
# ══════════════════════════════════════════════════════════════════════


class _FakeHealthCheckError(Exception):
    """与 `HealthCheckError` 有同名属性、但**故意不继承**它的另一个类。

    它只有两个属性：`isHealthCheckError = True` 与 `causes`。作用：证明
    `is_health_check_error` 是**鸭子判定、不是类型判定**
    （`getattr(err, "isHealthCheckError", None)`）——拿真类去测这一格，
    **写成 `isinstance` 的那种错实现也会绿**。
    """

    def __init__(self, message: str, causes: Any) -> None:
        super().__init__(message)
        self.isHealthCheckError = True
        self.causes = causes


def test_判健康检查错误_是鸭子判定不是类型判定() -> None:
    """三格：`None` → `None`；有真属性 → 那个属性；没有 → `None`。
    **返回的不是布尔**（调用点靠真假取反）。

    改坏了怎么红：把 `if err is None: return None` 删掉 → 第一格 `AttributeError`
    （`None` 也进了 `getattr`——其实 `getattr(None, …)` 不炸，会回 `None`，所以
    这一格**删了也绿**；真正的牙在第三格：把 `getattr(..., None)` 的默认值去掉 →
    第三格 `AttributeError` 红）。
    """
    assert is_health_check_error(None) is None
    assert is_health_check_error(_FakeHealthCheckError("x", {})) is True
    # `err.isHealthCheckError` 不存在 → `undefined` → `None`
    assert is_health_check_error(Exception("plain")) is None


def test_判健康检查错误_非对象也给None() -> None:
    """非对象输入（字符串 / 数字 / 列表）没有 `isHealthCheckError` 属性，`getattr` 回 `None`。"""
    assert is_health_check_error("x") is None
    assert is_health_check_error(0) is None
    assert is_health_check_error([]) is None


# ══════════════════════════════════════════════════════════════════════
# 三之二、★ `HealthCheckError` 类本体 + 生产者哨兵
# ══════════════════════════════════════════════════════════════════════
#
# 期望值：类体的四个属性行为——继承 `Exception`、消息文本、`isHealthCheckError` 真值、
# `causes` 是同一个对象。


def test_健康检查错误类本体逐字固定() -> None:
    """四个属性各一条断言：

    | 属性行为 | 期望 |
    |---|---|
    | 继承 | `issubclass(HealthCheckError, Exception)` |
    | 消息文本 | `str(HealthCheckError("db down", …)) == "db down"` |
    | `isHealthCheckError` | `exc.isHealthCheckError is True` |
    | `causes` | `exc.causes is causes`（**同一个对象**，不拷贝、不包装） |

    最后一句再串一次**真读者**：`is_health_check_error(exc) is True`——
    上面那个 `isHealthCheckError` 属性**就是它读的那一格**，
    所以名字与值都不能改。

    改坏了怎么红：把 `self.isHealthCheckError = True` 删掉 → 第五条红（判据读不到，
    执行器会把这条"指标失败"当成普通异常抛出去）；把 `self.causes = causes` 改成
    `self.causes = dict(causes)` → 第四条红（`is` 判的是同一个对象）。
    """
    causes = {"db": {"status": "down"}}
    error = HealthCheckError("db down", causes)
    assert issubclass(HealthCheckError, Exception)
    assert str(error) == "db down"
    assert error.isHealthCheckError is True
    assert error.causes is causes
    assert is_health_check_error(error) is True


# ── ★ 哨兵：健康探针的**生产者**还没建 ──────────────────────────────


def _touches_symbol(text: str, names: frozenset[str]) -> bool:
    """这段源码**真的碰了**这些名字吗——**不是"文本里出现过"**。

    判据与 `tests/lease_heartbeat_test.py` 的 `_touches_symbol` 相同：裸子串会把
    "**提到**"算成消费者，实例 `reset_user_language` ⊃ `set_user_language`。
    **本文件这边那个坑更近**：`isHealthCheckError` **含** `HealthCheckError`
    作子串（下标 2 起），而注释里会提到前者 ⇒ 裸子串**今天就会**指到不该指的格子。

    三种命中：`Name` / `Attribute` / **定义处**（`def` / `class` 的名字落在
    `FunctionDef.name` / `ClassDef.name` 上，不是 `Name` 节点）。

    ⚠️ 代价照录：`getattr(module, "HealthCheckError")` 那种**拼出来的引用**检不出来。
    """
    definition_nodes = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    return any(
        (isinstance(node, ast.Name) and node.id in names)
        or (isinstance(node, ast.Attribute) and node.attr in names)
        or (isinstance(node, definition_nodes) and node.name in names)
        for node in ast.walk(ast.parse(text))
    )


def test_健康探针还没有生产者_已登记() -> None:
    """★ **哨兵**：`HealthCheckError` 在本仓**只有定义处一处落点**。

    ### 它守的假设

    **`HealthCheckError` 一个生产者都没有** ⇒ 没有任何 `HealthIndicator` 抛它。
    执行器为它留了一支专门的分支（`src/canvas/health_probe.py` 的
    `execute_health_indicators`），但三条路由传的都是空数组（`HEALTH_INDICATORS`），
    所以网关自己那条链上不存在构造点。

    ⇒ 这条哨兵守的是**我方这半边**：`src/` 里除了定义处没有任何落点。

    ### 它怎么红、红了怎么办

    断言"**碰** `HealthCheckError` 的 `src/**/*.py` 恰好是 `{canvas/health_probe.py}`"。
    **哪天那个文件集合变了，这一条会红并打印新集合**——那就是"生产者来了"的信号，
    该回来核一遍：这一类现在**真的**从执行器入口走得到了吗？并同步更新本文件
    `_FakeHealthCheckError` 那段说明。

    **为什么必须由一条用例盯着**：**"我们这边暂时不可达"是会变的**
    ——豁免了就等于把一个已知的行为分叉压在地上，等生产者来了它会**静默生效**。

    **它不是判别格**：今天它绿是因为"没有生产者"，**不是因为行为对**。
    """
    source_root = Path(__file__).resolve().parent.parent / "src"
    names = frozenset({"HealthCheckError"})
    referencing = sorted(
        path.relative_to(source_root).as_posix()
        for path in source_root.rglob("*.py")
        if _touches_symbol(path.read_text(encoding="utf-8"), names)
    )
    assert referencing == ["canvas/health_probe.py"], (
        "碰 HealthCheckError 的文件集合变了 ⇒ 健康探针有生产者了："
        "回来核『HealthCheckError 那一格现在真的到得了』，并把本条哨兵与那条登记一起收掉。"
        f"当前集合：{referencing}"
    )


# ══════════════════════════════════════════════════════════════════════
# 四、`json_error_message`：紧凑 JSON 日志文案
# ══════════════════════════════════════════════════════════════════════


def test_错误日志文案_紧凑JSON() -> None:
    """`<message> <紧凑JSON>`——**紧凑**（无空格）。

    `error` 出口的期望日志串：
    `'健康检查未通过！ {"db":{"status":"down"}}'`

    改坏了怎么红：去掉 `separators=(",", ":")` → Python 默认输出
    `{"db": {"status": "down"}}`（多两个空格）→ 字面量断言红。
    """
    assert json_error_message("健康检查未通过！", {"db": {"status": "down"}}) == (
        '健康检查未通过！ {"db":{"status":"down"}}'
    )
    # 空 dict 序列化为 "{}"
    assert json_error_message("m", {}) == "m {}"
    # 对照：标准库默认不是这个形状——这一行说明为什么要 `separators`
    assert json.dumps({"a": 1}) == '{"a": 1}'


# ══════════════════════════════════════════════════════════════════════
# 五、`HealthCheckExecutor` —— 期望值都是线上契约
# ══════════════════════════════════════════════════════════════════════


def _up(key: str, **extra: Any) -> Any:
    async def indicator() -> dict[str, Any]:
        return {key: {"status": INDICATOR_STATUS_UP, **extra}}

    return indicator


def _down(key: str, **extra: Any) -> Any:
    async def indicator() -> dict[str, Any]:
        return {key: {"status": INDICATOR_STATUS_DOWN, **extra}}

    return indicator


async def test_execute_空指标就是那四条常量() -> None:
    """★ 本包最核心的一格：`execute([])`。

    期望输出：`{"status":"ok","info":{},"error":{},"details":{}}`

    改坏了怎么红：把 `get_result` 里的 `error` 改成 `None` → 第一条断言红
    （`{}` 是空对象、**不是 `null`**）。
    """
    executor = HealthCheckExecutor()
    assert executor.is_shutting_down is False
    result = await executor.execute([])
    assert result == OK_BODY
    assert list(result) == BODY_KEYS  # 键序也是契约（见 `src/canvas/health_probe.py` 的 `get_result`）


async def test_execute_关停中变shutting_down() -> None:
    """`before_application_shutdown()` 之后 `execute([])` →
    `{"status":"shutting_down","info":{},"error":{},"details":{}}`

    改坏了怎么红：把 `before_application_shutdown` 里的赋值删掉 → 红。
    """
    executor = HealthCheckExecutor()
    executor.before_application_shutdown()
    assert executor.is_shutting_down is True
    assert await executor.execute([]) == SHUTTING_DOWN_BODY


# 形状：(说明, 指标工厂, 期望 result)
_EXECUTE_CASES: tuple[tuple[str, Any, dict[str, Any]], ...] = (
    (
        "一个 up 指标",
        lambda: [_up("memory", heap=1)],
        {
            "status": "ok",
            "info": {"memory": {"status": "up", "heap": 1}},
            "error": {},
            "details": {"memory": {"status": "up", "heap": 1}},
        },
    ),
    (
        "一个 down 指标",
        lambda: [_down("db", reason="x")],
        {
            "status": "error",
            "info": {},
            "error": {"db": {"status": "down", "reason": "x"}},
            "details": {"db": {"status": "down", "reason": "x"}},
        },
    ),
    (
        "up + down 各一",
        lambda: [_up("db"), _down("redis")],
        {
            "status": "error",
            "info": {"db": {"status": "up"}},
            "error": {"redis": {"status": "down"}},
            "details": {"db": {"status": "up"}, "redis": {"status": "down"}},
        },
    ),
    (
        "同键两次、都 up —— 后写赢",
        lambda: [
            _async_result({"db": {"status": "up", "n": 1}}),
            _async_result({"db": {"status": "up", "n": 2}}),
        ],
        {
            "status": "ok",
            "info": {"db": {"status": "up", "n": 2}},
            "error": {},
            "details": {"db": {"status": "up", "n": 2}},
        },
    ),
    (
        "status 既非 up 也非 down —— 静默丢掉",
        lambda: [_async_result({"probe": {"status": "degraded"}})],
        OK_BODY,
    ),
)


def _async_result(value: Any) -> Any:
    async def indicator() -> Any:
        return value

    return indicator


@pytest.mark.parametrize(
    ("label", "indicators", "expected"), _EXECUTE_CASES, ids=[c[0] for c in _EXECUTE_CASES]
)
async def test_execute_逐格对固化表(
    label: str, indicators: Any, expected: dict[str, Any]
) -> None:
    """`_EXECUTE_CASES` 每一行是一组输入与期望输出。

    改坏了怎么红：
    - "后写赢"那一格 → 把 `get_summary` 改成"先写赢"（`if key not in summary`）→ 红；
    - "静默丢掉"那一格 → 把 `elif` 改成 `else`（非 up 一律进 errors）→ 红。
    """
    executor = HealthCheckExecutor()
    assert await executor.execute(indicators()) == expected


async def test_execute_关停盖过error() -> None:
    """`execute([db down])` + 关停中 → `status` 是 `"shutting_down"`，
    **而 `error` 里那条 down 仍在**。

    这是 `get_result` 里**两次覆盖** `status` 的结果——
    不是"关停时把 errors 清掉"。改坏了怎么红：把两次覆盖合成一个
    `if/elif`（关停优先、不摆 error）→ 第一条断言绿但 `error` 空 → 第二条红。
    """
    executor = HealthCheckExecutor()
    executor.before_application_shutdown()
    result = await executor.execute([_down("db")])
    assert result["status"] == HEALTH_STATUS_SHUTTING_DOWN
    assert result["error"] == {"db": {"status": "down"}}
    assert result["details"] == {"db": {"status": "down"}}


async def test_execute_健康检查错误_原样进errors() -> None:
    """抛 `HealthCheckError("boom", {db:{status:"down"}})` →
    `{"status":"error","info":{},"error":{"db":{"status":"down"}},"details":{"db":{"status":"down"}}}`

    ★ **`causes` 是不套键地推进 errors 的**（`execute_health_indicators` 里的
    `errors.append(getattr(payload, "causes"))`）——不是 `{[第一个键]: causes}`。

    改坏了怎么红：把 `getattr(payload, "causes")` 改成 `raise payload`（一律抛）→ 红。
    """
    executor = HealthCheckExecutor()

    async def indicator() -> Any:
        raise HealthCheckError("boom", {"db": {"status": "down"}})

    result = await executor.execute([indicator])
    assert result["status"] == HEALTH_STATUS_ERROR
    assert result["info"] == {}
    assert result["error"] == {"db": {"status": "down"}}
    assert result["details"] == {"db": {"status": "down"}}


async def test_execute_普通错误穿出去() -> None:
    """抛普通异常 → `execute` **自己不做兜底**，直接穿出去（`RuntimeError: boom`）。

    `execute` 的 docstring 也写明：非 `HealthCheckError` 的异常一路穿出去。

    改坏了怎么红：给 `execute` 加一层 `try/except Exception` 兜底 → 本用例红
    （那时"失败"会被静默降级成一个指标错误）。
    """
    executor = HealthCheckExecutor()

    async def indicator() -> Any:
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        await executor.execute([indicator])


def test_get_summary_后写赢() -> None:
    """后写赢：`get_summary` 对每个键依次覆盖（`dict.update`）。

    `execute([db up(1), db up(2)])` 的 `info` 是 `{"db":{...n:2}}`。
    """
    executor = HealthCheckExecutor()
    assert executor.get_summary([{"a": 1}, {"a": 2}]) == {"a": 2}
    assert executor.get_summary([{"a": 1}, {"b": 2}]) == {"a": 1, "b": 2}
    assert executor.get_summary([]) == {}


def test_get_result_三个出口都是空对象不是None() -> None:
    """`info` / `error` / `details` **恒是对象**，空的时候是 `{}`。

    键序是 `["status","info","error","details"]`；`error` 是空对象而不是 `None`。
    改坏了怎么红：把 `get_summary([])` 的初值换成 `None` → 三处断言全红。
    """
    executor = HealthCheckExecutor()
    result = executor.get_result([], [])
    assert result == OK_BODY
    assert result["info"] == {} and result["info"] is not None
    assert result["error"] == {} and result["error"] is not None
    assert result["details"] == {} and result["details"] is not None


async def test_指标结果不是映射_主动抛() -> None:
    """★ **一处登记过的分叉**（不是 bug）：JS 的 `Object.entries("ab")` 给
    `[["0","a"],["1","b"]]`（字符串/数组都能枚举），Python 的 `Mapping` 门槛把它们
    挡在门外。

    那属于"对象模型漏出来的东西"——**登记为不采用**：我方没有、
    也不打算有会回非映射的健康指标。这条钉的是"我们知道自己不收"，
    不是"我们做对了"。

    改坏了怎么红：把 `_entries` 的 `isinstance` 门槛删掉 → 走
    `"ab".items()` → `AttributeError`（不是我们那个有名字的 `TypeError`）→ 红。
    """
    executor = HealthCheckExecutor()

    async def indicator() -> Any:
        return "ab"

    with pytest.raises(TypeError, match="must be a mapping"):
        await executor.execute([indicator])


async def test_指标结果不是映射_走execute也抛() -> None:
    """上一条的第二证人：换一个非映射的输入，同一格同一答。

    同一条判据用在两处，要给出同一个结论——这里第二次用，
    结论与上一格相同（`TypeError` + 同一句 `must be a mapping`）。
    """
    executor = HealthCheckExecutor()

    async def indicator() -> Any:
        return 42

    with pytest.raises(TypeError, match="must be a mapping"):
        await executor.execute([indicator])


# ══════════════════════════════════════════════════════════════════════
# 六、`HealthCheck.check` 的四个出口
# ══════════════════════════════════════════════════════════════════════


async def test_check_ok_原样返回_200() -> None:
    """`ok` 出口：200，**体还是那个 result**。"""
    outcome = await HealthCheck(HealthCheckExecutor()).check([])
    assert outcome.status_code == HTTP_STATUS_OK
    assert outcome.body == OK_BODY
    assert list(outcome.body) == BODY_KEYS


async def test_check_shutting_down_回503() -> None:
    """`shutting_down` 出口：**503 + result 本身**（`HTTP_STATUS_SERVICE_UNAVAILABLE`
    是 503；体对真值对象原样返回）。

    ★ **这条不写日志**——该出口只有返回，没有 `logger.error`。别"为了对称"补。
    """
    executor = HealthCheckExecutor()
    executor.before_application_shutdown()
    outcome = await HealthCheck(executor).check([])
    assert outcome.status_code == HTTP_STATUS_SERVICE_UNAVAILABLE
    assert outcome.body == SHUTTING_DOWN_BODY
    # 体**不是** FastAPI 那个 {"detail": …} 包装
    assert "detail" not in outcome.body


async def test_check_default_回500_那条死路() -> None:
    """`default` 出口：500。

    ★ **这一格在当前实现里是不可达的**（`get_result` 只会给 ok / error /
    shutting_down）——保留完整的分支形状，并登记。

    体的形状：`{"message":"服务器内部错误","statusCode":500}`。
    """

    class _BogusStatusExecutor(HealthCheckExecutor):
        async def execute(self, health_indicators: Any) -> dict[str, Any]:
            return {"status": "bogus", "info": {}, "error": {}, "details": {}}

    outcome = await HealthCheck(_BogusStatusExecutor()).check([])
    assert outcome.status_code == HTTP_STATUS_INTERNAL_SERVER_ERROR
    assert outcome.body == {
        "message": INTERNAL_SERVER_ERROR_MESSAGE,
        "statusCode": HTTP_STATUS_INTERNAL_SERVER_ERROR,
    }


async def test_错误分支_先打日志再回503(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """`error` 出口：先拼日志文本，再打 `error` 级日志，最后回 503。

    **先打日志、再返回**——顺序是契约的一部分（"禁止静默失败"那条工程规范在这里
    正好同向）。期望的日志串：
    `'健康检查未通过！ {"db":{"status":"down"}}'`

    改坏了怎么红：把 `logger.error(...)` 那一行删掉 → 第一条断言红（`caplog`
    里一条 ERROR 都没有）。
    """

    async def indicator() -> Any:
        return {"db": {"status": INDICATOR_STATUS_DOWN}}

    with caplog.at_level(logging.ERROR, logger="canvas.health_probe"):
        outcome = await HealthCheck(HealthCheckExecutor()).check([indicator])

    assert outcome.status_code == HTTP_STATUS_SERVICE_UNAVAILABLE
    assert outcome.body["status"] == HEALTH_STATUS_ERROR
    records = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(records) == 1
    assert records[0].getMessage() == '健康检查未通过！ {"db":{"status":"down"}}'


# ══════════════════════════════════════════════════════════════════════
# 七、三条路由（TestClient）
# ══════════════════════════════════════════════════════════════════════


@pytest.fixture
def client() -> Iterator[TestClient]:
    """路由体那一半：自己 `include_router`（接线归「接线包」，本包不许碰 app.py）。

    **裸 `FastAPI()` 不是 `create_app`**：这三条不碰 `app.state`、不建工作区、
    不落任何文件（不许打会建真目录的路）。这是这三条的边界特征——
    `asset_preview_test.py` 用 `create_app` 是因为它**要** `app.state.canvas_service`。
    """
    app = FastAPI()
    app.include_router(health_probe_router)
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.fixture
def shutting_down() -> Iterator[None]:
    """把**模块级单例**推进关停态，收尾复原。

    走的是 `before_application_shutdown` 方法，不是直接改属性——这样"那一格状态机"
    也在判别里。复原放在 `finally`，否则会把后面所有用例一起带红
    （单例是进程级的，这正是当前实现的行为）。
    """
    executor = health_check_service.health_check_executor
    executor.before_application_shutdown()
    try:
        yield
    finally:
        executor.is_shutting_down = False


def test_路由表就是那四条() -> None:
    """`/api/health` 前缀下的四条 GET 路由。

    数法：遍历 `router.routes`（只 import，不发请求）。**4 条**——多一条少一条都红。
    ⚠️ 这是一个**条数闸**：往这个 router 里加路由会红，**那不是假红**，
    是"健康探针的 HTTP 面变了"。★ 第四条 `GET /api/health/activity` 也在这张表里
    （那条路由的体/头/副作用与这三条**不同源**，判据在
    `tests/server/test_health_activity_routes.py`，本文件只钉"它在路由表上"）。
    """
    operations = sorted(
        (sorted(route.methods)[0], route.path) for route in health_probe_router.routes
    )
    assert operations == [
        ("GET", HEALTH_CHECK_PATH),
        ("GET", HEALTH_ACTIVITY_PATH),
        ("GET", HEALTH_LIVE_PATH),
        ("GET", HEALTH_READY_PATH),
    ]
    assert HEALTH_LIVE_PATH == "/api/health/live"
    assert HEALTH_READY_PATH == "/api/health/ready"
    assert HEALTH_CHECK_PATH == "/api/health"
    assert HEALTH_ACTIVITY_PATH == "/api/health/activity"


@pytest.mark.parametrize("path", [HEALTH_LIVE_PATH, HEALTH_READY_PATH, HEALTH_CHECK_PATH])
def test_三条都回200与那个体(client: TestClient, path: str) -> None:
    """四键体 + GET 的默认 200。"""
    response = client.get(path)
    assert response.status_code == HTTP_STATUS_OK, response.text
    assert response.json() == OK_BODY
    assert list(response.json()) == BODY_KEYS


@pytest.mark.parametrize("path", [HEALTH_LIVE_PATH, HEALTH_READY_PATH, HEALTH_CHECK_PATH])
def test_三条都带CacheControl(client: TestClient, path: str) -> None:
    """三条都挂 `Cache-Control: no-cache, no-store, must-revalidate`。

    **三条都有**，而**同族的 activity / suspend-lease 都没有**——那两条
    本包一条都没带，所以这里只钉这三条。

    改坏了怎么红：把路由里 `response.headers[CACHE_CONTROL_HEADER_NAME] = …`
    那一行删掉 → 三条一起红。
    """
    response = client.get(path)
    assert response.headers[CACHE_CONTROL_HEADER_NAME] == CACHE_CONTROL_HEADER_VALUE
    # 两段字面量各自在场（防"看起来像"）
    assert "no-store" in response.headers[CACHE_CONTROL_HEADER_NAME]
    assert "must-revalidate" in response.headers[CACHE_CONTROL_HEADER_NAME]


def test_只有live挂nonce头(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """`live` 处理器挂 `X-Gateway-Nonce` 头——**只有 live**。

    改坏了怎么红：把 `with_nonce=True` 挪到 `ready` 上 → 第二条断言红。
    """
    monkeypatch.setenv(GATEWAY_NONCE_ENV_VAR, "nonce-from-env")

    live = client.get(HEALTH_LIVE_PATH)
    ready = client.get(HEALTH_READY_PATH)
    check = client.get(HEALTH_CHECK_PATH)

    assert live.headers[GATEWAY_NONCE_HEADER_NAME] == "nonce-from-env"
    assert GATEWAY_NONCE_HEADER_NAME not in ready.headers
    assert GATEWAY_NONCE_HEADER_NAME not in check.headers


def test_nonce为空时不挂头(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """空串在真假判断里是**假** ⇒ **不设那个头**（`GATEWAY_NONCE` 视为未启用）。

    ★ 这一格是字符串：`if value:` 对"空串 / 非空串"的判断是精确的。

    改坏了怎么红：把 `if nonce:` 那一层删掉（无条件 `setDefault`）→ 第一条红。
    """
    monkeypatch.delenv(GATEWAY_NONCE_ENV_VAR, raising=False)
    response = client.get(HEALTH_LIVE_PATH)
    assert response.status_code == HTTP_STATUS_OK
    assert GATEWAY_NONCE_HEADER_NAME not in response.headers

    # 设成空串：与"未设"同行为
    monkeypatch.setenv(GATEWAY_NONCE_ENV_VAR, "")
    response = client.get(HEALTH_LIVE_PATH)
    assert GATEWAY_NONCE_HEADER_NAME not in response.headers


def test_关停中三条都回503(
    client: TestClient, shutting_down: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """关停态下三条都回 **503 + result 本身**。

    ★ **体里没有 `detail`**——体就是
    `{"status":"shutting_down","info":{},"error":{},"details":{}}`。
    用 `HTTPException(detail=…)` 会多一个 `detail` 键，是本包特意避开的那条路。

    改坏了怎么红：把 `_health_response` 改成恒 `status_code=200` → 三条一起红。
    """
    monkeypatch.setenv(GATEWAY_NONCE_ENV_VAR, "n")
    for path in (HEALTH_LIVE_PATH, HEALTH_READY_PATH, HEALTH_CHECK_PATH):
        response = client.get(path)
        assert response.status_code == HTTP_STATUS_SERVICE_UNAVAILABLE, response.text
        assert response.json() == SHUTTING_DOWN_BODY
        assert "detail" not in response.json()
        # 503 也带 Cache-Control（那个头挂在路由上，与状态码无关）
        assert response.headers[CACHE_CONTROL_HEADER_NAME] == CACHE_CONTROL_HEADER_VALUE
    # `live` 的 nonce 头照旧（它挂在处理器里、在 check 之外）
    assert client.get(HEALTH_LIVE_PATH).headers[GATEWAY_NONCE_HEADER_NAME] == "n"
