"""M6-b 路由测试（TestClient + 迷你 FastAPI，自包含，不依赖外部进程）。

**接线不在这**（生产接线在 `app.py`）——测试自己组装 app：
`FastAPI() + include_router(asset_center_router)`，与生产接线同一条 include 路径。

每条断言在 docstring 里写「改坏了它会怎么红」。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server.routers.asset_center import router as asset_center_router
from thumbnail_test_support import make_png_bytes, read_png_size


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: Any) -> Any:
    app = FastAPI()
    app.include_router(asset_center_router)
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(tmp_path / "root"))
    return TestClient(app)


def _post_entity(client: Any, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"type": "custom", "name": "made"}
    body.update(overrides)
    response = client.post("/api/asset-center/entities", json=body)
    assert response.status_code == 201
    return response.json()


def test_library_status_flow_and_create(client: Any) -> None:
    """改坏：读端点对无库建库 → library-status 初始值变 true，红（懒开语义）。"""
    assert client.get("/api/asset-center/library-status").json() == {"initialized": False}
    assert client.get("/api/asset-center/entities").json() == {"entities": []}
    created = _post_entity(client)
    assert created["entity"]["name"] == "made"
    assert created["entity"]["type"] == "custom"
    assert client.get("/api/asset-center/library-status").json() == {"initialized": True}
    listed = client.get("/api/asset-center/entities").json()
    assert [entity["id"] for entity in listed["entities"]] == [created["entity"]["id"]]


def test_get_entity_and_canvas_projection(client: Any) -> None:
    """改坏：fields=canvas 分支删掉 → 断言红（两条投影路径分开）。"""
    created = _post_entity(client)
    entity_id = created["entity"]["id"]
    detail = client.get(f"/api/asset-center/entities/{entity_id}").json()
    assert detail["entity"]["id"] == entity_id
    canvas = client.get(f"/api/asset-center/entities/{entity_id}?fields=canvas").json()
    assert canvas["entity"]["attachments"] == []


def test_entity_not_found_envelope_vs_route_404_two_identities(client: Any) -> None:
    """改坏：信封改成框架默认 {"detail": ...} → 断言红（两种 404 体形状可区分）。"""
    business = client.get("/api/asset-center/entities/nope")
    assert business.status_code == 404
    assert business.json() == {
        "code": "entity_not_found",
        "message": "实体 nope 不存在",
        "httpStatus": 404,
    }
    framework = client.get("/api/asset-center/no-such-route")
    assert framework.status_code == 404
    assert framework.json() == {"detail": "Not Found"}


def test_patch_entity(client: Any) -> None:
    """改坏：PATCH 用 PUT → 405，红（路由只注册 PATCH，PUT 不在允许方法内）。"""
    created = _post_entity(client)
    patched = client.patch(
        f"/api/asset-center/entities/{created['entity']['id']}",
        json={"name": "renamed", "description": "d"},
    )
    assert patched.status_code == 200
    assert patched.json()["entity"]["name"] == "renamed"


def test_cover_serves_bytes_with_content_type(client: Any, tmp_path: Path) -> None:
    """改坏：FileResponse 的 media_type 删掉 → Content-Type 变成按扩展猜的，
    红（media_type 显式给出 image/png，优先于扩展名推断）。"""
    root = tmp_path / "root"
    (root / "attachments").mkdir(parents=True, exist_ok=True)
    cover = root / "attachments" / "cover.png"
    cover.write_bytes(b"\x89PNG-COVER-BYTES")
    created = _post_entity(client, metadata={"coverBlobPath": "attachments/cover.png"})
    response = client.get(f"/api/asset-center/entities/{created['entity']['id']}/cover")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content == b"\x89PNG-COVER-BYTES"
    assert response.headers["cache-control"] == "public, max-age=0"


def test_cover_width_serves_thumbnail(client: Any, tmp_path: Path) -> None:
    """实体封面 `?w=` 返回真缩略图（宽度参数生效时走缩略图服务）。

    `asset_center.serve_entity_cover` 在 `cover["width"]` 真值时调
    `_serve_image_thumbnail` → `ImageThumbnail.get`（只缩不放，失败才回原字节）。

    断言依据：`_generate` 按目标宽等比缩放、`.png` 保格式；出网经
    `_serve_static_file`（`Cache-Control: public, max-age=0`），返回
    100×50 的 PNG 字节。
    """
    root = tmp_path / "root"
    (root / "attachments").mkdir(parents=True, exist_ok=True)
    cover = root / "attachments" / "cover.png"
    cover.write_bytes(make_png_bytes(400, 200))
    created = _post_entity(client, metadata={"coverBlobPath": "attachments/cover.png"})
    response = client.get(f"/api/asset-center/entities/{created['entity']['id']}/cover?w=100")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.headers["cache-control"] == "public, max-age=0"
    assert response.content != cover.read_bytes()
    assert read_png_size(response.content) == (100, 50)


def test_search_requires_q(client: Any) -> None:
    """改坏：q 必填判据换成空串也放行 → 断言红（q 缺失或空串都回 400）。"""
    response = client.get("/api/asset-center/search")
    assert response.status_code == 400
    assert response.json() == {
        "code": "invalid_request",
        "message": "q is required",
        "httpStatus": 400,
    }


def test_list_query_validation_messages(client: Any) -> None:
    """改坏：parse 三件文案换词 → 断言红（三条错误文案参与等值断言）。"""
    bad_type = client.get("/api/asset-center/entities?type=bogus")
    assert bad_type.json()["message"] == (
        'Unknown entity type "bogus"; expected one of: character, scene, style_pack, prop, custom'
    )
    bad_limit = client.get("/api/asset-center/entities?limit=0")
    assert bad_limit.json()["message"] == "Invalid limit: 0"
    bad_sort = client.get("/api/asset-center/entities?sort=bogus")
    assert bad_sort.json()["message"] == (
        'Unknown sort mode "bogus"; expected one of: updated_at, use_count'
    )


def test_workspace_refs_query_validation(client: Any) -> None:
    """改坏：相对路径判据删掉 → 断言红（workspace 必须是绝对路径）。"""
    missing = client.get("/api/asset-center/workspace-refs")
    assert missing.json()["message"] == "workspace query param is required"
    relative = client.get("/api/asset-center/workspace-refs?workspace=relative/ws")
    assert relative.json()["message"] == "workspace must be an absolute path"


def test_create_dto_validation_envelope(client: Any) -> None:
    """改坏：DTO 校验移到控制器检查之后 → 缺 type 的 message 变 "type and name are
    required"，红（DTO 校验先于处理器执行）。"""
    response = client.post("/api/asset-center/entities", json={})
    assert response.status_code == 400
    assert response.json() == {
        "code": "invalid_request",
        "message": (
            "type must be one of the following values: character, scene, "
            "style_pack, prop, custom; name should not be empty; name must be a string"
        ),
        "httpStatus": 400,
    }


def test_create_controller_check_after_dto(client: Any) -> None:
    """改坏：DTO 校验删掉 → 空串 type/name 漏到控制器，红（DTO 校验先于处理器执行；
    控制器级 `type and name are required` 分支在 DTO 存在时到不了 HTTP 层，
    只能由直接调用控制器的路径覆盖）。"""
    response = client.post("/api/asset-center/entities", json={"type": "", "name": ""})
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_request"
    assert "type must be one of the following values" in response.json()["message"]


def test_body_limit_413_envelope(client: Any) -> None:
    """改坏：100KB 上限删掉 → 413 变 201，红（请求体超过 100KB 即回 413）。"""
    big_body = {"type": "custom", "name": "x" * (100 * 1024)}
    response = client.post("/api/asset-center/entities", json=big_body)
    assert response.status_code == 413
    assert response.json() == {
        "code": "file_too_large",
        "message": "request entity too large",
        "httpStatus": 413,
    }


def test_invalid_json_400_envelope(client: Any) -> None:
    """改坏：解析失败当空 body → 断言红（非法 JSON 回 400 invalid_request）。"""
    response = client.post(
        "/api/asset-center/entities",
        content=b"{not json",
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_request"


def test_create_from_paths_route(client: Any, tmp_path: Path) -> None:
    """改坏：磁盘拷贝删掉 → 附件行 byteSize/blobPath 缺失，红（盘到盘拷贝是这条
    路由的整个意义）。"""
    source = tmp_path / "src" / "a.png"
    source.parent.mkdir(parents=True)
    source.write_text("PNG-BYTES", encoding="utf-8")
    response = client.post(
        "/api/asset-center/entities-from-paths",
        json={"type": "custom", "name": "via route", "files": [{"absolutePath": str(source)}]},
    )
    assert response.status_code == 201
    entity = response.json()["entity"]
    assert entity["name"] == "via route"
    canvas = client.get(f"/api/asset-center/entities/{entity['id']}?fields=canvas").json()
    (attachment,) = canvas["entity"]["attachments"]
    assert attachment["originalFilename"] == "a.png"
    blob_file = tmp_path / "root" / attachment["blobPath"]
    assert blob_file.read_text(encoding="utf-8") == "PNG-BYTES"


def test_search_flow(client: Any) -> None:
    """改坏：搜索三字段 LIKE 少 original_filename → 断言红（三字段都参与 LIKE）。"""
    _post_entity(client, name="Alpha One")
    _post_entity(client, name="Beta")
    result = client.get("/api/asset-center/search?q=alp")
    assert [entity["name"] for entity in result.json()["entities"]] == ["Alpha One"]


def test_entities_from_paths_dto_error(client: Any) -> None:
    """改坏：fromPaths 的 files 校验删掉 → 断言红（服务层空数组 400 与 DTO 层 400
    是两层）。"""
    response = client.post(
        "/api/asset-center/entities-from-paths",
        json={"type": "custom", "name": "x"},
    )
    assert response.status_code == 400
    assert response.json()["message"] == (
        "files must contain no more than 100 elements; files must be an array"
    )
