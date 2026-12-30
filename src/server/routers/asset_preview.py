r"""资产悬停卡预览 —— 三条路由。

| 路由 | 状态码 | 服务体 |
|---|---|---|
| `GET /api/asset/text-preview` | 200 | `asset_preview.text_preview` |
| `GET /api/internal/document/read` | 200 | `asset_preview.document_read` |
| `GET /api/asset/{asset_id}/metadata` | 200 | `asset_preview.metadata` |

三条路由的线上路径就是上表那三串。

## 控制器层只做三件事

1. **`?? ""` 只挡 `null`/`undefined`**：缺席（`_query_value` 回 `None`）才翻成
   `""`；`?path=` 送来的是**真空串**，仍是空串。两者都落 `unsupported`，
   但判据不同（前者是"没给"，后者是"给了空串"）。
2. **`Number(…)` 走 `number_parse.parse_number`**：`Number()` 只容忍 ECMAScript 空白、
   且 `Number.isInteger(0.0)` 为真。**不要用 `float()`**：`?chars=0x10` 按
   `Number()` 语义是 **16**（非十进制字面量），而 `float("0x10")` 会抛。
3. **`metadata` 的 `id` 是路径参数**，永远是个串——没有 `Number` 那一层。

## 出网形状

**这三条路由没有一条 4xx/5xx**：失败一律 200 + `{ok:false, reason}`。
`reason` 的取值域（`asset_preview` 的 `REASON_*` 常量）：

| reason | 什么时候 |
|---|---|
| `unsupported` | 路径没给/空串/越界/不是常规文件/扩展名不认（**同一格**） |
| `not-found` | `stat` 抛（路径合法但文件不在） |
| `too-large` | `size > 50MB` |
| `parse-error` | 解析器在、但读不动这个文件 |
| `invalid-offset` | 分页越界（**带 `message`，是这三条里唯一带第三个键的**） |
| `asset-not-found` | `id` 空 / 资产行不在 |
| `asset-unavailable` | 文件不在盘上（`status != "active"` 或 `resolve` 回空） |
| `<异常消息>` | 库读不出来——异常消息原样作 reason |

## 查询参数重复（`?path=a&path=b`）

与 `files_read._query_value` 的既有口径一致：
**单个 → `str`、重复 → `list`、缺席 → `None`**，数组**原样交给下游**。
三条路由对数组的落点（按核对）：

- `path` → `safeResolve` 抛 TypeError → 被 `catch` 吞掉 → `unsupported`
  （与"没给"都落 `unsupported`、**来路不同**）；
- `chars` / `offset` / `limit` → `Number(数组)` 是 **NaN** → 走各自的默认值
  （`Number(["1","2"])` 是 `NaN`，`Number(["200"])` 才是 `200`——
  而重复参数给数组时**至少两个元素**，所以恒 NaN）。

## 接线两行（`app.py`，**由「接线包」统一做——本包不许碰**）

```python
from server.routers.asset_preview import router as asset_preview_router
app.include_router(asset_preview_router)
```

本 router 不依赖服务实例参数（工作区根与资产库都从
`request.app.state.canvas_service` 取，与 `media_files.py` / `files_read.py`
同一口径），所以**直接挂 `router`**，不是工厂函数。

## 未建（本包范围外）

- 模块级 DI 装配不建：本仓用 FastAPI 显式传参（服务实例从
  `request.app.state.canvas_service` 取）。
- PDF / DOCX 两支的**解析器**：见 `canvas/asset_preview.py` 模块头。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from canvas.asset_center.workspace_path import WorkspacePaths
from canvas.asset_preview import document_read, metadata, text_preview
from canvas.number_parse import parse_number

router = APIRouter()

TEXT_PREVIEW_PATH = "/api/asset/text-preview"
DOCUMENT_READ_PATH = "/api/internal/document/read"
ASSET_METADATA_PATH = "/api/asset/{asset_id}/metadata"


def _service(request: Request) -> Any:
    """这个 app 上那**唯一**一个画布服务（`media_files` 同名助手同一理由）。"""
    return request.app.state.canvas_service


def _query_value(request: Request, name: str) -> Any:
    """查询参数的形状：单个值 → `str`；重复 → `list`；缺席 → `None`。数组
    **原样交给下游**（各参数的落点见模块 docstring）。★ **同族另有一份**在
    `server/routers/files_read.py` 的 `_query_value`；两处体相同，收编需改代码，
    暂不合并。"""
    values = request.query_params.getlist(name)
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    return values


def _workspace(request: Request) -> WorkspacePaths:
    """工作区根取自 `canvas_service.workspace_dir`（`src/canvas/service.py` 的
    `Canvas.workspace_dir`）。

    Why 用 `asset_center.workspace_path.WorkspacePaths` 而不是
    `media_files.safe_resolve`：后者在词法层之外多一层 `realpath`、错误类型是
    `PathTraversalError`；这三条路由只需要词法层。
    """
    return WorkspacePaths(str(_service(request).workspace_dir))


def _assets(request: Request) -> Any:
    """资产库取自 `canvas_service.vault`（`src/canvas/service.py` 的
    `Canvas.vault` 属性，类型 `Vault`）。

    **不另建 `Vault` 实例**：同一个 `vault.json` 只能有一个写者实例。
    """
    return _service(request).vault


@router.get(TEXT_PREVIEW_PATH)
async def text_preview_route(request: Request) -> Any:
    """`GET api/asset/text-preview` → `{ok:true, text, truncated, totalChars}`。"""
    return text_preview(
        _workspace(request),
        _query_value(request, "path"),
        parse_number(_query_value(request, "chars")),
    )


@router.get(DOCUMENT_READ_PATH)
async def document_read_route(request: Request) -> Any:
    """`GET api/internal/document/read` → `{ok, lines, offset, totalLines, more}`。

    ◐ `.pdf` / `.docx` 现在恒回 `{ok:false, reason:"unsupported"}`（解析器缺席，
    见 `canvas/asset_preview.py` 模块头）。
    """
    return document_read(
        _workspace(request),
        _query_value(request, "path"),
        parse_number(_query_value(request, "offset")),
        parse_number(_query_value(request, "limit")),
    )


@router.get(ASSET_METADATA_PATH)
async def asset_metadata_route(request: Request, asset_id: str) -> Any:
    """`GET /api/asset/{asset_id}/metadata` → `{ok:true, metadata}`。"""
    return metadata(str(_service(request).workspace_dir), _assets(request), asset_id)


__all__ = [
    "ASSET_METADATA_PATH",
    "DOCUMENT_READ_PATH",
    "TEXT_PREVIEW_PATH",
    "asset_metadata_route",
    "document_read_route",
    "router",
    "text_preview_route",
]
