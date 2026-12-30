"""视图通道 `focus` 与解组 `ungroup` 的服务层。

两件都是薄编排，但各有一格**看着像、其实另有判据**：

| 格 | 判据 | 判据写错的后果 |
|---|---|---|
| `nodeIds` 为空 | **早退，连画布都不读** | 白读一次盘；且"空表"这一格的行为与"读完之后恰好都不在"不同 |
| 广播的条件 | **`focused` 非空** | 一个都没找到也发一次空广播 |
| 回执的 `missing` | 保留**入参顺序与重复** | 用集合去重会改变出网数组 |

`ungroup` 那一半的判据在 `graph_ops.ungroup_in_canvas`（已实现、已有用例），
这里只验**装配**：调用它、按结果落盘、把那条结构化错误转出去。
"""

from pathlib import Path
from typing import Any

import pytest

from canvas.errors import CanvasError
from canvas.models import empty_canvas
from canvas.service import Canvas


async def _service(canvas_path: Path) -> Canvas:
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=empty_canvas(), source="renderer")
    return service


def _group_canvas(group_positions: dict[str, Any], mode: str = "workflow") -> dict[str, Any]:
    """一个组 + 两个子节点（子节点坐标是**相对**组的）。"""
    canvas = empty_canvas()
    canvas["mode"] = mode
    canvas["nodes"] = [
        {"id": "g1", "type": "group", "positions": group_positions, "data": {}},
        {
            "id": "c1",
            "type": "image",
            "parentId": "g1",
            "positions": {"workflow": {"x": 5, "y": 7}},
        },
        {
            "id": "c2",
            "type": "image",
            "parentId": "g1",
            "positions": {"workflow": {"x": 1, "y": 2}},
        },
    ]
    return canvas


# ── focus：分区 ───────────────────────────────


async def test_空表早退且不读画布(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """空入参直接回 `{"focused": [], "missing": []}`。

    **这一步在 `get_canvas()` 之前**——空表连盘都不读。写成"先读画布再分区"会让
    一次空调用白搭一次读盘（并发时还会多一次缓存失效的机会）。
    """
    service = await _service(tmp_path / "canvas.json")
    reads: list[int] = []
    original = service._load_canvas_unlocked

    async def spy() -> Any:
        reads.append(1)
        return await original()

    monkeypatch.setattr(service, "_load_canvas_unlocked", spy)

    assert await service.request_focus([]) == {"focused": [], "missing": []}
    assert reads == [], "空表不该读画布"


async def test_按画布上有没有这些节点分区(tmp_path: Path):
    service = await _service(tmp_path / "canvas.json")
    canvas = await service.get_canvas()
    canvas["nodes"] = [{"id": "n1", "type": "image"}, {"id": "n2", "type": "image"}]
    await service.replace_canvas(canvas=canvas, source="internal")

    result = await service.request_focus(["n2", "没有这个", "n1"])

    assert result == {"focused": ["n2", "n1"], "missing": ["没有这个"]}


async def test_分区保留入参顺序与重复(tmp_path: Path):
    """按入参顺序逐个分区——**重复项与顺序都按入参写进回执**，不去重、不排序。"""
    service = await _service(tmp_path / "canvas.json")
    canvas = await service.get_canvas()
    canvas["nodes"] = [{"id": "n1", "type": "image"}]
    await service.replace_canvas(canvas=canvas, source="internal")

    result = await service.request_focus(["n1", "n1", "x"])

    assert result["focused"] == ["n1", "n1"]
    assert result["missing"] == ["x"]


async def test_回执的键序(tmp_path: Path):
    service = await _service(tmp_path / "canvas.json")
    assert list(await service.request_focus(["没有这个"])) == ["focused", "missing"]


async def test_一个都没找到时也回两份空表(tmp_path: Path):
    service = await _service(tmp_path / "canvas.json")
    assert await service.request_focus(["a", "b"]) == {"focused": [], "missing": ["a", "b"]}


# ── ungroup：装配 ────────────────────────────


async def test_解组把组删掉子节点转绝对坐标(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)
    await service.replace_canvas(
        canvas=_group_canvas({"workflow": {"x": 100, "y": 200}}), source="renderer"
    )

    result = await service.ungroup_group("g1")

    assert result["removed"] is True
    assert result["removedNodeIds"] == ["g1"]
    assert sorted(node["id"] for node in result["updatedNodes"]) == ["c1", "c2"]
    canvas = await service.get_canvas()
    assert [node["id"] for node in canvas["nodes"]] == ["c1", "c2"]
    for node in canvas["nodes"]:
        assert "parentId" not in node
    child = next(node for node in canvas["nodes"] if node["id"] == "c1")
    assert child["positions"]["workflow"] == {"x": 105, "y": 207}


async def test_解组会落盘(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)
    await service.replace_canvas(
        canvas=_group_canvas({"workflow": {"x": 0, "y": 0}}), source="renderer"
    )

    await service.ungroup_group("g1")

    on_disk = canvas_path.read_text(encoding="utf-8")
    assert '"g1"' not in on_disk, "组节点必须从盘上消失"


async def test_组不存在时回_removed_假(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)
    await service.replace_canvas(canvas=_group_canvas({"workflow": {"x": 0, "y": 0}}), source="renderer")

    result = await service.ungroup_group("没有这个组")

    assert result == {"removed": False, "removedNodeIds": [], "updatedNodes": []}


async def test_组在当前模式下没有坐标时拒(tmp_path: Path):
    """那条前置闸的**装配**：`graph_ops.ungroup_in_canvas` 回 `error` 之后，
    服务层要把它转成一条**结构化**的拒绝（带 code / mode / missingNodeIds / availableModes）。
    """
    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)
    await service.replace_canvas(canvas=_group_canvas({"freeform": {"x": 1, "y": 1}}), source="renderer")

    with pytest.raises(CanvasError) as raised:
        await service.ungroup_group("g1")

    assert getattr(raised.value, "code", None) == "incomplete-positions"
    assert getattr(raised.value, "available_modes", None) == ["freeform"]


async def test_组在当前模式下没有坐标时不落盘(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)
    await service.replace_canvas(canvas=_group_canvas({"freeform": {"x": 1, "y": 1}}), source="renderer")
    before = canvas_path.read_bytes()

    with pytest.raises(CanvasError):
        await service.ungroup_group("g1")

    assert canvas_path.read_bytes() == before
