"""开放模型注册表的结构契约（`canvas.model_registries`）。

本文件钉的是**注册表自身的形状**，不依赖任何外部生成物：

- 四张表的条数与映射接线；
- 公开条目字段齐全、id 在表内唯一、参数声明是标准形状；
- 内部代号零命中（`minimaxHub` / `alpha_high` / `gamma` / `NanoBanana` /
  `banana-2` / `Design Image 2.5`）；
- 执行器默认吃到真表：`resolve_backend` 命中与未命中的行为分得开。
"""

from __future__ import annotations

from typing import Any

from canvas.group_execution import CanvasGroupExecutor
from canvas.model_registries import (
    AUDIO_MODELS,
    IMAGE_MODELS,
    MODEL_REGISTRIES,
    TEXT_MODELS,
    VIDEO_MODELS,
)

#: 四张表的条目数（新增/删除模型时同步更新这里，防止静默丢条）。
EXPECTED_COUNTS: dict[str, int] = {
    "TEXT_MODELS": 5,
    "IMAGE_MODELS": 6,
    "VIDEO_MODELS": 8,
    "AUDIO_MODELS": 5,
}

#: 禁止出现在注册表里的内部路由代号。
FORBIDDEN_TOKENS: tuple[str, ...] = (
    "minimaxHub",
    "alpha_high",
    "gamma",
    "NanoBanana",
    "banana-2",
    "Design Image 2.5",
)


def _walk_values(value: Any) -> list[Any]:
    """递归收集所有值（键名是固定英文标识，不参与扫描）。"""
    collected: list[Any] = [value]
    if isinstance(value, dict):
        for item in value.values():
            collected.extend(_walk_values(item))
    elif isinstance(value, list):
        for item in value:
            collected.extend(_walk_values(item))
    return collected


def test_四张表条数与映射接线() -> None:
    """四张表条数固定；`MODEL_REGISTRIES` 的键序与身份接线照字面量。"""
    our_counts = {
        "TEXT_MODELS": len(TEXT_MODELS),
        "IMAGE_MODELS": len(IMAGE_MODELS),
        "VIDEO_MODELS": len(VIDEO_MODELS),
        "AUDIO_MODELS": len(AUDIO_MODELS),
    }
    assert our_counts == EXPECTED_COUNTS
    assert list(MODEL_REGISTRIES) == ["text", "image", "video", "audio"]
    assert MODEL_REGISTRIES["text"] is TEXT_MODELS
    assert MODEL_REGISTRIES["image"] is IMAGE_MODELS
    assert MODEL_REGISTRIES["video"] is VIDEO_MODELS
    assert MODEL_REGISTRIES["audio"] is AUDIO_MODELS


def test_公开条目字段齐全且_id_唯一() -> None:
    """每条都有 `id` / `name` / `backend`；表内 id 唯一（`resolve_backend` 取首命中）。"""
    for pool_name, pool in MODEL_REGISTRIES.items():
        ids = [entry["id"] for entry in pool]
        assert len(ids) == len(set(ids)), pool_name
        for entry in pool:
            assert isinstance(entry["id"], str) and entry["id"], pool_name
            assert isinstance(entry["name"], str) and entry["name"], pool_name
            assert isinstance(entry.get("backend"), str) and entry["backend"], pool_name


def test_文本条目带_provider_与_subtitle() -> None:
    for entry in TEXT_MODELS:
        assert entry.get("provider"), entry["id"]
        assert isinstance(entry.get("subtitle"), dict), entry["id"]
        assert set(entry["subtitle"]) == {"label", "latency"}, entry["id"]


def test_参数声明是标准形状() -> None:
    """select 声明有 `type` / `label` / `options` / `default`；options 是字符串数组。"""
    for pool_name, pool in MODEL_REGISTRIES.items():
        for entry in pool:
            params = entry.get("params")
            if params is None:
                continue
            assert isinstance(params, dict) and params, (pool_name, entry["id"])
            for name, block in params.items():
                assert block["type"] in {"select", "slider", "textarea"}, (
                    pool_name,
                    entry["id"],
                    name,
                )
                assert isinstance(block.get("label"), str) and block["label"], name
                if block["type"] == "select":
                    options = block["options"]
                    assert isinstance(options, list) and options, (entry["id"], name)
                    assert all(isinstance(option, str) for option in options)
                    if block.get("optional"):
                        # 可选参数允许以空串表示「不选」。
                        assert block["default"] in {"", *options}, (entry["id"], name)
                    else:
                        assert block["default"] in options, (entry["id"], name)


def test_内部代号零命中() -> None:
    """注册表值与键里都不许出现内部路由代号。"""
    haystack = " ".join(str(value) for value in _walk_values(MODEL_REGISTRIES))
    for token in FORBIDDEN_TOKENS:
        assert token not in haystack, token


def test_云端薄适配器依赖的_H3_Max_条目稳定() -> None:
    """`canvas.cloud_param_schema` 按 id 取真实条目；键序与 select 类型是它的契约。"""
    matches = [entry for entry in VIDEO_MODELS if entry.get("id") == "MiniMax-H3-Max"]
    assert len(matches) == 1
    entry = matches[0]
    assert entry["backend"] == "minimax_v3"
    assert list(entry["params"]) == [
        "image_mode",
        "aspect_ratio",
        "resolution",
        "duration",
        "prompt_expansion_mode",
    ]
    assert all(block["type"] == "select" for block in entry["params"].values())
    assert entry["hiddenParamsByImageMode"] == {"first-last-frame": ["aspect_ratio"]}


def test_无名值键保留为_None() -> None:
    """`MiniMax-H3-Max-Turbo` 的四个键值为空：键必须在、值是 `None`。

    目录口出网时按「值为 `None` ⇒ 键缺席」处理；键被删掉与值为 `None`
    在源表上不是一回事，源表保留原样才能让上层自行决定。
    """
    turbo = next(entry for entry in VIDEO_MODELS if entry["id"] == "MiniMax-H3-Max-Turbo")
    for key in (
        "max_video_refs",
        "max_audio_refs",
        "max_video_audio_refs",
        "referenceMediaLimits",
    ):
        assert key in turbo
        assert turbo[key] is None


def test_执行器默认吃到真名册() -> None:
    """接线：`CanvasGroupExecutor` 不传 `model_registries` 时拿到的是真数据。

    空池会让 `resolve_backend` 恒回 `None`，三级定夺一路落到
    `default_backend_for`——于是"名册里有这个模型"与"名册里没有"产不出区别。
    """
    executor = CanvasGroupExecutor(canvas_service=None)
    assert executor.model_registries is MODEL_REGISTRIES

    # 名册命中：backend 与兜底值不同，才证明走的是名册那条路。
    assert executor.resolve_backend("MiniMax-H3", "video") == "minimax_v3"
    assert executor.resolve_backend("MiniMax-H3", "video") != executor.default_backend_for(
        "video"
    )
    assert executor.resolve_backend("gpt-image-2", "image") == "openai"
    assert executor.resolve_backend("speech-2.8-hd", "audio") == "minimax_tts"
    # `model_name` 命中的条目：上游名与 id 可以不同。
    assert executor.resolve_backend("doubao-seedream-4-5-251128", "image") == "seedream"
    # 文本名册不进 image 池。
    assert executor.resolve_backend("gpt-5.1", "image") is None
    assert executor._find_text_model("gpt-5.1")["id"] == "gpt-5.1"
    # 名册外的 id 仍然走兜底。
    assert executor.resolve_backend("no-such-model", "video") is None
