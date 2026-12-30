"""★ P-172 lane：undo.py 的阻塞 I/O 线程归属（红先行，产品未修）。

## 为什么有这一份

《未闭合清单》P-172 已列：`TrashBuffer.buffer_delete` 的 `Path.mkdir` /
`os.replace` / `Path.write_text`（meta）、`restore` 的 `os.replace` ＋ `shutil.rmtree`、
`promote` / `scan_residuals` 的 `shutil.rmtree`、`_delete_asset_by_api` 的
`file_ops._vault_delete_by_path`（同步 SQLite 写）都直跑在**唯一的事件循环线程**上。
机器闸只抓到 buffer_delete 那 4 行（基线里就是它们）；其余几格跨对象/跨名字，闸不追。

## 判据（与 W1–W3 同一套判据）

- **ident**：在**标准库/现成缝**（`os.replace` / `shutil.rmtree` / 模块级 `Path`
  工厂 / `file_ops._vault_delete_by_path`）上记录执行线程，与事件循环线程比。
  ★ 不断言产品侧新助手名——开发线把几格合并进一次 `to_thread` 也不影响判据。
- **ticker/barrier**：把 `os.replace` 换成 sleep 0.06 的假件，loop 上开 ticker；
  窗口由假件自己开关（进入即开、返回即关），`ticks >= 3` 才算 `await` 真的让出了循环。

## 覆盖（A6/A7 ＋ B1–B4）

| 项 | 入口 | 被观察的同步调用 |
|---|---|---|
| A6/A7 | `buffer_delete` | `Path.mkdir` ＋ `os.replace` ＋ `Path.write_text`（meta） |
| B1 | `restore` | `os.replace` ＋ `shutil.rmtree`（合并成一次 to_thread 的产品目标） |
| B2 | `promote` | `shutil.rmtree(entry_dir)` |
| B3 | `scan_residuals` | `shutil.rmtree(entry_dir)` |
| B4 | `_delete_asset_by_api` | `file_ops._vault_delete_by_path`（同步 SQLite 写） |

## 边界（照实说）

判据是"执行线程 ≠ 循环线程"；`asyncio.to_thread` 之外的等价线程承载同样算过
（需求口径如此）。B1 的两个动作若被拆成两次 `to_thread` 也合法——只要都不在循环上。
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from canvas import file_ops, undo
from canvas.undo import META_JSON_NAME, TrashBuffer

_TICKER_INTERVAL_SECONDS = 0.01
_SLOW_CALL_SECONDS = 0.06
_MIN_TICKS_DURING_AWAIT = 3


# ── 判据与替身 ──────────────────────────────────────────────────────


def _assert_all_off_loop(records: list[int] | None, label: str) -> None:
    assert records, f"{label} 没被调用——哨兵无牙，这一格不能算过"
    loop_thread_id = threading.get_ident()
    on_loop = [thread_id for thread_id in records if thread_id == loop_thread_id]
    assert not on_loop, (
        f"{label} 仍在事件循环线程上执行：calls={records} loop={loop_thread_id}"
    )


class _RecordingTrash:
    """`trash_item` 的最小替身：只记调用，不碰系统回收站。"""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def trash_item(self, abs_path: str) -> None:
        self.calls.append(abs_path)


class _RecordingPath:
    """模块级 `undo.Path` 的替身：只记录被观察的两个方法，其余转调真身。"""

    def __init__(self, value: Any) -> None:
        self._inner = Path(value)

    def mkdir(self, *args: Any, **kwargs: Any) -> None:
        _BUFFER_RECORDS.setdefault("mkdir", []).append(threading.get_ident())
        self._inner.mkdir(*args, **kwargs)

    def write_text(self, *args: Any, **kwargs: Any) -> int:
        _BUFFER_RECORDS.setdefault("write_text", []).append(threading.get_ident())
        return self._inner.write_text(*args, **kwargs)


# 只在 buffer_delete 的 ident 用例里用；模块级便于替身类访问。
_BUFFER_RECORDS: dict[str, list[int]] = {}


def _service() -> TrashBuffer:
    """不绑 workspace / assets：buffer_delete 的能力守卫两支都跳过。"""
    return TrashBuffer(trash=_RecordingTrash(), workspace=None, assets=None)


def _seed_entry(
    service: TrashBuffer,
    workspace_root: str,
    uuid: str,
    *,
    original_path: str | None,
    payload: str = "payload",
) -> Path:
    """造一个缓冲条目：`<ws>/.stardust/trash/<uuid>/<file>`（＋可选 meta）。"""
    entry_dir = Path(service.entry_dir_for(workspace_root, uuid))
    entry_dir.mkdir(parents=True, exist_ok=True)
    (entry_dir / "a.txt").write_text(payload, encoding="utf-8")
    if original_path is not None:
        (entry_dir / META_JSON_NAME).write_text(
            json.dumps({"originalPath": original_path}), encoding="utf-8"
        )
    return entry_dir


# ══════════════════════════════════════════════════════════════════════
# A6/A7：buffer_delete 的 mkdir / replace / meta 写
# ══════════════════════════════════════════════════════════════════════


async def test_buffer_delete_mkdir_replace_meta_都在worker线程(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """buffer_delete 的三下盘上动作全在循环线程上跑（P-172 原本如此）。"""
    _BUFFER_RECORDS.clear()
    original_replace = os.replace
    replace_threads: list[int] = []

    def spy_replace(src: Any, dst: Any) -> None:
        replace_threads.append(threading.get_ident())
        original_replace(src, dst)

    monkeypatch.setattr(undo, "Path", _RecordingPath)
    monkeypatch.setattr(undo.os, "replace", spy_replace)

    service = _service()
    workspace_root = str(tmp_path)
    source = tmp_path / "a.txt"
    source.write_text("payload", encoding="utf-8")

    entry_uuid = await service.buffer_delete(workspace_root, str(source))
    try:
        buffered = Path(service.entry_dir_for(workspace_root, entry_uuid)) / "a.txt"
        assert buffered.read_text(encoding="utf-8") == "payload"
        assert not source.exists()

        # 三条一起收口：哪一个没被调到、哪一个还在循环上，一次报全（失败形状可读）。
        observed = {
            "mkdir": _BUFFER_RECORDS.get("mkdir", []),
            "replace": replace_threads,
            "write_text": _BUFFER_RECORDS.get("write_text", []),
        }
        missing = [name for name, ids in observed.items() if not ids]
        assert not missing, f"这些动作没被调到——哨兵无牙：{missing}"
        loop_thread_id = threading.get_ident()
        on_loop = {
            name: ids for name, ids in observed.items() if loop_thread_id in ids
        }
        assert not on_loop, (
            f"buffer_delete 的盘上动作仍在事件循环线程上：{on_loop}"
            f"（loop={loop_thread_id}）"
        )
    finally:
        pending = service.pending.pop(entry_uuid, None)
        if pending is not None:
            pending.handle.cancel()


async def test_buffer_delete_慢replace期间事件循环仍在转(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """把 `os.replace` 换成 sleep 0.06 的假件：await 期间 ticker 必须转。"""
    slow_started = threading.Event()
    slow_done = threading.Event()
    original_replace = os.replace

    def slow_replace(src: Any, dst: Any) -> None:
        slow_started.set()
        time.sleep(_SLOW_CALL_SECONDS)
        slow_done.set()
        original_replace(src, dst)

    monkeypatch.setattr(undo.os, "replace", slow_replace)

    service = _service()
    workspace_root = str(tmp_path)
    source = tmp_path / "a.txt"
    source.write_text("payload", encoding="utf-8")

    ticks = 0

    async def ticker() -> None:
        nonlocal ticks
        while not slow_done.is_set():
            await asyncio.sleep(_TICKER_INTERVAL_SECONDS)
            if slow_started.is_set() and not slow_done.is_set():
                ticks += 1

    ticker_task = asyncio.create_task(ticker())
    await asyncio.sleep(0)

    entry_uuid: str | None = None
    try:
        entry_uuid = await service.buffer_delete(workspace_root, str(source))
    finally:
        slow_done.set()
        await ticker_task

    try:
        assert slow_started.is_set(), "慢件没被调用——这条哨兵无牙"
        assert ticks >= _MIN_TICKS_DURING_AWAIT, (
            f"os.replace 的 {_SLOW_CALL_SECONDS}s 里事件循环只转了 {ticks} 次"
            f"（期望 >= {_MIN_TICKS_DURING_AWAIT}）——await 没有真正让出循环"
        )
    finally:
        if entry_uuid is not None:
            pending = service.pending.pop(entry_uuid, None)
            if pending is not None:
                pending.handle.cancel()


# ══════════════════════════════════════════════════════════════════════
# B1：restore 的 replace ＋ rmtree
# ══════════════════════════════════════════════════════════════════════


async def test_restore_replace_与_rmtree_都在worker线程(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """restore 的两下盘上动作：`os.replace` 改名回去 ＋ `shutil.rmtree` 收条目目录。"""
    replace_threads: list[int] = []
    rmtree_threads: list[int] = []
    original_replace = os.replace
    original_rmtree = shutil.rmtree

    def spy_replace(src: Any, dst: Any) -> None:
        replace_threads.append(threading.get_ident())
        original_replace(src, dst)

    def spy_rmtree(path: Any, *args: Any, **kwargs: Any) -> None:
        rmtree_threads.append(threading.get_ident())
        original_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(undo.os, "replace", spy_replace)
    monkeypatch.setattr(undo.shutil, "rmtree", spy_rmtree)

    service = _service()
    workspace_root = str(tmp_path)
    original_path = str(tmp_path / "a.txt")
    entry_dir = _seed_entry(
        service, workspace_root, "uuid-restore", original_path=original_path
    )

    await service.restore(workspace_root, "uuid-restore", original_path)

    assert Path(original_path).read_text(encoding="utf-8") == "payload"
    assert not entry_dir.exists()
    observed = {"replace": replace_threads, "rmtree": rmtree_threads}
    missing = [name for name, ids in observed.items() if not ids]
    assert not missing, f"这些动作没被调到——哨兵无牙：{missing}"
    loop_thread_id = threading.get_ident()
    on_loop = {name: ids for name, ids in observed.items() if loop_thread_id in ids}
    assert not on_loop, (
        f"restore 的盘上动作仍在事件循环线程上：{on_loop}（loop={loop_thread_id}）"
    )


# ══════════════════════════════════════════════════════════════════════
# B2–B3：promote / scan_residuals 的 rmtree
# ══════════════════════════════════════════════════════════════════════


async def test_promote_收条目目录的_rmtree_在worker线程(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`promote` 在清行成功后才 rmtree（assets=None ⇒ 能力守卫直接回 True）。"""
    rmtree_threads: list[int] = []
    original_rmtree = shutil.rmtree

    def spy_rmtree(path: Any, *args: Any, **kwargs: Any) -> None:
        rmtree_threads.append(threading.get_ident())
        original_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(undo.shutil, "rmtree", spy_rmtree)

    service = _service()
    workspace_root = str(tmp_path)
    original_path = str(tmp_path / "a.txt")
    entry_dir = _seed_entry(
        service, workspace_root, "uuid-promote", original_path=original_path
    )

    await service.promote(workspace_root, "uuid-promote")

    assert not entry_dir.exists()
    _assert_all_off_loop(rmtree_threads, "promote shutil.rmtree")


async def test_scan_residuals_收条目目录的_rmtree_在worker线程(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`scan_residuals` 与 promote 共用同一条"先清行、成功才 rmtree"口径。"""
    rmtree_threads: list[int] = []
    original_rmtree = shutil.rmtree

    def spy_rmtree(path: Any, *args: Any, **kwargs: Any) -> None:
        rmtree_threads.append(threading.get_ident())
        original_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(undo.shutil, "rmtree", spy_rmtree)

    service = _service()
    workspace_root = str(tmp_path)
    original_path = str(tmp_path / "a.txt")
    entry_dir = _seed_entry(
        service, workspace_root, "uuid-scan", original_path=original_path
    )

    await service.scan_residuals(workspace_root)

    assert not entry_dir.exists()
    _assert_all_off_loop(rmtree_threads, "scan_residuals shutil.rmtree")


# ══════════════════════════════════════════════════════════════════════
# B4：_delete_asset_by_api 的 vault 写
# ══════════════════════════════════════════════════════════════════════


async def test_delete_asset_by_api_vault写_在worker线程(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`_vault_delete_by_path` 是同步 SQLite 写（busy_timeout 5s）——不许卡循环。"""
    calls: list[tuple[int, str]] = []

    def spy_delete(vault: Any, rel_path: str) -> None:
        calls.append((threading.get_ident(), rel_path))

    monkeypatch.setattr(file_ops, "_vault_delete_by_path", spy_delete)
    monkeypatch.setattr(undo, "_undo_vault", object())

    await undo._delete_asset_by_api(str(tmp_path), "a.txt")

    assert [rel for _, rel in calls] == ["a.txt"]
    _assert_all_off_loop(
        [thread_id for thread_id, _ in calls], "_delete_asset_by_api vault 写"
    )
