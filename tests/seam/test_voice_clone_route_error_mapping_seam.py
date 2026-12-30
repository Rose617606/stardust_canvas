r"""路由级音色克隆错误映射接缝（E623）。

## 覆盖范围

- `tests/seam/test_e622_voice_sample_upload_clone_seam.py` 钉的是「上传落盘 → 回读 →
  平台收到同一份字节」与两条域内闸（缺文件、扩展名白名单）；
- `tests/seam/test_tts_provider_route_selection.py` 的
  `test_声音克隆_平台轨_两跳上传purpose与克隆体对位` 只跑**成功路径**。

E623 在适配器直连层的错误映射覆盖 2061 套餐拒绝、401/1004 鉴权、429/1002 限流；
**路由级**（`voice_clone_route` → `speech_error_response` → `_map_upstream_error`）
的映射由下文判据表逐格钉住。

## 栈形态

真 `create_app` ＋ `entry.install_web_serving` 第二跳（与 E622 同形）；进程内
`TestClient`；工作区与 SQLite 都是 `tmp_path` 下的真隔离根；平台边界只换
`httpx.MockTransport`（假 key、假 base URL、零真网）。每格先证「平台 0 请求、
适配器 0 构造」，再发请求。

## 判据（逐格，全部以源码 `_map_upstream_error` 为准）

| # | 上游动作 | 路由真值 |
|---|---|---|
| 1 | 上传 200/base_resp=0；声音克隆 200＋`base_resp.status_code=2061` | 502 `SPEECH_UPSTREAM_REJECTED`、`retryable=false`、`upstream_status=200`、`upstream_code="2061"`；消息经脱敏（"token" → `<redacted>`）；**恰一发克隆、零重试** |
| 2 | 声音克隆 401＋1004 | 502 `SPEECH_UPSTREAM_AUTH`、固定鉴权句、`retryable=false`；回体不回显 key |
| 3 | 声音克隆 429＋1002 | 503 `SPEECH_UNAVAILABLE`、`retryable=false`（写口一律不可重试）、`upstream_status=429`、`upstream_code="1002"` |
| 4 | 声音克隆 200＋已知码 1008（无 status_msg） | 502 `SPEECH_UPSTREAM_REJECTED`、官方含义"余额不足"兜底、`retryable=false` |
| 5 | 上传 HTTP 500＋1013 | 503 `SPEECH_UNAVAILABLE`、固定不可用句、`retryable=false` |
| 6 | 上传 200＋2013 | 502 `SPEECH_UPSTREAM_REJECTED`、官方含义"参数错误"、`retryable=false` |
| 7 | 主样本上传成功；提示音频上传 429＋1002 | 503；两跳 purpose 仍依次 `voice_clone` → `prompt_audio`；**零声音克隆** |
| 8 | 只给 `prompt_text`、不给 `prompt_audio_path` | 400 `SPEECH_INVALID`（适配器配对闸）、平台 0 请求 |
| 9 | `audio_path` 指向不存在的文件 | 400 `SPEECH_INVALID`、错误体**无 `upstream_status`/`upstream_code`**（400 本身由 E622 钉住，此处只钉映射差异）、平台 0 请求 |

另有一格更尖的：声音克隆 **HTTP 200 ＋ 码表内可重试码 1002**（适配器 `retryable=True`）
仍走 502 拒绝档且 `retryable=false`——写口路由一律标不可重试，不采信适配器
自述（若将来改成透传，那条用例会红，属有意契约变更）。

失败路径上 `generate_output_path` 抢名会落 0 字节占位件；路由的
`_discard_reserved_output` 必须清掉——每格都断言 `output_files/media_edit/` 下
无 `voice-clone-demo-*` 残留。
"""

from __future__ import annotations

import io
import json
import re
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
from canvas.cloud_http_common import (
    CLONE_NOT_FOUND_TEMPLATE,
    ENV_TTS_CLOUD_API_KEY,
    ENV_TTS_CLOUD_BASE_URL,
)
from canvas.tts_cloud_platform import (
    PLATFORM_CLONE_PROMPT_PAIR_MESSAGE,
    PLATFORM_FILES_UPLOAD_PATH,
    PLATFORM_UPLOAD_PURPOSE_PROMPT_AUDIO,
    PLATFORM_UPLOAD_PURPOSE_VOICE_CLONE,
    PLATFORM_VOICE_CLONE_PATH,
)
from canvas.tts_synthesizer import (
    ENV_TTS_PROVIDER,
    REDACTED_PLACEHOLDER,
    TRACK_CLOUD,
)
from server.app import create_app
from server.entry import install_web_serving
from server.routers.generation import (
    SPEECH_INVALID_CODE,
    SPEECH_UNAVAILABLE_CODE,
    SPEECH_UPSTREAM_AUTH_CODE,
    SPEECH_UPSTREAM_AUTH_MESSAGE,
    SPEECH_UPSTREAM_REJECTED_CODE,
    SPEECH_UPSTREAM_UNAVAILABLE_MESSAGE,
)
from server.routers.voice_isolation import (
    VOICE_CLONE_DEMO_BASENAME,
    VOICE_CLONE_ROUTE,
)

# ── 线上名字与测试常量（不许魔法串）────────────────────────────────────

PLATFORM_HOST: Final = "platform.voice-clone-error-seam.invalid"
FAKE_API_KEY: Final = "sk-voice-clone-error-seam-fake-key"
PLATFORM_UPLOAD_FILE_ID: Final = 8801

SAMPLE_REL: Final = "samples/sample.wav"
PROMPT_REL: Final = "samples/prompt.wav"
PROMPT_TEXT: Final = "提示音频对应的文本"
MISSING_REL: Final = "samples/does-not-exist.wav"
SAMPLE_FILENAME: Final = "sample.wav"
PROMPT_FILENAME: Final = "prompt.wav"

WAV_SAMPLE_RATE_HZ: Final = 8000
WAV_SAMPLE_COUNT: Final = 800  # 0.1 秒静音：短，但 RIFF/WAVE 头真

# 2061 的上游回执消息（`tts_cloud_platform` 模块头）：表外码 ⇒ 不可重试；
# 出网前消息会被 `sanitize_upstream_message` 折掉 "token" 一词（`_SECRET_KEYWORD_PATTERN`）。
TOKEN_PLAN_STATUS_MESSAGE: Final = (
    "your current token plan not support model, voice_clone"
)
TOKEN_PLAN_SANITIZED_MESSAGE: Final = (
    f"your current {REDACTED_PLACEHOLDER} plan not support model, voice_clone"
)
RATE_LIMIT_STATUS_MESSAGE: Final = "rate limit exceeded"
# 官方码表里的中文含义（`canvas/minimax_platform.py::PLATFORM_ERROR_CODES`）。
BALANCE_MEANING: Final = "余额不足"  # 1008
INVALID_PARAMS_MEANING: Final = "参数错误"  # 2013

ENV_STARDUST_DATA_DIR: Final = "STARDUST_DATA_DIR"
ENV_STARDUST_ASSET_CENTER_DIR: Final = "STARDUST_ASSET_CENTER_DIR"
ENV_STARDUST_WORKSPACE_INSTANCE_ID: Final = "STARDUST_WORKSPACE_INSTANCE_ID"
ENV_STARDUST_WORKSPACE_GENERATION: Final = "STARDUST_WORKSPACE_GENERATION"

# multipart 的 `purpose` 分部（与 `test_tts_provider_route_selection.py` 同形）。
_PURPOSE_FIELD_RE: Final = re.compile(rb'name="purpose"\r\n\r\n([^\r\n]+)')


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


def _multipart_purpose(request: httpx.Request) -> str:
    match = _PURPOSE_FIELD_RE.search(request.content)
    assert match is not None, "上传体里没有 purpose 字段"
    return match.group(1).decode("ascii")


# ── 假平台：按路径回体，按序记下每一跳 ────────────────────────────────


class _HttpLedger:
    """假上游。没有路由的路径回 404（并在 `calls` 里留证据）。"""

    def __init__(
        self,
        routes: Mapping[
            str, httpx.Response | Callable[[httpx.Request], httpx.Response]
        ],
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

    def json_body(self, index: int) -> dict[str, Any]:
        return json.loads(self.calls[index].content.decode("utf-8"))


# ── 平台回体构造器 ──────────────────────────────────────────────────────


def _upload_ok(request: httpx.Request) -> httpx.Response:
    del request
    return httpx.Response(
        200,
        json={
            "base_resp": {"status_code": 0, "status_msg": "success"},
            "file": {"file_id": PLATFORM_UPLOAD_FILE_ID},
        },
    )


def _clone_reply(
    http_status: int,
    code: int,
    *,
    status_msg: str | None = None,
) -> Callable[[httpx.Request], httpx.Response]:
    """声音克隆回执：HTTP 状态与应用级 `base_resp.status_code` 分开给。"""

    def handler(request: httpx.Request) -> httpx.Response:
        del request
        base_resp: dict[str, Any] = {"status_code": code}
        if status_msg is not None:
            base_resp["status_msg"] = status_msg
        return httpx.Response(http_status, json={"base_resp": base_resp})

    return handler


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


def _placeholders(scene: _Scene) -> list[Path]:
    """失败路径上不许留 0 字节占位件（`_discard_reserved_output` 的判据）。"""
    output_dir = scene.workspace / MEDIA_EDIT_OUTPUT_SUBDIR
    if not output_dir.exists():
        return []
    return sorted(output_dir.glob(f"{VOICE_CLONE_DEMO_BASENAME}-*"))


# ── 1. 200＋2061（套餐）：502 拒绝档、恰一发声音克隆、零重试 ────────────────


def test_声音克隆_200加2061_套餐拒绝_502拒绝档_恰一发克隆零重试(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _HttpLedger(
        {
            PLATFORM_FILES_UPLOAD_PATH: _upload_ok,
            PLATFORM_VOICE_CLONE_PATH: _clone_reply(
                200, 2061, status_msg=TOKEN_PLAN_STATUS_MESSAGE
            ),
        }
    )
    probe = _install_platform(monkeypatch, ledger)
    _set_platform_env(monkeypatch)
    _write_wav(scene.workspace / SAMPLE_REL)

    _assert_zero_window(ledger, probe)

    with scene.client() as client:
        response = scene.clone(client, {"audio_path": SAMPLE_REL})

    # HTTP 200 ＋ 应用级 code ⇒ 502 拒绝档（不是 503：答复完整到达，重试只会再被拒）。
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
        "message": TOKEN_PLAN_SANITIZED_MESSAGE,
        "retryable": False,
        "upstream_status": 200,
        "upstream_code": "2061",
    }

    # 平台请求序列：上传一发 → 声音克隆**恰一发**（零重试）。
    assert ledger.paths == [PLATFORM_FILES_UPLOAD_PATH, PLATFORM_VOICE_CLONE_PATH]
    assert ledger.paths.count(PLATFORM_VOICE_CLONE_PATH) == 1
    assert _multipart_purpose(ledger.calls[0]) == PLATFORM_UPLOAD_PURPOSE_VOICE_CLONE
    clone_wire = ledger.json_body(1)
    assert list(clone_wire) == ["file_id", "voice_id"]
    assert clone_wire["file_id"] == PLATFORM_UPLOAD_FILE_ID
    assert clone_wire["voice_id"].startswith("hub_")
    assert len(probe.instances) == 1
    assert _placeholders(scene) == []


# ── 2a. 401＋1004（鉴权）：502 固定句、不回显 key ───────────────────────


def test_声音克隆_401加1004_鉴权失败_502固定句不回显key(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _HttpLedger(
        {
            PLATFORM_FILES_UPLOAD_PATH: _upload_ok,
            PLATFORM_VOICE_CLONE_PATH: _clone_reply(
                401,
                1004,
                status_msg=f"invalid api key {FAKE_API_KEY}",
            ),
        }
    )
    probe = _install_platform(monkeypatch, ledger)
    _set_platform_env(monkeypatch)
    _write_wav(scene.workspace / SAMPLE_REL)

    _assert_zero_window(ledger, probe)

    with scene.client() as client:
        response = scene.clone(client, {"audio_path": SAMPLE_REL})

    # 云侧 401/403 **不回** 401/403（那会被读成"调用方自己的登录失效"）。
    assert response.status_code == 502
    body = response.json()
    assert body == {
        "code": SPEECH_UPSTREAM_AUTH_CODE,
        "message": SPEECH_UPSTREAM_AUTH_MESSAGE,
        "retryable": False,
        "upstream_status": 401,
        "upstream_code": "1004",
    }
    # 固定句覆盖上游人类消息，且任何位置都不许出现假 key。
    assert FAKE_API_KEY not in response.text
    assert "<redacted>" not in body["message"]

    assert ledger.paths == [PLATFORM_FILES_UPLOAD_PATH, PLATFORM_VOICE_CLONE_PATH]
    assert ledger.paths.count(PLATFORM_VOICE_CLONE_PATH) == 1
    assert len(probe.instances) == 1
    assert _placeholders(scene) == []


# ── 2b. 429＋1002（限流）：503 不可用档、写口不可重试 ──────────────────────────


def test_声音克隆_429加1002_限流_503可重试(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _HttpLedger(
        {
            PLATFORM_FILES_UPLOAD_PATH: _upload_ok,
            PLATFORM_VOICE_CLONE_PATH: _clone_reply(
                429, 1002, status_msg=RATE_LIMIT_STATUS_MESSAGE
            ),
        }
    )
    probe = _install_platform(monkeypatch, ledger)
    _set_platform_env(monkeypatch)
    _write_wav(scene.workspace / SAMPLE_REL)

    _assert_zero_window(ledger, probe)

    with scene.client() as client:
        response = scene.clone(client, {"audio_path": SAMPLE_REL})

    # 429 落 503 不可用档；上游人类消息经白名单取出后直接出网（写口不可重试）。
    assert response.status_code == 503
    body = response.json()
    assert body == {
        "code": SPEECH_UNAVAILABLE_CODE,
        "message": RATE_LIMIT_STATUS_MESSAGE,
        "retryable": False,
        "upstream_status": 429,
        "upstream_code": "1002",
    }

    assert ledger.paths == [PLATFORM_FILES_UPLOAD_PATH, PLATFORM_VOICE_CLONE_PATH]
    assert ledger.paths.count(PLATFORM_VOICE_CLONE_PATH) == 1
    assert len(probe.instances) == 1
    assert _placeholders(scene) == []


# ── 2c. 200＋非零应用码（已知码 1008）：仍 502 拒绝档 ─────────────────


def test_声音克隆_200加已知码1008_仍502拒绝档_用官方含义兜底(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _HttpLedger(
        {
            PLATFORM_FILES_UPLOAD_PATH: _upload_ok,
            # 无 status_msg ⇒ 用官方码表含义兜底（`_app_level_error` 的 fallback）。
            PLATFORM_VOICE_CLONE_PATH: _clone_reply(200, 1008),
        }
    )
    probe = _install_platform(monkeypatch, ledger)
    _set_platform_env(monkeypatch)
    _write_wav(scene.workspace / SAMPLE_REL)

    _assert_zero_window(ledger, probe)

    with scene.client() as client:
        response = scene.clone(client, {"audio_path": SAMPLE_REL})

    assert response.status_code == 502
    body = response.json()
    assert body == {
        "code": SPEECH_UPSTREAM_REJECTED_CODE,
        "message": BALANCE_MEANING,
        "retryable": False,
        "upstream_status": 200,
        "upstream_code": "1008",
    }

    assert ledger.paths == [PLATFORM_FILES_UPLOAD_PATH, PLATFORM_VOICE_CLONE_PATH]
    assert ledger.paths.count(PLATFORM_VOICE_CLONE_PATH) == 1
    assert len(probe.instances) == 1
    assert _placeholders(scene) == []


# ── 2d. 200＋码表内可重试码 1002：路由按状态表，不采信适配器 retryable ──


def test_声音克隆_200加可重试码1002_仍502不可重试_路由状态表优先(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """钉真行为：适配器按官方码表给 `retryable=True`，但写口路由一律
    标 `retryable=False`（答复完整到达 ⇒ 重试只会再被拒，且防双发/双计费）。
    若哪天改成透传 `error.retryable`，这条会红——那是有意的契约变更。
    """
    ledger = _HttpLedger(
        {
            PLATFORM_FILES_UPLOAD_PATH: _upload_ok,
            PLATFORM_VOICE_CLONE_PATH: _clone_reply(
                200, 1002, status_msg=RATE_LIMIT_STATUS_MESSAGE
            ),
        }
    )
    probe = _install_platform(monkeypatch, ledger)
    _set_platform_env(monkeypatch)
    _write_wav(scene.workspace / SAMPLE_REL)

    _assert_zero_window(ledger, probe)

    with scene.client() as client:
        response = scene.clone(client, {"audio_path": SAMPLE_REL})

    assert response.status_code == 502
    body = response.json()
    assert body == {
        "code": SPEECH_UPSTREAM_REJECTED_CODE,
        "message": RATE_LIMIT_STATUS_MESSAGE,
        "retryable": False,  # 适配器那张表说 True；写口路由一律不采信（源码真值）
        "upstream_status": 200,
        "upstream_code": "1002",
    }

    assert ledger.paths == [PLATFORM_FILES_UPLOAD_PATH, PLATFORM_VOICE_CLONE_PATH]
    assert ledger.paths.count(PLATFORM_VOICE_CLONE_PATH) == 1
    assert len(probe.instances) == 1
    assert _placeholders(scene) == []


# ── 3a. 上传阶段失败：HTTP 500＋1013 ⇒ 503、零声音克隆、无占位 ─────────────


def test_上传非2xx_500加1013_503不可用_零声音克隆无占位(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _HttpLedger(
        {
            PLATFORM_FILES_UPLOAD_PATH: httpx.Response(
                500, json={"base_resp": {"status_code": 1013}}
            ),
            # 声音克隆成功回体已就位：一旦误打克隆，状态码断言会当场红（不会静默放过）。
            PLATFORM_VOICE_CLONE_PATH: _clone_reply(200, 0),
        }
    )
    probe = _install_platform(monkeypatch, ledger)
    _set_platform_env(monkeypatch)
    _write_wav(scene.workspace / SAMPLE_REL)

    _assert_zero_window(ledger, probe)

    with scene.client() as client:
        response = scene.clone(client, {"audio_path": SAMPLE_REL})

    # 5xx ⇒ 503 不可用档（写口不可重试）；没有上游人类消息 ⇒ 固定不可用句。
    assert response.status_code == 503
    body = response.json()
    assert body == {
        "code": SPEECH_UNAVAILABLE_CODE,
        "message": SPEECH_UPSTREAM_UNAVAILABLE_MESSAGE,
        "retryable": False,
        "upstream_status": 500,
        "upstream_code": "1013",
    }

    # 上传只发一发；声音克隆**零调用**。
    assert ledger.paths == [PLATFORM_FILES_UPLOAD_PATH]
    assert PLATFORM_VOICE_CLONE_PATH not in ledger.paths
    assert len(probe.instances) == 1
    assert _placeholders(scene) == []


# ── 3b. 上传阶段失败：200＋2013 ⇒ 502 拒绝、零声音克隆、无占位 ─────────────


def test_上传200加应用码2013_502拒绝_零声音克隆无占位(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _HttpLedger(
        {
            PLATFORM_FILES_UPLOAD_PATH: httpx.Response(
                200, json={"base_resp": {"status_code": 2013}}
            ),
            PLATFORM_VOICE_CLONE_PATH: _clone_reply(200, 0),
        }
    )
    probe = _install_platform(monkeypatch, ledger)
    _set_platform_env(monkeypatch)
    _write_wav(scene.workspace / SAMPLE_REL)

    _assert_zero_window(ledger, probe)

    with scene.client() as client:
        response = scene.clone(client, {"audio_path": SAMPLE_REL})

    assert response.status_code == 502
    body = response.json()
    assert body == {
        "code": SPEECH_UPSTREAM_REJECTED_CODE,
        "message": INVALID_PARAMS_MEANING,
        "retryable": False,
        "upstream_status": 200,
        "upstream_code": "2013",
    }

    assert ledger.paths == [PLATFORM_FILES_UPLOAD_PATH]
    assert PLATFORM_VOICE_CLONE_PATH not in ledger.paths
    assert len(probe.instances) == 1
    assert _placeholders(scene) == []


# ── 4. 两跳 purpose：提示音频上传失败时顺序仍钉死、零声音克隆 ──────────────


def test_两跳上传_提示音频失败_顺序仍voiceclone再promptaudio_零声音克隆(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_wav(scene.workspace / SAMPLE_REL)
    _write_wav(scene.workspace / PROMPT_REL)

    def upload_sequence(request: httpx.Request) -> httpx.Response:
        purpose = _multipart_purpose(request)
        if purpose == PLATFORM_UPLOAD_PURPOSE_PROMPT_AUDIO:
            return httpx.Response(
                429,
                json={
                    "base_resp": {
                        "status_code": 1002,
                        "status_msg": RATE_LIMIT_STATUS_MESSAGE,
                    }
                },
            )
        return _upload_ok(request)

    ledger = _HttpLedger(
        {
            PLATFORM_FILES_UPLOAD_PATH: upload_sequence,
            PLATFORM_VOICE_CLONE_PATH: _clone_reply(200, 0),
        }
    )
    probe = _install_platform(monkeypatch, ledger)
    _set_platform_env(monkeypatch)

    _assert_zero_window(ledger, probe)

    with scene.client() as client:
        response = scene.clone(
            client,
            {
                "audio_path": SAMPLE_REL,
                "prompt_audio_path": PROMPT_REL,
                "prompt_text": PROMPT_TEXT,
            },
        )

    # 失败发生在第二跳；路由仍是 503 不可用档、不可重试（与 2b 同一张表）。
    assert response.status_code == 503
    body = response.json()
    assert body == {
        "code": SPEECH_UNAVAILABLE_CODE,
        "message": RATE_LIMIT_STATUS_MESSAGE,
        "retryable": False,
        "upstream_status": 429,
        "upstream_code": "1002",
    }

    # 两跳 purpose 依次 voice_clone → prompt_audio，且各带对的文件；声音克隆零调用。
    assert ledger.paths == [PLATFORM_FILES_UPLOAD_PATH, PLATFORM_FILES_UPLOAD_PATH]
    assert _multipart_purpose(ledger.calls[0]) == PLATFORM_UPLOAD_PURPOSE_VOICE_CLONE
    assert _multipart_purpose(ledger.calls[1]) == PLATFORM_UPLOAD_PURPOSE_PROMPT_AUDIO
    assert f'filename="{SAMPLE_FILENAME}"'.encode() in ledger.calls[0].content
    assert f'filename="{PROMPT_FILENAME}"'.encode() in ledger.calls[1].content
    assert PLATFORM_VOICE_CLONE_PATH not in ledger.paths
    assert len(probe.instances) == 1
    assert _placeholders(scene) == []


# ── 4b. 只给 prompt_text（配对不下传）：400 配对闸、平台 0 请求 ─────────


def test_只给prompt_text不给提示音频_400配对闸_平台0请求(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _HttpLedger(
        {
            PLATFORM_FILES_UPLOAD_PATH: _upload_ok,
            PLATFORM_VOICE_CLONE_PATH: _clone_reply(200, 0),
        }
    )
    probe = _install_platform(monkeypatch, ledger)
    _set_platform_env(monkeypatch)
    _write_wav(scene.workspace / SAMPLE_REL)

    _assert_zero_window(ledger, probe)

    with scene.client() as client:
        response = scene.clone(
            client, {"audio_path": SAMPLE_REL, "prompt_text": PROMPT_TEXT}
        )

    # 配对闸在适配器域内、**出网之前**：平台 0 请求。
    assert response.status_code == 400
    body = response.json()
    assert list(body) == ["code", "message", "retryable"]
    assert body == {
        "code": SPEECH_INVALID_CODE,
        "message": PLATFORM_CLONE_PROMPT_PAIR_MESSAGE,
        "retryable": False,
    }
    assert ledger.calls == []
    assert len(probe.instances) == 1
    assert _placeholders(scene) == []


# ── 5. 缺 audio_path 文件：400、错误体无上游两键、平台 0 请求 ────────────


def test_缺audio_path文件_400且错误体无上游键_平台0请求(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _HttpLedger(
        {
            PLATFORM_FILES_UPLOAD_PATH: _upload_ok,
            PLATFORM_VOICE_CLONE_PATH: _clone_reply(200, 0),
        }
    )
    probe = _install_platform(monkeypatch, ledger)
    _set_platform_env(monkeypatch)
    not_found_prefix = CLONE_NOT_FOUND_TEMPLATE.partition("{path}")[0]

    _assert_zero_window(ledger, probe)

    with scene.client() as client:
        response = scene.clone(client, {"audio_path": MISSING_REL})

    # 400 本身由 E622 钉住；此处只钉**映射差异**：域内 400 体没有上游两键。
    assert response.status_code == 400
    body = response.json()
    assert list(body) == ["code", "message", "retryable"]
    assert body["code"] == SPEECH_INVALID_CODE
    assert body["message"].startswith(not_found_prefix)
    assert MISSING_REL.rsplit("/", 1)[-1] in body["message"]
    assert body["retryable"] is False
    assert "upstream_status" not in body
    assert "upstream_code" not in body

    # 失败发生在适配器域内闸（文件存在性），平台仍然 0 请求。
    assert ledger.calls == []
    assert len(probe.instances) == 1
    assert _placeholders(scene) == []
