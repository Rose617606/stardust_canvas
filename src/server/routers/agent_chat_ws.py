r"""`/ws` 路由（WebSocket）。

本模块只有接驳那一层：连接交给 `server/agent_gateway.py` 的 `AgentGateway`
（实例挂在 `app.state.agent_gateway`，`create_app` 建——与其余路由"从
`request.app.state` 取"同一条规矩。`WebSocket` 对象上的取法是 `.app`，
它和 `Request` 一样读 `scope["app"]`）。

⚠️ 本仓第一条 websocket 路由，两处与 HTTP 族不同：

1. **处理器签名必须标注 `WebSocket`**（`websocket: WebSocket`）——不标的话 FastAPI
   把它当查询参数去解，连接在握手后立刻被关（核对：客户端拿到 `WebSocketDisconnect`，
   服务端处理器一次都不进）。
2. **路由对象没有 `.methods`**（HTTP 那一族才带）——`tests/server/router_wiring_support.py`
   那一族"摊平路由表"的写法因此加了一道 `getattr(route, "methods", ())`（同批改的，
   闸的判据一个字没放宽）。
"""

from __future__ import annotations

from fastapi import APIRouter
from starlette.websockets import WebSocket

from server.agent_gateway import WS_PATH, agent_gateway_for_app

router = APIRouter()


@router.websocket(WS_PATH)
async def agent_chat_websocket(websocket: WebSocket) -> None:
    """`/ws` 的连接处理器。"""
    gateway = agent_gateway_for_app(websocket.app)
    await gateway.handle_connection(websocket)


__all__ = ["router"]
