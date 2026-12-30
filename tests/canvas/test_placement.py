"""落位几何引擎。

落位分五层：连通性挑批 → 分列取最右 → 同列堆叠/超限换列 →
撞了解撞（两轮）→ 没有可依附的节点时才走按行网格
（gap=100、每行 8 列、50 次尝试）。

每条断言钉的都是这五层里容易写错的判据。
"""

from canvas.placement import (
    DEFAULT_PLACEMENT_GAP,
    DEFAULT_WORKFLOW_LAYER_SPACING,
    DEFAULT_WORKFLOW_NODE_SPACING,
    MAX_STACK_PER_COLUMN,
    compute_derived_node_position,
    find_free_position_for_rects,
    find_free_position_from_anchor,
    group_rects_by_rows,
    locality_rect_gap_squared,
    locality_rects_are_connected,
    local_derived_peers,
    rects_overlap,
    resolve_derived_collision,
    rightmost_peer_column,
    row_first_candidate,
    vertical_clearance_violation,
)


def _r(x: float, y: float, w: float = 100, h: float = 100) -> dict:
    return {"x": x, "y": y, "width": w, "height": h}


# ── 矩形相交 ────────────────────────────────────────────────────────


def test_贴边不算相交():
    # Why 严格不等号：gap 就是拿来留缝的。把贴边判成相交，每个间距都白留一份。
    assert rects_overlap(_r(0, 0), _r(100, 0)) is False
    assert rects_overlap(_r(0, 0), _r(99, 0)) is True


def test_外扩_margin_会让擦边变成相交():
    assert rects_overlap(_r(0, 0), _r(105, 0), margin=5) is False  # 5 < 5 不成立 → 不相交
    assert rects_overlap(_r(0, 0), _r(104, 0), margin=5) is True


# ── 垂直净空 ────────────────────────────────────────────────────────


def test_垂直净空_三种不违规():
    above = _r(0, 50)  # 头顶上方那个：底边 150
    # 间距**正好等于** gap 不算违规（判据是 `< gap`）——所以是 250 不是 200
    assert vertical_clearance_violation(_r(0, 250), above, gap=100, margin=0) is False
    assert vertical_clearance_violation(_r(300, 160), above, gap=100, margin=0) is False  # 水平错开
    assert vertical_clearance_violation(_r(0, 100), above, gap=100, margin=0) is False  # 它不在上面


def test_垂直净空_挨太近就违规():
    below = _r(0, 50)  # 底边 150
    assert vertical_clearance_violation(_r(0, 160), below, gap=100, margin=0) is True


# ── 分行 ────────────────────────────────────────────────────────────


def test_分行_容差内算同一行_行内按_x_排():
    rows = group_rects_by_rows([_r(500, 100), _r(0, 105), _r(0, 300)], tolerance=10)
    assert len(rows) == 2
    assert [r["x"] for r in rows[0]["rects"]] == [0, 500]  # 行内排过
    assert rows[0]["maxHeight"] == 100


def test_分行_行按_y_升序_容差外另起一行():
    rows = group_rects_by_rows([_r(0, 300, h=50), _r(0, 100, h=20)], tolerance=10)
    assert [row["y"] for row in rows] == [100, 300]
    assert [row["maxHeight"] for row in rows] == [20, 50]


# ── 行首选位 ────────────────────────────────────────────────────────


def test_空画布的落点是原点():
    first = row_first_candidate([], {"width": 100, "height": 100}, 100, 8, 10)
    assert first["position"] == {"x": 0, "y": 0}
    assert first["maxRowWidth"] == 100 * 8 + 100 * 7


def test_行没满时追加到最下面一行的右边():
    first = row_first_candidate([_r(0, 0), _r(200, 0)], {"width": 100, "height": 100}, 100, 8, 10)
    assert first["position"] == {"x": 400, "y": 0}


def test_行满了就换行_落到那一行下方():
    # 一行 8 列：占满之后第 9 个必须换行。
    occupied = [_r(i * 200, 0) for i in range(8)]
    first = row_first_candidate(occupied, {"width": 100, "height": 100}, 100, 8, 10)
    assert first["position"] == {"x": 0, "y": 200}


def test_行没满但本来就超宽时也换行():
    # 上限是按**新节点宽度**算的——它回答"还能不能再塞这么大一个"。
    occupied = [_r(0, 0), _r(5000, 0)]
    first = row_first_candidate(occupied, {"width": 100, "height": 100}, 100, 8, 10)
    assert first["position"]["x"] == 0  # 回到行首
    assert first["position"]["y"] == 200  # 落到行下


# ── 按行找空位 ──────────────────────────────────────────────────────


def test_没有占位时落在原点():
    assert find_free_position_for_rects([], {"width": 100, "height": 100}) == {"x": 0, "y": 0}


def test_撞上了往右挪一个位():
    out = find_free_position_for_rects([_r(0, 0)], {"width": 100, "height": 100})
    assert out == {"x": 200, "y": 0}  # 100 宽 + 100 gap


def test_右挪会超出本行时换行():
    # 行宽上限 = 100*1 + 100*0 = 100（maxCols=1）→ 右边放不下，只能换行。
    out = find_free_position_for_rects(
        [_r(0, 0)], {"width": 100, "height": 100}, {"maxCols": 1}
    )
    assert out == {"x": 0, "y": 200}


def test_水平不重叠时仍要看竖直净空_挨太近就往下压():
    # Why 这一步不能省：水平错开的两行若挨得太近，视觉上仍然是一坨。
    #
    # 构造要点：候选点必须**水平落在一个更高的行下方**才会触发。
    # 候选点是"最下面那一行的右端"，所以那一行要窄、而它上面那行要横跨到候选点的 x。
    occupied = [_r(0, 0, w=1000), _r(0, 150)]
    out = find_free_position_for_rects(occupied, {"width": 100, "height": 100})
    # 候选 (200,150) 不撞任何东西，但 (0,0,1000×100) 的底边离它只有 50 < gap
    assert out == {"x": 200, "y": 200}


# ── 从锚点找空位 ────────────────────────────────────────────────────


def test_锚点没被占就直接用锚点():
    assert find_free_position_from_anchor({"x": 10, "y": 20}, {"width": 100, "height": 100}, []) == {
        "x": 10,
        "y": 20,
    }


def test_锚点被占时沿_x_挪():
    out = find_free_position_from_anchor(
        {"x": 0, "y": 0}, {"width": 100, "height": 100}, [_r(0, 0)]
    )
    assert out == {"x": 200, "y": 0}


def test_两轴都超预算时回锚点原坐标():
    # Why "放弃"要回锚点而不是抛：这是落位的兜底——给不出更好的位置时，
    # 放在锚点（可能压着别人）好过一次操作整体失败。
    out = find_free_position_from_anchor(
        {"x": 0, "y": 0},
        {"width": 100, "height": 100},
        [_r(0, 0)],
        {"maxShift": 1},  # 往哪挪都超标
    )
    assert out == {"x": 0, "y": 0}


def test_shiftAxis_为_y_时先往下挪():
    out = find_free_position_from_anchor(
        {"x": 0, "y": 0}, {"width": 100, "height": 100}, [_r(0, 0)], {"shiftAxis": "y"}
    )
    assert out == {"x": 0, "y": 200}


# ── 解撞（两轮） ────────────────────────────────────────────────────


def test_没占位时原样返回候选点():
    out = resolve_derived_collision(
        {"x": 5, "y": 6}, {"width": 10, "height": 10}, 100, 100, {"occupied": []}
    )
    assert out == {"x": 5, "y": 6}


def test_撞了沿主轴挪一层():
    out = resolve_derived_collision(
        {"x": 0, "y": 0},
        {"width": 100, "height": 100},
        DEFAULT_WORKFLOW_NODE_SPACING,
        DEFAULT_WORKFLOW_LAYER_SPACING,
        {"occupied": [_r(0, 0)]},
    )
    assert out == {"x": 200, "y": 0}


def test_主轴超预算就换副轴():
    out = resolve_derived_collision(
        {"x": 0, "y": 0},
        {"width": 100, "height": 100},
        DEFAULT_WORKFLOW_NODE_SPACING,
        DEFAULT_WORKFLOW_LAYER_SPACING,
        {"occupied": [_r(0, 0)], "maxCollisionShift": 50},
    )
    assert out == {"x": 0, "y": 200}


def test_第二轮无预算_至少给一个放得下的位置():
    # 第一轮被预算挡死之后，第二轮沿副轴一路挤下去。
    occupied = [_r(0, 0), _r(0, 200)]
    out = resolve_derived_collision(
        {"x": 0, "y": 0},
        {"width": 100, "height": 100},
        DEFAULT_WORKFLOW_NODE_SPACING,
        DEFAULT_WORKFLOW_LAYER_SPACING,
        {"occupied": occupied, "maxCollisionShift": 50},
    )
    assert out["y"] > 200  # 挤到了两个挡路者下面
    assert out["x"] == 0


# ── 分列 ────────────────────────────────────────────────────────────


def test_分列_容差内的算同一列_取最右那一列():
    peers = [_r(0, 0), _r(5, 200), _r(300, 0)]
    column = rightmost_peer_column(peers)
    assert column == [_r(300, 0)]


def test_分列_只有一列时全给():
    peers = [_r(0, 0), _r(3, 200), _r(300, 0), _r(306, 300)]
    assert rightmost_peer_column(peers) == [_r(300, 0), _r(306, 300)]


# ── 连通性 ──────────────────────────────────────────────────────────


def test_连通看的是空隙不是中心距():
    # 两个很宽的节点中心距很远，但贴着——那是一批的。
    assert locality_rects_are_connected(_r(0, 0, w=1000), _r(1010, 0, w=1000), 50) is True


def test_空隙平方_未开方():
    a = _r(0, 0)
    b = _r(130, 40)  # 水平空隙 30、竖直空隙 0
    assert locality_rect_gap_squared(a, b) == 30 * 30


# ── 挑"同一批" ──────────────────────────────────────────────────────


def test_一个兄弟都没有时直接返回空表():
    assert local_derived_peers(_r(0, 0), [], 100, 100, {"width": 100, "height": 100}) == []


def test_离得太远的兄弟不进这一批():
    # 连通范围是 DEFAULT_MAX_DERIVED_COLLISION_SHIFT（1200）——画布另一头的节点不算同一批。
    far = _r(99999, 0)
    assert local_derived_peers(
        _r(0, 0), [far], DEFAULT_WORKFLOW_NODE_SPACING, DEFAULT_WORKFLOW_LAYER_SPACING,
        {"width": 100, "height": 100},
    ) == []


def test_连得上的兄弟被收进这一批():
    near = _r(200, 0)
    picked = local_derived_peers(
        _r(0, 0), [near], DEFAULT_WORKFLOW_NODE_SPACING, DEFAULT_WORKFLOW_LAYER_SPACING,
        {"width": 100, "height": 100},
    )
    assert picked == [near]


# ── 派生落点（三情形）──────────────────────────────────────────────


def test_没有兄弟时摆在来源右侧一层间距处():
    out = compute_derived_node_position(_r(0, 0), [])
    assert out == {"x": 100 + DEFAULT_WORKFLOW_LAYER_SPACING, "y": 0}


def test_有兄弟时堆在那一列最下面那个的下方():
    peers = [_r(200, 0), _r(200, 200)]
    out = compute_derived_node_position(_r(0, 0), peers)
    assert out == {"x": 200, "y": 200 + 100 + DEFAULT_WORKFLOW_NODE_SPACING}


def test_那一列堆满时另起一列_从顶上开始长():
    # Why y 回到**最上面**那个：新的一列从顶上开始长，不是接着最下面那个继续往下。
    peers = [_r(200, i * 200) for i in range(MAX_STACK_PER_COLUMN)]
    out = compute_derived_node_position(_r(0, 0), peers)
    assert out["x"] == 300 + DEFAULT_WORKFLOW_LAYER_SPACING  # 那一列的最右边缘 + 层间距
    assert out["y"] == 0  # 顶上那一个的 y


def test_probeOnStack_关时堆叠落点不解撞():
    peers = [_r(200, 0), _r(200, 200)]
    occupied = [_r(200, 400)]  # 正好压在堆叠落点上
    out = compute_derived_node_position(
        _r(0, 0), peers, collision={"occupied": occupied}, probe_on_stack=False
    )
    assert out == {"x": 200, "y": 400}  # 直接给出堆叠落点，压着就压着


def test_probeOnStack_开时堆叠落点会解撞():
    peers = [_r(200, 0), _r(200, 200)]
    occupied = [_r(200, 400)]
    out = compute_derived_node_position(
        _r(0, 0), peers, collision={"occupied": occupied}, probe_on_stack=True
    )
    # 解撞默认沿**主轴（x）**挪，所以动的可能是 x 而不是 y，不能只断言 y 变了。
    assert out != {"x": 200, "y": 400}


def test_无兄弟那一路_给了_collision_就解撞_不看_probeOnStack():
    # Why 两条路的判据不同：无兄弟那条只看"有没有 collision"。
    occupied = [_r(200, 0)]
    out = compute_derived_node_position(
        _r(0, 0), [], collision={"occupied": occupied}, probe_on_stack=False
    )
    assert out != {"x": 200, "y": 0}
