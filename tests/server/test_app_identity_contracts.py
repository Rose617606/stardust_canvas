"""`server.app` 的身份契约数据：五个错误码＋守卫的 409/428 错误体文案。

错误码是客户端分流协议的一部分，守卫文案是用户可见错误提示；两条都保持不变，
这里用行为入口（`map_error_to_http` 与导出常量）钉住，改名/改词会当场红。
"""

from __future__ import annotations

from canvas.errors import (
    CanvasDestructiveSaveRejectedError,
    CanvasInvalidSaveRejectedError,
    CanvasStaleVersionRejectedError,
    CanvasWriterFenceRequiredError,
    WorkspaceIdentityMismatchError,
)
from server.app import (
    _WORKSPACE_IDENTITY_MISMATCH_BODY,
    _WORKSPACE_IDENTITY_REQUIRED_BODY,
    map_error_to_http,
)


def test_error_code_strings_are_pinned() -> None:
    assert map_error_to_http(CanvasInvalidSaveRejectedError([])) == (
        409,
        "CANVAS_INVALID_SAVE_REJECTED",
    )
    assert map_error_to_http(CanvasDestructiveSaveRejectedError(3, 2, [], [], "missing_deletion_evidence")) == (
        409,
        "CANVAS_DESTRUCTIVE_SAVE_REJECTED",
    )
    assert map_error_to_http(CanvasStaleVersionRejectedError(
        reason="stale_version", provided_version="v1", expected_version="v2"
    )) == (
        409,
        "CANVAS_STALE_VERSION_REJECTED",
    )
    assert map_error_to_http(WorkspaceIdentityMismatchError()) == (
        409,
        "WORKSPACE_IDENTITY_MISMATCH",
    )
    assert map_error_to_http(CanvasWriterFenceRequiredError()) == (
        428,
        "CANVAS_WRITER_FENCE_REQUIRED",
    )


def test_guard_error_bodies_are_pinned() -> None:
    assert _WORKSPACE_IDENTITY_MISMATCH_BODY == {
        "statusCode": 409,
        "error": "Conflict",
        "code": "WORKSPACE_IDENTITY_MISMATCH",
        "message": (
            "The gateway belongs to a different workspace. Refresh the runtime and retry."
        ),
    }
    assert _WORKSPACE_IDENTITY_REQUIRED_BODY == {
        "statusCode": 428,
        "error": "Precondition Required",
        "code": "WORKSPACE_IDENTITY_REQUIRED",
        "message": (
            "Workspace identity is required. Refresh the workspace runtime and retry."
        ),
    }
