r"""产品层参数 schema 的**核心契约**（P-461-B：`src/canvas/param_schema.py`）。

只依赖 `param_schema.py` 与合成 schema，不碰引擎层/云端/真 manifest：
键表（21/18/绑定键）、解析、严格校验、数字/种子边界、enum、group/order、
visibleWhen/display、视图构建与视图校验，以及新增参数的通用自足夹具。

期望值与边界逐条落在下面的断言里，测试本身就是契约。
"""

from __future__ import annotations

import dataclasses
import json
from typing import Any, Mapping

import pytest

from canvas.param_schema import (
    BINDING_KEYS,
    CONTROL_BOOLEAN,
    CONTROL_ENUM,
    CONTROL_MEDIA,
    CONTROL_NUMBER,
    CONTROL_SEED,
    CONTROL_TEXT,
    DEFAULT_GROUP,
    DISPLAY_KIND_RESOLUTION,
    PARAM_SCHEMA_KEYS,
    PARAM_SCHEMA_VERSION,
    PARAM_VIEW_KEYS,
    VISIBLE_WHEN_EQUALS,
    VISIBLE_WHEN_NOT_EQUALS,
    ParamSchemaError,
    ParamSchemaView,
    build_param_schema_view,
    empty_param_schema_view,
    parse_param_schema_block,
    validate_param_schema_group,
    validate_param_schema_view,
)


# ── 夹具：一份合法的数字 schema（megapixels 的完整字段示例）────────────


def _number_schema(**overrides: Any) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "label": "清晰度（MP）",
        "control": "number",
        "min": 0.1,
        "max": 16,
        "step": 0.1,
        "integer": False,
        "default": 0.4,
        "options": None,
        "group": "resolution",
        "order": 20,
        "advanced": False,
        "unit": "MP",
        "help": "",
        "required": False,
        "visibleWhen": None,
        "verifiedMax": 0.4,
        "unverifiedHint": "未验证：可能显存不足/更慢",
        "display": {
            "kind": "resolution",
            "aspectRatioParam": "aspect_ratio",
            "multiple": 32,
        },
    }
    raw.update(overrides)
    return raw


def _enum_schema(**overrides: Any) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "label": "宽高比",
        "control": "enum",
        "default": "16:9 (Widescreen)",
        "options": [
            {"value": "1:1 (Square)", "label": "1:1"},
            {"value": "16:9 (Widescreen)", "label": "16:9"},
        ],
        "group": "resolution",
        "order": 10,
        "advanced": False,
        "unit": "",
        "help": "",
        "required": False,
        "visibleWhen": None,
    }
    raw.update(overrides)
    return raw


def _seed_schema(**overrides: Any) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "label": "种子",
        "control": "seed",
        "min": 0,
        "max": 2**53 - 1,
        "step": 1,
        "default": 0,
        "group": "basic",
        "order": 30,
        "advanced": False,
        "unit": "",
        "help": "",
        "required": False,
        "visibleWhen": None,
    }
    raw.update(overrides)
    return raw


def _parse(raw: Mapping[str, Any], *, order: int = 0):
    return parse_param_schema_block(raw, where="参数 'x' 的 schema", declaration_order=order)


def _schemas(*pairs: tuple[str, Mapping[str, Any]], orders: tuple[int, ...] | None = None):
    result = {}
    for index, (name, raw) in enumerate(pairs):
        order = index if orders is None else orders[index]
        result[name] = _parse(raw, order=order)
    return result

# ── 1. 固定键表 ────────────────────────────────────────────────────────


def test_视图固定_21_键且顺序是契约() -> None:
    """固定键序：`label/control/default/min/max/step/integer/options/group/order/
    advanced/unit/help/required/visibleWhen/verifiedMax/unverifiedHint/display/
    randomizePerRun/mediaKind/maxItems`。"""
    assert PARAM_VIEW_KEYS == (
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
    assert len(PARAM_VIEW_KEYS) == 21


def test_schema_块固定_18_键() -> None:
    """manifest 侧允许的 18 个键（视图多出的三格由适配器计算，不许写进 manifest）。"""
    assert PARAM_SCHEMA_KEYS == (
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
    assert "randomizePerRun" not in PARAM_SCHEMA_KEYS
    assert "mediaKind" not in PARAM_SCHEMA_KEYS
    assert "maxItems" not in PARAM_SCHEMA_KEYS


def test_绑定键全集写进常量() -> None:
    """绑定只活在 manifest；这些名字出现在 schema 块里必须报错（不是静默忽略）。"""
    assert set(BINDING_KEYS) == {"node", "input", "spots", "index", "class_type", "inputs"}


# ── 2. 解析：数字 / 种子 / 枚举 / 布尔 / 文本 / 素材 ────────────────


def test_解析数字_schema_逐字段() -> None:
    schema = _parse(_number_schema())
    assert schema.label == "清晰度（MP）"
    assert schema.control == CONTROL_NUMBER
    assert schema.default == 0.4
    assert (schema.minimum, schema.maximum, schema.step) == (0.1, 16, 0.1)
    assert schema.integer is False
    assert schema.options is None
    assert schema.group == "resolution"
    assert schema.order == 20
    assert schema.advanced is False
    assert schema.unit == "MP"
    assert schema.help == ""
    assert schema.required is False
    assert schema.visible_when is None
    assert schema.verified_max == 0.4
    assert schema.unverified_hint == "未验证：可能显存不足/更慢"
    assert schema.display is not None
    assert schema.display.kind == DISPLAY_KIND_RESOLUTION
    assert schema.display.aspect_ratio_param == "aspect_ratio"
    assert schema.display.multiple == 32


def test_解析枚举_选项保留顺序与_disabled() -> None:
    schema = _parse(
        _enum_schema(
            options=[
                {"value": "a", "label": "A"},
                {"value": "b", "label": "B", "disabled": True},
            ],
            default="a",
        )
    )
    assert schema.control == CONTROL_ENUM
    assert [(option.value, option.label, option.disabled) for option in schema.options] == [
        ("a", "A", False),
        ("b", "B", True),
    ]


def test_解析种子_要求整数默认值() -> None:
    schema = _parse(_seed_schema())
    assert schema.control == CONTROL_SEED
    assert schema.default == 0
    assert (schema.minimum, schema.maximum, schema.step) == (0, 2**53 - 1, 1)


def test_解析布尔与文本的默认值类型() -> None:
    boolean = _parse(
        {
            "label": "有声",
            "control": "boolean",
            "default": True,
        }
    )
    assert boolean.control == CONTROL_BOOLEAN
    assert boolean.default is True
    text = _parse({"label": "后缀", "control": "text", "default": ""})
    assert text.control == CONTROL_TEXT
    assert text.default == ""


def test_解析素材_默认值可为_null_或字符串列表() -> None:
    media = _parse({"label": "参考图", "control": "media", "default": None})
    assert media.control == CONTROL_MEDIA
    media_list = _parse(
        {"label": "参考图", "control": "media", "default": ["a.png", "b.png"]}
    )
    assert media_list.default == ["a.png", "b.png"]


def test_未知_control_照收_但不给数值边界() -> None:
    """认不出的控件类型只读展示、值不改写，不造假控件。"""
    schema = _parse({"label": "时间轴", "control": "timeline", "default": {"k": 1}})
    assert schema.control == "timeline"
    assert (schema.minimum, schema.maximum, schema.step) == (None, None, None)
    assert schema.options is None
    view = build_param_schema_view(
        {"timeline": schema}, source="manifest:unknown_control", randomize_seed_param=None
    ).to_api_dict()
    param = view["params"]["timeline"]
    assert tuple(param) == PARAM_VIEW_KEYS
    assert param["control"] == "timeline"
    assert param["default"] == {"k": 1}
    assert param["min"] is None and param["max"] is None and param["step"] is None
    assert param["options"] is None and param["integer"] is False


# ── 3. 严格校验：未知键 / 绑定键 / 缺字段 ──────────────────────────────


def test_未知键拒收并点名() -> None:
    raw = _number_schema()
    raw["minimum"] = 0.1  # 跟着 dataclass 字段名写的典型笔误
    with pytest.raises(ParamSchemaError) as caught:
        _parse(raw)
    assert "minimum" in str(caught.value)
    assert "多余" in str(caught.value)


@pytest.mark.parametrize("binding_key", ["node", "input", "spots", "index"])
def test_绑定键写进_schema_必须报错(binding_key: str) -> None:
    raw = _number_schema()
    raw[binding_key] = "115"
    with pytest.raises(ParamSchemaError) as caught:
        _parse(raw)
    message = str(caught.value)
    assert binding_key in message
    assert "绑定" in message


@pytest.mark.parametrize("key", ["class_type", "inputs"])
def test_节点内部键写进_schema_必须报错(key: str) -> None:
    raw = _number_schema()
    raw[key] = "ResolutionSelector"
    with pytest.raises(ParamSchemaError) as caught:
        _parse(raw)
    assert key in str(caught.value)


@pytest.mark.parametrize(
    "raw",
    [
        {"control": "number", "min": 0, "max": 1, "step": 1, "default": 0},
        {"label": "", "control": "number", "min": 0, "max": 1, "step": 1, "default": 0},
        {"label": "   ", "control": "number", "min": 0, "max": 1, "step": 1, "default": 0},
        {"label": "x", "control": "", "default": 0},
        {"label": "x", "control": "number", "min": 0, "max": 1, "step": 1},
    ],
)
def test_必填格缺失或空白拒收(raw: dict[str, Any]) -> None:
    with pytest.raises(ParamSchemaError):
        _parse(raw)


# ── 4. 数字 / 种子边界 ────────────────────────────────────────────────


@pytest.mark.parametrize("key", ["min", "max", "step"])
def test_数字控件缺边界拒收(key: str) -> None:
    raw = _number_schema()
    del raw[key]
    with pytest.raises(ParamSchemaError) as caught:
        _parse(raw)
    assert key in str(caught.value)


def test_min_大于_max_拒收() -> None:
    with pytest.raises(ParamSchemaError) as caught:
        _parse(_number_schema(min=2, max=1, step=0.1, default=1.5))
    assert "min" in str(caught.value) and "max" in str(caught.value)


@pytest.mark.parametrize("step", [0, -0.1])
def test_step_必须为正(step: float) -> None:
    with pytest.raises(ParamSchemaError) as caught:
        _parse(_number_schema(step=step))
    assert "step" in str(caught.value)


@pytest.mark.parametrize("default", [0.05, 16.1, "0.4", True])
def test_数字默认值必须落在范围内且是数字(default: Any) -> None:
    with pytest.raises(ParamSchemaError):
        _parse(_number_schema(default=default))


def test_数字默认值不要求落在_step_网格上() -> None:
    """`step` 只作控件粒度，不是值网格——0.92/2.07 必须合法。"""
    for default in (0.92, 2.07):
        schema = _parse(_number_schema(default=default))
        assert schema.default == default


def test_integer_只对_number_开放且必须是布尔() -> None:
    with pytest.raises(ParamSchemaError) as caught:
        _parse(_enum_schema(integer=True))
    assert "integer" in str(caught.value)
    with pytest.raises(ParamSchemaError):
        _parse(_number_schema(integer=1))
    assert _parse(_number_schema(integer=True, default=1)).integer is True


def test_integer_为真时_default_必须是整数() -> None:
    """整数控件的缺省值不能带小数（否则界面一打开就显示一个自己不允许提交的值）。"""
    bounds = {"min": 1, "max": 100, "step": 1, "verifiedMax": None}
    with pytest.raises(ParamSchemaError) as caught:
        _parse(_number_schema(integer=True, default=2.5, **bounds))
    assert "default" in str(caught.value)
    assert _parse(_number_schema(integer=True, default=2, **bounds)).default == 2
    # 5.0 是整数**值**（JSON 数字无类型区分），照收；5.5 拒。
    assert _parse(_number_schema(integer=True, default=2.0, **bounds)).default == 2.0


def test_视图_integer_为真时_default_必须是整数() -> None:
    schema = _parse(
        _number_schema(
            integer=True,
            default=2,
            min=1,
            max=100,
            step=1,
            verifiedMax=None,
            display=None,
        )
    )
    view = build_param_schema_view(
        {"steps": schema}, source="manifest:integer_view", randomize_seed_param=None
    ).to_api_dict()
    view["params"]["steps"]["default"] = 2.5
    with pytest.raises(ParamSchemaError) as caught:
        validate_param_schema_view(view, subject="test")
    assert "default" in str(caught.value)


def test_verifiedMax_必须落在范围内() -> None:
    assert _parse(_number_schema(verifiedMax=16)).verified_max == 16
    with pytest.raises(ParamSchemaError) as caught:
        _parse(_number_schema(verifiedMax=17))
    assert "verifiedMax" in str(caught.value)
    with pytest.raises(ParamSchemaError):
        _parse(_enum_schema(verifiedMax=1))


def test_unverifiedHint_空串拒收() -> None:
    with pytest.raises(ParamSchemaError):
        _parse(_number_schema(unverifiedHint="   "))


# ── 5. 枚举 ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "options",
    [
        None,
        [],
        "16:9",
        [{"label": "没有 value"}],
        [{"value": "", "label": "空值"}],
        [{"value": "a", "label": ""}],
        [{"value": "a", "label": "A"}, {"value": "a", "label": "A2"}],
        [{"value": "a", "label": "A", "disabled": "yes"}],
        [{"value": "a", "label": "A", "extra": 1}],
        [{"value": 1, "label": "数字值"}],
    ],
)
def test_枚举选项形状不合法一律拒收(options: Any) -> None:
    raw = _enum_schema(options=options, default="a")
    with pytest.raises(ParamSchemaError):
        _parse(raw)


def test_枚举默认值必须在选项里且不能是禁用档() -> None:
    with pytest.raises(ParamSchemaError) as caught:
        _parse(_enum_schema(default="not-there"))
    assert "default" in str(caught.value)
    with pytest.raises(ParamSchemaError) as caught:
        _parse(
            _enum_schema(
                options=[
                    {"value": "a", "label": "A"},
                    {"value": "b", "label": "B", "disabled": True},
                ],
                default="b",
            )
        )
    assert "禁用" in str(caught.value)


def test_非枚举控件_options_非空拒收_显式_null_照收() -> None:
    """number 不适用 `options` 时写 `null`，这一格必须收。"""
    assert _parse(_number_schema(options=None)).options is None
    with pytest.raises(ParamSchemaError) as caught:
        _parse(_number_schema(options=[{"value": "a", "label": "A"}]))
    assert "options" in str(caught.value)


def test_枚举出现_min_max_step_拒收() -> None:
    for extra in ({"min": 0}, {"max": 1}, {"step": 1}):
        with pytest.raises(ParamSchemaError) as caught:
            _parse(_enum_schema(**extra))
        assert next(iter(extra)) in str(caught.value)


# ── 6. 分组 / 顺序 / 高级 / 单位 / 帮助 / 必填 ────────────────────────


def test_缺省值_group_order_advanced_unit_help_required() -> None:
    schema = _parse(
        {"label": "x", "control": "boolean", "default": False},
        order=7,
    )
    assert schema.group == DEFAULT_GROUP
    assert schema.order == 7
    assert schema.advanced is False
    assert schema.unit == ""
    assert schema.help == ""
    assert schema.required is False


def test_显式_order_必须是非负整数() -> None:
    with pytest.raises(ParamSchemaError):
        _parse(_enum_schema(order=True))
    with pytest.raises(ParamSchemaError):
        _parse(_enum_schema(order=-1))


def test_同一_manifest_内_order_必须唯一() -> None:
    schemas = _schemas(("a", _enum_schema(order=1)), ("b", _enum_schema(order=1)))
    with pytest.raises(ParamSchemaError) as caught:
        validate_param_schema_group(schemas, subject="w")
    assert "order" in str(caught.value)


# ── 7. visibleWhen / display 的跨参数校验 ─────────────────────────────


def test_visibleWhen_两种写法都收() -> None:
    schemas = _schemas(
        (
            "aspect_ratio",
            _enum_schema(visibleWhen={"param": "mode", "notEquals": "first-last-frame"}),
        ),
        ("mode", _enum_schema(order=20)),
    )
    validate_param_schema_group(schemas, subject="w")
    condition = schemas["aspect_ratio"].visible_when
    assert condition is not None
    assert (condition.param, condition.operator, condition.value) == (
        "mode",
        VISIBLE_WHEN_NOT_EQUALS,
        "first-last-frame",
    )

    schemas = _schemas(
        ("a", _enum_schema(visibleWhen={"param": "b", "equals": "x"})),
        ("b", _enum_schema(order=20)),
    )
    validate_param_schema_group(schemas, subject="w")
    assert schemas["a"].visible_when.operator == VISIBLE_WHEN_EQUALS


@pytest.mark.parametrize(
    "visible",
    [
        {"param": "mode"},  # 两个操作符都没写
        {"param": "mode", "equals": "x", "notEquals": "y"},  # 两个都写
        {"param": "", "equals": "x"},
        {"param": "mode", "equals": None},
        {"param": "mode", "equals": ["x"]},
        {"param": "mode", "equals": "x", "extra": 1},
    ],
)
def test_visibleWhen_形状不合法拒收(visible: Any) -> None:
    with pytest.raises(ParamSchemaError):
        _parse(_enum_schema(visibleWhen=visible))


def test_visibleWhen_引用参数必须存在且带_schema() -> None:
    schemas = _schemas(
        ("a", _enum_schema(visibleWhen={"param": "missing", "equals": "x"}))
    )
    with pytest.raises(ParamSchemaError) as caught:
        validate_param_schema_group(schemas, subject="w")
    assert "missing" in str(caught.value)


def test_visibleWhen_只隐藏_operand不做值域交叉校验() -> None:
    """v1 边界：`visibleWhen` 只影响界面可见性，不阻止提交、不校验 operand 值域。

    `equals="not-an-option"` 永远等不到（控件永远隐藏），但加载期**不报错**——
    这是本层的边界：条件只做隐藏；执行边界仍由 `min`/`max`/`options` 决定。
    执行侧「条件为假仍可注入」由 `tests/engines/test_workflow_library.py` 的
    `test_visibleWhen_只影响界面可见性_不阻止执行注入` 钉住。
    """
    schemas = _schemas(
        (
            "ratio",
            _enum_schema(
                order=10,
                visibleWhen={"param": "mode", "equals": "not-an-option"},
            ),
        ),
        ("mode", _enum_schema(order=20)),
    )
    validate_param_schema_group(schemas, subject="w")  # 不抛：operand 不做值域校验
    view = build_param_schema_view(
        schemas, source="manifest:visible_when", randomize_seed_param=None
    ).to_api_dict()
    assert view["params"]["ratio"]["visibleWhen"] == {
        "param": "mode",
        "equals": "not-an-option",
    }


def test_display_必须是分辨率声明且引用枚举参数() -> None:
    schemas = _schemas(
        ("megapixels", _number_schema()),
        ("aspect_ratio", _enum_schema()),
    )
    validate_param_schema_group(schemas, subject="w")
    assert schemas["megapixels"].display is not None

    broken = _schemas(
        ("megapixels", _number_schema(display={"kind": "resolution", "aspectRatioParam": "missing", "multiple": 32})),
        ("aspect_ratio", _enum_schema()),
    )
    with pytest.raises(ParamSchemaError) as caught:
        validate_param_schema_group(broken, subject="w")
    assert "missing" in str(caught.value)

    not_enum = _schemas(
        ("megapixels", _number_schema()),
        ("aspect_ratio", _number_schema(order=10)),
    )
    with pytest.raises(ParamSchemaError) as caught:
        validate_param_schema_group(not_enum, subject="w")
    assert "enum" in str(caught.value).lower()


@pytest.mark.parametrize(
    "display",
    [
        {"kind": "timeline", "aspectRatioParam": "aspect_ratio", "multiple": 32},
        {"kind": "resolution", "aspectRatioParam": "aspect_ratio"},
        {"kind": "resolution", "aspectRatioParam": "aspect_ratio", "multiple": 0},
        {"kind": "resolution", "aspectRatioParam": "aspect_ratio", "multiple": True},
        {"kind": "resolution", "aspectRatioParam": "", "multiple": 32},
        {"kind": "resolution", "aspectRatioParam": "aspect_ratio", "multiple": 32, "extra": 1},
    ],
)
def test_display_形状不合法拒收(display: Any) -> None:
    with pytest.raises(ParamSchemaError):
        _parse(_number_schema(display=display))


# ── 8. 视图构建：21 键、固定顺序、剥绑定、randomizePerRun ────────────


def test_构建视图_每参数固定_21_键且无绑定() -> None:
    schemas = _schemas(
        ("aspect_ratio", _enum_schema(order=10)),
        ("megapixels", _number_schema(order=20)),
        ("seed", _seed_schema(order=30)),
    )
    view = build_param_schema_view(
        schemas,
        source="manifest:test@1",
        randomize_seed_param="seed",
    )
    assert isinstance(view, ParamSchemaView)
    assert view.version == PARAM_SCHEMA_VERSION
    assert view.source == "manifest:test@1"
    assert list(view.params) == ["aspect_ratio", "megapixels", "seed"]
    for name, param in view.params.items():
        assert tuple(param) == PARAM_VIEW_KEYS, name
        assert not set(param) & set(BINDING_KEYS)
        assert param["randomizePerRun"] is (name == "seed")
        assert param["mediaKind"] is None
        assert param["maxItems"] is None


def test_视图按_order_排序而不是字典插入序() -> None:
    schemas = _schemas(
        ("late", _enum_schema(order=30)),
        ("early", _enum_schema(order=10)),
    )
    view = build_param_schema_view(schemas, source="manifest:test", randomize_seed_param=None)
    assert list(view.params) == ["early", "late"]


def test_视图里数字边界齐全_非数字全_null_或_false() -> None:
    schemas = _schemas(
        ("aspect_ratio", _enum_schema(order=10)),
        ("megapixels", _number_schema(order=20)),
    )
    view = build_param_schema_view(schemas, source="manifest:test", randomize_seed_param=None)
    enum_param = view.params["aspect_ratio"]
    assert (enum_param["min"], enum_param["max"], enum_param["step"]) == (None, None, None)
    assert enum_param["integer"] is False
    assert enum_param["options"] == [
        {"value": "1:1 (Square)", "label": "1:1", "disabled": False},
        {"value": "16:9 (Widescreen)", "label": "16:9", "disabled": False},
    ]
    number_param = view.params["megapixels"]
    assert (number_param["min"], number_param["max"], number_param["step"]) == (0.1, 16, 0.1)
    assert number_param["integer"] is False
    assert number_param["options"] is None
    assert number_param["verifiedMax"] == 0.4
    assert number_param["unverifiedHint"] == "未验证：可能显存不足/更慢"
    assert number_param["display"] == {
        "kind": "resolution",
        "aspectRatioParam": "aspect_ratio",
        "multiple": 32,
    }


def test_种子视图_default_是十进制整数字符串() -> None:
    """卡链 `data.params` 只收字符串；视图给整数会让 seed 在提交时被静默丢掉。

    manifest 侧仍写整数（作者写 JSON 数字更自然），只在视图边界换表示。
    """
    view = build_param_schema_view(
        _schemas(("seed", _seed_schema(default=0))),
        source="manifest:seed_text",
        randomize_seed_param="seed",
    ).to_api_dict()
    assert view["params"]["seed"]["default"] == "0"
    assert isinstance(view["params"]["seed"]["default"], str)

    large = build_param_schema_view(
        _schemas(("seed", _seed_schema(default=2**53 - 1))),
        source="manifest:seed_text_large",
        randomize_seed_param=None,
    ).to_api_dict()
    assert large["params"]["seed"]["default"] == "9007199254740991"
    assert isinstance(large["params"]["seed"]["default"], str)


def test_布尔_schema_照常携带_第一段只读由前端决定() -> None:
    """e1：布尔第一段**只读**，但后端 schema 照常携带（不隐藏、不降级）。"""
    schemas = _schemas(
        ("with_audio", {"label": "有声视频", "control": "boolean", "default": True})
    )
    view = build_param_schema_view(
        schemas, source="manifest:bool_demo", randomize_seed_param=None
    ).to_api_dict()
    param = view["params"]["with_audio"]
    assert param["control"] == CONTROL_BOOLEAN
    assert param["default"] is True
    assert (param["min"], param["max"], param["step"]) == (None, None, None)
    assert param["options"] is None


def test_视图_visibleWhen_序列化成_camelCase() -> None:
    schemas = _schemas(
        (
            "ratio",
            _enum_schema(order=10, visibleWhen={"param": "mode", "notEquals": "flf"}),
        ),
        ("mode", _enum_schema(order=20)),
    )
    view = build_param_schema_view(schemas, source="s", randomize_seed_param=None)
    assert view.params["ratio"]["visibleWhen"] == {
        "param": "mode",
        "notEquals": "flf",
    }


def test_to_api_dict_外层只三键_且参数可独立序列化() -> None:
    view = build_param_schema_view(
        _schemas(("a", _enum_schema())), source="s", randomize_seed_param=None
    )
    payload = view.to_api_dict()
    assert list(payload) == ["version", "source", "params"]
    assert json.loads(json.dumps(payload, ensure_ascii=False)) == payload


def test_空视图工具不造空信封给路由用() -> None:
    """工具保留，但路由只在有 schema 时追加——空信封不许上线。"""
    view = empty_param_schema_view(source="manifest:empty")
    assert view.to_api_dict() == {
        "version": PARAM_SCHEMA_VERSION,
        "source": "manifest:empty",
        "params": {},
    }


# ── 9. `validate_param_schema_view`：两个适配器共用的同一套视图校验 ───────────


def _valid_view() -> dict[str, Any]:
    view = build_param_schema_view(
        _schemas(
            ("aspect_ratio", _enum_schema(order=10)),
            ("megapixels", _number_schema(order=20)),
            ("seed", _seed_schema(order=30)),
        ),
        source="manifest:h3_t2v",
        randomize_seed_param="seed",
    )
    return view.to_api_dict()


def test_合法视图通过校验() -> None:
    validate_param_schema_view(_valid_view(), subject="test")


@pytest.mark.parametrize(
    "mutate",
    [
        lambda view: view.pop("version"),
        lambda view: view.update(version=2),
        lambda view: view.update(version=True),
        lambda view: view.update(source=""),
        lambda view: view.update(extra=True),
        lambda view: view.update(params=[]),
    ],
)
def test_视图外层不合格拒收(mutate: Any) -> None:
    view = _valid_view()
    mutate(view)
    with pytest.raises(ParamSchemaError):
        validate_param_schema_view(view, subject="test")


def test_视图参数缺键_多键_乱序都拒收() -> None:
    view = _valid_view()
    param = view["params"]["megapixels"]
    missing = dict(param)
    missing.pop("maxItems")
    view["params"]["megapixels"] = missing
    with pytest.raises(ParamSchemaError):
        validate_param_schema_view(view, subject="test")

    view = _valid_view()
    view["params"]["megapixels"] = {**view["params"]["megapixels"], "node": "115"}
    with pytest.raises(ParamSchemaError) as caught:
        validate_param_schema_view(view, subject="test")
    assert "node" in str(caught.value)

    view = _valid_view()
    reordered = dict(reversed(list(view["params"]["megapixels"].items())))
    view["params"]["megapixels"] = reordered
    with pytest.raises(ParamSchemaError) as caught:
        validate_param_schema_view(view, subject="test")
    assert "顺序" in str(caught.value)


def test_视图默认值不合法拒收() -> None:
    view = _valid_view()
    view["params"]["megapixels"]["default"] = 17
    with pytest.raises(ParamSchemaError) as caught:
        validate_param_schema_view(view, subject="test")
    assert "default" in str(caught.value)


@pytest.mark.parametrize(
    "bad_default",
    [
        0,  # 整数：视图必须是字符串（卡链只收字符串）
        True,
        "abc",
        "1.5",
        "",
        "-1",  # 十进制整数但越界（seed min=0）
        "9007199254740992",  # 越界（max=2^53-1）
    ],
)
def test_种子视图_default_只收范围内的十进制整数字符串(bad_default: Any) -> None:
    view = _valid_view()
    view["params"]["seed"]["default"] = bad_default
    with pytest.raises(ParamSchemaError) as caught:
        validate_param_schema_view(view, subject="test")
    assert "default" in str(caught.value)


def test_视图_order_重复拒收() -> None:
    view = _valid_view()
    view["params"]["seed"]["order"] = view["params"]["megapixels"]["order"]
    with pytest.raises(ParamSchemaError) as caught:
        validate_param_schema_view(view, subject="test")
    assert "order" in str(caught.value)


# ── 13. 新增参数零界面改动：自足夹具 ──────────────────────────────────


def test_新参数夹具_后端视图自足_前端无需认识节点() -> None:
    """后端面自足：manifest 只加一个 schema 块，视图就自带全部渲染信息。"""
    schemas = _schemas(
        (
            "scratch_ratio",
            {
                "label": "草稿比例",
                "control": "number",
                "min": 0.5,
                "max": 2.5,
                "step": 0.01,
                "default": 1.25,
                "group": "advanced",
                "advanced": True,
                "unit": "x",
                "help": "只影响草稿",
                "required": True,
            },
        )
    )
    view = build_param_schema_view(
        schemas, source="manifest:brand_new_workflow", randomize_seed_param=None
    ).to_api_dict()
    param = view["params"]["scratch_ratio"]
    assert param["label"] == "草稿比例"
    assert param["advanced"] is True
    assert param["required"] is True
    assert param["unit"] == "x"
    assert param["help"] == "只影响草稿"
    assert param["min"] == 0.5 and param["max"] == 2.5 and param["step"] == 0.01
    assert param["default"] == 1.25
    serialized = json.dumps(view, ensure_ascii=False)
    assert "node" not in serialized and "input" not in serialized


def test_数据类都是冻结的() -> None:
    from canvas.param_schema import DisplaySpec, ParamOption, VisibleWhen

    option = ParamOption(value="a", label="A")
    with pytest.raises(dataclasses.FrozenInstanceError):
        option.value = "b"  # type: ignore[misc]
    condition = VisibleWhen(param="mode", operator=VISIBLE_WHEN_EQUALS, value="x")
    with pytest.raises(dataclasses.FrozenInstanceError):
        condition.param = "other"  # type: ignore[misc]
    display = DisplaySpec(kind=DISPLAY_KIND_RESOLUTION, aspect_ratio_param="r", multiple=32)
    with pytest.raises(dataclasses.FrozenInstanceError):
        display.multiple = 8  # type: ignore[misc]
    view = ParamSchemaView(version=1, source="s", params={})
    with pytest.raises(dataclasses.FrozenInstanceError):
        view.source = "t"  # type: ignore[misc]


def test_解析失败一律是_valueerror_子类且先记日志(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """错误类型与日志：抛之前先记 error，不许静默失败。"""
    assert issubclass(ParamSchemaError, ValueError)
    with caplog.at_level("ERROR", logger="canvas.param_schema"):
        with pytest.raises(ParamSchemaError):
            _parse({})
    assert any(
        record.levelname == "ERROR" and "label" in record.getMessage()
        for record in caplog.records
    ), [record.getMessage() for record in caplog.records]
