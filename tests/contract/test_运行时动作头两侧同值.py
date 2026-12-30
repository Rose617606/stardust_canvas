"""运行时动作头：前端 `modelPackConstants.ts` 与后端 `comfyui_runtime.py` 同值（哨兵）。

## 为什么要有这一条

后端 `src/server/routers/comfyui_runtime.py` 的动作闸要求：

- `RUNTIME_ACTION_HEADER = "X-Stardust-Runtime-Action"`
- `RUNTIME_ACTION_VALUE = "1"`

前端有两处自己写了一份（**两处都要钉**，否则“发的是 A、钉的是 B”会骗过哨兵）：

- `web/src/modelPacks/modelPackConstants.ts`：
  `MODEL_PACK_ACTION_HEADER` / `MODEL_PACK_ACTION_HEADER_VALUE`；
- `web/src/modelPacks/modelDirectoryConstants.ts`：
  `MODEL_DIRECTORY_ACTION_HEADER` / `MODEL_DIRECTORY_ACTION_HEADER_VALUE`
  （★ 2026-10-28 实读：当前源码已**不再本地定义**这两枚，改为
  `modelDirectoryApi.ts` 从 `./modelPackConstants` 导入同一对；本件两种形态都钉：
  有本地常量就比同值，没有就验 API 确实导入共享对）。

任一侧改字面值，另一侧不会报错——请求直接 403，面板只看到“请求被拒绝”。
本件只钉这三处同值（或共享导入），不测 CORS/预检/请求发送路径。

## 怎么红（第 20 条）

- 从后端源码取 `RUNTIME_ACTION_HEADER` / `RUNTIME_ACTION_VALUE`，从前端两处源码分别
  取上面对应的两对常量；
- 头部名或值任一不同 ⇒ 红，消息里点名是**哪一处前端**、两侧符号与两侧值；
- 第二处若已改为共享导入：`modelDirectoryApi.ts` 必须同时导入
  `MODEL_PACK_ACTION_HEADER` 与 `MODEL_PACK_ACTION_HEADER_VALUE`，否则红；
- 形状硬闸：任一侧常量找不到、不是字符串字面量、前端一个
  `const/export const <NAME> = "…";` 都解析不到、共享导入只有半边 ⇒ `_ShapeError`
  直接红并说“闸失去锚点”。

## 只读

按源码文本/AST 解析，不 import 后端、不跑前端。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_SOURCE = PROJECT_ROOT / "src/server/routers/comfyui_runtime.py"
FRONTEND_SOURCE = PROJECT_ROOT / "web/src/modelPacks/modelPackConstants.ts"
FRONTEND_DIRECTORY_SOURCE = (
    PROJECT_ROOT / "web/src/modelPacks/modelDirectoryConstants.ts"
)
FRONTEND_DIRECTORY_API_SOURCE = (
    PROJECT_ROOT / "web/src/modelPacks/modelDirectoryApi.ts"
)

BACKEND_HEADER_CONSTANT = "RUNTIME_ACTION_HEADER"
BACKEND_VALUE_CONSTANT = "RUNTIME_ACTION_VALUE"
FRONTEND_HEADER_CONSTANT = "MODEL_PACK_ACTION_HEADER"
FRONTEND_VALUE_CONSTANT = "MODEL_PACK_ACTION_HEADER_VALUE"
FRONTEND_DIRECTORY_HEADER_CONSTANT = "MODEL_DIRECTORY_ACTION_HEADER"
FRONTEND_DIRECTORY_VALUE_CONSTANT = "MODEL_DIRECTORY_ACTION_HEADER_VALUE"

_FRONTEND_STRING_CONST = re.compile(
    r'^\s*(?:export\s+)?const\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*"([^"]*)"\s*;',
    re.MULTILINE,
)
_SHARED_IMPORT = re.compile(
    r'import\s*\{(.*?)\}\s*from\s*"\./modelPackConstants"',
    re.DOTALL,
)
_IMPORT_NAME = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")
_SHARED_USAGE = re.compile(
    r"\[\s*" + re.escape(FRONTEND_HEADER_CONSTANT) + r"\s*\]\s*:\s*"
    + re.escape(FRONTEND_VALUE_CONSTANT)
    + r"\b"
)


class _ShapeError(AssertionError):
    """源码形状解析不到——与“两侧值不一致”分开报。"""


def _python_constants(source: str) -> dict[str, str]:
    """取模块级字符串常量（`AnnAssign` / `Assign` 两种写法）。"""
    try:
        tree = ast.parse(source)
    except SyntaxError as error:  # pragma: no cover - 源文件坏了 pytest 也跑不到这
        raise _ShapeError(f"comfyui_runtime.py 不是合法 Python：{error}") from error
    constants: dict[str, str] = {}
    for node in tree.body:
        targets: list[ast.expr] = []
        value: ast.expr | None = None
        if isinstance(node, ast.AnnAssign):
            targets = [node.target]
            value = node.value
        elif isinstance(node, ast.Assign):
            targets = list(node.targets)
            value = node.value
        for target in targets:
            if not isinstance(target, ast.Name):
                continue
            if target.id not in {BACKEND_HEADER_CONSTANT, BACKEND_VALUE_CONSTANT}:
                continue
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                constants[target.id] = value.value
    missing = [
        name
        for name in (BACKEND_HEADER_CONSTANT, BACKEND_VALUE_CONSTANT)
        if name not in constants
    ]
    if missing:
        raise _ShapeError(
            "后端 comfyui_runtime.py 找不到字符串常量："
            + ", ".join(missing)
            + "；闸失去锚点"
        )
    return constants


def _strip_ts_comments(source: str) -> str:
    """去掉块注释/行注释，避免注释里的同名示例被当成常量。"""
    without_blocks = re.sub(r"/\*.*?\*/", "", source, flags=re.DOTALL)
    kept: list[str] = []
    for line in without_blocks.splitlines():
        index = line.find("//")
        kept.append(line if index < 0 else line[:index])
    return "\n".join(kept)


def _frontend_all_constants(source: str, *, source_label: str) -> dict[str, str]:
    matches = _FRONTEND_STRING_CONST.findall(_strip_ts_comments(source))
    if not matches:
        raise _ShapeError(
            f"前端 {source_label} 一个 `const <NAME> = \"…\";` 都没解析到，"
            "闸失去锚点"
        )
    return dict(matches)


def _frontend_constants(
    source: str,
    *,
    source_label: str,
    required: tuple[str, str],
) -> dict[str, str]:
    constants = _frontend_all_constants(source, source_label=source_label)
    missing = [name for name in required if name not in constants]
    if missing:
        raise _ShapeError(
            f"前端 {source_label} 找不到字符串常量："
            + ", ".join(missing)
            + "；闸失去锚点"
        )
    return constants


def _frontend_pairs(
    source: str,
    *,
    source_label: str,
    header_name: str,
    value_name: str,
) -> tuple[tuple[str, str], tuple[str, str]]:
    constants = _frontend_constants(
        source, source_label=source_label, required=(header_name, value_name)
    )
    return (
        (header_name, constants[header_name]),
        (value_name, constants[value_name]),
    )


def _frontend_optional_pairs(
    source: str,
    *,
    source_label: str,
    header_name: str,
    value_name: str,
) -> tuple[tuple[str, str], tuple[str, str]] | None:
    """有本地常量就返回一对；两枚都没有＝已改共享导入，返回 None；只缺一枚＝形状红。"""
    constants = _frontend_all_constants(source, source_label=source_label)
    present = [name for name in (header_name, value_name) if name in constants]
    if not present:
        return None
    if len(present) != 2:
        raise _ShapeError(
            f"前端 {source_label} 只定义了 {present[0]}，另一枚缺失；闸失去锚点"
        )
    return (
        (header_name, constants[header_name]),
        (value_name, constants[value_name]),
    )


def _assert_shared_import(source: str, *, source_label: str) -> None:
    """第二处前端常量已收编到 `modelPackConstants`：验 API 确实导入同一对。"""
    match = _SHARED_IMPORT.search(_strip_ts_comments(source))
    if match is None:
        raise _ShapeError(
            f"前端 {source_label} 找不到 `from \"./modelPackConstants\"` 的导入，"
            "闸失去锚点"
        )
    imported = set(_IMPORT_NAME.findall(match.group(1)))
    missing = [
        name
        for name in (FRONTEND_HEADER_CONSTANT, FRONTEND_VALUE_CONSTANT)
        if name not in imported
    ]
    if missing:
        raise _ShapeError(
            f"前端 {source_label} 从 modelPackConstants 导入时缺："
            + ", ".join(missing)
            + "；闸失去锚点"
        )
    if _SHARED_USAGE.search(_strip_ts_comments(source)) is None:
        raise _ShapeError(
            f"前端 {source_label} 没有把 `[MODEL_PACK_ACTION_HEADER]: "
            "MODEL_PACK_ACTION_HEADER_VALUE` 用在请求头，闸失去锚点"
        )


def test_动作头名字与值两侧同值() -> None:
    backend = _python_constants(BACKEND_SOURCE.read_text(encoding="utf-8"))
    backend_pairs = (
        (BACKEND_HEADER_CONSTANT, backend[BACKEND_HEADER_CONSTANT]),
        (BACKEND_VALUE_CONSTANT, backend[BACKEND_VALUE_CONSTANT]),
    )
    frontend_sources = [
        (
            "modelPackConstants.ts",
            _frontend_pairs(
                FRONTEND_SOURCE.read_text(encoding="utf-8"),
                source_label="modelPackConstants.ts",
                header_name=FRONTEND_HEADER_CONSTANT,
                value_name=FRONTEND_VALUE_CONSTANT,
            ),
        )
    ]
    directory_pairs = _frontend_optional_pairs(
        FRONTEND_DIRECTORY_SOURCE.read_text(encoding="utf-8"),
        source_label="modelDirectoryConstants.ts",
        header_name=FRONTEND_DIRECTORY_HEADER_CONSTANT,
        value_name=FRONTEND_DIRECTORY_VALUE_CONSTANT,
    )
    if directory_pairs is None:
        # 2026-10-28 实读：第二处已收编为共享导入；验 API 确实导入同一对。
        _assert_shared_import(
            FRONTEND_DIRECTORY_API_SOURCE.read_text(encoding="utf-8"),
            source_label="modelDirectoryApi.ts",
        )
    else:
        frontend_sources.append(("modelDirectoryConstants.ts", directory_pairs))

    mismatches: list[str] = []
    for source_label, frontend_pairs in frontend_sources:
        for (backend_name, backend_value), (
            frontend_name,
            frontend_value,
        ) in zip(backend_pairs, frontend_pairs):
            if backend_value != frontend_value:
                mismatches.append(
                    f"  - {source_label}: {backend_name}={backend_value!r} ≠ "
                    f"{frontend_name}={frontend_value!r}"
                )
    assert not mismatches, (
        "运行时动作头两侧不同值（前端请求会 403）：\n" + "\n".join(mismatches)
    )
