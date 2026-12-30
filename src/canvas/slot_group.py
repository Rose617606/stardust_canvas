"""多图槽位组：一个资产的多张图占同一格，按 `round` 轮流当"主图"。

**与"帧组"（`parentId` / `type: "group"`）是两套东西**，别混：

| | 帧组 | 多图槽位组（本模块） |
|---|---|---|
| 靠什么连 | `parentId` 指向组节点 | `groupId` 指向一个**资产 id** |
| 子节点位置 | 相对组，解组时要转绝对 | 各自绝对，不转 |
| 有节点吗 | 有一个 `type: "group"` 的节点 | **没有组节点**——`groupId` 只是个标签 |
| 谁可见 | 都可见 | 只有"主图"可见，其余 `meta.hidden` |

本模块含读侧三个纯函数（收集成员、认主图、挑继任者）与提升侧两件
（`promote_to_main` / `promote_deleted_group_mains`；`isGroupedNode` 判据见
`is_grouped_node`）。
"""

from collections.abc import Callable
from typing import Any, Sequence

from .models import CanvasNode
# `round` 的判据是 JS 的**值**语义（`Number.isInteger(2.0)` 为真），不是 Python 的
# 类型语义。见 `value_semantics.is_integer` 的 Why。
from .value_semantics import is_integer

# JS 的 `Number.MAX_SAFE_INTEGER`。用来给"没有 round"的成员排在最后：
# 排序判据是 `Number.isInteger(a.node.round) ? a.node.round : Number.MAX_SAFE_INTEGER`。
MAX_SAFE_INTEGER = 2**53 - 1

_HIDDEN_META_KEY = "hidden"
_ROUND_KEY = "round"


def is_grouped_node(node: CanvasNode) -> bool:
    """它挂在一个槽位组上吗。

    判据是"`groupId` 是**非空字符串**"——不是"有 `groupId` 这个键"。
    写 `"groupId" in node` 会把 `groupId: ""` 与 `groupId: null` 都算成"有组"，
    而它们指向的是一个查不到成员的组。
    """
    group_id = node.get("groupId")
    return isinstance(group_id, str) and group_id != ""


def _round_key(node: CanvasNode) -> int:
    """排序用的 round 值：不是整数就排到最后。

    Why 非整数要排最后而不是当 0：`round` 缺失是常态（第一张图就没有 round，
    或根本没有这个字段）。当 0 会让它抢到第一张的位置——而"没标第几轮"的成员
    恰恰是最不该被当成主图的那一类。

    ⚠️ **判据是 `Number.isInteger`（值），不是 `isinstance(x, int)`（类型）**：
    JS 的 `Number.isInteger(a.node.round)` 对 `2.0` 回**真**
    ——JS 的 `2.0` 与 `2` 是同一个值。照类型判会把 `round: 2.0` 的成员排到最后，
    **改变成员次序、进而改变谁被当成主图**。同族的坑详见 `value_semantics.is_integer`。
    """
    value = node.get(_ROUND_KEY)
    if is_integer(value):
        return int(value)
    return MAX_SAFE_INTEGER


def collect_group_members(nodes: Sequence[CanvasNode], group_id: str) -> list[CanvasNode]:
    """一个槽位组里的全部成员，**按 round 排序**。

    排序判据是两级的：先比 `round`，相同再比**它们在数组里的先后**。
    第二级不能省——同一个 round 的多张图（比如一次生成出了 4 张）没有稳定的
    内部顺序，不写第二级的话排序结果取决于 Python 的排序稳定性，
    而"谁是第一张"决定了谁是主图。
    """
    indexed = [
        (node, index)
        for index, node in enumerate(nodes)
        if node.get("groupId") == group_id
    ]
    indexed.sort(key=lambda pair: (_round_key(pair[0]), pair[1]))
    return [node for node, _ in indexed]


def resolve_main_node(members: Sequence[CanvasNode]) -> CanvasNode | None:
    """认这个组的主图：**第一个没被藏起来的**；全藏了就取第一个。

    Why "没藏"是判据而不是"round 最小"：成员数组已经按 round 排过，所以
    "第一个没藏的"天然就是"round 最小的可见那个"。而对一个全部被藏起来的组，
    仍然要给出一个主图（返回 `members[0]`）——**返回 None 会让调用方以为这个组空了**。
    """
    if not members:
        return None
    for member in members:
        meta = member.get("meta")
        if not isinstance(meta, dict) or meta.get(_HIDDEN_META_KEY) is not True:
            return member
    return members[0]


def pick_successor_main(
    remaining: Sequence[CanvasNode], removed_sorted_index: int
) -> str | None:
    """主图被删之后，谁来接班。

    规则：把剩下的成员按**同一套 round 序**排好，取**被删那个原来的位置**
    （越界就取最后一个）——也就是"顶上来的那个"。

    Why 用"原来的位置"而不是"最前面那个"：主图通常是 round 最小的。若删的是
    中间某个（用户手动删的，不一定是主图），取最前面会让主图往回跳，
    观感上是"删一张，前面那张又冒出来了"。取原位是**顺位递补**。

    Why `max(0, index)`：调用方传的下标可能来自另一个数组（比如它按别的序找的），
    负数在 Python 切片里会从尾部数起——静默给出另一个答案。
    """
    if not remaining:
        return None
    sorted_members = sorted(
        enumerate(remaining), key=lambda pair: (_round_key(pair[1]), pair[0])
    )
    ordered = [node for _, node in sorted_members]
    index = max(0, removed_sorted_index)
    picked: Any = ordered[index] if index < len(ordered) else ordered[-1]
    return picked.get("id")


def promote_to_main(nodes: Sequence[CanvasNode], node_id: str) -> dict[str, Any]:
    """把某个成员提成主图，旧主图退位。

    返回 `{nodes, removedIds, updatedIds}`。**`removedIds` 永远是空的**——
    这是"换主图"，不是"删节点"；两个 id 都在，只是可见性对调。

    三处要点：

    1. **目标不是成员就原样返回**（`isGroupedNode` 那一句）——它对没挂组的节点是空操作。
    2. **它已经是主图时也原样返回**：判据是 `oldMain.id === nodeId`。
       少了这一条，一次"提自己"会把 `positions` 从旧主图搬过来——而旧主图就是它自己，
       于是位置被搬成"它自己的位置"，看起来无害，但 `meta.hidden` 会被**显式写成
       `false`**，一个"没被藏过"的节点凭空多出一个字段。
    3. **旧主图退位是"藏起来 + 清空位置"**（`positions: {}`，不是保留）。
       清空是有意的：藏起来的槽位图不该在画布上留一个可命中的位置。
    """
    target = next((node for node in nodes if node.get("id") == node_id), None)
    if target is None or not is_grouped_node(target):
        return {"nodes": list(nodes), "removedIds": [], "updatedIds": []}

    group_id = target.get("groupId")
    members = collect_group_members(nodes, group_id)
    old_main = resolve_main_node(members)
    if old_main is None or old_main.get("id") == node_id:
        return {"nodes": list(nodes), "removedIds": [], "updatedIds": []}

    updated_ids: list[str] = []
    out: list[CanvasNode] = []
    for node in nodes:
        if node.get("id") == node_id:
            updated_ids.append(node_id)
            meta = node.get("meta")
            next_node: dict[str, Any] = {
                **node,
                "meta": {**(meta if isinstance(meta, dict) else {}), _HIDDEN_META_KEY: False},
                "positions": dict(old_main.get("positions") or {}),
            }
            for key in ("size", "sizes"):
                if old_main.get(key):
                    next_node[key] = dict(old_main[key])
            if old_main.get("parentId") is not None:
                next_node["parentId"] = old_main["parentId"]
            else:
                next_node.pop("parentId", None)
            out.append(next_node)
            continue
        if node.get("id") == old_main.get("id"):
            updated_ids.append(node["id"])
            meta = node.get("meta")
            retired: dict[str, Any] = {
                **{key: value for key, value in node.items() if key != "parentId"},
                "meta": {**(meta if isinstance(meta, dict) else {}), _HIDDEN_META_KEY: True},
                "positions": {},
            }
            out.append(retired)
            continue
        out.append(node)
    return {"nodes": out, "removedIds": [], "updatedIds": updated_ids}


def promote_deleted_group_mains(
    canvas: dict[str, Any],
    removed_node_ids: Sequence[str],
    *,
    repoint_edges: "Callable[[list[Any], list[Any]], list[Any]] | None" = None,
) -> dict[str, Any]:
    """删掉的节点里有**槽位组的主图**时，把继任者提上来。

    四条判据，缺一不可：

    1. 只看**被删的那些节点所在的组**（`removedIds.has(n.id) && n.groupId`）——
       没被碰过的组一个都不进循环。
    2. **删的必须是主图**（`!removedIds.has(main.id)` 就跳过）。删的是普通成员时
       什么都不用做：主图还在，可见性没变。
    3. 继任者按**顺位**挑，且喂给 `pick_successor_main` 的下标是主图在**完整成员表**
       里的下标——而那个表已经被过滤掉了被删的。**这个错位是有意保留的**：
       它想要的是"主图原来的位次"，而不是"过滤之后的某个人"。
    4. 一个继任者都没有（整个组被删光）→ 跳过，不做提升。

    最后一步 `repointEdgesAwayFromHiddenGroupSubs` **未实现**：它要一份
    `resolveProvenance`（异步、要读资产出处），那是另一块。这里留给调用方注入
    `repoint_edges`；**不传就当没有这一步**——而不是塞一个恒等函数装作做了。
    """
    removed_ids = set(removed_node_ids)
    group_ids: list[str] = []
    for node in canvas["nodes"]:
        if node.get("id") in removed_ids and node.get("groupId"):
            group_id = node["groupId"]
            if group_id not in group_ids:
                group_ids.append(group_id)

    next_canvas = canvas
    updated_nodes: list[Any] = []
    for group_id in group_ids:
        members = collect_group_members(next_canvas["nodes"], group_id)
        main = resolve_main_node(members)
        if main is None or main.get("id") not in removed_ids:
            continue
        main_index = next(i for i, member in enumerate(members) if member.get("id") == main.get("id"))
        successor_id = pick_successor_main(
            [member for member in members if member.get("id") not in removed_ids], main_index
        )
        if successor_id is None:
            continue
        promotion = promote_to_main(next_canvas["nodes"], successor_id)
        next_canvas = {**next_canvas, "nodes": promotion["nodes"]}
        successor = next(
            (node for node in promotion["nodes"] if node.get("id") == successor_id), None
        )
        if successor is not None:
            updated_nodes.append(successor)

    if updated_nodes and repoint_edges is not None:
        next_canvas = {
            **next_canvas,
            "edges": repoint_edges(next_canvas["edges"], next_canvas["nodes"]),
        }
    return {"canvas": next_canvas, "updatedNodes": updated_nodes}
