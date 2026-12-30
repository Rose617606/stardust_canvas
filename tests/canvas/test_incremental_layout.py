"""画布级落位：有来源就贴着来源摆，来源给不出坐标就按行找空位。

这一层是**子图拆分之后的兜底**：主图没有当前模式的坐标时，画布级派生落点
交给它处理。

两条容易写错的地方：

1. **尺寸读两套字段**。来源的尺寸走 `node.sizes[mode]` → `node.size` → 调用方给的
   兜底这三级回退——**原始字段，不是 footprint**；而兄弟（peers）的尺寸走
   `src/canvas/node_size.py` 的 `resolve_node_footprint`。混成一个，占位卡的位置
   就会算错。
2. **collision 只在两种情况下才建**：垂直堆叠，或**一个兄弟都没有**。有兄弟又不
   堆叠时它连 `occupied` 都不扫——于是落点可以压着别人。这不是漏写，是"贴着同一
   批摆"优先于"不压别人"。

矩形的键名是 `width` / `height`；本仓库 `src/canvas/placement.py` 的 `rects_overlap`
读的也是这两个键，两边判据一致。
"""

import inspect

from canvas.incremental_layout import (
    find_free_position,
    get_derived_node_position_from_canvas_multi,
    node_to_rect,
    resolve_absolute_position,
    resolve_derived_or_free_position,
    rightmost_local_source_cluster,
    source_boxes_are_local,
)
from canvas.node_size import TEXT_CARD_DEFAULT_SIZE
from canvas.placement import rects_overlap

MODE = "freeform"


def _node(
    node_id: str,
    x: float | None = None,
    y: float | None = None,
    *,
    width: float = 100,
    height: float = 100,
    mode: str = MODE,
    **extra: object,
) -> dict:
    node: dict = {
        "id": node_id,
        "type": "image",
        "positions": {},
        "size": {"width": width, "height": height},
    }
    if x is not None:
        node["positions"][mode] = {"x": x, "y": y}
    node.update(extra)
    return node


def _canvas(nodes: list[dict], edges: list[dict] | None = None, mode: str = MODE) -> dict:
    return {"version": 1, "mode": mode, "nodes": nodes, "edges": edges or []}


def _box(x: float, y: float, width: float = 100, height: float = 100) -> dict:
    return {"x": x, "y": y, "width": width, "height": height}


def _derivation(source_id: str, target_id: str, edge_type: str | None = None) -> dict:
    edge = {"id": f"{source_id}->{target_id}", "source": source_id, "target": target_id}
    if edge_type is not None:
        edge["type"] = edge_type
    return edge


def _at(position: dict, size: dict) -> dict:
    return {**position, **size}


# ── node_to_rect：节点到矩形 ─────────────────────────────────────────


def test_没有这一模式的坐标时回_None():
    assert node_to_rect(_node("n1"), MODE) is None


def test_坐标是空对象时照走_两个轴是_undefined():
    # 判的是坐标对象是否为真值（`if (!pos)` 拦不住 `{}`）——**`{}` 是真值**，
    # 不是假值。当成假值的话，这张卡在找空位时**当自己不存在**（落点回 (0,0)）；
    # 按真值处理则是**占着 (undefined, undefined) 的盒子**（落点算出 NaN）。
    #
    # 空对象时两个轴都是 `undefined`，宽高仍按 footprint 解出；
    # 出网时 `undefined` 序列化成 `null`，本仓库里就是 `None`。
    node = _node("n1")
    node["positions"][MODE] = {}
    assert node_to_rect(node, MODE) == {
        "x": None,
        "y": None,
        "width": 100,
        "height": 100,
    }


def test_坐标只有一个轴时另一个轴是_undefined():
    # 同一条判据的姊妹格：只有一个轴时另一个轴是 `undefined`（本仓库即 `None`）。
    # Python 直接下标会当场 KeyError。
    node = _node("n1")
    node["positions"][MODE] = {"x": 10}
    assert node_to_rect(node, MODE) == {
        "x": 10,
        "y": None,
        "width": 100,
        "height": 100,
    }


def test_坐标取自己的那一份_不累加父节点():
    # Why 这里读的就是**相对**坐标：调用方 `find_free_position`
    # （`src/canvas/incremental_layout.py`）已经把有父的节点筛掉了，所以进来的
    # 都是没有父的——累加父链是 `resolve_absolute_position` 的活，两者不是一回事。
    node = _node("n1", 10, 20, parentId="g1")
    assert node_to_rect(node, MODE) == _box(10, 20)


def test_尺寸走_footprint_而不是原始的_size_字段():
    node = _node("n1", 0, 0, width=1, height=1, type="placeholder", data={"status": "generating"})
    rect = node_to_rect(node, MODE)
    assert (rect["width"], rect["height"]) == (350, 248)


# ── find_free_position：找空位 ───────────────────────────────────────


def test_空画布落在原点():
    assert find_free_position([], MODE, {"width": 100, "height": 100}) == {"x": 0, "y": 0}


def test_有父节点的节点不占位():
    # 子节点的坐标是相对父的，拿它当占位会算出一批假碰撞。
    nodes = [_node("child", 0, 0, parentId="g1")]
    assert find_free_position(nodes, MODE, {"width": 100, "height": 100}) == {"x": 0, "y": 0}


def test_没有当前模式坐标的节点不占位():
    nodes = [_node("n1")]
    assert find_free_position(nodes, MODE, {"width": 100, "height": 100}) == {"x": 0, "y": 0}


def test_占位用的是节点的_footprint_不是它的_size_字段():
    # 占位卡记着 size 100×100，但它的形状是 350×248——占位表要按后者算。
    nodes = [_node("p1", 0, 0, width=100, height=100, type="placeholder", data={"status": "generating"})]
    out = find_free_position(nodes, MODE, {"width": 350, "height": 500})
    assert out == {"x": 450, "y": 0}  # 350 宽 + 100 间距


def test_默认的新节点尺寸是文本卡():
    # 默认值只能从签名上钉：尺寸怎么用进落位，上面那几条 footprint 用例已经覆盖；
    # 这里钉的是**签名上的默认值本身**（常量被谁换了，这条要响）。
    parameter = inspect.signature(find_free_position).parameters["new_size"]
    assert parameter.default == TEXT_CARD_DEFAULT_SIZE
    # 默认新卡尺寸是 400×600（签名默认值就是这一份）。
    assert parameter.default == {"width": 400, "height": 600}


# ── resolve_absolute_position：沿父链累加 ────────────────────────────


def test_自己没有这一模式的坐标就回_None():
    assert resolve_absolute_position(_canvas([_node("n1")]), _node("n1"), MODE) is None


def test_没有父节点时就是自己的坐标():
    node = _node("n1", 30, 40)
    assert resolve_absolute_position(_canvas([node]), node, MODE) == {"x": 30, "y": 40}


def test_沿父链逐级累加():
    parent = _node("p", 100, 200)
    grandparent = _node("g", 1000, 2000)
    parent["parentId"] = "g"
    child = _node("n1", 1, 2, parentId="p")
    canvas = _canvas([grandparent, parent, child])
    assert resolve_absolute_position(canvas, child, MODE) == {"x": 1101, "y": 2202}


def test_父节点不在画布上时停在原地_不编一个原点():
    node = _node("n1", 7, 8, parentId="不见了")
    assert resolve_absolute_position(_canvas([node]), node, MODE) == {"x": 7, "y": 8}


def test_父节点没有这一模式的坐标时停在原地():
    parent = _node("p", 100, 200)
    parent["positions"] = {}
    child = _node("n1", 7, 8, parentId="p")
    canvas = _canvas([parent, child])
    assert resolve_absolute_position(canvas, child, MODE) == {"x": 7, "y": 8}


def test_父链成环时不会转不出来():
    # 已访问集合里先放节点自己：A→B→A 只走一跳就停。
    a = _node("a", 1, 1, parentId="b")
    b = _node("b", 10, 20, parentId="a")
    canvas = _canvas([a, b])
    assert resolve_absolute_position(canvas, a, MODE) == {"x": 11, "y": 21}


# ── 来源簇：判定与取最右一簇 ─────────────────────────────────────────


def test_空隙正好等于阈值算同一簇():
    # 两个 100 宽的盒子：x=1300 时空隙正好是 1200（1300 - 100）。
    assert source_boxes_are_local(_box(0, 0), _box(1300, 0)) is True


def test_空隙超出一个像素就不算同一簇():
    assert source_boxes_are_local(_box(0, 0), _box(1301, 0)) is False


def test_只有一个来源时原样回():
    boxes = [{"id": "a", "x": 0, "y": 0, "width": 100, "height": 100}]
    assert rightmost_local_source_cluster(boxes) == boxes


def test_取最右那一簇():
    near = {"id": "a", "x": 0, "y": 0, "width": 100, "height": 100}
    far = {"id": "b", "x": 5000, "y": 0, "width": 100, "height": 100}
    assert rightmost_local_source_cluster([near, far]) == [far]


def test_连得上的一簇整簇收下_先收末尾那个():
    # 从 `remaining` 末尾取种子、再倒着扫——收进来的顺序是从后往前的。
    # 顺序不影响落点，但不要顺手排成"输入顺序"：那会改变成员被收进哪一簇。
    first = {"id": "a", "x": 0, "y": 0, "width": 100, "height": 100}
    second = {"id": "b", "x": 300, "y": 0, "width": 100, "height": 100}
    assert rightmost_local_source_cluster([first, second]) == [second, first]


def test_右边缘打平时比下边缘():
    # 两簇的右边缘都是 400，竖直隔得远（各成一簇）——深的那一簇赢。
    shallow = {"id": "a", "x": 0, "y": 0, "width": 400, "height": 100}
    deep = {"id": "b", "x": 0, "y": 5000, "width": 400, "height": 100}
    assert rightmost_local_source_cluster([shallow, deep]) == [deep]
    assert rightmost_local_source_cluster([deep, shallow]) == [deep]


# ── 画布级派生落点 ───────────────────────────────────────────────────


def test_来源不在画布上时回_None():
    assert get_derived_node_position_from_canvas_multi(_canvas([]), ["不见了"], MODE) is None


def test_来源没有坐标时回_None():
    canvas = _canvas([_node("m")])
    assert get_derived_node_position_from_canvas_multi(canvas, ["m"], MODE) is None


def test_来源表是空的时候回_None():
    canvas = _canvas([_node("m", 0, 0)])
    assert get_derived_node_position_from_canvas_multi(canvas, [], MODE) is None


def test_没有可用尺寸的来源不算数():
    # 三级都给不出尺寸（sizes / size / 调用方给的兜底全空）→ 这个来源被丢掉。
    node = _node("m", 0, 0)
    del node["size"]
    canvas = _canvas([node])
    assert get_derived_node_position_from_canvas_multi(canvas, ["m"], MODE) is None


def test_来源尺寸三级_sizes_优先():
    node = _node("m", 0, 0, width=200, height=200)
    node["sizes"] = {MODE: {"width": 250, "height": 250}}
    canvas = _canvas([node])
    out = get_derived_node_position_from_canvas_multi(
        canvas, ["m"], MODE, {"fallbackSourceSize": {"width": 90, "height": 90}}
    )
    assert out == {"x": 350, "y": 0}  # 250 宽 + 100 层间距


def test_来源尺寸三级_size_次之():
    canvas = _canvas([_node("m", 0, 0, width=200, height=200)])
    out = get_derived_node_position_from_canvas_multi(
        canvas, ["m"], MODE, {"fallbackSourceSize": {"width": 90, "height": 90}}
    )
    assert out == {"x": 300, "y": 0}


def test_来源尺寸三级最后用调用方给的兜底():
    node = _node("m", 0, 0)
    del node["size"]
    canvas = _canvas([node])
    out = get_derived_node_position_from_canvas_multi(
        canvas, ["m"], MODE, {"fallbackSourceSize": {"width": 90, "height": 90}}
    )
    assert out == {"x": 190, "y": 0}


def test_来源尺寸读的是原始字段不是_footprint():
    # 与兄弟那一侧相反（兄弟走 footprint 解析，见下一条用例）。
    node = _node("m", 0, 0, width=100, height=100, type="placeholder", data={"status": "generating"})
    canvas = _canvas([node])
    out = get_derived_node_position_from_canvas_multi(canvas, ["m"], MODE)
    assert out == {"x": 200, "y": 0}  # 100 宽 + 100 层间距，不是 350


def test_一个别的节点都没有时贴着来源右侧摆():
    canvas = _canvas([_node("m", 0, 0, width=100, height=100)])
    assert get_derived_node_position_from_canvas_multi(canvas, ["m"], MODE) == {"x": 200, "y": 0}


def test_没有兄弟时旁边的节点会把它挤开():
    # occupied 扫的是**除来源之外的所有节点**——来源右侧被占了就沿主轴挪，
    # 行程预算默认 1200。
    canvas = _canvas([_node("m", 0, 0), _node("z", 200, 0)])
    out = get_derived_node_position_from_canvas_multi(canvas, ["m"], MODE)
    assert out == {"x": 400, "y": 0}
    assert not rects_overlap(_at(out, {"width": 100, "height": 100}), _box(200, 0))


def test_把解撞关掉时落点原样给出():
    # `collision.enabled === false` 是**唯一**能关掉它的写法：
    # 关掉之后连 occupied 都不扫，落点就等于来源右侧那一格。
    canvas = _canvas([_node("m", 0, 0), _node("z", 200, 0)])
    out = get_derived_node_position_from_canvas_multi(
        canvas, ["m"], MODE, {"collision": {"enabled": False}}
    )
    assert out == {"x": 200, "y": 0}


def test_解撞的行程预算可以被选项收紧():
    canvas = _canvas([_node("m", 0, 0), _node("z", 200, 0)])
    out = get_derived_node_position_from_canvas_multi(
        canvas, ["m"], MODE, {"collision": {"maxShift": 50}}
    )
    assert out == {"x": 200, "y": 200}  # 往右要走 400，超预算 → 换副轴


def test_垂直堆叠时优先往下挪():
    canvas = _canvas([_node("m", 0, 0), _node("z", 200, 0)])
    out = get_derived_node_position_from_canvas_multi(
        canvas, ["m"], MODE, {"verticalStacking": True, "gap": 50}
    )
    assert out == {"x": 200, "y": 150}  # 0 + 100 + 50（siblingGap 走的是选项里的 gap）


def test_有兄弟时不扫占位_堆叠落点可以压着别人():
    # 判据是垂直堆叠，或一个兄弟都没有：有兄弟又不堆叠时
    # 连 collision 都不建，堆叠落点原样给出——"贴着同一批摆"优先于"不压别人"。
    canvas = _canvas(
        [_node("m", 0, 0), _node("p1", 200, 0), _node("z", 200, 200)],
        [_derivation("m", "p1")],
    )
    out = get_derived_node_position_from_canvas_multi(canvas, ["m"], MODE)
    assert out == {"x": 200, "y": 200}  # 正是 z 的位置，压着就压着


def test_派生目标当兄弟_堆在那一列最下面那个的下方():
    canvas = _canvas(
        [_node("m", 0, 0), _node("p1", 200, 0, width=100, height=100)],
        [_derivation("m", "p1")],
    )
    out = get_derived_node_position_from_canvas_multi(canvas, ["m"], MODE)
    assert out == {"x": 200, "y": 200}


def test_边没有_type_时按_derivation_算():
    # type 缺席时按推导边处理（`?? "derivation"` 的语义）。
    canvas = _canvas([_node("m", 0, 0), _node("p1", 200, 0)], [_derivation("m", "p1")])
    assert get_derived_node_position_from_canvas_multi(canvas, ["m"], MODE) == {"x": 200, "y": 200}


def test_别的类型的边不算兄弟():
    # 同样两个节点、同样一条边，只把 type 换掉——落点从"贴着 p1 堆"变回"躲开 p1"。
    canvas = _canvas(
        [_node("m", 0, 0), _node("p1", 200, 0)], [_derivation("m", "p1", "reference")]
    )
    assert get_derived_node_position_from_canvas_multi(canvas, ["m"], MODE) == {"x": 400, "y": 0}


def test_兄弟的尺寸走_footprint():
    # p1 自己是占位卡：它占的位置按 350×248 算，堆叠落点在它下面 248+100 处。
    p1 = _node("p1", 200, 0, width=100, height=100, type="placeholder", data={"status": "generating"})
    canvas = _canvas([_node("m", 0, 0), p1], [_derivation("m", "p1")])
    out = get_derived_node_position_from_canvas_multi(canvas, ["m"], MODE)
    assert out == {"x": 200, "y": 348}


def test_只看簇内来源出发的边():
    # 左边的来源伸出来的边不算数：参与判定的来源只有**最右那一簇**。
    canvas = _canvas(
        [
            _node("far", 0, 0),
            _node("m", 5000, 0),
            _node("p1", 200, 0),
        ],
        [_derivation("far", "p1")],
    )
    out = get_derived_node_position_from_canvas_multi(canvas, ["far", "m"], MODE)
    assert out == {"x": 5200, "y": 0}  # 贴着 m 的右侧，没把 p1 当兄弟


def test_多个来源时落点贴着它们的包围盒():
    canvas = _canvas([_node("m1", 0, 0), _node("m2", 200, 0)])
    assert get_derived_node_position_from_canvas_multi(canvas, ["m1", "m2"], MODE) == {
        "x": 400,
        "y": 0,
    }


def test_来源自己不会同时算成兄弟():
    canvas = _canvas([_node("m1", 0, 0), _node("m2", 200, 0)], [_derivation("m1", "m2")])
    out = get_derived_node_position_from_canvas_multi(canvas, ["m1", "m2"], MODE)
    assert out == {"x": 400, "y": 0}  # 两个都是来源 → 没有兄弟 → 贴着包围盒右侧


def test_新尺寸优先用调用方给的_不是来源的包围盒():
    # 碰撞检测的新尺寸取 `fallbackSourceSize`、缺省才用来源包围盒——它是
    # "要摆的那个新东西多大"，不是"来源多大"。用错这个，解撞会按错的形状判重叠。
    canvas = _canvas([_node("m", 0, 0), _node("z", 200, 250, width=100, height=50)])
    out = get_derived_node_position_from_canvas_multi(
        canvas, ["m"], MODE, {"fallbackSourceSize": {"width": 100, "height": 300}}
    )
    assert out == {"x": 400, "y": 0}  # 高 300 的新节点够得着 z，只能往右挪


def test_预算原点锚在来源上_不是锚在候选点上():
    # 行程预算的原点锚在来源包围盒的左上角——从**来源**量起，
    # 不是从候选点量起（从候选点量的话，每挪一次就又有了一整份新预算）。
    # z 又宽又正好压在候选点上：绕开它要让它的右边缘推到 1300，超出来源算起的 1200，
    # 于是只能换副轴（往下）。
    canvas = _canvas([_node("m", 0, 0), _node("z", 200, 0, width=1000, height=100)])
    assert get_derived_node_position_from_canvas_multi(canvas, ["m"], MODE) == {
        "x": 200,
        "y": 200,
    }


# ── 兜底入口：resolve_derived_or_free_position ───────────────────────


def test_来源有坐标时走派生落点():
    canvas = _canvas([_node("m", 0, 0)])
    assert resolve_derived_or_free_position(canvas, "m", MODE, {"width": 100, "height": 100}) == {
        "x": 200,
        "y": 0,
    }


def test_来源缺坐标时落回找空位():
    canvas = _canvas([_node("m"), _node("z", 0, 0)])
    out = resolve_derived_or_free_position(canvas, "m", MODE, {"width": 100, "height": 100})
    assert out == {"x": 200, "y": 0}
    assert not rects_overlap(_at(out, {"width": 100, "height": 100}), _box(0, 0))


def test_给一串来源时逐个看_解不出的跳过():
    canvas = _canvas([_node("no_position"), _node("m", 0, 0)])
    out = resolve_derived_or_free_position(
        canvas, ["no_position", "m"], MODE, {"width": 100, "height": 100}
    )
    assert out == {"x": 200, "y": 0}


def test_来源给_None_时直接找空位():
    canvas = _canvas([_node("z", 0, 0)])
    out = resolve_derived_or_free_position(canvas, None, MODE, {"width": 100, "height": 100})
    assert out == {"x": 200, "y": 0}


def test_单个来源是字符串时按一个_id_用_不按字符拆():
    # 来源不是列表时当成单元素表：传进来的是**一个** id 就当一个用。
    # 按字符拆的话这个来源永远解析不出来，会静默掉到"找空位"那一路——
    # 那里给的是 (5200, 5000)，与贴着来源的 (200, 0) 差很远。
    canvas = _canvas([_node("main", 0, 0), _node("z", 5000, 5000)])
    out = resolve_derived_or_free_position(canvas, "main", MODE, {"width": 100, "height": 100})
    assert out == {"x": 200, "y": 0}


def test_垂直堆叠这个选项会透传下去():
    canvas = _canvas([_node("m", 0, 0), _node("z", 200, 0)])
    out = resolve_derived_or_free_position(
        canvas, "m", MODE, {"width": 100, "height": 100}, {"verticalStacking": True}
    )
    assert out == {"x": 200, "y": 200}


def test_间距不跟着选项往下传():
    # 这一层只往下传 `fallbackSourceSize` 与 `verticalStacking`，
    # gap / collision 一概不传——所以间距永远是默认的 100。
    canvas = _canvas([_node("m", 0, 0), _node("z", 200, 0)])
    out = resolve_derived_or_free_position(
        canvas, "m", MODE, {"width": 100, "height": 100}, {"verticalStacking": True, "gap": 5000}
    )
    assert out == {"x": 200, "y": 200}


# ── 键名：`node.positions[mode]` 的键先 `ToString` ───────────────────
#
# 方括号里的东西先过 `ToPropertyKey`：缺 `mode` 读的是 `positions["undefined"]`、
# `null` 读的是 `positions["null"]`；布尔按 `"true"`、整值浮点按 `"1"`。
# 用 `positions.get(mode)` 的话，哨兵与 `None` **永远匹配不上任何字符串键**。


def test_缺_mode_的哨兵读得到_undefined_键():
    """★ 画布缺 `mode` 时读的是 `positions["undefined"]`——本实现必须一致。

    这一格**真的会发生**：`src/canvas/group_ops.py` 与 `src/canvas/nodes_group.py`
    传给落位器的 `mode` 就是 `_js_read_mode(canvas)` 的产物（缺键时是那个
    `undefined` 哨兵）。若用 `positions.get(<哨兵>)` 取键会永远回 `None`，于是
    "这一模式的坐标"被当成"没有这一模式的坐标"——落点从"贴着来源摆"变成"找空位"，
    而那是要写进画布文件的字节。
    """
    from canvas.group_ops import _UNDEFINED as GROUP_OPS_UNDEFINED

    node = {"id": "n", "type": "image", "positions": {"undefined": {"x": 1, "y": 2}}}
    rect = node_to_rect(node, GROUP_OPS_UNDEFINED)
    # 只比两个坐标：宽高走 `src/canvas/node_size.py` 的 `resolve_node_footprint`
    # （这张卡没记 size，于是是 `IMAGE_CARD_DEFAULT_SIZE`），与本条要钉的键名无关。
    assert rect is not None
    assert (rect["x"], rect["y"]) == (1, 2)


def test_null_与布尔与整值浮点各读各的键():
    """`null` → `"null"`、`True` → `"true"`、`1.0` → `"1"`：各按 `ToString` 规则映射。"""
    node = {
        "id": "n",
        "type": "image",
        "positions": {
            "null": {"x": 3, "y": 4},
            "true": {"x": 5, "y": 6},
            "1": {"x": 7, "y": 8},
        },
    }
    assert node_to_rect(node, None)["x"] == 3
    assert node_to_rect(node, True)["x"] == 5
    assert node_to_rect(node, 1.0)["x"] == 7


def test_哨兵与_none_不会互相顶替():
    """`null` 与 `undefined` 是**两个键**——不能都塌成 `None`。

    画布上只有一个 `"null"` 键时：`None` 读得到、哨兵读不到。
    """
    from canvas.group_ops import _UNDEFINED as GROUP_OPS_UNDEFINED

    node = {"id": "n", "type": "image", "positions": {"null": {"x": 1, "y": 2}}}
    assert node_to_rect(node, None) is not None
    assert node_to_rect(node, GROUP_OPS_UNDEFINED) is None


def test_两个哨兵类在这一格上同结果():
    """`src/canvas/group_ops.py` 与 `src/canvas/group_layout.py` 各有一个
    `undefined` 哨兵类，结论必须相同。

    `_js_property_key` 只 `is` 认得住同模块那一个，另一个落进 `str(key)` 那一支
    ——靠的是两个类的 `__repr__` 都写 `"undefined"`。这一条把那份依赖钉住：
    谁把哪个 `__repr__` 改了，或者换成一个不这么印的哨兵，这里当场红。
    """
    from canvas.group_layout import UNDEFINED as GROUP_LAYOUT_UNDEFINED
    from canvas.group_ops import _UNDEFINED as GROUP_OPS_UNDEFINED

    node = {"id": "n", "type": "image", "positions": {"undefined": {"x": 9, "y": 9}}}
    assert node_to_rect(node, GROUP_OPS_UNDEFINED) is not None
    assert node_to_rect(node, GROUP_LAYOUT_UNDEFINED) is not None
