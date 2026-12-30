"""落位：往画布上摆一个新节点时，它的位置怎么算。

几何引擎分五层，最下面一层是无源时的网格兜底：

| 层 | 做什么 |
|---|---|
| `compute_derived_node_position` | 有源节点时：贴着源的右侧摆，撞了就沿主轴挪、超预算换轴（**两轮**） |
| `local_derived_peers` | 不是拿全画布的兄弟来算——先按连通性挑出"同一批"，再在 `MAX_STACK_PER_COLUMN` 行带内做 BFS |
| `rightmost_peer_column` | 那一批里按 x 分列（容差 10），取最右一列 |
| 同列堆叠 / 超限换列 | 列满 `MAX_STACK_PER_COLUMN` 就另起一列（`right_edge + layer_gap`） |
| `find_free_position_for_rects` | 无源时：按行找空位，撞了往右挪、超行宽换行，再处理垂直净空 |

无源兜底的默认参数：`gap=100`、每行 8 列、50 次尝试（见 `DEFAULTS`）。

**判据逐条实现，包括那些看起来可以"顺手简化"的地方**——它们各自对应一种真实的摆法。

尺寸解析**不在本模块**：见 `src/canvas/node_size.py` 的 `resolve_node_footprint`——
它要节点尺寸表与占位符按比例算高那一整套，比几何引擎还大。
"""

from typing import Any, Mapping, Sequence

# ── 间距常量 ──────────────────────────────────────────────────────
# 三个名字取值相同（都是 100），但**用途不同**——合并成一个
# 会让"以后只想调层间距"没法调。
DEFAULT_WORKFLOW_NODE_SPACING = 100
DEFAULT_PLACEMENT_GAP = DEFAULT_WORKFLOW_NODE_SPACING
DEFAULT_WORKFLOW_LAYER_SPACING = 100
# 挑"同一批兄弟"时用的下限：实际取 `max(sibling_gap, SIBLING_SPACING_FLOOR)`。
SIBLING_SPACING_FLOOR = 100

# 按行找空位那一路的默认值。
DEFAULTS: Mapping[str, int] = {
    "gap": DEFAULT_PLACEMENT_GAP,
    "rowTolerance": 10,
    "collisionMargin": 5,
    "maxCols": 8,
    "maxShiftAttempts": 50,
}

# 一列最多堆几个，超了就另起一列。
MAX_STACK_PER_COLUMN = 5
# 判断"两个节点是不是同一列"的 x 容差。
COLUMN_X_TOLERANCE = 10
# 派生落位解撞时，允许离开预算原点多远。
DEFAULT_MAX_DERIVED_COLLISION_SHIFT = 1200

Rect = Mapping[str, float]


def _rect(x: float, y: float, width: float, height: float) -> dict[str, float]:
    return {"x": x, "y": y, "width": width, "height": height}


def js_num(value: Any) -> float:
    """取一个可参与算术的操作数：**缺席的位置值一进算术就是 `NaN`**。

    Why 要有这一层：矩形的位置值可以**不是数**。换算出口是
    `{x: pos.x, y: pos.y, ...}`，而 `positions[mode]` 里 `x` / `y` 可以缺席——
    缺席即 `None`。`None + 350` 在 Python 里直接抛 `TypeError`，会把整条换算打断；
    本模块的契约是**照样算完、算出 NaN**，让 NaN 与任何值比较都为假。

    Why `NaN` 而不是"当 0"：缺席折成 0 会让一张没有位置值的卡**占住 (0,0)**，
    于是落点被它挡开——按本模块的口径不该挡（NaN 与谁都不相交）。

    用法：**只裹操作数**。承载"没碰过算术的 `undefined`"的那些变量本身要保持 `None`
    ——钉住过：只有空 `positions` 网格的输入，落点里 x 原样带出 `undefined`、
    y 被算成 NaN。折进去就分不出两者了。
    """
    return float("nan") if value is None else value


def js_box(rect: Rect) -> dict[str, float]:
    """一个矩形进几何判据前的折算：四个字段都过 `js_num`。

    Why 只给判据用、**不回写原矩形**：判据（`rects_overlap` /
    `vertical_clearance_violation`）读的是数；落点要原样带出 `undefined`。
    这也是为什么 `find_free_position_for_rects` 收进来时不统一折算 `occupied`
    ——折了就再也复现不出那一格 `{x: undefined, y: NaN}`。
    """
    return {
        "x": js_num(rect["x"]),
        "y": js_num(rect["y"]),
        "width": js_num(rect["width"]),
        "height": js_num(rect["height"]),
    }


def rects_overlap(a: Rect, b: Rect, margin: float = 0) -> bool:
    """两个矩形（带外扩）是否相交。

    Why 用严格不等号：边贴边**不算**相交——`gap` 就是拿来留缝的，
    把贴边判成相交会让每个间距都白留一份。
    """
    return (
        a["x"] < b["x"] + b["width"] + margin
        and a["x"] + a["width"] + margin > b["x"]
        and a["y"] < b["y"] + b["height"] + margin
        and a["y"] + a["height"] + margin > b["y"]
    )


def vertical_clearance_violation(rect: Rect, above: Rect, gap: float, margin: float) -> bool:
    """`above` 在 `rect` 头顶、水平有重叠、且两者竖直间距**不够** `gap`。

    三种情况都不算违规，各对应一种真实的摆法：
    - 水平不重叠（x 上错开了）→ 与它竖直上没关系
    - `above` 的底边**在 `rect` 的顶边之下**（它不在上面）→ 同上
    - 间距 ≥ gap → 本来就够
    """
    horizontal_overlap = (
        rect["x"] < above["x"] + above["width"] + margin
        and rect["x"] + rect["width"] + margin > above["x"]
    )
    if not horizontal_overlap:
        return False
    above_bottom = above["y"] + above["height"]
    if above_bottom > rect["y"]:
        return False
    return rect["y"] - above_bottom < gap


def group_rects_by_rows(rects: Sequence[Rect], tolerance: float) -> list[dict[str, Any]]:
    """按 y 分行（容差内算同一行），每行内部按 x 排。

    Why 行内要排序：`row_first_candidate` 拿的是"每行最右那个"，顺序不定就拿错。
    Why 行本身不排序而是**保持首次出现的顺序**：输入只按 y 排了一次，
    行是按 y 依次新建的，所以 `rows[0]` 是最上面那行、`rows[-1]` 是最下面那行。
    """
    if not rects:
        return []
    # Why 排序与比距都过 `js_num`：排序用 `a.y - b.y`、行匹配用
    # `abs(row.y - rect.y)`——位置值缺席时两式都得 NaN，于是"谁也排不到谁前面"
    # （稳定序）与"这一行不算匹配"。Python 拿 None 进这两处会当场抛，
    # 而 `js_num(None)` 是 NaN：`nan < 5` 与 `5 < nan` 都是假，
    # 排序结果与 JS 的"NaN 比较记 0"同形。
    sorted_rects = sorted(rects, key=lambda rect: js_num(rect["y"]))
    rows: list[dict[str, Any]] = []
    for rect in sorted_rects:
        match = next(
            (
                row
                for row in rows
                if abs(js_num(row["y"]) - js_num(rect["y"])) <= tolerance
            ),
            None,
        )
        if match is not None:
            match["rects"].append(rect)
            match["maxHeight"] = max(match["maxHeight"], rect["height"])
        else:
            rows.append({"y": rect["y"], "rects": [rect], "maxHeight": rect["height"]})
    for row in rows:
        row["rects"].sort(key=lambda rect: js_num(rect["x"]))
    return rows


def row_first_candidate(
    occupied: Sequence[Rect], new_size: Mapping[str, float], gap: float, max_cols: int, row_tolerance: float
) -> dict[str, Any]:
    """先试"追加到最下面那一行的右边"，放不下就换行。

    Why 行宽上限是**按新节点宽度**算的：`reference_width * max_cols` 再加
    `max_cols - 1` 份间距——它要回答的是"这一行还能不能再塞一个**这么大**的"，
    不是"这一行已经多宽了"。
    """
    reference_width = new_size["width"]
    max_row_width = reference_width * max_cols + gap * (max_cols - 1)
    if not occupied:
        return {"position": {"x": 0, "y": 0}, "rowStartX": 0, "maxRowWidth": max_row_width}

    rows = group_rects_by_rows(occupied, row_tolerance)
    last_row = rows[-1]
    first_row = rows[0]
    # `rowStartX` 与 `y` 取的是行对象上的原值（都是直取）——位置值缺席时
    # 它们出网就是 `undefined`，所以这两个变量不过 `js_num`；
    # 被算过的那几处才过。
    row_start_x = first_row["rects"][0]["x"]
    last_rect = last_row["rects"][-1]
    append_x = js_num(last_rect["x"]) + js_num(last_rect["width"]) + gap
    append_right_edge_from_start = append_x + reference_width - js_num(row_start_x)
    if len(last_row["rects"]) < max_cols and append_right_edge_from_start <= max_row_width:
        return {
            "position": {"x": append_x, "y": last_row["y"]},
            "rowStartX": row_start_x,
            "maxRowWidth": max_row_width,
        }
    return {
        "position": {
            "x": row_start_x,
            "y": js_num(last_row["y"]) + js_num(last_row["maxHeight"]) + gap,
        },
        "rowStartX": row_start_x,
        "maxRowWidth": max_row_width,
    }


def find_free_position_for_rects(
    occupied: Sequence[Rect], new_size: Mapping[str, float], options: Mapping[str, Any] | None = None
) -> dict[str, float]:
    """在空位网格里找一个放得下 `new_size` 的位置。

    主循环两件事，**顺序不能换**：

    1. 撞上了 → 往右挪一个位；右移会超出本行宽度就**换行**（回到行首、落到挡路者下方）；
    2. 没撞 → 再看**垂直净空**：头顶有节点且挨得太近，就落到"最下面那个挡路的"下面。

    第 2 步不能省：水平不重叠的两行若挨得太近，视觉上仍然是一坨。
    """
    opts = options or {}
    gap = opts.get("gap", DEFAULTS["gap"])
    row_tolerance = opts.get("rowTolerance", DEFAULTS["rowTolerance"])
    collision_margin = opts.get("collisionMargin", DEFAULTS["collisionMargin"])
    max_cols = opts.get("maxCols", DEFAULTS["maxCols"])
    max_shift_attempts = opts.get("maxShiftAttempts", DEFAULTS["maxShiftAttempts"])

    first = row_first_candidate(occupied, new_size, gap, max_cols, row_tolerance)
    rect = _rect(first["position"]["x"], first["position"]["y"], new_size["width"], new_size["height"])
    row_start_x = first["rowStartX"]
    max_row_width = first["maxRowWidth"]

    for _ in range(max_shift_attempts):
        # 判据收的是折算过的盒子（`js_box`）：位置值缺席时读到的是 `undefined`，
        # 它一进 `rects_overlap` / `vertical_clearance_violation` 的减法与比较就成 NaN，
        # 于是那两处一律判"不相交"。`rect` 本身不折算——它带着要出网的 `undefined`。
        blocker = next(
            (occ for occ in occupied if rects_overlap(js_box(rect), js_box(occ), collision_margin)),
            None,
        )
        if blocker is not None:
            next_x = js_num(blocker["x"]) + js_num(blocker["width"]) + gap
            if next_x - js_num(row_start_x) + js_num(rect["width"]) <= max_row_width:
                rect["x"] = next_x
                continue
            rect["x"] = row_start_x
            rect["y"] = js_num(blocker["y"]) + js_num(blocker["height"]) + gap
            continue

        cramper: Rect | None = None
        for occ in occupied:
            if not vertical_clearance_violation(js_box(rect), js_box(occ), gap, collision_margin):
                continue
            if cramper is None or js_num(occ["y"]) + js_num(occ["height"]) > js_num(
                cramper["y"]
            ) + js_num(cramper["height"]):
                cramper = occ
        if cramper is None:
            break
        rect["y"] = js_num(cramper["y"]) + js_num(cramper["height"]) + gap

    return {"x": rect["x"], "y": rect["y"]}


def find_free_position_from_anchor(
    anchor: Mapping[str, float],
    size: Mapping[str, float],
    occupied: Sequence[Rect],
    options: Mapping[str, Any] | None = None,
) -> dict[str, float]:
    """从锚点出发找空位：沿 `shift_axis` 挪，超预算就换另一轴，两轴都超就**放弃**。

    Why "放弃"要回锚点原位置而不是抛：这是落位的**兜底**——它给不出更好的位置时，
    把节点放在锚点上（可能压着别人）也好过让一次操作整体失败。
    """
    opts = options or {}
    gap = opts.get("gap", DEFAULT_PLACEMENT_GAP)
    max_iterations = opts.get("maxIterations", 200)
    shift_axis = opts.get("shiftAxis", "x")
    max_shift = opts.get("maxShift", float("inf"))

    candidate = _rect(anchor["x"], anchor["y"], size["width"], size["height"])
    for _ in range(max_iterations):
        blocker = next((occ for occ in occupied if rects_overlap(candidate, occ)), None)
        if blocker is None:
            break
        if shift_axis == "x":
            next_x = blocker["x"] + blocker["width"] + gap
            if next_x - anchor["x"] <= max_shift:
                candidate["x"] = next_x
                continue
            next_y = blocker["y"] + blocker["height"] + gap
            if next_y - anchor["y"] > max_shift:
                return {"x": anchor["x"], "y": anchor["y"]}
            candidate["x"] = anchor["x"]
            candidate["y"] = next_y
        else:
            next_y = blocker["y"] + blocker["height"] + gap
            if next_y - anchor["y"] <= max_shift:
                candidate["y"] = next_y
                continue
            next_x = blocker["x"] + blocker["width"] + gap
            if next_x - anchor["x"] > max_shift:
                return {"x": anchor["x"], "y": anchor["y"]}
            candidate["y"] = anchor["y"]
            candidate["x"] = next_x
    return {"x": candidate["x"], "y": candidate["y"]}


def resolve_derived_collision(
    candidate: Mapping[str, float],
    fallback_size: Mapping[str, float],
    sibling_gap: float,
    layer_gap: float,
    collision: Mapping[str, Any],
) -> dict[str, float]:
    """派生的落点撞上了别人：沿主轴挪，超预算换轴；两轮。

    **两轮的结构是有意的**：

    - 首轮有**预算**（`maxCollisionShift`，相对 `budgetOrigin`）——挪太远就不像"挨着源"了；
    - 第二轮没有预算，只有 `len(occupied) + 1` 次机会，沿副轴挤——首轮被预算
      挡住时，至少给一个"实在不行也能放"的结果。

    只做首轮的话，一个被预算挡住的落点会**原样返回**（压在别人身上）。
    """
    occupied = collision.get("occupied")
    if not occupied:
        return {"x": candidate["x"], "y": candidate["y"]}

    width = (collision.get("newSize") or fallback_size)["width"]
    height = (collision.get("newSize") or fallback_size)["height"]
    margin = collision.get("collisionMargin", 0)
    max_shift = collision.get("maxCollisionShift", DEFAULT_MAX_DERIVED_COLLISION_SHIFT)
    max_attempts = collision.get("maxCollisionAttempts", max(100, len(occupied) + 1))
    prefer_axis = collision.get("preferAxis", "x")

    origin_x = candidate["x"]
    origin_y = candidate["y"]
    budget_origin = collision.get("budgetOrigin") or {}
    budget_x = budget_origin.get("x", origin_x)
    budget_y = budget_origin.get("y", origin_y)

    rect = _rect(origin_x, origin_y, width, height)
    for _ in range(max_attempts):
        blocker = next((o for o in occupied if rects_overlap(rect, o, margin)), None)
        if blocker is None:
            return {"x": rect["x"], "y": rect["y"]}
        if prefer_axis == "y":
            next_y = blocker["y"] + blocker["height"] + sibling_gap
            if next_y - budget_y <= max_shift:
                rect["y"] = next_y
                continue
            rect["y"] = origin_y
            rect["x"] = blocker["x"] + blocker["width"] + layer_gap
            continue
        next_x = blocker["x"] + blocker["width"] + layer_gap
        if next_x - budget_x <= max_shift:
            rect["x"] = next_x
            continue
        rect["x"] = origin_x
        rect["y"] = blocker["y"] + blocker["height"] + sibling_gap

    rect["x"] = origin_x
    rect["y"] = origin_y
    for _ in range(len(occupied) + 1):
        blocker = next((item for item in occupied if rects_overlap(rect, item, margin)), None)
        if blocker is None:
            return {"x": rect["x"], "y": rect["y"]}
        if prefer_axis == "y":
            rect["x"] = blocker["x"] + blocker["width"] + layer_gap
        else:
            rect["y"] = blocker["y"] + blocker["height"] + sibling_gap
    return {"x": rect["x"], "y": rect["y"]}


def rightmost_peer_column(peers: Sequence[Rect]) -> list[Rect]:
    """把兄弟按 x 分列（容差 10），回最右那一列。

    Why 用容差而不是精确相等：手摆过的节点 x 常有几像素的差，精确比会把同一列
    拆成好几列，于是"最右一列"变成"最右那个孤零零的节点"。
    """
    columns: list[dict[str, Any]] = []
    for peer in peers:
        match = next(
            (col for col in columns if abs(col["x"] - peer["x"]) <= COLUMN_X_TOLERANCE), None
        )
        if match is not None:
            match["peers"].append(peer)
        else:
            columns.append({"x": peer["x"], "peers": [peer]})
    return max(columns, key=lambda col: col["x"])["peers"]


def locality_rects_are_connected(a: Rect, b: Rect, max_gap: float) -> bool:
    """两个矩形在 x、y 两个方向上的**空隙**都不超过 `max_gap` 就算连得上。

    Why 是"空隙"而不是"中心距离"：挨着摆的一排节点中心距可能很远（节点很宽），
    但空隙是 0——它们显然是一批的。
    """
    return _horizontal_gap(a, b) <= max_gap and _vertical_gap(a, b) <= max_gap


def locality_rect_gap_squared(a: Rect, b: Rect) -> float:
    """空隙的平方和，用来挑"最近的那个"。

    Why 不开方：比较大小不需要真实距离，开方只是多一次浮点运算。
    """
    return _horizontal_gap(a, b) ** 2 + _vertical_gap(a, b) ** 2


def _horizontal_gap(a: Rect, b: Rect) -> float:
    return max(0.0, a["x"] - (b["x"] + b["width"]), b["x"] - (a["x"] + a["width"]))


def _vertical_gap(a: Rect, b: Rect) -> float:
    return max(0.0, a["y"] - (b["y"] + b["height"]), b["y"] - (a["y"] + a["height"]))


def local_derived_peers(
    source: Rect, peers: Sequence[Rect], sibling_gap: float, layer_gap: float, new_size: Mapping[str, float]
) -> list[Rect]:
    """从兄弟里挑出"和源挨得近的那一批"。

    三步，每步都有理由：

    1. **选种子**：在"源右侧锚点"的连通范围内挑**最近**的那个兄弟。用它而不是
       直接用源，是因为源旁边可能压根没有兄弟——那种情况下这一整块应当返回空。
    2. **定行带**：以种子所在行为中心，往上下各 `MAX_STACK_PER_COLUMN` 行。
       超出这个带的不算同一批（画布另一头的节点不该影响这里的落点）。
    3. **BFS 连通**：从锚点出发，谁和**已在批里的某个**连得上就收进来，直到收不动。
       **倒序遍历**（`index -= 1`）——正序会让"刚收进来的那个"在同一次循环里
       又被当成锚点，一批的形状取决于数组顺序。
    """
    if not peers:
        return list(peers)
    anchor = _rect(
        source["x"] + source["width"] + layer_gap,
        source["y"],
        new_size["width"],
        new_size["height"],
    )
    remaining = [
        {"peer": peer, "rect": _rect(peer["x"], peer["y"], peer.get("width", new_size["width"]), peer["height"])}
        for peer in peers
    ]
    connected = [
        item
        for item in remaining
        if locality_rects_are_connected(anchor, item["rect"], DEFAULT_MAX_DERIVED_COLLISION_SHIFT)
    ]
    if not connected:
        return []
    seed = min(connected, key=lambda item: locality_rect_gap_squared(anchor, item["rect"]))

    locality_gap = max(sibling_gap, SIBLING_SPACING_FLOOR)
    row_stride = max(source["height"], new_size["height"], seed["rect"]["height"]) + locality_gap
    min_local_y = seed["rect"]["y"] - locality_gap
    max_local_y = seed["rect"]["y"] + (MAX_STACK_PER_COLUMN - 1) * row_stride
    band = [item for item in remaining if min_local_y <= item["rect"]["y"] <= max_local_y]

    anchors = [anchor]
    local: list[Rect] = []
    found_connected_peer = True
    while found_connected_peer:
        found_connected_peer = False
        for index in range(len(band) - 1, -1, -1):
            candidate = band[index]
            if not any(
                locality_rects_are_connected(item, candidate["rect"], DEFAULT_MAX_DERIVED_COLLISION_SHIFT)
                for item in anchors
            ):
                continue
            local.append(candidate["peer"])
            anchors.append(candidate["rect"])
            band.pop(index)
            found_connected_peer = True
    return local


def compute_derived_node_position(
    source: Rect,
    peers: Sequence[Rect],
    *,
    sibling_gap: float = DEFAULT_WORKFLOW_NODE_SPACING,
    layer_gap: float = DEFAULT_WORKFLOW_LAYER_SPACING,
    collision: Mapping[str, Any] | None = None,
    probe_on_stack: bool = False,
) -> dict[str, float]:
    """有源节点时，派生出来的新节点摆在哪。

    三种情形：

    1. **旁边一个兄弟都没有** → 摆到源右侧一层间距处（`source.x + width + layer_gap`）。
    2. **最右那一列还没堆满** → 堆在**那一列最下面那个**的下方。
    3. **堆满了**（`>= MAX_STACK_PER_COLUMN`）→ 另起一列：x 取那一列的最右边缘 + 一层间距，
       y 回到**那一列最上面那个**——新的一列从顶上开始长。

    `probe_on_stack` 控制"堆叠出来的落点要不要也解一次撞"。**它在无兄弟那条路上不生效**
    （那条路只要给了 `collision` 就解）——两者判据不同，不要合并成一条路。
    """
    fallback_size = {"width": source["width"], "height": source["height"]}
    new_size = (collision or {}).get("newSize") or fallback_size
    local_peers = local_derived_peers(source, peers, sibling_gap, layer_gap, new_size)
    if not local_peers:
        candidate = {"x": source["x"] + source["width"] + layer_gap, "y": source["y"]}
        if collision is None:
            return candidate
        return resolve_derived_collision(candidate, fallback_size, sibling_gap, layer_gap, collision)

    column = rightmost_peer_column(local_peers)
    fallback_peer_width = new_size["width"]
    if len(column) >= MAX_STACK_PER_COLUMN:
        right_edge = max(
            peer["x"] + peer.get("width", fallback_peer_width) for peer in column
        )
        top_y = min(peer["y"] for peer in column)
        stack_candidate = {"x": right_edge + layer_gap, "y": top_y}
    else:
        bottom_most = max(column, key=lambda peer: peer["y"] + peer["height"])
        stack_candidate = {
            "x": bottom_most["x"],
            "y": bottom_most["y"] + bottom_most["height"] + sibling_gap,
        }
    if probe_on_stack and collision is not None:
        return resolve_derived_collision(
            stack_candidate, fallback_size, sibling_gap, layer_gap, collision
        )
    return stack_candidate
