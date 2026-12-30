"""画布节点附件帧键：前端发的 ⊆ 后端认的（跨侧契约哨兵）。

## 为什么要有这一条

P-320 的聊天帧带 `canvas_node_attachments`。前端 `web/src/chat/canvasChatContext.ts`
自己声明 `CanvasNodeAttachment`，后端 `src/server/agent_gateway.py` 的
`_read_canvas_node_attachment` 自己按白名单收字段——**两处各写一份**。

任一侧先加/改名一个键，另一侧不会报错，只会静默丢掉那个字段：前端以为发了，
注入正文里却没有。这里只钉键集合，不测值、不测注入格式。

## 怎么红（第 20 条）

- 后端出处：`src/server/agent_gateway.py` 的 `CANVAS_INTENT_OPTIONAL_FIELDS`
  （可选键）＋ `_read_canvas_node_attachment` 里 `fields` 字典字面量的键（必填键）；
- 前端出处：`web/src/chat/canvasChatContext.ts` 的
  `export interface CanvasNodeAttachment` 字段名；
- 判据：**前端键集合 ⊆ 后端认的键集合**；多出的键逐个点名（这些就是会被后端
  静默丢掉的字段）。
- 形状硬闸：任一侧解析不到（后端常量不是字面量、函数里找不到 `fields` 字典、
  前端找不到 interface 或字段为空）⇒ 红并说“闸失去锚点”，不静默跳过。

## 只读

按源码文本/AST 解析，不 import 后端、不起服务、不跑前端。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_SOURCE = PROJECT_ROOT / "src/server/agent_gateway.py"
FRONTEND_SOURCE = PROJECT_ROOT / "web/src/chat/canvasChatContext.ts"

OPTIONAL_FIELDS_CONSTANT = "CANVAS_INTENT_OPTIONAL_FIELDS"
READ_ATTACHMENT_FUNCTION = "_read_canvas_node_attachment"
FRONTEND_INTERFACE = "CanvasNodeAttachment"

_INTERFACE_PATTERN = re.compile(
    r"export\s+interface\s+" + re.escape(FRONTEND_INTERFACE) + r"\s*\{(.*?)\n\}",
    re.DOTALL,
)
_INTERFACE_FIELD = re.compile(
    r"^\s*(?:readonly\s+)?([A-Za-z_$][A-Za-z0-9_$]*)\??\s*:",
    re.MULTILINE,
)


class _ShapeError(AssertionError):
    """源码形状解析不到——与“真的漏键”分开报。"""


def _parse_backend(source: str) -> tuple[set[str], set[str]]:
    """返回 (必填键, 可选键)；任一形状缺失都 raise _ShapeError。"""
    try:
        tree = ast.parse(source)
    except SyntaxError as error:  # pragma: no cover - 源文件坏了 pytest 也跑不到这
        raise _ShapeError(f"agent_gateway.py 不是合法 Python：{error}") from error

    optional: set[str] = set()
    for node in tree.body:
        if not isinstance(node, ast.AnnAssign):
            continue
        target = node.target
        if not isinstance(target, ast.Name) or target.id != OPTIONAL_FIELDS_CONSTANT:
            continue
        if node.value is None:
            raise _ShapeError(
                f"`{OPTIONAL_FIELDS_CONSTANT}` 没有值，闸失去锚点"
            )
        try:
            value = ast.literal_eval(node.value)
        except (ValueError, SyntaxError) as error:
            raise _ShapeError(
                f"`{OPTIONAL_FIELDS_CONSTANT}` 不是可解析的字面量，闸失去锚点：{error}"
            ) from error
        if not isinstance(value, (tuple, list)):
            raise _ShapeError(
                f"`{OPTIONAL_FIELDS_CONSTANT}` 不是元组/列表，闸失去锚点"
            )
        for item in value:
            if (
                not isinstance(item, (tuple, list))
                or not item
                or not isinstance(item[0], str)
            ):
                raise _ShapeError(
                    f"`{OPTIONAL_FIELDS_CONSTANT}` 的条目不是 (键, 标签)，闸失去锚点"
                )
            optional.add(item[0])

    if not optional:
        raise _ShapeError(
            f"找不到 `{OPTIONAL_FIELDS_CONSTANT}` 或它一个键都没有，闸失去锚点"
        )

    required: set[str] = set()
    function_found = False
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef) or node.name != READ_ATTACHMENT_FUNCTION:
            continue
        function_found = True
        for inner in ast.walk(node):
            if not isinstance(inner, ast.AnnAssign):
                continue
            target = inner.target
            if not isinstance(target, ast.Name) or target.id != "fields":
                continue
            if not isinstance(inner.value, ast.Dict):
                continue
            for key in inner.value.keys:
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    required.add(key.value)

    if not function_found:
        raise _ShapeError(
            f"找不到后端函数 `{READ_ATTACHMENT_FUNCTION}`，闸失去锚点"
        )
    if not required:
        raise _ShapeError(
            f"`{READ_ATTACHMENT_FUNCTION}` 里找不到 `fields = {{...}}` 字典字面量，"
            "闸失去锚点"
        )
    return required, optional


def _parse_frontend(source: str) -> set[str]:
    """取 `export interface CanvasNodeAttachment { ... }` 的字段名。"""
    match = _INTERFACE_PATTERN.search(source)
    if match is None:
        raise _ShapeError(
            f"前端找不到 `export interface {FRONTEND_INTERFACE} {{...}}`，闸失去锚点"
        )
    fields = set(_INTERFACE_FIELD.findall(match.group(1)))
    if not fields:
        raise _ShapeError(
            f"前端 `{FRONTEND_INTERFACE}` 一个字段都没解析到，闸失去锚点"
        )
    return fields


def test_前端画布节点附件键都在后端识别集里() -> None:
    required, optional = _parse_backend(BACKEND_SOURCE.read_text(encoding="utf-8"))
    frontend = _parse_frontend(FRONTEND_SOURCE.read_text(encoding="utf-8"))
    backend = required | optional

    missing = sorted(frontend - backend)
    assert not missing, (
        "前端会发、后端 `_read_canvas_node_attachment` 不认的键"
        "（这些字段会被静默丢掉）：\n"
        + "\n".join(f"  - {field}" for field in missing)
    )
