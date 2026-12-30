"""视频流路由（`src/server/routers/video_stream.py`）。

## ★ 这条路由的本体：**边下边播 = Range**

本路由只做三件事：校验 `path` → 解析 `maxHeight` → 交给共享的文件出网实现
（`src/server/routers/media_files.py` 的 `_serve_static_file`：条件请求 → Range →
四个缓存头 → `Accept-Ranges`）。
所以下面这一族用例钉的是**出网形状**，与 `/files/`、`/api/thumbnail/` 两条路**同一形状**
（三条路的尾巴都是同一份 `_serve_static_file`，判据只能有一份）。

## 夹具与接线

`client` fixture 走 `create_app`，路由由 `app.py` 的 `video_stream_router` 挂上。
本文件的用例**也为接线背书**：`app.py` 上 `video_stream_router` 那一行没了，这里会红。
接线判别格另在 `tests/server/test_app_router_wiring.py` 的 video_stream 族。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from canvas.thumbnail_service import ThumbnailBusyError
from canvas.video_stream_service import (
    DEFAULT_MAX_HEIGHT,
    MAX_MAX_HEIGHT,
    MIN_MAX_HEIGHT,
    VIDEO_STREAM_CONTENT_TYPE,
    VideoStreamGenerationFailedError,
    get_video_stream_service,
)
from server.app import create_app
from server.routers import video_stream
from server.routers.media_files import (
    JSON_ERROR_CONTENT_TYPE,
    PRECONDITION_FAILED_CODE,
    PRECONDITION_FAILED_MESSAGE,
    RANGE_NOT_SATISFIABLE_CODE,
    RANGE_NOT_SATISFIABLE_MESSAGE,
)
from server.routers.thumbnail import (
    FFMPEG_UNAVAILABLE_CODE,
    FILE_NOT_FOUND_CODE,
    FILE_NOT_FOUND_MESSAGE,
    PATH_TRAVERSAL_CODE,
    PATH_TRAVERSAL_MESSAGE,
)
from server.routers.video_stream import (
    BUSY_STATUS_CODE,
    PATH_REQUIRED_CODE,
    PATH_REQUIRED_MESSAGE,
    VIDEO_STREAM_BUSY_CODE,
    VIDEO_STREAM_GENERATION_FAILED_CODE,
    VIDEO_STREAM_ROUTE,
    VIDEO_STREAM_UNSUPPORTED_TYPE_CODE,
    VANISHED_MESSAGE_TEMPLATE,
)

# ⚠️ 跨目录借测试助手（`tests/canvas/video_stream_support.py`）：本仓库 `tests/` 下
# **没有 conftest.py**，两个目录的测试文件互不可见。挂一行 `sys.path` 比复制第二份
# "造 h264 素材 + 读 MP4 结构"便宜——复制一份就是两处会各自漂。
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "canvas"))

from media_probe_support import hide_bundled_tools  # noqa: E402
from video_stream_support import make_h264_video, mp4_top_level_boxes  # noqa: E402

# 出网那一族用的"流字节"：**故意不是真 MP4**——测的是状态码/头/字节数，不是解码
# （真 MP4 那格在最后一条用真实 ffmpeg 的用例里）。长度 41，够切 Range，也够看出"少回了字节"。
SEEDED_STREAM_BYTES = b"ftyp-seeded-stream-payload-0123456789abcd"
SEEDED_SIZE = len(SEEDED_STREAM_BYTES)

# 送进服务的相对路径（工作区里那个"能被当视频处理"的名字）。
SOURCE_PATH = "media/clip.mp4"

# 越界那一格：`../` 要**编码过**——httpx 会在发请求前把裸 `..` 规范化掉
# （同类情形见 `tests/server/test_thumbnail_routes.py` 的 `%2e%2e`）。
TRAVERSAL_PATH = "..%2Foutside.mp4"


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """真工作区：`<ws>/canvas.json` 的父目录就是工作区根。

    扩展名对、内容不对的那两个文件是给**真服务**的拒绝那几格用的
    （`.mp4` 走得到 ffmpeg 那一步；`.txt`/`.png` 在扩展名那关就被拦）。
    """
    ws = tmp_path / "workspace"
    (ws / "media").mkdir(parents=True)
    (ws / "media" / "clip.mp4").write_bytes(b"not really an mp4")
    (ws / "media" / "note.txt").write_text("hello", encoding="utf-8")
    (ws / "media" / "picture.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    return ws


@pytest.fixture
def client(workspace: Path):
    app = create_app(workspace / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


def _workspace_of(client: TestClient) -> Path:
    return Path(str(client.app.state.canvas_service.workspace_dir))


def _service_for(client: TestClient):
    """这条路由**实际会用到的那个**服务实例（键与路由内部一致：工作区 realpath）。"""
    return get_video_stream_service(_workspace_of(client))


def _seed(client: TestClient, name: str, payload: bytes = SEEDED_STREAM_BYTES) -> Path:
    """在缓存目录的**真实位置**（`.stardust/.video-streams/`）放一个文件当"生成结果"。"""
    stream_dir = _workspace_of(client) / ".stardust" / ".video-streams"
    stream_dir.mkdir(parents=True, exist_ok=True)
    seeded = stream_dir / name
    seeded.write_bytes(payload)
    return seeded


def _stub_service(monkeypatch, client: TestClient, handler):
    """换掉服务实例的 `get_video_stream`，并把每次调用的参数记下来。

    Why 打这一层桩而不是打 ffmpeg：要钉的是**路由层的映射**（哪个异常 → 哪个
    状态码/体/头，以及 `maxHeight` 传下去的是几）。桩打在服务门口，映射看不见的活
    留给使用真实服务的用例与真实 ffmpeg 那条。
    """
    service = _service_for(client)
    calls: list[tuple[object, int]] = []

    async def fake_get_video_stream(path_value, max_height):  # noqa: ANN001
        calls.append((path_value, max_height))
        return await handler(path_value, max_height)

    monkeypatch.setattr(service, "get_video_stream", fake_get_video_stream)
    return calls


def _immediately(path: Path):
    """把一个现成的路径包成"服务立刻返回它"的异步结果。"""

    async def handler(path_value, max_height):  # noqa: ANN001, ARG001
        return path

    return handler


def _raise(error: Exception):
    """把一个异常包成"服务立刻抛它"的异步结果。"""

    async def handler(path_value, max_height):  # noqa: ANN001, ARG001
        raise error

    return handler


def _url(**query: str) -> str:
    parts = [f"{name}={value}" for name, value in query.items()]
    return f"{VIDEO_STREAM_ROUTE}?{'&'.join(parts)}"


# ── 200 与出网形状 ──────────────────────────────────────────────────


def test_成功_字节与头四件套(client: TestClient, monkeypatch) -> None:
    """成功两格的 `content-type` 是 `video/mp4`，其余出网形状由共享实现给出。

    共享实现那一串（条件请求 → Range → 四个缓存头 → `Accept-Ranges`）与 `/files/`
    是同一份，所以这里断言的形状与 `test_media_files_routes.py` 同族。
    """
    seeded = _seed(client, "a.mp4")
    _stub_service(monkeypatch, client, _immediately(seeded))

    response = client.get(_url(path=SOURCE_PATH))

    assert response.status_code == 200
    assert response.content == SEEDED_STREAM_BYTES
    assert response.headers["content-type"] == VIDEO_STREAM_CONTENT_TYPE == "video/mp4"
    assert response.headers["content-length"] == str(SEEDED_SIZE)
    assert response.headers["accept-ranges"] == "bytes"
    assert response.headers["cache-control"] == "public, max-age=0"
    assert response.headers["etag"].startswith('W/"')
    assert "last-modified" in response.headers


def test_工作区缓存键查询被忽略_不404也不落warning(
    client: TestClient, monkeypatch, caplog: pytest.LogCaptureFixture
) -> None:
    """P-131b：前端给流 URL 加 `&workspace=<当前工作区目录>` 当浏览器缓存键。

    本路由只读 `path` / `maxHeight`；额外查询键不参与解析、不落 warning。
    `path` 仍按同一个 `canvas_service.workspace_dir` 解析（与 `/api/workspace` 一致）。
    """
    seeded = _seed(client, "a.mp4")
    _stub_service(monkeypatch, client, _immediately(seeded))

    with caplog.at_level("WARNING"):
        response = client.get(
            _url(path=SOURCE_PATH)
            + "&workspace=D%3A%5Cws%5C%E7%AC%AC%E4%B8%80%E6%A0%BC"
        )

    assert response.status_code == 200
    assert response.content == SEEDED_STREAM_BYTES
    assert response.headers["content-type"] == VIDEO_STREAM_CONTENT_TYPE
    assert not any("workspace" in record.message.lower() for record in caplog.records)


def test_直接播时源文件是mov_也按video_mp4发(client: TestClient, monkeypatch) -> None:
    """★ **载荷性的一格**：`direct` 模式下发出去的就是**源文件本身**（可能是 `.mov`）。

    按扩展名猜会猜成 `video/quicktime`，而路由先设的是 `video/mp4`，共享出网实现
    只在 Content-Type 为空时才按扩展名补。少这一条，浏览器对同一段字节的处置就换了
    （`video/quicktime` 在部分浏览器上直接不播）。
    """
    source = _workspace_of(client) / "media" / "clip.mov"
    source.write_bytes(SEEDED_STREAM_BYTES)
    _stub_service(monkeypatch, client, _immediately(source))

    response = client.get(_url(path="media/clip.mov"))

    assert response.status_code == 200
    assert response.headers["content-type"] == "video/mp4"


def test_HEAD_头一样体为空(client: TestClient, monkeypatch) -> None:
    """HEAD 复用 GET 的同一处理链（框架的 head→get 回退），体在出网层被摘。

    Why 对视频流单独钉：浏览器**就是**用 HEAD/Range 探路的（"这段多长、能不能分段"），
    HEAD 少一个头，播放器可能就退回整段下载。
    """
    seeded = _seed(client, "f.mp4")
    _stub_service(monkeypatch, client, _immediately(seeded))

    from_get = client.get(_url(path=SOURCE_PATH))
    response = client.head(_url(path=SOURCE_PATH))

    assert response.status_code == 200
    assert response.content == b""
    for name in ("content-type", "content-length", "cache-control", "etag", "accept-ranges"):
        assert response.headers[name] == from_get.headers[name]


# ── ★★ Range：这条路由存在的理由 ────────────────────────────────────


def test_Range_206_带content_range与按段的content_length(
    client: TestClient, monkeypatch
) -> None:
    """★ Range 的核心：`Range: bytes=0-3` → **206 + `Content-Range` + 段长**。

    `Content-Length` 必须是**段的长度**（4），不是整个文件的长度——回错了，
    播放器会一直等剩下的字节（表现为"卡在第 0 秒不动"）。
    """
    seeded = _seed(client, "b.mp4")
    _stub_service(monkeypatch, client, _immediately(seeded))

    response = client.get(_url(path=SOURCE_PATH), headers={"range": "bytes=0-3"})

    assert response.status_code == 206
    assert response.content == SEEDED_STREAM_BYTES[:4]
    assert response.headers["content-range"] == f"bytes 0-3/{SEEDED_SIZE}"
    assert response.headers["content-length"] == "4"
    assert response.headers["content-type"] == "video/mp4"
    assert response.headers["accept-ranges"] == "bytes"


@pytest.mark.parametrize(
    ("header", "expected_status", "expected_content", "expected_range"),
    [
        ("bytes=0-3", 206, SEEDED_STREAM_BYTES[:4], f"bytes 0-3/{SEEDED_SIZE}"),
        ("bytes=10-", 206, SEEDED_STREAM_BYTES[10:], f"bytes 10-{SEEDED_SIZE - 1}/{SEEDED_SIZE}"),
        # 后缀式：最后 8 个字节（播放器拖到结尾时用的就是这个形状）。
        ("bytes=-8", 206, SEEDED_STREAM_BYTES[-8:], f"bytes {SEEDED_SIZE - 8}-{SEEDED_SIZE - 1}/{SEEDED_SIZE}"),
        # ★ 多段：共享出网实现只处理单段，多段**整段回 200**——
        # 不是 206、不是 multipart/byteranges。这一格最容易"顺手做对"成 RFC 全功能。
        ("bytes=0-3,8-11", 200, SEEDED_STREAM_BYTES, None),
    ],
)
def test_Range逐格(
    client: TestClient,
    monkeypatch,
    header: str,
    expected_status: int,
    expected_content: bytes,
    expected_range: str | None,
) -> None:
    """单段 / 开区间 / 后缀 / **多段**。"""
    seeded = _seed(client, "c.mp4")
    _stub_service(monkeypatch, client, _immediately(seeded))

    response = client.get(_url(path=SOURCE_PATH), headers={"range": header})

    assert response.status_code == expected_status
    assert response.content == expected_content
    assert response.headers.get("content-range") == expected_range
    assert response.headers["content-type"] == "video/mp4"


def test_重复Range头_按Node的合并语义判(client: TestClient, monkeypatch) -> None:
    """★ **两个 `Range` 头**：http 层会合并同名头，`range` 按 `", "` 拼接
    （**不是"一律并"**：`if-modified-since` / `if-unmodified-since` 等 18 个名字是
    "第一条胜出"、`cookie` 用 `"; "`、`set-cookie` 保留数组——分档表见
    `src/server/routers/media_files.py` 的 `_merge_duplicate_headers` 与
    `FIRST_INSTANCE_WINS_HEADER_NAMES`）。

    两个头 `Range: bytes=0-3` + `Range: bytes=8-11` 到服务器时合并成
    `"bytes=0-3, bytes=8-11"` ⇒ 是**多段** ⇒ 只处理单段那一支不满足 ⇒ **200 全量**。
    Starlette 的 `Headers.get` 只取**第一条** ⇒ 不先合并就会回 206；
    本路由因此在共享实现的门口先合并同名头，再判 Range。

    四格判据（合并后的串 → 结果）：
    `"bytes=0-3"` → 1 段 → 206；`"bytes=0-3, bytes=8-11"` → 两段 → 200；
    `"bytes=0-3, bytes=4-7"` → **两段**（见③）→ 200；
    `"bytes=0-3, 4-7"` → 相邻两段合成 `0-7` → 一段 → 206。
    """
    seeded = _seed(client, "l.mp4")
    _stub_service(monkeypatch, client, _immediately(seeded))

    single = client.get(_url(path=SOURCE_PATH), headers={"range": "bytes=0-3"})
    apart = client.get(
        _url(path=SOURCE_PATH), headers=[("range", "bytes=0-3"), ("range", "bytes=8-11")]
    )
    adjacent = client.get(
        _url(path=SOURCE_PATH), headers=[("range", "bytes=0-3"), ("range", "bytes=4-7")]
    )
    adjacent_bare = client.get(
        _url(path=SOURCE_PATH), headers=[("range", "bytes=0-3"), ("range", "4-7")]
    )

    # ① 单个头：合并那层不参与，与 `/files/` 一致。
    assert single.status_code == 206
    assert single.headers["content-range"] == f"bytes 0-3/{SEEDED_SIZE}"
    # ② 重复头（非相邻）→ 合并后仍是两段 → 200 全量。
    assert apart.status_code == 200
    assert apart.content == SEEDED_STREAM_BYTES
    assert "content-range" not in apart.headers
    # ③ 重复头（相邻）→ 合并后第二段**自带 `bytes=`**，解析把 `" bytes=4"` 读成
    #    NaN ⇒ 按**后缀式**算成 `34-40` ⇒ 仍是两段 ⇒ **200**。
    #    ⚠️ 别"顺手修好"这个串（把第二个 `bytes=` 摘掉）：判据不含这一步，行为就是如此。
    assert adjacent.status_code == 200
    assert adjacent.content == SEEDED_STREAM_BYTES
    assert "content-range" not in adjacent.headers
    # ④ 判别格：第二段不带 `bytes=` → 合并成 `"bytes=0-3, 4-7"` → 两段相邻 → 合成
    #    `0-7` → 一段 → **206**。这一格咬死"见重复头就回 200"与"只取第一条"两种错法。
    assert adjacent_bare.status_code == 206
    assert adjacent_bare.headers["content-range"] == f"bytes 0-7/{SEEDED_SIZE}"
    assert adjacent_bare.content == SEEDED_STREAM_BYTES[:8]


def test_Range不可满足_416_体是JSON_类型也是JSON(
    client: TestClient, monkeypatch
) -> None:
    """越界：`416` + `Content-Range: bytes */<size>` + JSON 体。

    ⚠️ **内容类型是 `application/json; charset=utf-8`，不是 `video/mp4`**：412/416
    由共享实现的错误体助手直接按 JSON 出网（`src/server/routers/media_files.py` 的
    `_precondition_failed_response` / `_range_not_satisfiable_response`，类型为
    `JSON_ERROR_CONTENT_TYPE`）。所以路由那句 CT 收尾**只给成功两格**盖
    （`VIDEO_CONTENT_TYPE_STATUSES`）。
    """
    seeded = _seed(client, "d.mp4")
    _stub_service(monkeypatch, client, _immediately(seeded))

    response = client.get(_url(path=SOURCE_PATH), headers={"range": "bytes=999999-"})

    assert response.status_code == 416
    assert response.headers["content-range"] == f"bytes */{SEEDED_SIZE}"
    assert response.headers["content-type"] == JSON_ERROR_CONTENT_TYPE
    assert response.json() == {
        "code": RANGE_NOT_SATISFIABLE_CODE,
        "message": RANGE_NOT_SATISFIABLE_MESSAGE,
    }


# ── 条件请求：304 / 412 / If-Range ──────────────────────────────────


def test_条件命中_304_且没有content_type(client: TestClient, monkeypatch) -> None:
    """`If-None-Match` 命中 → 304，**先于** Range 判。

    304 显式摘掉内容头（共享实现 `src/server/routers/media_files.py` 的
    `_not_modified_response`）——所以这一格**没有** `content-type`（路由那句收尾只给
    `VIDEO_CONTENT_TYPE_STATUSES`（200/206）盖章，它就是为 304 与 412/416 这两类留的）。
    """
    seeded = _seed(client, "e.mp4")
    _stub_service(monkeypatch, client, _immediately(seeded))

    first = client.get(_url(path=SOURCE_PATH))
    response = client.get(_url(path=SOURCE_PATH), headers={"if-none-match": first.headers["etag"]})

    assert response.status_code == 304
    assert response.content == b""
    assert "content-type" not in response.headers
    assert response.headers["etag"] == first.headers["etag"]
    assert response.headers["cache-control"] == "public, max-age=0"


def test_条件不符_412_体是JSON_类型也是JSON(
    client: TestClient, monkeypatch
) -> None:
    """`If-Match` 不符 → 412。

    同 416：JSON 体 + `application/json; charset=utf-8`（共享实现
    `src/server/routers/media_files.py` 的 `_precondition_failed_response`）。
    """
    seeded = _seed(client, "g.mp4")
    _stub_service(monkeypatch, client, _immediately(seeded))

    response = client.get(_url(path=SOURCE_PATH), headers={"if-match": '"not-the-etag"'})

    assert response.status_code == 412
    assert response.headers["content-type"] == JSON_ERROR_CONTENT_TYPE
    assert response.json() == {
        "code": PRECONDITION_FAILED_CODE,
        "message": PRECONDITION_FAILED_MESSAGE,
    }


@pytest.mark.parametrize(
    ("headers", "expected_status", "expected_content_range"),
    [
        ({"if-match": '"not-the-etag"'}, 412, None),
        ({"range": f"bytes={SEEDED_SIZE + 1}-"}, 416, f"bytes */{SEEDED_SIZE}"),
    ],
)
def test_412与416_与files那条路逐字同形(
    client: TestClient,
    monkeypatch,
    headers: dict[str, str],
    expected_status: int,
    expected_content_range: str | None,
) -> None:
    """★ **同仓对照**：`/files/` 那份走的是**同一段共享实现**，它 412/416 的 CT 是
    `application/json; charset=utf-8`（`src/server/routers/media_files.py` 的
    `JSON_ERROR_CONTENT_TYPE`，由 `_precondition_failed_response` /
    `_range_not_satisfiable_response` 使用）。

    Why 这一条必须有：两条路由的 412/416 出网形状必须恒等——这一条同时钉两边的
    状态码、内容类型与体，任一边分叉就会红。

    ⚠️ 两边必须发**同一个物理文件** `Content-Range` 的字节数才可比 ⇒ 文件放在工作区里
    （`/files/` 那条路指得到它），不借 `_seed` 的缓存目录（那份 `/files/` 够不着）。
    """
    served = _workspace_of(client) / "media" / "same.mp4"
    served.write_bytes(SEEDED_STREAM_BYTES)
    _stub_service(monkeypatch, client, _immediately(served))

    from_stream = client.get(_url(path="media/same.mp4"), headers=headers)
    from_files = client.get("/files/media/same.mp4", headers=headers)

    assert from_stream.status_code == from_files.status_code == expected_status
    assert from_stream.headers["content-type"] == JSON_ERROR_CONTENT_TYPE
    assert from_files.headers["content-type"] == JSON_ERROR_CONTENT_TYPE
    assert from_stream.json() == from_files.json()
    assert from_stream.headers.get("content-range") == expected_content_range
    assert from_files.headers.get("content-range") == expected_content_range


@pytest.mark.parametrize("validator", ["etag", "last-modified"])
def test_If_Range_相符才回206(
    client: TestClient, monkeypatch, validator: str
) -> None:
    """`If-Range` **相符 → 206**；不符 → **200 全量**（解析结果置 -2）。

    Why 两格都要：断点续传的客户端在文件换了之后必须拿到整段（而不是错位的半段）。
    两种校验器（强 ETag 与日期）都支持——只钉 ETag 会漏掉"按日期续传"那半边。
    """
    seeded = _seed(client, "h.mp4")
    _stub_service(monkeypatch, client, _immediately(seeded))
    first = client.get(_url(path=SOURCE_PATH))
    matched = first.headers[validator]

    hit = client.get(
        _url(path=SOURCE_PATH), headers={"range": "bytes=0-3", "if-range": matched}
    )
    miss = client.get(
        _url(path=SOURCE_PATH), headers={"range": "bytes=0-3", "if-range": '"nope"'}
    )

    assert hit.status_code == 206
    assert hit.headers["content-range"] == f"bytes 0-3/{SEEDED_SIZE}"
    assert miss.status_code == 200
    assert miss.content == SEEDED_STREAM_BYTES


# ── 七种拒绝 ────────────────────────────────────────────────────────


def test_没给path_400(client: TestClient) -> None:
    """没给 `path` → 400，句子固定为 `path query parameter is required`——
    第一道校验，连文件 stat 都不做。"""
    response = client.get(VIDEO_STREAM_ROUTE)

    assert response.status_code == 400
    assert response.json() == {"code": PATH_REQUIRED_CODE, "message": PATH_REQUIRED_MESSAGE}


def test_空path也是400(client: TestClient) -> None:
    """判据是假值语义：`?path=` 与"没给"等价（空串为假）。"""
    response = client.get(f"{VIDEO_STREAM_ROUTE}?path=")

    assert response.status_code == 400
    assert response.json()["code"] == PATH_REQUIRED_CODE


def test_越界path_400(client: TestClient) -> None:
    response = client.get(f"{VIDEO_STREAM_ROUTE}?path={TRAVERSAL_PATH}")

    assert response.status_code == 400
    assert response.json() == {"code": PATH_TRAVERSAL_CODE, "message": PATH_TRAVERSAL_MESSAGE}


def test_重复path_400_同一句越界(client: TestClient) -> None:
    """★ `?path=a&path=b` → 查询参数取到的是**数组** → 路径解析对数组抛
    `TypeError` → 被共享实现的裸 catch 收成「检测到路径越界」→ 400
    （`src/canvas/video_stream_service.py` 的 `_safe_resolve` 与
    `VideoStreamPathTraversalError`）。

    这不是"顺手也拦了"——实际读数就是 `400 PATH_TRAVERSAL`。
    少了这一条，一个数组会漏进服务层，那边换来的可能是 500。
    """
    response = client.get(f"{VIDEO_STREAM_ROUTE}?path=a&path=b")

    assert response.status_code == 400
    assert response.json() == {"code": PATH_TRAVERSAL_CODE, "message": PATH_TRAVERSAL_MESSAGE}


def test_文件不在_404(client: TestClient) -> None:
    """文件不存在 → 404 `File not found`——用**真服务**跑这一格。"""
    response = client.get(_url(path="media/missing.mp4"))

    assert response.status_code == 404
    assert response.json() == {"code": FILE_NOT_FOUND_CODE, "message": FILE_NOT_FOUND_MESSAGE}


def test_扩展名不对_400_句子里带扩展名(client: TestClient) -> None:
    r"""扩展名不在视频白名单 → 400，句子里带扩展名：`Unsupported file type for video stream: .txt`。"""
    response = client.get(_url(path="media/note.txt"))

    assert response.status_code == 400
    assert response.json() == {
        "code": VIDEO_STREAM_UNSUPPORTED_TYPE_CODE,
        "message": "Unsupported file type for video stream: .txt",
    }


def test_图片也不走这条路由(client: TestClient) -> None:
    """★ `.png` **不是**这条路的输入（`src/canvas/media_file_types.py` 的 `EXT_TYPE_MAP`
    只认 video 那几个）。

    **这条最有用的时机是它变红的时候**：谁把图片拖上"视频流"这条道（画布上很容易
    顺手接），这里立刻拦下——而不是等一个 200 的 `video/mp4` 把 PNG 发给浏览器。
    """
    response = client.get(_url(path="media/picture.png"))

    assert response.status_code == 400
    assert response.json()["message"] == "Unsupported file type for video stream: .png"


def test_点打头的文件名_按node的extname判(
    client: TestClient, monkeypatch
) -> None:
    r"""★ `..mp4` 这种名字：Node `path.extname("..mp4")` = **`.mp4`** ⇒ 本路由**放行**，
    继续 stat→probe→serve；而 `os.path.splitext` 给的是**空串** ⇒ 会 400。

    期望值依据 Node `path.extname` 的语义，仓里已有对应实现：
    `src/canvas/asset_center/helpers.py` 的 `path_extname`（语料覆盖 `..foo` / `...`）。
    **这条钉的是"过闸"不是"能播"**：把随包那份也藏起来（`hide_bundled_tools`），
    过闸之后停在 500 `FFMPEG_UNAVAILABLE`（**不是** 400）——把扩展名判据换回
    `splitext` 时它会翻红。
    """
    hide_bundled_tools(monkeypatch)
    monkeypatch.delenv("FFMPEG_PATH", raising=False)
    media = _workspace_of(client) / "media"
    (media / "..mp4").write_bytes(SEEDED_STREAM_BYTES)
    (media / "..txt").write_text("hello", encoding="utf-8")

    accepted = client.get(_url(path="media/..mp4"))
    rejected = client.get(_url(path="media/..txt"))

    assert accepted.status_code == 500
    assert accepted.json()["code"] == FFMPEG_UNAVAILABLE_CODE
    assert rejected.status_code == 400
    assert rejected.json() == {
        "code": VIDEO_STREAM_UNSUPPORTED_TYPE_CODE,
        "message": "Unsupported file type for video stream: .txt",
    }


def test_ffmpeg没配_500_句子里有怎么配(client: TestClient, monkeypatch) -> None:
    """★ 没配时**明确报错 + 告诉人改哪个变量**，不静默；这是本仓库定义的状态
    （`FFMPEG_PATH` 未配置，且随包的可执行文件也不可用）。

    ⚠️ 随包那份会兜底 ⇒ `delenv` 单独造不出"没配"，要连兜底一起藏。
    """
    hide_bundled_tools(monkeypatch)
    monkeypatch.delenv("FFMPEG_PATH", raising=False)
    response = client.get(_url(path=SOURCE_PATH))

    assert response.status_code == 500
    body = response.json()
    assert body["code"] == FFMPEG_UNAVAILABLE_CODE
    assert "FFMPEG_PATH" in body["message"]


def test_生成不出来_404_带ffmpeg的原话(client: TestClient, monkeypatch) -> None:
    r"""句子是**服务层**拼好的：异常类自己套
    `src/canvas/video_stream_service.py` 的 `GENERATION_FAILED_TEMPLATE`，入参只要
    ffmpeg 的错误消息；路由**只把它原样放进体里**——这一格钉的就是"别再包一层"。
    包一层的世界是 `视频流生成失败：视频流生成失败：…`，
    人看着像复读机，而 ffmpeg 的错误消息被推到更深处。
    """
    error = VideoStreamGenerationFailedError("Invalid data found when processing input")
    _stub_service(monkeypatch, client, _raise(error))

    response = client.get(_url(path=SOURCE_PATH))

    assert response.status_code == 404
    body = response.json()
    assert body == {
        "code": VIDEO_STREAM_GENERATION_FAILED_CODE,
        "message": "视频流生成失败：Invalid data found when processing input",
    }
    assert body["message"] == str(error)
    assert body["message"].count("视频流生成失败：") == 1


def test_回路径时文件已经没了_404_不静默500(client: TestClient, monkeypatch) -> None:
    """服务回了路径，但出网前文件没了（有人清了缓存目录）——按"生成不出来"回。"""
    _stub_service(monkeypatch, client, _immediately(_workspace_of(client) / "gone.mp4"))

    response = client.get(_url(path=SOURCE_PATH))

    assert response.status_code == 404
    body = response.json()
    assert body["code"] == VIDEO_STREAM_GENERATION_FAILED_CODE
    assert body["message"] == VANISHED_MESSAGE_TEMPLATE.format(
        stream_path=_workspace_of(client) / "gone.mp4"
    )


def test_作业门忙_503_没有retry_after(client: TestClient, monkeypatch) -> None:
    """★ **两个"没有"都得钉**：忙那一格①**没有 `Retry-After`**、②体里的 `code` 是本仓库补的。

    ①：本路由不复用缩略图那条路的忙碌助手（那个助手会带 `Retry-After`），这里的 503
    直接出固定句子 ⇒ 不带 `Retry-After`。两条路由的 503 **长得不一样**，把它"统一"
    成缩略图那份就是加戏（表 #31）。
    ②：忙碌体原生形状没有 `code`；句子保持固定文案，`code` 按本仓库错误体约定补。
    """
    _stub_service(monkeypatch, client, _raise(ThumbnailBusyError()))

    response = client.get(_url(path=SOURCE_PATH))

    assert response.status_code == BUSY_STATUS_CODE == 503
    assert response.json() == {
        "code": VIDEO_STREAM_BUSY_CODE,
        "message": "缩略图生成繁忙，请重试",
    }
    assert "retry-after" not in response.headers


# ── 参数：`maxHeight` 传下去的是几 ──────────────────────────────────


@pytest.mark.parametrize(
    ("query", "expected_max_height"),
    [
        ("", DEFAULT_MAX_HEIGHT),  # 没给 → 480
        ("&maxHeight=", DEFAULT_MAX_HEIGHT),  # 空串是假的
        ("&maxHeight=abc", DEFAULT_MAX_HEIGHT),
        ("&maxHeight=0", MIN_MAX_HEIGHT),
        ("&maxHeight=144.9", MIN_MAX_HEIGHT),
        ("&maxHeight=1080", 1080),
        ("&maxHeight=2048", MAX_MAX_HEIGHT),
        # 重复参数 → 数组 → 取第一项 = 480（`,` 是整数解析的终止符）
        ("&maxHeight=480&maxHeight=720", 480),
    ],
)
def test_maxHeight逐格(
    client: TestClient, monkeypatch, query: str, expected_max_height: int
) -> None:
    """`maxHeight` 三处语义（缺省 480 / 非有限也 480 / 夹在 144…1080）在
    `src/canvas/video_stream_service.py` 的 `parse_max_height` 里，这一格只钉"路由把它
    **原样交给服务**、且交给的是解析后的那个整数"。

    期望值逐行见上面的参数表。
    """
    seeded = _seed(client, "i.mp4")
    calls = _stub_service(monkeypatch, client, _immediately(seeded))

    response = client.get(f"{VIDEO_STREAM_ROUTE}?path={SOURCE_PATH}{query}")

    assert response.status_code == 200
    assert calls == [(SOURCE_PATH, expected_max_height)]


def test_path原样交给服务_查询串的解析规则(
    client: TestClient, monkeypatch
) -> None:
    """`path` 走**查询串**，取值是查询串解析后的那个串（`+` 是空格、重复键给数组）：
    多段路径、编码过的中文与空格都该原样到达服务层。

    ⚠️ 判据是 `src/server/routers/files_read.py` 的 `_query_value`，**不是**
    `src/server/routers/media_files.py` 的 `decode_files_path`——后者是"路径即参数"
    那两条路由用的，两者对同一段字节判得不一样（别混用）。
    """
    seeded = _seed(client, "j.mp4")
    calls = _stub_service(monkeypatch, client, _immediately(seeded))

    response = client.get(
        f"{VIDEO_STREAM_ROUTE}?path=media%2F%E4%B8%AD%E6%96%87%20%E5%90%8D.mp4"
    )

    assert response.status_code == 200
    assert calls == [("media/中文 名.mp4", DEFAULT_MAX_HEIGHT)]


# ── 真实 ffmpeg：真视频流出去（缺可执行文件就 skip）────────────────


def test_真ffmpeg_真视频按Range流出去(client: TestClient, workspace: Path) -> None:
    """★ 造一段真 h264 视频 → 三次请求（无 Range / 带 Range / 越界 Range）。

    素材是 h264/320x240/无音轨，默认上限 480 ⇒ **direct**（源文件本身就发出去，
    不落盘）——这正是画布上"边下边播"最常走的那条路。
    h264 素材非 libx264 不可（`make_h264_video` 造不出来会 skip，不猜）。
    """
    from media_probe_support import require_ffmpeg, require_ffprobe

    require_ffmpeg()
    require_ffprobe()  # direct 那一格靠真探测结论判
    source = make_h264_video(workspace / "media" / "real.mp4")
    size = source.stat().st_size

    whole = client.get(_url(path="media/real.mp4"))
    partial = client.get(_url(path="media/real.mp4"), headers={"range": "bytes=0-3"})
    over = client.get(_url(path="media/real.mp4"), headers={"range": f"bytes={size}-"})

    assert whole.status_code == 200
    assert whole.headers["content-type"] == "video/mp4"
    assert whole.headers["content-length"] == str(size)
    assert whole.content == source.read_bytes()
    assert [name for name, _ in mp4_top_level_boxes(whole.content)][0] == "ftyp"

    assert partial.status_code == 206
    assert partial.headers["content-range"] == f"bytes 0-3/{size}"
    assert partial.content == source.read_bytes()[:4]

    assert over.status_code == 416
    assert over.headers["content-range"] == f"bytes */{size}"
