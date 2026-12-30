r"""平台 ASR 两处未覆盖边界：`video_path` **真 ffmpeg 抽音**、`record_asset` **真登记**。

## 为什么还要这一件（既有两件各自缺了一半）

| 既有件 | 钉住了什么 | 缺的那一格 |
|---|---|---|
| `tests/canvas/test_asr_cloud_platform.py` | 适配器单测：`video_path` 分支的**命令参数**（`extract_asr_audio` 是替身） | 抽音**真的跑了 ffmpeg**、产物真的是 16k/mono WAV |
| `tests/seam/test_asr_provider_route_selection.py` | 真 `create_app` ＋ 平台 `MockTransport`：**音频**输入的路由选轨 | `is_video=True` 这条路；`record_asset` 的真登记 |
| `tests/server/test_media_edit_routes.py` | F-14/F-15 的 201/in-band 形状、SRT 落点（转写器与 ffmpeg 都是替身） | 平台轨 ＋ 真 ffmpeg ＋ 真 vault 三者一起跑 |

所以本文件只补**接缝**：真路由 → 真 `PlatformAsrTranscriber` → 真 ffmpeg → `MockTransport`；
以及真路由 → 真 `MediaAssetRecorder` → 真 `<ws>/.stardust/index.sqlite` ＋ 真 `canvas.json`。

## 路由事实（先读源码，别按任务口述猜）

`src/server/routers/media_edit.py` 的三张 DTO 白名单**不是同一组键**：

- `ASR_FIELDS`（`POST /api/edit/asr`，F-05）只有 `audio_path` / `language` / `total_duration`
  ——**没有 `video_path`**；多带这个键 ⇒ 400 `property video_path should not exist`。
- `ASR_MEDIAKIT_FIELDS`（F-14）与 `ASR_WHISPER_FIELDS`（F-15）才有 `video_path`。
- 只有 F-14 带 `language`；F-14/F-15 的 `video_path` 会让服务层传 `AsrJob(is_video=True)`，
  平台适配器**只有这一支**会调 `extract_asr_audio`。

⇒ 本文件的视频格走 **F-14**（要验 `language` 请求头，F-15 没有这一键）；F-05 对
`video_path` 的拒绝单列一格**钉真行为**（任务口述"`POST /api/edit/asr` 传 `video_path`"
与源码不符，以源码为准）。

## 三张网（零真网）

| 网 | 做法 | 证明什么 |
|---|---|---|
| 平台 | 真 `PlatformAsrTranscriber` ＋ 注入 `httpx.MockTransport`（假 key、假域名） | 路径／头／multipart 体／**恰 1 次** |
| 本地轨 | `LocalAsrTranscriber` 换成**哨兵**（一构造就炸） | 没有静默回落 |
| 外部工具 | `FFMPEG_PATH` 指向**系统 ffmpeg**（`shutil.which`）；测试视频用 lavfi 现场生成 | 抽音不是替身 |

真库：`create_app` 会在 `<ws>/.stardust/index.sqlite` 开真 SQLite（初始迁移）；本文件用**独立
`sqlite3` 连接**回读，证明行真的落在盘上，不是只活在服务对象里。

## 判据（逐格）

1. **视频抽音**：F-14 `video_path` ⇒ 201 `{ok,path,duration}`；平台恰 1 次，multipart 的
   `file` 是 `audio.wav`，RIFF/WAVE、PCM、**1 声道 / 16 kHz / 16-bit**，时长≈视频（±0.2s），
   `language` 在**请求头**；本地轨 0 构造。
2. **登记**：F-14 `record_asset:true` ⇒ SRT 在 `output_files/media_edit/`；`assets` 行
   （`path`/`name`/`status`/`metadata.__type`）＋ `asset_dependencies` 行（父＝真输入资产 id、
   `role=source`、`input_index=0`）＋ `canvas.json` 的 `file` 节点（`assetId` 指回该行）三样
   一致；平台仍恰 1 次。
3. **负向**：无音轨 / 坏文件 ⇒ 既有 in-band 形状（HTTP 201 ＋ `{ok:false,error,error_code}`），
   平台 **0 请求**、本地轨 0 构造、盘上零 SRT。
4. **F-05 不吃 `video_path`** ⇒ 400 白名单句，平台 0 请求、转写器 0 构造。
5. **F-15 视频路径**：`asr-whisper` ＋ `video_path` ⇒ 201 `{ok,path,duration}`（`duration`
   来自 **ffprobe 探输入**）；平台恰 1 次，multipart 同样是 16k/mono WAV，**无
   `language` 头**（F-15 的 DTO 没有这一键）。
6. **`record_asset` 省略**：源码判据是 `is not False` ⇒ **默认登记**；资产行/画布节点
   与显式 `true` 同形。

## 不证明

- 不证明真实平台的识别质量／500s 与 50MB 闸（那是上游）；
- 不证明 ffmpeg 在别的机器上的版本差异（本文件用本机系统 ffmpeg/ffprobe，fixture 会
  断言两者都可用）；
- 不证明 F-15 的失败面（in-band 201 那一格；本文件只跑它的成功路径）；
- 不证明 `source_node_id` 的占位卡清理（本文件不传它，空画布上只多出产物节点）。
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import struct
import subprocess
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
    PLATFORM_ASR_CHANNELS,
    PLATFORM_ASR_MODEL,
    PLATFORM_ASR_PATH,
    PLATFORM_ASR_RESPONSE_FORMAT,
    PLATFORM_ASR_SAMPLE_RATE,
)
from canvas.asr_transcriber import ENV_ASR_PROVIDER, TRACK_PLATFORM
from canvas.media_asset_record import MEDIA_EDIT_OUTPUT_SUBDIR
from server.app import create_app
from server.routers.media_edit import (
    ASR_MEDIAKIT_ROUTE,
    ASR_ROUTE,
    ASR_WHISPER_ROUTE,
    BACKEND_ERROR_CODE,
    INVALID_REQUEST_CODE,
    SUBTITLE_INTERMEDIATES_SUBDIR,
)

# ── 常量（不许魔法串）──────────────────────────────────────────────────

PLATFORM_HOST: Final = "platform.example.test"
PLATFORM_API_KEY: Final = "sk-asr-video-seam-test"

VIDEO_REL: Final = "media/clip.mp4"
NO_AUDIO_REL: Final = "media/silent.mp4"
CORRUPT_REL: Final = "media/broken.mp4"
AUDIO_REL: Final = "media/tone.wav"

# 现场生成的视频：1.5 秒、小尺寸、10fps（够 ffmpeg 认出真视频，又足够快）。
VIDEO_SECONDS: Final = 1.5
VIDEO_SIZE: Final = "160x120"
VIDEO_FPS: Final = "10"
TONE_FREQUENCY_HZ: Final = 440
VIDEO_TIME_TOLERANCE_SECONDS: Final = 0.2
FFMPEG_TEST_TIMEOUT_SECONDS: Final = 60

# 输入音频（与既有 seam 件同口径：16 kHz 单声道 16-bit PCM 静音）。
WAV_SAMPLE_RATE_HZ: Final = 16_000
WAV_CHANNELS: Final = 1
WAV_BITS_PER_SAMPLE: Final = 16
WAV_SECONDS: Final = 0.25
WAV_MAGIC: Final = b"RIFF"
WAVE_MAGIC: Final = b"WAVE"
PCM_FORMAT: Final = 1
WAV_HEADER_BYTES: Final = 44
WAV_FMT_CHUNK_MIN_BYTES: Final = 16
CHUNK_HEADER_BYTES: Final = 8
CHUNK_ALIGNMENT_BYTES: Final = 2

SRT_FILENAME: Final = "clip-asr"
WHISPER_SRT_FILENAME: Final = "clip-whisper"
ASR_LANGUAGE: Final = "zh"

PLATFORM_FILE_NAME: Final = "audio.wav"
PLATFORM_FILE_MIME: Final = b"audio/wav"
AUDIO_FILE_NAME: Final = "tone.wav"
NO_AUDIO_TRACK_MESSAGE: Final = "视频无音轨"
EXTRACTION_FAILED_PREFIX: Final = "音频抽取失败：ffmpeg 退出码"
CORRUPT_VIDEO_STDERR_FRAGMENTS: Final = (
    "Invalid data",
    "moov atom not found",
)

# 官方 `verbose_json` 形状（与既有 seam 件同形）。
PLATFORM_REPLY: Final = {
    "text": "平台转写原文。第二句。",
    "duration": 3.5,
    "n_speakers": 2,
    "segments": [
        {"id": 0, "start": 0.0, "end": 1.5, "speaker": "S1", "text": "平台转写原文。"},
        {"id": 1, "start": 1.5, "end": 3.5, "speaker": "S2", "text": "第二句。"},
    ],
}

# 测试 app 收尾别落进真机目录（与 `tests/seam/test_asr_provider_route_selection.py` 同口径）。
ENV_STARDUST_DATA_DIR: Final = "STARDUST_DATA_DIR"
ENV_STARDUST_ASSET_CENTER_DIR: Final = "STARDUST_ASSET_CENTER_DIR"
ENV_STARDUST_WORKSPACE_INSTANCE_ID: Final = "STARDUST_WORKSPACE_INSTANCE_ID"
ENV_STARDUST_WORKSPACE_GENERATION: Final = "STARDUST_WORKSPACE_GENERATION"
ENV_FFMPEG_PATH: Final = "FFMPEG_PATH"
ENV_FFPROBE_PATH: Final = "FFPROBE_PATH"

WORKSPACE_ASSET_INDEX_REL: Final = ".stardust/index.sqlite"
ASSET_STATUS_ACTIVE: Final = "active"
ASSET_TYPE_FILE: Final = "file"
ASSET_ROLE_SOURCE: Final = "source"
SRT_MIME_TYPE: Final = "application/octet-stream"
CANVAS_MODE_WORKFLOW: Final = "workflow"

SELECT_ASSET_SQL: Final = (
    "SELECT id, path, status, name, mime_type, metadata"
    " FROM assets WHERE path = ?"
)
SELECT_DEPENDENCIES_SQL: Final = (
    "SELECT child_id, parent_id, role, input_index, operation, metadata"
    " FROM asset_dependencies WHERE child_id = ?"
)
SELECT_ROLE_DEF_SQL: Final = "SELECT 1 FROM asset_role_defs WHERE role = ?"


# ── 真 ffmpeg 与现场素材 ────────────────────────────────────────────────


def _system_ffmpeg() -> str:
    """系统 PATH 上的 ffmpeg（本文件**不用替身**）。

    Why 不用 `vendor/ffmpeg` 那份：任务口径是"系统已装的 ffmpeg"，
    `FFMPEG_PATH` 又是产品 `configured_path` 的第一档 ⇒ 把它指过去，**被测代码与
    fixture 用的是同一个二进制**，不会出现"测试用 A 版、产品用 B 版"的分叉。
    """
    executable = shutil.which("ffmpeg")
    if executable is None:
        pytest.fail(
            "系统 ffmpeg 不在 PATH：本件要求真 ffmpeg 抽音（装好后重跑；"
            "不以替身/跳过冒充已覆盖）"
        )
    return executable


def _system_ffprobe() -> str:
    """系统 PATH 上的 ffprobe（F-15 的 `duration` 来自探输入，不是替身）。"""
    executable = shutil.which("ffprobe")
    if executable is None:
        pytest.fail(
            "系统 ffprobe 不在 PATH：F-15 的 duration 要真探输入"
            "（装好后重跑；不以替身/跳过冒充已覆盖）"
        )
    return executable


def _run_ffmpeg(arguments: list[str]) -> None:
    """跑一次真 ffmpeg；非零退出**当场带着 stderr 失败**（fixture 自己的错要响亮）。"""
    result = subprocess.run(
        [_system_ffmpeg(), "-hide_banner", "-loglevel", "error", *arguments],
        capture_output=True,
        timeout=FFMPEG_TEST_TIMEOUT_SECONDS,
        check=False,
    )
    assert result.returncode == 0, (
        "fixture ffmpeg 失败："
        + result.stderr.decode("utf-8", errors="replace")
    )


def _write_video_with_audio(path: Path) -> None:
    """lavfi 现场生成一段**带音轨**的真 mp4（不读任何外部样本）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            f"color=c=black:s={VIDEO_SIZE}:r={VIDEO_FPS}:d={VIDEO_SECONDS}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={TONE_FREQUENCY_HZ}:sample_rate=44100"
            f":duration={VIDEO_SECONDS}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            "-y",
            str(path),
        ]
    )


def _write_video_without_audio(path: Path) -> None:
    """lavfi 现场生成一段**无音轨**的真 mp4（负向第一格）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            f"color=c=black:s={VIDEO_SIZE}:r={VIDEO_FPS}:d={VIDEO_SECONDS}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-y",
            str(path),
        ]
    )


def _write_wav(path: Path) -> None:
    """写一个**真 WAV**（RIFF/WAVE/fmt/data，16 kHz 单声道 16-bit PCM 静音）。"""
    frame_count = int(WAV_SAMPLE_RATE_HZ * WAV_SECONDS)
    block_align = WAV_CHANNELS * WAV_BITS_PER_SAMPLE // 8
    byte_rate = WAV_SAMPLE_RATE_HZ * block_align
    data = b"\x00\x00" * frame_count * WAV_CHANNELS
    header = b"".join(
        (
            WAV_MAGIC,
            struct.pack("<I", WAV_HEADER_BYTES - CHUNK_HEADER_BYTES + len(data)),
            WAVE_MAGIC,
            b"fmt ",
            struct.pack(
                "<IHHIIHH",
                WAV_FMT_CHUNK_MIN_BYTES,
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
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + data)


# ── 平台探针：记录每一跳并注入 MockTransport ────────────────────────────


class _HttpLedger:
    """假平台：按路径回体，并把每一跳（方法/URL/头/体）完整记下。"""

    def __init__(self, replies: dict[str, httpx.Response]) -> None:
        self.replies = dict(replies)
        self.calls: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        reply = self.replies.get(request.url.path)
        if reply is None:
            # 走到表里没有的路径 = 端点漂了；回 404 让失败带出来，calls 里留证据。
            return httpx.Response(
                404, json={"error": f"unexpected path {request.url.path}"}
            )
        return reply


@dataclass
class _TrackProbe:
    """一条轨的构造探针：`selections` 非空 = 选轨真的选中了它。"""

    class_name: str
    instances: list[Any] = field(default_factory=list)
    selections: list[str] = field(default_factory=list)


def _install_platform(
    monkeypatch: pytest.MonkeyPatch, *, ledger: _HttpLedger
) -> _TrackProbe:
    """把平台轨换成工厂：记下"被选中"，并给真适配器注入 `MockTransport`。"""
    original = platform_module.PlatformAsrTranscriber
    probe = _TrackProbe(class_name="PlatformAsrTranscriber")

    def factory(*args: Any, **kwargs: Any) -> Any:
        probe.selections.append("PlatformAsrTranscriber")
        kwargs.setdefault(
            "http", httpx.AsyncClient(transport=httpx.MockTransport(ledger))
        )
        instance = original(*args, **kwargs)
        probe.instances.append(instance)
        return instance

    monkeypatch.setattr(platform_module, "PlatformAsrTranscriber", factory)
    return probe


def _install_local_sentinel(monkeypatch: pytest.MonkeyPatch) -> _TrackProbe:
    """本地轨哨兵：一被构造就炸（它的最早可观测点就是构造）。"""
    probe = _TrackProbe(class_name="LocalAsrTranscriber")

    def factory(*args: Any, **kwargs: Any) -> Any:
        probe.selections.append("LocalAsrTranscriber")
        raise AssertionError(
            "LocalAsrTranscriber 不该被构造：ASR_PROVIDER=platform 选错轨或发生了回落"
        )

    monkeypatch.setattr(local_module, "LocalAsrTranscriber", factory)
    return probe


def _set_platform_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_ASR_PROVIDER, TRACK_PLATFORM)
    monkeypatch.setenv(ENV_ASR_CLOUD_BASE_URL, f"https://{PLATFORM_HOST}")
    monkeypatch.setenv(ENV_ASR_CLOUD_API_KEY, PLATFORM_API_KEY)


def _platform_replies() -> dict[str, httpx.Response]:
    return {PLATFORM_ASR_PATH: httpx.Response(200, json=PLATFORM_REPLY)}


def _assert_window_empty(*, ledger: _HttpLedger, probes: tuple[_TrackProbe, ...]) -> None:
    """窗口先证：发请求**之前**，上游与所有轨的计数必须是 0。

    Why 单列一格：探针没装上时，"0 次"与"没测"无法区分。
    """
    assert ledger.calls == []
    for probe in probes:
        assert probe.selections == [], f"{probe.class_name} 在发请求前就被选中了"


# ── 工作区与真 app ──────────────────────────────────────────────────────


class _Scene:
    """一个真工作区 ＋ 真 `create_app` ＋ 真 SQLite 的读口。"""

    def __init__(self, workspace: Path, app: Any) -> None:
        self.workspace = workspace
        self.app = app

    def post(self, route: str, payload: dict[str, Any]) -> Any:
        with TestClient(self.app) as client:
            return client.post(route, json=payload)

    def canvas(self) -> dict[str, Any]:
        return json.loads(
            (self.workspace / "canvas.json").read_text(encoding="utf-8")
        )

    def srt_files(self) -> list[Path]:
        return sorted(self.workspace.rglob("*.srt"))

    def db_rows(self, sql: str, parameters: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        """独立连接回读真 SQLite（证明行在盘上，不是只在服务对象里）。"""
        index_path = self.workspace / WORKSPACE_ASSET_INDEX_REL
        assert index_path.is_file(), f"资产索引库不存在：{index_path}"
        connection = sqlite3.connect(str(index_path), timeout=5)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA busy_timeout = 5000")
            return [dict(row) for row in connection.execute(sql, parameters).fetchall()]
        finally:
            connection.close()


@pytest.fixture
def scene(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Scene:
    """真工作区 ＋ **真 `create_app`**（路由由 `server/app.py` 自己挂）。

    `FFMPEG_PATH` / `FFPROBE_PATH` 指到系统那两个：产品抽音/探时长与 fixture 生成素材用
    **同一套二进制**。
    """
    monkeypatch.setenv(ENV_STARDUST_DATA_DIR, str(tmp_path / "hub"))
    monkeypatch.setenv(ENV_STARDUST_ASSET_CENTER_DIR, str(tmp_path / "asset-center"))
    monkeypatch.delenv(ENV_STARDUST_WORKSPACE_INSTANCE_ID, raising=False)
    monkeypatch.delenv(ENV_STARDUST_WORKSPACE_GENERATION, raising=False)
    monkeypatch.setenv(ENV_FFMPEG_PATH, _system_ffmpeg())
    monkeypatch.setenv(ENV_FFPROBE_PATH, _system_ffprobe())

    workspace = tmp_path / "ws"
    (workspace / "media").mkdir(parents=True)
    canvas_path = workspace / "canvas.json"
    canvas_path.write_text(
        json.dumps(
            {"version": 1, "mode": CANVAS_MODE_WORKFLOW, "nodes": [], "edges": []},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return _Scene(workspace, create_app(canvas_path))


# ── 请求/文件形状的判据 ─────────────────────────────────────────────────


def _assert_platform_multipart(
    request: httpx.Request, *, language: str | None
) -> None:
    """平台请求的逐格判据（路径／Bearer／语言头／multipart 字段）。"""
    assert request.method == "POST"
    assert request.url.host == PLATFORM_HOST
    assert request.url.path == PLATFORM_ASR_PATH
    assert request.headers["authorization"] == f"Bearer {PLATFORM_API_KEY}"
    assert "token" not in request.headers  # 平台没有 Stardust 的 token 头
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


def _multipart_file_part(request: httpx.Request) -> tuple[str, bytes]:
    """从 multipart 体里取出 `name="file"` 那一份：`(filename, bytes)`。

    Why 手拆边界：本文件要检查的就是**文件本体**（WAV 头/采样率/时长），
    只查"体里出现过 RIFF"证明不了它是这一段音频。
    """
    content_type = request.headers["content-type"]
    boundary = content_type.split("boundary=", 1)[1].encode("ascii")
    for chunk in request.content.split(b"--" + boundary):
        if b'name="file"' not in chunk:
            continue
        header, separator, payload = chunk.partition(b"\r\n\r\n")
        assert separator, "multipart 文件段缺头体分隔"
        match = re.search(rb'filename="([^"]*)"', header)
        assert match is not None, f"文件段没有 filename：{header!r}"
        assert PLATFORM_FILE_MIME in header
        if payload.endswith(b"\r\n"):
            payload = payload[:-2]
        return match.group(1).decode("utf-8"), payload
    raise AssertionError("multipart 体里没有 name=\"file\" 的段")


@dataclass(frozen=True)
class _WavFacts:
    channels: int
    sample_rate: int
    bits_per_sample: int
    duration_seconds: float


def _wav_facts(data: bytes) -> _WavFacts:
    """解析 WAV 的 `fmt ` / `data` 块（ffmpeg 会插一个 LIST 块，**按块走**别假设 44 字节）。

    判据从**文件本体**读：声道数、采样率、位深、时长——这正是"16k/mono"与
    "时长≈视频"两条要求的直接读数。
    """
    assert data[:4] == WAV_MAGIC, f"不是 RIFF：{data[:12]!r}"
    assert data[8:12] == WAVE_MAGIC, f"不是 WAVE：{data[:12]!r}"
    fmt: tuple[int, int, int, int] | None = None
    data_size: int | None = None
    position = CHUNK_HEADER_BYTES + len(WAV_MAGIC)  # RIFF 头之后
    while position + CHUNK_HEADER_BYTES <= len(data):
        chunk_id = data[position : position + 4]
        chunk_size = int.from_bytes(
            data[position + 4 : position + 8], "little"
        )
        if chunk_id == b"fmt ":
            assert chunk_size >= WAV_FMT_CHUNK_MIN_BYTES
            (
                audio_format,
                channels,
                sample_rate,
                byte_rate,
                _block_align,
                bits_per_sample,
            ) = struct.unpack(
                "<HHIIHH",
                data[position + CHUNK_HEADER_BYTES : position + 24],
            )
            assert audio_format == PCM_FORMAT, f"不是 PCM：{audio_format}"
            fmt = (channels, sample_rate, byte_rate, bits_per_sample)
        elif chunk_id == b"data":
            data_size = chunk_size
        position += (
            CHUNK_HEADER_BYTES + chunk_size + (chunk_size % CHUNK_ALIGNMENT_BYTES)
        )
    assert fmt is not None, "WAV 没有 fmt 块"
    assert data_size is not None, "WAV 没有 data 块"
    channels, sample_rate, byte_rate, bits_per_sample = fmt
    return _WavFacts(
        channels=channels,
        sample_rate=sample_rate,
        bits_per_sample=bits_per_sample,
        duration_seconds=data_size / byte_rate,
    )


def _assert_no_srt_written(scene: _Scene) -> None:
    assert scene.srt_files() == [], f"失败格不该落 SRT：{scene.srt_files()}"


def _assert_registered_artifacts(
    scene: _Scene,
    *,
    expected_path: str,
    source_asset_id: str,
    srt_filename: str,
) -> dict[str, Any]:
    """登记三件的真形状：`assets` 行 ＋ 依赖行 ＋ 画布节点。

    显式 `record_asset:true` 与**省略**（`is not False` 默认登记）两格共用这一份判据，
    免得同一形状在两处各写一遍、日后只改一处。
    """
    # ② 真 SQLite：资产行（按源码真形状：type 存在 metadata.__type）。
    asset_rows = scene.db_rows(SELECT_ASSET_SQL, (expected_path,))
    assert len(asset_rows) == 1, f"资产行数不对：{asset_rows}"
    asset = asset_rows[0]
    assert asset["name"] == srt_filename
    assert asset["status"] == ASSET_STATUS_ACTIVE
    assert asset["mime_type"] == SRT_MIME_TYPE
    metadata = json.loads(asset["metadata"])
    assert metadata["__type"] == ASSET_TYPE_FILE
    assert metadata["prompt"] == ""
    assert metadata["model"] == ""
    assert metadata["description"] == ""
    assert metadata["time"].endswith("Z")

    # ③ 依赖行：子＝SRT 资产，父＝**真输入资产 id**，role/input_index 精确匹配。
    dependency_rows = scene.db_rows(SELECT_DEPENDENCIES_SQL, (asset["id"],))
    assert len(dependency_rows) == 1, f"依赖行数不对：{dependency_rows}"
    dependency = dependency_rows[0]
    assert dependency["parent_id"] == source_asset_id
    assert dependency["role"] == ASSET_ROLE_SOURCE
    assert dependency["input_index"] == 0
    assert dependency["operation"] is None
    assert dependency["metadata"] is None
    # 角色播种行也在（FK 的硬前置）。
    assert scene.db_rows(SELECT_ROLE_DEF_SQL, (ASSET_ROLE_SOURCE,)) == [
        {"1": 1}
    ]

    # ④ 真 canvas.json：一张 file 节点，assetId 指回那一行。
    canvas = scene.canvas()
    nodes = [
        node for node in canvas["nodes"] if node.get("assetId") == asset["id"]
    ]
    assert len(nodes) == 1, f"画布上该资产节点数不对：{nodes}"
    node = nodes[0]
    assert node["type"] == ASSET_TYPE_FILE
    assert node["data"] == {"name": srt_filename, "path": expected_path}
    assert len(canvas["nodes"]) == 1, "空画布上只该多出这一张产物节点"
    return asset


# ── ① 视频路径：真 ffmpeg 抽音 → 平台收到 16k/mono WAV ──────────────────


def test_视频路径_真ffmpeg抽音_平台收到16k单声道wav(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F-14 `video_path` ⇒ 适配器跑真 ffmpeg，multipart 里是归一后的 WAV。

    ★ 为什么走 F-14 而不是 F-05：`ASR_FIELDS` 里没有 `video_path`（见模块头）。
    """
    _write_video_with_audio(scene.workspace / VIDEO_REL)
    ledger = _HttpLedger(_platform_replies())
    platform_probe = _install_platform(monkeypatch, ledger=ledger)
    local_probe = _install_local_sentinel(monkeypatch)
    _set_platform_provider(monkeypatch)

    _assert_window_empty(
        ledger=ledger, probes=(platform_probe, local_probe)
    )

    response = scene.post(
        ASR_MEDIAKIT_ROUTE,
        {
            "video_path": VIDEO_REL,
            "language": ASR_LANGUAGE,
            "filename": SRT_FILENAME,
            "record_asset": False,
        },
    )

    assert response.status_code == 201
    expected_path = f"{SUBTITLE_INTERMEDIATES_SUBDIR}/{SRT_FILENAME}.srt"
    assert response.json() == {
        "ok": True,
        "path": expected_path,
        "duration": PLATFORM_REPLY["duration"],
    }
    srt = (scene.workspace / expected_path).read_text(encoding="utf-8")
    assert "平台转写原文。" in srt
    assert "第二句。" in srt

    # 后断：恰 1 次平台；本地轨 0 构造。
    assert platform_probe.selections == ["PlatformAsrTranscriber"]
    assert local_probe.selections == []
    assert len(ledger.calls) == 1
    request = ledger.calls[0]
    _assert_platform_multipart(request, language=ASR_LANGUAGE)

    filename, payload = _multipart_file_part(request)
    assert filename == PLATFORM_FILE_NAME
    facts = _wav_facts(payload)
    assert str(facts.channels) == PLATFORM_ASR_CHANNELS
    assert str(facts.sample_rate) == PLATFORM_ASR_SAMPLE_RATE
    assert facts.bits_per_sample == WAV_BITS_PER_SAMPLE
    # 时长≈视频时长（抽音不是空文件/占位字节）。
    assert (
        abs(facts.duration_seconds - VIDEO_SECONDS)
        <= VIDEO_TIME_TOLERANCE_SECONDS
    ), f"抽音时长 {facts.duration_seconds:.3f}s 与视频 {VIDEO_SECONDS}s 差得太多"


# ── ①b F-15 视频路径：同一抽音，但 DTO 无 language ──────────────────────


def test_F15视频路径_真ffmpeg抽音_无language头(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F-15 `video_path` ⇒ 同一段 16k/mono WAV；平台请求**没有 `language` 头**。

    ★ F-15 的 DTO 没有 `language` 这一键（`ASR_WHISPER_FIELDS`），服务层硬编码空串
    ⇒ 适配器 `_language_header("")` 回 `None` ⇒ 请求头不写。回体的 `duration` 来自
    **ffprobe 探输入**（不是平台回体），所以这一格用真 ffprobe。
    """
    _write_video_with_audio(scene.workspace / VIDEO_REL)
    ledger = _HttpLedger(_platform_replies())
    platform_probe = _install_platform(monkeypatch, ledger=ledger)
    local_probe = _install_local_sentinel(monkeypatch)
    _set_platform_provider(monkeypatch)

    _assert_window_empty(
        ledger=ledger, probes=(platform_probe, local_probe)
    )

    response = scene.post(
        ASR_WHISPER_ROUTE,
        {
            "video_path": VIDEO_REL,
            "filename": WHISPER_SRT_FILENAME,
            "record_asset": False,
        },
    )

    assert response.status_code == 201
    expected_path = (
        f"{SUBTITLE_INTERMEDIATES_SUBDIR}/{WHISPER_SRT_FILENAME}.srt"
    )
    body = response.json()
    assert body["ok"] is True
    assert body["path"] == expected_path
    # `duration` 来自探输入 ⇒ 真视频的 1.5s（平台假回体的 3.5 不在这条路上）。
    assert abs(body["duration"] - VIDEO_SECONDS) <= VIDEO_TIME_TOLERANCE_SECONDS
    srt = (scene.workspace / expected_path).read_text(encoding="utf-8")
    assert "平台转写原文。" in srt
    assert "第二句。" in srt

    assert platform_probe.selections == ["PlatformAsrTranscriber"]
    assert local_probe.selections == []
    assert len(ledger.calls) == 1
    request = ledger.calls[0]
    _assert_platform_multipart(request, language=None)  # ★ 无 language 头
    filename, payload = _multipart_file_part(request)
    assert filename == PLATFORM_FILE_NAME
    facts = _wav_facts(payload)
    assert str(facts.channels) == PLATFORM_ASR_CHANNELS
    assert str(facts.sample_rate) == PLATFORM_ASR_SAMPLE_RATE
    assert facts.bits_per_sample == WAV_BITS_PER_SAMPLE
    assert (
        abs(facts.duration_seconds - VIDEO_SECONDS)
        <= VIDEO_TIME_TOLERANCE_SECONDS
    )


# ── ② record_asset:true：真 SQLite 资产行 ＋ 依赖行 ＋ 画布节点 ──────────


def test_record_asset_true_资产依赖与画布节点真落库(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F-14 `record_asset:true` ⇒ 三件（资产行／依赖行／画布节点）与回体一致。

    输入音频先经**真入册路径**（`vault.enroll_asset`）进库，依赖边才能解析出
    `parent_id`（否则落成 `parent_id=NULL` 的悬空边——那也是源码的真形状，但不是
    本格要钉的"接线成功"）。
    """
    _write_wav(scene.workspace / AUDIO_REL)
    enroll = scene.app.state.canvas_service.vault.enroll_asset(
        str(scene.workspace / AUDIO_REL)
    )
    assert enroll.kind == "enrolled", f"输入音频没入册：{enroll!r}"
    source_row = dict(enroll.record)

    ledger = _HttpLedger(_platform_replies())
    platform_probe = _install_platform(monkeypatch, ledger=ledger)
    local_probe = _install_local_sentinel(monkeypatch)
    _set_platform_provider(monkeypatch)

    _assert_window_empty(
        ledger=ledger, probes=(platform_probe, local_probe)
    )

    response = scene.post(
        ASR_MEDIAKIT_ROUTE,
        {
            "audio_path": AUDIO_REL,
            "language": "en",
            "filename": SRT_FILENAME,
            "record_asset": True,
        },
    )

    assert response.status_code == 201
    expected_path = f"{MEDIA_EDIT_OUTPUT_SUBDIR}/{SRT_FILENAME}.srt"
    assert response.json() == {
        "ok": True,
        "path": expected_path,
        "duration": PLATFORM_REPLY["duration"],
    }

    # ① 盘上产物：SRT 真写出（与回体 same path）。
    srt_path = scene.workspace / expected_path
    assert srt_path.is_file()
    srt = srt_path.read_text(encoding="utf-8")
    assert "平台转写原文。" in srt and "第二句。" in srt

    # ②③④ 登记三件：资产行／依赖行／画布节点（与缺省登记那一格共用同一份判据）。
    _assert_registered_artifacts(
        scene,
        expected_path=expected_path,
        source_asset_id=source_row["id"],
        srt_filename=f"{SRT_FILENAME}.srt",
    )

    # ⑤ 平台仍恰 1 次；上传字节与盘上输入文件相等（音频输入不转码）。
    assert platform_probe.selections == ["PlatformAsrTranscriber"]
    assert local_probe.selections == []
    assert len(ledger.calls) == 1
    _assert_platform_multipart(ledger.calls[0], language="en")
    filename, payload = _multipart_file_part(ledger.calls[0])
    assert filename == AUDIO_FILE_NAME
    assert payload == (scene.workspace / AUDIO_REL).read_bytes()


def test_record_asset省略_按is_not_False默认登记(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """不传 `record_asset` ⇒ 源码 `should_record = record_asset is not False` ⇒ **登记**。

    Why 单列：`None` 与 `false` 在这条路由上**不是同一格**——漏传时 SRT 落
    `output_files/media_edit/` 且三件登记全在（与显式 `true` 同形）。
    """
    _write_wav(scene.workspace / AUDIO_REL)
    enroll = scene.app.state.canvas_service.vault.enroll_asset(
        str(scene.workspace / AUDIO_REL)
    )
    assert enroll.kind == "enrolled", f"输入音频没入册：{enroll!r}"
    source_row = dict(enroll.record)

    ledger = _HttpLedger(_platform_replies())
    platform_probe = _install_platform(monkeypatch, ledger=ledger)
    local_probe = _install_local_sentinel(monkeypatch)
    _set_platform_provider(monkeypatch)

    _assert_window_empty(
        ledger=ledger, probes=(platform_probe, local_probe)
    )

    response = scene.post(
        ASR_MEDIAKIT_ROUTE,
        {
            "audio_path": AUDIO_REL,
            "filename": SRT_FILENAME,
            # ★ 故意不给 `record_asset`：钉 `is not False` 的缺省支。
        },
    )

    assert response.status_code == 201
    expected_path = f"{MEDIA_EDIT_OUTPUT_SUBDIR}/{SRT_FILENAME}.srt"
    assert response.json() == {
        "ok": True,
        "path": expected_path,
        "duration": PLATFORM_REPLY["duration"],
    }
    assert (scene.workspace / expected_path).is_file()

    _assert_registered_artifacts(
        scene,
        expected_path=expected_path,
        source_asset_id=source_row["id"],
        srt_filename=f"{SRT_FILENAME}.srt",
    )

    assert platform_probe.selections == ["PlatformAsrTranscriber"]
    assert local_probe.selections == []
    assert len(ledger.calls) == 1


# ── ③ 负向：抽不出音 → 既有 in-band 形状 ＋ 零平台请求 ──────────────────


def test_视频无音轨_inband响亮_零平台请求(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """无音轨视频 ⇒ 201 ＋ `{ok:false,error:"视频无音轨",error_code:"backend_error"}`。"""
    _write_video_without_audio(scene.workspace / NO_AUDIO_REL)
    ledger = _HttpLedger(_platform_replies())
    platform_probe = _install_platform(monkeypatch, ledger=ledger)
    local_probe = _install_local_sentinel(monkeypatch)
    _set_platform_provider(monkeypatch)

    _assert_window_empty(
        ledger=ledger, probes=(platform_probe, local_probe)
    )

    response = scene.post(
        ASR_MEDIAKIT_ROUTE,
        {
            "video_path": NO_AUDIO_REL,
            "filename": SRT_FILENAME,
            "record_asset": False,
        },
    )

    assert response.status_code == 201
    assert response.json() == {
        "ok": False,
        "error": NO_AUDIO_TRACK_MESSAGE,
        "error_code": BACKEND_ERROR_CODE,
    }
    # 适配器被选中了，但**没有发出任何平台请求**（抽音先失败）。
    assert platform_probe.selections == ["PlatformAsrTranscriber"]
    assert local_probe.selections == []
    assert ledger.calls == []
    _assert_no_srt_written(scene)


def test_坏视频文件_inband响亮_零平台请求(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """坏文件 ⇒ 同一 in-band 形状；句子走 `音频抽取失败：…` 那一支。"""
    corrupt_path = scene.workspace / CORRUPT_REL
    corrupt_path.write_bytes(b"this is not a video container")
    ledger = _HttpLedger(_platform_replies())
    platform_probe = _install_platform(monkeypatch, ledger=ledger)
    local_probe = _install_local_sentinel(monkeypatch)
    _set_platform_provider(monkeypatch)

    _assert_window_empty(
        ledger=ledger, probes=(platform_probe, local_probe)
    )

    response = scene.post(
        ASR_MEDIAKIT_ROUTE,
        {
            "video_path": CORRUPT_REL,
            "filename": SRT_FILENAME,
            "record_asset": False,
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["ok"] is False
    assert body["error_code"] == BACKEND_ERROR_CODE
    assert body["error"].startswith(EXTRACTION_FAILED_PREFIX), body["error"]
    assert any(
        fragment in body["error"]
        for fragment in CORRUPT_VIDEO_STDERR_FRAGMENTS
    ), f"抽音失败句没带 ffmpeg 的根因：{body['error']}"
    assert platform_probe.selections == ["PlatformAsrTranscriber"]
    assert local_probe.selections == []
    assert ledger.calls == []
    assert scene.srt_files() == []


# ── ④ 契约差：F-05 的 DTO **不吃** `video_path`（钉真行为）────────────────


def test_F05_DTO不接受video_path_400零平台(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`POST /api/edit/asr` 带 `video_path` ⇒ 400 白名单句；零上游零构造。

    ★ 这一格钉的是**源码真行为**：`ASR_FIELDS` 只有 `audio_path`/`language`/
    `total_duration`。视频输入走 F-14／F-15；别把任务口述当成 DTO 契约。
    """
    ledger = _HttpLedger(_platform_replies())
    platform_probe = _install_platform(monkeypatch, ledger=ledger)
    local_probe = _install_local_sentinel(monkeypatch)
    _set_platform_provider(monkeypatch)

    _assert_window_empty(
        ledger=ledger, probes=(platform_probe, local_probe)
    )

    response = scene.post(
        ASR_ROUTE,
        {"video_path": VIDEO_REL, "language": ASR_LANGUAGE},
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST_CODE,
        "message": "property video_path should not exist",
    }
    assert platform_probe.selections == []
    assert local_probe.selections == []
    assert ledger.calls == []
