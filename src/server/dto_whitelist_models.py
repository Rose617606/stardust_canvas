"""请求字段白名单模型：30 条路由的字段形状 ＋ 9 个嵌套形状。

本模块把每条 DTO 路由允许的请求字段声明为 Pydantic 模型：字段名与字段声明序
逐条对应 `src/server/dto_whitelist.py` 的 `DTO_ALLOWED_FIELDS` / `WHITELIST_CHILDREN`，
`model_config = ConfigDict(extra="forbid")` 让未知键在模型校验时被拒。
字段一律声明为 `Any` 且全部可选——**本层只判「键在不在名单里」**，值的形状
（字符串、数字、对象、数组）由运行时决定，不在模型层预判。

嵌套字段的声明类型同样是 `Any`：同一个键在运行时可能是对象，也可能是任意
深度的数组（例如 `position` / `edits` / `filter`），下钻方式由调用方的适配层
按值决定；行尾注释给出候选嵌套形状模型（见 `NESTED_WHITELIST_MODELS`）。
顶层模型只保证嵌套字段名在允许集内。

13 个特殊键名（见 `src/server/dto_whitelist.py` 的 `PROTOTYPE_BLIND_KEYS`）不属于
任何模型的字段：模型层不复制这类放行规则，只声明字段形状。
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Any, Final, Mapping

from pydantic import BaseModel, ConfigDict

# ── 嵌套形状模型：9 个（键名即 `WHITELIST_CHILDREN` 引用的子结构名）──
# 形状相同的（位置两版、编辑两版）也各留一个模型，按名字取用，不合并。


class PositionNumberFields(BaseModel):
    """`position`（数字坐标）：2 键。"""
    model_config = ConfigDict(extra="forbid")
    x: Any = None
    y: Any = None


class PositionIntegerFields(BaseModel):
    """`position`（整数坐标）：2 键。"""
    model_config = ConfigDict(extra="forbid")
    x: Any = None
    y: Any = None


class AnchoredDocumentTextEditFields(BaseModel):
    """文本编辑（应用）：7 键。"""
    model_config = ConfigDict(extra="forbid")
    annotationId: Any = None
    targetIndex: Any = None
    exact: Any = None
    prefix: Any = None
    suffix: Any = None
    occurrence: Any = None
    replacement: Any = None


class RevertAnchoredTextEditFields(BaseModel):
    """文本编辑（回退）：7 键。"""
    model_config = ConfigDict(extra="forbid")
    annotationId: Any = None
    targetIndex: Any = None
    exact: Any = None
    prefix: Any = None
    suffix: Any = None
    occurrence: Any = None
    replacement: Any = None


class TableFilterConditionInputFields(BaseModel):
    """表格筛选条件：3 键。"""
    model_config = ConfigDict(extra="forbid")
    columnIndex: Any = None
    op: Any = None
    value: Any = None


class TableColumnInputFields(BaseModel):
    """表格列：4 键。"""
    model_config = ConfigDict(extra="forbid")
    title: Any = None
    type: Any = None
    visible: Any = None
    width: Any = None


class TableRowInputFields(BaseModel):
    """表格行：1 键。"""
    model_config = ConfigDict(extra="forbid")
    cells: Any = None


class TableFilterInputFields(BaseModel):
    """表格筛选：2 键。"""
    model_config = ConfigDict(extra="forbid")
    match: Any = None
    conditions: Any = None  # → TableFilterConditionInputFields（值可为数组，d2 下钻）


class PlaceholderCellFields(BaseModel):
    """占位组单元格：4 键。"""
    model_config = ConfigDict(extra="forbid")
    prompt: Any = None
    model: Any = None
    mediaType: Any = None
    aspectRatio: Any = None


# ── 带嵌套结构的路由模型：17 条（字段序 = 各自允许集的声明序）──
# 嵌套字段类型一律 `Any`；行尾注释给出对应形状模型（运行时值可为对象或数组）。


class AddCanvasNodeFields(BaseModel):
    """添加节点：5 键。"""
    model_config = ConfigDict(extra="forbid")
    assetId: Any = None
    position: Any = None  # → PositionNumberFields
    sourceNodeId: Any = None
    replaceNodeId: Any = None
    targetNodeId: Any = None


class GetNodeDetailsFields(BaseModel):
    """节点详情：1 键。"""
    model_config = ConfigDict(extra="forbid")
    nodeIds: Any = None


class DeleteNodesFields(BaseModel):
    """删除节点：1 键。"""
    model_config = ConfigDict(extra="forbid")
    nodeIds: Any = None


class FocusNodesFields(BaseModel):
    """聚焦节点：3 键。"""
    model_config = ConfigDict(extra="forbid")
    nodeIds: Any = None
    padding: Any = None
    duration: Any = None


class WriteTextNodeFields(BaseModel):
    """写文本节点：9 键。"""
    model_config = ConfigDict(extra="forbid")
    content: Any = None
    nodeId: Any = None
    name: Any = None
    position: Any = None  # → PositionIntegerFields
    sourceNodeIds: Any = None
    mode: Any = None
    appendSeparator: Any = None
    expectedContentHash: Any = None
    review: Any = None


class ApplyDocumentTextEditsFields(BaseModel):
    """应用文本编辑：5 键。"""
    model_config = ConfigDict(extra="forbid")
    requestId: Any = None
    editSessionId: Any = None
    nodeId: Any = None
    expectedContentHash: Any = None
    edits: Any = None  # → AnchoredDocumentTextEditFields


class RevertDocumentTextEditsFields(BaseModel):
    """回退文本编辑：2 键。"""
    model_config = ConfigDict(extra="forbid")
    nodeId: Any = None
    edits: Any = None  # → RevertAnchoredTextEditFields


class WriteTableNodeFields(BaseModel):
    """写表格节点：8 键。"""
    model_config = ConfigDict(extra="forbid")
    nodeId: Any = None
    title: Any = None
    position: Any = None  # → PositionIntegerFields
    sourceNodeIds: Any = None
    columns: Any = None  # → TableColumnInputFields
    rows: Any = None  # → TableRowInputFields
    filter: Any = None  # → TableFilterInputFields（其 conditions 再下钻）
    rowHeight: Any = None


class WriteMediaNodeFields(BaseModel):
    """写媒体节点：4 键。"""
    model_config = ConfigDict(extra="forbid")
    assetPath: Any = None
    position: Any = None  # → PositionIntegerFields
    sourceNodeIds: Any = None
    allowDuplicate: Any = None


class WriteFileNodeFields(BaseModel):
    """写文件节点：7 键。"""
    model_config = ConfigDict(extra="forbid")
    assetPath: Any = None
    position: Any = None  # → PositionIntegerFields
    sourceNodeIds: Any = None
    allowDuplicate: Any = None
    viewMode: Any = None
    width: Any = None
    height: Any = None


class AddNodesGroupFields(BaseModel):
    """节点成组：4 键。"""
    model_config = ConfigDict(extra="forbid")
    sourceNodeId: Any = None
    assetIds: Any = None
    label: Any = None
    layout: Any = None


class PushSelectionFields(BaseModel):
    """推送选区：1 键。"""
    model_config = ConfigDict(extra="forbid")
    nodeIds: Any = None


class PushTextEditStateFields(BaseModel):
    """推送文本编辑态：3 键。"""
    model_config = ConfigDict(extra="forbid")
    nodeId: Any = None
    editSessionId: Any = None
    active: Any = None


class WritePluginDataFields(BaseModel):
    """写插件数据：4 键。"""
    model_config = ConfigDict(extra="forbid")
    nodeId: Any = None
    key: Any = None
    value: Any = None
    deleteKey: Any = None


class ReadPluginDataFields(BaseModel):
    """读插件数据：2 键。"""
    model_config = ConfigDict(extra="forbid")
    nodeId: Any = None
    key: Any = None


class AddPlaceholderGroupFields(BaseModel):
    """占位组成组：4 键。"""
    model_config = ConfigDict(extra="forbid")
    sourceNodeId: Any = None
    cells: Any = None  # → PlaceholderCellFields
    label: Any = None
    layout: Any = None


class GroupRecentOutputsFields(BaseModel):
    """组最近输出：1 键。"""
    model_config = ConfigDict(extra="forbid")
    label: Any = None


# ── 平铺路由模型：13 条（12 条来自 `DTO_ALLOWED_FIELDS`，1 条本仓自定表）──


class GroupNodesFields(BaseModel):
    """画布成组：3 键。"""
    model_config = ConfigDict(extra="forbid")
    nodeIds: Any = None
    label: Any = None
    layout: Any = None


class UngroupFields(BaseModel):
    """画布解组：1 键。"""
    model_config = ConfigDict(extra="forbid")
    groupId: Any = None


class CreateCanvasTagFields(BaseModel):
    """创建画布标签：3 键。"""
    model_config = ConfigDict(extra="forbid")
    name: Any = None
    kind: Any = None
    revision: Any = None


class UpdateCanvasTagFields(BaseModel):
    """更新画布标签：3 键。"""
    model_config = ConfigDict(extra="forbid")
    name: Any = None
    color: Any = None
    revision: Any = None


class ReorderCanvasTagsFields(BaseModel):
    """标签排序：2 键。"""
    model_config = ConfigDict(extra="forbid")
    tagIds: Any = None
    revision: Any = None


class DeleteCanvasTagFields(BaseModel):
    """删除画布标签：1 键。"""
    model_config = ConfigDict(extra="forbid")
    revision: Any = None


class AddPlaceholderFields(BaseModel):
    """添加占位：5 键。"""
    model_config = ConfigDict(extra="forbid")
    sourceNodeId: Any = None
    prompt: Any = None
    model: Any = None
    mediaType: Any = None
    aspectRatio: Any = None


class FailPlaceholderFields(BaseModel):
    """占位失败：4 键。"""
    model_config = ConfigDict(extra="forbid")
    placeholderId: Any = None
    errorMessage: Any = None
    errorReason: Any = None
    retryPayload: Any = None


class CleanupPlaceholderFields(BaseModel):
    """清理占位：1 键。"""
    model_config = ConfigDict(extra="forbid")
    placeholderId: Any = None


class ExecuteGroupFields(BaseModel):
    """执行组：1 键。"""
    model_config = ConfigDict(extra="forbid")
    groupId: Any = None


class GenerateImageFields(BaseModel):
    """生成图：12 键。"""
    model_config = ConfigDict(extra="forbid")
    backend: Any = None
    model_id: Any = None
    prompt: Any = None
    display_prompt: Any = None
    params: Any = None
    source_node_id: Any = None
    replace_node_id: Any = None
    source_tool: Any = None
    filename: Any = None
    image_paths: Any = None
    text_paths: Any = None
    count: Any = None


class GenerateVideoFields(BaseModel):
    """生成视频：15 键。"""
    model_config = ConfigDict(extra="forbid")
    backend: Any = None
    model_id: Any = None
    prompt: Any = None
    display_prompt: Any = None
    params: Any = None
    image_paths: Any = None
    video_paths: Any = None
    audio_paths: Any = None
    text_paths: Any = None
    source_node_id: Any = None
    replace_node_id: Any = None
    new_round: Any = None
    count: Any = None
    source_tool: Any = None
    filename: Any = None


class GenerationTaskFields(BaseModel):
    """生成任务（本仓自定字段表）：6 键。"""
    model_config = ConfigDict(extra="forbid")
    nodeType: Any = None
    modelId: Any = None
    position: Any = None
    aspectRatio: Any = None
    backend: Any = None
    prompt: Any = None


# ── 路由键 → 顶层模型（30 条；供下一层适配器取用）────────────────────

DTO_WHITELIST_MODELS: Final[Mapping[str, type[BaseModel]]] = MappingProxyType(
    {
        "POST api/canvas/group": GroupNodesFields,
        "POST api/canvas/ungroup": UngroupFields,
        "POST api/canvas/tags": CreateCanvasTagFields,
        "PATCH api/canvas/tags/:id": UpdateCanvasTagFields,
        "PUT api/canvas/tags/order": ReorderCanvasTagsFields,
        "DELETE api/canvas/tags/:id": DeleteCanvasTagFields,
        "POST api/canvas/add-node": AddCanvasNodeFields,
        "POST api/canvas/nodes/detail": GetNodeDetailsFields,
        "POST api/canvas/nodes/delete": DeleteNodesFields,
        "POST api/canvas/focus": FocusNodesFields,
        "POST api/canvas/text-node": WriteTextNodeFields,
        "POST api/canvas/text-node/apply-edits": ApplyDocumentTextEditsFields,
        "POST api/canvas/text-node/revert-edits": RevertDocumentTextEditsFields,
        "POST api/canvas/table-node": WriteTableNodeFields,
        "POST api/canvas/media-node": WriteMediaNodeFields,
        "POST api/canvas/file-node": WriteFileNodeFields,
        "POST api/canvas/nodes-group": AddNodesGroupFields,
        "POST api/canvas/selection": PushSelectionFields,
        "POST api/canvas/text-edit-state": PushTextEditStateFields,
        "POST api/canvas/plugin-data": WritePluginDataFields,
        "POST api/canvas/plugin-data/read": ReadPluginDataFields,
        "POST api/canvas/placeholder-group": AddPlaceholderGroupFields,
        "POST api/canvas/group-recent-outputs": GroupRecentOutputsFields,
        "POST api/canvas/placeholder": AddPlaceholderFields,
        "POST api/canvas/placeholder/fail": FailPlaceholderFields,
        "POST api/canvas/placeholder/cleanup": CleanupPlaceholderFields,
        "POST api/canvas/execute-group": ExecuteGroupFields,
        "POST api/generate/image": GenerateImageFields,
        "POST api/generate/video": GenerateVideoFields,
        "POST api/canvas/generation-task": GenerationTaskFields,
    }
)

# ── 嵌套形状名 → 嵌套模型（9 条；键名即 `WHITELIST_CHILDREN` 的子结构名）─────

NESTED_WHITELIST_MODELS: Final[Mapping[str, type[BaseModel]]] = MappingProxyType(
    {
        "position_number": PositionNumberFields,
        "position_integer": PositionIntegerFields,
        "anchored_document_text_edit": AnchoredDocumentTextEditFields,
        "revert_anchored_text_edit": RevertAnchoredTextEditFields,
        "table_filter_condition_input": TableFilterConditionInputFields,
        "table_column_input": TableColumnInputFields,
        "table_row_input": TableRowInputFields,
        "table_filter_input": TableFilterInputFields,
        "placeholder_cell": PlaceholderCellFields,
    }
)
