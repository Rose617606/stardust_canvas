"""接线哨兵 · 五族（M10 a4 + b2 + c3 + M8 1 + M9 1 = **11 条 / 5 条用例**）。

本文件是接线哨兵家族：只验证 `src/server/app.py` 里那几行 `include_router` 真的在。

## 本文件守哪一行

家族：M10-a `health_probe`（4）/ M10-b `lease_heartbeat`（2）/ M10-c `misc_ops`（3）/ M8 `files_by_id`（1）/ M9 `undo`（1）

守的是 `src/server/app.py` 里的：`app.include_router(health_probe_router)` / `app.include_router(lease_heartbeat_router)` / `app.include_router(misc_ops_router)` / `app.include_router(files_by_id_router)` / `app.include_router(undo_router)`

**注释掉那一行，本文件对应用例会红**（各族的牙齿读数见文件末尾那段台账）。

⚠️ **M10-a 那张表是 4 条**（含 `GET /api/health/activity`）——那张表是**集合相等**，
跟着真路由走（规矩：① 表里那一行；② 它旁边的条数闸，两处一起改）。

## 用例

| 用例 | 盯什么 |
|---|---|
| `test_create_app_registers_m10_health_probe_routes` | 四条健康探针**发请求**（200 ＋ 回话体 ＋ 键序）：前三条是固定的 `status/info/error/details` 四键回话 ＋ `Cache-Control`，第四条（`activity`）是活动快照且**不挂** `Cache-Control` |
| `test_create_app_registers_m10_lease_heartbeat_routes` | 两条只读路由表（进程级单例的写面，不替它管收尾） |
| `test_create_app_registers_m10_misc_ops_routes` | 三条只读路由表（一条要真 HEIC 字节、一条会出网） |
| `test_create_app_registers_m8_static_file_by_id_route` | 挂上了 + ★ **次序哨兵**（必须排在 `/files/{requested_path:path}` 之前） |
| `test_create_app_registers_m9_undo_route` | 那一条只读路由表（无次序约束） |

⚠️ **本文件一个 `include_router` 都没有**（本仓历史注 `d223777` 清过的老坑：夹具自己把 router 装上，测的就是路由体、**接线断了永远不红**）。`create_app()` 里那几行是唯一的接线来源。共用零件在 `tests/server/router_wiring_support.py`。

## 五族**性质不同，别错套**

* **M10-a 发请求**：前三条只回常量，不建库、不落盘、不碰 `app.state`；**第四条要
  `app.state`**（账本／易失票／在跑表三个挂点，源缺席时它照样回 200）——四条都是
  "够格发请求"的那一类，但**只读、无副作用**（`?drain=1` 那一半本用例**不打**：
  它会真改租约那个进程级单例，归 `tests/server/test_health_activity_routes.py` 管）。
* **其余四族不发请求**：M10-b / M10-c / M9 都是进程级单例的写面（接线台账不替别的模块管收尾），M8 的次序判据**读路由表比发请求更直接**（不用先经服务层造一份真资产行）。

★ M8 那一族藏着两件事：① 挂上了 ② **次序**（`/files/{requested_path:path}` 的 `path` 转换器吃斜杠，排到它后面就被吃掉 ⇒ 同一个请求从 200 真字节变 404 空体）。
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
)


# ── 五族：M10（a 4 + b 2 + c 3）+ M8（1）+ M9（1）= **11** 条 ────────────
#
# ## 数法（**两条独立口径互核**）
#
# | 口径 | 怎么数的 | health_probe | lease_heartbeat | misc_ops | files_by_id | undo |
# |---|---|---|---|---|---|---|
# | ① 装饰器 | 逐条读 `src/server/routers/<模块>.py` 里的 `@router.*` | **4** | **2** | **3** | **1** | **1** |
# | ② `router.routes` | `len(server.routers.<模块>.router.routes)` 实测（只 import，不发请求） | **4** | **2** | **3** | **1** | **1** |
#
# **4 + 2 + 3 + 1 + 1 = 11** ✓（`health_probe` 那一格是 4 条：第四条
# `GET /api/health/activity` 也在表里；其余四格未变）。
#
# 动词分布：`GET 5 / POST 5 / DELETE 1 = 11`
# （a 是四个 GET、b 是 DELETE + POST、c 是三个 POST、M8 一个 GET、M9 一个 POST）。
#
# ## ★ 参数名以真路由为准
#
# `src/server/routers/files_by_id.py` 的 `ASSET_FILE_ROUTE` 与 `router.routes` 两种读法
# 都是 **`/files/id/{asset_id}`**——参数名是本仓的 `{asset_id}`，不是 `:assetId` 那种写法。
# ⚠️ 这与 M6/M7 两张表**同一条规矩**：钉的是**落进 `app.routes` 的那一串**，所以按
# 装饰器/常量核对（M6 那张表连 `{entity_id}` 这种本仓命名也是这样核的）。
#
# ## ★ 加这五族的规矩（**与 M6/M7 那两段同一句**）
#
# 每张表的断言都是**集合相等** + 条数相等。⚠️ **判据的边界**：
# 判据那一步按**表里那些路径**过滤（`if route.path in expected_paths`，见
# `router_wiring_support._assert_family_registered`），所以**多出来的那条如果不在表里，
# 它不会让本用例红**——"router 里多一条，对应用例就会红"这句话对**表外新增**不成立。
# ⇒ **加路由的改动必须自己把表改了**（这条不是假红，是表落后于真路由）。
# 红的时候改两处：① 表里那一行（按装饰器/常量核对）；② 它旁边的条数闸。
# ⚠️ **加路由的改动不许碰 `src/server/app.py`**——加路由是 router 模块的事、
# 接线是 `src/server/app.py` 的事。

# `GET api/health/live|ready|`、`GET api/health` 三条都带 `Cache-Control` 头，
# 路径常量见 `src/server/routers/health_probe.py` 的 `HEALTH_LIVE_PATH` /
# `HEALTH_READY_PATH` / `HEALTH_CHECK_PATH`——**同族的 `suspend-lease` 没有**，
# 见下面 b 族。
#
# ★ 第四条 `GET api/health/activity` **同族但不同形**：
# 没有 `@HealthCheck` ⇒ **不挂 `Cache-Control`**；体也不是那四个键的常回话（活动快照，
# 服务体在 `src/canvas/runtime_health.py`）。本表的断言仍是集合相等，所以它照样进表。
M10_HEALTH_PROBE_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("GET", "/api/health/live"),
    ("GET", "/api/health/ready"),
    ("GET", "/api/health"),
    ("GET", "/api/health/activity"),
)
M10_HEALTH_PROBE_ROUTE_COUNT = 4
M10_HEALTH_PROBE_ROUTES_MODULE = "server.routers.health_probe"

# 前三条健康路由的常回话：`status` / `info` / `error` / `details` 四个键。
# **键序也是它**——改顺序就是改契约。
M10_HEALTH_PROBE_OK_BODY: dict[str, Any] = {
    "status": "ok",
    "info": {},
    "error": {},
    "details": {},
}
# `src/canvas/health_probe.py` 的 `CACHE_CONTROL_HEADER_NAME` / `CACHE_CONTROL_HEADER_VALUE`。
M10_HEALTH_PROBE_CACHE_CONTROL_HEADER = "Cache-Control"
M10_HEALTH_PROBE_CACHE_CONTROL = "no-cache, no-store, must-revalidate"

# ── 第四条（`activity`）自己的判据（**别套前三条的判据**）───────────
#
# 期望值只在"**形状**"这一层：键集与键序（下面八个键的书写序）。**不钉值**——那些值
# 随账本／在跑表变，钉死就成了一条"看环境"的用例；值的判据在
# `tests/server/test_health_activity_routes.py`（夹具自己控三个源）。
M10_HEALTH_PROBE_ACTIVITY_PATH = "/api/health/activity"
M10_HEALTH_PROBE_ACTIVITY_BODY_KEYS = (
    "active_durable_generations",
    "active_volatile_generations",
    "active_dag_watches",
    "background_activity_unknown",
    "safe_to_suspend",
    "safe_to_restart",
    "safe_to_close",
    "blocking_reasons",
)

# `DELETE api/health/suspend-lease` + `POST api/heartbeat`。
# ⚠️ 两条**都不带** `Cache-Control`（那两条路由上都没有 `HealthCheck`）——
# **别为了"统一"给它们补上**。
M10_LEASE_HEARTBEAT_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("DELETE", "/api/health/suspend-lease"),
    ("POST", "/api/heartbeat"),
)
M10_LEASE_HEARTBEAT_ROUTE_COUNT = 2
M10_LEASE_HEARTBEAT_ROUTES_MODULE = "server.routers.lease_heartbeat"

# `POST api/i18n/lang`（`src/canvas/misc_ops.py` 的 `I18N_LANG_PATH` /
# `I18N_LANG_STATUS_CODE`）/ `POST api/media/heic-preview`（`HEIC_PREVIEW_PATH` /
# `HEIC_PREVIEW_STATUS_CODE`）/ `POST api/web-media/yt-dlp`（`WEB_MEDIA_PATH` /
# `WEB_MEDIA_STATUS_CODE`）。三条都是 POST，**状态码不都是 201**：i18n 那条显式 200，
# 另两条 201。状态码不归本文件管（它是"路由体"的判据，在
# `tests/misc_ops_test.py::test_两条是201_一条是200` 那边）。
M10_MISC_OPS_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("POST", "/api/i18n/lang"),
    ("POST", "/api/media/heic-preview"),
    ("POST", "/api/web-media/yt-dlp"),
)
M10_MISC_OPS_ROUTE_COUNT = 3
M10_MISC_OPS_ROUTES_MODULE = "server.routers.misc_ops"

# `/files/id/{asset_id}`（`src/server/routers/files_by_id.py` 的 `ASSET_FILE_ROUTE`）。
# ★ **参数名是本仓的 `{asset_id}`**（见上面那段「参数名以真路由为准」）。
M8_STATIC_FILE_BY_ID_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("GET", "/files/id/{asset_id}"),
)
M8_STATIC_FILE_BY_ID_ROUTE_COUNT = 1
M8_STATIC_FILE_BY_ID_ROUTES_MODULE = "server.routers.files_by_id"

# ★ 次序哨兵用的那两串（见 `test_create_app_registers_m8_static_file_by_id_route`）。
# 通配那条住 `src/server/routers/media_files.py` 的
# `@router.get` / `@router.head("/files/{requested_path:path}")`。
M8_ASSET_FILE_PATH = "/files/id/{asset_id}"
M8_WILDCARD_PATH = "/files/{requested_path:path}"

# `POST /api/operations/undo`（`src/canvas/undo.py` 的 `OPERATIONS_UNDO_PATH`；
# router 挂空前缀，路径常量复用见 `src/server/routers/undo.py` 的 `UNDO_PATH`）。
M9_UNDO_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("POST", "/api/operations/undo"),
)
M9_UNDO_ROUTE_COUNT = 1
M9_UNDO_ROUTES_MODULE = "server.routers.undo"


def test_create_app_registers_m10_health_probe_routes(tmp_path: Path) -> None:
    """M10-a `server.routers.health_probe`（**4**）→ **那四条真挂上了，而且真的回话**。

    ## 这一条是**发请求的族**（其余四族只读路由表）

    发请求的前提是本族只读内存、不碰盘；M10-a **前三条**这条性质更硬：
    处理器体只做一件事：`health_check_service.check(HEALTH_INDICATORS)`
    （`HEALTH_INDICATORS` 是空元组）——**连 `app.state` 都不读**
    （`src/server/routers/health_probe.py` 模块 docstring 自证："前三条**不依赖任何
    服务实例**（不碰 `app.state` / 工作区 / 盘）"）。所以它够格走"挑一条一定成功的
    路径拿 200"那套。
    ★ **第四条（`activity`）要 `app.state`**（账本／易失票／在跑表三个挂点），但它仍是
    **只读**：本用例只打不带 `?drain` 的那一发（带 `?drain=1` 会真改租约那个进程级单例
    ——同 b 族那条理由，那一格归 `tests/server/test_health_activity_routes.py`）。

    ⚠️ **它的兄弟 b / c 两条走的是另一半路**（不发请求）：b 的 `suspend-lease` 只改一个
    进程级单例；c 的 `heic-preview` 要真 HEIC 字节、`yt-dlp` 第二格会出网。
    **两个家族性质不同，别把这一条的形状套到它们头上。**

    ## 为什么只断言 200 不够

    (a) `src/server/app.py` 那一行没写 → **404** 框架体 `{"detail": "Not Found"}`；
    (b) 注册了、业务对象找不到 → 健康路由**没有这一格**（它不查任何业务对象）。
    ⇒ 200 已经能分开"接上了"与"没接"，**但再加两层更狠**：① 体正好是那四个键
    （且**键序**是 `status/info/error/details`）② `Cache-Control` 是那一串
    ——别的路由不会恰好回出这一对。

    ## 期望值的判据

    `M10_HEALTH_PROBE_OK_BODY` / `M10_HEALTH_PROBE_CACHE_CONTROL` 两个常量就是本用例钉的
    返回体与响应头：前三条健康路由应回 `status/info/error/details` 四个空键，并带那一串
    `Cache-Control`。

    ⚠️ `live` 还会挂一个 `X-Gateway-Nonce` 头，**且只有它挂**——本用例
    **不碰那个头**：它是 `GATEWAY_NONCE` 环境变量驱动的（加载时读一次），
    断言它就变成一条**看环境**的用例。那一格的真判据在
    `tests/health_probe_test.py::test_只有live挂nonce头`（它自己控 nonce）。

    ## 第四条（`activity`）**走另一套判据**

    它不给那四个键的常回话，也**不挂** `Cache-Control`（该段路由上没有 `@HealthCheck`）。
    本用例对它只钉两件**形状**的事：**键集与键序**——值随账本／
    在跑表变，钉值就成了"看环境"的用例（值的判据在
    `tests/server/test_health_activity_routes.py`，夹具自己控三个源）。**`?drain=1`
    那一半本用例不打**：它会真改租约那个进程级单例（同 b 族那条理由）。

    牙齿见末尾「牙齿台账」（注释掉那一行 → 只红本用例，
    失败消息正是 `{"detail":"Not Found"}`）。
    """
    app = _created_app(tmp_path)
    _assert_family_registered(
        app,
        M10_HEALTH_PROBE_OPERATIONS,
        M10_HEALTH_PROBE_ROUTES_MODULE,
        M10_HEALTH_PROBE_ROUTE_COUNT,
    )

    with TestClient(app) as client:
        for method, path in M10_HEALTH_PROBE_OPERATIONS:
            if path == M10_HEALTH_PROBE_ACTIVITY_PATH:
                continue
            response = client.request(method, path)
            assert response.status_code == 200, (path, response.text)
            body = response.json()
            assert body == M10_HEALTH_PROBE_OK_BODY, (path, body)
            # 键序也是它——改顺序就是改契约。
            assert list(body) == ["status", "info", "error", "details"], (path, body)
            assert response.headers[M10_HEALTH_PROBE_CACHE_CONTROL_HEADER] == (
                M10_HEALTH_PROBE_CACHE_CONTROL
            ), (path, dict(response.headers))
            assert FRAMEWORK_NOT_FOUND_DETAIL not in response.text, path

        # ── 第四条：`activity`（形状两件：键集 ＋ 键序；★ **不挂** `Cache-Control`）──
        activity = client.get(M10_HEALTH_PROBE_ACTIVITY_PATH)
        assert activity.status_code == 200, activity.text
        activity_body = activity.json()
        assert tuple(activity_body) == M10_HEALTH_PROBE_ACTIVITY_BODY_KEYS, activity_body
        assert M10_HEALTH_PROBE_CACHE_CONTROL_HEADER not in activity.headers, (
            "activity 那一段装饰器里没有 @HealthCheck ⇒ 它**不挂** Cache-Control"
            "（同族三条都挂，别顺手统一）",
            dict(activity.headers),
        )
        assert FRAMEWORK_NOT_FOUND_DETAIL not in activity.text


def test_create_app_registers_m10_lease_heartbeat_routes(tmp_path: Path) -> None:
    """M10-b `server.routers.lease_heartbeat`（2）→ **那两条 `(方法, 路径)` 全在 app 上**。

    ## ★ 这一条**不发请求**——虽然它的兄弟 M10-a 发了

    这一族**可以**发请求（`DELETE suspend-lease` 只改一个内存单例、`POST heartbeat`
    换个 body 就行），但本文件只读路由表：它守的是**进程级单例的写面**
    ——`release_suspend_drain_lease()` 改的是 `src/canvas/lease_heartbeat.py` 的模块级
    `_lease_until`；`POST /api/heartbeat` 会把 `Heartbeat.pending_commands`
    **取走即清空**。本文件是**接线台账**，让每个用例都去管那两个单例的收尾，
    就是把"接线"这件事绑到"别的模块状态还干净"上。

    ⇒ **本用例只读路由表**。代价与 M6/M7 那两条相同：它证明"挂上了"，
    **不证明**处理函数回话对不对——那是 `tests/lease_heartbeat_test.py` 那一族
    （夹具自己 `include_router`）的活，与本文件互补。

    ⚠️ 与 M10-a **不同**：这两条**不带 `Cache-Control`**（那两条路由上都没有
    `HealthCheck`）。本用例只钉路径与方法，不钉头——但**记着这件事**，
    别将来"统一"补上去。

    牙齿见末尾「牙齿台账」（注释掉那一行 → 只红本用例）。
    """
    app = _created_app(tmp_path)
    _assert_family_registered(
        app,
        M10_LEASE_HEARTBEAT_OPERATIONS,
        M10_LEASE_HEARTBEAT_ROUTES_MODULE,
        M10_LEASE_HEARTBEAT_ROUTE_COUNT,
    )


def test_create_app_registers_m10_misc_ops_routes(tmp_path: Path) -> None:
    """M10-c `server.routers.misc_ops`（3）→ **那三条 `(方法, 路径)` 全在 app 上**。

    ## 这一条也不发请求——而且**其中一条本来就是"别拿真 workspace 打"**

    三条路由逐条看，**三条里两条不适合由本文件打**：

    | 路由 | 本文件为什么不打 |
    |---|---|
    | `POST /api/i18n/lang` | 它改的 `src/canvas/misc_ops.py` 的 `_user_language` 是**模块级单例**，收尾要 `reset_user_language()`；同 b 族那条理由——接线台账不替别的模块管状态 |
    | `POST /api/media/heic-preview` | 它的各格**都要求先构造请求体/文件名**（`?filename=` 那一格也是"业务判据"），而它要证的是"接线"——**在接线台账里重做一遍业务用例没有信息增益** |
    | `POST /api/web-media/yt-dlp` | ★ **第三格会出网下二进制**。前两格（校验 / SSRF）不出网，但"挑一格安全的打"= 把这条用例的成败绑到 `validate_web_media_request` 的九条规则上 |

    ⇒ **本用例只读路由表**（同 M6/M7 的取舍）。三条**都不建目录、不出网**这件事由
    `tests/misc_ops_test.py::test_execute跑完不落任何盘` 钉着——**那是业务面的判据，
    本文件不重复它**。

    ⚠️ `POST /api/media/heic-preview` 的 **64MB raw 挂载**在 `src/server/app.py` 的
    `_body_parser_mounts` 里（`_HEIC_PREVIEW_RAW_LIMIT_BYTES`），本文件不重复钉它；
    它归 `tests/server/test_app_body_limit_mounts.py` 守。

    牙齿见末尾「牙齿台账」（注释掉那一行 → 只红本用例）。
    """
    app = _created_app(tmp_path)
    _assert_family_registered(
        app,
        M10_MISC_OPS_OPERATIONS,
        M10_MISC_OPS_ROUTES_MODULE,
        M10_MISC_OPS_ROUTE_COUNT,
    )


def test_create_app_registers_m8_static_file_by_id_route(tmp_path: Path) -> None:
    """M8 `server.routers.files_by_id`（1）→ **那一条挂上了，而且排在通配路由之前**。

    ## ★ 这一条里有两件事，第二件更重要

    **① 挂上了**：`GET /files/id/{asset_id}` 在 `create_app()` 的路由表上、处理器来自
    `server.routers.files_by_id`（`_assert_family_registered` 那四层）。

    **② 次序**：★ **`/files/{requested_path:path}` 的 `path` 转换器吃斜杠**，它**也能匹配**
    `/files/id/<任何东西>`；Starlette 按注册次序取**第一个**命中 ⇒ 把本 router 排到
    `media_files_router` **后面** = 被它吃掉。**这一个断言就是"注册在它之前"的机器可判定形式**：
    注册次序在路由表里就是先后次序，**不需要发一个请求去问**。

    ## 次序判据的实测记录

    接线后当场跑（真 `create_app` + 真 `TestClient`，工作区在 tmp）：

    | 摆法 | `GET /files/id/<真 assetId>` |
    |---|---|
    | 接线位（`files_by_id` 在 `media_files` 之前） | **200**，body = `b"ORDERING-MATTERS-0123456789"` |
    | 把那个 `_IncludedRouter` 挪到 `app.router.routes` 末尾 | **404**，body = `b""`（被 `src/server/routers/media_files.py` 的 `serve_workspace_file` 接走，把 `id/<assetId>` 当工作区相对路径） |

    同一件事 `tests/files_by_id_test.py::test_次序判别_两种包含次序是两种行为`
    也把两种次序各打一次。

    ## 为什么不发请求去证

    发请求那条路要先经**服务层**造一份真资产行（`src/canvas/vault.py` 的 `enroll_asset`），
    等于把"接线"的成败绑到 `enroll_asset` 上；而次序这件事的**本体**就是"两条路由在表里的先后"，
    直接读表更近、且不依赖任何服务。
    ⚠️ **代价照实说**：本用例证明了"次序对"，**没有**证明"次序对了之后那个请求真的 200"
    ——后一半由上面那张表 + `tests/files_by_id_test.py` 那一族负责（它们真出字节）。

    ## `len(files_paths) == 3` 那一行在挡什么

    `/files/` 一族现在正好三条：本路由 1 条 + 通配的 `GET`/`HEAD` 2 条。
    **多出第三条**（有人在两者之间插了别的 `/files/...`）会把这条次序判据架空
    ——所以条数也钉住。⚠️ 它红了先看是谁加了路由：**那多半是 HTTP 面真的变了**
    （同 M6 那张表红的时候的道理），别顺手改数字。

    牙齿见末尾「牙齿台账」（两种坏法：**注释掉**那一行 → 红在①；
    **挪到 `media_files_router` 之后** → ①照绿、红在②）。
    """
    app = _created_app(tmp_path)
    _assert_family_registered(
        app,
        M8_STATIC_FILE_BY_ID_OPERATIONS,
        M8_STATIC_FILE_BY_ID_ROUTES_MODULE,
        M8_STATIC_FILE_BY_ID_ROUTE_COUNT,
    )

    # ★ 次序哨兵：**读路由表，不发请求**（理由见 docstring）。
    files_paths = [
        route.path
        for route in _iter_registered_routes(app.routes)
        if route.path.startswith("/files/")
    ]
    assert len(files_paths) == 3, files_paths
    assert M8_ASSET_FILE_PATH in files_paths, files_paths
    assert M8_WILDCARD_PATH in files_paths, files_paths
    assert files_paths.index(M8_ASSET_FILE_PATH) < files_paths.index(M8_WILDCARD_PATH), (
        "★ 次序错了：`/files/id/{asset_id}` 排在通配路由 `/files/{requested_path:path}` "
        "之后 ⇒ 它被通配路由吃掉（同一个请求从 200 真字节变 404 空体）。"
        "把 `app.py` 里 `app.include_router(files_by_id_router)` 挪回 "
        "`app.include_router(media_files_router)` 之前。实测次序：" + repr(files_paths)
    )


def test_create_app_registers_m9_undo_route(tmp_path: Path) -> None:
    """M9 `server.routers.undo`（1）→ **那一条 `(方法, 路径)` 在 app 上**。

    ## 这一条也不发请求（虽然这一族本来可以直接打）

    `POST /api/operations/undo` 可以直接打：只读内存里的栈 + 变一次 `vault` 绑定，
    空栈时回 **409 + `{"code":"UNDO_STACK_EMPTY","message":"Undo stack is empty"}`**
    （状态码与体一致，见 `tests/undo_test.py`）。**本文件只读路由表**，两条理由：

    1. **它是进程级单例的写面**：M9 那三个单例（`operation_stack` / `mutation_queue` /
       `trash_buffer`）是**进程级**的，发请求跑完要 `canvas.undo.reset_for_tests()` 收尾
       ——接线台账不替别的模块管收尾（与 b / c 两族同一条理由）。
    2. **那一格证不出更多东西**：在没做过任何写操作的 app 上打它，栈恒空 ⇒ 永远回
       空栈 409，证不出比"挂上了"更多的东西（`src/canvas/file_ops.py` 的写面另有
       `tests/server/test_file_ops_undo.py` 管）。

    ⇒ **本用例只读路由表**。状态码 / 回话形状的判据在
    `tests/undo_test.py::test_空栈状态码是409不是201` /
    `test_空栈的错误体逐字就是code与message`
    （夹具自己 `include_router`，与本文件互补）。

    ## 这一条与 M8 那条的差别

    M9 这条**没有次序约束**：`/api/operations/undo` 与任何既有路径都不撞
    （全表 `(方法, 路径)` 零重复）——所以 `src/server/app.py` 里它放哪儿都行，
    本用例也**不断言次序**。别把 M8 那条的形状套过来。

    牙齿见末尾「牙齿台账」（注释掉那一行 → 只红本用例）。
    """
    app = _created_app(tmp_path)
    _assert_family_registered(
        app,
        M9_UNDO_OPERATIONS,
        M9_UNDO_ROUTES_MODULE,
        M9_UNDO_ROUTE_COUNT,
    )


# ── 牙齿台账：五族（**拆分前读数**，本文件现只 5 条）（注释掉每条 include 各跑一次）──
#
# 跑法：`--color=no -q`——**改一处 → 跑 → 恢复原样**（每次改动都做 sha256 校验；
# 收工与开工的 sha256 相同）。五条 include 各注释一次：
#
# | 注释掉的行 | 跑哪些文件 | 结果 | 是哪一条红 |
# |---|---|---|---|
# | `health_probe_router` | 本文件 | **1 failed, 11 passed** | `test_create_app_registers_m10_health_probe_routes` |
# | `lease_heartbeat_router` | 本文件 | **1 failed, 11 passed** | `test_create_app_registers_m10_lease_heartbeat_routes` |
# | `misc_ops_router` | 本文件 | **1 failed, 11 passed** | `test_create_app_registers_m10_misc_ops_routes` |
# | `undo_router` | 本文件 + `tests/undo_test.py` | **1 failed, 83 passed** | `test_create_app_registers_m9_undo_route` |
# | `files_by_id_router` | 本文件 + `tests/files_by_id_test.py` | **2 failed, 26 passed** | 本文件那条 + `files_by_id_test.py::test_次序判别_两种包含次序是两种行为`（见下） |
#
# ★ **`undo_router` 那一格顺带证了另一件事**：当时 `tests/undo_test.py` 那 **83 条**照绿
# ——接线只挂 router，不动 `src/canvas/file_ops.py` 的写面。
#
# ★ **`files_by_id_router` 那一格是唯一一个有"连累红"的**：`files_by_id_test.py` 那条
# 次序判别用例的 (a) 半（正确次序 → 200 + 真字节）现在**靠的就是真接线**，
# 所以接线一撤它跟着红。**这不是误伤，是它现在真的在替接线说话**。
#
# ── 换位突变（不是注释）——次序哨兵的实测点 ──────────
#
# `files_by_id_router` 那一行**挪到 `media_files_router` 之后**（两行都还在，只是换了位）：
#
# | 结果 | 是哪一条红 |
# |---|---|
# | **1 failed, 11 passed** | `test_create_app_registers_m8_static_file_by_id_route`（**只此一条**） |
#
# ★ **红的是次序那一句，不是 ①（挂上了）那一句**——因为换个位不等于没挂：
# 家族断言照绿，红的是 `files_paths.index(...) < files_paths.index(...)`。
# **这就是次序哨兵的牙**：它咬的是"位置"，不是"有没有"。
# （M6-f 那次"加路由 → 表没改"红在条数闸 ①、差集 ② 轮不到，是同一个道理的另一面：
# **先红哪一句，取决于坏在哪一层**。）
#
# ⚠️ 与 `tests/files_by_id_test.py` 那条**读源码**的哨兵（`test_接线次序哨兵_必须排在
# media_files之前`）分工不同：那条读的是 `src/server/app.py` 的**文本先后**，这一条读的是
# **真路由表的先后**。两条都留着——文本那条会被人"按名字搜再挪位置"绕过去时，
# 路由表这条不会。
#
