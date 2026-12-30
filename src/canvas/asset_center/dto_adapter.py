"""asset-center DTO 校验的消息适配层（Pydantic v2 模型判定 → 对外错误消息表）。

职责：`dto_validation._validate` 用 `dto_models` 的模型判定请求通过/拒绝；本模块把「拒绝」
翻译成产品 API 的 `messages` 表（路由层拼 `{code, message}` 信封）。消息模板是
产品契约，固定不变；**不使用校验库的默认文案**。约束判据复用 `dto_models` 的
原生实现；规格表（字段序、约束值、白名单值）来自 `dto_models.MESSAGE_CONTRACTS`。

为什么消息按规格逐约束重判、而不是直接采用模型的报错：模型对单个字段通常只报
第一条失败约束（缺字段时也不区分「空」与「非字符串」），而产品契约要求同一
字段的全部失败约束按注册序（校验器数组反序）逐条输出。故本模块以输入值为准
按字段重判，模型报错只作为「该请求未通过」的触发信号。

消息分五段构建：

1. 输入预处理：数组按出现序转下标键（`"0"`,`"1"`…）、对象原样、原语转空对象；
2. 白名单段：按输入键出现序，未知键最先出 `property X should not exist`；
3. 属性段：按规格序逐项收集每个字段的全部失败约束（注册序＝校验器数组反序）；
4. 嵌套段：子规格递归校验，子错误带父路径前缀（数组元素路径含下标）；
5. 拍平：有子错误的父节点丢弃自身约束、只出子消息（多级同规则）。
"""

from __future__ import annotations

from typing import Any, Callable

from pydantic import ValidationError

from canvas.asset_center import dto_models
from canvas.asset_center.dto_models import MESSAGE_CONTRACTS

# 规格表里的校验项类型名（与 MESSAGE_CONTRACTS 的元组首项一致）。
_KIND_IS_IN = "isIn"
_KIND_IS_STRING = "isString"
_KIND_IS_NOT_EMPTY = "isNotEmpty"
_KIND_IS_INT = "isInt"
_KIND_MIN = "min"
_KIND_MAX = "max"
_KIND_IS_OBJECT = "isObject"
_KIND_IS_ARRAY = "isArray"
_KIND_ARRAY_MAX_SIZE = "arrayMaxSize"
_KIND_ARRAY_NOT_EMPTY = "arrayNotEmpty"
_KIND_IS_NUMBER = "isNumber"
_KIND_OPTIONAL = "optional"
_KIND_NESTED = "nested"

# 校验器变体标记：元素级字符串判据与元素级嵌套校验共用同一标记。
_EACH = "each"

# 属性缺席的哨兵（与显式 null 区分：null 会被可选闸跳过，缺席同样跳过，
# 但必填字段的「非空」判据要分别报告）。
_ABSENT = object()


# ── 第 1 段：输入预处理 ─────────────────────────────────────


def _keyed_body(body: Any) -> dict[Any, Any]:
    """把请求体归一到「键→值」形状（与旧校验管道的实例化结果一致）。

    数组按出现序转下标键；对象原样；其余原语（含 None）没有自有键。
    """
    if isinstance(body, list):
        return {str(index): value for index, value in enumerate(body)}
    if isinstance(body, dict):
        return body
    return {}


# ── 判据（复用 dto_models 的原生实现）───────────────────────


def _accepts(check: Callable[[Any], Any], value: Any) -> bool:
    """判据函数以抛 ValueError 表示拒绝；这里折算成布尔。"""
    try:
        check(value)
    except ValueError:
        return False
    return True


def _is_absent_or_null(value: Any) -> bool:
    return value is _ABSENT or value is None


def _constraint_passes(validator: tuple[Any, ...], value: Any) -> bool:
    kind = validator[0]
    if kind == _KIND_IS_STRING:
        if len(validator) > 1 and validator[1] == _EACH:
            # 元素级字符串判据：非数组直接过，数组逐元素判（一个失败整条失败）。
            if not isinstance(value, list):
                return True
            return all(_accepts(dto_models.nest_is_string, item) for item in value)
        return _accepts(dto_models.nest_is_string, value)
    if kind == _KIND_IS_IN:
        return _accepts(dto_models.is_in_strict(validator[1]), value)
    if kind == _KIND_IS_NOT_EMPTY:
        # 空、null、缺席三者都失败（可选闸在调用前已放行 null/缺席）。
        return (
            value is not _ABSENT
            and value is not None
            and _accepts(dto_models.nest_is_not_empty, value)
        )
    if kind == _KIND_IS_INT:
        return _accepts(dto_models.nest_is_int, value)
    if kind == _KIND_MIN:
        return _accepts(dto_models.nest_is_number, value) and value >= validator[1]
    if kind == _KIND_MAX:
        return _accepts(dto_models.nest_is_number, value) and value <= validator[1]
    if kind == _KIND_IS_OBJECT:
        return _accepts(dto_models.nest_is_object, value)
    if kind == _KIND_IS_ARRAY:
        return _accepts(dto_models.nest_is_array, value)
    if kind == _KIND_ARRAY_NOT_EMPTY:
        return _accepts(dto_models.array_not_empty, value)
    if kind == _KIND_IS_NUMBER:
        return _accepts(dto_models.nest_is_number, value)
    if kind == _KIND_ARRAY_MAX_SIZE:
        return _accepts(dto_models.array_max_size(validator[1]), value)
    raise AssertionError(f"unknown validator: {kind}")


# ── 第 5 段的前半：约束 → 消息模板（产品契约，固定不变）────


def _message(validator: tuple[Any, ...], property_name: str) -> str:
    kind = validator[0]
    if kind == _KIND_IS_IN:
        return (
            f"{property_name} must be one of the following values: "
            f"{', '.join(map(str, validator[1]))}"
        )
    if kind == _KIND_IS_STRING:
        if len(validator) > 1 and validator[1] == _EACH:
            return f"each value in {property_name} must be a string"
        return f"{property_name} must be a string"
    if kind == _KIND_IS_NOT_EMPTY:
        return f"{property_name} should not be empty"
    if kind == _KIND_IS_INT:
        return f"{property_name} must be an integer number"
    if kind == _KIND_MIN:
        return f"{property_name} must not be less than {validator[1]}"
    if kind == _KIND_MAX:
        return f"{property_name} must not be greater than {validator[1]}"
    if kind == _KIND_IS_OBJECT:
        return f"{property_name} must be an object"
    if kind == _KIND_IS_ARRAY:
        return f"{property_name} must be an array"
    if kind == _KIND_ARRAY_NOT_EMPTY:
        return f"{property_name} should not be empty"
    if kind == _KIND_IS_NUMBER:
        return f"{property_name} must be a number conforming to the specified constraints"
    if kind == _KIND_ARRAY_MAX_SIZE:
        return f"{property_name} must contain no more than {validator[1]} elements"
    raise AssertionError(f"unknown validator: {kind}")


# ── 第 3 段：单字段的全部失败约束（注册序）─────────────────


def _property_node(
    property_name: str,
    validators: list[tuple[Any, ...]],
    value: Any,
) -> dict[str, Any]:
    """一个字段的错误节点：自身约束消息 + 嵌套子节点（都为「空则无错」）。"""
    node: dict[str, Any] = {"property": property_name, "constraints": [], "children": []}
    registered = list(reversed(validators))
    # 可选闸先行：缺席/null 时该字段其余校验（含嵌套）全部跳过。
    optionals = [item for item in registered if item[0] == _KIND_OPTIONAL]
    if optionals and all(_is_absent_or_null(value) for _ in optionals):
        return node
    for validator in registered:
        if validator[0] in (_KIND_OPTIONAL, _KIND_NESTED):
            continue
        if not _constraint_passes(validator, value):
            node["constraints"].append(_message(validator, property_name))
    for validator in registered:
        if validator[0] == _KIND_NESTED:
            _attach_nested(validator, property_name, value, node)
    return node


# ── 第 4 段：嵌套子规格递归 ─────────────────────────────────


def _nested_message(property_name: str, each_variant: bool) -> str:
    if each_variant:
        return (
            f"each value in nested property {property_name} must be either object or array"
        )
    return f"nested property {property_name} must be either object or array"


def _attach_nested(
    validator: tuple[Any, ...],
    property_name: str,
    value: Any,
    node: dict[str, Any],
) -> None:
    """按值形状展开嵌套校验（缺席不跑；数组逐下标；对象直验；标量报一条）。"""
    if value is _ABSENT:
        return
    child_spec_name = validator[1]
    each_variant = len(validator) > 2 and validator[2] == _EACH
    message = _nested_message(property_name, each_variant)
    if isinstance(value, list):
        for index, sub_value in enumerate(value):
            index_node: dict[str, Any] = {
                "property": str(index),
                "constraints": [],
                "children": [],
            }
            node["children"].append(index_node)
            if isinstance(sub_value, dict):
                index_node["children"].extend(_collect_nodes(child_spec_name, sub_value))
            else:
                index_node["constraints"].append(message)
    elif isinstance(value, dict):
        node["children"].extend(_collect_nodes(child_spec_name, value))
    else:
        node["constraints"].append(message)


def _collect_nodes(spec_name: str, keyed: dict[Any, Any]) -> list[dict[str, Any]]:
    """一层对象的错误节点表：白名单（输入键序）在前，字段节点按规格序在后。"""
    spec = MESSAGE_CONTRACTS[spec_name]
    nodes: list[dict[str, Any]] = []
    for key in keyed:
        if key not in spec:
            nodes.append(
                {
                    "property": key,
                    "constraints": [f"property {key} should not exist"],
                    "children": [],
                }
            )
    for property_name, validators in spec.items():
        nodes.append(
            _property_node(property_name, validators, keyed.get(property_name, _ABSENT))
        )
    return nodes


# ── 第 5 段的后半：剥空节点 + 拍平（父节点有子错则丢自身约束）──


def _strip_nodes(nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    kept: list[dict[str, Any]] = []
    for node in nodes:
        node["children"] = _strip_nodes(node["children"])
        if not node["constraints"] and not node["children"]:
            continue
        kept.append(node)
    return kept


def _prefixed(constraints: list[str], parent_path: str | None) -> list[str]:
    if parent_path is None:
        return list(constraints)
    return [f"{parent_path}.{message}" for message in constraints]


def _flatten_node(node: dict[str, Any], parent_path: str | None = None) -> list[str]:
    """节点拍平：无子节点出自身消息；有子节点只出子消息（递归），
    子节点自身约束在其后代之后、以父路径为前缀输出。"""
    if not node["children"]:
        return _prefixed(node["constraints"], parent_path)
    path = f"{parent_path}.{node['property']}" if parent_path else node["property"]
    messages: list[str] = []
    for child in node["children"]:
        if child["children"]:
            messages.extend(_flatten_node(child, path))
        messages.extend(_prefixed(child["constraints"], path))
    return messages


def nest_messages(spec_name: str, body: Any, error: ValidationError) -> list[str]:
    """把一次模型校验失败翻译成产品错误消息表（顺序与文案固定不变）。

    `error` 是模型判定失败的信号；消息本身按规格逐约束重判生成（原因见模块
    docstring）。模型通过时不调用本函数。
    """
    if not error.errors():
        return []
    keyed = _keyed_body(body)
    return _flatten_all(_strip_nodes(_collect_nodes(spec_name, keyed)))


def _flatten_all(nodes: list[dict[str, Any]]) -> list[str]:
    messages: list[str] = []
    for node in nodes:
        messages.extend(_flatten_node(node))
    return messages
