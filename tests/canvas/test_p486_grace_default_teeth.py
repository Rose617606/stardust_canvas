"""P-486 8d 补牙（test-only；不改 product / design test / 冻结 teeth）。

8d 现场：`RUNTIME_PLACEHOLDER_ORPHAN_GRACE_MS` 10min→30min 时，既有 reconcile 用例
都显式传 `now_ms`/`grace_ms`，默认宽限没有一格咬住。这里补两道默认边界：

1. 常量必须恰为 `600000` ms；
2. **不显式传 `grace_ms`** 时，planner 默认边界：10min−1ms 不回收、10min+1ms 回收；
   reclaim 的默认参数也走同一格（10min−1ms 零落盘、10min+1ms 恰一次落盘）。

Why 不重复传 `grace_ms`：本条要钉的正是“调用方忘了传，默认值仍然正确”；显式传
会让测试对默认值失明（正是 8d 存活的原因）。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from canvas.generation_sweep import (
    RUNTIME_PLACEHOLDER_ORPHAN_GRACE_MS,
    OwnershipSnapshot,
    plan_orphan_placeholder_sweep,
    reclaim_orphan_placeholders,
)

from test_p486_placeholder_terminal_states import (
    _FakeService,
    _absent_reader,
    _canvas,
    _placeholder,
)

NOW_MS = 1_760_000_000_000.0
# 测试用硬编码的期望宽限：不能跟着被测常量一起变，否则 10min→30min 的变异
# 会把边界一起放大，边界用例仍然绿（8d 存活的原因）。
EXPECTED_GRACE_MS = 600_000


def _absent() -> OwnershipSnapshot:
    return OwnershipSnapshot(state="absent")


def _plan_at(age_ms: float):
    """不传 grace_ms：走 planner 的默认宽限。"""
    return plan_orphan_placeholder_sweep(
        _canvas([_placeholder("ph-grace", created_at_ms=NOW_MS - age_ms)]),
        active_ownership=_absent(),
        queue_ownership=_absent(),
        in_process_ids=set(),
        now_ms=NOW_MS,
    )


def test_宽限常量必须是十分钟() -> None:
    assert RUNTIME_PLACEHOLDER_ORPHAN_GRACE_MS == EXPECTED_GRACE_MS


def test_planner默认宽限边界_10分钟减1毫秒不回收_加1毫秒回收() -> None:
    assert _plan_at(EXPECTED_GRACE_MS - 1).reclaimed_node_ids == []
    assert _plan_at(EXPECTED_GRACE_MS).reclaimed_node_ids == [], (
        "代码判据是 `age <= grace`，正好 10 分钟仍不回收"
    )
    assert _plan_at(EXPECTED_GRACE_MS + 1).reclaimed_node_ids == ["ph-grace"]


def test_reclaim默认宽限边界_不显式传grace也按十分钟判(tmp_path: Path) -> None:
    under = _FakeService(
        _canvas(
            [
                _placeholder(
                    "ph-grace",
                    created_at_ms=NOW_MS - (EXPECTED_GRACE_MS - 1),
                )
            ]
        ),
        tmp_path,
    )
    under_result = asyncio.run(
        reclaim_orphan_placeholders(
            under,
            read_ownership=_absent_reader,
            now_ms=NOW_MS,
        )
    )
    assert under_result["reclaimedNodeIds"] == []
    assert under.persists == [], "10min−1ms 不得落盘"

    over = _FakeService(
        _canvas(
            [
                _placeholder(
                    "ph-grace",
                    created_at_ms=NOW_MS - (EXPECTED_GRACE_MS + 1),
                )
            ]
        ),
        tmp_path,
    )
    over_result = asyncio.run(
        reclaim_orphan_placeholders(
            over,
            read_ownership=_absent_reader,
            now_ms=NOW_MS,
        )
    )
    assert over_result["reclaimedNodeIds"] == ["ph-grace"]
    assert len(over.persists) == 1, "10min+1ms 必须恰一次落盘"
