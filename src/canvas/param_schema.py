r"""产品层参数 schema —— 解析 / 严格校验 / 视图构建 / 剥绑定（P-461-B 第一段）。

## 这一层为什么存在

画布界面只该认**产品层参数**（逻辑名 / 标签 / 控件类型 / 范围 / 默认 / 分组 / 顺序），
不该认 ComfyUI 的节点 id、输入名或节点类型。本模块是本地 manifest 与云端名册两侧
适配器共用的那一层：把作者写的 `schema` 块变成**固定 21 键的自足视图**，界面照着画
即可；节点绑定（`node`/`input`/`spots`/`index`）只留在 manifest，**绝不出现在视图里**。

## schema 块（manifest 侧，18 键）

```
label(必填非空) / control(必填) / default(必填)
min / max / step      —— number、seed 必填；其他 control 出现即拒收
integer               —— 仅 number 可写（缺省 false）
options               —— enum 必填非空；其他 control 只收 null（不适用）
group(缺省 basic) / order(缺省声明下标、同 manifest 唯一) / advanced(缺省 false)
unit / help(缺省 "") / required(缺省 false，只携带不强制)
visibleWhen           —— null 或 {param, equals} / {param, notEquals} 二选一；
                         被引用参数必须在本 manifest 里且带 schema
verifiedMax           —— 可选；仅 number/seed；必须在 [min,max] 内
unverifiedHint        —— 可选；非空白
display               —— v1 只收 {kind:"resolution", aspectRatioParam, multiple}
```

**未知键一律拒收**；`node`/`input`/`spots`/`index`/`class_type`/`inputs` 写进 schema
块必须报错（绑定只活在 manifest）。判据与 `engines.workflow_library._reject_unknown_keys`
同一条：漏读一个声明是**静默**的，越界值会一路提交到云端。

## 视图（API 侧，固定 21 键，顺序也是契约）

```
label, control, default, min, max, step, integer, options, group, order,
advanced, unit, help, required, visibleWhen, verifiedMax, unverifiedHint,
display, randomizePerRun, mediaKind, maxItems
```

不适用给 `null` / `false`。`randomizePerRun` 由 manifest 的 `randomize_seed` 决定
（只落在被宣告的那个种子参数上）；`mediaKind` / `maxItems` 第一段没有消费者，固定
`null`——**留着是因为键表固定**，不是"以后可能需要"的钩子（前端按固定键解析）。

★ **`seed` 的 `default` 在视图里是十进制整数字符串**（如 `"0"`），manifest 侧仍写整数：
卡链 `data.params` 全是字符串、`read_string_record` 只收字符串；视图给整数会让 seed
在提交时被静默丢掉。只有视图边界换表示，解析/执行边界不变。

## `visibleWhen` 的边界（v1，只隐藏）

`visibleWhen` **只表达界面可见性**：条件不满足时隐藏控件，**不阻止提交**，也**不与
目标参数的取值域做交叉校验**（写错的操作数只会让控件永不出现/永远出现，不会报错）。
执行边界仍只由 `min`/`max`（number/seed）与 `options`（enum）决定；后端注入不读
`visibleWhen`。第二段若要做条件必填/条件禁用选项，另起契约，不在这里偷偷加码。

## 版本规则（以后加字段怎么办）

- manifest 顶层 `param_schema_version` 只收 `int 1`；`2` / `true` / `"1"` 一律加载期
  拒收（`WorkflowLibraryError` → 路由 500）。
- 视图信封带 `version` / `source`。**加字段＝bump version**；不 bump 就只能加可选字段、
  且消费方必须容忍/忽略未知键。API 返回非 1 的版本时前端降级不崩（C5 前端面），
  API v1 里的未知 `control` 只读展示——后端照收照传，不造假控件。
- `source` 示例：本地 `manifest:h3_t2v`，云端 `cloud:MiniMax-H3-Max`。

## `step` 的边界（别把它当值网格）

`step` 只表达**控件粒度**；执行边界只有 `min`/`max`（enum 是 `options` 的值集）。
0.92 / 2.07 不是 0.1 的整数倍，但它们是合法值——后端与视图都不按 step 取整/夹取。
"""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, NoReturn

from canvas.value_semantics import trim_text

logger = logging.getLogger(__name__)

# ── 版本与控件族 ────────────────────────────────────────────────────────

PARAM_SCHEMA_VERSION: Final = 1

CONTROL_NUMBER: Final = "number"
CONTROL_ENUM: Final = "enum"
CONTROL_BOOLEAN: Final = "boolean"
CONTROL_TEXT: Final = "text"
CONTROL_SEED: Final = "seed"
CONTROL_MEDIA: Final = "media"

DEFAULT_GROUP: Final = "basic"

DISPLAY_KIND_RESOLUTION: Final = "resolution"
VISIBLE_WHEN_EQUALS: Final = "equals"
VISIBLE_WHEN_NOT_EQUALS: Final = "notEquals"

# ── 两份键表（顺序都是契约）────────────────────────────────────────────

PARAM_SCHEMA_KEYS: Final = (
    "label",
    "control",
    "default",
    "min",
    "max",
    "step",
    "integer",
    "options",
    "group",
    "order",
    "advanced",
    "unit",
    "help",
    "required",
    "visibleWhen",
    "verifiedMax",
    "unverifiedHint",
    "display",
)

PARAM_VIEW_KEYS: Final = (
    "label",
    "control",
    "default",
    "min",
    "max",
    "step",
    "integer",
    "options",
    "group",
    "order",
    "advanced",
    "unit",
    "help",
    "required",
    "visibleWhen",
    "verifiedMax",
    "unverifiedHint",
    "display",
    "randomizePerRun",
    "mediaKind",
    "maxItems",
)

#: 绑定/节点内部形状。这些名字出现在 schema 块或视图里都必须是错误——
#: 界面拿到它们就等于把 ComfyUI 的内部结构漏到了产品层。
BINDING_KEYS: Final = (
    "node",
    "input",
    "spots",
    "index",
    "class_type",
    "inputs",
)

_OPTION_KEYS: Final = ("value", "label", "disabled")
_DISPLAY_KEYS: Final = ("kind", "aspectRatioParam", "multiple")
_VISIBLE_WHEN_KEYS: Final = frozenset({"param", "equals", "notEquals"})
_RESOLUTION_DISPLAY_REQUIRED: Final = frozenset(_DISPLAY_KEYS)


class ParamSchemaError(ValueError):
    """参数 schema 不合格 / 视图不合格。**响亮失败**：调用方映射成 500 或拒载。

    与 `WorkflowLibraryError` 同族（都是"值不对"），但本模块**不认识**引擎层——
    引擎层在解析 manifest 时把本错误收成自己的 `WorkflowLibraryError`（并记日志）。
    """


@dataclass(frozen=True)
class ParamOption:
    """枚举的一档。`value` 是注入工作流/云端的那一格（不做改写），`label` 是给人看的。"""

    value: str
    label: str
    disabled: bool = False


@dataclass(frozen=True)
class VisibleWhen:
    """整参可见性条件：`{param, equals}` 或 `{param, notEquals}`。"""

    param: str
    operator: str
    value: Any


@dataclass(frozen=True)
class DisplaySpec:
    """展示派生声明（v1 只有分辨率）。`multiple` 是节点真公式的取整步长。"""

    kind: str
    aspect_ratio_param: str
    multiple: int


@dataclass(frozen=True)
class ParamSchema:
    """一个参数的**产品层说明**（从 manifest 的 `schema` 块解析而来，不含绑定）。"""

    label: str
    control: str
    default: Any
    minimum: float | None
    maximum: float | None
    step: float | None
    integer: bool
    options: tuple[ParamOption, ...] | None
    group: str
    order: int
    advanced: bool
    unit: str
    help: str
    required: bool
    visible_when: VisibleWhen | None
    verified_max: float | None
    unverified_hint: str | None
    display: DisplaySpec | None


@dataclass(frozen=True)
class ParamSchemaView:
    """API 行尾的 `paramSchema` 信封：`{version, source, params}`。"""

    version: int
    source: str
    params: Mapping[str, Mapping[str, Any]]

    def to_api_dict(self) -> dict[str, Any]:
        # 每个参数再拷一层：`WorkflowViewRow` 是 frozen，但里面的 dict 可变；
        # 不拷贝等于把"改了一行"扩散成"改了所有引用它的地方"。
        return {
            "version": self.version,
            "source": self.source,
            "params": {
                name: dict(param) for name, param in self.params.items()
            },
        }


# ── 解析：manifest 的 schema 块 ────────────────────────────────────────


def parse_param_schema_block(
    raw: Any,
    *,
    where: str,
    declaration_order: int,
) -> ParamSchema:
    """把 manifest 里一个 `schema` 块解析成 `ParamSchema`（每格都是外部输入）。

    `declaration_order`＝这个参数在 `params` 里的声明下标（`order` 缺省值）。
    """
    if not isinstance(raw, Mapping):
        _fail(
            f"{where} 必须是对象，实际是 {type(raw).__name__}——"
            "参数说明写成 `\"schema\": {...}`，与 node/input 绑定同级。"
        )
    if (
        isinstance(declaration_order, bool)
        or not isinstance(declaration_order, int)
        or declaration_order < 0
    ):
        _fail(f"{where} 的 declaration_order 必须是非负整数（实际 {declaration_order!r}）")
    _reject_unknown_keys(raw, where=where)

    label = _required_non_blank_text(raw, "label", where=where)
    control = _required_non_blank_text(raw, "control", where=where)
    if "default" not in raw:
        _fail(
            f"{where} 缺 default——控件必须给一个缺省值；"
            "没有缺省值，界面没法画出「用户还没动过」的状态。"
        )
    default = raw["default"]

    group = _optional_non_blank_text(raw, "group", default=DEFAULT_GROUP, where=where)
    order = _optional_order(raw, default=declaration_order, where=where)
    advanced = _optional_bool(raw, "advanced", default=False, where=where)
    unit = _optional_text(raw, "unit", default="", where=where)
    help_text = _optional_text(raw, "help", default="", where=where)
    required = _optional_bool(raw, "required", default=False, where=where)
    visible_when = _parse_visible_when(raw.get("visibleWhen"), where=where)
    display = _parse_display(raw.get("display"), where=where)
    unverified_hint = _optional_unverified_hint(raw, where=where)

    if control in (CONTROL_NUMBER, CONTROL_SEED):
        minimum = _required_number(raw, "min", where=where)
        maximum = _required_number(raw, "max", where=where)
        step = _required_number(raw, "step", where=where)
        if minimum > maximum:
            _fail(
                f"{where} 的 min={minimum!r} 大于 max={maximum!r}——"
                "闭区间画不出任何值。"
            )
        if step <= 0:
            _fail(f"{where} 的 step 必须大于 0（实际 {step!r}）——步长为 0 的控件动不了。")
        if raw.get("options") is not None:
            _fail(
                f"{where} 是 {control} 控件，options 只能写 null（不适用）；"
                "枚举值请用 control: enum。"
            )
        integer = False
        if control == CONTROL_NUMBER:
            integer = _optional_bool(raw, "integer", default=False, where=where)
        elif "integer" in raw:
            _fail(
                f"{where} 的 integer 只对 number 控件有意义；seed 天生是整数，"
                "不写这一格。"
            )
        _require_default_in_range(
            default, minimum=minimum, maximum=maximum, control=control, where=where
        )
        if control == CONTROL_NUMBER and integer and not _is_integral_number(default):
            # Why 加载期拦：integer 控件只收整数，缺省却是小数 ⇒ 界面一打开就
            # 显示一个自己不允许提交的值（或控件当场改写它），两种都是撒谎。
            _fail(
                f"{where} 的 integer=true，default 必须是整数（实际 {default!r}）"
                "——整数控件的缺省值不能带小数。"
            )
        verified_max = _optional_number(raw, "verifiedMax", where=where)
        if verified_max is not None and not (minimum <= verified_max <= maximum):
            _fail(
                f"{where} 的 verifiedMax={verified_max!r} 不在 "
                f"[{minimum!r}, {maximum!r}] 内——它必须是一个真的可达边界。"
            )
        options: tuple[ParamOption, ...] | None = None
    else:
        for key in ("min", "max", "step"):
            if key in raw:
                _fail(
                    f"{where} 的 {key} 只对 number/seed 控件有意义；"
                    f"control={control!r} 不适用这一格（要边界请改用 number/seed）。"
                )
        if "integer" in raw:
            _fail(f"{where} 的 integer 只对 number 控件有意义。")
        if raw.get("verifiedMax") is not None:
            _fail(f"{where} 的 verifiedMax 只对 number/seed 控件有意义。")
        minimum = maximum = step = None
        integer = False
        verified_max = None
        options = None
        if control == CONTROL_ENUM:
            options = _parse_options(raw.get("options"), where=where)
            _require_default_in_options(default, options, where=where)
        else:
            if raw.get("options") is not None:
                _fail(
                    f"{where} 的 options 只对 enum 控件有意义；"
                    f"control={control!r} 只能写 null。"
                )
            _require_default_by_control(default, control=control, where=where)

    return ParamSchema(
        label=label,
        control=control,
        default=default,
        minimum=minimum,
        maximum=maximum,
        step=step,
        integer=integer,
        options=options,
        group=group,
        order=order,
        advanced=advanced,
        unit=unit,
        help=help_text,
        required=required,
        visible_when=visible_when,
        verified_max=verified_max,
        unverified_hint=unverified_hint,
        display=display,
    )


def validate_param_schema_group(
    schemas: Mapping[str, ParamSchema], *, subject: str
) -> None:
    """跨参数校验：`order` 唯一、`visibleWhen` 引用存在、`display` 引用是枚举。

    Why 必须在一份 manifest **全部解析完**之后跑：`visibleWhen` / `display` 指向
    另一个参数，单条解析时看不到它。漏掉这一道，界面会拿到一个永远等不到条件的
    控件，或者一个指向不存在参数的派生显示（静默出错）。
    """
    if not isinstance(schemas, Mapping):
        _fail(f"{subject} 的参数 schema 集合必须是对象，实际是 {type(schemas).__name__}")
    orders: dict[int, str] = {}
    for name, schema in schemas.items():
        if not isinstance(name, str) or trim_text(name) == "":
            _fail(f"{subject} 有非字符串/空参数名：{name!r}")
        if not isinstance(schema, ParamSchema):
            _fail(f"{subject} 的参数 {name!r} 不是 ParamSchema（实际 {type(schema).__name__}）")
        previous = orders.get(schema.order)
        if previous is not None:
            _fail(
                f"{subject} 的参数 {previous!r} 与 {name!r} 的 order 都是 "
                f"{schema.order}——同一 manifest 里 order 必须唯一，否则渲染顺序没有答案。"
            )
        orders[schema.order] = name

    for name, schema in schemas.items():
        condition = schema.visible_when
        if condition is not None and condition.param not in schemas:
            _fail(
                f"{subject} 的参数 {name!r} 的 visibleWhen 引用了 {condition.param!r}，"
                "但它不在本 manifest 的参数 schema 里——条件永远等不到，控件会永远隐藏。"
            )
        display = schema.display
        if display is not None:
            target = schemas.get(display.aspect_ratio_param)
            if target is None:
                _fail(
                    f"{subject} 的参数 {name!r} 的 display 引用了 "
                    f"{display.aspect_ratio_param!r}，但它不在本 manifest 的参数 schema 里。"
                )
            if target.control != CONTROL_ENUM:
                _fail(
                    f"{subject} 的参数 {name!r} 的 display.aspectRatioParam="
                    f"{display.aspect_ratio_param!r} 必须是 enum 控件（实际 "
                    f"{target.control!r}）——分辨率派生要按宽高比取值。"
                )


# ── 视图构建（剥绑定）──────────────────────────────────────────────────


def build_param_schema_view(
    schemas: Mapping[str, ParamSchema],
    *,
    source: str,
    randomize_seed_param: str | None = None,
) -> ParamSchemaView:
    """把一组 `ParamSchema` 变成固定 21 键的 API 视图。

    - 参数按 `order` 升序出现（顺序本身是自足性的一部分）；
    - 绑定键从不进视图——视图是从 `ParamSchema` 字段**重新构建**的，不是把 manifest
      的 schema 块原样拷贝；
    - 构建完立刻过 `validate_param_schema_view`，两个适配器产出的形状由此同一。
    """
    if not isinstance(source, str) or trim_text(source) == "":
        _fail("参数 schema 视图的 source 必须是非空字符串（说明这份说明从哪来）")
    if not isinstance(schemas, Mapping):
        _fail(f"参数 schema 集合必须是对象，实际是 {type(schemas).__name__}")
    for name, schema in schemas.items():
        if not isinstance(name, str) or trim_text(name) == "":
            _fail(f"参数 schema 集合里有非字符串/空参数名：{name!r}")
        if not isinstance(schema, ParamSchema):
            _fail(f"参数 {name!r} 不是 ParamSchema（实际 {type(schema).__name__}）")

    ordered = sorted(schemas.items(), key=lambda item: (item[1].order, item[0]))
    params: dict[str, Mapping[str, Any]] = {
        name: _param_view(schema, randomize_per_run=(name == randomize_seed_param))
        for name, schema in ordered
    }
    view = ParamSchemaView(version=PARAM_SCHEMA_VERSION, source=source, params=params)
    validate_param_schema_view(view.to_api_dict(), subject=f"参数 schema 视图 {source}")
    return view


def empty_param_schema_view(*, source: str) -> ParamSchemaView:
    """空视图工具（`params: {}`）。

    ★ 路由**不使用**它：没有 schema 的行**不带空信封**（硬约束 1，前端按 presence
    判断）。留着它是给测试与作者侧"明确表达没有参数"的场景。
    """
    if not isinstance(source, str) or trim_text(source) == "":
        _fail("空参数 schema 视图的 source 必须是非空字符串")
    return ParamSchemaView(version=PARAM_SCHEMA_VERSION, source=source, params={})


def _view_default(schema: ParamSchema) -> Any:
    """API 视图里的 `default`；`seed` 一律输出**十进制整数字符串**。

    Why：卡链把 `data.params` 的值**一律当字符串**送（`read_string_record` 只收
    字符串）。视图若给整数，前端线要么额外归一、要么在提交时把 seed 静默丢掉。
    manifest 侧仍写整数（作者写 JSON 数字更自然），只在视图边界换表示。
    """
    if schema.control == CONTROL_SEED:
        # 解析期已保证是 int（`_require_default_in_range`），这里只换表示。
        return str(schema.default)
    return schema.default


def _param_view(schema: ParamSchema, *, randomize_per_run: bool) -> Mapping[str, Any]:
    number_like = schema.control in (CONTROL_NUMBER, CONTROL_SEED)
    return {
        "label": schema.label,
        "control": schema.control,
        "default": _view_default(schema),
        "min": schema.minimum if number_like else None,
        "max": schema.maximum if number_like else None,
        "step": schema.step if number_like else None,
        "integer": schema.integer if schema.control == CONTROL_NUMBER else False,
        "options": (
            [
                {
                    "value": option.value,
                    "label": option.label,
                    "disabled": option.disabled,
                }
                for option in schema.options
            ]
            if schema.options is not None
            else None
        ),
        "group": schema.group,
        "order": schema.order,
        "advanced": schema.advanced,
        "unit": schema.unit,
        "help": schema.help,
        "required": schema.required,
        "visibleWhen": (
            None
            if schema.visible_when is None
            else {
                "param": schema.visible_when.param,
                schema.visible_when.operator: schema.visible_when.value,
            }
        ),
        "verifiedMax": schema.verified_max if number_like else None,
        "unverifiedHint": schema.unverified_hint,
        "display": (
            None
            if schema.display is None
            else {
                "kind": schema.display.kind,
                "aspectRatioParam": schema.display.aspect_ratio_param,
                "multiple": schema.display.multiple,
            }
        ),
        "randomizePerRun": randomize_per_run,
        "mediaKind": None,
        "maxItems": None,
    }


# ── 视图校验（两个适配器共用）─────────────────────────────────────────


def validate_param_schema_view(view: Any, *, subject: str) -> None:
    """校验一份视图形状；**本地与云端适配器共用这一把尺**。

    严格到键序：视图是线上契约（dict 保插入序、`JSONResponse` 不重排），
    乱序与缺键一样会让前端解析漂移。未知键一律拒收。
    """
    if not isinstance(view, Mapping):
        _fail(f"{subject} 必须是一个对象，实际是 {type(view).__name__}")
    if tuple(view.keys()) != ("version", "source", "params"):
        _fail(
            f"{subject} 的外层必须是且只能是 version/source/params（顺序固定），"
            f"实际 {list(view.keys())}"
        )
    version = view["version"]
    if isinstance(version, bool) or version != PARAM_SCHEMA_VERSION:
        _fail(
            f"{subject} 的 version 必须是 {PARAM_SCHEMA_VERSION}（实际 {version!r}）——"
            "版本不对请走降级，不要按旧规则解释新视图。"
        )
    source = view["source"]
    if not isinstance(source, str) or trim_text(source) == "":
        _fail(f"{subject} 的 source 必须是非空字符串（实际 {source!r}）")
    params = view["params"]
    if not isinstance(params, Mapping):
        _fail(f"{subject} 的 params 必须是对象（实际 {type(params).__name__}）")

    orders: dict[int, str] = {}
    for name, param in params.items():
        where = f"{subject} 的参数 {name!r}"
        if not isinstance(name, str) or trim_text(name) == "":
            _fail(f"{subject} 有非字符串/空参数名：{name!r}")
        _validate_param_view(param, where=where)
        order = param["order"]
        previous = orders.get(order)
        if previous is not None:
            _fail(
                f"{where} 与 {previous!r} 的 order 都是 {order}——视图里的渲染顺序必须唯一"
            )
        orders[order] = name

    # 跨参数：visibleWhen / display 必须指向本视图里的参数。
    for name, param in params.items():
        where = f"{subject} 的参数 {name!r}"
        condition = param["visibleWhen"]
        if condition is not None and condition["param"] not in params:
            _fail(
                f"{where} 的 visibleWhen 引用了 {condition['param']!r}，"
                "但它不在本视图的 params 里"
            )
        display = param["display"]
        if display is not None:
            target = params.get(display["aspectRatioParam"])
            if target is None:
                _fail(
                    f"{where} 的 display 引用了 {display['aspectRatioParam']!r}，"
                    "但它不在本视图的 params 里"
                )
            if target["control"] != CONTROL_ENUM:
                _fail(
                    f"{where} 的 display.aspectRatioParam 必须是 enum 控件（实际 "
                    f"{target['control']!r}）"
                )


def _validate_param_view(param: Any, *, where: str) -> None:
    if not isinstance(param, Mapping):
        _fail(f"{where} 必须是对象（实际 {type(param).__name__}）")
    if tuple(param.keys()) != PARAM_VIEW_KEYS:
        unknown = [key for key in param if key not in PARAM_VIEW_KEYS]
        missing = [key for key in PARAM_VIEW_KEYS if key not in param]
        if unknown or missing:
            _fail(
                f"{where} 的键集不合格：多出 {unknown}、缺少 {missing}——"
                f"视图固定 {len(PARAM_VIEW_KEYS)} 键。"
            )
        _fail(f"{where} 的键顺序不合格——视图键序是线上契约。")

    label = param["label"]
    if not isinstance(label, str) or trim_text(label) == "":
        _fail(f"{where} 的 label 必须是非空字符串（实际 {label!r}）")
    control = param["control"]
    if not isinstance(control, str) or trim_text(control) == "":
        _fail(f"{where} 的 control 必须是非空字符串（实际 {control!r}）")

    group = param["group"]
    if not isinstance(group, str) or trim_text(group) == "":
        _fail(f"{where} 的 group 必须是非空字符串（实际 {group!r}）")
    order = param["order"]
    if isinstance(order, bool) or not isinstance(order, int) or order < 0:
        _fail(f"{where} 的 order 必须是非负整数（实际 {order!r}）")
    for key in ("advanced", "required", "randomizePerRun"):
        if not isinstance(param[key], bool):
            _fail(f"{where} 的 {key} 必须是布尔（实际 {param[key]!r}）")
    for key in ("unit", "help"):
        if not isinstance(param[key], str):
            _fail(f"{where} 的 {key} 必须是字符串（实际 {param[key]!r}）")
    if param["mediaKind"] is not None:
        _fail(f"{where} 的 mediaKind 在第一段固定为 null（实际 {param['mediaKind']!r}）")
    if param["maxItems"] is not None:
        _fail(f"{where} 的 maxItems 在第一段固定为 null（实际 {param['maxItems']!r}）")

    hint = param["unverifiedHint"]
    if hint is not None and (not isinstance(hint, str) or trim_text(hint) == ""):
        _fail(f"{where} 的 unverifiedHint 必须是非空字符串或 null（实际 {hint!r}）")

    visible = param["visibleWhen"]
    if visible is not None:
        _validate_visible_when_view(visible, where=where)
    display = param["display"]
    if display is not None:
        _validate_display_view(display, where=where)

    number_like = control in (CONTROL_NUMBER, CONTROL_SEED)
    for key in ("min", "max", "step"):
        value = param[key]
        if number_like:
            _require_finite_number_value(value, f"{where} 的 {key}")
        elif value is not None:
            _fail(f"{where} 的 {key} 只对 number/seed 有意义，这里必须是 null")
    if param["integer"] is not False and control != CONTROL_NUMBER:
        _fail(f"{where} 的 integer 只对 number 控件可为 true")
    if not isinstance(param["integer"], bool):
        _fail(f"{where} 的 integer 必须是布尔（实际 {param['integer']!r}）")

    options = param["options"]
    if control == CONTROL_ENUM:
        if not isinstance(options, list) or not options:
            _fail(f"{where} 是 enum，options 必须是非空数组")
        values: list[str] = []
        for index, option in enumerate(options):
            if not isinstance(option, Mapping) or tuple(option.keys()) != _OPTION_KEYS:
                _fail(f"{where} 的第 {index} 个选项必须是 value/label/disabled 三键")
            if not isinstance(option["value"], str) or trim_text(option["value"]) == "":
                _fail(f"{where} 的第 {index} 个选项 value 必须是非空字符串")
            if not isinstance(option["label"], str) or trim_text(option["label"]) == "":
                _fail(f"{where} 的第 {index} 个选项 label 必须是非空字符串")
            if not isinstance(option["disabled"], bool):
                _fail(f"{where} 的第 {index} 个选项 disabled 必须是布尔")
            values.append(option["value"])
        if len(set(values)) != len(values):
            _fail(f"{where} 的 options 有重复 value")
        default = param["default"]
        enabled = [
            option["value"] for option in options if option["disabled"] is not True
        ]
        if default not in enabled:
            _fail(
                f"{where} 的 default={default!r} 不在可用选项里"
                "（不存在或落在 disabled 档）"
            )
    else:
        if options is not None:
            _fail(f"{where} 的 options 只对 enum 控件有意义，这里必须是 null")
        _require_default_by_control(default=param["default"], control=control, where=where)

    if number_like:
        minimum = param["min"]
        maximum = param["max"]
        step = param["step"]
        if minimum > maximum:
            _fail(f"{where} 的 min 大于 max")
        if step <= 0:
            _fail(f"{where} 的 step 必须大于 0（实际 {step!r}）")
        default = param["default"]
        if control == CONTROL_NUMBER:
            if not _is_finite_number(default):
                _fail(f"{where} 的 default 必须是数字（实际 {default!r}）")
            if param["integer"] is True and not _is_integral_number(default):
                _fail(
                    f"{where} 的 integer=true，default 必须是整数（实际 {default!r}）"
                )
            comparable_default: int | float = default
        else:
            decimal_default = parse_decimal_integer_text(default)
            if decimal_default is None:
                _fail(
                    f"{where} 的 seed default 必须是十进制整数字符串（实际 {default!r}）"
                    "——卡链只收字符串；视图给整数会在提交时被静默丢掉。"
                )
            comparable_default = decimal_default
        if not (minimum <= comparable_default <= maximum):
            _fail(
                f"{where} 的 default={default!r} 不在 [{minimum!r}, {maximum!r}] 内"
            )
        verified = param["verifiedMax"]
        if verified is not None:
            if not _is_finite_number(verified):
                _fail(f"{where} 的 verifiedMax 必须是数字或 null")
            if not (minimum <= verified <= maximum):
                _fail(f"{where} 的 verifiedMax 不在 [min,max] 内")
    elif param["verifiedMax"] is not None:
        _fail(f"{where} 的 verifiedMax 只对 number/seed 有意义，这里必须是 null")


def _validate_visible_when_view(value: Any, *, where: str) -> None:
    if not isinstance(value, Mapping):
        _fail(f"{where} 的 visibleWhen 必须是对象或 null")
    keys = set(value)
    if keys == {"param", VISIBLE_WHEN_EQUALS}:
        pass
    elif keys == {"param", VISIBLE_WHEN_NOT_EQUALS}:
        pass
    else:
        _fail(
            f"{where} 的 visibleWhen 必须恰好是 "
            "{param, equals} 或 {param, notEquals} 二选一"
        )
    parameter = value["param"]
    if not isinstance(parameter, str) or trim_text(parameter) == "":
        _fail(f"{where} 的 visibleWhen.param 必须是非空字符串")
    operator = next(iter(keys - {"param"}))
    _require_scalar_operand(value[operator], where=f"{where} 的 visibleWhen.{operator}")


def _validate_display_view(value: Any, *, where: str) -> None:
    if not isinstance(value, Mapping):
        _fail(f"{where} 的 display 必须是对象或 null")
    if set(value) != _RESOLUTION_DISPLAY_REQUIRED:
        _fail(
            f"{where} 的 display 必须恰好是 kind/aspectRatioParam/multiple 三键"
            f"（实际 {sorted(value)}）"
        )
    if value["kind"] != DISPLAY_KIND_RESOLUTION:
        _fail(f"{where} 的 display.kind 第一段只收 {DISPLAY_KIND_RESOLUTION!r}")
    aspect = value["aspectRatioParam"]
    if not isinstance(aspect, str) or trim_text(aspect) == "":
        _fail(f"{where} 的 display.aspectRatioParam 必须是非空字符串")
    multiple = value["multiple"]
    if isinstance(multiple, bool) or not isinstance(multiple, int) or multiple <= 0:
        _fail(f"{where} 的 display.multiple 必须是正整数（实际 {multiple!r}）")


# ── 解析辅助 ────────────────────────────────────────────────────────────


def _reject_unknown_keys(raw: Mapping[str, Any], *, where: str) -> None:
    unknown = [key for key in raw if key not in PARAM_SCHEMA_KEYS]
    if not unknown:
        return
    bindings = [key for key in unknown if key in BINDING_KEYS]
    if bindings:
        _fail(
            f"{where} 里出现了绑定/节点内部键 {bindings}——绑定只写在 manifest 的参数"
            "条目上（与 schema 同级：node/input/spots/index），不能写进 schema 块；"
            "schema 是产品层说明，界面会原样读到它。"
        )
    _fail(
        f"{where} 里有多余的键 {unknown}——这个位置只认 "
        f"{list(PARAM_SCHEMA_KEYS)}。"
        "（漏读一个声明的后果是静默的：范围/默认没声明上，越界值可能一路提交到云端。）"
    )


def _required_non_blank_text(raw: Mapping[str, Any], key: str, *, where: str) -> str:
    if key not in raw:
        _fail(f"{where} 缺 {key}")
    value = raw[key]
    if not isinstance(value, str) or trim_text(value) == "":
        _fail(f"{where} 的 {key} 必须是非空字符串，实际是 {value!r}")
    return value


def _optional_non_blank_text(
    raw: Mapping[str, Any], key: str, *, default: str, where: str
) -> str:
    if key not in raw:
        return default
    value = raw[key]
    if not isinstance(value, str) or trim_text(value) == "":
        _fail(f"{where} 的 {key} 必须是非空字符串，实际是 {value!r}")
    return value


def _optional_text(
    raw: Mapping[str, Any], key: str, *, default: str, where: str
) -> str:
    if key not in raw:
        return default
    value = raw[key]
    if not isinstance(value, str):
        _fail(f"{where} 的 {key} 必须是字符串，实际是 {value!r}")
    return value


def _optional_bool(
    raw: Mapping[str, Any], key: str, *, default: bool, where: str
) -> bool:
    if key not in raw:
        return default
    value = raw[key]
    if not isinstance(value, bool):
        _fail(
            f"{where} 的 {key} 必须是布尔（true / false），实际是 {value!r}"
            "——JSON 的 1 / 0 不是布尔。"
        )
    return value


def _optional_order(raw: Mapping[str, Any], *, default: int, where: str) -> int:
    if "order" not in raw:
        return default
    value = raw["order"]
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        _fail(f"{where} 的 order 必须是非负整数，实际是 {value!r}")
    return value


def _optional_unverified_hint(
    raw: Mapping[str, Any], *, where: str
) -> str | None:
    if "unverifiedHint" not in raw or raw["unverifiedHint"] is None:
        return None
    value = raw["unverifiedHint"]
    if not isinstance(value, str) or trim_text(value) == "":
        _fail(f"{where} 的 unverifiedHint 必须是非空字符串或 null，实际是 {value!r}")
    return value


def _required_number(raw: Mapping[str, Any], key: str, *, where: str) -> float:
    if key not in raw or raw[key] is None:
        _fail(f"{where} 缺 {key}——number/seed 控件必须声明边界（min/max/step）。")
    value = raw[key]
    if not _is_finite_number(value):
        _fail(f"{where} 的 {key} 必须是有限数字，实际是 {value!r}")
    return value


def _optional_number(raw: Mapping[str, Any], key: str, *, where: str) -> float | None:
    if key not in raw or raw[key] is None:
        return None
    value = raw[key]
    if not _is_finite_number(value):
        _fail(f"{where} 的 {key} 必须是有限数字或 null，实际是 {value!r}")
    return value


def _parse_options(raw: Any, *, where: str) -> tuple[ParamOption, ...]:
    if not isinstance(raw, (list, tuple)) or isinstance(raw, str) or not raw:
        _fail(
            f"{where} 是 enum 控件，options 必须是非空数组，实际是 {raw!r}"
            "——字符串会被逐字符当成选项。"
        )
    options: list[ParamOption] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        if not isinstance(item, Mapping):
            _fail(f"{where} 的第 {index} 个选项必须是对象，实际是 {item!r}")
        unknown = [key for key in item if key not in _OPTION_KEYS]
        if unknown:
            _fail(f"{where} 的第 {index} 个选项有多余的键 {unknown}——只认 value/label/disabled")
        value = item.get("value")
        if not isinstance(value, str) or trim_text(value) == "":
            _fail(
                f"{where} 的第 {index} 个选项 value 必须是非空字符串，实际是 {value!r}"
                "——第一段的执行边界是字符串枚举（ParamSpec.allowed）。"
            )
        label = item.get("label")
        if not isinstance(label, str) or trim_text(label) == "":
            _fail(f"{where} 的第 {index} 个选项 label 必须是非空字符串，实际是 {label!r}")
        disabled = item.get("disabled", False)
        if not isinstance(disabled, bool):
            _fail(f"{where} 的第 {index} 个选项 disabled 必须是布尔，实际是 {disabled!r}")
        if value in seen:
            _fail(f"{where} 的 options 有重复 value {value!r}——同值两档，选哪档没有答案。")
        seen.add(value)
        options.append(ParamOption(value=value, label=label, disabled=disabled))
    return tuple(options)


def _require_default_by_control(default: Any, *, control: str, where: str) -> None:
    if control == CONTROL_BOOLEAN:
        if not isinstance(default, bool):
            _fail(f"{where} 是 boolean 控件，default 必须是布尔，实际是 {default!r}")
    elif control == CONTROL_TEXT:
        if not isinstance(default, str):
            _fail(f"{where} 是 text 控件，default 必须是字符串，实际是 {default!r}")
    elif control == CONTROL_MEDIA:
        if default is None:
            return
        if isinstance(default, str):
            if trim_text(default) == "":
                _fail(f"{where} 是 media 控件，default 字符串不能为空")
            return
        if isinstance(default, (list, tuple)):
            if not all(isinstance(item, str) and trim_text(item) != "" for item in default):
                _fail(f"{where} 是 media 控件，default 数组里必须全是非空字符串")
            return
        _fail(
            f"{where} 是 media 控件，default 必须是 null / 字符串 / 非空字符串数组，"
            f"实际是 {default!r}"
        )


def _require_default_in_range(
    default: Any,
    *,
    minimum: float,
    maximum: float,
    control: str,
    where: str,
) -> None:
    if control == CONTROL_SEED:
        if isinstance(default, bool) or not isinstance(default, int):
            _fail(f"{where} 是 seed 控件，default 必须是整数，实际是 {default!r}")
    else:
        if not _is_finite_number(default):
            _fail(f"{where} 的 default 必须是有限数字，实际是 {default!r}")
    if not (minimum <= default <= maximum):
        _fail(
            f"{where} 的 default={default!r} 不在 [{minimum!r}, {maximum!r}] 内"
            "——缺省值都不可达，界面一打开就是个越界值。"
        )


def _require_default_in_options(
    default: Any, options: Sequence[ParamOption], *, where: str
) -> None:
    matches = [option for option in options if option.value == default]
    if not matches:
        _fail(
            f"{where} 的 default={default!r} 不在 options 的 value 里"
            f"（现有：{[option.value for option in options]}）"
        )
    if matches[0].disabled:
        _fail(
            f"{where} 的 default={default!r} 落在 disabled 档上"
            "——禁用的值不能是缺省值。"
        )


def _parse_visible_when(raw: Any, *, where: str) -> VisibleWhen | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        _fail(f"{where} 的 visibleWhen 必须是对象或 null，实际是 {raw!r}")
    keys = set(raw)
    if not keys <= _VISIBLE_WHEN_KEYS:
        _fail(f"{where} 的 visibleWhen 带未知键 {sorted(keys - _VISIBLE_WHEN_KEYS)}")
    parameter = raw.get("param")
    if not isinstance(parameter, str) or trim_text(parameter) == "":
        _fail(f"{where} 的 visibleWhen.param 必须是非空字符串，实际是 {parameter!r}")
    has_equals = "equals" in raw
    has_not_equals = "notEquals" in raw
    if has_equals == has_not_equals:
        _fail(
            f"{where} 的 visibleWhen 必须恰好写 equals 或 notEquals 之一"
            "（两个都写/都不写都没有确定的语义）。"
        )
    operator = VISIBLE_WHEN_EQUALS if has_equals else VISIBLE_WHEN_NOT_EQUALS
    operand = raw[operator]
    _require_scalar_operand(operand, where=f"{where} 的 visibleWhen.{operator}")
    return VisibleWhen(param=parameter, operator=operator, value=operand)


def _require_scalar_operand(value: Any, *, where: str) -> None:
    if isinstance(value, str):
        return
    if isinstance(value, bool):
        return
    if _is_finite_number(value):
        return
    _fail(
        f"{where} 必须是字符串/有限数字/布尔（可比较的标量），实际是 {value!r}"
        "——数组/对象/空值/NaN 都没法与参数值比较。"
    )


def _parse_display(raw: Any, *, where: str) -> DisplaySpec | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        _fail(f"{where} 的 display 必须是对象或 null，实际是 {raw!r}")
    if set(raw) != _RESOLUTION_DISPLAY_REQUIRED:
        _fail(
            f"{where} 的 display 必须恰好是 kind/aspectRatioParam/multiple 三键"
            f"（实际 {sorted(raw)}）"
        )
    if raw["kind"] != DISPLAY_KIND_RESOLUTION:
        _fail(
            f"{where} 的 display.kind 第一段只收 {DISPLAY_KIND_RESOLUTION!r}"
            f"（实际 {raw['kind']!r}）"
        )
    aspect = raw["aspectRatioParam"]
    if not isinstance(aspect, str) or trim_text(aspect) == "":
        _fail(
            f"{where} 的 display.aspectRatioParam 必须是非空字符串，实际是 {aspect!r}"
        )
    multiple = raw["multiple"]
    if isinstance(multiple, bool) or not isinstance(multiple, int) or multiple <= 0:
        _fail(f"{where} 的 display.multiple 必须是正整数，实际是 {multiple!r}")
    return DisplaySpec(
        kind=DISPLAY_KIND_RESOLUTION,
        aspect_ratio_param=aspect,
        multiple=multiple,
    )


def parse_decimal_integer_text(value: Any) -> int | None:
    """十进制整数字符串 → int；不是「可选负号＋纯 ASCII 数字」就返回 `None`。

    Why 用 ASCII 白名单而不是 `str.isdigit()`：后者认 Unicode 数字（`"٣"` 等），
    卡链/JSON 的约定是十进制 ASCII；宽一格就会让两种"整数"在前后端各判各的。
    """
    if not isinstance(value, str) or value == "":
        return None
    digits = value[1:] if value.startswith("-") else value
    if digits == "" or any(character not in "0123456789" for character in digits):
        return None
    return int(value)


def _is_integral_number(value: Any) -> bool:
    """有限且无小数部分（布尔不算数字）；`5` 与 `5.0` 都算整数**值**。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if isinstance(value, int):
        return True
    return math.isfinite(value) and value.is_integer()


def _is_finite_number(value: Any) -> bool:
    """有限数字（布尔不算数字——JSON 的 true/false 是另一套语义）。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _require_finite_number_value(value: Any, where: str) -> None:
    if not _is_finite_number(value):
        _fail(f"{where} 必须是有限数字，实际是 {value!r}")


def _fail(message: str) -> NoReturn:
    """先记日志再抛（工程规范第 7 条：禁止静默失败）。"""
    logger.error(message)
    raise ParamSchemaError(message)


__all__ = [
    "BINDING_KEYS",
    "CONTROL_BOOLEAN",
    "CONTROL_ENUM",
    "CONTROL_MEDIA",
    "CONTROL_NUMBER",
    "CONTROL_SEED",
    "CONTROL_TEXT",
    "DEFAULT_GROUP",
    "DISPLAY_KIND_RESOLUTION",
    "PARAM_SCHEMA_KEYS",
    "PARAM_SCHEMA_VERSION",
    "PARAM_VIEW_KEYS",
    "VISIBLE_WHEN_EQUALS",
    "VISIBLE_WHEN_NOT_EQUALS",
    "DisplaySpec",
    "ParamOption",
    "ParamSchema",
    "ParamSchemaError",
    "ParamSchemaView",
    "VisibleWhen",
    "build_param_schema_view",
    "empty_param_schema_view",
    "parse_decimal_integer_text",
    "parse_param_schema_block",
    "validate_param_schema_group",
    "validate_param_schema_view",
]
