"""P-486 补牙（test-only）：2 张 25 分钟孤儿卡一次落盘。

只补测试面缺口，不碰生产码。既有用例钉的是"一张卡 / 一条边"；这里钉**批量**：

- 2 张 `generating` 占位卡（均超 10 分钟宽限窗、本进程未认领、所有权快照 absent）；
- 3 条边（两条各接一端，一条连接两张卡）；
- `reclaim_orphan_placeholders` 必须**恰调用一次** `replace_canvas`，两张卡与三条边
  在**同一次落盘**里全部消失。

Why 用 spy 数落盘次数：只断言"两张卡都没了"无法区分"一次原子替换"与"逐节点各写
一次"（后者会让前端看到中间态，也让 `removedEdgeIds` 的授权清单被拆散）。把实现改成
逐节点落盘时，`len(service.persists) == 1` 这一格当场变红。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from canvas.generation_sweep import reclaim_orphan_placeholders

from test_p486_placeholder_terminal_states import (
    GRACE_MS,
    NOW_MS,
    _FakeService,
    _absent_reader,
    _canvas,
    _placeholder,
)


def _two_orphans_three_edges_canvas() -> dict[str, Any]:
    return _canvas(
        [
            {"id": "src", "type": "image", "data": {"path": "a.png"}},
            _placeholder("ph-1"),
            _placeholder("ph-2"),
            {"id": "out", "type": "image", "data": {"path": "b.png"}},
        ],
        [
            {"id": "e-in-1", "source": "src", "target": "ph-1"},
            {"id": "e-link", "source": "ph-1", "target": "ph-2"},
            {"id": "e-out-2", "source": "ph-2", "target": "out"},
        ],
    )


def test_两张25分钟孤儿卡_恰一次落盘_两张卡三条边全删(tmp_path: Path) -> None:
    service = _FakeService(_two_orphans_three_edges_canvas(), tmp_path)

    result = asyncio.run(
        reclaim_orphan_placeholders(
            service, read_ownership=_absent_reader, now_ms=NOW_MS, grace_ms=GRACE_MS
        )
    )

    assert result["reclaimedNodeIds"] == ["ph-1", "ph-2"]
    assert result["removedEdgeIds"] == ["e-in-1", "e-link", "e-out-2"]
    assert result["keptInFlight"] == 0

    # ★ 主红：一次落盘。逐节点落盘（每删一张写一次）会让这里变成 2。
    assert len(service.persists) == 1, (
        f"2 张孤儿卡必须一次原子落盘，实际落盘 {len(service.persists)} 次"
    )
    persisted = service.persists[0]
    assert persisted["source"] == "internal"
    assert [node["id"] for node in persisted["canvas"]["nodes"]] == ["src", "out"]
    assert persisted["canvas"]["edges"] == [], "三条边必须随两张卡一并摘掉"

    intent = persisted["intent"]
    assert intent is not None
    assert intent["reason"] == "placeholder-cleanup"
    assert intent["removedNodeIds"] == ["ph-1", "ph-2"]
    assert intent["removedEdgeIds"] == ["e-in-1", "e-link", "e-out-2"]
    assert intent["allowHighBlast"] is True

    # 落盘后的服务内画布与磁盘视图一致（不是只在持久化参数里删了）。
    assert [node["id"] for node in service._canvas["nodes"]] == ["src", "out"]
    assert service._canvas["edges"] == []
