r"""MCP 服务器本体：装配 + stdio 运输。

## 为什么用 `mcp.server.lowlevel.Server`（不是高层 `MCPServer`）

本服务的 `inputSchema` 是一份**显式对外契约**（描述、参数名、必填、默认值都逐项钉住），
而高层 API 的 schema 是**从函数签名推出来的**——它会给每条属性补 `title`、把可选参数写成
`anyOf: [{...}, {"type": "null"}]`、引用 `$defs`，描述也只能从 `Annotated[..., Field(
description=...)]` 里来。那**不受本服务控制**，是一份"看着差不多"的 schema，而且契约哨兵
没法拿它逐项比。

另外两件同向的事：

- `mcp` 的高层 API 在 v2 里**已经改名**（`FastMCP` → `MCPServer`，
  `mcp.server.fastmcp` 现在只会抛一条迁移提示），说明这层还在动；
  低层的 `Server` 两代都稳。
- 输出侧我们要的正是"`structuredContent` + 同一份 JSON 文本"这个**固定形状**
  （`registry.structured_result`）——低层直接回 `CallToolResult`，高层还要再走一层
  `convert_result`，多一处可能与目标形状不一致的塑形。

⇒ 结论：**低层 Server + 显式 schema**。这不是"绕开高层"，是为"schema 与输出形状都能逐项
验证"这个**验收条件**选的一条能验的路；差异按验收清单逐项核对。

## 装配

```
build_registry(client)  →  ToolRegistry（37 件 ToolSpec + handler；36 件契约面 ＋ 1 件本包新增
                            `read_manual`——核对 `tools` 的 `list` 回 37）
build_server(...)       →  Server（on_list_tools / on_call_tool 两个钩子）
run_stdio()             →  起 stdio 运输，跑到底
```

`on_call_tool` 的未知工具名走 ProtocolError（InvalidParams）——那是**协议级**错误
（客户端问了不存在的东西），与"工具跑了但失败"（`isError` 结果）不是一回事，
照 MCP 的规矩分身。
"""

from __future__ import annotations

import logging
from typing import Any

import mcp.types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from mcp.shared.exceptions import MCPError

from mcp_server import __version__
from mcp_server.client import CanvasHttpClient
from mcp_server.config import CanvasServerConfig
from mcp_server.confirm_gate import MRTR_PROTOCOL_VERSIONS, ConfirmGate
from mcp_server.loop_guard import LoopGuard
from mcp_server.manual import SERVER_INSTRUCTIONS
from mcp_server.registry import SERVER_NAME, SERVER_TITLE, ToolRegistry
from mcp_server.tools import register_all_tools
from mcp_server.tools.edit_history import AgentEditHistory

logger = logging.getLogger(__name__)

# MCP 协议里"参数不合法"的码（`-32602`）。**不写 `-32602` 这个裸数字**：
# 从 SDK 取，取不到才回落（`types.INVALID_PARAMS` 在 2.x 里在，但这层不该假设它永远在）。
_INVALID_PARAMS: Any = getattr(types, "INVALID_PARAMS", -32602)


def build_registry(
    client: CanvasHttpClient,
    *,
    loop_guard: LoopGuard | None = None,
    confirm_gate: ConfirmGate | None = None,
) -> ToolRegistry:
    """建注册表并挂上当前批次的全部工具。

    两个闸都不传 ⇒ `ToolRegistry` 各装它自己那份**缺省开着**的闸；要关掉/要换参数
    从这两格注入（`run_stdio` 就是这么把那两把环境开关接上的）。
    """
    registry = ToolRegistry(loop_guard=loop_guard, confirm_gate=confirm_gate)
    register_all_tools(registry, client, AgentEditHistory())
    return registry


#: 这条连接的能力值只在这一格打**一次**（首个 `tools` 的 `call` 时）：stdin 拉起方式的连接是
#: 一条 stdio 子进程一连接，能力在连接期内不变——每次调用都打只会淹日志；
#: 而不打，运营就**看不见"这道门为什么没弹"**（那正是复核点名的那一格）。
_CAPABILITY_LOGGED: list[bool] = []


def _supports_form_elicitation(elicitation: Any) -> bool:
    """客户端这一格**等不等于"支持 form 模式"**。

    三档（`specification/2026-07-28/client/elicitation.md` 的 *Capabilities* 一节）：

    - 没这一格（`None`）⇒ 没声明 ⇒ 假；
    - `form` 非空 ⇒ 真；
    - 只声明 `url` ⇒ 假（本包的确认门发出的表单是 form 模式，**不许**发给只支持 url 的客户端）；
    - ★ **空对象 `{}` ⇒ 真**：同节引文 *"For backwards compatibility, an empty capabilities
      object is equivalent to declaring support for `form` mode only"* —— SDK 把 `{}` 解成
      `ElicitationCapability(form=None, url=None)`（本岗核对），与"只声明 url"长得不同
      （那时 `url` 非 None），**所以能分辨**。
      ★ 这一格是**行为级**的：漏了它 ⇒ 声明 `{}` 的客户端被判成"问不了" ⇒ **静默 fail-closed**
      （门天天拒、卡一张不弹），而"空 `{}` ＝ form"正是最省事的声明写法（复核点名的那一格）。
    """
    if elicitation is None:
        return False
    if getattr(elicitation, "form", None) is not None:
        return True
    return getattr(elicitation, "url", None) is None


def _can_ask_user(context: Any) -> bool:
    """这条连接**问得成人吗**（确认门那一格，判据两条，缺一即假）。

    1. **会话世代是 modern**（`MRTR_PROTOCOL_VERSIONS`）：`InputRequiredResult` 是 2026-07-28
       才有的中间结果；在 legacy 会话上回它**不是"问不成"，是"会炸"** —— SDK 的筛子按
       `SERVER_RESULTS`（以 `tools` 的 `call` 方法与协议版本为键）校验服务器结果，legacy 那几行都是
       `v2025.CallToolResult`（`mcp/server/runner.py` 的 `serialize_server_result`）⇒ 判成非法
       结果 ⇒ 客户端读到 **INTERNAL_ERROR**。
    2. **客户端声明了 `elicitation` 的 form 模式**：协议（`basic/patterns/mrtr.md` Server
       Requirements 第 7 条）要求：*"Servers **MUST NOT** send an `inputRequests` that the client
       has not declared support for in its capabilities."*；`form` 是必须的那一半 ——
       本包的确认门发出的表单是 form 模式（`ElicitRequestFormParams`），只声明 `url` 的客户端**不许**收它。

    ★ 这两条合起来就是"**问不了 ⇒ 别硬问（也不放行）**"：`registry.call` 收到
    `can_ask_user=False` 时回 `confirmation_unavailable` 的拒（`confirm_gate.py` 模块头
    「通道」一节）。取法用 `getattr` 链：`ServerRequestContext` 那几格在 SDK 内部件里，
    缺哪一格都按"问不了"处置（保守；真缺了也不该把一趟调用炸掉）。
    ★ **这两格各住在哪（复核点名的"别查错地方"）**：`protocol_version` 取自
    `ServerRequestContext`；**客户端能力取自 `context.session.client_capabilities`** ——
    modern 世代它是**每请求**刷新的（SDK `mcp/server/connection.py` 把每个 modern 信封的
    `clientCapabilities` 记到 connection 上；那一段自己的注释写着 *"the modern envelope
    declares capabilities without client info"*），而 `context.meta`（`RequestParamsMeta`）
    **只有 `progress_token` 一格**（本岗核对 `__annotations__`），**能力不在那里**。
    ⇒ 读 `session.client_capabilities` 就是读"这条连接最近一次声明"，**且它对 modern 是
    逐请求的**（本文件 `test_真stdio子进程_能力逐请求生效` 用同一进程两帧不同能力钉住）。
    """
    version = getattr(context, "protocol_version", None)
    capabilities = getattr(getattr(context, "session", None), "client_capabilities", None)
    elicitation = getattr(capabilities, "elicitation", None)
    can_ask = version in MRTR_PROTOCOL_VERSIONS and _supports_form_elicitation(elicitation)
    if not _CAPABILITY_LOGGED:
        # 一次就够（见 `_CAPABILITY_LOGGED` 的 Why）：把**实读值**打出来，供"这道门为什么
        # 弹/不弹"当场判读（复核点名"这条比读文档可靠"）。
        _CAPABILITY_LOGGED.append(True)
        logger.info(
            "confirm gate channel: protocol_version=%r, elicitation=%r, can_ask_user=%s",
            version,
            elicitation,
            can_ask,
        )
    return can_ask


def build_server(registry: ToolRegistry) -> Server:
    """把注册表包成一个 MCP 低层 `Server`。

    两个钩子都只做"转发 + 翻译"：`tools` 的 `list` 回注册表那张表；`tools` 的 `call` 交给
    `ToolRegistry.call`（它**永不抛**流程内异常，见那个类的 docstring）。
    """

    async def on_list_tools(
        context: Any, params: Any = None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=registry.tools())

    async def on_call_tool(
        context: Any, params: types.CallToolRequestParams
    ) -> types.CallToolResult | types.InputRequiredResult:
        name = params.name
        if not registry.has(name):
            # 未知工具名 = **协议级**错误（客户端问了不存在的东西），与"工具跑了但失败"
            # （`isError` 结果）不是一回事：前者是 InvalidParams，后者是一次正常应答。
            # ⚠️ 类名按 SDK 2.x 取：`mcp.types.McpError` **不存在**（1.x 的名字），
            # 现在是 `mcp.shared.exceptions.MCPError`——写错的话这条分支会退化成
            # 一条 AttributeError（对外表现是 INTERNAL_ERROR），"未知工具"就没人管了。
            raise MCPError(_INVALID_PARAMS, f"Unknown tool: {name}")
        # 第二个返回值是**确认门**那条链的中间结果（`InputRequiredResult`，人还没答）：
        # 它**不是失败**，是"这一趟还没走完，请你（客户端）去问人，然后带着答复再来一次"。
        # `params` 里那两格（`input_responses` / `request_state`）原样交给确认门 ——
        # 那是 MRTR 第二轮的输入；`can_ask_user` 由这一条连接的能力算（见下），
        # `protocol_version` 一并交下去：确认门要用它分"问不了的两种原因"
        # （协议不通 ⇒ 过渡态放行；能问而不给问 ⇒ 拒）——`confirm_gate.py` 模块头「通道」。
        return await registry.call(
            name,
            params.arguments or {},
            input_responses=params.input_responses,
            request_state=params.request_state,
            can_ask_user=_can_ask_user(context),
            protocol_version=getattr(context, "protocol_version", None),
        )

    return Server(
        SERVER_NAME,
        title=SERVER_TITLE,
        version=__version__,
        # ★ **短指引**。SDK 把这一格原样放进
        # `server/discover` 的 `DiscoverResult.instructions`（2.3.0 的
        # `mcp/server/lowlevel/server.py::_handle_discover` 里就是
        # `instructions=self.instructions`），legacy 那半边则由
        # `create_initialization_options()` 放进 `initialize` 的结果
        # （同文件 `instructions=self.instructions`）——**两条世代同源一处**。
        # 内容与手册目录表同住 `mcp_server/manual.py`（工具改名时两处不会脱钩）。
        instructions=SERVER_INSTRUCTIONS,
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
    )


async def run_stdio(config: CanvasServerConfig | None = None) -> None:
    """按 stdio 跑到底（`python -m mcp_server` 走这条）。

    `config` 给了就整体接管（用例注入）；否则从环境变量读一份。
    """
    resolved = config if config is not None else CanvasServerConfig.from_env()
    client = CanvasHttpClient(resolved)
    # 两个闸的开关都在**生产入口这一处**读（`STARDUST_LOOP_GUARD` / `STARDUST_CONFIRM_GATE`，
    # 都缺省开）。放在这里而不是类里：`ToolRegistry()` 还要给用例用，
    # 用例读进程 env 会让它们互不隔离。
    registry = build_registry(
        client, loop_guard=LoopGuard.from_env(), confirm_gate=ConfirmGate.from_env()
    )
    server = build_server(registry)
    logger.info(
        "%s %s: %d tool(s), canvas at %s, loop guard %s, confirm gate %s (window %sms)",
        SERVER_NAME,
        __version__,
        len(registry.names()),
        resolved.base_url,
        "on" if registry.loop_guard.enabled else "off",
        "on" if registry.confirm_gate.enabled else "off",
        registry.confirm_gate.timeout_ms,
    )
    try:
        async with stdio_server() as (read_stream, write_stream):
            await server.run(
                read_stream, write_stream, server.create_initialization_options()
            )
    finally:
        await client.aclose()


__all__ = ["build_registry", "build_server", "run_stdio"]
