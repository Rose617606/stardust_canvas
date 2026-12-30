r"""引用物化口（`src/engines/canvas_reference_paths.py`）——契约测试。

## 这一件补的是哪一跳

`CanvasGroupExecutor.canvas_references` 那一格（`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.canvas_references`）：

```python
prepared_path = await self.canvas_references.prepare(reference)
```

★ 而本仓**已有**那个引用服务（`canvas.canvas_references.CanvasReferences.prepare`，
`:641`）是**同步**的 —— 本件就是把这一跳补上（`await` 一个同步函数在 Python 里是
`TypeError`，不是"慢一点"），与 `engines/vault_assets.py` 同一个先例。

| 这一段 | 出处 |
|---|---|
| 契约形状：一个**异步** `prepare(reference) -> str`（工作区相对路径） | `src/canvas/group_execution.py` 的 `CanvasGroupExecutor.canvas_references` |
| 底下那一跳：同步 `prepare` | `src/canvas/canvas_references.py` 的 `CanvasReferences.prepare` |
| 回的是**工作区相对**路径（下一跳执行器自己 `safe_resolve`） | 同上 `:643`、`:665-742`；执行器 `:2135` |
| 薄包一层的先例（同步 → 异步、不归一、不挑字段） | `src/engines/vault_assets.py` 头注 |
| 判死的那一半（project 引用）不许自己补一个"看着像"的解析器 | `src/canvas/canvas_references.py` 的 `ProjectReferenceSource.resolve` |

## 判死的那一半：**做到的就是一半**

- **subject 引用**（资产中心的实体附件）：走通——本文件最后两条用**真服务 ＋ 真 junction**
  证到"引用文本真的进了提示词"；
- **project 引用**：**做不到**，照样抛 `ProjectReferenceIndexUnavailableError`
  （缺的是 `<hubRoot>/Projects/.projects/<scope>/.stardust/project-assets.sqlite` 那个
  由 Electron 主进程持有的索引库——见那个类的 docstring）。本件**不造**替代品：
  一个"看起来能用"的 project 解析器会把"宿主缺口"伪装成"引用可用"。
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest

from canvas.asset_center.workspace_path import WorkspacePaths
from canvas.canvas_references import (
    CanvasReferences,
    ProjectReferenceIndexUnavailableError,
    ProjectReferenceSource,
    ReferenceUnavailableError,
)
from canvas.group_execution import CanvasGroupExecutor, map_canvas_direct_reference
from engines.canvas_reference_paths import CanvasReferencePaths
from engines.workspace_file_reader import WorkspaceFileReader


# ── 替身：一个**同步**服务（就是本仓那个的形状）────────────────────────


class _SyncService:
    """同步 `prepare` ＋ 记住它在哪个线程里跑。"""

    def __init__(self, result: str = "rel/path.txt") -> None:
        self.result = result
        self.calls: list[dict[str, Any]] = []
        self.threads: list[threading.Thread] = []

    def prepare(self, reference: dict[str, Any]) -> str:
        self.calls.append(reference)
        self.threads.append(threading.current_thread())
        return self.result


class _RaisingService:
    def __init__(self, error: BaseException) -> None:
        self.error = error

    def prepare(self, reference: dict[str, Any]) -> str:
        raise self.error


async def test_回的是服务的原话_不加工() -> None:
    service = _SyncService(result=".stardust/canvas-references/H/source-X/a.png")
    reference = {"source": "subject", "id": "att-1", "scope": "ent-1", "name": "a.png"}

    assert await CanvasReferencePaths(service).prepare(reference) == service.result
    assert service.calls == [reference]


async def test_同步服务在别的线程里跑_不堵事件循环() -> None:
    """`prepare` 要物化链接（建目录 / 建 junction / 写清单）——**阻塞 I/O**。

    判据是**行为面**的：服务里记下的那个线程不是主线程（pytest-asyncio 的循环就在
    主线程上跑）。改坏了怎么红：把 `asyncio.to_thread` 换回直接调用 → 记下的是主线程，红。
    """
    service = _SyncService()
    await CanvasReferencePaths(service).prepare({"source": "subject", "id": "x"})

    assert service.threads and service.threads[0] is not threading.main_thread()


async def test_服务抛什么就抛什么_不吞不改写() -> None:
    error = ReferenceUnavailableError("引用不可用：小猫")
    with pytest.raises(ReferenceUnavailableError) as caught:
        await CanvasReferencePaths(_RaisingService(error)).prepare({"source": "subject"})
    assert caught.value is error


def test_服务缺席_构造期就报_不等请求() -> None:
    with pytest.raises(ValueError, match="service"):
        CanvasReferencePaths(None)


# ── 真服务：subject 那一半真的通（真 junction ＋ 真读口 ＋ 真执行器）──


class _Subjects:
    """替掉资产中心那一半（**不碰真库**）：`resolve` 回一个真文件的绝对路径。"""

    def __init__(self, absolute_path: str) -> None:
        self.absolute_path = absolute_path

    def resolve(self, reference: dict[str, Any]) -> dict[str, Any]:
        return {"absolutePath": self.absolute_path}


REFERENCE = map_canvas_direct_reference(
    {
        "source": "subject",
        "id": "att-1",
        "scope": "ent-1",
        "name": "notes.md",
        "kind": "text",
    }
)
assert REFERENCE is not None  # 形状闸：`map_canvas_direct_reference` 认得这一组键


def _reference_uri(reference: dict[str, Any]) -> str:
    return "stardust-ref:" + quote(
        json.dumps(reference, separators=(",", ":")), safe="A-Za-z0-9-_.!~*'()"
    )


def _real_service(workspace: Path, source_file: Path) -> CanvasReferences:
    return CanvasReferences(
        workspace=WorkspacePaths(os.fspath(workspace)),
        projects=ProjectReferenceSource(),
        subjects=_Subjects(os.fspath(source_file)),
    )


async def test_真服务_接进执行器_引用文本穿链接进了提示词(tmp_path: Path) -> None:
    """整条：`prepare` → junction → `safe_resolve` → 读口 → `trim_text` → 拼提示词。"""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    source = tmp_path / "素材" / "notes.md"
    source.parent.mkdir()
    source.write_text(" 来自引用的正文 \n", encoding="utf-8")

    workspace_path = WorkspacePaths(os.fspath(workspace))
    executor = CanvasGroupExecutor(
        canvas_service=None,
        workspace_path=workspace_path,
        read_file=WorkspaceFileReader(workspace_path),
        canvas_references=CanvasReferencePaths(_real_service(workspace, source)),
    )

    result = await executor.compose_media_prompt("画猫", [_reference_uri(REFERENCE)])

    assert "来自引用的正文" in result
    assert "<reference_text>" in result
    # 物化落点在工作区里（`.stardust/canvas-references/…`）——引用不是从工作区外直接读的
    assert (workspace / ".stardust" / "canvas-references").is_dir()


async def test_真服务_project_引用照样抛_本件不造替代品(tmp_path: Path) -> None:
    """判死的那一半：接上这一格**没有**把 project 引用变成"能用"。"""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    source = tmp_path / "notes.md"
    source.write_text("x", encoding="utf-8")
    project_reference = map_canvas_direct_reference(
        {"source": "project", "scope": "demo", "id": "asset-9", "name": "x.png", "kind": "image"}
    )
    assert project_reference is not None

    seam = CanvasReferencePaths(_real_service(workspace, source))
    with pytest.raises(ProjectReferenceIndexUnavailableError):
        await seam.prepare(project_reference)
