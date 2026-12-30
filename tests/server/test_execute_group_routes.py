"""「生成闭环 · execute-group」路由的线上契约：`POST /api/canvas/execute-group`。

本文件钉住状态码与响应体形状：

| 用例 | 期望 |
|---|---|
| 空组 | 200；noop 载荷（计数键 + 固定文案） |
| 有可执行孩子 | 200；started 载荷（计数键 + 启动文案） |
| `groupId` 缺失 / 空串 / null / 数字 / 数组 / 布尔 | 400；`groupId must be a non-empty string` |
| 未知字段 | 400；`property <name> should not exist` |
| 组不在 / 不是组 / 重入 | 400；各自的固定文案 |

执行器内部行为（分层、dispatch、载荷）由 `tests/canvas/test_group_executor.py` 覆盖，
本文件不重测。

夹具只走 `create_app` 一条路：`create_app` 已经注册 `generation` 路由，本文件不再
`include_router`——若 `create_app` 一行都不注册，本文件必须红。执行器在建立 app 时
就挂到 `app.state`，跨请求复用同一个实例；该判据在文件后段直接断言。
"""

import os
from typing import Any

import pytest
from fastapi.testclient import TestClient

from server.app import create_app


@pytest.fixture
def client(tmp_path: Any) -> TestClient:
    app = create_app(tmp_path / "canvas.json")
    # ⚠️ 没有 include_router：execute-group 走的就是 create_app 注册的那一条路。
    with TestClient(app) as test_client:
        yield test_client


def _node(node_id: str, node_type: str, data: dict | None = None, parent: str | None = None) -> dict:
    node: dict[str, Any] = {"id": node_id, "type": node_type, "positions": {}}
    if data is not None:
        node["data"] = data
    if parent is not None:
        node["parentId"] = parent
    return node


def _seed(client: TestClient, canvas: dict) -> None:
    """走应用自己的画布保存路由写入画布，并带上版本凭证。

    整份保存必须带回版本凭证（`#18`／`#21①`）：缺凭证一律拒（409）。
    这里先读一份当刻凭证（响应头 `x-stardust-canvas-version`），再带着它发。
    """
    version = client.get("/api/canvas").headers["x-stardust-canvas-version"]
    response = client.post(
        "/api/canvas", json=canvas, headers={"x-stardust-canvas-base-version": version}
    )
    assert response.status_code == 201, response.text


def _empty_group_canvas() -> dict:
    return {
        "version": 1,
        "mode": "freeform",
        "nodes": [_node("g1", "group")],
        "edges": [],
    }


# ── 200 与两种 payload ───────────────────────────────────────────────


def test_execute_group_空组_noop_回_200_原句(client: TestClient) -> None:
    """空组 → 200 与 noop 载荷：计数全零，文案说明空组。"""
    _seed(client, _empty_group_canvas())
    response = client.post("/api/canvas/execute-group", json={"groupId": "g1"})
    assert response.status_code == 200
    body = response.json()
    assert body["noop"] is True
    assert body["totalLayers"] == 0
    assert body["executableCount"] == 0
    assert body["totalChildren"] == 0
    assert body["skipped"] == {"nonExecutableCount": 0}
    assert body["message"] == "Group g1 is empty — nothing to execute."
    assert body["executionId"]  # 非空；具体生成规则由执行器测试覆盖


def test_execute_group_有可执行孩子_started_回_200_启动句(client: TestClient) -> None:
    """有可执行孩子 → 200 与 started 载荷：启动文案里带 em-dash。"""
    canvas = {
        "version": 1,
        "mode": "freeform",
        "nodes": [
            _node("g1", "group"),
            _node("a", "image", {"model_id": "m1"}, parent="g1"),
            _node("b", "image", {"model_id": "m1"}, parent="g1"),
            _node("skip", "placeholder", {"status": "pending"}, parent="g1"),
        ],
        "edges": [],
    }
    _seed(client, canvas)
    response = client.post("/api/canvas/execute-group", json={"groupId": "g1"})
    assert response.status_code == 200
    body = response.json()
    assert body["noop"] is False
    assert body["totalLayers"] == 1
    assert body["executableCount"] == 2
    assert body["totalChildren"] == 3
    assert body["skipped"] == {"nonExecutableCount": 1}
    assert body["message"] == (
        "组执行已经启动（2 个节点，分布在 1 层）。"
        "跑完后系统会通过 task:completed 通知你。"
        "现在请结束当前回合——不要轮询。"
    )


def test_execute_group_session头不传也_200(client: TestClient) -> None:
    """不传 `sessionId` 请求头也回 200：该参数可缺省。"""
    _seed(client, _empty_group_canvas())
    response = client.post("/api/canvas/execute-group", json={"groupId": "g1"})
    assert response.status_code == 200


# ── 400：`groupId` 入参校验 ─────────────────────────────────────────


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"groupId": ""},
        {"groupId": None},
        {"groupId": 5},
        {"groupId": ["g1"]},
        {"groupId": True},
    ],
    ids=["缺键", "空串", "null", "数字", "数组", "布尔"],
)
def test_execute_group_groupId_不合契约_回_400(client: TestClient, body: dict) -> None:
    response = client.post("/api/canvas/execute-group", json=body)
    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "groupId must be a non-empty string",
    }


def test_execute_group_未知字段_回_400_whitelist原句(client: TestClient) -> None:
    """未知字段回 400：多一个键就报 `property <name> should not exist`。"""
    response = client.post(
        "/api/canvas/execute-group", json={"groupId": "g1", "foo": 1}
    )
    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "property foo should not exist",
    }


def test_execute_group_三个空格_是合法入参(client: TestClient) -> None:
    """空格串通过非空判据：只拒空串，随后按组不存在回 400。"""
    _seed(client, _empty_group_canvas())
    response = client.post("/api/canvas/execute-group", json={"groupId": "   "})
    assert response.status_code == 400  # 画布里的组节点叫 "g1"，三个空格查不到 → 组不在
    assert response.json()["message"] == "Group node not found:    "


# ── 400：服务层三闸（组不在 / 不是组 / 重入）────────────────────────


def test_execute_group_组节点不在_回_400_原句(client: TestClient) -> None:
    _seed(client, _empty_group_canvas())
    response = client.post("/api/canvas/execute-group", json={"groupId": "nope"})
    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "Group node not found: nope",
    }


def test_execute_group_不是组_回_400_带类型名(client: TestClient) -> None:
    canvas = {
        "version": 1,
        "mode": "freeform",
        "nodes": [_node("g1", "image")],
        "edges": [],
    }
    _seed(client, canvas)
    response = client.post("/api/canvas/execute-group", json={"groupId": "g1"})
    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": (
            'Node g1 is type "image", not a group. Use canvas_get_node to '
            "inspect, or canvas_list_nodes({type:'group'}) to find a real group."
        ),
    }


# ── 判据：执行器在建立 app 时挂到 app.state，跨请求同一个实例（夹具只走 create_app）──


def test_create_app_挂上带真引擎的执行器_跨请求同一个实例(client: TestClient) -> None:
    """`create_app` 建立时就挂 `app.state.canvas_group_executor`，不在首个请求时懒建。

    懒建会让执行器只带 `canvas_service`：后台 dispatch 逐节点失败并报
    "engine is not wired"。执行器必须与 `canvas_service` 等依赖同时就位。

    跨请求复用同一个实例：重入闸（`running`）依赖这份实例级记忆。
    """
    app = client.app
    executor = getattr(app.state, "canvas_group_executor", None)
    assert executor is not None  # 建 app 时就挂了（首请求之前）

    _seed(client, _empty_group_canvas())
    assert client.post(
        "/api/canvas/execute-group", json={"groupId": "g1"}
    ).status_code == 200

    assert getattr(app.state, "canvas_group_executor") is executor


def test_create_app_执行器接的是真件_六个缝全接上(client: TestClient) -> None:
    """执行器接的是实际实现：依赖全部接上，类型与实例都对得上。

    - 基础依赖：`canvas_service` / `generate_engine`（带 materializer）/
      `assets`（`VaultAssets`）/ `workspace_path`（`WorkspacePaths`，根＝工作区）/
      `event_bus`（`NullEventBus`）；
    - 三个接入点：`text_engine`（`HostAgentTextEngine`，**明确的未实现**）/
      `canvas_references`（`CanvasReferencePaths`）/ `read_file`（`WorkspaceFileReader`）；
    - 生成账本（`GenerationLedger`）：**写侧**这一头也钉住两个落点，与读侧同源
      （只挂了个对象、根却各写各的，等于没接）。

    这一条是哨兵：谁把依赖拔回 `None`、或把已接的换成别的类型，这里都红。
    """
    from canvas.asset_center.workspace_path import WorkspacePaths
    from canvas.event_bus import NullEventBus
    from canvas.generation_sweep import default_generation_queue_root
    from engines.canvas_materializer import CanvasMaterializer
    from engines.canvas_reference_paths import CanvasReferencePaths
    from engines.comfyui_engine import ComfyUIGenerateEngine
    from engines.generation_ledger import GenerationLedger
    from engines.text_engine import HostAgentTextEngine
    from engines.vault_assets import VaultAssets
    from engines.workspace_file_reader import WorkspaceFileReader
    from server.routers.canvas_references import _references_service_for_app

    executor = getattr(client.app.state, "canvas_group_executor")

    assert executor.canvas_service is client.app.state.canvas_service
    assert isinstance(executor.generate_engine, ComfyUIGenerateEngine)
    assert isinstance(executor.assets, VaultAssets)
    assert isinstance(executor.workspace_path, WorkspacePaths)
    assert isinstance(executor.event_bus, NullEventBus)

    # 生成端：materializer 已挂上（产物回画布的最后一跳）
    materializer = executor.generate_engine.materializer
    assert isinstance(materializer, CanvasMaterializer)
    assert materializer.vault is client.app.state.canvas_service.vault
    # 落点根＝工作区根：产物要落在工作区里，资产库才入得了册
    # （`enroll_asset` 只收工作区内的路径，`src/canvas/vault.py` 的 `Vault.enroll_asset`）
    assert executor.generate_engine.output_root == client.app.state.canvas_service.workspace_dir
    assert executor.workspace_path.base_dir == os.fspath(
        client.app.state.canvas_service.workspace_dir
    )

    # ★ 三个接入点
    assert isinstance(executor.text_engine, HostAgentTextEngine)
    assert isinstance(executor.canvas_references, CanvasReferencePaths)
    assert isinstance(executor.read_file, WorkspaceFileReader)
    # 引用服务与**路由那一份是同一个实例**（同一个库只能有一个 bundle）：
    # 建 app 时先建好挂上 `app.state`，`routers/canvas_references.py` 的懒建随后读到它。
    assert executor.canvas_references.service is client.app.state.canvas_references_service
    assert (
        _references_service_for_app(client.app)
        is executor.canvas_references.service
    ), "路由层那条路拿到的必须是同一个引用服务实例"
    # 读口与执行器**同一个** `safe_resolve` 底座（越界两处同判）
    assert executor.read_file.workspace_path is executor.workspace_path

    # ★ 生成账本：写侧与读侧必须认**同两个根**
    # ——在途账本的读侧在工作区根下，队列表的读侧在队列根下
    # （`generation_sweep` 两个读函数用同一套文件常量）。
    ledger = executor.generate_engine.ledger
    assert isinstance(ledger, GenerationLedger)
    assert ledger.workspace_dir == client.app.state.canvas_service.workspace_dir
    assert ledger.active_path.parent.parent == client.app.state.canvas_service.workspace_dir
    # 队列根在装配处不写死 ⇒ 缺省取读侧的同一个口子；写死成别的根，写出去的记录
    # 孤儿清扫永远看不到（两个根各写各的 = 等于没写）。
    assert ledger.queue_root_dir == default_generation_queue_root()


def test_create_app_资产中心与引用服务_全程只有一个实例(client: TestClient) -> None:
    """★ 「同一个库只能有一个 bundle」——三处懒建必须共用 `app.state` 这一个挂点。

    调用方分路由层与建 app 两路，但不论谁先谁后、调几次，都只能有一份。
    两个 bundle 各自把内存副本落盘，先写的会被后写的覆盖——这一格是**数据安全**，
    不是省内存。

    改坏了怎么红：去掉 `app.state` 缓存（`M16`／`M17`）⇒ 本测试红。
    """
    from server.routers.asset_center import (
        _asset_center_service_for_app,
        _bundle_service_for_app,
    )
    from server.routers.canvas_references import _references_service_for_app

    app = client.app
    assert _bundle_service_for_app(app) is _bundle_service_for_app(app)
    assert _asset_center_service_for_app(app) is _asset_center_service_for_app(app)
    assert _references_service_for_app(app) is _references_service_for_app(app)
    # 执行器拿到的引用服务与这三处懒建返回的是同一份
    executor = getattr(app.state, "canvas_group_executor")
    assert executor.canvas_references.service is _references_service_for_app(app)
    assert executor.canvas_references.service.subjects is not None


def test_execute_group_重入_回_400_原句(client: TestClient) -> None:
    """同一 `groupId` 已在执行时回 400：重入判据读执行器实例上的 `running`。"""
    _seed(client, _empty_group_canvas())
    assert client.post(
        "/api/canvas/execute-group", json={"groupId": "g1"}
    ).status_code == 200
    executor = getattr(client.app.state, "canvas_group_executor")
    executor.running["g1"] = {"executionId": "abc-1", "groupId": "g1", "startedAt": 1}
    response = client.post("/api/canvas/execute-group", json={"groupId": "g1"})
    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": (
            "Group g1 is already executing (executionId=abc-1). Wait for the "
            "current run to finish or cancel via chat stop."
        ),
    }


# ── 生成客户端的构造时序与释放路径 ──────────────────────────────────


def test_create_app_不建http客户端_惰性(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ 建 app 时**一个 `httpx.AsyncClient` 都不造**（惰性建）。

    Why 这一格值得钉：`httpx.AsyncClient(verify=True)` 构造时要建一次 SSL 上下文，
    而 `create_app` 在本仓被当**纯工厂**频繁调用，每次都建会白付一次构造开销。
    客户端那一侧的行为（第一次真发请求才建、建过就记住）在
    `tests/engines/test_comfyui_client.py` 里钉，这里只钉**建 app 不动它**。

    改坏了怎么红：退回"构造 ComfyUIClient 时就建"⇒ 本条的 `built == []` 红。
    """
    import engines.comfyui_client as client_module

    built: list[Any] = []
    real_async_client = client_module.httpx.AsyncClient

    def _spy(*args: Any, **kwargs: Any) -> Any:
        built.append((args, kwargs))
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(client_module.httpx, "AsyncClient", _spy)
    app = create_app(tmp_path / "canvas.json")

    # 执行器仍在建 app 时就挂上——惰性只改 **http 客户端**的构造时机，
    # 不改执行器的挂载时机
    assert getattr(app.state, "canvas_group_executor", None) is not None
    assert built == []


def test_app关闭_关掉引擎自建的http客户端(tmp_path: Any) -> None:
    """★ 释放路径：`with TestClient(app)` 退场（＝生产里 uvicorn 优雅退出）时，
    调一次生成客户端自建的 `aclose()`。

    这里把该客户端换成一个"只记被关了几次"的替身——**只为观察关停路上叫了谁**；
    "自建的才关、注入的一个指头不碰"那条性质在
    `tests/engines/test_comfyui_client.py::test_注入的http客户端_aclose不去关它` 里钉。

    改坏了怎么红：去掉 shutdown 钩子 ⇒ 本条的 `calls == 1` 红（`calls == 0`）。
    """
    app = create_app(tmp_path / "canvas.json")

    class _RecordingCloser:
        def __init__(self) -> None:
            self.calls = 0

        async def aclose(self) -> None:
            self.calls += 1

    closer = _RecordingCloser()
    with TestClient(app):
        engine = app.state.canvas_group_executor.generate_engine
        engine.client = closer  # type: ignore[assignment]

    assert closer.calls == 1
