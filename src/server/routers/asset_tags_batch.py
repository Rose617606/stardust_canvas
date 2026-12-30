r"""批量覆写标签路由。

| 路由 | 状态码 | 处理函数 |
|---|---|---|
| `PATCH /api/assets/tags/batch` | 200 | `update_asset_tags_batch_route` → `AssetTags.update_asset_tags_batch`（`canvas/asset_tags.py`） |

**为什么不在 `asset_tags.py` 里加第三条**：本包边界只许新建 `src/server/routers/`
文件——那个文件是标签包二写的，不归本包。服务层的 `update_asset_tags_batch`
（`canvas/asset_tags.py`）已就位且有回归用例钉住，本模块只是它上面的一条
路由 + DTO 闸。

## 契约

- body = `UpdateAssetTagsBatchDto`：白名单唯一键
  `assignments`，`IsArray + ArrayNotEmpty + ArrayMaxSize(500) + ValidateNested
  (each)`；嵌套 `AssetTagAssignmentDto`：`assetId`（IsString + IsNotEmpty）、
  `tagIds`（IsArray + IsString each）。
- 出网体 `{ok: true, updatedAssets: [{id, tagIds}, ...]}`——**每个入参资产一条**、
  `tagIds` 是写后那一份。
- **嵌套违规消息带下标前缀**（`assignments.0.assetId should not be empty`）；
  唯一条目非对象（数字/字符串/null）那一格**不带**前缀
  （`assignments.each value in nested property assignments must be either object
  or array`）；空数组条目**过得了 DTO**（落到服务层 TypeError → 500）。
  以上各格经真跑逐例证实。
- `stripProtoKeys` 递归剥三键；null/原始类型 body 在解析层按 JSON 请求体解析器 strict
  拒（回 `INVALID_JSON`）。
- body 上限 **1MB**：本路由走专用 reader（`asset_tags.py` 的
  `_read_body_within_asset_tags_batch_limit`）——与 `:id/tags` 的 100KB 是
  **两个口径**，别拿单条那条的 reader 套这里。

## 错误体：本边界约定

400 → `INVALID_REQUEST`；资产 404 → `ASSET_NOT_FOUND`；标签 404 →
`CANVAS_TAG_NOT_FOUND`（`canvas_tag_error_response`）；500 → `INTERNAL_ERROR`。
"""

import logging
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from canvas.asset_tags import MAX_CANVAS_TAG_ASSIGNMENTS_PER_BATCH
# 与 asset_tags.py 同一套边界件（路由之间复用兄弟件；asset_tags.py 也这样借
# assets.py 的件）。1MB reader 与失败收口都在那边，本路由与批量突变那条是
# 同一个口径（同一条 reader 函数）。
from server.routers.asset_tags import (
    _asset_tags_failure,
    _asset_tags_service,
    _bad_request,
    _decode_body,
    _first_unknown_key,
    _invalid_json,
    _read_body_within_asset_tags_batch_limit,
    _strip_proto_keys,
)
from server.routers.assets import INVALID_REQUEST_CODE

logger = logging.getLogger(__name__)

router = APIRouter()

UPDATE_ASSET_TAGS_BATCH_PATH = "/api/assets/tags/batch"

# `UpdateAssetTagsBatchDto` 的白名单。
_UPDATE_ASSET_TAGS_BATCH_WHITELIST = frozenset({"assignments"})
# 嵌套 `AssetTagAssignmentDto` 的白名单。
_ASSET_TAG_ASSIGNMENT_WHITELIST = frozenset({"assetId", "tagIds"})

# 校验消息模板（按目标行为逐条真跑证实；组装顺序与下方
# 函数 docstring 一致）。
_ASSIGNMENTS_MAX_MESSAGE = (
    "assignments must contain no more than "
    f"{MAX_CANVAS_TAG_ASSIGNMENTS_PER_BATCH} elements"
)
_ASSIGNMENTS_NOT_EMPTY_MESSAGE = "assignments should not be empty"
_NESTED_ITEM_MUST_BE_OBJECT_MESSAGE = (
    "each value in nested property assignments must be either object or array"
)


def _update_asset_tags_batch_dto_message(payload: Any) -> str | None:
    """`UpdateAssetTagsBatchDto` + 全局管道的校验；违规回**第一句**，合规回 `None`。

    各格经真跑逐例证实，其中三条
    "看着反直觉"的都是真跑结果：

    - assignments 缺失/非数组：**ArrayMaxSize 先报**（约束运行序
      ArrayMaxSize → ArrayNotEmpty → IsArray，undefined 上三个都失败、取第一句）；
    - 条目非对象（数字/字符串/null）：ValidateNested 的 each 消息**不带下标**；
      非空数组条目**带下标**（`assignments.0.each value ...`）；
    - 空数组条目过得了 DTO——落到服务层 `assignment.assetId` 读不出来 → 500
      （服务侧 TypeError）。
    """
    if isinstance(payload, list):
        if payload:
            return "property 0 should not exist"
        return _ASSIGNMENTS_MAX_MESSAGE
    if not isinstance(payload, dict):
        return _ASSIGNMENTS_MAX_MESSAGE
    _strip_proto_keys(payload)
    unknown = _first_unknown_key(payload, _UPDATE_ASSET_TAGS_BATCH_WHITELIST)
    if unknown is not None:
        return f"property {unknown} should not exist"
    assignments = payload.get("assignments")
    if not isinstance(assignments, list):
        return _ASSIGNMENTS_MAX_MESSAGE
    if len(assignments) > MAX_CANVAS_TAG_ASSIGNMENTS_PER_BATCH:
        return _ASSIGNMENTS_MAX_MESSAGE
    if not assignments:
        return _ASSIGNMENTS_NOT_EMPTY_MESSAGE
    for index, assignment in enumerate(assignments):
        if isinstance(assignment, list):
            if not assignment:
                continue  # 空数组条目过 DTO（真跑证实）→ 服务层 500
            return f"assignments.{index}.{_NESTED_ITEM_MUST_BE_OBJECT_MESSAGE}"
        if not isinstance(assignment, dict):
            return f"assignments.{_NESTED_ITEM_MUST_BE_OBJECT_MESSAGE}"
        unknown = _first_unknown_key(assignment, _ASSET_TAG_ASSIGNMENT_WHITELIST)
        if unknown is not None:
            return f"assignments.{index}.property {unknown} should not exist"
        asset_id = assignment.get("assetId")
        if asset_id is None or asset_id == "":
            return f"assignments.{index}.assetId should not be empty"
        if not isinstance(asset_id, str):
            return f"assignments.{index}.assetId must be a string"
        tag_ids = assignment.get("tagIds")
        if not isinstance(tag_ids, list):
            if not isinstance(tag_ids, str):
                return f"assignments.{index}.each value in tagIds must be a string"
            return f"assignments.{index}.tagIds must be an array"
        if any(not isinstance(item, str) for item in tag_ids):
            return f"assignments.{index}.each value in tagIds must be a string"
    return None


@router.patch(UPDATE_ASSET_TAGS_BATCH_PATH)
async def update_asset_tags_batch_route(request: Request) -> Any:
    """`PATCH /api/assets/tags/batch` → 200 `{ok, updatedAssets}`。"""
    # 1MB：本路由的专用 reader。
    raw = await _read_body_within_asset_tags_batch_limit(request)
    if raw is None:
        from server.app import _payload_too_large

        return _payload_too_large()
    payload = _decode_body(raw)
    if payload is None:
        return _invalid_json()
    message = _update_asset_tags_batch_dto_message(payload)
    if message is not None:
        return _bad_request(message)
    try:
        result = _asset_tags_service(request).update_asset_tags_batch(payload["assignments"])
    except Exception as error:  # noqa: BLE001 — 服务层异常 → 统一边界体
        return _asset_tags_failure(error)
    return result


__all__ = [
    "UPDATE_ASSET_TAGS_BATCH_PATH",
    "router",
    "update_asset_tags_batch_route",
]
