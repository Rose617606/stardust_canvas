"""P-50 音色词汇归一 —— 39 个中文标签 ↔ ISO 基码、性别映射、两轨混排过滤。

三条判据：

1. **映射表逐项写死在测试里**（不从被测物反推）：漏一个语种、码抄错，红在那一行。
2. **双向命中**：中文标签、ISO 基码、带地区后缀的 culture 写法（`zh-CN` / `zh_CN` /
   大小写混写）都必须归到同一个标签——本地轨回 `zh-CN`，目录/枚举写 `中文`。
3. **归一不了不猜**：语言返回 `None`（查询侧据此响亮失败）；性别里的
   `Neutral` / `NotSet` 归一为 `None`（"没有性别偏好"，不是"未知输入"）。
"""

from __future__ import annotations

from typing import Any

import pytest

from mcp_server.tools.media_v2 import filter_by_language, matches_gender
from mcp_server.voice_language_canon import (
    LANGUAGE_LABEL_TO_ISO,
    is_known_gender,
    normalize_gender,
    normalize_language,
)

# 39 项**逐条写死**：这张表就是 P-50 的合约（不从 `schemas` 反推，否则漂了也绿）。
EXPECTED_LANGUAGE_LABEL_TO_ISO: dict[str, str] = {
    "中文": "zh",
    "英语": "en",
    "葡萄牙语": "pt",
    "日语": "ja",
    "韩语": "ko",
    "法语": "fr",
    "德语": "de",
    "西班牙语": "es",
    "意大利语": "it",
    "俄语": "ru",
    "阿拉伯语": "ar",
    "印尼语": "id",
    "荷兰语": "nl",
    "泰语": "th",
    "越南语": "vi",
    "印地语": "hi",
    "波兰语": "pl",
    "罗马尼亚语": "ro",
    "捷克语": "cs",
    "芬兰语": "fi",
    "马来语": "ms",
    "土耳其语": "tr",
    "乌克兰语": "uk",
    "保加利亚语": "bg",
    "丹麦语": "da",
    "希伯来语": "he",
    "波斯语": "fa",
    "斯洛伐克语": "sk",
    "瑞典语": "sv",
    "克罗地亚语": "hr",
    "菲律宾语": "fil",
    "匈牙利语": "hu",
    "挪威语": "no",
    "斯洛文尼亚语": "sl",
    "加泰罗尼亚语": "ca",
    "希腊语": "el",
    "泰米尔": "ta",
    "阿非利卡语": "af",
    "尼诺斯克": "nn",
}


def test_映射表逐项钉住() -> None:
    """改坏它：漏一个语种 / 码抄错 —— 红在那一项上。"""
    assert LANGUAGE_LABEL_TO_ISO == EXPECTED_LANGUAGE_LABEL_TO_ISO
    assert len(LANGUAGE_LABEL_TO_ISO) == 39


@pytest.mark.parametrize(
    ("label", "iso"), tuple(EXPECTED_LANGUAGE_LABEL_TO_ISO.items())
)
def test_每一项都能双向归一(label: str, iso: str) -> None:
    """一个标签 ↔ 一个 ISO 基码：中文标签、裸基码、带地区后缀三种写法都认。"""
    assert normalize_language(label) == label
    assert normalize_language(iso) == label
    assert normalize_language(f"{iso}-CN") == label
    assert normalize_language(f"{iso.upper()}_XX") == label


def test_混合写法() -> None:
    """本地轨的 `zh-CN`、查询侧的 `中文`、以及混合大小写/下划线是同一个词。"""
    assert normalize_language(" zh-CN ") == "中文"
    assert normalize_language("ZH-cn") == "中文"
    assert normalize_language("zh_Hans_CN") == "中文"
    assert normalize_language("en-US") == "英语"
    assert normalize_language("中文") == "中文"


@pytest.mark.parametrize("value", ["klingon", "", "   ", None, 123, [], {}])
def test_归一不了的语言返回None(value: Any) -> None:
    """不猜：表外值一律 `None`，由查询侧把它翻成响亮失败（不是静默空表）。"""
    assert normalize_language(value) is None


@pytest.mark.parametrize("value", ["Female", "female", "FEMALE", "  Female  ", "女"])
def test_女性词汇归一(value: str) -> None:
    assert normalize_gender(value) == "女"


@pytest.mark.parametrize("value", ["Male", "male", "MALE", "  Male  ", "男"])
def test_男性词汇归一(value: str) -> None:
    assert normalize_gender(value) == "男"


@pytest.mark.parametrize(
    "value", ["Neutral", "neutral", "NotSet", "notset", "none", "unknown", "", None, 1]
)
def test_无性别与未知性别归一为None(value: Any) -> None:
    assert normalize_gender(value) is None


def test_已知识别与本表外区分() -> None:
    """`Neutral` 是**已知的"没有性别偏好"**，不是非法输入；`banana` 才是非法。"""
    assert is_known_gender("Female") is True
    assert is_known_gender("Neutral") is True
    assert is_known_gender("banana") is False
    assert is_known_gender(None) is False


def _voice_ids(voices: list[dict[str, Any]]) -> list[str]:
    return [voice["voice_id"] for voice in voices]


def test_过滤器按中文标签命中本地轨词汇() -> None:
    """目录回 `zh-CN`/`en-US`，查询写 `中文`/`en` —— 两侧归一后必须命中。"""
    voices: list[dict[str, Any]] = [
        {"voice_id": "zh-culture", "language": "zh-CN"},
        {"voice_id": "zh-label", "language": "中文"},
        {"voice_id": "en-culture", "language": "en-US"},
        {"voice_id": "unknown", "language": "Klingon-1"},
    ]
    assert _voice_ids(filter_by_language(voices, "中文")) == ["zh-culture", "zh-label"]
    assert _voice_ids(filter_by_language(voices, "zh-CN")) == ["zh-culture", "zh-label"]
    assert _voice_ids(filter_by_language(voices, "英语")) == ["en-culture"]
    assert _voice_ids(filter_by_language(voices, "en")) == ["en-culture"]


def test_表外语种退回旧前缀兜底() -> None:
    """目录侧归一不了：raw 保留、退回旧 `lower/startswith`（云目录表外语种不回归）。"""
    assert _voice_ids(
        filter_by_language([{"voice_id": "x", "language": "中文（简体）"}], "中文")
    ) == ["x"]
    # 查询侧归一不了（直接调函数；工具入口会先响亮失败）：旧行为照旧。
    assert _voice_ids(
        filter_by_language([{"voice_id": "k", "language": "Klingon-1"}], "klingon")
    ) == ["k"]


def test_性别匹配两端归一() -> None:
    assert matches_gender("Female", "女") is True
    assert matches_gender("女", "Female") is True
    assert matches_gender("MALE", "male") is True
    assert matches_gender("Male", "女") is False
    assert matches_gender("NotSet", "女") is False
    assert matches_gender(None, "女") is False
