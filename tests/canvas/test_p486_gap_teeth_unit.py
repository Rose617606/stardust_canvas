"""P-486 补牙（test-only）：K6b 队列探针 True 正路 ＋ K8b cleanup 早退不重复落盘。

只补测试面缺口，不碰生产码。复用 P-486 送件测试里已有的纯数据夹具。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from canvas.generation_lifecycle import cleanup_placeholder
from canvas.generation_sweep import reclaim_orphan_placeholders

from test_p486_placeholder_terminal_states import (
    GRACE_MS,
    NOW_MS,
    _FakeService,
    _absent_reader,
    _canvas,
    _placeholder,
)


def test_K6b_队列探针True时_回收真的发生(tmp_path: Path) -> None:
    """`queue_is_idle -> True` 是**放行票**，不是恒挡：有候选且队列空 ⇒ 卡被回收。

    Why 单独钉：既有用例只钉了 False／异常两种否决；变异里「把 True 也当否决」能
    存活，说明缺口在这一格，不在产品。
    """
    service = _FakeService(_canvas([_placeholder("ph-1")]), tmp_path)

    async def _idle() -> bool:
        return True

    result = asyncio.run(
        reclaim_orphan_placeholders(
            service,
            read_ownership=_absent_reader,
            now_ms=NOW_MS,
            grace_ms=GRACE_MS,
            queue_is_idle=_idle,
        )
    )

    assert result["reclaimedNodeIds"] == ["ph-1"]
    assert len(service.persists) == 1
    assert service.persists[0]["intent"]["reason"] == "placeholder-cleanup"


def test_K8b_cleanup早退不重复落盘_spy_replace_canvas(tmp_path: Path) -> None:
    """同一张占位卡清理两次：第二次必须早退，`replace_canvas` 不再被调用。

    Why 用 spy：既有路由用例只断言「第二次仍 204」，204 不能区分「早退」与
    「落了一次同内容的盘」。变异里拆掉早退能存活，缺口就在这一格。
    """
    service = _FakeService(_canvas([_placeholder("ph-1")]), tmp_path)

    asyncio.run(cleanup_placeholder(service, "ph-1"))
    assert len(service.persists) == 1, "第一次清理应当恰落盘一次"

    asyncio.run(cleanup_placeholder(service, "ph-1"))
    assert len(service.persists) == 1, "第二次清理必须早退，不许重复落盘"
    assert [node["id"] for node in service._canvas["nodes"]] == []
