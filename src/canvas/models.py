"""画布的类型定义。

Why: 内部一律用 dict（配 TypedDict 做静态类型），不要用 Pydantic 承载画布。
原因是画布是 JSON 文档，"字段缺失"与"值为 null"是两回事；Pydantic 的
model_dump() 会把可选字段序列化成 null，破坏 round-trip 保真。

**本文件里没有 Pydantic 模型**（已定）：HTTP 边界收的是原始 body
（`server/app.py` 的 `json.loads`），形状判定只有一处——第一道闸
（`validate.py`），它是按"任意 JSON 形状都只报 issue、绝不抛"写的。
更早版本在这里声明过一个 `CanvasSaveRequest`，但边界从不实例化它，
属"声明了却没有消费者"的死机制，已删除；将来真需要边界模型时，它必须
带着一个真实的消费者一起进来（并且 `model_dump(exclude_unset=True)`——
否则上面那个陷阱立刻生效）。
"""

from typing import Any, Final, Literal, NotRequired, TypedDict

from .constants import CANVAS_MODES, CANVAS_NODE_TYPES, CANVAS_VERSION, EMPTY_CANVAS_MODE

# ─────────────────────────────────────────────────────────────────────
# ① 几何域：位置与尺寸
# ─────────────────────────────────────────────────────────────────────
# 两个 TypedDict 只服务节点几何。单位统一是**画布逻辑像素**（前端 world 坐标系；
# 屏幕像素由渲染端按缩放换算）。TypedDict 在运行时被擦除，所以这里写的"非负 /
# 有限"是产品自述的取值约束，不是运行时校验——合法性由第一道闸在整份文档层面
# 把关。


class Position(TypedDict):
    """节点在某个视图下的位置（画布逻辑像素）。"""

    x: float  # 水平坐标，向右为正。
    y: float  # 垂直坐标，向下为正。


class Size(TypedDict):
    """节点在某个视图下的尺寸（画布逻辑像素）。"""

    width: float  # 宽度；产品约束非负。
    height: float  # 高度；产品约束非负。


# ─────────────────────────────────────────────────────────────────────
# ② 图文档域：画布文件 / 节点 / 边
# ─────────────────────────────────────────────────────────────────────
# 字段语义集中在这里（类体里只留短注）：
# - `positions` 必填且按 mode 分键——同一份 nodes 数组同时服务自由画布与工作流
#   两种视图，切视图只读不同的 mode 键；
# - `sizes` 是尺寸权威；`size` 是旧字段，只跟随当前 mode；
# - `assetId` 仅资产支撑型有（table / placeholder / group / sticker 永远没有）；
# - `parentId` 是所在帧组的 id；`groupId` 是多图槽位组（另一种分组）；
# - `data` / `meta` 是开放 dict，schema 不约束；
# - 边只有 derivation 一种，且从来不是用户手绘的。

CanvasMode = Literal["freeform", "workflow"]
CanvasNodeType = Literal[
    "image", "video", "audio", "text", "file", "placeholder", "table", "group", "sticker"
]


class CanvasNode(TypedDict):
    """画布节点（字段语义见本节域首注释）。"""

    id: str
    type: CanvasNodeType
    positions: dict[str, Position]
    size: NotRequired[Size]  # 旧字段，只跟随当前 mode；权威在 sizes。
    sizes: NotRequired[dict[str, Size]]
    assetId: NotRequired[str]  # 资产 UUID，仅资产支撑型有。
    parentId: NotRequired[str]  # 所在帧组的 id。
    groupId: NotRequired[str]  # 多图槽位组（另一种分组）。
    round: NotRequired[int]
    isEmpty: NotRequired[bool]  # 懒创建的空卡。
    data: NotRequired[dict[str, Any]]
    meta: NotRequired[dict[str, Any]]


class CanvasEdge(TypedDict):
    """边只有 derivation 一种，且从来不是用户手绘的。"""

    id: str
    source: str
    target: str
    type: str
    data: NotRequired[dict[str, Any]]


class CanvasFile(TypedDict):
    """一份画布文件：版本 / 模式 / 节点 / 边。"""

    version: int
    mode: CanvasMode
    nodes: list[CanvasNode]
    edges: list[CanvasEdge]
    hiddenAssetIds: NotRequired[list[str]]


# ─────────────────────────────────────────────────────────────────────
# ③ 变更意图域：写者、改动来路与删除举证
# ─────────────────────────────────────────────────────────────────────
WriteSource = Literal["renderer", "internal", "mcp"]

# ★ P-387：一次写入的**改动来路**——与写者（`WriteSource`）是两个维度。
#
# Why 要它：`canvas_updated` 的增量桶只说"值得就地合并"，不说"这一笔是不是生成"。
# 用户跨窗口粘贴一批带出处边的媒体卡，桶的形状与生成落卡**同形**（新增 media
# 节点 ＋ derivation 边）；前端据此闪"生成完成"就是 UI 声称了一件没发生的事。
# ⇒ 生成链自己声明 `generation`，其余默认 `user`；帧上的键是 `changeOrigin`
# （`agent_gateway.CANVAS_UPDATED_CHANGE_ORIGIN_KEY`）——**不是** `origin`：那个键
# 在本仓记的是写者（internal/mcp），旧契约与诊断日志都钉着它。
CHANGE_ORIGIN_GENERATION: Final = "generation"
CHANGE_ORIGIN_USER: Final = "user"
CanvasChangeOrigin = Literal["generation", "user"]

SystemMutationReason = Literal[
    "explicit-node-delete",
    "node-id-migration",
    "group-reconciliation",
    "reference-materialization",
    "placeholder-cleanup",
    "storage-migration",
    "renderer-reconciliation",
    "generation-reconciliation",
]

# Why 八个而不是五个：实际会产出的 reason 字符串是八个。
# `storage-migration` 是合并系统改动意图时的合成默认；`renderer-reconciliation`
# 与 `generation-reconciliation` 是链上两路。类型注解列不全会写假话。
SYSTEM_MUTATION_REASONS: frozenset[str] = frozenset(
    (
        "explicit-node-delete",
        "node-id-migration",
        "group-reconciliation",
        "reference-materialization",
        "placeholder-cleanup",
        "storage-migration",
        "renderer-reconciliation",
        "generation-reconciliation",
    )
)


class DeletionIntent(TypedDict):
    """渲染端提交的删除举证。"""

    operationId: str
    version: NotRequired[int]
    removedNodeIds: list[str]
    removedEdgeIds: NotRequired[list[str]]
    highBlastConfirmed: NotRequired[bool]


class SystemMutationIntent(TypedDict):
    """内部写者（agent / MCP / 组服务）提交的删除举证。"""

    operationId: str
    reason: SystemMutationReason
    removedNodeIds: list[str]
    removedEdgeIds: NotRequired[list[str]]
    allowHighBlast: NotRequired[bool]


# ─────────────────────────────────────────────────────────────────────
# ④ 校验表域：运行时枚举校验（TypedDict 不做运行时检查）
# ─────────────────────────────────────────────────────────────────────
# Why 派生而不是手写第二份字面量：这两个集合是 `constants.py` 枚举全集的运行时
# 投影。手写字面量意味着 `CANVAS_*` 新增成员时这里静默漂移（类型检查说合法、
# 运行时被拒，或反过来）；`frozenset(CANVAS_MODES)` 让两份名单只能同源变化。
# `test_models.py::test_枚举_Literal_与运行时集合一致` 再把 Literal、本集合与
# constants 三处钉在一起。
VALID_MODES: frozenset[str] = frozenset(CANVAS_MODES)
VALID_NODE_TYPES: frozenset[str] = frozenset(CANVAS_NODE_TYPES)


# ─────────────────────────────────────────────────────────────────────
# ⑤ 构造器域：空画布工厂
# ─────────────────────────────────────────────────────────────────────
def empty_canvas() -> CanvasFile:
    """空画布。

    Why 走 `EMPTY_CANVAS_MODE` 而不是 `CANVAS_MODES[0]`（首修）：这个工厂的
    默认值就是 `CanvasMode.Workflow`，唯一的调用点（ENOENT 冷加载）又显式传了一次。
    **"第一个枚举成员"和"默认值"是两件事**——用下标取前者，拿到的是 `freeform`。
    """
    # Why: version / mode 从 constants 取，不写死字面量——写死的话 CANVAS_VERSION
    # 换代时这个工厂会继续吐旧代画布，而没有任何测试会发现。
    return {
        "version": CANVAS_VERSION,
        "mode": EMPTY_CANVAS_MODE,
        "nodes": [],
        "edges": [],
    }
