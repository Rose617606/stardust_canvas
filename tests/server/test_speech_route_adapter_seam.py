r"""语音同步口的链路用例：G-31 的 **M1 `speech` 路由 → M3 真适配器 →（出网那一跳）**。

## 覆盖范围

本文件覆盖「路由 → 真适配器 → 出网」这一跳：路由收下的参数逐个字段出现在
适配器发出的请求里（含缺省值与键序），适配器拿到的上游回体成为路由的回体
（状态码、体与落盘字节）。

## 测法

**真路由**（`create_app()` ＋ `TestClient` 打真 HTTP）→ **真选轨口**
（`server.routers.generation.resolve_tts_synthesizer`／
`voice_isolation._resolve_tts_or_response`）→ **真适配器**
（`PlatformTtsSynthesizer` / `LocalTtsSynthesizer`，**不 monkeypatch 适配器**）→
**只在最外层出网口截住**：把
`httpx.AsyncHTTPTransport.handle_async_request`（适配器自建客户端之下、真 socket
之前最后一跳；代理 `mounts` 与直连两条路都从这里过）转接到
`httpx.MockTransport` ⇒ **一个真 socket 都不开**。

| # | 用例 | 选轨入口 | 覆盖的适配器那一跳 |
|---|---|---|---|
| 1 | 云轨 同步口 | 体里的 `backend: minimax_tts` | `synthesize`（t2a 一发）＋ 字幕下载一跳 |
| 2 | 本地轨 同步口 | 体里的 `backend: local` | `synthesize`（含真 ffmpeg 转码那一跳） |
| 3 | 音色库（云轨） | env `TTS_PROVIDER`（三条音色口**没有轨键**） | `list_voices` 的分页请求 |
| 4 | 云端 worker 轨（G-02 第三轨） | 体里的 `backend: cloud_worker`；以及 env `TTS_PROVIDER=cloud_worker` ＋ `backend: auto` | `synthesize` 的提交（multipart）/轮询/下载三跳 ＋ job `failed` 映射 |

`CloudWorkerTtsSynthesizer` 与其它适配器一样自建 `httpx.AsyncClient`（G-02 4-B
第三轨），因此同一截获点也拦得住它的出网请求。worker 进程一侧的 multipart
接收由进程 seam 用例覆盖；本文件覆盖的是「路由把请求交给真适配器、适配器按
worker 契约发提交/轮询/下载三跳」。

每一条各断言两件事：

1. **穿透**：路由收下的**每一格**都出现在适配器实际发出的请求里——字段逐个对齐
   （连键序一起钉）；缺省值那一格在云轨那条里单独再发一次（第二发请求）。
2. **回程**：适配器把上游回体变成路由的回体（状态码 ＋ 体全等 ＋ 落盘字节）。

## 判据

把「路由 → 适配器」这一跳改坏一处（改字段名／改缺省值／换错轨／改选轨入口），
对应用例必须红。

## 疆界

- 出网域名一律 `.invalid`（RFC 2606 保留、**永远解析不出来**）：万一截获失效，
  最坏也只是本机 DNS 查一次空，不会有任何字节离开本机。
- 本地轨链路里有**真 ffmpeg**（适配器 `_publish` 的 wav→mp3 转码，`vendor/ffmpeg`
  随包件、本机子进程）——那不是网络，照常执行。
- 云轨那条的落盘字节是假的 ⇒ `probe_duration` 探不出时长，回体 `duration`
  走"用云给的 `extra_info.audio_length`"那一支（平台适配器的真行为）。
- **不在本文件覆盖范围**：音色三条里的 `clone_voice`／`design_voice` 两跳与
  语音**提交口**（`/api/generate/speech/submit`）的后台任务那一条，本文件没有
  用例；这三格目前没有「路由 → 真适配器」的覆盖。
"""

from __future__ import annotations

import io
import json
import logging
import struct
import wave
from collections.abc import Callable
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from canvas.cloud_http_common import ENV_TTS_CLOUD_API_KEY, ENV_TTS_CLOUD_BASE_URL
from canvas.media_asset_record import MEDIA_EDIT_OUTPUT_SUBDIR
from canvas.tts_cloud_worker import (
    CLOUD_WORKER_JOBS_PATH,
    CLOUD_WORKER_TTS_INPUT_FILENAME,
    CLOUD_WORKER_TTS_INPUT_MIME,
    CLOUD_WORKER_TTS_KIND,
    ENV_CLOUD_WORKER_TOKEN,
    ENV_CLOUD_WORKER_URL,
)
from canvas.tts_local import (
    DEFAULT_TTS_LOCAL_BASE_URL,
    ENV_TTS_LOCAL_BASE_URL,
    LOCAL_TTS_PATH,
)
from canvas.tts_synthesizer import (
    DEFAULT_SPEECH_MODEL,
    DEFAULT_VOICE_ID,
    ENV_TTS_PROVIDER,
    TtsUpstreamError,
)
from canvas.tts_cloud_platform import PLATFORM_GET_VOICE_PATH, PLATFORM_T2A_PATH
from server.app import create_app
from server.routers.generation import (
    SPEECH_INVALID_CODE,
    SPEECH_TRACK_UNSUPPORTED_CODE,
    SPEECH_UNAVAILABLE_CODE,
    SPEECH_UPSTREAM_AUTH_CODE,
    SPEECH_UPSTREAM_AUTH_MESSAGE,
    SPEECH_UPSTREAM_REJECTED_CODE,
    SPEECH_UPSTREAM_UNAVAILABLE_MESSAGE,
)

SPEECH_SYNC_URL = "/api/generate/speech"
VOICES_URL = "/api/speech/voices"

# ── 出网这一侧（`.invalid` ＝ 保留 TLD，保证解析不出来）──────────────────

CLOUD_BASE_URL = "https://tts-cloud.seam.invalid"
CLOUD_API_KEY = "k-g31-witness"
CLOUD_SUBTITLE_URL = "https://cdn.seam.invalid/witness_subtitle.json"

CLOUD_AUDIO_BYTES = b"G31-WITNESS-AUDIO-BYTES"
CLOUD_SUBTITLE_BYTES = b'{"witness": "g31"}'
CLOUD_DURATION_MS = 1500
CLOUD_DURATION_SECONDS = CLOUD_DURATION_MS / 1000
CLOUD_TTS_SUCCESS_STATUS = 2

# ── 落点（工作区内的相对路径）——子目录取共享常量，文件名用本文件常量 ──────

CLOUD_AUDIO_RELATIVE_PATH = f"{MEDIA_EDIT_OUTPUT_SUBDIR}/seam-cloud.mp3"
CLOUD_SUBTITLE_RELATIVE_PATH = f"{MEDIA_EDIT_OUTPUT_SUBDIR}/seam-cloud_subtitle.json"
CLOUD_DEFAULTS_RELATIVE_PATH = f"{MEDIA_EDIT_OUTPUT_SUBDIR}/seam-cloud-defaults.mp3"
LOCAL_AUDIO_RELATIVE_PATH = f"{MEDIA_EDIT_OUTPUT_SUBDIR}/seam-local.mp3"

# ── 路由那一侧的两发（显式一发 ＋ 缺省一发）─────────────────────────────

CLOUD_EXPLICIT_PROMPT = "路由穿透用文本（云轨）"
CLOUD_EXPLICIT_BODY: dict[str, Any] = {
    "backend": "minimax_tts",
    "prompt": CLOUD_EXPLICIT_PROMPT,
    "filename": "seam-cloud",
    "model_id": "speech-2.8-turbo",
    "params": {
        "voice_id": "voice-g31-cloud",
        "speed": "1.25",
        "emotion": "happy",
        "vol": "2",
        "pitch": "0.5",
        "language_boost": "zh",
        "pronunciation_dict": '{"你好": "ni hao"}',
        "voice_modify": '{"pitch": 2}',
    },
}

#: 云合成口请求体（`src/canvas/tts_cloud_platform.py` 的 `build_platform_tts_body`）
#: 的键序契约：多一格/少一格/键序变都在断言里红。
CLOUD_EXPLICIT_WIRE_BODY: dict[str, Any] = {
    "model": "speech-2.8-turbo",
    "text": CLOUD_EXPLICIT_PROMPT,
    "stream": False,
    "output_format": "hex",
    "voice_setting": {
        "voice_id": "voice-g31-cloud",
        "speed": 1.25,
        "vol": 2.0,
        "pitch": 0.5,
        "emotion": "happy",
    },
    "audio_setting": {
        "format": "mp3",
        "sample_rate": 32000,
        "bitrate": 128000,
        "channel": 1,
    },
    "language_boost": "zh",
    "subtitle_enable": True,
    "pronunciation_dict": {"你好": "ni hao"},
    "voice_modify": {"pitch": 2},
}

CLOUD_DEFAULTS_PROMPT = "缺省值那一发"
CLOUD_DEFAULTS_BODY: dict[str, Any] = {
    "backend": "minimax_tts",
    "prompt": CLOUD_DEFAULTS_PROMPT,
    "filename": "seam-cloud-defaults",
}

#: 路由的缺省值（`src/server/routers/generation.py` 的 `_build_tts_request`）必须完整出现在请求体里。
CLOUD_DEFAULTS_WIRE_BODY: dict[str, Any] = {
    "model": "speech-2.8-hd",
    "text": CLOUD_DEFAULTS_PROMPT,
    "stream": False,
    "output_format": "hex",
    "voice_setting": {
        "voice_id": "Friendly_Person",
        "speed": 1.0,
        "vol": 1.0,
        "pitch": 0,
    },
    "audio_setting": {
        "format": "mp3",
        "sample_rate": 32000,
        "bitrate": 128000,
        "channel": 1,
    },
    "language_boost": "auto",
    "subtitle_enable": True,
}

# ── 音色库那一发（env 选轨 ⇒ 云轨）─────────────────────────────────────

CLOUD_VOICES: list[dict[str, Any]] = [
    {"voice_id": "voice-g31-a", "name": "证人音色 A"},
    {"voice_id": "voice-g31-b", "name": "证人音色 B"},
]

LOCAL_PROMPT_TEXT = "路由穿透用文本（本地轨）"
LOCAL_VOICE_ID = "Microsoft Huihui Desktop"
LOCAL_EXPLICIT_BODY: dict[str, Any] = {
    "backend": "local",
    "prompt": LOCAL_PROMPT_TEXT,
    "filename": "seam-local",
    "params": {"voice_id": LOCAL_VOICE_ID, "speed": "1.25"},
}

# ── 本地 worker 那一侧 ──────────────────────────────────────────────────

WORKER_DURATION_SECONDS = 1.25
WAV_SAMPLE_RATE = 8000
WAV_SAMPLE_COUNT = 800  # 0.1s 静音：短，但够 ffmpeg 真转出一个 mp3
MP3_MAGIC = b"ID3"  # 随包 ffmpeg 的 mp3 产物头（ID3 帧头）


def _wav_bytes() -> bytes:
    """worker 写出的 WAV 字节（本机语音引擎只出 WAV，见 `LOCAL_TTS_WAV_SUFFIX`）。"""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(WAV_SAMPLE_RATE)
        handle.writeframes(
            struct.pack(f"<{WAV_SAMPLE_COUNT}h", *([0] * WAV_SAMPLE_COUNT))
        )
    return buffer.getvalue()


class OutboundWitness:
    """最外层出网口的截获器——**本文件唯一被换掉的东西**。

    它记下每一发 `httpx.Request`（方法／URL／头／体都在上面），并按用例装的
    `reply` 回话；没预设过的路 ⇒ 直接抛（响亮，不假装）。
    """

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.reply: Callable[[httpx.Request], httpx.Response] | None = None

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert self.reply is not None, "用例没装答复器"
        return self.reply(request)

    def json_body(self, index: int) -> dict[str, Any]:
        return json.loads(self.requests[index].content.decode("utf-8"))


@pytest.fixture
def outbound(monkeypatch: pytest.MonkeyPatch) -> OutboundWitness:
    """把出网最后一跳转接到 `MockTransport`：**只有它**被换，上面全是真件。"""
    witness = OutboundWitness()
    transport = httpx.MockTransport(witness.handle)

    async def intercepted(
        self: httpx.AsyncHTTPTransport, request: httpx.Request
    ) -> httpx.Response:
        # Why 打在传输类而不是适配器的 `_client()`：适配器是路由**自己 new** 的
        # （选轨口 `canvas/tts_synthesizer.py` 的 `resolve_tts_synthesizer`——它自己
        # 按轨名 new 出两个适配器），注入点不存在；
        # 而"真 socket 之前那一跳"是路由→适配器这条链共同经过的最外层——
        # 直连与代理 mounts 两条路都在这里汇合。
        return await transport.handle_async_request(request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", intercepted)
    return witness


@pytest.fixture(autouse=True)
def hermetic_tts_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """七个 env 清干净：用例只测**自己给的那份输入**，不受开发机残留配置影响。

    云轨的线形状是平台（`/v1/*` ＋ Bearer）。G-02 第三轨的
    `CLOUD_WORKER_URL/TOKEN` 也一并清：否则开发机上真实的 worker 地址会让
    「未配置」与「零出网」两格无声失真。
    """
    for name in (
        ENV_TTS_PROVIDER,
        ENV_TTS_LOCAL_BASE_URL,
        ENV_TTS_CLOUD_BASE_URL,
        ENV_TTS_CLOUD_API_KEY,
        ENV_CLOUD_WORKER_URL,
        ENV_CLOUD_WORKER_TOKEN,
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    app = create_app(tmp_path / "speech-seam-canvas.json")
    with TestClient(app) as test_client:
        yield test_client


def _workspace(client: TestClient) -> Path:
    return Path(client.app.state.canvas_service.workspace_dir)  # type: ignore[attr-defined]


def _cloud_reply(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if url == f"{CLOUD_BASE_URL}{PLATFORM_T2A_PATH}":
        return httpx.Response(
            200,
            json={
                "base_resp": {"status_code": 0, "status_msg": "success"},
                "data": {
                    "status": CLOUD_TTS_SUCCESS_STATUS,
                    "audio": CLOUD_AUDIO_BYTES.hex(),
                    "subtitle_file": CLOUD_SUBTITLE_URL,
                },
                "extra_info": {"audio_length": CLOUD_DURATION_MS},
            },
        )
    if url == CLOUD_SUBTITLE_URL:
        return httpx.Response(200, content=CLOUD_SUBTITLE_BYTES)
    raise AssertionError(f"没预设过的出网：{request.method} {url}")


def _cloud_voices_reply(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if url == f"{CLOUD_BASE_URL}{PLATFORM_GET_VOICE_PATH}":
        return httpx.Response(
            200,
            json={
                "base_resp": {"status_code": 0, "status_msg": "success"},
                "system_voice": CLOUD_VOICES[:1],
                "voice_cloning": CLOUD_VOICES[1:],
                "voice_generation": [],
            },
        )
    raise AssertionError(f"没预设过的出网：{request.method} {url}")


def _local_worker_reply(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content.decode("utf-8"))
    Path(body["output_path"]).write_bytes(_wav_bytes())
    return httpx.Response(
        200,
        json={
            "ok": True,
            "path": body["output_path"],
            "duration": WORKER_DURATION_SECONDS,
            "engine": "witness",
        },
    )


# ── 云轨：路由 → PlatformTtsSynthesizer →（出网）───────────────────────


def test_云轨_同步口_逐字段穿透到出网请求与回程(
    client: TestClient, outbound: OutboundWitness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_TTS_CLOUD_BASE_URL, CLOUD_BASE_URL)
    monkeypatch.setenv(ENV_TTS_CLOUD_API_KEY, CLOUD_API_KEY)
    outbound.reply = _cloud_reply

    response = client.post(SPEECH_SYNC_URL, json=CLOUD_EXPLICIT_BODY)

    # ① 穿透：两发出网（t2a ＋ 字幕下载），每一发都按字段对齐
    assert [str(item.url) for item in outbound.requests] == [
        f"{CLOUD_BASE_URL}{PLATFORM_T2A_PATH}",
        CLOUD_SUBTITLE_URL,
    ]
    assert [item.method for item in outbound.requests] == ["POST", "GET"]
    tts_request = outbound.requests[0]
    assert tts_request.headers["Authorization"] == f"Bearer {CLOUD_API_KEY}"
    assert "token" not in tts_request.headers
    assert tts_request.headers["Content-Type"] == "application/json"
    wire = outbound.json_body(0)
    assert list(wire) == list(CLOUD_EXPLICIT_WIRE_BODY)
    assert wire == CLOUD_EXPLICIT_WIRE_BODY

    # ② 回程：状态码 ＋ 体全等 ＋ 盘上字节（音频与字幕都真落了）
    assert response.status_code == 201
    body = response.json()
    assert list(body) == ["ok", "path", "duration", "subtitle_path", "backend_used"]
    assert body == {
        "ok": True,
        "path": CLOUD_AUDIO_RELATIVE_PATH,
        "duration": CLOUD_DURATION_SECONDS,
        "subtitle_path": CLOUD_SUBTITLE_RELATIVE_PATH,
        "backend_used": "minimax_tts",
    }
    workspace = _workspace(client)
    assert (workspace / body["path"]).read_bytes() == CLOUD_AUDIO_BYTES
    assert (workspace / body["subtitle_path"]).read_bytes() == CLOUD_SUBTITLE_BYTES

    # ③ 缺省值那一发：路由不传的四格也必须完整出现在请求体里（改一个缺省值 ⇒ 这里红）
    before = len(outbound.requests)
    defaults_response = client.post(SPEECH_SYNC_URL, json=CLOUD_DEFAULTS_BODY)

    assert defaults_response.status_code == 201
    defaults_wire = outbound.json_body(before)
    assert list(defaults_wire) == list(CLOUD_DEFAULTS_WIRE_BODY)
    assert defaults_wire == CLOUD_DEFAULTS_WIRE_BODY
    assert defaults_response.json()["path"] == CLOUD_DEFAULTS_RELATIVE_PATH


# ── 本地轨：路由 → LocalTtsSynthesizer →（出网）────────────────────────


def test_本地轨_同步口_逐字段穿透到出网请求与回程(
    client: TestClient, outbound: OutboundWitness
) -> None:
    outbound.reply = _local_worker_reply

    response = client.post(SPEECH_SYNC_URL, json=LOCAL_EXPLICIT_BODY)

    # ① 穿透：一发到本机 worker 口（缺省地址），字段逐个对齐
    assert len(outbound.requests) == 1
    worker_request = outbound.requests[0]
    assert worker_request.method == "POST"
    assert str(worker_request.url) == f"{DEFAULT_TTS_LOCAL_BASE_URL}{LOCAL_TTS_PATH}"
    wire = outbound.json_body(0)
    assert list(wire) == ["text", "voice_id", "speed", "output_path"]
    assert wire["text"] == LOCAL_PROMPT_TEXT
    assert wire["voice_id"] == LOCAL_VOICE_ID
    assert wire["speed"] == 1.25
    assert Path(wire["output_path"]).is_absolute()
    assert Path(wire["output_path"]).name == "speech.wav"

    # ② 回程：worker 的 WAV 经**真 ffmpeg** 转码落到路由算的那个 .mp3 上，
    #    路由回的正是适配器那三格（本地轨不产字幕 ⇒ 没有 subtitle_path 键）
    assert response.status_code == 201
    body = response.json()
    assert list(body) == ["ok", "path", "duration", "backend_used"]
    assert body == {
        "ok": True,
        "path": LOCAL_AUDIO_RELATIVE_PATH,
        "duration": WORKER_DURATION_SECONDS,
        "backend_used": "local",
    }
    landed_bytes = (_workspace(client) / body["path"]).read_bytes()
    assert landed_bytes != _wav_bytes()  # 不是直接拷贝的 WAV ⇒ 转码那一跳真跑了
    assert landed_bytes[: len(MP3_MAGIC)] == MP3_MAGIC


# ── 音色库：env 选轨 → PlatformTtsSynthesizer.list_voices →（出网）─────


def test_音色库_云轨_env选轨_逐字段穿透到出网请求与回程(
    client: TestClient, outbound: OutboundWitness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """音色三条 DTO **无轨键** ⇒ 选轨走 env `TTS_PROVIDER`。

    这一条把「env → 真选轨口 → 真适配器 → 出网」串起来——与语音两条
    （体里的 `backend`）是两个不同的选轨入口。
    """
    monkeypatch.setenv(ENV_TTS_PROVIDER, "cloud")
    monkeypatch.setenv(ENV_TTS_CLOUD_BASE_URL, CLOUD_BASE_URL)
    monkeypatch.setenv(ENV_TTS_CLOUD_API_KEY, CLOUD_API_KEY)
    outbound.reply = _cloud_voices_reply

    response = client.get(VOICES_URL)

    # ① 穿透：平台 get_voice 一发（JSON 体 ＋ Bearer）
    assert len(outbound.requests) == 1
    voices_request = outbound.requests[0]
    assert voices_request.method == "POST"
    assert str(voices_request.url) == f"{CLOUD_BASE_URL}{PLATFORM_GET_VOICE_PATH}"
    assert outbound.json_body(0) == {"voice_type": "all"}
    assert voices_request.headers["Authorization"] == f"Bearer {CLOUD_API_KEY}"
    assert "token" not in voices_request.headers

    # ② 回程：上游裸条目 ⇒ 路由的**裸数组**回体（体全等，没有包装壳）
    assert response.status_code == 200
    assert response.json() == CLOUD_VOICES


# ── P-57：上游错误 → 路由状态码/码/retryable（真路由 → 真适配器）─────────


def test_本地worker回400_路由回400不是500(
    client: TestClient, outbound: OutboundWitness
) -> None:
    """本地 4xx ＝ 调用方请求有问题 ⇒ 400 `SPEECH_INVALID`（不是一律 500）。"""

    def reply(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"detail": "voice not installed: X"})

    outbound.reply = reply
    response = client.post(SPEECH_SYNC_URL, json=LOCAL_EXPLICIT_BODY)

    assert response.status_code == 400
    body = response.json()
    assert list(body) == ["code", "message", "retryable", "upstream_status"]
    assert body == {
        "code": SPEECH_INVALID_CODE,
        "message": "voice not installed: X",
        "retryable": False,
        "upstream_status": 400,
    }


def test_云端401_路由回502固定鉴权句(
    client: TestClient, outbound: OutboundWitness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """云 401/403 **不回 401/403**：502 `SPEECH_UPSTREAM_AUTH` ＋ 固定句（不带上游返回的文本）。"""
    monkeypatch.setenv(ENV_TTS_CLOUD_BASE_URL, CLOUD_BASE_URL)
    monkeypatch.setenv(ENV_TTS_CLOUD_API_KEY, CLOUD_API_KEY)

    def reply(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={
                "base_resp": {
                    "status_code": 1004,
                    "status_msg": "invalid api key sk-secret-123",
                }
            },
        )

    outbound.reply = reply
    response = client.post(SPEECH_SYNC_URL, json=CLOUD_EXPLICIT_BODY)

    assert response.status_code == 502
    body = response.json()
    assert list(body) == [
        "code",
        "message",
        "retryable",
        "upstream_status",
        "upstream_code",
    ]
    assert body == {
        "code": SPEECH_UPSTREAM_AUTH_CODE,
        "message": SPEECH_UPSTREAM_AUTH_MESSAGE,
        "retryable": False,
        "upstream_status": 401,
        "upstream_code": "1004",
    }
    assert "sk-secret" not in response.text
    assert "invalid api key" not in response.text


def test_云端200_base_resp_2061_路由回502拒绝(
    client: TestClient, outbound: OutboundWitness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`base_resp.status_code` 漏读会把这条**当成功**（然后报缺 audio_url）→ 这里钉住。"""
    monkeypatch.setenv(ENV_TTS_CLOUD_BASE_URL, CLOUD_BASE_URL)
    monkeypatch.setenv(ENV_TTS_CLOUD_API_KEY, CLOUD_API_KEY)

    def reply(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"base_resp": {"status_code": 2061, "status_msg": "sensitive content"}},
        )

    outbound.reply = reply
    response = client.post(SPEECH_SYNC_URL, json=CLOUD_EXPLICIT_BODY)

    assert response.status_code == 502
    body = response.json()
    assert list(body) == [
        "code",
        "message",
        "retryable",
        "upstream_status",
        "upstream_code",
    ]
    assert body == {
        "code": SPEECH_UPSTREAM_REJECTED_CODE,
        "message": "sensitive content",
        "retryable": False,
        "upstream_status": 200,
        "upstream_code": "2061",
    }


@pytest.mark.parametrize("upstream_status", [429, 500, 503])
def test_429与5xx_回503可重试(
    client: TestClient, outbound: OutboundWitness, upstream_status: int
) -> None:
    def reply(request: httpx.Request) -> httpx.Response:
        return httpx.Response(upstream_status, json={"detail": "busy"})

    outbound.reply = reply
    response = client.post(SPEECH_SYNC_URL, json=LOCAL_EXPLICIT_BODY)

    assert response.status_code == 503
    body = response.json()
    assert body["code"] == SPEECH_UNAVAILABLE_CODE
    assert body["retryable"] is False
    assert body["upstream_status"] == upstream_status


def _raise_read_timeout(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("read timeout", request=request)


def _raise_connect_error(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("connection refused", request=request)


@pytest.mark.parametrize(
    ("reply", "expected_retryable"),
    [
        (_raise_connect_error, False),
        (_raise_read_timeout, False),
    ],
    ids=["连接失败-可重试", "读超时-不可重试"],
)
def test_传输层失败_503与极性(
    client: TestClient,
    outbound: OutboundWitness,
    reply: Callable[[httpx.Request], httpx.Response],
    expected_retryable: bool,
) -> None:
    outbound.reply = reply
    response = client.post(SPEECH_SYNC_URL, json=LOCAL_EXPLICIT_BODY)

    assert response.status_code == 503
    body = response.json()
    assert body["code"] == SPEECH_UNAVAILABLE_CODE
    assert body["retryable"] is expected_retryable
    # 传输层没有上游 HTTP 状态：缺省不写 null。
    assert "upstream_status" not in body


def test_上游错误脱敏_回体与日志都不含密钥(
    client: TestClient,
    outbound: OutboundWitness,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """tripwire：回体与 caplog 两处都不许出现 `sk-secret` / `Authorization`。"""
    monkeypatch.setenv(ENV_TTS_CLOUD_BASE_URL, CLOUD_BASE_URL)
    monkeypatch.setenv(ENV_TTS_CLOUD_API_KEY, CLOUD_API_KEY)
    caplog.set_level(logging.ERROR)

    def reply(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            500,
            json={
                "base": {
                    "code": 1013,
                    "message": "Authorization: Bearer sk-secret-123 token=abc",
                }
            },
        )

    outbound.reply = reply
    response = client.post(SPEECH_SYNC_URL, json=CLOUD_EXPLICIT_BODY)

    assert response.status_code == 503
    assert "sk-secret" not in response.text
    assert "Authorization" not in response.text
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "sk-secret" not in logged
    assert "Authorization" not in logged


def test_上游错误脱敏_非JSON体也不回显原始文本(
    client: TestClient, outbound: OutboundWitness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """反向脱敏：非 2xx 且体**不是 JSON**（上游体里塞了凭据）⇒ 只能走固定句。

    判据：`_json_body_or_empty` 拿不到白名单键 ⇒ `upstream_message=None` ⇒ 路由用
    固定句；回体里不许出现 `sk-secret`/`Authorization`。
    """
    monkeypatch.setenv(ENV_TTS_CLOUD_BASE_URL, CLOUD_BASE_URL)
    monkeypatch.setenv(ENV_TTS_CLOUD_API_KEY, CLOUD_API_KEY)

    def reply(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            500,
            text="Authorization: Bearer sk-secret-123 — upstream exploded",
        )

    outbound.reply = reply
    response = client.post(SPEECH_SYNC_URL, json=CLOUD_EXPLICIT_BODY)

    assert response.status_code == 503
    body = response.json()
    assert body["code"] == SPEECH_UNAVAILABLE_CODE
    assert body["retryable"] is False
    assert body["message"] == SPEECH_UPSTREAM_UNAVAILABLE_MESSAGE
    assert body["upstream_status"] == 500
    assert "sk-secret" not in response.text
    assert "Authorization" not in response.text


def _cloud_auth_reply(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        401,
        json={"base_resp": {"status_code": 1004, "status_msg": "invalid api key"}},
    )


def _assert_auth_response(response: Any) -> None:
    assert response.status_code == 502
    body = response.json()
    assert body["code"] == SPEECH_UPSTREAM_AUTH_CODE
    assert body["message"] == SPEECH_UPSTREAM_AUTH_MESSAGE
    assert body["retryable"] is False
    assert body["upstream_status"] == 401
    assert "invalid api key" not in response.text


def test_五路由一致_音色库云401(
    client: TestClient, outbound: OutboundWitness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_TTS_PROVIDER, "cloud")
    monkeypatch.setenv(ENV_TTS_CLOUD_BASE_URL, CLOUD_BASE_URL)
    monkeypatch.setenv(ENV_TTS_CLOUD_API_KEY, CLOUD_API_KEY)
    outbound.reply = _cloud_auth_reply

    _assert_auth_response(client.get(VOICES_URL))


def test_五路由一致_克隆节点云401(
    client: TestClient, outbound: OutboundWitness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_TTS_PROVIDER, "cloud")
    monkeypatch.setenv(ENV_TTS_CLOUD_BASE_URL, CLOUD_BASE_URL)
    monkeypatch.setenv(ENV_TTS_CLOUD_API_KEY, CLOUD_API_KEY)
    outbound.reply = _cloud_auth_reply
    sample = _workspace(client) / "seam-clone.wav"
    sample.write_bytes(b"\x00" * 16)

    _assert_auth_response(
        client.post(
            "/api/speech/voice_clone",
            json={"audio_path": sample.name},
        )
    )


def test_五路由一致_设计云401(
    client: TestClient, outbound: OutboundWitness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_TTS_PROVIDER, "cloud")
    monkeypatch.setenv(ENV_TTS_CLOUD_BASE_URL, CLOUD_BASE_URL)
    monkeypatch.setenv(ENV_TTS_CLOUD_API_KEY, CLOUD_API_KEY)
    outbound.reply = _cloud_auth_reply

    _assert_auth_response(
        client.post(
            "/api/speech/voice_design",
            json={"prompt": "低沉男声", "preview_text": "你好"},
        )
    )


def test_五路由一致_提交口预检上游失败(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """提交口在回 `task_id` **之前**的上游失败也走同一个映射口（不折 500）。"""

    class _UpstreamFailingSynthesizer:
        async_capable = True

        async def ensure_ready(self) -> None:
            raise TtsUpstreamError(
                "cloud auth failed",
                status_code=401,
                upstream_status=401,
                upstream_code="1004",
                retryable=False,
                stage="cloud_response",
                upstream_message="invalid api key",
            )

    monkeypatch.setattr(
        "server.routers.generation.resolve_tts_synthesizer",
        lambda track: _UpstreamFailingSynthesizer(),
    )
    _assert_auth_response(
        client.post(
            "/api/generate/speech/submit",
            json={"backend": "local", "prompt": "你好", "filename": "seam-submit"},
        )
    )


# ── P-36a：云轨缺省 ＝ 平台适配器（真路由 → 真选轨 → 真适配器）──────────


def test_音色库_平台路径_真路由真适配器(
    client: TestClient, outbound: OutboundWitness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """云轨＝平台：`POST /v1/get_voice` ＋ Bearer（无 `token`）。"""
    monkeypatch.setenv(ENV_TTS_PROVIDER, "cloud")
    monkeypatch.setenv(ENV_TTS_CLOUD_BASE_URL, CLOUD_BASE_URL)
    monkeypatch.setenv(ENV_TTS_CLOUD_API_KEY, CLOUD_API_KEY)

    def reply(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert str(request.url) == f"{CLOUD_BASE_URL}{PLATFORM_GET_VOICE_PATH}"
        assert request.headers["authorization"] == f"Bearer {CLOUD_API_KEY}"
        assert "token" not in request.headers
        assert outbound.json_body(len(outbound.requests) - 1) == {"voice_type": "all"}
        return httpx.Response(
            200,
            json={
                "system_voice": [{"voice_id": "platform-sys"}],
                "voice_cloning": [{"voice_id": "platform-clone"}],
                "voice_generation": [],
                "base_resp": {"status_code": 0, "status_msg": "success"},
            },
        )

    outbound.reply = reply
    response = client.get(VOICES_URL)

    assert response.status_code == 200
    assert response.json() == [
        {"voice_id": "platform-sys"},
        {"voice_id": "platform-clone"},
    ]


# ── G-02 第三轨：路由 → CloudWorkerTtsSynthesizer →（出网）───────────────
#
# worker 契约是三跳：提交 multipart → 轮询状态 → 下载结果。本段只钉
# **路由 → 真适配器 → 出网那一跳**；适配器与 worker 子进程的跨进程边界由
# `tests/seam/test_g02_cloud_worker_process_seam.py` 覆盖。

CLOUD_WORKER_BASE_URL = "https://g02-worker.seam.invalid"
CLOUD_WORKER_TOKEN = "g02-worker-seam-token"
CLOUD_WORKER_JOB_ID = "job-g02-seam-0001"
CLOUD_WORKER_RESULT_BYTES = b"G02-WORKER-RESULT-BYTES"

CLOUD_WORKER_PROMPT = "路由穿透用文本（云端 worker 轨）"
CLOUD_WORKER_DEFAULTS_PROMPT = "缺省值那一发（云端 worker 轨）"

CLOUD_WORKER_AUDIO_RELATIVE_PATH = f"{MEDIA_EDIT_OUTPUT_SUBDIR}/seam-cloud-worker.mp3"
CLOUD_WORKER_DEFAULTS_RELATIVE_PATH = (
    f"{MEDIA_EDIT_OUTPUT_SUBDIR}/seam-cloud-worker-defaults.mp3"
)

CLOUD_WORKER_EXPLICIT_BODY: dict[str, Any] = {
    "backend": "cloud_worker",
    "prompt": CLOUD_WORKER_PROMPT,
    "filename": "seam-cloud-worker",
    "model_id": "speech-2.8-turbo",
    "params": {
        "voice_id": "voice-g02-seam",
        "speed": "1.25",
        "emotion": "happy",
        "vol": "2",
        "pitch": "0.5",
        "language_boost": "zh",
        "pronunciation_dict": '{"你好": "ni hao"}',
        "voice_modify": '{"pitch": 2}',
    },
}

#: `build_cloud_worker_tts_params` 的键序（`model → speed → language_boost → …`），
#: 值是路由 DTO 解析后的那份；**多一格/少一格/键序变**都在这里红。
CLOUD_WORKER_EXPLICIT_PARAMS: dict[str, Any] = {
    "model": "speech-2.8-turbo",
    "speed": 1.25,
    "language_boost": "zh",
    "voice_id": "voice-g02-seam",
    "emotion": "happy",
    "vol": 2.0,
    "pitch": 0.5,
    "pronunciation_dict": {"你好": "ni hao"},
    "voice_modify": {"pitch": 2},
}

CLOUD_WORKER_DEFAULTS_BODY: dict[str, Any] = {
    "backend": "auto",
    "prompt": CLOUD_WORKER_DEFAULTS_PROMPT,
    "filename": "seam-cloud-worker-defaults",
}

#: 缺省云音色 `Friendly_Person` 按「没指定」办（**不发给 worker**）。
CLOUD_WORKER_DEFAULTS_PARAMS: dict[str, Any] = {
    "model": DEFAULT_SPEECH_MODEL,
    "speed": 1.0,
    "language_boost": "auto",
}


@dataclass(frozen=True)
class MultipartPart:
    """multipart 体里的一段（`name` 与 `payload` 是判据，其余两格只在有关卡时用）。"""

    name: str
    filename: str | None
    content_type: str | None
    payload: bytes


def _multipart_parts(request: httpx.Request) -> list[MultipartPart]:
    """把 `request.content` 拆成**有序**字段（标准库 email 解析，不手写 split）。

    Why 用 `email`：boundary 是随机串，手写 split 会在 payload 恰好含 boundary
    形状时误切；`BytesParser` 是标准库的 multipart 解析器，顺序也保留。
    """
    header = request.headers["content-type"]
    assert header.startswith("multipart/form-data;"), header
    message = BytesParser(policy=policy.default).parsebytes(
        b"Content-Type: "
        + header.encode("ascii")
        + b"\r\nMIME-Version: 1.0\r\n\r\n"
        + request.content
    )
    parts: list[MultipartPart] = []
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        assert isinstance(name, str) and name, "multipart 段缺 name"
        payload = part.get_payload(decode=True)
        assert isinstance(payload, bytes), "multipart 段拿不到原始字节"
        # 用 `raw_items()` 取**线上原格式**的 Content-Type：`part.get(...)` 会按
        # email 策略重排成 `charset="utf-8"`（多一对引号），那不是产品发出去的东西。
        raw_headers = {key.lower(): value for key, value in part.raw_items()}
        parts.append(
            MultipartPart(
                name=name,
                filename=part.get_param("filename", header="content-disposition"),
                content_type=raw_headers.get("content-type"),
                payload=payload,
            )
        )
    return parts


def _cloud_worker_params(request: httpx.Request) -> dict[str, Any]:
    """提交那一发的 `params` 字段（JSON 对象文本）→ dict（保留键序）。"""
    parts = {part.name: part for part in _multipart_parts(request)}
    return json.loads(parts["params"].payload.decode("utf-8"))


def _cloud_worker_reply(request: httpx.Request) -> httpx.Response:
    """假 worker 的三跳：提交 202 → 状态 succeeded → 结果字节。"""
    jobs_url = f"{CLOUD_WORKER_BASE_URL}{CLOUD_WORKER_JOBS_PATH}"
    status_url = f"{jobs_url}/{CLOUD_WORKER_JOB_ID}"
    result_url = f"{status_url}/result"
    if request.method == "POST" and str(request.url) == jobs_url:
        return httpx.Response(
            202, json={"job_id": CLOUD_WORKER_JOB_ID, "status": "queued"}
        )
    if request.method == "GET" and str(request.url) == status_url:
        return httpx.Response(
            200,
            json={
                "job_id": CLOUD_WORKER_JOB_ID,
                "status": "succeeded",
                "progress": 1.0,
            },
        )
    if request.method == "GET" and str(request.url) == result_url:
        return httpx.Response(
            200,
            content=CLOUD_WORKER_RESULT_BYTES,
            headers={"content-type": "application/octet-stream"},
        )
    raise AssertionError(f"没预设过的出网：{request.method} {request.url}")


def test_云端worker轨_同步口_逐字段穿透到worker三跳与回程(
    client: TestClient, outbound: OutboundWitness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """体里的 `backend: cloud_worker` ⇒ 真适配器按 worker 契约发三跳；回程五键。"""
    monkeypatch.setenv(ENV_CLOUD_WORKER_URL, CLOUD_WORKER_BASE_URL)
    monkeypatch.setenv(ENV_CLOUD_WORKER_TOKEN, CLOUD_WORKER_TOKEN)
    outbound.reply = _cloud_worker_reply

    response = client.post(SPEECH_SYNC_URL, json=CLOUD_WORKER_EXPLICIT_BODY)

    # ① 三跳：方法/顺序/URL 全等（提交 → 轮询 → 下载）
    jobs_url = f"{CLOUD_WORKER_BASE_URL}{CLOUD_WORKER_JOBS_PATH}"
    status_url = f"{jobs_url}/{CLOUD_WORKER_JOB_ID}"
    assert [(item.method, str(item.url)) for item in outbound.requests] == [
        ("POST", jobs_url),
        ("GET", status_url),
        ("GET", f"{status_url}/result"),
    ]

    # ② 提交那一发：凭据头 ＋ multipart 字段逐个对齐（含 params 键序）
    submit = outbound.requests[0]
    assert submit.headers["authorization"] == f"Bearer {CLOUD_WORKER_TOKEN}"
    # worker 的 `/v1/*` 只认 Bearer；`token` 是云轨的头，不该出现在这条轨上。
    assert "token" not in submit.headers
    # 契约有意不发幂等键。
    assert "idempotency-key" not in submit.headers
    parts = _multipart_parts(submit)
    # httpx 的编码次序是 data 字段在前、files 在后；三格必须**只**有这三格。
    assert [part.name for part in parts] == ["kind", "params", "file"]
    by_name = {part.name: part for part in parts}
    assert by_name["kind"].payload == CLOUD_WORKER_TTS_KIND.encode("ascii")
    assert by_name["params"].content_type is None
    assert by_name["file"].filename == CLOUD_WORKER_TTS_INPUT_FILENAME
    assert by_name["file"].content_type == CLOUD_WORKER_TTS_INPUT_MIME
    assert by_name["file"].payload == CLOUD_WORKER_PROMPT.encode("utf-8")
    params = _cloud_worker_params(submit)
    assert list(params) == list(CLOUD_WORKER_EXPLICIT_PARAMS)
    assert params == CLOUD_WORKER_EXPLICIT_PARAMS

    # ③ 回程：五键（`backend_used` 位于四键之后）＋ 落盘字节全等
    assert response.status_code == 201
    body = response.json()
    assert list(body) == ["ok", "path", "duration", "backend_used"]
    assert body == {
        "ok": True,
        "path": CLOUD_WORKER_AUDIO_RELATIVE_PATH,
        "duration": 0.0,
        "backend_used": "cloud_worker",
    }
    workspace = _workspace(client)
    assert (workspace / body["path"]).read_bytes() == CLOUD_WORKER_RESULT_BYTES


def test_云端worker轨_auto选轨_缺省音色不发且键序照契约(
    client: TestClient, outbound: OutboundWitness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`backend: auto` ＋ env `TTS_PROVIDER=cloud_worker` ⇒ 同一条轨（第二个选轨入口）。

    这一格同时钉「缺省云音色 `Friendly_Person` 不发给 worker」——GPU 机的开源
    TTS 没有这把云侧名字的嗓音，发过去只会响亮失败。
    """
    monkeypatch.setenv(ENV_TTS_PROVIDER, "cloud_worker")
    monkeypatch.setenv(ENV_CLOUD_WORKER_URL, CLOUD_WORKER_BASE_URL)
    monkeypatch.setenv(ENV_CLOUD_WORKER_TOKEN, CLOUD_WORKER_TOKEN)
    outbound.reply = _cloud_worker_reply

    response = client.post(SPEECH_SYNC_URL, json=CLOUD_WORKER_DEFAULTS_BODY)

    assert response.status_code == 201
    body = response.json()
    assert body["backend_used"] == "cloud_worker"
    assert body["path"] == CLOUD_WORKER_DEFAULTS_RELATIVE_PATH
    params = _cloud_worker_params(outbound.requests[0])
    assert list(params) == list(CLOUD_WORKER_DEFAULTS_PARAMS)
    assert params == CLOUD_WORKER_DEFAULTS_PARAMS
    assert DEFAULT_VOICE_ID not in params


def test_云端worker轨_job失败_路由回502拒绝且不落字节(
    client: TestClient, outbound: OutboundWitness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """worker 状态口回 `failed` ＋ `error` ⇒ 502 `SPEECH_UPSTREAM_REJECTED`。

    适配器把 worker 的 `error` 脱敏后带进 `upstream_message`；路由按 P-57 四格
    映射成 502（`upstream_status=200`、`retryable=false`），且**不落任何音频字节**。
    """
    monkeypatch.setenv(ENV_CLOUD_WORKER_URL, CLOUD_WORKER_BASE_URL)
    monkeypatch.setenv(ENV_CLOUD_WORKER_TOKEN, CLOUD_WORKER_TOKEN)

    jobs_url = f"{CLOUD_WORKER_BASE_URL}{CLOUD_WORKER_JOBS_PATH}"
    status_url = f"{jobs_url}/{CLOUD_WORKER_JOB_ID}"

    def reply(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and str(request.url) == jobs_url:
            return httpx.Response(
                202, json={"job_id": CLOUD_WORKER_JOB_ID, "status": "queued"}
            )
        if request.method == "GET" and str(request.url) == status_url:
            return httpx.Response(
                200,
                json={
                    "job_id": CLOUD_WORKER_JOB_ID,
                    "status": "failed",
                    "error": "model boom",
                },
            )
        raise AssertionError(f"没预设过的出网：{request.method} {request.url}")

    outbound.reply = reply
    response = client.post(SPEECH_SYNC_URL, json=CLOUD_WORKER_EXPLICIT_BODY)

    assert [str(item.url) for item in outbound.requests] == [jobs_url, status_url]
    assert response.status_code == 502
    body = response.json()
    assert list(body) == ["code", "message", "retryable", "upstream_status"]
    assert body == {
        "code": SPEECH_UPSTREAM_REJECTED_CODE,
        "message": "model boom",
        "retryable": False,
        "upstream_status": 200,
    }
    landed = _workspace(client) / CLOUD_WORKER_AUDIO_RELATIVE_PATH
    assert not landed.exists() or landed.stat().st_size == 0, (
        "job 失败仍落了音频字节"
    )


def test_云端worker轨_音色库_501响亮不支持且零出网(
    client: TestClient, outbound: OutboundWitness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """worker 契约没有音色库端点 ⇒ 501 `SPEECH_TRACK_UNSUPPORTED` ＋ 下一步句子。"""
    monkeypatch.setenv(ENV_TTS_PROVIDER, "cloud_worker")
    monkeypatch.setenv(ENV_CLOUD_WORKER_URL, CLOUD_WORKER_BASE_URL)
    monkeypatch.setenv(ENV_CLOUD_WORKER_TOKEN, CLOUD_WORKER_TOKEN)

    response = client.get(VOICES_URL)

    assert response.status_code == 501
    body = response.json()
    assert list(body) == ["code", "message", "retryable"]
    assert body["code"] == SPEECH_TRACK_UNSUPPORTED_CODE
    assert body["retryable"] is False
    # 句子必须带下一步（切到 cloud/local），否则调用方只能猜。
    assert "cloud" in body["message"]
    assert "local" in body["message"]
    assert outbound.requests == []


@pytest.mark.parametrize(
    ("base_url", "token", "expected_env_name"),
    [
        (None, None, ENV_CLOUD_WORKER_URL),
        (CLOUD_WORKER_BASE_URL, None, ENV_CLOUD_WORKER_TOKEN),
    ],
    ids=["两者都缺", "只缺token"],
)
def test_云端worker轨_未配置_路由回500且零出网(
    client: TestClient,
    outbound: OutboundWitness,
    monkeypatch: pytest.MonkeyPatch,
    base_url: str | None,
    token: str | None,
    expected_env_name: str,
) -> None:
    """URL/TOKEN 缺一 ⇒ 500 `SPEECH_UNAVAILABLE` ＋ 点名缺哪个 env；一个字节不出网。

    Why 不许回落到本地/云轨：`cloud_worker` 是"打 GPU 机"的显式选择，静默回落会让
    用户以为在用远端 worker、实际在打本机引擎——选轨口要杀的就是这类静默。
    """
    if base_url is not None:
        monkeypatch.setenv(ENV_CLOUD_WORKER_URL, base_url)
    if token is not None:
        monkeypatch.setenv(ENV_CLOUD_WORKER_TOKEN, token)

    response = client.post(SPEECH_SYNC_URL, json=CLOUD_WORKER_EXPLICIT_BODY)

    assert response.status_code == 500
    body = response.json()
    assert list(body) == ["code", "message", "retryable"]
    assert body["code"] == SPEECH_UNAVAILABLE_CODE
    assert body["retryable"] is False
    assert expected_env_name in body["message"]
    assert outbound.requests == []
