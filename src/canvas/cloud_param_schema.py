r"""云端参数 schema 薄适配器 —— `MiniMax-H3-Max`（P-461-B 第一段真实块之二）。

## 它做什么

把 `canvas.model_registries.VIDEO_MODELS` 里 **`MiniMax-H3-Max` 的真实条目**翻译成
与本地 manifest 适配器**同一形状**的产品 schema 视图（21 键／参数）：

```
云端名册（select/options/default/i18n label/hiddenParamsByImageMode/paramConstraints）
        │  ← 唯一翻译层（本模块）
        ▼
ParamSchemaView(version=1, source="cloud:MiniMax-H3-Max", params={…21 键…})
```

## 第一段的边界（e1 已拍）

- **不上路由**：`GET /api/canvas/workflows` 的云行仍是 `param_schema=None`；本模块只给
  契约测试与作者侧用，**不接执行、不改注册表文件**。
- **同一套校验**：最终过 `param_schema.validate_param_schema_view`——与本地适配器同一把尺。
- **i18n 键只翻成中文**：`canvas.params.*` 绝不上屏；未知键回退**末段**并记 warning
  （不静默、也不把内部键名当标签）。
- **表达不了的约束留痕**：v1 的 `visibleWhen` 只能表达"整参可见/不可见"，表达不了
  「某条件下禁用**某些选项**」——这类 `paramConstraints` 记进
  `UNREPRESENTED_CLOUD_CONSTRAINTS`（测试钉住），**不假装已表达**。

## 映射规则

| 云端字段 | schema 字段 | 说明 |
|---|---|---|
| `params.*.type == "select"` | `control: "enum"` | 第一段只翻译 select；其他类型响亮失败（不造假控件） |
| `params.*.label`（i18n key） | `label` | 查中文表；未知 key 回退末段 + warning |
| `params.*.options` | `options` | `{value, label}`；label 用产品层翻译表，缺省回退 value |
| `params.*.default` | `default` | 原样透传 |
| `hiddenParamsByImageMode` | `visibleWhen` | 单一模式 → `notEquals`；多模式/引用不存在 → 留痕 |
| `paramConstraints` | —— | 选项级禁用，v1 表达不了 ⇒ `UNREPRESENTED_CLOUD_CONSTRAINTS` |

## 版本

`version` 由 `param_schema` 统一给 `1`。以后云端条目新增字段：要么走本适配器加映射
（并评估是否 bump schema 版本），要么明确记进 `UNREPRESENTED_*`——**不许静默忽略**。
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, NoReturn

from canvas.model_registries import VIDEO_MODELS
from canvas.param_schema import (
    CONTROL_ENUM,
    ParamSchema,
    ParamSchemaError,
    ParamSchemaView,
    build_param_schema_view,
    parse_param_schema_block,
    validate_param_schema_group,
)
from canvas.value_semantics import trim_text

logger = logging.getLogger(__name__)

CLOUD_MODEL_ID: Final = "MiniMax-H3-Max"
SOURCE_PREFIX: Final = "cloud:"
#: 云端参数没有 manifest 的 group/advanced 声明；薄适配器先全部放主区。
DEFAULT_GROUP: Final = "basic"

#: 参数标签的中文表（`canvas.params.*` 是 i18n key，不是给人看的字）。
_PARAM_LABELS: Final = {
    "canvas.params.imageMode": "图像模式",
    "canvas.params.ratio": "宽高比",
    "canvas.params.resolution": "分辨率",
    "canvas.params.duration": "时长",
    "canvas.params.promptExpansion": "提示词扩写",
}

#: 选项值的中文表。表里没有的**原样当标签**（值本身通常就是人可读的 `768P` / `16:9` /
#: `5`）——不编造翻译。`disabled` 在这里是 `prompt_expansion_mode` 的取值。
_OPTION_LABELS: Final = {
    "reference": "参考",
    "first-last-frame": "首尾帧",
    "text-to-video": "文生视频",
    "adaptive": "自适应",
    "disabled": "关闭",
    "balanced": "均衡",
    "quality": "高质量",
}


@dataclass(frozen=True)
class UnrepresentedCloudConstraint:
    """一条**v1 schema 表达不了**的云端约束（留痕，不假装已表达）。"""

    model_id: str
    kind: str
    param: str
    when: Mapping[str, Any]
    disabled_options: tuple[str, ...]
    reason: str


def _fail(message: str) -> NoReturn:
    """先记日志再抛（工程规范第 7 条：禁止静默失败）。

    本模块是作者侧适配器，失败的下一站是加载/测试而不是终端用户；但错误仍然要
    留痕——否则"云端样本为什么没出来"只剩一条没有上下文的异常。
    """
    logger.error(message)
    raise ParamSchemaError(message)


def _find_model(model_id: str) -> Mapping[str, Any]:
    matches = [
        entry
        for entry in VIDEO_MODELS
        if isinstance(entry, Mapping) and entry.get("id") == model_id
    ]
    if len(matches) != 1:
        _fail(
            f"云端名册里 {model_id!r} 必须恰好一条（实际 {len(matches)} 条）——"
            "薄适配器按 id 取真实条目，取不到/取到多条都说明名册或 id 写错了。"
        )
    return matches[0]


def _translate_label(raw_label: Any) -> str:
    """i18n key → 中文标签；非 i18n 键原样；未知 key 回退末段并 warning。"""
    if not isinstance(raw_label, str) or trim_text(raw_label) == "":
        _fail(f"云端参数标签必须是非空字符串（实际 {raw_label!r}）")
    if not raw_label.startswith("canvas.params."):
        return raw_label
    translated = _PARAM_LABELS.get(raw_label)
    if translated is not None:
        return translated
    fallback = raw_label.rsplit(".", 1)[-1]
    if fallback == "":
        _fail(f"云端 i18n 键没有可回退的末段：{raw_label!r}")
    logger.warning(
        "云端参数标签 %r 没有中文翻译，回退末段 %r（不会把 canvas.params.* 上屏）",
        raw_label,
        fallback,
    )
    return fallback


def _option_label(value: str) -> str:
    return _OPTION_LABELS.get(value, value)


def _hidden_modes_by_param(entry: Mapping[str, Any]) -> dict[str, list[str]]:
    """`hiddenParamsByImageMode` → 参数名 → 隐藏它的模式列表（保留声明顺序）。"""
    hidden = entry.get("hiddenParamsByImageMode")
    if hidden is None:
        return {}
    if not isinstance(hidden, Mapping):
        _fail(
            f"{CLOUD_MODEL_ID} 的 hiddenParamsByImageMode 必须是对象（实际 {type(hidden).__name__}）"
        )
    result: dict[str, list[str]] = {}
    for mode, names in hidden.items():
        if not isinstance(mode, str) or not isinstance(names, (list, tuple)):
            _fail(
                f"{CLOUD_MODEL_ID} 的 hiddenParamsByImageMode[{mode!r}] 必须是参数名数组"
            )
        for name in names:
            if not isinstance(name, str) or not name:
                _fail(
                    f"{CLOUD_MODEL_ID} 的 hiddenParamsByImageMode[{mode!r}] 里有非法参数名 {name!r}"
                )
            result.setdefault(name, []).append(mode)
    return result


def _visible_when_for(
    param_name: str,
    hidden_modes: Sequence[str],
    *,
    param_names: Sequence[str],
    unrepresented: list[UnrepresentedCloudConstraint],
) -> Mapping[str, Any] | None:
    """单模式隐藏 → `notEquals`；表达不了的形态记进 `unrepresented`。"""
    if not hidden_modes:
        return None
    if "image_mode" not in param_names:
        unrepresented.append(
            UnrepresentedCloudConstraint(
                model_id=CLOUD_MODEL_ID,
                kind="visibility-without-controlling-param",
                param=param_name,
                when={"param": "image_mode", "notEquals": list(hidden_modes)},
                disabled_options=(),
                reason="hiddenParamsByImageMode 存在，但 image_mode 不在可翻译参数里",
            )
        )
        return None
    if len(hidden_modes) == 1:
        return {"param": "image_mode", "notEquals": hidden_modes[0]}
    # `notEquals` 只能表达一个模式；"在这些模式里都隐藏"需要 notIn，v1 没有这一格。
    unrepresented.append(
        UnrepresentedCloudConstraint(
            model_id=CLOUD_MODEL_ID,
            kind="visibility-multi-mode",
            param=param_name,
            when={"param": "image_mode", "notEquals": list(hidden_modes)},
            disabled_options=(),
            reason="v1 visibleWhen 只能表达单一模式的 notEquals，多模式隐藏表达不了",
        )
    )
    return None


def _collect_unrepresented_constraints(
    entry: Mapping[str, Any],
) -> tuple[UnrepresentedCloudConstraint, ...]:
    """把云端条目里 v1 表达不了的约束**逐条留痕**（测试钉住，不静默忽略）。"""
    items: list[UnrepresentedCloudConstraint] = []
    constraints = entry.get("paramConstraints")
    if constraints is not None:
        if not isinstance(constraints, (list, tuple)):
            _fail(
                f"{CLOUD_MODEL_ID} 的 paramConstraints 必须是数组（实际 {type(constraints).__name__}）"
            )
        for index, constraint in enumerate(constraints):
            if not isinstance(constraint, Mapping):
                _fail(
                    f"{CLOUD_MODEL_ID} 的第 {index} 条 paramConstraints 不是对象"
                )
            condition = constraint.get("if")
            disable = constraint.get("disable")
            if not isinstance(condition, Mapping) or not isinstance(disable, Mapping):
                _fail(
                    f"{CLOUD_MODEL_ID} 的第 {index} 条 paramConstraints 必须带 if/disable 两个对象"
                )
            disabled_options = disable.get("options")
            if not isinstance(disabled_options, (list, tuple)):
                _fail(
                    f"{CLOUD_MODEL_ID} 的第 {index} 条 paramConstraints 的 disable.options 必须是数组"
                )
            disabled_param = disable.get("param")
            if not isinstance(disabled_param, str) or trim_text(disabled_param) == "":
                _fail(
                    f"{CLOUD_MODEL_ID} 的第 {index} 条 paramConstraints 的 disable.param 必须是非空字符串"
                )
            items.append(
                UnrepresentedCloudConstraint(
                    model_id=CLOUD_MODEL_ID,
                    kind="option-disable",
                    param=disabled_param,
                    when=dict(condition),
                    disabled_options=tuple(str(option) for option in disabled_options),
                    reason=(
                        "v1 visibleWhen 只能表达整参可见性；"
                        "「某条件下禁用某些选项」没有表达位"
                    ),
                )
            )

    params = entry.get("params")
    if not isinstance(params, Mapping):
        _fail(f"{CLOUD_MODEL_ID} 的 params 必须是对象")
    hidden_by_param = _hidden_modes_by_param(entry)
    for name, modes in hidden_by_param.items():
        if name not in params:
            items.append(
                UnrepresentedCloudConstraint(
                    model_id=CLOUD_MODEL_ID,
                    kind="hidden-param-without-schema",
                    param=name,
                    when={"param": "image_mode", "notEquals": list(modes)},
                    disabled_options=(),
                    reason="hiddenParamsByImageMode 指向的参数不在可翻译参数里",
                )
            )
    return tuple(items)


def _model_schema_blocks(
    entry: Mapping[str, Any],
) -> tuple[dict[str, ParamSchema], tuple[UnrepresentedCloudConstraint, ...]]:
    """云端条目 → `(参数名 → ParamSchema, 不可表达约束)`。

    走 `parse_param_schema_block` 而不是手搓 dataclass：**翻译层与本地适配器过同一道
    严格校验**，两边形状不可能漂开。
    """
    params = entry.get("params")
    if not isinstance(params, Mapping) or not params:
        _fail(f"{CLOUD_MODEL_ID} 的 params 必须是非空对象")
    param_names = list(params)
    hidden_by_param = _hidden_modes_by_param(entry)
    unrepresented: list[UnrepresentedCloudConstraint] = []
    schemas: dict[str, ParamSchema] = {}
    for index, (name, raw) in enumerate(params.items()):
        where = f"云端 {CLOUD_MODEL_ID} 的参数 {name!r}"
        if not isinstance(raw, Mapping):
            _fail(f"{where} 必须是对象（实际 {type(raw).__name__}）")
        control = raw.get("type")
        if control != "select":
            # 第一段只翻译 select。其他类型没有真实样本，硬编一个映射就是造假控件。
            _fail(
                f"{where} 的 type={control!r} 第一段没有翻译规则"
                "（薄适配器只翻译 select；要支持新类型请先补真实样本与契约测试）"
            )
        options = raw.get("options")
        if not isinstance(options, (list, tuple)) or not options:
            _fail(f"{where} 的 options 必须是非空数组")
        block: dict[str, Any] = {
            "label": _translate_label(raw.get("label")),
            "control": CONTROL_ENUM,
            "default": raw.get("default"),
            "options": [
                {"value": option, "label": _option_label(option)}
                for option in options
            ],
            "group": DEFAULT_GROUP,
            "order": index,
            "advanced": False,
            "unit": "",
            "help": "",
            "required": False,
        }
        visible = _visible_when_for(
            name,
            hidden_by_param.get(name, []),
            param_names=param_names,
            unrepresented=unrepresented,
        )
        if visible is not None:
            block["visibleWhen"] = visible
        schemas[name] = parse_param_schema_block(
            block,
            where=where,
            declaration_order=index,
        )

    unrepresented.extend(_collect_unrepresented_constraints(entry))
    return schemas, tuple(unrepresented)


#: 真实云条目里 v1 **表达不了**的约束（测试逐条钉住；新增模型/约束时这张表要跟着长）。
_ENTRY: Final = _find_model(CLOUD_MODEL_ID)
_CLOUD_SCHEMAS, UNREPRESENTED_CLOUD_CONSTRAINTS = _model_schema_blocks(_ENTRY)


def build_cloud_param_schema_view(
    model_id: str = CLOUD_MODEL_ID,
) -> ParamSchemaView:
    """产出与本地适配器**同一形状**的云端参数视图（纯函数，不接执行）。"""
    if model_id == CLOUD_MODEL_ID:
        schemas = _CLOUD_SCHEMAS
    else:
        entry = _find_model(model_id)
        schemas, _ = _model_schema_blocks(entry)
    validate_param_schema_group(schemas, subject=f"云端模型 {model_id}")
    return build_param_schema_view(
        schemas,
        source=f"{SOURCE_PREFIX}{model_id}",
        randomize_seed_param=None,
    )


__all__ = [
    "CLOUD_MODEL_ID",
    "SOURCE_PREFIX",
    "UNREPRESENTED_CLOUD_CONSTRAINTS",
    "UnrepresentedCloudConstraint",
    "build_cloud_param_schema_view",
]
