"""媒体固化三件（拼接／嵌音／抽音）—— `src/server/routers/media_edit.py` 三条路由。

| 路由 | 用例族 |
|---|---|
| `POST /api/edit/concatenate-videos` | F-01 |
| `POST /api/edit/embed-audio` | F-02 |
| `POST /api/edit/extract-audio` | F-03 |

## 判据

1. **行为面**：请求体校验与 400 消息、ffmpeg/ffprobe 的参数序列、清单文件内容与清理、
   落盘文件名、资产行与依赖行、画布节点与边。
2. **不算手算**：ffmpeg/ffprobe 一律**替身**（本文件不跑真 ffmpeg）；替身只做两件事
   ——把 argv 记下来、把 `-y` 的那个落点写成一撮字节（**产物要真在盘上**，
   否则入册（`vault.enroll_asset`）会以 `file-not-found` 拒掉，那一格就永远测不到）。

## 这个夹具管什么

`client` 是**真 `create_app`**（同 `test_audio_peaks_routes.py` 的形状），但
`include_router(media_edit.router)` 由本包的 fixture 自己加——**接线归调度员/接线包**
（本件不碰 `server/app.py`）。所以本文件管的是**路由体 ＋ 服务链 ＋ 登记三件**
（vault 行 / `asset_dependencies` / 画布节点与边），管不了 `app.py` 那一行接线。
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from canvas.ffmpeg_tools import (
    ENV_FFMPEG_PATH,
    FfmpegFailedError,
    FfmpegNotConfiguredError,
    FfmpegTimeoutError,
    ToolResult,
)
from canvas.media_asset_record import (
    ASSET_ROLE_AUDIO_TRACK,
    ASSET_ROLE_SOURCE,
    MEDIA_EDIT_OUTPUT_SUBDIR,
)
from canvas.vault import Vault
from server.app import create_app
from server.routers import media_edit
import canvas.media_asset_record as media_asset_record
from canvas.asr_transcriber import (
    AsrInBandError,
    AsrNotConfiguredError,
    AsrSegment,
    AsrTranscript,
    AsrUpstreamError,
    AsrWord,
)
from server.routers.media_edit import (
    ASR_MEDIAKIT_ROUTE,
    ASR_ROUTE,
    ASR_UNAVAILABLE_CODE,
    ASR_WHISPER_ROUTE,
    CONCATENATE_ROUTE,
    EMBED_AUDIO_ROUTE,
    EXTRACT_AUDIO_ROUTE,
    FFMPEG_UNAVAILABLE_CODE,
    INTERNAL_SERVER_ERROR_MESSAGE,
    INVALID_REQUEST_CODE,
    MEDIA_EDIT_FAILED_CODE,
    PATH_TRAVERSAL_CODE,
    SUBTITLE_INTERMEDIATES_SUBDIR,
)

JSON_CONTENT_TYPE = "application/json"

SOURCE_NODE_ID = "src-node"
VIDEO_A = "media/a.mp4"
VIDEO_B = "media/b.mp4"
AUDIO = "media/tone.mp3"

# 抽音那条的默认命名：音频 `<源基名>-audio`、静音视频 `<源基名>-muted`。
MUTED_SUFFIX = "-muted"
AUDIO_SUFFIX = "-audio"

# `randomUUID().slice(0, 12)`（`FILENAME_ID_LENGTH = 12`）——
# Node 的 randomUUID 是**带连字符**的 v4 串，切前 12 位 ⇒ 8 位十六进制 ＋ "-" ＋ 3 位。
RANDOM_ID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{3}$")


# ── 替身：ffmpeg / ffprobe ───────────────────────────────────────────────


def _probe_stdout(
    *,
    width: int = 640,
    height: int = 360,
    duration: str = "2.0",
    audio_duration: str | None = None,
    has_audio: bool = True,
) -> str:
    """一份 ffprobe `-show_streams -show_format` 的 JSON（形状照 `probeMedia` 读的那几格）。"""
    streams: list[dict[str, Any]] = [
        {"codec_type": "video", "width": width, "height": height, "duration": duration}
    ]
    if has_audio:
        streams.append(
            {
                "codec_type": "audio",
                "duration": audio_duration if audio_duration is not None else duration,
            }
        )
    return json.dumps({"streams": streams, "format": {"duration": duration}})


def _audio_probe_stdout(*, duration: str = "2.0") -> str:
    """纯音频的 ffprobe 输出：**只有 audio 流**（没有主视频流 ⇒ 宽/高读不到）。

    与 `_probe_stdout(has_audio=False)` 不是一回事：那个仍是视频（只是没音轨），
    本件要的是"输入桶全是音频"那一侧（P-304 音频⊕音频）。
    """
    return json.dumps(
        {
            "streams": [{"codec_type": "audio", "duration": duration}],
            "format": {"duration": duration},
        }
    )


class _FakeTools:
    """ffmpeg / ffprobe 的替身：记 argv、按脚本失败、把落点写成真文件。

    `probes`：**文件名**（basename）→ ffprobe 输出的 JSON 串；`"*"` 是兜底。
    `ffprobe_fail_on` / `ffmpeg_fail_on`：**1 起数**的第几次调用抛错——抽音那条
    一次请求跑两趟 ffmpeg，两趟的成败必须分开摆。
    """

    def __init__(
        self,
        *,
        probes: dict[str, str] | None = None,
        ffprobe_fail_on: dict[int, BaseException] | None = None,
        ffmpeg_fail_on: dict[int, BaseException] | None = None,
        ffmpeg_writes: bool = True,
    ) -> None:
        self.probes = probes or {"*": _probe_stdout()}
        self.ffprobe_fail_on = ffprobe_fail_on or {}
        self.ffmpeg_fail_on = ffmpeg_fail_on or {}
        self.ffmpeg_writes = ffmpeg_writes
        self.probe_calls: list[list[str]] = []
        self.ffmpeg_calls: list[list[str]] = []

    async def probe(self, args, *, timeout_ms=None, abort_event=None):
        self.probe_calls.append([str(a) for a in args])
        failure = self.ffprobe_fail_on.get(len(self.probe_calls))
        if failure is not None:
            raise failure
        # ⚠️ 两级回退都要**惰性**取（`dict.get` 的默认值是立刻求值的）——
        # 否则只给了一份按文件名的表时，`self.probes["*"]` 会当场 KeyError，
        # 那个异常会被 `probe_media` 的 catch 吞成"零值"，于是分支静默走错。
        stdout = self.probes.get(Path(str(args[-1])).name)
        if stdout is None:
            stdout = self.probes.get("*")
        if stdout is None:
            stdout = _probe_stdout()
        return ToolResult(
            executable="ffprobe", stdout=stdout, stderr="", returncode=0
        )

    async def ffmpeg(self, args, *, timeout_ms=None, abort_event=None):
        self.ffmpeg_calls.append([str(a) for a in args])
        failure = self.ffmpeg_fail_on.get(len(self.ffmpeg_calls))
        if failure is not None:
            raise failure
        if self.ffmpeg_writes:
            target = Path(str(args[-1]))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"fake-media-bytes")
        return ToolResult(
            executable="ffmpeg", stdout="", stderr="", returncode=0
        )

    @property
    def last_ffmpeg(self) -> list[str]:
        return self.ffmpeg_calls[-1]


def _install(monkeypatch, tools: _FakeTools) -> _FakeTools:
    monkeypatch.setattr(media_edit, "run_ffprobe", tools.probe)
    monkeypatch.setattr(media_edit, "run_ffmpeg", tools.ffmpeg)
    return tools


# ── 工作区与 app ────────────────────────────────────────────────────────


def _canvas(*nodes: dict[str, Any]) -> dict[str, Any]:
    return {"version": 1, "mode": "workflow", "nodes": list(nodes), "edges": []}


def _node(node_id: str, **overrides: Any) -> dict[str, Any]:
    node: dict[str, Any] = {
        "id": node_id,
        "type": "video",
        "positions": {"workflow": {"x": 0, "y": 0}},
        "data": {},
    }
    node.update(overrides)
    return node


class _Scene:
    """一个工作区 ＋ 一个 app ＋ 几个句柄（测试里要什么就从这儿拿）。"""

    def __init__(self, workspace: Path, app, vault: Vault, source_row: dict[str, Any]) -> None:
        self.workspace = workspace
        self.app = app
        self.vault = vault
        self.source_row = source_row

    @property
    def client(self) -> TestClient:
        return TestClient(self.app)

    def post(self, route: str, payload: Any) -> Any:
        with self.client as client:
            return client.post(route, json=payload)

    def store(self) -> Any:
        return self.app.state.canvas_service.vault_store

    def canvas(self) -> dict[str, Any]:
        return json.loads((self.workspace / "canvas.json").read_text(encoding="utf-8"))

    def rows(self, sql: str, parameters: tuple[Any, ...] = ()) -> list[Any]:
        cursor = self.store()._connection.execute(sql, parameters)
        return cursor.fetchall()


@pytest.fixture
def scene(tmp_path: Path) -> _Scene:
    """真工作区：先开库（`Vault`）→ 摆画布（带一个真源节点）→ 再开 app。

    顺序是承重的（与 `tests/engines/test_canvas_materializer.py` 同一份现场约束）：
    画布上有资产来历、索引文件却不在 ⇒ 冷加载当场拒；源节点必须带真 `assetId`，
    否则冷加载的 node-id 迁移会把它改名、边就指向不存在的节点。
    """
    workspace = tmp_path / "ws"
    (workspace / "media").mkdir(parents=True)
    (workspace / "media" / "a.mp4").write_bytes(b"a-video")
    (workspace / "media" / "b.mp4").write_bytes(b"b-video")
    (workspace / "media" / "c.mp4").write_bytes(b"c-video")
    (workspace / "media" / "tone.mp3").write_bytes(b"tone")

    vault = Vault(workspace)
    source_row = vault.enroll_asset(str(workspace / "media" / "a.mp4")).record
    assert source_row is not None

    canvas_path = workspace / "canvas.json"
    canvas_path.write_text(
        json.dumps(_canvas(_node(SOURCE_NODE_ID, assetId=source_row["id"])), ensure_ascii=False),
        encoding="utf-8",
    )
    app = create_app(canvas_path)
    app.include_router(media_edit.router)
    return _Scene(workspace, app, vault, source_row)


# ── 路径常量 ────────────────────────────────────────────────────────────


def test_三条路径写死() -> None:
    """路径**全等**断言一次（三个路由各一条）。

    Why 非写不可：其余用例都用常量发请求，常量本身多一段、少一段它们**全绿**
    ——那是"测试跟着实现走"的经典窟窿（同族：`test_audio_peaks_routes.py` 首条）。
    """
    assert CONCATENATE_ROUTE == "/api/edit/concatenate-videos"
    assert EMBED_AUDIO_ROUTE == "/api/edit/embed-audio"
    assert EXTRACT_AUDIO_ROUTE == "/api/edit/extract-audio"


# ── F-01 拼接 ───────────────────────────────────────────────────────────


def test_拼接_成功_201_demuxer支(scene: _Scene, monkeypatch) -> None:
    """全同分辨率 ＋ 音频齐 ⇒ 走 concat demuxer（无损、不重编）。

    三样一起钉：**201 ＋ `{ok,path}`**、`path` 是 **POSIX 相对
    工作区**、命令行**全等**。
    清单文件 `${outputPath}.list.txt` 跑完要**被删掉**（`finally`）。
    """
    tools = _install(monkeypatch, _FakeTools())
    tools.probes = {
        "a.mp4": _probe_stdout(),
        "b.mp4": _probe_stdout(),
    }

    response = scene.post(
        CONCATENATE_ROUTE,
        {
            "video_paths": [VIDEO_A, VIDEO_B],
            "filename": "joined",
            "source_node_id": SOURCE_NODE_ID,
        },
    )

    assert response.status_code == 201
    assert response.headers["content-type"] == JSON_CONTENT_TYPE
    expected_path = f"{MEDIA_EDIT_OUTPUT_SUBDIR}/joined.mp4"
    assert response.json() == {"ok": True, "path": expected_path}

    # 输入路径先过 safeResolve——ffprobe 拿到的是**绝对路径**。
    assert [Path(call[-1]).name for call in tools.probe_calls] == ["a.mp4", "b.mp4"]
    assert tools.probe_calls[0][:-1] == [
        "-v",
        "quiet",
        "-show_streams",
        "-show_format",
        "-of",
        "json",
    ]
    assert tools.last_ffmpeg == [
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(scene.workspace / expected_path) + ".list.txt",
        "-c",
        "copy",
        "-movflags",
        "+faststart",
        "-y",
        str(scene.workspace / expected_path),
    ]
    assert not (scene.workspace / (expected_path + ".list.txt")).exists()
    assert (scene.workspace / expected_path).read_bytes() == b"fake-media-bytes"


def test_拼接_同名重跑_后端加下划线后缀(scene: _Scene, monkeypatch) -> None:
    """同卡同名重跑不得失败——后端 `_1` 唯一化。

    连发两次同一 `filename`：第一条落 `dedup-name.mp4`，第二条落 `dedup-name_1.mp4`；
    两条都 201、两个产物都在盘上（`allocate_output_path` 按已存在文件数后缀，
    `media_editor.py` 的 `MAX_DEDUP_SUFFIX` 上限内）。
    """
    tools = _install(monkeypatch, _FakeTools())
    tools.probes = {"a.mp4": _probe_stdout(), "b.mp4": _probe_stdout()}

    first = scene.post(
        CONCATENATE_ROUTE,
        {"video_paths": [VIDEO_A, VIDEO_B], "filename": "dedup-name"},
    )
    second = scene.post(
        CONCATENATE_ROUTE,
        {"video_paths": [VIDEO_A, VIDEO_B], "filename": "dedup-name"},
    )

    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    first_path = f"{MEDIA_EDIT_OUTPUT_SUBDIR}/dedup-name.mp4"
    second_path = f"{MEDIA_EDIT_OUTPUT_SUBDIR}/dedup-name_1.mp4"
    assert first.json()["path"] == first_path
    assert second.json()["path"] == second_path
    assert (scene.workspace / first_path).exists()
    assert (scene.workspace / second_path).exists()
    # 两条都真入册（不是只写盘）。
    assert {
        row[0]
        for row in scene.rows(
            "SELECT path FROM assets WHERE path LIKE ?",
            (f"{MEDIA_EDIT_OUTPUT_SUBDIR}/dedup-name%",),
        )
    } == {first_path, second_path}


def test_拼接_用户名空格保留_回执与落盘相符(scene: _Scene, monkeypatch) -> None:
    """用户改的名字**原样**落盘（中文/大小写/**空格**保留）。

    `sanitize_filename` 默认把空白折成 `-`；三条连线加工的落点走
    `generate_output_path(preserve_spaces=True)`（即 `sanitize_filename_preserving_spaces`），
    所以回执 path 的文件名与请求体 `filename` 完全一致。
    """
    tools = _install(monkeypatch, _FakeTools())
    tools.probes = {"a.mp4": _probe_stdout(), "b.mp4": _probe_stdout()}
    name = "我的 拼接片 Abc"

    response = scene.post(
        CONCATENATE_ROUTE,
        {"video_paths": [VIDEO_A, VIDEO_B], "filename": name},
    )

    assert response.status_code == 201, response.text
    expected_path = f"{MEDIA_EDIT_OUTPUT_SUBDIR}/{name}.mp4"
    assert response.json()["path"] == expected_path
    assert (scene.workspace / expected_path).exists()


def test_入册_已存在行_显式media_type修类型(scene: _Scene) -> None:
    """P-304 音频拼接的竞态修复：watcher 先按 `.mp4` 入册成 video，recorder 带
    `media_type="audio"` 再入册 ⇒ 既有行必须被**修成 audio**（不是只 warning）。

    真机逮到过：音频⊕音频产物先被资产 watcher 扫走（扩展名 `.mp4` → video），
    recorder 的显式类型被旧行挡住，画布上登记成视频卡。
    """
    path = scene.workspace / "media" / "tone-only.mp4"
    path.write_bytes(b"tone-mp4")
    first = scene.vault.enroll_asset(str(path))
    assert first.record is not None and first.record["type"] == "video"

    second = scene.vault.enroll_asset(str(path), media_type="audio")
    assert second.record is not None
    assert second.record["type"] == "audio"
    assert scene.vault.get_by_path("media/tone-only.mp4")["type"] == "audio"


def test_拼接_filter支_时长平局_照JS的toFixed(scene: _Scene, monkeypatch) -> None:
    """★ 平局那一格：JS `toFixed(3)` 取**较大的 n**，Python `round` 是银行家舍入。

    ECMA-262 `Number.prototype.toFixed`：「If there are two such n, pick the
    larger n」⇒ `(1.0625).toFixed(3)` 是 `"1.063"`；Python `round(1.0625, 3)` 是
    `1.062`（平局向偶数）。1.0625 在二进制里**精确可表示**，所以这不是浮点噪声、
    是两种语言规约的差——ffprobe 的 `"1.062500"` 这种六位小数正好踩得上。

    用例从**命令行**读那一格（`atrim=duration=` 是时长归一的下游）：
    少一位就漏进位、按 Python 舍入就给 1.062。
    """
    tools = _install(monkeypatch, _FakeTools())
    tools.probes = {
        "a.mp4": _probe_stdout(width=640, height=360, duration="1.062500"),
        "b.mp4": _probe_stdout(width=1280, height=720, duration="1.062500"),
    }

    response = scene.post(CONCATENATE_ROUTE, {"video_paths": [VIDEO_A, VIDEO_B]})

    assert response.status_code == 201
    filter_complex = tools.last_ffmpeg[5]
    assert "atrim=duration=1.063,asetpts=PTS-STARTPTS[a0]" in filter_complex
    assert "atrim=duration=1.062," not in filter_complex
    # 这一条断言钉的就是"两种语言在这一格分得开"：
    assert round(1.0625, 3) == 1.062


def test_拼接_清单文件内容_逐行file转义(scene: _Scene, monkeypatch) -> None:
    """清单每行 `file '<path>'`，`\\`→`/`、`'`→`'\\''`。

    判据拿不到就跑没了（`finally` 删）：本用例让 ffmpeg 那一趟**抛错**，
    好把清单内容读出来——顺带钉住"清单被删是在 `finally` 里，失败路径也删"。
    """
    tools = _install(
        monkeypatch,
        _FakeTools(
            ffmpeg_fail_on={1: FfmpegFailedError("ffmpeg", 1, "concat exploded")}
        ),
    )
    tools.probes = {"a.mp4": _probe_stdout(), "b.mp4": _probe_stdout()}
    observed: dict[str, str] = {}
    original = tools.ffmpeg

    async def spy(args, **kwargs):
        observed["list"] = Path(str(args[5])).read_text(encoding="utf-8")
        return await original(args, **kwargs)

    monkeypatch.setattr(media_edit, "run_ffmpeg", spy)

    response = scene.post(CONCATENATE_ROUTE, {"video_paths": [VIDEO_A, VIDEO_B]})

    assert response.status_code == 500
    assert observed["list"].splitlines() == [
        f"file '{scene.workspace.as_posix()}/media/a.mp4'",
        f"file '{scene.workspace.as_posix()}/media/b.mp4'",
    ]
    assert not list((scene.workspace / MEDIA_EDIT_OUTPUT_SUBDIR).glob("*.list.txt"))


def test_拼接_分辨率不一致_走filter支(scene: _Scene, monkeypatch) -> None:
    """分辨率不一致 ⇒ `needsReencode` ⇒ filter 重编。

    命令行里两段承重的都钉住：每路视频 `scale=…pad=…setsar=1,setpts=…`、
    汇总 `concat=n=2:v=1:a=1[outv][outa]`、
    收尾 `-c:v libx264 -preset fast -crf 18 -pix_fmt yuv420p` ＋ `-c:a aac -b:a 192k`。
    """
    tools = _install(monkeypatch, _FakeTools())
    tools.probes = {
        "a.mp4": _probe_stdout(width=640, height=360),
        "b.mp4": _probe_stdout(width=1280, height=720),
    }

    response = scene.post(CONCATENATE_ROUTE, {"video_paths": [VIDEO_A, VIDEO_B]})

    assert response.status_code == 201
    argv = tools.last_ffmpeg
    assert argv[0:2] == ["-i", str(scene.workspace / VIDEO_A)]
    assert argv[2:4] == ["-i", str(scene.workspace / VIDEO_B)]
    assert argv[4] == "-filter_complex"
    filter_complex = argv[5]
    assert (
        "scale=640:360:force_original_aspect_ratio=decrease,"
        "pad=640:360:(ow-iw)/2:(oh-ih)/2,setsar=1,setpts=PTS-STARTPTS"
        in filter_complex
    )
    # ★ 数字拼法照 JS 的 `String(number)`：整值**不带小数点**（`640` 不是 `640.0`）。
    assert "atrim=duration=2,asetpts=PTS-STARTPTS[a0]" in filter_complex
    assert "concat=n=2:v=1:a=1[outv][outa]" in filter_complex
    assert argv[6:22] == [
        "-map",
        "[outv]",
        "-map",
        "[outa]",
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
    ]
    assert argv[22:] == [
        "-movflags",
        "+faststart",
        "-y",
        argv[-1],
    ]
    # 没给 filename ⇒ 随机 12 位名那一支。
    assert Path(argv[-1]).parent == scene.workspace / MEDIA_EDIT_OUTPUT_SUBDIR
    assert RANDOM_ID_RE.match(Path(argv[-1]).stem), argv[-1]


def test_拼接_依赖行两行_逐字段读回(scene: _Scene, monkeypatch) -> None:
    """`asset_dependencies` 逐输入一行：`role:"source"` ＋ `input_index:<下标>`。

    本件是这张表的**首个写入者**（表定义见 `src/canvas/vault_store/migrations/0001_init.sql`
    的 `asset_dependencies`），所以这里按字段逐个读回：`child_id` 是新资产行、
    `parent_id` 是**入册过的**输入行、`role`/`input_index`/`created_at` 都在、
    `operation` 与 `metadata` 是 NULL。
    """
    tools = _install(monkeypatch, _FakeTools())
    tools.probes = {"a.mp4": _probe_stdout(), "b.mp4": _probe_stdout()}
    first = scene.vault.enroll_asset(str(scene.workspace / VIDEO_A))
    second = scene.vault.enroll_asset(str(scene.workspace / VIDEO_B))
    assert first.record is not None and second.record is not None

    response = scene.post(
        CONCATENATE_ROUTE, {"video_paths": [VIDEO_A, VIDEO_B], "filename": "joined"}
    )

    assert response.status_code == 201
    child = scene.vault.get_by_path(f"{MEDIA_EDIT_OUTPUT_SUBDIR}/joined.mp4")
    assert child is not None
    rows = scene.rows(
        "SELECT child_id, parent_id, role, input_index, operation, metadata"
        " FROM asset_dependencies ORDER BY input_index"
    )
    assert rows == [
        (child["id"], first.record["id"], ASSET_ROLE_SOURCE, 0, None, None),
        (child["id"], second.record["id"], ASSET_ROLE_SOURCE, 1, None, None),
    ]
    # 角色查找表：本件是它的**首建**——FK（`role REFERENCES asset_role_defs(role)`，
    # 而 `PRAGMA foreign_keys = ON`）过不去就写不进上面那两行。★ 播种是"**只播用到的**"：
    # 拼接这一条只用得到 `source`，所以此刻表里就这一行（`audio_track` 那行要等 F-02）。
    assert scene.rows(
        "SELECT role, display_name, deprecated FROM asset_role_defs ORDER BY role"
    ) == [(ASSET_ROLE_SOURCE, "Source", 0)]


def test_拼接_父资产没入册_悬空行带parent_path(scene: _Scene, monkeypatch) -> None:
    """父行查不到 ⇒ `parent_id` 留空、`metadata.parent_path` 记该输入的相对路径。

    依赖写口这一格是**故意留痕**：`parent_id` 是 NULL、
    `metadata` 里带 `parent_path`。
    """
    tools = _install(monkeypatch, _FakeTools())
    tools.probes = {"a.mp4": _probe_stdout(), "b.mp4": _probe_stdout()}

    # `media/b.mp4` 与 `media/c.mp4` **故意不入册**（工作区里躺着，但库里没有行）。
    # ⚠️ 不能用 `media/a.mp4`：夹具把它入册当源素材了（源节点要一个真 assetId）。
    response = scene.post(CONCATENATE_ROUTE, {"video_paths": [VIDEO_B, "media/c.mp4"]})

    assert response.status_code == 201
    rows = scene.rows(
        "SELECT parent_id, role, input_index, metadata FROM asset_dependencies"
        " ORDER BY input_index"
    )
    assert rows == [
        (None, ASSET_ROLE_SOURCE, 0, json.dumps({"parent_path": VIDEO_B})),
        (None, ASSET_ROLE_SOURCE, 1, json.dumps({"parent_path": "media/c.mp4"})),
    ]


def test_拼接_画布新节点与推导边(scene: _Scene, monkeypatch) -> None:
    """产物回画布：**新节点 ＋ 一条 `derivation` 边**。

    边的 id 是端点对拼出来的（`derive_edge_id`），源节点是请求里那个
    `source_node_id`；节点的 `assetId` 指向新资产行。
    """
    tools = _install(monkeypatch, _FakeTools())
    tools.probes = {"a.mp4": _probe_stdout(), "b.mp4": _probe_stdout()}

    response = scene.post(
        CONCATENATE_ROUTE,
        {"video_paths": [VIDEO_A, VIDEO_B], "source_node_id": SOURCE_NODE_ID},
    )

    assert response.status_code == 201
    canvas = scene.canvas()
    assert len(canvas["nodes"]) == 2
    created = canvas["nodes"][1]
    assert created["type"] == "video"
    assert created["data"]["path"] == response.json()["path"]
    row = scene.vault.get(created["assetId"])
    assert row is not None and row["path"] == response.json()["path"]
    assert len(canvas["edges"]) == 1
    edge = canvas["edges"][0]
    assert edge["source"] == SOURCE_NODE_ID
    assert edge["target"] == created["id"]
    assert edge["type"] == "derivation"
    assert edge["data"]["time"].endswith("Z")


def test_拼接_音频音频_产物登记为音频节点(scene: _Scene, monkeypatch) -> None:
    """★ 音频⊕音频 ⇒ 产物登记**音频卡**，不是视频。

    钉三件：
    ① 请求体两条输入按传入序到服务（ffprobe 按传入序收到两路；依赖行两行指向它们）；
    ② 资产行的 `type` 是 `audio`（库里存在 `metadata.__type`，两处同值）；
    ③ 画布新节点 `type == "audio"`、`data.path` 是产物——**容器扩展名 `.mp4`
    不参与判定**。
    """
    tone_two = "media/tone2.mp3"
    (scene.workspace / "media" / "tone2.mp3").write_bytes(b"tone-two")
    first = scene.vault.enroll_asset(str(scene.workspace / AUDIO))
    second = scene.vault.enroll_asset(str(scene.workspace / tone_two))
    assert first.record is not None and second.record is not None
    tools = _install(monkeypatch, _FakeTools())
    tools.probes = {
        "tone.mp3": _audio_probe_stdout(),
        "tone2.mp3": _audio_probe_stdout(),
    }

    response = scene.post(
        CONCATENATE_ROUTE,
        {
            "video_paths": [AUDIO, tone_two],
            "filename": "joined-audio",
            "source_node_id": SOURCE_NODE_ID,
        },
    )

    assert response.status_code == 201
    expected_path = f"{MEDIA_EDIT_OUTPUT_SUBDIR}/joined-audio.mp4"
    assert response.json() == {"ok": True, "path": expected_path}

    # ① 两条输入都真到了服务链（探针按传入序拿到两路；一次请求只探一轮）。
    assert [Path(call[-1]).name for call in tools.probe_calls] == [
        "tone.mp3",
        "tone2.mp3",
    ]

    # ② 资产类型是 audio（回读口给 `type`；库里存的是 metadata.__type）。
    asset = scene.vault.get_by_path(expected_path)
    assert asset is not None
    assert asset["type"] == "audio"
    metadata_row = scene.rows(
        "SELECT metadata FROM assets WHERE path = ?", (expected_path,)
    )
    assert json.loads(metadata_row[0][0])["__type"] == "audio"

    # ③ 画布新节点是音频卡（不是视频），挂在源节点的 derivation 边上。
    canvas = scene.canvas()
    created = next(
        node
        for node in canvas["nodes"]
        if node.get("data", {}).get("path") == expected_path
    )
    assert created["type"] == "audio"
    assert created["assetId"] == asset["id"]
    assert canvas["edges"][0]["source"] == SOURCE_NODE_ID
    assert canvas["edges"][0]["target"] == created["id"]

    # 依赖行两行、顺序与输入一致；父行就是那两条音频（请求体两条输入正确的下游证据）。
    dependencies = scene.rows(
        "SELECT parent_id, role, input_index"
        " FROM asset_dependencies ORDER BY input_index"
    )
    assert [row[1] for row in dependencies] == [ASSET_ROLE_SOURCE, ASSET_ROLE_SOURCE]
    assert [row[2] for row in dependencies] == [0, 1]
    parent_paths = [scene.vault.get(row[0])["path"] for row in dependencies]
    assert parent_paths == [AUDIO, tone_two]


def test_拼接_没给source_node_id_节点照落不连边(scene: _Scene, monkeypatch) -> None:
    """`source_node_id` 选填：没有源节点 ⇒ **不连边、节点照落**。"""
    tools = _install(monkeypatch, _FakeTools())
    tools.probes = {"a.mp4": _probe_stdout(), "b.mp4": _probe_stdout()}

    response = scene.post(CONCATENATE_ROUTE, {"video_paths": [VIDEO_A, VIDEO_B]})

    assert response.status_code == 201
    canvas = scene.canvas()
    assert len(canvas["nodes"]) == 2
    assert canvas["edges"] == []


# ── F-01 400 面（ValidationPipe 的等价物）──────────────


@pytest.mark.parametrize(
    "payload,message",
    [
        ({}, "video_paths must contain at least 2 elements"),
        ({"video_paths": []}, "video_paths must contain at least 2 elements"),
        ({"video_paths": [VIDEO_A]}, "video_paths must contain at least 2 elements"),
        (
            {"video_paths": [VIDEO_A, 5]},
            "each value in video_paths must be a string",
        ),
        (
            {"video_paths": [VIDEO_A, VIDEO_B], "scale_mode": "diagonal"},
            "scale_mode must be one of the following values: first, max, min, custom",
        ),
        (
            {"video_paths": [VIDEO_A, VIDEO_B], "target_width": 0},
            "target_width must be a positive number",
        ),
        (
            {"video_paths": [VIDEO_A, VIDEO_B], "target_width": 1.5},
            "target_width must be an integer number",
        ),
        (
            {"video_paths": [VIDEO_A, VIDEO_B], "target_height": -4},
            "target_height must be a positive number",
        ),
        (
            {"video_paths": [VIDEO_A, VIDEO_B], "filename": 7},
            "filename must be a string",
        ),
        (
            {"video_paths": [VIDEO_A, VIDEO_B], "source_node_id": None, "z": 1},
            "property z should not exist",
        ),
    ],
    ids=[
        "缺键",
        "空数组",
        "只有一条",
        "元素非串",
        "scale_mode非法",
        "target_width为零",
        "target_width非整",
        "target_height为负",
        "filename非串",
        "多带键",
    ],
)
def test_拼接_体校验_400(scene: _Scene, monkeypatch, payload: Any, message: str) -> None:
    """体校验失败 = 400（`server.dto_whitelist` 的校验等价物）。

    消息取自 DTO 校验器 的模板（`$property must contain at least $constraint1 elements`、
    `each value in … must be a string`、`must be one of the following values:`、
    `must be a positive number`、`must be an integer number`；模板常量见
    `src/server/routers/media_edit.py` 的 `ARRAY_MIN_SIZE_TEMPLATE` 等）。
    **本边界只发第一条**：未知字段（`whitelist`）排在形状错误之前。
    """
    tools = _install(monkeypatch, _FakeTools())
    tools.probes = {"a.mp4": _probe_stdout(), "b.mp4": _probe_stdout()}

    response = scene.post(CONCATENATE_ROUTE, payload)

    assert response.status_code == 400
    assert response.headers["content-type"] == JSON_CONTENT_TYPE
    assert response.json() == {"code": INVALID_REQUEST_CODE, "message": message}
    assert tools.ffmpeg_calls == []


def test_拼接_路径越界_400(scene: _Scene, monkeypatch) -> None:
    """`safeResolve` 的 400：`检测到路径越界：<rel>`。

    句子**带 rel 尾巴**（这是 `WorkspacePaths.safeResolve` 那一版，三条用的就是它；
    无尾巴那版是 `FilesService.safeResolve`）。连 ffprobe 都不该被调到。
    """
    tools = _install(monkeypatch, _FakeTools())

    response = scene.post(
        CONCATENATE_ROUTE, {"video_paths": ["../outside.mp4", VIDEO_B]}
    )

    assert response.status_code == 400
    assert response.headers["content-type"] == JSON_CONTENT_TYPE
    assert response.json() == {
        "code": PATH_TRAVERSAL_CODE,
        "message": "检测到路径越界：../outside.mp4",
    }
    assert tools.probe_calls == []
    assert tools.ffmpeg_calls == []


# ── 500 面（真句只进日志）───────────────


def test_ffmpeg没配_500_句子说得清怎么配(scene: _Scene, monkeypatch) -> None:
    """没配是**本仓新增的状态**。

    与同族四条（缩略图／视频流／播放／波形）同一口径：`FFMPEG_UNAVAILABLE` ＋
    消息里带着"改哪个环境变量"（纪律 #7）。
    """
    tools = _install(monkeypatch, _FakeTools())
    tools.probes = {"a.mp4": _probe_stdout(), "b.mp4": _probe_stdout()}

    async def not_configured(args, **kwargs):
        raise FfmpegNotConfiguredError("ffmpeg")

    monkeypatch.setattr(media_edit, "run_ffmpeg", not_configured)

    response = scene.post(CONCATENATE_ROUTE, {"video_paths": [VIDEO_A, VIDEO_B]})

    assert response.status_code == 500
    body = response.json()
    assert body["code"] == FFMPEG_UNAVAILABLE_CODE
    assert ENV_FFMPEG_PATH in body["message"]


@pytest.mark.parametrize(
    "error",
    [
        FfmpegFailedError("ffmpeg", 1, "concat exploded"),
        FfmpegTimeoutError("ffmpeg", 300_000),
    ],
    ids=["非零退出", "超时"],
)
def test_拼接_ffmpeg出错_500_体里只有通用句(scene: _Scene, monkeypatch, error) -> None:
    """★ 500 那一格：体里只有 `服务器内部错误`。

    三种 ffmpeg 失败（非零退出、超时、找不到）都折成通用句 ⇒
    响应体的 `message` 只有 `服务器内部错误`，**真句只进日志**。
    这与本仓 B 族四条（把真句放进体里）**故意不同**。
    """
    tools = _install(monkeypatch, _FakeTools(ffmpeg_fail_on={1: error}))
    tools.probes = {"a.mp4": _probe_stdout(), "b.mp4": _probe_stdout()}

    response = scene.post(CONCATENATE_ROUTE, {"video_paths": [VIDEO_A, VIDEO_B]})

    assert response.status_code == 500
    assert response.headers["content-type"] == JSON_CONTENT_TYPE
    body = response.json()
    assert body["message"] == INTERNAL_SERVER_ERROR_MESSAGE
    assert "exploded" not in body["message"]


def test_登记失败仍201(scene: _Scene, monkeypatch) -> None:
    """★ 登记失败**不影响 HTTP**：`tryRecordAsset` 整段 try/catch、失败只 warn。

    入册那一跳被换成一个必抛的假口 ⇒ 产物照落盘、响应照 201、库里一行不多。
    """
    tools = _install(monkeypatch, _FakeTools())
    tools.probes = {"a.mp4": _probe_stdout(), "b.mp4": _probe_stdout()}

    def exploding_enroll(*args, **kwargs):
        raise RuntimeError("vault is on fire")

    monkeypatch.setattr(scene.app.state.canvas_service.vault, "enroll_asset", exploding_enroll)

    response = scene.post(
        CONCATENATE_ROUTE, {"video_paths": [VIDEO_A, VIDEO_B], "filename": "joined"}
    )

    assert response.status_code == 201
    assert response.json() == {"ok": True, "path": f"{MEDIA_EDIT_OUTPUT_SUBDIR}/joined.mp4"}
    assert (scene.workspace / MEDIA_EDIT_OUTPUT_SUBDIR / "joined.mp4").exists()
    assert scene.rows("SELECT count(*) FROM assets")[0][0] == 1  # 只有源素材那一行


def test_依赖行写入失败_仍201(scene: _Scene, monkeypatch) -> None:
    """依赖行写失败**折成日志、不抛**。

    与上一条的区别：入册成功、画布照写，只有依赖那一笔没落 —— HTTP 仍是 201。
    ⚠️ 打桩打的是**登记共用件自己**那份名字（`canvas.media_asset_record` 的模块级
    函数）——`record()` 内部调的就是它；打在路由模块上不生效（那是另一份绑定）。
    """
    tools = _install(monkeypatch, _FakeTools())
    tools.probes = {"a.mp4": _probe_stdout(), "b.mp4": _probe_stdout()}
    monkeypatch.setattr(
        media_asset_record,
        "insert_dependency_rows",
        lambda **kwargs: (_ for _ in ()).throw(RuntimeError("dependency insert failed")),
    )

    response = scene.post(CONCATENATE_ROUTE, {"video_paths": [VIDEO_A, VIDEO_B]})

    assert response.status_code == 201
    assert scene.rows("SELECT count(*) FROM asset_dependencies")[0][0] == 0
    assert len(scene.canvas()["nodes"]) == 2  # 画布那一笔照做


# ── F-02 嵌音 ───────────────────────────────────────────────────────────


def test_嵌音_成功_混音支(scene: _Scene, monkeypatch) -> None:
    """`replace` 缺省 false ＋ 视频本来有音轨 ⇒ 混音支。

    命令行全等：`[0:a][1:a]amix=inputs=2:duration=shortest[aout]`、`-map 0:v:0`、
    `-map [aout]`、`-c:v copy`、`-c:a aac -b:a 192k`。`filename` 在这条 DTO 上是**必填**
    （`@IsNotEmpty`）——与 F-01 的选填不同。
    """
    tools = _install(monkeypatch, _FakeTools())
    tools.probes = {"a.mp4": _probe_stdout(has_audio=True)}

    response = scene.post(
        EMBED_AUDIO_ROUTE,
        {"video_path": VIDEO_A, "audio_path": AUDIO, "filename": "mixed"},
    )

    assert response.status_code == 201
    expected_path = f"{MEDIA_EDIT_OUTPUT_SUBDIR}/mixed.mp4"
    assert response.json() == {"ok": True, "path": expected_path}
    assert tools.last_ffmpeg == [
        "-i",
        str(scene.workspace / VIDEO_A),
        "-i",
        str(scene.workspace / AUDIO),
        "-filter_complex",
        "[0:a][1:a]amix=inputs=2:duration=shortest[aout]",
        "-map",
        "0:v:0",
        "-map",
        "[aout]",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        "-y",
        str(scene.workspace / expected_path),
    ]
    # 只有混音支要先探一次输入视频有没有音轨。
    assert len(tools.probe_calls) == 1


def test_嵌音_replace真_替换支(scene: _Scene, monkeypatch) -> None:
    """`replace: true` ⇒ 替换支：`-map 0:v:0 -map 1:a:0 -shortest`。

    替换支**不探输入**（`useReplace` 已经是真，那一探是 `if (!useReplace)` 里的事）。
    """
    tools = _install(monkeypatch, _FakeTools())

    response = scene.post(
        EMBED_AUDIO_ROUTE,
        {
            "video_path": VIDEO_A,
            "audio_path": AUDIO,
            "filename": "replaced",
            "replace": True,
        },
    )

    assert response.status_code == 201
    assert tools.probe_calls == []
    assert tools.last_ffmpeg == [
        "-i",
        str(scene.workspace / VIDEO_A),
        "-i",
        str(scene.workspace / AUDIO),
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-shortest",
        "-movflags",
        "+faststart",
        "-y",
        str(scene.workspace / MEDIA_EDIT_OUTPUT_SUBDIR / "replaced.mp4"),
    ]


def test_嵌音_没写replace但视频没音轨_内部改走替换支(scene: _Scene, monkeypatch) -> None:
    """★ 反直觉那一格：请求写 `false`（想混音），实际跑的是替换。

    视频本来没有音轨 ⇒ `[0:a]` 映射必然失败 ⇒ 服务**内部**把 `useReplace` 翻成真
    （不翻的后果是出一个必然失败的 ffmpeg 调用）。
    """
    tools = _install(monkeypatch, _FakeTools())
    tools.probes = {"a.mp4": _probe_stdout(has_audio=False)}

    response = scene.post(
        EMBED_AUDIO_ROUTE,
        {
            "video_path": VIDEO_A,
            "audio_path": AUDIO,
            "filename": "silent-in",
            "replace": False,
        },
    )

    assert response.status_code == 201
    assert len(tools.probe_calls) == 1
    assert "-shortest" in tools.last_ffmpeg
    assert "[0:a][1:a]amix=inputs=2:duration=shortest[aout]" not in tools.last_ffmpeg


def test_嵌音_依赖两行_音频那行role是audio_track(scene: _Scene, monkeypatch) -> None:
    """两行依赖：视频 `role:"source"` ＋ index 0、音频 `role:"audio_track"` ＋ index 1。"""
    tools = _install(monkeypatch, _FakeTools())
    tools.probes = {"a.mp4": _probe_stdout()}
    scene.vault.enroll_asset(str(scene.workspace / VIDEO_A))
    scene.vault.enroll_asset(str(scene.workspace / AUDIO))

    response = scene.post(
        EMBED_AUDIO_ROUTE,
        {"video_path": VIDEO_A, "audio_path": AUDIO, "filename": "mixed"},
    )

    assert response.status_code == 201
    assert scene.rows(
        "SELECT role, input_index FROM asset_dependencies ORDER BY input_index"
    ) == [(ASSET_ROLE_SOURCE, 0), (ASSET_ROLE_AUDIO_TRACK, 1)]
    # 角色表到这儿两行齐（`source` 由 F-01 那批播下、`audio_track` 是这一批）。
    assert scene.rows(
        "SELECT role, display_name, deprecated FROM asset_role_defs ORDER BY role"
    ) == [(ASSET_ROLE_AUDIO_TRACK, "Audio Track", 0), (ASSET_ROLE_SOURCE, "Source", 0)]


def test_嵌音_replace_node_id_原地填节点(scene: _Scene, monkeypatch) -> None:
    """`replace_node_id` 命中 ⇒ **原地填那个节点**，不新堆一张卡。

    只此一条 DTO 有这个键；响应体**不回**节点 id（只有 `{ok,path}`）
    ——原地替换的结果只能从画布上看。
    """
    tools = _install(monkeypatch, _FakeTools())
    tools.probes = {"a.mp4": _probe_stdout()}

    response = scene.post(
        EMBED_AUDIO_ROUTE,
        {
            "video_path": VIDEO_A,
            "audio_path": AUDIO,
            "filename": "mixed",
            "replace_node_id": SOURCE_NODE_ID,
        },
    )

    assert response.status_code == 201
    canvas = scene.canvas()
    assert len(canvas["nodes"]) == 1  # 没有多出一张卡
    filled = canvas["nodes"][0]
    assert filled["id"] == SOURCE_NODE_ID
    row = scene.vault.get(filled["assetId"])
    assert row is not None
    assert row["path"] == f"{MEDIA_EDIT_OUTPUT_SUBDIR}/mixed.mp4"


@pytest.mark.parametrize(
    "payload,message",
    [
        (
            {"audio_path": AUDIO, "filename": "x"},
            "video_path should not be empty",
        ),
        (
            {"video_path": VIDEO_A, "audio_path": "", "filename": "x"},
            "audio_path should not be empty",
        ),
        (
            {"video_path": VIDEO_A, "audio_path": AUDIO},
            "filename should not be empty",
        ),
        (
            {"video_path": VIDEO_A, "audio_path": AUDIO, "filename": ""},
            "filename should not be empty",
        ),
        (
            {
                "video_path": VIDEO_A,
                "audio_path": AUDIO,
                "filename": "x",
                "replace": "yes",
            },
            "replace must be a boolean value",
        ),
    ],
    ids=["缺video_path", "空audio_path", "缺filename", "空filename", "replace非布尔"],
)
def test_嵌音_体校验_400(scene: _Scene, monkeypatch, payload: Any, message: str) -> None:
    """F-02 的 DTO 约束：三个必填非空串 ＋ `replace` 是布尔。

    次序：每个属性上装饰器**反着注册**（注册工具从后往前应用）⇒
    `@IsNotEmpty` 排在 `@IsString` 前，所以缺键（`undefined`）先中"should not be empty"。
    """
    _install(monkeypatch, _FakeTools())

    response = scene.post(EMBED_AUDIO_ROUTE, payload)

    assert response.status_code == 400
    assert response.json() == {"code": INVALID_REQUEST_CODE, "message": message}


# ── F-03 抽音（一次请求两产物）──────────────────────────────────────────


def test_抽音_成功_两产物_响应只回音频(scene: _Scene, monkeypatch) -> None:
    """★ 一次请求两产物：音频 ＋ 静音视频。

    响应**只回音频那一条路径**——静音视频的路径不出现在响应里
    （想拿它只能读画布/资产库）。
    两趟命令行全等：抽音 `-vn -c:a libmp3lame -b:a 192k`、
    去音 `-an -c:v copy -movflags +faststart`（第一趟）。
    """
    tools = _install(monkeypatch, _FakeTools())

    response = scene.post(
        EXTRACT_AUDIO_ROUTE, {"video_path": VIDEO_A, "source_node_id": SOURCE_NODE_ID}
    )

    assert response.status_code == 201
    audio_path = f"{MEDIA_EDIT_OUTPUT_SUBDIR}/a-audio.mp3"
    assert response.json() == {"ok": True, "path": audio_path}
    assert tools.ffmpeg_calls == [
        [
            "-i",
            str(scene.workspace / VIDEO_A),
            "-vn",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "192k",
            "-y",
            str(scene.workspace / audio_path),
        ],
        [
            "-i",
            str(scene.workspace / VIDEO_A),
            "-an",
            "-c:v",
            "copy",
            "-movflags",
            "+faststart",
            "-y",
            str(scene.workspace / f"{MEDIA_EDIT_OUTPUT_SUBDIR}/a{MUTED_SUFFIX}.mp4"),
        ],
    ]
    # 两行资产：音频那一行 type 是 audio、静音那一行是 video（各自入册）。
    assert scene.vault.get_by_path(audio_path)["type"] == "audio"
    assert (
        scene.vault.get_by_path(f"{MEDIA_EDIT_OUTPUT_SUBDIR}/a{MUTED_SUFFIX}.mp4")["type"]
        == "video"
    )
    assert scene.rows(
        "SELECT role, input_index FROM asset_dependencies ORDER BY id"
    ) == [(ASSET_ROLE_SOURCE, 0), (ASSET_ROLE_SOURCE, 0)]
    # 画布：两个节点、两条边（都从源节点出发）。
    canvas = scene.canvas()
    assert len(canvas["nodes"]) == 3
    assert {node["type"] for node in canvas["nodes"][1:]} == {"audio", "video"}
    assert {edge["source"] for edge in canvas["edges"]} == {SOURCE_NODE_ID}
    assert {edge["target"] for edge in canvas["edges"]} == {
        node["id"] for node in canvas["nodes"][1:]
    }


def test_抽音_filename给了_只命名音频那件(scene: _Scene, monkeypatch) -> None:
    """`filename` **只命名音频那件**；静音那件固定 `<源基名>-muted`。"""
    tools = _install(monkeypatch, _FakeTools())

    response = scene.post(
        EXTRACT_AUDIO_ROUTE, {"video_path": VIDEO_A, "filename": "voice"}
    )

    assert response.status_code == 201
    assert response.json()["path"] == f"{MEDIA_EDIT_OUTPUT_SUBDIR}/voice.mp3"
    assert Path(tools.ffmpeg_calls[1][-1]).name == f"a{MUTED_SUFFIX}.mp4"


def test_抽音_filename空串_走随机名(scene: _Scene, monkeypatch) -> None:
    """★ `req.filename ?? …` 是 **`??`**：空串**不回落**。

    空串一路走到 `generatePath("audio", "")` ⇒ 那一支给随机 12 位 id
    （`randomUUID().slice(0, 12)`）。DTO 上是 `@IsOptional()`
    **没有** `@IsNotEmpty()`，所以空串过得了校验。
    """
    tools = _install(monkeypatch, _FakeTools())

    response = scene.post(
        EXTRACT_AUDIO_ROUTE, {"video_path": VIDEO_A, "filename": ""}
    )

    assert response.status_code == 201
    name = Path(response.json()["path"]).name
    assert Path(response.json()["path"]).parent.as_posix() == MEDIA_EDIT_OUTPUT_SUBDIR
    assert name.endswith(".mp3")
    assert RANDOM_ID_RE.match(name[: -len(".mp3")]), name


def test_抽音_无音轨_201_ok假_友好句(scene: _Scene, monkeypatch) -> None:
    """★ 唯一一条"自己吞错回 `ok:false`"的路——**仍是 201**。

    判据是正则 `/Stream map.*matches no streams|does not contain any stream/i`；
    命中 ⇒ 友好句 `视频没有音轨`。
    """
    failure = FfmpegFailedError(
        "ffmpeg",
        1,
        "Stream map '0:a' matches no streams.\nTo ignore this, add a trailing '?'",
    )
    _install(monkeypatch, _FakeTools(ffmpeg_fail_on={1: failure}))

    response = scene.post(EXTRACT_AUDIO_ROUTE, {"video_path": VIDEO_A})

    assert response.status_code == 201
    assert response.json() == {"ok": False, "error": "视频没有音轨"}


def test_抽音_其它失败_201_ok假_ffmpeg原话出网(scene: _Scene, monkeypatch) -> None:
    """★ 那一格**故意把 ffmpeg 的报错文本拼进 `error` 出网**（三元另一支）。

    与 500 面"真句只进日志"的规律**相反**。
    """
    failure = FfmpegFailedError("ffmpeg", 1, "decoder exploded")
    _install(monkeypatch, _FakeTools(ffmpeg_fail_on={1: failure}))

    response = scene.post(EXTRACT_AUDIO_ROUTE, {"video_path": VIDEO_A})

    assert response.status_code == 201
    assert response.json() == {
        "ok": False,
        "error": "音频抽取失败：ffmpeg 退出码 1：decoder exploded",
    }


def test_抽音_静音那趟失败_只加warnings(scene: _Scene, monkeypatch) -> None:
    """静音视频那趟失败 ⇒ `warnings:["silent_video_failed"]`，**音频照回**。

    两趟彼此独立：第二趟整段包在自己的 try 里。
    """
    # ⚠️ 真要"静音那趟失败"，**两趟都得失败**：第一趟（`-c:v copy`）失败会被
    # `removeAudio` 吞掉并回退 libx264，第二趟才是它的最终结局。
    _install(
        monkeypatch,
        _FakeTools(
            ffmpeg_fail_on={
                2: FfmpegFailedError("ffmpeg", 1, "muxer broke"),
                3: FfmpegFailedError("ffmpeg", 1, "re-encode broke"),
            }
        ),
    )

    response = scene.post(EXTRACT_AUDIO_ROUTE, {"video_path": VIDEO_A})

    assert response.status_code == 201
    assert response.json() == {
        "ok": True,
        "path": f"{MEDIA_EDIT_OUTPUT_SUBDIR}/a-audio.mp3",
        "warnings": ["silent_video_failed"],
    }
    # 静音那一件没落盘 ⇒ 只有音频一行资产 ＋ 一行依赖。
    assert scene.rows("SELECT count(*) FROM assets")[0][0] == 2  # 源素材 ＋ 音频
    assert scene.rows("SELECT count(*) FROM asset_dependencies")[0][0] == 1


def test_抽音_去音无损失败_回退libx264(scene: _Scene, monkeypatch) -> None:
    """去音第一趟（`-c:v copy`）失败 ⇒ 回退重编 libx264。

    判据是**第二趟的参数**：`-c:v libx264 -preset fast -crf 20 -pix_fmt yuv420p`。
    """
    tools = _install(
        monkeypatch,
        _FakeTools(ffmpeg_fail_on={2: FfmpegFailedError("ffmpeg", 1, "vp9 into mp4")}),
    )

    scene.post(EXTRACT_AUDIO_ROUTE, {"video_path": VIDEO_A})

    assert tools.ffmpeg_calls[2][0:2] == ["-i", str(scene.workspace / VIDEO_A)]
    assert tools.ffmpeg_calls[2][2:] == [
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        "-y",
        tools.ffmpeg_calls[2][-1],
    ]
    assert Path(tools.ffmpeg_calls[2][-1]).name == f"a{MUTED_SUFFIX}.mp4"


def test_抽音_体校验_400(scene: _Scene, monkeypatch) -> None:
    """F-03 的 DTO：`video_path` 必填非空；`filename`／`source_node_id` 选填。"""
    _install(monkeypatch, _FakeTools())

    missing = scene.post(EXTRACT_AUDIO_ROUTE, {})
    assert missing.status_code == 400
    assert missing.json() == {
        "code": INVALID_REQUEST_CODE,
        "message": "video_path should not be empty",
    }

    extra = scene.post(
        EXTRACT_AUDIO_ROUTE, {"video_path": VIDEO_A, "keep_audio": True}
    )
    assert extra.status_code == 400
    assert extra.json() == {
        "code": INVALID_REQUEST_CODE,
        "message": "property keep_audio should not exist",
    }


# ══════════════════════════════════════════════════════════════════════
# ASR 三条（F-05 / F-14 / F-15）——★ 三个形状各不相同，别统一
# ══════════════════════════════════════════════════════════════════════
#
# | 路由 | 用例族 | DTO |
# |---|---|---|
# | `POST /api/edit/asr` | F-05 | `AsrDto` |
# | `POST /api/edit/asr-mediakit` | F-14 | `AsrMediaKitDto` |
# | `POST /api/edit/asr-whisper` | F-15 | `AsrWhisperDto` |
#
# **三个形状的差别（本族最容易被"统一"掉的地方）**：
#
# | 维度 | F-05 | F-14 | F-15 |
# |---|---|---|---|
# | 成功回体 | `{ok,text,segments(+词级 words),provider}` | `{ok,path,duration}` | `{ok,path,duration}` |
# | 错误面 | **抛**（带云那一跳的状态码） | **in-band**（HTTP 仍 201，`error_code:"backend_error"`） | 同 F-14 |
# | 入参 | 只吃 `audio_path`（必填非空）＋ `language` ＋ `total_duration` | 二选一 ＋ `language`（**限 auto/zh/en**）＋ `filename` 必填 ＋ `source_node_id` ＋ `record_asset` | 二选一 ＋ `filename` 必填 ＋ `source_node_id` ＋ `record_asset`（★ **无 language**） |
# | 落盘 | **不落** | 写 SRT ＋ 登记 | 写 SRT ＋ 登记 |
#
# ★ **执行体那一层是本包自定**（选轨），见 `tests/canvas/test_asr_transcriber.py`；
# 本文件只钉**路由／DTO／回体／状态码／错误面**这五层。


def _install_track(monkeypatch, transcriber: Any) -> Any:
    """把选轨口换成替身（三条路由都过 `resolve_asr_transcriber()`）。"""
    monkeypatch.setattr(
        media_edit, "resolve_asr_transcriber", lambda *args, **kwargs: transcriber
    )
    return transcriber


class _FakeTranscriber:
    """转写替身：记下每一次 `AsrJob`，按脚本回结果或抛。"""

    name = "fake"

    def __init__(
        self, *, transcript: Any = None, error: BaseException | None = None
    ) -> None:
        self.jobs: list[Any] = []
        self.transcript = (
            transcript if transcript is not None else AsrTranscript(text="", segments=())
        )
        self.error = error

    async def transcribe(self, job: Any) -> Any:
        self.jobs.append(job)
        if self.error is not None:
            raise self.error
        return self.transcript


def _transcript() -> AsrTranscript:
    return AsrTranscript(
        text="整段原文",
        segments=(
            AsrSegment(
                start=0.0,
                end=1.5,
                text="第一句",
                words=(AsrWord(word="第一", start=0.0, end=0.8),),
            ),
            AsrSegment(start=1.5, end=2.0, text="第二句"),
        ),
        provider="fake-provider",
        duration=2.0,
        # P-51：本地轨回的是**生效 culture**（不是请求占位值 `zh`）。
        language="zh-CN",
    )


MASKED_SRT = (
    "1\n00:00:00,000 --> 00:00:01,500\n第一句\n\n"
    "2\n00:00:01,500 --> 00:00:02,000\n第二句\n"
)


def test_三条ASR路径写死() -> None:
    """路径**全等**断言一次。"""
    assert ASR_ROUTE == "/api/edit/asr"
    assert ASR_MEDIAKIT_ROUTE == "/api/edit/asr-mediakit"
    assert ASR_WHISPER_ROUTE == "/api/edit/asr-whisper"


# ── F-05 ────────────────────────────────────────────────────────────────


def test_ASR_成功_201_回体加生效language(scene: _Scene, monkeypatch) -> None:
    """`{ok:true, text, segments:[{start,end,segment_description,words:[…]}], provider[,language]}`
    ——★ `segment_description` 装的是段的文本。

    ★ P-51：本地轨的 `AsrTranscript.language` 是**生效 culture**（如 `zh-CN`）⇒ 回体补
    这一格；云端拿不到时不补（键整个不在，与 `provider` 同一口径）。

    **不落盘**：输出目录跑完一个文件都不多（这条不写 SRT、不登记）。
    """
    tools = _install(monkeypatch, _FakeTools())
    transcriber = _install_track(monkeypatch, _FakeTranscriber(transcript=_transcript()))

    response = scene.post(ASR_ROUTE, {"audio_path": AUDIO, "language": "zh"})

    assert response.status_code == 201
    assert response.json() == {
        "ok": True,
        "text": "整段原文",
        "segments": [
            {
                "start": 0.0,
                "end": 1.5,
                "segment_description": "第一句",
                "words": [{"word": "第一", "start": 0.0, "end": 0.8}],
            },
            {
                "start": 1.5,
                "end": 2.0,
                "segment_description": "第二句",
                "words": [],
            },
        ],
        "provider": "fake-provider",
        "language": "zh-CN",
    }
    job = transcriber.jobs[0]
    # `safeResolveAllowAbsolute`——相对路径解析成**工作区下的绝对路径**。
    assert job.media_path == str(scene.workspace / AUDIO)
    assert job.is_video is False
    assert job.language == "zh"
    assert job.total_duration is None
    # 这条不跑 ffmpeg、不落盘：
    assert tools.ffmpeg_calls == []
    assert list((scene.workspace / MEDIA_EDIT_OUTPUT_SUBDIR).glob("*")) == []


def test_ASR_拿不到生效language_不回空键(scene: _Scene, monkeypatch) -> None:
    """云轨回体没有 language ⇒ F-05 **不补 `language` 键**（不拿 `null` 冒充"知道"）。

    与 `provider` 缺省时整个键不在是同一口径（`JSON.stringify` 会丢掉 `undefined` 值）。
    """
    _install(monkeypatch, _FakeTools())
    _install_track(
        monkeypatch,
        _FakeTranscriber(
            transcript=AsrTranscript(text="", segments=(), provider="fake-provider")
        ),
    )

    response = scene.post(ASR_ROUTE, {"audio_path": AUDIO, "language": "zh"})

    assert response.status_code == 201
    assert "language" not in response.json()


def test_ASR_绝对路径_放行(scene: _Scene, monkeypatch, tmp_path: Path) -> None:
    """★ `safeResolveAllowAbsolute`：**绝对路径不进越界闸**。

    与同族的 F-01／F-02／F-03 相反（那三条走 `safeResolve`），别"统一"。
    """
    _install(monkeypatch, _FakeTools())
    outside = tmp_path / "outside.mp3"
    outside.write_bytes(b"x")
    transcriber = _install_track(monkeypatch, _FakeTranscriber())

    response = scene.post(ASR_ROUTE, {"audio_path": str(outside)})

    assert response.status_code == 201
    assert transcriber.jobs[0].media_path == str(outside)


def test_ASR_相对路径越界_400(scene: _Scene, monkeypatch) -> None:
    """相对路径仍走 `safeResolve` ⇒ 越界抛那句 ⇒ 400。"""
    _install(monkeypatch, _FakeTools())
    _install_track(monkeypatch, _FakeTranscriber())

    response = scene.post(ASR_ROUTE, {"audio_path": "../outside.mp3"})

    assert response.status_code == 400
    assert response.json() == {
        "code": PATH_TRAVERSAL_CODE,
        "message": "检测到路径越界：../outside.mp3",
    }


def test_ASR_体校验_400_与多带键(scene: _Scene, monkeypatch) -> None:
    """`AsrDto` 三键：`audio_path` 必填非空；`language` 选填字符串。

    ★ `total_duration` 只有 `@IsOptional()`、**没有类型校验器**（只挂了
    `design:type Number` 这一格元数据）⇒ **任何类型都放行**——别自己加校验。
    """
    _install(monkeypatch, _FakeTools())
    _install_track(monkeypatch, _FakeTranscriber())

    missing = scene.post(ASR_ROUTE, {})
    assert missing.status_code == 400
    assert missing.json() == {
        "code": INVALID_REQUEST_CODE,
        "message": "audio_path should not be empty",
    }

    # ★ 次序那一格：`[IsString, IsNotEmpty]` **反着注册** ⇒ `IsNotEmpty` 先跑，而
    # `isNotEmpty(5)` 是**真**（`5 !== "" && 5 !== null && 5 !== undefined`）⇒ 轮到
    # `IsString` 报这句。别把它读成"必填非空会先报"。
    wrong_type = scene.post(ASR_ROUTE, {"audio_path": 5})
    assert wrong_type.json()["message"] == "audio_path must be a string"

    bad_language = scene.post(ASR_ROUTE, {"audio_path": AUDIO, "language": 7})
    assert bad_language.json()["message"] == "language must be a string"

    extra = scene.post(ASR_ROUTE, {"audio_path": AUDIO, "video_path": VIDEO_A})
    assert extra.json() == {
        "code": INVALID_REQUEST_CODE,
        "message": "property video_path should not exist",
    }

    # `total_duration` 没有校验器 ⇒ 字符串也过。
    loose = scene.post(ASR_ROUTE, {"audio_path": AUDIO, "total_duration": "9"})
    assert loose.status_code == 201


def test_ASR_云未配置_500_带码(scene: _Scene, monkeypatch) -> None:
    """没配凭据 ⇒ 500 ＋ `ASR_UNAVAILABLE` ＋ 一句能照着做的（**本仓新增的状态**）。

    对应物是本族 ffmpeg 那条 `FFMPEG_UNAVAILABLE`（`src/server/routers/media_edit.py`
    模块 docstring 的错误体口径）。
    """
    _install(monkeypatch, _FakeTools())
    _install_track(
        monkeypatch,
        _FakeTranscriber(
            error=AsrNotConfiguredError("云端 ASR 未配置：请设置 MINIMAX_CLOUD_BASE_URL")
        ),
    )

    response = scene.post(ASR_ROUTE, {"audio_path": AUDIO})

    assert response.status_code == 500
    assert response.json() == {
        "code": ASR_UNAVAILABLE_CODE,
        "message": "云端 ASR 未配置：请设置 MINIMAX_CLOUD_BASE_URL",
    }


def test_ASR_上游失败_状态码透传(scene: _Scene, monkeypatch) -> None:
    """★ F-05 的错误面是**抛、带上面那一跳的状态码**——
    体是 `{ok:false,error}`（上游服务的 HttpException 体原样出网）。"""
    _install(monkeypatch, _FakeTools())
    _install_track(
        monkeypatch,
        _FakeTranscriber(
            error=AsrUpstreamError("Cloud ASR failed: boom", status_code=502)
        ),
    )

    response = scene.post(ASR_ROUTE, {"audio_path": AUDIO})

    assert response.status_code == 502
    assert response.json() == {"ok": False, "error": "Cloud ASR failed: boom"}


def test_ASR_ffmpeg没配_500_FFMPEG_UNAVAILABLE(scene: _Scene, monkeypatch) -> None:
    """本地轨要抽音 ⇒ ffmpeg 没配时那一格归同族既有的 `FFMPEG_UNAVAILABLE`。"""
    _install(monkeypatch, _FakeTools())
    _install_track(
        monkeypatch, _FakeTranscriber(error=FfmpegNotConfiguredError("ffmpeg"))
    )

    response = scene.post(ASR_ROUTE, {"audio_path": AUDIO})

    assert response.status_code == 500
    assert response.json()["code"] == FFMPEG_UNAVAILABLE_CODE


# ── F-14 ────────────────────────────────────────────────────────────────


def test_asr_mediakit_成功_201_写SRT并登记(scene: _Scene, monkeypatch) -> None:
    """`{ok:true, path, duration}` ＋ SRT 落盘 ＋ 资产登记。

    SRT 正文全等（`cuesToSrt`：序号／时间戳／正文，块间空行，
    收尾一个换行）；时间戳是 `hh:mm:ss,mmm`（毫秒 `padStart(3,"0")`）。
    """
    _install(monkeypatch, _FakeTools())
    _install_track(monkeypatch, _FakeTranscriber(transcript=_transcript()))
    source = scene.vault.enroll_asset(str(scene.workspace / AUDIO))
    assert source.record is not None

    response = scene.post(
        ASR_MEDIAKIT_ROUTE,
        {
            "audio_path": AUDIO,
            "language": "zh",
            "filename": "字幕",
            "source_node_id": SOURCE_NODE_ID,
        },
    )

    assert response.status_code == 201
    expected_path = f"{MEDIA_EDIT_OUTPUT_SUBDIR}/字幕.srt"
    assert response.json() == {"ok": True, "path": expected_path, "duration": 2.0}
    srt = (scene.workspace / expected_path).read_text(encoding="utf-8")
    assert srt == MASKED_SRT

    child = scene.vault.get_by_path(expected_path)
    assert child is not None
    rows = scene.rows("SELECT parent_id, role, input_index FROM asset_dependencies")
    assert rows == [(source.record["id"], ASSET_ROLE_SOURCE, 0)]


def test_asr_mediakit_二选一_400(scene: _Scene, monkeypatch) -> None:
    """控制器级 assert：**同给或都不给都 400**，
    消息全等 `Exactly one of video_path or audio_path must be provided`。"""
    _install(monkeypatch, _FakeTools())
    _install_track(monkeypatch, _FakeTranscriber())

    neither = scene.post(ASR_MEDIAKIT_ROUTE, {"filename": "x"})
    assert neither.status_code == 400
    assert neither.json() == {
        "code": INVALID_REQUEST_CODE,
        "message": "Exactly one of video_path or audio_path must be provided",
    }

    both = scene.post(
        ASR_MEDIAKIT_ROUTE,
        {"video_path": VIDEO_A, "audio_path": AUDIO, "filename": "x"},
    )
    assert both.status_code == 400
    assert both.json() == neither.json()

    # ★ 空串也算"没给"（判据是"字符串且长度 > 0"）。
    empty = scene.post(
        ASR_MEDIAKIT_ROUTE, {"video_path": "", "audio_path": AUDIO, "filename": "x"}
    )
    assert empty.status_code == 201


def test_asr_mediakit_体校验_400(scene: _Scene, monkeypatch) -> None:
    """`AsrMediaKitDto` 六键：`filename` 必填非空；
    `language` 限 auto/zh/en；`record_asset` 必须布尔。"""
    _install(monkeypatch, _FakeTools())
    _install_track(monkeypatch, _FakeTranscriber())

    missing = scene.post(ASR_MEDIAKIT_ROUTE, {"audio_path": AUDIO})
    assert missing.json() == {
        "code": INVALID_REQUEST_CODE,
        "message": "filename should not be empty",
    }

    bad_language = scene.post(
        ASR_MEDIAKIT_ROUTE,
        {"audio_path": AUDIO, "filename": "x", "language": "ja"},
    )
    assert bad_language.json() == {
        "code": INVALID_REQUEST_CODE,
        "message": "language must be one of the following values: auto, zh, en",
    }

    bad_flag = scene.post(
        ASR_MEDIAKIT_ROUTE, {"audio_path": AUDIO, "filename": "x", "record_asset": 1}
    )
    assert bad_flag.json()["message"] == "record_asset must be a boolean value"

    extra = scene.post(
        ASR_MEDIAKIT_ROUTE, {"audio_path": AUDIO, "filename": "x", "language2": "zh"}
    )
    assert extra.json() == {
        "code": INVALID_REQUEST_CODE,
        "message": "property language2 should not exist",
    }


def test_asr_mediakit_inband失败_仍201(scene: _Scene, monkeypatch) -> None:
    """★ in-band：六处 `{ok:false, error, error_code:"backend_error"}`＋ catch-all
    `MediaKit ASR 失败：${msg}`——**HTTP 仍是 201**。"""
    _install(monkeypatch, _FakeTools())

    _install_track(
        monkeypatch,
        _FakeTranscriber(
            error=AsrInBandError("Cannot determine audio duration for billing")
        ),
    )
    specific = scene.post(ASR_MEDIAKIT_ROUTE, {"audio_path": AUDIO, "filename": "x"})
    assert specific.status_code == 201
    assert specific.json() == {
        "ok": False,
        "error": "Cannot determine audio duration for billing",
        "error_code": "backend_error",
    }

    _install_track(
        monkeypatch, _FakeTranscriber(error=AsrUpstreamError("连不上", status_code=502))
    )
    catch_all = scene.post(ASR_MEDIAKIT_ROUTE, {"audio_path": AUDIO, "filename": "y"})
    assert catch_all.status_code == 201
    assert catch_all.json() == {
        "ok": False,
        "error": "MediaKit ASR 失败：连不上",
        "error_code": "backend_error",
    }


def test_asr_mediakit_不记资产_落中间目录(scene: _Scene, monkeypatch) -> None:
    """`record_asset === false` ⇒ SRT 落 `.stardust/subtitle-intermediates` 且**不登记**。"""
    _install(monkeypatch, _FakeTools())
    _install_track(monkeypatch, _FakeTranscriber(transcript=_transcript()))

    response = scene.post(
        ASR_MEDIAKIT_ROUTE,
        {"audio_path": AUDIO, "filename": "中间", "record_asset": False},
    )

    assert response.status_code == 201
    expected_path = f"{SUBTITLE_INTERMEDIATES_SUBDIR}/中间.srt"
    assert response.json()["path"] == expected_path
    assert (scene.workspace / expected_path).read_text(encoding="utf-8") == MASKED_SRT
    assert scene.rows("SELECT count(*) FROM assets")[0][0] == 1  # 只有源素材
    assert scene.rows("SELECT count(*) FROM asset_dependencies")[0][0] == 0


# ── F-15 ────────────────────────────────────────────────────────────────


def test_asr_whisper_成功_201_写SRT并登记(scene: _Scene, monkeypatch) -> None:
    """`{ok:true, path, duration}`——★ `duration` 与 F-14 **不同源**：

    F-14 取云回体的 `result.duration`，F-15 是**本地探输入**那一路
    （`probeVideo(localInputPath)`）⇒ 本用例喂 ffprobe 替身的 2.0。
    """
    tools = _install(monkeypatch, _FakeTools())
    tools.probes = {"a.mp4": _probe_stdout(duration="7.25")}
    _install_track(
        monkeypatch,
        _FakeTranscriber(
            transcript=AsrTranscript(
                text="",
                segments=(
                    AsrSegment(start=0.0, end=1.5, text="第一句"),
                    AsrSegment(start=1.5, end=2.0, text="第二句"),
                ),
            )
        ),
    )

    response = scene.post(
        ASR_WHISPER_ROUTE, {"video_path": VIDEO_A, "filename": "whisper"}
    )

    assert response.status_code == 201
    expected_path = f"{MEDIA_EDIT_OUTPUT_SUBDIR}/whisper.srt"
    # ★ 7.25 来自**探输入**那一跳（不是转写结果里的 2.0）——这一条钉的就是"不同源"。
    assert response.json() == {"ok": True, "path": expected_path, "duration": 7.25}
    assert (scene.workspace / expected_path).read_text(encoding="utf-8") == MASKED_SRT
    assert [Path(call[-1]).name for call in tools.probe_calls] == ["a.mp4"]


def test_asr_whisper_无language这一键(scene: _Scene, monkeypatch) -> None:
    """★ F-15 的 DTO **没有 `language`**（`AsrWhisperDto` 五键）
    ——多带这个键 ⇒ 白名单 400（与 F-14 的差别钉在这一条上）。"""
    _install(monkeypatch, _FakeTools())
    _install_track(monkeypatch, _FakeTranscriber())

    response = scene.post(
        ASR_WHISPER_ROUTE, {"audio_path": AUDIO, "filename": "x", "language": "zh"}
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST_CODE,
        "message": "property language should not exist",
    }


def test_asr_whisper_inband失败_仍201(scene: _Scene, monkeypatch) -> None:
    """catch-all 那句是 `Whisper ASR 失败：${msg}`——与 F-14 不同字面。"""
    _install(monkeypatch, _FakeTools())
    _install_track(
        monkeypatch, _FakeTranscriber(error=AsrUpstreamError("连不上", status_code=503))
    )

    response = scene.post(ASR_WHISPER_ROUTE, {"audio_path": AUDIO, "filename": "x"})

    assert response.status_code == 201
    assert response.json() == {
        "ok": False,
        "error": "Whisper ASR 失败：连不上",
        "error_code": "backend_error",
    }


# ── 占位卡三态（`addPlaceholder` / `cleanupPlaceholder` / `failPlaceholder`）──


def _placeholder_nodes(scene: _Scene) -> list[dict[str, Any]]:
    return [
        node
        for node in scene.canvas()["nodes"]
        if isinstance(node.get("data"), dict) and "status" in node["data"]
    ]


def test_asr_mediakit_占位卡_成功即清掉(scene: _Scene, monkeypatch) -> None:
    """有 `source_node_id` ⇒ 先建占位卡（`model:"mediakit-asr"`、`mediaType:"file"`），
    成功后 `cleanupPlaceholder` 收掉。"""
    _install(monkeypatch, _FakeTools())
    _install_track(monkeypatch, _FakeTranscriber(transcript=_transcript()))
    added: list[dict[str, Any]] = []
    cleaned: list[str] = []

    async def spy_add(service, **kwargs):  # noqa: ANN001
        added.append(kwargs)
        from canvas.placeholder_lifecycle import add_placeholder as real

        return await real(service, **kwargs)

    async def spy_cleanup(service, placeholder_id):  # noqa: ANN001
        cleaned.append(placeholder_id)
        from canvas.generation_lifecycle import cleanup_placeholder as real

        return await real(service, placeholder_id)

    monkeypatch.setattr(media_edit, "add_placeholder", spy_add)
    monkeypatch.setattr(media_edit, "cleanup_placeholder", spy_cleanup)

    response = scene.post(
        ASR_MEDIAKIT_ROUTE,
        {
            "audio_path": AUDIO,
            "filename": "带卡",
            "source_node_id": SOURCE_NODE_ID,
        },
    )

    assert response.status_code == 201
    assert added == [
        {
            "source_node_id": SOURCE_NODE_ID,
            "prompt": "",
            "model": "mediakit-asr",
            "media_type": "file",
        }
    ]
    assert len(cleaned) == 1 and isinstance(cleaned[0], str) and cleaned[0]
    # 卡被收掉 ⇒ 画布上不留 generating/error 的节点。
    assert _placeholder_nodes(scene) == []


def test_asr_whisper_失败_占位卡翻错态(scene: _Scene, monkeypatch) -> None:
    """失败 ⇒ `failPlaceholder(id, <那句>)`——画布上留一张 error 卡。"""
    _install(monkeypatch, _FakeTools())
    _install_track(
        monkeypatch,
        _FakeTranscriber(error=AsrInBandError("视频无音轨")),
    )

    response = scene.post(
        ASR_WHISPER_ROUTE,
        {
            "audio_path": AUDIO,
            "filename": "翻错",
            "source_node_id": SOURCE_NODE_ID,
        },
    )

    assert response.status_code == 201
    assert response.json()["error"] == "视频无音轨"
    cards = _placeholder_nodes(scene)
    assert [card["data"]["status"] for card in cards] == ["error"]
    assert cards[0]["data"]["errorMessage"] == "视频无音轨"
    assert cards[0]["data"]["model"] == "whisper-asr"


def test_asr_mediakit_无源节点_不建卡(scene: _Scene, monkeypatch) -> None:
    """`source_node_id` 不给 ⇒ 一个卡都不建（`req.source_node_id ? … : null`）。"""
    _install(monkeypatch, _FakeTools())
    _install_track(monkeypatch, _FakeTranscriber(transcript=_transcript()))

    scene.post(ASR_MEDIAKIT_ROUTE, {"audio_path": AUDIO, "filename": "无卡"})

    assert _placeholder_nodes(scene) == []


# ── 订正（2026-10-03）：provider 丢键 ＋ F-15 的文案（route 那一维）──


def test_ASR_缺provider_回体丢这一键(scene: _Scene, monkeypatch) -> None:
    """★ 云轨没回 provider 时该值是 `undefined`
    ⇒ 序列化把这个键**整个丢掉**（不是回 `null`）。"""
    _install(monkeypatch, _FakeTools())
    _install_track(
        monkeypatch,
        _FakeTranscriber(
            transcript=AsrTranscript(
                text="没有 provider",
                segments=(AsrSegment(start=0.0, end=1.0, text="甲"),),
            )
        ),
    )

    response = scene.post(ASR_ROUTE, {"audio_path": AUDIO})

    assert response.status_code == 201
    assert response.json() == {
        "ok": True,
        "text": "没有 provider",
        "segments": [
            {
                "start": 0.0,
                "end": 1.0,
                "segment_description": "甲",
                "words": [],
            }
        ],
    }
    assert "provider" not in response.json()


def _write_audio(scene: _Scene) -> None:
    (scene.workspace / AUDIO).write_bytes(b"real-bytes")


# ── ★ 线程纪律：SRT 目录解析不许跑在事件循环线程 ─────────────────────────
#
# 牙的实测：把 `_asr_srt_directory(...)` 改回直调 ⇒ 红；恢复后绿。
# 判法与 `test_memory_routes_threading.py` 同源：pytest-asyncio 循环线程 ==
# 当前线程，`recorded[0] != threading.get_ident()`。


async def test_asr写srt目录解析跑在worker线程(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """改坏它：`_asr_srt_directory`（`mkdir` + 路径拼装）直跑在事件循环线程。"""
    recorded: list[int] = []

    def recorder(workspace_dir: str, *, record_asset: Any) -> Path:
        recorded.append(threading.get_ident())
        assert workspace_dir == str(tmp_path)
        assert record_asset is False
        return tmp_path

    monkeypatch.setattr(media_edit, "_asr_srt_directory", recorder)
    service = SimpleNamespace(workspace_dir=tmp_path)

    relative = await media_edit._asr_write_srt(
        service,
        filename="threads",
        record_asset=False,
        cues=[(0.0, 1.0, "hi")],
    )

    assert relative == "threads.srt"
    assert recorded, "_asr_srt_directory 没被调到"
    assert recorded[0] != threading.get_ident(), (
        "_asr_srt_directory 直跑在事件循环线程上（阻塞 I/O 回归）"
    )
