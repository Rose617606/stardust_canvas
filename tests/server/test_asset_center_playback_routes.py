"""D8-A 组三条播放/预览路由（TestClient + 迷你 FastAPI，不依赖外部进程）。

对象：`server/routers/asset_center.py` 的播放/预览路由（前缀 `api/asset-center`）：

| 路由 | 行为 |
|---|---|
| `GET /api/asset-center/attachments/:aid/playback` | 取附件 → kind 闸 → 交给共用尾巴 |
| `GET /api/asset-center/blobs/preview` | `blobPath` 必填 → 解析宽度 → 取上传 blob → 取帧 |
| `GET /api/asset-center/blobs/playback` | `blobPath` 必填 → 取上传 blob → 交给共用尾巴 |

★ 三条的错误一律走 **asset-center 自己的信封**（三键 `{code, message, httpStatus}`）——
与仓库其他边界的**两键** `{code, message}` **不同形**，所以这里的每一条 4xx 断言都钉三键。

**接线不在这**（生产接线在 `server/app.py`）：测试自己组装
`FastAPI() + include_router(asset_center_router)`，与生产接线同一条 include 路径。

每条断言在 docstring 里写「改坏了它会怎么红」。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from canvas.service import Canvas
from canvas.thumbnail_service import ThumbnailBusyError, Thumbnail
from server.routers.asset_center import router as asset_center_router

ASSETS = "attachments"


@pytest.fixture()
def app_parts(tmp_path: Path, monkeypatch: Any) -> tuple[TestClient, Path, Path]:
    """`(client, asset_center_root, workspace_dir)`。

    `canvas_service` 必须给：三条路由的 ffmpeg 尾巴要走它与媒体-2/3 **同一个**
    `VideoStream` 实例（同一个工作区 = 同一张去重表、同一道作业门）。
    """
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(tmp_path / "root"))
    monkeypatch.setenv("TMPDIR", str(tmp_path / "os-temp"))
    app = FastAPI()
    app.include_router(asset_center_router)
    workspace_dir = tmp_path / "ws"
    workspace_dir.mkdir(parents=True, exist_ok=True)
    app.state.canvas_service = Canvas(workspace_dir)
    return TestClient(app), tmp_path / "root", workspace_dir


def _create_entity(client: Any) -> str:
    response = client.post(
        "/api/asset-center/entities", json={"type": "custom", "name": "made"}
    )
    assert response.status_code == 201
    return response.json()["entity"]["id"]


def _ensure_library(client: Any) -> None:
    """建库：`get_bundle(require_write=False)` 在**库文件还不存在**时回 `None`
    ⇒ `getUploadedBlob` 落"bundle 缺"那一格（短句）。
    要测"盘缺"那一格（带路径的长句）必须先把库建出来。"""
    _create_entity(client)


def _seed_attachment(
    client: Any, root: Path, *, kind: str = "video", name: str = "clip.mp4"
) -> str:
    entity_id = _create_entity(client)
    (root / ASSETS).mkdir(parents=True, exist_ok=True)
    (root / ASSETS / name).write_bytes(b"SOURCE-VIDEO-BYTES")
    response = client.patch(
        f"/api/asset-center/entities/{entity_id}",
        json={
            "attachments": [
                {
                    "kind": kind,
                    "blobPath": f"{ASSETS}/{name}",
                    "originalFilename": name,
                    "byteSize": 18,
                }
            ]
        },
    )
    assert response.status_code == 200
    canvas = client.get(f"/api/asset-center/entities/{entity_id}?fields=canvas")
    return canvas.json()["entity"]["attachments"][0]["id"]


def _force_direct(monkeypatch: Any) -> None:
    """让 `get_video_playback_for_absolute_path` 落 `direct`：不跑 ffmpeg、
    **回源文件本身**——这样出网字节可断言。"""
    from canvas import video_stream_service
    from canvas.video_stream_service import (
        AudioStreamInfo,
        FormatInfo,
        MediaProbe,
        VideoStreamInfo,
    )

    async def probe(file_path: str) -> MediaProbe:  # noqa: ARG001
        return MediaProbe(
            has_video=True,
            has_audio=True,
            format=FormatInfo(format_name="mov,mp4,m4a", duration=2.0, bit_rate=None, size=None),
            video=VideoStreamInfo(
                codec="h264",
                pixel_format="yuv420p",
                width=320.0,
                height=240.0,
                fps=30.0,
                bit_rate=None,
                duration=2.0,
            ),
            audio=AudioStreamInfo(
                codec="aac",
                sample_rate=48000.0,
                channels=2.0,
                bit_rate=None,
                duration=2.0,
            ),
        )

    monkeypatch.setattr(video_stream_service, "probe_media_file", probe)


def _fake_local_generator(monkeypatch: Any, payload: bytes = b"\xff\xd8JPEG") -> list[dict]:
    """把"绝对路径 → 视频帧"那一步换成写字节（真 ffmpeg 归缩略图那族的用例），
    并记下每次的 `(file_path, width)`——宽度有没有解析对看得见。"""
    calls: list[dict] = []

    async def generate(
        self: Thumbnail,
        file_path: str,
        thumb_path: Path,
        thumb_dir: Path,
        media_type: str,
        width: int | None,
    ) -> Path:
        calls.append(
            {
                "file_path": file_path,
                "width": width,
                "media_type": media_type,
                "thumb_dir": str(thumb_dir),
            }
        )
        Path(thumb_path).write_bytes(payload)
        return thumb_path

    monkeypatch.setattr(Thumbnail, "generate_media_thumbnail", generate)
    return calls


# ── GET attachments/:aid/playback ────────────────────────────


def test_attachment_playback_non_video_400(
    app_parts: tuple[Any, Path, Path]
) -> None:
    """改坏：kind 闸删掉（或码/句改了）→ 图片附件也会被送去转码，红。

    唯一一条业务闸，出网体固定为
    `{code:"invalid_request", message:"Attachment is not a video"}`，
    经 asset-center 信封 ⇒ 三键。
    """
    client, root, _ = app_parts
    attachment_id = _seed_attachment(client, root, kind="image", name="pic.png")
    response = client.get(f"/api/asset-center/attachments/{attachment_id}/playback")
    assert response.status_code == 400
    assert response.json() == {
        "code": "invalid_request",
        "message": "Attachment is not a video",
        "httpStatus": 400,
    }


def test_attachment_playback_unknown_aid_404(
    app_parts: tuple[Any, Path, Path]
) -> None:
    """改坏：404 的句子/码换成别的 → 红（来自 `get_attachment_blob`）。"""
    client, _, _ = app_parts
    response = client.get("/api/asset-center/attachments/ghost/playback")
    assert response.status_code == 404
    assert response.json() == {
        "code": "attachment_not_found",
        "message": "附件 ghost 不存在",
        "httpStatus": 404,
    }


def test_attachment_playback_direct_serves_source_bytes(
    app_parts: tuple[Any, Path, Path], monkeypatch: Any
) -> None:
    """改坏：success 那格不盖 `video/mp4`（或改成按扩展名猜）→ 红。

    `direct` 那一支**回源文件本身** ⇒ 出网字节 = 盘上字节，
    且 `content-type` 固定 `video/mp4`，只在 200/206 留着。
    """
    client, root, _ = app_parts
    attachment_id = _seed_attachment(client, root)
    _force_direct(monkeypatch)
    response = client.get(f"/api/asset-center/attachments/{attachment_id}/playback")
    assert response.status_code == 200
    assert response.content == b"SOURCE-VIDEO-BYTES"
    assert response.headers["content-type"] == "video/mp4"
    assert response.headers["accept-ranges"] == "bytes"


def test_attachment_playback_range_206(
    app_parts: tuple[Any, Path, Path], monkeypatch: Any
) -> None:
    """改坏：把 Range 交给 Starlette 自己判（多段→multipart、空段→400）→ 红。

    分段机器在 `media_files._serve_static_file`（Range 解析、206 与条件请求都在这一处），
    三条 A 组路由**都**必须走它——这条钉住"播放器先探再拖"能 work。
    """
    client, root, _ = app_parts
    attachment_id = _seed_attachment(client, root)
    _force_direct(monkeypatch)
    response = client.get(
        f"/api/asset-center/attachments/{attachment_id}/playback",
        headers={"Range": "bytes=0-3"},
    )
    assert response.status_code == 206
    assert response.content == b"SOUR"
    assert response.headers["content-range"] == "bytes 0-3/18"
    assert response.headers["content-type"] == "video/mp4"


def test_attachment_playback_conditional_304_has_no_content_type(
    app_parts: tuple[Any, Path, Path], monkeypatch: Any
) -> None:
    """改坏：304 那格也盖 CT → 与"304 应移除表示层头（`content-type`）"不符，红。
    条件请求块**先于** Range 判。"""
    client, root, _ = app_parts
    attachment_id = _seed_attachment(client, root)
    _force_direct(monkeypatch)
    first = client.get(f"/api/asset-center/attachments/{attachment_id}/playback")
    etag = first.headers["etag"]
    second = client.get(
        f"/api/asset-center/attachments/{attachment_id}/playback",
        headers={"If-None-Match": etag},
    )
    assert second.status_code == 304
    assert "content-type" not in second.headers


def test_attachment_playback_head_serves_length(
    app_parts: tuple[Any, Path, Path], monkeypatch: Any
) -> None:
    """改坏：HEAD 不接（多方法撞 operation_id 或干脆 405）→ 红。

    播放器要能先探长度：HEAD 与 GET 走同一条处理器；
    本仓的处置是并列 `@router.head(..., include_in_schema=False)`。
    """
    client, root, _ = app_parts
    attachment_id = _seed_attachment(client, root)
    _force_direct(monkeypatch)
    response = client.head(f"/api/asset-center/attachments/{attachment_id}/playback")
    assert response.status_code == 200
    assert response.headers["content-length"] == "18"


# ── GET blobs/preview ────────────────────────────────────────


def test_blobs_preview_missing_blobPath_400(
    app_parts: tuple[Any, Path, Path]
) -> None:
    """改坏：缺 blobPath 时不拒（或换成两键体）→ 红。

    缺参那格的载荷只有一句 `"blobPath query parameter is required"`
    （**字符串、不带 code**）⇒ 经 filter 补 404/400 的缺省码。
    """
    client, _, _ = app_parts
    response = client.get("/api/asset-center/blobs/preview")
    assert response.status_code == 400
    assert response.json() == {
        "code": "invalid_request",
        "message": "blobPath query parameter is required",
        "httpStatus": 400,
    }


def test_blobs_preview_blob_missing_404(
    app_parts: tuple[Any, Path, Path]
) -> None:
    """改坏：盘缺那格回短句 → 与 bundle 缺那格混同，红
    （`getUploadedBlob`：同码 `attachment_file_missing`、**另一句**）。"""
    client, root, _ = app_parts
    _ensure_library(client)
    (root / ASSETS).mkdir(parents=True, exist_ok=True)
    response = client.get(
        "/api/asset-center/blobs/preview", params={"blobPath": "attachments/none.png"}
    )
    assert response.status_code == 404
    assert response.json() == {
        "code": "attachment_file_missing",
        "message": "上传的文件不存在：attachments/none.png",
        "httpStatus": 404,
    }


def test_blobs_preview_blob_path_traversal_400(
    app_parts: tuple[Any, Path, Path]
) -> None:
    """改坏：不加 `attachments/` 前缀闸 → 能取到库外文件，红。"""
    client, _, _ = app_parts
    _ensure_library(client)
    response = client.get(
        "/api/asset-center/blobs/preview", params={"blobPath": "..\\secret.txt"}
    )
    assert response.status_code == 400
    assert response.json() == {
        "code": "blob_path_invalid",
        "message": "Invalid blob path: ..\\secret.txt",
        "httpStatus": 400,
    }


def test_blobs_preview_width_below_sixteen_400(
    app_parts: tuple[Any, Path, Path]
) -> None:
    """★ 两道路闸下限不同：控制器夹 `[1,2048]`，协调器判 `[16,2048]`
    ⇒ `?w=1` 落 400 `Width must be between 16 and 2048`。

    改坏：只留控制器那道闸（或把协调器那道改成 1）→ 这一格红。
    """
    client, root, _ = app_parts
    _ensure_library(client)
    (root / ASSETS).mkdir(parents=True, exist_ok=True)
    (root / ASSETS / "v.mp4").write_bytes(b"x")
    response = client.get(
        "/api/asset-center/blobs/preview",
        params={"blobPath": "attachments/v.mp4", "w": "1"},
    )
    assert response.status_code == 400
    assert response.json() == {
        "code": "invalid_request",
        "message": "Width must be between 16 and 2048",
        "httpStatus": 400,
    }


def test_blobs_preview_serves_jpeg_and_passes_width(
    app_parts: tuple[Any, Path, Path], monkeypatch: Any
) -> None:
    """改坏：出网 CT 不是 `image/jpeg`、或宽度没往下传 → 红。

    ★ **不判 kind**：这里喂的是 `.mp4`，但图片 blob 也照样走这条路——这一格就是如此设计。
    宽度那一格用的是 `parse_blob_preview_width`（缺省 **512**，不是 `None`）。
    """
    client, root, _ = app_parts
    _ensure_library(client)
    (root / ASSETS).mkdir(parents=True, exist_ok=True)
    (root / ASSETS / "v.mp4").write_bytes(b"x")
    calls = _fake_local_generator(monkeypatch)
    response = client.get(
        "/api/asset-center/blobs/preview",
        params={"blobPath": "attachments/v.mp4", "w": "640"},
    )
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.content == b"\xff\xd8JPEG"
    assert len(calls) == 1
    assert calls[0]["width"] == 640
    assert calls[0]["media_type"] == "video"
    assert calls[0]["file_path"] == str(root / ASSETS / "v.mp4")

    client.get("/api/asset-center/blobs/preview", params={"blobPath": "attachments/v.mp4"})
    assert calls[-1]["width"] == 512  # 缺省 512


def test_blobs_preview_cache_lands_in_os_temp_and_hits(
    app_parts: tuple[Any, Path, Path], monkeypatch: Any
) -> None:
    """缓存落在 **OS 临时目录**（`TMPDIR/stardust-thumbnails`）而不是工作区
    `.stardust/.thumbnails`；同一份第二次不再生成。"""
    client, root, workspace = app_parts
    _ensure_library(client)
    (root / ASSETS).mkdir(parents=True, exist_ok=True)
    (root / ASSETS / "v.mp4").write_bytes(b"x")
    calls = _fake_local_generator(monkeypatch)
    params = {"blobPath": "attachments/v.mp4", "w": "320"}

    first = client.get("/api/asset-center/blobs/preview", params=params)
    second = client.get("/api/asset-center/blobs/preview", params=params)

    assert first.status_code == second.status_code == 200
    assert len(calls) == 1  # 第二次命中缓存
    assert calls[0]["thumb_dir"].replace("\\", "/").endswith("os-temp/stardust-thumbnails")
    assert not (workspace / ".stardust" / ".thumbnails").exists()


def test_blobs_preview_busy_503_retry_after(
    app_parts: tuple[Any, Path, Path], monkeypatch: Any
) -> None:
    """改坏：忙那格走信封（带 `code`）或漏 `Retry-After` → 红。

    这格是控制器**手写**的体 `{statusCode, message}` ＋
    `Retry-After: 2`——**不是**过滤器的信封，所以**没有 `code` 键**。
    """
    client, root, _ = app_parts
    _ensure_library(client)
    (root / ASSETS).mkdir(parents=True, exist_ok=True)
    (root / ASSETS / "v.mp4").write_bytes(b"x")

    async def busy(*args: Any, **kwargs: Any) -> Path:
        raise ThumbnailBusyError()

    monkeypatch.setattr(Thumbnail, "get_local_video_thumbnail", busy)
    response = client.get(
        "/api/asset-center/blobs/preview", params={"blobPath": "attachments/v.mp4"}
    )
    assert response.status_code == 503
    assert response.headers["retry-after"] == "2"
    assert response.json() == {
        "statusCode": 503,
        "message": "缩略图生成繁忙，请重试",
    }


# ── GET blobs/playback ───────────────────────────────────────


def test_blobs_playback_missing_blobPath_400(
    app_parts: tuple[Any, Path, Path]
) -> None:
    """改坏：这一条漏了必填闸（三行里的第一行）→ 红。"""
    client, _, _ = app_parts
    response = client.get("/api/asset-center/blobs/playback")
    assert response.status_code == 400
    assert response.json()["message"] == "blobPath query parameter is required"


def test_blobs_playback_direct_serves_source_bytes(
    app_parts: tuple[Any, Path, Path], monkeypatch: Any
) -> None:
    """改坏：与 `attachments/:aid/playback` 的尾巴分成两份实现 → 两处会各自漂，红。

    两条尾巴是同一个 `_serve_compatible_video`，只差
    "身份怎么解出来"（aid → DB 行 / blobPath → 盘上文件）。
    """
    client, root, _ = app_parts
    _ensure_library(client)
    (root / ASSETS).mkdir(parents=True, exist_ok=True)
    (root / ASSETS / "v.mp4").write_bytes(b"BLOB-VIDEO-BYTES")
    _force_direct(monkeypatch)
    response = client.get(
        "/api/asset-center/blobs/playback", params={"blobPath": "attachments/v.mp4"}
    )
    assert response.status_code == 200
    assert response.content == b"BLOB-VIDEO-BYTES"
    assert response.headers["content-type"] == "video/mp4"


def test_blobs_playback_unsupported_extension_400(
    app_parts: tuple[Any, Path, Path]
) -> None:
    """改坏：扩展名那条不收 → 会把 .txt 送去转码，红。

    句子说的是 "video stream"——这条路由**也是**这么说的
    （它复用的就是 `get_video_playback_for_absolute_path` 里那句话）。**不改词**。
    404/400 的码在 asset-center 这边是**缺省码**（`entity_not_found` /
    `invalid_request`）——不是媒体-3 那条自立的 `FILE_NOT_FOUND` 一族。
    """
    client, root, _ = app_parts
    _ensure_library(client)
    (root / ASSETS).mkdir(parents=True, exist_ok=True)
    (root / ASSETS / "notes.txt").write_bytes(b"hello")
    response = client.get(
        "/api/asset-center/blobs/playback", params={"blobPath": "attachments/notes.txt"}
    )
    assert response.status_code == 400
    assert response.json() == {
        "code": "invalid_request",
        "message": "Unsupported file type for video stream: .txt",
        "httpStatus": 400,
    }


@pytest.mark.parametrize(
    ("raised", "message"),
    [
        # 源文件不存在 → "文件不存在"
        ("source", "文件不存在"),
        # 生成失败 → "视频流生成失败：…"
        ("generation", "视频流生成失败：boom"),
    ],
)
def test_blobs_playback_service_errors_take_envelope_default_code(
    app_parts: tuple[Any, Path, Path], monkeypatch: Any, raised: str, message: str
) -> None:
    """服务层两个 404 经 **asset-center 信封** ⇒ 404 的**缺省码** `entity_not_found`，
    **不是**媒体-3 那条自立的 `FILE_NOT_FOUND` /
    `VIDEO_STREAM_GENERATION_FAILED`。

    改坏：给它补一个媒体-3 那种码 → 与预期出网体不符，红（这是"信封是
    asset-center 那一个、不是仓库通用那一个"的判据）。
    """
    from canvas.video_stream_service import (
        VideoStreamGenerationFailedError,
        VideoStream,
        VideoStreamSourceNotFoundError,
    )

    client, root, _ = app_parts
    _ensure_library(client)
    (root / ASSETS).mkdir(parents=True, exist_ok=True)
    (root / ASSETS / "v.mp4").write_bytes(b"x")

    async def boom(*args: Any, **kwargs: Any) -> Path:
        if raised == "source":
            raise VideoStreamSourceNotFoundError()
        raise VideoStreamGenerationFailedError("boom")

    monkeypatch.setattr(
        VideoStream, "get_video_playback_for_absolute_path", boom
    )
    response = client.get(
        "/api/asset-center/blobs/playback", params={"blobPath": "attachments/v.mp4"}
    )
    assert response.status_code == 404
    assert response.json() == {
        "code": "entity_not_found",
        "message": message,
        "httpStatus": 404,
    }


# ── 三条共有的信封形状 ───────────────────────────────────────


def test_all_error_bodies_are_three_keys(
    app_parts: tuple[Any, Path, Path]
) -> None:
    """★ 三条的**一切**错误都走 asset-center 信封（三键）——不是仓库其他边界的
    两键 `{code, message}`。

    改坏：把某一条改回 `_bad_request`（两键）→ 这一格红。
    """
    client, _, _ = app_parts
    for response in (
        client.get("/api/asset-center/blobs/preview"),
        client.get("/api/asset-center/blobs/playback"),
        client.get("/api/asset-center/attachments/ghost/playback"),
    ):
        assert response.status_code in (400, 404)
        assert sorted(response.json()) == ["code", "httpStatus", "message"]
