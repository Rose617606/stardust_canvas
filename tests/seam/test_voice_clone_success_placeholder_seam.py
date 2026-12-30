r"""P-102 接缝：声音克隆成功但平台不回 `demo_audio` ⇒ 不留 0 字节占位件。

## 缺口（真机观察，E622 路由级）

`voice_clone_route`（`src/server/routers/voice_isolation.py` 的 `voice_clone_route`）
在调用适配器**之前**用 `generate_output_path` 抢名——`media_asset_record._find_unique_path`
的 `os.O_CREAT | os.O_EXCL` 会当场落一个 **0 字节占位件**。失败路径已有
`_discard_reserved_output`；但**成功路径**只有适配器真下载 demo 时才会把占位件写成
真内容。平台 `/v1/voice_clone` 的 `demo_audio` 是**可选键**
（`canvas/tts_cloud_platform.py` 的 `PlatformTtsSynthesizer.clone_voice` 调
`_download_or_url(body.get("demo_audio"), …)`：缺这键 ⇒ `None`）；此时占位件没有
任何人会写，留在 `output_files/media_edit/` 里（真机实见
`voice-clone-demo-hub_….mp3` 0 字节）。

## 本格钉什么（修复后应绿，修复前应红）

| # | 上游动作 | 路由真值 |
|---|---|---|
| 1 | 上传 200＋`base_resp.status_code=0`；声音克隆 200＋`base_resp.status_code=0` 且**无 `demo_audio`** | 201、回体只有 `voice_id`（`demo_audio`／`input_sensitive_type` 两键整个不出现） |
| 2 | 同上，但声音克隆回 **`demo_audio` URL**（同 origin，下载 200＋真字节） | 201、回体带 `demo_audio`（绝对落点）；文件**仍在且非 0 字节**（`_discard_reserved_output(only_if_empty=True)` 的保护——修复不许误删真产物） |

共同断言（格 1）：`output_files/media_edit/` 下**没有** `voice-clone-demo-*` 的
0 字节文件（失败信息报文件名＋字节数）。修复前格 1 红——占位件还在、字节数为 0。
格 2 是格 1 的反向保护：修复用 `only_if_empty=True`，非空的真 demo 不许被清。

## 栈形态（与 E622/E623 同形）

真 `create_app` ＋ `entry.install_web_serving` 第二跳；进程内 `TestClient`；
工作区与 SQLite 都是 `tmp_path` 下的真隔离根；平台边界只换 `httpx.MockTransport`
（假 key、假 base URL、零真网）。发请求前先证「平台 0 请求、适配器 0 构造」。

## 不证明

- 不证明平台真网行为（套餐/限流/真字节）；
- 不证明 `demo_audio` 存在时的下载落盘（既有 E622/E623 已钉）；
- 不证明其它失败路径的占位件清理（E623 已钉）。

## 隔离

产物只落 pytest `tmp_path`；不碰云端。
"""

from __future__ import annotations

import asyncio
import io
import json
import struct
import wave
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

import httpx
import pytest
from fastapi.testclient import TestClient

import canvas.tts_cloud_platform as platform_module
from canvas.media_asset_record import MEDIA_EDIT_OUTPUT_SUBDIR
from canvas.cloud_http_common import ENV_TTS_CLOUD_API_KEY, ENV_TTS_CLOUD_BASE_URL
from canvas.tts_cloud_platform import (
    PLATFORM_FILES_UPLOAD_PATH,
    PLATFORM_GET_VOICE_PATH,
    PLATFORM_VOICE_CLONE_PATH,
)
from canvas.tts_synthesizer import (
    ENV_TTS_PROVIDER,
    TRACK_CLOUD,
)
from canvas.voice_sample_registry import (
    record_voice_sample,
    voice_sample_registry_path,
)
from server.app import create_app
from server.entry import install_web_serving
from server.routers.voice_isolation import (
    VOICE_CLONE_DEMO_BASENAME,
    VOICE_CLONE_ROUTE,
    VOICES_ROUTE,
)

# ── 线上名字与测试常量（不许魔法串）────────────────────────────────────

PLATFORM_HOST: Final = "platform.voice-clone-placeholder.invalid"
FAKE_API_KEY: Final = "sk-voice-clone-placeholder-fake-key"
PLATFORM_UPLOAD_FILE_ID: Final = 9101

SAMPLE_REL: Final = "samples/sample.wav"

# 前端 `voiceAudioUrl` 对工作区相对路径的落点（`/files/{path}`，见 `web/src/api/mediaUrl.ts`）。
FILES_ROUTE_PREFIX: Final = "/files/"

# 上游自带样本：用来钉“边车不许覆盖上游”。
UPSTREAM_SAMPLE_URL: Final = "https://upstream.example/voice-sample.mp3"

# 格 2：平台回真 demo URL（同 origin ⇒ P-97 口径下带凭据那一档），适配器下载落盘。
DEMO_PATH: Final = "/demo/clone-demo.mp3"
DEMO_URL: Final = f"https://{PLATFORM_HOST}{DEMO_PATH}"
DEMO_BYTES: Final = b"MP3-CLONE-DEMO-REAL-BYTES-0123456789"

WAV_SAMPLE_RATE_HZ: Final = 8000
WAV_SAMPLE_COUNT: Final = 800  # 0.1 秒静音：短，但 RIFF/WAVE 头真

ENV_STARDUST_DATA_DIR: Final = "STARDUST_DATA_DIR"
ENV_STARDUST_ASSET_CENTER_DIR: Final = "STARDUST_ASSET_CENTER_DIR"
ENV_STARDUST_WORKSPACE_INSTANCE_ID: Final = "STARDUST_WORKSPACE_INSTANCE_ID"
ENV_STARDUST_WORKSPACE_GENERATION: Final = "STARDUST_WORKSPACE_GENERATION"

HttpHandler = httpx.Response | Callable[[httpx.Request], httpx.Response]
RouteKey = tuple[str, str, str]  # (method, host, path)


# ── 真 WAV（wave 模块现造，含 RIFF/WAVE 头）─────────────────────────────


def _wav_bytes() -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(WAV_SAMPLE_RATE_HZ)
        handle.writeframes(
            struct.pack(f"<{WAV_SAMPLE_COUNT}h", *([0] * WAV_SAMPLE_COUNT))
        )
    raw = buffer.getvalue()
    assert raw[:4] == b"RIFF" and raw[8:12] == b"WAVE"
    return raw


def _write_wav(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_wav_bytes())


# ── 假平台：按 (method, host, path) 回体，每一跳都写进调用记录 ─────────────


class _HttpLedger:
    """假上游。按 `(method, host, path)` 路由；未配置的键回 404（同时记下这次请求）。"""

    def __init__(self, routes: Mapping[RouteKey, HttpHandler]) -> None:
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
    def paths(self) -> list[str]:
        return [request.url.path for request in self.calls]


def _upload_ok(request: httpx.Request) -> httpx.Response:
    del request
    return httpx.Response(
        200,
        json={
            "base_resp": {"status_code": 0, "status_msg": "success"},
            "file": {"file_id": PLATFORM_UPLOAD_FILE_ID},
        },
    )


CLONE_SUCCESS_WITHOUT_DEMO_AUDIO: Final = httpx.Response(
    200,
    json={"base_resp": {"status_code": 0, "status_msg": "success"}},
)


def _clone_ok_with_demo_audio(request: httpx.Request) -> httpx.Response:
    del request
    return httpx.Response(
        200,
        json={
            "base_resp": {"status_code": 0, "status_msg": "success"},
            "demo_audio": DEMO_URL,
        },
    )


def _demo_download(request: httpx.Request) -> httpx.Response:
    del request
    return httpx.Response(200, content=DEMO_BYTES)


# ── 平台适配器：注入 MockTransport，并记录"谁被构造"────────────────────


@dataclass
class _PlatformProbe:
    instances: list[Any] = field(default_factory=list)


def _install_platform(
    monkeypatch: pytest.MonkeyPatch, ledger: _HttpLedger
) -> _PlatformProbe:
    """把 `PlatformTtsSynthesizer` 换成"注入 MockTransport 的真适配器"。

    `resolve_tts_synthesizer()` 是懒导入，构造时读到的就是这里替身。
    """
    original = platform_module.PlatformTtsSynthesizer
    probe = _PlatformProbe()

    def factory(*args: Any, **kwargs: Any) -> Any:
        kwargs.setdefault(
            "http", httpx.AsyncClient(transport=httpx.MockTransport(ledger))
        )
        instance = original(*args, **kwargs)
        probe.instances.append(instance)
        return instance

    monkeypatch.setattr(platform_module, "PlatformTtsSynthesizer", factory)
    return probe


# ── 真工作区 ＋ entry 的 app 装配 ──────────────────────────────────────


class _Scene:
    def __init__(self, workspace: Path, app: Any) -> None:
        self.workspace = workspace
        self.app = app

    def client(self) -> TestClient:
        return TestClient(self.app)

    def clone(self, client: TestClient, payload: Mapping[str, Any]) -> Any:
        return client.post(VOICE_CLONE_ROUTE, json=dict(payload))


@pytest.fixture(autouse=True)
def hermetic_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """清掉开发机上的残留配置；测试只吃自己给的那份输入（同 E622 口径）。"""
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
    """真工作区（真 `.stardust/index.sqlite`）＋ entry.main 的 app 装配前两跳。"""
    workspace = tmp_path / "ws"
    (workspace / "samples").mkdir(parents=True)
    (workspace / "canvas.json").write_text(
        json.dumps(
            {"version": 1, "mode": "workflow", "nodes": [], "edges": []},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    app = create_app(workspace / "canvas.json")
    install_web_serving(app)  # `entry._run_locked` 在 uvicorn.run 之前的第二跳
    return _Scene(workspace, app)


def _set_platform_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_TTS_PROVIDER, TRACK_CLOUD)
    monkeypatch.setenv(ENV_TTS_CLOUD_BASE_URL, f"https://{PLATFORM_HOST}")
    monkeypatch.setenv(ENV_TTS_CLOUD_API_KEY, FAKE_API_KEY)


def _assert_zero_window(ledger: _HttpLedger, probe: _PlatformProbe) -> None:
    """窗口先证：装好替身、发请求之前，平台 0 请求、适配器 0 构造。"""
    assert ledger.calls == []
    assert probe.instances == []


def _placeholders(scene: _Scene) -> list[tuple[str, int]]:
    """`voice-clone-demo-*` 的（文件名，字节数）——0 字节的即"没人写过的占位件"。"""
    output_dir = scene.workspace / MEDIA_EDIT_OUTPUT_SUBDIR
    if not output_dir.exists():
        return []
    return sorted(
        (path.name, path.stat().st_size)
        for path in output_dir.glob(f"{VOICE_CLONE_DEMO_BASENAME}-*")
    )


# ── 1. 声音克隆成功但无 demo_audio：201、回体只有 voice_id、无 0 字节占位件 ──


def test_声音克隆成功无demo_audio_201_不留0字节占位件(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """平台不回 `demo_audio` 时，`generate_output_path` 抢名落的 0 字节件必须被清掉。

    修复前（P-102）：路由成功支不问 `demo_audio` 是否为 None ⇒ 占位件留在
    `output_files/media_edit/voice-clone-demo-hub_….mp3`，0 字节、无人写。
    """
    ledger = _HttpLedger(
        {
            ("POST", PLATFORM_HOST, PLATFORM_FILES_UPLOAD_PATH): _upload_ok,
            (
                "POST",
                PLATFORM_HOST,
                PLATFORM_VOICE_CLONE_PATH,
            ): CLONE_SUCCESS_WITHOUT_DEMO_AUDIO,
        }
    )
    probe = _install_platform(monkeypatch, ledger)
    _set_platform_env(monkeypatch)
    _write_wav(scene.workspace / SAMPLE_REL)

    _assert_zero_window(ledger, probe)

    with scene.client() as client:
        response = scene.clone(client, {"audio_path": SAMPLE_REL})

    assert response.status_code == 201, response.text
    body = response.json()
    # 回体键序固定：无 demo_audio ⇒ 该键整个不出现（不是 null）。
    assert list(body) == ["voice_id"], (
        f"无 demo_audio 时回体应只有 voice_id（两个可选键整个不出现），实际键={list(body)!r}"
    )
    assert body["voice_id"].startswith("hub_"), body
    assert "demo_audio" not in body

    # 平台请求序列：上传一发 → 声音克隆一发（零重试）。
    assert ledger.paths == [PLATFORM_FILES_UPLOAD_PATH, PLATFORM_VOICE_CLONE_PATH], (
        f"平台请求序列不对：{ledger.paths!r}"
    )
    assert len(probe.instances) == 1

    placeholders = _placeholders(scene)
    zero_byte = [entry for entry in placeholders if entry[1] == 0]
    assert zero_byte == [], (
        "声音克隆成功但平台未回 demo_audio 时留下了 0 字节占位件——"
        "`generate_output_path` 抢名落下的文件没有任何人会写。"
        f"（文件名, 字节数）={zero_byte!r}；全部 voice-clone-demo-*={placeholders!r}"
    )
    assert placeholders == [], (
        "无 demo_audio 的克隆成功支不应留下任何 voice-clone-demo-* 文件（含非空）："
        f"{placeholders!r}"
    )


# ── 2. 声音克隆成功带真 demo：占位件被写成真内容，修复不许误删 ──────────────


def test_声音克隆成功带demo_audio_201_真产物仍在且非0字节(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """格 1 的反向保护：`_discard_reserved_output(only_if_empty=True)` 不许误删真产物。

    平台回 `demo_audio` URL（同 origin）；适配器 `_download_or_url` 把真字节写到
    `demo_output_path`（就是 `generate_output_path` 抢名占的那个文件）。成功后：

    - 路由 201，回体带 `demo_audio`（P-36 起折成**工作区相对路径**，前端 `/files/` 口径）；
    - 该文件仍在、字节数非 0、内容等于假上游给的真字节；
    - `voice-clone-demo-*` 恰一个且非空（没有残留第二个 0 字节件）。
    """
    ledger = _HttpLedger(
        {
            ("POST", PLATFORM_HOST, PLATFORM_FILES_UPLOAD_PATH): _upload_ok,
            (
                "POST",
                PLATFORM_HOST,
                PLATFORM_VOICE_CLONE_PATH,
            ): _clone_ok_with_demo_audio,
            ("GET", PLATFORM_HOST, DEMO_PATH): _demo_download,
        }
    )
    probe = _install_platform(monkeypatch, ledger)
    _set_platform_env(monkeypatch)
    _write_wav(scene.workspace / SAMPLE_REL)

    _assert_zero_window(ledger, probe)

    with scene.client() as client:
        response = scene.clone(client, {"audio_path": SAMPLE_REL})

    assert response.status_code == 201, response.text
    body = response.json()
    assert list(body) == ["voice_id", "demo_audio"], (
        f"有 demo_audio 时回体应是 voice_id＋demo_audio，实际键={list(body)!r}"
    )
    assert body["voice_id"].startswith("hub_")

    # P-36 起 `_relativize_if_local` 把落盘绝对路径折成工作区相对路径
    #（前端 `voiceAudioUrl` 只认相对路径／http(s) URL）。
    demo_audio = body["demo_audio"]
    assert not Path(demo_audio).is_absolute(), f"回体 demo_audio 必须是工作区相对路径：{demo_audio!r}"
    landed = scene.workspace / demo_audio
    assert landed.is_file(), (
        f"回体 demo_audio 指向的文件不存在（真产物被误删或没落盘）：{demo_audio!r}"
    )
    assert landed.stat().st_size > 0, (
        f"回归修复误删了真 demo 产物（0 字节）：{demo_audio!r}"
    )
    assert landed.read_bytes() == DEMO_BYTES, (
        "落盘的 demo 字节与上游下载内容不一致——本格的正控没走通。"
    )
    assert landed.parent == scene.workspace / MEDIA_EDIT_OUTPUT_SUBDIR, (
        f"demo 落点不在 media_edit 目录：{landed.parent!r}"
    )
    assert landed.name.startswith(f"{VOICE_CLONE_DEMO_BASENAME}-"), landed.name

    # 平台请求序列：上传 → 声音克隆 → demo 下载；各一发。
    assert ledger.paths == [
        PLATFORM_FILES_UPLOAD_PATH,
        PLATFORM_VOICE_CLONE_PATH,
        DEMO_PATH,
    ], f"平台请求序列不对：{ledger.paths!r}"
    assert len(probe.instances) == 1

    # 恰一个非空占位文件（它已被写成真 demo），没有 0 字节残留。
    placeholders = _placeholders(scene)
    assert placeholders == [(landed.name, len(DEMO_BYTES))], (
        "voice-clone-demo-* 应恰有一个非空真产物，实际："
        f"{placeholders!r}"
    )


# ── P-36：demo 边车 → voices 合并 → /files 字节全等 ─────────────────────


def _clone_with_demo_and_capture(holder: dict[str, str]) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        holder["voice_id"] = payload["voice_id"]
        return httpx.Response(
            200,
            json={
                "base_resp": {"status_code": 0, "status_msg": "success"},
                "demo_audio": DEMO_URL,
            },
        )

    return handler


def _clone_without_demo_and_capture(holder: dict[str, str]) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        holder["voice_id"] = payload["voice_id"]
        return httpx.Response(
            200,
            json={"base_resp": {"status_code": 0, "status_msg": "success"}},
        )

    return handler


def _voices_reply(
    voice_id: str, *, sample_audio: str | None = None
) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        del request
        row: dict[str, Any] = {
            "voice_id": voice_id,
            "description": "clone",
            "created_time": 1,
        }
        if sample_audio is not None:
            row["sample_audio"] = sample_audio
        return httpx.Response(
            200,
            json={
                "base_resp": {"status_code": 0, "status_msg": "success"},
                "voice_cloning": [row],
            },
        )

    return handler


def test_声音克隆带demo_audio_边车登记_voices合并_files字节全等(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-36 主格：demo 落盘 → 边车记下相对路径 → voices 合并 sample_audio → /files 原字节。"""
    holder = {"voice_id": ""}
    ledger = _HttpLedger(
        {
            ("POST", PLATFORM_HOST, PLATFORM_FILES_UPLOAD_PATH): _upload_ok,
            ("POST", PLATFORM_HOST, PLATFORM_VOICE_CLONE_PATH): _clone_with_demo_and_capture(holder),
            ("GET", PLATFORM_HOST, DEMO_PATH): _demo_download,
            ("POST", PLATFORM_HOST, PLATFORM_GET_VOICE_PATH): lambda request: _voices_reply(
                holder["voice_id"]
            )(request),
        }
    )
    probe = _install_platform(monkeypatch, ledger)
    _set_platform_env(monkeypatch)
    _write_wav(scene.workspace / SAMPLE_REL)
    _assert_zero_window(ledger, probe)

    with scene.client() as client:
        clone = scene.clone(client, {"audio_path": SAMPLE_REL})
        assert clone.status_code == 201, clone.text
        clone_body = clone.json()
        assert list(clone_body) == ["voice_id", "demo_audio"], clone_body
        voice_id = clone_body["voice_id"]
        demo_rel = clone_body["demo_audio"]
        assert not Path(demo_rel).is_absolute(), f"回体 demo_audio 必须是工作区相对路径：{demo_rel!r}"
        assert demo_rel.startswith(f"{MEDIA_EDIT_OUTPUT_SUBDIR}/"), demo_rel

        registry_path = voice_sample_registry_path(scene.workspace)
        assert json.loads(registry_path.read_text(encoding="utf-8")) == {
            voice_id: demo_rel
        }

        voices = client.get(VOICES_ROUTE)
        assert voices.status_code == 200, voices.text
        rows = voices.json()
        row = next(item for item in rows if item.get("voice_id") == voice_id)
        assert row["sample_audio"] == demo_rel

        served = client.get(f"{FILES_ROUTE_PREFIX}{row['sample_audio']}")
        assert served.status_code == 200, served.text
        assert served.content == DEMO_BYTES, "试听 URL 回的不是 demo 原字节"

    assert ledger.paths == [
        PLATFORM_FILES_UPLOAD_PATH,
        PLATFORM_VOICE_CLONE_PATH,
        DEMO_PATH,
        PLATFORM_GET_VOICE_PATH,
    ], f"平台请求序列不对：{ledger.paths!r}"


def test_声音克隆无demo_audio_边车登记上传素材_voices合并_无0字节残留(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-36 回退格：没有 demo ⇒ 边车记下本次上传素材，voices 合并 sample_audio。

    无 demo 的克隆，其试听样本就是**本次上传的音频素材**
    （`POST /api/upload` 已落工作区的那份）——零额外 T2A，不补 `demo_text`。
    """
    holder = {"voice_id": ""}
    ledger = _HttpLedger(
        {
            ("POST", PLATFORM_HOST, PLATFORM_FILES_UPLOAD_PATH): _upload_ok,
            ("POST", PLATFORM_HOST, PLATFORM_VOICE_CLONE_PATH): _clone_without_demo_and_capture(holder),
            ("POST", PLATFORM_HOST, PLATFORM_GET_VOICE_PATH): lambda request: _voices_reply(
                holder["voice_id"]
            )(request),
        }
    )
    probe = _install_platform(monkeypatch, ledger)
    _set_platform_env(monkeypatch)
    _write_wav(scene.workspace / SAMPLE_REL)
    _assert_zero_window(ledger, probe)

    with scene.client() as client:
        clone = scene.clone(client, {"audio_path": SAMPLE_REL})
        assert clone.status_code == 201, clone.text
        voice_id = clone.json()["voice_id"]

        registry_path = voice_sample_registry_path(scene.workspace)
        assert registry_path.is_file(), (
            "无 demo_audio 时也必须写边车（登记本次上传素材作为试听样本）"
        )
        registered = json.loads(registry_path.read_text(encoding="utf-8"))
        assert registered == {voice_id: SAMPLE_REL}, (
            "边车登记的应是本次上传素材的工作区相对路径 "
            f"{SAMPLE_REL!r}，实际={registered!r}"
        )

        voices = client.get(VOICES_ROUTE)
        assert voices.status_code == 200, voices.text
        row = next(item for item in voices.json() if item.get("voice_id") == voice_id)
        assert row["sample_audio"] == SAMPLE_REL, (
            f"无 demo 的克隆行应以上传素材为 sample_audio：{row!r}"
        )

    placeholders = _placeholders(scene)
    assert placeholders == [], f"无 demo_audio 不许留 voice-clone-demo-*：{placeholders!r}"


def test_voices_上游自带sample_audio_优先_不被边车覆盖(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """上游已经给了样本 ⇒ 边车同 voice_id 的值不许覆盖它。"""
    upstream_voice_id = "system_upstream"
    asyncio.run(
        record_voice_sample(
            scene.workspace, upstream_voice_id, "output_files/media_edit/sidecar.mp3"
        )
    )
    ledger = _HttpLedger(
        {
            ("POST", PLATFORM_HOST, PLATFORM_GET_VOICE_PATH): lambda request: _voices_reply(
                upstream_voice_id, sample_audio=UPSTREAM_SAMPLE_URL
            )(request),
        }
    )
    _install_platform(monkeypatch, ledger)
    _set_platform_env(monkeypatch)

    with scene.client() as client:
        voices = client.get(VOICES_ROUTE)

    assert voices.status_code == 200, voices.text
    row = next(item for item in voices.json() if item.get("voice_id") == upstream_voice_id)
    assert row["sample_audio"] == UPSTREAM_SAMPLE_URL


def test_边车坏JSON_voices仍200_不炸(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry_path = voice_sample_registry_path(scene.workspace)
    registry_path.parent.mkdir(parents=True, exist_ok=True)
    registry_path.write_text("{not-json", encoding="utf-8")
    ledger = _HttpLedger(
        {
            ("POST", PLATFORM_HOST, PLATFORM_GET_VOICE_PATH): lambda request: _voices_reply(
                "hub_bad_sidecar"
            )(request),
        }
    )
    _install_platform(monkeypatch, ledger)
    _set_platform_env(monkeypatch)

    with scene.client() as client:
        voices = client.get(VOICES_ROUTE)

    assert voices.status_code == 200, voices.text
    row = next(item for item in voices.json() if item.get("voice_id") == "hub_bad_sidecar")
    assert "sample_audio" not in row
