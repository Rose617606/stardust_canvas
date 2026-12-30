"""资产中心错误信封与异常族。

## 信封契约

- **信封三键** `{code, message, httpStatus}`——与仓库里其他边界的 `{code, message}`
  形状**不同**：本族自带第三键，消费方按它分支。
- **对象响应带 `code` 键**时用原码；额外字段**平铺**进信封、`statusCode` 剔除。
- **数组 message** 只保留字符串项、`"; "` 拼接——这是 DTO 校验错误进信封的通道。
- **非本族异常 → 恒 500** `{internal_error, "内部错误", 500}`；
  路由层对非本族异常记 warn 带栈。
- `ServiceUnavailableError`（bundle 抛的 503，`canvas.group_execution` 已有）
  在此按本族异常处理——它是信封的输入而不是本模块自造。

## 异常族

- `AssetCenterHttpError`：**状态码 ＋ 响应载荷**的错误形状，
  服务层抛出、路由层翻成信封；
- `BadRequestError` / `NotFoundError` / `PayloadTooLargeError`：
  上述形状的 400 / 404 / 413 三个子类。

⚠️ 已知差异：`err.message` 这一格——异常类把 `message` 置为 `str(response)`，
而不是取父类的 `message` 属性。只有当响应对象**没有字符串 message**（如 `{}`）
时才走到它——这一格有专门用例钉住。
"""

from __future__ import annotations

from typing import Any

from canvas.group_execution import ServiceUnavailableError

STATUS_TO_DEFAULT_CODE: dict[int, str] = {
    400: "invalid_request",
    404: "entity_not_found",
    409: "import_entity_conflict",
    413: "file_too_large",
    503: "asset_center_unavailable",
}
DEFAULT_INTERNAL_CODE = "internal_error"
DEFAULT_INTERNAL_MESSAGE = "内部错误"


class AssetCenterHttpError(Exception):
    """资产中心错误形状：状态码 + 响应载荷（服务层抛出、路由层翻信封）。"""

    def __init__(self, response: Any, status: int) -> None:
        super().__init__(str(response))
        self.response = response
        self.status = status
        self.message = str(response)

    def get_status(self) -> int:
        return self.status

    def get_response(self) -> Any:
        return self.response


class BadRequestError(AssetCenterHttpError):
    """请求不合法（400）。"""

    def __init__(self, response: Any) -> None:
        super().__init__(response, 400)


class NotFoundError(AssetCenterHttpError):
    """实体不存在（404）。"""

    def __init__(self, response: Any) -> None:
        super().__init__(response, 404)


class PayloadTooLargeError(AssetCenterHttpError):
    """载荷超限（413）——请求体超限那一格的载体。"""

    def __init__(self, response: Any) -> None:
        super().__init__(response, 413)


def build_asset_center_error_body(error: BaseException) -> dict[str, Any]:
    """把异常翻成信封三键 `{code, message, httpStatus}`。"""
    if isinstance(error, AssetCenterHttpError):
        status = error.get_status()
        raw = error.get_response()
    elif isinstance(error, ServiceUnavailableError):
        # bundle 抛的 503：异常类没有 `get_status`，取响应载荷走 `getResponse`。
        status = 503
        raw = error.getResponse()
    else:
        return {
            "code": DEFAULT_INTERNAL_CODE,
            "message": DEFAULT_INTERNAL_MESSAGE,
            "httpStatus": 500,
        }
    if isinstance(raw, dict) and "code" in raw:
        code = raw.get("code") if isinstance(raw.get("code"), str) else None
        message = (
            raw.get("message")
            if isinstance(raw.get("message"), str)
            else error.message
        )
        body: dict[str, Any] = {
            "code": (
                code
                if code is not None
                else STATUS_TO_DEFAULT_CODE.get(status, DEFAULT_INTERNAL_CODE)
            ),
            "message": message,
            "httpStatus": status,
        }
        for key, value in raw.items():
            if key in ("code", "message", "httpStatus", "statusCode"):
                continue
            body[key] = value
        return body
    default_code = STATUS_TO_DEFAULT_CODE.get(status, DEFAULT_INTERNAL_CODE)
    if isinstance(raw, str):
        message = raw
    elif isinstance(raw, dict) and "message" in raw:
        candidate = raw["message"]
        if isinstance(candidate, str):
            message = candidate
        elif isinstance(candidate, list):
            message = (
                "; ".join(item for item in candidate if isinstance(item, str))
                or error.message
            )
        else:
            message = error.message
    else:
        message = error.message
    return {"code": default_code, "message": message, "httpStatus": status}
