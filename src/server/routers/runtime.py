r"""运行时控制面 —— `POST /api/runtime/opencode-url`。

## 为什么有这条口

脑（opencode）是**独立子进程**，端口由桌面壳在启动时选定。网关不知道它
起在哪个端口 ⇒ 壳在它健康后把地址**运行时告知**网关：

| 事实 | 本接口 |
|---|---|
| 路由 | `POST /api/runtime/opencode-url` |
| 处理 | `set_opencode_url`：把地址交给 `AgentGateway`；SSE 泵在换地址且已有会话绑定时重启 |
| 体 | `{url, username?, password?}` |
| 回体 | `{ok: true}`；状态码 **201** |

本仓只做**接线那一半**。`opencode:restarted` 那条总线广播本仓没有
（EventBus 未建），换地址时只记日志——**记录为已知差异**，不是假装广播过。

## 优先级

**显式路由设置（本接口） > `OPENCODE_URL` env > 缺省 `http://127.0.0.1:4096`**。
桌面壳同时做两件：spawn 前把 URL 注入网关 env（白名单
`OPENCODE_URL`），opencode 健康后再 POST 一次本接口（运行时告知/重启场景）。

## 输入校验（工程规范第 6 条）

- body 上限 **64 KiB**（`.read()` 逐块累计；URL 就几百字节，给 16 MB 是放大攻击面）；
- JSON 必须是**对象**；`url` 必须是 http/https 且带 host（`normalize_opencode_url`）；
- `username`/`password` **要么都给、要么都不给**（只给一个会拼出空密码 Basic 头、
  等于静默无认证——本文件在设置时立刻 400，理由在 `set_opencode_url` docstring）。

## 错误体

本边界约定 `{code, message}`（与 `src/server/routers/misc_ops.py` 等路由同形；
约定见 `src/server/app.py` 模块 docstring 的「错误码」段）——错误体不用上游的 400 形状。

## 接线

`server/app.py` 的 `create_app` 里 `app.include_router(runtime_router)`；服务实例从
`request.app.state.agent_gateway` 取（与 `/ws` 同一个实例，不另建）。
"""

from __future__ import annotations

import json
import logging
from typing import Any, Final

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from server.routers.assets import INVALID_JSON_CODE, INVALID_REQUEST_CODE

logger = logging.getLogger(__name__)

router = APIRouter()

# 桌面壳向网关告知脑地址的入口。
OPENCODE_URL_ROUTE_PATH: Final = "/api/runtime/opencode-url"

# 64 KiB：一个 URL + 一对凭据远用不到这个量级，留够余量即可。
RUNTIME_OPENCODE_URL_BODY_LIMIT_BYTES: Final = 64 * 1024

# 413 的码：本边界约定（`app._payload_too_large` 同值，`src/server/app.py` 的 `_payload_too_large`）。
PAYLOAD_TOO_LARGE_CODE: Final = "PAYLOAD_TOO_LARGE"

# 回体状态码 201：与桌面壳的调用约定一致。
OPENCODE_URL_STATUS_CODE: Final = 201


async def _read_body_within_limit(request: Request, limit: int) -> bytes | None:
    """读完整 body，超限回 `None`（调用方回 413）。

    Why 逐块累计而不是 `await request.body()`：`content-length` 可以缺失（分块传输），
    只看头等于不设防。与 `app._read_body_within_limit` 同一形态，但**自带一条更紧的
    上限**（URL 体不该按 16 MB 的量级收）。
    """
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _bad_request(message: str) -> JSONResponse:
    """400 的体：`{code, message}`（本边界约定）。"""
    return JSONResponse(
        status_code=400, content={"code": INVALID_REQUEST_CODE, "message": message}
    )


def _payload_too_large() -> JSONResponse:
    """413 的体：`{code}`（与 `app._payload_too_large` 同形，不带 message）。"""
    return JSONResponse(status_code=413, content={"code": PAYLOAD_TOO_LARGE_CODE})


@router.post(OPENCODE_URL_ROUTE_PATH, status_code=OPENCODE_URL_STATUS_CODE)
async def set_opencode_url(request: Request) -> Any:
    """把脑地址交给本 app 的网关。"""
    raw = await _read_body_within_limit(request, RUNTIME_OPENCODE_URL_BODY_LIMIT_BYTES)
    if raw is None:
        logger.error(
            "[runtime] opencode-url body 超过 %s 字节，拒绝",
            RUNTIME_OPENCODE_URL_BODY_LIMIT_BYTES,
        )
        return _payload_too_large()
    try:
        payload = json.loads(raw) if raw else {}
    except (ValueError, RecursionError):
        return JSONResponse(status_code=400, content={"code": INVALID_JSON_CODE})
    if not isinstance(payload, dict):
        return _bad_request("Request body must be a JSON object.")

    url = payload.get("url")
    if not isinstance(url, str) or url.strip() == "":
        return _bad_request("url is required.")
    username = payload.get("username")
    password = payload.get("password")
    # 类型闸在调服务之前——服务侧那三个 ValueError 是同一个判据的最终口径，
    # 但这里先给一句人话（本文件按工程规范收紧：外部输入先校验再处理）。
    if username is not None and not isinstance(username, str):
        return _bad_request("username must be a string.")
    if password is not None and not isinstance(password, str):
        return _bad_request("password must be a string.")

    from server.agent_gateway import agent_gateway_for_app

    gateway = agent_gateway_for_app(request.app)
    try:
        gateway.set_opencode_url(url, username, password)
    except ValueError as error:
        logger.error("[runtime] 拒绝 opencode-url：%s", error)
        return _bad_request(str(error))
    return {"ok": True}


__all__ = [
    "OPENCODE_URL_ROUTE_PATH",
    "OPENCODE_URL_STATUS_CODE",
    "RUNTIME_OPENCODE_URL_BODY_LIMIT_BYTES",
    "router",
]
