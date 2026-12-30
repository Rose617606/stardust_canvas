"""rename / move 之后**索引必须跟着走**：这组用例覆盖改名/搬移之后的索引状态，
以及监听侧必须发出的 `renamed` 事件。

## 行为边界

`POST /api/files/rename` **自己不写资产行**：它只改盘上的文件、压栈、按 id 改画布
节点。

资产行由**监听侧**写：文件监听器按 dev + inode 配对，改名落进同一条 `renamed`
事件 → 按旧路径定位那一行 → 按 id 改 path + name。

⇒ **改名之后的可观察结果 = 新路径查得到、旧路径查不到、id 不变**（延迟由监听器
决定：`RENAME_WINDOW_MS` 是 5 s）。

## 这半件事只归**监听侧**

改名路由只动盘与画布节点，**一个字段都不写资产行**。这组用例**自己把生产监听链
装起来**（`server/entry.py` 的 `start_workspace_watcher` 是 `2b-1..2b-4` 这条链在
本仓的唯一装配点），断言点落在"事件之后"。

**为什么必须装生产那条链、不在用例里直接调 handler**：监听侧的行为是一条**整链**
（`AssetWatcher` → 写完成闸 + 回声闸 → `AssetHandlers`）。直接调 `handle_rename`
会把"事件到底有没有从**生产出口**出来"这一格绕开——而那正是这组用例要回答的问题
（`#64`：画布刷新接线时，API 改名不能静默不发事件；出口就是
`entry.record_asset_change_event`）。

**这组用例验的是"改坏了会红"**：凡是要等事件的那几条，红法都是 `_wait_for` 超时
（链没接住 / handler 没发 `renamed` / 行的定位键对不上）。不装链的那两条在各自
docstring 里写清了为什么。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from canvas.vault import Vault
from server import entry
from server.app import create_app

RENAME_URL = "/api/files/rename"
MOVE_URL = "/api/files/move"
MEDIA_NODE_URL = "/api/canvas/media-node"
ASSETS_URL = "/api/assets"

# 真监听是异步的 ⇒ 一律宽松超时 + 轮询（常数等待在慢机器上假红，与 `tests/canvas/`
# 那几条 `_live` 用例同一个口径）。
LIVE_TIMEOUT_S = 20.0

# "等它安静下来"的观察窗：只给**没有事件可等**的那一格用（回滚之后可能一条事件都
# 不来——内核会把两次 `os.replace` 塌成一条、或者那条 add 落进写完成闸的哑格）。
# 取 1.0 s：大于"写完成闸 200 ms + pollInterval 50 ms + emitter 延迟"。
QUIET_WINDOW_S = 1.0

# 1x1 PNG——用**媒体**资产做 media-node 那一格：`.md` 是 text，会被类型闸挡在
# 400 `ASSET_TYPE_NOT_PLACEABLE`（那是"找到了、但类型不能当画布媒体"），
# 201 才是"这一格彻底通了"。同一份字节也用来对 `/files/id` 的响应体。
PNG_BYTES = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082"
)


def _wait_for(predicate: Callable[[], bool], *, timeout_s: float = LIVE_TIMEOUT_S) -> bool:
    """轮询到条件成立。Why 轮询而不是 sleep 常数：事件是异步到的，常数在慢机器上假红。"""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


class _Listener:
    """生产那条链的把手：真监听 + 真两道闸 + 真 handler，出口落进 `events`。

    `emit` 出口接的是 `entry.record_asset_change_event`——**生产上就是那一格**
    （`WatcherSubscription.__init__` 在构造时读这个模块全局，不给 `emit` 就用它）。
    用例把这个全局换成 `events.append`，于是"事件有没有从生产出口出来"是一格可断言的
    事实，不是从代码里推出来的（换法必须在 `start()` **之前**：读取发生在构造那一刻）。
    """

    def __init__(self, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
        self._client = client
        self._monkeypatch = monkeypatch
        self.events: list[dict[str, Any]] = []
        self.subscription: entry.WatcherSubscription | None = None

    def start(self) -> _Listener:
        self._monkeypatch.setattr(entry, "record_asset_change_event", self.events.append)
        self.subscription = entry.start_workspace_watcher(_service(self._client))
        assert self.subscription.is_alive(), "监听线程没起来——这条用例没咬住靶子"
        return self

    def in_flight(self) -> frozenset[str]:
        """现在被写完成闸按住的路径（`WatcherSubscription.in_flight_paths`）。"""
        subscription = self.subscription
        assert subscription is not None, "还没 start()"
        return subscription.in_flight_paths()

    def of_type(self, kind: str) -> list[dict[str, Any]]:
        return [event for event in self.events if event.get("type") == kind]

    def wait_for_type(self, kind: str) -> dict[str, Any]:
        """等到 `kind` 那一条事件（回第一条）。超时就是"链没接住"那一格的红。"""
        assert _wait_for(lambda: bool(self.of_type(kind))), (
            f"没等到 {kind} 事件——链没接住（现在只收到 "
            f"{[event.get('type') for event in self.events]}）"
        )
        return self.of_type(kind)[0]

    def settle(self) -> None:
        """等这条链把手上那件事做完：先看见"在飞"，再看见"排空"。

        排空是**判定性**的（不是猜时长）：放行那一句跑在闸的锁里、且**先摘表再投递**
        （`WriteCompletionGate._poll_once`），而 `in_flight_paths()` 拿的是同一把锁
        ⇒ 它读到空的时候，下游 handler 已经跑完。
        """
        assert _wait_for(lambda: bool(self.in_flight())), (
            "链上一条在飞事件都没有——这条用例没咬住靶子"
        )
        assert _wait_for(lambda: not self.in_flight()), "在飞事件一直没排空"


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    """真 `create_app`（`file_writes` / `files_by_id` / `media-node` 都已接线）。

    Why 不用测试侧临时 include：这组用例问的正是"线上那条路能不能过"，
    自己接一条线进来就把承重的注册次序绕开了（`files_by_id` 必须排在
    `media_files` 之前，`app.py` 那一块有哨兵盯着）。

    ⚠️ 这个夹具**不装监听**（`create_app` 与 lifespan 都不装，那是 `entry.main()` 的
    事——`entry.py` 模块 docstring 记着为什么不装在工厂里）。要监听的那几条自己
    `listener.start()`。
    """
    app = create_app(tmp_path / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def listener(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> Iterator[_Listener]:
    """生产那条链（`entry.start_workspace_watcher`）+ 把它的出口接进 `events`。

    `start()` 由用例自己挑时机（有的格要先摆好盘上的文件再睁眼——预置文件不发事件，
    但摆文件时的 unlink 会排一条 5.5 s 的延迟删除，那是白等一轮）。
    """
    yield _Listener(client, monkeypatch)


@pytest.fixture(autouse=True)
def _no_leaked_global_subscription() -> Iterator[None]:
    """模块级那一份（`entry._subscription`）不许活过用例——它是**进程单例**。

    收两遍是故意的：前面那一遍挡"上一个用例漏收"，后面那一遍挡"这个用例漏收"
    （`dispose_workspace_watcher` 幂等）。漏掉的后果不是一个监听线程留着，而是
    下一条用例拿到**别人工作区**的那条链（`start_workspace_watcher` 是幂等的）。
    """
    entry.dispose_workspace_watcher()
    yield
    entry.dispose_workspace_watcher()


def _service(client: TestClient) -> Any:
    return client.app.state.canvas_service


def _workspace(client: TestClient) -> Path:
    return _service(client).workspace_dir


def _vault(client: TestClient) -> Vault:
    return _service(client).vault


def _asset_rows(client: TestClient) -> list[dict[str, Any]]:
    payload = client.get(ASSETS_URL).json()
    return payload if isinstance(payload, list) else payload.get("assets", [])


def _asset_row(client: TestClient, asset_id: str) -> dict[str, Any]:
    for row in _asset_rows(client):
        if row.get("id") == asset_id:
            return row
    raise AssertionError(f"asset {asset_id} not in GET {ASSETS_URL}")


def _enroll_png(client: TestClient, name: str) -> dict[str, Any]:
    abs_path = _workspace(client) / name
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    abs_path.write_bytes(PNG_BYTES)
    outcome = _vault(client).enroll_asset(str(abs_path))
    assert outcome.kind == "enrolled" and outcome.record is not None
    return outcome.record


# ── 验收格：★ 事件必须从生产出口出来 ──────────────────────────────────


def test_改名之后_生产监听链发出renamed带old_path(
    client: TestClient, listener: _Listener
) -> None:
    """★★ **本包的验收格**：API 改名必须由监听侧发一条 `renamed`（带 `old_path`）。

    这一条事件就是画布刷新要用的那一格——`entry.record_asset_change_event` 的
    docstring 明写它是接线的落点（"画布刷新要的是同一条通道，接线时把这一格换掉"）。

    事件是**唯一可观察的出口**：路由先把行搬到新路径，监听侧若配不成对，就**一条
    事件都不发**。所以这条用例测的不是"行有没有动"，是"**动的那一下有没有被说出来**"。

    判据三条（监听侧按旧路径定位、按 id 重绑的可观察面）：恰好一条 `renamed`、
    `old_path` 是旧路径、行在新路径上且 id 不变。
    """
    record = _enroll_png(client, "a.png")
    listener.start()

    response = client.post(RENAME_URL, json={"path": "a.png", "new_name": "b.png"})
    assert response.status_code == 201

    assert _wait_for(lambda: bool(listener.of_type("renamed"))), (
        "改名之后监听侧一条 renamed 都没发——事件在生产出口那一格是静默的"
        f"（收到的是 {[event.get('type') for event in listener.events]}）"
    )
    renamed = listener.of_type("renamed")
    assert len(renamed) == 1, f"改名该只配一次对：{len(renamed)} 条 renamed"
    assert renamed[0]["old_path"] == "a.png"
    assert renamed[0]["row"]["path"] == "b.png"
    assert renamed[0]["row"]["id"] == record["id"], "改名不是换行"


# ── 四格：改完之后四件事各是什么 ─────────────────────────────────────


def test_rename_之后四格_新路径查得到_旧路径查不到_两处404转200(
    client: TestClient, listener: _Listener
) -> None:
    """改完之后四件事各是什么：新路径查得到、旧路径查不到、列表跟着换、按新路径
    建媒体节点 201 而按旧路径 404。

    断言点全部落在** `renamed` 之后**：响应回来那一刻索引还没动，行是监听侧在响应
    之后改的（`RENAME_WINDOW_MS` 那 5 s 窗口罩的就是这段延迟）。
    """
    record = _enroll_png(client, "a.png")
    asset_id = record["id"]
    listener.start()

    response = client.post(RENAME_URL, json={"path": "a.png", "new_name": "b.png"})
    assert response.status_code == 201
    assert response.json() == {"ok": True, "new_path": "b.png", "new_name": "b.png"}

    listener.wait_for_type("renamed")

    # ① 新路径查得到——而且是**同一行**（id 不变），name 跟着新基名走
    #    （按 id 重绑，name 取新路径的基名）。
    new_row = _vault(client).get_by_path("b.png")
    assert new_row is not None
    assert new_row["id"] == asset_id
    assert new_row["name"] == "b.png"

    # ② 旧路径查不到（不是"两行并存"）。
    assert _vault(client).get_by_path("a.png") is None

    # ③ `GET /api/assets` 出的那一行也换了路径（列表是另一个出口，别让它说旧话）。
    assert _asset_row(client, asset_id)["path"] == "b.png"

    # ④ 按新路径建媒体节点 201、按旧路径 404——这一格是"通没通"的判别格。
    node = client.post(MEDIA_NODE_URL, json={"assetPath": "b.png"})
    assert node.status_code == 201
    assert node.json()["assetId"] == asset_id
    stale = client.post(MEDIA_NODE_URL, json={"assetPath": "a.png"})
    assert stale.status_code == 404
    assert stale.json()["code"] == "ASSET_NOT_TRACKED"

    # ⑤ 按 id 取文件：行里的 path 就是它的解析源（`asset_resolve` 取
    #    工作区目录 + 行的 path），所以这一格与 ① 同生共死。
    by_id = client.get(f"/files/id/{asset_id}")
    assert by_id.status_code == 200
    assert by_id.content == PNG_BYTES


def test_rename_之后重新加载_行在新路径(client: TestClient, listener: _Listener) -> None:
    """**落盘**那一格：另起一个 `Vault` 从 `vault.json` 读回来。

    Why 单列一条：只改内存、不写盘也能让上面那条全绿（它问的是同一个进程里的
    索引），而"重启之后行还在不在新路径上"是另一件事——`_persist_index` 的
    rollback 那一支正是为它写的。
    """
    record = _enroll_png(client, "a.png")
    listener.start()
    assert client.post(RENAME_URL, json={"path": "a.png", "new_name": "b.png"}).status_code == 201
    listener.wait_for_type("renamed")

    reloaded = Vault(_workspace(client))
    assert reloaded.get_by_path("a.png") is None
    assert reloaded.get_by_path("b.png")["id"] == record["id"]


def test_rename_点击串带点斜杠_仍按解析后的相对路径重绑(
    client: TestClient, listener: _Listener
) -> None:
    """改名那个动作**不因客户端写法而变**：`./a.png` 与 `a.png` 落到同一格。

    监听侧存的是 realpath 归一后的 posix 相对路径（由 `realpath → relative →
    分隔符替换` 算出），而行的 `path` 恒是这个形状 ⇒ **客户端字符串根本不进重绑
    那一格**——行的定位键永远由监听侧归一。

    ⚠️ 画布节点那一半**仍用客户端原串**（本模块现行实现）：两者本来就是两条独立
    的机制、两个键，这条用例只看索引那一半。
    """
    record = _enroll_png(client, "a.png")
    listener.start()

    response = client.post(RENAME_URL, json={"path": "./a.png", "new_name": "b.png"})
    assert response.status_code == 201
    listener.wait_for_type("renamed")

    assert _vault(client).get_by_path("a.png") is None
    assert _vault(client).get_by_path("b.png")["id"] == record["id"]


def test_rename_源没有行_不凭空建行(client: TestClient) -> None:
    """库里没有这一行时，改名**不**顺手入册。

    ★ **这条用例故意不装监听链**：装了它，`b.png` 会**真的**多出一行——那是监听器
    该做的事（盘上出现一个没入过册的文件就收进来）。两个机制各答各的问题，混在一起
    就说不清是谁建的这一行。所以这里只看**路由那一半**：改名路由只动盘与画布节点，
    **不建行**。

    ⚠️ 它的牙口只管"有人往改名路由里塞了入册"这一种红法。监听侧那一半的同一格
    （旧路径没有行就不改任何行）在 `AssetHandlers.handle_rename` 自己的用例里。
    """
    (_workspace(client) / "a.png").write_bytes(PNG_BYTES)
    assert _vault(client).get_by_path("a.png") is None

    response = client.post(RENAME_URL, json={"path": "a.png", "new_name": "b.png"})

    assert response.status_code == 201
    assert _vault(client).get_by_path("b.png") is None
    assert all(row.get("path") != "b.png" for row in _asset_rows(client))


def test_rename_目标路径已有别人的行_只警告不回退(
    client: TestClient, listener: _Listener
) -> None:
    """唯一约束那一格（按 id 重绑撞 UNIQUE → warn → return）。

    造法：`b.png` 入过册、然后直接从盘上抹掉——行还留着（本仓库没有"盘上没了就
    自动清行"的机制）。此时落点只看盘上有没有同名文件，`b.png` 那个位置是空的
    ⇒ 改名的落点就是 `b.png`，与那条残留行撞路径。

    撞路径时改名本身**仍然成功返回**（盘上改名已经发生），行留在旧路径上；本仓
    `_read_index` 对"路径重复"是**加载时拒绝**，所以监听侧那一格是"写之前挡住 →
    warn → 不回退（也不发 `renamed`）"（`AssetHandlers.handle_rename` 的
    `path-taken` 支）。

    ⚠️ 监听链**在抹盘之后**才起：`b.png` 那一次 unlink 若被监听看见，会给那条残留行
    排一条 5.5 s 的延迟删除——那是另一件事，不该混进来。

    这一格没有事件可等（撞路径的处置就是"不发"），所以等的是**链自己安静下来**：
    先看见那条 `moved` 在飞，再看见闸排空（排空 == 下游 handler 已经跑完）。
    """
    keep = _enroll_png(client, "a.png")
    stale = _enroll_png(client, "b.png")
    (_workspace(client) / "b.png").unlink()
    listener.start()

    response = client.post(RENAME_URL, json={"path": "a.png", "new_name": "b.png"})
    listener.settle()

    assert response.status_code == 201
    assert listener.of_type("renamed") == [], "撞路径那一格不该发 renamed"
    # 两条行都在各自的老路径上：撞路径那一格没写进去（不是"覆盖了别人的行"）。
    assert _vault(client).get_by_path("a.png")["id"] == keep["id"]
    assert _vault(client).get_by_path("b.png")["id"] == stale["id"]
    # 盘上文件确实改名了（存储那一半失败不影响文件系统那一半）。
    assert (_workspace(client) / "b.png").read_bytes() == PNG_BYTES


# ── move：同病同治 ──────────────────────────────────────────────────


def test_move_之后索引重绑到新目录(client: TestClient, listener: _Listener) -> None:
    """搬移保留 dev+inode ⇒ 与改名落进同一个 `onRename` 配对。

    跨目录那条路内核**不给 `moved`**（退化成 `deleted` + `created`，`2b-2` 验证过），
    所以这一格看的是"配对配得上"——配不上就会变成"旧行 5.5 s 后删掉、新路径
    另建一行（id 换人）"，那正是下面两条断言红的样子。
    """
    record = _enroll_png(client, "a.png")
    (_workspace(client) / "sub").mkdir()
    listener.start()

    response = client.post(MOVE_URL, json={"paths": ["a.png"], "target": "sub"})
    listener.wait_for_type("renamed")

    assert response.status_code == 201
    assert _vault(client).get_by_path("a.png") is None
    assert _vault(client).get_by_path("sub/a.png")["id"] == record["id"]
    assert Vault(_workspace(client)).get_by_path("sub/a.png")["id"] == record["id"]


def test_move_中途失败回滚_行一行都不动(client: TestClient, listener: _Listener) -> None:
    """回滚那一格：整轮等于没发生，**行也不该动**。

    这一格问的是"回滚有没有从事件那一路漏出去"：盘上那次搬移与它的反向搬移
    都真发生过，监听侧看得见的是**终态**（文件还在 `a.png`）⇒ 不该有任何行的重绑。

    ⚠️ 等法只能是**安静窗**：这条路上没有可等的判据——内核可能把两次 `os.replace`
    塌成一条，那条事件也可能落进写完成闸的哑格（目标已不存在 ⇒ 条目留着、
    永远不放行）。`QUIET_WINDOW_S` 大于"闸 200 ms + 轮询 50 ms + emitter 延迟"。
    """
    record = _enroll_png(client, "a.png")
    (_workspace(client) / "sub").mkdir()
    listener.start()

    response = client.post(
        MOVE_URL, json={"paths": ["a.png", "ghost.png"], "target": "sub"}
    )
    time.sleep(QUIET_WINDOW_S)

    # 失败码：ENOENT 直接抛出，不是框架异常 ⇒ 500；同一判据在
    # `tests/server/test_file_writes_routes.py` 里也有覆盖。
    assert response.status_code == 500
    assert (_workspace(client) / "a.png").exists()
    assert _vault(client).get_by_path("sub/a.png") is None
    assert _vault(client).get_by_path("a.png")["id"] == record["id"]
