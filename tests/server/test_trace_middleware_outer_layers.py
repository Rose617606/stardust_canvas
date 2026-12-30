"""结构哨兵：追踪中间件（`_RequestTrace`）**外面**不许有 `BaseHTTPMiddleware`。

## 这一条咬什么（只咬这一件事）

`create_app(...)` 再 `server.entry.install_web_serving(app)` 之后，遍历
`app.user_middleware`，找到 `server.request_trace._RequestTrace` 所在位置，
**它前面（＝更外层）的每一条都不许是 `BaseHTTPMiddleware` 的子类。**

## Why 这是机制判据，不是风格偏好

2026-10-17 真机实测：响应头有 `X-Request-Id`，但 `uvicorn.access` 行是 `[req:-]`。
机制（源码实读）：

* `install_web_serving` 里的前缀剥离层挂在 `create_app` **之后**；Starlette 的
  `add_middleware` 往 `user_middleware` 头部插 ⇒ 后挂的在外层，于是剥离层落在
  `_RequestTrace` **外面**；
* 那一层若是 `@app.middleware("http")`，实身就是 `BaseHTTPMiddleware`：它的
  `call_next` 用 anyio 任务组把下游（含追踪中间件）丢进**子任务**；
* 请求号是 `ContextVar`，子任务里 `set()` **不回流父任务**，而 uvicorn 的 access 行
  是在父任务的 `send(http.response.start)` 里打的 ⇒ 号落成 `[req:-]`。

⇒ 只要追踪中间件外面出现任何 `BaseHTTPMiddleware` 子类，"响应头有号、access 行没号"
这个 P0 形状就会复现。修法是把前缀剥离改成**手写 ASGI 中间件**（见
`server.entry._StripCanvasApiPrefix` 的 Why）；本哨兵防的就是有人把它改回去。

## 装配复现（与 `entry.main` 同形，不起服务、不发请求）

`create_app(tmp_path / "canvas.json")` → `install_web_serving(app)`。
`install_web_serving` 里前缀剥离**无条件挂载**（挂载语句在 `if web_dist.is_dir()` 之前），
静态目录只影响 mount；本文件仍给一个真的 tmp dist 目录，让装配与生产完全同形。

## 为什么用 `issubclass` 找类、不用下标

`user_middleware` 的**位置**是 Starlette 内部结构（版本一升就可能变）；而"外层有没有
一层 `BaseHTTPMiddleware`"是机制本身——它才是丢号的原因。所以：
① 先按**类身份**找到 `_RequestTrace` 的位置，② 再对它之前的每一条做
`issubclass(middleware.cls, BaseHTTPMiddleware)`。不钉条数、不钉完整顺序。

## 不咬什么（故意留白）

* 不数中间件条数、不钉 ABC 顺序——加多了以后动一下中间件就红，人会把它删掉；
* 不验证号真的落进 access 行——那是 `tests/integration/test_request_id_access_log.py`
  的活（起真 uvicorn、发真请求）。本件几毫秒、不起服务、不发请求。

## 红/绿怎么切换

* **修复前红**：前缀剥离是 `@app.middleware("http")` ⇒ `BaseHTTPMiddleware`，且后挂
  ⇒ 在 `user_middleware[0]`、追踪中间件之外，断言当场红。
* **修复后绿**：换成手写 ASGI 中间件 ⇒ `Middleware.cls` 不再是
  `BaseHTTPMiddleware` 子类。
* **改回去立刻红**：把那一层写回 `@app.middleware("http")`，本件当场红。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from starlette.middleware.base import BaseHTTPMiddleware

from server.app import create_app
from server.entry import install_web_serving
from server.request_trace import _RequestTrace

# `install_web_serving` 读的那个环境变量名（**外部契约字面量**：从实现 import
# 常量的话，改名会跟着一起改，装配面就没人守着了）。
WEB_DIST_ENV_NAME = "STARDUST_WEB_DIST_DIR"


def test_追踪中间件之外不许有BaseHTTPMiddleware(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    (dist_dir / "index.html").write_text(
        "<!doctype html><html><body>trace-outer-layers-probe</body></html>",
        encoding="utf-8",
    )
    monkeypatch.setenv(WEB_DIST_ENV_NAME, str(dist_dir))

    # 生产装配同形：先建 app（含 body 限额与追踪中间件），再 `install_web_serving`
    # （前缀剥离＋静态 mount）。不包 TestClient——本条不碰请求面。
    app = create_app(tmp_path / "canvas.json")
    install_web_serving(app)

    # ① 按类身份找追踪中间件（不许用固定下标：那是 Starlette 内部结构）。
    trace_positions = [
        position
        for position, middleware in enumerate(app.user_middleware)
        if middleware.cls is _RequestTrace
    ]
    # 找不到或挂多份时下面那条"外层没有 BaseHTTPMiddleware"会变成空绿/误判，
    # 所以先把锚点本身钉住（这不是第二条断言目标，是让第一条断言不落空）。
    assert len(trace_positions) == 1, (
        "追踪中间件（server.request_trace._RequestTrace）应恰好挂一份，"
        f"实际 {len(trace_positions)} 份："
        f"{[middleware.cls.__name__ for middleware in app.user_middleware]}"
    )

    # ② 它前面（更外层）那些条目里，不许有 `BaseHTTPMiddleware` 的子类。
    outer_base_http_middlewares = [
        (
            middleware.cls.__name__,
            getattr(middleware.kwargs.get("dispatch"), "__name__", None),
        )
        for middleware in app.user_middleware[: trace_positions[0]]
        if isinstance(middleware.cls, type)
        and issubclass(middleware.cls, BaseHTTPMiddleware)
    ]

    assert outer_base_http_middlewares == [], (
        "追踪中间件之前出现了 BaseHTTPMiddleware（就是前缀剥离那层）——"
        "它会把追踪中间件丢进 anyio 子任务，请求号的 ContextVar 不回流父任务，"
        "uvicorn 的 access 行会落成 [req:-]。"
        f"实际外层：{outer_base_http_middlewares}"
    )
