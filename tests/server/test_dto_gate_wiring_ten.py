"""另外十条带 DTO 的路由**接上**未知字段闸。

判据本体在 `server/dto_whitelist.py`，它的用例在 `tests/server/test_dto_gate.py`。
这一层只钉**接线本身**，以及**嵌套那几条真的透到了 HTTP 层**：

| 钉什么 | 为什么 |
|---|---|
| 十条各一个未知字段 → **400** | 这十条的请求体各自绑定 DTO 类，闸在它们上面生效 |
| 十条**不加**字段 → 200/201 | 闸不许误伤：干净体必须走到成功路径 |
| 嵌套 **7 条**各一条 | `position` / `edits[]` 那一层由 `dto_whitelist` 递归；**消息带父路径前缀**，接线要是把它吞了，这一层就断了 |
| `table-node.columns[]` 再补一条 | 数组嵌套的路径是 `columns.0.…`——与对象嵌套不同一条拼法 |

顶层那句的消息模板是 `property {键} should not exist`（`{键}` 是未知字段名）。

⚠️ 错误应答的形状是 `{"code": ..., "message": ...}`：`message` 是**单条字符串**，
且带 `code`。
"""

import hashlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server.app import create_app

NODES_DETAIL_URL = "/api/canvas/nodes/detail"
NODES_DELETE_URL = "/api/canvas/nodes/delete"
FOCUS_URL = "/api/canvas/focus"
TEXT_NODE_URL = "/api/canvas/text-node"
APPLY_EDITS_URL = "/api/canvas/text-node/apply-edits"
REVERT_EDITS_URL = "/api/canvas/text-node/revert-edits"
TABLE_NODE_URL = "/api/canvas/table-node"
MEDIA_NODE_URL = "/api/canvas/media-node"
FILE_NODE_URL = "/api/canvas/file-node"
ADD_NODE_URL = "/api/canvas/add-node"

INVALID_REQUEST = "INVALID_REQUEST"

# 顶层未知字段那句——十条相同：干净体加一个多余键 `foo`，就回这一条。
TOP_LEVEL_MESSAGE = "property foo should not exist"


@pytest.fixture
def gate_client(tmp_path: Path):
    app = create_app(tmp_path / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


def _assert_gate_rejected(response, expected_message: str) -> None:
    """闸的失败应答：**400**、体恰好两个键，且 `message` 是那一句。"""
    assert response.status_code == 400
    assert response.json() == {"code": INVALID_REQUEST, "message": expected_message}


def _seed_text(client: TestClient, content: str) -> dict:
    response = client.post(TEXT_NODE_URL, json={"content": content, "name": "笔记"})
    assert response.status_code == 201
    return response.json()


def _stub_asset_route(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, method: str, payload: dict
) -> None:
    """把那条服务方法换成一个假实现——只为让"干净体"走得到成功那一支。

    Why 要 stub：`media-node` / `file-node` / `add-node` 的成功路径要求资产**入过库**
    （空工作区回 404 `ASSET_NOT_TRACKED` / `ASSET_NOT_FOUND`）。这一层问的是
    "闸放不放行"，不是"vault 通不通"——所以直接把服务方法换掉，别在这里重造
    一套 vault。
    """

    async def fake(*args: object, **kwargs: object) -> dict:
        return payload

    monkeypatch.setattr(client.app.state.canvas_service, method, fake)  # type: ignore[attr-defined]


# ── 1. add-node（嵌套：position）───────────────────────────────────


def test_加节点路由_未知字段回_400(gate_client: TestClient):
    _assert_gate_rejected(
        gate_client.post(ADD_NODE_URL, json={"assetId": "asset-1", "foo": 1}),
        TOP_LEVEL_MESSAGE,
    )


def test_加节点路由_不加字段照旧回_201(gate_client: TestClient, monkeypatch: pytest.MonkeyPatch):
    _stub_asset_route(gate_client, monkeypatch, "create_add_node", {"ok": True, "nodeId": "n-new"})

    response = gate_client.post(ADD_NODE_URL, json={"assetId": "asset-1"})

    assert response.status_code == 201


def test_加节点路由_嵌套的未知字段回_400(gate_client: TestClient):
    _assert_gate_rejected(
        gate_client.post(
            ADD_NODE_URL, json={"assetId": "asset-1", "position": {"x": 1, "y": 2, "z": 3}}
        ),
        "position.property z should not exist",
    )


# ── 2. nodes/detail ────────────────────────────────────────────────


def test_节点详情路由_未知字段回_400(gate_client: TestClient):
    _assert_gate_rejected(
        gate_client.post(NODES_DETAIL_URL, json={"nodeIds": ["n1"], "foo": 1}),
        TOP_LEVEL_MESSAGE,
    )


def test_节点详情路由_不加字段照旧回_201(gate_client: TestClient):
    response = gate_client.post(NODES_DETAIL_URL, json={"nodeIds": ["n1"]})

    assert response.status_code == 201
    assert response.json() == {"nodes": [], "missing": ["n1"]}


# ── 3. nodes/delete ────────────────────────────────────────────────


def test_删节点路由_未知字段回_400(gate_client: TestClient):
    _assert_gate_rejected(
        gate_client.post(NODES_DELETE_URL, json={"nodeIds": ["n1"], "foo": 1}),
        TOP_LEVEL_MESSAGE,
    )


def test_删节点路由_不加字段照旧回_201(gate_client: TestClient):
    response = gate_client.post(NODES_DELETE_URL, json={"nodeIds": ["n1"]})

    assert response.status_code == 201


# ── 4. focus ───────────────────────────────────────────────────────


def test_聚焦路由_未知字段回_400(gate_client: TestClient):
    _assert_gate_rejected(
        gate_client.post(FOCUS_URL, json={"nodeIds": ["n1"], "foo": 1}), TOP_LEVEL_MESSAGE
    )


def test_聚焦路由_不加字段照旧回_201(gate_client: TestClient):
    response = gate_client.post(FOCUS_URL, json={"nodeIds": ["n1"]})

    assert response.status_code == 201


# ── 5. text-node（嵌套：position）──────────────────────────────────


def test_文字节点路由_未知字段回_400(gate_client: TestClient):
    _assert_gate_rejected(
        gate_client.post(TEXT_NODE_URL, json={"content": "正文", "foo": 1}), TOP_LEVEL_MESSAGE
    )


def test_文字节点路由_不加字段照旧回_201(gate_client: TestClient):
    response = gate_client.post(TEXT_NODE_URL, json={"content": "正文", "name": "笔记"})

    assert response.status_code == 201
    assert response.json()["nodeId"]


def test_文字节点路由_嵌套的未知字段回_400(gate_client: TestClient):
    _assert_gate_rejected(
        gate_client.post(TEXT_NODE_URL, json={"content": "正文", "position": {"x": 1, "y": 2, "z": 3}}),
        "position.property z should not exist",
    )


# ── 6. apply-edits（嵌套：edits 数组）──────────────────────────────


def test_应用编辑路由_未知字段回_400(gate_client: TestClient):
    _assert_gate_rejected(
        gate_client.post(APPLY_EDITS_URL, json={"nodeId": "n1", "foo": 1}), TOP_LEVEL_MESSAGE
    )


def test_应用编辑路由_不加字段照旧回_201(gate_client: TestClient):
    created = _seed_text(gate_client, "标题\n正文一\n正文二")

    response = gate_client.post(
        APPLY_EDITS_URL,
        json={
            "nodeId": created["nodeId"],
            # `expectedContentHash` 是 **DTO 的必填项**（CAS 令牌）——少了它 400 是
            # 形状闸发的，与这道闸无关。干净体要把它带上，否则这条用例测的就不是闸。
            "expectedContentHash": hashlib.sha256("标题\n正文一\n正文二".encode("utf-8")).hexdigest(),
            "edits": [{"annotationId": "a1", "exact": "正文一", "replacement": "改过"}],
        },
    )

    assert response.status_code == 201
    assert response.json()["status"] == "applied"


def test_应用编辑路由_数组元素里的未知字段回_400(gate_client: TestClient):
    """数组嵌套：路径是 `edits.0.…`——那个下标段是元素在数组里的序号。"""
    _assert_gate_rejected(
        gate_client.post(
            APPLY_EDITS_URL,
            json={
                "nodeId": "n1",
                "edits": [{"annotationId": "a1", "exact": "e", "replacement": "r", "z": 3}],
            },
        ),
        "edits.0.property z should not exist",
    )


# ── 7. revert-edits（嵌套：edits 数组）─────────────────────────────


def test_回溯编辑路由_未知字段回_400(gate_client: TestClient):
    _assert_gate_rejected(
        gate_client.post(REVERT_EDITS_URL, json={"nodeId": "n1", "foo": 1}), TOP_LEVEL_MESSAGE
    )


def test_回溯编辑路由_不加字段照旧回_201(gate_client: TestClient):
    created = _seed_text(gate_client, "标题\n正文一")

    response = gate_client.post(
        REVERT_EDITS_URL,
        json={
            "nodeId": created["nodeId"],
            "edits": [{"annotationId": "x1", "exact": "正文一", "replacement": ""}],
        },
    )

    assert response.status_code == 201
    assert response.json()["status"] == "applied"


def test_回溯编辑路由_数组元素里的未知字段回_400(gate_client: TestClient):
    _assert_gate_rejected(
        gate_client.post(
            REVERT_EDITS_URL,
            json={
                "nodeId": "n1",
                "edits": [{"annotationId": "x1", "exact": "e", "replacement": "", "z": 3}],
            },
        ),
        "edits.0.property z should not exist",
    )


# ── 8. table-node（嵌套：position / columns[] / rows[] / filter）────


def test_表格节点路由_未知字段回_400(gate_client: TestClient):
    _assert_gate_rejected(gate_client.post(TABLE_NODE_URL, json={"foo": 1}), TOP_LEVEL_MESSAGE)


def test_表格节点路由_不加字段照旧回_201(gate_client: TestClient):
    response = gate_client.post(TABLE_NODE_URL, json={})

    assert response.status_code == 201
    assert response.json()["created"] is True


def test_表格节点路由_嵌套的未知字段回_400(gate_client: TestClient):
    _assert_gate_rejected(
        gate_client.post(TABLE_NODE_URL, json={"position": {"x": 1, "y": 2, "z": 3}}),
        "position.property z should not exist",
    )


def test_表格节点路由_数组嵌套的未知字段回_400(gate_client: TestClient):
    """`columns` 是**数组**嵌套：`columns.0.…`——与 `position` 那条拼法不同。"""
    _assert_gate_rejected(
        gate_client.post(TABLE_NODE_URL, json={"columns": [{"title": "甲", "z": 3}]}),
        "columns.0.property z should not exist",
    )


# ── 9. media-node（嵌套：position）─────────────────────────────────


def test_媒体节点路由_未知字段回_400(gate_client: TestClient):
    _assert_gate_rejected(
        gate_client.post(MEDIA_NODE_URL, json={"assetPath": "media/one.png", "foo": 1}),
        TOP_LEVEL_MESSAGE,
    )


def test_媒体节点路由_不加字段照旧回_201(gate_client: TestClient, monkeypatch: pytest.MonkeyPatch):
    _stub_asset_route(
        gate_client,
        monkeypatch,
        "create_media_node",
        {"nodeId": "n-new", "assetId": "asset-1", "assetType": "image", "reused": False},
    )

    response = gate_client.post(MEDIA_NODE_URL, json={"assetPath": "media/one.png"})

    assert response.status_code == 201


def test_媒体节点路由_嵌套的未知字段回_400(gate_client: TestClient):
    _assert_gate_rejected(
        gate_client.post(
            MEDIA_NODE_URL,
            json={"assetPath": "media/one.png", "position": {"x": 1, "y": 2, "z": 3}},
        ),
        "position.property z should not exist",
    )


# ── 10. file-node（嵌套：position）─────────────────────────────────


def test_文件节点路由_未知字段回_400(gate_client: TestClient):
    _assert_gate_rejected(
        gate_client.post(FILE_NODE_URL, json={"assetPath": "docs/report.pdf", "foo": 1}),
        TOP_LEVEL_MESSAGE,
    )


def test_文件节点路由_不加字段照旧回_201(gate_client: TestClient, monkeypatch: pytest.MonkeyPatch):
    _stub_asset_route(
        gate_client,
        monkeypatch,
        "create_file_node",
        {"nodeId": "n-new", "assetId": "asset-1", "assetType": "pdf", "reused": False},
    )

    response = gate_client.post(FILE_NODE_URL, json={"assetPath": "docs/report.pdf"})

    assert response.status_code == 201


def test_文件节点路由_嵌套的未知字段回_400(gate_client: TestClient):
    _assert_gate_rejected(
        gate_client.post(
            FILE_NODE_URL,
            json={"assetPath": "docs/report.pdf", "position": {"x": 1, "y": 2, "z": 3}},
        ),
        "position.property z should not exist",
    )
