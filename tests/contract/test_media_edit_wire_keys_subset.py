"""媒体编辑族：**前端出口白名单**必须是**后端入口白名单**的子集（结构哨兵）。

## 为什么要有这一条

前后端各自维护一份字段表：

- 前端 `web/src/edit/mediaEditApi.ts` 的 `pickWireBody(body, <XXX>_KEYS)` —— 出口按它**过滤**；
- 后端 `src/server/routers/media_edit.py` 的 `<XXX>_FIELDS` —— 入口按它**拒收未知键**。

两边是**两套独立的名单**。只要前端多发一格而后端没加，请求就会被后端以
`property prompt should not exist` 之类的 400 打回来——**而且这不会让任何一侧的单元测试变红**：

- 前端测的是"`pickWireBody` 把这一格留下了"，它不知道后端收不收；
- 后端测的是"合法体被接受"，它不知道前端会发什么。

P-318 这一类缺口的形状是：扩图与对口型的 `prompt` 前端加了、后端没加，
真机请求体带字段、真后端 400。⇒ 这一条把"两边名单必须对得上"变成机器闸。

## 判据（第 20 条：写清"怎么红"）

对每一对 `<名>_KEYS`（前端）／`<名>_FIELDS`（后端）：

    set(前端 keys) ⊆ set(后端 fields)

- **红**：前端有、后端没有的键 ⇒ 消息里逐个列出键名（这就是会被 400 的那些键）。
- **不红**：后端多出来的键（后端可以接受前端暂不发的格，属正常）。

## 边界

- 只读源码文本，不 import 前端模块（TypeScript 跑不进 pytest）；
- 前端只认 `const <XXX>_KEYS = [ … ] as const;` 这一种形状（当前全仓就是这一种）；
  形状一变 ⇒ 解析不到 ⇒ **本条红**（防止"改了形状，闸静默失灵"）。
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_CLIENT = REPO_ROOT / "web/src/edit/mediaEditApi.ts"
BACKEND_ROUTER = REPO_ROOT / "src/server/routers/media_edit.py"

# (前端常量名, 后端常量名)。名字不同的那一对也在这里显式列出——
# 不靠"去掉后缀再猜"，猜错了会变成静默跳过。
KEYS_FIELDS_PAIRS: tuple[tuple[str, str], ...] = (
    ("REMOVE_BACKGROUND_KEYS", "REMOVE_BACKGROUND_FIELDS"),
    ("ERASE_KEYS", "ERASE_FIELDS"),
    ("ENHANCE_IMAGE_KEYS", "ENHANCE_IMAGE_FIELDS"),
    ("CONCATENATE_VIDEOS_KEYS", "CONCATENATE_FIELDS"),
    ("EMBED_AUDIO_KEYS", "EMBED_AUDIO_FIELDS"),
    ("EXTRACT_AUDIO_KEYS", "EXTRACT_AUDIO_FIELDS"),
    ("ASR_KEYS", "ASR_FIELDS"),
    ("ASR_MEDIAKIT_KEYS", "ASR_MEDIAKIT_FIELDS"),
    ("ASR_WHISPER_KEYS", "ASR_WHISPER_FIELDS"),
    ("LIP_SYNC_KEYS", "LIP_SYNC_FIELDS"),
    ("REDRAW_KEYS", "REDRAW_FIELDS"),
    ("OUTPAINT_KEYS", "OUTPAINT_FIELDS"),
    ("MOVE_OBJECT_KEYS", "MOVE_OBJECT_FIELDS"),
    ("LAYER_DECOMPOSE_KEYS", "LAYER_DECOMPOSE_FIELDS"),
    ("SUPER_RESOLUTION_KEYS", "SUPER_RESOLUTION_FIELDS"),
)

_QUOTED = re.compile(r'"([^"]+)"')


def _strip_line_comments(source: str, marker: str) -> str:
    """按行去掉注释，避免注释里的引号被当成字段名。

    Why 按行而不是正则整篇替换：本仓注释里出现过成对的反引号与括号，
    整篇正则很容易把字符串正文吃掉。按行处理最保守。
    """
    kept: list[str] = []
    for line in source.splitlines():
        index = line.find(marker)
        kept.append(line if index < 0 else line[:index])
    return "\n".join(kept)


def _frontend_keys(const_name: str, source: str) -> list[str] | None:
    """取 `const <名> = [ … ] as const;` 里的字符串；形状不对回 `None`。"""
    body = _strip_line_comments(source, "//")
    pattern = re.compile(
        r"const\s+" + re.escape(const_name) + r"\s*=\s*\[(.*?)\]\s*as\s+const\s*;",
        re.DOTALL,
    )
    match = pattern.search(body)
    if match is None:
        return None
    return _QUOTED.findall(match.group(1))


def _backend_fields(const_name: str, source: str) -> list[str] | None:
    """取 `<名>: Final[frozenset[str]] = frozenset({ … })` 里的字符串；形状不对回 `None`。"""
    body = _strip_line_comments(source, "#")
    pattern = re.compile(
        re.escape(const_name)
        + r"\s*:\s*Final\[frozenset\[str\]\]\s*=\s*frozenset\((.*?)\n\)",
        re.DOTALL,
    )
    match = pattern.search(body)
    if match is None:
        return None
    return _QUOTED.findall(match.group(1))


def test_前端出发的每一格后端都收() -> None:
    """前端能发出的键，后端白名单必须全收——否则真请求会被 400 打回。"""
    frontend_source = FRONTEND_CLIENT.read_text(encoding="utf-8")
    backend_source = BACKEND_ROUTER.read_text(encoding="utf-8")

    missing_shapes: list[str] = []
    overflow: list[tuple[str, list[str]]] = []

    for keys_name, fields_name in KEYS_FIELDS_PAIRS:
        keys = _frontend_keys(keys_name, frontend_source)
        fields = _backend_fields(fields_name, backend_source)
        if keys is None:
            missing_shapes.append(f"前端 {keys_name}（形状不是 `const … = [ … ] as const;`）")
            continue
        if fields is None:
            missing_shapes.append(f"后端 {fields_name}（形状不是 `… Final[frozenset[str]] = frozenset({{…}})`）")
            continue
        extra = sorted(set(keys) - set(fields))
        if extra:
            overflow.append((keys_name, extra))

    assert not missing_shapes, (
        "字段表形状变了，本条闸失去锚点——请先修解析，不许直接删对账：\n  "
        + "\n  ".join(missing_shapes)
    )
    assert not overflow, (
        "前端会发、后端白名单不收 ⇒ 真请求会被 400（`property … should not exist`）：\n"
        + "\n".join(
            f"  {keys_name} 多出：{extra}（对照后端 * _FIELDS）" for keys_name, extra in overflow
        )
    )
