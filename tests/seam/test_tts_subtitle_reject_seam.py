r"""P-115 接缝：协议相对 `subtitle_file` 必须被拒绝。

## 缺口

`PlatformTtsSynthesizer._write_subtitle`（`src/canvas/tts_cloud_platform.py`）
只对 `http://` / `https://` 前缀走下载；其余一律当**内联字幕**把字符串**按原值**写盘。
平台 T2A 回 `data.subtitle_file = "//cdn.example/sub.json"`（RFC 3986 network-path
reference）时，这分支会把 **URL 字面量** 写进 `<name>_subtitle.json`，并让路由回
201 ＋ `subtitle_path`——一次"看着成功、实际字幕是一行 URL"的假成功。
而 `_download` 对同类地址（P-99）已是"发请求前拒绝"：直指 URL 只认 `http/https`
绝对地址。协议相对只允许出现在 302 `Location`（那里按 RFC 继承 scheme），
**上游回体里的地址一律按绝对地址判**（**项目决策**）。

## 本格钉什么（修复前应红，修复后应绿）

平台 T2A 回 `subtitle_file: //cdn.example/sub.json`：

- **不得**回 201＋`subtitle_path`；
- **不得**把 URL 字面量写盘（工作区任何文件都不含该串）；
- **不得**向 CDN host 发任何请求（零字幕下载请求）；
- 若产品选择"字幕失败、音频优先"⇒ 201 且回体无 `subtitle_path`（与既有其它
  字幕失败格同口径）；若产品选择"整单拒绝"⇒ 502 且错误体带 `{code, message}`、
  消息不含 URL/key。两种都算"拒绝"（P-115 与 P-99 口径）。

## 栈形态

真 `create_app` ＋ 进程内 `TestClient`；真 `PlatformTtsSynthesizer`（只在构造时注入
`httpx.MockTransport`）；本地轨换成"一构造就炸"的哨兵（选轨落错立刻响）；
工作区、资产中心根都在 `tmp_path`；假 key、零真网。发请求前先证账本为空。

## 不证明

- 不证明真实 CDN/DNS/TLS；
- 不证明内联 JSON 与 `https://` 两种正常字幕**通路**（`tests/seam/test_tts_route_subtitle_seam.py` 已钉）。

## 隔离

产物只落 pytest `tmp_path`；不碰云端。
"""

from __future__ import annotations

import json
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

PLATFORM_HOST: Final = "platform.tts-subtitle-reject.invalid"
CDN_HOST: Final = "cdn.tts-subtitle-reject.invalid"
FAKE_API_KEY: Final = "sk-tts-subtitle-reject-fake-key"
PROMPT: Final = "协议相对字幕地址必须被拒绝：这句话只验拒绝面。"
FILENAME: Final = "seam-speech-subtitle-reject"

# 平台回体里的**协议相对**字幕地址：RFC 3986 network-path reference，
# 不是内联字幕、也不是 `http/https` 绝对地址。
PROTOCOL_RELATIVE_SUBTITLE: Final = f"//{CDN_HOST}/subtitle/protocol-relative.json"
NEVER_REQUESTED_SUBTITLE_PATH: Final = "/subtitle/protocol-relative.json"

# T2A 回体：`data.audio` 是 hex；`extra_info.audio_length` 是毫秒。
AUDIO_BYTES: Final = b"PLATFORM-TTS-SUBTITLE-REJECT-AUDIO"
AUDIO_HEX: Final = AUDIO_BYTES.hex()
AUDIO_LENGTH_MS: Final = 1200
AUDIO_DURATION_SECONDS: Final = AUDIO_LENGTH_MS / 1000

ENV_STARDUST_DATA_DIR: Final = "STARDUST_DATA_DIR"
ENV_STARDUST_ASSET_CENTER_DIR: Final = "STARDUST_ASSET_CENTER_DIR"
ENV_STARDUST_WORKSPACE_INSTANCE_ID: Final = "STARDUST_WORKSPACE_INSTANCE_ID"
ENV_STARDUST_WORKSPACE_GENERATION: Final = "STARDUST_WORKSPACE_GENERATION"

RouteKey = tuple[str, str, str]  # (method, host, path)
HttpHandler = httpx.Response | Callable[[httpx.Request], httpx.Response]


# ── 假上游：按 (method, host, path) 回体，并把每一跳**按序记下** ─────────────


class _HttpLedger:
    """假上游。按 `(method, host, path)` 路由；未**声明**的键回 404（同时留证据）。"""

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
    def entries(self) -> list[RouteKey]:
        return [
            (request.method, request.url.host or "", request.url.path)
            for request in self.calls
        ]


def _t2a_reply_with_protocol_relative_subtitle(
    request: httpx.Request,
) -> httpx.Response:
    del request
    return httpx.Response(
        200,
        json={
            "base_resp": {"status_code": 0, "status_msg": "success"},
            "data": {
                "audio": AUDIO_HEX,
                "status": PLATFORM_TTS_SUCCESS_STATUS,
                "subtitle_file": PROTOCOL_RELATIVE_SUBTITLE,
            },
            "extra_info": {"audio_length": AUDIO_LENGTH_MS},
        },
    )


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


def _sync_payload() -> dict[str, Any]:
    return {
        "backend": "auto",
        "prompt": PROMPT,
        "filename": FILENAME,
        "params": {
            "voice_id": "voice-subtitle-reject",
            "speed": "1.0",
            "language_boost": "zh",
        },
    }


def _audio_rel() -> str:
    return f"{MEDIA_EDIT_OUTPUT_SUBDIR}/{FILENAME}.mp3"


def _subtitle_rel() -> str:
    return f"{MEDIA_EDIT_OUTPUT_SUBDIR}/{FILENAME}_subtitle.json"


def _assert_audio_landed(scene: _Scene, body: dict[str, Any]) -> None:
    assert body["path"] == _audio_rel()
    assert (scene.workspace / body["path"]).read_bytes() == AUDIO_BYTES


def _liter_files_containing(scene: _Scene, needle: bytes) -> list[str]:
    """工作区里含 `needle` 的普通文件（相对路径）——用来抓"URL 字面量写盘"。"""
    hits: list[str] = []
    for path in scene.workspace.rglob("*"):
        if not path.is_file():
            continue
        try:
            if needle in path.read_bytes():
                hits.append(path.relative_to(scene.workspace).as_posix())
        except OSError:
            # 读不了不等于"没写"——按命中上报，别让 I/O 怪癖放过假成功。
            hits.append(path.relative_to(scene.workspace).as_posix())
    return sorted(hits)


# ── 1. 协议相对 subtitle_file：拒绝、不写 URL 字面量、零 CDN 请求 ────────


def test_协议相对subtitle_file_被拒绝_不写URL字面量_零CDN请求(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """修复前：201＋`subtitle_path`，字幕文件里就是那一行 `//cdn…`（假成功）。

    修复后（按 P-115）：拒绝——要么 201 无 `subtitle_path`（音频优先、字幕失败），
    要么 502 明确错误；共同底线是"URL 字面量绝不落盘、CDN 零请求"。
    """
    ledger = _HttpLedger(
        {
            ("POST", PLATFORM_HOST, PLATFORM_T2A_PATH): (
                _t2a_reply_with_protocol_relative_subtitle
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

    assert FAKE_API_KEY not in response.text, "响应体出现测试凭据（只报出现，不打印值）"

    if response.status_code == 201:
        body = response.json()
        assert "subtitle_path" not in body, (
            "协议相对 subtitle_file 被当成了合法字幕：201 回体带 subtitle_path。"
            f"body={body!r}"
        )
        _assert_audio_landed(scene, body)
    else:
        # 另一种合法修法：整单拒绝（P-99 口径）。必须是明确错误体，且不回显 URL。
        assert response.status_code == 502, response.text
        body = response.json()
        assert body.get("code"), f"拒绝时错误体必须带 code：{body!r}"
        assert "message" in body, f"拒绝时错误体必须带 message：{body!r}"
        assert PROTOCOL_RELATIVE_SUBTITLE not in response.text, (
            "拒绝面回显了协议相对 URL 原始文本（只报出现，不打印值）。"
        )
        assert CDN_HOST not in response.text, (
            "拒绝面回显了 CDN 主机（只报出现，不打印值）。"
        )

    # 字幕文件不得存在；更一般地，URL 字面量不得出现在工作区任何文件里。
    subtitle_abs = scene.workspace / _subtitle_rel()
    assert not subtitle_abs.exists(), (
        "协议相对 subtitle_file 仍然落了一名字幕文件——"
        "修复要求拒绝，不得把 URL 字面量当内联字幕写盘。"
    )
    hits = _liter_files_containing(
        scene, PROTOCOL_RELATIVE_SUBTITLE.encode("utf-8")
    )
    assert hits == [], (
        "工作区文件里出现了协议相对 URL 字面量（被当内联字幕落盘）："
        f"{hits!r}"
    )

    # 零字幕下载请求：账本里只有 T2A 一跳；CDN host 从未被请求。
    assert ledger.entries == [("POST", PLATFORM_HOST, PLATFORM_T2A_PATH)], (
        f"协议相对字幕地址触发了额外请求：{ledger.entries!r}"
    )
    assert all(entry[1] != CDN_HOST for entry in ledger.entries), (
        "CDN host 被真的发起了请求（应零请求）。"
    )
    assert (
        "GET",
        CDN_HOST,
        NEVER_REQUESTED_SUBTITLE_PATH,
    ) not in ledger.entries
    assert probe.selections == ["PlatformTtsSynthesizer"]
