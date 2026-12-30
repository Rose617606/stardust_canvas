"""M6-e 路由测试（TestClient + 迷你 FastAPI，不依赖 node）。

**接线不在这**（生产接线在 `app.py`）——测试自己组装 app：
`FastAPI() + include_router(asset_center_router)`，与生产接线同一条 include 路径。

每条断言在 docstring 里写「改坏了它会怎么红」。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server.routers.asset_center import router as asset_center_router


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: Any) -> Any:
    app = FastAPI()
    app.include_router(asset_center_router)
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(tmp_path / "root"))
    return TestClient(app)


def _root(tmp_path: Path) -> Path:
    return tmp_path / "root"


def _db_path(tmp_path: Path) -> Path:
    return _root(tmp_path) / "meta" / "asset-center.sqlite"


def _query_rows(tmp_path: Path, sql: str) -> list[tuple[Any, ...]]:
    """盘上真核：直连 SQLite 文件读行（不经服务层）。"""
    connection = sqlite3.connect(str(_db_path(tmp_path)))
    try:
        return connection.execute(sql).fetchall()
    finally:
        connection.close()


def _create_suggestion(client: Any, suggested: dict[str, Any] | None = None) -> dict[str, Any]:
    body = {
        "suggested": suggested or {"type": "custom", "name": "Alpha"},
        "source": "chat",
    }
    response = client.post("/api/asset-center/suggestions", json=body)
    assert response.status_code == 201
    return response.json()["suggestion"]


def _write_blob(root: Path, relative: str, content: str = "BLOB-X") -> None:
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


# ── #26 POST suggestions ───────────────────────────────────────


def test_create_suggestion_route_201_and_on_disk(
    client: Any, tmp_path: Path
) -> None:
    """改坏：status_code 201 改 200 → 红（上游服务 @Post() 默认 201）；盘上行断言
    删掉 → 只回显不落库也绿（「盘上真核」）。"""
    response = client.post(
        "/api/asset-center/suggestions",
        json={"suggested": {"type": "custom", "name": "Alpha"}, "source": "chat"},
    )
    assert response.status_code == 201
    suggestion = response.json()["suggestion"]
    assert suggestion["status"] == "pending"
    assert suggestion["suggested"] == {"type": "custom", "name": "Alpha"}
    rows = _query_rows(
        tmp_path, "SELECT id, status, source FROM entity_suggestions"
    )
    assert len(rows) == 1
    assert rows[0][0] == suggestion["id"]
    assert rows[0][1] == "pending"
    assert rows[0][2] == "chat"


def test_create_suggestion_dto_errors(client: Any) -> None:
    """改坏：DTO 消息顺序改掉 → 消息文本断言红；白名单闸删掉 → extra 静默通过红。"""
    empty = client.post("/api/asset-center/suggestions", json={})
    assert empty.status_code == 400
    assert empty.json() == {
        "code": "invalid_request",
        "message": (
            "suggested must be an object; source must be one of the following "
            "values: chat, batch_ai_onboarding"
        ),
        "httpStatus": 400,
    }
    bad_source = client.post(
        "/api/asset-center/suggestions",
        json={"suggested": {}, "source": "bogus"},
    )
    assert bad_source.status_code == 400
    assert bad_source.json()["message"].startswith(
        "source must be one of the following values:"
    )
    whitelist = client.post(
        "/api/asset-center/suggestions",
        json={"suggested": {}, "source": "chat", "extra": 1},
    )
    assert whitelist.status_code == 400
    assert whitelist.json()["message"] == "property extra should not exist"


def test_create_suggestion_invalid_suggested_500_and_poison(
    client: Any, tmp_path: Path
) -> None:
    """改坏：把「先插后读」改成「先校验后插」→ 盘上行数 0≠1 红；把读时校验
    吞掉 → POST 变 201 红。两个事实：POST 500（行已落库）+ 后续 GET 也被
    毒行炸 500（按行为保留，不"修"）。"""
    response = client.post(
        "/api/asset-center/suggestions",
        json={"suggested": {"type": "bogus"}, "source": "chat"},
    )
    assert response.status_code == 500
    assert response.json() == {
        "code": "internal_error",
        "message": "内部错误",
        "httpStatus": 500,
    }
    rows = _query_rows(tmp_path, "SELECT id FROM entity_suggestions")
    assert len(rows) == 1
    # 毒行在库 → 列端点整列 500
    poisoned = client.get("/api/asset-center/suggestions")
    assert poisoned.status_code == 500


# ── #27 GET suggestions ────────────────────────────────────────


def test_list_suggestions_empty_and_filled(client: Any) -> None:
    """改坏：读端点把库凭空建出来 → 无库格从 200+空变 201 建库，盘上文件断言红
    （读端点不建库，requireWrite=false 语义）。"""
    empty = client.get("/api/asset-center/suggestions")
    assert empty.status_code == 200
    assert empty.json() == {"suggestions": []}
    _create_suggestion(client)
    listed = client.get("/api/asset-center/suggestions")
    assert listed.status_code == 200
    assert len(listed.json()["suggestions"]) == 1


def test_list_suggestions_limit_errors(client: Any) -> None:
    """改坏：parseLimit 的 parseInt 截断删掉 → limit=3x 变 400 红；<=0 判据删掉
    → limit=0 变 200 红。"""
    for bad in ("0", "abc", "-1", ""):
        response = client.get(
            "/api/asset-center/suggestions", params={"limit": bad}
        )
        assert response.status_code == 400
        assert response.json()["message"] == f"Invalid limit: {bad}"
    # parseInt 截断：3x → 3（JS parseInt 语义）
    for _ in range(3):
        _create_suggestion(client)
    truncated = client.get(
        "/api/asset-center/suggestions", params={"limit": "2x"}
    )
    assert truncated.status_code == 200
    assert len(truncated.json()["suggestions"]) == 2


# ── #28 POST suggestions/:sid/approve ──────────────────────────


def test_approve_route_happy(client: Any, tmp_path: Path) -> None:
    """改坏：approve 的 201 改 200 → 红；事务里 sug_repo.approve 删掉 → 建议
    status 停 pending 红；实体盘上行断言删掉 → 「盘上真核」失效。"""
    suggestion = _create_suggestion(client)
    response = client.post(
        f"/api/asset-center/suggestions/{suggestion['id']}/approve", json={}
    )
    assert response.status_code == 201
    body = response.json()
    assert body["entity"]["type"] == "custom"
    assert body["entity"]["name"] == "Alpha"
    assert body["suggestion"]["status"] == "approved"
    assert body["suggestion"]["resolvedEntityId"] == body["entity"]["id"]
    rows = _query_rows(
        tmp_path,
        "SELECT id, status, resolved_entity_id FROM entity_suggestions",
    )
    assert rows[0][1] == "approved"
    assert rows[0][2] == body["entity"]["id"]
    entity_rows = _query_rows(tmp_path, "SELECT name FROM entities")
    assert entity_rows == [("Alpha",)]


def test_approve_route_type_locked_and_overrides(
    client: Any, tmp_path: Path
) -> None:
    """改坏：approve DTO 加 type 字段 → type 覆盖被放行红（type 锁死，DTO
    白名单把 type 当未知键）。"""
    suggestion = _create_suggestion(
        client, {"type": "character", "name": "Alpha"}
    )
    typed = client.post(
        f"/api/asset-center/suggestions/{suggestion['id']}/approve",
        json={"type": "custom", "name": "Beta", "metadata": {"m": 1}},
    )
    assert typed.status_code == 400
    assert typed.json()["message"] == "property type should not exist"
    response = client.post(
        f"/api/asset-center/suggestions/{suggestion['id']}/approve",
        json={"name": "Beta", "metadata": {"m": 1}},
    )
    assert response.status_code == 201
    entity = response.json()["entity"]
    assert entity["type"] == "character"
    assert entity["name"] == "Beta"
    assert entity["metadata"] == {"m": 1}


def test_approve_route_errors(client: Any) -> None:
    """改坏：404 的信封 code 改成 entity_not_found → 红（suggestion_not_found
    是建议面自己的码）；非 pending 闸删掉 → 400 变 201 红。"""
    ghost = client.post(
        "/api/asset-center/suggestions/ghost/approve", json={}
    )
    assert ghost.status_code == 404
    assert ghost.json() == {
        "code": "suggestion_not_found",
        "message": "建议 ghost 不存在",
        "httpStatus": 404,
    }
    suggestion = _create_suggestion(client)
    client.post(f"/api/asset-center/suggestions/{suggestion['id']}/approve", json={})
    again = client.post(
        f"/api/asset-center/suggestions/{suggestion['id']}/approve", json={}
    )
    assert again.status_code == 400
    assert again.json()["code"] == "suggestion_not_pending"
    assert "status=approved" in again.json()["message"]


def test_approve_route_with_attachment_blob(client: Any, tmp_path: Path) -> None:
    """改坏：approve 的 stat 换回建议里写的 byteSize → 盘上附件行 byte_size
    断言红（取盘上真实大小）。"""
    _write_blob(_root(tmp_path), "attachments/x.png", "BLOB-CONTENT-1")
    suggestion = _create_suggestion(
        client,
        {
            "type": "custom",
            "name": "Alpha",
            "attachmentRefs": [
                {
                    "blobPath": "attachments/x.png",
                    "kind": "image",
                    "originalFilename": "pic.png",
                    "byteSize": 999,
                }
            ],
        },
    )
    response = client.post(
        f"/api/asset-center/suggestions/{suggestion['id']}/approve", json={}
    )
    assert response.status_code == 201
    entity_id = response.json()["entity"]["id"]
    detail = client.get(
        f"/api/asset-center/entities/{entity_id}", params={"fields": "canvas"}
    )
    assert detail.status_code == 200
    attachments = detail.json()["entity"]["attachments"]
    assert len(attachments) == 1
    assert attachments[0]["byteSize"] == 14
    assert attachments[0]["blobPath"] == "attachments/x.png"


def test_approve_route_missing_blob_400(client: Any) -> None:
    """改坏：stat 异常吞掉 → 400 变 201、实体被建出来红（缺盘在事务外拦下，
    不建实体）。"""
    suggestion = _create_suggestion(
        client,
        {
            "type": "custom",
            "name": "Alpha",
            "attachmentRefs": [
                {
                    "blobPath": "attachments/ghost.png",
                    "kind": "image",
                    "originalFilename": "g.png",
                }
            ],
        },
    )
    response = client.post(
        f"/api/asset-center/suggestions/{suggestion['id']}/approve", json={}
    )
    assert response.status_code == 400
    assert response.json()["code"] == "attachment_file_missing"
    assert "引用的文件 attachments/ghost.png 缺失" in response.json()["message"]


# ── #29 POST suggestions/:sid/reject ───────────────────────────


def test_reject_route_happy_and_idempotent(client: Any, tmp_path: Path) -> None:
    """改坏：**两层同时**删掉 → 二次 reject 的 resolvedAt 被重写红。

    幂等由两层冗余守卫共同承重。
    一层是 SQL 守卫：`repo.reject` 的
    `UPDATE ... WHERE id = ? AND status = 'pending'`（`repo.py`），
    非 pending 行不被更新，resolvedAt 保持首次值。

    另一层是服务层早退：`suggestion_service.py` 的
    `if sug["status"] != "pending": return sug`，
    非 pending 时不改写，直接返回该行。

    判据（M6-e）：单撤任一层，本用例仍绿（两层各自都能挡住二次驳回）；
    两层同撤，二次 reject 会重写 resolvedAt → 红。
    本用例钉住的行为：二次 reject 成功返回、resolvedAt 与首次相等、
    盘上 status 仍为 rejected。

    M6-f：两层都得在，幂等才成立；M6-e 的路由面判据即上面这组。
    """
    suggestion = _create_suggestion(client)
    response = client.post(
        f"/api/asset-center/suggestions/{suggestion['id']}/reject", json={}
    )
    assert response.status_code == 201
    body = response.json()["suggestion"]
    assert body["status"] == "rejected"
    assert body["resolvedAt"] is not None
    first_resolved_at = body["resolvedAt"]
    again = client.post(
        f"/api/asset-center/suggestions/{suggestion['id']}/reject", json={}
    )
    assert again.status_code == 201
    assert again.json()["suggestion"]["resolvedAt"] == first_resolved_at
    rows = _query_rows(tmp_path, "SELECT status FROM entity_suggestions")
    assert rows == [("rejected",)]


def test_reject_route_not_found(client: Any) -> None:
    """改坏：404 信封的 code 改掉 → 断言红。"""
    response = client.post("/api/asset-center/suggestions/ghost/reject", json={})
    assert response.status_code == 404
    assert response.json()["code"] == "suggestion_not_found"


# ── 两种 404 / 动词分布 ────────────────────────────────────────


def test_suggestions_two_kinds_of_404(client: Any) -> None:
    """改坏：路由前缀改掉 → 两种 404 体形状混同红（框架 404 =
    {"detail": "Not Found"} vs 业务信封 404）。"""
    ghost = client.post("/api/asset-center/suggestions/ghost/approve", json={})
    assert ghost.status_code == 404
    assert "httpStatus" in ghost.json()
    framework = client.get("/api/asset-center/suggestions/no/such")
    assert framework.status_code == 404
    assert framework.json() == {"detail": "Not Found"}


def test_suggestions_method_codes(client: Any) -> None:
    """改坏：任一 POST 的 201 改 200 → 红（上游服务 @Post() 默认 201；GET 200）。"""
    created = client.post(
        "/api/asset-center/suggestions",
        json={"suggested": {"type": "custom", "name": "A"}, "source": "chat"},
    )
    assert created.status_code == 201
    sid = created.json()["suggestion"]["id"]
    assert client.get("/api/asset-center/suggestions").status_code == 200
    assert (
        client.post(f"/api/asset-center/suggestions/{sid}/approve", json={}).status_code
        == 201
    )
    assert (
        client.post(f"/api/asset-center/suggestions/{sid}/reject", json={}).status_code
        == 201
    )
