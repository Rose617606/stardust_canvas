"""结构哨兵：工作区锁路径**只有一处定义**（P-117 结构收口）。

## 这一条咬什么

1. **模块恒等**：`server.instance_guard` 与 `canvas.archive_bundler` 用的锁路径常量，
   必须与 `canvas.workspace_guard_paths` 的唯一定义一致；`EXPORT_RUNTIME_ONLY_SUBPATHS`
   必须就是 `WORKSPACE_GUARD_LOCK_SUBPATHS`（两代目录各一项），而单数形必须由目录名与文件名拼出。
2. **结构检查（防双份复活）**：`src/**/*.py` 里，锁文件名的**赋值**只许出现在
   `src/canvas/workspace_guard_paths.py` 一处。注释与文档字符串里的提及不算。
3. **反向自检**：旧常量名 `WORKSPACE_GUARD_LOCK_FILE_NAME` 不许残留在 `archive_bundler`。

## Why 断言 1 不能替代断言 2

断言 1 比较的是"消费者模块里现在这个值"与"共享模块里的值"——两边都 import 同一份时
它恒绿。真正的事故形态是**有人又在消费者文件里写了一份同值常量**（P-117 删掉的正是
这两份）：值一旦改一个，实例锁与导出排除表就各锁各的、各排各的，而断言 1 仍然绿。
所以结构检查必须独立存在。

## 为什么用 AST 而不是正则

"只认赋值"用正则只能近似：docstring 里恰好写成 `LOCK_FILE_NAME = "workspace-guard.lock"`
形态的示例代码会被误报，而注释掉的真赋值又可能被漏掉。AST 只看真正的 `Assign` /
`AnnAssign` 节点，注释与字符串天然不在节点树里——判据与"赋值"一一对应。

## 检查边界（明写，别当全覆盖）

- 只查 `src/**/*.py`；测试目录与文档不在面内（它们本来就会提到这个字面量）；
- 只认**恰好等于** `workspace-guard.lock` 的字符串常量；`"workspace-guard.lock.bak"`
  这类是另一个名字，不算；
- 通过拼接/格式化造出的同值字符串（如 `f"{a}{b}"`）不在检查面内——它们没有"第二份
  字面量"，但仍依赖同一处的拼法。

## 红/绿怎么切换

* **P-117 前红**：`instance_guard.py` 与 `archive_bundler.py` 各有一份
  `WORKSPACE_GUARD_LOCK_FILE_NAME = "workspace-guard.lock"` ⇒ 检查命中两个文件。
* **P-117 后绿**：只有 `canvas/workspace_guard_paths.py` 命中。
* **把双份写回去立刻红**：在任一消费者里加回常量赋值，这个测试当场红并点名文件与行号。
"""

from __future__ import annotations

import ast
import tokenize
from pathlib import Path

from canvas import archive_bundler, workspace_guard_paths
from server import instance_guard

# 本文件位于 `<repo>/tests/server/`：parents[0]=server、
# parents[1]=tests、parents[2]=`仓库根`。
_SOURCE_SCAN_ROOT = Path(__file__).resolve().parents[2] / "src"

# 唯一定义处（相对 `src/` 的 POSIX 路径）——结构检查**只许**在这里命中。
_SINGLE_SOURCE_RELATIVE_PATH = "canvas/workspace_guard_paths.py"

# 判据字面量写死，不从 `workspace_guard_paths` import：从实现 import 等于让
# "两边一起改名"绕过检查（旧名残留就永远看不见）。检查前先断言共享值等于它，
# 保证这两者不会各自漂走。
_LOCK_FILE_LITERAL = "workspace-guard.lock"

# 旧常量名（P-117 收口前 `archive_bundler.py` 里那一份；是外部契约字面量，写死不 import）。
_RETIRED_LOCK_FILE_CONSTANT_NAME = "WORKSPACE_GUARD_LOCK_FILE_NAME"


def _lock_literal_assignments(source_path: Path) -> list[tuple[str, int]]:
    """返回该文件里"名字 = 'workspace-guard.lock'"形态的 `(名字, 行号)`。

    只看真正的赋值节点（`Assign` / `AnnAssign`）：注释与 docstring 不在节点树里，
    "只认赋值"因此是结构判据而不是文本巧合。
    """
    with tokenize.open(source_path) as stream:
        source_text = stream.read()
    tree = ast.parse(source_text, filename=str(source_path))
    assignments: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            targets = node.targets
            value = node.value
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
            value = node.value
        else:
            continue
        if not isinstance(value, ast.Constant) or value.value != _LOCK_FILE_LITERAL:
            continue
        for target in targets:
            if isinstance(target, ast.Name):
                assignments.append((target.id, node.lineno))
    return assignments


def _scan_lock_literal_assignments() -> dict[str, list[tuple[str, int]]]:
    """遍历 `src/**/*.py`：`相对路径 → [(常量名, 行号), ...]`（无命中的文件也在表里）。"""
    scan_result: dict[str, list[tuple[str, int]]] = {}
    for source_path in sorted(_SOURCE_SCAN_ROOT.rglob("*.py")):
        relative_posix = source_path.relative_to(_SOURCE_SCAN_ROOT).as_posix()
        scan_result[relative_posix] = _lock_literal_assignments(source_path)
    return scan_result


def test_锁路径常量与单一来源恒等() -> None:
    assert instance_guard.LOCK_DIR_NAME == workspace_guard_paths.LOCK_DIR_NAME
    assert instance_guard.LOCK_FILE_NAME == workspace_guard_paths.LOCK_FILE_NAME
    assert archive_bundler.EXPORT_RUNTIME_ONLY_SUBPATHS == (
        workspace_guard_paths.WORKSPACE_GUARD_LOCK_SUBPATHS
    )
    assert workspace_guard_paths.WORKSPACE_GUARD_LOCK_SUBPATH == (
        f"{workspace_guard_paths.LOCK_DIR_NAME}/{workspace_guard_paths.LOCK_FILE_NAME}"
    )
    assert set(workspace_guard_paths.WORKSPACE_GUARD_LOCK_SUBPATHS) == {
        f".stardust/{workspace_guard_paths.LOCK_FILE_NAME}",
    }


def test_锁文件字面量只允许出现在单一来源文件() -> None:
    # 判据字面量与真实共享值必须一致：共享值一改名，检查就成了空绿——旧名字仍有
    # 第二份也看不见。
    assert workspace_guard_paths.LOCK_FILE_NAME == _LOCK_FILE_LITERAL

    scan_result = _scan_lock_literal_assignments()

    # 检查面自检：唯一定义处必须在面内，且判据真的命中了它的赋值行——否则文件被挪走
    # 或 AST 判据失效时，下面那条"其余零命中"会变成空绿。
    single_source_hits = scan_result.get(_SINGLE_SOURCE_RELATIVE_PATH, [])
    assert single_source_hits, (
        f"扫描没在 src/{_SINGLE_SOURCE_RELATIVE_PATH} 里找到锁文件名的赋值；"
        "扫描面或判据失效（本件会空绿）"
    )

    duplicates = [
        f"{relative_posix}:{line_number}: {name} = {_LOCK_FILE_LITERAL!r}"
        for relative_posix, assignments in scan_result.items()
        if relative_posix != _SINGLE_SOURCE_RELATIVE_PATH
        for name, line_number in assignments
    ]
    assert duplicates == [], (
        "锁文件名的常量赋值出现在单一来源之外（双份复活）：\n"
        + "\n".join(duplicates)
        + f"\n唯一允许位置：src/{_SINGLE_SOURCE_RELATIVE_PATH}"
    )


def test_旧常量名不得残留在归档打包器() -> None:
    assert not hasattr(archive_bundler, _RETIRED_LOCK_FILE_CONSTANT_NAME), (
        "archive_bundler 里又出现了旧常量名 "
        f"{_RETIRED_LOCK_FILE_CONSTANT_NAME}——P-117 已把锁路径收口到 "
        "canvas/workspace_guard_paths.py；旧名残留会形成第二份来源"
    )
