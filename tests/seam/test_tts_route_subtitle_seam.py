r"""E-⑨ 同步口字幕接缝：T2A 回体 `subtitle_file` → 下载/落盘 → 路由 `subtitle_path`。

## 本文件钉住的缺口（路由级）

字幕的三条给出方式（内联 JSON、同主机 URL、跨主机 URL）只在适配器层有覆盖，
路由那一格还没有接上；本文件把整条链放进同一个用例。

E622：本文件把整条链钉住：
请求 → 真 `create_app` 路由 → 真选轨 → 真 `PlatformTtsSynthesizer` →
`POST /v1/t2a_v2` → 回体 `data.subtitle_file` → 下载/写盘 → 路由回体
`subtitle_path`（相对工作区、POSIX）。

## 真行为（逐格按源码钉，不按转述钉）

源码：`src/canvas/tts_cloud_platform.py` 的 `PlatformTtsSynthesizer.synthesize`
与 `_write_subtitle`；`src/server/routers/generation.py` 的 `_speak_once`。
`_write_subtitle` **吞掉** `TtsUpstreamError`／`OSError`，只记 warning：

| 上游给的 `subtitle_file` | 真行为 |
|---|---|
| 同主机 `https://` URL | 1 次 GET（带 `Authorization: Bearer`），字节落盘，回 `subtitle_path` |
| 跨主机 `https://` CDN URL | 1 次 GET（**不带**凭据，P-97 origin 作用域），字节落盘，回 `subtitle_path` |
| 下载非 2xx／断连 | `_download` 折 `TtsUpstreamError` → `_write_subtitle` 吞 → **201 无 `subtitle_path`**，音频仍在 |
| `https://` 下载 200 但不是合法 JSON | **不解析、不校验**——坏字节按下载内容写盘，**仍回 `subtitle_path`**（契约观察，不是待办） |
| 缺失／空串 | 零字幕请求，201 无 `subtitle_path`，音频正常 |
| 协议相对 `//host/x` | **拒绝**（P-115）：不下载、不把 URL 字面量当内联字幕写盘 ⇒ **201 无 `subtitle_path`**，零字幕请求（`_write_subtitle` 把 `TtsUpstreamError` 吞成 warning，音频可用优先） |
| 坏 IDNA `https://xn--a/x` | `_origin()` 在**发请求前**返回 None（P-98）⇒ `TtsUpstreamError` → 吞 ⇒ **201 无 `subtitle_path`**，零请求、零凭据外泄 |

★ 协议相对地址的判据同 P-99：只认 `http/https` 绝对地址。本文件的协议相对格
断言拒绝——不下载、不把 URL 字面量当内联字幕写盘、回体无 `subtitle_path`。

★ 字幕失败**不响**在 HTTP 面上（音频可用优先），但必须留 warning
日志（"不许静默失败"）——本文件对每条失败格都断言日志出现过、且日志不含测试凭据。

## 三张网（零真网）

| 件 | 做法 |
|---|---|
| 路由 | 真 `create_app` ＋ 真 `TestClient` |
| 平台适配器 | 真 `PlatformTtsSynthesizer`；只在构造时注入 `httpx.MockTransport` |
| 其余两轨 | 哨兵：一被构造就炸（选轨落错立刻响，绝不真出网） |

每个用例发请求**之前**先证账本为空（0 次上游请求、0 次构造），请求之后断言
完整的 `(method, host, path)` 序列。

## 不证明

- 不证明真实 CDN／DNS／TLS／代理层行为；
- 不证明重定向（另有 `tests/seam/test_cloud_download_redirect_variants.py`）；
- 不证明字幕内容语义（时间轴对不对、平台字幕格式）——本文件只管"字节是否与下载内容一致"；
- 不证明提交口后台任务的字幕路径（本文件只打同步口；两入口共用 `_speak_once`，
  但后台任务的时序另有测试线）。

## 隔离

产物只落 pytest `tmp_path`；工作区、资产中心根都在 tmp 下；假 key、零真网。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Final

import httpx
import pytest
from fastapi.testclient import TestClient

import canvas.tts_cloud_platform as platform_module
import canvas.tts_local as local_module
from canvas.cloud_http_common import ENV_TTS_CLOUD_API_KEY, ENV_TTS_CLOUD_BASE_URL
from canvas.media_asset_record import MEDIA_EDIT_OUTPUT_SUBDIR
from canvas.tts_cloud_platform import PLATFORM_T2A_PATH, PLATFORM_TTS_SUCCESS_STATUS
from canvas.tts_synthesizer import (
    ENV_TTS_PROVIDER,
    TRACK_CLOUD,
)
from server.app import create_app
from server.routers.generation import GENERATE_SPEECH_PATH

# ── 常量（不许魔法串）──────────────────────────────────────────────────

PLATFORM_HOST: Final = "platform.tts-subtitle-seam.invalid"
CDN_HOST: Final = "cdn.tts-subtitle-seam.invalid"
FAKE_API_KEY: Final = "sk-tts-subtitle-seam-fake-key"
PROMPT: Final = "同步口字幕接缝：这句话必须原样上线。"
FILENAME: Final = "seam-speech-subtitle"
EXPECTED_BACKEND: Final = "minimax_tts"

SAME_HOST_SUBTITLE_PATH: Final = "/subtitle/same-host.json"
CROSS_HOST_SUBTITLE_PATH: Final = "/subtitle/cross-host.json"
SHARED_SUBTITLE_PATH: Final = "/subtitle/download.json"

# T2A 回体：`data.audio` 是 hex；`extra_info.audio_length` 是毫秒。
AUDIO_BYTES: Final = b"PLATFORM-TTS-SUBTITLE-SEAM-AUDIO"
AUDIO_HEX: Final = AUDIO_BYTES.hex()
AUDIO_LENGTH_MS: Final = 1800
AUDIO_DURATION_SECONDS: Final = AUDIO_LENGTH_MS / 1000

# 下载回来的字幕（平台 URL 形态；HTTP 上就是 JSON 字节）。
SUBTITLE_OBJECT: Final[dict[str, Any]] = {
    "segments": [
        {"text": "同步口字幕", "time_begin": 0, "time_end": 900},
        {"text": "接缝钉子", "time_begin": 900, "time_end": 1800},
    ]
}
SUBTITLE_BYTES: Final = json.dumps(
    SUBTITLE_OBJECT, ensure_ascii=False, separators=(",", ":")
).encode("utf-8")

# 200 但不是 JSON：源码不解析字幕内容，按字节落盘。
BAD_JSON_BYTES: Final = b'{"segments": [ broken'

# 协议相对 URL：不是内联字幕，`_write_subtitle` 拒绝、不写盘。
PROTOCOL_RELATIVE_SUBTITLE: Final = f"//{CDN_HOST}/subtitle/protocol-relative.json"

# 坏 punycode：httpx 解析成功、读 `.host` 抛 idna.core.InvalidCodepoint（P-98）。
BAD_IDNA_SUBTITLE_URL: Final = "https://xn--a/subtitle/bad-idna.json"

# 已知承载凭据的头名（小写）。值里含 API key 的自定义头也由下面那只手抓。
CREDENTIAL_HEADER_NAMES: Final = frozenset(
    {"authorization", "token", "x-api-key", "api-key", "cookie"}
)

ENV_STARDUST_DATA_DIR: Final = "STARDUST_DATA_DIR"
ENV_STARDUST_ASSET_CENTER_DIR: Final = "STARDUST_ASSET_CENTER_DIR"
ENV_STARDUST_WORKSPACE_INSTANCE_ID: Final = "STARDUST_WORKSPACE_INSTANCE_ID"
ENV_STARDUST_WORKSPACE_GENERATION: Final = "STARDUST_WORKSPACE_GENERATION"

_MISSING: Final = object()

HttpHandler = httpx.Response | Callable[[httpx.Request], httpx.Response]
RouteKey = tuple[str, str, str]  # (method, host, path)
RequestEntry = tuple[str, str, str]


# ── 假上游：按 (method, host, path) 回体，并把每一跳依次记下 ─────────────


class _HttpLedger:
    """假上游。按 `(method, host, path)` 路由；没有对应路由的键回 404（同时留痕）。"""

    def __init__(self, routes: dict[RouteKey, HttpHandler]) -> None:
        self._routes = dict(routes)
        self.calls: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        key = (request.method, request.url.host or "", request.url.path)
        handler = self._routes.get(key)
        if handler is None:
            return httpx.Response(
                404, json={"error": f"unexpected request {list(key)}"}
            )
        return handler(request) if callable(handler) else handler

    @property
    def entries(self) -> list[RequestEntry]:
        return [
            (request.method, request.url.host or "", request.url.path)
            for request in self.calls
        ]


def _credential_header_names(headers: httpx.Headers, api_key: str) -> tuple[str, ...]:
    """请求里**可能承载凭据**的头名（小写、去重、排序）；绝不返回值本身。

    Why 同时按值查一遍：修复若把凭据改名（如自定义头）而不是删掉，按名字枚举会漏。
    """
    names = {
        name.lower()
        for name, value in headers.multi_items()
        if name.lower() in CREDENTIAL_HEADER_NAMES or api_key in value
    }
    return tuple(sorted(names))


def _t2a_reply(*, subtitle_file: Any = _MISSING) -> httpx.Response:
    """平台 T2A 成功回体；`subtitle_file` 只在用例给了时才出现。"""
    data: dict[str, Any] = {
        "audio": AUDIO_HEX,
        "status": PLATFORM_TTS_SUCCESS_STATUS,
    }
    if subtitle_file is not _MISSING:
        data["subtitle_file"] = subtitle_file
    return httpx.Response(
        200,
        json={
            "base_resp": {"status_code": 0, "status_msg": "success"},
            "data": data,
            "extra_info": {"audio_length": AUDIO_LENGTH_MS},
        },
    )


def _raise_disconnect(request: httpx.Request) -> httpx.Response:
    del request
    raise httpx.ConnectError("mock subtitle disconnect")


# ── 轨安装：平台真适配器 ＋ 其余两轨哨兵 ───────────────────────────────


@dataclass
class _PlatformProbe:
    ledger: _HttpLedger
    selections: list[str] = field(default_factory=list)
    instances: list[Any] = field(default_factory=list)


def _install_platform(
    monkeypatch: pytest.MonkeyPatch, *, ledger: _HttpLedger
) -> _PlatformProbe:
    """真 `PlatformTtsSynthesizer` ＋ 注入 MockTransport；记录构造次数。"""
    original = platform_module.PlatformTtsSynthesizer
    probe = _PlatformProbe(ledger=ledger)

    def factory(*args: Any, **kwargs: Any) -> Any:
        probe.selections.append("PlatformTtsSynthesizer")
        kwargs.setdefault(
            "http", httpx.AsyncClient(transport=httpx.MockTransport(ledger))
        )
        instance = original(*args, **kwargs)
        probe.instances.append(instance)
        return instance

    monkeypatch.setattr(platform_module, "PlatformTtsSynthesizer", factory)
    return probe


def _install_sentinels(monkeypatch: pytest.MonkeyPatch) -> None:
    """未选中的两轨：一被构造就炸——选轨落错立刻响，绝不真出网。"""

    def sentinel(class_name: str) -> Callable[..., Any]:
        def factory(*args: Any, **kwargs: Any) -> Any:
            del args, kwargs
            raise AssertionError(
                f"{class_name} 不该被构造：本件只允许平台轨（选轨落错）"
            )

        return factory

    monkeypatch.setattr(
        local_module, "LocalTtsSynthesizer", sentinel("LocalTtsSynthesizer")
    )


# ── 真工作区 ＋ 真 app ──────────────────────────────────────────────────


class _Scene:
    def __init__(self, workspace: Path, app: Any) -> None:
        self.workspace = workspace
        self.app = app

    def post(self, route: str, payload: dict[str, Any]) -> Any:
        with TestClient(self.app) as client:
            return client.post(route, json=payload)


@pytest.fixture(autouse=True)
def hermetic_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """清掉开发机上的残留配置；测试只吃自己给的那份输入。"""
    for name in (
        ENV_TTS_PROVIDER,
        ENV_TTS_CLOUD_BASE_URL,
        ENV_TTS_CLOUD_API_KEY,
        ENV_STARDUST_WORKSPACE_INSTANCE_ID,
        ENV_STARDUST_WORKSPACE_GENERATION,
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(ENV_STARDUST_DATA_DIR, str(tmp_path / "hub"))
    monkeypatch.setenv(ENV_STARDUST_ASSET_CENTER_DIR, str(tmp_path / "asset-center"))


@pytest.fixture
def scene(tmp_path: Path) -> _Scene:
    workspace = tmp_path / "ws"
    workspace.mkdir(parents=True)
    (workspace / "canvas.json").write_text(
        json.dumps(
            {"version": 1, "mode": "workflow", "nodes": [], "edges": []},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return _Scene(workspace, create_app(workspace / "canvas.json"))


def _set_cloud_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_TTS_PROVIDER, TRACK_CLOUD)
    monkeypatch.setenv(ENV_TTS_CLOUD_BASE_URL, f"https://{PLATFORM_HOST}")
    monkeypatch.setenv(ENV_TTS_CLOUD_API_KEY, FAKE_API_KEY)


def _sync_payload(filename: str = FILENAME) -> dict[str, Any]:
    return {
        "backend": "auto",
        "prompt": PROMPT,
        "filename": filename,
        "params": {
            "voice_id": "voice-subtitle-seam",
            "speed": "1.0",
            "language_boost": "zh",
        },
    }


def _audio_rel(filename: str = FILENAME) -> str:
    return f"{MEDIA_EDIT_OUTPUT_SUBDIR}/{filename}.mp3"


def _subtitle_rel(filename: str = FILENAME) -> str:
    return f"{MEDIA_EDIT_OUTPUT_SUBDIR}/{filename}_subtitle.json"


def _assert_audio_landed(scene: _Scene, body: dict[str, Any]) -> None:
    assert body["path"] == _audio_rel()
    assert (scene.workspace / body["path"]).read_bytes() == AUDIO_BYTES


def _assert_warned_about_subtitle(caplog: pytest.LogCaptureFixture) -> None:
    """字幕失败必须留痕（不许静默失败），且日志不夹带凭据。"""
    messages = [record.getMessage() for record in caplog.records]
    assert any("字幕" in message for message in messages), (
        "字幕失败没有留下 warning——静默吞掉会让真机排障无从下手。"
        f"捕获到的日志：{messages!r}"
    )
    assert FAKE_API_KEY not in caplog.text, "日志出现测试凭据（只报出现，不打印值）。"


# ── 1. 同主机 URL：T2A → GET（带 Bearer）→ 字幕落盘 → 回 subtitle_path ──


def test_同主机字幕_T2A后下载落盘_路由回subtitle_path(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    subtitle_url = f"https://{PLATFORM_HOST}{SAME_HOST_SUBTITLE_PATH}"
    ledger = _HttpLedger(
        {
            ("POST", PLATFORM_HOST, PLATFORM_T2A_PATH): (
                lambda request: _t2a_reply(subtitle_file=subtitle_url)
            ),
            ("GET", PLATFORM_HOST, SAME_HOST_SUBTITLE_PATH): (
                lambda request: httpx.Response(
                    200,
                    content=SUBTITLE_BYTES,
                    headers={"content-type": "application/json"},
                )
            ),
        }
    )
    probe = _install_platform(monkeypatch, ledger=ledger)
    _install_sentinels(monkeypatch)
    _set_cloud_env(monkeypatch)

    # 窗口先证：发请求之前，0 次上游、0 次构造。
    assert ledger.calls == []
    assert probe.selections == []

    response = scene.post(GENERATE_SPEECH_PATH, _sync_payload())

    assert response.status_code == 201, response.text
    body = response.json()
    # 键序固定：subtitle_path 在 duration 之后、backend_used 之前。
    assert list(body) == ["ok", "path", "duration", "subtitle_path", "backend_used"]
    assert body["ok"] is True
    assert body["duration"] == AUDIO_DURATION_SECONDS
    assert body["subtitle_path"] == _subtitle_rel()
    assert body["backend_used"] == EXPECTED_BACKEND
    _assert_audio_landed(scene, body)

    landed = scene.workspace / body["subtitle_path"]
    assert landed.read_bytes() == SUBTITLE_BYTES, (
        "落盘的字幕字节与下载内容不一致——回体 subtitle_path 指向的不是那一跳的产物。"
    )
    assert json.loads(landed.read_text(encoding="utf-8")) == SUBTITLE_OBJECT

    # 后断：恰好两跳（T2A → 字幕 GET），顺序与主机都钉死。
    assert ledger.entries == [
        ("POST", PLATFORM_HOST, PLATFORM_T2A_PATH),
        ("GET", PLATFORM_HOST, SAME_HOST_SUBTITLE_PATH),
    ]
    download = ledger.calls[1]
    assert download.method == "GET"
    assert download.headers["authorization"] == f"Bearer {FAKE_API_KEY}"
    assert "token" not in download.headers, "平台没有 token 头，不该出现"
    assert probe.selections == ["PlatformTtsSynthesizer"]


# ── 2. 凭据作用域：跨主机 CDN 不带；同主机正控带 ─────────────────────────


@pytest.mark.parametrize(
    ("subtitle_host", "expected_credentials"),
    [
        (PLATFORM_HOST, ("authorization",)),
        (CDN_HOST, ()),
    ],
    ids=["same-host-positive-control", "cross-host-cdn"],
)
def test_字幕下载凭据按origin作用域(
    scene: _Scene,
    monkeypatch: pytest.MonkeyPatch,
    subtitle_host: str,
    expected_credentials: tuple[str, ...],
) -> None:
    """跨主机（CDN）⇒ 零凭据；同主机 ⇒ 正控带 Bearer（防修复过度收成"一律不带"）。"""
    subtitle_url = f"https://{subtitle_host}{SHARED_SUBTITLE_PATH}"
    ledger = _HttpLedger(
        {
            ("POST", PLATFORM_HOST, PLATFORM_T2A_PATH): (
                lambda request: _t2a_reply(subtitle_file=subtitle_url)
            ),
            ("GET", subtitle_host, SHARED_SUBTITLE_PATH): (
                lambda request: httpx.Response(200, content=SUBTITLE_BYTES)
            ),
        }
    )
    probe = _install_platform(monkeypatch, ledger=ledger)
    _install_sentinels(monkeypatch)
    _set_cloud_env(monkeypatch)

    assert ledger.calls == []
    assert probe.selections == []

    response = scene.post(GENERATE_SPEECH_PATH, _sync_payload())

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["subtitle_path"] == _subtitle_rel()
    _assert_audio_landed(scene, body)
    assert (scene.workspace / body["subtitle_path"]).read_bytes() == SUBTITLE_BYTES, (
        "跨主机/同主机的字幕没有落盘——场景没走通，不能当凭据边界证据。"
    )

    assert ledger.entries == [
        ("POST", PLATFORM_HOST, PLATFORM_T2A_PATH),
        ("GET", subtitle_host, SHARED_SUBTITLE_PATH),
    ]
    download = ledger.calls[1]
    assert (
        _credential_header_names(download.headers, FAKE_API_KEY)
        == expected_credentials
    ), (
        "凭据没有按 origin 作用域发放（只报头名，不打印值）："
        f"host={subtitle_host!r} 实际 {_credential_header_names(download.headers, FAKE_API_KEY)!r}，"
        f"期望 {expected_credentials!r}。"
    )
    assert probe.selections == ["PlatformTtsSynthesizer"]


# ── 3. 字幕下载失败：音频成功优先，201 无 subtitle_path，但必须留痕 ──────


def test_字幕下载非2xx_音频仍成功_201无subtitle_path(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    subtitle_url = f"https://{PLATFORM_HOST}{SAME_HOST_SUBTITLE_PATH}"
    ledger = _HttpLedger(
        {
            ("POST", PLATFORM_HOST, PLATFORM_T2A_PATH): (
                lambda request: _t2a_reply(subtitle_file=subtitle_url)
            ),
            ("GET", PLATFORM_HOST, SAME_HOST_SUBTITLE_PATH): (
                lambda request: httpx.Response(500, json={"error": "mock 500"})
            ),
        }
    )
    probe = _install_platform(monkeypatch, ledger=ledger)
    _install_sentinels(monkeypatch)
    _set_cloud_env(monkeypatch)

    assert ledger.calls == []
    assert probe.selections == []

    with caplog.at_level(logging.WARNING):
        response = scene.post(GENERATE_SPEECH_PATH, _sync_payload())

    assert response.status_code == 201, response.text
    body = response.json()
    # 真行为：音频可用优先 ⇒ 回 201，字幕那格整个键不出现。
    assert list(body) == ["ok", "path", "duration", "backend_used"]
    assert "subtitle_path" not in body
    _assert_audio_landed(scene, body)
    assert not (scene.workspace / _subtitle_rel()).exists(), (
        "下载失败却留下字幕文件——这会是假成功。"
    )
    assert ledger.entries == [
        ("POST", PLATFORM_HOST, PLATFORM_T2A_PATH),
        ("GET", PLATFORM_HOST, SAME_HOST_SUBTITLE_PATH),
    ]
    _assert_warned_about_subtitle(caplog)


def test_字幕下载断连_音频仍成功_201无subtitle_path(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    subtitle_url = f"https://{PLATFORM_HOST}{SAME_HOST_SUBTITLE_PATH}"
    ledger = _HttpLedger(
        {
            ("POST", PLATFORM_HOST, PLATFORM_T2A_PATH): (
                lambda request: _t2a_reply(subtitle_file=subtitle_url)
            ),
            ("GET", PLATFORM_HOST, SAME_HOST_SUBTITLE_PATH): _raise_disconnect,
        }
    )
    probe = _install_platform(monkeypatch, ledger=ledger)
    _install_sentinels(monkeypatch)
    _set_cloud_env(monkeypatch)

    assert ledger.calls == []
    assert probe.selections == []

    with caplog.at_level(logging.WARNING):
        response = scene.post(GENERATE_SPEECH_PATH, _sync_payload())

    assert response.status_code == 201, response.text
    body = response.json()
    assert list(body) == ["ok", "path", "duration", "backend_used"]
    assert "subtitle_path" not in body
    _assert_audio_landed(scene, body)
    assert not (scene.workspace / _subtitle_rel()).exists()
    assert ledger.entries == [
        ("POST", PLATFORM_HOST, PLATFORM_T2A_PATH),
        ("GET", PLATFORM_HOST, SAME_HOST_SUBTITLE_PATH),
    ]
    _assert_warned_about_subtitle(caplog)


def test_字幕下载200但非JSON_按字节落盘不校验(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """真行为钉死：URL 下载只写字节，**不解析**字幕 JSON。

    200 ＋ 坏 JSON ⇒ 仍是"下载成功"：回 `subtitle_path`，坏字节按下载内容落盘。
    这是契约观察（不是本测试要求产品改），防止有人误以为这里会校验/拒绝。
    """
    subtitle_url = f"https://{PLATFORM_HOST}{SAME_HOST_SUBTITLE_PATH}"
    ledger = _HttpLedger(
        {
            ("POST", PLATFORM_HOST, PLATFORM_T2A_PATH): (
                lambda request: _t2a_reply(subtitle_file=subtitle_url)
            ),
            ("GET", PLATFORM_HOST, SAME_HOST_SUBTITLE_PATH): (
                lambda request: httpx.Response(200, content=BAD_JSON_BYTES)
            ),
        }
    )
    probe = _install_platform(monkeypatch, ledger=ledger)
    _install_sentinels(monkeypatch)
    _set_cloud_env(monkeypatch)

    assert ledger.calls == []
    assert probe.selections == []

    response = scene.post(GENERATE_SPEECH_PATH, _sync_payload())

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["subtitle_path"] == _subtitle_rel()
    _assert_audio_landed(scene, body)
    landed = scene.workspace / body["subtitle_path"]
    assert landed.read_bytes() == BAD_JSON_BYTES, (
        "坏 JSON 没有按字节原样落盘——若产品改为校验/拒绝，请同步改本格契约。"
    )
    with pytest.raises(json.JSONDecodeError):
        json.loads(landed.read_text(encoding="utf-8"))
    assert ledger.entries == [
        ("POST", PLATFORM_HOST, PLATFORM_T2A_PATH),
        ("GET", PLATFORM_HOST, SAME_HOST_SUBTITLE_PATH),
    ]
    assert probe.selections == ["PlatformTtsSynthesizer"]


# ── 4. subtitle_file 缺失：回体无键、零字幕请求 ─────────────────────────


def test_subtitle_file缺失_回体无subtitle_path_零字幕请求(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _HttpLedger(
        {
            ("POST", PLATFORM_HOST, PLATFORM_T2A_PATH): (
                lambda request: _t2a_reply()  # 不给 subtitle_file
            ),
        }
    )
    probe = _install_platform(monkeypatch, ledger=ledger)
    _install_sentinels(monkeypatch)
    _set_cloud_env(monkeypatch)

    assert ledger.calls == []
    assert probe.selections == []

    response = scene.post(GENERATE_SPEECH_PATH, _sync_payload())

    assert response.status_code == 201, response.text
    body = response.json()
    assert list(body) == ["ok", "path", "duration", "backend_used"]
    assert "subtitle_path" not in body
    _assert_audio_landed(scene, body)
    assert not (scene.workspace / _subtitle_rel()).exists()
    # 零字幕请求：账本里只有 T2A 一跳。
    assert ledger.entries == [("POST", PLATFORM_HOST, PLATFORM_T2A_PATH)]
    assert probe.selections == ["PlatformTtsSynthesizer"]


# ── 5. 协议相对／坏 IDNA：按真值钉，零凭据外泄 ─────────────────────────


def test_协议相对subtitle_file_被拒绝_201无subtitle_path_零下载请求(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """P-115 判据：协议相对 URL **不是内联字幕** ⇒ 拒绝、不写 URL 字面量。

    适配器在 `_write_subtitle` 里抛 `TtsUpstreamError`，被该函数既有的
    `except (TtsUpstreamError, OSError)` 吞成 warning（音频可用优先）⇒
    **201 且回体无 `subtitle_path`**，**不是 502**。字幕文件不存在、
    工作区任何文件不含 URL 字面量、CDN host 零请求。
    """
    ledger = _HttpLedger(
        {
            ("POST", PLATFORM_HOST, PLATFORM_T2A_PATH): (
                lambda request: _t2a_reply(
                    subtitle_file=PROTOCOL_RELATIVE_SUBTITLE
                )
            ),
        }
    )
    probe = _install_platform(monkeypatch, ledger=ledger)
    _install_sentinels(monkeypatch)
    _set_cloud_env(monkeypatch)

    assert ledger.calls == []
    assert probe.selections == []

    with caplog.at_level(logging.WARNING):
        response = scene.post(GENERATE_SPEECH_PATH, _sync_payload())

    assert response.status_code == 201, response.text
    body = response.json()
    # 字幕失败 ⇒ `subtitle_path` 整个键不出现（与其它字幕失败格同口径）。
    assert list(body) == ["ok", "path", "duration", "backend_used"], (
        f"协议相对字幕应被拒绝（回体无 subtitle_path），实际键={list(body)!r}"
    )
    assert "subtitle_path" not in body
    _assert_audio_landed(scene, body)

    # 不得把 URL 字面量写盘：`_subtitle.json` 里只有一行 URL 就是本条的红点。
    assert not (scene.workspace / _subtitle_rel()).exists(), (
        "协议相对 subtitle_file 仍然落了一名字幕文件——P-115 要求拒绝。"
    )
    literal = PROTOCOL_RELATIVE_SUBTITLE.encode("utf-8")
    hits = [
        path.relative_to(scene.workspace).as_posix()
        for path in scene.workspace.rglob("*")
        if path.is_file() and literal in path.read_bytes()
    ]
    assert hits == [], (
        "工作区文件里出现了协议相对 URL 字面量（被当内联字幕落盘）："
        f"{hits!r}"
    )

    # 零字幕请求：账本里只有 T2A 一跳；没有任何请求发往 CDN host。
    assert ledger.entries == [("POST", PLATFORM_HOST, PLATFORM_T2A_PATH)], (
        f"协议相对字幕地址触发了额外请求：{ledger.entries!r}"
    )
    assert all(entry[1] != CDN_HOST for entry in ledger.entries)
    assert probe.selections == ["PlatformTtsSynthesizer"]
    # 拒绝必须留痕（不许静默失败）；消息含「字幕」且不含测试凭据。
    _assert_warned_about_subtitle(caplog)


def test_坏IDNA字幕URL_发请求前拒绝_201无subtitle_path(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """P-98：坏 punycode 在 `_origin()` 里就判 None ⇒ 发请求前拒绝，零外泄。"""
    ledger = _HttpLedger(
        {
            ("POST", PLATFORM_HOST, PLATFORM_T2A_PATH): (
                lambda request: _t2a_reply(
                    subtitle_file=BAD_IDNA_SUBTITLE_URL
                )
            ),
        }
    )
    probe = _install_platform(monkeypatch, ledger=ledger)
    _install_sentinels(monkeypatch)
    _set_cloud_env(monkeypatch)

    assert ledger.calls == []
    assert probe.selections == []

    with caplog.at_level(logging.WARNING):
        response = scene.post(GENERATE_SPEECH_PATH, _sync_payload())

    assert response.status_code == 201, response.text
    body = response.json()
    assert list(body) == ["ok", "path", "duration", "backend_used"]
    assert "subtitle_path" not in body
    _assert_audio_landed(scene, body)
    assert not (scene.workspace / _subtitle_rel()).exists()
    # 零字幕请求：坏主机从未出网（只报了 T2A 一跳）。
    assert ledger.entries == [("POST", PLATFORM_HOST, PLATFORM_T2A_PATH)]
    assert FAKE_API_KEY not in response.text, "响应体出现测试凭据（只报出现，不打印值）"
    _assert_warned_about_subtitle(caplog)
    assert probe.selections == ["PlatformTtsSynthesizer"]
