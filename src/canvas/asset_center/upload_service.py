"""资产中心上传服务 · blob 上传 + 从工作区加附件 + 按路径建实体。

对外符号：`AssetCenterUpload` 构造器、`upload_blob`、
`append_attachment_from_workspace`、`create_entity_from_paths`、
`cleanup_copied_blobs`。

关键语义：

- **磁盘到磁盘拷贝**（`shutil.copyfile`：只拷字节，不拷元数据），
  无 multipart；行写入在单事务里。
- **失败清理两段**：拷贝阶段失败清已拷文件、事务失败也清
  ——best-effort，unlink 失败只 warn。
- **源路径拒绝**：非绝对 / 在 vault 内 / 不存在 / 非普通文件 / 超 200MB 上限
  逐格 400。
- **vault 富化 best-effort**：`assets` 缺席或查询抛错只
  warn；源不在 `workspaceRootForVault` 下不查。`Vault.get_by_path` 是同步方法，
  路由层直接注入 vault（同步调用）。
- **行 id 从 blob 文件名反解**（`parseAttachmentIdFromBlobPath`），与
  `insertAttachments` 同一约定。
"""

from __future__ import annotations

import errno
import logging
import ntpath
import os
import posixpath
import shutil
import stat as stat_module
from typing import Any

from canvas.asset_center import helpers, repo
from canvas.asset_center.attachment_validator import (
    extension_of,
    kind_for_filename,
    validate_attachment_count,
    validate_attachment_format,
)
from canvas.asset_center.bundle import AssetCenterBundle, AssetCenterBundleOps
from canvas.asset_center.error_envelope import BadRequestError, NotFoundError
from canvas.asset_center.service import AssetCenter, _transaction

logger = logging.getLogger(__name__)

# 200MB 上限（字节）。
FILE_SIZE_CAP_BYTES = 200 * 1024 * 1024
_FILE_SIZE_CAP_MB = FILE_SIZE_CAP_BYTES / 1024 / 1024


class AssetCenterUpload:
    """`AssetCenterUpload` 的 createEntityFromPaths 半面。"""

    def __init__(
        self,
        bundle_service: AssetCenterBundleOps,
        asset_center: AssetCenter,
        assets: Any = None,
        workspace_path: Any = None,
    ) -> None:
        # assets/workspace_path 是 append_attachment_from_workspace 的消费面
        # （可选注入——只跑 upload_blob/create_entity_from_paths 的夹具可不注入）；
        # create_entity_from_paths 只用 assets 富化
        self.bundle_service = bundle_service
        self.asset_center = asset_center
        self.assets = assets
        self.workspace_path = workspace_path

    def upload_blob(self, file: Any, kind_override: Any) -> dict[str, Any]:
        """`uploadBlob`：收上传解析器落盘的 tmp 文件 → rename 进
        blob 池（跨卷回退 copyFile）→ 返回 `{blobPath, byteSize, kind,
        originalFilename}`。finally 无条件 unlink tmp（ENOENT 容忍）。"""
        try:
            bundle = self.bundle_service.get_bundle(require_write=True)
            if bundle is None:
                raise ValueError("asset center bundle missing after requireWrite")
            originalname = helpers.decode_form_data_filename(file.originalname)
            inferred_kind = (
                kind_override if kind_override is not None else kind_for_filename(originalname)
            )
            if not inferred_kind:
                raise BadRequestError(
                    {
                        "code": "attachment_kind_uninferred",
                        "message": (
                            f'Cannot infer attachment kind from filename '
                            f'"{originalname}"; pass an explicit kind'
                        ),
                    }
                )
            format_check = validate_attachment_format(inferred_kind, originalname)
            if not format_check["ok"]:
                raise BadRequestError(
                    {
                        "code": "attachment_format_unsupported",
                        "message": format_check["reason"],
                    }
                )
            attachment_id = repo._uuid_v4()
            extension = extension_of(originalname)
            rel_blob_path = posixpath.join(
                "attachments", f"{attachment_id}.{extension}"
            )
            abs_blob_path = os.path.join(bundle.root_path, rel_blob_path)
            os.makedirs(os.path.dirname(abs_blob_path), exist_ok=True)
            try:
                # os.replace 与 Node 的 fs.rename 行为一致（两边都是"已存在即覆盖"的
                # rename(2)/MoveFileExW(MOVEFILE_REPLACE_EXISTING) 语义）
                os.replace(file.path, abs_blob_path)
            except OSError as error:
                # Node 的 EXDEV = Windows ERROR_NOT_SAME_DEVICE（winerror 17）/
                # POSIX EXDEV——跨文件系统，rename 不可能，回退 copyFile
                # （拷贝后源由 finally 清理）
                if getattr(error, "winerror", None) == 17 or getattr(
                    error, "errno", None
                ) == errno.EXDEV:
                    shutil.copyfile(file.path, abs_blob_path)
                else:
                    raise
            logger.info(
                "[cover-diagnostic] uploadBlob success kind=%s blobPath=%s byteSize=%s",
                inferred_kind,
                rel_blob_path,
                file.size,
            )
            return {
                "blobPath": rel_blob_path,
                "byteSize": file.size,
                "kind": inferred_kind,
                "originalFilename": originalname,
            }
        finally:
            try:
                os.unlink(file.path)
            except OSError as error:
                if getattr(error, "errno", None) != errno.ENOENT:
                    logger.warning(
                        "uploadBlob: failed to clean up tmp file %s: %s",
                        file.path,
                        error,
                    )

    def append_attachment_from_workspace(
        self, entity_id: str, input_: dict[str, Any]
    ) -> dict[str, Any]:
        """`appendAttachmentFromWorkspace`：工作区文件拷进 blob
        池 + vault 元数据富化 + 事务内插附件行（cap 校验在事务内重算）。"""
        if self.workspace_path is None or self.assets is None:
            raise ValueError(
                "AssetCenterUpload.appendAttachmentFromWorkspace requires "
                "a workspace path service and an asset-domain service to be injected; rebuild "
                "test fixtures with both stubs."
            )
        bundle = self.bundle_service.get_bundle(require_write=True)
        if bundle is None:
            raise ValueError("asset center bundle missing after requireWrite")
        entity = bundle.ent_repo.get(entity_id)
        if entity is None:
            raise NotFoundError(f"实体 {entity_id} 不存在")
        absolute_path = input_.get("absolutePath")
        workspace_rel_path = input_.get("workspaceRelPath")
        if absolute_path is not None and len(absolute_path) > 0:
            try:
                abs_src = self.workspace_path.safe_resolve_allow_absolute(
                    absolute_path
                )
            except Exception as error:  # noqa: BLE001 —— 解析失败统一转 400
                raise BadRequestError(
                    f"Invalid absolutePath: "
                    f"{error.message if hasattr(error, 'message') else error}"
                )
        elif workspace_rel_path is not None and len(workspace_rel_path) > 0:
            try:
                abs_src = self.workspace_path.safe_resolve(workspace_rel_path)
            except Exception as error:  # noqa: BLE001 —— 解析失败统一转 400
                raise BadRequestError(
                    f"Invalid workspaceRelPath: "
                    f"{error.message if hasattr(error, 'message') else error}"
                )
        else:
            raise BadRequestError(
                "Either absolutePath or workspaceRelPath is required"
            )
        # 空值回退规则：只有 `None` 让位，空串不让
        display_src_path = (
            absolute_path
            if absolute_path is not None
            else (workspace_rel_path if workspace_rel_path is not None else abs_src)
        )
        try:
            stats = os.stat(abs_src)
        except OSError as error:
            raise BadRequestError(
                f'源文件不存在："{display_src_path}"（{error}）'
            )
        if not stat_module.S_ISREG(stats.st_mode):
            raise BadRequestError(
                f'Source path "{display_src_path}" is not a regular file'
            )
        original_filename = ntpath.basename(abs_src)
        inferred_kind = kind_for_filename(original_filename)
        if inferred_kind is None:
            raise BadRequestError(
                {
                    "code": "attachment_kind_uninferred",
                    "message": (
                        f'Cannot infer attachment kind from filename '
                        f'"{original_filename}"; unsupported extension'
                    ),
                }
            )
        format_check = validate_attachment_format(
            inferred_kind, original_filename
        )
        if not format_check["ok"]:
            raise BadRequestError(
                {
                    "code": "attachment_format_unsupported",
                    "message": format_check["reason"],
                }
            )
        prompt_from_vault: Any = None
        if workspace_rel_path is not None and len(workspace_rel_path) > 0:
            try:
                # `Vault.get_by_path` 是同步方法，直接调用
                vault_asset = self.assets.get_by_path(workspace_rel_path)
                if (
                    vault_asset is not None
                    and isinstance(vault_asset, dict)
                    and vault_asset.get("metadata")
                ):
                    mapped = helpers.map_vault_metadata_to_attachment_meta(
                        {"metadata": vault_asset["metadata"]}
                    )
                    prompt_from_vault = mapped.get("prompt")
            except Exception as error:  # noqa: BLE001 —— best-effort，查询失败只 warn
                logger.warning(
                    "appendAttachmentFromWorkspace: vault lookup failed for %s: %s",
                    workspace_rel_path,
                    error,
                )
        meta: dict[str, Any] = {}
        user_desc = input_.get("user_desc")
        if user_desc is not None and len(user_desc) > 0:
            meta["user_desc"] = user_desc
        if prompt_from_vault is not None:
            meta["prompt"] = prompt_from_vault
        attachment_id = repo._uuid_v4()
        extension = extension_of(original_filename)
        rel_blob_path = posixpath.join("attachments", f"{attachment_id}.{extension}")
        abs_blob_path = os.path.join(bundle.root_path, rel_blob_path)
        attachment_input: dict[str, Any] = {
            "blobPath": rel_blob_path,
            "kind": inferred_kind,
            "originalFilename": original_filename,
            "byteSize": stats.st_size,
        }
        if len(meta) > 0:
            attachment_input["meta"] = meta
        current_count = len(bundle.att_repo.list_by_entity(entity_id))
        cap_check = validate_attachment_count(entity["type"], current_count, 1)
        if not cap_check["ok"]:
            raise BadRequestError(cap_check.get("reason"))
        os.makedirs(os.path.dirname(abs_blob_path), exist_ok=True)
        # 拷贝而非 rename——工作区原件必须留原地
        shutil.copyfile(abs_src, abs_blob_path)

        def _append_attachment() -> dict[str, Any]:
            live_count = len(bundle.att_repo.list_by_entity(entity_id))
            self.asset_center.validate_attachments(
                bundle, entity["type"], live_count, [attachment_input]
            )
            create_input: dict[str, Any] = {
                "id": attachment_id,
                "entityId": entity_id,
                "kind": attachment_input["kind"],
                "blobPath": attachment_input["blobPath"],
                "originalFilename": attachment_input["originalFilename"],
                "byteSize": attachment_input["byteSize"],
                "ord": live_count,
            }
            if "meta" in attachment_input:
                create_input["meta"] = attachment_input["meta"]
            bundle.att_repo.create(create_input)
            created = bundle.att_repo.get(attachment_id)
            if created is None:
                raise ValueError("attachment disappeared after insert")
            return created

        return _transaction(bundle.store.db, _append_attachment)

    def create_entity_from_paths(self, input_: dict[str, Any]) -> dict[str, Any]:
        """`createEntityFromPaths`。"""
        bundle = self.bundle_service.get_bundle(require_write=True)
        if bundle is None:
            raise ValueError("asset center bundle missing after requireWrite")
        files = input_.get("files")
        if not files or len(files) == 0:
            raise BadRequestError("files must be a non-empty array")
        vault_root = helpers.js_path_resolve(bundle.root_path)
        count_check = validate_attachment_count(input_["type"], 0, len(files))
        if not count_check["ok"]:
            raise BadRequestError(count_check.get("reason"))
        resolved_files: list[dict[str, Any]] = []
        for file_input in files:
            absolute_path = file_input.get("absolutePath")
            if not isinstance(absolute_path, str) or len(absolute_path) == 0:
                raise BadRequestError(
                    "Each files[i].absolutePath must be a non-empty string"
                )
            if not helpers.js_is_absolute_win32(absolute_path):
                raise BadRequestError(
                    f'files[i].absolutePath must be absolute: "{absolute_path}"'
                )
            abs_src = helpers.js_path_resolve(absolute_path)
            if abs_src == vault_root or abs_src.startswith(f"{vault_root}{os.sep}"):
                raise BadRequestError(
                    f"Source path is inside the asset-center vault: {absolute_path}"
                )
            try:
                stats = os.stat(abs_src)
            except OSError as error:
                raise BadRequestError(
                    f'源文件不存在："{absolute_path}"（{error}）'
                )
            if not stat_module.S_ISREG(stats.st_mode):
                raise BadRequestError(
                    f'Source path "{absolute_path}" is not a regular file'
                )
            if stats.st_size > FILE_SIZE_CAP_BYTES:
                raise BadRequestError(
                    {
                        "code": "file_too_large",
                        "message": (
                            f"文件过大：{stats.st_size / 1024 / 1024:.1f}MB"
                            f"（上限 {_FILE_SIZE_CAP_MB:.0f}MB）"
                        ),
                    }
                )
            original_filename = ntpath.basename(abs_src)
            inferred_kind = kind_for_filename(original_filename)
            if inferred_kind is None:
                raise BadRequestError(
                    {
                        "code": "attachment_kind_uninferred",
                        "message": (
                            f'Cannot infer attachment kind from filename '
                            f'"{original_filename}"; unsupported extension'
                        ),
                    }
                )
            format_check = validate_attachment_format(
                inferred_kind, original_filename
            )
            if not format_check["ok"]:
                raise BadRequestError(
                    {
                        "code": "attachment_format_unsupported",
                        "message": format_check["reason"],
                    }
                )
            meta: dict[str, Any] = {}
            user_desc = file_input.get("user_desc")
            if isinstance(user_desc, str) and len(user_desc) > 0:
                meta["user_desc"] = user_desc
            workspace_root = input_.get("workspaceRootForVault")
            if isinstance(workspace_root, str) and self.assets is not None:
                try:
                    ws_root = helpers.js_path_resolve(workspace_root)
                    if abs_src == ws_root or abs_src.startswith(f"{ws_root}{os.sep}"):
                        rel_path = os.path.relpath(abs_src, ws_root).replace("\\", "/")
                        vault_asset = self.assets.get_by_path(rel_path)
                        if (
                            vault_asset is not None
                            and isinstance(vault_asset, dict)
                            and vault_asset.get("metadata")
                        ):
                            mapped = helpers.map_vault_metadata_to_attachment_meta(
                                {"metadata": vault_asset["metadata"]}
                            )
                            if mapped.get("prompt") is not None:
                                meta["prompt"] = mapped["prompt"]
                except Exception as error:  # noqa: BLE001 —— best-effort，查询失败只 warn
                    logger.warning(
                        "createEntityFromPaths: vault lookup failed for %s: %s",
                        absolute_path,
                        error,
                    )
            attachment_id = repo._uuid_v4()
            extension = extension_of(original_filename)
            blob_path = posixpath.join("attachments", f"{attachment_id}.{extension}")
            abs_blob_path = os.path.join(bundle.root_path, blob_path)
            resolved_files.append(
                {
                    "absSrc": abs_src,
                    "byteSize": stats.st_size,
                    "originalFilename": original_filename,
                    "kind": inferred_kind,
                    "blobPath": blob_path,
                    "absBlobPath": abs_blob_path,
                    "meta": meta,
                    "attachmentId": attachment_id,
                }
            )
        copied_abs_blob_paths: list[str] = []
        try:
            for resolved in resolved_files:
                os.makedirs(os.path.dirname(resolved["absBlobPath"]), exist_ok=True)
                shutil.copyfile(resolved["absSrc"], resolved["absBlobPath"])
                copied_abs_blob_paths.append(resolved["absBlobPath"])
        except Exception:
            self.cleanup_copied_blobs(copied_abs_blob_paths)
            raise
        try:
            create_input: dict[str, Any] = {
                "type": input_["type"],
                "name": input_["name"],
            }
            if "description" in input_:
                create_input["description"] = input_["description"]
            if "metadata" in input_:
                create_input["metadata"] = input_["metadata"]

            def _create_with_files() -> dict[str, Any]:
                entity = bundle.ent_repo.create(create_input)
                for index, resolved in enumerate(resolved_files):
                    if not resolved:
                        continue
                    attachment_input: dict[str, Any] = {
                        "id": resolved["attachmentId"],
                        "entityId": entity["id"],
                        "kind": resolved["kind"],
                        "blobPath": resolved["blobPath"],
                        "originalFilename": resolved["originalFilename"],
                        "byteSize": resolved["byteSize"],
                        "ord": index,
                    }
                    if len(resolved["meta"]) > 0:
                        attachment_input["meta"] = resolved["meta"]
                    bundle.att_repo.create(attachment_input)
                refreshed = bundle.ent_repo.get(entity["id"])
                if refreshed is None:
                    raise ValueError("entity disappeared after creation")
                return refreshed

            return _transaction(bundle.store.db, _create_with_files)
        except Exception:
            self.cleanup_copied_blobs(copied_abs_blob_paths)
            raise

    def cleanup_copied_blobs(self, abs_blob_paths: list[str]) -> None:
        """`cleanupCopiedBlobs`：best-effort 清理孤儿 blob。"""
        for path in abs_blob_paths:
            try:
                os.unlink(path)
            except OSError as error:
                logger.warning(
                    "createEntityFromPaths cleanup: failed to unlink orphan blob %s: %s",
                    path,
                    error,
                )
