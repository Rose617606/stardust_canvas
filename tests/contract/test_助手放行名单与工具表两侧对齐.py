r"""`opencode/assistant.json` 的放行名单 ↔ Python 工具注册表（双向哨兵，#5 `36168ee6`）。

## 这条缝吃什么亏

画布助手能调哪些工具，由 `opencode/assistant.json` 里
`agent["media-agent"]["permission"]` 的 `canvas_*` 放行名单决定（`"*": false` 起手，
逐条 `canvas_<工具名>: "allow"`）。Python 侧的工具表由
`mcp_server.server.build_registry()` 现场建出来。

**两边各自都是"自洽"的**：今天都是 60 条、且逐条对得上。但没有一条测试**同时读两边**
——将来加一个工具／给一个工具改名：
- 只改 Python ⇒ 新工具**没放行**，助手调它时被 permission 拒（用户看到"我现在做不到"，
  而工具其实在）；
- 只改 assistant.json ⇒ **放行了一个不存在的工具**，那份名单成了自我安慰。

两种都是**静默丢失**：没有报错、没有日志，只有某个能力突然不работает。

## 判据（双向都报）

- `放行名单 - 工具表`非空 ⇒ 报"**放行了不存在的工具**"，逐个点名；
- `工具表 - 放行名单`非空 ⇒ 报"**工具存在但没放行**"，逐个点名；
- 两侧都必须**非空**（防"两边都解析成空集"这种零对零的假绿）。

只读源码/注册表，不起服务、不调工具。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
#: `__file__` = `<repo>/tests/contract/<this file>`
#: ⇒ `parents[2]` = `<repo>`，`parents[3]` = 仓根。
MINIMAX_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = MINIMAX_ROOT.parent
ASSISTANT_CONFIG_PATH = MINIMAX_ROOT / "opencode" / "assistant.json"

#: opencode 给本服务器工具加的前缀（`canvas_<registry 名>`）。
TOOL_NAME_PREFIX = "canvas_"
MEDIA_AGENT_KEY = "media-agent"
PERMISSION_KEY = "permission"


def _assistant_permitted_tools() -> set[str]:
    """assistant.json 里 media-agent 放行的**工具名全集**（去掉 `canvas_` 前缀）。"""
    payload = json.loads(ASSISTANT_CONFIG_PATH.read_text(encoding="utf-8"))
    assert isinstance(payload, dict), "assistant.json 的根不是对象"
    agent = payload.get("agent")
    assert isinstance(agent, dict), "assistant.json 缺 `agent`"
    media_agent = agent.get(MEDIA_AGENT_KEY)
    assert isinstance(media_agent, dict), f"assistant.json 缺 `agent.{MEDIA_AGENT_KEY}`"
    permission = media_agent.get(PERMISSION_KEY)
    assert isinstance(permission, dict), (
        f"assistant.json 缺 `agent.{MEDIA_AGENT_KEY}.{PERMISSION_KEY}`——"
        "名单段落被改名/挪走时，下面的比对会变成「两边都空」的假绿"
    )
    permitted = {
        name.removeprefix(TOOL_NAME_PREFIX)
        for name in permission
        if isinstance(name, str) and name.startswith(TOOL_NAME_PREFIX)
    }
    assert permitted, "放行名单里一个 `canvas_*` 都没有：解析口径漂了"
    return permitted


def _registry_tool_names() -> set[str]:
    """真注册表里已挂上的工具名（与工具清单方法同源）。"""
    from mcp_server.client import CanvasHttpClient
    from mcp_server.config import CanvasServerConfig
    from mcp_server.server import build_registry

    client = CanvasHttpClient(CanvasServerConfig())

    async def _close() -> None:
        await client.aclose()

    try:
        registry = build_registry(client)
        names = set(registry.names())
    finally:
        asyncio.run(_close())
    assert names, "注册表里一个工具都没有：装配断了"
    return names


def test_助手放行名单与工具表双向对齐() -> None:
    """改坏它（任一方向）：

    - 给某个工具改名（只改 Python）⇒ "工具存在但没放行" 非空，红；
    - 在 assistant.json 里加一条 `canvas_不存在的工具: allow` ⇒
      "放行了不存在的工具" 非空，红。
    """
    permitted = _assistant_permitted_tools()
    registered = _registry_tool_names()

    dangling_permissions = sorted(permitted - registered)
    missing_permissions = sorted(registered - permitted)

    problems: list[str] = []
    if dangling_permissions:
        problems.append(
            "放行了不存在的工具（assistant.json 有、registry 没有）：\n  "
            + "\n  ".join(dangling_permissions)
        )
    if missing_permissions:
        problems.append(
            "工具存在但没放行（registry 有、assistant.json 没有）：\n  "
            + "\n  ".join(missing_permissions)
        )
    assert problems == [], "\n\n".join(problems)


def test_放行名单与工具表都不是空的() -> None:
    """零对零不算对齐：两侧各至少要能读出东西来。"""
    permitted = _assistant_permitted_tools()
    registered = _registry_tool_names()
    assert len(permitted) > 0
    assert len(registered) > 0

