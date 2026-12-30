"""`generation_sweep` 的契约数据钉子：用户可见错误文案＋遥测 writer 标签。

这些串不进业务分支判断，但会被日志/上层文案直接消费；改名或改词会破坏既有观测与
用户提示。这里用行为路径把五个标签里的四个（计划器可达的）钉住，另一处运行时回收
标签在对应函数的服务测试面里由既有用例覆盖。
"""

from __future__ import annotations

from typing import Any

from canvas.generation_sweep import (
    PLACEHOLDER_ORPHAN_RECLAIMED_ERROR,
    PLACEHOLDER_STALE_ERROR,
    OwnershipSnapshot,
    plan_stale_generation_sweep,
)


def _empty_ownership() -> OwnershipSnapshot:
    return OwnershipSnapshot(state="absent")


def _plan(canvas: dict[str, Any], allow_orphan_sweep: bool):
    logs: list[dict[str, Any]] = []
    plan = plan_stale_generation_sweep(
        canvas,
        allow_orphan_sweep,
        active_ownership=_empty_ownership(),
        queue_ownership=_empty_ownership(),
        in_process=frozenset(),
        unknown_message="GENERATION_STATE_UNKNOWN_ERROR",
        stale_message=PLACEHOLDER_STALE_ERROR,
        log_error_state=logs.append,
    )
    return plan, logs


def _writers(logs: list[dict[str, Any]]) -> list[str]:
    return [str(entry.get("writer")) for entry in logs]


def test_visible_error_copy_is_pinned() -> None:
    assert PLACEHOLDER_STALE_ERROR == "生成已中断（应用已重启）"
    assert PLACEHOLDER_ORPHAN_RECLAIMED_ERROR == (
        "生成已中断：该占位卡没有任何任务在运行，"
        "因此已关闭。请重试。"
    )


def test_orphan_writer_labels_for_text_media_placeholder() -> None:
    canvas = {
        "nodes": [
            {"id": "t", "type": "text", "data": {"status": "generating"}},
            {"id": "m", "type": "image", "data": {"status": "generating"}},
            {
                "id": "p",
                "type": "placeholder",
                "data": {"status": "generating", "createdAt": 1},
            },
        ]
    }
    plan, logs = _plan(canvas, allow_orphan_sweep=True)

    assert _writers(logs) == [
        "canvas-sweep-orphan-text",
        "canvas-sweep-orphan-media",
        "canvas-sweep-orphan-placeholder",
    ]
    assert plan.orphan_count >= 3


def test_stale_placeholder_writer_label_when_orphan_sweep_disabled() -> None:
    canvas = {
        "nodes": [
            {
                "id": "p",
                "type": "placeholder",
                "data": {"status": "generating", "createdAt": 1},
            }
        ]
    }
    plan, logs = _plan(canvas, allow_orphan_sweep=False)

    assert _writers(logs) == ["canvas-sweep-stale-placeholder"]
    assert plan.stale_count == 1
