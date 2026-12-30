r"""环境自检出口 —— `GET /api/environment`（定案「首次启动环境检查」）。

**本文件不是闸**：环境缺项也回 200（`ok` 字段说缺什么），不拦截任何请求；后端
「本地轨响亮拒绝」一行未动。探针是同步 I/O 重活 ⇒ `asyncio.to_thread`。只有
"报告自己装配炸了"才走统一错误体 `{code, message}`。接线：`app.py` 两行本文件已加。
"""

from __future__ import annotations

import asyncio
from typing import Any, Final

from fastapi import APIRouter

from server import environment_report
from server.http_errors import error_response

ENVIRONMENT_ROUTE_PATH: Final = "/api/environment"
router = APIRouter()


@router.get(ENVIRONMENT_ROUTE_PATH)
async def get_environment_report() -> Any:
    """→ 200 ＋ 四格报告；缺项格带 `hint`，全绿时四个 `hint` 都是 `null`（零噪音）。"""
    try:
        return await asyncio.to_thread(environment_report.build_environment_report)
    except Exception as error:  # noqa: BLE001 —— 统一转成 HTTP 映射
        return error_response(error, context="environment report")
