"""★ 归档族七条路由的**线程要求**（A-1/A-4 聚合项）。

## 这个文件为什么存在

归档七条路由的**服务层调用全是同步重活**，**改造前**全部直跑在事件循环上：

| 路由 | 服务调用 | 重活是什么 |
|---|---|---|
| prepare-export | `vault_archive.snapshot_vault` | **持 vault 全局写锁**跑 `VACUUM INTO`（整库拷贝） |
| export | `export_opencode_data` | 会话存储读 |
| asset-hashes | `list_all_vault_rows_for_workspace` | vault 全表扫 |
| import | `import_opencode_data` | 逐条 INSERT |
| rewrite-vault-paths | `rewrite_vault_paths` | 第二条 sqlite 连接逐条 UPDATE |
| export-zip | `archive_bundler.export_project_to_zip` | 全工作区 zip 压缩（自创面） |
| import-zip | `archive_bundler.import_project_from_zip` | zip 两趟解包 |

阻塞期**一切请求（浏览器+agent）全部无响应**，时长随库/工作区大小线性。

## 判据为什么长这样

测试**直接 await 路由函数**（pytest-asyncio 的循环=当前测试线程=事件循环线程），
monkeypatch 的服务假件记录**执行线程 id**：

- 直跑（修复前）→ 执行线程 == 当前线程 → 红；
- `asyncio.to_thread`（修复后）→ 执行线程 != 当前线程 → 绿。

不走 TestClient 的原因：它的 portal 循环线程与 to_thread worker 线程都不是测试
主线程，「不等于主线程」分不出两种情形，判据失效。

请求体用手搓 `receive` 喂（`request.stream()` 从那里读），`request.app.state`
用 SimpleNamespace 顶——只借路由的形状，不借真 app。
"""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace
from typing import Any

import pytest
from starlette.requests import Request

from canvas import archive_bundler, vault_archive
from server.routers import project_archive


def _fake_app() -> Any:
    return SimpleNamespace(state=SimpleNamespace(canvas_service=object()))


def _make_request(app: Any, payload: dict[str, Any]) -> Request:
    raw = json.dumps(payload).encode("utf-8")

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": raw, "more_body": False}

    return Request({"type": "http", "app": app}, receive)


class _ThreadRecording:
    """记录自己在哪个线程被调，回预置值。"""

    def __init__(self, returns: Any) -> None:
        self._returns = returns
        self.thread_id: int | None = None

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self.thread_id = threading.get_ident()
        return self._returns


def _route_call(scene_call: Any) -> int | None:
    """跑一遍路由，返回服务被执行的线程 id。"""
    import asyncio

    return asyncio.run(scene_call)


# ── 七条路由逐一钉：服务调用必须离开事件循环线程 ─────────────────────


async def test_prepare_export_服务跑在worker线程(tmp_path: Any) -> None:
    fake = _ThreadRecording({"sizeBytes": 1})
    original = vault_archive.snapshot_vault
    vault_archive.snapshot_vault = fake  # type: ignore[method-assign]
    try:
        request = _make_request(_fake_app(), {"dir": str(tmp_path)})
        await project_archive.prepare_export_route(request)
    finally:
        vault_archive.snapshot_vault = original  # type: ignore[method-assign]
    assert fake.thread_id is not None, "服务假件没被调到"
    assert fake.thread_id != threading.get_ident(), (
        "snapshot_vault（持锁 VACUUM INTO）直跑在事件循环线程上（A-1 回归）"
    )


async def test_export_服务跑在worker线程(tmp_path: Any) -> None:
    fake = _ThreadRecording(None)
    original = vault_archive.export_opencode_data
    vault_archive.export_opencode_data = fake  # type: ignore[method-assign]
    try:
        request = _make_request(_fake_app(), {"dir": str(tmp_path)})
        await project_archive.export_route(request)
    finally:
        vault_archive.export_opencode_data = original  # type: ignore[method-assign]
    assert fake.thread_id is not None, "服务假件没被调到"
    assert fake.thread_id != threading.get_ident(), (
        "export_opencode_data 直跑在事件循环线程上（A-1 回归）"
    )


async def test_asset_hashes_服务跑在worker线程(tmp_path: Any) -> None:
    fake = _ThreadRecording([])
    original = vault_archive.list_all_vault_rows_for_workspace
    vault_archive.list_all_vault_rows_for_workspace = fake  # type: ignore[method-assign]
    try:
        request = _make_request(_fake_app(), {"dir": str(tmp_path)})
        await project_archive.asset_hashes_route(request)
    finally:
        vault_archive.list_all_vault_rows_for_workspace = original  # type: ignore[method-assign]
    assert fake.thread_id is not None, "服务假件没被调到"
    assert fake.thread_id != threading.get_ident(), (
        "list_all_vault_rows_for_workspace 直跑在事件循环线程上（A-1 回归）"
    )


async def test_import_服务跑在worker线程(tmp_path: Any) -> None:
    fake = _ThreadRecording({"counts": {}})
    original = vault_archive.import_opencode_data
    vault_archive.import_opencode_data = fake  # type: ignore[method-assign]
    try:
        request = _make_request(
            _fake_app(),
            {"payload": {"k": "v"}, "oldDir": str(tmp_path / "old"), "newDir": str(tmp_path / "new")},
        )
        await project_archive.import_route(request)
    finally:
        vault_archive.import_opencode_data = original  # type: ignore[method-assign]
    assert fake.thread_id is not None, "服务假件没被调到"
    assert fake.thread_id != threading.get_ident(), (
        "import_opencode_data（逐条 INSERT）直跑在事件循环线程上（A-1 回归）"
    )


async def test_rewrite_vault_paths_服务跑在worker线程(tmp_path: Any) -> None:
    fake = _ThreadRecording({"rewritten": 1})
    original = vault_archive.rewrite_vault_paths
    vault_archive.rewrite_vault_paths = fake  # type: ignore[method-assign]
    try:
        request = _make_request(
            _fake_app(), {"vaultDbPath": str(tmp_path / "index.sqlite"), "renames": []}
        )
        await project_archive.rewrite_vault_paths_route(request)
    finally:
        vault_archive.rewrite_vault_paths = original  # type: ignore[method-assign]
    assert fake.thread_id is not None, "服务假件没被调到"
    assert fake.thread_id != threading.get_ident(), (
        "rewrite_vault_paths（第二条连接逐条 UPDATE）直跑在事件循环线程上（A-1 回归）"
    )


async def test_export_zip_服务跑在worker线程(tmp_path: Any) -> None:
    fake = _ThreadRecording({"filePath": "x", "size": 1})
    original = archive_bundler.export_project_to_zip
    archive_bundler.export_project_to_zip = fake  # type: ignore[method-assign]
    try:
        request = _make_request(_fake_app(), {})
        await project_archive.export_zip_route(request)
    finally:
        archive_bundler.export_project_to_zip = original  # type: ignore[method-assign]
    assert fake.thread_id is not None, "服务假件没被调到"
    assert fake.thread_id != threading.get_ident(), (
        "export_project_to_zip（全工作区压缩）直跑在事件循环线程上（A-1 回归）"
    )


async def test_import_zip_服务跑在worker线程(tmp_path: Any) -> None:
    fake = _ThreadRecording({"targetDir": str(tmp_path / "out")})
    original = archive_bundler.import_project_from_zip
    archive_bundler.import_project_from_zip = fake  # type: ignore[method-assign]
    try:
        request = _make_request(
            _fake_app(), {"zipPath": str(tmp_path / "a.zip"), "destDir": str(tmp_path / "out")}
        )
        await project_archive.import_zip_route(request)
    finally:
        archive_bundler.import_project_from_zip = original  # type: ignore[method-assign]
    assert fake.thread_id is not None, "服务假件没被调到"
    assert fake.thread_id != threading.get_ident(), (
        "import_project_from_zip（两趟解包）直跑在事件循环线程上（A-1 回归）"
    )
