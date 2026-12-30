"""`replace_canvas` 的阶段顺序不变量（只管顺序，不管最终内容）。

四条承重边界：
1. 准入先于读盘：被 superseded 的保存连盘都不读；
2. 冷加载失败向上抛，不退化空画布、不落盘；
3. mutate 回 None：不落盘、不通知、不推进已持久化水位；
4. 通知只在锁外、只在真落盘时发。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from canvas.models import CanvasFile, CanvasNode
from canvas.service import Canvas
from canvas.vault_store import VaultStore


def _node(index: int) -> CanvasNode:
    return {
        "id": f"n{index}",
        "type": "image",
        "positions": {"freeform": {"x": float(index), "y": 0.0}},
    }


def _canvas(nodes: list[CanvasNode]) -> CanvasFile:
    return {"version": 1, "mode": "freeform", "nodes": nodes, "edges": []}


@pytest.fixture
def canvas_path(tmp_path: Path) -> Path:
    VaultStore.open(tmp_path).close()
    return tmp_path / "canvas.json"


async def test_superseded_returns_before_reading_disk(
    canvas_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = Canvas(canvas_path)
    await service.replace_canvas(
        canvas=_canvas([_node(1)]), source="renderer", revision=5
    )

    async def must_not_read() -> CanvasFile:
        raise AssertionError("superseded 的保存不该读盘")

    monkeypatch.setattr(service, "_load_canvas_unlocked", must_not_read)

    result = await service.replace_canvas(
        canvas=_canvas([_node(2)]), source="renderer", revision=4
    )

    assert result.superseded is True
    assert result.revision == 5


async def test_load_failure_propagates_without_persist(
    canvas_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = Canvas(canvas_path)
    persisted: list[Any] = []

    async def failing_load() -> CanvasFile:
        raise OSError("disk unavailable")

    async def record_persist(**kwargs: Any) -> Any:
        persisted.append(kwargs)
        raise AssertionError("加载失败后不许落盘")

    monkeypatch.setattr(service, "_load_canvas_unlocked", failing_load)
    monkeypatch.setattr(service, "_persist_pipeline", record_persist)

    with pytest.raises(OSError):
        await service.replace_canvas(canvas=_canvas([]), source="renderer")

    assert persisted == []
    assert not canvas_path.exists()


async def test_mutate_returning_none_does_not_persist_notify_or_advance(
    canvas_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = Canvas(canvas_path)
    calls: list[str] = []

    async def record_persist(**kwargs: Any) -> Any:
        calls.append("persist")
        raise AssertionError("noop 不许落盘")

    async def record_notify(*args: Any, **kwargs: Any) -> None:
        calls.append("notify")

    monkeypatch.setattr(service, "_persist_pipeline", record_persist)
    monkeypatch.setattr(service, "_notify_canvas_changed", record_notify)

    result = await service.replace_canvas(
        mutate=lambda canvas: None, source="renderer", revision=3
    )

    assert result.skipped is True
    assert calls == []
    assert service._fence._highest_persisted == 0  # 没落盘不推进持久化水位


async def test_notify_runs_outside_lock_and_only_after_success(
    canvas_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = Canvas(canvas_path)
    observed: list[bool] = []

    async def record_notify(*args: Any, **kwargs: Any) -> None:
        observed.append(service._lock._lock.locked())

    monkeypatch.setattr(service, "_notify_canvas_changed", record_notify)

    await service.replace_canvas(
        canvas=_canvas([_node(1)]), source="renderer", revision=2
    )
    assert observed == [False]  # 通知在锁外

    await service.replace_canvas(
        canvas=_canvas([_node(2)]), source="renderer", revision=1
    )  # superseded：不该再通知
    assert observed == [False]


async def test_notify_false_skips_broadcast(
    canvas_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = Canvas(canvas_path)
    calls: list[str] = []

    async def record_notify(*args: Any, **kwargs: Any) -> None:
        calls.append("notify")

    monkeypatch.setattr(service, "_notify_canvas_changed", record_notify)

    await service.replace_canvas(
        canvas=_canvas([_node(1)]), source="renderer", notify=False
    )
    assert calls == []
