"""★ 前端静态伺服与 /canvas-api 前缀剥离（审查记录 F-5 拍板方案 C）。

## 为什么存在

部署接驳未决（部署文档第 4 节 坑 4）：vite dev 代理只救开发模式，生产构建的 dist
没有代理层、后端零 CORS——生产态前端请求接不到后端。拍板方案 C：**后端伺服
dist 静态 + 同源**（零 CORS、WebView2 指一个端口、符合 MCP spec 的 127.0.0.1
同源形态）。两个件：

1. `STARDUST_WEB_DIST_DIR` env 指向构建产物目录时，`install_web_serving`（**生产
   入口装配段**，create_app 保持对照面纯净）把它挂在 `/`（StaticFiles
   html=True）——dev 模式（不设 env / dist 不存在）行为不变；
2. `/canvas-api/<path>` 中间件剥前缀转 `/`<path>——前端 base 与 vite 代理
   同一个形状，前端零改动。

## 判据

| 用例 | 钉什么 |
|---|---|
| env 指向真目录 → GET / 回 index.html 字节 | 挂载生效 |
| GET /canvas-api/api/canvas → 200 画布 JSON | 前缀剥离生效 |
| env 未设 + 默认路径不存在 → GET / 404 | 不挂不炸（dev 行为不变） |
| WS 打错门 → 握手被拒（不是 500） | `_WebSafeStaticFiles` 守门（IT-6 N-1 取回，追加） |
| WS 打正门 `/ws` → 照旧受理 | 守门不误伤真路由（同上） |
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.entry import install_web_serving

ENV_NAME = "STARDUST_WEB_DIST_DIR"


@pytest.fixture
def dist_dir(tmp_path: Path) -> Path:
    d = tmp_path / "dist"
    d.mkdir()
    (d / "index.html").write_text(
        "<!doctype html><html><body>stardust-dist</body></html>", encoding="utf-8"
    )
    (d / "assets").mkdir()
    (d / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    return d


def test_env指路时_根路径回index_html(tmp_path: Path, dist_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_NAME, str(dist_dir))
    app = create_app(tmp_path / "canvas.json")
    install_web_serving(app)
    client = TestClient(app)

    response = client.get("/")

    assert response.status_code == 200
    assert "stardust-dist" in response.text


def test_env指路时_assets静态字节可达(tmp_path: Path, dist_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_NAME, str(dist_dir))
    app = create_app(tmp_path / "canvas.json")
    install_web_serving(app)
    client = TestClient(app)

    response = client.get("/assets/app.js")

    assert response.status_code == 200
    assert "console.log" in response.text


def test_canvas_api前缀_剥离后命中API(tmp_path: Path, dist_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """/canvas-api/api/canvas → /api/canvas——前端 base 与 vite dev 代理同形。"""
    monkeypatch.setenv(ENV_NAME, str(dist_dir))
    app = create_app(tmp_path / "canvas.json")
    install_web_serving(app)
    client = TestClient(app)

    response = client.get("/canvas-api/api/canvas")

    assert response.status_code == 200, response.text
    body = response.json()
    assert isinstance(body, dict) and "nodes" in body


def test_目录不存在时不挂载_根路径404行为不变(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """dev 行为不变的闸：目录不存在 → 一个 mount 都不加。

    ⚠️ 显式把 env 指到一个**不存在**的目录——不能只 delenv：默认路径
    `parents[2]/web/dist` 在本机可能真有（build 过），那样 GET / 回 200
    恰是想要的生产行为，护栏就测不出「不存在 → 不挂载」这半边。
    """
    monkeypatch.setenv(ENV_NAME, str(tmp_path / "no-such-dist"))
    app = create_app(tmp_path / "canvas.json")
    install_web_serving(app)
    client = TestClient(app)

    response = client.get("/")

    assert response.status_code == 404, "目录不存在时不应挂载 /（dev 行为不变）"


def test_ws打错门_握手被拒而不是500(tmp_path: Path, dist_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """★ WS 打到**没有 WS 路由**的路径：握手被拒，不是 500。

    出处＝IT-6 N-1 真链跑过（`审查记录/11-集成测试IT-5记录.md`）：Starlette
    `StaticFiles.__call__` 的 `assert scope["type"] == "http"` 会把走错门的 WS
    折成 HTTP 500（观感＝"服务器坏了"），而真相是"这儿没有 WS 路由"。修法＝
    `entry._WebSafeStaticFiles` 对非 http scope 按 ASGI 规矩 close（403 语义）。

    **牙齿**：把 mount 换回裸 `StaticFiles` → 这里收到的是 AssertionError，当场红。
    """
    from starlette.websockets import WebSocketDisconnect

    monkeypatch.setenv(ENV_NAME, str(dist_dir))
    app = create_app(tmp_path / "canvas.json")
    install_web_serving(app)
    client = TestClient(app)

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/definitely-not-a-ws-route"):
            pass


def test_ws打正门_守门不误伤(tmp_path: Path, dist_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """真正的 `/ws` 路由照旧受理——路由在 mount **之前**匹配，守门只挡错门。"""
    monkeypatch.setenv(ENV_NAME, str(dist_dir))
    app = create_app(tmp_path / "canvas.json")
    install_web_serving(app)
    client = TestClient(app)

    with client.websocket_connect("/ws") as ws:
        ws.send_text(
            '{"type":"message","session_id":"s-guard",'
            '"content":"hi","client_message_id":"g1"}'
        )
        data = ws.receive_json()

    assert data["type"] == "message_received", data
