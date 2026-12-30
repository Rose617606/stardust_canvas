r"""P-111 ★C：语音端点「失败回体 `retryable`」按端点分档——路由级接缝。

## 这条接缝守什么

`tests/seam/test_tts_voice_design_route_seam.py` 覆盖 **design 一格**的真值
（HTTP 200＋应用码 1002 ⇒ `SPEECH_UPSTREAM_REJECTED`、`retryable:false`）。
★C 分档约定：只读/幂等口（job 状态/result、voices 列表）**可重试**；

> create/synthesize/clone/design/submit **一律 `false`**（防双发/双计费）；
> HTTP 200 但业务码失败时仍带 `upstream_code`。

本文件把约定铺成**矩阵**，并对每个已定档端点打一次真路由：真 `create_app`、
真工作区、真选轨、真适配器；**只在出网那一跳**注入 `httpx.MockTransport`。
不 mock 任何内部 TTS 逻辑（选轨、适配器、错误映射、路由体全是真件）。

真路由按端点分组：只读口验证「可重试」，创建/合成/提交口验证「不可重试」；
同一上游码（如 1002）在只读口与创建口会落成不同分档，矩阵逐格钉死。
矩阵之外的语音路由不在 P-111 的断言范围内。

## 端点 → 分档矩阵

| # | 路由 | 方法 | 归类 | P-111 ★C 分档（失败回体 `retryable`） | 依据（源码位置／分档约定） |
|---|---|---|---|---|---|
| 1 | `/api/speech/voices` | GET | 只读/幂等（音色列表） | **true**（采信上游可重试性；200＋可重试应用码也 true，且保留 `upstream_code`） | ★C 点名「voices 列表」；路由 `server/routers/voice_isolation.py::speech_voices_route`；映射 `server/routers/generation.py::speech_error_response` → `::_map_upstream_error` |
| 2 | `/api/speech/voice_clone` | POST | 创建/声音克隆 | **false** | ★C「create/synthesize/clone/design/submit 一律 false（防双发/双计费）」；路由 `voice_isolation.py::voice_clone_route` |
| 3 | `/api/speech/voice_design` | POST | 创建/设计 | **false** | 同上；路由 `voice_isolation.py::voice_design_route`。200＋应用码 1002 这一格由 `test_tts_voice_design_route_seam.py` 覆盖，本文件按 ★C 复核 |
| 4 | `/api/generate/speech` | POST | 合成（同步） | **false** | 同上；路由 `server/routers/generation.py::generate_speech_route` → `::_speak_once` → `speech_error_response` |
| 5 | `/api/generate/speech/submit` | POST | 提交（异步） | **false** | 同上；路由 `generation.py::generate_speech_submit_route`。★ 上游失败发生在 `_finish_speech_submit` 的**后台任务**里——调用方先拿到 201，失败体只进日志（见下） |

### 「可重试」的口径（只读口不是「一律 true」）

★C 的分档约定是「只读/幂等口**可重试**」，不是「只读口一律 true」。官方错误码表
（`src/canvas/minimax_platform.py::PLATFORM_ERROR_CODES`）里 2061 是**表外码**、
1008/2013 等是**不可重试**码；只读口应**采信上游的可重试性**，不能把 2061 也标 true。

**只读口的口径**：

- `GET /api/speech/voices`：429／连接超时 ⇒ **true**；
- 同口 HTTP 200＋1002 ⇒ **true**；
- 同口 HTTP 200＋2061 ⇒ **false**（套餐/权限问题，重试只会再被拒）。

⇒ 矩阵首行的两格反证：200＋1002 ⇒ true；200＋2061 ⇒ false。

### 提交口的失败体在哪

`generate_speech_submit_route` 在返回 `{ok, task_id, status, media_type, backend_used}`
**之前**只做同步的配置检查（`resolve_tts_synthesizer` ＋ `ensure_ready`，不发网络）；
真正的上游调用在 `_finish_speech_submit` 的后台任务里。因此提交口的失败体
**没有 HTTP 响应可承载**——它由 `_speak_once` 生成、被 `_finish_speech_submit`
写进 ERROR 日志。本文件用 `caplog` 取回那份**真实的失败体 JSON**，按矩阵断言
（这是该端点唯一存在的失败体形态；不另造替身）。

## 未纳入／范围外（不扩，不猜）

| 路由 | 处置 |
|---|---|
| `POST /api/speech/voice_isolation` | **写/操作口**：按 ★C 的约定本应 `retryable:false`。但本链**不调 TTS 上游**（本地 ffmpeg），失败体是 `{code, message}` **两键**（`voice_isolation.py::_bad_request` / `::_map_error`），当前**没有 `retryable` 字段**。约定：**不扩进 P-111**，保持范围外（给这一族补 `retryable` 属另一项契约工作） |
| `GET /api/generate/tasks/{task_id}/query` | **只读/幂等口**：原则上 429／5xx／超时 ⇒ `retryable:true`；但它**不走 TTS 上游**，失败体走 `generation_task_query.py::generation_task_query_route` 的 `{code, message}` / 业务对象，当前没有 `retryable`。约定：**另立 P-111b**，不在本文件（本文件只守 TTS 五条） |
| `GET /api/generation-queue/summary`、`GET /api/canvas/execute-group/{id}/status` 等 | 只读状态口，但不是 TTS 上游调用，失败体不带 `retryable`；不在 P-111 的 TTS 面内（也不在本文件） |

## 判据（逐格）

- 每格**先证 0**（适配器 0 构造、上游 0 请求），再发请求；
- 失败体键序以 `generation.py::_speech_error_body` 为准：`code → message → retryable`
  （有上游信息时再带 `upstream_status` / `upstream_code`）；
- `retryable` **严格按矩阵**断言（用 `is True` / `is False`，不用真值判断）；
- 200＋应用码那一格还要断言 `upstream_code` 仍在（★C 的 e1 细化）；
- 失败格断言**恰一发**上游请求（适配器不自动重试）。

## 本文件不覆盖什么

- 不覆盖 502 与 503 之间的具体取舍（两者同属上游失败类，分档只约束 `retryable`）；
- 不覆盖 `voice_isolation` 与任务查询口（它们的失败体没有 `retryable`）；
- 不覆盖云轨之外的选轨分支（本地轨只作哨兵，构造即失败）。

失败体只允许三个必有键 `code`／`message`／`retryable`；`upstream_status`／
`upstream_code` 仅在有上游信息时出现，其余键一律不许。
以上范围与键集由各格断言直接守住。
"""

from __future__ import annotations

import io
import json
import logging
import struct
import time
import wave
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
from canvas.tts_cloud_platform import (
    PLATFORM_FILES_UPLOAD_PATH,
    PLATFORM_GET_VOICE_PATH,
    PLATFORM_T2A_PATH,
    PLATFORM_VOICE_DESIGN_PATH,
)
from canvas.tts_synthesizer import ENV_TTS_PROVIDER, TRACK_CLOUD
from server.app import create_app
from server.routers.generation import (
    GENERATE_SPEECH_PATH,
    GENERATE_SPEECH_SUBMIT_PATH,
)
from server.routers.voice_isolation import (
    VOICE_CLONE_ROUTE,
    VOICE_DESIGN_ROUTE,
    VOICES_ROUTE,
)

# ── 常量（不许魔法串）──────────────────────────────────────────────────

PLATFORM_HOST: Final = "platform.p111-matrix.invalid"
FAKE_API_KEY: Final = "sk-p111-matrix-fake-key"

DESIGN_PROMPT: Final = "低沉男声，语速偏慢，适合纪录片旁白。"
DESIGN_PREVIEW_TEXT: Final = "这是一段音色设计的试听文本。"
SPEECH_PROMPT: Final = "P-111 矩阵：这段文本只为触发一次上游合成。"
SPEECH_FILENAME: Final = "p111-matrix-sync"
SPEECH_SUBMIT_FILENAME: Final = "p111-matrix-submit"

CLONE_SAMPLE_REL: Final = "samples/p111-clone-sample.wav"
WAV_SAMPLE_RATE_HZ: Final = 8000
WAV_SAMPLE_COUNT: Final = 800  # 0.1 秒静音：短，但 RIFF/WAVE 头真

# 平台限流码（`minimax_platform.PLATFORM_ERROR_CODES[1002]` ⇒ retryable True）。
RATE_LIMIT_CODE: Final = 1002
RATE_LIMIT_MESSAGE: Final = "rate limit exceeded"
# 2061 不在官方码表里（`platform_error_info` 回 None ⇒ 不可重试）。
TOKEN_PLAN_CODE: Final = 2061
TOKEN_PLAN_MESSAGE: Final = "your current token plan not support model"

ENV_STARDUST_DATA_DIR: Final = "STARDUST_DATA_DIR"
ENV_STARDUST_ASSET_CENTER_DIR: Final = "STARDUST_ASSET_CENTER_DIR"
ENV_STARDUST_WORKSPACE_INSTANCE_ID: Final = "STARDUST_WORKSPACE_INSTANCE_ID"
ENV_STARDUST_WORKSPACE_GENERATION: Final = "STARDUST_WORKSPACE_GENERATION"

# 提交口失败体只出现在后台任务日志里；这半句与 `_finish_speech_submit` 的日志模板一致。
BACKGROUND_FAILURE_MARKER: Final = "的合成失败（HTTP"
GENERATION_LOGGER_NAME: Final = "server.routers.generation"
BACKGROUND_WAIT_SECONDS: Final = 5.0
BACKGROUND_POLL_SECONDS: Final = 0.02

_REQUIRED_BODY_KEYS: Final = ["code", "message", "retryable"]
_OPTIONAL_BODY_KEYS: Final = frozenset({"upstream_status", "upstream_code"})
# ★C 只约定 `retryable`，不约定 HTTP 状态码；本文件只钉"上游失败类"（502/503），
# 不把 502↔503 的调整误判成 P-111 回归。
_UPSTREAM_FAILURE_STATUSES: Final = (502, 503)


# ── 假上游：按路径回体，并把每一跳都记下 ────────────────────────────────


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


def _reply_with(
    status: int, body: dict[str, Any]
) -> Callable[[httpx.Request], httpx.Response]:
    def reply(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(status, json=body)

    return reply


def _raise_with(error: Exception) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        del request
        raise error

    return handler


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
    monkeypatch: pytest.MonkeyPatch, *, ledger: _HttpLedger
) -> _TrackProbe:
    return _install_track(
        monkeypatch,
        module=platform_module,
        class_name="PlatformTtsSynthesizer",
        ledger=ledger,
    )


def _install_local_sentinel(monkeypatch: pytest.MonkeyPatch) -> _TrackProbe:
    return _install_track(
        monkeypatch, module=local_module, class_name="LocalTtsSynthesizer", ledger=None
    )


# ── 真工作区 ＋ 真 app ──────────────────────────────────────────────────


class _Scene:
    def __init__(self, workspace: Path, app: Any) -> None:
        self.workspace = workspace
        self.app = app

    def get(self, route: str) -> Any:
        with TestClient(self.app) as client:
            return client.get(route)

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
    """云轨＝平台适配器。"""
    monkeypatch.setenv(ENV_TTS_PROVIDER, TRACK_CLOUD)
    monkeypatch.setenv(ENV_TTS_CLOUD_BASE_URL, f"https://{PLATFORM_HOST}")
    monkeypatch.setenv(ENV_TTS_CLOUD_API_KEY, FAKE_API_KEY)


def _wav_bytes() -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(WAV_SAMPLE_RATE_HZ)
        handle.writeframes(
            struct.pack(f"<{WAV_SAMPLE_COUNT}h", *([0] * WAV_SAMPLE_COUNT))
        )
    return buffer.getvalue()


def _write_wav(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_wav_bytes())


def _design_payload() -> dict[str, Any]:
    return {"prompt": DESIGN_PROMPT, "preview_text": DESIGN_PREVIEW_TEXT}


def _speech_payload(filename: str) -> dict[str, Any]:
    return {
        "backend": "minimax_tts",
        "prompt": SPEECH_PROMPT,
        "filename": filename,
    }


def _app_paths(app: Any) -> set[str | None]:
    """把 app 的路由表摊平。

    ★ 本仓 FastAPI 版本把 `include_router` 收成 `_IncludedRouter`（懒展开）——
    `app.routes` 里那一格没有 `.path`，真路径在 `original_router.routes` 上
    （与 `test_tts_provider_route_selection.py` 同一份工具，勿凭 `.path` 判"没挂"）。
    """
    paths: set[str | None] = set()
    for route in app.routes:
        original = getattr(route, "original_router", None)
        if original is None:
            paths.add(getattr(route, "path", None))
            continue
        paths.update(getattr(sub, "path", None) for sub in original.routes)
    return paths


def _assert_clean_start(
    platform_probe: _TrackProbe,
    local_probe: _TrackProbe,
    *ledgers: _HttpLedger,
) -> None:
    """窗口先证：装好之后、发请求之前，构造 0、请求 0。"""
    assert platform_probe.selections == []
    assert local_probe.selections == []
    for ledger in ledgers:
        assert ledger.calls == []


def _assert_failure_body(
    body: dict[str, Any],
    *,
    expected_retryable: bool,
    expected_upstream_status: int | None = None,
    expected_upstream_code: str | None = None,
) -> None:
    """失败体的形状与 `retryable` 分档（键序以 `_speech_error_body` 为准）。"""
    assert list(body)[:3] == _REQUIRED_BODY_KEYS
    assert set(body) - set(_REQUIRED_BODY_KEYS) <= _OPTIONAL_BODY_KEYS
    assert isinstance(body["code"], str) and body["code"]
    assert isinstance(body["message"], str) and body["message"]
    # ★ 用 `is` 而不是真值判断：P-111 的契约就是布尔分档。
    assert body["retryable"] is expected_retryable
    if expected_upstream_status is None:
        assert "upstream_status" not in body
    else:
        assert body["upstream_status"] == expected_upstream_status
    if expected_upstream_code is None:
        assert "upstream_code" not in body
    else:
        assert body["upstream_code"] == expected_upstream_code


def _install_tracks(
    monkeypatch: pytest.MonkeyPatch, ledger: _HttpLedger
) -> tuple[_TrackProbe, _TrackProbe]:
    return (
        _install_platform(monkeypatch, ledger=ledger),
        _install_local_sentinel(monkeypatch),
    )


# ── 装配：五条语音路由由 create_app 自己挂 ────────────────────────────


def test_create_app自带五条语音路由(scene: _Scene) -> None:
    paths = _app_paths(scene.app)
    assert {
        VOICES_ROUTE,
        VOICE_CLONE_ROUTE,
        VOICE_DESIGN_ROUTE,
        GENERATE_SPEECH_PATH,
        GENERATE_SPEECH_SUBMIT_PATH,
    } <= paths


# ════════════════════════════════════════════════════════════════════
# 矩阵档 1：只读/幂等 —— GET /api/speech/voices ⇒ retryable true
# ════════════════════════════════════════════════════════════════════


def test_只读voices_429限流_回retryable_true(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HTTP 429 ＋ 1002：上游明确限流，只读口允许重试。"""
    ledger = _HttpLedger(
        {
            PLATFORM_GET_VOICE_PATH: _reply_with(
                429,
                {"base_resp": {"status_code": RATE_LIMIT_CODE, "status_msg": RATE_LIMIT_MESSAGE}},
            )
        }
    )
    platform_probe, local_probe = _install_tracks(monkeypatch, ledger)
    _set_cloud_env(monkeypatch)
    _assert_clean_start(platform_probe, local_probe, ledger)

    response = scene.get(VOICES_ROUTE)

    assert response.status_code in _UPSTREAM_FAILURE_STATUSES
    _assert_failure_body(
        response.json(),
        expected_retryable=True,
        expected_upstream_status=429,
        expected_upstream_code=str(RATE_LIMIT_CODE),
    )
    # 适配器不自动重试：失败也只打一发。
    assert ledger.paths == [PLATFORM_GET_VOICE_PATH]
    assert len(ledger.calls) == 1
    assert platform_probe.selections == ["PlatformTtsSynthesizer"]
    assert local_probe.selections == []


def test_只读voices_200应用码1002_回retryable_true且带upstream_code(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ P-111 的核心格：HTTP 200 但业务码 1002（限流）。

    适配器按官方码表把 1002 标成可重试；只读口应**采信**它（矩阵 true），
    而不是按「200＋应用码一律 false」压平。`upstream_code` 必须保留。
    """
    ledger = _HttpLedger(
        {
            PLATFORM_GET_VOICE_PATH: _reply_with(
                200,
                {"base_resp": {"status_code": RATE_LIMIT_CODE, "status_msg": RATE_LIMIT_MESSAGE}},
            )
        }
    )
    platform_probe, local_probe = _install_tracks(monkeypatch, ledger)
    _set_cloud_env(monkeypatch)
    _assert_clean_start(platform_probe, local_probe, ledger)

    response = scene.get(VOICES_ROUTE)

    assert response.status_code in _UPSTREAM_FAILURE_STATUSES
    _assert_failure_body(
        response.json(),
        expected_retryable=True,
        expected_upstream_status=200,
        expected_upstream_code=str(RATE_LIMIT_CODE),
    )
    assert ledger.paths == [PLATFORM_GET_VOICE_PATH]
    assert len(ledger.calls) == 1


def test_只读voices_200应用码2061_回retryable_false(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """反证：只读口不是「一律 true」——2061 是表外码，不可重试（采信上游语义）。"""
    ledger = _HttpLedger(
        {
            PLATFORM_GET_VOICE_PATH: _reply_with(
                200,
                {"base_resp": {"status_code": TOKEN_PLAN_CODE, "status_msg": TOKEN_PLAN_MESSAGE}},
            )
        }
    )
    platform_probe, local_probe = _install_tracks(monkeypatch, ledger)
    _set_cloud_env(monkeypatch)
    _assert_clean_start(platform_probe, local_probe, ledger)

    response = scene.get(VOICES_ROUTE)

    assert response.status_code in _UPSTREAM_FAILURE_STATUSES
    _assert_failure_body(
        response.json(),
        expected_retryable=False,
        expected_upstream_status=200,
        expected_upstream_code=str(TOKEN_PLAN_CODE),
    )
    assert len(ledger.calls) == 1


def test_只读voices_连接超时_回retryable_true(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """连接失败＝请求确定没到上游 ⇒ 只读口重试有意义。"""
    ledger = _HttpLedger(
        {PLATFORM_GET_VOICE_PATH: _raise_with(httpx.ConnectTimeout("connect timeout"))}
    )
    platform_probe, local_probe = _install_tracks(monkeypatch, ledger)
    _set_cloud_env(monkeypatch)
    _assert_clean_start(platform_probe, local_probe, ledger)

    response = scene.get(VOICES_ROUTE)

    assert response.status_code in _UPSTREAM_FAILURE_STATUSES
    _assert_failure_body(response.json(), expected_retryable=True)
    assert len(ledger.calls) == 1


# ════════════════════════════════════════════════════════════════════
# 矩阵档 2：声音克隆 —— POST /api/speech/voice_clone ⇒ retryable false
# ════════════════════════════════════════════════════════════════════


def test_声音克隆_上传429限流_回retryable_false(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """克隆会真的在云上建一个音色：429 也不许诱导调用方双发／双计费。"""
    ledger = _HttpLedger(
        {
            PLATFORM_FILES_UPLOAD_PATH: _reply_with(
                429,
                {"base_resp": {"status_code": RATE_LIMIT_CODE, "status_msg": RATE_LIMIT_MESSAGE}},
            )
        }
    )
    platform_probe, local_probe = _install_tracks(monkeypatch, ledger)
    _set_cloud_env(monkeypatch)
    _write_wav(scene.workspace / CLONE_SAMPLE_REL)
    _assert_clean_start(platform_probe, local_probe, ledger)

    response = scene.post(VOICE_CLONE_ROUTE, {"audio_path": CLONE_SAMPLE_REL})

    assert response.status_code in (502, 503)
    _assert_failure_body(
        response.json(),
        expected_retryable=False,
        expected_upstream_status=429,
        expected_upstream_code=str(RATE_LIMIT_CODE),
    )
    assert ledger.paths == [PLATFORM_FILES_UPLOAD_PATH]
    assert len(ledger.calls) == 1
    assert platform_probe.selections == ["PlatformTtsSynthesizer"]
    assert local_probe.selections == []


# ════════════════════════════════════════════════════════════════════
# 矩阵档 3：设计 —— POST /api/speech/voice_design ⇒ retryable false
# ════════════════════════════════════════════════════════════════════


def test_设计_429限流_回retryable_false(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _HttpLedger(
        {
            PLATFORM_VOICE_DESIGN_PATH: _reply_with(
                429,
                {"base_resp": {"status_code": RATE_LIMIT_CODE, "status_msg": RATE_LIMIT_MESSAGE}},
            )
        }
    )
    platform_probe, local_probe = _install_tracks(monkeypatch, ledger)
    _set_cloud_env(monkeypatch)
    _assert_clean_start(platform_probe, local_probe, ledger)

    response = scene.post(VOICE_DESIGN_ROUTE, _design_payload())

    assert response.status_code in _UPSTREAM_FAILURE_STATUSES
    _assert_failure_body(
        response.json(),
        expected_retryable=False,
        expected_upstream_status=429,
        expected_upstream_code=str(RATE_LIMIT_CODE),
    )
    assert ledger.paths == [PLATFORM_VOICE_DESIGN_PATH]
    assert len(ledger.calls) == 1


def test_设计_200应用码1002_回retryable_false且带upstream_code(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-111 的关键格：设计口 200＋1002 必须仍是 false（内容型创建，重试无意义）。

    它与「只读 voices 200＋1002 ⇒ true」成对：同一个上游码，两种口两种分档。
    """
    ledger = _HttpLedger(
        {
            PLATFORM_VOICE_DESIGN_PATH: _reply_with(
                200,
                {"base_resp": {"status_code": RATE_LIMIT_CODE, "status_msg": RATE_LIMIT_MESSAGE}},
            )
        }
    )
    platform_probe, local_probe = _install_tracks(monkeypatch, ledger)
    _set_cloud_env(monkeypatch)
    _assert_clean_start(platform_probe, local_probe, ledger)

    response = scene.post(VOICE_DESIGN_ROUTE, _design_payload())

    assert response.status_code in _UPSTREAM_FAILURE_STATUSES
    _assert_failure_body(
        response.json(),
        expected_retryable=False,
        expected_upstream_status=200,
        expected_upstream_code=str(RATE_LIMIT_CODE),
    )
    assert len(ledger.calls) == 1


def test_设计_读超时_回retryable_false(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """读超时＝上游可能已经接活：创建口一律 false（防双发/双计费）。"""
    ledger = _HttpLedger(
        {PLATFORM_VOICE_DESIGN_PATH: _raise_with(httpx.ReadTimeout("read timeout"))}
    )
    platform_probe, local_probe = _install_tracks(monkeypatch, ledger)
    _set_cloud_env(monkeypatch)
    _assert_clean_start(platform_probe, local_probe, ledger)

    response = scene.post(VOICE_DESIGN_ROUTE, _design_payload())

    assert response.status_code in _UPSTREAM_FAILURE_STATUSES
    _assert_failure_body(response.json(), expected_retryable=False)
    assert len(ledger.calls) == 1


# ════════════════════════════════════════════════════════════════════
# 矩阵档 4：合成 —— POST /api/generate/speech ⇒ retryable false
# ════════════════════════════════════════════════════════════════════


def test_合成_429限流_回retryable_false(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _HttpLedger(
        {
            PLATFORM_T2A_PATH: _reply_with(
                429,
                {"base_resp": {"status_code": RATE_LIMIT_CODE, "status_msg": RATE_LIMIT_MESSAGE}},
            )
        }
    )
    platform_probe, local_probe = _install_tracks(monkeypatch, ledger)
    _set_cloud_env(monkeypatch)
    _assert_clean_start(platform_probe, local_probe, ledger)

    response = scene.post(GENERATE_SPEECH_PATH, _speech_payload(SPEECH_FILENAME))

    assert response.status_code in _UPSTREAM_FAILURE_STATUSES
    _assert_failure_body(
        response.json(),
        expected_retryable=False,
        expected_upstream_status=429,
        expected_upstream_code=str(RATE_LIMIT_CODE),
    )
    assert ledger.paths == [PLATFORM_T2A_PATH]
    assert len(ledger.calls) == 1


def test_合成_500_回retryable_false(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """上游 5xx 对只读口 true、对合成口 false——同一状态码，按端点分档。"""
    ledger = _HttpLedger(
        {PLATFORM_T2A_PATH: _reply_with(500, {"detail": "busy"})}
    )
    platform_probe, local_probe = _install_tracks(monkeypatch, ledger)
    _set_cloud_env(monkeypatch)
    _assert_clean_start(platform_probe, local_probe, ledger)

    response = scene.post(GENERATE_SPEECH_PATH, _speech_payload(SPEECH_FILENAME))

    assert response.status_code in _UPSTREAM_FAILURE_STATUSES
    _assert_failure_body(
        response.json(),
        expected_retryable=False,
        expected_upstream_status=500,
    )
    assert len(ledger.calls) == 1


# ════════════════════════════════════════════════════════════════════
# 矩阵档 5：提交 —— POST /api/generate/speech/submit ⇒ retryable false
# ════════════════════════════════════════════════════════════════════


def _extract_background_failure_body(
    caplog: pytest.LogCaptureFixture,
) -> dict[str, Any]:
    """从 `_finish_speech_submit` 的 ERROR 日志里取回**真实的失败体 JSON**。

    提交口在返回 201 之前不发上游请求；失败体没有 HTTP 响应可承载，只进日志。
    日志模板（`generation.py::_finish_speech_submit`）：
    `提交口：task_id=%s 的合成失败（HTTP %s，体 %s）`。
    """
    decoder = json.JSONDecoder()
    deadline = time.monotonic() + BACKGROUND_WAIT_SECONDS
    while time.monotonic() < deadline:
        for record in caplog.records:
            if record.name != GENERATION_LOGGER_NAME:
                continue
            message = record.getMessage()
            if BACKGROUND_FAILURE_MARKER not in message:
                continue
            start = message.find("{")
            assert start >= 0, f"后台失败日志里没有体：{message!r}"
            body, _ = decoder.raw_decode(message[start:])
            assert isinstance(body, dict), f"后台失败体不是对象：{body!r}"
            return body
        time.sleep(BACKGROUND_POLL_SECONDS)
    raise AssertionError(
        "提交口的后台任务没有在时限内报出失败体——"
        "检查 `_finish_speech_submit` 是否仍在失败时写 ERROR 日志"
    )


def test_提交_后台429限流_失败体回retryable_false(
    scene: _Scene,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """提交口先回 201（调用方看不到失败体）；后台真打 t2a 失败时，那份失败体
    里 `retryable` 也必须是 false——否则消费日志/重放的一侧会被诱导双发。"""
    ledger = _HttpLedger(
        {
            PLATFORM_T2A_PATH: _reply_with(
                429,
                {"base_resp": {"status_code": RATE_LIMIT_CODE, "status_msg": RATE_LIMIT_MESSAGE}},
            )
        }
    )
    platform_probe, local_probe = _install_tracks(monkeypatch, ledger)
    _set_cloud_env(monkeypatch)
    _assert_clean_start(platform_probe, local_probe, ledger)
    caplog.set_level(logging.ERROR, logger=GENERATION_LOGGER_NAME)

    with TestClient(scene.app) as client:
        response = client.post(
            GENERATE_SPEECH_SUBMIT_PATH, json=_speech_payload(SPEECH_SUBMIT_FILENAME)
        )
        # 提交口回体本身没有 retryable：调用方拿到的是 201 ＋ 任务卡。
        assert response.status_code == 201
        body = response.json()
        assert body["ok"] is True
        assert "retryable" not in body
        failure_body = _extract_background_failure_body(caplog)

    _assert_failure_body(
        failure_body,
        expected_retryable=False,
        expected_upstream_status=429,
        expected_upstream_code=str(RATE_LIMIT_CODE),
    )
    # 后台真打了一发 t2a（且只有一发：适配器不自动重试）。
    assert ledger.paths == [PLATFORM_T2A_PATH]
    assert len(ledger.calls) == 1
