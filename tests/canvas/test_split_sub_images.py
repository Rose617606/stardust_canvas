"""拆子图：目标匹配与落点（2B 的一块）。

覆盖目标匹配、落点排布、生成元数据继承，以及参考边的读取与补齐。

T1 覆盖入口 `split_sub_images` 本体的组装。

T2 覆盖落盘之前的**参考边**：`read_connected_reference_ids`
与 `append_reference_edges` 两个函数的判据，以及它们接进组装之后的接线。
"""

import logging

import pytest

from canvas.node_size import IMAGE_CARD_DEFAULT_SIZE
from canvas.placement import rects_overlap
from canvas.split_sub_images import (
    SPLIT_HORIZONTAL_GAP,
    SplitFallbackPositionUnavailableError,
    append_reference_edges,
    match_split_targets,
    read_connected_reference_ids,
    read_reference_ids,
    resolve_reference_node_id,
    resolve_split_target_ids,
    split_absolute_position,
    split_node_size,
    split_sub_images,
    inherit_group_generation_meta,
)

MODE = "freeform"


def _member(node_id: str, **extra: object) -> dict:
    return {"id": node_id, "type": "image", "positions": {}, "groupId": "asset-1", **extra}


def _split_canvas(nodes: list[dict], mode: str = MODE) -> dict:
    return {"version": 1, "mode": mode, "nodes": nodes, "edges": []}


def _node_by_id(canvas: dict, node_id: str) -> dict:
    return next(node for node in canvas["nodes"] if node["id"] == node_id)


# ── 三路匹配 ────────────────────────────────────────────────────────


def test_按节点_id_匹配():
    members = [_member("n1"), _member("n2")]
    assert match_split_targets(members, ["n2"]) == ["n2"]


def test_按顶层_assetId_匹配():
    # 渲染端手里那份列表来自不同的投影，可能只有资产 id。
    members = [_member("n1", assetId="a1")]
    assert match_split_targets(members, ["a1"]) == ["n1"]


def test_按_data_里的_assetId_匹配():
    members = [_member("n1", data={"assetId": "a1"})]
    assert match_split_targets(members, ["a1"]) == ["n1"]


def test_三路都认不出就匹配不上():
    members = [_member("n1", assetId="a1")]
    assert match_split_targets(members, ["别的"]) == []


def test_回的顺序是成员表顺序_不是入参顺序():
    # 落点按下标横向排开；入参顺序由调用方决定（可能来自一次框选），
    # 拿它排会让拆出来的图跳着放。
    members = [_member("n1"), _member("n2"), _member("n3")]
    assert match_split_targets(members, ["n3", "n1"]) == ["n1", "n3"]


def test_重复的入参不会匹配出两个():
    members = [_member("n1")]
    assert match_split_targets(members, ["n1", "n1"]) == ["n1"]


def test_没有_data_或_data_不是对象时不炸():
    members = [{"id": "n1", "type": "image", "positions": {}, "data": "oops"}]
    assert match_split_targets(members, ["n1"]) == ["n1"]
    assert match_split_targets(members, ["别的"]) == []


# ── 落点 ────────────────────────────────────────────────────────────


def test_第一个从主图右侧一张宽加间距开始():
    # Why `index + 1`：主图自己占第 0 位。从 0 开始会让第一张正好盖在主图上。
    out = split_absolute_position({"x": 100, "y": 50}, 0, {"width": 200, "height": 100})
    assert out == {"x": 100 + (200 + SPLIT_HORIZONTAL_GAP), "y": 50}


def test_后面的依次向右排():
    size = {"width": 200, "height": 100}
    first = split_absolute_position({"x": 0, "y": 0}, 0, size)
    second = split_absolute_position({"x": 0, "y": 0}, 1, size)
    assert second["x"] - first["x"] == size["width"] + SPLIT_HORIZONTAL_GAP


def test_宽度用这一张自己的_不是主图的():
    # 一组图可能尺寸不同（竖图与横图混着），用主图宽度排会让后面的互相压住。
    narrow = split_absolute_position({"x": 0, "y": 0}, 0, {"width": 100, "height": 100})
    wide = split_absolute_position({"x": 0, "y": 0}, 0, {"width": 400, "height": 100})
    assert wide["x"] == 400 + SPLIT_HORIZONTAL_GAP
    assert narrow["x"] == 100 + SPLIT_HORIZONTAL_GAP


def test_y_与主图齐平():
    assert split_absolute_position({"x": 0, "y": 77}, 3, {"width": 10, "height": 10})["y"] == 77


def test_主图没有位置时回_None():
    # 调用方这时要落到"按来源推导或找空位"那条兜底上。
    assert split_absolute_position(None, 0, {"width": 10, "height": 10}) is None


# ── 尺寸三级 ────────────────────────────────────────────────────────


def test_用自己的尺寸():
    node = {"id": "n1", "type": "image", "positions": {}, "size": {"width": 1, "height": 2}}
    main = {"id": "m", "type": "image", "positions": {}, "size": {"width": 9, "height": 9}}
    assert split_node_size(node, main) == {"width": 1, "height": 2}


def test_自己没有就用主图的():
    node = {"id": "n1", "type": "image", "positions": {}}
    main = {"id": "m", "type": "image", "positions": {}, "size": {"width": 9, "height": 9}}
    assert split_node_size(node, main) == {"width": 9, "height": 9}


def test_两边都没有就用图片默认尺寸():
    node = {"id": "n1", "type": "image", "positions": {}}
    main = {"id": "m", "type": "image", "positions": {}}
    assert split_node_size(node, main) == dict(IMAGE_CARD_DEFAULT_SIZE)


def test_尺寸形状不对时往下一级落():
    node = {"id": "n1", "type": "image", "positions": {}, "size": {"width": 1}}
    main = {"id": "m", "type": "image", "positions": {}, "size": {"width": 9, "height": 9}}
    assert split_node_size(node, main) == {"width": 9, "height": 9}


# ── 继承生成元数据 ───────────────────────────────────────────────


def test_目标自己没有时才补():
    merged = inherit_group_generation_meta(
        {"prompt": "自己的"}, [{"prompt": "兄弟的", "model": "H3"}], []
    )
    assert merged["prompt"] == "自己的"
    assert merged["model"] == "H3"


def test_目标显式写了空串也算自己有话说():
    # Why 判"键在且值不是 None"而不是真值：目标自己写了个 `prompt: ""`，那也是"它有话说"，
    # 不该被兄弟的提示词盖掉。用真值判断会把一次显式的清空又填回去。
    merged = inherit_group_generation_meta({"prompt": ""}, [{"prompt": "兄弟的"}], [])
    assert merged["prompt"] == ""


def test_参考_id_只从同一轮继承():
    # Why 这条是这一块的全部要点：参考图是"这一张是用什么生成的"——
    # **另一轮的参考图是另一张图的事**，继承过来会得到一条假血缘。
    merged = inherit_group_generation_meta(
        {}, same_round_sources=[], other_round_sources=[{"referenceImageIds": ["别的轮"]}]
    )
    assert "referenceImageIds" not in merged


def test_参考_id_同一轮里有就继承():
    merged = inherit_group_generation_meta(
        {}, same_round_sources=[{"referenceImageIds": ["a1"]}], other_round_sources=[]
    )
    assert merged["referenceImageIds"] == ["a1"]


def test_非参考键可以从任意来源继承():
    merged = inherit_group_generation_meta(
        {}, same_round_sources=[], other_round_sources=[{"model": "H3", "params": {"d": 1}}]
    )
    assert merged["model"] == "H3"
    assert merged["params"] == {"d": 1}


def test_同一轮优先于其他轮():
    merged = inherit_group_generation_meta(
        {},
        same_round_sources=[{"model": "同轮"}],
        other_round_sources=[{"model": "别轮"}],
    )
    assert merged["model"] == "同轮"


def test_容器要拷一份_不共享引用():
    source_list = ["a1"]
    source_map = {"d": 1}
    merged = inherit_group_generation_meta(
        {}, [{"referenceImageIds": source_list, "params": source_map}], []
    )
    assert merged["referenceImageIds"] == source_list
    assert merged["referenceImageIds"] is not source_list  # 不是同一个列表
    assert merged["params"] is not source_map


def test_来源是_None_或不是对象时跳过():
    merged = inherit_group_generation_meta(
        {}, [None, "oops"], [None, {"model": "H3"}]
    )
    assert merged["model"] == "H3"


def test_来源里值为_null_的不算有():
    merged = inherit_group_generation_meta({}, [{"prompt": None}, {"prompt": "好的"}], [])
    assert merged["prompt"] == "好的"


def test_哪儿都找不到就不出现这个键():
    merged = inherit_group_generation_meta({}, [], [])
    for key in ("prompt", "model", "referenceImageIds"):
        assert key not in merged, key


# ── 目标顺序 ──────────────────────────────────────────────────────


def test_目标顺序跟调用方给的顺序_不是成员表顺序():
    # 入参按遍历顺序插入去重集合，落点下标取首次出现的位置
    # —— 所以下标归"调用方给的顺序"。
    members = [_member("n1"), _member("n2"), _member("n3")]
    assert resolve_split_target_ids(members, ["n3", "n1"]) == ["n3", "n1"]


def test_按资产_id_给的目标也进名单且保持给的顺序():
    members = [_member("n1", assetId="a1"), _member("n2", assetId="a2")]
    assert resolve_split_target_ids(members, ["a2", "a1"]) == ["n2", "n1"]


def test_给两次同一个成员只算一次_位置取首次出现():
    members = [_member("n1"), _member("n2")]
    assert resolve_split_target_ids(members, ["n2", "n1", "n2"]) == ["n2", "n1"]


def test_认不出的入参跳过不影响其余顺序():
    members = [_member("n1"), _member("n2")]
    assert resolve_split_target_ids(members, ["别的", "n2"]) == ["n2"]


# ── 入口：早退三条路 ──────────────────────────────────────────────


def test_主图不在画布上时原样返回():
    canvas = _split_canvas([_member("n1")])
    out = split_sub_images(canvas, "不见了", ["n1"])
    assert out["splitNodeIds"] == []
    assert out["removed"] == 0
    assert out["canvas"] is canvas


def test_主图没有_groupId_时原样返回():
    canvas = _split_canvas([{"id": "m", "type": "image", "positions": {}}])
    out = split_sub_images(canvas, "m", ["m"])
    assert out["splitNodeIds"] == []
    assert out["removed"] == 0
    assert out["canvas"] is canvas


def test_groupId_是空串时当作没有():
    # 空串是假值，走的是"没有组"那条路。
    canvas = _split_canvas([{"id": "m", "type": "image", "positions": {}, "groupId": ""}])
    out = split_sub_images(canvas, "m", ["m"])
    assert out["splitNodeIds"] == []


def test_一个都没匹配上时早退并记一条日志(caplog):
    canvas = _split_canvas([_member("n1"), _member("n2")])
    with caplog.at_level(logging.INFO, logger="canvas.split_sub_images"):
        out = split_sub_images(canvas, "n1", ["别的"])
    assert out["splitNodeIds"] == []
    assert out["removed"] == 0
    assert out["canvas"] is canvas
    # 静默早退是最坏的一种：用户点了"拆开"什么也没发生，日志里必须留痕。
    assert "splitSubImages" in caplog.text
    assert "no matching members" in caplog.text


def test_日志里的_id_按固定长度截断(caplog):
    # 节点 id 留 12 位、入参 id 留 8 位，且列表按 JSON 数组的写法排
    # —— 排障的人要拿这行去比对渲染端给的原始列表。
    canvas = _split_canvas(
        [_member("abcdefghijklmnop", positions={MODE: {"x": 0, "y": 0}})]
    )
    with caplog.at_level(logging.INFO, logger="canvas.split_sub_images"):
        split_sub_images(canvas, "abcdefghijklmnop", ["0123456789abcdef"])
    assert "node=abcdefghijkl no matching" in caplog.text
    assert '["01234567"]' in caplog.text


def test_日志截断数的是码元不是码点(caplog):
    """★ 两处截断（12 位与 8 位）数的是 **UTF-16 码元**，不是码点。

    `"😀" × 6 + "xxxxxx"` 的**前 12 个码元**是 6 个 emoji（12 个码元，正好）；
    按码点数（12 个码点）会切在 `xxxxxx` 那一段里——截出来的串与渲染端看到的
    原始 id 对不上，排障的人就被引到错的地方。
    """
    node_id = "😀" * 6 + "xxxxxx"
    canvas = _split_canvas([_member(node_id, positions={MODE: {"x": 0, "y": 0}})])

    with caplog.at_level(logging.INFO, logger="canvas.split_sub_images"):
        split_sub_images(canvas, node_id, ["😀" * 5 + "yyyy"])

    assert f"node={'😀' * 6} no matching" in caplog.text
    assert f'["{"😀" * 4}"]' in caplog.text


def test_入参一个都没有时也算没匹配上():
    canvas = _split_canvas([_member("n1")])
    out = split_sub_images(canvas, "n1", [])
    assert out["splitNodeIds"] == []


# ── 入口：拆出来的节点长什么样 ────────────────────────────────────


def test_拆出来的节点没有_groupId_也没有_round():
    canvas = _split_canvas(
        [_member("n1", round=2, size={"width": 10, "height": 10}, positions={MODE: {"x": 1, "y": 1}})]
    )
    out = split_sub_images(canvas, "n1", ["n1"])
    detached = _node_by_id(out["canvas"], "n1")
    assert "groupId" not in detached
    assert "round" not in detached
    # 别的键一个都不能丢——解构只摘这两个。
    assert detached["type"] == "image"


def test_meta_hidden_被显式置成_false_不是删键():
    canvas = _split_canvas(
        [_member("n1", meta={"hidden": True, "z": 7}, positions={MODE: {"x": 0, "y": 0}})]
    )
    out = split_sub_images(canvas, "n1", ["n1"])
    meta = _node_by_id(out["canvas"], "n1")["meta"]
    assert meta["hidden"] is False
    assert meta["z"] == 7


def test_原本没有_meta_的节点拆完会有一个只含_hidden_的_meta():
    canvas = _split_canvas([_member("n1", positions={MODE: {"x": 0, "y": 0}})])
    out = split_sub_images(canvas, "n1", ["n1"])
    assert _node_by_id(out["canvas"], "n1")["meta"] == {"hidden": False}


def test_落点从主图位置算起_主图的尺寸当兜底():
    canvas = _split_canvas(
        [
            _member("m", positions={MODE: {"x": 10, "y": 20}}, size={"width": 100, "height": 50}),
            _member("n1"),
        ]
    )
    out = split_sub_images(canvas, "m", ["n1"])
    positions = _node_by_id(out["canvas"], "n1")["positions"]
    assert positions == {MODE: {"x": 10 + (100 + SPLIT_HORIZONTAL_GAP), "y": 20}}


def test_positions_整份换掉_只剩当前模式():
    canvas = _split_canvas(
        [
            _member("m", positions={MODE: {"x": 0, "y": 0}}, size={"width": 10, "height": 10}),
            _member("n1", positions={"workflow": {"x": 999, "y": 999}}),
        ]
    )
    out = split_sub_images(canvas, "m", ["n1"])
    assert list(_node_by_id(out["canvas"], "n1")["positions"]) == [MODE]


def test_落点下标按调用方给的顺序排():
    # 成员表顺序是 n1、n2；调用方先点 n2。入参去重后保持插入序，
    # 下标跟着它走 —— 拿成员表下标排会把两张图的落点对调。
    canvas = _split_canvas(
        [
            _member("m", positions={MODE: {"x": 0, "y": 0}}, size={"width": 100, "height": 50}),
            _member("n1"),
            _member("n2"),
        ]
    )
    out = split_sub_images(canvas, "m", ["n2", "n1"])
    step = 100 + SPLIT_HORIZONTAL_GAP
    assert _node_by_id(out["canvas"], "n2")["positions"][MODE]["x"] == step
    assert _node_by_id(out["canvas"], "n1")["positions"][MODE]["x"] == 2 * step


def test_splitNodeIds_的顺序跟画布节点顺序一致():
    canvas = _split_canvas(
        [
            _member("m", positions={MODE: {"x": 0, "y": 0}}, size={"width": 100, "height": 50}),
            _member("n1"),
            _member("n2"),
            _member("n3"),
        ]
    )
    out = split_sub_images(canvas, "m", ["n3", "n1"])
    assert out["splitNodeIds"] == ["n1", "n3"]
    assert out["removed"] == 2


def test_没被点名的成员一个字节都不动():
    canvas = _split_canvas(
        [
            _member("m", positions={MODE: {"x": 0, "y": 0}}),
            _member("n1", round=1),
            _member("n2", round=1),
        ]
    )
    out = split_sub_images(canvas, "m", ["n1"])
    untouched = _node_by_id(out["canvas"], "n2")
    assert untouched["groupId"] == "asset-1"
    assert untouched["round"] == 1
    assert untouched == canvas["nodes"][2]


def test_主图自己也能被拆_组剩下的成员照旧():
    # 主图自己也被拆时，这里不补主图 —— 由渲染端重载时提一个幸存者上来。
    canvas = _split_canvas(
        [
            _member("m", positions={MODE: {"x": 0, "y": 0}}),
            _member("n1"),
        ]
    )
    out = split_sub_images(canvas, "m", ["m"])
    assert out["splitNodeIds"] == ["m"]
    assert "groupId" not in _node_by_id(out["canvas"], "m")
    assert _node_by_id(out["canvas"], "n1")["groupId"] == "asset-1"


def test_不在这个组里的节点不会被拆():
    canvas = _split_canvas(
        [
            _member("m", positions={MODE: {"x": 0, "y": 0}}),
            {"id": "别的组的", "type": "image", "positions": {}, "groupId": "asset-2"},
        ]
    )
    out = split_sub_images(canvas, "m", ["别的组的"])
    assert out["splitNodeIds"] == []


def test_边一张不动():
    canvas = _split_canvas([_member("m", positions={MODE: {"x": 0, "y": 0}})])
    canvas["edges"] = [{"id": "e1", "source": "m", "target": "m", "type": "derivation"}]
    out = split_sub_images(canvas, "m", ["m"])
    assert out["canvas"]["edges"] == canvas["edges"]


# ── 入口：元数据继承的接线 ───────────────────────────────────────


def test_同轮兄弟的提示词会被继承():
    canvas = _split_canvas(
        [
            _member("m", positions={MODE: {"x": 0, "y": 0}}, round=1, data={"prompt": "第一轮"}),
            _member("n1", round=1, data={}),
        ]
    )
    out = split_sub_images(canvas, "m", ["n1"])
    assert _node_by_id(out["canvas"], "n1")["data"]["prompt"] == "第一轮"


def test_另一轮的参考图不会被继承成假血缘():
    canvas = _split_canvas(
        [
            _member("m", positions={MODE: {"x": 0, "y": 0}}, round=2, data={"referenceImageIds": ["别轮的"]}),
            _member("n1", round=1, data={}),
        ]
    )
    out = split_sub_images(canvas, "m", ["n1"])
    assert "referenceImageIds" not in _node_by_id(out["canvas"], "n1")["data"]


def test_可见主图的元数据排在主图与其余来源之前():
    # 来源顺序是 [visibleMain.data, main.data, ...remainingSources] —— 谁排前面谁被选中。
    # 主图自己被藏起来，"可见主图"才是组里第一个露着的成员。
    canvas = _split_canvas(
        [
            _member(
                "m",
                positions={MODE: {"x": 0, "y": 0}},
                round=2,
                meta={"hidden": True},
                data={"prompt": "主图"},
            ),
            _member("可见主图", round=2, data={"prompt": "可见的"}),
            _member("n1", round=1, data={}),
        ]
    )
    out = split_sub_images(canvas, "m", ["n1"])
    assert _node_by_id(out["canvas"], "n1")["data"]["prompt"] == "可见的"


def test_没有隐藏成员时可见主图就是主图自己():
    canvas = _split_canvas(
        [
            _member("m", positions={MODE: {"x": 0, "y": 0}}, data={"prompt": "主图的"}),
            _member("n1", round=1, data={}),
        ]
    )
    out = split_sub_images(canvas, "m", ["n1"])
    assert _node_by_id(out["canvas"], "n1")["data"]["prompt"] == "主图的"


def test_拆出来的节点自己写过的值不被盖掉():
    canvas = _split_canvas(
        [
            _member("m", positions={MODE: {"x": 0, "y": 0}}, round=1, data={"model": "兄弟的"}),
            _member("n1", round=1, data={"model": "自己的"}),
        ]
    )
    out = split_sub_images(canvas, "m", ["n1"])
    assert _node_by_id(out["canvas"], "n1")["data"]["model"] == "自己的"


def test_拆出来的节点没_data_时给一个对象_不炸():
    canvas = _split_canvas(
        [
            _member("m", positions={MODE: {"x": 0, "y": 0}}, round=1, data={"prompt": "有的"}),
            _member("n1", round=1),
        ]
    )
    out = split_sub_images(canvas, "m", ["n1"])
    assert _node_by_id(out["canvas"], "n1")["data"]["prompt"] == "有的"


# ── 入口：主图没有当前模式的坐标那条兜底 ─────────────────────────


def test_主图缺当前模式坐标时走注入的兜底():
    # 兜底回调的调用形状：谁被调用、拿到哪四个参数。
    # 默认实现是 incremental_layout.resolve_derived_or_free_position，这里用替身钉住接线。
    canvas = _split_canvas(
        [
            _member("m", size={"width": 100, "height": 50}),
            _member("n1"),
        ]
    )
    calls = []

    def 兜底(inner_canvas, source_node_id, mode, size):
        calls.append((inner_canvas, source_node_id, mode, dict(size)))
        return {"x": 777, "y": 888}

    out = split_sub_images(canvas, "m", ["n1"], derive_or_free_position=兜底)
    assert _node_by_id(out["canvas"], "n1")["positions"] == {MODE: {"x": 777, "y": 888}}
    assert len(calls) == 1
    assert calls[0][1] == "m"
    assert calls[0][2] == MODE
    assert calls[0][3] == {"width": 100, "height": 50}


def test_主图有坐标时不碰兜底():
    canvas = _split_canvas(
        [_member("m", positions={MODE: {"x": 0, "y": 0}}, size={"width": 100, "height": 50})]
    )

    def 不该被调用(inner_canvas, source_node_id, mode, size):
        raise AssertionError("主图有坐标时不该走兜底")

    out = split_sub_images(canvas, "m", ["m"], derive_or_free_position=不该被调用)
    assert out["splitNodeIds"] == ["m"]


def test_缺主图坐标时默认走真实现_落点不压别人():
    # 不注入时的默认值就是 incremental_layout.resolve_derived_or_free_position：
    # 主图没有坐标 → 那一层先试"贴着来源派生"（来源自己也缺坐标，解不出）→ 落到
    # "在画布上找空位"，于是拆出来的图拿到一个不压别人的位置。
    canvas = _split_canvas(
        [
            _member("m", size={"width": 350, "height": 500}),
            _member("n1"),
            {"id": "z", "type": "image", "positions": {MODE: {"x": 0, "y": 0}},
             "size": {"width": 350, "height": 500}},
        ]
    )
    out = split_sub_images(canvas, "m", ["n1"])
    position = _node_by_id(out["canvas"], "n1")["positions"][MODE]
    assert position == {"x": 450, "y": 0}  # 350 宽 + 100 间距
    assert not rects_overlap({**position, "width": 350, "height": 500},
                             {"x": 0, "y": 0, "width": 350, "height": 500})


def test_显式关掉兜底又缺主图坐标时明确报错_不许静默放过():
    canvas = _split_canvas([_member("m"), _member("n1")])
    with pytest.raises(SplitFallbackPositionUnavailableError):
        split_sub_images(canvas, "m", ["n1"], derive_or_free_position=None)


# ── 参考 id 读侧 ─────────────────────────────────────────────────


def test_读参考_id_按图片_音频_视频_文本的顺序摊平():
    # 顺序就是补边的顺序——摊平顺序变了，补出来的边顺序也变。
    data = {
        "referenceTextIds": ["t1"],
        "referenceVideoIds": ["v1"],
        "referenceAudioIds": ["a1"],
        "referenceImageIds": ["i1"],
    }
    assert read_reference_ids(data) == ["i1", "a1", "v1", "t1"]


def test_读参考_id_丢掉数组里的非字符串项():
    # 只收字符串项——数组里混进数字/None 也当没看见。
    assert read_reference_ids({"referenceImageIds": ["i1", 2, None, {"a": 1}]}) == ["i1"]


def test_读参考_id_不是数组的值整条跳过():
    assert (
        read_reference_ids({"referenceImageIds": "i1", "referenceAudioIds": ["a1"]})
        == ["a1"]
    )


def test_读参考_id_没有这四个字段时回空表():
    assert read_reference_ids({}) == []


def test_读参考_id_只认那四个键():
    assert read_reference_ids({"references": ["x"], "referenceOtherIds": ["y"]}) == []


def test_没有_backend_时照常连参考边():
    # backend 缺席时按"没有 backend"处理，不等于故事板——
    # 老节点/别的后端都没有这个字段，读成"不连"会让它们静默掉光血缘。
    assert read_connected_reference_ids({"referenceImageIds": ["i1"]}) == ["i1"]


def test_别的_backend_照常连参考边():
    assert (
        read_connected_reference_ids({"backend": "h3", "referenceImageIds": ["i1"]})
        == ["i1"]
    )


def test_故事板_backend_下一条参考边都不连():
    # 故事板把选中的参考全留在生成元数据里，但画布血缘只跟**显式主来源节点**走；
    # 额外参考一旦变成边，就是一条凭空多出来的假血缘。
    data = {
        "backend": "vibe_storyboard",
        "referenceImageIds": ["i1"],
        "referenceTextIds": ["t1"],
    }
    assert read_connected_reference_ids(data) == []


def test_backend_不是字符串时当作没有_backend():
    # backend 不是字符串时当作没有 backend——
    # 数字/None/对象都落到"没有"，于是照常连边。
    for backend in (None, 123, {"名字": "故事板"}):
        data = {"backend": backend, "referenceImageIds": ["i1"]}
        assert read_connected_reference_ids(data) == ["i1"], backend


def test_读参考边时_data_不是对象也不炸():
    assert read_connected_reference_ids(None) == []
    assert read_connected_reference_ids("oops") == []


# ── 参考 id 落到节点 id ──────────────────────────────────────────


def test_解参考_id_先按节点_id_精确命中():
    assert resolve_reference_node_id(_split_canvas([_member("n1")]), "n1") == "n1"


def test_解参考_id_再按顶层_assetId_命中():
    canvas = _split_canvas([_member("n1", assetId="a1")])
    assert resolve_reference_node_id(canvas, "a1") == "n1"


def test_解参考_id_再按_data_里的_assetId_命中():
    canvas = _split_canvas([_member("n1", data={"assetId": "a1"})])
    assert resolve_reference_node_id(canvas, "a1") == "n1"


def test_解参考_id_最后按节点_id_里解出来的资产_id_命中():
    # 三级兜底的最后一级：顶层没有 assetId、data 里也没有，才拿节点 id 反解。
    canvas = _split_canvas([{"id": "a1~c1", "type": "image", "positions": {}}])
    assert resolve_reference_node_id(canvas, "a1") == "a1~c1"


def test_解参考_id_顶层写了别的资产_id_就挡掉反解那条路():
    # 第三路只在顶层没有 assetId 时才走——写死了别的资产 id 的节点，
    # 不许再靠 id 里那段字面量认领这个参考。
    canvas = _split_canvas([{"id": "a1~c1", "type": "image", "positions": {}, "assetId": "别的"}])
    assert resolve_reference_node_id(canvas, "a1") is None


def test_解参考_id_同一资产有多个节点时取第一个():
    # 资产匹配不要求唯一：同一个资产在画布上合法地存在两份（origin + clone）。
    # 要求唯一的话，**每次拆分都会静默不补边**。
    canvas = _split_canvas(
        [_member("origin", assetId="a1"), _member("clone", assetId="a1")]
    )
    assert resolve_reference_node_id(canvas, "a1") == "origin"


def test_解参考_id_画布上没有就回_None():
    assert resolve_reference_node_id(_split_canvas([_member("n1")]), "找不到") is None


def test_解参考_id_空串也回_None():
    # 空串是假值，直接回 None，不进资产匹配。
    canvas = _split_canvas([{"id": "", "type": "image", "positions": {}}])
    assert resolve_reference_node_id(canvas, "") is None


# ── 补参考边 ─────────────────────────────────────────────────────


def test_参考_id_为空时一条边都不加():
    edges = [{"id": "旧的", "source": "x", "target": "y", "type": "derivation"}]
    out = append_reference_edges(
        _split_canvas([_member("a"), _member("t")]), edges, "t", []
    )
    assert out["addedEdges"] == []
    assert out["edges"] == edges
    assert out["edges"] is not edges  # 回的是新表：调用方接着往下传，不回头改入参


def test_参考_id_为_None_时一条边都不加():
    assert append_reference_edges(_split_canvas([]), [], "t", None) == {
        "edges": [],
        "addedEdges": [],
    }


def test_补出来的边是两端点推出来的_derivation_边():
    out = append_reference_edges(_split_canvas([_member("a"), _member("t")]), [], "t", ["a"])
    assert out["addedEdges"] == [
        {"id": "a->t", "source": "a", "target": "t", "type": "derivation"}
    ]


def test_参考_id_给的是资产_id_时也能连边():
    canvas = _split_canvas([_member("n1", assetId="a1"), _member("t")])
    out = append_reference_edges(canvas, [], "t", ["a1"])
    assert out["addedEdges"][0]["source"] == "n1"


def test_解不出来的参考_id_跳过():
    # 连到不存在的节点就是一条 dangling 边，整份画布就再也存不回去了。
    out = append_reference_edges(_split_canvas([_member("t")]), [], "t", ["找不到"])
    assert out["addedEdges"] == []
    assert out["edges"] == []


def test_参考指向自己时不连自我边():
    # 节点 id 与资产 id 两路都指向自己，两条都该被挡下。
    canvas = _split_canvas([_member("t", assetId="a1")])
    assert append_reference_edges(canvas, [], "t", ["t", "a1"])["addedEdges"] == []


def test_已有的同端点边不再加一遍():
    canvas = _split_canvas([_member("a"), _member("t")])
    edges = [{"id": "a->t", "source": "a", "target": "t", "type": "derivation"}]
    out = append_reference_edges(canvas, edges, "t", ["a"])
    assert out["addedEdges"] == []
    assert out["edges"] == edges


def test_已有边的_id_不是推导形状时也算已有():
    # 去重记的是 `source->target` 而不是边 id——**端点是边真正的身份**，
    # 改过 id 的老边不该被再补一条同端点的。
    canvas = _split_canvas([_member("a"), _member("t")])
    edges = [{"id": "手写的", "source": "a", "target": "t", "type": "derivation"}]
    assert append_reference_edges(canvas, edges, "t", ["a"])["addedEdges"] == []


def test_一次里两个参考_id_落到同一节点只加一条():
    canvas = _split_canvas([_member("n1", assetId="a1"), _member("t")])
    out = append_reference_edges(canvas, [], "t", ["n1", "a1"])
    assert len(out["addedEdges"]) == 1


def test_多条参考边按参考_id_的顺序追加():
    canvas = _split_canvas([_member("a"), _member("b"), _member("t")])
    out = append_reference_edges(canvas, [], "t", ["b", "a"])
    # 原有边在前、补出来的按参考 id 的顺序排在后面。
    assert [edge["source"] for edge in out["edges"]] == ["b", "a"]


def test_原有边一条不动_且排在补出来的边前面():
    canvas = _split_canvas([_member("a"), _member("t")])
    edges = [{"id": "旧的", "source": "x", "target": "y", "type": "derivation"}]
    out = append_reference_edges(canvas, edges, "t", ["a"])
    assert out["edges"][0] is edges[0]
    assert [edge["id"] for edge in out["edges"]] == ["旧的", "a->t"]


def test_补边不改动传进来的那张边表():
    canvas = _split_canvas([_member("a"), _member("t")])
    edges = [{"id": "旧的", "source": "x", "target": "y", "type": "derivation"}]
    append_reference_edges(canvas, edges, "t", ["a"])
    assert len(edges) == 1


# ── 入口：补边的接线 ─────────────────────────────────────────────


def test_拆出来的节点带参考_id_时画布上多出那条边():
    canvas = _split_canvas(
        [
            _member("m", positions={MODE: {"x": 0, "y": 0}}),
            _member("n1", round=1, data={"referenceImageIds": ["参考图"]}),
            {"id": "参考图", "type": "image", "positions": {}},
        ]
    )
    out = split_sub_images(canvas, "m", ["n1"])
    assert out["canvas"]["edges"] == [
        {"id": "参考图->n1", "source": "参考图", "target": "n1", "type": "derivation"}
    ]
    # 补出来的边要随结果一起带走，调用方据此广播画布更新。
    assert out["addedEdges"] == out["canvas"]["edges"]


def test_拆出来的节点没有参考_id_时边一张不多():
    canvas = _split_canvas(
        [
            _member("m", positions={MODE: {"x": 0, "y": 0}}, data={"prompt": "有的"}),
            _member("n1", round=1),
        ]
    )
    canvas["edges"] = [{"id": "e1", "source": "m", "target": "n1", "type": "derivation"}]
    out = split_sub_images(canvas, "m", ["n1"])
    assert out["canvas"]["edges"] == canvas["edges"]
    assert out["addedEdges"] == []


def test_拆两张图各自补自己的边():
    canvas = _split_canvas(
        [
            _member("m", positions={MODE: {"x": 0, "y": 0}}),
            _member("n1", round=1, data={"referenceImageIds": ["甲"]}),
            _member("n2", round=1, data={"referenceImageIds": ["乙"]}),
            {"id": "甲", "type": "image", "positions": {}},
            {"id": "乙", "type": "image", "positions": {}},
        ]
    )
    out = split_sub_images(canvas, "m", ["n1", "n2"])
    # 顺序跟画布节点表（不是跟入参）：按更新后节点的顺序逐个补。
    assert [(edge["source"], edge["target"]) for edge in out["addedEdges"]] == [
        ("甲", "n1"),
        ("乙", "n2"),
    ]


def test_两张图共用同一个参考时各连各的边():
    canvas = _split_canvas(
        [
            _member("m", positions={MODE: {"x": 0, "y": 0}}),
            _member("n1", round=1, data={"referenceImageIds": ["甲"]}),
            _member("n2", round=1, data={"referenceImageIds": ["甲"]}),
            {"id": "甲", "type": "image", "positions": {}},
        ]
    )
    out = split_sub_images(canvas, "m", ["n1", "n2"])
    assert [(edge["source"], edge["target"]) for edge in out["addedEdges"]] == [
        ("甲", "n1"),
        ("甲", "n2"),
    ]


def test_画布上已有的那条参考边不会补第二遍():
    canvas = _split_canvas(
        [
            _member("m", positions={MODE: {"x": 0, "y": 0}}),
            _member("n1", round=1, data={"referenceImageIds": ["甲"]}),
            {"id": "甲", "type": "image", "positions": {}},
        ]
    )
    canvas["edges"] = [{"id": "甲->n1", "source": "甲", "target": "n1", "type": "derivation"}]
    out = split_sub_images(canvas, "m", ["n1"])
    assert out["addedEdges"] == []
    assert len(out["canvas"]["edges"]) == 1


def test_参考指向自己时不会连出自我边():
    canvas = _split_canvas(
        [
            _member("m", positions={MODE: {"x": 0, "y": 0}}),
            _member("n1", assetId="a1", round=1, data={"referenceImageIds": ["a1"]}),
        ]
    )
    out = split_sub_images(canvas, "m", ["n1"])
    assert out["addedEdges"] == []
    assert out["canvas"]["edges"] == []


def test_参考_id_在画布上找不到时不连边():
    canvas = _split_canvas(
        [
            _member("m", positions={MODE: {"x": 0, "y": 0}}),
            _member("n1", round=1, data={"referenceImageIds": ["没这张"]}),
        ]
    )
    out = split_sub_images(canvas, "m", ["n1"])
    assert out["addedEdges"] == []


def test_读参考边用的是拆完之后那份_data_继承来的故事板_backend_挡住补边():
    # 接线读的是**继承之后的** data：
    # n1 自己带着参考 id，而故事板 backend 是从同轮兄弟那儿继承来的。
    # 拿拆之前的 data 读，这里就会多出一条边。
    canvas = _split_canvas(
        [
            _member(
                "m",
                positions={MODE: {"x": 0, "y": 0}},
                round=1,
                data={"backend": "vibe_storyboard"},
            ),
            _member("n1", round=1, data={"referenceImageIds": ["甲"]}),
            {"id": "甲", "type": "image", "positions": {}},
        ]
    )
    out = split_sub_images(canvas, "m", ["n1"])
    assert out["addedEdges"] == []
    assert out["canvas"]["edges"] == []


def test_读参考边用的是拆完之后那份_data_继承来的参考_id_照样连边():
    # 反过来那一半：n1 自己什么参考都没有，参考 id 是从同轮兄弟那儿继承来的。
    # 拿拆之前的 data 读，这条边就丢了。
    canvas = _split_canvas(
        [
            _member(
                "m",
                positions={MODE: {"x": 0, "y": 0}},
                round=1,
                data={"referenceImageIds": ["甲"]},
            ),
            _member("n1", round=1, data={}),
            {"id": "甲", "type": "image", "positions": {}},
        ]
    )
    out = split_sub_images(canvas, "m", ["n1"])
    assert [(edge["source"], edge["target"]) for edge in out["addedEdges"]] == [
        ("甲", "n1")
    ]


def test_早退那几条路也带着空的_addedEdges_回():
    canvas = _split_canvas([_member("n1")])
    assert split_sub_images(canvas, "不见了", ["n1"])["addedEdges"] == []
    assert split_sub_images(canvas, "n1", ["别的"])["addedEdges"] == []
