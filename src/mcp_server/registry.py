r"""工具注册表：名字 → (schema, 处理函数)，以及**结果的形状**。

## 两件事，一处定义

1. **注册**：`ToolRegistry.register(spec, handler)`。**37 件**各注册一次（36 件
   业务工具 ＋ 1 件自造面 `read_manual`）；本模块不碰具体装配——这正是"底座"的
   意思（`register_all_tools` 里加调用即可）。
2. **结果形状**：成功与失败两种（形状如下表）：

   | | `content` | `structuredContent` | `isError` |
   |---|---|---|---|
   | 成功 | `[{type:"text", text: <紧凑 JSON>}]` | 同一个对象 | 不设 |
   | 失败 | `[{type:"text", text: "Error: <message>"}]` | 不设 | `true` |

   **`isError` 而不是抛异常**：抛出去就是协议级错误，会话断了，agent 只看到传输层
   异常、看不到"为什么"（`errors.py` 的 Why）。各工具的处理函数**每一个**都会把
   异常翻成结果（`try/catch` 一族）。失败文本的**前缀三种各有各的样子**
   （`Error: ` / 紧凑 JSON / 裸消息），分别由 `error_result` / `_tool_error`
   （ComfyUI 工具模块）/ `plain_error_result` 与 `generation_error_result` 造
   ——**别合并成一个**（三种前缀分别对应三类工具）。

## 谁负责把异常翻成文案

`ToolRegistry.call` —— **一处**。各处理函数只管干活、抛语义异常
（`CanvasRouteError` / `CanvasServerUnreachableError` / `CanvasResponseShapeError`），
不各自拼文案（各拼各的迟早漂成九种形状）。

未预期的异常（本包自己的 bug）同样落到 `isError`，但**先记一条 error 日志**：
"不崩会话"不等于"吞掉"（工程规范第 7 条），日志里有完整 traceback。

## 两样防呆挂在这里（`loop_guard.py` / `confirm_gate.py`）

`call` 是**唯一入口**，也是全包**唯一**能"在 handler 执行前拦住"的点（`server.py` 的
`on_call_tool` 是纯转发）。次序因此定死：
**校验之后 ⇒ `LoopGuard.check` ⇒ `ConfirmGate.check` ⇒ handler ⇒ `LoopGuard.record`**。
三个性质由这个位置直接给出（`loop_guard.py` / `confirm_gate.py` 模块头各有完整的一段）：

- 拦下 = handler **真没跑**（没花钱、没落盘）；
- 防死循环的票只算**真跑过**的——被校验挡下的、被拦下的都不进账；
- **两样的先后是有意的**：防死循环在前（它**不需要人**、判据也现成）⇒ 一条会被直接拒的
  重复调用**不会白弹一张卡**问人（人批了也白批）。被它拦下的那几趟**不建确认票**。

确认门那一格还会把 `InputRequiredResult`（人还没答）**直接回给客户端**、handler 不跑 ——
它是 `call` 的第二种正常返回值（不是失败），形状见 `confirm_gate.py` 模块头。
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from mcp import types

from mcp_server.confirm_gate import ConfirmGate, ConfirmRejection
from mcp_server.errors import (
    CanvasResponseShapeError,
    CanvasRouteError,
    CanvasServerUnreachableError,
    ERROR_PREFIX,
)
from mcp_server.loop_guard import LoopGuard
from mcp_server.validation import validate_arguments

logger = logging.getLogger(__name__)

# 工具处理函数的签名：收**原始** arguments（已过 schema 校验），回一个结果。
ToolHandler = Callable[[Mapping[str, Any]], Awaitable[types.CallToolResult]]

# 本服务器名（客户端在 `initialize` 的 serverInfo 里看到它）。
SERVER_NAME: Final = "stardust-canvas"
SERVER_TITLE: Final = "Stardust Canvas"


@dataclass(frozen=True)
class ToolSpec:
    """一个工具的**声明面**（名字 / 描述 / 入参 schema / **要不要人批**）。"""

    name: str
    description: str
    input_schema: dict[str, Any]
    #: 这一件**要不要人批**（确认门只认这一格）。
    #: Why 把名单钉在**工具自己的声明**上、不另立一张外部表：另立一张表就要靠
    #: 注册方记得去同步，漏一格的后果是名单空 ⇒ **谁都不拦**；跟着工具走，则
    #: "加一件新工具"这个动作本身就要回答"它要不要人批"。缺省 `False`（**不批**）
    #: ——多拦 = 误拦，比不拦更糟。
    requires_confirmation: bool = False

    def to_mcp_tool(self) -> types.Tool:
        """转成 SDK 的 `Tool`（`tools` 的 `list` 就发这个）。"""
        return types.Tool(
            name=self.name,
            description=self.description,
            inputSchema=self.input_schema,
        )


def compact_json(value: Any) -> str:
    """`JSON.stringify` 的等价物：紧凑分隔符 + **不转义非 ASCII**。

    Why 不对齐两个细节就白搭：Python 的 `json.dumps` 默认在 `,` `:` 后加空格，
    且默认 `ensure_ascii=True`（把中文转成 `\\uXXXX`）——那会让 agent 读到的
    `text` 与 `structuredContent` **不是同一份字节**。
    """
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def structured_result(structured: Mapping[str, Any]) -> types.CallToolResult:
    """成功结果：`structuredContent` + 同一份紧凑 JSON 文本。"""
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=compact_json(structured))],
        structuredContent=dict(structured),
    )


def error_result(message: str) -> types.CallToolResult:
    """失败结果：`Error: <message>` + `isError`（形状照 `errText`）。"""
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=f"{ERROR_PREFIX}{message}")],
        isError=True,
    )


def plain_error_result(message: str) -> types.CallToolResult:
    """失败结果：**只有一句消息** + `isError`（不带 `Error: ` 前缀）。

    ⚠️ 与 `error_result` 的差别是**没有 `Error: ` 前缀**：生成类那几件在入参自检失败时
    回的是**裸消息**（自检那句，如 `prompts length (2) must match count (1).`）。
    两处前缀不同是刻意的，不是包内的不一致——别合并成一个。
    """
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=message)],
        isError=True,
    )


def generation_error_result(
    structured: Mapping[str, Any], *, is_error: bool = True
) -> types.CallToolResult:
    """生成类工具的**生成失败**结果：`{ok:false, error, error_code, …}` ＋ `isError`。

    文本那一格是**体内紧凑 JSON**（不是 `Error: …`），`structuredContent` 同时带
    同一份对象。`is_error` 由调用方按失败种类给：终态失败 `true`；
    `recoverable` / `status_unknown` 是 **`false`**——"失败了"与"别重发"是两种处置，
    靠这一格把它们分开。
    """
    payload = dict(structured)
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=compact_json(payload))],
        structuredContent=payload,
        isError=is_error,
    )


class ToolRegistry:
    """当前这 **37** 件工具的注册表（36 件业务工具 ＋ 1 件自造 `read_manual`；
    族与次序见 `register_all_tools`）；另带**两样防呆**的账
    （`loop_guard.py` 的防死循环 ＋ `confirm_gate.py` 的确认门）。"""

    def __init__(
        self,
        loop_guard: LoopGuard | None = None,
        confirm_gate: ConfirmGate | None = None,
    ) -> None:
        self._specs: dict[str, ToolSpec] = {}
        self._handlers: dict[str, ToolHandler] = {}
        # 缺省**装闸**，不是"要用的人自己装"：`ToolRegistry()` 是全部装配路径的入口
        # （`server.build_registry` 与各用例都走它），缺省关掉 = 有的入口悄悄没闸，
        # 而"闸没装"这件事**没有任何地方会说话**（工程规范第 7 条）。
        self._loop_guard = LoopGuard() if loop_guard is None else loop_guard
        self._confirm_gate = ConfirmGate() if confirm_gate is None else confirm_gate

    @property
    def loop_guard(self) -> LoopGuard:
        """本注册表用的那份防死循环账（用例与 `run_stdio` 的开关从这里拿）。"""
        return self._loop_guard

    @property
    def confirm_gate(self) -> ConfirmGate:
        """本注册表用的那道确认门（同上：用例与 `run_stdio` 的开关从这里拿）。"""
        return self._confirm_gate

    def register(self, spec: ToolSpec, handler: ToolHandler) -> None:
        """注册一个工具。重名**当场报错**（静默覆盖 = 少一个工具而没人知道）。"""
        if spec.name in self._specs:
            raise ValueError(f"tool {spec.name!r} is already registered")
        self._specs[spec.name] = spec
        self._handlers[spec.name] = handler

    def names(self) -> list[str]:
        """已注册的工具名（**注册次序**，`tools` 的 `list` 就按它发）。"""
        return list(self._specs)

    def specs(self) -> Sequence[ToolSpec]:
        """已注册的声明面（注册次序）。"""
        return list(self._specs.values())

    def tools(self) -> list[types.Tool]:
        """给 `tools` 的 `list` 的那张表。"""
        return [spec.to_mcp_tool() for spec in self._specs.values()]

    def has(self, name: str) -> bool:
        """这个工具注册过吗。"""
        return name in self._specs

    async def call(
        self,
        name: str,
        arguments: Any,
        *,
        input_responses: Mapping[str, Any] | None = None,
        request_state: str | None = None,
        can_ask_user: bool = False,
        protocol_version: str | None = None,
    ) -> types.CallToolResult | types.InputRequiredResult:
        """跑一次工具。**永远回结果、不抛**（除了"没这个工具"、坏票据那两种协议级错误）。

        次序：先校验入参 → **防死循环过一道** → **确认门过一道** →
        再跑处理函数 → **记一笔** → 出网前统一翻异常。

        后三个入参是**确认门那条链**带进来的（MRTR 的第二轮）：
        `input_responses` / `request_state` 原样来自客户端那一帧；
        `can_ask_user`＝"这一条连接问得成人吗"（判据在 `server.py` 的 `_can_ask_user` ——
        要**会话世代是 modern** 且**客户端声明了 elicitation 的 form 模式**，缺一即问不了）。
        缺省 `False`：**不知道就问不了**（协议第 7 条不许发没声明的 `inputRequests`；
        且 legacy 会话上回了中间结果会被 SDK 自己的筛子判成非法结果）。
        ★ 问不了的后果是**拒**（`confirmation_unavailable`：没有可以问的人时按拒绝
        处理）——**不是放行**：所以缺省这一格是**保守**的。
        `protocol_version`＝这条连接谈成的世代（`server.py::on_call_tool` 从 context 取）：
        确认门拿它分"问不了的两种原因"——**不在 MRTR 世代** ⇒ 过渡态放行 ＋ 响亮告警；
        **在 MRTR 世代却没声明 elicitation** ⇒ **拒**（目标态）。两态的 Why 与"过渡态何时消失"
        见 `confirm_gate.py` 模块头「通道」一节。
        """
        spec = self._specs.get(name)
        handler = self._handlers.get(name)
        if spec is None or handler is None:
            # 未知工具名是**协议级**错误（客户端问了不存在的东西），
            # 与"工具跑了但失败"不是一回事——照 MCP 的规矩由调用方抛 InvalidParams。
            raise KeyError(name)

        if not isinstance(arguments, Mapping):
            return error_result(
                "arguments must be an object with the tool's parameters"
            )

        problems = validate_arguments(spec.input_schema, arguments)
        if problems:
            return error_result(
                f"invalid arguments for {name}: " + "; ".join(problems)
            )

        _warn_unknown_argument_names(spec, arguments)

        # 防死循环：**执行前**过一道（这是全包唯一能拦住的地方，见模块头的 Why）。
        # 拦下就直接回 —— handler 不跑，"票"也不记（拦下的不进历史，否则自我锁死）。
        # ★ 它排在确认门**之前**：会被它拒的重复调用不该白弹一张卡问人（见模块头）。
        blocked = self._loop_guard.check(name, arguments)
        if blocked is not None:
            return error_result(blocked.describe())

        # 确认门：也**执行前**过一道。三种裁决（`confirm_gate.py` 模块头那张表）：
        # 回中间结果（人还没答 ⇒ **直接把结果交出去**，handler 不跑）／拒／放行。
        # 坏票据是**协议级**错误，`check` 自己抛（不许被下面那层 handler 的 catch 吞掉 ⇒
        # 这一句必须在 try 之外）。
        outcome = self._confirm_gate.check(
            name,
            arguments,
            requires_confirmation=spec.requires_confirmation,
            input_responses=input_responses,
            request_state=request_state,
            can_ask_user=can_ask_user,
            protocol_version=protocol_version,
        )
        if isinstance(outcome, types.InputRequiredResult):
            return outcome
        if isinstance(outcome, ConfirmRejection):
            return error_result(outcome.describe())

        try:
            result = await handler(arguments)
        except CanvasRouteError as error:
            result = error_result(error.describe())
        except CanvasServerUnreachableError as error:
            result = error_result(error.describe())
        except CanvasResponseShapeError as error:
            result = error_result(error.describe())
        except Exception as error:  # noqa: BLE001 —— 本包自己的 bug：记日志 + 回可读文案
            logger.error("tool %s crashed", name, exc_info=True)
            result = error_result(
                f"{name} failed unexpectedly ({type(error).__name__}): {error}"
            )

        # 记账在**真跑过**之后：跑到这里 = handler 执行过
        # （成功或失败都算"跑过"），被拦下的、被校验挡下的都到不了这里。见 `loop_guard.py`。
        self._loop_guard.record(name, arguments)
        return result


def _warn_unknown_argument_names(spec: ToolSpec, arguments: Mapping[str, Any]) -> None:
    """多余的顶层参数记一条 warning（schema 校验默认静默 strip，我们不静默）。

    Why 不拒：schema 校验默认把未知键丢掉、不报错（`validation.py` 的取舍 2）。
    拒了就是更严，会挡掉客户端那些"多带一个注解字段"的调用；但**一声不吭**
    又违反工程规范第 7 条，所以记日志。
    """
    declared = set((spec.input_schema.get("properties") or {}).keys())
    unknown = sorted(set(arguments) - declared)
    if unknown:
        logger.warning(
            "tool %s got argument(s) not in its schema: %s", spec.name, ", ".join(unknown)
        )


__all__ = [
    "SERVER_NAME",
    "SERVER_TITLE",
    "ToolHandler",
    "ToolRegistry",
    "ToolSpec",
    "compact_json",
    "error_result",
    "generation_error_result",
    "plain_error_result",
    "structured_result",
]
