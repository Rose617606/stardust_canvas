"""依赖图五条 · 接线哨兵（**5 个路由对象 / 5 条操作 / 1 条用例**）。

## 本文件守什么

家族：D8-B `server.routers.dependencies`（依赖图那五个路由对象）

守的是 `src/server/app.py` 里的 `app.include_router(dependencies_router)` 这一行
（`dependencies.py` 模块 docstring 末尾记着它该挂在哪）。

**注释掉那一行，本文件对应用例会红**（判据见文件末尾那段说明）。

## 用例

| 用例 | 盯什么 |
|---|---|
| `test_create_app_registers_dependencies_routes` | 那 5 条在不在 `app.routes` 与 `openapi()` 上、五条样路径是不是**各恰 1 命中** |

⚠️ **本文件一个 `include_router` 都没有**：夹具若自己把 router 装上，测的就是路由体、
**接线断了永远不红**。`create_app()` 里那一行是唯一的接线处。共用零件在
`tests/server/router_wiring_support.py`。

## Why 这一族**不发请求**

五条一被请求就走 `_dependencies_service_for_app`（`src/server/routers/dependencies.py`）的懒建服务——它
`asset_center=` 走 `server.routers.asset_center._asset_center_service_for_app`（**同一个
懒建入口**，同一个库只能有一个 bundle：`~/StardustCanvas/.asset-center`）。那个目录是真实写入的
运行数据，碰一次就变。所以本用例只读路由表 + `openapi()`，**一个请求都不发**
（与 M6 / M7 两族一样；判据四层里没有任何一层需要请求）。

## 数法（两条独立口径互核）

| 口径 | 怎么数的 | 结果 |
|---|---|---|
| ① 装饰器 | 逐条读 `src/server/routers/dependencies.py` 里的 `@router.*` | **5**（`get_upstream` ／ `get_downstream` ／ `get_inputs` ／ `add_dependency` ／ `remove_dependency`） |
| ② `router.routes` | `len(server.routers.dependencies.router.routes)`（只 import，不发请求） | **5** |

**5**，两条口径同数；`router.routes` 逐条打出来的路径 / 方法与下表相同。

## 与 `tests/server/test_dependencies_routes.py` 的分工（**别把两边当成重复**）

那个文件的夹具是**裸 `FastAPI()` ＋ `app.include_router(dependencies_router)`**
（该文件自写「本包不碰 `app.py`、接线由调度者做」），测的是**路由体**：五条的状态码族 /
DTO 逐格消息 / 四张 SQLite 约束映射 / 真库往返。★ **正因为它自己补了
那一行**，`app.py` 里那一行**有没有**它都照绿 ⇒ 它**测不到**「那一行在不在」这一格。
本用例守的正是这一格——两者互补。

⚠️ **这一条本文件不处理**：那个文件里 `app.include_router(dependencies_router)` 那一行是
**活的自装行**；但它与媒体四条那几格**不同**：它是**裸 `FastAPI()`**、不是 `create_app()`
再加一行 ⇒ 接线落地后**没有重复注册**（与 D-5 / 技能包那两格同形）。
判别与处置归复核／清债，**不归本文件**。

## 与 M6 / M7 那两张表的关系

本文件单立一族（**5**，不与任何既有表合并）：M6 那张表的口径是「资产中心的 HTTP 面」
（三条断言都按家族写：前缀过滤 + `endpoint.__module__`），把本族塞进去会把那个口径弄没，
也会让「一行 `include_router` ↔ 一条用例」退化。⇒ **新族新表**，M6／M7 接线包也是
这么分表的。
"""


from __future__ import annotations

from pathlib import Path

from tests.server.router_wiring_support import (
    _assert_family_registered,
    _created_app,
    _iter_registered_routes,
    _route_owner,
)


# ── D8-B 依赖图：**5 条**（按 router 模块的常量与装饰器逐条数出来的，不从实现反推）──
#
# ## 五条 `(方法, 路径)` 与 router 模块的常量、装饰器一致
#
# | # | `(方法, 路径)` | 出处 |
# |---|---|---|
# | 1 | `GET /api/dependencies/{asset_id}/upstream` | `src/server/routers/dependencies.py` 的 `UPSTREAM_ROUTE` ＋ `get_upstream` 的 `@router.get(...)` |
# | 2 | `GET /api/dependencies/{asset_id}/downstream` | `src/server/routers/dependencies.py` 的 `DOWNSTREAM_ROUTE` ＋ `get_downstream` 的 `@router.get(...)` |
# | 3 | `GET /api/dependencies/{asset_id}/inputs` | `src/server/routers/dependencies.py` 的 `INPUTS_ROUTE` ＋ `get_inputs` 的 `@router.get(...)` |
# | 4 | `POST /api/dependencies` | `src/server/routers/dependencies.py` 的 `ADD_DEPENDENCY_ROUTE` ＋ `add_dependency` 的 `@router.post(..., status_code=201)` |
# | 5 | `DELETE /api/dependencies/{dependency_id}` | `src/server/routers/dependencies.py` 的 `DELETE_DEPENDENCY_ROUTE` ＋ `remove_dependency` 的 `@router.delete(...)` |
#
# 控制器前缀 `api/dependencies` **已并进各常量**（本仓 `include_router` 无
# `prefix=` 用法）。按 M8 那条规矩：钉的是**落进 `app.routes` 的那一串**，所以常量与
# 装饰器怎么写就怎么列。
# ⚠️ 本族 **5 个路由对象 / 5 条操作**（三条 GET 都是 **plain GET、没有并列 HEAD**——本仓
# 判据是「只有字节流那族显式 `@router.head`」，JSON 路由一律 plain GET，`project_assets`
# 等也一样；Starlette 对 GET 路由自动含 HEAD，行为不缺）。
# ⚠️ 状态码（200 / 200 / 200 / **201** / 200）**不进本用例的判据**：判据钉的是
# `(方法, 路径, 模块)` 三元组与条数；状态码族与体形状归
# `tests/server/test_dependencies_routes.py` 那一族。
DEPENDENCIES_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("GET", "/api/dependencies/{asset_id}/upstream"),
    ("GET", "/api/dependencies/{asset_id}/downstream"),
    ("GET", "/api/dependencies/{asset_id}/inputs"),
    ("POST", "/api/dependencies"),
    ("DELETE", "/api/dependencies/{dependency_id}"),
)

# **判据数 = 5**（路由对象数 = 操作数，本族没有 HEAD 第二格）。要改这个数，先按模块
# docstring 的数法重数一遍。
DEPENDENCIES_ROUTE_COUNT = 5

# ③ 那条身份断言的期望值。
DEPENDENCIES_ROUTES_MODULE = "server.routers.dependencies"

# ★ 前向保险用的**样路径**（把参数段换成具体值）：每条样路径只该被本族那一条路由接住，
# 反向也不该吃掉别人带参路由的样路径。将来若有人在本族**前面**插一条更宽的通配
# （`/api/dependencies/{x:path}` 就够），这条当场红，并打印出**接住它的那条是谁**
# （`_route_owner`）。
DEPENDENCIES_SAMPLES: tuple[tuple[str, str], ...] = (
    ("GET", "/api/dependencies/asset-1/upstream"),
    ("GET", "/api/dependencies/asset-1/downstream"),
    ("GET", "/api/dependencies/asset-1/inputs"),
    ("POST", "/api/dependencies"),
    ("DELETE", "/api/dependencies/7"),
)

# ## 加这张表的规矩（**与 M6 / M7 / 终包 / 存储 / 媒体四条那几段同一句**）
#
# 集合相等 + 条数相等 ⇒ **router 里多一条，本用例就会红**（打印对称差）：
#
#   1. 上面那张表加/删/改那一行（**按装饰器写**——路径是模块常量时，回常量定义取值）；
#   2. `DEPENDENCIES_ROUTE_COUNT` 跟着改；
#   3. 本文件「数法 / 对账」两块里的数跟着改。
#
# ⚠️ **加路由的包不许碰 `app.py`**：加路由是 router 包的活、接线是接线包的活，
# 两件事各改各的格子，**互不代劳**。


def test_create_app_registers_dependencies_routes(tmp_path: Path) -> None:
    """依赖图 `server.routers.dependencies`（5）→ **那五条挂在 `create_app()` 上、
    五条样路径各恰 1 命中**。

    ## 这一条**不发请求**（与 M6 / M7 同一条理由，入口在 `_dependencies_service_for_app`）

    五条一被请求就走懒建服务，`asset_center=` 那一路会**在盘上开真库**
    （`~/StardustCanvas/.asset-center`，M6 / M7 两族也避开它）。
    所以只 `create_app()` + 读路由表 + `openapi()`，**一个请求都不发**。

    ## 代价（别把它当成了不起的证明）

    | 它证明 | 它**不**证明 |
    |---|---|
    | 那 5 条注册在 app 对象上 ⇒ 请求打上去会进**我们的**处理函数，不是框架 404 | 处理函数**回话对不对**——那是 `tests/server/test_dependencies_routes.py` 里那些「夹具自己装 router」的用例的活（它们测路由体、测不到接线，与本文件正好互补） |
    | 占住这 5 个路径的**是** `server.routers.dependencies`（不是别的模块顶了同样的路径）；五条样路径各恰 1 条能吃下 | 服务层 / 存储层的行为——**一个字都没证** |

    两种 404 的身份，本用例**不靠请求分**——它靠「这条路在不在路由表里」分。

    ## 期望值从哪来

    5 条**按 `dependencies.py` 的常量与装饰器逐条列出**——**不是**从 `router.routes` 反推、
    **不是**从实现反推、**不是**从 openapi 反推。路径里的参数名用本仓库的
    （`{asset_id}` / `{dependency_id}`，不是 `:assetId` / `:id` 那种写法），因为钉的是
    **落进路由表的那一串**；方法按装饰器本身写。

    ## 次序与碰撞

    1. 接线后，五条样路径**各恰好 1 条**能吃下（全是 `server.routers.dependencies`，
       方法也对上）；**反向**也成立：本族五条正则不会吃下任何别人带参路由的样路径
       ⇒ 两个方向都恰好 1 对 1，`app.py` 里那一行**放哪儿都行**，本用例**不断言次序**
       （别把 M8 那条的形状套过来）。⚠️ 接线前的总数里已含别的包加进来的路由
       （O-1、O-2、D8-A 那几笔），别把增量都算到本包头上。
    2. **全表吃斜杠的通配**是三条路径 / 五个路由对象（`/api/assets/{folder:path}`、
       `/files/{requested_path:path}`、`/api/thumbnail/{requested_path:path}`）——前缀都
       碰不到 `/api/dependencies`，**一条都盖不到**本族。
    3. **`openapi()` 第二证人**：五条在 `openapi()` 里逐条同形（GET×3 / POST / DELETE）——
       本族路径没有 `:path` 转换器可抹、没有 HEAD、没有 `include_in_schema=False` ⇒ ④ 的
       期望值**不需要另给** `openapi_operations`（与 M6 / M7 / 终包那几族同一个默认口径）。
    4. **请求签名**（进程内 `TestClient`；探的四枪都**死在闸上**——DTO 闸 / `ParseIntPipe`
       对位那一关，**不进服务层、不碰 `app.state`、不在盘上开库**；`inputs` 那条**没有
       query DTO**（未知 query 放行 ⇒ 会进服务层）⇒ **不探，只作注明**）：没接线时四枪全
       **404 ＋ 框架体 `{"detail": "Not Found"}`**；接线后同一批请求带上业务码
       `INVALID_REQUEST`（框架 404 给不出 `code`）。

    ## 牙齿（注释掉 `app.py` 那一行 ⇒ 本用例恰红）

    手法：把 `app.include_router(dependencies_router)` **注释掉** → 跑本文件 → **恰红本条**
    （失败消息**不是**框架那条 `{"detail": "Not Found"}`，而是差集打印出缺的五条）→
    改回 → 复跑转绿。判据见文件末尾那段说明。
    """
    # 先核表本身：5 条、表内无重复。表被误改时，失败在这一行而不是后面那些差集断言。
    assert len(DEPENDENCIES_OPERATIONS) == DEPENDENCIES_ROUTE_COUNT
    assert len(set(DEPENDENCIES_OPERATIONS)) == DEPENDENCIES_ROUTE_COUNT

    # 只 `create_app`，**不包 `TestClient`**——与 M6/M7 那两族一样，不发请求。
    app = _created_app(tmp_path)

    # ① 家族判据四层（表自检 / 差集 / 条数 / `openapi()` 第二证人）——与 M6 / M7 及
    # A1…O-1 那几族同一个判据（`router_wiring_support._assert_family_registered`），
    # 期望值是本族自己的表。
    _assert_family_registered(
        app,
        DEPENDENCIES_OPERATIONS,
        DEPENDENCIES_ROUTES_MODULE,
        DEPENDENCIES_ROUTE_COUNT,
    )

    routes = list(_iter_registered_routes(app.routes))

    # ② **五条各恰 1 命中**：逐条按路径收——条数必须是 1，
    #    且那一条是我们的模块、方法对得上（"同一条挂两遍"在这条面前也过不去）。
    for method, path in DEPENDENCIES_OPERATIONS:
        hits = [route for route in routes if route.path == path]
        assert len(hits) == 1, (
            method,
            path,
            [(sorted(route.methods), route.path, _route_owner(route)) for route in hits],
        )
        assert method in hits[0].methods, (method, hits[0].methods)
        assert _route_owner(hits[0]) == DEPENDENCIES_ROUTES_MODULE, _route_owner(hits[0])

    # ③ 前向保险：五条**样路径**（参数段换具体值）拿去找「谁能吃下」——恰 1 条、且是我们。
    #    ⚠️ 它盯的是「**第一个**匹配样路径的路由必须是我们这条」= 前向保险，
    #    不是对当下次序的断言（理由与 `test_app_router_wiring_audio_peaks.py` 那条同形）。
    for method, sample in DEPENDENCIES_SAMPLES:
        catchers = [
            route
            for route in routes
            if getattr(route, "path_regex", None) is not None
            and route.path_regex.match(sample)
            and route.methods
            and method in route.methods
        ]
        assert len(catchers) == 1, (
            method,
            sample,
            [(sorted(route.methods), route.path, _route_owner(route)) for route in catchers],
        )
        assert _route_owner(catchers[0]) == DEPENDENCIES_ROUTES_MODULE, _route_owner(
            catchers[0]
        )


# ── 牙齿说明 ────────────────────────────────────────────────────────
#
# 手法：先把 `src/server/app.py` `cp` 一份到临时目录备份，
# 然后把 `app.include_router(dependencies_router)` **注释掉**，跑：
#
# | 跑法 | 判据 |
# |---|---|
# | 本文件单独 | 恰好本条失败（`test_create_app_registers_dependencies_routes`；失败点在
# `router_wiring_support._assert_family_registered` 的差集断言——打印出缺的那五条
# `(方法, 路径, 模块)`，**不是**框架那条 `{"detail": "Not Found"}`） |
# | 整族（`tests/server -k app_router_wiring`） | 只有本文件这一条失败，其余全绿 |
#
# 改回：把备份 `cp` 回来，再跑一遍应全绿。
