r"""M · `GET /api/health/activity`（活动口）—— 路由体 ＋ 服务层。

## 期望值从哪来（对端行为 ＋ 我方最小诚实形状，两路分开）

**对端那一条口的行为**：

| 这一格 | 对端行为 |
|---|---|
| 路径 / 方法 | `/api/health/activity`（控制器前缀 `api/health` ＋ 方法名 `activity`） |
| 状态码 **200** | 没有声明状态码装饰器 ⇒ GET 走框架默认的 200 |
| **不挂 `Cache-Control`** | 同族 live/ready/check 三条**都挂**健康检查装饰器；activity 这一条没挂 |
| `?drain=1` 兼作挂起排空租约 | **只认字面量 `"1"`**；先抬闸 → 算快照 → 不安全**立刻放** |
| 三个条件键的名字 | `active_durable_generations` / `active_volatile_generations` / `active_dag_watches` |
| `blocking_reasons` 的三条子句 | `active_generation_records:N` / `volatile_generation_records:N` / `active_dag_watches:N` |
| `safe_to_suspend` | 理由表为空 ⇒ 可挂起 |
| 阻塞数怎么数 | `cloud_pending + local_materialization_pending + needs_user_action 且没有 userActionVisibleAt` |

**我方那半（最小诚实形状）**：只回有真值的键，
其余键**没对端就不填**（不填 0＝不编数，同
`src/server/routers/generation_metrics.py` 的 `active_generation_records_body`）；
`background_activity_unknown` 恒真（我方比对端少 8 个 pending 源）。

## 夹具

服务层用**裸对象**（不建 app）；路由体那一半与 M10-a 同一夹具口径：**裸 `FastAPI()` ＋
自己 `include_router`**（接线归接线包，本文件不碰 `app.py`）。租约是**模块级单例**，
每个用例前后都清一遍（`release_suspend_drain_lease`）。
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from canvas.asset_center.paths import STARDUST_DATA_DIR_ENV
from canvas.lease_heartbeat import (
    is_suspend_draining,
    release_suspend_drain_lease,
)
from canvas.runtime_health import (
    ACTIVE_DAG_WATCHES_KEY,
    ACTIVE_DURABLE_GENERATIONS_KEY,
    ACTIVE_VOLATILE_GENERATIONS_KEY,
    BACKGROUND_ACTIVITY_UNKNOWN_KEY,
    BLOCKING_REASONS_KEY,
    SAFE_TO_CLOSE_KEY,
    SAFE_TO_RESTART_KEY,
    SAFE_TO_SUSPEND_KEY,
    RuntimeHealth,
    blocking_generation_count,
)
from engines.generation_ledger import (
    RECOVERY_PHASE_CLOUD_PENDING,
    RECOVERY_PHASE_LOCAL_MATERIALIZATION_PENDING,
    RECOVERY_PHASE_NEEDS_USER_ACTION,
    GenerationLedger,
)
from server.routers.health_probe import router as health_probe_router


@pytest.fixture(autouse=True)
def _isolate_queue_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """队列根隔离到 tmp：本文件 6 处建账本都不传 `queue_root_dir`，不隔离就会把
    在途记录写进真机 `~/StardustCanvas`（IT-5 红1 根因）。env 在建账本之前落好。"""
    monkeypatch.setenv(STARDUST_DATA_DIR_ENV, str(tmp_path / "hub"))


ACTIVITY_URL = "/api/health/activity"

# 三条理由子句的形状（`<理由键>:<计数>`）——这里只落前缀常量。
REASON_ACTIVE_GENERATION_RECORDS = "active_generation_records"
REASON_VOLATILE_GENERATION_RECORDS = "volatile_generation_records"
REASON_ACTIVE_DAG_WATCHES = "active_dag_watches"

# 「不填」那一段的抽样：这些键**一格都不许出现**。
NOT_FILLED_KEYS = (
    "idle",
    "agent_running",
    "pending_tasks",
    "active_cloud_tasks",
    "active_file_writes",
    "last_activity_at",
    "semantic_health",
)

# 三个闸键的顺序：`safe_to_suspend` → `safe_to_restart` → `safe_to_close`
# → `blocking_reasons`。
SAFETY_KEYS = (SAFE_TO_SUSPEND_KEY, SAFE_TO_RESTART_KEY, SAFE_TO_CLOSE_KEY)


@pytest.fixture(autouse=True)
def _clean_lease() -> Iterator[None]:
    """租约是**模块级单例**（`canvas/lease_heartbeat.py` 的 `_lease_until`）——用例前后各清一次。"""
    release_suspend_drain_lease()
    yield
    release_suspend_drain_lease()


# ── 一、服务层：数法 ─────────────────────────────────────────────────


def test_阻塞数_三个相位同一句() -> None:
    """`blocking = cloud_pending + local_materialization_pending + needs_user_action 且没有可见态`。

    ★ 判据的关键是第三项**带一个减项**：`needs_user_action` 且 `userActionVisibleAt`
    **有值**的记录**不算阻塞**（用户已经看得见那张卡了，不需要拦住挂起）。
    """
    records = [
        {"recoveryPhase": RECOVERY_PHASE_CLOUD_PENDING},
        {"recoveryPhase": RECOVERY_PHASE_LOCAL_MATERIALIZATION_PENDING},
        {"recoveryPhase": RECOVERY_PHASE_NEEDS_USER_ACTION},
        {"recoveryPhase": RECOVERY_PHASE_NEEDS_USER_ACTION, "userActionVisibleAt": 1},
        # 缺键按 `cloud_pending` 处置：**算阻塞**。
        {},
    ]
    assert blocking_generation_count(records) == 4


def test_阻塞数_越界相位不计_留痕(caplog: pytest.LogCaptureFixture) -> None:
    """相位是**三格之外**的值：不计进任何一格、留痕（不许静默）。

    ⚠️ 对端那一格到不了（装载层会先把整份记录换掉）；我方读面是"逐条原样"
    （`src/engines/generation_ledger.py` 的 `read_active_records`）⇒
    这一格**真到得了**。处置与 `src/server/routers/generation_metrics.py` 的
    `active_generation_records_body` 同一条：不长第四格、不算进任何一格、warning。
    """
    import logging

    with caplog.at_level(logging.WARNING):
        assert blocking_generation_count([{"recoveryPhase": "怪值"}]) == 0
    assert any("怪值" in record.getMessage() for record in caplog.records)


def test_阻塞数_非对象记录跳过留痕() -> None:
    """一条不是对象的记录（手改过的盘面）跳过——读取面本该先丢过一遍，这里再防一层。"""
    assert blocking_generation_count([None, "x", {"recoveryPhase": RECOVERY_PHASE_CLOUD_PENDING}]) == 1


# ── 二、服务层：体 ───────────────────────────────────────────────────


async def test_三个源都在_体逐键() -> None:
    """三个源都有活 ⇒ 三键 ＋ unknown ＋ **三个闸** ＋ 三条理由 ＋ 全 False。

    键序固定：三个条件键 → unknown → `safe_to_suspend` → `safe_to_restart` →
    `safe_to_close` → `blocking_reasons`。
    """
    service = RuntimeHealth(
        ledger=_FakeLedger([{"recoveryPhase": RECOVERY_PHASE_CLOUD_PENDING}]),
        volatile_task_ids={"t1", "t2"},
        running_groups={"g1": {}},
    )
    body = await service.get_activity_health()
    assert list(body) == [
        ACTIVE_DURABLE_GENERATIONS_KEY,
        ACTIVE_VOLATILE_GENERATIONS_KEY,
        ACTIVE_DAG_WATCHES_KEY,
        BACKGROUND_ACTIVITY_UNKNOWN_KEY,
        SAFE_TO_SUSPEND_KEY,
        SAFE_TO_RESTART_KEY,
        SAFE_TO_CLOSE_KEY,
        BLOCKING_REASONS_KEY,
    ]
    assert body == {
        ACTIVE_DURABLE_GENERATIONS_KEY: 1,
        ACTIVE_VOLATILE_GENERATIONS_KEY: 2,
        ACTIVE_DAG_WATCHES_KEY: 1,
        BACKGROUND_ACTIVITY_UNKNOWN_KEY: True,
        SAFE_TO_SUSPEND_KEY: False,
        SAFE_TO_RESTART_KEY: False,
        SAFE_TO_CLOSE_KEY: False,
        BLOCKING_REASONS_KEY: [
            f"{REASON_ACTIVE_GENERATION_RECORDS}:1",
            f"{REASON_VOLATILE_GENERATION_RECORDS}:2",
            f"{REASON_ACTIVE_DAG_WATCHES}:1",
        ],
    }


async def test_三个闸键同真同假_同一条式子() -> None:
    """★ **三个闸键共用同一条判据**（两条判断式相同）：

    三个键**共用同一个理由表**（拆成三个键只是给读的人看，闸本体同一套判据）。
    两个方向都钉：有活时三个都 False、没活时三个都 True。**不许只填一个**——
    那会让读的人以为另外两个另有判据（而对端并没有）。
    """
    busy = await RuntimeHealth(
        ledger=_FakeLedger([]), volatile_task_ids={"t1"}, running_groups={}
    ).get_activity_health()
    assert [busy[key] for key in SAFETY_KEYS] == [False, False, False], busy
    idle = await RuntimeHealth(
        ledger=_FakeLedger([]), volatile_task_ids=set(), running_groups={}
    ).get_activity_health()
    assert [idle[key] for key in SAFETY_KEYS] == [True, True, True], idle


async def test_源缺席_那一键不出现_unknown为真(tmp_path: Path) -> None:
    """源缺席 ⇒ 那一键**不出现**（三个条件键按源是否存在展开）。

    ★ 与"值是 0"是两件事：0 会被读成"我数过了，没有活"；缺键才是"这一格我没有源"。
    """
    service = RuntimeHealth(ledger=None, volatile_task_ids=None, running_groups=None)
    body = await service.get_activity_health()
    assert list(body) == [
        BACKGROUND_ACTIVITY_UNKNOWN_KEY,
        SAFE_TO_SUSPEND_KEY,
        SAFE_TO_RESTART_KEY,
        SAFE_TO_CLOSE_KEY,
        BLOCKING_REASONS_KEY,
    ]
    assert body[BACKGROUND_ACTIVITY_UNKNOWN_KEY] is True
    assert body[SAFE_TO_SUSPEND_KEY] is True
    assert body[BLOCKING_REASONS_KEY] == []


async def test_源都在但都没活_safe为真_理由空() -> None:
    service = RuntimeHealth(
        ledger=_FakeLedger([]), volatile_task_ids=set(), running_groups={}
    )
    body = await service.get_activity_health()
    assert body[SAFE_TO_SUSPEND_KEY] is True
    assert [body[key] for key in SAFETY_KEYS] == [True, True, True]
    assert body[BLOCKING_REASONS_KEY] == []
    assert body[ACTIVE_DURABLE_GENERATIONS_KEY] == 0


async def test_账本读炸_计0且unknown为真_留痕(caplog: pytest.LogCaptureFixture) -> None:
    """账本读面按契约**不抛**（坏文件 ⇒ 空表）；真抛了也不许 500——按对端那一支：
    捕获后把 unknown 置真 ＋ 计 0。

    ⚠️ 这一格里 0 是**对端自己的值**（不是"填 0 编数"）：它旁边那格 `unknown: true`
    就是"这个 0 不算数"的声明。留痕是工程规范第 7 条（禁止静默失败）。
    """
    import logging

    with caplog.at_level(logging.ERROR):
        service = RuntimeHealth(
            ledger=_ExplodingLedger(), volatile_task_ids=set(), running_groups={}
        )
        body = await service.get_activity_health()
    assert body[ACTIVE_DURABLE_GENERATIONS_KEY] == 0
    assert body[BACKGROUND_ACTIVITY_UNKNOWN_KEY] is True
    assert any("账本" in record.getMessage() for record in caplog.records)


async def test_不填的键一格都不许出现() -> None:
    """最小诚实形状：**没对端就不填**（不填 0＝不编数，同
    `src/server/routers/generation_metrics.py` 的 `active_generation_records_body`）。

    这里钉的是"它们一个都不许冒出来"。
    """
    service = RuntimeHealth(
        ledger=_FakeLedger([]), volatile_task_ids=set(), running_groups={}
    )
    body = await service.get_activity_health()
    for key in NOT_FILLED_KEYS:
        assert key not in body, key


# ── 三、路由体（裸 FastAPI ＋ 真 router）─────────────────────────────


def _activity_client(
    *,
    ledger: Any = None,
    volatile: Any = None,
    running: Any = None,
    wired: bool = True,
) -> TestClient:
    """裸 `FastAPI()` ＋ 真 router；`app.state` 上按需挂一个执行器替身。

    ⚠️ 账本那一格传**真 `GenerationLedger`**：路由层那道 `isinstance` 闸认的就是它
    （形状像的东西一律按"源缺席"处置，见 `test_账本不是GenerationLedger_按源缺席处置`）。
    三个源传 `None` ＝ **这一格缺席**（键不出现），与"值是 0"是两件事。
    """
    app = FastAPI()
    app.include_router(health_probe_router)
    if wired:
        app.state.canvas_group_executor = SimpleNamespace(
            generate_engine=SimpleNamespace(ledger=ledger, volatile_task_ids=volatile),
            running=running,
        )
    return TestClient(app)


def test_200_不挂CacheControl_键就是那八个(tmp_path: Path) -> None:
    """★ 与三条兄弟的**唯一形状差**：`activity` 没挂健康检查装饰器 ⇒ **不带
    `Cache-Control`**（同族那三条都带）。

    状态码 200（GET 的默认值）。带的是**裸 dict**，所以键序就是体里那个次序。
    """
    with _activity_client(
        ledger=GenerationLedger(workspace_dir=tmp_path), volatile=set(), running={}
    ) as client:
        response = client.get(ACTIVITY_URL)
    assert response.status_code == 200, response.text
    assert "Cache-Control" not in response.headers, dict(response.headers)
    body = response.json()
    assert list(body) == [
        ACTIVE_DURABLE_GENERATIONS_KEY,
        ACTIVE_VOLATILE_GENERATIONS_KEY,
        ACTIVE_DAG_WATCHES_KEY,
        BACKGROUND_ACTIVITY_UNKNOWN_KEY,
        SAFE_TO_SUSPEND_KEY,
        SAFE_TO_RESTART_KEY,
        SAFE_TO_CLOSE_KEY,
        BLOCKING_REASONS_KEY,
    ]


def test_没挂执行器_照回200_源缺席() -> None:
    """没接执行器（空 app）**不是** 500：三个源都缺席 ⇒ 条件键不出现、unknown 为真。

    对端那三个源是**可选注入**，源不在时照样回一份体——本口走同一条形状；
    "没接引擎"的 503 是**别**几条口（直跑口 / 提交口）的规矩，它们答不出来就是没答案。
    """
    app = FastAPI()
    app.include_router(health_probe_router)
    with TestClient(app) as client:
        response = client.get(ACTIVITY_URL)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body[BACKGROUND_ACTIVITY_UNKNOWN_KEY] is True
    assert ACTIVE_DURABLE_GENERATIONS_KEY not in body


# ── 四、`?drain=1`（**唯一能真改状态的一格**）───────────────────────


def test_drain1_安全时抬闸_响应形状不变(tmp_path: Path) -> None:
    """★ **拔牙发三**：`?drain=1` ∧ `safe_to_suspend=true` ⇒ 租约**被抬起**。

    这条口是那个租约的**第一个消费者**（`canvas/lease_heartbeat.py` 的「消费面」表：
    此前零消费点）。响应形状**不因 drain 改变**——租约是否拿到只由 `safe_to_suspend` 隐含。
    """
    with _activity_client(
        ledger=GenerationLedger(workspace_dir=tmp_path), volatile=set(), running={}
    ) as client:
        plain = client.get(ACTIVITY_URL).json()
        assert is_suspend_draining() is False, "普通请求不该碰租约"
        drained = client.get(f"{ACTIVITY_URL}?drain=1")
    assert drained.status_code == 200, drained.text
    assert drained.json() == plain, "响应形状不因 drain 改变"
    assert is_suspend_draining() is True, "安全却没抬闸"


def test_drain1_不安全时立刻放闸(tmp_path: Path) -> None:
    """★ **拔牙发四**：`?drain=1` ∧ `safe_to_suspend=false` ⇒ 租约**立刻被释放**。

    为什么是"先抬后放"而不是"算完再抬"：先抬闸，所以 `safe_to_suspend=true`
    的那份响应**证明**此后不会有新的外部触发活起来。不安全就立刻放，免得挡住别人。
    """
    with _activity_client(
        ledger=GenerationLedger(workspace_dir=tmp_path),
        volatile={"volatile-1"},
        running={},
    ) as client:
        response = client.get(f"{ACTIVITY_URL}?drain=1")
    assert response.status_code == 200, response.text
    assert response.json()[SAFE_TO_SUSPEND_KEY] is False
    assert is_suspend_draining() is False, "不安全却没放闸"


@pytest.mark.parametrize("query", ["drain=0", "drain=true", "drain=", "drain", "dr=1"])
def test_只认字面量1(query: str, tmp_path: Path) -> None:
    """**字符串全等 `"1"`**，不是"真值"：`true` / `0` / 空串
    一律不算（拿它们当"要排空"就是把一个没被请求的动作做了）。"""
    with _activity_client(
        ledger=GenerationLedger(workspace_dir=tmp_path), volatile=set(), running={}
    ) as client:
        response = client.get(f"{ACTIVITY_URL}?{query}")
    assert response.status_code == 200, response.text
    assert is_suspend_draining() is False, query


def test_drain1_重复请求_第二次仍安全(tmp_path: Path) -> None:
    """连打两次 `?drain=1`：两次都安全 ⇒ 第二次**覆盖**租约（是赋值不是延长，
    见 `src/canvas/lease_heartbeat.py` 的 `acquire_suspend_drain_lease`）——
    所以这里只钉"仍然在租约期内"，不钉具体到期时刻。"""
    with _activity_client(
        ledger=GenerationLedger(workspace_dir=tmp_path), volatile=set(), running={}
    ) as client:
        client.get(f"{ACTIVITY_URL}?drain=1")
        assert is_suspend_draining() is True
        client.get(f"{ACTIVITY_URL}?drain=1")
    assert is_suspend_draining() is True


# ── 五、真实挂点：从 `app.state` 取那三个源 ──────────────────────────


def test_从app_state取三个源(tmp_path: Path) -> None:
    """路由那一层的接缝：`canvas_group_executor` → `generate_engine` → `ledger` /
    `volatile_task_ids`，以及执行器的 `running` 表——**既有挂点，不另建**。

    账本用**真件**（`GenerationLedger`，空工作区 ⇒ 计数 0）：这一条同时证明接缝认得真账本
    （不会被当成"源缺席"而把键抹掉）。另两个源用替身给非零值。
    """
    app = FastAPI()
    app.include_router(health_probe_router)
    app.state.canvas_group_executor = SimpleNamespace(
        generate_engine=SimpleNamespace(
            ledger=GenerationLedger(workspace_dir=tmp_path), volatile_task_ids={"volatile-1"}
        ),
        running={"group-1": {}},
    )
    with TestClient(app) as client:
        response = client.get(ACTIVITY_URL)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body[ACTIVE_DURABLE_GENERATIONS_KEY] == 0
    assert body[ACTIVE_VOLATILE_GENERATIONS_KEY] == 1
    assert body[ACTIVE_DAG_WATCHES_KEY] == 1
    assert body[SAFE_TO_SUSPEND_KEY] is False
    assert [body[key] for key in SAFETY_KEYS] == [False, False, False]
    assert body[BLOCKING_REASONS_KEY] == [
        f"{REASON_VOLATILE_GENERATION_RECORDS}:1",
        f"{REASON_ACTIVE_DAG_WATCHES}:1",
    ]


def test_账本不是GenerationLedger_按源缺席处置() -> None:
    """挂错了东西（`ledger` 不是账本类）⇒ 按**源缺席**处置：键不出现 ＋ unknown 为真。

    不许 `getattr` 到一个形状像的东西就当它是账本——那是把一个认不出来的对象
    当成"我数过账本了"（与 `src/server/routers/generation_task_query.py` 的
    `_ledger` 的 `isinstance` 判据相同）。
    """
    app = FastAPI()
    app.include_router(health_probe_router)
    app.state.canvas_group_executor = SimpleNamespace(
        generate_engine=SimpleNamespace(ledger=object(), volatile_task_ids=set()),
        running={},
    )
    with TestClient(app) as client:
        body = client.get(ACTIVITY_URL).json()
    assert ACTIVE_DURABLE_GENERATIONS_KEY not in body
    assert body[BACKGROUND_ACTIVITY_UNKNOWN_KEY] is True


# ── 夹具替身 ─────────────────────────────────────────────────────────


class _FakeLedger:
    """只实现这一格要用的读口（`read_active_records`）。"""

    def __init__(self, records: list[dict[str, Any]]) -> None:
        self._records = records

    async def read_active_records(self) -> list[dict[str, Any]]:
        return list(self._records)


class _ExplodingLedger:
    async def read_active_records(self) -> list[dict[str, Any]]:
        raise OSError("盘炸了")
