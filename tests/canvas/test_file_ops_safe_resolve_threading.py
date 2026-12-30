"""★ file_ops 的 `_safe_resolve` 线程归属回归网（阻塞读盘不许占事件循环）。

## 为什么有这一份

`file_ops._safe_resolve` 体内经 `server.routers.media_files.safe_resolve` 做
`realpath`（读盘）。在 async 体内直调它会占住事件循环；机器闸
`异步阻塞 I/O 检查脚本` **不追跨文件助手**，抓不到这类调用。所有站点
都经 `asyncio.to_thread` 承载，本文件把"线程归属"钉成可回归判据：

- **运行时判据**：假 `_safe_resolve` 记录执行线程；每个站点都必须落在
  **事件循环线程之外**（`threading.get_ident() != 事件循环线程 id`）。
  与 `test_file_ops_threading.py` 同一判据——直跑在循环线程上即红。
- **静态判据**：模块里 `_safe_resolve` 的**每一个** `ast.Name` 引用都必须是
  `asyncio.to_thread(...)` 的实参，且总数仍为 12——新增直调会立刻红。

## 覆盖的 12 处（符号坐标；行号只作附注）

`mkdir_op` / `rename_op` / `fork_rename_op` / `move_op`×2 / `copy_op`×2 /
`delete_op`×2（缓冲支 + else 支）/ `duplicate_op` / `write_content_op`×2
（入口 + unique 撞名重试）。

## 边界（照实说）

运行时判据用的是"执行线程 ≠ 循环线程"；`asyncio.to_thread` 之外的线程承载
（若将来换等价实现）同样算过——这正是需求口径。静态判据更严：只认
`to_thread` 实参这一种形状；若将来改成封装的 async 助手，需要同步改本文件。
"""

from __future__ import annotations

import ast
import asyncio
import os
import pathlib
import threading
from types import SimpleNamespace
from typing import Any

import pytest

from canvas import file_ops


# ── 判据与替身 ──────────────────────────────────────────────────────


def _record_safe_resolve(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, int]]:
    """把 `_safe_resolve` 换成"记录线程 + 转调真身"的版本。"""
    records: list[tuple[str, int]] = []
    original = file_ops._safe_resolve

    def recording(workspace_dir: pathlib.Path, rel: str) -> pathlib.Path:
        records.append((rel, threading.get_ident()))
        return original(workspace_dir, rel)

    monkeypatch.setattr(file_ops, "_safe_resolve", recording)
    return records


def _assert_all_off_loop(
    records: list[tuple[str, int]], expected_rels: list[str]
) -> None:
    """每条记录都必须是 worker 线程；顺带钉住调用次序（边界证据）。"""
    loop_thread = threading.get_ident()
    assert [rel for rel, _ in records] == expected_rels, (
        f"`_safe_resolve` 调用次序/次数不符：{records!r}"
    )
    on_loop = [rel for rel, ident in records if ident == loop_thread]
    assert not on_loop, (
        "`_safe_resolve`（realpath 读盘）直跑在事件循环线程上（P2 回归）："
        f"{on_loop!r}"
    )


class _RecordingStack:
    """逆操作栈替身：只记 push，不落盘。"""

    def __init__(self) -> None:
        self.pushes: list[Any] = []

    def push(self, workspace_root: str, op: Any) -> None:
        self.pushes.append(op)


class _EnrolledOutcome:
    kind = "enrolled"
    record = {"id": "asset-1"}


class _FakeVault:
    """file_ops 写口碰到的最小 Vault 面。"""

    def __init__(self, root: pathlib.Path) -> None:
        self.workspace_dir = root
        self._by_path: dict[str, dict[str, Any]] = {}
        self._by_id: dict[str, dict[str, Any]] = {}

    def add_row(self, row: dict[str, Any]) -> None:
        self._by_path[row["path"]] = row
        self._by_id[row["id"]] = row

    def get_by_path(self, rel_path: str) -> dict[str, Any] | None:
        return self._by_path.get(rel_path)

    def get(self, asset_id: str) -> dict[str, Any] | None:
        return self._by_id.get(asset_id)

    def enroll_asset(self, abs_path: str, metadata: Any = None) -> _EnrolledOutcome:
        return _EnrolledOutcome()

    def unique_path(self, name: str) -> str:
        return f"forked-{name}"

    def _new_asset_id(self) -> str:
        return "asset-forked"

    def _now(self) -> int:
        return 0

    def insert_row_and_persist(self, row: dict[str, Any]) -> bool:
        self.add_row(row)
        return True


class _FakeTrashBuffer:
    """`bufferDelete` 的最小替身：把文件移进 `.stardust/trash/<entry>/`。"""

    def __init__(self, root: pathlib.Path) -> None:
        self.root = root
        self.calls: list[str] = []

    async def buffer_delete(self, workspace_root: str, target: str) -> str:
        path = pathlib.Path(target)
        self.calls.append(path.name)
        entry = self.root / ".stardust" / "trash" / f"entry-{len(self.calls)}"
        entry.mkdir(parents=True, exist_ok=True)
        os.replace(path, entry / path.name)
        (entry / ".stardust-meta.json").write_text("{}", encoding="utf-8")
        return entry.name


def _row(name: str, *, asset_id: str = "asset-1") -> dict[str, Any]:
    return {
        "id": asset_id,
        "path": name,
        "type": "file",
        "name": name,
        "time": 0,
        "fileSize": 1,
        "quick_hash": "h",
        "metadata": {},
    }


# ── 12 个站点的运行时线程归属 ────────────────────────────────────────


async def test_mkdir_op_safe_resolve_在worker线程(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records = _record_safe_resolve(monkeypatch)
    await file_ops.mkdir_op(tmp_path, "made")
    _assert_all_off_loop(records, ["made"])


async def test_rename_op_safe_resolve_在worker线程(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records = _record_safe_resolve(monkeypatch)
    monkeypatch.setattr(file_ops, "operation_stack", _RecordingStack())
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    service = SimpleNamespace(workspace_dir=tmp_path, vault=_FakeVault(tmp_path))
    await file_ops.rename_op(service, "a.txt", "b.txt")
    _assert_all_off_loop(records, ["a.txt"])


async def test_fork_rename_op_safe_resolve_在worker线程(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records = _record_safe_resolve(monkeypatch)
    vault = _FakeVault(tmp_path)
    vault.add_row(_row("source.txt"))
    (tmp_path / "source.txt").write_text("x", encoding="utf-8")
    await file_ops.fork_rename_op(vault, tmp_path, "source.txt", "forked.txt")
    _assert_all_off_loop(records, ["source.txt"])


async def test_move_op_safe_resolve_两处都在worker线程(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records = _record_safe_resolve(monkeypatch)
    monkeypatch.setattr(file_ops, "operation_stack", _RecordingStack())
    (tmp_path / "target").mkdir()
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    await file_ops.move_op(tmp_path, ["a.txt"], "target")
    _assert_all_off_loop(records, ["target", "a.txt"])


async def test_copy_op_safe_resolve_两处都在worker线程(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records = _record_safe_resolve(monkeypatch)
    (tmp_path / "target").mkdir()
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    await file_ops.copy_op(tmp_path, ["a.txt"], "target")
    _assert_all_off_loop(records, ["target", "a.txt"])


async def test_delete_op_缓冲支_safe_resolve_在worker线程(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records = _record_safe_resolve(monkeypatch)
    monkeypatch.setattr(file_ops, "trash_buffer", _FakeTrashBuffer(tmp_path))
    monkeypatch.setattr(file_ops, "operation_stack", _RecordingStack())
    monkeypatch.setattr(file_ops, "_with_unlink_guard", lambda rel, action: None)
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    await file_ops.delete_op(_FakeVault(tmp_path), tmp_path, ["a.txt"])
    _assert_all_off_loop(records, ["a.txt"])


async def test_delete_op_else支_safe_resolve_在worker线程(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records = _record_safe_resolve(monkeypatch)
    monkeypatch.setattr(file_ops, "trash_buffer", None)
    monkeypatch.setattr(file_ops, "operation_stack", None)
    monkeypatch.setattr(file_ops, "_delete_row_by_api", lambda vault, rel: True)
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    await file_ops.delete_op(_FakeVault(tmp_path), tmp_path, ["a.txt"])
    _assert_all_off_loop(records, ["a.txt"])


async def test_duplicate_op_safe_resolve_在worker线程(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records = _record_safe_resolve(monkeypatch)
    monkeypatch.setattr(file_ops, "operation_stack", _RecordingStack())
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    await file_ops.duplicate_op(_FakeVault(tmp_path), tmp_path, ["a.txt"])
    _assert_all_off_loop(records, ["a.txt"])


async def test_write_content_op_safe_resolve_入口与重试都在worker线程(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records = _record_safe_resolve(monkeypatch)
    vault = _FakeVault(tmp_path)
    # 非 unique：入口一次；unique 撞名：入口一次 + 换名后重试一次。
    await file_ops.write_content_op(vault, tmp_path, "w.bin", "hello", False)
    await file_ops.write_content_op(vault, tmp_path, "w.bin", "hello", True)
    _assert_all_off_loop(records, ["w.bin", "w.bin", "w 2.bin"])


# ── 静态判据：新增直调即红 ──────────────────────────────────────────


def test_源码里_safe_resolve_只作为_to_thread_实参出现() -> None:
    source = pathlib.Path(file_ops.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)

    direct_calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "_safe_resolve"
    ]
    assert direct_calls == [], (
        "发现 `_safe_resolve(...)` 直调（async 体里会卡事件循环）："
        f"行 {[node.lineno for node in direct_calls]}"
    )

    parents = {
        child: parent
        for parent in ast.walk(tree)
        for child in ast.iter_child_nodes(parent)
    }
    name_nodes = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Name) and node.id == "_safe_resolve"
    ]
    assert len(name_nodes) == 12, (
        f"`_safe_resolve` 的 to_thread 引用数应为 12（P2 收口时点），实际 {len(name_nodes)}"
    )
    for node in name_nodes:
        holder = parents.get(node)
        assert (
            isinstance(holder, ast.Call)
            and isinstance(holder.func, ast.Attribute)
            and holder.func.attr == "to_thread"
            and node in holder.args
        ), f"第 {node.lineno} 行的 `_safe_resolve` 引用不在 asyncio.to_thread 实参里"
