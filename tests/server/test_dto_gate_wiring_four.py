"""欠账清理①：`routers/generation.py` 那四条路由的未知字段闸**改走共享件**。

这一段接线的判据本体在 `server/dto_whitelist.py`（白名单、键序、13 个逃逸键、递归），
这一层只钉**接线本身**——四条路由问的是不是那**同一条**出口：

| 钉什么 | 为什么 |
|---|---|
| ★ **四条路由的 400 消息都来自 `dto_whitelist` 的单一出口** | 这条机制要防的是"三处各自维护一份'什么算未知字段'，**会各自漂**"。把出口换掉、四条都得跟着换，这条才叫机制；留一份本地拷贝它就红 |
| 四条 × 干净体 → 201 / 204 / 200 | 闸不许误伤：干净体必须走到各自的成功路径 |
| 四条 × 未知字段 → **400** `{code, message}` | 四条路由的请求体在提取入参之前都先过 `dto_whitelist` 的 `check_dto_gate`（白名单在 `src/server/dto_whitelist.py` 的 `DTO_ALLOWED_FIELDS`） |
| 未知字段 + 形状错误同时存在 → 发**前者** | 本服务的次序是**先查未知字段、再做形状校验**（`check_dto_gate` 排在 `_extract_*` **之前**） |
| `generation/reconcile` **不**在这条线上 | 它的处理函数只收 `Request`、不声明 DTO 模型（`src/server/routers/generation.py` 的 `reconcile_generation_route`）→ 不经过 `check_dto_gate`——不许"顺手"补 |

⚠️ 出网形状（`message` 是**单条字符串**且带 `code`）是本边界**有意的形状选择**（已登记）
——`{message: [...], error, statusCode}` 那种分段形状不带 `code`，不采用（错误体契约见 `src/server/http_errors.py` 的 `error_response`）。

⚠️ **本文件不引用任何外部读数**：这里钉的是本侧的接线。接线所依赖的入口是：
`dto_whitelist` 的单一出口（`src/server/dto_whitelist.py` 的 `check_dto_gate`）与
其白名单判据（同文件的 `DTO_ALLOWED_FIELDS`）；四条的白名单也在那里，
`DTO_ROUTE_PLACEHOLDER` / `DTO_ROUTE_PLACEHOLDER_FAIL` / `DTO_ROUTE_PLACEHOLDER_CLEANUP` /
`DTO_ROUTE_EXECUTE_GROUP`（对照见 `tests/server/test_dto_gate.py` 与
`src/server/dto_whitelist.py`）。
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server import dto_whitelist
from server.app import create_app

PLACEHOLDER_URL = "/api/canvas/placeholder"
FAIL_URL = "/api/canvas/placeholder/fail"
CLEANUP_URL = "/api/canvas/placeholder/cleanup"
EXECUTE_GROUP_URL = "/api/canvas/execute-group"
RECONCILE_URL = "/api/canvas/generation/reconcile"

INVALID_REQUEST = "INVALID_REQUEST"
UNKNOWN_MESSAGE = "property foo should not exist"

# 这一批四条的路由键——**逐条对着 `dto_whitelist` 里的登记名**，不是自己拼的字符串。
# 拼错一个名字的后果是 `check_dto_gate` 抛 `ValueError`（表外路由不静默放行），
# 所以下面那条参数化用例同时也在钉"这四个名字真的在表里"。
FOUR_ROUTES = (
    (PLACEHOLDER_URL, dto_whitelist.DTO_ROUTE_PLACEHOLDER),
    (FAIL_URL, dto_whitelist.DTO_ROUTE_PLACEHOLDER_FAIL),
    (CLEANUP_URL, dto_whitelist.DTO_ROUTE_PLACEHOLDER_CLEANUP),
    (EXECUTE_GROUP_URL, dto_whitelist.DTO_ROUTE_EXECUTE_GROUP),
)


@pytest.fixture
def client(tmp_path: Path):
    """**只走 `create_app`——夹具不自己 `include_router`。**

    （这一条是踩过的坑：夹具自己把被测的路由装上，就等于把"注册到底生效没有"
    这件事盖住了——测试会变成"测我自己的接线"。四条路由的注册是
    `app.py` 那一行 `app.include_router(generation_router)` 的活。）
    """
    app = create_app(tmp_path / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


def _seed(client: TestClient, canvas: dict) -> None:
    # 整份保存要带回版本凭证（本侧延伸；#18／#21① 的行为判据）：缺凭证一律拒。
    version = client.get("/api/canvas").headers["x-stardust-canvas-version"]
    response = client.post(
        "/api/canvas", json=canvas, headers={"x-stardust-canvas-base-version": version}
    )
    assert response.status_code == 201, response.text


def _seed_source_and_placeholder(client: TestClient) -> None:
    """一个来源图节点 + 一张生成中的占位卡（四条路由各取所需）。"""
    _seed(
        client,
        {
            "version": 1,
            "mode": "freeform",
            "nodes": [
                {"id": "img", "type": "image", "positions": {}},
                {
                    "id": "p",
                    "type": "placeholder",
                    "positions": {"freeform": {"x": 0, "y": 0}},
                    "data": {"status": "generating", "prompt": "pp"},
                },
                {"id": "g1", "type": "group", "positions": {}},
            ],
            "edges": [
                {"id": "e-p", "source": "img", "target": "p", "type": "derivation"}
            ],
        },
    )


# ── ★ 机制那一条：四条路由都走 `dto_whitelist` 的**单一出口** ─────────────


@pytest.mark.parametrize("url,route", FOUR_ROUTES, ids=[u for u, _ in FOUR_ROUTES])
def test_四条路由的消息都出自_dto_whitelist_的单一出口(
    client: TestClient, url: str, route: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★★ 把 `dto_whitelist` 那个出口换成一个回哨兵串的假函数，**四条都得把哨兵交出来**。

    | 谁 | 怎么走到那个名字 |
    |---|---|
    | `dto_whitelist.check_dto_gate` | 调 `unknown_dto_field_messages(route, payload)`（模块全局，所以能被换掉） |
    | `routers/generation.py` 四条路由 | 调 `check_dto_gate(<那条路由的键>, payload)` |

    **这正是那笔账缺的那半句"我们怎么知道四处一致"**：原先 `generation.py` 自己
    写了第二份判据（`_unknown_property` + 模板），把它改坏不影响 `dto_whitelist`、
    把 `dto_whitelist` 改坏也不影响它——两边各自绿。现在谁再抄一份本地判据，
    **它不会查这个被换掉的名字**，这条当场红。

    ⚠️ 体里只有 `foo`：这道闸排在形状闸之前，所以四条都会在**提取入参之前**命中，
    不需要画布里有任何东西（下面那条"不误伤"的用例才需要种画布）。
    """
    sentinel = "SENTINEL-未知字段出口被换掉了"
    monkeypatch.setattr(
        dto_whitelist, "unknown_dto_field_messages", lambda route, payload: (sentinel,)
    )

    response = client.post(url, json={"foo": 1})
    assert response.status_code == 400, response.text
    body = response.json()
    assert body == {"code": INVALID_REQUEST, "message": sentinel}, body


@pytest.mark.parametrize("url,route", FOUR_ROUTES, ids=[u for u, _ in FOUR_ROUTES])
def test_四条路由的键都在登记表里(client: TestClient, url: str, route: str) -> None:
    """路由键真的在 `DTO_ALLOWED_FIELDS` 里——表外路由 `check_dto_gate` 会**抛**。

    （抛而不是放行是 `dto_whitelist` 有意定的：回空表等于"这条路由没有闸"，而调用点
    写错一个名字会把整道闸静默关掉。所以这条用例同时也是"名字没写错"的钉子。）
    """
    assert route in dto_whitelist.DTO_ALLOWED_FIELDS
    assert dto_whitelist.check_dto_gate(route, {"foo": 1}) == UNKNOWN_MESSAGE


# ── 闸不误伤：干净体照常走到成功路径 ─────────────────────────────────


def test_placeholder_干净体_回_201(client: TestClient) -> None:
    """`POST /api/canvas/placeholder` 的成功路径回 201（`src/server/routers/generation.py` 的 `add_placeholder_route` 显式 `status_code=201`）。"""
    _seed_source_and_placeholder(client)
    response = client.post(
        PLACEHOLDER_URL, json={"sourceNodeId": "img", "prompt": "p", "model": "m"}
    )
    assert response.status_code == 201, response.text
    assert list(response.json().keys()) == ["placeholderId"]


def test_fail_干净体_回_204_无响应体(client: TestClient) -> None:
    """`POST /api/canvas/placeholder/fail` 的成功路径回 204（`src/server/routers/generation.py` 的 `fail_placeholder_route` 显式 `status_code=204`）；204 没有 body。"""
    _seed_source_and_placeholder(client)
    response = client.post(FAIL_URL, json={"placeholderId": "p", "errorMessage": "boom"})
    assert response.status_code == 204, response.text
    assert response.content == b""


def test_fail_所有可选字段都带上也放行(client: TestClient) -> None:
    """`errorReason` / `retryPayload` 在白名单内——少登记一个这里就红。

    `retryPayload` 在 `DTO_ALLOWED_FIELDS` 里只列键名、不查形状（`src/server/dto_whitelist.py`），**收任何值**：
    `5` / `"x"` / `[]` 都放行，别"顺手"加形状判。
    """
    _seed_source_and_placeholder(client)
    for value in ({"any": 1}, 5, "x", [], None):
        response = client.post(
            FAIL_URL,
            json={"placeholderId": "p", "errorMessage": "boom", "errorReason": "r",
                  "retryPayload": value},
        )
        assert response.status_code == 204, (value, response.text)


def test_cleanup_干净体_回_204_无响应体(client: TestClient) -> None:
    _seed_source_and_placeholder(client)
    response = client.post(CLEANUP_URL, json={"placeholderId": "p"})
    assert response.status_code == 204, response.text
    assert response.content == b""


def test_execute_group_干净体_回_200(client: TestClient) -> None:
    """`POST /api/canvas/execute-group` 的成功路径回 200（`src/server/routers/generation.py` 的 `execute_group_route` 显式 `status_code=200`）——不是默认的 201。"""
    _seed_source_and_placeholder(client)
    response = client.post(EXECUTE_GROUP_URL, json={"groupId": "g1"})
    assert response.status_code == 200, response.text
    assert response.json()["noop"] is True


# ── 未知字段：400 + 那一条消息（模板与前面各批同源）──────────────────


@pytest.mark.parametrize("url,route", FOUR_ROUTES, ids=[u for u, _ in FOUR_ROUTES])
def test_四条路由的未知字段回_400(client: TestClient, url: str, route: str) -> None:
    """未知字段 → **400**，体是 `{code, message}`、消息是那一条模板。"""
    response = client.post(url, json={"foo": 1})
    assert response.status_code == 400, response.text
    assert response.json() == {"code": INVALID_REQUEST, "message": UNKNOWN_MESSAGE}


@pytest.mark.parametrize("url,route", FOUR_ROUTES, ids=[u for u, _ in FOUR_ROUTES])
def test_未知字段排在形状错误之前(client: TestClient, url: str, route: str) -> None:
    """`{"foo":1}` 里**必填字段一个都没给**，发出去的仍是未知字段那一句。

    这一条钉的是**调用点次序**：本服务的 `execute` 先 `check_dto_gate`、再按字段
    校验形状（`src/server/routers/generation.py`）——`check_dto_gate` 要是排到了 `_extract_*` 后面，这里会变成
    "缺 sourceNodeId / 缺 placeholderId / 缺 groupId" 那一句。
    """
    response = client.post(url, json={"foo": 1})
    assert response.status_code == 400, response.text
    message = response.json()["message"]
    assert message == UNKNOWN_MESSAGE, message


def test_cleanup_未知字段不会走到_204(client: TestClient) -> None:
    """★ 这一格**最早是漏的**（`placeholder/cleanup` 只判了两条约束）。

    漏的那一版：`{"placeholderId":"p","foo":1}` 回的是 **204**——一次"看着像成功"
    的放行。这条用例把那个方向钉死（回 204 就是红）。
    """
    _seed_source_and_placeholder(client)
    response = client.post(CLEANUP_URL, json={"placeholderId": "p", "foo": 1})
    assert response.status_code == 400, response.text


@pytest.mark.parametrize(
    "name", ["toString", "prototype", "__proto__", "constructor", "valueOf"]
)
def test_四条路由的原型链名字不算未知字段(client: TestClient, name: str) -> None:
    """13 个逃逸键在四条上同样逃——同一份 `PROTOTYPE_BLIND_KEYS`，不分岔。

    六条路由各测一遍的那一半（运行时读数）见 `tests/server/test_dto_gate.py` 的 `test_prototype_named_keys_escape_the_gate`；
    这里是"这四条也接的是同一份 `frozenset`"的接线面：这个键名要是**不再逃**，
    发出去的就会是 `property <名字> should not exist`。
    """
    response = client.post(PLACEHOLDER_URL, json={"sourceNodeId": "img", name: 1})
    assert response.json().get("message") != f"property {name} should not exist"


# ── 边界：这一条**不**在线上 ─────────────────────────────────────────


def test_reconcile_没有闸_未知字段照常_201(client: TestClient) -> None:
    """`POST /api/canvas/generation/reconcile` 的处理函数只收 `Request`、不声明 DTO 模型（`src/server/routers/generation.py` 的 `reconcile_generation_route`）。

    没有 DTO 模型 → 这条路由不经过 `check_dto_gate`、没有入参可校验 → 未知字段
    直接放行。本侧要是"顺手"给它挂上闸（比如按路径前缀一把 batch 接线），
    这一条就会红——它是**反面**那一格，与"四条都有闸"同等重要。
    """
    _seed_source_and_placeholder(client)
    response = client.post(RECONCILE_URL, json={"foo": 1, "bar": 2})
    assert response.status_code == 201, response.text


def test_这一批没有第二份本地判据() -> None:
    """★★ 机制：`routers/generation.py` 里**不许**再有 `_unknown_property` / 白名单。

    那笔账被收掉之后，本文件（路由层）只剩"问 `dto_whitelist`"这一件事。谁把
    `_unknown_property`、`UNKNOWN_PROPERTY_MESSAGE_TEMPLATE` 或那几个
    `*_FIELDS` 元组抄回来（哪怕只是"临时留一份"），这条就红——
    **这正是上一版没有的那道闸**：那时两份判据谁也不管谁。
    """
    from server.routers import generation

    for name in (
        "_unknown_property",
        "UNKNOWN_PROPERTY_MESSAGE_TEMPLATE",
        "ADD_PLACEHOLDER_FIELDS",
        "FAIL_PLACEHOLDER_FIELDS",
        "CLEANUP_PLACEHOLDER_FIELDS",
        "EXECUTE_GROUP_FIELDS",
    ):
        assert not hasattr(generation, name), name
