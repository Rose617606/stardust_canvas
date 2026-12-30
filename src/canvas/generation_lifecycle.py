"""生成闭环的在途对账与占位符清理。

- `reconcile_in_flight_generation_nodes`：缓存未加载时只报告 `loaded: false`；已加载时
  运行期回收无主占位卡，返回实际 `terminalized` / `updatedNodeIds`。
- `cleanup_placeholder`：先清认领记录，再删占位节点与两端边；没有删除就早退（204
  幂等），删除时带 `placeholder-cleanup` 系统意图一次落盘。
- `remove_placeholder`：纯函数，摘掉指定占位节点与两端边，返回被删 id 清单。

缓存与锁通过 `Canvas` 的私有字段读取（过渡期垫片）；公开访问口落地后只改
`_cached_canvas` / `_cache_lock` 两处。
"""

import uuid
from contextlib import AbstractAsyncContextManager
from typing import Any, Final
from weakref import WeakKeyDictionary

from .models import CanvasFile
from .service import Canvas

# 占位符节点类型值。与 `constants.CANVAS_NODE_TYPES` 里那一项同值；这里另起一个名字，
# 是因为判据要判的是“这个类型”而不是裸串。
PLACEHOLDER_NODE_TYPE: Final = "placeholder"

# 在途状态集合（pending / generating / loading）。
#
# ⚠️ 这三个**不是** `constants.ERROR_STATUSES`（“出错了”三态），也不是
# `constants.GUARDED_GENERATION_STATUSES`（“草稿受保护”四态）。三套状态集互不相同，
# 混用任何两套都会把判据带偏。这一套是“在途”，只有三个。
IN_FLIGHT_PLACEHOLDER_STATUSES: Final = ("pending", "generating", "loading")

# 生成节点类型集合：placeholder / image / video / audio。
#
# ⚠️ 四种，**不是** `constants.ASSET_BACKED_TYPES`（那是有资产的五种，含 text / file）。
# 在途生成只可能落在这四种节点上。
GENERATION_NODE_TYPES: Final = ("placeholder", "image", "video", "audio")

# 清理占位符落盘的系统意图理由；它在 `constants.HIGH_BLAST_SYSTEM_REASON_ALLOWLIST` 里，
# 所以删掉那个占位符节点是**被授权的删除**，第二道闸直接放行、不弹二次确认。
PLACEHOLDER_CLEANUP_REASON: Final = "placeholder-cleanup"

# 画布的两个表名。合法画布上恒在（`models.CanvasFile`），但坏形状**能**从盘上读出来；
# 若按“空表”处理，坏形状会变成一次**静默的空成功**（回 204、什么都没删）。
# 所以下面的读取一律“读不出来当空”，而**是不是真的删了**由 `remove_placeholder`
# 的 `removedNodeIds` 说——调用方不拿“没抛异常”当“做成了”。
_NODES_KEY: Final = "nodes"
_EDGES_KEY: Final = "edges"


def _node_list(canvas: Any) -> list[Any]:
    """画布的节点表；形状不对当空表（见 `_NODES_KEY` 上面那段 Why）。"""
    nodes = canvas.get(_NODES_KEY) if isinstance(canvas, dict) else None
    return nodes if isinstance(nodes, list) else []


def _edge_list(canvas: Any) -> list[Any]:
    """画布的边表；形状不对当空表。"""
    edges = canvas.get(_EDGES_KEY) if isinstance(canvas, dict) else None
    return edges if isinstance(edges, list) else []


def _cached_canvas(service: Canvas) -> CanvasFile | None:
    """进程内缓存的那份画布——**不读盘**。

    `None` = "本进程还没装过缓存"，与"盘上什么都没有"是两回事。

    ⚠️ 走的是 `service._cached` 这个**私有**字段（`self._cached: CanvasFile | None = None`
    在 `Canvas.__init__` 里）。**正确的落点是 `Canvas` 上一个只读属性**，
    见模块头「两处私有字段访问」。
    """
    return service._cached  # noqa: SLF001 — 过渡期垫片，理由见模块头


def _cache_lock(service: Canvas) -> AbstractAsyncContextManager[None]:
    """取画布锁。

    ⚠️ **持锁期间不许调 `get_canvas()` / `replace_canvas()`**：那两条自己取锁，而本仓库的
    `AsyncMutex` 用的是 `asyncio.Lock`，**不可重入**——会永久挂住（`service.get_canvas`
    的 docstring 里记录过同一件事）。

    ⚠️ 走的是 `service._lock` 这个**私有**字段。**正确的落点是 `Canvas` 上一个
    公开的 `run_exclusive(...)`**，见模块头。
    """
    return service._lock.acquire()  # noqa: SLF001 — 过渡期垫片，理由见模块头


def is_in_flight_generation_node(node: Any) -> bool:
    """这个节点是不是“正在生成中”。

    三条判据（都不需要奇字符就能触发）：

    - **类型闸先于状态闸**：一个 `text` 节点即使挂着 `status: "generating"` 也**不算**
      在途。
    - **`status` 必须是字符串**：`status: true` / `status: 1` / `status: ["generating"]`
      一律为假；显式判类型，不靠 `in` 的副作用。
    - **`data` 不是对象一律为假**：`data` 缺席、为 `null`、或根本不是对象，都取不到
      `status`。
    """
    if not isinstance(node, dict):
        return False
    if node.get("type") not in GENERATION_NODE_TYPES:
        return False
    data = node.get("data")
    status = data.get("status") if isinstance(data, dict) else None
    return isinstance(status, str) and status in IN_FLIGHT_PLACEHOLDER_STATUSES


def _placeholder_target_node(
    canvas: Any, placeholder_id: Any
) -> dict[str, Any] | None:
    """画布里第一个 id 匹配的对象节点；没有则 None。"""
    for node in _node_list(canvas):
        if isinstance(node, dict) and node.get("id") == placeholder_id:
            return node
    return None


def _edge_touches_placeholder(edge: Any, placeholder_id: Any) -> bool:
    """这条边是否接在占位符上；`null` 边保留属性读的 TypeError（契约）。"""
    if edge is None:
        raise TypeError("Cannot read properties of null (reading 'source')")
    if not isinstance(edge, dict):
        return False
    return (
        edge.get("source") == placeholder_id
        or edge.get("target") == placeholder_id
    )


def _remove_placeholder_node(
    canvas: CanvasFile, placeholder_id: Any
) -> list[Any]:
    """去掉占位节点后的节点表；其余节点保持原顺序。"""
    return [
        node
        for node in _node_list(canvas)
        if not (isinstance(node, dict) and node.get("id") == placeholder_id)
    ]


def remove_placeholder(canvas: CanvasFile, placeholder_id: Any) -> dict[str, Any]:
    """摘掉一个占位节点与两端边，返回新画布与被删 id。

    节点不在/不是占位符时原样返回同一份画布（清真实节点或不存在的 id 都不落盘）。
    `null` 边抛 TypeError（契约）；非 dict 边视为与本次无关留在原地。
    """
    target = _placeholder_target_node(canvas, placeholder_id)
    if target is None or target.get("type") != PLACEHOLDER_NODE_TYPE:
        return {"canvas": canvas, "removedNodeIds": [], "removedEdgeIds": []}

    removed_edge_ids: list[Any] = []
    remaining_edges: list[Any] = []
    for edge in _edge_list(canvas):
        if _edge_touches_placeholder(edge, placeholder_id):
            removed_edge_ids.append(edge.get("id"))
        else:
            remaining_edges.append(edge)

    updated: dict[str, Any] = dict(canvas)
    updated[_NODES_KEY] = _remove_placeholder_node(canvas, placeholder_id)
    updated[_EDGES_KEY] = remaining_edges
    return {
        "canvas": updated,
        "removedNodeIds": [placeholder_id],
        "removedEdgeIds": removed_edge_ids,
    }


# ── 认领过的占位符槽位 ─────────────────────────────────────────────
#
# 这份记忆是每个 workspace 一份：挂在 `Canvas` 实例上，三个操作：
#
# - **add**：在原地填充遍历里，把结果节点填进一个**已经在途的**占位符槽位时，记下 id；
# - **has**：同一个遍历里跳过已被认领的槽；
# - **discard**：`cleanup_placeholder` 的第一句；另一处在失败迁移分支。
#
# ⚠️ **本仓库目前没有 add / has 的挂点**：那两个点都在 `create_file_node` 的原地填充
# 路径上，而现有的 `Canvas.create_file_node` 里没有这一段。所以今天集合只会被
# `discard` 碰，`has` 永远为假——**这不是本模块的行为，是挂点缺失**。
# 补 add 那一句时，直接用本函数拿集合，不要再建第二份记忆。
#
# Why 用 `WeakKeyDictionary` 而不是模块级单个 `set`：这份记忆是**每 workspace 一份**
# （挂在 `Canvas` 实例上），而本仓库的工作区划分就是服务实例
# （`Canvas(canvas_path)`）。模块级单个 set 会把两个工作区的认领记录混在一起。
_CLAIMED_PLACEHOLDER_SLOTS: WeakKeyDictionary[Canvas, set[Any]] = WeakKeyDictionary()


def claimed_placeholder_slot_ids(service: Canvas) -> set[Any]:
    """这个服务实例“已被认领的占位符槽位”集合。

    调用方拿到的就是那个集合本身，`add` / `discard` 直接作用在上面。Python 的
    `set.discard` 对应“缺席不报错”的删除语义；`set.remove` 会抛 `KeyError`，那是一次 500。
    """
    slots = _CLAIMED_PLACEHOLDER_SLOTS.get(service)
    if slots is None:
        slots = set()
        _CLAIMED_PLACEHOLDER_SLOTS[service] = slots
    return slots


async def _cached_canvas_snapshot(service: Canvas) -> CanvasFile | None:
    """在画布锁内读缓存；`None` 表示本进程还没装过画布。"""
    async with _cache_lock(service):
        return _cached_canvas(service)


def _count_in_flight_nodes(canvas: Any) -> int:
    return sum(1 for node in _node_list(canvas) if is_in_flight_generation_node(node))


def _reconcile_payload(
    *,
    loaded: bool,
    terminalized: int,
    remaining: int,
    updated_node_ids: list[Any],
) -> dict[str, Any]:
    """五键响应；键序固定为 ok/terminalized/loaded/remaining/updatedNodeIds。"""
    return {
        "ok": True,
        "terminalized": terminalized,
        "loaded": loaded,
        "remaining": remaining,
        "updatedNodeIds": updated_node_ids,
    }


async def _reclaim_runtime_orphans(service: Canvas) -> dict[str, Any]:
    """调用运行期无主占位卡回收（函数内 import，避免模块级循环依赖）。"""
    from .generation_sweep import (
        default_generation_queue_root,
        read_generation_ownership_snapshots,
        reclaim_orphan_placeholders,
    )

    async def read_ownership() -> Any:
        return await read_generation_ownership_snapshots(
            workspace_base_dir=service.workspace_dir,
            queue_root_dir=default_generation_queue_root(),
        )

    return await reclaim_orphan_placeholders(service, read_ownership=read_ownership)


async def reconcile_in_flight_generation_nodes(service: Canvas) -> dict[str, Any]:
    """在途生成对账。

    缓存未加载 ⇒ `loaded: false`、不读盘、不数、不动（`terminalized=0`）。
    已加载 ⇒ 运行期回收无主占位卡，按实际回收结果返回 `terminalized` 与
    `updatedNodeIds`，再统计剩余在途节点数。
    """
    before = await _cached_canvas_snapshot(service)
    if before is None:
        return _reconcile_payload(
            loaded=False, terminalized=0, remaining=0, updated_node_ids=[]
        )

    result = await _reclaim_runtime_orphans(service)
    after = await service.get_canvas()
    reclaimed = list(result["reclaimedNodeIds"])
    return _reconcile_payload(
        loaded=True,
        terminalized=len(reclaimed),
        remaining=_count_in_flight_nodes(after),
        updated_node_ids=reclaimed,
    )


def _placeholder_cleanup_intent(outcome: dict[str, Any]) -> dict[str, Any]:
    """占位清理的系统意图：带被删 id 清单并显式允许高爆删。"""
    return {
        "operationId": str(uuid.uuid4()),
        "reason": PLACEHOLDER_CLEANUP_REASON,
        "removedNodeIds": list(outcome["removedNodeIds"]),
        "removedEdgeIds": list(outcome["removedEdgeIds"]),
        "allowHighBlast": True,
    }


async def cleanup_placeholder(service: Canvas, placeholder_id: Any) -> None:
    """清理一个占位符：先清认领记录，再删节点与边并一次落盘。

    没有节点被删就早退（204 幂等，不落盘）；有删除时带 `placeholder-cleanup`
    系统意图写回，`allowHighBlast` 让第二道闸直接放行。
    """
    claimed_placeholder_slot_ids(service).discard(placeholder_id)

    current_canvas = await service.get_canvas()
    outcome = remove_placeholder(current_canvas, placeholder_id)
    if not outcome["removedNodeIds"]:
        return

    await service.replace_canvas(
        canvas=outcome["canvas"],
        source="internal",
        system_mutation_intent=_placeholder_cleanup_intent(outcome),
    )


__all__ = [
    "GENERATION_NODE_TYPES",
    "IN_FLIGHT_PLACEHOLDER_STATUSES",
    "PLACEHOLDER_CLEANUP_REASON",
    "PLACEHOLDER_NODE_TYPE",
    "claimed_placeholder_slot_ids",
    "cleanup_placeholder",
    "is_in_flight_generation_node",
    "reconcile_in_flight_generation_nodes",
    "remove_placeholder",
]
