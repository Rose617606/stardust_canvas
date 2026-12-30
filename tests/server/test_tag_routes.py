"""标签名册四条路由（计划 2D-4a）。

判据全在 `tests/canvas/test_tag_registry.py` / `test_tag_service.py`；这一层只钉
**线上看得见的东西**：

| 钉什么 | 为什么 |
|---|---|
| `POST` 是 **201**，其余三条 **200** | 四条路由都不覆写状态码，按 HTTP 方法的默认值走：POST→201，其余→200 |
| 两条 **409 是结构化**的 | `ConflictError` 的对象体带着 `{code,message,revision}` / `{code,message,tagId}`，**不能走通用错误映射**——那条路只能带一个 message，`revision` 就没了 |
| 缺名册 / 名册坏了是 **500**，两句不同的话 | 两种失败的文案不同——**不是**静默给一份空名册 |
| `PUT tags/order` 不会被 `PATCH tags/:id` 半路截走 | 两条路径都能装下 `order` 这个段，注册顺序与匹配规则会决定谁接走它 |
| 形状错误一律 400 + `INVALID_REQUEST` | 与其余路由同一条边界约定：未知字段被闸拦下 |
"""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from canvas.vault import Vault
from server.app import create_app

TAG_REGISTRY_URL = "/api/canvas/tag-registry"
TAGS_URL = "/api/canvas/tags"
TAG_ORDER_URL = "/api/canvas/tags/order"

INVALID_REQUEST = "INVALID_REQUEST"
REVISION_CONFLICT = "CANVAS_TAG_REVISION_CONFLICT"
DUPLICATE_NAME = "CANVAS_TAG_DUPLICATE_NAME"

PRESET_RED = "color:red"
PRESET_DEEP_PURPLE = "color:deep-purple"

PALETTE_ORDER = [
    "color:blue",
    "color:purple",
    "color:orange",
    "color:deep-purple",
    "color:red",
    "color:green",
    "color:yellow",
]


@pytest.fixture
def tag_client(tmp_path: Path):
    app = create_app(tmp_path / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def tag_workspace(tmp_path: Path) -> Path:
    return tmp_path


def _ids(registry: dict) -> list[str]:
    return [tag["id"] for tag in registry["tags"]]


def _get_registry(client: TestClient) -> dict:
    response = client.get(TAG_REGISTRY_URL)
    assert response.status_code == 200
    return response.json()["registry"]


def _create_tag(client: TestClient, name: str, revision: int, **extra: object):
    return client.post(TAGS_URL, json={"name": name, "kind": "keyword", "revision": revision, **extra})


def _stored_canvas_tags(workspace: Path) -> object:
    """把名册那一块从库里读回来。

    名册住在 `<ws>/.stardust/index.sqlite` 的 `workspace_meta` 表里，这里另起一个
    `Vault` 读回来（同一份库，与 `Canvas` 那条连接各自独立）。
    读回来的就是存进去的那份名册（存的是 `None`，读回来也是 `None`）。
    """
    return Vault(workspace).canvas_tags()


def _write_bad_canvas_tags(workspace: Path, registry: object) -> None:
    """把一份坏名册落进库。

    Why 走公开写口：名册的形状由 `tag_registry.parse_persisted_registry` 判
    （`vault.py` 那一层不校验），所以"坏名册"完全可以从写口进去——这正是
    下面两条用例要的输入。
    """
    Vault(workspace).set_canvas_tags(registry)


# ── GET api/canvas/tag-registry ────────────────────────────────────


def test_读名册回_200_与_registry_一个键(tag_client: TestClient):
    response = tag_client.get(TAG_REGISTRY_URL)

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"registry"}
    assert body["registry"]["version"] == 2
    assert body["registry"]["revision"] == 0
    assert body["registry"]["orderMode"] == "default"
    assert _ids(body["registry"]) == PALETTE_ORDER


def test_读名册会把种子落进_vault_json(tag_client: TestClient, tag_workspace: Path):
    tag_client.get(TAG_REGISTRY_URL)

    stored = _stored_canvas_tags(tag_workspace)
    assert stored["revision"] == 0
    assert _ids(stored) == PALETTE_ORDER


def test_连读两次修订号不动(tag_client: TestClient):
    assert _get_registry(tag_client)["revision"] == 0
    assert _get_registry(tag_client)["revision"] == 0


def test_名册那一键坏了回_500_且说是_corrupted(tag_client: TestClient, tag_workspace: Path):
    _write_bad_canvas_tags(
        tag_workspace, {"version": 99, "revision": 0, "tags": []}
    )

    response = tag_client.get(TAG_REGISTRY_URL)

    assert response.status_code == 500
    body = response.json()
    assert body["code"] == "CANVAS_TAG_REGISTRY_CORRUPTED"
    assert "已损坏" in body["message"]


def test_名册那一键不是对象也回_corrupted(tag_client: TestClient, tag_workspace: Path):
    _write_bad_canvas_tags(tag_workspace, [])

    response = tag_client.get(TAG_REGISTRY_URL)

    assert response.status_code == 500
    assert response.json()["code"] == "CANVAS_TAG_REGISTRY_CORRUPTED"


# ── POST api/canvas/tags（201）─────────────────────────────────────


def test_建标签回_201_与_registry_加_tag_两个键(tag_client: TestClient):
    response = _create_tag(tag_client, "第一幕", 0)

    assert response.status_code == 201
    body = response.json()
    assert set(body) == {"registry", "tag"}
    assert body["tag"]["kind"] == "keyword"
    assert body["tag"]["name"] == "第一幕"
    assert body["tag"]["id"].startswith("keyword:")
    assert body["registry"]["revision"] == 1
    assert body["registry"]["tags"][-1] == body["tag"]


def test_建标签之后读回来还在(tag_client: TestClient):
    created = _create_tag(tag_client, "第一幕", 0).json()["tag"]

    registry = _get_registry(tag_client)

    assert registry["revision"] == 1
    assert registry["tags"][-1] == created


def test_建标签落盘(tag_client: TestClient, tag_workspace: Path):
    _create_tag(tag_client, "第一幕", 0)

    assert _stored_canvas_tags(tag_workspace)["revision"] == 1


def test_建标签_修订号对不上回结构化_409(tag_client: TestClient):
    _create_tag(tag_client, "第一幕", 0)

    response = _create_tag(tag_client, "第二幕", 0)

    assert response.status_code == 409
    body = response.json()
    assert set(body) == {"code", "message", "revision"}
    assert body["code"] == REVISION_CONFLICT
    assert body["revision"] == 1
    assert body["message"] == "画布标签名册已变化，请刷新后重试"


def test_建标签_撞名回结构化_409_带_tagId(tag_client: TestClient):
    created = _create_tag(tag_client, "第一幕", 0).json()["tag"]

    response = _create_tag(tag_client, "第一幕", 1)

    assert response.status_code == 409
    body = response.json()
    assert set(body) == {"code", "message", "tagId"}
    assert body["code"] == DUPLICATE_NAME
    assert body["tagId"] == created["id"]


def test_建标签_撞预置色的回退名也回_409(tag_client: TestClient):
    response = _create_tag(tag_client, "人物", 0)

    assert response.status_code == 409
    assert response.json()["tagId"] == PRESET_RED


def test_建标签_kind_不是_keyword_回_400(tag_client: TestClient):
    response = tag_client.post(
        TAGS_URL, json={"name": "第一幕", "kind": "color", "revision": 0}
    )

    assert response.status_code == 400
    body = response.json()
    assert body["code"] == INVALID_REQUEST
    assert body["message"] == "只能创建关键字标签"


def test_建标签_不给_kind_也回_400(tag_client: TestClient):
    response = tag_client.post(TAGS_URL, json={"name": "第一幕", "revision": 0})

    assert response.status_code == 400
    assert response.json()["message"] == "只能创建关键字标签"


def test_建标签_名字超宽回_400_按宽度不按字数(tag_client: TestClient):
    response = _create_tag(tag_client, "人" * 7, 0)

    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "CANVAS_TAG_NAME_TOO_LONG"
    assert body["message"] == "画布标签名最多包含 12 个字符"


def test_建标签_空名回_400(tag_client: TestClient):
    response = _create_tag(tag_client, "   ", 0)

    assert response.status_code == 400
    assert response.json()["code"] == "CANVAS_TAG_NAME_REQUIRED"


def test_建标签_名字不是字符串回_400(tag_client: TestClient):
    response = tag_client.post(TAGS_URL, json={"name": 7, "kind": "keyword", "revision": 0})

    assert response.status_code == 400
    assert response.json()["code"] == INVALID_REQUEST


def test_建标签_不给_revision_回_400(tag_client: TestClient):
    response = tag_client.post(TAGS_URL, json={"name": "第一幕", "kind": "keyword"})

    assert response.status_code == 400
    assert response.json()["code"] == INVALID_REQUEST


def test_建标签_revision_是负数或小数回_400(tag_client: TestClient):
    for bad in [-1, 1.5]:
        response = tag_client.post(
            TAGS_URL, json={"name": "第一幕", "kind": "keyword", "revision": bad}
        )
        assert response.status_code == 400, bad


def test_建标签_revision_写成_0點0_照收(tag_client: TestClient):
    # `@IsInt()` 是 `Number.isInteger` 的等价物，`0.0` 在 JS 那边就是 `0`。
    response = tag_client.post(
        TAGS_URL, json={"name": "第一幕", "kind": "keyword", "revision": 0.0}
    )

    assert response.status_code == 201


# ── PATCH api/canvas/tags/:id（200）────────────────────────────────


def test_改标签回_200_与_registry_加_tag(tag_client: TestClient):
    created = _create_tag(tag_client, "第一幕", 0).json()["tag"]

    response = tag_client.patch(
        f"{TAGS_URL}/{created['id']}", json={"name": "序幕", "revision": 1}
    )

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"registry", "tag"}
    assert body["tag"]["name"] == "序幕"
    assert body["registry"]["revision"] == 2


def test_改标签_改颜色标签的名字要清掉_i18n_键(tag_client: TestClient):
    response = tag_client.patch(
        f"{TAGS_URL}/{PRESET_RED}", json={"name": "主角", "revision": 0}
    )

    assert response.status_code == 200
    assert set(response.json()["tag"]) == {"id", "kind", "color", "name"}


def test_改标签_只改色时_i18n_键留着(tag_client: TestClient):
    response = tag_client.patch(
        f"{TAGS_URL}/{PRESET_RED}", json={"color": "#0A84FF", "revision": 0}
    )

    assert response.status_code == 200
    assert response.json()["tag"]["legacyNameKey"] == "canvasTags.preset.red"


def test_改标签_不存在的_id_回_404(tag_client: TestClient):
    response = tag_client.patch(
        f"{TAGS_URL}/keyword:nope", json={"name": "序幕", "revision": 0}
    )

    assert response.status_code == 404
    body = response.json()
    assert body["code"] == "CANVAS_TAG_NOT_FOUND"
    assert body["message"] == "画布标签不存在：keyword:nope"


def test_改标签_一个字段都不给回_400(tag_client: TestClient):
    response = tag_client.patch(f"{TAGS_URL}/{PRESET_RED}", json={"revision": 0})

    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "CANVAS_TAG_FIELDS_REQUIRED"
    assert body["message"] == "At least one canvas tag field is required"


def test_改标签_显式的_null_不算没给(tag_client: TestClient):
    # 显式 `null` **不当作"没给"**——`null` 要过 `@IsString()`，过不了就 400。
    # 把它当成"没给"的话，一个只想改色的请求会连带把名字清成空。
    response = tag_client.patch(
        f"{TAGS_URL}/{PRESET_RED}", json={"name": None, "revision": 0}
    )

    assert response.status_code == 400
    body = response.json()
    assert body["code"] == INVALID_REQUEST
    assert body["message"] == "Canvas tag name must be a string"


def test_改标签_颜色不是字符串回_400(tag_client: TestClient):
    response = tag_client.patch(
        f"{TAGS_URL}/{PRESET_RED}", json={"color": 7, "revision": 0}
    )

    assert response.status_code == 400
    assert response.json()["message"] == "Canvas tag color must be a string"


def test_改标签_给关键字标签改色回_400(tag_client: TestClient):
    created = _create_tag(tag_client, "第一幕", 0).json()["tag"]

    response = tag_client.patch(
        f"{TAGS_URL}/{created['id']}", json={"color": "#0A84FF", "revision": 1}
    )

    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "CANVAS_TAG_COLOR_NOT_APPLICABLE"
    assert body["message"] == "关键字标签没有画布颜色"


def test_改标签_颜色不在调色板回_400(tag_client: TestClient):
    response = tag_client.patch(
        f"{TAGS_URL}/{PRESET_RED}", json={"color": "#123456", "revision": 0}
    )

    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "CANVAS_TAG_COLOR_UNSUPPORTED"
    assert body["message"] == "Unsupported canvas tag color"


def test_改标签_修订号对不上回结构化_409(tag_client: TestClient):
    _create_tag(tag_client, "第一幕", 0)

    response = tag_client.patch(
        f"{TAGS_URL}/{PRESET_RED}", json={"name": "主角", "revision": 0}
    )

    assert response.status_code == 409
    body = response.json()
    assert body["code"] == REVISION_CONFLICT
    assert body["revision"] == 1


# ── PUT api/canvas/tags/order（200）────────────────────────────────


def test_排序回_200_与_registry_一个键(tag_client: TestClient):
    ids = _ids(_get_registry(tag_client))[::-1]

    response = tag_client.put(TAG_ORDER_URL, json={"tagIds": ids, "revision": 0})

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"registry"}
    assert _ids(body["registry"]) == ids
    assert body["registry"]["orderMode"] == "custom"
    assert body["registry"]["revision"] == 1


def test_排序不会被_patch_那条_id_路由截走(tag_client: TestClient):
    # `tags/order` 与 `tags/:id` 都能装下这个路径——**注册顺序与匹配规则**
    # 在 FastAPI/Starlette 上会决定谁接走它，这一格单独钉。方法不同是最外层的护栏，
    # 但 `:id` 那条要是先注册且允许 `order`，一个 PUT 会被当成"改 id 为 order 的标签"。
    ids = _ids(_get_registry(tag_client))

    response = tag_client.put(TAG_ORDER_URL, json={"tagIds": ids, "revision": 0})

    assert response.status_code == 200
    assert response.json()["registry"]["orderMode"] == "custom"


def test_排序_顺序不完整回_400(tag_client: TestClient):
    ids = _ids(_get_registry(tag_client))[:-1]

    response = tag_client.put(TAG_ORDER_URL, json={"tagIds": ids, "revision": 0})

    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "CANVAS_TAG_ORDER_INCOMPLETE"
    assert body["message"] == "标签顺序必须恰好包含每个当前标签一次"


def test_排序_空表也回_400(tag_client: TestClient):
    response = tag_client.put(TAG_ORDER_URL, json={"tagIds": [], "revision": 0})

    assert response.status_code == 400
    assert response.json()["code"] == "CANVAS_TAG_ORDER_INCOMPLETE"


def test_排序_tagIds_不是字符串数组回_400(tag_client: TestClient):
    response = tag_client.put(TAG_ORDER_URL, json={"tagIds": [1, 2], "revision": 0})

    assert response.status_code == 400
    assert response.json()["code"] == INVALID_REQUEST


def test_排序_不给_tagIds_回_400(tag_client: TestClient):
    response = tag_client.put(TAG_ORDER_URL, json={"revision": 0})

    assert response.status_code == 400
    assert response.json()["code"] == INVALID_REQUEST


def test_排序_修订号对不上回结构化_409(tag_client: TestClient):
    ids = _ids(_get_registry(tag_client))

    response = tag_client.put(TAG_ORDER_URL, json={"tagIds": ids, "revision": 7})

    assert response.status_code == 409
    body = response.json()
    assert body["code"] == REVISION_CONFLICT
    assert body["revision"] == 0


def test_排序落盘(tag_client: TestClient, tag_workspace: Path):
    ids = _ids(_get_registry(tag_client))[::-1]

    tag_client.put(TAG_ORDER_URL, json={"tagIds": ids, "revision": 0})

    assert _ids(_stored_canvas_tags(tag_workspace)) == ids


# ── 形状与边界（与其余路由同一条约定）──────────────────────────────


def test_非法_json_回_400_而不是_500(tag_client: TestClient):
    for url in (TAGS_URL, TAG_ORDER_URL):
        response = tag_client.request(
            "POST" if url == TAGS_URL else "PUT",
            url,
            content=b"{ half",
            headers={"content-type": "application/json"},
        )
        assert response.status_code == 400
        assert response.json()["code"] == "INVALID_JSON"


def test_body_不是对象回_400(tag_client: TestClient):
    response = tag_client.post(TAGS_URL, json=[1, 2, 3])

    assert response.status_code == 400
    assert response.json()["code"] == INVALID_REQUEST


def test_未知字段回_400_闸已接在这条路由上(tag_client: TestClient):
    # 未知字段必须被拒（400）：闸在 `server/dto_whitelist.py`，按先白名单
    # 后按字段校验的次序跑，挂载位置在 `_extract_*` **之前**；
    # 白名单之外的字段直接变成 400。断言钉的是错误体**指名**了那个字段，
    # 而非只钉状态码。
    response = _create_tag(tag_client, "第一幕", 0, junk="随便")

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "property junk should not exist",
    }


def test_四条路由都过服务层_名册真的落盘(tag_client: TestClient, tag_workspace: Path):
    # 一条"接线对不对"的端到端：建 → 改 → 排 → 读，四步之后盘上那份是最后那个状态。
    created = _create_tag(tag_client, "第一幕", 0).json()["tag"]
    tag_client.patch(f"{TAGS_URL}/{created['id']}", json={"name": "序幕", "revision": 1})
    ids = _ids(_get_registry(tag_client))[::-1]

    tag_client.put(TAG_ORDER_URL, json={"tagIds": ids, "revision": 2})

    stored = _stored_canvas_tags(tag_workspace)
    assert stored["revision"] == 3
    assert stored["orderMode"] == "custom"
    # 盘上那份就是**应答的顺序**（入参顺序）——归组发生在**读**那一层
    # （`src/canvas/tag_registry.py` 的 `normalize_v2_registry`），不发生在写这一层。
    assert _ids(stored) == ids
    names = {tag.get("name") for tag in stored["tags"] if tag.get("name")}
    assert names == {"序幕"}


# ── GET api/canvas/tags/:id/impact（200）───────────────────────────


def _seed_canvas(client: TestClient, nodes: list[dict]) -> None:
    body = {"version": 1, "mode": "freeform", "nodes": nodes, "edges": []}
    # 整份保存要带回版本凭证（#18／#21①）：缺凭证一律拒。
    version = client.get("/api/canvas").headers["x-stardust-canvas-version"]
    assert (
        client.post(
            "/api/canvas", json=body, headers={"x-stardust-canvas-base-version": version}
        ).status_code
        == 201
    )


def _tagged_asset(client: TestClient, tag_ids: list[str], name: str = "a") -> str:
    """在工作区的同一个 `Vault` 上造一行带标签的资产。

    Why 直接走服务实例、不发 HTTP：给资产打标签的那一族是 `api/assets/*`
    （不在这一层），这一层要验的是"删标签时归属怎么被剥掉"。
    """
    vault = client.app.state.canvas_service.vault
    return vault.create_text_asset("正文", name, metadata={"tagIds": tag_ids})["id"]


def test_看影响回_200_与三个键(tag_client: TestClient):
    created = _create_tag(tag_client, "第一幕", 0).json()["tag"]

    response = tag_client.get(f"{TAGS_URL}/{created['id']}/impact")

    assert response.status_code == 200
    assert response.json() == {"tagId": created["id"], "assetCount": 0, "nodeCount": 0}


def test_看影响_数出资产数与画布上的节点数(tag_client: TestClient):
    created = _create_tag(tag_client, "第一幕", 0).json()["tag"]
    first = _tagged_asset(tag_client, [created["id"]], "one")
    second = _tagged_asset(tag_client, [created["id"]], "two")
    _seed_canvas(
        tag_client,
        [
            {"id": "n1", "type": "image", "positions": {}, "assetId": first},
            {"id": "n2", "type": "image", "positions": {}, "assetId": second},
            {"id": "n3", "type": "image", "positions": {}, "assetId": "别的资产"},
        ],
    )

    response = tag_client.get(f"{TAGS_URL}/{created['id']}/impact")

    assert response.json() == {
        "tagId": created["id"],
        "assetCount": 2,
        "nodeCount": 2,
    }


def test_看影响_没有资产时连画布都不读(tag_client: TestClient, monkeypatch):
    # `src/server/app.py` 的 `_count_canvas_nodes_for_assets` 包装在空表时早退——
    # 与 `focus` 那条空表早退同一个形状。读一次盘的代价看不出来，但"这一格会不会
    # 顺手把画布读进来"是契约的一部分。
    created = _create_tag(tag_client, "第一幕", 0).json()["tag"]
    service = tag_client.app.state.canvas_service
    calls: list[str] = []
    real_get_canvas = service.get_canvas

    async def spy() -> dict:
        calls.append("get_canvas")
        return await real_get_canvas()

    monkeypatch.setattr(service, "get_canvas", spy)

    assert tag_client.get(f"{TAGS_URL}/{created['id']}/impact").status_code == 200

    assert calls == []


def test_看影响_不存在的标签回_404(tag_client: TestClient):
    response = tag_client.get(f"{TAGS_URL}/keyword:zzz/impact")

    assert response.status_code == 404
    body = response.json()
    assert body["code"] == "CANVAS_TAG_NOT_FOUND"
    assert body["message"] == "画布标签不存在：keyword:zzz"


def test_看影响_颜色标签照看_它不是删不掉就不能看(tag_client: TestClient):
    response = tag_client.get(f"{TAGS_URL}/{PRESET_RED}/impact")

    assert response.status_code == 200
    assert response.json()["tagId"] == PRESET_RED


# ── DELETE api/canvas/tags/:id（200）───────────────────────────────


def test_删标签回_200_与六个键(tag_client: TestClient):
    created = _create_tag(tag_client, "第一幕", 0).json()["tag"]

    response = tag_client.request("DELETE", f"{TAGS_URL}/{created['id']}", json={"revision": 1})

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {
        "ok",
        "tagId",
        "assetCount",
        "nodeCount",
        "registry",
        "updatedAssets",
    }
    assert body["ok"] is True
    assert body["tagId"] == created["id"]
    assert body["assetCount"] == 0
    assert body["nodeCount"] == 0
    assert created["id"] not in _ids(body["registry"])


def test_删标签_把归属从资产行上剥掉_并且删掉空的那个键(tag_client: TestClient, tag_workspace: Path):
    created = _create_tag(tag_client, "第一幕", 0).json()["tag"]
    keep = _create_tag(tag_client, "第二幕", 1).json()["tag"]
    both = _tagged_asset(tag_client, [created["id"], keep["id"]], "both")
    only = _tagged_asset(tag_client, [created["id"]], "only")

    response = tag_client.request("DELETE", f"{TAGS_URL}/{created['id']}", json={"revision": 2})

    assert response.json()["updatedAssets"] == [
        {"id": both, "tagIds": [keep["id"]]},
        {"id": only, "tagIds": []},
    ]
    stored = Vault(tag_workspace)
    assert stored.get(both)["metadata"] == {"tagIds": [keep["id"]]}
    assert stored.get(only)["metadata"] == {}
    assert stored.canvas_tags()["revision"] == 3


def test_删标签_效果在后续读里都在(tag_client: TestClient):
    created = _create_tag(tag_client, "第一幕", 0).json()["tag"]
    _tagged_asset(tag_client, [created["id"]])

    tag_client.request("DELETE", f"{TAGS_URL}/{created['id']}", json={"revision": 1})

    registry = _get_registry(tag_client)
    assert created["id"] not in _ids(registry)
    assert tag_client.get(f"{TAGS_URL}/{created['id']}/impact").status_code == 404


def test_删标签_颜色标签回_400_那句原话(tag_client: TestClient):
    response = tag_client.request("DELETE", f"{TAGS_URL}/{PRESET_RED}", json={"revision": 0})

    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "CANVAS_TAG_COLOR_NOT_DELETABLE"
    assert body["message"] == "Canvas color labels are fixed and cannot be deleted"


def test_删标签_不存在的标签回_404_而不是_409(tag_client: TestClient):
    # 控制器先调服务层的 `tagged_asset_ids`，它先判标签在不在
    # ——所以**"这个 id 不存在"比 CAS 先说话**。用一个过期修订号也一样是 404。
    response = tag_client.request("DELETE", f"{TAGS_URL}/keyword:zzz", json={"revision": 7})

    assert response.status_code == 404
    assert response.json()["code"] == "CANVAS_TAG_NOT_FOUND"


def test_删标签_修订号对不上回结构化_409_且什么都不写(tag_client: TestClient, tag_workspace: Path):
    created = _create_tag(tag_client, "第一幕", 0).json()["tag"]
    row = _tagged_asset(tag_client, [created["id"]])
    before_reader = Vault(tag_workspace)
    before_registry = before_reader.canvas_tags()
    before_row = before_reader.get(row)

    response = tag_client.request("DELETE", f"{TAGS_URL}/{created['id']}", json={"revision": 0})

    assert response.status_code == 409
    body = response.json()
    assert set(body) == {"code", "message", "revision"}
    assert body["code"] == REVISION_CONFLICT
    assert body["revision"] == 1
    # 什么都不写：名册与那一行读回来都必须还是调用前的值——这里比的是
    # **库里的值**（名册对象 + 那一行对象）。
    after_reader = Vault(tag_workspace)
    assert after_reader.canvas_tags() == before_registry
    assert after_reader.get(row) == before_row


def test_删标签_颜色标签也先过修订号那一关(tag_client: TestClient):
    _create_tag(tag_client, "第一幕", 0)

    response = tag_client.request("DELETE", f"{TAGS_URL}/{PRESET_RED}", json={"revision": 0})

    assert response.status_code == 409
    assert response.json()["code"] == REVISION_CONFLICT


def test_删标签_不给_revision_回_400(tag_client: TestClient):
    created = _create_tag(tag_client, "第一幕", 0).json()["tag"]

    response = tag_client.request("DELETE", f"{TAGS_URL}/{created['id']}")

    assert response.status_code == 400
    assert response.json()["code"] == INVALID_REQUEST


def test_删标签_revision_是负数或小数回_400(tag_client: TestClient):
    created = _create_tag(tag_client, "第一幕", 0).json()["tag"]

    for bad in [-1, 1.5]:
        response = tag_client.request(
            "DELETE", f"{TAGS_URL}/{created['id']}", json={"revision": bad}
        )
        assert response.status_code == 400, bad


def test_删标签_非法_json_回_400(tag_client: TestClient):
    response = tag_client.request(
        "DELETE",
        f"{TAGS_URL}/{PRESET_RED}",
        content=b"{ half",
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_JSON"


def test_删一个叫_order_的标签走的是_id_那条路(tag_client: TestClient):
    # `DELETE tags/order` 没有专门的路由（`tags/order` 只有 PUT），
    # 所以它落到 `DELETE tags/:id` 上、id 就是 `order`——名册里不可能有这样一条
    # （id 只有 `color:*` 与 `keyword:*`），于是 404。**不是**排到排序那条路由上。
    response = tag_client.request("DELETE", f"{TAGS_URL}/order", json={"revision": 0})

    assert response.status_code == 404
    body = response.json()
    assert body["code"] == "CANVAS_TAG_NOT_FOUND"
    assert body["message"] == "画布标签不存在：order"


def test_删标签与排序两条路由互不影响(tag_client: TestClient):
    created = _create_tag(tag_client, "第一幕", 0).json()["tag"]
    ids = _ids(_get_registry(tag_client))[::-1]

    # PUT 排序（200）之后 DELETE 仍然按 id 走——两条路由在方法上就分开了。
    assert tag_client.put(TAG_ORDER_URL, json={"tagIds": ids, "revision": 1}).status_code == 200
    deleted = tag_client.request(
        "DELETE", f"{TAGS_URL}/{created['id']}", json={"revision": 2}
    )
    assert deleted.status_code == 200

    registry = _get_registry(tag_client)
    assert registry["orderMode"] == "custom"
    assert created["id"] not in _ids(registry)


def test_资产业务与标签业务互不干扰(tag_client: TestClient, tag_workspace: Path):
    # 名册与资产行同一个库：一次标签改动之后，资产行必须还在原地。
    tag_client.post(
        "/api/canvas/text-node",
        json={
            "content": "正文",
            "name": "笔记",
            "position": {"x": 0, "y": 0},
        },
    )
    before = [row["id"] for row in Vault(tag_workspace).list()]

    _create_tag(tag_client, "第一幕", 0)

    after = Vault(tag_workspace).list()
    assert [row["id"] for row in after] == before
    assert len(after) == 1
