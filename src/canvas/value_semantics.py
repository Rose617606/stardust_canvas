"""画布值语义：判真、判整、文本两端空白归一、属性读取与集合成员判据。

Why: 画布写盘前的裁剪、分组布局、隐藏集清理等处共用同一组值判据。这些判据按
画布前端运行时的行为取值，与 Python 内建判断存在三处系统性差异——空容器判真、
整数按值判、文本两端空白集不同（见各函数 Why）。抽成叶模块（只依赖标准库）供
调用方共享，避免同一语义在多处各抄一份。

测试：`tests/canvas/test_value_semantics.py`（逐格行为）与
`tests/canvas/test_value_semantics_contract.py`（差分语料逐条比对）。
"""

import re
from typing import Any


def is_truthy(value: Any) -> bool:
    """画布值的真假判定（与画布前端运行时一致）。

    Why 不能直接用 Python 的 `bool()`：两者有两处**系统性**差异，而且都在 JSON 的
    常见取值上——

    | 值 | 前端 | Python |
    |---|---|---|
    | `[]` | **真** | 假 |
    | `{}` | **真** | 假 |

    前端 `if (!node.data) return node;` 用的正是这套真值。照 Python 写成
    `if not node.get("data")` 会把 `data: []` 与 `data: {}` 当成"没有 data"而**跳过裁剪**，
    可这两种值都应当走完裁剪并把整个键删掉（空对象/空数组里没有任何自有键）。
    判反的后果是这两种节点永远落盘带着 `"data": []` / `"data": {}`。

    （`NaN` 在前端也是假，但 JSON 没有 NaN，不处理。）
    """
    if value is None or value is False:
        return False
    if isinstance(value, str):
        return value != ""
    if isinstance(value, (int, float)):
        return value != 0
    return True


def is_integer(value: Any) -> bool:
    """整数判定——**问的是值，不是类型**。（见下面那段 Why）

    > ⚠️ **这一条是同族里最难看见的一条**：
    >
    > 前端的数字只有一种类型，`0.0` 与 `0` 是**同一个值**，所以 `0.0` 算整数；
    > Python 分 `int` / `float`，`isinstance(0.0, int)` 为**假**。
    > **两个表达式长得几乎一样，问的却是两件事**——类型对类型的那一族直接对应
    > 即可；这一族是**值对类型**，直接对应就错。
    >
    > 具体后果：泳道号是 `(min + max) / 2` 算出来的，某个节点的泳道号是 `(0+0)/2`。
    > 照 `isinstance(..., int)` 写会把它当"小数泳道"跳过，泳道高度少算一格，
    > 一整列坐标与内容高度都偏小。**读源码时看不出来**——那一行看着就是在问"是不是整数"。
    >
    > 同族的还有安全整数（= 本函数 + 绝对值上界）与有限数判定（见
    > `group_layout.py` 的浮点解析）。
    >
    > Why 住在这里：判真与它是一家人（画布的值语义），而判真函数已
    > 被多处借用了——再开一个模块只是为了让这几行有个更体面的地址。
    """
    if isinstance(value, bool):
        # 布尔不是数字：`true` / `false` 一律不算整数。
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, float) and value.is_integer()


# 文本两端归一时去掉的 **25 个码位**。
#
# Why 是扫出来的、不是背出来的：这张表按 BMP 全范围（U+0000-U+FFFF）**逐码位实跑**
# 得到（单字符输入归一后为空串即收录）。手写这张表等于拿手算的期望值当事实，
# 而空白字符集正是背不全的那类规范。
_TRIM_CHARACTERS = (
    "\u0009\u000a\u000b\u000c\u000d   "
    "         "
    "      　﻿"
)


def trim_text(value: str) -> str:
    """文本两端空白归一——**两边去的不是同一批字符，而且与 `str.strip()` 双向不同**。

    Why 不能直接用 `str.strip()`：实跑扫全 BMP 得到的差集是

    | 方向 | 码位 |
    |---|---|
    | **Python 多去** | `U+001C`-`U+001F`（文件/组/记录/单元分隔符）、`U+0085`（NEL） |
    | **本函数多去** | `U+FEFF`（ZWNBSP，即 BOM） |

    **两个方向的后果都是静默的**：

    - `label = "\\ufeff"`：归一后成空 → 视为"没标签"；
      照 `str.strip()` 走则写成一个**真的标签**。
    - `label = "\\u0085"`：它是个真标签；照 `str.strip()` 走则被当成"没标签"丢掉。

    与 `is_integer` 同族，也是**看着对、跑起来差一格**的那种：
    `strip()` 这个名字读起来就是"去掉空白"，没人会在那一行停下来。

    ⚠️ 本仓库另有几处 `.strip()` **不是**本函数的语义（解析自家格式、
    切 HTTP 头等），**不要无差别替换**——先确认该处去空白的目的再决定。

    ⚠️ **只去两端，中间的一律不动**（归一的定义只覆盖首尾）。实现必须用
    `str.strip(字符集)`——`str.translate` 的删除表是**全串删除**，`trim_text("hello world")`
    会变成 `"helloworld"`：搜索的 needle、文件路径、标签名、文件名全被静默改字。
    这一格出过一次，钉子见 `tests/canvas/test_value_semantics.py::test_只管两端_中间的空白原样留下`。
    """
    return value.strip(_TRIM_CHARACTERS)


# ── 对象判定与属性读取（属性访问那一族）────────────────────────────────────
#
# Why 单开一段：前端把**字面量对象与数组同归为"对象"**，而 Python 的
# `isinstance(x, dict)` 只认字典——**看着是在问同一件事**，这正是它们最危险的地方。
# 守卫按前者的口径写时，JSON 值域里"是对象"的有 dict 与 list 两类；判据窄一格，
# 数组就整个绕过了分支。
# 属性读取同族：前端对字符串/数字/布尔取属性是合法的（取到缺失值），
# Python 的 `"x".get(...)` 直接崩。


def _is_object(value: Any) -> bool:
    """对象判定——**数组也算**。

    每一处与"空值直接跳过"配对使用（`if (!node || 不是对象) 跳过` 类守卫），而
    `null` / `0` / `""` / `false` 都不是 dict 或 list，所以这一个判据覆盖了那些
    配对的写法（实核过 `null`、`0`、`false`、`""`、`true`、`5` 六个值）。
    """
    return isinstance(value, (dict, list))


def member(value: Any, key: str, *, absent: Any = None) -> Any:
    """读取属性 `value.key`——**前端的属性访问语义**，不是 `dict.get`。

    Why 不能写成 `node.get(key)`：前端对字符串 / 数字 / 布尔取属性是**合法**的，
    取到缺失值；Python 的 `"x".get(...)` 是 AttributeError。前端正是靠
    "读不到 → `!node.data` 为真 → 整条跳过"容忍了 `nodes: ["x"]` 这种畸形画布
    （跑过：原样返回、不抛），照 `node.get` 写会在这一步崩，把一次本可完成的
    保存打断。

    `absent` 是"读不到"要回什么：默认 `None` 对应前端的缺失值（两者在真假
    判定与 `!= null` 上同义）。要**区分**缺失值与 `null` 的地方显式传哨兵
    ——目前只有一处：`visible.add(node.id)`（见 `same_value_zero_key`）。

    `null.data` 是唯一真会抛的格子，所以 `None` 在这里抛：**不能**把"值缺失"与
    "在 `null` 上取属性"混成一件事（跑过：`nodes: [null]` 时抛 TypeError）。
    """
    if value is None:
        raise TypeError(f"读 {key!r}：对 null 取属性会抛 TypeError")
    if isinstance(value, dict):
        return value[key] if key in value else absent
    return absent


def optional_member(value: Any, key: str) -> Any:
    """可空属性读取——`null` / 缺失短路成缺失值，**不抛**。

    与 `member` 的分工就是"必达属性"与"可空属性"的分工：`node.data?.assetId`
    与 `node.meta?.hidden` 用这个，`node.data` 用那个——后者在 `node` 是 null
    时抛，前者不抛。
    """
    return None if value is None else member(value, key)


class Undefined:
    """缺失值哨兵——`null` 有对应的 `None`，它没有。

    Why 需要一个类而不是再找个值来代：两处它必须是**可区分的**一份独立值——
    集合判成员时缺失值与 `null` 不是一项（缺 id 的节点不该被
    `hiddenAssetIds: [null]` 命中，已核对），`repr` 也要在断言里读得出来。
    """

    def __repr__(self) -> str:
        return "UNDEFINED"


UNDEFINED = Undefined()


def same_value_zero_key(value: Any) -> tuple[str, Any]:
    """集合成员判据是 SameValueZero——**不是 `==`**。

    Why 不能直接 `value in visible`：布尔与数字在集合里是**两项**（`false` 与 `0`、
    `true` 与 `1` 各算两项）；Python 的 `set` 按 `hash` + `==`，`False == 0` 且
    `hash(False) == hash(0)` → "在不在这个集合里"这句话两边问的不是同一件事。
    后果是隐藏集被多清一项，那条资产**重新出现在画布上**——不报错、只是静默地
    又冒出来一次。（跑过：`id: 0` + `hiddenAssetIds: [false]` 时原样返回。）

    分类口径：数字一类（前端只有一种数字类型，`1` 与 `1.0` 是同一个值，`0` 与
    `-0` 也是——SameValueZero 不区分它们）、布尔一类、字符串一类、`null` 与
    缺失值 **各一类**。数组 / 对象按**引用**判，这里用 `id()` 对应
    ——两侧的容器在这一轮里都活着，不会被回收后重号。
    """
    if value is UNDEFINED:
        return ("undefined", 0)
    if value is None:
        return ("null", 0)
    if isinstance(value, bool):
        return ("boolean", value)
    if isinstance(value, (int, float)):
        return ("number", value)
    if isinstance(value, str):
        return ("string", value)
    return ("reference", id(value))


# 十进制数字字面量的形状表（数字转换认的那一族里最普通的一段）。
# Why 要 `[0-9]` 而不是 `\d`：Python 的 `\d` 认全 Unicode 数字（`float("٣")` 能过），
# 而前端的数字转换对非 ASCII 数字回 NaN。`re.ASCII` 也能挡住，显式字符类更不容易看漏。
DECIMAL_LITERAL_RE = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
