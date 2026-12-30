r"""内部关闭口 —— `POST /api/internal/shutdown`（桌面壳退出 → 网关优雅退）。

Why 需要这条路由（P-129）：Windows 上 Electron 的 `child.kill()` 走
TerminateProcess（硬杀），后端 `entry.py` 的 `finally`（清扫 + `mark_clean_exit`）
永远跑不到 ⇒ 每次正常退出都被 crash-watch 判成崩溃。Node/libuv 在 Windows 上
**没有**给子进程发 CTRL_BREAK 的通道，所以由后端**自己给自己**发一个它已经装好的
退出信号（`entry.install_shutdown_handlers` 装的 SIGINT/SIGTERM/SIGBREAK 族）。

安全边界（三件，缺一不可）：
1. 只收 loopback 来源（`request.client is None` 也拒）——本口能停进程，不能对外；
2. `X-Gateway-Nonce` 必须等于本进程环境里的 `GATEWAY_NONCE`（桌面拉起时注入的
   一次性值）；比较走常量时间，且**不把 nonce 写进日志**；
3. 只真正触发一次：第二次信号会落在已恢复的 SIG_DFL 上，进程当场终止、跳过
   `entry.py` 的 finally —— 那比不退出更糟。

★ 威胁模型（P-129 复核口径）：安全边界＝**仅 loopback**。本机进程本来就能
`taskkill` 后端，nonce 只用于区分"本机其他来源的误触发"，**不是跨信任域的秘密**——
`GET /api/health/live` 会把 nonce 回显给调用方（上游同形），本口不把它当秘密升级。

响应：`202 Accepted` 只表示"已受理"，退出是随后异步发生的；鉴权失败 `403`；
方法不对 `405`（FastAPI 按路由方法自动回）。

接线：`app.py` 一行 import + 一行 `include_router`（本包已加）。
"""

from __future__ import annotations

import hmac
import logging
import os
import signal
from http import HTTPStatus
from threading import Lock
from typing import Final

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from canvas.health_probe import GATEWAY_NONCE_ENV_VAR, GATEWAY_NONCE_HEADER_NAME

logger = logging.getLogger(__name__)

INTERNAL_SHUTDOWN_ROUTE_PATH: Final = "/api/internal/shutdown"
FORBIDDEN_CODE: Final = "FORBIDDEN"
INTERNAL_ERROR_CODE: Final = "INTERNAL_ERROR"
SHUTTING_DOWN_STATUS: Final = "shutting_down"

# 只认这三枚：uvicorn 绑 127.0.0.1 时是前两枚；IPv4-mapped 形式是某些栈拿到的对端形状。
LOOPBACK_CLIENT_HOSTS: Final = frozenset({"127.0.0.1", "::1", "::ffff:127.0.0.1"})

# 退出信号与 `entry.install_shutdown_handlers` 装的是同一族：Windows 用 SIGBREAK
# （CTRL_BREAK 的等价物），其余平台退回 SIGTERM。两者都在那份处理器表里。
SHUTDOWN_SIGNAL: Final = getattr(signal, "SIGBREAK", signal.SIGTERM)

router = APIRouter()

_shutdown_lock = Lock()
_shutdown_requested = False


def _trigger_shutdown() -> None:
    """把本进程按"收到退出信号"处理（幂等）。

    Why 独立成模块级函数：单测可以 monkeypatch 它来断言"路由确实触发了退出"，
    而不在测试进程里真的 raise 信号。判据与线上同源——路由只调这一个出口。

    幂等放在这里而不是路由里：信号处理器第一次跑完会把三个信号恢复成 SIG_DFL，
    第二次 raise 会直接终止进程、跳过 `entry.py` 的 finally（没有 clean-exit 标记）。
    """
    global _shutdown_requested
    with _shutdown_lock:
        if _shutdown_requested:
            return
        signal.raise_signal(SHUTDOWN_SIGNAL)
        _shutdown_requested = True


def _forbidden(message: str) -> JSONResponse:
    return JSONResponse(
        status_code=HTTPStatus.FORBIDDEN,
        content={"code": FORBIDDEN_CODE, "message": message},
    )


def _is_loopback(request: Request) -> bool:
    client = request.client
    return client is not None and client.host in LOOPBACK_CLIENT_HOSTS


def _nonce_matches(request: Request) -> bool:
    expected = os.environ.get(GATEWAY_NONCE_ENV_VAR, "")
    received = request.headers.get(GATEWAY_NONCE_HEADER_NAME, "")
    if not expected or not received:
        return False
    # Why 先编码成 bytes：compare_digest 对含非 ASCII 的 str 会抛 TypeError，
    # 而请求头是外部输入——宁可判不符，也不能把 403 变成 500。
    return hmac.compare_digest(received.encode("utf-8"), expected.encode("utf-8"))


@router.post(INTERNAL_SHUTDOWN_ROUTE_PATH, status_code=HTTPStatus.ACCEPTED)
async def request_shutdown(request: Request) -> Response:
    """受理一次"优雅退出"请求；只对 loopback + 正确 nonce 生效。"""
    if not _is_loopback(request):
        logger.warning("internal shutdown rejected: non-loopback client")
        return _forbidden("internal shutdown is loopback-only")
    if not _nonce_matches(request):
        # 不打印收到的值：它是外部输入，日志只记"不符"。
        logger.warning("internal shutdown rejected: gateway nonce mismatch")
        return _forbidden("gateway nonce mismatch")
    try:
        _trigger_shutdown()
    except Exception:  # noqa: BLE001 —— 触发失败要响亮，且不能谎报 202
        logger.error("internal shutdown trigger failed", exc_info=True)
        return JSONResponse(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            content={"code": INTERNAL_ERROR_CODE, "message": "shutdown trigger failed"},
        )
    logger.info("internal shutdown accepted: raising %s", SHUTDOWN_SIGNAL.name)
    return JSONResponse(
        status_code=HTTPStatus.ACCEPTED,
        content={"status": SHUTTING_DOWN_STATUS},
    )


__all__ = [
    "INTERNAL_SHUTDOWN_ROUTE_PATH",
    "LOOPBACK_CLIENT_HOSTS",
    "SHUTDOWN_SIGNAL",
    "request_shutdown",
    "router",
]
