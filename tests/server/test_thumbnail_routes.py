"""缩略图路由（`src/server/routers/thumbnail.py`）的行为契约。

本文件覆盖四块：

- **成功出网**：200/206 的内容类型为 `image/jpeg`，四个缓存头与 `Accept-Ranges`
  齐全；条件请求（304 摘掉 Content-Type；412 回 JSON 体、类型仍为 `image/jpeg`）、
  Range（206 / 416）、HEAD 回退、缓存文件扩展名不影响类型。
- **六种拒绝**：坏转义 400、路径越界 400、文件不存在 404、类型不收 400、
  生成忙 503（带 `Retry-After`、无 `code` 键）、生成不出来 404。
- **请求参数**：`w` 宽度解析（空值/非法值/越界/重复参数的边界）、`force` 只认
  字符串 "1"、路径取整条原始相对路径而不是路由捕获段。
- **端到端**：真 ffmpeg 抽帧出真 JPEG；没配 ffmpeg 时明确报错且不退占位图。

夹具装配：`client` 用 `create_app` 建整应用，路由已经在 `app.py` 接线——
`thumbnail_router` 那一行没了，这里会红（#32）。因此本文件既管路体，也管这条接线。
真实抽帧那条依赖 ffmpeg，工具不可用时 skip。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from canvas.thumbnail_service import (
    PLACEHOLDER_FILE_NAME,
    ThumbnailBusyError,
    ThumbnailGenerationFailedError,
    get_thumbnail_service,
)
from server.app import create_app
from server.routers import thumbnail
from server.routers.thumbnail import (
    BUSY_STATUS_CODE,
    FFMPEG_UNAVAILABLE_CODE,
    FILE_NOT_FOUND_CODE,
    FILE_NOT_FOUND_MESSAGE,
    PATH_TRAVERSAL_CODE,
    PATH_TRAVERSAL_MESSAGE,
    RETRY_AFTER_VALUE,
    THUMBNAIL_GENERATION_FAILED_CODE,
    THUMBNAIL_UNSUPPORTED_TYPE_CODE,
)

# ⚠️ 跨目录借测试助手（`tests/canvas/media_probe_support.py`）：本仓库 `tests/` 下
# **没有 conftest.py**，两个目录的测试文件互不可见。挂一行 `sys.path` 比各自再写一份
# "造素材 + 读 JPEG 头" 省事，也避免两份实现各自漂移（重复代码超过三行必须抽取）。
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "canvas"))

from media_probe_support import (  # noqa: E402
    hide_bundled_tools,
    make_test_video,
    read_jpeg_size,
    require_ffmpeg,
)

# 送进路由的"缩略图"字节：**故意不是真 JPEG**——这一组测的是出网形状
# （状态码 / 头 / 字节数），不是解码。真 JPEG 由最后一条端到端用例覆盖。
SEEDED_THUMBNAIL_BYTES = b"\xff\xd8\xff\xe0thumbnail-seeded-bytes\xff\xd9"

# 1x1 PNG 的字节，用于"图片类型不收"的用例。
PNG_BYTES = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
    "890000000a49444154789c6360000002000100ffff03000006000557bfabd400"
    "00000049454e44ae426082"
)

# 越界那一格要**编码过的** `..`：httpx 会在发请求前把裸 `..` 规范化掉，
# 所以路径里的点用 `%2e` 编码。
TRAVERSAL_PATH = "/api/thumbnail/%2e%2e/outside/secret.mp4"


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """真工作区：`<ws>/canvas.json` 的父目录就是工作区根。"""
    ws = tmp_path / "workspace"
    (ws / "media").mkdir(parents=True)
    # 扩展名对、内容不对：走得到 ffmpeg 那一步（用来测"没配 ffmpeg"的状态）。
    (ws / "media" / "clip.mp4").write_bytes(b"not really an mp4")
    # 扩展名不对的两格：文本与图片。
    (ws / "media" / "note.txt").write_text("hello", encoding="utf-8")
    (ws / "media" / "picture.png").write_bytes(PNG_BYTES)
    return ws


@pytest.fixture
def client(workspace: Path):
    app = create_app(workspace / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


def _service_for(client: TestClient):
    """这条路由**实际会用到的那个**服务实例（同一把 realpath 钥匙）。"""
    return get_thumbnail_service(
        Path(str(client.app.state.canvas_service.workspace_dir))
    )


def _stub_service(monkeypatch, client: TestClient, handler):
    """换掉服务实例的 `get_thumbnail`，并把每次调用的参数记下来。

    Why 打这一层桩而不是打 ffmpeg：要钉的是**路由层的六种映射**（哪个异常 → 哪个
    状态码/体/头）。桩打在服务门口，映射看不见的活（真抽帧）留给端到端用例。
    """
    service = _service_for(client)
    calls: list[tuple[str, int | None, bool]] = []

    async def fake_get_thumbnail(
        rel_path: str, width: int | None = None, force: bool = False
    ) -> Path:
        calls.append((rel_path, width, force))
        return await handler(rel_path, width, force)

    monkeypatch.setattr(service, "get_thumbnail", fake_get_thumbnail)
    return calls


def _seed(client: TestClient, name: str, payload: bytes = SEEDED_THUMBNAIL_BYTES) -> Path:
    """在缓存目录的**真实位置**（`.stardust/.thumbnails/`）放一个文件当"生成结果"。"""
    thumb_dir = Path(str(client.app.state.canvas_service.workspace_dir))
    thumb_dir = thumb_dir / ".stardust" / ".thumbnails"
    thumb_dir.mkdir(parents=True, exist_ok=True)
    seeded = thumb_dir / name
    seeded.write_bytes(payload)
    return seeded


# ── 200 与出网形状 ──────────────────────────────────────────────────


def test_成功_字节头与缓存四件套(client: TestClient, monkeypatch) -> None:
    """成功出网：内容类型 `image/jpeg`，缓存头、`Accept-Ranges` 与条件请求齐备。

    这套静态文件语义（条件请求 → Range → 四个缓存头 → `Accept-Ranges`）与
    `/files/` 路由相同，所以这里断言的形状与 `test_media_files_routes.py` 一致。
    """
    seeded = _seed(client, "a.jpg")
    _stub_service(monkeypatch, client, _immediately(seeded))

    response = client.get("/api/thumbnail/media/clip.mp4")

    assert response.status_code == 200
    assert response.content == SEEDED_THUMBNAIL_BYTES
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["content-length"] == str(len(SEEDED_THUMBNAIL_BYTES))
    assert response.headers["cache-control"] == "public, max-age=0"
    assert response.headers["accept-ranges"] == "bytes"
    assert response.headers["etag"].startswith('W/"')
    assert "last-modified" in response.headers


def test_工作区缓存键查询被忽略_不404也不落warning(
    client: TestClient, monkeypatch, caplog: pytest.LogCaptureFixture
) -> None:
    """P-131b：前端给缩略图 URL 加 `?workspace=<当前工作区目录>` 当浏览器缓存键。

    本路由只认 `raw_path`（`decode_thumbnail_path`）与 `w` / `force` 两个查询键；
    额外查询键不参与解析、也不落 warning。路径仍按**同一个** `canvas_service`
    的 `workspace_dir` 解析（与 `GET /api/workspace` 用同一个工作区根）。
    """
    seeded = _seed(client, "a.jpg")
    _stub_service(monkeypatch, client, _immediately(seeded))

    with caplog.at_level("WARNING"):
        response = client.get(
            "/api/thumbnail/media/clip.mp4?workspace=D%3A%5Cws%5C%E7%AC%AC%E4%B8%80%E6%A0%BC"
        )

    assert response.status_code == 200
    assert response.content == SEEDED_THUMBNAIL_BYTES
    assert response.headers["content-type"] == "image/jpeg"
    assert not any("workspace" in record.message.lower() for record in caplog.records)


def test_成功_缓存文件名不是jpg也按image_jpeg发(client: TestClient, monkeypatch) -> None:
    """出网前统一把 Content-Type 覆盖为 `image/jpeg`，与缓存文件的实际扩展名无关。

    所以缓存文件叫什么扩展名都不影响出网内容类型——这一格钉的就是这条规则。
    """
    seeded = _seed(client, "cache-entry.bin")
    _stub_service(monkeypatch, client, _immediately(seeded))

    response = client.get("/api/thumbnail/media/clip.mp4")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"


def test_条件命中_304_且没有content_type(client: TestClient, monkeypatch) -> None:
    """条件命中：304，显式摘掉 Content-Type，体为空。"""
    seeded = _seed(client, "b.jpg")
    _stub_service(monkeypatch, client, _immediately(seeded))

    first = client.get("/api/thumbnail/media/clip.mp4")
    response = client.get(
        "/api/thumbnail/media/clip.mp4", headers={"if-none-match": first.headers["etag"]}
    )

    assert response.status_code == 304
    assert response.content == b""
    assert "content-type" not in response.headers
    assert response.headers["etag"] == first.headers["etag"]
    assert response.headers["cache-control"] == "public, max-age=0"


def test_条件不符_412_体是JSON但内容类型仍是image_jpeg(client: TestClient, monkeypatch) -> None:
    """条件不符：412，JSON 体但内容类型仍是 `image/jpeg`。

    成因是两条规则叠加：① 412 分支先产出 `application/json; charset=utf-8` 的
    JSON 错误体；② 缩略图路由在非 304 响应上统一把 Content-Type 覆盖为
    `image/jpeg` ⇒ "JSON 体 + image/jpeg 类型"。这不是本实现另造的形状。
    """
    seeded = _seed(client, "c.jpg")
    _stub_service(monkeypatch, client, _immediately(seeded))

    response = client.get(
        "/api/thumbnail/media/clip.mp4", headers={"if-match": '"not-the-etag"'}
    )

    assert response.status_code == 412
    assert response.headers["content-type"] == "image/jpeg"
    assert response.json()["code"] == "PRECONDITION_FAILED"


def test_重复头_共享实现里合并_304(client: TestClient, monkeypatch) -> None:
    """★ 第三条路：缩略图这条路由**没有**自己的合并代码——它靠共享实现
    （`media_files._merge_duplicate_headers`，在 `_serve_static_file` 的第一句）。

    重复 `If-None-Match`（不符 + 相符）→ 并成一条 ⇒ 命中 ⇒ **304**。判据与
    `test_media_files_conditional.py::test_重复IfNoneMatch_并成一条后命中_304` 相同。
    **牙齿**：若合并只在单条路由里做 → 这一格变 **200**。
    """
    seeded = _seed(client, "dup-header.jpg")
    _stub_service(monkeypatch, client, _immediately(seeded))

    first = client.get("/api/thumbnail/media/clip.mp4")
    response = client.get(
        "/api/thumbnail/media/clip.mp4",
        headers=[("if-none-match", '"nope"'), ("if-none-match", first.headers["etag"])],
    )

    assert response.status_code == 304
    assert response.content == b""
    assert "content-type" not in response.headers


def test_Range_206_按段回(client: TestClient, monkeypatch) -> None:
    seeded = _seed(client, "d.jpg")
    _stub_service(monkeypatch, client, _immediately(seeded))

    response = client.get(
        "/api/thumbnail/media/clip.mp4", headers={"range": "bytes=0-3"}
    )

    assert response.status_code == 206
    assert response.content == SEEDED_THUMBNAIL_BYTES[:4]
    assert response.headers["content-range"] == f"bytes 0-3/{len(SEEDED_THUMBNAIL_BYTES)}"
    assert response.headers["content-type"] == "image/jpeg"


def test_Range不可满足_416_带content_range(client: TestClient, monkeypatch) -> None:
    seeded = _seed(client, "e.jpg")
    _stub_service(monkeypatch, client, _immediately(seeded))

    response = client.get(
        "/api/thumbnail/media/clip.mp4", headers={"range": "bytes=999999-"}
    )

    assert response.status_code == 416
    assert response.headers["content-range"] == f"bytes */{len(SEEDED_THUMBNAIL_BYTES)}"
    assert response.headers["content-type"] == "image/jpeg"


def test_HEAD_头一样体为空(client: TestClient, monkeypatch) -> None:
    """HEAD 回退到 GET 同一处理链：头一致，体在出网层被摘掉。"""
    seeded = _seed(client, "f.jpg")
    _stub_service(monkeypatch, client, _immediately(seeded))

    from_get = client.get("/api/thumbnail/media/clip.mp4")
    response = client.head("/api/thumbnail/media/clip.mp4")

    assert response.status_code == 200
    assert response.content == b""
    for name in ("content-type", "content-length", "cache-control", "etag", "accept-ranges"):
        assert response.headers[name] == from_get.headers[name]


# ── 六种拒绝 ────────────────────────────────────────────────────────


def test_坏转义_400(client: TestClient) -> None:
    """坏转义：400，`{code: MALFORMED_URL_ENCODING}`。

    **只有 raw_path 拦得住**——Starlette 已经把路径解过一遍，解码失败只在这里可见。
    """
    response = client.get("/api/thumbnail/%zz")

    assert response.status_code == 400
    assert response.json() == {
        "code": "MALFORMED_URL_ENCODING",
        "message": "Malformed URL encoding",
    }


def test_越界_400_Path_traversal_detected(client: TestClient) -> None:
    response = client.get(TRAVERSAL_PATH)

    assert response.status_code == 400
    assert response.json() == {
        "code": PATH_TRAVERSAL_CODE,
        "message": PATH_TRAVERSAL_MESSAGE,
    }


def test_文件不在_404_File_not_found(client: TestClient) -> None:
    """文件不存在：404，`{code: FILE_NOT_FOUND}`。

    Why 用真服务（不打桩）：这一格要走的正是"stat 失败 → 404"那条路。
    """
    response = client.get("/api/thumbnail/media/missing.mp4")

    assert response.status_code == 404
    assert response.json() == {
        "code": FILE_NOT_FOUND_CODE,
        "message": FILE_NOT_FOUND_MESSAGE,
    }


def test_类型不收_400_句子里带扩展名(client: TestClient) -> None:
    r"""类型不收：400，句子里带原始扩展名。"""
    response = client.get("/api/thumbnail/media/note.txt")

    assert response.status_code == 400
    assert response.json() == {
        "code": THUMBNAIL_UNSUPPORTED_TYPE_CODE,
        "message": "Unsupported file type for thumbnail: .txt",
    }


def test_图片也不走这条路由(client: TestClient) -> None:
    """★ 关键格：`.png` **不是**这条路由的输入。

    本路由的类型表只把 video/audio 认作可出缩略图，图片走的是 `/files/` 或
    asset preview —— 少这一条，很容易顺手给图片开个后门。
    """
    response = client.get("/api/thumbnail/media/picture.png")

    assert response.status_code == 400
    assert response.json()["message"] == "Unsupported file type for thumbnail: .png"


def test_忙_503_体逐字且带Retry_After(client: TestClient, monkeypatch) -> None:
    """忙：503，体为固定形状并带 `Retry-After`。

    体由控制器直接写出，**没有** `code` 键——这是本路由唯一不套
    `{code, message}` 契约的错误响应。
    """
    _stub_service(monkeypatch, client, _raise(ThumbnailBusyError()))

    response = client.get("/api/thumbnail/media/clip.mp4")

    assert response.status_code == BUSY_STATUS_CODE == 503
    assert response.headers["retry-after"] == RETRY_AFTER_VALUE == "2"
    assert response.json() == {
        "statusCode": 503,
        "message": "缩略图生成繁忙，请重试",
    }
    assert "code" not in response.json()


def test_生成不出来_404(client: TestClient, monkeypatch) -> None:
    """生成不出来：404，`{code: THUMBNAIL_GENERATION_FAILED}`。"""
    _stub_service(monkeypatch, client, _raise(ThumbnailGenerationFailedError()))

    response = client.get("/api/thumbnail/media/clip.mp4")

    assert response.status_code == 404
    assert response.json() == {
        "code": THUMBNAIL_GENERATION_FAILED_CODE,
        "message": "生成缩略图失败",
    }


def test_缓存文件消失了_也回404_不静默500(client: TestClient, monkeypatch) -> None:
    """服务回了路径，但落地前文件没了（有人清了缓存目录）——按"生成不出来"回。"""
    missing = Path(str(client.app.state.canvas_service.workspace_dir)) / "gone.jpg"
    _stub_service(monkeypatch, client, _immediately(missing))

    response = client.get("/api/thumbnail/media/clip.mp4")

    assert response.status_code == 404
    assert response.json()["code"] == THUMBNAIL_GENERATION_FAILED_CODE


# ── ffmpeg 没配 / 配了但不在：本实现新增的状态 ─────────────────────


def test_ffmpeg没配_500_句子里有怎么配(client: TestClient, monkeypatch) -> None:
    """★ 没配时**明确报错 + 告诉人改哪个变量**，不退占位图。

    Why 不退占位图：退一张灰图的话，"你没配 ffmpeg"在画布上就与"这段视频抽不出帧"
    分不清——那种问题没人查得出来（#7）。
    ⚠️ 随包那份会兜底 ⇒ `delenv` 单独造不出"没配"，要连兜底一起藏。
    """
    hide_bundled_tools(monkeypatch)
    monkeypatch.delenv("FFMPEG_PATH", raising=False)
    response = client.get("/api/thumbnail/media/clip.mp4")

    assert response.status_code == 500
    body = response.json()
    assert body["code"] == FFMPEG_UNAVAILABLE_CODE
    assert "FFMPEG_PATH" in body["message"]
    # 而且**没有**留下占位图给别人误认成"这就是缩略图"。
    cache_dir = Path(str(client.app.state.canvas_service.workspace_dir)) / ".stardust" / ".thumbnails"
    placeholders = list(cache_dir.glob("*.jpg")) if cache_dir.exists() else []
    assert placeholders == []


def test_ffmpeg没配_占位图早在缓存里_也回500(
    client: TestClient, monkeypatch
) -> None:
    """★ 同上的**盲区格**：`_placeholder.jpg` 已经躺在缓存里时也得是 500。

    占位图缓存不是这一格的出口：工具不在的错误在生成链上先于占位图查找抛出，
    所以"曾经跑过 ffmpeg、后来配置丢了"的部署不会安安静静拿到一张灰图，
    而是看到"你得设 `FFMPEG_PATH`"。这条钉死：缓存里有占位图也**不许**拿它交差。
    """
    hide_bundled_tools(monkeypatch)
    monkeypatch.delenv("FFMPEG_PATH", raising=False)
    _seed(client, PLACEHOLDER_FILE_NAME, b"a cached gray placeholder")

    response = client.get("/api/thumbnail/media/clip.mp4")

    assert response.status_code == 500
    assert response.json()["code"] == FFMPEG_UNAVAILABLE_CODE
    assert "FFMPEG_PATH" in response.json()["message"]


def test_ffmpeg指向不存在_500_路径与变量都在句子里(
    client: TestClient, monkeypatch, tmp_path: Path
) -> None:
    """配了但指到空处 ⇒ 500，报路径 + 变量名。

    ★ 这一格同时钉 env 优先级：随包那份就在旁边，但配了就走配的那个（不悄悄回落），
    所以出网是"找不到你配的那份"，不是"用了兜底那份"。
    """
    monkeypatch.setenv("FFMPEG_PATH", str(tmp_path / "no-such-ffmpeg.exe"))
    response = client.get("/api/thumbnail/media/clip.mp4")

    assert response.status_code == 500
    message = response.json()["message"]
    assert str(tmp_path / "no-such-ffmpeg.exe") in message
    assert "FFMPEG_PATH" in message


# ── 查询参数：`w` 与 `force` ─────────────────────────────────────────


@pytest.mark.parametrize(
    ("query", "expected_width"),
    [
        ("", None),  # 没给 w → 原尺寸
        ("?w=160", 160),
        ("?w=", None),  # 空串是假的（解析前先判真值）
        ("?w=abc", 1),  # 解析结果为 0 → 抬到下限 1
        ("?w=0", 1),
        ("?w=99999", 2048),  # 上限 2048
        ("?w=1&w=2", 1),  # 重复参数取第一条（"1"）
        ("?w=200&force=1", 200),
    ],
)
def test_宽度解析_逐格(
    client: TestClient, monkeypatch, query: str, expected_width: int | None
) -> None:
    """宽度解析：有值才解析，结果夹在 1..2048 之间；没值则交给服务决定。"""
    seeded = _seed(client, f"w{expected_width}.jpg")
    calls = _stub_service(monkeypatch, client, _immediately(seeded))

    response = client.get(f"/api/thumbnail/media/clip.mp4{query}")

    assert response.status_code == 200
    assert calls == [("media/clip.mp4", expected_width, "force=1" in query)]


@pytest.mark.parametrize(
    ("query", "expected_force"),
    [
        ("", False),
        ("?force=1", True),
        ("?force=true", False),  # **严格相等**：只认字符串 "1"
        ("?force=0", False),
        ("?force=01", False),
        ("?force=1&force=1", False),  # 重复参数成数组，不等于字符串 "1"
    ],
)
def test_强制重生成_只认字符串1(
    client: TestClient, monkeypatch, query: str, expected_force: bool
) -> None:
    seeded = _seed(client, "force.jpg")
    calls = _stub_service(monkeypatch, client, _immediately(seeded))

    response = client.get(f"/api/thumbnail/media/clip.mp4{query}")

    assert response.status_code == 200
    assert calls == [("media/clip.mp4", None, expected_force)]


def test_路径参数_是整条原始路径而不是路由捕获段(client: TestClient, monkeypatch) -> None:
    """本路由取的是请求的原始路径，路由捕获组一次没用过。

    多段路径 + 转义过的中文名一起走一遍，证明"喂给服务的确实是从 raw_path 解出来的
    整条相对路径"（路由捕获段在框架里是**数组**，拿它拼就错了）。
    """
    seeded = _seed(client, "path.jpg")
    calls = _stub_service(monkeypatch, client, _immediately(seeded))

    response = client.get("/api/thumbnail/media/%E4%B8%AD%E6%96%87%20%E5%90%8D.mp4")

    assert response.status_code == 200
    assert calls == [("media/中文 名.mp4", None, False)]


# ── 端到端：真 ffmpeg 出一张真 JPEG（没配 FFMPEG_PATH 就 skip）─────────


def test_真ffmpeg_端到端出真缩略图且第二回命中缓存(
    client: TestClient, workspace: Path
) -> None:
    """★ 端到端：造一段真视频 → 真抽帧 → 验尺寸与格式。

    尺寸**不是**问 ffprobe：`read_jpeg_size` 是纯 Python 按 ITU-T T.81 解出来的
    （拿被测工具的兄弟工具去验被测工具，两者一起错就一起看不见）。
    """
    require_ffmpeg()
    video = make_test_video(workspace / "media" / "real.mp4")
    assert video.stat().st_size > 0

    first = client.get("/api/thumbnail/media/real.mp4?w=160")

    assert first.status_code == 200
    assert first.headers["content-type"] == "image/jpeg"
    assert first.content.startswith(b"\xff\xd8")
    assert read_jpeg_size(first.content) == (160, 120)

    # 缓存命中：同一路径再来一次，字节完全一致，且没有第二个缓存条目。
    second = client.get("/api/thumbnail/media/real.mp4?w=160")
    assert second.status_code == 200
    assert second.content == first.content

    cache_dir = workspace / ".stardust" / ".thumbnails"
    assert len(list(cache_dir.iterdir())) == 1


def _immediately(path: Path):
    """把一个现成的路径包成"服务立刻返回它"的异步结果。"""

    async def handler(rel_path: str, width: int | None, force: bool) -> Path:  # noqa: ARG001
        return path

    return handler


def _raise(error: Exception):
    """把一个异常包成"服务立刻抛它"的异步结果。"""

    async def handler(rel_path: str, width: int | None, force: bool) -> Path:  # noqa: ARG001
        raise error

    return handler
