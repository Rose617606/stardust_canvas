"""M6-b DTO 校验单元测试：断言校验器返回的消息文案、错误顺序与嵌套前缀格式
（whitelist 过滤未知键、嵌套校验最后执行）。

每条断言在 docstring 里写「改坏了它会怎么红」。
"""

from __future__ import annotations

import pytest

from canvas.asset_center import dto_validation

TYPE_MESSAGE = (
    "type must be one of the following values: character, scene, style_pack, prop, custom"
)
NAME_STRING_MESSAGE = "name must be a string"
NAME_EMPTY_MESSAGE = "name should not be empty"


def _messages(body: dict, validator: object) -> list[str]:
    with pytest.raises(dto_validation.DtoValidationError) as caught:
        validator(body)
    return caught.value.messages


def test_create_entity_empty_body_three_messages() -> None:
    """改坏：装饰器反序执行删掉 → 顺序变 [IsString, IsNotEmpty]，红（消息顺序
    由装饰器执行序决定：IsNotEmpty 在前）。"""
    assert _messages({}, dto_validation.validate_create_entity_dto) == [
        TYPE_MESSAGE,
        NAME_EMPTY_MESSAGE,
        NAME_STRING_MESSAGE,
    ]


def test_create_entity_valid_minimal() -> None:
    """改坏：校验后值多键（如补默认 {}）→ 断言红（whitelist 后 body 不变）。"""
    validated = dto_validation.validate_create_entity_dto({"type": "custom", "name": "x"})
    assert validated == {"type": "custom", "name": "x"}


def test_create_entity_unknown_key_whitelist_error_first() -> None:
    """改坏：白名单错误移到属性错误之后 → 断言红（execute 里 whitelist 先跑）。"""
    assert _messages(
        {"type": "bad", "name": 5, "foo": 1}, dto_validation.validate_create_entity_dto
    ) == ["property foo should not exist", TYPE_MESSAGE, NAME_STRING_MESSAGE]


def test_create_entity_nested_messages_order_and_prefix() -> None:
    """改坏：嵌套前缀 `attachments.0.` 的拍平删掉 → 断言红（嵌套校验消息的
    约束值前缀父路径）。"""
    assert _messages(
        {
            "type": "custom",
            "name": "x",
            "attachments": [
                {"blobPath": "", "kind": "bad", "originalFilename": "a.png", "byteSize": -1.5}
            ],
        },
        dto_validation.validate_create_entity_dto,
    ) == [
        "attachments.0.blobPath should not be empty",
        "attachments.0.kind must be one of the following values: image, video, audio, text, document",
        "attachments.0.byteSize must not be less than 0",
        "attachments.0.byteSize must be an integer number",
    ]


def test_create_entity_nested_whitelist() -> None:
    """改坏：嵌套层白名单检查删掉 → 断言红（嵌套 execute 同样 whitelist）。"""
    assert _messages(
        {
            "type": "custom",
            "name": "x",
            "attachments": [
                {"blobPath": "a.png", "kind": "image", "originalFilename": "a.png", "byteSize": 3, "extra": 1}
            ],
        },
        dto_validation.validate_create_entity_dto,
    ) == ["attachments.0.property extra should not exist"]


def test_create_entity_attachments_not_array() -> None:
    """改坏：nested 校验器提前到标准校验器之前 → 顺序红（嵌套最后跑）。"""
    assert _messages(
        {"type": "custom", "name": "x", "attachments": "nope"},
        dto_validation.validate_create_entity_dto,
    ) == [
        "attachments must contain no more than 100 elements",
        "attachments must be an array",
        "each value in nested property attachments must be either object or array",
    ]


def test_create_entity_array_body() -> None:
    """改坏：list body 的下标键白名单删掉 → 断言红（plainToInstance 数组 → '0'/'1' 键）。"""
    assert _messages([1, 2], dto_validation.validate_create_entity_dto) == [
        "property 0 should not exist",
        "property 1 should not exist",
        TYPE_MESSAGE,
        NAME_EMPTY_MESSAGE,
        NAME_STRING_MESSAGE,
    ]


def test_create_entity_primitive_body() -> None:
    """改坏：原语 body 走白名单 → 断言红（探针：原语无自有键、无白名单错误）。"""
    assert _messages("hello", dto_validation.validate_create_entity_dto) == [
        TYPE_MESSAGE,
        NAME_EMPTY_MESSAGE,
        NAME_STRING_MESSAGE,
    ]


def test_update_entity_all_optional_empty_ok() -> None:
    """改坏：update 规格复用 create 的必填 type/name → 断言红（UpdateEntityDto 每属性
    都带 IsOptional）。"""
    assert dto_validation.validate_update_entity_dto({}) == {}


def test_update_entity_name_non_string_single_message() -> None:
    """改坏：给 name 加上 IsNotEmpty → 多一条错误，红（name 只有 IsOptional +
    IsString）。"""
    assert _messages({"name": 5}, dto_validation.validate_update_entity_dto) == [NAME_STRING_MESSAGE]


def test_from_paths_files_required() -> None:
    """改坏：files 加 IsOptional → 缺 files 不再报错，红（files 无 IsOptional）。"""
    assert _messages(
        {"type": "custom", "name": "x"}, dto_validation.validate_entity_from_paths_dto
    ) == [
        "files must contain no more than 100 elements",
        "files must be an array",
    ]


def test_from_paths_empty_files_dto_ok() -> None:
    """改坏：files 空数组在 DTO 层报错 → 断言红（空数组过 IsArray/ArrayMaxSize，
    服务层才拒绝「must be a non-empty array」）。"""
    validated = dto_validation.validate_entity_from_paths_dto(
        {"type": "custom", "name": "x", "files": []}
    )
    assert validated["files"] == []


def test_from_paths_nested_user_desc() -> None:
    """改坏：嵌套前缀 `files.0.` 换成 `files[0].` → 断言红（前缀格式是点号）。"""
    assert _messages(
        {
            "type": "custom",
            "name": "x",
            "files": [{"absolutePath": "C:\\a.png", "user_desc": 5}],
        },
        dto_validation.validate_entity_from_paths_dto,
    ) == ["files.0.user_desc must be a string"]


def test_max_attachments_per_create_constant() -> None:
    """改坏：上限常量改 50 → 断言红（上限是 100）。"""
    assert dto_validation.MAX_ATTACHMENTS_PER_CREATE == 100
