"""★ P-172 lane：file_ops 入册/查询/领养路径的线程归属（红先行，产品未修）。

## 为什么有这一份

《未闭合清单》P-172 已列：`file_ops` 的 `vault.get_by_path`（rename / fork）、
`vault.enroll_asset`（duplicate / adopt）、`adopt_files_op` 里 async 体内直调的
两次 `os.path.realpath` 仍在**唯一的事件循环线程**上跑。机器闸
`异步阻塞 I/O 检查脚本` 不解接收者类型（`vault.*` 跨对象）也不收
`realpath` 这个名字，所以改前改后都是 clean——clean 不能当"这一格已经清了"的证据。

## 判据（与 W1–W3 同一套判据）

- **ident**：假 vault 在**被调用的那一刻**记 `threading.get_ident()`；测试协程
  所在的线程就是事件循环线程。执行线程 == 循环线程 ⇒ 红。
- **ticker/barrier**：把 `get_by_path` 换成 sleep 0.06 的假件，loop 上开 ticker；
  await 期间 `ticks >= 3` 才证明 `await` 真的把控制权还给了事件循环。
  ident 只说明"在别的线程"，不证明"await 让出了循环"——两条并存。

判据只咬**标准库/现成缝**（假 vault 的两个方法、`os.path.realpath`），
不断言产品侧新助手名——开发线怎么合并 `to_thread` 都不影响这里。

## 覆盖（A1–A5，共 6 个调用点）

| 项 | 入口 | 被观察的同步调用 |
|---|---|---|
| A1 | `rename_op` | `vault.get_by_path`（同步 SELECT） |
| A2 | `fork_rename_op` | `vault.get_by_path` |
| A3 | `duplicate_op` | `vault.enroll_asset`（长临界区） |
| A4 | `adopt_files_op` | `vault.enroll_asset` |
| A5 | `adopt_files_op` | `os.path.realpath` ×2（async 体内直调） |
"""

from __future__ import annotations

import asyncio
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from canvas import file_ops

_TICKER_INTERVAL_SECONDS = 0.01
_SLOW_CALL_SECONDS = 0.06
_MIN_TICKS_DURING_AWAIT = 3


# ── 判据与替身 ──────────────────────────────────────────────────────


def _assert_all_off_loop(records: list[int] | None, label: str) -> None:
    """哨兵必须真的被调用过（否则无牙），且每一次都不在循环线程上。"""
    assert records, f"{label} 没被调用——哨兵无牙，这一格不能算过"
    loop_thread_id = threading.get_ident()
    on_loop = [thread_id for thread_id in records if thread_id == loop_thread_id]
    assert not on_loop, (
        f"{label} 仍在事件循环线程上执行：calls={records} loop={loop_thread_id}"
    )


class _EnrolledOutcome:
    """与真 outcome 形状对齐（调用方只读 `kind` 与 `record["id"]`）。"""

    kind = "enrolled"
    record = {"id": "asset-1"}


class _ThreadRecordingVault:
    """只实现本文件碰到的两个口，各记一笔执行线程。"""

    def __init__(self, *, existing: Any = None) -> None:
        self._existing = existing
        self.threads: dict[str, list[int]] = {}

    def get_by_path(self, rel_path: str) -> Any:
        self.threads.setdefault("get_by_path", []).append(threading.get_ident())
        return self._existing

    def enroll_asset(self, abs_path: str, metadata: Any = None) -> _EnrolledOutcome:
        self.threads.setdefault("enroll_asset", []).append(threading.get_ident())
        return _EnrolledOutcome()


class _RecordingStack:
    """逆操作栈替身：只记 push，不落盘。"""

    def __init__(self) -> None:
        self.pushes: list[Any] = []

    def push(self, workspace_root: str, op: Any) -> None:
        self.pushes.append(op)


# ══════════════════════════════════════════════════════════════════════
# A1–A2：两处 get_by_path
# ══════════════════════════════════════════════════════════════════════


async def test_rename_op_get_by_path_在worker线程(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`rename_op` 拿客户端原串查行（同步 SELECT）——不许在循环线程上。"""
    vault = _ThreadRecordingVault()
    monkeypatch.setattr(file_ops, "operation_stack", _RecordingStack())
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    service = SimpleNamespace(workspace_dir=tmp_path, vault=vault)

    result = await file_ops.rename_op(service, "a.txt", "b.txt")

    assert result["new_name"] == "b.txt"
    _assert_all_off_loop(vault.threads.get("get_by_path"), "rename_op vault.get_by_path")


async def test_fork_rename_op_get_by_path_在worker线程(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`fork_rename_op` 的同一跳；行不存在时在查完之后抛，正好只观察线程。"""
    vault = _ThreadRecordingVault()
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")

    with pytest.raises(file_ops.FileOpAssetNotFoundError):
        await file_ops.fork_rename_op(vault, tmp_path, "a.txt", "b.txt")

    _assert_all_off_loop(
        vault.threads.get("get_by_path"), "fork_rename_op vault.get_by_path"
    )


# ══════════════════════════════════════════════════════════════════════
# A3–A4：两处 enroll_asset
# ══════════════════════════════════════════════════════════════════════


async def test_duplicate_op_enroll_asset_在worker线程(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`duplicate_op` 的入册（长临界区：哈希 + 撞名重试睡眠 + 全局写锁）。"""
    vault = _ThreadRecordingVault()
    monkeypatch.setattr(file_ops, "operation_stack", _RecordingStack())
    (tmp_path / "a.png").write_bytes(b"not-really-a-png")

    result = await file_ops.duplicate_op(vault, tmp_path, ["a.png"])

    assert result["duplicated"][0]["id"] == "asset-1"
    _assert_all_off_loop(
        vault.threads.get("enroll_asset"), "duplicate_op vault.enroll_asset"
    )


async def test_adopt_files_op_enroll_asset_在worker线程(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`adopt_files_op` 最后一步的入册（同目录支）。"""
    vault = _ThreadRecordingVault()
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "photo.png").write_bytes(b"not-really-a-png")

    result = await file_ops.adopt_files_op(
        vault, tmp_path, ["sub/photo.png"], str(tmp_path), None
    )

    assert result["paths"] == ["sub/photo.png"]
    _assert_all_off_loop(
        vault.threads.get("enroll_asset"), "adopt_files_op vault.enroll_asset"
    )


# ══════════════════════════════════════════════════════════════════════
# A5：adopt 的两次 realpath
# ══════════════════════════════════════════════════════════════════════


async def test_adopt_files_op_工作区realpath_全部在worker线程(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`_execute` 里 `os.path.realpath(source_dir)` 与 `os.path.realpath(workspace_base)`。

    源文件放在子目录：这样 `_ensure_adopt_destination_dirs` 里的 realpath 收到的是
    `<ws>/sub`，不会与工作区根同串——过滤后只剩 async 体内那两次。判据是"根路径上
    的每一次 realpath 都不在循环线程"，**不钉调用次数**：产品若把两次合并成一次
    （两个实参本来就同值），只要离开了循环就算过。
    """
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "photo.png").write_bytes(b"not-really-a-png")
    workspace_base = os.path.normpath(os.path.abspath(str(tmp_path)))

    records: list[tuple[str, int]] = []
    original_realpath = os.path.realpath

    def spy_realpath(path: Any, *args: Any, **kwargs: Any) -> str:
        records.append((str(path), threading.get_ident()))
        return original_realpath(path, *args, **kwargs)

    # `file_ops.os` 就是全局 os 模块——替身转调真身，测试期间其余 realpath 不受影响。
    monkeypatch.setattr(os.path, "realpath", spy_realpath)

    await file_ops.adopt_files_op(
        _ThreadRecordingVault(), tmp_path, ["sub/photo.png"], str(tmp_path), None
    )

    workspace_records = [
        thread_id for path, thread_id in records if path == workspace_base
    ]
    assert workspace_records, "工作区根的 realpath 没被调到——哨兵无牙"
    on_loop = [
        thread_id
        for thread_id in workspace_records
        if thread_id == threading.get_ident()
    ]
    assert not on_loop, (
        "adopt_files_op 的 os.path.realpath（读盘）直跑在事件循环线程上："
        f"calls={workspace_records}"
    )


# ══════════════════════════════════════════════════════════════════════
# ticker/barrier：await 期间事件循环必须还在转
# ══════════════════════════════════════════════════════════════════════


async def test_rename_op_get_by_path_慢件期间事件循环仍在转(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """把 `get_by_path` 换成 sleep 0.06 的假件：await 期间 ticker 必须转。

    直调版本会把 loop 卡满 60ms，ticks 为 0；只有真正被线程承载、期间 loop 能自由
    调度，才会攒到 >= 3。窗口由假件自己开关（进入即开、返回即关），前面几次
    `_path_exists` 的 await 不计入。
    """
    slow_started = threading.Event()
    slow_done = threading.Event()

    class _SlowVault(_ThreadRecordingVault):
        def get_by_path(self, rel_path: str) -> Any:
            slow_started.set()
            time.sleep(_SLOW_CALL_SECONDS)
            slow_done.set()
            return None

    monkeypatch.setattr(file_ops, "operation_stack", _RecordingStack())
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    service = SimpleNamespace(workspace_dir=tmp_path, vault=_SlowVault())

    ticks = 0

    async def ticker() -> None:
        nonlocal ticks
        while not slow_done.is_set():
            await asyncio.sleep(_TICKER_INTERVAL_SECONDS)
            if slow_started.is_set() and not slow_done.is_set():
                ticks += 1

    ticker_task = asyncio.create_task(ticker())
    await asyncio.sleep(0)  # 让 ticker 先进入第一段 sleep

    try:
        await file_ops.rename_op(service, "a.txt", "b.txt")
    finally:
        slow_done.set()  # 兜底：异常路径也关窗口
        await ticker_task

    assert slow_started.is_set(), "慢件没被调用——这条哨兵无牙"
    assert ticks >= _MIN_TICKS_DURING_AWAIT, (
        f"get_by_path 的 {_SLOW_CALL_SECONDS}s 里事件循环只转了 {ticks} 次"
        f"（期望 >= {_MIN_TICKS_DURING_AWAIT}）——await 没有真正让出循环"
    )
