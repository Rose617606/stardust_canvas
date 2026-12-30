"""节点占多大：默认尺寸表、按资产比例缩放、空卡与占位符的特殊形状。

**与 `placement.py` 是两件事**：那边算"摆在哪"，这边算"多大"——
落位需要尺寸才能算不撞，所以这一块是落位的前置。

四处值得留意的判据：

1. **缩放上限管的是"长边"**（`Math.min(MAX/w, MAX/h)`），不是宽高各自夹：
   一张 1000×100 的图缩完是 350×35（长边贴上限），不是 350×100。
2. **`Math.round` 是"四舍五入"不是"银行家舍入"**——Python 的 `round()` 会把
   `0.5` 舍到偶数，同一个比例算出来会差 1 像素。见 `js_round`。
3. **空视频卡与占位符各有自己的一套形状**，不能拿默认尺寸表糊过去——
   占位符的高度按**状态**定（生成中比排队中高 60px），空视频卡固定 350×280。
4. **宽高判的是"值"不是"类型"**：`if (!w2 || !h || w2 <= 0 || h <= 0)`
   对 `"100"` 这种**数字字符串**照样成立（`"100" <= 0` 走隐式转换），布尔同理
   （`true` 是 1）。见 `_js_size_operand`。
"""

import math
import re
from typing import Any, Mapping

from .models import CanvasFile, CanvasNode
# `DECIMAL_LITERAL_RE` 是 `value_semantics` 里的"十进制字面量"形状表（`Number(str)` 认的
# 整个串）。**借它、不再写第二份**——两份正则漂开就是两个 `Number()`（`server/app.py`
# 借 `group_ops._JS_NUMBER_RE` 是同一条规矩）。
from .value_semantics import DECIMAL_LITERAL_RE, is_truthy, trim_text

# ── 缩放边界 ───────────────────────────────────────────────────────
NODE_SIZE_MIN = 100
NODE_SIZE_MAX = 350

# ── 各类型的默认尺寸 ───────────────────────────────────────────────
VIDEO_EMPTY_CARD_SIZE: Mapping[str, int] = {"width": 350, "height": 280}
AUDIO_CARD_SIZE: Mapping[str, int] = {"width": 350, "height": 150}
# 文本卡默认尺寸 **400×600**（落位 footprint）——**有意不同于旧值 350×500**。
# 旧值仍由对比用例的夹具钉着；别把夹具改成 400×600。
TEXT_CARD_DEFAULT_SIZE: Mapping[str, int] = {"width": 400, "height": 600}
IMAGE_CARD_DEFAULT_SIZE: Mapping[str, int] = {"width": 350, "height": 350}
TABLE_CARD_DEFAULT_SIZE: Mapping[str, int] = {"width": 350, "height": 200}
FILE_CARD_DEFAULT_SIZE: Mapping[str, int] = {"width": 350, "height": 76}
FILE_PREVIEW_SIZE: Mapping[str, int] = {"width": 820, "height": 480}
FILE_PREVIEW_MIN_SIZE: Mapping[str, int] = {"width": 320, "height": 200}
STICKER_CARD_SIZE: Mapping[str, int] = {"width": 56, "height": 56}

# 占位符：宽度固定，**高度按状态**。
PLACEHOLDER_CARD_WIDTH = 350
PLACEHOLDER_CARD_HEIGHTS: Mapping[str, int] = {
    "pending": 188,
    "queue_paused": 188,
    "generating": 248,
    "error": 216,
    # 恢复保留的失败与 error 同款外框。
    "recoverable_error": 216,
    # 提交结果未知用中性外框，footprint 相同。
    "status_unknown": 216,
}

# 这三种状态**不吃比例**——它们不是"正在生成的样子"，是"出事了的样子"，
# 一律走状态高度。
PLACEHOLDER_NON_RATIO_STATUSES = ("error", "recoverable_error", "status_unknown")

# 视频空卡在什么状态下**不算"闲着"**（于是也不吃空卡那套形状）。
VIDEO_EMPTY_NON_IDLE_STATUSES = (
    "pending",
    "generating",
    "loading",
    "queue_paused",
    "error",
)

# 组的内边距（算组的包围盒时用）。
GROUP_NODE_PADDING_X = 24
GROUP_NODE_PADDING_TOP = 48
GROUP_NODE_PADDING_BOTTOM = 24

# 比例字符串：`16:9` / `16x9` / `16/9`，两侧允许空格，小数允许。
#
# ⚠️ **JS 的字符类不是 Python 的字符类**——不能在两边直接写 `\d` / `\s`。
# 两者的判定差异如下（同一码点在 Node 与 Python 两侧对照）：
#
# | 类 | JS | Python | 差在哪 |
# |---|---|---|---|
# | `\d` | 只认 `0-9` | 还认 U+FF10、U+0660、U+06F0、U+0966… | **Python 宽**：全角与阿拉伯-印度数字照收 |
# | `\s` | `\t\n\v\f\r    -     　﻿` | 少了 U+FEFF，多了 U+001C-001F 与 U+0085 | **两边各宽一点** |
#
# 三处都会改判据：
#   `"１６:９"`      本判据不认（占位卡回默认方图）、Python 的 `\d` 会认成 16:9；
#   `"16\u0085:9"`  本判据不认（U+0085 不是空白）、Python 的 `\s` 认；
#   `"16﻿:9"`  **反过来**——本判据认（U+FEFF 是空白）、Python 的 `\s` 不认。
#
# `\Z` 而不是 `$`：JS 的 `$`（不带 `m`）只在**串尾**匹配，Python 的 `$` 还认
# "结尾那一个换行"。`trim_text` 之后这一格到不了，但用它把语义钉死。
_JS_WHITESPACE_CLASS = r"\t\n\v\f\r    -     　﻿"
_ASPECT_RATIO_PATTERN = re.compile(
    r"^([0-9]+(?:\.[0-9]+)?)"
    r"[" + _JS_WHITESPACE_CLASS + r"]*[:x/]"
    r"[" + _JS_WHITESPACE_CLASS + r"]*"
    r"([0-9]+(?:\.[0-9]+)?)\Z"
)


def js_round(value: float) -> int:
    """JS 的 `Math.round`：**四舍五入**（.5 一律向上）。

    Why 不能用 Python 的 `round()`：那是**银行家舍入**——`round(0.5) == 0`、
    `round(2.5) == 2`。同一张图的缩放结果会差 1 像素，而尺寸进的是落位计算，
    差 1 就可能让"贴边不算相交"那条判据翻转。★ **同族三份**（三份**函数体相同**，
    只有 docstring 不同）：本份 ＝ `thumbnail_service.py` 的 `js_round`
    ＝ `file_node.py` 的 `_js_round`——合并三份要改代码，另行处理。
    """
    return math.floor(value + 0.5)


def _js_size_operand(value: Any) -> float | None:
    """`w2` / `h` 在比较与算术里被**隐式转换**成的那个数（`ToNumber` 的标量支）。

    回 `None` = 转不出数（`NaN`）或本就不是标量。**判据是值，不是类型**：
    `"100" <= 0` 先把左边转成 100 再比，所以数字字符串与布尔**照收**。

    Why 这一层非有不可（那一行只写了一个 `if`）：
    比较/算术运算符自己会做 `ToNumber`，Python 的 `<=` 对 `str` 与 `int`
    直接抛，`isinstance(width, (int, float))` 那道闸于是把"是数字样子的值"
    判成"没有尺寸"——有一格（例如：`compute_node_size("100","50")` → `{350,175}`，
    本实现曾连 `size` 键都不写）。

    四种标量的对照：

    | 输入 | `Number()` | 目标换算结果 | 这里 |
    |---|---|---|---|
    | `true` / `false` | `1` / `0` | `{100,350}` / `undefined` | 同 |
    | `"100"` / `"1e2"` / `"﻿100"`（BOM） | `100` | 算出真尺寸 | 同 |
    | `""` / `" "` | `0` | `undefined`（`<= 0`） | 同 |
    | `"0x64"` | **`100`** | `{350,350}` | **`None`**（见下） |

    ⚠️ **两条记录的实现边界**（都不是"顺手"的取舍，与相邻模块同一条判据）：

    1. **非十进制字面量不收**：`Number("0x64")` 是 100，这里当转不出。
       形状表借的是 `value_semantics.DECIMAL_LITERAL_RE`（十进制那一支）——`prune._gt_zero`
       与 `server/app.py._js_number` 记录的同一处边界（前者明文写着、后者另走一张表）。
    2. **非标量一律当转不出**：`Number([100])` 是 100、`Number({})` 是 NaN，
       要完全对齐它，得把 `String()` 那一支也实现；`server/app.py._js_number` 对
       数组/对象是**同一条**记录取舍（"要么实现整个 ToNumber 的数组分支、要么就是这样"）。

    `NaN` 那一族（`"abc"` / `"1_000"` / `"１００"` / `{}`）一律 `None`——**若按隐式转换
    会算出 `{width: NaN, height: NaN}`**，而 NaN 落不进 JSON（见 `_is_unusable_size_operand`）。
    """
    if isinstance(value, bool):
        # 必须在 int/float 之前：Python 里 `isinstance(True, int)` 为真。
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        try:
            return float(value)
        except OverflowError:
            # 装不进 float 的巨整数在 JS 里**就是 `Infinity`**（`node -e "10**400"` 亲测）
            # ——那不是"转不出"，是"转出来是无穷"（接下来的政策闸把它挡掉）。
            return math.inf
    if isinstance(value, str):
        text = trim_text(value)  # ToNumber 先跳 StrWhiteSpace（JS 那一集，含 U+FEFF）
        if text == "":
            return 0.0  # `Number("")` / `Number(" ")` 都是 0
        if DECIMAL_LITERAL_RE.fullmatch(text) is None:
            return None  # NaN（形状表说了算，不是 `float()`——它多吞下划线、全角、NEL）
        return float(text)
    return None  # `null` / `undefined` / 数组 / 对象


def _is_unusable_size_operand(value: float) -> bool:
    """这个操作数**算不出尺寸**：`NaN` / `±Infinity`。

    Why 要把它挑出来：按隐式转换在这一格**不崩**——`!Infinity` 为假、`Infinity <= 0` 为假，
    它一路往下算 `Math.max(100, Math.round(Inf * 0))` = `Math.max(100, NaN)` → **NaN**
    （例如：`(Infinity,100)` → `{width: NaN, height: 100}`）。而那个 NaN 存不进 JSON
    （见 `json_finite.py`），与 `incremental_layout._resolve_source_size` 同一判据：
    **会算出一个存不进去的值——那不是"能跑"，宁可当"没有可用尺寸"**。
    """
    return not math.isfinite(value)


def compute_node_size(width: Any, height: Any) -> dict[str, int] | None:
    """按原始宽高等比缩放进 `[NODE_SIZE_MIN, NODE_SIZE_MAX]`。

    Why 缩放系数取**长边**那个：`Math.min(MAX/w, MAX/h)` 保证两条边**都不超上限**，
    长边正好贴到上限。

    ⚠️ **它会放大、也会把短边夹上去**——两处都不是"保持宽高比"：

    | 输入 | 输出 | 为什么 |
    |---|---|---|
    | 1000×100 | 350×**100** | 缩放后短边是 35，被 `NODE_SIZE_MIN` 夹到 100 |
    | 10×10 | **350×350** | 缩放系数是 35（不受 1 限制），小图被放大到贴上限 |

    也就是说：**极端比例的图会被拉**（短边不许矮过 100），**小图会被放大**。
    这是刻意的行为，保持不放宽。

    Why 宽高不合法时返回 None 而不是一个默认尺寸：调用方拿 None 才知道"这个资产
    没有可用尺寸"，才能落到下一级兜底。给个默认值会把"不知道"伪装成"知道"。

    四道闸对应那一行判断（**一个** `if`）：
    `!w2` / `!h`（转不出数、或是 0） → `w2 <= 0` / `h <= 0` → 才进缩放。
    前两条的"真值判"在这里**不写成 `not width`**：`!NaN` 为真而 Python 的
    `not float("nan")` 为假（NaN 是真值），直接套那个写法会恰好漏掉 NaN 那一格。
    所以先折成数（`None` = 转不出），再判数。
    """
    width_number = _js_size_operand(width)
    height_number = _js_size_operand(height)
    # `None` = 转不出数（NaN）或不是标量——前者若按隐式转换会算出一个存不进去的
    # 尺寸，后者根本到不了算术（见 `_js_size_operand` 的记录边界）。
    if width_number is None or height_number is None:
        return None
    if _is_unusable_size_operand(width_number) or _is_unusable_size_operand(
        height_number
    ):
        return None
    if width_number <= 0 or height_number <= 0:
        return None
    scale = min(NODE_SIZE_MAX / width_number, NODE_SIZE_MAX / height_number)
    return {
        "width": max(NODE_SIZE_MIN, js_round(width_number * scale)),
        "height": max(NODE_SIZE_MIN, js_round(height_number * scale)),
    }


def parse_aspect_ratio(ratio: Any) -> dict[str, float] | None:
    """把 `"16:9"` / `"16x9"` / `"16/9"` 解析成 `{"w":16,"h":9}`。

    三处拒绝：没有值；`""` 或 `"auto"`（**auto 是"不指定"的意思，不是 1:1**）；
    形状不匹配。另外 `0` 开头的比例也拒——除零在下一层。
    """
    if not isinstance(ratio, str) or ratio == "":
        return None
    # Why trim_text：清洗后再 lower()——BOM 开头的 "16:9" 解得出来
    # （占位卡尺寸跟着变），`strip()` 解不出来；NEL 开头的反向。
    trimmed = trim_text(ratio).lower()
    if trimmed == "" or trimmed == "auto":
        return None
    match = _ASPECT_RATIO_PATTERN.match(trimmed)
    if match is None:
        return None
    width = float(match.group(1))
    height = float(match.group(2))
    if width == 0 or height == 0:
        return None
    return {"w": width, "h": height}


def placeholder_node_size(status: Any, aspect_ratio: Any, media_type: Any) -> dict[str, int]:
    """占位卡的尺寸。

    分两档：

    - **不是"出事了"的状态**（且不是那三种之一）：音频固定 `AUDIO_CARD_SIZE`；
      有合法比例就按比例算；图片/视频没有比例就用 `IMAGE_CARD_DEFAULT_SIZE`。
    - **其余一律**走 `PLACEHOLDER_CARD_HEIGHTS[status]`，取不到就按 `generating`
      ——**高度按状态定**（生成中 248、排队中 188、出错 216）。

    Why 出错三态**不吃比例**：它们展示的是"出事了"的外框，不是"将来会长成什么样"。
    按比例算会让一个出错的 16:9 占位卡变成一张扁图，用户看不出它是失败的。

    **`status` 那一格**：`PLACEHOLDER_CARD_HEIGHTS[status] ?? …generating`
    是**对象下标读**，两步——先把 `status` 化成属性键
    （`ToPropertyKey` = `String(status)`），再到**含原型链的**对象上找；取不到才走默认。
    本实现只做**输入校验**：不是字符串就当"取不到"，于是 `[]` / `{}` 这些
    **不可哈希**的值不再当场抛（不判类型会当场崩——对照确认）。

    Why **不**把 `String(status)` 那半也实现：那只会让一个坏形状的 status 静默选中
    表里的某一项——`["pending"]` 键化成 `"pending"`、真的回 **188**（对照确认）。
    把垃圾值洗成"看着合理的版面"比回默认更坏。

    ⚠️ **仍然保留的边界**：原型链上的那几个名字在对象下标读里真的取得到值——`"constructor"`
    是一个**函数**、`"__proto__"` 是 `Object.prototype`，它们会一路进落位计算
    （例如：`{width: 350, height: Object}`）。Python 的 dict 没有原型链，本实现走 248。
    **这是刻意不跟随的一处**：那种值不是尺寸，是对象模型漏出来的东西。
    """
    if status not in PLACEHOLDER_NON_RATIO_STATUSES:
        if media_type == "audio":
            return dict(AUDIO_CARD_SIZE)
        ratio = parse_aspect_ratio(aspect_ratio)
        if ratio is not None:
            media = compute_node_size(ratio["w"], ratio["h"])
            if media is not None:
                return media
        if media_type in ("image", "video"):
            return dict(IMAGE_CARD_DEFAULT_SIZE)
    # `None` 当"取不到"：`dict.get` 对不可哈希的键（list / dict）会当场抛 TypeError，
    # 而那正是应按"取不到"回 248 的两格（见 docstring）。
    status_key = status if isinstance(status, str) else None
    height = PLACEHOLDER_CARD_HEIGHTS.get(
        status_key, PLACEHOLDER_CARD_HEIGHTS["generating"]
    )
    return {"width": PLACEHOLDER_CARD_WIDTH, "height": height}


def default_node_size_for_type(node_type: Any) -> dict[str, int]:
    """按节点类型给默认尺寸。

    注意它与 `default_node_size_for_kind` **不是同一张表**：那个没有 `table` /
    `sticker` 两档，且默认落到 `IMAGE`。两个函数都还在用，服务不同调用点。
    """
    if node_type == "audio":
        return dict(AUDIO_CARD_SIZE)
    if node_type == "text":
        return dict(TEXT_CARD_DEFAULT_SIZE)
    if node_type == "table":
        return dict(TABLE_CARD_DEFAULT_SIZE)
    if node_type == "file":
        return dict(FILE_CARD_DEFAULT_SIZE)
    if node_type == "sticker":
        return dict(STICKER_CARD_SIZE)
    return dict(IMAGE_CARD_DEFAULT_SIZE)


def empty_size_from_ratio(ratio: Any) -> dict[str, int]:
    """**还没开始生成**的卡按比例占多大。（`emptySizeFromRatio`）

    四级兜底：没有值或 `"auto"` → `IMAGE_CARD_DEFAULT_SIZE`；比例解析失败
    → `IMAGE_CARD_DEFAULT_SIZE`；解析成功但 `compute_node_size` 回 `None`
    → `IMAGE_CARD_DEFAULT_SIZE`；否则用算出的尺寸。

    Why 与 `placeholder_node_size` 分开：那个算的是「**正在生成 / 出事了**的卡」
    （高度按**状态**定），这个算的是「**还没开始**的卡」（高度按**比例**定）。
    两者共用 `compute_node_size` 与 `parse_aspect_ratio`，但分支与兜底完全不同，
    合并出来的表一定有一半是错的。

    Why 无比例时回**方图**而不是"不给尺寸"：建卡那一刻要一个确定的外框
    （popover 初始的 1:1 尺寸是照这个
    方图做的，卡片先歪着出现会多出一条只改比例、不改可见形状的撤销记录）。

    ⚠️ **一处实现边界**：这一行对**非字符串的真值**（`5` / `true` / `{}`）
    若直接调 `lower()` 会当场抛 `TypeError`。本实现回默认方图——
    挡的是"一个数字让整次建卡 500"（防御性编程），**不是漏了**。
    经路由到不了这一格（DTO 先挡非字符串），接得上的是直接调服务层的内部写者。
    """
    if not is_truthy(ratio):
        return dict(IMAGE_CARD_DEFAULT_SIZE)
    if isinstance(ratio, str) and ratio.lower() == "auto":
        return dict(IMAGE_CARD_DEFAULT_SIZE)
    parsed = parse_aspect_ratio(ratio)
    if parsed is None:
        return dict(IMAGE_CARD_DEFAULT_SIZE)
    size = compute_node_size(parsed["w"], parsed["h"])
    # `?? IMAGE_CARD_DEFAULT_SIZE`：`None` 才兜底，不是"假值"兜底。
    return size if size is not None else dict(IMAGE_CARD_DEFAULT_SIZE)


def default_node_size_for_kind(kind: Any) -> dict[str, int]:
    """按**媒体种类**给默认尺寸。

    两者的差别就是两个函数都保留的理由，别合并。
    """
    if kind == "audio":
        return dict(AUDIO_CARD_SIZE)
    if kind == "text":
        return dict(TEXT_CARD_DEFAULT_SIZE)
    if kind == "file":
        return dict(FILE_CARD_DEFAULT_SIZE)
    return dict(IMAGE_CARD_DEFAULT_SIZE)


def is_idle_empty_video_node(node: CanvasNode) -> bool:
    """它是不是一张**闲着的空视频卡**（还没开始生成的视频槽）。

    三个条件缺一不可：类型是 video、`isEmpty === true`、**没有 assetId**。
    第四个条件在状态上：`data.status` 不是字符串（还没设状态）**或**不在
    `VIDEO_EMPTY_NON_IDLE_STATUSES` 里。

    Why `!!node.assetId` 是**真值**判断：`assetId: ""` 在 JS 里是假——一个空串
    assetId 不算"已经有资产"，这张卡仍然是空的。
    """
    if node.get("type") != "video":
        return False
    if node.get("isEmpty") is not True:
        return False
    # JS 真值：空串为假。字段类型层保证是字符串或缺失，所以 `not` 与 `!!` 同结果。
    if node.get("assetId"):
        return False
    data = node.get("data")
    status = data.get("status") if isinstance(data, dict) else None
    if not isinstance(status, str):
        return True
    return status not in VIDEO_EMPTY_NON_IDLE_STATUSES


def resolve_node_footprint(
    node: CanvasNode, mode: str, fallback: Mapping[str, int] | None = None
) -> dict[str, int]:
    """一个节点在某个视图模式下占多大。

    四级兜底，**顺序不能换**：

    1. 闲着的空视频卡 → 固定 `VIDEO_EMPTY_CARD_SIZE`
    2. 占位符 → 按状态/比例算
    3. `sizes[mode]` → `size` → 调用方给的 `fallback` → 按类型的默认表
       （注意 `sizes` 是**按模式**的，`size` 是旧字段、只跟随当前模式）
    4. 都没有才落到类型默认表

    前两级**优先于**节点自己记的尺寸：空视频卡与占位符的形状是"这类卡该长什么样"，
    不是"用户摆成了什么样"。
    """
    if is_idle_empty_video_node(node):
        return dict(VIDEO_EMPTY_CARD_SIZE)
    if node.get("type") == "placeholder":
        data = node.get("data")
        data = data if isinstance(data, dict) else {}
        return placeholder_node_size(
            data.get("status"), data.get("aspectRatio"), data.get("mediaType")
        )
    # ⚠️ **形状不对的候选当作"没给"，往下一级落——这是刻意的**。
    # 候选链是 `sizes?.[mode] ?? size ?? fallback ?? …`，
    # 而 `??` **只挡 `null` / `undefined`——坏形状原样传出去**。例如：
    #   `resolve_node_footprint({type:"image", sizes:{grid:5}, size:{width:111,height:222}}, "grid")` → `5`
    #   （`sizes` 缺席时同一判据 → `5`，连类型默认表都不落）
    # `5` 若原样往下走，靠 **`(5).width` → `undefined` → NaN** 被静默消化，
    # 落进落位计算就是一个 **NaN 坐标**（对照核对：同一份画布回 `{x: NaN, y: 0}`）——
    # 一份存不进去的画布。
    #
    # Why 不跟随（与上面 status 那一格同一个判据：**"对象模型漏出来的东西"不跟随**）：
    # 它靠的是两条宽松——① 函数契约说是"返回一个 footprint"却回了个裸数字；
    # ② 基元上的属性访问不报错、安静地给 `undefined`。Python 这边 `5["width"]` 直接抛，
    # 跟随的代价是**本实现崩、NaN 进画布**，比静默消化更不划算。
    # **与 `incremental_layout._resolve_source_size` 是同一条口径**（那处 docstring 早写了
    # 同样的 Why）；本处补上，两处对齐。
    sizes = node.get("sizes")
    per_mode = sizes.get(mode) if isinstance(sizes, dict) else None
    if isinstance(per_mode, Mapping):
        return dict(per_mode)
    size = node.get("size")
    if isinstance(size, Mapping):
        return dict(size)
    # ⚠️ 第三格：`fallback` **也按形状判**，与上面两格同一条判据。坏形状不能再
    # `dict(...)` 硬转：`dict(0)` / `dict("x")` 当场抛 `TypeError`
    # （例如 `resolve_node_footprint(_node(), "freeform", 0)` →
    # `TypeError: 'int' object is not iterable`）。
    #
    # 这一格与上面两格同族（**直接跟随会崩**，不牵涉取舍），所以按同一判据处理；
    # 候选链上的第三个也把"坏形状当没给"，不是"原样传出去"。
    # 对 `fallback = 0` 若原样回 `0`，那个值在下游同样靠
    # `(0).width → undefined → NaN` 静默消化——**同一条理由，同一处置**：
    # 宁可当作"没有可用尺寸"，落到类型默认表。
    #
    # ⚠️ 可达性：本仓库**五个**调用点**一个都不传** `fallback`
    # （`incremental_layout` 三处、`group_ops` 一处、`group_layout` 一处——全是两参调用）。
    # 所以这一格修的是**函数自己的契约**（签名写着 `Mapping | None`），
    # 不是某条现在会走到的路。
    if isinstance(fallback, Mapping):
        return dict(fallback)
    return default_node_size_for_type(node.get("type"))


def reconcile_node_size(
    node_type: Any, current_size: Any, asset_width: Any, asset_height: Any
) -> dict[str, int] | None:
    """把「还停在类型默认尺寸」的 image/video 节点改回资产的内禀尺寸。

    三道闸的顺序与语义：

    1. **只动 image / video**——文件、音频、文本的尺寸不是资产尺寸驱动的。
    2. **`if (currentSize)` 是 JS 真值**：`currentSize` 缺失（null/undefined）时**直接给目标
       尺寸**（节点还没记过尺寸，这是新节点的常态）；有值时，只有它**正好等于类型默认
       尺寸**才可能被改——用户改过的尺寸（≠ 默认）一律不动，这是"绝不覆盖用户意图"
       的守门。**`{}` 在 JS 里是真值**：进分支后 `undefined !== 350` 成立 → 返回 null。
    3. 已经等于目标尺寸 → null（`sweepNodeSizesOnLoad` 靠"非 null 才计数"判 changed）。
    """
    if node_type not in ("image", "video"):
        return None
    target = compute_node_size(asset_width, asset_height)
    if target is None:
        return None
    if is_truthy(current_size):
        fallback = default_node_size_for_type(node_type)
        # Why isinstance 守卫：`[]` 在 JS 里是真值，`[].width` 是 undefined → 与默认
        # 尺寸不等 → null；Python 的 list 没有 .get，直接取会 AttributeError。
        width = current_size.get("width") if isinstance(current_size, Mapping) else None
        height = current_size.get("height") if isinstance(current_size, Mapping) else None
        if width != fallback["width"] or height != fallback["height"]:
            return None
        if width == target["width"] and height == target["height"]:
            return None
    return target


def has_default_sized_media_node(canvas: CanvasFile) -> bool:
    """画布上还有没有「停在 350×350 类型默认」的 image/video 节点。

    判法：取 image 的默认尺寸，遍历节点，只对 type 是 image/video、
    有 assetId、且 `size` 恰好等于该默认尺寸的节点回 true。

    这是 `getCanvas` 缓存命中分支的闸：冷加载算过一次
    `cachedCanvasSweptForSizes` 之后，缓存里的画布上**新出现**默认尺寸节点（比如
    渲染端刚建了一个还没拿到内禀尺寸的节点）时，要在缓存命中路径上补一次尺寸清扫。
    """
    fallback_image = default_node_size_for_type("image")
    for node in canvas["nodes"]:
        if node.get("type") not in ("image", "video"):
            continue
        if not node.get("assetId"):
            continue
        size = node.get("size")
        # `!!size` 是 JS 真值：None 跳过；`{}` / `[]` 是真值——但 `.width` 是
        # undefined ≠ 350，自然判假（Python 侧用 isinstance 守卫同一结果）。
        if not is_truthy(size):
            continue
        width = size.get("width") if isinstance(size, Mapping) else None
        height = size.get("height") if isinstance(size, Mapping) else None
        if width == fallback_image["width"] and height == fallback_image["height"]:
            return True
    return False
