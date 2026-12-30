"""资产中心服务 · 实体半面。

本模块提供资产中心服务的实体读写方法，并同时承载附件面与物化面：

- 实体：`list_entities` / `get_library_status` / `list_workspace_refs` /
  `get_entity` / `get_entity_canvas` / `resolve_entity_with_attachments` /
  `create_entity` / `validate_attachments` / `insert_attachments` /
  `update_entity` / `search`。
- 封面：`get_entity_cover_blob` / `resolve_blob_path` / `cleanup_replaced_cover` /
  `validate_cover_metadata`。
- 物化与全局删：`delete_entity_global` / `rename_blob_for_trash` /
  `unmaterialize_from_workspace` / `materialize`。
- 附件：`get_attachment_blob` / `get_uploaded_blob` / `get_attachment_detail` /
  `lookup_attachment_by_materialized_path` / `patch_attachment_prompt_if_empty` /
  `get_attachment_by_id` / `find_entity_by_id`。

**不在本模块范围**：库级重置、切换根目录、清空（bundle 层承担前两项）；
`get_uploaded_blob` 的两条上传路由因 ffmpeg 硬卡不建。

关键语义：

- **读端点不建库**：`get_bundle(require_write=False)` 且库不存在 → `None` →
  回空集合；`get_entity` 对 None bundle 翻 404。
- **`create_entity` 的附件写入是单事务**：校验全部在事务之外，回滚路径罕见；
  事务内失败不落半截行。
- **`update_entity` 两条分支**：无 `attachments` 走快路径（type 变更时 schema
  清空）；有 `attachments` 走「删除全部旧附件 + 重插」的整组替换
  （`attachments: []` 是蓄意的清空）。
- **`resolve_blob_path` 的根边界**：字符串形状检查 + 绝对路径 + `attachments/`
  前缀 + 空字节 + `.`/`..` 段，全过之后再做 resolve 后的 startsWith 兜底
  （挡符号链接逃逸）。
"""

from __future__ import annotations

import logging
import ntpath
import os
import re
from typing import Any

from canvas import internal_storage
from canvas.asset_center import helpers, repo
from canvas.asset_center.attachment_validator import (
    validate_attachment_count,
    validate_attachment_format,
)
from canvas.asset_center.bundle import AssetCenterBundle, AssetCenterBundleOps
from canvas.asset_center.error_envelope import BadRequestError, NotFoundError
from canvas.asset_center.helpers import js_path_join
from canvas.asset_center.materialized_names import compute_materialized_names
from canvas.asset_center.materializer import MaterializeStateError
from canvas.asset_center.symlink_dir import _js_errno_code, _rm
from canvas.value_semantics import trim_text

logger = logging.getLogger(__name__)

# 物化路径反查：接受 `INTERNAL_DIR_NAMES` 里的全部目录名（新旧两代）；捕获组保持 (entityId, filename)。
MATERIALIZED_PATH_PATTERN = re.compile(
    r"(?:" + "|".join(re.escape(name) for name in internal_storage.INTERNAL_DIR_NAMES)
    + r")/materialized-entities/([^/]+)/(.+)$"
)


def _transaction(db: Any, function: Any) -> Any:
    """把一段写操作包成原子事务：异常回滚、正常提交。

    Why 显式 BEGIN/COMMIT/ROLLBACK 而不是 `with db:`：Python 3.14 的
    `sqlite3` 上下文管理器**进时不发 BEGIN**（Python 3.14 的行为：`with db:` 后
    `in_transaction` 仍 False），`_run` 的事务外补 commit 判据会在第一句 DML
    处把事务提交掉——「异常回滚 + 正常提交」的真原子只有显式三句能做到，
    `with db:` 只做到了正常提交半边（由原子性单测抓出）。

    ⚠️ **命门在"读的时机"，不是"补 commit"这件事本身**：`repo._run` 是
    **执行前**读一次 `db.in_transaction`（那句赋值排在 `db.execute(...)`
    **之前**），读到的 False 才让补 commit 触发；**执行后**读会读到隐式
    BEGIN 已经发过的 True，"第一句 DML 被当场提交掉"这一格就不成立、结论整个
    反过来。记在这里，免得后来者把同一个探针做错一遍。
    Why 嵌套走 SAVEPOINT：本仓库 approve→create_entity 是真实嵌套调用
    （suggestion_service 的事务体里再进 service 的事务助手），裸 BEGIN 会在
    sqlite3 报「transaction within a transaction」，所以嵌套层改用 SAVEPOINT。
    """
    # ★ 整个事务进连接锁：写事务互斥后，in_transaction 判定与 SAVEPOINT 嵌套
    # 不再可能被并发写搅乱（两线程并发进 _transaction 的 SAVEPOINT 互搅已跑过验证
    # 复现）。锁内 function() 再调 repo 三助手时同锁重入（RLock），无死锁。
    with repo._DB_LOCK:
        if db.in_transaction:
            db.execute("SAVEPOINT asset_center_txn")
            try:
                result = function()
            except BaseException:
                db.execute("ROLLBACK TO asset_center_txn")
                db.execute("RELEASE asset_center_txn")
                raise
            db.execute("RELEASE asset_center_txn")
            return result
        db.execute("BEGIN")
        try:
            result = function()
        except BaseException:
            db.rollback()
            raise
        db.commit()
        return result


def _conditionally_present(
    source: dict[str, Any], target: dict[str, Any], key: str
) -> None:
    """按「键在才算给」的语义把可选项放进目标字典——None 值也照常写入
    （`??` 语义由 repo 层兜）；三处调用同一形状。"""
    if key in source:
        target[key] = source[key]


def _metadata_for_attachment_replace(
    source: Any,
    source_given: bool,
    retained_blob_paths: set[str],
) -> tuple[bool, Any]:
    """附件整组替换后的 metadata 修正（两个写口共用）。

    Why 抽到模块级：`AssetCenter.update_entity` 与
    `AssetCenterZipIo.overwrite_entity_from_import` 都是「整组替换附件」的
    写口，判据必须同源——只修一条路会让另一条继续留下悬空封面（取封面回
    `attachment_file_missing`）。

    `retained_blob_paths` ＝ 本次写入后仍被承载的 blob：新附件行；导入覆盖时还包括
    本次刚写出的 `cover.png`（它按 manifest.cover 单独落盘，不在附件行里，但绝对
    有效）。有效 metadata 里的 `coverBlobPath` 若不在其中 ⇒ 删键而不是置空串——
    与渲染端清封面的口径一致；后端所有读点对缺键/空串同判 falsy
    （`validate_cover_metadata` 的 `if not cover_blob_path`）。返回
    `(是否要写回 metadata, 写回值)`；没改动时返回原对象，调用方据此保持原样：
    没给 metadata 就完全不写 metadata。
    """
    metadata = dict(source) if isinstance(source, dict) else {}
    cover_blob_path = metadata.get("coverBlobPath")
    if not cover_blob_path:
        return source_given, source
    if cover_blob_path in retained_blob_paths:
        return source_given, source
    metadata.pop("coverBlobPath", None)
    return True, metadata


class AssetCenter:
    """资产中心服务：实体、附件、物化与封面的读写面。"""

    def __init__(
        self,
        bundle_service: AssetCenterBundleOps,
        trash_service: Any = None,
    ) -> None:
        # trash_service 供 delete_entity_global 等回收路径使用；构造器留槽，默认不注入（回落到 _rm）
        self.bundle_service = bundle_service
        self.trash_service = trash_service

    def _get_bundle(self, require_write: bool) -> AssetCenterBundle | None:
        return self.bundle_service.get_bundle(require_write=require_write)

    # ── Entity endpoints ───────────────────────────────────────

    def list_entities(self, opts: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """列出实体，并输出封面诊断计数。"""
        options = opts or {}
        bundle = self._get_bundle(False)
        if bundle is None:
            return []
        entities = bundle.ent_repo.list(options)
        cover_entities = [entity for entity in entities if entity.get("coverUrl")]
        fallback_only_ids = [
            entity["id"]
            for entity in entities
            if not entity.get("coverUrl") and entity.get("thumbnailUrl")
        ][:12]
        logger.info(
            "[cover-diagnostic] list_entities count=%d coverCount=%d opts=%s "
            "coverEntityIds=%s fallbackOnlyIds=%s",
            len(entities),
            len(cover_entities),
            repo._json_dumps(options),
            ",".join(entity["id"] for entity in cover_entities[:12]),
            ",".join(fallback_only_ids),
        )
        return entities

    def get_library_status(self) -> dict[str, bool]:
        """资产中心库是否已初始化。"""
        return {"initialized": self.bundle_service.has_database()}

    def list_workspace_refs(self, workspace_path: str) -> list[dict[str, Any]]:
        """列出某工作区的实体引用行。"""
        bundle = self._get_bundle(False)
        if bundle is None:
            return []
        return bundle.ref_repo.list_by_workspace(workspace_path)

    def get_entity(self, entity_id: str) -> dict[str, Any]:
        """按 id 取实体；库或实体缺失都翻 404 `entity_not_found`。"""
        bundle = self._get_bundle(False)
        if bundle is None:
            raise NotFoundError(
                {"code": "entity_not_found", "message": f"实体 {entity_id} 不存在"}
            )
        entity = bundle.ent_repo.get(entity_id)
        if entity is None:
            raise NotFoundError(
                {"code": "entity_not_found", "message": f"实体 {entity_id} 不存在"}
            )
        return entity

    def get_entity_canvas(self, entity_id: str) -> dict[str, Any]:
        """取实体及其附件列表（画布视图形状）。"""
        resolved = self.resolve_entity_with_attachments(entity_id)
        if resolved is None:
            raise NotFoundError(
                {"code": "entity_not_found", "message": f"实体 {entity_id} 不存在"}
            )
        return {**resolved["entity"], "attachments": resolved["attachments"]}

    def resolve_entity_with_attachments(
        self, entity_id: str
    ) -> dict[str, Any] | None:
        """取实体、按 ord 排序的附件与资产根路径；缺失返回 None。"""
        bundle = self._get_bundle(False)
        if bundle is None:
            return None
        entity = bundle.ent_repo.get(entity_id)
        if entity is None:
            return None
        attachments = sorted(
            bundle.att_repo.list_by_entity(entity_id),
            key=lambda attachment: attachment["ord"],
        )
        return {"entity": entity, "attachments": attachments, "rootPath": bundle.root_path}

    def create_entity(self, input_: dict[str, Any]) -> dict[str, Any]:
        """创建实体；带附件时实体行与附件行在同一事务写入。"""
        bundle = self._get_bundle(True)
        if bundle is None:
            raise ValueError("asset center bundle missing after requireWrite")
        attachments = input_.get("attachments")
        if attachments is None:
            attachments = []
        self.validate_cover_metadata(bundle, input_.get("metadata"))
        self.validate_attachments(bundle, input_["type"], 0, attachments)
        create_input: dict[str, Any] = {
            "type": input_["type"],
            "name": input_["name"],
        }
        _conditionally_present(input_, create_input, "description")
        _conditionally_present(input_, create_input, "schema")
        _conditionally_present(input_, create_input, "metadata")
        if len(attachments) == 0:
            return bundle.ent_repo.create(create_input)

        def _create_with_attachments() -> dict[str, Any]:
            entity = bundle.ent_repo.create(create_input)
            self.insert_attachments(bundle, entity["id"], attachments)
            refreshed = bundle.ent_repo.get(entity["id"])
            if refreshed is None:
                raise ValueError("entity disappeared after creation")
            return refreshed

        return _transaction(bundle.store.db, _create_with_attachments)

    def validate_attachments(
        self,
        bundle: AssetCenterBundle,
        type_: str,
        current_count: int,
        attachments: list[dict[str, Any]],
    ) -> None:
        """校验附件数量上限、盘上存在性与格式；失败翻 400。"""
        count_check = validate_attachment_count(type_, current_count, len(attachments))
        if not count_check["ok"]:
            raise BadRequestError(
                {
                    "code": "attachment_count_exceeded",
                    "message": count_check.get("reason")
                    or f'Too many attachments for type "{type_}"',
                }
            )
        for attachment in attachments:
            abs_blob = self.resolve_blob_path(bundle, attachment["blobPath"])
            if not os.path.exists(abs_blob):
                raise BadRequestError(
                    {
                        "code": "attachment_file_missing",
                        "message": f"磁盘上找不到该文件：{attachment['blobPath']}",
                    }
                )
            format_check = validate_attachment_format(
                attachment["kind"], attachment["originalFilename"]
            )
            if not format_check["ok"]:
                raise BadRequestError(
                    {
                        "code": "attachment_format_unsupported",
                        "message": format_check.get("reason")
                        or (
                            'Unsupported attachment format for '
                            f'"{attachment["originalFilename"]}"'
                        ),
                    }
                )

    def insert_attachments(
        self,
        bundle: AssetCenterBundle,
        entity_id: str,
        attachments: list[dict[str, Any]],
    ) -> None:
        """插入附件行：id 从 blob 文件名反解，保证盘上文件与 DB 行 1:1；
        `ord` 取数组下标。"""
        for index, attachment in enumerate(attachments):
            if not attachment:
                continue
            attachment_id = helpers.parse_attachment_id_from_blob_path(
                attachment["blobPath"]
            )
            create_input: dict[str, Any] = {
                "id": attachment_id,
                "entityId": entity_id,
                "kind": attachment["kind"],
                "blobPath": attachment["blobPath"],
                "originalFilename": attachment["originalFilename"],
                "byteSize": attachment["byteSize"],
                "ord": index,
            }
            if "meta" in attachment:
                create_input["meta"] = attachment["meta"]
            bundle.att_repo.create(create_input)

    def update_entity(self, entity_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        """更新实体；带 `attachments` 时整组替换附件行并修正封面键。"""
        bundle = self._get_bundle(True)
        if bundle is None:
            raise NotFoundError(
                {"code": "entity_not_found", "message": f"实体 {entity_id} 不存在"}
            )
        existing = bundle.ent_repo.get(entity_id)
        if existing is None:
            raise NotFoundError(
                {"code": "entity_not_found", "message": f"实体 {entity_id} 不存在"}
            )
        self.validate_cover_metadata(bundle, patch.get("metadata"))
        type_changed = "type" in patch and patch["type"] != existing["type"]
        if "attachments" not in patch:
            fast_patch = dict(patch)
            if type_changed:
                fast_patch["schema"] = {}
            bundle.ent_repo.update(entity_id, fast_patch)
            entity = bundle.ent_repo.get(entity_id)
            if entity is None:
                raise NotFoundError(
                    {
                        "code": "entity_not_found",
                        "message": f"实体 {entity_id} 不存在",
                    }
                )
            logger.info(
                "[cover-diagnostic] update_entity fast eid=%s patchHasMetadata=%s "
                "previousCover=%s nextCover=%s coverUrl=%s",
                entity_id,
                "metadata" in patch,
                existing["metadata"].get("coverBlobPath", ""),
                entity["metadata"].get("coverBlobPath", ""),
                entity.get("coverUrl", ""),
            )
            self.cleanup_replaced_cover(
                bundle,
                entity_id,
                existing["metadata"].get("coverBlobPath"),
                entity["metadata"].get("coverBlobPath"),
            )
            return entity
        effective_type = (
            patch["type"] if patch.get("type") is not None else existing["type"]
        )
        self.validate_attachments(bundle, effective_type, 0, patch["attachments"])
        attachments_to_write = patch["attachments"]
        # 差集回收：先把"这次 PATCH 会移除的 blob"记下来，事务提交后再送回收站。
        # （行删了文件还在＝磁盘只涨不降，所以提交后补回收。）
        previous_blob_paths: set[str] = set()

        # 附件表替换后，封面若不再由任何**新**附件行承载，就在同一事务里清掉
        # `metadata.coverBlobPath`。Why 必须在 service 层：API／MCP／导入等所有调用方都走
        # 这条口，只在 UI 清会让非 UI 调用留下悬空封面（取封面回 attachment_file_missing）。
        # 判据按**最终有效 metadata**：patch 带了 metadata 就用 patch（可能是新封面），
        # 否则用库里的旧值；`EntityRepo.update` 对 metadata 是整份替换，所以写回完整对象。
        def _metadata_for_replace() -> tuple[bool, Any]:
            source_given = "metadata" in patch
            source = patch["metadata"] if source_given else existing["metadata"]
            return _metadata_for_attachment_replace(
                source,
                source_given,
                {attachment["blobPath"] for attachment in attachments_to_write},
            )

        def _replace_attachments() -> dict[str, Any]:
            fields_patch: dict[str, Any] = {}
            if "type" in patch:
                fields_patch["type"] = patch["type"]
            if "name" in patch:
                fields_patch["name"] = patch["name"]
            if "description" in patch:
                fields_patch["description"] = patch["description"]
            if type_changed:
                fields_patch["schema"] = {}
            elif "schema" in patch:
                fields_patch["schema"] = patch["schema"]
            write_metadata, metadata_value = _metadata_for_replace()
            if write_metadata:
                fields_patch["metadata"] = metadata_value
            if len(fields_patch) > 0:
                bundle.ent_repo.update(entity_id, fields_patch)
            for attachment in bundle.att_repo.list_by_entity(entity_id):
                previous_blob_paths.add(attachment["blobPath"])
                bundle.att_repo.delete(attachment["id"])
            self.insert_attachments(bundle, entity_id, attachments_to_write)
            refreshed = bundle.ent_repo.get(entity_id)
            if refreshed is None:
                raise ValueError("entity disappeared after attachment replace")
            return refreshed

        updated = _transaction(bundle.store.db, _replace_attachments)
        # 事务已提交：本次移除且**没人再引用**的 blob 送回收站；失败只 warn（PATCH 已成功，
        # 回收是善后，不许把它变成失败）。
        self._reclaim_removed_attachment_blobs(
            bundle, previous_blob_paths, attachments_to_write
        )
        logger.info(
            "[cover-diagnostic] update_entity replace eid=%s patchHasMetadata=%s "
            "previousCover=%s nextCover=%s coverUrl=%s attachmentCount=%s",
            entity_id,
            "metadata" in patch,
            existing["metadata"].get("coverBlobPath", ""),
            updated["metadata"].get("coverBlobPath", ""),
            updated.get("coverUrl", ""),
            len(patch["attachments"]),
        )
        # 旧封面若是本次被替换掉的**附件行**，文件回收已由
        # `_reclaim_removed_attachment_blobs` 按**全表引用**守卫处理；这里再交给
        # `cleanup_replaced_cover`（它只查本实体现存附件）会误删别家仍引用的文件
        # （交叉格：封面字段要清、共享文件不许动）。
        previous_cover_blob_path = existing["metadata"].get("coverBlobPath")
        if previous_cover_blob_path not in previous_blob_paths:
            self.cleanup_replaced_cover(
                bundle,
                entity_id,
                previous_cover_blob_path,
                updated["metadata"].get("coverBlobPath"),
            )
        return updated

    def search(self, opts: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """搜索实体：`limit` 默认 50（实体量级在百级以内，一次取回足够）。"""
        options = opts or {}
        bundle = self._get_bundle(False)
        if bundle is None:
            return []
        limit = options.get("limit") if options.get("limit") is not None else 50
        return bundle.ent_repo.list(
            {"q": options.get("q"), "type": options.get("type"), "limit": limit}
        )

    # ── 物化 / 全局删 ──────────────────────────────────────────

    def delete_entity_global(self, entity_id: str) -> dict[str, Any]:
        """全局删除实体：软删实体行，逐个回收 blob、封面与物化链接。

        Why 部分失败容忍而不是 500：每个 blob 单独 try——trash 失败只计数
        （`trashFailed`）+ warn，实体行仍然软删；可重入：链接清理幂等、
        trash 调用逐文件、soft_delete 对已删行空转。
        """
        bundle = self._get_bundle(True)
        if bundle is None:
            raise RuntimeError("asset center bundle missing after requireWrite")
        entity = bundle.ent_repo.get_including_deleted(entity_id)
        if entity is None:
            raise NotFoundError(
                {
                    "code": "entity_not_found",
                    "message": f"实体 {entity_id} 不存在",
                }
            )
        if entity["deletedAt"] is not None:
            return {"trashedBlobs": 0, "trashFailed": 0, "cleanedWorkspaces": 0}
        cleaned_workspaces = bundle.materializer.unmaterialize_all_of_entity(entity_id)
        attachments = bundle.att_repo.list_by_entity(entity_id)
        attachment_paths = {attachment["blobPath"] for attachment in attachments}
        trashed_blobs = 0
        trash_failed = 0
        for attachment in attachments:
            abs_path = js_path_join(bundle.root_path, attachment["blobPath"])
            trash_target = self.rename_blob_for_trash(
                abs_path, attachment["originalFilename"]
            )
            try:
                if self.trash_service is not None:
                    self.trash_service.trash_item(trash_target)
                else:
                    _rm(trash_target, recursive=True, force=True)
                trashed_blobs += 1
            except BaseException as error:  # noqa: BLE001 —— 故意捕获一切（含 BaseException）
                if _js_errno_code(error) == "ENOENT":
                    trashed_blobs += 1
                    continue
                trash_failed += 1
                logger.warning(
                    "delete_entity_global %s: trash_item failed for %s: %s",
                    entity_id,
                    trash_target,
                    error,
                )
        cover_blob_path = (entity.get("metadata") or {}).get("coverBlobPath")
        if cover_blob_path and cover_blob_path not in attachment_paths:
            try:
                cover_path = self.resolve_blob_path(bundle, cover_blob_path)
                trash_target = self.rename_blob_for_trash(
                    cover_path, f"{entity['name']}-cover.png"
                )
                if self.trash_service is not None:
                    self.trash_service.trash_item(trash_target)
                else:
                    # 封面只删单文件：这里**不带 recursive**
                    _rm(trash_target, recursive=False, force=True)
                trashed_blobs += 1
            except BaseException as error:  # noqa: BLE001 —— 故意捕获一切
                if _js_errno_code(error) == "ENOENT":
                    trashed_blobs += 1
                else:
                    trash_failed += 1
                    logger.warning(
                        "delete_entity_global %s: cover trash failed: %s",
                        entity_id,
                        error,
                    )
        derived_dir = js_path_join(bundle.root_path, "entities", entity_id)
        _rm(derived_dir, recursive=True, force=True)
        bundle.ent_repo.soft_delete(entity_id)
        return {
            "trashedBlobs": trashed_blobs,
            "trashFailed": trash_failed,
            "cleanedWorkspaces": cleaned_workspaces,
        }

    def rename_blob_for_trash(
        self, abs_blob_path: str, original_filename: str
    ) -> str:
        """把内容寻址 blob 改名成可读文件名再进废纸篓（同目录改名=原子、无跨卷
        EXDEV 风险）；同名冲突加数字后缀；任何失败回落原 UUID 路径
        （"可恢复但难看"胜过破坏删除保证）。
        """
        directory = os.path.dirname(abs_blob_path)
        safe_name = trim_text(os.path.basename(original_filename))
        if len(safe_name) == 0 or safe_name in (".", ".."):
            return abs_blob_path
        try:
            target = os.path.join(directory, safe_name)
            if target != abs_blob_path:
                stem, ext = os.path.splitext(safe_name)
                suffix = 2
                while os.path.exists(target):
                    target = os.path.join(directory, f"{stem}-{suffix}{ext}")
                    suffix += 1
                os.rename(abs_blob_path, target)
            return target
        except BaseException as error:  # noqa: BLE001 —— 故意捕获一切
            logger.warning(
                'rename_blob_for_trash: could not rename %s → "%s", trashing raw '
                "blob: %s",
                abs_blob_path,
                safe_name,
                error,
            )
            return abs_blob_path

    def unmaterialize_from_workspace(
        self, entity_id: str, workspace_path: str
    ) -> None:
        """工作区级删除：只清 `.stardust/materialized-entities/<eid>/` 链接 + ref 行，
        实体与 blob 原样保留（再物化即恢复；幂等）。

        ⚠️ bundle 缺失时抛 `entity_not_found` 是反直觉的一格：requireWrite 下
        实际到不了；保留该错误码，与其它实体端点保持一致。
        """
        bundle = self._get_bundle(True)
        if bundle is None:
            raise NotFoundError(
                {
                    "code": "entity_not_found",
                    "message": f"实体 {entity_id} 不存在",
                }
            )
        bundle.materializer.unmaterialize(entity_id, workspace_path)

    def materialize(self, entity_id: str, workspace_path: str) -> dict[str, Any]:
        """物化到指定工作区；`MaterializeStateError`（实体缺失/软删）翻 404
        `entity_not_found`，message 原样带 `Cannot materialize: …`。
        """
        bundle = self._get_bundle(True)
        if bundle is None:
            raise NotFoundError(
                {
                    "code": "entity_not_found",
                    "message": f"实体 {entity_id} 不存在",
                }
            )
        try:
            result = bundle.materializer.materialize(entity_id, workspace_path)
            return {
                "workspacePath": result["materializePath"],
                "agentPayload": result["agentPayload"],
            }
        except MaterializeStateError as error:
            raise NotFoundError(
                {"code": "entity_not_found", "message": str(error)}
            ) from error

    # ── 封面 ──────────────────────────────────────────────────

    def get_entity_cover_blob(self, entity_id: str) -> dict[str, str]:
        """取实体封面 blob 的绝对路径与内容类型；封面缺失翻 404。"""
        bundle = self._get_bundle(False)
        entity = bundle.ent_repo.get(entity_id) if bundle is not None else None
        cover_blob_path = (
            entity["metadata"].get("coverBlobPath") if entity is not None else None
        )
        if bundle is None or entity is None or not cover_blob_path:
            raise NotFoundError(
                {
                    "code": "attachment_not_found",
                    "message": f"找不到该实体的封面：{entity_id}",
                }
            )
        abs_path = self.resolve_blob_path(bundle, cover_blob_path)
        if not os.path.exists(abs_path):
            raise NotFoundError(
                {
                    "code": "attachment_file_missing",
                    "message": f"该实体的封面文件不存在：{entity_id}",
                }
            )
        logger.info(
            "[cover-diagnostic] get_entity_cover_blob eid=%s coverBlobPath=%s absExists=true",
            entity_id,
            cover_blob_path,
        )
        return {
            "absPath": abs_path,
            "contentType": helpers.content_type_for_filename(cover_blob_path),
        }

    def resolve_blob_path(self, bundle: AssetCenterBundle, blob_path: Any) -> str:
        """把 `attachments/` 相对路径解析成绝对路径；形状/前缀/段全过后再做 startsWith 兜底（挡符号链接逃逸）。"""
        if (
            not isinstance(blob_path, str)
            or len(blob_path) == 0
            or helpers.js_is_absolute_win32(blob_path)
            or not blob_path.startswith("attachments/")
            or "\0" in blob_path
            or any(segment in (".", "..") for segment in blob_path.split("/"))
        ):
            raise BadRequestError(
                {"code": "blob_path_invalid", "message": f"Invalid blob path: {blob_path}"}
            )
        root = helpers.js_path_resolve(bundle.root_path)
        resolved = helpers.js_path_resolve(bundle.root_path, blob_path)
        if not resolved.startswith(f"{root}{os.sep}"):
            raise BadRequestError(
                {
                    "code": "blob_path_invalid",
                    "message": f"Blob path escapes asset center root: {blob_path}",
                }
            )
        return resolved

    def cleanup_replaced_cover(
        self,
        bundle: AssetCenterBundle,
        entity_id: str,
        previous_cover_blob_path: Any,
        next_cover_blob_path: Any,
    ) -> None:
        """删除被替换掉的独立封面文件（仍被附件引用的不动）。"""
        if not previous_cover_blob_path or previous_cover_blob_path == next_cover_blob_path:
            return
        if any(
            attachment["blobPath"] == previous_cover_blob_path
            for attachment in bundle.att_repo.list_by_entity(entity_id)
        ):
            return
        try:
            os.remove(self.resolve_blob_path(bundle, previous_cover_blob_path))
        except OSError as error:
            logger.warning(
                "cleanup_replaced_cover %s: failed to remove %s: %s",
                entity_id,
                previous_cover_blob_path,
                error,
            )

    def _reclaim_removed_attachment_blobs(
        self,
        bundle: AssetCenterBundle,
        previous_blob_paths: set[str],
        next_attachments: Any,
    ) -> None:
        """回收本次 PATCH 移除的附件 blob。

        - 差集 ＝ 旧行 blob − 新行 blob；
        - **仍被任何附件行引用的不删**（与 `cleanup_replaced_cover` 的判定一致）；
        - 回收口径同 `delete_entity_global`：有 `trash_service` 走它，没有就 `_rm`
          （生产装配 `_asset_center_service_for_app` 当前传 `None`）；
        - 失败只 warn——PATCH 已经提交成功，回收是善后，不许把它变成失败。
        """
        next_blob_paths = {attachment["blobPath"] for attachment in next_attachments}
        removed = previous_blob_paths - next_blob_paths
        if not removed:
            return
        still_referenced = bundle.att_repo.list_all_blob_paths()
        for blob_path in sorted(removed):
            if blob_path in still_referenced:
                continue
            try:
                abs_path = self.resolve_blob_path(bundle, blob_path)
            except Exception as error:  # noqa: BLE001 —— 回收失败不影响 PATCH
                logger.warning(
                    "reclaim_removed_attachment_blobs: resolve(%s) failed: %s",
                    blob_path,
                    error,
                )
                continue
            try:
                if self.trash_service is not None:
                    self.trash_service.trash_item(abs_path)
                else:
                    _rm(abs_path, recursive=False, force=True)
            except BaseException as error:  # noqa: BLE001 —— 同 delete_entity_global 的捕获一切
                logger.warning(
                    "reclaim_removed_attachment_blobs: trash failed for %s: %s",
                    blob_path,
                    error,
                )

    def validate_cover_metadata(self, bundle: AssetCenterBundle, metadata: Any) -> None:
        """校验 metadata 里的封面：必须是盘上存在的图片文件。"""
        cover_blob_path = (
            metadata.get("coverBlobPath") if isinstance(metadata, dict) else None
        )
        if not cover_blob_path:
            return
        abs_path = self.resolve_blob_path(bundle, cover_blob_path)
        if not os.path.exists(abs_path):
            raise BadRequestError(
                {"code": "attachment_file_missing", "message": "实体的封面文件缺失"}
            )
        format_check = validate_attachment_format(
            "image", ntpath.basename(cover_blob_path)
        )
        if not format_check["ok"]:
            raise BadRequestError(
                {
                    "code": "attachment_format_unsupported",
                    "message": "Entity cover must be an image",
                }
            )

    # ── 附件半面 ──────────────────────────────────────────────

    def get_attachment_blob(self, attachment_id: str) -> dict[str, Any]:
        """附件 id → 可流式 blob 描述符（绝对路径、根、内容类型、文件名、kind）。"""
        bundle = self._get_bundle(False)
        if bundle is None:
            raise NotFoundError(
                {
                    "code": "attachment_not_found",
                    "message": f"附件 {attachment_id} 不存在",
                }
            )
        attachment = bundle.att_repo.get(attachment_id)
        if attachment is None:
            raise NotFoundError(
                {
                    "code": "attachment_not_found",
                    "message": f"附件 {attachment_id} 不存在",
                }
            )
        return {
            "absPath": self.resolve_blob_path(bundle, attachment["blobPath"]),
            "rootPath": bundle.root_path,
            "contentType": helpers.content_type_for_filename(
                attachment["originalFilename"]
            ),
            "filename": attachment["originalFilename"],
            "kind": attachment["kind"],
        }

    def get_uploaded_blob(self, blob_path: Any) -> dict[str, Any]:
        """blobPath → `{absPath, rootPath}`。

        ★ **两句 404 同码不同句**：前一句是"资产中心没有库"，后一句是"库在、
        这个文件不在"。混成一句会让"库根本没建"这个部署问题查不出来。
        ★ **顺序是契约**：bundle 检查在 `resolve_blob_path` **之前**。换过来，
        一个没建库的部署收到的是 400「路径非法」而不是 404「没有库」——把
        "没配置"报成了"你给的路径坏"。
        ★ **不判 kind**：这一格只认盘，图片 blob 也照样被 `blobs/preview` 送去
        按视频取帧（别加格式闸）。
        """
        bundle = self._get_bundle(False)
        if bundle is None:
            raise NotFoundError(
                {
                    "code": "attachment_file_missing",
                    "message": "上传的文件不存在",
                }
            )
        abs_path = self.resolve_blob_path(bundle, blob_path)
        if not os.path.exists(abs_path):
            raise NotFoundError(
                {
                    "code": "attachment_file_missing",
                    "message": f"上传的文件不存在：{blob_path}",
                }
            )
        return {"absPath": abs_path, "rootPath": bundle.root_path}

    def get_attachment_detail(self, attachment_id: str) -> dict[str, Any]:
        """L2 附件元数据（user_desc/prompt）；键序按固定的插入序（出网契约）。"""
        bundle = self._get_bundle(False)
        if bundle is None:
            raise NotFoundError(
                {
                    "code": "attachment_not_found",
                    "message": f"附件 {attachment_id} 不存在",
                }
            )
        attachment = bundle.att_repo.get(attachment_id)
        if attachment is None:
            raise NotFoundError(
                {
                    "code": "attachment_not_found",
                    "message": f"附件 {attachment_id} 不存在",
                }
            )
        detail: dict[str, Any] = {
            "id": attachment["id"],
            "filename": attachment["originalFilename"],
            # L2 详情返回绝对 blob 路径（只读消费方需要）
            "path": os.path.join(bundle.root_path, attachment["blobPath"]),
            "kind": attachment["kind"],
            "byteSize": attachment["byteSize"],
        }
        meta = attachment.get("meta") or {}
        if meta.get("user_desc") is not None:
            detail["user_desc"] = meta["user_desc"]
        if meta.get("prompt") is not None:
            detail["prompt"] = meta["prompt"]
        return detail

    def lookup_attachment_by_materialized_path(
        self, path_inside_workspace: str
    ) -> dict[str, Any] | None:
        """物化软链路径 → 反查源附件：先归一斜杠再匹配；`.stardust/` 树不进
        vault，此路是补充通道。"""
        normalized = path_inside_workspace.replace("\\", "/")
        match = MATERIALIZED_PATH_PATTERN.search(normalized)
        if match is None:
            return None
        entity_id = match.group(1)
        filename = match.group(2)
        if not entity_id or not filename:
            return None
        bundle = self._get_bundle(False)
        if bundle is None:
            return None
        attachments = bundle.att_repo.list_by_entity(entity_id)
        names = compute_materialized_names(attachments)
        matched_id = next(
            (
                attachment_id
                for attachment_id, name in names.items()
                if name == filename
            ),
            None,
        )
        attachment = next(
            (
                candidate
                for candidate in attachments
                if matched_id is not None and candidate["id"] == matched_id
            ),
            None,
        )
        return (
            {"entityId": entity_id, "attachment": attachment}
            if attachment is not None
            else None
        )

    def patch_attachment_prompt_if_empty(
        self, attachment_id: str, prompt: str
    ) -> dict[str, Any]:
        """只填空、非空不覆盖；事务内读改写，两路并发不会双写。"""
        bundle = self._get_bundle(True)
        if bundle is None:
            raise NotFoundError(f"附件 {attachment_id} 不存在")
        trimmed = trim_text(prompt)
        if len(trimmed) == 0:
            raise BadRequestError("prompt body must be non-empty")

        def _patch() -> dict[str, Any]:
            attachment = bundle.att_repo.get(attachment_id)
            if attachment is None:
                raise NotFoundError(
                    f"附件 {attachment_id} 不存在"
                )
            meta = attachment.get("meta") or {}
            existing_prompt = meta.get("prompt")
            existing = (
                existing_prompt
                if isinstance(existing_prompt, str)
                and len(trim_text(existing_prompt)) > 0
                else None
            )
            if existing is not None:
                return attachment
            updated = bundle.att_repo.update_meta(
                attachment_id, {**meta, "prompt": trimmed}
            )
            if updated is None:
                raise ValueError("attachment disappeared after update_meta")
            return updated

        return _transaction(bundle.store.db, _patch)

    def get_attachment_by_id(self, attachment_id: str) -> dict[str, Any] | None:
        """只读反查，永不建库。"""
        bundle = self._get_bundle(False)
        if bundle is None:
            return None
        return bundle.att_repo.get(attachment_id)

    def find_entity_by_id(self, entity_id: str) -> dict[str, Any] | None:
        """不抛 404 的实体反查（渲染路径用）。"""
        bundle = self._get_bundle(False)
        if bundle is None:
            return None
        return bundle.ent_repo.get(entity_id)
