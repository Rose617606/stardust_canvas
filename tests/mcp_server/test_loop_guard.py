r"""三样防呆之三：**防死循环**（LoopGuard）· `refuse` 档（拦下即拒，无人、无壳）。

## 这一份守什么

| 用例组 | 改坏它会发生什么 |
|---|---|
| 三张票的账（第 3 次才拦／拦下的不进历史／滑出窗口的不算票） | 要么**永不拦**（防呆落空），要么**自我锁死**（拦下那条也被记进去 ⇒ 从此这条指纹全灰） |
| 指纹的等价类（键序／工具名／参数） | 少归一 ⇒ 微调即绕（白装）；多归一 ⇒ 把不同的调用并成一次（**误拦**，比不拦更糟） |
| 历史增长有界 | 长会话里历史无界增长（进程内存漏） |
| 非法配置当场报错 | `window=1`/`threshold=9` 这类**永远拦不住**的配置静默生效（工程规范第 7 条：禁止静默失败） |
| 关掉的那一档 | 没有出口的闸 = 真误拦时只能改代码 |
| 注册表接线 | 钩子挂在 `ToolRegistry.call` 的**执行前**，且**只在真跑过的调用之后**记账 |
| 协议往返（内存流 ＋ **真 stdio 子进程**） | "函数是对的"与"客户端那边真拦得住、正常调用不受影响"是两件事 |

## 口径

- **缺省值**：`window=5` / `threshold=3`；最近 5 条**已完成**调用里同指纹达 3 ⇒
  **第 3 次才拦**；拦下的**不进历史**；历史是**进程级一份**、**进程内**内存
  （不分会话，进程退出即丢）—— 依据与登记见 `loop_guard.py` 模块头；
  拒信**带下一步指示**（三条出路：换工具/模型、实质改参、停下来问人）。
- **有意加宽（逐条标了 Why）**：文案自拟、指纹**只做精确档**
  （不做"族归一"的容小改，见 `loop_guard.py` 模块头）、**记账口径有意加宽**（失败的调用
  也占票 —— 见下 `test_跑失败的调用也占票`）、`STARDUST_LOOP_GUARD` 开关、
  拒信里的 `code`。
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from mcp import types

from mcp_server.loop_guard import (
    DEFAULT_MAX_HISTORY,
    DEFAULT_THRESHOLD,
    DEFAULT_WINDOW,
    FINGERPRINT_HEX_CHARS,
    LOOP_GUARD_BLOCK_CODE,
    LOOP_GUARD_ENV,
    LoopGuard,
    fingerprint,
)
from mcp_server.registry import ToolRegistry, ToolSpec, structured_result
from tests.mcp_server.harness import mcp_against_real_canvas

#: 一条谁都不碰的样例调用（用它数是第几次，别用真工具名 —— 数组下标就是票数）。
_TOOL = "demo_tool"
_ARGS: dict[str, Any] = {"value": "a"}


def _spec(name: str = _TOOL) -> ToolSpec:
    return ToolSpec(
        name=name,
        description="demo",
        input_schema={"type": "object", "properties": {"value": {"type": "string"}}},
    )


# ── ① 三张票的账 ────────────────────────────────────────────────────────


def test_前两次放行第三次才拦() -> None:
    """改坏它：**第 2 次就拦**（`hits` 少算一次）—— 人让重跑一遍就被挡，误拦比不拦更糟。

    `hits` 数的是窗口里**已有**的同指纹条数，本次是第 `hits + 1` 张票；
    `hits + 1 < threshold` 时放行。
    """
    guard = LoopGuard()
    for expected in (1, 2):
        assert guard.check(_TOOL, _ARGS) is None, f"第 {expected} 次不该拦"
        guard.record(_TOOL, _ARGS)

    block = guard.check(_TOOL, _ARGS)
    assert block is not None, "第 3 次必须拦"
    assert (block.tool, block.hits, block.window) == (_TOOL, DEFAULT_THRESHOLD, DEFAULT_WINDOW)


def test_拦下的不进历史连发第四次仍被拦() -> None:
    """★ 本样最要紧的一条不变量。

    改坏它：拦下的那条也记进历史 —— `hits` 每次 +1，**从此该指纹永不放行**（自我锁死）。
    """
    guard = LoopGuard()
    guard.record(_TOOL, _ARGS)
    guard.record(_TOOL, _ARGS)
    assert guard.check(_TOOL, _ARGS) is not None
    assert guard.check(_TOOL, _ARGS) is not None, "第 4 次仍要拦（不是只拦一次就放过）"
    assert guard.history_size() == 2, "被拦下的调用不许进历史"


def test_滑出窗口的旧记录不算票() -> None:
    """改坏它：数**全部**历史而不是最近 `window` 条 —— 一个长会话里，几十次调用前的一次
    重复也会把当下这一次拦掉（判据漂成"历史总重复数"）。
    """
    guard = LoopGuard()
    guard.record(_TOOL, _ARGS)
    guard.record(_TOOL, _ARGS)
    for index in range(DEFAULT_WINDOW):
        guard.record(_TOOL, {"value": f"other-{index}"})  # 把两张票挤出窗口

    assert guard.check(_TOOL, _ARGS) is None


def test_异窗异阈可配() -> None:
    """两个数是**参数**不是常量（缺省 `window=5` / `threshold=3`）。"""
    guard = LoopGuard(window=2, threshold=2)
    guard.record(_TOOL, _ARGS)
    block = guard.check(_TOOL, _ARGS)
    assert block is not None and (block.hits, block.window) == (2, 2)


def test_历史长度有上限() -> None:
    """改坏它：历史无界 —— 长会话（本服务端是常驻 stdio 进程）里它一直长。"""
    guard = LoopGuard(window=2, threshold=2, max_history=4)
    for index in range(20):
        guard.record(_TOOL, {"value": index})
    assert guard.history_size() == 4


def test_reset清空历史() -> None:
    """历史在**新用户回合**边界该清账。本服务看不见回合（`loop_guard.py` 的
    `LoopGuard.reset` 就是留给"将来谁认出回合边界"的出口）。
    """
    guard = LoopGuard()
    guard.record(_TOOL, _ARGS)
    guard.record(_TOOL, _ARGS)
    guard.reset()
    assert guard.history_size() == 0
    assert guard.check(_TOOL, _ARGS) is None


# ── ② 指纹的等价类 ──────────────────────────────────────────────────────


def test_键序不同视为同一次调用() -> None:
    """改坏它：直接 `json.dumps(args)` —— 同一个调用换个键序就成了"新调用"，**白装**。

    Why 这一条有意**从严**：按序列化文本算指纹时键序敏感（`json.dumps` 的默认行为），
    而键序不同**语义就是同一次调用**，归一它只会多拦住真重复、不会并掉不同的调用。
    """
    guard = LoopGuard()
    guard.record(_TOOL, {"a": 1, "b": 2})
    guard.record(_TOOL, {"b": 2, "a": 1})
    assert guard.check(_TOOL, {"a": 1, "b": 2}) is not None


def test_工具名不同不算同一次调用() -> None:
    """改坏它：指纹里不带工具名 —— 两件工具参数恰好相同就被并成一次（**误拦**）。"""
    guard = LoopGuard()
    guard.record("tool_one", _ARGS)
    guard.record("tool_two", _ARGS)
    assert guard.check("tool_one", _ARGS) is None
    assert guard.check("tool_two", _ARGS) is None


def test_参数不同不算同一次调用() -> None:
    """改坏它：指纹里不带参数 —— 同一件工具**任何**三次调用都拦（整件工具被废掉）。"""
    guard = LoopGuard()
    guard.record(_TOOL, {"value": "a"})
    guard.record(_TOOL, {"value": "b"})
    assert guard.check(_TOOL, {"value": "c"}) is None


def test_指纹是短摘要且不吐参数原始值() -> None:
    """指纹要能进日志（**排障时读它**），所以：短、十六进制、**不含**参数正文。

    改坏它：指纹直接拿参数正文当键 —— 正文（可能是稿子、密钥、路径）就随日志出去了。
    """
    secret = "sk-do-not-log-me-0123456789"
    value = fingerprint(_TOOL, {"value": secret})
    assert value is not None
    assert len(value) == FINGERPRINT_HEX_CHARS
    assert all(char in "0123456789abcdef" for char in value)
    assert secret not in value


def test_指纹稳定() -> None:
    """同参同工具两次算出来必须一样（哪怕 Python 重排了字典）—— 否则票数永远攒不起来。"""
    assert fingerprint(_TOOL, {"a": [1, 2], "b": {"c": None}}) == fingerprint(
        _TOOL, {"b": {"c": None}, "a": [1, 2]}
    )


def test_不可序列化的参数不拦也不记并记日志(caplog: Any) -> None:
    """参数里出现 JSON 编不出的东西（**不该发生**：它来自协议帧）时 —— 放行 ＋ 记 error。

    Why 放行而不是拒：本条闸是**保护性**的，判不出指纹就动手拦是拿"保护"换"误拦"。
    但**不许一声不吭**（工程规范第 7 条）。
    """

    class _Unserializable:
        pass

    guard = LoopGuard()
    with caplog.at_level(logging.ERROR, logger="mcp_server.loop_guard"):
        assert fingerprint(_TOOL, {"value": _Unserializable()}) is None
        assert guard.check(_TOOL, {"value": _Unserializable()}) is None
        guard.record(_TOOL, {"value": _Unserializable()})

    assert guard.history_size() == 0
    assert any(record.levelno >= logging.ERROR for record in caplog.records)


# ── ③ 配置与开关 ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "kwargs",
    (
        pytest.param({"window": 0}, id="窗口为零"),
        pytest.param({"threshold": 0}, id="阈值为零"),
        pytest.param({"window": 2, "threshold": 4}, id="阈值高到窗口装不下"),
        pytest.param({"max_history": DEFAULT_WINDOW - 1}, id="历史比窗口还短"),
    ),
)
def test_非法配置当场报错(kwargs: dict[str, int]) -> None:
    """★ 这条是**防呆里的防呆**：`threshold` 大于窗口能装的票数 ⇒ **永远拦不住**。

    这几个数若是**静默回落**成缺省值，后果是"装了一道永远不开的闸，而没人知道"；
    所以这里改成**当场报错**（工程规范第 7 条）。
    """
    with pytest.raises(ValueError):
        LoopGuard(**kwargs)


def test_缺省装而off关得掉(monkeypatch: pytest.MonkeyPatch) -> None:
    """★ 出口：真误拦那一天，运营**不用改代码**就能关掉它（开关是环境变量
    `STARDUST_LOOP_GUARD`，见 `LOOP_GUARD_ENV`）。
    """
    monkeypatch.delenv(LOOP_GUARD_ENV, raising=False)
    assert LoopGuard.from_env().enabled is True

    monkeypatch.setenv(LOOP_GUARD_ENV, "off")
    assert LoopGuard.from_env().enabled is False


def test_开关的值不认识就报错(monkeypatch: pytest.MonkeyPatch) -> None:
    """`offf` 拼错静默当成"开" —— 运营以为关掉了、闸还开着（与 `config.py` 同一口径）。"""
    monkeypatch.setenv(LOOP_GUARD_ENV, "offf")
    with pytest.raises(ValueError):
        LoopGuard.from_env()


def test_关掉时不拦也不记() -> None:
    """关掉之后要**一点副作用都没有**（历史不涨）—— 否则下半场再打开时，闸带着
    "关掉期间攒下的票"上场，第一件事就是误拦。
    """
    guard = LoopGuard(enabled=False)
    for _ in range(DEFAULT_THRESHOLD + 2):
        assert guard.check(_TOOL, _ARGS) is None
        guard.record(_TOOL, _ARGS)
    assert guard.history_size() == 0


# ── ④ 拒信 ──────────────────────────────────────────────────────────────


def test_拒信带码带票数并给三条出路() -> None:
    """拒信是**给 agent 读的**：它必须知道三件事 —— 被拦的是哪一件、为什么、下一步怎么办。

    改坏它：只回一句 "blocked" —— agent 只会换个参数再撞一次（拒信里那句
    "Repeating it will fail the same way" 就是为此写的）。
    """
    guard = LoopGuard()
    guard.record(_TOOL, _ARGS)
    guard.record(_TOOL, _ARGS)
    block = guard.check(_TOOL, _ARGS)
    assert block is not None

    text = block.describe()
    assert LOOP_GUARD_BLOCK_CODE in text
    assert f'"{_TOOL}"' in text
    assert f"{DEFAULT_THRESHOLD} times" in text
    assert f"{DEFAULT_WINDOW} tool calls" in text
    # 三条出路各点一次名（换参/换工具或模型/停下来问人）
    assert "ask the user" in text


# ── ⑤ 注册表接线（钩子必须在**执行前**） ─────────────────────────────────


def _counting_handler(calls: list[dict[str, Any]]) -> Any:
    async def _handler(arguments: Any) -> types.CallToolResult:
        calls.append(dict(arguments))
        return structured_result({"ok": True})

    return _handler


async def test_第三次同参调用不执行处理函数且回可读失败() -> None:
    """改坏它：把钩子挂在 handler **之后**（或忘了挂）—— 钱已经花出去了才拦。"""
    calls: list[dict[str, Any]] = []
    registry = ToolRegistry()
    registry.register(_spec(), _counting_handler(calls))

    first = await registry.call(_TOOL, _ARGS)
    second = await registry.call(_TOOL, _ARGS)
    third = await registry.call(_TOOL, _ARGS)

    assert first.is_error is False and second.is_error is False
    assert len(calls) == 2, "第 3 次必须**没有**跑处理函数"
    assert third.is_error is True
    assert third.structured_content is None
    text = third.content[0].text
    assert text.startswith("Error: ")
    assert LOOP_GUARD_BLOCK_CODE in text


async def test_拦下之后换参照常执行() -> None:
    """改坏它：拦下之后连"换条路"的调用也被拦 —— 闸把正常干活一起挡了（会话变成死路）。"""
    calls: list[dict[str, Any]] = []
    registry = ToolRegistry()
    registry.register(_spec(), _counting_handler(calls))

    for _ in range(DEFAULT_THRESHOLD - 1):
        await registry.call(_TOOL, _ARGS)
    assert (await registry.call(_TOOL, _ARGS)).is_error is True

    changed = await registry.call(_TOOL, {"value": "换一条路"})
    assert changed.is_error is False
    assert len(calls) == DEFAULT_THRESHOLD, "前 2 次 ＋ 换参那 1 次"


async def test_入参不合法的调用不进历史() -> None:
    """校验挡下的调用**根本没执行**，不该占票；否则"参数写错三次"会把参数**写对**的那次也拦掉。

    改坏它：在 `validate_arguments` **之前**记账 —— 打错字三次 = 这条指纹被锁死。
    """
    calls: list[dict[str, Any]] = []
    registry = ToolRegistry()
    registry.register(_spec(), _counting_handler(calls))

    for _ in range(DEFAULT_THRESHOLD + 1):
        invalid = await registry.call(_TOOL, {"value": 1})  # 类型不对
        assert invalid.is_error is True
        assert "invalid arguments" in invalid.content[0].text

    good = await registry.call(_TOOL, {"value": "a"})
    assert good.is_error is False, "参数写对了就该放行"


async def test_跑失败的调用也占票() -> None:
    """★ 口径：**真跑过就记**（成功/失败都算；被拦下、根本没执行的那次除外）。

    依据两条：① Trip rule 是按**调用次数**措辞的（`same fingerprint 3 times in any 5 tool
    calls -> next call is rejected`）⇒ 失败也占票是往**契约文字**上靠；② 本仓 `errors.py`
    那条"失败是结果不是协议事件"的口径下，**所有**失败都是 `isError` 结果 ⇒ 只记成功会让
    本闸几乎只剩"成功了还重复"那一种在射程内。
    （"重试一件一直失败的工具"正是一条要拦的回路：
    `| unavailable tool/model retry | ask/surface available options |`。）
    """
    calls: list[dict[str, Any]] = []

    async def _always_fails(arguments: Any) -> types.CallToolResult:
        calls.append(dict(arguments))
        raise ZeroDivisionError("boom")

    registry = ToolRegistry()
    registry.register(_spec(), _always_fails)

    for _ in range(DEFAULT_THRESHOLD - 1):
        assert (await registry.call(_TOOL, _ARGS)).is_error is True
    blocked = await registry.call(_TOOL, _ARGS)
    assert blocked.is_error is True
    assert LOOP_GUARD_BLOCK_CODE in blocked.content[0].text
    assert len(calls) == DEFAULT_THRESHOLD - 1


async def test_拦下的那次不进窗口_接线级() -> None:
    """★★ **本组最要紧的一条牙**（#57①）：把"拦下的不进历史"从**类级**钉到**接线级**
    （`ToolRegistry.call`）。类级那条（`test_拦下的不进历史连发第四次仍被拦`）走的是
    `guard.check`，**不经过接线那一格** —— 在接线里补一句"拦下的也记账"（M4：拦下的也记账这一格），
    全量用例全绿，而行为上**放行了一个本该被拦的调用**。

    改坏了它会怎么红：在 `registry.call` 的 `if blocked is not None:` 分支里补一句
    `self._loop_guard.record(...)` ⇒ 本条**红在①**（实测：`assert 5 == 4`）；
    ② 是它的**行为半边**，被拦那一刻到不了（①先抛）：
    ① `history_size()` 从 4 涨到 5（拦下的那次也进账了）；
    ② 第 3 段那个 B **被放行** —— 多记的那一条把最老的 B **顶出了窗口**（窗口只有 5 位）。

    为什么接线级非有不可：类级只证明"这套账本身算得对"，接线级才证明"**跑真活那条路**
    用的是这套账"。两条一起才等于"拦下的不占票"。
    """
    calls: list[dict[str, Any]] = []
    registry = ToolRegistry()
    registry.register(_spec(), _counting_handler(calls))
    guard = registry.loop_guard

    args_a = {"value": "a"}
    args_b = {"value": "b"}

    # ① 先垫两票 B（它们要在第 3 段当"被顶出去的那两个"）
    for expected in (1, 2):
        assert (await registry.call(_TOOL, args_b)).is_error is False, f"B 第 {expected} 次不该拦"
    # ② 两票 A 放行、第 3 票 A 被拦
    for expected in (1, 2):
        assert (await registry.call(_TOOL, args_a)).is_error is False, f"A 第 {expected} 次不该拦"
    blocked = await registry.call(_TOOL, args_a)
    assert blocked.is_error is True
    assert LOOP_GUARD_BLOCK_CODE in blocked.content[0].text
    assert guard.history_size() == 4, "被拦下的那次不许进历史（接线级：B,B,A,A）"

    # ③ C 照常跑（它把窗口填满到 5 位），两票 B 仍在窗口里 ⇒ 再来一次 B **必须被拦**。
    #    若拦下的那次被记了账，最老的 B 早已被顶出窗口 ⇒ 这里会放行。
    assert (await registry.call(_TOOL, {"value": "c"})).is_error is False
    final = await registry.call(_TOOL, args_b)
    assert final.is_error is True, "两票 B 都还在窗口里：这一次必须被拦"
    assert LOOP_GUARD_BLOCK_CODE in final.content[0].text


def test_注册表默认就带闸() -> None:
    """★ 缺省**开着**（不是"要用的人自己装"）：`ToolRegistry()` 是全部装配路径的入口
    （`build_registry` 与各用例都走它），缺省关掉 = 有的入口悄悄没闸（工程规范第 7 条）。
    """
    registry = ToolRegistry()
    assert registry.loop_guard is not None
    assert registry.loop_guard.enabled is True


def test_可以注入自己那份闸() -> None:
    """能注入才能把窗口/阈值/开关带上，也是用例与"关掉"那一档的接线口。"""
    guard = LoopGuard(window=2, threshold=2, enabled=False)
    assert ToolRegistry(loop_guard=guard).loop_guard is guard


# ── ⑥ 协议往返 ──────────────────────────────────────────────────────────


async def test_协议往返_第三次同参调用被拦且会话不断(tmp_path: Path) -> None:
    """真 MCP 帧（内存流）走一整趟：连发三次**同一件工具同一份参数**。

    改坏它：钩子没接在协议路径上（只在单测里成立）—— 客户端那边**照样发出去了**。
    """
    async with mcp_against_real_canvas(tmp_path) as session:
        for expected in (1, 2):
            allowed = await session.call_tool("canvas_list_nodes", {})
            assert allowed.is_error is False, f"第 {expected} 次不该拦"

        blocked = await session.call_tool("canvas_list_nodes", {})
        assert blocked.is_error is True
        assert blocked.content[0].text.startswith("Error: ")
        assert LOOP_GUARD_BLOCK_CODE in blocked.content[0].text

        # 会话还活着，且**换个参数**照常干活（拦的是重复，不是这件工具）
        alive = await session.call_tool("canvas_list_nodes", {"type": "text"})
        assert alive.is_error is False
        assert alive.structured_content == {"count": 0, "nodes": []}


#: modern 世代每请求必带的 `_meta`（`specification/2026-07-28/basic/index.md`：
#: `protocolVersion` 与 `clientCapabilities` 必填；2026-07-28 起没有 initialize 握手）。
_REQUEST_META: dict[str, object] = {
    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
    "io.modelcontextprotocol/clientInfo": {"name": "loop-guard-probe", "version": "1.0"},
    "io.modelcontextprotocol/clientCapabilities": {},
}


def _tools_call_frame(request_id: int, arguments: dict[str, object]) -> str:
    """一帧 modern 的工具调用帧（`read_manual` 读的是本仓文档，**不需要画布**）。"""
    return (
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": f"call-{request_id}",
                "method": "tools/call",
                "params": {
                    "name": "read_manual",
                    "arguments": arguments,
                    "_meta": dict(_REQUEST_META),
                },
            }
        )
        + "\n"
    )


def test_真stdio子进程_第三次同参被拦且换参照常(tmp_path: Path) -> None:
    """★ **真 stdio 子进程**（`python -m mcp_server`）**一帧一帧**地换四趟。

    Why 起子进程而不复用内存流：验的正是"**客户端那边**拦得住" —— 运输层
    （stdio ＋ 换行分帧 ＋ stdout 只跑协议）也在射程里；内存流那条不覆盖运输层。
    这一条同时是"防呆真的接在了生产那条路上"的哨兵（它走的是 `.mcp.json` 同一个入口）。

    改坏它：闸只挂在内存流的用例上、生产入口没接 —— 这里会连回四条正常结果。
    """
    root = _repo_root_or_skip()
    replies = _stdio_round_trips(
        root,
        [{}, {}, {}, {"path": "README.md"}],
    )
    assert [reply["id"] for reply in replies] == ["call-1", "call-2", "call-3", "call-4"]

    # 前两趟：正常结果（`read_manual` 不带参回目录表那一支）
    for reply in replies[:2]:
        assert "error" not in reply, reply
        assert reply["result"].get("isError") is not True, reply

    # 第三趟：拦下。**是 `isError` 结果、不是协议级错误** —— 会话要活着，agent 要读得到为什么
    blocked = replies[2]
    assert "error" not in blocked, blocked
    assert blocked["result"]["isError"] is True
    assert LOOP_GUARD_BLOCK_CODE in blocked["result"]["content"][0]["text"]
    assert blocked["result"]["content"][0]["text"].startswith("Error: ")

    # 第四趟：换参照常（同一进程、同一份账，闸拦的是重复而不是这件工具）
    passed = replies[3]
    assert "error" not in passed, passed
    assert passed["result"].get("isError") is not True
    assert "Stardust Canvas" in passed["result"]["content"][0]["text"]


def test_真stdio子进程_运营开关关掉时第三次同参不被拦(tmp_path: Path) -> None:
    """★ **哨兵**（#57③）：上面那条钉住闸"开着"的形状，这一条钉**关掉**那一半 ——
    守的是"**运营出口 `STARDUST_LOOP_GUARD` 接在生产入口上、且真的生效**"这条不变量。

    - **守什么**：`run_stdio`（＝`.mcp.json` 那条生产入口）读 `STARDUST_LOOP_GUARD`；读到 `off`
      ⇒ 同一份参数连发多趟**一趟都不许被拦**（不是"打条日志说关了"就算数）。
    - **谁在那一刻收掉**：生产入口不再由 `run_stdio` 这一行装配时（例：开关改由集中配置层
      注入、或出现第二条装配路径）—— 由**那次改动的包**把本哨兵改写成对着新的装配点。
    - **收掉时的判据**：**按引用不按子串** —— 判据是"关掉之后的**行为**"（真起子进程、
      真发帧、看它放不放行），**不是**去源码里搜 `LoopGuard.from_env()` 那个串：
      子串判会把"接线被搬走了但仍在别处"与"接线还在但没生效"两种情形都判错。

    改坏了它会怎么红：**去掉 `run_stdio` 里那行接线**（M2b：去掉接线那一格，即
    `build_registry(client, loop_guard=LoopGuard.from_env())` → `build_registry(client)`）⇒
    生产入口退回 `ToolRegistry` 缺省那份**开着**的闸 ⇒ 本用例第 3 趟起读到 `isError` ⇒ 红。
    ★ 当时全量用例无一报警 —— 这就是本哨兵要堵的那一格：运营以为关掉了、闸还开着
    （工程规范第 7 条：禁止静默失败）。
    """
    root = _repo_root_or_skip()
    replies = _stdio_round_trips(
        root, [{}, {}, {}, {}], env_overrides={LOOP_GUARD_ENV: "off"}
    )
    assert [reply["id"] for reply in replies] == ["call-1", "call-2", "call-3", "call-4"]

    # 四趟**同一份参数**：闸关着 ⇒ 一趟都不许被拦（开着时第 3 趟必拦，见上一条用例）
    for index, reply in enumerate(replies, start=1):
        assert "error" not in reply, (index, reply)
        assert reply["result"].get("isError") is not True, (index, reply)
        assert reply["result"]["content"], (index, reply)


def _stdio_round_trips(
    root: Path,
    arguments: list[dict[str, object]],
    *,
    env_overrides: dict[str, str] | None = None,
) -> list[Any]:
    """在一个真 stdio 子进程上**写完一帧就读回一帧**，共 `len(arguments)` 趟。

    ★ 两个实测坑（两次都复现过），所以这里非这么写不可：

    1. **不能用 `subprocess.run(input=…)`**：那一支一口气写完就**立刻关 stdin**，
       而 SDK 看到 EOF 会把**还在飞**的请求判成 `{"error": {"code": -32000,
       "message": "Connection closed"}}`（实测四帧全中）——`read_manual` 要等一次
       `to_thread` 读盘，跑不过那一下 EOF。
    2. ★ **一口气写完 = 并发派发，不是"连发第 3 次"那个形状**：SDK 对工具调用帧是**并发
       派发**的（硬证：实测到某趟**第 5 条被拦而第 3、4 条放行** —— 串行处理下不可能
       出现；回帧次序实测也有乱序）。本件判的是"最近 N 条**已完成**调用"（`hits` 的
       口径）⇒ 并发突发是**竞态**：46 趟实测里 **15 趟**拦下了其中一条或几条，
       **其余放行**，被拦的下标还会漂 —— ★ **不是"一律拦不住"**（别把一次采样当不变量；
       登记在 `loop_guard.py` 模块头）。要验的是"agent 转圈"那个形状 —— 发一次、看结果、
       再发一次 ⇒ **只能一帧一帧地换**（**串行形状：每次都拦**）。
    """
    environment = dict(os.environ)
    environment.update(env_overrides or {})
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
    replies: list[Any] = []
    try:
        for index, payload in enumerate(arguments, start=1):
            process.stdin.write(_tools_call_frame(index, payload))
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


def _repo_root_or_skip() -> Path:
    """`read_manual` 读的是**本仓的文档** ⇒ 没有仓就跑不了（不是失败）。

    与 `test_manual_tool.py::_repo_root_or_skip` 同一口径、同一个判据来源
    （`mcp_server.manual.find_repo_root`）。
    """
    from mcp_server.manual import find_repo_root

    root = find_repo_root()
    if root is None:
        pytest.skip("不在仓库 checkout 里：找不到同时含 src/、web/ 与 pyproject.toml 的层")
    return root
