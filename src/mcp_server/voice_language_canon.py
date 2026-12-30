r"""P-50：音色词汇归一 —— 39 个中文语种标签 ↔ ISO 基码、性别词汇。

## 为什么单独一个模块

本地 TTS worker 回的是 .NET 的写法：`$v.VoiceInfo.Culture.Name` 给 `zh-CN`，
`$v.VoiceInfo.Gender` 给 `Female`（本地 TTS worker 的 `_VOICES_SCRIPT`）。
而 MCP 的目录/查询枚举是中文标签（`中文` / `女`，`schemas.DOMESTIC_VOICE_*`）。
两侧写法不同，旧的 `startswith` 永远不命中 ⇒ 本地轨静默 `ok:true,total:0`。

**归一规则只许有一份**：目录侧过滤（`filter_by_language` / `matches_gender`）与
以后任何消费方都从这里取；映射表由 `tests/mcp_server/test_voice_language_canon.py`
逐项钉住。

## 口径

- `normalize_language`：中文标签原样返回；ISO 基码（大小写不敏感，`zh` / `zh-CN` /
  `zh_CN` 都认）折成标签；表外值返回 `None`（**不猜**——查询侧据此响亮失败）。
- `normalize_gender`：`Female/女 → 女`，`Male/男 → 男`；`Neutral` / `NotSet` 等
  "没有性别"的值 → `None`。`None` 同时覆盖"表内中性值"与"认不出"，
  查询侧用 `is_known_gender` 区分"没有性别偏好"与"非法输入"。
"""

from __future__ import annotations

from typing import Any, Final

from canvas.value_semantics import trim_text
from mcp_server.schemas import DOMESTIC_VOICE_GENDERS, DOMESTIC_VOICE_LANGUAGES

# 39 个中文标签 → ISO 639 基码（顺序 = 对应枚举顺序，import 时逐项核对）。
# Why 用"标签 → 基码"单向表：反向表由它生成，两张表不会各写一份而漂开。
LANGUAGE_LABEL_TO_ISO: Final[dict[str, str]] = {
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

# 启动即核：映射表与对应枚举**逐项同序**。两处各写一份是刻意的（枚举是上游枚举的对应，
# 不许从行为模块反推），但漂了必须在 import 时就响——不能等到某条过滤静默变空。
if tuple(LANGUAGE_LABEL_TO_ISO) != DOMESTIC_VOICE_LANGUAGES:
    raise RuntimeError(
        "voice_language_canon：语种映射表与 schemas.DOMESTIC_VOICE_LANGUAGES 不一致"
        f"（映射 {len(LANGUAGE_LABEL_TO_ISO)} 个 / 枚举 {len(DOMESTIC_VOICE_LANGUAGES)} 个）"
    )

_ISO_BASE_TO_LABEL: Final[dict[str, str]] = {
    iso_base: label for label, iso_base in LANGUAGE_LABEL_TO_ISO.items()
}
if len(_ISO_BASE_TO_LABEL) != len(LANGUAGE_LABEL_TO_ISO):
    raise RuntimeError("voice_language_canon：ISO 基码有重复，反向表会丢语种")

# 性别的中文标签就是对应枚举（顺序：女、男）。
GENDER_FEMALE: Final = "女"
GENDER_MALE: Final = "男"
if (GENDER_FEMALE, GENDER_MALE) != DOMESTIC_VOICE_GENDERS:
    raise RuntimeError(
        "voice_language_canon：性别标签与 schemas.DOMESTIC_VOICE_GENDERS 不一致"
    )

# .NET `VoiceGender` 的英文名 + 中文标签（大小写不敏感，比较前统一 lower）。
_FEMALE_ALIASES: Final[frozenset[str]] = frozenset({"female", GENDER_FEMALE})
_MALE_ALIASES: Final[frozenset[str]] = frozenset({"male", GENDER_MALE})
# "表内但没有性别"的值：归一为 None，但**不是**非法输入（查询侧据此不报错）。
_GENDERLESS_ALIASES: Final[frozenset[str]] = frozenset(
    {"neutral", "notset", "not_set", "none", "unknown"}
)

# `CultureInfo.Name` 的地区分隔符（`zh-CN` / `zh_CN`）。
_CULTURE_SEPARATORS: Final[tuple[str, ...]] = ("-", "_")


def _culture_base(value: str) -> str:
    """取 culture 写法的基码：`zh-CN` → `zh`、`FIL_ph` → `fil`。"""
    lowered = trim_text(value).lower()
    for separator in _CULTURE_SEPARATORS:
        if separator in lowered:
            lowered = lowered.split(separator, 1)[0]
    return lowered


def normalize_language(value: Any) -> str | None:
    """把音色语言归一成 39 个中文标签之一；表外值返回 `None`（不猜）。"""
    if not isinstance(value, str):
        return None
    candidate = trim_text(value)
    if not candidate:
        return None
    if candidate in LANGUAGE_LABEL_TO_ISO:
        return candidate
    return _ISO_BASE_TO_LABEL.get(_culture_base(candidate))


def normalize_gender(value: Any) -> str | None:
    """把音色性别归一成 `女` / `男`；中性值与表外值都返回 `None`。"""
    if not isinstance(value, str):
        return None
    candidate = trim_text(value).lower()
    if candidate in _FEMALE_ALIASES:
        return GENDER_FEMALE
    if candidate in _MALE_ALIASES:
        return GENDER_MALE
    return None


def is_known_gender(value: Any) -> bool:
    """是不是表内性别写法（含 `Neutral` / `NotSet` 这类"没有性别"的值）。

    查询侧用它与 `normalize_gender` 配合：返回 `None` 且 `is_known_gender` 为真
    ⇒ "用户/上游明确说没有性别偏好"；两者都为假 ⇒ 非法输入，响亮失败。
    """
    if not isinstance(value, str):
        return False
    candidate = trim_text(value).lower()
    return (
        candidate in _FEMALE_ALIASES
        or candidate in _MALE_ALIASES
        or candidate in _GENDERLESS_ALIASES
    )


__all__ = [
    "GENDER_FEMALE",
    "GENDER_MALE",
    "LANGUAGE_LABEL_TO_ISO",
    "is_known_gender",
    "normalize_gender",
    "normalize_language",
]
