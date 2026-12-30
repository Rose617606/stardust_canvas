r"""`asset_dependencies` 域的持久层。

外部符号：深度限制（`DEFAULT_LINEAGE_DEPTH` / `MAX_LINEAGE_DEPTH` /
`clamp_depth`）、三项查询（`SELECT_UPSTREAM_SQL` / `select_upstream`、
`SELECT_DOWNSTREAM_SQL` / `select_downstream`、`SELECT_INPUTS_SQL` /
`select_inputs`）、两项写入（`INSERT_DEPENDENCY_SQL` / `insert_dependency`、
`DELETE_DEPENDENCY_SQL` / `delete_dependency_by_id`）与 `parse_metadata`。
| `narrow_status` | `narrowStatus` |
| 三个 `to_*_node` ＋ 富化 | 同名 |
| 11 个 role 值 | `AssetRole` |
| 播种语句 | `syncAssetRoles` 的 `upsert` |

## 三处关键的语义（勿"顺手改"）

1. **边方向**：`child_id` 是**产出物**（下游），`parent_id` 是**输入**（上游）。
   upstream 从 `child_id = ?` 出发 → 取 `parent_id` 递归**向上**；downstream 方向相反；
   `inputs` **仅一跳**（`WHERE d.child_id = ?`）。
2. **两个 CTE 的守卫有意非对称**（保持原样，勿修）：upstream 的递归项多一句
   `u.parent_id IS NOT NULL`，downstream **没有**。
   行为上等价（NULL 永不等于 `child_id`），但这是已定事实——**不得"清理干净"**。
3. **`inputs` 的排序**：`ORDER BY (role = 'source') DESC, input_index ASC NULLS LAST,
   id ASC`——用途：`role=reference` 那一子集可据此重排出旧的
   `reference_images[]` 序列。

## 这一层为什么采用**函数**而非类

`vault_store/` 的类列表由 `tests/canvas/test_vault_store_handle_gate.py` **逐一列举**
（正好三个域子仓库，多一个少一个都红）。本域与它们共享同一条接缝（`VaultStore._connection`，
闸门点名的唯一允许范围），但**不新增类**：编排（跨库富化 / 事件 / 两条 400 闸）放在
`canvas/dependencies_service.py`，本模块仅做"语句 ＋ 行 → 出网对象"。

## 归属核验 / 事务

四条读都走 `store._connection`（包内接缝，口径见 `store.py`）；两条写**不自行开事务**
——调用方（服务层）用 `store.write_transaction()` 圈住"播种角色 ＋ 插入"或"先 SELECT
再 DELETE"，两半同生共死。
"""

from __future__ import annotations

import json
import math
import time
from typing import Any, Final, Mapping

from canvas.vault_store.store import VaultStore

# `var DEFAULT_LINEAGE_DEPTH = 5;`——`depth` 缺省
DEFAULT_LINEAGE_DEPTH: Final = 5

# `var MAX_LINEAGE_DEPTH = 50;`——DTO 的 `Max` 与 `clampDepth` 共用它
MAX_LINEAGE_DEPTH: Final = 50

# `AssetRole` 的 11 个值，**次序固定**。
# Why 值列表本身是契约：DTO 的 `IsEnum` 消息按这份次序拼（`role must be one of the
# following values: …`），次序错一个字，400 的句子就会不同。
ASSET_ROLES: Final[tuple[str, ...]] = (
    "source",
    "init_image",
    "style",
    "subject",
    "mask",
    "pose",
    "depth",
    "audio_track",
    "subtitle",
    "frame",
    "reference",
)

# `ROLE_DISPLAY_NAMES` / `ROLE_DESCRIPTIONS` 两张表的并集。
# ⚠️ 已知重复：`canvas/media_asset_record.py` 的 `ROLE_DEFS` 是**两行子集**
# （只播 `source` / `audio_track`）。收口时机＝写侧搬进本模块那一刻（搬家后置），
# 在那之前两处各自维护、本处是全 11 值的那一份。
ASSET_ROLE_DEFS: Final[Mapping[str, tuple[str, str]]] = {
    "source": (
        "Source",
        "Primary derivation input (e.g. the original image in img2img / upscale / remix).",
    ),
    "init_image": (
        "Init Image",
        "Starting image for Stable Diffusion img2img pipelines.",
    ),
    "style": (
        "Style",
        "Style reference for IP-Adapter, style transfer, or LoRA-style guidance.",
    ),
    "subject": (
        "Subject",
        "Subject identity reference for character / face consistency.",
    ),
    "mask": (
        "Mask",
        "Region mask used by inpainting / outpainting / segmentation backends.",
    ),
    "pose": (
        "Pose",
        "Pose reference (e.g. OpenPose ControlNet keypoints).",
    ),
    "depth": (
        "Depth",
        "Depth-map reference (e.g. Depth ControlNet, MiDaS output).",
    ),
    "audio_track": (
        "Audio Track",
        "Audio track input for lip-sync, video soundtrack, or audio analysis.",
    ),
    "subtitle": (
        "Subtitle",
        "Subtitle / caption track referenced by the generated asset.",
    ),
    "frame": (
        "Frame",
        "Specific video frame referenced as input.",
    ),
    "reference": (
        "Reference",
        "Generic / catch-all reference used when a more specific role is unknown "
        "(also the role assigned by the legacy reference_images backfill migration).",
    ),
}

# 角色初始数据的 upsert：`INSERT OR IGNORE` ＋
# `deprecated = 0` 硬编码。弃用标记不在本模块：`DEPRECATED_ROLES` 是
# **空 Set**，今天无行为，因此不实现。
UPSERT_ROLE_SQL: Final = (
    "INSERT OR IGNORE INTO asset_role_defs"
    " (role, display_name, description, deprecated, created_at)"
    " VALUES (?, ?, ?, 0, ?)"
)

# ── selectUpstream ─────────────────────────────────────────────────────
# 锚 `WHERE child_id = ?` depth=1；递归 `JOIN lineage_up AS u ON d.child_id = u.parent_id`
# ＋ `u.hop < ?` ＋ ★ `u.parent_id IS NOT NULL` 守卫（attachment 味的边不再往上爬）。
SELECT_UPSTREAM_SQL: Final = """WITH RECURSIVE lineage_up(
    dependency_id, parent_id, parent_attachment_id, child_id, role, input_index, operation, metadata, hop
  ) AS (
    SELECT id, parent_id, parent_attachment_id, child_id, role, input_index, operation, metadata, 1
      FROM asset_dependencies
     WHERE child_id = ?
    UNION ALL
    SELECT d.id, d.parent_id, d.parent_attachment_id, d.child_id, d.role, d.input_index, d.operation,
           d.metadata, u.hop + 1
      FROM lineage_up AS u
      JOIN asset_dependencies AS d
        ON d.child_id = u.parent_id
       AND u.parent_id IS NOT NULL
     WHERE u.hop < ?
  )
  SELECT u.dependency_id AS id,
         u.parent_id, u.parent_attachment_id, u.child_id, u.role,
         u.input_index, u.operation, u.metadata, u.hop AS depth,
         a.path AS parent_path, a.name AS parent_name, a.status AS parent_status
    FROM lineage_up AS u
    LEFT OUTER JOIN assets AS a ON a.id = u.parent_id
   ORDER BY u.hop, u.input_index NULLS LAST, u.dependency_id"""

# ── selectDownstream ───────────────────────────────────────────────────
# 反向对应：锚 `WHERE parent_id = ?`，递归 `JOIN lineage_down AS ds ON d.parent_id = ds.child_id`。
# ★ **没有** upstream 那句 `IS NOT NULL` 守卫——不对称是既定设计（见模块 docstring）。
SELECT_DOWNSTREAM_SQL: Final = """WITH RECURSIVE lineage_down(
    dependency_id, parent_id, parent_attachment_id, child_id, role, input_index, operation, metadata, hop
  ) AS (
    SELECT id, parent_id, parent_attachment_id, child_id, role, input_index, operation, metadata, 1
      FROM asset_dependencies
     WHERE parent_id = ?
    UNION ALL
    SELECT d.id, d.parent_id, d.parent_attachment_id, d.child_id, d.role, d.input_index, d.operation,
           d.metadata, ds.hop + 1
      FROM lineage_down AS ds
      JOIN asset_dependencies AS d ON d.parent_id = ds.child_id
     WHERE ds.hop < ?
  )
  SELECT ds.dependency_id AS id,
         ds.parent_id, ds.parent_attachment_id, ds.child_id, ds.role,
         ds.input_index, ds.operation, ds.metadata, ds.hop AS depth,
         a.path AS child_path, a.name AS child_name, a.status AS child_status
    FROM lineage_down AS ds
    LEFT OUTER JOIN assets AS a ON a.id = ds.child_id
   ORDER BY ds.hop, ds.input_index NULLS LAST, ds.dependency_id"""

# ── selectInputs：单跳、带 `created_at` ────────────────────────────────
SELECT_INPUTS_SQL: Final = """SELECT d.id,
       d.parent_id,
       d.parent_attachment_id,
       d.child_id,
       d.role,
       d.input_index,
       d.operation,
       d.metadata,
       d.created_at,
       a.path AS parent_path,
       a.name AS parent_name,
       a.status AS parent_status
  FROM asset_dependencies AS d
  LEFT OUTER JOIN assets AS a ON a.id = d.parent_id
 WHERE d.child_id = ?
 ORDER BY (d.role = ?) DESC, d.input_index NULLS LAST, d.id"""

# ── insertDependency ───────────────────────────────────────────────────
INSERT_DEPENDENCY_SQL: Final = """INSERT OR ABORT INTO asset_dependencies (
  child_id, parent_id, parent_attachment_id, role,
  input_index, operation, metadata, created_at
) SELECT ?, ?, ?, ?, ?, ?, ?, ?"""

# ── deleteDependencyById ───────────────────────────────────────────────
DELETE_DEPENDENCY_SQL: Final = "DELETE FROM asset_dependencies WHERE id = ?"

# 删前先读 `child_id, parent_id`——行删掉之后就取不到了
SELECT_DEPENDENCY_IDENTITY_SQL: Final = (
    "SELECT child_id, parent_id FROM asset_dependencies WHERE id = ?"
)


def _is_finite_number(value: Any) -> bool:
    """`Number.isFinite(value)` 的口径：**bool 不算 number**（`typeof true !== "number"`）。"""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def clamp_depth(depth: Any) -> int:
    """`clampDepth`：缺省 5、夹在 `[1, 50]`、取 `Math.floor`、非有限值回 5。

    ⚠️ **REST 上看不到它**：`LineageQueryDto`（`IsInt @Min(1) @Max(50)`）先执行，
    `?depth=0` / `?depth=abc` 在 DTO 层就已 400。它仅在"有人直接调服务层"时起作用。
    """
    raw = DEFAULT_LINEAGE_DEPTH if depth is None else depth
    if not _is_finite_number(raw):
        return DEFAULT_LINEAGE_DEPTH
    return max(1, min(math.floor(raw), MAX_LINEAGE_DEPTH))


def _query_all(store: VaultStore, sql: str, parameters: tuple[Any, ...]) -> list[dict[str, Any]]:
    """执行读语句 → 返回**列字典**列表（列名取自 `cursor.description`）。

    Why 用 `dict(zip(description, row))` 而不用 `row_factory`：那条连接由三个域子仓库
    共用，改全局 `row_factory` 会顺带改掉别人的读形状。参数一律绑定，不拼接 SQL
    （工程规范 #6：外部输入（asset id / role）不得进入字符串）。
    """
    cursor = store._connection.execute(sql, parameters)
    names = [description[0] for description in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def select_upstream(store: VaultStore, asset_id: str, depth: Any) -> list[dict[str, Any]]:
    """`selectUpstream`：沿递归 CTE 向上，从锚那一跳开始。"""
    capped_depth = clamp_depth(depth)
    return _query_all(store, SELECT_UPSTREAM_SQL, (asset_id, capped_depth))


def select_downstream(store: VaultStore, asset_id: str, depth: Any) -> list[dict[str, Any]]:
    """`selectDownstream`：`selectUpstream` 的对应物。"""
    capped_depth = clamp_depth(depth)
    return _query_all(store, SELECT_DOWNSTREAM_SQL, (asset_id, capped_depth))


def select_inputs(store: VaultStore, asset_id: str) -> list[dict[str, Any]]:
    """`selectInputs`：单跳、全部 role，其中 `source` 行排最前。"""
    return _query_all(store, SELECT_INPUTS_SQL, (asset_id, "source"))


def insert_dependency(store: VaultStore, args: Mapping[str, Any]) -> dict[str, int]:
    """`insertDependency`：写入一行，返回 `{id}`。

    两处空值语义：`metadata` 为空对象 ⇒ 写 **NULL**；`input_index`
    缺省/None ⇒ NULL；`parent_id` / `parent_attachment_id` 缺省 ⇒ NULL
    （`?? null`）。`now` 可注入，缺省取墙上毫秒。
    """
    metadata = args.get("metadata")
    metadata_json = (
        json.dumps(metadata) if isinstance(metadata, Mapping) and len(metadata) > 0 else None
    )
    input_index = args.get("input_index")
    cursor = store._connection.execute(
        INSERT_DEPENDENCY_SQL,
        (
            args["child_id"],
            args.get("parent_id"),
            args.get("parent_attachment_id"),
            args["role"],
            None if input_index is None else input_index,
            args.get("operation"),
            metadata_json,
            args.get("now") if args.get("now") is not None else _now_ms(),
        ),
    )
    return {"id": int(cursor.lastrowid)}


def delete_dependency_by_id(store: VaultStore, dependency_id: int) -> dict[str, bool]:
    """`deleteDependencyById`：以 `changes > 0` 判定。

    **幂等**：行不存在 ⇒ `{"deleted": False}`（不是错误，调用方无需打 404 官司）。
    """
    cursor = store._connection.execute(DELETE_DEPENDENCY_SQL, (dependency_id,))
    return {"deleted": cursor.rowcount > 0}


def select_dependency_identity(store: VaultStore, dependency_id: int) -> dict[str, Any] | None:
    """删除前的那一读：`{child_id, parent_id}`；行不存在 ⇒ `None`。"""
    cursor = store._connection.execute(SELECT_DEPENDENCY_IDENTITY_SQL, (dependency_id,))
    names = [description[0] for description in cursor.description]
    row = cursor.fetchone()
    return None if row is None else dict(zip(names, row))


def _now_ms() -> int:
    """`Date.now()` 的对应物（与 `store._now_ms` 同一个取值口径：墙上毫秒）。"""
    return int(time.time() * 1000)


def seed_asset_roles(store: VaultStore, created_at: int) -> int:
    """`syncAssetRoles` 的最小等价物：11 行 `INSERT OR IGNORE`。

    **Why 须有**：`role TEXT NOT NULL REFERENCES asset_role_defs(role)`
    ＋ 打开数据库即 `PRAGMA foreign_keys = ON` ⇒ 空表上的第一行依赖就会撞 FK。本实现没有启动钩子
    （`app.py` 的接线在外层），因此在"插入那一跳"补种子，把 11 个 role 灌好。
    返回播种的条数（调用方/测试可核）。
    """
    for role in ASSET_ROLES:
        display_name, description = ASSET_ROLE_DEFS[role]
        store._connection.execute(UPSERT_ROLE_SQL, (role, display_name, description, created_at))
    return len(ASSET_ROLES)


def parse_metadata(raw: Any) -> dict[str, Any] | None:
    """`parseMetadata`：**非对象 / 解析失败 / 假值 ⇒ `None`**。

    这里的 `None` 表示"**键缺席**"（调用方据此不写该键），而不是"写入一个 null"。
    """
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if isinstance(parsed, dict):
        return parsed
    return None


def narrow_status(raw: Any) -> str | None:
    """`narrowStatus`：收窄为 `"active" | "missing" | null`。"""
    if raw is None:
        return None
    if raw == "active" or raw == "missing":
        return raw
    return None


def apply_attachment_brief_to_lineage_node(
    node: dict[str, Any],
    parent_attachment_id: Any,
    attachment_briefs: Mapping[str, Mapping[str, Any]],
) -> None:
    """`applyAttachmentBriefToLineageNode`：四个富化键。

    仅当 `parent_attachment_id` **非 null** 且**附件在册**时出现（附件被删 / 属主软删
    ⇒ 整族键缺席——渲染端据此判"attachment deleted"）。
    """
    if parent_attachment_id is None:
        return
    brief = attachment_briefs.get(parent_attachment_id)
    if brief is None:
        return
    node["parent_attachment_filename"] = brief["filename"]
    node["parent_attachment_entity_id"] = brief["entityId"]
    node["parent_attachment_entity_name"] = brief["entityName"]
    node["parent_attachment_entity_type"] = brief["entityType"]


def to_upstream_node(
    row: Mapping[str, Any], attachment_briefs: Mapping[str, Mapping[str, Any]]
) -> dict[str, Any]:
    """`toUpstreamNode`：键序固定；三个可选格为空则缺席。"""
    node: dict[str, Any] = {
        "id": row["id"],
        "parent_id": row["parent_id"],
        "parent_attachment_id": row["parent_attachment_id"],
        "child_id": row["child_id"],
        "role": row["role"],
    }
    if row["input_index"] is not None:
        node["input_index"] = row["input_index"]
    if row["operation"] is not None:
        node["operation"] = row["operation"]
    metadata = parse_metadata(row["metadata"])
    if metadata is not None:
        node["metadata"] = metadata
    node["depth"] = row["depth"]
    node["parent_path"] = row["parent_path"]
    node["parent_name"] = row["parent_name"]
    node["parent_status"] = narrow_status(row["parent_status"])
    apply_attachment_brief_to_lineage_node(node, row["parent_attachment_id"], attachment_briefs)
    return node


def to_downstream_node(
    row: Mapping[str, Any], attachment_briefs: Mapping[str, Mapping[str, Any]]
) -> dict[str, Any]:
    """`toDownstreamNode`：对应物，末段三格换 `child_*`。"""
    node: dict[str, Any] = {
        "id": row["id"],
        "parent_id": row["parent_id"],
        "parent_attachment_id": row["parent_attachment_id"],
        "child_id": row["child_id"],
        "role": row["role"],
    }
    if row["input_index"] is not None:
        node["input_index"] = row["input_index"]
    if row["operation"] is not None:
        node["operation"] = row["operation"]
    metadata = parse_metadata(row["metadata"])
    if metadata is not None:
        node["metadata"] = metadata
    node["depth"] = row["depth"]
    node["child_path"] = row["child_path"]
    node["child_name"] = row["child_name"]
    node["child_status"] = narrow_status(row["child_status"])
    apply_attachment_brief_to_lineage_node(node, row["parent_attachment_id"], attachment_briefs)
    return node


def to_input_node(
    row: Mapping[str, Any], attachment_briefs: Mapping[str, Mapping[str, Any]]
) -> dict[str, Any]:
    """`toInputNode`：**多一个 `created_at`、不带 `depth`**。"""
    node: dict[str, Any] = {
        "id": row["id"],
        "parent_id": row["parent_id"],
        "parent_attachment_id": row["parent_attachment_id"],
        "child_id": row["child_id"],
        "role": row["role"],
    }
    if row["input_index"] is not None:
        node["input_index"] = row["input_index"]
    if row["operation"] is not None:
        node["operation"] = row["operation"]
    metadata = parse_metadata(row["metadata"])
    if metadata is not None:
        node["metadata"] = metadata
    node["created_at"] = row["created_at"]
    node["parent_path"] = row["parent_path"]
    node["parent_name"] = row["parent_name"]
    node["parent_status"] = narrow_status(row["parent_status"])
    apply_attachment_brief_to_lineage_node(node, row["parent_attachment_id"], attachment_briefs)
    return node


# 显式列出公开面（与仓内其它模块同款）
__all__ = [
    "ASSET_ROLES",
    "ASSET_ROLE_DEFS",
    "DEFAULT_LINEAGE_DEPTH",
    "DELETE_DEPENDENCY_SQL",
    "INSERT_DEPENDENCY_SQL",
    "MAX_LINEAGE_DEPTH",
    "SELECT_DOWNSTREAM_SQL",
    "SELECT_INPUTS_SQL",
    "SELECT_UPSTREAM_SQL",
    "UPSERT_ROLE_SQL",
    "apply_attachment_brief_to_lineage_node",
    "clamp_depth",
    "delete_dependency_by_id",
    "insert_dependency",
    "narrow_status",
    "parse_metadata",
    "seed_asset_roles",
    "select_dependency_identity",
    "select_downstream",
    "select_inputs",
    "select_upstream",
    "to_downstream_node",
    "to_input_node",
    "to_upstream_node",
]
