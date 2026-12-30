r"""「小」包：八条画布辅助路由。

| 路由 | 状态码 |
|---|---|
| `GET  api/canvas/selection` | 200 |
| `POST api/canvas/selection` | **204**（无响应体） |
| `POST api/canvas/text-edit-state` | **204**（无响应体） |
| `POST api/canvas/plugin-data` | 201 |
| `POST api/canvas/plugin-data/read` | 201 |
| `POST api/canvas/placeholder-group` | 201 |
| `POST api/canvas/group-recent-outputs` | 201 |
| `POST api/canvas/recovery-result` | 201 |

## 状态码口径

两条推送路由（`selection` / `text-edit-state`）是 **fire-and-forget**：服务端只记录
状态，客户端不需要读回任何东西，所以回 **204 且没有响应体**。其余五条是创建语义，
回 201；读取选中态那条回 200。

**204 没有响应体。** 别习惯性地回 `{}`——`{}` 是一个两字节的 JSON 文档，
与「响应体不含客户端需要的信息」的语义不符。实现上用
`Response(status_code=204)` 显式表达空体：FastAPI 的默认 `JSONResponse` 会把
`None` 渲染成 `null` 四个字节，那不是「空体」。

## 入参面：DTO 形状 + 未知字段拒绝

六条带 DTO 形状的路由走 `check_dto_gate`。`recovery-result` 不在其中：它的参数
在运行时没有可校验的类，因此既没有未知字段闸、也没有类型闸，唯一的校验是
`result` 只能取 `restored` 与 `failed` 两个值。

未知字段 → 400，消息形如 `property <name> should not exist`。
`placeholder-group` 的 `cells` 递归校验：嵌套对象里的未知字段同样 400，消息带父路径
前缀（`cells.0.property foo should not exist`）。

三条 DTO 约束同时生效：只收声明过的字段、类型校验、未知字段拒绝。本包对未知字段
选择拒绝而不是放行；仓库里另有一批更早的路由对未知字段放行，两处口径不同，
本包按严格一档执行。

**接线**：六条路由的 DTO 类记录在 `dto_whitelist.WHITELIST_CHILDREN`，形状闸的唯一入口是
`check_dto_gate`；本文件不维护第二份白名单。嵌套消息带的父路径前缀是该闸的
既定输出。
"""

from __future__ import annotations

import json
import logging
from typing import Any, Mapping

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import JSONResponse

from canvas.group_ops import GROUP_LAYOUT_KINDS, GroupNodesRefusedError, normalize_group_label
from canvas.gateway_telemetry import (
    CANVAS_RECOVERY_EVENT,
    CANVAS_RECOVERY_SEVERITY_FAILED,
    CANVAS_RECOVERY_SEVERITY_OK,
    emit_gateway_telemetry,
    non_negative_rounded_count,
)
from canvas.placeholder_batch import (
    DEFAULT_PLACEHOLDER_GROUP_LAYOUT,
    PlaceholderSourceNotFoundError,
    build_placeholders_for_batch,
    group_built_nodes_and_broadcast,
)
from canvas.plugin_data import (
    PLUGIN_STORAGE_KEY,
    PluginDataError,
    PluginStorage,
    plugin_node_not_found_error,
    plugin_not_a_plugin_node_error,
)
from canvas.recent_outputs import group_recent_outputs
from canvas.selection_state import CanvasSelectionState
from canvas.service import Canvas
# 形状闸的唯一入口：未知字段拒绝、键序、以及"原型链那 13 个名字"的规则都收敛在
# 这里，`dto_whitelist` 的判据与既有校验行为一致。
#
# 六条路由的 DTO 形状记录在 `WHITELIST_CHILDREN` 里（含 `placeholder-group` 的嵌套
# `cells`），白名单只有这一处出处，本文件不再维护本地的白名单元组。
# `placeholder-group` 的嵌套消息带父路径前缀（`cells.0.property foo should not
# exist`），这是该闸的既定输出。
from server.dto_whitelist import (
    DTO_ROUTE_GROUP_RECENT_OUTPUTS,
    DTO_ROUTE_PLACEHOLDER_GROUP,
    DTO_ROUTE_PLUGIN_DATA,
    DTO_ROUTE_PLUGIN_DATA_READ,
    DTO_ROUTE_SELECTION,
    DTO_ROUTE_TEXT_EDIT_STATE,
    check_dto_gate,
)

logger = logging.getLogger(__name__)

# 本包八条路由挂在 `/api/canvas` 前缀下（与画布其余路由共用同一前缀）。
API_PREFIX = "/api/canvas"

# 请求形状错误的业务码。**与 `server/app.py` 同值**（那个文件里叫
# `INVALID_REQUEST_CODE`）。这里重抄一份常量的**理由只有一个**：模块级
# `from server.app import …` 会成环（app.py 要 include 本文件）。
# 后续若把它提成共享常量，本行应改为 import。
INVALID_REQUEST_CODE = "INVALID_REQUEST"

# 会话 id 的请求头名：`group-recent-outputs` 从**请求头** `x-session-id` 上取
# 会话 id，不在 body 里。
SESSION_ID_HEADER = "x-session-id"

# `PushSelectionDto.nodeIds`：`@IsArray() @IsString({each:true})`
# ——**没有** `@ArrayMinSize`，所以 `[]` 是合法入参（与 `nodes/delete` 那条刻意不同）。
SELECTION_NODE_IDS_MESSAGE = "nodeIds must be an array of strings"

# `PushTextEditStateDto` 三个字段**全必填**：
# `nodeId` / `editSessionId` 是 `@IsString() @IsNotEmpty()`、`active` 是 `@IsBoolean()`。
# 三句分开写：谁的约束坏了，客户端该改的入参不一样。
TEXT_EDIT_STATE_NODE_ID_MESSAGE = "nodeId must be a non-empty string"
TEXT_EDIT_STATE_SESSION_ID_MESSAGE = "editSessionId must be a non-empty string"
TEXT_EDIT_STATE_ACTIVE_MESSAGE = "active must be a boolean"

# `AddPlaceholderGroupDto`。
# `cells` 是 `@IsArray() @ArrayMinSize(1) @ValidateNested({each:true}) @Type(PlaceholderCellDto)`。
PLACEHOLDER_GROUP_SOURCE_MESSAGE = "sourceNodeId must be a non-empty string"
PLACEHOLDER_GROUP_CELLS_MESSAGE = (
    "cells must be an array of at least one placeholder cell object"
)
PLACEHOLDER_GROUP_LABEL_MESSAGE = "label must be a string"
PLACEHOLDER_GROUP_LAYOUT_MESSAGE = "layout must be one of grid, vertical"
# `PlaceholderCellDto`：`prompt` / `model` 必填非空，
# `mediaType` / `aspectRatio` 可选字符串。
PLACEHOLDER_CELL_MESSAGE = (
    "each cell must have a non-empty prompt and model; "
    "mediaType and aspectRatio must be strings"
)

# `GroupRecentOutputsDto`：只有 `label` 一个字段。
GROUP_RECENT_OUTPUTS_LABEL_MESSAGE = "label must be a string"

# `POST api/canvas/recovery-result` 的那一句。
INVALID_CANVAS_RECOVERY_RESULT_MESSAGE = "画布恢复结果无效"

# `reportCanvasRecovery` 认的两个值，**只有这两个**。
CANVAS_RECOVERY_RESULTS: tuple[str, ...] = ("restored", "failed")

# `AddPlaceholderGroupDto.cells` 的 `@ArrayMinSize(1)`。
PLACEHOLDER_GROUP_CELL_MIN = 1

# 两条 plugin-data 路由的必填字段消息。`@IsString() @IsNotEmpty()`
PLUGIN_NODE_ID_MESSAGE = "nodeId must be a non-empty string"
PLUGIN_KEY_MESSAGE = "key must be a non-empty string"
PLUGIN_DELETE_KEY_MESSAGE = "deleteKey must be a boolean"


# ── 从 `server/app.py` 借来的三个 HTTP 层件 ────────────────────────
#
# 这三件是**共用的边界契约**，各自抄一份会漂成两种形态：
#
# | 件 | 为什么不能抄 |
# |---|---|
# | `_read_body_within_limit` | 16MB 上限对 `/api/canvas` 生效；抄一份 = 两处各判一次上限，迟早分叉 |
# | `_payload_too_large` | 413 的**响应体**是出网契约 |
# | `_group_refused_body` | `group`/`ungroup` 那条结构化 400 的**固定文案**（含 em dash 与 `~1s`），必须与 `app.py` 那份一致 |
#
# **函数内 import**：模块级 import 会成环——`server/app.py` 要 include 本文件，
# 而那时 `server.app` 尚在初始化中。函数内 import 发生在请求处理时，模块早已
# 装载完毕。
#
# ⚠️ **刻意没有借 `map_error_to_http`**：它的返回形状（从 `(状态码, 码)` 升级为
# 整个响应体）正在演进，借它等于把本文件钉在一个变动的签名上。本路由里唯一会
# 走到它的场景是 `placeholder-group` 落盘时被两道闸拒绝（409）——那需要
# "新增节点"触发一次破坏性拒绝，正常路径上不可达。


def _borrow_read_body_within_limit() -> Any:
    from server.app import _read_body_within_limit

    return _read_body_within_limit


def _borrow_payload_too_large() -> Any:
    from server.app import _payload_too_large

    return _payload_too_large


def _borrow_group_refused_body() -> Any:
    from server.app import _group_refused_body

    return _group_refused_body


# ── 出参小件 ────────────────────────────────────────────────────────


def _no_content() -> Response:
    """204 的应答：**一个字节都没有**。

    Why 显式回 `Response`：`status_code=204` 只是状态码，FastAPI 仍会用默认的
    `JSONResponse` 渲染处理函数的返回值——`None` 会渲染成 `null`（4 字节）。
    本包 204 的语义是"没有响应体"，不是"响应体是 null"。
    """
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _invalid_request(message: str) -> JSONResponse:
    """形状闸的 400：`{code, message}`——本边界的约定（与 `app.py` 保持一致）。"""
    return JSONResponse(
        status_code=400, content={"code": INVALID_REQUEST_CODE, "message": message}
    )


def _not_json() -> JSONResponse:
    """body 不是一个 JSON 文档。400——客户端重发是有意义的（与 `app.py` 同源）。"""
    return JSONResponse(status_code=400, content={"code": "INVALID_JSON"})


async def _parse_body(request: Request) -> tuple[Any | None, JSONResponse | None]:
    """把请求体读成 JSON；失败时回 `(None, 该回的响应)`。

    三件事的次序与 `app.py` 那些写路由**一致**：

    1. **体积**先判（读之前就判，超了不读进来）；
    2. **零长度 → `{}`**：严格 JSON 解析器对零长度 body 有特判，所以
       `POST api/canvas/selection` 发一个空 body 是**合法的**（`{}` 过 DTO 时
       `nodeIds` 缺席 → 400；而 `recovery-result` 的 `{}` → `result` 不是那两个
       值 → 400）；
    3. 解析失败 → 400 `INVALID_JSON`。
    """
    read_body_within_limit = _borrow_read_body_within_limit()
    raw = await read_body_within_limit(request)
    if raw is None:
        return None, _borrow_payload_too_large()()
    try:
        return (json.loads(raw) if raw else {}), None
    except (ValueError, RecursionError):
        # `json.JSONDecodeError` ⊂ `ValueError`；超长整数字面量与深嵌套各是另一种
        # （与 `app.py` 的保存路由同源：漏掉哪一种都是一次 500）。
        logger.warning("rejected a canvas body that is not valid JSON")
        return None, _not_json()


# ── 路由 ────────────────────────────────────────────────────────────


def create_router(service: Canvas) -> APIRouter:
    """建这一包的 `APIRouter`。**注册由 `app.py` 统一做**（本文件不碰 `app.py`）。

    三个服务实例挂在这个 router 上：

    - `CanvasSelectionState`：内存态，与工作区同生命周期；
    - `PluginStorage`：`<workspace>/plugin-storage.json` 的**唯一写者**
      （与 `Vault` 同一约束：同一份文件只能有一个实例，否则内存副本互相覆盖）。
    """
    workspace_dir = service.workspace_dir
    selection = CanvasSelectionState(workspace_dir)
    plugin_storage = PluginStorage(workspace_dir)

    router = APIRouter()

    # ── GET api/canvas/selection（200）────────────────────────────

    @router.get(f"{API_PREFIX}/selection")
    async def read_selection() -> Any:
        """当前选中 + 每个选中节点的摘要 + 谁开着全屏编辑器。

        形态三格（在 `CanvasSelectionState.get_selection_detail` 里逐条注释）：
        空选中、有选中、以及 `editing` 那一键**只在编辑器开着时出现**。
        """
        canvas = await service.get_canvas()
        return selection.get_selection_detail(canvas, service.node_summary_asset_index())

    # ── POST api/canvas/selection（**204**，无体）──────────────────

    # Why `response_model=None`：FastAPI 会把返回注解 `Any` 当成一个响应模型，
    # 而它有一条断言"204/304 不许有响应体"。204 的语义本来就没有体，
    # 显式关掉模型即可——**不是**为了绕过一条检查。
    @router.post(
        f"{API_PREFIX}/selection",
        status_code=status.HTTP_204_NO_CONTENT,
        response_model=None,
    )
    async def push_selection(request: Request) -> Any:
        """渲染端把当前选中推上来。**fire-and-forget**：204，无体。

        服务端只把选中集记进内存态，不回读任何内容。
        """
        payload, failure = await _parse_body(request)
        if failure is not None:
            return failure
        unknown = check_dto_gate(DTO_ROUTE_SELECTION, payload)
        if unknown is not None:
            return _invalid_request(unknown)
        node_ids = payload.get("nodeIds") if isinstance(payload, Mapping) else None
        # `@IsArray() @IsString({each:true})`——**没有** `@ArrayMinSize`：
        # `[]` 合法（"取消选中"就是推一个空表）。
        if not isinstance(node_ids, list) or not all(
            isinstance(node_id, str) for node_id in node_ids
        ):
            return _invalid_request(SELECTION_NODE_IDS_MESSAGE)
        selection.set_selection(node_ids)
        return _no_content()

    # ── POST api/canvas/text-edit-state（**204**，无体）────────────

    @router.post(
        f"{API_PREFIX}/text-edit-state",
        status_code=status.HTTP_204_NO_CONTENT,
        response_model=None,
    )
    async def push_text_edit_state(request: Request) -> Any:
        """渲染端推全屏文本编辑器的开/关。**fire-and-forget**：204，无体。

        三个字段**全必填**，少一个都是 400——少了 `active` 就分不出"开"还是"关"，
        少了 `editSessionId` 就认不出"关的是哪一个"（见 `set_text_edit_state`
        的 Why）。
        """
        payload, failure = await _parse_body(request)
        if failure is not None:
            return failure
        unknown = check_dto_gate(DTO_ROUTE_TEXT_EDIT_STATE, payload)
        if unknown is not None:
            return _invalid_request(unknown)
        if not isinstance(payload, Mapping):
            return _invalid_request(TEXT_EDIT_STATE_NODE_ID_MESSAGE)
        node_id = payload.get("nodeId")
        if not isinstance(node_id, str) or node_id == "":
            return _invalid_request(TEXT_EDIT_STATE_NODE_ID_MESSAGE)
        edit_session_id = payload.get("editSessionId")
        if not isinstance(edit_session_id, str) or edit_session_id == "":
            return _invalid_request(TEXT_EDIT_STATE_SESSION_ID_MESSAGE)
        active = payload.get("active")
        if not isinstance(active, bool):
            return _invalid_request(TEXT_EDIT_STATE_ACTIVE_MESSAGE)
        selection.set_text_edit_state(
            {"nodeId": node_id, "editSessionId": edit_session_id}, active
        )
        return _no_content()

    # ── POST api/canvas/plugin-data（201）─────────────────────────

    @router.post(f"{API_PREFIX}/plugin-data", status_code=status.HTTP_201_CREATED)
    async def write_plugin_data(request: Request) -> Any:
        """往一个已安装 HTML 插件节点的独立 KV 里写一个键。

        出网体**四个键**：`{nodeId, key, keys, totalBytes}`。`write()` 内部事务
        还算了 `revision` 与 `changed`，**那两个不出网**（它们喂的是事件总线）。
        """
        payload, failure = await _parse_body(request)
        if failure is not None:
            return failure
        unknown = check_dto_gate(DTO_ROUTE_PLUGIN_DATA, payload)
        if unknown is not None:
            return _invalid_request(unknown)
        if not isinstance(payload, Mapping):
            return _invalid_request(PLUGIN_NODE_ID_MESSAGE)
        node_id = payload.get("nodeId")
        if not isinstance(node_id, str) or node_id == "":
            return _invalid_request(PLUGIN_NODE_ID_MESSAGE)
        key = payload.get("key")
        if not isinstance(key, str) or key == "":
            return _invalid_request(PLUGIN_KEY_MESSAGE)
        # `value` 是 `@IsOptional()`，**一个类型校验都没有**
        # ——`null` / 字符串 / 数组 / 对象全合法。原样往下传。
        value = payload.get("value")
        delete_key = payload.get("deleteKey")
        if delete_key is not None and not isinstance(delete_key, bool):
            return _invalid_request(PLUGIN_DELETE_KEY_MESSAGE)
        try:
            result = await _write_plugin_data(
                service, plugin_storage, node_id, key, value, bool(delete_key)
            )
        except PluginDataError as error:
            return _plugin_error(error)
        return result

    # ── POST api/canvas/plugin-data/read（201）────────────────────

    @router.post(
        f"{API_PREFIX}/plugin-data/read", status_code=status.HTTP_201_CREATED
    )
    async def read_plugin_data(request: Request) -> Any:
        """读一个键（或列出全部键）。

        出网体 `{nodeId, keys, value?}`：`value` **只在 `key` 给了的时候才可能出现**，
        而且行不在时那一键**整个消失**（`undefined` 被 `JSON.stringify` 丢掉）
        ——所以"这个键没有值"与"没问这个键"在线上长得一样。
        """
        payload, failure = await _parse_body(request)
        if failure is not None:
            return failure
        unknown = check_dto_gate(DTO_ROUTE_PLUGIN_DATA_READ, payload)
        if unknown is not None:
            return _invalid_request(unknown)
        if not isinstance(payload, Mapping):
            return _invalid_request(PLUGIN_NODE_ID_MESSAGE)
        node_id = payload.get("nodeId")
        if not isinstance(node_id, str) or node_id == "":
            return _invalid_request(PLUGIN_NODE_ID_MESSAGE)
        key = payload.get("key")
        if key is not None and not isinstance(key, str):
            return _invalid_request(PLUGIN_KEY_MESSAGE)
        try:
            return await _read_plugin_data(service, plugin_storage, node_id, key)
        except PluginDataError as error:
            return _plugin_error(error)

    # ── POST api/canvas/placeholder-group（201）───────────────────

    @router.post(
        f"{API_PREFIX}/placeholder-group", status_code=status.HTTP_201_CREATED
    )
    async def add_placeholder_group(request: Request) -> Any:
        """一次建 N 张占位卡并把它们收进一个组。

        出网体 `{placeholderIds, groupId}`。

        `layout` 的默认值是 **`'grid'`**（`body.layout ?? "grid"`，
        `??` 只挡 `null`/`undefined`，所以显式传 `null` 也走默认）。
        """
        payload, failure = await _parse_body(request)
        if failure is not None:
            return failure
        # 这一条闸**递归**：`cells` 上挂着 `@ValidateNested({each:true})`，
        # 所以 `cells[i]` 里的未知键也报，且消息带父路径前缀
        # （`cells.0.property z should not exist`）。
        unknown = check_dto_gate(DTO_ROUTE_PLACEHOLDER_GROUP, payload)
        if unknown is not None:
            return _invalid_request(unknown)
        if not isinstance(payload, Mapping):
            return _invalid_request(PLACEHOLDER_GROUP_SOURCE_MESSAGE)
        source_node_id = payload.get("sourceNodeId")
        if not isinstance(source_node_id, str) or source_node_id == "":
            return _invalid_request(PLACEHOLDER_GROUP_SOURCE_MESSAGE)
        cells = payload.get("cells")
        if not isinstance(cells, list) or len(cells) < PLACEHOLDER_GROUP_CELL_MIN:
            return _invalid_request(PLACEHOLDER_GROUP_CELLS_MESSAGE)
        for cell in cells:
            if not _is_valid_placeholder_cell(cell):
                return _invalid_request(PLACEHOLDER_CELL_MESSAGE)
        label: Any = None
        if "label" in payload:
            raw_label = payload["label"]
            if raw_label is not None and not isinstance(raw_label, str):
                return _invalid_request(PLACEHOLDER_GROUP_LABEL_MESSAGE)
            # `@Transform(normalizeGroupLabel)` 是**转换不是校验**：
            # 先归一化（空/全空白 → 没有、超长按**码元**截到 40），
            # 归一化之后是"没有"就落回 None。
            label = normalize_group_label(raw_label)
        layout: Any = None
        if "layout" in payload and payload["layout"] is not None:
            if payload["layout"] not in GROUP_LAYOUT_KINDS:
                return _invalid_request(PLACEHOLDER_GROUP_LAYOUT_MESSAGE)
            layout = payload["layout"]

        canvas = await service.get_canvas()
        try:
            built = await build_placeholders_for_batch(
                canvas,
                source_node_id=source_node_id,
                cells=cells,
                asset_dimensions=_asset_dimensions_lookup(service),
            )
            return await group_built_nodes_and_broadcast(
                service,
                built["canvas"],
                built["placeholderIds"],
                added_nodes=built["addedNodes"],
                label=label,
                layout=layout if layout is not None else DEFAULT_PLACEHOLDER_GROUP_LAYOUT,
            )
        except PlaceholderSourceNotFoundError as error:
            return JSONResponse(status_code=400, content=error.body())
        except GroupNodesRefusedError as error:
            # 分组被拒（缺坐标）→ 结构化 400。文案与服务层那份**同源**
            # （借 `app.py` 的实现，不重抄一遍 20 行的出网文案）。
            return JSONResponse(status_code=400, content=_borrow_group_refused_body()(error))

    # ── POST api/canvas/group-recent-outputs（201）────────────────

    @router.post(
        f"{API_PREFIX}/group-recent-outputs", status_code=status.HTTP_201_CREATED
    )
    async def group_recent_outputs_route(request: Request) -> Any:
        """把**这一轮**刚产出的外散节点收进一个组。

        会话 id 从**请求头** `x-session-id` 上取，不在 body 里。

        三条"没建成"的出口都是 201 + `{groupId: null, groupedCount: 0, reason}`，
        **不是错误**——见 `recent_outputs` 模块头那张表。
        """
        payload, failure = await _parse_body(request)
        if failure is not None:
            return failure
        unknown = check_dto_gate(DTO_ROUTE_GROUP_RECENT_OUTPUTS, payload)
        if unknown is not None:
            return _invalid_request(unknown)
        label: Any = None
        if isinstance(payload, Mapping) and "label" in payload:
            raw_label = payload["label"]
            if raw_label is not None and not isinstance(raw_label, str):
                return _invalid_request(GROUP_RECENT_OUTPUTS_LABEL_MESSAGE)
            label = normalize_group_label(raw_label)
        try:
            return await group_recent_outputs(
                service,
                service.vault.list(),
                request.headers.get(SESSION_ID_HEADER),
                label,
            )
        except GroupNodesRefusedError as error:
            return JSONResponse(status_code=400, content=_borrow_group_refused_body()(error))

    # ── POST api/canvas/recovery-result（201）─────────────────────

    @router.post(
        f"{API_PREFIX}/recovery-result", status_code=status.HTTP_201_CREATED
    )
    async def report_canvas_recovery(request: Request) -> Any:
        """渲染端上报一次"上次的候选画布恢复得怎么样"。

        **出网体只有一个键**：`{ok: true}`。

        三条判据：

        1. **没有 DTO 校验**：参数类型 `CanvasRecoveryReport` 在运行时是一个
           普通对象（`typeof … === "undefined" ? Object : …`），全局管道对
           `Object` 型参数**不做任何校验**。所以这里**没有**未知字段闸，
           也**没有**类型闸——唯一的一道是 `result` 那两个值。
        2. **`result` 不是那两个值 → 400**（含缺席 / `null` / 大小写不符）。
        3. **`durationMs` 那三个数是"容错读"**：`Number(x) || 0` → `Math.round`
           （半值向上）→ `Math.max(0, …)`。非数字一律变 0。
        """
        payload, failure = await _parse_body(request)
        if failure is not None:
            return failure
        result = payload.get("result") if isinstance(payload, Mapping) else None
        if result not in CANVAS_RECOVERY_RESULTS:
            # 底层抛 `BadRequestError("画布恢复结果无效")`
            # ——异常体里**没有** `code` 键；本边界的约定是补一个（与 `app.py` 一致）。
            return JSONResponse(
                status_code=400,
                content={
                    "code": INVALID_REQUEST_CODE,
                    "message": INVALID_CANVAS_RECOVERY_RESULT_MESSAGE,
                },
            )
        emit_gateway_telemetry(
            {
                "event": CANVAS_RECOVERY_EVENT,
                "severity": (
                    CANVAS_RECOVERY_SEVERITY_OK
                    if result == "restored"
                    else CANVAS_RECOVERY_SEVERITY_FAILED
                ),
                "durationMs": non_negative_rounded_count(payload.get("durationMs")),
                "attrs": {
                    "result": result,
                    "preservedCandidateNodes": non_negative_rounded_count(
                        payload.get("preservedCandidateNodeCount")
                    ),
                    "preservedCandidateEdges": non_negative_rounded_count(
                        payload.get("preservedCandidateEdgeCount")
                    ),
                },
            }
        )
        return {"ok": True}

    return router


# ── 形状判据 ────────────────────────────────────────────────────────


def _is_valid_placeholder_cell(cell: Any) -> bool:
    """一条 `PlaceholderCellDto`。

    | 字段 | 判据 |
    |---|---|
    | `prompt` | **必填**：`@IsString() @IsNotEmpty()`（判长度，`"   "` 放行） |
    | `model` | 同上 |
    | `mediaType` | 可选 `@IsString()`——**没有** `@IsNotEmpty`，空串合法 |
    | `aspectRatio` | 同上 |

    未知字段（比如多一个 `foo`）→ 拒：`cells` 上有 `@ValidateNested({each:true})`，
    嵌套对象也过 `forbidNonWhitelisted`。

    ⚠️ **那一条现在不在这里判**：整条路由先过 `check_dto_gate`
    （`DTO_ROUTE_PLACEHOLDER_GROUP` 的 schema 里 `cells` 挂着孩子），
    未知键在那一步就 400 了，消息还带父路径前缀
    （`cells.0.property foo should not exist`）。
    本函数只管**约束**（`@IsString` / `@IsNotEmpty` 那一族）——
    次序是：先 `whitelist`、再逐个字段 `performValidations`。
    """
    if not isinstance(cell, Mapping):
        return False
    for field in ("prompt", "model"):
        value = cell.get(field)
        if not isinstance(value, str) or value == "":
            return False
    for field in ("mediaType", "aspectRatio"):
        if field in cell and cell[field] is not None and not isinstance(cell[field], str):
            return False
    return True


# ── 两条 plugin-data 的处理体（路由是薄包装，判据在上面那个模块）──


def _plugin_error(error: PluginDataError) -> JSONResponse:
    """插件数据面的失败应答：`{code, message}`，消息文本属于出网契约。

    底层抛的是上游的 `NotFoundError` / `BadRequestError`，异常体里
    **没有 `code` 键**；本边界的约定是"错误体必带码"（与 `app.py` 的
    `ASSET_NOT_TRACKED` 那一族一致）。
    """
    return JSONResponse(
        status_code=error.status_code,
        content={"code": error.code, "message": error.message},
    )


async def _plugin_target(
    service: Canvas, node_id: str, *, for_read: bool
) -> tuple[str, Mapping[str, Any]]:
    """两条 plugin-data 共用的前半段：查节点 → 解插件身份 → 搬遗留桶。

    写与读的**前四句相同**，只差那两句拒绝文案的尾巴（写多一句"只能写到插件市场
    放的节点上"）与最后调谁。各写一份迟早漂成两种形态。

    ⚠️ **`data.pluginId` 的判据走 `protocol.resolve_file_node_data_identity`**
    ——插件身份解析已经收在那一个函数里：
    "非文件节点 → `{}`；`pluginId` 必须是非空、且 **trim 之后**非空的字符串"。
    这里不再判一遍。

    搬遗留桶那一步只在节点 `data` 上**真有** `pluginStorage` 这个键时才做
    （`Object.hasOwn`）——而"有键、值是垃圾"那一格**照样进**
    `importLegacy`（垃圾值当空桶），于是记录一个**空作用域**。
    这个区别是承重的：作用域行本身就是"搬过了"的迁移标记，
    少了它，渲染端手里那份旧快照下次还能把已删的键复活。
    """
    from canvas.protocol import resolve_file_node_data_identity

    canvas = await service.get_canvas()
    target = next(
        (node for node in canvas["nodes"] if node.get("id") == node_id), None
    )
    if target is None:
        raise plugin_node_not_found_error(node_id)
    plugin_id = resolve_file_node_data_identity(target).get("pluginId")
    if plugin_id is None:
        raise plugin_not_a_plugin_node_error(node_id, for_read=for_read)
    return plugin_id, target


def _import_legacy_bucket(
    storage: PluginStorage, node_id: str, plugin_id: str, target: Mapping[str, Any]
) -> None:
    """首次访问前把节点 `data` 上的遗留插件桶搬进独立存储。

    三格分开：`data` 不在 → 什么都不做；**有那个键**（哪怕值是 `null`）→ 进
    `importLegacy`（垃圾值当空桶）；桶本身必须是**对象且不是数组**。
    """
    data = target.get("data")
    if not isinstance(data, Mapping) or PLUGIN_STORAGE_KEY not in data:
        return
    raw_bucket = data.get(PLUGIN_STORAGE_KEY)
    bucket = raw_bucket if isinstance(raw_bucket, Mapping) else {}
    storage.import_legacy(
        [{"nodeId": node_id, "pluginId": plugin_id, "data": bucket}]
    )


async def _write_plugin_data(
    service: Canvas,
    storage: PluginStorage,
    node_id: str,
    key: str,
    value: Any,
    delete_key: bool,
) -> dict[str, Any]:
    """写一个插件 KV 键，回四个键的出网体。

    出网体**四个键、这个次序**：
    `{nodeId, key, keys, totalBytes}`。`write()` 内部还算过 `revision` 与 `changed`
    ——**那两个不出网**，它们喂的是事件总线。
    """
    plugin_id, target = await _plugin_target(service, node_id, for_read=False)
    _import_legacy_bucket(storage, node_id, plugin_id, target)
    result = storage.write(
        node_id=node_id,
        plugin_id=plugin_id,
        key=key,
        value=value,
        delete_key=delete_key,
    )
    return {
        "nodeId": result["nodeId"],
        "key": result["key"],
        "keys": result["keys"],
        "totalBytes": result["totalBytes"],
    }


async def _read_plugin_data(
    service: Canvas,
    storage: PluginStorage,
    node_id: str,
    key: str | None,
) -> dict[str, Any]:
    """读一个插件 KV 键：与写那条同一个前半段。

    `opts.key` 缺席（`undefined`）→ `read` 那一层**不写 `value` 键**。
    """
    plugin_id, target = await _plugin_target(service, node_id, for_read=True)
    _import_legacy_bucket(storage, node_id, plugin_id, target)
    return storage.read(node_id, plugin_id, key)


def _asset_dimensions_lookup(service: Canvas) -> Any:
    """按资产 id 查宽高：只认 metadata 里的数字，取不到就回 `None`。

    四条判据：

    - `asset?.metadata`：资产行不在（或 `metadata` 不是对象）→ `undefined`；
    - **`typeof === "number"`**：字符串 `"1024"` **不算**（`asset.width` 那一列
      是 SQLite 的 REAL，但 `metadata.width` 是一个自由 JSON 键）；
    - `NaN` 是 `"number"`，它**过得去**这一关——但下游 `!width` 会把它挡住；
    - `assets.get` 抛异常时回 `{width: undefined, height: undefined}`。
      本仓库 `Vault.get` 不抛，但手改坏的 `vault.json` 可能让 `_ensure_loaded`
      走到异常分支——那不该把一条建占位卡的请求打成 500。
    """

    def lookup(asset_id: str) -> tuple[Any, Any]:
        try:
            row = service.vault.get(asset_id)
        except Exception:  # noqa: BLE001 — 尺寸读不到时按无尺寸处理
            logger.warning("asset dimensions lookup failed for %s", asset_id, exc_info=True)
            return None, None
        metadata = row.get("metadata") if isinstance(row, Mapping) else None
        if not isinstance(metadata, Mapping):
            return None, None
        width = metadata.get("width")
        height = metadata.get("height")
        return (
            width if _is_js_number(width) else None,
            height if _is_js_number(height) else None,
        )

    return lookup


def _is_js_number(value: Any) -> bool:
    """`typeof value === "number"`：`NaN` 与 `Infinity` **都算**。

    Python 的 `isinstance(value, int)` 会把 `True` 也算进去（`bool` ⊂ `int`），
    而 JS 的 `typeof true` 是 `"boolean"`——那一格必须排掉。
    """
    if isinstance(value, bool):
        return False
    return isinstance(value, (int, float))
