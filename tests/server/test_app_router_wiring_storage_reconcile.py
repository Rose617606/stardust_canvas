"""存储 · 对账触发 · 接线哨兵（**1 条 + 一条不守 `app.py` 的 405 哨兵**）。

从 `tests/server/test_app_router_wiring.py` 拆出来的一个家族文件（按家族拆文件，断言未改）。

## 本文件守什么

家族：存储 · 对账触发 `server.routers.assets_reconcile`（1）

守的是 `src/server/app.py` 里的：`app.include_router(assets_reconcile_router)`

**把这一行注释掉，本文件对应用例会红**（各族的牙齿见文件末尾那一段）。

## 用例

| 用例 | 盯什么 |
|---|---|
| `test_create_app_registers_assets_reconcile_route` | 那一条在不在 `app.routes` 上（只读路由表） |
| `test_未接线_这条路回的是405不是404_且说明是GET` | ★ **机制级**判据：这条路“没接线”的签名是 **405 + `allow: GET`**，不是 404 |

⚠️ **本文件一个 `include_router` 都没有**（夹具自己把 router 装上，测的就是路由体、**接线断了永远不红**）。`create_app()` 里那几行是唯一的接线位置。共用零件在 `tests/server/router_wiring_support.py`。

## ★ 这一族的特殊之处：没接线的签名不是 404

`GET /api/assets/{folder:path}`（`src/server/routers/asset_surface.py` 的 `GET_ASSETS_BY_FOLDER_PATH`）**盖住了整条** `/api/assets/reconcile`——路径匹配得上（`{folder:path}` 吃斜杠），只是方法对不上 ⇒ Starlette 回 **405 + `allow: GET`**。所以这条路上**别写**“回 404 就是没接线”的哨兵（那条断言在这条路上永远不红，是装饰）。

两条用例的分工：上面那条钉**状态级**（`create_app()` 挂没挂），下面那条钉**机制级**——它只挂那条 GET 通配、**不挂**这条 POST 的裸 app，所以**不随接线翻面**（`create_app()` 一旦挂上这条 POST，405 那个状态就不可观测了）。

⚠️ 本文件里那一条 `unwired.include_router(asset_surface_router)` 是**故意**的：它挂在一个**裸 `FastAPI()`** 上（不是 `create_app()`），钉的正是“有影子、这条 POST 不挂 ⇒ 405”这条机制。**它不是夹具自装**（没有为被测 app 补任何接线；`unwired` 上本来就不该有这条 POST）。
"""


from __future__ import annotations

from pathlib import Path
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server.routers.asset_surface import router as asset_surface_router
from tests.server.router_wiring_support import (
    _assert_family_registered,
    _created_app,
    _iter_registered_routes,
)


# ── 存储 · 对账触发：**1 条** ─────────────────────
#
# ## 数法（两条独立口径互核）
#
# | 口径 | 怎么数的 | assets_reconcile |
# |---|---|---|
# | ① 装饰器 | 逐条读 `src/server/routers/assets_reconcile.py` 里的 `@router.*` | **1** |
# | ② `router.routes` | `len(server.routers.assets_reconcile.router.routes)`（只 import，不发请求） | **1** |
#
# 两条口径同数，且都打出 `("POST", "/api/assets/reconcile")` 这一条。
# 表里那一格与 `src/server/routers/assets_reconcile.py` 的 `RECONCILE_PATH`
# 常量字面值一致；`RECONCILE_PATH` 一改名或改值，这一格就要回来核对
# （表钉的是路由模块对外暴露的那一条路径）。
#
# ## ★ 这一族的"没接线"签名是 **405**，不是 404
#
# `GET /api/assets/{folder:path}`（`src/server/routers/asset_surface.py` 的 `GET_ASSETS_BY_FOLDER_PATH`；装饰器在 `get_assets_by_folder`）**盖住了
# 整条** `/api/assets/reconcile`——路径匹配得上（`{folder:path}` 吃斜杠），只是方法对不上
# ⇒ Starlette 回 **405 + `allow: GET`**。所以：
#
# * 这条路上**别写**"回 404 就是没接线"的哨兵（它永远不红，看着像在守、其实没有牙）；
# * 状态级判据在 `tests/server/test_assets_reconcile_route.py` 的
#   `test_接线后_POST_回的是201不是405`：`create_app` 现在自己挂这一条，
#   405 那个状态**不可观测**（同一条路径改收 POST）。
#   本文件接住这个口径的办法是钉**机制**：见
#   `test_未接线_这条路回的是405不是404_且说明是GET`
#   （不搭 `create_app`，所以不随接线翻面）。
#
# ## 加这张表的规矩（M6/M7 同此）
#
# 集合相等 + 条数相等 ⇒ **router 里多一条，对应用例就会红**（打印对称差）；
# ⚠️ **加路由的包不许碰 `app.py`**——加路由是 router 包的活、接线是接线包的活。
ASSETS_RECONCILE_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("POST", "/api/assets/reconcile"),
)
ASSETS_RECONCILE_ROUTE_COUNT = 1
ASSETS_RECONCILE_ROUTES_MODULE = "server.routers.assets_reconcile"

# 上面那一格的同一串（405 哨兵要用）。与 `src/server/routers/assets_reconcile.py` 的 `RECONCILE_PATH` 常量一致。
ASSETS_RECONCILE_PATH = "/api/assets/reconcile"
# 盖住它的那条 GET 通配（`src/server/routers/asset_surface.py` 的 `GET_ASSETS_BY_FOLDER_PATH` 字面值）。★ **写死字面值、不 import
# 那个常量**：它一变，405 哨兵应当**红**（红的意思是"405 那套说法要重读"，不是"别人撞了"）。
ASSETS_SHADOW_PATH = "/api/assets/{folder:path}"


def test_create_app_registers_assets_reconcile_route(tmp_path: Path) -> None:
    """存储 · 对账触发 `server.routers.assets_reconcile`（1）→ **那一条在 app 上**。

    ## 这一条也不发请求

    `POST /api/assets/reconcile` 一被请求就**真走盘**：一轮对账要读忽略集、走盘、可能真入册
    或真标 missing，**并把整份 `vault.json` 写回去**（`run_reconcile_locked` 那一套）。
    接线测试不替别的模块管收尾，所以这里**只读路由表**——
    路由体的判据在 `tests/server/test_assets_reconcile_route.py`（夹具自己 `include_router`，
    与本文件互补）。

    ## ★ 这一族的"没接线"签名是 **405**，不是 404

    见上面那段（`GET /api/assets/{folder:path}` 盖住整条路径）。本用例这条判据
    **与签名是 405 还是 404 无关**：它是集合相等 + 条数相等，接线一撤，对称差里就躺着
    `("POST", "/api/assets/reconcile")` 这一条。⚠️ **别**为了让"没接线"也能被看见而在本用例里
    补一条 `assert 404`——那条断言在这条路上**永远不红**（它是装饰）；
    405 那个口径由下一条 `test_未接线_这条路回的是405不是404_且说明是GET` 钉住。

    牙齿见末尾「牙齿记录」（把 `app.py` 里那一行注释掉 → 只红这一条用例）。
    """
    app = _created_app(tmp_path)
    _assert_family_registered(
        app,
        ASSETS_RECONCILE_OPERATIONS,
        ASSETS_RECONCILE_ROUTES_MODULE,
        ASSETS_RECONCILE_ROUTE_COUNT,
    )


def test_未接线_这条路回的是405不是404_且说明是GET() -> None:
    """★ "没接线"在这条路上看到的是 **405 + `allow: GET`**，不是框架 404。

    ## 为什么这么判

    `GET /api/assets/{folder:path}`（`src/server/routers/asset_surface.py` 的 `GET_ASSETS_BY_FOLDER_PATH`；装饰器在 `get_assets_by_folder`）与
    `POST /api/assets/reconcile` **路径匹配得上**（`{folder:path}` 吃斜杠），只是方法对不上
    ⇒ Starlette 回 **405**，并在 `allow` 里说清它只收 **GET**。于是：

    * 在这条路上写"404 = 没接线"的哨兵**没有牙**；
    * 要看"接线断没断"，看到的**不是 404**。

    ## 为什么不搭 `create_app`（2a 钉状态级，这里钉机制级）

    2a 钉的是**状态级**：真 `create_app` **不** `include_router` 时的那个 405；
    `create_app` 现在自己挂这一条，**405 那个状态不可观测**（状态级判据在
    `tests/server/test_assets_reconcile_route.py` 的
    `test_接线后_POST_回的是201不是405`）。所以这里钉的是
    **机制级**：只挂那条 GET 通配、**不挂**这条 POST 的裸 app——与 `create_app` 接线与否无关，
    **不会随接线翻面**。

    一个请求发到裸 app 上：路由查找在处理器之前就结束，**没有业务代码跑、不建库、不落盘**
    （同 M10-a 那三条"够格发请求"的理由）。
    """
    unwired = FastAPI()
    unwired.include_router(asset_surface_router)

    # 先钉"影子还在"：它若改名/挪位，红在这一行（说得清楚），而不是红在下面那个 404 上。
    shadow_paths = [
        route.path
        for route in _iter_registered_routes(unwired.routes)
        if route.path == ASSETS_SHADOW_PATH and "GET" in route.methods
    ]
    assert shadow_paths == [ASSETS_SHADOW_PATH], shadow_paths

    with TestClient(unwired) as client:
        response = client.post(ASSETS_RECONCILE_PATH)

    assert response.status_code == 405, response.text
    assert response.headers["allow"] == "GET"


# ── 存储 · 对账触发：牙齿记录 ───────────────────────────
#
# 跑法：改一处 → 跑 → 改回，开工与收工的文件内容一致才作数
# （`app.py` 与本文件都按这个办法核对改回后的内容）。
# 命令：`pytest -q tests/server/test_app_router_wiring.py`。
#
# | 改哪里 | 结果 | 红哪一条 |
# |---|---|---|
# | 注释 `app.include_router(assets_reconcile_router)` | 只红一条 | `test_create_app_registers_assets_reconcile_route`（**只此一条**） |
# | 注释这一行的 **import**（`from server.routers.assets_reconcile import router as ...`） | 除 405 哨兵外全红 | 任何建 `create_app()` 的用例都倒在 `NameError` 上 |
# | ★ 抽掉**影子**（它不在 `app.py`，在本文件那条 405 哨兵里：注释 `unwired.include_router(asset_surface_router)`） | 只红一条 | `test_未接线_这条路回的是405不是404_且说明是GET`（**只此一条**，红在 `shadow_paths` 那一句） |
#
# ★ **一行接线对一条用例，是本族的牙**：注释掉 include 那一行，只有守它的那一条红，
# 差集里躺着 `("POST", "/api/assets/reconcile")` 这一条（条数闸与差集都过得去：
# 表长没变、只是 `actual` 少一条）。
#
# ★ **import 行与 include 行是两种牙**：`app.py` 里 include 断了只红守它的那一条，
# import 断了**凡是 `create_app()` 的都红**。⚠️ 所以"接线断了"看到一大片红时，
# **先看 import 行**，别按"谁撞了谁"排查。活着的是 405 哨兵——
# 它**故意**不搭 `create_app`（见它 docstring），
# 所以它同时是"这一族里唯一不受 `app.py` 状态影响的那一条"。
#
# ★ **405 哨兵有自己的反向牙**：抽掉影子（那条 GET 通配）它当场红，
# 红在 **`shadow_paths == [ASSETS_SHADOW_PATH]`** 那一句——**不是**红在 `status_code == 405`。
# 这正是先钉影子的用意：机制一改名/挪位，先说话的是"影子不在了"，
# 而不是"怎么回了 404"（后者会被误读成"接线掉了"）。
# ⚠️ 它**不受** `app.py` 接线状态影响（前两次突变里它都绿）——
# 因为它钉的是**机制**（有影子、这条 POST 不挂 ⇒ 405），不是某个 app 的状态。
#
