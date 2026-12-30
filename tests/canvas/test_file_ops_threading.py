"""★ file_ops 两个写口的线程边界（A-4）。

## 这个文件为什么存在

`write_content_op` 的写文件那半把阻塞调用交给了 to_thread（`src/canvas/file_ops.py` 的 `write_content_op`），
但**入册那半漏了**：`vault.get_by_path`（同步 SELECT）与 `vault.enroll_asset`
（**长临界区**：最多 4MB `_quick_hash` + 撞名重试睡眠至 2×100ms，全程握 vault
全局写锁）直跑在事件循环线程上——enroll 大文件时整站请求停摆以百毫秒计。
同模块两口径，正是「规则存在、漏网无闸」的样本（A-4 聚合项代表格）。

`delete_op` 的 `_delete_row_by_api`（vault 写事务）同样直跑在事件循环线程上。

## 判据

与 `test_project_archive_threading.py` 同一判据：假 vault 记录执行线程，
pytest-asyncio 循环线程 == 当前线程，`执行线程 != 当前线程` 才算离开了循环。
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest

from canvas import file_ops


@pytest.fixture(autouse=True)
def _force_permanent_delete_branch(monkeypatch: pytest.MonkeyPatch) -> None:
    """`delete_op` 的线程断言打在 **else 支**（`_delete_row_by_api` 那一跳）。

    生产恒走缓冲支（两单例都在）——缓冲支不跳 vault 写事务，那条线程边界由
    `buffer_delete`／`soft_delete` 各自承担。这里摘掉单例，让 else 支可测，保住 A-4 断言。
    """
    monkeypatch.setattr(file_ops, "trash_buffer", None)
    monkeypatch.setattr(file_ops, "operation_stack", None)


class _EnrolledOutcome:
    """与真 outcome 形状对齐（`src/canvas/file_ops.py` 的 `duplicate_op` 只读 kind 与 record["id"]）。"""

    kind = "enrolled"
    record = {"id": "asset-1"}


class _ThreadRecordingVault:
    """真 Vault 的最小替身：只实现两个 op 碰到的口，各记一笔线程。"""

    def __init__(self, existing: dict[str, Any] | None = None) -> None:
        self._existing = existing
        self.threads: dict[str, int] = {}

    def get_by_path(self, rel_path: str) -> Any:
        self.threads["get_by_path"] = threading.get_ident()
        return self._existing

    def enroll_asset(self, abs_path: str) -> Any:
        self.threads["enroll_asset"] = threading.get_ident()
        return _EnrolledOutcome()


async def test_write_content_入册两口跑在worker线程(tmp_path: Path) -> None:
    vault = _ThreadRecordingVault()

    await file_ops.write_content_op(vault, tmp_path, "notes/a.md", "内容", False)

    assert "get_by_path" in vault.threads, "get_by_path 没被调到"
    assert "enroll_asset" in vault.threads, "enroll_asset 没被调到"
    main = threading.get_ident()
    assert vault.threads["get_by_path"] != main, (
        "vault.get_by_path（同步 SELECT）直跑在事件循环线程上（A-4 回归）"
    )
    assert vault.threads["enroll_asset"] != main, (
        "vault.enroll_asset（长临界区：哈希+重试睡眠+全局写锁）直跑在事件循环线程上（A-4 回归）"
    )


async def test_write_content_内部路径跳过入册_不触vault(tmp_path: Path) -> None:
    """.stardust/ 内部路径不走入册（`src/canvas/file_ops.py` 的 `write_content_op`）——本测试顺带钉这个分流。"""
    vault = _ThreadRecordingVault()

    await file_ops.write_content_op(vault, tmp_path, ".stardust/texts/x.md", "内容", False)

    assert vault.threads == {}, ".stardust 内部路径不该问 vault"


async def test_delete_op_清行跑在worker线程(tmp_path: Path, monkeypatch: Any) -> None:
    """`src/canvas/file_ops.py` 的 `_delete_row_by_api` 是 vault 写事务，delete_op 用它清行。"""
    seen: dict[str, int] = {}

    def _fake_delete(vault: Any, rel: str) -> dict[str, Any]:
        seen["thread"] = threading.get_ident()
        return {"ok": True}

    monkeypatch.setattr(file_ops, "_delete_row_by_api", _fake_delete)
    target = tmp_path / "a.txt"
    target.write_text("x", encoding="utf-8")

    await file_ops.delete_op(_ThreadRecordingVault(), tmp_path, ["a.txt"])

    assert seen.get("thread") is not None, "_delete_row_by_api 没被调到"
    assert seen["thread"] != threading.get_ident(), (
        "_delete_row_by_api（vault 写事务）直跑在事件循环线程上（A-4 回归）"
    )
