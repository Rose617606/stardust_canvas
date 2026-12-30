r"""工作区文件读口（`src/engines/workspace_file_reader.py`）——契约测试。

## 这一件补的是哪一跳

`CanvasGroupExecutor.read_file` 那一格（`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.read_file` 的签名
`Callable[[str], Awaitable[str]]`；调用点在 `CanvasGroupExecutor.compose_media_prompt`）：

```python
if self.workspace_path is None or self.read_file is None:
    raise RuntimeError("Workspace file reader is not wired")
resolved = self.workspace_path.safe_resolve(prepared_path)
contents.append(trim_text(await self.read_file(resolved)))
```

★ 执行器**先把路径 safe 解析过**，再把**绝对路径**交给读口 ⇒ 本读口自己还要再闸一次
（越界抛，不是裸开）：`safe_resolve` 那道闸是"同一个底座"的第二次确认，坏路径不该因为
将来多一个调用方就变成"能读盘上任何文件"。

| 这一段 | 出处 |
|---|---|
| 契约形状：一个 `(str) -> Awaitable[str]` 的可调用件 | `src/canvas/group_execution.py` 的 `CanvasGroupExecutor.read_file`、调用点见 `CanvasGroupExecutor.compose_media_prompt` |
| 传进来的是**已解析好的绝对路径** | 同上（`compose_media_prompt` 里） |
| trim 是**执行器的**活（`trim_text(await …)`），读口按原值回 | 同上 |
| 越界判据与异常类型（`检测到路径越界`） | `src/canvas/asset_center/workspace_path.py` 的 `safe_resolve` |
| 接进执行器那一格真的通（不是只有单测通） | 本文件最后两条：真 `WorkspacePaths` ＋ 真读口 ＋ 真执行器 |

## 一个真盘上字节都不越界读

用例全在 `tmp_path` 里造；"越界"那两条**故意**在根外放一个真文件——它读得到就说明闸失效。
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from canvas.asset_center.error_envelope import BadRequestError
from canvas.asset_center.workspace_path import WorkspacePaths
from canvas.group_execution import CanvasGroupExecutor
from engines.workspace_file_reader import WorkspaceFileReader


def _workspace(tmp_path: Path) -> Path:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    return workspace


def _reader(workspace: Path) -> WorkspaceFileReader:
    return WorkspaceFileReader(WorkspacePaths(os.fspath(workspace)))


# ── 正常：原值回全文（trim 不在这儿）──────────────────────────────────


async def test_正常读_原样回全文_不trim(tmp_path: Path) -> None:
    """执行器传的是**绝对路径**（先 `safe_resolve` 再读）——这就是那个形状。"""
    workspace = _workspace(tmp_path)
    target = workspace / "notes" / "a.md"
    target.parent.mkdir()
    target.write_text("  第一行\n第二行  \n", encoding="utf-8")

    assert await _reader(workspace)(os.fspath(target)) == "  第一行\n第二行  \n"


async def test_非_utf8_字节_按替换字符走_不抛(tmp_path: Path) -> None:
    """原始字节 → 文本这一跳照 **Node 的 utf8 语义**（解不出的字节换成 U+FFFD，不抛）。

    Why：严格解码会把"文件不是 UTF-8"变成一次异常，于是执行器那一格
    把它当"读不到"吞成空串——`compose_media_prompt` 里那份引用文本**静默消失**。
    Node 不抛，我们也不抛。
    """
    workspace = _workspace(tmp_path)
    target = workspace / "bad.txt"
    target.write_bytes(b"\xff\xfeabc")

    assert await _reader(workspace)(os.fspath(target)) == "��abc"


@pytest.mark.parametrize("path", [None, 42, b"x", ""])
async def test_路径不是非空字符串_当场报(tmp_path: Path, path: object) -> None:
    """路径是外部输入（规范第 6 条）：坏的当场报清楚，别落进 `safe_resolve` 里变糊涂账。"""
    with pytest.raises(ValueError, match="non-empty string"):
        await _reader(_workspace(tmp_path))(path)  # type: ignore[arg-type]


# ── 路径不存在：抛（执行器那一层吞并记 warning）──────────────────────


async def test_路径不存在_抛_FileNotFoundError(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    with pytest.raises(FileNotFoundError):
        await _reader(workspace)(os.fspath(workspace / "nope.md"))


# ── 越界：走 safe 解析，一个字节都不读 ────────────────────────────────


async def test_越界的绝对路径_抛_且不读根外那个文件(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    secret = tmp_path / "outside.txt"
    secret.write_text("根外的字节", encoding="utf-8")

    with pytest.raises(BadRequestError) as caught:
        await _reader(workspace)(os.fspath(secret))
    assert "检测到路径越界" in str(caught.value)
    assert "根外的字节" not in str(caught.value)  # 内容没被夹带出来


async def test_上跳路径_也抛(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    (tmp_path / "outside.txt").write_text("根外的字节", encoding="utf-8")

    with pytest.raises(BadRequestError):
        await _reader(workspace)("../outside.txt")


# ── 接进执行器那一格：真的通（真底座 ＋ 真读口 ＋ 真执行器）──────────


def _executor(workspace: Path) -> CanvasGroupExecutor:
    workspace_path = WorkspacePaths(os.fspath(workspace))
    return CanvasGroupExecutor(
        canvas_service=None,
        workspace_path=workspace_path,
        read_file=WorkspaceFileReader(workspace_path),
        # 文本引擎不在这一条路上（`compose_media_prompt` 只碰读口与引用口）
        text_engine=None,
    )


async def test_接进执行器_引用文本真的进了提示词(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    (workspace / "notes.md").write_text(" 引用文本 \n", encoding="utf-8")

    result = await _executor(workspace).compose_media_prompt("画猫", ["notes.md"])

    assert "引用文本" in result
    assert "<reference_text>" in result and "<user_prompt>" in result


async def test_接进执行器_上跳路径被读口挡下_提示词里没有根外字节(tmp_path: Path) -> None:
    """越界那一格在执行器里是**吞成空串**，不是把根外内容带进提示词。"""
    workspace = _workspace(tmp_path)
    (tmp_path / "outside.md").write_text("根外的字节", encoding="utf-8")

    result = await _executor(workspace).compose_media_prompt("画猫", ["../outside.md"])

    assert "根外的字节" not in result
    assert "画猫" in result
