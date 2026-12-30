r"""水印开关——`POST /api/watermark/config` 的路由半面。

| 本条 | 说明 |
|---|---|
| `POST api/watermark/config` ＋ **`@HttpCode(200)`** | 显式 200，不是 201 |
| 处理函数全文 5 行 | 见本文件 `watermark_config_route` |
| 开关：进程内存、默认开 | 见 `canvas/watermark_apply.py` 的 `WatermarkApply` |
| 值变化才记日志 | 在 `canvas/watermark_apply.py` 的 `WatermarkApply.set_enabled` 里 |

## 两条关键语义（别"修好"它）

1. **整包宽收**：`@Body()` 无 DTO（paramtype `Object`）⇒ 全局 ValidationPipe
   对 `Object` metatype **整段跳过**——多带的键**不会被 400 拒**、也不会被白名单剥。
2. **`enabled === undefined ⇒ true`；否则 `Boolean(enabled)`**：JSON 里 `null`
   不是 undefined ⇒ 关；`0 / "" / false` ⇒ 关；`"0" / [] / {}` ⇒ 开（JS 真值）。

执行体在 `canvas.watermark_apply`（定案 4：本文件只交「开关路由＋执行体＋素材」，
挂链不做）。服务装配照 `asset_center.py` 族的懒建挂 `app.state`。

## 接线（本文件不碰 `server/app.py`）

```python
from server.routers.watermark_config import router as watermark_config_router
app.include_router(watermark_config_router)
```
"""

from __future__ import annotations

import json
from typing import Any, Final, Mapping

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from canvas.watermark_apply import WatermarkApply, js_boolean
from server import app as server_app

router = APIRouter()

# ── 路径（装饰器参数；自带 `api/`）──────────────────────────────────────

WATERMARK_CONFIG_ROUTE: Final = "/api/watermark/config"

# `server.app` 同值常量（重复定义的理由同 `src/server/routers/media_edit.py` 的 `MEDIA_EDIT_FFMPEG_TIMEOUT_MS`）。
INVALID_JSON_CODE: Final = "INVALID_JSON"

# 请求体上限：`/api/watermark/*` 不在任何专属限额名单，落全局默认 100KB。
JSON_BODY_LIMIT_BYTES: Final = 102_400

ENABLED_KEY: Final = "enabled"


def _watermark_service_for_app(app: Any) -> WatermarkApply:
    """服务装配（懒建挂 `app.state`，asset_center 族同一法）。

    Why 挂 app.state 而不是模块级单例：测试的多个 app 互不串台（同一份
    WatermarkApply 会让 A 工作区的开关漂进 B 工作区的用例）；生产一个
    进程一个 app，行为与进程级单例等价。

    ★ 时机差异（已记录）：素材解析／SVG 栅格化／`[summary]` 日志随服务构造跑一次；
    本文件把构造推迟到**首个请求**。缺栅格化器时只 warn、行为等价——差别只在
    「开机日志」变成「首调日志」。
    """
    service = getattr(app.state, "watermark_apply_service", None)
    if service is None:
        service = WatermarkApply()
        app.state.watermark_apply_service = service
    return service


def _watermark_service(request: Request) -> WatermarkApply:
    """路由层那一格：`request.app` 就是上面那个 app。"""
    return _watermark_service_for_app(request.app)


async def _read_payload(
    request: Request,
) -> tuple[Mapping[str, Any], JSONResponse | None]:
    """读体 → `json.loads`；上限 100KB；非法 JSON ⇒ 400。

    零长度体 ⇒ `{}`（`enabled` 缺 ⇒ 开）。非对象体（数组／串／数字／null）同样
    折成 `{}`——非对象体在 JS 里取不到 `enabled` ⇒ 开（见模块头语义 2）。
    """
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > JSON_BODY_LIMIT_BYTES:
            return {}, server_app._payload_too_large()
        chunks.append(chunk)
    raw = b"".join(chunks)
    if not raw:
        return {}, None
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError):
        return {}, JSONResponse(status_code=400, content={"code": INVALID_JSON_CODE})
    if not isinstance(payload, Mapping):
        return {}, None
    return payload, None


@router.post(WATERMARK_CONFIG_ROUTE)
async def watermark_config_route(request: Request) -> Response:
    r"""`POST /api/watermark/config`。

    状态码 200 由 FastAPI 的 POST 缺省持有——正好对应 `@HttpCode(200)`；
    处理函数五个分支，按模块头两条语义实现。
    """
    service = _watermark_service(request)
    payload, failure = await _read_payload(request)
    if failure is not None:
        return failure
    # 键在与否是唯一分叉：键缺席 ⇒ 开；否则按 JS 真值折算
    # （JSON 的 null 不是 undefined）。
    if ENABLED_KEY not in payload:
        enabled = True
    else:
        enabled = js_boolean(payload[ENABLED_KEY])
    service.set_enabled(enabled)
    return {"ok": True, "enabled": enabled}


__all__: list[str] = [
    "INVALID_JSON_CODE",
    "WATERMARK_CONFIG_ROUTE",
    "router",
]
