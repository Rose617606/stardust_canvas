"""六条带 DTO 的路由**接上**未知字段闸。

判据本体在 `server/dto_whitelist.py`、它的用例在 `tests/server/test_dto_gate.py`。
这一层只钉**接线本身**——把模块挂到路由上了没有：

| 钉什么 | 为什么 |
|---|---|
| 六条各一个未知字段 → **400** + `{code, message}` | 这六条的 `@Body()` 是各自 DTO 类，全局 `ValidationPipe` 在它们上面**会真跑**；放行未知字段是分叉 |
| 六条**不加**字段 → 200/201 | 闸不许误伤：一个干净体必须完整走到 `_extract_*` 后面的成功路径 |
| 未知字段与形状错误**同时存在**时发前者 | 校验顺序是先 `whitelist` 再逐个字段校验——这条用例钉的是**调用点在 `_extract_*` 之前** |
| `POST /api/canvas` **不加**字段也照旧放行 | 那一条的 `@Body()` 是 `Object`，闸在它上面不生效；它是**刻意不挂**的，这条用例防"顺手补上" |

⚠️ 出网形状刻意收窄为 `{code, message}`：`message` 是**单条字符串**，不是错误数组
——除这两个键外不再附 `error` / `statusCode`。
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server.app import create_app

CANVAS_URL = "/api/canvas"
GROUP_URL = "/api/canvas/group"
UNGROUP_URL = "/api/canvas/ungroup"
TAGS_URL = "/api/canvas/tags"
TAG_REGISTRY_URL = "/api/canvas/tag-registry"
TAG_ORDER_URL = "/api/canvas/tags/order"

INVALID_REQUEST = "INVALID_REQUEST"

GROUP_MESSAGE = "property foo should not exist"


@pytest.fixture
def gate_client(tmp_path: Path):
    app = create_app(tmp_path / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


def _seed(client: TestClient, canvas: dict) -> None:
    # 整份保存要带回版本凭证（延伸项 #18／#21①）：缺凭证一律拒。
    # 头名字面量写死在这里（线上名字；与 `server/app.py` 的常量同源）。
    version = client.get(CANVAS_URL).headers["x-stardust-canvas-version"]
    assert (
        client.post(
            CANVAS_URL, json=canvas, headers={"x-stardust-canvas-base-version": version}
        ).status_code
        == 201
    )


def _seed_two_nodes(client: TestClient) -> None:
    """两个在 `freeform` 下**有坐标**的散节点——建组要从路由走得到成功那一支。"""
    _seed(
        client,
        {
            "version": 1,
            "mode": "freeform",
            "nodes": [
                {"id": "n1", "type": "image", "positions": {"freeform": {"x": 10, "y": 20}}},
                {"id": "n2", "type": "image", "positions": {"freeform": {"x": 30, "y": 40}}},
            ],
            "edges": [],
        },
    )


def _registry(client: TestClient) -> dict:
    response = client.get(TAG_REGISTRY_URL)
    assert response.status_code == 200
    return response.json()["registry"]


def _tag_ids(registry: dict) -> list[str]:
    return [tag["id"] for tag in registry["tags"]]


def _create_tag(client: TestClient, name: str, revision: int) -> dict:
    response = client.post(TAGS_URL, json={"name": name, "kind": "keyword", "revision": revision})
    assert response.status_code == 201
    return response.json()["tag"]


def _assert_gate_rejected(response) -> None:
    """闸的失败应答：**400**、体恰好两个键，且 message 是单条字符串。"""
    assert response.status_code == 400
    assert response.json() == {"code": INVALID_REQUEST, "message": GROUP_MESSAGE}


# ── POST api/canvas/group（201）────────────────────────────────────


def test_分组路由_未知字段回_400(gate_client: TestClient):
    _seed_two_nodes(gate_client)

    _assert_gate_rejected(
        gate_client.post(GROUP_URL, json={"nodeIds": ["n1", "n2"], "foo": 1})
    )


def test_分组路由_不加字段照旧回_201(gate_client: TestClient):
    _seed_two_nodes(gate_client)

    response = gate_client.post(GROUP_URL, json={"nodeIds": ["n1", "n2"]})

    assert response.status_code == 201
    assert response.json()["groupId"].startswith("group-")


# ── POST api/canvas/ungroup（201）──────────────────────────────────


def test_解组路由_未知字段回_400(gate_client: TestClient):
    _assert_gate_rejected(gate_client.post(UNGROUP_URL, json={"groupId": "g1", "foo": 1}))


def test_解组路由_不加字段照旧回_201(gate_client: TestClient):
    """没这个组也是一次无害的空操作——回 201 + `removed: false`，**不是 404**。"""
    response = gate_client.post(UNGROUP_URL, json={"groupId": "没有这个组"})

    assert response.status_code == 201
    assert response.json()["removed"] is False


# ── POST api/canvas/tags（201）─────────────────────────────────────


def test_建标签路由_未知字段回_400(gate_client: TestClient):
    _assert_gate_rejected(
        gate_client.post(TAGS_URL, json={"name": "第一幕", "kind": "keyword", "revision": 0, "foo": 1})
    )


def test_建标签路由_不加字段照旧回_201(gate_client: TestClient):
    response = gate_client.post(TAGS_URL, json={"name": "第一幕", "kind": "keyword", "revision": 0})

    assert response.status_code == 201
    assert response.json()["tag"]["name"] == "第一幕"


# ── PATCH api/canvas/tags/:id（200）────────────────────────────────


def test_改标签路由_未知字段回_400(gate_client: TestClient):
    tag = _create_tag(gate_client, "第一幕", 0)

    _assert_gate_rejected(
        gate_client.patch(f"{TAGS_URL}/{tag['id']}", json={"name": "第二幕", "revision": 1, "foo": 1})
    )


def test_改标签路由_不加字段照旧回_200(gate_client: TestClient):
    tag = _create_tag(gate_client, "第一幕", 0)

    response = gate_client.patch(f"{TAGS_URL}/{tag['id']}", json={"name": "第二幕", "revision": 1})

    assert response.status_code == 200
    assert response.json()["tag"]["name"] == "第二幕"


# ── PUT api/canvas/tags/order（200）────────────────────────────────


def test_排序路由_未知字段回_400(gate_client: TestClient):
    tag_ids = _tag_ids(_registry(gate_client))

    _assert_gate_rejected(
        gate_client.put(TAG_ORDER_URL, json={"tagIds": tag_ids, "revision": 0, "foo": 1})
    )


def test_排序路由_不加字段照旧回_200(gate_client: TestClient):
    tag_ids = _tag_ids(_registry(gate_client))[::-1]

    response = gate_client.put(TAG_ORDER_URL, json={"tagIds": tag_ids, "revision": 0})

    assert response.status_code == 200
    assert _tag_ids(response.json()["registry"]) == tag_ids


# ── DELETE api/canvas/tags/:id（200）───────────────────────────────


def test_删标签路由_未知字段回_400(gate_client: TestClient):
    tag = _create_tag(gate_client, "第一幕", 0)

    _assert_gate_rejected(
        gate_client.request("DELETE", f"{TAGS_URL}/{tag['id']}", json={"revision": 1, "foo": 1})
    )


def test_删标签路由_不加字段照旧回_200(gate_client: TestClient):
    tag = _create_tag(gate_client, "第一幕", 0)

    response = gate_client.request("DELETE", f"{TAGS_URL}/{tag['id']}", json={"revision": 1})

    assert response.status_code == 200
    assert response.json()["ok"] is True


# ── 次序与"刻意不挂的那一条"────────────────────────────────────────


def test_未知字段比形状错误先说话(gate_client: TestClient):
    """校验顺序是先 `whitelist`、再逐个字段 `performValidations`。

    体里**同时**有一个未知字段和一个形状错误（`nodeIds` 缺失）时，两条错误里
    whitelist 那条排在前面；本边界的应答只发第一条，所以必须发它。
    这条用例钉的是**调用点排在 `_extract_*` 之前**——挪到后面，这条就红了。
    """
    response = gate_client.post(GROUP_URL, json={"foo": 1})

    _assert_gate_rejected(response)


def test_存画布路由刻意没有这道闸(gate_client: TestClient):
    """`POST /api/canvas` 的 `@Body()` 参数类型**是 `Object`**，
    校验闸对 `Object` 不生效 → 这条路由上没有闸。
    所以它收到未知字段**就该放行**。这条用例防的是"顺手补上"——
    补上去就把一条刻意放行的行为改成了分叉。
    """
    # 整份保存要带回版本凭证（延伸项 #18／#21①）：缺凭证一律拒。
    version = gate_client.get(CANVAS_URL).headers["x-stardust-canvas-version"]
    response = gate_client.post(
        CANVAS_URL,
        json={"version": 1, "mode": "freeform", "nodes": [], "edges": [], "foo": 1},
        headers={"x-stardust-canvas-base-version": version},
    )

    assert response.status_code == 201
