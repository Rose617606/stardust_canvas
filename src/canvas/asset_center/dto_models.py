"""asset-center 的 DTO 校验规则集（Pydantic v2 模型层＋消息契约表）。

本模块声明 14 个模型与 14 项消息契约（`MESSAGE_CONTRACTS`）：模型的字段名、
声明顺序、约束值三者与消息契约表的属性序、校验项序完全一致
（`tests/canvas/test_dto_models_equivalence.py` 逐规格全等对照）。模型配置
`extra="forbid"` 对应「未知键拒收」；成功路径由调用方取原始输入（不做
`model_dump`——模型值只用于通过/拒绝判定）。

判据约定（校验规则集的产品语义）：

- `nest_is_int`：接受整值数字（`3.0` 也算整数），**拒绝**数字字符串与布尔
  （布尔不是数字）——不做跨类型转换；
- `nest_is_number`：接受 int / float，拒绝布尔；
- `nest_is_string`：只接受 str（不做数值→字符串转换）；
- `nest_is_not_empty`：拒绝空串（null / 缺席由可选字段语义处理）；
- `nest_is_object`：只接受 dict（数组不是对象）；
- `nest_is_array`：只接受 list；
- `array_max_size` / `array_not_empty`：非数组即失败，再判长度；
- `is_in_strict`：白名单按「同类型且等值」匹配，避免 `True` 与 `1` 混同。

`dto_validation` 的公开入口用本模块的模型做通过/拒绝判定，并按消息契约表生成
对外错误消息（文案、顺序、嵌套前缀受 golden 全量比对钉住）。
"""

from __future__ import annotations

import warnings
from contextlib import contextmanager
from typing import Annotated, Any, Callable, Collection, Final, Iterator

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from canvas.asset_center.attachment_validator import (
    ATTACHMENT_KINDS,
    ENTITY_TYPES,
)
from canvas.vault_store.dependencies_repo import ASSET_ROLES, MAX_LINEAGE_DEPTH

# 三个约束量的单一出处（`dto_validation` 直接引用本模块的同名常量，不再另写值）。
MAX_ATTACHMENTS_PER_CREATE: Final = 100
MAX_INPUT_INDEX: Final = 1_000_000
SUGGESTION_SOURCES: Final[tuple[str, ...]] = ("chat", "batch_ai_onboarding")


# ── 判据（校验规则集的原生实现）────────────────────────────────


def nest_is_int(value: Any) -> Any:
    """整数判据：整值 float 通过，数字字符串与布尔拒绝。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("not an integer")
    if isinstance(value, float) and not value.is_integer():
        raise ValueError("not an integer")
    return value


def nest_is_number(value: Any) -> Any:
    """数字判据：int / float 通过，布尔拒绝。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("not a number")
    return value


def nest_is_string(value: Any) -> Any:
    """字符串判据：只接受 str（不做跨类型转换）。"""
    if not isinstance(value, str):
        raise ValueError("not a string")
    return value


def nest_is_not_empty(value: Any) -> Any:
    """非空判据：拒绝空串；null / 缺席由可选字段语义处理。"""
    if value == "":
        raise ValueError("empty")
    return value


def nest_is_object(value: Any) -> Any:
    """对象判据：只接受 dict（数组拒绝）。"""
    if not isinstance(value, dict):
        raise ValueError("not an object")
    return value


def nest_is_array(value: Any) -> Any:
    """数组判据：只接受 list。"""
    if not isinstance(value, list):
        raise ValueError("not an array")
    return value


def array_max_size(limit: int) -> Callable[[Any], Any]:
    """数组上界判据：非数组即失败，长度超过 limit 失败。"""

    def _check(value: Any) -> Any:
        if not isinstance(value, list) or len(value) > limit:
            raise ValueError("array too large")
        return value

    return _check


def array_not_empty(value: Any) -> Any:
    """数组非空判据：非数组即失败，空数组失败。"""
    if not isinstance(value, list) or not value:
        raise ValueError("array empty")
    return value


def is_in_strict(allowed: Collection[Any]) -> Callable[[Any], Any]:
    """白名单判据：同类型且等值才算命中（布尔与数字不混同）。"""
    allowed_values = tuple(allowed)

    def _check(value: Any) -> Any:
        for candidate in allowed_values:
            if type(value) is type(candidate) and value == candidate:
                return value
        raise ValueError("not in allowed values")

    return _check


# `schema` 是必须保留的字段名（模型字段序即校验序）；Pydantic 会因它遮蔽
# `BaseModel` 的同名属性发 UserWarning——只在本模块建类时局部忽略这一条。
@contextmanager
def _schema_shadow_warning_ignored() -> Iterator[None]:
    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore",
            message=r'Field name "schema" .* shadows an attribute in parent "BaseModel"',
            category=UserWarning,
        )
        yield


# ── 共享字段形状（元数据即约束值，对照测试直接读 metadata 核对）────────


StrictString = Annotated[str, BeforeValidator(nest_is_string)]
RequiredString = Annotated[
    str,
    BeforeValidator(nest_is_string),
    BeforeValidator(nest_is_not_empty),
    Field(min_length=1),
]
OptionalString = StrictString | None
OptionalObject = Annotated[dict[str, Any], BeforeValidator(nest_is_object)] | None


# ── 14 个模型（字段名/顺序/约束值照 MESSAGE_CONTRACTS）─────────────────


class AttachmentInputDto(BaseModel):
    model_config = ConfigDict(extra="forbid")

    blobPath: RequiredString
    kind: Annotated[str, BeforeValidator(is_in_strict(ATTACHMENT_KINDS))]
    originalFilename: RequiredString
    byteSize: Annotated[int, BeforeValidator(nest_is_int), Field(ge=0)]
    meta: OptionalObject = None


AttachmentList = Annotated[
    list[AttachmentInputDto],
    BeforeValidator(nest_is_array),
    BeforeValidator(array_max_size(MAX_ATTACHMENTS_PER_CREATE)),
    Field(max_length=MAX_ATTACHMENTS_PER_CREATE),
]


with _schema_shadow_warning_ignored():

    class CreateEntityDto(BaseModel):
        model_config = ConfigDict(extra="forbid")

        type: Annotated[str, BeforeValidator(is_in_strict(ENTITY_TYPES))]
        name: RequiredString
        description: OptionalString = None
        schema: OptionalObject = None
        metadata: OptionalObject = None
        attachments: AttachmentList | None = None


with _schema_shadow_warning_ignored():

    class UpdateEntityDto(BaseModel):
        model_config = ConfigDict(extra="forbid")

        type: Annotated[str, BeforeValidator(is_in_strict(ENTITY_TYPES))] | None = None
        name: OptionalString = None
        description: OptionalString = None
        schema: OptionalObject = None
        metadata: OptionalObject = None
        attachments: AttachmentList | None = None


class EntityFromPathsFileDto(BaseModel):
    model_config = ConfigDict(extra="forbid")

    absolutePath: RequiredString
    user_desc: OptionalString = None


FilesList = Annotated[
    list[EntityFromPathsFileDto],
    BeforeValidator(nest_is_array),
    BeforeValidator(array_max_size(MAX_ATTACHMENTS_PER_CREATE)),
    Field(max_length=MAX_ATTACHMENTS_PER_CREATE),
]


class CreateEntityFromPathsDto(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Annotated[str, BeforeValidator(is_in_strict(ENTITY_TYPES))]
    name: RequiredString
    description: OptionalString = None
    metadata: OptionalObject = None
    files: FilesList
    workspaceRootForVault: OptionalString = None


class AppendAttachmentFromWorkspaceDto(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workspaceRelPath: OptionalString = None
    absolutePath: OptionalString = None
    user_desc: OptionalString = None


class PatchAttachmentPromptDto(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: RequiredString


class DropToCanvasPositionDto(BaseModel):
    model_config = ConfigDict(extra="forbid")

    x: Annotated[float, BeforeValidator(nest_is_number)]
    y: Annotated[float, BeforeValidator(nest_is_number)]


class DropToCanvasDto(BaseModel):
    model_config = ConfigDict(extra="forbid")

    position: Annotated[DropToCanvasPositionDto, BeforeValidator(nest_is_object)] | None = None
    attachmentIds: (
        Annotated[
            list[StrictString],
            BeforeValidator(array_not_empty),
            Field(min_length=1),
        ]
        | None
    ) = None


class MaterializeDto(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workspacePath: RequiredString


class CreateSuggestionDto(BaseModel):
    model_config = ConfigDict(extra="forbid")

    suggested: Annotated[dict[str, Any], BeforeValidator(nest_is_object)]
    source: Annotated[str, BeforeValidator(is_in_strict(SUGGESTION_SOURCES))]
    sourceChatId: OptionalString = None
    sourceAgentCallId: OptionalString = None


with _schema_shadow_warning_ignored():

    class ApproveSuggestionDto(BaseModel):
        model_config = ConfigDict(extra="forbid")

        name: OptionalString = None
        description: OptionalString = None
        schema: OptionalObject = None
        metadata: OptionalObject = None


class AddDependencyDto(BaseModel):
    model_config = ConfigDict(extra="forbid")

    child_id: RequiredString
    parent_id: OptionalString = None
    role: Annotated[str, BeforeValidator(is_in_strict(ASSET_ROLES))]
    input_index: (
        Annotated[
            int,
            BeforeValidator(nest_is_int),
            Field(ge=0, le=MAX_INPUT_INDEX),
        ]
        | None
    ) = None
    operation: OptionalString = None
    metadata: OptionalObject = None


class LineageQueryDto(BaseModel):
    model_config = ConfigDict(extra="forbid")

    depth: (
        Annotated[
            int,
            BeforeValidator(nest_is_int),
            Field(ge=1, le=MAX_LINEAGE_DEPTH),
        ]
        | None
    ) = None


# 规格名 → 模型（d2 的适配层与对照测试共用）。
DTO_MODELS: dict[str, type[BaseModel]] = {
    "attachment_input": AttachmentInputDto,
    "create_entity": CreateEntityDto,
    "update_entity": UpdateEntityDto,
    "from_paths_file": EntityFromPathsFileDto,
    "from_paths": CreateEntityFromPathsDto,
    "append_from_workspace": AppendAttachmentFromWorkspaceDto,
    "patch_prompt": PatchAttachmentPromptDto,
    "drop_to_canvas_position": DropToCanvasPositionDto,
    "drop_to_canvas": DropToCanvasDto,
    "materialize": MaterializeDto,
    "create_suggestion": CreateSuggestionDto,
    "approve_suggestion": ApproveSuggestionDto,
    "add_dependency": AddDependencyDto,
    "lineage_query": LineageQueryDto,
}


# ── 消息契约表（对外错误消息的字段序与校验项序）────────────────

# 校验项类型名（消息契约表的元组首项）。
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

# 元素级校验标记（数组元素逐项判定使用）。
_EACH = "each"

_ATTACHMENT_INPUT_PROPERTIES = [
    ("blobPath", [(_KIND_IS_STRING,), (_KIND_IS_NOT_EMPTY,)]),
    ("kind", [(_KIND_IS_IN, tuple(ATTACHMENT_KINDS))]),
    ("originalFilename", [(_KIND_IS_STRING,), (_KIND_IS_NOT_EMPTY,)]),
    ("byteSize", [(_KIND_IS_INT,), (_KIND_MIN, 0)]),
    ("meta", [(_KIND_OPTIONAL,), (_KIND_IS_OBJECT,)]),
]

_CREATE_ENTITY_PROPERTIES = [
    ("type", [(_KIND_IS_IN, tuple(ENTITY_TYPES))]),
    ("name", [(_KIND_IS_STRING,), (_KIND_IS_NOT_EMPTY,)]),
    ("description", [(_KIND_OPTIONAL,), (_KIND_IS_STRING,)]),
    ("schema", [(_KIND_OPTIONAL,), (_KIND_IS_OBJECT,)]),
    ("metadata", [(_KIND_OPTIONAL,), (_KIND_IS_OBJECT,)]),
    (
        "attachments",
        [
            (_KIND_OPTIONAL,),
            (_KIND_IS_ARRAY,),
            (_KIND_ARRAY_MAX_SIZE, MAX_ATTACHMENTS_PER_CREATE),
            (_KIND_NESTED, "attachment_input", _EACH),
        ],
    ),
]

_UPDATE_ENTITY_PROPERTIES = [
    ("type", [(_KIND_OPTIONAL,), (_KIND_IS_IN, tuple(ENTITY_TYPES))]),
    ("name", [(_KIND_OPTIONAL,), (_KIND_IS_STRING,)]),
    ("description", [(_KIND_OPTIONAL,), (_KIND_IS_STRING,)]),
    ("schema", [(_KIND_OPTIONAL,), (_KIND_IS_OBJECT,)]),
    ("metadata", [(_KIND_OPTIONAL,), (_KIND_IS_OBJECT,)]),
    (
        "attachments",
        [
            (_KIND_OPTIONAL,),
            (_KIND_IS_ARRAY,),
            (_KIND_ARRAY_MAX_SIZE, MAX_ATTACHMENTS_PER_CREATE),
            (_KIND_NESTED, "attachment_input", _EACH),
        ],
    ),
]

_ENTITY_FROM_PATHS_FILE_PROPERTIES = [
    ("absolutePath", [(_KIND_IS_STRING,), (_KIND_IS_NOT_EMPTY,)]),
    ("user_desc", [(_KIND_OPTIONAL,), (_KIND_IS_STRING,)]),
]

_ENTITY_FROM_PATHS_PROPERTIES = [
    ("type", [(_KIND_IS_IN, tuple(ENTITY_TYPES))]),
    ("name", [(_KIND_IS_STRING,), (_KIND_IS_NOT_EMPTY,)]),
    ("description", [(_KIND_OPTIONAL,), (_KIND_IS_STRING,)]),
    ("metadata", [(_KIND_OPTIONAL,), (_KIND_IS_OBJECT,)]),
    (
        "files",
        [
            (_KIND_IS_ARRAY,),
            (_KIND_ARRAY_MAX_SIZE, MAX_ATTACHMENTS_PER_CREATE),
            (_KIND_NESTED, "from_paths_file", _EACH),
        ],
    ),
    ("workspaceRootForVault", [(_KIND_OPTIONAL,), (_KIND_IS_STRING,)]),
]

_APPEND_FROM_WORKSPACE_PROPERTIES = [
    ("workspaceRelPath", [(_KIND_OPTIONAL,), (_KIND_IS_STRING,)]),
    ("absolutePath", [(_KIND_OPTIONAL,), (_KIND_IS_STRING,)]),
    ("user_desc", [(_KIND_OPTIONAL,), (_KIND_IS_STRING,)]),
]

_PATCH_PROMPT_PROPERTIES = [
    ("prompt", [(_KIND_IS_STRING,), (_KIND_IS_NOT_EMPTY,)]),
]

_DROP_TO_CANVAS_POSITION_PROPERTIES = [
    ("x", [(_KIND_IS_NUMBER,)]),
    ("y", [(_KIND_IS_NUMBER,)]),
]

_DROP_TO_CANVAS_PROPERTIES = [
    (
        "position",
        [
            (_KIND_OPTIONAL,),
            (_KIND_IS_OBJECT,),
            (_KIND_NESTED, "drop_to_canvas_position"),
        ],
    ),
    (
        "attachmentIds",
        [
            (_KIND_OPTIONAL,),
            (_KIND_IS_ARRAY,),
            (_KIND_ARRAY_NOT_EMPTY,),
            (_KIND_IS_STRING, _EACH),
        ],
    ),
]

_MATERIALIZE_PROPERTIES = [
    ("workspacePath", [(_KIND_IS_STRING,), (_KIND_IS_NOT_EMPTY,)]),
]

_CREATE_SUGGESTION_PROPERTIES = [
    ("suggested", [(_KIND_IS_OBJECT,)]),
    ("source", [(_KIND_IS_IN, tuple(SUGGESTION_SOURCES))]),
    ("sourceChatId", [(_KIND_OPTIONAL,), (_KIND_IS_STRING,)]),
    ("sourceAgentCallId", [(_KIND_OPTIONAL,), (_KIND_IS_STRING,)]),
]

_APPROVE_SUGGESTION_PROPERTIES = [
    ("name", [(_KIND_OPTIONAL,), (_KIND_IS_STRING,)]),
    ("description", [(_KIND_OPTIONAL,), (_KIND_IS_STRING,)]),
    ("schema", [(_KIND_OPTIONAL,), (_KIND_IS_OBJECT,)]),
    ("metadata", [(_KIND_OPTIONAL,), (_KIND_IS_OBJECT,)]),
]

_ADD_DEPENDENCY_PROPERTIES = [
    ("child_id", [(_KIND_IS_STRING,), (_KIND_IS_NOT_EMPTY,)]),
    ("parent_id", [(_KIND_OPTIONAL,), (_KIND_IS_STRING,)]),
    ("role", [(_KIND_IS_IN, tuple(ASSET_ROLES))]),
    (
        "input_index",
        [
            (_KIND_OPTIONAL,),
            (_KIND_IS_INT,),
            (_KIND_MIN, 0),
            (_KIND_MAX, MAX_INPUT_INDEX),
        ],
    ),
    ("operation", [(_KIND_OPTIONAL,), (_KIND_IS_STRING,)]),
    ("metadata", [(_KIND_OPTIONAL,), (_KIND_IS_OBJECT,)]),
]

_LINEAGE_QUERY_PROPERTIES = [
    (
        "depth",
        [
            (_KIND_OPTIONAL,),
            (_KIND_IS_INT,),
            (_KIND_MIN, 1),
            (_KIND_MAX, MAX_LINEAGE_DEPTH),
        ],
    ),
]

# 该表的次序就是对外错误消息的产出次序（字段序与校验项次序即契约；受 golden 163 条全量比对钉住）。
MESSAGE_CONTRACTS: dict[str, dict[str, list[tuple[Any, ...]]]] = {
    "attachment_input": dict(_ATTACHMENT_INPUT_PROPERTIES),
    "create_entity": dict(_CREATE_ENTITY_PROPERTIES),
    "update_entity": dict(_UPDATE_ENTITY_PROPERTIES),
    "from_paths_file": dict(_ENTITY_FROM_PATHS_FILE_PROPERTIES),
    "from_paths": dict(_ENTITY_FROM_PATHS_PROPERTIES),
    "append_from_workspace": dict(_APPEND_FROM_WORKSPACE_PROPERTIES),
    "patch_prompt": dict(_PATCH_PROMPT_PROPERTIES),
    "drop_to_canvas_position": dict(_DROP_TO_CANVAS_POSITION_PROPERTIES),
    "drop_to_canvas": dict(_DROP_TO_CANVAS_PROPERTIES),
    "materialize": dict(_MATERIALIZE_PROPERTIES),
    "create_suggestion": dict(_CREATE_SUGGESTION_PROPERTIES),
    "approve_suggestion": dict(_APPROVE_SUGGESTION_PROPERTIES),
    "add_dependency": dict(_ADD_DEPENDENCY_PROPERTIES),
    "lineage_query": dict(_LINEAGE_QUERY_PROPERTIES),
}
