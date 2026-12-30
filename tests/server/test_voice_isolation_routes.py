r"""人声分离—— `src/server/routers/voice_isolation.py` 单条路由的契约测试。

被测面：`POST /api/speech/voice_isolation`（`VOICE_ISOLATION_ROUTE`）⇒ **201**；
DTO 四字段（`VOICE_ISOLATION_FIELDS`）；执行体 `isolate_voice`。

## 期望值怎么钉

1. **行为事实**：状态码、响应体形状、错误文案、命令参数都按当前实现写死断言；
   实现里对应的常量与函数在 `src/server/routers/voice_isolation.py`。
2. **替身**：ffmpeg／ffprobe 走 `_FakeTools`（形状见
   `tests/server/test_media_edit_routes.py` 的 `_FakeTools`）；唯一例外是
   「真 ffmpeg 小样」那条——真二进制、小样输入、离线跑、验证产物可播。
3. **链路选择**：分离走 ffmpeg 频带近似；成功出单轨 `{ok, path}`；登记写
   vault 行＋依赖边。

## 这个夹具管什么

`client` 是**真 `create_app`**，`include_router(voice_isolation.router)` 由本夹具自己加
——接线归接线包（本件不碰 `server/app.py`）。
"""

from __future__ import annotations

import errno
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from canvas.ffmpeg_tools import (
    FfmpegFailedError,
    FfmpegNotConfiguredError,
    ToolResult,
)
from canvas.media_asset_record import ASSET_ROLE_SOURCE, MEDIA_EDIT_OUTPUT_SUBDIR
from canvas.vault import Vault
from server.app import create_app
from server.routers import voice_isolation
from server.routers.voice_isolation import (
    INTERNAL_SERVER_ERROR_MESSAGE,
    INVALID_REQUEST_CODE,
    JSON_BODY_LIMIT_BYTES,
    VOICE_ISOLATION_FAILED_CODE,
    VOICE_ISOLATION_INVALID_CODE,
    VOICE_ISOLATION_ROUTE,
    VOICE_ISOLATION_TMP_PREFIX,
)

JSON_CONTENT_TYPE = "application/json"
SOURCE_NODE_ID = "src-node"
AUDIO = "media/tone.mp3"


# ── 替身：ffmpeg / ffprobe ───────────────────────────────────────────────


def _probe_stdout(duration: str = "1.0") -> str:
    """ffprobe `-print_format json -show_format` 的输出（服务只读 `format.duration`）。"""
    return json.dumps({"format": {"duration": duration}})


class _FakeTools:
    """ffmpeg / ffprobe 的替身：记 argv、按脚本失败、把落点写成真文件。"""

    def __init__(
        self,
        *,
        probe_duration: str = "1.0",
        probe_broken: bool = False,
        ffmpeg_fail: BaseException | None = None,
    ) -> None:
        self.probe_duration = probe_duration
        self.probe_broken = probe_broken
        self.ffmpeg_fail = ffmpeg_fail
        self.probe_calls: list[list[str]] = []
        self.ffmpeg_calls: list[list[str]] = []
        self.probe_timeouts: list[int | None] = []
        self.ffmpeg_timeouts: list[int | None] = []

    async def probe(self, args, *, timeout_ms=None, abort_event=None):
        self.probe_calls.append([str(a) for a in args])
        self.probe_timeouts.append(timeout_ms)
        if self.probe_broken:
            raise FfmpegFailedError("ffprobe", 1, "no muxer")
        return ToolResult(
            executable="ffprobe",
            stdout=_probe_stdout(self.probe_duration),
            stderr="",
            returncode=0,
        )

    async def ffmpeg(self, args, *, timeout_ms=None, abort_event=None):
        self.ffmpeg_calls.append([str(a) for a in args])
        self.ffmpeg_timeouts.append(timeout_ms)
        if self.ffmpeg_fail is not None:
            raise self.ffmpeg_fail
        target = Path(str(args[-1]))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"fake-audio-bytes")
        return ToolResult(executable="ffmpeg", stdout="", stderr="", returncode=0)

    @property
    def last_ffmpeg(self) -> list[str]:
        return self.ffmpeg_calls[-1]


def _install(monkeypatch: Any, tools: _FakeTools) -> _FakeTools:
    # 接缝名 = 模块里真实导入的名字（`run_ffprobe_unbounded` / `run_ffmpeg_unbounded`）。
    monkeypatch.setattr(voice_isolation, "run_ffprobe_unbounded", tools.probe)
    monkeypatch.setattr(voice_isolation, "run_ffmpeg_unbounded", tools.ffmpeg)
    return tools


# ── 工作区与 app ────────────────────────────────────────────────────────


def _canvas(*nodes: dict[str, Any]) -> dict[str, Any]:
    return {"version": 1, "mode": "workflow", "nodes": list(nodes), "edges": []}


def _node(node_id: str, **overrides: Any) -> dict[str, Any]:
    node: dict[str, Any] = {
        "id": node_id,
        "type": "audio",
        "positions": {"workflow": {"x": 0, "y": 0}},
        "data": {},
    }
    node.update(overrides)
    return node


class _Scene:
    """一个工作区 ＋ 一个 app ＋ 几个句柄。"""

    def __init__(self, workspace: Path, app: Any, vault: Vault) -> None:
        self.workspace = workspace
        self.app = app
        self.vault = vault

    @property
    def client(self) -> TestClient:
        return TestClient(self.app)

    def post(self, route: str, payload: Any) -> Any:
        with self.client as client:
            return client.post(route, json=payload)

    def rows(self, sql: str, parameters: tuple[Any, ...] = ()) -> list[Any]:
        store = self.app.state.canvas_service.vault_store
        cursor = store._connection.execute(sql, parameters)
        return cursor.fetchall()

    def canvas(self) -> dict[str, Any]:
        return json.loads(
            (self.workspace / "canvas.json").read_text(encoding="utf-8")
        )


@pytest.fixture
def scene(tmp_path: Path) -> _Scene:
    """真工作区：先开库 → 摆画布（带一个真源节点）→ 再开 app（次序承重，见 media_edit）。"""
    return _scene_on(tmp_path / "ws")


def _scene_on(workspace: Path) -> _Scene:
    """把 `scene` 那一套（建媒体 → 入册 → 画布 → create_app）摆到**给定目录**上。

    Why 抽出来：跨盘那一格的工作区必须落在**本仓所在的盘**上（临时目录在 C:），
    tmp_path 供不了——两处摆法必须完全一致，否则量到的差异分不清是跨盘还是摆法。
    """
    (workspace / "media").mkdir(parents=True)
    (workspace / "media" / "tone.mp3").write_bytes(b"tone-bytes")

    vault = Vault(workspace)
    source_row = vault.enroll_asset(str(workspace / "media" / "tone.mp3")).record
    assert source_row is not None

    canvas_path = workspace / "canvas.json"
    canvas_path.write_text(
        json.dumps(
            _canvas(_node(SOURCE_NODE_ID, assetId=source_row["id"])),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    app = create_app(canvas_path)
    app.include_router(voice_isolation.router)
    return _Scene(workspace, app, vault)


# ── 路径与常量 ──────────────────────────────────────────────────────────


def test_路径写死() -> None:
    """路径字面量断言一次：`/api/speech/voice_isolation`（`VOICE_ISOLATION_ROUTE` 的值）。

    其余用例都拿常量发请求，常量本身漂了它们全绿——所以这里钉死字面量。
    """
    assert VOICE_ISOLATION_ROUTE == "/api/speech/voice_isolation"


# ── 成功支 ──────────────────────────────────────────────────────────────


def test_成功_201_path形态_命令行逐字(scene: _Scene, monkeypatch) -> None:
    """201 ＋ `{ok, path}`；path 是 POSIX 相对工作区。

    命令链三段钉死：`-af` 走 `VOICE_ISOLATION_AUDIO_FILTER`（频带近似）、
    归一化四件 `-acodec libmp3lame -ar 44100 -ab 192k`（`VOICE_ISOLATION_FFMPEG_ARGS`）、
    落点是 `voice-iso-` 临时目录里的 mp3，跑完 `finally` 删净。
    ffprobe 参数同样钉死。
    """
    tools = _install(monkeypatch, _FakeTools())

    response = scene.post(
        VOICE_ISOLATION_ROUTE,
        {"audio_path": AUDIO, "filename": "vocals", "source_node_id": SOURCE_NODE_ID},
    )

    assert response.status_code == 201
    assert response.headers["content-type"] == JSON_CONTENT_TYPE
    expected_path = f"{MEDIA_EDIT_OUTPUT_SUBDIR}/vocals.mp3"
    assert response.json() == {"ok": True, "path": expected_path}
    assert (scene.workspace / expected_path).read_bytes() == b"fake-audio-bytes"

    # 临时目录用完即删（`finally` 里 rmtree）：
    # 伪 ffmpeg 的落点就在 `voice-iso-` 临时目录里，请求回来它必须已经不存在。
    argv = tools.last_ffmpeg
    tmp_target = Path(argv[-1])
    assert "voice-iso-" in tmp_target.parent.name
    assert not tmp_target.parent.exists()
    assert tmp_target.suffix == ".mp3"

    assert argv[0:2] == ["-i", str(scene.workspace / AUDIO)]
    assert argv[2] == "-af"
    assert argv[3] == voice_isolation.VOICE_ISOLATION_AUDIO_FILTER
    assert argv[4:12] == [
        "-acodec",
        "libmp3lame",
        "-ar",
        "44100",
        "-ab",
        "192k",
        "-y",
        argv[-1],
    ]
    assert tools.probe_calls == [
        [
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            str(tmp_target),
        ]
    ]
    # 两道超时：ffmpeg 5 分钟、ffprobe 30 秒（常量以毫秒计）。
    assert tools.ffmpeg_timeouts == [300_000]
    assert tools.probe_timeouts == [30_000]


def test_成功_登记与依赖边落库读回(scene: _Scene, monkeypatch) -> None:
    """登记形状：vault 行（type=audio）＋ 依赖边一行
    （`role:"source"`、`input_index:0`、`parent_path` 是请求里的相对路径）＋ 画布。

    本路由在登记之外还写一行依赖边、并把新节点挂到源节点上；断言同时钉住三面
    （vault 行、`asset_dependencies` 表、`canvas.json`）。
    """
    tools = _install(monkeypatch, _FakeTools())
    parent_row = scene.vault.enroll_asset(str(scene.workspace / AUDIO)).record
    assert parent_row is not None

    response = scene.post(
        VOICE_ISOLATION_ROUTE,
        {"audio_path": AUDIO, "filename": "vocals", "source_node_id": SOURCE_NODE_ID},
    )

    assert response.status_code == 201
    out_relative = response.json()["path"]
    child = scene.vault.get_by_path(out_relative)
    assert child is not None and child["type"] == "audio"
    rows = scene.rows(
        "SELECT child_id, parent_id, role, input_index, operation, metadata"
        " FROM asset_dependencies"
    )
    assert rows == [(child["id"], parent_row["id"], ASSET_ROLE_SOURCE, 0, None, None)]
    canvas = scene.canvas()
    assert len(canvas["nodes"]) == 2
    assert canvas["nodes"][1]["data"]["path"] == out_relative
    assert len(canvas["edges"]) == 1
    assert canvas["edges"][0]["source"] == SOURCE_NODE_ID


def test_成功_没给source_node_id_不连边(scene: _Scene, monkeypatch) -> None:
    """`source_node_id` 选填 ⇒ 节点仍落、边不连。"""
    _install(monkeypatch, _FakeTools())

    response = scene.post(
        VOICE_ISOLATION_ROUTE, {"audio_path": AUDIO, "filename": "vocals"}
    )

    assert response.status_code == 201
    assert len(scene.canvas()["nodes"]) == 2
    assert scene.canvas()["edges"] == []


def test_登记失败仍201(scene: _Scene, monkeypatch) -> None:
    """登记失败**不影响 HTTP**（`record()` 内部失败只 warn 不抛）：
    产物仍在盘上、响应仍是 201。
    """
    tools = _install(monkeypatch, _FakeTools())

    def exploding_enroll(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("vault is on fire")

    monkeypatch.setattr(
        scene.app.state.canvas_service.vault, "enroll_asset", exploding_enroll
    )

    response = scene.post(
        VOICE_ISOLATION_ROUTE, {"audio_path": AUDIO, "filename": "vocals"}
    )

    assert response.status_code == 201
    assert response.json()["ok"] is True
    assert (scene.workspace / response.json()["path"]).exists()


# ── 400 面 ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "payload,message",
    [
        ({}, "audio_path should not be empty"),
        ({"audio_path": AUDIO}, "filename should not be empty"),
        ({"audio_path": AUDIO, "filename": ""}, "filename should not be empty"),
        ({"audio_path": 9, "filename": "x"}, "audio_path must be a string"),
        (
            {"audio_path": AUDIO, "filename": "x", "language": 5},
            "language must be a string",
        ),
        (
            {"audio_path": AUDIO, "filename": "x", "source_node_id": 5},
            "source_node_id must be a string",
        ),
        (
            {"audio_path": AUDIO, "filename": "x", "bitrate": "high"},
            "property bitrate should not exist",
        ),
    ],
    ids=[
        "缺audio_path",
        "缺filename",
        "空filename",
        "audio_path非串",
        "language非串",
        "source_node_id非串",
        "多带键",
    ],
)
def test_体校验_400(scene: _Scene, monkeypatch, payload: Any, message: str) -> None:
    """DTO 四字段（`VOICE_ISOLATION_FIELDS`）＋ `forbidNonWhitelisted` ⇒ 多键 400。

    消息文案与 DTO 校验器 模板一致；**只发第一条**，未知字段排在形状错误之前。
    多键闸走公开件（`canvas.plugin_data` 的 `bucket_keys` / `server.dto_whitelist` 的 `report_unknown_dto_fields`）。
    """
    _install(monkeypatch, _FakeTools())

    response = scene.post(VOICE_ISOLATION_ROUTE, payload)

    assert response.status_code == 400
    assert response.json() == {"code": INVALID_REQUEST_CODE, "message": message}


def test_输入不存在_400_逐字(scene: _Scene, monkeypatch) -> None:
    """`人声分离输入不存在：<abs>`（句子带绝对路径）。"""
    _install(monkeypatch, _FakeTools())

    response = scene.post(
        VOICE_ISOLATION_ROUTE, {"audio_path": "media/missing.mp3", "filename": "x"}
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": VOICE_ISOLATION_INVALID_CODE,
        "message": (
            "人声分离输入不存在："
            f"{scene.workspace / 'media' / 'missing.mp3'}"
        ),
    }


def test_路径越界_400(scene: _Scene, monkeypatch) -> None:
    """路径越界 ⇒ 400 `检测到路径越界：<rel>`
    （`src/canvas/asset_center/workspace_path.py` 的 `WorkspacePaths.safe_resolve`）。"""
    _install(monkeypatch, _FakeTools())

    response = scene.post(
        VOICE_ISOLATION_ROUTE, {"audio_path": "../outside.mp3", "filename": "x"}
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": "PATH_TRAVERSAL",
        "message": "检测到路径越界：../outside.mp3",
    }


def test_500MB闸_逐字(scene: _Scene, monkeypatch) -> None:
    """`voice isolation input exceeds 500MB (got 600.0MB): <abs>`（`VOICE_ISOLATION_MAX_BYTES`）。

    500MB 上限本地同样拦；尺寸经 `_stat` 读——测试替换它，不必真落 600MB 文件。
    """
    _install(monkeypatch, _FakeTools())
    target = scene.workspace / AUDIO
    real_stat = voice_isolation._stat

    def fat_stat(path: str) -> Any:
        if str(path) == str(target):
            return voice_isolation._FileFacts(is_file=True, size=600 * 1024 * 1024)
        return real_stat(path)

    monkeypatch.setattr(voice_isolation, "_stat", fat_stat)

    response = scene.post(
        VOICE_ISOLATION_ROUTE, {"audio_path": AUDIO, "filename": "x"}
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": VOICE_ISOLATION_INVALID_CODE,
        "message": (
            "voice isolation input exceeds 500MB (got 600.0MB): "
            f"{scene.workspace / AUDIO}"
        ),
    }


def test_500MB_边界值放行(scene: _Scene, monkeypatch) -> None:
    """判据是 `>` 不是 `>=`：恰好 500MB 放行。"""
    tools = _install(monkeypatch, _FakeTools())
    target = scene.workspace / AUDIO
    real_stat = voice_isolation._stat

    def exact_stat(path: str) -> Any:
        if str(path) == str(target):
            return voice_isolation._FileFacts(
                is_file=True, size=500 * 1024 * 1024
            )
        return real_stat(path)

    monkeypatch.setattr(voice_isolation, "_stat", exact_stat)

    response = scene.post(
        VOICE_ISOLATION_ROUTE, {"audio_path": AUDIO, "filename": "x"}
    )

    assert response.status_code == 201
    assert tools.ffmpeg_calls != []


def test_300s闸_逐字_且toFixed按JS半程进位(scene: _Scene, monkeypatch) -> None:
    """`voice isolation input exceeds 300s (got 301.3s): <abs>`（`VOICE_ISOLATION_MAX_DURATION_SEC`）。

    ★ 301.25 的 `.1f`：JS `toFixed` 平局取**较大的 n**（⇒ 301.3），Python 的
    `f"{x:.1f}"` 是银行家舍入（⇒ 301.2）。这条用例钉的就是两种语言在这一格分得开。
    """
    tools = _install(monkeypatch, _FakeTools(probe_duration="301.25"))

    response = scene.post(
        VOICE_ISOLATION_ROUTE, {"audio_path": AUDIO, "filename": "x"}
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": VOICE_ISOLATION_INVALID_CODE,
        "message": (
            "voice isolation input exceeds 300s (got 301.3s): "
            f"{scene.workspace / AUDIO}"
        ),
    }
    assert tools.ffmpeg_calls != []  # 探时长在 ffmpeg 之后（服务先分离、再探产物）


def test_探不出时长_400_逐字(scene: _Scene, monkeypatch) -> None:
    """ffprobe 读不出 `format.duration` ⇒ 0 ⇒ `failed to probe duration`。

    数字文本对齐 JS：`String(0)` 是 `"0"`，不是 Python 的 `"0.0"`。
    """
    _install(monkeypatch, _FakeTools(probe_broken=False, probe_duration="0"))

    response = scene.post(
        VOICE_ISOLATION_ROUTE, {"audio_path": AUDIO, "filename": "x"}
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": VOICE_ISOLATION_INVALID_CODE,
        "message": (
            "人声分离：探测时长失败："
            f"{scene.workspace / AUDIO}（得到 0）"
        ),
    }


def test_ffmpeg失败_400_句带stderr尾三行(scene: _Scene, monkeypatch) -> None:
    """`人声分离 ffmpeg 失败：<msg> — <尾三行>`。

    尾三行 = stderr 按 `\\n` 切开的最后三行用 `" | "` 连接再 trim
    （`src/server/routers/voice_isolation.py` 的 `_separate`）。
    """
    _install(
        monkeypatch,
        _FakeTools(
            ffmpeg_fail=FfmpegFailedError("ffmpeg", 1, "a\nb\nc\nd"),
        ),
    )

    response = scene.post(
        VOICE_ISOLATION_ROUTE, {"audio_path": AUDIO, "filename": "x"}
    )

    assert response.status_code == 400
    body = response.json()
    assert body["code"] == VOICE_ISOLATION_INVALID_CODE
    assert body["message"].startswith("人声分离 ffmpeg 失败：")
    assert body["message"].endswith("— b | c | d")


def test_ffmpeg没配_500_句子说得清怎么配(scene: _Scene, monkeypatch) -> None:
    """ffmpeg 没配 ⇒ 500 `FFMPEG_UNAVAILABLE`，消息里带 `FFMPEG_PATH` 提示怎么配。"""
    _install(monkeypatch, _FakeTools())

    async def not_configured(args: Any, **kwargs: Any) -> Any:
        raise FfmpegNotConfiguredError("ffmpeg")

    monkeypatch.setattr(voice_isolation, "run_ffmpeg_unbounded", not_configured)

    response = scene.post(
        VOICE_ISOLATION_ROUTE, {"audio_path": AUDIO, "filename": "x"}
    )

    assert response.status_code == 500
    body = response.json()
    assert body["code"] == "FFMPEG_UNAVAILABLE"
    assert "FFMPEG_PATH" in body["message"]


# ── 探时长边界与请求体超限 ─────────────────────────────────────────────


@pytest.mark.parametrize(
    "raw_duration,expected_text",
    [
        ("1e999", "Infinity"),
        ("-1e999", "-Infinity"),
        ("abc", "NaN"),
        ("", "NaN"),
        ("-3", "-3"),
    ],
    ids=["正溢出", "负溢出", "非数值", "空串", "负值"],
)
def test_探时长_非有限与负值_400_句尾按JS字符串化(
    scene: _Scene, monkeypatch, raw_duration: str, expected_text: str
) -> None:
    """非有限与负值：`(got Infinity)`／`(got NaN)`／`(got -3)` 句尾按 JS 数字文本。

    | 输入 | `Number.parseFloat` | 响应 |
    |---|---|---|
    | `"1e999"` | `Infinity` | 400 `(got Infinity)` |
    | `"abc"`／`""` | `NaN` | 400 `(got NaN)` |
    | `"-3"` | `-3` | 400 `(got -3)`（`<= 0` 支） |

    本条是「Infinity 一格」的端到端绿点：`"1e999"` 的 `ValueError` 不许漏到路由外
    （否则 500），必须 400。
    """
    _install(monkeypatch, _FakeTools(probe_duration=raw_duration))

    response = scene.post(
        VOICE_ISOLATION_ROUTE, {"audio_path": AUDIO, "filename": "x"}
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": VOICE_ISOLATION_INVALID_CODE,
        "message": (
            "人声分离：探测时长失败："
            f"{scene.workspace / AUDIO}（得到 {expected_text}）"
        ),
    }


def test_探时长_数字前缀串_按parseFloat取前缀(scene: _Scene, monkeypatch) -> None:
    """`"3.5x"` ⇒ `parseFloat` 取最长数字前缀 3.5 ⇒ **过闸跑成功支**。

    `Number.parseFloat("3.5x")` 是 3.5（与 `Number("3.5x")=NaN` 不同）——
    本条钉住"前缀语义"这一半（另一半＝±Infinity 保留，见上一条）。
    """
    tools = _install(monkeypatch, _FakeTools(probe_duration="3.5x"))

    response = scene.post(
        VOICE_ISOLATION_ROUTE, {"audio_path": AUDIO, "filename": "vocals"}
    )

    assert response.status_code == 201
    assert response.json()["ok"] is True
    assert tools.ffmpeg_calls != []


def test_体超100KB_413(scene: _Scene, monkeypatch) -> None:
    """读体计量 > 100KB ⇒ 413 `{code:"PAYLOAD_TOO_LARGE"}`（`JSON_BODY_LIMIT_BYTES` 的全局默认）。

    本条钉住读体上限这一格：`src/server/routers/voice_isolation.py` 的 `_read_payload`
    累计超过 `JSON_BODY_LIMIT_BYTES` 就回 413。
    """
    _install(monkeypatch, _FakeTools())
    oversized = b"x" * (JSON_BODY_LIMIT_BYTES + 1)

    with scene.client as client:
        response = client.post(
            VOICE_ISOLATION_ROUTE,
            content=oversized,
            headers={"content-type": "application/json"},
        )

    assert response.status_code == 413
    assert response.json() == {"code": "PAYLOAD_TOO_LARGE"}


# ── 真 ffmpeg（小样输入，离线执行，产物可播）────────────────────────────


def test_真ffmpeg_小样实跑产物可播(tmp_path: Path) -> None:
    """真二进制端到端：产物**可播**（ffprobe 读得时长 > 0、容器是 mp3）。

    输入是 0.5s 正弦 wav（lavfi 现造，小样）；夹具不走 create_app——
    这条只验服务链（分离 → 探时长 → 落盘），登记走真 vault。
    """
    import asyncio

    from canvas.ffmpeg_tools import ffprobe_executable, resolve_executable
    from canvas.ffmpeg_tools import TOOL_FFMPEG
    from canvas.vault import Vault as _Vault

    workspace = tmp_path / "ws"
    (workspace / "media").mkdir(parents=True)
    source = workspace / "media" / "tone.wav"
    completed = subprocess.run(
        [
            resolve_executable(TOOL_FFMPEG),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=0.5",
            "-ac",
            "1",
            "-ar",
            "8000",
            str(source),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert completed.returncode == 0, completed.stderr

    vault = _Vault(workspace)
    canvas_path = workspace / "canvas.json"
    canvas_path.write_text(json.dumps(_canvas()), encoding="utf-8")
    app = create_app(canvas_path)
    service = app.state.canvas_service

    from server.routers.voice_isolation import isolate_voice

    out_relative = asyncio.run(
        isolate_voice(
            service,
            audio_path="media/tone.wav",
            filename="vocals",
            language=None,
            source_node_id=None,
        )
    )
    output = workspace / out_relative
    assert output.is_file() and output.stat().st_size > 0
    probe = subprocess.run(
        [
            ffprobe_executable(),
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            str(output),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert probe.returncode == 0, probe.stderr
    info = json.loads(probe.stdout)
    assert float(info["format"]["duration"]) > 0
    assert info["format"]["format_name"].startswith("mp3")


# ── 跨盘搬移与失败清理三格 ─────────────────────────────────────────────


def _scene_workspace_on_repo_drive() -> Path:
    """在**本仓所在的盘**上开一个临时工作区（跨盘复现用：系统临时目录在另一只盘）。"""
    base = Path(__file__).resolve().parents[2] / "temp" / "p2-verify"
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="ws-", dir=base))


def test_跨盘_产物搬得进落点(monkeypatch: pytest.MonkeyPatch) -> None:
    """★ 主缺陷：tmp 在 C:、工作区在 D: ⇒ `os.replace` 跨盘必败
    （`[WinError 17]`＝errno 18）——本机 100% 复现。

    用**真跨盘 fixture**（工作区建在本仓那只盘上），不靠 mock 造 errno：
    `_FakeTools.ffmpeg` 把分离产物写进 `mkdtemp` 给的临时目录（系统盘），搬移那一跳真跨盘。
    没有第二只盘的环境 skip（判据＝盘符）。
    """
    workspace = _scene_workspace_on_repo_drive()
    try:
        if Path(tempfile.gettempdir()).drive.lower() == workspace.drive.lower():
            pytest.skip("本机临时目录与工作区同盘，跨盘这一格测不到")
        _install(monkeypatch, _FakeTools())
        scene = _scene_on(workspace)
        response = scene.post(
            VOICE_ISOLATION_ROUTE,
            {"audio_path": AUDIO, "filename": "vocals", "source_node_id": SOURCE_NODE_ID},
        )
        assert response.status_code == 201, response.text
        expected_path = f"{MEDIA_EDIT_OUTPUT_SUBDIR}/vocals.mp3"
        assert response.json() == {"ok": True, "path": expected_path}
        assert (workspace / expected_path).read_bytes() == b"fake-audio-bytes"
    finally:
        shutil.rmtree(workspace, ignore_errors=True)


def test_搬移同盘_仍走原子replace(scene: _Scene, monkeypatch: pytest.MonkeyPatch) -> None:
    """同盘不许退化：搬移那一跳仍是 `os.replace`（原子性不变），copy 只留给跨盘。

    判据两条：① `shutil.copy2` 换成当场判红的桩——真跑了它这条就红；
    ② `os.replace` 记一笔，确认搬移是它（用临时目录里那个源路径认）。
    """
    tools = _install(monkeypatch, _FakeTools())
    calls: list[tuple[str, str]] = []
    real_replace = os.replace

    def recording_replace(src: Any, dst: Any) -> None:
        calls.append((str(src), str(dst)))
        real_replace(src, dst)

    monkeypatch.setattr(voice_isolation.os, "replace", recording_replace)
    monkeypatch.setattr(
        voice_isolation.shutil, "copy2", lambda *args, **kwargs: pytest.fail("同盘不该走 copy")
    )

    response = scene.post(
        VOICE_ISOLATION_ROUTE,
        {"audio_path": AUDIO, "filename": "vocals", "source_node_id": SOURCE_NODE_ID},
    )
    assert response.status_code == 201, response.text
    tmp_source = tools.last_ffmpeg[-1]
    expected_target = str(scene.workspace / MEDIA_EDIT_OUTPUT_SUBDIR / "vocals.mp3")
    assert (tmp_source, expected_target) in calls


def test_临时目录名_前缀不是后缀(scene: _Scene, monkeypatch: pytest.MonkeyPatch) -> None:
    """★ `mkdtemp` 的第一个**位置**形参是 `suffix` ⇒ 真机上是
    `tmpXXXXXXXXvoice-iso-` 这种怪名；常量 `VOICE_ISOLATION_TMP_PREFIX` 是**前缀**语义。

    位置传参会把常量喂给 `suffix`（Python 签名 `(suffix=None, prefix=None, dir=None)`）——
    这条把两半都钉住：调用形状（kwargs 走 prefix）与真名（以 `voice-iso-` 开头）。
    """
    tools = _install(monkeypatch, _FakeTools())
    seen: list[dict[str, Any]] = []
    real_mkdtemp = tempfile.mkdtemp

    def spy(*args: Any, **kwargs: Any) -> str:
        seen.append({"args": args, "kwargs": dict(kwargs)})
        return real_mkdtemp(*args, **kwargs)

    monkeypatch.setattr(voice_isolation.tempfile, "mkdtemp", spy)

    response = scene.post(
        VOICE_ISOLATION_ROUTE,
        {"audio_path": AUDIO, "filename": "vocals", "source_node_id": SOURCE_NODE_ID},
    )
    assert response.status_code == 201, response.text
    assert seen, "没看到 mkdtemp 那一跳"
    assert seen[0]["args"] == (), "位置传参＝喂给 suffix（那就是怪名的来路）"
    assert seen[0]["kwargs"].get("prefix") == VOICE_ISOLATION_TMP_PREFIX
    name = Path(tools.last_ffmpeg[-1]).parent.name
    assert name.startswith(VOICE_ISOLATION_TMP_PREFIX), name


def test_没接住的OSError_500走maps_不吐本机路径(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """★ `OSError`（跨盘搬移那种）已由路由的 `except OSError` 收下 ⇒ `_map_error`：
    **异常消息（含本机绝对路径）**只进日志，对外回通用句。

    判据：体＝`{VOICE_ISOLATION_FAILED_CODE, "服务器内部错误"}`；路径一个字
    不出来；真句只进日志（`src/server/routers/voice_isolation.py` 的 `_map_error`）。
    """
    leaky = OSError(
        "[WinError 17] 系统无法将文件移到不同的磁盘驱动器。: "
        f"'{scene.workspace}\\x.mp3' -> 'D:\\ws\\y.mp3'"
    )

    async def exploding(*args: Any, **kwargs: Any) -> str:
        raise leaky

    monkeypatch.setattr(voice_isolation, "isolate_voice", exploding)
    with caplog.at_level("ERROR", logger="server.routers.voice_isolation"):
        response = scene.post(
            VOICE_ISOLATION_ROUTE,
            {"audio_path": AUDIO, "filename": "vocals", "source_node_id": SOURCE_NODE_ID},
        )

    assert response.status_code == 500
    assert response.json() == {
        "code": VOICE_ISOLATION_FAILED_CODE,
        "message": INTERNAL_SERVER_ERROR_MESSAGE,
    }
    assert "WinError 17" not in response.text
    assert str(scene.workspace) not in response.text, "本机绝对路径漏出去了"
    assert any("WinError 17" in record.getMessage() for record in caplog.records), "真句该进日志"


def test_隔离搬移失败_不留空占位(scene: _Scene, monkeypatch: pytest.MonkeyPatch) -> None:
    """★ 搬移失败 ⇒ `generate_output_path` 抢名时落的 **0 字节占位件**
    不许留在 `output_files/media_edit/`（失败路径曾留下 0 字节占位件）。"""
    _install(monkeypatch, _FakeTools())
    real_replace = os.replace

    def failing_replace(src: Any, dst: Any) -> None:
        if Path(str(src)).name == "separated.mp3":  # 只拦搬移那一跳，别碰库自己的写
            raise OSError(errno.EACCES, "locked")
        real_replace(src, dst)

    monkeypatch.setattr(voice_isolation.os, "replace", failing_replace)

    response = scene.post(
        VOICE_ISOLATION_ROUTE,
        {"audio_path": AUDIO, "filename": "vocals", "source_node_id": SOURCE_NODE_ID},
    )
    assert response.status_code == 500, response.text
    leftovers = sorted(p.name for p in (scene.workspace / MEDIA_EDIT_OUTPUT_SUBDIR).glob("vocals*"))
    assert leftovers == [], f"失败路径留了占位件：{leftovers}"
