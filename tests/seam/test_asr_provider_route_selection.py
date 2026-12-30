r"""路由级 ASR 选轨钉子：`ASR_PROVIDER` → 平台／本地／未知值。

## 为什么还要这一件（单测已有，但路由级没有）

`tests/canvas/test_asr_transcriber.py` 钉的是 `resolve_asr_transcriber()` **本身**；
`tests/server/test_media_edit_routes.py` 钉的是路由体，但把选轨口换成了替身
（`_install_track`）。缺口是：**三条路由在 `ASR_PROVIDER=platform` 时是否真的
把请求交给 `PlatformAsrTranscriber` 并打到 `POST /v1/speech_to_text`**——不是
"接口在不在"，是"选轨真的换到了另一条轨"。

## 真路由

夹具用**真 `create_app`**（`server.app.create_app`）——**不手工 include_router**：
`media_edit.router` 由 `server/app.py` 自己挂上。因此这条路证明的是
「请求 → 路由 → `resolve_asr_transcriber()` → 适配器」整条。

`entry.main` 额外挂的两件事（前缀剥离中间件、静态目录 mount）不在这三条 POST
路径上；这里用的是 `create_app`，与 `tests/integration/conftest.py` 的
`server_factory` 同一 app 装配口径。

## 两张网（都不出真网）

| 轨 | 做法 | 能证明什么 |
|---|---|---|
| 平台 | 真 `PlatformAsrTranscriber` ＋ 注入 `httpx.MockTransport` | 路径／头／体／次数／回体映射 |
| 本地 | `LocalAsrTranscriber` 换成**哨兵**（一被构造就炸） | 0 次本地 worker（该轨先构造、再 ffmpeg、再打 `/asr`，构造点即最早判据） |

平台回体按官方 `verbose_json` 形状（`text` ＋ `duration` ＋ `segments[{start,end,speaker,text}]`）；
音频是测试内生成的**真 WAV**（RIFF/WAVE/PCM 头＋静音帧），不读任何 E 盘样本。

## 判据（逐格）

- `platform`／旧值 `cloud` ⇒ **恰 1 次** `POST /v1/speech_to_text`，`model=asr-1.0`、
  `file=tone.wav`、`language` 在**请求头**、`Authorization: Bearer`（无 `token` 头）；
  **0 次**本地 worker 构造；
- 未知值 ⇒ F-05 `500 {code:"ASR_UNAVAILABLE", message:…}`（带变量名与可选值），
  F-14 按其 in-band 形状 `201 {ok:false,error_code:"backend_error"}`；
  两条都**零上游、零构造**——不许静默回落到任何一条轨。
"""

from __future__ import annotations

import json
import logging
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

import httpx
import pytest
from fastapi.testclient import TestClient

import canvas.asr_cloud_platform as platform_module
import canvas.asr_local as local_module
from canvas.asr_cloud_platform import (
    ENV_ASR_CLOUD_API_KEY,
    ENV_ASR_CLOUD_BASE_URL,
    PLATFORM_ASR_MODEL,
    PLATFORM_ASR_PATH,
    PLATFORM_ASR_RESPONSE_FORMAT,
)
from canvas.asr_transcriber import (
    ENV_ASR_PROVIDER,
    TRACK_CLOUD,
    TRACK_LOCAL,
    TRACK_PLATFORM,
)
from server.app import create_app
from server.routers.media_edit import (
    ASR_MEDIAKIT_ROUTE,
    ASR_ROUTE,
    ASR_UNAVAILABLE_CODE,
    ASR_WHISPER_ROUTE,
    BACKEND_ERROR_CODE,
)
# ⚠️ 本仓 FastAPI（0.141.1）把 `include_router` 收成 `_IncludedRouter`（顶层没有 `.path`）；
# 摊平路由表必须钻进那一层（同族写法：`tests/server/test_app_router_wiring*.py`）。
from tests.server.router_wiring_support import _iter_registered_routes

# ── 常量（不许魔法串）──────────────────────────────────────────────────

PLATFORM_HOST: Final = "platform.example.test"
PLATFORM_API_KEY: Final = "sk-platform-route-test"

AUDIO_REL_PATH: Final = "media/tone.wav"
WAV_SAMPLE_RATE_HZ: Final = 16_000
WAV_CHANNELS: Final = 1
WAV_BITS_PER_SAMPLE: Final = 16
WAV_SECONDS: Final = 0.25
WAV_MAGIC: Final = b"RIFF"
WAVE_MAGIC: Final = b"WAVE"
PCM_FORMAT: Final = 1
WAV_HEADER_BYTES: Final = 44

MEDIAKIT_FILENAME: Final = "pin-mediakit"
WHISPER_FILENAME: Final = "pin-whisper"
SUBTITLE_INTERMEDIATES_REL: Final = ".stardust/subtitle-intermediates"

UNKNOWN_TRACK: Final = "carrier-pigeon"
DEPRECATION_MARKER: Final = "旧值"

# 官方 `verbose_json` 回体（段带 speaker；平台件把它映射进 AsrSegment，但 F-05 回体不暴露 speaker）。
PLATFORM_REPLY: Final = {
    "text": "平台转写原始文本。第二句。",
    "duration": 3.5,
    "n_speakers": 2,
    "segments": [
        {"id": 0, "start": 0.0, "end": 1.5, "speaker": "S1", "text": "平台转写原始文本。"},
        {"id": 1, "start": 1.5, "end": 3.5, "speaker": "S2", "text": "第二句。"},
    ],
}

# 测试 app 收尾别落进真机目录（与 `tests/seam/test_seam_11_comfyui_protocol.py` 同口径）。
ENV_STARDUST_DATA_DIR: Final = "STARDUST_DATA_DIR"
ENV_STARDUST_ASSET_CENTER_DIR: Final = "STARDUST_ASSET_CENTER_DIR"
ENV_STARDUST_WORKSPACE_INSTANCE_ID: Final = "STARDUST_WORKSPACE_INSTANCE_ID"
ENV_STARDUST_WORKSPACE_GENERATION: Final = "STARDUST_WORKSPACE_GENERATION"


# ── 真 WAV 夹具 ─────────────────────────────────────────────────────────


def _write_wav(path: Path) -> None:
    """写一个**真 WAV**（RIFF/WAVE/fmt/data，16 kHz 单声道 16-bit PCM 静音）。

    Why 不用假字节：回体映射与 multipart 的 `filename`／MIME 都由路径与文件本体推出；
    假字节虽然也能过，但"这是不是一个音频"这条线索就没了。样本只有 0.25 秒（约 8 KB），
    测试内生成，不依赖任何外部路径。
    """
    frame_count = int(WAV_SAMPLE_RATE_HZ * WAV_SECONDS)
    block_align = WAV_CHANNELS * WAV_BITS_PER_SAMPLE // 8
    byte_rate = WAV_SAMPLE_RATE_HZ * block_align
    data = b"\x00\x00" * frame_count * WAV_CHANNELS
    header = b"".join(
        (
            WAV_MAGIC,
            struct.pack("<I", WAV_HEADER_BYTES - 8 + len(data)),
            WAVE_MAGIC,
            b"fmt ",
            struct.pack(
                "<IHHIIHH",
                16,  # fmt chunk 长度
                PCM_FORMAT,
                WAV_CHANNELS,
                WAV_SAMPLE_RATE_HZ,
                byte_rate,
                block_align,
                WAV_BITS_PER_SAMPLE,
            ),
            b"data",
            struct.pack("<I", len(data)),
        )
    )
    path.write_bytes(header + data)


# ── 上游记录器与三条轨的探针 ───────────────────────────────────────────


class _HttpLedger:
    """假上游：按路径回体，并把每一跳（方法/URL/头/体）如实记下。"""

    def __init__(self, replies: dict[str, httpx.Response]) -> None:
        self.replies = dict(replies)
        self.calls: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        reply = self.replies.get(request.url.path)
        if reply is None:
            # 走到没登记的路径 = 选轨/端点漂了；回 404 让路由把失败带出来，
            # 同时 `calls` 里留下证据（测试随后会断言路径表）。
            return httpx.Response(
                404, json={"error": f"unexpected path {request.url.path}"}
            )
        return reply

    @property
    def paths(self) -> list[str]:
        return [request.url.path for request in self.calls]


@dataclass
class _TrackProbe:
    """一条轨的构造探针：`selections` 非空 = 选轨真的选中了它。"""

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
    """把某条轨的类换成工厂：记下"被选中"，并给真适配器注入 `MockTransport`。

    `ledger is None` ⇒ 该轨是**哨兵**（本地轨用）：一被构造就炸。本地轨的最早
    可观测点就是构造（构造后才会 ffmpeg／打 `/asr`），所以这里不需要假服务。
    """
    original = getattr(module, class_name)
    probe = _TrackProbe(class_name=class_name, ledger=ledger)

    def factory(*args: Any, **kwargs: Any) -> Any:
        probe.selections.append(class_name)
        if ledger is None:
            raise AssertionError(
                f"{class_name} 不该被选中：ASR_PROVIDER 选错了轨（或发生了静默回落）"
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
    monkeypatch: pytest.MonkeyPatch,
    *,
    ledger: _HttpLedger | None,
) -> _TrackProbe:
    return _install_track(
        monkeypatch,
        module=platform_module,
        class_name="PlatformAsrTranscriber",
        ledger=ledger,
    )


def _install_local(monkeypatch: pytest.MonkeyPatch) -> _TrackProbe:
    """本地轨永远是哨兵（它的失败面在构造之后，构造点是最早判据）。"""
    return _install_track(
        monkeypatch,
        module=local_module,
        class_name="LocalAsrTranscriber",
        ledger=None,
    )


def _platform_replies() -> dict[str, httpx.Response]:
    return {PLATFORM_ASR_PATH: httpx.Response(200, json=PLATFORM_REPLY)}


# ── 工作区与真 app ──────────────────────────────────────────────────────


class _Scene:
    def __init__(self, workspace: Path, app: Any) -> None:
        self.workspace = workspace
        self.app = app

    def post(self, route: str, payload: dict[str, Any]) -> Any:
        with TestClient(self.app) as client:
            return client.post(route, json=payload)


@pytest.fixture
def scene(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Scene:
    """真工作区 ＋ **真 `create_app`**（路由由 `server/app.py` 自己挂）。"""
    monkeypatch.setenv(ENV_STARDUST_DATA_DIR, str(tmp_path / "hub"))
    monkeypatch.setenv(ENV_STARDUST_ASSET_CENTER_DIR, str(tmp_path / "asset-center"))
    monkeypatch.delenv(ENV_STARDUST_WORKSPACE_INSTANCE_ID, raising=False)
    monkeypatch.delenv(ENV_STARDUST_WORKSPACE_GENERATION, raising=False)

    workspace = tmp_path / "ws"
    (workspace / "media").mkdir(parents=True)
    _write_wav(workspace / AUDIO_REL_PATH)
    (workspace / "canvas.json").write_text(
        json.dumps(
            {"version": 1, "mode": "workflow", "nodes": [], "edges": []},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return _Scene(workspace, create_app(workspace / "canvas.json"))


def _set_provider(
    monkeypatch: pytest.MonkeyPatch, *, provider: str, host: str = PLATFORM_HOST
) -> None:
    monkeypatch.setenv(ENV_ASR_PROVIDER, provider)
    monkeypatch.setenv(ENV_ASR_CLOUD_BASE_URL, f"https://{host}")
    monkeypatch.setenv(ENV_ASR_CLOUD_API_KEY, PLATFORM_API_KEY)


def _assert_window_empty(
    *,
    platform_ledger: _HttpLedger,
    probes: tuple[_TrackProbe, ...],
) -> None:
    """窗口先证：装好探针、发请求**之前**，上游与各轨的计数都必须是 0。

    Why 单列一格：如果探针没装上（例如模块属性名改了），"0 次"与"没测"就分不出来；
    先证一次，后断才有意义。
    """
    assert platform_ledger.calls == []
    for probe in probes:
        assert probe.selections == [], f"{probe.class_name} 在发请求前就被选中了"


def _assert_no_side_track(
    *,
    local_probe: _TrackProbe,
) -> None:
    """0 次旁路：本地轨连构造都没发生。"""
    assert local_probe.selections == []


def _assert_platform_request(
    request: httpx.Request, *, language: str | None
) -> None:
    """平台请求的逐格判据（路径／Bearer／语言头／multipart 体）。"""
    assert request.method == "POST"
    assert request.url.host == PLATFORM_HOST
    assert request.url.path == PLATFORM_ASR_PATH
    assert request.headers["authorization"] == f"Bearer {PLATFORM_API_KEY}"
    # 平台没有 `token` 头（只带 Bearer）。
    assert "token" not in request.headers
    if language is None:
        assert "language" not in request.headers
    else:
        assert request.headers["language"] == language
    assert request.headers["content-type"].startswith(
        "multipart/form-data; boundary="
    )
    body = request.content
    assert b'name="model"' in body
    assert PLATFORM_ASR_MODEL.encode() in body
    assert b'name="response_format"' in body
    assert PLATFORM_ASR_RESPONSE_FORMAT.encode() in body
    assert b'name="file"; filename="tone.wav"' in body
    assert b"audio/wav" in body
    # 真 WAV 本体进了 multipart（不是空文件／占位字节）。
    assert WAV_MAGIC in body
    assert WAVE_MAGIC in body


def _assert_srt_written(scene: _Scene, relative_path: str) -> str:
    assert relative_path.startswith(f"{SUBTITLE_INTERMEDIATES_REL}/")
    srt = (scene.workspace / relative_path).read_text(encoding="utf-8")
    assert "平台转写原始文本。" in srt
    assert "第二句。" in srt
    return srt


# ── 真接线：create_app 自带 ASR 三条路由 ───────────────────────────────


def test_create_app自带ASR三条路由(scene: _Scene) -> None:
    """不手工 include：三条路由必须来自 `server/app.py` 的接线。"""
    paths = {
        getattr(route, "path", None) for route in _iter_registered_routes(scene.app.routes)
    }
    assert {ASR_ROUTE, ASR_MEDIAKIT_ROUTE, ASR_WHISPER_ROUTE} <= paths


# ── platform：三条调用点都真走平台 ──────────────────────────────────────


def test_F05平台轨_恰一次平台端点_零本地(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _HttpLedger(_platform_replies())
    platform_probe = _install_platform(monkeypatch, ledger=ledger)
    local_probe = _install_local(monkeypatch)
    _set_provider(monkeypatch, provider=TRACK_PLATFORM)

    # 窗口先证：装好之后、发请求之前，计数必须是 0。
    _assert_window_empty(
        platform_ledger=ledger,
        probes=(platform_probe, local_probe),
    )

    response = scene.post(
        ASR_ROUTE,
        {"audio_path": AUDIO_REL_PATH, "language": "zh", "total_duration": 3.5},
    )

    assert response.status_code == 201
    # 回体映射：text/segments 直接取回体的值；`provider` 与 `language` 平台不回 ⇒ 键整个不在。
    assert response.json() == {
        "ok": True,
        "text": "平台转写原始文本。第二句。",
        "segments": [
            {
                "start": 0.0,
                "end": 1.5,
                "segment_description": "平台转写原始文本。",
                "words": [],
            },
            {
                "start": 1.5,
                "end": 3.5,
                "segment_description": "第二句。",
                "words": [],
            },
        ],
    }
    # 后断：恰 1 次平台；本地 0 次。
    assert platform_probe.selections == ["PlatformAsrTranscriber"]
    assert len(ledger.calls) == 1
    _assert_platform_request(ledger.calls[0], language="zh")
    _assert_no_side_track(local_probe=local_probe)


def test_F14平台轨_恰一次平台端点_零本地(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _HttpLedger(_platform_replies())
    platform_probe = _install_platform(monkeypatch, ledger=ledger)
    local_probe = _install_local(monkeypatch)
    _set_provider(monkeypatch, provider=TRACK_PLATFORM)

    _assert_window_empty(
        platform_ledger=ledger,
        probes=(platform_probe, local_probe),
    )

    response = scene.post(
        ASR_MEDIAKIT_ROUTE,
        {
            "audio_path": AUDIO_REL_PATH,
            "language": "en",
            "filename": MEDIAKIT_FILENAME,
            "record_asset": False,
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["ok"] is True
    # `duration` 来自平台回体（F-14 口径）；SRT 真落盘。
    assert body["duration"] == 3.5
    assert body["path"].endswith(f"{MEDIAKIT_FILENAME}.srt")
    _assert_srt_written(scene, body["path"])
    assert platform_probe.selections == ["PlatformAsrTranscriber"]
    assert len(ledger.calls) == 1
    _assert_platform_request(ledger.calls[0], language="en")
    _assert_no_side_track(local_probe=local_probe)


def test_F15平台轨_恰一次平台端点_零本地(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _HttpLedger(_platform_replies())
    platform_probe = _install_platform(monkeypatch, ledger=ledger)
    local_probe = _install_local(monkeypatch)
    _set_provider(monkeypatch, provider=TRACK_PLATFORM)

    _assert_window_empty(
        platform_ledger=ledger,
        probes=(platform_probe, local_probe),
    )

    response = scene.post(
        ASR_WHISPER_ROUTE,
        {
            "audio_path": AUDIO_REL_PATH,
            "filename": WHISPER_FILENAME,
            "record_asset": False,
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["ok"] is True
    assert body["path"].endswith(f"{WHISPER_FILENAME}.srt")
    _assert_srt_written(scene, body["path"])
    assert platform_probe.selections == ["PlatformAsrTranscriber"]
    assert len(ledger.calls) == 1
    # F-15 的 DTO **没有 language** ⇒ 适配器收到空串 ⇒ 平台不传 language 头。
    _assert_platform_request(ledger.calls[0], language=None)
    _assert_no_side_track(local_probe=local_probe)


def test_旧值cloud按平台处理(
    scene: _Scene,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """`cloud` 是**兼容别名**：按平台处理，并打一条弃用日志。"""
    ledger = _HttpLedger(_platform_replies())
    platform_probe = _install_platform(monkeypatch, ledger=ledger)
    local_probe = _install_local(monkeypatch)
    _set_provider(monkeypatch, provider=TRACK_CLOUD)
    caplog.set_level(logging.WARNING)

    _assert_window_empty(
        platform_ledger=ledger,
        probes=(platform_probe, local_probe),
    )

    response = scene.post(ASR_ROUTE, {"audio_path": AUDIO_REL_PATH, "language": "zh"})

    assert response.status_code == 201
    assert response.json()["text"] == PLATFORM_REPLY["text"]
    assert platform_probe.selections == ["PlatformAsrTranscriber"]
    assert len(ledger.calls) == 1
    _assert_platform_request(ledger.calls[0], language="zh")
    assert local_probe.selections == []
    assert any(
        DEPRECATION_MARKER in record.getMessage() for record in caplog.records
    ), "旧值 cloud 必须留一条弃用日志（否则'按平台处理'这条语义不可观测）"


# ── 未知值：响亮失败，绝不静默回落 ─────────────────────────────────────


def test_未知轨名_F05响亮500_零上游零构造(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    platform_ledger = _HttpLedger(_platform_replies())
    platform_probe = _install_platform(monkeypatch, ledger=platform_ledger)
    local_probe = _install_local(monkeypatch)
    _set_provider(monkeypatch, provider=UNKNOWN_TRACK)

    _assert_window_empty(
        platform_ledger=platform_ledger,
        probes=(platform_probe, local_probe),
    )

    response = scene.post(ASR_ROUTE, {"audio_path": AUDIO_REL_PATH})

    assert response.status_code == 500
    body = response.json()
    assert body["code"] == ASR_UNAVAILABLE_CODE
    # 句子必须能照着做：点名变量、原值、可选的三条轨。
    for fragment in (
        ENV_ASR_PROVIDER,
        UNKNOWN_TRACK,
        TRACK_LOCAL,
        TRACK_PLATFORM,
    ):
        assert fragment in body["message"]
    # 零上游、零构造：没有静默回落到任何一条轨。
    assert platform_probe.selections == []
    assert local_probe.selections == []
    assert platform_ledger.calls == []


def test_未知轨名_F14按其inband形状报错_零上游(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F-14/F-15 的既有失败面是 in-band（HTTP 仍 201）——错误仍必须响亮且零上游。"""
    platform_ledger = _HttpLedger(_platform_replies())
    platform_probe = _install_platform(monkeypatch, ledger=platform_ledger)
    local_probe = _install_local(monkeypatch)
    _set_provider(monkeypatch, provider=UNKNOWN_TRACK)

    _assert_window_empty(
        platform_ledger=platform_ledger,
        probes=(platform_probe, local_probe),
    )

    response = scene.post(
        ASR_MEDIAKIT_ROUTE,
        {
            "audio_path": AUDIO_REL_PATH,
            "filename": MEDIAKIT_FILENAME,
            "record_asset": False,
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["ok"] is False
    assert body["error_code"] == BACKEND_ERROR_CODE
    assert UNKNOWN_TRACK in body["error"]
    assert platform_probe.selections == []
    assert local_probe.selections == []
    assert platform_ledger.calls == []
