r"""B2 一条路由的线上契约：`GET /api/generate/metrics`（E-19 指标快照口）。

## 在链上的位置

这条口的完整形状是**两样东西**拼成一个对象：

① **进程内存计数器快照**（12 个键）；
② **当场从在途账本数出来的聚合** `active_generation_records`
   （`{total, by_phase×3, by_disposition×5}`）。

★ **v1 只做 ②**（账本半边）：① 那 12 格要新造一套计数器（件名「计数器埋点」），
**不在 v1 范围**。所以本文件写下的期望值**只覆盖 ②**，并有一条哨兵
（`test_哨兵_A半边十二格今天不出`）盯着"①今天不出"。

## 期望值依据本仓行为

本文件写下的键名与键序是**契约**（在文件里写死，不从被测模块 import）；逐格计数
跑**真件**，口径两处：

- `GenerationLedger.read_active_records()` 的读面语义：文件不在／读不出来／信封不对
  ⇒ **空表 ＋ 留痕、不抛**；
- `server/routers/generation_metrics.py` 的 `active_generation_records_body`：缺键/null
  折 `cloud_pending`，其余越界相位不计数，判词四格之外一律落 `none`，`total` 按记录
  条数（不是三格之和）。

## 夹具与接线

`app.include_router(...)` **在夹具里**：接线归 `app.py`（本文件不改那个文件），
所以这里显式装上本包 router（与 `tests/server/test_generation_task_query_routes.py`
同一个处置）。⚠️ 这不是"夹具替被测撑腰"——被测的处理函数、账本读面、聚合全是真件；
夹具只补那一行 `include_router`（`app.py` 里既有的那些同一动作）。**没装 router 的
app 上必然 404**，所以这一行不是装饰。

★ 已知代价：夹具自装 ⇒ **`app.py` 那一行被删掉时本文件不会红**
（那是接线哨兵 `tests/server/test_app_router_wiring*.py` 的活）。
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any, Final

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from canvas.generation_sweep import ACTIVE_GENERATIONS_FILE, GENERATION_QUEUE_DIR
from engines.comfyui_engine import ENGINE_BACKEND
from engines.generation_ledger import GenerationLedger
from server.app import create_app
from server.routers import generation_metrics as metrics_module
from server.routers.generation_metrics import router as generation_metrics_router

# 队列根的覆写环境变量（`generation_sweep.default_generation_queue_root`）：缺省是
# `~/StardustCanvas`——用例必须把它指进 tmp，否则会碰**真机**那份全局队列表。
QUEUE_ROOT_ENV = "STARDUST_DATA_DIR"

METRICS_URL = "/api/generate/metrics"
TASK_ID = "p-7c1f2a"

# ── 期望值：在文件里写死，**不**从被测模块 import ─────────────────────
#
# Why 不 import 常量：期望值若跟着实现走，"常量改错"这一类事故就照绿。下面的键名与
# 键序是契约形状。
ACTIVE_RECORDS_KEY = "active_generation_records"
ACTIVE_RECORDS_KEYS = ["total", "by_phase", "by_disposition"]
PHASE_KEYS = [
    "cloud_pending",
    "local_materialization_pending",
    "needs_user_action",
]
DISPOSITION_KEYS = [
    "cloud_transient",
    "local_transient",
    "unknown_after_submit",
    "shutdown",
    # ★ `none` 是**桶名**、不是判词值（兜底那一格）：我方 `FAILURE_DISPOSITIONS`
    # 里没有它，账本写不出这个判词。
    "none",
]

# ① 那半边的 12 个键（计数器快照的读取面）——v1**一格都不出**，哨兵用例按这张表扫。
A_HALF_KEYS = (
    "record_asset_short_circuit",
    "completed_cache_hit",
    "completed_cache_miss",
    "async_submit_succeeded",
    "cloud_submit_success_record_persist_fail",
    "async_submit_rejected_by_cancel",
    "boot_unclean_shutdown_detected",
    "active_generation_ledger_quarantined",
    "legacy_sync_endpoint_hit",
    "local_materialization_deferred",
    "local_materialization_recovered",
    "generation_recovery_needs_user_action",
)

# `phase` / `disposition` 的"**整格缺席**"哨兵（与"显式传 None"是两格，见 `active_record`）。
_ABSENT: Final = object()


# ── 夹具 ────────────────────────────────────────────────────────────


@pytest.fixture
def queue_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """这一条 `setenv` 必须在 `create_app` **之前**跑：账本的两个根是建 app 时算的。"""
    root = tmp_path / "hub"
    monkeypatch.setenv(QUEUE_ROOT_ENV, str(root))
    return root


@pytest.fixture
def workspace_dir(tmp_path: Path) -> Path:
    """`Canvas.workspace_dir` ＝ 画布文件的父目录（在途账本挂在它下面）。"""
    return tmp_path


@pytest.fixture
def client(tmp_path: Path, queue_root: Path) -> TestClient:
    app = create_app(tmp_path / "canvas.json")
    # 接线那一行（归 `app.py`；本文件不改那个文件）。
    app.include_router(generation_metrics_router)
    with TestClient(app) as test_client:
        yield test_client


# ── 盘面帮手：直接写账本 ────────────────────────────────────────────


def active_file(workspace_dir: Path) -> Path:
    return workspace_dir / GENERATION_QUEUE_DIR / ACTIVE_GENERATIONS_FILE


def write_active_raw(workspace_dir: Path, payload: Any) -> Path:
    """把**任意**载荷写进在途账本那份文件（坏账本格要它）。"""
    path = active_file(workspace_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def write_active(workspace_dir: Path, records: list[Any]) -> Path:
    """一份**合信封**的在途账本（`schemaVersion: 2`）。"""
    return write_active_raw(
        workspace_dir,
        {
            "schemaVersion": 2,
            "records": records,
            "cancelTombstones": [],
            "turnHandoffMarkers": [],
        },
    )


def active_record(
    *,
    task_id: str = TASK_ID,
    media_type: str = "image",
    phase: Any = _ABSENT,
    disposition: Any = _ABSENT,
) -> dict[str, Any]:
    """一条在途记录（形状与 `generation_ledger.begin` 写下去的那条一致）。

    `phase` / `disposition` 不给 ⇒ **那一格整个不出现在记录里**（这是"还没失败过"的
    常态，也是缺省折 `cloud_pending` 与判词落 `none` 的触发面）；
    显式传 `None` ⇒ 键在、值是 null（同样折 `cloud_pending`，见下面那条用例）。
    """
    record: dict[str, Any] = {
        "schemaVersion": 2,
        "id": f"{media_type}:{task_id}",
        "mediaType": media_type,
        "backend": ENGINE_BACKEND,
        "taskId": task_id,
        "request": {"replace_node_id": "n1"},
        "startedAt": 1_699_999_999_000,
        "updatedAt": 1_700_000_000_000,
        "attempts": 0,
    }
    if phase is not _ABSENT:
        record["recoveryPhase"] = phase
    if disposition is not _ABSENT:
        record["lastFailureDisposition"] = disposition
    return record


def get_metrics(client: TestClient) -> dict[str, Any]:
    response = client.get(METRICS_URL)
    assert response.status_code == 200, response.text
    return response.json()


def active_records_of(client: TestClient) -> dict[str, Any]:
    return get_metrics(client)[ACTIVE_RECORDS_KEY]


# ── 一、注册形状（路径 / 方法 / 无鉴权门 / 无入参）──────────────────


def test_路径与方法固定() -> None:
    """路由表里恰好一条：路径 `/api/generate/metrics`、方法 GET。"""
    routes = list(generation_metrics_router.routes)
    assert len(routes) == 1, [route.path for route in routes]
    assert routes[0].path == METRICS_URL
    assert routes[0].methods == {"GET"}


def test_路由能被查出_说明装上了(client: TestClient, workspace_dir: Path) -> None:
    """没装 router 的 app 上必然是框架 404 —— 这一条是"夹具那一行确实起作用"的证人。"""
    write_active(workspace_dir, [active_record()])
    assert client.get(METRICS_URL).status_code == 200


def test_多余查询参数被忽略(client: TestClient, workspace_dir: Path) -> None:
    """这条口**没有查询参数**：多传就当没看见——体与不传时完全相同。"""
    write_active(workspace_dir, [active_record()])
    plain = client.get(METRICS_URL).json()
    noisy = client.get(f"{METRICS_URL}?pretty=1&limit=5").json()
    assert plain == noisy


def test_没有账号鉴权门(client: TestClient, workspace_dir: Path) -> None:
    """这条口**无鉴权**：裸请求（什么头都不带）拿到真答案。

    两条腿，缺一条就拦不住一种走法：

    ① **行为面**：一个**什么头都不带**的裸请求要拿到真答案（200 ＋ 那一格体）
       ——服务端真装了门（含中间件层装的）这里必然不是 200；
    ② **源码面**：本模块里**没有任何鉴权件**（AST：`Depends` / `Security` / `HTTPException`
       三个名字零命中；`status_code=401|403` 的响应构造也零命中）。
    """
    write_active(workspace_dir, [active_record()])
    bare = client.get(METRICS_URL, headers={})
    assert bare.status_code == 200, bare.text
    assert bare.json()[ACTIVE_RECORDS_KEY]["total"] == 1

    source = (
        Path(__file__).resolve().parents[2]
        / "src"
        / "server"
        / "routers"
        / "generation_metrics.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(source)
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
    auth_names = names & {"Depends", "Security", "HTTPException"}
    assert not auth_names, f"本模块里出现了鉴权件：{sorted(auth_names)}"
    guarded = [
        node.value.value
        for node in ast.walk(tree)
        if isinstance(node, ast.keyword)
        and node.arg == "status_code"
        and isinstance(node.value, ast.Constant)
        and node.value.value in (401, 403)
    ]
    assert guarded == [], f"本模块里出现了 401/403 响应构造：{guarded}"


# ── 二、B 半边的形状（逐键／逐序）──────────────────────────────────


def test_顶层只出账本那一个键(client: TestClient, workspace_dir: Path) -> None:
    """v1 只做账本半边 ⇒ 顶层**恰好一个键**：`active_generation_records`。"""
    write_active(workspace_dir, [])
    assert list(get_metrics(client).keys()) == [ACTIVE_RECORDS_KEY]


def test_账本聚合三键与键序(client: TestClient, workspace_dir: Path) -> None:
    """账本聚合恰好三个键，次序为：`total`、`by_phase`、`by_disposition`。"""
    write_active(workspace_dir, [])
    body = active_records_of(client)
    assert list(body.keys()) == ACTIVE_RECORDS_KEYS
    assert body["total"] == 0


def test_相位三格与键序(client: TestClient, workspace_dir: Path) -> None:
    """`by_phase` 恰好三格，次序为：`cloud_pending`、`local_materialization_pending`、
    `needs_user_action`。"""
    write_active(workspace_dir, [])
    assert list(active_records_of(client)["by_phase"].keys()) == PHASE_KEYS


def test_判词五格与键序(client: TestClient, workspace_dir: Path) -> None:
    """`by_disposition` 恰好五格，次序为：`cloud_transient`、`local_transient`、
    `unknown_after_submit`、`shutdown`、`none`。

    ★ `none` 是**正常格**：一切正常在跑、还没失败过的记录都落它，不是错误格。
    """
    write_active(workspace_dir, [])
    assert list(active_records_of(client)["by_disposition"].keys()) == DISPOSITION_KEYS


def test_哨兵_A半边十二格今天不出(client: TestClient, workspace_dir: Path) -> None:
    """**①（12 个内存计数器）今天不出**——v1 是裁剪件（只做账本半边）。

    Why 哨兵而不是"顺手把 12 格填 0"：填 0 是**编数**——我方一格计数器都没有。
    ★ **红了就是计数器落地了**（或者有人手抖把它加进来）：回来订正这一条、
    并按计数器那套的形状补期望值。
    """
    write_active(workspace_dir, [active_record()])
    body = get_metrics(client)

    def _all_keys(value: Any) -> set[str]:
        found: set[str] = set()
        if isinstance(value, dict):
            for key, item in value.items():
                found.add(key)
                found |= _all_keys(item)
        elif isinstance(value, list):
            for item in value:
                found |= _all_keys(item)
        return found

    leaked = _all_keys(body) & set(A_HALF_KEYS)
    assert leaked == set(), f"①那半边今天不该出，却出现了这些键：{sorted(leaked)}"
    assert list(body.keys()) == [ACTIVE_RECORDS_KEY]


# ── 三、空账本格 ────────────────────────────────────────────────────


def test_账本文件不在_全0_200不500(client: TestClient) -> None:
    """文件不在 ⇒ 全 0，**不是错**（第一次写之前它就是"还没有这份文件"）。"""
    body = active_records_of(client)
    assert body == {
        "total": 0,
        "by_phase": dict.fromkeys(PHASE_KEYS, 0),
        "by_disposition": dict.fromkeys(DISPOSITION_KEYS, 0),
    }


def test_空账本_全0(client: TestClient, workspace_dir: Path) -> None:
    """信封在、`records` 是空数组 ⇒ 同一格（`{total: 0, ...}`）。"""
    write_active(workspace_dir, [])
    assert active_records_of(client)["total"] == 0
    assert set(active_records_of(client)["by_phase"].values()) == {0}


# ── 四、有记录格（各相位值／各判词值）──────────────────────────────


def test_相位三值各一条(client: TestClient, workspace_dir: Path) -> None:
    """三种相位各一条 ⇒ 逐格对得上。

    ★ `needs_user_action` 在我方是**零写入方**（`RECOVERY_PHASE_NEEDS_USER_ACTION`
    只有常量定义、没有调用点）⇒ 真盘上恒 0；这一条钉的是**聚合那一步不挑相位值**
    （键在、能数），不是"我方会写它"。
    """
    write_active(
        workspace_dir,
        [
            active_record(task_id="a", phase="cloud_pending"),
            active_record(task_id="b", phase="local_materialization_pending"),
            active_record(task_id="c", phase="needs_user_action"),
        ],
    )
    body = active_records_of(client)
    assert body["total"] == 3
    assert body["by_phase"] == {
        "cloud_pending": 1,
        "local_materialization_pending": 1,
        "needs_user_action": 1,
    }


def test_判词四值各一条_其余落none(client: TestClient, workspace_dir: Path) -> None:
    """四个判词各一条 ＋ 一条"还没失败过"的 ⇒ `none` 收 1。"""
    write_active(
        workspace_dir,
        [
            active_record(task_id="a", disposition="cloud_transient"),
            active_record(task_id="b", disposition="local_transient"),
            active_record(task_id="c", disposition="unknown_after_submit"),
            active_record(task_id="d", disposition="shutdown"),
            active_record(task_id="e"),
        ],
    )
    body = active_records_of(client)
    assert body["total"] == 5
    assert body["by_disposition"] == {
        "cloud_transient": 1,
        "local_transient": 1,
        "unknown_after_submit": 1,
        "shutdown": 1,
        "none": 1,
    }


def test_缺相位键_算cloud_pending(client: TestClient, workspace_dir: Path) -> None:
    """缺 `recoveryPhase` 键 ⇒ 折 `cloud_pending`。

    `begin` 写下去的那条本来就带 `cloud_pending`；缺键这一格由聚合显式兜底。
    """
    write_active(workspace_dir, [active_record()])
    body = active_records_of(client)
    assert body["by_phase"]["cloud_pending"] == 1
    assert sum(body["by_phase"].values()) == 1


def test_相位是null_也算cloud_pending(client: TestClient, workspace_dir: Path) -> None:
    """JS 的 `??` **吃 null**（也吃 undefined）——`null ?? "cloud_pending"` 是 `cloud_pending`。

    ★ 这一格与"相位是空串"不同：`"" ?? x` 不兜底（`??` 只在 null/undefined 上兜），
    而那一种落"越界值"那一格（见 `test_怪相位值_不长第四格`）。
    """
    write_active(workspace_dir, [active_record(phase=None)])
    assert active_records_of(client)["by_phase"]["cloud_pending"] == 1


def test_缺判词键_算none(client: TestClient, workspace_dir: Path) -> None:
    """缺 `lastFailureDisposition` 键 ⇒ 落 `none` 桶——常态格。"""
    write_active(workspace_dir, [active_record()])
    assert active_records_of(client)["by_disposition"]["none"] == 1


def test_判词unknown_before_submit_算none(client: TestClient, workspace_dir: Path) -> None:
    """`unknown_before_submit` 不在聚合的四格名单里 ⇒ 落 `none`。

    写侧 `FAILURE_DISPOSITIONS` 只有四格、不收它；但账本文件里若带着这个值进来，
    聚合也只按自己的四格收（其余一律 `none`），不替写侧判合规。
    """
    write_active(workspace_dir, [active_record(disposition="unknown_before_submit")])
    body = active_records_of(client)
    assert body["by_disposition"]["none"] == 1
    assert sum(body["by_disposition"].values()) == 1


def test_混合五条_两组和都等于总数(client: TestClient, workspace_dir: Path) -> None:
    """5 条混合 ⇒ 逐格值 ＋ 两条守恒（`sum(by_phase) == total`、判词同理）。"""
    write_active(
        workspace_dir,
        [
            active_record(task_id="a"),
            active_record(task_id="b", phase="cloud_pending", disposition="cloud_transient"),
            active_record(
                task_id="c",
                phase="local_materialization_pending",
                disposition="local_transient",
            ),
            active_record(task_id="d", disposition="unknown_after_submit"),
            active_record(task_id="e", phase="cloud_pending"),
        ],
    )
    body = active_records_of(client)
    assert body["total"] == 5
    # a / d / e 三条**缺相位的**也落 cloud_pending（`?? "cloud_pending"`）⇒ 3 条显式的
    # ＋ 3 条缺省的 = 4。
    assert body["by_phase"] == {
        "cloud_pending": 4,
        "local_materialization_pending": 1,
        "needs_user_action": 0,
    }
    assert body["by_disposition"] == {
        "cloud_transient": 1,
        "local_transient": 1,
        "unknown_after_submit": 1,
        "shutdown": 0,
        "none": 2,
    }
    assert sum(body["by_phase"].values()) == body["total"]
    assert sum(body["by_disposition"].values()) == body["total"]


def test_怪相位值_不长第四格_不进三格_留痕(
    client: TestClient, workspace_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """相位值在三格之外 ⇒ 不计数、不长第四格、留痕。

    Why 要定这一格：聚合只按三格收计数，**自己不防**"长出第四格"——我方读面
    `read_active_records()` **逐条原样、不替读侧判合规** ⇒ 这个值**真到得了**，
    必须当场把它钉死。

    三条同时成立：① 三格的键集**不长第四格**（形状是契约）；② 它**不算进**任何一格
    （不编数：`cloud_pending` 兜的是 null/缺省，不是怪值）；③ `total` 按记录条数
    数它（不是三格之和）＋ 留一条 warning。
    ★ 若按 JS 的 `undefined++` 数，出网会被 `JSON.stringify` 变成 **null** ——
    那不是一个能拿来做契约的形状。
    """
    write_active(workspace_dir, [active_record(phase="weird_phase")])
    with caplog.at_level("WARNING"):
        body = active_records_of(client)
    assert list(body["by_phase"].keys()) == PHASE_KEYS
    assert sum(body["by_phase"].values()) == 0
    assert body["total"] == 1
    assert any(
        "三格之外" in record.message and "recoveryPhase" in record.message
        for record in caplog.records
    ), caplog.text


@pytest.mark.parametrize(
    "phase", ["", 0, False], ids=["空串", "零", "false"]
)
def test_假值相位_不折进cloud_pending(
    client: TestClient, workspace_dir: Path, caplog: pytest.LogCaptureFixture, phase: Any
) -> None:
    """**`??` 与 Python `or` 的那条沟**：JS 的 `??` **只在 null/undefined 上兜底**——
    空串 / `0` / `false` 都是"有值"，**不**折成 `cloud_pending`（`or` 才会折；
    那是两回事）。

    ⇒ 这一条钉住 v1 的口径：**缺省/null 才落 `cloud_pending`**
    （`test_缺相位键_算cloud_pending`／`test_相位是null_也算cloud_pending`），其余一切
    "有值但不是三格之一"的走越界那一格——不长第四格、不算进任何一格、留痕、`total`
    按记录条数（与 `test_怪相位值…` 同一处置）。

    ★ **空串是最像缺省的假值**：没有这一条，把越界相位折进 `cloud_pending` 的突变
    在空串这一格不会红（它只会改掉 `test_怪相位值…` 的期望）。
    """
    write_active(workspace_dir, [active_record(phase=phase)])
    with caplog.at_level("WARNING"):
        body = active_records_of(client)
    assert list(body["by_phase"].keys()) == PHASE_KEYS
    assert body["by_phase"]["cloud_pending"] == 0
    assert sum(body["by_phase"].values()) == 0
    assert body["total"] == 1
    assert any(
        "三格之外" in record.message and "recoveryPhase" in record.message
        for record in caplog.records
    ), caplog.text


# ── 五、坏账本格（读面兜住 ⇒ 全 0，不是 500）──────────────────────


def test_坏账本_全0_200不500(client: TestClient, workspace_dir: Path) -> None:
    """读不出来 ⇒ 空表（`read_active_records` 的既有行为：空表 ＋ 留痕、**不抛**）。

    我方读面没有内存里的"上一个好状态"可回 ⇒ 坏账本一律空表，不修、不重建。
    ★ 这条**不**走本边界的 500 支：GET 不该 500 是读面自己的判据。
    """
    path = active_file(workspace_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{ not json", encoding="utf-8")
    body = active_records_of(client)
    assert body["total"] == 0
    assert set(body["by_phase"].values()) == {0}
    assert set(body["by_disposition"].values()) == {0}


def test_schemaVersion为1的账本_全0(client: TestClient, workspace_dir: Path) -> None:
    """`schemaVersion` 不是 2 ⇒ 空表（非 2 当空文件）。"""
    write_active_raw(
        workspace_dir, {"schemaVersion": 1, "records": [active_record()]}
    )
    assert active_records_of(client)["total"] == 0


def test_records不是数组_全0(client: TestClient, workspace_dir: Path) -> None:
    """信封在、`records` 不是数组 ⇒ 空表（读面那一支）。"""
    write_active_raw(workspace_dir, {"schemaVersion": 2, "records": {"a": 1}})
    assert active_records_of(client)["total"] == 0


def test_一条不是对象_读面已丢_总数只数剩下的(
    client: TestClient, workspace_dir: Path
) -> None:
    """`records` 里混一条不是对象的 ⇒ 读面丢掉它（`read_active_records` 的防御分叉）。

    ⇒ 到手的就是"剩下的那批"，`total` 数的是那批。
    """
    write_active(workspace_dir, [active_record(), "junk"])
    body = active_records_of(client)
    assert body["total"] == 1
    assert body["by_phase"]["cloud_pending"] == 1


def test_坏账本一个字节都不改(client: TestClient, workspace_dir: Path) -> None:
    """v1 **纯读**：账本坏也不修、不动（与写侧的"坏账本拒绝覆盖"不是同一格）。"""
    path = active_file(workspace_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{ not json", encoding="utf-8")
    before = path.read_bytes()
    assert client.get(METRICS_URL).status_code == 200
    assert path.read_bytes() == before


# ── 六、接线缺口与纯读 ──────────────────────────────────────────────


def test_没接引擎_500且不静默() -> None:
    """没有引擎（裸 app）⇒ 500 ＋ `INTERNAL_ERROR`，而不是 200/404 的谎话。

    Why 500：缺的是**服务端**那一半接线（装 router 时还要有
    `app.state.canvas_group_executor.generate_engine`）。
    """
    bare = FastAPI()
    bare.include_router(generation_metrics_router)
    with TestClient(bare) as test_client:
        response = test_client.get(METRICS_URL)
    assert response.status_code == 500, response.text
    assert response.json()["code"] == "INTERNAL_ERROR"


def test_读面抛了_走统一出口500(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """读面**意外**抛 ⇒ `{code, message}` 500。

    我方读面把**认得出的**失败都兜成空表，但"认得出的"之外还有意外（盘面、代码缺陷）
    ⇒ 按本仓约定走 `error_response`（`{code, message}`）。
    """
    monkeypatch.setattr(
        GenerationLedger,
        "read_active_records",
        _raising_read,
    )
    response = client.get(METRICS_URL)
    assert response.status_code == 500, response.text
    assert set(response.json().keys()) == {"code", "message"}
    assert response.json()["code"] == "INTERNAL_ERROR"


async def _raising_read(self: GenerationLedger) -> list[dict[str, Any]]:
    raise OSError("读面带炸（用例）")


def test_查询不落任何新文件(client: TestClient, workspace_dir: Path) -> None:
    """把工作区里的**文件**清单前后比一遍：查一次之后，盘上一个字节都没多。

    ★ 只比文件（目录会被 app 启动期建出来，比如 `.stardust` 那一族）。
    """
    write_active(workspace_dir, [active_record()])
    before = {path for path in workspace_dir.rglob("*") if path.is_file()}
    client.get(METRICS_URL)
    after = {path for path in workspace_dir.rglob("*") if path.is_file()}
    assert after == before, sorted(str(path) for path in after ^ before)


def test_聚合是纯函数_不认账本外的花样() -> None:
    """聚合那一步对**非对象**条目也防一层（本函数可能被别处直接调用，与
    `generation_task_query.find_active_record` 同一条理由）。"""
    body = metrics_module.active_generation_records_body(["junk", None, 3])
    assert body == {
        "total": 3,
        "by_phase": dict.fromkeys(PHASE_KEYS, 0),
        "by_disposition": dict.fromkeys(DISPOSITION_KEYS, 0),
    }
