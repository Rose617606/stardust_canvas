"""事件总线的那两个小件：`EventBus` 协议 + 默认的空实现。**只有这一份。**

## 为什么要有这个文件（这笔账是怎么欠下的）

执行器与冷加载三步都要往外发事件（`execute-group` 的 `task:completed`，
冷加载三步的 `canvas:updated` / `generation:receipt-orphaned` /
`generation:refund-recheck`）。本仓库**没有总线**，所以两处各自把它做成了
注入点：`event_bus: EventBus | None`，`None` = 不发（载荷照拼、由各自的单测钉住形状）。

两处**各自留了一份副本**：

| 出处 | 当时写的 |
|---|---|
| `canvas/group_execution.py` | `EventBus` 协议 ＋ `_NullEventBus` 空实现 |
| `canvas/generation_sweep.py` | 同名同形的两个类 |

这两段副本今天都已删（`EventBus` 只剩本文件里这一份定义，两边都改成 import 它了）；
`generation_sweep.py` 后来还被整体下移过一次，`group_execution.py` 也长过——
引用它们时按符号名找，别记位置。

两份当时只有 `del event, payload` 那一行相同，其余三处已经不同：
Protocol 的载荷注解（`dict[str, Any]` vs `Any`）、类名（`_NullEventBus` 两处都有，
但一份挂在执行器上、一份挂在冷加载三步上）、注释。**"行为一致"是今天的巧合**
——改一处不提醒另一处，而这两处今天连注解都不一样了。

## 合并时**没有改行为**（一处一处对照）

- `NullEventBus.emit`：两处都是 `del event, payload`（有意丢弃，连"丢掉"这个动作
  都一样）；载荷的**拼装**在各自的调用点，不在这里。
- `EventBus.emit` 的载荷注解取**宽的那个**（`Any`）：它是两者的上位，
  之前写 `dict[str, Any]` 的那一份不会因此拒掉任何真实调用（两边的 emit 实参
  都是 dict，收窄只影响类型检查、不影响运行期），而写窄了会把
  `generation_sweep` 那一路的 `emit(...)` 判成不合协议。**取宽 = 不改任何一处的行为。**
- 两处的**默认值接线**（`event_bus if event_bus is not None else NullEventBus()`）
  原样留在各自的模块里：那是各自的构造函数/工厂，不是这个模块的事。

## 为什么单开一个模块（而不是让一边 import 另一边）

两个模块**互相不成环**，但**都很大、且分属两条链**（`group_execution` 是
`execute-group` 的执行器；`generation_sweep` 是冷加载的生成闭环三步）。
让一边 import 另一边，等于把两条链**绑在一起**——任一边多一个 import 就可能成环。
所以两个小件落在**叶子模块**里，两边都从这儿 import。
两条链都不必知道对方的存在，这个叶子模块是它们唯一的交集。

⚠️ 这是**已知重复的收口**：`_NullEventBus`（4 行）与 `group_execution._NullEventBus`
重复——记录为已知重复、待合并。

`tests/canvas/test_event_bus_shared.py` 钉两条：**身份**（两个模块里的名字
`is` 同一个对象，不是"相等"）与**行为**（默认总线吃掉载荷、真总线收到）。
"""

from __future__ import annotations

from typing import Any, Protocol


class EventBus(Protocol):
    """事件总线（本仓库没有总线实现）：emit 做成注入点。"""

    def emit(self, event: str, payload: Any) -> None: ...


class NullEventBus:
    """默认的空总线——载荷拼装照跑、emit 丢弃（无总线时的既定做法）。

    Why 保留 `del event, payload` 这两个参数名而不是 `*_`：它是**注释**——
    "这两个参数是有意丢掉的"，而不是"忘了用"。载荷的正确性由各自调用点的单测钉。
    """

    def emit(self, event: str, payload: Any) -> None:
        del event, payload
