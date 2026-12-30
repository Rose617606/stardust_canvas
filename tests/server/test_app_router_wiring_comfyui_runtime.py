"""运行时管家接线哨兵（`app.py` 只加一处 include_router；产品未接 ⇒ 红）。

守 `src/server/app.py` 的 `app.include_router(comfyui_runtime_router)`：
去掉/写错这一行，本文件应红。四条操作的路由契约：

- GET  `/api/runtime/comfyui/status`
- POST `/api/runtime/comfyui/install`
- POST `/api/runtime/comfyui/start`
- POST `/api/runtime/comfyui/stop`
"""

from __future__ import annotations

from pathlib import Path

from tests.server.router_wiring_support import (
    _assert_family_registered,
    _created_app,
    _iter_registered_routes,
    _route_owner,
)

RUNTIME_ROUTES_MODULE = "server.routers.comfyui_runtime"
RUNTIME_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("GET", "/api/runtime/comfyui/status"),
    ("POST", "/api/runtime/comfyui/install"),
    ("POST", "/api/runtime/comfyui/start"),
    ("POST", "/api/runtime/comfyui/stop"),
)
RUNTIME_ROUTE_COUNT = 4


def test_create_app_registers_comfyui_runtime_routes(tmp_path: Path) -> None:
    app = _created_app(tmp_path)
    _assert_family_registered(
        app, RUNTIME_OPERATIONS, RUNTIME_ROUTES_MODULE, RUNTIME_ROUTE_COUNT
    )

    matchers = [
        (sorted(getattr(route, "methods", None) or ()), route.path, _route_owner(route))
        for route in _iter_registered_routes(app.routes)
        if getattr(route, "path_regex", None) is not None
        and route.path_regex.match("/api/runtime/comfyui/status") is not None
    ]
    assert matchers, "全表没有路由能匹配 /api/runtime/comfyui/status（运行时路由没挂上？）"
    assert matchers[0][2] == RUNTIME_ROUTES_MODULE, (
        "★ /api/runtime/comfyui/status 被排在运行时路由之前的路由接走了："
        f"{matchers[0]!r}；全表命中清单={matchers!r}"
    )
