"""读面三条路由。

它们是**薄包装**：取画布 → 调 `read_surface` → 出网。所以这一层只钉两件事：

1. **接线对不对**（路由在不在、参数有没有接到服务层）；
2. **出网形状**——尤其是 `missing` 只在真缺时出现，以及**成功都回 201**：
   这些 POST 路由在注册时**显式声明 `status_code=201`**（框架默认 POST 是 200，
   不声明就会错）。`nodes/detail` 与 `nodes/delete` 都显式声明 201。

判据本身（count 的语义、搜索的优先序、分页边界）钉在 `tests/canvas/test_read_surface.py`，
这里不重复。
"""

import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from canvas.errors import CanvasDestructiveSaveRejectedError
from canvas.service import Canvas
from server.app import create_app


@pytest.fixture
def read_client(tmp_path: Path):
    app = create_app(tmp_path / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


def _node(node_id: str, node_type: str = "image", **extra: object) -> dict:
    return {"id": node_id, "type": node_type, "positions": {}, **extra}


def _canvas(nodes: list[dict], edges: list[dict] | None = None) -> dict:
    return {"version": 1, "mode": "freeform", "nodes": nodes, "edges": edges or []}


def _seed(client: TestClient, canvas: dict) -> None:
    # 整份保存要带回版本凭证（本项目约定）：缺凭证一律拒。
    version = client.get("/api/canvas").headers["x-stardust-canvas-version"]
    assert (
        client.post(
            "/api/canvas", json=canvas, headers={"x-stardust-canvas-base-version": version}
        ).status_code
        == 201
    )


# ── GET /api/canvas/nodes ──────────────────────────────────────────


def test_列表路由_回_200_与_count_加_nodes(read_client: TestClient):
    _seed(read_client, _canvas([_node("n1"), _node("n2", "video")]))

    response = read_client.get("/api/canvas/nodes")

    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 2
    assert [n["id"] for n in body["nodes"]] == ["n1", "n2"]


def test_列表路由_按类型过滤_并且_count_是过滤后的总数(read_client: TestClient):
    _seed(read_client, _canvas([_node("n1"), _node("n2", "video"), _node("n3", "video")]))

    body = read_client.get("/api/canvas/nodes", params={"type": "video", "limit": 1}).json()

    assert body["count"] == 2  # 过滤后的总数，不是这一页的条数
    assert [n["id"] for n in body["nodes"]] == ["n2"]


def test_列表路由_空画布回空(read_client: TestClient):
    assert read_client.get("/api/canvas/nodes").json() == {"count": 0, "nodes": []}


# ── GET /api/canvas/search ─────────────────────────────────────────


def test_搜索路由_没给_query_时回_400(read_client: TestClient):
    """★ 没给 `query` 时是 **400**——不是"回空"、也不是"回全部"。

    `query` 是必填的字符串且非空，**不是可选项**；入参闸在进路由之前就按
    请求形状拒掉，默认状态码 `BAD_REQUEST`。搜索框还没输入任何东西是最日常的
    输入，这一格必须拒绝。
    """
    _seed(read_client, _canvas([_node("n1")]))

    response = read_client.get("/api/canvas/search")

    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_REQUEST"


def test_搜索路由_默认域是_name_与_prompt(read_client: TestClient):
    _seed(read_client, _canvas([_node("n1"), _node("n2", "video")]))

    body = read_client.get("/api/canvas/search", params={"query": "n1"}).json()

    # 节点 id 不在任何搜索域里，所以搜不到——域是 name / prompt，不是 id
    assert body == {"count": 0, "matches": []}


def test_搜索路由_fields_是逗号分隔的字符串(read_client: TestClient, tmp_path: Path):
    # `fields` 是逗号分隔的字符串，按搜索域专用的拆法解析——不是数组，
    # 也不是 include 清单那套拆法。
    note = tmp_path / "note.md"
    note.write_text("正文里有暗号", encoding="utf-8")
    _seed(read_client, _canvas([_node("t1", "text")]))

    # 不点名 textContent：搜不到
    assert read_client.get("/api/canvas/search", params={"query": "暗号"}).json()["count"] == 0

    # 点名了：能搜到（但资产表是空的，节点没有 asset.path，所以仍读不到文件）
    body = read_client.get(
        "/api/canvas/search", params={"query": "暗号", "fields": "textContent"}
    ).json()
    assert body["count"] == 0


def test_搜索路由_按类型过滤(read_client: TestClient):
    _seed(read_client, _canvas([_node("n1"), _node("n2", "video")]))

    body = read_client.get(
        "/api/canvas/search", params={"query": "n2", "type": "video"}
    ).json()

    assert body == {"count": 0, "matches": []}


# ── 两条 GET 的查询入参闸 ─────────────────────────────────────────
#
# 这两条路由是**唯一两条入参走查询参数的读路由**。它们的约束在进入路由**之前**
# 由入参闸统一拦下——默认状态码 `BAD_REQUEST`。
#
# 四条约束一条都不能少，因为**每一格都对应一种普通输入**：
#
# | 约束 | 那格的输入 | 漏掉的后果 |
# |---|---|---|
# | `query` 必填、非空字符串 | 搜索框空着 | 200 空——客户端以为"搜过了" |
# | `type` 必须在节点类型白名单里 | 拼错的类型 | 200 空——"这个类型没有节点" |
# | `limit` 是整数且 `>= 1` | `?limit=0` | **200 全量**（服务层把 `<=0` 当"全要"） |
# | `offset` 是整数且 `>= 0` | `?offset=-1` | 200（被夹到 0，"从头"） |
#
# 白名单与 `constants.CANVAS_NODE_TYPES` 完全相同。


def test_列表路由_type_不在白名单里回_400(read_client: TestClient):
    """节点类型必须在白名单里——`bogus` 与**空串**都拒。

    空串那一格是"给了、但不是任何一个合法值"；"可选"放过的只有
    `null` / "键不在"（= 没给），不是空串。
    """
    _seed(read_client, _canvas([_node("n1")]))

    for bad in ("bogus", ""):
        response = read_client.get("/api/canvas/nodes", params={"type": bad})
        assert response.status_code == 400, bad
        assert response.json()["code"] == "INVALID_REQUEST", bad


def test_列表路由_limit_小于一回_400(read_client: TestClient):
    """★ 整数且下界为 1——**`?limit=0` 是这一族里最尖的一格**。

    服务层的 `limit <= 0` 表示"全要"是**对的**（`limit > 0 ? offset + limit : nodes.length`），
    缺的是"路由层根本不让 0 进来"这一道闸。漏了它，"要 0 条"会拿回**整张画布**。
    """
    _seed(read_client, _canvas([_node("n1"), _node("n2")]))

    for bad in ("0", "-1"):
        response = read_client.get("/api/canvas/nodes", params={"limit": bad})
        assert response.status_code == 400, bad
        assert response.json()["code"] == "INVALID_REQUEST", bad


def test_列表路由_offset_为负回_400(read_client: TestClient):
    """整数且下界为 0——负偏移在服务层会被夹到 0（"从头"），那是**另一个请求**。"""
    response = read_client.get("/api/canvas/nodes", params={"offset": "-1"})

    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_REQUEST"


def test_列表路由_转不成整数的_limit_回_400_不是_422(read_client: TestClient):
    """`?limit=abc`：回 400，**不是** FastAPI 自己的 422。

    422 那个体是 `{"detail": [...]}`，**没有 `code` 键**——违反本文件自己的
    "错误体必带码"约定（与另外四条 POST 的形状错误同一套约定）。
    """
    response = read_client.get("/api/canvas/nodes", params={"limit": "abc"})

    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_REQUEST"


def test_搜索路由_query_空串回_400(read_client: TestClient):
    """非空那一半——`?query=` 是"给了、但是空的"。"""
    response = read_client.get("/api/canvas/search", params={"query": ""})

    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_REQUEST"


def test_搜索路由_的_type_与_limit_同样过闸(read_client: TestClient):
    """两条 GET 过的是**同一套查询形状**（搜索多一个必填 `query`）。"""
    for params in (
        {"query": "n1", "type": "bogus"},
        {"query": "n1", "limit": "0"},
        {"query": "n1", "offset": "-1"},
    ):
        response = read_client.get("/api/canvas/search", params=params)
        assert response.status_code == 400, params
        assert response.json()["code"] == "INVALID_REQUEST", params


def test_查询闸_放行的是_Number_语义而不是_int(read_client: TestClient):
    """四条约束**过完之后**的那个数按 `Number()` 语义转换，不是 Python 的 `int()`。

    - `"1.0"`：`Number("1.0") === 1`、`Number.isInteger(1)` 为真 → **放行**，
      与 `?limit=1` 同路（`int("1.0")` 会当场抛）；
    - `"0x10"`：`Number("0x10") === 16` → 放行，真的按 16 切页；
    - `" 5 "`：`Number()` 跳过的是 StrWhiteSpace（含 BOM）→ 放行。
    """
    _seed(read_client, _canvas([_node("n1"), _node("n2")]))

    assert read_client.get("/api/canvas/nodes", params={"limit": "1.0"}).json()["nodes"] == [
        {"id": "n1", "type": "image"}
    ]
    assert read_client.get("/api/canvas/nodes", params={"limit": "0x10"}).status_code == 200
    assert read_client.get("/api/canvas/nodes", params={"limit": " 1 "}).status_code == 200
    assert read_client.get("/api/canvas/nodes", params={"offset": "0"}).status_code == 200
    assert read_client.get("/api/canvas/nodes", params={"type": "image"}).status_code == 200


def test_列表路由_limit_三个进制前缀都放行_带符号的不放行(read_client: TestClient):
    """★ `_js_number` 必须与 `Number()` 同语义：此前只认 `0x`，`?limit=0b10` 曾回 400，
    而正确行为是 **200**。

    这两个端口都按 `Number()` 的语义把查询串转成数，再做整数与下界判断：

    - `Number("0b10")` = `2`、`Number("0o17")` = `15` → 是整数、`>= 1` → **200**；
    - `Number("-0b10")` = **NaN**（非十进制字面量不接符号）→ 判整数时拒 → 400。

    也就是说这一格**两个方向**都收：三个进制前缀都认，带符号的写法都不认。
    """
    _seed(read_client, _canvas([_node("n1"), _node("n2")]))

    for good in ("0b10", "0o17", "0x10"):
        assert read_client.get("/api/canvas/nodes", params={"limit": good}).status_code == 200, good
    # `0b1` 是 1（合法下界）；`0o17` 是 15（比节点数大，服务层照原样切页）
    assert read_client.get("/api/canvas/nodes", params={"limit": "0b1"}).json()["nodes"] == [
        {"id": "n1", "type": "image"}
    ]
    for bad in ("-0b10", "+0o17", "-0x10"):
        response = read_client.get("/api/canvas/nodes", params={"limit": bad})
        assert response.status_code == 400, bad
        assert response.json()["code"] == "INVALID_REQUEST", bad
    # 同一支代码的第二格（十进制半边）：`float("1_000")` 是 1000，`Number` 是 NaN
    # ——早期实现回 200 并按 1000 切页，正确行为是 400。
    for bad in ("1_000", "infinity", "nan"):
        response = read_client.get("/api/canvas/nodes", params={"limit": bad})
        assert response.status_code == 400, bad
        assert response.json()["code"] == "INVALID_REQUEST", bad


# ── POST /api/canvas/nodes/detail ──────────────────────────────────


def test_详情路由_回_201(read_client: TestClient):
    # 这条路由显式声明 `status_code=201`（框架默认 POST 是 200）。
    # 它是"读语义"不妨碍它是 201：状态码按本仓显式声明，不归语义。
    _seed(read_client, _canvas([_node("n1")]))

    response = read_client.post("/api/canvas/nodes/detail", json={"nodeIds": ["n1"]})

    assert response.status_code == 201
    assert [d["id"] for d in response.json()["nodes"]] == ["n1"]


def test_详情路由_missing_只在真缺时出现(read_client: TestClient):
    _seed(read_client, _canvas([_node("n1")]))

    all_present = read_client.post("/api/canvas/nodes/detail", json={"nodeIds": ["n1"]}).json()
    assert "missing" not in all_present  # 不是空数组，是**没有这个键**

    some_missing = read_client.post(
        "/api/canvas/nodes/detail", json={"nodeIds": ["n1", "gone"]}
    ).json()
    assert some_missing["missing"] == ["gone"]


def test_详情路由_空_id_列表回_400(read_client: TestClient):
    """空数组在入参闸上被"至少一条"的约束挡住 → 400。

    它走不到服务层——服务层那句"空入参原样回空"的早退**不是路由行为**，
    只接内部调用者（`tests/canvas/test_read_surface.py` 钉它）。
    """
    response = read_client.post("/api/canvas/nodes/detail", json={"nodeIds": []})

    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_REQUEST"


def test_详情路由_nodeIds_形状不对回_400(read_client: TestClient):
    """请求形状不对 → 400（入参闸给出的默认状态码）。

    **不是** 409：`CANVAS_INVALID_SAVE_REJECTED` 是保存路径第一道闸的合约，渲染端拿它
    触发"保存被拒 → 走恢复流程"（`parseCanvasSaveRejection`），请求形状错误借用它会把
    客户端引到完全错误的恢复路径上。
    """
    for bad in ({"nodeIds": [1]}, {"nodeIds": "n1"}, {}):
        response = read_client.post("/api/canvas/nodes/detail", json=bad)
        assert response.status_code == 400, bad
        assert response.json()["code"] == "INVALID_REQUEST", bad


def test_详情路由_非法_JSON_回_400(read_client: TestClient):
    response = read_client.post(
        "/api/canvas/nodes/detail",
        content=b"{not json",
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_JSON"


# ── 边界：读面不写盘 ────────────────────────────────────────────────


def test_读面三条都不碰画布文件(read_client: TestClient, tmp_path: Path):
    _seed(read_client, _canvas([_node("n1")]))
    canvas_path = tmp_path / "canvas.json"
    before = canvas_path.read_bytes()

    read_client.get("/api/canvas/nodes")
    read_client.get("/api/canvas/search", params={"query": "x"})
    read_client.post("/api/canvas/nodes/detail", json={"nodeIds": ["n1"]})

    assert canvas_path.read_bytes() == before


def test_读面不建备份目录(read_client: TestClient, tmp_path: Path):
    # 读不是写：读取路径上不该出现任何"为了读一下而新建的东西"。
    _seed(read_client, _canvas([_node("n1")]))
    before = sorted(p.name for p in tmp_path.iterdir())

    read_client.get("/api/canvas/nodes")

    assert sorted(p.name for p in tmp_path.iterdir()) == before


def test_搜索的_fields_解析(read_client: TestClient):
    from server.app import parse_include_list

    assert parse_include_list(None) == []
    assert parse_include_list("") == []
    assert parse_include_list("NAME, prompt ,,textContent") == ["name", "prompt", "textcontent"]


def test_搜索的_fields_解析走的是parseSearchFields不是parseIncludeList():
    """★ 这一格钉的是"**用错了对应物**"：搜索路由**不**走 `parse_include_list`。

    搜索域有自己的拆法：大小写敏感、未知 token 滤掉，全滤掉时回"没给"而不是空清单。
    这与 assets 列表那套 include 拆法无关。

    两个函数**三处**不同，都不需要奇字符就能触发：

    | | `parse_include_list` | `parse_search_fields` |
    |---|---|---|
    | 大小写 | 不敏感 | **敏感**，只认白名单里的原样拼写 |
    | 未知 token | 保留 | **滤掉** |
    | 全滤掉时 | 回 `[]` | 回 `None`（= "没给"） |

    回"没给"的意义**不是**"搜空"，而是"当没给"——服务层随后回落到默认域。
    把它写成 `[]` 会由 `if fields else default` 侥幸同路，
    但写成"非空但无有效域名"就变成了**搜空**（这正是早期实现在 `?fields=bogus` 上的表现）。
    """
    from server.app import parse_search_fields

    assert parse_search_fields(None) is None
    assert parse_search_fields("") is None
    # 未知 token 被滤掉、且**不清洗大小写**
    assert parse_search_fields("NAME,prompt") == ["prompt"]
    assert parse_search_fields("textContent") == ["textContent"]
    # 全滤掉 → 回 None（= "没给"），**不是**空清单
    assert parse_search_fields("bogus") is None
    assert parse_search_fields("TEXTCONTENT") is None
    # 与 parse_include_list 的差别就在这两行上（同一份输入、两个答案）
    from server.app import parse_include_list

    assert parse_include_list("NAME,prompt") == ["name", "prompt"]
    assert parse_include_list("bogus") == ["bogus"]


def _seed_暗号文件(read_client: TestClient) -> None:
    """一张只有**文件名**带"暗号"的画布（没有资产行 → prompt 域必然搜不到）。"""
    _seed(
        read_client,
        _canvas([_node("f1", "file", data={"name": "暗号文档"})]),
    )


def test_搜索路由_点名_name_域能搜到(read_client: TestClient):
    """基线格：三个 cell 的对照都建立在"name 域里真有一条命中"上。"""
    _seed_暗号文件(read_client)

    body = read_client.get("/api/canvas/search", params={"query": "暗号", "fields": "name"}).json()

    assert body["count"] == 1
    assert body["matches"][0]["matchedField"] == "name"


def test_搜索路由_未知域名回落默认域而不是搜空(read_client: TestClient):
    """★ cell 1：`?fields=bogus`。

    正确行为：`"bogus"` 被白名单滤掉 → 清单空 → 当"没给"
    → 服务层回落默认域 `["name","prompt"]` → **真的搜**（命中 1 条）。
    早期实现：`["bogus"]` 非空但三个 `want_*` 全 False → **搜空**（0 条）。
    """
    _seed_暗号文件(read_client)

    body = read_client.get("/api/canvas/search", params={"query": "暗号", "fields": "bogus"}).json()

    assert body["count"] == 1


def test_搜索路由_域名大小写敏感_不符的被滤掉(read_client: TestClient):
    """★ cell 2：`?fields=NAME,prompt`。

    正确行为：`"NAME"` 大小写不符被滤掉 → 只剩 `prompt` → 只搜 prompt → **0 条**
    （命中在 name 域）。早期实现：小写化成 `name` → name+prompt 都搜 → **1 条**。
    """
    _seed_暗号文件(read_client)

    body = read_client.get(
        "/api/canvas/search", params={"query": "暗号", "fields": "NAME,prompt"}
    ).json()

    assert body["count"] == 0


def test_搜索路由_空的_fields_回落默认域(read_client: TestClient):
    """★ cell 3：`?fields=`（空串）。

    空串为假 → 当"没给" → 回落默认域。
    早期实现 `parse_include_list("")` 回 `[]`，而 `[]` 在服务层同样为假 → 也回落默认域。
    **这一格两边同路**（都是 1 条），钉住它是为了不让"改成 None"时被顺手写成搜空。
    """
    _seed_暗号文件(read_client)

    body = read_client.get("/api/canvas/search", params={"query": "暗号", "fields": ""}).json()

    assert body["count"] == 1


# ── POST /api/canvas/nodes/delete ──────────────────────────────────


def test_删节点路由_回删掉的那两份名单(read_client: TestClient, tmp_path: Path):
    _seed(
        read_client,
        _canvas(
            [_node("a"), _node("b")],
            [{"id": "e1", "source": "a", "target": "b", "type": "derivation"}],
        ),
    )

    response = read_client.post("/api/canvas/nodes/delete", json={"nodeIds": ["a"]})

    # 201：这条路由同样显式声明了 status_code=201。
    assert response.status_code == 201
    assert response.json() == {"removedNodeIds": ["a"], "removedEdgeIds": ["e1"]}
    assert [n["id"] for n in json.loads((tmp_path / "canvas.json").read_text("utf-8"))["nodes"]] == ["b"]


def test_删节点路由_缺的_id_静默忽略_全缺时回空(read_client: TestClient):
    _seed(read_client, _canvas([_node("a")]))

    assert read_client.post(
        "/api/canvas/nodes/delete", json={"nodeIds": ["a", "gone"]}
    ).json() == {"removedNodeIds": ["a"], "removedEdgeIds": []}
    assert read_client.post(
        "/api/canvas/nodes/delete", json={"nodeIds": ["gone"]}
    ).json() == {"removedNodeIds": [], "removedEdgeIds": []}


def test_删节点路由_缺的_id_静默忽略的证明_第二次删同一个不出错(read_client: TestClient):
    # 幂等：渲染端重试不该第二次失败。
    _seed(read_client, _canvas([_node("a")]))
    first = read_client.post("/api/canvas/nodes/delete", json={"nodeIds": ["a"]})
    second = read_client.post("/api/canvas/nodes/delete", json={"nodeIds": ["a"]})
    assert first.status_code == 201
    assert second.status_code == 201


def test_删节点路由_只删摆放不删资产(read_client: TestClient):
    # 节点没了，但画布上其他字段（比如 hiddenAssetIds）一个字没动。
    _seed(read_client, _canvas([_node("a", assetId="asset-1")]))
    read_client.post("/api/canvas/nodes/delete", json={"nodeIds": ["a"]})
    # 资产表是空的（vault 未落地），所以这里只能证明"节点没了、没报错"
    assert read_client.get("/api/canvas/nodes").json()["count"] == 0


def test_删节点路由_空_id_列表回_400(read_client: TestClient):
    """空数组被"至少一条"的入参约束挡住 → 400，与详情路由同一条。

    「全缺的 id 回空名单」是另一格（那是服务层的事，见上一条测试）：一条都不存在的
    id 仍然是**非空**入参，形状合法，只是删了个寂寞。别把两格混成一格。
    """
    response = read_client.post("/api/canvas/nodes/delete", json={"nodeIds": []})

    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_REQUEST"


def test_删节点路由_nodeIds_形状不对回_400(read_client: TestClient):
    """请求形状不对 → 400（入参闸给出的默认状态码）。

    与 `/nodes/detail` 同一条合约：形状错误回 400，不借用保存路径那道闸的 409 码。
    """
    for bad in ({"nodeIds": [1]}, {"nodeIds": "a"}, {}):
        response = read_client.post("/api/canvas/nodes/delete", json=bad)
        assert response.status_code == 400, bad
        assert response.json()["code"] == "INVALID_REQUEST", bad


def test_删节点路由_非法_JSON_回_400(read_client: TestClient):
    response = read_client.post(
        "/api/canvas/nodes/delete",
        content=b"{not json",
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 400


def test_删节点路由_删大半个画布也能过_因为带的是明确意图(read_client: TestClient):
    # 50 → 20 是"可疑大删"，但这条路径带 `allowHighBlast` + `explicit-node-delete`
    # 理由（在允许清单里）——**用户明确点的那一下不该再被二次确认挡住**。
    _seed(read_client, _canvas([_node(f"n{i}") for i in range(50)]))
    doomed = [f"n{i}" for i in range(30)]

    response = read_client.post("/api/canvas/nodes/delete", json={"nodeIds": doomed})

    assert response.status_code == 201
    assert len(response.json()["removedNodeIds"]) == 30
    assert read_client.get("/api/canvas/nodes").json()["count"] == 20


def test_画布里的中文在响应里是原样字节(read_client: TestClient):
    # JSON 响应必须 UTF-8 且不被转义成 \uXXXX —— 中文节点的名字要能直读。
    _seed(read_client, _canvas([_node("n1", "file", data={"name": "说明书.pdf"})]))

    raw = read_client.post("/api/canvas/nodes/detail", json={"nodeIds": ["n1"]}).content

    assert "说明书" in raw.decode("utf-8")
    assert json.loads(raw)["nodes"][0]["name"] == "说明书.pdf"


# ── POST /api/canvas/split-sub-images ──────────────────────────────
#
# 三段各管一段：
# - 路由层：手工校验入参（**没有走声明式入参模型**，所以校验就那三句），
#   通过后调服务并把 `origin` 定成 `"user-add"`；
# - 服务层：拆 + 落盘（内部写者），回 `{splitNodeIds, removed}`；
# - 路由注册：**没有声明 `status_code`**——所以按框架 POST 默认回 200；
#   本文件其余 POST 都在注册时显式声明 `status_code=201`（见它们的 201 断言）。
#
# 入参校验失败回 400，与 `nodes/detail` / `nodes/delete` **同一个形态**：
# 那两条走声明式入参模型 + 入参闸，最终也是同一个 400（那两条的证据见各自的测试）。
# 三条都不是 409——`CANVAS_INVALID_SAVE_REJECTED` 是保存路径第一道闸的合约，
# 请求形状错误不许借用它。

GROUP_ID = "asset-g1"
MAIN_NODE_ID = "main"
SPLIT_NODE_ID = "sub1"
REFERENCE_SOURCE_ID = "src"
# 拆出来的第一张落点：主图 x + (index + 1) × (这一张的宽 + 24)。
FIRST_DETACHED_X = 0 + 1 * (100 + 24)


def _group_canvas() -> dict:
    """多图组：主图 + 一个带参考 id 的槽位成员 + 参考来源节点。"""
    return _canvas(
        [
            {
                "id": MAIN_NODE_ID,
                "type": "image",
                "groupId": GROUP_ID,
                "positions": {"freeform": {"x": 0, "y": 0}},
            },
            {
                "id": SPLIT_NODE_ID,
                "type": "image",
                "groupId": GROUP_ID,
                "round": 1,
                "size": {"width": 100, "height": 80},
                "positions": {},
                "data": {"referenceImageIds": [REFERENCE_SOURCE_ID]},
            },
            {
                "id": REFERENCE_SOURCE_ID,
                "type": "image",
                "positions": {"freeform": {"x": 0, "y": 500}},
            },
        ]
    )


def _persisted_canvas(tmp_path: Path) -> dict:
    return json.loads((tmp_path / "canvas.json").read_text("utf-8"))


def test_拆子图路由_回_200_而不是_201(read_client: TestClient, tmp_path: Path):
    _seed(read_client, _group_canvas())

    response = read_client.post(
        "/api/canvas/split-sub-images",
        json={"nodeId": MAIN_NODE_ID, "imageIds": [SPLIT_NODE_ID]},
    )

    assert response.status_code == 200
    # 返回体**只有这两个键**。
    assert response.json() == {"splitNodeIds": [SPLIT_NODE_ID], "removed": 1}
    detached = next(
        node
        for node in _persisted_canvas(tmp_path)["nodes"]
        if node["id"] == SPLIT_NODE_ID
    )
    assert "groupId" not in detached and "round" not in detached
    assert detached["meta"] == {"hidden": False}
    assert detached["positions"] == {"freeform": {"x": FIRST_DETACHED_X, "y": 0}}


def test_拆子图路由_补出来的参考边没有丢(read_client: TestClient, tmp_path: Path):
    """拆完画布上**该多出一条边**。

    Why 拿落盘的那份断言、又拿 GET 回来的那份断言：落盘证明边进了权威文件，
    GET 证明它没有在**读侧归一化**那一段被吃掉（两边读的是不同代码路径）。
    """
    _seed(read_client, _group_canvas())

    read_client.post(
        "/api/canvas/split-sub-images",
        json={"nodeId": MAIN_NODE_ID, "imageIds": [SPLIT_NODE_ID]},
    )

    assert [
        (edge["source"], edge["target"]) for edge in _persisted_canvas(tmp_path)["edges"]
    ] == [(REFERENCE_SOURCE_ID, SPLIT_NODE_ID)]
    assert [
        (edge["source"], edge["target"])
        for edge in read_client.get("/api/canvas").json()["edges"]
    ] == [(REFERENCE_SOURCE_ID, SPLIT_NODE_ID)]


def test_拆子图路由_没匹配上时回空名单且不碰画布(
    read_client: TestClient, tmp_path: Path
):
    """一个目标都认不出 → 200 + 空名单。

    Why 200 而不是 404：这条路是**正常返回**一个空结果，只在服务端记一条日志
    ——用户点了"拆开"却什么都没发生，客户端拿到的是"成功但没拆成"。
    """
    _seed(read_client, _group_canvas())
    before = (tmp_path / "canvas.json").read_bytes()

    response = read_client.post(
        "/api/canvas/split-sub-images",
        json={"nodeId": MAIN_NODE_ID, "imageIds": ["画布上没有这个图"]},
    )

    assert response.status_code == 200
    assert response.json() == {"splitNodeIds": [], "removed": 0}
    assert (tmp_path / "canvas.json").read_bytes() == before


def test_拆子图路由_形状不对回_400(read_client: TestClient):
    """校验与控制器同一文案、同一判据——**400 + `必须提供 nodeId 与非空的 imageIds[]`**。

    Why 400 而不是 409：这三句是**路由层**的手工校验，回的是请求形状错误；
    而 409 是**第一道闸**（保存路径）的合约码，一个请求形状错误借用它会把渲染端的
    "保存被拒 → 走恢复流程"那条路带出来（`parseCanvasSaveRejection` 认的就是它）。
    同文件另两条 POST 的形状失败同样是 400（走声明式入参模型 + 入参闸，见那两条的测试）。
    """
    for bad in (
        {},
        {"nodeId": MAIN_NODE_ID},
        {"imageIds": [SPLIT_NODE_ID]},
        {"nodeId": "", "imageIds": [SPLIT_NODE_ID]},
        {"nodeId": MAIN_NODE_ID, "imageIds": []},
        {"nodeId": MAIN_NODE_ID, "imageIds": SPLIT_NODE_ID},
    ):
        response = read_client.post("/api/canvas/split-sub-images", json=bad)
        assert response.status_code == 400, bad
        assert response.json()["message"] == "必须提供 nodeId 与非空的 imageIds[]"


def test_拆子图路由_非法_JSON_回_400(read_client: TestClient):
    response = read_client.post(
        "/api/canvas/split-sub-images",
        content=b"{not json",
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_JSON"


def test_拆子图路由_校验失败不碰画布(read_client: TestClient, tmp_path: Path):
    # 形状错误是在路由层就返回的：连服务都没进，更不该动权威文件。
    # Why 连状态码一起断言：只断言"画布没变"，路由不存在时（404）也照样绿——
    # 那条断言就变成了空话。
    _seed(read_client, _group_canvas())
    before = (tmp_path / "canvas.json").read_bytes()

    response = read_client.post("/api/canvas/split-sub-images", json={"nodeId": MAIN_NODE_ID})

    assert response.status_code == 400
    assert (tmp_path / "canvas.json").read_bytes() == before


# ── POST /api/canvas/media-node ────────────────────────────────────
#
# 三段各管一段：
# - 路由层：**一行校验都没有**，只把四个字段转发给服务；
# - 服务层（写服务 → 画布服务）：查资产、类型闸、幂等去重、建节点；
# - 路由注册：**显式声明 `status_code=201`**（框架默认 POST 是 200）；
#   本文件其余显式 201 的 POST 同款，不是某一条独有。
#
# 入参走声明式入参模型 + 入参闸：
#   assetPath      必填非空字符串
#   position       可选、嵌套对象 → `x` / `y` 各要求整数
#   sourceNodeIds  可选、字符串数组——**没有 min 1**
#   allowDuplicate 可选、布尔
# 校验失败 = **400**，与另两条 POST 同形态。
#
# ⚠️ 成功那一路在本文件里**只能靠替身**：资产行的来源是 vault，而 vault 还没落地
# （`service.media_node_deps` 回的是空表），空 vault 上的诚实行为是 404。
# 建节点的行为契约钉在 `tests/canvas/test_media_node.py` 与
# `tests/canvas/test_service.py`；这里钉的是**接线**与**出网形状**。

MEDIA_ASSET_PATH = "media/one.png"


def test_媒体节点路由_资产没入过库回_404(read_client: TestClient):
    """空 vault（vault 还没落地）→ 404 `ASSET_NOT_TRACKED`。

    Why 是 404 而不是"编一个资产出来"：这一层只有"按路径查资产"一句，
    查不到就拒。空 vault 上这条路由**应该**什么都摆不出来。
    """
    response = read_client.post(
        "/api/canvas/media-node", json={"assetPath": MEDIA_ASSET_PATH}
    )

    assert response.status_code == 404
    assert response.json()["code"] == "ASSET_NOT_TRACKED"
    assert MEDIA_ASSET_PATH in response.json()["message"]


def test_媒体节点路由_成功回_201_且四个字段原样出网(
    read_client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """成功那一路的**状态码与出网形状**。

    Why 201：这条路由显式声明 `status_code=201`——与 `nodes/detail`、
    `nodes/delete` 同款。与 `split-sub-images` 的 200 对照着看：
    那条没有声明 `status_code`，按框架 POST 默认回 200。
    """
    service = read_client.app.state.canvas_service  # type: ignore[attr-defined]

    async def fake_create_media_node(asset_path: str, **kwargs: object) -> dict:
        return {
            "nodeId": "n-new",
            "assetId": "asset-1",
            "assetType": "image",
            "reused": False,
        }

    monkeypatch.setattr(service, "create_media_node", fake_create_media_node)

    response = read_client.post(
        "/api/canvas/media-node", json={"assetPath": MEDIA_ASSET_PATH}
    )

    assert response.status_code == 201
    assert response.json() == {
        "nodeId": "n-new",
        "assetId": "asset-1",
        "assetType": "image",
        "reused": False,
    }


def test_媒体节点路由_四个入参原样交给服务层(
    read_client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """路由层**一行判据都没有**——四个字段直进直出。

    Why 钉入参：路由把 `allowDuplicate` 写成常量、或把 `position` 吃掉，
    在"成功回 201"这一句上是看不出来的。vault 落地之前，这一层剩下的价值
    就是把**接线**钉死。
    """
    service = read_client.app.state.canvas_service  # type: ignore[attr-defined]
    calls: list[dict] = []

    async def spy(asset_path: str, **kwargs: object) -> dict:
        calls.append({"asset_path": asset_path, **kwargs})
        return {"nodeId": "n-new", "assetId": "a1", "assetType": "image", "reused": True}

    monkeypatch.setattr(service, "create_media_node", spy)

    read_client.post(
        "/api/canvas/media-node",
        json={
            "assetPath": MEDIA_ASSET_PATH,
            "position": {"x": 3, "y": 4},
            "sourceNodeIds": ["src"],
            "allowDuplicate": True,
        },
    )

    assert len(calls) == 1
    assert calls[0]["asset_path"] == MEDIA_ASSET_PATH
    assert calls[0]["position"] == {"x": 3, "y": 4}
    assert calls[0]["source_node_ids"] == ["src"]
    assert calls[0]["allow_duplicate"] is True
    # deps 由服务自己造（vault 没落地时是空表），**不是**从 body 里来的。
    assert "deps" in calls[0]


def test_媒体节点路由_position_为_null_等于没给(
    read_client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """可选字段对 `null` 与"键不在"一视同仁——都跳过校验。

    到了服务层就是 `None`，与"键不在"同形：两条都落进"自己算一个位置"那一格。
    """
    service = read_client.app.state.canvas_service  # type: ignore[attr-defined]
    calls: list[dict] = []

    async def spy(asset_path: str, **kwargs: object) -> dict:
        calls.append(kwargs)
        return {"nodeId": "n", "assetId": "a", "assetType": "image", "reused": False}

    monkeypatch.setattr(service, "create_media_node", spy)

    response = read_client.post(
        "/api/canvas/media-node", json={"assetPath": MEDIA_ASSET_PATH, "position": None}
    )

    assert response.status_code == 201
    assert calls[0]["position"] is None


def test_媒体节点路由_assetPath_形状不对回_400(read_client: TestClient):
    """必填非空字符串——缺、空串、非字符串都拒。

    ⚠️ 空白串（`"   "`）**放行**：非空判据只管 `""`。别"顺手"改成 `.strip()`。
    """
    for bad in ({}, {"assetPath": ""}, {"assetPath": 7}, {"assetPath": None}, {"assetPath": ["a"]}):
        response = read_client.post("/api/canvas/media-node", json=bad)
        assert response.status_code == 400, bad
        assert response.json()["code"] == "INVALID_REQUEST", bad


def test_媒体节点路由_assetPath_只由空白组成时仍然放行_交给查资产那一步(
    read_client: TestClient,
):
    """`IsNotEmpty` 判的是**长度**，不是"有没有内容"——`"   "` 长度为 3，过。

    于是它一路走到 vault 查询，得到 404。这一格与上面那条 400 是**两种**结果。
    """
    response = read_client.post("/api/canvas/media-node", json={"assetPath": "   "})

    assert response.status_code == 404
    assert response.json()["code"] == "ASSET_NOT_TRACKED"


def test_媒体节点路由_position_必须是整数对(read_client: TestClient):
    """嵌套位置对象的 `x` / `y` 都要求整数。

    Why `{"x": 1}` 也算坏形状：`y` 缺席时整数判据拿到"没有值"，判假——
    "可选"只挂在 `position` 那一个字段上，**不往嵌套里传**。
    """
    for bad in (
        {"x": 1},
        {"x": 1.5, "y": 0},
        {"x": "1", "y": 0},
        {"x": 1, "y": None},
        {},
        [1, 2],
        "1,2",
        5,
    ):
        response = read_client.post(
            "/api/canvas/media-node", json={"assetPath": MEDIA_ASSET_PATH, "position": bad}
        )
        assert response.status_code == 400, bad
        assert response.json()["code"] == "INVALID_REQUEST", bad


def test_媒体节点路由_position_整数写成小数也认(read_client: TestClient):
    """JSON 里的 `2.0` 解析成 JS 的 `2`——`Number.isInteger(2.0)` 为**真**（只有一种数字类型）。

    Python 的 `isinstance(2.0, int)` 为假，照类型直接判会把合法值挡在门外。
    """
    response = read_client.post(
        "/api/canvas/media-node",
        json={"assetPath": MEDIA_ASSET_PATH, "position": {"x": 2.0, "y": 0}},
    )

    assert response.status_code == 404, "形状该放行，落到查资产那一步"


def test_媒体节点路由_sourceNodeIds_必须是字符串数组(read_client: TestClient):
    """字符串数组（每一项都必须是字符串）。

    ⚠️ **没有"至少一条"的约束**——空数组是合法入参（与 `nodes/delete`
    要求至少一条相反，那一条见它的测试）。
    """
    for bad in ([1, 2], ["a", 2], "src", {"id": "src"}, 5):
        response = read_client.post(
            "/api/canvas/media-node",
            json={"assetPath": MEDIA_ASSET_PATH, "sourceNodeIds": bad},
        )
        assert response.status_code == 400, bad
        assert response.json()["code"] == "INVALID_REQUEST", bad

    empty = read_client.post(
        "/api/canvas/media-node",
        json={"assetPath": MEDIA_ASSET_PATH, "sourceNodeIds": []},
    )
    assert empty.status_code == 404, "空数组是合法形状，该落到查资产那一步"


def test_媒体节点路由_allowDuplicate_必须是布尔(read_client: TestClient):
    """布尔字段——`1` 与 `"true"` 都不是布尔。"""
    for bad in (1, "true", "yes", 0, []):
        response = read_client.post(
            "/api/canvas/media-node",
            json={"assetPath": MEDIA_ASSET_PATH, "allowDuplicate": bad},
        )
        assert response.status_code == 400, bad
        assert response.json()["code"] == "INVALID_REQUEST", bad


def test_媒体节点路由_锚点路径回_500(read_client: TestClient):
    """锚点要物化，那套东西本仓库没有——**响亮地失败**，不退回一个指错方向的 404。"""
    response = read_client.post(
        "/api/canvas/media-node", json={"assetPath": ".stardust/project-assets/a.png"}
    )

    assert response.status_code == 500
    assert response.json()["code"] == "PROJECT_ASSET_ANCHOR_UNAVAILABLE"


def test_媒体节点路由_非法_JSON_回_400(read_client: TestClient):
    response = read_client.post(
        "/api/canvas/media-node",
        content=b"{not json",
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_JSON"


def test_媒体节点路由_形状错误不碰画布(read_client: TestClient, tmp_path: Path):
    _seed(read_client, _canvas([_node("n1")]))
    before = (tmp_path / "canvas.json").read_bytes()

    response = read_client.post("/api/canvas/media-node", json={"assetPath": ""})

    assert response.status_code == 400
    assert (tmp_path / "canvas.json").read_bytes() == before


# ── POST /api/canvas/file-node ─────────────────────────────────────
#
# 三段各管一段：
# - 路由层：**一行校验都没有**，把七个字段转发给写服务；
# - 服务层：建文件节点；
# - 路由注册：**显式声明 `status_code=201`**（框架默认 POST 是 200）。
#
# 入参走声明式入参模型 + 入参闸。前四个字段与 media-node **完全相同**，
# 多出来三个：
#   viewMode  可选、只收 `["card","preview"]`
#   width     可选、按 `Number()` 转成数之后要求整数且 `1 <= width <= 8192`
#   height    同上
# 校验失败 = **400**，与另三条 POST 同形态。
#
# ⚠️ 成功那一路在本文件里同样**只能靠替身**（vault 还没落地）。建节点与升级形状的
# 行为契约钉在 `tests/canvas/test_file_node.py` 与 `tests/canvas/test_service.py`；
# 这里钉的是**接线**与**出网形状**。

FILE_ASSET_PATH = "docs/report.pdf"


def test_文件节点路由_资产没入过库回_404(read_client: TestClient):
    """空 vault → 404 `ASSET_NOT_TRACKED`。

    与 media-node 那条 404 **同码不同词**：这里说的是 `请先把该文件导入或上传到`。
    """
    response = read_client.post(
        "/api/canvas/file-node", json={"assetPath": FILE_ASSET_PATH}
    )

    assert response.status_code == 404
    assert response.json()["code"] == "ASSET_NOT_TRACKED"
    assert "请先把该文件导入或上传到" in response.json()["message"]


def test_文件节点路由_成功回_201_且六个字段原样出网(
    read_client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """成功那一路的**状态码与出网形状**。"""
    service = read_client.app.state.canvas_service  # type: ignore[attr-defined]

    async def fake_create_file_node(asset_path: str, **kwargs: object) -> dict:
        return {
            "nodeId": "n-new",
            "assetId": "asset-1",
            "fileType": "pdf",
            "viewMode": "card",
            "size": {"width": 350, "height": 76},
            "reused": False,
        }

    monkeypatch.setattr(service, "create_file_node", fake_create_file_node)

    response = read_client.post(
        "/api/canvas/file-node", json={"assetPath": FILE_ASSET_PATH}
    )

    assert response.status_code == 201
    assert response.json() == {
        "nodeId": "n-new",
        "assetId": "asset-1",
        "fileType": "pdf",
        "viewMode": "card",
        "size": {"width": 350, "height": 76},
        "reused": False,
    }


def test_文件节点路由_告警随响应出网(read_client: TestClient, monkeypatch: pytest.MonkeyPatch):
    """结果里有告警时，响应里才有 `warnings` 这个键。

    这条告警是**给调用方看的**（换成 preview 就好），卡在服务端日志里等于让它永远不知道。
    """
    service = read_client.app.state.canvas_service  # type: ignore[attr-defined]

    async def fake_create_file_node(asset_path: str, **kwargs: object) -> dict:
        return {
            "nodeId": "n-new",
            "assetId": "asset-1",
            "fileType": "pdf",
            "viewMode": "card",
            "size": {"width": 350, "height": 76},
            "reused": False,
            "warnings": ["width/height ignored in card mode"],
        }

    monkeypatch.setattr(service, "create_file_node", fake_create_file_node)

    response = read_client.post(
        "/api/canvas/file-node", json={"assetPath": FILE_ASSET_PATH}
    )

    assert response.json()["warnings"] == ["width/height ignored in card mode"]


def test_文件节点路由_七个入参原样交给服务层(
    read_client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """路由层**一行判据都没有**——七个字段直进直出。"""
    service = read_client.app.state.canvas_service  # type: ignore[attr-defined]
    calls: list[dict] = []

    async def spy(asset_path: str, **kwargs: object) -> dict:
        calls.append({"asset_path": asset_path, **kwargs})
        return {
            "nodeId": "n",
            "assetId": "a",
            "fileType": "pdf",
            "viewMode": "preview",
            "size": {"width": 1, "height": 1},
            "reused": True,
        }

    monkeypatch.setattr(service, "create_file_node", spy)

    read_client.post(
        "/api/canvas/file-node",
        json={
            "assetPath": FILE_ASSET_PATH,
            "position": {"x": 3, "y": 4},
            "sourceNodeIds": ["src"],
            "allowDuplicate": True,
            "viewMode": "preview",
            "width": 900,
            "height": 600,
        },
    )

    assert len(calls) == 1
    assert calls[0]["asset_path"] == FILE_ASSET_PATH
    assert calls[0]["position"] == {"x": 3, "y": 4}
    assert calls[0]["source_node_ids"] == ["src"]
    assert calls[0]["allow_duplicate"] is True
    assert calls[0]["view_mode"] == "preview"
    assert calls[0]["width"] == 900
    assert calls[0]["height"] == 600
    # deps 由服务自己造（vault 没落地时是空表），**不是**从 body 里来的。
    assert "deps" in calls[0]


def test_文件节点路由_前四个字段的约束与媒体节点逐字相同(
    read_client: TestClient,
):
    """两套入参的前四个字段约束完全相同，
    所以**别的字段的坏形状**在这里也必须是一模一样的 400。"""
    for bad in (
        {},
        {"assetPath": ""},
        {"assetPath": 7},
        {"assetPath": FILE_ASSET_PATH, "position": {"x": 1.5, "y": 0}},
        {"assetPath": FILE_ASSET_PATH, "position": {"x": 1}},
        {"assetPath": FILE_ASSET_PATH, "sourceNodeIds": [1, 2]},
        {"assetPath": FILE_ASSET_PATH, "sourceNodeIds": "src"},
        {"assetPath": FILE_ASSET_PATH, "allowDuplicate": 1},
        {"assetPath": FILE_ASSET_PATH, "allowDuplicate": "true"},
    ):
        response = read_client.post("/api/canvas/file-node", json=bad)
        assert response.status_code == 400, bad
        assert response.json()["code"] == "INVALID_REQUEST", bad


def test_文件节点路由_空白串_assetPath_仍然放行(read_client: TestClient):
    """非空判的是**长度**——与 media-node 同一格。"""
    response = read_client.post("/api/canvas/file-node", json={"assetPath": "   "})

    assert response.status_code == 404
    assert response.json()["code"] == "ASSET_NOT_TRACKED"


def test_文件节点路由_viewMode_必须是_card_或_preview(read_client: TestClient):
    """只收 `["card","preview"]`——不是"字符串就行"。"""
    for bad in ("CARD", "full", "", "list", True, 1, ["card"]):
        response = read_client.post(
            "/api/canvas/file-node",
            json={"assetPath": FILE_ASSET_PATH, "viewMode": bad},
        )
        assert response.status_code == 400, bad
        assert response.json()["code"] == "INVALID_REQUEST", bad


def test_文件节点路由_viewMode_为_null_等于没给(
    read_client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """可选字段对 `null` 与"键不在"一视同仁。"""
    service = read_client.app.state.canvas_service  # type: ignore[attr-defined]
    calls: list[dict] = []

    async def spy(asset_path: str, **kwargs: object) -> dict:
        calls.append(kwargs)
        return {"nodeId": "n", "assetId": "a", "fileType": "pdf", "viewMode": "card",
                "size": {"width": 1, "height": 1}, "reused": False}

    monkeypatch.setattr(service, "create_file_node", spy)

    response = read_client.post(
        "/api/canvas/file-node",
        json={"assetPath": FILE_ASSET_PATH, "viewMode": None, "width": None, "height": None},
    )

    assert response.status_code == 201
    assert calls[0]["view_mode"] is None
    assert calls[0]["width"] is None
    assert calls[0]["height"] is None


def test_文件节点路由_宽高越界或不是整数时回_400(read_client: TestClient):
    """整数且 `1 <= 值 <= 8192`。

    ⚠️ 边界是**闭区间**：1 与 8192 都放行，0 与 8193 都拒。
    """
    for bad in (0, -1, 8193, 1.5, {}, [1, 2], "abc", ""):
        for field in ("width", "height"):
            response = read_client.post(
                "/api/canvas/file-node",
                json={"assetPath": FILE_ASSET_PATH, field: bad},
            )
            assert response.status_code == 400, (field, bad)
            assert response.json()["code"] == "INVALID_REQUEST", (field, bad)


def test_文件节点路由_宽高是数字字符串时放行(
    read_client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """数字转换先于整数校验——所以 `"800"` 转成 `800` 之后再过整数判据，**过**。

    Why 这条不能省：把转换这一步漏掉，一个表单式客户端送来的 `"800"` 会被 400 挡掉，
    而正确行为是照收。落到服务层的必须是**转好之后的数**，不是原样的字符串。
    """
    service = read_client.app.state.canvas_service  # type: ignore[attr-defined]
    calls: list[dict] = []

    async def spy(asset_path: str, **kwargs: object) -> dict:
        calls.append(kwargs)
        return {"nodeId": "n", "assetId": "a", "fileType": "pdf", "viewMode": "preview",
                "size": {"width": 1, "height": 1}, "reused": False}

    monkeypatch.setattr(service, "create_file_node", spy)

    response = read_client.post(
        "/api/canvas/file-node",
        json={"assetPath": FILE_ASSET_PATH, "width": "800", "height": "600"},
    )

    assert response.status_code == 201
    assert calls[0]["width"] == 800
    assert calls[0]["height"] == 600


def test_文件节点路由_宽高的闭区间两端都放行(read_client: TestClient):
    """`Min(1)` 与 `Max(8192)` 都是**含端点**的——1 与 8192 是合法值。

    它们会落到服务层，在空 vault 上得到 404（而不是 400）——这一格用来把
    "边界值被当成越界"这种错钉住。
    """
    for good in (1, 8192):
        response = read_client.post(
            "/api/canvas/file-node",
            json={"assetPath": FILE_ASSET_PATH, "width": good},
        )
        assert response.status_code == 404, good


def test_文件节点路由_锚点路径回_500(read_client: TestClient):
    response = read_client.post(
        "/api/canvas/file-node", json={"assetPath": ".stardust/project-assets/a.pdf"}
    )

    assert response.status_code == 500
    assert response.json()["code"] == "PROJECT_ASSET_ANCHOR_UNAVAILABLE"


def test_文件节点路由_非法_JSON_回_400(read_client: TestClient):
    response = read_client.post(
        "/api/canvas/file-node",
        content=b"{not json",
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_JSON"


def test_文件节点路由_形状错误不碰画布(read_client: TestClient, tmp_path: Path):
    _seed(read_client, _canvas([_node("n1")]))
    before = (tmp_path / "canvas.json").read_bytes()

    response = read_client.post(
        "/api/canvas/file-node", json={"assetPath": FILE_ASSET_PATH, "width": 0}
    )

    assert response.status_code == 400
    assert (tmp_path / "canvas.json").read_bytes() == before


# ── POST /api/canvas/add-node ──────────────────────────────────────
#
# 三段各管一段：
# - 路由层：**一行校验都没有**——按 id 查资产、转发给加节点服务、回 `{ok, nodeId}`；
# - 服务层：按资产建节点；
# - 路由注册：**显式声明 `status_code=201`**（框架默认 POST 是 200）。
#
# ⚠️ 这条曾被当成"遗留路由"，但**它是活的**：渲染端有七处调用，
# HTTP 客户端方法也在用。
#
# 入参走声明式入参模型 + 入参闸：
#   assetId       必填非空字符串
#   position      可选、嵌套对象 → `x` / `y` 各要求**数字**
#                 ——**不是整数**（media-node 那条才是整数）
#   sourceNodeId  可选字符串——**不要求非空**
#   replaceNodeId 同上
#   targetNodeId  同上
# 校验失败 = **400**，与另四条 POST 同形态。
#
# ⚠️ 成功那一路在本文件里同样**只能靠替身**（vault 还没落地）。建节点的行为契约钉在
# `tests/canvas/test_media_node.py` 与 `tests/canvas/test_service.py`；这里钉的是
# **接线**与**出网形状**。

ADD_ASSET_ID = "asset-add-1"


def test_加节点路由_空_vault_回_404(read_client: TestClient):
    """按 id 查不到资产那一行 → 404。

    ⚠️ 与 media-node / file-node 的 404 **同码不同词**：那两条说的是路径，
    这一条说的是 id（`Asset not found: X`）。
    """
    response = read_client.post("/api/canvas/add-node", json={"assetId": ADD_ASSET_ID})

    assert response.status_code == 404
    assert response.json()["code"] == "ASSET_NOT_FOUND"
    assert ADD_ASSET_ID in response.json()["message"]


def test_加节点路由_成功回_201_且只有_ok_与_nodeId_两个键(
    read_client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """成功体只有 `{ ok: true, nodeId }` 两个键。

    Why 201：这条路由显式声明 `status_code=201`——与 `media-node`、
    `file-node` 同款。
    """
    service = read_client.app.state.canvas_service  # type: ignore[attr-defined]

    async def fake_create_add_node(asset_id: str, **kwargs: object) -> dict:
        return {"ok": True, "nodeId": "n-new"}

    monkeypatch.setattr(service, "create_add_node", fake_create_add_node)

    response = read_client.post("/api/canvas/add-node", json={"assetId": ADD_ASSET_ID})

    assert response.status_code == 201
    assert response.json() == {"ok": True, "nodeId": "n-new"}


def test_加节点路由_五个入参原样交给服务层(
    read_client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """路由层**一行判据都没有**——assetId / position /
    sourceNodeId / replaceNodeId / targetNodeId 五个字段直进直出。

    Why 钉入参：路由把某个字段吃掉、或把 `replaceNodeId` 当成 `sourceNodeId`，
    在"成功回 201"那一句上完全看不出来。vault 落地之前，这一层剩下的价值就是把
    **接线**钉死。
    """
    service = read_client.app.state.canvas_service  # type: ignore[attr-defined]
    calls: list[dict] = []

    async def spy(asset_id: str, **kwargs: object) -> dict:
        calls.append({"asset_id": asset_id, **kwargs})
        return {"ok": True, "nodeId": "n-new"}

    monkeypatch.setattr(service, "create_add_node", spy)

    read_client.post(
        "/api/canvas/add-node",
        json={
            "assetId": ADD_ASSET_ID,
            "position": {"x": 3, "y": 4},
            "sourceNodeId": "src",
            "replaceNodeId": "ph-1",
            "targetNodeId": "video-1",
        },
    )

    assert len(calls) == 1
    assert calls[0]["asset_id"] == ADD_ASSET_ID
    assert calls[0]["position"] == {"x": 3, "y": 4}
    assert calls[0]["source_node_id"] == "src"
    assert calls[0]["replace_node_id"] == "ph-1"
    assert calls[0]["target_node_id"] == "video-1"
    # deps 由服务自己造（vault 没落地时是空表），**不是**从 body 里来的。
    assert "deps" in calls[0]


def test_加节点路由_三个可选_id_为空串时原样下传(
    read_client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """三条都是可选字符串，**不要求非空**，所以空串是合法入参。

    空串到了服务层是"没给"（按真值判）——那是服务层的判据，
    路由这一层必须**原样放行**，别在这里提前判成 400。
    """
    service = read_client.app.state.canvas_service  # type: ignore[attr-defined]
    calls: list[dict] = []

    async def spy(asset_id: str, **kwargs: object) -> dict:
        calls.append(kwargs)
        return {"ok": True, "nodeId": "n"}

    monkeypatch.setattr(service, "create_add_node", spy)

    response = read_client.post(
        "/api/canvas/add-node",
        json={"assetId": ADD_ASSET_ID, "sourceNodeId": "", "replaceNodeId": "", "targetNodeId": ""},
    )

    assert response.status_code == 201
    assert calls[0]["source_node_id"] == ""
    assert calls[0]["replace_node_id"] == ""
    assert calls[0]["target_node_id"] == ""


def test_加节点路由_assetId_形状不对回_400(read_client: TestClient):
    """必填非空字符串——缺、空串、非字符串都拒。

    ⚠️ 空白串（`"   "`）**放行**：非空判的是 `value !== ""`，
    不是"有没有内容"。别"顺手"改成 `.strip()`。
    """
    for bad in ({}, {"assetId": ""}, {"assetId": 7}, {"assetId": None}, {"assetId": ["a"]}):
        response = read_client.post("/api/canvas/add-node", json=bad)
        assert response.status_code == 400, bad
        assert response.json()["code"] == "INVALID_REQUEST", bad


def test_加节点路由_assetId_只由空白组成时仍然放行_交给查资产那一步(
    read_client: TestClient,
):
    response = read_client.post("/api/canvas/add-node", json={"assetId": "   "})

    assert response.status_code == 404
    assert response.json()["code"] == "ASSET_NOT_FOUND"


def test_加节点路由_position_是数字对_小数也认(read_client: TestClient):
    """嵌套位置的 `x` / `y` 接受**数字**——**不是整数**。

    与 media-node 的 `position` 正好相反（那条要求整数）：
    用户拖拽落点本来就是小数，这一条收得下。
    """
    for good in ({"x": 1.5, "y": 0}, {"x": 0, "y": -2.25}, {"x": 2.0, "y": 3.0}):
        response = read_client.post(
            "/api/canvas/add-node", json={"assetId": ADD_ASSET_ID, "position": good}
        )
        assert response.status_code == 404, good


def test_加节点路由_position_形状不对回_400(read_client: TestClient):
    """嵌套位置要求 `x` / `y` 都是数字——`{}` 与 `{"x": 1}` 都算坏形状
    （x 与 y 上没有"可选"）。

    `true` 也拒：数字判据的第一句是 `typeof value !== "number"`，
    而 Python 的 `isinstance(True, int)` 为真——照类型直接判会把它放进来。
    """
    for bad in (
        {"x": 1},
        {"x": "1", "y": 0},
        {"x": 1, "y": None},
        {"x": True, "y": 0},
        {"x": None, "y": 0},
        {},
        [1, 2],
        "1,2",
        5,
    ):
        response = read_client.post(
            "/api/canvas/add-node", json={"assetId": ADD_ASSET_ID, "position": bad}
        )
        assert response.status_code == 400, bad
        assert response.json()["code"] == "INVALID_REQUEST", bad


def test_加节点路由_position_里的_NaN_与_Infinity_回_400(read_client: TestClient):
    """数字判据明确拒 `NaN` 与 `±Infinity`。

    这一格**只有 JSON 层拦不住**：Python 的 `json.loads` 默认收 `NaN` / `Infinity`
    字面量（JS 的 `JSON.parse` 直接拒），所以判据必须在这一层补上。
    """
    for body in (
        b'{"assetId": "a1", "position": {"x": NaN, "y": 0}}',
        b'{"assetId": "a1", "position": {"x": Infinity, "y": 0}}',
        b'{"assetId": "a1", "position": {"x": -Infinity, "y": 0}}',
    ):
        response = read_client.post(
            "/api/canvas/add-node",
            content=body,
            headers={"content-type": "application/json"},
        )
        assert response.status_code == 400, body
        assert response.json()["code"] == "INVALID_REQUEST", body


def test_加节点路由_position_为_null_等于没给(
    read_client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """可选字段对 `null` 与"键不在"一视同仁。"""
    service = read_client.app.state.canvas_service  # type: ignore[attr-defined]
    calls: list[dict] = []

    async def spy(asset_id: str, **kwargs: object) -> dict:
        calls.append(kwargs)
        return {"ok": True, "nodeId": "n"}

    monkeypatch.setattr(service, "create_add_node", spy)

    response = read_client.post(
        "/api/canvas/add-node", json={"assetId": ADD_ASSET_ID, "position": None}
    )

    assert response.status_code == 201
    assert calls[0]["position"] is None


def test_加节点路由_三个可选_id_不是字符串就回_400(read_client: TestClient):
    """可选字符串——数字 / 对象 / 表都拒。"""
    for field in ("sourceNodeId", "replaceNodeId", "targetNodeId"):
        for bad in (7, ["a"], {"id": "a"}, True):
            response = read_client.post(
                "/api/canvas/add-node", json={"assetId": ADD_ASSET_ID, field: bad}
            )
            assert response.status_code == 400, (field, bad)
            assert response.json()["code"] == "INVALID_REQUEST", (field, bad)


def test_加节点路由_非法_JSON_回_400(read_client: TestClient):
    response = read_client.post(
        "/api/canvas/add-node",
        content=b"{not json",
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_JSON"


def test_加节点路由_形状错误不碰画布(read_client: TestClient, tmp_path: Path):
    _seed(read_client, _canvas([_node("n1")]))
    before = (tmp_path / "canvas.json").read_bytes()

    response = read_client.post("/api/canvas/add-node", json={"assetId": ""})

    assert response.status_code == 400
    assert (tmp_path / "canvas.json").read_bytes() == before


# ── `POST api/canvas/table-node` ─────────────────────────────────────


def test_表格节点路由_空对象是合法请求(read_client: TestClient, tmp_path: Path):
    """**八个字段全是可选的**。

    所以 `{}` 是合法请求，会建出一张单列空表——对齐 UI 右键"添加表格"的默认。
    给它加一个必填字段就改了入参面。
    """
    response = read_client.post("/api/canvas/table-node", json={})

    assert response.status_code == 201
    body = response.json()
    assert body["created"] is True
    assert body["columnCount"] == 1
    assert body["rowCount"] == 0
    assert body["tablePath"].startswith(".stardust/tables/")
    assert (tmp_path / body["tablePath"]).exists()


def test_表格节点路由_出网形状五个键(read_client: TestClient):
    """出网体固定为 `{nodeId, tablePath, columnCount, rowCount, created}`。"""
    response = read_client.post("/api/canvas/table-node", json={"columns": [{"title": "甲"}]})

    assert response.status_code == 201
    assert list(response.json()) == [
        "nodeId",
        "tablePath",
        "columnCount",
        "rowCount",
        "created",
    ]


def test_表格节点路由_带_nodeId_走改那一支并回_created_假(read_client: TestClient):
    created = read_client.post(
        "/api/canvas/table-node", json={"columns": [{"title": "甲"}]}
    ).json()

    response = read_client.post(
        "/api/canvas/table-node",
        json={"nodeId": created["nodeId"], "columns": [{"title": "乙"}]},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["created"] is False
    assert body["nodeId"] == created["nodeId"]
    assert body["tablePath"] == created["tablePath"]


def test_表格节点路由_nodeId_是空串时走建那一支(
    read_client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """`if (body.nodeId)`——**真值判**，空串等于没给。

    这一格与"字符串字段放行空串"合起来才有意义：入参闸放行空串，
    分岔判据在路由层。
    """
    service = read_client.app.state.canvas_service  # type: ignore[attr-defined]
    calls: list[str] = []

    async def fake_create(**kwargs: object) -> dict:
        calls.append("create")
        return {"nodeId": "n", "tablePath": "t.htable", "columnCount": 1, "rowCount": 0}

    async def fake_replace(node_id: str, **kwargs: object) -> dict:
        calls.append("replace")
        return {"tablePath": "t.htable", "columnCount": 1, "rowCount": 0}

    monkeypatch.setattr(service, "create_table_node", fake_create)
    monkeypatch.setattr(service, "replace_table_node_content", fake_replace)

    response = read_client.post("/api/canvas/table-node", json={"nodeId": ""})

    assert response.status_code == 201
    assert calls == ["create"]
    assert response.json()["created"] is True


def test_表格节点路由_八个入参原样交给服务层(
    read_client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """路由层只有一处逻辑（`nodeId` 分岔），八个字段直进直出。
    把某个字段吃掉在"回 201"上看不出来。"""
    service = read_client.app.state.canvas_service  # type: ignore[attr-defined]
    calls: list[dict] = []

    async def spy(**kwargs: object) -> dict:
        calls.append(kwargs)
        return {"nodeId": "n", "tablePath": "t.htable", "columnCount": 2, "rowCount": 1}

    monkeypatch.setattr(service, "create_table_node", spy)

    payload = {
        "title": "我的表",
        "position": {"x": 1, "y": 2},
        "sourceNodeIds": ["src"],
        "columns": [{"title": "甲", "type": "number", "width": 80, "visible": False}],
        "rows": [{"cells": ["一"]}],
        "filter": {"match": "any", "conditions": [{"columnIndex": 0, "op": "empty"}]},
        "rowHeight": "tall",
    }
    response = read_client.post("/api/canvas/table-node", json=payload)

    assert response.status_code == 201
    assert calls == [
        {
            "title": "我的表",
            "position": {"x": 1, "y": 2},
            "source_node_ids": ["src"],
            "columns": [{"title": "甲", "type": "number", "width": 80, "visible": False}],
            "rows": [{"cells": ["一"]}],
            "table_filter": {"match": "any", "conditions": [{"columnIndex": 0, "op": "empty"}]},
            "row_height": "tall",
        }
    ]


def test_表格节点路由_标题空串合法_去空白之后才进节点(
    read_client: TestClient,
):
    """顶层标题是字符串字段、**不要求非空**——空串是合法入参；
    到了服务层按 `opts.title?.trim()` 的真值判。"""
    response = read_client.post(
        "/api/canvas/table-node", json={"title": "", "columns": [{"title": "甲"}]}
    )

    assert response.status_code == 201
    canvas = read_client.get("/api/canvas").json()
    node = next(n for n in canvas["nodes"] if n["id"] == response.json()["nodeId"])
    assert "title" not in node["data"]


def test_表格节点路由_筛选条件没给_value_时那个键根本不写(
    read_client: TestClient, tmp_path: Path
):
    """★`filter.conditions[].value` 缺席时，`.htable` 里**不能出现 `"value": null`**。

    两层都是 `value: cond.value`，而 `cond.value` 缺席时是 **"没有值"**；
    序列化时**把值为"没有值"的键整个丢掉**。`null` 与"缺键"在 JS 里是两回事，
    在这份落盘字节上也是两回事——这是**本项目自己的约定**（`models.py` 模块头、
    `node_views` / `media_node` / `prune` 的注释）。

    触发面不小：`op: "empty"` / `"notEmpty"` 这类条件**按定义就不需要 `value`**，
    正是最可能不传的那一批。
    """
    response = read_client.post(
        "/api/canvas/table-node",
        json={
            "columns": [{"title": "甲"}],
            "filter": {"match": "all", "conditions": [{"columnIndex": 0, "op": "empty"}]},
        },
    )

    assert response.status_code == 201
    raw = (tmp_path / response.json()["tablePath"]).read_text("utf-8")

    assert '"value": null' not in raw
    assert '"value"' not in raw
    # 同一格里别的东西照旧在（免得"整条条件都没了"也算过）
    assert '"op": "empty"' in raw
    assert '"columnId"' in raw


def test_表格节点路由_显式_null_的_value_照写(read_client: TestClient, tmp_path: Path):
    """反面格：**显式 `null`** 是"给了个 null"，不是"没给"——键要在、值是 `null`。

    这是上一条的对照：显式 `value: null` 的入参得到的正是 `"value": null`。
    """
    response = read_client.post(
        "/api/canvas/table-node",
        json={
            "columns": [{"title": "甲"}],
            "filter": {
                "match": "all",
                "conditions": [{"columnIndex": 0, "op": "empty", "value": None}],
            },
        },
    )

    assert response.status_code == 201
    raw = (tmp_path / response.json()["tablePath"]).read_text("utf-8")

    assert '"value": null' in raw


def test_表格节点路由_列标题空串回_400(read_client: TestClient):
    """`columns[].title` 是必填非空字符串——
    这一格**有**非空要求（与顶层 `title` 不同）。"""
    response = read_client.post("/api/canvas/table-node", json={"columns": [{"title": ""}]})

    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_REQUEST"


def test_表格节点路由_列类型不在三值里回_400(read_client: TestClient):
    response = read_client.post(
        "/api/canvas/table-node", json={"columns": [{"title": "甲", "type": "日期"}]}
    )
    assert response.status_code == 400


def test_表格节点路由_列宽闭区间两端放行(read_client: TestClient):
    """列宽闭区间 `40 <= width <= 2000`。"""
    for width in (39, 2001):
        assert (
            read_client.post(
                "/api/canvas/table-node", json={"columns": [{"title": "甲", "width": width}]}
            ).status_code
            == 400
        ), width
    for width in (40, 2000):
        assert (
            read_client.post(
                "/api/canvas/table-node", json={"columns": [{"title": "甲", "width": width}]}
            ).status_code
            == 201
        ), width


def test_表格节点路由_列可见性随便给(read_client: TestClient):
    """`visible` 那一格**只有"可选"**——`"yes"` 也合法。

    下游按 `=== false` 判，所以它等价于"没给"。这一条钉住
    "别给它补一条类型校验"。
    """
    response = read_client.post(
        "/api/canvas/table-node", json={"columns": [{"title": "甲", "visible": "yes"}]}
    )
    assert response.status_code == 201


def test_表格节点路由_行必须有_cells(read_client: TestClient):
    """行的 `cells` 是**必填**（不是可选字段）。"""
    assert read_client.post("/api/canvas/table-node", json={"rows": [{}]}).status_code == 400
    assert (
        read_client.post("/api/canvas/table-node", json={"rows": [{"cells": "x"}]}).status_code
        == 400
    )
    assert (
        read_client.post("/api/canvas/table-node", json={"rows": [{"cells": []}]}).status_code
        == 201
    )


def test_表格节点路由_筛选形状不对回_400(read_client: TestClient):
    bad_filters = [
        {"conditions": []},  # 缺 match
        {"match": "some", "conditions": []},  # match 不在两值里
        {"match": "all"},  # 缺 conditions
        {"match": "all", "conditions": [{"op": "empty"}]},  # 缺 columnIndex
        {"match": "all", "conditions": [{"columnIndex": -1, "op": "empty"}]},  # 负数
        {"match": "all", "conditions": [{"columnIndex": 0, "op": "like"}]},  # op 不在十值里
    ]
    for bad_filter in bad_filters:
        response = read_client.post("/api/canvas/table-node", json={"filter": bad_filter})
        assert response.status_code == 400, bad_filter


def test_表格节点路由_筛选的值随便给(read_client: TestClient):
    """条件里的 `value` 只有"可选"——对象也行。"""
    response = read_client.post(
        "/api/canvas/table-node",
        json={
            "filter": {
                "match": "all",
                "conditions": [{"columnIndex": 0, "op": "equals", "value": {"a": 1}}],
            }
        },
    )
    assert response.status_code == 201


def test_表格节点路由_行高不在四值里回_400(read_client: TestClient):
    assert (
        read_client.post("/api/canvas/table-node", json={"rowHeight": "huge"}).status_code == 400
    )
    for height in ("low", "medium", "tall", "extraTall"):
        assert (
            read_client.post("/api/canvas/table-node", json={"rowHeight": height}).status_code
            == 201
        ), height


def test_表格节点路由_位置必须是整数对(read_client: TestClient):
    assert (
        read_client.post("/api/canvas/table-node", json={"position": {"x": 1}}).status_code == 400
    )
    assert (
        read_client.post(
            "/api/canvas/table-node", json={"position": {"x": 1.5, "y": 2}}
        ).status_code
        == 400
    )
    assert (
        read_client.post(
            "/api/canvas/table-node", json={"position": {"x": 1, "y": 2}}
        ).status_code
        == 201
    )


def test_表格节点路由_来源节点必须是字符串表(read_client: TestClient):
    assert (
        read_client.post("/api/canvas/table-node", json={"sourceNodeIds": "x"}).status_code == 400
    )
    assert (
        read_client.post("/api/canvas/table-node", json={"sourceNodeIds": [1]}).status_code == 400
    )
    assert (
        read_client.post("/api/canvas/table-node", json={"sourceNodeIds": []}).status_code == 201
    )


def test_表格节点路由_改那一支的四格拒绝码(read_client: TestClient):
    """四格拒绝**顺序与码都固定**。

    节点不在 → 404 `TABLE_NODE_NOT_FOUND`；不是表格 → 400 `NODE_IS_NOT_A_TABLE`；
    没有 tablePath → 404 `TABLE_NODE_MISSING_PATH`；列空 → 400 `TABLE_COLUMNS_REQUIRED`。
    前两格分开的理由：让 MCP 层分清"工具用错了"与"节点没了"。
    """
    missing = read_client.post(
        "/api/canvas/table-node", json={"nodeId": "没有这个", "columns": [{"title": "甲"}]}
    )
    assert missing.status_code == 404
    assert missing.json()["code"] == "TABLE_NODE_NOT_FOUND"


def test_表格节点路由_目标不是表格时回_400(read_client: TestClient):
    _seed(read_client, _canvas([_node("img-1", "image")]))

    wrong_type = read_client.post(
        "/api/canvas/table-node", json={"nodeId": "img-1", "columns": [{"title": "甲"}]}
    )

    assert wrong_type.status_code == 400
    assert wrong_type.json()["code"] == "NODE_IS_NOT_A_TABLE"


def test_表格节点路由_表格节点缺_tablePath_回_404(read_client: TestClient):
    _seed(read_client, _canvas([_node("t-1", "table", data={})]))

    no_path = read_client.post(
        "/api/canvas/table-node", json={"nodeId": "t-1", "columns": [{"title": "甲"}]}
    )

    assert no_path.status_code == 404
    assert no_path.json()["code"] == "TABLE_NODE_MISSING_PATH"


def test_表格节点路由_列空时回_400(read_client: TestClient):
    created = read_client.post("/api/canvas/table-node", json={"columns": [{"title": "甲"}]}).json()

    no_columns = read_client.post(
        "/api/canvas/table-node", json={"nodeId": created["nodeId"], "columns": []}
    )

    assert no_columns.status_code == 400
    assert no_columns.json()["code"] == "TABLE_COLUMNS_REQUIRED"


def test_表格节点路由_改那一支把标题写进画布(read_client: TestClient):
    """改那一支没有渲染端回存这一环，所以直接落盘，与**结果**对齐：改完标题之后
    再读画布，读到的必须是新标题。
    """
    created = read_client.post(
        "/api/canvas/table-node", json={"columns": [{"title": "甲"}], "title": "旧"}
    ).json()

    response = read_client.post(
        "/api/canvas/table-node",
        json={"nodeId": created["nodeId"], "columns": [{"title": "乙"}], "title": "新标题"},
    )

    assert response.status_code == 201
    canvas = read_client.get("/api/canvas").json()
    node = next(n for n in canvas["nodes"] if n["id"] == created["nodeId"])
    assert node["data"]["title"] == "新标题"


def test_表格节点路由_非法_JSON_回_400(read_client: TestClient):
    response = read_client.post(
        "/api/canvas/table-node",
        content=b"{not json",
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_JSON"


def test_表格节点路由_形状错误不碰画布(read_client: TestClient, tmp_path: Path):
    _seed(read_client, _canvas([_node("n1")]))
    before = (tmp_path / "canvas.json").read_bytes()

    response = read_client.post("/api/canvas/table-node", json={"columns": [{"title": ""}]})

    assert response.status_code == 400
    assert (tmp_path / "canvas.json").read_bytes() == before


def test_文本节点路由_出网形状五个键且顺序固定(read_client: TestClient):
    """分支 B 的回执 `{nodeId, assetId, path, contentLength, created}`。"""
    response = read_client.post("/api/canvas/text-node", json={"content": "正文"})

    assert response.status_code == 201
    assert list(response.json()) == [
        "nodeId",
        "assetId",
        "path",
        "contentLength",
        "created",
    ]
    assert response.json()["created"] is True


def test_文本节点路由_内容是码元数不是码点数(read_client: TestClient):
    """`contentLength: body.content.length`——JS 的 `.length` 是

    **UTF-16 码元数**：`"😀".length === 2`，而 Python 的 `len("😀")` 是 1。
    这是这一支独有的口径；改那一支的 `contentLength` 是服务算出来的另一个数。
    """
    response = read_client.post("/api/canvas/text-node", json={"content": "😀"})
    assert response.json()["contentLength"] == 2

    response = read_client.post("/api/canvas/text-node", json={"content": "中文"})
    assert response.json()["contentLength"] == 2


def test_文本节点路由_内容必填且非空(read_client: TestClient):
    """必填非空字符串——空串在**传输层**就被挡。"""
    assert read_client.post("/api/canvas/text-node", json={}).status_code == 400
    assert read_client.post("/api/canvas/text-node", json={"content": ""}).status_code == 400
    assert read_client.post("/api/canvas/text-node", json={"content": 5}).status_code == 400


def test_文本节点路由_全空白的内容放行(read_client: TestClient):
    """非空判的是**长度**（`value !== ""`）——`"   "` 不是空串。"""
    response = read_client.post("/api/canvas/text-node", json={"content": "   "})
    assert response.status_code == 201


def test_文本节点路由_没给_nodeId_时带_mode_回_400_且措辞逐字(read_client: TestClient):
    """没给 `nodeId` 时带 `mode` → `if (body.mode)` 抛 400。

    措辞固定——客户端可能按这句话做分支。
    """
    response = read_client.post(
        "/api/canvas/text-node", json={"content": "正文", "mode": "append"}
    )

    assert response.status_code == 400
    assert response.json()["message"] == (
        "`mode` is only valid when patching an existing node (provide `nodeId`)."
    )


def test_文本节点路由_mode_不在三值里先被_DTO_挡住(read_client: TestClient):
    """`mode` 只收 `["replace","append","prepend"]`，入参闸在
    **路由之前**就跑完了——所以空串、拼错的词都到不了 `if (body.mode)` 那一句。

    换句话说路由里那个真值判，**只会见到三个合法值或"没给"**。
    """
    for bad_mode in ("", "prependx", "REPLACE", 5):
        response = read_client.post(
            "/api/canvas/text-node", json={"content": "正文", "mode": bad_mode}
        )
        assert response.status_code == 400, bad_mode
        assert response.json()["message"] != (
            "`mode` is only valid when patching an existing node (provide `nodeId`)."
        ), bad_mode


def test_文本节点路由_appendSeparator_与_review_也在两值里(read_client: TestClient):
    """`appendSeparator` 与 `review` 各只收两个值——连建那一支也要校验。"""
    for field, bad_value in (("appendSeparator", "space"), ("review", "always")):
        response = read_client.post(
            "/api/canvas/text-node", json={"content": "正文", field: bad_value}
        )
        assert response.status_code == 400, field
    # 合法值照收（建那一支用不到它们，但它们是入参上的字段，与走哪一支无关）。
    assert (
        read_client.post(
            "/api/canvas/text-node",
            json={"content": "正文", "appendSeparator": "none", "review": "suppress"},
        ).status_code
        == 201
    )


def test_文本节点路由_改那一支出网四个键且没有_path(read_client: TestClient):
    """分支 A 的回执 `{nodeId, assetId, contentLength, created}`。

    **没有 `path`**——分支 B 才有那一格。两条出网形状只差这一个键。
    """
    created = read_client.post(
        "/api/canvas/text-node", json={"content": "旧正文", "name": "笔记"}
    ).json()

    response = read_client.post(
        "/api/canvas/text-node", json={"nodeId": created["nodeId"], "content": "新正文"}
    )

    assert response.status_code == 201
    assert list(response.json()) == ["nodeId", "assetId", "contentLength", "created"]
    assert response.json()["created"] is False
    assert response.json()["assetId"] == created["assetId"]
    assert response.json()["contentLength"] == 3


def test_文本节点路由_改那一支的_contentLength_是结果内容的长度(
    read_client: TestClient, tmp_path: Path
):
    """`contentLength: result.contentLength`——**服务算的那个数**，
    量的是**改完之后的内容**，与分支 B 量请求体不是一回事。

    append 模式下两者必然不同：结果还带着旧内容与那个自动换行。
    """
    created = read_client.post(
        "/api/canvas/text-node", json={"content": "旧", "name": "笔记"}
    ).json()

    response = read_client.post(
        "/api/canvas/text-node",
        json={"nodeId": created["nodeId"], "content": "新", "mode": "append"},
    )

    assert (tmp_path / "笔记.md").read_text(encoding="utf-8") == "旧\n新"
    assert response.json()["contentLength"] == 3  # 旧(1) + \n(1) + 新(1)，不是请求体的 1


def test_文本节点路由_三个写入模式都通(read_client: TestClient, tmp_path: Path):
    created = read_client.post(
        "/api/canvas/text-node", json={"content": "中", "name": "笔记"}
    ).json()
    node_id = created["nodeId"]

    read_client.post("/api/canvas/text-node", json={"nodeId": node_id, "content": "尾", "mode": "append"})
    assert (tmp_path / "笔记.md").read_text(encoding="utf-8") == "中\n尾"

    read_client.post("/api/canvas/text-node", json={"nodeId": node_id, "content": "头", "mode": "prepend"})
    assert (tmp_path / "笔记.md").read_text(encoding="utf-8") == "头\n中\n尾"

    read_client.post("/api/canvas/text-node", json={"nodeId": node_id, "content": "换"})
    assert (tmp_path / "笔记.md").read_text(encoding="utf-8") == "换"


def test_文本节点路由_分隔符为_none_时不加换行(read_client: TestClient, tmp_path: Path):
    created = read_client.post(
        "/api/canvas/text-node", json={"content": "中", "name": "笔记"}
    ).json()

    read_client.post(
        "/api/canvas/text-node",
        json={
            "nodeId": created["nodeId"],
            "content": "尾",
            "mode": "append",
            "appendSeparator": "none",
        },
    )

    assert (tmp_path / "笔记.md").read_text(encoding="utf-8") == "中尾"


def test_文本节点路由_内容哈希对不上回_409(read_client: TestClient, tmp_path: Path):
    """CAS 令牌对不上 → **409**。

    本边界的约定是错误体必带码，所以这里补 `TEXT_CONTENT_CONFLICT`。
    """
    created = read_client.post(
        "/api/canvas/text-node", json={"content": "旧正文", "name": "笔记"}
    ).json()
    stale_hash = "0" * 64

    response = read_client.post(
        "/api/canvas/text-node",
        json={
            "nodeId": created["nodeId"],
            "content": "新正文",
            "expectedContentHash": stale_hash,
        },
    )

    assert response.status_code == 409
    assert response.json()["code"] == "TEXT_CONTENT_CONFLICT"
    assert (tmp_path / "笔记.md").read_text(encoding="utf-8") == "旧正文"


def test_文本节点路由_内容哈希对得上就放行(read_client: TestClient):
    import hashlib

    created = read_client.post(
        "/api/canvas/text-node", json={"content": "旧正文", "name": "笔记"}
    ).json()

    response = read_client.post(
        "/api/canvas/text-node",
        json={
            "nodeId": created["nodeId"],
            "content": "新正文",
            "expectedContentHash": hashlib.sha256("旧正文".encode("utf-8")).hexdigest(),
        },
    )

    assert response.status_code == 201


def test_文本节点路由_改那一支的四格拒绝(read_client: TestClient):
    """节点不在 → 404；不是文本 → 400。前两格分开的理由：
    让 MCP 层分清"工具用错了"与"节点没了"。"""
    missing = read_client.post(
        "/api/canvas/text-node", json={"nodeId": "没有这个", "content": "正文"}
    )
    assert missing.status_code == 404
    assert missing.json()["code"] == "TEXT_NODE_NOT_FOUND"

    _seed(read_client, _canvas([_node("t1", "table", data={"tablePath": "x.htable"})]))
    wrong_type = read_client.post(
        "/api/canvas/text-node", json={"nodeId": "t1", "content": "正文"}
    )
    assert wrong_type.status_code == 400
    assert wrong_type.json()["code"] == "NODE_IS_NOT_A_TEXT"


def test_文本节点路由_节点_id_被当成资产_id_去查(read_client: TestClient):
    """资产 id 解析的**第三级兜底**：`"n1"` 这种没有
    `~` 的节点 id 会被当成资产 id 本身。

    所以"节点没有资产引用"这一格**走不到**——它会先落到"vault 里没有这一行"。
    两格都是 404，但**码不同**（客户端按码分支），这条钉住真正会出网的那一个。
    """
    _seed(read_client, _canvas([_node("n1", "text")]))

    response = read_client.post("/api/canvas/text-node", json={"nodeId": "n1", "content": "正文"})

    assert response.status_code == 404
    assert response.json()["code"] == "TEXT_ASSET_NOT_FOUND"


def test_文本节点路由_改完之后复查不到资产引用回_404(
    read_client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """路由侧的**二次查询**：服务返回之后再问一次画布。

    它在我们这里不可达（服务成功就说明解得出 assetId），但码要占住位——打桩驱动。
    这一格与 `TEXT_NODE_NO_ASSET_REFERENCE` 的**措辞与位置都不同**（一在服务内、
    一在路由层），所以是两个码。
    """
    created = read_client.post("/api/canvas/text-node", json={"content": "正文"}).json()
    service = read_client.app.state.canvas_service  # type: ignore[attr-defined]

    async def no_asset(node_id: str) -> None:
        return None

    monkeypatch.setattr(service, "get_node_asset_id", no_asset)

    response = read_client.post(
        "/api/canvas/text-node", json={"nodeId": created["nodeId"], "content": "新正文"}
    )

    assert response.status_code == 404
    assert response.json()["code"] == "TEXT_NODE_MISSING_ASSET_REFERENCE"


def test_文本节点路由_资产行查不到回_404(read_client: TestClient):
    """节点指着一行不存在的资产（vault 里没有）——错误信息为
    `Asset not found for node` → 404。"""
    _seed(read_client, _canvas([_node("n1", "text", assetId="库里没有这个")]))

    response = read_client.post("/api/canvas/text-node", json={"nodeId": "n1", "content": "正文"})

    assert response.status_code == 404
    assert response.json()["code"] == "TEXT_ASSET_NOT_FOUND"


def test_文本节点路由_名字与位置与来源直传服务层(
    read_client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    service = read_client.app.state.canvas_service  # type: ignore[attr-defined]
    calls: list[dict] = []

    async def spy(content: str, **kwargs: object) -> dict:
        calls.append({"content": content, **kwargs})
        return {"nodeId": "n", "assetId": "a", "path": "x.md"}

    monkeypatch.setattr(service, "create_text_node", spy)

    read_client.post(
        "/api/canvas/text-node",
        json={
            "content": "正文",
            "name": "笔记.txt",
            "position": {"x": 3, "y": 4},
            "sourceNodeIds": ["src"],
        },
    )

    assert calls == [
        {
            "content": "正文",
            "name": "笔记.txt",
            "position": {"x": 3, "y": 4},
            "source_node_ids": ["src"],
        }
    ]


def test_文本节点路由_位置与来源形状不对回_400(read_client: TestClient):
    assert (
        read_client.post(
            "/api/canvas/text-node", json={"content": "正文", "position": {"x": 1}}
        ).status_code
        == 400
    )
    assert (
        read_client.post(
            "/api/canvas/text-node", json={"content": "正文", "sourceNodeIds": [1]}
        ).status_code
        == 400
    )
    assert (
        read_client.post(
            "/api/canvas/text-node", json={"content": "正文", "name": 5}
        ).status_code
        == 400
    )


def test_文本节点路由_非法_JSON_回_400(read_client: TestClient):
    response = read_client.post(
        "/api/canvas/text-node",
        content=b"{not json",
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_JSON"


def test_文本节点路由_形状错误不碰画布(read_client: TestClient, tmp_path: Path):
    _seed(read_client, _canvas([_node("n1")]))
    before = (tmp_path / "canvas.json").read_bytes()

    response = read_client.post("/api/canvas/text-node", json={"content": ""})

    assert response.status_code == 400
    assert (tmp_path / "canvas.json").read_bytes() == before


def test_文本节点路由_建出节点且落在工作区根(tmp_path: Path):
    app = create_app(tmp_path / "canvas.json")
    with TestClient(app) as client:
        response = client.post("/api/canvas/text-node", json={"content": "正文", "name": "笔记"})
        canvas = client.get("/api/canvas").json()

    body = response.json()
    assert body["path"] == "笔记.md"
    assert (tmp_path / "笔记.md").read_text(encoding="utf-8") == "正文"
    node = next(n for n in canvas["nodes"] if n["id"] == body["nodeId"])
    assert node["type"] == "text"
    assert node["assetId"] == body["assetId"]


# ── `POST api/canvas/focus` ─────────────────────────────────────────


def test_聚焦路由_按画布分区回两份表(read_client: TestClient):
    _seed(read_client, _canvas([_node("n1"), _node("n2")]))

    response = read_client.post("/api/canvas/focus", json={"nodeIds": ["n2", "没有"]})

    assert response.status_code == 201
    assert response.json() == {"focused": ["n2"], "missing": ["没有"]}


def test_聚焦路由_入参必须是至少一条的字符串表(read_client: TestClient):
    """至少一条的字符串表。

    ⚠️ **空表在传输层就被挡**——所以服务里那个"空表早退"从路由走不到
    （它仍然是服务层的真实行为，用例在 `test_focus_ungroup.py`）。
    """
    assert read_client.post("/api/canvas/focus", json={}).status_code == 400
    assert read_client.post("/api/canvas/focus", json={"nodeIds": []}).status_code == 400
    assert read_client.post("/api/canvas/focus", json={"nodeIds": [1]}).status_code == 400
    assert read_client.post("/api/canvas/focus", json={"nodeIds": "n1"}).status_code == 400


def test_聚焦路由_内边距是零到二之间的数(read_client: TestClient):
    """可选、按 `Number()` 转成数、`0 <= padding <= 2`。

    **收数字不收整数**——`0.5` 合法；数字字符串会被转换。
    """
    for value in (-1, 3):
        assert (
            read_client.post(
                "/api/canvas/focus", json={"nodeIds": ["x"], "padding": value}
            ).status_code
            == 400
        ), value
    assert (
        read_client.post(
            "/api/canvas/focus", json={"nodeIds": ["x"], "padding": 0.5}
        ).status_code
        == 201
    )
    assert (
        read_client.post(
            "/api/canvas/focus", json={"nodeIds": ["x"], "padding": "1"}
        ).status_code
        == 201
    )


def test_聚焦路由_时长是零到五千的整数(read_client: TestClient):
    """可选、按 `Number()` 转成数、整数且 `0 <= duration <= 5000`。"""
    for value in (-1, 5001, 1.5):
        assert (
            read_client.post(
                "/api/canvas/focus", json={"nodeIds": ["x"], "duration": value}
            ).status_code
            == 400
        ), value
    assert (
        read_client.post(
            "/api/canvas/focus", json={"nodeIds": ["x"], "duration": 5000}
        ).status_code
        == 201
    )


# ── `POST api/canvas/ungroup` ───────────────────────────────────────


def test_解组路由_出网三个键(read_client: TestClient):
    """路由层是纯转发，出网体 = `{removed, removedNodeIds, updatedNodes}`。

    ⚠️ 夹具的画布模式是 `freeform`（`_canvas` 的默认），所以组**必须在 freeform 下
    有位置**——否则 `ungroup_in_canvas` 那条前置闸会先把它拒掉（400 incomplete-positions）。
    """
    _seed(
        read_client,
        _canvas(
            [
                _node("g1", "group", positions={"freeform": {"x": 10, "y": 20}}),
                {
                    "id": "c1",
                    "type": "image",
                    "parentId": "g1",
                    "positions": {"freeform": {"x": 1, "y": 2}},
                },
            ]
        ),
    )

    response = read_client.post("/api/canvas/ungroup", json={"groupId": "g1"})

    assert response.status_code == 201
    body = response.json()
    assert list(body) == ["removed", "removedNodeIds", "updatedNodes"]
    assert body["removed"] is True
    assert body["removedNodeIds"] == ["g1"]


def test_解组路由_组不存在时回_removed_假(read_client: TestClient):
    """组不存在时回 `{ removed: false, removedNodeIds: [], updatedNodes: [] }`
    ——**不是 404**。"""
    _seed(read_client, _canvas([_node("n1")]))

    response = read_client.post("/api/canvas/ungroup", json={"groupId": "没有这个"})

    assert response.status_code == 201
    assert response.json() == {"removed": False, "removedNodeIds": [], "updatedNodes": []}


def test_解组路由_缺坐标时回这条结构化_400(read_client: TestClient):
    """缺位置时回结构化 400：`{code, mode, missingNodeIds, availableModes, message}`
    ——**异常体是一个对象**，不是字符串。

    这里**故意**让组只在 `workflow` 下有位置，而画布是 `freeform`（`_canvas` 的默认）
    ——正好撞上那条前置闸。`mode` 回的是**当前**模式、`availableModes` 回的是
    **这个组有位置的那些模式**，两者是不同的东西。
    """
    _seed(
        read_client,
        _canvas([_node("g1", "group", positions={"workflow": {"x": 1, "y": 1}})]),
    )

    response = read_client.post("/api/canvas/ungroup", json={"groupId": "g1"})

    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "incomplete-positions"
    assert body["mode"] == "freeform"
    assert body["missingNodeIds"] == ["g1"]
    assert body["availableModes"] == ["workflow"]
    assert body["message"].startswith("Cannot ungroup g1: group lacks freeform position.")


def test_解组路由_groupId_必填非空(read_client: TestClient):
    assert read_client.post("/api/canvas/ungroup", json={}).status_code == 400
    assert read_client.post("/api/canvas/ungroup", json={"groupId": ""}).status_code == 400
    assert read_client.post("/api/canvas/ungroup", json={"groupId": 5}).status_code == 400


# ── `POST api/canvas/text-node/apply-edits` ──────────────────────────
#
# 与 revert 那条**不是同一个形状**：这一支**不回正文**、成功时多一个 `appliedEdits`、
# 冲突时给"最近匹配"提示（`nearest`）。CAS 对不上也**不抛**——回一个 `status:"conflict"`
# 的正常响应（与 `text-node` 改内容那条抛 409 **刻意不同**）。


def test_应用编辑路由_成功时的出网形状(read_client: TestClient, tmp_path: Path):
    created = _seed_text(read_client, "标题\n正文一\n正文二")
    expected = hashlib.sha256("标题\n正文一\n正文二".encode("utf-8")).hexdigest()

    response = read_client.post(
        "/api/canvas/text-node/apply-edits",
        json={
            "nodeId": created["nodeId"],
            "expectedContentHash": expected,
            "edits": [{"annotationId": "a1", "exact": "正文一", "replacement": "改过"}],
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert list(body) == [
        "requestId",
        "nodeId",
        "status",
        "origin",
        "previousContentHash",
        "contentHash",
        "results",
        "appliedEdits",
    ]
    assert body["status"] == "applied"
    assert body["origin"] == "agent"
    assert body["requestId"].startswith("agent-")
    assert body["previousContentHash"] == expected
    assert body["contentHash"] == hashlib.sha256("标题\n改过\n正文二".encode("utf-8")).hexdigest()
    assert (tmp_path / "笔记.md").read_text(encoding="utf-8") == "标题\n改过\n正文二"
    assert [item["annotationId"] for item in body["appliedEdits"]] == ["a1"]


def test_应用编辑路由_给了_requestId_就是_annotation_来源(read_client: TestClient):
    # `origin = request.requestId ? "annotation" : "agent"`——**真值判**。
    created = _seed_text(read_client, "正文")
    response = read_client.post(
        "/api/canvas/text-node/apply-edits",
        json={
            "requestId": "req-1",
            "editSessionId": "sess-1",
            "nodeId": created["nodeId"],
            "expectedContentHash": hashlib.sha256("正文".encode("utf-8")).hexdigest(),
            "edits": [{"annotationId": "a1", "exact": "正文", "replacement": "改"}],
        },
    )
    body = response.json()
    assert body["origin"] == "annotation"
    assert body["requestId"] == "req-1"
    # `editSessionId` 是**条件键**（`...request.editSessionId ? {...} : {}`）
    assert body["editSessionId"] == "sess-1"


def test_应用编辑路由_occurrence_显式_null_与缺键分岔(read_client: TestClient, tmp_path: Path):
    """★ **`null` ≠ 缺键**：同一份正文、只差 `occurrence` 那一格，`reason` 不同。

    `select_occurrence` 第一行严格判"没给"（不是 `null`），
    `null` 落第二行：`positions[null]` 是 `positions["null"]` ⇒ 取不到 ⇒ 候选多处时
    **`not_found`**；而"没给"那一格回的是 **`ambiguous`**。

    为什么这不只是措辞：`reason` 决定 `attach_conflict_hints` 走哪一支——`ambiguous`
    给"前 5 处出现"、`not_found` 给"去空白重找 / 头尾探针"，**出网的 `nearest` 形状不同**。
    """
    created = _seed_text(read_client, "目标 目标")
    expected = hashlib.sha256("目标 目标".encode("utf-8")).hexdigest()
    base = {
        "nodeId": created["nodeId"],
        "expectedContentHash": expected,
        "edits": [{"annotationId": "a1", "exact": "目标", "replacement": "改"}],
    }

    omitted = read_client.post("/api/canvas/text-node/apply-edits", json=base).json()
    explicit_null = read_client.post(
        "/api/canvas/text-node/apply-edits",
        json={**base, "edits": [dict(base["edits"][0], occurrence=None)]},
    ).json()

    assert omitted["status"] == "conflict"
    assert omitted["results"][0]["reason"] == "ambiguous"
    assert explicit_null["status"] == "conflict"
    assert explicit_null["results"][0]["reason"] == "not_found"


def test_应用编辑路由_显式_null_的_targetIndex_带着键出网(read_client: TestClient):
    """目标索引只在**没给**时才省略那个键。

    显式 `null` 是"给了个 null"，键要在、值是 `null`；缺键才整个键不出现。
    """
    created = _seed_text(read_client, "正文")
    expected = hashlib.sha256("正文".encode("utf-8")).hexdigest()

    def row(edit: dict) -> dict:
        body = read_client.post(
            "/api/canvas/text-node/apply-edits",
            json={
                "nodeId": created["nodeId"],
                "expectedContentHash": expected,
                "edits": [edit],
            },
        ).json()
        return body["results"][0]

    omitted = row({"annotationId": "a1", "exact": "正文", "replacement": "改"})
    explicit_null = row(
        {"annotationId": "a1", "exact": "正文", "replacement": "改", "targetIndex": None}
    )

    assert "targetIndex" not in omitted
    assert "targetIndex" in explicit_null
    assert explicit_null["targetIndex"] is None


def test_应用编辑路由_没给_editSessionId_时那个键不出现(read_client: TestClient):
    created = _seed_text(read_client, "正文")
    response = read_client.post(
        "/api/canvas/text-node/apply-edits",
        json={
            "nodeId": created["nodeId"],
            "expectedContentHash": hashlib.sha256("正文".encode("utf-8")).hexdigest(),
            "edits": [{"annotationId": "a1", "exact": "正文", "replacement": "改"}],
        },
    )
    assert "editSessionId" not in response.json()


def test_应用编辑路由_CAS_对不上时不抛而是回冲突(read_client: TestClient, tmp_path: Path):
    """**这一格与 `text-node` 改内容那条刻意不同**：那边回 409，
    这边回一个正常响应 + `status:"conflict"`（每条 `reason:"version_changed"`）。

    这条路由显式声明 `status_code=201` → **所有**响应都是 **201**（连冲突也是）。
    """
    created = _seed_text(read_client, "正文")
    before = (tmp_path / "笔记.md").read_bytes()

    response = read_client.post(
        "/api/canvas/text-node/apply-edits",
        json={
            "nodeId": created["nodeId"],
            "expectedContentHash": "0" * 64,
            "edits": [{"annotationId": "a1", "exact": "正文", "replacement": "改"}],
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "conflict"
    assert body["results"] == [
        {"annotationId": "a1", "status": "conflict", "reason": "version_changed"}
    ]
    assert "appliedEdits" not in body
    # 冲突时 `contentHash` 回的是**当前**内容的哈希。
    assert body["contentHash"] == body["previousContentHash"]
    assert (tmp_path / "笔记.md").read_bytes() == before


def test_应用编辑路由_锚点冲突时不落盘并给出提示(read_client: TestClient, tmp_path: Path):
    created = _seed_text(read_client, "前\n目标\n后")
    before = (tmp_path / "笔记.md").read_bytes()

    response = read_client.post(
        "/api/canvas/text-node/apply-edits",
        json={
            "nodeId": created["nodeId"],
            "expectedContentHash": hashlib.sha256("前\n目标\n后".encode("utf-8")).hexdigest(),
            "edits": [{"annotationId": "a1", "exact": "  目标  ", "replacement": "改"}],
        },
    )

    body = response.json()
    assert body["status"] == "conflict"
    assert body["results"][0]["reason"] == "not_found"
    # `attach_conflict_hints` 补的"最近匹配"提示。
    assert body["results"][0]["nearest"][0]["sourceExact"] == "目标"
    assert (tmp_path / "笔记.md").read_bytes() == before


def test_应用编辑路由_整批原子_一条冲突全不落地(read_client: TestClient, tmp_path: Path):
    created = _seed_text(read_client, "甲\n乙")
    before = (tmp_path / "笔记.md").read_bytes()

    response = read_client.post(
        "/api/canvas/text-node/apply-edits",
        json={
            "nodeId": created["nodeId"],
            "expectedContentHash": hashlib.sha256("甲\n乙".encode("utf-8")).hexdigest(),
            "edits": [
                {"annotationId": "好", "exact": "甲", "replacement": "改"},
                {"annotationId": "坏", "exact": "没有这段", "replacement": "x"},
            ],
        },
    )

    body = response.json()
    assert body["status"] == "conflict"
    assert [item["status"] for item in body["results"]] == ["applied", "conflict"]
    assert (tmp_path / "笔记.md").read_bytes() == before


def test_应用编辑路由_四格拒绝(read_client: TestClient):
    missing = read_client.post(
        "/api/canvas/text-node/apply-edits",
        json={
            "nodeId": "没有这个",
            "expectedContentHash": "0" * 64,
            "edits": [{"annotationId": "a", "exact": "x", "replacement": "y"}],
        },
    )
    assert missing.status_code == 404
    assert missing.json()["code"] == "TEXT_NODE_NOT_FOUND"

    _seed(read_client, _canvas([_node("t1", "table", data={"tablePath": "x.htable"})]))
    wrong_type = read_client.post(
        "/api/canvas/text-node/apply-edits",
        json={
            "nodeId": "t1",
            "expectedContentHash": "0" * 64,
            "edits": [{"annotationId": "a", "exact": "x", "replacement": "y"}],
        },
    )
    assert wrong_type.status_code == 400
    assert wrong_type.json()["code"] == "NODE_IS_NOT_A_TEXT"
    assert wrong_type.json()["message"] == "Node is not a text node: t1"


def test_应用编辑路由_必填字段(read_client: TestClient):
    created = _seed_text(read_client, "正文")
    node_id = created["nodeId"]
    base = {
        "nodeId": node_id,
        "expectedContentHash": hashlib.sha256("正文".encode("utf-8")).hexdigest(),
        "edits": [{"annotationId": "a", "exact": "正文", "replacement": "x"}],
    }

    for field in ("nodeId", "expectedContentHash", "edits"):
        broken = {key: value for key, value in base.items() if key != field}
        assert (
            read_client.post("/api/canvas/text-node/apply-edits", json=broken).status_code == 400
        ), field

    # 空串在非空判据上是**非法的**（与 revert 那份的 `exact` 不同）。
    assert (
        read_client.post(
            "/api/canvas/text-node/apply-edits", json=dict(base, expectedContentHash="")
        ).status_code
        == 400
    )
    assert (
        read_client.post(
            "/api/canvas/text-node/apply-edits",
            json=dict(base, edits=[{"annotationId": "a", "exact": "", "replacement": "x"}]),
        ).status_code
        == 400
    ), "apply 这份的 exact 有 @IsNotEmpty（与 revert 唯一的差别）"


def test_应用编辑路由_编辑条数也必须在一到一百之间(read_client: TestClient):
    created = _seed_text(read_client, "正文")
    node_id = created["nodeId"]
    digest = hashlib.sha256("正文".encode("utf-8")).hexdigest()
    edit = {"annotationId": "a", "exact": "正文", "replacement": "x"}

    assert (
        read_client.post(
            "/api/canvas/text-node/apply-edits",
            json={"nodeId": node_id, "expectedContentHash": digest, "edits": []},
        ).status_code
        == 400
    )
    assert (
        read_client.post(
            "/api/canvas/text-node/apply-edits",
            json={
                "nodeId": node_id,
                "expectedContentHash": digest,
                "edits": [dict(edit, annotationId=str(i)) for i in range(101)],
            },
        ).status_code
        == 400
    )


# ── `POST api/canvas/text-node/revert-edits` ──────────────────────────


def _seed_text(client: TestClient, content: str, name: str = "笔记") -> dict:
    return client.post("/api/canvas/text-node", json={"content": content, "name": name}).json()


def test_回溯路由_出网五个键且带全文(read_client: TestClient):
    """路由层是**纯转发**，出网体 = 服务返回的五个键。
    与 apply 那支不同：**这一支带全文 `content`**。"""
    created = _seed_text(read_client, "标题\n正文一")

    response = read_client.post(
        "/api/canvas/text-node/revert-edits",
        json={
            "nodeId": created["nodeId"],
            "edits": [{"annotationId": "x1", "exact": "正文一", "replacement": ""}],
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert list(body) == ["nodeId", "status", "contentHash", "content", "results"]
    assert body["status"] == "applied"
    assert body["content"] == "标题\n"
    assert len(body["contentHash"]) == 64


def test_回溯路由_一条失败不影响别的条(read_client: TestClient):
    """**逐条独立**——"全部撤销"不该因为某一段的邻域变了就整批失败。"""
    created = _seed_text(read_client, "甲段落\n乙段落")

    response = read_client.post(
        "/api/canvas/text-node/revert-edits",
        json={
            "nodeId": created["nodeId"],
            "edits": [
                {"annotationId": "好", "exact": "甲段落", "replacement": "改过"},
                {"annotationId": "坏", "exact": "不存在的串", "replacement": "x"},
            ],
        },
    )

    body = response.json()
    assert body["results"] == [
        {"annotationId": "好", "status": "applied"},
        {"annotationId": "坏", "status": "conflict", "reason": "not_found"},
    ]
    # 成功的那些照常落地。
    assert body["content"] == "改过\n乙段落"


def test_回溯路由_部分成功也记_conflict(read_client: TestClient):
    # `appliedCount === request.edits.length ? "applied" : "conflict"`
    created = _seed_text(read_client, "甲段落")
    response = read_client.post(
        "/api/canvas/text-node/revert-edits",
        json={
            "nodeId": created["nodeId"],
            "edits": [
                {"annotationId": "好", "exact": "甲段落", "replacement": ""},
                {"annotationId": "坏", "exact": "没有", "replacement": ""},
            ],
        },
    )
    assert response.json()["status"] == "conflict"


def test_回溯路由_一条都没套上时不写盘(read_client: TestClient, tmp_path: Path):
    created = _seed_text(read_client, "原文")
    before = (tmp_path / "笔记.md").read_bytes()

    response = read_client.post(
        "/api/canvas/text-node/revert-edits",
        json={
            "nodeId": created["nodeId"],
            "edits": [{"annotationId": "x", "exact": "没有这段", "replacement": ""}],
        },
    )

    assert response.status_code == 201
    assert response.json()["status"] == "conflict"
    assert (tmp_path / "笔记.md").read_bytes() == before


def test_回溯路由_阶梯放宽能救回过时的锚(read_client: TestClient, tmp_path: Path):
    """回溯锚的阶梯由严到松：

    prefix 对不上时，放宽到"只留 exact"仍然能定位——前一处回滚会移位
    相邻片段的 prefix/suffix 快照，阶梯就是为了接住这种移位。
    """
    created = _seed_text(read_client, "标题\n正文")

    response = read_client.post(
        "/api/canvas/text-node/revert-edits",
        json={
            "nodeId": created["nodeId"],
            "edits": [
                {
                    "annotationId": "x",
                    "exact": "正文",
                    "prefix": "过时的前缀\n",
                    "replacement": "改过",
                }
            ],
        },
    )

    assert response.json()["results"][0]["status"] == "applied"
    assert (tmp_path / "笔记.md").read_text(encoding="utf-8") == "标题\n改过"


def test_回溯路由_occurrence_null_会多走一级纯基座(read_client: TestClient):
    """★ 第 4 级阶梯在**出网**上留下的痕迹：全梯失败时交出去的是**最后一个变体**的结果。

    `_revert_one_edit` 的 `lastFailure` 取自阶梯的最后一跳。
    `occurrence: null` 时**会**生成第 4 级（纯基座、锚与 occurrence 全丢），
    于是最后一跳是"基座"那一跳：
    没有 occurrence 的那次解析在候选多处时回 **`ambiguous`**（不是 `not_found`）。
    少一级阶梯，交出去的 `reason` 就停在前一跳的 `not_found` 上。

    ⚠️ **这一格是第 4 级唯一可观察的地方**（`occurrence: null` 且两个锚都是空串时）。
    它**不会**把 `conflict` 变成 `applied`：纯基座与"原样"那一跳只差
    `prefix: ""` / `suffix: ""` / `occurrence` 三格，前两格本来就为假、第三格
    取不到时两个变体**都**定位失败（一个 `not_found`、一个 `ambiguous`）；
    候选只有一处时两个变体**都**成功。所以差别落在"最后一个变体是谁"上。
    """
    created = _seed_text(read_client, "目标 目标")

    response = read_client.post(
        "/api/canvas/text-node/revert-edits",
        json={
            "nodeId": created["nodeId"],
            "edits": [
                {
                    "annotationId": "x1",
                    "exact": "目标",
                    "replacement": "",
                    "prefix": "",
                    "suffix": "",
                    "occurrence": None,
                }
            ],
        },
    )

    body = response.json()
    assert body["status"] == "conflict"
    assert body["results"][0]["reason"] == "ambiguous"


def test_回溯路由_空精确串是插入式回溯(read_client: TestClient, tmp_path: Path):
    """`exact: ""` 是**合法的**（revert 的入参不要求非空，与 apply 那份的唯一差别）
    ——语义是"在某处插回去"，靠 prefix/suffix 找点。"""
    created = _seed_text(read_client, "标题\n正文")

    response = read_client.post(
        "/api/canvas/text-node/revert-edits",
        json={
            "nodeId": created["nodeId"],
            "edits": [
                {"annotationId": "x", "exact": "", "prefix": "标题\n", "replacement": "插入行\n"}
            ],
        },
    )

    assert response.json()["results"][0]["status"] == "applied"
    assert (tmp_path / "笔记.md").read_text(encoding="utf-8") == "标题\n插入行\n正文"


def test_回溯路由_四格拒绝(read_client: TestClient):
    missing = read_client.post(
        "/api/canvas/text-node/revert-edits",
        json={"nodeId": "没有这个", "edits": [{"annotationId": "a", "exact": "x", "replacement": "y"}]},
    )
    assert missing.status_code == 404
    assert missing.json()["code"] == "TEXT_NODE_NOT_FOUND"

    _seed(read_client, _canvas([_node("t1", "table", data={"tablePath": "x.htable"})]))
    wrong_type = read_client.post(
        "/api/canvas/text-node/revert-edits",
        json={"nodeId": "t1", "edits": [{"annotationId": "a", "exact": "x", "replacement": "y"}]},
    )
    assert wrong_type.status_code == 400
    assert wrong_type.json()["code"] == "NODE_IS_NOT_A_TEXT"
    # 这一支的措辞**更短**：没有 "Use canvas_update_text_node …" 那句后缀。
    assert wrong_type.json()["message"] == "Node is not a text node: t1"


def test_回溯路由_资产行查不到回_404(read_client: TestClient):
    _seed(read_client, _canvas([_node("n1", "text", assetId="库里没有")]))

    response = read_client.post(
        "/api/canvas/text-node/revert-edits",
        json={"nodeId": "n1", "edits": [{"annotationId": "a", "exact": "x", "replacement": "y"}]},
    )

    assert response.status_code == 404
    assert response.json()["code"] == "TEXT_ASSET_NOT_FOUND"


def test_回溯路由_编辑条数必须在_1_到_100_之间(read_client: TestClient):
    """编辑条数限制在 1 到 100——
    **"一条都不给"在传输层就被挡**，走不到服务层。"""
    created = _seed_text(read_client, "正文")
    edit = {"annotationId": "a", "exact": "正文", "replacement": "x"}

    assert (
        read_client.post(
            "/api/canvas/text-node/revert-edits",
            json={"nodeId": created["nodeId"], "edits": []},
        ).status_code
        == 400
    )
    assert (
        read_client.post(
            "/api/canvas/text-node/revert-edits",
            json={"nodeId": created["nodeId"], "edits": [dict(edit, annotationId=str(i)) for i in range(101)]},
        ).status_code
        == 400
    )


def test_回溯路由_必填字段缺一不可(read_client: TestClient):
    created = _seed_text(read_client, "正文")
    node_id = created["nodeId"]
    good = {"annotationId": "a", "exact": "正文", "replacement": "x"}

    assert (
        read_client.post(
            "/api/canvas/text-node/revert-edits", json={"edits": [good]}
        ).status_code
        == 400
    ), "nodeId"
    assert (
        read_client.post(
            "/api/canvas/text-node/revert-edits", json={"nodeId": node_id}
        ).status_code
        == 400
    ), "edits"
    for field in ("annotationId", "exact", "replacement"):
        broken = {key: value for key, value in good.items() if key != field}
        assert (
            read_client.post(
                "/api/canvas/text-node/revert-edits",
                json={"nodeId": node_id, "edits": [broken]},
            ).status_code
            == 400
        ), field


def test_回溯路由_两个数字字段不接受负数或小数(read_client: TestClient):
    created = _seed_text(read_client, "正文")
    node_id = created["nodeId"]
    good = {"annotationId": "a", "exact": "正文", "replacement": "x"}

    for field, bad in (("occurrence", -1), ("targetIndex", -1), ("occurrence", 1.5)):
        response = read_client.post(
            "/api/canvas/text-node/revert-edits",
            json={"nodeId": node_id, "edits": [dict(good, **{field: bad})]},
        )
        assert response.status_code == 400, (field, bad)

    # 数字字符串会先转成数再判。
    assert (
        read_client.post(
            "/api/canvas/text-node/revert-edits",
            json={"nodeId": node_id, "edits": [dict(good, occurrence="0")]},
        ).status_code
        == 201
    )


def test_回溯路由_文件不在回_500(read_client: TestClient, tmp_path: Path):
    """这一支读文件**没有兜底**（裸读）——文件不见了就是 500。

    与 `text-node` 改内容那条**刻意不同**（那边读不到当空串）。
    同一个"文件不见了"在两条路上是两种行为，按此固定。
    """
    created = _seed_text(read_client, "正文")
    (tmp_path / "笔记.md").unlink()

    response = read_client.post(
        "/api/canvas/text-node/revert-edits",
        json={
            "nodeId": created["nodeId"],
            "edits": [{"annotationId": "a", "exact": "正文", "replacement": "x"}],
        },
    )

    assert response.status_code == 500


def test_回溯路由_非法_JSON_回_400(read_client: TestClient):
    response = read_client.post(
        "/api/canvas/text-node/revert-edits",
        content=b"{not json",
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_JSON"


def test_回溯路由_形状错误不碰画布(read_client: TestClient, tmp_path: Path):
    created = _seed_text(read_client, "正文")
    before = (tmp_path / "笔记.md").read_bytes()

    response = read_client.post(
        "/api/canvas/text-node/revert-edits",
        json={"nodeId": created["nodeId"], "edits": []},
    )

    assert response.status_code == 400
    assert (tmp_path / "笔记.md").read_bytes() == before


def test_表格节点路由_建表把_htable_落在工作区(tmp_path: Path):
    app = create_app(tmp_path / "canvas.json")
    with TestClient(app) as client:
        response = client.post(
            "/api/canvas/table-node",
            json={"columns": [{"title": "姓名"}], "rows": [{"cells": ["张三"]}]},
        )

    body = response.json()
    doc = json.loads((tmp_path / body["tablePath"]).read_text(encoding="utf-8"))
    assert doc["columns"][0]["title"] == "姓名"
    assert doc["rows"][0]["cells"][doc["columns"][0]["id"]] == "张三"


# ── `POST api/canvas/group` ─────────────────────────────────────────
#
# 成功回 **201**——这条路由**显式声明** `status_code=201`；
# 同一个文件里 `split-sub-images` 没有声明、回 200，别混用那一条。
#
# ⚠️ **两格容易记错**（判据在服务层，`tests/canvas/test_group_service.py` 有全份）：
# ① `nodeIds.length < 2` 那个早退在传输层就被"至少两条"的约束挡掉，从路由走不到；
# ② 缺位置那一格**不是** `groupId: null`，是一条**结构化 400**——异常体是一个对象
#    `{code, mode, missingNodeIds, [skippedNodes], message}`。


def _groupable(*node_ids: str) -> list[dict]:
    """给这些 id 各造一个**在 `freeform` 下有位置**的外散节点（`_canvas` 的默认模式）。"""
    return [
        _node(node_id, positions={"freeform": {"x": 10 * index, "y": 20 * index}})
        for index, node_id in enumerate(node_ids)
    ]


def test_分组路由_建组回_201_与四个键(read_client: TestClient):
    _seed(read_client, _canvas(_groupable("n1", "n2")))

    response = read_client.post("/api/canvas/group", json={"nodeIds": ["n1", "n2"]})

    assert response.status_code == 201
    body = response.json()
    assert list(body) == ["groupId", "addedNodes", "removedNodeIds", "updatedNodes"]
    assert body["groupId"].startswith("group-")
    assert [node["id"] for node in body["addedNodes"]] == [body["groupId"]]
    assert body["removedNodeIds"] == []
    # 落盘了：读回来的画布上那个组在，孩子挂着 parentId
    canvas = read_client.get("/api/canvas").json()
    assert canvas["nodes"][-1]["id"] == body["groupId"]
    child = next(node for node in canvas["nodes"] if node["id"] == "n1")
    assert child["parentId"] == body["groupId"]


def test_分组路由_被跳过的_id_在成功路径上也出网(read_client: TestClient):
    """`...skipFields` 在成功那一支也展开——只在非空时出现。"""
    _seed(read_client, _canvas(_groupable("n1", "n2")))

    body = read_client.post(
        "/api/canvas/group", json={"nodeIds": ["n1", "n2", "没有这个"]}
    ).json()

    assert body["skippedNodes"] == [{"nodeId": "没有这个", "reason": "unknown"}]


def test_分组路由_nodeIds_必填且至少两条字符串(read_client: TestClient):
    """至少两条、且每条都是字符串的表。

    ⚠️ 服务层那个 `nodeIds.length < 2` 的早退从路由**走不到**——形状闸先挡
    （与 `focus` 的空表早退同一处置）。
    """
    for payload in (
        {},
        {"nodeIds": []},
        {"nodeIds": ["只有一条"]},
        {"nodeIds": ["n1", 2]},
        {"nodeIds": "n1"},
        {"nodeIds": None},
    ):
        assert (
            read_client.post("/api/canvas/group", json=payload).status_code == 400
        ), payload


def test_分组路由_标签先转换再校验(read_client: TestClient):
    """标签是可选字符串，归一化先于校验。

    **转换不是校验**：先把值归一化（trim → 空串变"没有" → 超长截断到 40 个**码元**），
    再判类型。所以：

    - 非字符串 → 归一化函数原样回传，随后字符串判据拒；
    - 全空白 → 归一化成"没有"，**不报错**，组节点的 `data` 是空对象；
    - 超长 → 截断**成功**，不报错。上限数的是 UTF-16 码元（40）。
    """
    _seed(read_client, _canvas(_groupable("n1", "n2", "n3", "n4", "n5", "n6")))

    trimmed = read_client.post(
        "/api/canvas/group", json={"nodeIds": ["n1", "n2"], "label": "  我的组  "}
    )
    assert trimmed.status_code == 201
    # ⚠️ 只钉 `label` 键：建组后的几何重排会把 `data.frameMode` 刷成 `"auto"`
    # （`group_layout.py` 的 `relayout_group_children`），拿整份 `data` 比会红在正确的地方。
    assert trimmed.json()["addedNodes"][0]["data"]["label"] == "我的组"

    blank = read_client.post(
        "/api/canvas/group", json={"nodeIds": ["n3", "n4"], "label": "   "}
    )
    assert blank.status_code == 201
    assert "label" not in blank.json()["addedNodes"][0]["data"]

    truncated = read_client.post(
        "/api/canvas/group", json={"nodeIds": ["n5", "n6"], "label": "x" * 41}
    )
    assert truncated.status_code == 201
    assert truncated.json()["addedNodes"][0]["data"]["label"] == "x" * 40

    for bad in (5, True, ["x"]):
        assert (
            read_client.post(
                "/api/canvas/group", json={"nodeIds": ["n1", "n2"], "label": bad}
            ).status_code
            == 400
        ), bad


def test_分组路由_标签上限数的是_UTF16_码元(read_client: TestClient):
    """`trimmed.length > GROUP_LABEL_MAX_LENGTH` 里的 `.length` 是**码元**。

    `"😀"` 在 JS 里长度 2、在 Python 里长度 1——上限 40 落在 **20 个 emoji** 上。
    判据本体在 `group_ops.normalize_group_label`。
    """
    _seed(read_client, _canvas(_groupable("n1", "n2")))

    body = read_client.post(
        "/api/canvas/group", json={"nodeIds": ["n1", "n2"], "label": "😀" * 21}
    ).json()

    assert body["addedNodes"][0]["data"]["label"] == "😀" * 20


def test_分组路由_布局只收网格与竖排(read_client: TestClient):
    """布局只收 `["grid","vertical"]`。

    ⚠️ **`"horizontal"` 是内层合法、外层不合法**：`relayout_group_children`
    内部还认它，但入参闸不收。别"顺手统一"。
    """
    _seed(read_client, _canvas(_groupable("n1", "n2", "n3", "n4")))

    for layout in ("grid", "vertical"):
        assert (
            read_client.post(
                "/api/canvas/group", json={"nodeIds": ["n1", "n2"], "layout": layout}
            ).status_code
            == 201
        ), layout

    for bad in ("horizontal", "", "GRID", 5, ["grid"]):
        assert (
            read_client.post(
                "/api/canvas/group", json={"nodeIds": ["n3", "n4"], "layout": bad}
            ).status_code
            == 400
        ), bad


def test_分组路由_缺坐标回这条结构化_400(read_client: TestClient):
    """缺位置时回结构化 400：`{code, mode, missingNodeIds, …, message}`。

    分组**没有自动播种**（没给 `layout`）时，当前模式下没有位置的参与者会让整件事被拒
    ——这一格回的是 400，不是 `{groupId: null}`。键序固定：`skippedNodes`
    在 `message` **之前**。
    """
    _seed(read_client, _canvas([_node("n1"), _node("n2")]))

    response = read_client.post("/api/canvas/group", json={"nodeIds": ["n1", "n2"]})

    assert response.status_code == 400
    body = response.json()
    assert list(body) == ["code", "mode", "missingNodeIds", "message"]
    assert body["code"] == "incomplete-positions"
    assert body["mode"] == "freeform"
    assert body["missingNodeIds"] == ["n1", "n2"]
    assert body["message"].startswith(
        "Cannot group nodes: 2 participant(s) lack freeform positions."
    )


def test_分组路由_被拒时也带被跳过的_id(read_client: TestClient):
    """400 体里也展开 `...skipFields`——键序上它夹在 `missingNodeIds`
    与 `message` 中间。"""
    _seed(read_client, _canvas([_node("n1"), _node("n2")]))

    body = read_client.post(
        "/api/canvas/group", json={"nodeIds": ["n1", "n2", "没有这个"]}
    ).json()

    assert list(body) == ["code", "mode", "missingNodeIds", "skippedNodes", "message"]
    assert body["skippedNodes"] == [{"nodeId": "没有这个", "reason": "unknown"}]


def test_分组路由_重复的_id_过闸但去重后回空操作(read_client: TestClient):
    """至少两条的约束数的是**数组长度**，重复 id 一样过闸；
    而引擎那边重复 id **只算一次**。两者合起来的结果是：
    这一格回 201 + `groupId: null`，**且不带 `skippedNodes`**（重复不是"被跳过"）。"""
    _seed(read_client, _canvas(_groupable("n1")))

    response = read_client.post("/api/canvas/group", json={"nodeIds": ["n1", "n1"]})

    assert response.status_code == 201
    assert response.json() == {
        "groupId": None,
        "addedNodes": [],
        "removedNodeIds": [],
        "updatedNodes": [],
    }


def test_分组路由_形状错误不碰画布(read_client: TestClient, tmp_path: Path):
    _seed(read_client, _canvas(_groupable("n1", "n2")))
    before = (tmp_path / "canvas.json").read_bytes()

    response = read_client.post("/api/canvas/group", json={"nodeIds": ["n1"]})

    assert response.status_code == 400
    assert (tmp_path / "canvas.json").read_bytes() == before


def test_分组路由_持久化边界拒绝映射成_409(
    read_client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """这条路由的退出码**不止 201 与两条 400**：落盘那一层还有 409。

    落盘层的 `CanvasDestructiveSaveRejectedError` 由 `map_error_to_http` 映射成
    `{"code": "CANVAS_DESTRUCTIVE_SAVE_REJECTED"}`（与 `POST /api/canvas` 同码同形）。
    **可达路径**见服务层用例 `test_读与落盘之间别人加了节点时被第二道闸拒绝`。

    这里直接让服务层抛那个错，钉的是**路由这一层的映射与状态码**。
    """

    async def refuse(self, node_ids, *, label=None, layout=None):
        raise CanvasDestructiveSaveRejectedError(
            current_count=3,
            incoming_count=2,
            missing_node_ids=["n3"],
            missing_edge_ids=[],
            reason="missing_deletion_evidence",
        )

    monkeypatch.setattr(Canvas, "group_nodes", refuse)

    response = read_client.post("/api/canvas/group", json={"nodeIds": ["a", "b"]})

    assert response.status_code == 409
    assert response.json()["code"] == "CANVAS_DESTRUCTIVE_SAVE_REJECTED"


# ── 资产表接线：两条 GET 都要先读 vault ──────────────────────────────
#
# 两条 GET 的**第一句**都是"取画布 + 取资产表"，两份是同一个形状：
# 先并行取回画布与资产清单（按类型过滤时只取该类型的行），再建"资产 id → 行"的索引。
#
# 节点摘要的 `name`（资产名优先那一级）与 `promptSnippet`
# （`asset.metadata.prompt` / `.description`）**只有那份索引非空才出得来**；
# 搜索的 `name` 域查三处、`prompt` 域查两处，**五处里四处落在资产行上**。
# 喂一张空表进去不是"少给点信息"，是**回错的答案**：列表里所有资产节点都没名字，
# 搜索按名字/提示词**永远搜不到**。


def _enroll_asset_row(
    workspace: Path,
    *,
    name: str,
    prompt: str | None = None,
    file_name: str = "rose.png",
    asset_type: str = "image",
) -> str:
    """在工作区放一份真文件并入册，回资产 id。

    Why 要真文件：入册管线第一件事就是 `stat` 它（一族拒绝码），
    文件不在盘上只会得到一行"拒绝"、不会入册。
    """
    from canvas.vault import Vault

    media = workspace / "media"
    media.mkdir(parents=True, exist_ok=True)
    target = media / file_name
    target.write_bytes(b"\x89PNG\r\n\x1a\n")
    metadata = {"prompt": prompt} if prompt is not None else {}
    outcome = Vault(workspace).enroll_asset(str(target), name=name, metadata=metadata)
    assert outcome.kind == "enrolled", outcome
    assert outcome.record["type"] == asset_type
    return outcome.record["id"]


def test_列表路由_资产节点的名字与提示词摘要来自_vault(
    read_client: TestClient, tmp_path: Path
):
    """★ 资产行在库里 → `name` 走"资产优先"那一级、`promptSnippet` 出得来。"""
    asset_id = _enroll_asset_row(tmp_path, name="玫瑰", prompt="一朵玫瑰")
    _seed(read_client, _canvas([_node("n1", "image", assetId=asset_id)]))

    node = read_client.get("/api/canvas/nodes").json()["nodes"][0]

    assert node["name"] == "玫瑰"
    assert node["promptSnippet"] == "一朵玫瑰"


def test_列表路由_promptSnippet_按码元截断(read_client: TestClient, tmp_path: Path):
    """★ 出网上也能看见"码元 vs 码点"：`snippet` 的两处都是 **UTF-16 码元**。

    `"😀" × 60` 是 60 个码点、**120 个码元**——按码点判"不超 100"就一个字都不截。
    """
    asset_id = _enroll_asset_row(tmp_path, name="玫瑰", prompt="😀" * 60)
    _seed(read_client, _canvas([_node("n1", "image", assetId=asset_id)]))

    node = read_client.get("/api/canvas/nodes").json()["nodes"][0]

    assert node["promptSnippet"] == "😀" * 50 + "…"


def test_搜索路由_按资产名搜得到(read_client: TestClient, tmp_path: Path):
    """★ `name` 域的第一处就是**资产名**（大小写不敏感的包含匹配）。"""
    asset_id = _enroll_asset_row(tmp_path, name="玫瑰", prompt=None)
    _seed(read_client, _canvas([_node("n1", "image", assetId=asset_id)]))

    body = read_client.get("/api/canvas/search", params={"query": "玫瑰"}).json()

    assert body["count"] == 1
    assert body["matches"][0]["matchedField"] == "name"


def test_搜索路由_按资产提示词搜得到(read_client: TestClient, tmp_path: Path):
    """★ `prompt` 域查的是 `asset.metadata.prompt` / `.description`——**全在资产行上**。

    查询串刻意与资产名不重合：命中的只能是 prompt 域。
    """
    asset_id = _enroll_asset_row(tmp_path, name="玫瑰", prompt="一朵玫瑰在窗台")
    _seed(read_client, _canvas([_node("n1", "image", assetId=asset_id)]))

    body = read_client.get("/api/canvas/search", params={"query": "窗台"}).json()

    assert body["count"] == 1
    assert body["matches"][0]["matchedField"] == "prompt"
    assert body["matches"][0]["promptSnippet"] == "一朵玫瑰在窗台"


# ── ★ 跨族接缝：另一种形状 ──────────────────────────────────────────
#
# 上面那一节是**两点式**接缝：资产行由 helper 入册、画布由 `_seed` 送进去，
# 断言全落在"读面读到对的东西"上。这一节补的是同一批接缝上**另外两种形状**：
#
# | 用例 | 补的格子 |
# |---|---|
# | `test_详情路由_...` | 经 `POST /api/canvas`（**权威写入口**）进去的画布，由**另一族**（`node_views.compose_node_detail`）读出来；资产行那一半决定答案 |
# | `test_文本节点_...` | **一次写穿三族**（vault → media_node → 画布核心），再由**第四族**（读面）把结果读回来 |
#
# ⚠️ **判据来源**：两处的期望值都不是手算的，也不是从我们的实现反推的——
# 都是按行为契约写死的字面判据。
#
# ⚠️ 这一节补的**不是**"有没有用过 `POST /api/canvas` 这个入口"，而是
# "**这个入口的产物**被另一族读对"——上面那批用例里 `POST /api/canvas`
# 一律只作**造数据**，断言全在读面那一侧。


def test_详情路由_名字与提示词来自_vault_而画布是权威写入口进的(
    read_client: TestClient, tmp_path: Path
):
    """★ **写进画布 → 另一个模块读到对的东西**：画布由 `POST /api/canvas` 这个
    **权威写入口**送进去，读它的是**另一族**（读面的 `compose_node_detail`）。

    两族之间的接缝是 **vault**：详情里的 `name` / `prompt` 两格长在**资产行**上，
    不是长在画布节点上。判定在 `src/canvas/node_views.py` 的 `compose_node_detail` 里：
    名字按"资产名 → 节点自身身份 → 落盘名"的次序兜底，资产行上有 `metadata.prompt`
    时 `prompt` 整格取自资产行。

    **一条用例里摆两格做差**（这才是"vault 那一半承重"的证据，而不是"回了个名字"）：

    | 节点 | 画布上的形状 | `assetId` 在不在库里 | `name` |
    |---|---|---|---|
    | `n1` | `data.name` 是**画布上的旧名字** | 在（真 `enroll_asset` 入册） | **资产名**压过 `data.name` |
    | `n2` | 与 `n1` 同一个形状 | 不在 | **键不出现**（两级兜底都落空） |

    `n1` 那一格同时钉住"**资产优先**"这个级次：节点自己 `data.name` 写着"画布上的旧名字"，
    出来的是资产名 `玫瑰`——两级兜底写反了，这一格当场红。
    `n2` 那一格钉住"资产行缺席照样产出详情"（兜底链的右半边）。
    """
    asset_id = _enroll_asset_row(tmp_path, name="玫瑰", prompt="一朵玫瑰在窗台")
    # ★ 权威写入口：`_seed` 走的就是 `POST /api/canvas`。
    _seed(
        read_client,
        _canvas(
            [
                _node("n1", "image", assetId=asset_id, data={"name": "画布上的旧名字"}),
                _node("n2", "image", assetId="查不到这个资产"),
            ]
        ),
    )

    response = read_client.post(
        "/api/canvas/nodes/detail", json={"nodeIds": ["n1", "n2"]}
    )

    assert response.status_code == 201
    body = response.json()
    assert "missing" not in body  # 两个节点都在画布上，`missing` 键不出现
    by_id = {detail["id"]: detail for detail in body["nodes"]}

    # ① 资产名压过画布上的 `data.name`（资产名优先的第一级）
    assert by_id["n1"]["name"] == "玫瑰"
    # ② `prompt` 整格来自资产行的 `metadata.prompt`，画布节点上根本没有这一格
    assert by_id["n1"]["prompt"] == "一朵玫瑰在窗台"
    assert "prompt" not in by_id["n2"]

    # ③ 差的那一格：同一个形状、只因资产行不在库里，`name` 连键都不出现
    assert "name" not in by_id["n2"]


def test_文本节点_一次写穿三族_再由第四族读回来(
    read_client: TestClient, tmp_path: Path
):
    """★ **三族串联的写路径**。

    一条 `POST /api/canvas/text-node` 串起**三族**，顺序由
    `src/canvas/service.py` 的 `Canvas.create_text_node` 那一段定死：

    | 序 | 族 | 干了什么 | 证据 |
    |---|---|---|---|
    | ① | **F5 资产库** | `Vault.create_text_asset`：`.md` 真落**工作区根** + 真入册一行 | `src/canvas/service.py` 的 `Canvas.create_text_node` |
    | ② | **F3 图操作** | `build_media_node` 造 text 节点（含 `text_node_extra_data`） | `src/canvas/service.py` 的 `Canvas.create_text_node` |
    | ③ | **F2 画布核心** | `replace_canvas(source="internal")` 落盘 | `src/canvas/service.py` 的 `Canvas.replace_canvas` |
    | ④ | **F4 读面** | 消费：`GET /api/canvas/nodes` 把三族的产物读成一条摘要 | `app.py` 的 `list_nodes` |

    四段**逐段各断言一次**——只断最后那一条摘要的话，前三段谁塌了都看不出来
    （摘要那一格恰好只依赖 `name`，`assetId` / `.md` 字节 / 节点类型全不在它上面）。
    """
    created = read_client.post(
        "/api/canvas/text-node", json={"content": "正文", "name": "笔记"}
    ).json()

    # ① F5：`.md` 真落工作区根，资产行真入册且**指着那个文件**
    md_path = tmp_path / "笔记.md"
    assert md_path.read_text(encoding="utf-8") == "正文"
    vault = read_client.app.state.canvas_service.vault
    row = vault.get_by_path("笔记.md")
    assert row is not None
    assert row["id"] == created["assetId"]
    assert row["type"] == "text"

    # ②+③ F3/F2：画布**文件**上真多一个 text 节点，它指着①那一行资产
    on_disk = json.loads((tmp_path / "canvas.json").read_text(encoding="utf-8"))
    node = next(node for node in on_disk["nodes"] if node["id"] == created["nodeId"])
    assert node["type"] == "text"
    assert node["assetId"] == created["assetId"]

    # ④ F4：读面把三族的产物读回来——名字走"资产优先"那一级（= ①那一行的 name）
    summaries = read_client.get("/api/canvas/nodes").json()["nodes"]
    assert [summary["id"] for summary in summaries] == [created["nodeId"]]
    assert summaries[0]["name"] == "笔记.md"
