"""资产中心物化器：派生目录（L1）与工作区视图（L2）的建立、撤销与对账。

本模块符号与职责：

| 符号 | 职责 |
|---|---|
| `MaterializeStateError` | 物化前置状态不满足（实体缺失/软删）时抛出 |
| `Materializer` | 物化/反物化/对账的实例入口 |
| `compute_entity_dir` | L1 派生目录路径（`<asset_center_root>/entities/<eid>`） |
| `compute_materialize_path` | L2 工作区视图路径（新写落当前活动内部目录） |
| `link_attachment` | 池 blob → 派生目录的硬链接 |
| `wire_workspace` | 第二跳：工作区视图指向派生目录 |
| `remove_materialize_link` | 只删链接、不穿目标的反物化 |
| `prune_entity_dir` | 清理派生目录里不在本轮的陈旧条目 |
| `safe_lstat` / `safe_unlink` | ENOENT 容忍的 lstat/unlink |

链接半面（目录链接、覆盖改名、递归删、路径解析）在 `symlink_dir.py`；
物化名三件套在 `materialized_names.py`。

关键语义：

- **两跳物化**：L1 派生目录 `entities/<eid>/` 每个附件一条**硬链接**（确定性去重
  人名，`compute_materialized_names`）；L2 工作区路径是**目录链接**（symlink →
  无权 → junction），链接建不起来时回落到真目录 + 逐文件硬链接→跨卷拷贝。
- **反物化只删链接不穿目标**：L2 是 symlink/junction 时**绝不** `rm(recursive)`
  ——那会在部分平台穿过 junction 删掉派生目录本身；只有真目录（回落路径建的）
  才走递归删。
- **幂等**：`unmaterialize` 对缺失链接/缺失 ref 行静默忽略（ENOENT 容忍）。
"""

from __future__ import annotations

import logging
import os
import stat as stat_module
from pathlib import Path
from typing import Any, Mapping

from canvas import internal_storage
from canvas.asset_center.helpers import js_path_join
from canvas.asset_center.materialized_names import compute_materialized_names
from canvas.asset_center.symlink_dir import (
    _js_errno_code,
    _rm,
    is_existing_symlink_up_to_date,  # noqa: F401 —— 链接判定链的完整面（行为对照用）
    symlink_dir,
)

# L1 派生目录名 / L2 工作区视图路径段（两处字面量）
ENTITIES_DIR_NAME = "entities"
STARDUST_DIR_NAME = internal_storage.WRITE_INTERNAL_DIR_NAME
logger = logging.getLogger(__name__)
MATERIALIZED_ENTITIES_DIR_NAME = "materialized-entities"


def compute_materialize_paths(workspace_path: str, entity_id: str) -> tuple[str, ...]:
    """物化路径（单代：只有 `.stardust`）；反物化按这份清单逐个清。"""
    return tuple(
        str(Path(workspace_path) / relative / entity_id)
        for relative in internal_storage.internal_relative_subpaths(
            MATERIALIZED_ENTITIES_DIR_NAME
        )
    )


class MaterializeStateError(Exception):
    """物化状态错误：消息形状 `Cannot materialize: <reason>`。"""

    def __init__(self, reason: str) -> None:
        super().__init__(f"Cannot materialize: {reason}")
        self.name = "MaterializeStateError"


def compute_entity_dir(asset_center_root: str, entity_id: str) -> str:
    """L1 派生目录路径：`<asset_center_root>/entities/<entity_id>`。"""
    return js_path_join(asset_center_root, ENTITIES_DIR_NAME, entity_id)


def compute_materialize_path(workspace_path: str, entity_id: str) -> str:
    """L2 工作区视图路径：新写落当前活动内部目录。"""
    return str(
        internal_storage.internal_subpath(
            workspace_path,
            MATERIALIZED_ENTITIES_DIR_NAME,
            entity_id,
            for_write=True,
        )
    )


def safe_lstat(path: str) -> os.stat_result | None:
    """ENOENT 回 `None`（= 缺失），其余抛。"""
    try:
        return os.lstat(path)
    except OSError as error:
        if _js_errno_code(error) == "ENOENT":
            return None
        raise


def safe_unlink(path: str) -> None:
    """ENOENT 静默，其余抛。"""
    try:
        os.unlink(path)
    except OSError as error:
        if _js_errno_code(error) != "ENOENT":
            raise


def link_attachment(pool_abs_path: str, link_path: str) -> None:
    """先清占位，再硬链接池 blob 进派生目录；EEXIST 吞掉（`safe_unlink`
    之后的竞争窗口）。"""
    safe_unlink(link_path)
    try:
        os.link(pool_abs_path, link_path)
    except OSError as error:
        if _js_errno_code(error) != "EEXIST":
            raise


def remove_materialize_link(path: str) -> None:
    """只删链接、不穿目标。

    Why：L2 是 symlink/junction 时只删链接本身——递归删除在部分平台会**穿过
    junction** 删掉它指向的派生目录；EPERM/EISDIR（删链接碰到只读/目录）改
    rmdir。
    真目录（回落路径建的）才走递归删。
    """
    link_stat = safe_lstat(path)
    if link_stat is None:
        return
    if stat_module.S_ISLNK(link_stat.st_mode) or os.path.isjunction(path):
        try:
            os.unlink(path)
        except OSError as error:
            code = _js_errno_code(error)
            if code in ("EPERM", "EISDIR"):
                os.rmdir(path)
                return
            raise
        return
    _rm(path, recursive=True, force=True)


def prune_entity_dir(entity_dir: str, keep: set[str]) -> None:
    """清掉不在本轮的陈旧条目（`force` 只吞 ENOENT；非递归——条目是文件/空
    目录）。"""
    try:
        entries = os.listdir(entity_dir)
    except OSError as error:
        if _js_errno_code(error) == "ENOENT":
            return
        raise
    for name in entries:
        if name not in keep:
            _rm(os.path.join(entity_dir, name), recursive=False, force=True)


def wire_workspace(entity_dir: str, materialize_path: str) -> str:
    """第二跳：工作区视图指向派生目录。

    链接路径成功 → `"dir"`；**任何**链接失败 → 回落：建真目录，逐条目硬链接
    （跨卷 EXDEV 改拷贝）。返回 `"link"`；派生目录本身 ENOENT 也回 `"link"`
    （没有可链的）。
    返回值 `materialize` 不用，但将来调用方要它。
    """
    remove_materialize_link(materialize_path)
    try:
        symlink_dir(entity_dir, materialize_path, {"overwrite": True})
        return "dir"
    except OSError:
        os.makedirs(materialize_path, exist_ok=True)
        try:
            names = os.listdir(entity_dir)
        except OSError as error:
            if _js_errno_code(error) == "ENOENT":
                return "link"
            raise
        for name in names:
            source = os.path.join(entity_dir, name)
            destination = os.path.join(materialize_path, name)
            safe_unlink(destination)
            try:
                os.link(source, destination)
            except OSError as error:
                if _js_errno_code(error) == "EXDEV":
                    import shutil

                    shutil.copyfile(source, destination)
                else:
                    raise
        return "link"


class Materializer:
    """物化/反物化/对账的实例入口。"""

    def __init__(
        self,
        ent_repo: Any,
        att_repo: Any,
        ref_repo: Any,
        asset_center_root: str,
    ) -> None:
        self.ent_repo = ent_repo
        self.att_repo = att_repo
        self.ref_repo = ref_repo
        self.asset_center_root = asset_center_root

    def materialize(
        self, entity_id: str, workspace_path: str, options: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        """两跳物化。

        `_options` 是空的默认参数——签名保留、不消费。
        抛出：实体缺失/软删 → `MaterializeStateError`；其余 fs 错误原样抛。
        """
        entity = self.ent_repo.get(entity_id)
        if entity is None:
            raise MaterializeStateError(f"实体 {entity_id} 不存在")
        if entity["deletedAt"] is not None:
            raise MaterializeStateError(f"实体 {entity_id} 已被软删除")
        attachments = self.att_repo.list_by_entity(entity_id)
        names = self.reconcile_entity_dir(entity_id)
        entity_dir = compute_entity_dir(self.asset_center_root, entity_id)
        materialize_path = compute_materialize_path(workspace_path, entity_id)
        wire_workspace(entity_dir, materialize_path)
        self.ref_repo.upsert(
            {
                "workspacePath": workspace_path,
                "entityId": entity_id,
                "materializePath": materialize_path,
            }
        )
        self.ent_repo.increment_use_count(entity_id)
        agent_payload: dict[str, Any] = {
            "id": entity["id"],
            "name": entity["name"],
            "description": entity["description"],
            "type": entity["type"],
            "attachments": [],
        }
        for attachment in attachments:
            filename = names.get(attachment["id"], attachment["originalFilename"])
            meta = attachment.get("meta") or {}
            detail: dict[str, Any] = {
                "id": attachment["id"],
                "filename": filename,
                "path": js_path_join(materialize_path, filename),
                "kind": attachment["kind"],
                "byteSize": attachment["byteSize"],
            }
            # 判据是**键在**（值可以是 null），不是真值
            if "user_desc" in meta:
                detail["user_desc"] = meta["user_desc"]
            if "prompt" in meta:
                detail["prompt"] = meta["prompt"]
            agent_payload["attachments"].append(detail)
        entity_metadata = entity.get("metadata") or {}
        if "tags" in entity_metadata:
            agent_payload["tags"] = entity_metadata["tags"]
        return {"materializePath": materialize_path, "agentPayload": agent_payload}

    def unmaterialize(self, entity_id: str, workspace_path: str) -> None:
        """工作区级反物化，幂等。

        物化链接清理只认当前代 `.stardust`；其它目录的遗留链接不触碰。
        """
        for materialize_path in compute_materialize_paths(workspace_path, entity_id):
            remove_materialize_link(materialize_path)
        self.ref_repo.delete(workspace_path, entity_id)

    def unmaterialize_all_in_workspace(self, workspace_path: str) -> int:
        """清掉一个工作区里的全部物化链接与 ref 行；返回清掉的条数。"""
        refs = self.ref_repo.list_by_workspace(workspace_path)
        for ref in refs:
            remove_materialize_link(ref["materializePath"])
        self.ref_repo.delete_by_workspace(workspace_path)
        return len(refs)

    def unmaterialize_all_of_entity(self, entity_id: str) -> int:
        """全局删路径用——实体 blob 进废纸篓前，清掉每个引用工作区的
        `.stardust/materialized-entities/<eid>/` 链接与 ref 行。"""
        refs = self.ref_repo.list_by_entity(entity_id)
        cleaned = 0
        for ref in refs:
            remove_materialize_link(ref["materializePath"])
            self.ref_repo.delete(ref["workspacePath"], entity_id)
            cleaned += 1
        return cleaned

    def reconcile_entity_dir(self, entity_id: str) -> dict[str, str]:
        """第一跳：派生目录与池 blob 的硬链接对账。命名按 `ord ASC, id ASC`
        稳定排序（重对账不换名、不废掉工作区链接）；返回 `attId → 最终名`
        映射。"""
        attachments = self.att_repo.list_by_entity(entity_id)
        final_names = compute_materialized_names(attachments)
        entity_dir = compute_entity_dir(self.asset_center_root, entity_id)
        os.makedirs(entity_dir, exist_ok=True)
        keep: set[str] = set()
        by_id = {attachment["id"]: attachment for attachment in attachments}
        for attachment_id, candidate in final_names.items():
            keep.add(candidate)
            attachment = by_id.get(attachment_id)
            if attachment is None:
                continue
            pool_abs = os.path.join(self.asset_center_root, attachment["blobPath"])
            link_attachment(pool_abs, os.path.join(entity_dir, candidate))
        prune_entity_dir(entity_dir, keep)
        return final_names
