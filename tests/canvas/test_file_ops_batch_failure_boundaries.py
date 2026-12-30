"""★ file_ops 批量写口：中途异常/取消的次序、边界与残留（P2 第二类，e1 硬门槛）。

## 为什么有这一份

`_safe_resolve` 挪进 `to_thread` 之后，批量写口的失败点从"同步抛"变成"await 点抛"；
e1 要求把**可观察的边界**钉住，而不是只靠一次性探针：

- **move**：中途失败 → 已完成的**反向回滚**、未执行的**保持不动**、**不压逆操作栈**；
  取消同路径（`CancelledError` 走 `except BaseException` → 先回滚再抛）；
  回滚本身失败 → 文件留在目标侧（既有残留行为）＋ `Move rollback failed` 告警。
- **copy**：**没有回滚** → 中途失败时已完成的副本**留着**（残留是契约）、未执行的不动。
- **delete 缓冲支**（生产路径）：边界——已完成项进 `.stardust/trash`、失败文件按既有语义
  **留在原地**、未执行的不动。★ **已完成项必须进 `operation_stack`**（P-170
  已修复，原 strict xfail 已摘，转为正向绿断言）。
- **delete else 支**（生产不可达）：行清除与文件删除**各自成对**——失败点之前的行已清、
  失败文件的**行已清而文件在**（既有残留，reconcile 会重新入册）。

## 判据

与 `test_file_ops_threading.py` 同一判据：真文件系统 + 替身只替"宿主"（vault/栈/trash），
边界用「`os.replace`/`shutil.copy2`/`buffer_delete` 的调用次序 + 落盘终态」断言。
取消用 `threading.Event` 把 worker 钉在阻塞点后 `task.cancel()`，确定性触发。

## P-170 / P-171（已修；5 条 strict xfail 已摘，转正向断言）

- **P-170**：delete 缓冲支中途失败（异常/取消）时，已完成进 trash 的项原先要等循环结束才
  `operation_stack.push` ⇒ 整批丢撤销账。修复后**边做边补账**：异常/取消路径先把已完成项
  刷进栈再抛。本文件两条 delete 缓冲支用例现为**正向绿断言**（"已完成项必须进栈"）。
- **P-171**：move/rename/duplicate 的 `to_thread` **在飞时取消**——worker 原先不会被打断，
  move 留下目标侧半成品、rename 改名后无撤销账、duplicate 留部分副本。修复后
  `_run_to_settlement`（`ensure_future`＋`asyncio.wait`）等结算再处理：move 回滚、
  rename 回原位或补压逆操作、duplicate 删在飞副本，然后一律重抛 `CancelledError`。
  本文件三条取消用例现为**正向绿断言**。
- **copy 无回滚 / delete else 支行先于文件**：现行实现形状（见 `file_ops.py` docstring），
  绿断言只钉边界，不粉饰成"缺陷已修"。
"""

from __future__ import annotations

import asyncio
import errno
import logging
import os
import pathlib
import shutil
import threading
from types import SimpleNamespace
from typing import Any

import pytest

from canvas import file_ops


# ── 替身与工具 ──────────────────────────────────────────────────────


class _RecordingStack:
    """逆操作栈替身：只记 push。"""

    def __init__(self) -> None:
        self.pushes: list[Any] = []

    def push(self, workspace_root: str, op: Any) -> None:
        self.pushes.append(op)


class _FakeVault:
    """delete/else 支只要求 `get_by_path` 不被真实调用（行清除已替身）。"""

    def get_by_path(self, rel_path: str) -> None:
        return None


def _write(root: pathlib.Path, name: str) -> pathlib.Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(name, encoding="utf-8")
    return path


def _temp_residue(root: pathlib.Path) -> list[str]:
    """`.tmp`/`.part` 一族临时件（落盘残留判据；`trash` 的 meta 不算）。"""
    return sorted(
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file()
        and (path.name.endswith((".tmp", ".part")) or ".tmp-" in path.name)
    )


def _record_os_replace(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """记录 `os.replace` 的 (源名, 目标父目录名)，再转调真身。"""
    real_replace = os.replace
    attempts: list[tuple[str, str]] = []

    def recording_replace(src: Any, dst: Any) -> None:
        attempts.append(
            (pathlib.Path(src).name, pathlib.Path(dst).parent.name)
        )
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", recording_replace)
    return attempts


def _record_copy2(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """记录 `shutil.copy2` 的 (源名, 目标父目录名)，再转调真身。"""
    real_copy2 = shutil.copy2
    attempts: list[tuple[str, str]] = []

    def recording_copy2(src: Any, dst: Any, *args: Any, **kwargs: Any) -> Any:
        attempts.append(
            (pathlib.Path(src).name, pathlib.Path(dst).parent.name)
        )
        return real_copy2(src, dst, *args, **kwargs)

    monkeypatch.setattr(shutil, "copy2", recording_copy2)
    return attempts


# ── move：中途异常 / 取消 / 回滚失败 ────────────────────────────────


async def test_move_中途异常_已完成回滚_未执行不动_不压栈(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "target"
    target.mkdir()
    for name in ("a.txt", "c.txt"):
        _write(tmp_path, name)
    stack = _RecordingStack()
    monkeypatch.setattr(file_ops, "operation_stack", stack)
    attempts = _record_os_replace(monkeypatch)

    with pytest.raises(FileNotFoundError):
        await file_ops.move_op(
            tmp_path, ["a.txt", "missing.txt", "c.txt"], "target"
        )

    # 次序：第一条搬成功、第二条在 os.replace 处失败、回滚第一条；第三条从未解析/尝试。
    assert attempts == [
        ("a.txt", "target"),
        ("missing.txt", "target"),
        ("a.txt", tmp_path.name),
    ]
    assert (tmp_path / "a.txt").is_file(), "已完成的第一条必须回滚回原位"
    assert not (target / "a.txt").exists()
    assert (tmp_path / "c.txt").is_file(), "未执行到的第三条必须原样留在原位"
    assert not (target / "c.txt").exists()
    assert stack.pushes == [], "整轮失败不压逆操作栈"
    assert _temp_residue(tmp_path) == []


async def test_move_取消_已完成回滚_未执行不动_不压栈(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "target"
    target.mkdir()
    for name in ("a.txt", "blocker.txt", "c.txt"):
        _write(tmp_path, name)
    stack = _RecordingStack()
    monkeypatch.setattr(file_ops, "operation_stack", stack)

    real_replace = os.replace
    started = threading.Event()
    release = threading.Event()
    attempts: list[tuple[str, str]] = []

    def blocking_replace(src: Any, dst: Any) -> None:
        attempts.append(
            (pathlib.Path(src).name, pathlib.Path(dst).parent.name)
        )
        if pathlib.Path(src).name == "blocker.txt":
            started.set()
            release.wait(5)
            # 模拟"被取消时这次交换并没有发生"：worker 退出，不落任何字节。
            raise OSError(errno.EIO, "simulated interrupted swap")
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", blocking_replace)
    task = asyncio.create_task(
        file_ops.move_op(
            tmp_path, ["a.txt", "blocker.txt", "c.txt"], "target"
        )
    )
    assert await asyncio.to_thread(started.wait, 5), "worker 没进入阻塞点"
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert (tmp_path / "a.txt").is_file(), "取消也必须回滚已完成的第一条"
    assert not (target / "a.txt").exists()
    assert (tmp_path / "blocker.txt").is_file()
    assert not (target / "blocker.txt").exists()
    assert (tmp_path / "c.txt").is_file(), "取消点之后的第三条必须没被尝试"
    assert not (target / "c.txt").exists()
    assert ("c.txt", "target") not in attempts, "第三条不该被搬"
    assert ("a.txt", tmp_path.name) in attempts, "回滚那次 os.replace 必须发生"
    assert stack.pushes == [], "取消不压逆操作栈"
    assert _temp_residue(tmp_path) == []


async def test_move_回滚失败_文件留在目标侧并记警告(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    target = tmp_path / "target"
    target.mkdir()
    _write(tmp_path, "a.txt")
    stack = _RecordingStack()
    monkeypatch.setattr(file_ops, "operation_stack", stack)

    real_replace = os.replace

    def failing_rollback(src: Any, dst: Any) -> None:
        if pathlib.Path(dst).parent == tmp_path:
            # 回滚方向 target -> workspace：注入权限墙。
            raise OSError(errno.EACCES, "simulated rollback denied")
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", failing_rollback)
    with caplog.at_level(logging.WARNING, logger="canvas.file_ops"):
        with pytest.raises(FileNotFoundError):
            await file_ops.move_op(
                tmp_path, ["a.txt", "missing.txt"], "target"
            )

    assert (target / "a.txt").is_file(), (
        "回滚失败时文件按既有行为留在目标侧（残留，不是丢失）"
    )
    assert not (tmp_path / "a.txt").exists()
    assert any(
        "Move rollback failed" in record.getMessage()
        for record in caplog.records
    ), "回滚失败必须留告警，不许静默"
    assert stack.pushes == [], "失败整轮不压栈"
    assert _temp_residue(tmp_path) == []


# ── copy：没有回滚 ─────────────────────────────────────────────────


async def test_copy_中途异常_已完成副本留着_未执行不动(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "target"
    target.mkdir()
    for name in ("a.txt", "c.txt"):
        _write(tmp_path, name)
    attempts = _record_copy2(monkeypatch)

    with pytest.raises(FileNotFoundError):
        await file_ops.copy_op(
            tmp_path, ["a.txt", "missing.txt", "c.txt"], "target"
        )

    assert attempts == [
        ("a.txt", "target"),
        ("missing.txt", "target"),
    ], "第三条不该被尝试"
    assert (target / "a.txt").is_file(), (
        "copy 失败不回滚：已完成的副本保留（既有残留契约）"
    )
    assert (target / "a.txt").read_text(encoding="utf-8") == "a.txt"
    assert not (target / "c.txt").exists()
    assert (tmp_path / "a.txt").is_file()
    assert (tmp_path / "c.txt").is_file()
    assert _temp_residue(tmp_path) == []


async def test_copy_取消_已完成副本留着_未执行不动(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "target"
    target.mkdir()
    for name in ("a.txt", "blocker.txt", "c.txt"):
        _write(tmp_path, name)

    real_copy2 = shutil.copy2
    started = threading.Event()
    release = threading.Event()
    attempts: list[tuple[str, str]] = []

    def blocking_copy2(src: Any, dst: Any, *args: Any, **kwargs: Any) -> Any:
        attempts.append(
            (pathlib.Path(src).name, pathlib.Path(dst).parent.name)
        )
        if pathlib.Path(src).name == "blocker.txt":
            started.set()
            release.wait(5)
            raise OSError(errno.EIO, "simulated interrupted copy")
        return real_copy2(src, dst, *args, **kwargs)

    monkeypatch.setattr(shutil, "copy2", blocking_copy2)
    task = asyncio.create_task(
        file_ops.copy_op(
            tmp_path, ["a.txt", "blocker.txt", "c.txt"], "target"
        )
    )
    assert await asyncio.to_thread(started.wait, 5), "worker 没进入阻塞点"
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert (target / "a.txt").is_file(), "已完成的第一份副本留在目标（copy 无回滚）"
    assert not (target / "blocker.txt").exists()
    assert not (target / "c.txt").exists(), "取消点之后的第三条不该被复制"
    assert ("c.txt", "target") not in attempts
    assert (tmp_path / "blocker.txt").is_file()
    assert (tmp_path / "c.txt").is_file()
    assert _temp_residue(tmp_path) == []


# ── P-171：to_thread 在飞时取消，worker 仍可能完成 I/O（~~strict xfail~~ 已修，正向断言）──


async def test_move_取消时worker仍完成交换_应无半成品_P171(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "target"
    target.mkdir()
    for name in ("a.txt", "blocker.txt"):
        _write(tmp_path, name)
    monkeypatch.setattr(file_ops, "operation_stack", _RecordingStack())

    real_replace = os.replace
    started = threading.Event()
    release = threading.Event()
    worker_done = threading.Event()

    def completing_replace(src: Any, dst: Any) -> None:
        if pathlib.Path(src).name == "blocker.txt":
            started.set()
            release.wait(5)
            real_replace(src, dst)
            worker_done.set()
            return
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", completing_replace)
    task = asyncio.create_task(
        file_ops.move_op(tmp_path, ["a.txt", "blocker.txt"], "target")
    )
    assert await asyncio.to_thread(started.wait, 5), "worker 没进入阻塞点"
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await asyncio.to_thread(worker_done.wait, 5), "worker 没跑完"

    # 期望：取消后目标侧不得留下未被回滚覆盖的半成品。
    assert not (target / "blocker.txt").exists(), (
        "P-171：取消发生在 os.replace 在飞时，worker 取消后仍完成了交换"
    )


async def test_duplicate_取消时worker仍写文件_应无半成品_P171(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(tmp_path, "a.bin")
    monkeypatch.setattr(file_ops, "operation_stack", _RecordingStack())
    started = threading.Event()
    release = threading.Event()
    worker_done = threading.Event()

    def blocking_copyfileobj(
        src_handle: Any, dst_handle: Any, *args: Any, **kwargs: Any
    ) -> None:
        started.set()
        release.wait(5)
        dst_handle.write(src_handle.read(2))
        worker_done.set()

    monkeypatch.setattr(shutil, "copyfileobj", blocking_copyfileobj)
    task = asyncio.create_task(
        file_ops.duplicate_op(_FakeVault(), tmp_path, ["a.bin"])
    )
    assert await asyncio.to_thread(started.wait, 5), "copy worker 没进入阻塞点"
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await asyncio.to_thread(worker_done.wait, 5), "copy worker 没跑完"

    leftovers = sorted(path.name for path in tmp_path.glob("a_copy*"))
    assert leftovers == [], f"P-171：取消后留下部分副本文件 {leftovers!r}"


async def test_rename_取消时worker仍完成改名_应有撤销账_P171(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(tmp_path, "a.txt")
    stack = _RecordingStack()
    monkeypatch.setattr(file_ops, "operation_stack", stack)
    service = SimpleNamespace(workspace_dir=tmp_path, vault=_FakeVault())

    real_replace = os.replace
    started = threading.Event()
    release = threading.Event()
    worker_done = threading.Event()

    def completing_replace(src: Any, dst: Any) -> None:
        started.set()
        release.wait(5)
        real_replace(src, dst)
        worker_done.set()

    monkeypatch.setattr(os, "replace", completing_replace)
    task = asyncio.create_task(file_ops.rename_op(service, "a.txt", "b.txt"))
    assert await asyncio.to_thread(started.wait, 5), "worker 没进入阻塞点"
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await asyncio.to_thread(worker_done.wait, 5), "worker 没跑完"

    renamed_without_ledger = (
        (tmp_path / "b.txt").is_file()
        and not (tmp_path / "a.txt").exists()
        and stack.pushes == []
    )
    assert not renamed_without_ledger, (
        "P-171：取消后改名已完成，但 operation_stack 没有任何逆操作"
    )


# ── delete 缓冲支：已进 trash / 失败文件留在原地 ─────────────────────


class _FlakyTrashBuffer:
    """按 `bufferDelete` 的落盘形状：移动文件 + 写 meta；指定名字抛 OSError。"""

    def __init__(self, root: pathlib.Path, fail_on: str) -> None:
        self.root = root
        self.fail_on = fail_on
        self.calls: list[str] = []

    async def buffer_delete(self, workspace_root: str, target: str) -> str:
        path = pathlib.Path(target)
        self.calls.append(path.name)
        if path.name == self.fail_on:
            raise OSError(errno.EACCES, "simulated buffer failure")
        entry = self.root / ".stardust" / "trash" / f"entry-{len(self.calls)}"
        entry.mkdir(parents=True, exist_ok=True)
        os.replace(path, entry / path.name)
        (entry / ".stardust-meta.json").write_text("{}", encoding="utf-8")
        return entry.name


class _GatedTrashBuffer:
    """按 `bufferDelete` 形状落盘；`block_on` 项在 release 前挂起（取消点）。"""

    def __init__(
        self,
        root: pathlib.Path,
        started: threading.Event,
        release: threading.Event,
        block_on: str,
    ) -> None:
        self.root = root
        self.started = started
        self.release = release
        self.block_on = block_on
        self.calls: list[str] = []

    async def buffer_delete(self, workspace_root: str, target: str) -> str:
        path = pathlib.Path(target)
        self.calls.append(path.name)
        if path.name == self.block_on:
            self.started.set()
            await asyncio.to_thread(self.release.wait, 5)
            raise OSError(errno.EIO, "simulated interrupted buffering")
        entry = self.root / ".stardust" / "trash" / f"entry-{len(self.calls)}"
        entry.mkdir(parents=True, exist_ok=True)
        os.replace(path, entry / path.name)
        (entry / ".stardust-meta.json").write_text("{}", encoding="utf-8")
        return entry.name


async def test_delete_缓冲支_中途异常_边界与残留(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("a.txt", "boom.txt", "c.txt"):
        _write(tmp_path, name)
    trash = _FlakyTrashBuffer(tmp_path, fail_on="boom.txt")
    stack = _RecordingStack()
    guarded: list[str] = []
    monkeypatch.setattr(file_ops, "trash_buffer", trash)
    monkeypatch.setattr(file_ops, "operation_stack", stack)
    monkeypatch.setattr(
        file_ops, "_with_unlink_guard", lambda rel, action: guarded.append(rel)
    )

    with pytest.raises(OSError):
        await file_ops.delete_op(
            _FakeVault(), tmp_path, ["a.txt", "boom.txt", "c.txt"]
        )

    assert trash.calls == ["a.txt", "boom.txt"], "第三条不该被尝试"
    entry = tmp_path / ".stardust" / "trash" / "entry-1"
    assert (entry / "a.txt").is_file(), "已完成的第一条确实进了 trash"
    assert (entry / ".stardust-meta.json").is_file()
    assert not (tmp_path / ".stardust" / "trash" / "entry-2").exists()
    assert (tmp_path / "boom.txt").is_file(), (
        "buffer 失败时文件必须留在原地（原文：不能缓冲就不动用户数据）"
    )
    assert (tmp_path / "c.txt").is_file(), "未执行到的第三条原样留在原地"
    # P-170：已完成项丢撤销账（~~不在绿断言里认账——见下方 strict xfail 用例~~）——已修，下方用例转正向断言（必须进栈）；本行只钉回声标记。
    assert guarded == ["a.txt"], "只对已完成的第一条做回声标记"
    assert _temp_residue(tmp_path) == []


async def test_delete_缓冲支_取消_边界与残留(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("a.txt", "blocker.txt", "c.txt"):
        _write(tmp_path, name)
    stack = _RecordingStack()
    guarded: list[str] = []
    started = threading.Event()
    release = threading.Event()
    trash = _GatedTrashBuffer(
        tmp_path, started, release, block_on="blocker.txt"
    )
    monkeypatch.setattr(file_ops, "trash_buffer", trash)
    monkeypatch.setattr(file_ops, "operation_stack", stack)
    monkeypatch.setattr(
        file_ops, "_with_unlink_guard", lambda rel, action: guarded.append(rel)
    )

    task = asyncio.create_task(
        file_ops.delete_op(
            _FakeVault(), tmp_path, ["a.txt", "blocker.txt", "c.txt"]
        )
    )
    assert await asyncio.to_thread(started.wait, 5), "缓冲入口没进入阻塞点"
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert trash.calls == ["a.txt", "blocker.txt"], "第三条不该被尝试"
    entry = tmp_path / ".stardust" / "trash" / "entry-1"
    assert (entry / "a.txt").is_file(), "取消前已完成的第一条留在 trash（无撤销入口）"
    assert (tmp_path / "blocker.txt").is_file(), "取消点的文件没被移走"
    assert (tmp_path / "c.txt").is_file()
    # P-170：取消同样丢撤销账（~~绿断言不认账——见下方 strict xfail 用例~~）——已修，下方取消用例转正向断言；本行只钉回声标记。
    assert guarded == ["a.txt"]
    assert _temp_residue(tmp_path) == []


# ── P-170：已完成项丢 operation_stack（~~strict xfail，产品未修~~ 已修，正向断言）──


async def test_delete_缓冲支_中途异常_已完成项应进撤销栈_P170(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("a.txt", "boom.txt", "c.txt"):
        _write(tmp_path, name)
    trash = _FlakyTrashBuffer(tmp_path, fail_on="boom.txt")
    stack = _RecordingStack()
    monkeypatch.setattr(file_ops, "trash_buffer", trash)
    monkeypatch.setattr(file_ops, "operation_stack", stack)
    monkeypatch.setattr(file_ops, "_with_unlink_guard", lambda rel, action: None)

    with pytest.raises(OSError):
        await file_ops.delete_op(
            _FakeVault(), tmp_path, ["a.txt", "boom.txt", "c.txt"]
        )

    assert stack.pushes, (
        "P-170：a.txt 已进 trash，却没有压任何逆操作（撤销入口丢失）"
    )


async def test_delete_缓冲支_取消_已完成项应进撤销栈_P170(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("a.txt", "blocker.txt", "c.txt"):
        _write(tmp_path, name)
    started = threading.Event()
    release = threading.Event()
    trash = _GatedTrashBuffer(
        tmp_path, started, release, block_on="blocker.txt"
    )
    stack = _RecordingStack()
    monkeypatch.setattr(file_ops, "trash_buffer", trash)
    monkeypatch.setattr(file_ops, "operation_stack", stack)
    monkeypatch.setattr(file_ops, "_with_unlink_guard", lambda rel, action: None)

    task = asyncio.create_task(
        file_ops.delete_op(
            _FakeVault(), tmp_path, ["a.txt", "blocker.txt", "c.txt"]
        )
    )
    assert await asyncio.to_thread(started.wait, 5), "缓冲入口没进入阻塞点"
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert stack.pushes, (
        "P-170：a.txt 已进 trash，取消路径却没有压任何逆操作"
    )


# ── delete else 支（生产不可达）：行清除与文件删除的边界 ─────────────


async def test_delete_else支_中途异常_行已清而文件残留(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("a.txt", "boom.txt", "c.txt"):
        _write(tmp_path, name)
    monkeypatch.setattr(file_ops, "trash_buffer", None)
    monkeypatch.setattr(file_ops, "operation_stack", None)

    deleted_rows: list[str] = []

    def fake_delete_row(vault: Any, rel_path: str) -> bool:
        deleted_rows.append(rel_path)
        return True

    real_delete_or_trash = file_ops._delete_or_trash

    async def flaky_delete_or_trash(abs_path: pathlib.Path) -> None:
        if abs_path.name == "boom.txt":
            raise OSError(errno.EACCES, "simulated rm failure")
        await real_delete_or_trash(abs_path)

    monkeypatch.setattr(file_ops, "_delete_row_by_api", fake_delete_row)
    monkeypatch.setattr(file_ops, "_delete_or_trash", flaky_delete_or_trash)

    with pytest.raises(OSError):
        await file_ops.delete_op(
            _FakeVault(), tmp_path, ["a.txt", "boom.txt", "c.txt"]
        )

    assert deleted_rows == ["a.txt", "boom.txt"], "第三条不该被尝试"
    assert not (tmp_path / "a.txt").exists(), "已完成的第一条行、文件都清掉"
    assert (tmp_path / "boom.txt").is_file(), (
        "失败点：行已清、文件未删（既有残留，reconcile 会重新入册）"
    )
    assert (tmp_path / "c.txt").is_file(), "未执行到的第三条原样"
    assert _temp_residue(tmp_path) == []
