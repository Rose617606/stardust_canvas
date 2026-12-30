"""「生」包两条路由的线上契约：`generation/reconcile`（201）与 `placeholder/cleanup`（204）。

判据的权威出处都在本仓库源码里：

- 模块层两个函数：`canvas.generation_lifecycle` 的 `is_in_flight_generation_node`
  与 `remove_placeholder`——类型闸先于状态闸、`status` 必须是字符串、`data` 不是对象
  一律为假；`null` 边抛 `TypeError`，其余非 dict 边原样留下。
- 状态码与响应形状：`server.routers.generation` 的 `reconcile_generation_route`
  （201）与 `cleanup_placeholder_route`（204），以及
  `canvas.generation_lifecycle` 的 `_reconcile_payload`（五键与键序）。
- 错误体的码与文案：`server.http_errors` 的 `DESTRUCTIVE_SAVE_MESSAGE_BY_WRITER`
  与 `server.routers.generation` 的 `PLACEHOLDER_ID_REQUIRED_MESSAGE`。

两条模块层函数的输入输出格值（什么形状为真、删哪些 id）成对写在各
`parametrize` 列表与断言里：输入与期望并排，读一处即可核对。

`null` 边这一格的口径：`remove_placeholder` 对它抛 `TypeError`（消息见对应用例）；
字符串 / 数字 / 数组元素不抛（JS 里属性读合法，得 `undefined`），原样留在原地。
"""

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from canvas.errors import CanvasDestructiveSaveRejectedError
from canvas.generation_lifecycle import (
    claimed_placeholder_slot_ids,
    is_in_flight_generation_node,
    remove_placeholder,
)
from canvas.service import Canvas
from server.app import create_app
from server.routers.generation import router


@pytest.fixture
def client(tmp_path: Path):
    """真 `create_app`——接线在 `server/app.py`，夹具不自己装。

    Why 不自己搭一个裸 `FastAPI()` + `Canvas()`：那样测不出接线对不对
    （`app.state.canvas_service` 起没起作用），而"接线对不对"是这一层仅有的两件
    该测的事之一。另外种画布要的就是 `server/app.py` 的 `save_canvas` 那条路由。
    """
    app = create_app(tmp_path / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


# ── 画布夹具 ────────────────────────────────────────────────────────


def _node(node_id: str, node_type: str, data: dict | None = None) -> dict:
    node: dict[str, Any] = {"id": node_id, "type": node_type, "positions": {}}
    if data is not None:
        node["data"] = data
    return node


# 五个节点覆盖 `is_in_flight_generation_node` 的**两条闸**（类型先、状态后）：
#   p1: placeholder + generating → 在途
#   p2: placeholder + error      → 不在途（状态不许）
#   p3: image       + pending    → 在途（image 在四种里）
#   txt: text       + generating → 不在途（type 闸在前面）
#   img: image      + 无 status  → 不在途
# 所以 `remaining` 应当是 **2**。
def _generation_canvas() -> dict:
    return {
        "version": 1,
        "mode": "freeform",
        "nodes": [
            _node("p1", "placeholder", {"status": "generating"}),
            _node("p2", "placeholder", {"status": "error"}),
            _node("p3", "image", {"status": "pending"}),
            _node("txt", "text", {"status": "generating"}),
            _node("img", "image"),
        ],
        "edges": [
            {"id": "e-in", "source": "img", "target": "p1", "type": "derivation"},
            {"id": "e-out", "source": "p1", "target": "p3", "type": "derivation"},
            {"id": "e-p2", "source": "img", "target": "p2", "type": "derivation"},
            {"id": "e-unrelated", "source": "img", "target": "txt", "type": "derivation"},
        ],
    }


def _seed(client: TestClient, canvas: dict) -> None:
    """用 `server/app.py` 的 `save_canvas` 路由种画布。

    ⚠️ 这一步**同时**决定了 `reconcile` 的 `loaded`：`Canvas.replace_canvas`
    落盘成功后会把 `_cached` 装上（`self._cached = apply_read_defaults(repaired)`），
    所以种过画布之后缓存里有东西。没种过的那一支见
    `test_reconcile_缓存没装过时_loaded_为假`。

    ⚠️ 整份保存要带回**版本凭证**：`save_canvas` 传 `require_base_version=True`，
    缺凭证一律拒（409）。
    """
    version = client.get("/api/canvas").headers["x-stardust-canvas-version"]
    response = client.post(
        "/api/canvas", json=canvas, headers={"x-stardust-canvas-base-version": version}
    )
    assert response.status_code == 201, response.text


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ══════════════════════════════════════════════════════════════════
# 模块层：is_in_flight_generation_node（判据见该函数 docstring）
# ══════════════════════════════════════════════════════════════════

# 四种在途类型 × 三种在途状态 = 12 格为真。
IN_FLIGHT_TYPES = ("placeholder", "image", "video", "audio")
OTHER_TYPES = ("text", "file", "group", "sticker", "table")
IN_FLIGHT_STATUSES = ("pending", "generating", "loading")


@pytest.mark.parametrize("node_type", IN_FLIGHT_TYPES)
@pytest.mark.parametrize("status", IN_FLIGHT_STATUSES)
def test_在途_四种类型乘三种状态都为真(node_type: str, status: str):
    assert is_in_flight_generation_node({"type": node_type, "data": {"status": status}})


@pytest.mark.parametrize("node_type", OTHER_TYPES)
@pytest.mark.parametrize("status", IN_FLIGHT_STATUSES)
def test_类型闸在状态闸之前_别的类型挂同样的状态也是假(node_type: str, status: str):
    """别的类型挂同样的在途状态也是假——**类型闸先判**，状态再对也不算在途。"""
    assert not is_in_flight_generation_node({"type": node_type, "data": {"status": status}})


@pytest.mark.parametrize(
    "status",
    # 这些状态对**任何**类型都是 false。前三个是"出错了"与"受保护"那两套
    # 状态集里的词——把它们和在途那三个混起来正是这套判据要防的错。
    ("error", "recoverable_error", "status_unknown", "queue_paused", "", "PENDING", "Pending"),
)
def test_不在途的状态一律为假(status: str):
    assert not is_in_flight_generation_node({"type": "placeholder", "data": {"status": status}})


@pytest.mark.parametrize(
    "status",
    # 非字符串的状态一律为假：`{"status":1}`、`{"status":true}`、
    # `{"status":["generating"]}`、`{"status":null}`、缺 `status`。
    [1, True, ["generating"], None],
)
def test_非字符串的_status_为假(status: Any):
    """`status` 的字符串判据：`canvas.generation_lifecycle.is_in_flight_generation_node`
    里那一句 `isinstance(status, str)`。"""
    assert not is_in_flight_generation_node({"type": "placeholder", "data": {"status": status}})


@pytest.mark.parametrize(
    "node",
    # 坏形状的输入清单：每一种都返回假（`data` 缺席 / 不是对象 / 状态不在 `data` 里）。
    [
        None,
        "placeholder",
        0,
        "",
        [],
        {},
        {"data": {"status": "generating"}},  # data 有、type 没有
        {"type": "placeholder", "status": "generating"},  # status 在顶层而不是 data 里
        {"type": "placeholder"},  # data 缺席
        {"type": "placeholder", "data": None},
        {"type": "placeholder", "data": "generating"},
        {"type": "placeholder", "data": ["generating"]},
    ],
)
def test_坏形状的节点一律为假(node: Any):
    assert not is_in_flight_generation_node(node)


# ══════════════════════════════════════════════════════════════════
# 模块层：remove_placeholder（判据见该函数 docstring）
# ══════════════════════════════════════════════════════════════════


def _remove_fixture() -> dict:
    """remove_placeholder 用的画布：四个节点、四条边。"""
    return {
        "version": 1,
        "mode": "workflow",
        "nodes": [
            {"id": "p1", "type": "placeholder", "data": {"status": "generating"}},
            {"id": "img", "type": "image"},
            {"id": "other", "type": "image"},
            {"id": "p2", "type": "placeholder"},
        ],
        "edges": [
            {"id": "e-p1-in", "source": "img", "target": "p1", "type": "derivation"},
            {"id": "e-p1-out", "source": "p1", "target": "other", "type": "derivation"},
            {"id": "e-p2", "source": "p2", "target": "other", "type": "derivation"},
            {"id": "e-unrelated", "source": "img", "target": "other", "type": "derivation"},
        ],
    }


def test_摘占位符_节点与两端边一起走_无关的边留下():
    """摘 p1：节点先走，两端边跟着走，无关的边留下。

    四个结果分别由下面四条断言钉住：剩余节点 `["img","other","p2"]`、
    剩余边 `["e-p2","e-unrelated"]`、被删节点 `["p1"]`、被删边
    `["e-p1-in","e-p1-out"]`。
    """
    canvas = _remove_fixture()

    result = remove_placeholder(canvas, "p1")

    assert [n["id"] for n in result["canvas"]["nodes"]] == ["img", "other", "p2"]
    assert [e["id"] for e in result["canvas"]["edges"]] == ["e-p2", "e-unrelated"]
    assert result["removedNodeIds"] == ["p1"]
    # ⚠️ **两端都算**：e-p1-in 的靶是 p1、e-p1-out 的源是 p1，两条都在清单里。
    # 只认一端会漏掉一半，而第二道闸要的正是这份完整清单。
    assert result["removedEdgeIds"] == ["e-p1-in", "e-p1-out"]


def test_摘另一个占位符_只带走它那条边():
    """摘 p2：只有 `e-p2` 这一条边跟着走。"""
    canvas = _remove_fixture()

    result = remove_placeholder(canvas, "p2")

    assert [n["id"] for n in result["canvas"]["nodes"]] == ["p1", "img", "other"]
    assert [e["id"] for e in result["canvas"]["edges"]] == [
        "e-p1-in",
        "e-p1-out",
        "e-unrelated",
    ]
    assert result["removedNodeIds"] == ["p2"]
    assert result["removedEdgeIds"] == ["e-p2"]


@pytest.mark.parametrize(
    "placeholder_id",
    # 这四个输入**全都**回原引用、空清单。第一格是"节点在、但不是占位符"
    # （类型闸），其余三格是"找不到"。"清理一张真实图片节点"与"清理一个不存在的 id"
    # 是**同一格**——204 的幂等根在这里。
    ("img", "nope", "", None),
)
def test_不是占位符或找不到_回同一份画布且不删任何东西(placeholder_id: Any):
    canvas = _remove_fixture()

    result = remove_placeholder(canvas, placeholder_id)

    assert result["canvas"] is canvas, "这一格回的是**原引用**，不是拷贝"
    assert result["removedNodeIds"] == []
    assert result["removedEdgeIds"] == []
    assert [n["id"] for n in canvas["nodes"]] == ["p1", "img", "other", "p2"]
    assert len(canvas["edges"]) == 4


def test_大小写敏感_P1_找不到():
    """id 是**精确相等**比的：大写 `P1` 找不到 → 原引用 + 空清单。"""
    canvas = _remove_fixture()

    result = remove_placeholder(canvas, "P1")

    assert result["canvas"] is canvas
    assert result["removedNodeIds"] == []


def test_边表掺_null_抛_TYPEERROR():
    """`null` 边让清理抛 `TypeError`，消息与 JS 的属性读报错一致。

    `canvas.generation_lifecycle._edge_touches_placeholder` 对 `edge is None`
    直接抛 `TypeError: Cannot read properties of null (reading 'source')`。
    `null` 上的属性读**当场抛**，整个 `remove_placeholder` 抛出去，这一次清理
    **一个字节都不落盘**（出网 500）。断言钉的就是这一句消息。

    ⚠️ **这一格在本仓库经 HTTP 走不到**：

    | 路径 | 当前行为 |
    |---|---|
    | `POST api/canvas` 送一份带 `null` 边的画布 | **409** `CANVAS_INVALID_SAVE_REJECTED`（结构闸先挡）、**不落盘** |
    | 盘上直接放一份带 `null` 边的画布 → 再打清理路由 | 读面判它**读不出来**（"canvas file cannot be read as a canvas" → 隔离区），清理回 204、盘一个字节没动 |

    所以本用例钉的是**服务层语义**（`remove_placeholder` 与
    `_edge_touches_placeholder` 同一条契约），不是"线上会看到 500"。
    照实写：这一格当前**不可观测**；哪天读面或结构闸放宽到放行 `null` 边，它才会露到线上。
    """
    canvas = {
        "version": 1,
        "mode": "workflow",
        "nodes": [{"id": "p1", "type": "placeholder"}, {"id": "x", "type": "image"}],
        "edges": [{"id": "ok", "source": "x", "target": "p1"}, None],
    }

    with pytest.raises(TypeError) as raised:
        remove_placeholder(canvas, "p1")

    assert str(raised.value) == "Cannot read properties of null (reading 'source')"


@pytest.mark.parametrize("bad_edge", ["junk", 5, True, [], {}])
def test_边表掺非_null_的坏元素_两边都不抛(bad_edge: Any):
    """**判据是"JS 的属性读会不会抛"，不是"形状对不对"。**

    `"junk".source` / `(5).source` / `[].source` 在 JS 里都合法，得 `undefined`
    ——于是那个元素与本次无关、原样留在 `remainingEdges` 里。
    只有 `null` / `undefined` 抛（`undefined` 进不了 JSON，所以这一侧只有 `null`）。

    注：空数组 `[]` 在里面——它**不是** `null`，JS 读 `.source` 照样是 `undefined`。
    """
    canvas = {
        "version": 1,
        "mode": "workflow",
        "nodes": [{"id": "p1", "type": "placeholder"}, {"id": "x", "type": "image"}],
        "edges": [
            {"source": "p1", "target": "x"},  # 有端点没 id
            {"id": "ok", "source": "x", "target": "p1"},
            bad_edge,
        ],
    }

    result = remove_placeholder(canvas, "p1")

    assert result["removedNodeIds"] == ["p1"]
    # 第一条：`source === p1` → 命中。它的 `id` 是 `undefined` → Python 的 `None`。
    # ⚠️ 别在这里过滤掉 None——JS 的 `push(undefined)` 也会把这一项放进清单。
    assert result["removedEdgeIds"] == [None, "ok"]
    assert result["canvas"]["edges"] == [bad_edge]


# ══════════════════════════════════════════════════════════════════
# HTTP：POST /api/canvas/generation/reconcile —— 201
# ══════════════════════════════════════════════════════════════════

# 状态码由路由自身固定：`server.routers.generation` 的 `reconcile_generation_route`
# 带 `status_code=status.HTTP_201_CREATED` → **201**；相邻的
# `cleanup_placeholder_route` 带 `status_code=status.HTTP_204_NO_CONTENT` → **204**。
# 两条相邻路由状态码不同，位置接近完全不能推广。
RECONCILE_STATUS = 201

# 响应体的五个键与键序来自 `canvas.generation_lifecycle` 的 `_reconcile_payload`：
#
#   {"ok": True, "terminalized": ..., "loaded": ..., "remaining": ..., "updatedNodeIds": ...}
#
# `loaded: false` 的早退支固定回 `terminalized: 0` / `updatedNodeIds: []`。`loaded: true`
# 时服务方法会真回收无主占位卡（`canvas.generation_sweep` 的
# `plan_orphan_placeholder_sweep` 四道闸：形状、本进程未认领、所有权快照未认领、
# 年龄超过 `RUNTIME_PLACEHOLDER_ORPHAN_GRACE_MS` 的宽限窗）并返回**实际**
# `terminalized` / `updatedNodeIds`——五键形状不变，干净画布上的值与早退支相同。
# 判不了年龄（无 `createdAt`/入边 time）的卡不动，见
# `test_reconcile_不终结任何节点_也不改任何数据` 的夹具。
RECONCILE_KEYS = ("ok", "terminalized", "loaded", "remaining", "updatedNodeIds")


def test_reconcile_回_201(client: TestClient):
    _seed(client, _generation_canvas())

    assert client.post("/api/canvas/generation/reconcile").status_code == RECONCILE_STATUS


def test_reconcile_响应体的五个键和值固定(client: TestClient):
    _seed(client, _generation_canvas())

    body = client.post("/api/canvas/generation/reconcile").json()

    assert tuple(body) == RECONCILE_KEYS, (
        "键名与**次序**都照 return 字面量——客户端可能按这个形状做断言"
    )
    assert body["ok"] is True
    assert body["loaded"] is True  # 种画布那一步把缓存装上了
    # 五个节点里只有 p1（placeholder+generating）与 p3（image+pending）在途。
    assert body["remaining"] == 2


def test_reconcile_缓存没装过时_loaded_为假(client: TestClient):
    """★ `loaded` 判的是"**进程内缓存**里有没有这份画布"，不是"盘上有没有"。

    `canvas.generation_lifecycle` 的 `_cached_canvas_snapshot` 读的是
    `Canvas` 的 `_cached` 字段（`_cached_canvas` 的 docstring 写明"**不读盘**"）。
    所以没种过画布时 `loaded: false`。这个字段的名字就是它的语义：
    "我这边还没加载过，数不出来"。
    """
    body = client.post("/api/canvas/generation/reconcile").json()

    assert body["loaded"] is False
    assert body["remaining"] == 0


def test_reconcile_不终结任何节点_也不改任何数据(client: TestClient, tmp_path: Path):
    """★ `loaded: false` 的早退支固定回 `terminalized: 0` 与 `updatedNodeIds: []`；
    `loaded: true` 时会**真的回收**无主占位卡（语义见
    `canvas.generation_lifecycle.reconcile_in_flight_generation_nodes` 的 docstring）。

    本用例的画布（`_generation_canvas`）里 p1 是 `placeholder + generating` 但**没有
    `createdAt`**：判不了年龄 ⇒ 四道闸的第 4 道不过 ⇒ 一个节点都不动。所以在"判不了"
    这一格上钉住的是"纯粹读"语义；真正该被回收的 25 分钟卡见
    `tests/server/test_p486_placeholder_routes_terminal_states.py`。
    """
    _seed(client, _generation_canvas())
    canvas_path = tmp_path / "canvas.json"
    before_digest = _digest(canvas_path)
    before_bytes = canvas_path.read_bytes()

    first = client.post("/api/canvas/generation/reconcile").json()

    assert first["terminalized"] == 0
    assert first["updatedNodeIds"] == []
    # 再调一次：`remaining` 不降（没被终结），文件也一个字节没变。
    second = client.post("/api/canvas/generation/reconcile").json()
    assert second["remaining"] == first["remaining"] == 2
    assert _digest(canvas_path) == before_digest
    assert canvas_path.read_bytes() == before_bytes


def test_reconcile_不读_body_坏_JSON_也照常_201(client: TestClient):
    """★ 这条路由**没有**请求体参数——`server.routers.generation` 的
    `reconcile_generation_route` 只收 `Request`。所以它连 DTO 都没有，body 里是什么
    都不影响。

    Why 要测：别"顺手"给它加一个 body 解析——那会引入一条**当前实现不存在的 400 通路**，
    一个带坏 JSON 的请求现在是 201、在加了 body 解析的版本里会变成 400。
    """
    response = client.post(
        "/api/canvas/generation/reconcile",
        content=b"{not json",
        headers={"content-type": "application/json"},
    )

    assert response.status_code == RECONCILE_STATUS
    assert tuple(response.json()) == RECONCILE_KEYS


def test_reconcile_认识挂在本包路由之前的服务实例(client: TestClient):
    """接线检查：本路由取的是 `request.app.state.canvas_service`。

    若它在自己内部另建一个 `Canvas`，这条会红——新实例的缓存是空的，
    `loaded` 会回 `false`，而种画布的那次保存明明跑在**同一个** app 上。
    """
    _seed(client, _generation_canvas())

    assert client.post("/api/canvas/generation/reconcile").json()["loaded"] is True


# ══════════════════════════════════════════════════════════════════
# HTTP：POST /api/canvas/placeholder/cleanup —— 204，无响应体
# ══════════════════════════════════════════════════════════════════

# 状态码由路由自身固定：`server.routers.generation` 的 `cleanup_placeholder_route`
# 带 `status_code=status.HTTP_204_NO_CONTENT`，且 `response_model=None`——成功时
# **没有响应体**，语义幂等。
CLEANUP_STATUS = 204


def test_cleanup_回_204(client: TestClient):
    _seed(client, _generation_canvas())

    response = client.post(
        "/api/canvas/placeholder/cleanup", json={"placeholderId": "p1"}
    )

    assert response.status_code == CLEANUP_STATUS


def test_cleanup_没有响应体_不是空对象(client: TestClient):
    """★ 204 的成功响应**没有响应体**——别习惯性回 `{}`。

    `cleanup_placeholder_route` 的成功分支 `return None`（`response_model=None`）；
    `canvas.generation_lifecycle.cleanup_placeholder` 也没有返回值。

    回 `{}` 会在线上多出两个字节的 body，而那是一条**客户端不该去读**的通道
    （读了就会有人开始依赖它）。
    """
    _seed(client, _generation_canvas())

    response = client.post(
        "/api/canvas/placeholder/cleanup", json={"placeholderId": "p1"}
    )

    assert response.content == b""
    assert response.text == ""


def test_cleanup_删掉占位符与它两端的边(client: TestClient, tmp_path: Path):
    """落盘之后权威文件里：p1 没了、e-in 与 e-out 也没了，其余原样。"""
    _seed(client, _generation_canvas())

    assert (
        client.post(
            "/api/canvas/placeholder/cleanup", json={"placeholderId": "p1"}
        ).status_code
        == CLEANUP_STATUS
    )

    saved = json.loads((tmp_path / "canvas.json").read_text(encoding="utf-8"))
    assert [n["id"] for n in saved["nodes"]] == ["p2", "p3", "txt", "img"]
    assert [e["id"] for e in saved["edges"]] == ["e-p2", "e-unrelated"]


def test_cleanup_对不存在的_id_是_204_且权威文件一个字节都不动(
    client: TestClient, tmp_path: Path
):
    """★ 幂等，而且**不是**靠"删个空集"实现的——服务层在 `removedNodeIds` 为空时**早退**，
    连落盘都不进（`canvas.generation_lifecycle.cleanup_placeholder` 的
    `if not outcome["removedNodeIds"]: return`）。

    这条用例钉的正是那个早退：文件**一个字节都没变**。若哪天有人把早退去掉、
    改成"总是落盘"，文件内容可能仍旧一样，但**哈希会变**（落盘会走一次裁剪 + 原子替换），
    所以这一格能看出来。
    """
    _seed(client, _generation_canvas())
    canvas_path = tmp_path / "canvas.json"
    before_digest = _digest(canvas_path)

    response = client.post(
        "/api/canvas/placeholder/cleanup", json={"placeholderId": "nope"}
    )

    assert response.status_code == CLEANUP_STATUS
    assert response.content == b""
    assert _digest(canvas_path) == before_digest


def test_cleanup_对非占位符节点是_204_且不动文件(client: TestClient, tmp_path: Path):
    """`remove_placeholder` 的**类型闸**（`target.get("type") != PLACEHOLDER_NODE_TYPE`，
    见 `canvas.generation_lifecycle`）。

    清理一张真实图片节点与清理一个不存在的 id 是**同一格**——都回 204、
    什么都不做。别给它加"不是占位符就报错"：那是当前实现没有的路径。
    """
    _seed(client, _generation_canvas())
    canvas_path = tmp_path / "canvas.json"
    before_digest = _digest(canvas_path)

    response = client.post("/api/canvas/placeholder/cleanup", json={"placeholderId": "img"})

    assert response.status_code == CLEANUP_STATUS
    assert _digest(canvas_path) == before_digest


def test_cleanup_同一个_id_清理两次_第二次仍是_204(client: TestClient, tmp_path: Path):
    """★ 契约是幂等 204：第一次删掉，第二次落进"找不到"那一格。"""
    _seed(client, _generation_canvas())

    first = client.post("/api/canvas/placeholder/cleanup", json={"placeholderId": "p1"})
    second = client.post("/api/canvas/placeholder/cleanup", json={"placeholderId": "p1"})

    assert first.status_code == second.status_code == CLEANUP_STATUS
    assert second.content == b""
    saved = json.loads((tmp_path / "canvas.json").read_text(encoding="utf-8"))
    assert [n["id"] for n in saved["nodes"]] == ["p2", "p3", "txt", "img"]


def test_cleanup_落盘意图逐字段固定(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    """★ 意图的五个字段一个都不能漂——第二道闸正是靠它放行的。

    判据在 `canvas.generation_lifecycle._placeholder_cleanup_intent`：五键为
    `operationId` / `reason` / `removedNodeIds` / `removedEdgeIds` / `allowHighBlast`，
    经 `Canvas.replace_canvas` 的 `system_mutation_intent` 参数落盘。

    ⚠️ `removedEdgeIds` 在**落盘意图里恒在**（哪怕空表），而**广播里**空表不发送——
    **两处不一样**，别顺手统一。本仓库没有事件总线，所以只钉落盘那一半。
    """
    _seed(client, _generation_canvas())
    captured: dict[str, Any] = {}
    original = Canvas.replace_canvas

    async def spy(self: Canvas, **kwargs: Any) -> Any:
        captured.update(kwargs)
        return await original(self, **kwargs)

    monkeypatch.setattr(Canvas, "replace_canvas", spy)

    client.post("/api/canvas/placeholder/cleanup", json={"placeholderId": "p1"})

    intent = captured["system_mutation_intent"]
    assert intent["reason"] == "placeholder-cleanup"
    assert intent["removedNodeIds"] == ["p1"]
    assert intent["removedEdgeIds"] == ["e-in", "e-out"]
    assert intent["allowHighBlast"] is True
    assert isinstance(intent["operationId"], str) and intent["operationId"]
    # Why 内部写者：`source="internal"` 是服务端自己发起的写；走 renderer 会把
    # `sanitize_server_owner_data` 那套"以磁盘为准"的合并套到我们刚写的字段上。
    assert captured["source"] == "internal"


def test_cleanup_第二道闸拒绝时_用的是内部写者那句话(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """★ `writer="internal_writer"` 不是可有可无的一个参数——**它换掉一整句话**。

    同一个 `CanvasDestructiveSaveRejectedError`，两条写者路径的 `message`
    **不是同一句**（`server.http_errors` 的 `DESTRUCTIVE_SAVE_MESSAGE_BY_WRITER`）：

    - `"controller"`（`POST api/canvas` 全量保存）：
      *"画布保存被拒绝：图元素在未获授权的删除操作下"
      消失。"*
    - `"internal_writer"`（服务端自己发起的改动）：
      *"画布变更被拦截：删除证明不完整。"*

    本仓库的 `cleanup` 走 `replace_canvas(source="internal")`，`error_response` 按
    `writer="internal_writer"` 取**后者**。传错就拿到控制器那句，客户端再也分不出
    "这次清理被拒"与"全量保存被拒"（它们连码都一样，`CANVAS_DESTRUCTIVE_SAVE_REJECTED`）。

    这一格今天不可达（见 `cleanup_placeholder_route` 的 docstring 里那三条推理），
    所以只能这样把异常**逼出来**测——判据本身是合约，不是推理。
    """
    _seed(client, _generation_canvas())
    original = Canvas.replace_canvas

    async def refuse(self: Canvas, **kwargs: Any) -> Any:
        raise CanvasDestructiveSaveRejectedError(
            current_count=5,
            incoming_count=4,
            missing_node_ids=["p1"],
            missing_edge_ids=["e-in"],
            reason="missing_deletion_evidence",
        )

    monkeypatch.setattr(Canvas, "replace_canvas", refuse)

    response = client.post("/api/canvas/placeholder/cleanup", json={"placeholderId": "p1"})

    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "CANVAS_DESTRUCTIVE_SAVE_REJECTED"
    assert body["message"] == (
        "画布变更被拦截：删除证明不完整。"
    )
    # 内部写者那句是**唯一**的差别；另外几个键两条路一样。
    assert body["reason"] == "missing_deletion_evidence"
    assert body["currentNodeCount"] == 5
    assert body["incomingNodeCount"] == 4
    _ = original  # 保留引用，免得将来有人以为这里没备份原始函数


def test_cleanup_认领记录先清掉_即使这次什么都没删(client: TestClient):
    """★ 顺序是契约：`canvas.generation_lifecycle.cleanup_placeholder` 的**第一句**
    就是 `claimed_placeholder_slot_ids(service).discard(placeholder_id)`，而**早退在后面**
    （`if not outcome["removedNodeIds"]: return`）。

    所以清一个**不存在**的 id 也会把认领记录清掉。若把两条顺序调过来，
    这一格就会留下一条永远清不掉的认领——而认领记录按约定要挡住该槽位的原地填充
    （`claimed_placeholder_slot_ids` 的模块注释登记了 add / has 的语义；本仓库目前
    没有这两个挂点）。
    """
    _seed(client, _generation_canvas())
    service = client.app.state.canvas_service
    claimed_placeholder_slot_ids(service).add("ghost")

    # "ghost" 不在画布上 → 走早退那一支。
    response = client.post(
        "/api/canvas/placeholder/cleanup", json={"placeholderId": "ghost"}
    )

    assert response.status_code == CLEANUP_STATUS
    assert "ghost" not in claimed_placeholder_slot_ids(service)


def test_cleanup_清掉的是本服务工作区的认领记录(client: TestClient):
    """认领记录是**每 workspace 一份**的（挂在 `Canvas` 实例上）。"""
    _seed(client, _generation_canvas())
    service = client.app.state.canvas_service
    slots = claimed_placeholder_slot_ids(service)
    slots.add("p1")

    client.post("/api/canvas/placeholder/cleanup", json={"placeholderId": "p1"})

    assert "p1" not in slots


# ── cleanup 的入参闸（`_extract_placeholder_id`，`src/server/routers/generation.py`）──


@pytest.mark.parametrize(
    "payload",
    # 判据两条，各管一半：必须是字符串（数字 / 布尔 / 对象 / 数组 / null 都拒）、
    # 不能是空串。
    [
        {},  # 键缺席
        {"placeholderId": ""},  # 空串 → 拒
        {"placeholderId": None},  # null 不是字符串 → 拒
        {"placeholderId": 42},
        {"placeholderId": True},
        {"placeholderId": []},
        {"placeholderId": {}},
        {"placeholderId": ["p1"]},
    ],
)
def test_cleanup_placeholderId_不合契约回_400(client: TestClient, payload: Any):
    """入参不合契约一律 **400**（不是 404、不是 422）。判据在
    `src/server/routers/generation.py` 的 `_extract_placeholder_id`：`placeholderId`
    必须是非空字符串；错误体是 `INVALID_REQUEST` + `PLACEHOLDER_ID_REQUIRED_MESSAGE`。

    ⚠️ **`null` 也算拒**：`None` 不是 `str`——所以 `{"placeholderId": null}` 与键缺席
    落到同一种结果（400）。
    """
    _seed(client, _generation_canvas())

    response = client.post("/api/canvas/placeholder/cleanup", json=payload)

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "placeholderId must be a non-empty string",
    }


def test_cleanup_body_不是对象也回_400(client: TestClient):
    """非对象 body（`[]` / `"x"` / `42`）→ `_extract_placeholder_id` 直接回 400。"""
    _seed(client, _generation_canvas())

    response = client.post("/api/canvas/placeholder/cleanup", json=["p1"])

    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_REQUEST"


def test_cleanup_三个空格是合法入参(client: TestClient, tmp_path: Path):
    """★ 判的是**长度**不是"去空白后非空"。

    `_extract_placeholder_id` 只拒 `""`（`placeholder_id == ""`）——所以 `"   "`
    （三个空格）**放行**，走到服务层，在 `remove_placeholder` 那里找不到 → 204 + 不动文件。

    ⚠️ 别顺手加 `.strip()`：那会挡掉一个当前实现接受的入参，而且是**静默地**挡
    （客户端拿到 400，不是"没这个占位符"）。
    """
    _seed(client, _generation_canvas())
    canvas_path = tmp_path / "canvas.json"
    before_digest = _digest(canvas_path)

    response = client.post("/api/canvas/placeholder/cleanup", json={"placeholderId": "   "})

    assert response.status_code == CLEANUP_STATUS
    assert _digest(canvas_path) == before_digest


def test_cleanup_空_body_回_400(client: TestClient):
    """零长度 body → `{}`（`server.routers.generation` 的 `_parse_json_body` 对空
    body 的特判）→ 缺 `placeholderId` → 400。"""
    _seed(client, _generation_canvas())

    response = client.post("/api/canvas/placeholder/cleanup", content=b"")

    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_REQUEST"


@pytest.mark.parametrize("raw", [b"{not json", b"\xff\xfe", b"[[[["])
def test_cleanup_非法_JSON_回_400(client: TestClient, raw: bytes):
    """解析层自己会抛——内容从来没到过任何一道闸。

    400，且码是 `INVALID_JSON`（与 `server/app.py` 各条写路由同形；码常量见
    `server.routers.generation` 的 `INVALID_JSON_CODE`）。
    """
    _seed(client, _generation_canvas())

    response = client.post(
        "/api/canvas/placeholder/cleanup",
        content=raw,
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_JSON"


def test_cleanup_超限_body_回_413(client: TestClient):
    """16MB 上限（`src/canvas/constants.py` 的 `MAX_REQUEST_BODY_BYTES`）——超了就一个
    字节都不该读进来。

    ⚠️ 这一格在**真实接线**下由 `create_app` 的中间件先拦（`server/app.py` 的
    `_declared_body_size_exceeds_limit`，按 `content-length` 判），所以本路由自己的
    `_read_body_within_limit` 逐块累计是**第二道**。两层都在，是因为分块传输可以不带
    `content-length`——那时只有本路由这一层拦得住。
    """
    _seed(client, _generation_canvas())

    response = client.post(
        "/api/canvas/placeholder/cleanup",
        content=b"x" * (17 * 1024 * 1024),
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 413
    assert response.json()["code"] == "PAYLOAD_TOO_LARGE"
