"""`POST api/canvas/nodes-group` —— 原子地"造 N 个媒体节点 + 框成一个组"。

**注册由调度员统一做**（本文件不碰 `server/app.py`）：

```python
from server.routers.nodes_group import router as nodes_group_router
...
app.include_router(nodes_group_router)
```

服务实例从 `request.app.state.canvas_service` 取——那是 `create_app` 已经挂上的
（`src/server/app.py` 的 `create_app`），所以本路由不需要构造参数。

## 为什么不 `from server.app import ...`

本模块要复用 `app.py` 里那几件**边界约定**（读 body、413、错误映射、形状错误的码），
但**不能**用 `from server.app import X`：调度员会在 `app.py` 顶部 `import` 本模块，
那条 from-import 会在 `server.app` 还没执行到那些函数定义时就求值，直接
`ImportError: cannot import name ... from partially initialized module`。
改成 `from server import app`（**绑模块、不绑属性**）就没有这个时序问题：
属性查找推迟到请求到达时，那时模块早就初始化完了。

## 五格要说清

| 格 | 判据 | 结果 |
|---|---|---|
| **多一个未知字段** | 判据本体在 `server/dto_whitelist.py` 的 `WHITELIST_CHILDREN` | **400** `{code: "INVALID_REQUEST", message}`（**排在下面那行之前**） |
| 形状不对（四条字段约束） | 按字段形状校验 | **400** `{code: "INVALID_REQUEST", message}` |
| 一个资产都解析不出 | 早退路径 | **201** `{nodeIds: [], groupId: null}` |
| 建成 | 正常路径 | **201** `{nodeIds, groupId}` |
| 落盘被第二道闸拒 | 由 `map_error_to_http` 映射 | **409**（与 `POST api/canvas` 同码同形） |

成功是 **201**：本路由按 POST 创建语义取 201；同族路由各自显式声明状态码，不互相套用。
"""

import json
import logging
from typing import Any

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse

from canvas.group_ops import GROUP_LAYOUT_KINDS, normalize_group_label
from canvas.nodes_group import add_nodes_and_group, DEFAULT_GROUP_LAYOUT
from server import app as server_app
# 同一条闸（`forbidNonWhitelisted`）的**唯一入口**：白名单的单一出处是
# `dto_whitelist.WHITELIST_CHILDREN`，本文件不持有第二份。
from server.dto_whitelist import DTO_ROUTE_NODES_GROUP, check_dto_gate

logger = logging.getLogger(__name__)

# `assetIds` 的最小长度是 1——**不是 2**：收一个资产是合法的
# （一个节点建不起组，但那张卡要落到画布上）。
MIN_ASSET_IDS_COUNT = 1

# 形状闸的消息。本边界的约定是单条字符串 + `code` 键（`app.py` 的模块 docstring
# 说明这条约定）。`label` / `layout` 两句**复用 `app.py` 的常量**——与 `group` 路由
# 同一套字段约束，两份文案漂开就是两个契约。
SOURCE_NODE_ID_REQUIRED_MESSAGE = "sourceNodeId must be a non-empty string"
ASSET_IDS_REQUIRED_MESSAGE = "assetIds must be an array of at least one string"

router = APIRouter()


def _extract_add_nodes_group_request(payload: Any) -> tuple[dict[str, Any] | None, str]:
    """四条字段约束。

    | 字段 | 判据 | 挡什么 |
    |---|---|---|
    | `sourceNodeId` | 必填非空字符串 | 缺 / `""` / 非字符串 |
    | `assetIds` | 非空字符串数组，至少一项 | 缺 / 空表 / 非数组 / 含非字符串项 |
    | `label` | 可选；先归一化、再判字符串 | 非字符串 |
    | `layout` | 可选；只认 `grid` / `vertical` | 表外的值 |

    ⚠️ **`label` / `layout` 是可选字段**：`null` 与缺键一样算「没给」（直接跳过
    校验），到控制器那层由 `??` 兜；而必填非空的 `sourceNodeId` 对空串与 `null`
    都拒。

    ⚠️ **`label` 先归一化、再做类型校验**：非字符串原样穿过转换、随后被「必须是
    字符串」拒；这个次序是契约，反过来会把归一化三格（trim / 空串变「没有」 /
    超长截断）整片丢掉。上限按 **UTF-16 码元**数——`group_ops.normalize_group_label`
    走的正是这条路。

    ⚠️ **`layout` 只认 `grid` / `vertical`**；内层重排还认 `"horizontal"`——内层
    合法、外层不合法，别顺手统一。

    ⚠️ **未知字段 → 400 `{code: "INVALID_REQUEST", message}`，且排在形状错误之前**：
    闸在 `_extract_add_nodes_group_request` **之前**（次序是契约），白名单只在
    `dto_whitelist.WHITELIST_CHILDREN[DTO_ROUTE_NODES_GROUP]` 一份。
    """
    if not isinstance(payload, dict):
        return None, SOURCE_NODE_ID_REQUIRED_MESSAGE

    source_node_id = payload.get("sourceNodeId")
    if not isinstance(source_node_id, str) or source_node_id == "":
        return None, SOURCE_NODE_ID_REQUIRED_MESSAGE

    asset_ids = payload.get("assetIds")
    if not isinstance(asset_ids, list) or len(asset_ids) < MIN_ASSET_IDS_COUNT:
        return None, ASSET_IDS_REQUIRED_MESSAGE
    if not all(isinstance(asset_id, str) for asset_id in asset_ids):
        return None, ASSET_IDS_REQUIRED_MESSAGE

    fields: dict[str, Any] = {
        "sourceNodeId": source_node_id,
        "assetIds": asset_ids,
        "label": None,
        "layout": None,
    }
    label = payload.get("label")
    # `null` 与缺键一样当"没给"。
    if label is not None:
        if not isinstance(label, str):
            return None, server_app.GROUP_LABEL_MUST_BE_STRING_MESSAGE
        # 转换的产物：`None` 表示"归一化之后就是没有"（空串或全空白）。
        fields["label"] = normalize_group_label(label)
    layout = payload.get("layout")
    if layout is not None:
        if layout not in GROUP_LAYOUT_KINDS:
            return None, server_app.GROUP_LAYOUT_INVALID_MESSAGE
        fields["layout"] = layout
    return fields, ""


@router.post("/api/canvas/nodes-group", status_code=status.HTTP_201_CREATED)
async def add_nodes_group_route(request: Request) -> Any:
    """控制器是纯转发。

    **形状判定在本文件**：`json.loads` 的产物直接进 `_extract_add_nodes_group_request`，
    不做 pydantic 校验——与其余路由同一处置（见 `models.py` 的模块 docstring）。
    本层只负责两道闸看不见的两件事：解析层（`json.loads` 自己会抛）与体积（16MB）。

    出网体**只有两个键**：`{nodeIds, groupId}`。
    """
    raw = await server_app._read_body_within_limit(request)
    if raw is None:
        return server_app._payload_too_large()
    try:
        payload = json.loads(raw) if raw else {}
    except (ValueError, RecursionError):
        return JSONResponse(status_code=400, content={"code": "INVALID_JSON"})

    # **次序是契约**：先查未知字段、再按字段校验；`{"nodeIds":[],"foo":1}` 的
    # 第一条消息是 `property foo should not exist`、形状错误排在它后面。
    # 所以这道闸必须在 `_extract_add_nodes_group_request` **之前**。
    #
    # 白名单在 `dto_whitelist.WHITELIST_CHILDREN[DTO_ROUTE_NODES_GROUP]`——
    # 它按四字段约束逐项记录：sourceNodeId / assetIds / label / layout。
    unknown = check_dto_gate(DTO_ROUTE_NODES_GROUP, payload)
    if unknown is not None:
        return JSONResponse(
            status_code=400,
            content={"code": server_app.INVALID_REQUEST_CODE, "message": unknown},
        )

    body, message = _extract_add_nodes_group_request(payload)
    if body is None:
        return JSONResponse(
            status_code=400,
            content={"code": server_app.INVALID_REQUEST_CODE, "message": message},
        )

    try:
        return await add_nodes_and_group(
            request.app.state.canvas_service,
            source_node_id=body["sourceNodeId"],
            asset_ids=body["assetIds"],
            label=body["label"],
            # `body.layout ?? "grid"`：`??` 只挡 `null`/`undefined`，
            # 空串不是空值——但空串在形状闸那层就 400 了，走不到这里。
            layout=body["layout"] if body["layout"] is not None else DEFAULT_GROUP_LAYOUT,
        )
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        http_status, code = server_app.map_error_to_http(error)
        if http_status == 500:
            logger.error("canvas nodes-group failed", exc_info=True)
        return JSONResponse(
            status_code=http_status, content={"code": code, "message": str(error)}
        )


__all__ = ["router"]
