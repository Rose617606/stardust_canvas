r"""M8 · 静态文件服务的第二条 —— 按资产 id 读工作区文件。

| 路由 | 状态码 | 处理器 | 服务体 |
|---|---|---|---|
| `GET /files/id/{asset_id}` | 200 / 404 | `serve_asset_file_by_id` | 本文件 + `canvas.vault.asset_resolve` |

路由前缀是 `/files`（**不带 `/api`**）。文件服务一共两条，住在两个文件里：

- **通配路径**：`server/routers/media_files.py` 的 `/files/{requested_path:path}`，
  按工作区相对路径取文件；
- **按资产 id**：本文件的 `ASSET_FILE_ROUTE`，按资产库里的记录取文件。

渲染端有真消费者：`web/src/files/filesApi.ts` 的 `assetFileUrl` 用
`ASSET_FILE_ROUTE_PREFIX` 拼出这条 URL。

## 处理器行为

| 步骤 | 本文件 |
|---|---|
| 资产 id → 资产行里的路径；查不到 / 盘上不在 → 404 空体 | `asset_resolve(...)` → `_not_found()` |
| `stat` 且必须是普通文件；否则 404 空体 | `_stat_regular_file(resolved_path)`（从 `media_files` 借用） |
| `?panorama_preview=clean` 未实现：记 warning，照发文件本身 | `_warn_unsupported_query` |
| `?w=` 且是图片 → Pillow 缩略图；非图片带 `w` 照发原字节 | `_serve_image_thumbnail` + `canvas.files_read_service.is_image_file` |
| 条件请求 + Range + 文件响应 | `_serve_static_file`（借用） |

★ **按 id 的路由比通配路径少两样**，这个"少"是行为的一部分：

1. **不需要 URL 路径的安全解析**：路径不是从 URL 拼出来的，而是资产行里的 `path`
   （`asset_resolve` 内部把工作区根和资产行的 `path` 拼接后判存在），
   所以这一条**没有 400 的两个出口**（越界 / 坏转义）。
2. **不做锚点新鲜度观察**：那只挂在通配路径那半边。

## ★★ 包含次序：本 router **必须排在 `media_files_router` 之前**

`media_files` 的 `/files/{requested_path:path}` 里 `path` 转换器**吃斜杠**，
所以它**也能匹配** `/files/id/<任何东西>`。Starlette 按注册次序取第一个命中 ⇒
两种次序是两种行为：

| 次序 | `GET /files/id/<真 assetId>` 的结果 |
|---|---|
| **本 router 在前**（要求的） | 200 + 资产字节 |
| 本 router 在后 | 被 `serve_workspace_file` 接走 → 把 `id/<assetId>` 当**工作区相对路径** → 文件不在 ⇒ **404 空体**（若工作区里恰好有这个路径的文件，**还会把错的文件发出去**） |

⇒ 这条约束不只在接线处生效：`tests/files_by_id_test.py` 有**两条**用例盯着它——
`test_次序判别_两种包含次序是两种行为`（两种次序摆出来，证明差别真实存在）与
`test_接线次序哨兵_必须排在media_files之前`（`app.py` 里出现 `files_by_id_router`
的那一刻，它会去核次序对不对）。

## 接线（`app.py`）

```python
from server.routers.files_by_id import router as files_by_id_router
app.include_router(files_by_id_router)      # ★ 必须排在下一行之前
app.include_router(media_files_router)
```
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Final

from fastapi import APIRouter, Request
from fastapi.responses import Response

from canvas.files_read_service import is_image_file
from canvas.image_thumbnail_service import (
    parse_image_thumbnail_width,
    workspace_thumbnail_dir,
)
from canvas.vault import asset_resolve

# ⚠️ 从同族 `media_files.py` 借五个私有助手（**跨 router 的私有 import 是本仓库既有做法**：
# `canvas_references.py` 借 `asset_center._asset_center_service_for_app` / `files_read._query_value`、
# `misc_ops.py` 借 `asset_tags._decode_body`）。
#
# Why 借而不是抄：按 id 路由的尾巴（stat + 条件请求 + Range + 文件响应的出网形状）
# 与通配路径那条**恒等**；抄一份 = 两处实现会各自漂；借一份 = 两条路由的出网形状由同一处决定。
from server.routers.files_read import _query_value
from server.routers.media_files import (
    _not_found,
    _serve_image_thumbnail,
    _serve_static_file,
    _stat_regular_file,
    _warn_unsupported_query,
)

logger = logging.getLogger(__name__)

router = APIRouter()

# 路径参数默认只匹配**单段**（`[^/]+`）；这里用 `{asset_id}` 而不是 `{asset_id:path}`，
# 所以 `/files/id/<含斜杠的东西>` 不会被这条接走。
ASSET_FILE_ROUTE: Final = "/files/id/{asset_id}"


def _service(request: Request) -> Any:
    """这个 app 上那**唯一**一个画布服务（`workspace_dir` == 工作区根，`.vault` == 资产库）。

    与 `media_files._service` 同一形状、同一理由：服务实例由 app 构造并挂在
    `state` 上，路由只取用，不自己造第二个写者。
    """
    return request.app.state.canvas_service


@router.get(ASSET_FILE_ROUTE, response_model=None)
async def serve_asset_file_by_id(request: Request, asset_id: str) -> Response:
    r"""`GET /files/id/{asset_id}` → 那个资产行的文件字节。

    两个 404 出口，**都是空体**：

    | 情形 | 本文件打的 warning |
    |---|---|
    | 资产行查不到 / 盘上文件不在 | `Asset not found: %s` |
    | 在盘上但**不是文件**（例如是个目录） | `Asset path is not a file: %s` |
    | stat 抛（"资产行说在、盘上没有"的竞态） | `Asset path is not a file: %s` |

    ⚠️ **后两格合并了**：`asset_resolve` 已经把"盘上在不在"判过一遍
    （`os.path.exists`），所以到得了 `_stat_regular_file` 的不是文件、就是竞态——
    两者都回 `None`，同一句 warning 收口。这一处合并是有意的：
    `_stat_regular_file` 对"不存在"与"不是普通文件"本来就不区分
    （那个函数自己的 Why 注释写了这条取舍）。

    ⚠️ **`asset_id` 不再解码一次**：Starlette 在路由匹配时已经把路径参数解过一遍，
    所以这里的 `asset_id` 就是解完的值，本路由不再自己做一次转义解析。
    """
    service = _service(request)
    resolved = asset_resolve(str(service.workspace_dir), service.vault, asset_id)
    if resolved is None:
        logger.warning("Asset not found: %s", asset_id)
        return _not_found()

    resolved_path = Path(resolved)
    stat_result = _stat_regular_file(resolved_path)
    if stat_result is None:
        logger.warning("Asset path is not a file: %s", asset_id)
        return _not_found()

    width = parse_image_thumbnail_width(_query_value(request, "w"))
    if width is not None and is_image_file(str(resolved_path)):
        # 缩略图只对图片生效；视频/音频带 `w` 照发原字节。
        response = await _serve_image_thumbnail(
            request,
            resolved_path,
            width,
            workspace_thumbnail_dir(service.workspace_dir),
        )
        if response is not None:
            return response

    _warn_unsupported_query(request)
    return _serve_static_file(request, resolved_path, stat_result)


__all__ = [
    "ASSET_FILE_ROUTE",
    "router",
    "serve_asset_file_by_id",
]
