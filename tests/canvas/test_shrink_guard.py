import logging
import random
import tracemalloc
from typing import Any

from canvas.models import CanvasFile, CanvasNode
from canvas.shrink_guard import (
    decide_destructive_write,
    is_suspicious_shrink,
    sanitize_server_owner_data,
)


def _nodes(count: int, prefix: str = "n") -> list[CanvasNode]:
    return [
        {
            "id": f"{prefix}{i}",
            "type": "image",
            "positions": {"freeform": {"x": float(i), "y": 0.0}},
        }
        for i in range(count)
    ]


def _canvas(nodes: list[CanvasNode]) -> CanvasFile:
    return {"version": 1, "mode": "freeform", "nodes": nodes, "edges": []}


# ── is_suspicious_shrink──────────────────────
def test_当前少于_10_个_永不_suspicious():
    assert is_suspicious_shrink(9, 1) is False


def test_当前_10_个且入站跌破一半_suspicious():
    assert is_suspicious_shrink(50, 20) is True


def test_恰好等于一半_不_suspicious_是小于不是小于等于():
    assert is_suspicious_shrink(50, 25) is False


def test_入站更多_不_suspicious():
    assert is_suspicious_shrink(50, 60) is False


# ── decide_destructive_write ────────────────────────────────────
def test_无删除_放行():
    decision = decide_destructive_write(
        disk=_canvas(_nodes(50)), incoming=_canvas(_nodes(50)), source="renderer"
    )
    assert decision.kind == "allow"
    assert decision.requires_backup is False


def test_删_30_个且无举证_拒绝_原因为_missing_deletion_evidence():
    decision = decide_destructive_write(
        disk=_canvas(_nodes(50)), incoming=_canvas(_nodes(20)), source="renderer"
    )
    assert decision.kind == "reject"
    assert decision.reason == "missing_deletion_evidence"
    assert len(decision.missing_node_ids) == 30


def test_删_10_个举证齐全且不_suspicious_放行():
    removed = [n["id"] for n in _nodes(20)[10:]]
    decision = decide_destructive_write(
        disk=_canvas(_nodes(20)),
        incoming=_canvas(_nodes(10)),
        source="renderer",
        deletion_intent={
            "version": 1,
            "operationId": "op-1",
            "removedNodeIds": removed,
        },
    )
    assert decision.kind == "allow"
    assert decision.requires_backup is False


def test_举证齐全但命中_suspicious_未确认时拒绝():
    removed = [n["id"] for n in _nodes(50)[20:]]
    decision = decide_destructive_write(
        disk=_canvas(_nodes(50)),
        incoming=_canvas(_nodes(20)),
        source="renderer",
        deletion_intent={"version": 1, "operationId": "op-2", "removedNodeIds": removed},
    )
    assert decision.kind == "reject"
    assert decision.reason == "high_blast_confirmation_required"


def test_举证齐全_加_highBlastConfirmed_放行且要求先备份():
    removed = [n["id"] for n in _nodes(50)[20:]]
    decision = decide_destructive_write(
        disk=_canvas(_nodes(50)),
        incoming=_canvas(_nodes(20)),
        source="renderer",
        deletion_intent={
            "version": 1,
            "operationId": "op-3",
            "removedNodeIds": removed,
            "highBlastConfirmed": True,
        },
    )
    assert decision.kind == "allow"
    assert decision.requires_backup is True


def test_deletionIntent_的_operationId_为空_静默丢弃_等同无举证():
    removed = [n["id"] for n in _nodes(50)[20:]]
    decision = decide_destructive_write(
        disk=_canvas(_nodes(50)),
        incoming=_canvas(_nodes(20)),
        source="renderer",
        deletion_intent={"version": 1, "operationId": "", "removedNodeIds": removed},
    )
    assert decision.kind == "reject"
    assert decision.reason == "missing_deletion_evidence"


def test_operationId_只有BOM时算没举证_按规格该拦的保存不许放行():
    """★ 闸门格：候选 operationId 去空白后长度必须大于 0。

    Why 这一格不是"少截一个字符"：`U+FEFF` 是 **JS 的空白、不是 Python 的空白**，
    所以两个方向都判反——

    - `operationId="\\ufeff"`：规格 trim 掉 → 长度 0 → **举证作废 → 保存被拦**；
      照 `strip()` 走则长度 1 → 举证被收下 → **一次规格会拦的带删除保存被放行**。
      一个字符绕过手术闸。
    - `operationId="\\u0085"`（NEL）：规格**不去**它 → 长度 1 → 举证有效 → 放行；
      照 `strip()` 走则被判成没给 → **一次规格会放行的保存被拦**。

    前提是确定的：`"\\ufeff".strip() == "\\ufeff"`、`"\\u0085".strip() == ""`，
    而标准的 trim 恰好相反。

    场景选的是**不 suspicious** 的一格（磁盘 10 → 入站 6，未跌破一半），
    于是"举证有效"与"举证作废"的差别直接表现为 `allow` / `reject`——
    不是两种拒绝理由之间的细节差。
    """
    removed = [node["id"] for node in _nodes(10)[6:]]
    decision = decide_destructive_write(
        disk=_canvas(_nodes(10)),
        incoming=_canvas(_nodes(6)),
        source="renderer",
        deletion_intent={"version": 1, "operationId": "﻿", "removedNodeIds": removed},
    )
    assert decision.kind == "reject"
    assert decision.reason == "missing_deletion_evidence"


def test_operationId_只有NEL时按规格当真举证_不许被吞掉():
    """反方向（见上一条的 Why）：`U+0085` 是规格**认**的真字符。

    `str.strip()` 多去它 → 举证被判成"没给" → 规格放行的保存被拦。
    两个方向都要钉住：只修 BOM 那一半，等于把分叉从一边挪到另一边。
    """
    removed = [node["id"] for node in _nodes(10)[6:]]
    decision = decide_destructive_write(
        disk=_canvas(_nodes(10)),
        incoming=_canvas(_nodes(6)),
        source="renderer",
        deletion_intent={"version": 1, "operationId": "\u0085", "removedNodeIds": removed},
    )
    assert decision.kind == "allow"


def test_deletionIntent_的_version_非_1_静默丢弃():
    removed = [n["id"] for n in _nodes(50)[20:]]
    decision = decide_destructive_write(
        disk=_canvas(_nodes(50)),
        incoming=_canvas(_nodes(20)),
        source="renderer",
        deletion_intent={"version": 2, "operationId": "op-4", "removedNodeIds": removed},
    )
    assert decision.kind == "reject"
    assert decision.reason == "missing_deletion_evidence"


def test_内部写者_reason_不在白名单_举证仍有效_只影响免二次确认():
    # Why `HIGH_BLAST_SYSTEM_REASON_ALLOWLIST` 只用于大删二次确认那一支。它管的是"这个理由够不够免掉二次确认"，**不是**"这份举证算不算数"。
    #
    # 把它当成通用准入条件，非白名单 reason 就会整条作废。后果很具体：
    # `mergeSystemMutationIntent` 合成的默认 reason 是 `storage-migration`，**不在清单里**——那样内部写者每次归一化保存都会 409。
    #
    # 本用例钉住的裁决是 `high_blast_confirmation_required` 而不是 `missing_deletion_evidence`：
    # 举证**有效**，只是不给它免二次确认的资格。这两条 reason 的区别正是本用例要钉的。
    removed = [n["id"] for n in _nodes(50)[20:]]
    decision = decide_destructive_write(
        disk=_canvas(_nodes(50)),
        incoming=_canvas(_nodes(20)),
        source="internal",
        system_mutation_intent={
            "operationId": "op-5",
            "reason": "not-in-whitelist",  # type: ignore[typeddict-item]
            "removedNodeIds": removed,
        },
    )
    assert decision.kind == "reject"
    assert decision.reason == "high_blast_confirmation_required"


def test_内部写者白名单_reason_加_allowHighBlast_放行():
    removed = [n["id"] for n in _nodes(50)[20:]]
    decision = decide_destructive_write(
        disk=_canvas(_nodes(50)),
        incoming=_canvas(_nodes(20)),
        source="internal",
        system_mutation_intent={
            "operationId": "op-6",
            "reason": "node-id-migration",
            "removedNodeIds": removed,
            "allowHighBlast": True,
        },
    )
    assert decision.kind == "allow"
    assert decision.requires_backup is True


def test_来源隔离_渲染端的_deletionIntent_对内部写者无效():
    removed = [n["id"] for n in _nodes(50)[20:]]
    decision = decide_destructive_write(
        disk=_canvas(_nodes(50)),
        incoming=_canvas(_nodes(20)),
        source="internal",
        deletion_intent={"version": 1, "operationId": "op-7", "removedNodeIds": removed},
    )
    assert decision.kind == "reject"
    assert decision.reason == "missing_deletion_evidence"


def test_级联删边视为已举证():
    disk_edges = [{"id": "e1", "source": "n0", "target": "n1", "type": "derivation"}]
    disk: CanvasFile = {"version": 1, "mode": "freeform", "nodes": _nodes(2), "edges": disk_edges}
    incoming: CanvasFile = {"version": 1, "mode": "freeform", "nodes": _nodes(1), "edges": []}

    decision = decide_destructive_write(
        disk=disk,
        incoming=incoming,
        source="renderer",
        deletion_intent={"version": 1, "operationId": "op-8", "removedNodeIds": ["n1"]},
    )
    assert decision.kind == "allow"


# ── sanitize_server_owner_data──
def test_服务端拥有字段以磁盘为准():
    disk = _canvas([{**_nodes(1)[0], "data": {"cloudTaskId": "disk-task", "generationAttemptId": "disk-att"}}])
    incoming = _canvas([
        {**_nodes(1)[0], "data": {"cloudTaskId": "stale", "generationAttemptId": "stale", "keep": 1}}
    ])
    out = sanitize_server_owner_data(incoming, disk)
    assert out["nodes"][0]["data"] == {
        "cloudTaskId": "disk-task",
        "generationAttemptId": "disk-att",
        "keep": 1,
    }


def test_error_状态节点额外锁定_status_errorMessage():
    disk = _canvas([{**_nodes(1)[0], "data": {"status": "error", "errorMessage": "boom"}}])
    incoming = _canvas([{**_nodes(1)[0], "data": {"status": "pending", "errorMessage": "reset"}}])
    out = sanitize_server_owner_data(incoming, disk)
    assert out["nodes"][0]["data"] == {"status": "error", "errorMessage": "boom"}


# ── 补充用例 ──────────────────────────────────────────────────
# 两类：① 实现里已写、但清单没覆盖的行为（min 节点数的等号、边的维度、
# WriteSource 的第三个值、sanitize 的"入站不得凭空长出服务端字段"等）；
# ② 防御性钉子——坏形状必须返回裁决 / 返回入站的那一份，而不是抛异常。
# 缺了这些用例，对应的错误实现仍可能让清单全绿。


def _canvas_with(nodes: list[Any], edges: list[Any]) -> CanvasFile:
    return {"version": 1, "mode": "freeform", "nodes": nodes, "edges": edges}


def _edge(edge_id: str, source: Any, target: Any) -> Any:
    return {"id": edge_id, "source": source, "target": target, "type": "derivation"}


def test_恰好_10_个节点_护栏就启用_是大于等于不是大于():
    # Why: `>=` 写成 `>` 时，(50, 20) 与 (9, 1) 两条用例照样绿——只有"恰好 10"
    # 能把"少拦一档"的错误揪出来。
    assert is_suspicious_shrink(10, 4) is True


def test_恰好_10_个节点且入站恰好一半_两个边界同时成立_不_suspicious():
    # 10 >= SHRINK_GUARD_MIN_NODES 成立，5 < 10 × 0.5 = 5.0 不成立。
    assert is_suspicious_shrink(10, 5) is False


def test_只删边_无举证_也拒绝():
    # Why: 清单里的拒绝用例全是"删节点"。若实现写成"没有节点缺失就放行"，
    # 把整条依赖边（血缘图）删掉可以无举证通过——本用例把它钉住。
    disk = _canvas_with(_nodes(3), [_edge("e1", "n0", "n1")])
    incoming = _canvas_with(_nodes(3), [])
    decision = decide_destructive_write(disk=disk, incoming=incoming, source="renderer")
    assert decision.kind == "reject"
    assert decision.reason == "missing_deletion_evidence"
    assert decision.missing_edge_ids == ("e1",)


def test_边的维度跌破一半也算_suspicious():
    # Why: 缩水判据对节点与边各判一次。清单只钉了节点维度——漏掉边维度的话，
    # "节点数不动、12 条边删到 4 条"这种大删会无声放行。同时钉住"显式
    # removedEdgeIds 是有效举证"（否则这里报的会是 missing_deletion_evidence）。
    disk = _canvas_with(_nodes(50), [_edge(f"e{i}", "n0", "n1") for i in range(12)])
    incoming = _canvas_with(_nodes(50), [_edge(f"e{i}", "n0", "n1") for i in range(4)])
    decision = decide_destructive_write(
        disk=disk,
        incoming=incoming,
        source="renderer",
        deletion_intent={
            "version": 1,
            "operationId": "op-edge",
            "removedNodeIds": [],
            "removedEdgeIds": [f"e{i}" for i in range(4, 12)],
        },
    )
    assert decision.kind == "reject"
    assert decision.reason == "high_blast_confirmation_required"
    assert len(decision.missing_edge_ids) == 8


def test_只删边_举证齐全_加确认_放行且要求先备份():
    disk = _canvas_with(_nodes(50), [_edge(f"e{i}", "n0", "n1") for i in range(12)])
    incoming = _canvas_with(_nodes(50), [_edge(f"e{i}", "n0", "n1") for i in range(4)])
    decision = decide_destructive_write(
        disk=disk,
        incoming=incoming,
        source="renderer",
        deletion_intent={
            "version": 1,
            "operationId": "op-edge-2",
            "removedNodeIds": [],
            "removedEdgeIds": [f"e{i}" for i in range(4, 12)],
            "highBlastConfirmed": True,
        },
    )
    assert decision.kind == "allow"
    assert decision.requires_backup is True


def test_来源隔离_mcp_与_internal_同款():
    # Why: 裁决只区分是否 renderer，internal 与 mcp 行为完全相同，第三个值只作
    # 溯源标注、不得据此新增分支。清单只测了 internal：把判定写成
    # `source == "internal"`（mcp 走进渲染端分支）也能全绿。
    removed = [n["id"] for n in _nodes(50)[20:]]
    as_renderer_path = decide_destructive_write(
        disk=_canvas(_nodes(50)),
        incoming=_canvas(_nodes(20)),
        source="mcp",
        deletion_intent={"version": 1, "operationId": "op-mcp-1", "removedNodeIds": removed},
    )
    assert as_renderer_path.kind == "reject"
    assert as_renderer_path.reason == "missing_deletion_evidence"

    as_internal_path = decide_destructive_write(
        disk=_canvas(_nodes(50)),
        incoming=_canvas(_nodes(20)),
        source="mcp",
        system_mutation_intent={
            "operationId": "op-mcp-2",
            "reason": "node-id-migration",
            "removedNodeIds": removed,
            "allowHighBlast": True,
        },
    )
    assert as_internal_path.kind == "allow"
    assert as_internal_path.requires_backup is True


def test_大删确认必须是布尔_true_真值不算():
    # Why: `is True` 改成真值判断后，"yes" / 1 也能放行——二次确认就退化成
    # "随便传点东西"。渲染端的 highBlastConfirmed 与内部写者的 allowHighBlast 同理。
    # Why 两侧的**失败路径不同**，这是规格的口径（对渲染端有形状校验，
    # 对内部写者没有——它只查 operationId）：
    #   · 渲染端 `highBlastConfirmed: "yes"` —— 形状不合格 → **整条举证作废**
    #     （缺键或类型不是 boolean）→ 落到"没有举证"
    #   · 内部写者 `allowHighBlast: 1` —— 没有形状校验 → 举证有效，只是
    #     `1 === true` 为假 → 拿不到免二次确认
    # 两条都拒绝，但 reason 不同；混成一个就分不清"没举证"和"举证了但没确认"。
    removed = [n["id"] for n in _nodes(50)[20:]]
    renderer = decide_destructive_write(
        disk=_canvas(_nodes(50)),
        incoming=_canvas(_nodes(20)),
        source="renderer",
        deletion_intent={
            "version": 1,
            "operationId": "op-truthy",
            "removedNodeIds": removed,
            "highBlastConfirmed": "yes",
        },
    )
    assert renderer.kind == "reject"
    assert renderer.reason == "missing_deletion_evidence"

    internal = decide_destructive_write(
        disk=_canvas(_nodes(50)),
        incoming=_canvas(_nodes(20)),
        source="internal",
        system_mutation_intent={
            "operationId": "op-truthy-2",
            "reason": "node-id-migration",
            "removedNodeIds": removed,
            "allowHighBlast": 1,
        },
    )
    assert internal.kind == "reject"
    assert internal.reason == "high_blast_confirmation_required"


def test_deletionIntent_缺_version_键_照常接受():
    # 判据：`deletionIntent` 的 `version` 缺省或为 1 都合法；缺省不构成拒绝理由。
    removed = [n["id"] for n in _nodes(20)[10:]]
    decision = decide_destructive_write(
        disk=_canvas(_nodes(20)),
        incoming=_canvas(_nodes(10)),
        source="renderer",
        deletion_intent={"operationId": "op-no-version", "removedNodeIds": removed},
    )
    assert decision.kind == "allow"


# ── 防御性钉子：坏形状返回裁决，不抛异常 ────────────────────────
# Why: 入站画布来自 json.loads（边界不经 pydantic 兜形状），磁盘侧可能是
# 手改过的文件。契约是 409；抛 KeyError / TypeError / ValueError 就退化成 500
# （上层已有容器形状闸，这里按同一判据兜住）。


def test_入站_nodes_缺键_拒绝而不是抛异常():
    decision = decide_destructive_write(
        disk=_canvas(_nodes(3)),
        incoming={"version": 1, "mode": "freeform", "edges": []},  # type: ignore[typeddict-item]
        source="renderer",
    )
    assert decision.kind == "reject"
    assert decision.reason == "missing_deletion_evidence"


def test_入站_nodes_不是数组_拒绝而不是抛异常():
    decision = decide_destructive_write(
        disk=_canvas(_nodes(3)),
        incoming=_canvas_with([], []) | {"nodes": "oops"},  # type: ignore[typeddict-item]
        source="renderer",
    )
    assert decision.kind == "reject"
    assert decision.reason == "missing_deletion_evidence"


def test_磁盘_nodes_不是数组_拒绝而不是抛异常():
    decision = decide_destructive_write(
        disk=_canvas_with([], []) | {"nodes": "oops"},  # type: ignore[typeddict-item]
        incoming=_canvas(_nodes(3)),
        source="renderer",
    )

    assert decision.kind == "reject"
    assert decision.reason == "missing_deletion_evidence"


def test_入站不是一个对象_拒绝而不是抛异常():
    decision = decide_destructive_write(
        disk=_canvas(_nodes(3)),
        incoming=["not", "a", "canvas"],  # type: ignore[arg-type]
        source="renderer",
    )
    assert decision.kind == "reject"
    assert decision.reason == "missing_deletion_evidence"


def test_不可哈希的边端点_拒绝而不是抛异常():
    # Why: 端点可能是 list/dict，直接 `in` 集合会抛 TypeError(unhashable)。
    # 这条边既没被举证也没被级联授权 → 拒绝。
    disk = _canvas_with(_nodes(2), [_edge("e1", ["n0"], "ghost")])
    incoming = _canvas_with(_nodes(2), [])
    decision = decide_destructive_write(
        disk=disk,
        incoming=incoming,
        source="renderer",
        deletion_intent={"version": 1, "operationId": "op-bad-endpoint", "removedNodeIds": []},
    )
    assert decision.kind == "reject"
    assert decision.reason == "missing_deletion_evidence"


def test_没有可用_id_的元素不参与按_id_比对():
    # Why: 举证就是一组 id——没有可用 id 的元素无法被任何举证指名，所以它进不了
    # 比对。这是**已知的残留缺口**（磁盘侧的这类元素只可能来自手改或历史遗留
    # 文件；这类元素不会被写回盘）。不做 delete-by-count 之类的兜底：计数不是授权。
    disk = _canvas_with([*_nodes(2), {"id": ["junk"], "type": "image"}], [])
    incoming = _canvas_with(_nodes(1), [])
    decision = decide_destructive_write(
        disk=disk,
        incoming=incoming,
        source="renderer",
        deletion_intent={"version": 1, "operationId": "op-junk", "removedNodeIds": ["n1"]},
    )
    assert decision.kind == "allow"


def test_举证不是对象_丢弃而不是抛异常():
    for junk in ("op", ["op"], 1, None):
        decision = decide_destructive_write(
            disk=_canvas(_nodes(50)),
            incoming=_canvas(_nodes(20)),
            source="renderer",
            deletion_intent=junk,  # type: ignore[arg-type]
        )
        assert decision.kind == "reject"
        assert decision.reason == "missing_deletion_evidence"


def test_举证里的节点_id_不可哈希_整份举证作废而不是抛异常():
    # Why: removedNodeIds 含非字符串（如嵌套数组）时 `set.update` 会抛
    # TypeError(unhashable)；与 operationId 为空时同口径，整份举证作废。
    decision = decide_destructive_write(
        disk=_canvas(_nodes(50)),
        incoming=_canvas(_nodes(20)),
        source="renderer",
        deletion_intent={"version": 1, "operationId": "op-bad-ids", "removedNodeIds": [["n20"]]},
    )
    assert decision.kind == "reject"
    assert decision.reason == "missing_deletion_evidence"


def test_系统举证里的节点_id_不可哈希_整份举证作废而不是抛异常():
    # Why: 校验只判了 "removedNodeIds 是数组"、不判元素类型是不够的——同一种坏形状
    # （[["n1"]]）会变成：渲染端被拒、内部写者那侧抛
    # TypeError 变 500。两端口径必须一致，坏形状一律作废整份举证而不是抛异常。
    decision = decide_destructive_write(
        disk=_canvas(_nodes(50)),
        incoming=_canvas(_nodes(20)),
        source="internal",
        system_mutation_intent={
            "operationId": "op-bad-system-ids",
            "reason": "node-id-migration",
            "removedNodeIds": [["n20"]],
            "allowHighBlast": True,
        },
    )
    assert decision.kind == "reject"
    assert decision.reason == "missing_deletion_evidence"


def test_removedEdgeIds_形状不对_整份举证作废而不是拆成字符():
    # Why: 只校验 removedNodeIds 是不够的。不校验 removedEdgeIds 的话，
    # 字符串 "e1" 会被 `set.update` 拆成 {"e", "1"}——凭空多出两份授权
    # （下面这张磁盘上恰好有一条 id 为 "e" 的边，就会被**放行**）；
    # [["e"]] 这种则直接 TypeError。与 removedNodeIds 同一口径：形状不对就作废整份举证。
    disk = _canvas_with(_nodes(3), [_edge("e", "n0", "n1")])
    incoming = _canvas_with(_nodes(3), [])
    for bad_edge_ids in ("e1", [["e"]]):
        decision = decide_destructive_write(
            disk=disk,
            incoming=incoming,
            source="renderer",
            deletion_intent={
                "version": 1,
                "operationId": "op-edge-shape",
                "removedNodeIds": [],
                "removedEdgeIds": bad_edge_ids,
            },
        )
        assert decision.kind == "reject"
        assert decision.reason == "missing_deletion_evidence"


# ── 举证被丢弃要留痕（禁止静默失败）──────────────────────────────
# Why: 丢弃不改裁决（规格语义就是"条件不满足就丢弃"），但"没提交举证"与
# "提交了但被丢弃"是两种不同的修法，而两者都只表现为 missing_deletion_evidence。
# 日志必须能分清是哪一种、是哪条验收条件不满足。


def test_丢弃渲染端举证时按验收条件记_warning(caplog):
    cases = [
        ("not-an-object", "object"),
        ({"version": 1, "operationId": "", "removedNodeIds": []}, "operationId"),
        ({"version": 1, "operationId": "op", "removedNodeIds": "n20"}, "removedNodeIds"),
        (
            {"version": 1, "operationId": "op", "removedNodeIds": [], "removedEdgeIds": "e1"},
            "removedEdgeIds",
        ),
        ({"version": 9, "operationId": "op", "removedNodeIds": []}, "version"),
    ]
    for intent, condition in cases:
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="canvas.shrink_guard"):
            decision = decide_destructive_write(
                disk=_canvas(_nodes(50)),
                incoming=_canvas(_nodes(20)),
                source="renderer",
                deletion_intent=intent,
            )
        # 记日志不改变裁决。
        assert decision.kind == "reject"
        assert decision.reason == "missing_deletion_evidence"
        messages = [record.getMessage() for record in caplog.records]
        assert len(messages) == 1, (intent, messages)
        assert "deletionIntent" in messages[0]
        assert condition in messages[0]


def test_丢弃内部写者举证时按验收条件记_warning(caplog):
    # 内部写者这条路径不校验 reason——**校验 reason 本身就不该在这条路径上**；
    # 把它当成验收条件，会把一条不存在的条件钉成契约。
    # operationId 一栏按 trim 口径：`"   "` 也算没给。
    cases = [
        ({"operationId": "", "reason": "node-id-migration", "removedNodeIds": []}, "operationId"),
        ({"operationId": "   ", "reason": "node-id-migration", "removedNodeIds": []}, "operationId"),
        (
            {"operationId": "op", "reason": "node-id-migration", "removedNodeIds": [["n20"]]},
            "removedNodeIds",
        ),
    ]
    for intent, condition in cases:
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="canvas.shrink_guard"):
            decision = decide_destructive_write(
                disk=_canvas(_nodes(50)),
                incoming=_canvas(_nodes(20)),
                source="internal",
                system_mutation_intent=intent,
            )
        assert decision.kind == "reject"
        assert decision.reason == "missing_deletion_evidence"
        messages = [record.getMessage() for record in caplog.records]
        assert len(messages) == 1, (intent, messages)
        assert "systemMutationIntent" in messages[0]
        assert condition in messages[0]


def test_没提交举证时不记_warning(caplog):
    # Why: 多数保存本来就没有删除。若"没提交举证"也记 warning，真正被丢弃的
    # 坏举证会被埋在噪音里，日志也就没人看了。
    with caplog.at_level(logging.WARNING, logger="canvas.shrink_guard"):
        decision = decide_destructive_write(
            disk=_canvas(_nodes(50)), incoming=_canvas(_nodes(20)), source="renderer"
        )
    assert decision.kind == "reject"
    assert caplog.records == []


def test_来源隔离_按设计没被检查的那份举证不记_warning(caplog):
    # Why: 内部写者路径根本不看 deletionIntent。为一份**按设计被忽略**的举证
    # 记 warning 只会产生噪音，并把读者指向错误的修法。
    removed = [n["id"] for n in _nodes(50)[20:]]
    with caplog.at_level(logging.WARNING, logger="canvas.shrink_guard"):
        decision = decide_destructive_write(
            disk=_canvas(_nodes(50)),
            incoming=_canvas(_nodes(20)),
            source="internal",
            deletion_intent={"version": 1, "operationId": "", "removedNodeIds": removed},
            system_mutation_intent={
                "operationId": "op-log",
                "reason": "node-id-migration",
                "removedNodeIds": removed,
                "allowHighBlast": True,
            },
        )
    assert decision.kind == "allow"
    assert caplog.records == []


def test_级联删边的端点集取真的消失了的那一份_不是声称要删的那一份():
    # Why 这条钉住级联授权的端点口径：
    #   级联授权只认**本次真的从画布上消失了的节点**，
    #   不是举证里声称要删的全部 id（`intended_node_ids`）。
    #
    # 构造：声称删 n0 与 n5，但 **n5 仍在入站画布里**（只是被声称）。被删的边 e5
    # 两端是 n5 / n6。
    #   · 若按声称集：n5 ∈ 声称集 → e5 视为级联 → 放行
    #   · 按实际消失集：n5 没消失 → e5 不是级联 → 拒绝
    # 用不含 suspicious 的规模，避免裁决落到二次确认那一支。
    disk = _canvas_with(
        [{"id": f"n{i}", "type": "image", "positions": {"freeform": {"x": 0.0, "y": 0.0}}} for i in range(10)],
        [{"id": "e5", "source": "n5", "target": "n6", "type": "derivation"}],
    )
    incoming_nodes = [
        {"id": f"n{i}", "type": "image", "positions": {"freeform": {"x": 0.0, "y": 0.0}}}
        for i in range(10)
        if i != 0
    ]
    incoming = _canvas_with(incoming_nodes, [])

    decision = decide_destructive_write(
        disk=disk,
        incoming=incoming,
        source="renderer",
        deletion_intent={
            "operationId": "op-cascade",
            "removedNodeIds": ["n0", "n5"],  # n5 其实还在
            "removedEdgeIds": [],
        },
    )
    assert decision.kind == "reject"
    assert decision.reason == "missing_deletion_evidence"
    assert decision.missing_edge_ids == ("e5",)


def test_边的另一端真的消失了时_级联授权生效():
    # 上一条的正面：e5 换成挂在 n0（真的被删了）上的边，同一份举证就成立。
    disk = _canvas_with(
        [{"id": f"n{i}", "type": "image", "positions": {"freeform": {"x": 0.0, "y": 0.0}}} for i in range(10)],
        [{"id": "e0", "source": "n0", "target": "n6", "type": "derivation"}],
    )
    incoming = _canvas_with(
        [
            {"id": f"n{i}", "type": "image", "positions": {"freeform": {"x": 0.0, "y": 0.0}}}
            for i in range(1, 10)
        ],
        [],
    )
    decision = decide_destructive_write(
        disk=disk,
        incoming=incoming,
        source="renderer",
        deletion_intent={"operationId": "op-cascade-2", "removedNodeIds": ["n0"]},
    )
    assert decision.kind == "allow"


def test_removedEdgeIds_为_null_时整条举证作废():
    # Why 判据是 removedEdgeIds 缺键或为数组——缺键才匹配，`null` 不是数组，
    # 判为假 → **整条作废**。不能把 `.get()` 的 None 当成"没给"，否则 null 就被收下了。
    # "缺失 ≠ null"在**安全判据**上必须分清。
    decision = decide_destructive_write(
        disk=_canvas(_nodes(20)),
        incoming=_canvas(_nodes(19)),
        source="renderer",
        deletion_intent={
            "operationId": "op-null-edges",
            "removedNodeIds": [_nodes(20)[-1]["id"]],
            "removedEdgeIds": None,
        },
    )
    assert decision.kind == "reject"
    assert decision.reason == "missing_deletion_evidence"


def test_version_为_null_时整条举证作废():
    # 同上：规格是 version 缺键或为 1，null 一个都不满足。
    decision = decide_destructive_write(
        disk=_canvas(_nodes(20)),
        incoming=_canvas(_nodes(19)),
        source="renderer",
        deletion_intent={
            "operationId": "op-null-version",
            "version": None,
            "removedNodeIds": [_nodes(20)[-1]["id"]],
        },
    )
    assert decision.kind == "reject"
    assert decision.reason == "missing_deletion_evidence"


def test_queue_paused_也启用第二档锁定():
    # Why `GUARDED_GENERATION_STATUSES` 是**四态**，比
    # `ERROR_STATUSES` 那三态多一个 `queue_paused`。排队暂停不是"出错"，但它同样是
    # 在途生成——漏掉它，排队中的节点会被渲染端的旧快照覆写。
    disk = _canvas([{**_nodes(1)[0], "data": {"status": "queue_paused", "errorReason": "disk"}}])
    incoming = _canvas([
        {**_nodes(1)[0], "data": {"status": "pending", "errorReason": "stale"}}
    ])
    out = sanitize_server_owner_data(incoming, disk)
    assert out["nodes"][0]["data"] == {"status": "queue_paused", "errorReason": "disk"}


def test_第二档锁定是七个键():
    # `GUARDED_GENERATION_DATA_KEYS` 共七个：
    # status / errorMessage 之外，`generationStartedAt` 与两个
    # `estimatedRemainingWait*` 都是排障要用的，`error` / `errorReason` 是失败原因。
    disk = _canvas([
        {**_nodes(1)[0], "data": {
            "status": "error",
            "error": "E1", "errorMessage": "m1", "errorReason": "r1",
            "generationStartedAt": "t1",
            "estimatedRemainingWaitSeconds": 1,
            "estimatedRemainingWaitMinutes": 2,
        }}
    ])
    incoming = _canvas([
        {**_nodes(1)[0], "data": {
            "status": "pending",
            "error": "E2", "errorMessage": "m2", "errorReason": "r2",
            "generationStartedAt": "t2",
            "estimatedRemainingWaitSeconds": 9,
            "estimatedRemainingWaitMinutes": 9,
        }}
    ])
    out = sanitize_server_owner_data(incoming, disk)
    assert out["nodes"][0]["data"] == {
        "status": "error",
        "error": "E1", "errorMessage": "m1", "errorReason": "r1",
        "generationStartedAt": "t1",
        "estimatedRemainingWaitSeconds": 1,
        "estimatedRemainingWaitMinutes": 2,
    }


def test_来源隔离是单向的_渲染端也能用内部举证():
    # Why 两处守卫**刻意不对称**：
    #   · `deletionIntent`        —— `isRendererSave && 有合法 operationId`（只有渲染端能用）
    #   · `systemMutationIntent`  —— 只看 `有合法 operationId`，**不区分 `source`**
    # 所以渲染端一次保存带上 systemMutationIntent 时，两者的 removedNodeIds 是**并集**。
    #
    # 若做成互斥，渲染端带上 systemMutationIntent 的那份举证就整份失效。
    # 用 20 → 10 这种**不命中 suspicious** 的规模才能区分：命中阈值的话，两种
    # 实现都会走到二次确认那一支，这条用例就什么都不证明。
    removed = [n["id"] for n in _nodes(20)[10:]]
    intent = {
        "operationId": "op-union",
        "reason": "node-id-migration",
        "removedNodeIds": removed,
        "allowHighBlast": True,
    }

    # 反方向仍然隔离：内部写者不认 deletionIntent（由上面那条钉）。
    # 这一条钉正方向：**渲染端认 systemMutationIntent**，两者是并集不是互斥。
    renderer = decide_destructive_write(
        disk=_canvas(_nodes(20)),
        incoming=_canvas(_nodes(10)),
        source="renderer",
        system_mutation_intent=intent,
    )
    assert renderer.kind == "allow"

    # 并集的另一半：两种举证各出一半 id，合起来才够授权。
    half_deletion = [n["id"] for n in _nodes(20)[10:15]]
    half_system = [n["id"] for n in _nodes(20)[15:]]
    both = decide_destructive_write(
        disk=_canvas(_nodes(20)),
        incoming=_canvas(_nodes(10)),
        source="renderer",
        deletion_intent={"operationId": "op-u1", "removedNodeIds": half_deletion},
        system_mutation_intent={"operationId": "op-u2", "removedNodeIds": half_system},
    )
    assert both.kind == "allow"


def _nested(depth: int) -> Any:
    """depth 层嵌套的数组，用来喂"日志值"的深度封顶。"""
    value: Any = "x"
    for _ in range(depth):
        value = [value]
    return value


def test_举证里塞超大值时_日志行仍然封顶且不抛异常(caplog):
    # Why: 举证来自请求体（体积有上限），日志不许把它整体物化。
    # 这里钉住**结果面**：日志行不随输入增长、超大 int 的十进制转换（CPython
    # int_max_str_digits）不许把日志升级成 500。
    # 注意：对 `repr(value)` 截断到固定长度与"先在输入侧收敛"在**结果**上是一样的（都短），
    # 差别只在分配与耗时——那一面断言钉不住，所以在下一条用例里用 tracemalloc
    # 钉峰值分配。
    cases = [
        ({"version": "x" * (1 << 20), "operationId": "op-huge", "removedNodeIds": []}, "version"),
        ({"version": 10**5000, "operationId": "op-bigint", "removedNodeIds": []}, "version"),
        (
            {"version": 1, "operationId": "op-many", "removedNodeIds": [1] * 100000},
            "removedNodeIds",
        ),
        ({"version": 1, "operationId": "op-deep", "removedNodeIds": _nested(2000)}, "removedNodeIds"),
    ]
    for intent, condition in cases:
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="canvas.shrink_guard"):
            decision = decide_destructive_write(
                disk=_canvas(_nodes(50)),
                incoming=_canvas(_nodes(20)),
                source="renderer",
                deletion_intent=intent,
            )
        assert decision.kind == "reject"
        assert decision.reason == "missing_deletion_evidence"
        messages = [record.getMessage() for record in caplog.records]
        assert len(messages) == 1, messages
        assert condition in messages[0]
        assert len(messages[0]) < 300, len(messages[0])


def test_超大举证只在输入侧收敛_日志不该把它整体物化(caplog):
    # Why: 对 `repr(value)` 截断到固定长度的**结果**虽然一样短，分配却照旧（先把整块输入
    # 物化出来再切）。结果面断言钉不住这一条，所以用 tracemalloc
    # 钉**峰值分配**：这是确定性的，不依赖机器速度。
    cases = [
        {"version": "x" * (1 << 20), "operationId": "op-huge", "removedNodeIds": []},
        {"version": 1, "operationId": "op-many", "removedNodeIds": [1] * 1000000},
    ]
    for intent in cases:
        caplog.clear()
        tracemalloc.start()
        with caplog.at_level(logging.WARNING, logger="canvas.shrink_guard"):
            decision = decide_destructive_write(
                disk=_canvas(_nodes(50)),
                incoming=_canvas(_nodes(20)),
                source="renderer",
                deletion_intent=intent,
            )
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        assert decision.kind == "reject"
        # 上界取宽松值：收敛后峰值远低于它；没收敛则要把整块输入物化，峰值高出一个数量级。
        assert peak < 256 * 1024, peak


def test_sanitize_入站形状不可读_原样返回而不是抛异常():
    disk = _canvas(_nodes(1))
    for junk in (["not", "a", "canvas"], "canvas", None, {"version": 1, "mode": "freeform"}):
        # Why: 不能返回一份"看起来正常"的空画布——那会把"形状坏了"从第一道闸
        # 眼前抹掉，一次坏保存会变成一次静默清空。
        assert sanitize_server_owner_data(junk, disk) == junk  # type: ignore[arg-type]


def test_sanitize_入站_nodes_不是数组_原样返回():
    incoming = _canvas(_nodes(1)) | {"nodes": "oops"}  # type: ignore[typeddict-item]
    assert sanitize_server_owner_data(incoming, _canvas(_nodes(1))) == incoming


def test_sanitize_磁盘侧认不出这个节点时按空对象处理_剥掉服务端字段():
    # Why 判据：**认不出磁盘那一份时 existingData 退化成空对象**，于是每个锁定键
    # 的 existingValue 都是 undefined，全部从入站删掉。磁盘上没有这个节点也一样，
    # 不能早退后按入站内容收下——那等于让一个磁盘上还没有的节点把服务端字段带进画布落盘。
    # 磁盘侧整个读不出来（nodes 不是数组）时同理：所有节点都被当成"未知"。
    incoming = _canvas([{**_nodes(1)[0], "data": {"cloudTaskId": "stale", "keep": 1}}])
    out = sanitize_server_owner_data(incoming, _canvas_with([], []) | {"nodes": "oops"})  # type: ignore[typeddict-item]
    assert out["nodes"][0]["data"] == {"keep": 1}


def test_sanitize_元素顺序与坏形状元素都被保留():
    # Why: 非对象元素被过滤掉的话，第一道闸就读不到 invalid-canvas-shape；
    # data 不是对象时（dict("oops") 会 ValueError）也不能把节点改写成"正常"样子。
    disk = _canvas([{**_nodes(1)[0], "data": {"cloudTaskId": "disk-task"}}])
    incoming = _canvas_with([{**_nodes(1)[0], "data": "oops"}, "junk"], [])
    out = sanitize_server_owner_data(incoming, disk)
    assert out["nodes"][0]["data"] == "oops"
    assert out["nodes"][1] == "junk"


def test_入站不得凭空长出服务端字段_磁盘没有的会被删掉():
    # Why: 清单两条用例里磁盘侧都带着那些键，`else: data.pop(...)` 这一支
    # （磁盘没有 → 入站也不许有）从没被走过。少这一支，渲染端可以自己造
    # refundStatus / refundedCredits 这类服务端字段并落盘。
    disk = _canvas([{**_nodes(1)[0], "data": {"cloudTaskId": "disk-task"}}])
    incoming = _canvas([
        {**_nodes(1)[0], "data": {"cloudTaskId": "stale", "refundStatus": "refunded"}}
    ])
    out = sanitize_server_owner_data(incoming, disk)
    assert out["nodes"][0]["data"] == {"cloudTaskId": "disk-task"}


def test_入站只剩服务端字段_连_data_键都不留():
    # Why: "字段缺失"与"值为空对象"是两回事（models.py 的 round-trip 约定）。
    disk = _canvas([_nodes(1)[0]])
    incoming = _canvas([{**_nodes(1)[0], "data": {"cloudTaskId": "stale"}}])
    out = sanitize_server_owner_data(incoming, disk)
    assert "data" not in out["nodes"][0]


def test_磁盘上没有的节点原样收下():
    # Why: 没有这条，一个"磁盘上找不到就把节点丢掉"的实现也能让清单全绿——
    # 而它的后果是每次保存都把新加的节点删掉。
    disk = _canvas([_nodes(1)[0]])
    incoming = _canvas([
        _nodes(1)[0],
        {**_nodes(1, prefix="new")[0], "data": {"status": "pending"}},
    ])
    out = sanitize_server_owner_data(incoming, disk)
    assert len(out["nodes"]) == 2
    assert out["nodes"][1]["data"] == {"status": "pending"}


def test_非_error_状态的节点不锁_status_入站可以推进状态():
    # Why: 清单只钉了"磁盘是 error → 锁"。反过来（磁盘在跑、入站把它推到
    # completed）若被锁住，状态永远停在旧值——锁定条件写反、或写成"永远锁
    # error 那两个键"，清单都照样全绿。
    disk = _canvas([{**_nodes(1)[0], "data": {"status": "running", "errorMessage": ""}}])
    incoming = _canvas([
        {**_nodes(1)[0], "data": {"status": "completed", "errorMessage": "stale"}}
    ])
    out = sanitize_server_owner_data(incoming, disk)
    assert out["nodes"][0]["data"] == {"status": "completed", "errorMessage": "stale"}


# ── 模糊测试：任意畸形形状都不抛异常 ────────────────────────────


def _random_canvas(rng: random.Random) -> Any:
    if rng.random() < 0.15:
        return rng.choice([None, 1, "canvas", [], {}])
    canvas: dict[str, Any] = {"version": 1, "mode": "freeform"}
    for field in ("nodes", "edges"):
        roll = rng.random()
        if roll < 0.18:
            continue  # 缺键
        if roll < 0.32:
            canvas[field] = rng.choice([None, 1, "oops", {}, True])
            continue
        entries: list[Any] = []
        for _ in range(rng.randrange(0, 4)):
            entry_roll = rng.random()
            if entry_roll < 0.18:
                entries.append(rng.choice([None, "junk", 7, ["n0"], {"no_id": True}]))
            elif entry_roll < 0.36:
                entries.append({"id": rng.choice(["", None, 3, ["n0"]]), "type": "image"})
            else:
                entries.append({
                    "id": f"{rng.choice('ne')}{rng.randrange(0, 3)}",
                    "source": rng.choice(["n0", ["n0"], None, {"a": 1}]),
                    "target": rng.choice(["n1", 5, None]),
                    "type": "derivation",
                    "data": rng.choice([{}, {"status": "error"}, None, "oops"]),
                })
        canvas[field] = entries
    return canvas


def _random_intent(rng: random.Random, *, with_reason: bool) -> Any:
    if rng.random() < 0.2:
        return rng.choice([None, "op", 1, ["op"]])
    intent: dict[str, Any] = {
        "operationId": rng.choice(["op-1", "", None, 7]),
        "removedNodeIds": rng.choice([[f"n{i}" for i in range(3)], [], None, "n0", [["n0"]], 3]),
        "removedEdgeIds": rng.choice([["e0", "e1"], [], None, "e0", [["e0"]], 5]),
        "highBlastConfirmed": rng.choice([True, False, "yes", None]),
        "allowHighBlast": rng.choice([True, False, 1, None]),
    }
    if with_reason:
        intent["reason"] = rng.choice(["node-id-migration", "not-in-whitelist", None])
    else:
        intent["version"] = rng.choice([1, 2, None])
    return intent


def _truncated_copy(canvas: Any) -> Any:
    """磁盘画布的截断副本：少掉最后一个节点 / 边。

    Why: 完全随机的两份画布很难凑出"磁盘有、入站没有"的 id，护栏就会一直走
    最前面那条"无删除 → 放行"的短路，举证解析根本不被执行。用截断副本喂进去，
    "真有删除 + 畸形举证"这条路径才吃得上随机形状。
    """
    if not isinstance(canvas, dict):
        return canvas
    truncated = dict(canvas)
    for field in ("nodes", "edges"):
        entries = truncated.get(field)
        if isinstance(entries, list) and entries:
            truncated[field] = entries[:-1]
    return truncated


def _assert_decision(decision: Any) -> None:
    assert decision.kind in ("allow", "reject")
    assert decision.reason in (
        None,
        "missing_deletion_evidence",
        "high_blast_confirmation_required",
    )


def test_任意畸形形状_两个公开函数都返回而不是抛异常():
    # Why: 契约是"返回裁决 / 返回画布"。入站画布来自 json.loads、磁盘侧可能是
    # 手改过的文件，一次未捕获的异常就是 500。固定种子保证可复现。
    rng = random.Random(20260920)
    for _ in range(2000):
        disk = _random_canvas(rng)
        incoming = _random_canvas(rng)
        source = rng.choice(("renderer", "internal", "mcp"))
        deletion_intent = _random_intent(rng, with_reason=False)
        system_intent = _random_intent(rng, with_reason=True)

        # 两条入站候选都过一遍：纯随机形状 + 磁盘的截断副本（保证真的少了东西）。
        for candidate in (incoming, _truncated_copy(disk)):
            _assert_decision(
                decide_destructive_write(
                    disk=disk,
                    incoming=candidate,
                    source=source,
                    deletion_intent=deletion_intent,
                    system_mutation_intent=system_intent,
                )
            )

        out = sanitize_server_owner_data(incoming, disk)
        if isinstance(incoming, dict) and isinstance(incoming.get("nodes"), list):
            # 节点一个不多一个不少——既不凭空造节点，也不丢节点。
            assert isinstance(out, dict)
            assert len(out["nodes"]) == len(incoming["nodes"])
        else:
            assert out == incoming


# ── P-437：旧空卡快照不得清空已落图节点的绑定 ─────────────────────
# 判据：入站节点若仍是空卡快照（isEmpty:true、无 assetId/path），不得覆盖磁盘上
# 同一 id 已落图节点的 assetId / isEmpty / data.path / data.name。


def _filled_image_node() -> dict[str, Any]:
    return {
        **_nodes(1)[0],
        "assetId": "asset-968c",
        "isEmpty": False,
        "data": {
            "name": "成片.png",
            "path": "output_files/968c/成片.png",
            "prompt": "画一只猫",
            "model_id": "flux3_klein_t2i",
        },
    }


def _stale_empty_card_node() -> dict[str, Any]:
    return {
        **_nodes(1)[0],
        "isEmpty": True,
        "data": {
            "name": "空白图片卡",
            "prompt": "画一只猫",
            "model_id": "flux3_klein_t2i",
        },
    }


def test_旧空卡快照不得清空已落图节点的assetId与投影():
    out = sanitize_server_owner_data(
        _canvas([_stale_empty_card_node()]), _canvas([_filled_image_node()])
    )
    node = out["nodes"][0]
    assert node["assetId"] == "asset-968c"
    assert node["isEmpty"] is False
    assert node["data"]["path"] == "output_files/968c/成片.png"
    assert node["data"]["name"] == "成片.png"


def test_换另一个非空assetId仍然允许():
    replacement = {
        **_stale_empty_card_node(),
        "assetId": "asset-new",
        "isEmpty": False,
        "data": {
            "name": "新图.png",
            "path": "output_files/new.png",
            "prompt": "画一只狗",
            "model_id": "flux3_klein_t2i",
        },
    }
    out = sanitize_server_owner_data(
        _canvas([replacement]), _canvas([_filled_image_node()])
    )
    node = out["nodes"][0]
    assert node["assetId"] == "asset-new"
    assert node["data"]["path"] == "output_files/new.png"


def test_磁盘没有该节点时旧空卡原样保留():
    incoming = _canvas([_stale_empty_card_node()])
    out = sanitize_server_owner_data(incoming, _canvas([]))
    assert out == incoming


def test_两边都是空卡时不动():
    disk = _canvas([_stale_empty_card_node()])
    incoming = _canvas([_stale_empty_card_node()])
    out = sanitize_server_owner_data(incoming, disk)
    assert out == incoming


def test_成品卡没有isEmpty键时旧空卡的true也不许带回来():
    disk_node = _filled_image_node()
    disk_node.pop("isEmpty", None)
    out = sanitize_server_owner_data(
        _canvas([_stale_empty_card_node()]), _canvas([disk_node])
    )
    node = out["nodes"][0]
    assert "isEmpty" not in node
    assert node["assetId"] == "asset-968c"
