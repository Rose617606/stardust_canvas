r"""入参校验 —— schema 说得出的话，服务端就自己判一遍。

## 为什么必须有

MCP 的规矩是**服务端**校验 `tools` 的 `call` 的 arguments：`inputSchema` 是给客户端的
说明书，不是服务端的替身（客户端可以根本不看，也可以看错）。本次的命令行口径也
一样——工程规范第 6 条"外部输入必须校验与清洗，先校验再处理"。

## 校验范围 = 本包 schema 用到的那几个关键字

`type` / `enum` / `minimum` / `maximum` / `minLength` / `maxLength` /
`minItems` / `maxItems` / `required` / `properties` / `items` / `anyOf`。
**只做这几样，不多做**：一个"支持全 JSON Schema"的校验器会把本包拖进
`jsonschema` 依赖（而它目前只是 `mcp` 的传递依赖——直 import 就得直声明，
见 `CLAUDE.md` 的声明面纪律）。schema 里出现名录外的关键字由
`tests/mcp_server/test_tool_schemas.py` 钉住（加了就得同时加校验）。

## 三处刻意的取舍（都是"按目标语义"的结果）

1. **显式 `null` 不算"没给"**：zod 的 `.optional()` 只接受 `undefined`（= 键缺席），
   显式 `null` 会被拒（"Expected string, received null"）。所以这里也拒——
   `{"nodeId": null}` 与 `{}` 是两种输入，前者是客户端的 bug。
2. **对象里多余的键不报错**：zod 默认 `unknownKeys: "strip"`——多余的键被**丢掉**，
   不是拒绝。照旧用这个语义；顶层多余键由调用方记一条 warning（不静默，也不拒）。
3. **`anyOf` 只需一支通过**：`TableCellInputSchema` 那种联合（字符串/数字/附件数组/null）
   就是靠它。

返回的是**一句话清单**（每条一个可读问题），不是异常——调用方把它们拼成工具的
`isError` 文本，会话不断（见 `errors.py` 的 Why）。
"""

from __future__ import annotations

from typing import Any, Final, Mapping

# 本校验器认的关键字（新增关键词必须同时进这里，否则 `test_tool_schemas` 会红）。
SUPPORTED_KEYWORDS: Final[frozenset[str]] = frozenset(
    {
        "type",
        "enum",
        "minimum",
        "maximum",
        "minLength",
        "maxLength",
        "minItems",
        "maxItems",
        "required",
        "properties",
        "items",
        "anyOf",
        # `description` 只是给客户端看的，不参与校验；留着是为了"schema 里出现了
        # 它"不被误判成未支持关键字。
        "description",
        # `default` 同样是**注解**（JSON Schema 里它不约束任何值）：既有工具面大量用
        # `z….default(x)`，客户端看到的 schema 里带这一格（`zod-to-json-schema` 会落它），
        # 所以对应要带上。**谁来落实这个缺省**是**处理函数**——本校验器只放行、不看它
        # （`z.ZodDefault` 在 zod 里同时让键变成"可不给"，那一半由 `required` 表达；
        # 可空性判据与此同族：缺键 ≠ 空值，本校验器只认键在不在）。
        "default",
    }
)

_TYPE_NAMES: Final[dict[str, str]] = {
    "string": "a string",
    "integer": "an integer",
    "number": "a number",
    "boolean": "a boolean",
    "array": "an array",
    "object": "an object",
    "null": "null",
}


def _js_number_like(value: Any) -> bool:
    """是不是"数字"（`bool` 在 Python 里是 `int` 的子类，**必须排掉**）。

    Why 排 `bool`：`{"limit": true}` 在 JSON Schema 的 `"type": "integer"` 下是非法的，
    而 `isinstance(True, int)` 为真——不排就会把 `true` 当成 1 放行。
    """
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _matches_type(value: Any, expected: str) -> bool:
    """一个值是否满足某个 JSON Schema `type`。"""
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return _js_number_like(value) and float(value).is_integer()
    if expected == "number":
        return _js_number_like(value)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, Mapping)
    if expected == "null":
        return value is None
    # 名录外的 type 说明 schema 自己写错了——按"不通过"处理（宁可拒也不放行）。
    return False


def _describe_found(value: Any) -> str:
    """一个值"其实是什么"（错误文案里那半句）。"""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "a boolean"
    if isinstance(value, str):
        return "a string"
    if isinstance(value, (int, float)):
        return "a number"
    if isinstance(value, list):
        return "an array"
    if isinstance(value, Mapping):
        return "an object"
    return type(value).__name__


def _validate_value(value: Any, schema: Mapping[str, Any], path: str, problems: list[str]) -> None:
    """逐条过 schema 上那几个关键字，把问题追加进 `problems`。"""
    branches = schema.get("anyOf")
    if isinstance(branches, list) and branches:
        # 联合（`TableCellInputSchema` 那种）：**至少一支通过**才算过。
        for branch in branches:
            if not isinstance(branch, Mapping):
                continue
            branch_problems: list[str] = []
            _validate_value(value, branch, path, branch_problems)
            if not branch_problems:
                return
        problems.append(f"`{path}` did not match any allowed shape")
        return

    declared_type = schema.get("type")
    if isinstance(declared_type, str) and not _matches_type(value, declared_type):
        problems.append(
            f"`{path}` must be {_TYPE_NAMES.get(declared_type, declared_type)}, "
            f"got {_describe_found(value)}"
        )
        # 类型都不对，后面那些边界判据没有意义（再报只会淹没有效信息）。
        return

    enum = schema.get("enum")
    if isinstance(enum, list) and value not in enum:
        allowed = ", ".join(str(entry) for entry in enum)
        problems.append(f"`{path}` must be one of {allowed}; got {value!r}")

    if _js_number_like(value):
        minimum = schema.get("minimum")
        if _js_number_like(minimum) and value < minimum:
            problems.append(f"`{path}` must be >= {minimum}")
        maximum = schema.get("maximum")
        if _js_number_like(maximum) and value > maximum:
            problems.append(f"`{path}` must be <= {maximum}")

    if isinstance(value, str):
        min_length = schema.get("minLength")
        if _js_number_like(min_length) and len(value) < min_length:
            problems.append(f"`{path}` must have at least {int(min_length)} character(s)")
        max_length = schema.get("maxLength")
        if _js_number_like(max_length) and len(value) > max_length:
            problems.append(f"`{path}` must have at most {int(max_length)} character(s)")

    if isinstance(value, list):
        min_items = schema.get("minItems")
        if _js_number_like(min_items) and len(value) < min_items:
            problems.append(f"`{path}` must have at least {int(min_items)} item(s)")
        max_items = schema.get("maxItems")
        if _js_number_like(max_items) and len(value) > max_items:
            problems.append(f"`{path}` must have at most {int(max_items)} item(s)")
        item_schema = schema.get("items")
        if isinstance(item_schema, Mapping):
            for index, entry in enumerate(value):
                _validate_value(entry, item_schema, f"{path}[{index}]", problems)

    if isinstance(value, Mapping):
        properties = schema.get("properties")
        if isinstance(properties, Mapping):
            _validate_object(value, {"properties": properties, "required": schema.get("required")}, path, problems)


def _validate_object(
    value: Mapping[str, Any],
    schema: Mapping[str, Any],
    path: str,
    problems: list[str],
) -> None:
    """对象那一支：先判必填，再逐个校验出现了的属性。"""
    required = schema.get("required") or []
    for name in required:
        if name not in value:
            problems.append(f"missing required property `{_join(path, name)}`")
    properties = schema.get("properties") or {}
    for name, entry in value.items():
        property_schema = properties.get(name) if isinstance(properties, Mapping) else None
        if not isinstance(property_schema, Mapping):
            # 未声明的键：照 zod 的 `unknownKeys: "strip"` 丢掉（调用方不在下游用到它）。
            continue
        _validate_value(entry, property_schema, _join(path, name), problems)


def _join(path: str, name: str) -> str:
    """`a.b` 形式的路径（顶层就只是名字）。"""
    return name if path == "" else f"{path}.{name}"


def validate_arguments(schema: Mapping[str, Any], arguments: Any) -> list[str]:
    """校一次 `tools` 的 `call` 的 arguments；回问题清单（空 = 通过）。

    `anyOf` 在**顶层**也要能用（本包的 schema 顶层没用它，但嵌套对象里有——
    `TableCellInputSchema`），所以这里对 `anyOf` 的口径统一：
    **至少一支通过才算过**，全不过时报一句"不匹配任何一支"。
    """
    if not isinstance(arguments, Mapping):
        return [f"arguments must be an object, got {_describe_found(arguments)}"]
    problems: list[str] = []
    _validate_object(arguments, schema, "", problems)
    return problems


__all__ = ["SUPPORTED_KEYWORDS", "validate_arguments"]
