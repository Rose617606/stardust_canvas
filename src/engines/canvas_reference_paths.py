r"""`canvas_references` 实现：把**同步**的引用服务包成引擎边界要的**异步**形状。

## 这一件在链上的位置

画布按一下 → `canvas.group_execution` 的 `CanvasGroupExecutor` →（提示词里带引用时）
→ **本文件** → `canvas.canvas_references.CanvasReferences.prepare`（物化链接）。

## 为什么是"薄包一层"（这一件几乎全部内容就是那一句）

执行器那一格是 `await self.canvas_references.prepare(reference)`
（`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.canvas_references`），而本仓那个服务是**同步**的
（`src/canvas/canvas_references.py` 的 `CanvasReferences.prepare`）——`await` 一个同步函数在 Python 里是
`TypeError`，不是"慢一点"。本文件补的就是这一跳，与 `engines/vault_assets.py` 同款处置。

**归一、挑字段、造新 dict、包一层 catch 一概不做**：

- 回的是**工作区相对**路径（`src/canvas/canvas_references.py` 的 `CanvasReferences.prepare` 的契约）——下一跳由执行器自己
  `safe_resolve`，本层再转一次路径就等于把两处口径绑在一起；
- 服务抛什么就抛什么（`ReferenceUnavailableError` / 原始 `ENOENT` / 判死那一半的
  `ProjectReferenceIndexUnavailableError`）——执行器对"引用路径"的处置是**原样上抛**
  （`is_canvas_reference_uri(text_path)` 那一支），这里吞掉就等于
  把"引用失效"改写成"这段参考文本是空的"。

## 阻塞 I/O 不许留在事件循环上

`prepare` → `prepare_file` 要建目录、建 junction、写 `reference.json`
（`src/canvas/canvas_references.py` 的 `CanvasReferences.prepare_file`）——全是同步盘面操作。所以走
`asyncio.to_thread`：一个物化几毫秒也会卡住整个循环上的其它请求。

## 一件**做不到**的（照实说，不造替代品）

引用分两半，本文件只接通了一半：

| 一半 | 本仓的处境 |
|---|---|
| `subject`（资产中心实体附件） | **通**——测试用真服务 ＋ 真 junction 证到"引用文本真的进了提示词" |
| `project`（工程资产索引） | **做不到**——`ProjectReferenceSource.resolve` 恒抛（缺的是 `<hubRoot>/Projects/.projects/<scope>/.stardust/project-assets.sqlite`：那个索引库由 Electron 主进程持有，本仓没有 hub）。本文件**不造**一个"看起来能用"的 project 解析器：那会把"数据源缺口"伪装成"引用可用"（理由见 `src/canvas/canvas_references.py` 的 `ProjectReferenceSource` 的 docstring）。 |
"""

from __future__ import annotations

import asyncio
from typing import Any

__all__ = ["CanvasReferencePaths"]


class CanvasReferencePaths:
    """`canvas.group_execution.CanvasGroupExecutor.canvas_references` 的实现（引擎边界）。

    ★ `service` 必须是**路由层那一个**实例（`app.state.canvas_references_service`）：
    它内部的 `SubjectReferenceSource` 拿着资产中心的 `AssetCenter` /
    `AssetCenterBundleOps`，而**同一个库只能有一个 bundle**
    （`src/server/routers/canvas_references.py` 的 `_references_service_for_app` 的 docstring 写明了这一条）。另建一份实例就是第二个
    bundle——两半内存副本谁的先落盘谁把对方覆盖掉。
    """

    def __init__(self, service: Any) -> None:
        # 接线期就报（工程规范底线第 5 条）：漏传要在**建 app** 时炸，不是等在某个
        # 请求上炸成一句 `'NoneType' object has no attribute 'prepare'`。
        if service is None:
            raise ValueError(
                "CanvasReferencePaths requires a canvas references service "
                "(CanvasReferences) — got None"
            )
        self.service = service

    async def prepare(self, reference: dict[str, Any]) -> str:
        """`reference` → 物化后的工作区相对路径（见模块 docstring 的两条"照实"）。"""
        return await asyncio.to_thread(self.service.prepare, reference)
