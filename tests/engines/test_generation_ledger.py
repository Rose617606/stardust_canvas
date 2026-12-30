r"""生成账本的两个写入方（`src/engines/generation_ledger.py`）——契约测试。

## 这一件在链上的位置

画布按一下 → `canvas.group_execution` → **`engines/comfyui_engine`** → 发活成功那一刻
**写账本**、收活终态那一刻**清自己那条** → 读侧（`canvas/generation_sweep.py` 的
`read_active_generation_ownership` / `read_generation_queue_ownership`）拿它判"谁在跑"。

## 两个文件与它们各自的本仓位置（★ 路径不是猜的）

| 文件 | 落点 | 我们这一侧 | 本仓 |
|---|---|---|---|
| 在途账本 | `<工作区根>/.stardust/active-generations.json` | `generation_sweep.py` | `filePath()`  |
| 队列表 | `<队列根>/.stardust/generation-queue.json` | `generation_sweep.py` | `generationQueueRoot()`＝`STARDUST_DATA_DIR`（缺位才 `~/StardustCanvas`）、`QUEUE_DIR_NAME`/`QUEUE_FILE_NAME` |

★ **两个根不一样**：在途账本随工作区，队列表是**进程级全局**（`~/StardustCanvas`）——
所以同一个工作区的两条记录住在相隔很远的两棵树下，写的时候各写各的。

## 期望值从哪来（每一格都有位置，复核岗拿位置对照）

| 这一段 | 出处 |
|---|---|
| 两条记录**必须过读侧那两个 `is_*` 判据**（★ 判据复用，不另写一套） | `canvas/generation_sweep.py`（`is_queue_ownership_record`）、`:328-371`（`is_active_ownership_record`）；本仓 ／ |
| 在途记录的形状（`id = mediaType:taskId`、`attempts: 0`、`recoveryPhase: "cloud_pending"`） | `makeRecord`  |
| 队列表记录的形状（`{id, model, backend, mediaType, source, workspaceDir, replaceNodeId, request?, status, enqueuedAt, updatedAt, processId}`） | `acquire` 里那条 `record`  |
| `source` 怎么定（`source_tool === "canvas_execute_group"` ⇒ `canvas_group`，否则 `unknown`） | `resolveGenerationQueueSource`  |
| 清自己那条＝按 id 过滤（不碰别人的） | `remove(id)` ／`release(id)`  |
| 信封（`schemaVersion` ＋ `records`） | 读侧 `generation_sweep.py`／`:455-458`；本仓 `ACTIVE_GENERATIONS_SCHEMA_VERSION = 2`、`GENERATION_QUEUE_SCHEMA_VERSION = 1` |
| 原子替换（临时文件 ＋ fsync ＋ rename） | `atomicWriteJson`→ 本仓既有骨架 `canvas/durable_write.py`（`replace_durably`） |
| 跨进程锁（锁文件装 pid、staleMs 30s、50ms 重试、10s 超时、判态**三态**：活着等／死了打破／问不出死活按 mtime） | `processStatus`  ＋ `tryAcquireLock`  ＋ `withFileLock`  |
| 账本坏了**拒绝写入**（不覆盖证据） | `writeFile` 的 `refusing destructive overwrite` |

## 本模块的判据一律走**读侧那两个真函数**

`read_active_generation_ownership` / `read_generation_queue_ownership` 是本文件的考官：
写完读一遍、判 `state`、判 `node_ids`。**不自己解析那份 JSON 当结论**（除了专门钉信封
形状的那一条）——用实现自己的解析器判实现，等于拿被测对象当考官。

## 硬规矩：不碰真机的 `~/StardustCanvas`

队列根**一律**显式指到 `tmp_path`（读侧那条注入点就是为这个留的，
`generation_sweep.py` 的差异登记）。
"""

from __future__ import annotations

import asyncio
import ctypes
import errno
import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from canvas.asset_center.paths import STARDUST_DATA_DIR_ENV
from canvas import process_status as process_status_module
from canvas.generation_sweep import (
    ACTIVE_GENERATIONS_FILE,
    GENERATION_QUEUE_DIR,
    GENERATION_QUEUE_FILE,
    read_active_generation_ownership,
    read_generation_queue_ownership,
)
from engines import generation_ledger as ledger_module
from engines.generation_ledger import (
    DISPOSITION_LOCAL_TRANSIENT,
    DISPOSITION_UNKNOWN_AFTER_SUBMIT,
    RECOVERY_PHASE_CLOUD_PENDING,
    RECOVERY_PHASE_LOCAL_MATERIALIZATION_PENDING,
    GenerationLedger,
    GenerationLedgerError,
    RecoveryOutcome,
    resolve_generation_queue_source,
)

# ── 夹具与帮手 ──────────────────────────────────────────────────────────

_TASK_ID = "p-9f8e7d"
_REPLACE_NODE_ID = "node-42"

# Windows 的 ERROR_INVALID_HANDLE：测试里用来造 OpenProcess 的"其它错误"
# （既不是 5=无权打开，也不是 87=号不存在 ⇒ 产品必须留痕并按"活"处置）。
_WINERROR_INVALID_HANDLE = 6


@pytest.fixture
def workspace_dir(tmp_path: Path) -> Path:
    return tmp_path / "ws"


@pytest.fixture
def queue_root(tmp_path: Path) -> Path:
    return tmp_path / "hub"


@pytest.fixture
def ledger(workspace_dir: Path, queue_root: Path) -> GenerationLedger:
    return GenerationLedger(workspace_dir=workspace_dir, queue_root_dir=queue_root)


def _request(**overrides: Any) -> dict[str, Any]:
    """一份最省的生成载荷（形状照 `group_execution.py` 的 image 那一路）。"""
    request: dict[str, Any] = {
        "backend": "comfyui",
        "model_id": "w1",
        "prompt": "画一只猫",
        "replace_node_id": _REPLACE_NODE_ID,
        "source_tool": "canvas_execute_group",
        "filename": "cat.png",
    }
    request.update(overrides)
    return request


async def _begin(ledger: GenerationLedger, **overrides: Any) -> Any:
    kwargs: dict[str, Any] = {
        "media_type": "image",
        "backend": "comfyui",
        "model_id": "w1",
        "task_id": _TASK_ID,
        "request": _request(),
    }
    kwargs.update(overrides)
    return await ledger.begin(**kwargs)


async def _read(
    ledger: GenerationLedger, workspace_dir: Path, queue_root: Path
) -> tuple[Any, Any]:
    """走**读侧那两个真函数**（本文件的考官）。"""
    active = await read_active_generation_ownership(workspace_dir)
    queue = await read_generation_queue_ownership(
        workspace_base_dir=workspace_dir, queue_root_dir=queue_root
    )
    return active, queue


def _records(path: Path) -> list[Any]:
    return json.loads(path.read_text(encoding="utf-8"))["records"]


def _foreign_active_record(node_id: str = "someone-else") -> dict[str, Any]:
    """**别人**写的一条在途记录（过 `is_active_ownership_record`；形状照 `makeRecord`）。"""
    now = time.time() * 1000
    return {
        "schemaVersion": 2,
        "id": f"video:other-task-{node_id}",
        "mediaType": "video",
        "backend": "comfyui",
        "taskId": f"other-task-{node_id}",
        "request": {"replace_node_id": node_id},
        "startedAt": now,
        "updatedAt": now,
        "attempts": 0,
        "recoveryPhase": "cloud_pending",
    }


def _foreign_queue_record(node_id: str = "someone-else") -> dict[str, Any]:
    """**别人**写的一条队列表记录（过 `is_queue_ownership_record`）。"""
    now = time.time() * 1000
    return {
        "id": f"foreign-{node_id}",
        "model": "w1",
        "backend": "comfyui",
        "mediaType": "video",
        "source": "canvas_group",
        "workspaceDir": "",
        "replaceNodeId": node_id,
        "status": "running",
        "enqueuedAt": now,
        "updatedAt": now,
        "processId": os.getpid(),
    }


def _seed_foreign(ledger: GenerationLedger, node_id: str = "someone-else") -> None:
    """把"别人的两条记录"先摆进两个文件（每一步都要能证明**只动自己那条**）。"""
    ledger.active_path.parent.mkdir(parents=True, exist_ok=True)
    ledger.active_path.write_text(
        json.dumps(
            {
                "schemaVersion": 2,
                "records": [_foreign_active_record(node_id)],
                "cancelTombstones": [],
                "turnHandoffMarkers": [],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    ledger.queue_path.parent.mkdir(parents=True, exist_ok=True)
    queue_record = _foreign_queue_record(node_id)
    queue_record["workspaceDir"] = os.path.abspath(ledger.workspace_dir)
    ledger.queue_path.write_text(
        json.dumps(
            {"schemaVersion": 1, "records": [queue_record]}, ensure_ascii=False, indent=2
        ),
        encoding="utf-8",
    )


async def test_在途账本读目录级_新目录存在时不读旧目录(
    workspace_dir: Path,
) -> None:
    """阶段 B 口径：两代并存时在途账本只读新目录，旧目录同名文件不可见。"""
    legacy_dir = workspace_dir / ".old-internal"
    legacy_dir.mkdir(parents=True)
    (legacy_dir / ACTIVE_GENERATIONS_FILE).write_text(
        json.dumps(
            {
                "schemaVersion": 2,
                "records": [_foreign_active_record("legacy-only-node")],
                "cancelTombstones": [],
                "turnHandoffMarkers": [],
            }
        ),
        encoding="utf-8",
    )
    (workspace_dir / ".stardust").mkdir()
    snapshot = await read_active_generation_ownership(workspace_dir)
    assert snapshot.state == "absent"
    assert snapshot.node_ids == set()


async def test_队列表只读当前代_旧票不参与(queue_root: Path, workspace_dir: Path) -> None:
    """全局队列只读 `.stardust/`：其它内部目录队列里的在跑记录不再参与判定。"""
    records: dict[str, Any] = {}
    for directory_name, node_id in ((".old-internal", "retired-node"), (".stardust", "new-node")):
        record = _foreign_queue_record(node_id)
        record["workspaceDir"] = os.path.abspath(workspace_dir)
        directory = queue_root / directory_name
        directory.mkdir(parents=True)
        (directory / GENERATION_QUEUE_FILE).write_text(
            json.dumps({"schemaVersion": 1, "records": [record]}),
            encoding="utf-8",
        )
        records[directory_name] = node_id

    snapshot = await read_generation_queue_ownership(
        workspace_base_dir=workspace_dir, queue_root_dir=queue_root
    )
    assert snapshot.state == "present"
    assert snapshot.node_ids == {records[".stardust"]}


# ── 1. 落点与信封（★ 两个根不一样）──────────────────────────────────────


def test_两个落点_与读侧两个位置一致(ledger: GenerationLedger, workspace_dir: Path, queue_root: Path) -> None:
    """在途账本在**工作区**下、队列表在**队列根**下——两棵树，别写成一棵。"""
    assert ledger.active_path == workspace_dir / GENERATION_QUEUE_DIR / ACTIVE_GENERATIONS_FILE
    assert ledger.queue_path == queue_root / GENERATION_QUEUE_DIR / GENERATION_QUEUE_FILE


def test_账本读写路径分流_读目录级写跟开关(
    workspace_dir: Path, queue_root: Path
) -> None:
    """阶段 B 守护：两代并存时读路径取新目录，写路径仍跟当前写开关。"""
    (workspace_dir / ".old-internal").mkdir(parents=True)
    (workspace_dir / ".stardust").mkdir()
    (queue_root / ".old-internal").mkdir(parents=True)
    (queue_root / ".stardust").mkdir()
    ledger = GenerationLedger(workspace_dir=workspace_dir, queue_root_dir=queue_root)
    assert ledger.active_read_path == (
        workspace_dir / ".stardust" / ACTIVE_GENERATIONS_FILE
    )
    assert ledger.active_path == (
        workspace_dir / GENERATION_QUEUE_DIR / ACTIVE_GENERATIONS_FILE
    )
    assert ledger.queue_read_path == (
        queue_root / ".stardust" / GENERATION_QUEUE_FILE
    )
    assert ledger.queue_path == queue_root / GENERATION_QUEUE_DIR / GENERATION_QUEUE_FILE


def test_队列根不传_用默认队列根(workspace_dir: Path) -> None:
    """本仓 `generationQueueRoot()` 的后半支 ＝ `path.join(homedir(), "StardustCanvas")`
。"""
    from canvas.generation_sweep import default_generation_queue_root

    assert GenerationLedger(workspace_dir=workspace_dir).queue_root_dir == (
        default_generation_queue_root()
    )


def test_队列根缺省也认STARDUST_DATA_DIR(
    workspace_dir: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """★ 写侧缺省**继承读侧那个口子**：`generationQueueRoot()` 先看 `STARDUST_DATA_DIR`
，没配才落 `~/StardustCanvas`。

    Why 非钉不可：写侧与读侧共用同一个函数（`generation_ledger` 从 `generation_sweep`
    import），所以"只认后半支"时两边会**一致地错**——将来按本仓用 `STARDUST_DATA_DIR`
    挪数据根，两份快照会一起跑到旧根上，看着自洽、实则与真机对不上。
    """
    monkeypatch.setenv(STARDUST_DATA_DIR_ENV, str(tmp_path / "data"))

    assert GenerationLedger(workspace_dir=workspace_dir).queue_root_dir == Path(tmp_path / "data")

    monkeypatch.setenv(STARDUST_DATA_DIR_ENV, "  ")  # trim 之后是空 ⇒ 当没配
    assert GenerationLedger(workspace_dir=workspace_dir).queue_root_dir == (
        Path(Path.home(), "StardustCanvas")
    )


def test_工作区根不给_当场报错() -> None:
    """漏传工作区根要在**装线期**炸（工程规范底线第 5 条），不是等第一次写账本。"""
    with pytest.raises(ValueError) as caught:
        GenerationLedger(workspace_dir=None)  # type: ignore[arg-type]
    assert ".stardust" not in str(caught.value)


# ── 2. begin：两条记录都写下来（★ 判据复用读侧那两个 is_*）──────────────


async def test_begin_两个文件各写一条_且过读侧判据(
    ledger: GenerationLedger, workspace_dir: Path, queue_root: Path
) -> None:
    """★ 本件的核心判据：**读侧那两个真函数**认得出我们自己写的那两条。

    读侧对"有一条不合判据"的处置是**整份快照 → unknown**（`generation_sweep.py`、
    `:463-464`）——所以写入方必须拿**同一个**判据先自查，否则一份错记录会让整个工作区
    的孤儿清扫停摆（fail-closed，谁都不清）。
    """
    handle = await _begin(ledger)

    active, queue = await _read(ledger, workspace_dir, queue_root)
    assert active.state == "present"
    assert queue.state == "present"
    # 两条记录都把"这个节点归我"说清楚了（读侧按 request.replace_node_id / replaceNodeId 收）
    assert _REPLACE_NODE_ID in active.node_ids
    assert _REPLACE_NODE_ID in queue.node_ids
    # 身份按 id 对得上（清的时候就是按这两个 id 清）
    assert [owner.task_id for owner in active.owners] == [_TASK_ID]
    assert handle.active_id == f"image:{_TASK_ID}"
    assert handle.queue_id and handle.queue_id != handle.active_id


async def test_begin_信封与记录字段逐项一致(
    ledger: GenerationLedger, workspace_dir: Path, queue_root: Path
) -> None:
    """信封 `{schemaVersion, records}` ＋ 两条记录的必填格。"""
    from canvas.generation_sweep import (
        is_active_ownership_record,
        is_queue_ownership_record,
    )

    await _begin(ledger)

    active_file = json.loads(ledger.active_path.read_text(encoding="utf-8"))
    assert active_file["schemaVersion"] == 2
    assert active_file["cancelTombstones"] == []
    assert active_file["turnHandoffMarkers"] == []
    queue_file = json.loads(ledger.queue_path.read_text(encoding="utf-8"))
    assert queue_file["schemaVersion"] == 1

    (active_record,) = active_file["records"]
    (queue_record,) = queue_file["records"]
    assert is_active_ownership_record(active_record), active_record
    assert is_queue_ownership_record(queue_record), queue_record
    assert active_record["id"] == f"image:{_TASK_ID}"
    assert active_record["taskId"] == _TASK_ID
    assert active_record["mediaType"] == "image"
    assert active_record["backend"] == "comfyui"
    assert active_record["attempts"] == 0
    assert active_record["recoveryPhase"] == "cloud_pending"
    # 载荷原样带上
    assert active_record["request"]["prompt"] == "画一只猫"
    assert active_record["request"]["replace_node_id"] == _REPLACE_NODE_ID

    assert queue_record["model"] == "w1"
    assert queue_record["source"] == "canvas_group"
    assert queue_record["status"] == "running"
    assert queue_record["replaceNodeId"] == _REPLACE_NODE_ID
    # ★ 队列表记录**必须**带工作区根：读侧对"有节点 id 却没工作区"的那条直接判 unknown
    # （`generation_sweep.py`，fail-closed）
    assert queue_record["workspaceDir"] == os.path.abspath(workspace_dir)
    assert queue_record["processId"] == os.getpid()


async def test_begin_目录不存在会建(ledger: GenerationLedger) -> None:
    """两个 `.stardust` 目录都是写的时候建的。"""
    assert not ledger.active_path.parent.exists()
    assert not ledger.queue_path.parent.exists()
    await _begin(ledger)
    assert ledger.active_path.is_file()
    assert ledger.queue_path.is_file()


async def test_begin_媒体类型不认识_盘上不留一个字节(ledger: GenerationLedger) -> None:
    """写不了**合判据**的记录就不写：盘上留一条坏记录会让整份快照变 unknown（见上一条）。"""
    with pytest.raises(GenerationLedgerError):
        await _begin(ledger, media_type="hologram")
    assert not ledger.active_path.exists()
    assert not ledger.queue_path.exists()


async def test_begin_拒text_判词说的是本件写的三族(ledger: GenerationLedger) -> None:
    """★ 复核 §三第 6 条：判词说的是「**本件写的**三族」，不是「读侧认得的」三族。

    读侧 `is_active_ownership_record`（`generation_sweep.py`）对在途那条其实收**四族**
    （含 `text`）——写入方拒 `text` 是**有意的收窄**（引擎三个入口各一族，`text` 归文本引擎），
    判词原先把这件事说反了（写成"读侧认得的三族"）。说反的代价：下一个人照判词去改读侧，
    把 `text` 从在途判据里摘掉，整份快照就会因为文本引擎写的那条记录变 unknown。
    """
    with pytest.raises(GenerationLedgerError) as excinfo:
        await _begin(ledger, media_type="text")

    message = str(excinfo.value)
    assert "本件写的三族" in message
    assert "四族" in message and "text" in message
    assert not ledger.active_path.exists()  # 拒了就是一个字节都不写
    assert not ledger.queue_path.exists()


async def test_begin_在途那条按id就地覆盖_队列那条每次一张票(ledger: GenerationLedger) -> None:
    """两条记录的**键不一样**，所以"同一次生成写两遍"的结果也不一样：

    - 在途那条：`id = mediaType:taskId` ⇒ **就地覆盖**（本仓 `upsert` 的 `findIndex`，
      ），不会叠成两条；
    - 队列表那条：本仓每次 `acquire` 都是一张**新 uuid** 的票
      ⇒ 两条就是我方写了两张票。★ 这要求调用方把 handle **成对**收口（引擎那一侧
      就是"发活后 begin、出口 finish"），不然会留一张没人认领的票。

    ★ 与读侧无关：读侧收节点 id 用的是**集合**（`snapshot.node_ids.update`），
    两条票去重后还是同一个节点。
    """
    await _begin(ledger)
    await _begin(ledger)
    assert len(_records(ledger.active_path)) == 1
    assert len(_records(ledger.queue_path)) == 2
    # 两张票的 id 必须**不同**（同一张票写两遍会被 upsert 并成一条，那就不是两张票了）
    assert len({record["id"] for record in _records(ledger.queue_path)}) == 2


# ── 3. finish：只清自己那条 ─────────────────────────────────────────────


async def test_finish_只清自己那条_别人的记录留着(
    ledger: GenerationLedger, workspace_dir: Path, queue_root: Path
) -> None:
    """`remove(id)`／`release(id)` 都是**按 id 过滤**——不许整表清空。"""
    _seed_foreign(ledger)
    handle = await _begin(ledger)
    assert len(_records(ledger.active_path)) == 2

    await ledger.finish(handle)

    assert [record["id"] for record in _records(ledger.active_path)] == [
        _foreign_active_record()["id"]
    ]
    assert [record["id"] for record in _records(ledger.queue_path)] == [
        _foreign_queue_record()["id"]
    ]
    active, queue = await _read(ledger, workspace_dir, queue_root)
    assert active.state == "present" and queue.state == "present"
    assert "someone-else" in active.node_ids
    assert _REPLACE_NODE_ID not in active.node_ids


async def test_finish_文件不在_不报错(ledger: GenerationLedger) -> None:
    """清一条本就不在的记录＝无事发生（本仓 `next.length === file.records.length` 时直接返回）。"""
    handle = await _begin(ledger)
    ledger.active_path.unlink()
    ledger.queue_path.unlink()
    await ledger.finish(handle)


async def test_finish_清到自己那条之后_读侧回absent(
    ledger: GenerationLedger, workspace_dir: Path, queue_root: Path
) -> None:
    """两个文件里的记录都空了以后，读侧那两份快照回到"没有人在跑"。"""
    handle = await _begin(ledger)
    await ledger.finish(handle)
    active, queue = await _read(ledger, workspace_dir, queue_root)
    assert active.state == "present" and active.node_ids == set()
    assert queue.state == "present" and queue.node_ids == set()


async def test_finish_先清在途_后清队列表_残留留在会自愈的那一侧(
    ledger: GenerationLedger,
    workspace_dir: Path,
    queue_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """★ 次序有牙（复核的突变 X01 指出：把两处对调，0 红 ⇒ 声明过的"有意选"没人守）。

    砸掉"清队列表"那一步：**在途那条已经清了**（清它那一步在砸掉的那一步**之前**），
    只剩队列那张票。把两处对调，本条就红（在途那条还在盘上）。

    Why 这个方向（模块头注声明的"有意选"）：在途那条**没人替我们清**——读侧不按 pid
    清它，只有队列表那条会被死 pid 跳过（`generation_sweep.py`）⇒ 残留要留在
    **会自愈**的那一侧。反过来则在盘上留一条永远"有人在跑"的在途记录，它挡的是清扫。
    """
    _seed_foreign(ledger)
    handle = await _begin(ledger)
    real_remove = ledger._remove_record

    def _boom_on_queue(path: Path, *, schema_version: int, record_id: str) -> bool:
        if path == ledger.queue_path:
            raise GenerationLedgerError("队列表写不进去（测试里故意砸的）")
        return real_remove(path, schema_version=schema_version, record_id=record_id)

    monkeypatch.setattr(ledger, "_remove_record", _boom_on_queue)

    with pytest.raises(GenerationLedgerError):
        await ledger.finish(handle)

    # ① 在途那条（我们那条）已经清了，别人的留着
    assert [record["id"] for record in _records(ledger.active_path)] == [
        _foreign_active_record()["id"]
    ]
    active, queue = await _read(ledger, workspace_dir, queue_root)
    assert active.node_ids == {"someone-else"}
    # ② 队列表那张票还在（砸的就是它那一步）——残留落在会自愈的那一侧
    assert handle.queue_id in [record["id"] for record in _records(ledger.queue_path)]
    assert queue.node_ids == {"someone-else", _REPLACE_NODE_ID}


# ── 4. 账本坏了：拒绝写入，一个字节都不动 ───────────────────────────────


@pytest.mark.parametrize("which", ["active", "queue"], ids=["在途账本坏", "队列表坏"])
async def test_账本坏了_拒绝写入并原样留着(
    ledger: GenerationLedger, which: str
) -> None:
    """★ 写不进去的时候**不许覆盖**：那是现场证据。

    本仓同一处置：`writeFile` 见状态未知直接抛（`refusing destructive overwrite`，
    ）。另一条路
    本件**不做**——它要拿内存里的"上一份好状态"重建，本仓没有那份状态。
    """
    ledger.active_path.parent.mkdir(parents=True, exist_ok=True)
    ledger.queue_path.parent.mkdir(parents=True, exist_ok=True)
    broken = ledger.active_path if which == "active" else ledger.queue_path
    broken.write_text("{ 这不是 JSON", encoding="utf-8")
    before = broken.read_bytes()

    with pytest.raises(GenerationLedgerError):
        await _begin(ledger)

    assert broken.read_bytes() == before
    # 另一份也不许动：两个文件是**先读后写**，坏消息在写之前就已定案
    other = ledger.queue_path if which == "active" else ledger.active_path
    assert not other.exists()


@pytest.mark.parametrize("which", ["active", "queue"])
async def test_别人的记录有一条不合判据_也拒绝写入(
    ledger: GenerationLedger, which: str
) -> None:
    """读侧见「一条不合判据」就判整份 unknown ⇒ 写入方照同一条尺子：这时也不写。

    ★ **两份文件都要测**：判据复用是**两处**（`_assert_writable` 对在途账本、队列表各查
    一次），只测在途那一份的话，队列表那半边的闸被拆掉也无人过问（突变台账 M23 就活过
    一轮，所以才补这一格）。这里喂的是**能解析成 JSON、但有记录不合判据**的那一格——
    它专门把两道防线分开：`_load_envelope`（只在解析失败时拦）拦不住它，
    只有"读侧判 unknown 就不写"拦得住。
    """
    _seed_foreign(ledger)
    target = ledger.active_path if which == "active" else ledger.queue_path
    other = ledger.queue_path if which == "active" else ledger.active_path
    payload = json.loads(target.read_text(encoding="utf-8"))
    payload["records"].append({"id": "坏了"})
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    before = target.read_bytes()
    other_before = other.read_bytes()

    with pytest.raises(GenerationLedgerError):
        await _begin(ledger)

    assert target.read_bytes() == before
    # 另一份也不许动：坏消息在写任何一个文件之前就已定案
    assert other.read_bytes() == other_before


# ── 5. 原子替换与跨进程锁（并发策略见模块头注）───────────────────────────


async def test_替换失败_旧文件原样_自己的记录也不留(
    ledger: GenerationLedger, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ 半截不许留：写第二条（在途账本）失败时，把先写下的那条队列记录**收回来**。

    判据分两头：旧文件字节不变（原子替换没落地），队列表里也不留我们那条
    （否则那个节点永远被"我们"占着，读侧再也不放它）。
    """
    _seed_foreign(ledger)
    before = ledger.active_path.read_bytes()
    real_replace = os.replace

    def _fail_on_active(source: Any, destination: Any, *args: Any, **kwargs: Any) -> None:
        if str(destination).endswith(ACTIVE_GENERATIONS_FILE):
            raise OSError(errno.ENOSPC, "磁盘满了（测试里造的）")
        real_replace(source, destination, *args, **kwargs)

    monkeypatch.setattr(os, "replace", _fail_on_active)

    with pytest.raises(GenerationLedgerError):
        await _begin(ledger)

    assert ledger.active_path.read_bytes() == before
    assert [record["id"] for record in _records(ledger.queue_path)] == [
        _foreign_queue_record()["id"]
    ]


async def test_锁文件被活进程占着_超时报错且不写(
    ledger: GenerationLedger, monkeypatch: pytest.MonkeyPatch
) -> None:
    """锁文件里是**活着的** pid ⇒ 等到超时也不抢，且一个文件都不碰。

    ★ "活进程"必须是**真子进程**，不许再拿 `os.getpid()` 顶（P-74）：
    Windows 上 `signal.CTRL_C_EVENT == 0`，而 `os.kill(pid, 0)` 走的是
    `GenerateConsoleCtrlEvent`——拿**跑测试的这个进程**的 pid 去问死活，等于把
    Ctrl-C 打回 pytest 自身：整目录跑到这一格必 `KeyboardInterrupt`，门禁失明。
    Why 真子进程能钉住同一条契约：锁文件里装的是**另一个活进程**的 pid（形状与
    "别人正握着锁"完全一致），产品侧照常走 `_process_status`；我们在测试侧只用
    `proc.poll() is None` 判活，**不对任何 pid 调 `os.kill`**。清理走
    `terminate()/kill()` ＋ `wait()`，不给下一轮留孤儿进程。
    """
    # Windows 上让子进程当**自己的进程组组长**（`CREATE_NEW_PROCESS_GROUP`）：
    # `os.kill(pid, 0)` 在 Windows 的控制台信号语义里要一个有效的组号；组长 pid
    # 就是组号，产品侧才稳定看到 `alive`（而不是因组号无效折成 `unknown`）。
    # POSIX 上 `creationflags` 必须为 0。
    creationflags = (
        subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
    )
    process = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        creationflags=creationflags,
    )
    try:
        assert process.poll() is None, "探针子进程没起来——'活 pid' 这个前置不成立"
        ledger.queue_path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = ledger.queue_path.with_name(ledger_module.QUEUE_LOCK_FILE_NAME)
        lock_path.write_text(f"{process.pid}\n", encoding="utf-8")
        monkeypatch.setattr(ledger_module, "LOCK_RETRY_TIMEOUT_MS", 200)
        monkeypatch.setattr(ledger_module, "LOCK_RETRY_INTERVAL_MS", 20)

        with pytest.raises(GenerationLedgerError):
            await _begin(ledger)

        assert not ledger.active_path.exists()
        assert not ledger.queue_path.exists()
        # 别人的锁不许删；且"别人"全程活着（否则上面那条超时可能只是撞了 unknown/陈旧）
        assert lock_path.read_text(encoding="utf-8") == f"{process.pid}\n"
        assert process.poll() is None, "探针子进程中途死了——'活进程占着'这一跑没成立"
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)


async def test_锁文件是死进程_打破它继续(
    ledger: GenerationLedger, monkeypatch: pytest.MonkeyPatch
) -> None:
    """装着一个**不存在**的 pid 的锁 ⇒ 当死锁打破（本仓 `processStatus === "dead"`）。"""
    ledger.queue_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = ledger.queue_path.with_name(ledger_module.QUEUE_LOCK_FILE_NAME)
    lock_path.write_text("4000001\n", encoding="utf-8")
    monkeypatch.setattr(ledger_module, "LOCK_RETRY_TIMEOUT_MS", 200)

    await _begin(ledger)

    assert ledger.queue_path.is_file()
    assert not lock_path.exists()  # 写完自己那把锁要放掉


async def test_锁文件内容不是pid_陈旧了才打破(
    ledger: GenerationLedger, monkeypatch: pytest.MonkeyPatch
) -> None:
    """内容不是 pid 时按 mtime 判陈旧（本仓那一支 `Date.now() - mtimeMs < staleMs`）。"""
    ledger.queue_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = ledger.queue_path.with_name(ledger_module.QUEUE_LOCK_FILE_NAME)
    lock_path.write_text("这不是 pid", encoding="utf-8")
    monkeypatch.setattr(ledger_module, "LOCK_RETRY_TIMEOUT_MS", 150)
    monkeypatch.setattr(ledger_module, "LOCK_RETRY_INTERVAL_MS", 20)
    monkeypatch.setattr(ledger_module, "LOCK_STALE_MS", 60_000)

    with pytest.raises(GenerationLedgerError):
        await _begin(ledger)

    stale_at = time.time() - 120
    os.utime(lock_path, (stale_at, stale_at))
    await _begin(ledger)
    assert ledger.queue_path.is_file()


class _UnqueryableOs:
    """`os` 的替身（POSIX 判活路径）：`kill` 换成"问不出来"（EPERM/EACCES 那类）。

    ★ Windows 分支已不走 `os.kill`（P-74 改 kernel32），那份"问不出死活"由
    `_windows_process_status` 的注入承担（见 `test_锁文件问不出死活…`）。

    Why 换**共享判活模块**（`canvas.process_status`）命名空间里那一个 `os` 名字、
    而不是 `monkeypatch.setattr(os, "kill", …)`：后者改的是**全局** os 模块（本进程里
    别人调的 `os.kill` 也一起被换掉）；这里只让判活实现看见的那一个换掉。
    """

    def __init__(self, real: Any) -> None:
        self._real = real

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)

    def kill(self, pid: int, signal_number: int) -> None:
        raise PermissionError(errno.EACCES, "问不出来（测试里造的）")


async def test_锁文件问不出死活_按mtime判_新锁不动_陈旧了才打破(
    ledger: GenerationLedger, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ 第三态 `unknown`：问不出死亡活的 pid **不许当场打破**。

    本仓 `processStatus`三态：`alive` / `dead`（`err.code === "ESRCH"`）
    / `unknown`（其余错误）；`unknown` 在 `tryAcquireLock` 里落到 **mtime** 那一格
：新锁尊重到 `staleMs` 才可能删，老过 `staleMs` 才真删。

    Why 这条命门值得钉：把 `unknown` 塌成 `dead` 的后果是**删掉别人正握着的锁**
    （"活着但发不了信号"⇒ 任何 `OSError` ⇒ 当场删），两个进程就同时写队列表。
    读侧那个两态 `_is_process_alive` 是**对的**（本仓内嵌的那个也只有两态，
：跳过死 pid 是安全的）——三态是**锁这一侧**独有的要求。

    ★ 注入点按平台分：POSIX 换 `os.kill` 成"问不出来"；Windows 分支已不走 `os.kill`
    （P-74：改 kernel32），且合法 pid 只落 alive/dead 两态（`unknown` 只留给越界 pid），
    所以在**平台探针**那一格注入第三态——被钉的契约（unknown ⇒ 只按 mtime 判）不变。
    """
    ledger.queue_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = ledger.queue_path.with_name(ledger_module.QUEUE_LOCK_FILE_NAME)
    lock_path.write_text("4000001\n", encoding="utf-8")
    monkeypatch.setattr(ledger_module, "LOCK_RETRY_TIMEOUT_MS", 150)
    monkeypatch.setattr(ledger_module, "LOCK_RETRY_INTERVAL_MS", 20)
    monkeypatch.setattr(ledger_module, "LOCK_STALE_MS", 60_000)
    if sys.platform == "win32":
        monkeypatch.setattr(
            process_status_module,
            "_windows_process_status",
            lambda _pid: ledger_module.PROCESS_STATUS_UNKNOWN,
        )
    else:
        monkeypatch.setattr(process_status_module, "os", _UnqueryableOs(os))

    with pytest.raises(GenerationLedgerError):  # 新锁：问不出死活也不许删，等到超时
        await _begin(ledger)
    assert lock_path.read_text(encoding="utf-8") == "4000001\n"

    stale_at = time.time() - 120
    os.utime(lock_path, (stale_at, stale_at))
    await _begin(ledger)  # 老过 staleMs：这时才打破
    assert ledger.queue_path.is_file()
    assert not lock_path.exists()  # 写完自己那把锁要放掉


async def test_锁文件里的pid大到问不了_按mtime判_且不裸抛(
    ledger: GenerationLedger, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """★ `unknown` 的另一条来路：号**大到问都问不出去**。

    本仓 `processStatus`那支自带 catch-all、**永不抛**——Node 对超范围
    的 pid 抛的是 `ERR_OUT_OF_RANGE`（RangeError），`err.code !== "ESRCH"` ⇒ **`unknown`**
    ⇒ 照样落到 mtime 那一格。
    - POSIX：`os.kill(99999999999999999999, 0)` 抛 `OverflowError`
      （`Python int too large to convert to C int`），`_process_status` 当场折成 unknown。
    - Windows：产品在进 ctypes **之前**做范围闸（ctypes 对超范围 int 会静默截断，
      实测 `2**32 + <活 pid>` 真能打开那个活进程），同样折成 unknown ＋ 留痕。

    Why 这条值得钉：`OverflowError` 既不是 `GenerationLedgerError`、也没日志，会从
    `_break_stale_lock` 一路穿到调用方——"盘上有一个坏字节的锁文件"变成"整个 `begin` 崩掉"，
    而正确处置只是"问不出死活、按 mtime 判"。
    """
    ledger.queue_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = ledger.queue_path.with_name(ledger_module.QUEUE_LOCK_FILE_NAME)
    lock_path.write_text("99999999999999999999\n", encoding="utf-8")
    monkeypatch.setattr(ledger_module, "LOCK_RETRY_TIMEOUT_MS", 150)
    monkeypatch.setattr(ledger_module, "LOCK_RETRY_INTERVAL_MS", 20)
    monkeypatch.setattr(ledger_module, "LOCK_STALE_MS", 60_000)

    with caplog.at_level("WARNING"):
        with pytest.raises(GenerationLedgerError):  # 新锁：问不出死活也不许删，等到超时
            await _begin(ledger)
    assert lock_path.read_text(encoding="utf-8") == "99999999999999999999\n"  # 别人的锁不许删
    # 不许静默失败：问不出来要留痕，且判词说实话（"问不出死活"，不是"死"）。
    assert [record for record in caplog.records if "问不出死活" in record.getMessage()] != []

    stale_at = time.time() - 120
    os.utime(lock_path, (stale_at, stale_at))
    await _begin(ledger)  # 老过 staleMs：这时才打破
    assert ledger.queue_path.is_file()
    assert not lock_path.exists()  # 写完自己那把锁要放掉


# ── P-74：Windows 判活走 kernel32，不再调 os.kill ────────────────────────


@pytest.mark.skipif(sys.platform != "win32", reason="P-74 的 Windows 分支专属")
def test_Windows判活不调os_kill_且真子进程判活(
    os_kill_tripwire: Any,
) -> None:
    """★ 断言必须能**真红**（不是 grep 源码）：产品若退回 `os.kill(pid, 0)`，
    这里的 tripwire 当场抛 `AssertionError`，且 `kill_calls` 会留下记录。

    tripwire 夹具在 `tests/conftest.py`：只换 `canvas.process_status` 命名空间
    里的 `os`（三处调用方共用）。
    """
    process = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
    )
    try:
        assert process.poll() is None, "探针子进程没起来"
        assert (
            ledger_module._process_status(process.pid)
            == ledger_module.PROCESS_STATUS_ALIVE
        )
        assert os_kill_tripwire.kill_calls == []  # 一次都没调
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)


@pytest.mark.skipif(sys.platform != "win32", reason="P-74 的 Windows 分支专属")
def test_Windows判活_opener错误码_87死_5活_其它活且留痕(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """OpenProcess 返回值语义（e1 钉死）：87 ⇒ dead；5 ⇒ alive；其它 ⇒ alive ＋ 日志。"""
    # 87（从未分配过的号）：真实调用，dead
    assert ledger_module._process_status(4000001) == ledger_module.PROCESS_STATUS_DEAD

    class _AccessDeniedKernel32:
        """5 = ERROR_ACCESS_DENIED：存在但无权打开（如 System 进程）⇒ 必须判活。"""

        def OpenProcess(self, access: int, inherit: bool, pid: int) -> int:
            ctypes.set_last_error(process_status_module.ERROR_ACCESS_DENIED_WINERROR)
            return 0

    monkeypatch.setattr(process_status_module, "_kernel32", _AccessDeniedKernel32())
    assert ledger_module._process_status(4321) == ledger_module.PROCESS_STATUS_ALIVE

    class _OtherErrorKernel32:
        """其它错误：产品必须留痕，并按安全方向判活。"""

        def OpenProcess(self, access: int, inherit: bool, pid: int) -> int:
            ctypes.set_last_error(_WINERROR_INVALID_HANDLE)
            return 0

    monkeypatch.setattr(process_status_module, "_kernel32", _OtherErrorKernel32())
    with caplog.at_level("WARNING"):
        assert ledger_module._process_status(4321) == ledger_module.PROCESS_STATUS_ALIVE
    assert [record for record in caplog.records if "按「活着」处置" in record.getMessage()]


@pytest.mark.skipif(sys.platform != "win32", reason="P-74 的 Windows 分支专属")
def test_Windows判活_GetExitCodeProcess失败_按活处置且句柄成对关闭(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """拿不到退出码 ⇒ 留痕＋按活；成功打开过的句柄必须 CloseHandle（异常路径也成对）。"""
    closed: list[Any] = []
    handle = object()

    class _ExitCodeFailsKernel32:
        def OpenProcess(self, access: int, inherit: bool, pid: int) -> Any:
            return handle

        def GetExitCodeProcess(self, handle_arg: Any, pointer: Any) -> int:
            ctypes.set_last_error(_WINERROR_INVALID_HANDLE)
            return 0

        def CloseHandle(self, handle_arg: Any) -> int:
            closed.append(handle_arg)
            return 1

    monkeypatch.setattr(process_status_module, "_kernel32", _ExitCodeFailsKernel32())
    with caplog.at_level("WARNING"):
        assert ledger_module._process_status(4321) == ledger_module.PROCESS_STATUS_ALIVE
    assert closed == [handle]
    assert [
        record
        for record in caplog.records
        if "GetExitCodeProcess 失败" in record.getMessage()
    ]


@pytest.mark.skipif(sys.platform != "win32", reason="P-74 的 Windows 分支专属")
def test_Windows判活_非法pid一步都不进ctypes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """pid≤0 / 非整数 / 超 DWORD ⇒ 折成 unknown（问不出死活），**不许进 ctypes**。

    Why 这条是命门：ctypes 对超范围 int 会静默截断（实测 `2**32 + <活 pid>` 真能
    打开那个活进程）——不拦就会把"坏锁文件里的天文数字"问成某个活进程。
    """

    class _ForbiddenKernel32:
        def OpenProcess(self, *args: Any) -> Any:
            raise AssertionError("非法 pid 不许进 ctypes（P-74）")

    monkeypatch.setattr(process_status_module, "_kernel32", _ForbiddenKernel32())
    for bad_pid in (0, -1, 2**32, 2**32 + 12345, True, "4000001", None):
        assert (
            ledger_module._process_status(bad_pid)  # type: ignore[arg-type]
            == ledger_module.PROCESS_STATUS_UNKNOWN
        )


async def test_两个begin同时来_两条都在_不互相盖(
    ledger: GenerationLedger, workspace_dir: Path, queue_root: Path
) -> None:
    """★ 并发策略里"进程内那一半"的验收：读-改-写整段串行（本仓是 `writeChain`，
     的 `withFileLock` 只挡跨进程）。"""
    await asyncio.gather(
        _begin(ledger, task_id="p-1", request=_request(replace_node_id="node-1")),
        _begin(ledger, task_id="p-2", request=_request(replace_node_id="node-2")),
    )
    assert sorted(record["taskId"] for record in _records(ledger.active_path)) == ["p-1", "p-2"]
    assert len(_records(ledger.queue_path)) == 2
    active, queue = await _read(ledger, workspace_dir, queue_root)
    assert active.node_ids == {"node-1", "node-2"}
    assert queue.node_ids == {"node-1", "node-2"}


# ── 6. 队列表的 source 那一格（照 `resolveGenerationQueueSource`）───────


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"source_tool": "canvas_execute_group"}, "canvas_group"),
        ({"source_tool": "something_else"}, "unknown"),
        ({}, "unknown"),
        (None, "unknown"),
    ],
    ids=["画布群组", "别的来源", "没给来源工具", "载荷整个没给"],
)
def test_来源不认识就写unknown(payload: Any, expected: str) -> None:
    """：只有 `canvas_execute_group` 认得出，其余一律 `unknown`
    （本仓那一支要看 `getRequestSource()`，本仓没有那个宿主——同 `placeholder_lifecycle`
    的先例，落 `unknown`）。"""
    assert resolve_generation_queue_source(payload) == expected


async def test_来源那一格落进记录里(ledger: GenerationLedger) -> None:
    await _begin(ledger, request=_request(source_tool="别的"))
    (record,) = _records(ledger.queue_path)
    assert record["source"] == "unknown"


# ── 7. 发活前的预检──────────

# 本仓三件事、次序保留：冲刷写链 → `readFile()` 判 unknown → `mkdir(recursive)` ＋
# `access(W_OK)`。三件都收在同一个函数里，调用点在**云端提交之前那一句**
#，不过就抛 ⇒ 上层折成 `RECORD_PREFLIGHT_FAILED`（HTTP 503）。


async def test_预检_盘面干净就放行_并把两个目录建出来(ledger: GenerationLedger) -> None:
    """放行那一格：两个 `.stardust` 目录**建出来**且都可写，但一个记录都不写。

    Why 建目录算预检的一部分：目录不存在时第一次写要靠它建；而"建得出来"≠"写得进去"
    （只读盘 / 只读目录），这两件要在**发活之前**就知道——发完活才发现写不进去，
    云端那笔算力已经花掉了（本仓把 `mkdir` 与 `access(W_OK)` 都放在这道闸里）。
    """
    assert not ledger.active_path.parent.exists()
    assert not ledger.queue_path.parent.exists()

    await ledger.assert_ready_for_submit()

    assert ledger.active_path.parent.is_dir()
    assert ledger.queue_path.parent.is_dir()
    # 预检只读盘面 ＋ 建目录：发活还没发生，一个记录都不许写
    assert not ledger.active_path.exists()
    assert not ledger.queue_path.exists()


@pytest.mark.parametrize("which", ["active", "queue"], ids=["在途账本unknown", "队列表unknown"])
async def test_预检_任一份盘面unknown就拒发(ledger: GenerationLedger, which: str) -> None:
    """★ 本条的判据就是本仓那句话：`Active generation ledger state is unknown; refusing cloud submit`。

    两份都要测（判据复用是两处，同 `test_别人的记录有一条不合判据_也拒绝写入`）。
    这里喂的是**能解析成 JSON、但有记录不合判据**的那一格：`_load_envelope` 那条路
    （只在解析失败时拦）拦不住它，只有"读侧判 unknown 就不发活"拦得住。
    """
    _seed_foreign(ledger)
    target = ledger.active_path if which == "active" else ledger.queue_path
    payload = json.loads(target.read_text(encoding="utf-8"))
    payload["records"].append({"id": "坏了"})
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    with pytest.raises(GenerationLedgerError):
        await ledger.assert_ready_for_submit()


async def test_预检_目录不可写也拒发(
    ledger: GenerationLedger, monkeypatch: pytest.MonkeyPatch
) -> None:
    """可写性那一格（本仓 `access(dir, W_OK)`）：目录在、写不进去 ⇒ 现在就说。"""
    real_access = os.access

    def _deny_queue_dir(path: Any, mode: int, **kwargs: Any) -> bool:
        if os.fspath(path) == os.fspath(ledger.queue_path.parent) and mode == os.W_OK:
            return False
        return real_access(path, mode, **kwargs)

    monkeypatch.setattr(os, "access", _deny_queue_dir)

    with pytest.raises(GenerationLedgerError):
        await ledger.assert_ready_for_submit()


# ── 8. settle：终态收口——**留**（并标相位）还是**清** ────────────────────

# 判词表逐格照 `decideGenerationRecovery`：留着的那几格必须落在
# 读侧收的三个 `recoveryPhase` 与四个 `lastFailureDisposition` 里，落错了整份快照
# 变 unknown（`generation_sweep.py`）。
# 本仓落盘那一句：`updateRecoveryState(id, {recoveryPhase, lastFailureDisposition, lastErrorCode})`
#；队列那张票**一律放掉**（`ticket.release()` 在 `finally` 里，
# ）。


def _kept(
    *,
    recovery_phase: str = RECOVERY_PHASE_LOCAL_MATERIALIZATION_PENDING,
    failure_disposition: str = DISPOSITION_LOCAL_TRANSIENT,
    error_code: str = "canvas-write-failed",
) -> RecoveryOutcome:
    return RecoveryOutcome(
        keep_record=True,
        recovery_phase=recovery_phase,
        failure_disposition=failure_disposition,
        error_code=error_code,
    )


@pytest.mark.parametrize(
    ("recovery_phase", "failure_disposition"),
    [
        (RECOVERY_PHASE_LOCAL_MATERIALIZATION_PENDING, DISPOSITION_LOCAL_TRANSIENT),
        (RECOVERY_PHASE_CLOUD_PENDING, DISPOSITION_UNKNOWN_AFTER_SUBMIT),
    ],
    ids=["本地物化没落地", "云端可能还在跑"],
)
async def test_settle_留_在途那条标相位_队列那张票放掉(
    ledger: GenerationLedger,
    workspace_dir: Path,
    queue_root: Path,
    recovery_phase: str,
    failure_disposition: str,
) -> None:
    """★ 本条的钉子：**留**的那一格要把相位与判词写进在途那条记录，队列那张票照放。

    本仓三处同形：

    - 表：`result.ok || failureDisposition === "local_transient"`
      ⇒ `{keepRecord: true, recoveryPhase: "local_materialization_pending",
      failureDisposition: "local_transient"}`；`cloud_transient || unknown_after_submit`
      ⇒ `{keepRecord: true, recoveryPhase: "cloud_pending", failureDisposition}`；
    - 判词怎么来的：`assetRecorded = !materializationFailed && filled === outputPaths.length`，
      没记上就**强制** `failureDisposition: "local_transient"`；
    - 落到盘上：`updateRecoveryState(记录.id, {recoveryPhase, lastFailureDisposition,
      ...lastErrorCode})`。

    ★ **队列那张票与在途那条的留/清无关**：本仓 `ticket.release()` 在 `finally` 里
。两张票是两件事——一张说"这个节点归我"
    （留着＝清扫别动它），一张说"我占着一个并发槽"（跑完就得还回去）。
    """
    _seed_foreign(ledger)
    handle = await _begin(ledger)

    await ledger.settle(
        handle,
        _kept(recovery_phase=recovery_phase, failure_disposition=failure_disposition),
    )

    # ① 在途那条：还在、读侧认得出（**说明标完相位仍合判据**）、相位与判词照写
    active, queue = await _read(ledger, workspace_dir, queue_root)
    assert active.state == "present"
    assert _REPLACE_NODE_ID in active.node_ids
    assert "someone-else" in active.node_ids  # 别人的记录一个字节都没动
    record = next(item for item in _records(ledger.active_path) if item["id"] == handle.active_id)
    assert record["recoveryPhase"] == recovery_phase
    assert record["lastFailureDisposition"] == failure_disposition
    assert record["lastErrorCode"] == "canvas-write-failed"
    assert isinstance(record["lastFailureAt"], (int, float)) and record["lastFailureAt"] > 0
    # ② 队列那张票：放掉了（我们那条不在了，别人的还在）
    assert queue.state == "present"
    assert queue.node_ids == {"someone-else"}
    assert [item["id"] for item in _records(ledger.queue_path)] == [
        _foreign_queue_record()["id"]
    ]


async def test_settle_不保留_等价于清两条(
    ledger: GenerationLedger, workspace_dir: Path, queue_root: Path
) -> None:
    """`keepRecord: false` 那一格（表的其余出口）＝ 清两条，与 `finish` 同一处置。"""
    handle = await _begin(ledger)

    await ledger.settle(handle, RecoveryOutcome(keep_record=False))

    active, queue = await _read(ledger, workspace_dir, queue_root)
    assert active.state == "present" and active.node_ids == set()
    assert queue.state == "present" and queue.node_ids == set()


async def test_settle_在途那条不在_不凭空造只留痕(
    ledger: GenerationLedger, caplog: pytest.LogCaptureFixture
) -> None:
    """记录被人清掉之后才来收口：**不造**一条出来（那等于把"谁在跑"编出来），只留痕。

    ★ 队列那张票照样放掉：它在本仓是 `finally` 里的 `release()`，与在途那条是否还在无关。
    """
    handle = await _begin(ledger)
    ledger.active_path.write_text(
        json.dumps(
            {"schemaVersion": 2, "records": [], "cancelTombstones": [], "turnHandoffMarkers": []},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    with caplog.at_level(logging.ERROR):
        await ledger.settle(handle, _kept())

    assert _records(ledger.active_path) == []
    assert _records(ledger.queue_path) == []
    assert "找不到" in caplog.text  # 禁止静默失败（工程规范底线第 7 条）


async def test_settle_留_队列那张票放不掉也不影响在途那条(
    ledger: GenerationLedger,
    workspace_dir: Path,
    queue_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """放票失败**只留痕**：要留的那条已经写进盘了，收尾失败不许把它一起带走。

    本仓那一格：`ticket.release()` 在 `finally` 里、自带 `.catch(logger.warn)`
    ——放票炸了不影响已经定下的留/清。次序也照本仓：
    **先标在途、后放票**（本条把放票那一步砸掉，正是为了钉住这个次序）。
    """
    _seed_foreign(ledger)
    handle = await _begin(ledger)
    real_remove = ledger._remove_record

    def _boom_on_queue(path: Path, *, schema_version: int, record_id: str) -> bool:
        if path == ledger.queue_path:
            raise GenerationLedgerError("队列表写不进去（测试里故意砸的）")
        return real_remove(path, schema_version=schema_version, record_id=record_id)

    monkeypatch.setattr(ledger, "_remove_record", _boom_on_queue)

    with caplog.at_level(logging.WARNING):
        await ledger.settle(handle, _kept())

    # ① 在途那条：留着、相位标好（放票失败没把它带走——砸的正是放票那一步）
    active, queue = await _read(ledger, workspace_dir, queue_root)
    assert active.state == "present"
    assert _REPLACE_NODE_ID in active.node_ids
    assert "someone-else" in active.node_ids
    record = next(item for item in _records(ledger.active_path) if item["id"] == handle.active_id)
    assert record["recoveryPhase"] == RECOVERY_PHASE_LOCAL_MATERIALIZATION_PENDING
    assert record["lastFailureDisposition"] == DISPOSITION_LOCAL_TRANSIENT
    # ② 那张票确实没放掉（证明上面那条绿不是"压根没走放票"）：我们的票还在，别人的也在
    assert queue.state == "present"
    assert queue.node_ids == {"someone-else", _REPLACE_NODE_ID}
    # ③ 失败留痕（禁止静默失败，工程规范底线第 7 条）
    assert "放不掉" in caplog.text


@pytest.mark.parametrize(
    "kwargs",
    [
        {"keep_record": True},
        {"keep_record": True, "recovery_phase": "云里雾里", "failure_disposition": "local_transient"},
        {"keep_record": True, "recovery_phase": "cloud_pending", "failure_disposition": "terminal"},
        {"keep_record": False, "recovery_phase": "cloud_pending", "failure_disposition": None},
    ],
    ids=["留却不给相位", "相位不在读侧那三个里", "判词不在读侧那四个里", "清却给了相位"],
)
def test_settle_判词不合法_当场炸(kwargs: dict[str, Any]) -> None:
    """值不合法 ⇒ 构造那一刻就炸：写下去会让整份快照 unknown（比不写更坏）。

    读侧收的：`recoveryPhase ∈ {cloud_pending, local_materialization_pending,
    needs_user_action}`、`lastFailureDisposition ∈ {cloud_transient, local_transient,
    unknown_after_submit, shutdown}`（`generation_sweep.py`）。
    """
    with pytest.raises(ValueError):
        RecoveryOutcome(**kwargs)


async def test_settle_坏入参_预检先拒且不进结算(
    ledger: GenerationLedger, monkeypatch: pytest.MonkeyPatch
) -> None:
    """缺/坏 settle 输入必须在预检处抛既定错误，不能落进留/清任何一支。"""
    handle = await _begin(ledger)
    entered: list[str] = []

    async def _must_not_enter(*_args: Any, **_kwargs: Any) -> None:
        entered.append("settle")
        raise AssertionError("预检没拦住，已进入结算")

    monkeypatch.setattr(ledger, "finish", _must_not_enter)
    monkeypatch.setattr(ledger, "_settle_keep_record", _must_not_enter)

    with pytest.raises(GenerationLedgerError):
        await ledger.settle(handle, None)  # type: ignore[arg-type]
    with pytest.raises(GenerationLedgerError):
        await ledger.settle(object(), RecoveryOutcome(keep_record=False))  # type: ignore[arg-type]

    assert entered == []


# ── 真两进程并发写队列表（2026-10-17，e1 派单）────────────────────────────

# Why 单开一条：上面那些锁用例（活 pid／死 pid／非 pid／问不出死活／超大 pid）全是
# **单进程手写锁文件**——它们证明"锁文件被怎么读、怎么破"，**证不了"两个真进程
# 同时 begin 时队列表会不会丢记录"**。本条用两个真 OS 进程（`subprocess.Popen`）
# 撞同一份 `generation-queue.json`，并在子进程里给 `_write` **注入写盘前延迟**，
# 让两进程的"读→改→写"窗口必然重叠——不注入延迟，两进程天然错开、永远撞不上，
# 测试会绿着而什么都没验。

# ★ 先证"两个进程确实重叠过"（各记起止时刻、区间有交集），再谈断言有没有牙。

# ★ 头注（e1 2026-10-17 补，两条都别删）：
# 1) **0.4s 是硬编码时间窗，是本测试的脆弱点**：机器负载高时两进程可能错开 > 0.4s ⇒
#    重叠断言失败 ＝ **假红**（**重跑即可，不要加大延迟**）；反向若有人把延迟调小，
#    测试可能"绿着但没撞上"＝ 假绿——下面"先证重叠"那条断言就是挡它的。
#    **不许在测试里加重试（retry）**：那会把"真没重叠"也一起盖掉。
# 2) 子进程里的**产品**判活：Windows 已改走 kernel32 `OpenProcess`（P-74），**不再**
#    对活 pid 调 `os.kill`；POSIX 仍是 `os.kill(pid, 0)`（实测非破坏性：两进程正常
#    退出、无互杀）——免得下一个人不敢跑。

_TWO_PROCESS_SCRIPT = r'''
import asyncio, json, sys, time
from pathlib import Path

workspace = Path(sys.argv[1]); queue_root = Path(sys.argv[2]); tag = sys.argv[3]
barrier = Path(sys.argv[4]); src = sys.argv[5]
sys.path.insert(0, src)

from engines.generation_ledger import GenerationLedger

# 写盘前延迟（测试侧注入）：`_write` 拉长到 0.4s ⇒ 两进程"读-改-写"窗口必然重叠。
real_write = GenerationLedger._write
def slow_write(self, path, envelope):
    time.sleep(0.4)
    return real_write(self, path, envelope)
GenerationLedger._write = slow_write

async def main():
    ledger = GenerationLedger(workspace_dir=workspace, queue_root_dir=queue_root)
    request = {
        "backend": "comfyui", "model_id": "w-" + tag, "prompt": "画一只猫",
        "replace_node_id": "node-" + tag, "source_tool": "canvas_execute_group",
        "filename": "cat-" + tag + ".png",
    }
    Path(str(barrier) + "-ready-" + tag).write_text("ready", encoding="utf-8")
    while not barrier.exists():
        await asyncio.sleep(0.01)
    started = time.time()
    await ledger.begin(
        media_type="image", backend="comfyui", model_id="w-" + tag,
        task_id="task-" + tag, request=request,
    )
    ended = time.time()
    print(json.dumps({"tag": tag, "started": started, "ended": ended}), flush=True)

asyncio.run(main())
'''


def test_两个真进程同时begin_队列表不丢记录且两进程真重叠(tmp_path: Path) -> None:
    """两个真 OS 进程同时 `begin` ⇒ 队列表**两条都在**，且两进程的执行区间有交集。

    ★ 断言前的先决证据：**两进程真重叠过**（区间交集）。没有交集 ⇒ 这一跑"撞不上"，
    断言即使绿也不能证明锁有效——先在失败信息里把时间戳读出来。

    ★ 必红那一格（另行取证，碰生产件要窗口）：删掉 `begin` 里的
    `async with _queue_lock(self.queue_path):` ⇒ 两进程各自读到空表、各自写回
    ⇒ 后写者覆盖先写者 ⇒ 队列表只剩一条 ⇒ 本条红。
    """
    import subprocess
    import sys

    shared_queue_root = tmp_path / "queue-root"
    workspace_a = tmp_path / "ws-a"
    workspace_b = tmp_path / "ws-b"
    barrier = tmp_path / "go"
    src = Path(__file__).resolve().parents[2] / "src"
    script = tmp_path / "child-ledger.py"
    script.write_text(_TWO_PROCESS_SCRIPT, encoding="utf-8")

    processes = []
    for tag, workspace in (("a", workspace_a), ("b", workspace_b)):
        processes.append(
            subprocess.Popen(
                [sys.executable, str(script), str(workspace), str(shared_queue_root),
                 tag, str(barrier), str(src)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                encoding="utf-8",
            )
        )

    deadline = time.monotonic() + 20
    for tag in ("a", "b"):
        ready = Path(str(barrier) + "-ready-" + tag)
        while not ready.exists():
            assert time.monotonic() < deadline, f"子进程 {tag} 没在 20s 内报 ready"
            time.sleep(0.01)
    barrier.write_text("go", encoding="utf-8")  # 同时放闸

    intervals = {}
    failures = []
    for tag, process in zip(("a", "b"), processes):
        stdout, stderr = process.communicate(timeout=60)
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
    assert set(intervals) == {"a", "b"}, f"两进程的起止时刻没都读出来：{intervals}"

    overlap_start = max(intervals["a"][0], intervals["b"][0])
    overlap_end = min(intervals["a"][1], intervals["b"][1])
    assert overlap_start < overlap_end, (
        "两进程的 begin 区间没有交集——这一跑根本'没撞上'，下面的断言证明不了锁："
        f"{intervals}"
    )

    records = json.loads(
        (shared_queue_root / GENERATION_QUEUE_DIR / GENERATION_QUEUE_FILE).read_text(
            encoding="utf-8"
        )
    )["records"]
    # 队列表记录里没有 `taskId`（那格只在在途账本里）——用各自独立的 `model` 认人：
    # 子进程 a 写 `w-a`、b 写 `w-b`。
    models = sorted(record["model"] for record in records)
    assert models == ["w-a", "w-b"], (
        f"队列表应同时有两条（两进程各一条），实际 {models}——后写者把先写者覆盖了"
        f"（并发写丢记录）；两进程区间：{intervals}"
    )
    lock_path = shared_queue_root / GENERATION_QUEUE_DIR / ledger_module.QUEUE_LOCK_FILE_NAME
    assert not lock_path.exists(), "两进程都跑完后锁文件还留着（没放锁）"


def test_队列信封是数组_加载即拒(ledger: GenerationLedger) -> None:
    """合法 JSON、但不是信封对象（数组）⇒ 加载即拒，文件字节不动。"""
    ledger.queue_path.parent.mkdir(parents=True, exist_ok=True)
    ledger.queue_path.write_text("[]", encoding="utf-8")
    before = ledger.queue_path.read_bytes()

    with pytest.raises(GenerationLedgerError):
        ledger._load_envelope(
            ledger.queue_path, schema_version=ledger_module.SCHEMA_VERSION_QUEUE
        )

    assert ledger.queue_path.read_bytes() == before


def test_队列records不是数组_加载即拒(ledger: GenerationLedger) -> None:
    """合法 JSON、信封是对象、但 `records` 不是数组 ⇒ 同样加载即拒。"""
    ledger.queue_path.parent.mkdir(parents=True, exist_ok=True)
    ledger.queue_path.write_text(
        json.dumps({"schemaVersion": 1, "records": {}}), encoding="utf-8"
    )
    before = ledger.queue_path.read_bytes()

    with pytest.raises(GenerationLedgerError):
        ledger._load_envelope(
            ledger.queue_path, schema_version=ledger_module.SCHEMA_VERSION_QUEUE
        )

    assert ledger.queue_path.read_bytes() == before
