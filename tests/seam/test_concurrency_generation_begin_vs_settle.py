r"""并发数据面④生成队列/账本：`begin` 与 `settle` **两条写入口**的两进程并发。

## 这条证什么

两个真 OS 进程：一个 `settle` 旧记录（留在途、放队列票），另一个同时 `begin`
新记录（写队列表、写在途账本）。判据：

1. **两个文件的读-改-写都不丢更新**：在途账本末态同时有旧记录（带恢复相位/判词）
   与新记录；队列表末态只剩新那张票，旧票已放掉；
2. 读侧两个真函数（`read_active_generation_ownership` /
   `read_generation_queue_ownership`）看到的节点集合与末态一致；
3. 两进程都跑完后 `generation-queue.lock` 不残留。

## 为什么另起一条（不重复已有覆盖）

已有覆盖是**同入口**的两进程并发：`begin`×2（`test_generation_ledger.py::两个真进程
同时begin`）与 `settle`×2（`test_generation_ledger_settle_concurrency.py`）。
**两个入口交叉**（`begin` vs `settle`）没有测过：`settle` 先改在途账本再删队列表，
`begin` 先写队列表再写在途账本，两者都靠 `generation_ledger.py::_queue_lock` 那把
跨进程锁串起来（模块 docstring「第 2 层」）。删掉它，本测试必须红。

## 确定性：窗口先证再断言

- 起跑用 ready/go 文件对齐（两进程同一时刻起跑）；
- 子进程把 `GenerationLedger._write` 拉长 0.4s（测试侧注入，不改产品），让
  "读→改→写"窗口必然重叠；
- ★ **先断两进程的执行区间有交集**，再谈末态——没撞上的一跑，绿也不能证明锁
  （与既有两条两进程用例同一套判据）。0.4s 是硬编码时间窗，机器负载高时可能错开
  > 0.4s ⇒ 交集断言失败＝假红，重跑即可，不要加大延迟。

## 不证明

- 不证明同入口的 `begin`×2 / `settle`×2（已有两条）；
- 不证明锁文件判态/打破死锁（`test_generation_ledger.py` 的锁用例族）；
- 不证明真 GPU 侧并发调度。

## 隔离

两个根、`STARDUST_DATA_DIR`、日志全在 pytest `tmp_path` 下；不碰 `~/StardustCanvas`、
不占端口、不占 GPU、不改产品。
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from canvas.generation_sweep import (
    read_active_generation_ownership,
    read_generation_queue_ownership,
)
from engines.generation_ledger import (
    DISPOSITION_CLOUD_TRANSIENT,
    QUEUE_LOCK_FILE_NAME,
    RECOVERY_PHASE_CLOUD_PENDING,
    GenerationLedger,
    LedgerHandle,
    RecoveryOutcome,
)

# 子进程里把 `_write` 拉长到 0.4s——两进程的读-改-写窗口必然重叠。
# ★ 测试侧注入，不改生产文件；它不是判据，判据是"两个文件都完整"。
_WRITE_DELAY_SECONDS = 0.4

_STARTUP_TIMEOUT_SECONDS = 30
_FINISH_TIMEOUT_SECONDS = 60


def _request(node_id: str, filename: str) -> dict[str, Any]:
    """一份最省的生成载荷（形状照 `group_execution.py` 的 image 那一路）。"""
    return {
        "backend": "comfyui",
        "model_id": "w",
        "prompt": "画一只猫",
        "replace_node_id": node_id,
        "source_tool": "canvas_execute_group",
        "filename": filename,
    }


_TWO_PROCESS_BEGIN_VS_SETTLE_SCRIPT = r'''
import asyncio, json, sys, time
from pathlib import Path

role = sys.argv[1]
workspace = Path(sys.argv[2]); queue_root = Path(sys.argv[3])
barrier = Path(sys.argv[4]); src = sys.argv[5]; payload = json.loads(sys.argv[6])
sys.path.insert(0, src)

from engines.generation_ledger import (
    DISPOSITION_CLOUD_TRANSIENT,
    RECOVERY_PHASE_CLOUD_PENDING,
    GenerationLedger,
    LedgerHandle,
    RecoveryOutcome,
)

# 写盘前延迟（测试侧注入）：两进程的"读-改-写"窗口拉长，必然重叠。
original_write = GenerationLedger._write
def slow_write(self, path, envelope):
    time.sleep(0.4)
    return original_write(self, path, envelope)
GenerationLedger._write = slow_write

async def main():
    ledger = GenerationLedger(workspace_dir=workspace, queue_root_dir=queue_root)
    Path(str(barrier) + "-ready-" + role).write_text("ready", encoding="utf-8")
    while not barrier.exists():
        await asyncio.sleep(0.01)
    started = time.time()
    result = {}
    if role == "settle":
        handle = LedgerHandle(**payload["handle"])
        await ledger.settle(
            handle,
            RecoveryOutcome(
                keep_record=True,
                recovery_phase=RECOVERY_PHASE_CLOUD_PENDING,
                failure_disposition=DISPOSITION_CLOUD_TRANSIENT,
            ),
        )
    else:
        handle = await ledger.begin(
            media_type="video",
            backend="comfyui",
            model_id="w-new",
            task_id="task-new",
            request=payload["request"],
        )
        result = {
            "active_id": handle.active_id,
            "queue_id": handle.queue_id,
            "task_id": handle.task_id,
        }
    ended = time.time()
    print(json.dumps({"role": role, "started": started, "ended": ended, "result": result}), flush=True)

asyncio.run(main())
'''


def _spawn_two_processes(
    tmp_path: Path,
    workspace: Path,
    queue_root: Path,
    old_handle: LedgerHandle,
) -> tuple[dict[str, dict[str, Any]], dict[str, tuple[float, float]]]:
    """起两个真进程（settle / begin）同时写同一对账本文件。"""
    barrier = tmp_path / "ledger-go"
    src = Path(__file__).resolve().parents[2] / "src"
    script = tmp_path / "child-begin-vs-settle.py"
    script.write_text(_TWO_PROCESS_BEGIN_VS_SETTLE_SCRIPT, encoding="utf-8")

    payloads = {
        "settle": {
            "handle": {
                "active_id": old_handle.active_id,
                "queue_id": old_handle.queue_id,
                "task_id": old_handle.task_id,
            }
        },
        "begin": {"request": _request("node-new", "new.mp4")},
    }

    processes: list[tuple[str, subprocess.Popen[str]]] = []
    for role, payload in payloads.items():
        processes.append(
            (
                role,
                subprocess.Popen(
                    [
                        sys.executable,
                        str(script),
                        role,
                        str(workspace),
                        str(queue_root),
                        str(barrier),
                        str(src),
                        json.dumps(payload),
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                ),
            )
        )

    deadline = time.monotonic() + _STARTUP_TIMEOUT_SECONDS
    for role in payloads:
        ready = Path(str(barrier) + "-ready-" + role)
        while not ready.exists():
            assert time.monotonic() < deadline, f"子进程 {role} 没在超时内报 ready"
            time.sleep(0.01)
    barrier.write_text("go", encoding="utf-8")

    results: dict[str, dict[str, Any]] = {}
    intervals: dict[str, tuple[float, float]] = {}
    failures: list[str] = []
    for role, process in processes:
        stdout, stderr = process.communicate(timeout=_FINISH_TIMEOUT_SECONDS)
        if process.returncode != 0:
            failures.append(f"子进程 {role} 退出码 {process.returncode}；stderr:\n{stderr}")
            continue
        for line in stdout.splitlines():
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            if {"role", "started", "ended"} <= set(payload):
                results[role] = payload
                intervals[role] = (payload["started"], payload["ended"])
    assert not failures, "\n".join(failures)
    assert set(intervals) == set(payloads), f"两进程的起止时刻没都读出来：{intervals}"
    return results, intervals


def test_两个真进程同时begin与settle_两张账本都不丢(tmp_path: Path) -> None:
    """`settle` 旧记录与 `begin` 新记录并发 ⇒ 两个文件都完整（跨入口不丢更新）。"""
    workspace = tmp_path / "ws"
    queue_root = tmp_path / "hub"

    async def prepare() -> tuple[GenerationLedger, LedgerHandle]:
        ledger = GenerationLedger(workspace_dir=workspace, queue_root_dir=queue_root)
        old_handle = await ledger.begin(
            media_type="image",
            backend="comfyui",
            model_id="w-old",
            task_id="task-old",
            request=_request("node-old", "old.png"),
        )
        return ledger, old_handle

    ledger, old_handle = asyncio.run(prepare())

    results, intervals = _spawn_two_processes(
        tmp_path, workspace, queue_root, old_handle
    )

    overlap_start = max(intervals["settle"][0], intervals["begin"][0])
    overlap_end = min(intervals["settle"][1], intervals["begin"][1])
    assert overlap_start < overlap_end, (
        "两进程的 begin/settle 区间没有交集——这一跑根本'没撞上'，"
        f"下面的断言证明不了锁：{intervals}"
    )

    new_handle = results["begin"]["result"]
    assert new_handle.get("active_id") and new_handle.get("queue_id"), (
        f"begin 子进程没有回出 handle：{results['begin']}"
    )

    # ① 在途账本：旧记录（settle 标相位）与新记录（begin）都在。
    active_records = json.loads(ledger.active_path.read_text(encoding="utf-8"))["records"]
    by_id = {record["id"]: record for record in active_records}
    assert set(by_id) == {old_handle.active_id, new_handle["active_id"]}, (
        "在途账本应同时有旧、新两条，实际 "
        f"{sorted(by_id)}——begin/settle 并发丢了一条"
    )
    old_record = by_id[old_handle.active_id]
    assert old_record.get("recoveryPhase") == RECOVERY_PHASE_CLOUD_PENDING, (
        f"旧记录没带上 settle 写的恢复相位（丢更新）：{old_record}"
    )
    assert old_record.get("lastFailureDisposition") == DISPOSITION_CLOUD_TRANSIENT, (
        f"旧记录没带上 settle 写的失败判词（丢更新）：{old_record}"
    )

    # ② 队列表：旧票放掉，只剩 begin 新票。
    queue_records = json.loads(ledger.queue_path.read_text(encoding="utf-8"))["records"]
    queue_ids = {record.get("id") for record in queue_records}
    assert queue_ids == {new_handle["queue_id"]}, (
        "队列表末态不对——期望只剩 begin 新票，实际 "
        f"{sorted(str(item) for item in queue_ids)}；"
        f"旧票={old_handle.queue_id!r} 新票={new_handle['queue_id']!r}"
    )

    # ③ 读侧真函数复核（不拿自己解析的 JSON 当唯一结论）。
    active_snapshot = asyncio.run(read_active_generation_ownership(workspace))
    queue_snapshot = asyncio.run(
        read_generation_queue_ownership(
            workspace_base_dir=workspace, queue_root_dir=queue_root
        )
    )
    assert active_snapshot.node_ids == {"node-old", "node-new"}, active_snapshot
    # 队列读侧按记录的 `processId` 判活：begin 是子进程写的，子进程已经退出 ⇒
    # 读侧按死 pid 跳过（`generation_sweep.py` 的既有语义，审计第 5.1 节同句）。
    # 所以这里只断"快照不是 unknown"，票的存在性由上面原始队列表那条断言负责。
    assert queue_snapshot.state == "present", queue_snapshot

    assert not ledger.queue_path.with_name(QUEUE_LOCK_FILE_NAME).exists(), (
        "两进程都跑完后锁文件还留着（没放锁）"
    )
    print(
        "[GLS-RESULT] "
        f"overlap=[{overlap_start:.6f},{overlap_end:.6f}] "
        f"active={sorted(by_id)} queue={sorted(str(item) for item in queue_ids)}"
    )
