"""读面的服务层：列表、批量摘要、批量详情、搜索。

输入是画布 JSON（nodes/edges）与资产表；列表回过滤后的总数与一页摘要，
批量摘要按入参顺序只保留画布上存在的 id；批量详情先去重再回详情；
搜索默认查名字域与提示词域，点名才读正文。

"""

from pathlib import Path

from canvas.node_views import NodeDetailDeps, NodeDetailMemo
from canvas.read_surface import (
    build_group_child_ids_by_parent,
    count_canvas_nodes_for_assets,
    get_node_details,
    list_node_summaries,
    search_nodes,
    summarize_nodes_by_ids,
)


def _node(node_id: str, node_type: str = "image", **extra: object) -> dict:
    return {"id": node_id, "type": node_type, "positions": {}, **extra}


def _canvas(nodes: list[dict], edges: list[dict] | None = None) -> dict:
    return {"version": 1, "mode": "freeform", "nodes": nodes, "edges": edges or []}


# ── 列表 ────────────────────────────────────────────────────────────


def test_列表的_count_是过滤后的总数不是本页条数():
    # Why 这条最要紧：调用方靠 `count > len(nodes)` 判断"还有更多"。
    # 把它写成 len(这一页)，分页就永远显示"到底了"。
    canvas = _canvas([_node(f"n{i}") for i in range(8)])
    out = list_node_summaries(canvas, {}, limit=3)
    assert out["count"] == 8
    assert len(out["nodes"]) == 3
    assert [n["id"] for n in out["nodes"]] == ["n0", "n1", "n2"]


def test_列表_按类型过滤且_count_跟着变():
    canvas = _canvas([_node("i1", "image"), _node("v1", "video"), _node("i2", "image")])
    out = list_node_summaries(canvas, {}, node_type="video")
    assert out["count"] == 1
    assert [n["id"] for n in out["nodes"]] == ["v1"]


def test_列表_负偏移夹到零():
    # 负偏移在 slice 里会从尾部数起——传 -1 得到最后一条而不是从头。静默给另一批数据更坏。
    canvas = _canvas([_node(f"n{i}") for i in range(4)])
    out = list_node_summaries(canvas, {}, offset=-3, limit=2)
    assert [n["id"] for n in out["nodes"]] == ["n0", "n1"]


def test_列表_limit_为零表示全要而不是不要():
    # limit 为 0 表示取到末尾而不是取零条；否则不带 limit 的调用会拿到空页。
    canvas = _canvas([_node(f"n{i}") for i in range(4)])
    assert len(list_node_summaries(canvas, {}, limit=0)["nodes"]) == 4


def test_列表_不传_limit_时用默认页大小():
    from canvas.constants import DEFAULT_PAGE_LIMIT

    canvas = _canvas([_node(f"n{i}") for i in range(DEFAULT_PAGE_LIMIT + 5)])
    out = list_node_summaries(canvas, {})
    assert len(out["nodes"]) == DEFAULT_PAGE_LIMIT
    assert out["count"] == DEFAULT_PAGE_LIMIT + 5


# ── 批量摘要 ────────────────────────────────────────────────────────


def test_批量摘要_跳过画布上没有的_id_且顺序跟随入参():
    canvas = _canvas([_node("a"), _node("b"), _node("c")])
    out = summarize_nodes_by_ids(canvas, {}, ["c", "missing", "a"])
    assert out["presentIds"] == ["c", "a"]
    assert [s["id"] for s in out["summaries"]] == ["c", "a"]


def test_批量摘要_空入参回空():
    assert summarize_nodes_by_ids(_canvas([]), {}, []) == {"presentIds": [], "summaries": []}


# ── 批量详情 ────────────────────────────────────────────────────────


def test_批量详情_先去重且保留首次出现的顺序():
    # 不去重的话同一个节点问两遍就回两份详情，白花 token。
    canvas = _canvas([_node("a"), _node("b")])
    out = get_node_details(canvas, ["b", "a", "b"], deps=NodeDetailDeps())
    assert [d["id"] for d in out["nodes"]] == ["b", "a"]
    assert out["missing"] == []


def test_批量详情_回_missing_列表():
    canvas = _canvas([_node("a")])
    out = get_node_details(canvas, ["a", "gone"], deps=NodeDetailDeps())
    assert out["missing"] == ["gone"]


def test_批量详情_入出边一次建索引_每个节点只拿自己的():
    canvas = _canvas(
        [_node("a"), _node("b"), _node("c")],
        edges=[
            {"id": "e1", "source": "a", "target": "b", "type": "derivation"},
            {"id": "e2", "source": "b", "target": "c", "type": "derivation"},
        ],
    )
    out = get_node_details(canvas, ["b"], deps=NodeDetailDeps())
    detail = out["nodes"][0]
    assert [e["source"] for e in detail["incomingEdges"]] == ["a"]
    assert [e["target"] for e in detail["outgoingEdges"]] == ["c"]


def test_批量详情_只有真的需要才建组成员索引():
    # 只有画布上存在分组节点才建组成员索引——一个全是图片的画布不该付这个成本。
    deps = NodeDetailDeps()
    get_node_details(_canvas([_node("a")]), ["a"], deps=deps)
    assert deps.group_child_ids_by_parent == {}

    # 注意分组**要有子节点**才有得索引——空分组本身建出来的索引是空的，
    # 所以断言"g1 in 索引"要求画布里真的挂了那个子节点。
    deps2 = NodeDetailDeps()
    get_node_details(
        _canvas([_node("g1", "group"), _node("child", parentId="g1")]), ["g1"], deps=deps2
    )
    assert deps2.group_child_ids_by_parent == {"g1": ["child"]}


def test_批量详情_文本节点的记忆化跨调用生效():
    memo = NodeDetailMemo(generation=1, max_entries=8)
    deps = NodeDetailDeps(memo=memo)
    canvas = _canvas([_node("a")])
    first = get_node_details(canvas, ["a"], deps=deps)
    second = get_node_details(canvas, ["a"], deps=deps)
    assert list(memo.memo) == ["1:a:"]
    assert first == second


# ── 搜索 ────────────────────────────────────────────────────────────


def test_搜索_空查询直接回空而不是回全部():
    # 搜索框没输入时给全部，对一份 token 敏感的接口是灾难。
    canvas = _canvas([_node("a")])
    assert search_nodes(canvas, {}, query="   ") == {"count": 0, "matches": []}


def test_搜索_名字域查三处_资产名_身份名_插件_id():
    # Why 三个词**互不包含**：匹配是子串，用一个共同的词会让三个节点一起命中，
    # 断言就无法区分命中的是哪一个域。
    canvas = _canvas([
        _node("by-asset", assetId="a1"),
        _node("by-identity", "file", data={"name": "身份名.pdf"}),
        _node("by-plugin", "file", data={"pluginId": "comfyui"}),
        _node("nope"),
    ])
    assets = {"a1": {"name": "资产名.png"}}

    for needle, expected in (
        ("资产名", "by-asset"),
        ("身份名", "by-identity"),
        ("comfy", "by-plugin"),
    ):
        out = search_nodes(canvas, assets, query=needle)
        assert [m["id"] for m in out["matches"]] == [expected], needle
        assert out["matches"][0]["matchedField"] == "name"


def test_搜索_大小写不敏感且是子串():
    canvas = _canvas([_node("a", assetId="a1")])
    assets = {"a1": {"name": "Hello World.png"}}
    for needle in ("hello", "WORLD", "lo wo"):
        assert search_nodes(canvas, assets, query=needle)["count"] == 1, needle


def test_搜索_名字与提示词同时命中时报名字():
    # 名字域优先于提示词域——**else if** 语义：名字命中后不再看提示词。
    # 写成两个独立判断会让 matchedField 变成最后一个命中的那个。
    canvas = _canvas([_node("a", assetId="a1")])
    assets = {"a1": {"name": "猫", "metadata": {"prompt": "猫"}}}
    out = search_nodes(canvas, assets, query="猫")
    assert out["matches"][0]["matchedField"] == "name"


def test_搜索_提示词域也认_description():
    canvas = _canvas([_node("a", assetId="a1")])
    assets = {"a1": {"name": "无关", "metadata": {"description": "一只猫"}}}
    out = search_nodes(canvas, assets, query="一只猫")
    assert out["matches"][0]["matchedField"] == "prompt"


def test_搜索_默认不搜正文_点名才搜且要读盘(tmp_path: Path):
    (tmp_path / "a.md").write_text("正文里有暗号", encoding="utf-8")
    canvas = _canvas([_node("a", "text")])
    assets = {"a": {"path": "a.md"}}

    # 默认域是 name + prompt —— 正文里的词搜不到
    assert search_nodes(canvas, assets, query="暗号", base_dir=tmp_path)["count"] == 0
    # 显式点名 textContent 才读盘
    out = search_nodes(
        canvas, assets, query="暗号", fields=["textContent"], base_dir=tmp_path
    )
    assert out["count"] == 1
    assert out["matches"][0]["matchedField"] == "textContent"


def test_搜索_正文命中排在同批命中之后(tmp_path: Path):
    # 名字/提示词命中先入结果、正文命中后入——**顺序是有意的**，不是实现细节。
    (tmp_path / "hit.md").write_text("共同关键词", encoding="utf-8")
    canvas = _canvas([
        _node("named", assetId="a1"),
        _node("by-text", "text"),
    ])
    assets = {"a1": {"name": "共同关键词"}, "by-text": {"path": "hit.md"}}
    out = search_nodes(
        canvas, assets, query="共同关键词", fields=["name", "textContent"], base_dir=tmp_path
    )
    assert [m["id"] for m in out["matches"]] == ["named", "by-text"]


def test_搜索的_count_是命中总数_切片在最后():
    canvas = _canvas([_node(f"n{i}", assetId=f"a{i}") for i in range(5)])
    assets = {f"a{i}": {"name": "同名"} for i in range(5)}
    out = search_nodes(canvas, assets, query="同名", limit=2)
    assert out["count"] == 5
    assert len(out["matches"]) == 2


def test_搜索_按类型过滤():
    canvas = _canvas([_node("i1"), _node("t1", "text")])
    assets = {"i1": {"name": "同名"}, "t1": {"name": "同名"}}
    out = search_nodes(canvas, assets, query="同名", node_type="text")
    assert [m["id"] for m in out["matches"]] == ["t1"]


# ── 组成员索引 ──────────────────────────────────────────────────────


def test_组成员索引_每个列表都排过序():
    canvas = _canvas([
        _node("n2", parentId="g1"),
        _node("n1", parentId="g1"),
        _node("m1", parentId="g2"),
        _node("free"),
    ])
    index = build_group_child_ids_by_parent(canvas)
    assert index == {"g1": ["n1", "n2"], "g2": ["m1"]}


def test_组成员索引_空串父_id_不算父():
    # 空串父 id 不算父——按真值判断跳过，空串与缺失同等处理。
    canvas = _canvas([_node("n1", parentId=""), _node("n2", parentId="g1")])
    assert build_group_child_ids_by_parent(canvas) == {"g1": ["n2"]}


# ── 数节点（`count_canvas_nodes_for_assets`）──────────────────────────
#
# `GET api/canvas/tags/:id/impact` 的 `nodeCount`。判据短，但**它不是
# `protocol.resolve_asset_id_from_node`**：那一个有第三级兜底（从节点 id 反解），
# 这一条只有两级，而且 `data.assetId` 那一级**没有"非空"那道闸**。差别见下面两条。


def test_数节点_按资产_id_数节点不是数资产():
    canvas = _canvas(
        [
            _node("n1", assetId="a1"),
            _node("n2", assetId="a1"),
            _node("n3", assetId="a2"),
            _node("n4", assetId="a9"),
        ]
    )

    assert count_canvas_nodes_for_assets(canvas, ["a1", "a2"]) == 3


def test_数节点_顶层没有就看_data_里的():
    canvas = _canvas([_node("n1", data={"assetId": "a1"}), _node("n2", data={"assetId": 7})])

    assert count_canvas_nodes_for_assets(canvas, ["a1"]) == 1


def test_数节点_顶层_assetId_为_null_时落到_data():
    # `??` 只对 `null` / `undefined` 短路——写成"假值就往下落"会把 `""` 也带下去。
    canvas = _canvas([_node("n1", assetId=None, data={"assetId": "a1"})])

    assert count_canvas_nodes_for_assets(canvas, ["a1"]) == 1


def test_数节点_空串的_data_assetId_不算数():
    # data.assetId 那一级只判"是字符串"，**没有** `length > 0`；到了计数那一句
    # 由真值判断把它挡下（空串为假，进不了 `targetIds.has(...)`）。
    # **这里与 `resolve_asset_id_from_node` 的差别就出来了**：那一个在 `data.assetId`
    # 为空时会继续往"从节点 id 反解"那一级落，于是这一个节点会解出 `a1` 这个资产 id、
    # 被数进来。拿那个函数顶替它，这一格就会从 0 变成 1。
    canvas = _canvas([_node("a1", data={"assetId": ""})])

    assert count_canvas_nodes_for_assets(canvas, ["a1"]) == 0


def test_数节点_顶层是空串时不往_data_落():
    # `??` 只对 `null` / `undefined` 短路——`""` **不是** nullish，所以它停在顶层，
    # 后面那句 JS 真值把它挡下。写成"假值就往下落"会把 `data` 里那个真 assetId 收进来。
    canvas = _canvas([_node("n1", assetId="", data={"assetId": "a1"})])

    assert count_canvas_nodes_for_assets(canvas, ["a1"]) == 0


def test_数节点_不从节点_id_反解():
    # 第三级兜底**不存在**：`countCanvasNodesForAssets` 只读两个字段。
    canvas = _canvas([_node("a1")])

    assert count_canvas_nodes_for_assets(canvas, ["a1"]) == 0


def test_数节点_资产表为空回零():
    canvas = _canvas([_node("n1", assetId="a1")])

    assert count_canvas_nodes_for_assets(canvas, []) == 0


def test_数节点_非字符串的_assetId_不算():
    canvas = _canvas([_node("n1", assetId=7), _node("n2", assetId={"x": 1})])

    assert count_canvas_nodes_for_assets(canvas, ["7"]) == 0


def test_数节点_组与坏节点都不崩():
    canvas = _canvas(
        [
            {"id": "g1", "type": "group", "positions": {}},
            {"id": "n1", "type": "image", "positions": {}, "data": "不是对象"},
            _node("n2", assetId="a1"),
        ]
    )

    assert count_canvas_nodes_for_assets(canvas, ["a1"]) == 1
