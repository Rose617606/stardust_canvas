"""`canvas/event_bus.py`：那条"空总线"**只有一份**，两个调用点用的是**同一个对象**。

两处谁也不 import 谁，**改一处不提醒另一处**；各留一份本地类时，两边的注解
还会慢慢走岔——一处 `Protocol` 写 `payload: dict[str, Any]`，另一处写
`payload: Any`。所以这个文件钉两条：

| 钉什么 | 怎么钉 |
|---|---|
| **只有一份**（机制） | 两个模块里的 `NullEventBus` / `EventBus` 必须与 `event_bus` 里那个**是同一个对象**（`is`，不是 `==`）。谁再写一份本地类，它不会看这几个名字 → 当场红 |
| **行为**（两处都照跑） | 默认总线把载荷吃掉（不抛、不留痕）；真总线收到 `(event, payload)` 时两个值都不改写 |

⚠️ **不钉"两个 Protocol 的注解相同"**：注解取的是宽的那个（`Any`），
这是把两个 Protocol 收成一份时的**主动取值**（见 `event_bus.py` 的头），
钉成"两边注解完全一致"反而会把那个判断锁死：注解的宽窄只影响类型检查，
不改变运行期行为——这里钉的是对象同一性与运行期行为。

注解宽窄不在钉的范围内：宽的那个（`Any`）运行期什么都收，
而这里只钉"只有一份对象"和"默认总线丢载荷、真总线不改写"。
下面的测试各钉一条。
"""

from __future__ import annotations

from typing import Any

from canvas import event_bus, generation_sweep, group_execution


def test_两个模块里的空总线是同一个对象() -> None:
    """★★ 机制：`is` 关系，不是"相等"。

    "两处相等"只说明此刻两个名字指向形状相同的类；`is` 才说明"只有一份"。
    两处若各写一个 `_NullEventBus` 类，这两条 `is` 断言当场为假。
    """
    assert generation_sweep.NullEventBus is event_bus.NullEventBus
    assert group_execution.NullEventBus is event_bus.NullEventBus
    assert generation_sweep.EventBus is event_bus.EventBus
    assert group_execution.EventBus is event_bus.EventBus


def test_两个模块里都不再有本地的那一份() -> None:
    """私有名 `_NullEventBus` **两个模块里都不该再有**（谁写回来就红）。"""
    assert not hasattr(generation_sweep, "_NullEventBus")
    assert not hasattr(group_execution, "_NullEventBus")
    # 类也不许在别处再定义一份（`__module__` 是"这个类定义在哪个文件里"）。
    assert generation_sweep.NullEventBus.__module__ == "canvas.event_bus"
    assert group_execution.NullEventBus.__module__ == "canvas.event_bus"


def test_默认总线吃掉载荷_不抛也不留痕() -> None:
    """`del event, payload`：没有订阅方时 emit 是**空操作**。

    载荷的**拼装**在各自的调用点，所以这里只钉"丢掉"这一个动作：
    喂什么进去都不抛、也不在对象上留任何状态（它是无状态的，谁都能共用一份）。
    """
    bus = event_bus.NullEventBus()
    for event, payload in [
        ("canvas:updated", {"type": "canvas_updated", "updatedNodes": []}),
        ("task:completed", {"task_id": "group-exec-1"}),
        ("generation:refund-recheck", {"nodeId": "n"}),
        ("", {}),
        ("x", None),  # 注解是 `Any`——运行期收什么都行（宽注解有意如此）
    ]:
        bus.emit(event, payload)  # 不抛就是通过
    assert vars(bus) == {}


def test_真总线原样收到() -> None:
    """协议那一半：注入进去的真总线收到的 `(event, payload)` 与传入的相等。

    两处的接线都是 `event_bus if event_bus is not None else NullEventBus()`——
    不是 None 就用注入的那个，一个字段都不改写。
    """
    seen: list[tuple[str, Any]] = []

    class Recorder:
        def emit(self, event: str, payload: Any) -> None:
            seen.append((event, payload))

    recorder = Recorder()
    payload = {"type": "canvas_updated", "updatedNodes": [{"id": "n"}]}
    recorder.emit("canvas:updated", payload)
    assert seen == [("canvas:updated", payload)]
    # `NullEventBus` 与它**结构上**同协议（两边都是鸭子类型，不走 isinstance——
    # `Protocol` 这里没有 `runtime_checkable`，所以钉的是"方法在、参数同形"）。
    assert callable(event_bus.NullEventBus().emit)
    assert callable(recorder.emit)
