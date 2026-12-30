r"""组内**同一层**的 worker 池：并发上限必须是 10，且超过的部分排队。

## 这条证什么 / 不证什么

**证**：`CanvasGroupExecutor.run_layer_with_concurrency` 用
`MAX_LAYER_CONCURRENCY` 个 worker 跑同一层——15 个节点时**同时活跃峰值恰为 10**
（多出的 5 个排队）；5 个节点时峰值为 5（上限不放大）。
计数方式：dispatch 进入 `+1`、退出 `-1`，记 `max`——**没有“等 N 毫秒再看”的时序假设**，
只有 `asyncio.sleep` 让出事件循环。

**不证**：
- 真机上 GPU 侧同时有几个（那是 ComfyUI 的调度，不在本层）；
- 层与层之间的串行（另有 `run_layers` 的用例）；
- 节点翻译/载荷（`dispatch_node` 在本文件被替换成计数器，不测翻译）。

★ **这里只证“同一层 worker 池按 10 并发且不超过 10”。真机上同时有几个在 GPU 上飞，
是 ComfyUI 的事，不在本测试范围内。别把这条当成“批量生成的性能测试”。**

## 牙（变异：`MAX_LAYER_CONCURRENCY` 10 → 1）

★ 若把 `src/canvas/group_execution.py` 的 `MAX_LAYER_CONCURRENCY` 改成 1：
- 常量契约断言 `MAX_LAYER_CONCURRENCY == EXPECTED_LAYER_CONCURRENCY` **当场红**；
- 即使跳过它，15 节点那组的峰值会变成 **1**，`max_active == 10` 也红。
⇒ 这条不是“拿常量自己比自己”：期望值是**契约字面量 10**，
独立写在 `EXPECTED_LAYER_CONCURRENCY` 里，不读取被测的 `MAX_LAYER_CONCURRENCY`。
"""

from __future__ import annotations

import asyncio
from typing import Any

from canvas.group_execution import CanvasGroupExecutor, MAX_LAYER_CONCURRENCY

# 契约值（独立字面量，不从被测常量取值）：被测常量若被改动，本值不跟着动。
EXPECTED_LAYER_CONCURRENCY = 10

# 同一层放 15 个：只有“多于上限”才能测出“上限”，10 个只能测出“同时开了 10 个”。
LAYER_NODE_COUNT = 15
SMALL_LAYER_NODE_COUNT = 5
# 每个假节点占住 worker 的时间；唯一用途是让出事件循环，让 10 个 worker 同时在场。
DISPATCH_SLEEP_SECONDS = 0.02


class _FakeCanvasService:
    async def get_canvas(self) -> dict[str, Any]:  # 本文件不走 execute，只需可构造
        return {}


class _TrackingExecutor(CanvasGroupExecutor):
    """把 `dispatch_node` 换成“计数 + sleep”，直接测 worker 池本身。"""

    def __init__(self) -> None:
        super().__init__(canvas_service=_FakeCanvasService())
        self.active = 0
        self.max_active = 0
        self.dispatched: list[str] = []

    async def dispatch_node(self, node: Any) -> dict[str, Any]:
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        self.dispatched.append(str(node))
        try:
            await asyncio.sleep(DISPATCH_SLEEP_SECONDS)
            return {"nodeId": str(node), "ok": True}
        finally:
            self.active -= 1


def test_常量契约是10() -> None:
    """先把“被测常量 == 契约值”钉住；常量被改成 1 时本句先红。"""
    assert MAX_LAYER_CONCURRENCY == EXPECTED_LAYER_CONCURRENCY


def test_同一层15个节点_同时活跃峰值恰为10_多出的排队() -> None:
    executor = _TrackingExecutor()
    nodes = [f"n{index}" for index in range(LAYER_NODE_COUNT)]

    results = asyncio.run(
        executor.run_layer_with_concurrency(nodes, MAX_LAYER_CONCURRENCY)
    )

    assert len(results) == LAYER_NODE_COUNT
    assert sorted(executor.dispatched) == sorted(nodes)  # 每个节点恰好派发一次
    assert executor.active == 0  # 进出成对，收尾没有漏减
    # ★ 恰为 10：不是 ≥（那测不出上限），也不是 15（那说明没限并发）。
    assert executor.max_active == EXPECTED_LAYER_CONCURRENCY


def test_同一层5个节点_峰值是5不是10_上限不放大() -> None:
    executor = _TrackingExecutor()
    nodes = [f"m{index}" for index in range(SMALL_LAYER_NODE_COUNT)]

    results = asyncio.run(
        executor.run_layer_with_concurrency(nodes, MAX_LAYER_CONCURRENCY)
    )

    assert len(results) == SMALL_LAYER_NODE_COUNT
    assert executor.max_active == SMALL_LAYER_NODE_COUNT


def test_run_layers_生产调用点传的是上限常量() -> None:
    """不只测 worker 池本身，还要钉住 `run_layers` 的**生产调用点**。

    判据：`run_layers` 调 `run_layer_with_concurrency` 时，第二个实参必须是
    `MAX_LAYER_CONCURRENCY`（契约字面量 10）。若生产改成传 1，本句红——
    不靠“谁记得改测试”，也不拿常量自己比自己。
    """
    class _WiringExecutor(CanvasGroupExecutor):
        def __init__(self) -> None:
            super().__init__(canvas_service=_FakeCanvasService())
            self.concurrency_calls: list[tuple[list[str], int]] = []

        async def run_layer_with_concurrency(
            self, nodes: list[Any], concurrency: int
        ) -> list[dict[str, Any]]:
            self.concurrency_calls.append(([str(node) for node in nodes], concurrency))
            return [{"nodeId": str(node), "ok": True} for node in nodes]

        def record_execution_progress(self, *args: Any, **kwargs: Any) -> None:
            pass

        def record_execution_terminal(self, *args: Any, **kwargs: Any) -> None:
            pass

        def emit_task_completed(self, *args: Any, **kwargs: Any) -> None:
            pass

    executor = _WiringExecutor()
    plan = {
        "groupId": "g1",
        "layers": [["a", "b"]],
        "executableCount": 2,
        "layerCount": 1,
        "totalChildren": 2,
        "skipped": {"nonExecutable": []},
    }
    node_map = {"a": "a", "b": "b"}

    asyncio.run(executor.run_layers(plan, node_map, "x-1", "s1"))

    assert executor.concurrency_calls == [
        (["a", "b"], EXPECTED_LAYER_CONCURRENCY)
    ]
