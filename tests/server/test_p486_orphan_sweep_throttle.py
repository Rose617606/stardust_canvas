"""P-486 补牙（test-only）：孤儿清扫的 30s 节流（假时钟 100/110/131）。

只补测试面缺口，不碰生产码。`_sweep_orphan_placeholders` 每个服务实例 30 秒最多扫一次；
这里用假 `monotonic` 直接钉窗口边界：

- t=100：首次建卡 ⇒ 扫（记 100）；
- t=110：窗口内第二次建卡 ⇒ **不扫**；
- t=131：距上次 31s ⇒ 再扫（记 131）。

Why 数调用而不是数落盘：节流挡的是"每次建卡都读所有权 + 读画布 + 可能探队列"这一整段
旁路开销；即便没有可回收候选，`reclaim_orphan_placeholders` 也不落盘——只数落盘会把
"节流失效"误判成绿。
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from canvas.service import Canvas
from server.routers import media_edit

SOURCE_NODE_ID = "src-node"


class _NoQueueEditor:
    name = "no-queue"


def _seed_workspace(tmp_path: Path) -> Path:
    (tmp_path / "media").mkdir(parents=True, exist_ok=True)
    canvas_path = tmp_path / "canvas.json"
    canvas_path.write_text(
        json.dumps(
            {
                "version": 1,
                "mode": "workflow",
                "nodes": [
                    {
                        "id": SOURCE_NODE_ID,
                        "type": "image",
                        "positions": {"workflow": {"x": 0, "y": 0}},
                        # Why 不留 `data.path`：带资产痕迹的手工画布会被索引层判成
                        # "历史画布"而拒启（`canvas_state.historical`）；源解析只认节点 id。
                        "data": {},
                    }
                ],
                "edges": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return canvas_path


@pytest.fixture
def service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Canvas:
    monkeypatch.setenv("STARDUST_DATA_DIR", str(tmp_path / "hub"))
    return Canvas(_seed_workspace(tmp_path))


async def test_30s节流_窗口内两次建卡只扫一次_过窗再扫(
    service: Canvas, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = {"now": 100.0}
    calls: list[float] = []

    async def _spy_reclaim(service: Any, **kwargs: Any) -> dict[str, Any]:
        calls.append(clock["now"])
        return {
            "reclaimedNodeIds": [],
            "removedEdgeIds": [],
            "keptInFlight": 0,
            "skipped": "no_candidate",
        }

    monkeypatch.setattr(media_edit, "reclaim_orphan_placeholders", _spy_reclaim)
    # 只替换 media_edit 模块看到的 `time`；asyncio 等仍用真时钟（媒体模块只用 monotonic）。
    monkeypatch.setattr(
        media_edit, "time", SimpleNamespace(monotonic=lambda: clock["now"])
    )
    monkeypatch.setattr(
        media_edit, "resolve_media_editor", lambda *args, **kwargs: _NoQueueEditor()
    )

    await media_edit._asr_add_placeholder(
        service, source_node_id=SOURCE_NODE_ID, model="ASR"
    )
    clock["now"] = 110.0
    await media_edit._asr_add_placeholder(
        service, source_node_id=SOURCE_NODE_ID, model="ASR"
    )
    clock["now"] = 131.0
    await media_edit._asr_add_placeholder(
        service, source_node_id=SOURCE_NODE_ID, model="ASR"
    )

    assert calls == [100.0, 131.0], (
        f"30s 窗口内第二次建卡不许再扫；实际扫描时刻：{calls}"
    )
