"""媒体第 3 条 · 播放 · 接线哨兵（**2 个路由对象 / 1 条操作**）。

本文件是媒体第 3 条（播放）的接线家族文件：一条用例，守 `create_app()` 的接线。

## 本文件守哪条接线

家族：媒体第 3 条 `server.routers.video_playback`（2 个路由对象 / 1 条操作）

守的是 `src/server/app.py` 里的：`app.include_router(video_playback_router)`

**把这条接线注释掉，本文件对应用例会红**（本族的牙齿见文件末尾那段说明）。

## 用例

| 用例 | 盯什么 |
|---|---|
| `test_create_app_registers_video_playback_route` | 两个对象挂上了 + ★ 次序哨兵 + 三格真请求（400 没给 `source` / 400 坏 `source` / 404 文件不在） |

⚠️ **本文件没有自己调用 `include_router`**（老坑：夹具自己把 router 装上，测的就是路由体、**接线断了永远不红**）。`create_app()` 里的接线是唯一入口。共用零件在 `tests/server/router_wiring_support.py`。

## Why 这一族**发请求**

三格都**不建库、不落盘、不出网**：前两格在**处理器的判据段**就回（连 URL 都不解 / 解 URL 失败），第三格死在服务层的 `os.stat`。200 / `Range` 那两格要看 ffmpeg，不进本文件。

★ 本族路径是固定路径，**次序不承重**；次序哨兵钉的是**前向保险**：将来谁在前面插更宽的通配就会红。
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


# ── 媒体第 3 条 · 播放：**2 个路由对象（1 条操作）** ────
#
# ## 数法（两条独立口径互核）
#
# | 口径 | 怎么数的 | video_playback |
# |---|---|---|
# | ① 装饰器 | 逐条读 `src/server/routers/video_playback.py` 里的 `@router.*` | **2**（`@router.get` + `@router.head`） |
# | ② `router.routes` | `len(server.routers.video_playback.router.routes)`（只 import，不发请求） | **2** |
#
# **2 个路由对象 / 1 条操作**——两个装饰器叠在**同一个处理函数** `serve_video_playback` 上
# （`video_playback.py` 的 `@router.get`／`@router.head` 两个装饰器叠在 `serve_video_playback` 上），路径是**同一个常量** `VIDEO_PLAYBACK_ROUTE`（
# 值是 `/api/asset/video-playback`——**自带 `api/asset/`、
# 不另加 prefix**）。⚠️ 表里那两行
# **路径相同、只有方法不同**，"表内无重复"比的是 `(方法, 路径)` 整对。
#
# ## ★ 第二证人（`openapi()`）那一层**另给一份期望值**
#
# 这条路径里**没有转换器**（不是 `{x:path}`），所以 schema 里的键**就是**
# `/api/asset/video-playback`（不抹后缀）；但 HEAD 那条是 `include_in_schema=False`
# （`video_playback.py` 的 `@router.head` 装饰器），**根本不进 schema**。⇒ 本族 ④ 的期望值另给一份：只有一条
# `("GET", "/api/asset/video-playback")`。**这不是放宽**——仍是集合相等
# （`app.openapi()["paths"]` 里这个键的值是 `["get"]`），两条路由对象与 schema 的差
# （HEAD 那一格）由用例里那条 `include_in_schema is False` 钉住。
#
# ## 加这张表的规矩（M6 / M7 同此）
#
# 集合相等 + 条数相等 ⇒ **router 里多一条，对应用例就会红**（打印对称差）；
# ⚠️ **加路由的包不许碰 `app.py`**——加路由是 router 包的活、接线是接线包的活。

# **判据数 = 2**（**路由对象**数；操作只有 1 条，见上）。改它之前先重数一遍（数法见上）。
VIDEO_PLAYBACK_ROUTE_COUNT = 2
VIDEO_PLAYBACK_ROUTES_MODULE = "server.routers.video_playback"

# 两个路由对象共用的那一条路径，**按 `video_playback.py` 的 `VIDEO_PLAYBACK_ROUTE` 的值写死**
# （★ 不 import 那个常量：它一变，本表应当**红**，而不是悄悄跟着变）。
VIDEO_PLAYBACK_ROUTE_PATH = "/api/asset/video-playback"
VIDEO_PLAYBACK_OPERATIONS: tuple[tuple[str, str], ...] = (
    # **注册次序就是这两行**：`@router.head` 叠在 `@router.get` **下面**，
    # 装饰器自下而上生效 ⇒ HEAD 的路由对象**先进表**（注册出来的顺序是
    # `HEAD /api/asset/video-playback <- server.routers.video_playback`
    # 排在 GET 那条之前）。⚠️ 集合比不出次序，这里按注册次序写是为了让表**读起来就是路由表**。
    ("HEAD", VIDEO_PLAYBACK_ROUTE_PATH),
    ("GET", VIDEO_PLAYBACK_ROUTE_PATH),
)

# ★ 第二证人（`openapi()`）那一份期望值——**与上面的表不同形**，理由见上：
# 本族没有 `:path` 后缀可抹，只有 HEAD 那条不进 schema ⇒ schema 里只有这一条。
VIDEO_PLAYBACK_OPENAPI_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("GET", VIDEO_PLAYBACK_ROUTE_PATH),
)

# ★ 次序哨兵用的探针（见 `test_create_app_registers_video_playback_route`）：
# 本族路径**没有路径参数**（不是 `{x:path}`），所以一条平铺的就够——真能被别的路由抢走的
# 形状只有一个：别人在它前面插一条**更宽的通配**（`/api/asset/{x:path}` 就够，本族前缀
# 只比资产面那条 `/api/assets/{folder:path}` 少一个 s）。那时这一条探针当场红，
# 并打印出**接住它的那条是谁**。
VIDEO_PLAYBACK_PROBE_PATH = VIDEO_PLAYBACK_ROUTE_PATH
# 条数闸用的前缀：`startswith` 它 = "本族命名空间里的路由"。
# ⚠️ **别写成 `/api/asset/`**：那个前缀被**三个模块的四条路径**共用
# （本族 + 视频流 + `asset_preview` 的 `/api/asset/text-preview` 与
# `/api/asset/{asset_id}/metadata`），写成 `/api/asset/`
# 会把那三条外族的路径算进来。这里取**整条路径**，本族那两条正好命中。
VIDEO_PLAYBACK_PREFIX = VIDEO_PLAYBACK_ROUTE_PATH

# 第三格真请求（**一个字节都不碰盘**的那一格）打的值：`/files/<不存在的相对路径>`
# ⇒ 解 URL 成功、前缀判定成功，落到 `os.stat` 才失败 ⇒ 404 `FILE_NOT_FOUND`。
# （⚠️ 别写成 `/files/id/...`：那一格走资产库，回的是**另一句** 404 `找不到该资产`。）
VIDEO_PLAYBACK_MISSING_SOURCE = "/files/wiring-probe-does-not-exist.mp4"

# 第一格：没给 `source` ⇒ 400 + `SOURCE_REQUIRED`（`video_playback.py` 的 `SOURCE_REQUIRED_CODE` +
# `canvas/video_playback_service.py` 的 `SOURCE_REQUIRED_MESSAGE`；判据在 `video_playback.py` 的 `serve_video_playback` 开头——
# 处理器的**第一句**，连 URL 都不解）。
VIDEO_PLAYBACK_SOURCE_REQUIRED_BODY: dict[str, Any] = {
    "code": "SOURCE_REQUIRED",
    "message": "source query parameter is required",
}
# 第二格：`source` 给了但**解不出 URL** ⇒ 400 + `INVALID_PLAYBACK_SOURCE`
# （`INVALID_SOURCE_CODE` 的码 + `canvas/video_playback_service.py` 的 `INVALID_SOURCE_MESSAGE`；服务层在 `url_pathname`
# 抛 `InvalidUrlError`、路由在 `resolve_playback_source` 调用处收）。`//` 是 `url_path_norm.py` 的路径表里
# 的一格（坏 URL）。
VIDEO_PLAYBACK_BAD_SOURCE = "//"
VIDEO_PLAYBACK_INVALID_SOURCE_BODY: dict[str, Any] = {
    "code": "INVALID_PLAYBACK_SOURCE",
    "message": "Invalid video playback source",
}
# 第三格的期望回话：`video_playback.py` 的 `serve_video_playback` 在 `VideoStreamSourceNotFoundError` 格借 `_not_found_with`（缩略图那位）拼的
# `{"code":..., "message":...}`——两个字的常量取 `thumbnail.py` 的
# `FILE_NOT_FOUND_MESSAGE`「文件不存在」+ `FILE_NOT_FOUND_CODE`
# （本族**借的就是缩略图那条路的常量**，见 `video_playback.py` 里 `from server.routers.thumbnail import` 那段注释）。
VIDEO_PLAYBACK_FILE_NOT_FOUND_BODY: dict[str, Any] = {
    "code": "FILE_NOT_FOUND",
    "message": "文件不存在",
}


def test_create_app_registers_video_playback_route(tmp_path: Path) -> None:
    """媒体第 3 条 `server.routers.video_playback`（2 个路由对象 / 1 条操作）→
    **那两个对象真挂在 `create_app()` 上、没被任何排在它前面的路由吃掉、而且真回得出业务体**。

    ## 这一条**发请求**——为什么它够格

    三格都**不建库、不落盘、不出网**。这不是"看着像"：前两格在**处理器的判据段**就回
    （连服务层都没进），第三格先 `os.stat`、后判扩展名、再要 ffmpeg、最后才 `mkdir`
    缓存目录——次序逐条读出来（`video_playback.py` 的 `serve_video_playback` 判据段 / `resolve_playback_source` 调用处，
    `src/canvas/video_stream_service.py` 的 `get_video_playback_for_absolute_path`：
    `os.stat` → 扩展名判据 → `_require_ffmpeg()` → 缓存目录 `mkdir`）：

    | 格 | 走到哪一步就返回 | 为什么盘上什么都没有 |
    |---|---|---|
    | 没给 `source` | `video_playback.py` 的 `serve_video_playback` 开头（处理器的第一句） | **连 URL 都不解**——`_query_value` 之后当场 400 |
    | `source=//`（坏 URL） | 服务层 `resolve_playback_source` 在 `url_pathname` 抛 `InvalidUrlError` → 路由的 `resolve_playback_source` 调用处收成 400 | 解码/前缀/stat 全都走不到 |
    | 文件不在 | `os.stat`（`src/canvas/video_stream_service.py` 的 `get_video_playback_for_absolute_path`）失败 → 抛 `VideoStreamSourceNotFoundError` → 路由 `serve_video_playback` 的 `VideoStreamSourceNotFoundError` 格收成 404 | stat 就死了 ⇒ 扩展名那关、`_require_ffmpeg()`、缓存目录 `mkdir` **全都走不到** |

    ⚠️ **200 / `Range` 那两格不在本文件**：真视频要真 ffmpeg（没配 `FFMPEG_PATH` 时那一格是
    **500 + `FFMPEG_UNAVAILABLE`**，但它**看环境**）。字节与状态码的判据在
    `tests/server/test_video_playback_routes.py`。

    ## 为什么这三个格子分得开"接线"与"没接线"

    | 情形 | 这一格回什么 |
    |---|---|
    | (a) `app.py` 那条接线没写（路由没注册） | 三格都是 **404** 框架体 `{"detail": "Not Found"}`（**没有 `code` 键**） |
    | (b) 注册了 | 没给 `source` → **400** `{"code": "SOURCE_REQUIRED", …}`；坏 `source` → **400** `{"code": "INVALID_PLAYBACK_SOURCE", …}`；文件不在 → **404** `{"code": "FILE_NOT_FOUND", …}` |

    ⇒ 前两格**状态码就分开了**（400 vs 404）；第三格两个身份都是 404，靠**体相等** +
    体里**没有** `detail` 键。
    ⚠️ 第三格**别拿 `/files/id/…` 当输入**：那一格走资产库，回的是**另一句** 404
    `找不到该资产`（两条 404 的句子不同，见 `video_playback.py` 的 `PlaybackAssetNotFoundError` 格注释）。

    ## ★ 次序哨兵（M8）：本族**次序不承重**，哨兵钉的是**前向保险**

    本族路径是固定路径，把它换到表里别的位置，各格回话都不变（状态码 / `content-type` /
    体都不变）：没给 `source` → **400**；`source=//` → **400**；文件不在 → 业务 **404**；
    扩展名对但**没配 ffmpeg** → **500** + `FFMPEG_UNAVAILABLE`；HEAD 那格同状态、空体。
    两行都不加时各格全是框架 404，全表没有一条路由能匹配这条路径。
    **没有"哪一种回 404"这回事。**

    根因：全表三条吃斜杠的通配
    （`/files/{requested_path:path}`、`/api/assets/{folder:path}`、
    `/api/thumbnail/{requested_path:path}`）**前缀都碰不到 `/api/asset/…`**；
    能匹配 `/api/asset/video-playback` 的**只有本族那两条**，
    而本族那两条是**固定路径**，拿它们的正则去匹配全表其它路径什么也匹配不到。

    ⇒ 哨兵因此写成**"第一条能吃下 `/api/asset/video-playback` 的路由必须是我们这条"**：
    它在本族恒真（三条通配都碰不到这条路径），守的是**将来**——谁在它前面插一条更宽的通配
    （`/api/asset/{x:path}` 就够，本族前缀只比资产面那条 `/api/assets/{folder:path}`
    少一个 s），这一句当场红并打印出**接住请求的那条是谁**。
    ⚠️ **别把"换位了还是绿的"读成"这条哨兵是装饰"**：换位在本族**本来就不该红**
    （次序不承重），要验它的牙得**插一条真能兜住它的路由**——本文件末尾那段说明了这种验法。

    ## 期望值怎么定的

    路径 / 方法**按 `video_playback.py` 的装饰器写**（`@router.get`、
    `@router.head`，路径取 `VIDEO_PLAYBACK_ROUTE` 的常量值），**不是**从 `router.routes` 反推、
    **不是**从 openapi 反推；三格回话体按 `SOURCE_REQUIRED_CODE`／`serve_video_playback` 开头（400）、
    `INVALID_SOURCE_CODE`／`resolve_playback_source` 调用处（400）与 `serve_video_playback` 的
    `VideoStreamSourceNotFoundError` 格 + `thumbnail.py` 的 `FILE_NOT_FOUND_MESSAGE`／`FILE_NOT_FOUND_CODE`（404）写死，句子本体在
    `canvas/video_playback_service.py` 的 `SOURCE_REQUIRED_MESSAGE` / `INVALID_SOURCE_MESSAGE`。★ 四处**都没有 import 被测常量**
    （常量一变本表该红）。

    牙齿见末尾「牙齿」：把 `app.py` 里这条接线注释掉 → 只红本用例；插一条更宽的
    通配 → 只红本用例、红在次序哨兵那一句。
    """
    app = _created_app(tmp_path)
    _assert_family_registered(
        app,
        VIDEO_PLAYBACK_OPERATIONS,
        VIDEO_PLAYBACK_ROUTES_MODULE,
        VIDEO_PLAYBACK_ROUTE_COUNT,
        # ★ ④ 那一层另给期望值（schema 里没有 HEAD 那条）：理由见上面那张表旁边那一段。
        # **不是放宽**——仍是集合相等。
        openapi_operations=VIDEO_PLAYBACK_OPENAPI_OPERATIONS,
    )

    # ★ 次序哨兵：**读路由表，不发请求**——问的是"第一条能吃下这条路径的路由是谁"。
    family_paths = [
        route.path
        for route in _iter_registered_routes(app.routes)
        if route.path.startswith(VIDEO_PLAYBACK_PREFIX)
    ]
    # 条数先钉住：有人往这一族**插进第三条**（如 `/api/asset/video-playback/extra`）时，
    # 下面那条哨兵会被架空（它只看"谁排第一"）——所以条数也钉。⚠️ 它红了先看是谁加了路由：
    # **那多半是 HTTP 面真的变了**（M6 的表红时同理），别顺手改数字。
    assert len(family_paths) == VIDEO_PLAYBACK_ROUTE_COUNT, family_paths

    matchers = [
        (sorted(getattr(route, "methods", None) or ()), route.path, _route_owner(route))
        for route in _iter_registered_routes(app.routes)
        if getattr(route, "path_regex", None) is not None
        and route.path_regex.match(VIDEO_PLAYBACK_PROBE_PATH) is not None
    ]
    assert matchers, (
        f"全表没有一条路由能匹配 {VIDEO_PLAYBACK_PROBE_PATH!r}（连播放那条也没挂上？）"
    )
    # ★ 排第一的那条**必须是我们这条**：不是"我们也在名单里"——是"轮不到别人先接"。
    assert matchers[0][2] == VIDEO_PLAYBACK_ROUTES_MODULE, (
        f"★ 次序错了：{VIDEO_PLAYBACK_PROBE_PATH!r} 被排在播放路由**之前**的 "
        f"{matchers[0][1]!r}（来自 {matchers[0][2]}）接走了 ⇒ 这条路的请求再也到不了我们这条。"
        "把 `app.py` 里 `app.include_router(video_playback_router)` 挪到那条之前。"
        "全表命中清单（按表内先后）：" + repr(matchers)
    )

    # ④ 与路由表的**差**只有一处：HEAD 那条 `include_in_schema=False`（`video_playback.py` 的 `@router.head` 装饰器）
    # ——它是契约的一部分（别把它翻成 True：schema 里会多出第二个方法，④ 的期望值也得跟着改）。
    head_routes = [
        route
        for route in _iter_registered_routes(app.routes)
        if route.path == VIDEO_PLAYBACK_ROUTE_PATH and "HEAD" in route.methods
    ]
    assert len(head_routes) == 1, [sorted(route.methods) for route in head_routes]
    assert head_routes[0].include_in_schema is False, head_routes[0].include_in_schema

    # ★ 真请求三格（**本用例仅有的三个发请求断言点**，理由见 docstring 头两段）。
    with TestClient(app) as client:
        # 第 1 格：没给 `source`——处理器的第一句就回，连 URL 都不解。
        response = client.get(VIDEO_PLAYBACK_ROUTE_PATH)
        # 第 2 格：给了但解不出 URL。
        bad = client.get(
            VIDEO_PLAYBACK_ROUTE_PATH, params={"source": VIDEO_PLAYBACK_BAD_SOURCE}
        )
        # 第 3 格：URL 解得出来、前缀也对，死在 `os.stat`（**一个字节都不落盘**）。
        missing = client.get(
            VIDEO_PLAYBACK_ROUTE_PATH, params={"source": VIDEO_PLAYBACK_MISSING_SOURCE}
        )

    # (a) 没接线时这一格是框架 404 `{"detail": "Not Found"}` ⇒ 状态码 400 就分开了。
    assert response.status_code == 400, response.text
    assert response.json() == VIDEO_PLAYBACK_SOURCE_REQUIRED_BODY, response.text
    assert FRAMEWORK_NOT_FOUND_DETAIL not in response.text, response.text

    # (b) 同上：状态码 400 分开，体相等再加一层。
    assert bad.status_code == 400, bad.text
    assert bad.json() == VIDEO_PLAYBACK_INVALID_SOURCE_BODY, bad.text
    assert FRAMEWORK_NOT_FOUND_DETAIL not in bad.text, bad.text

    # (c) 没接线时这一格也是框架 404，**体相等**那句必红。
    assert missing.status_code == 404, missing.text
    assert missing.json() == VIDEO_PLAYBACK_FILE_NOT_FOUND_BODY, missing.text
    assert FRAMEWORK_NOT_FOUND_DETAIL not in missing.text, missing.text


# ── 本族哨兵的牙怎么验（媒体第 3 条 · 播放）────────────────────
#
# 验法：**改一处 → 跑 → 改回来**。改动落在工作区里的 `src/` 与 `tests/`；
# 跑 `pytest -q tests/server/test_app_router_wiring_video_playback.py`。
#
# | 改哪一处 | 结果 | 是哪一条红 | 红在哪一句 |
# |---|---|---|---|
# | 注释 `app.include_router(video_playback_router)` | 只红本用例 | `test_create_app_registers_video_playback_route`（**只此一条**） | `_assert_family_registered` 的**② 差集**：对称差里躺着 `('HEAD', '/api/asset/video-playback', 'server.routers.video_playback')` 与 `('GET', …)` 两条（右集有、左集空） |
# | ★ **在它之前插一条更宽的通配**（`app.add_api_route("/api/asset/{shadower:path}", lambda: None, methods=["GET"])`） | 只红本用例 | 同上（**只此一条**） | **次序哨兵那一句**：`★ 次序错了：'/api/asset/video-playback' 被排在播放路由**之前**的 '/api/asset/{shadower:path}'（来自 server.app）接走了`，并把全表命中清单按表内先后打了出来（影子 → 我们的 HEAD → 我们的 GET） |
#
# ★ **注释掉接线那一处就是本族的牙**：只有守它的那一条红。
# 它红在 ② 而**不是** ③/④：家族断言的四层里，差集最先说得清"少了哪两条"。
#
# ★ **插一条更宽的通配就是次序哨兵的牙**——**用"插一条更宽的"来测，不用"换位"来测**：
# 换位在本族不会红；插一条能抢在它前面的，哨兵才红。各格判据：
# 没给 `source` → **400** `SOURCE_REQUIRED`；`source=//` → **400** `INVALID_PLAYBACK_SOURCE`；
# 不存在的 `/files/…` → **404** `FILE_NOT_FOUND`；扩展名对但**没配 ffmpeg** → **500** `FFMPEG_UNAVAILABLE`；
# `HEAD`（没给 `source`）→ **400**、空体。
#
# 两行都不加时各格全是**框架 404** `{"detail":"Not Found"}`，且**全表没有一条路由**能匹配
# 这条路径——这就是"没接线长什么样"，注释掉接线那一处正是把它翻出来。
# ⇒ **本族"次序不承重"**（全表三条吃斜杠的通配前缀都碰不到 `/api/asset/…`），
# 所以**换位不会让它红**。
# ⚠️ 别把"换位了还是绿的"读成"这条哨兵是装饰"：它守的是"**将来**有人在它前面插更宽的通配"。
#
# ★ **本族的形状**：能匹配 `/api/asset/video-playback` 的路由只有本模块那两条；
# 本族两条是固定路径，拿它们的正则去匹配全表其它路径什么也匹配不到（吃不到别人）。
# ⚠️ 重复注册会多出路由对象，并报 `Duplicate Operation ID
# serve_video_playback_api_asset_video_playback_get` 警告。
#
