"""M6-f 路由测试（TestClient + 迷你 FastAPI，不依赖外部服务）。

**接线不在这**（那条判据在 `tests/server/test_app_router_wiring.py`）——测试自己
组装 app：`FastAPI() + include_router(asset_center_router)`，与生产接线走同一条
include 路径；资产中心根用 `STARDUST_ASSET_CENTER_DIR` 钉在 `tmp_path` 下
（**绝不碰 `~/StardustCanvas/.asset-center`**——本模块一被请求就会建真库真附件）。

每条断言在 docstring 里写「改坏了它会怎么红」。

三条路由的代号与路径：#15 `GET entities/:eid/export`（导出单个实体）、
#16 `GET entities-export`（按 id 批量导出）、#17 `POST import`（导入 ZIP）。
"""

from __future__ import annotations

import itertools
import zipfile
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server.routers.asset_center import (
    controller_import_entity,
    router as asset_center_router,
)
from server.routers.asset_center import _zip_io_service


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: Any) -> TestClient:
    app = FastAPI()
    app.include_router(asset_center_router)
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(tmp_path / "root"))
    return TestClient(app)


def _root(tmp_path: Path) -> Path:
    return tmp_path / "root"


def _write_blob(tmp_path: Path, relative: str, payload: bytes = b"BLOB") -> None:
    target = _root(tmp_path) / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(payload)


# ⚠️ blob 文件名必须**全局唯一**：附件行 id 从文件名反解，
# 两个实体各用一个 `r0` 会撞主键。
_BLOB_SEQ = itertools.count()


def _create_entity(
    client: TestClient, name: str, tmp_path: Path, files: int = 1
) -> dict[str, Any]:
    attachments = []
    for index in range(files):
        blob_path = f"attachments/r{next(_BLOB_SEQ)}_{index}.png"
        _write_blob(tmp_path, blob_path, f"P{index}".encode())
        attachments.append(
            {
                "blobPath": blob_path,
                "kind": "image",
                "originalFilename": f"pic{index}.png",
                "byteSize": 2,
            }
        )
    response = client.post(
        "/api/asset-center/entities",
        json={"type": "custom", "name": name, "attachments": attachments},
    )
    assert response.status_code == 201, response.text
    return response.json()["entity"]


def _entries(zip_buffer: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(BytesIO(zip_buffer)) as archive:
        return {info.filename: archive.read(info) for info in archive.infolist()}


# ── #15 GET entities/:eid/export ───────────────────────────────


def test_export_route_serves_zip_bytes(
    client: TestClient, tmp_path: Path
) -> None:
    """改坏：`Response` 换成 JSONResponse → Content-Type 与体断言都红；
    `Content-Disposition` 少掉 `filename*` 那半 → 头部断言红。"""
    entity = _create_entity(client, "Alpha", tmp_path)

    response = client.get(f"/api/asset-center/entities/{entity['id']}/export")

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"] == (
        "attachment; filename=\"Alpha-v1.zip\"; "
        "filename*=UTF-8''Alpha-v1.zip"
    )
    assert sorted(_entries(response.content)) == [
        "Alpha/attachments/0_pic0.png",
        "Alpha/manifest.json",
    ]


def test_export_route_content_disposition_ascii_fallback(
    client: TestClient, tmp_path: Path
) -> None:
    """改坏：兜底名不做那两句 `replace` → 中文名原样进 `filename=` → 头部断言红。

    ⚠️ 表头里的 `filename=` 是**尽力而为**的 ASCII 兜底（浏览器优先看
    `filename*`）——CJK 段整段塌成一个 `_`，这是该路由的既定行为。
    """
    entity = _create_entity(client, "实体", tmp_path)

    response = client.get(f"/api/asset-center/entities/{entity['id']}/export")

    assert response.headers["content-disposition"] == (
        "attachment; filename=\"_-v1.zip\"; "
        "filename*=UTF-8''%E5%AE%9E%E4%BD%93-v1.zip"
    )


def test_export_route_not_found_is_three_key_envelope(
    client: TestClient, tmp_path: Path
) -> None:
    """改坏：404 回框架体 `{"detail":"Not Found"}` → 三键断言红（asset-center 的
    信封是 `{code, message, httpStatus}`）。"""
    response = client.get("/api/asset-center/entities/ghost/export")

    assert response.status_code == 404
    assert response.json() == {
        "code": "entity_not_found",
        "message": "实体 ghost 不存在",
        "httpStatus": 404,
    }


# ── #16 GET entities-export ────────────────────────────────────


def test_entities_export_route_wraps_and_splits_ids(
    client: TestClient, tmp_path: Path
) -> None:
    """改坏：`ids` 不做 trim / 不丢空段 → `included` 计数变、文件名断言红。"""
    first = _create_entity(client, "Alice", tmp_path)
    second = _create_entity(client, "Bob", tmp_path)

    response = client.get(
        "/api/asset-center/entities-export",
        params={"ids": f" {first['id']} ,, {second['id']} "},
    )

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"] == (
        "attachment; filename=\"asset-export-2.zip\"; "
        "filename*=UTF-8''asset-export-2.zip"
    )
    outer = _entries(response.content)
    assert sorted(outer) == ["Alice-v1.zip", "Bob-v1.zip"]
    # 内层**确实是一份可再导入的单实体导出**（ZIP 套 ZIP 的全部意义所在）
    assert "Alice/manifest.json" in _entries(outer["Alice-v1.zip"])


@pytest.mark.parametrize("ids", [None, "", ",", " , , "])
def test_entities_export_route_empty_selection_is_400(
    client: TestClient, ids: str | None
) -> None:
    """改坏：空选择返回空 ZIP → 400 断言红（错误信息
    `entityIds must be a non-empty array`）。"""
    params = {} if ids is None else {"ids": ids}
    response = client.get("/api/asset-center/entities-export", params=params)

    assert response.status_code == 400
    assert response.json() == {
        "code": "invalid_request",
        "message": "entityIds must be a non-empty array",
        "httpStatus": 400,
    }


# ── #17 POST import ────────────────────────────────────────────


def _export_bytes(client: TestClient, tmp_path: Path, name: str) -> bytes:
    entity = _create_entity(client, name, tmp_path)
    return client.get(
        f"/api/asset-center/entities/{entity['id']}/export"
    ).content


def test_import_route_round_trip(
    client: TestClient, tmp_path: Path
) -> None:
    """改坏：`status_code` 201 改 200 → 红（创建成功回 201）；
    返回体改成包一层信封 → 键序断言红（直接回 `{entity, warnings}`，不套信封）。"""
    source = _create_entity(client, "Round", tmp_path)
    exported = client.get(
        f"/api/asset-center/entities/{source['id']}/export"
    ).content
    # 源实体软删掉，导入才走"新实体"那条路（软删过的 id 不算冲突）
    deleted = client.delete(f"/api/asset-center/entities/{source['id']}")
    assert deleted.status_code == 200, deleted.text

    response = client.post(
        "/api/asset-center/import",
        files={"file": ("export.zip", exported, "application/zip")},
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert list(body) == ["entity", "warnings"]
    assert body["warnings"] == []
    assert body["entity"]["name"] == "Round"
    assert body["entity"]["id"] != source["id"]
    detail = client.get(
        f"/api/asset-center/entities/{body['entity']['id']}",
        params={"fields": "canvas"},
    )
    assert [att["originalFilename"] for att in detail.json()["entity"]["attachments"]] == [
        "pic0.png"
    ]


def test_import_route_conflict_409_flattens_extra_keys(
    client: TestClient, tmp_path: Path
) -> None:
    """改坏：409 体不把 `existingEntity`/`importedManifest` 平铺进信封 → 断言红
    （错误体生成时的"额外字段平铺"那一格；状态码 409 是冲突的默认）。"""
    entity = _create_entity(client, "Dup", tmp_path)
    exported = client.get(
        f"/api/asset-center/entities/{entity['id']}/export"
    ).content

    response = client.post(
        "/api/asset-center/import",
        files={"file": ("export.zip", exported, "application/zip")},
    )

    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "import_entity_conflict"
    assert body["message"] == (
        f"Entity with id {entity['id']} already exists in the asset center"
    )
    assert body["existingEntity"]["id"] == entity["id"]
    assert body["importedManifest"] == {
        "id": entity["id"],
        "name": "Dup",
        "type": "custom",
    }


def test_import_route_mode_whitelist(
    client: TestClient, tmp_path: Path
) -> None:
    """改坏：白名单外的 mode 静默回落 `create-new` → 400 断言红（拼错
    `overrite` 应拿到报错，而不是"安全地"得到另一个行为）。"""
    exported = _export_bytes(client, tmp_path, "Mode")

    bad = client.post(
        "/api/asset-center/import",
        params={"mode": "overrite"},
        files={"file": ("export.zip", exported, "application/zip")},
    )
    assert bad.status_code == 400
    assert bad.json() == {
        "code": "invalid_request",
        "message": (
            'Unknown import mode "overrite"; expected one of: create-new, '
            "overwrite, copy"
        ),
        "httpStatus": 400,
    }

    good = client.post(
        "/api/asset-center/import",
        params={"mode": "copy"},
        files={"file": ("export.zip", exported, "application/zip")},
    )
    assert good.status_code == 201, good.text
    assert good.json()["entity"]["name"] == "Mode_2"


def test_import_route_without_file_is_400(
    client: TestClient,
) -> None:
    """改坏：没收到文件时不 400 → 红（缺 multipart 的 `file` 字段时回 400 与固定文案）。"""
    response = client.post("/api/asset-center/import")

    assert response.status_code == 400
    assert response.json() == {
        "code": "invalid_request",
        "message": (
            'No file provided. Send multipart/form-data with a "file" field '
            "(the export ZIP)."
        ),
        "httpStatus": 400,
    }


def test_import_route_invalid_zip_is_400_envelope(
    client: TestClient,
) -> None:
    """改坏：ZIP 解析失败漏成 500 → 400 断言红（`import_invalid_zip` 信封）。"""
    response = client.post(
        "/api/asset-center/import",
        files={"file": ("export.zip", b"definitely not a zip", "application/zip")},
    )

    assert response.status_code == 400
    assert response.json()["code"] == "import_invalid_zip"
    assert response.json()["message"].startswith("Invalid ZIP: ")


class _RequestStub:
    """够 `_zip_io_service(request)` 用：它只读 `request.app.state`。"""

    def __init__(self, app: FastAPI) -> None:
        self.app = app


class _FakeUpload:
    """上传文件落盘后的 `file` 形状——本用例只用到 `.path`。"""

    def __init__(self, path: str) -> None:
        self.path = path


def test_import_controller_unlinks_tmp_file_on_success_and_failure(
    client: TestClient, tmp_path: Path
) -> None:
    """改坏：把 `finally` 里的 unlink 删掉（或挪进成功分支）→ 红（被拒的导入
    不许在临时目录漏下一个 200MB 的 ZIP）。

    直接驱动控制器处理器（不经 multipart）——tmp 文件就是这里手造的那个。
    """
    service = _zip_io_service(_RequestStub(client.app))  # type: ignore[arg-type]

    good_tmp = tmp_path / "in.zip"
    good_tmp.write_bytes(_export_bytes(client, tmp_path, "Tmp"))
    result = controller_import_entity(service, _FakeUpload(str(good_tmp)), "copy")
    assert result["entity"]["name"] == "Tmp_2"
    assert not good_tmp.exists()

    bad_tmp = tmp_path / "bad.zip"
    bad_tmp.write_bytes(b"nope")
    with pytest.raises(BaseException):
        controller_import_entity(service, _FakeUpload(str(bad_tmp)), "copy")
    assert not bad_tmp.exists()
