"""布局内核：把 N 个盒子按它们之间的关系排紧。

这一层只负责"按关系排紧"，不理解"分组"语义——输入 `[{id, size}] + edges`，输出
`[{id, relX, relY, width, height}] + contentSize`，一处都不读 `parentId` / `type:"group"`。
分组只出现在最外面的 `relayout_group_children`（取子节点、调内核、加组框内边距写回）。

几个容易想当然的分支：
- 三种打包器的**居中/对齐**各不相同——按同一套规则处理，格子里的图会各歪一格。
- `pickGridCols(2) == 1`（不是 2）——想当然按两列排，两个节点会变成横排而不是竖排。
- `rowIdx` 可以是**小数**（兄弟的中点）——只按整数泳道处理，菱形依赖的父节点会贴到第一条泳道。
- 有环 → 退化成**线性**——不走退化路径的话，Kahn 队列耗尽后剩下的节点没有坐标。
- 排序先看 `data.params.order`，再看 `(y 行带, x)`——否则网格排布会打乱调用方的格子顺序。
- `frameMode:"manual"` 时**强制**算作变过——否则用户手动摆过的框永远收不了口。
"""

import math

from canvas.group_layout import (
    GROUP_RELAYOUT_GAP,
    GROUP_RELAYOUT_VERTICAL_COL_GAP,
    GROUP_RELAYOUT_VERTICAL_ROW_GAP,
    Tile,
    extract_order_value,
    pack_tiles_into_grid,
    pick_grid_cols,
    place_grid,
    place_grid_clustered,
    place_vertical_layered,
    place_vertical_linear,
    read_group_size,
    relayout_group_children,
    sorted_by_row_band,
)


def _child(child_id: str, width: float, height: float) -> dict:
    return {"id": child_id, "size": {"width": width, "height": height}}


def _edge(source: str, target: str) -> dict:
    return {"id": f"{source}-{target}", "source": source, "target": target, "type": "derivation"}


def _by_id(placed: list[dict]) -> dict[str, dict]:
    return {item["id"]: item for item in placed}


def _node(node_id: str, node_type: str = "image", **extra: object) -> dict:
    return {"id": node_id, "type": node_type, "positions": {}, **extra}


def _canvas(nodes: list[dict], mode: str = "workflow", edges: list[dict] | None = None) -> dict:
    return {"version": 1, "mode": mode, "nodes": nodes, "edges": edges or []}


# ── 常量与读尺寸 ────────────────────────────────────────────────


def test_三个间距常量固定():
    # 后两个**不是新数字**——它们与 `DEFAULT_WORKFLOW_NODE_SPACING` /
    # `DEFAULT_WORKFLOW_LAYER_SPACING` 同值（都是 100）。三个常量各自独立，
    # 合并成一个会让"以后只想调层间距"没法调。
    assert GROUP_RELAYOUT_GAP == 100
    assert GROUP_RELAYOUT_VERTICAL_COL_GAP == 100
    assert GROUP_RELAYOUT_VERTICAL_ROW_GAP == 100


def test_读组记录的尺寸_没有兜底():
    # `node.sizes?.[mode] ?? node.size`——**没有第三级**。
    # 回 `None` 是有意义的：调用方靠它区分"这个组在这个模式下没尺寸"与"尺寸是 0"。
    node = {
        "id": "g",
        "sizes": {"workflow": {"width": 10, "height": 20}},
        "size": {"width": 1, "height": 2},
    }
    assert read_group_size(node, "workflow") == {"width": 10, "height": 20}
    assert read_group_size(node, "freeform") == {"width": 1, "height": 2}
    assert read_group_size({"id": "g"}, "workflow") is None


# ── pickGridCols（列数）─────────────────────────────────────────


def test_列数是根号n四舍五入_至少一列():
    # ⚠️ `n=2` 得到的是 **1 列**（√2≈1.41 舍到 1），所以"两个节点"是**竖着排**的。
    # 这一格反直觉，是整个网格布局最容易想当然的地方。
    assert pick_grid_cols(0) == 1
    assert pick_grid_cols(1) == 1
    assert pick_grid_cols(2) == 1
    assert pick_grid_cols(3) == 2
    assert pick_grid_cols(4) == 2
    assert pick_grid_cols(6) == 2
    assert pick_grid_cols(7) == 3
    assert pick_grid_cols(9) == 3
    assert pick_grid_cols(12) == 3
    assert pick_grid_cols(16) == 4
    assert pick_grid_cols(20) == 4


# ── placeGrid（网格排布）─────────────────────────────────────────


def test_网格_空表回零尺寸():
    assert place_grid([], 2, {"width": 10, "height": 20}, 5) == {
        "children": [],
        "contentSize": {"width": 0, "height": 0},
    }


def test_网格_行高取该行最高_行间距只加在行之间():
    children = [
        _child("a", 40, 30),
        _child("b", 40, 50),
        _child("c", 40, 20),
        _child("d", 40, 10),
    ]

    out = place_grid(children, 2, {"width": 40, "height": 50}, 10)

    placed = _by_id(out["children"])
    assert (placed["a"]["relY"], placed["b"]["relY"]) == (0, 0)
    assert (placed["c"]["relY"], placed["d"]["relY"]) == (60, 60)
    assert out["contentSize"] == {"width": 90, "height": 80}


def test_网格_格子内水平居中_垂直贴顶():
    # `relX = cellX + (cell.width - w)/2`，而 `relY = rowYs[row]`——**不是垂直居中**。
    children = [_child("narrow", 20, 10), _child("wide", 40, 10)]

    out = place_grid(children, 2, {"width": 40, "height": 40}, 0)

    placed = _by_id(out["children"])
    assert placed["narrow"]["relX"] == 10
    assert placed["narrow"]["relY"] == 0
    assert placed["wide"]["relX"] == 40


def test_网格_内容宽度用传进来的格子宽不是子节点最大宽():
    children = [_child("a", 10, 10), _child("b", 10, 10)]

    out = place_grid(children, 2, {"width": 100, "height": 100}, 0)

    assert out["contentSize"]["width"] == 200


def test_网格_末行不满时宽度仍是整格_高度只到末行底():
    children = [_child(f"n{i}", 10, 10) for i in range(3)]

    out = place_grid(children, 2, {"width": 50, "height": 50}, 10)

    placed = _by_id(out["children"])
    # 末行的第一个格子仍然在自己的格子里居中。
    assert placed["n2"]["relX"] == 20
    assert out["contentSize"] == {"width": 110, "height": 30}


# ── placeVerticalLinear（线性排布）───────────────────────────────


def test_线性_不转置时是一行_垂直居中():
    children = [_child("a", 10, 10), _child("b", 30, 20), _child("c", 20, 40)]

    out = place_vertical_linear(children, 5)

    placed = _by_id(out["children"])
    assert placed["a"]["relX"] == 0
    assert placed["b"]["relX"] == 15
    assert placed["c"]["relX"] == 50
    assert placed["a"]["relY"] == 15
    assert placed["b"]["relY"] == 10
    assert placed["c"]["relY"] == 0
    assert out["contentSize"] == {"width": 70, "height": 40}


def test_线性_转置时是一列_水平居中():
    children = [_child("a", 10, 10), _child("b", 30, 20)]

    out = place_vertical_linear(children, 5, transpose=True)

    placed = _by_id(out["children"])
    assert placed["a"]["relX"] == 10
    assert placed["b"]["relX"] == 0
    assert placed["a"]["relY"] == 0
    assert placed["b"]["relY"] == 15
    assert out["contentSize"] == {"width": 30, "height": 35}


def test_线性_空表两个方向都回零():
    assert place_vertical_linear([], 5)["contentSize"] == {"width": 0, "height": 0}
    assert place_vertical_linear([], 5, transpose=True)["contentSize"] == {
        "width": 0,
        "height": 0,
    }


def test_线性_单个子节点没有尾随间距():
    out = place_vertical_linear([_child("a", 10, 20)], 7)
    assert out["contentSize"] == {"width": 10, "height": 20}


# ── placeVerticalLayered（分层排布）──────────────────────────────


def test_分层_空表回零尺寸():
    assert place_vertical_layered([], [], 100, 100) == {
        "children": [],
        "contentSize": {"width": 0, "height": 0},
    }


def test_分层_无边时全在同一层_每条泳道一个():
    children = [_child("a", 10, 10), _child("b", 10, 10)]

    out = place_vertical_layered(children, [], 100, 100)

    placed = _by_id(out["children"])
    assert placed["a"]["relX"] == 0
    assert placed["b"]["relX"] == 0
    assert placed["a"]["relY"] == 0
    # 第二条泳道的原点是"上一条泳道的高度 + 行间距"：10 + 100 = 110。
    assert placed["b"]["relY"] == 110
    # 两条泳道各 10 高、中间 100 → 120（层宽 10）。
    assert out["contentSize"] == {"width": 10, "height": 120}


def test_分层_链式依赖是三列一层一行():
    children = [_child("a", 10, 10), _child("b", 20, 10), _child("c", 30, 10)]

    out = place_vertical_layered(children, [_edge("a", "b"), _edge("b", "c")], 100, 100)

    placed = _by_id(out["children"])
    # 层原点按"上一层宽 + 层间距"累加：0、110、230。
    assert placed["a"]["relX"] == 0
    assert placed["b"]["relX"] == 110
    assert placed["c"]["relX"] == 230
    # 同一层里沿泳道方向居中（层高取该层最大高）。三层都是 10 高 → 不偏移。
    assert placed["a"]["relY"] == 0
    assert out["contentSize"] == {"width": 260, "height": 10}


def test_分层_菱形依赖的父节点落在两条泳道的中点():
    # 这一格钉住"`rowIdx` 可以是小数"：`(min+max)/2`，
    # 再按小数在两条泳道原点之间**线性插值**。
    children = [_child("root", 10, 10), _child("l", 10, 10), _child("r", 10, 10)]

    out = place_vertical_layered(
        children, [_edge("root", "l"), _edge("root", "r")], 100, 100
    )

    placed = _by_id(out["children"])
    assert placed["l"]["relY"] == 0
    assert placed["r"]["relY"] == 110
    assert placed["root"]["relY"] == 55


def test_分层_中点是整数值的节点仍算整数泳道():
    """⚠️ **这一条钉的是「整数泳道」与「小数泳道」的分界**。

    四节点菱形 `a→b, a→c, b→d, c→d`：`b` 的泳道号是 `(0+0)/2`，
    **值上是整数**。JS 的 `Number.isInteger(0.0)` 为**真**，于是 `b` 仍参与
    泳道高度累加；`isinstance(0.0, int)` 是 False，会把它当"小数泳道"跳过
    ——那样 `b` 的高度（30）就不算进泳道 0，泳道原点与内容高度一起偏小。

    这一条只靠 Python 侧断言就能守住那个坑。
    """
    children = [
        _child("a", 10, 10),
        _child("b", 20, 30),
        _child("c", 30, 20),
        _child("d", 40, 10),
    ]
    edges = [
        _edge("a", "b"),
        _edge("a", "c"),
        _edge("b", "d"),
        _edge("c", "d"),
    ]

    out = place_vertical_layered(children, edges, 100, 100)

    placed = _by_id(out["children"])
    # 泳道 0 里 b(30) 与 d(10) → 高度 30；泳道 1 里 c(20) → 高度 20。
    # 泳道原点 0 与 130。a 落在 0 与 130 的中点 65。
    assert placed["b"]["relY"] == 0
    assert placed["d"]["relY"] == 0
    assert placed["c"]["relY"] == 130
    assert placed["a"]["relY"] == 65
    assert out["contentSize"]["height"] == 150


def test_分层_有环时退回线性而不是死循环():
    children = [_child("a", 10, 10), _child("b", 10, 10)]

    out = place_vertical_layered(children, [_edge("a", "b"), _edge("b", "a")], 100, 100)

    placed = _by_id(out["children"])
    # 退化路径是 `placeVerticalLinear(children, transpose ? rowGap : colGap, transpose)`
    # → 间距取 **colGap**：一行两个，x 为 0 与 110。
    assert placed["a"]["relX"] == 0
    assert placed["b"]["relX"] == 110
    assert placed["a"]["relY"] == 0


def test_分层_自环会让它退化_因为这一层不过滤自环():
    # ⚠️ 与 `placeGridClustered` **不一样**：这一层的 `innerEdges` 判据只有
    # "两端都在组内"，**没有** `source !== target`。
    # 自环会把入度永远压在 1 → 整组退化成线性。
    children = [_child("a", 10, 10), _child("b", 10, 10)]

    out = place_vertical_layered(children, [_edge("a", "a")], 100, 100)

    placed = _by_id(out["children"])
    assert placed["a"]["relX"] == 0
    assert placed["b"]["relX"] == 110


def test_分层_指向组外的边不算边():
    children = [_child("a", 10, 10), _child("b", 10, 10)]

    out = place_vertical_layered(children, [_edge("a", "外面")], 100, 100)

    placed = _by_id(out["children"])
    assert placed["b"]["relY"] == 110


def test_分层_转置时两个轴对调():
    children = [_child("a", 10, 10), _child("b", 20, 30)]

    out = place_vertical_layered(children, [_edge("a", "b")], 100, 100, transpose=True)

    placed = _by_id(out["children"])
    assert placed["a"]["relY"] == 0
    assert placed["b"]["relY"] == 110
    # 转置后"层"沿 y，"泳道"沿 x：宽取泳道最大宽 20、高取层累加 140。
    assert out["contentSize"] == {"width": 20, "height": 140}


# ── packTilesIntoGrid（瓦片打包）────────────────────────────────


def _collector():
    placements: list[tuple[float, float]] = []

    def make(width: float, height: float) -> Tile:
        return Tile(width=width, height=height, place=lambda x, y: placements.append((x, y)))

    return placements, make


def test_瓦片打包_空表回零():
    assert pack_tiles_into_grid([], 10, 0) == {"width": 0, "height": 0}


def test_瓦片打包_列宽与行高各自取该列该行的最大():
    placements, make = _collector()
    tiles = [make(10, 20), make(30, 5), make(20, 20), make(10, 10)]

    size = pack_tiles_into_grid(tiles, 10, 100)

    # 2 列 2 行：列宽 [20, 30]、行高 [20, 20]。
    assert placements == [(0, 100), (30, 100), (0, 130), (30, 130)]
    assert size == {"width": 60, "height": 50}


def test_瓦片打包_原点_y_只加一次():
    placements, make = _collector()

    pack_tiles_into_grid([make(10, 10)], 10, 42)

    assert placements == [(0, 42)]


# ── placeGridClustered（聚类网格）──────────────────────────────


def test_聚类_没有内部边时就是纯网格():
    children = [_child(f"n{i}", 10, 10) for i in range(3)]

    out = place_grid_clustered(children, [], {"width": 10, "height": 10}, 10)

    assert {item["id"] for item in out["children"]} == {"n0", "n1", "n2"}
    # `pickGridCols(3)` = 2 → 两列两行。
    assert out["contentSize"] == {"width": 30, "height": 30}


def test_聚类_自环不算内部边_与分层那一层刻意不同():
    # `e.source !== e.target`——这一层**过滤**自环，所以"只有自环"
    # 等于"没有边"，走纯网格。与 `placeVerticalLayered` 的行为相反。
    children = [_child("a", 10, 10), _child("b", 10, 10)]

    out = place_grid_clustered(children, [_edge("a", "a")], {"width": 10, "height": 10}, 10)

    placed = _by_id(out["children"])
    # `pickGridCols(2)` 是 1 列 → 竖着排（relX 都是 0，relY 差一格）。
    assert placed["a"]["relX"] == 0
    assert placed["b"]["relX"] == 0
    assert placed["b"]["relY"] == 20


def test_聚类_有边的连通分量单独排成一档_孤立节点排在下面():
    children = [_child("a", 10, 10), _child("b", 10, 10), _child("lone", 10, 10)]

    out = place_grid_clustered(children, [_edge("a", "b")], {"width": 10, "height": 10}, 10)

    placed = _by_id(out["children"])
    # 有边那一档是「a→b」：两层（宽 10+100+10=120）、一条泳道（高 10）。
    assert placed["a"]["relY"] == 0
    assert placed["b"]["relX"] == 110
    # 孤立节点从工作流那一档下面开始（10 + 间距 10 = 20）。
    assert placed["lone"]["relY"] == 20
    assert out["contentSize"] == {"width": 120, "height": 30}


def test_聚类_全是孤立节点时不额外加档间距():
    children = [_child(f"n{i}", 10, 10) for i in range(4)]

    out = place_grid_clustered(children, [], {"width": 10, "height": 10}, 10)

    # 只有一档 → `bothTiers` 为假 → 高度就是网格自己的高度。
    assert out["contentSize"] == {"width": 30, "height": 30}


# ── extractOrderValue（下单号解析）──────────────────────────────


def test_下单号_数字直接用():
    assert extract_order_value({"data": {"params": {"order": 3}}}) == 3
    assert extract_order_value({"data": {"params": {"order": 0}}}) == 0


def test_下单号_字符串按_js_的_parseFloat_解析():
    # 下单号落盘时是字符串（`String(assetIndex)`）。
    assert extract_order_value({"data": {"params": {"order": "3"}}}) == 3
    assert extract_order_value({"data": {"params": {"order": " 2.5 "}}}) == 2.5
    # `Number.parseFloat` 取**最长合法前缀**：`"3abc"` 是 3，不是 NaN。
    assert extract_order_value({"data": {"params": {"order": "3abc"}}}) == 3


def test_下单号_解析不出来的回_None():
    for bad in ["", "abc", None, True, {"x": 1}]:
        assert extract_order_value({"data": {"params": {"order": bad}}}) is None, bad


def test_下单号_数组我们回_None_这一格是刻意取舍():
    # ⚠️ **登记过的差异**：前端走 `Number.parseFloat(String(raw2))`，而
    # `String([1])` 是 `"1"` → 前端会得到 **1**。我们不做 `String()` 强转，
    # 回 `None`（= 当成"没写下单号"）。
    # 影响面：`data.params.order` 只有在被手改成数组时才有区别，而我们自己只写字符串。
    assert extract_order_value({"data": {"params": {"order": [1]}}}) is None


def test_下单号_没有那条路径也回_None():
    assert extract_order_value({}) is None
    assert extract_order_value({"data": {}}) is None
    assert extract_order_value({"data": {"params": {}}}) is None
    assert extract_order_value({"data": None}) is None


def test_下单号_无穷不算数():
    assert extract_order_value({"data": {"params": {"order": float("inf")}}}) is None


# ── sortedByRowBand（行带排序）──────────────────────────────────


def test_排序_有下单号的排在没下单号的前面():
    raw = [
        {"node": {"id": "b", "positions": {"workflow": {"x": 0, "y": 0}}}, "size": {}},
        {"node": {"id": "a", "data": {"params": {"order": 1}}, "positions": {}}, "size": {}},
    ]

    out = sorted_by_row_band(raw, "workflow", 10)

    assert [item["node"]["id"] for item in out] == ["a", "b"]


def test_排序_两个都有下单号时按下单号():
    raw = [
        {"node": {"id": "b", "data": {"params": {"order": 2}}}, "size": {}},
        {"node": {"id": "a", "data": {"params": {"order": 1}}}, "size": {}},
    ]

    out = sorted_by_row_band(raw, "workflow", 10)

    assert [item["node"]["id"] for item in out] == ["a", "b"]


def test_排序_都没有下单号时按_y_行带再按_x():
    raw = [
        {"node": {"id": "右下", "positions": {"workflow": {"x": 90, "y": 100}}}, "size": {}},
        {"node": {"id": "左上", "positions": {"workflow": {"x": 10, "y": 100}}}, "size": {}},
        {"node": {"id": "头一行", "positions": {"workflow": {"x": 50, "y": 0}}}, "size": {}},
    ]

    out = sorted_by_row_band(raw, "workflow", 60)

    assert [item["node"]["id"] for item in out] == ["头一行", "左上", "右下"]


def test_排序_同一行带内按_x_而不是按_y():
    # `|ay - by| <= rowBand` 时**只比 x**——"抖动的 y 不该改变左右顺序"。
    raw = [
        {"node": {"id": "右", "positions": {"workflow": {"x": 90, "y": 5}}}, "size": {}},
        {"node": {"id": "左", "positions": {"workflow": {"x": 10, "y": 0}}}, "size": {}},
    ]

    out = sorted_by_row_band(raw, "workflow", 60)

    assert [item["node"]["id"] for item in out] == ["左", "右"]


def test_排序_坏坐标不会把它整条崩掉():
    # 手改坏的画布里 `positions[mode]` 可能是 `null`、坐标可能是字符串。
    # `pa?.y ?? 0` 的语义是把它们当 0；直接写 `abs(None - 0)` 会当场 TypeError
    # ——而排布不该因为一个坏节点整条崩掉。
    raw = [
        {"node": {"id": "坏", "positions": {"workflow": None}}, "size": {}},
        {
            "node": {"id": "更坏", "positions": {"workflow": {"x": "左边", "y": None}}},
            "size": {},
        },
        {"node": {"id": "好的", "positions": {"workflow": {"x": 1, "y": 2}}}, "size": {}},
    ]

    out = sorted_by_row_band(raw, "workflow", 60)

    assert [item["node"]["id"] for item in out] == ["坏", "更坏", "好的"]


def test_排序_没有坐标的当原点处理():
    # `pa?.y ?? 0`——缺坐标不是"排最后"，是"当成 (0,0)"。
    raw = [
        {"node": {"id": "有坐标", "positions": {"workflow": {"x": 5, "y": 5}}}, "size": {}},
        {"node": {"id": "没坐标"}, "size": {}},
    ]

    out = sorted_by_row_band(raw, "workflow", 60)

    assert [item["node"]["id"] for item in out] == ["没坐标", "有坐标"]


def test_排序_两个都有下单号且相同时退回位置():
    raw = [
        {
            "node": {
                "id": "右",
                "data": {"params": {"order": 1}},
                "positions": {"workflow": {"x": 90, "y": 0}},
            },
            "size": {},
        },
        {
            "node": {
                "id": "左",
                "data": {"params": {"order": 1}},
                "positions": {"workflow": {"x": 10, "y": 0}},
            },
            "size": {},
        },
    ]

    out = sorted_by_row_band(raw, "workflow", 60)

    assert [item["node"]["id"] for item in out] == ["左", "右"]


def test_排序_不改入参():
    raw = [
        {"node": {"id": "b", "positions": {"workflow": {"x": 9, "y": 0}}}, "size": {}},
        {"node": {"id": "a", "positions": {"workflow": {"x": 1, "y": 0}}}, "size": {}},
    ]

    sorted_by_row_band(raw, "workflow", 60)

    assert [item["node"]["id"] for item in raw] == ["b", "a"]


# ── relayoutGroupChildren（组内重排）─────────────────────────────


def _group_canvas(
    children: list[dict],
    *,
    group_size: dict | None = None,
    frame_mode: str | None = None,
    edges: list[dict] | None = None,
) -> dict:
    size = group_size if group_size is not None else {"width": 999, "height": 999}
    nodes = [
        {
            "id": "g1",
            "type": "group",
            "positions": {"workflow": {"x": 100, "y": 200}},
            "sizes": {"workflow": size},
            "size": size,
            "data": {} if frame_mode is None else {"frameMode": frame_mode},
        }
    ]
    for index, child in enumerate(children):
        nodes.append(
            {
                "id": child["id"],
                "type": "image",
                "parentId": "g1",
                "positions": {"workflow": {"x": index * 5, "y": index * 5}},
                "size": child["size"],
            }
        )
    return _canvas(nodes, edges=edges)


def _positions(canvas: dict) -> dict[str, dict]:
    return {node["id"]: node["positions"]["workflow"] for node in canvas["nodes"]}


def test_重排_组不存在或不是组时一个字节都不动():
    canvas = _canvas([_node("n1")])

    out = relayout_group_children(canvas, "g1", "grid")

    assert out == {"canvas": canvas, "updatedNodes": [], "changed": False}


def test_重排_没有子节点时不动():
    canvas = _canvas([_node("g1", "group")])

    out = relayout_group_children(canvas, "g1", "grid")

    assert out["changed"] is False
    assert out["canvas"] is canvas


def test_重排_两个子节点是一列不是一行():
    # `pickGridCols(2) == 1` → 两个节点**竖着**排。这一格最容易想当然成"一行两个"。
    canvas = _group_canvas([_child("a", 100, 50), _child("b", 100, 50)])

    out = relayout_group_children(canvas, "g1", "grid")

    assert _positions(out["canvas"])["a"] == {"x": 24, "y": 48}
    assert _positions(out["canvas"])["b"] == {"x": 24, "y": 198}


def test_重排_三个子节点是两列():
    canvas = _group_canvas(
        [_child("a", 100, 50), _child("b", 100, 50), _child("c", 100, 50)]
    )

    out = relayout_group_children(canvas, "g1", "grid")

    positions = _positions(out["canvas"])
    # 第二列的格子原点 = `1 * (cell.width + gap)` = 200，加内边距 24。
    assert positions["a"] == {"x": 24, "y": 48}
    assert positions["b"] == {"x": 224, "y": 48}
    assert positions["c"] == {"x": 24, "y": 198}


def test_重排_组框尺寸是内容加内边距():
    canvas = _group_canvas(
        [_child("a", 100, 50), _child("b", 100, 50), _child("c", 100, 50)]
    )

    out = relayout_group_children(canvas, "g1", "grid")

    group = next(node for node in out["canvas"]["nodes"] if node["id"] == "g1")
    # 内容 300x200（两列 + 100 间距；两行 + 100 行距）→ 加 24/48/24。
    assert group["sizes"]["workflow"] == {"width": 348, "height": 272}
    assert group["size"] == {"width": 348, "height": 272}


def test_重排_把窗口模式刷成_auto():
    canvas = _group_canvas([_child("a", 100, 50), _child("b", 100, 50)], frame_mode="manual")

    out = relayout_group_children(canvas, "g1", "grid")

    group = next(node for node in out["canvas"]["nodes"] if node["id"] == "g1")
    assert group["data"]["frameMode"] == "auto"


def test_重排_manual_帧即使几何没变也算变过():
    # `if (!anyChanged && prevFrameMode === "manual") anyChanged = true;`
    # ——不给这一格，一个手动摆过的组永远不会被自动收口。
    first = relayout_group_children(
        _group_canvas([_child("a", 100, 50), _child("b", 100, 50)]), "g1", "grid"
    )
    manual = {
        **first["canvas"],
        "nodes": [
            {**node, "data": {**node.get("data", {}), "frameMode": "manual"}}
            if node["id"] == "g1"
            else node
            for node in first["canvas"]["nodes"]
        ],
    }

    again = relayout_group_children(manual, "g1", "grid")

    assert again["changed"] is True


def test_重排_第二次跑同样输入算作没变():
    first = relayout_group_children(
        _group_canvas([_child("a", 100, 50), _child("b", 100, 50)]), "g1", "grid"
    )

    again = relayout_group_children(first["canvas"], "g1", "grid")

    assert again["changed"] is False
    assert again["updatedNodes"] == []


def test_重排_竖排走分层而不是网格():
    canvas = _group_canvas([_child("a", 100, 50), _child("b", 100, 50)])

    out = relayout_group_children(canvas, "g1", "vertical")

    positions = _positions(out["canvas"])
    # 无边 → 同一层两条泳道 → y 分别是 48 与 48+50+100=198。
    assert positions["a"] == {"x": 24, "y": 48}
    assert positions["b"] == {"x": 24, "y": 198}


def test_重排_横排就是竖排的转置():
    canvas = _group_canvas([_child("a", 100, 50), _child("b", 100, 50)])

    out = relayout_group_children(canvas, "g1", "horizontal")

    positions = _positions(out["canvas"])
    # 转置：泳道沿 x 推进（24 与 24+100+100=224），层沿 y 固定 48。
    assert positions["a"] == {"x": 24, "y": 48}
    assert positions["b"] == {"x": 224, "y": 48}


def test_重排_认不出的布局名当网格():
    # 内层认三个值（`"vertical"` / `"horizontal"` / 其余当网格），
    # **外层 DTO 只放行两个**（`GROUP_LAYOUT_KINDS`）。这一格钉内层的三值判据。
    children = [_child("a", 100, 50), _child("b", 100, 50), _child("c", 100, 50)]

    unknown = relayout_group_children(_group_canvas(children), "g1", "别的")
    grid = relayout_group_children(_group_canvas(children), "g1", "grid")

    assert _positions(unknown["canvas"]) == _positions(grid["canvas"])


def test_重排_组自己的位置不动():
    canvas = _group_canvas([_child("a", 100, 50), _child("b", 100, 50)])

    out = relayout_group_children(canvas, "g1", "grid")

    assert _positions(out["canvas"])["g1"] == {"x": 100, "y": 200}


def test_重排_只动这个组的子节点():
    canvas = _group_canvas([_child("a", 100, 50), _child("b", 100, 50)])
    canvas["nodes"].append(
        {
            "id": "别人的孩子",
            "type": "image",
            "parentId": "g2",
            "positions": {"workflow": {"x": 1, "y": 2}},
        }
    )

    out = relayout_group_children(canvas, "g1", "grid")

    assert _positions(out["canvas"])["别人的孩子"] == {"x": 1, "y": 2}


def test_重排_更新的节点表里组排在最前面():
    canvas = _group_canvas([_child("a", 100, 50), _child("b", 100, 50)])

    out = relayout_group_children(canvas, "g1", "grid")

    assert [node["id"] for node in out["updatedNodes"]] == ["g1", "a", "b"]


def test_重排_边的先后不影响结果():
    children = [_child("a", 100, 50), _child("b", 100, 50), _child("c", 100, 50)]
    edges = [_edge("a", "b"), _edge("b", "c")]

    forwards = relayout_group_children(_group_canvas(children, edges=edges), "g1", "grid")
    backwards = relayout_group_children(
        _group_canvas(children, edges=list(reversed(edges))), "g1", "grid"
    )

    assert _positions(forwards["canvas"]) == _positions(backwards["canvas"])


def test_重排_坐标落进画布的是_js_那样的数字():
    # JS 只有一种数字类型，`JSON.stringify(24.0)` 是 `24`。我们这边
    # `24 + (100-100)/2` 会算出 `24.0`——不归一的话，画布文件里会多两个字节，
    # 而画布文件是**按字节**比对的。
    canvas = _group_canvas([_child("a", 100, 50), _child("b", 100, 50)])

    out = relayout_group_children(canvas, "g1", "grid")

    for point in _positions(out["canvas"]).values():
        assert isinstance(point["x"], int)
        assert isinstance(point["y"], int)
    group = next(node for node in out["canvas"]["nodes"] if node["id"] == "g1")
    assert isinstance(group["sizes"]["workflow"]["width"], int)


def test_重排_半数宽的子节点留下真的小数():
    # 反向：**不是**把一切取整。居中算出 `x.5` 时就该是 `x.5`——保留这个小数。
    # 格子宽取的是**最宽的那个子节点**，所以只有更窄的那个会算出 .5。
    canvas = _group_canvas([_child("a", 101, 50), _child("b", 100, 50)])

    out = relayout_group_children(canvas, "g1", "grid")

    positions = _positions(out["canvas"])
    assert positions["a"]["x"] == 24
    assert positions["b"]["x"] == 24.5
    assert math.isclose(positions["b"]["x"], 24.5)
