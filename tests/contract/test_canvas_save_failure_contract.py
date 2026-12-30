# -*- coding: utf-8 -*-
"""保存失败档（409／428）· **前后端契约对表**：后端、前端常量、真机 spec 替身三方一致。

## 这条证明什么 / 不证明什么

**证明**（三源对表，每一侧都从自己的源码读，不在本文件里写死业务码）：

1. **后端真发的码**（`server.app.map_error_to_http` 对真实异常类）：
   - `CanvasStaleVersionRejectedError` ⇒ **409 `CANVAS_STALE_VERSION_REJECTED`**
   - `CanvasDestructiveSaveRejectedError` ⇒ **409 `CANVAS_DESTRUCTIVE_SAVE_REJECTED`**
   - `CanvasWriterFenceRequiredError` ⇒ **428 `CANVAS_WRITER_FENCE_REQUIRED`**
2. **前端真正认的码**（`web/src/canvas/saveQueue.ts` 的导出常量）：
   `CANVAS_STALE_VERSION_REJECTED_CODE`／`CANVAS_DESTRUCTIVE_SAVE_REJECTED_CODE`
   —— 与后端上面两条 **字符串相等**；且 **428 的码不在它们的冲突集合里**（否则 428 会被误判成冲突）。
3. **真机 spec 的替身档**（`web/e2e/canvas-save-failure.spec.ts` 里 `fulfill` 的码与状态）：
   与后端、与前端常量 **三方完全一致** —— spec 是**用替身**模拟服务端，它的替身若与真服务端
   漂了，那条真机测试验的就不是产品行为。

**不证明**：UI 收到码之后的分档行为（横幅文案／有没有「重新加载」）——那是
`canvas-save-failure.spec.ts` 自己的活（刀A／刀B 在里面）。

## 为什么要它（背景）

`canvas-save-failure.spec.ts` 用 `page.route` **直接 fulfill 409／428** ⇒ 它只证
"UI 收到这个码会怎样"，**不证"服务端真会发这个码"**。两侧之间原来**没有任何东西对表**；
`saveQueue.ts` 里那两个常量与 `app.py` 里那两个字符串各写各的，改一侧另一侧全绿。

## 双侧反证刀（判据：改任一侧 ⇒ 本测试红）

- 改**后端** `map_error_to_http` 的码／状态 ⇒ 本文件红；
- 改**前端** `saveQueue.ts` 的常量 ⇒ 本文件红；
- 改 **spec 替身** 的码 ⇒ 本文件红。
（先红后绿的证据：本文件**存在之前**，同样改后端，`pytest tests/contract` 全绿——跨侧没牙。）
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

_WEB_ROOT = Path(__file__).resolve().parents[2] / "web"
_SAVE_QUEUE = _WEB_ROOT / "src" / "canvas" / "saveQueue.ts"
_SAVE_FAILURE_SPEC = _WEB_ROOT / "e2e" / "canvas-save-failure.spec.ts"


def _frontend_code(name: str) -> str:
    """从 `saveQueue.ts` 源码抽 `export const <name> = "…";` —— 只认声明形态（不是子串搜索）。"""
    source = _SAVE_QUEUE.read_text(encoding="utf-8")
    match = re.search(rf'export const {name} = "(?P<value>[^"]+)";', source)
    assert match is not None, (
        f"`web/src/canvas/saveQueue.ts` 里找不到 `export const {name} = \"…\";`"
        "——删了/改名了 ⇒ 这份契约失锚（不是跳过）"
    )
    return match.group("value")


def _spec_fixture(name: str) -> str:
    """从真机 spec 抽它替身用的码：`const <name> = "…";`。"""
    source = _SAVE_FAILURE_SPEC.read_text(encoding="utf-8")
    match = re.search(rf'const {name} = "(?P<value>[^"]+)";', source)
    assert match is not None, (
        f"`web/e2e/canvas-save-failure.spec.ts` 里找不到 `const {name} = \"…\";`"
        "——spec 的替身档改名/删了 ⇒ 三方对表缺一角"
    )
    return match.group("value")


def _spec_fulfill_status(code_name: str) -> int:
    """真机 spec 给某个替身码配的 HTTP 状态：`interceptSave(page, <status>, { code: <NAME> … }`。"""
    source = _SAVE_FAILURE_SPEC.read_text(encoding="utf-8")
    match = re.search(
        rf"interceptSave\(\s*page\s*,\s*(?P<status>\d{{3}})\s*,\s*\{{\s*code:\s*{code_name}\b",
        source,
    )
    assert match is not None, (
        f"spec 里找不到 `interceptSave(page, <status>, {{ code: {code_name} …` 这一发"
        "——替身与状态的配对没了，这条契约就少一条腿"
    )
    return int(match.group("status"))


def _backend_pair(error: BaseException) -> tuple[int, str]:
    """后端**真函数**：`server.app.map_error_to_http`（映射即事实，不抄一张表）。"""
    source_root = str(Path(__file__).resolve().parents[2] / "src")
    if source_root not in sys.path:
        sys.path.insert(0, source_root)
    from server.app import map_error_to_http

    return map_error_to_http(error)


def test_保存冲突两码_前后端与spec三方逐字相等且状态409() -> None:
    from canvas.errors import (
        CanvasDestructiveSaveRejectedError,
        CanvasStaleVersionRejectedError,
    )

    stale_status, stale_code = _backend_pair(
        CanvasStaleVersionRejectedError(
            reason="stale_version", provided_version="v-old", expected_version="v-new"
        )
    )
    destructive_status, destructive_code = _backend_pair(
        CanvasDestructiveSaveRejectedError(
            current_count=2,
            incoming_count=1,
            missing_node_ids=[],
            missing_edge_ids=[],
            reason="missing_deletion_evidence",
        )
    )

    assert stale_status == 409, f"陈旧凭证应 409，实测 {stale_status}"
    assert destructive_status == 409, f"破坏性保存应 409，实测 {destructive_status}"
    assert _frontend_code("CANVAS_STALE_VERSION_REJECTED_CODE") == stale_code, (
        "前端 `CANVAS_STALE_VERSION_REJECTED_CODE` 与后端真发的码不相等 —— "
        "改一侧另一侧会全绿，冲突分档就此失联"
    )
    assert _frontend_code("CANVAS_DESTRUCTIVE_SAVE_REJECTED_CODE") == destructive_code, (
        "前端 `CANVAS_DESTRUCTIVE_SAVE_REJECTED_CODE` 与后端真发的码不相等"
    )
    assert _spec_fixture("STALE_CODE") == stale_code, (
        "真机 spec 的替身码 `STALE_CODE` 与后端真发的码不相等 —— 替身与真服务端漂了"
    )
    # ★ 跨侧对状态：spec 给替身配的状态 与 后端真函数给的状态 相等（不是对着字面量比）。
    assert _spec_fulfill_status("STALE_CODE") == stale_status


def test_写者栅栏428_后端真发且前端不当冲突_spec替身同码同状态() -> None:
    from canvas.errors import CanvasWriterFenceRequiredError

    fence_status, fence_code = _backend_pair(CanvasWriterFenceRequiredError())

    assert fence_status == 428, f"写者栅栏应 428，实测 {fence_status}"
    assert _spec_fixture("FENCE_CODE") == fence_code, (
        "真机 spec 的替身码 `FENCE_CODE` 与后端真发的码不相等"
    )
    # 428 的码**不许**出现在前端的"冲突集合"里：那两个常量是 409 那两条的词汇。
    conflict_codes = {
        _frontend_code("CANVAS_STALE_VERSION_REJECTED_CODE"),
        _frontend_code("CANVAS_DESTRUCTIVE_SAVE_REJECTED_CODE"),
    }
    assert fence_code not in conflict_codes, (
        "428 写者栅栏的码混进了前端冲突集合 —— UI 会把'缺写者身份'误判成'冲突'，"
        "出「重新加载」错误出口（真机 spec 的 428 用例会红）"
    )
    # ★ 跨侧对状态：spec 给替身配的状态 与 后端真函数给的状态 相等。
    assert _spec_fulfill_status("FENCE_CODE") == fence_status
