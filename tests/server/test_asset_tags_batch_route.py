"""批量覆写标签路由（`PATCH /api/assets/tags/batch`）——tags 写族的第三条。

服务层 `update_asset_tags_batch` 在 `canvas/asset_tags.py`，
本文件只钉**这条路由线上**的东西：

| 钉什么 | 为什么 |
|---|---|
| 200 回 `{ok: true, updatedAssets: [{id, tagIds}]}`——**每个入参资产一条**、`tagIds` 是写后那一份 | 服务层 `update_asset_tags_batch` 回写后由路由透传 |
| DTO 400 各消息（assignments 缺失/非数组/空/超 500、嵌套 assetId/tagIds 各格）——**首条消息**带 `assignments.N.` 前缀 | `UpdateAssetTagsBatchDto` 的约束 + 全局校验管道：嵌套格的消息带下标前缀 |
| 嵌套条目非对象（数字/字符串/null）→ `assignments.each value in nested property assignments must be either object or array` | 同上：这一格**不带**下标前缀 |
| null / 字符串 / 数字 body → 400 `INVALID_JSON`（JSON 解析层的 strict 模式先拒） | 解析层先于 DTO 校验拒掉非对象 JSON |
| body 上限 **1MB** → 413；`(100KB, 1MB]` 穿得过 body 闸 | 本路由挂专用 1MB parser——与 `:id/tags` 的 100KB 是**两个口径** |
| 404 资产 → `ASSET_NOT_FOUND`；404 标签 → `CANVAS_TAG_NOT_FOUND` | 服务层 `update_asset_tags_batch` 的错误码直接映射到响应 |
"""

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from server.app import create_app

UPDATE_ASSET_TAGS_BATCH_URL = "/api/assets/tags/batch"

INVALID_REQUEST = "INVALID_REQUEST"
INVALID_JSON = "INVALID_JSON"
PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
ASSET_NOT_FOUND = "ASSET_NOT_FOUND"
CANVAS_TAG_NOT_FOUND = "CANVAS_TAG_NOT_FOUND"

# 单条 `:id/tags` 的 100KB 上限——本路由是 1MB 专用 parser，
# (100KB, 1MB] 必须穿得过，所以拿它当"下界探针"。
SINGLE_TAGS_MAX_BODY_BYTES = 100 * 1024


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    app = create_app(tmp_path / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


def _workspace(client: TestClient) -> Path:
    return client.app.state.canvas_service.workspace_dir  # type: ignore[attr-defined]


def _seed_asset(client: TestClient, name: str, content: bytes) -> dict[str, Any]:
    workspace = _workspace(client)
    abs_path = workspace / name
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    abs_path.write_bytes(content)
    outcome = client.app.state.canvas_service.vault.enroll_asset(str(abs_path))  # type: ignore[attr-defined]
    assert outcome.kind == "enrolled"
    assert outcome.record is not None
    return outcome.record


def _seed_registry(client: TestClient) -> None:
    from canvas.tag_registry import seed_tag_registry

    registry = seed_tag_registry()
    registry["revision"] = 1
    registry["orderMode"] = "custom"
    registry["tags"] = [
        *registry["tags"],
        {"id": "keyword:money", "kind": "keyword", "name": "金钱"},
        {"id": "keyword:habit", "kind": "keyword", "name": "习惯"},
    ]
    client.app.state.canvas_service.vault.set_canvas_tags(registry)  # type: ignore[attr-defined]


# ── 200 族 ─────────────────────────────────────────────────────────


def test_批量覆写_200_出网体逐键(client: TestClient) -> None:
    _seed_registry(client)
    record_a = _seed_asset(client, "a.md", b"hi")
    record_b = _seed_asset(client, "b.md", b"hi")

    response = client.patch(
        UPDATE_ASSET_TAGS_BATCH_URL,
        json={
            "assignments": [
                {"assetId": record_a["id"], "tagIds": ["keyword:money"]},
                {"assetId": record_b["id"], "tagIds": ["keyword:money", "keyword:habit"]},
            ]
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "updatedAssets": [
            {"id": record_a["id"], "tagIds": ["keyword:money"]},
            {"id": record_b["id"], "tagIds": ["keyword:money", "keyword:habit"]},
        ],
    }
    vault = client.app.state.canvas_service.vault  # type: ignore[attr-defined]
    assert vault.get(record_a["id"])["metadata"]["tagIds"] == ["keyword:money"]


def test_批量覆写_清空tagIds_200_整键删掉(client: TestClient) -> None:
    _seed_registry(client)
    record = _seed_asset(client, "a.md", b"hi")
    vault = client.app.state.canvas_service.vault  # type: ignore[attr-defined]
    vault.commit_changes(
        [{**record, "metadata": {"tagIds": ["keyword:money"]}}], vault.canvas_tags()
    )

    response = client.patch(
        UPDATE_ASSET_TAGS_BATCH_URL,
        json={"assignments": [{"assetId": record["id"], "tagIds": []}]},
    )

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "updatedAssets": [{"id": record["id"], "tagIds": []}],
    }
    assert "tagIds" not in vault.get(record["id"])["metadata"]


# ── DTO 400 族（首条消息，各格由全局校验管道给出）─────────────────


def test_批量DTO_assignments缺失_400(client: TestClient) -> None:
    """ArrayMaxSize 在 undefined 上先报（DTO 约束的运行顺序决定）。"""
    _seed_registry(client)

    response = client.patch(UPDATE_ASSET_TAGS_BATCH_URL, json={})

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "assignments must contain no more than 500 elements",
    }


def test_批量DTO_assignments空_400(client: TestClient) -> None:
    _seed_registry(client)

    response = client.patch(UPDATE_ASSET_TAGS_BATCH_URL, json={"assignments": []})

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "assignments should not be empty",
    }


def test_批量DTO_assignments非数组_400(client: TestClient) -> None:
    _seed_registry(client)

    response = client.patch(
        UPDATE_ASSET_TAGS_BATCH_URL, json={"assignments": "x"}
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "assignments must contain no more than 500 elements",
    }


def test_批量DTO_未知键_400(client: TestClient) -> None:
    _seed_registry(client)

    response = client.patch(
        UPDATE_ASSET_TAGS_BATCH_URL, json={"extra": 1, "assignments": []}
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "property extra should not exist",
    }


def test_批量DTO_嵌套assetId空串_400_带下标前缀(client: TestClient) -> None:
    _seed_registry(client)

    response = client.patch(
        UPDATE_ASSET_TAGS_BATCH_URL,
        json={"assignments": [{"assetId": "", "tagIds": []}]},
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "assignments.0.assetId should not be empty",
    }


def test_批量DTO_嵌套tagIds非数组_400(client: TestClient) -> None:
    _seed_registry(client)

    response = client.patch(
        UPDATE_ASSET_TAGS_BATCH_URL,
        json={"assignments": [{"assetId": "a1", "tagIds": "x"}]},
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "assignments.0.tagIds must be an array",
    }


def test_批量DTO_嵌套tagIds元素非字符串_400(client: TestClient) -> None:
    _seed_registry(client)

    response = client.patch(
        UPDATE_ASSET_TAGS_BATCH_URL,
        json={"assignments": [{"assetId": "a1", "tagIds": [1]}]},
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "assignments.0.each value in tagIds must be a string",
    }


def test_批量DTO_嵌套未知键_400(client: TestClient) -> None:
    """forbidNonWhitelisted 递归进嵌套——下标前缀 + property 消息。"""
    _seed_registry(client)

    response = client.patch(
        UPDATE_ASSET_TAGS_BATCH_URL,
        json={"assignments": [{"assetId": "a1", "tagIds": [], "extra": 1}]},
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "assignments.0.property extra should not exist",
    }


def test_批量DTO_嵌套条目非对象_400_不带下标(client: TestClient) -> None:
    """条目是数字/字符串/null → `each value in nested property ...`，**无下标前缀**。"""
    _seed_registry(client)

    for item in (1, "x", None):
        response = client.patch(
            UPDATE_ASSET_TAGS_BATCH_URL,
            json={"assignments": [item]},
        )

        assert response.status_code == 400, item
        assert response.json() == {
            "code": INVALID_REQUEST,
            "message": (
                "assignments.each value in nested property assignments "
                "must be either object or array"
            ),
        }, item


def test_批量DTO_超500条_400(client: TestClient) -> None:
    _seed_registry(client)

    response = client.patch(
        UPDATE_ASSET_TAGS_BATCH_URL,
        json={"assignments": [{"assetId": "a", "tagIds": []}] * 501},
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "assignments must contain no more than 500 elements",
    }


def test_批量DTO_数组body_400_property_0(client: TestClient) -> None:
    _seed_registry(client)

    response = client.patch(UPDATE_ASSET_TAGS_BATCH_URL, content=b'[1, 2]')

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "property 0 should not exist",
    }


def test_批量_非对象body_400_INVALID_JSON(client: TestClient) -> None:
    _seed_registry(client)

    for raw in (b"null", b'"abc"', b"123", b"true"):
        response = client.patch(UPDATE_ASSET_TAGS_BATCH_URL, content=raw)

        assert response.status_code == 400, raw
        assert response.json() == {"code": INVALID_JSON}, raw


# ── 服务层错误族 ──────────────────────────────────────────────────


def test_批量_资产不存在_404_ASSET_NOT_FOUND(client: TestClient) -> None:
    _seed_registry(client)

    response = client.patch(
        UPDATE_ASSET_TAGS_BATCH_URL,
        json={"assignments": [{"assetId": "asset-zzz", "tagIds": []}]},
    )

    assert response.status_code == 404
    assert response.json() == {
        "code": ASSET_NOT_FOUND,
        "message": "Asset not found: asset-zzz",
    }


def test_批量_未知标签_400(client: TestClient) -> None:
    _seed_registry(client)
    record = _seed_asset(client, "a.md", b"hi")

    response = client.patch(
        UPDATE_ASSET_TAGS_BATCH_URL,
        json={"assignments": [{"assetId": record["id"], "tagIds": ["keyword:ghost"]}]},
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "未知的标签 id：keyword:ghost",
    }


def test_批量_重复资产_400(client: TestClient) -> None:
    _seed_registry(client)
    record = _seed_asset(client, "a.md", b"hi")

    response = client.patch(
        UPDATE_ASSET_TAGS_BATCH_URL,
        json={
            "assignments": [
                {"assetId": record["id"], "tagIds": []},
                {"assetId": record["id"], "tagIds": []},
            ]
        },
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": f"Duplicate asset id: {record['id']}",
    }


def test_批量_assetId全空白_400_服务层trim拒(client: TestClient) -> None:
    """`"  "` 过得了 IsNotEmpty（DTO 只查空串）——服务层 `trim()` 后为空 → 400。"""
    _seed_registry(client)

    response = client.patch(
        UPDATE_ASSET_TAGS_BATCH_URL,
        json={"assignments": [{"assetId": "  ", "tagIds": []}]},
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "Asset id is required",
    }


# ── body 上限（1MB 专用 parser）─────────────────────────────────


def test_批量_body超100KB不足1MB_穿过body闸(client: TestClient) -> None:
    """`(100KB, 1MB]` 放行（专用 1MB parser）——穿过 body 闸走到业务（404）。

    改坏会怎么红：把本路由的 reader 换回 100KB 口径 → 本用例拿到 413 当场红。
    """
    _seed_registry(client)
    body = json.dumps(
        {"assignments": [{"assetId": "x" * 400, "tagIds": []}] * 500}
    )
    assert len(body.encode("utf-8")) > SINGLE_TAGS_MAX_BODY_BYTES
    assert len(body.encode("utf-8")) < 1024 * 1024

    response = client.patch(UPDATE_ASSET_TAGS_BATCH_URL, content=body.encode("utf-8"))

    assert response.status_code == 404
    assert response.json() == {
        "code": ASSET_NOT_FOUND,
        "message": f"Asset not found: {'x' * 400}",
    }


def test_批量_body超1MB_413(client: TestClient) -> None:
    _seed_registry(client)
    body = json.dumps(
        {"assignments": [{"assetId": "x" * 2200, "tagIds": []}] * 500}
    )
    assert len(body.encode("utf-8")) > 1024 * 1024

    response = client.patch(UPDATE_ASSET_TAGS_BATCH_URL, content=body.encode("utf-8"))

    assert response.status_code == 413
    assert response.json() == {"code": PAYLOAD_TOO_LARGE}


# ── 落库的两半（判据是两个读口：名册与资产行）───────────────────


def test_改完标签_库里两半都是新的(client: TestClient) -> None:
    """名册与资产行**在同一个库里**——两者都要在同一份存储里读到新值。

    名册住在 `workspace_meta` 那一行、资产行住在 `assets` 表 ⇒ 判据换成
    **两个读口**：`vault.canvas_tags()` 与 `vault.get(id)`。
    """
    _seed_registry(client)
    record = _seed_asset(client, "a.md", b"hi")

    response = client.patch(
        UPDATE_ASSET_TAGS_BATCH_URL,
        json={"assignments": [{"assetId": record["id"], "tagIds": ["keyword:money"]}]},
    )
    assert response.status_code == 200

    vault = client.app.state.canvas_service.vault  # type: ignore[attr-defined]
    assert vault.get(record["id"])["metadata"]["tagIds"] == ["keyword:money"]
    assert vault.canvas_tags() is not None  # 名册与行同一份存储
    assert any(
        tag["id"] == "keyword:money" for tag in vault.canvas_tags()["tags"]
    )
