"""媒体第 1 条 · 缩略图 · 接线哨兵（**2 个路由对象 / 1 条操作**）。

本文件与 `tests/server/test_app_router_wiring.py` 同属接线哨兵家族，单独成文件。

## 本文件守什么

家族：媒体第 1 条 `server.routers.thumbnail`（2 个路由对象 / 1 条操作）

守的是 `src/server/app.py` 里的：`app.include_router(thumbnail_router)`

**注释掉这一句，本文件对应用例会红**（牙齿见文件末尾）。

## 用例

| 用例 | 盯什么 |
|---|---|
| `test_create_app_registers_thumbnail_route` | 那两个对象挂上了 + ★ 没被排在它前面的路由吃掉 + 真回得出业务 404 |

⚠️ **本文件一个 `include_router` 都没有**——夹具自己把 router 装上，测的就只是路由体、**接线断了永远不红**。接线只来自 `create_app()`。共用零件在 `tests/server/router_wiring_support.py`。

## Why 这一族**发请求**（挑的是“一定失败”的那一格）

`GET /api/thumbnail/<不存在的文件>` 这一路上服务层**先 `os.stat`、后建缓存目录**（`thumbnail_service.py`），文件不在时**一个字节都不落盘、不建库**，所以它满足“只读、不碰盘”那一条要求。200 那一格要看 ffmpeg，不进本文件（`tests/server/test_thumbnail_routes.py` 管它）。
"""


from __future__ import annotations

from pathlib import Path
from typing import Any
from fastapi.testclient import TestClient

from tests.server.router_wiring_support import (
    FRAMEWORK_NOT_FOUND_DETAIL,
    _assert_family_registered,
    _created_app,
    _iter_registered_routes,
    _route_owner,
)


# ── 媒体第 1 条 · 缩略图：**2 个路由对象（1 条操作）** ────
#
# ## 数法（两条独立口径互核）
#
# | 口径 | 怎么数的 | thumbnail |
# |---|---|---|
# | ① 装饰器 | 逐条读 `src/server/routers/thumbnail.py` 里的 `@router.*` | **2**（`serve_thumbnail` 上的 `@router.get` 与 `@router.head`） |
# | ② `router.routes` | `len(server.routers.thumbnail.router.routes)` 的值（只 import，不发请求） | **2** |
#
# **2 个路由对象 / 1 条操作**——两个装饰器叠在**同一个处理函数** `serve_thumbnail` 上
# （`thumbnail.py` 的 `serve_thumbnail` 两个装饰器），路径是**同一个常量** `THUMBNAIL_ROUTE`，
# 值为 `/api/thumbnail/{requested_path:path}`。
# ⚠️ 表里那两行**路径相同、只有方法不同**——所以下面"表自检"里"表内无重复"
# 那条比的是 `(方法, 路径)` 整对（表里没有两条完全相同的行），**不是**路径去重。
#
# ## ★ 第二证人（`openapi()`）那一层**不能用表里的路径**
#
# `openapi()["paths"]` 里是 **`/api/thumbnail/{requested_path}`**：
# ① FastAPI 把转换器后缀 `:path` **抹掉**（`path_format`），② HEAD 那条是
# `include_in_schema=False`（`thumbnail.py` 的 `serve_thumbnail` HEAD 装饰器）**根本不进 schema**。
# 所以本族 ④ 的期望值**另给一份**（`_assert_family_registered` 的 `openapi_operations`
# 形参）：只有一条 `("GET", "/api/thumbnail/{requested_path}")`。**这不是放宽**——
# 仍是集合相等，只是按 schema 里真实存在的那一串写；两条路由对象与 schema 的差
# （HEAD 那一格）由用例里那条 `include_in_schema is False` 钉住。
#
# ## 加这张表的规矩（**与 M6 / M7 / 终包 / 存储那几段同一写法**）
#
# 集合相等 + 条数相等 ⇒ **router 里多一条，对应用例就会红**（打印对称差）；
# ⚠️ **加路由的包不许碰 `app.py`**——加路由是 router 包的活、接线是接线包的活。

# **判据数 = 2**（**路由对象**数；操作只有 1 条，见上）。改它之前先重数一遍（数法见上）。
THUMBNAIL_ROUTE_COUNT = 2
THUMBNAIL_ROUTES_MODULE = "server.routers.thumbnail"

# 两个路由对象共用的那一条路径，**与 `thumbnail.py` 的 `THUMBNAIL_ROUTE` 同值**
# （★ 不 import 那个常量：它一变，本表应当**红**，而不是悄悄跟着变）。
THUMBNAIL_ROUTE_PATH = "/api/thumbnail/{requested_path:path}"
THUMBNAIL_OPERATIONS: tuple[tuple[str, str], ...] = (
    # **注册次序就是这两行**：`@router.head` 叠在 `@router.get` **下面**，
    # 装饰器自下而上生效 ⇒ HEAD 的路由对象**先进表**。⚠️ 集合比不出次序，
    # 这里按注册次序写是为了让表**读起来就是路由表**。
    ("HEAD", THUMBNAIL_ROUTE_PATH),
    ("GET", THUMBNAIL_ROUTE_PATH),
)

# ★ 第二证人（`openapi()`）那一份期望值——**与上面的表不同形**，理由见上：
# 转换器后缀被抹掉、HEAD 不进 schema ⇒ schema 里只有这一条。
# `app.openapi()["paths"]` 里以 `/api/thumbnail` 开头的只有这一个键，值是 `["get"]`，
# **不是**从实现或路由表反推的。
THUMBNAIL_OPENAPI_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("GET", "/api/thumbnail/{requested_path}"),
)

# ★ 次序哨兵用的一组探针（见 `test_create_app_registers_thumbnail_route`）：
# 一条平铺、一条带嵌套目录——`{requested_path:path}` **吃斜杠**，两层都得问。
THUMBNAIL_PREFIX = "/api/thumbnail"
THUMBNAIL_PROBE_PATHS: tuple[str, ...] = (
    "/api/thumbnail/wiring-probe.mp4",
    "/api/thumbnail/nested/dir/wiring-probe.mp4",
)

# 上面那个"真请求"打的路径：**一定不存在**（用例不建它，也不该建）。
THUMBNAIL_MISSING_PROBE_PATH = "/api/thumbnail/wiring-probe-does-not-exist.mp4"
# 这一格回的话：`thumbnail.py` 的 `serve_thumbnail` 借 `_not_found_with` 拼的 `{"code":..., "message":...}`
# （两个常量：`FILE_NOT_FOUND_MESSAGE`「文件不存在」+ `FILE_NOT_FOUND_CODE`；
# 取值见 `thumbnail.py` 的模块常量）。
THUMBNAIL_FILE_NOT_FOUND_BODY: dict[str, Any] = {
    "code": "FILE_NOT_FOUND",
    "message": "文件不存在",
}


def test_create_app_registers_thumbnail_route(tmp_path: Path) -> None:
    """媒体第 1 条 `server.routers.thumbnail`（2 个路由对象 / 1 条操作）→
    **那两个对象真挂在 `create_app()` 上、没被任何排在它前面的通配吃掉、而且真回得出业务 404**。

    ## 这一条**发请求**——为什么它够格

    `GET /api/thumbnail/<不存在的文件>` 这一路上，服务层的次序是**先 `os.stat`、后建缓存目录**
    （`os.stat`（`src/canvas/thumbnail_service.py` 的 `Thumbnail.get_thumbnail`）抛 `ThumbnailSourceNotFoundError`
    → `thumb_dir.mkdir` **根本走不到**）⇒ **文件不在时一个字节都不落盘、不建库**
    （路由侧 `thumbnail.py` 的 `serve_thumbnail` 只 `JSONResponse` 拼个体）。所以本文件那条"只读、不碰盘"的
    要求它满足（M10-a 那三条"够格发请求"同理）。

    ## 为什么挑"一定失败"的那一格（与 M5 那条同一出发点）

    | 情形 | 这一格回什么 |
    |---|---|
    | (a) `app.py` 那一行没写（路由没注册） | **404** 框架体 `{"detail": "Not Found"}`（**没有 `code` 键**） |
    | (b) 注册了、文件不在 | **404** 业务体 `{"code": "FILE_NOT_FOUND", "message": "文件不存在"}` |

    **两个身份都是 404**，所以这条用例**不靠状态码分**——靠**体相等**（`(a)` 那格是
    `{"detail": ...}`，整体比必红）+ 体里**没有** `detail` 键。
    ⚠️ 这一族**没有"一定成功"的路径可挑**：200 那一格要真视频 + 真 ffmpeg
    （没配 `FFMPEG_PATH` 时是 **500 + `FFMPEG_UNAVAILABLE`**，但**看环境**，
    不进本文件；状态码与响应体的判据在 `tests/server/test_thumbnail_routes.py`，
    与本文件互补）。

    ## ★ 次序哨兵：本族**次序不承重**，哨兵钉的是"没被排在它前面的路由吃掉"

    M8 那条（`/files/id/{asset_id}` 必须排在 `/files/{requested_path:path}` 之前）
    要靠"先后下标"来钉；本族的判据不同：**能匹配 `/api/thumbnail/…` 的只有本族这两条路由**，
    所以接线位放在哪里，真视频那一格都回 `200` + `image/jpeg`，
    文件不在那一格都回业务 `404` `FILE_NOT_FOUND`。**没有"哪一种次序回 404"这回事。**

    根因（读路由表就能看出来）：`{requested_path:path}` 虽然**吃斜杠**，但全表
    **没有任何一条路径能匹配 `/api/thumbnail/…`**——另两条通配是
    `/files/{requested_path:path}`（`media_files.py`）与 `/api/assets/{folder:path}`
    （`src/server/routers/asset_surface.py` 的 `get_assets_by_folder`），前缀不同。所以**次序在本族不承重**，
    `app.py` 里那一行按追加约定排在末尾即可。

    ⇒ 哨兵因此写成**"第一条能吃下 `/api/thumbnail/…` 的路由必须是我们这条"**：
    它现在恒真，但它守的是**将来**——谁在它前面插一条更宽的通配
    （或把前缀改窄/改宽撞上），这一句当场红，并且打印出**接住请求的那条是谁**。
    这比"钉死某一行必须排在某个固定下标"更接近这条约束的本体（M8 那条的哨兵同理，
    只是那边现在**已经**会被吃，所以它还能用"先后下标"写得那么硬）。

    ## 期望值怎么写

    路径 / 方法**按 `thumbnail.py` 的装饰器写死**（`@router.get`、`@router.head`，
    路径是 `THUMBNAIL_ROUTE` 的值），**不是**从 `router.routes` 反推、
    **不是**从 openapi 反推；那一格 404 体按 `serve_thumbnail` 拼的常量写死。★ 两处**都写死在表里、
    没有 import 被测常量**（常量一变本表该红）。

    牙齿见文件末尾（注释掉 `app.py` 的 `include_router(thumbnail_router)` → 只红本用例）。
    """
    app = _created_app(tmp_path)
    _assert_family_registered(
        app,
        THUMBNAIL_OPERATIONS,
        THUMBNAIL_ROUTES_MODULE,
        THUMBNAIL_ROUTE_COUNT,
        # ★ ④ 那一层另给期望值（schema 里是 `/api/thumbnail/{requested_path}`）：理由见
        # 上面那张表旁边那一段。**不是放宽**——仍是集合相等。
        openapi_operations=THUMBNAIL_OPENAPI_OPERATIONS,
    )

    # ★ 次序哨兵：**读路由表，不发请求**——问的是"第一条能吃下 `/api/thumbnail/…` 的路由是谁"。
    thumbnail_paths = [
        route.path
        for route in _iter_registered_routes(app.routes)
        if route.path.startswith(THUMBNAIL_PREFIX)
    ]
    # 条数先钉住：有人往这一族**插进第三条** `/api/thumbnail/…` 时，下面那条哨兵会被架空
    # （它只看"谁排第一"）——所以条数也钉。⚠️ 它红了先看是谁加了路由：**那多半是 HTTP 面
    # 真的变了**（同 M6 那张表红的时候的道理），别顺手改数字。
    assert len(thumbnail_paths) == THUMBNAIL_ROUTE_COUNT, thumbnail_paths
    for probe in THUMBNAIL_PROBE_PATHS:
        matchers = [
            (sorted(getattr(route, "methods", None) or ()), route.path, _route_owner(route))
            for route in _iter_registered_routes(app.routes)
            if getattr(route, "path_regex", None) is not None
            and route.path_regex.match(probe) is not None
        ]
        assert matchers, f"全表没有一条路由能匹配 {probe!r}（连缩略图那条也没挂上？）"
        # ★ 排第一的那条**必须是我们这条**：不是"我们也在名单里"——是"轮不到别人先接"。
        assert matchers[0][2] == THUMBNAIL_ROUTES_MODULE, (
            f"★ 次序错了：{probe!r} 被排在缩略图路由**之前**的 {matchers[0][1]!r} "
            f"（来自 {matchers[0][2]}）接走了 ⇒ `/api/thumbnail/…` 的请求再也到不了我们这条。"
            "把 `app.py` 里 `app.include_router(thumbnail_router)` 挪到那条之前。"
            "全表命中清单（按表内先后）：" + repr(matchers)
        )

    # ④ 与路由表的**差**只有一处：HEAD 那条 `include_in_schema=False`（`thumbnail.py` 的 `serve_thumbnail` HEAD 装饰器）
    # ——它是契约的一部分（别把它翻成 True：schema 里会多出第二个方法，④ 的期望值也得跟着改）。
    head_routes = [
        route
        for route in _iter_registered_routes(app.routes)
        if route.path == THUMBNAIL_ROUTE_PATH and "HEAD" in route.methods
    ]
    assert len(head_routes) == 1, [sorted(route.methods) for route in head_routes]
    assert head_routes[0].include_in_schema is False, head_routes[0].include_in_schema

    # ★ 真请求那一格（**唯一一个发请求的断言点**，理由见 docstring 头两段）。
    with TestClient(app) as client:
        response = client.get(THUMBNAIL_MISSING_PROBE_PATH)

    # (a) 没接线时这里是框架 404 `{"detail": "Not Found"}` ⇒ 整体比这一句必红。
    assert response.status_code == 404, response.text
    assert response.json() == THUMBNAIL_FILE_NOT_FOUND_BODY, response.text
    assert FRAMEWORK_NOT_FOUND_DETAIL not in response.text, response.text


# ── 突变验证（媒体第 1 条 · 缩略图）────────────────
#
# 跑法：**改坏 → 跑 → 改回**，前后 `app.py` 一致才算验完。
#
# | 改哪一处 | 是哪一条红 | 红在哪一句 |
# |---|---|---|
# | 注释 `app.include_router(thumbnail_router)` | `test_create_app_registers_thumbnail_route`（**只此一条**） | `_assert_family_registered` 的**② 差集**：右集里躺着那两条（`GET`/`HEAD` 各一），左集是**空集** |
# | ★ **在那一句之前插一条更宽的通配**（`app.add_api_route("/api/{shadower:path}", …)`） | 同上（**只此一条**） | **次序哨兵那一句**：`★ 次序错了：'/api/thumbnail/wiring-probe.mp4' 被排在缩略图路由**之前**的 '/api/{shadower:path}' （来自 server.app）接走了`，并把全表命中清单按表内先后打了出来 |
#
# ★ **注释掉 `include_router` 那一处是本族的牙**（改它，只有守它的那一条红）。
# 它红在 ② 而**不是** ③/④：家族断言的四层里，差集最先说得清"少了哪两条"。
#
# ★ **次序哨兵的牙必须用"插一条更宽的通配"来测，不能靠"换位"**：
# 能匹配 `/api/thumbnail/…` 的路由只有本族这一条，**换位不会让它红**——
# 谁想验它的牙，就得插一条真能兜住它的路由。
# ⚠️ 别把"换位了还是绿的"读成"这条哨兵是装饰"：它守的是"**将来**有人在它前面插更宽的通配"。
#
