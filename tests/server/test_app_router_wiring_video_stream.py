"""媒体第 2 条 · 视频流 · 接线哨兵（**2 个路由对象 / 1 条操作**）。

本文件是媒体第 2 条视频流的接线哨兵家族文件（与 `tests/server/test_app_router_wiring.py` 同族）。

## 本文件守哪一处接线

家族：媒体第 2 条 `server.routers.video_stream`（2 个路由对象 / 1 条操作）

守的是 `src/server/app.py` 里的：`app.include_router(video_stream_router)`

**注释掉那一行，本文件对应用例会红**（各族的牙齿见文件末尾那段突变记录）。

## 用例

| 用例 | 盯什么 |
|---|---|
| `test_create_app_registers_video_stream_route` | 两个对象挂上了 + ★ 次序哨兵 + 两格真请求（400 没给 `path` / 404 文件不在） |

⚠️ **本文件一个 `include_router` 都没有**（夹具自己把 router 装上，测的就是路由体、**接线断了永远不红**）。`create_app()` 里那几行是唯一的接线处。共用零件在 `tests/server/router_wiring_support.py`。

## Why 这一族**发请求**

两格都**不建库、不落盘、不出网**：没给 `path` 的那格死在处理器的**第一句**（连服务层都没进），文件不在的那格死在服务层的 `os.stat`（排在判扩展名、要 ffmpeg、`mkdir` 缓存目录**之前**）。200 / `Range` 那两格要看 ffmpeg，不进本文件。

★ 次序哨兵钉的是“**第一条能吃下这条路径的路由必须是我们这条**”——本族**次序不承重**（全表三条吃斜杠的通配前缀都碰不到 `/api/asset/…`），所以**换位不会让它红**；要验它的牙得**插一条真能兜住它的路由**。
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


# ── 媒体第 2 条 · 视频流：**2 个路由对象（1 条操作）**────
#
# ## 数法（两条独立口径互核，与上面几族同一句）
#
# | 口径 | 怎么数的 | video_stream |
# |---|---|---|
# | ① 装饰器 | 逐条读 `src/server/routers/video_stream.py` 里的 `@router.*` | **2**（`@router.get` + `@router.head`） |
# | ② `router.routes` | `len(server.routers.video_stream.router.routes)`（只 import，不发请求） | **2** |
#
# **2 个路由对象 / 1 条操作**——两个装饰器叠在**同一个处理函数** `serve_video_stream` 上
# （`src/server/routers/video_stream.py` 的 `@router.get` / `@router.head`），路径是**同一个常量**
# `VIDEO_STREAM_ROUTE`（值 `/api/asset/video-stream`——**自带 `api/asset/`、不另加 prefix**）。
# ⚠️ 表里那两行**路径相同、只有方法不同**——所以下面"表内无重复"
# 那条比的是 `(方法, 路径)` 整对（表里没有两条完全相同的行），**不是**路径去重。
#
# ## ★ 第二证人（`openapi()`）那一层**也不能用表里那份期望值**——本族的做法
#
# 与缩略图那一族同形、但**少一半理由**：这条路径里**没有转换器**（不是 `{x:path}`），
# 所以 schema 里的键**就是** `/api/asset/video-stream`（不抹后缀）；但 HEAD 那条是
# `include_in_schema=False`（`src/server/routers/video_stream.py` 的 `@router.head`），**根本不进 schema**。
# ⇒ 本族 ④ 的期望值另给一份：只有一条 `("GET", "/api/asset/video-stream")`。
# **这不是放宽**——仍是集合相等（`app.openapi()["paths"]` 里
# `/api/asset/video-stream` 这个键的值只有 `["get"]`），两条路由对象与 schema 的差
# （HEAD 那一格）由用例里那条 `include_in_schema is False` 钉住。
#
# ## 加这张表的规矩（**与 M6 / M7 / 终包 / 存储 / 缩略图那五段同一句**）
#
# 集合相等 + 条数相等 ⇒ **router 里多一条，对应用例就会红**（打印对称差）；
# ⚠️ **加路由的包不许碰 `app.py`**——加路由是 router 包的活、接线是接线包的活。

# **判据数 = 2**（**路由对象**数；操作只有 1 条，见上）。改它之前先重数一遍（数法见上）。
VIDEO_STREAM_ROUTE_COUNT = 2
VIDEO_STREAM_ROUTES_MODULE = "server.routers.video_stream"

# 两个路由对象共用的那一条路径，**等于 `src/server/routers/video_stream.py` 的 `VIDEO_STREAM_ROUTE` 常量值**
# （★ 不 import 那个常量：它一变，本表应当**红**，而不是悄悄跟着变）。
VIDEO_STREAM_ROUTE_PATH = "/api/asset/video-stream"
VIDEO_STREAM_OPERATIONS: tuple[tuple[str, str], ...] = (
    # **注册次序就是这两行**：`@router.head` 叠在 `@router.get` **下面**，
    # 装饰器自下而上生效 ⇒ HEAD 的路由对象**先进表**（探针打出来的顺序
    # 与这里相同：`[['HEAD'], '/api/asset/video-stream', 'server.routers.video_stream']`
    # 排在 GET 那条之前）。⚠️ 集合比不出次序，这里按实际次序写是为了让表**读起来就是路由表**。
    ("HEAD", VIDEO_STREAM_ROUTE_PATH),
    ("GET", VIDEO_STREAM_ROUTE_PATH),
)

# ★ 第二证人（`openapi()`）那一份期望值——**与上面的表不同形**，理由见上：
# 本族没有 `:path` 后缀可抹，只有 HEAD 那条不进 schema ⇒ schema 里只有这一条。
VIDEO_STREAM_OPENAPI_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("GET", VIDEO_STREAM_ROUTE_PATH),
)

# ★ 次序哨兵用的探针（见 `test_create_app_registers_video_stream_route`）：
# 本族路径**没有路径参数**（不是 `{x:path}`），所以一条平铺的就够——真能被别的路由抢走的
# 形状只有一个：别人在它前面插一条**更宽的通配**（`/api/asset/{x:path}` 就够：本族前缀
# 只比资产面那条 `/api/assets/{folder:path}` 少一个 s）。那时这一条探针当场红，
# 并打印出**接住它的那条是谁**。
VIDEO_STREAM_PROBE_PATH = VIDEO_STREAM_ROUTE_PATH
# 条数闸用的前缀：`startswith` 它 = "本族命名空间里的路由"。
# ⚠️ **只到 `video-stream` 为止，别写成 `/api/asset/`**：那个前缀被**三个族**共用
# （本族 + `asset_preview` 的 `/api/asset/text-preview` 与 `/api/asset/{asset_id}/metadata`），
# 写成 `/api/asset/` 会把那两个外族算进来，
# 条数闸就会红在一个**与本族无关**的地方。
VIDEO_STREAM_PREFIX = VIDEO_STREAM_ROUTE_PATH

# 下面那个"文件不在"格打的相对路径：**一定不存在**（用例不建它，也不该建）。
VIDEO_STREAM_MISSING_REL_PATH = "wiring-probe-does-not-exist.mp4"
# 那一格的固定回话：`src/server/routers/video_stream.py` 的 `_not_found_with` 拼的
# `{"code":..., "message":...}`——两个值就是 `src/server/routers/thumbnail.py` 的
# `FILE_NOT_FOUND_MESSAGE`「文件不存在」与 `FILE_NOT_FOUND_CODE`
# （本族**借的就是缩略图那条路的常量**，见 `src/server/routers/video_stream.py` 的 `_not_found_with`）。
VIDEO_STREAM_FILE_NOT_FOUND_BODY: dict[str, Any] = {
    "code": "FILE_NOT_FOUND",
    "message": "文件不存在",
}
# 第二格真请求（**一个字节都不碰盘**的那一格）：没给 `path` ⇒ 400 + `PATH_REQUIRED`
# （常量在 `src/server/routers/video_stream.py`，它是处理器的**第一句**判断，连 stat 都不做）。
VIDEO_STREAM_PATH_REQUIRED_BODY: dict[str, Any] = {
    "code": "PATH_REQUIRED",
    "message": "缺少 path 查询参数",
}


def test_create_app_registers_video_stream_route(tmp_path: Path) -> None:
    """媒体第 2 条 `server.routers.video_stream`（2 个路由对象 / 1 条操作）→
    **那两个对象真挂在 `create_app()` 上、没被任何排在它前面的路由吃掉、而且真回得出业务体**。

    ## 这一条**发请求**——为什么它够格

    两格都**不建库、不落盘、不出网**。次序是：先 `os.stat`、后判扩展名、
    再要 ffmpeg、最后才 `mkdir` 缓存目录（`src/canvas/video_stream_service.py`
    的 `get_video_playback_for_absolute_path`：`os.stat` → 扩展名判据 → `_require_ffmpeg()` → 缓存目录 `mkdir`）：

    | 格 | 走到哪一步就返回 | 为什么盘上什么都没有 |
    |---|---|---|
    | 没给 `path` | 处理器的第一句（`_query_value` 之后） | **连服务层都没进**——当场 400 |
    | 文件不在 | `os.stat`（`src/canvas/video_stream_service.py` 的 `get_video_playback_for_absolute_path`）失败 → 抛 `VideoStreamSourceNotFoundError` | stat 就死了 ⇒ 扩展名那关、`_require_ffmpeg()`、缓存目录 `mkdir` **全都走不到** |

    ⚠️ **200 与 `Range` 那两格不在本文件**：真视频要真 ffmpeg（没配 `FFMPEG_PATH` 时那一格是
    **500 + `FFMPEG_UNAVAILABLE`**——那也是一条正面判据；
    但它**看环境**）。字节与状态码的判据在 `tests/server/test_video_stream_routes.py`，
    与本文件互补（同缩略图那一族的分工）。

    ## 为什么这两个格子分得开"接线"与"没接线"

    | 情形 | 这一格回什么 |
    |---|---|
    | (a) `app.py` 那一行没写（路由没注册） | 两格都是 **404** 框架体 `{"detail": "Not Found"}`（**没有 `code` 键**） |
    | (b) 注册了 | 没给 `path` → **400** `{"code": "PATH_REQUIRED", …}`；文件不在 → **404** `{"code": "FILE_NOT_FOUND", …}` |

    ⇒ 第 1 格**状态码就分开了**（400 vs 404）；第 2 格两个身份都是 404，靠**体全等** +
    体里**没有** `detail` 键（与缩略图那一族同一条判据）。

    ## ★ 次序哨兵：本族**次序不承重**，哨兵钉的是**前向保险**

    M8 那条的规矩要求"试两种次序、看哪一种回真字节、哪一种回 404"。
    **答案是：三种摆法**（整表第 0 位 / `media_files_router` 之前 /
    整表末尾 = 定稿位）**结果相同**：真视频那格三种都是 `200` + `video/mp4` +
    `Accept-Ranges: bytes`（`Range: bytes=0-3` → **206** +
    `Content-Range`）；文件不在那格三种都是业务 `404`
    `FILE_NOT_FOUND`；扩展名不对 → `400`；越界 → `400`。**没有"哪一种回 404"这回事。**

    根因：全表三条吃斜杠的通配
    （`/files/{requested_path:path}`、`/api/assets/{folder:path}`、
    `/api/thumbnail/{requested_path:path}`）**前缀都碰不到 `/api/asset/…`**；
    把全表摊开问"谁能匹配 `/api/asset/video-stream`"，命中的**恰好两条、都是本族的**。

    ⇒ 哨兵因此写成**"第一条能吃下 `/api/asset/video-stream` 的路由必须是我们这条"**：
    它今天恒真（上面三条都碰不到 `/api/asset/…`），守的是**将来**——谁在它前面插一条更宽的通配
    （`/api/asset/{x:path}` 就够，本族前缀只比资产面那条 `/api/assets/{folder:path}`
    少一个 s），这一句当场红并打印出**接住请求的那条是谁**。
    ⚠️ **别把"换位了还是绿的"读成"这条哨兵是装饰"**：换位在本族**本来就不该红**
    （本族次序不承重），要验它的牙齿得**插一条真能兜住它的路由**——第 18 次突变就是这么做的。

    ## 期望值从哪来

    路径 / 方法**与 `src/server/routers/video_stream.py` 的装饰器一一对应**（`@router.get`、
    `@router.head`，路径取 `VIDEO_STREAM_ROUTE` 的常量值），**不是**从 `router.routes` 反推、**不是**从
    openapi 反推；两格回话体同样一一对应（400 的 `PATH_REQUIRED` 体，以及 404 借 `src/server/routers/thumbnail.py`
    的 `FILE_NOT_FOUND_MESSAGE`／`FILE_NOT_FOUND_CODE` 拼出的 `FILE_NOT_FOUND` 体）。★ 三处**都没有 import 被测常量**（常量一变本表该红）。

    牙齿见末尾「牙齿记录」（注释掉那一行 → 只红本用例；插一条更宽的
    通配 → 只红本用例、红在次序哨兵那一句）。
    """
    app = _created_app(tmp_path)
    _assert_family_registered(
        app,
        VIDEO_STREAM_OPERATIONS,
        VIDEO_STREAM_ROUTES_MODULE,
        VIDEO_STREAM_ROUTE_COUNT,
        # ★ ④ 那一层另给期望值（schema 里没有 HEAD 那条）：理由见上面那张表旁边那一段。
        # **不是放宽**——仍是集合相等。
        openapi_operations=VIDEO_STREAM_OPENAPI_OPERATIONS,
    )

    # ★ 次序哨兵：**读路由表，不发请求**——问的是"第一条能吃下这条路径的路由是谁"。
    family_paths = [
        route.path
        for route in _iter_registered_routes(app.routes)
        if route.path.startswith(VIDEO_STREAM_PREFIX)
    ]
    # 条数先钉住：有人往这一族**插进第三条**（如 `/api/asset/video-stream/extra`）时，
    # 下面那条哨兵会被架空（它只看"谁排第一"）——所以条数也钉。⚠️ 它红了先看是谁加了路由：
    # **那多半是 HTTP 面真的变了**（同 M6 那张表红的时候的道理），别顺手改数字。
    assert len(family_paths) == VIDEO_STREAM_ROUTE_COUNT, family_paths

    matchers = [
        (sorted(getattr(route, "methods", None) or ()), route.path, _route_owner(route))
        for route in _iter_registered_routes(app.routes)
        if getattr(route, "path_regex", None) is not None
        and route.path_regex.match(VIDEO_STREAM_PROBE_PATH) is not None
    ]
    assert matchers, (
        f"全表没有一条路由能匹配 {VIDEO_STREAM_PROBE_PATH!r}（连视频流那条也没挂上？）"
    )
    # ★ 排第一的那条**必须是我们这条**：不是"我们也在名单里"——是"轮不到别人先接"。
    assert matchers[0][2] == VIDEO_STREAM_ROUTES_MODULE, (
        f"★ 次序错了：{VIDEO_STREAM_PROBE_PATH!r} 被排在视频流路由**之前**的 "
        f"{matchers[0][1]!r}（来自 {matchers[0][2]}）接走了 ⇒ 这条路的请求再也到不了我们这条。"
        "把 `app.py` 里 `app.include_router(video_stream_router)` 挪到那条之前。"
        "全表命中清单（按表内先后）：" + repr(matchers)
    )

    # ④ 与路由表的**差**只有一处：HEAD 那条 `include_in_schema=False`（`src/server/routers/video_stream.py` 的 `@router.head`）
    # ——它是契约的一部分（别把它翻成 True：schema 里会多出第二个方法，④ 的期望值也得跟着改）。
    head_routes = [
        route
        for route in _iter_registered_routes(app.routes)
        if route.path == VIDEO_STREAM_ROUTE_PATH and "HEAD" in route.methods
    ]
    assert len(head_routes) == 1, [sorted(route.methods) for route in head_routes]
    assert head_routes[0].include_in_schema is False, head_routes[0].include_in_schema

    # ★ 真请求两格（**本用例仅有的两个发请求断言点**，理由见 docstring 头两段）。
    with TestClient(app) as client:
        # 第 1 格：没给 `path`——处理器的第一句就回，服务层根本没进。
        response = client.get(VIDEO_STREAM_ROUTE_PATH)
        missing = client.get(
            VIDEO_STREAM_ROUTE_PATH, params={"path": VIDEO_STREAM_MISSING_REL_PATH}
        )

    # (a) 没接线时这一格是框架 404 `{"detail": "Not Found"}` ⇒ 状态码 400 就分开了。
    assert response.status_code == 400, response.text
    assert response.json() == VIDEO_STREAM_PATH_REQUIRED_BODY, response.text
    assert FRAMEWORK_NOT_FOUND_DETAIL not in response.text, response.text

    # (b) 没接线时这一格也是框架 404，**体全等比**那句必红。
    assert missing.status_code == 404, missing.text
    assert missing.json() == VIDEO_STREAM_FILE_NOT_FOUND_BODY, missing.text
    assert FRAMEWORK_NOT_FOUND_DETAIL not in missing.text, missing.text


# ── 第 17 / 18 次突变（媒体第 2 条 · 视频流）────────────────
#
# 跑法同上：**改一处 → 跑 → 改回去**。两轮突变共用一次开工/收工校验：
# `app.py` 的内容 **两头相同**——⚠️ 那是**那两轮**的值，
# 之后注释再动过就不作数。
# `pytest -q tests/server/test_app_router_wiring.py`，三次（绿 → 突变 17 → 突变 18）
# 依次跑完。
#
# | 改哪一处 | 结果 | 是哪一条红 | 红在哪一句 |
# |---|---|---|---|
# | 注释 `app.include_router(video_stream_router)` | **红** | `test_create_app_registers_video_stream_route`（**只此一条**） | `_assert_family_registered` 的**② 差集**：对称差里躺着 `('GET', '/api/asset/video-stream', 'server.routers.video_stream')` 那一类（右集有、左集空） |
# | ★ **在那一行之前插一条更宽的通配**（`app.add_api_route("/api/asset/{shadower:path}", …)`） | **红** | 同上（**只此一条**） | **次序哨兵那一句**：`★ 次序错了：'/api/asset/video-stream' 被排在视频流路由**之前**的 '/api/asset/{shadower:path}'（来自 server.app）接走了`，并把全表命中清单按表内先后打了出来（影子 → 我们的 HEAD → 我们的 GET） |
#
# ★ **第一种突变是本族的牙齿**（注释掉 include 那一行，只有守它的那一条红）。
# 它红在 ② 而**不是** ③/④：家族断言的四层里，差集最先说得清"少了哪两条"。
#
# ★ **第二种突变是次序哨兵的牙齿**——**用"插一条更宽的"来测，不用"换位"来测**：
# 探针脚本（真 `create_app` + 真 `TestClient`）**三种摆法**——
# 整表第 0 位 / `media_files_router` 之前 / 整表末尾（定稿位）——**结果相同**：
# 真视频那格三种都是 `200` + `video/mp4` + `Accept-Ranges: bytes`
# （`Range: bytes=0-3` → **206** + `Content-Range`）；
# 文件不在那格三种都是业务 `404` `FILE_NOT_FOUND`；
# 扩展名不对 → `400`；越界 → `400`。⇒ **本族"次序不承重"**（全表三条吃斜杠的通配
# 前缀都碰不到 `/api/asset/…`），所以**换位不会让它红**。
# ⚠️ 别把"换位了还是绿的"读成"这条哨兵是装饰"：它守的是"**将来**有人在它前面插更宽的通配"。
#
# ★ **另一条正面判据（同一次探针）**：把 `FFMPEG_PATH`/`FFPROBE_PATH`
# 抽掉后，**真视频那一格**回 **500** + `{"code":"FFMPEG_UNAVAILABLE",…}`
# （其余四格不变：404 / 400 / 400 / 400）——这正是 docstring 里说的"没配 ffmpeg 时
# 200 那格翻成 500"那件事，**它看环境，所以不进用例**，只记在这里。
#
