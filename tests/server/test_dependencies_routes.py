r"""D8-B：依赖图五条路由的出网契约测试。

**被测对象**：`server.routers.dependencies`，路由前缀 `api/dependencies`，
五条路由的请求与响应如下表。

| 路由 | 成功 | 响应体 |
|---|---|---|
| `GET /api/dependencies/:assetId/upstream` | 200 | `{asset_id, depth, nodes}` |
| `GET /api/dependencies/:assetId/downstream` | 200 | 同形 |
| `GET /api/dependencies/:assetId/inputs` | 200 | `{asset_id, inputs}` |
| `POST /api/dependencies` | **201** | `{id}` |
| `DELETE /api/dependencies/:id` | **200** | `{ok, deleted}` |

**应用自建**：本文件自行 `include_router`，只覆盖路由行为；接线断言由接线用例负责。

**DTO 边界**：`?depth=0`/`?depth=abc` **是 400**（`LineageQueryDto` 先跑）——
`clampDepth` 到不了；`?foo=1` 被 `forbidNonWhitelisted` 拒；`inputs` 那条
**没有 query DTO** ⇒ 未知 query **放行**（该不对称是有意保留的行为）。

**DTO 校验**：复用 `canvas.asset_center.dto_validation`（产品 DTO 校验入口）；
`Max` 校验器补齐 `input_index` 的上限校验。消息次序＝`MESSAGE_CONTRACTS` 的
校验项次序（该表的字段序与校验项序即对外消息契约）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from canvas.vault_store import VaultStore
from server.routers import dependencies as dependencies_routes
from server.routers.dependencies import router as dependencies_router

_NOW_MS = 1_700_000_000_000


class _CanvasServiceStub:
    """`request.app.state.canvas_service` 的最小形状（本路由只取 `vault_store`）。"""

    def __init__(self, store: VaultStore, workspace_dir: Path) -> None:
        self.vault_store = store
        self.workspace_dir = str(workspace_dir)


class _FakeAssetCenter:
    def __init__(self) -> None:
        self.attachments: dict[str, dict[str, Any]] = {}
        self.entities: dict[str, dict[str, Any]] = {}

    def get_attachment_by_id(self, attachment_id: str) -> dict[str, Any] | None:
        return self.attachments.get(attachment_id)

    def find_entity_by_id(self, entity_id: str) -> dict[str, Any] | None:
        return self.entities.get(entity_id)


def _seed_assets(store: VaultStore, asset_ids: tuple[str, ...]) -> None:
    with store.write_transaction():
        for asset_id in asset_ids:
            store._connection.execute(
                "INSERT INTO assets"
                " (id, path, status, size, mtime_ms, name, created_at, updated_at)"
                " VALUES (?, ?, 'active', 0, 1, ?, 1, 1)",
                (asset_id, f"{asset_id}.png", f"{asset_id}.png"),
            )


def _client(tmp_path: Path) -> tuple[TestClient, VaultStore]:
    store = VaultStore.open(tmp_path / "ws")
    app = FastAPI()
    app.state.canvas_service = _CanvasServiceStub(store, tmp_path / "ws")
    app.state.asset_center_service = _FakeAssetCenter()  # 提前挂，绕开懒建真服务
    app.include_router(dependencies_router)
    return TestClient(app), store


def _post_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"child_id": "A", "parent_id": "B", "role": "source"}
    body.update(overrides)
    return body


# ---------------------------------------------------------------------------
# POST /api/dependencies
# ---------------------------------------------------------------------------


def test_post成功201回id(tmp_path: Path) -> None:
    client, store = _client(tmp_path)
    try:
        _seed_assets(store, ("A", "B"))
        response = client.post("/api/dependencies", json=_post_body(input_index=0))
        assert response.status_code == 201
        assert response.json() == {"id": 1}
        row = store._connection.execute(
            "SELECT child_id, parent_id, role, input_index FROM asset_dependencies WHERE id = 1"
        ).fetchone()
        assert row == ("A", "B", "source", 0)
    finally:
        store.close()


def test_post重复边409逐字(tmp_path: Path) -> None:
    client, store = _client(tmp_path)
    try:
        _seed_assets(store, ("A", "B"))
        assert client.post("/api/dependencies", json=_post_body(input_index=0)).status_code == 201
        response = client.post("/api/dependencies", json=_post_body(input_index=0))
        assert response.status_code == 409
        assert response.json() == {
            "code": "DEPENDENCY_EDGE_EXISTS",
            "message": "this dependency edge already exists",
        }
    finally:
        store.close()


def test_post父资产不存在400逐字(tmp_path: Path) -> None:
    client, store = _client(tmp_path)
    try:
        _seed_assets(store, ("A",))
        response = client.post("/api/dependencies", json=_post_body(parent_id="ghost"))
        assert response.status_code == 400
        assert response.json() == {
            "code": "INVALID_REQUEST",
            "message": "referenced asset does not exist",
        }
    finally:
        store.close()


def test_post自引用400逐字_服务层闸(tmp_path: Path) -> None:
    client, store = _client(tmp_path)
    try:
        _seed_assets(store, ("A",))
        response = client.post("/api/dependencies", json=_post_body(parent_id="A"))
        assert response.status_code == 400
        assert response.json() == {
            "code": "INVALID_REQUEST",
            "message": "dependency self-reference rejected: child_id and parent_id are both A",
        }
        assert store._connection.execute(
            "SELECT COUNT(*) FROM asset_dependencies"
        ).fetchone()[0] == 0
    finally:
        store.close()


def test_post_role不在枚举400(tmp_path: Path) -> None:
    client, store = _client(tmp_path)
    try:
        _seed_assets(store, ("A", "B"))
        response = client.post("/api/dependencies", json=_post_body(role="nope"))
        assert response.status_code == 400
        assert response.json()["code"] == "INVALID_REQUEST"
        assert response.json()["message"] == (
            "role must be one of the following values: source, init_image, style, subject, "
            "mask, pose, depth, audio_track, subtitle, frame, reference"
        )
    finally:
        store.close()


def test_post_未知键400_whitelist先说话(tmp_path: Path) -> None:
    client, store = _client(tmp_path)
    try:
        _seed_assets(store, ("A", "B"))
        response = client.post("/api/dependencies", json=_post_body(foo=1))
        assert response.status_code == 400
        assert response.json() == {
            "code": "INVALID_REQUEST",
            "message": "property foo should not exist",
        }
    finally:
        store.close()


def test_post_parent_attachment_id进不来(tmp_path: Path) -> None:
    """`parent_attachment_id` 不在 DTO 的六个字段内，加上 `forbidNonWhitelisted`
    ⇒ **传它就 400**。REST 无法创建 attachment 边。"""
    client, store = _client(tmp_path)
    try:
        _seed_assets(store, ("A", "B"))
        response = client.post(
            "/api/dependencies",
            json={"child_id": "A", "role": "source", "parent_attachment_id": "att-1"},
        )
        assert response.status_code == 400
        assert response.json() == {
            "code": "INVALID_REQUEST",
            "message": "property parent_attachment_id should not exist",
        }
    finally:
        store.close()


def test_post_metadata数组被拒(tmp_path: Path) -> None:
    client, store = _client(tmp_path)
    try:
        _seed_assets(store, ("A", "B"))
        response = client.post("/api/dependencies", json=_post_body(metadata=[]))
        assert response.status_code == 400
        assert response.json()["message"] == "metadata must be an object"
    finally:
        store.close()


def test_post_空体400_child_id非空(tmp_path: Path) -> None:
    client, store = _client(tmp_path)
    try:
        response = client.post("/api/dependencies", json={})
        assert response.status_code == 400
        # 注册序＝装饰器数组反序：IsNotEmpty 先于 IsString（dto.py 的注册序说明）
        assert response.json()["message"] == "child_id should not be empty"
    finally:
        store.close()


def test_post_input_index超上限400(tmp_path: Path) -> None:
    client, store = _client(tmp_path)
    try:
        _seed_assets(store, ("A", "B"))
        response = client.post("/api/dependencies", json=_post_body(input_index=1_000_001))
        assert response.status_code == 400
        assert response.json()["message"] == (
            "input_index must not be greater than 1000000"
        )
    finally:
        store.close()


def test_post_坏JSON400(tmp_path: Path) -> None:
    client, store = _client(tmp_path)
    try:
        response = client.post(
            "/api/dependencies",
            content=b"{not json",
            headers={"content-type": "application/json"},
        )
        assert response.status_code == 400
        assert response.json() == {"code": "INVALID_JSON"}
    finally:
        store.close()


# ---------------------------------------------------------------------------
# GET upstream / downstream —— DTO 先跑
# ---------------------------------------------------------------------------


def test_get_upstream200形状与depth透传(tmp_path: Path) -> None:
    client, store = _client(tmp_path)
    try:
        _seed_assets(store, ("A", "B", "C"))
        assert client.post("/api/dependencies", json=_post_body(input_index=0)).status_code == 201
        assert (
            client.post(
                "/api/dependencies", json={"child_id": "B", "parent_id": "C", "role": "source"}
            ).status_code
            == 201
        )
        response = client.get("/api/dependencies/A/upstream", params={"depth": "2"})
        assert response.status_code == 200
        payload = response.json()
        assert payload["asset_id"] == "A"
        assert payload["depth"] == 2
        assert [node["parent_id"] for node in payload["nodes"]] == ["B", "C"]
    finally:
        store.close()


def test_get_downstream200(tmp_path: Path) -> None:
    client, store = _client(tmp_path)
    try:
        _seed_assets(store, ("A", "B"))
        # 边：child=A（产物）、parent=B（输入）⇒ B 的下游是 A
        assert client.post("/api/dependencies", json=_post_body()).status_code == 201
        response = client.get("/api/dependencies/B/downstream")
        assert response.status_code == 200
        assert response.json()["depth"] == 5
        assert [node["child_id"] for node in response.json()["nodes"]] == ["A"]
    finally:
        store.close()


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("0", "depth must not be less than 1"),
        ("-1", "depth must not be less than 1"),
        ("51", "depth must not be greater than 50"),
        ("1.5", "depth must be an integer number"),
        # NaN：Max/Min/IsInt 三条全败，首条按注册序（装饰器数组反序）= Max
        ("abc", "depth must not be greater than 50"),
    ],
)
def test_get_depth_DTO先跑_逐格400(tmp_path: Path, raw: str, message: str) -> None:
    client, store = _client(tmp_path)
    try:
        response = client.get("/api/dependencies/A/upstream", params={"depth": raw})
        assert response.status_code == 400
        assert response.json() == {"code": "INVALID_REQUEST", "message": message}
    finally:
        store.close()


def test_get_未知query400(tmp_path: Path) -> None:
    client, store = _client(tmp_path)
    try:
        response = client.get("/api/dependencies/A/upstream", params={"foo": "1"})
        assert response.status_code == 400
        assert response.json() == {
            "code": "INVALID_REQUEST",
            "message": "property foo should not exist",
        }
    finally:
        store.close()


def test_get_inputs没有queryDTO_未知query放行(tmp_path: Path) -> None:
    """`inputs` 路由只有路径参数、没有 query DTO ⇒ 全局管道整段跳过
    （`toValidate` 回 false）⇒ `?foo=1` **放行**。该不对称属既定行为。"""
    client, store = _client(tmp_path)
    try:
        _seed_assets(store, ("A", "B"))
        assert client.post("/api/dependencies", json=_post_body()).status_code == 201
        response = client.get("/api/dependencies/A/inputs", params={"foo": "1"})
        assert response.status_code == 200
        assert response.json()["asset_id"] == "A"
        assert len(response.json()["inputs"]) == 1
    finally:
        store.close()


def test_assetId守卫逐字_沿用不可达格() -> None:
    """路径段由路由保证非空 ⇒ REST 上到不了该分支；此处直接测守卫本体。"""
    rejected = dependencies_routes._asset_id_required_response("")
    assert rejected is not None
    assert rejected.status_code == 400
    assert rejected.body == '{"code":"INVALID_REQUEST","message":"缺少 assetId 路径参数"}'.encode("utf-8")
    assert dependencies_routes._asset_id_required_response("A") is None


# ---------------------------------------------------------------------------
# DELETE /api/dependencies/:id —— ParseIntPipe ＋ 幂等
# ---------------------------------------------------------------------------


def test_delete非整数400逐字(tmp_path: Path) -> None:
    client, store = _client(tmp_path)
    try:
        response = client.delete("/api/dependencies/abc")
        assert response.status_code == 400
        assert response.json() == {
            "code": "INVALID_REQUEST",
            "message": "校验失败（应为数字字符串）",
        }
    finally:
        store.close()


def test_delete幂等200(tmp_path: Path) -> None:
    client, store = _client(tmp_path)
    try:
        _seed_assets(store, ("A", "B"))
        edge_id = client.post("/api/dependencies", json=_post_body()).json()["id"]
        first = client.delete(f"/api/dependencies/{edge_id}")
        assert first.status_code == 200
        assert first.json() == {"ok": True, "deleted": True}
        second = client.delete(f"/api/dependencies/{edge_id}")
        assert second.status_code == 200
        assert second.json() == {"ok": True, "deleted": False}
    finally:
        store.close()


def test_delete的行是边id不是资产id(tmp_path: Path) -> None:
    """`:id` 是 `asset_dependencies.id`（服务层 `WHERE id = ?`），不是资产 id：
    用边表里不存在的编号去删 ⇒ 幂等 200 且**一行不动**。"""
    client, store = _client(tmp_path)
    try:
        _seed_assets(store, ("A", "B"))
        assert client.post("/api/dependencies", json=_post_body()).status_code == 201
        assert client.delete("/api/dependencies/999").json() == {"ok": True, "deleted": False}
        assert store._connection.execute(
            "SELECT COUNT(*) FROM asset_dependencies"
        ).fetchone()[0] == 1
    finally:
        store.close()


def test_与写侧同表_media_asset_record写的行读得到(tmp_path: Path) -> None:
    """同一张 `asset_dependencies`：F 族写侧写入的行，本文件五条路由读得到。"""
    from canvas import media_asset_record

    client, store = _client(tmp_path)
    try:
        _seed_assets(store, ("A", "B"))
        with store.write_transaction():
            media_asset_record._ensure_role_defs(store, ["source"], _NOW_MS)
            store._connection.execute(
                "INSERT INTO asset_dependencies"
                " (child_id, parent_id, role, input_index, operation, metadata, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("A", "B", "source", 0, None, None, _NOW_MS),
            )
        # 边：child=A（产物）、parent=B（输入）——写侧写入的行，upstream/downstream 两条都读得到
        assert client.get("/api/dependencies/B/downstream").json()["nodes"][0]["child_id"] == "A"
        assert client.get("/api/dependencies/A/upstream").json()["nodes"][0]["parent_id"] == "B"
    finally:
        store.close()
