"""拖到画布：把素材实体的附件 blob 逐个导入工作区 vault，
并在画布上为每个附件建一个可编辑的媒体节点。

模块组成（符号｜职责）：

| 符号 | 职责 |
|---|---|
| `media_type_for_attachment_kind` | 附件 kind → 媒体类型（document 归为 "file"） |
| `AssetCenterCanvasDrop` | 落位、逐个导入建节点、打组、失败回滚 |
| `CanvasServiceBridge` | 适配 `get_canvas` / `add_node_by_asset` / `delete_nodes` |
| `FilesImportBridge` | 把模块函数 `import_external` 绑上工作区根与 vault |
| `VaultAssetsBridge` | 暴露 vault 的 `get` / `update` |
| `CanvasGroupBridge` | 把打组适配成 `group_nodes(ids, {label})` 形态 |

**直接拷贝模型**：把每个附件的 blob 拷进工作区 vault，
逐附件建一张**正常可编辑**的 vault 资产节点（不是只读引用），≥2 时打组。

关键语义：

- **零附件不是错误**：`{nodeIds: [], groupId: null}`（读画布之前）。
- **fail-fast**：任何附件 import / vault 查询失败就抛——没有部分跳过路径；已建
  的节点回滚删除（`delete_nodes`），回滚失败只 warn。
- **落位**：有 position 走 `find_free_position_from_anchor`（shiftAxis=y）；没有走
  `find_free_position`（画布模式 + 碰撞盒）。碰撞盒按**附件 kind 的默认卡尺寸**算
  （≥2 张时加组内边距 x*2 / top+bottom）——注意与单个节点的 `size`（按资产比例
  算）是**两个不同的值**。
- **occupied 矩形**：画布上每个带 workflow 位置记录的节点占一格（`w/h` 取
  `size.width/height`，缺失回 350/200）；位置轴缺席（`{y}` 单轴格）时按 JS
  `undefined` 语义折 NaN——NaN 参与计算的结果与任何节点都不相交，即该矩形
  不参与碰撞占位。
- **tmp 副本**：blob 先拷进 `stardust-drop-entity-*` 临时目录再 import（import 会移动/复制文件），finally 无条件清 tmp、吞错。
- **meta 前传**：`meta.prompt`/`meta.user_desc` 真值才前传（`prompt`→
  vault.metadata.prompt、`user_desc`→description）；合并是浅覆盖（`{...cur.metadata, ...fwd}`），写后重读资产行。
- **四个协作件任一缺失 = 部署错线**：抛带重建提示的 Error（缺绑定要大声失败，不是静默降级）。

**桥**（本模块后半）：本仓库的 Canvas 集成了 vault / group_nodes / 落盘，
`files_import` 是模块函数——桥把它们适配成服务体需要的调用面（`get_canvas` /
`add_node_by_asset` / `delete_nodes` / `import_external` / `get` / `update` / `group_nodes`）。
"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
from typing import Any, Mapping

from canvas.asset_center.error_envelope import BadRequestError, NotFoundError
from canvas.asset_center.helpers import js_path_join
from canvas.asset_center.symlink_dir import _rm
from canvas.constants import CANVAS_MODE_WORKFLOW
from canvas.files_import import import_external
from canvas.media_node import build_media_node
from canvas.node_size import (
    GROUP_NODE_PADDING_BOTTOM,
    GROUP_NODE_PADDING_TOP,
    GROUP_NODE_PADDING_X,
    compute_node_size,
    default_node_size_for_kind,
)
from canvas.placement import (
    DEFAULT_PLACEMENT_GAP,
    find_free_position_from_anchor,
    js_num,
)
from canvas.incremental_layout import find_free_position
from canvas.value_semantics import is_truthy

logger = logging.getLogger(__name__)

# occupied 矩形 w/h 的缺省：节点缺 size 分量时按 350 / 200 计
_OCCUPIED_DEFAULT_WIDTH = 350
_OCCUPIED_DEFAULT_HEIGHT = 200

# mkdtemp 临时目录前缀（stardust-drop-entity-）
_TMP_DIR_PREFIX = "stardust-drop-entity-"


def media_type_for_attachment_kind(kind: Any) -> Any:
    """附件 kind → 媒体类型：document 归为 "file"，其余原样返回。"""
    return "file" if kind == "document" else kind


class AssetCenterCanvasDrop:
    """把素材实体的附件铺到画布：落位、导入 vault、建节点、打组、失败回滚。"""

    def __init__(
        self,
        asset_center: Any,
        canvas: Any,
        files_import: Any,
        assets: Any,
        canvas_group: Any,
    ) -> None:
        self.asset_center = asset_center
        self.canvas = canvas
        self.files_import = files_import
        self.assets = assets
        self.canvas_group = canvas_group

    async def drop_entity_to_canvas(
        self, entity_id: str, position: Any, attachment_ids: Any
    ) -> dict[str, Any]:
        """落位并建节点，返回 {ok, groupId, nodeIds}。"""
        result = await self.materialize_entity_to_canvas(
            entity_id, position, attachment_ids
        )
        return {"ok": True, "groupId": result["groupId"], "nodeIds": result["nodeIds"]}

    async def materialize_entity_to_canvas(
        self,
        entity_id: str,
        position: Any,
        attachment_ids_filter: Any,
    ) -> dict[str, Any]:
        """逐个附件导入 vault 并按落位建节点；≥2 个时打组，失败回滚已建节点。"""
        if (
            self.canvas is None
            or self.files_import is None
            or self.assets is None
            or self.canvas_group is None
        ):
            raise RuntimeError(
                "AssetCenter.dropEntityToCanvas 需要 FilesImportService、Canvas、"
                "资产域服务和 CanvasGroupService 协作（请在 AssetCenterModule "
                "中导入相应模块）。"
            )
        resolved = self.asset_center.resolve_entity_with_attachments(entity_id)
        if resolved is None:
            raise NotFoundError(
                {
                    "code": "entity_not_found",
                    "message": f"实体 {entity_id} 不存在",
                }
            )
        entity = resolved["entity"]
        root_path = resolved["rootPath"]
        attachments = resolved["attachments"]
        if (
            attachment_ids_filter is not None
            and len(attachment_ids_filter) > 0
        ):
            attachments = [
                attachment
                for attachment in attachments
                if attachment["id"] in attachment_ids_filter
            ]
        if len(attachments) == 0:
            return {"nodeIds": [], "groupId": None}
        node_ids: list[str] = []
        current_canvas = await self.canvas.get_canvas()
        occupied: list[dict[str, Any]] = []
        for node in current_canvas["nodes"]:
            pos = node["positions"].get(CANVAS_MODE_WORKFLOW)
            if pos is None:
                continue
            size = node.get("size")
            width = (
                size.get("width")
                if isinstance(size, Mapping) and size.get("width") is not None
                else _OCCUPIED_DEFAULT_WIDTH
            )
            height = (
                size.get("height")
                if isinstance(size, Mapping) and size.get("height") is not None
                else _OCCUPIED_DEFAULT_HEIGHT
            )
            # 位置轴缺席 = JS undefined：js_num 折 NaN（与谁都不相交）——rect 键名
            # 用 width/height（placement.Rect 形状）
            occupied.append(
                {
                    "x": js_num(pos.get("x") if isinstance(pos, Mapping) else None),
                    "y": js_num(pos.get("y") if isinstance(pos, Mapping) else None),
                    "width": width,
                    "height": height,
                }
            )
        if len(attachments) >= 2:
            total_width = 0
            max_height = 0
            for index, attachment in enumerate(attachments):
                size = default_node_size_for_kind(
                    media_type_for_attachment_kind(attachment["kind"])
                )
                total_width += size["width"]
                if index > 0:
                    total_width += DEFAULT_PLACEMENT_GAP
                if size["height"] > max_height:
                    max_height = size["height"]
            collision_size: Mapping[str, Any] = {
                "width": total_width + GROUP_NODE_PADDING_X * 2,
                "height": max_height + GROUP_NODE_PADDING_TOP + GROUP_NODE_PADDING_BOTTOM,
            }
        else:
            collision_size = default_node_size_for_kind(
                media_type_for_attachment_kind(attachments[0]["kind"])
            )
        if is_truthy(position):
            base = find_free_position_from_anchor(
                position,
                collision_size,
                occupied,
                {"gap": DEFAULT_PLACEMENT_GAP, "shiftAxis": "y"},
            )
        else:
            base = find_free_position(
                current_canvas["nodes"], current_canvas["mode"], collision_size
            )
        cursor_x = (
            base["x"] + GROUP_NODE_PADDING_X
            if len(attachments) >= 2
            else base["x"]
        )
        try:
            for index, attachment in enumerate(attachments):
                blob_abs_path = js_path_join(root_path, attachment["blobPath"])
                safe_name = (
                    os.path.basename(attachment["originalFilename"])
                    or attachment["id"]
                )
                tmp_dir = tempfile.mkdtemp(prefix=_TMP_DIR_PREFIX)
                tmp_path = os.path.join(tmp_dir, safe_name)
                asset: Any = None
                try:
                    shutil.copyfile(blob_abs_path, tmp_path)
                    imported = self.files_import.import_external([tmp_path])
                    imported_list = imported.get("imported") or []
                    asset_id = (
                        imported_list[0].get("id") if len(imported_list) > 0 else None
                    )
                    if not asset_id:
                        errors = imported.get("errors") or []
                        raise BadRequestError(
                            {
                                "code": "invalid_request",
                                "message": (
                                    f"附件 {attachment['id']} 导入失败："
                                    f"{errors[0].get('error') if len(errors) > 0 else 'no asset returned'}"
                                ),
                            }
                        )
                    forwarded: dict[str, Any] = {}
                    meta = attachment.get("meta")
                    if isinstance(meta, Mapping):
                        if is_truthy(meta.get("prompt")):
                            forwarded["prompt"] = meta["prompt"]
                        if is_truthy(meta.get("user_desc")):
                            forwarded["description"] = meta["user_desc"]
                    if len(forwarded) > 0:
                        current = self.assets.get(asset_id)
                        current_metadata = (
                            current.get("metadata")
                            if isinstance(current, Mapping)
                            and isinstance(current.get("metadata"), Mapping)
                            else {}
                        )
                        merged = {**current_metadata, **forwarded}
                        self.assets.update(asset_id, {"metadata": merged})
                    asset = self.assets.get(asset_id)
                finally:
                    # finally：递归强删临时目录；删除失败只吞，不影响主流程
                    try:
                        _rm(tmp_dir, recursive=True, force=True)
                    except OSError:
                        pass
                if asset is None:
                    raise NotFoundError(
                        {
                            "code": "attachment_file_missing",
                            "message": (
                                f"导入完成后，资产库里没有对应的资产：{attachment['id']}"
                            ),
                        }
                    )
                metadata = (
                    asset.get("metadata")
                    if isinstance(asset, Mapping)
                    and isinstance(asset.get("metadata"), Mapping)
                    else None
                )
                size = compute_node_size(
                    metadata.get("width") if metadata is not None else None,
                    metadata.get("height") if metadata is not None else None,
                )
                if size is None:
                    size = default_node_size_for_kind(asset.get("type"))
                child_y = (
                    base["y"] + GROUP_NODE_PADDING_TOP
                    if len(attachments) >= 2
                    else base["y"]
                )
                if index == 0:
                    resolved_position = {"x": cursor_x, "y": child_y}
                else:
                    resolved_position = find_free_position_from_anchor(
                        {"x": cursor_x, "y": child_y},
                        size,
                        occupied,
                        {"gap": DEFAULT_PLACEMENT_GAP, "shiftAxis": "y"},
                    )
                pos = {"x": resolved_position["x"], "y": resolved_position["y"]}
                node_id = await self.canvas.add_node_by_asset(asset, pos)
                node_ids.append(node_id)
                occupied.append(
                    {
                        "x": pos["x"],
                        "y": pos["y"],
                        "width": size["width"],
                        "height": size["height"],
                    }
                )
                cursor_x = pos["x"] + size["width"] + DEFAULT_PLACEMENT_GAP
        except BaseException as error:  # noqa: BLE001 —— 捕获一切后 rethrow
            if len(node_ids) > 0:
                try:
                    await self.canvas.delete_nodes(node_ids)
                except BaseException as rollback_error:  # noqa: BLE001 —— 捕获一切
                    logger.warning(
                        "dropEntityToCanvas rollback: deleteNodes failed for [%s]: %s",
                        ", ".join(node_ids),
                        rollback_error,
                    )
            raise
        group_id = None
        if len(node_ids) >= 2:
            group_id = (await self.canvas_group.group_nodes(
                node_ids, {"label": entity["name"]}
            ))["groupId"]
        return {"nodeIds": node_ids, "groupId": group_id}


# ── 四个桥：把本仓库的 Canvas / Vault 适配成服务体需要的调用面 ──


class CanvasServiceBridge:
    """Canvas 桥：`get_canvas` / `add_node_by_asset` / `delete_nodes`。

    `add_node_by_asset` 是本仓库 `build_media_node` + `replace_canvas` 的组合：
    变换在锁外完成，`replace_canvas` 自己取锁并持久化（不在此处重复加锁）；
    节点 id 由 `build_media_node` 产出的 node 取回。
    """

    def __init__(self, canvas_service: Any) -> None:
        self._canvas_service = canvas_service

    async def get_canvas(self) -> Any:
        return await self._canvas_service.get_canvas()

    async def add_node_by_asset(self, asset: Mapping[str, Any], position: Any) -> str:
        canvas = await self._canvas_service.get_canvas()
        outcome = build_media_node(canvas, asset, position)
        await self._canvas_service.replace_canvas(
            canvas=outcome["canvas"], source="internal"
        )
        return outcome["node"]["id"]

    async def delete_nodes(self, node_ids: list[str]) -> Any:
        return await self._canvas_service.delete_nodes(node_ids)


class FilesImportBridge:
    """文件导入桥：模块函数 `import_external` 绑上工作区根与 vault。"""

    def __init__(self, canvas_service: Any) -> None:
        self._canvas_service = canvas_service

    def import_external(self, absolute_paths: list[str]) -> dict[str, Any]:
        return import_external(
            absolute_paths,
            os.fspath(self._canvas_service.workspace_dir),
            self._canvas_service.vault,
        )


class VaultAssetsBridge:
    """vault 资产桥：`get` 直通；`update(id, {metadata})` = 整份
    替换 metadata 后 `commit_changes` 一次落盘（与
    `asset_surface.update_asset_metadata` 同一落盘口径）。"""

    def __init__(self, vault: Any) -> None:
        self._vault = vault

    def get(self, asset_id: Any) -> Any:
        return self._vault.get(asset_id)

    def update(self, asset_id: Any, patch: Mapping[str, Any]) -> None:
        row = self._vault.get(asset_id)
        if row is None:
            raise ValueError(
                f"[VaultAssetsBridge.update] asset row {asset_id!r} is not in the vault"
            )
        self._vault.commit_changes(
            [{**row, "metadata": patch["metadata"]}], self._vault.canvas_tags()
        )


class CanvasGroupBridge:
    """打组桥：`group_nodes(ids, {label})` → 本仓库
    `Canvas.group_nodes(ids, label=...)`。"""

    def __init__(self, canvas_service: Any) -> None:
        self._canvas_service = canvas_service

    async def group_nodes(
        self, node_ids: list[str], options: Mapping[str, Any]
    ) -> dict[str, Any]:
        return await self._canvas_service.group_nodes(
            node_ids, label=options.get("label")
        )
