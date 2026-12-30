"""Stardust 开放模型注册表（TEXT / IMAGE / VIDEO / AUDIO）。

登记范围只限公开可获取的云模型与标准占位配置；任何内部路由代号都不收录。

## 谁在消费、字段怎么约定

- `canvas.group_execution.CanvasGroupExecutor.resolve_backend`：用 `id` 或
  `model_name` 查找，取条目里的 `backend`；**先命中者生效**（顺序即语义）。
- `server.routers.model_catalog`：把条目投影成目录口响应；`params` 原样透出，
  而 `region` / `seriesId` 及 `publicToken` / `selectionAliases` 在图片/视频口出网前剥离。
- `server.routers.generation_queue.resolve_model_display_name`：用 `model_name` /
  `id` / `publicToken` / `pricingId` 任一匹配，取 `name` 作展示名。
- `canvas.placeholder_lifecycle.model_pool_for_retry_kind`：先按两个区域展开、再剥掉
  区域字段，供重试解析；`kind` 三选一时 `audio` 是兜底支。
- `canvas.cloud_param_schema`：按 `id == "MiniMax-H3-Max"` 取真实条目翻译成参数视图，
  因此该条目的 `params` 须为 `select` 型，且键序保持稳定。
- `packaging/generate_workflow_registry.py`：将图片、视频、音频三张表在构建期机械展开为
  云轨注册表：`backend` 映射成 `executor.kind`，`model_name ?? id` 映射成 `executor.model_name`。

## 条目字段

| 字段名 | 作用 |
|---|---|
| `id` | 主键；全局唯一 |
| `name` | 展示名 |
| `model_name` | 上游模型名；默认时调用方回退到 `id` |
| `backend` | 执行器后端名；执行、语音口与构建期注册表都依赖它 |
| `region` | `domestic` / `overseas`；不写＝两区域都可见 |
| `params` | 参数声明：`type`、`label`、`options`、`default`，另有可选的 `optional` |
| `publicToken` / `seriesId` / `selectionAliases` | 提及面板与区域投影用的派生字段 |
| `pricingId` | 解析队列展示名时的额外匹配键 |
| `hideInModelPicker` | 提及面板的过滤标记（目录口仍会输出） |
| `audioExtension` | 语音口从音频表派生条目时的判定依据之一 |
"""

from __future__ import annotations

from typing import Any


def _select(
    label: str,
    options: tuple[str, ...] | list[str],
    default: str,
    **extra: Any,
) -> dict[str, Any]:
    """下拉参数声明；`extra` 收 `optional` 等附加键。"""
    block: dict[str, Any] = {
        "type": "select",
        "label": label,
        "options": list(options),
        "default": default,
    }
    block.update(extra)
    return block


def _slider(
    label: str,
    minimum: float,
    maximum: float,
    step: float,
    marks: tuple[str, ...] | list[str],
    default: str,
    **extra: Any,
) -> dict[str, Any]:
    """滑杆参数声明；`marks` 是刻度显示值。"""
    block: dict[str, Any] = {
        "type": "slider",
        "label": label,
        "min": minimum,
        "max": maximum,
        "step": step,
        "marks": list(marks),
        "default": default,
    }
    block.update(extra)
    return block


#: 图片与视频共用的宽高比选项（含 `auto` / `adaptive` 的条目视需要自行传入）。
_ASPECT_RATIOS: tuple[str, ...] = ("16:9", "4:3", "1:1", "3:4", "9:16", "21:9")

#: 视频时长选项（秒）。
_VIDEO_DURATIONS: tuple[str, ...] = tuple(str(second) for second in range(4, 16))


# ── 文本 ─────────────────────────────────────────────────────────────
#
# 文本条目只出 `id` / `name` / `provider` / `params` / `promptMaxLength` /
# `supportsVideo` / `supportsAudio` / `region` / `subtitle` 九个键（目录口白名单）；
# `model_name` 与 `backend` 供执行器与队列展示名解析用，不进目录响应。

TEXT_MODELS: list[dict[str, Any]] = [
    {
        "id": "gpt-5.1",
        "name": "GPT-5.1",
        "model_name": "gpt-5.1",
        "provider": "openai",
        "region": "overseas",
        "backend": "text_openai",
        "subtitle": {"label": "flagship", "latency": "5-10s"},
    },
    {
        "id": "claude-opus-4-6",
        "name": "Claude Opus 4.6",
        "model_name": "claude-opus-4-6",
        "provider": "anthropic",
        "region": "overseas",
        "backend": "text_anthropic",
        "subtitle": {"label": "polishedWriting", "latency": "5-10s"},
    },
    {
        "id": "gemini-3-pro",
        "name": "Gemini 3 Pro",
        "model_name": "gemini-3-pro",
        "provider": "google",
        "region": "overseas",
        "backend": "text_gemini",
        "subtitle": {"label": "creative", "latency": "5-10s"},
    },
    {
        "id": "deepseek-chat",
        "name": "DeepSeek Chat",
        "model_name": "deepseek-chat",
        "provider": "deepseek",
        "region": "domestic",
        "backend": "text_openai",
        "subtitle": {"label": "lowCost", "latency": "3-8s"},
    },
    {
        "id": "qwen-max",
        "name": "Qwen Max",
        "model_name": "qwen-max",
        "provider": "alibaba",
        "region": "domestic",
        "backend": "text_openai",
        "subtitle": {"label": "accurate", "latency": "3-8s"},
    },
]


# ── 图片 ─────────────────────────────────────────────────────────────

IMAGE_MODELS: list[dict[str, Any]] = [
    {
        "id": "gpt-image-2",
        "name": "GPT Image 2",
        "seriesId": "openai",
        "publicToken": "gpt_image_2",
        "selectionAliases": ["gpt-image"],
        "backend": "openai",
        "model_name": "gpt-image-2",
        "max_refs": 10,
        "estimatedGenerationSeconds": 120,
        "params": {
            "image_mode": _select("生成方式", ("reference", "text-to-image"), "reference"),
            "aspect_ratio": _select("比例", ("auto",) + _ASPECT_RATIOS, "auto"),
            "resolution": _select("分辨率", ("auto", "1K", "2K"), "auto"),
        },
    },
    {
        "id": "flux-2-pro",
        "name": "FLUX 2 Pro",
        "seriesId": "flux",
        "backend": "flux",
        "model_name": "flux-2-pro",
        "region": "overseas",
        "max_refs": 4,
        "params": {
            "aspect_ratio": _select("比例", _ASPECT_RATIOS, "1:1"),
            "resolution": _select("分辨率", ("1K", "2K"), "1K"),
        },
    },
    {
        "id": "midjourney-8.2",
        "name": "Midjourney 8.2",
        "seriesId": "midjourney",
        "pricingId": "midjourney",
        "backend": "midjourney",
        "max_refs": 4,
        "params": {
            "aspect_ratio": _select("比例", _ASPECT_RATIOS, "1:1"),
            "stylize": _select("风格化", ("0", "100", "200", "400", "800"), "100"),
        },
    },
    {
        "id": "doubao-seedream-4-5",
        "name": "Seedream 4.5",
        "seriesId": "seedream",
        "backend": "seedream",
        "model_name": "doubao-seedream-4-5-251128",
        "region": "domestic",
        "max_refs": 10,
        "params": {
            "aspect_ratio": _select("比例", ("auto",) + _ASPECT_RATIOS, "auto"),
            "resolution": _select("分辨率", ("1K", "2K", "4K"), "2K"),
        },
    },
    {
        "id": "qwen-image",
        "name": "Qwen Image",
        "seriesId": "qwen",
        "backend": "qwen_image",
        "model_name": "qwen-image",
        "region": "domestic",
        "max_refs": 3,
        "params": {
            "aspect_ratio": _select("比例", _ASPECT_RATIOS, "1:1"),
        },
    },
    {
        "id": "ideogram-v3",
        "name": "Ideogram V3",
        "seriesId": "ideogram",
        "backend": "ideogram",
        "model_name": "ideogram-v3",
        "region": "overseas",
        "max_refs": 3,
        "params": {
            "aspect_ratio": _select("比例", _ASPECT_RATIOS, "1:1"),
            "rendering_speed": _select("生成速度", ("turbo", "balanced", "quality"), "balanced"),
        },
    },
]


# ── 视频 ─────────────────────────────────────────────────────────────

VIDEO_MODELS: list[dict[str, Any]] = [
    {
        "id": "MiniMax-H3",
        "name": "MiniMax H3",
        "seriesId": "MiniMax",
        "backend": "minimax_v3",
        "model_name": "MiniMax-H3",
        "pricingId": "MiniMax-H3",
        "max_refs": 9,
        "max_video_refs": 3,
        "max_audio_refs": 3,
        "max_video_audio_refs": 3,
        "supportsLastFrameOnly": True,
        "promptMaxLength": 7000,
        "inputMediaLimits": {
            "imageMinWidth": 256,
            "imageMinHeight": 256,
            "imageMaxWidth": 5760,
            "imageMaxHeight": 5760,
            "imageMinAspectRatio": 0.4,
            "imageMaxAspectRatio": 2.5,
        },
        "params": {
            "image_mode": _select(
                "生成方式",
                ("reference", "first-last-frame", "video-extension"),
                "reference",
            ),
            "duration": _select("时长", _VIDEO_DURATIONS, "5"),
            "aspect_ratio": _select("宽高比", ("adaptive",) + _ASPECT_RATIOS, "adaptive"),
            "resolution": _select("分辨率", ("768P", "2K"), "2K"),
            "generate_audio": _select("有声视频", ("true", "false"), "true"),
        },
        "paramConstraints": [
            {
                "if": {"param": "image_mode", "eq": "first-last-frame"},
                "disable": {"param": "aspect_ratio", "options": list(_ASPECT_RATIOS)},
            },
            {
                "if": {"param": "image_mode", "eq": "video-extension"},
                "disable": {"param": "resolution", "options": ["2K"]},
            },
        ],
        "videoExtension": {
            "inputMinDurationSec": 2,
            "inputMaxDurationSec": 15,
            "outputMinDurationSec": 5,
            "outputMaxDurationSec": 20,
        },
    },
    {
        "id": "MiniMax-H3-Max",
        "name": "MiniMax H3 Max",
        "seriesId": "MiniMax",
        "backend": "minimax_v3",
        "model_name": "MiniMax-H3-Max",
        "pricingId": "MiniMax-H3-Max",
        "max_refs": 9,
        "max_video_refs": 3,
        "max_audio_refs": 3,
        "max_video_audio_refs": 3,
        "promptRequired": True,
        "supportsLastFrameOnly": False,
        "hiddenParamsByImageMode": {"first-last-frame": ["aspect_ratio"]},
        "referenceMediaLimits": {
            "video": {
                "minDurationSec": 2,
                "maxDurationSec": 15,
                "totalMaxDurationSec": 15,
            },
            "audio": {
                "minDurationSec": 2,
                "maxDurationSec": 15,
                "totalMaxDurationSec": 15,
                "allowStandalone": False,
            },
        },
        # 参数键序是 `canvas.cloud_param_schema` 的契约（薄适配器按序翻译）；
        # 标签是 i18n 键，由适配器查中文表。
        "params": {
            "image_mode": _select(
                "canvas.params.imageMode",
                ("reference", "first-last-frame", "text-to-video"),
                "reference",
            ),
            "aspect_ratio": _select(
                "canvas.params.ratio", ("adaptive",) + _ASPECT_RATIOS, "adaptive"
            ),
            "resolution": _select("canvas.params.resolution", ("768P", "480P"), "768P"),
            "duration": _select("canvas.params.duration", _VIDEO_DURATIONS[1:], "5"),
            "prompt_expansion_mode": _select(
                "canvas.params.promptExpansion",
                ("disabled", "balanced", "quality"),
                "balanced",
            ),
        },
        "paramConstraints": [
            {
                "if": {"param": "image_mode", "eq": "text-to-video"},
                "disable": {"param": "aspect_ratio", "options": ["adaptive"]},
            },
        ],
    },
    {
        "id": "MiniMax-H3-Max-Turbo",
        "name": "MiniMax H3 Max Turbo",
        "seriesId": "MiniMax",
        "backend": "minimax_v3",
        "model_name": "MiniMax-H3-Max-Turbo",
        "pricingId": "MiniMax-H3-Max-Turbo",
        "max_refs": 2,
        "max_video_refs": None,
        "max_audio_refs": None,
        "max_video_audio_refs": None,
        "promptRequired": True,
        "supportsLastFrameOnly": False,
        "hiddenParamsByImageMode": {"first-last-frame": ["aspect_ratio"]},
        "referenceMediaLimits": None,
        "params": {
            "image_mode": _select(
                "canvas.params.imageMode",
                ("first-last-frame", "text-to-video"),
                "text-to-video",
            ),
            "aspect_ratio": _select(
                "canvas.params.ratio", ("adaptive",) + _ASPECT_RATIOS, "adaptive"
            ),
            "resolution": _select("canvas.params.resolution", ("768P", "480P"), "768P"),
            "duration": _select("canvas.params.duration", _VIDEO_DURATIONS[1:], "5"),
        },
    },
    {
        "id": "kling-video-o1",
        "name": "Kling O1",
        "seriesId": "kling",
        "publicToken": "kling_o1",
        "backend": "kling",
        "model_name": "kling-video-o1",
        "pricingId": "kling-video-o1",
        "max_refs": 7,
        "max_video_refs": 1,
        "promptMaxLength": 2500,
        "params": {
            "mode": _select("清晰度", ("std", "pro"), "pro"),
            "aspect_ratio": _select("比例", ("16:9", "9:16", "1:1"), "16:9"),
            "duration": _select("时长(秒)", tuple(str(second) for second in range(3, 11)), "5"),
        },
    },
    {
        "id": "kling-v3-omni-video",
        "name": "Kling 3.0 Omni",
        "seriesId": "kling",
        "backend": "kling",
        "model_name": "kling-v3-omni",
        "pricingId": "kling-v3-omni",
        "max_refs": 7,
        "max_video_refs": 1,
        "promptMaxLength": 2500,
        "params": {
            "aspect_ratio": _select("比例", ("16:9", "9:16", "1:1"), "16:9"),
            "duration": _select("时长(秒)", ("5", "10"), "5"),
        },
    },
    {
        "id": "seedance2.0",
        "name": "Seedance 2.0",
        "seriesId": "seedance",
        "backend": "seedance",
        "model_name": "seedance2.0",
        "max_refs": 9,
        "max_video_refs": 3,
        "max_audio_refs": 3,
        "promptRequired": True,
        "params": {
            "image_mode": _select("生成方式", ("reference", "first-last-frame"), "reference"),
            "duration": _select("时长", _VIDEO_DURATIONS, "5"),
            "aspect_ratio": _select("宽高比", ("adaptive",) + _ASPECT_RATIOS, "adaptive"),
            "resolution": _select("分辨率", ("480p", "720p", "1080p", "4k"), "720p"),
            "generate_audio": _select("有声视频", ("true", "false"), "true"),
        },
    },
    {
        "id": "wan2.5-i2v",
        "name": "Wan 2.5",
        "seriesId": "wan",
        "backend": "wan_i2v",
        "model_name": "wan2.5-i2v",
        "hideInModelPicker": True,
        "max_refs": 1,
        "referenceImageRequired": True,
        "promptMaxLength": 1500,
        "params": {
            "duration": _select("时长", ("5", "10"), "5"),
            "resolution": _select("分辨率", ("720P", "1080P"), "1080P"),
            "shot_type": _select("镜头类型", ("single", "multi"), "single"),
        },
    },
    {
        "id": "veo-3.1-generate-001",
        "name": "Veo 3.1",
        "seriesId": "veo",
        "backend": "veo3",
        "model_name": "veo-3.1-generate-001",
        "region": "overseas",
        "max_refs": 2,
        "promptMaxLength": 2000,
        "params": {
            "aspect_ratio": _select("比例", ("16:9", "9:16"), "16:9"),
            "duration": _select("时长", ("4", "6", "8"), "8"),
        },
    },
]


# ── 音频 ─────────────────────────────────────────────────────────────

AUDIO_MODELS: list[dict[str, Any]] = [
    {
        "id": "MiniMax-H3 Audio",
        "name": "MiniMax H3 Audio",
        "seriesId": "MiniMax",
        "backend": "minimax_v3",
        "model_name": "MiniMax-H3 Audio",
        "pricingId": "MiniMax-H3-audio-continuation",
        "max_refs": 0,
        "max_audio_refs": 1,
        "promptLabel": "text",
        "params": {
            "duration": _select(
                "时长", tuple(str(second) for second in range(5, 21)), "5"
            ),
        },
        "audioExtension": {
            "inputMinDurationSec": 1,
            "inputMaxDurationSec": 20,
            "outputMinDurationSec": 5,
            "outputMaxDurationSec": 20,
        },
    },
    {
        "id": "speech-2.8-hd",
        "name": "Speech-2.8-HD",
        "seriesId": "official-speech",
        "backend": "minimax_tts",
        "max_refs": 0,
        "promptLabel": "text",
        "promptMaxLength": 10000,
        "params": {
            "voice_id": _select(
                "音色",
                (
                    "Friendly_Person",
                    "Calm_Woman",
                    "Energetic_Male",
                    "Professional_Female",
                    "Deep_Male",
                    "Young_Female",
                ),
                "Friendly_Person",
            ),
            "speed": _slider(
                "语速", 0.5, 2, 0.25, ("0.5", "0.75", "1", "1.25", "1.5", "1.75", "2"), "1"
            ),
            "emotion": _select(
                "情绪",
                ("calm", "happy", "sad", "angry", "fearful", "disgusted", "surprised", "fluent"),
                "",
                optional=True,
            ),
        },
    },
    {
        "id": "seed-audio-1.0",
        "name": "Seed Audio 1.0",
        "seriesId": "seedaudio",
        "backend": "seedaudio",
        "model_name": "seed-audio-1.0",
        "max_refs": 1,
        "max_audio_refs": 3,
        "promptLabel": "text",
        "promptMaxLength": 3000,
        "params": {
            "speed": _slider("语速", 0.5, 2, 0.1, ("0.5", "1", "1.5", "2"), "1"),
            "volume": _slider("音量", 0.5, 2, 0.1, ("0.5", "1", "1.5", "2"), "1"),
            "pitch": _slider("音调", -12, 12, 1, ("-12", "0", "12"), "0"),
            "sample_rate": _select(
                "采样率",
                ("8000", "16000", "24000", "32000", "44100", "48000"),
                "24000",
            ),
        },
    },
    {
        "id": "music-3.0",
        "name": "Music-3.0",
        "seriesId": "official-music",
        "backend": "minimax_music",
        "model_name": "music-3.0",
        "max_refs": 0,
        "promptMaxLength": 2000,
        "params": {
            "is_instrumental": _select(
                "canvas.params.musicMode", ("vocal", "instrumental"), "vocal"
            ),
            "lyrics": {
                "type": "textarea",
                "label": "歌词",
                "placeholder": "输入歌词,不填则使用上方描述作为歌词",
                "default": "",
            },
        },
    },
    {
        "id": "elevenlabs-music-v2",
        "name": "ElevenLabs Music v2",
        "seriesId": "elevenlabs-music",
        "backend": "elevenlabs_music",
        "model_name": "music_v2",
        "max_refs": 0,
        "promptLabel": "musicStyle",
        "promptMaxLength": 2000,
        "params": {
            "music_length_ms": _select(
                "canvas.params.duration",
                ("auto", "30s", "1m", "2m", "4m", "6m", "custom"),
                "auto",
            ),
            "is_instrumental": _select(
                "canvas.params.musicMode", ("auto", "instrumental"), "auto"
            ),
        },
    },
]


#: 执行器构造参数 `model_registries` 与目录/重试链共用的一份；
#: 键 = 媒体类型（`CanvasGroupExecutor.resolve_backend` 按它三选一）。
MODEL_REGISTRIES: dict[str, list[dict[str, Any]]] = {
    "text": TEXT_MODELS,
    "image": IMAGE_MODELS,
    "video": VIDEO_MODELS,
    "audio": AUDIO_MODELS,
}
