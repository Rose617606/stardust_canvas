"""P-486：占位卡「在线、不重载」也必须离开 `generating`（规划器 + 服务层回收 + reconcile）。

## 这条红的现场（E99 §17 / 08 T6 探针）

用户画布上残留一张 `model:"Text Edit"`、`status:"generating"` 的占位卡，创建 25 分钟、
ComfyUI 队列 0/0；`canvas-placeholder` 日志只有 `added`、没有清理。应用**保持打开**
（不重载）时，唯一真正会做回收的 `expire_stale_placeholders` 只挂在冷加载链上
（`cold_load.py` 的 `expire_stale_placeholders` 钩子），运行中没有第二触发点；
`POST /api/canvas/generation/reconcile` 又把 `terminalized:0` / `updatedNodeIds:[]`
写死、不读盘不落盘。

## 本文件钉的契约

1. **规划器**（纯函数、零 I/O）：`placeholder` + `generating/pending`、
   **本进程没有请求认领**、**所有权快照里没有它**、年龄超过宽限窗 ⇒ 回收；
   四道闸任一不过都**不动**（防「队列暂空但任务还在跑」的误清）。
2. **服务层回收**：一次落盘、带 `placeholder-cleanup` 系统意图；幂等（第二次零落盘）；
   所有权快照 unknown / 队列忙 / 探针失败 ⇒ fail-closed、一个字节不动。
3. **reconcile 在线入口**：应用已加载（不重载）时，对一个 25 分钟无主占位卡调用
   `reconcile_in_flight_generation_nodes` ⇒ 节点被回收，`terminalized` 记实数、
   `updatedNodeIds` 记回收的 id、`remaining` 下降；第二次调用幂等。

期望值来源：冷加载 sweep 的同一套判据（`generation_sweep.plan_stale_generation_sweep`
的 placeholder 分支、`PLACEHOLDER_ORPHAN_GRACE_MS`）＋ E99 §17 的实读 / T6 探针。
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from canvas.generation_lifecycle import reconcile_in_flight_generation_nodes
from canvas.generation_sweep import (
    OwnershipSnapshot,
    OwnerRecord,
    plan_orphan_placeholder_sweep,
    reclaim_orphan_placeholders,
)
from canvas.placeholder_lifecycle import (
    claim_placeholder_in_flight,
    release_placeholder_in_flight,
)
from canvas.service import Canvas

NOW_MS = 1_760_000_000_000.0
GRACE_MS = 10 * 60_000
OLD_MS = NOW_MS - 25 * 60_000
FRESH_MS = NOW_MS - 60_000


def _iso(ms: float) -> str:
    return (
        datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _canvas(
    nodes: list[dict[str, Any]], edges: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    return {"version": 1, "mode": "workflow", "nodes": nodes, "edges": edges or []}


def _placeholder(
    node_id: str = "ph-1",
    *,
    status: str = "generating",
    created_at_ms: float | None = OLD_MS,
    **extra: Any,
) -> dict[str, Any]:
    data: dict[str, Any] = {"model": "Text Edit", "status": status, "mediaType": "image"}
    if created_at_ms is not None:
        data["createdAt"] = _iso(created_at_ms)
        data["generationStartedAt"] = _iso(created_at_ms)
    data.update(extra)
    return {
        "id": node_id,
        "type": "placeholder",
        "positions": {"workflow": {"x": 0, "y": 0}},
        "data": data,
    }


def _absent() -> OwnershipSnapshot:
    return OwnershipSnapshot(state="absent")


def _plan(
    canvas: dict[str, Any],
    *,
    in_process: set[str] | None = None,
    active: OwnershipSnapshot | None = None,
    queue: OwnershipSnapshot | None = None,
    now_ms: float = NOW_MS,
):
    return plan_orphan_placeholder_sweep(
        canvas,
        active_ownership=active if active is not None else _absent(),
        queue_ownership=queue if queue is not None else _absent(),
        in_process_ids=in_process or set(),
        now_ms=now_ms,
        grace_ms=GRACE_MS,
    )


# ── 规划器：四道闸 ──────────────────────────────────────────────────────


def test_25分钟无主generating占位卡被规划回收_带边一并摘掉() -> None:
    canvas = _canvas(
        [
            {"id": "src", "type": "image", "data": {"path": "a.png"}},
            _placeholder("ph-1"),
            _placeholder("ph-2", status="error"),
        ],
        [
            {"id": "e-in", "source": "src", "target": "ph-1"},
            {"id": "e-out", "source": "ph-1", "target": "ph-2"},
            {"id": "e-keep", "source": "src", "target": "ph-2"},
        ],
    )

    plan = _plan(canvas)

    assert plan.reclaimed_node_ids == ["ph-1"]
    assert [node["id"] for node in plan.canvas["nodes"]] == ["src", "ph-2"]
    assert [edge["id"] for edge in plan.canvas["edges"]] == ["e-keep"]
    assert plan.removed_edge_ids == ["e-in", "e-out"]


def test_本进程认领的占位卡不动_防误清在途请求() -> None:
    plan = _plan(_canvas([_placeholder("ph-1")]), in_process={"ph-1"})
    assert plan.reclaimed_node_ids == []
    assert plan.canvas["nodes"]


def test_所有权快照里的占位卡不动_生成链还活着() -> None:
    active = OwnershipSnapshot(
        state="present",
        node_ids={"ph-1"},
        owners=[OwnerRecord(node_ids={"ph-1"}, task_id="task-1")],
    )
    plan = _plan(_canvas([_placeholder("ph-1")]), active=active)
    assert plan.reclaimed_node_ids == []


def test_刚建的占位卡不动_宽限窗内() -> None:
    plan = _plan(_canvas([_placeholder("ph-1", created_at_ms=FRESH_MS)]))
    assert plan.reclaimed_node_ids == []


def test_没有时间戳的占位卡不动_判不了年龄就不猜() -> None:
    plan = _plan(_canvas([_placeholder("ph-1", created_at_ms=None)]))
    assert plan.reclaimed_node_ids == []


def test_所有权快照unknown时整批不动_fail_closed() -> None:
    plan = _plan(
        _canvas([_placeholder("ph-1")]),
        active=OwnershipSnapshot(state="unknown"),
    )
    assert plan.reclaimed_node_ids == []
    assert plan.canvas["nodes"]


def test_pending也按在途处理且只动placeholder() -> None:
    canvas = _canvas(
        [
            _placeholder("ph-1", status="pending"),
            {"id": "img", "type": "image", "data": {"status": "generating", "createdAt": _iso(OLD_MS)}},
        ]
    )
    plan = _plan(canvas)
    assert plan.reclaimed_node_ids == ["ph-1"]
    assert [node["id"] for node in plan.canvas["nodes"]] == ["img"]


# ── 服务层回收：落盘、幂等、fail-closed ─────────────────────────────────


class _FakeService:
    def __init__(self, canvas: dict[str, Any], workspace: Path) -> None:
        self.workspace_dir = workspace
        self._canvas = canvas
        self.persists: list[dict[str, Any]] = []

    async def get_canvas(self) -> dict[str, Any]:
        return json.loads(json.dumps(self._canvas))

    async def replace_canvas(
        self,
        *,
        canvas: dict[str, Any],
        source: str,
        system_mutation_intent: dict[str, Any] | None = None,
    ) -> None:
        self._canvas = canvas
        self.persists.append({"canvas": canvas, "source": source, "intent": system_mutation_intent})


async def _absent_reader() -> tuple[OwnershipSnapshot, OwnershipSnapshot]:
    return (_absent(), _absent())


def test_回收一次落盘_带placeholder_cleanup意图(tmp_path: Path) -> None:
    service = _FakeService(_canvas([_placeholder("ph-1")]), tmp_path)

    result = asyncio.run(
        reclaim_orphan_placeholders(
            service, read_ownership=_absent_reader, now_ms=NOW_MS, grace_ms=GRACE_MS
        )
    )

    assert result["reclaimedNodeIds"] == ["ph-1"]
    assert len(service.persists) == 1
    intent = service.persists[0]["intent"]
    assert intent is not None
    assert intent["reason"] == "placeholder-cleanup"
    assert intent["removedNodeIds"] == ["ph-1"]
    assert intent["allowHighBlast"] is True


def test_第二次回收幂等_零落盘零异常(tmp_path: Path) -> None:
    service = _FakeService(_canvas([_placeholder("ph-1")]), tmp_path)
    first = asyncio.run(
        reclaim_orphan_placeholders(
            service, read_ownership=_absent_reader, now_ms=NOW_MS, grace_ms=GRACE_MS
        )
    )
    second = asyncio.run(
        reclaim_orphan_placeholders(
            service, read_ownership=_absent_reader, now_ms=NOW_MS, grace_ms=GRACE_MS
        )
    )
    assert first["reclaimedNodeIds"] == ["ph-1"]
    assert second["reclaimedNodeIds"] == []
    assert len(service.persists) == 1


def test_队列忙时不回收_防队列暂空误清(tmp_path: Path) -> None:
    service = _FakeService(_canvas([_placeholder("ph-1")]), tmp_path)

    async def _busy() -> bool:
        return False

    result = asyncio.run(
        reclaim_orphan_placeholders(
            service,
            read_ownership=_absent_reader,
            now_ms=NOW_MS,
            grace_ms=GRACE_MS,
            queue_is_idle=_busy,
        )
    )
    assert result["reclaimedNodeIds"] == []
    assert service.persists == []


def test_队列探针失败时fail_closed不回收(tmp_path: Path) -> None:
    service = _FakeService(_canvas([_placeholder("ph-1")]), tmp_path)

    async def _boom() -> bool:
        raise RuntimeError("comfyui down")

    result = asyncio.run(
        reclaim_orphan_placeholders(
            service,
            read_ownership=_absent_reader,
            now_ms=NOW_MS,
            grace_ms=GRACE_MS,
            queue_is_idle=_boom,
        )
    )
    assert result["reclaimedNodeIds"] == []
    assert service.persists == []


def test_所有权快照读不出时fail_closed不回收(tmp_path: Path) -> None:
    service = _FakeService(_canvas([_placeholder("ph-1")]), tmp_path)

    async def _unknown() -> tuple[OwnershipSnapshot, OwnershipSnapshot]:
        return (OwnershipSnapshot(state="unknown"), _absent())

    result = asyncio.run(
        reclaim_orphan_placeholders(
            service, read_ownership=_unknown, now_ms=NOW_MS, grace_ms=GRACE_MS
        )
    )
    assert result["reclaimedNodeIds"] == []
    assert service.persists == []


# ── reconcile：已加载（不重载）的在线入口 ───────────────────────────────


def _service_with_canvas(path: Path, canvas: dict[str, Any]) -> Canvas:
    path.write_text(json.dumps(canvas, ensure_ascii=False), encoding="utf-8")
    return Canvas(path)


def test_reconcile_已加载不重载_25分钟无主占位卡被回收(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("STARDUST_DATA_DIR", str(tmp_path / "hub"))
    canvas_path = tmp_path / "canvas.json"
    service = _service_with_canvas(canvas_path, _canvas([]))
    # 先加载一次（模拟应用已打开）；冷加载此刻看不到占位卡。
    asyncio.run(service.get_canvas())
    # 在线新增一张 25 分钟前就该消失的占位卡（含一条输入边）。
    online = asyncio.run(service.get_canvas())
    online["nodes"].append(_placeholder("ph-online"))
    asyncio.run(service.replace_canvas(canvas=online, source="internal"))

    first = asyncio.run(reconcile_in_flight_generation_nodes(service))

    assert first["loaded"] is True
    assert first["terminalized"] == 1
    assert first["updatedNodeIds"] == ["ph-online"]
    assert first["remaining"] == 0
    on_disk = json.loads(canvas_path.read_text(encoding="utf-8"))
    assert "ph-online" not in [node["id"] for node in on_disk["nodes"]]

    second = asyncio.run(reconcile_in_flight_generation_nodes(service))
    assert second["terminalized"] == 0
    assert second["updatedNodeIds"] == []


def test_reconcile_本进程认领时不回收(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("STARDUST_DATA_DIR", str(tmp_path / "hub"))
    canvas_path = tmp_path / "canvas.json"
    canvas_path = tmp_path / "canvas.json"
    service = _service_with_canvas(canvas_path, _canvas([]))
    asyncio.run(service.get_canvas())
    online = asyncio.run(service.get_canvas())
    online["nodes"].append(_placeholder("ph-online"))
    asyncio.run(service.replace_canvas(canvas=online, source="internal"))
    claim_placeholder_in_flight(service, "ph-online")
    try:
        body = asyncio.run(reconcile_in_flight_generation_nodes(service))
    finally:
        release_placeholder_in_flight(service, "ph-online")

    assert body["terminalized"] == 0
    assert body["remaining"] == 1
    on_disk = json.loads(canvas_path.read_text(encoding="utf-8"))
    assert [node["id"] for node in on_disk["nodes"]] == ["ph-online"]


def test_reconcile_缓存没装过时不读盘_保持加载前语义(tmp_path: Path) -> None:
    canvas_path = tmp_path / "canvas.json"
    canvas_path.write_text(
        json.dumps(_canvas([_placeholder("ph-1")]), ensure_ascii=False), encoding="utf-8"
    )
    service = Canvas(canvas_path)
    body = asyncio.run(reconcile_in_flight_generation_nodes(service))
    assert body == {
        "ok": True,
        "terminalized": 0,
        "loaded": False,
        "remaining": 0,
        "updatedNodeIds": [],
    }
    on_disk = json.loads(canvas_path.read_text(encoding="utf-8"))
    assert [node["id"] for node in on_disk["nodes"]] == ["ph-1"]
