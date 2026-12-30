r"""队列**结清**（`GenerationLedger.settle`）的两进程并发面。

## 这条证什么 / 不证什么

**证**：两个真 OS 进程同时 `settle` 各自那条生成时，**在途账本与队列表两个文件
都不丢更新**——两个在途记录都带上恢复相位/判词，两条队列票都放掉。

**不证**：
- `begin` 的并发（已有两条：进程内 `test_generation_ledger.py::test_两个begin同时来`
  与真两进程 `test_两个真进程同时begin`）；
- 孤立的锁文件判态（那一族在 `test_generation_ledger.py` 的锁用例里）。

## 为什么另起一条

`begin` 的两进程用例证明的是"写队列表的入口有跨进程互斥"；`settle` 是**另一条写入口**
，它同时改**两个文件**：
`_mark_active_record` 读-改-写在途账本、`_remove_record` 读-改-写队列表。
只测 `begin` 不能替它——两个入口共用的那把 `_queue_lock` 今天在 `settle` 里
（`generation_ledger.py` 的 `settle` 临界区），删掉它本文件必须红。

## 造法（与既有两进程用例同一把尺子）

- 两进程各 `settle` 一条（父进程先 `begin` 两条，把 `LedgerHandle` 交给子进程）；
- 子进程给 `_write` 注入 0.4s 延迟 ⇒ 两进程的"读→改→写"窗口必然重叠；
- ★ **先证两进程区间有交集**，再谈断言有没有牙——没撞上的一跑，绿也不能证明锁有效。
- 头注里那条 0.4s 是硬编码时间窗，是本测试的脆弱点：机器负载高时可能错开 > 0.4s
  ⇒ 重叠断言失败 = 假红，**重跑即可，不要加大延迟**；反向若把延迟调小，可能
  "绿着但没撞上"——上面"先证重叠"那条断言就是挡它的。

## 牙（另行取证，碰生产件要窗口）

把 `generation_ledger.py` 的 `_queue_lock` 改成 no-op（`yield` 即返回）⇒ 两进程各自
读到同一份旧信封、各自写回 ⇒ 在途账本少标一条、队列表残留一条票 ⇒ 本文件红。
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
)

# 子进程里把 `_write` 拉长到 0.4s——让两进程的读-改-写窗口必然重叠。
# ★ 这是测试侧注入，不改生产文件；它不是判据，判据是"两个文件都完整"。
_WRITE_DELAY_SECONDS = 0.4

# 子进程起跑与收尾的上界（秒）。卡住要以断言失败出现，不留给 pytest 挂住。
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


_TWO_PROCESS_SETTLE_SCRIPT = r'''
import asyncio, json, sys, time
from pathlib import Path

workspace = Path(sys.argv[1]); queue_root = Path(sys.argv[2]); tag = sys.argv[3]
barrier = Path(sys.argv[4]); src = sys.argv[5]; handle_payload = json.loads(sys.argv[6])
sys.path.insert(0, src)

from engines.generation_ledger import (
    DISPOSITION_CLOUD_TRANSIENT,
    RECOVERY_PHASE_CLOUD_PENDING,
    GenerationLedger,
    LedgerHandle,
    RecoveryOutcome,
)

# 写盘前延迟（测试侧注入）：两进程的"读-改-写"窗口拉长，必然重叠。
real_write = GenerationLedger._write
def slow_write(self, path, envelope):
    time.sleep(0.4)
    return real_write(self, path, envelope)
GenerationLedger._write = slow_write

async def main():
    ledger = GenerationLedger(workspace_dir=workspace, queue_root_dir=queue_root)
    handle = LedgerHandle(**handle_payload)
    Path(str(barrier) + "-ready-" + tag).write_text("ready", encoding="utf-8")
    while not barrier.exists():
        await asyncio.sleep(0.01)
    started = time.time()
    await ledger.settle(
        handle,
        RecoveryOutcome(
            keep_record=True,
            recovery_phase=RECOVERY_PHASE_CLOUD_PENDING,
            failure_disposition=DISPOSITION_CLOUD_TRANSIENT,
        ),
    )
    ended = time.time()
    print(json.dumps({"tag": tag, "started": started, "ended": ended}), flush=True)

asyncio.run(main())
'''


def _spawn_settle_processes(
    tmp_path: Path, workspace: Path, queue_root: Path, handles: dict[str, Any]
) -> tuple[dict[str, tuple[float, float]], list[dict[str, Any]]]:
    """起两个真进程同时 settle；回（区间读数，子进程回体）。"""
    barrier = tmp_path / "settle-go"
    src = Path(__file__).resolve().parents[2] / "src"
    script = tmp_path / "child-settle.py"
    script.write_text(_TWO_PROCESS_SETTLE_SCRIPT, encoding="utf-8")

    processes: list[tuple[str, subprocess.Popen[str]]] = []
    for tag, handle in handles.items():
        payload = json.dumps(
            {
                "active_id": handle.active_id,
                "queue_id": handle.queue_id,
                "task_id": handle.task_id,
            }
        )
        processes.append(
            (
                tag,
                subprocess.Popen(
                    [
                        sys.executable,
                        str(script),
                        str(workspace),
                        str(queue_root),
                        tag,
                        str(barrier),
                        str(src),
                        payload,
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
    for tag in handles:
        ready = Path(str(barrier) + "-ready-" + tag)
        while not ready.exists():
            assert time.monotonic() < deadline, f"子进程 {tag} 没在超时内报 ready"
            time.sleep(0.01)
    barrier.write_text("go", encoding="utf-8")

    intervals: dict[str, tuple[float, float]] = {}
    failures: list[str] = []
    for tag, process in processes:
        stdout, stderr = process.communicate(timeout=_FINISH_TIMEOUT_SECONDS)
        if process.returncode != 0:
            failures.append(f"子进程 {tag} 退出码 {process.returncode}；stderr:\n{stderr}")
            continue
        for line in stdout.splitlines():
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            if {"tag", "started", "ended"} <= set(payload):
                intervals[tag] = (payload["started"], payload["ended"])
    assert not failures, "\n".join(failures)
    assert set(intervals) == set(handles), f"两进程的起止时刻没都读出来：{intervals}"
    return intervals, []


def test_两个真进程同时settle_在途相位与队列票都不丢(tmp_path: Path) -> None:
    """两进程同时 `settle` 各自那条 ⇒ 两个文件都完整（不丢更新）。

    ★ 绿的前提：两进程的 settle 区间**有交集**（真撞上了）。没有交集 ⇒ 这一跑
    证明不了锁，先在失败信息里把时间戳读出来。
    """
    workspace = tmp_path / "ws"
    queue_root = tmp_path / "hub"

    async def prepare() -> tuple[GenerationLedger, dict[str, Any]]:
        ledger = GenerationLedger(workspace_dir=workspace, queue_root_dir=queue_root)
        first = await ledger.begin(
            media_type="image",
            backend="comfyui",
            model_id="w-a",
            task_id="task-a",
            request=_request("node-a", "a.png"),
        )
        second = await ledger.begin(
            media_type="video",
            backend="comfyui",
            model_id="w-b",
            task_id="task-b",
            request=_request("node-b", "b.mp4"),
        )
        return ledger, {"a": first, "b": second}

    ledger, handles = asyncio.run(prepare())

    intervals, _ = _spawn_settle_processes(tmp_path, workspace, queue_root, handles)

    overlap_start = max(intervals["a"][0], intervals["b"][0])
    overlap_end = min(intervals["a"][1], intervals["b"][1])
    assert overlap_start < overlap_end, (
        "两进程的 settle 区间没有交集——这一跑根本'没撞上'，下面的断言证明不了锁："
        f"{intervals}"
    )

    # ① 在途账本：两条都在，各自带上了恢复相位与判词。
    active_records = json.loads(ledger.active_path.read_text(encoding="utf-8"))["records"]
    by_id = {record["id"]: record for record in active_records}
    assert set(by_id) == {handles["a"].active_id, handles["b"].active_id}, (
        f"在途账本应同时有两条，实际 {sorted(by_id)}——并发 settle 丢了一条"
    )
    for tag, handle in handles.items():
        record = by_id[handle.active_id]
        assert record.get("recoveryPhase") == RECOVERY_PHASE_CLOUD_PENDING, (
            f"{tag} 那条在途记录没带上恢复相位（并发 settle 丢更新）：{record}"
        )
        assert record.get("lastFailureDisposition") == DISPOSITION_CLOUD_TRANSIENT, (
            f"{tag} 那条在途记录没带上失败判词（并发 settle 丢更新）：{record}"
        )

    # ② 队列表：两张票都放掉，一条都不留。
    queue_records = json.loads(ledger.queue_path.read_text(encoding="utf-8"))["records"]
    assert queue_records == [], (
        f"两张队列票应都放掉，实际残留 {queue_records}——并发 settle 丢了一次删除"
    )

    # ③ 再用读侧那两个真函数复核（不拿自己解析的 JSON 当唯一结论）。
    active_snapshot = asyncio.run(read_active_generation_ownership(workspace))
    queue_snapshot = asyncio.run(
        read_generation_queue_ownership(
            workspace_base_dir=workspace, queue_root_dir=queue_root
        )
    )
    assert active_snapshot.node_ids == {"node-a", "node-b"}, active_snapshot
    assert queue_snapshot.node_ids == set(), queue_snapshot
    assert not ledger.queue_path.with_name(QUEUE_LOCK_FILE_NAME).exists(), (
        "两进程都跑完后锁文件还留着（没放锁）"
    )
