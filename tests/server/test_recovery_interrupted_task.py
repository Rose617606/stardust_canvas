r"""崩溃恢复①：**任务中断恢复 / 清账**（D-09 同族）。

## 模拟的现场

上一轮进程被 `taskkill /F`／断电杀掉时，盘上留下两类残留（形状见
`engines/generation_ledger.py` 的模块头与 `tests/server/test_generation_force_clear.py`）：

| 残留 | 落点 | 读侧行为 |
|---|---|---|
| 在途账本 `active-generations.json` | `<工作区>/.stardust/` | **不按 pid 清**：记录在，节点就归它（fail-closed） |
| 队列表 `generation-queue.json` | `<STARDUST_DATA_DIR>/.stardust/`（进程级全局） | 死 pid 记录被**读侧跳过**（`generation_sweep.py` 的 `read_generation_queue_ownership`） |
| 画布节点 `data.status="loading"`（旧 `createdAt`） | `<工作区>/canvas.json` | 冷加载清扫按“有没有主人”决定是否标中断 |

## 测什么

1. **死进程的队列票不阻断清算**：队列里一条 `running`＋死 pid 的记录，
   重启后节点仍会被冷加载清扫标成 `status_unknown` ＋
   `生成已中断（应用已重启）`，且**真落盘**；全程请求不挂死。
2. **伪造 `run-state.json` 的整合现场**：上一轮只写了“开始”没写“干净退出”，
   重启时 `crash_watch.detect_previous_crash` 判出崩溃并落 crash 记录；同一现场的画布
   节点被清扫标中断，管理员出口 `force-clear` 后节点恢复可重跑。
3. **在途账本仍是 fail-closed**（既定口径，不是“理想”行为）：账本里有一条
   `cloud_pending` 记录时，重启后节点**保持 loading**（清扫跳过有主节点）；随后
   管理员出口 `POST /api/generation/ledger/force-clear` 能清掉记录并让节点回到可重跑。
4. **自动恢复编排已接上**：同一现场下，**只重启**（不调任何管理员出口），
   启动恢复会把这条超过 48h 的记录切到 `needs_user_action` 并把节点从 `loading`
   换成可恢复错误卡（durable locator 保留，不删记录）。

## 不测什么

- 不测云端任务真的取消了（本机无云凭据；`force-clear` 的语义就是**跳过云端确认**）；
- 不测前端 UI 的“重试”按钮（那是控件线）；
- 不测 `prune-stale` 的完整矩阵（已有 `tests/server/test_generation_queue_prune_stale.py`）；
- 不测 `%TEMP%` 残留（那一格在 `test_recovery_tts_temp_residue.py`）。

## 各用例守的判据

| 用例 | 哪个改动会让它变红 |
|---|---|
| `test_死进程队列票_不阻断重启清扫` | 读侧不再跳过死 pid，或冷加载清扫被撤掉 → 红 |
| `test_伪造run_state_判崩溃_任务链恢复可重跑` | `detect_previous_crash` 的 `endedAt` 判据被撤，或清扫/force-clear 链断了 → 红 |
| `test_在途账本_failclosed_管理员清账后恢复可重跑` | `force-clear` 不再清账本/复位节点，或清扫开始自动清有主节点 → 红 |
| `test_重启后自动处置崩溃遗留的在途记录` | 恢复编排未开（`create_app(..., generation_recovery=True)` 没传）或 build 失败 → 红 |

★ 判据里的文案与阈值都是**字面量**（不从实现 import）：`生成已中断
（应用已重启）` 是 `generation_sweep.py` 的 `PLACEHOLDER_STALE_ERROR` 的值；年龄取 2 小时，远大于
`PLACEHOLDER_STALE_MS`（30 分钟）与 `LOADING_GRACE_WINDOW_MS`（10 分钟）。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from canvas.group_execution import is_reexecutable_generation_node
from canvas.generation_sweep import GENERATION_QUEUE_DIR
from server import crash_watch
from server.app import create_app

QUEUE_ROOT_ENV = "STARDUST_DATA_DIR"
CANVAS_ROUTE = "/api/canvas"
FORCE_CLEAR_ROUTE = "/api/generation/ledger/force-clear"
SUMMARY_ROUTE = "/api/generation-queue/summary"

# `generation_sweep.py` 的 `PLACEHOLDER_STALE_ERROR` 的值（此处写字面量，不从实现 import）。
STALE_ERROR_TEXT = "生成已中断（应用已重启）"

# 远大于两个时间窗（30 分钟 / 10 分钟）的年龄：确保清扫不会因为“还在宽限期内”跳过。
STALE_AGE_MS = 2 * 60 * 60 * 1000
# Windows 上不可能存在的 pid（`os.kill` 必抛 OSError）；读侧据此跳过队列记录。
DEAD_PID = 2_147_483_647


def _now_ms() -> int:
    return int(time.time() * 1000)


def _write_canvas(workspace: Path, nodes: list[dict[str, Any]]) -> None:
    """最小合法画布（结构闸只要求 version/mode；与 force-clear 用例的最小形状一致）。"""
    (workspace / "canvas.json").write_text(
        json.dumps(
            {"version": 1, "mode": "workflow", "nodes": nodes, "edges": []},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def _read_canvas(workspace: Path) -> dict[str, Any]:
    return json.loads((workspace / "canvas.json").read_text(encoding="utf-8"))


def _loading_node(node_id: str) -> dict[str, Any]:
    """崩溃时卡在 `loading` 的媒体节点（年龄超过两个清扫时间窗）。"""
    old = _now_ms() - STALE_AGE_MS
    return {
        "id": node_id,
        "type": "image",
        "data": {"model_id": "m-1", "status": "loading", "createdAt": old, "startedAt": old},
    }


def _write_active_record(workspace: Path, node_id: str) -> Path:
    """一条合 `is_active_ownership_record` 判据的在途记录（与 force-clear 用例的在途记录形状一致）。"""
    target = workspace / GENERATION_QUEUE_DIR / "active-generations.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(
            {
                "schemaVersion": 2,
                "records": [
                    {
                        "schemaVersion": 2,
                        "id": f"image:task-{node_id}",
                        "mediaType": "image",
                        "backend": "comfyui",
                        "taskId": f"task-{node_id}",
                        "placeholderId": node_id,
                        "recoveryPhase": "cloud_pending",
                        "request": {"prompt": "x"},
                        "startedAt": 1,
                        "attempts": 1,
                        "updatedAt": 1,
                    }
                ],
                "cancelTombstones": [],
                "turnHandoffMarkers": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return target


def _write_queue_record(queue_root: Path, workspace: Path, node_id: str) -> Path:
    """一条 `running` ＋ 死 pid 的队列票（读侧应当跳过它）。"""
    target = queue_root / GENERATION_QUEUE_DIR / "generation-queue.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "records": [
                    {
                        "id": f"q-{node_id}",
                        "model": "MiniMax-H3",
                        "backend": "minimax_v3",
                        "mediaType": "video",
                        "source": "canvas_group",
                        "status": "running",
                        "enqueuedAt": 1_700_000_000_000,
                        "updatedAt": 1_700_000_000_001,
                        "processId": DEAD_PID,
                        "workspaceDir": str(workspace),
                        "replaceNodeId": node_id,
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return target


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """整条恢复链的隔离根：工作区 / 队列根 / 资产中心 / 日志都进 tmp。

    ★ `STARDUST_DATA_DIR` 必须在 `create_app` **之前**设：账本的队列根是建 app 时算的。
    """
    monkeypatch.setenv(QUEUE_ROOT_ENV, str(tmp_path / "hub"))
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(tmp_path / "asset-center"))
    monkeypatch.setenv("STARDUST_LOG_DIR", str(tmp_path / "logs"))
    path = tmp_path / "workspace"
    path.mkdir()
    return path


def _node_by_id(canvas: dict[str, Any], node_id: str) -> dict[str, Any]:
    for node in canvas["nodes"]:
        if isinstance(node, dict) and node.get("id") == node_id:
            return node
    raise AssertionError(f"画布里没有节点 {node_id!r}：{canvas}")


# ══════════════════════════════════════════════════════════════════
# 一、死进程的队列票：读侧跳过 ⇒ 重启清扫能把它标成中断
# ══════════════════════════════════════════════════════════════════


def test_死进程队列票_不阻断重启清扫(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """队列里有死 pid 的 `running` 票时，重启后的冷加载清扫仍要清出这条卡死节点。

    判据四格：
    1. `GET /api/canvas` 200（不挂死、不 500）；
    2. 节点状态从 `loading` 变成 `status_unknown`（不再永远“在途”）；
    3. 文案是 `生成已中断（应用已重启）`；
    4. **真落盘**（读盘上那份，不是只看响应缓存）。
    """
    node_id = "n-stuck"
    _write_canvas(workspace, [_loading_node(node_id)])
    _write_queue_record(tmp_path / "hub", workspace, node_id)

    app = create_app(workspace / "canvas.json")
    with TestClient(app) as client:
        response = client.get(CANVAS_ROUTE)
        assert response.status_code == 200, response.text
        node = _node_by_id(response.json(), node_id)
        # 队列汇总仍可答（不卡死；死 pid 记录还在盘上，读侧只是“不认它当主人”）。
        summary = client.get(SUMMARY_ROUTE)
        assert summary.status_code == 200, summary.text

    assert node["data"]["status"] == "status_unknown", node
    assert node["data"]["errorMessage"] == STALE_ERROR_TEXT, node

    persisted = _node_by_id(_read_canvas(workspace), node_id)
    assert persisted["data"]["status"] == "status_unknown", persisted
    assert persisted["data"]["errorMessage"] == STALE_ERROR_TEXT, persisted


# ══════════════════════════════════════════════════════════════════
# 二、伪造 run-state 的整合现场：判崩溃 → 任务恢复 → 可重跑
# ══════════════════════════════════════════════════════════════════


def test_伪造run_state_判崩溃_任务链恢复可重跑(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """上一轮被 `taskkill /F` 杀掉的全链现场，重启后要能判出来、也要救得回来。

    四步各钉一格：
    1. **判崩溃**：`run-state.json` 有 `startedAt`、没有 `endedAt` ⇒
       `detect_previous_crash` 回一条 `no-clean-exit` 记录并落 `crash-*.json`；
    2. **不卡死**：冷加载清扫把无主的 `loading` 节点标成中断（真落盘）；
    3. **不误清有主的**：在途账本里的节点保持 loading（fail-closed）；
    4. **可恢复**：`force-clear` 之后节点回到可重跑。
    """
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    # 伪造“开始写了、干净退出没写”的状态（`endedAt` 缺省就是被杀的形状）。
    (log_dir / "run-state.json").write_text(
        json.dumps(
            {
                "startedAt": "2026-10-18T00:00:00+00:00",
                "pid": DEAD_PID,
                "appVersion": "0.1.0-test",
                "pythonVersion": "3.14",
            }
        ),
        encoding="utf-8",
    )

    record = crash_watch.detect_previous_crash(log_dir)
    assert record is not None, "有开始、没结束的 run-state 必须判成崩溃"
    assert record.reason == "no-clean-exit", record
    assert list(log_dir.glob("crash-*.json")), "判出崩溃必须落一条 crash 记录"

    free_node = "n-free"
    pinned_node = "n-owned"
    _write_canvas(workspace, [_loading_node(free_node), _loading_node(pinned_node)])
    _write_queue_record(tmp_path / "hub", workspace, free_node)
    _write_active_record(workspace, pinned_node)

    app = create_app(workspace / "canvas.json")
    with TestClient(app) as client:
        read = client.get(CANVAS_ROUTE)
        assert read.status_code == 200, read.text
        canvas = read.json()
        assert _node_by_id(canvas, free_node)["data"]["status"] == "status_unknown"
        assert _node_by_id(canvas, pinned_node)["data"]["status"] == "loading"

        cleared = client.post(FORCE_CLEAR_ROUTE, json={"node_id": pinned_node})
        assert cleared.status_code == 201, cleared.text
        assert cleared.json()["nodeReset"] is True, cleared.text

        recovered = client.get(CANVAS_ROUTE)
        assert recovered.status_code == 200, recovered.text
        pinned = _node_by_id(recovered.json(), pinned_node)

    assert "status" not in pinned["data"], pinned
    assert is_reexecutable_generation_node(pinned) is True, pinned


# ══════════════════════════════════════════════════════════════════
# 三、在途账本 fail-closed ＋ 管理员出口
# ══════════════════════════════════════════════════════════════════


def test_在途账本_failclosed_管理员清账后恢复可重跑(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """有主节点重启时**保持 loading**（fail-closed），管理员 `force-clear` 后恢复可重跑。

    ★ 这不是“理想行为”，是**既定口径**：`generation_ledger.py` 的模块头写明
    「恢复编排不由该件负责」；出口是 `POST /api/generation/ledger/force-clear`。
    本用例把它走通，钉住“出口真的能救回来”这一格。
    """
    node_id = "n-pinned"
    _write_canvas(workspace, [_loading_node(node_id)])
    ledger_file = _write_active_record(workspace, node_id)

    app = create_app(workspace / "canvas.json")
    with TestClient(app) as client:
        read = client.get(CANVAS_ROUTE)
        assert read.status_code == 200, read.text
        # 重启自身不动在途记录（fail-closed）：节点仍是 loading。
        assert _node_by_id(read.json(), node_id)["data"]["status"] == "loading"

        cleared = client.post(FORCE_CLEAR_ROUTE, json={"node_id": node_id})
        assert cleared.status_code == 201, cleared.text
        body = cleared.json()
        assert body == {"ok": True, "clearedRecords": 1, "nodeReset": True}, body

        recovered = client.get(CANVAS_ROUTE)
        assert recovered.status_code == 200, recovered.text
        recovered_node = _node_by_id(recovered.json(), node_id)

    assert "status" not in recovered_node["data"], recovered_node
    assert is_reexecutable_generation_node(recovered_node) is True, recovered_node
    # 账本那条记录真被摘掉了（不是只在内存里）。
    ledger = json.loads(ledger_file.read_text(encoding="utf-8"))
    assert ledger["records"] == [], ledger


# ══════════════════════════════════════════════════════════════════
# 四、自动恢复编排：启动轮真的会处置崩溃遗留
# ══════════════════════════════════════════════════════════════════


def test_重启后自动处置崩溃遗留的在途记录(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """只重启、不调管理员出口：崩溃遗留的在途记录应被启动恢复处置。

    ★ 必须**真开到恢复路径**（`generation_recovery=True`）——不开的时候这个哨兵
    永远只能证明"没建"，结构上不可能通过。
    本现场记录 `startedAt=1`（远超 48h 缴械线）⇒ 启动轮切 `needs_user_action`：
    节点离开 `loading`、durable locator 保留（不删记录）。
    """
    node_id = "n-auto"
    _write_canvas(workspace, [_loading_node(node_id)])
    ledger_file = _write_active_record(workspace, node_id)

    app = create_app(workspace / "canvas.json", generation_recovery=True)
    with TestClient(app) as client:
        deadline = time.time() + 5.0
        node: dict[str, Any] | None = None
        while time.time() < deadline:
            response = client.get(CANVAS_ROUTE)
            assert response.status_code == 200, response.text
            node = _node_by_id(response.json(), node_id)
            if node["data"].get("status") != "loading":
                break
            time.sleep(0.05)

    assert node is not None
    assert node["data"].get("status") != "loading", (
        f"重启后节点仍钉在 loading（启动恢复没有处置这条记录）：{node}"
    )
    ledger = json.loads(ledger_file.read_text(encoding="utf-8"))
    assert ledger["records"][0]["recoveryPhase"] == "needs_user_action", ledger
