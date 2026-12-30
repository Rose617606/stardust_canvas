r"""类 6「ComfyUI」十件。

下表路由均在 `src/server/routers/` 下（另注者除外）：

| 工具 | 打哪条路由 |
|---|---|
| `list_comfyui_template` | `GET /api/comfyui/workflows`（`src/server/routers/comfyui_workflows.py` 的 `list_workflows_route`）＋ 本地按 `source=="template"` 过滤 |
| `list_comfyui_workflow` | 同上（不过滤） |
| `get_comfyui_workflow` | `GET /api/comfyui/workflows/{id}`（`get_workflow_route`）／`GET /api/comfyui/node-workflows/{node}`（`get_node_workflow_route`）／`GET …/export`（`export_workflow_route`）／`POST …/draft-parameters`（`workflow_draft_params.py` 的 `draft_parameters_route`） |
| `run_comfyui_workflow` | `POST /api/comfyui/workflows/{id}/run`（`workflow_run.py` 的 `run_workflow_route`）＋ 轮询 `GET /api/comfyui/runs/{id}/status`（`run_status_route`） |
| `edit_comfyui_workflow` | `POST /api/comfyui/workflows/edit`（`edit_workflow_route`） |
| `save_comfyui_workflow` | `POST /api/comfyui/workflows/save-node-workflow`（`save_node_workflow_route`） |
| `save_comfyui_run_as_workflow` | `POST /api/comfyui/runs/{id}/save-workflow`（`save_run_workflow_route`） |
| `get_comfyui_run_status` | `GET /api/comfyui/runs/{id}/status`（查无时回落到任务查询路由） |
| `add_comfyui_workflow` | `POST /api/comfyui/workflows/{id}/open`（`open_workflow_route`） |
| `open_comfyui` | 同上（**本仓无内嵌编辑器**，见下） |

## 三处**结构差异**

### 1. `run_comfyui_workflow` 自带等待循环

本工具提交后**自己**就等：截止 3300 秒（`RUN_WAIT_DEADLINE_SECONDS`），每轮间隔
25 秒（`RUN_POLL_INTERVAL_SECONDS`），等的是**网关的批级 status**。提交口是**提交即回**
（回账本 `task_id`，长尾在服务端后台），所以工具里补同一条时序的循环：同一组常数、
同一个终态判据（`terminal`），到点回一份带 `timed_out: true` 的体。

⚠️ **账本"成功即清账"**（`src/engines/comfyui_engine.py` 的 `_OUTCOME_CLEAR`）⇒ 一条跑完的 run 在
status 口是 **404**。所以循环在 404 时回落问**任务查询路由**
（`src/server/routers/generation_task_query.py` 的 `query_generation_task`：`landed_output_files` 那一支按"落点遍历"判成功，并把 `outputs` 带出来）。
两边都没有 ⇒ 查无（见 `_finished_batch` 的 Why）。

### 2. `open_comfyui` / `add_comfyui_workflow` 的落点：**造节点**（没有编辑器）

本仓没有内嵌编辑器，等价物＝**造一个绑定好工作流的画布节点**
（`POST …/open`）：`status: "opened"` 就是"节点在了"（路由 docstring 那张表）。
`open_comfyui` 的入参是**名字**，按"库内 id **或**标题"精确匹配解出 id，再调同一条口；
解不出就报可读错误（不猜）。

### 3. `list_comfyui_template` 的"模板"在本仓**恒空**

模板档＝官方只读集市（`source: "template"`）。本仓运行库只列
**用户工作流**（`source` 恒 `"user"`，`src/server/routers/comfyui_workflows.py` 的 `SOURCE_USER` 那条记录）⇒ 按
`source == "template"` 过滤的结果**恒为空清单**（`{workflows: [], total: 0}`）。
这不是"没实现"，是"本仓没有集市"这件事在工具面上的实话——**空得看得见**
（与 `inputs: []` 那条口径一致）。

## 失败面

这一族**不用** `Error: <message>` 那句纯文本，而是
`isError: true` ＋ 文本 = **一段紧凑 JSON**：`{action, error_code, [reason], message,
[http_status]}`，`action` 是**各件自己的名字**（如 `"Run ComfyUI workflow"`）。
本模块用 `_tool_error` 造这个形状，`action` 常量逐件对应。
`open_comfyui` 是这一族里唯一不走的：它自己 catch 成一句
`打开 ComfyUI 失败：<msg>`。
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Mapping
from typing import Any, Final

from mcp_server.client import CanvasHttpClient
from mcp_server.errors import (
    CanvasResponseShapeError,
    CanvasRouteError,
    CanvasServerUnreachableError,
)
from mcp_server.descriptions import DESCRIPTIONS
from mcp_server.registry import (
    ToolRegistry,
    ToolSpec,
    compact_json,
    plain_error_result,
    structured_result,
)
from mcp_server.schemas import (
    ADD_COMFYUI_WORKFLOW_INPUT,
    EDIT_COMFYUI_WORKFLOW_INPUT,
    GET_COMFYUI_RUN_STATUS_INPUT,
    GET_COMFYUI_WORKFLOW_INPUT,
    LIST_COMFYUI_TEMPLATE_INPUT,
    LIST_COMFYUI_WORKFLOW_INPUT,
    OPEN_COMFYUI_INPUT,
    RUN_COMFYUI_WORKFLOW_INPUT,
    SAVE_COMFYUI_RUN_AS_WORKFLOW_INPUT,
    SAVE_COMFYUI_WORKFLOW_INPUT,
)
from mcp_server.tools.binding import bind_client

logger = logging.getLogger(__name__)

# ── 等待循环的两个常数 ─────────────────────────────────────────────
RUN_WAIT_DEADLINE_SECONDS: Final = 3300.0
RUN_POLL_INTERVAL_SECONDS: Final = 25.0

# 集市的 `source` 值（另一档是 `"user"`）。
SOURCE_TEMPLATE: Final = "template"

# 404 那一格（`COMFYUI_BATCH_NOT_FOUND`，`src/server/routers/comfyui_workflows.py` 的 `COMFYUI_BATCH_NOT_FOUND_CODE`）。
HTTP_NOT_FOUND: Final = 404
# 任务查询口的成功态取值。
TASK_STATUS_SUCCEEDED: Final = "succeeded"

# 失败体的缺省 `error_code`。
ERROR_CODE_TOOL_EXECUTION_FAILED: Final = "tool_execution_failed"

# 各件的工具名字面量（失败体用它标明是哪个工具）。
ACTION_LIST_TEMPLATES: Final = "List ComfyUI templates"
ACTION_LIST_WORKFLOWS: Final = "List ComfyUI workflows"
ACTION_GET_WORKFLOW: Final = "Get ComfyUI workflow"
ACTION_RUN_WORKFLOW: Final = "Run ComfyUI workflow"
ACTION_EDIT_WORKFLOW: Final = "Edit ComfyUI workflow"
ACTION_SAVE_WORKFLOW: Final = "Save ComfyUI workflow"
ACTION_SAVE_RUN_AS_WORKFLOW: Final = "Save ComfyUI run as workflow"
ACTION_RUN_STATUS: Final = "Get ComfyUI run status"
ACTION_ADD_WORKFLOW: Final = "Add ComfyUI workflow copy"
# `open_comfyui` 在这一族里**不走紧凑 JSON 失败体**（它自己 catch 成一句话）；
# 这一格只给它内部那次"选择子解不出来"用。
ACTION_OPEN_COMFYUI: Final = "Open ComfyUI"

# 两句**裸文本**失败（`isError: true` 只带这句话）。
SELECTOR_AT_MOST_ONE_MESSAGE: Final = (
    "Provide at most one of workflow_id or source_node_id; do not retry with guessed ids."
)
# `get_comfyui_workflow` 那一句走紧凑 JSON 失败体——message 即此串。
SELECTOR_EXACTLY_ONE_MESSAGE: Final = "Provide exactly one selector"
# `edit_comfyui_workflow` 未给操作时的那一句。
NO_OPERATIONS_MESSAGE: Final = (
    "No user-confirmed workflow parameter changes were provided"
)
# `save_comfyui_workflow` 缺 name 时的那一句。
NAME_REQUIRED_SAVE_AS_MESSAGE: Final = "name is required for save_as"
# `save_comfyui_run_as_workflow` 那两句（裸文本）。
RUN_SELECTOR_EXACTLY_ONE_MESSAGE: Final = (
    "Provide exactly one of run_id or output_node_id; do not guess."
)
RUN_NAME_REQUIRED_MESSAGE: Final = "name is required for copy mode; ask the user."
# 两个选择子都不给时的那一句：本仓没有会话/画布作用域，改用"库里恰好一条"
# 自动解——见 `_resolve_selector`。
NO_SELECTOR_MESSAGE_TEMPLATE: Final = (
    "No workflow selector was given and this library does not hold exactly one workflow "
    "(found {count}). Pass workflow_id (from list_comfyui_workflow) or source_node_id "
    "(from canvas_list_nodes)."
)
# 只给 `output_node_id` 时的那一句（本仓按 run 记录选现场，没有 receipts）。
OUTPUT_NODE_ID_ALONE_MESSAGE: Final = (
    "output_node_id alone cannot identify a completed run in this port: the ledger "
    "records no per-node output ownership (receipts are absent). Pass run_id instead "
    "(it is the task_id returned by run_comfyui_workflow)."
)
# `open_comfyui` 那一族：它自己 catch，错误文本前缀。
OPEN_COMFYUI_ERROR_PREFIX: Final = "打开 ComfyUI 失败："


def _tool_error(
    action: str,
    message: str,
    *,
    code: str | None = None,
    http_status: int | None = None,
) -> Any:
    """本族的失败体：紧凑 JSON 文本 ＋ `isError`。

    键序：`action` → `error_code` → `[reason]` → `message` → `[http_status]`。
    本仓没有可投 `reason` 的来路，所以恒不投它。
    """
    payload: dict[str, Any] = {
        "action": action,
        "error_code": code or ERROR_CODE_TOOL_EXECUTION_FAILED,
        "message": message,
    }
    if http_status is not None:
        payload["http_status"] = http_status
    return plain_error_result(compact_json(payload))


def _route_failure(action: str, error: Exception) -> Any:
    """一层把"路由拒绝 / 连不上 / 形状破裂"翻成本族那一份失败体。

    `http_status` 只在**路由真回了状态码**时落（`CanvasRouteError`）；连不上与形状破裂
    没有那一格——不许编一个（编了会让 agent 以为对面答了）。
    """
    if isinstance(error, CanvasRouteError):
        return _tool_error(
            action,
            error.message,
            code=error.code,
            http_status=error.status_code,
        )
    if isinstance(error, CanvasServerUnreachableError):
        return _tool_error(action, error.describe())
    return _tool_error(action, str(error))


# ── 选择子解析 ──────────────────────────────────────────────────────


def _selector_text(value: Any) -> str | None:
    """非空字符串才算"给了"（真值判定）。"""
    return value if isinstance(value, str) and value else None


async def _resolve_selector(
    client: CanvasHttpClient,
    workflow_id: str | None,
    source_node_id: str | None,
    *,
    action: str,
) -> tuple[str | None, Any | None]:
    """选择子 → **工作流 id**（本仓的 run / edit / save 都要路径上那个 id）。

    三支的解析规则：

    | 输入 | 行为 |
    |---|---|
    | `workflow_id` | 直接用那个 opaque id（库层自己判在不在） |
    | `source_node_id` | 用该节点草稿：问 `GET /api/comfyui/node-workflows/{id}`（`get_node_workflow_route`），取 `current_workflow_id` |
    | 都不给 | **库里恰好一条**才自动解；否则报可读错（本仓无会话/画布作用域） |
    """
    if workflow_id:
        return workflow_id, None
    if source_node_id:
        try:
            detail = await client.get_node_workflow(source_node_id)
        except Exception as error:  # noqa: BLE001 —— 统一走本族的失败面
            return None, _route_failure(action, error)
        for key in ("current_workflow_id", "id"):
            value = detail.get(key)
            if isinstance(value, str) and value:
                return value, None
        return None, _tool_error(
            action, f"canvas node {source_node_id} is not bound to a workflow"
        )
    try:
        listing = await client.list_workflows()
    except Exception as error:  # noqa: BLE001 —— 统一走本族的失败面
        return None, _route_failure(action, error)
    rows = [row for row in _rows(listing) if isinstance(row.get("id"), str) and row.get("id")]
    if len(rows) == 1:
        return str(rows[0]["id"]), None
    return None, plain_error_result(
        NO_SELECTOR_MESSAGE_TEMPLATE.format(count=len(rows))
    )


def _rows(listing: Mapping[str, Any]) -> list[dict[str, Any]]:
    """清单体的 `workflows[]`（不是数组 ⇒ 契约破裂）。"""
    workflows = listing.get("workflows")
    if not isinstance(workflows, list):
        raise CanvasResponseShapeError(
            context="GET /api/comfyui/workflows", detail="`workflows` is not an array"
        )
    return [dict(row) for row in workflows if isinstance(row, Mapping)]


# ── 清单 / 详情 ─────────────────────────────────────────────────────


async def list_comfyui_template(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> Any:
    """`list_comfyui_template`：过 `source == "template"` 那一档。

    `locale` 收下**不生效**（本仓没有集市那一层）——记一条 debug 日志，不静默
    （见模块头第 3 节）。
    """
    logger.debug("list_comfyui_template: locale=%r 我方无集市，忽略", arguments.get("locale"))
    try:
        listing = await client.list_workflows()
    except Exception as error:  # noqa: BLE001 —— 统一走本族的失败面
        return _route_failure(ACTION_LIST_TEMPLATES, error)
    rows = [row for row in _rows(listing) if row.get("source") == SOURCE_TEMPLATE]
    return structured_result({"workflows": rows, "total": len(rows)})


async def list_comfyui_workflow(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> Any:
    """`list_comfyui_workflow`：库清单**原样**出网。"""
    del arguments  # 本工具没有入参（输入 schema 为空对象）
    try:
        listing = await client.list_workflows()
    except Exception as error:  # noqa: BLE001 —— 统一走本族的失败面
        return _route_failure(ACTION_LIST_WORKFLOWS, error)
    return structured_result({"workflows": _rows(listing)})


async def get_comfyui_workflow(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> Any:
    """`get_comfyui_workflow`：恰一个选择子 → 详情（＋ 两个可选面）。"""
    workflow_id = _selector_text(arguments.get("workflow_id"))
    source_node_id = _selector_text(arguments.get("source_node_id"))
    if (1 if workflow_id else 0) + (1 if source_node_id else 0) != 1:
        return _tool_error(ACTION_GET_WORKFLOW, SELECTOR_EXACTLY_ONE_MESSAGE)

    try:
        if workflow_id:
            detail = await client.get_workflow(workflow_id)
            resolved_id = workflow_id
        else:
            detail = await client.get_node_workflow(str(source_node_id))
            raw_id = detail.get("current_workflow_id") or detail.get("id")
            resolved_id = raw_id if isinstance(raw_id, str) else None
    except Exception as error:  # noqa: BLE001 —— 统一走本族的失败面
        return _route_failure(ACTION_GET_WORKFLOW, error)

    result: dict[str, Any] = dict(detail)
    if arguments.get("include_graph") is True and resolved_id:
        try:
            result["graph"] = await client.export_workflow(resolved_id)
        except Exception as error:  # noqa: BLE001 —— 图是可选面，拿不到要说清
            logger.warning("include_graph：导出失败（%s）", error)
            return _route_failure(ACTION_GET_WORKFLOW, error)
    if arguments.get("include_parameters") is True:
        body = (
            {"workflow_id": resolved_id}
            if resolved_id
            else {"source_node_id": source_node_id}
        )
        try:
            parameters = await client.get_draft_parameters(body)
        except Exception as error:  # noqa: BLE001 —— 统一走本族的失败面
            return _route_failure(ACTION_GET_WORKFLOW, error)
        # 新鲜度闸：两边都给得出 sha 且对不上 ⇒ 回下面的固定文案。
        # ⚠️ 本仓 detail 支（`GET /api/comfyui/workflows/{id}`）**不带** `source_sha256`
        # ⇒ 那一支这一闸不生效。
        detail_sha = detail.get("source_sha256")
        parameter_sha = parameters.get("source_sha256")
        if (
            isinstance(detail_sha, str)
            and detail_sha
            and isinstance(parameter_sha, str)
            and parameter_sha != detail_sha
        ):
            return _tool_error(
                ACTION_GET_WORKFLOW,
                "The workflow Draft changed while its parameter schema was loading. "
                "Inspect it again",
            )
        if isinstance(parameters.get("draft_parameters"), list):
            result["draft_parameters"] = parameters["draft_parameters"]
    return structured_result(result)


# ── 等待循环（run 与 status 两件共用）───────────────────────────────


async def _finished_batch(client: CanvasHttpClient, run_id: str) -> dict[str, Any] | None:
    """status 口 404 之后的回落：问任务查询口"这条跑完了吗"。

    ## Why 需要这一跳（本仓的实情，不是通用写法）

    账本**成功即清账**（`src/engines/comfyui_engine.py` 的 `_OUTCOME_CLEAR`）⇒ 一条跑完的
    run 在 status 口查无（404）。而任务查询口在"账本没记录、**盘上有产物**"时回
    `{ok:true, status:"succeeded", result:{outputs:[…]}}`（`src/server/routers/generation_task_query.py` 的 `succeeded_body`）
    ——那一份正是"跑完了"的证据。两边都没有 ⇒ 回 `None`（查无：可能是失败后清账）。
    """
    try:
        status_code, payload = await client.query_task(run_id)
    except CanvasServerUnreachableError:
        raise
    if status_code // 100 != 2 or not isinstance(payload, Mapping):
        return None
    if payload.get("status") != TASK_STATUS_SUCCEEDED:
        return None
    outputs = _task_outputs(payload)
    # 形状照 status 口的终态体（`src/server/routers/comfyui_workflows.py` 的 `run_status_route` 那一族），只填
    # **有证据的那几格**：产物来自任务查询口的落点遍历 ⇒ succeeded。
    return {
        "batch_id": run_id,
        "status": TASK_STATUS_SUCCEEDED,
        "terminal": True,
        "requested_count": 1,
        "submitted_count": 1,
        "queued_count": 0,
        "running_count": 0,
        "materializing_count": 0,
        "succeeded_count": 1,
        "failed_count": 0,
        "completed_count": 1,
        "runs": [
            {
                "prompt_id": run_id,
                "index": 0,
                "status": TASK_STATUS_SUCCEEDED,
                "output_paths": outputs,
                "output_node_ids": [],
            }
        ],
        "output_paths": outputs,
        "output_node_ids": [],
    }


def _task_outputs(payload: Mapping[str, Any]) -> list[str]:
    """任务查询成功体里的产物路径（`result.outputs`，缺了再看 `asset.paths`）。"""
    result = payload.get("result")
    if isinstance(result, Mapping) and isinstance(result.get("outputs"), list):
        return [entry for entry in result["outputs"] if isinstance(entry, str)]
    asset = payload.get("asset")
    if isinstance(asset, Mapping) and isinstance(asset.get("paths"), list):
        return [entry for entry in asset["paths"] if isinstance(entry, str)]
    return []


async def _await_batch(
    client: CanvasHttpClient,
    run_id: str,
    *,
    deadline_seconds: float,
    poll_interval_seconds: float,
) -> dict[str, Any] | None:
    """轮询一条批直到终态（或到点）。回终态体；**账本查无回 `None`**。

    判据：

    - `terminal === true` ⇒ 终态（原样回）；
    - 到点仍未终态 ⇒ 在最后一份体上补 `timed_out: true`；
    - 404 ⇒ 走 `_finished_batch`（本仓"成功即清账"那一格，见它的 Why）。
    """
    deadline = time.monotonic() + deadline_seconds
    while True:
        try:
            status = await client.get_run_status(run_id)
        except CanvasRouteError as error:
            if error.status_code != HTTP_NOT_FOUND:
                raise
            return await _finished_batch(client, run_id)
        if status.get("terminal") is True:
            return status
        if time.monotonic() >= deadline:
            return {**status, "timed_out": True}
        await asyncio.sleep(
            min(poll_interval_seconds, max(0.0, deadline - time.monotonic()))
        )


# ── 跑 ──────────────────────────────────────────────────────────────


def _run_body(arguments: Mapping[str, Any]) -> dict[str, Any]:
    """`run_comfyui_workflow` 的入参 → 直跑口的体。

    三个键进体（路由只读这三个，其余宽收）：`overrides`（参数覆盖图，原样进体）、
    `count`（**路由只支持 1**，>1 由 `src/server/routers/workflow_run.py` 的
    `_read_count` 里那条 `COUNT_UNSUPPORTED` 400 回绝）、`image_paths`
    不在入参 schema 里（参考素材走 `input_bindings`）。

    ⚠️ 三样**收下不生效**（记 warning，不静默丢——与 `src/server/routers/generation.py` 的
    `_unconsumed_fields` 同一条规矩）：`input_values` / `input_bindings` /
    `repair_operations`（它们要的是"节点 id ＋ 参数名"的寻址面，本仓 `inject` 认的是
    货单声明的键）；`expected_source_sha256`（直跑口没有 CAS 那一格）。
    """
    body: dict[str, Any] = {}
    overrides = arguments.get("overrides")
    if isinstance(overrides, Mapping) and overrides:
        body["overrides"] = dict(overrides)
    count = arguments.get("count")
    if count is not None:
        body["count"] = count
    unconsumed = [
        key
        for key in (
            "input_values",
            "input_bindings",
            "repair_operations",
            "expected_source_sha256",
            "review_mode",
        )
        if arguments.get(key) is not None
    ]
    if unconsumed:
        logger.warning(
            "run_comfyui_workflow：%s 收下但不生效（本仓直跑口只吃 overrides/count，"
            "见工具模块头那一条登记）",
            ", ".join(unconsumed),
        )
    return body


async def run_comfyui_workflow(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> Any:
    """`run_comfyui_workflow`：提交 → **等整批跑完** → 回终态。"""
    workflow_id = _selector_text(arguments.get("workflow_id"))
    source_node_id = _selector_text(arguments.get("source_node_id"))
    if workflow_id and source_node_id:
        return plain_error_result(SELECTOR_AT_MOST_ONE_MESSAGE)

    resolved_id, failure = await _resolve_selector(
        client, workflow_id, source_node_id, action=ACTION_RUN_WORKFLOW
    )
    if failure is not None:
        return failure
    if resolved_id is None:  # 不可达：`_resolve_selector` 的两支互斥
        return _tool_error(ACTION_RUN_WORKFLOW, NO_SELECTOR_MESSAGE_TEMPLATE.format(count=0))

    try:
        submission = await client.run_workflow(resolved_id, _run_body(arguments))
    except Exception as error:  # noqa: BLE001 —— 统一走本族的失败面
        return _route_failure(ACTION_RUN_WORKFLOW, error)

    run_id = submission.get("task_id")
    if not isinstance(run_id, str) or run_id == "":
        return _tool_error(
            ACTION_RUN_WORKFLOW,
            "the run port answered without a task_id",
        )
    try:
        terminal = await _await_batch(
            client,
            run_id,
            deadline_seconds=RUN_WAIT_DEADLINE_SECONDS,
            poll_interval_seconds=RUN_POLL_INTERVAL_SECONDS,
        )
    except Exception as error:  # noqa: BLE001 —— 统一走本族的失败面
        return _route_failure(ACTION_RUN_WORKFLOW, error)
    if terminal is None:
        return _tool_error(
            ACTION_RUN_WORKFLOW,
            f"批次 {run_id} 已不在账本中（既没有记录，也没有已落盘的产物）"
            "——它要么失败后已被结算，要么从未启动。不要盲目重新提交；"
            "先检查画布和服务端日志。",
            code="COMFYUI_BATCH_NOT_FOUND",
        )
    if "workflow_id" not in terminal:
        terminal["workflow_id"] = resolved_id
    return structured_result(terminal)


async def get_comfyui_run_status(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> Any:
    """`get_comfyui_run_status`：长轮询盯一批直到终态或到点。

    等待时长由 `max_wait_seconds` 给（域 5..3300，缺省 3300）。
    """
    batch_id = _selector_text(arguments.get("batch_id"))
    if batch_id is None:
        return _tool_error(ACTION_RUN_STATUS, "batch_id is required")
    max_wait = arguments.get("max_wait_seconds")
    deadline = float(max_wait) if isinstance(max_wait, (int, float)) and not isinstance(max_wait, bool) else RUN_WAIT_DEADLINE_SECONDS
    try:
        terminal = await _await_batch(
            client,
            batch_id,
            deadline_seconds=deadline,
            poll_interval_seconds=RUN_POLL_INTERVAL_SECONDS,
        )
    except Exception as error:  # noqa: BLE001 —— 统一走本族的失败面
        return _route_failure(ACTION_RUN_STATUS, error)
    if terminal is None:
        return _tool_error(
            ACTION_RUN_STATUS,
            "ComfyUI 批次不存在",
            code="COMFYUI_BATCH_NOT_FOUND",
            http_status=HTTP_NOT_FOUND,
        )
    return structured_result(terminal)


# ── 改 / 存 ─────────────────────────────────────────────────────────


async def edit_comfyui_workflow(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> Any:
    """`edit_comfyui_workflow`：恰一个选择子 ＋ 至少一条操作。"""
    workflow_id = _selector_text(arguments.get("workflow_id"))
    source_node_id = _selector_text(arguments.get("source_node_id"))
    if (1 if workflow_id else 0) + (1 if source_node_id else 0) != 1:
        return _tool_error(ACTION_EDIT_WORKFLOW, SELECTOR_EXACTLY_ONE_MESSAGE)
    operations = arguments.get("operations")
    if not isinstance(operations, list) or not operations:
        return _tool_error(ACTION_EDIT_WORKFLOW, NO_OPERATIONS_MESSAGE)

    body: dict[str, Any] = {"operations": list(operations)}
    if workflow_id:
        body["workflow_id"] = workflow_id
    if source_node_id:
        body["source_node_id"] = source_node_id
    if isinstance(arguments.get("expected_source_sha256"), str):
        body["expected_source_sha256"] = arguments["expected_source_sha256"]
    if isinstance(arguments.get("input_bindings"), list):
        body["input_bindings"] = list(arguments["input_bindings"])
    try:
        result = await client.edit_workflow(body)
    except Exception as error:  # noqa: BLE001 —— 统一走本族的失败面
        return _route_failure(ACTION_EDIT_WORKFLOW, error)
    return structured_result(result)


async def save_comfyui_workflow(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> Any:
    """`save_comfyui_workflow`：把画布节点的工作流存档。"""
    body: dict[str, Any] = {}
    for key in (
        "source_node_id",
        "mode",
        "name",
        "expected_source_sha256",
        "overwrite_existing",
    ):
        if arguments.get(key) is not None:
            body[key] = arguments[key]
    if body.get("mode") == "save_as" and not _selector_text(body.get("name")):
        return _tool_error(ACTION_SAVE_WORKFLOW, NAME_REQUIRED_SAVE_AS_MESSAGE)
    try:
        result = await client.save_node_workflow(body)
    except Exception as error:  # noqa: BLE001 —— 统一走本族的失败面
        return _route_failure(ACTION_SAVE_WORKFLOW, error)
    return structured_result(result)


async def save_comfyui_run_as_workflow(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> Any:
    """`save_comfyui_run_as_workflow`：把跑完那次的实际参数存成条目。"""
    run_id = _selector_text(arguments.get("run_id"))
    output_node_id = _selector_text(arguments.get("output_node_id"))
    if (1 if run_id else 0) + (1 if output_node_id else 0) != 1:
        return plain_error_result(RUN_SELECTOR_EXACTLY_ONE_MESSAGE)
    mode = arguments.get("mode") if isinstance(arguments.get("mode"), str) else "copy"
    name = _selector_text(arguments.get("name"))
    if mode == "copy" and not name:
        return plain_error_result(RUN_NAME_REQUIRED_MESSAGE)

    body: dict[str, Any] = {"mode": mode}
    if name:
        body["name"] = name
    if output_node_id:
        body["output_node_id"] = output_node_id
    if arguments.get("overwrite_existing") is not None:
        body["overwrite_existing"] = arguments["overwrite_existing"]
    # ⚠️ 本仓这条口的选择子是**路径上的 `run_id`**（`output_node_id` 收下校验存在性，
    # 但恒按 run 记录选现场：没有 receipts，`src/server/routers/comfyui_workflows.py` 的 `save_run_workflow_route` 那条记录）。
    # 只给了 `output_node_id` 时**没有 run_id 可用** ⇒ 得先把它解出来。
    if run_id is None:
        # 只给了 `output_node_id`：本仓**解不出**它对应的那条 run —— 账本记录里没有
        # "产物落在哪个节点"这一格（任务查询体里 `output_node_ids` 恒空），没有
        # receipts。猜一个 run_id＝拿别人的现场存条目 ⇒ 明说、不放行。
        logger.warning("save_comfyui_run_as_workflow：只给了 output_node_id，本仓解不出 run")
        return _tool_error(
            ACTION_SAVE_RUN_AS_WORKFLOW,
            OUTPUT_NODE_ID_ALONE_MESSAGE,
            code="COMFYUI_BATCH_NOT_FOUND",
        )
    try:
        result = await client.save_run_workflow(run_id, body)
    except Exception as error:  # noqa: BLE001 —— 统一走本族的失败面
        return _route_failure(ACTION_SAVE_RUN_AS_WORKFLOW, error)
    return structured_result(result)


# ── 造节点 / 打开 ───────────────────────────────────────────────────


async def add_comfyui_workflow(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> Any:
    """`add_comfyui_workflow`：为某条工作流建一个新画布节点。"""
    workflow_id = _selector_text(arguments.get("workflow_id"))
    if workflow_id is None:
        return _tool_error(ACTION_ADD_WORKFLOW, "workflow_id is required")
    try:
        result = await client.open_workflow(workflow_id, {})
    except Exception as error:  # noqa: BLE001 —— 统一走本族的失败面
        return _route_failure(ACTION_ADD_WORKFLOW, error)
    return structured_result(result)


async def open_comfyui(client: CanvasHttpClient, arguments: Mapping[str, Any]) -> Any:
    """`open_comfyui`：**只在用户明说时调**。

    本仓没有内嵌编辑器（模块头第 2 节）⇒ 等价物是"造/复用那个绑定好的画布节点"：
    入参 `workflow`（**名字**）按"库内 id 或标题精确相等"解出 id，再走同一条 open 口。
    解不出就按本文件的错误前缀回一句。
    """
    requested = _selector_text(arguments.get("workflow"))
    try:
        if requested is None:
            resolved_id, failure = await _resolve_selector(
                client, None, None, action=ACTION_OPEN_COMFYUI
            )
            if failure is not None:
                return failure
        else:
            listing = await client.list_workflows()
            rows = _rows(listing)
            matches = [
                row
                for row in rows
                if requested in (row.get("id"), row.get("title"), row.get("name"))
            ]
            if len(matches) != 1:
                return plain_error_result(
                    f"{OPEN_COMFYUI_ERROR_PREFIX}没有唯一匹配的工作流：{requested!r}"
                    f"（本库匹配 {len(matches)} 条）。请先调用 "
                    "list_comfyui_workflow，再传精确的 id 或标题。"
                )
            resolved_id = str(matches[0]["id"])
        result = await client.open_workflow(str(resolved_id), {})
    except Exception as error:  # noqa: BLE001 —— 本文件自行 catch 成一句错误文本
        return plain_error_result(f"{OPEN_COMFYUI_ERROR_PREFIX}{error}")
    return structured_result(result)


# ── 注册 ────────────────────────────────────────────────────────────


#: 本族里**要不要人批**的两件：`run_comfyui_workflow` 与 `edit_comfyui_workflow`
#: 带 `requires_confirmation=True`，确认逻辑由 `confirm_gate.py` 的确认门统一承担。
CONFIRMABLE_TOOLS: Final = frozenset({"run_comfyui_workflow", "edit_comfyui_workflow"})


def register_comfyui_tools(registry: ToolRegistry, client: CanvasHttpClient) -> None:
    """把类 6 十件挂上（**次序＝清单/详情 → 跑 → 改/存 → 状态 → 造节点/打开**）。"""
    handlers: tuple[tuple[str, dict[str, Any], Any], ...] = (
        ("list_comfyui_template", LIST_COMFYUI_TEMPLATE_INPUT, list_comfyui_template),
        ("list_comfyui_workflow", LIST_COMFYUI_WORKFLOW_INPUT, list_comfyui_workflow),
        ("get_comfyui_workflow", GET_COMFYUI_WORKFLOW_INPUT, get_comfyui_workflow),
        ("run_comfyui_workflow", RUN_COMFYUI_WORKFLOW_INPUT, run_comfyui_workflow),
        ("edit_comfyui_workflow", EDIT_COMFYUI_WORKFLOW_INPUT, edit_comfyui_workflow),
        ("save_comfyui_workflow", SAVE_COMFYUI_WORKFLOW_INPUT, save_comfyui_workflow),
        (
            "save_comfyui_run_as_workflow",
            SAVE_COMFYUI_RUN_AS_WORKFLOW_INPUT,
            save_comfyui_run_as_workflow,
        ),
        ("get_comfyui_run_status", GET_COMFYUI_RUN_STATUS_INPUT, get_comfyui_run_status),
        ("add_comfyui_workflow", ADD_COMFYUI_WORKFLOW_INPUT, add_comfyui_workflow),
        ("open_comfyui", OPEN_COMFYUI_INPUT, open_comfyui),
    )
    for name, schema, handler in handlers:
        registry.register(
            ToolSpec(
                name=name,
                description=DESCRIPTIONS[name],
                input_schema=schema,
                requires_confirmation=name in CONFIRMABLE_TOOLS,
            ),
            bind_client(client, handler),
        )


__all__ = [
    "add_comfyui_workflow",
    "edit_comfyui_workflow",
    "get_comfyui_run_status",
    "get_comfyui_workflow",
    "list_comfyui_template",
    "list_comfyui_workflow",
    "open_comfyui",
    "register_comfyui_tools",
    "run_comfyui_workflow",
    "save_comfyui_run_as_workflow",
    "save_comfyui_workflow",
]
