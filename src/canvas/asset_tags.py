"""资产标签写两条路由的服务层：三个服务方法 + 两个模块级纯函数。

- `validate_asset_tag_ids`、`mutate_canvas_asset_tag_ids` ——模块级纯函数；
- `AssetTags.update_asset_tags`、`update_asset_tags_batch`、
  `mutate_asset_tags_batch` ——服务类上的方法。

**为什么不是给 `CanvasTags` 加方法**：本包边界只许新建 `src/canvas/` 文件。
名册读写仍走 `CanvasTags`（`get_registry` / `read_registry` 的种子化与
严格读直接复用），本模块是它上面的一层薄编排——分成两个文件只是位置差别，
行为一致。

**三个方法都只写资产行、不写名册**（revision 不动）。落盘走 `Vault.commit_changes`
（行 + 名册一次 `replace_durably`）——名册那半传当前值（`None` 是"删键"，不是
"不动"，`src/canvas/vault.py` 的 `commit_changes` docstring 有这句话）。

**四处实现取舍**：

1. 活跃写计数不接入——它只影响统计、不影响响应体，本边界只做资产行与名册的落盘；
2. 写后广播不接——本边界没有事件总线，写完只回响应体；
3. `updated_at` 列不写——我们的行没有这一列，投影也不出它（`src/canvas/vault.py`
   模块 docstring 写明「行是 `AssetInfo` 的超集」）；
4. 资产行与名册在同一次落盘里提交，不会出现只写一半的中间态。
"""

from typing import Any, Mapping, Sequence

from .value_semantics import trim_text
from .tag_registry import CanvasTagNotFoundError
from .tag_service import CanvasTags
from .vault import TAG_IDS_METADATA_KEY, Vault, metadata_tag_ids, parse_metadata

# 每个资产最多挂一条彩色标签。
MAX_COLOR_TAGS_PER_ASSET = 1
# 一次批量贴/摘的资产（或覆写）条数上限。
MAX_CANVAS_TAG_ASSIGNMENTS_PER_BATCH = 500


class AssetTagsError(Exception):
    """资产标签写路径所有拒绝错误的基类。"""


class AssetTagRequestRejectedError(AssetTagsError):
    """形状合法、内容被拒 → 400，错误码 `INVALID_REQUEST`。"""


class AssetTagAssetNotFoundError(AssetTagsError):
    """要写标签的资产行不在 vault → 404，错误码 `ASSET_NOT_FOUND`。

    消息固定为 `Asset not found: <assetId>`，不带补句。

    ⚠️ 与 `src/canvas/errors.py` 的 `AssetNotFoundError` 不是同一个错误：那条是
    add-node 按 id 查的 404（消息带补句），这条是标签写两条的 404（消息只有一句）。
    同码不同词——`src/canvas/errors.py` 的 `AssetNotTrackedError` 与
    `AssetNotFoundError` 已经是同样两条 404、措辞各按场景写。
    """

    def __init__(self, asset_id: str) -> None:
        super().__init__(f"Asset not found: {asset_id}")


class AssetTagMetadataInvalidError(AssetTagsError):
    """资产行的 metadata 读不成对象 → 500，错误码 `INTERNAL_ERROR`。

    消息固定为 `Invalid asset metadata: <assetId>`。
    """

    def __init__(self, asset_id: str) -> None:
        super().__init__(f"Invalid asset metadata: {asset_id}")


def validate_asset_tag_ids(
    tag_ids: Sequence[Any], registry: Mapping[str, Any]
) -> dict[str, Any] | None:
    """一条标签 id 表的判据：不认识 / 重复 / 彩色超限。

    合法回 `None`；违规回 `{code, ...}` 三格之一——调用方（`update_asset_tags_batch`）
    按 code 转成 400 的消息。**判据顺序固定**：unknown → duplicate → 计数。
    """
    index = {tag["id"]: tag for tag in registry["tags"]}
    seen: set[Any] = set()
    color_count = 0
    for tag_id in tag_ids:
        tag = index.get(tag_id)
        if tag is None:
            return {"code": "unknown-tag", "tagId": tag_id}
        if tag_id in seen:
            return {"code": "duplicate-tag", "tagId": tag_id}
        seen.add(tag_id)
        if tag["kind"] == "color":
            color_count += 1
    if color_count > MAX_COLOR_TAGS_PER_ASSET:
        return {"code": "color-limit", "limit": MAX_COLOR_TAGS_PER_ASSET}
    return None


def mutate_canvas_asset_tag_ids(
    current_tag_ids: Sequence[str],
    tag: Mapping[str, Any],
    registry: Mapping[str, Any],
    operation: str,
) -> list[str]:
    """贴/摘一条标签之后的新 id 表。

    三支（按此顺序）：

    - `remove` → 过滤掉该 id 的**全部**副本；
    - `assign` 关键字 → 不在就追加（在就原样回一份副本）；
    - `assign` 彩色 → 新色置**首**、旧色全摘、关键字保留——每资产最多一条彩色，
      这是 `validate_asset_tag_ids` 那条 color-limit 的配套语义。
    """
    if operation == "remove":
        return [tag_id for tag_id in current_tag_ids if tag_id != tag["id"]]
    if tag["kind"] == "keyword":
        if tag["id"] in current_tag_ids:
            return list(current_tag_ids)
        return [*current_tag_ids, tag["id"]]
    tag_by_id = {candidate["id"]: candidate for candidate in registry["tags"]}
    return [
        tag["id"],
        *[
            tag_id
            for tag_id in current_tag_ids
            if tag_id != tag["id"] and tag_by_id.get(tag_id, {}).get("kind") != "color"
        ],
    ]


def _find_registry_tag(registry: Mapping[str, Any], tag_id: str) -> dict[str, Any]:
    """按 id 找一条标签；找不到 404。

    与 `src/canvas/tag_service.py` 的 `_find_tag` 是**同一判据的第二份**（那份是
    模块私有；跨模块借用等于把私有名变成公共契约，故重抄三行并在此注明——两边
    同步改，别只改一边）。
    """
    for candidate in registry["tags"]:
        if candidate.get("id") == tag_id:
            return candidate
    raise CanvasTagNotFoundError(tag_id)


class AssetTags:
    """资产行的标签写服务：单资产覆写 + 批量覆写 + 批量突变。

    单写者前提与 `Vault` / `CanvasTags` 同一句话：这个实例是资产行的唯一
    写者，没有外部写者。落盘与名册同一次 `replace_durably`（见模块 docstring）。
    """

    def __init__(self, vault: Vault, tags: CanvasTags | None = None) -> None:
        self._vault = vault
        self._tags = tags if tags is not None else CanvasTags(vault)

    # ── 单资产覆写 ────────────────────────────────────────────────

    def update_asset_tags(self, asset_id: str, tag_ids: Sequence[str]) -> dict[str, Any]:
        """一个资产的标签 id 表整份覆写 → `{ok: true, tagIds: [...]}`。

        本方法是 `update_asset_tags_batch` 的**薄包装**（一条 assignment），响应体
        取批量结果的第一条 `tagIds`——空结果的兜底分支到不了（空批已被 400 挡掉），
        保留是防御。
        """
        result = self.update_asset_tags_batch(
            [{"assetId": asset_id, "tagIds": list(tag_ids)}]
        )
        first = result["updatedAssets"][0]["tagIds"] if result["updatedAssets"] else []
        return {"ok": True, "tagIds": first}

    # ── 批量覆写 ──────────────────────────────────────────────────

    def update_asset_tags_batch(
        self, assignments: Sequence[Mapping[str, Any]]
    ) -> dict[str, Any]:
        """逐条资产整份覆写标签 id 表 → `{ok: true, updatedAssets: [{id, tagIds}]}`。

        **两段式**（顺序承重）：先把全部 assignment 验完（去空白后判空 → 重复资产 →
        标签表判据 → 资产行在不在 → metadata 读不读得出），**全部通过**才统一落盘
        ——第 2 条 404 时第 1 条也不写（用例钉住这一格）。

        清空（`tagIds: []`）的语义是**整键删掉** `metadata.tagIds`，不是留 `[]`：
        "打过标签但一个不剩"与"没打过"是两句话（`src/canvas/tag_service.py` 的
        `delete_tag` 同一套语义）。
        """
        self._tags.get_registry()
        registry = self._tags.read_registry()
        if len(assignments) == 0:
            raise AssetTagRequestRejectedError(
                "At least one asset tag assignment is required"
            )
        if len(assignments) > MAX_CANVAS_TAG_ASSIGNMENTS_PER_BATCH:
            raise AssetTagRequestRejectedError(
                f"一批最多允许 {MAX_CANVAS_TAG_ASSIGNMENTS_PER_BATCH} 条资产标签指派"
            )

        seen_asset_ids: set[str] = set()
        pending: list[tuple[dict[str, Any], dict[str, Any], list[str]]] = []
        for assignment in assignments:
            asset_id = trim_text(assignment["assetId"])
            if not asset_id:
                raise AssetTagRequestRejectedError("Asset id is required")
            if asset_id in seen_asset_ids:
                raise AssetTagRequestRejectedError(f"Duplicate asset id: {asset_id}")
            seen_asset_ids.add(asset_id)
            invalid = validate_asset_tag_ids(assignment["tagIds"], registry)
            if invalid is not None and invalid["code"] == "unknown-tag":
                raise AssetTagRequestRejectedError(f"未知的标签 id：{invalid['tagId']}")
            if invalid is not None and invalid["code"] == "duplicate-tag":
                raise AssetTagRequestRejectedError(f"重复的标签 id：{invalid['tagId']}")
            if invalid is not None and invalid["code"] == "color-limit":
                raise AssetTagRequestRejectedError(
                    f"每个资产最多允许 {invalid['limit']} 个颜色标签指派"
                )
            row = self._vault.get(asset_id)
            if row is None:
                raise AssetTagAssetNotFoundError(asset_id)
            metadata = parse_metadata(row.get("metadata"))
            if metadata is None:
                raise AssetTagMetadataInvalidError(asset_id)
            pending.append((row, metadata, list(assignment["tagIds"])))

        updated_assets: list[dict[str, Any]] = []
        updated_rows: list[dict[str, Any]] = []
        for row, metadata, tag_ids in pending:
            if tag_ids:
                metadata[TAG_IDS_METADATA_KEY] = tag_ids
            else:
                metadata.pop(TAG_IDS_METADATA_KEY, None)
            updated_rows.append({**row, "metadata": metadata})
            updated_assets.append({"id": row["id"], "tagIds": tag_ids})

        # 一次落盘（行 + 名册原样）。名册这半传当前值——`None` 是"删键"。
        self._vault.commit_changes(updated_rows, self._vault.canvas_tags())
        return {"ok": True, "updatedAssets": updated_assets}

    # ── 批量突变 ──────────────────────────────────────────────────

    def mutate_asset_tags_batch(self, request: Mapping[str, Any]) -> dict[str, Any]:
        """一批资产各贴/摘同一个标签 → `{ok: true, updatedAssets: [{id, tagIds}]}`。

        与覆写版的三处不同：

        1. **先验标签存在**（404），再逐条资产——"这个标签是谁"比"有哪些资产"先判；
        2. 新 id 表由 `mutate_canvas_asset_tag_ids` **在现表上算**（贴/摘），不是覆写；
        3. **无变化行跳过写**（`tagIds` 长度相同且逐项相等）——但 `updatedAssets`
           **每个入参资产都有一条**（哪怕没动）。
        """
        self._tags.get_registry()
        registry = self._tags.read_registry()
        asset_ids = request["assetIds"]
        if len(asset_ids) == 0:
            raise AssetTagRequestRejectedError("At least one asset id is required")
        if len(asset_ids) > MAX_CANVAS_TAG_ASSIGNMENTS_PER_BATCH:
            raise AssetTagRequestRejectedError(
                f"一批最多允许 {MAX_CANVAS_TAG_ASSIGNMENTS_PER_BATCH} 个资产 id"
            )
        tag = _find_registry_tag(registry, request["tagId"])

        seen_asset_ids: set[str] = set()
        pending: list[
            tuple[dict[str, Any], dict[str, Any], list[str], list[str]]
        ] = []
        for raw_asset_id in asset_ids:
            asset_id = trim_text(raw_asset_id)
            if not asset_id:
                raise AssetTagRequestRejectedError("Asset id is required")
            if asset_id in seen_asset_ids:
                raise AssetTagRequestRejectedError(f"Duplicate asset id: {asset_id}")
            seen_asset_ids.add(asset_id)
            row = self._vault.get(asset_id)
            if row is None:
                raise AssetTagAssetNotFoundError(asset_id)
            metadata = parse_metadata(row.get("metadata"))
            if metadata is None:
                raise AssetTagMetadataInvalidError(asset_id)
            current_tag_ids = metadata_tag_ids(metadata)
            tag_ids = mutate_canvas_asset_tag_ids(
                current_tag_ids, tag, registry, request["operation"]
            )
            pending.append((row, metadata, current_tag_ids, tag_ids))

        updated_assets = [
            {"id": row["id"], "tagIds": tag_ids}
            for row, _metadata, _current_tag_ids, tag_ids in pending
        ]
        updated_rows: list[dict[str, Any]] = []
        for row, metadata, current_tag_ids, tag_ids in pending:
            # 跳过无变化行：省一次重写（用例用「被写入的行」钉住这一格）。
            if len(tag_ids) == len(current_tag_ids) and all(
                left == right for left, right in zip(tag_ids, current_tag_ids)
            ):
                continue
            if tag_ids:
                metadata[TAG_IDS_METADATA_KEY] = tag_ids
            else:
                metadata.pop(TAG_IDS_METADATA_KEY, None)
            updated_rows.append({**row, "metadata": metadata})

        self._vault.commit_changes(updated_rows, self._vault.canvas_tags())
        return {"ok": True, "updatedAssets": updated_assets}


__all__ = [
    "MAX_CANVAS_TAG_ASSIGNMENTS_PER_BATCH",
    "MAX_COLOR_TAGS_PER_ASSET",
    "AssetTagAssetNotFoundError",
    "AssetTagMetadataInvalidError",
    "AssetTagRequestRejectedError",
    "AssetTagsError",
    "AssetTags",
    "mutate_canvas_asset_tag_ids",
    "validate_asset_tag_ids",
]
