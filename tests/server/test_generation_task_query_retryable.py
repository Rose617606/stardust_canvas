"""P-111b：`is_retryable_failure` 的瞬态/终态矩阵（端点分档）。

P-111b 的 52 条路由用例覆盖了终态 4xx，但把 429 分支改 false 仍全绿 ⇒ 瞬态 true
层没有测试牙。本件直接钉矩阵：true 必须 `is True`，false 必须 `is False`。
"""

from __future__ import annotations

import pytest

from server.routers import generation_task_query as query_module
from server.routers.generation_task_query import is_retryable_failure

TRUE_STATUS_CODES = (408, 429, 500, 503, 599)
FALSE_STATUS_CODES = (400, 401, 403, 404, 409, 422)


@pytest.mark.parametrize("status_code", TRUE_STATUS_CODES)
def test_瞬态状态码_可重试为true(status_code: int) -> None:
    assert is_retryable_failure(status_code, RuntimeError("boom")) is True


@pytest.mark.parametrize("status_code", FALSE_STATUS_CODES)
def test_终态4xx_可重试为false(status_code: int) -> None:
    assert is_retryable_failure(status_code, RuntimeError("boom")) is False


@pytest.mark.parametrize("error", [TimeoutError("timeout"), ConnectionError("refused")])
def test_传输层错误_即使状态码终态也可重试(error: BaseException) -> None:
    # 判据是“异常类型为辅”，但这一格必须真的压过状态码：400 单看是终态 false。
    assert query_module.is_retryable_failure(400, error) is True
