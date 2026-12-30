"""缩略图宽度链：**四条图片读路由**的 `?w=` 矩阵。

## 判据从哪来（源码，不靠猜）

- `canvas/image_thumbnail_service.py` 的 `ImageThumbnail.get`：
  `1…2048` 宽度闸；**只缩不放**（源宽 ≤ 目标宽 → 回 `None`，路由发原字节）；
  解码失败回 `None`（路由发原字节）；输出格式按源扩展名（png→PNG、jpg/jpeg→JPEG、
  webp→WEBP，表外→JPEG）。`parse_image_thumbnail_width` 对 `w=abc` 回 `None`。
- `server/routers/media_files.py` 的 `_serve_image_thumbnail`：缩略图文件经
  `_serve_static_file` 出网 ⇒ `Cache-Control: public, max-age=0` ＋ ETag / Range。
- 四条调用点：`files_read.serve_local_file`（`/api/local-file`）、
  `files_by_id.serve_asset_file_by_id`（`/files/id/{assetId}`）、
  `media_files.serve_workspace_file`（`/files/{path}`）、
  `asset_center.serve_entity_cover`（`/api/asset-center/entities/{id}/cover`）。

## 这一族钉什么

每条路由都过四格：**真图被缩**（宽／比例／`Content-Type`／`Cache-Control`／
字节≠原图）／**`w ≥ 源宽` 回原字节**（含 `w=9999` 被夹到 2048 后仍不放大）／
**`w=abc` 回原字节**／**非图带 `w` 回原字节**。

⚠️ asset-center 封面的“非图”格是**非图字节 + `.png` 扩展名**：写口
（`validate_cover_metadata`）只按扩展名拒非图（400 `attachment_format_unsupported`
"Entity cover must be an image"），所以拿 `.txt` 当封面**建不出实体**。真正的非图格
落在路由层的 Pillow 解码失败回退上——这是该口唯一走得到的分支。

改坏了会怎么红：删掉四条调用点里的任意一条 `_serve_image_thumbnail` ⇒ 该路由的
“真图被缩”格回原字节（宽度 400 ≠ 100）当场红；把“只缩不放”改回 sharp 式放大 ⇒
“`w ≥ 源宽`”格字节改变、红；把 `w=abc` 当成 `1` 处理 ⇒ 那张图会被缩成 1px、红。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response

from server.app import create_app
from server.routers.asset_center import router as asset_center_router

# 同目录的测试助手（pytest 的 prepend 导入会把 tests/server 放进 sys.path）。
from thumbnail_test_support import make_png_bytes, read_png_size  # noqa: E402

SOURCE_WIDTH = 400
SOURCE_HEIGHT = 200
TARGET_WIDTH = 100
#: 400:200 缩到宽 100 ⇒ 高 50（`ImageThumbnail._generate` 用 `js_round` 算高）。
TARGET_HEIGHT = 50
NON_IMAGE_PAYLOAD = b"plain text, not an image"
NON_IMAGE_FILENAME = "note.txt"

_IMAGE_CONTENT_TYPE = "image/png"
_CACHE_CONTROL = "public, max-age=0"


@dataclass(frozen=True)
class PreparedRoute:
    """一条路由的现成客户端与两件素材（真图 / 非图）的请求坐标。"""

    client: TestClient
    image_url: str
    non_image_url: str
    image_params: dict[str, str]
    non_image_params: dict[str, str]
    image_bytes: bytes
    non_image_bytes: bytes


@contextmanager
def _files_read_case(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[PreparedRoute]:
    """`GET /api/local-file?path=<绝对路径>&w=`（`files_read.serve_local_file`）。"""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    image = outside / "photo.png"
    image.write_bytes(make_png_bytes(SOURCE_WIDTH, SOURCE_HEIGHT))
    note = outside / NON_IMAGE_FILENAME
    note.write_bytes(NON_IMAGE_PAYLOAD)

    app = create_app(workspace / "canvas.json")
    with TestClient(app, raise_server_exceptions=False) as client:
        yield PreparedRoute(
            client=client,
            image_url="/api/local-file",
            non_image_url="/api/local-file",
            image_params={"path": str(image)},
            non_image_params={"path": str(note)},
            image_bytes=image.read_bytes(),
            non_image_bytes=NON_IMAGE_PAYLOAD,
        )


@contextmanager
def _files_by_id_case(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[PreparedRoute]:
    """`GET /files/id/{assetId}?w=`（`files_by_id.serve_asset_file_by_id`）。"""
    workspace = tmp_path / "workspace"
    media = workspace / "media"
    media.mkdir(parents=True)
    image = media / "photo.png"
    image.write_bytes(make_png_bytes(SOURCE_WIDTH, SOURCE_HEIGHT))
    note = media / NON_IMAGE_FILENAME
    note.write_bytes(NON_IMAGE_PAYLOAD)

    app = create_app(workspace / "canvas.json")
    with TestClient(app, raise_server_exceptions=False) as client:
        # 资产行走真 vault（与 `tests/files_by_id_test.py` 的 `_enroll` 同一条路）。
        vault = client.app.state.canvas_service.vault
        image_id = _enroll(vault, image)
        note_id = _enroll(vault, note)
        yield PreparedRoute(
            client=client,
            image_url=f"/files/id/{image_id}",
            non_image_url=f"/files/id/{note_id}",
            image_params={},
            non_image_params={},
            image_bytes=image.read_bytes(),
            non_image_bytes=NON_IMAGE_PAYLOAD,
        )


@contextmanager
def _media_files_case(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[PreparedRoute]:
    """`GET /files/{工作区相对路径}?w=`（`media_files.serve_workspace_file`）。"""
    workspace = tmp_path / "workspace"
    media = workspace / "media"
    media.mkdir(parents=True)
    (media / "photo.png").write_bytes(make_png_bytes(SOURCE_WIDTH, SOURCE_HEIGHT))
    (media / NON_IMAGE_FILENAME).write_bytes(NON_IMAGE_PAYLOAD)

    app = create_app(workspace / "canvas.json")
    with TestClient(app, raise_server_exceptions=False) as client:
        yield PreparedRoute(
            client=client,
            image_url="/files/media/photo.png",
            non_image_url=f"/files/media/{NON_IMAGE_FILENAME}",
            image_params={},
            non_image_params={},
            image_bytes=(media / "photo.png").read_bytes(),
            non_image_bytes=NON_IMAGE_PAYLOAD,
        )


@contextmanager
def _asset_center_cover_case(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[PreparedRoute]:
    """`GET /api/asset-center/entities/{id}/cover?w=`（`asset_center.serve_entity_cover`）。"""
    app = FastAPI()
    app.include_router(asset_center_router)
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(tmp_path / "root"))
    attachments = tmp_path / "root" / "attachments"
    attachments.mkdir(parents=True)
    image = attachments / "cover.png"
    image.write_bytes(make_png_bytes(SOURCE_WIDTH, SOURCE_HEIGHT))
    # 封面写口只按**扩展名**校验（`validate_cover_metadata`：非图片扩展名 400
    # "Entity cover must be an image"），所以“非图字节 + .png 扩展名”是这条口上
    # 真正走得到的非图格：路由层的 Pillow 解码失败后回原字节。
    note = attachments / "cover-broken.png"
    note.write_bytes(NON_IMAGE_PAYLOAD)

    with TestClient(app, raise_server_exceptions=False) as client:
        image_entity = client.post(
            "/api/asset-center/entities",
            json={
                "type": "custom",
                "name": "image-cover",
                "metadata": {"coverBlobPath": "attachments/cover.png"},
            },
        )
        assert image_entity.status_code == 201, image_entity.text
        text_entity = client.post(
            "/api/asset-center/entities",
            json={
                "type": "custom",
                "name": "text-cover",
                "metadata": {"coverBlobPath": "attachments/cover-broken.png"},
            },
        )
        assert text_entity.status_code == 201, text_entity.text
        yield PreparedRoute(
            client=client,
            image_url=(
                "/api/asset-center/entities/"
                f"{image_entity.json()['entity']['id']}/cover"
            ),
            non_image_url=(
                "/api/asset-center/entities/"
                f"{text_entity.json()['entity']['id']}/cover"
            ),
            image_params={},
            non_image_params={},
            image_bytes=image.read_bytes(),
            non_image_bytes=NON_IMAGE_PAYLOAD,
        )


def _enroll(vault: object, absolute: Path) -> str:
    outcome = vault.enroll_asset(absolute)  # type: ignore[attr-defined]
    assert outcome.kind == "enrolled", outcome
    return str(outcome.record["id"])


_CASES: tuple[Callable[..., Iterator[PreparedRoute]], ...] = (
    _files_read_case,
    _files_by_id_case,
    _media_files_case,
    _asset_center_cover_case,
)


@pytest.fixture(params=_CASES, ids=lambda case: case.__name__)
def route(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[PreparedRoute]:
    """四条路由各起一份真 app；用例体只关心“这条路由的请求坐标”。"""
    with request.param(tmp_path, monkeypatch) as prepared:  # type: ignore[misc]
        yield prepared


def _get(route: PreparedRoute, *, image: bool, width: str) -> Response:
    url = route.image_url if image else route.non_image_url
    params = dict(route.image_params if image else route.non_image_params)
    params["w"] = width
    return route.client.get(url, params=params)


def test_真图带w_返回缩略图(route: PreparedRoute) -> None:
    """真图 → 宽度＝`w`、比例保持、`image/png`、`Cache-Control`、字节≠原图。"""
    response = _get(route, image=True, width=str(TARGET_WIDTH))

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == _IMAGE_CONTENT_TYPE
    assert response.headers["cache-control"] == _CACHE_CONTROL
    assert response.content != route.image_bytes
    assert read_png_size(response.content) == (TARGET_WIDTH, TARGET_HEIGHT)


@pytest.mark.parametrize("width", [str(SOURCE_WIDTH), "9999"])
def test_源图不比目标宽_回原字节(route: PreparedRoute, width: str) -> None:
    """只缩不放：`w == 源宽` 与 `w > 源宽`（含夹到上限 2048）都回原字节。"""
    response = _get(route, image=True, width=width)

    assert response.status_code == 200, response.text
    assert response.content == route.image_bytes
    assert response.headers["content-type"] == _IMAGE_CONTENT_TYPE
    assert response.headers["cache-control"] == _CACHE_CONTROL


def test_w解析不出_回原字节(route: PreparedRoute) -> None:
    """`w=abc` → `parse_image_thumbnail_width` 回 `None`（不悄悄变成 1px 图）。"""
    response = _get(route, image=True, width="abc")

    assert response.status_code == 200, response.text
    assert response.content == route.image_bytes
    assert response.headers["cache-control"] == _CACHE_CONTROL


def test_非图带w_回原字节(route: PreparedRoute) -> None:
    """非图不走缩略图（四条路由都不对它做图像解码），字节完全一致。"""
    response = _get(route, image=False, width=str(TARGET_WIDTH))

    assert response.status_code == 200, response.text
    assert response.content == route.non_image_bytes
    assert response.headers["cache-control"] == _CACHE_CONTROL
