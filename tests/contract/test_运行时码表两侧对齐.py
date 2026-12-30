"""运行时码表：`manager.py` 的稳定码 ⊆ 前端 `RUNTIME_ERROR_CODE_MESSAGES`（哨兵）。

## 为什么要有这一条

后端 `src/comfyui_backend/manager.py` 的 `RuntimeManagerError.payload` 把 `code` 直接
出网；前端 `web/src/runtime/runtimeConstants.ts` 的 `RUNTIME_ERROR_CODE_MESSAGES` 按
`code` 给标题。两边各写一份码表——后端加一个新码而前端没跟，用户只会看到
`RUNTIME_ERROR_GENERIC`＋原码（不报错，但新码没有专门标题）。

## 扫什么、不扫什么

只扫 `manager.py` **自己写死/引用的稳定码**（静态可解析）：

- `RuntimeManagerError(...)` 的首参字符串字面量；
- `RuntimeManagerError(...)` 首参引用的模块级 `*_CODE` 常量（含从
  `comfyui_backend/runtime_paths.py` 导入的三枚）；
- `_RETRYABLE_CODES` 集合里的字面量；
- `LaunchError(...)` 的首参（P-260 的 `MODEL_PATHS_CONFIG_FAILED_CODE`）。
不扫运行时动态值（`start_result.kind` / `ready.kind` / 子错误对象的 `error.code`）——
它们不是 `manager.py` 里的静态码；另由各子模块自己的行为测试覆盖。

## 豁免：走通用标题的码

前端 `RuntimeEnvironmentPanel.tsx` 的 `ErrorCard`（`runtimeErrorCodeText`）对码表里没有的码
显示 `RUNTIME_ERROR_GENERIC`＋后端 `error.message`，不丢信息。以下码**先读源码确认**
属于“内部/诊断/兜底”一类，自备一句短文案不会比后端原句更有用，故列入豁免表：

- `current-pointer-invalid` / `data-dir-missing` / `manifest-missing` / `python-missing`：
  环境或状态诊断；message 是具体原因；
- `isolation-failed` / `spawn-failed` / `staging-exists` / `shutting-down`：运行时内部
  步骤失败/竞态，message 已带现场；
- `stop-failed`：停止失败，message 是“停止托管 ComfyUI 失败”；
- `runtime-failed`：manager 的兜底码，本来就没有专门文案；
- `model-paths-config-failed`（P-260）：message 是具体的 local-models.yaml 失败句，
  保留后端原句比另写一句泛化标题更准确。

豁免不是永久收容所：**豁免码必须仍在 manager.py 的静态码集合里**，否则红。

## 怎么红（第 20 条）

- 任一静态码既不在前端表、也不在豁免表 ⇒ 红并逐个点名（这些码会显示通用标题）；
- 豁免表里的码在后端已不存在 ⇒ 红（防收容所）；
- 形状硬闸：manager.py/runtime_paths.py 不是合法 Python、找不到
  `_RETRYABLE_CODES`、找不到任何 `RuntimeManagerError` 首参、前端找不到表 ⇒
  `_ShapeError` 直接红并说“闸失去锚点”。

## 只读

按源码文本/AST 解析，不 import 后端、不起服务。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MANAGER_SOURCE = PROJECT_ROOT / "src/comfyui_backend/manager.py"
RUNTIME_PATHS_SOURCE = PROJECT_ROOT / "src/comfyui_backend/runtime_paths.py"
FRONTEND_SOURCE = PROJECT_ROOT / "web/src/runtime/runtimeConstants.ts"

FRONTEND_TABLE_NAME = "RUNTIME_ERROR_CODE_MESSAGES"
RETRYABLE_CONSTANT = "_RETRYABLE_CODES"
ERROR_CALL_NAMES = frozenset({"RuntimeManagerError", "LaunchError"})
CODE_CONSTANT_SUFFIX = "_CODE"

# 这些码走 `RUNTIME_ERROR_GENERIC`＋后端 message；理由见模块头注。
GENERIC_TITLE_CODES: dict[str, str] = {
    "current-pointer-invalid": "状态指针诊断；message 是具体原因",
    "data-dir-missing": "运行时数据目录诊断；message 是具体原因",
    "manifest-missing": "后端清单诊断；message 是具体路径",
    "python-missing": "基础 Python 诊断；message 是具体路径",
    "isolation-failed": "隔离步骤失败；message 已带现场",
    "spawn-failed": "拉起子进程失败；message 已带现场",
    "staging-exists": "解压中转目录冲突；message 已带现场",
    "shutting-down": "管家关停竞态；message 已说明稍后重试",
    "stop-failed": "停止失败；message 是具体失败句",
    "runtime-failed": "manager 兜底码；没有专门文案",
    "model-paths-config-failed": "P-260：message 是 local-models.yaml 的具体失败句",
}

_FRONTEND_TABLE_PATTERN = re.compile(
    r"const\s+" + re.escape(FRONTEND_TABLE_NAME) + r"[^=]*=\s*\{(.*?)\n\};",
    re.DOTALL,
)
_FRONTEND_QUOTED_KEY = re.compile(r'^\s*"([^"]+)"\s*:', re.MULTILINE)


class _ShapeError(AssertionError):
    """源码形状解析不到——与“真的漏码”分开报。"""


def _module_constants(source: str, *, source_label: str) -> dict[str, str]:
    """模块级 `*_CODE` 字符串常量。"""
    try:
        tree = ast.parse(source)
    except SyntaxError as error:  # pragma: no cover - 源文件坏了 pytest 也跑不到这
        raise _ShapeError(f"{source_label} 不是合法 Python：{error}") from error
    constants: dict[str, str] = {}
    for node in tree.body:
        if not isinstance(node, ast.AnnAssign):
            continue
        target = node.target
        if not isinstance(target, ast.Name) or not target.id.endswith(CODE_CONSTANT_SUFFIX):
            continue
        if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            constants[target.id] = node.value.value
    if not constants:
        raise _ShapeError(f"{source_label} 一个 `*_CODE` 字符串常量都没解析到，闸失去锚点")
    return constants


def _imported_code_names(source: str) -> set[str]:
    """`from .runtime_paths import …` 里以 `_CODE` 结尾的名字。"""
    try:
        tree = ast.parse(source)
    except SyntaxError as error:  # pragma: no cover
        raise _ShapeError(f"manager.py 不是合法 Python：{error}") from error
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module == "runtime_paths":
            names.update(
                alias.name
                for alias in node.names
                if alias.name.endswith(CODE_CONSTANT_SUFFIX)
            )
    return names


def _retryable_codes(source: str) -> set[str]:
    """取 `_RETRYABLE_CODES = frozenset({...})` 里的字面量。"""
    try:
        tree = ast.parse(source)
    except SyntaxError as error:  # pragma: no cover
        raise _ShapeError(f"manager.py 不是合法 Python：{error}") from error
    for node in tree.body:
        if not isinstance(node, ast.AnnAssign):
            continue
        target = node.target
        if not isinstance(target, ast.Name) or target.id != RETRYABLE_CONSTANT:
            continue
        value = node.value
        if (
            isinstance(value, ast.Call)
            and isinstance(value.func, ast.Name)
            and value.func.id in {"frozenset", "set"}
            and value.args
            and isinstance(value.args[0], (ast.Set, ast.List, ast.Tuple))
        ):
            return {
                element.value
                for element in value.args[0].elts
                if isinstance(element, ast.Constant) and isinstance(element.value, str)
            }
    raise _ShapeError(f"找不到 `{RETRYABLE_CONSTANT}` 集合字面量，闸失去锚点")


def _error_call_codes(source: str, constants: dict[str, str]) -> set[str]:
    """取 `RuntimeManagerError(...)` / `LaunchError(...)` 首参的静态码。"""
    try:
        tree = ast.parse(source)
    except SyntaxError as error:  # pragma: no cover
        raise _ShapeError(f"manager.py 不是合法 Python：{error}") from error
    codes: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            continue
        if node.func.id not in ERROR_CALL_NAMES or not node.args:
            continue
        argument = node.args[0]
        if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
            codes.add(argument.value)
        elif isinstance(argument, ast.Name) and argument.id in constants:
            codes.add(constants[argument.id])
    if not codes:
        raise _ShapeError(
            "manager.py 找不到任何 `RuntimeManagerError`/`LaunchError` 静态首参，"
            "闸失去锚点"
        )
    return codes


def _frontend_table_keys(source: str) -> set[str]:
    match = _FRONTEND_TABLE_PATTERN.search(source)
    if match is None:
        raise _ShapeError(
            f"前端找不到 `const {FRONTEND_TABLE_NAME} = {{…}};`，闸失去锚点"
        )
    keys = set(_FRONTEND_QUOTED_KEY.findall(match.group(1)))
    if not keys:
        raise _ShapeError(f"前端 {FRONTEND_TABLE_NAME} 一个键都没解析到，闸失去锚点")
    return keys


def _backend_codes() -> set[str]:
    manager_source = MANAGER_SOURCE.read_text(encoding="utf-8")
    runtime_paths_source = RUNTIME_PATHS_SOURCE.read_text(encoding="utf-8")
    manager_constants = _module_constants(
        manager_source, source_label="manager.py"
    )
    runtime_path_constants = _module_constants(
        runtime_paths_source, source_label="runtime_paths.py"
    )
    imported_codes = {
        name: runtime_path_constants[name]
        for name in _imported_code_names(manager_source)
        if name in runtime_path_constants
    }
    all_constants = {**runtime_path_constants, **manager_constants, **imported_codes}
    return (
        _error_call_codes(manager_source, all_constants)
        | _retryable_codes(manager_source)
        | set(imported_codes.values())
    )


def test_manager静态码都在前端码表或通用标题豁免里() -> None:
    backend_codes = _backend_codes()
    frontend_keys = _frontend_table_keys(
        FRONTEND_SOURCE.read_text(encoding="utf-8")
    )
    exempt = set(GENERIC_TITLE_CODES)

    stale = sorted(exempt - backend_codes)
    assert not stale, (
        "通用标题豁免表里有 manager.py 已不存在的码（收容所，闸会假绿）：\n"
        + "\n".join(f"  - {code}" for code in stale)
    )

    missing = sorted(backend_codes - frontend_keys - exempt)
    assert not missing, (
        "manager.py 有、前端码表没有且未登记通用标题豁免的静态码"
        "（这些码会显示通用标题＋原码）：\n"
        + "\n".join(f"  - {code}" for code in missing)
    )
