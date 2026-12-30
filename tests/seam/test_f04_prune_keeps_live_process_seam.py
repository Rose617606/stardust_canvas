"""F-04 残留：队列僵尸清扫**必须看 processId 死活**，不许只看 `workspaceDir`。

## 问题（问题总表 F-04 残留）

`GenerationLedger.prune_stale_queue_records`（`src/engines/generation_ledger.py`）
当前判僵尸只认两条：`status == "running"` ＋ `workspaceDir` 用 `os.stat` 问出
"不存在"。它**不看 `processId` 是不是还活着**——于是一个活着的任务，只要
`workspaceDir` 一时 stat 不到（临时不可达 / 卸载 / 权限 / 竞态），就会被当成
僵尸删掉：记录没了，任务还在跑，队列与现场从此对不上。

## 本文件钉住的新契约

候选 = `running` ∧ `workspaceDir` 指不到目录 ∧ **`processId` 不是活进程**。

- `q-live`：`processId` = 一个**真活着的子进程**（`subprocess.Popen` 起、
  测试收尾 kill）——必须保留；
- `q-dead`：`processId` = 一个**已退出并回收**的子进程——允许被剪；
- `q-self`：`processId` = `os.getpid()`（网关自己）——必须保留；
- 正控：`workspaceDir` 真实存在时，活/死进程记录**都**保留（现有行为）。

## 为什么用真子进程、不 mock 判活

这条缺陷的判据就是"进程到底还活着没有"——mock 掉判活等于拿 mock 测 mock：
既证明不了生产实现问了系统，也证明不了它对真 PID 的结论。所以这里起真进程、
用真 PID；`canvas.process_status` 的判活结果（本机 Windows 11）作为场景前置断言
写在用例里，结果不对就先红在"场景没搭成"，而不是红在"断言写错"。

## 当前实现下的预期（红）

新契约与现状相反：`q-live` / `q-self` 也会进 `candidates`、确认删除时一起被删。
红点会落在本文件的 `candidates` 断言与盘面断言上；实现修好后转绿。

## 夹具

参照 `tests/server/test_generation_queue_prune_stale.py` 的起栈方式：
`STARDUST_DATA_DIR` 在 `create_app` **之前**设进 tmp（队列根在建 app 时算），
队列文件真落盘到 `<STARDUST_DATA_DIR>/.stardust/generation-queue.json`。记录合
`is_queue_ownership_record`；`workspaceDir` 缺失时**不带**节点 id——读侧对
"有节点 id 却没工作区"的记录判整份 unknown，那会测不到本行为的真路径。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from canvas.generation_sweep import GENERATION_QUEUE_DIR, GENERATION_QUEUE_FILE
from canvas.process_status import (
    PROCESS_STATUS_ALIVE,
    PROCESS_STATUS_DEAD,
    process_status,
)
from engines.generation_ledger import QUEUE_STATUS_RUNNING
from server.app import create_app

QUEUE_ROOT_ENV = "STARDUST_DATA_DIR"
PRUNE_STALE_URL = "/api/generation-queue/prune-stale"

# 活子进程：睡够整个用例的时间（用例本身是毫秒级，60s 留足余量）。
LIVE_CHILD_SCRIPT = "import time; time.sleep(60)"
EXITED_CHILD_SCRIPT = "pass"
CHILD_START_TIMEOUT_SECONDS = 30
CHILD_TERMINATION_TIMEOUT_SECONDS = 10

# 队列记录的固定字段（照现有夹具的取值；只有 id / processId / workspaceDir 随场景变）。
RECORD_MODEL = "MiniMax-H3"
RECORD_BACKEND = "minimax_v3"
RECORD_MEDIA_TYPE = "video"
RECORD_SOURCE = "canvas_group"
RECORD_ENQUEUED_AT_MS = 1_700_000_000_000
RECORD_UPDATED_AT_MS = 1_700_000_000_001

LIVE_RECORD_ID = "q-live"
DEAD_RECORD_ID = "q-dead"
SELF_RECORD_ID = "q-self"


# ── 夹具（起栈方式与 tests/server/test_generation_queue_prune_stale.py 同源）──


@pytest.fixture
def queue_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # 必须在 create_app 之前 setenv：账本的队列根是建 app 时算的。
    root = tmp_path / "hub"
    monkeypatch.setenv(QUEUE_ROOT_ENV, str(root))
    return root


@pytest.fixture
def client(tmp_path: Path, queue_root: Path) -> Iterator[TestClient]:
    app = create_app(tmp_path / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def live_child_process() -> Iterator[subprocess.Popen[bytes]]:
    """一个**真活着**的子进程；收尾 kill 并证明已死（无残留进程）。"""
    process = subprocess.Popen([sys.executable, "-c", LIVE_CHILD_SCRIPT])
    pid = process.pid
    # 场景前置：先证明它此刻真的被判活，后面的"保留"断言才有意义。
    assert process_status(pid) == PROCESS_STATUS_ALIVE, (
        f"活子进程 {pid} 没被判活（process_status={process_status(pid)}）——场景没搭成"
    )
    try:
        yield process
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=CHILD_TERMINATION_TIMEOUT_SECONDS)
        # 收尾哨兵：kill＋wait 之后必须判死；不判死就是残留进程，直接让用例报错。
        status_after_cleanup = process_status(pid)
        assert status_after_cleanup == PROCESS_STATUS_DEAD, (
            f"收尾后子进程 {pid} 仍判 {status_after_cleanup}——有残留进程"
        )
        print(f"[F-04] 子进程 pid={pid} 收尾读数={status_after_cleanup}（无残留）")


@pytest.fixture
def exited_child_pid() -> int:
    """一个**已退出并回收**的子进程 pid；先证明它真的被判死。"""
    process = subprocess.Popen([sys.executable, "-c", EXITED_CHILD_SCRIPT])
    pid = process.pid
    process.wait(timeout=CHILD_START_TIMEOUT_SECONDS)
    status_after_exit = process_status(pid)
    assert status_after_exit == PROCESS_STATUS_DEAD, (
        f"退出的子进程 {pid} 没被判死（process_status={status_after_exit}）——场景没搭成"
    )
    return pid


@pytest.fixture
def real_workspace(tmp_path: Path) -> Iterator[Path]:
    """真实存在的工作区目录；收尾显式删除并证明已删（临时目录不残留）。"""
    workspace = tmp_path / "real-workspace"
    workspace.mkdir()
    yield workspace
    shutil.rmtree(workspace, ignore_errors=True)
    assert not workspace.exists(), f"临时目录没删干净：{workspace}"


# ── 盘面小件 ────────────────────────────────────────────────────────


def queue_file(queue_root: Path) -> Path:
    return queue_root / GENERATION_QUEUE_DIR / GENERATION_QUEUE_FILE


def write_queue(queue_root: Path, records: list[dict[str, Any]]) -> Path:
    path = queue_file(queue_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"schemaVersion": 1, "records": records}), encoding="utf-8"
    )
    return path


def read_queue_ids(queue_root: Path) -> list[str]:
    records = json.loads(queue_file(queue_root).read_text(encoding="utf-8"))["records"]
    return [record["id"] for record in records]


def queue_record(
    *, record_id: str, process_id: int, workspace_dir: Path
) -> dict[str, Any]:
    """一条合 `is_queue_ownership_record` 的 `running` 队列记录。

    ★ 不带节点 id：`workspaceDir` 缺失（场景就是"目录一时 stat 不到"）时，
    带节点 id 会被读侧判整份 unknown（`generation_sweep.read_generation_queue_ownership`），
    写入方 fail-closed，用例就测不到真行为。现有夹具的同一句提醒在这里重写一遍。
    """
    return {
        "id": record_id,
        "model": RECORD_MODEL,
        "backend": RECORD_BACKEND,
        "mediaType": RECORD_MEDIA_TYPE,
        "source": RECORD_SOURCE,
        "status": QUEUE_STATUS_RUNNING,
        "enqueuedAt": RECORD_ENQUEUED_AT_MS,
        "updatedAt": RECORD_UPDATED_AT_MS,
        "processId": process_id,
        "workspaceDir": os.path.abspath(os.fspath(workspace_dir)),
    }


def three_process_scenario(
    *,
    workspace_dir: Path,
    live_pid: int,
    dead_pid: int,
) -> list[dict[str, Any]]:
    """活 / 死 / 网关自己 三条记录（顺序固定，便于断言候选与盘面顺序）。"""
    return [
        queue_record(
            record_id=LIVE_RECORD_ID, process_id=live_pid, workspace_dir=workspace_dir
        ),
        queue_record(
            record_id=DEAD_RECORD_ID, process_id=dead_pid, workspace_dir=workspace_dir
        ),
        queue_record(
            record_id=SELF_RECORD_ID, process_id=os.getpid(), workspace_dir=workspace_dir
        ),
    ]


# ══════════════════════════════════════════════════════════════════
# 新契约（当前实现应红）：活进程不进候选
# ══════════════════════════════════════════════════════════════════


def test_prune_dry_run_只列死进程_活进程与网关自己保留(
    client: TestClient,
    queue_root: Path,
    tmp_path: Path,
    live_child_process: subprocess.Popen[bytes],
    exited_child_pid: int,
) -> None:
    """`workspaceDir` 一时 stat 不到，但进程还活着 ⇒ **不是僵尸**。

    判据：候选只含 `q-dead`，盘面一个字节不动。
    """
    missing_workspace = tmp_path / "gone-workspace"  # 不创建：场景＝目录 stat 不到
    write_queue(
        queue_root,
        three_process_scenario(
            workspace_dir=missing_workspace,
            live_pid=live_child_process.pid,
            dead_pid=exited_child_pid,
        ),
    )

    response = client.post(PRUNE_STALE_URL, json={})

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["dryRun"] is True
    assert body["removed"] == 0
    assert [candidate["id"] for candidate in body["candidates"]] == [DEAD_RECORD_ID], (
        "候选口径错：活进程（q-live / q-self）不许进 candidates，"
        f"实际={[candidate['id'] for candidate in body['candidates']]}"
    )
    # dry-run 不写盘：三条都还在。
    assert read_queue_ids(queue_root) == [
        LIVE_RECORD_ID,
        DEAD_RECORD_ID,
        SELF_RECORD_ID,
    ]


def test_prune_确认删除_只删死进程_活进程留着(
    client: TestClient,
    queue_root: Path,
    tmp_path: Path,
    live_child_process: subprocess.Popen[bytes],
    exited_child_pid: int,
) -> None:
    """`dry_run:false` 也只删 `q-dead`；盘上只剩 `q-live` / `q-self`。"""
    missing_workspace = tmp_path / "gone-workspace"
    write_queue(
        queue_root,
        three_process_scenario(
            workspace_dir=missing_workspace,
            live_pid=live_child_process.pid,
            dead_pid=exited_child_pid,
        ),
    )

    response = client.post(PRUNE_STALE_URL, json={"dry_run": False})

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["dryRun"] is False
    assert [candidate["id"] for candidate in body["candidates"]] == [DEAD_RECORD_ID]
    assert body["removed"] == 1, (
        f"删错了条数：只该删 q-dead，实际 removed={body['removed']}"
    )
    assert read_queue_ids(queue_root) == [LIVE_RECORD_ID, SELF_RECORD_ID], (
        "活进程记录被误删："
        f"盘上剩 {read_queue_ids(queue_root)}（q-live / q-self 必须保留）"
    )


# ══════════════════════════════════════════════════════════════════
# 正控：workspaceDir 真实存在 ⇒ 活/死进程记录都保留（现有行为）
# ══════════════════════════════════════════════════════════════════


def test_workspaceDir存在时活死进程记录都保留(
    client: TestClient,
    queue_root: Path,
    real_workspace: Path,
    live_child_process: subprocess.Popen[bytes],
    exited_child_pid: int,
) -> None:
    """目录在 ⇒ 根本没有"不可用"证据，死进程记录也不在本出口范围内（保守保留）。"""
    write_queue(
        queue_root,
        three_process_scenario(
            workspace_dir=real_workspace,
            live_pid=live_child_process.pid,
            dead_pid=exited_child_pid,
        ),
    )

    response = client.post(PRUNE_STALE_URL, json={"dry_run": False})

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["candidates"] == []
    assert body["removed"] == 0
    assert read_queue_ids(queue_root) == [
        LIVE_RECORD_ID,
        DEAD_RECORD_ID,
        SELF_RECORD_ID,
    ]


# ══════════════════════════════════════════════════════════════════
# 收尾哨兵：活子进程在夹具 teardown 里被杀且判死（无残留进程）
# ══════════════════════════════════════════════════════════════════


def test_收尾哨兵_活子进程当下判活(
    live_child_process: subprocess.Popen[bytes],
) -> None:
    """本用例只证明"夹具里的子进程此刻真的活着"；kill＋判死由夹具收尾断言。"""
    assert process_status(live_child_process.pid) == PROCESS_STATUS_ALIVE
