"""M6 资产中心 · 接线哨兵（**32 个路由对象 / 32 条 `(方法, 路径)` / 1 条用例**）。

> ★ **D8-A 之后**：三条播放/预览路由落地（`attachments/:aid/playback` /
> `blobs/preview` / `blobs/playback`），每条 **GET ＋ HEAD 两个路由对象** ⇒ 26 → **32**
> （操作 26 → 29，＋3 条 HEAD）。**HEAD 那 3 条不进 schema**（`include_in_schema=False`），
> 所以 ④ 那一层的期望值另给一份（见 `ASSET_CENTER_OPENAPI_OPERATIONS`）。

从 `tests/server/test_app_router_wiring.py` 拆出来的一个家族文件：按家族拆文件，断言未改。

## 本文件守什么

家族：M6 资产中心（这个数逐条数出，数法见下面那段长注释）

守的是 `src/server/app.py` 的 `app.include_router(asset_center_router)`

**注释掉那一行，本文件对应用例会红**（见文件末尾「敏感性」）。

★ **D-5 也在同一前缀下**：`POST /api/asset-center/internal/reset`
（`server.routers.asset_center_internal`，**另一条 include 线**）住在 `/api/asset-center/`
前缀下——全前缀因此是 **33**，本文件按前缀数会先撞在条数断言上。
处置：本文件只数本族的 32 个路由对象，把 `internal/` 那一小段**显式排掉**（判据与口径见
`ASSET_CENTER_INTERNAL_PREFIX` 那段划界；D-5 那一条由
`tests/server/test_app_router_wiring.py::test_create_app_registers_asset_center_internal_route` 守）。
本文件**没有**把 D-5 那条并进 `ASSET_CENTER_ROUTE_OPERATIONS`，理由写在那个常量的注释里。

## 用例

| 用例 | 盯什么 |
|---|---|
| `test_create_app_registers_asset_center_routes` | 那 32 个路由对象在不在 `app.routes` 上、29 条操作在不在 `openapi()` 上 |

⚠️ **本文件一个 `include_router` 都没有**（夹具自己把 router 装上，测的就只有路由体，**接线断了永远不红**）。`create_app()` 里那一行是唯一的接线点。共用零件在 `tests/server/router_wiring_support.py`。

## Why 这一族**不发请求**

M6 是**唯一一个“一被请求就在盘上落真东西”的族**：`GET library-status` 都会懒开库（`AssetCenterBundleOps` 的根解析 → `~/StardustCanvas/.asset-center`），`POST blobs` 更会写附件。所以它只读 `app.routes` + `openapi()`，一个请求都不发。
"""


from __future__ import annotations

from pathlib import Path

from server.app import create_app
from tests.server.router_wiring_support import _iter_registered_routes


# ── M6 资产中心：**32 个路由对象**（逐条数出，不从 router 反推）────────
#
# **32 = 29 条操作 ＋ 3 条 HEAD 路由对象**（D8-A 的播放/预览三条各挂
# `@router.get` 与 `@router.head` 两个路由对象）。
#
# ## 数法（三条独立口径互核；D8-A 之后为 **32**）
#
# | 口径 | 怎么数的 | 得数 |
# |---|---|---|
# | ① 装饰器 | `src/server/routers/asset_center.py` 里 `^\s*@router\.` 的**装饰器**逐条读——⚠️ 有多处是**多行**装饰器，按行数会数错 | **32** |
# | ② `router.routes` | `len(server.routers.asset_center.router.routes)`（只 import，不发请求） | **32** |
# | ③ `openapi()` | `app.openapi()["paths"]` 里本前缀下的 `(方法, 路径)`（只 create_app，不发请求） | **29**（⚠️ **注意口径**：本表的 32 是**路由对象**数，这里的 29 是**操作**数——HEAD 不进 schema） |
#
# 动词分布也自洽：`Get 15 / Post 10 / Patch 2 / Delete 2 ＋ Head 3 = 32`。
# **#1–#31 里除 #24/#25 外全部落地**，逐包相加无重复、无漏计：
# b 9 条 = #1/#2/#3/#4/#6/#7/#8/#10/#23；c 6 条 = #5/#9/#18/#19/#30/#31；
# d 4 条 = #11/#12/#13/#14；e 4 条 = #26/#27/#28/#29；f 3 条 = #15/#16/#17；
# D8-A 3 条 = #20/#21/#22（各含 GET/HEAD 两个路由对象）。
# #10 `entities-from-paths` 归在 b，c 不含它——两包没有一条被数两次。
#
# **26 的组成**：`0(a) + 9(b) + 6(c) + 4(d) + 4(e) + 3(f) = 26`；D8-A 再加 3 条播放/预览
# （各含 GET/HEAD 两个路由对象）⇒ **32**。31 条控制器清单里**只余 #24/#25 未建**
# （M6-g，建议不做）。
#
# ## 为什么这张表是**字面量表**，不是 `router.routes` 的副本
#
# 写成 `router.routes` 的副本（`[(m, r.path) for r in asset_center.router.routes]`）
# 更短，但那样 **router 自己少一条，用例照样绿**——它只证明"两个东西相等"，
# 不证明"该有的都在"。字面量表**同时钉两件事**：① router 没被改瘦；
# ② 那一条真挂进了 `create_app`。**这张表是"32"这个数的看门人**——写成"包含"（子集）
# 的话，"条数"就没人管了。
#
# ## ★ 改这张表的规矩（**往 `asset_center.py` 加路由时：先看这一段**）
#
# 断言 ② 是**集合相等**（不是"包含"），所以 **router 里多一条，本用例就会红**。
# **那不是假红，是真红**——它说的是"**资产中心的 HTTP 面变了**"。红的时候它打印**对称差**，
# 一条一条告诉你多了/少了什么，改三处即可：
#
#   1. `ASSET_CENTER_ROUTE_OPERATIONS` 加/删/改那一行（按装饰器逐条写）；
#   2. `ASSET_CENTER_ROUTE_COUNT` 跟着改；
#   3. 上面「数法」一块里的数（三条口径的得数都跟着改）；
#   4. ★ **有 GET+HEAD 成对的新路由时**：`ASSET_CENTER_HEAD_OPERATIONS` /
#      `ASSET_CENTER_OPENAPI_OPERATIONS` 是从 `ASSET_CENTER_ROUTE_OPERATIONS` **派生的**
#      （按方法过滤），所以表改完它们自动跟上——**但要留意 ④ 那一层比的是派生出来的
#      那一份**（HEAD 不进 schema）。

# `app.routes` 里过滤用的前缀（资产中心的路由都挂在这下面）。
ASSET_CENTER_PREFIX = "/api/asset-center"

# ★ 划界：`/api/asset-center/` 前缀下有**两条 include 线的路由**——本族那 32 个路由对象
# （`app.include_router(asset_center_router)`）与 D-5 的 **1** 条
# （`app.include_router(asset_center_internal_router)`：
# `POST /api/asset-center/internal/reset`，另一个模块 `server.routers.asset_center_internal`）。
# 全前缀的现数是 **33**（32 + 1）；本文件数的**只是本族那 32 个路由对象**——本表逐条按
# `asset_center.py` 的装饰器写成、断言 ③ 又钉着"处理函数来自 M6 那个模块"，把那一条并进本表
# 会同时改掉本文件的三处自述（守什么 / 表从哪来 / 单模块身份）。
# 所以这里把 `internal/` 那一小段**显式排掉**：**不是放宽**——D-5 那一条由
# `tests/server/test_app_router_wiring.py::test_create_app_registers_asset_center_internal_route`
# 那格单独守（它钉的正是 `(POST, 该路径, 该模块)`）；而排掉之后本前缀下**其它任何**
# 多出来 / 少掉的路径**照旧被数进来**（① ② ③ ④ 四条判据对那 32 个路由对象的强度一条没减）。
ASSET_CENTER_INTERNAL_PREFIX = "/api/asset-center/internal"

# **判据数 = 32**（**路由对象**数 = 29 条操作 ＋ 3 条 HEAD；见 `ASSET_CENTER_ROUTE_OPERATIONS`
# 里那 6 行 D8-A）。别改这个数去迁就任何一处对不上的计数——改它之前先重数一遍（数法见上）。
# ⚠️ 全前缀现数 **33**（= 32 ＋ D-5 那一条，见上面那段划界）——本常量是**本族**的数，不是前缀的数。
ASSET_CENTER_ROUTE_COUNT = 32

# 32 条 `(方法, 路径)`（29 条操作 ＋ D8-A 那 3 条 HEAD），按包分块。**路径里的参数名是本仓库的**（`{entity_id}` /
# `{attachment_id}` / `{suggestion_id}`），不是 `:eid` / `:aid` / `:sid` 这种冒号形态
# ——ASGI 路径参数用大括号，这里钉的是**落进 `app.routes` 的那一串**。
ASSET_CENTER_ROUTE_OPERATIONS: tuple[tuple[str, str], ...] = (
    # M6-b 实体面 9 条（#1/#2/#3/#4/#6/#7/#8/#10/#23）
    ("GET", "/api/asset-center/workspace-refs"),
    ("GET", "/api/asset-center/entities"),
    ("GET", "/api/asset-center/library-status"),
    ("POST", "/api/asset-center/entities"),
    ("GET", "/api/asset-center/entities/{entity_id}"),
    ("PATCH", "/api/asset-center/entities/{entity_id}"),
    ("GET", "/api/asset-center/entities/{entity_id}/cover"),
    ("POST", "/api/asset-center/entities-from-paths"),
    ("GET", "/api/asset-center/search"),
    # M6-c 附件与 blob 6 条（#5/#9/#18/#19/#30/#31；#20/#21/#22 三条 ffmpeg 硬卡归 D8-A）
    ("POST", "/api/asset-center/blobs"),
    ("POST", "/api/asset-center/entities/{entity_id}/attachments-from-workspace"),
    ("GET", "/api/asset-center/attachments/{attachment_id}"),
    ("GET", "/api/asset-center/attachments/{attachment_id}/blob"),
    ("GET", "/api/asset-center/lookup-attachment"),
    ("PATCH", "/api/asset-center/attachments/{attachment_id}/prompt"),
    # M6-d 物化与画布 4 条（#11/#12/#13/#14）
    ("DELETE", "/api/asset-center/entities/{entity_id}"),
    ("DELETE", "/api/asset-center/entities/{entity_id}/materialize"),
    ("POST", "/api/asset-center/entities/{entity_id}/materialize"),
    ("POST", "/api/asset-center/entities/{entity_id}/drop-to-canvas"),
    # M6-e 建议草稿区 4 条（#26/#27/#28/#29）
    ("POST", "/api/asset-center/suggestions"),
    ("GET", "/api/asset-center/suggestions"),
    ("POST", "/api/asset-center/suggestions/{suggestion_id}/approve"),
    ("POST", "/api/asset-center/suggestions/{suggestion_id}/reject"),
    # M6-f 导入导出 3 条（#15/#16/#17）
    ("GET", "/api/asset-center/entities/{entity_id}/export"),
    ("GET", "/api/asset-center/entities-export"),
    ("POST", "/api/asset-center/import"),
    # ★ D8-A 播放/预览 3 条（#20/#21/#22，三条 ffmpeg 硬卡）：
    # **每条挂两个路由对象**（`@router.get` + 并列
    # `@router.head(include_in_schema=False)`，理由同 `media_files.py` / `thumbnail.py` /
    # `video_playback.py`：FastAPI 的 `generate_unique_id` 取 `methods[0]`；
    # 播放器**就是**先用 HEAD 探长度的）。
    # 注册次序：HEAD 的路由对象**先进表**（`@router.head` 叠在 `@router.get` 下面，
    # 装饰器自下而上生效）。
    ("HEAD", "/api/asset-center/attachments/{attachment_id}/playback"),
    ("GET", "/api/asset-center/attachments/{attachment_id}/playback"),
    ("HEAD", "/api/asset-center/blobs/preview"),
    ("GET", "/api/asset-center/blobs/preview"),
    ("HEAD", "/api/asset-center/blobs/playback"),
    ("GET", "/api/asset-center/blobs/playback"),
)

# ★ 第二证人（`openapi()`）那一份期望值——**与上面的表不同形**：那 3 条 HEAD 路由
# `include_in_schema=False`（`asset_center.py` 的 `@router.head(..., include_in_schema=False)`），
# **根本不进 schema**。⇒ schema 里只有 29 条 GET/POST/PATCH/DELETE。
# **这不是放宽**——仍是集合相等；那 3 个 HEAD 路由对象的存在与 `include_in_schema is False`
# 由 `test_create_app_registers_asset_center_routes` 里那两格单独钉住。
ASSET_CENTER_HEAD_OPERATIONS: tuple[tuple[str, str], ...] = tuple(
    operation for operation in ASSET_CENTER_ROUTE_OPERATIONS if operation[0] == "HEAD"
)
ASSET_CENTER_OPENAPI_OPERATIONS: tuple[tuple[str, str], ...] = tuple(
    operation for operation in ASSET_CENTER_ROUTE_OPERATIONS if operation[0] != "HEAD"
)


def test_create_app_registers_asset_center_routes(tmp_path: Path) -> None:
    """M6 `server.routers.asset_center` → **32 个路由对象 / 32 条 `(方法, 路径)` 全在 `create_app()` 上**。

    ## 这一条为什么**不发请求**

    M6 是**唯一一个"一被请求就在盘上落真东西"的族**：`GET library-status` 都会
    懒开库（`AssetCenterBundleOps` 的根解析 → `~/StardustCanvas/.asset-center`），
    `POST blobs` 更会写附件。所以"挑一条一定成功的路径拿 200"那套做法
    在这里**不能用**——本用例一个请求都不发，只读 `app.routes`。

    ## 代价（照实说，别把它当成了不起的证明）

    | 它证明 | 它**不**证明 |
    |---|---|
    | 那 32 条 `(方法, 路径)` **注册在 app 对象上** ⇒ 请求打上去会进**我们的**处理函数，不是框架 404 | 处理函数**回话对不对**——那是 M6 各包自己那些"夹具自己装 router"的用例的活（它们测路由体，测不到接线，与本文件正好互补） |
    | 注册上去的 endpoint **确实来自 `server.routers.asset_center`**（不是别的模块占了这几个路径） | 服务层/存储层的行为 |

    **两种 404 的身份，本用例不靠请求分**——它靠"这条路在不在 `app.routes` 里"分：
    注释掉 `app.include_router(asset_center_router)` 时，这 32 条**一条都不会出现**
    （见文件末尾「敏感性」）。

    ## 期望值从哪来

    32 条**逐条按 `src/server/routers/asset_center.py` 的装饰器写成**（数法见
    上方长注释）——**不是**从 `router.routes` 反推的，也**不是**从实现反推的。
    路径里的参数名是本仓库的（`{entity_id}` 等），因为钉的是落进路由表的那一串；
    方法按装饰器本身（`@router.post` → `POST`，`@router.get` → `GET`）。

    ## 一个本版本 FastAPI 的坑

    `app.routes` 顶层**没有** include 进来的路径：它们被包成 `_IncludedRouter`
    （**没有 `.path`**）。所以必须走 `_iter_registered_routes` 钻进去——直接扫顶层
    会"一条都数不到"，红得像"没挂上"，其实是"没扫进去"。

    注释掉接线行时本用例红在哪一条，见末尾「敏感性」。
    """
    # 先核表本身：32 条。表被误改时，失败在这一行而不是后面那些长得像业务 404 的断言。
    assert len(ASSET_CENTER_ROUTE_OPERATIONS) == ASSET_CENTER_ROUTE_COUNT
    assert len(set(ASSET_CENTER_ROUTE_OPERATIONS)) == ASSET_CENTER_ROUTE_COUNT

    assert len(ASSET_CENTER_OPENAPI_OPERATIONS) == ASSET_CENTER_ROUTE_COUNT - len(
        ASSET_CENTER_HEAD_OPERATIONS
    )

    workspace = tmp_path / "ws"
    workspace.mkdir(parents=True, exist_ok=True)
    # 只 `create_app`，**不包 TestClient**——包了也不会自动发请求，但离"发请求"更近一步，
    # 这条用例只读路由表，不碰请求面。
    app = create_app(workspace / "canvas.json")

    # ⚠️ 必须走 `_iter_registered_routes`（钻进 `_IncludedRouter`）：本版本的 FastAPI
    # 不在 `app.routes` 顶层摊开 include 进来的路由，直接扫顶层会**一条都数不到**
    # ——那时红的是本用例，但红得**莫名其妙**（看着像"没挂上"，其实是"没扫进去"）。
    asset_center_routes = [
        route
        for route in _iter_registered_routes(app.routes)
        if route.path.startswith(ASSET_CENTER_PREFIX)
        # D-5 那一条住在同一前缀下、但**不是本族的路由**（见 `ASSET_CENTER_INTERNAL_PREFIX`
        # 那段划界）——排掉它，本族的 32 条判据一条都不受影响。
        and not route.path.startswith(ASSET_CENTER_INTERNAL_PREFIX)
    ]

    # ① 条数（挡"少挂"与"多挂/重挂"两个方向）。
    assert len(asset_center_routes) == ASSET_CENTER_ROUTE_COUNT, [
        (sorted(route.methods), route.path) for route in asset_center_routes
    ]
    # ② 逐条：`(方法, 路径)` 集合**正好**是那 32 条——少一条、多一条、方法错一位都红。
    actual_operations = {
        (method, route.path)
        for route in asset_center_routes
        for method in route.methods
    }
    assert actual_operations == set(ASSET_CENTER_ROUTE_OPERATIONS), (
        actual_operations ^ set(ASSET_CENTER_ROUTE_OPERATIONS)
    )
    # ③ 身份：这 32 条的处理函数确实来自 M6 那个模块（路径对、处理器是别人的也拦不住）。
    assert {route.endpoint.__module__ for route in asset_center_routes} == {
        "server.routers.asset_center"
    }
    # ④ 第二证人：`openapi()` 是 FastAPI 从**真挂上去的路由**（含 `include_context`
    # 里的前缀）现生成的——它证明的是"线上打得到"，与 ① 的"路由表里有"不是同一条路。
    #
    # ★ 这一层的期望值**与 ② 那张表不同形**：D8-A 那 3 条 HEAD 路由
    # `include_in_schema=False` ⇒ 不进 schema（理由与处置见 `ASSET_CENTER_OPENAPI_OPERATIONS`
    # 上那段）。**不是放宽**——仍是集合相等。
    openapi_operations = {
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        if path.startswith(ASSET_CENTER_PREFIX)
        and not path.startswith(ASSET_CENTER_INTERNAL_PREFIX)
        for method in operations
    }
    assert openapi_operations == set(ASSET_CENTER_OPENAPI_OPERATIONS), (
        openapi_operations ^ set(ASSET_CENTER_OPENAPI_OPERATIONS)
    )

    # ⑤ 与 ② 的**差**只有 D8-A 那 3 条 HEAD（`include_in_schema=False` 是契约的一部分，
    # 别把它翻成 True：翻了两处会同时红）。
    for _, head_path in ASSET_CENTER_HEAD_OPERATIONS:
        head_routes = [
            route
            for route in _iter_registered_routes(app.routes)
            if route.path == head_path and "HEAD" in route.methods
        ]
        assert len(head_routes) == 1, [sorted(route.methods) for route in head_routes]
        assert head_routes[0].include_in_schema is False, head_routes[0].include_in_schema


# ── 敏感性（注释掉接线行时本用例怎么红）──────────────────────────────
#
# 注释掉 `src/server/app.py` 的 `app.include_router(asset_center_router)` 后，
# 本用例红在断言 ①：过滤后的路由清单为空，失败消息打印那个空清单。它不发请求，
# 所以不依赖"服务还活着"这个前提——见它 docstring 里的取舍。
#
# ── 加路由时的红 ─────────────────────────────────────────────
#
# 断言 ② 是集合**相等**，所以往 `asset_center.py` 加路由而本表未改，它必定红，
# **那不是假红**——它说的是"资产中心的 HTTP 面变了"。红先落在断言 ①（条数闸排在
# 集合差之前），这时看到的是条数不等的断言，还没轮到对称差；把 ① 的期望值改对之后
# 才会轮到 ② 打印对称差。改表时按上面「改这张表的规矩」三处一起改。
#
