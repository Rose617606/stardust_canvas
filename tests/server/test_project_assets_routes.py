r"""M4 · 项目资产锚定族路由（`server/routers/project_assets.py`）——四条。

- `GET /api/files/project-asset-mention-search`：200，体 `{items, truncated}`（键序固定）；
  `q` 重复出现、`limit` 非整数或越出 [1, 100]、多余参数均 400 `INVALID_REQUEST`（首条消息）。
- `POST /api/files/anchor-project-asset`：201，体 `{ok, anchored}`；逐条失败追加 `errors` 且
  仍 201，空 body 时 `anchored` 为空；带身份条目写进 vault，锚定非空后失效搜索缓存；
  `items`/`paths` 非数组、超 100 条、条目缺 `path`、任意层级多余键等均 400。
- `POST /api/files/project-asset-propagate`：201，体 `{ok, relinked, rekeyed, removed,
  noop, failed}`（键序固定）；`removed > 0` 失效搜索缓存；`events` 缺席或非数组、
  事件 `type` 不在三值枚举内、事件多余键等校验失败均 400；非对象 body 按 `{}` 处理。
- `POST /api/files/track`：新文件 201，体 `{ok, id, path, type, metadata}`（键序固定）；
  文件缺失 404 `FILE_NOT_FOUND`，路径越界 400 `PATH_TRAVERSAL`，锚点路径物化未建时
  500 `PROJECT_ASSET_ANCHOR_UNAVAILABLE`；`path` 缺失或空串、`description` 非字符串、
  多余键等均 400。

错误体为 `{code, message}`；坏 JSON 例外：400 体只有 `code` 键（值 `INVALID_JSON`）。

夹具用 `create_app` 装配应用；`server/app.py` 不挂 `project_assets_router` 时上述用例全红，
装配另由 `tests/server/test_app_router_wiring.py` 的
`test_create_app_registers_project_assets_route` 守住。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from server.app import create_app

from canvas.service import Canvas
from canvas.vault import Vault

from server.routers.project_assets import router as project_assets_router

SEARCH_URL = "/api/files/project-asset-mention-search"
ANCHOR_URL = "/api/files/anchor-project-asset"
PROPAGATE_URL = "/api/files/project-asset-propagate"
TRACK_URL = "/api/files/track"

INVALID_REQUEST = "INVALID_REQUEST"
INTERNAL_ERROR = "INTERNAL_ERROR"
PROJECT_ASSET_ANCHOR_UNAVAILABLE = "PROJECT_ASSET_ANCHOR_UNAVAILABLE"

ANCHOR_DIR_NAME = ".stardust/project-assets"


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    (tmp_path / "ws").mkdir()
    app = create_app(tmp_path / "ws" / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


def _workspace(client: TestClient) -> Path:
    return client.app.state.canvas_service.workspace_dir  # type: ignore[attr-defined]


def _vault(client: TestClient) -> Vault:
    return client.app.state.canvas_service.vault  # type: ignore[attr-defined]


def _put_anchor(client: TestClient, name: str, content: bytes = b"x") -> None:
    target = _workspace(client) / ".stardust" / "project-assets" / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)


def _source(client: TestClient, name: str = "photo.png", content: bytes = b"hello") -> Path:
    source = _workspace(client).parent / name
    source.write_bytes(content)
    return source


# ── GET api/files/project-asset-mention-search ─────────────────────────


def test_search_空工作区_200_空_items(client: TestClient) -> None:
    response = client.get(SEARCH_URL)
    assert response.status_code == 200
    assert response.json() == {"items": [], "truncated": False}


def test_search_有锚点_200_items形状(client: TestClient) -> None:
    _put_anchor(client, "photo.png")
    response = client.get(SEARCH_URL)
    assert response.status_code == 200
    body = response.json()
    assert body["truncated"] is False
    assert len(body["items"]) == 1
    assert body["items"][0]["name"] == "photo.png"
    assert body["items"][0]["path"] == f"{ANCHOR_DIR_NAME}/photo.png"
    assert body["items"][0]["kind"] == "image"
    assert list(body) == ["items", "truncated"]


def test_search_limit参数生效(client: TestClient) -> None:
    for name in ("a.png", "b.png"):
        _put_anchor(client, name)
    response = client.get(SEARCH_URL, params={"q": ".png", "limit": 1})
    assert response.status_code == 200
    assert len(response.json()["items"]) == 1


def test_search_q非字符串_400(client: TestClient) -> None:
    response = client.get(SEARCH_URL, params=[("q", "a"), ("q", "b")])
    assert response.status_code == 400
    assert response.json() == {"code": INVALID_REQUEST, "message": "q must be a string"}


def test_search_limit_低于一_400(client: TestClient) -> None:
    response = client.get(SEARCH_URL, params={"limit": "0"})
    assert response.status_code == 400
    assert response.json()["message"] == "limit must not be less than 1"


def test_search_limit_超上限_400(client: TestClient) -> None:
    response = client.get(SEARCH_URL, params={"limit": "101"})
    assert response.status_code == 400
    assert response.json()["message"] == "limit must not be greater than 100"


def test_search_limit_非整数_400(client: TestClient) -> None:
    response = client.get(SEARCH_URL, params={"limit": "abc"})
    assert response.status_code == 400
    assert response.json()["message"] == "limit must be an integer number"


def test_search_多余参数_whitelist先说话(client: TestClient) -> None:
    response = client.get(SEARCH_URL, params={"workspace": "C:/x", "limit": "0"})
    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "property workspace should not exist",
    }


# ── POST api/files/anchor-project-asset（201）──────────────────────────


def test_anchor_空body_201_anchored空(client: TestClient) -> None:
    response = client.post(ANCHOR_URL, json={})
    assert response.status_code == 201
    assert response.json() == {"ok": True, "anchored": []}


def test_anchor_paths_201_锚定成功(client: TestClient) -> None:
    source = _source(client)
    response = client.post(ANCHOR_URL, json={"paths": [str(source)]})
    assert response.status_code == 201
    assert response.json() == {
        "ok": True,
        "anchored": [{"path": f"{ANCHOR_DIR_NAME}/photo.png", "filename": "photo.png"}],
    }
    assert (_workspace(client) / ".stardust" / "project-assets" / "photo.png").exists()


def test_anchor_items_带身份_201_写账本(client: TestClient) -> None:
    source = _source(client)
    response = client.post(
        ANCHOR_URL,
        json={"items": [{"path": str(source), "assetId": "a1", "projectFolderName": "p"}]},
    )
    assert response.status_code == 201
    assert response.json()["anchored"] == [
        {"path": f"{ANCHOR_DIR_NAME}/photo.png", "filename": "photo.png"}
    ]
    rows = _vault(client).project_asset_anchors()
    assert f"{ANCHOR_DIR_NAME}/photo.png" in rows


def test_anchor_逐条失败_201_errors(client: TestClient) -> None:
    response = client.post(ANCHOR_URL, json={"paths": ["relative/x.png"]})
    assert response.status_code == 201
    assert response.json() == {
        "ok": True,
        "anchored": [],
        "errors": [{"path": "relative/x.png", "error": "Path must be absolute"}],
    }


def test_anchor_items非数组_400(client: TestClient) -> None:
    response = client.post(ANCHOR_URL, json={"items": "x"})
    assert response.status_code == 400
    assert response.json()["message"] == "items must be an array"


def test_anchor_paths非数组_400(client: TestClient) -> None:
    response = client.post(ANCHOR_URL, json={"paths": "x"})
    assert response.status_code == 400
    assert response.json()["message"] == "paths must be an array"


def test_anchor_paths_超上限_400(client: TestClient) -> None:
    response = client.post(ANCHOR_URL, json={"paths": ["p"] * 101})
    assert response.status_code == 400
    assert response.json()["message"] == "paths must contain no more than 100 elements"


def test_anchor_条目缺path_400(client: TestClient) -> None:
    response = client.post(ANCHOR_URL, json={"items": [{"assetId": "a"}]})
    assert response.status_code == 400
    assert response.json()["message"] == "items.0.path must be a string"


def test_anchor_条目多余键_400(client: TestClient) -> None:
    response = client.post(
        ANCHOR_URL, json={"items": [{"path": "C:/x", "extra": 1}]}
    )
    assert response.status_code == 400
    assert response.json()["message"] == "items.0.property extra should not exist"


def test_anchor_顶层多余键_400(client: TestClient) -> None:
    response = client.post(ANCHOR_URL, json={"extra": 1})
    assert response.status_code == 400
    assert response.json()["message"] == "property extra should not exist"


def test_anchor_坏_json_400(client: TestClient) -> None:
    response = client.post(ANCHOR_URL, content=b"{not json", headers={"Content-Type": "application/json"})
    assert response.status_code == 400
    assert response.json() == {"code": "INVALID_JSON"}


# ── POST api/files/project-asset-propagate（201）───────────────────────


def test_propagate_缺events_400(client: TestClient) -> None:
    response = client.post(PROPAGATE_URL, json={})
    assert response.status_code == 400
    assert response.json()["message"] == "events must be an array"


def test_propagate_事件类型非法_400(client: TestClient) -> None:
    response = client.post(
        PROPAGATE_URL,
        json=[{"type": "mystery", "assetId": "a", "projectFolderName": "p"}],
    )
    # 控制器收的是 body（对象），这里传数组 → 非对象 body 按 {} → events 缺 → 400
    del response
    response = client.post(
        PROPAGATE_URL,
        json={"events": [{"type": "mystery", "assetId": "a", "projectFolderName": "p"}]},
    )
    assert response.status_code == 400
    assert response.json()["message"] == (
        "events.0.type must be one of the following values: "
        "content-replaced, deleted, rekeyed"
    )


def test_propagate_事件缺_assetId_400(client: TestClient) -> None:
    response = client.post(
        PROPAGATE_URL,
        json={"events": [{"type": "deleted", "projectFolderName": "p"}]},
    )
    assert response.status_code == 400
    assert response.json()["message"] == "events.0.assetId must be a string"


def test_propagate_事件多余键_400(client: TestClient) -> None:
    response = client.post(
        PROPAGATE_URL,
        json={
            "events": [
                {"type": "deleted", "assetId": "a", "projectFolderName": "p", "extra": 1}
            ]
        },
    )
    assert response.status_code == 400
    assert response.json()["message"] == "events.0.property extra should not exist"


def test_propagate_合法事件_201_五计数器(client: TestClient) -> None:
    response = client.post(
        PROPAGATE_URL,
        json={"events": [{"type": "deleted", "assetId": "a", "projectFolderName": "p"}]},
    )
    assert response.status_code == 201
    body = response.json()
    assert body == {"ok": True, "relinked": 0, "rekeyed": 0, "removed": 0, "noop": 1, "failed": 0}
    assert list(body) == ["ok", "relinked", "rekeyed", "removed", "noop", "failed"]


def test_propagate_deleted_后搜索失效重扫(client: TestClient) -> None:
    # 锚定 → 搜索有结果 → propagate deleted（removed=1）→ 控制器失效缓存
    source = _source(client)
    assert client.post(ANCHOR_URL, json={"paths": [str(source)]}).status_code == 201
    assert len(client.get(SEARCH_URL).json()["items"]) == 1
    response = client.post(
        PROPAGATE_URL,
        json={
            "events": [
                {"type": "deleted", "assetId": "asset-1", "projectFolderName": "proj"}
            ]
        },
    )
    del response
    # 上面那条无账本行 → noop；先补账本行再删
    client.post(
        ANCHOR_URL,
        json={
            "items": [
                {"path": str(source), "assetId": "asset-1", "projectFolderName": "proj"}
            ]
        },
    )
    response = client.post(
        PROPAGATE_URL,
        json={
            "events": [
                {"type": "deleted", "assetId": "asset-1", "projectFolderName": "proj"}
            ]
        },
    )
    assert response.status_code == 201
    assert response.json()["removed"] == 1
    # 搜索缓存已被控制器失效（removed > 0）→ 空 items
    assert client.get(SEARCH_URL).json()["items"] == []


# ── POST api/files/track（201）─────────────────────────────────────────


def test_track_新文件_201(client: TestClient) -> None:
    target = _workspace(client) / "images" / "pic.png"
    target.parent.mkdir()
    target.write_bytes(b"pixels")
    response = client.post(TRACK_URL, json={"path": "images/pic.png"})
    assert response.status_code == 201
    body = response.json()
    assert body["ok"] is True
    assert body["path"] == "images/pic.png"
    assert body["type"] == "image"
    assert body["metadata"] == {"model": "imported"}
    assert list(body) == ["ok", "id", "path", "type", "metadata"]


def test_track_文件缺失_404_有体(client: TestClient) -> None:
    response = client.post(TRACK_URL, json={"path": "nope.png"})
    assert response.status_code == 404
    assert response.json() == {"code": "FILE_NOT_FOUND", "message": "文件不存在：nope.png"}


def test_track_越界_400(client: TestClient) -> None:
    response = client.post(TRACK_URL, json={"path": "../outside.png"})
    assert response.status_code == 400
    assert response.json() == {
        "code": "PATH_TRAVERSAL",
        "message": "检测到路径越界：../outside.png",
    }


def test_track_锚点路径_500_物化未建(client: TestClient) -> None:
    _put_anchor(client, "a.png")
    response = client.post(TRACK_URL, json={"path": f"{ANCHOR_DIR_NAME}/a.png"})
    assert response.status_code == 500
    body = response.json()
    assert body["code"] == PROJECT_ASSET_ANCHOR_UNAVAILABLE
    assert "暂不支持跟踪项目资产锚点" in body["message"]


def test_track_缺_path_400(client: TestClient) -> None:
    response = client.post(TRACK_URL, json={})
    assert response.status_code == 400
    assert response.json()["message"] == "path must be a string"


def test_track_空_path_400(client: TestClient) -> None:
    response = client.post(TRACK_URL, json={"path": ""})
    assert response.status_code == 400
    assert response.json()["message"] == "path should not be empty"


def test_track_description非字符串_400(client: TestClient) -> None:
    response = client.post(TRACK_URL, json={"path": "x.png", "description": 5})
    assert response.status_code == 400
    assert response.json()["message"] == "description must be a string"


def test_track_多余键_400(client: TestClient) -> None:
    response = client.post(TRACK_URL, json={"path": "x.png", "extra": 1})
    assert response.status_code == 400
    assert response.json()["message"] == "property extra should not exist"


def test_track_已有行_补_model_201(client: TestClient) -> None:
    target = _workspace(client) / "file.txt"
    target.write_bytes(b"text")
    _vault(client).enroll_asset(str(target), metadata={"width": 3})
    response = client.post(
        TRACK_URL, json={"path": "file.txt", "description": "note"}
    )
    assert response.status_code == 201
    assert response.json()["metadata"] == {
        "width": 3,
        "model": "imported",
        "description": "note",
    }
