"""`GET /api/local-video-thumbnail`（**我方新增**，`files_read.serve_local_video_thumbnail`）。

判据全部从产品源码来（`server/routers/files_read.py`）：

- 先过 `_validate_absolute_local_path`（D-10 加固）：绝对路径、无控制字符、拒 UNC、
  **拒盘符相对 `C:foo`**、**拒 `.` / `..` 段**、拒 ADS 冒号/保留设备名/尾点尾空格；
- `path` 必须在 `dir` 内（盘符相等 → `dir` 存在且是目录 → realpath/commonpath 包含判）。
  三类越界（dir 外 / 含 `..` / 跨盘或盘符不符）都回 **400 `PATH_OUT_OF_ROOT`**，
  而且**包含判先于对 `path` 的 stat**（`dir` 外的路径不该暴露“在不在”）；
- 不在 → **404 `FILE_NOT_FOUND`（有体）**；非视频 → **400 `THUMBNAIL_UNSUPPORTED_TYPE`**；
- `w` 走 `parse_blob_preview_width`（缺省 512，夹 1…2048），随后协调器那道闸是
  **16…2048** —— 所以 `w=1` → **400 `THUMBNAIL_WIDTH_OUT_OF_RANGE`**；
- 成功 → 真 ffmpeg 抽帧，`image/jpeg` 字节（`THUMBNAIL_CONTENT_TYPE`）。

真跑那一条用 `tests/canvas/media_probe_support`：没有 ffmpeg 的环境 `skip`，
不把“机器没装工具”记成红（与 `tests/server/test_thumbnail_routes.py` 同一条口径）。
"""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from httpx import Response

from server.app import create_app
from server.routers.files_read import (
    DIR_QUERY_REQUIRED_CODE,
    FILE_NOT_FOUND_CODE,
    PATH_OUT_OF_ROOT_CODE,
    PATH_OUT_OF_ROOT_MESSAGE,
    PATH_QUERY_REQUIRED_CODE,
    THUMBNAIL_UNSUPPORTED_TYPE_CODE,
    THUMBNAIL_WIDTH_OUT_OF_RANGE_CODE,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "canvas"))

from media_probe_support import (  # noqa: E402
    make_test_video,
    read_jpeg_size,
    require_ffmpeg,
)

ROUTE = "/api/local-video-thumbnail"
TARGET_WIDTH = 160
#: 素材是 320x240（`media_probe_support.TEST_VIDEO_SIZE`）⇒ 缩到宽 160 后高 120。
EXPECTED_SIZE = (160, 120)


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "workspace"
    ws.mkdir()
    return ws


@pytest.fixture
def root(workspace: Path) -> Path:
    """`dir`：调用方给的允许根（本口不做项目白名单，见产品 docstring）。"""
    directory = workspace / "projects" / "clips"
    directory.mkdir(parents=True)
    return directory


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    directory = tmp_path / "outside"
    directory.mkdir()
    return directory


@pytest.fixture
def client(workspace: Path) -> Iterator[TestClient]:
    app = create_app(workspace / "canvas.json")
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


def _get(
    client: TestClient,
    *,
    path: object = None,
    directory: object = None,
    width: object = None,
) -> Response:
    params: dict[str, str] = {}
    if path is not None:
        params["path"] = str(path)
    if directory is not None:
        params["dir"] = str(directory)
    if width is not None:
        params["w"] = str(width)
    return client.get(ROUTE, params=params)


# ── 成功格：真 ffmpeg 出一张真 JPEG ─────────────────────────────────


def test_合法视频_200_真JPEG帧(client: TestClient, root: Path) -> None:
    """★ 端到端：真视频 → 真抽帧 → 宽 160、高 120、`image/jpeg`。"""
    require_ffmpeg()
    video = make_test_video(root / "clip.mp4")

    response = _get(client, path=video, directory=root, width=TARGET_WIDTH)

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["cache-control"] == "public, max-age=0"
    assert response.content.startswith(b"\xff\xd8")  # JPEG SOI
    assert read_jpeg_size(response.content) == EXPECTED_SIZE


# ── 三类越界：都回 400 PATH_OUT_OF_ROOT ─────────────────────────────


def test_绝对路径在dir外_400_PATH_OUT_OF_ROOT(
    client: TestClient, root: Path, outside: Path
) -> None:
    """① 文件**真实存在**、但在 `dir` 外 —— 仍然拒（包含判先于 stat）。"""
    video = outside / "clip.mp4"
    video.write_bytes(b"not really an mp4")

    response = _get(client, path=video, directory=root)

    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": PATH_OUT_OF_ROOT_CODE,
        "message": PATH_OUT_OF_ROOT_MESSAGE,
    }


def test_路径含上级段_400_PATH_OUT_OF_ROOT(
    client: TestClient, root: Path, outside: Path
) -> None:
    """② 字面含 `..` 段：入口就拒，不先 normpath（normpath 会把越界吃掉）。"""
    (outside / "clip.mp4").write_bytes(b"not really an mp4")
    raw_path = str(root / ".." / "outside" / "clip.mp4")

    response = _get(client, path=raw_path, directory=root)

    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": PATH_OUT_OF_ROOT_CODE,
        "message": PATH_OUT_OF_ROOT_MESSAGE,
    }


@pytest.mark.skipif(os.name != "nt", reason="盘符是 Windows 概念")
def test_跨盘路径_400_PATH_OUT_OF_ROOT(client: TestClient, root: Path) -> None:
    """③ 盘符不符：先按盘符判一次（比 commonpath 的 ValueError 更好读）。"""
    current_drive = os.path.splitdrive(str(root))[0].upper()
    other_drive = "Z:" if current_drive != "Z:" else "Y:"

    response = _get(client, path=f"{other_drive}\\outside\\clip.mp4", directory=root)

    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": PATH_OUT_OF_ROOT_CODE,
        "message": PATH_OUT_OF_ROOT_MESSAGE,
    }


@pytest.mark.skipif(os.name != "nt", reason="盘符相对是 Windows 概念")
def test_盘符相对路径_400_PATH_OUT_OF_ROOT(client: TestClient, root: Path) -> None:
    """D-10：`C:foo` 不是“奇怪的文件名”，它把路径锚到盘符相对面。"""
    response = _get(client, path="C:clip.mp4", directory=root)

    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": PATH_OUT_OF_ROOT_CODE,
        "message": PATH_OUT_OF_ROOT_MESSAGE,
    }


# ── 其余拒绝格 ────────────────────────────────────────────────────


def test_非视频_400_THUMBNAIL_UNSUPPORTED_TYPE(
    client: TestClient, root: Path
) -> None:
    note = root / "note.txt"
    note.write_bytes(b"plain text")

    response = _get(client, path=note, directory=root, width=TARGET_WIDTH)

    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": THUMBNAIL_UNSUPPORTED_TYPE_CODE,
        "message": "Unsupported file type for thumbnail: .txt",
    }


def test_缺path参数_400(client: TestClient, root: Path) -> None:
    response = _get(client, directory=root, width=TARGET_WIDTH)

    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": PATH_QUERY_REQUIRED_CODE,
        "message": "path query parameter is required",
    }


def test_缺dir参数_400(client: TestClient, root: Path) -> None:
    response = _get(client, path=root / "clip.mp4", width=TARGET_WIDTH)

    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": DIR_QUERY_REQUIRED_CODE,
        "message": "dir query parameter is required",
    }


def test_文件不在_404_FILE_NOT_FOUND(client: TestClient, root: Path) -> None:
    response = _get(client, path=root / "missing.mp4", directory=root, width=TARGET_WIDTH)

    assert response.status_code == 404, response.text
    assert response.json() == {
        "code": FILE_NOT_FOUND_CODE,
        "message": "文件不存在",
    }


def test_w为1_400_THUMBNAIL_WIDTH_OUT_OF_RANGE(
    client: TestClient, root: Path
) -> None:
    """控制器夹到 `[1,2048]` 之后，协调器的闸是 `[16,2048]` —— `w=1` 落在两闸之间。

    宽度闸在 ffmpeg 之前，文件内容不需要是真视频（扩展名是 `.mp4` 即可）。
    """
    (root / "clip.mp4").write_bytes(b"not really an mp4")

    response = _get(client, path=root / "clip.mp4", directory=root, width=1)

    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": THUMBNAIL_WIDTH_OUT_OF_RANGE_CODE,
        "message": "Width must be between 16 and 2048",
    }
