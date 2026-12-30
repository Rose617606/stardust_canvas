"""标签名册（canvas tags）：协议层，负责名册的序列化形状、规范化与校验。

## 定位

名册是一份**带 `revision` 的整体对象**，并非逐条 CRUD：七个**预置颜色标签**（人物 /
场景 / 待定版 / 最终版 / 道具 / 音色 / 服装）始终在册；用户可新增自己的**关键字标签**
（`keyword:<uuid>`）、给关键字标签改名、给颜色标签改名或改色、调整整册顺序。
每次改动整册 `revision + 1`；客户端若拿旧 revision 提交，会得到 409（CAS）。

## 预置色标签**不带 `name` 字段**

`PRESET_COLOR_TAGS` 只含 `{id, kind, color, legacyNameKey}`，
名字由**渲染端**依据 `legacyNameKey` 这条 i18n 键解析。不要为了"服务端方便"补一个
`name` 键（`PRESET_COLOR_FALLBACK_NAMES` 是服务端那一份，只用于判重名）。

## 不实现的兼容分支

**v1 兼容分支不搬**：v1 名册迁移原是三岔分发壳，其中"v1 的两张表（`colors` /
`transparents`）搬成 v2"那一条仅读取早期文件时可达，入口在**工作区外面**的一份
`canvas/tag-registry.json`。**本工作区外面没有该文件，这条迁移路径不存在**，故不实现
——它属于"不可能静默丢数据"中"我们不可能遇到"的一格。只实现
`normalize_v2_registry`（分发壳的另一半）。

**字素宽度用 `unicodedata` 近似**（标准库，不新增依赖）；已知分叉见
`count_canvas_tag_name_units` 的 docstring。

## 命名

模块名带 `registry` 而非 `tags`：`keyword:...` 那种**归属**（哪个资产打了哪个标签）
不在本模块——它落在资产行的 `metadata.tagIds` 上，由 `api/assets/*` 那一族写入。
"""

import copy
import unicodedata
from typing import Any, Mapping, Sequence

# `revision` 的判据是 JS 的**值**语义（`Number.isSafeInteger(3.0)` 为真），不是 Python 的
# 类型语义。见 `value_semantics.is_integer` 的实现与注释。
from .value_semantics import is_integer, trim_text

# ── 常量 ────────────────────────────────────────────────────────────

# 名册的格式代际。**与 `vault.json` 信封的 `version` 是两件事**：那个是文件格式代际，
# 这个是名册自己的代际。存储复用同一个 `version:1` 信封、只加一个可缺省的兄弟键，
# 就是为了不让"加一份名册"变成"旧文件加载失败"。
CANVAS_TAG_REGISTRY_VERSION = 2

# 名字的宽度上限。**数是宽度不是字符数**——一个字 2 宽，所以汉字名最多 6 个字。
CANVAS_TAG_NAME_MAX_LENGTH = 12

# 预置色的七种色值，**这个顺序就是"默认序"**。
CANVAS_TAG_COLOR_PALETTE: tuple[str, ...] = (
    "#0A84FF",
    "#BF5AF2",
    "#FF9F0A",
    "#5E3DF5",
    "#FF5F57",
    "#30D158",
    "#FFD60A",
)

# 色名 → 标签 id。**id 里带连字符的是 `deep-purple`**，不是驼峰。
PRESET_COLOR_TAG_IDS: Mapping[str, str] = {
    "red": "color:red",
    "orange": "color:orange",
    "yellow": "color:yellow",
    "green": "color:green",
    "blue": "color:blue",
    "purple": "color:purple",
    "deepPurple": "color:deep-purple",
}

# 预置色的 i18n 键。**名字的正主在渲染端**，这里只是键。
PRESET_COLOR_NAME_KEYS: Mapping[str, str] = {
    PRESET_COLOR_TAG_IDS["red"]: "canvasTags.preset.red",
    PRESET_COLOR_TAG_IDS["orange"]: "canvasTags.preset.orange",
    PRESET_COLOR_TAG_IDS["yellow"]: "canvasTags.preset.yellow",
    PRESET_COLOR_TAG_IDS["green"]: "canvasTags.preset.green",
    PRESET_COLOR_TAG_IDS["blue"]: "canvasTags.preset.blue",
    PRESET_COLOR_TAG_IDS["purple"]: "canvasTags.preset.purple",
    PRESET_COLOR_TAG_IDS["deepPurple"]: "canvasTags.preset.deepPurple",
}

# 预置色的**服务端**回退名（中英各一）。只喂 `get_canvas_tag_known_names`
# ——判重名时要认得"人物"就是 `color:red`，否则建一个叫"人物"的关键字标签就会重名。
PRESET_COLOR_FALLBACK_NAMES: Mapping[str, tuple[str, ...]] = {
    PRESET_COLOR_TAG_IDS["red"]: ("人物", "Character"),
    PRESET_COLOR_TAG_IDS["orange"]: ("场景", "Scene"),
    PRESET_COLOR_TAG_IDS["yellow"]: ("待定版", "Draft"),
    PRESET_COLOR_TAG_IDS["green"]: ("最终版", "Final"),
    PRESET_COLOR_TAG_IDS["blue"]: ("道具", "Prop"),
    PRESET_COLOR_TAG_IDS["purple"]: ("音色", "Voice"),
    PRESET_COLOR_TAG_IDS["deepPurple"]: ("服装", "Costume"),
}

# 色值 → 预置 id。**这是上面那张表倒过来**，这里保留两份表的形状：
# 正着查"这个 id 该是什么色"，倒着查"这个色属于哪个预置"。
PRESET_COLOR_TAG_ID_BY_COLOR: Mapping[str, str] = {
    "#FF5F57": PRESET_COLOR_TAG_IDS["red"],
    "#FF9F0A": PRESET_COLOR_TAG_IDS["orange"],
    "#FFD60A": PRESET_COLOR_TAG_IDS["yellow"],
    "#30D158": PRESET_COLOR_TAG_IDS["green"],
    "#0A84FF": PRESET_COLOR_TAG_IDS["blue"],
    "#BF5AF2": PRESET_COLOR_TAG_IDS["purple"],
    "#5E3DF5": PRESET_COLOR_TAG_IDS["deepPurple"],
}

# 两种顺序模式。`"default"` = 按调色板自动排；`"custom"` = 用户排过。
ORDER_MODE_DEFAULT = "default"
ORDER_MODE_CUSTOM = "custom"

# 关键字标签的 id 前缀（前缀 + 随机 UUID）。
KEYWORD_TAG_ID_PREFIX = "keyword:"

# `Number.MAX_SAFE_INTEGER` 的值。`revision` 过线就不认。
MAX_SAFE_INTEGER = 2**53 - 1

# ── 错误 ────────────────────────────────────────────────────────────
#
# 本边界的约定是"错误体必带码"，所以这些异常各自带一个 `code` 键。
# HTTP 映射见 `server/app.py:map_error_to_http` 与四条路由自己的分支。


class CanvasTagError(Exception):
    """标签名册一元错误的基类。"""


class CanvasTagRegistryNotInitializedError(CanvasTagError):
    """名册那一行**不在**（存储里还没有名册）。

    → 500。**不可**"静默交一份空名册"：空名册会让调用方误以为工作区里真的没有标签。

    ⚠️ **本模块的四条路由到不了这一格**：四条都先经过 `get_registry()`（它会种子化并落盘）。
    能到这一格的是那些**直接读存储**的路（删标签、写资产标签），它们不先种子化。
    """


class CanvasTagRegistryCorruptedError(CanvasTagError):
    """名册在库里，但**无法读成名册**。

    → 500。与上一条**两句不同**：那条表示"尚未建过"，本条表示"建过但坏了"，
    修法迥异（前者重来一次，后者得去修文件）。

    触发面（逐项判据）：不是对象 / `version` 不是 2 / `tags` 不是数组 /
    `revision` 不是安全非负整数 / 源里 id 重复 / 源里有条目**经规范化会被丢掉**。
    最后一格正是"坏了也不静默丢"的落点。
    """


class CanvasTagRequestRejectedError(CanvasTagError):
    """请求**形状没问题、内容被拒**。→ 400，每个 `code` 对应一句固定的拒绝文案。

    本边界的约定是"错误体必带码"，因此 `code` 与 `message` **一一对应**——客户端无论按
    哪个分支处理都行，不会出现"两种不同拒绝共用一个码"。
    """

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


class CanvasTagNotFoundError(CanvasTagError):
    """改一个不存在的标签。

    → 404。`id` 是路径参数——客户端应改它，而不是重试。
    """

    def __init__(self, tag_id: str) -> None:
        self.tag_id = tag_id
        super().__init__(f"画布标签不存在：{tag_id}")


class CanvasTagRevisionConflictError(CanvasTagError):
    """CAS 对不上。

    → 409，**结构化的三个字段** `{code, message, revision}`，其中 `revision` 是
    **服务端此刻的版本**（供客户端重试）。与 `ungroup` 那条 400 同理：**不可走通用
    错误映射**，否则 `revision` 会丢——那条路只能携带一个 message。
    """

    def __init__(self, revision: int) -> None:
        self.revision = revision
        self.code = CANVAS_TAG_REVISION_CONFLICT_CODE
        # 消息内容固定：客户端可能按它做提示。
        self.message = "画布标签名册已变化，请刷新后重试"
        super().__init__(self.message)


class CanvasTagDuplicateNameError(CanvasTagError):
    """重名。

    → 409，**结构化的三个字段** `{code, message, tagId}`——`tagId` 是**撞上的那个**标签，
    客户端据此定位（"你说的名字已经挂在 X 上了"）。
    """

    def __init__(self, tag_id: str) -> None:
        self.tag_id = tag_id
        self.code = CANVAS_TAG_DUPLICATE_NAME_CODE
        self.message = "同名画布标签已存在"
        super().__init__(self.message)


# 两个冲突码。
CANVAS_TAG_REVISION_CONFLICT_CODE = "CANVAS_TAG_REVISION_CONFLICT"
CANVAS_TAG_DUPLICATE_NAME_CODE = "CANVAS_TAG_DUPLICATE_NAME"

# 请求被拒的码：每个 `code` 与一句固定的拒绝文案一一对应。
CANVAS_TAG_NAME_REQUIRED_CODE = "CANVAS_TAG_NAME_REQUIRED"
CANVAS_TAG_NAME_TOO_LONG_CODE = "CANVAS_TAG_NAME_TOO_LONG"
CANVAS_TAG_FIELDS_REQUIRED_CODE = "CANVAS_TAG_FIELDS_REQUIRED"
CANVAS_TAG_COLOR_NOT_APPLICABLE_CODE = "CANVAS_TAG_COLOR_NOT_APPLICABLE"
CANVAS_TAG_COLOR_UNSUPPORTED_CODE = "CANVAS_TAG_COLOR_UNSUPPORTED"
CANVAS_TAG_KIND_UNSUPPORTED_CODE = "CANVAS_TAG_KIND_UNSUPPORTED"
CANVAS_TAG_ORDER_INCOMPLETE_CODE = "CANVAS_TAG_ORDER_INCOMPLETE"
CANVAS_TAG_COLOR_NOT_DELETABLE_CODE = "CANVAS_TAG_COLOR_NOT_DELETABLE"

# 拒绝文案。内容固定（客户端可能按文案或码分支）。
CANVAS_TAG_NAME_REQUIRED_MESSAGE = "Canvas tag name is required"
CANVAS_TAG_NAME_TOO_LONG_MESSAGE = (
    "画布标签名最多包含 12 个字符"
)
CANVAS_TAG_ONLY_KEYWORD_MESSAGE = "只能创建关键字标签"
CANVAS_TAG_FIELDS_REQUIRED_MESSAGE = "At least one canvas tag field is required"
CANVAS_TAG_COLOR_NOT_APPLICABLE_MESSAGE = "关键字标签没有画布颜色"
CANVAS_TAG_COLOR_UNSUPPORTED_MESSAGE = "Unsupported canvas tag color"
CANVAS_TAG_ORDER_INCOMPLETE_MESSAGE = (
    "标签顺序必须恰好包含每个当前标签一次"
)
# 颜色标签删不掉。
CANVAS_TAG_COLOR_NOT_DELETABLE_MESSAGE = (
    "Canvas color labels are fixed and cannot be deleted"
)

# 两句类型校验文案（字段不是字符串时）。边界层解析请求时直接用
# （`server/app.py` 的三个 `_extract_*_tag_request`）——文案固定，
# 客户端按这句话分支的那条路不受影响。
CANVAS_TAG_NAME_MUST_BE_STRING_MESSAGE = "Canvas tag name must be a string"
CANVAS_TAG_COLOR_MUST_BE_STRING_MESSAGE = "Canvas tag color must be a string"

# `kind:"keyword"` 是**唯一**能建的 kind。
ONLY_CREATABLE_TAG_KIND = "keyword"

# ── 名字宽度 ────────────────────────────────────────────────────────

# 宽判据里**必须算宽的两个码位**（`\u{20E3}`、`\u{FE0F}`）。
# 它们不是"宽字符"（EAW 分别是 N / A），但**带它们的字素**要算宽——这就是
# `❤️`（心 + 变体选择符）与 `1️⃣`（数字 + 键帽）算 2 的原因。
_EXPLICIT_WIDE_CODEPOINTS = frozenset({0x20E3, 0xFE0F})

# **额外显式列出的三段区间**。它们几乎都被 EAW 覆盖，单独列出是因为
# U+303F 的 EAW 不是 W/F，只靠 EAW 会漏。
_EXPLICIT_WIDE_RANGES = ((0x3000, 0x303F), (0xFF01, 0xFF60), (0xFFE0, 0xFFE6))

# 宽/全角的 EAW 类。**这是对 `\p{Script=Han|Hiragana|Katakana|Hangul}` 的近似**：
# `unicodedata` 没有 script 属性，EAW 是最接近的判据。已知代价见
# `count_canvas_tag_name_units` 的 docstring。
_WIDE_EAST_ASIAN_WIDTH = frozenset({"W", "F"})


def _is_wide_codepoint(character: str) -> bool:
    r"""一个**码位**是不是宽的。

    判据落在**码位**而非字素——这是整个近似的地基；已知分叉见
    `count_canvas_tag_name_units`。

    四条判据：

    1. 显式列出的两个码位（键帽、变体选择符）；
    2. 显式列出的三段区间；
    3. `EAW ∈ {W, F}`——汉字 / 假名 / 谚文 / 全角标点的主力判据（近似 `\p{Script=*}`）；
    4. `category == "So"`——近似 `\p{Extended_Pictographic}` 与 `\p{Regional_Indicator}`。
       这一条**偏宽**：U+00A7（分节号）这类既非图形、也不在 Unicode 图形清单里的
       `So` 符号会被判宽（2），而按字素＋正则的口径只算 1。
    """
    codepoint = ord(character)
    if codepoint in _EXPLICIT_WIDE_CODEPOINTS:
        return True
    for low, high in _EXPLICIT_WIDE_RANGES:
        if low <= codepoint <= high:
            return True
    if unicodedata.east_asian_width(character) in _WIDE_EAST_ASIAN_WIDTH:
        return True
    return unicodedata.category(character) == "So"


def count_canvas_tag_name_units(name: str) -> int:
    r"""名字的**宽度**：逐码位累计，宽码位算 2、半角算 1。

    **这不是长度。** 一个汉字、一个 emoji、一个全角标点均算 **2**，半角算 1——
    因此上限 12 的真实含义是"最多 6 个汉字"。**不要用 `len()` 顶替**：`len("人物人物人物人")`
    是 7、看似未超，实际宽度 14，会被放进来。

    ## 已知会分叉的输入（每一类都有钉死它的用例）

    按字素切分的口径先切**字素**，再把整个字素送入宽判据——**只要字素里有一个码位
    是宽的，整个字素就算 2**。Python 标准库没有分词器（UAX #29），这里**逐码位**数。
    于是有三类分叉：

    | 类 | 输入 | 字素口径 | 本实现 | 方向 |
    |---|---|---|---|---|
    | 组合字符 | `e` + U+0301 | 1（一个"é"字素） | 2 | 本实现**更严** |
    | 区域指示符 | 🇯🇵 = U+1F1EF U+1F1F5 | 2（一个旗字素） | 4 | 本实现**更严** |
    | ZWJ 序列 | 👨‍👩‍👧 = 三个图形 + 两个 U+200D | 2（一个"一家人"字素） | 8 | 本实现**更严** |

    这三类**都是本实现更严**：会拒绝字素口径放行的名字，**不会**放行字素口径拒绝的名字。
    反方向另有两处漏网（EAW 判据自身两端）：半角片假名（`EAW=H`，但
    `\p{Script=Katakana}`）算 1、字素口径算 2；注音符号（`EAW=W`，`Script=Bopomofo`）
    算 2、字素口径算 1。**两端都不改判据**——拿手写近似表去顶 UAX #29，
    失败方向只会更难看。

    真要按字素口径对齐，替换点是**这一个函数**（以及下游的 `validate_canvas_tag_name`），
    其余地方的宽度口径不动。
    """
    return sum(2 if _is_wide_codepoint(character) else 1 for character in name)


def validate_canvas_tag_name(name: str) -> str | None:
    """名字是否合格。

    返回三格之一：`None`（合格）/ `"required"`（trim 之后为空）/ `"too-long"`。
    **先 trim 再计数**——两侧空白不占额度，也不构成"有名字"。
    """
    # `trim_text` 与 JS 的 `trim()` 同语义：BOM-only 名字判 `required`（400）；
    # 用 `strip()` 会判合格 → 建出名字是 BOM 的标签。
    trimmed = trim_text(name)
    if not trimmed:
        return "required"
    if count_canvas_tag_name_units(trimmed) > CANVAS_TAG_NAME_MAX_LENGTH:
        return "too-long"
    return None


# ── 形状判据 ────────────────────────────────────────────────────────


def is_canvas_tag_color(color: Any) -> bool:
    """色值必须精确命中调色板中的**那七个之一**。"""
    return isinstance(color, str) and color in CANVAS_TAG_COLOR_PALETTE


def is_preset_canvas_color_tag_id(tag_id: Any) -> bool:
    """这个 id 是否属于七个预置色。

    **`kind` 由 id 推出**，不读取存储：预置 id → `"color"`，
    其余一律 `"keyword"`。
    """
    return isinstance(tag_id, str) and tag_id in PRESET_COLOR_TAG_IDS.values()


def is_canvas_color_tag(tag: Mapping[str, Any]) -> bool:
    """`kind` 为 `"color"` **且** `color` 是字符串。

    该判据比 `is_preset_canvas_color_tag_id` 宽：只验形状，不验色值是否在调色板里。
    两处都需要：判断"是否颜色标签"看形状，判断"是否预置色"看 id。
    """
    return tag.get("kind") == "color" and isinstance(tag.get("color"), str)


def _is_safe_non_negative_integer(value: Any) -> bool:
    """`Number.isSafeInteger(v)` 为真且 `v >= 0`——**判据是值，不是类型**。

    JS 值语义里 `3.0` 与 `3` 是同一个数：一份 `"revision": 3.0` 的 `vault.json`
    读出的 `revision` 为 3。若改用 Python 的类型判据（`isinstance(value, int)`）判它"不是安全
    整数"，`parse_persisted_registry` 就会把一个完全合法的值报成**坏了 → 500
    "is corrupted"**——这个诊断是**假的**。因此判据按值走，实现见 `value_semantics.is_integer`。

    （`bool` 无需单独排除：`is_integer` 已排除，`Number.isSafeInteger(true)` 为假。）
    """
    return is_integer(value) and 0 <= value <= MAX_SAFE_INTEGER


# ── 预置色与种子 ────────────────────────────────────────────────────


def preset_color_tags() -> list[dict[str, Any]]:
    """七个预置色标签，**按调色板顺序**，每次返回新副本。

    Why 返回副本：这一份会摊进名册并写盘。若共享同一常量，一个调用方改了
    其中一条，**整个进程**的下一份种子都会跟着变。
    """
    return [
        {
            "id": PRESET_COLOR_TAG_ID_BY_COLOR[color],
            "kind": "color",
            "color": color,
            "legacyNameKey": PRESET_COLOR_NAME_KEYS[PRESET_COLOR_TAG_ID_BY_COLOR[color]],
        }
        for color in CANVAS_TAG_COLOR_PALETTE
    ]


def seed_tag_registry() -> dict[str, Any]:
    """空工作区使用的种子名册：版本 2、`revision` 为 0、默认色序、七个预置色。"""
    return {
        "version": CANVAS_TAG_REGISTRY_VERSION,
        "revision": 0,
        "orderMode": ORDER_MODE_DEFAULT,
        "tags": preset_color_tags(),
    }


# ── 排序 ────────────────────────────────────────────────────────────


def order_canvas_tags_by_default_color(
    tags: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """默认序：按调色板下标排序，**认不出颜色的排最后**，同档保持原相对次序。

    ```python
    priority = {color: index for index, color in enumerate(CANVAS_TAG_COLOR_PALETTE)}
    sorted(tags, key=lambda tag: priority.get(tag.get("color"), MAX_SAFE_INTEGER))
    ```

    两个细节：

    - 查不到颜色（`None` 或不在调色板中）的按最大值排——**关键字标签没有 `color`**，
      因此落进"认不出"那一档；
    - Python 的 `sorted` 本身稳定，同色标签的相对次序不会漂——该性质是承重的
      （重排结果必须可复现）。
    """
    priority = {color: index for index, color in enumerate(CANVAS_TAG_COLOR_PALETTE)}
    # Why 不回原对象而是浅拷：调用方（规范化）随后会把结果摊进名册写盘，
    # 一条共享引用会让"改名册"隔着库改到调用方手上的那份预置表。
    return sorted(
        (dict(tag) for tag in tags),
        key=lambda tag: priority.get(tag.get("color"), MAX_SAFE_INTEGER),
    )


# ── 规范化 ──────────────────────────────────────────────────────────


def normalize_v2_registry(raw: Any) -> dict[str, Any] | None:
    """把一份 v2 名册**逐条洗净**。

    仅两格回 `None`：`version` 不是 2、`tags` 不是数组——这两格属于"这不是 v2 名册"，
    与"名册坏了"是两件事（后者判定在 `parse_persisted_registry`）。

    逐条判据（按此顺序）：

    | 判据 | 丢掉什么 |
    |---|---|
    | 不是对象 | 数组 / 字符串 / `null` / 数字 |
    | `id` 不是字符串（或 trim 后为空） | 缺 id 的条目 |
    | `id` 见过 | **后面的重复项**（第一条留） |
    | 预置 id 但 `color` 不在调色板里 | 色值被改坏的颜色标签 |
    | 没 `name` 也没 `legacyNameKey` | 无名条目 |

    `kind` **由 id 推出**（预置 id → `"color"`，其余 → `"keyword"`），不读存储中的字段
    ——存储里的 `kind` 是派生值，手改它不该把关键字标签变成颜色标签。

    最后一步是**补齐缺失的预置色**（`missingPresetTags`）：手工删掉一个 `color:*`
    之后名册会永远缺一格，这一步把它补回来。补回位置分两种顺序模式：

    - `"default"` → 全册按 `order_canvas_tags_by_default_color` 重排；
    - `"custom"` → **颜色在前、补回的居中、关键字在后**。
      这是用户排过的序，不能被默认色序冲掉。
    """
    if not isinstance(raw, dict):
        return None
    if raw.get("version") != CANVAS_TAG_REGISTRY_VERSION:
        return None
    candidates = raw.get("tags")
    if not isinstance(candidates, list):
        return None

    tags: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        raw_id = candidate.get("id")
        # `trim_text` 与 JS 的 `trim()` 同语义——BOM-only id / name 会被丢弃，
        # `strip()` 会保留它们。
        tag_id = trim_text(raw_id) if isinstance(raw_id, str) else ""
        raw_name = candidate.get("name")
        name = trim_text(raw_name) if isinstance(raw_name, str) else ""
        raw_legacy = candidate.get("legacyNameKey")
        legacy_name_key = raw_legacy if isinstance(raw_legacy, str) else None
        raw_color = candidate.get("color")
        color = raw_color if is_canvas_tag_color(raw_color) else None
        kind = "color" if is_preset_canvas_color_tag_id(tag_id) else "keyword"
        if not tag_id or tag_id in seen_ids or (kind == "color" and not color):
            continue
        if not name and not legacy_name_key:
            continue
        seen_ids.add(tag_id)
        # 键序与出网形状都固定这五个（`JSON.stringify` 会丢掉 undefined 的键，
        # Python 不会——所以这里靠"不放进去"而不是"放个 None"）。
        tag: dict[str, Any] = {"id": tag_id, "kind": kind}
        if kind == "color" and color:
            tag["color"] = color
        if name:
            tag["name"] = name
        if legacy_name_key is not None:
            tag["legacyNameKey"] = legacy_name_key
        tags.append(tag)

    revision = raw.get("revision")
    # 收成 `int` 是按 JS 的序列化语义：JS 里 `3.0` 与 `3` 是同一个值，
    # `JSON.stringify` 写出来就是 `3`。留一个 `3.0` 会让画布旁边的这份文件
    # 多两个字节，而它是按字节比对的。
    normalized_revision = int(revision) if _is_safe_non_negative_integer(revision) else 0
    order_mode = (
        ORDER_MODE_CUSTOM if raw.get("orderMode") == ORDER_MODE_CUSTOM else ORDER_MODE_DEFAULT
    )
    existing_ids = {tag["id"] for tag in tags}
    missing_preset_tags = [
        tag for tag in preset_color_tags() if tag["id"] not in existing_ids
    ]
    if order_mode == ORDER_MODE_CUSTOM:
        complete_tags = [
            *[tag for tag in tags if tag["kind"] == "color"],
            *missing_preset_tags,
            *[tag for tag in tags if tag["kind"] == "keyword"],
        ]
    else:
        complete_tags = order_canvas_tags_by_default_color([*tags, *missing_preset_tags])

    return {
        "version": CANVAS_TAG_REGISTRY_VERSION,
        "revision": normalized_revision,
        "orderMode": order_mode,
        "tags": complete_tags,
    }


def parse_persisted_registry(raw: Any) -> dict[str, Any]:
    """读回一条名册：**坏了一律抛**，绝不退化成空名册。

    五道闸（按顺序）：

    1. 是对象；
    2. `version` 为 2 **且** `tags` 是数组；
    3. `revision` 是安全非负整数（`Number.isSafeInteger`，**并非** `>= 0` 就够——
       一个 `1.5` 会让 CAS 的比较退化成浮点相等）；
    4. 规范化之后，**源里每一条都得存活**：是对象、`id` 是字符串且 trim 后非空、
       源内不重复、且 id 在规范化结果里；
    5. 全部通过 → 回规范化后的那一份。

    第 4 条是这一格的全部价值：**"源里有一条被规范化丢掉"就是坏了**，
    而不是"名册本来就这么小"。没有它，一份被手改坏的名册会读成悄悄缩小的名册，
    而**下一次写入会把丢掉的那条永久抹掉**。

    ⚠️ 第 4 条**只查源、不查补回来的**：预置色被删掉属于"补齐"，不算"坏了"
    （规范化结果按 id 集合比对的语义正指向这个方向）。
    """
    try:
        if not isinstance(raw, dict):
            raise ValueError("registry is not a JSON object")
        if raw.get("version") != CANVAS_TAG_REGISTRY_VERSION:
            raise ValueError("unsupported registry version")
        candidates = raw.get("tags")
        if not isinstance(candidates, list):
            raise ValueError("registry tags is not an array")
        if not _is_safe_non_negative_integer(raw.get("revision")):
            raise ValueError("registry revision is not a safe non-negative integer")

        normalized = normalize_v2_registry(raw)
        if normalized is None:
            raise ValueError("registry did not normalize")
        normalized_ids = {tag["id"] for tag in normalized["tags"]}
        source_ids: set[str] = set()
        for candidate in candidates:
            if not isinstance(candidate, dict):
                raise ValueError("registry tag is not an object")
            raw_id = candidate.get("id")
            # 判据：id 不是字符串、trim 后为空、或源内重复——BOM-only id 在这里
            # 判**坏名册**（500）。
            if not isinstance(raw_id, str) or not trim_text(raw_id):
                raise ValueError("registry tag has no usable id")
            tag_id = trim_text(raw_id)
            if tag_id in source_ids:
                raise ValueError(f"registry tag id is duplicated: {tag_id}")
            source_ids.add(tag_id)
            if tag_id not in normalized_ids:
                raise ValueError(f"registry tag was dropped by normalization: {tag_id}")
        return normalized
    except Exception as error:  # noqa: BLE001 — 坏了只有一种出口
        raise CanvasTagRegistryCorruptedError(
            f"画布标签名册已损坏：{error}"
        ) from error


# ── 名字与顺序的判据 ────────────────────────────────────────────────


def get_canvas_tag_known_names(tag: Mapping[str, Any]) -> list[str]:
    """这条标签**算叫什么**。

    ```python
    if trim_text(tag.name): return [trim_text(tag.name)]
    return list(PRESET_COLOR_FALLBACK_NAMES.get(tag.id, []))
    ```

    名字缺失、空串或纯空白都回退到预置色兜底名；"既无名字、也非预置色"回空表，
    而不是崩。
    """
    raw_name = tag.get("name")
    # 判空与取值两次都用 `trim_text`：BOM-only 名回退预置色兜底名。
    if isinstance(raw_name, str) and trim_text(raw_name):
        return [trim_text(raw_name)]
    fallback = PRESET_COLOR_FALLBACK_NAMES.get(tag.get("id"))
    return list(fallback) if fallback else []


def is_valid_canvas_tag_order(
    ordered_ids: Any, registry: Mapping[str, Any]
) -> bool:
    """排序入参必须是**当前全部标签的一个排列**。

    四道闸：长度相等、入参内无重复、与名册集合大小相等、每项都在名册里。

    Why 如此严：`reorder` 写下去的 `tags` 是**按入参顺序整册重排**的——一个不认识的
    id 会往名册里塞一个空值，一个漏掉的 id 会让那条标签**从名册里消失**。
    """
    if not isinstance(ordered_ids, list):
        return False
    if any(not isinstance(tag_id, str) for tag_id in ordered_ids):
        return False
    tags = registry.get("tags")
    if not isinstance(tags, list):
        return False
    if len(ordered_ids) != len(tags):
        return False
    expected_ids = {tag.get("id") for tag in tags}
    actual_ids = set(ordered_ids)
    if len(actual_ids) != len(ordered_ids) or len(actual_ids) != len(expected_ids):
        return False
    return all(tag_id in expected_ids for tag_id in ordered_ids)


def copy_registry(registry: Mapping[str, Any]) -> dict[str, Any]:
    """名册的深拷贝。

    Why 单设此函数：名册是**写进去又读出来**的东西，若交出一份引用，
    调用方一改就会隔着库改到缓存里那一份（与 `vault._copy_row` 同理）。
    """
    return copy.deepcopy(dict(registry))


def preset_color_tag_ids() -> list[str]:
    """七个预置 id，按调色板顺序。（供测试与 `is_valid_canvas_tag_order` 的调用方使用）"""
    return [tag["id"] for tag in preset_color_tags()]


def tag_ids(registry: Mapping[str, Any]) -> list[str]:
    """名册中的全部 id，按当前顺序。"""
    return [tag["id"] for tag in registry.get("tags", [])]


__all__ = [
    "CANVAS_TAG_COLOR_PALETTE",
    "CANVAS_TAG_DUPLICATE_NAME_CODE",
    "CANVAS_TAG_COLOR_MUST_BE_STRING_MESSAGE",
    "CANVAS_TAG_COLOR_NOT_APPLICABLE_CODE",
    "CANVAS_TAG_COLOR_NOT_APPLICABLE_MESSAGE",
    "CANVAS_TAG_COLOR_NOT_DELETABLE_CODE",
    "CANVAS_TAG_COLOR_NOT_DELETABLE_MESSAGE",
    "CANVAS_TAG_COLOR_UNSUPPORTED_CODE",
    "CANVAS_TAG_COLOR_UNSUPPORTED_MESSAGE",
    "CANVAS_TAG_FIELDS_REQUIRED_CODE",
    "CANVAS_TAG_FIELDS_REQUIRED_MESSAGE",
    "CANVAS_TAG_KIND_UNSUPPORTED_CODE",
    "CANVAS_TAG_NAME_MAX_LENGTH",
    "CANVAS_TAG_NAME_MUST_BE_STRING_MESSAGE",
    "CANVAS_TAG_NAME_REQUIRED_CODE",
    "CANVAS_TAG_NAME_REQUIRED_MESSAGE",
    "CANVAS_TAG_NAME_TOO_LONG_CODE",
    "CANVAS_TAG_NAME_TOO_LONG_MESSAGE",
    "CANVAS_TAG_ONLY_KEYWORD_MESSAGE",
    "CANVAS_TAG_ORDER_INCOMPLETE_CODE",
    "CANVAS_TAG_ORDER_INCOMPLETE_MESSAGE",
    "CANVAS_TAG_REGISTRY_VERSION",
    "CANVAS_TAG_REVISION_CONFLICT_CODE",
    "CanvasTagDuplicateNameError",
    "CanvasTagError",
    "CanvasTagNotFoundError",
    "CanvasTagRegistryCorruptedError",
    "CanvasTagRegistryNotInitializedError",
    "CanvasTagRequestRejectedError",
    "CanvasTagRevisionConflictError",
    "KEYWORD_TAG_ID_PREFIX",
    "MAX_SAFE_INTEGER",
    "ONLY_CREATABLE_TAG_KIND",
    "ORDER_MODE_CUSTOM",
    "ORDER_MODE_DEFAULT",
    "PRESET_COLOR_FALLBACK_NAMES",
    "PRESET_COLOR_NAME_KEYS",
    "PRESET_COLOR_TAG_ID_BY_COLOR",
    "PRESET_COLOR_TAG_IDS",
    "copy_registry",
    "count_canvas_tag_name_units",
    "get_canvas_tag_known_names",
    "is_canvas_color_tag",
    "is_canvas_tag_color",
    "is_preset_canvas_color_tag_id",
    "is_valid_canvas_tag_order",
    "normalize_v2_registry",
    "order_canvas_tags_by_default_color",
    "parse_persisted_registry",
    "preset_color_tag_ids",
    "preset_color_tags",
    "seed_tag_registry",
    "tag_ids",
    "validate_canvas_tag_name",
]
