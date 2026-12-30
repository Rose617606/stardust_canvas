r"""A7 诊断包出口 —— `POST /api/diagnostics/bundle`（链E·可观测性第三笔）。

| 路由 | 状态码 | 干什么 |
|---|---|---|
| `POST /api/diagnostics/bundle` | **200** | 采集 → 打包 → 回 `{bundle_path, bytes, created_at}` 三键 |

**本文件是本仓新增出口**：路径、体形状、状态码都是本仓定的。
目标是「用户侧可观测 · 一键导出诊断包」。
前端按钮**不在本文件**（前端后接，接的就是这一条）。

## 三格口径

1. **一个参数都不读**：body／query 一概不看 ⇒ 落点无从被请求方影响
   （走 `server.diagnostics.bundle_dir()`：`resolve_log_dir()` 父级下的 `diagnostics/`）。
   "不传参数就不许任意路径写"在这一层是**结构**，不是校验。
2. **采集离开事件循环**：`collect_diagnostics` 是同步 I/O 重活，`asyncio.to_thread` 包着调
   （工程规范第 1 条）。`stat` 那一小跳同样包着——规矩不挑活儿大小。
3. **失败走统一错误体**：`server/http_errors.py::error_response`（`{code, message}`，
   与全仓其余路由同一条出口、同一条日志）；**不裸抛**。采集内部已经记过一条 error
   （含栈），这一层再记一条"哪条路由失败的"——两处各答一个问题，不算重复。

## 接线

`app.py` 里那两行（`from server.routers.diagnostics import router as diagnostics_router`
＋ `app.include_router(diagnostics_router)`）**本文件已加**（排最后，照 include 块的追加
约定）。**没有次序承重**：`/api/diagnostics/…` 是全表新前缀，三条吃斜杠的通配是
`/files/…`／`/api/thumbnail/…`／`/api/assets/…`，一条都够不到它。
"""

from __future__ import annotations

import asyncio
from typing import Any, Final

from fastapi import APIRouter

from server.diagnostics import bundle_dir, collect_diagnostics, utc_isoformat
from server.http_errors import error_response

DIAGNOSTICS_BUNDLE_PATH: Final = "/api/diagnostics/bundle"

router = APIRouter()


@router.post(DIAGNOSTICS_BUNDLE_PATH)
async def create_diagnostics_bundle() -> Any:
    """→ 200 ＋ `{bundle_path, bytes, created_at}`（三键，键序即此）。

    * `bundle_path`：**绝对路径**的 zip（用户要把它拖进聊天窗／邮件）。
    * `bytes`：包大小（字节）。
    * `created_at`：落盘时刻的 ISO-8601（UTC）——取包的 mtime，与 `manifest.json` 的
      `generatedAt` 同一个时间口径（`server.diagnostics.utc_isoformat`）。
    """
    try:
        dest_dir = await asyncio.to_thread(bundle_dir)
        bundle_path = await asyncio.to_thread(collect_diagnostics, dest_dir)
        stat = await asyncio.to_thread(bundle_path.stat)
    except Exception as error:  # noqa: BLE001 —— 统一转成 HTTP 映射
        return error_response(error, context="diagnostics bundle")
    return {
        "bundle_path": str(bundle_path),
        "bytes": stat.st_size,
        "created_at": utc_isoformat(stat.st_mtime),
    }


__all__ = [
    "DIAGNOSTICS_BUNDLE_PATH",
    "create_diagnostics_bundle",
    "router",
]
