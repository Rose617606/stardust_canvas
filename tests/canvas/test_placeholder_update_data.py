"""`placeholder_lifecycle.update_placeholder_data` 的直接契约。

服务层与路由测试覆盖端到端；此文件钉住函数自己的结构不变量：
1. 未命中：回**同一份画布对象**与空清单；
2. 命中：回新画布／新节点列表，未改的节点对象保持同一引用，输入不被就地修改；
3. data 合并：UNDEFINED 删键、没提到的键保留、原 data 非 Mapping 按空处理；
4. 目标定位：同 id 多行只认第一行，非 Mapping 节点跳过；
5. 画布其它键整体带进新画布。
"""

from __future__ import annotations

from typing import Any

from canvas.placeholder_lifecycle import (
    UNDEFINED,
    _merge_placeholder_patch,
    _placeholder_node_index,
    update_placeholder_data,
)


def _canvas(nodes: list[Any], **extra: Any) -> dict[str, Any]:
    return {"nodes": nodes, "edges": [], **extra}


def test_miss_returns_same_canvas_object_and_empty_list() -> None:
    canvas = _canvas([{"id": "a", "data": {"x": 1}}])
    outcome = update_placeholder_data(canvas, "missing", {"y": 2})

    assert outcome["canvas"] is canvas
    assert outcome["updatedNodes"] == []


def test_hit_returns_new_containers_and_reuses_untouched_nodes() -> None:
    kept = {"id": "b", "data": {"z": 0}}
    canvas = _canvas([{"id": "a", "data": {"x": 1}}, kept])
    outcome = update_placeholder_data(canvas, "a", {"y": 2})

    rewritten = outcome["canvas"]
    assert rewritten is not canvas
    assert rewritten["nodes"] is not canvas["nodes"]
    assert rewritten["nodes"][1] is kept  # 未改的节点对象保持同一引用
    assert canvas["nodes"][0]["data"] == {"x": 1}  # 输入未被就地修改
    assert outcome["updatedNodes"] == [{"id": "a", "data": {"x": 1, "y": 2}}]


def test_undefined_deletes_key_and_absent_key_is_noop() -> None:
    canvas = _canvas([{"id": "a", "data": {"x": 1, "y": 2}}])
    outcome = update_placeholder_data(canvas, "a", {"x": UNDEFINED, "missing": UNDEFINED})

    assert outcome["updatedNodes"][0]["data"] == {"y": 2}


def test_non_mapping_existing_data_treated_as_empty() -> None:
    canvas = _canvas([{"id": "a", "data": "broken"}])
    outcome = update_placeholder_data(canvas, "a", {"y": 2})

    assert outcome["updatedNodes"][0]["data"] == {"y": 2}


def test_duplicate_id_updates_first_row_only() -> None:
    canvas = _canvas(
        [{"id": "a", "data": {"n": 1}}, {"id": "a", "data": {"n": 2}}]
    )
    outcome = update_placeholder_data(canvas, "a", {"n": 9})

    assert outcome["updatedNodes"] == [{"id": "a", "data": {"n": 9}}]
    assert outcome["canvas"]["nodes"][1] == {"id": "a", "data": {"n": 2}}


def test_non_mapping_nodes_are_skipped_and_canvas_extras_preserved() -> None:
    canvas = _canvas(["junk", {"id": "a", "data": {}}], mode="workflow", version=7)
    outcome = update_placeholder_data(canvas, "a", {"y": 2})

    assert outcome["canvas"]["mode"] == "workflow"
    assert outcome["canvas"]["version"] == 7
    assert outcome["canvas"]["nodes"][0] == "junk"


def test_helpers_keep_their_contract() -> None:
    assert _placeholder_node_index([{"id": "a"}, "junk", {"id": "b"}], "b") == 2
    assert _placeholder_node_index([], "x") == -1
    assert _merge_placeholder_patch({"x": 1, "keep": 3}, {"x": UNDEFINED, "y": 2}) == {
        "keep": 3,
        "y": 2,
    }
    assert _merge_placeholder_patch(None, {"y": 2}) == {"y": 2}
