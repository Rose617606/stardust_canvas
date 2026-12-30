"""画布图操作：删节点、以及"删完之后边变了哪些"。

这一块钉的是 `POST nodes/delete` 里最核心那一步——
**删节点要连带删边，而且要把"删了哪些边"如实报出来**（第二道闸的举证要用它）。

一处关键判据：边差是**对着初始画布**算的，不是对着中间态。所以解组、提升那几步
顺带删掉/加出来的边也会被算进 `removedEdgeIds` / `addedEdges`——这正是调用方要的，
它拿这份差去广播，渲染端据此在同一条帧里重挂节点。
"""

from collections.abc import Callable, Mapping
from typing import Any, Sequence

from .errors import CanvasError
from .models import CanvasFile
from .slot_group import promote_deleted_group_mains

NodeIdList = list[str]


def remove_node(canvas: CanvasFile, node_id: str) -> CanvasFile:
    """删一个节点，**连带删掉挂在它身上的所有边**。

    Why 边要一起删：边没有独立生命——`source` / `target` 指向一个不存在的节点，
    在第一道闸眼里就是 `dangling-edge-endpoint`，整份保存会被拒。
    换句话说，**留下孤儿边等于把画布变成存不回去的状态**。

    Why 只按端点删、不看边的方向：一条边要么从它出发、要么指回它，两种都留不得。
    """
    return {
        **canvas,
        "nodes": [node for node in canvas["nodes"] if node.get("id") != node_id],
        "edges": [
            edge
            for edge in canvas["edges"]
            if edge.get("source") != node_id and edge.get("target") != node_id
        ],
    }


def remove_nodes_with_edge_diff(
    initial_canvas: CanvasFile, canvas: CanvasFile, removed_node_ids: Sequence[str]
) -> dict[str, Any]:
    """批量删节点，并回一份**边差**。

    返回 `{canvas, removedEdgeIds, addedEdges}`。

    两个方向的判据**不对称**，各自都只看一端：

    ```
    removedEdgeIds = 初始画布上有、现在没了的
    addedEdges     = 现在有、初始画布上没有的
    ```

    于是**中间态里加了又删的边，两边都不出现**。这不是漏报——它从没上过盘，
    既不该进删除举证（第二道闸比的是磁盘基线），也不该广播给渲染端（它没见过那条边）。

    Why 差要拿 `initial_canvas` 比、而不是拿传进来的 `canvas` 比：调用方在这之前
    可能已经解过组、提升过主节点（那几步也会动边）。拿中间态当基线，
    **那些被中间步骤删掉的边就漏报了**——而 `removedEdgeIds` 要交给第二道闸当举证，
    少报一条就是一次 409。

    Why 还要报 `addedEdges`：解组/提升不只是删边，也可能把边**接**到别处。
    渲染端要一次性知道"少了哪些、多了哪些、哪些节点重挂了"，否则它得猜。
    """
    next_canvas = canvas
    for node_id in removed_node_ids:
        next_canvas = remove_node(next_canvas, node_id)

    final_edge_ids = {edge.get("id") for edge in next_canvas["edges"]}
    initial_edge_ids = {edge.get("id") for edge in initial_canvas["edges"]}
    return {
        "canvas": next_canvas,
        "removedEdgeIds": [
            edge.get("id")
            for edge in initial_canvas["edges"]
            if edge.get("id") not in final_edge_ids
        ],
        "addedEdges": [
            edge for edge in next_canvas["edges"] if edge.get("id") not in initial_edge_ids
        ],
    }


# 解组失败时的错误码：组在**当前模式**下没有坐标。
INCOMPLETE_POSITIONS_CODE = "incomplete-positions"


class GroupOperationError(CanvasError):
    """分组/解组这一路的拒绝。"""


class GroupIncompletePositionsError(GroupOperationError):
    """组在**当前模式**下没有坐标，解组被拒 → 400。

    Why 单独一个类而不是复用一条通用 400：这一格的拒绝体是一个对象——
    `{code, mode, missingNodeIds, availableModes, message}`，字段是给排障用的
    （"这个组在哪些模式下有坐标"直接决定用户下一步该怎么办）。塌成一句字符串就把它丢了。

    三个字段各自有用：`mode` 是**当前**模式；`missingNodeIds` 是**缺坐标的那些节点**
    （解组这一格恒为组自己，但字段是共用的）；`availableModes` 是**这个组在哪些模式下
    有坐标**——客户端拿它直接给出"切到哪个模式再试"的建议。
    """

    def __init__(self, error: Mapping[str, Any], group_id: Any = None) -> None:
        self.group_id = group_id if group_id is not None else error.get("groupId")
        self.code = error.get("code") or INCOMPLETE_POSITIONS_CODE
        self.mode = error.get("mode")
        self.missing_node_ids = list(error.get("missingNodeIds") or [])
        self.available_modes = list(error.get("availableModes") or [])
        super().__init__(
            f"group lacks {self.mode} position "
            f"(availableModes={self.available_modes})"
        )


def _without_parent_id(node: dict[str, Any]) -> dict[str, Any]:
    """去掉 `parentId` **这个键**（不是把它设成 None）。

    Why 是删键不是设 None：画布是 JSON 文档，"字段缺失 ≠ 值为 null"是本项目的立身
    约定——一个 `"parentId": null` 的节点在第一道闸眼里与"没有父"不是同一件事。
    """
    return {key: value for key, value in node.items() if key != "parentId"}


def ungroup_in_canvas(canvas: CanvasFile, group_id: str) -> dict[str, Any]:
    """解一个组：删掉组节点，把子节点的坐标**从相对转成绝对**。

    **一条前置闸**：组在**当前 `canvas.mode`** 下必须有自己的坐标。没有就不动它，
    回一条 `incomplete-positions` 错误。

    为什么这条闸必须有：子节点的坐标是**相对组**的。组在那个模式下没有原点，
    "转成绝对"这句话就没有意义——硬转会得到一批原点落在 (0,0) 的节点，
    渲染端会把它们全画在画布左上角。**宁可不做，不做错的。**

    两条容易漏掉的：

    - 子节点是**按组的全部模式**转的，不只当前模式。只转当前模式的话，
      切一次视图就会看到子节点跳回相对坐标的位置。
    - 组自己没有那个模式的坐标时**跳过那个模式**，不给它编一个原点。
    """
    mode = canvas.get("mode")
    group_node = next(
        (node for node in canvas["nodes"] if node.get("id") == group_id), None
    )
    if group_node is None or group_node.get("type") != "group":
        return {
            "canvas": canvas,
            "removedNodeIds": [],
            "updatedNodes": [],
            "removed": False,
        }

    group_positions = group_node.get("positions")
    group_positions = group_positions if isinstance(group_positions, dict) else {}
    group_abs_by_mode = {
        key: value for key, value in group_positions.items() if value
    }
    if mode not in group_abs_by_mode:
        return {
            "canvas": canvas,
            "removedNodeIds": [],
            "updatedNodes": [],
            "removed": False,
            "error": {
                "code": INCOMPLETE_POSITIONS_CODE,
                "mode": mode,
                "missingNodeIds": [group_id],
                "availableModes": list(group_abs_by_mode),
            },
        }

    updated_children: list[dict[str, Any]] = []
    next_nodes: list[Any] = []
    for node in canvas["nodes"]:
        if node.get("id") == group_id:
            continue
        if node.get("parentId") != group_id:
            next_nodes.append(node)
            continue
        positions = node.get("positions")
        new_positions = dict(positions) if isinstance(positions, dict) else {}
        for child_mode, group_abs in group_abs_by_mode.items():
            relative = (positions or {}).get(child_mode) if isinstance(positions, dict) else None
            if not relative:
                continue
            new_positions[child_mode] = {
                "x": relative["x"] + group_abs["x"],
                "y": relative["y"] + group_abs["y"],
            }
        promoted = _without_parent_id({**node, "positions": new_positions})
        next_nodes.append(promoted)
        updated_children.append(promoted)

    return {
        "canvas": {**canvas, "nodes": next_nodes, "edges": canvas["edges"]},
        "removedNodeIds": [group_id],
        "updatedNodes": updated_children,
        "removed": True,
    }


def delete_nodes(
    canvas: CanvasFile,
    node_ids: Sequence[str],
    *,
    repoint_edges: "Callable[[list[Any], list[Any]], list[Any]] | None" = None,
) -> dict[str, Any]:
    """批量删节点：解组 → 提升继任者 → 删 + 算边差。

    **四步的顺序不能换**，每一步都在替下一步收拾场地：

    1. **筛出画布上真有的 id**（缺的静默忽略）——后面每一步都只认这一份。
    2. **先解组**：要删的组先解散，子节点**转成绝对坐标**活下来。若反过来先删，
       组一没，子节点的相对坐标就没有原点了——它们会全被画到 (0,0)。
       注意：解组**不删子节点**。这一步只把"要删的组"打开。
    3. **再提升继任者**：槽位组的主图被删时，把下一张提上来。它也**不删节点**。
    4. **最后删**，并拿**初始画布**算边差。

    `updatedNodes` 是"给渲染端看的重挂名单"，**并且只保留还活着的**——
    解组/提升动过的节点里，有些随后就被第 4 步删掉了（比如一个被解组、又在删除名单里的
    子节点）。把它们也广播出去，渲染端会去找一个不存在的节点。

    `removedEdgeIds` 与 `addedEdges` 的判据见 `remove_nodes_with_edge_diff` 的 docstring。
    """
    if not node_ids:
        return _empty_delete_result(canvas)

    present_ids = filter_present_ids(canvas, node_ids)
    if not present_ids:
        return _empty_delete_result(canvas)

    updated_canvas = canvas
    updated_by_id: dict[str, Any] = {}
    for node_id in present_ids:
        if _node_type_of(canvas, node_id) != "group":
            continue
        ungrouped = ungroup_in_canvas(updated_canvas, node_id)
        if not ungrouped["removed"]:
            continue
        updated_canvas = ungrouped["canvas"]
        for child in ungrouped["updatedNodes"]:
            updated_by_id[child["id"]] = child

    promoted = promote_deleted_group_mains(
        updated_canvas, present_ids, repoint_edges=repoint_edges
    )
    updated_canvas = promoted["canvas"]
    for node in promoted["updatedNodes"]:
        updated_by_id[node["id"]] = node

    deleted = remove_nodes_with_edge_diff(canvas, updated_canvas, present_ids)
    final_canvas = deleted["canvas"]
    surviving_ids = {node.get("id") for node in final_canvas["nodes"]}
    return {
        "canvas": final_canvas,
        "removedNodeIds": present_ids,
        "removedEdgeIds": deleted["removedEdgeIds"],
        "addedEdges": deleted["addedEdges"],
        "updatedNodes": [
            node for node in updated_by_id.values() if node.get("id") in surviving_ids
        ],
    }


def _empty_delete_result(canvas: CanvasFile) -> dict[str, Any]:
    return {
        "canvas": canvas,
        "removedNodeIds": [],
        "removedEdgeIds": [],
        "addedEdges": [],
        "updatedNodes": [],
    }


def _node_type_of(canvas: CanvasFile, node_id: str) -> Any:
    for node in canvas["nodes"]:
        if node.get("id") == node_id:
            return node.get("type")
    return None


def filter_present_ids(canvas: CanvasFile, node_ids: Sequence[str]) -> NodeIdList:
    """从入参里挑出**画布上真的有**的 id。

    Why 缺的 id 要静默忽略而不是报错：删除是幂等的——"把它删掉"重复执行两次
    不该第二次失败。渲染端重试、或两个客户端同时删同一个节点，都会走到这里。

    Why 顺序跟随入参：返回的 `removedNodeIds` 要原样进举证与广播，
    顺序变了会让两端的日志对不上。
    """
    existing = {node.get("id") for node in canvas["nodes"]}
    return [node_id for node_id in node_ids if node_id in existing]
