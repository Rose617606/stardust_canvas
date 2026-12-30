"""节点尺寸解析。

这一块是落位的**前置**：不算出多大，就算不出撞不撞。
三处最容易写错的判据各有一组用例：缩放管长边、`Math.round` 不是银行家舍入、
空视频卡与占位符各有自己一套形状。
"""

import pytest

from canvas.node_size import (
    AUDIO_CARD_SIZE,
    FILE_CARD_DEFAULT_SIZE,
    IMAGE_CARD_DEFAULT_SIZE,
    NODE_SIZE_MAX,
    NODE_SIZE_MIN,
    PLACEHOLDER_CARD_HEIGHTS,
    TABLE_CARD_DEFAULT_SIZE,
    TEXT_CARD_DEFAULT_SIZE,
    VIDEO_EMPTY_CARD_SIZE,
    compute_node_size,
    default_node_size_for_kind,
    default_node_size_for_type,
    is_idle_empty_video_node,
    parse_aspect_ratio,
    placeholder_node_size,
    resolve_node_footprint,
)


def _node(node_id: str = "n1", node_type: str = "image", **extra: object) -> dict:
    return {"id": node_id, "type": node_type, "positions": {}, **extra}


# ── 缩放 ────────────────────────────────────────────────────────────


def test_缩放_长边贴上限_短边按比例():
    assert compute_node_size(1920, 1080) == {"width": 350, "height": 197}


def test_缩放_极端比例时短边被下限夹住_图会被拉():
    # Why 这条与直觉相反：缩放**不管宽高比**——
    # 1000×100 缩完短边是 35，被 NODE_SIZE_MIN 夹回 100。
    # 也就是说极扁的图**会被拉高**。
    assert compute_node_size(1000, 100) == {"width": NODE_SIZE_MAX, "height": NODE_SIZE_MIN}


def test_缩放_小图会被放大到贴上限():
    # 缩放系数不受 1 限制：10×10 的系数是 35，直接放大到 350×350。
    assert compute_node_size(10, 10) == {"width": NODE_SIZE_MAX, "height": NODE_SIZE_MAX}


def test_缩放_宽高为_零或负返回_None():
    for width, height in ((0, 100), (100, 0), (-1, 100), (100, -1)):
        assert compute_node_size(width, height) is None, (width, height)


def test_缩放_不合法输入返回_None_而不是默认尺寸():
    # 给默认值会把"不知道"伪装成"知道"——调用方就落不到下一级兜底了。
    #
    # 留在这里的四个"没给"：`None` 与缺参都不产生尺寸。
    for width, height in ((None, 100), (100, None), (None, None), (None, 0)):
        assert compute_node_size(width, height) is None, (width, height)


def test_缩放_判的是值不是类型_数字字符串与布尔照收():
    """数字字符串与布尔按数值语义参与缩放，BOM 前缀按 JS 空白集剥掉。

    这几格必须一起钉：判据是"这个值能不能当数用"，不是"它是不是 number"。
    若在函数头加一道 `isinstance(width, (int, float))` 的闸，会把"数字样子的值"
    整族判成"没有尺寸"：`size` 键干脆不写，节点用默认尺寸落位。

    `"\\uFEFF100"` 那一格是**反向**的坑：BOM 在 JS 的空白集里、
    不在 Python 的 `strip()` 里——所以要走 `src/canvas/prune.py` 的 `trim_text`，不能 `strip()`。
    """
    for width, height, expected in (
        ("100", "50", {"width": 350, "height": 175}),
        ("100", 50, {"width": 350, "height": 175}),
        (True, 100, {"width": 100, "height": 350}),
        (100, True, {"width": 350, "height": 100}),
        ("1e2", 100, {"width": 350, "height": 350}),
        ("﻿100", 100, {"width": 350, "height": 350}),
    ):
        assert compute_node_size(width, height) == expected, (width, height)


def test_缩放_零与假的几种写法都早退_但理由各不同():
    """零值类与转不出数类的结果都是无尺寸（`None`）。

    | 输入 | 为什么 |
    |---|---|
    | `("", 100)` / `(" ", 100)` | `Number("")` 与 `Number(" ")` 都是 0 |
    | `(false, 100)` | `Number(false)` 是 0 |
    | `("0", 100)` / `("-5", 100)` | 转得出来，但 `<= 0` |
    | `("abc", 100)` / `("1_000", 100)` / `("１００", 100)` | 转不出数（见下一条） |

    前四行回 `None`，最后一类也回 `None`——那一格是刻意取舍：NaN 落不进 JSON。
    """
    for width, height in (
        ("", 100),
        (" ", 100),
        (False, 100),
        ("0", 100),
        ("-5", 100),
        ("-0", 100),
        (0.0, 100),
    ):
        assert compute_node_size(width, height) is None, (width, height)


def test_缩放_转不出数的那些一律回_None_含三格刻意取舍():
    """`_js_size_operand` 的两条边界判据，逐格钉住：

    | 输入 | 结果 | 为什么 |
    |---|---|---|
    | `"abc"` / `"1_000"` / `"１００"` / `"\\u008512"` / `{}` | `None` | 算出来是个存不进 JSON 的尺寸 |
    | `("Infinity", 100)` | `None` | 同上（无穷进算术） |
    | `"0x64"` | `None` | **只认十进制字面量**（`Number("0x64")` 是 100） |
    | `[100]` | `None` | **不做非标量的 `String()` 强制转换** |
    | `[]` | `None` | 这一格与"转不出数"同归（`Number([])` 是 0） |

    后两条是**划定的边界**，不是"漏了"：形状表借的 `src/canvas/value_semantics.py` 的
    `DECIMAL_LITERAL_RE`（只认十进制），非标量一律当转不出——`src/server/app.py` 的
    `_js_number` 对数组/对象是同一条取舍。前两条同族：算出的是存不进 JSON 的值。
    """
    for width, height in (
        ("abc", 100),
        ("1_000", 100),
        ("１００", 100),
        ("\u008512", 100),
        ("Infinity", 100),
        ({}, 100),
        ("0x64", 100),
        ([100], 100),
        ([], 100),
    ):
        assert compute_node_size(width, height) is None, (width, height)


def test_缩放_非有限数不崩_NaN_早退回_None():
    """NaN 与负无穷都回 `None`：

    `(NaN, 100)`、`(100, NaN)`、`(NaN, NaN)`、`(-Infinity, 100)` 都不产生尺寸
    （`-Inf <= 0` 让它早退）。

    Why 要单独钉：**`NaN <= 0` 是假**——若只判 `width <= 0`，NaN 会一路走到
    `math.floor(NaN)` 抛 `ValueError`。非有限值要在第一步就早退。
    """
    for width, height in (
        (float("nan"), 100),
        (100, float("nan")),
        (float("nan"), float("nan")),
        (float("-inf"), 100),
        (100, float("-inf")),
    ):
        assert compute_node_size(width, height) is None, (width, height)


def test_缩放_正无穷与巨整数是刻意取舍的一格():
    """`+Infinity` 与装不进 float 的巨整数都回 `None`。

    无穷若继续参与缩放，长边会得到 NaN（无穷乘 0），而 **NaN 存不进 JSON**，
    所以当没有尺寸；`10**400` 这类巨整数同属这一格（不防会抛
    `OverflowError: int too large to convert to float`）。

    Why 不保留 NaN：它下一步就是写进 `sizes[mode]`，而 **NaN 存不进 JSON**
    （非有限数落盘按 `JSON.stringify` 写 null）。与 `src/canvas/incremental_layout.py`
    的 `_resolve_source_size` 同一条判据——算出存不进去的值不算"能跑"，宁可当没有尺寸。
    """
    assert compute_node_size(float("inf"), 100) is None
    assert compute_node_size(100, float("inf")) is None
    assert compute_node_size(10**400, 100) is None
    # 对照：装得进 float 的巨整数照常算（别把闸开太大）。
    assert compute_node_size(10**308, 100) == {"width": 350, "height": 100}


def test_缩放用的是四舍五入不是银行家舍入():
    # Why 单列一条：Python 的 round() 把 .5 舍到**偶数**（round(262.5) == 262），
    # 而 JS 的 Math.round 一律向上（263）。差这 1 像素会进落位计算，
    # 可能让"贴边不算相交"那条判据翻面。
    #
    # 400×300：缩放系数 0.875 → 高 262.5。JS 给 263，银行家舍入给 262。
    assert compute_node_size(400, 300) == {"width": 350, "height": 263}


# ── 比例解析 ────────────────────────────────────────────────────────


def test_比例_三种分隔符都认():
    for text in ("16:9", "16x9", "16/9", " 16 : 9 "):
        assert parse_aspect_ratio(text) == {"w": 16.0, "h": 9.0}, text


def test_比例_小数也认():
    assert parse_aspect_ratio("1.5:1") == {"w": 1.5, "h": 1.0}


def test_比例_auto_与空串都是不指定():
    # `auto` 不是 1:1，是"没指定"——当成 1:1 会给每个没填的占位卡一个方卡。
    for text in ("auto", "AUTO", "", "   ", None, 123, "16:", ":9", "abc"):
        assert parse_aspect_ratio(text) is None, text


def test_比例_只吃_ASCII_数字_全角与阿拉伯印度数字都不认():
    """全角数字与阿拉伯-印度数字都不认，回 `None`。

    Why 会分叉：JS 的 `\\d` = `[0-9]`（ASCII），Python 的 `\\d` 是 **Unicode 数字**。
    Python 还认 U+FF10 / U+0660 / U+06F0 / U+0966。
    """
    assert parse_aspect_ratio("１６:９") is None  # 全角
    assert parse_aspect_ratio("١٦:٩") is None  # 阿拉伯-印度数字
    # 下游后果：认不出比例 → 占位卡回默认**方图**，不是 350×197。
    assert placeholder_node_size("pending", "１６:９", "image") == {
        "width": 350,
        "height": 350,
    }


def test_比例_空白的字符集按_JS_的来_两边各宽一点():
    """两边的 `\\s` 字符类不同，三格分叉，而且**方向不一样**——直译 `\\s` 两头都错。

    | 码点 | JS 的 `\\s` | Python 的 `\\s` |
    |---|---|---|
    | U+001C-001F、U+0085 | 不认 | **认** |
    | U+FEFF | **认** | 不认 |
    | U+00A0 / U+1680 / U+2000-200A / U+2028 / U+2029 / U+202F / U+205F / U+3000 | 认 | 认（两边同） |
    """
    # Python 更宽的两格：JS 不认这几个空白。
    assert parse_aspect_ratio("16\u001c:9") is None
    assert parse_aspect_ratio("16\u0085:9") is None
    # JS 更宽的一格：U+FEFF 是 JS 的空白、不是 Python 的——这里能认出比例。
    assert parse_aspect_ratio("16﻿:9") == {"w": 16.0, "h": 9.0}
    # 对照组：NBSP 两边都认（别把整个空白表做窄了）。
    assert parse_aspect_ratio("16 :9") == {"w": 16.0, "h": 9.0}


# ── 占位符尺寸 ──────────────────────────────────────────────────────


def test_占位符_高度按状态定():
    for status, height in PLACEHOLDER_CARD_HEIGHTS.items():
        assert placeholder_node_size(status, None, None) == {"width": 350, "height": height}


def test_占位符_未知状态按生成中算():
    assert placeholder_node_size("weird", None, None) == {"width": 350, "height": 248}


def test_占位符_状态不可哈希时不再崩_回生成中():
    """不可哈希的状态回默认高度 248。

    若直接 `PLACEHOLDER_CARD_HEIGHTS.get(status, …)`，对**不可哈希**的 status 会当场抛
    `TypeError`（`status` 是画布文件里的持久化字段，`{"status": []}` 是一份合法 JSON）。
    取不到表里的键就当"生成中"处理。
    """
    for status in ([], {}, ["pending"], 5, True, None):
        assert placeholder_node_size(status, None, None) == {
            "width": 350,
            "height": 248,
        }, status


def test_占位符_非字符串状态里有一格刻意取舍():
    """`["pending"]` 按输入校验处理：不是字符串就当"取不到" → 248。

    若按字符串强转，`["pending"]` 会变成 `"pending"`、命中表里的 188。
    Why 不做 `String(status)` 强转：那会把一个**坏形状**的值洗成"看着合理的版面"，
    比回默认更坏——这里补的是输入校验，不是对象模型。
    """
    assert placeholder_node_size(["pending"], None, None) == {"width": 350, "height": 248}


def test_占位符_原型链上的键_走默认高度():
    """原型链上的键按"取不到"处理，回 248。

    在 JS 里 `PLACEHOLDER_CARD_HEIGHTS["constructor"]` 会命中
    `Object.prototype.constructor`——一个**函数**，它会被当 `height` 用；
    `"__proto__"` 则是 `Object.prototype` 本体。Python 的 dict 没有原型链，这里回 248。
    **那种值不是尺寸，是 JS 对象模型漏出来的东西。**
    """
    for status in ("constructor", "toString", "__proto__", "valueOf", "hasOwnProperty"):
        assert placeholder_node_size(status, None, None) == {
            "width": 350,
            "height": 248,
        }, status


def test_占位符_音频固定尺寸_不吃比例():
    assert placeholder_node_size("generating", "16:9", "audio") == dict(AUDIO_CARD_SIZE)


def test_占位符_图片视频有比例就按比例():
    out = placeholder_node_size("generating", "16:9", "image")
    assert out == {"width": 350, "height": 197}


def test_占位符_图片视频没比例就用图片默认尺寸():
    assert placeholder_node_size("pending", None, "video") == dict(IMAGE_CARD_DEFAULT_SIZE)


def test_占位符_出错三态一律不吃比例():
    # Why：出错三态展示的是"出事了"的外框，不是"将来会长成什么样"。
    # 按比例算会让一个出错的 16:9 占位卡变成一张扁图，用户看不出它是失败的。
    for status in ("error", "recoverable_error", "status_unknown"):
        assert placeholder_node_size(status, "16:9", "image") == {
            "width": 350,
            "height": 216,
        }, status


# ── 默认尺寸两张表 ──────────────────────────────────────────────────


def test_按类型的默认表_含_table_与_sticker():
    assert default_node_size_for_type("table") == dict(TABLE_CARD_DEFAULT_SIZE)
    assert default_node_size_for_type("sticker") == {"width": 56, "height": 56}
    assert default_node_size_for_type("audio") == dict(AUDIO_CARD_SIZE)
    assert default_node_size_for_type("text") == dict(TEXT_CARD_DEFAULT_SIZE)
    assert default_node_size_for_type("file") == dict(FILE_CARD_DEFAULT_SIZE)
    assert default_node_size_for_type("video") == dict(IMAGE_CARD_DEFAULT_SIZE)


def test_按种类的默认表_是另一张():
    # Why 留两条：这两张表服务不同调用点。
    # 合并成一个在 table / sticker 上会静默给出另一张表的答案。
    assert default_node_size_for_kind("video") == dict(IMAGE_CARD_DEFAULT_SIZE)
    assert default_node_size_for_kind("file") == dict(FILE_CARD_DEFAULT_SIZE)
    assert default_node_size_for_kind("sticker") == dict(IMAGE_CARD_DEFAULT_SIZE)  # 与上面不同


def test_文本卡默认尺寸_用户拍板为产品值():
    """**文本卡默认尺寸 400×600**（落位 footprint），是产品值。

    这里写死**产品值**而不是引用常量：谁把常量改了，这条当场红。
    """
    assert TEXT_CARD_DEFAULT_SIZE == {"width": 400, "height": 600}
    assert default_node_size_for_type("text") == {"width": 400, "height": 600}
    assert default_node_size_for_kind("text") == {"width": 400, "height": 600}


# ── 空视频卡 ────────────────────────────────────────────────────────


def test_空视频卡_三个条件缺一不可():
    assert is_idle_empty_video_node(_node(type="video", isEmpty=True)) is True
    assert is_idle_empty_video_node(_node(type="image", isEmpty=True)) is False
    assert is_idle_empty_video_node(_node(type="video", isEmpty=False)) is False
    assert is_idle_empty_video_node(_node(type="video", isEmpty=True, assetId="a1")) is False


def test_空视频卡_空串_assetId_不算有资产():
    # 空串在 JS 真值判断里为假：空串 assetId 不算"已经有资产"，这张卡仍然是空的。
    assert is_idle_empty_video_node(_node(type="video", isEmpty=True, assetId="")) is True


def test_空视频卡_在途状态不算闲着():
    for status in ("pending", "generating", "loading", "queue_paused", "error"):
        node = _node(type="video", isEmpty=True, data={"status": status})
        assert is_idle_empty_video_node(node) is False, status


def test_空视频卡_没设状态算闲着():
    assert is_idle_empty_video_node(_node(type="video", isEmpty=True, data={})) is True


# ── 四级兜底 ────────────────────────────────────────────────────────


def test_兜底_sizes_按模式优先于_size():
    node = _node(sizes={"freeform": {"width": 1, "height": 2}}, size={"width": 9, "height": 9})
    assert resolve_node_footprint(node, "freeform") == {"width": 1, "height": 2}
    # 另一种模式没有自己的尺寸 → 落到 size
    assert resolve_node_footprint(node, "workflow") == {"width": 9, "height": 9}


def test_兜底_再落到调用方给的_fallback():
    node = _node()
    assert resolve_node_footprint(node, "freeform", {"width": 7, "height": 8}) == {
        "width": 7,
        "height": 8,
    }


def test_兜底_最后才落到类型默认表():
    assert resolve_node_footprint(_node(type="table"), "freeform") == dict(TABLE_CARD_DEFAULT_SIZE)


def test_兜底_坏形状的_sizes_size_当没给_往下一级落():
    """坏形状当"没给"：`sizes[mode]` 或 `size` 不是合法 footprint 时往下一级落。

    若只挡 `null` / `undefined`，坏形状会直接传出去：`sizes: {grid: 5}`
    + `size: {width: 111, height: 222}` 会回 **`5`**；这里**往下一级落**，回 `{111, 222}`。

    | 候选 | 结果 | 为什么 |
    |---|---|---|
    | `sizes[mode] = {}` | `{}` | `{}` 是合法的空 footprint |
    | `sizes[mode] = 5` / `[]` / `0` / `""` | 当"没给"，落下一级 | 不是 footprint |
    | `size = {}` | `{}` | 合法的空 footprint |
    | `size = 0` / `[]` | 当"没给" | 不是 footprint |
    | `sizes` 整个不是对象（`"grid"` / `5`） | 落 `size` | 属性访问取不到 |

    **为什么坏形状不直接回**：裸数字当对象取属性会得到 `undefined`，落进落位计算
    就是 **NaN 坐标**——**一份存不进去的画布**；若直接回该值，Python 的 `5["width"]`
    会直接抛，代价更大。与 `src/canvas/incremental_layout.py` 的
    `_resolve_source_size` 同一条判据：坏形状当"没给"。
    """
    # ① 坏形状当"没给" → 落到下一级（`size`）
    dirty = {"width": 111, "height": 222}
    for bad in (5, [], 0, "", False):
        node = _node(sizes={"freeform": bad}, size=dirty)
        assert resolve_node_footprint(node, "freeform") == dirty, bad
    # ② `{}` 与前一条**不同**：它是合法 footprint，直接回
    assert resolve_node_footprint(_node(sizes={"freeform": {}}), "freeform") == {}
    assert resolve_node_footprint(_node(size={}), "freeform") == {}
    # ③ `size` 是坏形状 → 再往下落（fallback → 类型默认表）
    assert resolve_node_footprint(_node(size=0), "freeform") == dict(IMAGE_CARD_DEFAULT_SIZE)
    assert resolve_node_footprint(
        _node(size=[], type="table"), "freeform"
    ) == dict(TABLE_CARD_DEFAULT_SIZE)
    # ④ 连 `fallback` 都是坏形状时**不许崩**——落到类型默认表。
    #    （落到"没有可用尺寸"与 ①②③ 同一条判据。
    #     `dict(0)` 会当场抛 TypeError，所以这一格是防御性的。）
    assert resolve_node_footprint(_node(), "freeform", 0) == dict(IMAGE_CARD_DEFAULT_SIZE)
    # ⑤ `sizes` 整个不是对象：属性访问取不到 → 落 `size`
    assert resolve_node_footprint(_node(sizes="grid", size=dirty), "freeform") == dirty


def test_空视频卡与占位符优先于节点自己记的尺寸():
    # 这两级的形状是"这类卡该长什么样"，不是"用户摆成了什么样"。
    empty_video = _node(type="video", isEmpty=True, size={"width": 999, "height": 999})
    assert resolve_node_footprint(empty_video, "freeform") == dict(VIDEO_EMPTY_CARD_SIZE)

    placeholder = _node(type="placeholder", size={"width": 999, "height": 999},
                        data={"status": "generating"})
    assert resolve_node_footprint(placeholder, "freeform") == {"width": 350, "height": 248}
