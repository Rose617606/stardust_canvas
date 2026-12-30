r"""`python -m mcp_server` 的入口：起 stdio 服务器，跑到底。

## 用法

```powershell
# 缺省连 http://127.0.0.1:8001（本仓网关的既成端口）
.\.venv\Scripts\python.exe -m mcp_server

# 换基址 / 给会话 id（`canvas_group_recent_outputs` 的 x-session-id）
$env:STARDUST_CANVAS_BASE_URL = "http://127.0.0.1:8001"
$env:STARDUST_CANVAS_SESSION_ID = "<会话 id>"
.\.venv\Scripts\python.exe -m mcp_server
```

宿主的 MCP 客户端配置里，命令就是这两段（`command` + `args`），`env` 里给上面那两个变量。

## 为什么**只**写 stdout 给协议

stdio 运输把 stdout 整个吃掉当协议帧——任何一句 `print` 都会把它污染成解析错误。
所以本包的日志一律走 `logging`（默认落 **stderr**），`__main__` 里一行 `print` 都没有。
日志级别用 `STARDUST_MCP_LOG_LEVEL` 调（缺省 `INFO`）。
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from typing import Final

from mcp_server.text_norm import ascii_trim

DEFAULT_LOG_LEVEL: Final = "INFO"
LOG_LEVEL_ENV: Final = "STARDUST_MCP_LOG_LEVEL"


def _configure_logging() -> None:
    """日志配到 **stderr**（`stream=sys.stderr` 是显式的，不靠 basicConfig 的缺省）。"""
    level_name = ascii_trim(os.environ.get(LOG_LEVEL_ENV, DEFAULT_LOG_LEVEL)).upper()
    level = getattr(logging, level_name, None)
    if not isinstance(level, int):
        # 拼错的级别不该让服务器起不来，但也不许静默——说一句再退回缺省。
        level = logging.INFO
        logging.getLogger(__name__).warning(
            "unknown %s=%r; falling back to %s", LOG_LEVEL_ENV, level_name, DEFAULT_LOG_LEVEL
        )
    logging.basicConfig(
        stream=sys.stderr,
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def main() -> int:
    """跑起来（配置错误按"启动期喊出来"处理，退出码 2）。"""
    _configure_logging()
    from mcp_server.server import run_stdio

    try:
        asyncio.run(run_stdio())
    except ValueError as error:
        # 配置层的 ValueError（基址/超时读不出来）——启动期喊出来，别让它变成
        # 一条 agent 看不懂的栈。
        logging.getLogger(__name__).error("mcp_server cannot start: %s", error)
        return 2
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
