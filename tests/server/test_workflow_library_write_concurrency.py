r"""工作流库写入的两进程并发面（D-01 契约哨兵，**已摘 strict xfail**）。

## 这条证什么

**断言**：两个真 OS 进程同时把**同名**工作流导入同一个库目录 ⇒ 两条都得留下
（一条叫 `w.json`、另一条自动退避成 `w-1.json`），**两份内容都各自保留**。

**为什么是两进程**：路由的临界区里**没有 `await`**，单进程事件循环上两笔请求
不会交错；能撞上的只有两个写者进程（今天 8822＋8823 两套网关并存就是实例）。
这正是审计 第五节说的"工作流库单写者假设"。

## D-01：库层修法已落地

`WorkflowLibrary.save`（`src/engines/workflow_library.py`）已按上游 `fs.link`
语义补上原子发布：

1. 内容先写**同目录临时名**（读者看不见），再 `os.link` 到候选名；
   EEXIST＝这个名字被占了 ⇒ 自动退避 `-1`、`-2`…；
   ★ 不能反过来「先占名、后写内容」——并发读者会读到空占位／半截文件
   （D-01 跑 10 次有 4 次红——错在 `list_workflows()` 的 JSON 解码）；
2. 跨卷／不支持硬链接的盘回退 `O_EXCL` 原子建名；
3. 写失败清理**只删自己占的名字**（赢家/旧文件一个字节都不碰）。

**路由已接线**：`import_workflow_route` 现在走
`await asyncio.to_thread(library.save, filename, raw)`；本测试在仓库内两跑均绿。

## 牙（两层，分工不同）

- **本测试**：子进程在 **`WorkflowLibrary.save` 入口**注入 0.4s，让两进程同时站在
  「暂存 → `os.link` 发布」窗口前；先证导入区间有交集、并打印
  `[D01-WC-OVERLAP]` 与注入点，再谈断言。谁把原子发布改回「先 `exists()` 看一眼、
  再写」，两发会同时选中 `w` ⇒ 本测试当场红。
- **更细的一层**在接缝红测 `tests/seam/test_d01_workflow_library_import_race.py`：
  两道 rendezvous（`save` 入口 ＋ 内容写入）＋ `[D01-BARRIER-HIT]`，能证明两发
  真的在窗口会合、且 `os.link` 发布点走到了。变异判据以那条的标记为准。

## 造法

子进程包 **`WorkflowLibrary.save` 入口**睡 0.4s（当前路由的必经点）；**备用**包
`workflows._unique_workflow_id`（只有把路由临时回退成旧查-写实现做变异检查时才会
被调用——当前路由不经过它）。★ 先证两进程区间有交集，再谈断言；输出里的
`[D01-WC-OVERLAP] ... injections=[...]` 是「这一跑真的踩中」的证据。
0.4s 是硬编码时间窗，负载高时可能错开 ⇒ 重叠断言失败＝假红（重跑即可）。
`unique_id_scale` 已由 xfail 改显式 skip 退役（D-07：`_unique_workflow_id`
已无生产调用）；库/路由双常量权威已由 D-08 收成库层单份（路由从
`engines.workflow_library` import）——两笔均不在本测试范围。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

_PAYLOAD_A = b'{"1": {"class_type": "KSampler", "inputs": {"seed": 1}}}'
_PAYLOAD_B = b'{"1": {"class_type": "KSampler", "inputs": {"seed": 2}}}'

_STARTUP_TIMEOUT_SECONDS = 30
_FINISH_TIMEOUT_SECONDS = 60

# 注入窗 0.4s；交集的下限取 0.2s——注入活着时交集≈0.4s，注入死了只有几十毫秒。
# 留一半余量，避免高负载下把"真踩中"误判成假红（既有 docstring 的已知脆弱点）。
_MIN_OVERLAP_SECONDS = 0.2

_TWO_PROCESS_IMPORT_SCRIPT = r'''
import asyncio, io, json, sys, time
from pathlib import Path

workflow_dir = Path(sys.argv[1]); payload_path = Path(sys.argv[2]); tag = sys.argv[3]
barrier = Path(sys.argv[4]); src = sys.argv[5]
sys.path.insert(0, src)

from starlette.datastructures import UploadFile
import server.routers.comfyui_workflows as workflows

# 测试侧注入（当前路径）：在 `WorkflowLibrary.save` 入口停 0.4s，让两进程同时
# 站在「暂存 → os.link 发布」窗口前。`injection` 字段证明这一跑挂的是哪条路径。
from engines.workflow_library import WorkflowLibrary

injection = "none"
_original_save = WorkflowLibrary.save


def slow_save(self, filename, raw):
    global injection
    injection = "save"
    time.sleep(0.4)
    return _original_save(self, filename, raw)


WorkflowLibrary.save = slow_save

# 备用注入：只为「把路由临时回退成旧 exists-then-write」的变异检查而留。
# 旧路由走 `_unique_workflow_id`；当前路由不经过它，正常情况下这条不触发。
_original_unique = workflows._unique_workflow_id


def slow_unique(root, filename):
    global injection
    injection = "unique"
    picked = _original_unique(root, filename)
    time.sleep(0.4)
    return picked


workflows._unique_workflow_id = slow_unique

async def main():
    payload = payload_path.read_bytes()
    upload = UploadFile(file=io.BytesIO(payload), filename="w.json")
    Path(str(barrier) + "-ready-" + tag).write_text("ready", encoding="utf-8")
    while not barrier.exists():
        await asyncio.sleep(0.01)
    started = time.time()
    response = await workflows.import_workflow_route(file=upload)
    ended = time.time()
    print(json.dumps({
        "tag": tag,
        "started": started,
        "ended": ended,
        "status": response.status_code,
        "body": response.body.decode("utf-8"),
        "injection": injection,
    }), flush=True)

asyncio.run(main())
'''


def _run_two_imports(tmp_path: Path, root: Path) -> list[dict[str, Any]]:
    """两进程同时导入同名工作流；回两边的回体结果。"""
    barrier = tmp_path / "import-go"
    src = Path(__file__).resolve().parents[2] / "src"
    script = tmp_path / "child-import.py"
    script.write_text(_TWO_PROCESS_IMPORT_SCRIPT, encoding="utf-8")

    payload_paths = {}
    for tag, payload in (("a", _PAYLOAD_A), ("b", _PAYLOAD_B)):
        payload_path = tmp_path / f"payload-{tag}.json"
        payload_path.write_bytes(payload)
        payload_paths[tag] = payload_path

    environment = dict(os.environ)
    environment["COMFYUI_WORKFLOW_DIR"] = str(root)

    processes: list[tuple[str, subprocess.Popen[str]]] = []
    for tag, payload_path in payload_paths.items():
        processes.append(
            (
                tag,
                subprocess.Popen(
                    [
                        sys.executable,
                        str(script),
                        str(root),
                        str(payload_path),
                        tag,
                        str(barrier),
                        str(src),
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    env=environment,
                ),
            )
        )

    deadline = time.monotonic() + _STARTUP_TIMEOUT_SECONDS
    for tag in payload_paths:
        ready = Path(str(barrier) + "-ready-" + tag)
        while not ready.exists():
            assert time.monotonic() < deadline, f"子进程 {tag} 没在超时内报 ready"
            time.sleep(0.01)
    barrier.write_text("go", encoding="utf-8")

    readings: list[dict[str, Any]] = []
    failures: list[str] = []
    for tag, process in processes:
        stdout, stderr = process.communicate(timeout=_FINISH_TIMEOUT_SECONDS)
        if process.returncode != 0:
            failures.append(f"子进程 {tag} 退出码 {process.returncode}；stderr:\n{stderr}")
            continue
        for line in stdout.splitlines():
            try:
                reading = json.loads(line)
            except json.JSONDecodeError:
                continue
            if {"tag", "started", "ended", "status"} <= set(reading):
                readings.append(reading)
    assert not failures, "\n".join(failures)
    assert len(readings) == 2, f"两进程的读数没都读出来：{readings}"
    return readings


def test_两个真进程同导同名工作流_两条都留下(tmp_path: Path) -> None:
    """两进程同时导入同名工作流 ⇒ 两条都在（`w.json` ＋ `w-1.json`），内容各自保留。"""
    root = tmp_path / "workflows"
    root.mkdir()

    readings = _run_two_imports(tmp_path, root)

    overlap_start = max(reading["started"] for reading in readings)
    overlap_end = min(reading["ended"] for reading in readings)
    overlap_seconds = overlap_end - overlap_start
    injections = sorted({str(reading.get("injection", "none")) for reading in readings})
    print(
        f"[D01-WC-OVERLAP] overlap={overlap_seconds:.3f}s "
        f"start={overlap_start:.3f} end={overlap_end:.3f} injections={injections}"
    )
    assert overlap_start < overlap_end, (
        "两进程的导入区间没有交集——这一跑根本'没撞上'，下面的断言证明不了竞态："
        f"{readings}"
    )
    assert overlap_seconds >= _MIN_OVERLAP_SECONDS, (
        f"两进程的交集只有 {overlap_seconds:.3f}s（下限 {_MIN_OVERLAP_SECONDS}s）——"
        "0.4s 注入窗没有发生（注入点是不是又挂到死路径上了？），本跑的绿没有牙："
        f"{readings}"
    )
    for reading in readings:
        assert reading["status"] == 200, reading

    files = sorted(root.glob("*.json"))
    contents = [path.read_bytes() for path in files]
    assert len(files) == 2, (
        f"两次导入应留下两个文件，实际 {[path.name for path in files]}"
        f"（后写者覆盖了先写者）；回体：{readings}"
    )
    assert set(contents) == {_PAYLOAD_A, _PAYLOAD_B}, (
        "两份内容没有都原样留下——其中一份被覆盖或写坏了；回体："
        f"{readings}"
    )
