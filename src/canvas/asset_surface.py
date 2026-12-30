"""资产行面的两条服务：按文件夹列资产、写资产 metadata。

| 函数 | 职责 |
|---|---|
| `list_assets_by_folder` | 按文件夹前缀列资产，回裸数组 |
| `update_asset_metadata` | 顶层浅合并，回 `{ok, ...}` |

**为什么是独立模块而不是进 `src/canvas/vault.py` / `src/canvas/asset_info.py`**：本包边界只许新建
`src/canvas/` 文件。两条读/写都只用 `Vault` 的公开口（`get` / `list` /
`commit_changes`）与投影（`to_asset_info_from_row` / `without_raw_metadata`），
是存储层上面的一层薄编排——与 `src/canvas/asset_tags.py` 的 `AssetTags`
（标签写两条）同一种分工。

## 与标签写两条的两个不同点

1. **metadata 读坏不 500**：这条解析失败或标量一律回落 `{}`、**数组照收**
   （数组按对象对待）；标签侧解析失败回 `null` 再 500。同一条坏行，改 metadata
   是 200、改标签是 500。
2. **保留键被剥掉**：`_RESERVED_META_KEYS` 里的 `__blobRef` / `__type` 在读-改-写
   一圈之后从 metadata 里消失，不是拒绝。

## 三条实现取舍

- `updated_at` 列不写——我们的行没有这一列（该列只喂序号日志与排序，不出网、
  无人读）。
- 行级 `width` / `height` / `duration_ms` 的注入不做——我们的行没有这三列。
- 写活动计数不接入——纯计数，响应体与出网零影响。
"""

import json
from typing import Any, Mapping

from .asset_info import rows_ordered_by_path, to_asset_info_from_row, without_raw_metadata
from .plugin_data import bucket_keys
from .value_semantics import is_truthy
from .vault import Vault

# 读-改-写 metadata 时剥掉的内部记账键：进不了出网 metadata。
_RESERVED_META_KEYS = frozenset({"__blobRef", "__type"})


class AssetMetadataNotFoundError(Exception):
    """要改 metadata 的资产行不在 vault → 404，错误码 `ASSET_NOT_FOUND`。

    消息固定为 `Asset not found: <assetId>`。

    与 `src/canvas/asset_tags.py` 的 `AssetTagAssetNotFoundError` 同码同词、不同类：
    那条是标签写两条的 404，这条是 metadata 写的 404。同码不同词可以并存，同词
    不同类分开定义，将来改一条不波及另一条（`src/canvas/errors.py` 的
    `AssetNotTrackedError` 与 `AssetNotFoundError` 也是同样两条 404、措辞各按场景）。
    """

    def __init__(self, asset_id: str) -> None:
        super().__init__(f"Asset not found: {asset_id}")


def list_assets_by_folder(vault: Vault, folder: str) -> list[dict[str, Any]]:
    """按文件夹前缀列资产 → **裸数组**、无 `metadata` 键。

    三条判据：

    - 行序 = 按 `path` 排序——走 `src/canvas/asset_info.py` 的 `rows_ordered_by_path`，
      **不是** `vault.list()` 的 `(created_at, id)` 序；
    - 前缀是 `folder + "/"`——名字恰好等于 folder 的文件自身不匹配、`folderx/…`
      不匹配；
    - **响应是裸数组**（路由原样返回），不是 `GET /api/assets` 那个
      `{assets: [...]}` 信封——两条路由两个形状。

    无错误分支：坏行在投影处抛 → 路由层收成 500。
    """
    prefix = f"{folder}/"
    return [
        without_raw_metadata(to_asset_info_from_row(row))
        for row in rows_ordered_by_path(vault.list())
        # 非字符串 path 在这里抛 AttributeError → 500。我们的 vault 读盘时就会
        # 拒绝非字符串 path，这一格只在手拼行上可达。
        if row["path"].startswith(prefix)
    ]


def _merge_metadata_base(raw: Any) -> dict[str, Any]:
    """合并基座：把行上的 metadata 读成可合并的字典，并剥掉保留键。

    合并等价于：

    1. 假值 → `{}`；
    2. 对象 → 浅拷贝、摘 `__blobRef` / `__type`；
    3. JSON 字符串 → 解析（失败/标量 → `{}`；数组照收）；
    4. 数组（字符串里解析出来的，或手改文件里直接存的）→ 按下标展开成键；
    5. 其余标量 → `{}`。

    我们的行**直接存对象**（不是字符串列）——两种都收。`src/canvas/vault.py` 的
    `parse_metadata` docstring 有同一条 Why。
    """
    if not is_truthy(raw):
        return {}
    if isinstance(raw, Mapping):
        parsed: Any = raw
    elif isinstance(raw, list):
        # 手改文件里直接存的数组：与 JSON 解析出来的同一种处理。
        parsed = raw
    elif isinstance(raw, str):
        try:
            decoded = json.loads(raw)
        except ValueError:
            return {}
        if not isinstance(decoded, (Mapping, list)):
            return {}
        parsed = decoded
    else:
        return {}
    if isinstance(parsed, list):
        return {str(index): value for index, value in enumerate(parsed)}
    return {key: value for key, value in parsed.items() if key not in _RESERVED_META_KEYS}


def update_asset_metadata(
    vault: Vault, asset_id: str, patch: Mapping[str, Any]
) -> dict[str, Any]:
    """顶层浅合并 → `{ok: true, metadata: {...}}`。

    三条判据：

    - **null 删键、其余覆盖**（含 `false` / `0` / `""`——只有 `null` 是删）；
    - 顶层**浅**合并：嵌套对象整份替换；
    - 响应 `metadata` 就是写后那一份（`merged` 恒是对象，空值兜底那一支到
      不了；保留它是防御）。

    写后键序按**客户端约定的对象序**重建（下标样键升序在前、其余按插入序）——
    出网与落盘都是这个序；`src/canvas/plugin_data.py` 的 `bucket_keys`
    就是按这条规则实现的那一处。键序只影响字节、不影响内容——但响应与 vault.json
    都是字节级契约（与 `src/server/http_errors.py` 的 `error_response` 属同一类）。
    """
    row = vault.get(asset_id)
    if row is None:
        raise AssetMetadataNotFoundError(asset_id)
    merged = _merge_metadata_base(row.get("metadata"))
    for key, value in patch.items():
        if value is None:
            merged.pop(key, None)
        else:
            merged[key] = value
    merged = {key: merged[key] for key in bucket_keys(merged)}
    # 一次落盘（行 + 名册原样）。名册这半传当前值——`None` 是"删键"。
    vault.commit_changes([{**row, "metadata": merged}], vault.canvas_tags())
    return {"ok": True, "metadata": merged}


__all__ = [
    "AssetMetadataNotFoundError",
    "list_assets_by_folder",
    "update_asset_metadata",
]
