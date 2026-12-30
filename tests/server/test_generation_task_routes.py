"""起点的机器接口：`POST /api/canvas/generation-task`（201）。

## 这条路由的由来（**本侧自造的第一条"造卡"路由**）

建卡若只走界面：按一下加号，`commands.addNode` 直接改本地画布再 `persist:flush`——
**那条链没有对应的后端路由**（落盘处只有存储形状校验，不是 DTO）。
本侧画布是"服务端持有权威文件"的形状，没有本地画布可改，
所以本路由是**新造的**。

⇒ 本路由无同类后端路由可参照，三条约定如下：

| 约定 | 出处 |
|---|---|
| 未知字段闸排在形状闸**之前** | 兄弟路由 `src/server/routers/generation.py` 的 `create_generation_task_route`（同一个闸：未知字段先于形状） |
| 错误体必带 `code` | `INVALID_REQUEST_CODE`（兄弟路由同一判据） |
| 成功回 **201** | 本路由自造：取 201 是因为它**造了一个资源**（且与本侧 `POST /api/canvas` 的 201 同款） |

## 期望值从哪来（原则：期望值不许自己编）

| 用例 | 期望值 | 依据 |
|---|---|---|
| 回 201 | 201 | 本路由自造，按"造资源"取 201（见上表） |
| 成功体 `{"nodeId": str}` | 同左 | 本路由自造：调用方只要知道新卡的 id（画布走 `/api/canvas` 拉） |
| 未知字段 → 400 `property x should not exist` | 同左 | `dto_whitelist` 的单一模板（与四条兄弟路由同一个出口） |
| `modelId` 缺 / 空串 / 非字符串 → 400 | `INVALID_REQUEST` | 本路由自造；**非空**这一条另受"能被拾起"那道闸的硬要求驱动（`src/canvas/group_execution.py` 的 `is_reexecutable_generation_node`） |
| `nodeType` 不在四种里 → 400 | `INVALID_REQUEST` | 同上：造一张拾不起来的卡等于没做成 |
| 落盘后 `data.model_id` 还在 | 同左 | ★★ 本测试文件的验收，判据见 `tests/canvas/test_generation_task_card.py` 头号用例；本文件再走**整条 HTTP 链**验一遍 |
| `backend` / `prompt` 可选、可落盘 | `data.backend` / `data.prompt` | 两格都是**读侧已有**的键：`src/canvas/constants.py` 的写盘裁剪键表（`_load_asset_projected_key_table`）里就有它们（`prompt` / `backend`），读侧 `src/canvas/group_execution.py` 的 `CanvasGroupExecutor.dispatch_node` 读 prompt、并把 `data.backend` 当三级定夺的第一级。本路由把"写侧也能带上它们"这一头接通 |
| `backend` 空串 / 全空白 → 400 | `backend must be a non-empty string` | 空串在链上是假值（`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.dispatch_node` 的真值判）⇒ 静默落回兜底 backend；**非空这一条是本路由自有约定**（与 `modelId` 同一判据） |

## 夹具只走 `create_app` 一条路

与 `test_execute_group_routes.py` 同一个理由：本文件**不再 `include_router`**，
否则"`create_app` 一行都不注册也全绿"。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from server.app import create_app


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    app = create_app(tmp_path / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


def _seed(client: TestClient, canvas: dict[str, Any]) -> None:
    """用 app.py 那条真路由种画布（同一判据：`test_execute_group_routes.py`）。

    ⚠️ 整份保存要带回**版本凭证**（本侧扩展，#18／#21①）：缺凭证一律拒（409）。
    """
    version = client.get("/api/canvas").headers["x-stardust-canvas-version"]
    response = client.post(
        "/api/canvas", json=canvas, headers={"x-stardust-canvas-base-version": version}
    )
    assert response.status_code == 201, response.text


def _empty_canvas(mode: str = "workflow") -> dict[str, Any]:
    return {"version": 1, "mode": mode, "nodes": [], "edges": []}


def _disk(tmp_path: Path) -> dict[str, Any]:
    """★ **从盘上读回来**——绕开 HTTP 响应，也绕开服务的内存缓存。"""
    return json.loads((tmp_path / "canvas.json").read_text(encoding="utf-8"))


# ── 201 与响应体 ─────────────────────────────────────────────────────


def test_建卡回_201_且带_nodeId(client: TestClient) -> None:
    _seed(client, _empty_canvas())
    response = client.post(
        "/api/canvas/generation-task", json={"nodeType": "image", "modelId": "m1"}
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == {"nodeId"}
    assert isinstance(body["nodeId"], str) and body["nodeId"]


def test_走完整条_HTTP_链落盘之后_model_id_还在(
    client: TestClient, tmp_path: Path
) -> None:
    """★★ **本测试文件的验收，走的是调用方真会走的那条路**（HTTP → 服务 → 落盘 → 读盘）。

    HTTP 响应只说明"服务收下了"；盘上的字节才说明**裁剪表放它过去了**。
    """
    _seed(client, _empty_canvas())
    response = client.post(
        "/api/canvas/generation-task", json={"nodeType": "image", "modelId": "wf-42"}
    )
    assert response.status_code == 201, response.text
    node_id = response.json()["nodeId"]

    disk = _disk(tmp_path)
    node = next(node for node in disk["nodes"] if node["id"] == node_id)
    assert node["data"]["model_id"] == "wf-42"
    assert "assetId" not in node
    assert node["isEmpty"] is True


def test_建出来的卡过得了那道闸(client: TestClient, tmp_path: Path) -> None:
    """★ 用**真函数**验（不是自己写一套判据），而且验的是**盘上那份**。"""
    from canvas.group_execution import is_reexecutable_generation_node

    _seed(client, _empty_canvas())
    response = client.post(
        "/api/canvas/generation-task", json={"nodeType": "video", "modelId": "wf-7"}
    )
    node_id = response.json()["nodeId"]
    disk = _disk(tmp_path)
    node = next(node for node in disk["nodes"] if node["id"] == node_id)
    assert is_reexecutable_generation_node(node) is True


def test_建完卡之后画布上那张卡在_mode_里有了位置(
    client: TestClient, tmp_path: Path
) -> None:
    """位置跟着**画布自己的 mode** 走（`mode` 决定位置表里的键）。"""
    _seed(client, _empty_canvas(mode="freeform"))
    response = client.post(
        "/api/canvas/generation-task",
        json={"nodeType": "image", "modelId": "m1", "position": {"x": 5, "y": 6}},
    )
    node_id = response.json()["nodeId"]
    disk = _disk(tmp_path)
    node = next(node for node in disk["nodes"] if node["id"] == node_id)
    assert node["positions"] == {"freeform": {"x": 5, "y": 6}}


def test_重发一次是第二张卡(client: TestClient, tmp_path: Path) -> None:
    """**没有幂等键**，这是有意的：每按一次加号就是一张新卡（每次生成新的 id）。
    同一 id 只在"服务端算重了 id"时才幂等（`add_node` 遇到已存在的 id 不追加，
    仍返回原卡）。
    """
    _seed(client, _empty_canvas())
    first = client.post(
        "/api/canvas/generation-task", json={"nodeType": "image", "modelId": "m1"}
    ).json()["nodeId"]
    second = client.post(
        "/api/canvas/generation-task", json={"nodeType": "image", "modelId": "m1"}
    ).json()["nodeId"]
    assert first != second
    assert len(_disk(tmp_path)["nodes"]) == 2


# ── 未知字段闸（排在形状闸之前）───────────────────────────────────────


def test_未知字段被拒(client: TestClient) -> None:
    _seed(client, _empty_canvas())
    response = client.post(
        "/api/canvas/generation-task",
        json={"nodeType": "image", "modelId": "m1", "size": {"width": 1, "height": 1}},
    )
    assert response.status_code == 400, response.text
    body = response.json()
    assert body["code"] == "INVALID_REQUEST"
    assert body["message"] == "property size should not exist"


def test_未知字段闸排在形状闸之前(client: TestClient) -> None:
    """同一个请求里"形状也坏 + 有未知字段" ⇒ 报的是**未知字段**（未知字段闸先跑）。

    这一条钉的是**两条闸的次序**，不是某一条的判据——把次序调过来它就红。
    """
    _seed(client, _empty_canvas())
    response = client.post(
        "/api/canvas/generation-task",
        json={"nodeType": "没这个类型", "modelId": "", "extra": 1},
    )
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "property extra should not exist"


def test_不是_JSON_对象就拒(client: TestClient) -> None:
    _seed(client, _empty_canvas())
    response = client.post("/api/canvas/generation-task", content=b"[1,2]",
                           headers={"content-type": "application/json"})
    assert response.status_code == 400, response.text
    assert response.json()["code"] == "INVALID_REQUEST"


# ── 形状闸：modelId 三条边界 + nodeType ───────────────────────────────


@pytest.mark.parametrize(
    "payload",
    [
        {"nodeType": "image"},                      # 缺字段
        {"nodeType": "image", "modelId": ""},       # 空串
        {"nodeType": "image", "modelId": "   "},    # 全空白（空白串一律拒）
        {"nodeType": "image", "modelId": 5},        # 非字符串
        {"nodeType": "image", "modelId": None},     # null
        {"nodeType": "image", "modelId": ["m1"]},   # 数组
    ],
)
def test_model_id_不合法就明确拒绝(client: TestClient, payload: dict[str, Any]) -> None:
    """三条边界（缺 / 空串 / 非字符串）＋ 全空白与 null —— **且错误体带码**。

    Why 必须非空：`is_reexecutable_generation_node` 的最后一行就是
    `isinstance(model_id, str) and model_id != ""`——空串造出来的是一张
    **永远拾不起来的卡**，那正是本路由要消灭的东西。
    """
    _seed(client, _empty_canvas())
    response = client.post("/api/canvas/generation-task", json=payload)
    assert response.status_code == 400, response.text
    body = response.json()
    assert body["code"] == "INVALID_REQUEST"
    assert "modelId" in body["message"]


@pytest.mark.parametrize("node_type", ["placeholder", "table", "group", "sticker", "file", ""])
def test_类型不在四种里就拒(client: TestClient, node_type: str) -> None:
    _seed(client, _empty_canvas())
    response = client.post(
        "/api/canvas/generation-task",
        json={"nodeType": node_type, "modelId": "m1"},
    )
    assert response.status_code == 400, response.text
    assert response.json()["code"] == "INVALID_REQUEST"


@pytest.mark.parametrize(
    "position",
    [{"x": 1}, {"x": 1, "y": "2"}, {"x": None, "y": 1}, {"x": True, "y": 1}, "左上", []],
)
def test_位置给了就必须是有限的两个数(client: TestClient, position: Any) -> None:
    """位置**不给**是放行的（走 {100,100} 兜底）；**给了**就得是 `x`/`y` 两个有限数。

    判据用 `position_canonical.is_finite_canvas_position`——与写侧同一判据，
    免得"路由放行、写侧静默丢掉"（那条路的结果是卡落在原点，且**一句日志都没有**）。

    ⚠️ `{"x": true}` 那一格是**真的会撞上**的：Python 里 `True` 是 `1`，
    用 `isinstance(v, (int, float))` 判会当场放行；JS 的 `Number.isFinite(true)`
    为假（见那个函数的：它不做隐式转换）。写侧用的是同一判据，所以两边同拒。
    """
    _seed(client, _empty_canvas())
    response = client.post(
        "/api/canvas/generation-task",
        json={"nodeType": "image", "modelId": "m1", "position": position},
    )
    assert response.status_code == 400, response.text
    assert response.json()["code"] == "INVALID_REQUEST"


def test_位置里有非有限数也拒(client: TestClient) -> None:
    """`Infinity` / `NaN` 必须被拒——**这一格只能发原始字节**，`json=` 打不出来。

    Why 单独一条：`json.dumps` 拒绝 `inf`/`nan`（`allow_nan=False` 之外它其实会写出
    `Infinity`，但 `httpx` 的编码器直接抛），所以这条走 `content=` 手写 JSON 文本。
    而 `json.loads` **认** `Infinity` / `NaN`（非标准扩展）⇒ 这个体真能进到闸面前。

    拒的理由是硬的：写侧 `canonicalize` 对非有限数走"**整条丢掉**"
    （`is_finite_canvas_position` 为假 → `continue`），于是卡落在原点、
    **一句日志都没有**——调用方以为自己指定了位置。
    """
    _seed(client, _empty_canvas())
    for literal in ("Infinity", "-Infinity", "NaN"):
        response = client.post(
            "/api/canvas/generation-task",
            content=(
                '{"nodeType":"image","modelId":"m1",'
                f'"position":{{"x":{literal},"y":1}}}}'
            ).encode("utf-8"),
            headers={"content-type": "application/json"},
        )
        assert response.status_code == 400, (literal, response.text)
        assert response.json()["code"] == "INVALID_REQUEST"


def test_位置不给是放行的(client: TestClient, tmp_path: Path) -> None:
    _seed(client, _empty_canvas())
    response = client.post(
        "/api/canvas/generation-task", json={"nodeType": "image", "modelId": "m1"}
    )
    assert response.status_code == 201, response.text
    node_id = response.json()["nodeId"]
    node = next(n for n in _disk(tmp_path)["nodes"] if n["id"] == node_id)
    assert node["positions"]["workflow"] == {"x": 100, "y": 100}


def test_四种类型都建得出来(client: TestClient, tmp_path: Path) -> None:
    _seed(client, _empty_canvas())
    for node_type in ("image", "video", "audio", "text"):
        response = client.post(
            "/api/canvas/generation-task",
            json={"nodeType": node_type, "modelId": f"m-{node_type}"},
        )
        assert response.status_code == 201, (node_type, response.text)
    disk = _disk(tmp_path)
    assert sorted(node["type"] for node in disk["nodes"]) == [
        "audio",
        "image",
        "text",
        "video",
    ]


# ── `backend` / `prompt` 两格 ─────────────────────────────────────────


def test_带_backend_与_prompt_的卡_落盘后两个键都在(
    client: TestClient, tmp_path: Path
) -> None:
    """★ 这两格是**卡把参数交给解析链**的唯一通路（这条口由本侧自定）。

    - `data.backend`：backend 三级定夺的第一级（`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.dispatch_node`）；
    - `data.prompt`：`dispatch_node` 读提示词的那一格（非字符串按空串读）。

    判据仍是**盘上的字节**（与头号用例同一判据）：HTTP 201 只说明服务收下了。
    """
    _seed(client, _empty_canvas())
    response = client.post(
        "/api/canvas/generation-task",
        json={
            "nodeType": "video",
            "modelId": "h3_t2v",
            "backend": "comfyui",
            "prompt": "屋顶追逐，实拍质感",
        },
    )
    assert response.status_code == 201, response.text
    node_id = response.json()["nodeId"]
    node = next(node for node in _disk(tmp_path)["nodes"] if node["id"] == node_id)
    assert node["data"]["backend"] == "comfyui"
    assert node["data"]["prompt"] == "屋顶追逐，实拍质感"


def test_不给_backend_与_prompt_照样建得出来(
    client: TestClient, tmp_path: Path
) -> None:
    """两格都是**可选**：菜单那条路今天只发 `nodeType`/`modelId`，别把它打红。"""
    _seed(client, _empty_canvas())
    response = client.post(
        "/api/canvas/generation-task", json={"nodeType": "video", "modelId": "h3_t2v"}
    )
    assert response.status_code == 201, response.text
    node_id = response.json()["nodeId"]
    node = next(node for node in _disk(tmp_path)["nodes"] if node["id"] == node_id)
    assert "backend" not in node["data"]
    assert "prompt" not in node["data"]


@pytest.mark.parametrize("backend", ["", "   ", 5, ["comfyui"], True])
def test_backend_不合契约_回_400(client: TestClient, backend: Any) -> None:
    """空串/全空白在链上是**假值**（`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.dispatch_node` 的 JS 真值判）
    ⇒ 会静默落回兜底 backend。入口就拒，客户端才知道自己写错了。
    """
    _seed(client, _empty_canvas())
    response = client.post(
        "/api/canvas/generation-task",
        json={"nodeType": "video", "modelId": "h3_t2v", "backend": backend},
    )
    assert response.status_code == 400, response.text
    body = response.json()
    assert body["code"] == "INVALID_REQUEST"
    assert body["message"] == "backend must be a non-empty string"


@pytest.mark.parametrize("prompt", [5, ["p"], True, {"text": "x"}])
def test_prompt_不是字符串_回_400(client: TestClient, prompt: Any) -> None:
    """`dispatch_node` 对非字符串按**空串**读（`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.dispatch_node`）——
    不拦就是一次静默的"提示词没进去"。
    """
    _seed(client, _empty_canvas())
    response = client.post(
        "/api/canvas/generation-task",
        json={"nodeType": "video", "modelId": "h3_t2v", "prompt": prompt},
    )
    assert response.status_code == 400, response.text
    body = response.json()
    assert body["code"] == "INVALID_REQUEST"
    assert body["message"] == "prompt must be a string"


# ── "没做成"的守门：造完必须真在盘上 ─────────────────────────────────


def test_服务层说建好了盘上就一定有(client: TestClient, tmp_path: Path) -> None:
    """201 回来了，盘上就**一定**有那张卡——这是调用方拿 `nodeId` 回去找的前提。"""
    _seed(client, _empty_canvas())
    response = client.post(
        "/api/canvas/generation-task", json={"nodeType": "image", "modelId": "m1"}
    )
    assert response.status_code == 201, response.text
    node_id = response.json()["nodeId"]
    assert any(node["id"] == node_id for node in _disk(tmp_path)["nodes"])


def test_写完却找不到那张卡时回_500_不回_201(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """**"没做成"的定义**：写完之后盘上找不到这张卡 ⇒ 500，不是 201。

    写侧的漏斗里任何一跳把节点丢掉，调用方拿到的 `nodeId` 就是个死引用——前端会
    拿着它去挑节点、挑不到就静默。所以服务层**写完回读**，找不到就抛。

    这一条用**哨兵**（把 `add_node` 换成"什么都不加"）让那个分支真的跑一遍：
    不换的话它只是一段永远不执行的防御代码，而"永远不执行"与"写错了"在测试上
    长得一模一样（这套写法在 `test_dto_gate_wiring_four.py` 里已用过）。
    """
    _seed(client, _empty_canvas())

    def _drop(canvas: dict[str, Any], node: dict[str, Any]) -> dict[str, Any]:
        return canvas  # 模拟"写漏斗把节点丢了"

    monkeypatch.setattr("canvas.service.add_node", _drop)
    response = client.post(
        "/api/canvas/generation-task", json={"nodeType": "image", "modelId": "m1"}
    )
    assert response.status_code == 500, response.text
    # 500 走 `error_response` 的兜底映射，码是 `INTERNAL_ERROR`（见那条路由的 docstring：
    # 要专属码就得动 app.py 那张表，而它的行号被一条机械闸钉着）。
    assert response.json()["code"] == "INTERNAL_ERROR"
    # 报错归报错，盘上**不许**多出节点：那次写盘是"没加成"的，画布就该是空的。
    assert _disk(tmp_path)["nodes"] == []
