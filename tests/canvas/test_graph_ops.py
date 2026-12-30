"""画布图操作：删节点与边差。

最要紧的一条：**边差是拿初始画布比的**。拿中间态去比，解组/提升带出来的边就会漏报，
而那份差要交给第二道闸当举证——少报一条就是一次 409。
"""

from canvas.graph_ops import (
    delete_nodes,
    filter_present_ids,
    remove_node,
    remove_nodes_with_edge_diff,
    ungroup_in_canvas,
)


def _node(node_id: str, **extra: object) -> dict:
    return {"id": node_id, "type": "image", "positions": {}, **extra}


def _edge(edge_id: str, source: str, target: str) -> dict:
    return {"id": edge_id, "source": source, "target": target, "type": "derivation"}


def _canvas(nodes: list[dict], edges: list[dict] | None = None) -> dict:
    return {"version": 1, "mode": "freeform", "nodes": nodes, "edges": edges or []}


# ── 删单个节点 ──────────────────────────────────────────────────────


def test_删节点_连带删掉挂在它身上的边_两个方向都删():
    canvas = _canvas(
        [_node("a"), _node("b"), _node("c")],
        [_edge("e-in", "a", "b"), _edge("e-out", "b", "c"), _edge("e-other", "a", "c")],
    )
    out = remove_node(canvas, "b")
    assert [n["id"] for n in out["nodes"]] == ["a", "c"]
    # 从 b 出发的、和指回 b 的，都删；与 b 无关的留着
    assert [e["id"] for e in out["edges"]] == ["e-other"]


def test_删节点_不存在的_id_是空操作():
    canvas = _canvas([_node("a")], [_edge("e1", "a", "a")])
    out = remove_node(canvas, "gone")
    assert out["nodes"] == canvas["nodes"]
    assert out["edges"] == canvas["edges"]


def test_删节点_不动别的字段():
    canvas = {**_canvas([_node("a")]), "hiddenAssetIds": ["x"]}
    assert remove_node(canvas, "a")["hiddenAssetIds"] == ["x"]


# ── 批量删 + 边差 ───────────────────────────────────────────────────


def test_批量删_回的是边差_不只是这次删掉的():
    canvas = _canvas(
        [_node("a"), _node("b"), _node("c")],
        [_edge("e1", "a", "b"), _edge("e2", "b", "c"), _edge("e3", "a", "c")],
    )
    out = remove_nodes_with_edge_diff(canvas, canvas, ["a", "b"])
    assert [n["id"] for n in out["canvas"]["nodes"]] == ["c"]
    assert sorted(out["removedEdgeIds"]) == ["e1", "e2", "e3"]
    assert out["addedEdges"] == []


def test_边差拿初始画布比_初始有而现在没了的都算进来():
    # Why 这条是这一块存在的理由：调用方在这之前可能已经解过组、提升过主节点，
    # 那几步也会动边。拿中间态去比，**被中间步骤删掉的边就漏报了**——
    # 而 removedEdgeIds 要交给第二道闸当举证，少报一条就是一次 409。
    initial = _canvas([_node("a"), _node("b"), _node("c")], [_edge("e1", "a", "b")])
    # 中间态：解组/提升那一步已经把 e1 删掉了
    intermediate = _canvas([_node("a"), _node("b"), _node("c")], [])

    out = remove_nodes_with_edge_diff(initial, intermediate, ["a"])

    assert out["removedEdgeIds"] == ["e1"]  # 虽然这次删的是节点 a，但 e1 的消失也要报


def test_中间态加了又删的边_两边都不出现():
    # Why 两个方向的判据**不对称**，各自只看一端：removed 看"初始有、现在没了"，
    # added 看"现在有、初始没有"。一条从没上过盘的边，哪一端都不该出现
    # ——它不该进删除举证（举证比的是磁盘上那份画布），也不该广播给渲染端（它没见过）。
    initial = _canvas([_node("a"), _node("b")], [])
    intermediate = _canvas([_node("a"), _node("b")], [_edge("e-new", "a", "b")])

    out = remove_nodes_with_edge_diff(initial, intermediate, ["a"])  # e-new 挂在 a 上，被删

    assert out["removedEdgeIds"] == []
    assert out["addedEdges"] == []


def test_中间态加出来的边_活到最后就进_addedEdges():
    initial = _canvas([_node("a"), _node("b"), _node("c")], [])
    intermediate = _canvas(
        [_node("a"), _node("b"), _node("c")], [_edge("e-new", "b", "c")]
    )

    out = remove_nodes_with_edge_diff(initial, intermediate, ["a"])

    assert out["addedEdges"] == [_edge("e-new", "b", "c")]


def test_空的删除列表_原样返回_差为空():
    canvas = _canvas([_node("a")], [_edge("e1", "a", "a")])
    out = remove_nodes_with_edge_diff(canvas, canvas, [])
    assert out["removedEdgeIds"] == []
    assert out["addedEdges"] == []
    assert out["canvas"]["nodes"] == canvas["nodes"]


# ── 挑画布上真的有的 id ─────────────────────────────────────────────


def test_缺的_id_静默忽略_顺序跟随入参():
    # Why 静默：删除是幂等的——"把它删掉"跑两次不该第二次失败。
    # 渲染端重试、或两个客户端同时删同一个节点，都会走到这里。
    canvas = _canvas([_node("a"), _node("b")])
    assert filter_present_ids(canvas, ["b", "gone", "a"]) == ["b", "a"]


def test_全都不在时回空():
    assert filter_present_ids(_canvas([_node("a")]), ["x", "y"]) == []


def test_空入参回空():
    assert filter_present_ids(_canvas([_node("a")]), []) == []


# ── 解组 ────────────────────────────────────────────────────────────


def test_解组_子节点坐标从相对转绝对():
    canvas = {
        "version": 1,
        "mode": "freeform",
        "nodes": [
            _node("g1", type="group", positions={"freeform": {"x": 100, "y": 200}}),
            _node("c1", parentId="g1", positions={"freeform": {"x": 10, "y": 20}}),
        ],
        "edges": [],
    }
    out = ungroup_in_canvas(canvas, "g1")
    assert out["removed"] is True
    assert out["removedNodeIds"] == ["g1"]
    assert [n["id"] for n in out["canvas"]["nodes"]] == ["c1"]
    assert out["canvas"]["nodes"][0]["positions"]["freeform"] == {"x": 110, "y": 220}


def test_解组_去掉的是_parentId_这个键不是设成_null():
    # "字段缺失 ≠ 值为 null" 是本项目的立身约定——null 的 parentId 会被第一道闸拒。
    canvas = {
        "version": 1,
        "mode": "freeform",
        "nodes": [
            _node("g1", type="group", positions={"freeform": {"x": 0, "y": 0}}),
            _node("c1", parentId="g1", positions={"freeform": {"x": 1, "y": 1}}),
        ],
        "edges": [],
    }
    out = ungroup_in_canvas(canvas, "g1")
    assert "parentId" not in out["canvas"]["nodes"][0]


def test_解组_按组的全部模式转_不只当前模式():
    # 只转当前模式的话，切一次视图就会看到子节点跳回相对坐标的位置。
    canvas = {
        "version": 1,
        "mode": "freeform",
        "nodes": [
            _node(
                "g1",
                type="group",
                positions={"freeform": {"x": 100, "y": 200}, "workflow": {"x": 5, "y": 6}},
            ),
            _node(
                "c1",
                parentId="g1",
                positions={"freeform": {"x": 10, "y": 20}, "workflow": {"x": 1, "y": 2}},
            ),
        ],
        "edges": [],
    }
    positions = ungroup_in_canvas(canvas, "g1")["canvas"]["nodes"][0]["positions"]
    assert positions["freeform"] == {"x": 110, "y": 220}
    assert positions["workflow"] == {"x": 6, "y": 8}


def test_解组_组缺当前模式的坐标时整个不动它():
    # Why 宁可不做：子节点坐标是相对组的。组在那个模式下没有原点，"转成绝对"就没有
    # 意义——硬转会得到一批原点落在 (0,0) 的节点，渲染端全画到画布左上角。
    canvas = {
        "version": 1,
        "mode": "workflow",
        "nodes": [
            _node("g1", type="group", positions={"freeform": {"x": 1, "y": 1}}),
            _node("c1", parentId="g1", positions={"workflow": {"x": 10, "y": 10}}),
        ],
        "edges": [],
    }
    out = ungroup_in_canvas(canvas, "g1")
    assert out["removed"] is False
    assert out["canvas"] is canvas  # 返回的仍是同一个对象（未拷贝）
    assert out["error"]["code"] == "incomplete-positions"
    assert out["error"]["mode"] == "workflow"
    assert out["error"]["availableModes"] == ["freeform"]


def test_解组_不是组或不存在时是空操作():
    canvas = _canvas([_node("n1")])
    assert ungroup_in_canvas(canvas, "n1")["removed"] is False
    assert ungroup_in_canvas(canvas, "gone")["removed"] is False


def test_删节点入口_空入参回空且不动画布():
    canvas = _canvas([_node("a")])
    out = delete_nodes(canvas, [])
    assert out["removedNodeIds"] == []
    assert out["canvas"] is canvas


def test_删节点入口_全是不存在的_id_回空():
    canvas = _canvas([_node("a")])
    assert delete_nodes(canvas, ["x", "y"])["removedNodeIds"] == []


def test_删节点入口_普通节点_带边一起删():
    canvas = _canvas([_node("a"), _node("b")], [_edge("e1", "a", "b")])
    out = delete_nodes(canvas, ["a"])
    assert [n["id"] for n in out["canvas"]["nodes"]] == ["b"]
    assert out["removedNodeIds"] == ["a"]
    assert out["removedEdgeIds"] == ["e1"]


def test_删节点入口_删组时先解组_子节点活下来且坐标转绝对():
    # 顺序不能换：先删的话，组一没，子节点的相对坐标就没有原点，会全被画到 (0,0)。
    canvas = {
        "version": 1,
        "mode": "freeform",
        "nodes": [
            _node("g1", type="group", positions={"freeform": {"x": 100, "y": 200}}),
            _node("c1", parentId="g1", positions={"freeform": {"x": 10, "y": 20}}),
        ],
        "edges": [],
    }
    out = delete_nodes(canvas, ["g1"])
    assert [n["id"] for n in out["canvas"]["nodes"]] == ["c1"]
    assert out["canvas"]["nodes"][0]["positions"]["freeform"] == {"x": 110, "y": 220}


def test_删节点入口_组与子节点同时删时_子节点不留在重挂名单里():
    # 解组动过它、但同一次调用里又把它删了 → 不该广播（渲染端会去找一个不存在的节点）。
    canvas = {
        "version": 1,
        "mode": "freeform",
        "nodes": [
            _node("g1", type="group", positions={"freeform": {"x": 0, "y": 0}}),
            _node("c1", parentId="g1", positions={"freeform": {"x": 1, "y": 1}}),
        ],
        "edges": [],
    }
    out = delete_nodes(canvas, ["g1", "c1"])
    assert out["canvas"]["nodes"] == []
    assert out["updatedNodes"] == []


def test_删节点入口_解组过的活着的子节点_进重挂名单():
    canvas = {
        "version": 1,
        "mode": "freeform",
        "nodes": [
            _node("g1", type="group", positions={"freeform": {"x": 0, "y": 0}}),
            _node("c1", parentId="g1", positions={"freeform": {"x": 1, "y": 1}}),
        ],
        "edges": [],
    }
    out = delete_nodes(canvas, ["g1"])
    assert [n["id"] for n in out["updatedNodes"]] == ["c1"]


def test_删节点入口_删槽位组主图时继任者被提上来():
    canvas = {
        "version": 1,
        "mode": "freeform",
        "nodes": [
            {"id": "main", "type": "image", "positions": {}, "groupId": "asset-1", "round": 0},
            {"id": "next", "type": "image", "positions": {}, "groupId": "asset-1",
             "round": 1, "meta": {"hidden": True}},
        ],
        "edges": [],
    }
    out = delete_nodes(canvas, ["main"])
    assert [n["id"] for n in out["canvas"]["nodes"]] == ["next"]
    assert out["canvas"]["nodes"][0]["meta"]["hidden"] is False
    assert [n["id"] for n in out["updatedNodes"]] == ["next"]


def test_删节点入口_边差拿初始画布算_解组带出的边变也算():
    canvas = {
        "version": 1,
        "mode": "freeform",
        "nodes": [
            _node("g1", type="group", positions={"freeform": {"x": 0, "y": 0}}),
            _node("c1", parentId="g1", positions={"freeform": {"x": 1, "y": 1}}),
            _node("outside"),
        ],
        "edges": [_edge("e-gc", "g1", "c1"), _edge("e-co", "c1", "outside")],
    }
    out = delete_nodes(canvas, ["g1"])
    # e-gc 挂在 g1 上，被删；e-co 与 g1 无关，留下
    assert out["removedEdgeIds"] == ["e-gc"]
    assert [e["id"] for e in out["canvas"]["edges"]] == ["e-co"]


def test_解组_别的组不受影响():
    canvas = {
        "version": 1,
        "mode": "freeform",
        "nodes": [
            _node("g1", type="group", positions={"freeform": {"x": 0, "y": 0}}),
            _node("g2", type="group", positions={"freeform": {"x": 0, "y": 0}}),
            _node("c2", parentId="g2", positions={"freeform": {"x": 9, "y": 9}}),
        ],
        "edges": [],
    }
    out = ungroup_in_canvas(canvas, "g1")
    assert sorted(n["id"] for n in out["canvas"]["nodes"]) == ["c2", "g2"]
    # 按 id 找，不按下标——留下的节点顺序会变（g2 还在原位排在前），按下标取会取错节点。
    by_id = {n["id"]: n for n in out["canvas"]["nodes"]}
    assert by_id["c2"]["positions"]["freeform"] == {"x": 9, "y": 9}  # 没动
    assert by_id["c2"]["parentId"] == "g2"  # 父还在，不变
