r"""确认门（ConfirmGate）：把"花钱 / 不可逆"的一步拦在人面前。

## 它挡什么

agent 在没有人在场时发起一次付费生成、覆盖正文或大删画布。画布侧已有
`shrink_guard` 在参数层面问"这一下危不危险"，但调用方传 `allowHighBlast`
就能过——会填参数的 agent 可以一路走完。本文件补的是"人"这一环，不是参数。

可确认名单**跟着工具声明走**（`ToolSpec.requires_confirmation`），不另立
外部表：名单一旦与真实工具分叉，漏掉的那件就静默变成"不拦"。当前五件：
`generate_image` / `generate_video` / `generate_audio_speech` /
`run_comfyui_workflow` / `edit_comfyui_workflow`。

## 四格语义

| 格 | 做法 |
|---|---|
| 拦 | `ToolRegistry.call` 在 handler **之前**调 `check`；拦下即返回拒绝结果，handler 完全不执行 |
| 批 | 决定只有两个值：`confirm` / `reject`；拒绝带"码 + 理由 + 下一步指示"；问人的载体是 MRTR：`inputRequests` 里放 `elicitation/create`（form 模式） |
| 存 | 进程内存一张表（`_pendings`），**不落盘**；清票不另起定时器——单事件循环常驻进程，每趟 `check` 顺手剪一遍 |
| 超时 | 到点**自拒**，绝不放行 |

### 超时为什么是自拒

"服务端到点时还能不能把判决送到客户端"与"该不该判决"是两件事。协议对确认
这一类交互的口径是硬性的：超时、交互失败、解析失败，全部收口到"拒"。MRTR
只改变判决送达的方式——首轮请求已经结束，客户端二轮可以带着票来取结果，
也可以不再回来；无论哪种，**没人在窗口内明确说"批"，这一趟就不跑**。

- 二轮回来取结果且已过期 → 工具级拒绝，理由 `confirmation_expired`；
- 二轮不回来 → 票在内存里过期，代码不会放行。

窗口是安全参数（越短越早收口）：默认 300000 ms（5 分钟），可用
`STARDUST_CONFIRM_TIMEOUT_MS` 调整。

## 协议依据（2026-07-28 世代）

1. **问人只剩 MRTR 一条路**。服务端发起请求（`roots/list`、`sampling/createMessage`、
   `elicitation/create`）必须走 MRTR 模式。
2. **回在 `tools` 的 `call` 上**。`InputRequiredResult` 只能在支持 MRTR 的方法上返回；
   `tools` 的 `call` 是支持的方法之一。
3. **两格至少一格**。每个 `InputRequiredResult` 必须至少带 `inputRequests` 或
   `requestState` 之一；本文件两格都带。
4. **`requestState` 按攻击者可控处理**。只要它影响授权、资源访问或业务逻辑，
   服务端就必须保护完整性，并拒绝校验失败的 state。本文件的票据决定"这一步能不能
   跑"，所以完整性保护是 MUST。实现直接用 SDK 的
   `RequestStateSecurity.ephemeral().codec`（AES-256-GCM + HKDF，载荷不可读）。
   ★ 但不使用同一模块的 `RequestStateBoundary` 中间件：它在解封时硬拒过期并回
   协议级错误（−32602），而本文件要回的是**工具级** `isError` 结果（本仓
   `errors.py` 的口径）加本文件自己的拒因 `confirmation_expired`。判决方向一致，
   形状与理由不同——只借密码学，不借过期政策。
5. **不许假设客户端一定会回**。票必须有 TTL，过期即拒。
6. **没声明就不许发**。客户端未声明支持的 `inputRequests` 一律不能发。
7. **单次消费要自己扛**。一次性票据必须在服务端强制"最多消费一次"。

## 通道：客户端问不了的时候

"能问"要同时满足两件：

- **会话世代是 MRTR 世代**（`MRTR_PROTOCOL_VERSIONS`）。legacy 会话上返回
  `InputRequiredResult` 不是"问不成"，是"会炸"：SDK 按
  `SERVER_RESULTS`（以 `tools` 的 `call` 方法与版本为键）校验结果类型，legacy 只认旧的
  `CallToolResult`，客户端会读到 INTERNAL_ERROR。判据由调用方
  `server.py` 的 `_can_ask_user` 计算。
- **客户端声明了 `elicitation` 的 form 模式**。空对象 `{"elicitation": {}}`
  等价于声明 form（协议为向后兼容如此规定）；modern 世代这一格在**每请求
  `_meta`** 上，不是 initialize 一次性。

### 现场观测（本机真客户端）

真 stdio 子进程上抓到的服务端日志：

```text
confirm gate channel: protocol_version='2025-11-25', elicitation=ElicitationCapability(form=None, url=None), can_ask_user=False
confirm gate cannot ask anyone about run_comfyui_workflow (no modern-era elicitation channel on this connection); rejecting (confirmation_unavailable)
```

读出来两件事：能力那一半满足（`form=None, url=None` 就是空对象 ⇒ 声明了 form）；
世代那一半不满足（谈成 legacy `2025-11-25` ⇒ `InputRequiredResult` 通道不通）。
⇒ 今天的真后果：这五件工具对 Claude Code 一律被拒（直接 `isError` +
`TOOL_CONFIRM_REJECT`，不是"不弹卡"）。

### 两态：过渡态（今天）／目标态

| 态 | 判据 | 处置 | 为什么 |
|---|---|---|---|
| 过渡态 | `can_ask_user=False` 且 `protocol_version` **不在** `MRTR_PROTOCOL_VERSIONS` | 放行 + 响亮告警（`TRANSITION_PROCEED_NOTICE`） | 问不成的理由是**协议**（连接不是 MRTR 世代），不是"人不在"。若按目标态拒，这五件工具对今天的 Claude Code 一律不可用——那不是防呆，是自锁 |
| 目标态 | `can_ask_user=False` 且 `protocol_version` **在** `MRTR_PROTOCOL_VERSIONS` | 拒（`confirmation_unavailable`） | 客户端能问却不给问，是它自己的选择；没有可问的人时默认拒 |

三条口径：① 过渡态是权宜，不是目标；② 目标态 = 拒；③ 根治 = 服务端支持
modern 世代（`server/discover` + 每请求 `_meta`），那是一件独立工作项，本文件
只留这一支，不碰世代协商。过渡态消失的判据：现场观测里的 `protocol_version`
变成 `2026-07-28`（或表里后来的世代）⇒ 这一支自然不再被走到；届时连同告警
一起删除，让"问不了 ⇒ 拒"成为唯一口径。

**不许静默**：放行必须留 WARNING，文案抽成常量 `TRANSITION_PROCEED_NOTICE`——
它是"人有权知道自己被放过去了"的唯一落点，用例断言它。

目标态的"拒"就是**立即拒**，不等窗口：没有 UI 会话就没有可等的人。贵工具
同样收口到拒（`confirmation_unavailable`）。

## 两条协议 MUST/SHOULD，本文件就地说明不适用

1. **elicitation 必须绑定客户端与用户身份**。本机是 stdio 子进程，由单一 MCP
   客户端在本机拉起（`.mcp.json`），连接上没有认证主体（没有 OAuth、没有 token、
   没有第二个用户）——"绑定"在只有一个主体的拓扑里没有对象。**记录**：将来若加
   HTTP 运输或多用户（`loop_guard.py` 模块头第 2 条记录的是同一条口子），这一格
   必须补，判据是认证主体；SDK 的 `RequestStateBoundary` 已有 principal 绑定的
   现成形状。
2. **拒绝来自不同 principal 的 state（SHOULD）**。同上：无 auth 主体可绑。另两粒
   （TTL、来路请求标识）本文件都做了：载荷里有 `exp` 与 `f`（工具名 + 全部参数的
   指纹）。

## 三处刻意不做

1. **不做会话模式门**。协议默认 `mode=auto` 即不拦，只有会话切到 `ask` 或工具
   声明 `confirmationMode: "always"` 才拦。本仓没有会话层（2026-07-28 起协议
   移除了会话）⇒ "模式"没有落脚处。**记录为缺口**：今天"哪几件要批"只由工具
   声明决定。
2. **不支持改参数后再批**。改参数兑的是体验不是安全，且会与"票据绑死这一次
   调用"的完整性保护正面冲突（参数一变，指纹就变）。留到二期，先把"批/拒"做对。
3. **不采用名字启发式**。用工具名里是否含 `generate_` 一类字样来推断"该不该拦"，
   会对新工具误拦；本仓名单由覆盖用例钉死。加一条会误拦的启发式不划算。

## 一趟调用怎么走

```
首轮（客户端没带 requestState）：
    check(...) → InputRequiredResult（inputRequests + requestState）⇒ 建票
                 handler 不跑
                 问不了（世代或能力不满足）→ ConfirmRejection(confirmation_unavailable)
                 handler 不跑，也不弹卡
二轮（客户端带 requestState + inputResponses 回来）：
    accept + decision=confirm → None（放行，handler 跑）    ← 人批
    accept + decision=reject  → user_rejected
    decline                   → user_rejected
    cancel                    → confirmation_unavailable（没有明确选择）
    到点（exp 已过）           → confirmation_expired（自拒）
    缺格 / 不是我们的键        → 再问一次（新票）——协议 Error Handling 的 SHOULD：
                                 应返回新的 InputRequiredResult 补问缺失信息，
                                 而不是直接报错
    坏签名 / 绑不上这次调用 / 票已消费（重放） → 协议错误 −32602

放行只有一条路：人在窗口内明确"批"（accept + decision=confirm）。其余一切
（拒、取消、到点、问不了、坏票）都不跑。
```

### 三个拒因各落在哪

| 情形 | 拒因 |
|---|---|
| 人明确拒（`decline`／表单 `reject`） | `user_rejected` |
| 窗口到点 | `confirmation_expired` |
| 取消／问不了／票据之外的不可用 | `confirmation_unavailable` |

★ 三处**不变量**（用例钉着，别改）：

1. **票只在"真问过"之后才有**：`check` 是"执行前"那一格 ⇒ 拦下 = handler **真没跑**；
2. **一张票只用一次**（消费即删）——重放一次 = 多花一次钱；
3. **票据绑死这一次调用**（指纹含工具名与全部参数）——人批的是 A，跑的就不能是 B。

## 并发口径

`check` 是**同步**方法、体内没有 `await` ⇒ 单事件循环上不会被切开，建票/消费不会半途交错。
两条**并发**的确认件各拿各的票（`inputRequests` 的键是**每请求唯一**的，协议第 2 条），互不干扰。
★ 与 `loop_guard.py` 那条已知缺口不同：那一条的竞态来自"票按**已完成调用**计"，
本文件的票**在首轮当场建**、绑定在**这一条请求**上 ⇒ 同回合突发时不受影响。
"""

from __future__ import annotations

import base64
import json
import logging
import os
import secrets
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final

from mcp import types
from mcp.server.request_state import InvalidRequestState, RequestStateSecurity
from mcp.shared.exceptions import MCPError

from mcp_server.config import FALSY_TEXT_VALUES, TRUTHY_TEXT_VALUES
from mcp_server.text_norm import ascii_trim
from mcp_server.loop_guard import fingerprint

logger = logging.getLogger(__name__)

#: 开关的环境变量名（形制照本仓既有变量：`STARDUST_LOOP_GUARD`／`STARDUST_CANVAS_*`）。
CONFIRM_GATE_ENV: Final = "STARDUST_CONFIRM_GATE"

#: 确认窗口的环境变量名。
CONFIRM_TIMEOUT_ENV: Final = "STARDUST_CONFIRM_TIMEOUT_MS"

#: 窗口的缺省值：5 分钟（300000 ms）。
DEFAULT_CONFIRM_TIMEOUT_MS: Final = 300_000

#: 只有这一代（含）之后的会话能承载 MRTR（SDK 侧同一格：`mcp_types/version.py` 的
#: `MODERN_PROTOCOL_VERSIONS: Final[tuple[str, ...]] = ("2026-07-28",)`）。
#: ★ 不自己写字符串比较（"版本号像日期"是巧合，不是可排序的数——SDK 那份文件的头注
#: 就是这么说的）：判据是**在不在这一格表里**，不认识的一律按"问不了"处置（保守）。
MRTR_PROTOCOL_VERSIONS: Final = ("2026-07-28",)

#: 拒绝的码。进文案是有意的：
#: agent 读码决策（本仓 `errors.py` 那条"code 必须在"的口径）。
TOOL_CONFIRM_REJECT_CODE: Final = "TOOL_CONFIRM_REJECT"

#: 三个拒绝理由。三串是 MCP 面向 agent 的机读值（进拒信前缀），**一字不改**：
#: 人拒 ⇒ `user_rejected`；到点 ⇒ `confirmation_expired`；
#: 取消／问不了 ⇒ `confirmation_unavailable`。三条今天都会真被造出来。
REJECT_REASON_USER_REJECTED: Final = "user_rejected"
REJECT_REASON_CONFIRMATION_EXPIRED: Final = "confirmation_expired"
REJECT_REASON_CONFIRMATION_UNAVAILABLE: Final = "confirmation_unavailable"
#: 三值的固定次序；与 `_REJECTION_SENTENCES` 必须同一套词表（用例钉着集合相等）。
REJECT_REASONS: Final = (
    REJECT_REASON_USER_REJECTED,
    REJECT_REASON_CONFIRMATION_EXPIRED,
    REJECT_REASON_CONFIRMATION_UNAVAILABLE,
)

#: `inputRequests` 里的键（每请求唯一即可，协议 Server Requirements 第 2 条）。
CONFIRM_REQUEST_KEY: Final = "confirm"

#: 表单里那一格的名字与两个值。
CONFIRM_DECISION_FIELD: Final = "decision"
DECISION_CONFIRM: Final = "confirm"
DECISION_REJECT: Final = "reject"

#: elicitation 的三个动作（`client/elicitation.md` 的 *Response Actions*，原样）。
ACTION_ACCEPT: Final = "accept"
ACTION_DECLINE: Final = "decline"
ACTION_CANCEL: Final = "cancel"

#: 参数摘录的字符上限。别把整份参数塞进卡片：出网的那一份要显式截断——
#: 参数里可能是整段视频提示词，卡面与脑的上下文都不该被它灌满。
ASK_ARGUMENTS_EXCERPT_CHARS: Final = 400

#: ★★ **过渡态的放行通知**（控制者据现场核对改判，见模块头「通道」一节）。
#: **不是**日志措辞的小事：这是"**人有权知道自己被放过去了**"的**唯一落点** ——
#: 它必须能被**用例原样断言**，所以抽成常量（不散在代码里当一句话）。
#: 三件事必须都在：**为什么**（这条连接不在 MRTR 世代 ⇒ 问不了人）、**做了什么**
#: （本次**放行**）、**去哪儿看**（改判与账目）。
TRANSITION_PROCEED_NOTICE: Final = (
    "confirm gate could NOT ask anyone about {tool}: this connection is not on the "
    "MRTR-capable protocol generation (protocol_version={version!r}, MRTR unavailable) ⇒ "
    "this call is being LET THROUGH UNCONFIRMED. ★ Transition state only: the target state "
    "is to reject (confirmation_unavailable); the root fix is server-side modern-era support "
    "(server/discover + per-request _meta). See 账 552（裁定与过渡态）for the "
    "ruling and transition-state ledger."
)

#: 坏 `requestState` 的线上文案与理由码 —— ★ **与 SDK 自带那道 `RequestStateBoundary` 的
#: 冻结句原样同一句**（`mcp/server/request_state.py` 的 `_reject`）。客户端读到的
#: "这一格坏了"应该只有一种长相；本包**不另造一句**，也**不自造一个错误码**。
INVALID_REQUEST_STATE_MESSAGE: Final = "Invalid or expired requestState"
INVALID_REQUEST_STATE_REASON: Final = "invalid_request_state"

#: 票据自身的版本号（绑在载荷里，改格式时旧票自然验不过）。
STATE_CLAIMS_VERSION: Final = 1


def _positive_int(value: int, *, name: str) -> int:
    """收下一个正数（毫秒），否则**当场报错**（不静默回落，见工程规范第 7 条）。"""
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} 必须是正整数（毫秒），实读 {value!r}")
    return value


def _field(value: Any, key: str) -> Any:
    """从**两种形状**里读一格：plain `Mapping`（用例、将来的调用方）或 SDK 的模型。

    Why 两种都要：协议那条路上来的是模型（SDK 把 `inputResponses` 解成了 `ElicitResult`
    等），别处递进来的是 dict。只认一种的代价是**静默**——认不出 ⇒ 走"没答"那一支
    ⇒ 一张卡白弹、人答了也不认（这种错最难查：日志里一切正常，只是决定"没生效"）。
    """
    if isinstance(value, Mapping):
        return value.get(key)
    return getattr(value, key, None)


#: 按拒因分岔的正文句：人拒与到点各一句；`confirmation_unavailable` 与未知拒因
#: 共用下面的兜底句（三句正文连同 reason 前缀都是 agent 面出网文本，一字不改）。
_REJECTION_SENTENCES: Final = {
    REJECT_REASON_USER_REJECTED: "User rejected this tool call ({tool}).",
    REJECT_REASON_CONFIRMATION_EXPIRED: (
        "Tool confirmation expired before the user responded ({tool})."
    ),
}
#: 兜底正文句：`confirmation_unavailable` 及三值之外的拒因都落这一句。
_REJECTION_FALLBACK: Final = "Tool confirmation could not be completed ({tool})."


@dataclass(frozen=True)
class ConfirmRejection:
    """一次"人拒了/没答完"的裁决；不是异常，由调用方折成 isError 结果。"""

    tool: str
    reason: str

    def describe(self) -> str:
        """给 agent 的拒绝文案：码 ＋ 按理由分岔的一句 ＋ 下一步指示。

        reason 原样进 `[tool-confirm-reject:<reason>]` 前缀；正文句按理由取自
        `_REJECTION_SENTENCES`，未知理由落兜底句。三段都是 agent 面出网文本，
        改词等于改契约。
        """
        sentence = _REJECTION_SENTENCES.get(
            self.reason, _REJECTION_FALLBACK
        ).format(tool=self.tool)
        next_step = (
            "Do not retry the same tool with the same parameters. "
            "Either skip this step and continue with the rest of the plan, or ask the "
            "user what they would like to do instead before trying again."
        )
        return (
            f"[tool-confirm-reject:{self.reason}] {sentence} {next_step} "
            f"(code: {TOOL_CONFIRM_REJECT_CODE})"
        )


@dataclass(frozen=True)
class _Pending:
    """一张在等人批的票：id、绑定指纹、签发/到期时刻。"""

    request_id: str
    call_fingerprint: str
    issued_at: float
    expires_at: float


class ConfirmGate:
    """进程内的待批账与裁决：只做"批/拒"，不做改参数。

    首轮建票并回 `InputRequiredResult`；二轮按 `requestState` 与人答裁决。
    放行只有一条路：窗口内 `accept` ＋ `decision=confirm`。
    """

    def __init__(
        self,
        *,
        timeout_ms: int = DEFAULT_CONFIRM_TIMEOUT_MS,
        enabled: bool = True,
        clock: Callable[[], float] = time.monotonic,
        codec: Any | None = None,
    ) -> None:
        self._timeout_ms = _positive_int(timeout_ms, name="timeout_ms")
        if not isinstance(enabled, bool):
            raise ValueError(f"enabled 必须是布尔，实读 {enabled!r}")
        self._enabled = enabled
        self._clock = clock
        # 票据复用 SDK 的 RequestStateSecurity（AES-GCM ＋ HKDF；密钥只在本进程）。
        self._codec = (
            codec if codec is not None else RequestStateSecurity.ephemeral().codec
        )
        # 待批账住内存、随进程消失；按 id 取票，过期票由每趟 check 顺手剪掉。
        self._pendings: dict[str, _Pending] = {}

    @property
    def enabled(self) -> bool:
        """这道闸开没开（关掉时 `check` 恒放行、一张票也不建）。"""
        return self._enabled

    @property
    def timeout_ms(self) -> int:
        """确认窗口（毫秒）。它是**安全参数**（到点即拒，见模块头），不是体验参数。"""
        return self._timeout_ms

    def pending_count(self) -> int:
        """当前有几张票在等人（排障与用例观测用；它不是判据）。"""
        return len(self._pendings)

    def reset(self) -> None:
        """清空待批账（不把未决票改判；关闸是运营动作，不是"这一趟没人答"）。"""
        self._pendings.clear()

    def check(
        self,
        tool: str,
        arguments: Mapping[str, Any],
        *,
        requires_confirmation: bool,
        input_responses: Mapping[str, Any] | None = None,
        request_state: str | None = None,
        can_ask_user: bool = False,
        protocol_version: str | None = None,
    ) -> types.InputRequiredResult | ConfirmRejection | None:
        """这一趟该问、该放、还是该拒；**不跑 handler**。

        `InputRequiredResult` ＝ 中间结果；`ConfirmRejection` ＝ 拒；`None` ＝ 放行。
        坏票据抛协议级 `MCPError`。`can_ask_user` 是连接能否问人，`protocol_version`
        只用于区分"过渡态放行"与"目标态拒"。
        """
        if not self._enabled:
            return None
        # 不另起定时器：每趟调用顺手剪一遍过期票。
        self._prune()
        if not requires_confirmation:
            return None
        if request_state is not None:
            return self._resolve(tool, arguments, request_state, input_responses)
        return self._first_round(
            tool,
            arguments,
            input_responses=input_responses,
            can_ask_user=can_ask_user,
            protocol_version=protocol_version,
        )

    def _first_round(
        self,
        tool: str,
        arguments: Mapping[str, Any],
        *,
        input_responses: Mapping[str, Any] | None,
        can_ask_user: bool,
        protocol_version: str | None,
    ) -> types.InputRequiredResult | ConfirmRejection | None:
        """没有 requestState 的那一轮：无出处答复拒之，问不了时按世代分流，否则建票。"""
        if input_responses is not None:
            # 有答复、没出处：只可能是客户端自造，不能当批。
            self._reject_round(tool, "responses without a requestState")
        if can_ask_user:
            return self._ask(tool, arguments)
        if protocol_version not in MRTR_PROTOCOL_VERSIONS:
            # 过渡态：协议不通导致问不了人；放行但必须响亮留痕。
            logger.warning(
                TRANSITION_PROCEED_NOTICE.format(tool=tool, version=protocol_version)
            )
            return None
        logger.warning(
            "confirm gate cannot ask anyone about %s (this connection is on an "
            "MRTR-capable generation but has not declared a usable elicitation mode); "
            "rejecting (confirmation_unavailable)",
            tool,
        )
        return ConfirmRejection(
            tool=tool, reason=REJECT_REASON_CONFIRMATION_UNAVAILABLE
        )

    # ── 首轮：建票 ＋ 出中间结果 ──────────────────────────────────────────

    def _ask(self, tool: str, arguments: Mapping[str, Any]) -> types.InputRequiredResult | None:
        """建一张票并交出中间结果；指纹编不出时放行并记 error。"""
        value = fingerprint(tool, arguments)
        if value is None:
            logger.error(
                "confirm gate could not fingerprint %s; letting the call through unconfirmed",
                tool,
            )
            return None

        pending = self._new_pending(value)
        self._pendings[pending.request_id] = pending
        logger.info(
            "confirm gate asked for %s: request %s, %.0fs window",
            tool,
            pending.request_id,
            self._timeout_ms / 1000,
        )
        return self._input_required(pending, tool, arguments)

    def _new_pending(self, call_fingerprint: str) -> _Pending:
        now = self._clock()
        return _Pending(
            request_id=secrets.token_hex(16),
            call_fingerprint=call_fingerprint,
            issued_at=now,
            expires_at=now + self._timeout_ms / 1000,
        )

    def _input_required(
        self, pending: _Pending, tool: str, arguments: Mapping[str, Any]
    ) -> types.InputRequiredResult:
        return types.InputRequiredResult(
            input_requests={
                CONFIRM_REQUEST_KEY: types.ElicitRequest(
                    method="elicitation/create",
                    params=types.ElicitRequestFormParams(
                        mode="form",
                        message=_ask_message(tool, arguments, self._timeout_ms),
                        requested_schema=_decision_schema(),
                    ),
                )
            },
            request_state=self._seal(pending),
        )

    # ── 二轮：读票 ＋ 裁决 ───────────────────────────────────────────────

    def _resolve(
        self,
        tool: str,
        arguments: Mapping[str, Any],
        request_state: str,
        input_responses: Mapping[str, Any] | None,
    ) -> types.InputRequiredResult | ConfirmRejection | None:
        """带回答那一轮的裁决。"""
        pending = self._unseal(tool, arguments, request_state)

        expired = self._expire_pending(pending, tool)
        if expired is not None:
            return expired

        self._consume_pending(pending, tool)

        response = (input_responses or {}).get(CONFIRM_REQUEST_KEY)
        if response is None:
            logger.warning("confirm gate got no answer for %s; asking again", tool)
            return self._ask(tool, arguments)

        action = _field(response, "action")
        if action == ACTION_DECLINE:
            return ConfirmRejection(tool=tool, reason=REJECT_REASON_USER_REJECTED)
        if action == ACTION_CANCEL:
            logger.warning(
                "confirm gate dismissed without a choice for %s; rejecting "
                "(confirmation_unavailable, cause=cancel)",
                tool,
            )
            return ConfirmRejection(
                tool=tool, reason=REJECT_REASON_CONFIRMATION_UNAVAILABLE
            )
        if action != ACTION_ACCEPT:
            logger.warning(
                "confirm gate got an unknown elicitation action %r for %s; asking again",
                action,
                tool,
            )
            return self._ask(tool, arguments)
        return self._resolve_accept(tool, arguments, response)

    def _expire_pending(
        self, pending: _Pending, tool: str
    ) -> ConfirmRejection | None:
        """窗口到点即自拒；票从这里开始按已消费处理。"""
        if not self._clock() >= pending.expires_at:
            return None
        self._pendings.pop(pending.request_id, None)
        logger.warning(
            "confirm gate window elapsed for %s (request %s); rejecting "
            "(confirmation_expired, cause=timeout)",
            tool,
            pending.request_id,
        )
        return ConfirmRejection(
            tool=tool, reason=REJECT_REASON_CONFIRMATION_EXPIRED
        )

    def _consume_pending(self, pending: _Pending, tool: str) -> None:
        """一张票只能用一次；票不在＝重放，按协议错误处置。"""
        if self._pendings.pop(pending.request_id, None) is None:
            self._reject_round(tool, "confirmation already consumed (replay)")

    def _resolve_accept(
        self,
        tool: str,
        arguments: Mapping[str, Any],
        response: Any,
    ) -> types.InputRequiredResult | ConfirmRejection | None:
        content = _field(response, "content")
        decision = _field(content, CONFIRM_DECISION_FIELD)
        if decision == DECISION_CONFIRM:
            logger.info("confirm gate approved %s", tool)
            return None
        if decision == DECISION_REJECT:
            return ConfirmRejection(tool=tool, reason=REJECT_REASON_USER_REJECTED)
        logger.warning(
            "confirm gate got an accept without a decision for %s; asking again", tool
        )
        return self._ask(tool, arguments)

    # ── 票据：封、验、绑 ─────────────────────────────────────────────────
    #
    # ★ 这里曾有一个 `_self_decide`（"没人答 ⇒ 放行"的统一出口）—— **定案后删掉**：
    # 三条"没人答"的路（到点／取消／问不了）现在**各自回一个带自己拒因的 `ConfirmRejection`**
    # （理由见模块头「更正记录」）。不留死代码：谁都不能再从这个类里拿到"放行"，
    # 除非走 `_resolve` 里 `decision == DECISION_CONFIRM` 那一支。

    def _seal(self, pending: _Pending) -> str:
        """把票封成不透明串：id/绑定指纹/窗口都在里面。"""
        claims = {
            "v": STATE_CLAIMS_VERSION,
            "id": pending.request_id,
            "f": pending.call_fingerprint,
            "iat": pending.issued_at,
            "exp": pending.expires_at,
        }
        payload = json.dumps(claims, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        return self._codec.seal(payload)

    def _unseal(
        self, tool: str, arguments: Mapping[str, Any], request_state: str
    ) -> _Pending:
        """验签、验绑定、验窗口，任一格不过都是协议错误。"""
        claims = self._unsealed_claims(tool, request_state)
        self._require_bound_claims(tool, arguments, claims)
        request_id = claims.get("id")
        issued_at, expires_at = self._claim_window(tool, claims)
        if not isinstance(request_id, str) or request_id == "":
            self._reject_round(tool, "requestState payload has no request id")

        return _Pending(
            request_id=request_id,
            call_fingerprint=str(claims.get("f")),
            issued_at=issued_at,
            expires_at=expires_at,
        )

    def _unsealed_claims(self, tool: str, request_state: str) -> Mapping[str, Any]:
        try:
            payload = self._codec.unseal(request_state)
        except InvalidRequestState as error:
            self._reject_round(tool, f"requestState failed verification ({error})")

        try:
            claims = json.loads(payload)
        except (ValueError, TypeError):
            self._reject_round(tool, "requestState payload is not JSON")
        if not isinstance(claims, Mapping) or claims.get("v") != STATE_CLAIMS_VERSION:
            self._reject_round(tool, "requestState payload has an unknown shape")
        return claims

    def _require_bound_claims(
        self,
        tool: str,
        arguments: Mapping[str, Any],
        claims: Mapping[str, Any],
    ) -> None:
        value = fingerprint(tool, arguments)
        if value is None or claims.get("f") != value:
            self._reject_round(tool, "requestState is bound to a different call")

    def _claim_window(
        self, tool: str, claims: Mapping[str, Any]
    ) -> tuple[float, float]:
        try:
            expires_at = float(claims["exp"])
            issued_at = float(claims["iat"])
        except (KeyError, TypeError, ValueError):
            self._reject_round(tool, "requestState payload has no window")
        return issued_at, expires_at

    def _reject_round(self, tool: str, reason: str) -> Any:
        """坏票据那一格：**协议级**错误（不是 `isError` 结果）。

        形状取 SDK 那道 `RequestStateBoundary` 的冻结句（见常量那一段的 Why）：
        `-32602` ＋ `Invalid or expired requestState` ＋ `data={"reason": "invalid_request_state"}`。
        **理由只进日志**（线上那一句是冻结的，不把"哪一格坏了"泄给对面）。
        """
        logger.warning("confirm gate rejected a round on %s: %s", tool, reason)
        raise MCPError(
            code=types.INVALID_PARAMS,
            message=INVALID_REQUEST_STATE_MESSAGE,
            data={"reason": INVALID_REQUEST_STATE_REASON},
        )

    def _prune(self) -> None:
        """剪掉过窗口的票（**自清**，不靠定时器／后台任务）。"""
        now = self._clock()
        stale = [key for key, pending in self._pendings.items() if now >= pending.expires_at]
        for key in stale:
            del self._pendings[key]

    @classmethod
    def from_env(
        cls, env: Mapping[str, str] | None = None, **overrides: Any
    ) -> "ConfirmGate":
        """读 `STARDUST_CONFIRM_GATE` 与 `STARDUST_CONFIRM_TIMEOUT_MS`；不认识的值当场报错。"""
        source = os.environ if env is None else env
        settings: dict[str, Any] = {}
        enabled = _gate_enabled_from_env(source)
        if enabled is not None:
            settings["enabled"] = enabled
        timeout_ms = _gate_timeout_from_env(source)
        if timeout_ms is not None:
            settings["timeout_ms"] = timeout_ms
        settings.update(overrides)
        return cls(**settings)


def _gate_enabled_from_env(source: Mapping[str, str]) -> bool | None:
    raw = source.get(CONFIRM_GATE_ENV)
    if raw is None:
        return None
    lowered = ascii_trim(raw).lower()
    if lowered in FALSY_TEXT_VALUES:
        return False
    if lowered == "" or lowered in TRUTHY_TEXT_VALUES:
        return True
    raise ValueError(
        f"{CONFIRM_GATE_ENV} 只认 {sorted(TRUTHY_TEXT_VALUES | FALSY_TEXT_VALUES)}，"
        f"实读 {raw!r}"
    )


def _gate_timeout_from_env(source: Mapping[str, str]) -> int | None:
    raw = source.get(CONFIRM_TIMEOUT_ENV)
    if raw is None or ascii_trim(raw) == "":
        return None
    try:
        return int(ascii_trim(raw))
    except ValueError as error:
        raise ValueError(f"{CONFIRM_TIMEOUT_ENV} 不是整数：{raw!r}") from error


def _decision_schema() -> dict[str, Any]:
    """表单的形状：只有一格 `decision`，两个值。

    form 模式的 schema 是**受限子集**（协议要求扁平对象、原始类型属性）⇒ 只有一格
    `decision`，单选枚举、
    **必填**、**不给默认值**：默认值会让"随手一点"变成批（这道门要的正是"人真选了"）。
    """
    return {
        "type": "object",
        "properties": {
            CONFIRM_DECISION_FIELD: {
                "type": "string",
                "title": "Decision",
                "description": (
                    f'{DECISION_CONFIRM} = run this call now; '
                    f'{DECISION_REJECT} = do not run it.'
                ),
                "enum": [DECISION_CONFIRM, DECISION_REJECT],
            }
        },
        "required": [CONFIRM_DECISION_FIELD],
    }


def _ask_message(tool: str, arguments: Mapping[str, Any], timeout_ms: int) -> str:
    """卡面上那一句话（给人的）：**哪一件工具、参数摘录、批/拒各是什么意思、不答会怎样**。

    Why 把"不答会怎样"写进卡面：**人有权知道自己不看这张卡会发生什么**。
    ★ 这一句是那句披露的**唯一落点**（复核点名：删掉它没有任何用例会红）⇒
    表单用例钉着它。
    ★ 措辞必须与那一格的真实口径**同向**（定案后是"**拒**"）：写成"不答就跑"是把
    fail-closed 说反了，比不写更糟。留痕（#35）：第一版写的是
    ~~"...it runs without confirmation."~~（当时那一格读成了自做，已推翻）。
    """
    return (
        f'Confirm before running "{tool}": it starts a paid operation on the canvas. '
        f"Choose {DECISION_CONFIRM} to run it now, or {DECISION_REJECT} to skip this call. "
        f"If no answer comes within {timeout_ms / 60_000:g} minute(s), the call is rejected "
        f"and nothing runs. Arguments: {_arguments_excerpt(arguments)}"
    )


def _arguments_excerpt(arguments: Mapping[str, Any]) -> str:
    """参数摘录（超上限就截断，并**明确标出截断**——别让读的人以为参数就这么短）。"""
    try:
        rendered = json.dumps(dict(arguments), ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError, RecursionError):
        logger.error("confirm gate could not render tool arguments", exc_info=True)
        return "(unrenderable)"
    if len(rendered) <= ASK_ARGUMENTS_EXCERPT_CHARS:
        return rendered
    return f"{rendered[:ASK_ARGUMENTS_EXCERPT_CHARS]}… (truncated)"


__all__ = [
    "ACTION_ACCEPT",
    "ACTION_CANCEL",
    "ACTION_DECLINE",
    "ASK_ARGUMENTS_EXCERPT_CHARS",
    "CONFIRM_DECISION_FIELD",
    "CONFIRM_GATE_ENV",
    "CONFIRM_REQUEST_KEY",
    "CONFIRM_TIMEOUT_ENV",
    "DECISION_CONFIRM",
    "DECISION_REJECT",
    "DEFAULT_CONFIRM_TIMEOUT_MS",
    "INVALID_REQUEST_STATE_MESSAGE",
    "INVALID_REQUEST_STATE_REASON",
    "MRTR_PROTOCOL_VERSIONS",
    "REJECT_REASONS",
    "REJECT_REASON_CONFIRMATION_EXPIRED",
    "REJECT_REASON_CONFIRMATION_UNAVAILABLE",
    "REJECT_REASON_USER_REJECTED",
    "TOOL_CONFIRM_REJECT_CODE",
    "ConfirmGate",
    "ConfirmRejection",
]
