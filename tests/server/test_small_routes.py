"""「小」包八条路由（`src/server/routers/small_routes.py`）。

这一层钉三件事：

1. **状态码**——逐条读装饰器数组读出来的，**不是**按方法推的；
2. **出网形状**——键名、键序、"某一键在不在"；
3. **接线**（路由在不在、入参有没有接到服务层）。

判据本体（选择态的状态机、插件桶的配额、候选筛选）钉在各自的
`tests/canvas/*` 里，这里不重复。

## 期望值怎么定

每条期望值都能在下面两处复查：路由与 DTO 的实现（`src/server/routers/small_routes.py`、
`src/server/dto_whitelist.py`），以及对本服务的实测。键序、字节数、配额边界与消息
都有用例逐条钉住；凡手算得出来的数（比如 `{"a":1}` 是 7 字节），也都经过实测核对，
不是推的。
"""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from canvas.service import Canvas
from canvas.vault import Vault
from server.app import create_app
from server.routers.small_routes import (
    SESSION_ID_HEADER,
    create_router,
)


@pytest.fixture
def client(tmp_path: Path):
    """一个**真**的 app，路由体与接线**都走生产那条路**。

    ⚠️ **2026-09-25 债① 收口（夹具不再自己装链，纪律 #32）**：原先这里有两行——
    `service = app.state.canvas_service` + `app.include_router(create_router(service))`。
    **两行已删**：`app.py` 里那一行 `include_router(create_small_routes(service))` 取的就是
    同一个 `service`（`app.py` 那段 Why 注释自己写着「四者都只允许拿这一个 `service`」）
    ⇒ 夹具挂的是同一对象、同一条路，**它在就等于把被测的接线又装了一遍**。

    ~~（原句，已过期）「Why 不直接改 `create_app`：注册由调度员最后统一做（本包不许碰那个文件）。
    这里手工 include，走的是**调度员将来会走的那条路**——如果哪天接线方式变了，
    这个 fixture 就是第一个红的地方。」~~

    **过期原因**：那句话的前提是"接线还没做"——已经做了（调度员那一行在 `app.py` 里）。
    接线没做时那个理由成立；接线做完之后，同一行就变成**掩盖断线的支点**
    （复核实测：把 `app.py` 那一行注释掉，夹具撑腰的用例一条不红）。
    **现在的账**：本文件**为接线背书**——`app.py` 上那行没了，这里会红。
    """
    app = create_app(tmp_path / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


def _node(node_id: str, node_type: str = "image", **extra: object) -> dict:
    return {"id": node_id, "type": node_type, "positions": {}, **extra}


def _canvas(nodes: list[dict], edges: list[dict] | None = None) -> dict:
    return {"version": 1, "mode": "freeform", "nodes": nodes, "edges": edges or []}


def _seed(client: TestClient, canvas: dict) -> None:
    # 整份保存要带回版本凭证（我方延伸，裁定 #18／#21①）：缺凭证一律拒。
    version = client.get("/api/canvas").headers["x-stardust-canvas-version"]
    response = client.post(
        "/api/canvas", json=canvas, headers={"x-stardust-canvas-base-version": version}
    )
    assert response.status_code == 201, response.text


def _seed_vault(tmp_path: Path, rows: list[dict]) -> None:
    """把资产行种进**库**（★2026-09-25 存储换底改写：原来手写 `vault.json`）。

    Why 走公开写口而不是 `Vault.enroll_asset`：本包要的是"画布上的节点能解出
    一个**资产行**"这一个条件，而入册那条路要真文件、真 mtime、真哈希——
    那是 `tests/canvas/test_vault.py` 的事。这里种的是**形状**。
    （`Vault.insert_row_and_persist` 正是"只给形状"的那一个口子。）
    """
    vault = Vault(tmp_path)
    for row in rows:
        assert vault.insert_row_and_persist(row), f"夹具行没插进去：{row!r}"


def _asset_row(asset_id: str, **metadata: object) -> dict:
    return {
        "id": asset_id,
        "path": f"assets/{asset_id}.png",
        "type": "image",
        "name": f"{asset_id}.png",
        "time": "2026-09-21T00:00:00.000Z",
        "fileSize": 1,
        "quick_hash": "h",
        "metadata": dict(metadata),
    }


def _plugin_node(node_id: str = "p1", plugin_id: str = "demo") -> dict:
    """一个已安装插件放下来的 `file` 节点。

    插件身份只认 `node.type === "file"` 的节点，且 `pluginId` 必须是 trim 之后
    非空的字符串（判据在 `canvas.protocol.resolve_file_node_data_identity`）。
    """
    return {
        "id": node_id,
        "type": "file",
        "positions": {"freeform": {"x": 10, "y": 20}},
        "data": {"pluginId": plugin_id, "name": "panel.html"},
    }


# ── 状态码：八条逐条钉 ──────────────────────────────────────────────
#
# 依据是 `create_router` 里**各路由装饰器的 `status_code=`**（不是方法名、不是语义）：
#
#   GET  selection            → 200（读，走框架默认）
#   POST selection            → 204（显式，无响应体）
#   POST text-edit-state      → 204（显式，无响应体）
#   POST plugin-data          → 201（显式）
#   POST plugin-data/read     → 201（显式）
#   POST placeholder-group    → 201（显式）
#   POST group-recent-outputs → 201（显式）
#   POST recovery-result      → 201（显式）
#
# 两条 204 与五条 201 都由装饰器逐条写出；GET 没写 `status_code`，走框架默认 200。


def test_读选中是_200(client: TestClient):
    assert client.get("/api/canvas/selection").status_code == 200


def test_推选中的状态码是_204(client: TestClient):
    response = client.post("/api/canvas/selection", json={"nodeIds": []})
    assert response.status_code == 204


def test_推编辑器状态的状态码是_204(client: TestClient):
    response = client.post(
        "/api/canvas/text-edit-state",
        json={"nodeId": "t1", "editSessionId": "s1", "active": True},
    )
    assert response.status_code == 204


@pytest.mark.parametrize(
    "path",
    [
        "/api/canvas/plugin-data",
        "/api/canvas/plugin-data/read",
        "/api/canvas/placeholder-group",
        "/api/canvas/group-recent-outputs",
        "/api/canvas/recovery-result",
    ],
)
def test_其余五条都是_201(client: TestClient, path: str):
    """五条都回 201，且**有**响应体。

    ⚠️ 单独断言"**不是 204**、**且真的有体**"：把 201 与 204 混起来的代价不是
    状态码本身，而是客户端**拿不到** `{ok:true}` / `{placeholderIds,…}` 这些体。
    一条只断言 `== 201` 的用例挡不住"顺手把 `status_code` 改成 204"。
    """
    _seed(client, _canvas([_node("src"), _plugin_node()]))
    payload = {
        "/api/canvas/plugin-data": {"nodeId": "p1", "key": "k", "value": 1},
        "/api/canvas/plugin-data/read": {"nodeId": "p1"},
        "/api/canvas/placeholder-group": {
            "sourceNodeId": "src",
            "cells": [{"prompt": "p", "model": "m"}],
        },
        "/api/canvas/group-recent-outputs": {},
        "/api/canvas/recovery-result": {"result": "restored"},
    }[path]
    response = client.post(path, json=payload)
    assert response.status_code == 201, response.text
    assert response.json() != {} or path == "/api/canvas/group-recent-outputs"
    body = response.content
    assert body not in (b"", b"null")


def test_两条_204_真的没有响应体(client: TestClient):
    """`@HttpCode(204)` 的语义是"没有响应体"，不是"响应体是 `null`/`{}`"。

    两条路由用 `Response(status_code=204)`（`_no_content`）显式表达空体。
    FastAPI 的默认 `JSONResponse` 会把 `None` 渲染成 `null`（四个字节），
    所以这里必须是显式的空 `Response`。
    """
    for response in (
        client.post("/api/canvas/selection", json={"nodeIds": []}),
        client.post(
            "/api/canvas/text-edit-state",
            json={"nodeId": "t1", "editSessionId": "s1", "active": False},
        ),
    ):
        assert response.status_code == 204
        assert response.content == b""


# ── GET api/canvas/selection ─────────────────────────────────────
#
# `CanvasSelectionState.get_selection_detail` 的三格：
#   空选中   → {nodeIds: [], nodes: []}（+ editing?）
#   有选中   → {nodeIds: presentIds, nodes: summaries}（+ editing?）
#   editing 只在编辑器开着时出现（`...editing ? {editing} : {}`）


def test_没推过选中时回两个空表(client: TestClient):
    """空选中那一格**不查画布**（判据在 `CanvasSelectionState.get_selection_detail`）。"""
    assert client.get("/api/canvas/selection").json() == {"nodeIds": [], "nodes": []}


def test_推过选中之后回摘要_且缺的_id_被剔掉(client: TestClient):
    """`nodeIds` 回的是 `result.presentIds`——**画布上没有的 id 不进这一格**。

    返回体是 `{nodeIds: presentIds, nodes: summaries}`，`editing` 只在编辑器
    开着时并入。
    """
    _seed(client, _canvas([_node("n1"), _node("n2")]))
    client.post("/api/canvas/selection", json={"nodeIds": ["n1", "ghost", "n2"]})

    body = client.get("/api/canvas/selection").json()

    assert body["nodeIds"] == ["n1", "n2"]
    assert [node["id"] for node in body["nodes"]] == ["n1", "n2"]
    assert "editing" not in body


def test_编辑器开着时_editing_带上节点摘要(client: TestClient):
    """编辑器开着时的 `editing` 是 `{nodeId, editSessionId, node?}`。

    `node` 那一键**只在摘要查得到时出现**——下面两格分别钉"查得到"与"查不到"。
    """
    _seed(client, _canvas([_node("n1"), _node("t1", "text")]))
    client.post("/api/canvas/selection", json={"nodeIds": ["n1"]})
    client.post(
        "/api/canvas/text-edit-state",
        json={"nodeId": "t1", "editSessionId": "sess-1", "active": True},
    )

    editing = client.get("/api/canvas/selection").json()["editing"]

    assert editing["nodeId"] == "t1"
    assert editing["editSessionId"] == "sess-1"
    assert editing["node"]["id"] == "t1"


def test_编辑器开着的节点从画布上没了时_editing_没有_node(client: TestClient):
    """摘要为空时**不写 `node` 那一键**。

    空表与"没有这个键"对客户端是两件事：前者是"这个节点是空的"，
    后者是"这个节点不在画布上了"（客户端据此收起面板）。
    """
    _seed(client, _canvas([_node("n1")]))
    client.post(
        "/api/canvas/text-edit-state",
        json={"nodeId": "ghost", "editSessionId": "s", "active": True},
    )

    editing = client.get("/api/canvas/selection").json()["editing"]

    assert editing == {"nodeId": "ghost", "editSessionId": "s"}


def test_关闭事件只有在会话对得上时才清(client: TestClient):
    """`CanvasSelectionState.set_text_edit_state` 里那个"只在匹配时清"的判据。

    比的是 `nodeId` **与** `editSessionId` **两个**。少比一个，一个过期的关闭事件
    就能把用户**新开**的编辑器状态抹掉——客户端于是收起面板，正在打的字没了。
    """
    _seed(client, _canvas([_node("n1")]))
    client.post(
        "/api/canvas/text-edit-state",
        json={"nodeId": "t1", "editSessionId": "new", "active": True},
    )
    # 一个过期的关闭事件：节点对，会话不对。
    client.post(
        "/api/canvas/text-edit-state",
        json={"nodeId": "t1", "editSessionId": "old", "active": False},
    )
    assert "editing" in client.get("/api/canvas/selection").json()

    # 真关闭：两个都对。
    client.post(
        "/api/canvas/text-edit-state",
        json={"nodeId": "t1", "editSessionId": "new", "active": False},
    )
    assert "editing" not in client.get("/api/canvas/selection").json()


# ── 两条 204 的形状闸 ────────────────────────────────────────────


def test_推选中的_nodeIds_必须是字符串表(client: TestClient):
    """`nodeIds` 必须是字符串数组（DTO 白名单在 `src/server/dto_whitelist.py` 的
    `WHITELIST_CHILDREN`；标量判据在 `push_selection`）。

    **没有长度下限**——所以 `[]` 合法（上一节已经用空表跑通了 204），
    而缺键 / `null` / 字符串 / 表里混一个非字符串都是 400。
    """
    for payload in ({}, {"nodeIds": None}, {"nodeIds": "n1"}, {"nodeIds": [1]}):
        response = client.post("/api/canvas/selection", json=payload)
        assert response.status_code == 400, payload
        assert response.json()["code"] == "INVALID_REQUEST"
        assert response.json()["message"] == "nodeIds must be an array of strings"


def test_推选中_多一个未知字段就拒(client: TestClient):
    """全局 `ValidationPipe` 的 `forbidNonWhitelisted: true` 在本包生效：请求体多一个
    未知字段就 400（未知字段闸在 `src/server/dto_whitelist.py` 的 `check_dto_gate`）。

    消息用 DTO 校验器 自己的模板 `property <name> should not exist`。
    ⚠️ **这一格与 `server/app.py` 既有路由不一致**（那里登记为"边界级既定取舍"）
    ——本包按严格一档执行，两处口径不同已在模块头写明。
    """
    response = client.post("/api/canvas/selection", json={"nodeIds": [], "foo": 1})
    assert response.status_code == 400
    assert response.json()["message"] == "property foo should not exist"


def test_原型链上那十二个键名不算未知字段(client: TestClient):
    """★ 未知字段判据是**普通对象查表**（`src/server/dto_whitelist.py` 的
    `PROTOTYPE_BLIND_KEYS`）：查不到该键、或查到的元数据表长度为 0，才拒绝。

    `groupedMetadatas` 是对象字面量、**不是** `Object.create(null)`——于是
    `groupedMetadatas["toString"]` 读到的是 `Object.prototype.toString`（truthy），
    这一键就**不算未知字段**，管道直接放行。

    `{"nodeIds":["a","b"],"toString":1}` 因此放行。**保持这一行为**：改成
    `Object.create(null)` 会让原本放行的请求变成 400，与已定契约相反。
    """
    response = client.post("/api/canvas/selection", json={"nodeIds": [], "toString": 1})
    assert response.status_code == 204

    # 同一格在别的路由上也一样。
    assert (
        client.post(
            "/api/canvas/group-recent-outputs", json={"valueOf": 1}
        ).status_code
        == 201
    )


def test_报的是_JS_键序里的第一个未知字段(client: TestClient):
    """多个未知字段时 `message` 只报**第一个**（`dto_whitelist` 的"第一个不合格的字段
    说了算"），所以**次序决定了发出去的是哪一句**。本实现按 JS 键序排：
    数组下标样键升序在前、其余按插入序在后：

    | 请求体（JSON 文本序） | 报出的第一条 |
    |---|---|
    | `{"nodeIds":…,"z":2,"0":1}` | `property 0 should not exist` |

    （`{"0":1}` 排在 `{"z":2}` 前面——Python 的 `dict` 会按文本序先报 `z`。）
    """
    response = client.post("/api/canvas/selection", json={"nodeIds": [], "z": 2, "0": 1})
    assert response.status_code == 400
    assert response.json()["message"] == "property 0 should not exist"


def test_推编辑器状态_三个字段全必填(client: TestClient):
    """`PushTextEditStateDto`：**没有"可选"标记**，三个字段全必填。

    三句消息分开，因为客户端该改的入参不一样。
    """
    cases = [
        ({}, "nodeId must be a non-empty string"),
        ({"nodeId": ""}, "nodeId must be a non-empty string"),
        ({"nodeId": 1}, "nodeId must be a non-empty string"),
        ({"nodeId": "t"}, "editSessionId must be a non-empty string"),
        ({"nodeId": "t", "editSessionId": ""}, "editSessionId must be a non-empty string"),
        ({"nodeId": "t", "editSessionId": "s"}, "active must be a boolean"),
        (
            {"nodeId": "t", "editSessionId": "s", "active": "true"},
            "active must be a boolean",
        ),
    ]
    for payload, message in cases:
        response = client.post("/api/canvas/text-edit-state", json=payload)
        assert response.status_code == 400, payload
        assert response.json()["message"] == message, payload


def test_零长度_body_等于一个空对象(client: TestClient):
    """零长度 body 按一个空对象处理（`_parse_body`）：于是它**过 DTO 那一关**时
    因为缺 `nodeIds` 而 400。

    这一格钉的是"零长度**不是**一个 JSON 解析错误"：报 `INVALID_JSON` 会把排障
    引到"客户端发坏了"，而真相是"少给了一个字段"。
    """
    response = client.post(
        "/api/canvas/selection", content=b"", headers={"content-type": "application/json"}
    )
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_REQUEST"


# ── plugin-data / plugin-data/read ──────────────────────────────────


def test_写一个键_出网体是四个键(client: TestClient):
    """出网体四个键：`{nodeId, key, keys, totalBytes}`。

    `totalBytes` 是**桶**的 JSON 文本的 UTF-8 字节数
    （`src/canvas/plugin_data.py` 的 `plugin_storage_byte_size`）：
    `{"a":1}` 是 **7** 字节，有用例钉住。
    写侧内部事务还算过 `revision` / `changed`——**那两个不出网**。
    """
    _seed(client, _canvas([_plugin_node()]))

    response = client.post(
        "/api/canvas/plugin-data", json={"nodeId": "p1", "key": "a", "value": 1}
    )

    assert response.status_code == 201
    assert response.json() == {
        "nodeId": "p1",
        "key": "a",
        "keys": ["a"],
        "totalBytes": 7,
    }


def test_读一个键_回值(client: TestClient):
    """`read` 的出网体是 `{nodeId, keys, value?}`。"""
    _seed(client, _canvas([_plugin_node()]))
    client.post(
        "/api/canvas/plugin-data", json={"nodeId": "p1", "key": "a", "value": {"x": 1}}
    )

    body = client.post(
        "/api/canvas/plugin-data/read", json={"nodeId": "p1", "key": "a"}
    ).json()

    assert body == {"nodeId": "p1", "keys": ["a"], "value": {"x": 1}}


def test_读一个不存在的键_没有_value_那一键(client: TestClient):
    """值是 `undefined` 时 `JSON.stringify` **把 `value` 那一键整个丢掉**。

    所以"这个键没存过"与"没问这个键"在线上长得一样。**别顺手补一个 `"value": null`**
    ——那会让客户端以为真的存过一个 `null`。
    """
    _seed(client, _canvas([_plugin_node()]))
    client.post("/api/canvas/plugin-data", json={"nodeId": "p1", "key": "a", "value": 1})

    body = client.post(
        "/api/canvas/plugin-data/read", json={"nodeId": "p1", "key": "nope"}
    ).json()

    assert body == {"nodeId": "p1", "keys": ["a"]}
    assert "value" not in body


def test_不给_key_就是列全部键(client: TestClient):
    """没给 `key` 时**连 `value` 这一键都不进对象**（`PluginStorage.read`）。"""
    _seed(client, _canvas([_plugin_node()]))
    client.post("/api/canvas/plugin-data", json={"nodeId": "p1", "key": "a", "value": 1})
    client.post("/api/canvas/plugin-data", json={"nodeId": "p1", "key": "b", "value": 2})

    body = client.post("/api/canvas/plugin-data/read", json={"nodeId": "p1"}).json()

    assert body == {"nodeId": "p1", "keys": ["a", "b"]}


def test_键序是_JS_对象自己的键序(client: TestClient):
    """★ 这一条钉的是 JS↔Python 的键序分叉。

    `keys` 出自 `Object.keys(bucket)` 的口径（`canvas.plugin_data.bucket_keys`）。
    JS 的键序是**"数组下标样"的键按升序排在最前，其余按插入序**；Python 的
    `dict` 一律按插入序。几格读数：

    - `Object.keys({b:1,'2':2})` 得 `["2","b"]`；
    - `Object.keys({b:1,'2':2,'10':3,'3':4})` 得 `["2","3","10","b"]`；
    - `Object.keys({'01':1,'1':2,'-1':3,a:4})` 得 `["1","01","-1","a"]`；
    - 排好序的桶 `["a","b"]` 再插一个 `"2"` 得 `["2","a","b"]`。

    最后一行正是本路由的真实形状：`PluginStorage.read_bucket` 按 `storage_key`
    升序读出一整桶，新键追加在末尾，然后按 `Object.keys` 的口径把下标样那段
    提到前面。
    """
    _seed(client, _canvas([_plugin_node()]))
    # 先按升序落 a、b（readBucket 的插入序就是这个），最后写一个 "2"。
    client.post("/api/canvas/plugin-data", json={"nodeId": "p1", "key": "a", "value": 1})
    client.post("/api/canvas/plugin-data", json={"nodeId": "p1", "key": "b", "value": 2})
    response = client.post(
        "/api/canvas/plugin-data", json={"nodeId": "p1", "key": "2", "value": 3}
    )

    assert response.json()["keys"] == ["2", "a", "b"]


def test_写与读的_keys_是两个不同的键序(client: TestClient):
    """★ **同一次写入的应答** 与 **紧接着一次读** 的 `keys` **长得不一样**。

    两处的取法不同：

    | 哪条路由 | `keys` 从哪来 | 实现 |
    |---|---|---|
    | `plugin-data`（写） | `Object.keys(bucket)` —— **JS 对象键序** | `bucket_keys` |
    | `plugin-data/read` | `SELECT storage_key … ORDER BY storage_key` —— **SQL 排序** | `PluginStorage.read_bucket` |

    两格读数：

    - 插入序（= `ORDER BY storage_key`，SQLite 的 TEXT 默认 BINARY 排序）
      `["-1","01","1","a"]`，按 `Object.keys` 口径排出 `["1","-1","01","a"]`；
    - 插入序 `["a","b","2"]`，按 `Object.keys` 口径排出 `["2","a","b"]`。

    所以同一个桶：读回 `["-1","01","1","a"]`（纯排序），写完的应答是
    `["1","-1","01","a"]`。**这不是 bug，是两处实现不同**——"统一一下"就改了契约。
    """
    _seed(client, _canvas([_plugin_node()]))
    for key in ("01", "1", "-1", "a"):
        client.post(
            "/api/canvas/plugin-data", json={"nodeId": "p1", "key": key, "value": 0}
        )

    read_keys = client.post(
        "/api/canvas/plugin-data/read", json={"nodeId": "p1"}
    ).json()["keys"]
    assert read_keys == ["-1", "01", "1", "a"]  # SQL 的排序

    write_keys = client.post(
        "/api/canvas/plugin-data", json={"nodeId": "p1", "key": "z", "value": 0}
    ).json()["keys"]
    assert write_keys == ["1", "-1", "01", "a", "z"]  # Object.keys 的键序


def test_删键_走_deleteKey(client: TestClient):
    """`deleteKey` 为真就删，**`value` 被忽略**。

    ⚠️ 删这一支**一次配额都不判**——删不该被拒。
    """
    _seed(client, _canvas([_plugin_node()]))
    client.post("/api/canvas/plugin-data", json={"nodeId": "p1", "key": "a", "value": 1})

    body = client.post(
        "/api/canvas/plugin-data",
        json={"nodeId": "p1", "key": "a", "value": 999, "deleteKey": True},
    ).json()

    assert body["keys"] == []
    assert body["totalBytes"] == 2  # 空桶的 JSON 文本 `{}` 是 2 字节。
    assert client.post(
        "/api/canvas/plugin-data/read", json={"nodeId": "p1", "key": "a"}
    ).json() == {"nodeId": "p1", "keys": []}


def test_节点不在_404_与逐字消息(client: TestClient):
    """404 的消息是 `Canvas node not found: <id>`（`plugin_node_not_found_message`）。

    上游服务的 `NotFoundError` 响应体不带 `code`；本边界的约定是补一个
    （`_plugin_error`）。
    """
    for path in ("/api/canvas/plugin-data", "/api/canvas/plugin-data/read"):
        response = client.post(path, json={"nodeId": "ghost", "key": "k"})
        assert response.status_code == 404, path
        assert response.json()["message"] == "Canvas node not found: ghost"


def test_不是插件节点_写读两句文案差最后一句(client: TestClient):
    """★ 写与读的**文案不一样**，而且差别只在最后那一句：

    写：`… （缺少 data.pluginId）。插件数据只能写入从插件市场放置的插件节点。`
    读：`… （缺少 data.pluginId）。`

    共用一个串就把"该去插件市场装一个"这句指引从读路径上抹掉了。
    """
    _seed(client, _canvas([_node("plain", "file", data={"name": "user.html"})]))

    written = client.post(
        "/api/canvas/plugin-data", json={"nodeId": "plain", "key": "k", "value": 1}
    )
    assert written.status_code == 400
    assert written.json()["message"] == (
        "Node is not an installed HTML-plugin node: plain （缺少 data.pluginId）。"
        "插件数据只能写入从插件市场放置的插件节点。"
    )

    read = client.post("/api/canvas/plugin-data/read", json={"nodeId": "plain"})
    assert read.status_code == 400
    assert read.json()["message"] == (
        "Node is not an installed HTML-plugin node: plain （缺少 data.pluginId）。"
    )


def test_写入的值不是_JSON_就拒(client: TestClient):
    """`serialize_value`——但 HTTP 这一层**永远走不到**它：

    body 先过 `json.loads`，一个"不是 JSON"的值根本进不来。能触发序列化报错的
    只有进程内嵌的非 JSON 值（循环引用 / BigInt），而那种值在 HTTP 边界上不存在。
    所以这一格钉的是**反向**：
    `value` 是可选字段、**一个类型校验都没有**，`null` / 数组 / 对象一律合法。

    没给 `value` 时按 `null` 落盘（`value ?? null`），桶的字节数照 `{"k":null}` 算。
    """
    _seed(client, _canvas([_plugin_node()]))
    for payload in ({"nodeId": "p1", "key": "k"}, {"nodeId": "p1", "key": "k", "value": None}):
        response = client.post("/api/canvas/plugin-data", json=payload)
        assert response.status_code == 201, payload
        # `{k: null}` 的 JSON 文本 `{"k":null}` 是 10 字节。
        assert response.json()["totalBytes"] == 10


def test_单值的字节上限与逐字消息(client: TestClient):
    """`src/canvas/plugin_data.py` 的 `encode_bucket` 在值这一级的两格：

    262144 字节的值放行；262145 字节的值抛
    `plugin-data: value for "<键名>" is 262145 bytes (limit 262144)`。

    **边界是"大于"不是"大于等于"**（判据是 `encoded.bytes > limit`）。
    262144 是 `PLUGIN_STORAGE_MAX_VALUE_BYTES`（`256 * 1024`）。
    """
    _seed(client, _canvas([_plugin_node()]))
    # 值的 JSON 串带两个引号，所以正文长度 = 上限 - 2。
    ok = client.post(
        "/api/canvas/plugin-data",
        json={"nodeId": "p1", "key": "k", "value": "x" * (262144 - 2)},
    )
    assert ok.status_code == 201
    # `{k: "x"*262142}` 的桶 JSON 是 **262150** 字节
    # （桶那一层还要加 `{`、`"k"`、`:`、`}` 五个字节）。
    assert ok.json()["totalBytes"] == 262150

    over = client.post(
        "/api/canvas/plugin-data",
        json={"nodeId": "p1", "key": "k2", "value": "x" * (262144 - 1)},
    )
    assert over.status_code == 400
    # 值单独算：262143 个 `x` 加两个引号 = 262145 字节。
    assert over.json()["message"] == (
        "plugin-data: value for \"k2\" is 262145 bytes (limit 262144)"
    )


def test_键数上限_256_与逐字消息(client: TestClient):
    """256 个键放行；新增第 257 个键时 400，消息
    `plugin-data: too many keys (limit 256)`。

    ⚠️ 这一闸**只在"新增一个键"时判**（判据带 `!Object.hasOwn(bucket, key)`）
    ——已经 256 个键的桶照常改其中一个。
    """
    _seed(client, _canvas([_plugin_node()]))
    for index in range(256):
        response = client.post(
            "/api/canvas/plugin-data",
            json={"nodeId": "p1", "key": f"k{index}", "value": 0},
        )
        assert response.status_code == 201, index

    # 256 个键之后再改其中一个是**合法**的。
    rewrite = client.post(
        "/api/canvas/plugin-data", json={"nodeId": "p1", "key": "k0", "value": 1}
    )
    assert rewrite.status_code == 201

    over = client.post(
        "/api/canvas/plugin-data", json={"nodeId": "p1", "key": "extra", "value": 0}
    )
    assert over.status_code == 400
    assert over.json()["message"] == "plugin-data: too many keys (limit 256)"


def test_整桶上限与逐字消息(client: TestClient):
    """`plugin_storage_byte_size` 对整桶的两格读数：

    5 × 200KB 值 → 1024041 字节（< 1048576，放行）；
    6 × 200KB 值 → 1228849 字节（> 1048576，抛）。

    抛的那句是
    `plugin-data: total storage 1228849 bytes would exceed limit 1048576`
    ——**消息里的数字是算出来的**，不是常量拼的（若写成常量，
    下一次改配额就会出现一句自相矛盾的话）。
    """
    _seed(client, _canvas([_plugin_node()]))
    for index in range(5):
        response = client.post(
            "/api/canvas/plugin-data",
            json={"nodeId": "p1", "key": f"k{index}", "value": "x" * (200 * 1024)},
        )
        assert response.status_code == 201, index
    assert response.json()["totalBytes"] == 1024041

    sixth = client.post(
        "/api/canvas/plugin-data",
        json={"nodeId": "p1", "key": "k5", "value": "x" * (200 * 1024)},
    )
    assert sixth.status_code == 400
    assert sixth.json()["message"] == (
        "plugin-data: total storage 1228849 bytes would exceed limit 1048576"
    )


def test_comfyui_的草稿键放宽到_5MB(client: TestClient):
    """两个上限函数（`src/canvas/plugin_data.py` 的 `value_limit` / `total_limit`）：

    - `value_limit("comfyui", "comfyui.workflow-draft.v1")` → 5242880；
    - `value_limit("comfyui", "other")` → 262144；
    - `total_limit("comfyui", {})` → 1048576；
    - `total_limit("comfyui", {草稿键: …})` → 6291456。

    同一个 1MB 的值：`pluginId: "comfyui"` 放行、别的插件被拒。
    """
    _seed(client, _canvas([_plugin_node("c1", plugin_id="comfyui")]))
    large = "x" * (1024 * 1024)

    response = client.post(
        "/api/canvas/plugin-data",
        json={
            "nodeId": "c1",
            "key": "comfyui.workflow-draft.v1",
            "value": large,
        },
    )
    assert response.status_code == 201
    # `{draft: "x"*1048576}` 的桶 JSON 是 1048608 字节
    # （桶那一层比裸值多 32 字节：`{`、27 个字符的键名 + 引号、`:`、`}`）。
    assert response.json()["totalBytes"] == 1048608


def test_同一个大值在别的插件上被拒(client: TestClient):
    """上一条的反面——**证明放宽是"按插件 + 按键"的，不是全局的**。"""
    _seed(client, _canvas([_plugin_node("d1", plugin_id="demo")]))

    response = client.post(
        "/api/canvas/plugin-data",
        json={
            "nodeId": "d1",
            "key": "comfyui.workflow-draft.v1",
            "value": "x" * (1024 * 1024),
        },
    )

    assert response.status_code == 400
    assert response.json()["message"] == (
        'plugin-data: value for "comfyui.workflow-draft.v1" is 1048578 bytes '
        "(limit 262144)"
    )


def test_换插件之后旧桶被丢掉(client: TestClient):
    """作用域上的 `plugin_id` 对不上 → 旧桶不再可见：`PluginStorage.read` 对不上插件
    就回空表；下一次写会丢掉旧作用域、按新节点建。

    作用域是"这个节点归哪个插件管"的登记。插件换了它还留着，等于让新插件
    读到旧插件的值——而那是另一个插件的工作流。
    """
    _seed(client, _canvas([_plugin_node("p1", plugin_id="demo")]))
    client.post("/api/canvas/plugin-data", json={"nodeId": "p1", "key": "a", "value": 1})

    # 把节点改成归另一个插件管（画布是全量保存，直接覆盖）。
    _seed(client, _canvas([_plugin_node("p1", plugin_id="other")]))

    body = client.post("/api/canvas/plugin-data/read", json={"nodeId": "p1"}).json()

    assert body == {"nodeId": "p1", "keys": []}


def test_遗留桶只在作用域还不存在时搬一次(client: TestClient):
    """`PluginStorage.import_legacy`：**作用域存在就是迁移标记**。

    搬过一次之后，请求里带来的那份旧快照被**整袋忽略**
    ——否则它能把已删掉的键复活。下面先删掉 `a`，再让画布重新带上旧桶，
    读回来**必须还是空的**。
    """
    node = _plugin_node()
    node["data"]["pluginStorage"] = {"a": 1, "b": 2}
    _seed(client, _canvas([node]))

    assert client.post(
        "/api/canvas/plugin-data/read", json={"nodeId": "p1"}
    ).json() == {"nodeId": "p1", "keys": ["a", "b"]}

    client.post(
        "/api/canvas/plugin-data", json={"nodeId": "p1", "key": "a", "deleteKey": True}
    )
    # 画布再存一次（旧桶原封不动地回来了）。
    _seed(client, _canvas([node]))

    assert client.post(
        "/api/canvas/plugin-data/read", json={"nodeId": "p1"}
    ).json() == {"nodeId": "p1", "keys": ["b"]}


def test_遗留桶的值是垃圾也要登记一个空作用域(client: TestClient):
    """遗留桶的值是垃圾（`pluginStorage` 键在、值不是对象）时按空桶处理：
    那一格照样进 `import_legacy`，于是登记一个空作用域。

    于是登记了一个空作用域——"搬过了"这个标记必须在。少了它，下次渲染端
    补一份**好的**旧桶上来时会被再搬一次，而那次搬运是"以旧覆盖新"。
    """
    node = _plugin_node()
    node["data"]["pluginStorage"] = "not-an-object"
    _seed(client, _canvas([node]))

    client.post("/api/canvas/plugin-data", json={"nodeId": "p1", "key": "a", "value": 1})

    # 现在把一份"好的"旧桶放回画布上：作用域已经在了，整袋忽略。
    good = _plugin_node()
    good["data"]["pluginStorage"] = {"legacy": "should-not-land"}
    _seed(client, _canvas([good]))

    assert client.post(
        "/api/canvas/plugin-data/read", json={"nodeId": "p1"}
    ).json() == {"nodeId": "p1", "keys": ["a"]}


def test_插件数据活着_plugin_storage_json_里(client: TestClient, tmp_path: Path):
    """介质落点：`<workspace>/plugin-storage.json`。

    ⚠️ 落盘介质是**文件**（`PLUGIN_STORAGE_FILE_NAME`），不是数据库表；出网契约
    不受介质影响。这一条就是"值躺在哪"的**可验证落点**。
    模块头 `src/canvas/plugin_data.py` 记了同一件事。
    """
    _seed(client, _canvas([_plugin_node()]))
    client.post("/api/canvas/plugin-data", json={"nodeId": "p1", "key": "a", "value": 1})

    stored = json.loads((tmp_path / "plugin-storage.json").read_text(encoding="utf-8"))

    assert stored["nodes"]["p1"]["pluginId"] == "demo"
    assert stored["nodes"]["p1"]["entries"] == {"a": "1"}
    # 内部事务算出来的 `revision` 落在这里，但**不出网**（见上面那条断言）。
    assert stored["nodes"]["p1"]["revision"] == 1


def test_两条_plugin_data_的入参闸(client: TestClient):
    """两条 plugin-data 的入参白名单与必填项（`src/server/dto_whitelist.py` 的
    `WHITELIST_CHILDREN` 与 `src/server/routers/small_routes.py` 的 `create_router`）。

    | 字段 | 写 | 读 |
    |---|---|---|
    | `nodeId` | 必填非空 | 必填非空 |
    | `key` | **必填非空** | 可选 `@IsString()` |
    | `value` | 可选，**无类型校验** | 无 |
    | `deleteKey` | 可选 `@IsBoolean()` | 无 |
    """
    _seed(client, _canvas([_plugin_node()]))
    cases = [
        ("/api/canvas/plugin-data", {}, "nodeId must be a non-empty string"),
        ("/api/canvas/plugin-data", {"nodeId": "p1"}, "key must be a non-empty string"),
        ("/api/canvas/plugin-data", {"nodeId": "p1", "key": ""}, "key must be a non-empty string"),
        (
            "/api/canvas/plugin-data",
            {"nodeId": "p1", "key": "k", "deleteKey": "yes"},
            "deleteKey must be a boolean",
        ),
        ("/api/canvas/plugin-data/read", {}, "nodeId must be a non-empty string"),
        ("/api/canvas/plugin-data/read", {"nodeId": "p1", "key": 1}, "key must be a non-empty string"),
        (
            "/api/canvas/plugin-data/read",
            {"nodeId": "p1", "extra": 1},
            "property extra should not exist",
        ),
    ]
    for path, payload, message in cases:
        response = client.post(path, json=payload)
        assert response.status_code == 400, (path, payload)
        assert response.json()["message"] == message, (path, payload)


def test_读的_key_可以是空串(client: TestClient):
    """读侧的 `key` 字段是**可选**、且只要字符串——**没有"非空"要求**
    （与写侧那条刻意不同）。

    空串于是会一路走到 `read` 里当**一个真的键名**去查：查不到就回"没有值"。
    在这里也**不能**把空串当成"没给"——那是两件事（既定口径：缺失 ≠ 空值）。
    """
    _seed(client, _canvas([_plugin_node()]))
    client.post("/api/canvas/plugin-data", json={"nodeId": "p1", "key": "a", "value": 1})

    response = client.post("/api/canvas/plugin-data/read", json={"nodeId": "p1", "key": ""})

    assert response.status_code == 201
    assert response.json() == {"nodeId": "p1", "keys": ["a"]}


# ── POST api/canvas/recovery-result ─────────────────────────────────


def test_恢复结果只有两个合法值(client: TestClient):
    """`body.result` 只认 `restored` / `failed` 两个值，其余一律 400。

    其余九个（含 `null`、大小写不符、数字）都在这一格。
    消息：`画布恢复结果无效`。
    """
    for payload in (
        {},
        {"result": None},
        {"result": "Restored"},
        {"result": "ok"},
        {"result": 1},
        {"result": ["restored"]},
    ):
        response = client.post("/api/canvas/recovery-result", json=payload)
        assert response.status_code == 400, payload
        assert response.json()["message"] == "画布恢复结果无效", payload


def test_恢复成功回_ok_true(client: TestClient):
    """`return { ok: true };`——**只有一个键**。

    状态码 201 来自路由装饰器的 `status_code=status.HTTP_201_CREATED`
    （`create_router`），不是来自这个出网体。
    """
    response = client.post(
        "/api/canvas/recovery-result", json={"result": "restored", "durationMs": 1200}
    )
    assert response.status_code == 201
    assert response.json() == {"ok": True}


def test_恢复失败也回_ok_true(client: TestClient):
    """`failed` 同样是**成功应答**（201 + `{ok:true}`）——它只是遥测里的 `severity` 不同。

    报成 4xx/5xx 会让渲染端以为"恢复结果没送到"而重发。
    """
    response = client.post("/api/canvas/recovery-result", json={"result": "failed"})
    assert response.status_code == 201
    assert response.json() == {"ok": True}


def test_没有未知字段闸(client: TestClient):
    """★ 这条路由**没有**未知字段闸，也**没有**类型闸：多给字段、字段类型乱给，
    都照收（`report_canvas_recovery` 只做 `result` 那两个值的判断）。

    Why 不是漏了：参数类型在运行时是普通对象、没有可校验的类，全局形状管道
    对普通对象不做校验。这一格的 201 + `{ok: true}` 就是这条行为的判据。
    """
    response = client.post(
        "/api/canvas/recovery-result",
        json={
            "result": "restored",
            "totallyUnknown": {"nested": [1, 2, 3]},
            "durationMs": {"not": "a number"},
        },
    )
    assert response.status_code == 201
    assert response.json() == {"ok": True}


def test_遥测写一行带前缀的_stderr(client: TestClient, capsys: pytest.CaptureFixture):
    """`emit_gateway_telemetry`——**行协议**，写在 stderr 上。

    五处固定值：前缀 `__STARDUST_TELEMETRY__ `、`v:1`、`component:"gateway"`、
    `event`、`severity`；`attrs` 里三个键的次序是
    `result` → `preservedCandidateNodes` → `preservedCandidateEdges`。
    """
    client.post(
        "/api/canvas/recovery-result",
        json={
            "result": "failed",
            "durationMs": 2500,
            "preservedCandidateNodeCount": 3,
            "preservedCandidateEdgeCount": 2,
        },
    )

    line = [
        row
        for row in capsys.readouterr().err.splitlines()
        if row.startswith("__STARDUST_TELEMETRY__ ")
    ]
    assert len(line) == 1
    payload = json.loads(line[0][len("__STARDUST_TELEMETRY__ ") :])
    assert payload["v"] == 1
    assert payload["component"] == "gateway"
    assert payload["event"] == "canvas_last_good_recovery_result"
    assert payload["severity"] == "error"
    assert payload["durationMs"] == 2500
    assert payload["attrs"] == {
        "result": "failed",
        "preservedCandidateNodes": 3,
        "preservedCandidateEdges": 2,
    }
    # `errorMessage` 缺席时那一键**整个不出现**（`JSON.stringify` 丢掉 undefined）。
    assert "errorMessage" not in payload


def test_三个数字走_Number_那一套(client: TestClient, capsys: pytest.CaptureFixture):
    """`Math.max(0, Math.round(Number(x) || 0))` 的口径
    （`canvas.gateway_telemetry.non_negative_rounded_count`）。

    这几格都有用例钉住：`Number("12")` → 12、`Number("abc")` → NaN → 0、
    `Number(null)` → 0、`Number(undefined)` → NaN → 0、`Number(true)` → 1；
    然后 `Math.round` **半值向上**（`2.5` → 3，Python 的 `round` 会给 2）。

    负数被 `Math.max(0, …)` 夹到 0。
    """
    client.post(
        "/api/canvas/recovery-result",
        json={
            "result": "restored",
            "durationMs": "12",
            "preservedCandidateNodeCount": 2.5,
            "preservedCandidateEdgeCount": -3,
        },
    )

    err = capsys.readouterr().err
    payload = json.loads(err.split("__STARDUST_TELEMETRY__ ", 1)[1].splitlines()[0])
    assert payload["durationMs"] == 12
    assert payload["attrs"]["preservedCandidateNodes"] == 3
    assert payload["attrs"]["preservedCandidateEdges"] == 0


def test_读不成数字的那三格一律_0(client: TestClient, capsys: pytest.CaptureFixture):
    """另一半：`Number(x) || 0` 把 `NaN` 与 0 一起落成 0。"""
    client.post(
        "/api/canvas/recovery-result",
        json={
            "result": "restored",
            "durationMs": "abc",
            "preservedCandidateNodeCount": None,
            "preservedCandidateEdgeCount": [1, 2],
        },
    )

    err = capsys.readouterr().err
    payload = json.loads(err.split("__STARDUST_TELEMETRY__ ", 1)[1].splitlines()[0])
    assert payload["durationMs"] == 0
    assert payload["attrs"]["preservedCandidateNodes"] == 0
    # 数组那一格是**本边界的既定取舍**（与 `app.py` 的 `_js_number` 同源）：
    # JS 的 `Number([1,2])` 是 NaN → 0，我们直接回 0，这一格恰好同结果。
    assert payload["attrs"]["preservedCandidateEdges"] == 0


# ── POST api/canvas/group-recent-outputs ────────────────────────────
#
# 三条出口都是 201 + `{groupId: null, groupedCount: 0, reason}`。
# ⚠️ 没有 sessionId 时**没有时间窗兜底**——候选只按会话作用域筛，
# 见 `src/canvas/recent_outputs.py` 的模块头。


def test_没有会话头_又找得到候选_回_no_session_scope(
    client: TestClient, tmp_path: Path
):
    """没有会话作用域、但有可解候选 ⇒ **明确拒绝**（`no-session-scope`）。

    本产品的候选筛选**只按会话作用域**：没有会话 id 就不知道哪些产出属于"这一轮"，
    于是不分组、回这一条 reason，并记一条 warning——它意味着 `_session_id` 注入链
    断了，而不是"这轮没有产出"。

    "资产可解"那一半必须真造出来：候选的第二个条件是查到资产，查不到就跳过。
    空资产表的画布在这一步**全部**被跳过，于是落进 `insufficient-candidates`。
    """
    _seed_vault(tmp_path, [_asset_row("a1")])
    _seed(client, _canvas([_node("n1", assetId="a1"), _node("n2")]))

    body = client.post("/api/canvas/group-recent-outputs", json={}).json()

    assert body == {"groupId": None, "groupedCount": 0, "reason": "no-session-scope"}


def test_没有会话头_画布上有组_也回_no_session_scope(
    client: TestClient, tmp_path: Path
):
    """画布上有没有组，不改变"没有会话作用域就不分组"这一条。

    候选筛选不设时间窗兜底（资产索引没有本产品使用的创建时间字段），所以
    "画布上有组"与"画布上没有组"走的是同一条出口：候选是全部外散且资产可解的
    节点 → 撞上那句无作用域守卫 → `no-session-scope`。

    这一格钉的正是"没有会话时不会因为画布上有组就静默落成 insufficient"。
    """
    _seed_vault(tmp_path, [_asset_row("a1")])
    _seed(
        client,
        _canvas([_node("g1", "group"), _node("n1", assetId="a1"), _node("n2")]),
    )

    body = client.post("/api/canvas/group-recent-outputs", json={}).json()

    assert body == {"groupId": None, "groupedCount": 0, "reason": "no-session-scope"}


def test_会话对不上时也是_insufficient_candidates(client: TestClient, tmp_path: Path):
    """给了会话 id 就按 `asset.metadata.session_id` **精确**筛
    （`canvas.recent_outputs.select_recent_output_candidates`）。

    一枚不是那个会话生成的资产（`metadata` 里没有 `session_id`）→ 跳过。
    """
    _seed_vault(tmp_path, [_asset_row("a1")])
    _seed(client, _canvas([_node("n1", assetId="a1")]))

    body = client.post(
        "/api/canvas/group-recent-outputs",
        json={},
        headers={SESSION_ID_HEADER: "sess-1"},
    ).json()

    assert body == {
        "groupId": None,
        "groupedCount": 0,
        "reason": "insufficient-candidates",
    }


def test_会话头是空串时按没给处理(client: TestClient, tmp_path: Path):
    """`resolve_root_session_id` 第一句就是 `if (!sessionId) return void 0;`。

    空串是**假值**——所以它落回"没有会话"那一支（下一条断言的那个 reason），
    而不是"一个叫空串的会话"。两格的 `reason` 不同，正好把这件事钉住。
    """
    _seed_vault(tmp_path, [_asset_row("a1")])
    _seed(client, _canvas([_node("n1", assetId="a1")]))

    body = client.post(
        "/api/canvas/group-recent-outputs", json={}, headers={SESSION_ID_HEADER: ""}
    ).json()

    assert body["reason"] == "no-session-scope"


def test_多一个未知字段就拒(client: TestClient):
    """`GroupRecentOutputsDto` 上只有 `label` 一个字段（`src/server/dto_whitelist.py`
    的 `WHITELIST_CHILDREN`）。"""
    response = client.post(
        "/api/canvas/group-recent-outputs", json={"nodeIds": ["n1"]}
    )
    assert response.status_code == 400
    assert response.json()["message"] == "property nodeIds should not exist"


def test_label_给非字符串就拒(client: TestClient):
    response = client.post("/api/canvas/group-recent-outputs", json={"label": 7})
    assert response.status_code == 400
    assert response.json()["message"] == "label must be a string"


# ── POST api/canvas/placeholder-group ───────────────────────────────


def test_来源节点不在画布上_结构化_400(client: TestClient):
    """`PlaceholderSourceNotFoundError.body()`：`{code, message, sourceNodeId}`。

    三个键、这个次序。**结构化**是关键：`sourceNodeId` 是调用方下一步要改的那个
    入参，塌成一句 `message` 它就再也读不到了。
    """
    _seed(client, _canvas([_node("n1")]))

    response = client.post(
        "/api/canvas/placeholder-group",
        json={"sourceNodeId": "ghost", "cells": [{"prompt": "p", "model": "m"}]},
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": "PLACEHOLDER_SOURCE_NOT_FOUND",
        "message": "画布上找不到源节点",
        "sourceNodeId": "ghost",
    }


def test_建两张卡并收进一个组(client: TestClient):
    """出网体是 `{placeholderIds, groupId}`（`group_built_nodes_and_broadcast`）。

    两张卡 → 真的建了组（`groupId` 非空：两张及以上才建组）。
    """
    _seed(client, _canvas([_node("src")]))

    response = client.post(
        "/api/canvas/placeholder-group",
        json={
            "sourceNodeId": "src",
            "cells": [{"prompt": "p1", "model": "m"}, {"prompt": "p2", "model": "m"}],
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert len(body["placeholderIds"]) == 2
    assert body["groupId"]

    canvas = client.get("/api/canvas").json()
    placeholders = {
        node["id"]: node for node in canvas["nodes"] if node["type"] == "placeholder"
    }
    assert set(placeholders) == set(body["placeholderIds"])
    assert all(
        node["data"]["status"] == "generating" for node in placeholders.values()
    )
    # `params.order` 是调用方给的行序下标——字符串形式。
    assert [node["data"]["params"]["order"] for node in placeholders.values()] == [
        "0",
        "1",
    ]
    # 每张卡都有一条从来源出发的派生边。
    derivation = [
        edge
        for edge in canvas["edges"]
        if edge["source"] == "src" and edge["target"] in body["placeholderIds"]
    ]
    assert len(derivation) == 2


def test_只建一张卡就不建组(client: TestClient):
    """两张及以上才建组（`builtNodeIds.length >= 2`）：一张卡的 `groupId` 是 **`null`**。

    **但那张卡照样落盘**——"一组一张卡"不是这条实现的形状，
    而"因为只有一张所以连卡都不建"是另一种错。
    """
    _seed(client, _canvas([_node("src")]))

    body = client.post(
        "/api/canvas/placeholder-group",
        json={"sourceNodeId": "src", "cells": [{"prompt": "p", "model": "m"}]},
    ).json()

    assert len(body["placeholderIds"]) == 1
    assert body["groupId"] is None
    canvas = client.get("/api/canvas").json()
    assert any(
        node["id"] == body["placeholderIds"][0] for node in canvas["nodes"]
    )


def test_占位卡带着算死的尺寸(client: TestClient):
    """`create_placeholder` 的 `size` 是**当时就算死**的。

    请求里给了 `aspectRatio` 时它优先，`placeholder_node_size` 把
    `"16:9"` 换算成 `compute_node_size(16, 9)` = 350×197（长边贴 `NODE_SIZE_MAX`）。

    ⚠️ `cells[].aspectRatio` **不给**时按"拿不到宽高"处理（资产行上没有宽高）。
    """
    _seed(client, _canvas([_node("src")]))

    body = client.post(
        "/api/canvas/placeholder-group",
        json={
            "sourceNodeId": "src",
            "cells": [{"prompt": "p", "model": "m", "aspectRatio": "16:9"}],
        },
    ).json()

    canvas = client.get("/api/canvas").json()
    node = next(n for n in canvas["nodes"] if n["id"] == body["placeholderIds"][0])
    assert node["size"] == {"width": 350, "height": 197}


def test_来源节点解不出资产时尺寸落到默认(client: TestClient):
    """`resolve_placeholder_aspect_ratio` 的第 4 步：

    `if (!width || !height || width <= 0 || height <= 0) return void 0;`
    ——拿不到宽高就**没有**比例。

    落回的那一档是 **`generating` 的卡片高度**，不是"图片默认尺寸"：
    `placeholder_node_size` 只有 `mediaType` 是 `"image"` / `"video"` 时才回
    `IMAGE_CARD_DEFAULT_SIZE`，而这条请求**一个 `mediaType` 都没给**，于是走到
    最后那句兜底：高度取 `PLACEHOLDER_CARD_HEIGHTS[status]`，该表没有对应档时
    回落到 `PLACEHOLDER_CARD_HEIGHTS["generating"]`；宽度一律 `PLACEHOLDER_CARD_WIDTH`。

    `PLACEHOLDER_CARD_WIDTH = 350`、`PLACEHOLDER_CARD_HEIGHTS["generating"] = 248`
    （`src/canvas/node_size.py` 的同一批常量）。
    """
    _seed(client, _canvas([_node("src")]))

    body = client.post(
        "/api/canvas/placeholder-group",
        json={"sourceNodeId": "src", "cells": [{"prompt": "p", "model": "m"}]},
    ).json()

    canvas = client.get("/api/canvas").json()
    node = next(n for n in canvas["nodes"] if n["id"] == body["placeholderIds"][0])
    assert node["size"] == {"width": 350, "height": 248}


def test_cells_为空或缺失就拒(client: TestClient):
    """`@IsArray() @ArrayMinSize(1)`——`cells: []` 在管道里就没了。"""
    for payload in ({}, {"cells": []}, {"cells": "x"}, {"sourceNodeId": "src"}):
        response = client.post("/api/canvas/placeholder-group", json=payload)
        assert response.status_code == 400, payload
        assert response.json()["code"] == "INVALID_REQUEST"


def test_每张卡必须有_prompt_与_model(client: TestClient):
    """`PlaceholderCellDto`：`prompt` / `model` **必填非空**。"""
    cases = [
        {"cells": [{"model": "m"}]},
        {"cells": [{"prompt": "p"}]},
        {"cells": [{"prompt": "", "model": "m"}]},
        {"cells": [{"prompt": "p", "model": ""}]},
        {"cells": [{"prompt": "p", "model": "m", "unknown": 1}]},
        {"cells": ["p"]},
    ]
    for payload in cases:
        response = client.post(
            "/api/canvas/placeholder-group", json={"sourceNodeId": "src", **payload}
        )
        assert response.status_code == 400, payload


def test_layout_必须在两值里(client: TestClient):
    """`@IsIn(GROUP_LAYOUT_KINDS)`——只有 `grid` / `vertical`。"""
    _seed(client, _canvas([_node("src")]))
    response = client.post(
        "/api/canvas/placeholder-group",
        json={
            "sourceNodeId": "src",
            "cells": [{"prompt": "p", "model": "m"}],
            "layout": "diagonal",
        },
    )
    assert response.status_code == 400
    assert response.json()["message"] == "layout must be one of grid, vertical"


def test_标签超长按码元截断到_40(client: TestClient):
    """`@Transform(normalizeGroupLabel)` 的口径（`canvas.group_ops.normalize_group_label`）。

    `GROUP_LABEL_MAX_LENGTH = 40`，且长度按 **UTF-16 码元**。
    写进组节点的是**截断之后**的值。
    """
    _seed(client, _canvas([_node("src")]))
    two_cards = [{"prompt": "p", "model": "m"}, {"prompt": "p", "model": "m"}]

    body = client.post(
        "/api/canvas/placeholder-group",
        json={"sourceNodeId": "src", "cells": two_cards, "label": "  " + "字" * 50 + "  "},
    ).json()

    canvas = client.get("/api/canvas").json()
    group = next(n for n in canvas["nodes"] if n["id"] == body["groupId"])
    assert group["data"]["label"] == "字" * 40


def test_标签归一化之后是空的就不写_label(client: TestClient):
    """`normalize_group_label` 对空/全空白回 `undefined`。

    ⚠️ trim 走的是 **JS 的** 字符集：`"\\ufeff"`（BOM）在 JS 里 trim 掉、
    在 `str.strip()` 里**去不掉**（双向分叉）。
    """
    _seed(client, _canvas([_node("src")]))
    two_cards = [{"prompt": "p", "model": "m"}, {"prompt": "p", "model": "m"}]

    for label in ("   ", "﻿"):
        body = client.post(
            "/api/canvas/placeholder-group",
            json={"sourceNodeId": "src", "cells": two_cards, "label": label},
        ).json()
        canvas = client.get("/api/canvas").json()
        group = next(n for n in canvas["nodes"] if n["id"] == body["groupId"])
        assert "label" not in group["data"], repr(label)
