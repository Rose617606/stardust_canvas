"""标签名册的**协议层**（2D-4a）。

这一份盯五件事：

| 判据 | 走样的后果 |
|---|---|
| 名字按**字素宽度**数，CJK/emoji 算 2 宽，上限 12 | 一个 7 字中文名会被放进来（`len()` 顶的话） |
| 颜色标签是**预置的、名字由渲染端按 i18n 解析** | 给它补一个 `name` 字段 = 发明契约里没有的键 |
| 读回来时**补齐缺失的预置色**（`missingPresetTags`） | 手工删掉一个 `color:*` 之后名册永远缺一格 |
| `orderMode` 决定读回来怎么排 | `custom` 的顺序被默认色序冲掉 |
| 逐条校验：坏了是 500，不是静默丢 | 一份损坏的名册"看起来正常"，下一次写入把它盖掉 |

**字素宽度是唯一一处口径与契约不同的地方**（见 `canvas.tag_registry` 的 docstring）：
这一份把三类分叉**钉死**——组合字符 / 区域指示符 / ZWJ 序列——断的是**本实现这边的
实际结果**，不是"我们对了"。
"""

import copy

import pytest

from canvas.tag_registry import (
    CANVAS_TAG_COLOR_PALETTE,
    CANVAS_TAG_NAME_MAX_LENGTH,
    CANVAS_TAG_REGISTRY_VERSION,
    PRESET_COLOR_FALLBACK_NAMES,
    PRESET_COLOR_NAME_KEYS,
    PRESET_COLOR_TAG_IDS,
    CanvasTagRegistryCorruptedError,
    count_canvas_tag_name_units,
    get_canvas_tag_known_names,
    is_canvas_color_tag,
    is_canvas_tag_color,
    is_preset_canvas_color_tag_id,
    is_valid_canvas_tag_order,
    normalize_v2_registry,
    order_canvas_tags_by_default_color,
    parse_persisted_registry,
    preset_color_tags,
    seed_tag_registry,
    validate_canvas_tag_name,
)

# 七种预置色的**字面量顺序**。测试里写死——从模块导入的话，
# 顺序改了会跟着一起改，合约就没人守着了。
PALETTE_LITERALS = [
    "#0A84FF",
    "#BF5AF2",
    "#FF9F0A",
    "#5E3DF5",
    "#FF5F57",
    "#30D158",
    "#FFD60A",
]

# 预置色 → id 的字面量。
PRESET_ID_LITERALS = {
    "red": "color:red",
    "orange": "color:orange",
    "yellow": "color:yellow",
    "green": "color:green",
    "blue": "color:blue",
    "purple": "color:purple",
    "deepPurple": "color:deep-purple",
}

CJK_TWO = "人物"  # 人物 → 宽度 4
FULLWIDTH_BANG = "！"  # ！→ 宽度 2
HIRAGANA_A = "あ"  # あ → 宽度 2
HANGUL_GA = "가"  # 가 → 宽度 2
GRINNING = "\U0001F600"  # 宽（EAW=W）


# ── 常量 ────────────────────────────────────────────────────────────


def test_版本与名字上限固定():
    assert CANVAS_TAG_REGISTRY_VERSION == 2
    assert CANVAS_TAG_NAME_MAX_LENGTH == 12


def test_调色板是那七个颜色且顺序固定():
    assert list(CANVAS_TAG_COLOR_PALETTE) == PALETTE_LITERALS


def test_预置色到id的映射固定():
    assert dict(PRESET_COLOR_TAG_IDS) == PRESET_ID_LITERALS


def test_预置色的回退名是中文在前():
    # 常量里存的是 **tuple**（不可变），出口（`get_canvas_tag_known_names`）回 list
    # ——分这一层是为了模块级常量不被就地改。
    assert list(PRESET_COLOR_FALLBACK_NAMES["color:red"]) == [
        "人物",
        "Character",
    ]
    assert list(PRESET_COLOR_FALLBACK_NAMES["color:deep-purple"]) == [
        "服装",
        "Costume",
    ]


def test_七个预置色各有一份i18n键():
    assert PRESET_COLOR_NAME_KEYS["color:red"] == "canvasTags.preset.red"
    assert PRESET_COLOR_NAME_KEYS["color:deep-purple"] == "canvasTags.preset.deepPurple"
    assert set(PRESET_COLOR_NAME_KEYS) == set(PRESET_ID_LITERALS.values())


def test_预置颜色标签没有name字段_名字挂在legacyNameKey上():
    tags = preset_color_tags()

    assert len(tags) == 7
    for tag in tags:
        assert set(tag) == {"id", "kind", "color", "legacyNameKey"}
        assert tag["kind"] == "color"
        assert tag["legacyNameKey"] == PRESET_COLOR_NAME_KEYS[tag["id"]]


def test_预置颜色标签的顺序按调色板走():
    assert [tag["color"] for tag in preset_color_tags()] == PALETTE_LITERALS
    assert [tag["id"] for tag in preset_color_tags()] == [
        PRESET_ID_LITERALS[name]
        for name in ("blue", "purple", "orange", "deepPurple", "red", "green", "yellow")
    ]


def test_种子是版本二_修订零_默认序_七色():
    seed = seed_tag_registry()

    assert seed == {
        "version": 2,
        "revision": 0,
        "orderMode": "default",
        "tags": preset_color_tags(),
    }


def test_每次拿到的种子都是新的副本():
    first = seed_tag_registry()
    first["tags"][0]["color"] = "#000000"

    assert seed_tag_registry()["tags"][0]["color"] == PALETTE_LITERALS[0]


def test_颜色判据与预置id判据():
    assert is_canvas_tag_color("#0A84FF") is True
    assert is_canvas_tag_color("#0a84ff") is False
    assert is_canvas_tag_color(None) is False
    assert is_preset_canvas_color_tag_id("color:red") is True
    assert is_preset_canvas_color_tag_id("keyword:abc") is False
    assert is_canvas_color_tag({"kind": "color", "color": "#0A84FF"}) is True
    assert is_canvas_color_tag({"kind": "color"}) is False
    assert is_canvas_color_tag({"kind": "keyword", "color": "#0A84FF"}) is False


# ── 名字宽度 ─────────────────────────────────────────────────────────


def test_一个汉字算两宽_不是一长():
    # 这一格是"别用 len() 顶"的钉子：六字正好 12 宽，七字 14 宽超限。
    assert count_canvas_tag_name_units("人" * 6) == 12
    assert validate_canvas_tag_name("人" * 6) is None
    assert validate_canvas_tag_name("人" * 7) == "too-long"


def test_半角字母一个算一宽():
    assert count_canvas_tag_name_units("abcdefghijkl") == 12
    assert validate_canvas_tag_name("abcdefghijkl") is None
    assert validate_canvas_tag_name("abcdefghijklm") == "too-long"


def test_日文假名_谚文_全角标点都算两宽():
    assert count_canvas_tag_name_units(HIRAGANA_A) == 2
    assert count_canvas_tag_name_units(HANGUL_GA) == 2
    assert count_canvas_tag_name_units(FULLWIDTH_BANG) == 2


def test_汉字与半角混排各算各的宽():
    assert count_canvas_tag_name_units("abc" + CJK_TWO) == 7


def test_emoji算两宽():
    assert count_canvas_tag_name_units(GRINNING) == 2


def test_空名与全空白名是required():
    assert validate_canvas_tag_name("") == "required"
    assert validate_canvas_tag_name("   ") == "required"
    assert validate_canvas_tag_name("\t\n") == "required"


def test_宽度判据先trim再数_两侧空白不吃额度():
    assert validate_canvas_tag_name("  " + "人" * 6 + "  ") is None


# ── 三类分叉：钉死本实现这边的实际结果（不是证明我们对了）────────────
#
# 实现按**码位**计数（没有字素分词器），不把整个字素丢进宽判据；三类的实际
# 结果都写在这里，改实现时这三条会红。


def test_分叉之组合字符_按码位计数为二():
    # 按字素计："e" + U+0301 合成**一个**字素 "é"，该字素里没有宽字符
    #       → 宽度 1。本实现按码位计：两个码位，各 1 宽 → 2。**更严**。
    assert count_canvas_tag_name_units("é") == 2
    assert validate_canvas_tag_name("é" * 12) == "too-long"


def test_分叉之区域指示符_旗帜按码位计数为四():
    # 按字素计：U+1F1EF U+1F1F5 合成**一个**字素，含 Regional_Indicator → 宽度 2。
    # 本实现按码位计：两个码位各 2 宽 → 4。**更严**（一面旗吃掉两个字的位置）。
    flag_jp = "\U0001F1EF\U0001F1F5"
    assert count_canvas_tag_name_units(flag_jp) == 4


def test_分叉之ZWJ序列_家庭表情按码位计数为八():
    # 按字素计：一家人 emoji 是一个字素、含 Extended_Pictographic → 宽度 2。
    # 本实现按码位计：3 个图形码位各 2 宽 + 2 个 ZWJ 各 1 宽 → 8。**更严**。
    family = "\U0001F468‍\U0001F469‍\U0001F467"
    assert count_canvas_tag_name_units(family) == 8


def test_分叉之ZWJ自身不宽但会占一格():
    assert count_canvas_tag_name_units("‍") == 1


# ── 默认色序 ────────────────────────────────────────────────────────


def test_默认色序按调色板排_不认识的色排最后():
    tags = [
        {"id": "k1", "kind": "keyword", "name": "z"},
        {"id": "color:yellow", "kind": "color", "color": "#FFD60A"},
        {"id": "color:red", "kind": "color", "color": "#FF5F57"},
        {"id": "color:blue", "kind": "color", "color": "#0A84FF"},
    ]

    ordered = order_canvas_tags_by_default_color(tags)

    assert [tag["id"] for tag in ordered] == [
        "color:blue",
        "color:red",
        "color:yellow",
        "k1",
    ]


def test_默认色序同色时保持相对次序():
    tags = [
        {"id": "a", "kind": "keyword", "name": "a"},
        {"id": "b", "kind": "keyword", "name": "b"},
        {"id": "c", "kind": "keyword", "name": "c"},
    ]

    assert [tag["id"] for tag in order_canvas_tags_by_default_color(tags)] == [
        "a",
        "b",
        "c",
    ]


def test_默认色序不改入参():
    tags = [
        {"id": "k1", "kind": "keyword", "name": "z"},
        {"id": "color:red", "kind": "color", "color": "#FF5F57"},
    ]
    before = copy.deepcopy(tags)

    order_canvas_tags_by_default_color(tags)

    assert tags == before


# ── normalizeV2Registry ─────────────────────────────────────────────


def _v2(tags: list, **extra: object) -> dict:
    return {"version": 2, "revision": 7, "orderMode": "custom", "tags": tags, **extra}


def _stored_color(tag_id: str, color: str) -> dict:
    """库里存的一条预置色标签：**必须带 `legacyNameKey`**。

    没有名字**也没有** i18n 键的条目会被规范化丢掉——用例里漏掉这一格会让人以为
    "颜色标签只要有 id 和色值就能活"。
    """
    return {
        "id": tag_id,
        "kind": "color",
        "color": color,
        "legacyNameKey": PRESET_COLOR_NAME_KEYS[tag_id],
    }


def test_规范化_版本不对或tags不是数组回None():
    assert normalize_v2_registry({"version": 1, "revision": 0, "tags": []}) is None
    assert normalize_v2_registry({"version": 2, "revision": 0, "tags": {}}) is None
    assert normalize_v2_registry("nope") is None


def test_规范化_关键字标签的kind由id推出来而不是沿用存储():
    raw = _v2([{"id": "keyword:a", "kind": "color", "name": "A"}])

    normalized = normalize_v2_registry(raw)

    assert normalized is not None
    tag = _find(normalized, "keyword:a")
    assert tag["kind"] == "keyword"
    assert "color" not in tag


def test_规范化_预置色id一定是颜色标签_颜色不认识就整条丢掉():
    raw = _v2(
        [
            # `kind` 写成 keyword，但 id 是预置色 → 推出来仍然是 color。
            {
                "id": "color:red",
                "kind": "keyword",
                "color": "#FF5F57",
                "legacyNameKey": "canvasTags.preset.red",
            },
            # 色值不在调色板里 → 整条丢掉（`legacyNameKey` 在也救不回来）。
            {
                "id": "color:green",
                "kind": "color",
                "color": "#123456",
                "legacyNameKey": "canvasTags.preset.green",
            },
        ]
    )

    normalized = normalize_v2_registry(raw)

    assert normalized is not None
    assert _find(normalized, "color:red")["kind"] == "color"
    # `color:green` 被丢了，随后由"补缺失预置色"那一格补回**官方**的 #30D158。
    assert _find(normalized, "color:green")["color"] == "#30D158"


def test_规范化_没有颜色值的颜色标签丢掉():
    # 有名字、没色值：丢。随后补回官方的那个预置色（带 i18n 键、不带 name）。
    raw = _v2([{"id": "color:red", "kind": "color", "name": "R"}])

    normalized = normalize_v2_registry(raw)

    assert normalized is not None
    assert _find(normalized, "color:red")["legacyNameKey"] == PRESET_COLOR_NAME_KEYS[
        "color:red"
    ]


def test_规范化_没有名字也没有i18n键的标签丢掉():
    raw = _v2(
        [
            {"id": "keyword:a", "kind": "keyword"},
            {"id": "keyword:b", "kind": "keyword", "name": "   "},
            {"id": "keyword:c", "kind": "keyword", "name": "  C  "},
        ]
    )

    normalized = normalize_v2_registry(raw)

    assert normalized is not None
    ids = {tag["id"] for tag in normalized["tags"]}
    assert "keyword:a" not in ids
    assert "keyword:b" not in ids
    assert _find(normalized, "keyword:c")["name"] == "C"


def test_规范化_颜色标签有颜色但没名字也没i18n键_一样丢掉():
    # 这一格是预置色标签**为什么必须带 legacyNameKey** 的钉子：`id` 认得出、
    # 色值也合法，但"没有名字"这一条照样把它丢掉——随后由"补缺失预置色"补回来。
    raw = _v2([{"id": "color:red", "kind": "color", "color": "#FF5F57"}])

    normalized = normalize_v2_registry(raw)

    assert normalized is not None
    assert _find(normalized, "color:red")["legacyNameKey"] == PRESET_COLOR_NAME_KEYS[
        "color:red"
    ]


def test_规范化_id空白或重复的丢掉只留第一条():
    raw = _v2(
        [
            {"id": "  keyword:a  ", "kind": "keyword", "name": "A"},
            {"id": "keyword:a", "kind": "keyword", "name": "A2"},
            {"id": "   ", "kind": "keyword", "name": "B"},
            {"id": 7, "kind": "keyword", "name": "C"},
            "not an object",
            None,
        ]
    )

    normalized = normalize_v2_registry(raw)

    assert normalized is not None
    assert _find(normalized, "keyword:a")["name"] == "A"


def test_规范化_补齐缺失的预置色():
    raw = _v2([{"id": "keyword:a", "kind": "keyword", "name": "A"}])

    normalized = normalize_v2_registry(raw)

    assert normalized is not None
    assert {tag["id"] for tag in normalized["tags"]} == set(
        PRESET_ID_LITERALS.values()
    ) | {"keyword:a"}


def test_规范化_默认序时全部按颜色重排_关键字落在颜色之后():
    raw = {
        "version": 2,
        "revision": 3,
        "orderMode": "default",
        "tags": [
            {"id": "keyword:a", "kind": "keyword", "name": "A"},
            _stored_color("color:yellow", "#FFD60A"),
            _stored_color("color:red", "#FF5F57"),
        ],
    }

    normalized = normalize_v2_registry(raw)

    assert normalized is not None
    assert [tag["id"] for tag in normalized["tags"]] == [
        PRESET_ID_LITERALS[name]
        for name in ("blue", "purple", "orange", "deepPurple", "red", "green", "yellow")
    ] + ["keyword:a"]


def test_规范化_自定义序时颜色在前_补齐的预置色居中_关键字在后():
    raw = _v2(
        [
            {"id": "keyword:a", "kind": "keyword", "name": "A"},
            _stored_color("color:yellow", "#FFD60A"),
            {"id": "keyword:b", "kind": "keyword", "name": "B"},
            _stored_color("color:red", "#FF5F57"),
        ]
    )

    normalized = normalize_v2_registry(raw)

    assert normalized is not None
    assert [tag["id"] for tag in normalized["tags"]] == [
        "color:yellow",
        "color:red",
        # 补回来的五个预置色（调色板顺序里挖掉已有的两个）
        "color:blue",
        "color:purple",
        "color:orange",
        "color:deep-purple",
        "color:green",
        "keyword:a",
        "keyword:b",
    ]


def test_规范化_顺序模式不认识就当默认():
    raw = _v2([], orderMode="weird")
    assert normalize_v2_registry(raw)["orderMode"] == "default"


def test_规范化_整数值的浮点修订号照收并收成_int():
    """⚠️ **值判据不是类型判据**。

    判据按值判断修订号是否安全非负整数：`3.0` 与 `3` 是**同一个值**，都通过。
    改用 `isinstance(value, int)` 会把一份 `"revision": 3.0` 的 `vault.json`
    判成**坏了 → 500 "is corrupted"**——那个诊断是**假的**，值完全合法。

    收成 `int` 与 JS 的序列化口径一致（`JSON.stringify(3.0)` 就是 `3`）。
    """
    normalized = normalize_v2_registry(_v2([], revision=3.0))

    assert normalized is not None
    assert normalized["revision"] == 3
    assert isinstance(normalized["revision"], int)


def test_读回来_整数值的浮点修订号不算坏():
    parsed = parse_persisted_registry(
        {"version": 2, "revision": 3.0, "orderMode": "default", "tags": []}
    )

    assert parsed["revision"] == 3


def test_规范化_修订号不是安全非负整数就当零():
    for bad in [-1, 2.5, "3", None, True, 2**53]:
        normalized = normalize_v2_registry(_v2([], revision=bad))
        assert normalized is not None
        assert normalized["revision"] == 0, bad

    assert normalize_v2_registry(_v2([], revision=0))["revision"] == 0
    assert normalize_v2_registry(_v2([], revision=99))["revision"] == 99


def test_规范化_出网形状固定为四键且标签只有那五个键():
    raw = _v2([{"id": "keyword:a", "kind": "keyword", "name": "A", "junk": 1}])

    normalized = normalize_v2_registry(raw)

    assert set(normalized) == {"version", "revision", "orderMode", "tags"}
    assert set(_find(normalized, "keyword:a")) == {"id", "kind", "name"}


# ── parsePersistedRegistry ──────────────────────────────────────────


def test_读回来_正常名册原样通过():
    stored = seed_tag_registry()

    parsed = parse_persisted_registry(stored)

    assert parsed == stored


def test_读回来_版本不对就是坏了():
    with pytest.raises(CanvasTagRegistryCorruptedError):
        parse_persisted_registry({"version": 1, "revision": 0, "tags": []})


def test_读回来_tags不是数组就是坏了():
    with pytest.raises(CanvasTagRegistryCorruptedError):
        parse_persisted_registry({"version": 2, "revision": 0, "tags": "nope"})


def test_读回来_修订号不是安全非负整数就是坏了():
    for bad in [None, -1, 1.5, "0", True]:
        with pytest.raises(CanvasTagRegistryCorruptedError):
            parse_persisted_registry(
                {"version": 2, "revision": bad, "tags": [], "orderMode": "default"}
            )


def test_读回来_不是对象就是坏了():
    for bad in ["nope", 7, None, []]:
        with pytest.raises(CanvasTagRegistryCorruptedError):
            parse_persisted_registry(bad)


def test_读回来_源里重复的id就是坏了():
    with pytest.raises(CanvasTagRegistryCorruptedError):
        parse_persisted_registry(
            {
                "version": 2,
                "revision": 0,
                "orderMode": "default",
                "tags": [
                    {"id": "keyword:a", "kind": "keyword", "name": "A"},
                    {"id": "keyword:a", "kind": "keyword", "name": "A2"},
                ],
            }
        )


def test_读回来_源里被规范化丢掉的条目就是坏了():
    # 这一格是"坏了不是静默丢"的钉子：`keyword:a` 没有名字也没有 i18n 键，
    # 规范化会把它丢掉——**丢掉就是坏了**，不是"名册就这么小"。
    with pytest.raises(CanvasTagRegistryCorruptedError):
        parse_persisted_registry(
            {
                "version": 2,
                "revision": 0,
                "orderMode": "default",
                "tags": [{"id": "keyword:a", "kind": "keyword"}],
            }
        )


def test_读回来_补预置色不算坏():
    parsed = parse_persisted_registry(
        {
            "version": 2,
            "revision": 4,
            "orderMode": "custom",
            "tags": [{"id": "keyword:a", "kind": "keyword", "name": "A"}],
        }
    )

    assert len(parsed["tags"]) == 8
    assert parsed["revision"] == 4


# ── getCanvasTagKnownNames ──────────────────────────────────────────


def test_已知名_有名字就用名字():
    assert get_canvas_tag_known_names(
        {"id": "keyword:a", "kind": "keyword", "name": "A"}
    ) == ["A"]


def test_已知名_没名字的预置色回退到中英两名():
    assert get_canvas_tag_known_names(
        {"id": "color:red", "kind": "color", "color": "#FF5F57"}
    ) == ["人物", "Character"]


def test_已知名_既没名字也不是预置色就是空表():
    assert get_canvas_tag_known_names({"id": "keyword:a", "kind": "keyword"}) == []


def test_已知名_只有空白名字不算有名字():
    assert get_canvas_tag_known_names(
        {"id": "color:red", "kind": "color", "name": "   "}
    ) == ["人物", "Character"]


# ── isValidCanvasTagOrder ───────────────────────────────────────────


def _order_registry() -> dict:
    return seed_tag_registry()


def test_排序判据_完整排列通过():
    registry = _order_registry()
    ids = [tag["id"] for tag in registry["tags"]][::-1]

    assert is_valid_canvas_tag_order(ids, registry) is True


def test_排序判据_少一个不通过():
    registry = _order_registry()
    ids = [tag["id"] for tag in registry["tags"]][:-1]

    assert is_valid_canvas_tag_order(ids, registry) is False


def test_排序判据_重复一个不通过():
    registry = _order_registry()
    ids = [tag["id"] for tag in registry["tags"]]
    ids[-1] = ids[0]

    assert is_valid_canvas_tag_order(ids, registry) is False


def test_排序判据_多一个不认识的不通过():
    registry = _order_registry()
    ids = [tag["id"] for tag in registry["tags"]] + ["keyword:zzz"]

    assert is_valid_canvas_tag_order(ids, registry) is False


def test_排序判据_空表不通过():
    assert is_valid_canvas_tag_order([], _order_registry()) is False


def test_排序判据_非字符串项不通过():
    registry = _order_registry()
    ids = [tag["id"] for tag in registry["tags"]]
    ids[0] = 7

    assert is_valid_canvas_tag_order(ids, registry) is False


def _find(registry: dict, tag_id: str) -> dict:
    for tag in registry["tags"]:
        if tag["id"] == tag_id:
            return tag
    raise AssertionError(f"tag {tag_id!r} not in registry")
