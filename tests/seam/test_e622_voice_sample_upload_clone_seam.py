r"""P-36b/c 真接缝：前端录制的 WAV → 真 `POST /api/upload` 落工作区根 → 真
`POST /api/speech/voice_clone` 按相对路径读盘 → 平台边界收到**同一份字节**。

## 为什么需要这一件（缺口）

前端写岗的真机证据用的是 stub（回 `audio/...`）；真后端上传链是
`src/server/routers/upload_import.py` 的 `upload` → `src/canvas/upload_commit.py`
的 `store_uploaded_file`。不传 `folder` 时落点是**工作区根**：
`relative_path = os.path.relpath(dest, workspace_dir)`。而 `voice_clone` 路由
（`src/server/routers/voice_isolation.py` 的 `voice_clone_route`）把 DTO 里的
`audio_path` 经 `resolve_input_path` 解析成绝对路径后交给平台适配器
（`src/canvas/tts_cloud_platform.py` 的 `PlatformTtsSynthesizer._upload_audio`），
再由 `src/canvas/tts_cloud.py` 的 `read_voice_clone_audio` 读盘、拼 multipart。
这条「上传落盘 → 按相对路径回读 → 平台收到同样字节」的链由这一件端到端作证。

## 栈形态（明写，别猜）

`tests/integration/conftest.py` 的 `server_factory` 起**真 uvicorn 子进程**，
而这一件要按 `tests/seam/test_tts_provider_route_selection.py` 的做法注入
`httpx.MockTransport`（进程内 monkeypatch 模块类）。子进程收不到进程内的替身，
若改指向本机假服务器就不再是「只替平台 HTTP 的 MockTransport」。
⇒ 用**进程内 `TestClient`**，app 装配取 `server.entry.main` 的第一、二跳：
`create_app(...)` ＋ `install_web_serving(...)`（`entry._run_locked` 在
`uvicorn.run` 之前做的正是这两件）。不起 uvicorn、不开真端口、零真网。

工作区与 SQLite 都是 `tmp_path` 下的真隔离根（`<tmp>/ws/.stardust/index.sqlite`）。

## 外部边界

只替**平台 HTTP**：`TTS_PROVIDER=cloud`、假 key、
假 base URL；`PlatformTtsSynthesizer` 用注入 `MockTransport` 的工厂替换。
本地上传链、vault 入册、真盘读写全部真跑。

## 四个场景

1. 真 WAV 经 multipart 上传 → 201、`relative` 是工作区根的文件名（无 `audio/`）、
   盘上字节全等、vault 入册有 `id`（回体不许出现 `enrollError`）。
2. 用该 `relative` 调 `voice_clone` → 平台先收 `/v1/files/upload`（multipart 的
   `purpose=voice_clone`、文件字节与上传字节**全等**），再收 `/v1/voice_clone`；
   路由 201、回体是成功形状。
3. `audio_path` 指向不存在的文件 → 400 响亮失败、平台 0 请求、不许假 201。
4. 上传 `.webm`（上传链**没有**类型白名单，真行为）→ 声音克隆时扩展名白名单在
   适配器域内闸拒绝 → 400 响亮失败、平台 0 请求。

每个「请求计数」断言都带一个**发请求前的 0 窗口**：先证 ledger 为空，再发。
"""

from __future__ import annotations

import io
import json
import struct
import time
import wave
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from email.parser import BytesParser
from email.policy import HTTP
from pathlib import Path
from typing import Any, Final

import httpx
import pytest
from fastapi.testclient import TestClient

import canvas.tts_cloud_platform as platform_module
from canvas.cloud_http_common import (
    CLONE_BAD_EXT_TEMPLATE,
    CLONE_NOT_FOUND_TEMPLATE,
    ENV_TTS_CLOUD_API_KEY,
    ENV_TTS_CLOUD_BASE_URL,
)
from canvas.tts_cloud_platform import (
    PLATFORM_FILES_UPLOAD_PATH,
    PLATFORM_UPLOAD_PURPOSE_VOICE_CLONE,
    PLATFORM_VOICE_CLONE_PATH,
)
from canvas.tts_synthesizer import (
    ENV_TTS_PROVIDER,
    TRACK_CLOUD,
)
from server.app import create_app
from server.entry import install_web_serving
from server.routers.generation import SPEECH_INVALID_CODE
from server.routers.voice_isolation import (
    VOICE_CLONE_ID_PREFIX,
    VOICE_CLONE_ROUTE,
)

# ── 线上名字与测试常量（不许魔法串）────────────────────────────────────

UPLOAD_ROUTE: Final = "/api/upload"
PLATFORM_HOST: Final = "platform.upload-clone-seam.invalid"
FAKE_API_KEY: Final = "sk-upload-clone-seam-fake-key"
PLATFORM_UPLOAD_FILE_ID: Final = 7301

# 文件名：`voice-sample-<ts>.wav` / `.webm`（ts 用纳秒，跑两次也不撞名）。
VOICE_SAMPLE_NAME_TEMPLATE: Final = "voice-sample-{stamp}.wav"
WEBM_SAMPLE_NAME_TEMPLATE: Final = "voice-sample-{stamp}.webm"

WAV_SAMPLE_RATE_HZ: Final = 8000
WAV_SAMPLE_COUNT: Final = 800  # 0.1 秒静音：短，但 RIFF/WAVE 头真、字节可比
WAV_MIME: Final = "audio/wav"
WEBM_MIME: Final = "audio/webm"
# `.webm` 的内容只需"可被盘上完整读出"；声音克隆白名单只看扩展名。
WEBM_SAMPLE_BYTES: Final = b"WEBM-SEAM-SAMPLE-BYTES"

ENV_STARDUST_DATA_DIR: Final = "STARDUST_DATA_DIR"
ENV_STARDUST_ASSET_CENTER_DIR: Final = "STARDUST_ASSET_CENTER_DIR"
ENV_STARDUST_WORKSPACE_INSTANCE_ID: Final = "STARDUST_WORKSPACE_INSTANCE_ID"
ENV_STARDUST_WORKSPACE_GENERATION: Final = "STARDUST_WORKSPACE_GENERATION"

# forge 上传回执（平台文档形状：`file.file_id` 是 int64）。
UPLOAD_REPLY_BODY: Final[dict[str, Any]] = {
    "base_resp": {"status_code": 0, "status_msg": "success"},
    "file": {"file_id": PLATFORM_UPLOAD_FILE_ID},
}
# 声音克隆回执：成功形状（没有 demo_audio —— "可能没有"那一格）。
CLONE_REPLY_BODY: Final[dict[str, Any]] = {
    "base_resp": {"status_code": 0, "status_msg": "success"},
}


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
    # 防"空文件也算过"：真 WAV 必须带 RIFF/WAVE 头。
    assert raw[:4] == b"RIFF" and raw[8:12] == b"WAVE"
    return raw


def _sample_name(template: str) -> str:
    return template.format(stamp=time.time_ns())


# ── 假平台：按路径回体，每一跳都记下 ───────────────────────────────


class _HttpLedger:
    """假上游。路由表里没有的路径回 404（并在 `calls` 里留证据）。"""

    def __init__(
        self,
        routes: Mapping[str, httpx.Response | Callable[[httpx.Request], httpx.Response]],
    ) -> None:
        self._routes = dict(routes)
        self.calls: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        handler = self._routes.get(request.url.path)
        if handler is None:
            return httpx.Response(
                404, json={"error": f"unexpected path {request.url.path}"}
            )
        return handler(request) if callable(handler) else handler

    @property
    def paths(self) -> list[str]:
        return [request.url.path for request in self.calls]


def _upload_reply(request: httpx.Request) -> httpx.Response:
    del request
    return httpx.Response(200, json=UPLOAD_REPLY_BODY)


def _clone_reply(request: httpx.Request) -> httpx.Response:
    del request
    return httpx.Response(200, json=CLONE_REPLY_BODY)


# ── multipart 解析：把 MockTransport 收到的体拆成一个个表单分部 ─────────


def _multipart_parts(request: httpx.Request) -> dict[str, tuple[str | None, str, bytes]]:
    """`name → (filename, content_type, body_bytes)`。

    Why 走 `email.parser`：httpx 的 multipart 编码是标准 MIME，`email` 能完整
    取回文件内容（含尾部 CRLF 的二进制体也不被改写）——比在整段字节里找
    子串强：这里断言的是**全等**，不是"包含"。
    """
    content_type = request.headers["content-type"]
    assert content_type.startswith("multipart/form-data; boundary="), content_type
    raw = (
        b"Content-Type: "
        + content_type.encode("latin-1")
        + b"\r\nMIME-Version: 1.0\r\n\r\n"
        + request.content
    )
    message = BytesParser(policy=HTTP).parsebytes(raw)
    assert message.is_multipart(), "平台上传请求体不是 multipart"
    parts: dict[str, tuple[str | None, str, bytes]] = {}
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if not isinstance(name, str):
            continue
        payload = part.get_payload(decode=True)
        assert isinstance(payload, bytes)
        parts[name] = (part.get_filename(), part.get_content_type(), payload)
    return parts


def _json_body(request: httpx.Request) -> dict[str, Any]:
    return json.loads(request.content.decode("utf-8"))


# ── 平台适配器：注入 MockTransport，并记录"谁被构造"────────────────────


@dataclass
class _PlatformProbe:
    instances: list[Any] = field(default_factory=list)


def _install_platform(
    monkeypatch: pytest.MonkeyPatch, ledger: _HttpLedger
) -> _PlatformProbe:
    """把 `PlatformTtsSynthesizer` 换成"注入 MockTransport 的真适配器"。

    与 `tests/seam/test_tts_provider_route_selection.py` 的注入方式同形：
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

    def upload(
        self, client: TestClient, filename: str, content: bytes, mime: str
    ) -> Any:
        return client.post(
            UPLOAD_ROUTE, files={"file": (filename, content, mime)}
        )

    def clone(self, client: TestClient, payload: Mapping[str, Any]) -> Any:
        return client.post(VOICE_CLONE_ROUTE, json=dict(payload))


@pytest.fixture(autouse=True)
def hermetic_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """清掉开发机上的残留配置；测试只吃自己给的那份输入（同集成夹具口径）。"""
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
    workspace.mkdir(parents=True)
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


def _clone_not_found_prefix() -> str:
    return CLONE_NOT_FOUND_TEMPLATE.partition("{path}")[0]


def _clone_bad_extension_prefix(extension: str) -> str:
    head = CLONE_BAD_EXT_TEMPLATE.partition("{path}")[0]
    return head.format(extension=extension)


def _platform_ledger() -> _HttpLedger:
    return _HttpLedger(
        {
            PLATFORM_FILES_UPLOAD_PATH: _upload_reply,
            PLATFORM_VOICE_CLONE_PATH: _clone_reply,
        }
    )


# ── 场景 1：上传真 WAV → 工作区根、盘上字节全等、vault 入册 ────────────


def test_上传真WAV_落工作区根_盘上字节全等_vault入册(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _platform_ledger()
    probe = _install_platform(monkeypatch, ledger)
    _set_platform_env(monkeypatch)
    filename = _sample_name(VOICE_SAMPLE_NAME_TEMPLATE)
    wav = _wav_bytes()

    # 窗口先证：装好替身、发请求之前，平台 0 请求、适配器 0 构造。
    assert ledger.calls == []
    assert probe.instances == []

    with scene.client() as client:
        response = scene.upload(client, filename, wav, WAV_MIME)

    assert response.status_code == 201
    body = response.json()
    # 回体形状：工作区根、POSIX 相对路径；入册有 id，不许出现 enrollError。
    assert set(body) == {"ok", "path", "relative", "id"}
    assert body["ok"] is True
    assert body["relative"] == filename
    assert body["path"] == filename
    assert "/" not in body["relative"] and "\\" not in body["relative"]
    asset_id = body["id"]
    assert isinstance(asset_id, str) and asset_id

    # 盘上：就在工作区根，字节与上传字节全等；没有 audio/ 前缀。
    landed = scene.workspace / filename
    assert landed.read_bytes() == wav
    assert not (scene.workspace / "audio" / filename).exists()

    # vault 入册：回体 id 能在真索引库里按 id 查到同一行。
    stored = scene.app.state.canvas_service.vault.get(asset_id)
    assert stored is not None
    assert stored["id"] == asset_id
    assert stored["path"] == filename

    # 后断：整条上传链没有碰平台。
    assert ledger.calls == []
    assert probe.instances == []


# ── 场景 2：按 relative 声音克隆 → 平台先 upload 后 clone，字节全等 ─────────


def test_上传后按relative声音克隆_平台收到同一份字节与purpose(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _platform_ledger()
    probe = _install_platform(monkeypatch, ledger)
    _set_platform_env(monkeypatch)
    filename = _sample_name(VOICE_SAMPLE_NAME_TEMPLATE)
    wav = _wav_bytes()

    # 窗口先证：上传之前平台 0 请求。
    assert ledger.calls == []
    assert probe.instances == []

    with scene.client() as client:
        upload_response = scene.upload(client, filename, wav, WAV_MIME)
        assert upload_response.status_code == 201
        relative = upload_response.json()["relative"]
        assert relative == filename

        # 上传这一跳只写本地盘面：声音克隆之前再证一次窗口（0 请求、0 构造）。
        assert ledger.calls == []
        assert probe.instances == []

        clone_response = scene.clone(client, {"audio_path": relative})

    # 路由 2xx 且是成功形状（`voice_id` 本地生成、平台不回显）。
    assert clone_response.status_code == 201
    clone_body = clone_response.json()
    assert list(clone_body) == ["voice_id"]
    voice_id = clone_body["voice_id"]
    assert voice_id.startswith(VOICE_CLONE_ID_PREFIX)

    # 后断：平台恰好两跳——上传、声音克隆，顺序钉死。
    assert probe.instances != []
    assert ledger.paths == [PLATFORM_FILES_UPLOAD_PATH, PLATFORM_VOICE_CLONE_PATH]
    upload_request, clone_request = ledger.calls

    # ① 上传是 multipart：purpose 分开、文件字节与上传字节**全等**。
    parts = _multipart_parts(upload_request)
    assert set(parts) == {"purpose", "file"}
    purpose_filename, purpose_mime, purpose_bytes = parts["purpose"]
    assert purpose_filename is None
    assert purpose_mime == "text/plain"
    assert purpose_bytes == PLATFORM_UPLOAD_PURPOSE_VOICE_CLONE.encode("ascii")

    file_filename, file_mime, file_bytes = parts["file"]
    assert file_filename == filename
    assert file_mime == WAV_MIME
    assert file_bytes == wav

    assert upload_request.method == "POST"
    assert upload_request.url.host == PLATFORM_HOST
    assert upload_request.headers["authorization"] == f"Bearer {FAKE_API_KEY}"
    assert "token" not in upload_request.headers

    # ② 声音克隆体消费上传回执的 file_id，并回传路由生成的 voice_id。
    assert clone_request.method == "POST"
    assert clone_request.url.host == PLATFORM_HOST
    assert clone_request.headers["authorization"] == f"Bearer {FAKE_API_KEY}"
    clone_payload = _json_body(clone_request)
    assert list(clone_payload) == ["file_id", "voice_id"]
    assert clone_payload == {
        "file_id": PLATFORM_UPLOAD_FILE_ID,
        "voice_id": voice_id,
    }


# ── 场景 3：audio_path 不存在 → 响亮失败、平台 0 请求 ──────────────────


def test_声音克隆_audio_path不存在_响亮失败_平台0请求(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _platform_ledger()
    probe = _install_platform(monkeypatch, ledger)
    _set_platform_env(monkeypatch)
    missing = _sample_name(VOICE_SAMPLE_NAME_TEMPLATE)

    # 窗口先证。
    assert ledger.calls == []
    assert probe.instances == []

    with scene.client() as client:
        response = scene.clone(client, {"audio_path": missing})

    assert response.status_code == 400
    body = response.json()
    assert body["code"] == SPEECH_INVALID_CODE
    assert body["message"].startswith(_clone_not_found_prefix())
    assert missing in body["message"]
    assert body["retryable"] is False
    # 失败发生在适配器的域内闸（文件存在性），不是路由层 DTO 早退。
    assert len(probe.instances) == 1
    # 后断：平台 0 请求，没有任何假 201。
    assert ledger.calls == []
    assert not (scene.workspace / missing).exists()


# ── 场景 4：扩展名不在声音克隆白名单 → 平台 0 请求、路由响亮失败 ───────────


def test_声音克隆_扩展名不在白名单_上传可过_克隆响亮失败_平台0请求(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _platform_ledger()
    probe = _install_platform(monkeypatch, ledger)
    _set_platform_env(monkeypatch)
    filename = _sample_name(WEBM_SAMPLE_NAME_TEMPLATE)

    # 窗口先证。
    assert ledger.calls == []
    assert probe.instances == []

    with scene.client() as client:
        # 真行为：上传链**没有**类型白名单，`.webm` 照样 201 落盘。
        upload_response = scene.upload(
            client, filename, WEBM_SAMPLE_BYTES, WEBM_MIME
        )
        assert upload_response.status_code == 201
        relative = upload_response.json()["relative"]
        assert relative == filename
        assert (scene.workspace / filename).read_bytes() == WEBM_SAMPLE_BYTES
        assert ledger.calls == []

        response = scene.clone(client, {"audio_path": relative})

    assert response.status_code == 400
    body = response.json()
    assert body["code"] == SPEECH_INVALID_CODE
    assert body["message"].startswith(_clone_bad_extension_prefix(".webm"))
    assert filename in body["message"]
    assert body["retryable"] is False
    # 拒绝发生在适配器域内闸（声音克隆白名单），平台仍然 0 请求。
    assert len(probe.instances) == 1
    assert ledger.calls == []
