"""文本卡默认尺寸：后端 `node_size.py` 与前端 `canvas/constants.ts` 同为 400×600（哨兵）。

## 为什么要有这一条

用户 2026-10-28 拍板：文本卡默认尺寸 **400×600**（落位 footprint）。
**历史值是 350×500**——证据/parity fixture 仍保留 350×500，不要把 fixture 改掉；
这是一次**有意的产品偏离**：默认尺寸由产品拍板。

后端 `src/canvas/node_size.py` 的 `TEXT_CARD_DEFAULT_SIZE` 与前端
`web/src/canvas/constants.ts` 的 `NODE_DEFAULT_SIZE_BY_TYPE.text` 各写一份字面值。
任一侧改回 350×500 或改成别的数，另一侧不会报错——落位 footprint 会两套口径。

## 怎么红（第 20 条）

- 后端 `TEXT_CARD_DEFAULT_SIZE` 必须是 `{"width": 400, "height": 600}`；
- 前端 `NODE_DEFAULT_SIZE_BY_TYPE.text` 必须是 `{ width: 400, height: 600 }`；
- 任一侧不是 400×600、或两侧不相等 ⇒ 红，消息同时点名两侧符号与两侧值。
- 形状硬闸：后端常量找不到/不是字面量字典/缺 width/height；前端找不到
  `NODE_DEFAULT_SIZE_BY_TYPE` 或其中 `text` 档 ⇒ `_ShapeError` 直接红并说
  “闸失去锚点”。

## 只读

按源码文本/AST 解析，不 import 后端、不跑前端。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_SOURCE = PROJECT_ROOT / "src/canvas/node_size.py"
FRONTEND_SOURCE = PROJECT_ROOT / "web/src/canvas/constants.ts"

BACKEND_CONSTANT = "TEXT_CARD_DEFAULT_SIZE"
FRONTEND_CONSTANT = "NODE_DEFAULT_SIZE_BY_TYPE"
DECIDED_TEXT_SIZE = (400, 600)  # 用户 2026-10-28 拍板；历史值是 350×500。

_FRONTEND_OBJECT_PATTERN = re.compile(
    r"(?:export\s+)?const\s+" + re.escape(FRONTEND_CONSTANT) + r"[^=]*=\s*\{(.*?)\n\};",
    re.DOTALL,
)
_FRONTEND_TEXT_SIZE = re.compile(
    r"\btext\s*:\s*\{\s*width\s*:\s*(\d+)\s*,\s*height\s*:\s*(\d+)\s*\}",
    re.DOTALL,
)


class _ShapeError(AssertionError):
    """源码形状解析不到——与“值不对”分开报。"""


def _strip_ts_comments(source: str) -> str:
    without_blocks = re.sub(r"/\*.*?\*/", "", source, flags=re.DOTALL)
    kept: list[str] = []
    for line in without_blocks.splitlines():
        index = line.find("//")
        kept.append(line if index < 0 else line[:index])
    return "\n".join(kept)


def _backend_text_size(source: str) -> tuple[int, int]:
    try:
        tree = ast.parse(source)
    except SyntaxError as error:  # pragma: no cover - 源文件坏了 pytest 也跑不到这
        raise _ShapeError(f"node_size.py 不是合法 Python：{error}") from error
    for node in tree.body:
        if not isinstance(node, ast.AnnAssign):
            continue
        target = node.target
        if not isinstance(target, ast.Name) or target.id != BACKEND_CONSTANT:
            continue
        if node.value is None:
            break
        try:
            value = ast.literal_eval(node.value)
        except (ValueError, SyntaxError) as error:
            raise _ShapeError(
                f"`{BACKEND_CONSTANT}` 不是可解析的字典字面量，闸失去锚点：{error}"
            ) from error
        if not isinstance(value, dict):
            raise _ShapeError(
                f"`{BACKEND_CONSTANT}` 不是字典字面量，闸失去锚点"
            )
        width = value.get("width")
        height = value.get("height")
        if not isinstance(width, int) or not isinstance(height, int):
            raise _ShapeError(
                f"`{BACKEND_CONSTANT}` 缺整数 width/height，闸失去锚点"
            )
        return width, height
    raise _ShapeError(
        f"后端 node_size.py 找不到 `{BACKEND_CONSTANT}` 字典，闸失去锚点"
    )


def _frontend_text_size(source: str) -> tuple[int, int]:
    match = _FRONTEND_OBJECT_PATTERN.search(_strip_ts_comments(source))
    if match is None:
        raise _ShapeError(
            f"前端 constants.ts 找不到 `{FRONTEND_CONSTANT}` 对象，闸失去锚点"
        )
    text_match = _FRONTEND_TEXT_SIZE.search(match.group(1))
    if text_match is None:
        raise _ShapeError(
            f"前端 `{FRONTEND_CONSTANT}` 里找不到 `text: {{ width, height }}`，"
            "闸失去锚点"
        )
    return int(text_match.group(1)), int(text_match.group(2))


def test_文本卡默认尺寸两侧都是拍板的400x600() -> None:
    backend = _backend_text_size(BACKEND_SOURCE.read_text(encoding="utf-8"))
    frontend = _frontend_text_size(FRONTEND_SOURCE.read_text(encoding="utf-8"))

    problems: list[str] = []
    if backend != DECIDED_TEXT_SIZE:
        problems.append(
            f"  - 后端 {BACKEND_CONSTANT}={backend!r} ≠ 拍板 {DECIDED_TEXT_SIZE!r}"
        )
    if frontend != DECIDED_TEXT_SIZE:
        problems.append(
            f"  - 前端 {FRONTEND_CONSTANT}.text={frontend!r} ≠ 拍板 {DECIDED_TEXT_SIZE!r}"
        )
    if backend != frontend:
        problems.append(
            f"  - 两侧不同值：{BACKEND_CONSTANT}={backend!r} vs "
            f"{FRONTEND_CONSTANT}.text={frontend!r}"
        )
    assert not problems, (
        "文本卡默认尺寸不是用户拍板的 400×600（历史值 350×500 只保留在 fixture）：\n"
        + "\n".join(problems)
    )
