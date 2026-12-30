r"""项目库与画布切换（体验 #10「多项目／切画布」，链A·A14）的行为契约。

## 判据落点

一律落在**线上看得见的东西**上：状态码 ＋ 契约错误码字符串 ＋ **盘上真发生的事**
（新画布目录真的建出来了没有 / 切完之后 `GET /api/canvas` 读的是哪一份画布）。

## 两组用例

① **纯函数组**（名字清洗 / 根解析 / 列目录 / 建目录）——不碰 app，快、边界密。
② **路由组**——真 `create_app()` ＋ `TestClient`，走的就是 `app.py` 里那一行注册路
（本文件**一个 `include_router` 都没有**：接线断了就在这里红，理由同
`tests/server/router_wiring_support.py` 的模块头）。

## 守卫

`test_app_state_键全在清单里` 是**机器闸**：扫 `src/server/**` 里每一处
`app.state.<名> =` 赋值，凡不在 `WORKSPACE_SCOPED_STATE_KEYS` 也不在进程级豁免表里的
一律判红——新加一个"跟着工作区走"的服务却忘了登记，切换时它就会拿着旧工作区的库
继续服务（这是最容易烂的一格）。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from canvas import undo
from canvas.models import empty_canvas
from server import entry
from server.projects import (
    CANVAS_FILE_NAME,
    PROJECT_EXISTS_CODE,
    PROJECT_NAME_INVALID_CODE,
    PROJECT_NOT_FOUND_CODE,
    PROJECTS_ROOT_ENV,
    PROJECT_SWITCH_BUSY_CODE,
    STALE_CANVAS_TMP_MAX_AGE_SECONDS,
    WORKSPACE_SCOPED_STATE_KEYS,
    ProjectError,
    _PROCESS_SCOPED_STATE_KEYS,
    _prune_stale_canvas_tmp_files,
    create_project,
    list_projects,
    resolve_projects_root,
    sanitize_project_name,
    switch_workspace,
)
from server.app import create_app

# 线上名字（按契约写死，不从实现 import——从实现 import 的话改名会跟着一起改，
# 合约就没人守着了；同 `tests/server/test_app.py` 的口径）。
PROJECTS_PATH = "/api/projects"
PROJECTS_SWITCH_PATH = "/api/projects/switch"


@pytest.fixture(autouse=True)
def _clean_process_bindings() -> None:
    """每个用例后把**进程级绑定**收干净（entry 的监听单例是本模块级全局）。

    Why 必须有：`switch_workspace` 会真起一个文件监听（`entry._subscription`），
    它活在模块全局上、跨用例不自动清 ⇒ 下一条用例的 `create_app` 起监听时会拿到
    上一条那个**盯着别的目录**的订阅（`start_workspace_watcher` 见活着就返回它）。
    """
    yield
    entry.dispose_workspace_watcher()
    # 切过去的那个新工作区也要收尾（生产上这一对在 `entry.main` 的 finally 里）：
    # 不收的话它的 sqlite 连接会攥着 tmp 目录活到进程结束。
    entry.shutdown_workspace_index()
    # ★ P-33-2：`switch_workspace → entry.boot_workspace` 现在同一处也绑
    # `_undo_vault` / `trash_buffer.assets`——那是**进程级**绑定，同样要收干净。
    undo.set_undo_vault(None)


def _workspace(tmp_path: Path, name: str) -> Path:
    directory = tmp_path / name
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _client(workspace: Path) -> TestClient:
    return TestClient(create_app(workspace / CANVAS_FILE_NAME))


# ── ① 纯函数组 ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("seed", "expected"),
    [
        ("任务 A", "任务 A"),
        ("任务/带:斜杠", "任务 带 斜杠"),  # 非法字符 → 空格
        ("  前后空格  ", "前后空格"),
        ("..穿越", "穿越"),  # 前导点串去掉（`..` 是路径穿越）
        (".hidden", "hidden"),
        ("", ""),
        ("   ", ""),
        ("...", ""),
        ("CON", ""),  # Windows 设备名整名作废
        ("com1", ""),
        ("NUL.txt", ""),
        ("a" * 40, "a" * 20),  # 掐到 20 字（名字长度上限）
    ],
)
def test_名字清洗_逐档(seed: str, expected: str) -> None:
    assert sanitize_project_name(seed) == expected


def test_名字清洗_非字符串输入返回空串() -> None:
    """外部输入可以是任何 JSON 类型——不抛、返回"不可用"。"""
    assert sanitize_project_name(None) == ""  # type: ignore[arg-type]
    assert sanitize_project_name(123) == ""  # type: ignore[arg-type]


def test_项目根_缺省是工作区的父目录(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(PROJECTS_ROOT_ENV, raising=False)
    workspace = _workspace(tmp_path, "任务A")
    assert resolve_projects_root(workspace) == workspace.parent


def test_项目根_env_优先(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    configured = tmp_path / "另起的根"
    monkeypatch.setenv(PROJECTS_ROOT_ENV, str(configured))
    assert resolve_projects_root(tmp_path / "随便" / "任务A") == configured


def test_列目录_只收有画布文件的格子(tmp_path: Path) -> None:
    """项目根底下常常还躺着别的东西（素材、备份）——没有 `canvas.json` 的不是画布。"""
    root = tmp_path
    (root / "有画布").mkdir()
    (root / "有画布" / CANVAS_FILE_NAME).write_text("{}", encoding="utf-8")
    (root / "只有素材").mkdir()
    (root / ".stardust").mkdir()
    current = _workspace(root, "当前")

    names = [item["name"] for item in list_projects(root, current)]
    assert set(names) == {"有画布", "当前"}  # 当前那格恒在（哪怕盘上还没有画布文件）
    assert "只有素材" not in names
    assert all(not name.startswith(".") for name in names)


def test_列目录_当前那格标_iscCurrent(tmp_path: Path) -> None:
    root = tmp_path
    current = _workspace(root, "当前")
    entries = {item["name"]: item for item in list_projects(root, current)}
    assert entries["当前"]["isCurrent"] is True
    assert entries["当前"]["dir"] == str(current)
    assert entries["当前"]["canvasPath"] == str(current / CANVAS_FILE_NAME)


def test_列目录_根不存在回空表(tmp_path: Path) -> None:
    """还没建过任何项目 = 正常态（不是异常）。"""
    assert list_projects(tmp_path / "还没建", tmp_path / "还没建") == []


def test_建目录_真建出来且名字已清洗(tmp_path: Path) -> None:
    entry_row = create_project(tmp_path, "任务: A", current=tmp_path / "别的格")
    assert entry_row["name"] == "任务 A"
    assert (tmp_path / "任务 A").is_dir()


def test_建目录_同时落一份空画布_否则列表里看不见它(tmp_path: Path) -> None:
    """★ 建完必须立刻在列表里看得见——判据钉在这里。

    列表的判据是"目录里有 `canvas.json`" ⇒ 空目录在"没被打开过"时不可见 ⇒
    **建项目必须同时落一份空画布**。落的那一份要与**服务自己吐的那一份**同形
    （`canvas.models.empty_canvas()` 是唯一那份定义）。
    """
    from canvas.models import empty_canvas

    root = tmp_path
    other = _workspace(root, "别的格")
    created = create_project(root, "新建格", current=other)
    canvas_file = Path(created["dir"]) / CANVAS_FILE_NAME
    assert canvas_file.is_file()
    assert json.loads(canvas_file.read_text(encoding="utf-8")) == empty_canvas()
    # 列表里立刻看得见（不用先切进去一次）
    names = [item["name"] for item in list_projects(root, other)]
    assert "新建格" in names
    # 落盘走的是"临时名 + replace"：不许留残件
    assert not list(Path(created["dir"]).glob(f"{CANVAS_FILE_NAME}.tmp-*"))


def test_建目录_重名带码拒绝(tmp_path: Path) -> None:
    (tmp_path / "任务A").mkdir()
    with pytest.raises(ProjectError) as failure:
        create_project(tmp_path, "任务A", current=tmp_path)
    assert failure.value.code == PROJECT_EXISTS_CODE


def test_建目录_清洗后为空带码拒绝(tmp_path: Path) -> None:
    with pytest.raises(ProjectError) as failure:
        create_project(tmp_path, "...", current=tmp_path)
    assert failure.value.code == PROJECT_NAME_INVALID_CODE


# ── ② 路由组 ────────────────────────────────────────────────────────


def test_GET_列出项目_含当前那格(tmp_path: Path) -> None:
    root = tmp_path
    current = _workspace(root, "当前")
    with _client(current) as client:
        response = client.get(PROJECTS_PATH)
    assert response.status_code == 200
    body = response.json()
    assert body["current"] == str(current)
    assert body["root"] == str(root)
    current_rows = [item for item in body["projects"] if item["isCurrent"]]
    assert len(current_rows) == 1
    assert current_rows[0]["name"] == "当前"


def test_POST_建项目_201_且真建出来(tmp_path: Path) -> None:
    current = _workspace(tmp_path, "当前")
    with _client(current) as client:
        response = client.post(PROJECTS_PATH, json={"name": "新任务"})
    assert response.status_code == 201
    assert response.json()["project"]["name"] == "新任务"
    assert (tmp_path / "新任务").is_dir()


def test_POST_建项目_重名_409_带码(tmp_path: Path) -> None:
    current = _workspace(tmp_path, "当前")
    (tmp_path / "已存在").mkdir()
    with _client(current) as client:
        response = client.post(PROJECTS_PATH, json={"name": "已存在"})
    assert response.status_code == 409
    assert response.json()["code"] == PROJECT_EXISTS_CODE


def test_POST_建项目_名字不可用_409_带码(tmp_path: Path) -> None:
    current = _workspace(tmp_path, "当前")
    with _client(current) as client:
        response = client.post(PROJECTS_PATH, json={"name": "///"})
    assert response.status_code == 409
    assert response.json()["code"] == PROJECT_NAME_INVALID_CODE


def test_POST_建项目_体不是对象_400(tmp_path: Path) -> None:
    """外部输入先校验再处理：数组/字符串进来不能变成一次 500。"""
    current = _workspace(tmp_path, "当前")
    with _client(current) as client:
        response = client.post(PROJECTS_PATH, json=["不是对象"])
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_BODY"


def test_POST_建项目_体不是_JSON_400(tmp_path: Path) -> None:
    current = _workspace(tmp_path, "当前")
    with _client(current) as client:
        response = client.post(
            PROJECTS_PATH, content=b"{ not json", headers={"content-type": "application/json"}
        )
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_JSON"


def test_切画布_真的换了工作区_且画布内容跟着换(tmp_path: Path) -> None:
    """★ 核心判据：切完之后，同一台进程读的是**另一份**画布。"""
    root = tmp_path
    first = _workspace(root, "第一格")
    second = _workspace(root, "第二格")
    (second / CANVAS_FILE_NAME).write_text(
        json.dumps({"version": 1, "mode": "workflow", "nodes": [], "edges": []}),
        encoding="utf-8",
    )
    with _client(first) as client:
        assert client.get("/api/workspace").json()["dir"] == str(first)
        response = client.post(PROJECTS_SWITCH_PATH, json={"dir": str(second)})
        assert response.status_code == 200
        body = response.json()
        assert body["changed"] is True
        assert body["previousDir"] == str(first)
        # ① 工作区根跟着换（`/api/workspace` 当场生效，不需要重启）
        assert client.get("/api/workspace").json()["dir"] == str(second)
        # ② 画布也换成第二格那一份（空画布）
        canvas = client.get("/api/canvas").json()
        assert canvas["nodes"] == []
        # ③ 列表里"当前"那一格换了
        listed = client.get(PROJECTS_PATH).json()
        assert listed["current"] == str(second)
        assert [item["name"] for item in listed["projects"] if item["isCurrent"]] == ["第二格"]


def test_切画布_切回原格_内容仍在(tmp_path: Path) -> None:
    """来回切两趟：老格的画布内容没被切走这一动作破坏。"""
    root = tmp_path
    first = _workspace(root, "第一格")
    second = root / "第二格"  # 走**接口**建，不预建目录（预建了 POST 会撞 409）
    with _client(first) as client:
        assert client.post(PROJECTS_PATH, json={"name": "第二格"}).status_code == 201
        assert client.post(PROJECTS_SWITCH_PATH, json={"dir": str(second)}).status_code == 200
        assert client.post(PROJECTS_SWITCH_PATH, json={"dir": str(first)}).status_code == 200
        assert client.get("/api/workspace").json()["dir"] == str(first)


def test_切画布_目标就是当前_200_且_changed_false(tmp_path: Path) -> None:
    current = _workspace(tmp_path, "当前")
    with _client(current) as client:
        response = client.post(PROJECTS_SWITCH_PATH, json={"dir": str(current)})
    assert response.status_code == 200
    assert response.json()["changed"] is False


def test_切画布_目标不在项目根下_404_带码(tmp_path: Path) -> None:
    """这是个"项目库内的切换"口，不是"让网关去开任意目录"的口。"""
    outside = _workspace(tmp_path, "外面的目录")
    # 当前工作区在**另一个根**下 ⇒ 上面那个目录不在它的项目根里
    current = _workspace(tmp_path, "另一个根")
    current = _workspace(current, "当前")
    with _client(current) as client:
        response = client.post(PROJECTS_SWITCH_PATH, json={"dir": str(outside)})
    assert response.status_code == 404
    assert response.json()["code"] == PROJECT_NOT_FOUND_CODE


def test_切画布_根内但不是直接子目录_也拒(tmp_path: Path) -> None:
    """★ 被拒的那一支要**两支都盖到**——根外（上一条）＋**根内非直接子目录**。

    Why 单列：路由的放行判据是「`target == root` 或 `target.parent == root`」；只测
    "根外"时，判据换成"只要在根底下就放行"也照样绿。
    """
    root = tmp_path
    current = _workspace(root, "当前")
    grandchild = _workspace(root, "别的格")
    grandchild = _workspace(grandchild, "孙目录")  # 真实存在、且在根底下
    with _client(current) as client:
        response = client.post(PROJECTS_SWITCH_PATH, json={"dir": str(grandchild)})
    assert response.status_code == 404
    assert response.json()["code"] == PROJECT_NOT_FOUND_CODE


def test_切画布_缺_dir_400(tmp_path: Path) -> None:
    current = _workspace(tmp_path, "当前")
    with _client(current) as client:
        response = client.post(PROJECTS_SWITCH_PATH, json={})
    assert response.status_code == 400


def test_切画布_有群组在跑_409_带码(tmp_path: Path) -> None:
    """★ 闸：本进程自己还在跑的活不许被切走。"""
    current = _workspace(tmp_path, "当前")
    target = _workspace(tmp_path, "目标")
    app = create_app(current / CANVAS_FILE_NAME)
    app.state.canvas_group_executor.running["group-1"] = {"status": "running"}
    with TestClient(app) as client:
        response = client.post(PROJECTS_SWITCH_PATH, json={"dir": str(target)})
    assert response.status_code == 409
    assert response.json()["code"] == PROJECT_SWITCH_BUSY_CODE
    # 被拒 ⇒ 一个字节都没动
    assert Path(app.state.canvas_service.workspace_dir) == current


def test_切画布_新库建不起来_旧工作区仍在服役(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ 「先建新、后停旧」的判据：建新失败时旧工作区**一个字节没被碰过**。

    Why 这条最贵：反过来写（先停旧）时，一次建新失败会把进程留在
    "库已关、监听已停"的残骸上，而它只是**一个 HTTP 请求**触发的。
    """
    current = _workspace(tmp_path, "当前")
    target = _workspace(tmp_path, "坏目标")
    app = create_app(current / CANVAS_FILE_NAME)
    # 按生产的启动序列把监听起上（`entry.main` 的启动步骤）——本条的判据之一是
    # **那条监听没被掐掉**：反着写（先停旧后建新）它当场就断。
    live = entry.start_workspace_watcher(app.state.canvas_service)

    class _Refuse:
        """新库建不起来（替身）——真身那五类拒启都从 `Canvas(...)` 这一句出来。"""

        def __init__(self, *_args: object, **_kwargs: object) -> None:
            raise RuntimeError("拒启（测例替身）")

    # `switch_workspace` 是**函数内** import 的 `Canvas` ⇒ 打模块属性当场生效
    # （留这一句注释是因为它是函数内 import 这个写法唯一的“可打性”理由）。
    monkeypatch.setattr("canvas.service.Canvas", _Refuse)
    with TestClient(app) as client:
        response = client.post(PROJECTS_SWITCH_PATH, json={"dir": str(target)})
        assert response.status_code == 409
        assert response.json()["code"] == "PROJECT_SWITCH_FAILED"
        # 旧工作区仍在服役（读得到、没被切走）
        assert client.get("/api/workspace").json()["dir"] == str(current)
        # 而且它的监听**还在跑**（这就是"先建新、后停旧"那半的判据）
        assert entry.current_watcher_subscription() is live
        assert live.is_alive()


def test_切画布_换绑抛异常_目标锁必须释放(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ D-06b：预检已过、目标锁已取，`service.rebind` 抛异常时锁不许留在进程里。

    Why 这条单列：预检失败路径（`projects.py` 的 `_preflight_workspace_open`）有退回，但预检**通过**后
    的 `service.rebind`（`switch_workspace` 内）没有兜底。异常一旦抛出，`target_lock` 仍被本进程
    持有；后续任何一次对同一目标的切换都会拿到重入计数，而不是被真正挡住/正常取锁。
    判据落在进程内的锁表上：失败后 `current_workspace_lock(target)` 必须是 `None`。
    """
    current = _workspace(tmp_path, "当前")
    target = _workspace(tmp_path, "目标")
    app = create_app(current / CANVAS_FILE_NAME)
    service = app.state.canvas_service

    def _refuse_rebind(_canvas_path: Path) -> None:
        raise RuntimeError("换绑失败（测例替身）")

    monkeypatch.setattr(service, "rebind", _refuse_rebind)

    from server.instance_guard import current_workspace_lock, release_workspace_lock

    with TestClient(app) as client:
        with pytest.raises(RuntimeError, match="换绑失败"):
            client.post(PROJECTS_SWITCH_PATH, json={"dir": str(target)})
        leaked = current_workspace_lock(target)
        try:
            assert leaked is None, "换绑失败后目标锁必须释放（否则本进程永久多持一把）"
        finally:
            # 防御：若回归泄漏，当场收掉，避免污染后续用例的锁表。
            if leaked is not None:
                release_workspace_lock(leaked)


def test_切画布_画布路由也跟着换_闭包捕获那一格(tmp_path: Path) -> None:
    """★ **这一组里最贵的一条**。

    `create_app` 里读画布/存画布那几条路由**闭包捕获**了服务对象，`app.state` 是另一条
    读法 ⇒ "换一个新服务对象"的写法会让两条读法**分叉**：`/api/workspace` 报新格、
    `GET /api/canvas` 读的却是旧格，而画布保存会**静默写进旧工作区**。

    判据：第一格先写一份带标记的画布 ⇒ 切到第二格 ⇒ **读到的必须是第二格那一份**
    （没有那个标记），写进去的东西也落在第二格的盘上。
    """
    root = tmp_path
    first = _workspace(root, "第一格")
    second = root / "第二格"
    (first / CANVAS_FILE_NAME).write_text(
        json.dumps(
            {"version": 1, "mode": "workflow", "nodes": [{"id": "first-marker", "type": "text"}], "edges": []}
        ),
        encoding="utf-8",
    )
    # 读这一侧（第一次读会把节点 id 迁移掉 ⇒ 只判"有没有节点"，不判具体 id）
    with _client(first) as client:
        assert client.post(PROJECTS_PATH, json={"name": "第二格"}).status_code == 201
        assert client.get("/api/canvas").json()["nodes"], "第一格那份画布没读到"
        assert client.post(PROJECTS_SWITCH_PATH, json={"dir": str(second)}).status_code == 200
        after = client.get("/api/canvas").json()
        assert after["nodes"] == [], "切完之后读到的还是旧工作区的画布——两条读法分叉了"
    first_bytes_before = (first / CANVAS_FILE_NAME).read_bytes()
    # 写这一侧：切换之后保存，落点必须是**新**工作区的盘
    with _client(first) as client:
        assert client.post(PROJECTS_SWITCH_PATH, json={"dir": str(second)}).status_code == 200
        credential = client.get("/api/canvas").headers["x-stardust-canvas-version"]
        saved = client.post(
            "/api/canvas",
            json={"version": 1, "mode": "workflow", "nodes": [{"id": "second-marker", "type": "text"}], "edges": []},
            headers={"x-stardust-canvas-base-version": credential},
        )
        assert saved.status_code == 201
    assert (second / CANVAS_FILE_NAME).is_file(), "保存没落到新工作区"
    assert (first / CANVAS_FILE_NAME).read_bytes() == first_bytes_before, (
        "保存把旧工作区的画布改动了——写路径还在旧格"
    )


def test_切画布_跟工作区走的键全部作废重绑(tmp_path: Path) -> None:
    """★ 「只换 `canvas_service`」是不够的：懒建过的服务必须**作废**、新的三件必须换绑。

    Why 单列一条：那些服务都是读 `app.state.canvas_service` 建自己、**建完就留在
    `app.state` 上**（`dependencies.py` / `text_versions.py` / `asset_center.py` 一族）。
    只换一个键的话，旧工作区的资产库/引用库会继续服务新画布——**不报错**，
    只是数据源错了（最隐蔽的一种"切了但没切干净"）。
    """
    root = tmp_path
    first = _workspace(root, "第一格")
    second = root / "第二格"
    app = create_app(first / CANVAS_FILE_NAME)
    with TestClient(app) as client:
        assert client.post(PROJECTS_PATH, json={"name": "第二格"}).status_code == 201
        service = app.state.canvas_service
        old_tags = app.state.canvas_tags_service
        # 假装别的请求已经把这些懒建服务建出来了（清不掉就会留在旧工作区上）
        stale_dependencies = object()
        stale_asset_center = object()
        app.state.dependencies_service = stale_dependencies
        app.state.asset_center_service = stale_asset_center
        assert client.post(PROJECTS_SWITCH_PATH, json={"dir": str(second)}).status_code == 200
        # ★ **服务对象就是同一个**（就地换绑，见 `Canvas.rebind` 的 Why）——
        # 换对象的话，`create_app` 里那六处闭包捕获的路由会留在旧工作区
        assert app.state.canvas_service is service
        assert Path(app.state.canvas_service.workspace_dir) == second
        # 占位符都没了（`dependencies` 那格没人重建 ⇒ None；资产中心那格可能被
        # 换绑后的对账链当场重建 ⇒ 是**真服务**、但绝不能还是我塞的那个占位符）
        assert getattr(app.state, "dependencies_service", None) is None
        assert getattr(app.state, "asset_center_service", None) is not stale_asset_center
        # tags 这一件**故意是同一个对象**：`create_app` 的六条 tag 路由闭包捕获它
        # （`app.state` 那个键没有消费者读）⇒ 只能就地换（`CanvasTags.rebind`）。
        assert app.state.canvas_tags_service is old_tags
        assert app.state.canvas_group_executor.canvas_service is app.state.canvas_service


def test_切画布_撤销侧的vault跟着换(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ P-33-2 生产绑定在**换工作区**时也必须重绑（`switch_workspace` → `entry.boot_workspace`）。

    Why 单列：`boot_workspace` 绑 `trash_buffer.workspace` 的同一处绑 `assets` /
    `_undo_vault`；只在启动那次绑的话，切过去之后到期的 promote 会拿**旧工作区**
    的 vault 去清行（清不到；旧库还被 `rebind` 关掉，摸到就是异常刷屏）。

    判据用 vault 的**对象身份**：`Canvas.rebind` 每次都造一份新 `Vault`
    （旧的那份照关机口径收尾），所以"指向新 vault"就是"不是切之前那一份"。

    **牙齿**：把 `boot_workspace` 里那句 `undo.set_undo_vault(service.vault)` 删掉 →
    第一句红（`assets` 仍是本用例开头钉的 `None`）。
    """
    root = tmp_path
    first = _workspace(root, "第一格")
    second = root / "第二格"
    app = create_app(first / CANVAS_FILE_NAME)
    monkeypatch.setattr(undo.trash_buffer, "workspace", None)
    monkeypatch.setattr(undo.trash_buffer, "assets", None)
    monkeypatch.setattr(undo, "_undo_vault", None)
    with TestClient(app) as client:
        assert client.post(PROJECTS_PATH, json={"name": "第二格"}).status_code == 201
        old_vault = app.state.canvas_service.vault
        assert client.post(PROJECTS_SWITCH_PATH, json={"dir": str(second)}).status_code == 200
        new_vault = app.state.canvas_service.vault
        assert new_vault is not old_vault, "换工作区必须换一份新 vault（否则下面两条谈不上重绑）"
        assert undo.trash_buffer.assets is new_vault, "切画布后缓冲单例还拿着旧工作区的 vault"
        assert undo._undo_vault is new_vault, "切画布后撤销侧还拿着旧工作区的 vault"


def test_rebind_同一对象就地换到新工作区(tmp_path: Path) -> None:
    """`Canvas.rebind` 的正面判据：**对象不变、库换新、路径换新**。"""
    from canvas.service import Canvas

    first = _workspace(tmp_path, "第一格")
    second = _workspace(tmp_path, "第二格")
    service = Canvas(first / CANVAS_FILE_NAME)
    old_store = service.vault_store
    try:
        service.rebind(second / CANVAS_FILE_NAME)
        assert Path(service.workspace_dir) == second
        assert service.vault_store is not old_store
        assert service.vault_store.index_path == str(second / ".stardust" / "index.sqlite")
        # 换绑之后这个服务读的是**新**画布
        empty = asyncio.run(service.get_canvas())
        assert empty["nodes"] == []
    finally:
        service.vault_store.close()


def test_切画布_tag六条路由也跟着换_就地换那一格(tmp_path: Path) -> None:
    """★ 切画布之后 tag 面必须**活着**，而且读的是**新**格。

    Why 单列一条：`create_app` 里那六条 tag 路由（`tag-registry`／`tags`／`tags/{id}`／
    `tags/order`／`tags/{id}/impact`／`DELETE tags/{id}`）用的是**闭包捕获的本地 `tags`**，
    `app.state.canvas_tags_service` 那个键**没有消费者读**。只把
    `app.state` 换成一个新对象，那条换绑就是**空转**，而 `Canvas.rebind`
    已经把旧库关掉 ⇒ 六条路由攥着**已关闭的库**：一刀下去全断（`sqlite3.ProgrammingError:
    Cannot operate on a closed database`），**切回原格也不恢复**（一坏到底）。
    修法＝`CanvasTags.rebind(vault)` 就地换。

    判据两半：① 切后读名册 **200**；② 读到的是**新格**的名册（第一格造的那条标签
    不在里面）——只断 200 的话，"换了个新对象但路由还读旧的"这种半修也能绿。
    """
    root = tmp_path
    first = _workspace(root, "第一格")
    second = root / "第二格"
    with _client(first) as client:
        assert client.post(PROJECTS_PATH, json={"name": "第二格"}).status_code == 201
        registry = client.get("/api/canvas/tag-registry")
        assert registry.status_code == 200
        revision = registry.json()["registry"]["revision"]
        created = client.post(
            "/api/canvas/tags",
            json={"name": "切格标记A14", "kind": "keyword", "revision": revision},
        )
        assert created.status_code == 201

        assert client.post(PROJECTS_SWITCH_PATH, json={"dir": str(second)}).status_code == 200

        # ① 六条路由的读面（名册）必须活着
        after = client.get("/api/canvas/tag-registry")
        assert after.status_code == 200, after.text
        # ② 读到的必须是**新格**的名册（第一格那条标签不在里面）
        # 色板那几条只有 id/kind（没有 name 键）⇒ 按 `.get` 读
        names = [tag.get("name") for tag in after.json()["registry"]["tags"]]
        assert "切格标记A14" not in names, "切完之后读到的还是旧工作区的名册——换绑是空转"

        # 切回去：名册要回来，且**仍然活着**（一坏到底那半的判据）
        assert client.post(PROJECTS_SWITCH_PATH, json={"dir": str(first)}).status_code == 200
        back = client.get("/api/canvas/tag-registry")
        assert back.status_code == 200, back.text
        assert "切格标记A14" in [tag.get("name") for tag in back.json()["registry"]["tags"]]

def test_建项目回体_不是当前格时_isCurrent_为假(tmp_path: Path) -> None:
    """★ P5：回体的 `isCurrent` 必须与**列表侧同义**。

    把"刚建出来这一格"当成 current ⇒ 回体恒 `isCurrent: true`，而进程实际
    还绑在别处——同一个字段两条面两个意思（列表那条算得对）。
    """
    root = tmp_path
    current = _workspace(root, "当前")
    with _client(current) as client:
        created = client.post(PROJECTS_PATH, json={"name": "新建格"})
        assert created.status_code == 201
        assert created.json()["project"]["isCurrent"] is False
        # 列表侧同一条两处同义
        listed = client.get(PROJECTS_PATH).json()["projects"]
        row = next(item for item in listed if item["name"] == "新建格")
        assert row["isCurrent"] is False


def test_switch_workspace_同名同格是空操作(tmp_path: Path) -> None:
    current = _workspace(tmp_path, "当前")
    app = create_app(current / CANVAS_FILE_NAME)
    result = asyncio.run(switch_workspace(app, current))
    assert result["changed"] is False


# ── createdAt（P7-6 后端段）──
#
# 语义：
# - createdAt ＝ 建项目那一刻的毫秒时间戳，**写侧落盘的存储值**——
#   不从文件系统反推（不 stat birthtime），读回也不许用 now 装门面；
# - 读回兜底 ＝ 0（非数字 / 非有限数一律 0）；
#   存量项目不迁移——读回时归一，如实报 0；
# - updatedAt 缺失 ⇒ 退回 createdAt。updatedAt 的源是
#   画布 mtime（口径不动），"缺失"＝mtime 读不动那一格；
# - 排序口径不动：后端默认序仍按 updatedAt（「最近创建」档是前端第三档）。
#
# 元数据边车文件名按契约写死（不从实现 import——同本文件头部那句话的理由）。
_PROJECT_META_FILE_NAME = ".project.json"


def test_建项目_返回体带createdAt_毫秒约等于建时刻(tmp_path: Path) -> None:
    before_ms = int(time.time() * 1000)
    entry_row = create_project(tmp_path, "带生日的格子", current=tmp_path / "别的格")
    after_ms = int(time.time() * 1000)
    assert isinstance(entry_row["createdAt"], int)
    assert before_ms <= entry_row["createdAt"] <= after_ms


def test_建项目_createdAt是落盘存储值_读回还是那一个(tmp_path: Path) -> None:
    """★ 读回必须等于**写下的那一个值**：读时现算 now 的"门面"实现在这里现形
    （建与读之间隔几毫秒，now 门面必不等）。"""
    entry_row = create_project(tmp_path, "带生日的格子", current=tmp_path / "别的格")
    time.sleep(0.005)
    rows = {item["name"]: item for item in list_projects(tmp_path, tmp_path / "别的格")}
    assert rows["带生日的格子"]["createdAt"] == entry_row["createdAt"]


def test_读回_存量项目没有createdAt_兜底0_且updatedAt仍是mtime(tmp_path: Path) -> None:
    """存量项目（手工建的目录、没有元数据）读回 ⇒ createdAt 兜底 0；不做 stat
    兜底、不用 now 装门面。updatedAt 的源**不跟着改**（mtime 口径不动，P7-6 不
    顺手换源）。"""
    root = tmp_path
    legacy = root / "老格子"
    legacy.mkdir()
    canvas_file = legacy / CANVAS_FILE_NAME
    canvas_file.write_text("{}", encoding="utf-8")
    current = _workspace(root, "当前")
    rows = {item["name"]: item for item in list_projects(root, current)}
    assert rows["老格子"]["createdAt"] == 0
    assert rows["老格子"]["updatedAt"] == int(canvas_file.stat().st_mtime * 1000)


@pytest.mark.parametrize(
    "meta_text",
    [
        "{ not json",  # 坏档：不是合法 JSON
        "null",  # 合法 JSON 但不是对象
        '{"createdAt": "2026-10-13"}',  # 键在但不是数字
        '{"createdAt": null}',
        '{"createdAt": Infinity}',  # 非有限数（Python json 默认收 Infinity/NaN 字面量）
        '{"createdAt": NaN}',
        '{"createdAt": true}',  # Python 里 bool 是 int 的实例——必须是兜底不是 1
        '{"createdAt": ' + "9" * 400 + "}",  # 任意精度大整数：过 isfinite 会 OverflowError
    ],
)
def test_读回_meta坏档或非有限数字_兜底0_不炸(tmp_path: Path, meta_text: str) -> None:
    root = tmp_path
    broken = root / "坏meta格子"
    broken.mkdir()
    (broken / CANVAS_FILE_NAME).write_text("{}", encoding="utf-8")
    (broken / _PROJECT_META_FILE_NAME).write_text(meta_text, encoding="utf-8")
    current = _workspace(root, "当前")
    rows = {item["name"]: item for item in list_projects(root, current)}
    assert rows["坏meta格子"]["createdAt"] == 0


def test_读回_meta非utf8_兜底0_不炸(tmp_path: Path) -> None:
    """非 UTF-8 边车（手改档事故）⇒ 兜底 0。`UnicodeDecodeError` 是 `ValueError`
    不是 `OSError`——不单独接住它会把 `list_projects` 整条路炸成 500。"""
    root = tmp_path
    broken = root / "乱码meta格子"
    broken.mkdir()
    (broken / CANVAS_FILE_NAME).write_text("{}", encoding="utf-8")
    (broken / _PROJECT_META_FILE_NAME).write_bytes(b"\xff\xfe\x00\x93")
    current = _workspace(root, "当前")
    rows = {item["name"]: item for item in list_projects(root, current)}
    assert rows["乱码meta格子"]["createdAt"] == 0


def test_读回_meta里的浮点_照原样保留_不截断(tmp_path: Path) -> None:
    """★ 浮点值不截断：`1.5` 进来读回还是 `1.5`。

    时间戳不截断是刻意判据（`revision` 那类才截断，`createdAt`/`updatedAt` 不截）。
    写侧恒写毫秒整数，这格只可能出现在手改的边车里。钉在这里，防"顺手 int()"
    改回去。
    """
    root = tmp_path
    fractional = root / "浮点meta格子"
    fractional.mkdir()
    (fractional / CANVAS_FILE_NAME).write_text("{}", encoding="utf-8")
    (fractional / _PROJECT_META_FILE_NAME).write_text(
        '{"createdAt": 1.5}', encoding="utf-8"
    )
    (root / "真实量级格子").mkdir()
    (root / "真实量级格子" / CANVAS_FILE_NAME).write_text("{}", encoding="utf-8")
    (root / "真实量级格子" / _PROJECT_META_FILE_NAME).write_text(
        '{"createdAt": 1750000000000.5}', encoding="utf-8"
    )
    current = _workspace(root, "当前")
    rows = {item["name"]: item for item in list_projects(root, current)}
    assert rows["浮点meta格子"]["createdAt"] == 1.5
    assert rows["真实量级格子"]["createdAt"] == 1750000000000.5


def test_读回_mtime读不动_updatedAt退回createdAt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """updatedAt 的源（mtime）读不动 ＝ "updatedAt 缺失" ⇒ 退回 createdAt。"""
    root = tmp_path
    other = _workspace(root, "别的格")
    created_row = create_project(root, "新格", current=other)
    created_at = created_row["createdAt"]
    assert created_at > 0

    def _unreadable(directory: Path) -> int:
        raise OSError("盘抽风（测例替身）")

    monkeypatch.setattr("server.projects._modification_time_ms", _unreadable)
    rows = {item["name"]: item for item in list_projects(root, other)}
    assert rows["新格"]["updatedAt"] == created_at


def test_读回_mtime读不动_存量格updatedAt退到0(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """存量格（createdAt 也是 0）mtime 读不动 ⇒ updatedAt 仍是 0——
    兜底链的终点是 0，不是异常。"""
    root = tmp_path
    legacy = root / "老格子"
    legacy.mkdir()
    (legacy / CANVAS_FILE_NAME).write_text("{}", encoding="utf-8")
    current = _workspace(root, "当前")

    def _unreadable(directory: Path) -> int:
        raise OSError("盘抽风（测例替身）")

    monkeypatch.setattr("server.projects._modification_time_ms", _unreadable)
    rows = {item["name"]: item for item in list_projects(root, current)}
    assert rows["老格子"]["updatedAt"] == 0


def test_POST_建项目_201回体带createdAt_列表里同值_存量格为0(tmp_path: Path) -> None:
    """路由面同契约：201 回体的 `project.createdAt` ≈ 建时刻；列表里那一格同值；
    手工预建的存量格在列表里 createdAt ＝ 0。"""
    current = _workspace(tmp_path, "当前")
    legacy = tmp_path / "存量格"
    legacy.mkdir()
    (legacy / CANVAS_FILE_NAME).write_text("{}", encoding="utf-8")
    before_ms = int(time.time() * 1000)
    with _client(current) as client:
        created = client.post(PROJECTS_PATH, json={"name": "新任务"})
        assert created.status_code == 201
        body_created_at = created.json()["project"]["createdAt"]
        assert before_ms <= body_created_at <= int(time.time() * 1000)
        rows = {item["name"]: item for item in client.get(PROJECTS_PATH).json()["projects"]}
        assert rows["新任务"]["createdAt"] == body_created_at
        assert rows["存量格"]["createdAt"] == 0


# ── 守卫：`app.state` 键清单不许烂 ────────────────────────────────────


_SERVER_SRC = Path(__file__).resolve().parents[2] / "src" / "server"
_STATE_ASSIGNMENT = re.compile(r"app\.state\.([A-Za-z_][A-Za-z0-9_]*)\s*=")


def test_app_state_键全在清单里() -> None:
    """机器闸：`src/server/**` 里每一处 `app.state.<名> =` 都必须在两张表之一里。

    Why：那些键里凡是**跟着工作区走**的（读 `canvas_service` 建自己），切换时不清掉
    就会拿着旧工作区的库继续服务 —— 这是"切了但没切干净"最隐蔽的一种形态，
    而它不会以任何报错的形式出现。漏登记当场红。
    """
    assigned: set[str] = set()
    for source in _SERVER_SRC.rglob("*.py"):
        assigned.update(_STATE_ASSIGNMENT.findall(source.read_text(encoding="utf-8")))
    known = set(WORKSPACE_SCOPED_STATE_KEYS) | set(_PROCESS_SCOPED_STATE_KEYS)
    assert assigned, "扫描器一条都没扫到——判据多半坏了"
    assert assigned <= known, (
        "这些 app.state 键既不在工作区清单、也不在进程级豁免表里："
        f"{sorted(assigned - known)} —— 它跟着工作区走吗？跟着就进 "
        "`WORKSPACE_SCOPED_STATE_KEYS`，不跟就把理由写进 `_PROCESS_SCOPED_STATE_KEYS`。"
    )
    # 反向：清单里的每一条都还得真的在用（表不许腐烂）
    assert set(WORKSPACE_SCOPED_STATE_KEYS) <= assigned, (
        f"工作表里有已经没人写的键：{sorted(set(WORKSPACE_SCOPED_STATE_KEYS) - assigned)}"
    )


# ── P-127：项目切换时清扫 `canvas.json.tmp-*` ─────────────────────────────
#
# 规则（`src/server/projects.py` 的 `_prune_stale_canvas_tmp_files`）：
# **0 字节 OR mtime 超过 `STALE_CANVAS_TMP_MAX_AGE_SECONDS` ⇒ 删**。
# 前四格钉清扫行为，后两格钉「拒绝/空操作时不许动目标盘」的闸次序。


def _write_valid_canvas(workspace: Path) -> Path:
    """目标工作区必须是**能开起来**的：预检会真开一次 `Canvas`。"""
    canvas_path = workspace / CANVAS_FILE_NAME
    canvas_path.write_text(
        json.dumps(empty_canvas(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return canvas_path


def _seed_tmp_files(workspace: Path) -> tuple[Path, Path]:
    dead = workspace / f"{CANVAS_FILE_NAME}.tmp-deadbeef"
    fresh = workspace / f"{CANVAS_FILE_NAME}.tmp-fresh"
    dead.write_bytes(b"")
    fresh.write_text("fresh-tmp", encoding="utf-8")
    return dead, fresh


def test_p127_项目切换_0字节tmp被清(tmp_path: Path) -> None:
    """0 字节 `canvas.json.tmp-*` 是崩溃残件 ⇒ 切到该工作区时必须删掉。"""
    current = _workspace(tmp_path, "当前")
    target = _workspace(tmp_path, "目标")
    _write_valid_canvas(current)
    _write_valid_canvas(target)
    dead, _fresh = _seed_tmp_files(target)

    with _client(current) as client:
        result = asyncio.run(switch_workspace(client.app, target))

    assert result["changed"] is True
    assert not dead.exists(), f"0 字节 tmp 没被清：{dead}"


def test_p127_项目切换_新鲜tmp保留(tmp_path: Path) -> None:
    """非 0 字节且 mtime 新鲜的 tmp 可能正在写 ⇒ 不许扫掉。"""
    current = _workspace(tmp_path, "当前")
    target = _workspace(tmp_path, "目标")
    _write_valid_canvas(current)
    _write_valid_canvas(target)
    _dead, fresh = _seed_tmp_files(target)

    with _client(current) as client:
        result = asyncio.run(switch_workspace(client.app, target))

    assert result["changed"] is True
    assert fresh.exists(), f"新鲜 tmp 被误删：{fresh}"
    assert fresh.read_text(encoding="utf-8") == "fresh-tmp"


def test_p127_项目切换_有效画布字节不动(tmp_path: Path) -> None:
    """清扫只碰 `canvas.json.tmp-*`：有效 `canvas.json` 的字节/hash 不许变。"""
    current = _workspace(tmp_path, "当前")
    target = _workspace(tmp_path, "目标")
    _write_valid_canvas(current)
    target_canvas = _write_valid_canvas(target)
    before = hashlib.sha256(target_canvas.read_bytes()).hexdigest()

    with _client(current) as client:
        result = asyncio.run(switch_workspace(client.app, target))

    assert result["changed"] is True
    after = hashlib.sha256(target_canvas.read_bytes()).hexdigest()
    assert after == before, "有效画布被清扫路径改写了"


# ── P-127 追加：超龄非空 / 闸次序 / 0 字节不看年龄 ─────────


#: 清扫阈值上沿再 +1 秒：用 `os.utime` 精确造 mtime，不依赖真实等待。
P127_STALE_AGE_SECONDS = STALE_CANVAS_TMP_MAX_AGE_SECONDS + 1
P127_STALE_TMP_PAYLOAD = "half-written-canvas-json"


def _seed_stale_tmp(workspace: Path, name: str = "canvas.json.tmp-stale") -> Path:
    """造一个**非 0 字节且超龄**的 tmp（崩溃残件的主形态：写一半被杀）。"""
    path = workspace / name
    path.write_text(P127_STALE_TMP_PAYLOAD, encoding="utf-8")
    stale_mtime = time.time() - P127_STALE_AGE_SECONDS
    os.utime(path, (stale_mtime, stale_mtime))
    return path


def test_p127_项目切换_非空超龄tmp被清(tmp_path: Path) -> None:
    """非 0 字节 ＋ mtime 超过 `STALE_CANVAS_TMP_MAX_AGE_SECONDS` ⇒ 删（与「新鲜tmp保留」那一格成对）。

    Why 这一格是主规则的半壁：原子写「打开临时件 → 写一半被杀」留下的是**非空**
    半成品，不是 0 字节；只钉 0 字节那格时，实现退化成"只删 0 字节"也全绿。
    """
    current = _workspace(tmp_path, "当前")
    target = _workspace(tmp_path, "目标")
    _write_valid_canvas(current)
    target_canvas = _write_valid_canvas(target)
    before = hashlib.sha256(target_canvas.read_bytes()).hexdigest()
    stale = _seed_stale_tmp(target)

    with _client(current) as client:
        result = asyncio.run(switch_workspace(client.app, target))

    assert result["changed"] is True
    assert not stale.exists(), f"超龄非空 tmp 没被清：{stale}"
    after = hashlib.sha256(target_canvas.read_bytes()).hexdigest()
    assert after == before, "清扫路径改写了有效 canvas.json"


def test_p127_忙碌拒绝_目标盘陈旧tmp原样还在(tmp_path: Path) -> None:
    """有群组在跑 ⇒ 409 `PROJECT_SWITCH_BUSY`，**一个字节都不动**（含目标盘的 tmp）。

    Why：清扫必须排在 `_in_flight_group_ids` 忙闸之后——否则拒绝路径仍会删目标盘
    的 tmp，与同函数 doc 的「一个字节都不动」冲突。
    """
    current = _workspace(tmp_path, "当前")
    target = _workspace(tmp_path, "目标")
    _write_valid_canvas(current)
    _write_valid_canvas(target)
    stale = _seed_stale_tmp(target, name="canvas.json.tmp-stale-busy")

    with _client(current) as client:
        client.app.state.canvas_group_executor.running["group-1"] = {
            "status": "running"
        }
        response = client.post(PROJECTS_SWITCH_PATH, json={"dir": str(target)})

    assert response.status_code == 409
    assert response.json()["code"] == PROJECT_SWITCH_BUSY_CODE
    assert stale.exists(), (
        "忙碌拒绝仍改写了目标盘：清扫（`_prune_stale_canvas_tmp_files`）跑在忙闸"
        "（`_in_flight_group_ids`）之前，与 `switch_workspace` doc 的"
        "「一个字节都不动」冲突"
    )
    assert stale.read_text(encoding="utf-8") == P127_STALE_TMP_PAYLOAD


def test_p127_同目录空操作_目标盘陈旧tmp不被清(tmp_path: Path) -> None:
    """切到当前那一格是空操作（`changed: false`）⇒ 陈旧 tmp 仍在原处。

    Why：清扫必须排在 `target == current_dir` 空操作判定之后——否则空操作也带副作用。
    """
    current = _workspace(tmp_path, "当前")
    _write_valid_canvas(current)
    stale = _seed_stale_tmp(current, name="canvas.json.tmp-stale-same-dir")

    with _client(current) as client:
        response = client.post(PROJECTS_SWITCH_PATH, json={"dir": str(current)})

    assert response.status_code == 200
    assert response.json()["changed"] is False
    assert stale.exists(), (
        "同目录空操作仍清盘：`_prune_stale_canvas_tmp_files` 跑在"
        "`switch_workspace` 的 `target == current_dir` 空操作判定之前"
    )
    assert stale.read_text(encoding="utf-8") == P127_STALE_TMP_PAYLOAD


def test_p127_项目切换_0字节tmp不看年龄一律删(tmp_path: Path) -> None:
    """判据是「0 字节**或** mtime 超过 `STALE_CANVAS_TMP_MAX_AGE_SECONDS`」⇒ 0 字节
    不看年龄（mtime 新鲜也删）。

    与 `test_p127_项目切换_新鲜tmp保留` 区分：那条的 tmp 是非 0 字节；"新鲜"
    从来不是保留的唯一条件。
    """
    current = _workspace(tmp_path, "当前")
    target = _workspace(tmp_path, "目标")
    _write_valid_canvas(current)
    _write_valid_canvas(target)
    empty = target / f"{CANVAS_FILE_NAME}.tmp-empty-fresh"
    empty.write_bytes(b"")
    fresh_mtime = time.time()
    os.utime(empty, (fresh_mtime, fresh_mtime))

    with _client(current) as client:
        result = asyncio.run(switch_workspace(client.app, target))

    assert result["changed"] is True
    assert not empty.exists(), f"0 字节新鲜 tmp 没被清（0 字节不看年龄）：{empty}"


# ── P-127 分支级三格（不证真盘边界）────────────────────────────────────
#
# 这三格直接调 `_prune_stale_canvas_tmp_files`：只证「目录/符号链接/OSError」
# 三个分支的判据，不证真实断电、只读盘、Windows 权限边界。


def test_p127_分支_同名目录不是文件_保留(tmp_path: Path) -> None:
    """分支级，不证真盘边界：`canvas.json.tmp-*` 若是**目录** ⇒ 保留。

    Why：清扫只该删「原子写残留的文件」；同名目录可能是用户/别的工具建的，
    `Path.is_file()` 为假就必须跳过，不能按名字扫掉。
    """
    workspace = _workspace(tmp_path, "目标")
    directory = workspace / f"{CANVAS_FILE_NAME}.tmp-directory"
    directory.mkdir()

    _prune_stale_canvas_tmp_files(workspace)

    assert directory.is_dir(), f"同名目录被清扫误删：{directory}"


def test_p127_分支_符号链接_保留(tmp_path: Path) -> None:
    """分支级，不证真盘边界：tmp 名是 **symlink** ⇒ 保留（不跟随、不删链接）。"""
    workspace = _workspace(tmp_path, "目标")
    target = workspace / "keep-target.txt"
    target.write_text("keep", encoding="utf-8")
    link = workspace / f"{CANVAS_FILE_NAME}.tmp-link"
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError) as error:
        pytest.skip(f"当前环境建不出符号链接：{error}")

    _prune_stale_canvas_tmp_files(workspace)

    assert link.is_symlink(), f"符号链接被清扫误删：{link}"
    assert target.read_text(encoding="utf-8") == "keep"


def test_p127_分支_glob与unlink抛OSError_不崩且其余照规则(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """分支级，不证真盘边界：`glob`/`unlink` 抛 `OSError` ⇒ 不崩，其余照规则。

    两段：
    ① `glob` 抛 `OSError` ⇒ 整次清扫早退，三件都还在；
    ② `unlink` 对其中一件抛 `OSError` ⇒ 只跳过该件，0 字节另一件照删、新鲜非空件照留。
    """
    workspace = _workspace(tmp_path, "目标")
    blocked = workspace / f"{CANVAS_FILE_NAME}.tmp-blocked"
    cleaned = workspace / f"{CANVAS_FILE_NAME}.tmp-cleaned"
    fresh = workspace / f"{CANVAS_FILE_NAME}.tmp-fresh"
    blocked.write_bytes(b"")
    cleaned.write_bytes(b"")
    fresh.write_text("fresh", encoding="utf-8")

    original_glob = Path.glob

    def raising_glob(self: Path, pattern: str, *args: object, **kwargs: object) -> object:
        if self == workspace:
            raise OSError("glob boom")
        return original_glob(self, pattern, *args, **kwargs)

    monkeypatch.setattr(Path, "glob", raising_glob)
    _prune_stale_canvas_tmp_files(workspace)
    assert blocked.exists() and cleaned.exists() and fresh.exists(), (
        "glob 抛 OSError 时不该动任何一件"
    )

    monkeypatch.setattr(Path, "glob", original_glob)
    original_unlink = Path.unlink

    def raising_unlink(self: Path, *args: object, **kwargs: object) -> None:
        if self == blocked:
            raise OSError("unlink boom")
        original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", raising_unlink)
    _prune_stale_canvas_tmp_files(workspace)

    assert blocked.exists(), "unlink 抛 OSError 的那一件应被跳过"
    assert not cleaned.exists(), "其余 0 字节 tmp 仍应照规则清掉"
    assert fresh.exists(), "新鲜非空 tmp 仍应保留"


def test_p127_预检失败_目标盘陈旧tmp原样还在(tmp_path: Path) -> None:
    """★ 位置判据：预检失败 ⇒ 目标盘的陈旧 tmp **必须还在**。

    Why：清扫必须排在预检之后——预检失败根本走不到清扫；把清扫放在函数最前
    就会先清（这一格就是这条次序的判据）。

    分支级前置：目标 `canvas.json` 不可解析（预检判为有历史、缺索引 ⇒
    `historical-index-missing` 拒开），不是 mock 抛错。
    """
    current = _workspace(tmp_path, "当前")
    target = _workspace(tmp_path, "目标")
    _write_valid_canvas(current)
    target_canvas = target / CANVAS_FILE_NAME
    target_canvas.write_text("{not-json", encoding="utf-8")
    before = hashlib.sha256(target_canvas.read_bytes()).hexdigest()
    stale = _seed_stale_tmp(target, name="canvas.json.tmp-stale-preflight")

    with _client(current) as client:
        response = client.post(PROJECTS_SWITCH_PATH, json={"dir": str(target)})

    assert response.status_code == 409
    assert response.json()["code"] == "PROJECT_SWITCH_FAILED"
    assert stale.exists(), (
        "预检失败仍清掉了目标盘 tmp：清扫跑在 `_preflight_workspace_open` 之前；"
        "P-127 的 657 修法（预检成功后、dispose 前）才满足本格"
    )
    assert stale.read_text(encoding="utf-8") == P127_STALE_TMP_PAYLOAD
    assert hashlib.sha256(target_canvas.read_bytes()).hexdigest() == before, (
        "预检失败改写了目标 canvas.json"
    )
def test_切换工作区_先停旧恢复_新执行器起来后再起新恢复(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`service.rebind` 前先停恢复并等收尾；新执行器建好后起新恢复。"""
    current = _workspace(tmp_path, "当前")
    target = _workspace(tmp_path, "目标")
    _write_valid_canvas(current)
    _write_valid_canvas(target)

    events: list[tuple[str, str]] = []

    class _FakeRecovery:
        def __init__(self, name: str) -> None:
            self.name = name

        async def stop(self) -> None:
            events.append(("stop", self.name))

        async def start(self) -> None:
            events.append(("start", self.name))

    new_recovery = _FakeRecovery("new")

    with _client(current) as client:
        app = client.app
        app.state.generation_recovery = _FakeRecovery("old")
        app.state.generation_recovery_enabled = True

        import server.app as app_module

        monkeypatch.setattr(
            app_module, "build_generation_recovery", lambda app, service: new_recovery
        )
        result = asyncio.run(switch_workspace(app, target))

        assert result["changed"] is True
        assert app.state.generation_recovery is new_recovery

    assert events == [("stop", "old"), ("start", "new")]
