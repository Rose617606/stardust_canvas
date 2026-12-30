r"""六个媒体工具（含 `select_image_recipe`）的**协议级**用例：真 MCP 客户端 ↔ 工具 ↔ 真路由。

骨架与"真到哪一层"见 `tests/mcp_server/harness.py`。

| 用例组 | 真到哪一层 | 说明 |
|---|---|---|
| `ffmpeg` | **真跑本机 ffmpeg** ＋ 真路由（入册 ＋ 上画布） | 探针支与产物支各一趟；护栏各一条 |
| `merge_videos` | 真跑本机 ffmpeg（路由自己调） | 两段真片段拼一次 |
| `media_transcribe` | 真路由（ASR 上游用**假转写器**替身） | 歌词支的文本/计数/落点全走真路 |
| `voice_prepare` | 真路由（TTS 上游用**假合成器**替身） | 过滤 ＋ 八键映射 ＋ 批次总账 |
| `subtitle_format` / `select_image_recipe` | 不落到任何一层（尚未实现） | 只钉"回可读失败、不假装" |

★ "假上游"只换**最外层那个适配器**（ASR 转写器 / TTS 合成器），中间的路由、服务、
落盘、计费口径全是真的——这与"整条链 mock 掉"是两回事（后者测不到接线）。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from canvas.asr_transcriber import AsrSegment, AsrTranscript
from tests.mcp_server.harness import mcp_against_real_canvas

# 一段短到能秒出的测试片（`lavfi` 的 testsrc，无需外部素材）。
CLIP_SECONDS = "0.6"
CLIP_SIZE = "64x64"


async def _make_clip(path: Path, *, with_audio: bool = False) -> None:
    """用**本机 ffmpeg** 现造一段测试片（不动仓库里的任何素材）。"""
    from mcp_server.ffmpeg_runner import ffmpeg_executable

    args = [
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=duration={CLIP_SECONDS}:size={CLIP_SIZE}:rate=10",
    ]
    if with_audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={CLIP_SECONDS}"]
    args += ["-pix_fmt", "yuv420p", str(path)]
    process = await asyncio.create_subprocess_exec(
        ffmpeg_executable(),
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _stdout, stderr = await process.communicate()
    assert process.returncode == 0, stderr.decode("utf-8", "replace")[-800:]
    assert path.is_file()


def _text(result: Any) -> str:
    """结果里的那一段文本。"""
    return result.content[0].text


# ── `ffmpeg`：真跑 ＋ 护栏 ──────────────────────────────────────────


async def test_ffmpeg_dry_run探针真跑一次不产文件(tmp_path: Path) -> None:
    """改坏它：探针支也拼输出路径 —— `-f null` 会留下一个 0 字节文件。"""
    clip = tmp_path / "clip.mp4"
    await _make_clip(clip)
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "ffmpeg", {"args": ["-i", str(clip), "-f", "null"], "filename": "probe"}
        )
        assert result.is_error is False, _text(result)
        body = result.structured_content
        assert set(body) == {"probe"}
        # 真 ffmpeg 的流信息在 stderr 里（探针支把两路合并出网）。
        assert "Stream #0:0" in body["probe"] or "Video:" in body["probe"]
        # 探针不产文件 ⇒ 画布上没有新节点。
        listed = await session.call_tool("canvas_list_nodes", {})
        assert listed.structured_content["count"] == 0


async def test_ffmpeg_产物支入册并上画布(tmp_path: Path) -> None:
    """改坏它：只写文件不入册 ⇒ agent 拿到一个路径，而画布上什么都没有（护栏 5）。"""
    clip = tmp_path / "clip.mp4"
    await _make_clip(clip)
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "ffmpeg",
            {
                "args": ["-i", str(clip), "-c:v", "copy"],
                "output_type": "video",
                "filename": "copied",
            },
        )
        assert result.is_error is False, _text(result)
        body = result.structured_content
        assert set(body) == {"path"}
        # `path` 是**工作区相对**路径，且文件真在工作区里。
        assert body["path"].startswith("copied") and body["path"].endswith(".mp4")
        assert (tmp_path / body["path"]).is_file()
        # 画布上自动出现那个节点。
        listed = await session.call_tool("canvas_list_nodes", {})
        assert listed.structured_content["count"] == 1
        assert listed.structured_content["nodes"][0]["name"] == body["path"]


async def test_ffmpeg_尾输出路径被丢掉仍成功(tmp_path: Path) -> None:
    """改坏它：不丢 ⇒ 命令行里出现两个输出位，ffmpeg 报错、而这本该成功。"""
    clip = tmp_path / "clip.mp4"
    await _make_clip(clip)
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "ffmpeg",
            {
                "args": ["-i", str(clip), "-c:v", "copy", str(tmp_path / "客户写的.mp4")],
                "filename": "stripped",
            },
        )
        assert result.is_error is False, _text(result)
        assert result.structured_content["path"].startswith("stripped")


@pytest.mark.parametrize(
    ("args", "fragment"),
    [
        (
            ["-i", "in.mp4", "-filter_complex=scale=2", "-c:a", "aac"],
            "Invalid FFmpeg option syntax",
        ),
        (
            ["-i", "in.mp4", "-filter_complex_script", "graph.txt"],
            "File-based FFmpeg filter",
        ),
        (
            ["-i", "in.mp4", "-i", "b.mp4", "-filter_complex", "concat=n=2:v=1:a=0"],
            "Generic video concat is not allowed",
        ),
        # 装不下的编码器（护栏 1 的"当场拒"）：`output_type` 缺省 video ⇒ `.mp4` 装不下 pcm。
        (
            ["-i", "in.mp4", "-c:a", "pcm_s16le"],
            "ffmpeg 编解码器/容器不兼容",
        ),
    ],
)
async def test_ffmpeg_护栏各回一句可读错(
    tmp_path: Path, args: list[str], fragment: str
) -> None:
    """改坏它：护栏不生效 ⇒ 这些命令会真的跑起来（`-filter_complex` 那些尤其危险）。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool("ffmpeg", {"args": args, "filename": "x"})
        assert result.is_error is True
        assert _text(result).startswith("Error: ")
        assert fragment in _text(result)


async def test_ffmpeg_嵌音形状必须给replace_node_id(tmp_path: Path) -> None:
    """改坏它：放行 ⇒ 画布上同时留着中间件与成品（两张卡）。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "ffmpeg",
            {
                "args": ["-i", "v.mp4", "-i", "a.mp3", "-c:v", "copy", "-c:a", "aac"],
                "filename": "mux",
            },
        )
        assert result.is_error is True
        assert "audio-replacement mux must finalize the temporary canvas video" in _text(
            result
        )


async def test_ffmpeg_替换旧节点只留成品(tmp_path: Path) -> None:
    """`replace_node_id` 落地为"建新节点 + 删旧节点"（本仓无原位替换口）。

    改坏它：接了 `replace_node_id` 却什么都不删 ⇒ 画布上两张卡（正是那条护栏要防的）。
    """
    first = tmp_path / "one.mp4"
    second = tmp_path / "two.mp4"
    await _make_clip(first)
    await _make_clip(second)
    async with mcp_against_real_canvas(tmp_path) as session:
        original = await session.call_tool(
            "ffmpeg",
            {"args": ["-i", str(first), "-c:v", "copy"], "filename": "raw"},
        )
        assert original.is_error is False, _text(original)
        placed = await session.call_tool("canvas_list_nodes", {})
        old_node_id = placed.structured_content["nodes"][0]["id"]

        replaced = await session.call_tool(
            "ffmpeg",
            {
                "args": ["-i", str(second), "-c:v", "copy"],
                "filename": "final",
                "replace_node_id": old_node_id,
            },
        )
        assert replaced.is_error is False, _text(replaced)
        listed = await session.call_tool("canvas_list_nodes", {})
        assert [node["id"] for node in listed.structured_content["nodes"]] != [old_node_id]
        assert listed.structured_content["count"] == 1


async def test_ffmpeg_保留源节点时不删(tmp_path: Path) -> None:
    """`preserve_source_canvas_node=true` 的语义是"两张都留"——它盖过 `replace_node_id`。"""
    first = tmp_path / "one.mp4"
    second = tmp_path / "two.mp4"
    await _make_clip(first)
    await _make_clip(second)
    async with mcp_against_real_canvas(tmp_path) as session:
        original = await session.call_tool(
            "ffmpeg", {"args": ["-i", str(first), "-c:v", "copy"], "filename": "raw"}
        )
        old_node_id = original.structured_content and (
            await session.call_tool("canvas_list_nodes", {})
        ).structured_content["nodes"][0]["id"]
        result = await session.call_tool(
            "ffmpeg",
            {
                "args": ["-i", str(second), "-c:v", "copy"],
                "filename": "both",
                "replace_node_id": old_node_id,
                "preserve_source_canvas_node": True,
            },
        )
        assert result.is_error is False, _text(result)
        listed = await session.call_tool("canvas_list_nodes", {})
        assert listed.structured_content["count"] == 2


async def test_ffmpeg_drawtext坏换行在工具层就被拒(tmp_path: Path) -> None:
    """护栏 4b 在**工具层**（不是路由）：这条命令进不到 ffmpeg。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "ffmpeg",
            {"args": ["-i", "in.mp4", "-vf", "drawtext=text='上\\n下'"], "filename": "x"},
        )
        assert result.is_error is True
        assert "renders `\\n` as a literal" in _text(result)


# ── `merge_videos`（真拼两段）──────────────────────────────────────


async def test_merge_videos_真拼两段(tmp_path: Path) -> None:
    """改坏它：参数名与路由的请求校验对不上（回 400）或字段漏发 —— 这条就红。"""
    first = tmp_path / "a.mp4"
    second = tmp_path / "b.mp4"
    await _make_clip(first)
    await _make_clip(second)
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "merge_videos",
            {
                "video_paths": [str(first), str(second)],
                "filename": "merged",
                "scale_mode": "first",
            },
        )
        assert result.is_error is False, _text(result)
        body = result.structured_content
        assert set(body) == {"path"}
        assert (tmp_path / body["path"]).is_file()


async def test_merge_videos_路径不存在时路由拒(tmp_path: Path) -> None:
    """改坏它：不把路由的 4xx 翻成可读文本 —— agent 看到的是传输层异常。

    ⚠️ 只给一段那条走**不到路由**（schema 的 `minItems: 2` 先拦，文本是
    `Error: invalid arguments for merge_videos: …`）——那是另一个形状，见下一条用例。
    """
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "merge_videos",
            {"video_paths": ["missing-a.mp4", "missing-b.mp4"], "filename": "x"},
        )
        assert result.is_error is True
        assert _text(result).startswith("Error: ")
        assert "code:" in _text(result)  # 错误文案带码（`code:` 一并回给 agent）


async def test_merge_videos_只给一段时schema先拦(tmp_path: Path) -> None:
    """`minItems: 2` 由 schema 强制（`MERGE_VIDEO_PATHS_MIN`）——不足两段到不了路由。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "merge_videos", {"video_paths": ["only-one.mp4"], "filename": "x"}
        )
        assert result.is_error is True
        assert _text(result) == (
            "Error: invalid arguments for merge_videos: "
            "`video_paths` must have at least 2 item(s)"
        )


# ── `media_transcribe` ─────────────────────────────────────────────


class _FakeTranscriber:
    """只替**最外层那个适配器**（真路由 / 真服务 / 真落盘都还在）。"""

    name = "fake"

    async def transcribe(self, job: Any) -> AsrTranscript:
        return AsrTranscript(
            text="第一句。第二句。",
            segments=(
                AsrSegment(start=0.0, end=1.25, text="第一句。"),
                AsrSegment(start=1.25, end=2.5, text="[音乐]"),
                AsrSegment(start=2.5, end=3.0, text="第二句。"),
            ),
            provider="fake-provider",
            # P-51：本地轨回的是**生效 culture**（请求值 `zh` → 生效 `zh-CN`）。
            language="zh-CN",
        )


async def test_media_transcribe_歌词支真走路由(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """歌词支：段数 / 歌词数 / 落点全对上（`[` 开头的不算歌词）。"""
    from server.routers import media_edit as media_edit_router

    audio = tmp_path / "song.mp3"
    audio.write_bytes(b"not really audio")  # 假转写器不看内容，路由只做路径解析
    monkeypatch.setattr(
        media_edit_router, "resolve_asr_transcriber", lambda *args, **kwargs: _FakeTranscriber()
    )
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "media_transcribe",
            {"mode": "lyrics", "audio_path": str(audio), "total_duration": 3.0},
        )
        assert result.is_error is False, _text(result)
        body = result.structured_content
        assert body["mode"] == "lyrics"
        assert body["provider"] == "fake-provider"
        # P-51：歌词支同步带上生效 language（F-05 回体那一格）。
        assert body["language"] == "zh-CN"
        assert body["segment_count"] == 3
        assert body["lyric_count"] == 2  # `[音乐]` 那一段不算
        lyrics_path = Path(body["lyrics_path"])
        assert lyrics_path.name == "song_lyrics.txt"
        content = lyrics_path.read_text(encoding="utf-8")
        assert content.split("\n") == [
            "1. [0.00-1.25] 第一句。",
            "2. [1.25-2.50] [音乐]",
            "3. [2.50-3.00] 第二句。",
        ]


async def test_media_transcribe_两模式的自检各回原句() -> None:
    """两条自检句的措辞固定——参数名与文案都不许漂。"""
    from mcp_server.tools.media_v2 import media_transcribe

    lyrics = await media_transcribe(None, {"mode": "lyrics", "audio_path": "a.mp3"})  # type: ignore[arg-type]
    assert lyrics.content[0].text == (
        "Error: 歌词模式需要 audio_path 和 total_duration。"
    )
    subtitle = await media_transcribe(None, {"mode": "subtitle"})  # type: ignore[arg-type]
    assert subtitle.content[0].text == (
        "Error: 字幕模式需要 file_path。"
    )


async def test_media_transcribe_字幕支真走路由(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """字幕支：`record_asset=false` ＋ cue 计数（读的是真 SRT、走 `/api/files/content`）。"""
    from server.routers import media_edit as media_edit_router

    audio = tmp_path / "voice.mp3"
    audio.write_bytes(b"not really audio")
    written: dict[str, Any] = {}

    class _FakeTranscriberWithSrt(_FakeTranscriber):
        async def transcribe(self, job: Any) -> AsrTranscript:
            written["job"] = job
            return AsrTranscript(
                text="x",
                segments=(
                    AsrSegment(start=0.0, end=1.0, text="甲"),
                    AsrSegment(start=1.0, end=2.0, text="乙"),
                ),
                duration=2.0,
            )

    monkeypatch.setattr(
        media_edit_router,
        "resolve_asr_transcriber",
        lambda *args, **kwargs: _FakeTranscriberWithSrt(),
    )
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "media_transcribe",
            {
                "mode": "subtitle",
                "file_path": str(audio),
                "language": "zh",
                "filename": "cue",
            },
        )
        assert result.is_error is False, _text(result)
        body = result.structured_content
        assert body["mode"] == "subtitle"
        assert body["provider"] == "mediakit"
        assert body["source_srt_path"] == body["path"]
        # 两条段 ⇒ 两条 cue（真读回那份 SRT 数 `-->`）。
        assert body["cue_count"] == 2
        assert (tmp_path / body["path"]).is_file()


# ── `voice_prepare` ────────────────────────────────────────────────


class _FakeSynthesizer:
    """只替最外层适配器（真路由 / 真 DTO 闸 / 真响应形状都还在）。"""

    name = "fake"

    def __init__(self, voices: list[dict[str, Any]] | None = None) -> None:
        self._voices = voices if voices is not None else [
            {
                "voice_id": "v1",
                "name": "阿明",
                "language": "中文",
                "gender": "男",
                "age": "青年",
                "accent": "普通话",
                "description": "沉稳",
                "sample_audio": "https://example.invalid/v1.mp3",
                "extra_internal_field": "不该出网",
            },
            {
                "voice_id": "v2",
                "name": "小夏",
                "language": "中文",
                "gender": "女",
                "age": "青年",
                "accent": "普通话",
                "description": "清亮",
                "sample_audio": "https://example.invalid/v2.mp3",
            },
            {
                "voice_id": "v3",
                "name": "Lily",
                "language": "英语",
                "gender": "Female",
                "age": "青年",
                "accent": "US",
                "description": "bright",
                "sample_audio": "https://example.invalid/v3.mp3",
            },
        ]

    async def list_voices(self) -> tuple[dict[str, Any], ...]:
        return tuple(self._voices)

    async def clone_voice(self, request: Any) -> Any:
        raise AssertionError("本用例不该走到 clone")

    async def design_voice(self, request: Any) -> Any:
        raise AssertionError("本用例不该走到 design")


async def test_voice_prepare_按语言与性别过滤且只出八键(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """改坏它：不过滤 / 把内部字段也出网 —— 对外只给那八个键。

    ⚠️ 查询侧的 `language` / `gender` 都认 domestic 枚举那几档（中文…／女、男）；
    大小写不敏感那一步在 domestic 这一支没有可见面（值全是汉字），所以这里只钉
    "过滤 + 映射"两面。
    """
    from server.routers import voice_isolation as voice_router

    monkeypatch.setattr(
        voice_router, "resolve_tts_synthesizer", lambda: _FakeSynthesizer()
    )
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "voice_prepare",
            {
                "items": [
                    {"id": "role-1", "action": "search_catalog", "language": "中文"},
                    {"action": "search_catalog", "language": "中文", "gender": "女"},
                    {"action": "search_catalog", "language": "英语"},
                ]
            },
        )
        assert result.is_error is False, _text(result)
        body = result.structured_content
        assert body["ok"] is True
        assert (body["total"], body["successCount"], body["errorCount"]) == (3, 3, 0)
        assert body["failed"] == []
        first = body["results"][0]
        assert first["id"] == "role-1"
        assert [voice["voice_id"] for voice in first["voices"]] == ["v1", "v2"]
        assert first["total"] == 2
        # 八个键就是全部（多出来的 `extra_internal_field` 不出网）。
        assert set(first["voices"][0]) == {
            "voice_id",
            "name",
            "language",
            "gender",
            "age",
            "accent",
            "description",
            "sample_audio",
        }
        assert [voice["voice_id"] for voice in body["results"][1]["voices"]] == ["v2"]
        assert [voice["voice_id"] for voice in body["results"][2]["voices"]] == ["v3"]


async def test_voice_prepare_逐条自检与批次总账() -> None:
    """批内有一条不合规 ⇒ 其余各条拿"not run because batch validation failed"。"""
    from mcp_server.tools.media_v2 import voice_prepare

    result = await voice_prepare(
        None,  # type: ignore[arg-type]
        {
            "items": [
                {"action": "search_catalog"},  # 缺 language
                {"id": "r2", "action": "clone"},  # 缺 audio_path
                {"action": "design", "prompt": "温柔"},  # 缺 preview_text
            ]
        },
    )
    body = result.structured_content
    assert body["ok"] is False
    assert body["errorCount"] == 3
    assert body["results"][0]["error"] == (
        "items[0].language is required for action=search_catalog."
    )
    assert body["results"][1]["error"] == ("items[1].audio_path is required for action=clone.")
    assert body["results"][2]["error"] == (
        "items[2].prompt and preview_text are required for action=design."
    )
    assert body["failed"] == body["results"]


async def test_voice_prepare_克隆与设计两支的形状(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`clone` 的风险码那一支（非 0 ⇒ 逐条失败）与 `design` 的正常支。"""

    class _Synthesizer:
        name = "fake"

        async def list_voices(self) -> tuple[dict[str, Any], ...]:
            raise AssertionError("本用例不该列音色")

        async def clone_voice(self, request: Any) -> Any:
            class _Result:
                voice_id = "hub_abc"
                demo_audio = None
                input_sensitive_type = 2

            return _Result()

        async def design_voice(self, request: Any) -> Any:
            class _Result:
                voice_id = "design_1"
                trial_audio_url = "https://example.invalid/trial.mp3"

            return _Result()

    from server.routers import voice_isolation as voice_router

    monkeypatch.setattr(voice_router, "resolve_tts_synthesizer", lambda: _Synthesizer())
    sample = tmp_path / "sample.mp3"
    sample.write_bytes(b"not really audio")
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "voice_prepare",
            {
                "items": [
                    {"action": "clone", "audio_path": str(sample)},
                    {"action": "design", "prompt": "温柔女声", "preview_text": "你好呀"},
                ]
            },
        )
        body = result.structured_content
        # 风险码非 0 ⇒ 那一条**失败**，另一条不受影响。
        clone_item = body["results"][0]
        assert clone_item["ok"] is False
        assert "flagged for risk (type=2)" in clone_item["error"]
        assert clone_item["voice_id"] == "hub_abc"
        design_item = body["results"][1]
        assert design_item["ok"] is True
        assert design_item["voice_id"] == "design_1"
        assert design_item["trial_audio_url"] == "https://example.invalid/trial.mp3"
        assert body["ok"] is False and body["errorCount"] == 1


# ── P-50：两轨音色词汇归一（本地轨 `zh-CN`/`Female` ↔ 目录/枚举 `中文`/`女`）──


# 本地 worker 的原样词汇（`$v.VoiceInfo.Culture.Name` / `$v.VoiceInfo.Gender`）。
_LOCAL_STYLE_VOICES: list[dict[str, Any]] = [
    {
        "voice_id": "Microsoft Huihui Desktop",
        "name": "Huihui",
        "language": "zh-CN",
        "gender": "Female",
    },
    {
        "voice_id": "Microsoft Kangkang Desktop",
        "name": "Kangkang",
        "language": "zh-CN",
        "gender": "Male",
    },
    {
        "voice_id": "Microsoft Zira Desktop",
        "name": "Zira",
        "language": "en-US",
        "gender": "Female",
    },
]

_VOICE_PUBLIC_KEYS = frozenset(
    {
        "voice_id",
        "name",
        "language",
        "gender",
        "age",
        "accent",
        "description",
        "sample_audio",
    }
)


def _install_fake_voice_catalog(
    monkeypatch: pytest.MonkeyPatch, voices: list[dict[str, Any]]
) -> None:
    from server.routers import voice_isolation as voice_router

    monkeypatch.setattr(
        voice_router, "resolve_tts_synthesizer", lambda: _FakeSynthesizer(voices)
    )


async def test_voice_prepare_本地轨词汇经中文查询命中(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-50 主场景：目录回 `zh-CN`/`Female`、查询写 `中文`/`女` —— 必须命中。

    改坏它（去掉归一）：两侧词汇互不相交 ⇒ 本地轨静默 `ok:true,total:0`。
    同时钉住"回体只增"：`languageCanonical`/`genderCanonical` 上屏，**每条 voice
    仍是原八键**、raw 留在 `language`/`gender` 里。
    """
    _install_fake_voice_catalog(monkeypatch, _LOCAL_STYLE_VOICES)
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "voice_prepare",
            {
                "items": [
                    {"id": "r1", "action": "search_catalog", "language": "中文"},
                    {
                        "id": "r2",
                        "action": "search_catalog",
                        "language": "中文",
                        "gender": "女",
                    },
                ]
            },
        )
    assert result.is_error is False, _text(result)
    body = result.structured_content
    assert body["catalogSize"] == 3
    first = body["results"][0]
    assert first["ok"] is True
    assert first["total"] == 2
    assert [voice["voice_id"] for voice in first["voices"]] == [
        "Microsoft Huihui Desktop",
        "Microsoft Kangkang Desktop",
    ]
    assert first["languageCanonical"] == "中文"
    assert first["genderCanonical"] is None
    # 八键回归：canonical 不塞进 voice 条目，raw 原样出网。
    assert set(first["voices"][0]) == _VOICE_PUBLIC_KEYS
    assert first["voices"][0]["language"] == "zh-CN"
    assert first["voices"][0]["gender"] == "Female"
    second = body["results"][1]
    assert second["total"] == 1
    assert [voice["voice_id"] for voice in second["voices"]] == [
        "Microsoft Huihui Desktop"
    ]
    assert second["languageCanonical"] == "中文"
    assert second["genderCanonical"] == "女"


async def test_voice_prepare_ISO查询值匹配中文目录(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """反方向也要通：目录写 `中文`/`女`，查询写 `zh-CN`/`Female`。

    schema 已放宽（`anyOf(enum, string)`），所以这两个值先过协议层校验，
    再由处理函数归一。改坏它：schema 或归一任一处漏掉，这条都会红。
    """
    catalog: list[dict[str, Any]] = [
        {"voice_id": "v-zh-f", "language": "中文", "gender": "女"},
        {"voice_id": "v-en-m", "language": "英语", "gender": "男"},
    ]
    _install_fake_voice_catalog(monkeypatch, catalog)
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "voice_prepare",
            {
                "items": [
                    {
                        "action": "search_catalog",
                        "language": "zh-CN",
                        "gender": "Female",
                    },
                    {"action": "search_catalog", "language": "en", "gender": "male"},
                ]
            },
        )
    assert result.is_error is False, _text(result)
    body = result.structured_content
    assert body["catalogSize"] == 2
    assert [voice["voice_id"] for voice in body["results"][0]["voices"]] == ["v-zh-f"]
    assert body["results"][0]["languageCanonical"] == "中文"
    assert body["results"][0]["genderCanonical"] == "女"
    assert [voice["voice_id"] for voice in body["results"][1]["voices"]] == ["v-en-m"]
    assert body["results"][1]["languageCanonical"] == "英语"
    assert body["results"][1]["genderCanonical"] == "男"


async def test_voice_prepare_未知语言响亮失败(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """查询值归一不了 ⇒ 该条 `ok:false`，不是"成功但 0 条"（P-50 的红线）。"""
    _install_fake_voice_catalog(monkeypatch, _LOCAL_STYLE_VOICES)
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "voice_prepare",
            {
                "items": [
                    {"action": "search_catalog", "language": "klingon"},
                ]
            },
        )
    body = result.structured_content
    assert body["ok"] is False
    assert body["errorCount"] == 1
    assert body["catalogSize"] == 3
    item = body["results"][0]
    assert item["ok"] is False
    assert "unsupported voice language" in item["error"]
    assert "klingon" in item["error"]
    # 失败体不是"空成功体"：没有 total/voices 这两格。
    assert "total" not in item and "voices" not in item


async def test_voice_prepare_未知性别响亮失败(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """性别同上：归一不了就响亮失败，不静默把性别过滤丢掉。"""
    _install_fake_voice_catalog(monkeypatch, _LOCAL_STYLE_VOICES)
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "voice_prepare",
            {
                "items": [
                    {"action": "search_catalog", "language": "中文", "gender": "robot"},
                ]
            },
        )
    body = result.structured_content
    assert body["ok"] is False
    item = body["results"][0]
    assert item["ok"] is False
    assert "unsupported voice gender" in item["error"]
    assert "robot" in item["error"]


async def test_voice_prepare_已知条件过滤到零但账本不为空(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """已知词汇 + 无匹配 ⇒ `total:0` 是**真结果**：canonical 非空、catalogSize>0。

    这是与"词汇不认导致静默 0"的分界线：前者能自证（条件认得出、目录非空），
    后者只能靠这两个只增字段区分。
    """
    _install_fake_voice_catalog(
        monkeypatch,
        [{"voice_id": "v-zh-f", "language": "zh-CN", "gender": "Female"}],
    )
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "voice_prepare",
            {
                "items": [
                    {"action": "search_catalog", "language": "中文", "gender": "男"},
                ]
            },
        )
    body = result.structured_content
    assert body["ok"] is True
    assert body["catalogSize"] == 1
    item = body["results"][0]
    assert item["ok"] is True
    assert item["total"] == 0
    assert item["voices"] == []
    assert item["languageCanonical"] == "中文"
    assert item["genderCanonical"] == "男"


def test_voice_prepare_schema_语言性别放宽为任意字符串() -> None:
    """schema 形状：枚举支保留，另加一支裸字符串（放行本地轨词汇）。"""
    from mcp_server.schemas import VOICE_PREPARE_INPUT
    from mcp_server.validation import validate_arguments

    item_schema = VOICE_PREPARE_INPUT["properties"]["items"]["items"]["properties"]
    for name in ("language", "gender"):
        branches = item_schema[name]["anyOf"]
        assert branches[0]["enum"], f"{name} 的枚举支丢了"
        assert {"type": "string"} in branches, f"{name} 没放宽到字符串"
    assert (
        validate_arguments(
            VOICE_PREPARE_INPUT,
            {
                "items": [
                    {
                        "action": "search_catalog",
                        "language": "zh-CN",
                        "gender": "Female",
                    }
                ]
            },
        )
        == []
    )


# ── 两件尚未实现的工具 ─────────────────────────────────────────────


async def test_subtitle_format_回可读失败而不是假装(tmp_path: Path) -> None:
    """改坏它：悄悄产一份"看着像 ASS"的文件 —— 与描述里那套样式对不上，更坏。"""
    srt = tmp_path / "a.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\n你好\n", encoding="utf-8")
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "subtitle_format",
            {"source_srt_path": str(srt), "output_size": "1080x1920"},
        )
        assert result.is_error is True
        text = _text(result)
        assert text.startswith("字幕格式化失败：")
        assert "尚未实现 v2 字幕样式系统" in text
        # 明确**什么都没写**。
        assert not (tmp_path / "a.ass").exists()


async def test_select_image_recipe_回可读失败而不是假装(tmp_path: Path) -> None:
    """改坏它：回 `selected:false` 的"正常"答复 —— 那是静默降级（同 `list_capabilities` 那条）。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "select_image_recipe", {"user_request": "做一张电影海报"}
        )
        assert result.is_error is True
        text = _text(result)
        assert text.startswith("No recipe library found")
        # 形状是**裸消息**（没有 `Error: ` 前缀）。
        assert not text.startswith("Error: ")


async def test_工具表里两件无对位的工具照样在(tmp_path: Path) -> None:
    """改坏它：把没实现的从表里摘掉 —— agent 连"有这个能力、只是没建"都看不到。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        listed = await session.list_tools()
        names = [tool.name for tool in listed.tools]
        assert "subtitle_format" in names and "select_image_recipe" in names


async def test_voice_prepare_空批次回空账本() -> None:
    """空批次（`_voice_prepare_input_error`）：裸消息 ＋ 一份"空账本"的 structuredContent。

    ⚠️ schema 的 `minItems: 1` 让这条**从协议层到不了**（协议层先拦）——所以直接
    调处理函数验那两格形状：文本**不带** `Error: ` 前缀，而 `structuredContent`
    原有那五格一个都不许少（P-50 另加两格只增字段）。
    """
    from mcp_server.tools.media_v2 import _voice_prepare_input_error, voice_prepare

    defensive = await voice_prepare(None, {"items": []})  # type: ignore[arg-type]
    assert defensive.is_error is True
    assert _text(defensive) == "items[] is required."
    body = defensive.structured_content
    assert body == {
        "ok": False,
        "total": 0,
        "successCount": 0,
        "errorCount": 1,
        "results": [],
        "failed": [
            {
                "index": 0,
                "action": "search_catalog",
                "ok": False,
                "error": "items[] is required.",
                # P-50 只增两格：空账本里也照出（缺失为 null）。
                "languageCanonical": None,
                "genderCanonical": None,
            }
        ],
        # P-50 只增：没拉目录 ⇒ 0（不是"目录为空"的判据）。
        "catalogSize": 0,
    }
    assert _voice_prepare_input_error("x").structured_content == {
        **body,
        "failed": [
            {
                "index": 0,
                "action": "search_catalog",
                "ok": False,
                "error": "x",
                "languageCanonical": None,
                "genderCanonical": None,
            }
        ],
    }


def test_工具模块的JSON键序固定() -> None:
    """响应体 JSON 的键序（`_voice_prepare_response`）。

    P-50 起顶层多一格只增的 `catalogSize`（排在最后，原有键序不动）。
    """
    from mcp_server.tools.media_v2 import _voice_prepare_response

    result = _voice_prepare_response([])
    assert json.loads(result.content[0].text) == {
        "ok": True,
        "total": 0,
        "successCount": 0,
        "errorCount": 0,
        "results": [],
        "failed": [],
        "catalogSize": 0,
    }
