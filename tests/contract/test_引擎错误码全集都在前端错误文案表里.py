"""后端失败码 ⊆ 前端文案/专用分支（结构哨兵：两桶＋豁免表）。

## 为什么分两桶

前端 `web/src/canvas/errorCopy.ts` 有两类消费面：

- **精确码**：`ENGINE_FAILURE_REASON_ENTRIES`（`buildCopyLookup` 的输入条目数组，
  `ENGINE_FAILURE_REASON_LOOKUP` 是其 Map 产物）是**精确键查表**。结构迁移
  （`405569013`）：旧 `ENGINE_FAILURE_REASON_BY_CODE = { … }` 对象字面量已改为
  entries 数组 + `buildCopyLookup`。后端新增普通 `ERROR_CODE_*` 而前端没补条目
  ⇒ 静默落回**英文**，用户又看到看不懂的东西。
- **前缀码**：引擎的 `ERROR_CODE_*_PREFIX` 是**前缀**（如
  `unsupported-backend:`，真实值是 `unsupported-backend:<backend>`）。
  **它不能进精确表**：`lookupCopy` 按整串查，`"unsupported-backend:"` 永远匹配不到
  `unsupported-backend:minimax`。前端为它立的是 marker 常量
  （`ENGINE_BACKEND_MISMATCH_MARKER`），按 message 子串认。

⇒ 两桶分开钉，才既不会漏普通码，也不会把前缀误塞进精确表。

## 扩扫：不止引擎

同一张前端表还接着另外两条失败面；只扫引擎会把它们漏掉：

- `src/canvas/media_editor.py` 的 `PRECONDITION_CODE_*`（本地轨前置四码：
  `runtime-not-running` / `model-missing` / `node-missing` / `acceleration-missing`，
  经 `media_edit` 路由 503 出网）；
- `src/server/routers/media_edit.py` 的 `LIP_SYNC_CLOUD_ONLY_CODE`
  （口型本地轨缺能力，500，前端按 code 走专用分支）。

### 豁免表：不该有文案的码不硬塞进精确表

- 四个前置码：`web/src/edit/mediaEditApi.ts` 的 `readFailure` 把后端
  `message`+`hint` **直接上屏**；`MediaEditPanel` 的 `failureReasonFromError` 对未**列入**
  的 code 也会回原 message（后端已是中文可行动句）。这两侧**不需要**再自备一份文案，
  否则动态模型名／节点名会丢失。
- `h3-aimdo-size-unsupported`（B2）：message 带动态值（duration／megapixels／画布档），
  静态前端表结构上不可承载；失败卡对未知码直显原 message，组跑边界落
  `TECHNICAL_FAILURE_COPY` 是既有设计。
- `LIP_SYNC_CLOUD_ONLY`：`web/src/edit/mediaEditOps.ts` 的
  `LIP_SYNC_CLOUD_ONLY_CODE` 让 `MediaEditPanel` 认出专用分支，用户句仍以响应体
  `message` 为唯一**依据**。

⇒ 这六码**列在** `EXEMPT_FROM_COPY_CODES`，**不进“必须有文案”桶**；但豁免码必须仍在
后端源码里存在，防止表变成“退役码收容所”。`LIP_SYNC_CLOUD_ONLY` 还额外钉前端
专用常量标记（值必须与后端同值）。

## 怎么红（第 20 条）

- **桶 A（精确码）**：以下三处的**普通码值**（名字不以 `_PREFIX` 结尾）必须 ⊆ 前端
  `ENGINE_FAILURE_REASON_ENTRIES` 每条 `["<code>", …]` 的首元素集合，或在
  `EXEMPT_FROM_COPY_CODES` 里：
  - `src/engines/comfyui_engine.py` 的 `ERROR_CODE_*`；
  - `src/canvas/media_editor.py` 的 `PRECONDITION_CODE_*`；
  - `src/server/routers/media_edit.py` 的 `LIP_SYNC_CLOUD_ONLY_CODE`。
  缺一个就红，**逐个**列出缺的码；豁免表里出现后端已不存在的码也红。
- **桶 B（前缀码）**：引擎侧名字以 `_PREFIX` 结尾的常量值，必须在前端
  `errorCopy.ts` 里以 `const <NAME> = "<prefix>";` 这种**常量初始化**出现。
  ★ **不许放宽成“文件里出现过”**：该文件注释里满是引擎码名，按子串判会假绿。
- **云限码专用标记**：`web/src/edit/mediaEditOps.ts` 必须有
  `const LIP_SYNC_CLOUD_ONLY_CODE = "<后端同值>";`；前端按 code 分支不能失去锚点。
- **形状硬闸**：任一侧解析不到（源码不是合法 Python／常量非字符串字面量／前端找不到
  `ENGINE_FAILURE_REASON_ENTRIES` 条目数组或 marker）⇒ 直接红并说明“形状变了、
  闸失去锚点”，不静默跳过。

## **取材**（只读源码文本，不 import 引擎、不起栈）

- 引擎：`src/engines/comfyui_engine.py` 的 `ERROR_CODE_*`；
- 编辑前置：`src/canvas/media_editor.py` 的 `PRECONDITION_CODE_*`；
- 口型云限：`src/server/routers/media_edit.py` 的 `LIP_SYNC_CLOUD_ONLY_CODE`；
- 前端：`web/src/canvas/errorCopy.ts` 的 `ENGINE_FAILURE_REASON_ENTRIES` 条目数组与
  `const … = "…"` 常量；`web/src/edit/mediaEditOps.ts` 的
  `LIP_SYNC_CLOUD_ONLY_CODE`。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENGINE_SOURCE = PROJECT_ROOT / "src/engines/comfyui_engine.py"
MEDIA_EDITOR_SOURCE = PROJECT_ROOT / "src/canvas/media_editor.py"
MEDIA_EDIT_ROUTER_SOURCE = PROJECT_ROOT / "src/server/routers/media_edit.py"
MEDIA_EDIT_OPS_SOURCE = PROJECT_ROOT / "web/src/edit/mediaEditOps.ts"
FRONTEND_SOURCE = PROJECT_ROOT / "web/src/canvas/errorCopy.ts"

ENGINE_CONSTANT_PREFIX = "ERROR_CODE_"
PRECONDITION_CONSTANT_PREFIX = "PRECONDITION_CODE_"
LIP_SYNC_CODE_CONSTANT = "LIP_SYNC_CLOUD_ONLY_CODE"
PREFIX_SUFFIX = "_PREFIX"
# 结构迁移（`405569013`）：精确码表从 `ENGINE_FAILURE_REASON_BY_CODE` 对象字面量
# 改为 `ENGINE_FAILURE_REASON_ENTRIES` 条目数组 + `buildCopyLookup`。
FRONTEND_ENTRIES_NAME = "ENGINE_FAILURE_REASON_ENTRIES"

# 前端明确不需要自备文案的码：后端 message/hint 本身就是用户句，或前端按 code
# 走专用分支。值必须仍在后端源码里（见 test_精确码全集... 的 stale 检查）。
EXEMPT_FROM_COPY_CODES: dict[str, str] = {
    "runtime-not-running": "MediaEditApiError.message 已是中文；readFailure 把 message+hint 上屏",
    "model-missing": "同上；模型名只能由后端 message 带出，不在前端另写一份",
    "node-missing": "同上；节点名只能由后端 message 带出，不在前端另写一份",
    # B2（`0008edaeb`）第 4 个前置码，与上面三码同族同路径：后端 message+hint 是
    # 中文可行动句，经 mediaEditApi.readFailure 直显；静态文案反而丢细节。
    "acceleration-missing": "同前置三码：后端 message+hint 中文可读，readFailure 直显，不在前端另写一份",
    # 动态值（duration/megapixels/画布档）静态前端表结构上不可承载；失败卡对未知码
    # 直显原 message，组跑边界落 TECHNICAL_FAILURE_COPY 是既有设计。
    "h3-aimdo-size-unsupported": "message 含动态尺寸档，静态表不可承载；失败卡未知码直显原 message",
    "LIP_SYNC_CLOUD_ONLY": "MediaEditPanel 按 LIP_SYNC_CLOUD_ONLY_CODE 走专用分支，用户句取响应 message",
}

_FRONTEND_ENTRIES_PATTERN = re.compile(
    r"const\s+"
    + re.escape(FRONTEND_ENTRIES_NAME)
    + r"\s*(?::[^=\n]*)?=\s*\[(.*?)\]\s*;",
    re.DOTALL,
)
# 条目二元组首元素：`["<code>", …]`；`\s*` 跨行，抗多行排版。
_FRONTEND_ENTRY_KEY = re.compile(r'\[\s*"([^"]+)"\s*,')
_FRONTEND_STRING_CONST = re.compile(
    r'^\s*(?:export\s+)?const\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*"([^"]*)"\s*;',
    re.MULTILINE,
)


class _ShapeError(AssertionError):
    """源码形状解析不到——与“真的漏码”分开报，避免把结构损坏当成内容缺失。"""


def _strip_ts_comments(source: str) -> str:
    """去掉 TS 的块注释与行注释，防止注释里的码名被当成真常量。

    Why 不能只按子串搜：`errorCopy.ts` 的注释里大量出现引擎码名与
    `unsupported-backend:`；按“文件里出现过”判会假绿。
    """
    without_blocks = re.sub(r"/\*.*?\*/", "", source, flags=re.DOTALL)
    kept: list[str] = []
    for line in without_blocks.splitlines():
        index = line.find("//")
        kept.append(line if index < 0 else line[:index])
    return "\n".join(kept)


def _module_string_constants(
    source: str,
    prefix: str,
    *,
    source_label: str,
) -> dict[str, str]:
    """按语法树取模块级、名字以 `prefix` 开头的字符串字面量常量。

    Why 用 AST 而不是正则：常量写成 `AnnAssign`（`Final`）或普通 `Assign` 两种，
    正则容易把注释/函数体里的同名文本误收进来。
    """
    try:
        tree = ast.parse(source)
    except SyntaxError as error:  # pragma: no cover - 源文件坏了 pytest 也跑不到这
        raise _ShapeError(f"{source_label} 不是合法 Python：{error}") from error

    constants: dict[str, str] = {}
    bad_shapes: list[str] = []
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
            if not target.id.startswith(prefix):
                continue
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                constants[target.id] = value.value
            else:
                bad_shapes.append(target.id)
    if bad_shapes:
        raise _ShapeError(
            f"{source_label} 这些常量不是字符串字面量，闸失去锚点："
            + ", ".join(sorted(bad_shapes))
        )
    if not constants:
        raise _ShapeError(
            f"{source_label} 一个 `{prefix}*` 字符串常量都没解析到，闸失去锚点"
        )
    return constants


def _engine_constants(source: str) -> tuple[dict[str, str], dict[str, str]]:
    """返回 (精确码, 前缀码)，键为常量名。"""
    constants = _module_string_constants(
        source, ENGINE_CONSTANT_PREFIX, source_label="引擎源码"
    )
    exact = {
        name: value
        for name, value in constants.items()
        if not name.endswith(PREFIX_SUFFIX)
    }
    prefixes = {
        name: value
        for name, value in constants.items()
        if name.endswith(PREFIX_SUFFIX)
    }
    return exact, prefixes


def _precondition_codes(source: str) -> dict[str, str]:
    """`src/canvas/media_editor.py` 的本地轨前置码。"""
    return _module_string_constants(
        source,
        PRECONDITION_CONSTANT_PREFIX,
        source_label="media_editor.py",
    )


def _lip_sync_code(source: str) -> str:
    """`src/server/routers/media_edit.py` 的口型云限码。"""
    constants = _module_string_constants(
        source,
        LIP_SYNC_CODE_CONSTANT,
        source_label="media_edit.py",
    )
    value = constants.get(LIP_SYNC_CODE_CONSTANT)
    if value is None:  # pragma: no cover - 形状闸已在 helper 内兜住
        raise _ShapeError(
            f"media_edit.py 找不到 `{LIP_SYNC_CODE_CONSTANT}`，闸失去锚点"
        )
    return value


def _frontend_entry_keys(source: str) -> set[str]:
    """取 `ENGINE_FAILURE_REASON_ENTRIES` 条目数组的键集合。

    结构迁移（`405569013`）：前端改为 entries 数组 + `buildCopyLookup`，
    旧 `ENGINE_FAILURE_REASON_BY_CODE` 对象字面量已不存在。只解析 `= [` 到
    `];` 的数组体内文本（抗多行）；先剥注释，防止注释里的码名被当成条目。
    """
    match = _FRONTEND_ENTRIES_PATTERN.search(source)
    if match is None:
        raise _ShapeError(
            f"前端找不到 `const {FRONTEND_ENTRIES_NAME}: … = [ … ];` 条目数组"
            "（结构迁移 `405569013`：entries 数组 + buildCopyLookup）——"
            "形状变了、闸失去锚点"
        )
    body = _strip_ts_comments(match.group(1))
    return set(_FRONTEND_ENTRY_KEY.findall(body))


def _frontend_string_constants(source: str) -> dict[str, str]:
    """取 `const <NAME> = "<value>";` 的常量初始化（去注释后）。"""
    matches = _FRONTEND_STRING_CONST.findall(_strip_ts_comments(source))
    if not matches:
        raise _ShapeError(
            "前端一个 `const <NAME> = \"…\";` 都没解析到，闸失去锚点"
        )
    return dict(matches)


def _backend_exact_codes() -> set[str]:
    """三处后端源码的普通码值全集（不含前缀码）。"""
    engine_exact, _engine_prefixes = _engine_constants(
        ENGINE_SOURCE.read_text(encoding="utf-8")
    )
    precondition_codes = _precondition_codes(
        MEDIA_EDITOR_SOURCE.read_text(encoding="utf-8")
    )
    lip_sync_code = _lip_sync_code(
        MEDIA_EDIT_ROUTER_SOURCE.read_text(encoding="utf-8")
    )
    return set(engine_exact.values()) | set(precondition_codes.values()) | {
        lip_sync_code
    }


def test_精确码全集都在前端错误文案表里() -> None:
    backend_codes = _backend_exact_codes()
    frontend_keys = _frontend_entry_keys(FRONTEND_SOURCE.read_text(encoding="utf-8"))
    exempt = set(EXEMPT_FROM_COPY_CODES)

    assert backend_codes, (
        "三处后端源码一个精确码都没解析到——形状变了，闸失去锚点"
    )
    assert frontend_keys, (
        f"前端 {FRONTEND_ENTRIES_NAME} 一个键都没解析到——形状变了，闸失去锚点"
    )

    stale = sorted(exempt - backend_codes)
    assert not stale, (
        "豁免表里有后端源码已不存在的码（退役码收容所，闸会假绿）：\n"
        + "\n".join(f"  - {code}" for code in stale)
    )

    missing = sorted(backend_codes - frontend_keys - exempt)
    assert not missing, (
        "后端有、前端文案表没有且未登记豁免的精确码"
        "（这些码会静默落回英文原话）：\n"
        + "\n".join(f"  - {code}" for code in missing)
    )


def test_前缀码在前端都有常量标记() -> None:
    _exact, prefixes = _engine_constants(
        ENGINE_SOURCE.read_text(encoding="utf-8")
    )
    frontend_constants = _frontend_string_constants(
        FRONTEND_SOURCE.read_text(encoding="utf-8")
    )

    assert prefixes, (
        "引擎侧一个 ERROR_CODE_*_PREFIX 都没解析到——形状变了，闸失去锚点"
    )

    marker_values = set(frontend_constants.values())
    missing = sorted(set(prefixes.values()) - marker_values)
    assert not missing, (
        "引擎有、前端没有常量标记的前缀码（这些前缀会静默落回英文原话）：\n"
        + "\n".join(f"  - {code}" for code in missing)
    )


def test_云限码在前端有专用常量标记() -> None:
    lip_sync_code = _lip_sync_code(
        MEDIA_EDIT_ROUTER_SOURCE.read_text(encoding="utf-8")
    )
    frontend_constants = _frontend_string_constants(
        MEDIA_EDIT_OPS_SOURCE.read_text(encoding="utf-8")
    )
    marker = frontend_constants.get(LIP_SYNC_CODE_CONSTANT)
    if marker is None:
        raise _ShapeError(
            f"前端找不到 `const {LIP_SYNC_CODE_CONSTANT} = \"…\";`，"
            "口型云限专用分支失去锚点"
        )

    assert marker == lip_sync_code, (
        "口型云限码两侧不同值，前端专用分支会认不出后端响应：\n"
        f"  - 后端 {LIP_SYNC_CODE_CONSTANT}: {lip_sync_code}\n"
        f"  - 前端 {LIP_SYNC_CODE_CONSTANT}: {marker}"
    )
