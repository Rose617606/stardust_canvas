r"""音色设计（平台轨）的路由级接缝：**真 `create_app` → 真选轨口 → 真
`PlatformTtsSynthesizer` → 出网那一跳**。

## 为什么还要这一件（现有的证人各自缺一块）

| 现有件 | 它钉住了什么 | 它看不见什么 |
|---|---|---|
| `tests/canvas/test_tts_cloud_platform.py::test_设计_请求形状与hex落盘` | 适配器**直接 new** 时的线体／落盘 | 路由从不在链上 |
| `tests/server/test_speech_routes.py::test_设计_云轨_201与两键` | 路由 201 与两键 | `design_voice` 被替身顶掉 |
| `tests/server/test_speech_route_adapter_seam.py::test_五路由一致_设计云401` | 真路由＋真适配器的 401 映射 | 平台轨的设计线体／回体／落盘 |
| `tests/seam/test_tts_provider_route_selection.py` | 平台轨的合成与声音克隆上传 purpose | **平台轨的设计一跳** |

⇒ 本文件钉的正是最后一格：「`POST /api/speech/voice_design` 收下的三格
（`prompt`／`preview_text`／`source_node_id`）有没有变成 `/v1/voice_design`
的那份 JSON；平台回的 hex 有没有变成路由的 `{voice_id, trial_audio_url}`」。
路由若把 `prompt`／`preview_text` 传反、把落点丢了、或换了出网门，上面四件全绿。

## 源码真值（按源码行为钉）

- **路由**：`server/routers/voice_isolation.py::voice_design_route`，装饰器
  `status_code=201`；成功回 `{"voice_id", "trial_audio_url"}` 两键。
- **线体**：`canvas/tts_cloud_platform.py::PlatformTtsSynthesizer.design_voice`
  **只发** `{"prompt", "preview_text"}`。`voice_id`／`aigc_watermark` 是适配器的
  可选键，但路由构造 `VoiceDesignRequest` 时**不带**它们；`model` 在官方设计页与
  DTO 里都**没有**这一格 ⇒ 线上只发 `prompt`／`preview_text`：`voice_id`
  与 `model` 都不出现（钉在本文件成功用例的 `list(wire)` 上）。
- **不上传**：设计轨**没有** `/v1/files/upload` 一跳（官方口径的
  `prompt_audio`／`voice_clone` 两个 purpose 只作用于**声音克隆**；克隆那一格由
  `test_tts_provider_route_selection.py::test_声音克隆_平台轨_两跳上传purpose与克隆体对位`
  钉住）。本文件用"零上传"把这条差异钉死——将来若设计也上传，这里会红。
- **回体**：平台 `trial_audio` 是 **hex**；适配器写进路由给的
  `trial_output_path`（`output_files/media_edit/voice-design-<uuid 前 12 位>.mp3`），
  路由折成工作区相对 POSIX 路径后直接回 `trial_audio_url`。
- **错误面**：全部走 `server/routers/generation.py::speech_error_response`：
  HTTP 4xx（参数类 400/422）⇒ 400 `SPEECH_INVALID`；401/403 ⇒ 502
  `SPEECH_UPSTREAM_AUTH` ＋ 固定句；429/5xx ⇒ 503 `SPEECH_UNAVAILABLE`
  （retryable=true）；HTTP 200 ＋ `base_resp.status_code != 0` ⇒ 502
  `SPEECH_UPSTREAM_REJECTED`（retryable=false，**即使平台码表把该码标成可重试**）；
  回体缺 `voice_id`／`trial_audio` ⇒ 502 同一码 ＋ 固定"回执不可解析"句。
  所有失败**只打一发**，适配器不做自动重试。

## 三张网（零真网）

- 出网：真 `PlatformTtsSynthesizer` ＋ 注入 `httpx.MockTransport`（只有它被换）；
- 未选中的本地轨：装**哨兵**（一被构造就炸）；
- 域名一律 `.invalid`（RFC 2606 保留 TLD），万一截获失效也解析不出来。

## 判据（逐格）

每格都**先证 0**（构造 0、请求 0）再发请求；成功后逐键对线体、对回体、对盘上
字节；失败格还要对"只有一发"（不诱导重试）与"回体不回显上游消息"。
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

import httpx
import pytest
from fastapi.testclient import TestClient

import canvas.tts_cloud_platform as platform_module
import canvas.tts_local as local_module
from canvas.cloud_http_common import ENV_TTS_CLOUD_API_KEY, ENV_TTS_CLOUD_BASE_URL
from canvas.media_asset_record import MEDIA_EDIT_OUTPUT_SUBDIR
from canvas.tts_cloud_platform import (
    PLATFORM_FILES_UPLOAD_PATH,
    PLATFORM_VOICE_DESIGN_PATH,
)
from canvas.tts_synthesizer import (
    ENV_TTS_PROVIDER,
    TRACK_CLOUD,
    TRACK_LOCAL,
    TtsNotConfiguredError,
    resolve_tts_track,
)
from server.app import create_app
from server.routers.generation import (
    SPEECH_INVALID_CODE,
    SPEECH_UNAVAILABLE_CODE,
    SPEECH_UPSTREAM_AUTH_CODE,
    SPEECH_UPSTREAM_AUTH_MESSAGE,
    SPEECH_UPSTREAM_PARSE_MESSAGE,
    SPEECH_UPSTREAM_REJECTED_CODE,
    SPEECH_UPSTREAM_UNAVAILABLE_MESSAGE,
)
from server.routers.voice_isolation import (
    INVALID_REQUEST_CODE,
    VOICE_DESIGN_BASENAME,
    VOICE_DESIGN_FIELDS,
    VOICE_DESIGN_ROUTE,
)

# ── 常量（不许魔法串）──────────────────────────────────────────────────

PLATFORM_HOST: Final = "platform.voice-design-seam.invalid"
FAKE_API_KEY: Final = "sk-voice-design-seam-fake-key"
DESIGN_PROMPT: Final = "低沉男声，语速偏慢，适合纪录片旁白。"
DESIGN_PREVIEW_TEXT: Final = "这是一段音色设计的试听文本。"
DESIGN_SOURCE_NODE_ID: Final = "node-voice-design-1"
DESIGN_VOICE_ID: Final = "ttv-voice-seam-20261019-abcd"
DESIGN_AUDIO_BYTES: Final = b"VOICE-DESIGN-TRIAL-AUDIO-BYTES"
DESIGN_AUDIO_HEX: Final = DESIGN_AUDIO_BYTES.hex()

# `TTS_PROVIDER=platform` 不是合法轨名：TTS 的云轨名是 `cloud`
# （与 ASR 的单键语义不同）。这一格钉住"不许静默当成 cloud"
# （同 `test_tts_provider_route_selection.py`）。
UNKNOWN_PROVIDER: Final = "platform"

# 落点名：`voice-design-` ＋ `str(uuid.uuid4())[:12]`（`:12` 为切片：8 位十六进制 ＋ `-` ＋ 3 位）。
TRIAL_PATH_RE: Final = re.compile(
    rf"^{re.escape(MEDIA_EDIT_OUTPUT_SUBDIR)}/{re.escape(VOICE_DESIGN_BASENAME)}-"
    r"[0-9a-f]{8}-[0-9a-f]{3}\.mp3$"
)

ENV_STARDUST_DATA_DIR: Final = "STARDUST_DATA_DIR"
ENV_STARDUST_ASSET_CENTER_DIR: Final = "STARDUST_ASSET_CENTER_DIR"
ENV_STARDUST_WORKSPACE_INSTANCE_ID: Final = "STARDUST_WORKSPACE_INSTANCE_ID"
ENV_STARDUST_WORKSPACE_GENERATION: Final = "STARDUST_WORKSPACE_GENERATION"

_PURPOSE_FIELD_RE: Final = re.compile(rb'name="purpose"')


# ── 假上游：按路径回体，并把每一跳逐次记下 ──────────────────────────────


class _HttpLedger:
    """假上游。未配置的路径回 404（并记下路径——测试再断言路径表）。"""

    def __init__(
        self,
        routes: dict[str, httpx.Response | Callable[[httpx.Request], httpx.Response]],
    ) -> None:
        self.routes = dict(routes)
        self.calls: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        handler = self.routes.get(request.url.path)
        if handler is None:
            return httpx.Response(
                404, json={"error": f"unexpected path {request.url.path}"}
            )
        return handler(request) if callable(handler) else handler

    @property
    def paths(self) -> list[str]:
        return [request.url.path for request in self.calls]

    def json_body(self, index: int) -> dict[str, Any]:
        return json.loads(self.calls[index].content.decode("utf-8"))


def _design_reply(request: httpx.Request) -> httpx.Response:
    """平台设计回体：`trial_audio` 是 hex，不是 URL。"""
    del request
    return httpx.Response(
        200,
        json={
            "base_resp": {"status_code": 0, "status_msg": "success"},
            "voice_id": DESIGN_VOICE_ID,
            "trial_audio": DESIGN_AUDIO_HEX,
        },
    )


def _reply_with(status: int, body: dict[str, Any]) -> Callable[[httpx.Request], httpx.Response]:
    def reply(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(status, json=body)

    return reply


# ── 轨探针：记录"谁被构造"，并给真适配器注入 MockTransport ─────────────


@dataclass
class _TrackProbe:
    class_name: str
    ledger: _HttpLedger | None
    instances: list[Any] = field(default_factory=list)
    selections: list[str] = field(default_factory=list)

    @property
    def request_paths(self) -> list[str]:
        return self.ledger.paths if self.ledger is not None else []


def _install_track(
    monkeypatch: pytest.MonkeyPatch,
    *,
    module: Any,
    class_name: str,
    ledger: _HttpLedger | None,
) -> _TrackProbe:
    """把某条轨的类换成工厂。

    `ledger is None` ⇒ 该轨是**哨兵**（不该被选中的轨用）：一被构造就炸。
    """
    original = getattr(module, class_name)
    probe = _TrackProbe(class_name=class_name, ledger=ledger)

    def factory(*args: Any, **kwargs: Any) -> Any:
        probe.selections.append(class_name)
        if ledger is None:
            raise AssertionError(
                f"{class_name} 不该被选中：选轨落错（或发生了静默回落）"
            )
        kwargs.setdefault(
            "http", httpx.AsyncClient(transport=httpx.MockTransport(ledger))
        )
        instance = original(*args, **kwargs)
        probe.instances.append(instance)
        return instance

    monkeypatch.setattr(module, class_name, factory)
    return probe


def _install_platform(
    monkeypatch: pytest.MonkeyPatch, *, ledger: _HttpLedger | None
) -> _TrackProbe:
    return _install_track(
        monkeypatch,
        module=platform_module,
        class_name="PlatformTtsSynthesizer",
        ledger=ledger,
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


def _set_platform_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_TTS_PROVIDER, TRACK_CLOUD)
    monkeypatch.setenv(ENV_TTS_CLOUD_BASE_URL, f"https://{PLATFORM_HOST}")
    monkeypatch.setenv(ENV_TTS_CLOUD_API_KEY, FAKE_API_KEY)


def _design_payload() -> dict[str, Any]:
    return {
        "prompt": DESIGN_PROMPT,
        "preview_text": DESIGN_PREVIEW_TEXT,
        "source_node_id": DESIGN_SOURCE_NODE_ID,
    }


def _assert_clean_start(probe: _TrackProbe, ledger: _HttpLedger) -> None:
    """冷启动判据：装配后、发请求前，构造 0、请求 0。"""
    assert probe.selections == []
    assert probe.instances == []
    assert probe.request_paths == []
    assert ledger.calls == []


def _leftover_outputs(scene: _Scene) -> list[str]:
    """落点目录里的残留文件（0 字节占位件也算残留）。"""
    directory = scene.workspace / MEDIA_EDIT_OUTPUT_SUBDIR
    if not directory.is_dir():
        return []
    return sorted(path.name for path in directory.iterdir())


def _app_paths(app: Any) -> set[str | None]:
    """把 app 的路由表摊平。

    ★ 本仓 FastAPI 版本把 `include_router` 收成 `_IncludedRouter`（懒展开）——
    `app.routes` 里那一格没有 `.path`，真路径在 `original_router.routes` 上。
    只看 `app.routes` 会得到"路由没挂"的**假红**。
    """
    paths: set[str | None] = set()
    for route in app.routes:
        original = getattr(route, "original_router", None)
        if original is None:
            paths.add(getattr(route, "path", None))
            continue
        paths.update(getattr(sub, "path", None) for sub in original.routes)
    return paths


def _assert_platform_failure(
    scene: _Scene,
    probe: _TrackProbe,
    ledger: _HttpLedger,
    local_probe: _TrackProbe,
    response: Any,
    *,
    expected_status: int,
    expected_body: dict[str, Any],
) -> None:
    """失败格的共用判据：状态/体完全一致、恰一发、未选中轨零构造。"""
    assert response.status_code == expected_status
    body = response.json()
    assert list(body) == list(expected_body)
    assert body == expected_body
    # 适配器不做自动重试：失败也只打一发。
    assert ledger.paths == [PLATFORM_VOICE_DESIGN_PATH]
    assert len(ledger.calls) == 1
    assert probe.selections == ["PlatformTtsSynthesizer"]
    assert local_probe.selections == []
    # 失败路径上的 0 字节占位件必须清掉（b4 同族）。
    assert _leftover_outputs(scene) == []


# ── 装配：五条语音路由由 create_app 自己挂 ────────────────────────────


def test_create_app自带音色设计路由(scene: _Scene) -> None:
    assert VOICE_DESIGN_ROUTE in _app_paths(scene.app)


# ── 成功格：真路由 → 真选轨 → 平台设计 → hex 落盘 → 两键回体 ────────────


def test_平台轨_设计_201两键_恰一次出网_线体与落盘(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _HttpLedger({PLATFORM_VOICE_DESIGN_PATH: _design_reply})
    probe = _install_platform(monkeypatch, ledger=ledger)
    local_probe = _install_track(
        monkeypatch, module=local_module, class_name="LocalTtsSynthesizer", ledger=None
    )
    _set_platform_env(monkeypatch)

    _assert_clean_start(probe, ledger)

    response = scene.post(VOICE_DESIGN_ROUTE, _design_payload())

    assert response.status_code == 201
    body = response.json()
    assert list(body) == ["voice_id", "trial_audio_url"]
    assert body["voice_id"] == DESIGN_VOICE_ID
    assert TRIAL_PATH_RE.fullmatch(body["trial_audio_url"]) is not None
    landed = scene.workspace / body["trial_audio_url"]
    assert landed.read_bytes() == DESIGN_AUDIO_BYTES

    # 后断：恰一发 `/v1/voice_design`，平台轨真被构造，另两条轨零构造。
    assert probe.selections == ["PlatformTtsSynthesizer"]
    assert local_probe.selections == []
    assert ledger.paths == [PLATFORM_VOICE_DESIGN_PATH]
    assert len(ledger.calls) == 1
    request = ledger.calls[0]
    assert request.method == "POST"
    assert request.url.host == PLATFORM_HOST
    assert request.url.scheme == "https"
    assert request.headers["authorization"] == f"Bearer {FAKE_API_KEY}"
    assert "token" not in request.headers
    assert request.headers["content-type"].startswith("application/json")

    wire = ledger.json_body(0)
    # ★ `voice_id`／`model` **不在**这条线上（见模块头）：
    #   `VoiceDesignDto` 没有 model，路由构造请求时也不带可选 voice_id。
    assert list(wire) == ["prompt", "preview_text"]
    assert wire == {"prompt": DESIGN_PROMPT, "preview_text": DESIGN_PREVIEW_TEXT}


# ── 上传那格：设计轨不上传示例音频（与声音克隆的 purpose 规则划界）──────────


def test_平台轨_设计不上传示例音频_零files_upload(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """官方 purpose 口径（`voice_clone`／`prompt_audio`）只管**上传**，
    而平台设计**没有上传跳**（`PlatformTtsSynthesizer.design_voice` 只打 `/v1/voice_design` 一发）。

    这条用例的牙：若哪天设计轨也上传样本，`ledger.paths` 会多出
    `/v1/files/upload`、请求体里会出现 multipart 的 `name="purpose"`——当场红。
    """
    ledger = _HttpLedger({PLATFORM_VOICE_DESIGN_PATH: _design_reply})
    probe = _install_platform(monkeypatch, ledger=ledger)
    _set_platform_env(monkeypatch)

    _assert_clean_start(probe, ledger)

    response = scene.post(VOICE_DESIGN_ROUTE, _design_payload())

    assert response.status_code == 201
    assert ledger.paths == [PLATFORM_VOICE_DESIGN_PATH]
    assert PLATFORM_FILES_UPLOAD_PATH not in ledger.paths
    # 线体里也不许夹 file 引用：设计只发 prompt/preview_text 两键。
    wire = ledger.json_body(0)
    assert not ({"file", "files", "file_id", "purpose"} & set(wire))
    assert b'name="file"' not in ledger.calls[0].content
    # 一发都不是 multipart，更没有任何 purpose 字段。
    assert [request for request in ledger.calls if b'name="purpose"' in request.content] == []
    for request in ledger.calls:
        assert _PURPOSE_FIELD_RE.search(request.content) is None
        assert request.headers["content-type"].startswith("application/json")


# ── 形状闸：缺必填／未知字段 ⇒ 400，平台 0 构造 0 请求 ─────────────────


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({}, "prompt should not be empty"),
        (
            {"prompt": 5, "preview_text": DESIGN_PREVIEW_TEXT},
            "prompt must be a string",
        ),
        # `preview_text` 的执行序是 **MaxLength → IsNotEmpty → IsString**（源注释）：
        # 缺键／非字符串／超长**都先报**那句 500 字符。
        (
            {"prompt": DESIGN_PROMPT},
            "preview_text must be shorter than or equal to 500 characters",
        ),
        (
            {"prompt": DESIGN_PROMPT, "preview_text": 5},
            "preview_text must be shorter than or equal to 500 characters",
        ),
        (
            {"prompt": DESIGN_PROMPT, "preview_text": ""},
            "preview_text should not be empty",
        ),
        (
            {"prompt": DESIGN_PROMPT, "preview_text": "字" * 501},
            "preview_text must be shorter than or equal to 500 characters",
        ),
        (
            {
                "prompt": DESIGN_PROMPT,
                "preview_text": DESIGN_PREVIEW_TEXT,
                "source_node_id": 5,
            },
            "source_node_id must be a string",
        ),
        (
            {
                "prompt": DESIGN_PROMPT,
                "preview_text": DESIGN_PREVIEW_TEXT,
                "foo": 1,
            },
            "property foo should not exist",
        ),
    ],
    ids=[
        "空体",
        "prompt非字符串",
        "preview缺键",
        "preview非字符串",
        "preview空串",
        "preview超500",
        "source_node_id非字符串",
        "未知字段",
    ],
)
def test_形状闸_400_INVALID_REQUEST_零构造零上游(
    scene: _Scene,
    monkeypatch: pytest.MonkeyPatch,
    payload: dict[str, Any],
    message: str,
) -> None:
    ledger = _HttpLedger({PLATFORM_VOICE_DESIGN_PATH: _design_reply})
    probe = _install_platform(monkeypatch, ledger=ledger)
    _set_platform_env(monkeypatch)

    _assert_clean_start(probe, ledger)
    assert VOICE_DESIGN_FIELDS == {"prompt", "preview_text", "source_node_id"}

    response = scene.post(VOICE_DESIGN_ROUTE, payload)

    assert response.status_code == 400
    assert response.json() == {"code": INVALID_REQUEST_CODE, "message": message}
    # DTO 闸在选轨之前 ⇒ 平台一次都没构造、上游一发都没有。
    assert probe.selections == []
    assert ledger.calls == []
    assert _leftover_outputs(scene) == []


# ── 未知选轨配置：响亮失败，零构造零上游 ───────────────────────────────


def test_TTS_PROVIDER未知_500响亮_零构造零上游(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`TTS_PROVIDER=platform` 在 TTS **不是**合法值。

    源码契约：`TTS_PROVIDER=local|cloud`（云轨名是 `cloud`）。
    """
    ledger = _HttpLedger({PLATFORM_VOICE_DESIGN_PATH: _design_reply})
    probe = _install_platform(monkeypatch, ledger=ledger)
    monkeypatch.setenv(ENV_TTS_PROVIDER, UNKNOWN_PROVIDER)
    monkeypatch.setenv(ENV_TTS_CLOUD_BASE_URL, f"https://{PLATFORM_HOST}")
    monkeypatch.setenv(ENV_TTS_CLOUD_API_KEY, FAKE_API_KEY)

    _assert_clean_start(probe, ledger)

    response = scene.post(VOICE_DESIGN_ROUTE, _design_payload())

    assert response.status_code == 500
    body = response.json()
    assert list(body) == ["code", "message", "retryable"]
    assert body["code"] == SPEECH_UNAVAILABLE_CODE
    assert body["retryable"] is False
    for fragment in (ENV_TTS_PROVIDER, UNKNOWN_PROVIDER, TRACK_LOCAL, TRACK_CLOUD):
        assert fragment in body["message"]
    assert probe.selections == []
    assert ledger.calls == []
    assert _leftover_outputs(scene) == []
    with pytest.raises(TtsNotConfiguredError):
        resolve_tts_track(UNKNOWN_PROVIDER)


# ── 上游失败映射：按源码真值，恰一发，不重复 ──────────────────────────


def test_上游400参数类_路由回400_SPEECH_INVALID(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _HttpLedger(
        {
            PLATFORM_VOICE_DESIGN_PATH: _reply_with(
                400,
                {"base_resp": {"status_code": 2013, "status_msg": "prompt rejected"}},
            )
        }
    )
    probe = _install_platform(monkeypatch, ledger=ledger)
    local_probe = _install_track(
        monkeypatch, module=local_module, class_name="LocalTtsSynthesizer", ledger=None
    )
    _set_platform_env(monkeypatch)

    _assert_clean_start(probe, ledger)

    response = scene.post(VOICE_DESIGN_ROUTE, _design_payload())

    _assert_platform_failure(
        scene,
        probe,
        ledger,
        local_probe,
        response,
        expected_status=400,
        expected_body={
            "code": SPEECH_INVALID_CODE,
            "message": "prompt rejected",
            "retryable": False,
            "upstream_status": 400,
            "upstream_code": "2013",
        },
    )


def test_上游401_路由回502固定鉴权句_不夹上游原始文本(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _HttpLedger(
        {
            PLATFORM_VOICE_DESIGN_PATH: _reply_with(
                401,
                {
                    "base_resp": {
                        "status_code": 1004,
                        "status_msg": "invalid api key sk-secret-123",
                    }
                },
            )
        }
    )
    probe = _install_platform(monkeypatch, ledger=ledger)
    local_probe = _install_track(
        monkeypatch, module=local_module, class_name="LocalTtsSynthesizer", ledger=None
    )
    _set_platform_env(monkeypatch)

    _assert_clean_start(probe, ledger)

    response = scene.post(VOICE_DESIGN_ROUTE, _design_payload())

    _assert_platform_failure(
        scene,
        probe,
        ledger,
        local_probe,
        response,
        expected_status=502,
        expected_body={
            "code": SPEECH_UPSTREAM_AUTH_CODE,
            "message": SPEECH_UPSTREAM_AUTH_MESSAGE,
            "retryable": False,
            "upstream_status": 401,
            "upstream_code": "1004",
        },
    )
    assert "sk-secret" not in response.text
    assert "invalid api key" not in response.text


def test_上游429_路由回503可重试(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _HttpLedger(
        {
            PLATFORM_VOICE_DESIGN_PATH: _reply_with(
                429,
                {"base_resp": {"status_code": 1002, "status_msg": "rate limited"}},
            )
        }
    )
    probe = _install_platform(monkeypatch, ledger=ledger)
    local_probe = _install_track(
        monkeypatch, module=local_module, class_name="LocalTtsSynthesizer", ledger=None
    )
    _set_platform_env(monkeypatch)

    _assert_clean_start(probe, ledger)

    response = scene.post(VOICE_DESIGN_ROUTE, _design_payload())

    _assert_platform_failure(
        scene,
        probe,
        ledger,
        local_probe,
        response,
        expected_status=503,
        expected_body={
            "code": SPEECH_UNAVAILABLE_CODE,
            "message": "rate limited",
            "retryable": False,
            "upstream_status": 429,
            "upstream_code": "1002",
        },
    )


def test_上游500_非白名单体_回503固定句且不回显原始文本(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _HttpLedger(
        {PLATFORM_VOICE_DESIGN_PATH: _reply_with(500, {"detail": "busy"})}
    )
    probe = _install_platform(monkeypatch, ledger=ledger)
    local_probe = _install_track(
        monkeypatch, module=local_module, class_name="LocalTtsSynthesizer", ledger=None
    )
    _set_platform_env(monkeypatch)

    _assert_clean_start(probe, ledger)

    response = scene.post(VOICE_DESIGN_ROUTE, _design_payload())

    # `_cloud_message` 只认三个白名单键 ⇒ 这里只剩固定句；也没有 upstream_code。
    _assert_platform_failure(
        scene,
        probe,
        ledger,
        local_probe,
        response,
        expected_status=503,
        expected_body={
            "code": SPEECH_UNAVAILABLE_CODE,
            "message": SPEECH_UPSTREAM_UNAVAILABLE_MESSAGE,
            "retryable": False,
            "upstream_status": 500,
        },
    )


def test_上游200_base_resp非0_回502拒绝(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`base_resp.status_code` 漏读会把这条**当成功**（然后报缺 voice_id）——钉住。"""
    ledger = _HttpLedger(
        {
            PLATFORM_VOICE_DESIGN_PATH: _reply_with(
                200,
                {"base_resp": {"status_code": 2061, "status_msg": "sensitive content"}},
            )
        }
    )
    probe = _install_platform(monkeypatch, ledger=ledger)
    local_probe = _install_track(
        monkeypatch, module=local_module, class_name="LocalTtsSynthesizer", ledger=None
    )
    _set_platform_env(monkeypatch)

    _assert_clean_start(probe, ledger)

    response = scene.post(VOICE_DESIGN_ROUTE, _design_payload())

    _assert_platform_failure(
        scene,
        probe,
        ledger,
        local_probe,
        response,
        expected_status=502,
        expected_body={
            "code": SPEECH_UPSTREAM_REJECTED_CODE,
            "message": "sensitive content",
            "retryable": False,
            "upstream_status": 200,
            "upstream_code": "2061",
        },
    )


def test_码表标可重试_路由在200加应用码时仍不诱导重试(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """口径差如实钉住：适配器按官方码表把 1002 标成可重试，但路由在
    **HTTP 200 ＋ 应用级 code** 这一格一律回 `retryable=false`（答复完整到达、
    直接重试只会再被拒）。这里按路由真值钉，防两边各自漂。
    """
    ledger = _HttpLedger(
        {
            PLATFORM_VOICE_DESIGN_PATH: _reply_with(
                200,
                {"base_resp": {"status_code": 1002, "status_msg": "rate limited"}},
            )
        }
    )
    probe = _install_platform(monkeypatch, ledger=ledger)
    local_probe = _install_track(
        monkeypatch, module=local_module, class_name="LocalTtsSynthesizer", ledger=None
    )
    _set_platform_env(monkeypatch)

    _assert_clean_start(probe, ledger)

    response = scene.post(VOICE_DESIGN_ROUTE, _design_payload())

    _assert_platform_failure(
        scene,
        probe,
        ledger,
        local_probe,
        response,
        expected_status=502,
        expected_body={
            "code": SPEECH_UPSTREAM_REJECTED_CODE,
            "message": "rate limited",
            "retryable": False,
            "upstream_status": 200,
            "upstream_code": "1002",
        },
    )


def test_回体缺trial_audio_回502解析失败且清占位(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _HttpLedger(
        {
            PLATFORM_VOICE_DESIGN_PATH: _reply_with(
                200,
                {
                    "base_resp": {"status_code": 0, "status_msg": "success"},
                    "voice_id": DESIGN_VOICE_ID,
                },
            )
        }
    )
    probe = _install_platform(monkeypatch, ledger=ledger)
    local_probe = _install_track(
        monkeypatch, module=local_module, class_name="LocalTtsSynthesizer", ledger=None
    )
    _set_platform_env(monkeypatch)

    _assert_clean_start(probe, ledger)

    response = scene.post(VOICE_DESIGN_ROUTE, _design_payload())

    # 解析失败没有 upstream_code（`_cloud_status_code` 读到 0）⇒ 该键不出现。
    _assert_platform_failure(
        scene,
        probe,
        ledger,
        local_probe,
        response,
        expected_status=502,
        expected_body={
            "code": SPEECH_UPSTREAM_REJECTED_CODE,
            "message": SPEECH_UPSTREAM_PARSE_MESSAGE,
            "retryable": False,
            "upstream_status": 200,
        },
    )
