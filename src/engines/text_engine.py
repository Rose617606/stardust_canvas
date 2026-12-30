r"""文本引擎（`canvas.group_execution.TextEngine` 的实现）——**明确的未实现**。

## 为什么它是"故意不做"，不是"还没做"

这一格的核心是一条**真的会出网的模型调用**。已定案（账 229）：**让模型出文本是调用方智能体
（Claude Code／Codex）自带的活，本仓不做。** 本仓不带模型凭据、也不该带 ⇒ 这条调用**不复制**。

于是本模块的全部职责只有一件：**把这件事说清楚**。它恒回失败：

```python
{"ok": False, "error": <那句话>, "error_code": "text-generation-unimplemented"}
```

**不静默、不假装成功、不调任何模型**（无网络、无凭据、无第三方 SDK——`tests/engines/test_text_engine.py`
有两层牙：源码 AST 不许 import 网络/模型模块，行为面把 `socket` 一造出来就炸）。

## 落了它之后：那一处 raise 就走到不了

`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.dispatch_text_node` 那处 `raise RuntimeError("Text generation engine is not wired")`
只在 `self.text_engine is None` 时走。生产接线（`server/app.py` 的 `_build_group_executor`）
接的就是本引擎 ⇒ **app 上这一格不会再被走到**；只有手工构造、故意不注入替身的地方才到得了。

## 契约从哪来

| 这一段 | 出处 |
|---|---|
| 契约 `async def generate_text(self, payload, signal) -> Any` | `src/canvas/group_execution.py` 的 `TextEngine` |
| 调用点：两个位置参，`signal` 恒 `None`（调用方没有中止信号）、`payload` 形状 | `src/canvas/group_execution.py` 的 `CanvasGroupExecutor.dispatch_text_node` |
| 出参失败形状与四键语义（`error` 是给人看的那句，`error_code` 只作诊断） | `src/canvas/group_execution.py` 的 `GenerateEngine`；`src/engines/comfyui_engine.py` 的 `_failure` 是同一形态 |
| 不实现 + 回失败（而不是静默 / 假装成功 / 真调模型） | 账 229 的定案 |
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any, Final

logger = logging.getLogger(__name__)


# ── 失败机器码（**诊断数据**，画布文案一律走 `error`）────────────────────
# 命名与 `comfyui_engine` 同一族（kebab-case）——两处将来要一起看日志。
ERROR_CODE_TEXT_GENERATION_UNIMPLEMENTED: Final = "text-generation-unimplemented"
ERROR_CODE_INVALID_PAYLOAD: Final = "invalid-payload"

# ★ 这句话是本引擎的**全部产出**：它要同时说清"谁做"与"本引擎不做"。
# 词是控制者给的（账 229），改它就是改定案，别顺手润色。
HOST_AGENT_JOB_STATEMENT: Final = (
    "文本生成由宿主智能体承担，本引擎不做：请在宿主智能体（Claude Code／Codex 等）里"
    "完成这一步——本仓不带模型凭据，也不调任何模型。"
)


def _failure(error: str, *, error_code: str) -> dict[str, Any]:
    """失败回表（形状照 `GenerateEngine` 的 docstring，`src/canvas/group_execution.py` 的 `GenerateEngine`）。

    **先记日志再回**（工程规范底线第 7 条）：这一层在画布上只剩一句文案，
    "是谁按下了不实现的那一格"得留在服务端日志里。

    不带 `user_message`、也不带 `failure_presentation`：
    - 本引擎没有更软的话要说，不给自己留一个能改画布口径的旋钮（同 `comfyui_engine._failure`）；
    - 这是**确定**的终态失败，不是"状态未知"——`error_status_from_presentation(None)` 落
      `error`（`src/canvas/group_execution.py` 的 `read_record`）。
    """
    logger.error("文本引擎失败：%s（error_code=%s）", error, error_code)
    return {"ok": False, "error": error, "error_code": error_code}


class HostAgentTextEngine:
    """`canvas.group_execution.TextEngine` 的实现：**把"这一步由调用方智能体做"说出来**。

    没有构造参数、没有协作件、没有开关——它不是"还没接上的引擎"，而是
    **本仓不做这一格的正式回答**（见模块 docstring 的定案）。
    """

    async def generate_text(
        self, payload: dict[str, Any], signal: Any = None
    ) -> dict[str, Any]:
        """恒回失败。`signal` 只是接住契约里的位置参（`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.dispatch_text_node` 传 `None`）。

        载荷还是**外部输入**（画布给的），所以坏载荷另给一个码——但两条路都不出网：
        本方法**一个 I/O 都不做**（纯函数），所以不需要线程池、也没有可中断的活儿。
        """
        if not isinstance(payload, Mapping):
            return _failure(
                f"文本生成载荷必须是对象，实际是 {type(payload).__name__}"
                "——载荷是外部输入，先校验再处理（工程规范底线第 6 条）。"
                + HOST_AGENT_JOB_STATEMENT,
                error_code=ERROR_CODE_INVALID_PAYLOAD,
            )
        return _failure(
            HOST_AGENT_JOB_STATEMENT, error_code=ERROR_CODE_TEXT_GENERATION_UNIMPLEMENTED
        )


__all__ = [
    "ERROR_CODE_INVALID_PAYLOAD",
    "ERROR_CODE_TEXT_GENERATION_UNIMPLEMENTED",
    "HOST_AGENT_JOB_STATEMENT",
    "HostAgentTextEngine",
]
