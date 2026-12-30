r"""M9 · 撤销栈 —— 一条路由（撤销执行入口）。

| 路由 | 状态码 | 处理器 | 服务体 |
|---|---|---|---|
| `POST /api/operations/undo` | **201**（成功）/ **207**（partial）/ **409**（空栈、path-conflict）/ **410**（expired） | `operations_undo_route` | `canvas/undo.py` 的撤销执行器 |

## ★ 三个失败分支不配 201

| 分支 | 状态码 | 体 | 依据 |
|---|---|---|---|
| `expired` | **410 Gone** | `{code:"UNDO_TARGET_EXPIRED", message}` | RFC 9110 15.5.11 节：资源原来在、现在不在 |
| `path-conflict` | **409 Conflict** | `{code:"UNDO_PATH_CONFLICT", message}` | RFC 9110 15.5.10 节：与当前状态冲突（与空栈同码，前端按 `code` 分） |
| `partial` | **207 Multi-Status** | 业务体 `{ok:false,errorType:"partial",restored,failed}` | RFC 4918 11.1 节；同仓 `server/routers/file_writes.py` 的 `ADOPT_PATH` 分支也回 207（`errors` 非空） |
| `empty-stack` | **409 Conflict** | `{code:"UNDO_STACK_EMPTY", message}` | 见下节 |
| `unknown`（执行期兜底） | **201**（保持现状） | `{ok:false,errorType,errorMessage}` | 前三格已更正；执行期兜底另行处理 |

**为什么用 2xx 而不是 4xx**：`partial` 的语义是"一部分复原成功"，
调用方按 `res.ok`（200–299）判真的既有读法**天然成立**；翻 4xx 会让前端丢掉
"复原回来的那一半仍要刷新"的语义（本仓两个消费者都按 `response.ok` 分流）。
`errors`/`failed` 非空由体里的 `ok:false` + `failed[]` 表达，不是状态码表达。

**`path-conflict` 在当前逆操作实现下不可达**：四个逆操作全走
`os.replace`（win32 是 `MoveFileEx(MOVEFILE_REPLACE_EXISTING)`，覆盖语义）或
`_remove_tree_force`（force/ignore_errors）——Windows 核对冲突撞 `EACCES`（errno 13），
POSIX 的 `rename` 冲突是 `EISDIR`/`ENOTEMPTY`，**没有一条路径给 `EEXIST`**。
**映射保留**（契约完整，未来换逆操作实现时不用再改），
用例用控制器桩钉映射，不硬造 EEXIST。

## 空栈不配 201

旧契约里 `@Post(...)` 没有 `@HttpCode` ⇒ 按方法取默认 **201**（见下节），
于是**空栈也回 201** + `{ok:false, errorType:"empty-stack"}`。
**那是"成功码配失败体"**：调用方按状态码分流（`res.ok` = 200–299）时会把
"没得撤"当成功，体里的 `ok:false` 只有愿意再读一层的调用方才看得到。

现在的两条分支：

| 分支 | 状态码 | 体 |
|---|---|---|
| 撤销成功 | **201**（POST 默认，保留） | `{ok:true, restored:[…]}` |
| 空栈（`errorType:"empty-stack"`） | **409 Conflict** | `{code:"UNDO_STACK_EMPTY", message:"Undo stack is empty"}` |

**为什么选 409**（RFC 9110 15.5.10 节）：409 = "请求与目标资源的**当前状态**冲突"，
空栈正是"当前状态不允许这个操作"。不是 404（路由存在；撤销也没有可寻址的资源路径，
404 会被读成"接口没了"），不是 400（空体/无体/带体都放行，请求本身没坏，见下节）。
本仓既有 409 也全用在"当前状态不允许"（`CANVAS_*_SAVE_REJECTED` /
`WORKSPACE_IDENTITY_MISMATCH`，`server/http_errors.py`），语义同族。

**体形状**按本边界约定：`server/http_errors.py::error_response` 的兜底体
`{code, message}`（`code` 在前、无 `statusCode`）。前端 `web/src/files/FilePanel.tsx`
的两处消费者在**非 2xx 分支读 `message`**——所以 409 有原因上屏，
不会静默、也不会当成功。

## 路径

`@Controller()`（**空前缀**）+ `@Post(OPERATIONS_UNDO_PATH)`，
而 `OPERATIONS_UNDO_PATH = "/api/operations/undo"`——整条写在方法装饰器里。
网关**没有 `setGlobalPrefix`** ⇒ 线上就是这一串。

## 成功路径的状态码是 **201**、不是 200

`@Post(...)` 上没有 `@HttpCode`，于是走框架的"按方法取默认"：POST 默认 **201**（CREATED），
且状态码在**处理器之前**就写进响应。空栈那一支回 409（见上节）——这个 201 只描述成功路径。

## 请求体：**没有 DTO 闸**

处理器没有参数元数据（paramtypes 为空）⇒ **一个参数都不收**，body 被整个忽略。
全局 `ValidationPipe` 那一层也**不参与**（空 paramtypes 在它的排除名单里）。

⚠️ 渲染端发的是 **`Content-Type: application/json` + 空体**（POST，**没有 `body` 字段**）。
JSON 请求体解析器对空体有专门的短路：空体在 `strict` 检查之前就被收下成 `{}`，
所以不是 400。本文件**不加任何体校验**，这条路才通。
**这个形状有用例钉住**（`test_空体与无体都放行_渲染端就是这么发的`）。

## 接线的两行（`app.py`）

```python
from server.routers.undo import router as undo_router
app.include_router(undo_router)
```

与 `media_files.py` **不同**：那条从 `app.state.canvas_service` 取服务，这一条也需要
（工作区根 + `Vault`）——所以**不是零依赖 router**，但**不需要工厂函数**：
两个装配入口都从 `request.app.state` 走，与 `server/routers/media_files.py` 的 `_service`
同一形状（同 `server/routers/nodes_group.py`）。

★ **本 router 没有路径冲突**（`/api/operations/undo` 与既有任何一条都不撞），
所以**没有包含次序要求**。
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any, Final

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from canvas import undo

logger = logging.getLogger(__name__)

router = APIRouter()

# 撤销端点路径，取自服务层常量。
UNDO_PATH: Final = undo.OPERATIONS_UNDO_PATH

# POST 的默认状态码：成功路径是 201（框架按请求方法取默认，且在处理器之前写入）。
# 撤销执行入口没有 `@HttpCode` ⇒ 成功路径是 201。
# ★ 空栈那一支回 409（见模块 docstring）——这个常量只描述成功路径。
UNDO_SUCCESS_STATUS_CODE: Final = 201

# 空栈那一格：失败不许配成功码。
# 409 = RFC 9110 15.5.10 节 "request conflicts with the current state of the target resource"。
UNDO_EMPTY_STACK_STATUS_CODE: Final = 409
UNDO_EMPTY_STACK_CODE: Final = "UNDO_STACK_EMPTY"
UNDO_EMPTY_STACK_MESSAGE: Final = "Undo stack is empty"

# ── 三个失败分支不配 201 ─────────────────────────────────────────
# `expired` ⇒ 410 Gone（RFC 9110 15.5.11 节）：撤销目标原来在、现在不在。
UNDO_EXPIRED_STATUS_CODE: Final = 410
UNDO_EXPIRED_CODE: Final = "UNDO_TARGET_EXPIRED"
UNDO_EXPIRED_MESSAGE: Final = "Undo target no longer exists"
# `path-conflict` ⇒ 409 Conflict（RFC 9110 15.5.10 节）——与空栈同码不同因，
# 前端只能按体里的 `code` 分流（见模块 docstring）。
UNDO_PATH_CONFLICT_STATUS_CODE: Final = 409
UNDO_PATH_CONFLICT_CODE: Final = "UNDO_PATH_CONFLICT"
UNDO_PATH_CONFLICT_MESSAGE: Final = "撤销目标路径已存在"
# `partial` ⇒ 207 Multi-Status（RFC 4918 11.1 节；同仓 `server/routers/file_writes.py`
# 的 `ADOPT_PATH` 分支）：属 2xx，调用方按 `response.ok` 判真的读法不变，体保留业务形状。
UNDO_PARTIAL_STATUS_CODE: Final = 207


def _undo_error_body(
    code: str, fallback_message: str, body: Mapping[str, Any]
) -> dict[str, str]:
    """非 2xx 体走本仓 `{code,message}` 约定；有服务层原因就原样带上屏。

    Why 不把 `{ok:false,errorType}` 混进非 2xx 体：非 2xx 只有一种形状
    （空栈那一格立的规矩），调用方不用按状态码猜两种体。
    """
    reason = body.get("errorMessage")
    message = reason if isinstance(reason, str) and reason else fallback_message
    return {"code": code, "message": message}


def _service(request: Request) -> Any:
    """这个 app 上那**唯一**一个画布服务。

    与 `server/routers/media_files.py` 的 `_service` 同一形状（服务从 `app.state` 取）——
    服务实例给出两样：工作区根（`workspace_dir`）与资产库（`vault`，只在
    `duplicate` 的逆操作里被用到一次）。
    """
    return request.app.state.canvas_service


@router.post(UNDO_PATH, response_model=None)
async def operations_undo_route(request: Request) -> Response:
    """`POST /api/operations/undo` → 撤销栈顶那一项。

    **不做任何事前的键/体校验**：处理器不收参数，多一个键、空体、无体都放行。

    Why 每次请求绑一次 `vault`：撤销链深处（`executeAtomic` 的 `duplicate` 支）要用到
    资产库，而本仓没有依赖注入容器，只能走 `canvas/undo.py` 的进程级绑定。
    绑失败**不抛**：资产库起不来时 warn 后跳过行清除，撤销本身继续。

    ★ 空栈那一格回 **409 + `{code,message}`**（判据见模块 docstring）。判据只看业务键
    `ok` / `errorType`（`canvas.undo.EMPTY_STACK_ERROR_TYPE`），不按文案猜。

    ★ `expired`→**410**、`path-conflict`→**409**、`partial`→**207**（体保留业务形状）；
    `unknown` 仍 201。
    """
    service = _service(request)
    try:
        undo.set_undo_vault(service.vault)
    except Exception as error:  # noqa: BLE001 —— 绑定失败按 warn 后继续
        logger.warning("undo vault binding failed; row purge will be skipped: %s", error)

    body = await undo.undo_controller.undo(str(service.workspace_dir))
    if body.get("ok") is False:
        error_type = body.get("errorType")
        if error_type == undo.EMPTY_STACK_ERROR_TYPE:
            # Why 用本仓错误体形状而不是业务体：状态码已经是 409（非 2xx），
            # 调用方按统一约定读 `{code,message}`；把 `{ok:false,errorType}` 混进来
            # 会让"非 2xx 体"有两种形状（前端按 `message` 读原因的读法也会漏掉）。
            return JSONResponse(
                status_code=UNDO_EMPTY_STACK_STATUS_CODE,
                content={
                    "code": UNDO_EMPTY_STACK_CODE,
                    "message": UNDO_EMPTY_STACK_MESSAGE,
                },
            )
        if error_type == undo.EXPIRED_ERROR_TYPE:
            return JSONResponse(
                status_code=UNDO_EXPIRED_STATUS_CODE,
                content=_undo_error_body(
                    UNDO_EXPIRED_CODE, UNDO_EXPIRED_MESSAGE, body
                ),
            )
        if error_type == undo.PATH_CONFLICT_ERROR_TYPE:
            return JSONResponse(
                status_code=UNDO_PATH_CONFLICT_STATUS_CODE,
                content=_undo_error_body(
                    UNDO_PATH_CONFLICT_CODE, UNDO_PATH_CONFLICT_MESSAGE, body
                ),
            )
        if error_type == undo.PARTIAL_ERROR_TYPE:
            # Why 体不换成 `{code,message}`：207 是 2xx，前端/toast 仍按业务体
            # 枚举 `restored` ＋ `failed`，换形状会让"哪一半复原了"从上屏文案里消失。
            return JSONResponse(status_code=UNDO_PARTIAL_STATUS_CODE, content=body)
    return JSONResponse(status_code=UNDO_SUCCESS_STATUS_CODE, content=body)


__all__ = [
    "UNDO_EMPTY_STACK_CODE",
    "UNDO_EMPTY_STACK_MESSAGE",
    "UNDO_EMPTY_STACK_STATUS_CODE",
    "UNDO_EXPIRED_CODE",
    "UNDO_EXPIRED_MESSAGE",
    "UNDO_EXPIRED_STATUS_CODE",
    "UNDO_PARTIAL_STATUS_CODE",
    "UNDO_PATH_CONFLICT_CODE",
    "UNDO_PATH_CONFLICT_MESSAGE",
    "UNDO_PATH_CONFLICT_STATUS_CODE",
    "UNDO_PATH",
    "UNDO_SUCCESS_STATUS_CODE",
    "operations_undo_route",
    "router",
]
