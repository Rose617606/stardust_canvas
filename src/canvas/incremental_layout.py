"""画布级落位：有源就贴着源摆，源给不出位置就按行找空位。

它是子图拆分（`split_sub_images`）的兜底：主图没有当前模式的位置时，
落点交给这里算。

与 `placement.py` 的分工：那边是**纯几何**（给一堆矩形，算一个位置），这边负责
"从画布上把矩形捞出来"——节点表、父链、源簇、推导边都归这儿。

三处容易写错的地方：

1. **尺寸读两套字段**。源（被贴着摆的那些）走 `sizes[mode] ?? size ?? 调用方兜底`
   ——**节点自己记的字段**；兄弟（peers，挂在源下面的那些）走
   `resolve_node_footprint`——类型与状态参与。混成一个，占位卡的位置就错。
2. **collision 只在两种情况下才建**：垂直堆叠、或**一个兄弟都没有**。
   有兄弟又不堆叠时它连 `occupied` 都不扫——于是落点可以压着别人。这不是漏写，
   而是刻意的取舍："贴着同一批摆"优先于"不压别人"。
3. **`resolve_derived_or_free_position` 只往下传两个选项**：
   `fallbackSourceSize` 与 `verticalStacking`。`gap` 与 `collision` 一概不传，
   所以这一路的间距永远是默认的 100。

⚠️ **键名**：本模块与 `placement.py` 统一用 `width` / `height` 装矩形，
不用 `w` / `h`，跨界处也不做键名换算。
"""

from typing import Any, Mapping, Sequence

from .constants import DERIVATION_EDGE_TYPE
# `_js_property_key`：`obj[key]` 里的键先 `ToString`（见 `_mode_position` 的 docstring）。
# 借 `group_layout` 那一份——`group_ops` 那份与本模块成环（它 import 本模块）。
from .group_layout import _js_property_key
from .models import CanvasFile, CanvasNode
from .node_size import TEXT_CARD_DEFAULT_SIZE, resolve_node_footprint
from .placement import (
    DEFAULT_MAX_DERIVED_COLLISION_SHIFT,
    compute_derived_node_position,
    find_free_position_for_rects,
    js_num,
    locality_rects_are_connected,
)

Rect = Mapping[str, float]
# 源矩形：矩形 + 它的节点 id（`{id, x, y, width, height}`）。
SourceBox = Mapping[str, Any]


def _mode_position(node: CanvasNode, mode: Any) -> Mapping[str, float] | None:
    """`node.positions?.[mode]`：不是对象或没有这一模式时回 None。

    空的 `{}` 会**原样回出去**——它在这条链上是"有这一模式的位置，只是 x/y 缺席"，
    不是"缺席"：JS 里 `{}` 是**真值**，`if (!pos) return null` 这类判空拦不住它。
    调用方一律判 `is None`，不要写 `if not pos`——
    那会把 `{}` 判成假，落点就从"未定义的位置"变成"这张卡不存在"。

    ## 键名走 `_js_property_key`

    JS 的 `node.positions[mode]`——**方括号里的东西先 `ToString`**
    （ECMA-262 的 `ToPropertyKey`），所以缺 `mode` 时读的是 `positions["undefined"]`、
    `null` 读的是 `positions["null"]`。若直接写 `positions.get(mode)`：
    **哨兵与 `None` 永远匹配不上任何字符串键**，于是"画布缺 `mode` 且画布上真有一个
    `"undefined"` 键"这一格上——**JS 读得到，Python 的 `.get` 读不到**。

    这不是纸上的分岔：`group_ops` / `nodes_group` 传进来的 `mode` 正是
    `_js_read_mode(canvas)` 的产物（缺键时是那个 `undefined` 哨兵），
    而落点是要**写进画布文件的字节**的。

    JS 的属性键语义举例：

    ```
    const node = {positions: {"undefined": {x:1,y:2}, "null": {x:3,y:4}}};
    let mode;                      node.positions[mode]      -> {"x":1,"y":2}
                                   node.positions[null]      -> {"x":3,"y":4}
                                   node.positions["freeform"]-> undefined
    ({positions:{true:5}}).positions[true]    -> 5      （布尔按 "true"）
    ({positions:{1:5}}).positions[1.0]        -> 5      （1.0 按 "1"）
    ```

    **哨兵那一格**：本仓库有两个 `undefined` 哨兵类（`group_ops._JsUndefined` 与
    `group_layout._JsUndefined`），`_js_property_key` 只 `is` 认得住自己那一个；
    另一个落进 `str(key)` 那一支，而两个类的 `__repr__` 都写的是 `"undefined"`
    ——**结果一致**。这一条有测试钉着（`test_incremental_layout.py` 里拿
    `group_ops._UNDEFINED` 直接喂进来那一格），改 `__repr__` 会红。

    Why 用 `group_layout` 那一份而不是 `group_ops` 的：后者 import 本模块
    （`from .incremental_layout import find_free_position`），反向 import 成环。
    `group_layout` 那份与本模块没有环（它只 import `node_size` / `placement` /
    `prune`），而且它就是 `group_ops` 那一份的**同形兄弟**——两条判定条件相同。
    """
    positions = node.get("positions")
    if not isinstance(positions, Mapping):
        return None
    position = positions.get(_js_property_key(mode))
    return position if isinstance(position, Mapping) else None


def node_to_rect(node: CanvasNode, mode: str) -> dict[str, Any] | None:
    """节点在当前模式下占的那个矩形；没有这一模式的位置就回 None。

    Why 判据是 `is None` 而不是 `if not position`：`positions[mode]` 是 `{}` 时
    JS **继续往下走**（`if (!pos)` 拦不住 `{}`），随后 `pos.x` / `pos.y`
    读到 `undefined`。这两条是不同行为：`find_free_position` 里前者把这张卡当成
    **占着一个 (undefined, undefined) 的盒子**（于是落点算出 NaN），后者当它不存在
    （于是落点回到 (0,0)）。

    Why 读位置用 `.get`：`positions[mode]` 可以只带一个轴（`{x: 10}`），JS 里另一轴是
    `undefined`；Python 直接下标会当场 `KeyError`。出口里的 `None` 就是那个
    `undefined`（出网即 `null`），几何引擎那边由 `placement.js_num` 折成 NaN。

    Why 位置读的是**自己的**那一份（以父为参照）而不是 `resolve_absolute_position`：
    唯一的调用方 `find_free_position` 已经把有 `parentId` 的节点筛掉了，
    进来的都是自由节点——对它们来说"自己的"与"画布级的"是同一个数。换用累加那一路
    在今天的结果一样，但它会把"进来的节点一定没有父"这条假设藏进函数内部；
    改天有人拿它去取子节点的矩形，就会静默拿到错的值。

    Why 尺寸走 `resolve_node_footprint` 而不是 `node.size`：空视频卡与占位卡的形状
    由类型与状态定，节点自己记的 `size` 对它们不算数（见 `node_size.py`）。
    """
    position = _mode_position(node, mode)
    if position is None:
        return None
    footprint = resolve_node_footprint(node, mode)
    return {
        "x": position.get("x"),
        "y": position.get("y"),
        "width": footprint["width"],
        "height": footprint["height"],
    }


def find_free_position(
    existing_nodes: Sequence[CanvasNode],
    mode: str,
    new_size: Mapping[str, float] = TEXT_CARD_DEFAULT_SIZE,
    options: Mapping[str, Any] | None = None,
) -> dict[str, float]:
    """在画布上找一个放得下 `new_size` 的空位。

    只有**自由节点**（没有 `parentId`）算占位：子节点的位置是相对父的，
    拿它去和画布级位置比，等于把一批假碰撞喂给几何引擎。

    Why 默认尺寸就是文本卡那张常量表：默认参数值取 `TEXT_CARD_DEFAULT_SIZE`。
    它是**可变默认参数**，而本模块只读它（既不写也不拷贝），
    Python 那个"可变默认值被改坏"的老坑在这里不成立。
    """
    occupied: list[Rect] = []
    for node in existing_nodes:
        # 有 `parentId`（非空字符串）就跳过：与 JS 真值判断同结果。
        if node.get("parentId"):
            continue
        rect = node_to_rect(node, mode)
        if rect is not None:
            occupied.append(rect)
    return find_free_position_for_rects(occupied, new_size, options)


def resolve_absolute_position(
    canvas: CanvasFile, node: CanvasNode, mode: str
) -> dict[str, float] | None:
    """把节点在某个模式下的位置换算成**画布级位置**。

    沿 `parentId` 一路往上加，四处停下：

    - 自己没有这一模式的位置 → 回 None（"不知道它在哪"，不是"在原点"）；
    - 父不在画布上、或父没有这一模式的位置 → **停在已经加出来的那个位置上**，
      不替缺失的父编一个原点；
    - 撞回走过的节点 → 停。`visited` 里先放了节点自己，所以 A→B→A
      只走一跳。没有这道环闸，一份坏掉的画布会让这里转不出来。

    **两处 `{}` 判据**：自己的位置与父的位置这两处判空都是 JS 真值判，而 `{}` 在 JS
    里是**真值**——`positions[mode] = {}` 会一路走到 `own.x`（得到 `undefined`）。
    所以这两处一律 `is None`，出口的 `None` 就是那个 `undefined`。
    累加走 `js_num`：`undefined + 5` 在 JS 里是 `NaN`，不是"这场操作失败"。
    """
    own = _mode_position(node, mode)
    if own is None:
        return None
    x = own.get("x")
    y = own.get("y")
    parent_id = node.get("parentId")
    visited = {node.get("id")}
    # `parentId &&`：空串也算"没有父"；`isinstance` 是为了让坏形状（数组/对象）
    # 走"没有父"这条路，而不是在 `in` 上抛（JS 的 Set 收什么都行）。
    while isinstance(parent_id, str) and parent_id and parent_id not in visited:
        visited.add(parent_id)
        parent = next(
            (item for item in canvas["nodes"] if item.get("id") == parent_id), None
        )
        parent_position = (
            _mode_position(parent, mode) if parent is not None else None
        )
        if parent is None or parent_position is None:
            break
        x = js_num(x) + js_num(parent_position.get("x"))
        y = js_num(y) + js_num(parent_position.get("y"))
        parent_id = parent.get("parentId")
    return {"x": x, "y": y}


def source_boxes_are_local(a: Rect, b: Rect) -> bool:
    """两个源矩形在 x、y 两个方向的空隙都不超过阈值就算挨得近。

    判定条件与 `placement.py` 的 `locality_rects_are_connected` 相同
    （阈值见 `DEFAULT_MAX_DERIVED_COLLISION_SHIFT`）。这里直接复用那一份带参数的
    实现，不再另写一份私有副本。
    """
    return locality_rects_are_connected(a, b, DEFAULT_MAX_DERIVED_COLLISION_SHIFT)


def _cluster_right(cluster: Sequence[SourceBox]) -> float:
    return max(box["x"] + box["width"] for box in cluster)


def _cluster_bottom(cluster: Sequence[SourceBox]) -> float:
    return max(box["y"] + box["height"] for box in cluster)


def rightmost_local_source_cluster(sources: Sequence[SourceBox]) -> Sequence[SourceBox]:
    """把源按"挨得近"分簇，回**最右那一簇**。

    分簇的遍历顺序有讲究：种子从 `remaining` **末尾**取（`pop`），扩展时又
    **倒着**扫——所以一簇的成员是"从后往前"收进来的。这个顺序不影响落点
    （簇只用来取包围盒、建集合），但不能顺手把它排成输入顺序：那会改变哪些成员
    被收进同一簇。

    比较分两轮：右边缘大的赢；右边缘打平比**下边缘**；两样都打平留先到的那簇
    （严格大于才替换）。

    Why 只取最右那一簇、不是把所有源并成一个包围盒：画布另一头的老源会把包围盒
    撑到横跨整个画布，"贴着源摆"就变成"摆在半空"。
    """
    if len(sources) <= 1:
        return sources
    remaining = list(sources)
    components: list[list[SourceBox]] = []
    while remaining:
        component = [remaining.pop()]
        index = 0
        while index < len(component):
            anchor = component[index]
            candidate_index = len(remaining) - 1
            while candidate_index >= 0:
                if source_boxes_are_local(anchor, remaining[candidate_index]):
                    component.append(remaining[candidate_index])
                    remaining.pop(candidate_index)
                candidate_index -= 1
            index += 1
        components.append(component)

    rightmost = components[0]
    for component in components[1:]:
        if _cluster_right(component) != _cluster_right(rightmost):
            if _cluster_right(component) > _cluster_right(rightmost):
                rightmost = component
            continue
        if _cluster_bottom(component) > _cluster_bottom(rightmost):
            rightmost = component
    return rightmost


def _resolve_source_size(
    node: CanvasNode, mode: str, fallback: Mapping[str, float] | None
) -> Mapping[str, float] | None:
    """源节点的尺寸：`sizes[mode]` → `size` → 调用方给的兜底。

    三级之间是 `??`（只管 null / undefined），**不做真值判断**。

    Why 不在这里落 `resolve_node_footprint`：兄弟那一侧才用它。
    源这一侧读的是节点自己记的尺寸；两边混用，占位卡与空视频卡的位置都会算错。

    Why 形状不对的候选当作"没有尺寸"往下一级落：不检查形状会拿着坏形状往下算，
    得到一个 NaN 位置写进 `positions`——那是一份存不进去的画布（第一道闸会拒），
    不是"能跑"。宁可当这个源没有尺寸。
    """
    sizes = node.get("sizes")
    per_mode = sizes.get(mode) if isinstance(sizes, Mapping) else None
    for candidate in (per_mode, node.get("size"), fallback):
        if candidate is None:
            continue
        if (
            isinstance(candidate, Mapping)
            and "width" in candidate
            and "height" in candidate
        ):
            return candidate
    return None


def get_derived_node_position_from_canvas_multi(
    canvas: CanvasFile,
    source_node_ids: Sequence[str],
    mode: str,
    options: Mapping[str, Any] | None = None,
) -> dict[str, float] | None:
    """一堆源节点旁边该摆哪；解不出来回 None。

    五步，每步都在缩小范围：

    1. **认出可用的源**（去重 → 在画布上 → 有画布级位置 → 有可用尺寸）。一个都没有
       回 None，让调用方落到下一级兜底。
    2. **只留最右那一簇**，拿它的**包围盒**当源。
    3. **找兄弟**：从**簇内**源出发的 derivation 边指向的节点
       （外面的源伸出来的边不算），再去掉源自己、逐个取画布级位置与 footprint。
    4. **建 collision**（可能不建，见下）：`occupied` 是**除源之外的所有节点**，
       与 `find_free_position` 不同，这里**不筛 `parentId`**——用的是画布级位置。
    5. 交给几何引擎 `compute_derived_node_position`。

    **第 4 步那条判据**：collision 只在 `collision.enabled` 且（垂直堆叠 或
    **一个兄弟都没有**）时建。有兄弟且不垂直堆叠时**根本不建**
    collision——落点可以压着别人。这是刻意的取舍："贴着同一批摆"优先于"不压别人"。

    `options`：`fallbackSourceSize` / `verticalStacking` / `gap` / `collision.maxShift` /
    `collision.margin` / `collision.enabled`。**只在建 collision 那一支下落**
    `probe_on_stack`：堆叠落点要不要解撞由 `verticalStacking` 决定，
    而"没有兄弟"那一路只要建了 collision 就解。
    """
    opts = options if isinstance(options, Mapping) else {}
    fallback_source_size = opts.get("fallbackSourceSize")

    source_id_set: set[str] = set()
    resolved_sources: list[dict[str, Any]] = []
    for source_id in source_node_ids:
        # 非字符串的 id 在 JS 里永远匹配不上（节点 id 是字符串），而 Python 这边
        # 拿它进 set 会当场抛（列表/对象不可哈希）。两条路都该是"匹配不上"。
        if not isinstance(source_id, str):
            continue
        if source_id in source_id_set:
            continue
        node = next(
            (item for item in canvas["nodes"] if item.get("id") == source_id), None
        )
        if node is None:
            continue
        position = resolve_absolute_position(canvas, node, mode)
        if position is None:
            continue
        size = _resolve_source_size(node, mode, fallback_source_size)
        if size is None:
            continue
        source_id_set.add(source_id)
        resolved_sources.append(
            {
                "id": source_id,
                "x": js_num(position["x"]),
                "y": js_num(position["y"]),
                "width": size["width"],
                "height": size["height"],
            }
        )
    if not resolved_sources:
        return None

    placement_sources = rightmost_local_source_cluster(resolved_sources)
    placement_source_id_set = {source["id"] for source in placement_sources}
    min_x = min(source["x"] for source in placement_sources)
    min_y = min(source["y"] for source in placement_sources)
    max_x = max(source["x"] + source["width"] for source in placement_sources)
    max_y = max(source["y"] + source["height"] for source in placement_sources)
    source_position = {"x": min_x, "y": min_y}
    source_size = {"width": max_x - min_x, "height": max_y - min_y}

    derived_target_ids: set[str] = set()
    for edge in canvas["edges"]:
        if edge.get("source") not in placement_source_id_set:
            continue
        edge_type = edge.get("type")
        if edge_type is None:
            # `(edge.type ?? "derivation")`：缺席就是推导边，但**空串不是**。
            edge_type = DERIVATION_EDGE_TYPE
        if edge_type != DERIVATION_EDGE_TYPE:
            continue
        target_id = edge.get("target")
        if isinstance(target_id, str):
            derived_target_ids.add(target_id)

    peers: list[dict[str, float]] = []
    for node in canvas["nodes"]:
        node_id = node.get("id")
        if node_id not in derived_target_ids or node_id in source_id_set:
            continue
        position = resolve_absolute_position(canvas, node, mode)
        if position is None:
            continue
        footprint = resolve_node_footprint(node, mode)
        peers.append(
            {
                # Why 这里要折算：`resolve_absolute_position` 会把
                # `positions[mode] = {}` 的节点算出一个位置（`x/y` 是
                # `undefined`），而它一进算术就是 NaN。
                # 不折算的话 Python 会在 `min` / 比大小上对着 `None` 抛，
                # 而 JS 是拿着 NaN 一路算下去的。
                "x": js_num(position["x"]),
                "y": js_num(position["y"]),
                "width": footprint["width"],
                "height": footprint["height"],
            }
        )

    vertical_stacking = opts.get("verticalStacking") is True
    collision_options = opts.get("collision")
    collision_options = (
        collision_options if isinstance(collision_options, Mapping) else None
    )
    # `collision.enabled !== false`：只有**显式的 false** 才关掉。
    collision_enabled = not (
        collision_options is not None and collision_options.get("enabled") is False
    )

    collision: dict[str, Any] | None = None
    if collision_enabled and (vertical_stacking or not peers):
        occupied: list[dict[str, float]] = []
        for node in canvas["nodes"]:
            if node.get("id") in source_id_set:
                continue
            position = resolve_absolute_position(canvas, node, mode)
            if position is None:
                continue
            footprint = resolve_node_footprint(node, mode)
            occupied.append(
                {
                    # 与 peers 同一条 Why：位置缺席在 JS 里是 `undefined` → 算术里是 NaN。
                    "x": js_num(position["x"]),
                    "y": js_num(position["y"]),
                    "width": footprint["width"],
                    "height": footprint["height"],
                }
            )
        if occupied:
            # Why 值为 None 的两个键要**整个省掉**：几何引擎那边读的是
            # `collision.get(key, 默认值)`——键在、值是 None 时它拿到的就是 None，
            # 再拿去比大小就当场炸。`??` 语义把 undefined 与 null 都当"没给"。
            optional: dict[str, Any] = {
                "maxCollisionShift": (
                    collision_options.get("maxShift") if collision_options else None
                ),
                "collisionMargin": (
                    collision_options.get("margin") if collision_options else None
                ),
            }
            collision = {
                "occupied": occupied,
                # 新节点**自己**多大（`fallbackSourceSize ?? sourceSize`）——
                # 不是源包围盒多大。解撞按这个形状判重叠。
                "newSize": (
                    fallback_source_size
                    if fallback_source_size is not None
                    else source_size
                ),
                # 垂直增量堆叠先往下探（列对齐），只有竖直预算用尽才往右溢；
                # 非堆叠的默认摆法是右→下顺序。
                "preferAxis": "y" if vertical_stacking else "x",
                # 兄弟们的行程预算统一锚在**源**包围盒的左上角，不是各次的候选点：
                # 锚在候选点的话，每挪一次就又有了一整份新预算。
                "budgetOrigin": {
                    "x": source_position["x"],
                    "y": source_position["y"],
                },
                **{key: value for key, value in optional.items() if value is not None},
            }

    placement_options: dict[str, Any] = {
        "collision": collision,
        "probe_on_stack": vertical_stacking,
    }
    gap = opts.get("gap")
    if gap is not None:
        # `gap` 未给时用几何引擎的默认参数值（一层间距 100）。
        # Python 这边不传这个关键字，等价。
        placement_options["sibling_gap"] = gap
    return compute_derived_node_position(
        {
            "x": source_position["x"],
            "y": source_position["y"],
            "width": source_size["width"],
            "height": source_size["height"],
        },
        peers,
        **placement_options,
    )


def resolve_derived_or_free_position(
    canvas: CanvasFile,
    source_node_id: str | Sequence[str] | None,
    mode: str,
    size: Mapping[str, float],
    options: Mapping[str, Any] | None = None,
) -> dict[str, float]:
    """这个新节点该摆哪：先试"贴着源派生"，试不出来就"在画布上找空位"。

    **它永远有结果**（第二级兜底一定会回一个位置），所以调用方不用再兜一层。

    `source_node_id` 可以是一个 id，也可以是一串 id：`void 0` → 空表；
    **数组** → 原样用；其余 → 单元素表。注意"一个字符串"属于最后那一种——Python 里
    顺手写成"能迭代就摊平"，一个 id 会被拆成一串字符，源于是永远解析不出来，
    静默掉到"找空位"那一路（拆出来的图会落到画布另一头）。

    **只往下传两个选项**：`fallbackSourceSize` 与 `verticalStacking`。
    `gap` 与 `collision` 一概不传——这一路的间距永远是默认的 100。
    """
    opts = options if isinstance(options, Mapping) else {}
    if source_node_id is None:
        # undefined（→ 空表）与 null（→ `[null]`，一个永远匹配不上的源）
        # 是两条路；结果一样，这里合并。
        source_ids: Sequence[Any] = []
    elif isinstance(source_node_id, (list, tuple)):
        source_ids = source_node_id
    else:
        source_ids = [source_node_id]

    derived: dict[str, float] | None = None
    if source_ids:
        derived = get_derived_node_position_from_canvas_multi(
            canvas,
            source_ids,
            mode,
            {
                "fallbackSourceSize": size,
                "verticalStacking": opts.get("verticalStacking"),
            },
        )
    if derived is not None:
        return derived
    return find_free_position(canvas["nodes"], mode, size)
