r"""D8-B（依赖图 ×5）：服务层（`src/canvas/dependencies_service.py`）契约测试。

**对象**：`src/canvas/dependencies_service.py` 的 `Dependencies`——五个方法 ＋
`prefetch_attachment_briefs`。

**本层独有的两格（路由测不到）**：

1. **`depth` 的 `clamp_depth`**（`src/canvas/vault_store/dependencies_repo.py`）：DTO 先跑 ⇒ REST 上
   `?depth=0` 是 400；只有**直接调服务层**才看得见"缺省 5 / 夹取 [1,50] / floor"。
2. **两条服务层 400 前置闸**：互斥 / 自引用——它们是**抛**，
   不折成 4xx 映射（异常只带提示句、不带错误码，由路由层翻 400 信封）。

**角色播种**（`src/canvas/vault_store/dependencies_repo.py` 的 `seed_asset_roles`）：
启动期本应把 11 个 role 灌进 `asset_role_defs`；本侧没有启动钩子，本包按**最小增量**
在插入那一跳补种子（否则 9 个 role 的第一行就撞 FK）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from canvas.dependencies_service import (
    Dependencies,
    DependencyRequestRejectedError,
)
from canvas.event_bus import NullEventBus
from canvas.vault_store import VaultStore

_NOW_MS = 1_700_000_000_000


class _RecordingBus:
    def __init__(self) -> None:
        self.events: list[tuple[str, Any]] = []

    def emit(self, event: str, payload: Any) -> None:
        self.events.append((event, payload))


class _FakeAssetCenter:
    """`AssetCenter` 那两个反查口的替身（只测富化判据，不建真库）。"""

    def __init__(
        self,
        attachments: dict[str, dict[str, Any]] | None = None,
        entities: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        self._attachments = attachments or {}
        self._entities = entities or {}

    def get_attachment_by_id(self, attachment_id: str) -> dict[str, Any] | None:
        return self._attachments.get(attachment_id)

    def find_entity_by_id(self, entity_id: str) -> dict[str, Any] | None:
        return self._entities.get(entity_id)


def _open_store(tmp_path: Path) -> VaultStore:
    return VaultStore.open(tmp_path / "ws")


def _enroll(store: VaultStore, asset_id: str, path: str | None = None) -> None:
    store._connection.execute(
        "INSERT INTO assets"
        " (id, path, status, size, mtime_ms, name, created_at, updated_at)"
        " VALUES (?, ?, 'active', 0, 1, ?, 1, 1)",
        (asset_id, path or f"{asset_id}.png", f"{asset_id}.png"),
    )


def _seed_roles(store: VaultStore, roles: tuple[str, ...] = ("source",)) -> None:
    for role in roles:
        store._connection.execute(
            "INSERT OR IGNORE INTO asset_role_defs"
            " (role, display_name, description, deprecated, created_at)"
            " VALUES (?, ?, ?, 0, ?)",
            (role, role, "", _NOW_MS),
        )


def _edge(
    store: VaultStore,
    *,
    child_id: str,
    parent_id: str | None = None,
    parent_attachment_id: str | None = None,
    role: str = "source",
    input_index: int | None = None,
) -> int:
    cursor = store._connection.execute(
        "INSERT INTO asset_dependencies"
        " (child_id, parent_id, parent_attachment_id, role, input_index, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (child_id, parent_id, parent_attachment_id, role, input_index, _NOW_MS),
    )
    return int(cursor.lastrowid)


# ---------------------------------------------------------------------------
# 五条的返回形状
# ---------------------------------------------------------------------------


def test_upstream_depth在服务层被夹取(tmp_path: Path) -> None:
    store = _open_store(tmp_path)
    try:
        with store.write_transaction():
            _seed_roles(store)
            _enroll(store, "A"), _enroll(store, "B")
            _edge(store, child_id="A", parent_id="B", input_index=0)
        service = Dependencies(store)
        payload = service.get_upstream("A", None)
        assert payload["asset_id"] == "A"
        assert payload["depth"] == 5  # DEFAULT_LINEAGE_DEPTH
        assert [node["parent_id"] for node in payload["nodes"]] == ["B"]
        # 直调服务层：0 ⇒ 夹到 1（DTO 那一层在 REST 上先拦掉，这一格只在直调时可见）
        assert service.get_upstream("A", 0)["depth"] == 1
        assert service.get_upstream("A", 999)["depth"] == 50
        assert service.get_upstream("A", 2.9)["depth"] == 2
    finally:
        store.close()


def test_downstream与inputs形状(tmp_path: Path) -> None:
    store = _open_store(tmp_path)
    try:
        with store.write_transaction():
            _seed_roles(store)
            for asset_id in ("A", "B", "C"):
                _enroll(store, asset_id)
            _edge(store, child_id="B", parent_id="A", input_index=0)
            _edge(store, child_id="C", parent_id="B", input_index=0)
        service = Dependencies(store)
        downstream = service.get_downstream("A", None)
        assert downstream["depth"] == 5
        assert [node["child_id"] for node in downstream["nodes"]] == ["B", "C"]
        inputs = service.get_inputs("B")
        assert inputs == {
            "asset_id": "B",
            "inputs": [
                {
                    "id": 1,
                    "parent_id": "A",
                    "parent_attachment_id": None,
                    "child_id": "B",
                    "role": "source",
                    "input_index": 0,
                    "created_at": _NOW_MS,
                    "parent_path": "A.png",
                    "parent_name": "A.png",
                    "parent_status": "active",
                }
            ],
        }
    finally:
        store.close()


# ---------------------------------------------------------------------------
# prefetch_attachment_briefs：富化判据
# ---------------------------------------------------------------------------


def _attachment(attachment_id: str = "att-1", entity_id: str = "ent-1") -> dict[str, Any]:
    return {
        "id": attachment_id,
        "entityId": entity_id,
        "kind": "image",
        "blobPath": f"attachments/{attachment_id}.png",
        "originalFilename": "hero.png",
        "byteSize": 1,
        "ord": 0,
        "meta": {},
    }


def test_富化四格_三态(tmp_path: Path) -> None:
    """在册且属主未软删 ⇒ 四格；附件查不到 ⇒ 无；属主软删 ⇒ 无。"""
    store = _open_store(tmp_path)
    try:
        with store.write_transaction():
            _seed_roles(store)
            _enroll(store, "A")
        rows = [
            {"parent_attachment_id": "att-1"},
            {"parent_attachment_id": "att-2"},
            {"parent_attachment_id": "att-3"},
            {"parent_attachment_id": None},
        ]
        asset_center = _FakeAssetCenter(
            attachments={
                "att-1": _attachment("att-1", "ent-1"),
                "att-2": None,  # 附件不在册
                "att-3": _attachment("att-3", "ent-gone"),
            },
            entities={
                "ent-1": {"id": "ent-1", "name": "主角", "type": "character", "deletedAt": None},
                "ent-gone": {"id": "ent-gone", "name": "旧", "type": "scene", "deletedAt": 123},
            },
        )
        service = Dependencies(store, asset_center=asset_center)
        briefs = service.prefetch_attachment_briefs(rows)
        assert briefs == {
            "att-1": {
                "filename": "hero.png",
                "entityId": "ent-1",
                "entityName": "主角",
                "entityType": "character",
            }
        }
    finally:
        store.close()


def test_asset_center缺席时富化整体跳过(tmp_path: Path) -> None:
    store = _open_store(tmp_path)
    try:
        with store.write_transaction():
            _seed_roles(store)
            _enroll(store, "A")
        service = Dependencies(store)  # asset_center=None：富化整体跳过
        assert service.prefetch_attachment_briefs([{"parent_attachment_id": "att-1"}]) == {}
        # 没有 attachment 边 ⇒ 连 asset-center 都不用问
        assert service.prefetch_attachment_briefs([{"parent_attachment_id": None}]) == {}
    finally:
        store.close()


def test_富化端到端挂在节点上(tmp_path: Path) -> None:
    store = _open_store(tmp_path)
    try:
        with store.write_transaction():
            _seed_roles(store)
            _enroll(store, "A")
            _edge(store, child_id="A", parent_attachment_id="att-1", input_index=0)
        asset_center = _FakeAssetCenter(
            attachments={"att-1": _attachment()},
            entities={"ent-1": {"id": "ent-1", "name": "主角", "type": "character", "deletedAt": None}},
        )
        service = Dependencies(store, asset_center=asset_center)
        node = service.get_inputs("A")["inputs"][0]
        assert node["parent_attachment_filename"] == "hero.png"
        assert node["parent_attachment_entity_name"] == "主角"
    finally:
        store.close()


# ---------------------------------------------------------------------------
# add_dependency：两条 400 前置闸
# ---------------------------------------------------------------------------


def test_互斥闸逐字(tmp_path: Path) -> None:
    store = _open_store(tmp_path)
    try:
        with store.write_transaction():
            _seed_roles(store)
            _enroll(store, "A"), _enroll(store, "B")
        service = Dependencies(store)
        with pytest.raises(DependencyRequestRejectedError) as caught:
            service.add_dependency(
                {
                    "child_id": "A",
                    "parent_id": "B",
                    "parent_attachment_id": "att-1",
                    "role": "source",
                }
            )
        assert str(caught.value) == (
            "dependency conflict: parent_id and parent_attachment_id are mutually exclusive"
        )
    finally:
        store.close()


def test_自引用闸逐字(tmp_path: Path) -> None:
    store = _open_store(tmp_path)
    try:
        with store.write_transaction():
            _seed_roles(store)
            _enroll(store, "A")
        service = Dependencies(store)
        with pytest.raises(DependencyRequestRejectedError) as caught:
            service.add_dependency({"child_id": "A", "parent_id": "A", "role": "source"})
        assert str(caught.value) == (
            "dependency self-reference rejected: child_id and parent_id are both A"
        )
        # 闸在写之前：一行都不许落
        assert store._connection.execute(
            "SELECT COUNT(*) FROM asset_dependencies"
        ).fetchone()[0] == 0
    finally:
        store.close()


def test_add_dependency播种全11角色后能插入reference边(tmp_path: Path) -> None:
    """★ 最小增量的理由：空库上插 `reference` 边会撞 `asset_role_defs` FK
    （`add_dependency` 在插入同一事务里补种子，保证 11 行都在）。"""
    store = _open_store(tmp_path)
    try:
        with store.write_transaction():
            _enroll(store, "A"), _enroll(store, "B")
        service = Dependencies(store)
        result = service.add_dependency(
            {
                "child_id": "A",
                "parent_id": "B",
                "role": "reference",
                "input_index": 0,
                "operation": "remix",
                "metadata": {"weight": 1},
            }
        )
        assert result == {"id": 1}
        roles = {
            row[0]
            for row in store._connection.execute("SELECT role FROM asset_role_defs")
        }
        assert len(roles) == 11  # 全 11 个角色定义
        assert "reference" in roles
    finally:
        store.close()


def test_成功副作用_dependencies_changed_event(tmp_path: Path) -> None:
    store = _open_store(tmp_path)
    try:
        with store.write_transaction():
            _seed_roles(store)
            _enroll(store, "A"), _enroll(store, "B")
        bus = _RecordingBus()
        service = Dependencies(store, event_bus=bus)
        edge_id = service.add_dependency(
            {"child_id": "A", "parent_id": "B", "role": "source", "input_index": 0}
        )["id"]
        assert bus.events == [
            (
                "dependencies:changed",
                {
                    "type": "dependency_changed",
                    "child_id": "A",
                    "parent_id": "B",
                    "change": "added",
                },
            )
        ]
        assert service.remove_dependency(edge_id) == {"deleted": True}
        assert bus.events[-1] == (
            "dependencies:changed",
            {
                "type": "dependency_changed",
                "child_id": "A",
                "parent_id": "B",
                "change": "removed",
            },
        )
        # 幂等那一跳**不发**事件（避免 cache-invalidation storm）
        assert service.remove_dependency(edge_id) == {"deleted": False}
        assert len(bus.events) == 2
    finally:
        store.close()


def test_缺省总线是空实现(tmp_path: Path) -> None:
    store = _open_store(tmp_path)
    try:
        with store.write_transaction():
            _seed_roles(store)
            _enroll(store, "A"), _enroll(store, "B")
        service = Dependencies(store)
        assert isinstance(service._event_bus, NullEventBus)
        assert service.add_dependency({"child_id": "A", "parent_id": "B", "role": "source"})
    finally:
        store.close()


def test_remove_dependency缺行不发事件(tmp_path: Path) -> None:
    store = _open_store(tmp_path)
    try:
        bus = _RecordingBus()
        service = Dependencies(store, event_bus=bus)
        assert service.remove_dependency(999) == {"deleted": False}
        assert bus.events == []
    finally:
        store.close()
