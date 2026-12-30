"""写前归一化链的单元与行为断言。

覆盖两块：

- **别名修复**（`repair_aliased_origin_nodes` / `find_aliased_origin_nodes` /
  `assert_alias_repair_applied`）：隐藏判定、克隆节点判定、origin 选择、诊断只报一次、
  遥测不带原始资产 id；
- **系统变更意图**（`renderer_reconciliation_intent` / `merge_system_mutation_intent`）：
  三路去重并集、真值/空值合并两种判据并存的边界。

期望值直接钉行为契约（日志等级、返回对象身份、意图字段），不依赖外部生成物。
"""

import copy
from collections.abc import Iterator
import contextlib
import hashlib
import json
import logging
from typing import Any

import pytest

from canvas import shrink_guard
from canvas.prewrite_normalize import (
    AliasReportState,
    assert_alias_repair_applied,
    find_aliased_origin_nodes,
    merge_system_mutation_intent,
    renderer_reconciliation_intent,
    repair_aliased_origin_nodes,
)

MODULE_LOGGER_NAME = "canvas.prewrite_normalize"

# 合成 operationId 用的定值（断言意图对象时逐字比对）。
FIXED_OPERATION_ID = "00000000-0000-4000-8000-000000000000"


# ── 两侧共用的搬运层 ────────────────────────────────────────────


@contextlib.contextmanager
def _capture_logs() -> Iterator[list[dict[str, str]]]:
    """把本模块的日志收成 `[{level, message}]`。

    level 映射：`logging.WARNING` → `"warn"`、`logging.ERROR` → `"error"`；
    其余等级保留原样——多打一条 info 时能被断言看见。
    """
    records: list[dict[str, str]] = []
    handler = logging.Handler()

    def collect(record: logging.LogRecord) -> None:
        records.append({"level": _level_name(record), "message": record.getMessage()})

    handler.emit = collect  # type: ignore[method-assign]
    target = logging.getLogger(MODULE_LOGGER_NAME)
    previous_level = target.level
    target.addHandler(handler)
    target.setLevel(logging.DEBUG)
    try:
        yield records
    finally:
        target.removeHandler(handler)
        target.setLevel(previous_level)


def _level_name(record: logging.LogRecord) -> str:
    if record.levelno == logging.WARNING:
        return "warn"
    return record.levelname.lower()


# ── 单元：别名修复 ──────────────────────────────────────────────


def _alias_canvas(*nodes: dict[str, Any]) -> dict[str, Any]:
    return {"version": 1, "mode": "freeform", "nodes": list(nodes), "edges": []}


def test_别名修复打标的是除_origin_外的每一个():
    """除 origin 外的每个同资产节点都被打上 `meta.cloneOf = origin.id`。"""
    canvas = _alias_canvas(
        {"id": "a", "type": "image", "assetId": "A"},
        {"id": "b", "type": "image", "assetId": "A"},
    )
    state = AliasReportState()
    with _capture_logs():
        repaired = repair_aliased_origin_nodes(canvas, state=state)
    assert repaired["nodes"][0] == {"id": "a", "type": "image", "assetId": "A"}
    assert repaired["nodes"][1]["meta"] == {"cloneOf": "a"}


def test_别名修复是纯的_入参一个字节都不动():
    """纯函数：就地改 `node.meta` 会污染调用方的图与耐久基线。"""
    canvas = _alias_canvas(
        {"id": "a", "type": "image", "assetId": "A"},
        {"id": "b", "type": "image", "assetId": "A"},
    )
    before = copy.deepcopy(canvas)
    with _capture_logs():
        repair_aliased_origin_nodes(canvas, state=AliasReportState())
    assert canvas == before


def test_没有别名时回的是入参本身():
    """没有别名时回原对象本身（不是内容相同的新对象）。"""
    canvas = _alias_canvas({"id": "a", "type": "image", "assetId": "A"})
    assert repair_aliased_origin_nodes(canvas, state=AliasReportState()) is canvas


def test_origin_优先选可见节点_隐藏的那个反被打标():
    """隐藏节点当 origin 会让这个资产没有可见主节点，所以 origin 优先选可见节点。"""
    canvas = _alias_canvas(
        {"id": "a", "type": "image", "assetId": "A", "meta": {"hidden": True}},
        {"id": "b", "type": "image", "assetId": "A"},
    )
    with _capture_logs():
        repaired = repair_aliased_origin_nodes(canvas, state=AliasReportState())
    assert repaired["nodes"][0]["meta"] == {"hidden": True, "cloneOf": "b"}
    assert "cloneOf" not in repaired["nodes"][1].get("meta", {})


def test_hidden_不是字面_true_就不算隐藏():
    """`hidden` 是严格字面 `true` 才算隐藏；`hidden: 1` 算可见。"""
    canvas = _alias_canvas(
        {"id": "a", "type": "image", "assetId": "A", "meta": {"hidden": 1}},
        {"id": "b", "type": "image", "assetId": "A"},
    )
    with _capture_logs():
        repaired = repair_aliased_origin_nodes(canvas, state=AliasReportState())
    assert repaired["nodes"][0].get("meta") == {"hidden": 1}
    assert repaired["nodes"][1]["meta"] == {"cloneOf": "a"}


def test_cloneOf_空串也算克隆_所以不进桶():
    """`cloneOf` 用宽松判据：`""` / `0` 都被当成克隆。"""
    canvas = _alias_canvas(
        {"id": "a", "type": "image", "assetId": "A"},
        {"id": "b", "type": "image", "assetId": "A", "meta": {"cloneOf": ""}},
    )
    assert find_aliased_origin_nodes(canvas) == []


def test_Text_桶只报不打标_且回的是入参本身():
    """Text 桶只报不标：打了标只会让这条诊断从下一次开始变哑。"""
    canvas = _alias_canvas(
        {"id": "t1", "type": "text", "assetId": "T"},
        {"id": "t2", "type": "text", "assetId": "T"},
    )
    with _capture_logs() as logs:
        repaired = repair_aliased_origin_nodes(canvas, state=AliasReportState())
    assert repaired is canvas
    assert len(logs) == 1 and logs[0]["level"] == "warn"
    assert "left untagged" in logs[0]["message"]


def test_同一个形状第二次只打一条_warn():
    """诊断按 (assetId, 节点集合) 查重，同一形状第二次只打一条 warn。"""
    canvas = _alias_canvas(
        {"id": "a", "type": "image", "assetId": "A"},
        {"id": "b", "type": "image", "assetId": "A"},
    )
    state = AliasReportState()
    with _capture_logs() as logs:
        repair_aliased_origin_nodes(canvas, state=state)
        repair_aliased_origin_nodes(canvas, state=state)
    assert len(logs) == 1


def test_节点集合顺序不同_键相同_所以第二次静默():
    """键是 `assetId|排序后的 id`——节点顺序不同不产生新键。"""
    state = AliasReportState()
    first = _alias_canvas(
        {"id": "a", "type": "image", "assetId": "A"},
        {"id": "b", "type": "image", "assetId": "A"},
    )
    second = _alias_canvas(
        {"id": "b", "type": "image", "assetId": "A"},
        {"id": "a", "type": "image", "assetId": "A"},
    )
    with _capture_logs() as logs:
        repair_aliased_origin_nodes(first, state=state)
        repair_aliased_origin_nodes(second, state=state)
    assert len(logs) == 1


def test_origin_id_是空串时标打了但写不上去():
    """`cloneOf` 取真值：origin id 是空串（假值）时标打了但写不上去，仍返回新数组。"""
    canvas = _alias_canvas(
        {"id": "", "type": "image", "assetId": "A"},
        {"id": "b", "type": "image", "assetId": "A"},
    )
    with _capture_logs():
        repaired = repair_aliased_origin_nodes(canvas, state=AliasReportState())
    assert "meta" not in repaired["nodes"][1]
    assert repaired is not canvas  # map 造了新数组（`cloneOfByNodeId.size` 已 > 0）


def test_遥测不带原始资产_id():
    """遥测只带 `assetIdHash`（sha256 前 12 个十六进制字符），不带原始资产 id。"""
    canvas = _alias_canvas(
        {"id": "a", "type": "image", "assetId": "SECRET-ASSET"},
        {"id": "b", "type": "image", "assetId": "SECRET-ASSET"},
    )
    seen: list[dict[str, Any]] = []
    with _capture_logs():
        repair_aliased_origin_nodes(canvas, state=AliasReportState(), telemetry=seen.append)
    assert len(seen) == 1
    attrs = seen[0]["attrs"]
    assert seen[0]["event"] == "canvas_aliased_origin_nodes"
    assert seen[0]["severity"] == "warn"
    assert attrs["assetIdHash"] == hashlib.sha256(b"SECRET-ASSET").hexdigest()[:12]
    assert "SECRET-ASSET" not in json.dumps(seen[0])


# ── 单元：那条 error 日志（本包的重点）──────────────────────────
# Why：写路径必须留下痕——那条日志是"写路径漏了归一化"的唯一可见信号，等级用 error。


def _unrepaired_alias_canvas() -> dict[str, Any]:
    return _alias_canvas(
        {"id": "a", "type": "image", "assetId": "A"},
        {"id": "b", "type": "image", "assetId": "A"},
    )


def test_未修复的别名会被打一条_error_而不是_warn(caplog: pytest.LogCaptureFixture):
    """这条错误日志的**等级就是判据的一部分**。

    打成 warn 会被满屏的 warn 淹掉，所以必须是 error。
    """
    with caplog.at_level(logging.WARNING, logger=MODULE_LOGGER_NAME):
        assert_alias_repair_applied(_unrepaired_alias_canvas(), state=AliasReportState())
    records = [r for r in caplog.records if r.name == MODULE_LOGGER_NAME]
    assert len(records) == 1
    assert records[0].levelno == logging.ERROR
    assert records[0].getMessage() == (
        "[canvas-alias] write() received 1 unrepaired aliased asset(s) (source=renderer); "
        "a caller bypassed repair_aliased_origin_nodes() before hashing. The renderer rebuild "
        "can only materialize one node per aliased asset."
    )


def test_source_缺省时日志里是_renderer(caplog: pytest.LogCaptureFixture):
    """`source` 缺省时日志里写 `renderer`。"""
    with caplog.at_level(logging.ERROR, logger=MODULE_LOGGER_NAME):
        assert_alias_repair_applied(_unrepaired_alias_canvas(), state=AliasReportState())
    assert "(source=renderer)" in caplog.records[0].getMessage()


def test_source_是_internal_时日志里跟着变(caplog: pytest.LogCaptureFixture):
    """source 用于溯源：找出"哪个生产者绕过了修复"。"""
    with caplog.at_level(logging.ERROR, logger=MODULE_LOGGER_NAME):
        assert_alias_repair_applied(
            _unrepaired_alias_canvas(), state=AliasReportState(), source="internal"
        )
    assert "(source=internal)" in caplog.records[0].getMessage()


def test_每个实例只报一次_第二次是哑的(caplog: pytest.LogCaptureFixture):
    """`unrepairedAliasWriteReported` 一旦置真就不再报。

    Why 要钉这一格：没有它，每一次自动保存都会刷一条 error，真正的第一条被埋掉。
    """
    state = AliasReportState()
    with caplog.at_level(logging.ERROR, logger=MODULE_LOGGER_NAME):
        assert_alias_repair_applied(_unrepaired_alias_canvas(), state=state)
        assert_alias_repair_applied(_unrepaired_alias_canvas(), state=state)
    assert len([r for r in caplog.records if r.name == MODULE_LOGGER_NAME]) == 1


def test_纯_Text_别名不算_所以不打这条_error(caplog: pytest.LogCaptureFixture):
    """纯 Text 别名不算：那种形状 validate 会拒，已可见。"""
    canvas = _alias_canvas(
        {"id": "t1", "type": "text", "assetId": "T"},
        {"id": "t2", "type": "text", "assetId": "T"},
    )
    with caplog.at_level(logging.ERROR, logger=MODULE_LOGGER_NAME):
        assert_alias_repair_applied(canvas, state=AliasReportState())
    assert [r for r in caplog.records if r.name == MODULE_LOGGER_NAME] == []


def test_先修再断言_就没有这条_error(caplog: pytest.LogCaptureFixture):
    """修复把病态形状收敛成 origin+clone，`findAliasedOriginNodes` 于是看不见它。

    这正是"修复必须跑在写之前"的理由：跑过了，安全网就该是哑的。
    """
    state = AliasReportState()
    with caplog.at_level(logging.WARNING, logger=MODULE_LOGGER_NAME):
        repaired = repair_aliased_origin_nodes(_unrepaired_alias_canvas(), state=state)
        assert_alias_repair_applied(repaired, state=state)
    levels = [r.levelno for r in caplog.records if r.name == MODULE_LOGGER_NAME]
    assert levels == [logging.WARNING]


# ── 单元：两个 intent 函数（方向：往授权集里**加**）──────────────


def test_渲染端只认领_渲染端提交过的_id():
    """只有渲染端提交过的 id 才会被认领——那道闸就是它的全部意义。"""
    current = {"nodes": [{"id": "n1"}, {"id": "n2"}], "edges": []}
    next_canvas = {"nodes": [{"id": "n1"}], "edges": []}
    assert (
        renderer_reconciliation_intent(
            current,
            next_canvas,
            submitted_raw_node_ids={"n1"},
            submitted_raw_edge_ids=set(),
        )
        is None
    )


def test_渲染端不重复认领它自己已经举证过的_id():
    """渲染端已经举证过的 id 不重复认领。"""
    current = {"nodes": [{"id": "n1"}, {"id": "n2"}], "edges": []}
    next_canvas = {"nodes": [{"id": "n1"}], "edges": []}
    intent = renderer_reconciliation_intent(
        current,
        next_canvas,
        submitted_raw_node_ids={"n1", "n2"},
        submitted_raw_edge_ids=set(),
        deletion_intent={"operationId": "op", "removedNodeIds": ["n2"]},
    )
    assert intent is None


def test_归一化自己删掉的_id_由_merge_自己授权():
    """三路都没有时，**只要归一化删过东西**就会合成一份意图。

    这份意图的 `operationId` 是现生成的、`reason` 是 `storage-migration`——
    它**不在** high-blast 清单里。
    """
    intent = merge_system_mutation_intent(
        requested=None,
        cold_load=None,
        normalized_removed_node_ids=["n1"],
        normalized_removed_edge_ids=["e1"],
        new_operation_id=lambda: "op-fixed",
    )
    assert intent == {
        "operationId": "op-fixed",
        "reason": "storage-migration",
        "removedNodeIds": ["n1"],
        "removedEdgeIds": ["e1"],
    }
    assert "allowHighBlast" not in intent


def test_三路都没有时不生成空壳意图():
    """三路都没有、也没删东西时回 None——不给空壳意图发凭据。"""
    assert (
        merge_system_mutation_intent(
            requested=None,
            cold_load=None,
            normalized_removed_node_ids=[],
            normalized_removed_edge_ids=[],
        )
        is None
    )


def test_空对象也算给了意图_这是_JS_真值那一格():
    """`requested || cold_load` 按真值判定：`{}` 为真（Python 的 `or` 会说假）。"""
    intent = merge_system_mutation_intent(
        requested={},
        cold_load=None,
        normalized_removed_node_ids=[],
        normalized_removed_edge_ids=[],
        new_operation_id=lambda: "op-fixed",
    )
    assert intent == {
        "operationId": "op-fixed",
        "reason": "storage-migration",
        "removedNodeIds": [],
        "removedEdgeIds": [],
    }


def test_reason_是空串时保留空串_这是空值合并那一格():
    """`requested?.reason ?? cold_load?.reason ?? "storage-migration"`：
    `??` 只挡 null/undefined，写成 `or` 会把空串换成默认值。"""
    intent = merge_system_mutation_intent(
        requested={"operationId": "op-1", "reason": "", "removedNodeIds": []},
        cold_load=None,
        normalized_removed_node_ids=[],
        normalized_removed_edge_ids=[],
    )
    assert intent is not None and intent["reason"] == ""


def test_缺_operationId_时合成会补一个_所以内部写者不会被误拒():
    """★ 方向：这两个函数是往授权集里**加**。

    调用方漏写 operationId 时合成会补一个，合成后照样有一份**合法**举证。
    把它直接喂给第二道闸当场可验：

    * 原样的 `requested`（没有 operationId）→ `_common_evidence_shape` 判它作废
      → 一次本来合法的内部写者被 **409 误拒**；
    * 合成的意图 → `hasValidSystemOperationId` 为真 → 放行。

    左边那半是第二道闸自己的契约（`shrink_guard` 那组用例已经钉过）。
    """
    disk = _canvas_with_nodes(["n1", "n2"])
    incoming = _canvas_with_nodes(["n1"])
    requested = {"reason": "explicit-node-delete", "removedNodeIds": ["n2"]}

    raw = shrink_guard.decide_destructive_write(
        disk=disk, incoming=incoming, source="internal", system_mutation_intent=requested
    )
    assert raw.kind == "reject", "原样传（缺 operationId）本来就该被第二道闸拒"

    merged = merge_system_mutation_intent(
        requested=requested,
        cold_load=None,
        normalized_removed_node_ids=[],
        normalized_removed_edge_ids=[],
        new_operation_id=lambda: "op-fixed",
    )
    assert merged is not None and merged["operationId"] == "op-fixed"
    admitted = shrink_guard.decide_destructive_write(
        disk=disk, incoming=incoming, source="internal", system_mutation_intent=merged
    )
    assert admitted.kind == "allow", "合成补上 operationId 之后，同一份举证必须被认"


def test_合成是并集_三路的_id_都进授权集():
    """三段去重并集，顺序 requested → cold_load → normalized。"""
    intent = merge_system_mutation_intent(
        requested={"operationId": "op-1", "reason": "group-reconciliation", "removedNodeIds": ["a", "b"]},
        cold_load={"operationId": "op-cold", "removedNodeIds": ["b", "c"]},
        normalized_removed_node_ids=["c", "d"],
        normalized_removed_edge_ids=[],
    )
    assert intent is not None
    assert intent["operationId"] == "op-1"
    assert intent["removedNodeIds"] == ["a", "b", "c", "d"]


def test_allowHighBlast_用真值判定_并归一成字面_true():
    """`allowHighBlast` 用真值判定（不是空值合并），并归一成字面 `true`。"""
    intent = merge_system_mutation_intent(
        requested={"operationId": "op-1", "reason": "group-reconciliation", "removedNodeIds": [], "allowHighBlast": "yes"},
        cold_load=None,
        normalized_removed_node_ids=[],
        normalized_removed_edge_ids=[],
    )
    assert intent is not None and intent["allowHighBlast"] is True


def _canvas_with_nodes(node_ids: list[str]) -> dict[str, Any]:
    return _alias_canvas(
        *[{"id": node_id, "type": "image"} for node_id in node_ids]
    )
