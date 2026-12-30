r"""路由级 TTS 选轨钉子：`TTS_PROVIDER` → 云轨（MiniMax 官方平台）／本地／响亮失败。

## 为什么还要这一件（单测已有，但路由级没有）

- `tests/canvas/test_tts_synthesizer.py` 钉的是 `resolve_tts_track()` 与
  `resolve_tts_synthesizer()` **本身**；
- `tests/canvas/test_tts_cloud_platform.py` 直接 new 适配器，路由不出现在链上；
- `tests/server/test_speech_routes.py` 打真路由，但三个适配器的 `synthesize`
  被 `TrackRecorder` 替身顶掉；
- `tests/server/test_speech_route_adapter_seam.py` 有真路由＋真适配器，但平台那支只覆盖
  `list_voices`（`POST /v1/get_voice`），**平台 TTS 合成（`POST /v1/t2a_v2`）与
  声音克隆上传 purpose 在路由级没有证人**。

平台 TTS 入库后，缺口是：
「请求 → 真路由 → 真选轨口 → `PlatformTtsSynthesizer` → 出网那一跳」到底有没有真接上。

## ★ 轨名口径（按源码钉，不按转述钉）

TTS 的选轨只有一个键，`canvas/tts_synthesizer.py` 逐行可核：

| 键 | 取值 | 归一 / 缺省 |
|---|---|---|
| `TTS_PROVIDER`（`resolve_tts_track`） | `local`／`cloud` | 缺省 `local` |

`cloud` 是**正常轨名**（不是弃用别名），云轨只有 MiniMax 官方平台适配器。
写 `platform` 是未知值，按 `TtsNotConfiguredError` **响亮失败**（本文件专门钉住
这一格，防"以为写 platform 就会走平台"）。

## 真路由

夹具用**真 `create_app`**（`server.app.create_app`）——不手工 `include_router`：
五条语音路由由 `server/app.py` 自己挂。`entry.main` 额外挂的两件事（前缀剥离中间件、
静态目录 mount）不在这五条 POST/GET 路径上；本测试与 `tests/integration/conftest.py`
的 `server_factory` 同一 app 装配口径。

## 两张网（都不出真网）

| 轨 | 做法 | 能证明什么 |
|---|---|---|
| 平台 | 真 `PlatformTtsSynthesizer` ＋ 注入 `httpx.MockTransport` | 路径／头／体／次数／回体映射／上传 purpose |
| 本地 | 真 `LocalTtsSynthesizer` ＋ 注入 `MockTransport`（假 worker 写真 WAV） | `TTS_PROVIDER=local` 时只打 `/tts` |

未选中的轨一律装**探针**：本地轨装哨兵（一被构造就炸——构造点本身即判据）。

## 判据（逐格）

- 云轨（`TTS_PROVIDER=cloud`）⇒ **恰 1 次** `POST /v1/t2a_v2`，
  `Authorization: Bearer`、**无** `token` 头；本地 0 次；
- `local` ⇒ 恰 1 次 `POST /tts`，云轨 0 次；
- 提交口平台轨 ⇒ 201 后后台真打 1 次 `/v1/t2a_v2` 并落盘；
- 声音克隆（平台）⇒ 上传两跳的 `purpose` 依次是 **`voice_clone`（主样本）** 与
  **`prompt_audio`（提示音频）**，声音克隆体 `file_id`／`clone_prompt.prompt_audio`
  分别对应两次上传回的 id；
- 未知 `TTS_PROVIDER` ⇒ 500 `SPEECH_UNAVAILABLE`，句子里点名键、原值与可选值；
  **零构造、零上游**（不许静默回落）。
"""

from __future__ import annotations

import io
import json
import re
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
from canvas.media_asset_record import MEDIA_EDIT_OUTPUT_SUBDIR
from canvas.tts_cloud_platform import (
    PLATFORM_FILES_UPLOAD_PATH,
    PLATFORM_T2A_PATH,
    PLATFORM_UPLOAD_PURPOSE_PROMPT_AUDIO,
    PLATFORM_UPLOAD_PURPOSE_VOICE_CLONE,
    PLATFORM_VOICE_CLONE_PATH,
)
from canvas.tts_local import ENV_TTS_LOCAL_BASE_URL, LOCAL_TTS_PATH
from canvas.tts_synthesizer import (
    ENV_TTS_PROVIDER,
    TRACK_CLOUD,
    TRACK_LOCAL,
    TtsNotConfiguredError,
    resolve_tts_track,
)
from server.app import create_app
from server.routers.generation import (
    GENERATE_SPEECH_PATH,
    GENERATE_SPEECH_SUBMIT_PATH,
    SPEECH_UNAVAILABLE_CODE,
)
from server.routers.voice_isolation import (
    VOICE_CLONE_ROUTE,
    VOICE_DESIGN_ROUTE,
    VOICES_ROUTE,
)

# ── 常量（不许魔法串）──────────────────────────────────────────────────

PLATFORM_HOST: Final = "platform.tts-seam.invalid"
FAKE_API_KEY: Final = "sk-tts-seam-fake-key"
PLATFORM_PROMPT: Final = "路由级平台选轨钉子：这句话必须原样上线。"
PLATFORM_FILENAME: Final = "seam-platform-env"
PLATFORM_SUBMIT_FILENAME: Final = "seam-platform-submit"
LOCAL_FILENAME: Final = "seam-local-env"
CLONE_SAMPLE_REL: Final = "samples/sample.wav"
CLONE_PROMPT_REL: Final = "samples/prompt.wav"
CLONE_PROMPT_TEXT: Final = "提示音频对应的文本"
UNKNOWN_PROVIDER: Final = "platform"  # 需求里的写法；TTS 今天不认它（见模块头）

# 平台回体：`data.audio` 是 hex，`extra_info.audio_length` 是毫秒。
PLATFORM_AUDIO_BYTES: Final = b"PLATFORM-TTS-AUDIO-BYTES"
PLATFORM_AUDIO_HEX: Final = PLATFORM_AUDIO_BYTES.hex()
PLATFORM_AUDIO_LENGTH_MS: Final = 2500
PLATFORM_DURATION_SECONDS: Final = PLATFORM_AUDIO_LENGTH_MS / 1000

# 本地 worker：只出 WAV，适配器用真 ffmpeg 转 mp3。
WAV_SAMPLE_RATE_HZ: Final = 8000
WAV_SAMPLE_COUNT: Final = 800  # 0.1s 静音：短，但够 ffmpeg 真转出一个 mp3
WORKER_DURATION_SECONDS: Final = 1.25
MP3_MAGIC: Final = b"ID3"

# 两次上传回不同 id —— 声音克隆体里能据此对出"哪次上传对应哪个字段"。
UPLOAD_FILE_IDS: Final[dict[str, int]] = {
    PLATFORM_UPLOAD_PURPOSE_VOICE_CLONE: 1001,
    PLATFORM_UPLOAD_PURPOSE_PROMPT_AUDIO: 1002,
}
_PURPOSE_FIELD_RE: Final = re.compile(rb'name="purpose"\r\n\r\n([^\r\n]+)')

ENV_STARDUST_DATA_DIR: Final = "STARDUST_DATA_DIR"
ENV_STARDUST_ASSET_CENTER_DIR: Final = "STARDUST_ASSET_CENTER_DIR"
ENV_STARDUST_WORKSPACE_INSTANCE_ID: Final = "STARDUST_WORKSPACE_INSTANCE_ID"
ENV_STARDUST_WORKSPACE_GENERATION: Final = "STARDUST_WORKSPACE_GENERATION"


# ── 真 WAV（本地 worker 与克隆样本共用）────────────────────────────────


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


# ── 假上游：按路径回体，并把每一跳按序记下 ──────────────────────────────


class _HttpLedger:
    """假上游。未声明的路径回 404（并在 `calls` 里留证据，测试再断言路径表）。"""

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


def _multipart_purpose(request: httpx.Request) -> str:
    match = _PURPOSE_FIELD_RE.search(request.content)
    assert match is not None, "上传体里没有 purpose 字段"
    return match.group(1).decode("ascii")


def _platform_tts_reply(request: httpx.Request) -> httpx.Response:
    del request
    return httpx.Response(
        200,
        json={
            "base_resp": {"status_code": 0, "status_msg": "success"},
            "data": {"audio": PLATFORM_AUDIO_HEX, "status": 2},
            "extra_info": {"audio_length": PLATFORM_AUDIO_LENGTH_MS},
        },
    )


def _local_worker_reply(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content.decode("utf-8"))
    Path(body["output_path"]).write_bytes(_wav_bytes())
    return httpx.Response(
        200,
        json={
            "ok": True,
            "path": body["output_path"],
            "duration": WORKER_DURATION_SECONDS,
            "engine": "seam-witness",
        },
    )


def _upload_reply(request: httpx.Request) -> httpx.Response:
    purpose = _multipart_purpose(request)
    return httpx.Response(
        200,
        json={
            "base_resp": {"status_code": 0, "status_msg": "success"},
            "file": {"file_id": UPLOAD_FILE_IDS[purpose]},
        },
    )


def _clone_reply(request: httpx.Request) -> httpx.Response:
    del request
    return httpx.Response(
        200,
        json={"base_resp": {"status_code": 0, "status_msg": "success"}},
    )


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


def _install_local(
    monkeypatch: pytest.MonkeyPatch, *, ledger: _HttpLedger | None
) -> _TrackProbe:
    return _install_track(
        monkeypatch,
        module=local_module,
        class_name="LocalTtsSynthesizer",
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

    def get(self, route: str) -> Any:
        with TestClient(self.app) as client:
            return client.get(route)


@pytest.fixture(autouse=True)
def hermetic_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """清掉开发机上的残留配置；测试只吃自己给的那份输入。"""
    for name in (
        ENV_TTS_PROVIDER,
        ENV_TTS_CLOUD_BASE_URL,
        ENV_TTS_CLOUD_API_KEY,
        ENV_TTS_LOCAL_BASE_URL,
        ENV_STARDUST_WORKSPACE_INSTANCE_ID,
        ENV_STARDUST_WORKSPACE_GENERATION,
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(ENV_STARDUST_DATA_DIR, str(tmp_path / "hub"))
    monkeypatch.setenv(ENV_STARDUST_ASSET_CENTER_DIR, str(tmp_path / "asset-center"))


@pytest.fixture
def scene(tmp_path: Path) -> _Scene:
    workspace = tmp_path / "ws"
    (workspace / "samples").mkdir(parents=True)
    (workspace / "canvas.json").write_text(
        json.dumps(
            {"version": 1, "mode": "workflow", "nodes": [], "edges": []},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return _Scene(workspace, create_app(workspace / "canvas.json"))


def _set_cloud_env(monkeypatch: pytest.MonkeyPatch, *, host: str) -> None:
    monkeypatch.setenv(ENV_TTS_PROVIDER, TRACK_CLOUD)
    monkeypatch.setenv(ENV_TTS_CLOUD_BASE_URL, f"https://{host}")
    monkeypatch.setenv(ENV_TTS_CLOUD_API_KEY, FAKE_API_KEY)


def _sync_payload(filename: str, *, prompt: str = PLATFORM_PROMPT) -> dict[str, Any]:
    return {
        "backend": "auto",
        "prompt": prompt,
        "filename": filename,
        "params": {
            "voice_id": "voice-route-pin",
            "speed": "1.25",
            "language_boost": "zh",
        },
    }


def _assert_no_side_track(
    platform_probe: _TrackProbe,
    local_probe: _TrackProbe,
    *,
    expect_platform: bool,
    expect_local: bool = False,
) -> None:
    """未选中的轨必须 0 构造、0 请求。"""
    if not expect_platform:
        assert platform_probe.selections == []
        assert platform_probe.request_paths == []
    if not expect_local:
        assert local_probe.selections == []


# ── 装配：五条语音路由由 create_app 自己挂 ────────────────────────────


def _app_paths(app: Any) -> set[str | None]:
    """把 app 的路由表摊平。

    ★ 本仓 FastAPI 版本把 `include_router` 收成 `_IncludedRouter`（懒展开）——
    `app.routes` 里那一格没有 `.path`，真路径在 `original_router.routes` 上。
    只看 `app.routes` 会得到"路由没挂"的**假红**（见过）。
    """
    paths: set[str | None] = set()
    for route in app.routes:
        original = getattr(route, "original_router", None)
        if original is None:
            paths.add(getattr(route, "path", None))
            continue
        paths.update(getattr(sub, "path", None) for sub in original.routes)
    return paths


def test_create_app自带五条语音路由(scene: _Scene) -> None:
    paths = _app_paths(scene.app)
    assert {
        GENERATE_SPEECH_PATH,
        GENERATE_SPEECH_SUBMIT_PATH,
        VOICES_ROUTE,
        VOICE_CLONE_ROUTE,
        VOICE_DESIGN_ROUTE,
    } <= paths


# ── 云缺省 ＝ 平台：真路由 → 真选轨 → PlatformTtsSynthesizer → /v1/t2a_v2 ──


def test_云轨平台_同步口_恰一次t2a_零本地(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    platform_ledger = _HttpLedger({PLATFORM_T2A_PATH: _platform_tts_reply})
    platform_probe = _install_platform(monkeypatch, ledger=platform_ledger)
    local_probe = _install_local(monkeypatch, ledger=None)
    _set_cloud_env(monkeypatch, host=PLATFORM_HOST)

    # 窗口先证：装好之后、发请求之前，计数必须是 0/0。
    assert platform_ledger.calls == []
    assert platform_probe.selections == []
    assert local_probe.selections == []

    response = scene.post(GENERATE_SPEECH_PATH, _sync_payload(PLATFORM_FILENAME))

    assert response.status_code == 201
    body = response.json()
    assert list(body) == ["ok", "path", "duration", "backend_used"]
    assert body == {
        "ok": True,
        "path": f"{MEDIA_EDIT_OUTPUT_SUBDIR}/{PLATFORM_FILENAME}.mp3",
        "duration": PLATFORM_DURATION_SECONDS,
        "backend_used": "minimax_tts",
    }
    landed = scene.workspace / body["path"]
    assert landed.read_bytes() == PLATFORM_AUDIO_BYTES

    # 后断：恰 1 次平台 t2a；头只有 Bearer（没有 token）。
    assert platform_probe.selections == ["PlatformTtsSynthesizer"]
    assert platform_ledger.paths == [PLATFORM_T2A_PATH]
    request = platform_ledger.calls[0]
    assert request.method == "POST"
    assert request.url.host == PLATFORM_HOST
    assert request.headers["authorization"] == f"Bearer {FAKE_API_KEY}"
    assert "token" not in request.headers
    assert request.headers["content-type"].startswith("application/json")
    wire = platform_ledger.json_body(0)
    assert list(wire) == [
        "model",
        "text",
        "stream",
        "output_format",
        "voice_setting",
        "audio_setting",
        "language_boost",
        "subtitle_enable",
    ]
    assert wire == {
        "model": "speech-2.8-hd",
        "text": PLATFORM_PROMPT,
        "stream": False,
        "output_format": "hex",
        "voice_setting": {
            "voice_id": "voice-route-pin",
            "speed": 1.25,
            "vol": 1.0,
            "pitch": 0,
        },
        "audio_setting": {
            "format": "mp3",
            "sample_rate": 32000,
            "bitrate": 128000,
            "channel": 1,
        },
        "language_boost": "zh",
        "subtitle_enable": True,
    }
    _assert_no_side_track(
        platform_probe,
        local_probe,
        expect_platform=True,
    )


# ── 本地轨：`TTS_PROVIDER=local` ⇒ 只打本地 worker ─────────────────────


def test_local_auto按env选到本地worker_零云(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    platform_ledger = _HttpLedger({PLATFORM_T2A_PATH: _platform_tts_reply})
    local_ledger = _HttpLedger({LOCAL_TTS_PATH: _local_worker_reply})
    platform_probe = _install_platform(monkeypatch, ledger=platform_ledger)
    local_probe = _install_local(monkeypatch, ledger=local_ledger)
    monkeypatch.setenv(ENV_TTS_PROVIDER, TRACK_LOCAL)

    # 窗口先证。
    assert local_ledger.calls == []
    assert platform_ledger.calls == []

    response = scene.post(GENERATE_SPEECH_PATH, _sync_payload(LOCAL_FILENAME))

    assert response.status_code == 201
    body = response.json()
    assert body == {
        "ok": True,
        "path": f"{MEDIA_EDIT_OUTPUT_SUBDIR}/{LOCAL_FILENAME}.mp3",
        "duration": WORKER_DURATION_SECONDS,
        "backend_used": "local",
    }
    landed = (scene.workspace / body["path"]).read_bytes()
    assert landed != _wav_bytes()  # 真 ffmpeg 转过一道
    assert landed[: len(MP3_MAGIC)] == MP3_MAGIC

    assert local_probe.selections == ["LocalTtsSynthesizer"]
    assert local_ledger.paths == [LOCAL_TTS_PATH]
    assert local_ledger.calls[0].url.port == 7862  # 缺省本机 worker 口
    _assert_no_side_track(
        platform_probe,
        local_probe,
        expect_platform=False,
        expect_local=True,
    )


# ── 提交口：回 201 后，后台任务真的走平台 ──────────────────────────────


def test_提交口_平台轨_后台恰一次t2a并落盘(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    platform_ledger = _HttpLedger({PLATFORM_T2A_PATH: _platform_tts_reply})
    platform_probe = _install_platform(monkeypatch, ledger=platform_ledger)
    local_probe = _install_local(monkeypatch, ledger=None)
    _set_cloud_env(monkeypatch, host=PLATFORM_HOST)

    assert platform_ledger.calls == []

    with TestClient(scene.app) as client:
        response = client.post(
            GENERATE_SPEECH_SUBMIT_PATH, json=_sync_payload(PLATFORM_SUBMIT_FILENAME)
        )
        assert response.status_code == 201
        body = response.json()
        assert list(body) == [
            "ok",
            "task_id",
            "status",
            "media_type",
            "backend_used",
        ]
        assert body["ok"] is True
        assert body["status"] == "processing"
        assert body["media_type"] == "speech"
        assert body["backend_used"] == "minimax_tts"

        # 后台任务：等它真打出 t2a 并落盘（最多 5s）。
        landed = scene.workspace / MEDIA_EDIT_OUTPUT_SUBDIR / f"{PLATFORM_SUBMIT_FILENAME}.mp3"
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if platform_ledger.calls and landed.exists() and landed.read_bytes():
                break
            time.sleep(0.05)
        assert platform_ledger.calls, "提交口的后台任务没有打到 /v1/t2a_v2"
        assert landed.read_bytes() == PLATFORM_AUDIO_BYTES

    assert platform_ledger.paths == [PLATFORM_T2A_PATH]
    assert set(platform_probe.selections) == {"PlatformTtsSynthesizer"}
    _assert_no_side_track(
        platform_probe,
        local_probe,
        expect_platform=True,
    )


# ── 克隆上传 purpose：主样本 voice_clone、提示音频 prompt_audio ────────


def test_声音克隆_平台轨_两跳上传purpose与克隆体对位(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone_ledger = _HttpLedger(
        {
            PLATFORM_FILES_UPLOAD_PATH: _upload_reply,
            PLATFORM_VOICE_CLONE_PATH: _clone_reply,
        }
    )
    platform_probe = _install_platform(monkeypatch, ledger=clone_ledger)
    local_probe = _install_local(monkeypatch, ledger=None)
    _set_cloud_env(monkeypatch, host=PLATFORM_HOST)

    _write_wav(scene.workspace / CLONE_SAMPLE_REL)
    _write_wav(scene.workspace / CLONE_PROMPT_REL)

    assert clone_ledger.calls == []

    response = scene.post(
        VOICE_CLONE_ROUTE,
        {
            "audio_path": CLONE_SAMPLE_REL,
            "prompt_audio_path": CLONE_PROMPT_REL,
            "prompt_text": CLONE_PROMPT_TEXT,
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert list(body) == ["voice_id"]
    assert body["voice_id"].startswith("hub_")

    # 后断：上传两跳（主样本 → 提示音频）＋ 声音克隆一跳，顺序与路径都钉死。
    assert platform_probe.selections == ["PlatformTtsSynthesizer"]
    assert clone_ledger.paths == [
        PLATFORM_FILES_UPLOAD_PATH,
        PLATFORM_FILES_UPLOAD_PATH,
        PLATFORM_VOICE_CLONE_PATH,
    ]
    sample_upload, prompt_upload, clone_request = clone_ledger.calls

    # ① purpose 是按用途分开的（修过的那一格）：主样本 voice_clone，
    #    提示音频 prompt_audio。两次都写死 voice_clone ⇒ 这里红。
    assert _multipart_purpose(sample_upload) == PLATFORM_UPLOAD_PURPOSE_VOICE_CLONE
    assert _multipart_purpose(prompt_upload) == PLATFORM_UPLOAD_PURPOSE_PROMPT_AUDIO
    for upload, filename in (
        (sample_upload, "sample.wav"),
        (prompt_upload, "prompt.wav"),
    ):
        assert upload.method == "POST"
        assert upload.headers["authorization"] == f"Bearer {FAKE_API_KEY}"
        assert "token" not in upload.headers
        assert upload.headers["content-type"].startswith(
            "multipart/form-data; boundary="
        )
        assert upload.content.count(b'name="purpose"') == 1
        assert f'filename="{filename}"'.encode() in upload.content
        assert b"audio/wav" in upload.content
        assert _wav_bytes()[:12] in upload.content  # 真 WAV 头进了多部件

    # ② 声音克隆体把两次上传的 file_id 放对字段。
    assert clone_request.method == "POST"
    assert clone_request.headers["authorization"] == f"Bearer {FAKE_API_KEY}"
    assert "token" not in clone_request.headers
    clone_body = clone_ledger.json_body(2)
    assert list(clone_body) == ["file_id", "voice_id", "clone_prompt"]
    assert clone_body == {
        "file_id": UPLOAD_FILE_IDS[PLATFORM_UPLOAD_PURPOSE_VOICE_CLONE],
        "voice_id": body["voice_id"],
        "clone_prompt": {
            "prompt_audio": UPLOAD_FILE_IDS[PLATFORM_UPLOAD_PURPOSE_PROMPT_AUDIO],
            "prompt_text": CLONE_PROMPT_TEXT,
        },
    }
    _assert_no_side_track(
        platform_probe,
        local_probe,
        expect_platform=True,
    )


# ── 未知值：响亮失败，绝不静默回落 ─────────────────────────────────────


def test_TTS_PROVIDER_platform_响亮失败_零构造零上游(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """需求里写的 `TTS_PROVIDER=platform` 在 TTS 今天**不是**合法值。

    源码契约是单键（`TTS_PROVIDER=local|cloud`）；
    这一格钉住"未知值必须响亮失败、不许静默当成 cloud"。若产品决定把 ASR 的
    单键语义搬给 TTS，这条用例会红——那是**有意的契约变更**，届时同步改。
    """
    platform_ledger = _HttpLedger({PLATFORM_T2A_PATH: _platform_tts_reply})
    platform_probe = _install_platform(monkeypatch, ledger=platform_ledger)
    local_probe = _install_local(monkeypatch, ledger=None)
    monkeypatch.setenv(ENV_TTS_PROVIDER, UNKNOWN_PROVIDER)
    monkeypatch.setenv(ENV_TTS_CLOUD_BASE_URL, f"https://{PLATFORM_HOST}")
    monkeypatch.setenv(ENV_TTS_CLOUD_API_KEY, FAKE_API_KEY)

    assert platform_ledger.calls == []

    response = scene.post(GENERATE_SPEECH_PATH, _sync_payload(PLATFORM_FILENAME))

    assert response.status_code == 500
    body = response.json()
    assert body["code"] == SPEECH_UNAVAILABLE_CODE
    assert body["retryable"] is False
    for fragment in (ENV_TTS_PROVIDER, UNKNOWN_PROVIDER, TRACK_LOCAL, TRACK_CLOUD):
        assert fragment in body["message"]
    # 零构造、零上游：没有静默回落到任何一条轨。
    assert platform_probe.selections == []
    assert local_probe.selections == []
    assert platform_ledger.calls == []
    # 直接调选轨口也必须是同一格（不是只有路由层碰巧拦下）。
    with pytest.raises(TtsNotConfiguredError):
        resolve_tts_track(UNKNOWN_PROVIDER)


