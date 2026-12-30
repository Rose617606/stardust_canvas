"""项目库 · 接线哨兵（体验 #10「多项目／切画布」，链A·A14，**3 条**）。

## 本文件守哪一行

家族：项目库 `server.routers.projects`（3）

守的是 `src/server/app.py` 里的：`app.include_router(projects_router)`

**注释掉那一行，本文件这条用例会红**（牙齿见文件末尾那段台账）。

⚠️ **本文件一个 `include_router` 都没有**（夹具若自己装 router，测的就只是路由体、
**接线断了永远不红**）。`create_app()` 里那一行是唯一的接线处，
共用零件在 `tests/server/router_wiring_support.py`。

## 数法（两条独立口径互核，与家族同一句）

| 口径 | 怎么数的 | projects |
|---|---|---|
| ① 装饰器 | 逐条读 `src/server/routers/projects.py` 里的 `@router.*` | **3** |
| ② `router.routes` | `len(server.routers.projects.router.routes)` 直接数（只 import，不发请求） | **3** |

两条口径同数，且都打出下面表里那三条。**这一族是「自造口」**（这一层住在
Electron 主进程/壳里，网关侧没有对应路由）⇒ 没有可对的坐标，口径由本项目自定
（见 `src/server/projects.py` 模块 docstring 的形态表 ＋ 报告栏 4 的逐条列明）。
"""

from __future__ import annotations

from pathlib import Path

from server.routers.projects import router as projects_router
from tests.server.router_wiring_support import _assert_family_registered, _created_app


# ── 项目库：**3 条**（下表三条，两口径同数同形）─────────────────────────────
#
# | 路由 | 状态码 | 是什么 |
# |---|---|---|
# | `GET /api/projects` | 200 | 列出项目根下每一格画布 |
# | `POST /api/projects` | 201 | 建一格新画布目录 |
# | `POST /api/projects/switch` | 200 | 同进程换画布 |
#
# 装饰器口径：`src/server/routers/projects.py` 里那三个 `@router.get/@router.post`
# （常量 `PROJECTS_PATH` / `PROJECTS_SWITCH_PATH`），本表按此列出。
OPERATIONS: tuple[tuple[str, str], ...] = (
    ("GET", "/api/projects"),
    ("POST", "/api/projects"),
    ("POST", "/api/projects/switch"),
)

MODULE = "server.routers.projects"


def test_create_app_registers_projects_routes(tmp_path: Path) -> None:
    """三条都在 `create_app()` 的真路由表上（只读路由表，一个请求都不发）。"""
    app = _created_app(tmp_path)
    _assert_family_registered(app, OPERATIONS, MODULE, len(OPERATIONS))


def test_这一族是三条_装饰器口径与_router_routes_口径同数() -> None:
    """★ 表自检的另一半：`router.routes` 与上面那张手抄表同数且同形。

    Why 单列一条：上面那条只说"表里那三条挂上了"——手抄表本身少抄一条时它照绿。
    """
    actual = tuple(
        (method, route.path)
        for route in projects_router.routes
        for method in sorted(route.methods)
    )
    assert sorted(actual) == sorted(OPERATIONS), actual
