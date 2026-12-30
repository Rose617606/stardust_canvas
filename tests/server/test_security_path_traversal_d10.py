r"""安全③：**D-10 路径穿越（Windows 盘符相对形态）**（发布前检查清单第 36 行③）。

## 被测件

`server/routers/generation_task_query.py::is_safe_task_id_segment` 与它的调用方
`task_output_directory`：`task_id` 是 URL 段（外部输入），直接进落点路径
`<落点根>/output_files/comfyui/<task_id>`。

## 测什么

- **现在绿**：空串、`.`、`..`、`/`、`\`、`C:\`、`C:/x`、`../evil`、`..\evil`
  都必须拒绝，`task_output_directory` 回 `None`；
- **证据**：`PureWindowsPath("D:\\ws") / "output_files" / "comfyui" / "C:"`
  的结果就是 `C:`（盘符相对路径）——这不是“多一个奇怪目录”，是把扫描指到**盘根**；
- **已修（D-10）**：`C:` / `C:foo` / `c:` / `Z:relative` 这类**纯盘符相对形态**现在
  一律拒绝（判据＝段内含 Windows 盘符/冒号 ⇒ 拒）。`C:\` 本来就靠反斜杠拦得住，
  缺口恰好是“只有盘符、没有分隔符”的那一格；现在两格都拒。

## 不测什么

- 不测 `comfyui_engine._is_safe_prompt_id`（同一判据的引擎侧私有件；本文件只钉
  任务查询口这一处公开函数）；
- 不测 URL 解码（`%2e%2e` 在进入函数前已由框架解成 `..`，那一格由
  `..` 用例覆盖）；
- 不测 Windows 保留设备名（`CON`/`NUL` 等）——不是本行点名的那一格。

## 现在红还是绿

| 用例 | 现在 | 哪个改动会让它变 |
|---|---|---|
| `test_点段与目录分隔_必须拒绝` | **绿** | 删掉 `UNSAFE_PATH_SEGMENTS`/`PATH_SEPARATOR_CHARS` 判据 → 红 |
| `test_证据_盘符相对段会把落点指到盘根` | **绿** | Windows `pathlib` 的 join 语义变了（不会）→ 红 |
| `test_Windows盘符相对形态必须拒绝`（4 个参数） | **绿** | 撤掉 `is_safe_task_id_segment` 的盘符/冒号判据 → 4 条一起红 |

★ 这条缺口在问题总表里是 **D-10**（「`run_id=C:` 路径穿越 —— `is_safe_task_id_segment`
不拦 Windows 盘符相对形态」），在旧测试对账表里是 **W-064/W-065**
（“只测 `.`/`..`/`a/b`/`a\b`，不测 `C:`/`C:foo`”）。本文件补的就是那两个未测格子。
"""

from __future__ import annotations

import os
from pathlib import Path, PureWindowsPath

import pytest

from server.routers.generation_task_query import (
    is_safe_task_id_segment,
    task_output_directory,
)

# 落点根用**Windows 绝对形态**：本机是 Windows；`PureWindowsPath` 的证据在别的平台
# 上也成立（它只做字符串语义），但真正会落盘的那一格只在 Windows 上发生。
ROOT = Path(r"D:\ws")


def test_点段与目录分隔_必须拒绝() -> None:
    """已覆盖的六格＋两条盘符带分隔符的写法（后者靠反斜杠/斜杠拦住）。"""
    for value in (
        "",
        ".",
        "..",
        "../evil",
        "..\\evil",
        "a/b",
        "a\\b",
        "dir/../../outside",
        "C:\\",
        "C:/x",
    ):
        assert is_safe_task_id_segment(value) is False, f"{value!r} 不该被判安全"
        assert task_output_directory(ROOT, value) is None, f"{value!r} 不该给出落点目录"


def test_证据_盘符相对段会把落点指到盘根() -> None:
    """为什么 `C:` 不是“一个普通目录名”：Windows 的 join 会把它当成**盘符相对路径**。

    这条不测产品函数，只钉“危险是真的”——免得后来人把 xfail 当成洁癖。
    """
    joined = PureWindowsPath(r"D:\ws") / "output_files" / "comfyui" / "C:"
    assert str(joined) == "C:"

    # 盘符相对形态**不是**“落点根下面的一个目录”：再拼子路径仍停在 `C:` 的相对面上，
    # 而不是 `D:\ws\output_files\comfyui\C:\...`。
    assert os.fspath(PureWindowsPath(r"D:\ws") / "C:" / "x") == r"C:x"


@pytest.mark.parametrize("value", ["C:", "C:foo", "c:", "Z:relative"])
def test_Windows盘符相对形态必须拒绝(value: str) -> None:
    """`C:` / `C:foo` 不许当目录段；`task_output_directory` 必须回 `None`（不许探盘）。"""
    assert is_safe_task_id_segment(value) is False, f"{value!r} 被判成了安全目录段"
    assert task_output_directory(ROOT, value) is None, f"{value!r} 给出了落点目录"


@pytest.mark.parametrize("value", ["run-abc_123", "task-1", "a", "C", "c"])
def test_合法任务id_仍可当目录段(value: str) -> None:
    """合法 run_id 与**无冒号的单字母**保持通过（现有契约是 deny-list，不是白名单）。

    `C`（无冒号）不是一个盘符引用——它只是普通目录名；盘符语义需要冒号
    （`C:` / `C:foo`）。所以按现有契约继续放行，别把判据扩成“字母开头就拒”。
    """
    assert is_safe_task_id_segment(value) is True
    directory = task_output_directory(ROOT, value)
    assert directory is not None
    assert directory == ROOT / "output_files" / "comfyui" / value


def test_盘符相对形态_带子路径与大小写都拒() -> None:
    """`C:..\\x`（盘符相对＋子路径）两样判据都沾，仍须拒；盘符大小写不敏感。"""
    for value in ("C:..\\x", "c:..\\x", "Z:relative", "z:relative"):
        assert is_safe_task_id_segment(value) is False, f"{value!r} 被判成了安全目录段"
        assert task_output_directory(ROOT, value) is None, f"{value!r} 给出了落点目录"


def test_冒号形态一律拒绝_含ADS名() -> None:
    """冒号在 win32 上不仅能锚盘符，还开启 NTFS 备用数据流（`file:stream`）。

    合法 task_id（引擎给的 UUID / `p-xxxx` 类）不含冒号 ⇒ 含冒号一律不可当目录段；
    这一格与盘符那一格共用同一条判据（防止“只拦单字母＋冒号”漏掉 ADS）。
    """
    assert is_safe_task_id_segment("file:stream") is False
    assert task_output_directory(ROOT, "file:stream") is None
