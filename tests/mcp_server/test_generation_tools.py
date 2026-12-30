r"""类 4（生成与能力发现六件）的真往返 —— **MCP 客户端 ↔ 工具 ↔ 真路由 / 本地 ffprobe**。

骨架见 `tests/mcp_server/harness.py`。本文件里两处**进程内**能力（不经路由）与四件
打路由的分开验：

| 件 | 真到什么程度 |
|---|---|
| `audio_meta` | **真 ffprobe**（随包 `vendor/ffmpeg/ffprobe.exe`）跑一个用例现写的 WAV |
| `get_model_concurrency` | 真名册 ＋ 真账本（占用恒 0，因为没在跑活） |
| `list_capabilities` | 真四张模型表 ＋ 真并发上限 |
| `generate_image` / `generate_video` | 走到**路由那一层**的闸与失败面（真提交要云端的 ComfyUI 后端） |
| `generate_audio_speech` | 走**同步口**的真往返（`backend:"auto"` 解析到云轨 ⇒ 那条可读失败）＋ 那几条纯本地的自检 |
"""

from __future__ import annotations

import json
import shutil
import struct
from pathlib import Path
from typing import Any

import pytest

from mcp_server.audio_probe import VENDOR_DIR, ffprobe_executable
from mcp_server.errors import CanvasRouteError
from mcp_server.tools.generation import generate_audio_speech
from tests.mcp_server.harness import mcp_against_real_canvas

# 现写一个 WAV 的参数（16 位单声道 8000 Hz，0.5 秒 = 4000 个样本）。
SAMPLE_RATE = 8_000
SAMPLE_COUNT = 4_000
BYTES_PER_SAMPLE = 2
WAV_HEADER_BYTES = 44

# P-58：SeedAudio 在本包没有落地轨 ⇒ 工具层规范化后早退拒绝的统一消息。
# 这里是**契约字面量**（不从实现导入——否则两边一起改就没人守约了）。
SEEDAUDIO_REJECTION_MESSAGE = (
    'Only vendor="official" is available; omit vendor or pass vendor="official".'
)


def _write_wav(path: Path) -> None:
    """写一个**真的** RIFF/WAVE 文件（44 字节头 ＋ 静音样本）。

    Why 自己拼而不是找素材：测试要的是"ffprobe 能读、时长算得对"，而这两件事只需要
    一个格式合法的文件——现写一个把"素材在哪"那个变量从用例里去掉。
    """
    data_bytes = b"\x00" * (SAMPLE_COUNT * BYTES_PER_SAMPLE)
    header = b"RIFF" + struct.pack("<I", 36 + len(data_bytes)) + b"WAVE"
    fmt = b"fmt " + struct.pack(
        "<IHHIIHH", 16, 1, 1, SAMPLE_RATE, SAMPLE_RATE * BYTES_PER_SAMPLE,
        BYTES_PER_SAMPLE, 16,
    )
    data = b"data" + struct.pack("<I", len(data_bytes))
    path.write_bytes(header + fmt + data + data_bytes)


def _ffprobe_available() -> bool:
    """随包那份在不在（不在就 skip：**"没有 ffprobe 跑不了" ≠ "漂了"**）。"""
    executable = ffprobe_executable()
    candidate = Path(executable)
    if candidate.is_absolute():
        return candidate.is_file()
    return shutil.which(executable) is not None or (VENDOR_DIR / "ffprobe.exe").is_file()


def _payload(result: Any) -> dict[str, Any]:
    """失败体：`generationErrorReply` 那一族是**紧凑 JSON**；`errorReply2` 那一族是裸文本。"""
    return json.loads(result.content[0].text)


pytestmark = pytest.mark.skipif(
    not _ffprobe_available(), reason="ffprobe 不在（随包那份与 PATH 上都没有）"
)


# ── audio_meta（本地 ffprobe）────────────────────────────────────────


async def test_audio_meta_真探一个wav(tmp_path: Path) -> None:
    """真 ffprobe：`duration` 算得对、`format_name` 是 `wav`、`size` 是文件字节数。

    改坏它：`-print_format json` 那几格参数漂了 / 把 `format` 当根对象读 —— 三格里
    至少一格对不上。
    """
    wav = tmp_path / "probe.wav"
    _write_wav(wav)
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool("audio_meta", {"audio_path": str(wav)})
        assert result.is_error is False, result.content[0].text
        body = result.structured_content
        assert body["duration"] == pytest.approx(SAMPLE_COUNT / SAMPLE_RATE, abs=0.01)
        assert body["format_name"] == "wav"
        assert body["size"] == wav.stat().st_size
        # ffprobe 给的 `bit_rate` 是**容器**码率（含 44 字节头）⇒ 断言它与
        # "字节数 ÷ 时长"同源，而不是那个理想化的 `采样率×位深×声道`。
        expected_bit_rate = round(wav.stat().st_size * 8 / (SAMPLE_COUNT / SAMPLE_RATE))
        assert body["bit_rate"] == expected_bit_rate


async def test_audio_meta_文件不在时给可读文本(tmp_path: Path) -> None:
    """文件不在 ⇒ 固定前缀 ＋ ffprobe 自身的报错文本（**不是**协议级错误，会话不断）。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "audio_meta", {"audio_path": str(tmp_path / "nothing-here.wav")}
        )
        assert result.is_error is True
        assert result.content[0].text.startswith("获取音频元数据失败：")
        alive = await session.call_tool("list_comfyui_workflow", {})
        assert alive.is_error is False


# ── 能力面（真名册 ＋ 真账本）────────────────────────────────────────


async def test_get_model_concurrency_真往返(tmp_path: Path) -> None:
    """静态上限（`/api/v1/models/concurrency/limits`）＋ 当前占用（usage 口）。

    改坏它：把 `available` 算成 `limit`（不看 used）/ 未登记模型给 `null` 以外的东西。
    """
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "get_model_concurrency", {"models": ["MiniMax-H3", "no-such-model"]}
        )
        assert result.is_error is False, result.content[0].text
        rows = {row["model_id"]: row for row in result.structured_content["models"]}
        assert set(rows) == {"MiniMax-H3", "no-such-model"}
        assert rows["MiniMax-H3"]["limit"] > 0
        assert rows["MiniMax-H3"]["limited"] is True
        assert rows["MiniMax-H3"]["used"] == 0
        assert rows["MiniMax-H3"]["available"] == rows["MiniMax-H3"]["limit"]
        # 未登记的那一条：`limited=false`、`available=null`（`limit > 0` 才给数、否则 `null`）。
        assert rows["no-such-model"] == {
            "model_id": "no-such-model",
            "limited": False,
            "limit": 0,
            "used": 0,
            "available": None,
        }


async def test_get_model_concurrency_空列表被schema挡住(tmp_path: Path) -> None:
    """`models: []` 在**本端 schema** 就被挡（`minItems: 1`；`.min(1)` 同口径）。

    ⇒ handler 里那句自检（`Error: models must contain at least one canonical model_id.`）
    在**本端也到不了**（schema 先挡）。这里钉的是"不许放行空表"。
    """
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool("get_model_concurrency", {"models": []})
        assert result.is_error is True
        assert result.content[0].text.startswith(
            "Error: invalid arguments for get_model_concurrency:"
        )
        assert "`models` must have at least 1 item(s)" in result.content[0].text


async def test_list_capabilities_四档与过滤(tmp_path: Path) -> None:
    """清单四档：image / video / audio.tts / **audio.music 空着**；`modality` 能过滤。

    改坏它：音乐那一档消失（"本侧没有这条线"就没人看得见）——这一条会红。
    """
    async with mcp_against_real_canvas(tmp_path) as session:
        full = await session.call_tool("list_capabilities", {})
        assert full.is_error is False, full.content[0].text
        body = full.structured_content
        assert body["ok"] is True
        assert body["region"] == "domestic"
        modalities = {item["modality"]: item for item in body["modalities"]}
        assert set(modalities) == {"image", "video", "audio.tts", "audio.music"}
        assert modalities["image"]["vendors"], modalities["image"]
        assert modalities["audio.music"] == {
            "modality": "audio.music",
            "tool": None,
            "vendors": [],
        }
        # 一条 vendor 的形状：`models` ＋ 静态并发那一格（`usage_is_dynamic` ＋ 按模型的 `limited`/`limit`）。
        vendor = modalities["video"]["vendors"][0]
        assert isinstance(vendor["vendor"], str) and vendor["models"]
        concurrency = vendor["task_concurrency"]
        assert concurrency["usage_is_dynamic"] is True
        model = vendor["models"][0]
        assert set(concurrency["models"][model]) == {"limited", "limit"}

        filtered = await session.call_tool("list_capabilities", {"modality": "video"})
        assert [item["modality"] for item in filtered.structured_content["modalities"]] == [
            "video"
        ]
        # `"all"` 与"没给"同解（都返回全部四档）。
        everything = await session.call_tool("list_capabilities", {"modality": "all"})
        assert len(everything.structured_content["modalities"]) == 4


async def test_list_capabilities_audio_tts清单滤掉seedaudio(tmp_path: Path) -> None:
    """P-58：`audio.tts` 的 vendors 不列 `seedaudio`（本包没有落地这条轨）。

    ★ **有意差异**：`/api/models/speech` 列出的全部 vendor 若直接透出，agent 会选到
    一条必然被工具层拒绝的轨。`/api/models/speech` 本身不动（模型表与路由契约不变，
    改的是能力清单的说法）。
    """
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool("list_capabilities", {"modality": "audio.tts"})
        assert result.is_error is False, result.content[0].text
        vendors = result.structured_content["modalities"][0]["vendors"]
        assert vendors, "官方支的 vendor 不该被一起滤掉"
        assert "seedaudio" not in {vendor["vendor"] for vendor in vendors}
        assert "seed-audio-1.0" not in {
            model for vendor in vendors for model in vendor["models"]
        }
        assert any("speech-2.8-hd" in vendor["models"] for vendor in vendors)


def test_能力清单过滤_seedaudio_保序且其它vendor原样() -> None:
    """P-58/P-80：过滤只摘 seedaudio，**顺序与其它条目一字不动**。

    Why 单测这一层：集成用例只断言"没有 seed"，若实现把清单整个重排（或顺手改
    别的 vendor 的字段），它照样绿；这里拿一条带前后邻居的固定清单钉住顺序。
    """
    from mcp_server.tools.generation import _without_seedaudio

    # 形状＝`/api/models/speech` 的裸条目（`backend` 分组键 ＋ `id` 模型名）。
    entries = [
        {"backend": "alpha", "id": "m1", "extra": 1},
        {"backend": "seedaudio", "id": "seed-audio-1.0"},
        {"backend": "beta", "id": "m2"},
        {"backend": "beta", "id": "m3"},
        {"backend": "official", "id": "speech-2.8-hd"},
    ]

    assert _without_seedaudio(entries) == [
        entries[0],
        entries[2],
        entries[3],
        entries[4],
    ]


# ── 生成两件（走到路由那一层）───────────────────────────────────────


async def test_generate_image_两条自检与路由闸(tmp_path: Path) -> None:
    """长度对齐是**本地**自检（裸文本）；缺 `filename` 是**路由**的 DTO 闸（带码）。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        mismatch = await session.call_tool(
            "generate_image",
            {
                "vendor": "banana",
                "vendor_params": {"aspect_ratio": "1:1"},
                "prompts": ["a", "b"],
                "count": 1,
            },
        )
        assert mismatch.is_error is True
        assert mismatch.content[0].text == "prompts length (2) must match count (1)."

        # ⚠️ `model_id` 得给一个 schema 认的值，才轮得到 `filename` 那一格：
        # DTO 的校验次序是先验基类九格（`model_id` 第二）→ 再验本类三格（`filename` 第九），
        # 而**本侧那张闸多一句**（`model_id` 是工作流 id、必填，见 `src/server/routers/generation.py` 的 `GENERATE_MODEL_ID_REQUIRED_MESSAGE`）。
        no_filename = await session.call_tool(
            "generate_image",
            {
                "vendor": "banana",
                "model_id": "banana_2",
                "vendor_params": {"aspect_ratio": "1:1"},
                "prompt": "一只猫",
            },
        )
        assert no_filename.is_error is True
        payload = _payload(no_filename)
        assert payload["ok"] is False
        assert payload["error_code"] == "INVALID_REQUEST", payload
        assert "filename" in payload["error"]


async def test_generate_video_两条人参闸(tmp_path: Path) -> None:
    """首尾帧与参考素材互斥 ＋ 供应商旋钮不许写在顶层（两句都按固定文案断言）。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        conflict = await session.call_tool(
            "generate_video",
            {
                "vendor": "MiniMax",
                "mode": "i2v",
                "prompt": "p",
                "filename": "f",
                "first_frame_image": "a.png",
                "reference_image_paths": ["b.png"],
            },
        )
        assert conflict.is_error is True
        assert conflict.content[0].text.startswith(
            "`first_frame_image`/`last_frame_image` cannot be combined with reference media "
            "fields: `reference_image_paths`."
        )

        misplaced = await session.call_tool(
            "generate_video",
            {
                "vendor": "MiniMax",
                "mode": "t2v",
                "prompt": "p",
                "filename": "f",
                "resolution": "2K",
            },
        )
        assert misplaced.is_error is True
        text = misplaced.content[0].text
        assert text.startswith(
            "Video vendor parameters must be nested under `vendor_params`; received "
            "top-level `resolution`."
        )
        assert text.endswith("Generation was not submitted.")


# ── 语音（自检 ＋ 同步口的真往返）───────────────────────────────────


class SpeechStubClient:
    """只答语音两跳的替身：**记下工具发出的体**，回一份成功体。"""

    def __init__(self, *, backend_used: str) -> None:
        self.bodies: list[dict[str, Any]] = []
        self.voice_catalog_calls = 0
        self._backend_used = backend_used

    async def list_voices(self) -> list[dict[str, Any]]:
        self.voice_catalog_calls += 1
        return []

    async def generate_speech(self, body: dict[str, Any]) -> dict[str, Any]:
        self.bodies.append(body)
        return {
            "ok": True,
            "path": f"output_files/{body['filename']}.mp3",
            "duration": 1.0,
            "backend_used": self._backend_used,
        }


@pytest.mark.parametrize(
    "arguments",
    [
        {"texts": "你好", "filename": "hello"},
        {"texts": "你好", "filename": "hello", "vendor": "official"},
    ],
)
async def test_generate_audio_speech_官方支发auto并透传backend_used(
    arguments: dict[str, Any],
) -> None:
    """official 支（省略 vendor 或显式 `official`）发保留字 `auto`（服务端按
    `TTS_PROVIDER` 选轨）；回体的实际后端名透传（P-49 不变）。"""
    client = SpeechStubClient(backend_used="local")
    result = await generate_audio_speech(client, dict(arguments))

    assert result.is_error is False
    assert len(client.bodies) == 1
    assert client.bodies[0]["backend"] == "auto"
    structured = result.structured_content
    assert structured["ok"] is True
    assert structured["path"] == "output_files/hello.mp3"
    assert structured["duration"] == 1.0
    assert structured["backend_used"] == "local"


# P-58：seedaudio / seed-audio-1.0（含 `official`＋seed 模型、大小写与空白变体）
# 一律在**任何 HTTP 之前**早退拒绝。
SEEDAUDIO_REJECTION_ARGUMENTS: tuple[dict[str, Any], ...] = (
    {"texts": "你好", "vendor": "seedaudio", "filename": "hello"},
    {"texts": "你好", "model_name": "seed-audio-1.0", "filename": "hello"},
    {
        "texts": "你好",
        "vendor": "official",
        "model_name": "seed-audio-1.0",
        "filename": "hello",
    },
    {"texts": "你好", "vendor": " SeedAudio ", "filename": "hello"},
    {"texts": "你好", "model_name": " SEED-AUDIO-1.0 ", "filename": "hello"},
    # P-80：下划线变体走直接调 handler 的路径也要早退拒绝（schema 枚举挡不住它）。
    {"texts": "你好", "vendor": "seed_audio", "filename": "hello"},
    {"texts": "你好", "vendor": "SEED_AUDIO", "filename": "hello"},
    {"texts": "你好", "model_name": "seed_audio_1.0", "filename": "hello"},
    {
        "texts": "你好",
        "vendor": "official",
        "model_name": "SEED_AUDIO_1.0",
        "filename": "hello",
    },
)


@pytest.mark.parametrize("arguments", SEEDAUDIO_REJECTION_ARGUMENTS)
async def test_generate_audio_speech_seedaudio早退拒绝且零出网(
    arguments: dict[str, Any],
) -> None:
    """P-58：SeedAudio 没有落地轨 ⇒ 拒绝消息点名唯一可用 vendor；零 HTTP 调用。

    改坏它：把 `seedaudio` 放行去发 `minimax_tts`（旧行为）——`bodies` 非空且
    `is_error` 为 False，这一条当场红。
    """
    client = SpeechStubClient(backend_used="local")
    result = await generate_audio_speech(client, dict(arguments))

    assert result.is_error is True
    assert result.content[0].text == SEEDAUDIO_REJECTION_MESSAGE
    assert 'only vendor="official"' in result.content[0].text.lower()
    assert client.bodies == []
    # 连音色目录都不拉：早退点在它前面。
    assert client.voice_catalog_calls == 0


async def test_generate_audio_speech_自检三句(tmp_path: Path) -> None:
    """三句：SeedAudio 早退拒绝 / 官方支给了 id 就要 `voice_id_source` /
    没给文件名时那句长度对齐（三句都在**工具层**就地拦下）。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        seed = await session.call_tool(
            "generate_audio_speech",
            {"texts": "你好", "vendor": "seedaudio", "filename": "a", "voice_id": "x"},
        )
        assert seed.is_error is True
        assert seed.content[0].text == SEEDAUDIO_REJECTION_MESSAGE

        source = await session.call_tool(
            "generate_audio_speech",
            {"texts": "你好", "filename": "a", "voice_id": "voice-1"},
        )
        assert source.is_error is True
        assert source.content[0].text == (
            "voice_id_source is required with explicit official voice_id(s)."
        )

        no_filename = await session.call_tool(
            "generate_audio_speech", {"texts": "你好"}
        )
        assert no_filename.is_error is True
        assert no_filename.content[0].text == (
            "filenames length (0) does not match texts length (1). Pass either `filename` "
            "(single) or `filenames` (length=texts)."
        )


async def test_generate_audio_speech_seedaudio拒绝不落盘(tmp_path: Path) -> None:
    """零副作用：拒绝前后工作区文件集合相同（无新卡／新任务／新上传）。

    早退点在一切副作用之前——这条钉的是"真的没碰盘"，不是"回了个错误"。
    """
    async with mcp_against_real_canvas(tmp_path) as session:
        before = {path.relative_to(tmp_path) for path in tmp_path.rglob("*")}
        result = await session.call_tool(
            "generate_audio_speech",
            {"texts": "你好", "vendor": "seedaudio", "filename": "hello"},
        )
        assert result.is_error is True
        assert result.content[0].text == SEEDAUDIO_REJECTION_MESSAGE
        after = {path.relative_to(tmp_path) for path in tmp_path.rglob("*")}
        assert after == before


async def test_generate_audio_speech_同步口真往返(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """走到同步口那一跳，拿回它的可读失败（带 `error_code` 与可读的 `error` 文案）。

    这条验的是**接线**：工具发 `backend:"auto"` → `POST /api/generate/speech` →
    `resolve_tts_track`（env `TTS_PROVIDER`）→ `resolve_tts_synthesizer` →
    `ensure_ready`（凭据那一跳）→ `speech_error_response` → 工具的失败体。
    为了让这一条在任何机器上都确定（不去打真云端，也不会碰巧撞上本机 TTS 服务），
    这里把 `TTS_PROVIDER` 钉到云轨、再把云凭据两个环境变量清掉 ⇒ 「未配置」那条路
    必然命中。
    """
    monkeypatch.setenv("TTS_PROVIDER", "cloud")
    monkeypatch.delenv("MINIMAX_CLOUD_BASE_URL", raising=False)
    monkeypatch.delenv("MINIMAX_API_KEY", raising=False)
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "generate_audio_speech", {"texts": "你好", "filename": "hello"}
        )
        assert result.is_error is True
        payload = _payload(result)
        assert payload["ok"] is False
        assert payload["error_code"] == "SPEECH_UNAVAILABLE", payload
        assert "MINIMAX_API_KEY" in payload["error"]
        assert payload["retryable"] is False
        assert "upstream_status" not in payload
        assert "upstream_code" not in payload


# ── P-57：路由失败体的结构化三键（只增不改）────────────────────────────


class SpeechRouteFailingClient:
    """只答语音那一发：抛路由错误，带 P-57 的三键。"""

    def __init__(self, error: CanvasRouteError) -> None:
        self._error = error

    async def generate_speech(self, body: dict[str, Any]) -> dict[str, Any]:
        del body
        raise self._error

    async def list_voices(self) -> list[dict[str, Any]]:
        return []


async def test_generate_audio_speech_失败体只增三键() -> None:
    """旧 `ok/error/error_code` 保持不动；`retryable/upstream_status/upstream_code` 往后加。"""
    error = CanvasRouteError(
        status_code=503,
        code="SPEECH_UNAVAILABLE",
        message="上游语音服务暂时不可用，请稍后重试。",
        retryable=True,
        upstream_status=429,
        upstream_code="1002",
    )
    result = await generate_audio_speech(
        SpeechRouteFailingClient(error), {"texts": "你好", "filename": "hello"}
    )

    assert result.is_error is True
    payload = json.loads(result.content[0].text)
    assert list(payload) == [
        "ok",
        "error",
        "error_code",
        "retryable",
        "upstream_status",
        "upstream_code",
    ]
    assert payload["ok"] is False
    assert payload["error"] == "上游语音服务暂时不可用，请稍后重试。"
    assert payload["error_code"] == "SPEECH_UNAVAILABLE"
    assert payload["retryable"] is True
    assert payload["upstream_status"] == 429
    assert payload["upstream_code"] == "1002"
