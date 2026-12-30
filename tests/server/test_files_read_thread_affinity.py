"""六条文件读路由的**线程归属**回归：阻塞助手必须在 worker 线程完成。

## Why 这条测试必须存在

`异步阻塞 I/O 检查脚本` 的 AST 判法**不追跨文件同步助手**（见该脚本
docstring「已知不覆盖」）。`files_read.py` 的六个 async 路由调用的是
`canvas/files_read_service.py` 里的同步助手（体内 `os.scandir` / `os.stat` /
`Path.read_bytes`），机器闸对这条形态恒报 clean——修没修、退没退，闸都看不见。

本文件用两种判据把「六处调用必须 `await asyncio.to_thread(...)`」钉成可回归的
回归格：

1. **线程归属**：事件循环线程 id 由测试中间件记录，助手执行线程 id 由 monkeypatch
   的包装器记录；两者**必须不相交**。
2. **事件循环 ticker/barrier**：把助手换成同步 `sleep(0.06)` 的假件，在事件循环上
   起 ticker，断言这段 await 期间 `ticks >= 3`——loop 有机会反复跑，证明它没被
   同步阻塞。红侧（直调）loop 被占满 60ms，ticker 只 0~1 拍。

## 红的样子

把任意一处 `await asyncio.to_thread(helper, ...)` 退回 `helper(...)`：
- 线程归属格：包装器在事件循环线程执行，`isdisjoint` 当场红；
- ticker 格：假件 `sleep(0.06)` 期间 ticker 跑不动，`ticks < 3` 当场红。
两族都按 param id 点名是哪一格（files_list / scan_media / …）。

## 边界

- 只测**线程归属与 loop 回应性**，不重测返回值/状态码语义（后者由
  `test_files_read_routes.py` 与 `test_files_read_service.py` 钉）。
- 不覆盖 `mention-search` 等其它阻塞类；本文件只守这六格。
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import Request, Response
from fastapi.testclient import TestClient

from canvas.vault_store import VaultStore
from server.app import create_app
from server.routers import files_read as files_read_router_module

PNG_BYTES = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
    "890000000a49444154789c6360000002000100ffff03000006000557bfabd400"
    "00000049454e44ae426082"
)

WORKSPACE_PLACEHOLDER = "__WORKSPACE__"

# ticker/barrier 的判定口径：假助手同步睡 60ms；loop 在这段时间里至少要有 3 拍。
# 3 是低门槛而非性能指标——绿侧是成千上万拍，红侧直调只有 0~1 拍，余量足够。
FAKE_HELPER_SLEEP_SECONDS = 0.06
MIN_TICKS_WHILE_AWAITING_HELPER = 3

# 假助手的合法返回形状（六条路由各要一种；只判线程/loop，不判业务值）。
FAKE_HELPER_RESULTS: dict[str, Any] = {
    "list_files": {"files": [], "folders": []},
    "scan_media_files": [],
    "summarize_workspace_media_files": {
        "counts": {"image": 0, "video": 0, "audio": 0, "text": 0}
    },
    "check_conflicts": {"ok": True, "conflicts": []},
    "list_dirs": {"ok": True, "dirs": []},
    "read_content": "fake content",
}

# (helper 名, 期望状态码, HTTP 方法, 路径, 查询参数, JSON 体, param id)
CASES = [
    pytest.param(
        "list_files", 200, "get", "/api/files", {}, None, id="files_list"
    ),
    pytest.param(
        "scan_media_files",
        200,
        "get",
        "/api/files/scan-media",
        {"dir": WORKSPACE_PLACEHOLDER},
        None,
        id="scan_media",
    ),
    pytest.param(
        "summarize_workspace_media_files",
        200,
        "get",
        "/api/files/workspace-summary",
        {"dir": WORKSPACE_PLACEHOLDER},
        None,
        id="workspace_summary",
    ),
    pytest.param(
        "check_conflicts",
        201,
        "post",
        "/api/files/check-conflicts",
        {},
        {"items": [{"name": "top.png"}]},
        id="check_conflicts_route",
    ),
    pytest.param(
        "list_dirs", 200, "get", "/api/files/dirs", {}, None, id="files_dirs"
    ),
    pytest.param(
        "read_content",
        200,
        "get",
        "/api/files/content",
        {"path": "note.md"},
        None,
        id="file_content",
    ),
]


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """最小工作区：够六条路由各走一次成功路径。

    Why 先 `VaultStore.open(...).close()`：与 `test_files_read_routes.py` 同一理由——
    `create_app` 的前段闸要求工作区已经开过库，否则 `canvas.json = {}` 会被判成
    历史画布而拒启。本测试测线程归属，不是测闸。
    """
    ws = tmp_path / "workspace"
    ws.mkdir()
    VaultStore.open(ws).close()
    (ws / "canvas.json").write_text("{}", encoding="utf-8")
    (ws / "top.png").write_bytes(PNG_BYTES)
    (ws / "note.md").write_text("你好 world", encoding="utf-8")
    (ws / "folder").mkdir()
    (ws / "folder" / "inner.jpg").write_bytes(PNG_BYTES)
    return ws


def _resolve_params(params: dict[str, str], workspace: Path) -> dict[str, str]:
    return {
        key: str(workspace) if value == WORKSPACE_PLACEHOLDER else value
        for key, value in params.items()
    }


def _issue_request(
    client: TestClient,
    method: str,
    path: str,
    params: dict[str, str],
    json_body: Any,
) -> httpx.Response:
    if method == "get":
        return client.get(path, params=params)
    return client.post(path, json=json_body)


@pytest.mark.parametrize(
    "helper_name,expected_status,method,path,params,json_body", CASES
)
def test_helper_runs_in_worker_thread(
    helper_name: str,
    expected_status: int,
    method: str,
    path: str,
    params: dict[str, str],
    json_body: Any,
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loop_thread_ids: set[int] = set()
    helper_thread_ids: list[int] = []

    app = create_app(workspace / "canvas.json")

    @app.middleware("http")
    async def record_loop_thread(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        # Why 用中间件：中间件体与路由同跑在事件循环线程，这是「loop 线程」的唯一
        # 可信取样点；不能拿 pytest 主线程 id 代替（TestClient 的 loop 在 portal 线程）。
        loop_thread_ids.add(threading.get_ident())
        return await call_next(request)

    real_helper = getattr(files_read_router_module, helper_name)

    def recording_helper(*args: Any, **kwargs: Any) -> Any:
        helper_thread_ids.append(threading.get_ident())
        return real_helper(*args, **kwargs)

    # 路由模块在 import 时按名字绑定了助手；只换路由模块命名空间里的引用，
    # 不动 service 本体，也不影响其它测试（monkeypatch 自动恢复）。
    monkeypatch.setattr(files_read_router_module, helper_name, recording_helper)

    resolved_params = _resolve_params(params, workspace)
    with TestClient(app, raise_server_exceptions=False) as client:
        response = _issue_request(client, method, path, resolved_params, json_body)

    assert response.status_code == expected_status, response.text
    assert loop_thread_ids, "中间件没被调用，loop 线程 id 采样失败"
    assert helper_thread_ids, f"{helper_name} 一次都没被调用，路线可能没走到"
    assert set(helper_thread_ids).isdisjoint(loop_thread_ids), (
        f"{helper_name} 跑在事件循环线程 {loop_thread_ids} 里——"
        "调用点没有 await asyncio.to_thread 承载"
    )


@pytest.mark.parametrize(
    "helper_name,expected_status,method,path,params,json_body", CASES
)
def test_event_loop_ticks_while_helper_awaits(
    helper_name: str,
    expected_status: int,
    method: str,
    path: str,
    params: dict[str, str],
    json_body: Any,
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ticker/barrier：假助手同步睡 60ms，loop 在这段 await 期间必须至少跑 3 拍。"""
    tick_counts: list[int] = []
    fake_helper_calls: list[str] = []
    # Why 用两个 Event 圈定「助手执行中」窗口：ticker 从请求一开始就跑，若只数
    # 全程 tick，直调产品也能在进入阻塞前先攒够 3 拍（跑出来 6 个 ticker 用例全假绿）。
    # 只数 helper_started 且 !helper_finished 的拍子，才是真正的 await 窗口。
    helper_started = threading.Event()
    helper_finished = threading.Event()

    app = create_app(workspace / "canvas.json")

    @app.middleware("http")
    async def run_event_loop_ticker(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        ticks = 0
        stop_ticker = asyncio.Event()

        async def tick() -> None:
            nonlocal ticks
            # Why 用 sleep(0) 而不是固定毫秒间隔：本测试只判「await 期间 loop 有没有
            # 机会跑」，固定间隔会撞 Windows 定时器粒度（约 15.6ms），60ms 窗口里
            # 可能凑不够 3 拍而假红；yield 一次算一拍，绿侧余量足够大。
            while not stop_ticker.is_set():
                if helper_started.is_set() and not helper_finished.is_set():
                    ticks += 1
                await asyncio.sleep(0)

        ticker = asyncio.create_task(tick())
        try:
            response = await call_next(request)
        finally:
            stop_ticker.set()
            await ticker
            tick_counts.append(ticks)
        return response

    def fake_helper(*args: Any, **kwargs: Any) -> Any:
        fake_helper_calls.append(helper_name)
        helper_started.set()
        try:
            time.sleep(FAKE_HELPER_SLEEP_SECONDS)
        finally:
            helper_finished.set()
        return FAKE_HELPER_RESULTS[helper_name]

    monkeypatch.setattr(files_read_router_module, helper_name, fake_helper)

    resolved_params = _resolve_params(params, workspace)
    with TestClient(app, raise_server_exceptions=False) as client:
        response = _issue_request(client, method, path, resolved_params, json_body)

    assert response.status_code == expected_status, response.text
    assert fake_helper_calls == [helper_name], (
        f"{helper_name} 假助手调用次数不对：{fake_helper_calls}"
    )
    assert tick_counts, "ticker 没跑，loop 观测失败"
    assert tick_counts[0] >= MIN_TICKS_WHILE_AWAITING_HELPER, (
        f"{helper_name} 的假助手 sleep({FAKE_HELPER_SLEEP_SECONDS}s) 期间事件循环"
        f"只 tick 了 {tick_counts[0]} 次（要求 >= {MIN_TICKS_WHILE_AWAITING_HELPER}）"
        "——调用点在 loop 线程上同步阻塞"
    )
