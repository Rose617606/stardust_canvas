"""DTO 未知字段闸：把带 DTO 声明的路由入参键限制在允许集合内。

未知键回一条 `property ... should not exist` 消息，由调用点按现有错误体返回 400。
路由表只记录已核对过的路由；未记录路由抛错，避免静默失效。

每层的允许键来自 `server.dto_whitelist_models` 的字段声明；嵌套下钻结构由
`WHITELIST_CHILDREN` 声明（字段名 → 子结构名，子结构名的字段声明在
`NESTED_WHITELIST_MODELS` 里）。数组元素按真实下标进入路径；13 个保留键名
（`PROTOTYPE_BLIND_KEYS`）在每层都跳过。键序一律按 `bucket_keys`——它给出路由
报文迭代键的顺序，唯一出处是 `canvas.plugin_data`。
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Any, Final, Mapping

from canvas.plugin_data import bucket_keys
from server.dto_whitelist_models import DTO_WHITELIST_MODELS, NESTED_WHITELIST_MODELS

# ── 路由键表：30 条 ──────────────────────────────────────────────────
# 键的拼法是「HTTP 方法 + 空格 + 路径」：方法全大写，路径不带前导斜杠；
# 同一路径挂多个方法时，每个方法各占一条。

# ── 分组与标签：六条 ─────────────────────────────────────────────────
DTO_ROUTE_GROUP: Final = "POST api/canvas/group"
DTO_ROUTE_UNGROUP: Final = "POST api/canvas/ungroup"
DTO_ROUTE_TAGS_CREATE: Final = "POST api/canvas/tags"
DTO_ROUTE_TAGS_UPDATE: Final = "PATCH api/canvas/tags/:id"
DTO_ROUTE_TAGS_ORDER: Final = "PUT api/canvas/tags/order"
DTO_ROUTE_TAGS_DELETE: Final = "DELETE api/canvas/tags/:id"

# ── 节点与内容：十条 ─────────────────────────────────────────────────
DTO_ROUTE_ADD_NODE: Final = "POST api/canvas/add-node"
DTO_ROUTE_NODES_DETAIL: Final = "POST api/canvas/nodes/detail"
DTO_ROUTE_NODES_DELETE: Final = "POST api/canvas/nodes/delete"
DTO_ROUTE_FOCUS: Final = "POST api/canvas/focus"
DTO_ROUTE_TEXT_NODE: Final = "POST api/canvas/text-node"
DTO_ROUTE_TEXT_NODE_APPLY_EDITS: Final = "POST api/canvas/text-node/apply-edits"
DTO_ROUTE_TEXT_NODE_REVERT_EDITS: Final = "POST api/canvas/text-node/revert-edits"
DTO_ROUTE_TABLE_NODE: Final = "POST api/canvas/table-node"
DTO_ROUTE_MEDIA_NODE: Final = "POST api/canvas/media-node"
DTO_ROUTE_FILE_NODE: Final = "POST api/canvas/file-node"

# ── 画布辅助操作：七条 ───────────────────────────────────────────────
DTO_ROUTE_NODES_GROUP: Final = "POST api/canvas/nodes-group"
DTO_ROUTE_SELECTION: Final = "POST api/canvas/selection"
DTO_ROUTE_TEXT_EDIT_STATE: Final = "POST api/canvas/text-edit-state"
DTO_ROUTE_PLUGIN_DATA: Final = "POST api/canvas/plugin-data"
DTO_ROUTE_PLUGIN_DATA_READ: Final = "POST api/canvas/plugin-data/read"
DTO_ROUTE_PLACEHOLDER_GROUP: Final = "POST api/canvas/placeholder-group"
DTO_ROUTE_GROUP_RECENT_OUTPUTS: Final = "POST api/canvas/group-recent-outputs"

# ── 生成管线的占位与执行：四条 ───────────────────────────────────────
DTO_ROUTE_PLACEHOLDER: Final = "POST api/canvas/placeholder"
DTO_ROUTE_PLACEHOLDER_FAIL: Final = "POST api/canvas/placeholder/fail"
DTO_ROUTE_PLACEHOLDER_CLEANUP: Final = "POST api/canvas/placeholder/cleanup"
DTO_ROUTE_EXECUTE_GROUP: Final = "POST api/canvas/execute-group"

# ── 生成图与生成视频：两条 ───────────────────────────────────────────
DTO_ROUTE_GENERATE_IMAGE: Final = "POST api/generate/image"
DTO_ROUTE_GENERATE_VIDEO: Final = "POST api/generate/video"

# ── 本仓新增的一条：没有对应上报的 DTO 形状，字段表另见 LOCAL_ROUTE_ALLOWED_FIELDS ──
DTO_ROUTE_GENERATION_TASK: Final = "POST api/canvas/generation-task"

# ── 每层的允许键：从模型字段集派生（30 条路由 ＋ 9 个嵌套形状）─────────
_LAYER_ALLOWED_FIELDS: Final[Mapping[str, frozenset[str]]] = MappingProxyType(
    {
        **{
            route: frozenset(model.model_fields)
            for route, model in DTO_WHITELIST_MODELS.items()
        },
        **{
            name: frozenset(model.model_fields)
            for name, model in NESTED_WHITELIST_MODELS.items()
        },
    }
)

# ── 29 条已核对路由的顶层键（本仓自定那条不在这张表里）────────────────
DTO_ALLOWED_FIELDS: Final[Mapping[str, frozenset[str]]] = MappingProxyType(
    {
        route: _LAYER_ALLOWED_FIELDS[route]
        for route in DTO_WHITELIST_MODELS
        if route != DTO_ROUTE_GENERATION_TASK
    }
)

# ── ★ 自造路由的字段表（**本仓自定、不是核对出来的**，与上面那张刻意分开）──────
LOCAL_ROUTE_ALLOWED_FIELDS: Final[Mapping[str, frozenset[str]]] = MappingProxyType(
    {DTO_ROUTE_GENERATION_TASK: _LAYER_ALLOWED_FIELDS[DTO_ROUTE_GENERATION_TASK]}
)

# ── 每层的下钻结构：层名 → {字段名 → 子结构名} ───────────────────────
# 该表声明每层放行键与下钻结构，由 golden 160 条语料全量比对与 parity 校验钉住。
# 层名是路由键或子结构名（目前只有 `table_filter_input` 这一层还有孩子）；
# 孩子的声明顺序就是报文里嵌套段落的先后顺序。
WHITELIST_CHILDREN: Final[Mapping[str, Mapping[str, str]]] = MappingProxyType(
    {
        DTO_ROUTE_ADD_NODE: MappingProxyType({"position": "position_number"}),
        DTO_ROUTE_NODES_DETAIL: MappingProxyType({}),
        DTO_ROUTE_NODES_DELETE: MappingProxyType({}),
        DTO_ROUTE_FOCUS: MappingProxyType({}),
        DTO_ROUTE_TEXT_NODE: MappingProxyType({"position": "position_integer"}),
        DTO_ROUTE_TEXT_NODE_APPLY_EDITS: MappingProxyType(
            {"edits": "anchored_document_text_edit"}
        ),
        DTO_ROUTE_TEXT_NODE_REVERT_EDITS: MappingProxyType(
            {"edits": "revert_anchored_text_edit"}
        ),
        DTO_ROUTE_TABLE_NODE: MappingProxyType(
            {
                "position": "position_integer",
                "columns": "table_column_input",
                "rows": "table_row_input",
                "filter": "table_filter_input",
            }
        ),
        "table_filter_input": MappingProxyType(
            {"conditions": "table_filter_condition_input"}
        ),
        DTO_ROUTE_MEDIA_NODE: MappingProxyType({"position": "position_integer"}),
        DTO_ROUTE_FILE_NODE: MappingProxyType({"position": "position_integer"}),
        DTO_ROUTE_NODES_GROUP: MappingProxyType({}),
        DTO_ROUTE_SELECTION: MappingProxyType({}),
        DTO_ROUTE_TEXT_EDIT_STATE: MappingProxyType({}),
        DTO_ROUTE_PLUGIN_DATA: MappingProxyType({}),
        DTO_ROUTE_PLUGIN_DATA_READ: MappingProxyType({}),
        DTO_ROUTE_PLACEHOLDER_GROUP: MappingProxyType({"cells": "placeholder_cell"}),
        DTO_ROUTE_GROUP_RECENT_OUTPUTS: MappingProxyType({}),
    }
)

# 未知字段的唯一消息模板：单条错误体固定是这一句，`{property}` 处填字段名。
_WHITELIST_MESSAGE_TEMPLATE: Final = "property {property} should not exist"

# ── 13 个永远放行的保留键名 ─────────────────────────────────────────
# 这 13 个键名不属于任何一层的业务字段，判定时一律跳过；豁免是**精确名字匹配**，
# 近似写法照常报未知字段。
PROTOTYPE_BLIND_KEYS: Final[frozenset[str]] = frozenset(
    {
        "constructor",
        "__defineGetter__",
        "__defineSetter__",
        "hasOwnProperty",
        "__lookupGetter__",
        "__lookupSetter__",
        "isPrototypeOf",
        "propertyIsEnumerable",
        "toString",
        "valueOf",
        "__proto__",
        "toLocaleString",
        "prototype",
    }
)

_PROTOTYPE_BLIND_KEYS: Final[frozenset[str]] = PROTOTYPE_BLIND_KEYS


def unknown_dto_fields(route: str, payload: Any) -> tuple[str, ...]:
    """返回 payload 中不在该路由白名单内的键；未记录路由抛错，非映射回空表。"""
    allowed = DTO_ALLOWED_FIELDS.get(route)
    if allowed is None:
        allowed = LOCAL_ROUTE_ALLOWED_FIELDS.get(route)
    if allowed is None:
        raise ValueError(f"unknown DTO route: {route!r}")
    if not isinstance(payload, Mapping):
        return ()
    return tuple(
        key
        for key in bucket_keys(payload)
        if key not in allowed and key not in PROTOTYPE_BLIND_KEYS
    )


def report_unknown_dto_fields(unknown_fields: tuple[str, ...]) -> str:
    """把未知字段拼成单条 400 消息；只取第一条，与现有单字符串错误边界一致。"""
    if not unknown_fields:
        raise ValueError("report_unknown_dto_fields called with no unknown fields")
    return _WHITELIST_MESSAGE_TEMPLATE.format(property=unknown_fields[0])

# ── 嵌套层：路径前缀与递归 ───────────────────────────────────────────


def _join_dto_path(path: str, segment: str) -> str:
    """把父路径与一段属性名/下标拼成点分路径。"""
    return f"{path}.{segment}" if path else segment


def _nested_whitelist_message(path: str, property_name: str) -> str:
    """嵌套层消息：按需在整句前拼上父路径；根层（path 为空）不加前缀。"""
    base = _WHITELIST_MESSAGE_TEMPLATE.format(property=property_name)
    if path:
        return f"{path}.{base}"
    return base


def _descend_dto_value(
    value: Any,
    child_layer: str,
    path: str,
    messages: list[str],
) -> None:
    """按值的形状递归：数组逐元素加下标，对象做本层白名单。"""
    pending: list[tuple[Any, str]] = [(value, path)]
    while pending:
        current, current_path = pending.pop()
        if isinstance(current, list):
            for index in range(len(current) - 1, -1, -1):
                pending.append(
                    (current[index], _join_dto_path(current_path, str(index)))
                )
            continue
        _collect_unknown_dto_fields(current, child_layer, current_path, messages)


def _collect_unknown_dto_fields(
    payload: Any,
    layer: str,
    path: str,
    messages: list[str],
) -> None:
    """按层收集未知键消息：先本层未知键，再按声明顺序递归孩子。"""
    if not isinstance(payload, Mapping):
        return
    allowed = _LAYER_ALLOWED_FIELDS[layer]
    for key in bucket_keys(payload):
        if key not in allowed and key not in PROTOTYPE_BLIND_KEYS:
            messages.append(_nested_whitelist_message(path, key))
    for field_name, child_layer in WHITELIST_CHILDREN.get(layer, {}).items():
        if field_name not in payload:
            continue
        _descend_dto_value(
            payload[field_name],
            child_layer,
            _join_dto_path(path, field_name),
            messages,
        )


def unknown_dto_field_messages(route: str, payload: Any) -> tuple[str, ...]:
    """返回一条路由的完整未知字段消息：有嵌套结构的递归收集，其余逐字段平铺。"""
    if route not in DTO_ALLOWED_FIELDS and route not in LOCAL_ROUTE_ALLOWED_FIELDS:
        # 表外路由（含把内部层名当路由传）：与 unknown_dto_fields 同一句抛错。
        raise ValueError(f"unknown DTO route: {route!r}")
    if route not in WHITELIST_CHILDREN:
        flat_fields = unknown_dto_fields(route, payload)
        return tuple(report_unknown_dto_fields((name,)) for name in flat_fields)
    collected: list[str] = []
    _collect_unknown_dto_fields(payload, route, "", collected)
    return tuple(collected)

# 所有调用点的唯一入口：合规放行，不合规只交第一条消息。


def check_dto_gate(route: str, payload: Any) -> str | None:
    """调用点唯一入口：合规返回 None；不合规返回要发出去的第一条消息。"""
    messages = unknown_dto_field_messages(route, payload)
    return messages[0] if messages else None
