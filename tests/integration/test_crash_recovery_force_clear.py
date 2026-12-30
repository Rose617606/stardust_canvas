"""★ T-2 集成用例：崩溃恢复全链（审查记录 B-2 的效果裁判）。

## 场景与判据

B-2 的病：生成在飞时进程崩溃 ⇒ 在途账本记录残留 ⇒ 读侧 fail-closed 把节点
**无条件保留**（`generation_sweep.py` is_owned 判据在 stale 判据之前）⇒ 节点
卡在在途态、五态不可重跑 ⇒ 修复前全链无 API 可救回。

集成链（真服务、真盘面、真 HTTP）：

1. 盘面 = 「崩溃后的现场」：画布有一个 status=pending 的 image 节点 +
   `.stardust/active-generations.json` 有一条指向它的合法在途记录
   （形状与单测同源——读侧/写侧判据都过，才验得到「owned 保留」而非
   「unknown 保留」这一格）；
2. 起真服务（等价于崩溃后重启）→ `GET /api/canvas` **必须完整保留节点**
   （fail-closed：不能扫掉别人的在途活）；
3. `POST /api/generation/ledger/force-clear` → 201 `{clearedRecords:1,
   nodeReset:true}`（B-2 修复的出口）；
4. 复 Read：节点 `data.status` 已摘（回到可重跑形态）、账本 records 空。

⚠️ 诚实边界：崩溃**前**的半截状态是构造盘面（非真发云端生成中途 kill——
那要花云端算力）。「崩溃 → 重启 → 恢复」这一段是全真的。

B-2 保证节点不被清扫；状态由恢复编排合法处置（`pending` 或 `recoverable_error`，
原因只允许 `cloud_pending` / `local_materialization_pending`）；`force_clear` 仍是管理员出口。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration

FORCE_CLEAR_URL = "/api/generation/ledger/force-clear"


def _seed_crashed_scene(workspace: Path) -> None:
    """造「崩溃后的现场」：画布 pending 节点 + 合法在途账本记录。

    时间用当前 epoch ms：`1`（1970）会落进恢复编排的 48h age-out 支，状态被
    推到 `recovery_needs_user_action`，本用例就测不到 B-2 的 fail-closed 保留。
    """
    now_ms = int(time.time() * 1000)
    internal_dir = workspace / ".stardust"
    internal_dir.mkdir(parents=True, exist_ok=True)
    (internal_dir / "active-generations.json").write_text(
        json.dumps(
            {
                "schemaVersion": 2,
                "records": [
                    {
                        # 字段全给（读侧 is_active_ownership_record 的判据）：
                        # 少一格读侧判 unknown——那会让第 2 步假绿（unknown 也保留）
                        # 而在第 3 步 force-clear 时 500（_assert_writable 拒写）。
                        "schemaVersion": 2,
                        "id": "image:task-it-1",
                        "mediaType": "image",
                        "backend": "comfyui",
                        "taskId": "task-it-1",
                        "placeholderId": "n1",
                        "recoveryPhase": "cloud_pending",
                        "request": {"prompt": "一朵玫瑰在窗台"},
                        "startedAt": now_ms,
                        "attempts": 1,
                        "updatedAt": now_ms,
                    }
                ],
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
                "version": 1,
                "mode": "workflow",
                "nodes": [
                    {
                        "id": "n1",
                        "type": "image",
                        "positions": {"workflow": {"x": 0, "y": 0}},
                        "data": {"model_id": "m-1", "status": "pending"},
                    }
                ],
                "edges": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def test_崩溃重启_fail_closed保留_force_clear救回(server_factory, tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    _seed_crashed_scene(workspace)

    server = server_factory(workspace)  # 起服务 == 崩溃后重启

    with server.client() as client:
        # ① fail-closed：节点必须还在、状态仍可恢复（不能扫掉被认领的在途活）
        canvas = client.get("/api/canvas").json()
        nodes = {node["id"]: node for node in canvas["nodes"]}
        assert "n1" in nodes, (
            "被在途账本认领的节点被清扫掉了——fail-closed 破了（B-2 回归）"
        )
        status = nodes["n1"]["data"].get("status")
        assert status in {"pending", "recoverable_error"}, (
            f"节点状态被改动：{nodes['n1']['data']!r}"
        )
        error_reason = nodes["n1"]["data"].get("errorReason")
        if error_reason is not None:
            assert error_reason in {"cloud_pending", "local_materialization_pending"}, (
                f"节点进了非恢复编排合法状态：{nodes['n1']['data']!r}"
            )
        assert error_reason != "recovery_needs_user_action", (
            f"又踩 48h age-out 阈值；先查 fixture 时间：{nodes['n1']['data']!r}"
        )

        # ② force-clear 救回（B-2 新增的管理员出口）
        response = client.post(FORCE_CLEAR_URL, json={"node_id": "n1"})
        assert response.status_code == 201, f"{response.status_code}: {response.text}"
        body = response.json()
        assert body == {"ok": True, "clearedRecords": 1, "nodeReset": True}, body

        # ③ 复 Read：节点可重跑形态（status 摘掉、model_id 仍在）
        canvas_after = client.get("/api/canvas").json()
        node_after = {node["id"]: node for node in canvas_after["nodes"]}["n1"]
        assert "status" not in node_after["data"], (
            f"status 没摘干净：{node_after['data']!r}（还是不可重跑）"
        )
        assert node_after["data"]["model_id"] == "m-1", "model_id 不该动"

    # ④ 账本盘面：记录真清空（不信 API 回执，信盘上字节）
    active = json.loads(
        (workspace / ".stardust" / "active-generations.json").read_text(encoding="utf-8")
    )
    assert active["records"] == [], f"账本还有残留：{active['records']!r}"
