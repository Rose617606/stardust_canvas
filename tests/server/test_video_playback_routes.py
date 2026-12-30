r"""播放路由（`src/server/routers/video_playback.py`）。

## 这条路由与 `/api/asset/video-stream` **是两条不同的路**，每一格都改变结局

| | `video-stream` | `video-playback`（本条） |
|---|---|---|
| 入参 | `path` = 路径串 | `source` = **URL**，先取 `pathname` |
| `maxHeight` 缺省 | **480** | **1080** |
| `/files/id/<id>` | 没有这一支（`id` 被当成目录名） | 走**资产库**（按 id 查出绝对路径） |
| 作业门忙 | 异常冒泡 | 接住 → **503 + `Retry-After: 2`** |

所以**不能**把 `test_video_stream_routes.py` 抄一份改名了事。本文件里凡是从那条路
借来的判据，都写明借的是哪一段共享实现；凡是两条不同的，都写成一条会红的断言
（`test_两条404的句子不同` / `test_maxHeight逐格` 的缺省两行 / `test_作业门忙_503_...`）。

## ★ 查询串这一跳：同一个值到路由手里已经不是一回事

本文件独有的一层。服务层是对**函数**直接喂值的；到了出网这层，同一个值的字节
已经不是一回事：

| 线上发出去的字节 | 路由**实际收到** | 谁改的 |
|---|---|---|
| `source=%2Ffiles%2Fa.mp4` | `/files/a.mp4` | Starlette 解码 |
| `source=/files/..%2F..%2Fx.mp4` | `/files/../../x.mp4` | 同上 —— **`%2F` 一解就成了分隔符**，于是点段在 URL 层被消掉 ⇒ 走的是 400「不是本地文件路由」而不是 400「越界」 |
| `source=/files/..%252F..%252Fx.mp4` | `/files/..%2F..%2Fx.mp4` | **要发两遍 `%25`** —— 这一格才进得了 `safe_resolve` ⇒ 400「越界」 |
| `source=/files/%zz.mp4` | `/files/%zz.mp4` | 谁也不改（坏转义留着） |
| `source=/files/中文.mp4` | `/files/中文.mp4` | httpx 出网时编码、Starlette 收回来 —— 净变化为零 |
| `source=/files/a+b.mp4` | `/files/a b.mp4` | ★ **`+` 变空格**（查询串解码把 `+` 解成空格，见下） |
| `source=/files/a.mp4#frag` | `/files/a.mp4` | ★ **httpx 把 `#` 之后当片段吞了**，根本没发出去（要发得写 `%23`） |
| `source=a&source=b` | `["a","b"]` | 重复键给数组，本仓库 `files_read._query_value` 同形 |

把服务层的期望值直接搬进本文件，会得到**不同的期望值**，而测试照样绿——
这正是这一层必须单独钉的理由。

`+` 那一格：查询串解码把 `+` 解成空格；本仓库 `_query_value` 走
Starlette，同样如此 ⇒ 找的是**带空格**的那个文件。

## 这个夹具管什么、不管什么

`client` fixture 走 `create_app`，路由由 `app.py` 的 `video_playback_router` 挂上
（夹具自装接线已删，#32）。本文件**也为接线背书**：`app.py` 上 `video_playback_router`
那一行没了，这里会红。
接线判别格仍在 `tests/server/test_app_router_wiring.py` 的 video_playback 族。

`_stub_service` 把 `get_video_playback_for_absolute_path` 换掉：本文件钉的是**路由层的映射**
（哪个失败 → 哪个状态码/体/头、`source` 有没有被改过、`maxHeight` 传下去的是几）。
stat / 扩展名 / ffmpeg / 缓存归服务层，留给真服务那几格与最后那条真跑。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from canvas.thumbnail_service import ThumbnailBusyError
from canvas.vault import Vault
from canvas.video_playback_service import (
    ASSET_NOT_FOUND_MESSAGE,
    INVALID_ASSET_ID_MESSAGE,
    INVALID_SOURCE_MESSAGE,
    MALFORMED_ASSET_ID_MESSAGE,
    MALFORMED_PATH_MESSAGE,
    NOT_LOCAL_ROUTE_MESSAGE,
    PATH_TRAVERSAL_MESSAGE,
    SOURCE_REQUIRED_MESSAGE,
)
from canvas.video_stream_service import (
    VIDEO_STREAM_CONTENT_TYPE,
    VideoStreamGenerationFailedError,
    get_video_stream_service,
)
from server.app import create_app
from server.routers import video_playback
from server.routers.media_files import (
    JSON_ERROR_CONTENT_TYPE,
    PRECONDITION_FAILED_CODE,
    PRECONDITION_FAILED_MESSAGE,
    RANGE_NOT_SATISFIABLE_CODE,
    RANGE_NOT_SATISFIABLE_MESSAGE,
)
from server.routers.thumbnail import (
    BUSY_STATUS_CODE,
    FFMPEG_UNAVAILABLE_CODE,
    FILE_NOT_FOUND_CODE,
    FILE_NOT_FOUND_MESSAGE,
    RETRY_AFTER_VALUE,
)
from server.routers.video_playback import (
    ASSET_NOT_FOUND_CODE,
    INVALID_ASSET_ID_CODE,
    INVALID_SOURCE_CODE,
    MALFORMED_ASSET_ID_CODE,
    MALFORMED_PATH_CODE,
    NOT_LOCAL_ROUTE_CODE,
    SOURCE_REQUIRED_CODE,
    VANISHED_MESSAGE_TEMPLATE,
    VIDEO_PLAYBACK_ROUTE,
)
from server.routers.video_stream import (
    VIDEO_STREAM_GENERATION_FAILED_CODE,
    VIDEO_STREAM_UNSUPPORTED_TYPE_CODE,
)

# ⚠️ 跨目录借测试助手（`tests/canvas/video_stream_support.py`）：本仓库 `tests/` 下
# **没有 conftest.py**，两个目录的测试文件互不可见。挂一行 `sys.path` 比复制第二份
# "造素材"的活儿便宜——复制一份就是两处会各自漂。
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "canvas"))

from media_probe_support import hide_bundled_tools  # noqa: E402
from video_stream_support import make_h264_video, mp4_top_level_boxes  # noqa: E402

# 出网那一族用的"流字节"：**故意不是真 MP4**——测的是状态码/头/字节数，不是解码
# （真 MP4 那格在最后一条真跑用例里）。长度 40，够切 Range，也够看出"少回了字节"。
SEEDED_PLAYBACK_BYTES = b"ftyp-seeded-playback-payload-0123456789a"
SEEDED_SIZE = len(SEEDED_PLAYBACK_BYTES)

# 送进路由的 `source`（**线上发出的字节**，见模块 docstring 的查询串解码表）。
SOURCE_URL = "/files/media/clip.mp4"

# ★ 越界那一格必须**发两遍 `%25`**：线上一遍 `%2F` 会被 Starlette 解成 `/`，
# 于是点段在判据层就被消掉，落到的是「不是本地文件路由」那条 400（句子不同，见下）。
TRAVERSAL_SOURCE = "/files/..%252F..%252Fx.mp4"

# ★ 而同一条 400 家族里的另一格：`..` **真的**交给 URL 层 ⇒ 它把点段消掉 ⇒ `/a.mp4`
# 不再是 `/files/` 开头 ⇒ 400「不是本地文件路由」。两条 400 的来路不同，都要有。
COLLAPSED_SOURCE = "/files/../a.mp4"

# 坏转义（解码会抛）：`%25zz` 出网 → 路由收到 `%zz`。
MALFORMED_PATH_SOURCE = "/files/%25zz.mp4"
MALFORMED_ASSET_ID_SOURCE = "/files/id/%25zz"
SLASHED_ASSET_ID_SOURCE = "/files/id/a%252Fb"

# ★ **出网体那两个类型不是一回事**（本文件最容易写错的一格）：
#
# | 哪一族 | Content-Type | 谁给的 |
# |---|---|---|
# | 200/206 | `video/mp4` | 路由收尾盖的 `VIDEO_STREAM_CONTENT_TYPE` |
# | 412/416 | `application/json; charset=utf-8` | 共享静态文件实现的 `media_files.JSON_ERROR_CONTENT_TYPE` |
# | 400/404/500/503 | `application/json`（**不带 charset**） | 本仓库路由自己的 `JSONResponse` |
#
# 后两族都是 JSON 体，但**共享实现只给 412/416 补了 charset**——四条路由（`/files/`、
# 缩略图、视频流、本条）在这两族上完全一致。别把这两个常量互相当别名用。
PLAIN_JSON_CONTENT_TYPE = "application/json"


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """真工作区：`<ws>/canvas.json` 的父目录就是工作区根。

    `clip.mp4` / `clip.mov` 是给**真服务**那几格用的（扩展名对、内容不对 ⇒ 停在 ffmpeg）；
    `note.txt` 在扩展名那关就被拦。`media/` 下那个**带空格**的名字是给查询串那一格用的。
    """
    ws = tmp_path / "workspace"
    (ws / "media").mkdir(parents=True)
    (ws / "media" / "clip.mp4").write_bytes(b"not really an mp4")
    (ws / "media" / "clip.mov").write_bytes(SEEDED_PLAYBACK_BYTES)
    (ws / "media" / "a b.mp4").write_bytes(SEEDED_PLAYBACK_BYTES)
    (ws / "media" / "中文.mp4").write_bytes(SEEDED_PLAYBACK_BYTES)
    (ws / "media" / "note.txt").write_text("hello", encoding="utf-8")
    return ws


@pytest.fixture
def client(workspace: Path):
    app = create_app(workspace / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


def _workspace_of(client: TestClient) -> Path:
    return Path(str(client.app.state.canvas_service.workspace_dir))


def _service_for(client: TestClient):
    """这条路由**实际会用到的那个**服务实例（同一把 realpath 钥匙）。"""
    return get_video_stream_service(_workspace_of(client))


def _seed(client: TestClient, name: str, payload: bytes = SEEDED_PLAYBACK_BYTES) -> Path:
    """在缓存目录的**真实位置**（`.stardust/.video-streams/`）放一个文件当"生成结果"。

    这条路由与视频流那条共用同一个缓存目录（缓存根参数不传，走默认），
    所以这一手与视频流那条的缓存种法相同。
    """
    stream_dir = _workspace_of(client) / ".stardust" / ".video-streams"
    stream_dir.mkdir(parents=True, exist_ok=True)
    seeded = stream_dir / name
    seeded.write_bytes(payload)
    return seeded


def _stub_service(monkeypatch, client: TestClient, handler):
    """换掉服务实例的 `get_video_playback_for_absolute_path`，并把每次调用的参数记下来。

    Why 打这一层桩而不是打 ffmpeg：要钉的是**路由层的映射**（哪个失败 → 哪个状态码/体/头，
    以及"服务层拿到的 `source` 被改成什么样"）。桩打在服务门口，映射看不见的活留给真服务
    那几格与最后那条真跑。
    """
    service = _service_for(client)
    calls: list[tuple[object, int]] = []

    async def fake_get_playback(file_path, max_height):  # noqa: ANN001
        calls.append((file_path, max_height))
        return await handler(file_path, max_height)

    monkeypatch.setattr(service, "get_video_playback_for_absolute_path", fake_get_playback)
    return calls


def _immediately(path: Path):
    """把一个现成的路径包成"服务立刻返回它"的异步结果。"""

    async def handler(file_path, max_height):  # noqa: ANN001, ARG001
        return path

    return handler


def _raise(error: Exception):
    """把一个异常包成"服务立刻抛它"的异步结果。"""

    async def handler(file_path, max_height):  # noqa: ANN001, ARG001
        raise error

    return handler


def _url(source: str, query: str = "") -> str:
    """`?source=<线上发出的值>` + 附加查询串（`maxHeight` 那几格）。"""
    return f"{VIDEO_PLAYBACK_ROUTE}?source={source}{query}"


def _enroll(client: TestClient, relative: str) -> dict:
    """把一个真文件入册到工作区 vault，回它那一行（`assets` 表）。

    与 `tests/server/test_assets_routes.py` 的 `_seed_asset` 同一手法：**真 vault**，不是桩——
    这一格要证的是"`/files/id/` 那一支确实查了资产库并回绝对路径"。
    """
    outcome = client.app.state.canvas_service.vault.enroll_asset(  # type: ignore[attr-defined]
        str(_workspace_of(client) / relative)
    )
    assert outcome.kind == "enrolled"
    assert outcome.record is not None
    return outcome.record


# ── 200 与出网形状 ──────────────────────────────────────────────────


def test_成功_字节与头四件套(client: TestClient, monkeypatch) -> None:
    """成功出网是 `video/mp4` + 静态文件发送。

    发送那一串（条件请求 → Range → 四个缓存头 → `Accept-Ranges`）与 `/files/` 走
    同一份共享实现，所以这里断言的形状与 `test_media_files_routes.py` 同族。
    """
    seeded = _seed(client, "a.mp4")
    _stub_service(monkeypatch, client, _immediately(seeded))

    response = client.get(_url(SOURCE_URL))

    assert response.status_code == 200
    assert response.content == SEEDED_PLAYBACK_BYTES
    assert response.headers["content-type"] == VIDEO_STREAM_CONTENT_TYPE == "video/mp4"
    assert response.headers["content-length"] == str(SEEDED_SIZE)
    assert response.headers["accept-ranges"] == "bytes"
    assert response.headers["cache-control"] == "public, max-age=0"
    # 弱 ETag：ETag 设为 weak 时，发送层跟着发 `W/"…"`。
    assert response.headers["etag"].startswith('W/"')
    assert "last-modified" in response.headers


def test_工作区缓存键查询被忽略_不404也不落warning(
    client: TestClient, monkeypatch, caplog: pytest.LogCaptureFixture
) -> None:
    """P-131b：前端给播放 URL 加 `&workspace=<当前工作区目录>` 当浏览器缓存键。

    本路由只读 `source` / `maxHeight`；额外查询键不参与解析、不落 warning。
    `source` 的 `/files/<相对路径>` 仍按同一个 `canvas_service.workspace_dir` 解析。
    """
    seeded = _seed(client, "a.mp4")
    _stub_service(monkeypatch, client, _immediately(seeded))

    with caplog.at_level("WARNING"):
        response = client.get(
            _url(SOURCE_URL, "&workspace=D%3A%5Cws%5C%E7%AC%AC%E4%B8%80%E6%A0%BC")
        )

    assert response.status_code == 200
    assert response.content == SEEDED_PLAYBACK_BYTES
    assert response.headers["content-type"] == VIDEO_STREAM_CONTENT_TYPE
    assert not any("workspace" in record.message.lower() for record in caplog.records)


def test_源文件是mov_也按video_mp4发(client: TestClient, monkeypatch) -> None:
    """★ **载荷性的一格**：`direct` 模式下发出去的就是**源文件本身**（可能是 `.mov`）。

    按扩展名猜会猜成 `video/quicktime`，而本路由发的是成功出网那一格先设的
    `video/mp4`；发送层只在 Content-Type 为空时才按扩展名写。少这一条，浏览器
    对同一段字节的处置就换了（`video/quicktime` 在部分浏览器上直接不播）。

    ⚠️ 与视频流那条**同一格**（同一个发送实现）——放这儿是因为这条路由的入参是 **URL**，
    "扩展名还认不认得出"多经过一层（`source` 里的 `%2E` 之类），值得在**这条**的出网上再钉一次。
    """
    source = _workspace_of(client) / "media" / "clip.mov"
    _stub_service(monkeypatch, client, _immediately(source))

    response = client.get(_url("/files/media/clip.mov"))

    assert response.status_code == 200
    assert response.headers["content-type"] == "video/mp4"


def test_HEAD_头一样体为空(client: TestClient, monkeypatch) -> None:
    """HEAD 复用 GET 的处理链：同一处理链，体在出网层被摘。

    Why 单独钉：播放器**就是**先用 HEAD/Range 探路的（"这段多长、能不能分段"）——
    `source` 是 URL 这条路上少一个头，播放器可能就退回整段下载。
    """
    seeded = _seed(client, "f.mp4")
    _stub_service(monkeypatch, client, _immediately(seeded))

    from_get = client.get(_url(SOURCE_URL))
    response = client.head(_url(SOURCE_URL))

    assert response.status_code == 200
    assert response.content == b""
    for name in ("content-type", "content-length", "cache-control", "etag", "accept-ranges"):
        assert response.headers[name] == from_get.headers[name]


# ── 参数：`source` 到服务层时是什么样 ───────────────────────────────


@pytest.mark.parametrize(
    ("wire", "expected_relative"),
    [
        # ★ `+` → 空格：查询串解码把 `+` 解成空格；本仓库 `_query_value`
        # 走 Starlette，同样如此。⇒ 找的是**带空格**的那个文件。
        # （工作区里只有 `a b.mp4`，没有 `a+b.mp4` ⇒ 判错这一格就找不到文件。）
        ("/files/media/a+b.mp4", "media/a b.mp4"),
        # 编码过的中文：出网时被 httpx 编码、收回来又解掉，净变化为零 ⇒ 服务层看到**未编码的字符**。
        ("/files/media/%E4%B8%AD%E6%96%87.mp4", "media/中文.mp4"),
        # ★ 绝对 URL：路由**不剥**它，整串交给服务层——取 `pathname` 那一步在服务层那边。
        #   剥不剥在出网上看不出来（两边都 200），**只在这条断言上看得出来**。
        ("http://localhost:3000/files/media/clip.mp4", "media/clip.mp4"),
        # 反斜杠：特殊 scheme 的分隔符规则也在判据层。
        ("\\files\\media\\clip.mp4", "media/clip.mp4"),
    ],
)
def test_source到服务层时已经是绝对路径(
    client: TestClient, monkeypatch, wire: str, expected_relative: str
) -> None:
    """路由**只负责取出来**：不解码、不剥前缀、不规范化——那些全在服务层的判据里。

    ⚠️ 桩打在**服务门口**，所以 `calls` 记的是 `resolve_playback_source` 的**产物**（绝对路径），
    不是路由收到的那个串。这一条钉的是**两端合起来的结果**（收到什么 → 落到哪个文件），
    比中间串更接近实际后果。
    """
    seeded = _seed(client, "k.mp4")
    calls = _stub_service(monkeypatch, client, _immediately(seeded))

    response = client.get(_url(wire))

    assert response.status_code == 200
    expected = os.path.normpath(str(_workspace_of(client) / expected_relative))
    # 高度那一维写**字面量**（同 `test_maxHeight逐格` 的理由：跟着常量漂就没牙）。
    assert calls == [(expected, 1080)]


def test_重复source_按JS的数组强转判(client: TestClient, monkeypatch) -> None:
    """★ `?source=a&source=b` → 重复键给**数组** ⇒ 服务层先做数组转字符串
    （等价于按顺序用 `,` 拼起来）。

    这一条钉的是"路由用的是 `files_read._query_value`（重复 → 数组），**不是**
    `request.query_params.get("source")`"（后者只给**一个**值，Starlette 取的是
    **最后**一个）。

    **判别力在这两条断言的对比上**：`known-1` 是**真在库里**的（第一条请求 200、走进了服务层），
    而拼出来的 `known-1,x` 查不到 ⇒ 404，且**一次都没走到服务层**（`calls == []`）。

    若换成 `request.query_params.get("source")`，第二条会回 **400**
    （只拿到 `x` ⇒ `/x` ⇒ 不是本地文件路由），400 ≠ 404 即红。所以两条必须一起看。
    """
    workspace = _workspace_of(client)
    # 种进**库**（`Vault.insert_row_and_persist` = 那个"只给形状"的内部写口）。
    assert Vault(workspace).insert_row_and_persist(
        {
            "id": "known-1",
            "path": "media/clip.mp4",
            "type": "video",
            "name": "clip.mp4",
            "time": "2026-09-25T00:00:00.000Z",
            "fileSize": SEEDED_SIZE,
            "metadata": {},
        }
    )
    seeded = _seed(client, "m.mp4")
    calls = _stub_service(monkeypatch, client, _immediately(seeded))

    single = client.get(_url("/files/id/known-1"))
    joined = client.get(f"{VIDEO_PLAYBACK_ROUTE}?source=/files/id/known-1&source=x")

    # ① 库里**有** `known-1`（所以下面那个 404 不是"资产本来就不在"）。
    assert single.status_code == 200
    assert calls == [(os.path.normpath(str(workspace / "media" / "clip.mp4")), 1080)]
    # ② 数组 → `"known-1,x"` ⇒ 查不到 ⇒ 404，而且**没到服务层**。
    calls.clear()
    assert joined.status_code == 404
    assert joined.json() == {
        "code": ASSET_NOT_FOUND_CODE,
        "message": ASSET_NOT_FOUND_MESSAGE,
    }
    assert calls == []


@pytest.mark.parametrize(
    ("query", "expected_max_height"),
    [
        # ★ 本文件最容易被抄错的两行：缺省是 **1080**，视频流那条是 480。
        #   只有这两个"解析不出"的格子能把它俩分开（`2048` 那种两边都夹到 1080）。
        ("", 1080),
        ("&maxHeight=", 1080),  # 空串是假值 ⇒ 走缺省支
        ("&maxHeight=abc", 1080),
        ("&maxHeight=0", 144),
        ("&maxHeight=144.9", 144),
        ("&maxHeight=1080", 1080),
        ("&maxHeight=2048", 1080),
        # 重复参数 → 数组 → 转成 `"480,720"` 再取整 = 480（`,` 终止数字解析）
        ("&maxHeight=480&maxHeight=720", 480),
    ],
)
def test_maxHeight逐格(
    client: TestClient, monkeypatch, query: str, expected_max_height: int
) -> None:
    """`maxHeight` 的三处语义（缺省 / 非有限 / 夹在 144…1080）在服务层的纯函数里，
    这一格只钉"路由把它**直接交给服务**、且交给的是解析后的那个整数"。

    期望值是参数的契约值（缺省 1080、下限 144、上限 1080），逐行写字面量。

    ⚠️ 表里全是**字面量**，故意**不从 `DEFAULT_MAX_HEIGHT` / `MIN_MAX_HEIGHT` 取**
    ——期望值跟着实现里的常量一起漂，这条测试就是没牙的（把 `DEFAULT_MAX_HEIGHT`
    改成 480，从常量取的那一版照样绿）。
    """
    seeded = _seed(client, "i.mp4")
    calls = _stub_service(monkeypatch, client, _immediately(seeded))

    response = client.get(_url(SOURCE_URL, query))

    assert response.status_code == 200
    resolved = os.path.normpath(str(_workspace_of(client) / "media" / "clip.mp4"))
    assert calls == [(resolved, expected_max_height)]


# ── ★ Range：与视频流那条同一条尾巴 ────────────────────────────────


def test_Range_206_带content_range与按段的content_length(
    client: TestClient, monkeypatch
) -> None:
    """★ `Range: bytes=0-3` → **206 + `Content-Range` + 段长**。

    `Content-Length` 必须是**段的长度**（4），不是整个文件的长度——回错了，
    播放器会一直等那剩下的 36 个字节（表现为"卡在第 0 秒不动"）。
    """
    seeded = _seed(client, "b.mp4")
    _stub_service(monkeypatch, client, _immediately(seeded))

    response = client.get(_url(SOURCE_URL), headers={"range": "bytes=0-3"})

    assert response.status_code == 206
    assert response.content == SEEDED_PLAYBACK_BYTES[:4]
    assert response.headers["content-range"] == f"bytes 0-3/{SEEDED_SIZE}"
    assert response.headers["content-length"] == "4"
    assert response.headers["content-type"] == "video/mp4"
    assert response.headers["accept-ranges"] == "bytes"


def test_多段Range_200全量(client: TestClient, monkeypatch) -> None:
    """★ 多段：发送层只处理单段 ⇒ **整段回 200**——
    不是 206、不是 `multipart/byteranges`。这一格最容易"顺手做对"成 RFC 全功能。

    单段 / 开区间 / 后缀式那三格与这条**同一份实现**（`_serve_static_file`），
    完整网格钉在 `test_video_stream_routes.py::test_Range逐格`，这里不抄第二份。
    """
    seeded = _seed(client, "c.mp4")
    _stub_service(monkeypatch, client, _immediately(seeded))

    response = client.get(_url(SOURCE_URL), headers={"range": "bytes=0-3,8-11"})

    assert response.status_code == 200
    assert response.content == SEEDED_PLAYBACK_BYTES
    assert "content-range" not in response.headers
    assert response.headers["content-type"] == "video/mp4"


def test_重复Range头_按Node的合并语义判(client: TestClient, monkeypatch) -> None:
    """★ **两个 `Range` 头**：http 层会合并同名头，而 `range` 落的是
    `", "` 拼那一档（**不是"一律并"**：`if-modified-since` / `if-unmodified-since` 等
    18 个名字是"第一条胜出"、`cookie` 用 `"; "`、`set-cookie` 是数组——逐档判据见
    `src/server/routers/media_files.py` 的 `_merge_duplicate_headers` 与
    `FIRST_INSTANCE_WINS_HEADER_NAMES`）。

    两个头 `Range: bytes=0-3` + `Range: bytes=8-11` 到服务器时合并成
    `"bytes=0-3, bytes=8-11"` ⇒ 看到的是**多段** ⇒ **200 全量**。
    Starlette 的 `Headers.get` 只取**第一条** ⇒ 不先合并就会回 206；
    本路由因此在共享实现的门口先合并同名头，再判 Range。

    ⚠️ 这一格对**这条路由**是新判据（视频流那条也钉过同一形状）：输入整形是**共享实现
    门口**那一步（`media_files._merge_duplicate_headers`，`_serve_static_file` 的第一句）
    ——它挪回任何单条路由，这一格与 `/files/`、缩略图那两格一起红。
    """
    seeded = _seed(client, "l.mp4")
    _stub_service(monkeypatch, client, _immediately(seeded))

    single = client.get(_url(SOURCE_URL), headers={"range": "bytes=0-3"})
    apart = client.get(
        _url(SOURCE_URL), headers=[("range", "bytes=0-3"), ("range", "bytes=8-11")]
    )
    adjacent_bare = client.get(
        _url(SOURCE_URL), headers=[("range", "bytes=0-3"), ("range", "4-7")]
    )

    # ① 单个头：合并那层不参与 ⇒ 206。
    assert single.status_code == 206
    assert single.headers["content-range"] == f"bytes 0-3/{SEEDED_SIZE}"
    # ② 重复头（非相邻）→ 并完仍是两段 → 200 全量。
    assert apart.status_code == 200
    assert apart.content == SEEDED_PLAYBACK_BYTES
    assert "content-range" not in apart.headers
    # ③ 判别格：第二段不带 `bytes=` → 并成 `"bytes=0-3, 4-7"` → 两段相邻 → combine 成 `0-7`
    #    → 一段 ⇒ **206**。这一格咬死"见重复头就回 200"与"只取第一条"两种错法。
    assert adjacent_bare.status_code == 206
    assert adjacent_bare.headers["content-range"] == f"bytes 0-7/{SEEDED_SIZE}"
    assert adjacent_bare.content == SEEDED_PLAYBACK_BYTES[:8]


# ── ★ Content-Type：按状态分族，**不是**"全盖成 video/mp4" ──────────


def test_出网内容类型_成功两格是video其余各归各的(client: TestClient, monkeypatch) -> None:
    """★★ **本文件最容易盖错的一格**：成功出网的内容类型是**先设**的，
    但它只在**成功那两格**留在出网上。

    | 出网 | Content-Type | 为什么 |
    |---|---|---|
    | 200 / 206 | `video/mp4` | 发送层只在头为空时才写；路由那句收尾只盖这两格（`VIDEO_CONTENT_TYPE_STATUSES`） |
    | 412 / 416 | `application/json; charset=utf-8` | 共享静态文件实现的 JSON 错误类型（`media_files.JSON_ERROR_CONTENT_TYPE`） |
    | 304 | **没有** | 304 分支显式摘掉内容头 |

    ⚠️ 400 / 404 / 503 那一族（本仓库的 JSON 体）不在这张表里：它们由本仓库的
    路由/错误出口直接产出，压根没走成功出网那一句。各自在下面几条用例里断言。

    谁把那句收尾改宽（比如把盖类型放宽到 200 之外），这条立刻翻红。
    """
    seeded = _seed(client, "ct.mp4")
    _stub_service(monkeypatch, client, _immediately(seeded))

    whole = client.get(_url(SOURCE_URL))
    first = whole.headers["etag"]
    responses = {
        200: whole,
        206: client.get(_url(SOURCE_URL), headers={"range": "bytes=0-3"}),
        304: client.get(_url(SOURCE_URL), headers={"if-none-match": first}),
        412: client.get(_url(SOURCE_URL), headers={"if-match": '"not-the-etag"'}),
        416: client.get(_url(SOURCE_URL), headers={"range": f"bytes={SEEDED_SIZE + 1}-"}),
    }

    assert sorted(status for status, _ in responses.items()) == [200, 206, 304, 412, 416]
    assert responses[200].headers["content-type"] == "video/mp4"
    assert responses[206].headers["content-type"] == "video/mp4"
    assert "content-type" not in responses[304].headers
    assert responses[412].headers["content-type"] == JSON_ERROR_CONTENT_TYPE
    assert responses[416].headers["content-type"] == JSON_ERROR_CONTENT_TYPE


def test_Range不可满足_416_体是JSON_类型也是JSON(client: TestClient, monkeypatch) -> None:
    """越界：`416` + `Content-Range: bytes */<size>` + JSON 体。"""
    seeded = _seed(client, "d.mp4")
    _stub_service(monkeypatch, client, _immediately(seeded))

    response = client.get(_url(SOURCE_URL), headers={"range": "bytes=999999-"})

    assert response.status_code == 416
    assert response.headers["content-range"] == f"bytes */{SEEDED_SIZE}"
    assert response.headers["content-type"] == JSON_ERROR_CONTENT_TYPE
    assert response.json() == {
        "code": RANGE_NOT_SATISFIABLE_CODE,
        "message": RANGE_NOT_SATISFIABLE_MESSAGE,
    }


def test_条件命中_304_且没有content_type(client: TestClient, monkeypatch) -> None:
    """`If-None-Match` 命中 → 304，**先于** Range 判。

    304 分支显式摘掉内容头——所以这一格**没有** `content-type`
    （路由那句收尾只给 `VIDEO_CONTENT_TYPE_STATUSES`（200/206）盖章，它就是为 304 与 412/416
    这两类留的）。
    """
    seeded = _seed(client, "e.mp4")
    _stub_service(monkeypatch, client, _immediately(seeded))

    first = client.get(_url(SOURCE_URL))
    response = client.get(_url(SOURCE_URL), headers={"if-none-match": first.headers["etag"]})

    assert response.status_code == 304
    assert response.content == b""
    assert "content-type" not in response.headers
    assert response.headers["etag"] == first.headers["etag"]
    assert response.headers["cache-control"] == "public, max-age=0"


def test_条件不符_412_体是JSON_类型也是JSON(client: TestClient, monkeypatch) -> None:
    """`If-Match` 不符 → 412。

    同 416：JSON 体 + `application/json; charset=utf-8`（共享静态文件实现的 JSON 错误类型）。
    """
    seeded = _seed(client, "g.mp4")
    _stub_service(monkeypatch, client, _immediately(seeded))

    response = client.get(_url(SOURCE_URL), headers={"if-match": '"not-the-etag"'})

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
    """★ **同仓旁证**：`/files/` 那份走的是**同一段共享实现**，它 412/416 的 CT 一直是
    `application/json; charset=utf-8`（`src/server/routers/media_files.py` 的
    `JSON_ERROR_CONTENT_TYPE`）。

    Why 这一条必须有：若在**所有非 304 状态**上盖回 `video/mp4`，这条路由就与 `/files/`
    不同形。"两条路由出网形状恒等"这句话，从注释变成一条会红的断言。
    本条路由是那份共享实现的**第 4 个用户**，这一格跟着一起钉。

    ⚠️ 两边必须发**同一个物理文件** `Content-Range` 的字节数才可比 ⇒ 文件放在工作区里
    （`/files/` 那条路指得到它），不借 `_seed` 的缓存目录（那份 `/files/` 够不着）。
    """
    served = _workspace_of(client) / "media" / "same.mp4"
    served.write_bytes(SEEDED_PLAYBACK_BYTES)
    _stub_service(monkeypatch, client, _immediately(served))

    from_playback = client.get(_url("/files/media/same.mp4"), headers=headers)
    from_files = client.get("/files/media/same.mp4", headers=headers)

    assert from_playback.status_code == from_files.status_code == expected_status
    assert from_playback.headers["content-type"] == JSON_ERROR_CONTENT_TYPE
    assert from_files.headers["content-type"] == JSON_ERROR_CONTENT_TYPE
    assert from_playback.json() == from_files.json()
    assert from_playback.headers.get("content-range") == expected_content_range
    assert from_files.headers.get("content-range") == expected_content_range


@pytest.mark.parametrize("validator", ["etag", "last-modified"])
def test_If_Range_相符才回206(client: TestClient, monkeypatch, validator: str) -> None:
    """`If-Range` **相符 → 206**；不符 → **200 全量**。

    Why 两格都要：断点续传的客户端在文件换了之后必须拿到整段（而不是错位的半段）。
    两种校验器（强 ETag 与日期）都认——只钉 ETag 会漏掉"按日期续传"那半边。
    """
    seeded = _seed(client, "h.mp4")
    _stub_service(monkeypatch, client, _immediately(seeded))
    first = client.get(_url(SOURCE_URL))
    matched = first.headers[validator]

    hit = client.get(
        _url(SOURCE_URL), headers={"range": "bytes=0-3", "if-range": matched}
    )
    miss = client.get(
        _url(SOURCE_URL), headers={"range": "bytes=0-3", "if-range": '"nope"'}
    )

    assert hit.status_code == 206
    assert hit.headers["content-range"] == f"bytes 0-3/{SEEDED_SIZE}"
    assert miss.status_code == 200
    assert miss.content == SEEDED_PLAYBACK_BYTES


# ── 拒绝那一族：`source` 的取值与三段分派 ───────────────────────────


def test_没给source_400_连URL都不解(client: TestClient) -> None:
    """缺 `source` 直接 400（`SOURCE_REQUIRED_CODE`）——**第一句**判据，连 URL 解析都不做。"""
    response = client.get(VIDEO_PLAYBACK_ROUTE)

    assert response.status_code == 400
    assert response.headers["content-type"] == PLAIN_JSON_CONTENT_TYPE
    assert response.json() == {
        "code": SOURCE_REQUIRED_CODE,
        "message": SOURCE_REQUIRED_MESSAGE,
    }


@pytest.mark.parametrize("wire", ["source=", "source"])
def test_空source也是400(client: TestClient, wire: str) -> None:
    """判据是**假值**（空串 / 缺键都算）：`?source=` 与裸 `?source` 都回同一个 400。

    ⚠️ 裸键收到的是空串。
    """
    response = client.get(f"{VIDEO_PLAYBACK_ROUTE}?{wire}")

    assert response.status_code == 400
    assert response.json()["code"] == SOURCE_REQUIRED_CODE


@pytest.mark.parametrize("wire", ["//", "http://[", "http://exa%20mple.com/files/a.mp4"])
def test_不是URL_400_固定那句(client: TestClient, wire: str) -> None:
    r"""URL 解析抛错 ⇒ 400 `Invalid video playback source`（裸 catch）。

    ⚠️ 这一格**这条路由独有**：视频流那条拿到的是路径串，没有"解 URL"这一步，
    也就没有这条 400——所以它在这条路上是**第一个**出口，排在所有路径判据之前。
    """
    response = client.get(_url(wire))

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_SOURCE_CODE,
        "message": INVALID_SOURCE_MESSAGE,
    }


@pytest.mark.parametrize(
    ("wire", "message"),
    [
        # ★ 两条 400 都叫"你写的不是本地文件路由"，但**来路不同**：
        #   ① 判据层把 `..` 消掉 ⇒ `/a.mp4` 不再是 `/files/` 开头（根本没走到 safe_resolve）；
        #   ② 判据层没动它（`%2F` 不是分隔符）⇒ 解码后才成 `../..` ⇒ 真被 safe_resolve 拒。
        (COLLAPSED_SOURCE, NOT_LOCAL_ROUTE_MESSAGE),
        ("a.mp4", NOT_LOCAL_ROUTE_MESSAGE),
        ("https:files/a.mp4", NOT_LOCAL_ROUTE_MESSAGE),
        ("/api/thumbnail/a.mp4", NOT_LOCAL_ROUTE_MESSAGE),
        (TRAVERSAL_SOURCE, PATH_TRAVERSAL_MESSAGE),
    ],
)
def test_路径判据的两条400_句子不同(
    client: TestClient, wire: str, message: str
) -> None:
    """两条 400 的句子不同：不是本地文件路由 / 越界。

    ★ `TRAVERSAL_SOURCE` 那一行**必须发两遍 `%25`**（线上是 `%252F`）：
    Starlette 会先解一层，只发一遍的话路由收到的是 `/files/../../x.mp4`，
    点段被 URL 层消掉 ⇒ 落到「不是本地文件路由」⇒ **这一行红**（句子回的是
    `视频回放源必须使用本地文件路由`）。见模块 docstring 的查询串解码表。
    """
    response = client.get(_url(wire))

    assert response.status_code == 400
    assert response.json()["message"] == message


def test_坏转义_400_两句分开(client: TestClient) -> None:
    """解码抛错：**路径**那句是 `视频路径格式非法`，
    **资产 id** 那句是 `资产 id 格式非法`。

    两句都在同一个路由处理里、都是 400，靠**前缀**分流——所以这一格同时钉
    "前缀判断发生在解码之前"（`/files/id/%zz` 进的是资产支，不是路径支）。
    """
    path = client.get(_url(MALFORMED_PATH_SOURCE))
    asset = client.get(_url(MALFORMED_ASSET_ID_SOURCE))

    assert path.status_code == asset.status_code == 400
    assert path.json() == {
        "code": MALFORMED_PATH_CODE,
        "message": MALFORMED_PATH_MESSAGE,
    }
    assert asset.json() == {
        "code": MALFORMED_ASSET_ID_CODE,
        "message": MALFORMED_ASSET_ID_MESSAGE,
    }


def test_资产id非法_400(client: TestClient) -> None:
    """空 id 与 id 里带 `/` 都拒。

    ⚠️ `a%252Fb` 出网 → 路由收到 `/files/id/a%2Fb` → 解码得 `a/b` ⇒ 含 `/` ⇒ 400。
    直接发 `%2F` 的话 Starlette 先解掉，`/files/id/a/b` 会变成**另一个 id**（`a/b` 也是含 `/`）
    ——结果相同，但来路不同（那条是"路由看到的就已经是斜杠"）。这里走的是
    **解码之后**才判斜杠的那一支。
    """
    response = client.get(_url(SLASHED_ASSET_ID_SOURCE))

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_ASSET_ID_CODE,
        "message": INVALID_ASSET_ID_MESSAGE,
    }


def test_资产查不到_404_句子是Asset_not_found(client: TestClient) -> None:
    """资产查不到 → 404 `Asset not found`。

    ⚠️ 与"文件不在"那条 404 **不是同一句**（见下一条）。用**真服务**跑：空 vault 里
    没有这个 id ⇒ `asset_resolve` 回 `None`（`src/canvas/vault.py` 的 `asset_resolve`）。
    """
    response = client.get(_url("/files/id/does-not-exist"))

    assert response.status_code == 404
    assert response.headers["content-type"] == PLAIN_JSON_CONTENT_TYPE
    assert response.json() == {
        "code": ASSET_NOT_FOUND_CODE,
        "message": ASSET_NOT_FOUND_MESSAGE,
    }


def test_两条404的句子不同(client: TestClient) -> None:
    """★★ **这条路由最容易抄错的地方**：两条 404 来路不同、句子不同、`code` 也不同。

    - `/files/id/<id>` 查不到 → `Asset not found`（资产库那一支）；
    - `/files/<path>` 盘上没有 → `File not found`（`get_video_playback_for_absolute_path`
      里 stat 失败，两条路由**共用**那一句）。

    把它们"统一"成一句，前端就分不清"这个资产没了"与"这个路径写错了"——
    而两者要用户做的事完全不同。
    """
    file_missing = client.get(_url("/files/media/missing.mp4"))
    asset_missing = client.get(_url("/files/id/does-not-exist"))

    assert file_missing.status_code == asset_missing.status_code == 404
    assert file_missing.json() == {
        "code": FILE_NOT_FOUND_CODE,
        "message": FILE_NOT_FOUND_MESSAGE,
    }
    assert asset_missing.json() == {
        "code": ASSET_NOT_FOUND_CODE,
        "message": ASSET_NOT_FOUND_MESSAGE,
    }
    assert file_missing.json() != asset_missing.json()


def test_扩展名不对_400_句子里带扩展名(client: TestClient) -> None:
    r"""扩展名不支持 → 400，句子 `Unsupported file type for video stream: ${ext}`。

    ⚠️ 句子说的是 **video stream**——这条路由**也是**这么说的（它复用的就是
    `get_video_playback_for_absolute_path` 里那句话）。**保持原句，不"顺手改对"**：
    改句子就是改前端能看见的东西。
    """
    response = client.get(_url("/files/media/note.txt"))

    assert response.status_code == 400
    assert response.json() == {
        "code": VIDEO_STREAM_UNSUPPORTED_TYPE_CODE,
        "message": "Unsupported file type for video stream: .txt",
    }


def test_ffmpeg没配_500_句子里有怎么配(client: TestClient, monkeypatch) -> None:
    """没配时**明确报错 + 告诉人改哪个变量**，不静默（本仓库新增的状态）。

    与缩略图/视频流两条路**同一个码**（三条路对同一个部署问题是同一句人话）。
    ⚠️ 随包那份会兜底 ⇒ `delenv` 单独造不出"没配"，要连兜底一起藏。
    """
    hide_bundled_tools(monkeypatch)
    monkeypatch.delenv("FFMPEG_PATH", raising=False)
    response = client.get(_url(SOURCE_URL))

    assert response.status_code == 500
    assert response.headers["content-type"] == PLAIN_JSON_CONTENT_TYPE
    body = response.json()
    assert body["code"] == FFMPEG_UNAVAILABLE_CODE
    assert "FFMPEG_PATH" in body["message"]


def test_生成不出来_404_带ffmpeg的原话(client: TestClient, monkeypatch) -> None:
    r"""生成失败 → 404，句子 `视频流生成失败：${err.message}`。

    句子是**服务层**拼好的：异常类自己套模板、入参只要 ffmpeg 的报错文本，路由**只把它
    放进体里**——这一格钉的就是"别再包一层"。包一层的世界是
    `视频流生成失败：视频流生成失败：…`。
    """
    error = VideoStreamGenerationFailedError("Invalid data found when processing input")
    _stub_service(monkeypatch, client, _raise(error))

    response = client.get(_url(SOURCE_URL))

    assert response.status_code == 404
    assert response.json() == {
        "code": VIDEO_STREAM_GENERATION_FAILED_CODE,
        "message": "视频流生成失败：Invalid data found when processing input",
    }


def test_回路径时文件已经没了_404_不静默500(client: TestClient, monkeypatch) -> None:
    """服务回了路径，但出网前文件没了（有人清了缓存目录）——按"生成不出来"回，**不**静默 500。

    缓存目录是共享的普通目录，文件在出网前被清掉这一格更常见，所以单独钉一条。
    """
    gone = _workspace_of(client) / "gone.mp4"
    _stub_service(monkeypatch, client, _immediately(gone))

    response = client.get(_url(SOURCE_URL))

    assert response.status_code == 404
    body = response.json()
    assert body["code"] == VIDEO_STREAM_GENERATION_FAILED_CODE
    assert body["message"] == VANISHED_MESSAGE_TEMPLATE.format(stream_path=gone)


# ── ★ 作业门忙：这条路由独有的 503 ──────────────────────────────────


def test_作业门忙_503_带retry_after且体里没有code(client: TestClient, monkeypatch) -> None:
    """★★ **这条路由独有的一格**：作业门忙 → 503。

    三个"是"与一个"没有"，每一个都与视频流那条**刚好相反**：

    - 状态码 503；
    - **有** `Retry-After: 2`；
    - 体是控制器**手写**的 `{statusCode, message}` —— 所以**没有** `code` 键；
    - 句子用 `ThumbnailBusyError` 自己带的那一句。

    视频流那条的 503 是另一套错误出口：**没有** `Retry-After`、
    体里**有** `code`。把两条"统一"起来就是加戏（表 #31）。
    """
    _stub_service(monkeypatch, client, _raise(ThumbnailBusyError()))

    response = client.get(_url(SOURCE_URL))

    assert response.status_code == BUSY_STATUS_CODE == 503
    assert response.headers["retry-after"] == RETRY_AFTER_VALUE == "2"
    assert response.headers["content-type"] == PLAIN_JSON_CONTENT_TYPE
    assert response.json() == {
        "statusCode": BUSY_STATUS_CODE,
        "message": "缩略图生成繁忙，请重试",
    }
    assert "code" not in response.json()


# ── ★ 资产那一支：`/files/id/<id>` ──────────────────────────────────


def test_资产命中_把绝对路径交给服务层(client: TestClient, monkeypatch) -> None:
    """★ 这条路由比视频流那条**多的一整支**：`/files/id/<id>` → 资产库 `resolve`
    ⇒ 绝对路径 ⇒ 继续走同一个 `get_video_playback_for_absolute_path`。

    钉两件事：① 走的是**资产库**不是工作区（`asset_resolve` 的 `path` 列 join 到工作区根）；
    ② 传给服务层的是**绝对路径**（服务层拿到的是解析后的 `file_path`）。
    """
    row = _enroll(client, os.path.join("media", "clip.mp4"))
    seeded = _seed(client, "asset.mp4")
    calls = _stub_service(monkeypatch, client, _immediately(seeded))

    response = client.get(_url(f"/files/id/{row['id']}"))

    assert response.status_code == 200
    expected = os.path.normpath(str(_workspace_of(client) / "media" / "clip.mp4"))
    assert calls == [(expected, 1080)]


@pytest.mark.parametrize(
    ("asset_id", "wire_asset_id", "relative"),
    [
        # ★ 中文 id 走的是**两遍编码**：出网时 httpx 编成 `%E4%B8%AD%E6%96%87` → Starlette
        #   解回 `中文`（路由看到的是未编码的字符）→ URL 层再编成 `%E4%B8%AD%E6%96%87` →
        #   再解码回 `中文` ⇒ 查得到。少任何一遍都对不上。
        ("中文", "%E4%B8%AD%E6%96%87", "media/clip.mp4"),
        # 空格同理（URL 层的 `%20` 是"路径里不能有裸空格"那条规则，与查询串那层无关）。
        ("a b", "a%20b", "media/clip.mov"),
    ],
)
def test_资产id编码过也认(
    client: TestClient, monkeypatch, asset_id: str, wire_asset_id: str, relative: str
) -> None:
    """资产 id 先解码再查库。

    Why 用直接种行的方式而不是 `enroll_asset`：入册那条路的 id 是自动生成的十六进制串
    （编不编码一个样），**咬不住**这一格。这里要的是"库里那行就叫 `中文`，线上来的是
    `%E4%B8%AD%E6%96%87`"——不解码就查不到。

    用 `Vault.insert_row_and_persist`（"只给形状、不真入册"的那一个公开写口）种行。
    """
    workspace = _workspace_of(client)
    assert Vault(workspace).insert_row_and_persist(
        {
            "id": asset_id,
            # vault 的 `path` 列**只存 POSIX**（`canvas/vault.py` 模块头那条：
            # 归一排在查之前，否则精确匹配会静默查不到）。
            "path": relative,
            "type": "video",
            "name": os.path.basename(relative),
            "time": "2026-09-25T00:00:00.000Z",
            "fileSize": SEEDED_SIZE,
            "metadata": {},
        }
    )
    seeded = _seed(client, "asset2.mp4")
    calls = _stub_service(monkeypatch, client, _immediately(seeded))

    response = client.get(_url(f"/files/id/{wire_asset_id}"))

    assert response.status_code == 200
    assert calls == [(os.path.normpath(str(workspace / relative)), 1080)]


# ── 真跑：真视频按 Range 流出去（没配那一对可执行文件就 skip）────────


def test_真ffmpeg_真视频按Range流出去(client: TestClient, workspace: Path) -> None:
    """★ 真跑：造一段真 h264 视频 → 三次请求（无 Range / 带 Range / 越界 Range）。

    素材是 h264/320x240/无音轨，默认上限 **1080** ⇒ 240 ≤ 1080 ⇒ **direct**
    （源文件本身就发出去，一个字节都不落盘）——这正是画布上"边下边播"最常走的那条路。
    h264 素材非 libx264 不可（`make_h264_video` 造不出来会 skip，不猜）。

    ⚠️ 与视频流那条真跑**同一格**，但入参多了一层：`source` 是 URL
    （`/files/media/real.mp4`），所以这条同时证了"URL 层没把路径改坏"。
    """
    from media_probe_support import require_ffmpeg, require_ffprobe

    require_ffmpeg()
    require_ffprobe()  # direct 那一格靠真探测结论判
    source = make_h264_video(workspace / "media" / "real.mp4")
    size = source.stat().st_size

    whole = client.get(_url("/files/media/real.mp4"))
    partial = client.get(_url("/files/media/real.mp4"), headers={"range": "bytes=0-3"})
    over = client.get(_url("/files/media/real.mp4"), headers={"range": f"bytes={size}-"})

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
