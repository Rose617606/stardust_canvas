"""媒体第 4 条 · 波形 · 接线哨兵（**2 个路由对象 / 1 条操作**）。

本文件是接线测试的一个家族文件，只守 `server.routers.audio_peaks` 这一族。

## 本文件守什么

家族：媒体第 4 条 `server.routers.audio_peaks`（2 个路由对象 / 1 条操作）

守的是 `src/server/app.py` 里的：`app.include_router(audio_peaks_router)`

**注释掉那一行，本文件对应用例会红。**

## 用例

| 用例 | 盯什么 |
|---|---|
| `test_create_app_registers_audio_peaks_route` | 两个对象挂上了 + ★ 次序哨兵 + 三格真请求（400 没给 `path` / 400 越界 / 404 文件不在） |

⚠️ **本文件一个 `include_router` 都没有**：夹具自己把 router 装上，测的就是路由体、**接线断了永远不红**。`create_app()` 里那几行是唯一的接线点。共用零件在 `tests/server/router_wiring_support.py`。

## Why 这一族**发请求**

三格都**不建库、不落盘、不出网**：第一格在处理器的**第一句**就回，第二格死在服务层 `_safe_resolve`（它排在 `os.stat` **之前**），第三格死在 `os.stat`。200 那一格要看 ffmpeg，不进本文件。

★ 次序哨兵钉的是**前向保险**：次序本身不承重，但要保证将来没人插一条更宽的通配挡在前面。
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


# ── 媒体第 4 条 · 波形：**2 个路由对象（1 条操作）**────────────────────
#
# ## 数法（两条独立口径互核）
#
# | 口径 | 怎么数的 | audio_peaks |
# |---|---|---|
# | ① 装饰器 | 逐条读 `src/server/routers/audio_peaks.py` 的 `serve_audio_peaks` 上的 `@router.*` | **2**（`@router.get` + `@router.head`） |
# | ② `router.routes` | `len(server.routers.audio_peaks.router.routes)`（只 import，不发请求） | **2** |
#
# **2 个路由对象 / 1 条操作**——两个装饰器叠在**同一个处理函数** `serve_audio_peaks` 上
# （`src/server/routers/audio_peaks.py` 的 `serve_audio_peaks`），路径是**同一个常量** `AUDIO_PEAKS_ROUTE`
# （**自带 `api/asset/`、不另加 prefix**）：`/api/asset/peaks`。表里那两行
# **路径相同、只有方法不同**，"表内无重复"比的是 `(方法, 路径)` 整对。
#
# ## ★ 第二证人（`openapi()`）那一层**也不能用表里那份期望值**
#
# 这条路径里**没有转换器**（不是 `{x:path}`），所以 schema 里的键**就是**
# `/api/asset/peaks`（不抹后缀）；但 HEAD 那条是 `include_in_schema=False`
# （`src/server/routers/audio_peaks.py` 的 `serve_audio_peaks` 上的 `@router.head`），**根本不进 schema**。⇒ 本族 ④ 的期望值另给一份：只有一条
# `("GET", "/api/asset/peaks")`。**这不是放宽**——仍是集合相等；两条路由对象与 schema 的差
# （HEAD 那一格）由用例里那条 `include_in_schema is False` 钉住。
#
# ## 加这张表的规矩（**与 M6 / M7 的家族断言同一口径**）
#
# 集合相等 + 条数相等 ⇒ **router 里多一条，对应用例就会红**（打印对称差）；
# ⚠️ **加路由的包不许碰 `app.py`**——加路由是 router 包的活、接线是接线包的活。

# **判据数 = 2**（**路由对象**数；操作只有 1 条，见上）。改它之前先重数一遍（数法见上）。
AUDIO_PEAKS_ROUTE_COUNT = 2
AUDIO_PEAKS_ROUTES_MODULE = "server.routers.audio_peaks"

# 两个路由对象共用的那一条路径，**与 `src/server/routers/audio_peaks.py` 的 `AUDIO_PEAKS_ROUTE` 取值一致**
# （★ 不 import 那个常量：它一变，本表应当**红**，而不是悄悄跟着变）。
AUDIO_PEAKS_ROUTE_PATH = "/api/asset/peaks"
AUDIO_PEAKS_OPERATIONS: tuple[tuple[str, str], ...] = (
    # **注册次序就是这两行**：`@router.head` 叠在 `@router.get` **下面**，
    # 装饰器自下而上生效 ⇒ HEAD 的路由对象**先进表**（`HEAD /api/asset/peaks <- server.routers.audio_peaks`
    # 排在 GET 那条之前）。⚠️ 集合比不出次序，这里按实际注册次序写是为了让表**读起来就是路由表**。
    ("HEAD", AUDIO_PEAKS_ROUTE_PATH),
    ("GET", AUDIO_PEAKS_ROUTE_PATH),
)

# ★ 第二证人（`openapi()`）那一份期望值——**与上面的表不同形**，理由见上：
# 本族没有 `:path` 后缀可抹，只有 HEAD 那条不进 schema ⇒ schema 里只有这一条。
AUDIO_PEAKS_OPENAPI_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("GET", AUDIO_PEAKS_ROUTE_PATH),
)

# ★ 次序哨兵用的探针（见 `test_create_app_registers_audio_peaks_route`）：
# 本族路径**没有路径参数**（不是 `{x:path}`），所以一条平铺的就够——真能被别的路由抢走的
# 形状只有一个：别人在它前面插一条**更宽的通配**（`/api/asset/{x:path}` 就够，本族前缀
# 只比资产面那条 `/api/assets/{folder:path}` 少一个 s）。那时这一条探针当场红，
# 并打印出**接住它的那条是谁**。
AUDIO_PEAKS_PROBE_PATH = AUDIO_PEAKS_ROUTE_PATH
# 条数闸用的前缀：`startswith` 它 = "本族命名空间里的路由"。
# ⚠️ **别写成 `/api/asset/`**：那个前缀被**三个模块的四条路径**共用（本族 + 视频流 +
# `asset_preview` 的 `/api/asset/text-preview` 与 `/api/asset/{asset_id}/metadata`），
# 写成 `/api/asset/` 会把那三条外族的路径算进来。这里取**整条路径**，本族那两条恰好命中。
AUDIO_PEAKS_PREFIX = AUDIO_PEAKS_ROUTE_PATH

# 第一格：没给 `path` ⇒ 400 + `PATH_REQUIRED`（`video_stream.py` 的 `PATH_REQUIRED_CODE`（码）
# ＋ `PATH_REQUIRED_MESSAGE`（句子）；判据在 `src/server/routers/audio_peaks.py` 的 `serve_audio_peaks` 开头——处理器的**第一句**，连 stat 都不做）。
# 本路由用的是视频流那条路的常量（`src/server/routers/audio_peaks.py` 的模块级 import：
# `PATH_REQUIRED_CODE` / `PATH_REQUIRED_MESSAGE`）。
AUDIO_PEAKS_PATH_REQUIRED_BODY: dict[str, Any] = {
    "code": "PATH_REQUIRED",
    "message": "缺少 path 查询参数",
}
# 第二格：`path` 指到工作区外 ⇒ 400 + `PATH_TRAVERSAL`（`thumbnail.py` 的 `PATH_TRAVERSAL_CODE` 码 +
# `PATH_TRAVERSAL_MESSAGE` 句子；判据在服务层 `_safe_resolve`，`audio_peaks_service.py`，
# 路由在 `src/server/routers/audio_peaks.py` 的 `serve_audio_peaks`（`ThumbnailPathTraversalError` 分支）收）。⚠️ 它在 `os.stat` **之前**——所以这一格连
# "文件在不在"都不看。
AUDIO_PEAKS_BAD_PATH = "../evil.wav"
AUDIO_PEAKS_TRAVERSAL_BODY: dict[str, Any] = {
    "code": "PATH_TRAVERSAL",
    "message": "检测到路径越界",
}
# 第三格的回话体：`src/server/routers/audio_peaks.py` 的 `_not_found_with` 拼的
# `{"code":..., "message":...}`——两个字段用 `thumbnail.py` 的
# `FILE_NOT_FOUND_MESSAGE`「文件不存在」+ `FILE_NOT_FOUND_CODE`
# （本路由用的是缩略图那条路的常量，见 `src/server/routers/audio_peaks.py` 的模块级 import：
# `FILE_NOT_FOUND_MESSAGE` / `FILE_NOT_FOUND_CODE`）。
# ⚠️ 这一格**非空体**，与 `/files/` 那条路上三个空体 404 不是一族。
AUDIO_PEAKS_FILE_NOT_FOUND_BODY: dict[str, Any] = {
    "code": "FILE_NOT_FOUND",
    "message": "文件不存在",
}
# 第三格打的值：`<工作区>/wiring-probe-does-not-exist.wav` —— `_safe_resolve` 过、
# `os.stat` 失败 ⇒ 404。**扩展名挑 `.wav`（是 `EXT_TYPE_MAP` 里的 `audio`）**：
# 这样死的那一关**确定**是 stat，而不是扩展名那关（两关都是 400/404 之前的分支，
# 报错形状不同，挑错扩展名会把"没接线"和"接线了但判错关"混起来）。
AUDIO_PEAKS_MISSING_PATH = "wiring-probe-does-not-exist.wav"


def test_create_app_registers_audio_peaks_route(tmp_path: Path) -> None:
    """媒体第 4 条 `server.routers.audio_peaks`（2 个路由对象 / 1 条操作）→
    **那两个对象真挂在 `create_app()` 上、没被任何排在它前面的路由吃掉、而且真回得出业务体**。

    ## 这一条**发请求**——为什么它够格

    三格都**不建库、不落盘、不出网**。这不是"看着像"：三格分别在**处理器的第一句**、
    **服务层的第一关**、**`os.stat`** 就回：

    | 格 | 走到哪一步就返回 | 为什么盘上什么都没有 |
    |---|---|---|
    | 没给 `path` | `src/server/routers/audio_peaks.py` 的 `serve_audio_peaks` 开头（处理器的第一句） | **连 stat 都不做**——`_query_value` 之后当场 400 |
    | `path=../evil.wav` | 服务层 `_safe_resolve`（`audio_peaks_service.py`）失败 → `src/server/routers/audio_peaks.py` 的 `serve_audio_peaks`（`ThumbnailPathTraversalError` 分支）收成 400 | 这一关排在 `os.stat`（同模块的 `_stat_mtime_ms`）**之前** ⇒ 连"文件在不在"都不看 |
    | 文件不在 | `os.stat`（`audio_peaks_service.py` 的 `_stat_mtime_ms`）失败 → 抛同模块的 `ThumbnailSourceNotFoundError` → `src/server/routers/audio_peaks.py` 的 `serve_audio_peaks` 收成 404 | stat 就死了 ⇒ 扩展名那关（同模块的 `EXT_TYPE_MAP` 判据）、`mkdir`（同模块的 `peaks_dir.mkdir`）、缓存、作业门、ffmpeg **全都走不到** |

    ⚠️ **200 那一格不在本文件**：真波形要真 ffmpeg（没配 `FFMPEG_PATH` 时那一格是
    **500 + `FFMPEG_UNAVAILABLE`**，但它**看环境**）。体与状态码的判据在
    `tests/server/test_audio_peaks_routes.py`，与本文件互补。

    ## 为什么这三个格子分得开"接线"与"没接线"

    | 情形 | 这一格回什么 |
    |---|---|
    | (a) `app.py` 那一行没写（路由没注册） | 三格都是 **404** 框架体 `{"detail": "Not Found"}`（**没有 `code` 键**） |
    | (b) 注册了 | 没给 `path` → **400** `{"code": "PATH_REQUIRED", …}`；越界 → **400** `{"code": "PATH_TRAVERSAL", …}`；文件不在 → **404** `{"code": "FILE_NOT_FOUND", …}` |

    ⇒ 前两格**状态码就分开了**（400 vs 404）；第三格两个身份都是 404，靠**体相等** +
    体里**没有** `detail` 键。

    ## ★ 次序哨兵：本族**次序不承重**，哨兵钉的是**前向保险**（M8 那条要验次序，
    本族的结论是摆法不同、结果相同）

    全表吃斜杠的通配（`/files/{requested_path:path}`、`/api/assets/{folder:path}`、
    `/api/thumbnail/{requested_path:path}`）**前缀都碰不到 `/api/asset/…`**；
    能匹配 `/api/asset/peaks` 的只有本族的固定路径（拿本族路由的正则去匹配别的路径，
    都匹配不上）。

    ⇒ 哨兵因此写成**"第一条能吃下 `/api/asset/peaks` 的路由必须是我们这条"**：
    它今天恒真，守的是**将来**——谁在它前面插一条更宽的通配
    （`/api/asset/{x:path}` 就够，本族前缀只比资产面那条 `/api/assets/{folder:path}`
    少一个 s），这一句当场红并打印出**接住请求的那条是谁**。
    ⚠️ **别把"换位了还是绿的"读成"这条哨兵是装饰"**：换位在本族**本来就不该红**
    （次序不承重），要验它的牙得**插一条真能兜住它的路由**。

    ## 期望值从哪来

    路径 / 方法看 `src/server/routers/audio_peaks.py` 的 `serve_audio_peaks` 装饰器（`@router.get`、
    `@router.head`，路径取 `AUDIO_PEAKS_ROUTE` 的常量值），**不是**从 `router.routes` 反推、
    **不是**从 openapi 反推；三格回话体看 `serve_audio_peaks` 的 `path` 判据段（400）、
    `ThumbnailPathTraversalError` 分支（400）与 `_not_found_with`（404），句子本体在 `video_stream.py` 的 `PATH_REQUIRED_MESSAGE`／`PATH_REQUIRED_CODE` 与
    `thumbnail.py` 的 `PATH_TRAVERSAL_MESSAGE`／`FILE_NOT_FOUND_MESSAGE`（句子）与
    `PATH_TRAVERSAL_CODE`／`FILE_NOT_FOUND_CODE`（码）。★ 五处**都没有 import 被测常量**（常量一变本表该红）。

    两条断言的牙见文件末尾那段注释：注释掉 `app.py` 里那一行 → 只红本用例；
    插一条更宽的通配 → 只红本用例、红在次序哨兵那一句。
    """
    app = _created_app(tmp_path)
    _assert_family_registered(
        app,
        AUDIO_PEAKS_OPERATIONS,
        AUDIO_PEAKS_ROUTES_MODULE,
        AUDIO_PEAKS_ROUTE_COUNT,
        # ★ ④ 那一层另给期望值（schema 里没有 HEAD 那条）：理由见上面那张表旁边那一段。
        # **不是放宽**——仍是集合相等。
        openapi_operations=AUDIO_PEAKS_OPENAPI_OPERATIONS,
    )

    # ★ 次序哨兵：**读路由表，不发请求**——问的是"第一条能吃下这条路径的路由是谁"。
    family_paths = [
        route.path
        for route in _iter_registered_routes(app.routes)
        if route.path.startswith(AUDIO_PEAKS_PREFIX)
    ]
    # 条数先钉住：有人往这一族**插进第三条**（如 `/api/asset/peaks/extra`）时，
    # 下面那条哨兵会被架空（它只看"谁排第一"）——所以条数也钉。⚠️ 它红了先看是谁加了路由：
    # **那多半是 HTTP 面真的变了**（同 M6 的家族断言），别顺手改数字。
    assert len(family_paths) == AUDIO_PEAKS_ROUTE_COUNT, family_paths

    matchers = [
        (sorted(getattr(route, "methods", None) or ()), route.path, _route_owner(route))
        for route in _iter_registered_routes(app.routes)
        if getattr(route, "path_regex", None) is not None
        and route.path_regex.match(AUDIO_PEAKS_PROBE_PATH) is not None
    ]
    assert matchers, (
        f"全表没有一条路由能匹配 {AUDIO_PEAKS_PROBE_PATH!r}（连波形那条也没挂上？）"
    )
    # ★ 排第一的那条**必须是我们这条**：不是"我们也在名单里"——是"轮不到别人先接"。
    assert matchers[0][2] == AUDIO_PEAKS_ROUTES_MODULE, (
        f"★ 次序错了：{AUDIO_PEAKS_PROBE_PATH!r} 被排在波形路由**之前**的 "
        f"{matchers[0][1]!r}（来自 {matchers[0][2]}）接走了 ⇒ 这条路的请求再也到不了我们这条。"
        "把 `app.py` 里 `app.include_router(audio_peaks_router)` 挪到那条之前。"
        "全表命中清单（按表内先后）：" + repr(matchers)
    )

    # ④ 与路由表的**差**只有一处：HEAD 那条 `include_in_schema=False`（`src/server/routers/audio_peaks.py` 的 `serve_audio_peaks` 上的 `@router.head`）
    # ——它是契约的一部分（别把它翻成 True：schema 里会多出第二个方法，④ 的期望值也得跟着改）。
    head_routes = [
        route
        for route in _iter_registered_routes(app.routes)
        if route.path == AUDIO_PEAKS_ROUTE_PATH and "HEAD" in route.methods
    ]
    assert len(head_routes) == 1, [sorted(route.methods) for route in head_routes]
    assert head_routes[0].include_in_schema is False, head_routes[0].include_in_schema

    # ★ 真请求三格（**本用例仅有的三个发请求断言点**，理由见 docstring 头两段）。
    with TestClient(app) as client:
        # 第 1 格：没给 `path`——处理器的第一句就回，连 stat 都不做。
        response = client.get(AUDIO_PEAKS_ROUTE_PATH)
        # 第 2 格：`path` 指到工作区外（服务层的 `_safe_resolve` 就拦住）。
        bad = client.get(
            AUDIO_PEAKS_ROUTE_PATH, params={"path": AUDIO_PEAKS_BAD_PATH}
        )
        # 第 3 格：路径合法、死在 `os.stat`（**一个字节都不落盘**）。
        missing = client.get(
            AUDIO_PEAKS_ROUTE_PATH, params={"path": AUDIO_PEAKS_MISSING_PATH}
        )

    # (a) 没接线时这一格是框架 404 `{"detail": "Not Found"}` ⇒ 状态码 400 就分开了。
    assert response.status_code == 400, response.text
    assert response.json() == AUDIO_PEAKS_PATH_REQUIRED_BODY, response.text
    assert FRAMEWORK_NOT_FOUND_DETAIL not in response.text, response.text

    # (b) 同上：状态码 400 分开，体相等比再加一层。
    assert bad.status_code == 400, bad.text
    assert bad.json() == AUDIO_PEAKS_TRAVERSAL_BODY, bad.text
    assert FRAMEWORK_NOT_FOUND_DETAIL not in bad.text, bad.text

    # (c) 没接线时这一格也是框架 404，**体相等比**那句必红。
    assert missing.status_code == 404, missing.text
    assert missing.json() == AUDIO_PEAKS_FILE_NOT_FOUND_BODY, missing.text
    assert FRAMEWORK_NOT_FOUND_DETAIL not in missing.text, missing.text


# ── 本族两条断言的牙 ─────────────────────────────────────────────────────
#
# 1. 注释掉 `app.include_router(audio_peaks_router)` 那一行 → 只有本用例红，
#    红在家族断言的 ② 差集（锚点 = `assert set(actual) == set(expected)`）：
#    对称差里躺着 `('GET', '/api/asset/peaks', 'server.routers.audio_peaks')` 与
#    `('HEAD', '/api/asset/peaks', 'server.routers.audio_peaks')` 两条（右集有、左集空）。
#    家族断言的四层里，差集最先说得清"少了哪两条"。
# 2. 在那一行之前插一条更宽的通配
#    （`app.add_api_route("/api/asset/{shadower:path}", lambda: None, methods=["GET"])`）
#    → 只有本用例红，红在次序哨兵那一句（锚点 = `★ 次序错了`）：
#    它打印出影子路由接走了这条路径，并把全表命中清单按表内先后列出来
#    （影子 → 我们的 HEAD → 我们的 GET）。
#
# ⚠️ **定位请用可搜锚点**：② 差集 `assert set(actual) == set(expected)`；次序 `★ 次序错了`。
#
# ★ 次序哨兵**用"插一条更宽的"来验，不用"换位"来验**：这一族路径是固定路径，
# 换位不会让它红；它守的是"将来有人在它前面插更宽的通配"。
# 换位后仍然绿，不代表哨兵是装饰。
