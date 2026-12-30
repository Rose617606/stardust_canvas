"""画布与证据文件的 JSON 落盘口径：**非有限浮点写成 `null`**。

`NaN` 与 `±Infinity` 在严格 JSON 里**没有合法表示**：Python 的 `json.dumps`
默认 `allow_nan=True`，写出来的是**字面量 `NaN` / `Infinity` / `-Infinity`**——
任何严格解析器都读不回来。一份读不回来的 JSON，比没有这份文件更坏：
它看着像证据/像画布。

本产品的落盘口径因此是：**非有限浮点一律写成 `null`**（`None`），其余值原样。
`json` 模块没有等价物：`allow_nan=False` 是**直接报错**，不是写 `null`——
行为不同，所以这条规则保留为本产品自己的 helper。

## 为什么单独开一个模块（这笔账是怎么欠下的）

这条规则曾经有**三份同源实现**，谁也不 import 谁：

| 出处 | 它拿这份结果去干什么 |
|---|---|
| `persistence._js_json_value` | 画布落盘前的序列化 |
| `backup._js_json_value` | 留证（隔离区）文件落盘前 |
| `plugin_storage._js_number_shape` | 插件数据落盘 |

三份各自独立地写着同一段判断：

```python
if isinstance(value, float) and not math.isfinite(value):
    return None
```

**问题不在重复本身，在于它没有任何机制**：改一处不会提醒另两处，
而且当时**一条交叉断言都没有**——"三处行为一致"是三份拷贝当时的巧合，
不是保证。`backup` 那份的 docstring 当时就写着"⚠️ 这条规则现在有三份同源实现，
已登记在待收拢项里"。

本模块把它收成**一处**：规则是 `finite_json_number`，递归的形状是
`finite_json_value`（`persistence` 与 `backup` 的两份递归也一致）。三处的调用点
改成 import 它。`tests/canvas/test_json_finite_shared_rule.py` 钉两条：
一条是"三处产出一致"的交叉断言（同一份语料喂三处，逐个叶子比）；
另一条用哨兵把"规则真的只有一处"钉成**机制**——谁再抄一份，那条当场红。

## 收拢自身的口径

- `persistence._js_json_scalar` / `backup._js_json_value`：与 `finite_json_number` /
  `finite_json_value` **行为等价**（`dict` / `list` / `tuple` / 标量四支，含键序原样）。
- `plugin_storage._js_number_shape`：**只共用规则，不共用递归**。它那一路除了同一条
  规则，还要"整值浮点写成整数"（`1.0` 落盘是 `1`）与"数组下标样键在前、其余插入序
  在后重建对象"（键枚举）——那两条是它自己的口径，不是这条规则的一部分，
  所以它保留自己的走法，只在浮点那一支调 `finite_json_number`。

⚠️ 容器判据保持调用点自己的那个：本模块判 `dict`（`persistence` / `backup` 的
调用点本来就是 `dict`），**没有**放宽成 `Mapping`——放宽是行为变化，不在这笔账的
范围里。`plugin_storage` 那一份判的是 `Mapping`，留在它自己那里。
"""

from __future__ import annotations

import math
from typing import Any


def finite_json_number(value: Any) -> Any:
    """数字标量的落盘口径：**非有限浮点写成 `None`**；其余原样。

    只有 `float` 会被改写：`int` 值域里没有非有限数（`10**400` 在 Python 是
    `int`，落到双精度才溢出——那是**另一个岔口**，由调用方（`node_size` 的
    尺寸判据那一族）在更前面挡，不在这里假装处理）。

    Why 不写成 `if value != value`：`NaN != NaN` 确实为真，但它对 `decimal.Decimal`
    这类"自己等于自己"的非有限数不成立——`math.isfinite` 才是这条规则的名字。
    """
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def finite_json_value(value: Any) -> Any:
    """递归地把容器里的每个非有限浮点换成 `None`，其余原样（**含键序**）。

    两处 Why：

    - **递归而不是只处理顶层**：非有限浮点可能嵌在任意深度
      （`positions.workflow.x` 这类位置），与顶层同一条规则；
    - **不能用 `json.dumps(..., default=…)`**：那个钩子只对**不可序列化**的对象调用，
      而 `float` 是可序列化的——`NaN` 正是被它当"可序列化"直接写成字面量的。

    键序用 `{key: … for key, item in value.items()}` 原样带过——画布文件是按字节比对的。
    `list` 与 `tuple` 都收（`tuple` 会变成 `list`，与 `json.dumps` 一致）。
    """
    if isinstance(value, dict):
        return {key: finite_json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [finite_json_value(item) for item in value]
    return finite_json_number(value)
