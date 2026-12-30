"""接线哨兵家族的**共用零件**（`tests/server/test_app_router_wiring*.py` 那一组共用）。

## 这是什么

`tests/server/test_app_router_wiring.py` 原本是**一个 2382 行 / 158 KB 的文件**，里面按家族住着 18 条接线哨兵（约 12 个家族 / 合计 51 条路由对象）。按家族拆成 9 个测试文件，**共用的那几件零件搬到这里**（拆的时候断言一个字没改，并做过 `ast` 哈希对照）。

## ⚠️ 这里一个 `include_router` 都没有

本仓的清债包把 18 个测试文件里那 21 行**夹具自装**的`include_router` 一次下掉：夹具自己把 router 装上，被测的那一段永远走得到、也就永远不红。接线哨兵的全部价值就是**接线断了它会红**，所以本模块只提供零件：`create_app()` 由各族文件自己调，`src/server/app.py` 里那几行是唯一接线的地方。

## 零件清单

| 名字 | 是什么 |
|---|---|
| `FRAMEWORK_NOT_FOUND_DETAIL` | 框架没命中路由时那一个体（`Not Found`）——**没接线**的签名 |
| `_iter_registered_routes` | 摊平路由表、钻进 `_IncludedRouter`（本版本 FastAPI 把 include 进来的路由包在那个对象里，顶层没有 `.path`） |
| `_real_app_client` | 起**真** `create_app` + `TestClient`（“发请求”那一路的家族用） |
| `_created_app` | 只 `create_app`、**不包 `TestClient`**（“不发请求”那一路的家族用） |
| `_assert_family_registered` | 家族判据四层：① 表自检 ② 差集 ③ 条数 ④ `openapi()` 第二证人 |
| `_route_owner` | 这条路由“是谁的”（含没有 `endpoint` 的 `Mount` 那类——那种也会把请求接走） |

★ 名字一律带前导下划线，是**从源文件按原名搬来**的：案例体里就按这些名字引用它们，改名会动到用例体（拆包的前提是“**断言不动**”）。

**家族 → 文件 → `app.py` 那一行**的对照表在 `tests/server/test_app_router_wiring.py`顶部（那个文件现在守着 M1/M4/M5 五条，并兼作整组的索引）。
"""


from __future__ import annotations

from pathlib import Path
from typing import Any, Iterator

from fastapi.testclient import TestClient

from server.app import create_app


# 框架没命中路由时的那一个体（Starlette/FastAPI 默认 404 处理器）。
FRAMEWORK_NOT_FOUND_DETAIL = "Not Found"


def _iter_registered_routes(routes: Any) -> Iterator[Any]:
    """摊平一条路由表，**钻进 `include_router` 那一层**，逐条吐路由对象。

    ⚠️ **本版本的 FastAPI（0.141.1 / starlette 1.6.0）不把 include 进来的路由摊进
    `app.routes`**：它在顶层放一个 `_IncludedRouter` 包装对象——**那个东西没有
    `.path`**，只有一个 `original_router`。所以"扫一遍 `app.routes` 找路径"在这里
    一条 include 进来的路径都数不到（第一版就是这么红的：`asset_center_routes == []`
    而 app 明明挂上了）。

    同族**同类件**：`_flatten_route_paths`（`tests/server/test_placeholder_routes.py`）
    ——那边是为"数重复"写的，形状**完全一样**。**它是库的内部形状，不是我们的契约**；
    认不出来就"数不到"，那时用例会红，方向是对的。

    `include_router(..., prefix=...)` 传的前缀这里**不反向剥离**（本文件 top-level 的
    14 条 include 一条都没传 prefix；要前缀的那份证据由下面 `openapi()` 那条出）。
    """
    for route in routes:
        if isinstance(getattr(route, "path", None), str):
            yield route
            continue
        included = getattr(route, "original_router", None)
        if included is not None:
            yield from _iter_registered_routes(included.routes)


def _real_app_client(tmp_path: Path) -> tuple[TestClient, Path]:
    """起**真 `create_app`**，回 `(client, workspace)`。

    ⚠️ **本文件一个 `include_router` 都没有**——走的就是 `app.py` 里那几条注册路。
    工作区目录先建出来：`canvas_path.parent` 就是工作区根
    （`service.Canvas.workspace_dir`），而有几条路由对**不存在的根**会先抛。
    """
    workspace = tmp_path / "ws"
    workspace.mkdir(parents=True, exist_ok=True)
    return TestClient(create_app(workspace / "canvas.json")), workspace


def _created_app(tmp_path: Path) -> Any:
    """建真 `create_app`，**不包 `TestClient`**（M6/M7 起的那条**约定**：不碰请求面）。

    工作区目录先建出来（与 `_real_app_client` 同一个理由：`canvas_path.parent`
    就是工作区根，有几条路由对不存在的根会先抛）。
    """
    workspace = tmp_path / "ws"
    workspace.mkdir(parents=True, exist_ok=True)
    return create_app(workspace / "canvas.json")


def _assert_family_registered(
    app: Any,
    operations: tuple[tuple[str, str], ...],
    module: str,
    count: int,
    *,
    openapi_operations: tuple[tuple[str, str], ...] | None = None,
) -> None:
    """一条家族的接线判据：**那一族的 `(方法, 路径, 模块)` 正好全在 `create_app()` 上**。

    这是 M6 第 6 条 / M7 第 7 条那两段断言的**同一套判据**，抽出来给终包四族共用
    （四族都是"不发请求"那一路，**复制四份**就是 4×20 行同一段代码）。
    **判据一个字没动、也没放宽**——各族各自的期望值仍是各自的字面量表
    （后加的那个形参只改 ④ 的期望值**从哪来**，见本节末段）。

    ⚠️ **M6 / M7 那两条没有迁过来**（它们各自的 docstring、数法块、牙齿台账都是按
    自己那段代码的行号写的；迁移只会把它们的描述弄脏）。**这是判断，不是漏做。**

    判据四层，缺一层都拦不住一种走法：

    | # | 断言 | 它拦的是什么 |
    |---|---|---|
    | ① 表自检 | 表长 == 条数闸、表内无重复 | 表被误改时**红在这一行**，而不是后面那些看着像业务 404 的断言 |
    | ② 差集 | `set(actual) == set(expected)`（打印对称差） | 少一条 / 多一条 / 方法错一位 / **被别的模块顶了同一个路径** |
    | ③ 条数 | `len(actual) == count` | **同一条挂两遍**（集合比不出来） |
    | ④ 第二证人 | `openapi()`（FastAPI 从**真挂上去的路由**现生成） | 路由表里有、线上却打不到（`include_context` 那一层） |

    ⚠️ 必须走 `_iter_registered_routes`（钻进 `_IncludedRouter`）：本版本的 FastAPI
    不在 `app.routes` 顶层摊开 include 进来的路由，直接扫顶层会**一条都数不到**
    ——那时红的是用例，但红得**莫名其妙**（看着像"没挂上"，其实是"没扫进去"）。

    ## 形参 `openapi_operations`：**只给"schema 里的路径与路由表不同形"的族用**

    只有**媒体第 1 条（缩略图）**那一族用它，两条跑出来的理由：
    `openapi()["paths"]` 里是 `/api/thumbnail/{requested_path}`——① FastAPI 把
    `{x:path}` 的**转换器后缀抹掉**（`path_format`），② 那条 HEAD 是
    `include_in_schema=False`，**根本不进 schema**。所以那一族 ④ 的期望值必须**另给一份**。

    ⚠️ 它**不是"放宽"**：那一族给的仍是一份**手工抄录**的期望值，比的仍是集合相等；
    **默认 `None` = 与路由表同形**（上面几族一个字都没变，这一层仍是原来那四行）。
    """
    # ① 表自检：表被误改时，失败在这一行而不是后面那些差集断言。
    assert len(operations) == count, (len(operations), count)
    assert len(set(operations)) == count, operations

    expected_paths = {path for _, path in operations}
    expected = sorted((method, path, module) for method, path in operations)
    # ⚠️ **按路径收、不按模块收**——按模块收会把"别的模块顶了同一个路径"放过去。
    # ⚠️ `getattr(route, "methods", ())`（与 `/ws` 那条 websocket 路由同批加的）：
    # `APIWebSocketRoute` **没有 `.methods`**（HTTP 那一族才带），裸取会让**整组**接线哨兵
    # 以 `AttributeError` 红掉——那不是"接线断了"，是这条哨兵认不出一种新的路由对象。
    # **判据一个字没放宽**：HTTP 路由取到的还是原来那个集合；websocket 对象贡献空集，
    # 而任何一族的 `expected_paths` 都不可能含 websocket 路径（它们全是 HTTP 操作表）。
    actual = sorted(
        (method, route.path, route.endpoint.__module__)
        for route in _iter_registered_routes(app.routes)
        for method in getattr(route, "methods", ())
        if route.path in expected_paths
    )
    # ② 逐条：`(方法, 路径, 模块)` 正好那一族——打印对称差，一条条告诉你多了/少了什么。
    assert set(actual) == set(expected), set(actual) ^ set(expected)
    # ③ 条数：**同一条挂两遍**在集合比不出来，用条数挡。
    assert len(actual) == count, actual
    # ④ 第二证人：`openapi()` 与 ① 的"路由表里有"不是同一条路。同类件：
    # `tests/server/test_placeholder_routes.py`（同一条判据）。
    # ⚠️ 期望值默认与路由表同形；`openapi_operations` 只给"schema 里路径不同形"的族用
    # （见本函数 docstring 最后那一段）。
    schema_operations = operations if openapi_operations is None else openapi_operations
    schema_paths = {path for _, path in schema_operations}
    actual_schema_operations = {
        (method.upper(), path)
        for path, path_operations in app.openapi()["paths"].items()
        if path in schema_paths
        for method in path_operations
    }
    assert actual_schema_operations == set(schema_operations), (
        actual_schema_operations ^ set(schema_operations)
    )


def _route_owner(route: Any) -> str:
    """这条路由"是谁的"：有处理函数的报**处理函数的模块**，没有的报 `"<类名>"`。

    Why 不直接写 `route.endpoint.__module__`：哨兵问的是"**第一条**能吃下这个请求的路由是谁"，
    所以**没有 `endpoint` 的东西也必须算进名单**——一个只按前缀兜住的 `Mount`（或任何
    非 `APIRoute` 的路由对象）同样会把请求接走，而它在"`endpoint is not None` 才算"的
    那种写法里会被**悄悄跳过**：那时哨兵**不会红**，看着像在守、其实漏了一整类。
    """
    endpoint = getattr(route, "endpoint", None)
    return f"<{type(route).__name__}>" if endpoint is None else endpoint.__module__
