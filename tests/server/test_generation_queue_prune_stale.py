"""队列僵尸记录的显式清扫出口：`POST /api/generation-queue/prune-stale`。

## 为什么存在

真机上 `C:\\Users\\<user>\\StardustCanvas\\<内部目录>\\generation-queue.json` 攒了 **1,086 条
`running`**，`workspaceDir` **1086/1086 不存在**。根因是两处叠加：

1. `GenerationQueueService.pruneUnavailableRecords`（产品侧方法，
   可搜片段 `async pruneUnavailableRecords(records) {`）在本仓**只存在于注释里**，
   没实现（`engines/generation_ledger.py` 的模块头"本件不做的"一节）；
2. 既有删除入口都够不着 `running`：`cancel_queued_by_node_id` 只删 `queued`、
   `force-clear` 只清在途账本（`active-generations.json`）。

⇒ **没有任何 API 能删 `running` 的僵尸记录**。本文件钉住新增的显式出口。

## 判据（本文件断言的就是验收口径）

- 能**列出候选**（`dry_run: true`，默认值，不删）；
- 删除后 `GET /api/generation-queue/summary` 的 `running` 归零（当且仅当它们全是僵尸）；
- ★ **不误删**：`workspaceDir` 真实存在的 `running` 记录必须保留；
- 只治 `running`：`queued` 的僵尸**不在本出口的范围**（新增出口不改既有语义）。

## PID 语义（F-04 后）

**活 `processId` 一律保留；死 PID 才是僵尸。** 候选 = `running` ∧ `workspaceDir`
指不到目录 ∧ `processId` 确定已死（契约见 `GenerationLedger.prune_stale_queue_records`
的 docstring）。所以本文件里期望**被剪**的记录必须显式带一个**真实已退出并回收**的
子进程 PID（`dead_process_id` 夹具），期望**保留/正控**的记录带活 PID
（`os.getpid()` 即可）。旧写法拿 `os.getpid()` 当僵尸——F-04 修好后那是假红。

## 夹具

`STARDUST_DATA_DIR` 把队列根指进 tmp（`generation_sweep.default_generation_queue_root`），
`create_app(tmp/canvas.json)` 的 `workspace_dir` 就是 tmp 本身。记录直接写盘——
路线是 `_load_envelope` 的原始读，不经读侧过滤，所以每条记录都必须**合**
`is_queue_ownership_record`（否则 `_assert_writable` 判 unknown、写盘被拒）。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from canvas.generation_sweep import GENERATION_QUEUE_DIR, GENERATION_QUEUE_FILE
from canvas.process_status import PROCESS_STATUS_DEAD, process_status
from server.app import create_app

QUEUE_ROOT_ENV = "STARDUST_DATA_DIR"
PRUNE_STALE_URL = "/api/generation-queue/prune-stale"
SUMMARY_URL = "/api/generation-queue/summary"

# 已退出子进程：只做"起 → 退 → 回收"，给僵尸记录一个**确定已死**的真 PID（F-04）。
EXITED_CHILD_SCRIPT = "pass"
CHILD_EXIT_TIMEOUT_SECONDS = 30

# 响应形状：候选只回运维排查要的几格（`request` 载荷可能很大，不回）。
CANDIDATE_KEYS = [
    "id",
    "model",
    "backend",
    "mediaType",
    "status",
    "workspaceDir",
    "processId",
    "enqueuedAt",
    "updatedAt",
]


# ── 夹具 ────────────────────────────────────────────────────────────


@pytest.fixture
def queue_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # 必须在 create_app 之前 setenv：账本的队列根是建 app 时算的。
    root = tmp_path / "hub"
    monkeypatch.setenv(QUEUE_ROOT_ENV, str(root))
    return root


@pytest.fixture
def client(tmp_path: Path, queue_root: Path) -> TestClient:
    app = create_app(tmp_path / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


def spawn_exited_process_id() -> int:
    """起一个真子进程、等它退出并回收，返回一个**确定已死**的 PID。

    ★ F-04 后**活 `processId` 一律保留；死 PID 才是僵尸**。先证明这个号真的判死，
    后面的"被剪"断言才有意义——否则红在"场景没搭成"，而不是红在契约上。
    """
    process = subprocess.Popen([sys.executable, "-c", EXITED_CHILD_SCRIPT])
    pid = process.pid
    process.wait(timeout=CHILD_EXIT_TIMEOUT_SECONDS)
    status = process_status(pid)
    assert status == PROCESS_STATUS_DEAD, (
        f"子进程 {pid} 退出并回收后仍判 {status}——死 PID 场景没搭成"
    )
    return pid


@pytest.fixture
def dead_process_id() -> int:
    """每个用例现起一个真死号——不复用，缩短"死号被系统复用"的窗口。"""
    return spawn_exited_process_id()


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
    *,
    record_id: str,
    status: str,
    workspace_dir: Path | str | None,
    node_id: str | None = None,
    process_id: int | None = None,
) -> dict[str, Any]:
    """一条合 `is_queue_ownership_record` 的队列记录。

    ★ F-04 后**活 `processId` 一律保留；死 PID 才是僵尸**。`process_id` 缺省用一个
    真实已退出并回收的子进程 PID（僵尸语义）；期望**保留/正控**的记录必须显式传活号
    （本文件用 `os.getpid()`）。

    ★ `workspaceDir` 缺省时**不能**带节点 id：读侧对"有节点 id 却没工作区"的记录
    判整份 unknown（`generation_sweep.read_generation_queue_ownership`），写入方
    会 fail-closed 拒绝改盘——那会让本文件的用例测不到真行为。
    """
    record: dict[str, Any] = {
        "id": record_id,
        "model": "MiniMax-H3",
        "backend": "minimax_v3",
        "mediaType": "video",
        "source": "canvas_group",
        "status": status,
        "enqueuedAt": 1_700_000_000_000,
        "updatedAt": 1_700_000_000_001,
        "processId": spawn_exited_process_id() if process_id is None else process_id,
    }
    if workspace_dir is not None:
        record["workspaceDir"] = (
            workspace_dir
            if isinstance(workspace_dir, str)
            else os.path.abspath(os.fspath(workspace_dir))
        )
    if node_id is not None:
        record["replaceNodeId"] = node_id
    return record


def summary(client: TestClient) -> dict[str, Any]:
    response = client.get(SUMMARY_URL)
    assert response.status_code == 200, response.text
    return response.json()


# ══════════════════════════════════════════════════════════════════
# dry-run：先看，不删
# ══════════════════════════════════════════════════════════════════


def test_prune_stale_dry_run_列出候选但不删(
    client: TestClient, queue_root: Path, tmp_path: Path, dead_process_id: int
) -> None:
    """候选 = `running` ＋ `workspaceDir` 缺失 ＋ **进程确定已死**；真目录 / `queued` / 缺字段 / 相对路径都保留。

    `dry_run` 省略时**默认 dry-run**（安全默认：误发一次空 body 不会删东西）。
    """
    real_workspace = tmp_path / "real-workspace"
    real_workspace.mkdir()
    missing_workspace = tmp_path / "gone-workspace"  # 不创建
    write_queue(
        queue_root,
        [
            queue_record(
                record_id="q-real",
                status="running",
                workspace_dir=real_workspace,
                node_id="n-real",
                process_id=os.getpid(),
            ),
            queue_record(
                record_id="q-zombie",
                status="running",
                workspace_dir=missing_workspace,
                node_id="n-zombie",
                process_id=dead_process_id,
            ),
            queue_record(
                record_id="q-queued-zombie",
                status="queued",
                workspace_dir=missing_workspace,
                node_id="n-queued-zombie",
                process_id=dead_process_id,
            ),
            # 缺 `workspaceDir`：无法证明目录不存在，保留（保守）。
            queue_record(
                record_id="q-no-workspace",
                status="running",
                workspace_dir=None,
                process_id=os.getpid(),
            ),
            # 相对路径：根不确定，保留（保守）——本仓写入方恒写绝对路径。
            queue_record(
                record_id="q-relative",
                status="running",
                workspace_dir="relative/workspace",
                node_id="n-relative",
                process_id=os.getpid(),
            ),
        ],
    )

    response = client.post(PRUNE_STALE_URL, json={})

    assert response.status_code == 201, response.text
    body = response.json()
    assert list(body.keys()) == ["ok", "dryRun", "candidates", "removed"]
    assert body["ok"] is True
    assert body["dryRun"] is True
    assert body["removed"] == 0
    assert [candidate["id"] for candidate in body["candidates"]] == ["q-zombie"]
    assert list(body["candidates"][0].keys()) == CANDIDATE_KEYS
    assert body["candidates"][0]["workspaceDir"] == os.path.abspath(
        os.fspath(missing_workspace)
    )
    # 盘面一个字节都没动
    assert read_queue_ids(queue_root) == [
        "q-real",
        "q-zombie",
        "q-queued-zombie",
        "q-no-workspace",
        "q-relative",
    ]


# ══════════════════════════════════════════════════════════════════
# 确认删除：只删假目录那几条
# ══════════════════════════════════════════════════════════════════


def test_prune_stale_确认删除_只删假目录_真目录保留(
    client: TestClient, queue_root: Path, tmp_path: Path, dead_process_id: int
) -> None:
    real_workspace = tmp_path / "real-workspace"
    real_workspace.mkdir()
    missing_workspace = tmp_path / "gone-workspace"
    write_queue(
        queue_root,
        [
            queue_record(
                record_id="q-real",
                status="running",
                workspace_dir=real_workspace,
                node_id="n-real",
                process_id=os.getpid(),
            ),
            queue_record(
                record_id="q-zombie",
                status="running",
                workspace_dir=missing_workspace,
                node_id="n-zombie",
                process_id=dead_process_id,
            ),
            queue_record(
                record_id="q-queued-zombie",
                status="queued",
                workspace_dir=missing_workspace,
                node_id="n-queued-zombie",
                process_id=dead_process_id,
            ),
        ],
    )

    response = client.post(PRUNE_STALE_URL, json={"dry_run": False})

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["dryRun"] is False
    assert body["removed"] == 1
    assert [candidate["id"] for candidate in body["candidates"]] == ["q-zombie"]
    # ★ 真目录那条、以及 queued（不在本出口范围）都还在
    assert read_queue_ids(queue_root) == ["q-real", "q-queued-zombie"]


def test_prune_stale_删除后汇总running归零(
    client: TestClient, queue_root: Path, tmp_path: Path, dead_process_id: int
) -> None:
    """验收口径：全是僵尸时，删完 `GET summary` 的 running **与盘面**都必须归零。

    ★ P-377：前置 "before" 必须**读盘**（`read_queue_ids`），不能拿 `GET summary`
    当 before——P-344 后汇总路由自己会先剪死进程票再计数，这两条死 PID 的
    `running` 在汇总面恒为 0，用例会红在前提上而不是契约上。

    ★ 删后同时验汇总与盘面：只看汇总归零分不清"真被删了"和"只是汇总面剪掉了"。
    """
    missing_workspace = tmp_path / "gone-workspace"
    write_queue(
        queue_root,
        [
            queue_record(
                record_id="q-zombie-1",
                status="running",
                workspace_dir=missing_workspace,
                node_id="n-1",
                process_id=dead_process_id,
            ),
            queue_record(
                record_id="q-zombie-2",
                status="running",
                workspace_dir=missing_workspace,
                node_id="n-2",
                process_id=dead_process_id,
            ),
        ],
    )
    assert read_queue_ids(queue_root) == ["q-zombie-1", "q-zombie-2"]

    response = client.post(PRUNE_STALE_URL, json={"dry_run": False})

    assert response.status_code == 201, response.text
    assert response.json()["removed"] == 2
    after = summary(client)
    assert after["running"] == 0, f"running 没归零：{after}"
    assert after["total"] == 0
    assert read_queue_ids(queue_root) == [], "盘面没归零：僵尸记录还留在队列文件里"


def test_prune_stale_无候选不写盘(
    client: TestClient, queue_root: Path, tmp_path: Path
) -> None:
    """一条候选都没有 ⇒ `removed=0`，且**不写盘**（文件字节不变）。"""
    real_workspace = tmp_path / "real-workspace"
    real_workspace.mkdir()
    path = write_queue(
        queue_root,
        [
            queue_record(
                record_id="q-real",
                status="running",
                workspace_dir=real_workspace,
                node_id="n-real",
                process_id=os.getpid(),
            )
        ],
    )
    before = path.read_bytes()

    response = client.post(PRUNE_STALE_URL, json={"dry_run": False})

    assert response.status_code == 201, response.text
    assert response.json()["removed"] == 0
    assert response.json()["candidates"] == []
    assert path.read_bytes() == before, "没有候选却改写了盘面"


def test_prune_stale_非法dry_run_400(client: TestClient, queue_root: Path) -> None:
    """`dry_run` 给了但不是布尔 ⇒ 400（外部输入先校验，不按 JS 真值猜）。"""
    write_queue(queue_root, [])

    response = client.post(PRUNE_STALE_URL, json={"dry_run": "false"})

    assert response.status_code == 400, response.text
    assert response.json()["code"] == "INVALID_REQUEST"
