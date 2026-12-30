r"""D-07：工作流建名的**阻塞 I/O 规模**哨兵——**死函数，D-07 退役**（2026-10-19）。

## 现状：本件测的函数已无生产调用——不再以 strict xfail 假装缺口

`server.routers.comfyui_workflows._unique_workflow_id` 今天**没有生产调用**：
`import_workflow_route` 在 D-01（2026-10-19）已改走 `WorkflowLibrary.save` 的
「暂存件 → `os.link` 原子发布」。原 `xfail(strict=True)` 记的是"逐候选
`Path.exists()` 的线性探测"，但那段实现已经不在发布路径上——继续挂 xfail 等于
把一条**已退役的缺口**当活账记。

## 处置：显式 skip（D-07 退役）

二选一取「保留函数 ＋ 显式 skip」：`_unique_workflow_id` 仍被
`tests/server/test_workflow_library_write_concurrency.py` 的**早期实现变异注入**
引用（该文件归测试线、本件只读不改），删函数会连带要求改它；同时函数在
`comfyui_workflows.py` 里占一段被坐标引用的行号区间。所以函数留在原地，本件
改为显式 skip：不再跑、也不再假装"今天会红"。

**建名规模的活保证移到哪了**：

- `WorkflowLibrary.save` 的 `os.link`／`O_EXCL` 建名循环**不调 `Path.exists()`**
  （`src/engines/workflow_library.py` 的 `_claim_unique_workflow_file`）；
- 接缝红测 `tests/seam/test_d01_workflow_library_import_race.py` 用两个真进程钉
  「两发都进发布窗口、`os.link` 发布点真的走到」（`[D01-BARRIER-HIT] … publish=link`）；
- 两进程并发哨兵 `tests/server/test_workflow_library_write_concurrency.py`。

## 保留的历史记录（不再是当前缺口）

`_unique_workflow_id` 曾逐个候选做 `(root / candidate).exists()`，最多
`MAX_UNIQUE_WORKFLOW_INDEX + 1 = 10000` 次**同步 stat**。实测（2026-10-18，本机）：
1000 个候选 ⇒ `Path.exists` **1001 次**、耗时约 0.07s；2000 个 ⇒ 2001 次、约 0.14s。

## 判据（若将来函数重新投产，本件改回正常用例）

- `_MAX_EXISTS_PROBES = 2`：原子建名/一次枚举 = 0；给"先试原名"的快路径留 1 格
  ＋1 格余量。**与候选数无关**是本判据的实质；
- `_MAX_ELAPSED_SECONDS = 5.0`：只作记录面，挡的是"修完之后反而慢一个数量级"的
  回归。真正会红的是探测次数；
- `_SCALE_CANDIDATES = 2000`：小于上限 9999，保证必须扫穿 2000 个候选；同时把
  造盘成本压在可接受范围（2000 个小文件）。

## 覆盖率声明

本件只测 `_unique_workflow_id` 这一条纯函数，不测路由编排；路由层"先算名、
再 `write_bytes`"的另一个洞（D-01 的查-写竞态）在
`tests/server/test_workflow_library_write_concurrency.py` 里另有哨兵。
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from server.routers.comfyui_workflows import (
    MAX_UNIQUE_WORKFLOW_INDEX,
    _unique_workflow_id,
)

#: 造多少个同名候选。小于上限 ⇒ 今天一定会扫穿全部候选（不会提前命中空位）。
_SCALE_CANDIDATES = 2000

#: 建名对**候选数量**的探测次数上限（常数，不随候选数增长）。
#: 依据见模块头注"阈值依据"：原子建名/一次枚举 = 0；给快路径留 1 格＋1 格余量。
_MAX_EXISTS_PROBES = 2

#: 宽松耗时上限（秒）：只挡"修完慢一个数量级"的回归，不作主判据。
_MAX_ELAPSED_SECONDS = 5.0


def _prepopulate(root: Path, count: int) -> None:
    """摆 `w.json`、`w-1.json` … `w-{count-1}.json`，让第一个空位是 `w-{count}`。"""
    for index in range(count):
        name = "w.json" if index == 0 else f"w-{index}.json"
        (root / name).write_bytes(b"{}")


def _count_exists_probes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """把 `Path.exists` 换成会计数的替身；回一个"每次探测的候选名"列表。"""
    real_exists = Path.exists
    probes: list[str] = []

    def counting_exists(self: Path) -> bool:
        probes.append(self.name)
        return real_exists(self)

    monkeypatch.setattr(Path, "exists", counting_exists)
    return probes


@pytest.mark.skip(
    reason=(
        "D-07 退役（2026-10-19）：_unique_workflow_id 已无生产调用，路由改走 "
        "WorkflowLibrary.save 的 os.link 原子发布；本件不再以 strict xfail 记账。"
        "函数保留是因为测试线 owns 的并发哨兵仍引用它做早期实现变异注入。"
    ),
)
def test_建名对候选数只做常数次存在性探测(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """历史断言（已 skip）：2000 个候选 ⇒ 探测次数 ≤ 2（当时 2001）、耗时 ≤ 5s。"""
    root = tmp_path / "workflows"
    root.mkdir()
    _prepopulate(root, _SCALE_CANDIDATES)
    # 保证本跑确实落在"要扫很多候选"的那一格（上限没被改小到提前命中）。
    assert _SCALE_CANDIDATES < MAX_UNIQUE_WORKFLOW_INDEX

    probes = _count_exists_probes(monkeypatch)
    started = time.perf_counter()
    picked = _unique_workflow_id(root, "w.json")
    elapsed = time.perf_counter() - started

    assert picked == f"w-{_SCALE_CANDIDATES}", (
        f"空位应是 w-{_SCALE_CANDIDATES}，实际 {picked!r}"
    )
    assert elapsed <= _MAX_ELAPSED_SECONDS, (
        f"建名耗时 {elapsed:.3f}s 超过 {_MAX_ELAPSED_SECONDS}s（记录面回归）"
    )
    assert len(probes) <= _MAX_EXISTS_PROBES, (
        f"{_SCALE_CANDIDATES} 个候选触发了 {len(probes)} 次 Path.exists —— "
        f"探测次数随候选数增长（D-07 的历史阻塞 I/O 最坏点）；"
        f"若函数重新投产，改成原子建名（os.link）或一次目录枚举后本断言才该转绿"
    )
