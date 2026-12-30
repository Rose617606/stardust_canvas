"""波形路由（`src/server/routers/audio_peaks.py`）：参数解析、拒绝那一族的出网形状、
成功那一格的体与头。

## 期望值

`_buckets` 那一组 23 行读数表取自 `tests/canvas/audio_peaks_cases.py` 的
`CLAMP_CASES`；本文件把它整段走 HTTP 喂进去，钉的是"HTTP → 解析那一格"的整跳。

## 这个夹具管什么

`client` fixture 用真 `create_app`（不自挂 `include_router`），所以它管的是
**路由体**：参数解析、七种拒绝的出网形状、成功那一格的体与头；`app.py` 的接线
也在它的覆盖里——`audio_peaks_router` 从 `app.py` 上掉了，这里会红。

## Content-Type 每一格都核，不是一刀切

本条路由**每一格**都该是 `application/json`：成功那格是序列化后的 JSON 体，
其余各格是错误体 JSON——所以每个用例都显式断言这一格，不靠"成功那格对了就都对了"。
这与媒体路由不同：那条只有成功格是 `video/mp4`，其余各格不是。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from canvas.audio_peaks_service import (
    DEFAULT_PEAKS_BUCKETS,
    MAX_PEAKS_BUCKETS,
    MIN_PEAKS_BUCKETS,
    AudioPeaksInvalidBucketsError,
    get_audio_peaks_service,
    peaks_json,
)
from canvas.ffmpeg_tools import ENV_FFMPEG_PATH, FfmpegFailedError
from canvas.thumbnail_service import ThumbnailBusyError
from server.app import create_app
from server.routers import audio_peaks
from server.routers.audio_peaks import (
    AUDIO_PEAKS_BUSY_CODE,
    AUDIO_PEAKS_CONTENT_TYPE,
    AUDIO_PEAKS_FAILED_CODE,
    AUDIO_PEAKS_INVALID_BUCKETS_CODE,
    AUDIO_PEAKS_ROUTE,
    AUDIO_PEAKS_UNSUPPORTED_TYPE_CODE,
    BUSY_STATUS_CODE,
)
from server.routers.thumbnail import (
    FFMPEG_UNAVAILABLE_CODE,
    FILE_NOT_FOUND_CODE,
    FILE_NOT_FOUND_MESSAGE,
    PATH_TRAVERSAL_CODE,
    PATH_TRAVERSAL_MESSAGE,
)
from server.routers.video_stream import PATH_REQUIRED_CODE, PATH_REQUIRED_MESSAGE

# ⚠️ 跨目录借语料（`tests/canvas/audio_peaks_cases.py`）：本仓库 `tests/` 下没有
# conftest.py，两个目录的测试文件互不可见——挂一行 `sys.path` 比抄第二份 23 行
# 读数表便宜，也比抄强（抄一份就是两处会各自漂）。`tests/server/test_thumbnail_routes.py`
# 也这样挂 `tests/canvas`。
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "canvas"))

from audio_peaks_cases import CLAMP_CASES  # noqa: E402
from media_probe_support import hide_bundled_tools  # noqa: E402

JSON_CONTENT_TYPE = "application/json"

# 只对**路由体**负责的夹具：真文件在盘上（拒绝那几格要真 stat 得到），
# 但一个字节的音频内容都不需要——解码那一步在本文件里全是替身。
UNSUPPORTED_NAME = "note.txt"
AUDIO_NAME = "tone.wav"


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """真工作区：`<ws>/canvas.json` 的父目录就是工作区根。"""
    ws = tmp_path / "workspace"
    (ws / "media").mkdir(parents=True)
    # 扩展名对、内容不对：走得到"没配 ffmpeg"那一格（本文件里它**就是**被测物）。
    (ws / "media" / AUDIO_NAME).write_bytes(b"not really audio")
    # 扩展名不对（视频与文本各一份：这条路由只吃音频）。
    (ws / "media" / UNSUPPORTED_NAME).write_text("hello", encoding="utf-8")
    (ws / "media" / "clip.mp4").write_bytes(b"not really video")
    return ws


@pytest.fixture
def client(workspace: Path):
    app = create_app(workspace / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def workspace_dir(client: TestClient) -> Path:
    return Path(str(client.app.state.canvas_service.workspace_dir))


def _service_for(client: TestClient):
    """这条路由**实际会用到的那个**服务实例（同一把 realpath 钥匙）。"""
    return get_audio_peaks_service(
        Path(str(client.app.state.canvas_service.workspace_dir))
    )


def _stub_service(monkeypatch, client: TestClient, handler):
    """换掉服务实例的 `get_audio_peaks`，并把每次调用的参数记下来。

    Why 打这一层桩：要钉的是**路由层的映射**（哪个异常 → 哪个状态码/体/头）。
    桩打在服务门口 ⇒ 解码那件事看不见了，但它已由服务层那一族与真跑用例钉过。
    """
    service = _service_for(client)
    calls: list[tuple[str, int]] = []

    async def fake_get_audio_peaks(rel_path: str, buckets: int):
        calls.append((rel_path, buckets))
        return await handler(rel_path, buckets)

    monkeypatch.setattr(service, "get_audio_peaks", fake_get_audio_peaks)
    return calls


def _returning(payload: dict[str, Any]):
    async def handler(rel_path: str, buckets: int):
        return payload

    return handler


def _raising(error: BaseException):
    async def handler(rel_path: str, buckets: int):
        raise error

    return handler


# ── 200 与出网形状 ──────────────────────────────────────────────────


def test_路由路径_自带api前缀() -> None:
    """路径**写死**断言一次：`AUDIO_PEAKS_ROUTE` 必须自带 `api/` 前缀。

    Why 非写这一条不可：本文件其余用例都用 `AUDIO_PEAKS_ROUTE` 这个常量发请求，
    所以常量本身改错了（少一段、多一段前缀）它们**全绿**——那是"测试跟着实现走"
    的经典窟窿（同族：`app.py` 接线时若再给这条路由加一次 `api/` 前缀，
    就变成 `/api/api/asset/peaks`，本文件的用例照样全绿）。
    """
    assert AUDIO_PEAKS_ROUTE == "/api/asset/peaks"


def test_成功_200_json体固定同一串(client: TestClient, monkeypatch) -> None:
    """成功那一格：体是紧凑的 JSON 串（整值不带小数尾）。

    ⚠️ 体**不是** `JSONResponse` 再 `dumps` 一遍的产物：那样静音桶的 `0` 会写成
    `0.0`，整值 `duration` 同理。这里两个桶正好是"整值与负整值"，
    是这条断言挑得最刁的一格。
    """
    payload = {"peaks": [[0.0, -1.0, 0.5]], "duration": 2.0}
    calls = _stub_service(monkeypatch, client, _returning(payload))
    response = client.get(AUDIO_PEAKS_ROUTE, params={"path": f"media/{AUDIO_NAME}"})
    assert response.status_code == 200
    assert response.headers["content-type"] == AUDIO_PEAKS_CONTENT_TYPE
    assert response.text == '{"peaks":[[0,-1,0.5]],"duration":2}'
    assert response.text == peaks_json(payload)
    assert len(response.content) == 35
    assert response.content == response.text.encode("utf-8")
    assert calls == [(f"media/{AUDIO_NAME}", DEFAULT_PEAKS_BUCKETS)]


def test_成功_head_同头无体(client: TestClient, monkeypatch) -> None:
    """HEAD 与 GET 走同一条处理链：同状态码、同头（类型 + 长度），体为空。

    播放器/前端就是靠 HEAD 探长度的。
    """
    payload = {"peaks": [[0.25]], "duration": 1.5}
    _stub_service(monkeypatch, client, _returning(payload))
    get_response = client.get(AUDIO_PEAKS_ROUTE, params={"path": f"media/{AUDIO_NAME}"})
    head_response = client.head(AUDIO_PEAKS_ROUTE, params={"path": f"media/{AUDIO_NAME}"})
    assert head_response.status_code == 200
    assert head_response.headers["content-type"] == JSON_CONTENT_TYPE
    assert head_response.headers["content-length"] == get_response.headers["content-length"]
    assert head_response.content == b""


# ── 400 三格 + 一格外网到不了的 ─────────────────────────────────────


@pytest.mark.parametrize("query", [{}, {"path": ""}], ids=["missing", "empty"])
def test_缺path_400(client: TestClient, monkeypatch, query: dict) -> None:
    """缺 `path` 与 `path` 为空串都回 400，句子与视频流那条是同一句。

    判据是**假值**：没给（`None`）与空串都算没给。句子相同——所以借它的常量，
    不写第二份。连服务都不该被调到（下面的 `calls` 断言）。
    """
    calls = _stub_service(monkeypatch, client, _returning({"peaks": [[]], "duration": 0}))
    response = client.get(AUDIO_PEAKS_ROUTE, params=query)
    assert response.status_code == 400
    assert response.headers["content-type"] == JSON_CONTENT_TYPE
    assert response.json() == {
        "code": PATH_REQUIRED_CODE,
        "message": PATH_REQUIRED_MESSAGE,
    }
    assert calls == []


def test_越界路径_400(client: TestClient) -> None:
    """越界路径回 400——**不打卡**，走真服务。

    判据只有一份（借缩略图那条路的 `_safe_resolve`），这里验的是"它确实会在这里响"。
    """
    response = client.get(AUDIO_PEAKS_ROUTE, params={"path": "../outside.wav"})
    assert response.status_code == 400
    assert response.headers["content-type"] == JSON_CONTENT_TYPE
    assert response.json() == {
        "code": PATH_TRAVERSAL_CODE,
        "message": PATH_TRAVERSAL_MESSAGE,
    }


@pytest.mark.parametrize(
    "name,extension",
    [(UNSUPPORTED_NAME, ".txt"), ("clip.mp4", ".mp4")],
    ids=["text", "video"],
)
def test_非音频_400(client: TestClient, name: str, extension: str) -> None:
    """非音频扩展名回 400——**不打卡**，走真服务。

    ⚠️ **视频也拒**：把它当"缩略图的兄弟"去抄判据（那条吃 video+audio）
    就会连视频一起放进来。两行参数化就是这条边界的两侧。
    """
    response = client.get(AUDIO_PEAKS_ROUTE, params={"path": f"media/{name}"})
    assert response.status_code == 400
    assert response.headers["content-type"] == JSON_CONTENT_TYPE
    assert response.json() == {
        "code": AUDIO_PEAKS_UNSUPPORTED_TYPE_CODE,
        "message": f"Unsupported file type for audio peaks: {extension}",
    }


def test_buckets越界_400_但外网到不了(client: TestClient, monkeypatch) -> None:
    """服务层 buckets 闸的异常映射。

    ⚠️ **从这条路到不了**：`parse_peaks_buckets` 刚把它夹进 [50,4096] 且替掉 NaN。
    所以这里打服务桩把这个异常**造出来**，验的是"万一有别的接线进来，它不会漏成
    一格裸 500"。台账里按"外网无牙"登记。
    """
    _stub_service(monkeypatch, client, _raising(AudioPeaksInvalidBucketsError()))
    response = client.get(AUDIO_PEAKS_ROUTE, params={"path": f"media/{AUDIO_NAME}"})
    assert response.status_code == 400
    assert response.headers["content-type"] == JSON_CONTENT_TYPE
    assert response.json() == {
        "code": AUDIO_PEAKS_INVALID_BUCKETS_CODE,
        "message": "buckets must be between 50 and 4096",
    }


# ── 404 ─────────────────────────────────────────────────────────────


def test_文件不在_404(client: TestClient) -> None:
    """文件不在（`stat` 的 ENOENT）→ 404 `File not found`——**不打卡**，走真服务。

    ⚠️ 体是**非空**的（标准错误体），不是 `/files/` 那条路上那三个 404 空体。
    """
    response = client.get(AUDIO_PEAKS_ROUTE, params={"path": "media/nope.wav"})
    assert response.status_code == 404
    assert response.headers["content-type"] == JSON_CONTENT_TYPE
    assert response.json() == {
        "code": FILE_NOT_FOUND_CODE,
        "message": FILE_NOT_FOUND_MESSAGE,
    }


# ── 503：★ 这一条与缩略图/播放**不同** ──────────────────────────────


def test_门忙_503_没有RetryAfter(client: TestClient, monkeypatch) -> None:
    """★ 这条路由**不接** busy 异常：忙那一格回 503，**不带 `Retry-After`**。

    缩略图与播放那两条路由会把忙翻译成带 `Retry-After` 的响应——**这条没有**。
    于是忙那一格冒泡到全局异常兜底，成为 `{"code":…,"message":…}` 的 JSON。

    `Retry-After` 那一句断言是本用例的重点：与缩略图那条路共用 503 处理就会多出这个头，
    而多出来的头会真的改变客户端行为（前端/播放器会照它去退避重试）。
    """
    _stub_service(monkeypatch, client, _raising(ThumbnailBusyError()))
    response = client.get(AUDIO_PEAKS_ROUTE, params={"path": f"media/{AUDIO_NAME}"})
    assert response.status_code == BUSY_STATUS_CODE == 503
    assert response.headers["content-type"] == JSON_CONTENT_TYPE
    assert "retry-after" not in response.headers
    assert response.json() == {
        "code": AUDIO_PEAKS_BUSY_CODE,
        "message": "缩略图生成繁忙，请重试",
    }


# ── 500 两格 ────────────────────────────────────────────────────────


def test_ffmpeg没配_500_句子说得清怎么配(
    client: TestClient, monkeypatch, workspace: Path
) -> None:
    """★ ffmpeg **不在**时给**清楚可执行**的错误。

    **不打卡，走真服务**——这条要的正是"整条链路都不吞"这件事：
    路由 → 服务 → `ffmpeg_executable()` → `FfmpegNotConfiguredError`。
    句子必须点名 `FFMPEG_PATH`，且**不能**是 `Internal server error`。
    ⚠️ 2026-09-28 起随包那份会兜底 ⇒ `delenv` 单独造不出"没配"，要连兜底一起藏。
    """
    hide_bundled_tools(monkeypatch)
    monkeypatch.delenv(ENV_FFMPEG_PATH, raising=False)
    response = client.get(AUDIO_PEAKS_ROUTE, params={"path": f"media/{AUDIO_NAME}"})
    assert response.status_code == 500
    assert response.headers["content-type"] == JSON_CONTENT_TYPE
    body = response.json()
    assert body["code"] == FFMPEG_UNAVAILABLE_CODE
    assert ENV_FFMPEG_PATH in body["message"]
    assert "Internal server error" not in body["message"]


def test_解码失败_500_句子带原因(client: TestClient, monkeypatch) -> None:
    """非零退出 / 超时 / 超 64 MiB 那一族：500，且体里带解码器的报错句子。

    ⚠️ **这里故意不走通用兜底**：那三种失败若只回一句 `Internal server error`，
    调用方无法分流；我们把报错句子放进 `message` 里——这是本仓库的错误体契约。
    状态码 500 **不动**，句子本身与 `FfmpegFailedError` 的固定格式相同。
    """
    _stub_service(
        monkeypatch,
        client,
        _raising(FfmpegFailedError("ffmpeg", 1, "decoder exploded")),
    )
    response = client.get(AUDIO_PEAKS_ROUTE, params={"path": f"media/{AUDIO_NAME}"})
    assert response.status_code == 500
    assert response.headers["content-type"] == JSON_CONTENT_TYPE
    body = response.json()
    assert body["code"] == AUDIO_PEAKS_FAILED_CODE
    assert body["message"] == "ffmpeg 退出码 1：decoder exploded"


def test_未预期的异常_500_但类型不同(workspace: Path, monkeypatch) -> None:
    """**登记一条偏差**：非 ffmpeg 的意外异常走全局兜底。

    全局 `exception_handler(Exception)` 把漏网异常收成
    `{"code":"INTERNAL_ERROR","message":...}` JSON（`application/json`）。
    ⚠️【2026-10-07 订正】这条登记原先钉的是 Starlette 默认的 `text/plain`
    `Internal Server Error`；B-5（全局异常兜底）落地后，兜底体改钉上面的 JSON 形状。
    """
    app = create_app(workspace / "canvas.json")

    async def exploding(rel_path: str, buckets: int):
        raise RuntimeError("something nobody expected")

    monkeypatch.setattr(_service_for_type(workspace), "get_audio_peaks", exploding)
    with TestClient(app, raise_server_exceptions=False) as raw_client:
        response = raw_client.get(
            AUDIO_PEAKS_ROUTE, params={"path": f"media/{AUDIO_NAME}"}
        )
    assert response.status_code == 500
    assert response.headers["content-type"].startswith("application/json")
    body = response.json()
    assert body["code"] == "INTERNAL_ERROR"


def _service_for_type(workspace: Path):
    """给"另起一个 app"的用例用：按工作区根取那个服务实例。"""
    return get_audio_peaks_service(workspace)


# ── buckets：23 行读数表整段走 HTTP ─────────────────────────────────


@pytest.mark.parametrize(
    "raw_value,expected",
    [case[1:] for case in CLAMP_CASES],
    ids=[case[0] for case in CLAMP_CASES],
)
def test_buckets_从查询串一路到服务层(
    client: TestClient, monkeypatch, raw_value: object, expected: int
) -> None:
    """★ 23 行读数表**整段走 HTTP**，钉的是解析与夹紧的整跳。

    语料里 `None` 代表查询串里没有 `buckets`、`""` 代表 `?buckets=`、
    数组代表重复键——三格在这里都按**真实的查询串**喂进去，
    而不是直接调 `parse_peaks_buckets`。这样钉住的才是"HTTP → 解析那一格"的整跳。

    `?buckets=3.7` → 50、`?buckets=0x20` → 50、`?buckets=200abc` → 200 这几行最能说明
    "前缀解析而不是整串数值转换"；四行超长数字串说明"溢出成 ±Infinity 之后
    被夹紧救回来"。
    """
    calls = _stub_service(monkeypatch, client, _returning({"peaks": [[]], "duration": 0}))
    params: list[tuple[str, str]] = [("path", f"media/{AUDIO_NAME}")]
    if raw_value is not None:
        values = raw_value if isinstance(raw_value, list) else [raw_value]
        params += [("buckets", str(value)) for value in values]
    response = client.get(AUDIO_PEAKS_ROUTE, params=params)
    assert response.status_code == 200
    assert calls == [(f"media/{AUDIO_NAME}", expected)]


def test_buckets夹紧的两端_就是那两个常量(client: TestClient, monkeypatch) -> None:
    """夹紧的两端与常量绑定：下界 `MIN_PEAKS_BUCKETS`、上界 `MAX_PEAKS_BUCKETS`。

    这条把"端点值本身"钉住（`50` 与 `50.0` 共用同一格、但 `MIN_PEAKS_BUCKETS` 改了
    这条会跟着变——所以它证的是"用的就是那两个常量"，不是"50 这个数字写死了"）。
    """
    calls = _stub_service(monkeypatch, client, _returning({"peaks": [[]], "duration": 0}))
    client.get(AUDIO_PEAKS_ROUTE, params={"path": f"media/{AUDIO_NAME}", "buckets": "1"})
    client.get(
        AUDIO_PEAKS_ROUTE, params={"path": f"media/{AUDIO_NAME}", "buckets": "100000"}
    )
    assert [buckets for _, buckets in calls] == [MIN_PEAKS_BUCKETS, MAX_PEAKS_BUCKETS]
