r"""D8-B（依赖图 ×5）：`asset_dependencies` 域的 SQL 层契约测试。

**对象**：`asset_dependencies` 域的 SQL 层——五条语句
＋两个递归 CTE ＋ `clamp_depth` ＋ 三个 `to_*Node`。落点＝
`src/canvas/vault_store/dependencies_repo.py`（函数式域模块：**不新增类**，
所以不动 `tests/canvas/test_vault_store_handle_gate.py` 的类枚举）。

**深度夹紧**：`clamp_depth` 把任意输入夹到 `[1, MAX_LINEAGE_DEPTH]`；非数值（含 NaN/Inf/bool）回默认深度。

**存储**：表**已在** `index.sqlite`（`vault_store/migrations/0001_stardust_vault.sql` 建出
含 `parent_attachment_id` 的完整结构）——本层不建表、
不迁移，只写五条语句。

**边方向（语义骨架）**：`child_id` ＝ 产物（下游），`parent_id` ＝ 输入（上游）。
upstream 沿 `child_id=?` → 取 `parent_id` 递归向上；downstream 沿 `parent_id=?` → 取 `child_id` 递归向下；inputs 只有一跳。
"""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any

import pytest

from canvas.vault_store import VaultStore
from canvas.vault_store import dependencies_repo
from canvas.vault_store.dependencies_repo import (
    DEFAULT_LINEAGE_DEPTH,
    MAX_LINEAGE_DEPTH,
    clamp_depth,
    delete_dependency_by_id,
    insert_dependency,
    narrow_status,
    parse_metadata,
    select_downstream,
    select_inputs,
    select_upstream,
    to_downstream_node,
    to_input_node,
    to_upstream_node,
)

_NOW_MS = 1_700_000_000_000


# ---------------------------------------------------------------------------
# 夹具：真 VaultStore（真迁移、真 FK）＋ 最小资产行
# ---------------------------------------------------------------------------


def _open_store(tmp_path: Path) -> VaultStore:
    return VaultStore.open(tmp_path / "ws")


def _enroll_asset(
    store: VaultStore, asset_id: str, path: str, status: str = "active"
) -> None:
    """一行最小合法 assets 行（8 个 NOT NULL 列，建表见 `0001_stardust_vault.sql`）。"""
    store._connection.execute(
        "INSERT INTO assets"
        " (id, path, status, size, mtime_ms, name, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (asset_id, path, status, 0, 1, path.rsplit("/", 1)[-1], 1, 1),
    )


def _insert_edge(
    store: VaultStore,
    *,
    child_id: str,
    parent_id: str | None = None,
    parent_attachment_id: str | None = None,
    role: str = "source",
    input_index: int | None = None,
    operation: str | None = None,
    metadata: str | None = None,
) -> int:
    """直接写一行边（夹具用；`role` 的 FK 目标先播种）。"""
    cursor = store._connection.execute(
        "INSERT INTO asset_dependencies"
        " (child_id, parent_id, parent_attachment_id, role, input_index, operation,"
        "  metadata, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            child_id,
            parent_id,
            parent_attachment_id,
            role,
            input_index,
            operation,
            metadata,
            _NOW_MS,
        ),
    )
    return int(cursor.lastrowid)


def _seed_roles(store: VaultStore, roles: tuple[str, ...] = ("source", "init_image")) -> None:
    for role in roles:
        store._connection.execute(
            "INSERT OR IGNORE INTO asset_role_defs"
            " (role, display_name, description, deprecated, created_at)"
            " VALUES (?, ?, ?, 0, ?)",
            (role, role, "", _NOW_MS),
        )


# ---------------------------------------------------------------------------
# clamp_depth——两层里的**第二层**（服务层直调时看得见）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, DEFAULT_LINEAGE_DEPTH),  # 缺省 ⇒ 默认深度
        (0, 1),  # 下限夹到 1
        (-3, 1),
        (1, 1),
        (3.9, 3),  # 向下取整
        (50, 50),
        (51, 50),  # 上限夹到 MAX_LINEAGE_DEPTH
        ("abc", DEFAULT_LINEAGE_DEPTH),  # 非数值 ⇒ 默认深度
        (float("nan"), DEFAULT_LINEAGE_DEPTH),
        (float("inf"), DEFAULT_LINEAGE_DEPTH),
        (True, DEFAULT_LINEAGE_DEPTH),  # bool 不当数值
    ],
)
def test_clamp_depth逐格(raw: Any, expected: int) -> None:
    assert clamp_depth(raw) == expected


# ---------------------------------------------------------------------------
# select_upstream / select_downstream
# ---------------------------------------------------------------------------


def test_select_upstream_链上两跳带父行三格(tmp_path: Path) -> None:
    store = _open_store(tmp_path)
    try:
        with store.write_transaction():
            _seed_roles(store)
            _enroll_asset(store, "A", "out/a.png")
            _enroll_asset(store, "B", "src/b.png")
            _enroll_asset(store, "C", "src/c.png", status="missing")
            # A 吃了 B；B 吃了 C（C 是 B 的 init_image）
            _insert_edge(store, child_id="A", parent_id="B", role="source", input_index=0)
            _insert_edge(store, child_id="B", parent_id="C", role="init_image", input_index=1)
        rows = select_upstream(store, "A", None)
        assert [row["id"] for row in rows] == [1, 2]
        first, second = rows
        assert first["depth"] == 1
        assert first["child_id"] == "A" and first["parent_id"] == "B"
        assert first["role"] == "source"
        assert first["parent_path"] == "src/b.png"
        assert first["parent_name"] == "b.png"
        assert first["parent_status"] == "active"
        assert second["depth"] == 2
        assert second["parent_id"] == "C"
        assert second["parent_status"] == "missing"
    finally:
        store.close()


def test_select_upstream_depth封顶与排序(tmp_path: Path) -> None:
    store = _open_store(tmp_path)
    try:
        with store.write_transaction():
            _seed_roles(store)
            for asset_id in ("A", "B", "C", "D"):
                _enroll_asset(store, asset_id, f"src/{asset_id}.png")
            _insert_edge(store, child_id="A", parent_id="B", role="source", input_index=0)
            # 同一 depth 上再挂两条：input_index NULL（排最后）与 id 序
            _insert_edge(store, child_id="A", parent_id="C", role="init_image", input_index=None)
            _insert_edge(store, child_id="A", parent_id="D", role="init_image", input_index=7)
            _insert_edge(store, child_id="B", parent_id="C", role="source", input_index=0)
        rows = select_upstream(store, "A", None)
        # u.hop ASC（输出为 depth）→ u.input_index ASC NULLS LAST → u.dependency_id ASC
        assert [(row["depth"], row["input_index"]) for row in rows] == [
            (1, 0),
            (1, 7),
            (1, None),
            (2, 0),
        ]
        # depth=1 ⇒ 只留锚那一跳（递归项 `u.hop < ?`）：锚上三条边都是 depth 1
        assert [row["depth"] for row in select_upstream(store, "A", 1)] == [1, 1, 1]
    finally:
        store.close()


def test_select_upstream_attachment边被回但不再往上爬(tmp_path: Path) -> None:
    """attachment 味的边（`parent_id IS NULL` ＋ `parent_attachment_id` 有值）：
    它自己是一条边（**回**，`parent_id` 是 null），但链到它为止
    （递归项的守卫——拿 `u.parent_id` 去 join，NULL 永不匹配）。"""
    store = _open_store(tmp_path)
    try:
        with store.write_transaction():
            _seed_roles(store)
            _enroll_asset(store, "A", "out/a.png")
            _enroll_asset(store, "B", "src/b.png")
            _insert_edge(store, child_id="A", parent_id="B", role="source", input_index=0)
            _insert_edge(
                store, child_id="B", parent_attachment_id="att-1", role="source", input_index=0
            )
        rows = select_upstream(store, "A", None)
        assert [(row["depth"], row["parent_id"]) for row in rows] == [(1, "B"), (2, None)]
        assert rows[1]["parent_attachment_id"] == "att-1"
        # 父行三格对 attachment 边是 LEFT JOIN 的空
        assert rows[1]["parent_path"] is None and rows[1]["parent_status"] is None
    finally:
        store.close()


def test_select_downstream_对应(tmp_path: Path) -> None:
    store = _open_store(tmp_path)
    try:
        with store.write_transaction():
            _seed_roles(store)
            for asset_id in ("A", "B", "C"):
                _enroll_asset(store, asset_id, f"src/{asset_id}.png")
            _insert_edge(store, child_id="B", parent_id="A", role="source", input_index=0)
            _insert_edge(store, child_id="C", parent_id="B", role="source", input_index=0)
        rows = select_downstream(store, "A", None)
        assert [(row["depth"], row["child_id"]) for row in rows] == [(1, "B"), (2, "C")]
        assert rows[0]["child_path"] == "src/B.png"
        assert rows[0]["child_name"] == "B.png"
        # child 侧三格不带 parent 侧那三个键名
        assert "parent_path" not in rows[0]
    finally:
        store.close()


def test_两个CTE的不对称守卫沿用不修(tmp_path: Path) -> None:
    """★ 怪格：upstream 的递归项多一句 `u.parent_id IS NOT NULL`，
    downstream **没有**。行为上等价（NULL 永不等于 child_id），
    但**保持不对称**——别顺手"修好"任何一边。"""
    upstream_sql = dependencies_repo.SELECT_UPSTREAM_SQL
    downstream_sql = dependencies_repo.SELECT_DOWNSTREAM_SQL
    assert "u.parent_id IS NOT NULL" in upstream_sql
    assert "ds.parent_id IS NOT NULL" not in downstream_sql
    assert "IS NOT NULL" not in downstream_sql


# ---------------------------------------------------------------------------
# select_inputs——单跳、role=source 优先
# ---------------------------------------------------------------------------


def test_select_inputs单跳排序(tmp_path: Path) -> None:
    store = _open_store(tmp_path)
    try:
        with store.write_transaction():
            _seed_roles(store)
            for asset_id in ("A", "B", "C", "D"):
                _enroll_asset(store, asset_id, f"src/{asset_id}.png")
            _insert_edge(store, child_id="A", parent_id="B", role="init_image", input_index=0)
            _insert_edge(store, child_id="A", parent_id="C", role="source", input_index=5)
            _insert_edge(store, child_id="A", parent_id="D", role="init_image", input_index=None)
            # 孙辈边（B 吃 C）不该出现：inputs 只有一跳
            _insert_edge(store, child_id="B", parent_id="C", role="source", input_index=0)
        rows = select_inputs(store, "A")
        # (role='source') DESC → input_index ASC NULLS LAST → id ASC
        assert [(row["parent_id"], row["role"], row["input_index"]) for row in rows] == [
            ("C", "source", 5),
            ("B", "init_image", 0),
            ("D", "init_image", None),
        ]
        assert all("depth" not in row for row in rows)
        assert all("created_at" in row for row in rows)
    finally:
        store.close()


# ---------------------------------------------------------------------------
# insert_dependency / delete_dependency_by_id
# ---------------------------------------------------------------------------


def test_insert_dependency的Null语义与返回值(tmp_path: Path) -> None:
    store = _open_store(tmp_path)
    try:
        with store.write_transaction():
            _seed_roles(store)
            _enroll_asset(store, "A", "a.png")
            _enroll_asset(store, "B", "b.png")
            # metadata 空对象 ⇒ 写 NULL；input_index 缺省 ⇒ NULL
            result = insert_dependency(
                store,
                {
                    "child_id": "A",
                    "parent_id": "B",
                    "parent_attachment_id": None,
                    "role": "source",
                    "input_index": None,
                    "operation": None,
                    "metadata": {},
                    "now": _NOW_MS,
                },
            )
        assert result == {"id": 1}
        row = store._connection.execute(
            "SELECT metadata, input_index, operation, created_at, parent_attachment_id"
            " FROM asset_dependencies WHERE id = 1"
        ).fetchone()
        assert row == (None, None, None, _NOW_MS, None)
        # 非空 metadata ⇒ JSON 文本
        with store.write_transaction():
            insert_dependency(
                store,
                {
                    "child_id": "A",
                    "parent_id": "B",
                    "role": "source",
                    "input_index": 3,
                    "metadata": {"weight": 0.5},
                    "now": _NOW_MS,
                },
            )
        assert store._connection.execute(
            "SELECT metadata FROM asset_dependencies WHERE id = 2"
        ).fetchone()[0] == '{"weight": 0.5}'
    finally:
        store.close()


def test_delete_dependency_by_id幂等(tmp_path: Path) -> None:
    store = _open_store(tmp_path)
    try:
        with store.write_transaction():
            _seed_roles(store)
            _enroll_asset(store, "A", "a.png")
            _enroll_asset(store, "B", "b.png")
            edge_id = _insert_edge(store, child_id="A", parent_id="B", input_index=0)
        with store.write_transaction():
            assert delete_dependency_by_id(store, edge_id) == {"deleted": True}
        with store.write_transaction():
            # 行不在 ⇒ deleted False（让调用方不必打 404 官司）
            assert delete_dependency_by_id(store, edge_id) == {"deleted": False}
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 三个 to_*Node
# ---------------------------------------------------------------------------


def _upstream_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": 1,
        "parent_id": "B",
        "parent_attachment_id": None,
        "child_id": "A",
        "role": "source",
        "input_index": None,
        "operation": None,
        "metadata": None,
        "depth": 1,
        "parent_path": "src/b.png",
        "parent_name": "b.png",
        "parent_status": "active",
    }
    row.update(overrides)
    return row


def test_to_upstream_node可选三格空则键缺席() -> None:
    node = to_upstream_node(_upstream_row(), {})
    assert "input_index" not in node and "operation" not in node and "metadata" not in node
    assert node["parent_status"] == "active"
    assert node["parent_attachment_id"] is None

    node = to_upstream_node(
        _upstream_row(
            input_index=4,
            operation="upscale",
            metadata='{"weight": 0.25}',
            parent_status="weird",
        ),
        {},
    )
    assert node["input_index"] == 4
    assert node["operation"] == "upscale"
    assert node["metadata"] == {"weight": 0.25}
    assert node["parent_status"] is None  # narrow_status 收窄


def test_to_downstream_node走child三格() -> None:
    row = _upstream_row()
    row.pop("parent_path"), row.pop("parent_name"), row.pop("parent_status")
    row.update({"child_path": "out/a.png", "child_name": "a.png", "child_status": "missing"})
    node = to_downstream_node(row, {})
    assert node["child_path"] == "out/a.png"
    assert node["child_status"] == "missing"
    assert "parent_path" not in node


def test_to_input_node多created_at不带depth() -> None:
    row = _upstream_row()
    row.pop("depth")
    row["created_at"] = _NOW_MS
    node = to_input_node(row, {})
    assert node["created_at"] == _NOW_MS
    assert "depth" not in node


def test_富化四格只在附件在册时出现() -> None:
    briefs = {
        "att-1": {
            "filename": "hero.png",
            "entityId": "ent-1",
            "entityName": "主角",
            "entityType": "character",
        }
    }
    node = to_upstream_node(_upstream_row(parent_attachment_id="att-1"), briefs)
    assert node["parent_attachment_filename"] == "hero.png"
    assert node["parent_attachment_entity_id"] == "ent-1"
    assert node["parent_attachment_entity_name"] == "主角"
    assert node["parent_attachment_entity_type"] == "character"
    # 附件不在册（被删 / 属主软删 / asset-center 缺席）⇒ 四格整体缺席
    node = to_upstream_node(_upstream_row(parent_attachment_id="att-2"), briefs)
    assert not any(key.startswith("parent_attachment_") and key != "parent_attachment_id" for key in node)


def test_parse_metadata解析失败或非对象回None() -> None:
    assert parse_metadata(None) is None
    assert parse_metadata("") is None
    assert parse_metadata("{not json") is None
    assert parse_metadata("[]") is None  # 数组拒
    assert parse_metadata("5") is None
    assert parse_metadata('{"a": 1}') == {"a": 1}


def test_narrow_status三格() -> None:
    assert narrow_status(None) is None
    assert narrow_status("active") == "active"
    assert narrow_status("missing") == "missing"
    assert narrow_status("archived") is None


def test_模块不新增类(tmp_path: Path) -> None:
    """本模块是**函数式**域模块：`test_vault_store_handle_gate.py` 的类枚举
    （恰好三个域子仓库）因此一个字都不用动。"""
    classes = [
        name
        for name, value in inspect.getmembers(dependencies_repo, inspect.isclass)
        if value.__module__ == dependencies_repo.__name__
    ]
    assert classes == []
