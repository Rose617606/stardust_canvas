"""一行资产行 → 网关 `AssetInfo` 投影（`GET /api/assets` 的出网形状）。

投影最多输出 **30 键**（条件键缺席时少几个）：标签 UI 读 `id` / `tagIds`，
画布条目读 `type` / `name` / `path` / `time` / 尺寸族；前端读到的字段形状见
`web/src/assetSurface/assetSurfaceConstants.ts` 的 `AssetSurfaceRecord`。

## 取值判据分三族（混用会把"缺席"与"空值"抹平）

| 判据 | 键 | 说明 |
|---|---|---|
| 只挡 `None`（`0` / `""` 照出） | `prompt` / `model` / `description` | 缺键与显式空值都出 `""` |
| 在才写（键存在就出，哪怕值是 `None`） | `width` / `height` / `aspect_ratio` / `voice_id` / `lyrics` / `composition_plan` / `params` / `backend` / `model_id` / `source_tool` / `cloud_trace_id` / `cloud_task_id` / `gateway_task_id` / `provider_task_id` / `duration` / `reference_images` / `subtitle_path` | 键缺席才缺席 |
| 只收数组里的字符串项 | `tagIds` | 不是数组 ⇒ 整键缺席 |

第三族与 `src/canvas/vault.py` 的 `metadata_tag_ids` 不同：那个函数非数组回 `[]`
（服务"谁挂了标签"），本键非数组则缺席（服务"这一行有没有标签"）。渲染端两者都读成
"没有标签"，但出网字节不同——`[]` 与缺席不是同一个形状，不能合并。

## 存储形状的落点

- **`type`**：进投影时该字段已是 enroll 时算好的值（存在 `metadata` 的保留键
  `__type` 里，读口剥出成行字段），直取；存储值缺失（手改文件）
  → 由 `file_type_from_mime(None, path)` 从扩展名重算。
- **`time`**：进投影时该字段已是定宽 UTC ISO 串（读口由 `created_at` 的 epoch
  毫秒转出），直取。三格：规范串 → 直取；`None` → `"1970-01-01T00:00:00.000Z"`
  （epoch，不是"坏时间"）；其余（坏串 / 数字 / 布尔）→ 抛 `ValueError`（路由层收成
  500）。数字那一格**不完全一致**：本仓存储从不写数字，只在手改文件里可达，一律按
  坏形状收。
- **`status`**：读行上的状态列（`missing` 照出、其余一律 `active`；列由
  `src/canvas/vault_reconcile.py` 的 `run_reconcile` 那一族维护）。⚠️ 这一格与
  `src/canvas/vault.py` 的 `asset_status` 不是"两句相反的话"：前者答"库里怎么记的"，
  后者答"盘上还在不在"。两份并存，服务的也不是同一条路；把这一格改成查盘等于凭空造
  一个存储层没有维护的中间态——要收口得先让 reconcile 把列维护起来。
- **`candidate`**：行上 `candidate_asset_id` 与 `candidate_path` 两列都真值 →
  出 `{asset_id, path}`（排在 `status` 之后）；否则整键缺席。
- **`fileSize`**：直取行上的同名列（读口由 `size` 列投影）；`None` 照出
  `null`（SQLite NULL）。

## 元数据的读法

行上的 `metadata` 经 `src/canvas/vault.py` 的 `parse_metadata` 收口：读不成对象
→ `{}`（本模块再兜一层 `or {}`）。行**直接存对象**；解析得出来但不是对象的 JSON
（数组 / 标量，手改文件才可能）按"读不成"回落 `{}`。
"""

import re
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping

from .value_semantics import is_truthy
from .vault import (
    ASSET_STATUS_ACTIVE,
    ASSET_STATUS_MISSING,
    file_type_from_mime,
    parse_metadata,
)

# ─────────────────────────────────────────────────────────────────────
# ① 时间域：存储时间的定宽形状与三格投影
# ─────────────────────────────────────────────────────────────────────
# 时间列的定宽形状（契约逐字不动）：四位年 + 三位毫秒 + Z。
# 判据用 `re.match` 而不是 `fullmatch`：模式首尾自带 `^`/`$`，`$` 允许末尾换行
# 通过——这是当前形状语义（生成端 `vault._now_iso` 写的就是规范串；手改文件里的
# `time` 必须长这样才出网）。`\d` 按 Unicode 十进制数字匹配，同一契约。
_CANONICAL_TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")

# `None` 时间的出网值：epoch 常量，不是"坏时间"（坏形状走抛错那一格）。
_EPOCH_TIME = "1970-01-01T00:00:00.000Z"


def _project_time(raw: Any) -> str:
    """`time` 的三格投影：规范串直取 / `None` → epoch / 其余抛 `ValueError`。见模块 docstring。"""
    if raw is None:
        return _EPOCH_TIME
    is_canonical = isinstance(raw, str) and _CANONICAL_TIME_RE.match(raw) is not None
    if is_canonical:
        return raw
    raise ValueError(f"asset row time is not in the canonical ISO shape: {raw!r}")


# ─────────────────────────────────────────────────────────────────────
# ② 键表域：投影读取的名单
# ─────────────────────────────────────────────────────────────────────
# 为何是这些键（不是"顺手抄一遍 metadata 键"）：
# - `_TEXT_KEYS`：画布与标签 UI 直接当文案显示的三个键。缺键与 `None` 都出 `""`，
#   保证前端拿到的永远是字符串；`0` / `""` 是值，照出。
# - `_PRESENT_KEYS`：只在 metadata 里出现才出网的 17 个可选键，**键序即出网键序**
#   （见模块 docstring 的三族判据表）。它们大多是生成参数 / 云端追踪 / 素材引用，
#   前端按"键在不在"判能力，缺席即"未知"，不能补空值。
# - `tagIds` 不进键表：它只收数组里的字符串项，且不是数组就整键缺席（第三族）。
_TEXT_KEYS: tuple[str, ...] = ("prompt", "model", "description")

_PRESENT_KEYS: tuple[str, ...] = (
    "width",
    "height",
    "aspect_ratio",
    "voice_id",
    "lyrics",
    "composition_plan",
    "params",
    "backend",
    "model_id",
    "source_tool",
    "cloud_trace_id",
    "cloud_task_id",
    "gateway_task_id",
    "provider_task_id",
    "duration",
    "reference_images",
    "subtitle_path",
)


# ─────────────────────────────────────────────────────────────────────
# ③ 投影域：一行资产行 → 出网对象
# ─────────────────────────────────────────────────────────────────────
def to_asset_info_from_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """一行资产行 → 网关 `AssetInfo` 投影。

    键序是出网字节的契约，别重排：`id` / `path` / `type` / `name` / 三个文案键 /
    `time` / `fileSize` → 在才写族 → `tagIds` → `metadata` → `status` → `candidate`。
    `status` 读**行上的列**（`missing` 照出、其余 `active`），理由见模块 docstring；
    `candidate` 是条件键，判据见下面那一段。
    """
    metadata = parse_metadata(row.get("metadata")) or {}

    # 存储值优先；缺失（含手改文件里的非字符串坏值）则从 path 的扩展名重算。
    stored_type = row.get("type")
    if isinstance(stored_type, str):
        projected_type = stored_type
    else:
        projected_type = file_type_from_mime(None, row.get("path"))

    info: dict[str, Any] = {
        "id": row.get("id"),
        "path": row.get("path"),
        "type": projected_type,
        "name": row.get("name"),
    }

    # 文案族：只挡 `None`；`0` / `""` 照出（见模块 docstring 第一族）。
    for key in _TEXT_KEYS:
        value = metadata.get(key)
        info[key] = "" if value is None else value

    info["time"] = _project_time(row.get("time"))
    info["fileSize"] = row.get("fileSize")

    # 在才写族：键存在（哪怕值是 `None`）才出网；键序跟 `_PRESENT_KEYS` 走。
    for key in _PRESENT_KEYS:
        if key in metadata:
            info[key] = metadata[key]

    # tagIds：只收数组、只留字符串项；否则整键缺席（与 `vault.metadata_tag_ids`
    # 的 `[]` 回落不同，两份形状不能合并——见模块 docstring）。
    tag_ids = metadata.get("tagIds")
    if isinstance(tag_ids, list):
        info["tagIds"] = [tag_id for tag_id in tag_ids if isinstance(tag_id, str)]

    info["metadata"] = metadata

    # 读行上的 status 列，严格判 "missing"：列缺席 / `None` / 坏形状一律落
    # `active`。不要改成查盘——查盘是 `src/canvas/vault.py` 的 `asset_status`
    # 那条路，见模块 docstring。
    if row.get("status") == ASSET_STATUS_MISSING:
        info["status"] = ASSET_STATUS_MISSING
    else:
        info["status"] = ASSET_STATUS_ACTIVE

    # 候选指针（行内合并 UI 那一格）：两列都真值才出 `{asset_id, path}`，否则整键
    # 缺席。判据用 `is_truthy`（B12 迁入）：两列是 TEXT／NULL，但手改坏的行可能
    # 出现别的 JSON 值（`[]` / `{}` 按真值判据算真，Python 的 `bool` 会判假）。
    candidate_asset_id = row.get("candidate_asset_id")
    candidate_path = row.get("candidate_path")
    if is_truthy(candidate_asset_id) and is_truthy(candidate_path):
        info["candidate"] = {"asset_id": candidate_asset_id, "path": candidate_path}

    return info


# ─────────────────────────────────────────────────────────────────────
# ④ 变换域：摘键与列表排序
# ─────────────────────────────────────────────────────────────────────
def without_raw_metadata(asset: Mapping[str, Any]) -> dict[str, Any]:
    """摘掉 `metadata` 一个键；本就没有则原样返回一份拷贝。

    Why 默认不带 metadata 出网：整份 blob 会把每个平铺字段重复序列化一遍，
    还带没有上限的未投影键，全量带出会把响应推到几十 MB。
    需要未投影键的调用方走 `?include=metadata`。
    """
    stripped = dict(asset)
    stripped.pop("metadata", None)
    return stripped


def rows_ordered_by_path(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """全部行按 `path` 升序。

    判据与 SQLite 的 BINARY 排序一致：按 UTF-8 字节比较，UTF-8 保码点序，所以
    Python `str` 排序与之同序——不必另写字节级比较。这是 `GET /api/assets` 的数组序；
    `src/canvas/vault.py` 的 `Vault.list` 按 `created_at, id` 排，是**另一条**序，别混。
    """
    materialized = [dict(row) for row in rows]
    materialized.sort(key=lambda item: item.get("path") or "")
    return materialized


__all__ = [
    "rows_ordered_by_path",
    "to_asset_info_from_row",
    "without_raw_metadata",
]
