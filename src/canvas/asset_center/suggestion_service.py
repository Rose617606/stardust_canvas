"""资产中心建议服务：建议草稿的创建、列读、通过与驳回。

| 符号 | 职责 |
|---|---|
| `create_suggestion` | 创建建议草稿 |
| `list_pending_suggestions` | 列出待处理建议 |
| `approve_suggestion` | 通过建议并落成实体 |
| `reject_suggestion` | 驳回建议 |

关键语义：

- **创建是「先插后读」**：`suggested_json` 不是合法建议实体时，行**已落库**、
  读时校验抛错 → 请求 500 但行留着，后续 list/approve 都因它继续 500——
  **这是既有行为，不修改**。
- **approve 复用 `create_entity`**：type 锁死取 suggested 的
  （`ApproveSuggestionDto` 不暴露 type，改了会作废 attachmentRefs 的 per-type
  规则）；name/description/schema 是 `??` 回落语义、metadata **只取
  request**（无回落）；实体创建 + 建议标记 approved 在**同一事务**——半截成功
  不可能。
- **approve 的附件引用在事务外先 stat**：缺盘 → 400
  `attachment_file_missing`；byteSize 取自盘上，不是建议里写的数。
- **reject 幂等**：非 pending 原样返回不报错，多窗口 UI 竞态不当 4xx 报。
- **读端点无库回空集合**：`require_write=False` 且库不存在 → `[]`（与实体面
  同一 bundle 语义）。
"""

from __future__ import annotations

import os
from typing import Any

from canvas.asset_center.bundle import AssetCenterBundleOps
from canvas.asset_center.error_envelope import BadRequestError, NotFoundError
from canvas.asset_center.helpers import js_path_join
from canvas.asset_center.service import AssetCenter, _transaction

__all__ = ["AssetCenterSuggestion"]


class AssetCenterSuggestion:
    """资产中心建议服务。"""

    def __init__(
        self,
        bundle_service: AssetCenterBundleOps,
        asset_center: AssetCenter,
    ) -> None:
        self.bundle_service = bundle_service
        self.asset_center = asset_center

    def create_suggestion(self, input_: dict[str, Any]) -> dict[str, Any]:
        """创建一条建议草稿。"""
        bundle = self.bundle_service.get_bundle(require_write=True)
        if bundle is None:
            # `require_write=True` 后 bundle 缺席是防御性分支（正常路径
            # `get_bundle` 会建库），保留该支不删
            raise ValueError("asset center bundle missing after requireWrite")
        return bundle.sug_repo.create(input_)

    def list_pending_suggestions(
        self, limit: int | None = None
    ) -> list[dict[str, Any]]:
        """列出待处理建议。

        limit 缺席 → repo 层默认 100；limit=None 经 repo 的 `?? 100` 同样
        回落 100。
        """
        bundle = self.bundle_service.get_bundle(require_write=False)
        if bundle is None:
            return []
        return bundle.sug_repo.list_pending(
            {"limit": limit} if limit is not None else {}
        )

    def approve_suggestion(
        self, suggestion_id: str, request: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """通过一条待处理建议，并把它落成实体。"""
        if request is None:
            request = {}
        bundle = self.bundle_service.get_bundle(require_write=True)
        if bundle is None:
            raise NotFoundError(
                {
                    "code": "suggestion_not_found",
                    "message": f"建议 {suggestion_id} 不存在",
                }
            )
        sug = bundle.sug_repo.get(suggestion_id)
        if sug is None:
            raise NotFoundError(
                {
                    "code": "suggestion_not_found",
                    "message": f"建议 {suggestion_id} 不存在",
                }
            )
        if sug["status"] != "pending":
            raise BadRequestError(
                {
                    "code": "suggestion_not_pending",
                    "message": (
                        f"Suggestion {suggestion_id} is not pending "
                        f"(status={sug['status']}); cannot approve"
                    ),
                }
            )
        attachment_inputs: list[dict[str, Any]] = []
        for ref in sug["suggested"].get("attachmentRefs") or []:
            abs_blob = js_path_join(bundle.root_path, ref["blobPath"])
            # stat 在事务外先做——缺盘在这里 400 拦下，不进 `create_entity`
            # 的校验链
            try:
                byte_size = os.stat(abs_blob).st_size
            except OSError as error:
                raise BadRequestError(
                    {
                        "code": "attachment_file_missing",
                        "message": (
                            f"建议 {suggestion_id} 引用的文件 "
                            f"{ref['blobPath']} 缺失：{error}"
                        ),
                    }
                ) from error
            attachment_inputs.append(
                {
                    "blobPath": ref["blobPath"],
                    "kind": ref["kind"],
                    "originalFilename": ref["originalFilename"],
                    "byteSize": byte_size,
                }
            )

        def _approve_transaction() -> dict[str, Any]:
            create_input: dict[str, Any] = {
                # type 锁死：request 没有 type 字段
                "type": sug["suggested"]["type"],
                # `??` 回落：name 只回落 suggested 的
                "name": (
                    request["name"]
                    if request.get("name") is not None
                    else sug["suggested"]["name"]
                ),
            }
            # description/schema：request 或 suggested **键在**才给（值 null 也照给，
            # repo 层 `?? ""`/`?? {}` 兜底）
            if "description" in request or "description" in sug["suggested"]:
                create_input["description"] = (
                    request["description"]
                    if request.get("description") is not None
                    else sug["suggested"].get("description")
                )
            if "schema" in request or "schema" in sug["suggested"]:
                create_input["schema"] = (
                    request["schema"]
                    if request.get("schema") is not None
                    else sug["suggested"].get("schema")
                )
            # metadata 只取 request——suggested.metadata 不回落（条件分支没有
            # suggested 半边）
            if "metadata" in request:
                create_input["metadata"] = request["metadata"]
            create_input["attachments"] = attachment_inputs
            entity = self.asset_center.create_entity(create_input)
            bundle.sug_repo.approve(suggestion_id, entity["id"])
            return entity

        entity = _transaction(bundle.store.db, _approve_transaction)
        updated = bundle.sug_repo.get(suggestion_id)
        if updated is None:
            raise ValueError(f"suggestion disappeared after approve: {suggestion_id}")
        return {"entity": entity, "suggestion": updated}

    def reject_suggestion(self, suggestion_id: str) -> dict[str, Any]:
        """驳回一条建议：非 pending 的那一格**原样返回**（不改成 rejected），
        所以重复驳回是幂等的。

        Why 幂等的**出处是 SQL 守卫、不是这一句早退**：挡住重复驳回的是
        `sug_repo.reject` 那条 `UPDATE ... WHERE id = ? AND status =
        'pending'`（0 行受影响 = 空转）。这句早退是**第二层** ⇒ **两层都在
        挡**：单撤任一层仍绿，两层同时撤才红（核对：单撤 = 30
        passed；两层同撤 = 3 failed）。只把幂等挂在这一句上，会让后来人以为
        SQL 守卫是死代码。
        """
        bundle = self.bundle_service.get_bundle(require_write=True)
        if bundle is None:
            raise NotFoundError(
                {
                    "code": "suggestion_not_found",
                    "message": f"建议 {suggestion_id} 不存在",
                }
            )
        sug = bundle.sug_repo.get(suggestion_id)
        if sug is None:
            raise NotFoundError(
                {
                    "code": "suggestion_not_found",
                    "message": f"建议 {suggestion_id} 不存在",
                }
            )
        if sug["status"] != "pending":
            return sug
        bundle.sug_repo.reject(suggestion_id)
        updated = bundle.sug_repo.get(suggestion_id)
        if updated is None:
            raise ValueError(f"suggestion disappeared after reject: {suggestion_id}")
        return updated
