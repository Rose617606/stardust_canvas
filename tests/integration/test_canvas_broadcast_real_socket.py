r"""★ 链 1b「甲」集成用例：**服务端写完画布 ⇒ `/ws` 广播**的真 socket 链。

## 这一层单测测不到什么

`tests/server/test_canvas_broadcast.py` 走**桩 socket**（只带 `send_json` 真读的
`client_state` / `send_text`）——它证的是"发给谁"那一层派发逻辑，**没有**真 uvicorn、
真 WS 握手、真广播路径（`create_app` 里那一行接线若断了，那边照样全绿）。这条用例补的正是这些：
真 `uvicorn` 子进程（`tests/integration/conftest.py` 的 `server_factory`）＋ 真
`websockets` 客户端（`websockets.sync`）＋ 真 HTTP（`httpx`）。

## 判据（每条对应一种真链行为）

1. **一端触发服务端写画布 ⇒ 另一端收到帧**，帧的键集／键序／值都与契约完全一致
   （`{"type": "canvas_updated", "origin": "internal"}`）；
2. **每跳带毫秒时戳**（四跳时戳，格式与 1a 相同：写前 `t0` → 响应 `t1` → 收帧 `t2` → 拉齐 `t3`），
   并在用例输出里带出来；
3. **收到帧之后"自动对齐"那一半真做一遍**：收到帧的客户端按前端同一条路去 `GET /api/canvas`，
   拿到刚写进去的那个节点（前端那一跳＝`realignAfterServerChange` → `client.getCanvas()`）；
4. ★ **渲染端保存那条路不发**（C1：保存动作不等于画布变更，别做成"每次保存都广播"）——`POST /api/canvas`
   真写成功（201）之后，**等一个窗，一帧都不该来**；
5. ★ **断开 → 重连 → 仍收帧**——重连之后是新的一条连接（服务端 `_connections`
   里换了一个 key），广播照样送到。

## 撤掉什么会红

- 拿掉 `create_app` 里那行 `service.on_canvas_changed(...)` 接线 ⇒ 第 ①②③ 组全红（一帧都收不到）；
- 把服务侧判据②（`source == RENDERER_WRITE_SOURCE` 不发）摘掉 ⇒ 第 ④ 组红；
- 把 `broadcast` 的客户端集合写死成"第一个连接" ⇒ 第 ③ 组（两个客户端）红；
- 广播那条路若在连接注销后还往死 socket 写 ⇒ 第 ⑤ 组（重连）会红。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from websockets.sync.client import connect as ws_connect

pytestmark = pytest.mark.integration

WS_PATH = "/ws"
FRAME_TIMEOUT_SECONDS = 8.0
#: 「不该来的帧」等的窗：本地网关一个往返是毫秒级，2 秒足够把"其实会来"与"不会来"分开。
QUIET_WINDOW_SECONDS = 2.0

CANVAS_UPDATED_TYPE = "canvas_updated"
ORIGIN_INTERNAL = "internal"

READINGS: list[str] = []


def _now_ms() -> float:
    return time.time() * 1000.0


def _note(label: str, since: float) -> None:
    """记一条带毫秒时戳的测量值（格式与 1a 的两档相同；`-s` 跑时打印出来）。"""
    READINGS.append(f"{label}  +{( _now_ms() - since):.1f} ms  @ {time.strftime('%H:%M:%S')}.{int(_now_ms() % 1000):03d}")


def _ws_url(server) -> str:
    return server.base_url.replace("http://", "ws://") + WS_PATH


def _recv_json(ws, timeout: float = FRAME_TIMEOUT_SECONDS) -> dict:
    raw = ws.recv(timeout=timeout)
    return json.loads(raw)


def _create_text_node(server, content: str = "甲") -> str:
    """让**服务端自己**写一次画布（内部写者：`service.create_text_node`）。"""
    with server.client() as client:
        response = client.post("/api/canvas/text-node", json={"content": content})
    assert response.status_code == 201, f"{response.status_code}: {response.text[:300]}"
    return response.json()["nodeId"]


def test_真链_一端写画布_另一端的两个客户端都收到帧并拉齐(server_factory, tmp_path: Path) -> None:
    """判据 ①②③：真服务 ＋ **两个真 WS 客户端**；一端触发写 ⇒ 另一端收帧并自动拉齐。"""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    server = server_factory(workspace)
    url = _ws_url(server)

    with ws_connect(url, open_timeout=10.0) as watcher_a, ws_connect(url, open_timeout=10.0) as watcher_b:
        started = _now_ms()
        node_id = _create_text_node(server)
        _note("① POST /api/canvas/text-node 201（服务端自己写画布；线上读数＝请求与响应整段）", started)

        frame_a = _recv_json(watcher_a)
        _note("② 客户端 A 收到帧（`+X ms` 自①那一发起算）", started)
        frame_b = _recv_json(watcher_b)
        _note("③ 客户端 B 收到帧", started)

        # 键集、**键序**、值都要与契约完全一致（`JSON.stringify` 的插入序是合约的一部分）。
        for label, frame in (("A", frame_a), ("B", frame_b)):
            assert list(frame.keys()) == ["type", "origin"], f"客户端 {label} 的帧键序不符：{frame}"
            assert frame == {"type": CANVAS_UPDATED_TYPE, "origin": ORIGIN_INTERNAL}, frame

        # ★ "自动对齐"那一半：收到帧的客户端按前端同一条路（`client.getCanvas()`）去拉，
        #   那个刚写进去的节点必须在。这一句是把"帧到了"与"页面真能对上"接起来的那一环。
        with server.client() as client:
            canvas = client.get("/api/canvas")
        _note("④ GET /api/canvas（收帧方走的对齐那一跳）", started)
        assert canvas.status_code == 200
        node_ids = [node["id"] for node in canvas.json()["nodes"]]
        assert node_id in node_ids, f"对齐之后画布上应当有 {node_id}：{node_ids}"

    assert len(READINGS) == 4
    for line in READINGS:
        print(line)  # noqa: T201 —— 这些测量值正是本用例要输出的内容（`-s` 时可见）


def test_渲染端保存那条路_一帧都不发(server_factory, tmp_path: Path) -> None:
    """判据 ④（C1）：`POST /api/canvas`（`source="renderer"`）真写成功，**但不广播**。

    渲染端保存本身不发帧：只有网关 reconcile 出真实改动时才 emit（`origin: "reconcile"`）。
    这条链取保守边＝`source="renderer"` 的保存一律不发，判据只看"画布是否真的变了"。

    ★ 这条用例自带"有牙"的自证：同一窗口里**先**验了内部写者会来帧（上面的用例），
    所以"这里没有帧"不是因为"这条链本来就不发帧"。
    """
    workspace = tmp_path / "ws"
    workspace.mkdir()
    server = server_factory(workspace)
    url = _ws_url(server)

    with ws_connect(url, open_timeout=10.0) as watcher:
        # ① 先拿凭证（`GET /api/canvas` 的响应头），再整份保存——渲染端那条路的真实形状。
        with server.client() as client:
            baseline = client.get("/api/canvas")
        version = baseline.headers.get("x-stardust-canvas-version")
        assert version, "服务端没发版本凭证，这条用例的前提不成立"
        payload = baseline.json()
        payload["nodes"] = list(payload["nodes"]) + [
            {
                "id": "renderer-added-1",
                "type": "text",
                "positions": {payload["mode"]: {"x": 10, "y": 10}},
                "data": {"name": "渲染端加的"},
            }
        ]
        started = _now_ms()
        with server.client() as client:
            response = client.post(
                "/api/canvas",
                json=payload,
                headers={"x-stardust-canvas-base-version": version},
            )
        _note("⑤ POST /api/canvas 201（渲染端自己保存）", started)
        assert response.status_code == 201, f"{response.status_code}: {response.text[:300]}"

        # 它真的写进去了（否则"没有帧"是因为"没写"——那是另一回事）。
        with server.client() as client:
            after = client.get("/api/canvas")
        assert "renderer-added-1" in [node["id"] for node in after.json()["nodes"]]

        # ★ 等一个窗：渲染端那条路**一帧都不该来**。
        with pytest.raises(TimeoutError):
            watcher.recv(timeout=QUIET_WINDOW_SECONDS)
        _note("⑥ 窗口内没有帧（渲染端那条路不发）", started)

    for line in READINGS[-2:]:
        print(line)  # noqa: T201


def test_断开_重连_仍收帧(server_factory, tmp_path: Path) -> None:
    """判据 ⑤：断开 → 重连 → **仍收帧**。

    Why 是这一格的自然风险点：`_connections` 是"键＝WebSocket 对象"的表，断开时
    `unregister_connection` 把旧那个摘掉、重连是**另一个对象**——广播若把客户端集合
    缓存住了（或者在注销之后还往旧 socket 写），这一格就会静默失灵。
    """
    workspace = tmp_path / "ws"
    workspace.mkdir()
    server = server_factory(workspace)
    url = _ws_url(server)

    # 第一条连接：连上、收一帧、断开。
    with ws_connect(url, open_timeout=10.0) as first:
        node_a = _create_text_node(server, "第一批")
        assert _recv_json(first) == {"type": CANVAS_UPDATED_TYPE, "origin": ORIGIN_INTERNAL}
    # 断开之后服务端那一侧要来得及把连接摘掉（`handle_connection` 的 finally 在收帧
    # 循环返回之后跑；给一小段窗口，别把竞态当成本用例的判据）。
    time.sleep(0.3)

    # 第二条连接（重连）：仍是同一条 URL，仍收得到。
    started = _now_ms()
    with ws_connect(url, open_timeout=10.0) as second:
        node_b = _create_text_node(server, "第二批")
        _note("⑦ 重连之后服务端再一次写画布", started)
        frame = _recv_json(second)
        _note("⑧ 重连的那条连接收到帧", started)
        assert frame == {"type": CANVAS_UPDATED_TYPE, "origin": ORIGIN_INTERNAL}
    assert node_b != node_a

    print(READINGS[-2])  # noqa: T201
    print(READINGS[-1])  # noqa: T201
