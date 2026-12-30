"""撤销栈的契约数据：错误类型值、失败路径字段与删除缓冲目录。

这些值被路由/客户端直接读，改名会改协议；用字面量钉住，避免常量漂移。
"""

from __future__ import annotations

import errno
import os

import pytest

from canvas.undo import (
    DELETE_UNDO_TTL_MS,
    EMPTY_STACK_ERROR_TYPE,
    EXPIRED_ERROR_TYPE,
    OPERATION_STACK_DEPTH,
    OPERATIONS_UNDO_PATH,
    PARTIAL_ERROR_TYPE,
    PATH_CONFLICT_ERROR_TYPE,
    TRASH_BUFFER_DIRNAME,
    UNKNOWN_ERROR_TYPE,
    UnhandledAtomicOpTypeError,
    classify_error,
    path_for_failure,
)


def test_error_type_values_and_timing_are_pinned() -> None:
    assert EMPTY_STACK_ERROR_TYPE == "empty-stack"
    assert EXPIRED_ERROR_TYPE == "expired"
    assert PATH_CONFLICT_ERROR_TYPE == "path-conflict"
    assert PARTIAL_ERROR_TYPE == "partial"
    assert UNKNOWN_ERROR_TYPE == "unknown"
    assert OPERATION_STACK_DEPTH == 10
    assert DELETE_UNDO_TTL_MS == 10_000
    assert OPERATIONS_UNDO_PATH == "/api/operations/undo"


def test_classify_error_maps_machine_codes() -> None:
    class Coded(Exception):
        def __init__(self, code: str) -> None:
            self.code = code

    assert classify_error(Coded("ENOENT")) == "expired"
    assert classify_error(Coded("EEXIST")) == "path-conflict"
    assert classify_error(Coded("EACCES")) == "unknown"
    assert classify_error(OSError(errno.ENOENT, "missing")) == "expired"
    assert classify_error(ValueError("x")) == "unknown"


def test_path_for_failure_maps_ops_and_rejects_unknown() -> None:
    assert path_for_failure({"type": "rename", "to": "b"}) == "b"
    assert path_for_failure({"type": "move", "to": "c"}) == "c"
    assert path_for_failure({"type": "duplicate", "created": "d"}) == "d"
    assert path_for_failure({"type": "delete", "originalPath": "e"}) == "e"
    with pytest.raises(UnhandledAtomicOpTypeError) as raised:
        path_for_failure({"type": "nope"})
    assert str(raised.value).startswith("pathForFailure: unhandled atomic op type: ")


def test_trash_buffer_dirname_uses_platform_separator() -> None:
    expected = ".stardust" + chr(92) + "trash" if os.name == "nt" else ".stardust/trash"
    assert TRASH_BUFFER_DIRNAME == expected
