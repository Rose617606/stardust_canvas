r"""依赖图服务层 —— 五条依赖路由背后的读写实现。

## 三条承重语义

1. **两条 400 是"抛"**（互斥 / 自引用）：本层抛 `DependencyRequestRejectedError`
   （字符串载荷、**不带 `code`**），由路由层翻 400 信封。
2. **事件只有两处**：插入成功时载荷的 `change` 为 `"added"`；删除**真的删掉一行**——
   即删除生效且事前读到了原行——才发 `"removed"`。幂等那一跳**不发**（避免缓存失效风暴）。
   本模块不持有真总线（`canvas/event_bus.py` 的 `EventBus` / `NullEventBus`）：
   注入点 `None` ⇒ 空实现。
3. **附件富化跨库读 asset-center**：附件在册 **且** 属主实体未软删
   ⇒ 四个富化字段；否则整族缺席（渲染端据此判"attachment deleted"）。asset-center
   缺席时只 warn、不抛（可选依赖的同一处置）。

## 一处最小增量（已记录）

角色定义表应在**启动期**灌入 11 个 role，本层没有启动钩子（`app.py` 的装配归接线包），
而 `role` 列有 FK ⇒ 空库上 9 个角色的第一行就撞 FK。
本层按最小增量在**插入那一跳**补种子（`seed_asset_roles`，`INSERT OR IGNORE`，幂等）。
"""

from __future__ import annotations

import logging
import time
from typing import Any, Mapping

from canvas.event_bus import EventBus, NullEventBus
from canvas.vault_store.dependencies_repo import (
    clamp_depth,
    delete_dependency_by_id,
    insert_dependency,
    seed_asset_roles,
    select_dependency_identity,
    select_downstream,
    select_inputs,
    select_upstream,
    to_downstream_node,
    to_input_node,
    to_upstream_node,
)
from canvas.vault_store.store import VaultStore

logger = logging.getLogger(__name__)

# `dependencies:changed` 事件载荷里 `change` 的两个取值
DEPENDENCY_CHANGE_ADDED = "added"
DEPENDENCY_CHANGE_REMOVED = "removed"

# 依赖变更广播的事件名
DEPENDENCIES_CHANGED_EVENT = "dependencies:changed"

# 两条 400 前置闸的提示句
MUTUALLY_EXCLUSIVE_MESSAGE = (
    "dependency conflict: parent_id and parent_attachment_id are mutually exclusive"
)


class DependencyRequestRejectedError(Exception):
    """服务层的两条 400 前置闸（互斥 / 自引用）。

    **不折成 HTTP**：异常只带提示句，路由层按本仓约定翻
    `{code: INVALID_REQUEST, message}`（异常体本身不带错误码）。
    """


def _self_reference_message(child_id: str) -> str:
    """自引用闸的提示句：`child_id` 与 `parent_id` 同为该值。"""
    return f"dependency self-reference rejected: child_id and parent_id are both {child_id}"


class Dependencies:
    """五条依赖路由的服务层。

    构造形状与域子仓库一致：**注入 `VaultStore`**（连接与锁都从它拿），
    外加两个可选的注入点——`event_bus`（缺省挂空实现）与
    `asset_center`（跨库富化的出处，缺席 ⇒ 只 warn）。
    """

    def __init__(
        self,
        store: VaultStore,
        *,
        event_bus: EventBus | None = None,
        asset_center: Any | None = None,
    ) -> None:
        self._store = store
        self._event_bus = event_bus if event_bus is not None else NullEventBus()
        self._asset_center = asset_center

    # ── 读三条 ──────────────────────────────────────────────────────────

    def get_upstream(self, asset_id: str, depth: Any = None) -> dict[str, Any]:
        """递归 CTE 向上走。`depth` 在响应里回**夹取后**的值。"""
        capped_depth = clamp_depth(depth)
        rows = select_upstream(self._store, asset_id, capped_depth)
        attachment_briefs = self.prefetch_attachment_briefs(rows)
        return {
            "asset_id": asset_id,
            "depth": capped_depth,
            "nodes": [to_upstream_node(row, attachment_briefs) for row in rows],
        }

    def get_downstream(self, asset_id: str, depth: Any = None) -> dict[str, Any]:
        """`get_upstream` 的对应物。"""
        capped_depth = clamp_depth(depth)
        rows = select_downstream(self._store, asset_id, capped_depth)
        attachment_briefs = self.prefetch_attachment_briefs(rows)
        return {
            "asset_id": asset_id,
            "depth": capped_depth,
            "nodes": [to_downstream_node(row, attachment_briefs) for row in rows],
        }

    def get_inputs(self, asset_id: str) -> dict[str, Any]:
        """**单跳**全 role：`source` 行排最前、回 `inputs`。

        用途：调用方按 `role=reference` 过滤那一子集，即可复原 `reference_images[]`
        序列。
        """
        rows = select_inputs(self._store, asset_id)
        attachment_briefs = self.prefetch_attachment_briefs(rows)
        return {
            "asset_id": asset_id,
            "inputs": [to_input_node(row, attachment_briefs) for row in rows],
        }

    # ── 跨库富化 ────────────────────────────────────────────────────────

    def prefetch_attachment_briefs(
        self, rows: list[Mapping[str, Any]]
    ) -> dict[str, dict[str, Any]]:
        """把行里出现过的 `parent_attachment_id` 解析成展示摘要。

        **缺席即"坏了"**：附件被删 / 属主实体已软删 / asset-center 不可用——三种都
        表现为"返回的节点上没有那四个富化键"。
        """
        attachment_ids = dict.fromkeys(
            row["parent_attachment_id"] for row in rows if row["parent_attachment_id"] is not None
        )
        briefs: dict[str, dict[str, Any]] = {}
        if not attachment_ids:
            return briefs
        if self._asset_center is None:
            logger.warning(
                "AssetCenter unavailable; %s attachment lineage row(s) will render "
                "as broken (entity_id=%s...)",
                len(attachment_ids),
                next(iter(attachment_ids)),
            )
            return briefs
        for attachment_id in attachment_ids:
            attachment = self._asset_center.get_attachment_by_id(attachment_id)
            if attachment is None:
                continue
            entity = self._asset_center.find_entity_by_id(attachment["entityId"])
            # `find_entity_by_id` 在本仓实现里已过滤软删（只回未软删的行）；这里仍
            # 显式判 `deletedAt`，对更宽的 asset-center 实现（或测试替身）同样是那条判据。
            if entity is None or entity.get("deletedAt") is not None:
                continue
            briefs[attachment_id] = {
                "filename": attachment["originalFilename"],
                "entityId": entity["id"],
                "entityName": entity["name"],
                "entityType": entity["type"],
            }
        return briefs

    # ── 写两条 ──────────────────────────────────────────────────────────

    def add_dependency(self, input: Mapping[str, Any]) -> dict[str, int]:
        """两条 400 闸 → 播种 → 插入 → 发事件。"""
        parent_id = input.get("parent_id")
        parent_attachment_id = input.get("parent_attachment_id")
        if parent_id is not None and parent_attachment_id is not None:
            raise DependencyRequestRejectedError(MUTUALLY_EXCLUSIVE_MESSAGE)
        child_id = input["child_id"]
        if parent_id is not None and parent_id == child_id:
            raise DependencyRequestRejectedError(_self_reference_message(child_id))
        with self._store.write_transaction():
            # ★ 最小增量：角色定义本应在启动期灌好 11 个 role，本层在插入同一
            # 事务里补（`INSERT OR IGNORE`，幂等）。
            seed_asset_roles(self._store, _now_ms())
            result = insert_dependency(
                self._store,
                {
                    "child_id": child_id,
                    "parent_id": parent_id,
                    "parent_attachment_id": parent_attachment_id,
                    "role": input["role"],
                    "input_index": input.get("input_index"),
                    "operation": input.get("operation"),
                    "metadata": input.get("metadata"),
                },
            )
        # 事件排在**提交之后**：插入已经落地，监听方报错不该把这次写回滚掉
        # （单句 INSERT 自成一笔事务）。
        self._event_bus.emit(
            DEPENDENCIES_CHANGED_EVENT,
            {
                "type": "dependency_changed",
                "child_id": child_id,
                # 事件里 `parent_id` 是**vault 资产键**（渲染端按它做缓存失效）；
                # attachment 味的边则把 `parent_id` 置空，渲染端当"这一子节点的全局失效"。
                "parent_id": parent_id,
                "change": DEPENDENCY_CHANGE_ADDED,
            },
        )
        return result

    def remove_dependency(self, dependency_id: int) -> dict[str, bool]:
        """**先 SELECT 再 DELETE**，幂等。

        行删掉之后就取不到 `child_id/parent_id` 了，所以那一读必须在前；
        只有**真的删掉**才发 `change:"removed"`。
        """
        before = select_dependency_identity(self._store, dependency_id)
        with self._store.write_transaction():
            result = delete_dependency_by_id(self._store, dependency_id)
        if result["deleted"] and before is not None:
            self._event_bus.emit(
                DEPENDENCIES_CHANGED_EVENT,
                {
                    "type": "dependency_changed",
                    "child_id": before["child_id"],
                    "parent_id": before["parent_id"],
                    "change": DEPENDENCY_CHANGE_REMOVED,
                },
            )
        return result


def _now_ms() -> int:
    """当前毫秒时间戳（播种行的 `created_at`）。"""
    return int(time.time() * 1000)


__all__ = [
    "DEPENDENCIES_CHANGED_EVENT",
    "DEPENDENCY_CHANGE_ADDED",
    "DEPENDENCY_CHANGE_REMOVED",
    "MUTUALLY_EXCLUSIVE_MESSAGE",
    "Dependencies",
    "DependencyRequestRejectedError",
]
