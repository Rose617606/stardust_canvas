"""★ 重入闸的并发原子性（审查记录 2026-10-07 B-1）。

## 这个文件为什么存在

`execute` / `execute_node` 的重入闸原先是**跨 await 的 check-then-act**：
查（`if group_id in self.running`）→ `await get_canvas()`（真实挂起点：冷加载走
`to_thread`，`src/canvas/service.py` 的 `Canvas.get_canvas` 一带要拿有争用的 asyncio.Lock）→ 登记。两个并发
请求可以**双双过闸**、各起一条云端任务（agent 的重试行为正是"上一发没等到回就
来第二发"）。

修复 = check 之后**原子占位**（到下一个 await 之间无让出点），await 之后转正；
所有提前 return / 异常路径必须归还占位——本文件把这三面都钉住：

| 用例 | 钉什么 |
|---|---|
| 并发双发（组/节点各一） | 第二发必须在**闸**处被拦（不是在 get_canvas 之后） |
| 组不存在 → 400 | 占位必须归还（不留残留堵下次） |
| 空组 noop 返回 | noop 不登记也不留占位 |

## 与 parity 文件的关系

`test_group_execution_parity.py` 对照的是单线程次序下的行为（单线程文本没有并发面，
对照覆盖不到竞窗）；本文件测的是**本仓新增的并发契约**（agent 经 MCP 并发调用，
2026-10-07 审查前提），两者互补、不可互替。
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from canvas.group_execution import BadRequestError, CanvasGroupExecutor


class _HangingCanvasService:
    """`get_canvas` 进门先报 到，再挂住等放行——制造 B-1 的竞窗。"""

    def __init__(self, canvas: dict[str, Any]) -> None:
        self._canvas = canvas
        self.entered = asyncio.Event()
        self._release = asyncio.Event()
        self.calls = 0

    async def get_canvas(self) -> dict[str, Any]:
        self.calls += 1
        self.entered.set()
        await self._release.wait()
        return self._canvas

    def release(self) -> None:
        self._release.set()


class _ImmediateCanvasService:
    """`get_canvas` 立即回——测占位归还（不挂起就没有竞窗，纯清理义务）。"""

    def __init__(self, canvas: dict[str, Any]) -> None:
        self._canvas = canvas

    async def get_canvas(self) -> dict[str, Any]:
        return self._canvas


def _group_canvas() -> dict[str, Any]:
    return {"nodes": [{"id": "g1", "type": "group"}]}


def _node_canvas() -> dict[str, Any]:
    # `is_reexecutable_generation_node` 的四条判据（`src/canvas/group_execution.py` 的 `is_reexecutable_generation_node`）：
    # type ∈ {image,video,audio,text}、data 真值、status 非五态字符串、model_id 非空串。
    return {"nodes": [
        {"id": "n1", "type": "image", "data": {"model_id": "m-1", "status": "succeeded"}}
    ]}


# ── 并发双发：闸必须拦住第二发 ──────────────────────────────────────


async def test_组执行_并发双发_第二发必须被重入闸拦下() -> None:
    service = _HangingCanvasService(_group_canvas())
    executor = CanvasGroupExecutor(canvas_service=service)

    first = asyncio.create_task(executor.execute("g1", None))
    await service.entered.wait()  # 第一发真挂进 get_canvas 之后，第二发才出发
    second = asyncio.create_task(executor.execute("g1", None))
    await asyncio.sleep(0)  # 让第二发跑到它的第一个 await（修复前：也进了 get_canvas）
    service.release()

    results = await asyncio.gather(first, second, return_exceptions=True)

    assert isinstance(results[1], BadRequestError), (
        f"第二发没被重入闸拦下（B-1 回归）：{results[1]!r}"
    )
    assert "already executing" in str(results[1])
    # 闸若真拦住，第二发根本不该走到 get_canvas
    assert service.calls == 1


async def test_节点执行_并发双发_第二发必须被重入闸拦下() -> None:
    """`execute_node` 与 `execute` 同构（check :2265 → await :2272 → 登记 :2294），
    两处闸要一起修——只修组那支，节点那支照样双发过闸。"""
    service = _HangingCanvasService(_node_canvas())
    executor = CanvasGroupExecutor(canvas_service=service)

    first = asyncio.create_task(executor.execute_node("n1", None))
    await service.entered.wait()
    second = asyncio.create_task(executor.execute_node("n1", None))
    await asyncio.sleep(0)
    service.release()

    results = await asyncio.gather(first, second, return_exceptions=True)

    assert isinstance(results[1], BadRequestError), (
        f"第二发没被重入闸拦下（B-1 execute_node 回归）：{results[1]!r}"
    )
    assert "already executing" in str(results[1])
    assert service.calls == 1


# ── 占位归还：提前 return / 异常路径不留残留 ─────────────────────────


async def test_组不存在_400之后重入表必须归还占位() -> None:
    """校验失败（group not found）抛 400——占位若不归还，同一 group 的下一次
    正当执行会被"already executing"误拦（比竞窗更常见的日常伤害）。"""
    service = _ImmediateCanvasService({"nodes": []})
    executor = CanvasGroupExecutor(canvas_service=service)

    with pytest.raises(BadRequestError):
        await executor.execute("g-nope", None)

    assert "g-nope" not in executor.running, "校验失败后重入表留了占位残留"


async def test_空组noop返回_重入表不留残留() -> None:
    """noop 分支在登记之前 return（`executableCount == 0`，:1492-1506）——
    占位法下这条路同样要归还。"""
    service = _ImmediateCanvasService(_group_canvas())
    executor = CanvasGroupExecutor(canvas_service=service)

    result = await executor.execute("g1", None)

    assert result["noop"] is True
    assert "g1" not in executor.running, "noop 返回后重入表留了占位残留"
