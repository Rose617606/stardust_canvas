"""★ memory 五条路由的线程行为判据（A-4 聚合项）。

## 这个文件为什么存在

memory 五条路由的服务函数经 `asyncio.to_thread` 下放 worker 线程：`_memory_write` / `_memory_delete`
的写路径要逐文件列举目录（`_list_memory_files` 逐个读文件）+ `_rebuild_memory_index`
（重建索引=再列一遍+写文件），`_memory_list` / `_memory_search` 也全量列举目录——
这些都必须在事件循环之外跑。工作区 memory 多时，一次 list 就是全站卡顿。

## 判据

与 `test_project_archive_threading.py` 同一套判据：monkeypatch 服务函数记录
执行线程，pytest-asyncio 循环线程 == 当前线程，`!=` 才算离开了循环。

路由函数直接 await（不走 TestClient）：`request` 用 SimpleNamespace 顶（五条
只读 `request.app.state` / `request.query_params` / `request.json()`）。
"""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace
from typing import Any

from starlette.requests import Request

from server.routers import memory


def _fake_app() -> Any:
    return SimpleNamespace(state=SimpleNamespace(canvas_service=None))


def _make_request(
    app: Any, payload: dict[str, Any] | None = None, query: str = ""
) -> Request:
    async def receive() -> dict[str, Any]:
        raw = json.dumps(payload or {}).encode("utf-8")
        return {"type": "http.request", "body": raw, "more_body": False}

    return Request(
        {"type": "http", "app": app, "query_string": query.encode("utf-8")}, receive
    )


class _Recorder:
    def __init__(self, returns: Any) -> None:
        self._returns = returns
        self.thread_id: int | None = None

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self.thread_id = threading.get_ident()
        return self._returns


def _patch(monkeypatch: Any, name: str, returns: Any) -> _Recorder:
    recorder = _Recorder(returns)
    monkeypatch.setattr(memory, name, recorder)
    return recorder


def _assert_off_loop(recorder: _Recorder, label: str) -> None:
    assert recorder.thread_id is not None, f"{label} 没被调到"
    assert recorder.thread_id != threading.get_ident(), (
        f"{label} 直跑在事件循环线程上（A-4 回归）"
    )


async def test_list_服务跑在worker线程(monkeypatch: Any) -> None:
    recorder = _patch(monkeypatch, "_memory_list", [])
    await memory.list_memories(_make_request(_fake_app(), query="scope=user"))
    _assert_off_loop(recorder, "_memory_list")


async def test_search_服务跑在worker线程(monkeypatch: Any) -> None:
    recorder = _patch(monkeypatch, "_memory_search", [])
    request = _make_request(_fake_app(), query="q=x&scope=user")
    await memory.search_memories(request)
    _assert_off_loop(recorder, "_memory_search")


async def test_read_服务跑在worker线程(monkeypatch: Any) -> None:
    recorder = _patch(monkeypatch, "_memory_read", {"frontmatter": {}, "body": "", "path": "p"})
    await memory.read_memory(_make_request(_fake_app()), "user", "note-a")
    _assert_off_loop(recorder, "_memory_read")


async def test_write_服务跑在worker线程(monkeypatch: Any) -> None:
    recorder = _patch(monkeypatch, "_memory_write", {"path": "p", "created": True})
    await memory.write_memory(
        _make_request(
            _fake_app(),
            {
                "scope": "user",
                "name": "note-a",
                "type": memory.MEMORY_TYPES[0],
                "description": "d",
                "body": "b",
            },
        )
    )
    _assert_off_loop(recorder, "_memory_write")


async def test_delete_服务跑在worker线程(monkeypatch: Any) -> None:
    recorder = _patch(monkeypatch, "_memory_delete", {"deleted": False})
    await memory.delete_memory(_make_request(_fake_app()), "user", "note-a")
    _assert_off_loop(recorder, "_memory_delete")
