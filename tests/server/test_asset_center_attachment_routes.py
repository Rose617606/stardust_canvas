"""M6-c 附件与 blob 路由测试（TestClient + 迷你 FastAPI，不依赖 Node 运行时）。

**生产接线不在本文件**（`app.py` 负责挂载）——测试自己组装 app：
`FastAPI() + include_router(asset_center_router)`，与生产接线同一条 include 路径。

每条断言在 docstring 里写「改坏了它会怎么红」。
"""

from __future__ import annotations

import base64
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from canvas.asset_center import multipart_upload as multipart_upload_module
from server.routers.asset_center import router as asset_center_router
from thumbnail_test_support import make_png_bytes, read_png_size

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "canvas"))

from media_probe_support import (  # noqa: E402
    make_test_video,
    read_jpeg_size,
    require_ffmpeg,
)

BOUNDARY = "----m6croute"


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: Any) -> Any:
    app = FastAPI()
    app.include_router(asset_center_router)
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(tmp_path / "root"))
    return TestClient(app)


def _create_entity(client: Any) -> dict[str, Any]:
    response = client.post(
        "/api/asset-center/entities",
        json={"type": "custom", "name": "made"},
    )
    assert response.status_code == 201
    return response.json()


def _multipart_body(files: list[tuple[str, str, bytes]], fields: list[tuple[str, bytes]] = None) -> tuple[bytes, str]:
    body = b""
    for name, value in fields or []:
        body += (
            f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode()
            + value
            + b"\r\n"
        )
    for name, filename, content in files:
        body += (
            f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="{name}"; '
            f'filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode()
            + content
            + b"\r\n"
        )
    body += f"--{BOUNDARY}--\r\n".encode()
    return body, f"multipart/form-data; boundary={BOUNDARY}"


def _post_blob(client: Any, content: bytes, filename: str = "a.png", **kwargs: Any) -> Any:
    body, content_type = _multipart_body([("file", filename, content)])
    return client.post(
        "/api/asset-center/blobs",
        content=body,
        headers={"content-type": content_type},
        **kwargs,
    )


# ── POST /blobs ─────────────────────────────────────────────


def test_upload_blob_201_and_disk_evidence(client: Any, tmp_path: Path) -> None:
    """改坏：201 改 200 → 断言红（上游服务 @Post 默认 201）；盘上真核——
    blobPath 指向的文件字节与上传一致，否则「响应对、池里没有」查不出来。"""
    response = _post_blob(client, b"\x89PNG-UPLOAD-BYTES")
    assert response.status_code == 201
    body = response.json()
    assert body["kind"] == "image"
    assert body["originalFilename"] == "a.png"
    assert body["byteSize"] == len(b"\x89PNG-UPLOAD-BYTES")
    blob_on_disk = tmp_path / "root" / body["blobPath"]
    assert blob_on_disk.read_bytes() == b"\x89PNG-UPLOAD-BYTES"


def test_upload_blob_no_file_400(client: Any) -> None:
    """改坏：无文件时回 500 → 断言红（缺 file 字段须回 400）。"""
    body, content_type = _multipart_body([], fields=[("note", b"v")])
    response = client.post(
        "/api/asset-center/blobs",
        content=body,
        headers={"content-type": content_type},
    )
    assert response.status_code == 400
    assert response.json() == {
        "code": "invalid_request",
        "message": 'No file provided. Send multipart/form-data with a "file" field.',
        "httpStatus": 400,
    }


def test_upload_blob_non_multipart_400(client: Any) -> None:
    """改坏：JSON body 走 multipart 解析器 → 断言红（multipart 对非 multipart
    直接跳过 → 控制器 400）。"""
    response = client.post(
        "/api/asset-center/blobs",
        content=b'{"a":1}',
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 400
    assert response.json()["message"].startswith("No file provided")


def test_upload_blob_two_files_400_too_many_files(client: Any) -> None:
    """改坏：files 限额忘判 → 第二个文件被接受，红（LIMIT_FILE_COUNT → 400）。"""
    body, content_type = _multipart_body(
        [("file", "a.png", b"X"), ("file", "b.png", b"Y")]
    )
    response = client.post(
        "/api/asset-center/blobs",
        content=body,
        headers={"content-type": content_type},
    )
    assert response.status_code == 400
    assert response.json() == {
        "code": "invalid_request",
        "message": "文件过多",
        "httpStatus": 400,
    }


def test_upload_blob_wrong_field_name_400(client: Any) -> None:
    """改坏：LIMIT_UNEXPECTED_FILE 不进 400 映射 → 断言红（C7 起
    "非预期的文件字段 - other" 走 invalid_request 400 信封）。"""
    body, content_type = _multipart_body([("other", "a.png", b"X")])
    response = client.post(
        "/api/asset-center/blobs",
        content=body,
        headers={"content-type": content_type},
    )
    assert response.status_code == 400
    assert response.json() == {
        "code": "invalid_request",
        "message": "非预期的文件字段 - other",
        "httpStatus": 400,
    }


def test_upload_blob_file_size_limit_413(
    client: Any, monkeypatch: Any
) -> None:
    """改坏：413 改 500 → 断言红（LIMIT_FILE_SIZE → PayloadTooLargeError
    信封）。上限值本身是常量（200MB），行为用缩小版上限钉死。"""
    monkeypatch.setattr(multipart_upload_module, "_MULTIPART_FILE_SIZE_LIMIT", 4 + 1)
    response = _post_blob(client, b"ABCDE")  # 5 字节 > 4
    assert response.status_code == 413
    assert response.json() == {
        "code": "file_too_large",
        "message": "文件过大",
        "httpStatus": 413,
    }


def test_upload_blob_kind_override(client: Any) -> None:
    """改坏：kindOverride 不生效 → 错误码不变，红（.xyz 无 override 是
    kind_uninferred 400，有 override 时 kind 被采纳、进入 format 校验 → 换
    一个码——override 生效的可见判据）。"""
    no_override = _post_blob(client, b"X", filename="bogus.xyz")
    assert no_override.status_code == 400
    assert no_override.json()["code"] == "attachment_kind_uninferred"
    with_override = _post_blob(
        client, b"X", filename="bogus.xyz", params={"kind": "image"}
    )
    assert with_override.status_code == 400
    assert with_override.json()["code"] == "attachment_format_unsupported"


def test_upload_blob_uninferrable_400(client: Any) -> None:
    """改坏：kind 推不出时不抛 400 → 表外扩展进池，红。"""
    response = _post_blob(client, b"X", filename="bogus.xyz")
    assert response.status_code == 400
    assert response.json()["code"] == "attachment_kind_uninferred"


def test_upload_blob_missing_boundary_400(client: Any) -> None:
    """改坏：boundary 缺失按 500 → transformException 的表漏一条，红。"""
    response = client.post(
        "/api/asset-center/blobs",
        content=b"garbage",
        headers={"content-type": "multipart/form-data"},
    )
    assert response.status_code == 400
    assert response.json()["message"] == "Multipart: Boundary not found"


# ── GET attachments/:aid ────────────────────────────────────


def _seed_attachment(
    client: Any,
    tmp_path: Path,
    *,
    content: bytes = b"\x89PNG-SEED",
    filename: str = "photo.png",
    blob_name: str = "a1.png",
    kind: str = "image",
    **overrides: Any,
) -> dict[str, Any]:
    created = _create_entity(client)
    entity_id = created["entity"]["id"]
    root = tmp_path / "root"
    (root / "attachments").mkdir(parents=True, exist_ok=True)
    (root / "attachments" / blob_name).write_bytes(content)
    response = client.patch(
        f"/api/asset-center/entities/{entity_id}",
        json={
            "attachments": [
                {
                    "kind": kind,
                    "blobPath": f"attachments/{blob_name}",
                    "originalFilename": filename,
                    "byteSize": len(content),
                }
            ]
        },
    )
    assert response.status_code == 200
    # PATCH 的返回体是实体全投影（无 attachments 键）——附件行走 canvas 投影
    canvas = client.get(f"/api/asset-center/entities/{entity_id}?fields=canvas")
    attachment = canvas.json()["entity"]["attachments"][0]
    return {"entityId": entity_id, "attachmentId": attachment["id"]}


def test_get_attachment_detail(client: Any, tmp_path: Path) -> None:
    """改坏：detail 少 filename 键 → 渲染端详情面板缺名，红。"""
    seeded = _seed_attachment(client, tmp_path)
    response = client.get(
        f"/api/asset-center/attachments/{seeded['attachmentId']}"
    )
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == seeded["attachmentId"]
    assert body["filename"] == "photo.png"
    assert body["kind"] == "image"
    assert body["path"] == str(tmp_path / "root") + "\\attachments/a1.png"


def test_get_attachment_404_envelope_vs_framework(client: Any) -> None:
    """改坏：两种 404 体混同 → 断言红（业务信封 vs 框架 {"detail"}）。"""
    business = client.get("/api/asset-center/attachments/nope")
    assert business.status_code == 404
    assert business.json() == {
        "code": "attachment_not_found",
        "message": "附件 nope 不存在",
        "httpStatus": 404,
    }
    framework = client.get("/api/asset-center/attachments/no/such")
    assert framework.status_code == 404
    assert framework.json() == {"detail": "Not Found"}


# ── GET attachments/:aid/blob ───────────────────────────────


def test_attachment_blob_serves_bytes_with_content_type(
    client: Any, tmp_path: Path
) -> None:
    """改坏：FileResponse media_type 删掉 → Content-Type 按扩展猜错，红。"""
    seeded = _seed_attachment(client, tmp_path)
    response = client.get(
        f"/api/asset-center/attachments/{seeded['attachmentId']}/blob"
    )
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content == b"\x89PNG-SEED"
    assert response.headers["cache-control"] == "public, max-age=0"


def test_attachment_blob_width_serves_thumbnail(
    client: Any, tmp_path: Path
) -> None:
    """附件图片 `?w=` 返回真缩略图：`asset_center.serve_attachment_blob` 对
    `kind == "image"` 调 `_serve_image_thumbnail` → `ImageThumbnail.get`
    （只缩不放，失败才回原字节）。

    判据：`_generate` 按目标宽等比缩放、`.png` 保格式；出网经
    `_serve_static_file`（`Cache-Control: public, max-age=0`）。

    改坏：缩略图分支被绕开 → 响应回原字节，`!= image_bytes` 与尺寸断言红。
    """
    image_bytes = make_png_bytes(400, 200)
    seeded = _seed_attachment(client, tmp_path, content=image_bytes)
    response = client.get(
        f"/api/asset-center/attachments/{seeded['attachmentId']}/blob?w=100"
    )
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.headers["cache-control"] == "public, max-age=0"
    assert response.content != image_bytes
    assert read_png_size(response.content) == (100, 50)


def test_attachment_blob_video_width_serves_jpeg_frame(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """附件视频 `?w=` → ffmpeg 抽帧 JPEG（`-vf scale=<w>:-1`，按目标宽等比缩放）。

    走 `_workspace_app`（带 `canvas_service`）——视频分支的缓存根来自
    `_canvas_service(request).workspace_dir`；缺它时这一格会 500。
    """
    require_ffmpeg()
    app_client, _workspace_dir = _workspace_app(tmp_path, monkeypatch)
    created = _create_entity(app_client)
    entity_id = created["entity"]["id"]
    attachments_dir = tmp_path / "root" / "attachments"
    attachments_dir.mkdir(parents=True, exist_ok=True)
    video = make_test_video(attachments_dir / "clip.mp4")
    patch = app_client.patch(
        f"/api/asset-center/entities/{entity_id}",
        json={
            "attachments": [
                {
                    "kind": "video",
                    "blobPath": "attachments/clip.mp4",
                    "originalFilename": "clip.mp4",
                    "byteSize": video.stat().st_size,
                }
            ]
        },
    )
    assert patch.status_code == 200, patch.text
    canvas = app_client.get(f"/api/asset-center/entities/{entity_id}?fields=canvas")
    attachment_id = canvas.json()["entity"]["attachments"][0]["id"]

    response = app_client.get(
        f"/api/asset-center/attachments/{attachment_id}/blob?w=160"
    )

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "image/jpeg"
    assert response.content.startswith(b"\xff\xd8")  # JPEG SOI
    assert read_jpeg_size(response.content) == (160, 120)
    assert response.content != video.read_bytes()


def test_attachment_blob_invalid_width_still_serves(
    client: Any, tmp_path: Path
) -> None:
    """改坏：w 无效时误进降级分支 → 告警多记，红（width NaN → 走 sendFile）。"""
    seeded = _seed_attachment(client, tmp_path)
    response = client.get(
        f"/api/asset-center/attachments/{seeded['attachmentId']}/blob?w=abc"
    )
    assert response.status_code == 200
    assert response.content == b"\x89PNG-SEED"


# ── POST entities/:eid/attachments-from-workspace ───────────


def _workspace_app(tmp_path: Path, monkeypatch: Any) -> Any:
    """带 canvas_service 的 app（workspace_dir 供 #9 的 WorkspacePaths）。"""
    from canvas.service import Canvas

    app = FastAPI()
    app.include_router(asset_center_router)
    workspace_dir = tmp_path / "ws"
    workspace_dir.mkdir(parents=True, exist_ok=True)
    app.state.canvas_service = Canvas(workspace_dir)
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(tmp_path / "root"))
    return TestClient(app), workspace_dir


def test_append_from_workspace_201_and_copy(
    client: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    """改坏：服务端拷贝换成 rename → 工作区原件消失，红。"""
    app_client, workspace_dir = _workspace_app(tmp_path, monkeypatch)
    created = _create_entity(app_client)
    source = workspace_dir / "pic.png"
    source.write_bytes(b"WS-PNG-BYTES")
    response = app_client.post(
        f"/api/asset-center/entities/{created['entity']['id']}/attachments-from-workspace",
        json={"absolutePath": str(source)},
    )
    assert response.status_code == 201
    attachment = response.json()["attachment"]
    assert attachment["originalFilename"] == "pic.png"
    assert attachment["kind"] == "image"
    assert source.exists()  # 原件保留
    blob_on_disk = tmp_path / "root" / attachment["blobPath"]
    assert blob_on_disk.read_bytes() == b"WS-PNG-BYTES"


def test_append_from_workspace_traversal_400(
    client: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    """改坏：越界分支吞掉 → 工作区外文件进池，红。"""
    app_client, _ = _workspace_app(tmp_path, monkeypatch)
    created = _create_entity(app_client)
    response = app_client.post(
        f"/api/asset-center/entities/{created['entity']['id']}/attachments-from-workspace",
        json={"workspaceRelPath": "../outside.png"},
    )
    assert response.status_code == 400
    assert response.json()["message"].startswith(
        "Invalid workspaceRelPath: 检测到路径越界"
    )


def test_append_from_workspace_dto_whitelist(
    client: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    """改坏：DTO 白名单删掉 → 未知键静默通过，红。"""
    app_client, _ = _workspace_app(tmp_path, monkeypatch)
    created = _create_entity(app_client)
    response = app_client.post(
        f"/api/asset-center/entities/{created['entity']['id']}/attachments-from-workspace",
        json={"absolutePath": "C:/x.png", "evil": 1},
    )
    assert response.status_code == 400
    assert response.json()["message"] == "property evil should not exist"


def test_append_from_workspace_unknown_entity_404(
    client: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    """改坏：404 文案少 id → 消息形状错，红。"""
    app_client, _ = _workspace_app(tmp_path, monkeypatch)
    response = app_client.post(
        "/api/asset-center/entities/ghost/attachments-from-workspace",
        json={"absolutePath": "C:/x.png"},
    )
    assert response.status_code == 404
    assert response.json()["message"] == "实体 ghost 不存在"


# ── GET lookup-attachment ───────────────────────────────────


def test_lookup_attachment_found_and_not_found(
    client: Any, tmp_path: Path
) -> None:
    """改坏：形状不匹配时回 404 → 恒 200 {found} 契约破，红。"""
    seeded = _seed_attachment(client, tmp_path)
    missing = client.get(
        "/api/asset-center/lookup-attachment",
        params={"path": "assets/x.png"},
    )
    assert missing.status_code == 200
    assert missing.json() == {"found": False}
    found = client.get(
        "/api/asset-center/lookup-attachment",
        params={
            "path": (
                f".stardust/materialized-entities/{seeded['entityId']}/photo.png"
            )
        },
    )
    assert found.status_code == 200
    body = found.json()
    assert body["found"] is True
    assert body["entityId"] == seeded["entityId"]
    assert body["attachmentId"] == seeded["attachmentId"]


def test_lookup_attachment_missing_path_400(client: Any) -> None:
    """改坏：缺 path 时回 {found:false} → 须回 400（path query param required），红。"""
    response = client.get("/api/asset-center/lookup-attachment")
    assert response.status_code == 400
    assert response.json()["message"] == "path query param required"


# ── PATCH attachments/:aid/prompt ───────────────────────────


def test_patch_prompt_fills(client: Any, tmp_path: Path) -> None:
    """改坏：只填空改成总是覆盖 → 已有 prompt 被冲掉，红。"""
    seeded = _seed_attachment(client, tmp_path)
    response = client.patch(
        f"/api/asset-center/attachments/{seeded['attachmentId']}/prompt",
        json={"prompt": "新提示"},
    )
    assert response.status_code == 200
    assert response.json()["attachment"]["meta"]["prompt"] == "新提示"


def test_patch_prompt_dto_validation(client: Any, tmp_path: Path) -> None:
    """改坏：DTO 的 IsNotEmpty 删掉 → 空 prompt 落库（服务层才拒），红。"""
    seeded = _seed_attachment(client, tmp_path)
    response = client.patch(
        f"/api/asset-center/attachments/{seeded['attachmentId']}/prompt",
        json={"prompt": ""},
    )
    assert response.status_code == 400
    assert response.json()["message"] == "prompt should not be empty"
    response_whitespace = client.patch(
        f"/api/asset-center/attachments/{seeded['attachmentId']}/prompt",
        json={"prompt": "   "},
    )
    assert response_whitespace.status_code == 400
    assert response_whitespace.json()["message"] == "prompt body must be non-empty"


def test_patch_prompt_unknown_404(client: Any) -> None:
    """改坏：404 code 用 attachment_not_found → 纯字符串异常走
    STATUS_TO_DEFAULT_CODE[404]=entity_not_found，红。"""
    response = client.patch(
        "/api/asset-center/attachments/ghost/prompt", json={"prompt": "x"}
    )
    assert response.status_code == 404
    assert response.json() == {
        "code": "entity_not_found",
        "message": "附件 ghost 不存在",
        "httpStatus": 404,
    }
