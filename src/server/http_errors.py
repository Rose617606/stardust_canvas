"""异常 → 出网体。

规则一句话：**参数是对象时原样返回**——抛什么对象，体就是什么：异常被原样收下、
直接放行，最后按字面量书写顺序序列化。所以**键名、键序、文案三样都是契约**。

本模块把这条规则落到本仓库：一个异常 → 一个体，形状固定，集中一处。
8 个包的路由错误路径都调 `error_response`。

**只有五条体是结构化形状**；其余异常走本边界自己的 `{code, message}` 约定——
那一族的差异已记录。

⚠️ 两个 `CANVAS_*_SAVE_REJECTED` 码**不带 `_CODE` 后缀**：该后缀只是常量名
的一部分，过线的是它的**值**。
"""

import logging
from typing import Any, Literal

from fastapi.responses import JSONResponse

from canvas.errors import (
    CanvasDestructiveSaveRejectedError,
    CanvasInvalidSaveRejectedError,
    CanvasWriterFenceRequiredError,
    WorkspaceIdentityMismatchError,
)

logger = logging.getLogger(__name__)

ErrorWriter = Literal["controller", "internal_writer"]
"""谁在落盘。**分叉只影响 `message` 一句**——键集与键序完全一样。

| 值 | 场景 | 走这条的路由 |
|---|---|---|
| `"controller"` | 渲染端全量保存 | `POST api/canvas` |
| `"internal_writer"` | 服务端自己发起的改动 | `group` / `ungroup` / MCP 写等一切经写者落盘的路径 |

Why 要分：同一个 `CanvasDestructiveSaveRejectedError`，两处 catch 给出的
`message` **不是同一句**。少分这一叉，客户端就分不出"这次全量保存被拒"与
"组服务那次改动被拒"——它们连码都一样。
"""

_WRITER_PATHS: tuple[str, ...] = ("controller", "internal_writer")

CONFLICT_REASON_PHRASE = "Conflict"  # HTTP 语义短句，409 那一族固定用它
PRECONDITION_REQUIRED_REASON_PHRASE = "Precondition Required"  # 428 那一族用它

# 四个出网码（值即契约）。
CANVAS_DESTRUCTIVE_SAVE_REJECTED_CODE = "CANVAS_DESTRUCTIVE_SAVE_REJECTED"
CANVAS_INVALID_SAVE_REJECTED_CODE = "CANVAS_INVALID_SAVE_REJECTED"
WORKSPACE_IDENTITY_MISMATCH_CODE = "WORKSPACE_IDENTITY_MISMATCH"
CANVAS_WRITER_FENCE_REQUIRED_CODE = "CANVAS_WRITER_FENCE_REQUIRED"

# 破坏性拒绝的两句 `message`，按写者路径分叉：同一个异常，`controller`（渲染端
# 全量保存）与 `internal_writer`（服务端自己发起的改动）各拿一句。两路的键集与键序
# 完全一样，只有这一格不同（见上面 `ErrorWriter` 的说明）。
DESTRUCTIVE_SAVE_MESSAGE_BY_WRITER: dict[str, str] = {
    "controller": (
        "画布保存被拒绝：图元素在未获授权的"
        "删除操作下消失。"
    ),
    "internal_writer": (
        "画布变更被拦截：删除证明不完整。"
    ),
}

# 结构无效这一句（连同两条栅栏句）不按写者分叉：各自只有一个抛点，文案直接挂在
# 异常类型上（`canvas/errors.py`），这里只是取来用作 409 的 `message`。
_INVALID_SAVE_MESSAGE = (
    "画布保存被拒绝：图快照结构无效。"
)


def error_body(
    status_code: int,
    message: str,
    *,
    error: str | None = None,
    code: str | None = None,
    reason: str | None = None,
    current_node_count: int | None = None,
    incoming_node_count: int | None = None,
) -> dict[str, Any]:
    """按固定键序组装一个结构化错误体。

    线上键序固定为 `statusCode, error, code, reason, message,
    currentNodeCount, incomingNodeCount`。五个结构化体的调用点都按这个次序取键，
    各自带的键多少不同；`dict` 保插入序、`JSONResponse` 序列化不重排，所以
    这里写下的次序就是客户端读到的次序。

    可选键用 `None` 表示"这个体上没有该键"，而不是写成 `null`：这一族体没有
    `"code": null` 这种形状，缺项就是整个键缺席。留这个口子是为了
    `NotFound` / `BadRequest` 那一族（它们的体里没有 `code`）；将来若要把形状
    收窄，调用处不传即可，本函数不用改。

    注意：它只覆盖结构化五体。本边界自己的兜底体是 `{code, message}`
    （键按此序、没有 `statusCode`），见 `error_response`。
    """
    body: dict[str, Any] = {"statusCode": status_code}
    # 可选键按契约次序成对写入；`None` 表示整键缺席。
    for key, value in (("error", error), ("code", code), ("reason", reason)):
        if value is not None:
            body[key] = value
    body["message"] = message
    for key, value in (
        ("currentNodeCount", current_node_count),
        ("incomingNodeCount", incoming_node_count),
    ):
        if value is not None:
            body[key] = value
    return body


def _destructive_save_body(
    error: CanvasDestructiveSaveRejectedError, writer: str
) -> dict[str, Any]:
    """把破坏性拒绝收成两处共用的七键体。

    域对象上的属性是 `current_count` / `incoming_count`，出网键名要求驼峰
    `currentNodeCount` / `incomingNodeCount`。换算集中在这一处，域层不必为了
    一个 HTTP 契约改名。
    """
    message = DESTRUCTIVE_SAVE_MESSAGE_BY_WRITER[writer]
    return error_body(
        409,
        message,
        error=CONFLICT_REASON_PHRASE,
        code=CANVAS_DESTRUCTIVE_SAVE_REJECTED_CODE,
        reason=error.reason,
        current_node_count=error.current_count,
        incoming_node_count=error.incoming_count,
    )


def _structured_body(error: BaseException, writer: str) -> dict[str, Any] | None:
    """这五条能给出结构化体；其余返回 `None`（交兜底）。"""
    if isinstance(error, CanvasDestructiveSaveRejectedError):
        return _destructive_save_body(error, writer)
    if isinstance(error, CanvasInvalidSaveRejectedError):
        # **四个键**：没有 `reason`，也没有计数。
        # 异常上的 `issueSummary` 不出网，别"顺手续上"。
        return error_body(
            409,
            _INVALID_SAVE_MESSAGE,
            error=CONFLICT_REASON_PHRASE,
            code=CANVAS_INVALID_SAVE_REJECTED_CODE,
        )
    if isinstance(error, CanvasWriterFenceRequiredError):
        # 428 的语义短句是 `Precondition Required`，不是 `Conflict`。
        return error_body(
            428,
            str(error),
            error=PRECONDITION_REQUIRED_REASON_PHRASE,
            code=CANVAS_WRITER_FENCE_REQUIRED_CODE,
        )
    if isinstance(error, WorkspaceIdentityMismatchError):
        return error_body(
            409,
            str(error),
            error=CONFLICT_REASON_PHRASE,
            code=WORKSPACE_IDENTITY_MISMATCH_CODE,
        )
    return None


def error_response(
    error: BaseException,
    *,
    writer: ErrorWriter = "controller",
    context: str | None = None,
    retryable: bool | None = None,
) -> JSONResponse:
    """异常 → 出网响应。**路由的错误路径统一调这一个。**

    ```python
    except Exception as error:      # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="canvas save")
    ```

    `writer` 只在破坏性拒绝那一格用得上（见 `ErrorWriter`），缺省按控制器直落；
    经内部写者落盘的路由（`group` / `ungroup` / …）必须显式传 `"internal_writer"`，
    否则会拿到全量保存那句话。

    `retryable` 只在调用方**显式**给出时写进体：兜底体因此是
    `{code, message}` 或 `{code, message, retryable}`（键序 `code → message →
    retryable`）。缺省 `None` ＝ 不写该键——能不能重试是端点语义（只读/幂等口
    与写口判据不同），由路由自己说了算，本件不替它猜。

    500 的日志由本件记：这段判断原来散在十几处路由里，收拢后既少十几份漂的
    机会，也保证 500 不会漏掉日志。400/404/409/428 属于**被拒**（要改的是
    客户端输入），不记 `error`——把拒绝也打成故障，真故障就被淹了。
    """
    if writer not in _WRITER_PATHS:
        # 拼错 writer 会静默换掉一句话（同一个码两种处境，客户端只能靠这句话分辨）——
        # 正是本模块要消掉的情形，所以响亮拒绝，不回落默认值。
        raise ValueError(
            f"unknown error writer {writer!r}; expected one of {_WRITER_PATHS}"
        )

    body = _structured_body(error, writer)
    if body is None:
        # 兜底约定：`{code, message}`，键按此序，没有 `statusCode`。
        # Why 函数内导入：`server/app.py` 反向 import 本模块，模块级导入会成环；
        # 调用点就在 app 的路由里，走到这里时 app 必然已装载完毕。
        from server.app import map_error_to_http

        status_code, code = map_error_to_http(error)
        if status_code == 500:
            logger.error("%s failed", context or "canvas route", exc_info=True)
        content: dict[str, Any] = {"code": code, "message": str(error)}
        if retryable is not None:
            content["retryable"] = retryable
        return JSONResponse(status_code=status_code, content=content)

    if retryable is not None:
        # 结构化体是固定契约；只有显式要这一格的调用方才追加，缺省不动。
        body["retryable"] = retryable
    return JSONResponse(status_code=body["statusCode"], content=body)


__all__ = [
    "CANVAS_DESTRUCTIVE_SAVE_REJECTED_CODE",
    "CANVAS_INVALID_SAVE_REJECTED_CODE",
    "CANVAS_WRITER_FENCE_REQUIRED_CODE",
    "CONFLICT_REASON_PHRASE",
    "DESTRUCTIVE_SAVE_MESSAGE_BY_WRITER",
    "ErrorWriter",
    "PRECONDITION_REQUIRED_REASON_PHRASE",
    "WORKSPACE_IDENTITY_MISMATCH_CODE",
    "error_body",
    "error_response",
]
