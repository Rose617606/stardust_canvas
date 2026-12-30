r"""协议级测试的**共用骨架**：真 MCP 客户端 ↔ 真服务器 ↔ 真网关。

## 这一趟有多真（说清楚，别夸大）

```
ClientSession                ← 官方 SDK 的客户端（真协议帧：initialize / 工具清单 / 工具调用）
   │  内存流（mcp.shared.memory.create_client_server_memory_streams）
Server（低层）               ← 本包的服务器（on_list_tools / on_call_tool）
   │  httpx.AsyncClient + ASGITransport
真 create_app(...)           ← 本仓网关**本体**（不是替身）
   │
server/routers/*.py → canvas/*.py → 盘上的 canvas.json / 工作流库 / 账本
```

- **真**：协议帧、工具表、入参校验、工具处理、HTTP 报文、FastAPI 路由、服务层、
  落盘——一条不替。
- **不真**：没有真端口、没有 uvicorn、没有 stdio 子进程。`ASGITransport` 把请求直接
  喂给 ASGI app（这正是派工口径里点名允许的那种"真往返"）。所以这一层**不覆盖**
  运输层与 uvicorn 的接线——那两件由"起真服务器 + `python -m mcp_server`"的实跑覆盖。

## 为什么单独一个模块（后抽出来的）

最初这套骨架只有 `test_protocol_smoke.py` 一个使用者；后来又进两个族（类 6 / 类 4）
的用例——三份同形副本会各漂各的（`test_comfyui_tools.py` / `test_generation_tools.py`
都从这里取）。**骨架一处**，用例只写"这一件要验什么"。
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Final
from unittest.mock import patch

import anyio
import httpx
from mcp.client.session import ClientSession
from mcp.server.lowlevel import Server
from mcp.shared.memory import create_client_server_memory_streams

from canvas.asset_center.paths import STARDUST_ASSET_CENTER_DIR_ENV
from mcp_server.client import CanvasHttpClient
from mcp_server.config import CanvasServerConfig
from mcp_server.server import build_registry, build_server
from server.app import create_app

#: 画布文件名：网关从它的父目录推工作区根（`create_app` 的入参就是**画布文件**）。
CANVAS_FILE_NAME: Final = "canvas.json"


@asynccontextmanager
async def mcp_session(server: Server[Any]) -> AsyncIterator[tuple[Any, Any]]:
    """把服务器跑在内存流上，交出客户端那两条流。

    退出时**收流（EOF）而不是 cancel**：cancel 会把 `Cancelled` 抛进正在跑的工具协程，
    服务器虽能退出但日志里会留一堆看着像 bug 的取消栈（SDK 自己的
    `mcp/client/_memory.py` 也是这个口径，多等一会儿让 server.run 看到 EOF 自然退）。
    """
    async with create_client_server_memory_streams() as (client_streams, server_streams):
        client_read, client_write = client_streams
        server_read, server_write = server_streams

        async def _serve() -> None:
            await server.run(
                server_read, server_write, server.create_initialization_options()
            )

        async with anyio.create_task_group() as task_group:
            task_group.start_soon(_serve)
            try:
                yield client_read, client_write
            finally:
                await client_write.aclose()


@asynccontextmanager
async def mcp_against_real_canvas(workspace_dir: Path) -> AsyncIterator[ClientSession]:
    """起一条"真网关 + 真服务器 + 真客户端"的会话。

    `workspace_dir` 是**工作区根**（用例给的 `tmp_path`）；画布文件是它下面的
    `canvas.json`——网关从画布文件的**父目录**推工作区根，所以这里必须把文件拼进去
    （直接拿目录当画布路径，会把"画布"指到一个目录上，第一条读就 PermissionError）。
    """
    async with mcp_against_real_canvas_with_app(workspace_dir) as (session, _app):
        yield session


@asynccontextmanager
async def mcp_against_real_canvas_with_app(
    workspace_dir: Path,
) -> AsyncIterator[tuple[ClientSession, Any]]:
    """同 `mcp_against_real_canvas`，另交出**那个真 app**。

    Why 需要 app：P-386 起 MCP 的 `project` 工具不许建/切项目，而"切项目"仍是一条
    合法能力（用户在应用里手动切）——要验项目作用域（如编辑历史）就得从**那条保留
    的路**换工作区（`POST /api/projects` ＋ `POST /api/projects/switch`），所以用例
    必须拿到同一个 app 实例去发 HTTP。
    """
    # 每个用例自己的素材库根：`create_app` 与懒建的 asset-center bundle 都会在
    # 请求时重读 env。不设这一格，测试会落到开发机真库，读到别人的实体 ⇒ 假红
    # （P-378：`test_搜索的type与limit真发到路由` 就是这么红的）。
    asset_center_root = workspace_dir / "asset-center"
    asset_center_root.mkdir(parents=True, exist_ok=True)
    with patch.dict(
        os.environ, {STARDUST_ASSET_CENTER_DIR_ENV: str(asset_center_root)}
    ):
        app = create_app(workspace_dir / CANVAS_FILE_NAME)
        client = CanvasHttpClient(
            CanvasServerConfig(), transport=httpx.ASGITransport(app=app)
        )
        server = build_server(build_registry(client))
        try:
            async with mcp_session(server) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    yield session, app
        finally:
            await client.aclose()


__all__ = [
    "CANVAS_FILE_NAME",
    "mcp_against_real_canvas",
    "mcp_against_real_canvas_with_app",
    "mcp_session",
]
