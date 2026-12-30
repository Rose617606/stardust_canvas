"""「异常 → 出网体」的行为契约。

每条用例的期望值都写在断言里，直接对出网文本逐键比对，不做手算、不从实现反推。

**键序是契约的一部分。** 出网体按固定键序构造，`JSONResponse` 序列化时保持这个
顺序。所以断言落在**出网文本**上（`_wire_pairs`），不是落在 Python dict 上。
"""

import json
import logging
from typing import Any

import pytest
from fastapi.responses import JSONResponse

from canvas.errors import (
    CanvasDestructiveSaveRejectedError,
    CanvasInvalidSaveRejectedError,
    CanvasWriterFenceRequiredError,
    WorkspaceIdentityMismatchError,
)
from server.http_errors import error_body, error_response


def _wire_pairs(response: JSONResponse) -> list[tuple[str, Any]]:
    """把**出网文本**读回键值对表。`object_pairs_hook=list` 保序，读到的是线上真实键序。

    Why 不读 `response.json()` 再 `list(d.keys())`：那读的是 Python dict 的插入序。
    两者今天同结果，但用例要钉的是**线上**那串字节，就该从句柄上取。
    """
    return json.loads(response.body.decode("utf-8"), object_pairs_hook=list)


def _rejected(
    *,
    current_count: int = 50,
    incoming_count: int = 20,
    reason: str = "missing_deletion_evidence",
) -> CanvasDestructiveSaveRejectedError:
    return CanvasDestructiveSaveRejectedError(
        current_count=current_count,
        incoming_count=incoming_count,
        missing_node_ids=["n1", "n2"],
        missing_edge_ids=[],
        reason=reason,
    )


# ── 1. `POST api/canvas` 破坏性拒绝 ─────────────────────────────


def test_saveCanvas_破坏性拒绝_七键逐字固定():
    """`POST api/canvas` 破坏性拒绝：出网体固定七键、固定键序。

    七个键依次是 `statusCode`(409)、`error`("Conflict")、`code`
    （`CANVAS_DESTRUCTIVE_SAVE_REJECTED`）、`reason`、`message`、
    `currentNodeCount`、`incomingNodeCount`。`_CODE` 只是**变量名**的一部分，
    过线的是不带后缀的那个串。
    """
    response = error_response(_rejected())

    assert response.status_code == 409
    assert _wire_pairs(response) == [
        ("statusCode", 409),
        ("error", "Conflict"),
        ("code", "CANVAS_DESTRUCTIVE_SAVE_REJECTED"),
        ("reason", "missing_deletion_evidence"),
        (
            "message",
            "画布保存被拒绝：图元素在未获授权的删除操作下消失。",
        ),
        ("currentNodeCount", 50),
        ("incomingNodeCount", 20),
    ]


def test_破坏性拒绝_reason_原样透出_不许改写():
    """`reason` 的值必须**原样**透出，不许改写。

    客户端按这个串决定"要不要补一次确认"，所以服务端不能把它归一或改写。
    `reason` 取 snake_case（例如 `high_blast_confirmation_required`、
    `missing_deletion_evidence`），不是 kebab-case。
    """
    body = dict(_wire_pairs(error_response(_rejected(reason="high_blast_confirmation_required"))))

    assert body["reason"] == "high_blast_confirmation_required"


# ── 2. `POST api/canvas` 结构无效 ───────────────────────────────


def test_saveCanvas_结构无效_四键逐字固定():
    """`POST api/canvas` 结构无效：出网体固定四键、固定键序。

    四个键依次是 `statusCode`(409)、`error`("Conflict")、`code`
    （`CANVAS_INVALID_SAVE_REJECTED`）、`message`。这个体**只有四个键**：
    `issueSummary` **不出网**，`reason` 与计数也都没有。别"顺手续上"。
    """
    response = error_response(CanvasInvalidSaveRejectedError([]))

    assert response.status_code == 409
    assert _wire_pairs(response) == [
        ("statusCode", 409),
        ("error", "Conflict"),
        ("code", "CANVAS_INVALID_SAVE_REJECTED"),
        (
            "message",
            "画布保存被拒绝：图快照结构无效。",
        ),
    ]


# ── 3. `group` / `ungroup` 的 `persistLocked` ───────────────────


def test_persistLocked_破坏性拒绝_七键但_message_是另一句():
    """`group` / `ungroup` 的 `persistLocked` 破坏性拒绝：七键，`message` 是另一句。

    与上面那条 `saveCanvas` 的体**同一个码、同一批字段**，只有 `message` 不同：
    "画布变更被拦截：删除证明不完整。"
    两条体必须能靠 `message` 区分"全量保存被拒"与"组服务那次改动被拒"。
    """
    response = error_response(_rejected(current_count=3, incoming_count=2), writer="internal_writer")

    assert response.status_code == 409
    assert _wire_pairs(response) == [
        ("statusCode", 409),
        ("error", "Conflict"),
        ("code", "CANVAS_DESTRUCTIVE_SAVE_REJECTED"),
        ("reason", "missing_deletion_evidence"),
        ("message", "画布变更被拦截：删除证明不完整。"),
        ("currentNodeCount", 3),
        ("incomingNodeCount", 2),
    ]


# ── 4. 写者栅栏缺失（428）───────────────────────────────────────


def test_写者栅栏缺失_428_四键逐字固定():
    """写者栅栏缺失时回 428：出网体固定四键、固定键序。

    四个键依次是 `statusCode`(428)、`error`("Precondition Required")、`code`
    （`CANVAS_WRITER_FENCE_REQUIRED`）、`message`。428 的 `error` 是
    **`Precondition Required`**，不是 `Conflict`；三根请求头是
    `x-stardust-workspace-instance` / `x-stardust-workspace-generation` /
    `x-stardust-canvas-writer-revision`。
    """
    response = error_response(CanvasWriterFenceRequiredError())

    assert response.status_code == 428
    assert _wire_pairs(response) == [
        ("statusCode", 428),
        ("error", "Precondition Required"),
        ("code", "CANVAS_WRITER_FENCE_REQUIRED"),
        ("message", "必须提供画布写入方的绑定与修订号。"),
    ]


# ── 5. workspace 身份不符（409）─────────────────────────────────


def test_身份不符_409_四键逐字固定():
    """workspace 身份不符时回 409：出网体固定四键、固定键序。

    四个键依次是 `statusCode`(409)、`error`("Conflict")、`code`
    （`WORKSPACE_IDENTITY_MISMATCH`）、`message`。本仓库路由层只有栅栏这一条
    判据——没有中间件，所以只走得到"写者属于过期的运行时"这一句。
    """
    response = error_response(WorkspaceIdentityMismatchError())

    assert response.status_code == 409
    assert _wire_pairs(response) == [
        ("statusCode", 409),
        ("error", "Conflict"),
        ("code", "WORKSPACE_IDENTITY_MISMATCH"),
        ("message", "该画布写入方属于一个已失效的工作区运行时。"),
    ]


# ── 四条 409 的 message 互不相同（要保的那条底线）──────────────


def test_四条_409_的_message_两两不同():
    """把四条 409 摆在一起比——**同码也不能共句话**。

    三条来自 `saveCanvas` / `persistLocked` / 结构闸，第四条是身份不符。
    `saveCanvas` 与 `persistLocked` 的体只差 `message`，两句话必须不同。
    """
    messages = [
        dict(_wire_pairs(error_response(_rejected())))["message"],
        dict(_wire_pairs(error_response(CanvasInvalidSaveRejectedError([]))))["message"],
        dict(_wire_pairs(error_response(_rejected(), writer="internal_writer")))["message"],
        dict(_wire_pairs(error_response(WorkspaceIdentityMismatchError())))["message"],
    ]

    assert len(set(messages)) == len(messages), messages
    assert None not in messages
    assert "" not in messages


def test_同一异常两个写者路径_只差_message_其余逐键相同():
    """差别**只有一个键**。多差一个，两条体的契约就不一致了。"""
    error = _rejected(current_count=7, incoming_count=2)

    controller = _wire_pairs(error_response(error))
    internal = _wire_pairs(error_response(error, writer="internal_writer"))

    assert [key for key, _ in controller] == [key for key, _ in internal]
    assert [(key, value) for key, value in controller if key != "message"] == [
        (key, value) for key, value in internal if key != "message"
    ]


# ── 构造函数本身：code 可以被表达为"这个键不存在" ───────────────


def test_体可以不带_code_NotFound_那一族就没有():
    """`code` 可以缺席：`NotFound` / `BadRequest` 形状的异常体里没有这个键。

    构造函数不许把 `code` 焊死——`code=None` 时这个键必须**整个消失**
    （不是 `"code": null`）。留这条口子，将来要回到没有 `code` 的形状只需要不传它。
    """
    body = error_body(404, '该路径上没有已入册的资产："/x"。', error="Not Found")

    assert "code" not in body
    assert body == {
        "statusCode": 404,
        "error": "Not Found",
        "message": '该路径上没有已入册的资产："/x"。',
    }


def test_键序由构造函数钉死_reason_在_message_之前_计数在_message_之后():
    """七键体的书写顺序：
    `statusCode, error, code, reason, message, currentNodeCount, incomingNodeCount`。

    单独钉一次键序，免得将来有人在构造函数里"顺手"按字母排或把 `message` 提到前面
    ——单看某一个用例的 `==` 不容易看出被改的是键序还是值。
    """
    body = error_body(
        409,
        "m",
        error="Conflict",
        code="C",
        reason="r",
        current_node_count=1,
        incoming_node_count=2,
    )

    assert list(body.keys()) == [
        "statusCode",
        "error",
        "code",
        "reason",
        "message",
        "currentNodeCount",
        "incomingNodeCount",
    ]


def test_键缺席是_不写键_不是写_null():
    """`None` 读作"这个体上没有这个键"。写成 `"reason": null` 会被客户端读成
    "reason 这一项服务端给了、值就是空"——与"这条 409 根本没有 reason"是两回事。"""
    body = error_body(409, "m", error="Conflict", code="C")

    assert "reason" not in body
    assert "currentNodeCount" not in body
    assert "incomingNodeCount" not in body
    assert list(body.keys()) == ["statusCode", "error", "code", "message"]


# ── 兜底：给不出结构化体的异常 ─────────────────────────────────


def test_未知异常_回_500_且体是本边界的_code_message_约定():
    """非 `HttpException` 的未知异常回 500，体只有 `code` 与 `message` 两键；
    本边界的约定是**必带 `code`**、且**不带 `statusCode`**，键序按我们的约定写死
    （`code` 在前）。"""
    response = error_response(RuntimeError("boom"))

    assert response.status_code == 500
    assert _wire_pairs(response) == [
        ("code", "INTERNAL_ERROR"),
        ("message", "boom"),
    ]


def test_被拒的四条不记_error_只记_500(caplog: pytest.LogCaptureFixture):
    """400/404/409/428 是**被拒**——客户端该改的是输入，不是服务端故障。
    把拒绝也打成 `error`，真正的故障就被淹了（与既有路由的日志口径一致）。"""
    with caplog.at_level(logging.ERROR, logger="server.http_errors"):
        error_response(CanvasInvalidSaveRejectedError([]))
        error_response(CanvasWriterFenceRequiredError())
        error_response(WorkspaceIdentityMismatchError())
        error_response(_rejected())

    assert caplog.records == []


def test_500_记_error_且带上路径名(caplog: pytest.LogCaptureFixture):
    """500 必须有日志（不许静默失败）。`context` 把是哪条路由带上——不带它，
    日志里只有 `canvas save failed`，分不出是哪条路由。"""
    with caplog.at_level(logging.ERROR, logger="server.http_errors"):
        error_response(RuntimeError("boom"), context="canvas save")

    assert [record.getMessage() for record in caplog.records] == ["canvas save failed"]
    assert caplog.records[0].exc_info is not None


# ── 参数守卫 ────────────────────────────────────────────────────


def test_写者路径打错了_响亮地拒绝():
    """`writer` 打错一个字母会**静默**换掉一句话——那正是本模块要消掉的东西，
    所以拒绝它，而不是回落到默认。"""
    with pytest.raises(ValueError):
        error_response(_rejected(), writer="internl")
