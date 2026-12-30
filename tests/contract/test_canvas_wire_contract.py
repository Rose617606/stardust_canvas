# -*- coding: utf-8 -*-
"""画布线协议 · **前后端跨侧常量一致性检查**（B-5；e1）。

## 这条证明什么 / 不证明什么

**证明**（两侧都从自己的源码取值，这个文件不重复写任何**值**）：

1. **五根请求/响应头**：后端 `server.app` 的五个 `*_HEADER` 常量，与前端
   `web/src/canvas/constants.ts` 的 `export const … = "…";` **字符串相等**；
   并且两份源码里出现的 `x-stardust-*` 字面量**集合相等**（多一根、少一根都会红）。
2. **WebSocket 帧类型**：后端 `server.agent_gateway.CANVAS_UPDATED_FRAME_TYPE`
   与前端 `canvasSocket.ts` 的 `CANVAS_UPDATED_MESSAGE_TYPE` **字符串相等**。

**不证明**：这些常量在运行时**真的被用上**（谁发头、谁认帧）——那是客户端/网关
各自的测试（`canvasSocket.test.ts`、`tests/server/…`）与真机 spec 的活。这个文件只钉
"两侧声明一致"这一格：改一边、另一边不知道的洞。

## 为什么值得写

头名/帧类型是**用户手测永远看不见**的那一层：改错一侧，页面照样打开，只有某一种
操作才会撞上。两侧各写一份、又没有跨侧检查时，改一边全绿。这个文件把两侧的声明
放在同一组**头名—常量**配对里逐个比对，只比较字符串本身，不关心各自在运行时
怎么使用。

## 涉及的声明（引用以路径＋符号名为准）

- 前端：`web/src/canvas/constants.ts` 的 `WRITER_REVISION_HEADER` /
  `CANVAS_VERSION_HEADER` / `CANVAS_BASE_VERSION_HEADER` /
  `WORKSPACE_INSTANCE_HEADER` / `WORKSPACE_GENERATION_HEADER`；
  `web/src/canvas/canvasSocket.ts` 的 `CANVAS_UPDATED_MESSAGE_TYPE`。
- 后端：`src/server/app.py` 的同名五个常量；`src/server/agent_gateway.py` 的
  `CANVAS_UPDATED_FRAME_TYPE`。

## 咬合力

- **前端侧**：把 `WORKSPACE_GENERATION_HEADER` 的末字符 `n` 改成 `N` ⇒
  `test_headers_match` 红，错误消息里两侧的值只差末字符大小写。
- **后端侧**：把 `CANVAS_BASE_VERSION_HEADER` 的末字符 `n` 改成 `N` ⇒
  同一条红，错误消息里两侧的值只差末字符大小写。
- ★ 两次变异都加在真源上、验完即撤（这个文件本身不含变异动作，
  只读两侧源码并比较字符串）。
"""

from __future__ import annotations

import re
from pathlib import Path

from canvas.models import CHANGE_ORIGIN_GENERATION, CHANGE_ORIGIN_USER
from server.agent_gateway import (
    CANVAS_UPDATED_BUCKET_KEYS,
    CANVAS_UPDATED_CHANGE_ORIGIN_KEY,
    CANVAS_UPDATED_FRAME_TYPE,
    CANVAS_UPDATED_SEQUENCE_KEY,
    CANVAS_UPDATED_VERSION_KEY,
)
from server.app import (
    CANVAS_BASE_VERSION_HEADER,
    CANVAS_VERSION_HEADER,
    WORKSPACE_GENERATION_HEADER,
    WORKSPACE_INSTANCE_HEADER,
    WRITER_REVISION_HEADER,
)

_WEB_ROOT = Path(__file__).resolve().parents[2] / "web"
_FRONTEND_CONSTANTS = _WEB_ROOT / "src" / "canvas" / "constants.ts"
_FRONTEND_SOCKET = _WEB_ROOT / "src" / "canvas" / "canvasSocket.ts"

# 成对出现的**头名常量**（这是契约的键，不是值）。
_HEADER_PAIRS = (
    ("WRITER_REVISION_HEADER", WRITER_REVISION_HEADER),
    ("CANVAS_VERSION_HEADER", CANVAS_VERSION_HEADER),
    ("CANVAS_BASE_VERSION_HEADER", CANVAS_BASE_VERSION_HEADER),
    ("WORKSPACE_INSTANCE_HEADER", WORKSPACE_INSTANCE_HEADER),
    ("WORKSPACE_GENERATION_HEADER", WORKSPACE_GENERATION_HEADER),
)

# 头名的统一前缀（`x-stardust-*`；用于"集合相等"这条更宽的守卫）。
_HEADER_PREFIX = "x-stardust-"


def _frontend_constant(path: Path, name: str) -> str:
    """从 TS 源码抽 `export const <name> = "…";`。

    只认**声明形态**（不是子串搜索）：抽不到就抛 `AssertionError`，不静默跳过——
    否则常量改名后这个文件会"看起来还在比对"，实际什么都没比。
    """
    source = path.read_text(encoding="utf-8")
    match = re.search(rf'export const {name} = "(?P<value>[^"]+)";', source)
    if match is None:
        raise AssertionError(f"前端源码里找不到 `export const {name} = \"…\";`：{path}")
    return match.group("value")


def _frontend_headers(path: Path) -> set[str]:
    """前端源码里所有 `x-stardust-*` 字面量（含常量值与注释外的真实字符串）。"""
    return set(re.findall(rf'"(?P<header>{re.escape(_HEADER_PREFIX)}[^"]+)"', path.read_text(encoding="utf-8")))


def _backend_headers() -> set[str]:
    """后端五个常量里所有 `x-stardust-*` 值（从导入的真对象取，不重复写值）。"""
    return {value for _, value in _HEADER_PAIRS if value.startswith(_HEADER_PREFIX)}


def test_headers_match() -> None:
    """五根头：前端 `export const` 与后端常量字符串相等，且两份源码的集合相等。"""
    for name, backend_value in _HEADER_PAIRS:
        frontend_value = _frontend_constant(_FRONTEND_CONSTANTS, name)
        assert frontend_value == backend_value, (
            f"{name} 两侧不一致：前端 {frontend_value!r} ≠ 后端 {backend_value!r}"
        )

    # 集合相等比逐对更宽：任一侧**新增/删掉**一根头，这里也会红（逐对只能发现改名）。
    assert _frontend_headers(_FRONTEND_CONSTANTS) == _backend_headers(), (
        "两份源码的 x-stardust-* 头集合不一致："
        f"前端 {sorted(_frontend_headers(_FRONTEND_CONSTANTS))} ≠ 后端 {sorted(_backend_headers())}"
    )


def test_frame_type_matches() -> None:
    """WS 帧类型：前端常量与后端常量字符串相等。"""
    frontend_value = _frontend_constant(_FRONTEND_SOCKET, "CANVAS_UPDATED_MESSAGE_TYPE")
    assert frontend_value == CANVAS_UPDATED_FRAME_TYPE, (
        f"canvas_updated 帧类型两侧不一致：前端 {frontend_value!r} ≠ 后端 {CANVAS_UPDATED_FRAME_TYPE!r}"
    )


def test_incremental_bucket_keys_match() -> None:
    """★ 4-A：增量帧的**桶键名**与**序号键名**两侧字符串相等。

    这一层是"用户手测看不见"的：改名一侧，合并会把整帧当畸形丢弃（退回重取，功能
    "看起来还在"），而增量回填在脏页面上静默失效。前端是 `as const` 数组字面量，
    抽不到就抛（不静默跳过），与 `_frontend_constant` 同一条口径。
    """
    source = _FRONTEND_SOCKET.read_text(encoding="utf-8")
    match = re.search(
        r"export const CANVAS_UPDATED_BUCKET_KEYS = \[(?P<body>.*?)\] as const;",
        source,
        re.DOTALL,
    )
    assert match is not None, "前端源码里找不到 `export const CANVAS_UPDATED_BUCKET_KEYS = [ … ] as const;`"
    frontend_keys = tuple(re.findall(r'"([^"]+)"', match.group("body")))
    assert frontend_keys == CANVAS_UPDATED_BUCKET_KEYS, (
        f"增量桶键两侧不一致：前端 {frontend_keys!r} ≠ 后端 {CANVAS_UPDATED_BUCKET_KEYS!r}"
    )
    assert _frontend_constant(_FRONTEND_SOCKET, "CANVAS_UPDATED_SEQUENCE_KEY") == CANVAS_UPDATED_SEQUENCE_KEY


def test_incremental_version_key_matches() -> None:
    """★ P-258：增量帧的**版本键名**两侧字符串相等。

    帧带版本 ⇒ 接收侧合并后直接换发保存凭证；两侧键名漂了，版本会被静默忽略
    （退回"保存前刷新"那条慢路径——功能看似还在，但修复的主动腿失效，且没有任何红）。

    ⚠️ 已知残余（P-258 P2.5，暂不修）：`GET /api/canvas` 的
    `x-stardust-canvas-version` **只有版本、没有单调序号** ⇒ 一发 GET 在飞期间到达的帧版本
    与 GET 响应头的先后不可判（前端取"后到者"）。根治要给响应加单调 sequence；
    保存路径的同类竞态已用"发送前快照"挡住（`canvasClient.saveCanvas`）。
    """
    assert (
        _frontend_constant(_FRONTEND_SOCKET, "CANVAS_UPDATED_VERSION_KEY")
        == CANVAS_UPDATED_VERSION_KEY
    )


def test_incremental_change_origin_key_matches() -> None:
    """★ P-387：增量帧的**变更起因标记键名**两侧字符串相等。

    `changeOrigin` 区分"生成写入"与"用户操作写入"（同名帧上已有一个 `origin`，那是
    **写者** internal/mcp，不能混用）。两侧键名漂了 ⇒ 前端读不到标记 ⇒ 退回"缺失"
    档（不闪）：UX-14 会静默失效，且没有任何红。这个文件钉住这一格。
    """
    assert (
        _frontend_constant(_FRONTEND_SOCKET, "CANVAS_UPDATED_CHANGE_ORIGIN_KEY")
        == CANVAS_UPDATED_CHANGE_ORIGIN_KEY
    )
    # 值域也要比对：键名对了、值域漂了（比如一端写成 "generated"）⇒ 前端读到未知值
    # 当"缺失"（不闪），UX-14 静默失效、零红。
    assert (
        _frontend_constant(_FRONTEND_SOCKET, "CANVAS_CHANGE_ORIGIN_GENERATION")
        == CHANGE_ORIGIN_GENERATION
    )
    assert (
        _frontend_constant(_FRONTEND_SOCKET, "CANVAS_CHANGE_ORIGIN_USER")
        == CHANGE_ORIGIN_USER
    )
