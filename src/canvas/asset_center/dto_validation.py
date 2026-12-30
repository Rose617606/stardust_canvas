"""asset-center DTO 校验入口（Pydantic 模型判定＋产品错误消息）。

11 个公开 `validate_*` 入口各对应一个规格名（14 个规格中的 3 个嵌套专属规格
由父规格内部复用）：模型判定请求通过/拒绝（`dto_models.DTO_MODELS`），拒绝时
由消息适配层（`dto_adapter`）按 `MESSAGE_CONTRACTS` 的字段序与校验项序生成
产品 `messages` 表；通过时返回 body 原样（浅拷贝）。

错误消息的文案、顺序与嵌套前缀是产品契约，受
`tests/fixtures/dto_nest_cases.json` 的 163 条全量比对钉住。body 形状：
dict 原样；list 按下标键（`"0"`,`"1"`…）；其余原语（含 None）无自有键。

边界：新增 DTO 规格时，在 `dto_models` 加模型与消息契约表项，并在这里加入口。
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from canvas.asset_center.dto_adapter import nest_messages
from canvas.asset_center.dto_models import (
    DTO_MODELS,
    MAX_ATTACHMENTS_PER_CREATE,
    MAX_INPUT_INDEX,
    SUGGESTION_SOURCES,
)


class DtoValidationError(Exception):
    """DTO 校验失败：`messages` = 拍平后的字符串表（路由层拼信封）。"""

    def __init__(self, messages: list[str]) -> None:
        super().__init__("; ".join(messages))
        self.messages = messages


def _validate(spec_name: str, body: Any) -> list[str]:
    """模型判定＋消息适配：通过回空表，拒绝回产品消息表。

    body 形状照实例化语义：dict → 键原样；list → 下标键（`"0"`,`"1"`…）；
    其余原语（含 None）→ 无自有键（无未知键错误）。
    """
    if isinstance(body, list):
        keyed = {str(index): value for index, value in enumerate(body)}
    elif isinstance(body, dict):
        keyed = body
    else:
        keyed = {}
    try:
        DTO_MODELS[spec_name].model_validate(keyed)
    except ValidationError as error:
        return nest_messages(spec_name, body, error)
    return []


def _validate_or_raise(spec_name: str, body: Any) -> dict[str, Any]:
    messages = _validate(spec_name, body)
    if messages:
        raise DtoValidationError(messages)
    # 成功时的"校验后值"：无未知键 → body 原样（浅拷贝防调用方改动）
    return dict(body) if isinstance(body, dict) else {}


def validate_create_entity_dto(body: Any) -> dict[str, Any]:
    """创建实体请求的校验入口。"""
    return _validate_or_raise("create_entity", body)


def validate_update_entity_dto(body: Any) -> dict[str, Any]:
    """更新实体请求的校验入口。"""
    return _validate_or_raise("update_entity", body)


def validate_entity_from_paths_dto(body: Any) -> dict[str, Any]:
    """按路径创建实体请求的校验入口。"""
    return _validate_or_raise("from_paths", body)


def validate_append_attachment_from_workspace_dto(body: Any) -> dict[str, Any]:
    """从工作区追加附件请求的校验入口（M6-c #9）。"""
    return _validate_or_raise("append_from_workspace", body)


def validate_patch_attachment_prompt_dto(body: Any) -> dict[str, Any]:
    """修改附件提示词请求的校验入口（M6-c #31）。"""
    return _validate_or_raise("patch_prompt", body)


def validate_drop_to_canvas_dto(body: Any) -> dict[str, Any]:
    """拖入画布请求的校验入口（M6-d #14）。"""
    return _validate_or_raise("drop_to_canvas", body)


def validate_materialize_dto(body: Any) -> dict[str, Any]:
    """物化请求的校验入口（M6-d #13）。"""
    return _validate_or_raise("materialize", body)


def validate_create_suggestion_dto(body: Any) -> dict[str, Any]:
    """创建建议请求的校验入口（M6-e #26）。"""
    return _validate_or_raise("create_suggestion", body)


def validate_approve_suggestion_dto(body: Any) -> dict[str, Any]:
    """确认建议请求的校验入口（M6-e #28）。"""
    return _validate_or_raise("approve_suggestion", body)


def validate_add_dependency_dto(body: Any) -> dict[str, Any]:
    """新增依赖请求的校验入口（D8-B）。"""
    return _validate_or_raise("add_dependency", body)


def validate_lineage_query_dto(body: Any) -> dict[str, Any]:
    """依赖图上游查询的校验入口（D8-B）。

    ⚠️ 入参是**转换后**的查询对象：`depth` 要预先过
    `canvas.number_parse.parse_number`，非数用 `math.nan` 占位
    （`None` 会被可选语义当缺席跳过）。
    """
    return _validate_or_raise("lineage_query", body)
