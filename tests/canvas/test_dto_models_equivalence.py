"""模型层对照测试：`dto_models` 的 14 个模型 vs `MESSAGE_CONTRACTS`。

四类对照：

1. **字段集/顺序**：模型字段序必须等于规格序（d2 的消息排序依赖模型字段序）；
2. **约束值**：必填字段直接读 `model_fields[x].metadata` 核对
   （`min_length` / `max_length` / `ge` / `le`）；可选字段（并集）无 metadata，
   用边界行为断言；
3. **判据探针**：R1 关键格（`3.0` 过、`"3"` 拒、`True` 拒、`3.5` 拒、空串/空值）
   逐模型断言「接受/拒绝」与消息契约表一致——**只断言模型层行为，不断言消息**；
4. **golden 冒烟**：`tests/fixtures/dto_nest_cases.json` 由一次性生成器产出；
   `ok: true` 的输入模型必须通过，带 `messages` 的输入模型必须拒绝
   （只断言通过/拒绝，消息文案留给适配层比对）。

改坏的典型形状：模型字段少一个/顺序换位 → 顺序对照红；判据放宽（裸 int 放行
`"3"`/`True`）→ 判据探针红；约束值抄错（100→50）→ 边界行为红。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import BeforeValidator, ValidationError

from canvas.asset_center import dto_models as models
from canvas.asset_center import dto_validation

GOLDEN_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "dto_nest_cases.json"


# ── 语料辅助 ─────────────────────────────────────────────────


def _att(**overrides: Any) -> dict[str, Any]:
    base = {
        "blobPath": "a.png",
        "kind": "image",
        "originalFilename": "a.png",
        "byteSize": 3,
    }
    base.update(overrides)
    return base


def _create(**overrides: Any) -> dict[str, Any]:
    base = {"type": "custom", "name": "x"}
    base.update(overrides)
    return base


def _from_paths(**overrides: Any) -> dict[str, Any]:
    base = {"type": "custom", "name": "x", "files": []}
    base.update(overrides)
    return base


def _dep(**overrides: Any) -> dict[str, Any]:
    base = {"child_id": "c", "role": "source"}
    base.update(overrides)
    return base


def _accepts(model: type, body: Any) -> bool:
    try:
        model.model_validate(body)
    except ValidationError:
        return False
    return True


def _keyed(body: Any) -> Any:
    """重现现引擎的 body 形状预处理：list→下标键 dict；原语→空 dict。"""
    if isinstance(body, list):
        return {str(index): value for index, value in enumerate(body)}
    if isinstance(body, dict):
        return body
    return {}


def _metadata_numbers(field_info: Any) -> dict[str, list[Any]]:
    """从 FieldInfo.metadata 里收集约束值（不依赖具体约束类的导入路径）。"""
    out: dict[str, list[Any]] = {}
    for key in ("min_length", "max_length", "ge", "le"):
        out[key] = [
            getattr(item, key) for item in field_info.metadata if hasattr(item, key)
        ]
    return out


def _before_validator_names(field_info: Any) -> list[str]:
    return [
        item.func.__name__
        for item in field_info.metadata
        if isinstance(item, BeforeValidator)
    ]


# ── 1. 字段集/顺序/可选性全等 ─────────────────────────────────


def test_model_registry_covers_all_specs() -> None:
    """改坏：任一规格少模型或多模型 → 红（14 键一一对应）。"""
    assert set(models.DTO_MODELS) == set(models.MESSAGE_CONTRACTS)
    assert len(models.DTO_MODELS) == 14


@pytest.mark.parametrize("spec_name", sorted(models.MESSAGE_CONTRACTS))
def test_field_names_and_order_match_specs(spec_name: str) -> None:
    """改坏：字段增删或换位 → 红（d2 的消息按模型字段序排列）。"""
    model = models.DTO_MODELS[spec_name]
    assert list(model.model_fields) == list(models.MESSAGE_CONTRACTS[spec_name])


@pytest.mark.parametrize("spec_name", sorted(models.MESSAGE_CONTRACTS))
def test_field_optionality_matches_spec(spec_name: str) -> None:
    """改坏：把可选字段写成必填（或反之）→ 红（规格里的 optional 闸即模型默认值）。"""
    model = models.DTO_MODELS[spec_name]
    for field_name, validators in models.MESSAGE_CONTRACTS[spec_name].items():
        spec_optional = any(item[0] == "optional" for item in validators)
        assert model.model_fields[field_name].is_required() == (not spec_optional), (
            f"{spec_name}.{field_name} 可选性不一致"
        )


@pytest.mark.parametrize("spec_name", sorted(models.MESSAGE_CONTRACTS))
def test_extra_is_forbidden(spec_name: str) -> None:
    """改坏：去掉 extra='forbid' → 红（未知键必须被模型拒绝）。"""
    assert models.DTO_MODELS[spec_name].model_config.get("extra") == "forbid"


# ── 2. 约束值对照（metadata 与边界行为）────────────────────────


@pytest.mark.parametrize(
    ("model", "field_name"),
    [
        (models.AttachmentInputDto, "blobPath"),
        (models.AttachmentInputDto, "originalFilename"),
        (models.CreateEntityDto, "name"),
        (models.EntityFromPathsFileDto, "absolutePath"),
        (models.CreateEntityFromPathsDto, "name"),
        (models.PatchAttachmentPromptDto, "prompt"),
        (models.MaterializeDto, "workspacePath"),
        (models.AddDependencyDto, "child_id"),
    ],
)
def test_required_string_metadata(model: type, field_name: str) -> None:
    """改坏：非空串约束值/判据名改动 → 红（min_length=1＋字符串＋非空两道判据）。"""
    info = model.model_fields[field_name]
    numbers = _metadata_numbers(info)
    assert numbers["min_length"] == [1]
    assert _before_validator_names(info) == ["nest_is_string", "nest_is_not_empty"]


def test_byte_size_lower_bound_metadata() -> None:
    """改坏：byteSize 的 ge 约束值改动 → 红（min 0）。"""
    info = models.AttachmentInputDto.model_fields["byteSize"]
    numbers = _metadata_numbers(info)
    assert numbers["ge"] == [0]
    assert _before_validator_names(info) == ["nest_is_int"]


def test_files_upper_bound_metadata() -> None:
    """改坏：files 的 max_length 值改动 → 红（上界 100）。"""
    info = models.CreateEntityFromPathsDto.model_fields["files"]
    numbers = _metadata_numbers(info)
    assert numbers["max_length"] == [models.MAX_ATTACHMENTS_PER_CREATE]
    assert numbers["max_length"] == [100]


def test_constants_single_source_shared_with_validation() -> None:
    """改坏：约束常量在消息契约表/校验入口两处各写值 → 红（单一出处，值不变）。"""
    assert models.MAX_ATTACHMENTS_PER_CREATE is dto_validation.MAX_ATTACHMENTS_PER_CREATE
    assert models.MAX_INPUT_INDEX is dto_validation.MAX_INPUT_INDEX
    assert models.SUGGESTION_SOURCES is dto_validation.SUGGESTION_SOURCES
    assert models.MAX_ATTACHMENTS_PER_CREATE == 100
    assert models.MAX_INPUT_INDEX == 1_000_000
    assert models.SUGGESTION_SOURCES == ("chat", "batch_ai_onboarding")


@pytest.mark.parametrize(
    ("spec_name", "model", "field_name", "base_body"),
    [
        ("attachment_input", models.AttachmentInputDto, "kind", _att()),
        ("create_entity", models.CreateEntityDto, "type", _create()),
        ("update_entity", models.UpdateEntityDto, "type", {}),
        ("from_paths", models.CreateEntityFromPathsDto, "type", _from_paths()),
        ("create_suggestion", models.CreateSuggestionDto, "source", {"suggested": {}}),
        ("add_dependency", models.AddDependencyDto, "role", _dep()),
    ],
    ids=[
        "attachment_input.kind",
        "create_entity.type",
        "update_entity.type",
        "from_paths.type",
        "create_suggestion.source",
        "add_dependency.role",
    ],
)
def test_is_in_matches_spec_whitelist(
    spec_name: str, model: type, field_name: str, base_body: dict[str, Any]
) -> None:
    """改坏：白名单少值/多值或接受非字符串 → 红（逐值过、界外拒、数字/布尔拒）。"""
    validators = models.MESSAGE_CONTRACTS[spec_name][field_name]
    allowed = [item[1] for item in validators if item[0] == "isIn"][0]
    assert len(allowed) >= 2
    for value in allowed:
        body = dict(base_body)
        body[field_name] = value
        assert _accepts(model, body), f"{field_name} 应接受白名单值 {value!r}"
    for bad in ("bogus_value_not_in_list", 5, True):
        body = dict(base_body)
        body[field_name] = bad
        assert not _accepts(model, body), f"{field_name} 应拒绝 {bad!r}"


# ── 3. 判据探针（R1 关键格）──────────────────────────────────


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (3, True),
        (3.0, True),
        (0, True),
        (-1, True),
        ("3", False),
        (True, False),
        (False, False),
        (3.5, False),
        (None, False),
    ],
)
def test_nest_is_int_probe(value: Any, expected: bool) -> None:
    """改坏：裸 int 放行数字字符串/布尔 → 红（整值 float 过，'3'/True/3.5 拒）。"""
    if expected:
        assert models.nest_is_int(value) == value
    else:
        with pytest.raises(ValueError):
            models.nest_is_int(value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [(3, True), (3.5, True), (-2.5, True), ("3", False), (True, False), (None, False)],
)
def test_nest_is_number_probe(value: Any, expected: bool) -> None:
    """改坏：数字判据放行布尔/字符串 → 红（int/float 过，其余拒）。"""
    if expected:
        assert models.nest_is_number(value) == value
    else:
        with pytest.raises(ValueError):
            models.nest_is_number(value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [("x", True), ("", True), (5, False), (True, False), (None, False)],
)
def test_nest_is_string_probe(value: Any, expected: bool) -> None:
    """改坏：字符串判据做跨类型转换 → 红（只接受 str）。"""
    if expected:
        assert models.nest_is_string(value) == value
    else:
        with pytest.raises(ValueError):
            models.nest_is_string(value)


def test_nest_is_not_empty_probe() -> None:
    """改坏：非空判据接受空串 → 红。"""
    assert models.nest_is_not_empty("x") == "x"
    with pytest.raises(ValueError):
        models.nest_is_not_empty("")


@pytest.mark.parametrize(
    ("value", "expected"),
    [({}, True), ({"a": 1}, True), ([], False), ("x", False), (None, False)],
)
def test_nest_is_object_probe(value: Any, expected: bool) -> None:
    """改坏：对象判据接受数组 → 红（数组不是对象）。"""
    if expected:
        assert models.nest_is_object(value) == value
    else:
        with pytest.raises(ValueError):
            models.nest_is_object(value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [([], True), ([1], True), ({}, False), ("x", False), (None, False)],
)
def test_nest_is_array_probe(value: Any, expected: bool) -> None:
    """改坏：数组判据接受对象 → 红（只接受 list）。"""
    if expected:
        assert models.nest_is_array(value) == value
    else:
        with pytest.raises(ValueError):
            models.nest_is_array(value)


def test_array_size_probes() -> None:
    """改坏：数组上界/非空判据对非数组放行或边界差一 → 红。"""
    check = models.array_max_size(2)
    assert check([1, 2]) == [1, 2]
    with pytest.raises(ValueError):
        check([1, 2, 3])
    with pytest.raises(ValueError):
        check("x")
    assert models.array_not_empty([1]) == [1]
    for bad in ([], "x", None):
        with pytest.raises(ValueError):
            models.array_not_empty(bad)


def test_is_in_strict_bool_int_trap() -> None:
    """改坏：白名单用 `value in allowed`（True == 1 混同）→ 红（必须同类型）。"""
    check = models.is_in_strict([1, "1"])
    assert check(1) == 1
    assert check("1") == "1"
    with pytest.raises(ValueError):
        check(True)
    with pytest.raises(ValueError):
        check("1.0")


R1_PROBES: list[tuple[str, type, dict[str, Any], bool]] = [
        # attachment_input：IsInt 3.0 过 / "3" 拒 / True 拒 / 3.5 拒；空串、对象判据
        ("attachment/isInt_3.0", models.AttachmentInputDto, _att(byteSize=3.0), True),
        ("attachment/isInt_3", models.AttachmentInputDto, _att(byteSize="3"), False),
        ("attachment/isInt_true", models.AttachmentInputDto, _att(byteSize=True), False),
        ("attachment/isInt_3.5", models.AttachmentInputDto, _att(byteSize=3.5), False),
        ("attachment/blank", models.AttachmentInputDto, _att(blobPath=""), False),
        ("attachment/meta_array", models.AttachmentInputDto, _att(meta=[]), False),
        # create_entity：IsIn / IsString / IsObject / IsArray / null 语义
        ("create/isIn_ok", models.CreateEntityDto, _create(), True),
        ("create/isIn_bad", models.CreateEntityDto, _create(type="bogus"), False),
        ("create/isIn_int", models.CreateEntityDto, _create(type=5), False),
        ("create/name_blank", models.CreateEntityDto, _create(name=""), False),
        ("create/name_null", models.CreateEntityDto, _create(name=None), False),
        ("create/schema_array", models.CreateEntityDto, _create(schema=[]), False),
        ("create/attachments_string", models.CreateEntityDto, _create(attachments="nope"), False),
        ("create/attachments_null", models.CreateEntityDto, _create(attachments=None), True),
        ("create/attachments_101", models.CreateEntityDto, _create(attachments=[_att() for _ in range(101)]), False),
        ("create/attachments_100", models.CreateEntityDto, _create(attachments=[_att() for _ in range(100)]), True),
        # update_entity：全可选 null 跳过；错类型仍拒
        ("update/empty", models.UpdateEntityDto, {}, True),
        ("update/name_null", models.UpdateEntityDto, {"name": None}, True),
        ("update/name_int", models.UpdateEntityDto, {"name": 5}, False),
        ("update/attachments_null", models.UpdateEntityDto, {"attachments": None}, True),
        ("update/schema_array", models.UpdateEntityDto, {"schema": []}, False),
        # from_paths_file
        ("from_paths_file/empty", models.EntityFromPathsFileDto, {}, False),
        ("from_paths_file/valid", models.EntityFromPathsFileDto, {"absolutePath": "C:\\a.png"}, True),
        ("from_paths_file/blank", models.EntityFromPathsFileDto, {"absolutePath": ""}, False),
        ("from_paths_file/user_desc_null", models.EntityFromPathsFileDto, {"absolutePath": "x", "user_desc": None}, True),
        ("from_paths_file/user_desc_int", models.EntityFromPathsFileDto, {"absolutePath": "x", "user_desc": 5}, False),
        # from_paths
        ("from_paths/files_missing", models.CreateEntityFromPathsDto, {"type": "custom", "name": "x"}, False),
        ("from_paths/files_empty", models.CreateEntityFromPathsDto, _from_paths(), True),
        ("from_paths/files_scalar_elem", models.CreateEntityFromPathsDto, _from_paths(files=[5]), False),
        ("from_paths/files_101", models.CreateEntityFromPathsDto, _from_paths(files=[{"absolutePath": "x"} for _ in range(101)]), False),
        # append_from_workspace
        ("append/empty", models.AppendAttachmentFromWorkspaceDto, {}, True),
        ("append/int", models.AppendAttachmentFromWorkspaceDto, {"workspaceRelPath": 5}, False),
        ("append/null", models.AppendAttachmentFromWorkspaceDto, {"workspaceRelPath": None}, True),
        # patch_prompt
        ("patch/blank", models.PatchAttachmentPromptDto, {"prompt": ""}, False),
        ("patch/int", models.PatchAttachmentPromptDto, {"prompt": 5}, False),
        ("patch/valid", models.PatchAttachmentPromptDto, {"prompt": "x"}, True),
        # drop_to_canvas_position：IsNumber（3 与 3.5 都过）
        ("position/int", models.DropToCanvasPositionDto, {"x": 3, "y": 3}, True),
        ("position/float", models.DropToCanvasPositionDto, {"x": 3.5, "y": -1}, True),
        ("position/string", models.DropToCanvasPositionDto, {"x": "3", "y": 3}, False),
        ("position/bool", models.DropToCanvasPositionDto, {"x": 3, "y": True}, False),
        # drop_to_canvas
        ("drop/empty", models.DropToCanvasDto, {}, True),
        ("drop/position_array", models.DropToCanvasDto, {"position": [1, 2]}, False),
        ("drop/position_bad_child", models.DropToCanvasDto, {"position": {"x": "1", "y": 2}}, False),
        ("drop/attachment_ids_empty", models.DropToCanvasDto, {"attachmentIds": []}, False),
        ("drop/attachment_ids_int_elem", models.DropToCanvasDto, {"attachmentIds": [1]}, False),
        ("drop/attachment_ids_null", models.DropToCanvasDto, {"attachmentIds": None}, True),
        # materialize
        ("materialize/blank", models.MaterializeDto, {"workspacePath": ""}, False),
        ("materialize/int", models.MaterializeDto, {"workspacePath": 5}, False),
        ("materialize/valid", models.MaterializeDto, {"workspacePath": "a"}, True),
        # create_suggestion
        ("suggestion/empty", models.CreateSuggestionDto, {}, False),
        ("suggestion/suggested_null", models.CreateSuggestionDto, {"suggested": None, "source": "chat"}, False),
        ("suggestion/suggested_array", models.CreateSuggestionDto, {"suggested": [], "source": "chat"}, False),
        ("suggestion/source_bad", models.CreateSuggestionDto, {"suggested": {}, "source": "bogus"}, False),
        ("suggestion/source_int", models.CreateSuggestionDto, {"suggested": {}, "source": 5}, False),
        ("suggestion/optional_int", models.CreateSuggestionDto, {"suggested": {}, "source": "chat", "sourceChatId": 5}, False),
        ("suggestion/junk_object", models.CreateSuggestionDto, {"suggested": {"bogus": 1}, "source": "chat"}, True),
        # approve_suggestion
        ("approve/empty", models.ApproveSuggestionDto, {}, True),
        ("approve/type_extra", models.ApproveSuggestionDto, {"type": "custom"}, False),
        ("approve/name_int", models.ApproveSuggestionDto, {"name": 5}, False),
        ("approve/schema_array", models.ApproveSuggestionDto, {"schema": []}, False),
        # add_dependency：数值边界（0/1e6 过，-1/1e6+1 拒）与 R1 判据
        ("dependency/ok", models.AddDependencyDto, _dep(), True),
        ("dependency/role_bad", models.AddDependencyDto, _dep(role="bogus"), False),
        ("dependency/input_index_0", models.AddDependencyDto, _dep(input_index=0), True),
        ("dependency/input_index_max", models.AddDependencyDto, _dep(input_index=1_000_000), True),
        ("dependency/input_index_neg", models.AddDependencyDto, _dep(input_index=-1), False),
        ("dependency/input_index_over", models.AddDependencyDto, _dep(input_index=1_000_001), False),
        ("dependency/input_index_3.0", models.AddDependencyDto, _dep(input_index=3.0), True),
        ("dependency/input_index_3.5", models.AddDependencyDto, _dep(input_index=3.5), False),
        ("dependency/input_index_3", models.AddDependencyDto, _dep(input_index="3"), False),
        ("dependency/input_index_true", models.AddDependencyDto, _dep(input_index=True), False),
        ("dependency/unknown_key", models.AddDependencyDto, _dep(parent_attachment_id="a"), False),
        # lineage_query：数值边界（1/50 过，0/51 拒）
        ("lineage/depth_1", models.LineageQueryDto, {"depth": 1}, True),
        ("lineage/depth_50", models.LineageQueryDto, {"depth": 50}, True),
        ("lineage/depth_0", models.LineageQueryDto, {"depth": 0}, False),
        ("lineage/depth_51", models.LineageQueryDto, {"depth": 51}, False),
        ("lineage/depth_3.0", models.LineageQueryDto, {"depth": 3.0}, True),
        ("lineage/depth_3.5", models.LineageQueryDto, {"depth": 3.5}, False),
        ("lineage/depth_3", models.LineageQueryDto, {"depth": "3"}, False),
        ("lineage/depth_true", models.LineageQueryDto, {"depth": True}, False),
        ("lineage/depth_null", models.LineageQueryDto, {"depth": None}, True),
]


@pytest.mark.parametrize(
    ("case_id", "model", "body", "expected"),
    R1_PROBES,
    ids=[probe[0] for probe in R1_PROBES],
)
def test_r1_probe(
    case_id: str, model: type, body: dict[str, Any], expected: bool
) -> None:
    """改坏：任一模型的判据放宽/收紧 → 红（R1 关键格逐模型对照现引擎语义）。"""
    assert _accepts(model, body) is expected, case_id


# ── 4. golden 冒烟（差分语料由一次性生成器产出）───────────────────────


def _load_cases() -> dict[str, Any]:
    return json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))


def test_contract_fixture_provenance() -> None:
    """改坏：fixture 改成模型层生成/条数缩水 → 红（必须保留生成时的来源标注）。"""
    fixture = _load_cases()
    assert "asset_center DTO 引擎" in fixture["generated_with"]
    assert len(fixture["cases"]) >= 14 * 6
    assert {case["spec"] for case in fixture["cases"]} == set(models.MESSAGE_CONTRACTS)


def test_contract_ok_cases_validate() -> None:
    """改坏：模型比契约基线更严（ok 语料被拒）→ 红。"""
    ok_cases = [case for case in _load_cases()["cases"] if case.get("ok")]
    assert len(ok_cases) >= 14
    for case in ok_cases:
        models.DTO_MODELS[case["spec"]].model_validate(_keyed(case["input"]))


def test_contract_failure_cases_reject() -> None:
    """改坏：模型比契约基线更松（应拒语料被放行）→ 红。"""
    failure_cases = [
        case for case in _load_cases()["cases"] if case.get("messages")
    ]
    assert len(failure_cases) >= 14
    for case in failure_cases:
        with pytest.raises(ValidationError):
            models.DTO_MODELS[case["spec"]].model_validate(_keyed(case["input"]))
