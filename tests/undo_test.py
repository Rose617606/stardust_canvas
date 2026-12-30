"""M9 撤销栈（`src/canvas/undo.py` + `src/server/routers/undo.py`）。

## 期望值的写法

**两条规矩，逐条标在用例里**：

1. **字面量写死** —— 成功码 / 错误码 / 消息写成字面量，不从实现导入；
   改坏实现时对应用例必须红。
2. **行为优先于形状** —— 能真跑的（真 tmp 目录、真 `os.replace`、真删）就不打桩；
   当前平台走不到的分支才用控制器桩钉映射（见
   `test_path_conflict分支_409_死支映射保留`）。

## 本文件钉的五件事

1. **路由形状**：`(方法, 路径)` 一条不差 + **成功 201 / 空栈 409**（2026-10-17
   契约订正，见 `test_空栈状态码是409不是201`）+ **expired 410 / path-conflict 409 /
   partial 207**（2026-10-21 三②契约订正）+ **体怎么发都放行**；
2. **栈**：深度 10、栈底淘汰、batch 摊平、`remove_by_uuid` 两支、工作区键归一；
3. **队列**：按工作区串行、**前一个失败不传染**、超时 → `MutationQueueTimeoutError`；
4. **缓冲**：真文件名/真 meta 文件/真改名（`restore` 把文件放回去）、`promote` 推回收站；
5. **`execute_atomic` 四种逆操作真跑**（真 tmp 目录、真 `os.replace`、真删），
   以及那条 **"从 catch 里再抛"** 的路径（未知 op 类型）。

## ★ 一条哨兵 + 一条"没牙"的自我交代

- 2026-10-18 撤掉哨兵 `test_栈的写面未接_已登记`：`canvas/file_ops.py` 的四个
  `push` 已接回（P-02 闭环），哨兵按自己的说明书红后撤；同一件事的真行为由
  `tests/server/test_file_ops_undo.py`（9 例）守。
- 见文件末尾「反向义务」那一段：**哪几条是覆盖格不是判别格**，逐条说清。
"""

from __future__ import annotations

import asyncio
import errno
import json
import logging
import os
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from canvas import undo
from canvas.undo import (
    DELETE_UNDO_TTL_MS,
    META_JSON_NAME,
    OPERATION_STACK_DEPTH,
    OPERATIONS_UNDO_PATH,
    TASK_TIMEOUT_MS,
    TRASH_BUFFER_DIRNAME,
    TRASH_ROUTE,
    MutationQueue,
    MutationQueueTimeoutError,
    OperationStack,
    TrashBridgeUnavailableError,
    TrashBuffer,
    Trash,
    Undo,
    UnhandledAtomicOpTypeError,
    classify_error,
    flatten_inverse_op,
    is_batch_op,
    path_for_failure,
    workspace_key,
)
from canvas.vault import Vault
from server.app import create_app
from server.routers import undo as undo_router


def js_path_join(*parts: str) -> str:
    """`path.join` 的等价实现（转调 `canvas/asset_center/helpers.py` 的 `js_path_join`）——**分隔符按平台**。"""
    from canvas.asset_center.helpers import js_path_join as _join

    return _join(*parts)


# ── 夹具 ────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _reset_singletons():
    """每个用例前后把进程级单例清干净（栈/队列/缓冲都会跨用例污染）。

    同类做法见 `canvas/misc_ops.py` 的 `reset_user_language()`。
    """
    undo.reset_for_tests()
    yield
    undo.reset_for_tests()


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "workspace"
    (ws / "media").mkdir(parents=True)
    (ws / "media" / "a.txt").write_text("hello", encoding="utf-8")
    return ws


@pytest.fixture
def client(workspace: Path):
    # 路由接线在 `server/app.py` 的 `create_app`，夹具不自己装链（2026-09-25 债① 收口）。
    app = create_app(workspace / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


# ════════════════════════════════════════════════════════════════════
# 1. 路由形状
# ════════════════════════════════════════════════════════════════════


def test_路由表就是那一条() -> None:
    """★ **判别格**：`(方法, 路径)` 一字不差 + **条数闸**。

    路由注册在 `server/app.py` 的 `create_app` 里；路径只有一条，来自
    `canvas/undo.py` 的 `OPERATIONS_UNDO_PATH`。
    """
    operations = [
        (sorted(route.methods), route.path)  # type: ignore[attr-defined]
        for route in undo_router.router.routes
    ]
    assert operations == [(["POST"], "/api/operations/undo")]
    assert len(undo_router.router.routes) == 1
    assert OPERATIONS_UNDO_PATH == "/api/operations/undo"


def test_路径常量与路由一致() -> None:
    """`UNDO_PATH` 直接取自 `canvas/undo.py` 的常量——两处不许各写一份。"""
    assert undo_router.UNDO_PATH == OPERATIONS_UNDO_PATH == "/api/operations/undo"


# 2026-10-17 契约订正：空栈那一格从 `201 + {ok:false,errorType}` 改成
# `409 + {code,message}`（成功码配失败体 ⇒ 调用方判不出来）。值写在这里**钉死**，
# 不从实现导入——改坏实现时这一条必须红。
EMPTY_STACK_STATUS_CODE = 409
EMPTY_STACK_ERROR_BODY = {
    "code": "UNDO_STACK_EMPTY",
    "message": "Undo stack is empty",
}


def test_空栈状态码是409不是201(client: TestClient) -> None:
    """★ **判别格**：栈空 ⇒ **409 Conflict**，体是 `{code, message}`。

    ## 2026-10-17 订正（契约层缺陷；纪律 #35 划掉订正、不删）

    ~~**上一版**：空栈回 **201** + `{ok:false,…}`。~~
    **那是把失败包在成功码里**：调用方按状态码分流（`res.ok` = 200–299）时会把
    "没得撤"当成功；体里的 `ok:false` 只有愿意再读一层的调用方才看得到。

    订正依据（本笔判据）：**失败不许配成功码**。失败体照本边界约定
    `server/http_errors.py` 的 `error_response` 兜底体 `{code, message}`
    （`code` 在前，没有 `statusCode`）。

    **为什么选 409 而不是 404 / 400**：
    - **409 Conflict**（RFC 9110 §15.5.10）＝"请求与目标资源的**当前状态**冲突"——
      空栈正是"当前状态不允许这个操作"；
    - **404** 会被读成"路由/资源不存在"——路由明明在，而且撤销操作没有可寻址的
      资源路径，用 404 会把"没得撤"误导成"接口没了"；
    - **400** 会被读成"请求本身坏了"——这一格的请求完全合法（空体/无体/带体都放行，
      见下一条用例），坏的是**状态**不是**请求**。
    - 本仓既有 409 也全用在"当前状态不允许"（`CANVAS_*_SAVE_REJECTED` /
      `WORKSPACE_IDENTITY_MISMATCH`，`server/http_errors.py`），语义同族。

    ★ 成功路径仍是 **201**（`server/routers/undo.py` 的 `UNDO_SUCCESS_STATUS_CODE`）——
    本订正只动失败那一格。
    """
    response = client.post(OPERATIONS_UNDO_PATH)
    assert response.status_code == EMPTY_STACK_STATUS_CODE, response.text
    assert response.json() == EMPTY_STACK_ERROR_BODY
    assert undo_router.UNDO_SUCCESS_STATUS_CODE == 201


def test_成功路径仍是201(client: TestClient, workspace: Path) -> None:
    """契约订正**只动失败那一格**：栈里有一项时成功路径回 **201** + `{ok:true,…}`。

    Why 要这一条：409 的判据是业务键（`ok is False` 且 `errorType == "empty-stack"`），
    不是"路由恒定 409"。没有这一条，把实现写成"一律 409"也能过空栈用例。
    """
    copy = workspace / "copy.txt"
    copy.write_text("dup", encoding="utf-8")
    undo.operation_stack.push(str(workspace), {"type": "duplicate", "created": str(copy)})

    response = client.post(OPERATIONS_UNDO_PATH)
    assert response.status_code == 201, response.text
    assert response.json() == {"ok": True, "restored": [str(copy)]}
    assert not copy.exists(), "成功路径的逆操作要真的落盘（duplicate 的逆＝删副本）"


# ── 2026-10-21 三②契约订正：三分支不再配 201 ─────────────────────────
#
# 订正前：`expired` / `path-conflict` / `partial` 三个撤销分支仍是 201
# （契约层此前只修了 `empty-stack`）。
#
# 判据与空栈那一格同源（RFC 9110 §15.5.10 / §15.5.11、
# `server/routers/file_writes.py` 的部分成功分支同用 207）：
# - `expired`：撤销目标已不在 ⇒ **410 Gone**（资源曾经在、现在没了）；
# - `path-conflict`：目标路径被占 ⇒ **409 Conflict**（与当前状态冲突，和空栈同码不同因，
#   前端只能按体里的 `code` 分流）；
# - `partial`：一部分复原、一部分失败 ⇒ **207 Multi-Status**（2xx——`response.ok` 仍真，
#   前端"仍要刷新"的语义天然保住；体保留服务层业务形状
#   `{ok:false,errorType,restored,failed}`）。
#
# 值写在这里**钉死**，不从实现导入——改坏实现时这些用例必须红。
EXPIRED_STATUS_CODE = 410
EXPIRED_ERROR_CODE = "UNDO_TARGET_EXPIRED"
PATH_CONFLICT_STATUS_CODE = 409
PATH_CONFLICT_ERROR_CODE = "UNDO_PATH_CONFLICT"
PARTIAL_STATUS_CODE = 207


def test_过期撤销分支_410不是201(client: TestClient, workspace: Path) -> None:
    """★ **判别格**：逆操作撞 `ENOENT` ⇒ `classify_error` 给 `expired` ⇒ 路由回 **410**。

    走真栈、真 `os.replace`：拿一条 `rename` 逆操作，`from`（改后的路径）不存在
    ⇒ `execute_atomic` 收成 `failed[{errorType:"expired"}]` ⇒ `summarize` 第 2 支
    ⇒ 路由按 `errorType` 翻 410。
    """
    undo.operation_stack.push(
        str(workspace),
        {
            "type": "rename",
            "from": str(workspace / "gone.txt"),
            "to": str(workspace / "media" / "restored.txt"),
        },
    )

    response = client.post(OPERATIONS_UNDO_PATH)
    assert response.status_code == EXPIRED_STATUS_CODE, response.text
    body = response.json()
    assert body["code"] == EXPIRED_ERROR_CODE
    assert isinstance(body["message"], str) and body["message"], "失败原因要带上屏"
    # 非 2xx 体走本仓 `{code,message}` 约定，不混旧业务形状。
    assert "ok" not in body and "errorType" not in body


def test_部分失败分支_207且体含restored与failed(client: TestClient, workspace: Path) -> None:
    """★ **判别格**：batch 一好一坏 ⇒ `partial` ⇒ **207**，体仍是服务层业务形状。

    `207 Multi-Status` 属 2xx（`server/routers/file_writes.py` 的部分成功分支同用 207）：
    调用方按 `response.ok` 判真，前端"部分复原仍要刷新"的语义不用另开分支。
    """
    copy = workspace / "copy.txt"
    copy.write_text("dup", encoding="utf-8")
    failed_target = str(workspace / "media" / "restored.txt")
    undo.operation_stack.push(
        str(workspace),
        {
            "type": "batch",
            "ops": [
                {
                    "type": "rename",
                    "from": str(workspace / "gone.txt"),
                    "to": failed_target,
                },
                {"type": "duplicate", "created": str(copy)},
            ],
        },
    )

    response = client.post(OPERATIONS_UNDO_PATH)
    assert response.status_code == PARTIAL_STATUS_CODE, response.text
    body = response.json()
    assert body["ok"] is False
    assert body["errorType"] == "partial"
    assert body["restored"] == [str(copy)]
    assert len(body["failed"]) == 1, "失败那一半只报一条"
    assert body["failed"][0]["path"] == failed_target
    assert isinstance(body["failed"][0]["reason"], str) and body["failed"][0]["reason"]
    assert not copy.exists(), "partial 里成功的那一半要真的落盘（副本被删）"


def test_path_conflict分支_409_死支映射保留(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ **映射格**（不是可达格）：`errorType == "path-conflict"` ⇒ **409** + `UNDO_PATH_CONFLICT`。

    ★ **可达性探针结论（2026-10-21）**：四个逆操作全走
    `os.replace`（覆盖语义；win32 是 `MoveFileEx(MOVEFILE_REPLACE_EXISTING)`）
    或 `_remove_tree_force`（force/ignore_errors），**真冲突撞出来的是 `EACCES`**
    （`file→已存在目录`、`dir→已存在目录` 均实测 `errno=13`），POSIX 侧 `rename` 的
    冲突是 `EISDIR`/`ENOTEMPTY`——**没有一条路径给 `EEXIST`**，故
    `classify_error` 的 `path-conflict` 支在当前平台**不可达**（死支）。
    按既定决定：**保留 409 映射**（契约完整、未来换逆操作实现时不用再定），
    用控制器桩钉映射，**不硬造 EEXIST**。`partial`/`expired` 两格走真栈真落盘。
    """
    async def fake_undo(workspace_root: str) -> dict[str, object]:
        return {
            "ok": False,
            "errorType": "path-conflict",
            "errorMessage": "target already exists",
        }

    monkeypatch.setattr(undo.undo_controller, "undo", fake_undo)

    response = client.post(OPERATIONS_UNDO_PATH)
    assert response.status_code == PATH_CONFLICT_STATUS_CODE, response.text
    body = response.json()
    assert body["code"] == PATH_CONFLICT_ERROR_CODE
    assert body["message"] == "target already exists", "服务层原因原样带上屏"
    assert "ok" not in body and "errorType" not in body


def test_未知失败分支_本包不动仍是201(client: TestClient, workspace: Path) -> None:
    """**边界钉**：`unknown`（执行期兜底）**本包不动**，仍是 201 + `{ok:false,errorType}`。

    用户 2026-10-21 只拍了 expired / path-conflict / partial 三格；unknown 的码
    （500 还是别的）另拍。这一条防"顺手扩大范围"——改它必须红着来改契约。
    """
    undo.operation_stack.push(str(workspace), {"type": "nope"})

    response = client.post(OPERATIONS_UNDO_PATH)
    assert response.status_code == 201, response.text
    assert response.json()["ok"] is False
    assert response.json()["errorType"] == "unknown"



def test_空体与无体都放行_渲染端就是这么发的(client: TestClient) -> None:
    """★ **判别格**：渲染端发的是 `Content-Type: application/json` + **没有 body**。

    路由处理器只收 `Request`、不声明请求体参数 ⇒ 体形状不参与校验。这一条钉的就是
    "空体 / 无 Content-Type / 任意 JSON 体都不 400"。

    ⚠️ 2026-10-17 契约订正：~~三条响应都是 **201**~~ —— 空栈现在回 **409**
    （见 `test_空栈状态码是409不是201`）。本用例的判据不是 201，而是
    **"不因体形状回 400"**：三条都必须落到"空栈"那一格（409 + `{code,message}`）。
    """
    with_json_empty = client.post(
        OPERATIONS_UNDO_PATH, headers={"content-type": "application/json"}
    )
    assert with_json_empty.status_code == EMPTY_STACK_STATUS_CODE, with_json_empty.text
    assert with_json_empty.json() == EMPTY_STACK_ERROR_BODY

    without_content_type = client.post(OPERATIONS_UNDO_PATH)
    assert without_content_type.status_code == EMPTY_STACK_STATUS_CODE, (
        without_content_type.text
    )

    with_body = client.post(OPERATIONS_UNDO_PATH, json={"any": "thing", "n": 1})
    assert with_body.status_code == EMPTY_STACK_STATUS_CODE, with_body.text
    assert with_body.json() == EMPTY_STACK_ERROR_BODY


def test_空栈的错误体逐字就是code与message(client: TestClient) -> None:
    """2026-10-17 订正：空栈的出网体从 ~~`{ok:false, errorType:"empty-stack"}` 两个键~~
    改成 **`{code, message}`**——形状照本边界约定（`server/http_errors.py` 的兜底体），
    `code` 是固定串、`message` 是可读原因。

    订正依据：**成功码配失败体是契约缺陷**；状态码改成 409 之后，体也必须换成
    本仓错误体形状，调用方才能按统一的"非 2xx ⇒ 读 `{code,message}`"分流。
    **键序也是契约**：`code` 在前（与 `error_response` 的兜底体一致）。
    """
    body = client.post(OPERATIONS_UNDO_PATH).json()
    assert body == EMPTY_STACK_ERROR_BODY
    assert list(body) == ["code", "message"], "键序照本边界约定：code 在前"


def test_只认POST(client: TestClient) -> None:
    """路由只注册了一条 `POST`——GET/PUT/PATCH/DELETE 一律 405。"""
    for method in ("GET", "PUT", "PATCH", "DELETE"):
        response = client.request(method, OPERATIONS_UNDO_PATH)
        assert response.status_code == 405, f"{method}: {response.status_code}"


# ════════════════════════════════════════════════════════════════════
# 2. op 形状（逐例钉行为）
# ════════════════════════════════════════════════════════════════════

# 逐例期望值：只有 `type == "batch"` 为真。
_IS_BATCH_CASES: tuple[tuple[str, object, bool], ...] = (
    ("batch", {"type": "batch", "ops": []}, True),
    ("rename", {"type": "rename", "from": "/a", "to": "/b"}, False),
    ("move", {"type": "move", "from": "/a", "to": "/b"}, False),
    ("duplicate", {"type": "duplicate", "created": "/c"}, False),
    ("delete", {"type": "delete", "uuid": "u", "originalPath": "/d"}, False),
)


@pytest.mark.parametrize(("label", "op", "expected"), _IS_BATCH_CASES)
def test_is_batch_op逐例对固化表(label: str, op: object, expected: bool) -> None:
    """`is_batch_op` = `op["type"] == "batch"`；逐例钉死（batch 为真，其余四类为假）。"""
    assert is_batch_op(op) is expected, label  # type: ignore[arg-type]


def test_flatten_inverse_op逐例对固化表() -> None:
    """`flatten_inverse_op`：batch 摊平、其余包一层。

    逐例钉死：`batch -> [子项]`、`atomic -> [它自己]`、`{type:"batch",ops:[]} -> []`。
    """
    child = {"type": "rename", "from": "/new", "to": "/old"}
    assert flatten_inverse_op({"type": "batch", "ops": [child]}) == [child]
    assert flatten_inverse_op(child) == [child]
    assert flatten_inverse_op({"type": "batch", "ops": []}) == []


# ════════════════════════════════════════════════════════════════════
# 3. classify_error / path_for_failure（逐例钉行为）
# ════════════════════════════════════════════════════════════════════


class _CodedError(Exception):
    """带 `code` 属性的异常——模拟"异常对象上挂错误码"的形状。"""

    def __init__(self, code: object) -> None:
        super().__init__("boom")
        self.code = code


def test_classify_error逐例对固化表() -> None:
    """`classify_error`：六个输入格逐例钉死。

    | 输入 | 输出 |
    |---|---|
    | `{code:"ENOENT"}` | `"expired"` |
    | `{code:"EEXIST"}` | `"path-conflict"` |
    | `{code:"EPERM"}` | `"unknown"` |
    | 无 `code` | `"unknown"` |
    | `{code:None}` | `"unknown"` |
    | `{code:""}` | `"unknown"` |

    ⚠️ 最后两格是**有信息量的**：真值判定不能用在 `code` 上——
    判定是**严格相等**比较，`None` 与 `""` 都落到 `"unknown"`。
    """
    assert classify_error(_CodedError("ENOENT")) == "expired"
    assert classify_error(_CodedError("EEXIST")) == "path-conflict"
    assert classify_error(_CodedError("EPERM")) == "unknown"
    assert classify_error(ValueError("plain")) == "unknown"
    assert classify_error(_CodedError(None)) == "unknown"
    assert classify_error(_CodedError("")) == "unknown"


def test_classify_error收OSError的errno() -> None:
    """Python 侧的第二个来源：`OSError.errno`（`errno.errorcode` 翻回同一批字符串）。

    依据：`classify_error` 按**字符串** code 判，而 Python 的 `FileNotFoundError` 只带
    **int** `errno`（`ENOENT` = 2）——不翻就恒 `"unknown"`，`"expired"` / `"path-conflict"`
    两格在 Python 侧**永远出不来**，调用方的两个分支也就死了。
    """
    assert classify_error(FileNotFoundError(errno.ENOENT, "nope")) == "expired"
    assert classify_error(FileExistsError(errno.EEXIST, "dup")) == "path-conflict"
    assert classify_error(OSError(errno.EACCES, "denied")) == "unknown"


def test_path_for_failure逐例对固化表() -> None:
    """`path_for_failure`：`rename/move -> op.to`、
    `duplicate -> op.created`、`delete -> op.originalPath`。

    ★ 注意 `rename`/`move` 回的是 **`to`**（**改之前**那条路径）——与 `execute_atomic`
    里 `restored:[op.to]` 同一格（撤销把文件放回旧路径）。
    """
    assert path_for_failure({"type": "rename", "from": "/a", "to": "/b"}) == "/b"
    assert path_for_failure({"type": "move", "from": "/a", "to": "/b"}) == "/b"
    assert path_for_failure({"type": "duplicate", "created": "/c"}) == "/c"
    assert path_for_failure({"type": "delete", "uuid": "u", "originalPath": "/d"}) == "/d"


def test_path_for_failure未知类型抛且文案逐字() -> None:
    """抛出的文案钉死：

    `"pathForFailure: unhandled atomic op type: {\\"type\\":\\"nope\\",\\"z\\":1}"`

    ⚠️ **JSON 不带空格**（`{"a":1}` 而不是 `{"a": 1}`）——本文件的
    `json_text` 用 `separators=(",", ":")` 对齐；`ensure_ascii=False` 对齐"不转义非 ASCII"。
    """
    with pytest.raises(UnhandledAtomicOpTypeError) as raised:
        path_for_failure({"type": "nope", "z": 1})
    assert str(raised.value) == (
        'pathForFailure: unhandled atomic op type: {"type":"nope","z":1}'
    )


def test_json_text与JSON_stringify同形() -> None:
    """`json_text` 是 `JSON.stringify` 的替身，只用在错误文案里——两个形状差异都钉住。"""
    assert undo.json_text({"type": "nope", "z": 1}) == '{"type":"nope","z":1}'
    # 不转义非 ASCII（JS 也不转义）
    assert undo.json_text({"名": "值"}) == '{"名":"值"}'


# ════════════════════════════════════════════════════════════════════
# 4. OperationStack
# ════════════════════════════════════════════════════════════════════


def test_栈深常量是10() -> None:
    """`OPERATION_STACK_DEPTH` == 10（字面量钉死，不从实现导入）。"""
    assert OPERATION_STACK_DEPTH == 10


def test_空栈回None不报错() -> None:
    """`pop`：没有栈的工作区第一次调用回 `None`，不报错（`peek` / `size` 同样如此）。"""
    stack = OperationStack()
    assert stack.pop("/ws") is None
    assert stack.peek("/ws") is None
    assert stack.size("/ws") == 0


def test_push_pop后进先出() -> None:
    """`push` 追加、`pop` 取尾（后进先出）。"""
    stack = OperationStack()
    first = {"type": "duplicate", "created": "/1"}
    second = {"type": "duplicate", "created": "/2"}
    stack.push("/ws", first)
    stack.push("/ws", second)
    assert stack.size("/ws") == 2
    assert stack.pop("/ws") is second
    assert stack.pop("/ws") is first
    assert stack.pop("/ws") is None


def test_栈满时淘汰栈底并通知observer() -> None:
    """★ **判别格**：栈满（`len >= OPERATION_STACK_DEPTH`）时，`push` 先把栈底那一项
    挤出去、再调观察者。

    第 11 次 `push` 把**第 1 项**挤出去，且取的是**从前面**那一项（栈底）。
    """
    stack = OperationStack()
    evicted: list[object] = []
    stack.set_eviction_observer(evicted.append)
    for index in range(OPERATION_STACK_DEPTH + 1):
        stack.push("/ws", {"type": "duplicate", "created": f"/{index}"})
    assert stack.size("/ws") == OPERATION_STACK_DEPTH
    assert evicted == [{"type": "duplicate", "created": "/0"}]
    assert stack.peek("/ws") == {"type": "duplicate", "created": "/10"}


def test_观察者不装时notify恒空转() -> None:
    """没装观察者时，淘汰通知是空转。

    ★ `set_eviction_observer` 在 `src/` 里没有调用点 ⇒ 生产上这一支恒成立。
    本用例既不装观察者、也不期望任何事发生——**它钉的是"不装就不炸"**。
    """
    stack = OperationStack()
    for index in range(OPERATION_STACK_DEPTH + 2):
        stack.push("/ws", {"type": "duplicate", "created": f"/{index}"})
    assert stack.size("/ws") == OPERATION_STACK_DEPTH


def test_batch淘汰时摊平成子项通知() -> None:
    """淘汰通知走 `flatten_inverse_op`：batch 摊平后逐个子项通知。

    摆法：**batch 在栈底**、上面压满原子项 ⇒ 再 push 一次就把 batch 挤出去，
    观察者拿到的是它的**子项**（不是那个 batch 对象）。
    """
    stack = OperationStack()
    evicted: list[object] = []
    stack.set_eviction_observer(evicted.append)
    children = [
        {"type": "delete", "uuid": "u1", "originalPath": "/a"},
        {"type": "delete", "uuid": "u2", "originalPath": "/b"},
    ]
    stack.push("/ws", {"type": "batch", "ops": children})
    for index in range(OPERATION_STACK_DEPTH - 1):
        stack.push("/ws", {"type": "duplicate", "created": f"/{index}"})
    assert stack.size("/ws") == OPERATION_STACK_DEPTH
    assert evicted == [], "还没满，谁都不该被挤出去"

    stack.push("/ws", {"type": "duplicate", "created": "/x"})
    assert evicted == children, "batch 被摊平到子项，逐个通知（不是整包一个）"


def test_remove_by_uuid摘掉原子项() -> None:
    """`remove_by_uuid` 第一支：原子 delete 的 uuid 命中 → 摘它。

    ★ `src/` 里没有调用点（`promote → observer` 那条链从未接通）——保留实现与用例。
    """
    stack = OperationStack()
    stack.push("/ws", {"type": "delete", "uuid": "u1", "originalPath": "/a"})
    stack.push("/ws", {"type": "duplicate", "created": "/b"})
    assert stack.remove_by_uuid("/ws", "u1") is True
    assert stack.size("/ws") == 1
    assert stack.remove_by_uuid("/ws", "u1") is False, "摘过一次就没了"
    assert stack.remove_by_uuid("/nope", "u1") is False, "没栈的工作区回 False"


def test_remove_by_uuid整包摘掉batch() -> None:
    """第二支：batch 里**有**这个 uuid → **整包摘掉**（一个子项不可逆 ⇒ 整包不可撤销）。"""
    stack = OperationStack()
    batch = {
        "type": "batch",
        "ops": [
            {"type": "delete", "uuid": "u1", "originalPath": "/a"},
            {"type": "delete", "uuid": "u2", "originalPath": "/b"},
        ],
    }
    stack.push("/ws", batch)
    assert stack.remove_by_uuid("/ws", "u2") is True
    assert stack.size("/ws") == 0, "整包一起走"


def test_remove_by_uuid整包摘除batch时通知其余子项() -> None:
    """batch 命中 uuid 后整包摘除，但其余子项必须逐个走 eviction 通知。

    观察者收到的目标与次数都可观察：命中的 u2 被 skip_uuid 挡掉，只通知 u1/u3。
    """
    stack = OperationStack()
    notified: list[object] = []
    stack.set_eviction_observer(notified.append)
    children = [
        {"type": "delete", "uuid": "u1", "originalPath": "/a"},
        {"type": "delete", "uuid": "u2", "originalPath": "/b"},
        {"type": "delete", "uuid": "u3", "originalPath": "/c"},
    ]
    stack.push("/ws", {"type": "batch", "ops": children})

    assert stack.remove_by_uuid("/ws", "u2") is True
    assert stack.size("/ws") == 0
    assert len(notified) == 2, "只通知未被摘除的两个子项"
    observed_uuids = [
        child["uuid"] for child in notified if isinstance(child, dict)
    ]
    assert observed_uuids == ["u1", "u3"]


def test_clear与clearAll() -> None:
    """`clear`：只清一个工作区；`clear_all`：清全部。

    ★ 两条在生产链路上都没有调用点（`clear_all` 只在 `reset_for_tests` 里用）——
    保留实现与用例。
    """
    stack = OperationStack()
    stack.push("/a", {"type": "duplicate", "created": "/1"})
    stack.push("/b", {"type": "duplicate", "created": "/2"})
    stack.clear("/a")
    assert stack.size("/a") == 0
    assert stack.size("/b") == 1
    stack.clear_all()
    assert stack.size("/b") == 0


def test_工作区键按平台折大小写() -> None:
    """`workspace_key` 的归一规则：

    先 `realpath(abspath(...))`，大小写不敏感平台（win32/darwin）上再转小写——
    本机是 win32 ⇒ 大小写不同的写法**同一个栈**。
    """
    stack = OperationStack()
    stack.push("/WS/Path", {"type": "duplicate", "created": "/1"})
    assert stack.size("/ws/path") == 1
    assert workspace_key("/WS/Path") == workspace_key("/ws/path")
    if sys.platform in ("win32", "darwin"):
        assert workspace_key("/WS/Path") == workspace_key("/ws/path")
    else:
        assert workspace_key("/WS/Path") != workspace_key("/ws/path")


# ════════════════════════════════════════════════════════════════════
# 5. MutationQueue
# ════════════════════════════════════════════════════════════════════


def test_队列超时常量是5500() -> None:
    """`TASK_TIMEOUT_MS` == 5500（字面量钉死）。"""
    assert TASK_TIMEOUT_MS == 5_500


def test_队列按工作区串行() -> None:
    """`enqueue` 把任务挂在当前链尾。

    判据是**完成次序**（不是"跑起来了"）：三个任务各睡不同时长、
    同一时刻一起入队，完成次序必须与入队次序一致（慢的那个先入队 ⇒ 后面两个得等它）。
    """
    queue = MutationQueue()
    finished: list[str] = []

    def make(name: str, delay: float):
        async def run() -> str:
            await asyncio.sleep(delay)
            finished.append(name)
            return name

        return run

    async def scenario() -> None:
        tasks = [
            asyncio.ensure_future(queue.enqueue("/ws", make("a", 0.05))),
            asyncio.ensure_future(queue.enqueue("/ws", make("b", 0.001))),
            asyncio.ensure_future(queue.enqueue("/ws", make("c", 0.001))),
        ]
        await asyncio.gather(*tasks)

    asyncio.run(scenario())
    assert finished == ["a", "b", "c"], "慢的那个先入队，后面两个就得等它"


def test_队列里前一个失败不传染() -> None:
    """前一个任务失败，后一个照跑。

    ★ **判别格**：若链尾不吞前一个的异常，第二个任务会被前一个的拒绝连累
    （在 Python 里体现为 `await previous` 直接抛出）。
    """
    queue = MutationQueue()
    ran: list[str] = []

    async def scenario() -> None:
        async def boom() -> None:
            raise RuntimeError("first failed")

        async def ok() -> str:
            ran.append("second")
            return "ok"

        first = asyncio.ensure_future(queue.enqueue("/ws", boom))
        second = asyncio.ensure_future(queue.enqueue("/ws", ok))
        with pytest.raises(RuntimeError, match="first failed"):
            await first
        assert await second == "ok"

    asyncio.run(scenario())
    assert ran == ["second"]


def test_队列超时抛专属异常且文案逐字() -> None:
    """超时抛 `MutationQueueTimeoutError`，文案钉死：

    `MutationQueue task exceeded {ms}ms in workspace {workspace_root}`

    ★ 超时**只拒 `enqueue` 的 promise**，不掐任务本身（队列继续跑后续任务）。
    """
    queue = MutationQueue()
    patched_timeout_ms = 50
    original = undo.TASK_TIMEOUT_MS

    async def scenario() -> None:
        async def slow() -> None:
            await asyncio.sleep(1.0)

        future = asyncio.ensure_future(queue.enqueue("/ws", slow))
        with pytest.raises(MutationQueueTimeoutError) as raised:
            await future
        assert str(raised.value) == (
            f"MutationQueue task exceeded {patched_timeout_ms}ms in workspace /ws"
        )
        assert raised.value.name == "MutationQueueTimeoutError"

    try:
        undo.TASK_TIMEOUT_MS = patched_timeout_ms  # type: ignore[misc]
        asyncio.run(scenario())
    finally:
        undo.TASK_TIMEOUT_MS = original  # type: ignore[misc]


#: 有界等待的预算——**只当上限用**：负载把机器拖慢，只会让下面这些等待多等几轮。
#: 与 `tests/canvas/test_ffmpeg_tools.py` 里那条同名工具同形状。**不落 `conftest`**：
#: `conftest` 是共享物（要动得先停报），所以这一格在本文件里自带一份。
STEP_WAIT_BUDGET_SECONDS = 10.0
STEP_WAIT_POLL_SECONDS = 0.01


async def _wait_until(predicate: Callable[[], bool], note: str) -> None:
    """等到 `predicate()` 为真；预算耗尽还不真 ⇒ 当场红（`note` 说明在等什么）。

    Why 用它取代"再睡一会儿看看"：判据要落在**事件**（副作用清单）上，
    墙钟只当**上限**——负载只会让它多等几轮，不会把绿判成红。
    """
    deadline = time.monotonic() + STEP_WAIT_BUDGET_SECONDS
    while time.monotonic() < deadline:
        if predicate():
            return
        await asyncio.sleep(STEP_WAIT_POLL_SECONDS)
    pytest.fail(f"有界等待超预算（{STEP_WAIT_BUDGET_SECONDS}s）：{note}")


def test_队列超时不取消任务本身() -> None:
    """★ **判别格**（运行时分叉）：超时**不取消**落败的那一支任务。

    ⚠️ 这一格是**被复核时反推出来的**：第一版用 `asyncio.wait_for`——
    它在超时时**cancel 内层任务**，而 `Promise.race` 只丢掉结果、任务照跑。
    一个已经改到一半文件的任务，两种语义的结局完全不同。

    判据：超时抛出来之后，任务**还活着**——我们随后放它走一步、再放一步，
    两个副作用必须**按序**落完（`Promise.race` 的语义：结果丢掉，任务继续）。

    【2026-10-01 订正 · 假红修稳包】原来拿"40ms 超时 vs 60ms 迈第一步"这 20ms 余量判，
    而任务是 `asyncio.sleep(0.06)` 计时的——负载一压事件循环，第一步就在超时**之前**
    落了地，`effects == []` 当场翻。
    改成**事件序**：任务停在我们自己开的闸门上，超时那一刻它**不可能**已经迈步
    （不是"多半还没"）；闸门开一步、验一步。余量与机器快慢无关，判据反而更细。
    """
    queue = MutationQueue()
    effects: list[str] = []
    original = undo.TASK_TIMEOUT_MS

    async def scenario() -> None:
        first_step = asyncio.Event()
        second_step = asyncio.Event()

        async def slow_but_effective() -> None:
            await first_step.wait()
            effects.append("第一步")
            await second_step.wait()
            effects.append("第二步")

        future = asyncio.ensure_future(queue.enqueue("/ws", slow_but_effective))
        with pytest.raises(MutationQueueTimeoutError):
            await future
        assert effects == [], "超时那一刻任务还没跑完——不然这条用例测不到东西"

        # ★ `Promise.race` 的语义：结果被丢掉，**但任务继续**（一步一步放它走）。
        first_step.set()
        await _wait_until(
            lambda: effects == ["第一步"], "超时之后第一步该落下来（任务没被取消）"
        )
        second_step.set()
        await _wait_until(
            lambda: effects == ["第一步", "第二步"], "第二步也该落下来（任务一路跑完）"
        )

    try:
        undo.TASK_TIMEOUT_MS = 40  # type: ignore[misc]
        asyncio.run(scenario())
    finally:
        undo.TASK_TIMEOUT_MS = original  # type: ignore[misc]


# ════════════════════════════════════════════════════════════════════
# 6. Trash（无 bridge 的两条分支）
# ════════════════════════════════════════════════════════════════════


def test_常量段逐字() -> None:
    r"""常量段：`TRASH_ROUTE`、`BRIDGE_TIMEOUT_MS`、`META_JSON_NAME`、`DELETE_UNDO_TTL_MS`。

    ⚠️ `TRASH_BUFFER_DIRNAME` 那一格**不写死字面量**：它等于
    `js_path_join(".stardust", "trash")`——分隔符按平台（win32 回 `\`）。
    所以这里比的是"它等于 `js_path_join(...)`"，**不是**某个固定分隔符的字面量。
    """
    assert TRASH_ROUTE == "/__main/trash"
    assert undo.BRIDGE_TIMEOUT_MS == 10_000
    assert TRASH_BUFFER_DIRNAME == js_path_join(".stardust", "trash")
    assert META_JSON_NAME == ".stardust-meta.json"
    assert DELETE_UNDO_TTL_MS == 10_000


def test_无bridge且非生产时降级成永久删(tmp_path: Path) -> None:
    """没有 bridge 且非 production ⇒ **递归 + force 删除**，并只 warn 一次。

    判据：文件真的不在盘上；`has_warned_no_bridge` 置位（后续不再重复告警）。
    """
    for name in ("STARDUST_MAIN_BRIDGE_URL", "STARDUST_MAIN_BRIDGE_TOKEN", "NODE_ENV"):
        os.environ.pop(name, None)
    service = Trash()
    assert service.bridge_url is None and service.bridge_token is None
    assert service.is_production is False

    victim = tmp_path / "victim.txt"
    victim.write_text("x", encoding="utf-8")
    asyncio.run(service.trash_item(str(victim)))
    assert not victim.exists(), "降级支就是真删"
    assert service.has_warned_no_bridge is True


def test_生产环境且无bridge拒绝删除(tmp_path: Path) -> None:
    """`is_production` 为真时**拒绝一切删除**——文件必须**原样留在盘上**。"""
    for name in ("STARDUST_MAIN_BRIDGE_URL", "STARDUST_MAIN_BRIDGE_TOKEN"):
        os.environ.pop(name, None)
    os.environ["NODE_ENV"] = "production"
    try:
        service = Trash()
        assert service.is_production is True
        victim = tmp_path / "keep.txt"
        victim.write_text("must stay", encoding="utf-8")
        with pytest.raises(TrashBridgeUnavailableError) as raised:
            asyncio.run(service.trash_item(str(victim)))
        assert "main bridge unavailable; refusing to permanently delete" in str(raised.value)
        assert victim.read_text(encoding="utf-8") == "must stay", "拒绝 = 一个字节都不动"
    finally:
        os.environ.pop("NODE_ENV", None)


def test_删不存在的路径不算错(tmp_path: Path) -> None:
    """删除不存在的路径不算错（force 语义吞 ENOENT）。

    同类做法：`canvas/file_ops.py` 的 `_delete_or_trash` 的 `force` 语义。"""
    for name in ("STARDUST_MAIN_BRIDGE_URL", "STARDUST_MAIN_BRIDGE_TOKEN", "NODE_ENV"):
        os.environ.pop(name, None)
    asyncio.run(Trash().trash_item(str(tmp_path / "never-existed")))


# ════════════════════════════════════════════════════════════════════
# 7. TrashBuffer（真文件 / 真 meta / 真改名）
# ════════════════════════════════════════════════════════════════════


def _buffer(workspace: Path) -> TrashBuffer:
    return TrashBuffer(trash=Trash(), workspace=None, assets=None)


def test_缓冲删除把文件改名进_stardust_trash并写meta(workspace: Path) -> None:
    """`buffer_delete`：建条目目录 → 改名 → 写 meta 文件 → 排定时器。

    形状逐条：`entry_dir = <ws>/.stardust/trash/<uuid>`、`buffered_path =
    path.join(entry_dir, basename(original_path))`、
    `meta = { originalPath, uuid, deletedAt: <毫秒时间戳> }`。
    """
    service = _buffer(workspace)
    target = workspace / "media" / "a.txt"

    async def scenario() -> str:
        uuid = await service.buffer_delete(str(workspace), str(target))
        service.pending[uuid].handle.cancel()  # 别让 10s 定时器在测试后放炮
        return uuid

    uuid = asyncio.run(scenario())
    entry_dir = Path(workspace / ".stardust" / "trash" / uuid)
    assert entry_dir.is_dir()
    assert not target.exists(), "原位置的文件要没了"
    assert (entry_dir / "a.txt").read_text(encoding="utf-8") == "hello"
    meta = json.loads((entry_dir / META_JSON_NAME).read_text(encoding="utf-8"))
    assert meta["originalPath"] == str(target)
    assert meta["uuid"] == uuid
    assert isinstance(meta["deletedAt"], int) and meta["deletedAt"] > 0
    assert service.pending_count() == 1


def test_restore把文件放回原处并清掉条目目录(workspace: Path) -> None:
    """`restore`：取消定时器 → 改名回去 → `rm -rf` 条目目录。"""
    service = _buffer(workspace)
    target = workspace / "media" / "a.txt"

    async def scenario() -> None:
        uuid = await service.buffer_delete(str(workspace), str(target))
        await service.restore(str(workspace), uuid, str(target))

    asyncio.run(scenario())
    assert target.read_text(encoding="utf-8") == "hello", "字节要一模一样地回来"
    assert not (workspace / ".stardust" / "trash").exists() or not any(
        (workspace / ".stardust" / "trash").iterdir()
    )
    assert service.pending_count() == 0, "定时器那笔账要销掉"


def test_restore已promote过的uuid抛ENOENT(workspace: Path) -> None:
    """★ **判别格**：`restore` **不幂等**——条目已被 promote（定时器到期或工作区清理）
    之后，文件不在缓冲里，改名抛 `ENOENT`。调用方把 `ENOENT` 当 `'expired'` 处理。

    这一格是上层 `expired` 分支的判别依据——所以它必须真抛。
    """
    service = _buffer(workspace)
    target = workspace / "media" / "a.txt"

    async def scenario() -> None:
        uuid = await service.buffer_delete(str(workspace), str(target))
        await service.promote(str(workspace), uuid)
        with pytest.raises(FileNotFoundError):
            await service.restore(str(workspace), uuid, str(target))

    asyncio.run(scenario())


def test_promote把缓冲文件推给trash_service并清条目目录(workspace: Path) -> None:
    """`promote`：`find_buffered_file` → `trash.trash_item` → `rm -rf entry_dir`
    → 观察者（没装时那一步空转，见下一条）。"""
    trashed: list[str] = []

    class RecordingTrash(Trash):
        async def trash_item(self, abs_path: str) -> None:
            trashed.append(abs_path)

    service = TrashBuffer(trash=RecordingTrash(), workspace=None, assets=None)
    target = workspace / "media" / "a.txt"

    async def scenario() -> str:
        uuid = await service.buffer_delete(str(workspace), str(target))
        await service.promote(str(workspace), uuid)
        return uuid

    uuid = asyncio.run(scenario())
    assert len(trashed) == 1
    assert Path(trashed[0]).name == "a.txt"
    assert Path(trashed[0]).parent.name == uuid
    assert not (workspace / ".stardust" / "trash" / uuid).exists()
    assert service.pending_count() == 0


def test_observer端点没装时promote末行空转(workspace: Path) -> None:
    """`promote` 末行有观察者才调：`if self.observer: self.observer(workspace, uuid)`。

    ★ **`set_promotion_observer` 在 `src/` 里没有调用点** ⇒ 生产上观察者恒为 `None` ⇒
    这一行**永远不执行**。本用例钉住"没装就什么也不发生"，并单独钉住"装了就会调"
    （证明这一行本身是活的，不是被删了）。
    """
    service = _buffer(workspace)
    calls: list[tuple[str, str]] = []
    target = workspace / "media" / "a.txt"

    async def scenario() -> str:
        uuid = await service.buffer_delete(str(workspace), str(target))
        await service.promote(str(workspace), uuid)
        return uuid

    asyncio.run(scenario())
    assert calls == [], "没装 observer → 一次都不调"

    service.set_promotion_observer(lambda ws, uuid: calls.append((ws, uuid)))
    target.write_text("again", encoding="utf-8")

    async def scenario2() -> str:
        uuid = await service.buffer_delete(str(workspace), str(target))
        await service.promote(str(workspace), uuid)
        return uuid

    uuid = asyncio.run(scenario2())
    assert calls == [(str(workspace), uuid)], "装了就该被调——这一行是活的"


def test_find_buffered_file跳过meta且容忍多余兄弟(workspace: Path) -> None:
    """`find_buffered_file`：返回条目目录里**第一个非 meta 文件**的名字。

    目录项次序不定，实现 `sorted()` 后取第一个（登记在反向义务表）。
    """
    service = _buffer(workspace)
    entry_dir = workspace / ".stardust" / "trash" / "u1"
    entry_dir.mkdir(parents=True)
    (entry_dir / META_JSON_NAME).write_text("{}", encoding="utf-8")
    assert asyncio.run(service.find_buffered_file(str(entry_dir))) is None
    (entry_dir / "payload.bin").write_bytes(b"x")
    assert asyncio.run(service.find_buffered_file(str(entry_dir))) == str(
        entry_dir / "payload.bin"
    )
    assert asyncio.run(service.find_buffered_file(str(workspace / "nope"))) is None


def test_buffer_root与entry_dir的形状(workspace: Path) -> None:
    """`buffer_root_for` / `entry_dir_for`——两层都是 `path.join`。

    ⚠️ **分隔符按平台**：win32 上回 `\\`。本文件曾把
    `TRASH_BUFFER_DIRNAME` 写死成固定分隔符，就是被这条抓住的。
    """
    service = _buffer(workspace)
    assert service.buffer_root_for(str(workspace)) == js_path_join(
        str(workspace), TRASH_BUFFER_DIRNAME
    )
    assert service.entry_dir_for(str(workspace), "u") == js_path_join(
        service.buffer_root_for(str(workspace)), "u"
    )


def test_scan_residuals把残留推进回收站(workspace: Path) -> None:
    """`scan_residuals`：走文件系统、**不看内存那张 pending**。

    文件系统是唯一事实来源（内存 `pending` 只记待推进条目，不参与对账）。
    """
    trashed: list[str] = []

    class RecordingTrash(Trash):
        async def trash_item(self, abs_path: str) -> None:
            trashed.append(abs_path)

    service = TrashBuffer(trash=RecordingTrash(), workspace=None, assets=None)
    residue = workspace / ".stardust" / "trash" / "crashed-uuid"
    residue.mkdir(parents=True)
    (residue / "leftover.txt").write_text("residual", encoding="utf-8")
    (residue / META_JSON_NAME).write_text("{}", encoding="utf-8")

    asyncio.run(service.scan_residuals(str(workspace)))
    assert len(trashed) == 1 and trashed[0].endswith("leftover.txt")
    assert not residue.exists()
    assert service.pending_count() == 0, "扫残留不动那张 pending 表"


def test_scan_residuals目录不存在时静默返回(workspace: Path) -> None:
    """缓冲目录不存在时静默返回（ENOENT 被吞，其余异常照抛）。"""
    asyncio.run(_buffer(workspace).scan_residuals(str(workspace)))


def test_cancel_all_for_workspace只推那个工作区(tmp_path: Path) -> None:
    """`cancel_all_for_workspace`：按 `workspace_root` 过滤后逐个 `promote`。

    ★ 在 `src/` 里没有调用点——保留实现与用例。
    """
    trashed: list[str] = []

    class RecordingTrash(Trash):
        async def trash_item(self, abs_path: str) -> None:
            trashed.append(abs_path)

    service = TrashBuffer(trash=RecordingTrash(), workspace=None, assets=None)
    a_ws = tmp_path / "a"
    b_ws = tmp_path / "b"
    for ws, name in ((a_ws, "a.txt"), (b_ws, "b.txt")):
        (ws / "media").mkdir(parents=True)
        (ws / "media" / name).write_text("x", encoding="utf-8")

    async def scenario() -> None:
        await service.buffer_delete(str(a_ws), str(a_ws / "media" / "a.txt"))
        await service.buffer_delete(str(b_ws), str(b_ws / "media" / "b.txt"))
        await service.cancel_all_for_workspace(str(a_ws))

    asyncio.run(scenario())
    assert len(trashed) == 1, "只推被点名的那个工作区"
    assert trashed[0].endswith("a.txt")
    assert service.pending_count() == 1, "另一个工作区那笔账不动"


def test_workspace宿主为None时生命周期钩子不跑(workspace: Path) -> None:
    """★ **未绑定工作区那一支**：`on_module_init` / `on_application_shutdown` 第一句
    都判 `workspace` 是否为空，为空就早返回。

    我方没有依赖注入容器 ⇒ 没跑过生产入口时 `workspace` 是 `None` ⇒ 钩子**早返回**。
    **接法**：把工作区服务绑给单例 + 在启动/关闭时各调一次——生产上就是这么做的：
    `server/entry.py` 的 `boot_workspace` 绑 `trash_buffer.workspace` 并跑启动扫、
    退出时 `shutdown_workspace` 跑关闭扫（2026-09-24 接线）。本用例钉的是**没绑时那一支**，
    接线那一半由 `tests/server/test_entry_boot.py` 钉。
    """
    service = _buffer(workspace)
    residue = workspace / ".stardust" / "trash" / "r1"
    residue.mkdir(parents=True)
    (residue / "x.txt").write_text("x", encoding="utf-8")
    asyncio.run(service.on_module_init())
    asyncio.run(service.on_application_shutdown())
    assert residue.exists(), "workspace 为 None → 残留原样留着（未绑定工作区那一支）"


def test_删除窗口到期后自动promote(workspace: Path) -> None:
    """定时器那一条：TTL 到了**自己**去 promote。

    Why 缩短 TTL 而不是等 10 秒：`DELETE_UNDO_TTL_MS` 是模块常量，用例里改成 30ms
    再改回来——**判据（到期就 promote）一个字没动**。
    """
    trashed: list[str] = []

    class RecordingTrash(Trash):
        async def trash_item(self, abs_path: str) -> None:
            trashed.append(abs_path)

    original = undo.DELETE_UNDO_TTL_MS
    service = TrashBuffer(trash=RecordingTrash(), workspace=None, assets=None)
    target = workspace / "media" / "a.txt"

    async def scenario() -> None:
        await service.buffer_delete(str(workspace), str(target))
        await asyncio.sleep(0.15)

    try:
        undo.DELETE_UNDO_TTL_MS = 30  # type: ignore[misc]
        asyncio.run(scenario())
    finally:
        undo.DELETE_UNDO_TTL_MS = original  # type: ignore[misc]

    assert len(trashed) == 1, "到期没被推走就是定时器没排上"
    assert service.pending_count() == 0


# ════════════════════════════════════════════════════════════════════
# 7.5 P-33-2：promote 之后清资产行（缓冲窗口里行不许丢）
# ════════════════════════════════════════════════════════════════════


def _service_with_assets(assets: object) -> TrashBuffer:
    """带 `assets` 的缓冲服务（`trash` 与 `_buffer` 同形）。"""
    return TrashBuffer(trash=Trash(), workspace=None, assets=assets)


def _enroll(workspace: Path, relative: str = "media/a.txt") -> Vault:
    """把 `workspace/<relative>` 真入册一行（读口走公开的 `get_by_path`）。"""
    vault = Vault(workspace)
    outcome = vault.enroll_asset(str(workspace / relative))
    assert outcome.kind == "enrolled", outcome
    assert vault.get_by_path(relative) is not None
    return vault


def test_set_undo_vault同时把vault绑给缓冲单例(workspace: Path) -> None:
    """P-33-2 接线：`set_undo_vault` 绑 `_undo_vault` 的那一处**同样**绑 `trash_buffer.assets`。

    Why 同一处：`Undo` 与 `TrashBuffer` 要拿同一个资产服务；
    我方没有依赖注入容器，这两条路都从 `set_undo_vault` 这**一个**进程级口取。
    """
    vault = Vault(workspace)
    undo.set_undo_vault(vault)
    assert undo.trash_buffer.assets is vault
    undo.set_undo_vault(None)
    assert undo.trash_buffer.assets is None, "解绑也要幂等（reset_for_tests 走这一支）"


def test_缓冲删除后资产行还在_撤销窗口里行不许丢(
    workspace: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """`buffer_delete`：10 秒撤销窗口里**行必须还在**（撤销的前提）。

    我方 `Vault` 没有软删口（`soft_delete`）⇒ 能力守卫跳过这一步，
    **不许**尝试调用后吃 AttributeError（那会每次删除都刷一条假 warn）。
    """
    vault = _enroll(workspace)
    service = _service_with_assets(vault)
    target = workspace / "media" / "a.txt"

    async def scenario() -> None:
        uuid = await service.buffer_delete(str(workspace), str(target))
        service.pending[uuid].handle.cancel()  # 别让 10s 定时器在用例后放炮

    with caplog.at_level(logging.WARNING, logger="canvas.undo"):
        asyncio.run(scenario())

    assert not target.exists(), "文件进缓冲"
    assert vault.get_by_path("media/a.txt") is not None, "缓冲窗口里行还在——撤销靠它"
    assert not [
        record
        for record in caplog.records
        if "softDelete failed" in record.getMessage()
    ], "能力守卫：我方 Vault 没有 soft_delete，不许尝试调用再吃 AttributeError"


def test_restore后资产行还在_文件回来(
    workspace: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """`restore`：文件改名回原位，**行一个字节都不动**（撤销 = 时间倒流）。

    我方 `Vault` 没有 `clear_soft_delete` ⇒ 能力守卫跳过；不许尝试后吃 AttributeError。
    """
    vault = _enroll(workspace)
    service = _service_with_assets(vault)
    target = workspace / "media" / "a.txt"

    async def scenario() -> None:
        uuid = await service.buffer_delete(str(workspace), str(target))
        await service.restore(str(workspace), uuid, str(target))

    with caplog.at_level(logging.WARNING, logger="canvas.undo"):
        asyncio.run(scenario())

    assert target.read_text(encoding="utf-8") == "hello", "字节要一模一样地回来"
    assert vault.get_by_path("media/a.txt") is not None, "撤销后行必须还在"
    assert not [
        record
        for record in caplog.records
        if "clearSoftDelete failed" in record.getMessage()
    ], "能力守卫：我方 Vault 没有 clear_soft_delete，不许尝试调用"


def test_promote后资产行被清_幽灵行不再留(workspace: Path) -> None:
    """★ **判别格**（P-33-2）：缓冲窗口到期、文件推进回收站之后，资产行**被清掉**。

    此前 `TrashBuffer.assets` 恒为 `None` ⇒ `promote` 的清行分支走不到，
    文件没了而行还在——reconcile 只把它标成 missing，幽灵行就是从这里来的。
    """
    vault = _enroll(workspace)
    trashed: list[str] = []

    class RecordingTrash(Trash):
        async def trash_item(self, abs_path: str) -> None:
            trashed.append(abs_path)

    service = TrashBuffer(trash=RecordingTrash(), workspace=None, assets=vault)
    target = workspace / "media" / "a.txt"

    async def scenario() -> str:
        uuid = await service.buffer_delete(str(workspace), str(target))
        await service.promote(str(workspace), uuid)
        return uuid

    uuid = asyncio.run(scenario())

    assert len(trashed) == 1, "文件真的推进回收站了"
    assert vault.get_by_path("media/a.txt") is None, "promote 之后行必须清掉"
    assert not (workspace / ".stardust" / "trash" / uuid).exists(), "条目目录收掉"


def test_promote在无assets时不清行也不炸(workspace: Path) -> None:
    """能力守卫第一格：`assets is None`（进程单例还没绑/没跑过入口）⇒ promote 照常走完。

    行原样留着是**绑定前的旧行为**，不是新逻辑的漏网——没有宿主就没有清行责任。
    """
    vault = _enroll(workspace)
    trashed: list[str] = []

    class RecordingTrash(Trash):
        async def trash_item(self, abs_path: str) -> None:
            trashed.append(abs_path)

    service = TrashBuffer(trash=RecordingTrash(), workspace=None, assets=None)
    target = workspace / "media" / "a.txt"

    async def scenario() -> None:
        uuid = await service.buffer_delete(str(workspace), str(target))
        await service.promote(str(workspace), uuid)

    asyncio.run(scenario())
    assert len(trashed) == 1
    assert vault.get_by_path("media/a.txt") is not None, "没绑 assets ⇒ 行不动"


def test_promote在assets缺少软删与清行口时全部跳过(
    workspace: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """能力守卫第二格：`assets` 不是 `None` 但没有软删/清行那三个口 ⇒ 三个分支全跳过。

    Why 这一条：`set_undo_vault` 之后 `assets` 不再恒为 `None`——若守卫只看
    `is not None`，我方 `Vault` 会在 `promote` 里对着
    `hard_delete_soft_deleted_before` 吃 AttributeError，每次 10 秒到期刷一条假告警。
    """

    class _NoPurgeCapability:
        """只有 `assets` 这个名字，没有那三个口（对照我方 `Vault` 的能力面）。"""

    trashed: list[str] = []

    class RecordingTrash(Trash):
        async def trash_item(self, abs_path: str) -> None:
            trashed.append(abs_path)

    service = TrashBuffer(
        trash=RecordingTrash(), workspace=None, assets=_NoPurgeCapability()
    )
    target = workspace / "media" / "a.txt"

    async def scenario() -> None:
        uuid = await service.buffer_delete(str(workspace), str(target))
        await service.promote(str(workspace), uuid)

    with caplog.at_level(logging.WARNING, logger="canvas.undo"):
        asyncio.run(scenario())

    assert len(trashed) == 1
    assert not [
        record
        for record in caplog.records
        if "hardDeleteSoftDeletedBefore failed" in record.getMessage()
    ], "能力守卫：没有这个口就不许尝试调用"


def _seed_residual(workspace: Path, original_path: Path) -> Path:
    """摆一条"崩溃留下的"残留条目（真目录、真缓冲文件、真 meta）——与 `buffer_delete` 同形。"""
    residue = workspace / ".stardust" / "trash" / "crashed-uuid"
    residue.mkdir(parents=True)
    (residue / "leftover.txt").write_text("residual", encoding="utf-8")
    (residue / META_JSON_NAME).write_text(
        json.dumps({"originalPath": str(original_path)}), encoding="utf-8"
    )
    return residue


class _RecordingTrash(Trash):
    """把推进回收站的路径记下来，不做真删除（本节四条用例共用）。"""

    def __init__(self) -> None:
        super().__init__()
        self.trashed: list[str] = []

    async def trash_item(self, abs_path: str) -> None:
        self.trashed.append(abs_path)


class _RemovingTrash(_RecordingTrash):
    """记录 + **真的把文件移走**——重试类用例要"文件已离开、条目里只剩 meta"的真形状。

    `_RecordingTrash` 只记录不删，条目目录里的缓冲文件还在；下一次扫描会把它当成
    新残留再推一次（多一条记录）。重试用例要用本条，才与生产里 `trash_item` 成功后的
    目录状态一致。
    """

    async def trash_item(self, abs_path: str) -> None:
        await super().trash_item(abs_path)
        os.remove(abs_path)


def test_scan_residuals推进残留后也清资产行(workspace: Path) -> None:
    """★ P-33-2 第二格：`scan_residuals` **不经过 `promote`**——它自己的 trash→rmtree
    循环也必须按同一口径清资产行（崩溃恢复/启动扫/关闭扫都走这一条）。

    判据刻意用 **meta 里的 `originalPath`**（`media/a.txt`）而不是缓冲文件名
    （`leftover.txt`）：只有"meta 在读 rmtree **之前**读到"时行才会被清——把读 meta
    挪到 rmtree 之后，降级支只拿得到 `leftover.txt`，匹配不到行，本用例红。
    """
    vault = _enroll(workspace)
    recorder = _RecordingTrash()
    service = TrashBuffer(trash=recorder, workspace=None, assets=vault)
    residue = _seed_residual(workspace, workspace / "media" / "a.txt")

    asyncio.run(service.scan_residuals(str(workspace)))

    assert len(recorder.trashed) == 1 and recorder.trashed[0].endswith("leftover.txt")
    assert not residue.exists(), "条目目录收掉"
    assert vault.get_by_path("media/a.txt") is None, "残留推进回收站之后行必须清掉"


def test_scan_residuals在无assets时保持原行为不炸(workspace: Path) -> None:
    """能力守卫第一格：`assets is None` ⇒ 扫描照常走完、行原样留着（绑定前的旧行为）。"""
    vault = _enroll(workspace)
    recorder = _RecordingTrash()
    service = TrashBuffer(trash=recorder, workspace=None, assets=None)
    residue = _seed_residual(workspace, workspace / "media" / "a.txt")

    asyncio.run(service.scan_residuals(str(workspace)))

    assert len(recorder.trashed) == 1
    assert not residue.exists()
    assert vault.get_by_path("media/a.txt") is not None, "没绑 assets ⇒ 行不动"


def test_scan_residuals在assets无清行口时跳过清行(
    workspace: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """能力守卫第二格：`assets` 存在但没有 `delete_row_by_path` ⇒ 跳过，不尝试调用。

    Why 这一条：生产绑定之后 `assets` 不再恒为 `None`——若守卫只看 `is not None`，
    每次启动/关闭扫都会对着一个没有该口的宿主吃 AttributeError。
    """
    vault = _enroll(workspace)
    recorder = _RecordingTrash()
    service = TrashBuffer(trash=recorder, workspace=None, assets=object())
    residue = _seed_residual(workspace, workspace / "media" / "a.txt")

    with caplog.at_level(logging.WARNING, logger="canvas.undo"):
        asyncio.run(service.scan_residuals(str(workspace)))

    assert len(recorder.trashed) == 1
    assert not residue.exists()
    assert vault.get_by_path("media/a.txt") is not None, "没有那个口 ⇒ 行不动"
    assert not [
        record for record in caplog.records if "deleteRowByPath failed" in record.getMessage()
    ], "能力守卫：没有这个口就不许尝试调用"


def test_scan_residuals清行失败只warn不中断扫描(
    workspace: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """清行是**附带账**：`delete_row_by_path` 炸了只 warn，扫描本身必须走完。

    Why：启动/关闭扫的第一职责是"文件真的离开缓冲"；行没清掉不许反过来让整个扫描
    失败（那会把启动路径带崩）。★ P2-2（2026-10-18 e1 复核）：条目目录**保留**作为
    下一次扫描的重试靶子——清行失败后先 rmtree 会让 `scan_residuals` 再无靶可扫，
    `reconcile` 又只标 missing 不删行，幽灵行就成了永久债。
    """

    class _ExplodingPurge:
        def delete_row_by_path(self, rel_path: str) -> bool:
            raise RuntimeError("库已关（测例替身）")

    recorder = _RecordingTrash()
    service = TrashBuffer(
        trash=recorder, workspace=None, assets=_ExplodingPurge()
    )
    residue = _seed_residual(workspace, workspace / "media" / "a.txt")

    with caplog.at_level(logging.WARNING, logger="canvas.undo"):
        asyncio.run(service.scan_residuals(str(workspace)))

    assert len(recorder.trashed) == 1
    assert residue.exists(), "清行失败 ⇒ 条目目录保留，作为下一次扫描的重试靶子"
    assert any(
        "deleteRowByPath failed" in record.getMessage() for record in caplog.records
    ), "失败必须留下 warn（不许静默）"


def test_promote清行失败时保留条目目录_下一次扫描补清(
    workspace: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """★ P2-2 判别格（2026-10-18 e1 复核退回）：清行失败 ⇒ 条目目录**不 rmtree**。

    旧形状是"先 rmtree 后清行"：库被占/磁盘满时目录已没，`scan_residuals` 无靶可扫、
    `reconcile` 只标 missing 不删行——日志里那句"next scanResiduals will catch the
    orphan row"不成立。新形状：文件已推进回收站后**先清行、成功才 rmtree**；失败时
    条目里只剩 meta，留作下一次扫描的重试靶子。本用例第二次扫描**清行成功**后，
    行被清、目录被收。
    """
    vault = _enroll(workspace)
    purge_calls = {"count": 0}

    class _FailOncePurge:
        def delete_row_by_path(self, rel_path: str) -> bool:
            purge_calls["count"] += 1
            if purge_calls["count"] == 1:
                raise RuntimeError("库被占（测例替身）")
            return vault.delete_row_by_path(rel_path)

    recorder = _RemovingTrash()
    service = TrashBuffer(
        trash=recorder, workspace=None, assets=_FailOncePurge()
    )
    target = workspace / "media" / "a.txt"

    async def scenario() -> str:
        uuid = await service.buffer_delete(str(workspace), str(target))
        await service.promote(str(workspace), uuid)
        return uuid

    with caplog.at_level(logging.WARNING, logger="canvas.undo"):
        uuid = asyncio.run(scenario())

    entry_dir = workspace / ".stardust" / "trash" / uuid
    assert len(recorder.trashed) == 1, "文件真的推进回收站了"
    assert entry_dir.exists(), "清行失败 ⇒ 条目目录必须保留（这就是重试靶子）"
    assert vault.get_by_path("media/a.txt") is not None, "行没清掉就还在"
    assert any(
        "deleteRowByPath failed" in record.getMessage() for record in caplog.records
    ), "失败必须留下 warn（不许静默）"

    asyncio.run(service.scan_residuals(str(workspace)))

    assert purge_calls["count"] == 2, "第二次扫描真的又清了一次行"
    assert not entry_dir.exists(), "这次清行成功 ⇒ 目录被收"
    assert vault.get_by_path("media/a.txt") is None, "行被清掉"


def test_scan_residuals清行失败时保留条目目录_再扫一次补清(
    workspace: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """★ P2-2 第二格：`scan_residuals` 自己那条路同样"先清行、成功才 rmtree"。

    残留条目里的文件先推进回收站（真正移走），清行失败 ⇒ 条目目录保留（只剩 meta）；
    下一次扫描没有缓冲文件可推，直接重试清行，成功后收目录。
    """
    vault = _enroll(workspace)
    purge_calls = {"count": 0}

    class _FailOncePurge:
        def delete_row_by_path(self, rel_path: str) -> bool:
            purge_calls["count"] += 1
            if purge_calls["count"] == 1:
                raise RuntimeError("库被占（测例替身）")
            return vault.delete_row_by_path(rel_path)

    recorder = _RemovingTrash()
    service = TrashBuffer(
        trash=recorder, workspace=None, assets=_FailOncePurge()
    )
    residue = _seed_residual(workspace, workspace / "media" / "a.txt")

    with caplog.at_level(logging.WARNING, logger="canvas.undo"):
        asyncio.run(service.scan_residuals(str(workspace)))

    assert len(recorder.trashed) == 1
    assert residue.exists(), "清行失败 ⇒ 目录保留，下一次扫描才有靶子"
    assert (residue / META_JSON_NAME).exists(), "meta 还在——重试靠它读 originalPath"
    assert vault.get_by_path("media/a.txt") is not None
    assert any(
        "deleteRowByPath failed" in record.getMessage() for record in caplog.records
    )

    asyncio.run(service.scan_residuals(str(workspace)))

    assert purge_calls["count"] == 2
    assert not residue.exists(), "第二次清行成功 ⇒ 目录被收"
    assert vault.get_by_path("media/a.txt") is None


def test_promote清行查无此行时照样收掉条目目录(workspace: Path) -> None:
    """`deleted=False`（行本来就不在 / 从没入册）属于「可 rmtree」。

    能力守卫与"查无此行"都不是失败：没有要清的行，条目目录没有存在的理由。
    """
    vault = Vault(workspace)  # 故意不 enroll：清行会回 False
    recorder = _RemovingTrash()
    service = TrashBuffer(trash=recorder, workspace=None, assets=vault)
    target = workspace / "media" / "a.txt"

    async def scenario() -> str:
        uuid = await service.buffer_delete(str(workspace), str(target))
        await service.promote(str(workspace), uuid)
        return uuid

    uuid = asyncio.run(scenario())

    assert len(recorder.trashed) == 1
    assert not (workspace / ".stardust" / "trash" / uuid).exists(), "查无此行 ⇒ 照样收目录"
    assert vault.get_by_path("media/a.txt") is None


def test_promote清行走工作线程不占事件循环(workspace: Path) -> None:
    """★ P2-1 判别格（2026-10-18 e1 复核退回）：同步 SQLite 调用不许上事件循环。

    `Vault.delete_row_by_path` 是同步写（`busy_timeout=5000`）——直调会在库被占时
    卡住全站唯一的事件循环至多 5 秒。判据用**线程身份**：调用发生的线程必须不是
    事件循环线程（与 `canvas/file_ops.py` 的 `_delete_row_by_api` 一样走
    `asyncio.to_thread`）。
    """
    vault = _enroll(workspace)
    purge_threads: list[int] = []
    loop_thread: dict[str, int] = {}

    class _ThreadProbe:
        def delete_row_by_path(self, rel_path: str) -> bool:
            purge_threads.append(threading.get_ident())
            return vault.delete_row_by_path(rel_path)

    service = TrashBuffer(
        trash=_RemovingTrash(), workspace=None, assets=_ThreadProbe()
    )
    target = workspace / "media" / "a.txt"

    async def scenario() -> None:
        loop_thread["ident"] = threading.get_ident()
        uuid = await service.buffer_delete(str(workspace), str(target))
        await service.promote(str(workspace), uuid)

    asyncio.run(scenario())

    assert len(purge_threads) == 1, "promote 清行只调一次"
    assert purge_threads[0] != loop_thread["ident"], (
        "清行走 asyncio.to_thread ⇒ 必须在 worker 线程里执行，不许占事件循环"
    )


# ════════════════════════════════════════════════════════════════════
# 8. Undo：execute_atomic 四种逆操作（真 tmp 目录）
# ════════════════════════════════════════════════════════════════════


def _controller(workspace: Path, trash_buffer: TrashBuffer | None = None) -> Undo:
    return Undo(
        stack=OperationStack(),
        queue=MutationQueue(),
        trash_buffer=trash_buffer if trash_buffer is not None else _buffer(workspace),
    )


def test_逆操作_rename把文件改回旧名(tmp_path: Path) -> None:
    """`rename` / `move` 的逆操作：改名 `from → to`，结果 `restored:[op.to]`。

    op 的 `from` 是**改完之后**的路径、`to` 是**改之前**的。
    """
    workspace = tmp_path / "ws"
    workspace.mkdir()
    old = workspace / "old.txt"
    new = workspace / "new.txt"
    new.write_text("payload", encoding="utf-8")
    controller = _controller(workspace)

    result = asyncio.run(
        controller.execute_atomic(
            str(workspace), {"type": "rename", "from": str(new), "to": str(old)}
        )
    )
    assert result == {"restored": [str(old)], "failed": []}
    assert old.read_text(encoding="utf-8") == "payload"
    assert not new.exists()


def test_逆操作_目标已存在时覆盖不是报错(tmp_path: Path) -> None:
    """★ **判别格**（平台语义分叉）：JS 的 `rename` 在 win32 上走
    `MoveFileEx(MOVEFILE_REPLACE_EXISTING)` ⇒ **目标存在时覆盖**；Python 的
    `os.rename` 目标存在会抛 `FileExistsError`。

    同样的语义判断在 `src/canvas/text_versions.py` 的 `materialize` 也有记载：
    覆盖语义要求用覆盖式改名，而不是 `os.rename`。

    把 `os.replace` 换回 `os.rename`，本用例在 Windows 上会红。
    """
    workspace = tmp_path / "ws"
    workspace.mkdir()
    old = workspace / "old.txt"
    new = workspace / "new.txt"
    old.write_text("OLD", encoding="utf-8")
    new.write_text("NEW", encoding="utf-8")
    controller = _controller(workspace)

    result = asyncio.run(
        controller.execute_atomic(
            str(workspace), {"type": "rename", "from": str(new), "to": str(old)}
        )
    )
    assert result == {"restored": [str(old)], "failed": []}
    assert old.read_text(encoding="utf-8") == "NEW", "覆盖，不是报冲突"


def test_逆操作_duplicate删掉副本(tmp_path: Path) -> None:
    """`duplicate` 的逆操作：删资产行（失败只 warn）+ 删除副本文件 →
    `restored:[op.created]`。"""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    copy = workspace / "copy.txt"
    copy.write_text("dup", encoding="utf-8")
    controller = _controller(workspace)

    result = asyncio.run(
        controller.execute_atomic(str(workspace), {"type": "duplicate", "created": str(copy)})
    )
    assert result == {"restored": [str(copy)], "failed": []}
    assert not copy.exists()


def test_逆操作_delete走trash_buffer_restore(tmp_path: Path) -> None:
    """`delete` 的逆操作：`trash_buffer.restore(workspace_root, uuid, original_path)`。"""
    workspace = tmp_path / "ws"
    (workspace / "media").mkdir(parents=True)
    target = workspace / "media" / "a.txt"
    target.write_text("hello", encoding="utf-8")
    buffer = _buffer(workspace)
    controller = _controller(workspace, buffer)

    async def scenario() -> dict[str, list[object]]:
        uuid = await buffer.buffer_delete(str(workspace), str(target))
        return await controller.execute_atomic(
            str(workspace),
            {"type": "delete", "uuid": uuid, "originalPath": str(target)},
        )

    result = asyncio.run(scenario())
    assert result == {"restored": [str(target)], "failed": []}
    assert target.read_text(encoding="utf-8") == "hello"


def test_逆操作_未知类型被catch收成failed一项() -> None:
    """未知类型抛 `UnhandledAtomicOpTypeError`——抛在 `try` 里 ⇒ 本意是收成 `failed` 一项。

    ⚠️ **这一格还有个第二层**：收的时候要调 `path_for_failure(op)`，而它对未知类型**也抛**
    ⇒ 那条异常会穿出去。所以这里断言的不是"回了一个 failed 表"，而是**它抛**
    （`test_undo未知op类型时错误文案来自path_for_failure` 钉的是它最终落在哪）。
    """
    controller = Undo(
        stack=OperationStack(), queue=MutationQueue(), trash_buffer=TrashBuffer()
    )
    with pytest.raises(UnhandledAtomicOpTypeError) as raised:
        asyncio.run(controller.execute_atomic("/ws", {"type": "nope", "z": 1}))
    assert str(raised.value) == (
        'pathForFailure: unhandled atomic op type: {"type":"nope","z":1}'
    )


def test_逆操作_失败项的错误分类来自errno() -> None:
    """★ **判别格**：`rename` 的源文件不在盘上 → `FileNotFoundError` → `errno.ENOENT`
    → `classify_error` 回 **`"expired"`**。

    这一格是上层 `expired` 分支的判别依据——它必须真的走到 `expired`，
    不能因为 Python 的 `errno` 是整数就落 `"unknown"`。
    """
    workspace = Path(os.environ.get("TEMP", "/tmp")) / "undo-m9-missing"
    controller = Undo(
        stack=OperationStack(), queue=MutationQueue(), trash_buffer=TrashBuffer()
    )
    result = asyncio.run(
        controller.execute_atomic(
            str(workspace),
            {
                "type": "rename",
                "from": str(workspace / "gone.txt"),
                "to": str(workspace / "old.txt"),
            },
        )
    )
    assert result["restored"] == []
    assert result["failed"][0]["errorType"] == "expired"
    assert result["failed"][0]["path"] == str(workspace / "old.txt")


def test_batch扇出并拼结果(tmp_path: Path) -> None:
    """`execute`：batch 逐个子项 `execute_atomic` 后
    把子结果的 `restored` / `failed` 拼回总表。"""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    one = workspace / "one.txt"
    two = workspace / "two.txt"
    one.write_text("1", encoding="utf-8")
    two.write_text("2", encoding="utf-8")
    controller = _controller(workspace)

    result = asyncio.run(
        controller.execute(
            str(workspace),
            {
                "type": "batch",
                "ops": [
                    {"type": "duplicate", "created": str(one)},
                    {"type": "duplicate", "created": str(two)},
                    {"type": "rename", "from": str(workspace / "gone"), "to": str(workspace / "x")},
                ],
            },
        )
    )
    assert result["restored"] == [str(one), str(two)]
    assert len(result["failed"]) == 1 and result["failed"][0]["errorType"] == "expired"


# ════════════════════════════════════════════════════════════════════
# 9. summarize（逐例钉一张表）
# ════════════════════════════════════════════════════════════════════

_ATOMIC_OP = {"type": "rename", "from": "/new", "to": "/old"}
_BATCH_OP = {"type": "batch", "ops": [_ATOMIC_OP]}

# ★ 逐格写死（**不是手算**）：改坏 `summarize` 必须红。
_SUMMARIZE_CASES: tuple[tuple[str, object, dict[str, object], dict[str, object]], ...] = (
    (
        "failed空",
        _ATOMIC_OP,
        {"restored": ["/old"], "failed": []},
        {"ok": True, "restored": ["/old"]},
    ),
    (
        "原子全失败",
        _ATOMIC_OP,
        {"restored": [], "failed": [{"path": "/old", "reason": "boom", "errorType": "expired"}]},
        {"ok": False, "errorType": "expired", "errorMessage": "boom"},
    ),
    (
        "原子全失败_无errorType",
        _ATOMIC_OP,
        {"restored": [], "failed": [{"path": "/old", "reason": "boom"}]},
        {"ok": False, "errorType": "unknown", "errorMessage": "boom"},
    ),
    (
        "原子全失败_errorType为null",
        _ATOMIC_OP,
        {"restored": [], "failed": [{"path": "/old", "reason": "b", "errorType": None}]},
        {"ok": False, "errorType": "unknown", "errorMessage": "b"},
    ),
    (
        # 空串 `errorType` 原样保留（`""` 不被兜底成 `"unknown"`）
        "原子全失败_errorType为空串",
        _ATOMIC_OP,
        {"restored": [], "failed": [{"path": "/o", "reason": "r", "errorType": ""}]},
        {"ok": False, "errorType": "", "errorMessage": "r"},
    ),
    (
        # `reason` 缺席 ⇒ **没有 `errorMessage` 键**（不落 `None`）
        "原子全失败_reason缺席",
        _ATOMIC_OP,
        {"restored": [], "failed": [{"path": "/o", "errorType": "expired"}]},
        {"ok": False, "errorType": "expired"},
    ),
    (
        # batch 那一支同样保留空串 `errorType`，且 `failed[]` 只有 path/reason
        "batch全失败_errorType为空串",
        _BATCH_OP,
        {
            "restored": [],
            "failed": [
                {"path": "/o", "reason": "r", "errorType": ""},
                {"path": "/p", "reason": "s", "errorType": "x"},
            ],
        },
        {
            "ok": False,
            "errorType": "",
            "errorMessage": "r",
            "failed": [{"path": "/o", "reason": "r"}, {"path": "/p", "reason": "s"}],
        },
    ),
    (
        "batch全失败",
        _BATCH_OP,
        {
            "restored": [],
            "failed": [
                {"path": "/a", "reason": "r1", "errorType": "path-conflict"},
                {"path": "/b", "reason": "r2", "errorType": "unknown"},
            ],
        },
        {
            "ok": False,
            "errorType": "path-conflict",
            "errorMessage": "r1",
            "failed": [{"path": "/a", "reason": "r1"}, {"path": "/b", "reason": "r2"}],
        },
    ),
    (
        "partial",
        _ATOMIC_OP,
        {"restored": ["/ok"], "failed": [{"path": "/bad", "reason": "r", "errorType": "expired"}]},
        {"ok": False, "errorType": "partial", "restored": ["/ok"], "failed": [{"path": "/bad", "reason": "r"}]},
    ),
    (
        "partial_batch",
        _BATCH_OP,
        {"restored": ["/ok"], "failed": [{"path": "/bad", "reason": "r", "errorType": "expired"}]},
        {"ok": False, "errorType": "partial", "restored": ["/ok"], "failed": [{"path": "/bad", "reason": "r"}]},
    ),
    (
        "两者皆空",
        _ATOMIC_OP,
        {"restored": [], "failed": []},
        {"ok": True, "restored": []},
    ),
)


@pytest.mark.parametrize(("label", "op", "result", "expected"), _SUMMARIZE_CASES)
def test_summarize逐例对固化表(
    label: str, op: object, result: dict[str, object], expected: dict[str, object]
) -> None:
    """`summarize`：**十一格逐例钉死**。

    四处最容易写错的地方，各由一格钉住：
    - `errorType` 的兜底只认"缺席 / `None`"（**不是真值判定**）→ 「为 `None`」与
      「**为空串**」两格（空串出来的是 `""`——真值判定版本会红）；
    - `reason` 缺席 ⇒ **不落 `errorMessage` 键**（不是落一个 `None`）→「`reason` 缺席」那格；
    - batch 与原子**出口不同形状**（batch 多带 `failed[]`，且子项只留 `path`/`reason`）；
    - `failed` 为空时 `restored` 空表也回 `{"ok":true,"restored":[]}`（不是 `partial`）。
    """
    controller = Undo(
        stack=OperationStack(), queue=MutationQueue(), trash_buffer=TrashBuffer()
    )
    assert controller.summarize(op, result) == expected, label  # type: ignore[arg-type]


# ════════════════════════════════════════════════════════════════════
# 10. Undo.undo（从入口走）
# ════════════════════════════════════════════════════════════════════


def test_undo空栈回empty_stack(tmp_path: Path) -> None:
    """入口那一格（路由用例也钉了，这里是服务层的直接判别）。

    ★ 2026-10-17：本用例钉的是**服务层**——`Undo.undo` 返回业务体
    `{ok:false, errorType:"empty-stack"}`（服务层不绑 HTTP）。**HTTP 层**由
    `src/server/routers/undo.py` 翻成 **409 + `{code,message}`**，
    判据在 `test_空栈状态码是409不是201` / `test_空栈的错误体逐字就是code与message`。
    """
    controller = _controller(tmp_path)
    assert asyncio.run(controller.undo(str(tmp_path))) == {
        "ok": False,
        "errorType": "empty-stack",
    }


def test_undo走一遍真撤销(tmp_path: Path) -> None:
    """★ **判别格**：把一条 `duplicate` 逆操作**压进栈**再走 `undo()`——
    文件真的被删掉、走的是 `{ok:true, restored:[…]}` 那一支。

    ⚠️ **这一条自己往栈里压一项**：被测的是 `undo()` 那条**走通**的路径，
    而"栈里有一项"是这个方法的**前提**，不是它要验的东西。
    压栈那一半（`canvas/file_ops.py` 的四个 `push`）由
    `tests/server/test_file_ops_undo.py` 守。
    """
    controller = _controller(tmp_path)
    copy = tmp_path / "copy.txt"
    copy.write_text("dup", encoding="utf-8")
    controller.stack.push(str(tmp_path), {"type": "duplicate", "created": str(copy)})

    body = asyncio.run(controller.undo(str(tmp_path)))
    assert body == {"ok": True, "restored": [str(copy)]}
    assert not copy.exists()
    assert controller.stack.size(str(tmp_path)) == 0, "pop 过了就不能再撤销一次"


def test_undo入队超时回unknown并带文案(tmp_path: Path) -> None:
    """入队超时 → `{ok:false, errorType:"unknown", errorMessage}`。

    `MutationQueue` 超时是**唯一**能在这条路上拒掉 `enqueue` 的东西。
    """
    controller = _controller(tmp_path)
    controller.stack.push(str(tmp_path), {"type": "duplicate", "created": str(tmp_path / "x")})
    original = undo.TASK_TIMEOUT_MS

    async def slow_execute(workspace_root: str, op: object) -> dict[str, list[object]]:
        await asyncio.sleep(1.0)
        return {"restored": [], "failed": []}

    controller.execute = slow_execute  # type: ignore[method-assign]
    try:
        undo.TASK_TIMEOUT_MS = 30  # type: ignore[misc]
        body = asyncio.run(controller.undo(str(tmp_path)))
    finally:
        undo.TASK_TIMEOUT_MS = original  # type: ignore[misc]

    assert body["ok"] is False
    assert body["errorType"] == "unknown"
    patched_timeout_ms = 30
    assert body["errorMessage"] == (
        f"MutationQueue task exceeded {patched_timeout_ms}ms in workspace {tmp_path}"
    )
    assert list(body) == ["ok", "errorType", "errorMessage"]


def test_undo未知op类型时错误文案来自path_for_failure(tmp_path: Path) -> None:
    """★ **判别格**：未知 op 类型进 `execute_atomic` → 抛（本意收成 `failed` 一项）
    → 但那一段在 `catch` 里又调 `path_for_failure(op)`，**它也抛** ⇒ 异常穿出
    `execute_atomic`、再穿出 `execute`，最后落进 `undo()` 的 `enqueue` 那个 `catch`
    ⇒ `{ok:false, errorType:"unknown", errorMessage:<path_for_failure 那句话>}`。

    这条链把三层异常路径串成一条可观测的出口。
    """
    controller = _controller(tmp_path)
    controller.stack.push(str(tmp_path), {"type": "nope", "z": 1})

    body = asyncio.run(controller.undo(str(tmp_path)))
    assert body == {
        "ok": False,
        "errorType": "unknown",
        "errorMessage": 'pathForFailure: unhandled atomic op type: {"type":"nope","z":1}',
    }


# ════════════════════════════════════════════════════════════════════
# 11. ★ 哨兵：栈的写面还没接
# ════════════════════════════════════════════════════════════════════


# ★ 2026-10-18：哨兵 `test_栈的写面未接_已登记` 已按它自己的说明书撤掉——
# `file_ops.py` 的四条 push 已接回（撤销链 P-02 闭环），它守的假设"栈恒空"不成立。
# 撤前实测红，打印的新集合＝`['canvas/file_ops.py', 'canvas/undo.py']`。
# 守这条线的是 `tests/server/test_file_ops_undo.py`（真 HTTP 删/改/移/复制 → 撤销）。


# ★ 2026-10-18：哨兵 `test_其它模块没接撤销链_已登记` 同批撤掉——
# `file_ops.py` 已 `from canvas.undo import operation_stack, trash_buffer`，
# 它守的"import 面没有撤销链"不成立。两条哨兵换一条真测试：
# `tests/server/test_file_ops_undo.py`（9 例：删/改/移/复制各自的逆操作真落盘）。


# ════════════════════════════════════════════════════════════════════
# 11.5 接线（**2026-09-23 已落地**）
# ════════════════════════════════════════════════════════════════════
#
# 原来那条哨兵（`test_接线欠账_主app里还没有这一条`）已按它自己的说明书
# （"红的时候**删掉这一条**——但**先确认接线真的在**"）、在接线包里连同
# `app.py` 那两行一起删掉。**删之前当场实测过它红**：
# `FAILED tests/undo_test.py::test_接线欠账_主app里还没有这一条 -
# AssertionError: app.py 里出现 undo_router 了 ⇒ 接线已落地 ⇒ 删掉这条哨兵`。
# 守这条线的是
# `tests/server/test_app_router_wiring_m8_m9_m10.py::test_create_app_registers_m9_undo_route`。
#
# ⚠️ **上面两条哨兵已于 2026-10-18 撤掉**（纪律 #35 划掉订正，不删旧句）：
# ~~它们守的是"`file_ops.py` 那四处 `push` 还没接 ⇒ 栈恒空"，接线不改变那件事。~~
# 当天的撤销链收口把四个 push 真接回了（`canvas/file_ops.py` 的
# `delete_op`／`rename_op`／`move_op`／`duplicate_op`）⇒ 假设失效、哨兵按说明书撤。
# 换上的判别格＝`tests/server/test_file_ops_undo.py`（9 例真 HTTP 逆操作落盘）。


# ════════════════════════════════════════════════════════════════════
# 反向义务（纪律 #24 后半）：**哪几条没牙**，说清楚
# ════════════════════════════════════════════════════════════════════
#
# | 用例 / 断言 | 为什么加不出牙 |
# |---|---|
# | `test_常量段逐字` | **覆盖格偏多**：`TRASH_ROUTE` / `META_JSON_NAME` / `DELETE_UNDO_TTL_MS` 三行只读常量、不走路。真判别在 `test_缓冲删除把文件改名进_stardust_trash并写meta`（`META_JSON_NAME` / `TRASH_BUFFER_DIRNAME` 都真用在盘上）。⚠️ 但它**不是**全无牙：`js_path_join(".stardust","trash")` 那一格能咬住"把常量写死成字面量"（实测：改回去 → **1 failed**）。 |
# | ~~`test_接线欠账_主app里还没有这一条`~~ | ~~**哨兵**：它现在绿是因为"还没接线"，**不是因为行为对**。接线落地就红。~~ **已按设计红过、并已撤**（2026-09-23 接线包，见上面 §11.5）。 |
# | `test_工作区键按平台折大小写` | 在**非 win32/darwin** 平台上两个分支结论相同 ⇒ 那条 `if/else` 的另一半在别的机器上没牙（本机 win32 上是判别的）。 |
# | `test_workspace宿主为None时生命周期钩子不跑` | ★ **它钉的是"未绑定工作区"那一支**（`workspace` 为空就早返回）。我方在生产链路上**永远**是这一支 ⇒ 钩子里的**所有**逻辑（含 `scan_residuals`）在服务链路上**走不到**——`scan_residuals` 本体另有直接用例。 |
# | `test_队列超时抛专属异常且文案逐字` / `test_undo入队超时回unknown并带文案` / `test_删除窗口到期后自动promote` | 这三条**靠改模块常量**造边界（`TASK_TIMEOUT_MS` / `DELETE_UNDO_TTL_MS`），跑完在 `finally` 里改回原值。判据一个字没动，但**它们是"改夹具常量"不是"改输入"**——登记在此，免得被读成"纯黑盒"。 |
#
# ## ★ 一次**没牙**是怎么被抓出来的（留档，别重踩）
#
# 第一版突变台账里 `summarize` 的兜底分支（`errorType` 缺席 → `"unknown"`）那一处
# **没红**（8 passed）。根因**不是那条代码对**，而是**用例表少了 `errorType: ""` 这一格**——
# 真值判定只吞空串，`errorType` 取 `None` 那一格两种写法结论相同。
# ⇒ 补上 `{"ok":false,"errorType":"","errorMessage":"r"}` 这一格，现在改坏**会红**。
# **顺手又抓出第二处真分叉**：`reason` 缺席时若落一个 `None`，
# **JSON 序列化会多出一个 `"errorMessage": null`**（合法输出应**没有**那个键）
# ——第一版就是落 `None`。已改成"值为 `None` 就不落键"并加了用例。
