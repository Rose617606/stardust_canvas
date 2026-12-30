"""模型层对照测试：`server.dto_whitelist_models` 模型层 vs `server.dto_whitelist` 闸。

三层对照：

1. **路由与字段形状**：`DTO_WHITELIST_MODELS` 键集 ≡ 30 条路由常量；每条路由
   模型的字段名集合 ≡ `DTO_ALLOWED_FIELDS`（或本仓自定表），字段声明序 ≡ `dto_whitelist_models.py`
   类体内的注解声明序（用 `ast` 从现文件读回，不靠手抄）。
2. **嵌套结构**：9 个嵌套模型与 `WHITELIST_CHILDREN` 声明的子结构名一一对应（字段名/声明序）；
   每条路由的每个 children 挂点在顶层模型里声明为 `Any`，且其 schema 常量都能
   映射到一个嵌套模型（共 12 处挂点，含 `filter.conditions` 这一层）。
3. **golden 比对**：`tests/fixtures/dto_gate_cases.json` 由闸的一次性生成器产出；
   逐条重放 `dto_whitelist.check_dto_gate` 的消息必须逐字一致。
   模型侧按「通过/拒绝」冒烟，并按下面的分歧清单分类。

改坏的典型形状：模型字段少一个/多一个 → 集合对照红；字段换位 → 声明序对照红；
把嵌套字段写成具体类型 → 纯形状断言红；模型放行未知键 → extra 配置/冒烟红。
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from server import dto_whitelist, dto_whitelist_models
from server.dto_whitelist import (
    DTO_ALLOWED_FIELDS,
    LOCAL_ROUTE_ALLOWED_FIELDS,
    PROTOTYPE_BLIND_KEYS,
    WHITELIST_CHILDREN,
)
from server.dto_whitelist_models import (
    DTO_WHITELIST_MODELS,
    NESTED_WHITELIST_MODELS,
)

GOLDEN_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "dto_gate_cases.json"


# ── 回源：`dto_whitelist.py` 的 `WHITELIST_CHILDREN` 声明 ──────────────
# 运行时表由 `MappingProxyType` 保护；声明序（嵌套段落的先后）只能回源取。
# 这里解析的是现闸文件本身；解析结果就是「层名 → 字段 → 子结构名」的声明出处。


def _assigned(statement: ast.stmt) -> tuple[str | None, ast.expr | None]:
    """取模块级赋值的 (目标名, 值表达式)；非单名赋值返回 (None, None)。"""
    if (
        isinstance(statement, ast.Assign)
        and len(statement.targets) == 1
        and isinstance(statement.targets[0], ast.Name)
    ):
        return statement.targets[0].id, statement.value
    if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
        return statement.target.id, statement.value
    return None, None


def _mapping_proxy_dict(node: ast.expr) -> ast.Dict | None:
    """`MappingProxyType({...})` 里的字典字面量；不是该形状返回 None。"""
    if not (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "MappingProxyType"
        and node.args
        and isinstance(node.args[0], ast.Dict)
    ):
        return None
    return node.args[0]


def _children_layer_literal(node: ast.expr) -> dict[str, str] | None:
    """读 `MappingProxyType({"字段": "子结构名", ...})`；非该形状返回 None。"""
    mapping = _mapping_proxy_dict(node)
    if mapping is None:
        return None
    table: dict[str, str] = {}
    for key, value in zip(mapping.keys, mapping.values):
        if not (
            isinstance(key, ast.Constant)
            and isinstance(key.value, str)
            and isinstance(value, ast.Constant)
            and isinstance(value.value, str)
        ):
            return None
        table[key.value] = value.value
    return table


def _extract_children_table() -> dict[str, dict[str, str]]:
    """回源读 `WHITELIST_CHILDREN`：层名（路由常量或子结构名）→ 字段→子结构名。"""
    tree = ast.parse(Path(dto_whitelist.__file__).read_text(encoding="utf-8"))
    for statement in tree.body:
        target, value = _assigned(statement)
        if target != "WHITELIST_CHILDREN" or value is None:
            continue
        mapping = _mapping_proxy_dict(value)
        if mapping is None:
            raise AssertionError("WHITELIST_CHILDREN 不是 MappingProxyType 字典字面量")
        table: dict[str, dict[str, str]] = {}
        for key, item in zip(mapping.keys, mapping.values):
            if isinstance(key, ast.Name):
                layer = getattr(dto_whitelist, key.id)
            elif isinstance(key, ast.Constant) and isinstance(key.value, str):
                layer = key.value
            else:
                raise AssertionError("WHITELIST_CHILDREN 的层名既不是常量也不是路由常量")
            literal = _children_layer_literal(item)
            if literal is None:
                raise AssertionError(f"WHITELIST_CHILDREN[{layer!r}] 不是字符串表字面量")
            table[layer] = literal
        return table
    raise AssertionError("dto_whitelist.py 里找不到 WHITELIST_CHILDREN")


WHITELIST_CHILDREN_AST = _extract_children_table()

# `WHITELIST_CHILDREN` 的键里哪些是路由（其余是嵌套层名）。
ROUTE_CHILD_LAYERS = {
    layer for layer in WHITELIST_CHILDREN_AST if layer in DTO_WHITELIST_MODELS
}

# 带嵌套形状的路由 = 17 条；其余 13 条平铺路由（含本仓自定那条）不登记孩子。
NESTED_ROUTE_COUNT = 17
FLAT_ROUTE_COUNT = 13


# ── 回源：`dto_whitelist_models.py` 里每个模型的字段声明序 ────────────


def _extract_model_field_orders() -> dict[str, tuple[str, ...]]:
    """类体内的注解声明序：`model_fields` 运行时保序，但回源才算证据。"""
    tree = ast.parse(Path(dto_whitelist_models.__file__).read_text(encoding="utf-8"))
    orders: dict[str, tuple[str, ...]] = {}
    for statement in tree.body:
        if not isinstance(statement, ast.ClassDef):
            continue
        names = [
            item.target.id
            for item in statement.body
            if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name)
        ]
        orders[statement.name] = tuple(names)
    return orders


CLASS_FIELD_ORDER = _extract_model_field_orders()


# ── 基本表：路由常量、允许集、孩子挂点 ───────────────────────────────


def _route_constant_values() -> dict[str, str]:
    """收集 `DTO_ROUTE_*` 常量的 (常量名, 路由键)。"""
    constants: dict[str, str] = {}
    for name in dir(dto_whitelist):
        if not name.startswith("DTO_ROUTE_"):
            continue
        value = getattr(dto_whitelist, name)
        if isinstance(value, str):
            constants[name] = value
    return constants


ROUTE_CONSTANTS = _route_constant_values()
ROUTES = sorted(DTO_WHITELIST_MODELS)
ROUTE_IDS = [route.replace(" ", "_").replace("/", "_").replace(":", "") for route in ROUTES]


def _route_allowed(route: str) -> frozenset[str]:
    """该路由的允许键集：已核对表优先，其次本仓自定表。"""
    allowed = DTO_ALLOWED_FIELDS.get(route)
    if allowed is None:
        allowed = LOCAL_ROUTE_ALLOWED_FIELDS[route]
    return allowed


def _child_sites() -> list[tuple[str, str, str, str]]:
    """全部 children 挂点：(路由, 完整路径, 顶层模型字段, 子结构名)。"""
    sites: list[tuple[str, str, str, str]] = []

    def walk(route: str, path: str, top_field: str, layer: str) -> None:
        for name, child_layer in WHITELIST_CHILDREN_AST.get(layer, {}).items():
            child_path = f"{path}.{name}" if path else name
            child_top = top_field or name
            sites.append((route, child_path, child_top, child_layer))
            walk(route, child_path, child_top, child_layer)

    for route in sorted(ROUTE_CHILD_LAYERS):
        walk(route, "", "", route)

    return sites


CHILD_SITES = _child_sites()
CHILD_SITE_IDS = [f"{route.split(' ', 1)[1]}:{path}" for route, path, _, _ in CHILD_SITES]


# ── 1. 路由表与注册表 ────────────────────────────────────────────────


def test_registry_keys_are_exactly_the_thirty_route_constants() -> None:
    """注册表键集 ≡ 30 条路由常量 ≡ 两张允许表的并集。"""
    assert len(ROUTE_CONSTANTS) == 30
    assert set(DTO_WHITELIST_MODELS) == set(ROUTE_CONSTANTS.values())
    assert set(DTO_WHITELIST_MODELS) == set(DTO_ALLOWED_FIELDS) | set(
        LOCAL_ROUTE_ALLOWED_FIELDS
    )
    assert len(DTO_WHITELIST_MODELS) == 30


def test_children_table_covers_the_seventeen_nested_routes() -> None:
    """回源的 WHITELIST_CHILDREN ≡ 运行时表；路由层恰好 17 条（其余 13 条平铺）。"""
    assert WHITELIST_CHILDREN_AST == {
        layer: dict(children) for layer, children in WHITELIST_CHILDREN.items()
    }
    assert len(ROUTE_CHILD_LAYERS) == NESTED_ROUTE_COUNT
    assert set(WHITELIST_CHILDREN_AST) - ROUTE_CHILD_LAYERS == {"table_filter_input"}
    assert len(DTO_WHITELIST_MODELS) == NESTED_ROUTE_COUNT + FLAT_ROUTE_COUNT


def test_whitelist_children_fields_are_all_model_fields() -> None:
    """每个声明的孩子字段都在该层模型的字段集内（WHITELIST_CHILDREN ≡ 模型字段集）。"""
    for layer, children in WHITELIST_CHILDREN_AST.items():
        model = DTO_WHITELIST_MODELS.get(layer) or NESTED_WHITELIST_MODELS[layer]
        assert set(children) <= set(model.model_fields), layer
        for child_layer in children.values():
            assert child_layer in NESTED_WHITELIST_MODELS, layer


def test_registry_values_are_pydantic_models() -> None:
    assert all(
        isinstance(model, type) and issubclass(model, BaseModel)
        for model in DTO_WHITELIST_MODELS.values()
    )


# ── 2. 路由模型：字段集/声明序/纯形状/extra 配置 ─────────────────────


@pytest.mark.parametrize("route", ROUTES, ids=ROUTE_IDS)
def test_route_model_field_set_matches_allowed(route: str) -> None:
    """字段名集合 ≡ 允许集：多一个少一个都红。"""
    assert set(DTO_WHITELIST_MODELS[route].model_fields) == _route_allowed(route)


@pytest.mark.parametrize("route", ROUTES, ids=ROUTE_IDS)
def test_route_model_field_order_matches_its_class_declaration(route: str) -> None:
    """字段声明序 ≡ `dto_whitelist_models.py` 类体内的注解声明序。"""
    model = DTO_WHITELIST_MODELS[route]
    assert tuple(model.model_fields) == CLASS_FIELD_ORDER[model.__name__]


@pytest.mark.parametrize("route", ROUTES, ids=ROUTE_IDS)
def test_route_model_is_pure_shape(route: str) -> None:
    """纯形状声明：每个字段类型是 `Any` 且全部可选（值的形状由运行时决定）。"""
    for name, field in DTO_WHITELIST_MODELS[route].model_fields.items():
        assert field.annotation is Any, name
        assert not field.is_required(), name


@pytest.mark.parametrize("route", ROUTES, ids=ROUTE_IDS)
def test_route_model_forbids_extra_keys(route: str) -> None:
    assert DTO_WHITELIST_MODELS[route].model_config["extra"] == "forbid"


def test_unknown_top_level_key_raises_extra_forbidden() -> None:
    """模型对未知顶层键的拒绝形态：`extra_forbidden`（仅模型侧冒烟；对外 400 消息不读取它）。"""
    model = DTO_WHITELIST_MODELS["POST api/canvas/group"]
    with pytest.raises(ValidationError) as excinfo:
        model.model_validate({"nodeIds": ["a"], "foo": 1})
    errors = excinfo.value.errors()
    assert [(error["type"], tuple(error["loc"])) for error in errors] == [
        ("extra_forbidden", ("foo",))
    ]


# ── 3. 嵌套模型：9 个子结构名 ↔ 9 个模型 ─────────────────────────────

NESTED_NAMES = sorted(NESTED_WHITELIST_MODELS)


def test_nested_model_table_covers_exactly_the_referenced_substructures() -> None:
    """嵌套模型表的键集 ≡ `WHITELIST_CHILDREN` 引用到的全部子结构名，不多不少。"""
    referenced = {
        child_layer
        for children in WHITELIST_CHILDREN_AST.values()
        for child_layer in children.values()
    }
    assert referenced == set(NESTED_WHITELIST_MODELS)
    assert len(NESTED_NAMES) == 9


@pytest.mark.parametrize("key", NESTED_NAMES)
def test_nested_model_field_set_matches_its_class_declaration(key: str) -> None:
    model = NESTED_WHITELIST_MODELS[key]
    assert set(model.model_fields) == set(CLASS_FIELD_ORDER[model.__name__])


@pytest.mark.parametrize("key", NESTED_NAMES)
def test_nested_model_field_order_matches_its_class_declaration(key: str) -> None:
    model = NESTED_WHITELIST_MODELS[key]
    assert tuple(model.model_fields) == CLASS_FIELD_ORDER[model.__name__]


@pytest.mark.parametrize("key", NESTED_NAMES)
def test_nested_model_is_pure_shape_and_forbids_extra(key: str) -> None:
    model = NESTED_WHITELIST_MODELS[key]
    assert model.model_config["extra"] == "forbid"
    for name, field in model.model_fields.items():
        assert field.annotation is Any, name
        assert not field.is_required(), name


# ── 4. children 挂点：顶层模型字段声明与嵌套模型映射 ─────────────────


def test_child_sites_are_twelve() -> None:
    """全部 children 挂点：11 个顶层孩子 + `filter.conditions` 一层 = 12。"""
    assert len(CHILD_SITES) == 12
    top_level = [site for site in CHILD_SITES if "." not in site[1]]
    assert len(top_level) == 11
    filter_conditions = [site for site in CHILD_SITES if site[1] == "filter.conditions"]
    assert len(filter_conditions) == 1
    route, path, top_field, child_layer = filter_conditions[0]
    assert (route, path, top_field) == (
        "POST api/canvas/table-node",
        "filter.conditions",
        "filter",
    )
    assert child_layer == "table_filter_condition_input"


@pytest.mark.parametrize(
    ("route", "path", "top_field", "child_layer"),
    CHILD_SITES,
    ids=CHILD_SITE_IDS,
)
def test_child_field_is_any_in_route_model_and_maps_to_a_nested_model(
    route: str, path: str, top_field: str, child_layer: str
) -> None:
    """children 字段在顶层模型里是 `Any`；子结构名 → 嵌套模型字段集一致。"""
    assert path  # 用例名自带挂点路径
    model = DTO_WHITELIST_MODELS[route]
    assert top_field in model.model_fields
    assert model.model_fields[top_field].annotation is Any

    nested_model = NESTED_WHITELIST_MODELS[child_layer]
    assert set(nested_model.model_fields) == set(CLASS_FIELD_ORDER[nested_model.__name__])


def test_every_nested_model_is_reachable_from_a_child_site() -> None:
    """9 个嵌套模型都能从某个挂点到达（没有孤儿模型、没有漏映射）。"""
    referenced = {site[3] for site in CHILD_SITES}
    assert referenced == set(NESTED_WHITELIST_MODELS)


# ── 5. golden 比对：现闸消息重放 ─────────────────────────────────────

GOLDEN = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
GOLDEN_CASES: list[dict[str, Any]] = GOLDEN["cases"]
GOLDEN_IDS = [case["id"] for case in GOLDEN_CASES]

# 四补语料的固定 id（a6 指定；生成时写死，改动要显式改这里与 fixture）。
SUPPLEMENT_IDS = {
    "supplement_a/position_array",
    "supplement_a/edits_array",
    "supplement_a/filter_deep_array",
    "supplement_b/position_scalar",
    "supplement_b/position_null",
    "supplement_b/edits_string",
    "supplement_c/edits_mixed",
    "supplement_c/position_mixed",
    "supplement_d/numeric_key_order",
    "supplement_d/top_level_plus_child",
}


def test_contract_fixture_metadata_and_coverage() -> None:
    """fixture 留痕（生成自现闸）＋ 30 路由 × 至少 5 条基础语料 ＋ 四补 10 格。"""
    assert "check_dto_gate" in GOLDEN["generated_with"]
    assert len(GOLDEN_CASES) == 160
    routes = {case["route"] for case in GOLDEN_CASES}
    assert routes == set(ROUTE_CONSTANTS.values())
    counts: dict[str, int] = {}
    for case in GOLDEN_CASES:
        if case["id"].startswith("supplement_"):
            continue
        counts[case["route"]] = counts.get(case["route"], 0) + 1
    assert all(count >= 5 for count in counts.values()), counts
    supplement_ids = {case["id"] for case in GOLDEN_CASES if case["id"].startswith("supplement_")}
    assert supplement_ids == SUPPLEMENT_IDS


@pytest.mark.parametrize("case", GOLDEN_CASES, ids=GOLDEN_IDS)
def test_contract_message_replays_the_current_gate(case: dict[str, Any]) -> None:
    """逐条重放现闸：stored message ≡ `check_dto_gate(route, input)`。

    `dto_whitelist` 的扁平助手就是 golden 的唯一判据：160 条逐字一致才算行为零变化。
    """
    assert dto_whitelist.check_dto_gate(case["route"], case["input"]) == case["message"]


# ── 6. 模型冒烟与分歧清单（d1 只报不改）─────────────────────────────


def _accepts(route: str, payload: Any) -> bool:
    try:
        DTO_WHITELIST_MODELS[route].model_validate(payload)
    except ValidationError:
        return False
    return True


def _top_level_blind_key(payload: Any) -> str | None:
    if not isinstance(payload, dict):
        return None
    for key in payload:
        if key in PROTOTYPE_BLIND_KEYS:
            return key
    return None


# 分类：按现闸消息的形态切四类——
#   clean：现闸放行且无盲键 → 模型应通过（无分歧）；
#   blind：现闸放行（盲键）→ 模型拒绝（extra_forbidden）——分歧①；
#   nested_only：现闸拒绝且消息带父路径（未知键只在孩子里）→ 模型通过——分歧②；
#   top_level_reject：现闸拒绝且未知键在本层 → 模型拒绝（方向一致、错误体形态不同）。
CLEAN_CASES = [
    case
    for case in GOLDEN_CASES
    if case["message"] is None and _top_level_blind_key(case["input"]) is None
]
BLIND_CASES = [
    case for case in GOLDEN_CASES if _top_level_blind_key(case["input"]) is not None
]
NESTED_ONLY_CASES = [
    case
    for case in GOLDEN_CASES
    if case["message"] is not None and not case["message"].startswith("property ")
]
TOP_LEVEL_REJECT_CASES = [
    case
    for case in GOLDEN_CASES
    if case["message"] is not None and case["message"].startswith("property ")
]


def test_divergence_inventory_is_fully_classified() -> None:
    """160 格全部分类：63 干净可过 ＋ 30 盲键分歧 ＋ 5 嵌套分歧 ＋ 62 本层拒绝。"""
    assert (
        len(CLEAN_CASES),
        len(BLIND_CASES),
        len(NESTED_ONLY_CASES),
        len(TOP_LEVEL_REJECT_CASES),
    ) == (63, 30, 5, 62)
    assert (
        len(CLEAN_CASES) + len(BLIND_CASES) + len(NESTED_ONLY_CASES) + len(TOP_LEVEL_REJECT_CASES)
        == len(GOLDEN_CASES)
    )


@pytest.mark.parametrize("case", CLEAN_CASES, ids=[case["id"] for case in CLEAN_CASES])
def test_clean_contract_cases_are_accepted_by_the_model(case: dict[str, Any]) -> None:
    """现闸 message=None（非盲键）的语料，模型必须通过（golden 冒烟）。"""
    assert case["message"] is None
    assert _accepts(case["route"], case["input"])


@pytest.mark.parametrize("case", BLIND_CASES, ids=[case["id"] for case in BLIND_CASES])
def test_blind_key_divergence_gate_allows_model_rejects(case: dict[str, Any]) -> None:
    """分歧①（30 格）：13 个盲键现闸放行，模型的 extra_forbid 拒绝。

    d1 只报不改：模型层不复制盲键放行规则；d2 若要让盲键继续放行，需要在适配层
    先剔除这些键（或按 golden 逐条对齐），这里把现状钉住。
    """
    blind_key = _top_level_blind_key(case["input"])
    assert blind_key is not None
    assert case["message"] is None
    with pytest.raises(ValidationError) as excinfo:
        DTO_WHITELIST_MODELS[case["route"]].model_validate(case["input"])
    errors = excinfo.value.errors()
    assert any(
        error["type"] == "extra_forbidden" and tuple(error["loc"]) == (blind_key,)
        for error in errors
    ), errors


@pytest.mark.parametrize(
    "case", NESTED_ONLY_CASES, ids=[case["id"] for case in NESTED_ONLY_CASES]
)
def test_nested_only_unknown_divergence_gate_rejects_model_accepts(
    case: dict[str, Any],
) -> None:
    """分歧②（5 格）：未知键只在孩子值里时，现闸报嵌套消息、模型因孩子字段为
    `Any` 而放行。四补 a/c 全部落在这一类（数组深嵌套 / 混排元素）。
    """
    assert case["message"] is not None
    assert not case["message"].startswith("property ")
    assert _accepts(case["route"], case["input"])


@pytest.mark.parametrize(
    "case", TOP_LEVEL_REJECT_CASES, ids=[case["id"] for case in TOP_LEVEL_REJECT_CASES]
)
def test_top_level_unknown_cases_are_rejected_by_the_model(case: dict[str, Any]) -> None:
    """本层未知键：闸与模型方向一致（都拒绝）；差异只在错误体形态（消息 vs
    ValidationError），由 d2 的消息适配收口。
    """
    assert case["message"] is not None
    assert case["message"].startswith("property ")
    assert not _accepts(case["route"], case["input"])

# ── 9 嵌套形状字面钉（命名清理批；a6 实测本文件此前 0 命中）────────────────
#
# 两张表内容相同、各自钉一个来源：`NESTED_FIELDS_ORDER_LITERAL` 钉运行时
# `model_fields`，`NESTED_FIELDS_DECLARATION_LITERAL` 钉类体注解声明序
# （`CLASS_FIELD_ORDER`，AST 回源）。表是**手写的期望值、不从模型派生**——
# 模型漂了表不会跟着漂，这正是防漂冗余的用处；改模型必须同时改这两张表。

NESTED_FIELDS_ORDER_LITERAL: dict[str, tuple[str, ...]] = {
    "position_number": ("x", "y"),
    "position_integer": ("x", "y"),
    "anchored_document_text_edit": (
        "annotationId",
        "targetIndex",
        "exact",
        "prefix",
        "suffix",
        "occurrence",
        "replacement",
    ),
    "revert_anchored_text_edit": (
        "annotationId",
        "targetIndex",
        "exact",
        "prefix",
        "suffix",
        "occurrence",
        "replacement",
    ),
    "table_filter_condition_input": ("columnIndex", "op", "value"),
    "table_column_input": ("title", "type", "visible", "width"),
    "table_row_input": ("cells",),
    "table_filter_input": ("match", "conditions"),
    "placeholder_cell": ("prompt", "model", "mediaType", "aspectRatio"),
}

NESTED_FIELDS_DECLARATION_LITERAL: dict[str, tuple[str, ...]] = {
    "position_number": ("x", "y"),
    "position_integer": ("x", "y"),
    "anchored_document_text_edit": (
        "annotationId",
        "targetIndex",
        "exact",
        "prefix",
        "suffix",
        "occurrence",
        "replacement",
    ),
    "revert_anchored_text_edit": (
        "annotationId",
        "targetIndex",
        "exact",
        "prefix",
        "suffix",
        "occurrence",
        "replacement",
    ),
    "table_filter_condition_input": ("columnIndex", "op", "value"),
    "table_column_input": ("title", "type", "visible", "width"),
    "table_row_input": ("cells",),
    "table_filter_input": ("match", "conditions"),
    "placeholder_cell": ("prompt", "model", "mediaType", "aspectRatio"),
}


def test_嵌套模型_model_fields_逐层等于手写字面表() -> None:
    assert set(NESTED_WHITELIST_MODELS) == set(NESTED_FIELDS_ORDER_LITERAL)
    for layer, expected in NESTED_FIELDS_ORDER_LITERAL.items():
        assert tuple(NESTED_WHITELIST_MODELS[layer].model_fields) == expected, layer


def test_嵌套模型类体声明序_逐层等于手写字面表() -> None:
    for layer, expected in NESTED_FIELDS_DECLARATION_LITERAL.items():
        class_name = NESTED_WHITELIST_MODELS[layer].__name__
        assert CLASS_FIELD_ORDER[class_name] == expected, layer
