"""★ 生成账本 force-clear（管理员级清账，审查记录 2026-10-07 B-2）。

## 这个文件为什么存在

B-2 的钉死链：生成进行中进程崩溃 → 在途账本记录残留 → 所有权快照把节点
**无条件保留**（`generation_sweep.py:1159`，is_owned 判据在 stale 判据之前）
→ 节点卡在在途态；唯一的既有出口 E-11 cancel 需要**云端 interrupt 确认**才
删记录——云端任务早已结束/实例已换时 `interrupt` 抛错，记录带墓碑永留；
删掉了节点也被扫成 `status_unknown`，仍在不可重跑五态里。**全链无 API 可
救回**，只能手工改 canvas.json。

本件补管理员级出口：`POST /api/generation/ledger/force-clear`——**跳过云端
确认**直接摘账本记录 + 把节点 status 复位（回「从未跑过」形态，model_id
还在 → 可重跑）。与 E-11 的差别就一格：不问云端。适用于崩溃恢复场景
（云端任务已随实例消失，没什么可确认的）。

## 为什么不动 fail-closed 清扫判据

把 stale 判据提到 is_owned 之前 = 读侧开始自动清「被认领」的节点——那把
「宁可留着不动也不误清在途」的 fail-closed 语义撤了。管理员 API 是显式
动作、人来担责，语义增量最小。

## 账本为什么走 app 上那份

`_ledger` 的规矩（`generation_queue.py:136`）：另建实例 = 第二个写入方，
两把进程内锁各管各的。本件同规矩。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
import pytest

from canvas.group_execution import is_reexecutable_generation_node
from server.app import create_app
from server.routers.generation_queue import router as generation_queue_router

QUEUE_ROOT_ENV = "STARDUST_DATA_DIR"
FORCE_CLEAR_URL = "/api/generation/ledger/force-clear"


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv(QUEUE_ROOT_ENV, str(tmp_path / "hub"))
    return tmp_path


@pytest.fixture
def client(env: Path) -> TestClient:
    app = create_app(env / "canvas.json")
    app.include_router(generation_queue_router)
    with TestClient(app) as test_client:
        yield test_client


def _seed_pinned_scene(workspace: Path, node_id: str) -> None:
    """造 B-2 钉死场景：账本一条在途记录 + 画布一个 status=pending 的生成节点。"""
    active_dir = workspace / ".stardust"
    active_dir.mkdir(parents=True, exist_ok=True)
    (active_dir / "active-generations.json").write_text(
        json.dumps(
            {
                "schemaVersion": 2,
                "records": [
                    {
                        # 记录级形状照 is_active_ownership_record 的判据
                        # （generation_sweep.py）——缺一格读侧就判 unknown，
                        # 写侧 fail-closed 拒改。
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
                # 读侧 emptyFile() 的形状（`generation_ledger.py` 的 `_empty_envelope`）——
                # 缺这两份数组读侧判 unknown，写侧 _assert_writable 会拒绝
                # （fail-closed：写得进、读成 unknown 的格子被结构性堵死）。
                "cancelTombstones": [],
                "turnHandoffMarkers": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (workspace / "canvas.json").write_text(
        json.dumps(
            {
                # 结构闸的最小合法形状（冷加载空画布同款：version/mode 必带）
                "version": 1,
                "mode": "workflow",
                "nodes": [
                    {
                        "id": node_id,
                        "type": "image",
                        "data": {"model_id": "m-1", "status": "pending"},
                    }
                ],
                "edges": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def _read_canvas(workspace: Path) -> dict[str, Any]:
    return json.loads((workspace / "canvas.json").read_text(encoding="utf-8"))


def test_force_clear_摘记录并复位节点_回到可重跑(env: Path, client: TestClient) -> None:
    _seed_pinned_scene(env, "n1")

    response = client.post(FORCE_CLEAR_URL, json={"node_id": "n1"})

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["clearedRecords"] == 1, f"账本记录没摘掉：{body}"
    assert body["nodeReset"] is True, f"节点没复位：{body}"

    # 账本：记录真没了
    active = json.loads(
        (env / ".stardust" / "active-generations.json").read_text(encoding="utf-8")
    )
    assert active["records"] == [], f"在途账本还有残留：{active['records']}"

    # 画布：status 键真没了（盘上字节）
    node = _read_canvas(env)["nodes"][0]
    assert "status" not in node["data"], f"节点 data.status 还在：{node['data']}"
    assert is_reexecutable_generation_node(node) is True, (
        "force-clear 后节点必须回到可重跑（B-2 的『无 API 可救回』就此打通）"
    )


def test_force_clear_节点不在五态_账本照摘_节点不标复位(env: Path, client: TestClient) -> None:
    """status 本来就可重跑（如 succeeded）——只清账本，不碰画布。"""
    _seed_pinned_scene(env, "n1")
    canvas = _read_canvas(env)
    canvas["nodes"][0]["data"]["status"] = "succeeded"
    (env / "canvas.json").write_text(json.dumps(canvas), encoding="utf-8")


    response = client.post(FORCE_CLEAR_URL, json={"node_id": "n1"})

    assert response.status_code == 201
    body = response.json()
    assert body["clearedRecords"] == 1
    assert body["nodeReset"] is False
    assert _read_canvas(env)["nodes"][0]["data"]["status"] == "succeeded"


def test_force_clear_空nodeId_400(env: Path, client: TestClient) -> None:
    response = client.post(FORCE_CLEAR_URL, json={"node_id": "  "})
    assert response.status_code == 400


def test_force_clear_无记录也无节点_照回200形状_不炸(env: Path, client: TestClient) -> None:
    """崩溃后手工排查常按着 id 乱试——空场景也要给结构化答案，不 500。"""
    response = client.post(FORCE_CLEAR_URL, json={"node_id": "n-missing"})
    assert response.status_code == 201
    body = response.json()
    assert body == {"ok": True, "clearedRecords": 0, "nodeReset": False}
