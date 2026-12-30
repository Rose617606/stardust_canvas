r"""三样防呆之二：**确认门**（ConfirmGate）—— 拦在 MCP ＋ 人批 ＋ pending 存内存 ＋ 超时自拒。

## 这一份守什么

| 用例组 | 改坏它会发生什么 |
|---|---|
| ① 名单与声明 | 名单漂成"另一张表"（跟工具脱钩）：新工具忘了声明 = **它静默不过闸**；或反过来多拦了不该拦的 |
| ② 拦在 MCP（首轮） | 闸挂晚了 / 忘了挂 ⇒ 人还没批，**钱已经花出去了**（handler 真跑过） |
| ③ 人批（批／拒／取消） | 拒了还执行（门形同虚设）；或批了不执行（闸把正常干活一起挡死） |
| ④ 超时自拒 | 到点无人应答 ⇒ 走成"自拒"，或**永远挂着**（MRTR 下没有第二条路能救） |
| ⑤ pending 存内存（单次、绑定、防重放、自清） | 一张票能用两次（重放＝多花一次钱）／票据绑不死这一次调用（换参数即绕）／越攒越多（长会话漏内存） |
| ⑥ 通道与开关 | 客户端问不了还把 `inputRequests` 发出去（**违反 MRTR MUST**，且 legacy 会话上会被服务器自己的筛子判成 INTERNAL_ERROR）；没有运营出口（真误拦时只能改代码） |
| ⑦ 注册表接线 | 闸只挂在单测里、生产那条路没接 |
| ⑧ 协议往返（内存流 ＋ **真 stdio 子进程**） | "函数是对的"与"客户端那边真收到中间结果、这一趟真被拦下"是两件事 |

## 判据（都落在 `confirm_gate.py`）

- `confirmable` 是**工具的声明**（`ToolSpec.requires_confirmation`）：名单跟着工具走，不另立
  外部表——漏声明的那件就静默变成"不拦"。
- 决定的**两值就是 `confirm` / `reject`**（`DECISION_CONFIRM` / `DECISION_REJECT`）；拒绝的
  **形制＝码 ＋ 理由 ＋ 下一步指示**（`TOOL_CONFIRM_REJECT_CODE`、`REJECT_REASONS`、
  `ConfirmRejection.describe`）；**窗口默认 5 分钟**（`DEFAULT_CONFIRM_TIMEOUT_MS`）；
  **pending 住进程内存**（`ConfirmGate._pendings`）。
- **超时自拒**：窗口内没人明确批，这一趟就不跑（Why 见 `confirm_gate.py` 模块头）。
- 名单靠**声明 ＋ 本文件的覆盖用例**钉死，不靠工具名启发式；**不问"改参数"**（本包不做
  `modified_args`）。
- **协议依据**（`specification/2026-07-28`）：`InputRequiredResult` 只许回在工具调用帧
  等三件上（`basic/patterns/mrtr.md` 的 *Supported Requests*）；**`inputRequests` 与
  `requestState` 两格都只是 `MAY`**（同篇 Server Requirements 第 2 条 *"The
  `InputRequiredResult` **MAY** include an `inputRequests` field."*、第 3 条同形），
  但**两格至少得有一格**（第 6 条 *"Servers **MUST** include at least one of
  `inputRequests` or `requestState` in every `InputRequiredResult` response."*）——我方**两格都带**；
  客户端**没声明**的能力**不许发**（第 7 条 *"Servers MUST NOT send an inputRequests that the
  client has not declared support for in its capabilities."*）；`requestState` 按
  **攻击者可控**处理、影响业务逻辑时**必须**做完整性保护（第 4 条）；**不许假设客户端一定会回**
  （第 8 条）。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from mcp import types
from mcp.client.session import ClientSession
from mcp.shared.exceptions import MCPError

from mcp_server.client import CanvasHttpClient
from mcp_server.config import CanvasServerConfig
from mcp_server.confirm_gate import (
    ASK_ARGUMENTS_EXCERPT_CHARS,
    CONFIRM_DECISION_FIELD,
    CONFIRM_GATE_ENV,
    CONFIRM_REQUEST_KEY,
    CONFIRM_TIMEOUT_ENV,
    DECISION_CONFIRM,
    DECISION_REJECT,
    DEFAULT_CONFIRM_TIMEOUT_MS,
    INVALID_REQUEST_STATE_MESSAGE,
    MRTR_PROTOCOL_VERSIONS,
    REJECT_REASONS,
    REJECT_REASON_CONFIRMATION_EXPIRED,
    REJECT_REASON_CONFIRMATION_UNAVAILABLE,
    REJECT_REASON_USER_REJECTED,
    TOOL_CONFIRM_REJECT_CODE,
    TRANSITION_PROCEED_NOTICE,
    ConfirmGate,
    ConfirmRejection,
)
from mcp_server.loop_guard import DEFAULT_THRESHOLD, LOOP_GUARD_BLOCK_CODE
from mcp_server.manual import find_repo_root
from mcp_server.registry import ToolRegistry, ToolSpec, structured_result
from mcp_server.server import build_registry, build_server
from tests.mcp_server.harness import mcp_session

#: 一件被声明要人批的样例工具（谁都不碰的名字，别用真工具名）。
_TOOL = "demo_confirmable"
_ARGS: dict[str, Any] = {"prompt": "a cat"}


def _spec(*, confirmable: bool = True, name: str = _TOOL) -> ToolSpec:
    return ToolSpec(
        name=name,
        description="demo",
        input_schema={
            "type": "object",
            "properties": {"prompt": {"type": "string"}},
        },
        requires_confirmation=confirmable,
    )


class FakeClock:
    """可推的钟（用例不许 `sleep`：超时那几格要能**当场**推到点）。"""

    def __init__(self, now: float = 1_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _open(gate: ConfirmGate) -> types.InputRequiredResult:
    """走一轮首轮问（拿回那张中间结果）。"""
    result = gate.check(_TOOL, _ARGS, requires_confirmation=True, can_ask_user=True)
    assert isinstance(result, types.InputRequiredResult), result
    return result


def _retry(
    gate: ConfirmGate,
    state: str,
    action: str,
    *,
    decision: str | None = None,
    arguments: dict[str, Any] | None = None,
    tool: str = _TOOL,
) -> Any:
    """带回答再来一轮（客户端那半步）。"""
    content: dict[str, Any] = {} if decision is None else {CONFIRM_DECISION_FIELD: decision}
    return gate.check(
        tool,
        arguments if arguments is not None else _ARGS,
        requires_confirmation=True,
        input_responses={CONFIRM_REQUEST_KEY: {"action": action, "content": content}},
        request_state=state,
    )


# ── ① 名单与声明（跟着工具走） ──────────────────────────────────────────


def test_声明缺省是不用批() -> None:
    """改坏它：`requires_confirmation` 缺省成 `True` —— **37 件里 32 件没声明过的也要人批**，
    闸从"看着花钱的那几件"变成"什么都挡"（误拦比不拦更糟，同 `loop_guard.py` 模块头那一句）。
    """
    plain = ToolSpec(name="demo", description="demo", input_schema={"type": "object"})
    assert plain.requires_confirmation is False


def test_名单跟着工具走_五件加自造素材导入媒体操作与确认写() -> None:
    """★ 覆盖用例（不靠人眼）：基础五件与自造素材导入／媒体操作／编辑撤销／目录登记必须声明。

    基础五件＝生成图／生成视频／语音生成／跑工作流／改工作流；`generate_audio_music` 尚未实现
    （不在注册表里）。素材导入会下载或复制入册，媒体操作会执行真实编辑，按危险操作边界各加一件。

    改坏它：漏声明一件 ⇒ 那件**静默不过闸**（少了防呆而没人知道）；多声明一件 ⇒ 每次调用
    都要人批，正常干活被挡。
    """
    registry = build_registry(CanvasHttpClient(CanvasServerConfig()))
    declared = {spec.name for spec in registry.specs() if spec.requires_confirmation}
    assert declared == {
        "generate_image",
        "generate_video",
        "generate_audio_speech",
        "run_comfyui_workflow",
        "edit_comfyui_workflow",
        "asset_import",
        "media_edit",
        "edit_undo",
        "model_directory_edit",
        "model_pack_edit",
        "comfyui_runtime_edit",
        "project_asset_edit",
        "workflow_delete",
        "workflow_metadata_edit",
        "project_archive",
    }


# ── ② 拦在 MCP：首轮回中间结果 ──────────────────────────────────────────


def test_首轮不问就不跑_回的是中间结果不是失败() -> None:
    """改坏它：把首轮也当"放行"（或回 `isError`）—— 前者**钱花了**；后者 agent 会把它读成
    "这件工具坏了"，而不是"还有一步没做"。

    中间结果的形状取 MRTR 的三种「问题」之一：`inputRequests`（`basic/patterns/mrtr.md`
    的 `InputRequiredResult` 两格）＋ `requestState`（第 6 条：**两格至少一格**）。
    """
    gate = ConfirmGate(clock=FakeClock())
    result = _open(gate)

    assert result.result_type == "input_required"
    assert result.input_requests is not None and result.request_state
    assert gate.pending_count() == 1


def test_问的样子固定两值_且带上会发生什么() -> None:
    """卡的**形制**：决定两值 `confirm` / `reject`（`DECISION_CONFIRM` / `DECISION_REJECT`）。

    改坏它：表单里换成 accept/decline 一套 —— 决定字段的两值就变了（闸读的就是这两值），
    而且与 elicitation 自己的 `action`（accept/decline/cancel）**撞成一锅**。

    另外两件必须有：**说清是哪一件工具**（人要知道自己在批什么）、**参数摘录有上限**
    （出网的那份要显式截断——参数里可能是整段提示词；上限见 `ASK_ARGUMENTS_EXCERPT_CHARS`）。
    """
    gate = ConfirmGate(clock=FakeClock())
    result = _open(gate)
    assert result.input_requests is not None
    request = result.input_requests[CONFIRM_REQUEST_KEY]
    assert request.method == "elicitation/create"
    assert request.params.mode == "form"

    schema = request.params.requested_schema
    decision = schema["properties"][CONFIRM_DECISION_FIELD]
    assert decision["enum"] == [DECISION_CONFIRM, DECISION_REJECT]
    assert schema["required"] == [CONFIRM_DECISION_FIELD]

    assert _TOOL in request.params.message
    assert "a cat" in request.params.message
    assert len(request.params.message) < len(json.dumps(_ARGS)) + ASK_ARGUMENTS_EXCERPT_CHARS + 400

    # ★ 卡面上那句"不答会怎样"必须与那一格的真实口径**同向**（＝拒）。
    #   这一句是那句披露的**唯一落点**（删掉它没有任何用例会红）⇒
    #   两个方向都钉：要出现"会被拒"，且**不许**出现"会自己跑"那半句。
    assert f"{DEFAULT_CONFIRM_TIMEOUT_MS / 60_000:g} minute(s)" in request.params.message
    assert "the call is rejected and nothing runs" in request.params.message
    assert "runs without confirmation" not in request.params.message


def test_长参数只带摘录() -> None:
    """改坏它：整份参数进消息 —— 一次视频生成的提示词几千字，卡面/上下文全被它灌满。"""
    gate = ConfirmGate(clock=FakeClock())
    arguments = {"prompt": "x" * 5_000}
    result = gate.check(_TOOL, arguments, requires_confirmation=True, can_ask_user=True)
    assert isinstance(result, types.InputRequiredResult)
    assert result.input_requests is not None
    message = result.input_requests[CONFIRM_REQUEST_KEY].params.message
    assert "x" * (ASK_ARGUMENTS_EXCERPT_CHARS + 1) not in message


# ── ③ 人批：批／拒／取消 ────────────────────────────────────────────────


def test_批了就放行且这张票收掉() -> None:
    """改坏它：批了还拦（闸把正常干活挡死），或批完不收票（同一张票能用两次）。"""
    gate = ConfirmGate(clock=FakeClock())
    state = _open(gate).request_state
    assert state is not None

    assert _retry(gate, state, "accept", decision=DECISION_CONFIRM) is None
    assert gate.pending_count() == 0, "批完这张票就该收掉"


def test_表单里选了拒也是拒() -> None:
    """`action: "accept"` ＋ 表单 `decision: "reject"` ＝ 人在卡上按了"拒"（卡上就是这个键位）。"""
    gate = ConfirmGate(clock=FakeClock())
    state = _open(gate).request_state
    assert state is not None

    outcome = _retry(gate, state, "accept", decision=DECISION_REJECT)
    assert isinstance(outcome, ConfirmRejection)
    assert outcome.reason == REJECT_REASON_USER_REJECTED
    assert gate.pending_count() == 0


def test_decline就是拒() -> None:
    """elicitation 的 `decline` ＝*"User explicitly declined the request"*（`client/elicitation.md`
    的 *Response Actions*）⇒ 与"工具被拒"同义（拒因 `REJECT_REASON_USER_REJECTED`）。"""
    gate = ConfirmGate(clock=FakeClock())
    state = _open(gate).request_state
    assert state is not None

    outcome = _retry(gate, state, "decline")
    assert isinstance(outcome, ConfirmRejection)
    assert outcome.reason == REJECT_REASON_USER_REJECTED


def test_拒信固定形制_码加理由加下一步指示() -> None:
    """形状：`[tool-confirm-reject:<reason>] <一句按理由分岔的话> <下一步指示>`，
    码 `TOOL_CONFIRM_REJECT`（`TOOL_CONFIRM_REJECT_CODE`）。

    改坏它：只回一句"被拒了" —— agent 不知道**下一步该干什么**（那句话是给 agent 读的指令）。
    """
    rejection = ConfirmRejection(tool=_TOOL, reason=REJECT_REASON_USER_REJECTED)
    text = rejection.describe()
    assert text.startswith(f"[tool-confirm-reject:{REJECT_REASON_USER_REJECTED}] ")
    assert _TOOL in text
    assert "Do not retry the same tool with the same parameters." in text
    assert TOOL_CONFIRM_REJECT_CODE in text

    # ★ 三个理由各有各的那一句——别把三格并成一句：
    #   agent 读到的"为什么没跑"必须分得出"人拒了 / 到点了 / 确认没能完成"。
    sentences = {
        REJECT_REASON_USER_REJECTED: "User rejected this tool call",
        REJECT_REASON_CONFIRMATION_EXPIRED: "Tool confirmation expired before the user responded",
        REJECT_REASON_CONFIRMATION_UNAVAILABLE: "Tool confirmation could not be completed",
    }
    assert set(sentences) == set(REJECT_REASONS), "三个理由与常量表必须同一套（不许两套词表）"
    for reason, sentence in sentences.items():
        described = ConfirmRejection(tool=_TOOL, reason=reason).describe()
        assert sentence in described, reason
        assert described.startswith(f"[tool-confirm-reject:{reason}] "), reason


# ── ④ 超时自拒 ──────────────────────────────────────────────────────────


def test_到点没答就自拒(caplog: pytest.LogCaptureFixture) -> None:
    """★ 到点 ⇒ **拒**：日志里出现 `timeout`，拒因 `REJECT_REASON_CONFIRMATION_EXPIRED`。
    **本条用例就是该口径的哨兵**：改回放行 ⇒ 当场红。

    改坏它：走成放行 —— **谁能让调用拖过窗口，谁就绕过了这道门**（fail-open）。
    """
    clock = FakeClock()
    gate = ConfirmGate(clock=clock)
    state = _open(gate).request_state
    assert state is not None

    clock.advance(DEFAULT_CONFIRM_TIMEOUT_MS / 1000 + 1)
    with caplog.at_level("WARNING"):
        outcome = _retry(gate, state, "accept", decision=DECISION_CONFIRM)
    assert isinstance(outcome, ConfirmRejection), "到点必须拒，不许放行"
    assert outcome.reason == REJECT_REASON_CONFIRMATION_EXPIRED
    assert "Tool confirmation expired before the user responded" in outcome.describe()
    assert any("timeout" in record.getMessage() for record in caplog.records)
    assert gate.pending_count() == 0


def test_恰等到期时刻就自拒() -> None:
    """★ 到点的边界是**闭区间**：`_expire_pending` 判据 `now >= expires_at`
    ⇒ 时钟推进到**恰好** `expires_at`（不 +1s）那一刻就已到点，照样自拒。

    改坏它：判据写成严格大于 —— 恰等那一刻会被放行（实际窗口比声明的多一刻）。
    """
    clock = FakeClock()
    gate = ConfirmGate(clock=clock)
    state = _open(gate).request_state
    assert state is not None

    clock.advance(DEFAULT_CONFIRM_TIMEOUT_MS / 1000)
    outcome = _retry(gate, state, "accept", decision=DECISION_CONFIRM)
    assert isinstance(outcome, ConfirmRejection), "恰等到期时刻必须拒，不许放行"
    assert outcome.reason == REJECT_REASON_CONFIRMATION_EXPIRED
    assert gate.pending_count() == 0


def test_恰等到期时刻_prune就剪掉票() -> None:
    """`_prune` 与 `_expire_pending` 同一口径（`now >= expires_at`，闭区间）：
    时钟推进到**恰好**到期那一刻，下一趟 `check` 顺手剪票时该票已被移除。

    改坏它：剪票判据写成严格大于 —— 恰等那一刻的票在内存里多留一趟。
    """
    clock = FakeClock()
    gate = ConfirmGate(clock=clock)
    _open(gate)
    assert len(gate._pendings) == 1, "先得有一张在等人批的票"

    clock.advance(DEFAULT_CONFIRM_TIMEOUT_MS / 1000)
    # 一趟不需要人批的 check 也会先 prune（剪票不靠定时器）
    assert gate.check("other", {"value": 1}, requires_confirmation=False) is None
    assert gate._pendings == {}
    assert gate.pending_count() == 0


def test_取消也是拒(caplog: pytest.LogCaptureFixture) -> None:
    """elicitation 的第三个动作：`cancel` ＝ *"User dismissed without making an explicit
    choice … closed the dialog, clicked outside, pressed Escape, browser failed to load"*
    （`client/elicitation.md` 的 *Response Actions*）——**它不是"人明确拒"**（那是 `decline`）。

    ⇒ 拒因取 `confirmation_unavailable`（"这次确认没能完成"那一句）**而不是** `user_rejected`
    （别把"人没答/界面没走完"记成"人拒了"——排障要分得清），且**方向同样是拒**：三方
    （拒／取消／到点）**全部 collapse 到拒**，放行只剩"人明确批"一条路。
    """
    gate = ConfirmGate(clock=FakeClock())
    state = _open(gate).request_state
    assert state is not None

    with caplog.at_level("WARNING"):
        outcome = _retry(gate, state, "cancel")
    assert isinstance(outcome, ConfirmRejection), "取消也是拒（没人明确批过）"
    assert outcome.reason == REJECT_REASON_CONFIRMATION_UNAVAILABLE
    assert any("cancel" in record.getMessage() for record in caplog.records)


def test_没答之前仍然拦着() -> None:
    """★ 反方向的哨兵：把"到点/取消/问不了都拒"做成"**一律**拒"（连"再问一次"也拒掉）
    —— 那这道门就把"客户端还没答完"当成"人拒绝了"（正常的两轮往返会被判死）。

    窗口之内、答复缺格 ⇒ **只能再问一次**（协议 Error Handling 的 SHOULD）。
    """
    gate = ConfirmGate(clock=FakeClock())
    state = _open(gate).request_state
    assert state is not None

    # 窗口内、答复缺格 ⇒ 再问一次（MRTR 的 SHOULD：缺料就再发一张，别回错误）
    again = _retry(gate, state, "accept")
    assert isinstance(again, types.InputRequiredResult)
    assert again.request_state != state, "再问要给一张**新**票（旧票已消费）"


# ── ⑤ pending 存内存：单次／绑定／防重放／自清 ──────────────────────────


def test_一张票只能用一次() -> None:
    """改坏它：同一份 state 能反复放行 —— **重放一次 = 多花一次钱**（同一张批条用两次）。

    判据＝MRTR 的 Warning：*"Servers for which a given `requestState` must be consumed at
    most once … **MUST** enforce that invariant server-side."*
    """
    gate = ConfirmGate(clock=FakeClock())
    state = _open(gate).request_state
    assert state is not None
    assert _retry(gate, state, "accept", decision=DECISION_CONFIRM) is None

    with pytest.raises(MCPError):
        _retry(gate, state, "accept", decision=DECISION_CONFIRM)


def test_票据绑死这一次调用的参数() -> None:
    """改坏它：票据不绑参数 —— 人批的是 A，实际跑的是 B（**门被换成另一件事**）。

    判据＝MRTR Server Requirements 第 5 条：`requestState` 里应带
    *"an identifier for the originating request, e.g. the method name and a digest of its
    salient parameters"*。
    """
    gate = ConfirmGate(clock=FakeClock())
    state = _open(gate).request_state
    assert state is not None

    with pytest.raises(MCPError):
        _retry(gate, state, "accept", decision=DECISION_CONFIRM, arguments={"prompt": "另一件事"})
    with pytest.raises(MCPError):
        _retry(gate, state, "accept", decision=DECISION_CONFIRM, tool="demo_other")
    assert gate.pending_count() == 1, "被拒的一轮不许把票收掉（票还在等人批）"


@pytest.mark.parametrize(
    "tamper",
    [
        pytest.param(
            lambda token: token[:-1] + ("A" if token[-1] != "A" else "B"),
            id="改掉签名最后一个字符",
        ),
        pytest.param(
            lambda token: f"v1.{'A' * 40}.{token.split('.')[-1]}", id="换掉载荷留签名"
        ),
        pytest.param(lambda token: token.replace(".", "", 1), id="少一个分隔符"),
        pytest.param(lambda token: "", id="空串"),
    ],
)
def test_坏签名当场报协议错误(tamper: Any) -> None:
    """改坏它：坏签名当"没带 state"（⇒ 重新问一次）或当"批过了"（⇒ **绕闸**）。

    形状取 MRTR 的 Error Handling：*"Protocol errors (malformed JSON, invalid schema, internal
    server errors) **SHOULD** return a JSON-RPC error response"*；文案与 SDK 自带那道
    `RequestStateBoundary` 冻结的那句**同一句**（本包不许自己另造一句：客户端读到的
    两种坏 state 应该长得一样）。
    """
    gate = ConfirmGate(clock=FakeClock())
    state = _open(gate).request_state
    assert state is not None

    with pytest.raises(MCPError) as caught:
        _retry(gate, tamper(state), "accept", decision=DECISION_CONFIRM)
    assert INVALID_REQUEST_STATE_MESSAGE in str(caught.value)


def test_没出处的一票不许当批() -> None:
    """★ 补的牙：**带 `inputResponses` 却不带 `requestState`** ⇒ 协议错误。

    这一支守的是"**没有出处的答复不许当批**"：我方每张卡都带 `requestState`（协议 Client
    Requirements 第 2 条：客户端**必须原样抄回**），所以"有答复、没票"只可能是**客户端自己
    造的**——放它过去 = **绕闸**（任何调用方补一句 `inputResponses` 就能跳过这道门）。

    ★ 为什么单独立一条：删掉这一支，其余用例照样全绿（"没有牙的分支"＝哪天被顺手
    删掉也没人知道）。

    改坏它：把这一支并进"再问一次"或"放行"——前者让绕闸者白拿一张卡（还能无限重问），
    后者直接**绕过整道门**。
    """
    gate = ConfirmGate(clock=FakeClock())
    _open(gate)
    with pytest.raises(MCPError) as caught:
        gate.check(
            _TOOL,
            _ARGS,
            requires_confirmation=True,
            input_responses={
                CONFIRM_REQUEST_KEY: {
                    "action": "accept",
                    "content": {CONFIRM_DECISION_FIELD: DECISION_CONFIRM},
                }
            },
        )
    assert INVALID_REQUEST_STATE_MESSAGE in str(caught.value)


def test_state里读不到明文() -> None:
    """`requestState` 是**不透明**的一格：客户端只能原样抄回（MRTR Client Requirements 第 2 条
    *"Clients **MUST NOT** inspect, parse, modify, or make any assumptions about the
    `requestState` contents."*）。

    改坏它：把 pending id 明文放出去 —— 客户端可以自己造一张票（闸就没有"我们真问过"这回事了）。
    """
    gate = ConfirmGate(clock=FakeClock())
    state = _open(gate).request_state
    assert state is not None
    assert _TOOL not in state


def test_pending自清_不靠定时器() -> None:
    """★ `pending` 住**进程内存**（`ConfirmGate._pendings`），清它**不另起定时器/后台任务**：
    本服务端是单事件循环上的常驻进程，每趟 `check` 顺手剪一遍就够。

    改坏它：越攒越多 —— 长会话（stdio 常驻）里每一件被问过的调用都留一张票。
    """
    clock = FakeClock()
    gate = ConfirmGate(clock=clock)
    for _ in range(3):
        _open(gate)
    assert gate.pending_count() == 3

    clock.advance(DEFAULT_CONFIRM_TIMEOUT_MS / 1000 + 1)
    assert gate.check("other", {"value": 1}, requires_confirmation=False) is None
    assert gate.pending_count() == 0, "过了窗口的票在下一趟顺手剪掉"


# ── ⑥ 通道与开关 ────────────────────────────────────────────────────────


def test_问不了_不在MRTR世代走过渡放行但响亮告警(caplog: pytest.LogCaptureFixture) -> None:
    """★ **过渡态**：问不成的原因是**协议**（这条连接不是 MRTR 世代）⇒ **放行 ＋ 响亮告警**。

    Why 不放行不行／不拒不行（把这条用例守住的那件事说清）：
    - **拒**的后果＝**五件工具对今天的 Claude Code 一律不可用** ——
      真客户端谈成 legacy `2025-11-25` ⇒ MRTR 通道不通 ⇒ 那不是防呆，是**自锁**；
    - **静默放行**的后果＝**人不知道自己被绕过了** ⇒ 本条的**重点在告警**：
      `TRANSITION_PROCEED_NOTICE` 断言 —— **为什么**（不在 MRTR 世代／问不了人）、
      **做了什么**（LET THROUGH UNCONFIRMED）、**去哪儿看**（`账 552（裁定与过渡态）`），
      三件都要在，**这是"人有权知道自己被放过去了"的唯一落点**。

    改坏它：① 过渡支删掉（回"一律拒"）⇒ 本条红；② 告警静默（只 `return None`）⇒ 本条红；
    ③ 把过渡支写成"记住世代"这类额外状态 ⇒ 本条不红但窄复查看得见。
    """
    gate = ConfirmGate(clock=FakeClock())
    with caplog.at_level("WARNING"):
        outcome = gate.check(
            _TOOL,
            _ARGS,
            requires_confirmation=True,
            can_ask_user=False,
            protocol_version="2025-11-25",
        )
    assert outcome is None, "过渡态：放行（否则五件工具对今天的客户端全锁死）"
    assert gate.pending_count() == 0, "问不了就不该留票"
    notice = TRANSITION_PROCEED_NOTICE.format(tool=_TOOL, version="2025-11-25")
    assert any(record.getMessage() == notice for record in caplog.records), (
        "过渡放行必须**原样**留一条告警（不许静默）"
    )
    assert "could NOT ask anyone" in notice
    assert "LET THROUGH UNCONFIRMED" in notice
    assert "MRTR" in notice and "2025-11-25" in notice
    # ★ 账目指向必须是**能一眼翻到的号**：`账 552（裁定与过渡态）`。
    #   改动常量里的号、不动本断言 ⇒ 本条**当场红**（`1 failed`）——
    #   这就是"改坏了会红"的现场，也是这一格**真的被钉住**的证据。
    assert "账 552（裁定与过渡态）" in notice


def test_问不了_在MRTR世代却不声明elicitation仍拒(caplog: pytest.LogCaptureFixture) -> None:
    """★ **目标态**：连接**在** MRTR 世代，却**没**声明可用的 elicitation 模式
    （只声明 url／什么都没声明）⇒ **拒**（`confirmation_unavailable`）。

    这一支与过渡态的**分界**是判据本身：**问不成是不是"协议不通"**。
    能问而不给问 ＝ **客户端自己的选择** ⇒ 口径＝没有可以问的人时 defaulting to reject
    （`{ decision: "reject", rejectReason: "confirmation_unavailable" }`，见
    `confirm_gate.py` 模块头）。

    改坏它：把两态并成一态（都放行 ⇒ 违反"能问而不给问"的口径；都拒 ⇒ 自锁）。
    """
    gate = ConfirmGate(clock=FakeClock())
    with caplog.at_level("WARNING"):
        outcome = gate.check(
            _TOOL,
            _ARGS,
            requires_confirmation=True,
            can_ask_user=False,
            protocol_version=MRTR_PROTOCOL_VERSIONS[-1],
        )
    assert isinstance(outcome, ConfirmRejection), "在 MRTR 世代却不给问 ⇒ 拒（目标态）"
    assert outcome.reason == REJECT_REASON_CONFIRMATION_UNAVAILABLE
    assert gate.pending_count() == 0
    assert any("confirmation_unavailable" in record.getMessage() for record in caplog.records)


class _FakeContext:
    """`ServerRequestContext` 的最小替身（只摆这两格：世代与客户端能力）。"""

    def __init__(self, protocol_version: Any, capabilities: Any) -> None:
        self.protocol_version = protocol_version
        self.session = type("_Session", (), {"client_capabilities": capabilities})()


def _capabilities(elicitation: Any) -> Any:
    return type("_Capabilities", (), {"elicitation": elicitation})()


def _elicitation(form: bool, url: bool = False) -> Any:
    return type("_Elicitation", (), {"form": {} if form else None, "url": {} if url else None})()


@pytest.mark.parametrize(
    ("label", "context", "expected"),
    [
        ("modern ＋ 声明了 form", _FakeContext("2026-07-28", _capabilities(_elicitation(form=True))), True),
        (
            "★ modern ＋ 空对象 {}（＝只声明 form，兼容写法）",
            _FakeContext("2026-07-28", _capabilities(_elicitation(form=False, url=False))),
            True,
        ),
        ("modern ＋ 只声明 url（form 不许发）", _FakeContext("2026-07-28", _capabilities(_elicitation(form=False, url=True))), False),
        ("modern ＋ 没声明 elicitation", _FakeContext("2026-07-28", _capabilities(None)), False),
        ("legacy ＋ 声明了 form（回了会被筛子判非法）", _FakeContext("2025-11-25", _capabilities(_elicitation(form=True))), False),
        ("不认识的世代（保守按问不了）", _FakeContext("2099-01-01", _capabilities(_elicitation(form=True))), False),
        ("context 里什么都没有", object(), False),
    ],
)
def test_问得成人的判据两条缺一即假(label: str, context: Any, expected: bool) -> None:
    """★ 这一条守的是 MRTR 的 **MUST**（第 7 条）：*"Servers **MUST NOT** send an `inputRequests`
    that the client has not declared support for in its capabilities."*

    两个条件缺一即"问不了"：**世代是 modern**（legacy 上回中间结果会被 SDK 的筛子判成非法
    结果 ⇒ 客户端读到 INTERNAL_ERROR）＋ **声明了 `elicitation` 的 `form` 模式**
    （本件的表单是 form 模式；只声明 `url` 的客户端**不许**收它）。

    ★ **`{}` 那一格是行为级缺口**：`client/elicitation.md` 的 *Capabilities*
    *"For backwards compatibility, an empty capabilities object is equivalent to declaring
    support for `form` mode only"* ⇒ **空对象就是声明了 form**（SDK 把它解成
    `form=None, url=None`，与"只声明 url"可分辨）。把它判成"问不了" = **静默 fail-closed
    （门天天拒、卡一张不弹）**，而 `{}` 恰是最省事的声明写法。⇒ 本表专门补这一格。

    改坏它：把判据写成"只要 elicitation 有值就发"（url-only 的客户端会收到它没声明的模式），
    写死 `return True`（legacy 会话当场被炸成 INTERNAL_ERROR），或漏掉 `{}`（删掉 `{}`
    那一支 ⇒ 本表那一格红）。
    """
    from mcp_server.server import _can_ask_user

    assert _can_ask_user(context) is expected, label


def test_没声明要批的工具根本不进这道门() -> None:
    """改坏它：所有工具都过闸 —— 读一读画布也要人批（误拦）。"""
    gate = ConfirmGate(clock=FakeClock())
    assert gate.check("canvas_list_nodes", {}, requires_confirmation=False, can_ask_user=True) is None
    assert gate.pending_count() == 0


def test_缺省开而off关得掉(monkeypatch: pytest.MonkeyPatch) -> None:
    """缺省**开着**（同 `loop_guard`：`ToolRegistry()` 是全部装配路径的入口，缺省关掉 =
    有的入口悄悄没闸），但**运营要有出口**——真误拦那一天不该只能改代码（环境变量开关
    `CONFIRM_GATE_ENV`，同 `STARDUST_LOOP_GUARD` 的形制）。
    """
    assert ConfirmGate.from_env({}).enabled is True
    assert ConfirmGate.from_env({CONFIRM_GATE_ENV: "off"}).enabled is False
    assert ConfirmGate.from_env({CONFIRM_GATE_ENV: "0"}).enabled is False


def test_开关与窗口的值不认识就报错() -> None:
    """同 `loop_guard`：不认识的值**当场报错**，不静默回落（工程规范第 7 条）。"""
    with pytest.raises(ValueError):
        ConfirmGate.from_env({CONFIRM_GATE_ENV: "offf"})
    with pytest.raises(ValueError):
        ConfirmGate.from_env({CONFIRM_TIMEOUT_ENV: "五分钟"})
    with pytest.raises(ValueError):
        ConfirmGate(timeout_ms=0)
    with pytest.raises(ValueError):
        ConfirmGate(timeout_ms=-1)


def test_窗口可配() -> None:
    """窗口是**参数**不是常量（`ConfirmGate(timeout_ms=...)`；缺省
    `DEFAULT_CONFIRM_TIMEOUT_MS`，env 覆盖走 `CONFIRM_TIMEOUT_ENV`）。"""
    clock = FakeClock()
    gate = ConfirmGate(timeout_ms=1_000, clock=clock)
    state = _open(gate).request_state
    assert state is not None

    clock.advance(0.5)
    again = _retry(gate, state, "accept")
    assert isinstance(again, types.InputRequiredResult), "还没到点：不拒也不放行，是再问一次"
    # ★ 再问发的是**新票**（旧票已消费）⇒ 下面必须拿新的那张来收尾
    clock.advance(0.5)
    assert (
        _retry(gate, again.request_state, "accept", decision=DECISION_CONFIRM) is None
    ), "新票还在窗口内 ⇒ 人批就放行"


def test_关掉时不问也不记() -> None:
    """关掉那一档必须是"**根本不过这道门**"（不是"问了但装作没问"）。"""
    gate = ConfirmGate(enabled=False, clock=FakeClock())
    assert gate.check(_TOOL, _ARGS, requires_confirmation=True, can_ask_user=True) is None
    assert gate.pending_count() == 0


# ── ⑦ 注册表接线（闸必须在**执行前**） ─────────────────────────────────


def _counting_handler(calls: list[dict[str, Any]]) -> Any:
    async def _handler(arguments: Any) -> types.CallToolResult:
        calls.append(dict(arguments))
        return structured_result({"ok": True})

    return _handler


async def test_没批就不执行处理函数() -> None:
    """★ 本组最要紧的一条：**拦下 = 真没执行**（没花钱、没落盘）——与"网关侧拦"的分水岭。

    改坏它：闸挂在 handler 之后（或忘了挂）—— 人还没批，钱已经花出去了。
    """
    calls: list[dict[str, Any]] = []
    registry = ToolRegistry()
    registry.register(_spec(), _counting_handler(calls))

    first = await registry.call(_TOOL, _ARGS, can_ask_user=True)
    assert isinstance(first, types.InputRequiredResult), first
    assert calls == [], "首轮必须**没有**跑处理函数"
    assert registry.confirm_gate.pending_count() == 1

    approved = await registry.call(
        _TOOL,
        _ARGS,
        input_responses={CONFIRM_REQUEST_KEY: {"action": "accept", "content": {CONFIRM_DECISION_FIELD: DECISION_CONFIRM}}},
        request_state=first.request_state,
    )
    assert isinstance(approved, types.CallToolResult)
    assert approved.is_error is False
    assert len(calls) == 1, "批了就该真跑"


async def test_拒了不执行且回可读失败() -> None:
    """拒了要给 agent 一句**能读的**失败（`Error: ` 前缀 ＋ 码 ＋ 下一步），并且 handler 没跑。"""
    calls: list[dict[str, Any]] = []
    registry = ToolRegistry()
    registry.register(_spec(), _counting_handler(calls))

    first = await registry.call(_TOOL, _ARGS, can_ask_user=True)
    assert isinstance(first, types.InputRequiredResult)
    rejected = await registry.call(
        _TOOL,
        _ARGS,
        input_responses={CONFIRM_REQUEST_KEY: {"action": "decline", "content": {}}},
        request_state=first.request_state,
    )
    assert rejected.is_error is True
    assert calls == []
    text = rejected.content[0].text
    assert text.startswith("Error: ")
    assert TOOL_CONFIRM_REJECT_CODE in text


async def test_没声明要批的工具照常跑() -> None:
    """接线级反方向：**闸不许把正常干活一起挡了**。"""
    calls: list[dict[str, Any]] = []
    registry = ToolRegistry()
    registry.register(_spec(confirmable=False), _counting_handler(calls))

    result = await registry.call(_TOOL, _ARGS)
    assert result.is_error is False
    assert len(calls) == 1


async def test_被防死循环拦下的不占确认票() -> None:
    """★ 两样防呆的**次序**：防死循环在前（它不需要人、判据也现成），确认门在后。

    改坏它：先建票再判死循环 —— 一条**会被直接拒**的重复调用白弹一张卡问人
    （人批了也白批，而且人还得看着它再被拒一次）。
    """
    calls: list[dict[str, Any]] = []
    registry = ToolRegistry()
    registry.register(_spec(), _counting_handler(calls))

    # 前两次：走**完整两轮**（问 ⇒ 批）——"真跑过"才进防死循环的账（票只算真跑过的）
    for expected in (1, 2):
        asked = await registry.call(_TOOL, _ARGS, can_ask_user=True)
        assert isinstance(asked, types.InputRequiredResult), f"第 {expected} 次该问"
        approved = await registry.call(
            _TOOL,
            _ARGS,
            input_responses={
                CONFIRM_REQUEST_KEY: {
                    "action": "accept",
                    "content": {CONFIRM_DECISION_FIELD: DECISION_CONFIRM},
                }
            },
            request_state=asked.request_state,
        )
        assert approved.is_error is False, f"第 {expected} 次批了该跑"
    assert len(calls) == DEFAULT_THRESHOLD - 1

    # 第三次同参：★ 这一次**问得了人**（can_ask_user=True）—— 但防死循环在前 ⇒ 直接拒，
    # 一张卡都不该弹（`pending_count() == 0`），handler 也没跑
    blocked = await registry.call(_TOOL, _ARGS, can_ask_user=True)
    assert blocked.is_error is True
    assert LOOP_GUARD_BLOCK_CODE in blocked.content[0].text
    assert registry.confirm_gate.pending_count() == 0, "会被死循环拒的调用不许白建票"
    assert len(calls) == DEFAULT_THRESHOLD - 1


async def test_问一轮不算防死循环的票() -> None:
    """★ 两边对账：中间结果那一轮 **handler 没跑** ⇒ 不许进防死循环的历史（`loop_guard.py`
    的"票只算真跑过的"）。否则"被问三次"会把自己顶上死循环的阈。
    """
    calls: list[dict[str, Any]] = []
    registry = ToolRegistry()
    registry.register(_spec(), _counting_handler(calls))

    for _ in range(3):
        assert isinstance(
            await registry.call(_TOOL, _ARGS, can_ask_user=True), types.InputRequiredResult
        )
    assert registry.loop_guard.history_size() == 0


# ── ⑧ 协议往返 ──────────────────────────────────────────────────────────


async def test_协议往返_legacy会话走过渡放行且响亮告警(caplog: pytest.LogCaptureFixture) -> None:
    """真 MCP 帧（内存流）走一整趟，且会话走的是**legacy 握手**（`ClientSession.initialize()`；
    *"The handshake negotiates only legacy versions"*）。

    这一条同时钉三件事：
    ① **世代判据**：legacy 会话上回 `InputRequiredResult` 会被 SDK 的筛子判成非法结果
       （`mcp/server/runner.py` 按 `SERVER_RESULTS[("tools/call", version)]` 校验，
       `2025-11-25` 那一行是 `v2025.CallToolResult`）⇒ 这一格**不许问**；
    ② **过渡态**：问不了 ＋ 不在 MRTR 世代 ⇒ **放行**（handler 真跑）＋ 告警 ——
       这条走的是**生产那条路**（`build_server` → `on_call_tool` → `_can_ask_user`
       算出 False、`context.protocol_version` 算出 legacy），不靠用例手塞参数；
    ③ **不许静默**：那条告警在场（`TRANSITION_PROCEED_NOTICE`）。

    改坏它：把 `on_call_tool` 里 `protocol_version=` 那一格漏掉 ⇒ 门会把"协议不通"
    误判成"能问而不给问" ⇒ 本条的①（放行）红 —— 这一格是"过渡支的判据真的接在生产入口上"。
    """
    calls: list[dict[str, Any]] = []
    registry = ToolRegistry()
    registry.register(_spec(), _counting_handler(calls))

    with caplog.at_level("WARNING"):
        async with mcp_session(build_server(registry)) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(_TOOL, _ARGS)
                assert result.is_error is False, result
    assert len(calls) == 1, "过渡态 ⇒ 放行（handler 真跑）"
    notices = [
        record.getMessage()
        for record in caplog.records
        if "LET THROUGH UNCONFIRMED" in record.getMessage()
    ]
    assert notices, "放行必须留响亮告警（不许静默）"
    # ★ 告警里必须带**这条连接真谈成的那个世代**（`'2025-11-25'`）——这一格是"透传真的接上了"
    #   的判据：`on_call_tool` 漏掉 `protocol_version=` 时它是 `None`，本断言当场红
    #   （漏透传 ⇒ 只靠"放行＋有告警"两条**看不出**区别，本断言才咬得住）。
    assert "'2025-11-25'" in notices[0], notices[0]


#: modern 世代每请求必带的 `_meta`（`specification/2026-07-28/basic/index.md`：
#: `protocolVersion` 与 `clientCapabilities` 必填；2026-07-28 起没有 initialize 握手）。
#: ★ 这里**必须**声明 elicitation（MRTR 第 7 条：没声明就不许发 `inputRequests`）。
_REQUEST_META: dict[str, object] = {
    "io.modelcontextprotocol/protocolVersion": MRTR_PROTOCOL_VERSIONS[-1],
    "io.modelcontextprotocol/clientInfo": {"name": "confirm-gate-probe", "version": "1.0"},
    "io.modelcontextprotocol/clientCapabilities": {"elicitation": {"form": {}}},
}


#: 没声明 elicitation 的 `_meta`（对照组：同一进程里换一帧就知道能力是不是**逐请求**生效）。
_REQUEST_META_WITHOUT_ELICITATION: dict[str, object] = {
    **_REQUEST_META,
    "io.modelcontextprotocol/clientCapabilities": {},
}


def _frame(
    request_id: int, params: dict[str, object], *, meta: dict[str, object] | None = None
) -> str:
    return (
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": f"call-{request_id}",
                "method": "tools/call",
                "params": {**params, "_meta": dict(meta or _REQUEST_META)},
            }
        )
        + "\n"
    )


def test_真stdio子进程_modern世代_首轮中间结果_二轮批了才跑(tmp_path: Path) -> None:
    """★ **真 stdio 子进程**（`python -m mcp_server`，＝`.mcp.json` 那条生产入口）一帧一帧地换四趟。

    Why 起子进程而不复用内存流：验的正是"**客户端那边**真收到中间结果、这一趟真被拦下" ——
    运输层（stdio ＋ 换行分帧 ＋ stdout 只跑协议）也在射程里；内存流那条不覆盖运输层。

    四趟＝**两次完整往返**：
    ① 首轮（问）⇒ 必须回 `resultType: "input_required"` ＋ `inputRequests` ＋ `requestState`；
    ② 二轮（批）⇒ 这一趟**真进 handler**（画布指向一个死端口 ⇒ 结果是"连不上画布"，恰好证明
       它过了闸、走到了发请求那一步）；
    ③ 首轮（再问）⇒ 又一张新票；
    ④ 二轮（拒）⇒ **不回结果、回 `isError`**，且带 `TOOL_CONFIRM_REJECT_CODE` —— 与② 对照＝"拒"真的把执行挡在门外。

    改坏它：闸只挂在内存流的用例上、生产入口没接 —— 第①趟会直接回一个普通结果。
    """
    root = _repo_root_or_skip()
    replies = _stdio_round_trips(root, 4, params_for=_confirm_scenario)

    # ① 首轮：中间结果（不是失败、不是普通结果）
    first = replies[0]["result"]
    assert first["resultType"] == "input_required", first
    assert CONFIRM_REQUEST_KEY in first["inputRequests"]
    state = first["requestState"]
    assert isinstance(state, str) and state

    # ② 批：过了闸 ⇒ 进 handler ⇒ 连不上画布（那一步是"真跑了"的证据）
    approved = replies[1]["result"]
    assert approved.get("resultType") != "input_required", approved
    assert approved.get("isError") is True, approved
    assert "127.0.0.1:1" in approved["content"][0]["text"], approved

    # ③ 再问：新票
    second_state = replies[2]["result"]["requestState"]
    assert isinstance(second_state, str) and second_state and second_state != state

    # ④ 拒：不执行，回可读失败
    rejected = replies[3]["result"]
    assert rejected.get("isError") is True, rejected
    text = rejected["content"][0]["text"]
    assert TOOL_CONFIRM_REJECT_CODE in text, rejected
    assert text.startswith("Error: "), rejected


#: 探针用的那件工具：被声明要人批的五件之一，**且入参没有必填格**（`{"required": None}`）
#: —— 那一趟才走得到确认门（入参校验在闸**之前**，缺必填格会被校验挡掉、到不了闸）。
_PROBE_TOOL = "run_comfyui_workflow"
_PROBE_ARGUMENTS: dict[str, object] = {}


def _confirm_scenario(index: int, replies: list[Any]) -> tuple[dict[str, object], dict[str, object]]:
    """四趟：①问 ②批 ③再问 ④拒（返回 `(params, meta)`）。"""
    if index in (1, 3):
        params: dict[str, object] = {"name": _PROBE_TOOL, "arguments": _PROBE_ARGUMENTS}
    else:
        params = {
            "name": _PROBE_TOOL,
            "arguments": _PROBE_ARGUMENTS,
            "requestState": replies[-1]["result"]["requestState"],
            "inputResponses": {
                CONFIRM_REQUEST_KEY: {
                    "action": "accept" if index == 2 else "decline",
                    "content": {CONFIRM_DECISION_FIELD: DECISION_CONFIRM},
                }
            },
        }
    return params, dict(_REQUEST_META)


def _capability_scenario(index: int, replies: list[Any]) -> tuple[dict[str, object], dict[str, object]]:
    """三趟：①没声明 elicitation ②声明空 `{}`（＝只声明 form）③拿②那张票拒掉。

    ★ 三趟**同一个子进程**（同一条连接）—— ② 能弹卡就证明能力是**逐请求**读的，
    **不是** initialize 时一次性锁死（复核点名的那一条）。
    """
    if index == 1:
        return (
            {"name": _PROBE_TOOL, "arguments": _PROBE_ARGUMENTS},
            dict(_REQUEST_META_WITHOUT_ELICITATION),
        )
    if index == 2:
        return ({"name": _PROBE_TOOL, "arguments": _PROBE_ARGUMENTS}, dict(_REQUEST_META))
    return (
        {
            "name": _PROBE_TOOL,
            "arguments": _PROBE_ARGUMENTS,
            "requestState": replies[-1]["result"]["requestState"],
            "inputResponses": {CONFIRM_REQUEST_KEY: {"action": "decline", "content": {}}},
        },
        dict(_REQUEST_META),
    )


def _stdio_round_trips(
    root: Path,
    count: int,
    *,
    params_for: Any,
) -> list[Any]:
    """在真 stdio 子进程上**写完一帧就读回一帧**（照 `test_loop_guard.py` 那份的实测口径：
    不能一口气写完——SDK 对工具调用帧是并发派发，而本件判的是"哪一轮拿到了什么"）。

    `params_for(index, replies) -> (params, meta)`：由用例给"这一趟发什么"（含每帧的 `_meta`）。

    `STARDUST_CANVAS_BASE_URL` 指到一个**死端口**：让"过了闸之后那一步"是确定性的失败
    （而不是撞上本机真跑着的那台画布 ⇒ 用例结果随环境漂）。
    """
    replies: list[Any] = []
    environment = dict(os.environ)
    environment["STARDUST_CANVAS_BASE_URL"] = "http://127.0.0.1:1"
    process = subprocess.Popen(
        [sys.executable, "-m", "mcp_server"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        cwd=root,
        env=environment,
    )
    assert process.stdin is not None and process.stdout is not None
    try:
        for index in range(1, count + 1):
            params, meta = params_for(index, replies)
            process.stdin.write(_frame(index, params, meta=meta))
            process.stdin.flush()
            line = process.stdout.readline()
            assert line.strip(), f"第 {index} 趟没有回帧（子进程提前退了？）"
            replies.append(json.loads(line))
    finally:
        process.stdin.close()
        process.wait(timeout=60)
        assert process.returncode == 0, (
            f"子进程退出码 {process.returncode}；"
            f"stderr={process.stderr.read()[-800:] if process.stderr else ''}"
        )
    return replies


def test_真stdio子进程_能力逐请求生效_空对象算声明form(tmp_path: Path) -> None:
    """★ 补的牙（复核点名，**行为级**）：同一子进程三帧 —— ①没声明 elicitation ②声明空 `{}`
    ③拿②的票拒掉。

    这一条钉两件事，都只能靠**真帧**验：

    1. **空对象 `{}` ＝ 声明了 form**（`client/elicitation.md` 的 *Capabilities*
       *"For backwards compatibility, an empty capabilities object is equivalent to
       declaring support for `form` mode only"*）⇒ 第②帧必须**弹得出卡**。
       把 `{}` 判成"问不了"：门会**天天拒、卡一张不弹**（静默 fail-closed），
       而 `{}` 恰是最省事的声明写法。
    2. **能力是逐请求读的**（同节 *"…**MUST** declare the `elicitation` capability in
       `_meta.io.modelcontextprotocol/clientCapabilities` **on each request**"*）——
       第①帧没声明、第②帧声明，**同一个进程、同一条连接**，两帧行为不同 ⇒ 判据不在
       "initialize 那一刻"，而在**每帧的 `_meta`**。

    改坏它：把能力当"连接建立时定死"（第②帧仍不弹卡 ⇒ 红）；或把 `{}` 判成没声明
    （第②帧回拒而不是中间结果 ⇒ 红）。
    """
    root = _repo_root_or_skip()
    replies = _stdio_round_trips(root, 3, params_for=_capability_scenario)

    # ① 没声明 ⇒ 拒（问不了也**不放行**）
    first = replies[0]["result"]
    assert first.get("resultType") != "input_required", first
    assert first.get("isError") is True, first
    assert "confirmation_unavailable" in first["content"][0]["text"], first

    # ② 同一进程、下一帧声明了空 `{}` ⇒ 弹得出卡（逐请求生效 ＋ 空对象算 form）
    second = replies[1]["result"]
    assert second.get("resultType") == "input_required", second
    assert CONFIRM_REQUEST_KEY in second["inputRequests"], second
    assert isinstance(second.get("requestState"), str) and second["requestState"], second

    # ③ 人拒 ⇒ 不执行（回 `TOOL_CONFIRM_REJECT_CODE`）
    third = replies[2]["result"]
    assert third.get("isError") is True, third
    assert TOOL_CONFIRM_REJECT_CODE in third["content"][0]["text"], third


def _repo_root_or_skip() -> Path:
    """子进程要在仓库根里跑 `python -m mcp_server` ⇒ 得先找到仓根。

    判据**与 `test_loop_guard.py` / `test_manual_tool.py` 同一处**（`find_repo_root()`：
    同时含 `src/`、`web/` 与 `pyproject.toml`，不依赖仓库目录名）。
    """
    root = find_repo_root()
    if root is None:
        pytest.skip("不在仓库 checkout 里：找不到同时含 src/、web/ 与 pyproject.toml 的层")
    return root
