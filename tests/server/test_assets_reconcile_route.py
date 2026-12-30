"""存储 · 对账触发路由（`src/server/routers/assets_reconcile.py`）——一条：`POST /api/assets/reconcile`。

本文件钉住的契约：

- **路径与状态码**：路由常量是 `/api/assets/reconcile`；成功状态码由 `RECONCILE_STATUS_CODE` 定为 **201**。
- **终局体的键与键序**：`completed`（14 键）、`aborted`（10 键）、`skipped-locked`（2 键）。
  键名是 snake_case（`marked_missing` / `candidates_set` / `duration_ms`），不改驼峰。
- **空工作区与入册**：新建工作区里除 `.stardust/` 内部目录外没有资产文件，走查计数全 0；
  盘上已有的文件经这一条路入册（`walked == 1 / orphan_initial == 1 / enrolled == 1`）。
- **索引恒定忽略**：索引住在 `<workspace>/.stardust/index.sqlite`，由内部目录恒定支
  （`src/canvas/vault_reconcile.py` 的 `INTERNAL_DIR_GLOBS`）盖住 ⇒ 第二次调用
  `walked == 1 / unchanged == 1 / enrolled == 0`。
- **锁与比率闸**：锁被别家占住时回 `skipped-locked` 且不落库；盘上文件一次少掉一半以上时
  回 `aborted`（`reason == "missing-ratio-exceeded"`），停手在相位 3-4 之前。
- **异常**：路由不 catch，异常交给 `src/server/app.py` 的全局兜底塑形为
  `{code: "INTERNAL_ERROR", message: ...}` 的 JSON 体，状态 500。
- **调用形状**：处理器不读请求体（整个忽略），转发时只给服务实例的库与工作区，
  且 `asyncio.to_thread` 把它放到事件循环之外的线程。

两处测试前提：

1. **接线状态由请求级那一条点名**：本文件都走 `create_app()`，路由表由
   `src/server/app.py` 装配；`include_router` 一撤，这条路径就退回 **405**，最后那一条
   以 201／405 的对比把接线状态单独钉住。⚠️ 而且这条路**不能**套别的路由
   "404 = 没接线"那张表：没接线时它回的是 **405**（原因是
   `GET /api/assets/{folder:path}` 盖住了这条路径，
   `src/server/routers/asset_surface.py` 的 `GET_ASSETS_BY_FOLDER_PATH`／`get_assets_by_folder`——那只在 GET 面上，于是 POST 部分匹配）。
2. **第二次 POST 的数字是干净的**：索引文件住 `<workspace>/.stardust/index.sqlite`
   （`src/canvas/vault.py` 的 `Vault.index_path`），由**恒定**并入的内部目录支
   （`src/canvas/vault_reconcile.py` 的 `INTERNAL_DIR_GLOBS`）盖住。所以
   "锁让这次调用幂等"在这一侧**成立**：第二次是 `walked == 1 / unchanged == 1 / enrolled == 0`。
   这条由 `test_索引恒定忽略_第二次仍是幂等` 钉住，它同时是**反向 pin**：把 `.stardust/`
   那一支从 `make_ignore_matcher` 的恒定并入里拿掉，它当场变红
   （`walked` 会多出索引那两三行、库里多出对应的行）。
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from canvas.vault import VAULT_FILE_NAME, Vault
from canvas.vault_reconcile import DEFAULT_RECONCILE_LOCK
from server.app import create_app
from server.routers import assets_reconcile as reconcile_route_module
from server.routers.assets_reconcile import (
    RECONCILE_PATH,
    RECONCILE_STATUS_CODE,
    router as assets_reconcile_router,
)

RECONCILE_URL = "/api/assets/reconcile"

# 一条通的应答体（键与键序都钉住）。
COMPLETED_KEYS = [
    "status",
    "walked",
    "unchanged",
    "dirty",
    "orphan_initial",
    "missing_initial",
    "rebound",
    "enrolled",
    "evicted",
    "marked_missing",
    "candidates_set",
    "dirty_changed",
    "dirty_touched",
    "duration_ms",
]
ABORTED_KEYS = [
    "status",
    "reason",
    "missingCount",
    "activeCount",
    "ratio",
    "rebound",
    "enrolled",
    "marked_missing",
    "dirty_changed",
    "duration_ms",
]
SKIPPED_LOCKED_KEYS = ["status", "duration_ms"]


def _new_app(tmp_path: Path) -> Any:
    """工作区 = `<tmp>/ws`，画布文件在它里面（与 `tests/server/test_project_assets_routes.py` 同一形状）。

    接线在 `src/server/app.py`，这里不自己装链。
    """
    (tmp_path / "ws").mkdir()
    app = create_app(tmp_path / "ws" / "canvas.json")
    return app


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(_new_app(tmp_path)) as test_client:
        yield test_client


def _workspace(client: TestClient) -> Path:
    return client.app.state.canvas_service.workspace_dir  # type: ignore[attr-defined]


def _vault(client: TestClient) -> Vault:
    return client.app.state.canvas_service.vault  # type: ignore[attr-defined]


def _library(client: TestClient) -> list[tuple[str, str]]:
    """库里的行，按路径排好（`(路径, 状态)`）。"""
    return sorted(
        (row["path"], row["status"])
        for row in _vault(client).list_all()  # type: ignore[attr-defined]
    )


# ── 两条字面量（路径与状态码）──────────────────────────────────


def test_路径与状态码固定那两个值() -> None:
    """路由常量就是线上路径；成功状态码由 `RECONCILE_STATUS_CODE` 定为 201。"""
    assert RECONCILE_PATH == "/api/assets/reconcile"
    assert RECONCILE_URL == RECONCILE_PATH
    assert RECONCILE_STATUS_CODE == 201


# ── 主路径 ─────────────────────────────────────────────────────


def test_空工作区_201_应答体是那一轮的账(client: TestClient) -> None:
    """处理器把服务层的结果**原样**转发。

    空工作区那一轮：走查一个文件都没看见 ⇒ 十四个键里除了 `status` / `duration_ms`
    全是 0。**201** 不是 200。
    """
    response = client.post(RECONCILE_URL)

    assert response.status_code == 201
    body = response.json()
    assert list(body) == COMPLETED_KEYS
    assert body["status"] == "completed"
    assert body["walked"] == 0
    assert body["unchanged"] == 0
    assert body["dirty"] == 0
    assert body["orphan_initial"] == 0
    assert body["missing_initial"] == 0
    assert body["rebound"] == 0
    assert body["enrolled"] == 0
    assert body["evicted"] == 0
    assert body["marked_missing"] == 0
    assert body["candidates_set"] == 0
    assert body["dirty_changed"] == 0
    assert body["dirty_touched"] == 0
    assert isinstance(body["duration_ms"], int)
    # 没东西可入册 ⇒ 库里一行都没有。
    assert _library(client) == []
    # 索引住在 `<ws>/.stardust/index.sqlite`，而**库在 `Vault` 构造期就开了**
    # （`src/canvas/vault_store/store.py` 的 `VaultStore.open`）⇒ `.stardust/` 这时必然在。
    # 判据是：**走查看不到任何资产文件**（工作区里除 `.stardust/` 这个内部目录外空无一物）。
    assert [path.name for path in _workspace(client).iterdir()] == [".stardust"]


def test_盘上已有的文件_经这一条路入册(client: TestClient) -> None:
    """它存在的**理由**：文件监听起时 `ignoreInitial: true`，从不自动入册盘上已有的
    文件——桌面端"重建"恢复流就得靠这一条 POST。

    一轮下来的账：走查 1 个、孤儿 1 个、入册 1 个，库里那一行是 `active`。
    """
    workspace = _workspace(client)
    (workspace / "a.png").write_bytes(b"payload")

    body = client.post(RECONCILE_URL).json()

    assert body["status"] == "completed"
    assert body["walked"] == 1
    assert body["unchanged"] == 0
    assert body["orphan_initial"] == 1
    assert body["missing_initial"] == 0
    assert body["rebound"] == 0
    assert body["enrolled"] == 1
    assert body["evicted"] == 0
    assert body["marked_missing"] == 0
    assert _library(client) == [("a.png", "active")]


def test_索引恒定忽略_第二次仍是幂等(client: TestClient) -> None:
    """索引文件不入册 ⇒ "锁让这次调用幂等"在这一侧**成立**。

    索引住在 `<workspace>/.stardust/index.sqlite`（`src/canvas/vault.py` 的 `Vault.index_path`），
    靠 `make_ignore_matcher` 恒定并入的内部目录支
    （`src/canvas/vault_reconcile.py` 的 `INTERNAL_DIR_GLOBS`）被忽略。所以第一次入册之后，
    **第二次**这一轮的账是 `walked == 1 / unchanged == 1 / enrolled == 0`，库里只有 `a.png`。

    **反向 pin**：把 `.stardust/` 那一支从 `make_ignore_matcher` 的恒定并入里拿掉，这条当场
    变红（`walked` 会多出索引那两三行、`enrolled` 跟着涨，库里多出对应的行）。
    """
    workspace = _workspace(client)
    (workspace / "a.png").write_bytes(b"payload")
    client.post(RECONCILE_URL)

    second = client.post(RECONCILE_URL).json()

    assert second["status"] == "completed"
    assert second["walked"] == 1
    assert second["unchanged"] == 1
    assert second["orphan_initial"] == 0
    assert second["enrolled"] == 0
    assert _library(client) == [("a.png", "active")]


# ── 请求体（没有 DTO 闸）────────────────────────────────────────


@pytest.mark.parametrize(
    ("label", "kwargs"),
    [
        ("无体", {}),
        ("空 JSON 对象", {"json": {}}),
        ("乱塞字段", {"json": {"whatever": 1}}),
        ("根本不是 JSON", {"content": b"not json", "headers": {"content-type": "application/json"}}),
    ],
)
def test_请求体一个字段都不读(client: TestClient, label: str, kwargs: dict[str, Any]) -> None:
    """处理器不读请求体 ⇒ 体被整个忽略。

    四格里最硬的是"根本不是 JSON"那一格：只要存在体模型，它就该 422；这里照旧 201。
    """
    response = client.post(RECONCILE_URL, **kwargs)

    assert response.status_code == 201
    assert response.json()["status"] == "completed"


# ── 锁那一格（`skipped-locked`）────────────────────────────────


def test_锁在别人手里_201_带体_skipped_locked(client: TestClient) -> None:
    """锁被别家占住 ⇒ `{"status":"skipped-locked","duration_ms":0}`，**不抛**——所以照样 201。

    ★ 路由走的是**进程级那一份**锁（`DEFAULT_RECONCILE_LOCK`）：这里用**另一个网关 id**
    抢住它来模拟"第二个网关"，用完在 `finally` 里放掉
    （**别泄漏**：它是进程级的，漏了会串到别的用例）。
    """
    other_gateway = "另一个网关-用例"
    assert DEFAULT_RECONCILE_LOCK.acquire(other_gateway) is True
    try:
        response = client.post(RECONCILE_URL)
    finally:
        DEFAULT_RECONCILE_LOCK.release(other_gateway)

    assert response.status_code == 201
    body = response.json()
    assert list(body) == SKIPPED_LOCKED_KEYS
    assert body == {"status": "skipped-locked", "duration_ms": 0}


def test_被锁挡掉的一轮不落库_松开之后照常跑(client: TestClient) -> None:
    """锁那一格是**短信息封**：它一个字节都不改（早退），
    锁一放，同一份工作区立即照常跑完。"""
    workspace = _workspace(client)
    (workspace / "a.png").write_bytes(b"payload")
    other_gateway = "另一个网关-用例"
    assert DEFAULT_RECONCILE_LOCK.acquire(other_gateway) is True
    try:
        blocked = client.post(RECONCILE_URL).json()
    finally:
        DEFAULT_RECONCILE_LOCK.release(other_gateway)
    assert blocked == {"status": "skipped-locked", "duration_ms": 0}
    assert _library(client) == []

    after = client.post(RECONCILE_URL).json()

    assert after["status"] == "completed"
    assert after["enrolled"] == 1
    assert _library(client) == [("a.png", "active")]


# ── 第二道闸在网线上的样子（`aborted`）─────────────────────────


def test_比率闸超阈值_路由原样回_aborted(client: TestClient) -> None:
    """盘上文件一次少掉一半以上 ⇒ `aborted`，**在相位 3-4 之前**。

    造法：先让这一条路把两个文件收进库，再把两个都从盘上删掉。第二次那一轮
    `activeCount` 2、`missingCount` 2 ⇒ `ratio` 1.0 > 0.5 就停手（`activeCount > 0`
    是闸的前置）。**停手 = missing 没落库**：库里两行还是 `active`。
    """
    workspace = _workspace(client)
    (workspace / "a.png").write_bytes(b"a")
    (workspace / "bb.png").write_bytes(b"bb")
    assert client.post(RECONCILE_URL).json()["enrolled"] == 2

    (workspace / "a.png").unlink()
    (workspace / "bb.png").unlink()

    response = client.post(RECONCILE_URL)

    assert response.status_code == 201
    body = response.json()
    assert list(body) == ABORTED_KEYS
    assert body["status"] == "aborted"
    assert body["reason"] == "missing-ratio-exceeded"
    assert body["missingCount"] == 2
    assert body["activeCount"] == 2
    assert body["ratio"] == 1.0
    assert body["rebound"] == 0
    assert body["enrolled"] == 0
    assert body["marked_missing"] == 0
    assert body["dirty_changed"] == 0
    assert isinstance(body["duration_ms"], int)
    # 停手 = 相位 3-4 没跑：库里两行还是 `active`。
    assert _library(client) == [("a.png", "active"), ("bb.png", "active")]


# ── 没有 catch：抛出去就是 500 ──────────────────────────────


def test_抛出去就是_500_路由自己不接(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """路由**没有 try** ⇒ 异常交给框架塑形。

    全局 `exception_handler(Exception)`（`src/server/app.py`，B-5）把漏网异常塑形成
    `{code: "INTERNAL_ERROR", message: ...}` 的 JSON 体，状态 500。本用例钉的就是这个契约。
    """
    app = _new_app(tmp_path)

    def _boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("对账炸了")

    monkeypatch.setattr("server.routers.assets_reconcile.run_reconcile_locked", _boom)
    with TestClient(app, raise_server_exceptions=False) as plain_client:
        response = plain_client.post(RECONCILE_URL)

    assert response.status_code == 500
    assert response.headers["content-type"].startswith("application/json")
    body = response.json()
    assert body["code"] == "INTERNAL_ERROR"
    assert "对账炸了" in body["message"]


# ── 调用形状：原样转发、跑在别的线程 ────────────────────────────


def test_只把库和工作区交给它_并跑在别的线程(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """转发只给库与工作区两样：不夹带任何键（`emit_batch` 因此留默认 `None`——本仓
    没有那条事件总线，见 `src/canvas/vault_reconcile.py` 的 `fan_out_reconcile_events`）。

    `asyncio.to_thread` 是本仓的既定形状：一轮对账是同步的、要真走盘（可能几十万次
    dirent），扔进线程池别把事件循环堵住。这里钉两件事：**真的换了线程**、
    以及**喂进去的就是服务实例那一份库与工作区**（`vault` 与 `workspace_dir`）。

    ⚠️ 换线程那条判据得跟**事件循环那条线程**比，不能跟"主线程"比：`TestClient` 底下
    app 本来就不跑在主线程里（`_service` 那一跳就不在主线程）——直接同步调用
    也照样"不在主线程"，所以那个比法**咬不动**。
    """
    seen: list[dict[str, Any]] = []
    loop_threads: list[threading.Thread] = []

    def _fake(*args: Any, **kwargs: Any) -> dict[str, Any]:
        seen.append({"args": args, "kwargs": kwargs, "thread": threading.current_thread()})
        return {"status": "completed", "duration_ms": 0}

    real_service = reconcile_route_module._service

    def _service_spy(request: Any) -> Any:
        loop_threads.append(threading.current_thread())
        return real_service(request)

    monkeypatch.setattr("server.routers.assets_reconcile.run_reconcile_locked", _fake)
    monkeypatch.setattr("server.routers.assets_reconcile._service", _service_spy)

    response = client.post(RECONCILE_URL)

    assert response.status_code == 201
    # 应答体就是那一轮回什么就是什么（原样转发，一个键都不加工）。
    assert response.json() == {"status": "completed", "duration_ms": 0}
    assert len(seen) == 1
    assert len(loop_threads) == 1
    assert seen[0]["thread"] is not loop_threads[0]
    assert seen[0]["args"][0] is _vault(client)
    assert seen[0]["args"][1] == _workspace(client)
    assert seen[0]["kwargs"] == {}


# ── 接线状态（**别处那张 404 表在这条路上不成立**）──────────────


def test_接线后_POST_回的是201不是405(tmp_path: Path) -> None:
    """走真 `create_app()`、自己不 `include_router` ⇒ 钉的是**接线状态**（请求级）。

    ⚠️ 这条路的"没接线"签名与别的路由**不一样**：**405**，不是 404——
    `GET /api/assets/{folder:path}`（`src/server/routers/asset_surface.py` 的 `GET_ASSETS_BY_FOLDER_PATH`，装饰器 `get_assets_by_folder`）盖住整条
    `/api/assets/reconcile`：路径匹配得上，只是方法对不上，Starlette 于是回 405 并给出
    `allow: GET`。所以 `src/server/app.py` 的 `include_router` 一撤，响应就退回 405，
    下面第一句当场红——这一条由此成了**请求级的接线牙**。

    与 `tests/server/test_app_router_wiring_storage_reconcile.py::test_未接线_这条路回的是405不是404_且说明是GET` 分工：
    那一条钉**机制**（有影子 + 这条 POST 不挂 ⇒ 405），不随接线状态翻面；本条钉的是
    `src/server/app.py` 挂没挂（本文件其余各条虽同走 `create_app()`，但没有一条把
    201／405 的对比单独写明）。
    """
    (tmp_path / "ws").mkdir()
    app = create_app(tmp_path / "ws" / "canvas.json")
    with TestClient(app) as client:
        response = client.post(RECONCILE_URL)

    assert response.status_code == 201  # 接线前是 405：接线一撤就退回那里
    assert "allow" not in response.headers  # 405 才带这个头（`allow: GET`）
