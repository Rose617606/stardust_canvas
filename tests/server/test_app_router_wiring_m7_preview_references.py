"""M7 预览 + 引用 · 接线哨兵（**6 条 = 3 + 3 / 1 条用例**）。

本文件是一个家族文件：两个 router 模块的接线单独由本文件守（6 条路由、1 条用例）。

## 本文件守哪一行

家族：M7-a `server.routers.asset_preview`（3）+ M7-c `server.routers.canvas_references`（3）

守的是 `src/server/app.py` 里的：`app.include_router(asset_preview_router)` / `app.include_router(canvas_references_router)`

**注释掉那一行，本文件对应用例会红**（各族的牙齿读数见文件末尾那段记录）。

## 用例

| 用例 | 盯什么 |
|---|---|
| `test_create_app_registers_m7_routes` | 那 6 条在不在 `app.routes` 与 `openapi()` 上 |

⚠️ **本文件一个 `include_router` 都没有**（本仓早期清债时清过的老坑：夹具自己把 router 装上，测的就是路由体、**接线断了永远不红**）。`create_app()` 里那几行是唯一的接线来源。共用零件在 `tests/server/router_wiring_support.py`。

## Why 这一族**也不发请求**

M7-c 那三条一被请求就走 `server.routers.asset_center` 的懒建服务，那条链会**在盘上开真库**（同上那个目录）。所以只读路由表 + `openapi()`。

⚠️ **两行守一条用例**（不是 1:1）：两行里任一行被注释掉都只红本条——缺失的是哪三条，报错消息里直接列出来（分家族那两条断言）。
"""


from __future__ import annotations

from pathlib import Path

from server.app import create_app
from tests.server.router_wiring_support import _iter_registered_routes


# ── M7 预览 + 引用：**6 条**（3 + 3，这个数是逐条数出来的，不是从 router 反推的）──
#
# ## 数法（两条独立口径互核）
#
# | 口径 | 怎么数的 | M7-a `asset_preview.py` | M7-c `canvas_references.py` |
# |---|---|---|---|
# | ① 装饰器 | 三个 `@router.get` / `@router.post` **逐条读**（两处都是**单行**装饰器，但参数是**模块常量**不是字面量——要回常量定义看值） | **3** | **3** |
# | ② `router.routes` | `len(server.routers.<模块>.router.routes)` 直接读长度（只 import，不发请求） | **3** | **3** |
#
# **3 + 3 = 6**，两条口径同数；`router.routes` 逐条打出来的路径 / 方法与下表完全相同。
#
# **与本文件「M6 那轮」那个数的关系**：M6 那张表是 **26**（资产中心的 HTTP 面），
# 本文件现在守着的接线账 = **26 + 3 + 3 = 32 条**（两个家族各一张表、各自一个条数闸）。
# ⚠️ **32 是本文件的合计，不是某一张表的条数闸**——下面这张表是 **6**（M7 一个模块的
# HTTP 面），资产中心那张**仍然是 26、一个字没动**（M6-f 之后它就是 26）。
#
# ## 为什么 M7 的 6 条**不并进 M6 那张表**（把 26 写成 32 的那个做法）
#
# `ASSET_CENTER_ROUTE_OPERATIONS` 的三条断言都**按家族**写：前缀过滤 `/api/asset-center`
# + `endpoint.__module__ == "server.routers.asset_center"`。把 M7 的 6 条塞进去，
# 那两条家族断言**必须一起改**（否则必红）——"资产中心的 HTTP 面"这个口径就没了；
# 而且 `include_router` 行与用例会从 **1:1 退化成 3:1**（三行里的任何一行被注释掉都红同一条，
# 分不清是哪一行断的）。**所以按家族分表**，与 M6 接线包"新族新表"的做法同形
# （M6 那张 26 条的表就是这么立起来的）。

# 6 条 `(方法, 路径)`，分两片。**路径取自两个 router 模块的路由常量**：M7-a 的三条分别
# 是 `src/server/routers/asset_preview.py` 的 `TEXT_PREVIEW_PATH` / `DOCUMENT_READ_PATH` / `ASSET_METADATA_PATH`；
# M7-c 的三条取自 `src/server/routers/canvas_references.py` 的 `CANVAS_REFERENCE_API` 的 `search` / `resolve` / `content`；方法取自 `@router.get` / `@router.post` 本身。
M7_ASSET_PREVIEW_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("GET", "/api/asset/text-preview"),
    ("GET", "/api/internal/document/read"),
    ("GET", "/api/asset/{asset_id}/metadata"),
)
M7_CANVAS_REFERENCES_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("GET", "/api/canvas-references/search"),
    ("POST", "/api/canvas-references/resolve"),
    ("GET", "/api/canvas-references/content"),
)
M7_ROUTE_OPERATIONS = M7_ASSET_PREVIEW_OPERATIONS + M7_CANVAS_REFERENCES_OPERATIONS

# **判据数 = 6**（3 + 3）。别改这个数去迁就任何一处旧账——改它之前先重数一遍（数法见上）。
M7_ROUTE_COUNT = 6

# 两片的 owning 模块（③ 那条身份断言的期望值）。
ASSET_PREVIEW_ROUTES_MODULE = "server.routers.asset_preview"
CANVAS_REFERENCES_ROUTES_MODULE = "server.routers.canvas_references"

# ## ★ 改这张表的规矩（**往 `asset_preview.py` / `canvas_references.py` 加路由的那个包：先看这一段**）
#
# 下面的断言 ① 是**集合相等**（不是"包含"），② 是**条数相等**，所以
# **router 里多一条，本用例就会红**。**那不是假红，是真红**——它说的是
# "M7 的 HTTP 面变了"，而"面"正是本项目栽过跟头的地方。红的时候它打印**对称差**：
#
#   1. 上面两片里加/删/改那一行（**按装饰器与常量定义取值**——路径是模块常量时，回常量定义取值）；
#   2. `M7_ROUTE_COUNT` 跟着改；
#   3. 本文件「数法 / 对账」两块里的数（含上面那个 26 + 3 + 3 = 32 的合计）。
#
# ⚠️ **加路由的包不许碰 `app.py`**：加路由是 router 包的活、接线是接线包的活，
# 两件事各改各的格子，**互不代劳**。


def test_create_app_registers_m7_routes(tmp_path: Path) -> None:
    """M7 `server.routers.asset_preview`（3）+ `server.routers.canvas_references`（3）
    → **那 6 条 `(方法, 路径)` 全在 `create_app()` 上**。

    ## 这一条也**不发请求**（与 M6 同一条理由，入口不同）

    M7-c 那三条一被请求就走 `server.routers.asset_center` 的懒建服务
    （`_asset_center_service` / `_bundle_service`）——那条链会**在盘上开真库**
    （`AssetCenterBundleOps` 的根解析 → `~/StardustCanvas/.asset-center`）。
    M7-a 那三条本身不碰那个库，但**这份证据一条用例一行**，不按"碰不碰盘"拆两半。

    ## 代价（照实说，别把它当成了不起的证明）

    | 它证明 | 它**不**证明 |
    |---|---|
    | 那 6 条注册在 app 对象上 ⇒ 请求打上去会进**我们的**处理函数，不是框架 404 | 处理函数**回话对不对**——那是 `tests/asset_preview_test.py` / `tests/canvas_references_test.py` 里那些"夹具自己装 router"的用例的活（它们测路由体、测不到接线，与本文件正好互补） |
    | 占住这 6 个路径的**是** M7 那两个模块（不是别的模块顶了同样的路径） | 服务层 / 存储层的行为——**一个字都没证** |

    两种 404 的身份，本用例**不靠请求分**——它靠"这条路在不在路由表里"分。

    ## 期望值从哪来

    6 条**逐条抄自两个 router 文件的装饰器**（`asset_preview.py` 三条、`canvas_references.py`
    三条）——**不是**从 `router.routes` 反推、**不是**从我们的实现反推、**不是**从 openapi
    反推。路径里的参数名是本仓库的（`{asset_id}`，不用 `:id` 风格），因为钉的是
    **落进路由表的那一串**；方法取自装饰器本身。

    ## 牙齿（读数见文件末尾）

    **两行守一条用例**：`asset_preview_router` 或 `canvas_references_router` 任一行被
    注释掉 → **只红本条**（其余六条照绿）。⚠️ 这与前五条的 1:1 不同：那五行是"一行红一条"，
    这里 6 条同属**一个模块**（图纸 `gateway-coverage` 的 `components[id="m7"]` 就叫
    "M7 引用/依赖/预览"），所以一条用例守它。**不是"两行互为挡箭牌"**——两行的缺失各自在
    下面分家族那两条断言里现形（缺的是哪三条，消息里直接列出来）。
    """
    # 先核表本身：3 + 3 = 6。表被误改时，失败在这一行而不是后面那些差集断言。
    assert len(M7_ASSET_PREVIEW_OPERATIONS) == 3
    assert len(M7_CANVAS_REFERENCES_OPERATIONS) == 3
    assert len(M7_ROUTE_OPERATIONS) == M7_ROUTE_COUNT
    assert len(set(M7_ROUTE_OPERATIONS)) == M7_ROUTE_COUNT

    workspace = tmp_path / "ws"
    workspace.mkdir(parents=True, exist_ok=True)
    # 只 `create_app`，**不包 TestClient**——同 M6 那条的理由（不发请求）。
    app = create_app(workspace / "canvas.json")

    expected_paths = {path for _, path in M7_ROUTE_OPERATIONS}
    expected = sorted(
        (method, path, module)
        for operations, module in (
            (M7_ASSET_PREVIEW_OPERATIONS, ASSET_PREVIEW_ROUTES_MODULE),
            (M7_CANVAS_REFERENCES_OPERATIONS, CANVAS_REFERENCES_ROUTES_MODULE),
        )
        for method, path in operations
    )
    # ⚠️ **按路径收、不按模块收**——按模块收会把"别的模块顶了同一个路径"放过去。
    actual = sorted(
        (method, route.path, route.endpoint.__module__)
        # ⚠️ 必须走 `_iter_registered_routes`（钻进 `_IncludedRouter`）：本版本的 FastAPI
        # 不在 `app.routes` 顶层摊开 include 进来的路由，直接扫顶层会**一条都数不到**。
        for route in _iter_registered_routes(app.routes)
        # ⚠️ `getattr(..., ())`（与 `/ws` 那条 websocket 路由同批）：
        # `APIWebSocketRoute` 没有 `.methods`，裸取会以 `AttributeError` 红掉——判据一个字
        # 没放宽（本族的 `expected_paths` 全是 HTTP 操作，websocket 对象贡献空集）。
        for method in getattr(route, "methods", ())
        if route.path in expected_paths
    )

    # ① 逐条：`(方法, 路径, 模块)` 正好那 6 条——少一条、多一条、方法错一位、**顶了别人的
    # 处理函数**都红；打印对称差，一条条告诉你多了/少了什么。
    assert set(actual) == set(expected), set(actual) ^ set(expected)
    # ② 条数：**同一条挂两遍**在集合比不出来，用条数挡。
    assert len(actual) == M7_ROUTE_COUNT, actual
    # ③ 分家族：缺的是哪一片（M7-a 还是 M7-c）在这里点名。
    for operations, module in (
        (M7_ASSET_PREVIEW_OPERATIONS, ASSET_PREVIEW_ROUTES_MODULE),
        (M7_CANVAS_REFERENCES_OPERATIONS, CANVAS_REFERENCES_ROUTES_MODULE),
    ):
        assert sorted(row for row in actual if row[2] == module) == sorted(
            (method, path, module) for method, path in operations
        )
    # ④ 第二证人：`openapi()` 是 FastAPI 从**真挂上去的路由**（含 `include_context`）
    # 现生成的——它证明的是"线上打得到"，与 ① 的"路由表里有"不是同一条路。
    # 同一判据也见 `tests/server/test_placeholder_routes.py` 的 `test_create_app_自己就把这四条路由注册好了`。
    openapi_operations = {
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        if path in expected_paths
        for method in operations
    }
    assert openapi_operations == set(M7_ROUTE_OPERATIONS), (
        openapi_operations ^ set(M7_ROUTE_OPERATIONS)
    )


# ── 断行读数（M7 预览 + 引用：两条 `include_router` 各断一次）──────────────────────
#
# 两行各注释一次，各跑一遍 `pytest tests/server/test_app_router_wiring.py -q`：
#
# | 注释掉的行 | 结果 | 是哪一条红 | 失败消息（摘） |
# |---|---|---|---|
# | `asset_preview_router` | **1 failed, 6 passed** | `test_create_app_registers_m7_routes` | 对称差里躺着 asset-preview 那 **3** 条（`/api/asset/text-preview`、`/api/internal/document/read`、`/api/asset/{asset_id}/metadata`） |
# | `canvas_references_router` | **1 failed, 6 passed** | `test_create_app_registers_m7_routes` | 对称差里躺着 canvas-references 那 **3** 条（`search` / `resolve` / `content`） |
#
# **两行 → 一条用例**（不是 1:1，见本条的 docstring：M7 是一个模块、6 条同属一个 HTTP 面）。
# 但它**不是"两行互相挡"**：哪一行断了，差集里就是那一片的 3 条，一行字点得出来。
# 其余六条用例两次都照绿（没有一条被别人的行连累红）。
# 两行恢复之后重跑 **7 passed**；全程 `app.py` 的 `git diff` 只剩本次接线那 6 行（已核）。
#
# ⚠️ 这两行是本文件里**第一次出现"两条 `include_router` 由同一条用例守"**——
# 下一次再往 M7 那两个 router 里加路由，红的是同一条用例（差集点名是哪几条），
# **别以为是别人撞的**。
#
