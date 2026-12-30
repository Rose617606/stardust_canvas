"""HTTP 接口。

当前九条。写五条：其中 `POST /api/canvas` 负责渲染端全量保存，
`POST /api/canvas/nodes/delete` 负责删除节点，`POST /api/canvas/split-sub-images` 负责切子图，
`POST /api/canvas/media-node` 负责媒体节点，`POST /api/canvas/file-node` 负责文件节点；另有读四条（画布本体、列表、搜索、批量详情）。
其余条目留待后续工作。
错误码字符串保持现有行为，不改。

⚠️ 除 `split-sub-images` 返回 200 之外，**本文件的 POST 一律 201**——现有行为下这些装饰器
都没有 `@HttpCode`，因此落到 HTTP 方法的默认值 `CREATED`。
状态码属于**契约**，别按"这条是读语义/这条是写语义"去推断。

**形状判定只此一处**：`json.loads` 的产物直接交给第一道闸（`validate.py`），这里不做
pydantic 校验——详见 `models.py` 的模块 docstring，以及与 `validate.py` 中那条"调用方
什么都不兜，所以形状判定必须落在本文件"的契约。边界自己只处理两道闸**看不到**的两件事：

1. **解析层**：`json.loads` 本身会抛（非法 JSON、超长整数字面量、深嵌套）——内容从未
   到达闸门，闸帮不上忙。
2. **体积**：16MB 上限——一旦超出，一个字节
   都不应读入。（以上是 `/api/canvas` 口径；整个 app 的按路径限额结构见
   `_body_parser_mounts`。）

错误码需要分清两层：HTTP 层与业务码不同，别混。本文件里的错误码字符串全是**合约**——
`map_error_to_http` 那四条保持现有行为；`413`、`400`、`404`、`500` 属于本边界的约定
（现有行为下那几格抛的是框架异常，异常体里**没有 `code` 键**），测试原样钉住。
"""

# `CanvasGroupExecutor` 只在 `if TYPE_CHECKING` 分支里导入（见下，避免为出参标注拉进执行器模块）。
# 3.12 会在 `def _build_group_executor(...) -> CanvasGroupExecutor` 定义时立即求值注解 ⇒
# `NameError`（3.14 PEP 649 延迟求值掩盖）。延迟注解后，FastAPI 注册路由时对**路由签名**
# 做 `get_type_hints` 也不受影响：本文件 23 条路由只用 `Request`/`Response`/`str`/`Any`，
# 全是运行期可解析的名字；`CanvasGroupExecutor` 只出现在普通辅助函数上，不参与路由注册。
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from fastapi import FastAPI, Request, Response, status
from fastapi.responses import JSONResponse

from canvas.constants import (
    CANVAS_NODE_TYPES,
    MAX_REQUEST_BODY_BYTES,
    SEARCH_FIELD_VALUES,
)
from canvas.errors import (
    AssetNotFoundError,
    AssetNotPlaceableError,
    AssetNotTrackedError,
    CanvasDestructiveSaveRejectedError,
    CanvasInvalidSaveRejectedError,
    CanvasStaleVersionRejectedError,
    CanvasWriterFenceRequiredError,
    ProjectAssetAnchorUnavailableError,
    WorkspaceIdentityMismatchError,
)
from canvas.graph_ops import GroupIncompletePositionsError
from canvas.group_ops import (
    GROUP_LAYOUT_KINDS,
    GroupNodesRefusedError,
    normalize_group_label,
)
# `Number(value)` 的**规则**（形状表、空白口径、非十进制前缀、溢出）都在这里
# ——原来它住在 `canvas.group_ops._JS_NUMBER_RE` + 本文件那一整套私有助手里，
# 三处端口各一份（欠账清理② 收成一份）。下面几个名字是**薄壳**，
# 留住是为了本文件那些调用点与用例一个字都不用改。
from canvas.internal_storage import (
    PRIMARY_CANVAS_BASE_VERSION_HEADER,
    PRIMARY_CANVAS_VERSION_HEADER,
    PRIMARY_WORKSPACE_GENERATION_HEADER,
    PRIMARY_WORKSPACE_IDENTITY_HEADER,
    PRIMARY_WORKSPACE_INSTANCE_HEADER,
    PRIMARY_WRITER_REVISION_HEADER,
    read_header,
)
from canvas.number_parse import (
    parse_number,
    trim_number_text,
    non_decimal_literal_value,
)
from canvas.models import WriteSource
# Why 借 `value_semantics` 的那一个判据：`if (body.nodeId)` 是 **真值判断**（空串走建那一支，
# ），而 Python 的 `if` 对空串同样为假——这一格恰好同结果，但判据的名字
# 必须指向真值判断，免得哪天有人"顺手"把它换成 `is not None`。
from canvas.value_semantics import is_truthy, trim_text
from canvas.read_surface import (
    count_canvas_nodes_for_assets,
    get_node_details,
    list_node_summaries,
    search_nodes,
)
from canvas.service import Canvas, ReplaceCanvasResult, canvas_version
from canvas.table_node import (
    FILTER_MATCH_MODES,
    FILTER_OPS,
    TABLE_FIELD_TYPES,
    TABLE_ROW_HEIGHTS,
    NotATableNodeError,
    TableColumnsRequiredError,
    TableNodeMissingPathError,
    TableNodeNotFoundError,
)
from canvas.tag_registry import (
    CANVAS_TAG_COLOR_MUST_BE_STRING_MESSAGE,
    CANVAS_TAG_NAME_MUST_BE_STRING_MESSAGE,
    CANVAS_TAG_ONLY_KEYWORD_MESSAGE,
    ONLY_CREATABLE_TAG_KIND,
    CanvasTagDuplicateNameError,
    CanvasTagNotFoundError,
    CanvasTagRegistryCorruptedError,
    CanvasTagRegistryNotInitializedError,
    CanvasTagRequestRejectedError,
    CanvasTagRevisionConflictError,
)
from canvas.tag_service import CanvasTags
from canvas.text_node import (
    APPEND_SEPARATORS,
    DEFAULT_APPEND_SEPARATOR,
    DEFAULT_WRITE_MODE,
    MODE_REQUIRES_NODE_ID_MESSAGE,
    REVIEW_MODES,
    TEXT_WRITE_MODES,
    NotATextNodeEditError,
    NotATextNodeError,
    TextAssetNotFoundError,
    TextContentConflictError,
    TextNodeAssetMissingError,
    TextNodeAssetReferenceMissingError,
    TextNodeNotCreatedError,
    TextNodeNotFoundError,
    utf16_length,
)
# DTO 未知字段那道闸（现有行为全局 `ValidationPipe` 的 `forbidNonWhitelisted` 那一半）。
# 已挂**十六条**：六条（`group`/`ungroup`/标签四条）+ 十条（十条的 DTO 白名单与
# 嵌套孩子白名单逐条 sed 过，见相关记录）。
# Why `POST /api/canvas` 刻意**不在**这十六条里：那一条的 `@Body()` 参数类型是 `Object`，
# 现有行为的管道在它上面从来没跑过——逐条核过的证据在
# 相关记录里。
#
# 调用点的形态十六条一律相同，**放在既有 `_extract_*` 之前**（现有行为先 `whitelist`
# 后原样段校验，；原写的 Promise 分支号经小修批核正）。
# **嵌套**（`position` / `edits[]` / `filter.conditions[]`）由 `check_dto_gate` 按 `WHITELIST_CHILDREN` 递归。
from server.dto_whitelist import (
    DTO_ROUTE_ADD_NODE,
    DTO_ROUTE_FILE_NODE,
    DTO_ROUTE_FOCUS,
    DTO_ROUTE_GROUP,
    DTO_ROUTE_MEDIA_NODE,
    DTO_ROUTE_NODES_DELETE,
    DTO_ROUTE_NODES_DETAIL,
    DTO_ROUTE_TABLE_NODE,
    DTO_ROUTE_TAGS_CREATE,
    DTO_ROUTE_TAGS_DELETE,
    DTO_ROUTE_TAGS_ORDER,
    DTO_ROUTE_TAGS_UPDATE,
    DTO_ROUTE_TEXT_NODE,
    DTO_ROUTE_TEXT_NODE_APPLY_EDITS,
    DTO_ROUTE_TEXT_NODE_REVERT_EDITS,
    DTO_ROUTE_UNGROUP,
    check_dto_gate,
)
# 错误体构造。Why 独立成模块：现有行为**同一个码在不同处境下是不同的话**
# （`saveCanvas` 与 `persistLocked` 的 409 各是一句， / ）。
# 收在一处，才不会又把三句塌成一句。
from server.http_errors import error_response
# 请求追踪号：每请求一个号 → 日志行 `[req:<号>]` ＋ 响应头回写。
from server.request_trace import install_request_trace

# 关停请求（恢复编排的 settle 闸）：进程级一个小件，顶层 import 没有环。
from engines.generation_shutdown import request_shutdown, reset_shutdown_request

if TYPE_CHECKING:  # 只用作出参标注：运行时不必为了一个名字把执行器模块拉进来
    from canvas.group_execution import CanvasGroupExecutor

logger = logging.getLogger(__name__)

# 写入序列号头。**线上名字**保持现有行为，不改。
WRITER_REVISION_HEADER = "x-stardust-canvas-writer-revision"

# 版本凭证的两根头（**本仓延伸**）：响应换发 `...-version`、
# 请求带回 `...-base-version`。命名照 `x-stardust-canvas-*` 的 house 风格（与上面那根
# 序号头同族）。值＝盘上内容的稳定哈希（`canvas.service.canvas_version`）。
CANVAS_VERSION_HEADER = "x-stardust-canvas-version"
CANVAS_BASE_VERSION_HEADER = "x-stardust-canvas-base-version"

# 工作区身份三把锁的线上名字。
WORKSPACE_CLAIM_ENV = "STARDUST_WORKSPACE_CLAIM"
WORKSPACE_IDENTITY_HEADER = "x-stardust-workspace"
WORKSPACE_IDENTITY_QUERY = "stardust_workspace"
WORKSPACE_INSTANCE_HEADER = "x-stardust-workspace-instance"
WORKSPACE_INSTANCE_QUERY = "stardust_workspace_instance"
WORKSPACE_GENERATION_HEADER = "x-stardust-workspace-generation"
WORKSPACE_GENERATION_QUERY = "stardust_workspace_generation"
WORKSPACE_INSTANCE_ENV = "STARDUST_WORKSPACE_INSTANCE_ID"
WORKSPACE_GENERATION_ENV = "STARDUST_WORKSPACE_GENERATION"

WORKSPACE_IDENTITY_MISMATCH_CODE = "WORKSPACE_IDENTITY_MISMATCH"
WORKSPACE_IDENTITY_REQUIRED_CODE = "WORKSPACE_IDENTITY_REQUIRED"

# 「身份寿命半配」时启动期抛出的文案。**原样保持现有行为**——运维/部署脚本
# 可能按这句话检索，意译一句"意思差不多"的就断了那条链。
WORKSPACE_IDENTITY_PARTIAL_MESSAGE = (
    "Workspace gateway identity lifetime is partially configured;"
    " refusing to start fail-open."
)

# ⚠️ `STARDUST_WORKSPACE_*` 是三把锁：
#   1. `STARDUST_WORKSPACE_CLAIM` —— 请求期身份守卫总开关；没配时中间件只剥
#      `stardust_workspace*` 后放行，配了才按 claim/instance/generation 与浏览器 hostname 判身份。
#   2. `STARDUST_WORKSPACE_INSTANCE_ID` + 3. `STARDUST_WORKSPACE_GENERATION` —— 成对构成
#      身份寿命，写者栅栏与请求期守卫共用。
#
# 启动闸只看后两把：半配时即使 CLAIM 没配也拒绝启动。

# 本路由服务的是渲染端。内部写者（agent / MCP）走别的入口，护栏里两者行为不同
# ——`internal` 与 `mcp` 在护栏里完全相同，只有 renderer 与它们不同。
RENDERER_SOURCE: WriteSource = "renderer"

# 拆子图的入参校验失败消息。**保持现有行为**——客户端可能按这句话做分支。
SPLIT_SUB_IMAGES_REQUIRED_MESSAGE = "必须提供 nodeId 与非空的 imageIds[]"

# 请求形状错误的业务码。
#
# Why 这是一个**本边界的约定**（与 413 那条 `PAYLOAD_TOO_LARGE` 同类），不是保持来的合约：
# 现有行为这一格抛的是 `BadRequestError`，它的 body 由框架的异常过滤器
# 塑形成 `{statusCode, message, error}`——**里面根本没有 `code` 这个键**。本文件的
# 约定是"错误体必带码"，所以这里补一个，且**不借用** `CANVAS_INVALID_SAVE_REJECTED`：
# 那个码是**第一道闸**（保存路径）的合约，渲染端拿它触发"保存被拒 → 走恢复流程"
# （`parseCanvasSaveRejection`）；一次请求形状错误借用它，会把客户端引到完全错误的
# 恢复路径上去。
INVALID_REQUEST_CODE = "INVALID_REQUEST"

# `nodeIds` 形状错误的对外消息。两条路由（`nodes/detail`、`nodes/delete`）共用一份，
# 免得两边漂。现有行为里这条是 DTO 校验器 按 DTO 约束生成的一组消息
# （`@IsArray()` / `@ArrayMinSize(1)` / `@IsString({each:true})`，
#、），消息体是**数组**；本边界的约定是单条字符串。
NODE_IDS_REQUIRED_MESSAGE = "nodeIds must be an array of strings"

# `nodeIds` 的**最小长度**。现有行为两个 DTO 上都写着 `@ArrayMinSize(1)`
# ——所以 `nodeIds: []` 在管道里就被挡下，路由从来见不到它。
MIN_NODE_IDS_COUNT = 1

# 标签名册那三条写路由的入参形状闸（创建、更新、排序三份字段表）。
#
# ⚠️ **三句 400 只在边界层出**："Only keyword tags can be created"、"Canvas tag
# name must be a string"、"Canvas tag color must be a string" 由下面的
# `_extract_*` 返回（`kind` 只认 `keyword`，`name` / `color` 只认字符串）——
# 入参在这一层就被拦下，服务层不再重复判，只保证"入参已过边界闸"。
#
# `revision` 三条都是 `@IsInt() @Min(0)`（**必填**）——不给、给负数、给小数都在
# 这一层回 400，到不了服务的 CAS。`tagIds` 是 `@IsArray() @IsString({each:true})`，
# **没有** `@ArrayMinSize`——所以空表放行，由服务那句"必须是全排列"拒
# （这一格与 `nodeIds` 刻意不同）。
TAG_KIND_MUST_BE_KEYWORD_MESSAGE = CANVAS_TAG_ONLY_KEYWORD_MESSAGE
TAG_REVISION_MUST_BE_NON_NEGATIVE_INTEGER_MESSAGE = (
    "revision must be an integer and at least 0"
)
TAG_IDS_MUST_BE_STRING_ARRAY_MESSAGE = "tagIds must be a list of strings"


def save_response_body(result: ReplaceCanvasResult) -> dict[str, Any]:
    """保存应答体。**现有行为下只有两种形状**：


    `replaceCanvas` 成功时返回 `void 0`，因此成功那一格的响应体**只有 `ok`**
    ——既没有 `superseded:false`，也没有 `revision`。被 fence 去重时 `outcome` 取
    `{superseded:true, revision:N}` 这一形，两个字段会原样摊进响应体。

    ⚠️ `skipped` **不出网**（见更正轮 1 的记录）：它属于持久化层的内部信息
，现有行为从不回给客户端。要读它的调用方，直接看
    `service.ReplaceCanvasResult`。

    ⚠️ 别把这里改成"永远带全字段"：`revision` 只在被去重时才存在，而客户端恰恰靠
    "**有没有**这个键"区分两种结果。
    """
    body: dict[str, Any] = {"ok": result.ok}
    if result.superseded:
        body["superseded"] = True
        body["revision"] = result.revision
    return body


def map_error_to_http(error: BaseException) -> tuple[int, str]:
    """画布错误 → (HTTP 状态码, 业务码)。码字符串保持现有行为——出网的是**常量值**。

    Why 两个串结尾没有 `_CODE`：现有行为把这两个码定为常量，而 `_CODE` 只是**变量名**的
    一部分：
    `var CANVAS_DESTRUCTIVE_SAVE_REJECTED_CODE = "CANVAS_DESTRUCTIVE_SAVE_REJECTED";`
    抛错点使用的是变量本身（破坏性、结构、内部写者三处），因此过线的是
    **不带 `_CODE` 后缀**的串。若把变量名当值抄出去，渲染端按合约码分支的恢复逻辑
    就认不出来。
    """
    if isinstance(error, CanvasInvalidSaveRejectedError):
        return 409, "CANVAS_INVALID_SAVE_REJECTED"
    if isinstance(error, CanvasDestructiveSaveRejectedError):
        return 409, "CANVAS_DESTRUCTIVE_SAVE_REJECTED"
    # 版本凭证不符（**本仓延伸**）：与上面两条同族、同码形状，
    # 但**码必须分开**——客户端/排障要能一眼分出"结构坏 / 删除没举证 / 你过期了"。
    if isinstance(error, CanvasStaleVersionRejectedError):
        return 409, "CANVAS_STALE_VERSION_REJECTED"
    if isinstance(error, WorkspaceIdentityMismatchError):
        return 409, "WORKSPACE_IDENTITY_MISMATCH"  #
    if isinstance(error, CanvasWriterFenceRequiredError):
        return 428, "CANVAS_WRITER_FENCE_REQUIRED"  #
    # `media-node` 两条：该格无 `code` 键；本边界的约定是"错误体必带码"，
    # 所以补两个（与下面 `INVALID_REQUEST` 同类）。
    if isinstance(error, AssetNotTrackedError):
        return 404, "ASSET_NOT_TRACKED"
    # `add-node` 那条的 404：同码不同词——它按 **id** 查，
    # media-node / file-node 按路径查。码分开，客户端才分得清该改哪一个入参。
    if isinstance(error, AssetNotFoundError):
        return 404, "ASSET_NOT_FOUND"
    if isinstance(error, AssetNotPlaceableError):
        return 400, "ASSET_TYPE_NOT_PLACEABLE"
    # 锚点那条**不是**客户端改得了的：缺的是服务端那套物化。
    # 报 500 是实话——把它报成 400/404 会让调用方去改一个没写错的入参。
    if isinstance(error, ProjectAssetAnchorUnavailableError):
        return 500, "PROJECT_ASSET_ANCHOR_UNAVAILABLE"
    # `table-node` 改那一支的四格：该格无 `code` 键；
    # 本边界的约定是"错误体必带码"，所以补四个（与 `ASSET_NOT_TRACKED` 那两条同源）。
    #
    # Why 404 与 400 分得这么细：现有行为的注释写明了理由——**让 MCP 层能分清
    # "工具用错了"与"节点没了"**。前两格（节点不在 / 不是表格）是
    # 客户端改入参的方向不同，第三格（没有 tablePath）是画布那份数据坏了。
    if isinstance(error, TableNodeNotFoundError):
        return 404, "TABLE_NODE_NOT_FOUND"
    if isinstance(error, TableNodeMissingPathError):
        return 404, "TABLE_NODE_MISSING_PATH"
    if isinstance(error, NotATableNodeError):
        return 400, "NODE_IS_NOT_A_TABLE"
    if isinstance(error, TableColumnsRequiredError):
        return 400, "TABLE_COLUMNS_REQUIRED"
    # 文本节点建完之后找不到那个节点——现有行为是 `throw new Error(...)`，
    # 也就是 500。它是"不可能发生"的断言，**不是** 404：报 404 会让调用方去改一个
    # 没写错的入参。
    if isinstance(error, TextNodeNotCreatedError):
        return 500, "TEXT_NODE_NOT_CREATED"
    # `text-node` 改那一支的四格（现有行为，异常体里同样没有 `code` 键）。
    # 前两格分开是现有行为注释点明的理由：**让 MCP 层分清"工具用错了"与"节点没了"**。
    if isinstance(error, TextNodeNotFoundError):
        return 404, "TEXT_NODE_NOT_FOUND"
    # 锚点编辑那两条路（apply / revert）用的措辞更短（、），
    # 但状态码与码相同——见 `NotATextNodeEditError` 的 Why。
    if isinstance(error, (NotATextNodeError, NotATextNodeEditError)):
        return 400, "NODE_IS_NOT_A_TEXT"
    if isinstance(error, TextNodeAssetMissingError):
        return 404, "TEXT_NODE_NO_ASSET_REFERENCE"
    if isinstance(error, TextNodeAssetReferenceMissingError):
        return 404, "TEXT_NODE_MISSING_ASSET_REFERENCE"
    if isinstance(error, TextAssetNotFoundError):
        return 404, "TEXT_ASSET_NOT_FOUND"
    if isinstance(error, TextContentConflictError):
        return 409, "TEXT_CONTENT_CONFLICT"
    # `api/canvas/tags/*` 那四条。现有行为抛的是 `BadRequestError` /
    # `NotFoundError` / `InternalServerErrorException`，异常体里**没有 `code` 键**；
    # 本边界的约定是"错误体必带码"，所以各补一个（与上面几族同源）。
    #
    # ⚠️ **两条 409 不在这里**（`CanvasTagRevisionConflictError` /
    # `CanvasTagDuplicateNameError`）：它们的现有行为异常体是**对象**，带着 `revision` /
    # `tagId`。走这条通用映射会把三个字段塌成
    # 一个 message，客户端就再也读不到"服务端此刻是第几版"——它正是靠这个量重试的。
    # 分岔在 `canvas_tag_error_response`。
    if isinstance(error, CanvasTagRequestRejectedError):
        # `code` **逐条对应现有行为那一句话**（一一对应，不是一组 400 共用一个码）：
        # 客户端按码分支、按 message 提示，两条路都走得通。
        return 400, error.code
    if isinstance(error, CanvasTagNotFoundError):
        return 404, "CANVAS_TAG_NOT_FOUND"
    # 名册那两格**是两句不同的话**：一句说"还没建过"、一句说"建过、但坏了"，
    # 修法完全不同（前者重来一次，后者要去修文件）。共用一个码就把这句话抹了。
    if isinstance(error, CanvasTagRegistryNotInitializedError):
        return 500, "CANVAS_TAG_REGISTRY_NOT_INITIALIZED"
    if isinstance(error, CanvasTagRegistryCorruptedError):
        return 500, "CANVAS_TAG_REGISTRY_CORRUPTED"
    return 500, "INTERNAL_ERROR"


def canvas_tag_error_response(error: BaseException) -> JSONResponse:
    """`api/canvas/tags/*` 四条路由的失败应答。**四条共用这一份**，避免形态漂移。

    两条 409 采用**结构化**分支：一条带 `{code, message, revision}`，另一条带
`{code, message, tagId}`；其余则交给 `map_error_to_http` 的通用映射
    （`{code, message}`）。理由见 `map_error_to_http` 中那段注释。

    抽成一个函数的原因：四条路由与两种体形状相乘为八处分支，若抄四份就多四次漂移机会
    （`_payload_too_large` / `_invalid_node_ids_response` 属于同一条判据）。
    """
    if isinstance(error, CanvasTagRevisionConflictError):
        return JSONResponse(
            status_code=409,
            content={
                "code": error.code,
                "message": error.message,
                "revision": error.revision,
            },
        )
    if isinstance(error, CanvasTagDuplicateNameError):
        return JSONResponse(
            status_code=409,
            content={
                "code": error.code,
                "message": error.message,
                "tagId": error.tag_id,
            },
        )
    status_code, code = map_error_to_http(error)
    if status_code == 500:
        # 只有 500 记 error + 栈：400/404/409 是**被拒**（客户端该改的是输入），
        # 把拒绝也打成 error，真正的故障就被淹了（与其余写路由同一条判据）。
        logger.error("canvas tag route failed", exc_info=True)
    return JSONResponse(
        status_code=status_code, content={"code": code, "message": str(error)}
    )


def parse_include_list(include: str | None) -> list[str]:
    """把逗号分隔的域清单拆成小写、去空的列表。

    Why 全小写：域名（`name` / `prompt` / `textContent`）在判据里按小写比较，
    客户端写 `textContent` 还是 `textcontent`，结果应当等价；现有实现就是 `.toLowerCase()`。

    Why 空串必须滤掉：`"name,,prompt"` 会拆出一个空串，留着它会让"域清单非空"
    这句话成真——而它其实只想表达两个域。

    ⚠️ **它不是搜索路由的对应物**。全 bundle 里 `parseIncludeList` 只有 **1** 个调用点：
    （对应 assets 列表的 `include=metadata` 一处）。搜索实际走 `parse_search_fields`——
    此处此前被接到搜索路由，属于**选错了对应物**（`?fields=bogus` 那一格因此从
    "回落默认域真搜"变成"搜空"）。之所以保留本函数：它确实是 `parseIncludeList` 的
    忠实落地，将来 assets 列表路由要用；**别再把它接到搜索上**。
    """
    if not include:
        return []
    # 现有行为那一处是 `token.trim().toLowerCase()`——JS 的 trim，
    # 所以用 `trim_text`（`"\ufeffname"` 现有行为得 `"name"`、`strip()` 得 `"\ufeffname"`）。
    trimmed_tokens = [trim_text(token) for token in include.split(",")]
    return [token.lower() for token in trimmed_tokens if token]


def parse_search_fields(raw: str | None) -> list[str] | None:
    """搜索域清单。

    现有行为原样如下：


    与 `parse_include_list`（`parseIncludeList`）存在**三处**差别，触发它们都不需要
    特殊字符——所以这并非"实现细节不同"，而是**可观察的行为不同**：

    | 输入 | `parseIncludeList` | `parseSearchFields` |
    |---|---|---|
    | `"NAME,prompt"` | 小写化为 `["name","prompt"]` | 只剩 `["prompt"]`（**大小写不符的被滤掉**） |
    | `"bogus"` | 原样保留 `["bogus"]` | 滤空为 `None` |
    | 空串 / 全滤掉 / 没给 | `[]` | `None` |

    为什么返回 `None` 而不是 `[]`：现有行为的 `void 0` 语义表示"**当没给**"——服务层随后回落到
    默认域（该默认值为 `["name","prompt"]`）。返回 `[]` 在服务层侥幸同路
    （`if fields else default` 对空清单同样为真），但"非空、却一个有效域名都没有"就是
    **搜空**：于是 `?fields=bogus` 从"真搜"退化为 `{count: 0}` 这种结果。
    `None` 是 Python 侧对 `undefined` 的对应物（本项目的既定口径：缺失/未定义 ≠ 空值）。
    """
    if not raw:
        return None
    # 用 `trim_text` 而不是 `strip()`：现有行为那一处是 `s3.trim()`——同一族的空白语义分叉
    # （`"\ufeffname"` 现有行为判成合法域名，`str.strip()` 判成未知 token 被滤掉）。
    trimmed_tokens = [trim_text(part) for part in raw.split(",")]
    tokens = [token for token in trimmed_tokens if token in SEARCH_FIELD_VALUES]
    return tokens if tokens else None


# ── 两条 GET 的查询 DTO（`ListNodesQueryDto`、
#    `SearchNodesQueryDto` ）─────────────────────
#
# 这两条是**本文件里唯一两条入参走 `@Query()` 的读路由**，它们的约束长在 DTO 上、
# 由全局 `ValidationPipe`在进控制器**之前**拦下——默认状态码
# `BAD_REQUEST`（：`errorHttpStatusCode || HttpStatus.BAD_REQUEST`）。
#
# 四条约束一条都不能少，因为**每一格都对应一种最普通的输入**：
#
# | 约束 | 依据 | 那格的输入 | 漏掉的后果 |
# |---|---|---|---|
# | `query` `@IsString() @IsNotEmpty()`（**无** `@IsOptional`） |  | 搜索框还空着 | 200 空——客户端以为"搜过了" |
# | `type` `@IsIn(CANVAS_NODE_TYPE_VALUES)` |、 | 类型拼错 | 200 空——"这个类型没有节点" |
# | `limit` `@Type(()=>Number) @IsInt() @Min(1)` |、 | `?limit=0` | **200 全量**（服务层把 `<=0` 当"全要"） |
# | `offset` `@Type(()=>Number) @IsInt() @Min(0)` |、 | `?offset=-1` | 200（被夹到 0，"从头"） |
#
# ⚠️ `limit <= 0` 在**服务层**表示"全要"是**对的**（：`
# limit > 0 ? offset + limit : nodes.length`，`test_read_surface.py` 也钉着它）——
# 缺的是"路由层根本不让 `limit=0` 进来"这一道闸。两句话各归各层，别把服务层那句
# 早退当成路由行为抄掉（`_invalid_node_ids_response` 的 docstring 写过同一件事）。
#
# 白名单 `CANVAS_NODE_TYPE_VALUES` 是 `Object.values(CanvasNodeType2)`
# （ →：image / video / audio / text / file /
# placeholder / table / group / sticker），与 `constants.CANVAS_NODE_TYPES` 原样相同。
CANVAS_TYPE_MUST_BE_KNOWN_MESSAGE = "type must name a known canvas node type"
LIMIT_MUST_BE_POSITIVE_INTEGER_MESSAGE = "limit must be an integer of at least 1"
OFFSET_MUST_BE_NON_NEGATIVE_INTEGER_MESSAGE = (
    "offset must be an integer of at least 0"
)
SEARCH_QUERY_REQUIRED_MESSAGE = "query 必须是字符串且不能为空"
SEARCH_FIELDS_MUST_BE_STRING_MESSAGE = "fields must be a string"

# 「这个查询参数**没给**」——与 `?x=`（给了空串）是两回事。`@IsOptional()` 放过的
# 只有前者；空串要照常过 `@IsIn` / `@Min` 那几关。
_QUERY_ABSENT = object()


def _canvas_query_param(request: Request, name: str) -> Any:
    """读取一个查询参数的原样值：缺失时回 `_QUERY_ABSENT`，**重复出现则回一张表**。

    Why 重复给当"不是标量"：路由族的 `req.query` 会把重复键收成**数组**
    （例如 `?limit=1&limit=2` 得到 `["1","2"]` 即为一例），而那两个数字字段带 `@Type(() => Number)`
    ——`Number(["5"])` 得到 5、`Number(["5","6"])` 得到 NaN。本仓库的 `_js_number`
    明确不处理数组（其 docstring 记录了这条边界级取舍），所以重复给也交给它
    去拒。方向选**更严**的那一侧。
    """
    values = request.query_params.getlist(name)
    if not values:
        return _QUERY_ABSENT
    return values[0] if len(values) == 1 else list(values)


def _query_integer(value: Any, *, minimum: int) -> int | None:
    """`@Type(() => Number) @IsInt() @Min(minimum)` 三条合成后的产物；不合格回 `None`。

    Why 用 `_js_number` 而非 `int()`：`?limit=1.0` 在现有行为里**合法**
    （`Number("1.0") === 1`、`Number.isInteger(1)` 为真），三个非十进制前缀同样合法
    （`Number("0x10")` 得 16、`Number("0b10")` 得 2、`Number("0o17")` 得 15）
    ——这些 `int()` 都会抛。反过来说 `?limit=` 在两边都是 0 → `@Min(1)` 拒。
    判据的命名必须指向 `Number()` 的语义。
    """
    number = _js_number(value)
    if number is None or not number.is_integer() or number < minimum:
        return None
    return int(number)


def _extract_canvas_query(
    request: Request, *, search: bool
) -> tuple[dict[str, Any] | None, str]:
    """两个列表类 GET 的查询参数；**不合契约时回 `None`**（调用方以 400 回应）。

    返回的 `{"query", "type", "limit", "offset", "fields"}`——这五个键与两张 DTO 一一对应。
    当 `search` 为假（即列表那条）时，前两个键恒为 `None`：列表 DTO 上根本没有它们。

    Why 两条共用一份：它们的 `type` / `limit` / `offset` 由**同一组装饰器原样**定义
    （两张 DTO 相同），差别只在搜索那两个字段。各写一份迟早
    漂成两种形态（`_extract_valid_node_ids` 已经为此抽过一次，属同一条判据）。

    Why `query` 要判两件事：`@IsString()` 与 `@IsNotEmpty()` 正是这两条，
    **没有** `@IsOptional`。空串与不给落在**同一格**（两者都 400），只是两个装饰器各管
    一种输入——其中 `@IsString()` 管"不是字符串"，而 `@IsNotEmpty()` 管"是空串"。

    Why `fields` 只要求"是字符串"：装饰器只有 `@IsOptional()` 与 `@IsString()`，
    **不带** `@IsNotEmpty`——空串也是合法入参（`parse_search_fields` 会把它当"没给"，
    随后回落默认域）。由于它**不带** `@Type`，重复给（数组）会按 `@IsString()` 拒绝。
    """
    fields: Any = _QUERY_ABSENT
    query: Any = _QUERY_ABSENT
    if search:
        query = _canvas_query_param(request, "query")
        if not isinstance(query, str) or query == "":
            return None, SEARCH_QUERY_REQUIRED_MESSAGE
        fields = _canvas_query_param(request, "fields")
        if fields is not _QUERY_ABSENT and not isinstance(fields, str):
            return None, SEARCH_FIELDS_MUST_BE_STRING_MESSAGE

    node_type = _canvas_query_param(request, "type")
    if node_type is not _QUERY_ABSENT and node_type not in CANVAS_NODE_TYPES:
        return None, CANVAS_TYPE_MUST_BE_KNOWN_MESSAGE

    limit = _canvas_query_param(request, "limit")
    if limit is _QUERY_ABSENT:
        parsed_limit = None
    else:
        parsed_limit = _query_integer(limit, minimum=1)
        if parsed_limit is None:
            return None, LIMIT_MUST_BE_POSITIVE_INTEGER_MESSAGE

    offset = _canvas_query_param(request, "offset")
    if offset is _QUERY_ABSENT:
        parsed_offset = None
    else:
        parsed_offset = _query_integer(offset, minimum=0)
        if parsed_offset is None:
            return None, OFFSET_MUST_BE_NON_NEGATIVE_INTEGER_MESSAGE

    return (
        {
            "query": None if query is _QUERY_ABSENT else query,
            "type": None if node_type is _QUERY_ABSENT else node_type,
            "limit": parsed_limit,
            "offset": parsed_offset,
            "fields": None if fields is _QUERY_ABSENT else fields,
        },
        "",
    )


def _payload_too_large() -> JSONResponse:
    """413 响应体：头与 body 两条路径共用一份，避免两边漂移。"""
    return JSONResponse(status_code=413, content={"code": "PAYLOAD_TOO_LARGE"})


def _invalid_node_ids_response() -> JSONResponse:
    """`nodeIds` 形状错误时的响应体：**400，配本边界约定的码**。

    两条路由（`/api/canvas/nodes/detail` 与 `/api/canvas/nodes/delete`）共用一份——
    它们在现有行为里经过同一套校验（两端各有 DTO，但同用一个全局 ValidationPipe），
    并共用一个构造函数，这样两边就不会漂出两种形态。

    Why **400 而不是 409**：现有行为下这两条路由的入参校验**并非**手写实现，而是 DTO 类
    （`GetNodeDetailsDto` 与 `DeleteNodesDto` 两个类，约束均为 `@IsArray()`、
    `@ArrayMinSize(1)` 与 `@IsString({each:true})` 三条）交给全局 `ValidationPipe`
，校验失败即抛 `BadRequestError`；管道默认状态码为
    `HttpStatus.BAD_REQUEST`，
    而异常体会被框架塑形成 `{statusCode, message, error}` 三键——**400，且不含
    `code` 键**。控制器方法自身一行校验都没有，因此这一格在现有行为里
    就是 400。

    为什么不借用 `CANVAS_INVALID_SAVE_REJECTED`：那个码属于**第一道闸**（保存路径）的合约，
    渲染端会拿它触发"保存被拒 → 走恢复流程"（`parseCanvasSaveRejection`）。一次**请求
    形状错误**若借用它，就会把客户端引到完全错误的恢复路径上。

    三条约束中 `@ArrayMinSize(1)` **专管空数组**——别抄漏：服务层对空入参另有一句
    早退（内部调用者的近路），
    但路由这一格从来碰不到它。若把早退当路由行为抄，就会把现有行为的一次 400 变成一次
    200 空成功——客户端于是以为"查过了/删过了"，而实际一个请求都没被受理。
    """
    return JSONResponse(
        status_code=400,
        content={"code": INVALID_REQUEST_CODE, "message": NODE_IDS_REQUIRED_MESSAGE},
    )


def _extract_valid_node_ids(payload: Any) -> list[str] | None:
    """依现有行为 DTO 的约束读取 `nodeIds`；**不合契约时回 `None`**（调用方以 400 回应）。

    Why 逐条照 DTO：两条路由的入参校验在现有行为里**没有一行是手写的**——控制器
    方法体没有任何校验，完全交给 `GetNodeDetailsDto`
    与 `DeleteNodesDto`，再由全局
    `ValidationPipe` 执行。三条约束缺一不可：

    - `@IsArray()`：只要不是数组就拒（`null`、字符串、对象、整个键缺席都一样）；
    - `@ArrayMinSize(1)`：**空数组同样拒**，缘由见 `_invalid_node_ids_response` 的 Why 一节；
    - `@IsString({ each: true })` 的做法：逐元素判断，只要出现一个非字符串就整格拒收。

    Why 两条路由共用：它们经过同一套校验、返回同一个响应体；若各写一份，迟早会漂成
    两种形态（`_invalid_node_ids_response` 已经是为这件事抽出来的）。
    """
    if not isinstance(payload, dict):
        return None
    node_ids = payload.get("nodeIds")
    # `@IsArray()` + `@ArrayMinSize(1)`：不是数组、或数组为空，都进不了管道。
    if not isinstance(node_ids, list) or len(node_ids) < MIN_NODE_IDS_COUNT:
        return None
    collected: list[str] = []
    for node_id in node_ids:
        if not isinstance(node_id, str):
            return None
        collected.append(node_id)
    return collected


# ── `media-node` 的请求形状（抄 `WriteMediaNodeDto`，）──
#
# 四条约束一个都不能少，且**每条各自对应一种真实输入**。三条消息里有两处边界
# 特别容易"顺手改对"、其实是改错：
#
# - `assetPath` 用 `@IsNotEmpty()`：它判的是**长度**，`"   "`（三个空格）**放行**。
#   改成 `.strip()` 会挡掉一个现有行为接受的值——而且是静默地挡（客户端拿到的是
#   400，不是"查不到这个资产"）。
# - `sourceNodeIds` **没有 `@ArrayMinSize`**：`[]` 是合法入参。它的近邻
#   `nodes/delete` 的 `@ArrayMinSize(1)` 是另一条 DTO 上的事，别套过来。
ASSET_PATH_REQUIRED_MESSAGE = "assetPath must be a string with content"
POSITION_MUST_BE_INTEGER_PAIR_MESSAGE = "position must be an object whose x and y are integers"
SOURCE_NODE_IDS_MUST_BE_STRING_ARRAY_MESSAGE = "sourceNodeIds must be a list of strings"
ALLOW_DUPLICATE_MUST_BE_BOOLEAN_MESSAGE = "allowDuplicate must be a boolean"

# `file-node` 多出来的三个字段。（`WriteFileNodeDto`，）
#
# `@IsIn(["card", "preview"])`——两个字面量，大小写敏感。
# 判据用 `in` 而不是真值：`"CARD"` / `"full"` / `""` 都要拒。
FILE_NODE_VIEW_MODE_VALUES: tuple[str, ...] = ("card", "preview")

# `@Min(1) @Max(8192)`（、）——**闭区间**。
# 消息由它们拼出来，免得改了一处、另一处留在旧数上。
FILE_NODE_MIN_DIMENSION = 1
FILE_NODE_MAX_DIMENSION = 8192

# 三个字段各自的失败消息。与 `map_error_to_http` 那四条不同，这几条是**本边界**的
# 约定：现有行为这里是 DTO 校验器 按 DTO 约束生成的一组消息、消息体是**数组**，
# 而本边界的约定是单条字符串（与 `NODE_IDS_REQUIRED_MESSAGE` 同源）。
VIEW_MODE_MUST_BE_CARD_OR_PREVIEW_MESSAGE = "viewMode must be card or preview"
WIDTH_MUST_BE_INTEGER_IN_RANGE_MESSAGE = (
    f"width must be a whole number between {FILE_NODE_MIN_DIMENSION} "
    f"and {FILE_NODE_MAX_DIMENSION}"
)
HEIGHT_MUST_BE_INTEGER_IN_RANGE_MESSAGE = (
    f"height must be a whole number between {FILE_NODE_MIN_DIMENSION} "
    f"and {FILE_NODE_MAX_DIMENSION}"
)


def _is_js_integer(value: Any) -> bool:
    """`Number.isInteger` 的等价实现（用于 `PositionDto` 的 `@IsInt()`）。

    Why 不能直接用 `isinstance(value, int)`：JSON 里 `2.0` 是合法写法，JS 解析后
    只有一种数字类型：`Number.isInteger(2.0)` 会得到**真**——若照 Python 的类型判，就会把
    现有行为接受的值挡在门外。
    Why 要排除 `bool`：在 Python 侧 `isinstance(True, int)` 会为真，而 JS 的 `true` 根本不算数字。
    """
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, float) and value.is_integer()


def _extract_placement_fields(payload: Any) -> tuple[dict[str, Any] | None, str]:
    """`assetPath`、`position`、`sourceNodeIds` 与 `allowDuplicate` 四个字段。

    两份 DTO（`WriteMediaNodeDto` 与 `WriteFileNodeDto`）的**前四个字段装饰器完全相同**——
    两条路由经过的是同一个全局 `ValidationPipe`，若各写一份判据迟早会
    漂成两种形态（`_extract_valid_node_ids` 已经为此抽过一次，
    这里属于同一条判据）。

    `position` 取 `null` 与"键不在"落在**同一格**：`@IsOptional()` 对两者都跳过校验
，进入服务层后就是 `None`——现有行为 `if (!resolvedPosition)` 会把两条
    都送进"自己算一个位置"。

    ⚠️ 未知字段**不放行**：这道闸已经接在这条路由上（`server/dto_whitelist.py` 的
    `DTO_ROUTE_MEDIA_NODE`，在 `_extract_*` **之前**执行），**含嵌套那一层**——
    `position` 挂的是 `@ValidateNested()` 与 `@Type(() => PositionDto3)` 两件
，所以 `{"position":{"x":1,"y":2,"z":3}}` 在现有行为下同样 400
    （`position.property z should not exist`，消息模板原样见下）。
    此前那句"未知字段放行、边界级既定取舍"**已经被推翻**：现有行为这条路由的 `@Body()`
    就是 `WriteMediaNodeDto`，全局管道（`forbidNonWhitelisted: true`）
    在它上面确实生效——放行才是分叉。真正放行的只有 `@Body()` 参数类型为原生 `Object`
    的路由（`toValidate` 把 `Object`、`String` 等当原生类型跳过），而
    `POST /api/canvas` 恰好是那一条，不是本条。
    """
    if not isinstance(payload, dict):
        return None, ASSET_PATH_REQUIRED_MESSAGE
    asset_path = payload.get("assetPath")
    # `@IsString() @IsNotEmpty()`——判的是**长度**，`"   "` 放行（见上面那条注释）。
    if not isinstance(asset_path, str) or asset_path == "":
        return None, ASSET_PATH_REQUIRED_MESSAGE

    position = payload.get("position")
    if position is not None:
        if not isinstance(position, dict) or not _is_js_integer(
            position.get("x")
        ) or not _is_js_integer(position.get("y")):
            return None, POSITION_MUST_BE_INTEGER_PAIR_MESSAGE

    source_node_ids = payload.get("sourceNodeIds")
    if source_node_ids is not None:
        if not isinstance(source_node_ids, list) or not all(
            isinstance(item, str) for item in source_node_ids
        ):
            return None, SOURCE_NODE_IDS_MUST_BE_STRING_ARRAY_MESSAGE

    allow_duplicate = payload.get("allowDuplicate")
    if allow_duplicate is not None and not isinstance(allow_duplicate, bool):
        return None, ALLOW_DUPLICATE_MUST_BE_BOOLEAN_MESSAGE

    return (
        {
            "assetPath": asset_path,
            "position": position,
            "sourceNodeIds": source_node_ids,
            "allowDuplicate": allow_duplicate,
        },
        "",
    )


def _extract_media_node_request(payload: Any) -> tuple[dict[str, Any] | None, str]:
    """`media-node` 的四字段；不合契约时回 `(None, 消息)`（调用方以 400 回应）。

    控制器这一层**一条判据都没有**，完全交给 `WriteMediaNodeDto`
    与全局 `ValidationPipe`——判据照 DTO 逐条抄，
    校验失败即落回本边界约定的 400（理由见 `_invalid_node_ids_response` 的 Why）。

    本体与 file-node 共用一份（见 `_extract_placement_fields`）。
    """
    return _extract_placement_fields(payload)


# ── `Number(value)`：**规则住在 `canvas/number_parse.py`**（欠账清理②）──
#
# 这里原来自己写着整套规则（`_PYTHON_ONLY_WHITESPACE` / `_js_number_text` /
# `_NON_DECIMAL_RADIXES` / `_NON_DECIMAL_DIGITS` / `_js_number_from_int` /
# `_non_decimal_literal_value` / `_js_number`），而 `canvas/gateway_telemetry.py`
# 与 `canvas/group_ops.py` 各有一份同源的 `Number()` 端口——**三份谁也不管谁**：
# `gateway_telemetry` 那一份在补 `0b`/`0o` 之后没跟着改，真跑十格里有
# 六格与现有行为不符（`-0x1f` → -31、`1_000` → 1000、`inf` → inf、`0b10`/`0o17` → None）。
# 现在规则只有一份（叶子模块 `canvas/number_parse.py`），三处都问它。
#
# ⚠️ **两个名字还在这里**（下面几个薄壳），本文件其余调用点一个字都不用改：
#   · `_js_number`（DTO 字段那一支，出口 `None` = NaN）；
#   · `_js_number_text`（第二个调用点是 `_parse_revision`）。
# ⚠️ **`group_ops._js_to_number` 不共用这一支**：它的出口是 `math.nan`、非标量走
# `String()`（算术那一侧），只共用"串 → 数"那一步。分法见 `canvas/number_parse.py`
# 模块头那张表——**"长得像"不等于"是同一个"**。
def _js_number_text(value: Any) -> str | None:
    """按 JS 的口径跳掉首尾空白后的字符串；残留 JS 不认的空白则回 `None`（= NaN）。

    ⚠️ **规则本体不在此处**（欠账清理②）：真正的实现位于
    `canvas/number_parse.py::trim_number_text`——本文件只是**保留这个入口名**，
    因为 `_parse_revision`（revision 那一格）先调用它一次、随后交给
    `_js_number`，两条路各判各的。名字留在原处，调用点一个字都不用改。
    """
    return trim_number_text(value)


def _non_decimal_literal_value(text: str) -> float | None:
    """`0x`、`0b`、`0o` 三种字面量的值；其它形态回 `None`。

    ⚠️ **规则本体不在此处**（欠账清理②）：真正的实现在
    `canvas/number_parse.py::non_decimal_literal_value`（前缀表与数字表的形状闸、
    溢出回 `Infinity` 的那一支都在那里）。本文件保留这个名字，只是为了让下面
    `_js_number` 的 docstring 仍有指向。
    """
    return non_decimal_literal_value(text)


def _js_number(value: Any) -> float | None:
    """对齐 JS 的 `Number(value)` 语义；转不出来则回 `None`（即 JS 的 `NaN`）。

    仅当字段被 `@Type(() => Number)` 标记过时才会走这里（两处）。
    全局管道开着 `transform: true`，于是 `"800"` 先被转成 `800`，
    再去过 `@IsInt()`——若把 `@Type` 抄丢，表单式客户端送来的 `"800"` 会被 400 挡掉，
    可现有行为照收。

    与 Python 内建行为不同的地方共有四处，每一处都对应一条脚本侧语义：

    - **空串与纯空白都视为 `0`**——即 `Number("") === 0`，而 `float("")` 则会抛；
    - **三个非十进制前缀各按自己的进制**：`0x` 为十六进制（`Number("0x10") === 16`）、
      `0b` 为二进制（`Number("0b10") === 2`）、`0o` 为八进制（`Number("0o17") === 15`）
      ——`float()` 对三个都会抛。**这三个字面量不带符号**（见
      `_non_decimal_literal_value`），所以判据要排在剥符号**之前**；
    - **`true` / `false` 分别得到 `1` / `0`**（`Number(true) === 1`）。

    ⚠️ 遇到非标量（数组或对象）则一律回 `None`：在脚本侧 `Number([800]) === 800`、
    `Number([]) === 0`，我们要么模拟整个 ToNumber 的数组分支、要么就取现在这样。
    这属于**边界级的取舍**（与 `forbidNonWhitelisted` 那条同源），记录于此，不假装模拟。
    """
    # ⚠️ **规则不在这里**（欠账清理②）：本体是 `canvas/number_parse.py::parse_number`
    # ——`trim_text` 跳空白、5 个 Python-only 码位残留、空串 → `0`、三个非十进制前缀、
    # 十进制的整串形状闸、溢出回 `Infinity`，全在那一个函数里（三处端口共用它）。
    # 下面几行注释是**那套规则的历史留档**，这里已不承载实现代码。
    #
    # Why trim_text 而不是 strip()：`Number()` 走的是 ToNumber → StringToNumber，它跳的
    # 前导空白就是 StrWhiteSpace（与 `String.prototype.trim()` 同一集）。所以
    # `Number("\ufeff")` 是 **0**（跳掉 BOM 后是空串），而 `float("\ufeff")` 抛
    # → 若按 `float()` 实现会回 None → 400。反方向 `"\u008512"`：本实现给 NaN
    # → 400（`float()` 会跳过 NEL 给出 12）；后一半靠 `_js_number_text` 的残留判兜住
    # （`float()` 自己会跳过 NEL）。
    return parse_number(value)


def _coerce_dimension(value: Any) -> int | None:
    """`@Type(() => Number)`、`@IsInt()`、`@Min(1)` 与 `@Max(8192)` 四条装饰器。

    转换完成后必须是**整数**，并落在闭区间 `[1, 8192]` 内——`Number.isInteger` 对
    `Infinity` / `NaN` / `1.5` 都为假。返回值就是类型转换器会交给
    服务层的那一个数（**不是原样的字符串**）。
    """
    number = _js_number(value)
    if number is None or not math.isfinite(number):
        return None
    if not number.is_integer():
        return None
    if not FILE_NODE_MIN_DIMENSION <= number <= FILE_NODE_MAX_DIMENSION:
        return None
    return int(number)


def _extract_file_node_request(payload: Any) -> tuple[dict[str, Any] | None, str]:
    """`file-node` 的七个字段；不合契约时回 `(None, 消息)`（调用方以 400 回应）。

    前四个字段与 media-node 共用（见 `_extract_placement_fields`），多出的三个由
    `WriteFileNodeDto` 负责：

    - `viewMode`：`@IsOptional()` 与 `@IsIn(["card","preview"])`——**并不等于"字符串随便"**；
    - `width` / `height` 的装饰器链：`@IsOptional()`、`@Type(() => Number)` 与 `@IsInt()`、`@Min(1)`、`@Max(8192)` 共五条。

    同样，`null` 在这三个字段上也算"没给"（`@IsOptional()` 把 `null` 与"键不在"一视同仁）；
    值原样带成 `None` 交给服务层——服务层判据是 `!= null`，两条同形。
    """
    if not isinstance(payload, dict):
        return None, ASSET_PATH_REQUIRED_MESSAGE
    fields, message = _extract_placement_fields(payload)
    if fields is None:
        return None, message

    view_mode = payload.get("viewMode")
    if view_mode is not None and view_mode not in FILE_NODE_VIEW_MODE_VALUES:
        return None, VIEW_MODE_MUST_BE_CARD_OR_PREVIEW_MESSAGE

    width = payload.get("width")
    if width is not None:
        width = _coerce_dimension(width)
        if width is None:
            return None, WIDTH_MUST_BE_INTEGER_IN_RANGE_MESSAGE

    height = payload.get("height")
    if height is not None:
        height = _coerce_dimension(height)
        if height is None:
            return None, HEIGHT_MUST_BE_INTEGER_IN_RANGE_MESSAGE

    fields["viewMode"] = view_mode
    fields["width"] = width
    fields["height"] = height
    return fields, ""


# ── `add-node` 的请求形状（抄 `AddCanvasNodeDto`，）──
#
# 五个字段、四种约束，与前面四条 POST **有一处承重差别**：这里的 `position` 是
# `@IsNumber()`，media-node / file-node 那两条是 `@IsInt()`
#。用户拖拽落点本来就是小数，这一条收得下。
ASSET_ID_REQUIRED_MESSAGE = "assetId must be a string with content"
POSITION_MUST_BE_NUMBER_PAIR_MESSAGE = "position must be an object whose x and y are numeric"
OPTIONAL_NODE_ID_MUST_BE_STRING_MESSAGE = (
    "sourceNodeId, replaceNodeId, and targetNodeId must all be strings"
)

# `add-node` 三个可选 id 字段：`@IsString() @IsOptional()`。
#
# ⚠️ **没有 `@IsNotEmpty()`**——空串是合法入参（与 `assetId` 那条不同）。空串到了
# 服务层被判成"没给"（JS 真值， / ），这是**服务层的判据**，
# 路由这一层提前挡掉就改变了现有行为的入参面。
ADD_NODE_OPTIONAL_ID_FIELDS: tuple[str, ...] = (
    "sourceNodeId",
    "replaceNodeId",
    "targetNodeId",
)


def _is_js_number(value: Any) -> bool:
    """`@IsNumber()` 的等价物：要求 `Number.isFinite`，且布尔不算。

    DTO 校验器里的 `isNumber` 判定逐句是：


    所以有三处必须显式抄：**布尔不算数**（Python 的 `isinstance(True, int)` 会为真）、
    **`NaN` 与 `±Infinity` 都要拒**。第三处**只有这一层才能拦住**：Python 的 `json.loads`
    默认就收 `NaN` / `Infinity` / `-Infinity` 这三个字面量，JS 的 `JSON.parse` 却直接拒
    ——若不补这一句，一个 JS 客户端永远发不出来的 body 会被我们收下。
    """
    if isinstance(value, bool):
        return False
    if not isinstance(value, (int, float)):
        return False
    return math.isfinite(value)


def _extract_add_node_request(payload: Any) -> tuple[dict[str, Any] | None, str]:
    """`add-node` 的五个字段；不合契约时回 `(None, 消息)`（调用方以 400 回应）。

    控制器这一层**没有任何判据**，完全依赖 `AddCanvasNodeDto`
    与全局 `ValidationPipe`——判据照 DTO 逐条抄，
    校验失败即落回本边界约定的 400（理由见 `_invalid_node_ids_response` 的 Why）。

    ⚠️ 未知字段**不予放行**：该闸已经接在这条路由上（`server/dto_whitelist.py` 的
    `DTO_ROUTE_ADD_NODE`，该闸在 `_extract_*` **之前**执行），**含嵌套那一层**——
    `position` 挂的是 `@ValidateNested()` ＋ `@Type(() => PositionDto)`
。此前那句"未知字段放行、边界级既定取舍"**已经被推翻**：
    现有行为这条路由的 `@Body()` 就是 `AddCanvasNodeDto`，而全局管道
    （`forbidNonWhitelisted: true`）在它上面确实生效——放行才是分叉。
    真正放行的只有 `@Body()` 参数类型为原生 `Object` 的路由，而
    `POST /api/canvas` 恰好是那一条，不是本条。
    """
    if not isinstance(payload, dict):
        return None, ASSET_ID_REQUIRED_MESSAGE

    asset_id = payload.get("assetId")
    # `@IsString() @IsNotEmpty()`：判的是**长度**
    # （`isNotEmpty` 的实现是 `value !== ""`，），`"   "` 放行。
    if not isinstance(asset_id, str) or asset_id == "":
        return None, ASSET_ID_REQUIRED_MESSAGE

    position = payload.get("position")
    if position is not None:
        # `@ValidateNested()` + `@Type(() => PositionDto)`：x 与 y 上没有
        # `@IsOptional()`，所以 `{}` 与 `{"x": 1}` 都是坏形状。
        if (
            not isinstance(position, dict)
            or not _is_js_number(position.get("x"))
            or not _is_js_number(position.get("y"))
        ):
            return None, POSITION_MUST_BE_NUMBER_PAIR_MESSAGE

    fields: dict[str, Any] = {"assetId": asset_id, "position": position}
    for field in ADD_NODE_OPTIONAL_ID_FIELDS:
        value = payload.get(field)
        if value is not None and not isinstance(value, str):
            return None, OPTIONAL_NODE_ID_MUST_BE_STRING_MESSAGE
        fields[field] = value
    return fields, ""


# ── `text-node` 的入参面（`WriteTextNodeDto`，）─────────

TEXT_CONTENT_REQUIRED_MESSAGE = "content must be provided as a non-empty string"
TEXT_OPTIONAL_STRING_MESSAGE = "nodeId、name 与 expectedContentHash 都必须是字符串"
TEXT_MODE_MUST_BE_KNOWN_MESSAGE = "mode must be replace, append, or prepend"
TEXT_APPEND_SEPARATOR_MUST_BE_KNOWN_MESSAGE = (
    "appendSeparator must be auto-newline or none"
)
TEXT_REVIEW_MUST_BE_KNOWN_MESSAGE = "review must be auto or suppress"


def _extract_text_node_request(payload: Any) -> tuple[dict[str, Any] | None, str]:
    """`text-node` 的九个字段；不合契约时回 `(None, 消息)`（调用方以 400 回应）。

    控制器这一层只有一处逻辑（`nodeId` 分岔），入参面完全依赖
    `WriteTextNodeDto` 与全局 `ValidationPipe`。判据照 DTO 逐条抄，如下表：

    | 字段名 | 判定 |
    |---|---|
    | `content` | **必填**：`@IsString()` 与 `@IsNotEmpty()` 两条——空串在**传输层**即被挡，处理函数收不到 |
    | `nodeId` / `name` / `expectedContentHash` | 给了就必须为字符串（不带 `@IsNotEmpty`） |
    | `position` | 给了就必须为 `{x, y}` 形式的两个 JS 整数 |
    | `sourceNodeIds` | 给了就必须为字符串表；**不带 `ArrayMinSize`** |
    | `mode` | 给了就必须落在 `replace` / `append` / `prepend` 三值内 |
    | `appendSeparator` | 给了就必须落在 `auto-newline` / `none` 两值内 |
    | `review` | 给了就必须落在 `auto` / `suppress` 两值内 |

    ⚠️ 那四个"只有别的分支才用得到"的字段（`mode`、`appendSeparator`、
    `expectedContentHash` 与 `review`）在**建那一支**同样要照原样收下并校验——
    它们属于 DTO 字段，校验先于控制器发生，与走哪一支无关。
    （若 `mode` 有值却没有 `nodeId`，此时拒它的是**控制器**，见路由里那句 400。）
    """
    if not isinstance(payload, dict):
        return None, TEXT_CONTENT_REQUIRED_MESSAGE

    content = payload.get("content")
    # `@IsString() @IsNotEmpty()`：判的是**长度**（`value !== ""`），`"   "` 放行。
    if not isinstance(content, str) or content == "":
        return None, TEXT_CONTENT_REQUIRED_MESSAGE

    for field in ("nodeId", "name", "expectedContentHash"):
        value = payload.get(field)
        if value is not None and not isinstance(value, str):
            return None, TEXT_OPTIONAL_STRING_MESSAGE

    position = payload.get("position")
    if position is not None and (
        not isinstance(position, dict)
        or not _is_js_integer(position.get("x"))
        or not _is_js_integer(position.get("y"))
    ):
        return None, POSITION_MUST_BE_INTEGER_PAIR_MESSAGE

    source_node_ids = payload.get("sourceNodeIds")
    if source_node_ids is not None and (
        not isinstance(source_node_ids, list)
        or not all(isinstance(item, str) for item in source_node_ids)
    ):
        return None, SOURCE_NODE_IDS_MUST_BE_STRING_ARRAY_MESSAGE

    declared_mode = payload.get("mode")
    if declared_mode is not None and declared_mode not in TEXT_WRITE_MODES:
        return None, TEXT_MODE_MUST_BE_KNOWN_MESSAGE

    append_separator = payload.get("appendSeparator")
    if append_separator is not None and append_separator not in APPEND_SEPARATORS:
        return None, TEXT_APPEND_SEPARATOR_MUST_BE_KNOWN_MESSAGE

    review = payload.get("review")
    if review is not None and review not in REVIEW_MODES:
        return None, TEXT_REVIEW_MUST_BE_KNOWN_MESSAGE

    return (
        {
            "content": content,
            "nodeId": payload.get("nodeId"),
            "name": payload.get("name"),
            "position": position,
            "sourceNodeIds": source_node_ids,
            "mode": declared_mode,
            "appendSeparator": append_separator,
            "expectedContentHash": payload.get("expectedContentHash"),
            "review": review,
        },
        "",
    )


# ── `table-node` 的入参面（`WriteTableNodeDto`，）───────
#
# **八个字段全是 `@IsOptional()`**——`POST api/canvas/table-node` 传 `{}` 是**合法请求**，
# 会建出一张单列空表（对齐 UI 右键"添加表格"的默认，）。
# 别给它加必填。

TABLE_OPTIONAL_STRING_MESSAGE = "nodeId and title must both be strings"
TABLE_COLUMNS_MUST_BE_ARRAY_MESSAGE = "columns must be a list of column objects"
TABLE_ROWS_MUST_BE_ARRAY_MESSAGE = "rows must be a list of row objects"
TABLE_FILTER_MUST_BE_OBJECT_MESSAGE = (
    "filter must be an object containing a match mode and a conditions list"
)
TABLE_ROW_HEIGHT_MUST_BE_KNOWN_MESSAGE = (
    "rowHeight must be low, medium, tall, or extraTall"
)

# `TableColumnInputDto.width` 的两端。（：`@Min(40) @Max(2e3)`）
TABLE_COLUMN_MIN_WIDTH = 40
TABLE_COLUMN_MAX_WIDTH = 2000


def _extract_table_node_request(payload: Any) -> tuple[dict[str, Any] | None, str]:
    """`table-node` 的八个字段；不合契约时回 `(None, 消息)`（调用方以 400 回应）。

    控制器这一层**没有任何判据**，完全依赖 `WriteTableNodeDto`
    与全局 `ValidationPipe` 执行——判据照 DTO 逐条抄。

    原样段的判据见下表（嵌套的三个 DTO 位于下一层）：

    | 字段名 | 判定 |
    |---|---|
    | `nodeId` / `title` | 给了就必须为字符串（`@IsString()`；**不带** `@IsNotEmpty`，空串可以） |
    | `position` | 给了就必须为 `{x, y}` 的两个 JS 整数（`@ValidateNested` 与 `@IsInt()`） |
    | `sourceNodeIds` | 给了就必须为字符串表；**不带 `ArrayMinSize`**，空表也可以 |
    | `columns` | 给了就必须为表；每一项是对象，`title` **必填且不得为空**，`type` 一旦给出须落在三值内，`width` 一旦给出须为 `[40, 2000]` 内的整数；`visible` **不设判据** |
    | `rows` | 给了就必须为表；每一项是对象，`cells` **必填且须为表** |
    | `filter` | 给了就必须为对象，`match` 必填且落在两值内，`conditions` 必填且须为表；每条 `columnIndex` 必填且为 `>= 0` 的整数、`op` 必填且落在十值内；`value` **不设判据** |
    | `rowHeight` | 给了就必须落在四值之内 |

    三处必须**保持原样**，抄平就等于改了入参面：

    - `visible` 与 `value` 在现有行为里**只有 `@IsOptional()`**（两处），
      没有任何类型或取值校验——`visible: "yes"` 也**合法**（下游按 `=== false` 判断，
      因此等同于"没给"）。这里同样不判。
    - `cells` 属于**必填**（没有 `@IsOptional()`），`columns[].title` 同样
      必填。
    - `columns` / `rows` / `conditions` 都不设下限——空表是合法入参，
      `columns: []` 要走到服务层才会被拒（400）。
    """
    if not isinstance(payload, dict):
        return None, TABLE_OPTIONAL_STRING_MESSAGE

    for field in ("nodeId", "title"):
        value = payload.get(field)
        if value is not None and not isinstance(value, str):
            return None, TABLE_OPTIONAL_STRING_MESSAGE

    position = payload.get("position")
    if position is not None and (
        not isinstance(position, dict)
        or not _is_js_integer(position.get("x"))
        or not _is_js_integer(position.get("y"))
    ):
        return None, POSITION_MUST_BE_INTEGER_PAIR_MESSAGE

    source_node_ids = payload.get("sourceNodeIds")
    if source_node_ids is not None and (
        not isinstance(source_node_ids, list)
        or not all(isinstance(item, str) for item in source_node_ids)
    ):
        return None, SOURCE_NODE_IDS_MUST_BE_STRING_ARRAY_MESSAGE

    columns = payload.get("columns")
    if columns is not None and not _is_table_columns(columns):
        return None, TABLE_COLUMNS_MUST_BE_ARRAY_MESSAGE

    rows = payload.get("rows")
    if rows is not None and not _is_table_rows(rows):
        return None, TABLE_ROWS_MUST_BE_ARRAY_MESSAGE

    table_filter = payload.get("filter")
    if table_filter is not None and not _is_table_filter(table_filter):
        return None, TABLE_FILTER_MUST_BE_OBJECT_MESSAGE

    row_height = payload.get("rowHeight")
    if row_height is not None and row_height not in TABLE_ROW_HEIGHTS:
        return None, TABLE_ROW_HEIGHT_MUST_BE_KNOWN_MESSAGE

    return (
        {
            "nodeId": payload.get("nodeId"),
            "title": payload.get("title"),
            "position": position,
            "sourceNodeIds": source_node_ids,
            "columns": columns,
            "rows": rows,
            "filter": table_filter,
            "rowHeight": row_height,
        },
        "",
    )


async def _run_text_node_route(
    service: Canvas,
    call: Any,
    build_response: Any,
) -> Any:
    """执行一次文本节点调用，并把异常统一映射成 HTTP 响应。（两条分支共用）

    抽出来的理由：两条分支的**失败映射完全一致**（现有行为都由同一个异常过滤器塑形），
    各写一份迟早会漂成两种形态（`_extract_placement_fields` 正是为这件事抽出来的）。
    """
    try:
        return await build_response(await call())
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, writer="internal_writer", context="canvas text-node")


async def _text_node_update_response(
    service: Canvas, node_id: Any, result: dict[str, Any]
) -> dict[str, Any]:
    """分支 A 的响应体。


    有两点要守：

    - **资产 id 是回查出来的**（服务返回之后再向画布确认一遍），并非取自服务结果
      ——服务只回 `{contentLength}`；
    - **不带 `path`**：那个键只有分支 B 才有。
    """
    asset_id = await service.get_node_asset_id(node_id)
    if not asset_id:
        raise TextNodeAssetReferenceMissingError(node_id)
    return {
        "nodeId": node_id,
        "assetId": asset_id,
        "contentLength": result["contentLength"],
        "created": False,
    }


# ── `text-node/revert-edits` 的入参面（`RevertDocumentTextEditsDto`）─────
#
# 两张嵌套 DTO（apply 的 `AnchoredDocumentTextEditDto` 与 revert 的
# `RevertAnchoredTextEditDto`， 对 ）
# **只差一个字段**：revert 的 `exact` **没有** `@IsNotEmpty`——空 `exact` 是
# **插入式回溯**（原来那条编辑删掉了文字），那一支需要它。

REVERT_NODE_ID_REQUIRED_MESSAGE = "nodeId must be a string with content"
REVERT_EDITS_REQUIRED_MESSAGE = "edits must be an array holding 1 to 100 edit objects"

# `focus` 的三个字段。（`FocusNodesDto`，）
FOCUS_NODE_IDS_REQUIRED_MESSAGE = "nodeIds must be a list holding at least one string"
FOCUS_PADDING_OUT_OF_RANGE_MESSAGE = "padding must be a number from 0 to 2"
FOCUS_DURATION_OUT_OF_RANGE_MESSAGE = "duration must be a whole number from 0 to 5000"

# `@ArrayMinSize(1)`与两个数字字段的闭区间。
FOCUS_MIN_NODE_IDS = 1
FOCUS_MIN_PADDING = 0
FOCUS_MAX_PADDING = 2
FOCUS_MIN_DURATION = 0
FOCUS_MAX_DURATION = 5000

# `ungroup` 的一个字段。（`UngroupDto`，）
UNGROUP_GROUP_ID_REQUIRED_MESSAGE = "groupId must be a string with content"

# `group` 的三个字段。（`GroupNodesDto`，）
GROUP_NODE_IDS_REQUIRED_MESSAGE = "nodeIds must be a list holding at least two strings"
GROUP_LABEL_MUST_BE_STRING_MESSAGE = "label must be a string"
GROUP_LAYOUT_INVALID_MESSAGE = "layout must be one of grid, vertical"

# `@ArrayMinSize(2)`。
GROUP_MIN_NODE_IDS = 2

# 两条锚点编辑路由（apply / revert）共用的两句。它们的 `edits` 约束**原样相同**
# （`@IsArray() @ArrayMinSize(1) @ArrayMaxSize(100) @ValidateNested({each:true})`），
# 差的是外层的必填字段与 `exact` 要不要非空——所以句子共用、判据参数化。
ANCHORED_EDIT_INVALID_MESSAGE = "every edit must be an object carrying a valid anchor"
ANCHORED_EDITS_REQUIRED_MESSAGE = "edits must be an array holding 1 to 100 edit objects"
APPLY_NODE_ID_REQUIRED_MESSAGE = "nodeId must be a string with content"

# `@ArrayMinSize(1) @ArrayMaxSize(100)`（、）。
EDITS_MIN_COUNT = 1
EDITS_MAX_COUNT = 100

# `@ArrayMinSize(1) @ArrayMaxSize(100)`。
EDITS_MIN_COUNT = 1
EDITS_MAX_COUNT = 100


def _extract_focus_request(payload: Any) -> tuple[dict[str, Any] | None, str]:
    """`focus` 请求里的三个字段（`FocusNodesDto`）。

    | 字段名 | 判定 |
    |---|---|
    | `nodeIds` | **必填项**：`@IsArray()`、`@ArrayMinSize(1)`、`@IsString({each:true})` 三件 |
    | `padding` | 可省：`@Type(() => Number)` 先转换，`@IsNumber()` 判数，`@Min(0)`、`@Max(2)` 定区间——**用的是 `@IsNumber`**，`0.5` 也合法 |
    | `duration` | 可省：`@Type(() => Number)` 先转换，`@IsInt()` 判整，`@Min(0)`、`@Max(5000)` 定区间 |

    ⚠️ **空表在传输层就被挡下**（`@ArrayMinSize(1)`）——所以服务层"空表早退"那一格
    从路由走不到；它依然是服务层的真实行为（`request_focus` 的 docstring 说明它发生在
    `getCanvas()` 之前）。

    ⚠️ 两个数字字段都带 `@Type(() => Number)`（属于**转换**、不是校验）：数字字符串要
    先变成数再下传（T4b 的教训，那次 500 的成因）。
    """
    if not isinstance(payload, dict):
        return None, FOCUS_NODE_IDS_REQUIRED_MESSAGE

    node_ids = payload.get("nodeIds")
    if not isinstance(node_ids, list) or len(node_ids) < FOCUS_MIN_NODE_IDS:
        return None, FOCUS_NODE_IDS_REQUIRED_MESSAGE
    if not all(isinstance(node_id, str) for node_id in node_ids):
        return None, FOCUS_NODE_IDS_REQUIRED_MESSAGE

    fields: dict[str, Any] = {"nodeIds": node_ids, "padding": None, "duration": None}
    padding = payload.get("padding")
    if padding is not None:
        number = _js_number(padding)
        # `@IsNumber()`（不是 `@IsInt`）：整数与小数都收，只要落在 [0, 2]。
        if (
            number is None
            or not math.isfinite(number)
            or not FOCUS_MIN_PADDING <= number <= FOCUS_MAX_PADDING
        ):
            return None, FOCUS_PADDING_OUT_OF_RANGE_MESSAGE
        fields["padding"] = number
    duration = payload.get("duration")
    if duration is not None:
        number = _js_number(duration)
        if (
            number is None
            or not number.is_integer()
            or not FOCUS_MIN_DURATION <= number <= FOCUS_MAX_DURATION
        ):
            return None, FOCUS_DURATION_OUT_OF_RANGE_MESSAGE
        fields["duration"] = int(number)
    return fields, ""


def _tag_revision(payload: dict[str, Any]) -> int | None:
    """三条标签写路由共用的 `revision` 闸：`@IsInt()` 与 `@Min(0)` 两条，**必填**。

    `@IsInt()` 等价于 `Number.isInteger`，而在 JS 那边 `0.0` 就是 `0`——因此
    整数形状的浮点必须收下（`_is_js_integer`），收下之后**转成 int**：CAS 走等值比较，
    留一个 `0.0` 会让 `0.0 == 0` 侥幸成立、而 `1.0 != 1` 这类更怪的形状迟早出事。
    """
    value = payload.get("revision")
    if not _is_js_integer(value):
        return None
    # `@Min(0)`：负数在管道里就拒（`_is_js_integer` 已经保证到了这里是个数）。
    if value < 0:  # type: ignore[operator]
        return None
    return int(value)


def _extract_create_tag_request(payload: Any) -> tuple[dict[str, Any] | None, str]:
    """`POST api/canvas/tags` 接收的三个字段。

    | 字段名 | 判定 |
    |---|---|
    | `name` | **必填项**：`@IsString()` |
    | `kind` | **必填项**：`@IsIn(["keyword"])`——只认这一个值 |
    | `revision` | **必填项**：`@IsInt() @Min(0)` |

    `kind` 那一格沿用**现有行为里服务层的那句话**（"Only keyword tags can be created"，
    ）：在现有行为里它先被 DTO 挡在门外（见 `TAG_KIND_MUST_BE_KEYWORD_MESSAGE`
    上面那段），我们把它提到边界层，**句子一字未动**——按这句话分支的客户端不受影响。

    ⚠️ 未知字段**不予放行**：这道闸已接在这条路由上（`server/dto_whitelist.py` 的
    `DTO_ROUTE_TAGS_CREATE`，跑在 `_extract_*` **之前**——现有行为先 `whitelist` 再
    做原样段校验，）。此前"未知字段放行、属边界级既定取舍"的说法**已被推翻**：
    现有行为这条路由的 `@Body()` 就是 `CreateCanvasTagDto`，管道在它上面真实执行，
    放行才是分叉。
    """
    if not isinstance(payload, dict):
        return None, CANVAS_TAG_NAME_MUST_BE_STRING_MESSAGE
    name = payload.get("name")
    if not isinstance(name, str):
        return None, CANVAS_TAG_NAME_MUST_BE_STRING_MESSAGE
    if payload.get("kind") != ONLY_CREATABLE_TAG_KIND:
        return None, TAG_KIND_MUST_BE_KEYWORD_MESSAGE
    revision = _tag_revision(payload)
    if revision is None:
        return None, TAG_REVISION_MUST_BE_NON_NEGATIVE_INTEGER_MESSAGE
    return {"name": name, "kind": ONLY_CREATABLE_TAG_KIND, "revision": revision}, ""


def _extract_update_tag_request(payload: Any) -> tuple[dict[str, Any] | None, str]:
    """`PATCH api/canvas/tags/:id` 请求里的三个字段。

    | 字段名 | 判定 |
    |---|---|
    | `name` | 可省：`@ValidateIf(v => v !== undefined)` 与 `@IsString()` 两条 |
    | `color` | 可省：`@ValidateIf(v => v !== undefined)` 与 `@IsString()` 两条 |
    | `revision` | **必填项**：`@IsInt()` 与 `@Min(0)` 两条 |

    **两个可选字段都不给，并不构成形状错误**：那一格归服务层（三个标签字段一个都不给时，
    由服务层回 400）。此处只判"给出的是不是字符串"。

    ⚠️ `null` **不能当"没给"**：`@ValidateIf(v => v !== undefined)` 会对 `null` 取真，
    于是 `@IsString()` 会判它不合格。若写成 `payload.get(...) is not None`，
    `{"name": null}` 就会被当成"没给"放过，而那一格在现有行为是 400——**后果也是实打实的**：
    一个只想改颜色的请求会连带把名字清成空。所以判的是**键在不在**。
    """
    if not isinstance(payload, dict):
        # 这条 DTO 上**唯一必填**的字段就是 `revision`（另两个都带 `@ValidateIf`），
        # 所以"body 根本不是对象"报的是它——报一个不存在的必填字段会把客户端引错方向。
        return None, TAG_REVISION_MUST_BE_NON_NEGATIVE_INTEGER_MESSAGE
    revision = _tag_revision(payload)
    if revision is None:
        return None, TAG_REVISION_MUST_BE_NON_NEGATIVE_INTEGER_MESSAGE
    fields: dict[str, Any] = {"revision": revision, "name": None, "color": None}
    if "name" in payload:
        if not isinstance(payload["name"], str):
            return None, CANVAS_TAG_NAME_MUST_BE_STRING_MESSAGE
        fields["name"] = payload["name"]
    if "color" in payload:
        if not isinstance(payload["color"], str):
            return None, CANVAS_TAG_COLOR_MUST_BE_STRING_MESSAGE
        fields["color"] = payload["color"]
    return fields, ""


def _extract_reorder_tags_request(payload: Any) -> tuple[dict[str, Any] | None, str]:
    """`PUT api/canvas/tags/order` 请求里的两个字段。

    | 字段名 | 判定 |
    |---|---|
    | `tagIds` | **必填项**：`@IsArray()` 与 `@IsString({each:true})` 两条——**没有** `@ArrayMinSize` |
    | `revision` | **必填项**：`@IsInt()` 与 `@Min(0)` 两条 |

    ⚠️ **空表在这一层被放行**（与 `nodeIds` 那条刻意不同：那个 DTO 上带着
    `@ArrayMinSize(1)`，`[]` 在管道里就被去掉了）。`tagIds: []` 仍会一路走到服务层，
    在服务层吃那句"必须包含当前每一条、且恰好一次"的 400——两格状态码虽同、**缘由不同**
    （一个是"少传了"，一个是"结构不对"），客户端要的信息落在后一句里。
    """
    if not isinstance(payload, dict):
        return None, TAG_IDS_MUST_BE_STRING_ARRAY_MESSAGE
    tag_ids = payload.get("tagIds")
    if not isinstance(tag_ids, list) or not all(
        isinstance(tag_id, str) for tag_id in tag_ids
    ):
        return None, TAG_IDS_MUST_BE_STRING_ARRAY_MESSAGE
    revision = _tag_revision(payload)
    if revision is None:
        return None, TAG_REVISION_MUST_BE_NON_NEGATIVE_INTEGER_MESSAGE
    return {"tagIds": tag_ids, "revision": revision}, ""


def _extract_delete_tag_request(payload: Any) -> tuple[dict[str, Any] | None, str]:
    """`DELETE api/canvas/tags/:id` 请求里的一个字段。

    | 字段名 | 判定 |
    |---|---|
    | `revision` | **必填项**：`@IsInt()` 与 `@Min(0)` 两条 |

    与另外三条标签写路由共用同一个形状闸（`_tag_revision`）。此处没有第二个字段——
    标签的 id 落在**路径**上，不在 body 里。
    """
    if not isinstance(payload, dict):
        return None, TAG_REVISION_MUST_BE_NON_NEGATIVE_INTEGER_MESSAGE
    revision = _tag_revision(payload)
    if revision is None:
        return None, TAG_REVISION_MUST_BE_NON_NEGATIVE_INTEGER_MESSAGE
    return {"revision": revision}, ""


def _extract_ungroup_request(payload: Any) -> tuple[dict[str, Any] | None, str]:
    """`ungroup` 请求里的一个字段（`UngroupDto`）。

    `groupId`：`@IsString()` 与 `@IsNotEmpty()` 两条——**必填且非空**。
    """
    if not isinstance(payload, dict):
        return None, UNGROUP_GROUP_ID_REQUIRED_MESSAGE
    group_id = payload.get("groupId")
    if not isinstance(group_id, str) or group_id == "":
        return None, UNGROUP_GROUP_ID_REQUIRED_MESSAGE
    return {"groupId": group_id}, ""


def _ungroup_incomplete_body(error: Any) -> dict[str, Any]:
    """解组缺位置时那条 400 的**结构化**响应体。


    `recoveryHint` 有两种取法：

    - **存在可用模式** → 指明调用方该切到哪一个模式（`JSON.stringify(availableModes)`）；
    - **一个模式都不存在** → 这属于数据损坏，让用户拖一下那个组，好让渲染端把位置写进
      `canvas.json`。

    Why 用 `separators=(",", ":")`：`JSON.stringify(["a","b"])` 产生的是**紧凑** JSON，
    而 Python `json.dumps` 默认会在逗号后补空格——那句话要出网，须逐字对齐。
    """
    available_modes = list(error.available_modes)
    if available_modes:
        rendered = json.dumps(available_modes, separators=(",", ":"))
        recovery_hint = (
            "This group has a position under another mode; switch the canvas to one of: "
            f"{rendered} — invoke `canvas_set_mode` or let the user switch "
            "— then try again."
        )
    else:
        recovery_hint = (
            "No mode records a position for this group (the data is corrupt). "
            "Ask the user to drag or click the group once; the renderer then writes a "
            "position into canvas.json; then retry."
        )
    return {
        "code": error.code,
        "mode": error.mode,
        "missingNodeIds": error.missing_node_ids,
        "availableModes": available_modes,
        "message": (
            f"Cannot ungroup {error.group_id}: group lacks {error.mode} position. "
            f"{recovery_hint}"
        ),
    }


def _extract_group_nodes_request(payload: Any) -> tuple[dict[str, Any] | None, str]:
    """`group` 请求里的三个字段（`GroupNodesDto`）。

    | 字段名 | 判定 |
    |---|---|
    | `nodeIds` | **必填项**：`@IsArray()`、`@ArrayMinSize(2)`、`@IsString({each:true})` 三件 |
    | `label` | 可省：`@IsOptional()`、`@IsString()`、`@Transform(normalizeGroupLabel)` 三件 |
    | `layout` | 可省：`@IsOptional()` 与 `@IsIn(GROUP_LAYOUT_KINDS)`——只认 `grid` / `vertical` |

    ⚠️ **`@Transform` 属于转换、不是校验**（T4b 的教训）：`label` 会先过一遍
    `normalizeGroupLabel`、再进 `@IsString()`，而前者的第一句就是
    `if (typeof value !== "string") return value;`——遇到非字符串**会原样穿过转换**，
    之后才被 `@IsString()` 拒。因此"先转换、再判类型"这个次序本身即契约：若换成
    "先判类型再归一化"，非字符串那一格结果恰好相同，而归一化的三格（trim、空串变
    "没有"、超长截断）会整片丢失——它们全都发生在"已经是字符串"之后。
    上限数的是 **UTF-16 码元**（即那个 `.length`）。

    ⚠️ `@ArrayMinSize(2)` 使服务里"少于两个 id 早退"那一格**从路由走不到**
    ——与 `focus` 的空表早退同一处置：服务层的真实行为保留，
    形状闸照 DTO 挡，不自行发明。

    ⚠️ 未知字段**不予放行**：`DTO_ROUTE_GROUP` 那道闸接在 `_extract_*` **之前**
    （现有行为先 `whitelist` 再做原样段校验，）。在现有行为下
    `forbidNonWhitelisted: true` 在这条路由上**确实生效**
    （因为 `@Body()` 是 `GroupNodesDto`）——此前那句"边界级既定取舍"已被推翻，
    放行才是分叉。
    """
    if not isinstance(payload, dict):
        return None, GROUP_NODE_IDS_REQUIRED_MESSAGE

    node_ids = payload.get("nodeIds")
    if not isinstance(node_ids, list) or len(node_ids) < GROUP_MIN_NODE_IDS:
        return None, GROUP_NODE_IDS_REQUIRED_MESSAGE
    if not all(isinstance(node_id, str) for node_id in node_ids):
        return None, GROUP_NODE_IDS_REQUIRED_MESSAGE

    fields: dict[str, Any] = {"nodeIds": node_ids, "label": None, "layout": None}
    label = payload.get("label")
    # `null` 与缺键一样当"没给"：`@IsOptional()` 对两者一视同仁（`value === null ||
    # value === undefined` 就跳过校验），所以 `label: null` 不是错误。
    if label is not None:
        if not isinstance(label, str):
            return None, GROUP_LABEL_MUST_BE_STRING_MESSAGE
        # 转换的产物：`None` 表示"归一化之后就是没有"（空串或全空白）。
        fields["label"] = normalize_group_label(label)
    layout = payload.get("layout")
    if layout is not None:
        if layout not in GROUP_LAYOUT_KINDS:
            return None, GROUP_LAYOUT_INVALID_MESSAGE
        fields["layout"] = layout
    return fields, ""


def _group_refused_body(error: Any) -> dict[str, Any]:
    """分组缺位置时那条 400 的**结构化**响应体。


    Why 不经过 `map_error_to_http`：那个映射会把几个字段压成一句 `message`，而
    `code`、`mode`、`missingNodeIds` 恰恰是客户端判断"稍后重试"还是"切换模式"的
    输入（与 `ungroup` 那条同一处置）。

    键序按 JS 对象字面量排：`skippedNodes` 位于 `missingNodeIds` 与 `message` 之间，
    并且**只在非空时才出现**（`...skipFields` 的定义在 ）。

    ⚠️ 文案里的 `\\u2014` 是 **em dash**（并非连字符），`~1s` 那一处也一样
    ——出网文案要逐字对齐。
    """
    body: dict[str, Any] = {
        "code": error.code,
        "mode": error.mode,
        "missingNodeIds": error.missing_node_ids,
    }
    if error.skipped_nodes:
        body["skippedNodes"] = error.skipped_nodes
    body["message"] = (
        f"Cannot group nodes: {len(error.missing_node_ids)} participant(s) lack "
        f"{error.mode} positions. The renderer hasn't yet flushed layout for these "
        "nodes — wait briefly (the renderer flushes about 1s after any interaction from the user) "
        "then retry; alternatively ask the user to drag any one node or switch canvas modes one time so that "
        "the missing positions get persisted."
    )
    return body


def _extract_anchored_edit(
    raw_edit: Any, *, exact_must_be_non_empty: bool
) -> tuple[dict[str, Any] | None, str]:
    """锚点编辑单条的判据（涉及 `AnchoredDocumentTextEditDto` 与
    `RevertAnchoredTextEditDto` 两张 DTO）

    两张 DTO **只差一处**：apply 那份的 `exact` 带 `@IsNotEmpty`，revert 那份不带。
    这个差别是**必要的**——revert 需要用空 `exact` 做"插入式回溯"（原编辑把文字删掉了），
    apply 用不着。**别顺手把两边统一**（定案时已点名：看着像疏漏，其实必要）。

    两个数字字段都带 `@Type(() => Number)`（属于**转换**，不是校验）——所以 `"0"` 得先变成 `0`
    再下传，否则算法里的 `occurrence + 1` 会当场抛 TypeError。

    ⚠️ **`targetIndex` / `occurrence` 若缺席，**此处不写入这两个键**——**缺键 ≠ null**
    在本项目里是硬约定（见 `models.py` 模块头），落到**这一族**上它还会左右行为：

    | 输入形态 | 服务层看到的东西 | `select_occurrence` | `build_revert_anchor_ladder` |
    |---|---|---|---|
    | 该键缺席 | JS `undefined`（本仓的**键缺席**） | 候选多处 → `ambiguous` | 第 4 级**不会生成** |
    | `"occurrence": null` | JS `null`（本仓的 `None`） | 候选多处 → **`not_found`** | 第 4 级**会生成** |

    显式 `null` 能到达服务层，这一点经过核实、并非推测：`@IsOptional()` 对
    `null` 与 `undefined` 一律跳过校验，而 `@Type(() => Number)` 的转换实现里写着
    `if (value === null || value === undefined) return value;`
    （版本 0.5.1 的类型转换器 `TransformOperationExecutor.transform`）——
    **原样返回，不会变成 `NaN`**。因此 `null` 属于合法入参、须按 `null` 处理。
    """
    if not isinstance(raw_edit, dict):
        return None, ANCHORED_EDIT_INVALID_MESSAGE

    annotation_id = raw_edit.get("annotationId")
    if not isinstance(annotation_id, str) or annotation_id == "":
        return None, ANCHORED_EDIT_INVALID_MESSAGE

    exact = raw_edit.get("exact")
    if not isinstance(exact, str) or (exact_must_be_non_empty and exact == ""):
        return None, ANCHORED_EDIT_INVALID_MESSAGE

    replacement = raw_edit.get("replacement")
    if not isinstance(replacement, str):
        return None, ANCHORED_EDIT_INVALID_MESSAGE

    for field in ("prefix", "suffix"):
        value = raw_edit.get(field)
        if value is not None and not isinstance(value, str):
            return None, ANCHORED_EDIT_INVALID_MESSAGE

    numbers: dict[str, Any] = {}
    for field in ("targetIndex", "occurrence"):
        if field not in raw_edit:
            # **缺席 = JS 的 `undefined`**：键不写进产出（不是写一个 None）。
            # 下游靠 `edit.get(field, UNDEFINED)` 把这一格与显式 null 分开。
            continue
        value = raw_edit[field]
        if value is None:
            # 显式 `null`：`@IsOptional()` 跳过校验、`@Type(() => Number)` 原样返回，
            # 所以它照原样下去——**不是"当没给"**。
            numbers[field] = None
            continue
        number = _js_number(value)
        if number is None or not number.is_integer() or number < 0:
            return None, ANCHORED_EDIT_INVALID_MESSAGE
        numbers[field] = int(number)

    edit: dict[str, Any] = {"annotationId": annotation_id}
    if "targetIndex" in numbers:
        edit["targetIndex"] = numbers["targetIndex"]
    edit["exact"] = exact
    edit["prefix"] = raw_edit.get("prefix")
    edit["suffix"] = raw_edit.get("suffix")
    if "occurrence" in numbers:
        edit["occurrence"] = numbers["occurrence"]
    edit["replacement"] = replacement
    return edit, ""


def _extract_anchored_edits(
    raw_edits: Any, *, exact_must_be_non_empty: bool
) -> tuple[list[dict[str, Any]] | None, str]:
    """`edits` 这一格：先 `@IsArray()`，随后 `@ArrayMinSize(1)` 与 `@ArrayMaxSize(100)`，最后 `@ValidateNested({each:true})` 逐项校验

    两份外层 DTO 共用的都是这一串（apply、revert ）。
    """
    if not isinstance(raw_edits, list):
        return None, ANCHORED_EDITS_REQUIRED_MESSAGE
    if not EDITS_MIN_COUNT <= len(raw_edits) <= EDITS_MAX_COUNT:
        return None, ANCHORED_EDITS_REQUIRED_MESSAGE
    edits: list[dict[str, Any]] = []
    for raw_edit in raw_edits:
        edit, message = _extract_anchored_edit(
            raw_edit, exact_must_be_non_empty=exact_must_be_non_empty
        )
        if edit is None:
            return None, message
        edits.append(edit)
    return edits, ""


def _extract_apply_edits_request(payload: Any) -> tuple[dict[str, Any] | None, str]:
    """`text-node/apply-edits` 的五个字段；不合契约时回 `(None, 消息)`（调用方以 400 回应）。

    控制器里一行判据都没有、纯粹转发，完全依赖
    `ApplyDocumentTextEditsDto` 与全局 `ValidationPipe`。

    | 字段名 | 判定 |
    |---|---|
    | `requestId` | 可省：`@IsString()` 与 `@IsNotEmpty()`（给了就不能是空串） |
    | `editSessionId` | 可省字符串 |
    | `nodeId` | **必填且非空** |
    | `expectedContentHash` | **必填且非空**（CAS 令牌） |
    | `edits` | **必填项**：1..100 条，逐条经 `_extract_anchored_edit`（`exact` **非空**） |
    """
    if not isinstance(payload, dict):
        return None, APPLY_NODE_ID_REQUIRED_MESSAGE

    for field in ("nodeId", "expectedContentHash"):
        value = payload.get(field)
        if not isinstance(value, str) or value == "":
            return None, APPLY_NODE_ID_REQUIRED_MESSAGE

    request_id = payload.get("requestId")
    if request_id is not None and (not isinstance(request_id, str) or request_id == ""):
        return None, APPLY_NODE_ID_REQUIRED_MESSAGE

    edit_session_id = payload.get("editSessionId")
    if edit_session_id is not None and not isinstance(edit_session_id, str):
        return None, APPLY_NODE_ID_REQUIRED_MESSAGE

    edits, message = _extract_anchored_edits(
        payload.get("edits"), exact_must_be_non_empty=True
    )
    if edits is None:
        return None, message

    return (
        {
            "requestId": request_id,
            "editSessionId": edit_session_id,
            "nodeId": payload.get("nodeId"),
            "expectedContentHash": payload.get("expectedContentHash"),
            "edits": edits,
        },
        "",
    )


def _extract_revert_edits_request(payload: Any) -> tuple[dict[str, Any] | None, str]:
    """`text-node/revert-edits` 的两个字段；不合契约时回 `(None, 消息)`（调用方以 400 回应）。

    控制器那一层**没有一行判据**（纯粹转发），完全靠
    `RevertDocumentTextEditsDto` 与全局 `ValidationPipe`。

    | 字段名 | 判定 |
    |---|---|
    | `nodeId` | **必填且非空字符串** |
    | `edits` | **必填项**：`1 ≤ len ≤ 100`，每项须为对象 |
    | `edits[].annotationId` | 必填字符串（`@IsString()` 与 `@IsNotEmpty()`） |
    | `edits[].targetIndex` | 可省：`@Type(() => Number)` 与 `@IsInt()`、`@Min(0)` |
    | `edits[].exact` | 必填字符串，**空串也收**（这是与 apply 那份的唯一差别） |
    | `edits[].prefix` / `suffix` | 可省字符串 |
    | `edits[].occurrence` | 可省：`@Type(() => Number)` 转换后按 `@IsInt()` 与 `@Min(0)` 判 |
    | `edits[].replacement` | 必填字符串（**允许空串**，即删除） |

    两个数字字段都带 `@Type(() => Number)`（先转换、后校验），
    所以 `"3"` 这类数字字符串会被**先转成数**再过 `@IsInt()`——走 `_js_number` 的同一条路。

    编辑对象**原样下传**（保持驼峰）：`results` 与 `applied` 会把它们交回客户端
    （与资产行、节点 `data` 同一条判据）。
    """
    if not isinstance(payload, dict):
        return None, REVERT_NODE_ID_REQUIRED_MESSAGE

    node_id = payload.get("nodeId")
    if not isinstance(node_id, str) or node_id == "":
        return None, REVERT_NODE_ID_REQUIRED_MESSAGE

    edits, message = _extract_anchored_edits(
        payload.get("edits"), exact_must_be_non_empty=False
    )
    if edits is None:
        return None, message

    return {"nodeId": node_id, "edits": edits}, ""


def _is_table_columns(value: Any) -> bool:
    """`columns` 这一项的判据（`TableColumnInputDto`）。"""
    if not isinstance(value, list):
        return False
    for column in value:
        if not isinstance(column, dict):
            return False
        title = column.get("title")
        # `@IsString() @IsNotEmpty()`——判长度，`"   "` 放行（`isNotEmpty` 就是 `!== ""`）。
        if not isinstance(title, str) or title == "":
            return False
        declared_type = column.get("type")
        if declared_type is not None and declared_type not in TABLE_FIELD_TYPES:
            return False
        width = column.get("width")
        if width is not None:
            number = _js_number(width)
            if number is None or not number.is_integer():
                return False
            if not TABLE_COLUMN_MIN_WIDTH <= number <= TABLE_COLUMN_MAX_WIDTH:
                return False
        # `visible` **不判**：现有行为那一格只有 `@IsOptional()`。
    return True


def _is_table_rows(value: Any) -> bool:
    """`rows` 这一项的判据（`TableRowInputDto`）。

    `cells` 是**必填**（那一格不带 `@IsOptional()`），不过**元素没有类型约束**
    ——`cells: [1, {}]` 在 DTO 校验器 那边照样合法。
    """
    if not isinstance(value, list):
        return False
    for row in value:
        if not isinstance(row, dict) or not isinstance(row.get("cells"), list):
            return False
    return True


def _is_table_filter(value: Any) -> bool:
    """`filter` 这一项（连同嵌套条件）的判据。"""
    if not isinstance(value, dict):
        return False
    if value.get("match") not in FILTER_MATCH_MODES:
        return False
    conditions = value.get("conditions")
    if not isinstance(conditions, list):
        return False
    for condition in conditions:
        if not isinstance(condition, dict):
            return False
        index = condition.get("columnIndex")
        # `@Type(() => Number) @IsInt() @Min(0)`——先转再判整数。
        number = _js_number(index)
        if number is None or not number.is_integer() or number < 0:
            return False
        if condition.get("op") not in FILTER_OPS:
            return False
        # `value` **不判**：现有行为那一格只有 `@IsOptional()`。
    return True


def _declared_body_size_exceeds_limit(
    content_length: str | None, limit: int | None = None
) -> bool:
    """判断 `content-length` 是否越过上限。头缺失 / 值读不出 → 按"未超"处理。

    Why 只看**确定**的信息：这一层要做的是"不读 body、直接回 413"，因此判断必须便宜、不产生副作用。
    头缺失（分块传输）或头不合法时此处放行，交给 `_read_body_within_limit`
    在读取阶段兜底——上限并不会因此失效（那正是"只看头判断"会漏掉的一格）。

    Why `limit` 是可选参、且默认读模块名：`/api/canvas` 的头闸与读闸必须**同源**
    （两边都取自 `MAX_REQUEST_BODY_BYTES`——测试钉的就是这件事）；挂载表里其他路径有
    各自的数（见 `_body_parser_mounts`），由中间件查表后传进来，不共用这个默认值。

    Why `int()` 也必须兜：`"9" * 5000` 每个字符都是数字（`isdigit()` 返回真），但 `int()` 一旦超过
    4300 位就抛 `ValueError`（CPython 的 `int_max_str_digits`）——漏掉这一层即一次
    500。真实 HTTP 栈里协议层会先拒掉此类头，但 ASGI 直连可以构造出来。
    （`_parse_revision` **不再**有这一格：它走 `_js_number` → `float()`，长数字串只会
    变成 `inf`，随后被 `is_integer()` / 安全整数判挡掉——那条路已无抛点。）
    """
    if content_length is None or not content_length.isdigit():
        return False
    try:
        declared = int(content_length)
    except ValueError:
        return False
    if limit is None:
        limit = MAX_REQUEST_BODY_BYTES
    return declared > limit


async def _read_body_within_limit(request: Request) -> bytes | None:
    """读完整 body；越过上限时回 None（调用方以 413 回应）。

    Why 逐块累加，而非直接 `await request.body()` 整段读入：`content-length` 头**可以缺席**
    （分块传输）。只按头判断的实现在分块请求面前完全不设防——body 会被整个读进内存，而那
    正是这条上限要挡的情形。
    """
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_REQUEST_BODY_BYTES:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


# ── 解析器挂载表─────────────────
#
# Why 这张表存在：body 上限**不是全局一把尺**——启动期按路径挂载了
# 一串解析器，各自只认各自的 content-type，最后垫一个无参 JSON/urlencoded 解析
# （默认同 100KB）。
# `multipart/form-data` **不被任何 json/raw 解析器认领**——那一层对它完全不设限，
# 上限由各路由自己管（import 200MB、blobs 200MB、FilesModule 上传 500MB ）。
#
# Why 头闸消费它、读闸不消费：请求体限额是两半的——
#   ① header 半：`limit !== null && length !== null && length > limit` 就地拒
#；
#   ② 读取半：边收边数 `received > limit`——分块传输在这里
#      逃不掉，并不是"只看头"。
# 我们的对应物：这张表 + `_declared_body_size_exceeds_limit` 是 ①；各路由自己的
# `_read_body_within_limit` 系（canvas 16MB / 资产中心 100KB / tags-batch 1MB /
# files-content 256MB / 上传 500MB……）是 ②，口径各自带着，互不代管。
_FILES_CONTENT_JSON_LIMIT_BYTES: Final = 256 * 1024 * 1024  #
_CANVAS_TAG_BATCH_JSON_LIMIT_BYTES: Final = 1024 * 1024  #
_LOGS_UPLOAD_JSON_LIMIT_BYTES: Final = 50 * 1024 * 1024  # （"50mb"）
_ARCHIVE_IMPORT_JSON_LIMIT_BYTES: Final = 256 * 1024 * 1024  #
_IMAGE_EDIT_JSON_LIMIT_BYTES: Final = 256 * 1024 * 1024  #
_HEIC_PREVIEW_RAW_LIMIT_BYTES: Final = 64 * 1024 * 1024  # （"64mb"）
_BROWSER_AUTOMATION_JSON_LIMIT_BYTES: Final = 1024 * 1024  # （"1mb"）
_COMFYUI_WORKFLOWS_JSON_LIMIT_BYTES: Final = 16 * 1024 * 1024  # （"16mb"）
_GENERATE_JSON_LIMIT_BYTES: Final = 16 * 1024 * 1024  # （"16mb"）
_COMFYUI_DESIGN_PROXY_ROUTE: Final = "/api/internal/comfyui/design"  #
_COMFYUI_DESIGN_JSON_LIMIT_BYTES: Final = 256 * 1024 * 1024  #
_CONNECTORS_MCP_JSON_LIMIT_BYTES: Final = 2 * 1024 * 1024  # （"2mb"）
# 无参 JSON / urlencoded 解析的默认 limit。
_DEFAULT_JSON_BODY_LIMIT_BYTES: Final = 102400

_JSON_MEDIA_TYPE: Final = "application/json"
_URLENCODED_MEDIA_TYPE: Final = "application/x-www-form-urlencoded"

# content-type 先剥参数（：`indexOf(";")` 切一刀 + `.trim()` +
# 小写），media-typer 的 `TYPE_REGEXP`再把门——两道一起 =
# 「长得像合法 `type/subtype` 才算数」。没有头 / 长得不合法 ⇒ 没有任何 parser
# 认领 ⇒ 这一层不设限（与现有行为 `normalizeType` 回 `null` 同一种结果）。
_MEDIA_TYPE_RE: Final = re.compile(
    r"^[a-z0-9][a-z0-9!#$&^_-]{0,126}/[a-z0-9][a-z0-9!#$&^_.+-]{0,126}$"
)


def _normalize_media_type(content_type: str | None) -> str | None:
    """把 content-type 头归一成小写、剥掉参数后的 `type/subtype`；缺头或不合法时回 `None`。"""
    if not content_type:
        return None
    # `header.slice(0, index).trim()`——对应的是 JS 的 `trim()`，
    # 所以用 `trim_text` 不是 `str.strip()`：U+FEFF（ZWNBSP）前缀现有行为会被
    # trim 掉（JS trim 去 ZWNBSP）、`str.strip()` 不去；U+0085 反方向同理。
    media_type = trim_text(content_type.split(";", 1)[0]).lower()
    if _MEDIA_TYPE_RE.fullmatch(media_type) is None:
        return None
    return media_type


def _body_parser_mounts() -> tuple[tuple[str, str, int | None], ...]:
    """启动期使用的挂载表。

    ★ 全表里唯一的本仓新增格：`/api/edit/text-edit`（现有行为没有这条路）——
    它收整图 data URI，若落进垫底的默认 100KB，头闸就会 413，故沿用图片编辑族的限；
    读闸（`media_edit._payload_limit_bytes`）同样查本表，头、读两闸同源。

    每项由三部分构成：(路径前缀, 解析器可认的 content-type 媒体族, limit)。`limit=None` 充当
    「与 `MAX_REQUEST_BODY_BYTES` 同源」的那枚哨兵——仅 `/api/canvas` 使用：那一条的
    头闸与读闸必须同来源（tests/server/test_app.py 里 monkeypatch 的两条钉的
    正是此事）；其余挂载不受这条约束，数都各自写死。

    ⚠️ 角色门：`/api/internal/comfyui/design` 仅在
    `STARDUST_GATEWAY_ROLE !== "workspace"` 时挂载——启动期判一次，本仓同样
    在 `create_app` 里调本函数判一次；env 未设也照样挂（未设不等于 "workspace"）。
    """
    mounts: list[tuple[str, str, int | None]] = [
        ("/api/files/content", "json", _FILES_CONTENT_JSON_LIMIT_BYTES),  #
        ("/api/assets/tags/batch", "json", _CANVAS_TAG_BATCH_JSON_LIMIT_BYTES),  #
        ("/api/assets/tags/mutations/batch", "json", _CANVAS_TAG_BATCH_JSON_LIMIT_BYTES),  #
        ("/api/logs/upload", "json", _LOGS_UPLOAD_JSON_LIMIT_BYTES),  #
        ("/api/projects/archive/import", "json", _ARCHIVE_IMPORT_JSON_LIMIT_BYTES),  #
        ("/api/edit/move-object", "json", _IMAGE_EDIT_JSON_LIMIT_BYTES),  #
        ("/api/edit/erase", "json", _IMAGE_EDIT_JSON_LIMIT_BYTES),  #
        ("/api/edit/redraw", "json", _IMAGE_EDIT_JSON_LIMIT_BYTES),  #
        ("/api/edit/outpaint", "json", _IMAGE_EDIT_JSON_LIMIT_BYTES),  #
        # ★ 本仓新增口（现有行为无此条，故无对应引用）——收整图 data URI，
        # 与图片编辑族同限；读闸（`media_edit._payload_limit_bytes`）读本表 ⇒ 头/读两闸同源。
        ("/api/edit/text-edit", "json", _IMAGE_EDIT_JSON_LIMIT_BYTES),
        ("/api/media/heic-preview", "raw", _HEIC_PREVIEW_RAW_LIMIT_BYTES),  #
        ("/api/canvas", "json", None),  # （= MAX_REQUEST_BODY_BYTES，见 docstring）
        ("/api/browser/automation", "json", _BROWSER_AUTOMATION_JSON_LIMIT_BYTES),  #
        ("/api/comfyui/workflows", "json", _COMFYUI_WORKFLOWS_JSON_LIMIT_BYTES),  #
        ("/api/generate", "json", _GENERATE_JSON_LIMIT_BYTES),  #
    ]
    if os.environ.get("STARDUST_GATEWAY_ROLE") != "workspace":  #
        mounts.append(
            (_COMFYUI_DESIGN_PROXY_ROUTE, "json", _COMFYUI_DESIGN_JSON_LIMIT_BYTES)
        )
    mounts.append(("/api/connectors/mcp", "json", _CONNECTORS_MCP_JSON_LIMIT_BYTES))  #
    return tuple(mounts)


def _mount_path_matches(request_path: str, mount_prefix: str) -> bool:
    """依据段边界来匹配路径前缀。

    `/api/canvas` 可以命中 `/api/canvas`、`/api/canvas/` 与 `/api/canvas/nodes`；
    **命中不了** `/api/canvasx`（因为段还没结束）。
    """
    path_folded = request_path.lower()
    prefix_folded = mount_prefix.lower()
    return path_folded == prefix_folded or path_folded.startswith(prefix_folded + "/")


def _effective_parser_limit(
    request_path: str,
    content_type: str | None,
    mounts: tuple[tuple[str, str, int | None], ...] | None = None,
) -> int | None:
    """(路径, content-type) → 首个接手解析器的 limit；`None` 表示这一层不设限。

    Why 首个匹配即止：解析器按注册顺序跑，第一个「路径前缀与 content-type 都认」
    的会把 body 读走，后面的见 `req._body` 即让路（每个请求体只解析一次，靠跳过位）。json 的
    `type` 仅认 `application/json`（类型匹配要求两半**全等**——不存在
    `+json` 后缀魔法）；raw 的 `type: "*/*"` 则任何合法媒体类型都认。
    未被任何专用挂载认领的，落全局 JSON/urlencoded 解析的 100KB 默认值；
    连它们都不认（multipart / text/plain / 没有头）⇒ `None` ⇒ 交给路由层各自
    的口径（各路由自己的读闸，上传族按自己的文件上限）。
    """
    media_type = _normalize_media_type(content_type)
    if media_type is None:
        return None
    if mounts is None:
        mounts = _body_parser_mounts()
    for prefix, kind, limit in mounts:
        if not _mount_path_matches(request_path, prefix):
            continue
        if kind == "raw" or media_type == _JSON_MEDIA_TYPE:
            return MAX_REQUEST_BODY_BYTES if limit is None else limit
    if media_type in (_JSON_MEDIA_TYPE, _URLENCODED_MEDIA_TYPE):
        return _DEFAULT_JSON_BODY_LIMIT_BYTES
    return None


# JS `Number.isSafeInteger` 的上界（2**53 - 1）。现有行为拿它兜"读得出来、但没法安全参与
# 比较"的数。Python 的 int 没有上界，所以这一条必须**显式**补上——
# 不补的话，一个 2**53 的序号会被记成水位，把此后所有真实序号都挡在门外。
MAX_SAFE_INTEGER = 2**53 - 1


def _parse_revision(header_value: str | None) -> int | None:
    """写入序列号：头缺失或读不出时，一律当作"没有序号"（放行）。

    Why 不拒绝：序号只承担去重职责（`revision ≤ 已持久化 / 已见过` → 忽略本次写），并非
    准入条件——按约定缺序号一律放行，好让内部写者（agent / MCP）的保存不被挡掉
    （详见 `CanvasWriterFenceState.admit` 里的 Why）。若头读不出就拒绝，一个头被写坏的
    客户端将再也存不了画布，而它其实并未过期。跨进程的真正保险由身份栅栏承担（部署安排），
    不是这个头。

    Why 只有**正的安全整数**才会被认作"给了序号"：延续现有行为 `parsePositiveInteger2`
    ——
    这个函数**绝不会返回 0 或负数**，所以 `0` 在这个位置上的含义就是"没给序号"。
    收下 `0` 的后果并非"多存了一次"；真正的坑是**这次保存会被静默丢掉**：`admit` 的首条判据
    是 `revision <= highestPersisted`，而水位初值恰好是 0。
    """
    text = _js_number_text(header_value)
    if not text:
        # `!value?.trim()`：缺失与"全是空白"是同一格——而那处 trim 是 JS 的
        #。`"\ufeff12"` 现有行为 `Number` 得 12 → **收下**；`strip()` 判成没给
        # → 这次保存被静默丢掉。反向 `"\u008512"` 现有行为是 NaN（`int()` 自己会跳过 NEL）
        # → 当没给；`_js_number_text` 的残留判兜住这一半。
        return None
    # `const parsed = Number(value)`——**不能写成 `int(text)`**。
    # `Number()` 与 `int()` 在**两个方向**上都不重合（下面这张表是**真跑**出来的：
    # 把  /  两个函数体原样抠出来喂 Node，
    # 再让本函数吃同一张输入表逐例 diff；命令与时刻见
    # `tests/server/test_app.py::test_写序号按_Number_口径_非十进制与指数与下划线`）：
    #
    # | 输入 | 现有行为 `Number()` | 早期 `int()` 口径 | 线上 |
    # |---|---|---|---|
    # | `"1e3"` / `"1E3"` | `1000` | **读不出来 → 当没给** | 序号被**静默丢掉** |
    # | `"0x1F"` / `"0b10"` / `"0o17"` | `31` / `2` / `15` | 同上 | 同上 |
    # | `"1."` | `1` | 同上 | 同上 |
    # | `"1_0"` / `"1_000"` | **`NaN` → 当没给** | `10` / `1000` | **收下一个现有行为不认的序号**，水位被推高 |
    #
    # 后两行是**反方向**：`int()` 收 PEP 515 的下划线，而 `Number()` 是 `NaN`。
    # 同一格在启动闸那边后果更重（被当成"半配"→ 拒绝启动），见
    # `_assert_workspace_identity_lifetime_configured`。
    #
    # Why 借 `_js_number` 而不是在本函数再写一份：它与 `_js_number_text` 共用同一套
    # "JS 怎么跳空白"的口径（本文件前段那段注释点的就是这件事），两份实现
    # 漂开就是两个 `Number()`。
    number = _js_number(text)
    if number is None or not math.isfinite(number) or not number.is_integer():
        return None
    # `Number.isSafeInteger(parsed) && parsed > 0`。先收成 int 再比，
    # 是因为 `Number.isSafeInteger(-0)` 为**真**：本函数永远不该回 0 或负数（见上 Why）。
    parsed = int(number)
    if parsed <= 0 or parsed > MAX_SAFE_INTEGER:
        return None
    return parsed


@dataclass(frozen=True)
class CanvasWriterFence:
    """`parseCanvasWriterFence` 的返回形态：`{instanceId, generation, revision}`。

    三个键都在：`instanceId` / `generation` 是比对通过的身份，`revision` 交给服务层
    做序号去重（现有行为把整个 fence 对象传给 `replaceCanvas`，准入与 markPersisted
    都从它身上取 revision）。
    """

    instance_id: str
    generation: int
    revision: int


@dataclass(frozen=True)
class _ExpectedWriterIdentity:
    """环境变量所描述的期望写者身份（两个键都配齐时才存在）。"""

    instance_id: str
    generation: int


def _expected_writer_identity() -> _ExpectedWriterIdentity | None:
    raw_instance = os.environ.get(WORKSPACE_INSTANCE_ENV)
    expected_instance = trim_text(raw_instance) if raw_instance is not None else None
    expected_generation = _parse_revision(os.environ.get(WORKSPACE_GENERATION_ENV))
    if not expected_instance or expected_generation is None:
        return None
    return _ExpectedWriterIdentity(expected_instance, expected_generation)


def _parse_canvas_writer_fence(
    *,
    writer_instance: str | None,
    writer_generation: str | None,
    writer_revision: str | None,
) -> CanvasWriterFence | None:
    """写者身份栅栏。回 None 表示栅栏不在场（并非拒绝）。

    两个键的环境变量没配齐时整体静默跳过——把"env 没配"做成"一律 428"是这一格
    代价最大的错法。跳过期间序号头不单独生效：准入只在栅栏存在时发生。

    共两条拒绝：身份三键有缺 → 428 `CANVAS_WRITER_FENCE_REQUIRED`；
    与期望身份不一致 → 409 `WORKSPACE_IDENTITY_MISMATCH`。

    Why `instanceId` 走 `trim_text`、不走数字解析：它是纯字符串，只有 generation /
    revision 才走正整数解析。
    """
    expected = _expected_writer_identity()
    if expected is None:
        return None

    instance_id = trim_text(writer_instance) if writer_instance is not None else None
    generation = _parse_revision(writer_generation)
    revision = _parse_revision(writer_revision)
    if not instance_id or generation is None or revision is None:
        raise CanvasWriterFenceRequiredError()
    if instance_id != expected.instance_id or generation != expected.generation:
        raise WorkspaceIdentityMismatchError()
    return CanvasWriterFence(
        instance_id=instance_id, generation=generation, revision=revision
    )


class WorkspaceIdentityPartiallyConfiguredError(RuntimeError):
    """身份寿命**只配了一半** → 启动期即拒绝。

    Why 不继承 `CanvasError`：那一族的每个成员都携带 HTTP 状态码与业务码，且都抛在
    **请求内**（见 `canvas/errors.py` 的模块 docstring）。这一条却抛在**启动期**，
    此时一个请求都没进来、也永远不会出网——若混进同一族，会让人误以为它有 HTTP 出口。
    """

    def __init__(self) -> None:
        super().__init__(WORKSPACE_IDENTITY_PARTIAL_MESSAGE)


def _normalize_claim(value: str | None) -> str | None:
    """`normalizeClaim`：非字符串 → `undefined`；trim 之后为空 → `undefined`。


    Why 不能像早退分支那样只写 `trim_text(...)` 了事：那里把结果用于**真假判定**（空串
    同样走早退），此处的判据却是"**有没有回 `None`**"——`""` 与 `None` 在这一格是**两个意思**，
    两支都得先归一成同一个 `None`，下游才方便判。
    """
    if value is None:
        return None
    return trim_text(value) or None


def _assert_workspace_identity_lifetime_configured() -> None:
    """半配 → **拒绝启动**；两者都不配 → 放过（那意味着"栅栏整体关闭"，不属于错误）。

    现有行为：
    入参分别取自 `process.env[STARDUST_WORKSPACE_INSTANCE_ENV]` 与 `[..._GENERATION_ENV]`
    ，**没有默认值**。

    ★ 这一格里最容易写错的是 `hasLifetimeInput`：它问的是"这个 env **存不存在**"
    （`!== void 0`），而**不是**"值真不真"。部署平台上"先登记变量名、值稍后再填"是
    常见做法，因此 `STARDUST_WORKSPACE_INSTANCE_ID=`（空串）**穿过了**"没配"那一格、
    落进"半配"这一格——**网关起不来**。现有行为自己称此为 `refusing to start fail-open`：
    宁可起不来，也不要带着半个身份裸奔。
    若照 `or`（真假判定）来写，空串会被当成"没配"：**同一个环境，现有行为不启动、我们能启动**。

    Why 单独成一条、且放在**建 app 之前**：现有行为的判据位于中间件构造期（= 网关 bootstrap），
    不在请求路径上。同一个输入若出现在请求路径上（`parseCanvasWriterFence`）是**早退**
    ——两处判据不同、后果也不同，别合并成一处。
    """
    raw_instance = os.environ.get(WORKSPACE_INSTANCE_ENV)
    raw_generation = os.environ.get(WORKSPACE_GENERATION_ENV)
    # `os.environ.get` 的 `None` 对应 JS 的 `undefined`（键不在），空串对应空串。
    has_lifetime_input = raw_instance is not None or raw_generation is not None
    expected_instance = _normalize_claim(raw_instance)
    # generation 与栅栏用**同一个**解析：现有行为这两处分别是 `normalizeGeneration`
    # 与 `parsePositiveInteger2`，对字符串输入是同一个函数
    # ——"回 undefined"的条件都是"trim 后为空、或不是正的安全整数"。
    expected_generation = _parse_revision(raw_generation)
    if has_lifetime_input and (not expected_instance or expected_generation is None):
        raise WorkspaceIdentityPartiallyConfiguredError()


def _build_group_executor(app: FastAPI, service: Canvas) -> CanvasGroupExecutor:
    """挂在当前 app 上的那**唯一**一个群组执行器：真引擎 ＋ 真资产口 ＋ 真工作区根。

    Why 在建立 app 时就建、不再改懒建：懒建的那一版只带 `canvas_service`，引擎、资产、工作区这三处
    注入点全空 ⇒ 后台 dispatch 会逐节点以 "engine is not wired" 失败（`routers/generation.py` 的 `_group_executor` docstring
    里记过这一格）。执行器本身就是跨请求记忆（重入闸 `running`），
    每次请求都新建等于把重入闸清零——因此它必须是**单例**，与 `canvas_service` 占同一格。

    ★ 三个注入缝**均已接上**（本函数早前写着"不接这三件"，那句话已作废）：

    - `text_engine`：`HostAgentTextEngine`——**明确的未实现**（本仓不承担"让模型出文本"，
      那是上层应用的活），它恒回失败并把原因讲清楚（`engines/text_engine.py` 头注）；
      接上它之后，`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.dispatch_text_node` 那一处 raise 在 app 上已经走不到；
    - `canvas_references`：`CanvasReferencePaths` 包裹的是**路由所用的那一个**引用服务实例
      （`app.state.canvas_references_service`，先在这里建好挂上；路由懒建时会读到
      同一份——一个库只容得下一个 bundle）；
    - `read_file`：`WorkspaceFileReader`，与 `workspace_path` 共用**同一个** `safe_resolve`
      底座（越界仍会抛，见该模块头注）。

    ★ 生成账本也在此接上：引擎此前**只有读、没有写**
    （`canvas/generation_sweep.py` 只读那两个文件），所以孤儿清扫永远看不见正在跑的活。
    队列根**不在此处传死值**：`GenerationLedger` 默认沿用读侧那一个口子
    （`~/StardustCanvas`，`generation_sweep.default_generation_queue_root()`）——
    读写两侧认定同一个根，谁被写死谁就会与另一侧分家。

    ★ 客户端与工作流库同样吃 env 兜底（`COMFYUI_BASE_URL` / 工作流目录），其口径与
    `routers/asset_center.py` 的接线一致：不在此处传死值。
    """
    from canvas.asset_center.workspace_path import WorkspacePaths
    from canvas.event_bus import NullEventBus
    from canvas.generation_result_cache import GenerationResultCache
    from canvas.group_execution import CanvasGroupExecutor
    from engines.canvas_materializer import CanvasMaterializer
    from engines.canvas_reference_paths import CanvasReferencePaths
    from engines.comfyui_client import ComfyUIClient
    from engines.comfyui_engine import ComfyUIGenerateEngine
    from engines.generation_ledger import GenerationLedger
    from engines.text_engine import HostAgentTextEngine
    from engines.vault_assets import VaultAssets
    from engines.workflow_library import WorkflowLibrary
    from engines.workspace_file_reader import WorkspaceFileReader
    from server.routers.canvas_references import _references_service_for_app

    workspace_dir = service.workspace_dir
    # `safe_resolve` 的底座（`src/canvas/asset_center/workspace_path.py`）——**一个**实例两处用：
    # 执行器自己那一格（`compose_media_prompt`）与文本读口（它的下一跳）。
    workspace_path = WorkspacePaths(os.fspath(workspace_dir))
    generate_engine = ComfyUIGenerateEngine(
        library=WorkflowLibrary(),
        client=ComfyUIClient(),
        # ★ 落点根＝**工作区根**：产物必须落在工作区里，资产库才入得了册
        # （`enroll_asset` 只收工作区内的路径，~~`src/canvas/vault.py` 的 `Vault.enroll_asset`~~**`canvas/vault.py` 的 `Vault.enroll_asset`**，按符号名引用），
        # 回画布那一跳也才拿得到 POSIX 相对路径（`canvas_materializer.py`）。
        output_root=workspace_dir,
        materializer=CanvasMaterializer(vault=service.vault, canvas_service=service),
        # ★ 生成账本的两个落点：在途那份在工作区根下，队列表在队列根下
        # （缺省已与读侧对齐，见 docstring）。
        ledger=GenerationLedger(workspace_dir=workspace_dir),
    )
    # ★ 4-A 结果缓存（G-02 第 4 步-A）：A4 查询口的加速件，**跟着引擎走**。
    # Why 挂在引擎上而不是 `app.state`：它按工作区根算库路径
    # ⇒ 属于"跟着工作区走"
    # 的那一族；引擎每次换工作区都整个重建（`projects.switch_workspace` 会重建
    # 执行器），缓存跟着一起换 = 不会拿旧工作区的库服务新画布。库文件是**另一批库**
    # （这批表不在 14 份主库迁移里），懒开库——建 app 不落盘。
    generate_engine.result_cache = GenerationResultCache(workspace_dir)
    return CanvasGroupExecutor(
        canvas_service=service,
        generate_engine=generate_engine,
        # 文本节点那一格：本仓不做（现有行为挂的是真 LLM 调用，`src/canvas/group_execution.py` 的 `TextEngine`）
        # ——给的是**明确的未实现**，不是 `None`：`None` 会让执行器抛 "not wired"（执行器那一跳），
        # 那是一句"还没接"的假话。
        text_engine=HostAgentTextEngine(),
        # 资产读口：薄包一层 vault（`engines/vault_assets.py`），回原样的行。
        assets=VaultAssets(service.vault),
        # 工作区根：与 `routers/asset_center.py` 的生产接线同一形状（见上面那个局部变量）。
        workspace_path=workspace_path,
        # 引用口：包**路由那一个**实例（见 docstring 第三条）——另建一份就是第二个 bundle。
        canvas_references=CanvasReferencePaths(_references_service_for_app(app)),
        # 文本引用的读口：与上面 `workspace_path` 同一个底座。
        read_file=WorkspaceFileReader(workspace_path),
        # 本仓没有事件总线（账 247 已裁：出口走轮询）——给空实现，别给 `None` 让下游自己判。
        event_bus=NullEventBus(),
    )


async def _close_generation_http_client(executor: Any) -> None:
    """退场时关闭生成引擎自建的连接资源：httpx 客户端 ＋ **结果缓存库**。

    Why 需要这一跳：`httpx.AsyncClient` 持有连接池，进程活着却不再使用它便是泄漏——
    而引擎的客户端是 `ComfyUIClient`（`engines/comfyui_client.py`），它自建的那一个
    **只有 `aclose()` 关得掉**（惰性建立之后，一次请求都没发过时它尚未创建，`aclose()`
    自己会放过——这一点在客户端的单测里钉着）。

    ★ 从 4-A 起多出一件：引擎上的 `result_cache`（结果缓存的 SQLite 连接）同样属于自建资源。
    它与引擎同生命周期 ⇒ 换工作区时旧执行器会走这一句（`projects._close_old_executor`
    调的就是本函数），旧缓存库随之关闭，新执行器带着自己的新库。

    ★ 关闭的只限**自建**之物：`aclose()` 对注入进来的 `http` 一个指头都不碰
    （见 `engines/comfyui_client.py` 的 `aclose`）。因此此处无条件调用是安全的。

    关停路上**不许把退出弄脏**：关闭失败（抛了）只记日志、绝不往上抛——那时进程已经在
    收摊，把一次"关连接池失败"升级成"退出失败"毫无好处。
    """
    engine = getattr(executor, "generate_engine", None)
    cache = getattr(engine, "result_cache", None)
    cache_close = getattr(cache, "close", None)
    if callable(cache_close):
        try:
            cache_close()
        except Exception:  # noqa: BLE001 —— 见 docstring：关停路只记不抛
            logger.exception("关结果缓存库时抛了异常，已忽略")
    client = getattr(engine, "client", None)
    aclose = getattr(client, "aclose", None)
    if not callable(aclose):
        return
    try:
        await aclose()
    except Exception:  # noqa: BLE001 —— 见 docstring：关停路只记不抛
        logger.exception("关生成客户端（ComfyUIClient.aclose）时抛了异常，已忽略")


@asynccontextmanager
async def _app_lifespan(app: FastAPI) -> AsyncIterator[None]:
    """app 的生命周期：**只负责退场那一半**——启动那一半仍留在 `create_app` 的函数体里。

    Why 启动不放在这里：本仓 `with TestClient(app)` 共有 47 处 / 34 文件，启动期那几件
    事（对账 / 恢复 / 清理）都属于**写者**，会覆写盘上那份 `vault.json`——为此它们刻意留在
    生产入口文件 `server/entry.py`（那边的 docstring 记着核对的后果：17 failed / 16 条因它而起）。
    退场这一半只关一个连接池，挂进这个钩子是安全的，而且**只能**挂在这里：
    `create_app` 末尾那一行在 `with TestClient` 下同样不会跑。

    ★ 恢复编排是**第一条**经由 lifespan 启动的写者，判据为 `create_app(...,
    generation_recovery=True)`：缺省值 False 时这里一格都不做，47 处 `with TestClient`
    的纯工厂语义得以原样保住（entry.py 模块头那次教训）。开启时：
    启动＝起恢复服务（boot 于后台运行，不挡监听）；退场＝先置关停请求、再停恢复
    （在飞那一笔不 settle，记录留给下一轮），最后才关执行器/缓存。

    判定：`with TestClient(app)` 退场 ⇒ 关上一次（生产里是 uvicorn 优雅退出，
    即 `entry.py` 的第 8/9 步那一段）。
    """
    recovery = None
    receipt_recovery = None
    if getattr(app.state, "generation_recovery_enabled", False):
        recovery = build_generation_recovery(app, app.state.canvas_service)
        if recovery is not None:
            app.state.generation_recovery = recovery
            receipt_recovery = build_receipt_recovery(app, app.state.canvas_service, recovery)
            if receipt_recovery is not None:
                app.state.receipt_recovery = receipt_recovery
                receipt_recovery.start()
                app.state.canvas_service.set_receipt_orphan_handler(
                    receipt_recovery.handle_receipt_orphans
                )
            await recovery.start()
        else:
            logger.warning(
                "恢复编排已开启，但执行器上没有账本/引擎——这一轮跳过（测试装配形态）"
            )
    try:
        yield
    finally:
        # ★ 脑接线：先停 agent 网关的 SSE 泵（`/ws` 那条链的后台任务）。
        # 没有绑过脑时是一次空操作；绑过就 cancel + await，把 httpx 长连接收干净，
        # 退场时不留 pending task（详见 `AgentGateway.shutdown` 的 docstring）。
        agent_gateway = getattr(app.state, "agent_gateway", None)
        if agent_gateway is not None:
            await agent_gateway.shutdown()
        if recovery is not None:
            request_shutdown()
            # 先停回执那一路（它的任务会回头调 recover_one），再停编排本体。
            if receipt_recovery is not None:
                await receipt_recovery.stop()
            await recovery.stop()
        executor = getattr(app.state, "canvas_group_executor", None)
        if executor is not None:
            await _close_generation_http_client(executor)
        if recovery is not None:
            # 同一进程里还能再起一个 app（测试形态）；生产里进程随后就退了。
            reset_shutdown_request()
        runtime_manager = getattr(app.state, "comfyui_runtime_manager", None)
        if runtime_manager is not None:
            await asyncio.to_thread(runtime_manager.shutdown)
        model_pack_manager = getattr(app.state, "model_pack_manager", None)
        if model_pack_manager is not None:
            await asyncio.to_thread(model_pack_manager.shutdown)


def build_generation_recovery(app: FastAPI, service: Any) -> Any | None:
    """依当前执行器装配一个 `GenerationRecovery`（lifespan 与切工作区共用的同一入口）。

    走执行器的理由：账本、引擎、结果缓存都长在执行器的 `generate_engine` 上——恢复须
    与 A4/长尾共用**同一个**实例（账本锁、缓存 RLock 均为实例级，另建一份即两个真相）。
    缺账本或引擎 ⇒ 回 `None`（测试装配形态；调用方留一条 warn，不假装服务已起）。
    """
    executor = getattr(app.state, "canvas_group_executor", None)
    engine = getattr(executor, "generate_engine", None)
    ledger = getattr(engine, "ledger", None)
    if engine is None or ledger is None:
        return None
    from engines.generation_recovery import GenerationRecovery

    return GenerationRecovery(
        workspace_dir=service.workspace_dir,
        ledger=ledger,
        engine=engine,
        canvas_service=service,
        cache=getattr(engine, "result_cache", None),
        materializer=getattr(engine, "materializer", None),
        output_root=getattr(engine, "output_root", None),
    )


def build_receipt_recovery(app: FastAPI, service: Any, recovery: Any) -> Any | None:
    """回执兜底那一路（冷加载钩子的出口）；恢复本体或账本缺一 ⇒ `None`（未接）。"""
    recover_one = getattr(recovery, "recover_one", None)
    if not callable(recover_one):
        return None
    executor = getattr(app.state, "canvas_group_executor", None)
    ledger = getattr(getattr(executor, "generate_engine", None), "ledger", None)
    if ledger is None:
        return None
    from engines.generation_receipt_recovery import ReceiptRecovery

    return ReceiptRecovery(
        ledger=ledger, recover_one=recover_one, canvas_service=service
    )


def create_app(canvas_path: Path, *, generation_recovery: bool = False) -> FastAPI:
    # Why 启动闸在**建 app 之前**：这是我们的"启动期"，对应现有行为的网关 bootstrap。
    # 半配时**进程起不来**，而不是"请求来了才拒"。
    _assert_workspace_identity_lifetime_configured()
    app = FastAPI(
        title="canvas-core", docs_url=None, redoc_url=None, lifespan=_app_lifespan
    )

    # ★ B-5（审查）：路由级 catch 之外的**最后一道**。没有它，
    # 任何漏网异常（try 覆盖面之外、中间件自身抛错）都落 Starlette 默认纯文本
    # 500——无 code 无 JSON，破坏本文件 docstring 声明的「错误体必带 code」契约，
    # 对 agent 调用者是死路（无码可读，无从决定重试还是放弃）。
    # Why 复用 error_response：兜底形状 {code, message} 与 500 记 exc_info 的规矩
    # 全在那一个出口里（http_errors.py），这里不另立形状。
    # Why 函数内 import：http_errors 只在函数内反向 import 本模块（它的 Why 在
    # `error_response` 里），两侧同用函数内导入，模块级就永远无环。
    from server.http_errors import error_response

    @app.exception_handler(Exception)
    async def _unhandled_exception_fallback(
        request: Request, exc: Exception
    ) -> JSONResponse:
        return error_response(
            exc, context=f"unhandled {request.method} {request.url.path}"
        )
    # Why 服务实例只建一次、挂在 app 上：它同时是内存缓存、写入序号记忆（fence）与
    # 单写者锁的载体。每次请求新建一个，缓存与序号记忆每请求清零——"内容没变"永远
    # 判不出来，序号去重也永远不生效（每次保存都会冷加载一次并重新落盘）。
    service = Canvas(Path(canvas_path))
    app.state.canvas_service = service
    # 恢复编排的开关（进程级：切工作区不该把它关掉）。缺省 False ⇒ lifespan 一格都不做，
    # 保住 47 处 `with TestClient(app)` 的纯工厂语义（理由见 `_app_lifespan`）。
    app.state.generation_recovery_enabled = generation_recovery
    # 标签名册的服务挂在**同一个** `Vault` 上：`vault.json` 现在装着资产行与名册
    # 两半，两个实例各带一份内存副本的话，谁先落盘谁把对方那一半覆盖掉。
    tags = CanvasTags(service.vault)
    app.state.canvas_tags_service = tags
    # ★ 生成闭环的最后一段接线（任务 4 第 3 段）：**画布上按一下 → 跑到 ComfyUI 上 →
    # 产物回到画布**这条链，到这里才真正接起来。挂点名字早就定死在
    # `server/routers/generation.py` 的 `_group_executor`（那里原来只在没挂时懒建一个**只带
    # canvas_service** 的执行器 ⇒ 后台 dispatch 以 "engine is not wired" 逐节点失败）。
    app.state.canvas_group_executor = _build_group_executor(app, service)
    # bootstrap 期取一次挂载表：角色 env（STARDUST_GATEWAY_ROLE）只在这里读一次，
    # 对应现有行为 main() 里那个 `if`——启动后改 env 不该改变限额结构。
    body_parser_mounts = _body_parser_mounts()

    @app.middleware("http")
    async def limit_body_size(request: Request, call_next: Any) -> Any:
        # Why: FastAPI 默认不限制 body 大小，超限的请求会整个读进内存。
        #
        # Why 按挂载表查：现有行为没有全局一把尺——bootstrap 按路径挂 parser
        #，各自的 content-type 各自认，垫底的默认是 100KB
        #；multipart 不被任何 json/raw parser 认领，这一层对它不设限
        # （交多部分表单解析的 fileSize，如 import 的 200MB）。表在 `create_app` 里取一次
        #。
        #
        # Why 只看 content-length：对应 raw-body 的 **header 半**
        # ——便宜、无副作用、一个字节都不拉。头缺失（分块传输）在这里放行，由各
        # 路由读闸的边收边数兜底——现有行为
        # 的分块超限同样是读的途中被 413 的，不是被绕过。
        limit = _effective_parser_limit(
            request.url.path,
            request.headers.get("content-type"),
            body_parser_mounts,
        )
        if limit is not None and _declared_body_size_exceeds_limit(
            request.headers.get("content-length"), limit=limit
        ):
            return _payload_too_large()
        return await call_next(request)

    # 身份守卫在追踪内层（纯 ASGI）；413/409/428 的短路响应仍带请求号。
    install_workspace_guard(app)
    install_request_trace(app)

    @app.get("/api/canvas")
    async def read_canvas(response: Response) -> Any:
        try:
            canvas = await service.get_canvas()
        except Exception as error:  # noqa: BLE001 — 读路径的失败统一兜成 500
            # Why 兜住 Exception 而不是某一种异常：冷加载读不出来只有这两种形态——
            # "文件读不成画布"由服务自己处理掉（留证后给空画布），而 **IO 失败与留证
            # 失败都是抛 OSError**（fail closed：宁可读不到，也不退化成一份空画布去
            # 覆盖既有数据）。它们必须变成 500，且要带上我们的错误码——不兜的话客户端
            # 拿到的是框架的裸 500，body 里没有码，日志里也没人替你记。
            logger.error("canvas read failed", exc_info=True)
            return JSONResponse(
                status_code=500, content={"code": "CANVAS_UNREADABLE", "message": str(error)}
            )
        # 版本凭证随画布一起换发（本仓延伸）：它就是**这份返回值**的
        # 函数（`canvas_version` 纯函数）⇒ 不存在"发凭证"与"发画布"之间被别的写插队
        # 的窗口——判定那一侧比的是它自己那一刻盘上的那一份。
        response.headers[CANVAS_VERSION_HEADER] = canvas_version(canvas)
        return canvas

    # Why 201 而不是 200：现有行为这条路由的装饰器只有 `@Post("api/canvas")`，**没有**
    # `@HttpCode` 覆盖，于是落到按 HTTP 方法给默认值的那一处
    # ——POST → `HttpStatus.CREATED`。两条 409 拒绝路径
    # 不受影响：它们返回的是带显式 status_code 的 JSONResponse，压过这里的默认值。
    @app.post("/api/canvas", status_code=status.HTTP_201_CREATED)
    async def save_canvas(request: Request, response: Response) -> Any:
        # Why body 的读取留在 try **之外**：读失败是传输层的事（客户端中途断开），
        # 它不是"body 不是一个 JSON 文档"。混在一起报 400，排障方向就被指错了。
        raw = await _read_body_within_limit(request)
        if raw is None:
            return _payload_too_large()

        try:
            # 零长度 body → `{}`：这是**引用**，不是推断（更正轮 1 从推断升级）。
            #
            # 现有行为这条路由挂在 JSON 请求体解析器的 `json()` 上，limit 16MB，
            # 而它的 strict 解析器对零长度 body 有明确的特判：
            # 于是现有行为的路径是：零长度 → `{}` → 拆包
            # → persistCanvas 第一句 canonicalize 就在 `.map` 上抛 TypeError → **500**
            # （真跑现有行为：`canonicalizeCanvasPositions({})` → `Cannot read properties of
            # undefined (reading 'map')`；终审 ①A 之前这里写的"第一道闸 → 409"是把
            # 我们当时"闸在裁剪前"的旧次序当成了现有行为）。我们同样：裁剪的
            # `_require_array`（= 现有行为 `.map`）抛 → 500（tests/server/test_app.py
            # 里「空 body 返回 500」那条用例钉住）。
            #
            # 空白字符的 body **不是**零长度：`body.length` 是 3 而不是 0，于是它落到下面
            # `firstchar` 那一行、真的解析并失败（→ 400）。所以判空用 `raw` 的真假而不是
            # `raw.strip()`。
            payload = json.loads(raw) if raw else {}
        except (ValueError, RecursionError) as error:
            # Why 两种都兜：`json.JSONDecodeError` ⊂ `ValueError`，但**超长整数字面量**
            # （CPython 的 `int_max_str_digits`，默认 4300 位）也是 `ValueError`，而深嵌套
            # 抛的是 `RecursionError`——**它不是 ValueError**。这两种输入到不了两道闸
            # （内容从来没解析出来），漏掉哪一种都是一次 500。
            # 400 而不是 409：body 根本不是一个 JSON 文档，客户端重发是有意义的
            # （现有行为 JSON 请求体解析器 对解析失败同样是 400）。
            logger.warning("rejected a canvas save body that is not valid JSON: %s", error)
            return JSONResponse(
                status_code=400, content={"code": "INVALID_JSON", "message": str(error)}
            )

        # Why 先判是不是对象：`list.pop("deletionIntent", None)` 是 TypeError，会把一次
        # 非对象 body（数组 / 字符串 / null / 数字）在**拆举证这一步**就变成 500
        # （这些 body 在现有行为也是 500——它们最终在 canonicalize / prune 的 `.map` 上抛，
        # 真跑现有行为函数；我们同样）。形状判定归第一道闸——它按"任意 JSON 形状都不抛、
        # 只报 issue"的契约写，这里只保证自己不崩在拆举证上。
        deletion_intent: Any = None
        if isinstance(payload, dict):
            # Why 举证原样往下传、不在这里判形状：不合格的举证按现有行为语义是"静默丢弃 +
            # 按验收条件记一条 warning"（shrink_guard）。在这里改成 None，会把那条
            # warning 的主语从"举证被丢弃"偷换成"没提交举证"——两种修法完全不同。
            deletion_intent = payload.pop("deletionIntent", None)

        try:
            # Why fence 解析在 try 内、replace_canvas 之前（现有行为同序：parseCanvasSaveRequest
            # → parseCanvasWriterFence → replaceCanvas，）：两条拒绝
            # （428/409）走 error_response 的映射。
            # Why revision 改从 fence 取、栅栏不在场时是 None：现有行为 replaceCanvas 的
            # 第二个参数**就是** fence，准入与
            # markPersisted都只在 fence 存在时发生——早退分支的后果
            # 不只是"不拒请求"，还有"序号头不单独生效"。
            fence = _parse_canvas_writer_fence(
                writer_instance=read_header(
                    request.headers, PRIMARY_WORKSPACE_INSTANCE_HEADER, WORKSPACE_INSTANCE_HEADER
                ),
                writer_generation=read_header(
                    request.headers,
                    PRIMARY_WORKSPACE_GENERATION_HEADER,
                    WORKSPACE_GENERATION_HEADER,
                ),
                writer_revision=read_header(
                    request.headers, PRIMARY_WRITER_REVISION_HEADER, WRITER_REVISION_HEADER
                ),
            )
            result = await service.replace_canvas(
                canvas=payload,  # type: ignore[arg-type] — 形状由第一道闸判（见上）
                source=RENDERER_SOURCE,
                deletion_intent=deletion_intent,
                revision=fence.revision if fence is not None else None,
                # 版本凭证（本仓延伸）：整份保存**必须**带"我基于盘上
                # 哪一版"——缺失或陈旧一律 409（陈旧页/旧 bundle 页就是靠这一格挡下的，
                # 见 canvas/errors.py 的 CanvasStaleVersionRejectedError）。
                base_version=read_header(
                    request.headers,
                    PRIMARY_CANVAS_BASE_VERSION_HEADER,
                    CANVAS_BASE_VERSION_HEADER,
                ),
                require_base_version=True,
            )
        except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
            # 全量保存走默认 writer —— 现有行为 `replaceCanvas(` 全 bundle 只有这一个调用点
            #，其余每一条写路由走的都是内部写者那条 `persistLocked(`。
            return error_response(error, context="canvas save")

        # 换发新凭证（**只在知道时**）：被 fence 去重那一支连盘都没读（返回 `None`），
        # 此时不发这个头——客户端保持手里那张（"没有新凭证"≠"凭证作废"）。
        if result.version is not None:
            response.headers[CANVAS_VERSION_HEADER] = result.version

        # Why 返回裸 dict、不自己包 JSONResponse：201 由上面那条路由的默认状态码给
        # （现有行为同样是"handler 只返回对象，状态码归框架的 `getStatusByMethod`"）。
        return save_response_body(result)

    # ── 读面：列表 / 搜索 / 批量详情 ──────────────────────
    #
    # 三条都是**薄包装**：取画布 → 调 `read_surface` → 出网。判据一条不在这里——
    # 全在 `read_surface` / `node_views` 里，各自带现有行为行号。

    @app.get("/api/canvas/nodes")
    async def list_nodes(request: Request) -> Any:
        """节点摘要列表。

        入参先过 `ListNodesQueryDto` 的三条约束——`?type=` 不在白名单、`?limit=0`、
        `?offset=-1` 都会得到 **400**，判据见 `_extract_canvas_query`。
        这不是 422：形状判定统一收在本文件，响应体照本边界约定带 `code`。

        ⚠️ 传给服务层的第二个入参是**资产索引**，绝非可有可无的装饰：现有行为第一句就在
        「按 `filter.type` 调 `this.assets.list`，未给 type 时传 `void 0`」上取资产行，
        而 `name` 与 `promptSnippet` 两格都由那些行提供。
        传空表 = 这两个键**永远不出现**——不是"少给点信息"，而是回错答案。
        """
        values, message = _extract_canvas_query(request, search=False)
        if values is None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        canvas = await service.get_canvas()
        return list_node_summaries(
            canvas,
            service.node_summary_asset_index(values["type"]),
            node_type=values["type"],
            limit=values["limit"],
            offset=values["offset"],
        )

    @app.get("/api/canvas/search")
    async def search_canvas(request: Request) -> Any:
        """节点搜索。

        入参先过 `SearchNodesQueryDto`。**`query` 必填且非空**
        （`@IsString() @IsNotEmpty()`，**没有 `@IsOptional`**）——裸 `GET /api/canvas/search`
        与 `?query=` **一律 400**，而不是"回空"。原因：那正是搜索框尚未输入的请求，
        回一个 200 空结果会让客户端误以为"搜过了、确实没有"（见 `_extract_canvas_query`）。

        `fields` 采用逗号分隔的字符串（`name,prompt,textContent`），并非数组——
        现有行为在控制器里交给 `parseSearchFields` 拆分（调用点 ），
        **不是** `parseIncludeList`（后者全 bundle 仅一个调用点，
        也就是 assets 列表那条 `include=metadata`）。差异细节见 `parse_search_fields`。

        ⚠️ 服务层收到的资产索引与列表那条来自同一处：默认域
        `["name","prompt"]` 共涉及五处查询，其中资产名、`metadata.prompt`、
        `metadata.description` 与 `textContent` 域所需的 `asset.path` 这四处都读资产行。
        传空表 = 按名字/提示词**永远搜不到**。
        """
        values, message = _extract_canvas_query(request, search=True)
        if values is None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        canvas = await service.get_canvas()
        return search_nodes(
            canvas,
            service.node_summary_asset_index(values["type"]),
            query=values["query"],
            node_type=values["type"],
            fields=parse_search_fields(values["fields"]),
            limit=values["limit"],
            offset=values["offset"],
            base_dir=service.workspace_dir,
        )

    @app.post("/api/canvas/nodes/detail", status_code=status.HTTP_201_CREATED)
    async def node_details(request: Request) -> Any:
        """批量节点详情。

        成功回 **201**——装饰器只有 `@Post("nodes/detail")`，**没有** `@HttpCode`，
        因此落到按 HTTP 方法给的 `CREATED` 默认值
。
        **"读语义"改变不了它**：状态码由框架按 HTTP 方法决定，不看这条路由干了什么。

        入参受 DTO 那三条约束，所以 `nodeIds: []` 会得到 **400**——
        见 `_extract_valid_node_ids`。

        Why `missing` **只在真正缺失时出现**：现有行为的响应形如 `{nodes, missing?}`，
        空数组与"没有这个键"对 agent 来说是两种意思。
        """
        raw = await _read_body_within_limit(request)
        if raw is None:
            return _payload_too_large()
        try:
            payload = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            return JSONResponse(status_code=400, content={"code": "INVALID_JSON"})
        message = check_dto_gate(DTO_ROUTE_NODES_DETAIL, payload)
        if message is not None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        node_ids = _extract_valid_node_ids(payload)
        if node_ids is None:
            return _invalid_node_ids_response()
        canvas = await service.get_canvas()
        result = get_node_details(canvas, node_ids, deps=service.detail_deps())
        body: dict[str, Any] = {"nodes": result["nodes"]}
        if result["missing"]:
            body["missing"] = result["missing"]
        return body

    @app.post("/api/canvas/nodes/delete", status_code=status.HTTP_201_CREATED)
    async def delete_nodes_route(request: Request) -> Any:
        """批量删节点。

        **只删画布上的摆放，不删资产。** 资产行与文件属于另一套东西——把节点从画布上
        拿掉，资产仍留在 vault 里，别处（或以后再拖回来）照样能用。

        成功回 **201**：装饰器只有 `@Post("nodes/delete")`，**没有** `@HttpCode`，
        落到 POST 方法默认的 `CREATED` 值。
        这个默认值只看 HTTP 方法——**201 并不表示"创建"语义**，
        也与这条路由走 `internal` 写者（而非渲染端）毫无关系。

        入参受 `DeleteNodesDto` 那三条约束，所以 `nodeIds: []` 会得到
        **400**，不是"空名单 201"——服务层那句空入参早退是给内部
        调用者留的近路，路由这一格永远碰不到（见 `_extract_valid_node_ids`）。

        缺失的 id 静默忽略：删除是幂等的，渲染端重试不该第二次失败。这一格说的是**非空**
        `nodeIds` 里混入不存在的 id，与上面那条空数组是两回事，别混。
        """
        raw = await _read_body_within_limit(request)
        if raw is None:
            return _payload_too_large()
        try:
            payload = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            return JSONResponse(status_code=400, content={"code": "INVALID_JSON"})
        message = check_dto_gate(DTO_ROUTE_NODES_DELETE, payload)
        if message is not None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        node_ids = _extract_valid_node_ids(payload)
        if node_ids is None:
            return _invalid_node_ids_response()
        try:
            return await service.delete_nodes(node_ids)
        except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
                return error_response(error, writer="internal_writer", context="canvas delete")

    @app.post("/api/canvas/split-sub-images")
    async def split_sub_images_route(request: Request) -> Any:
        """把多图槽位组里的子图拆成独立的可见节点。

        成功回 **200**——现有行为这条路由的装饰器里**确实有**一行 `@HttpCode(200)`，
        因此不落按方法给的 CREATED 默认值。**该默认值属于所有未写
        `@HttpCode` 的 POST**，并非只属于某一条：本文件另两条 POST（`nodes/detail`、
        `nodes/delete`）都是 201。把 `CanvasController` 的 26 条路由全摊开，显式写过
        状态码的 POST 只有五条——`selection`、`text-edit-state`、
        `placeholder/fail` 与 `placeholder/cleanup` 两条都是 **204**，
        唯独这一条取 **200**。响应体为服务方法原样返回的 `{splitNodeIds, removed}`
        ：`removed` 表示**本次拆出来的节点数**
        （`updatedNodes.length`），**不是"删掉了几个"**——这条路径一个节点都不删，
        拆出的节点仍在这张画布上，只是不再属于那个组。

        入参是**两个字段**：一个主图 id 加一串待拆 id（`{nodeId, imageIds: []}`）。
        `imageIds` 里可以是成员节点 id、顶层 `assetId`、或
        `data.assetId`——三路匹配位于 `split_sub_images.match_split_targets`
        （渲染端手里那份列表来自不同投影，若只认节点 id 将一条也匹配不上）。

        入参不合时回 **400**——与同文件另两条 POST（`nodes/detail` 与 `nodes/delete`）**完全同一种
        形态**（`_invalid_node_ids_response` 的 Why 里记着那两条的现有行为引用位置）。差别在
        **校验发生的层次**：这三句由控制器手写、抛 `BadRequestError`；
        那两条走 DTO + 全局 `ValidationPipe`，最终仍是同一个异常、
        同一个 400。另：`imageIds` 的**元素类型**不做校验——现有行为也不校验（它只在早退
        日志里 `.slice`，元素非字符串时当场 500），本仓把非字符串项按"匹配不上"跳过
        （见 `resolve_split_target_ids` 的 Why）。
        """
        raw = await _read_body_within_limit(request)
        if raw is None:
            return _payload_too_large()
        try:
            payload = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            return JSONResponse(status_code=400, content={"code": "INVALID_JSON"})
        # 判据保持那三句：`!body?.nodeId || !Array.isArray(body.imageIds) || !body.imageIds.length`
        #。空串 nodeId 与空数组 imageIds 都落在同一格里。
        node_id = payload.get("nodeId") if isinstance(payload, dict) else None
        image_ids = payload.get("imageIds") if isinstance(payload, dict) else None
        if not node_id or not isinstance(image_ids, list) or not image_ids:
            return JSONResponse(
                status_code=400,
                content={
                    "code": INVALID_REQUEST_CODE,
                    "message": SPLIT_SUB_IMAGES_REQUIRED_MESSAGE,
                },
            )
        try:
            return await service.split_sub_images(node_id, image_ids)
        except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
                return error_response(
                error, writer="internal_writer", context="canvas split-sub-images"
            )

    @app.post("/api/canvas/media-node", status_code=status.HTTP_201_CREATED)
    async def media_node_route(request: Request) -> Any:
        """把已入 vault 的媒体资产投影成画布节点。

        成功回 **201**——装饰器只有 `@Post("media-node")`、**没有** `@HttpCode`，
        落到 HTTP 方法默认的 `CREATED` 值。
        拿 `split-sub-images` 那条 200 作对照：它属于**显式覆盖**，不能套到别的
        POST。

        响应形如 `{nodeId, assetId, assetType, reused}`，且与服务返回**完全一致**——
        控制器这一层只做转发。

        **幂等是默认行为**：同一个资产第二次进来，回的是第一次那个节点、`reused: true`。
        要叠第二张，必须显式给出 `allowDuplicate: true`。

        入参四字段的判定见 `_extract_media_node_request`；形状不合回 400
        （与其余三条 POST 同形态）。查不到资产回 404、类型不符回 400、
        锚点路径出问题回 500——三个码都由 `map_error_to_http` 给出。
        """
        raw = await _read_body_within_limit(request)
        if raw is None:
            return _payload_too_large()
        try:
            payload = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            return JSONResponse(status_code=400, content={"code": "INVALID_JSON"})
        message = check_dto_gate(DTO_ROUTE_MEDIA_NODE, payload)
        if message is not None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        body, message = _extract_media_node_request(payload)
        if body is None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        try:
            return await service.create_media_node(
                body["assetPath"],
                position=body["position"],
                source_node_ids=body["sourceNodeIds"],
                allow_duplicate=body["allowDuplicate"],
                # deps 由服务自己造（vault 还没落地时是空表）。
                deps=service.media_node_deps(),
            )
        except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
                return error_response(error, writer="internal_writer", context="canvas media-node")

    @app.post("/api/canvas/text-node", status_code=status.HTTP_201_CREATED)
    async def text_node_route(request: Request) -> Any:
        """建一个文本节点（`.md` 落工作区根）。（控制器仅转发）

        成功回 **201**——装饰器只有 `@Post("text-node")`、**没有** `@HttpCode`，
        落到 HTTP 方法默认的 `CREATED` 值。

        **这条路由是"统一的 create-or-update"，两条分支依赖完全不同**：

        | 分支形态 | 触发条件 | 出网 |
        |---|---|---|
        | A（改） | 带上 `nodeId` 键 | `{nodeId, assetId, contentLength, created:false}` |
        | B（建） | 不带 `nodeId` 键 | `{nodeId, assetId, path, contentLength, created:true}` |

        **两条出网只差 `path` 这个键**——它由分支 B 独有。

        有三处**要守住**：

        - 建那一支取的 `contentLength` 就是 **`body.content.length`**——JS 的
          `.length` 数的是 **UTF-16 码元**，`"😀"` 是 2 而不是 1（`utf16_length`）。
          **改那一支的这个数由服务计算**（量的是**改完之后**的内容），
          两处来源不可合并：append 模式下二者必然相异。
        - 带 `mode` 却没带 `nodeId` → **400**，且文案逐字不动。

        入参九个字段的判定见 `_extract_text_node_request`；形状不合回 400
        （与其余五条 POST 同形态）。
        """
        raw = await _read_body_within_limit(request)
        if raw is None:
            return _payload_too_large()
        try:
            payload = json.loads(raw) if raw else {}
        except (ValueError, RecursionError):
            return JSONResponse(status_code=400, content={"code": "INVALID_JSON"})
        message = check_dto_gate(DTO_ROUTE_TEXT_NODE, payload)
        if message is not None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        body, message = _extract_text_node_request(payload)
        if body is None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        # `if (body.nodeId)`——**JS 真值**：空串走建那一支。
        if is_truthy(body["nodeId"]):
            # 分支 A：改既有节点。**只动 `.md`，不动 `canvas.json`**——现有行为改完只发广播
            # 加一次 `invalidateCache`，没有 `persistLocked`。
            # 与表格那一支不同，这里没有持久字段会丢（内容在文件里、`textRevision`
            # 本来就是瞬时的），所以保持"不落盘"。
            return await _run_text_node_route(
                service,
                lambda: service.update_text_node_content(
                    body["nodeId"],
                    body["content"],
                    # 两句 `??` 的默认值。
                    mode=body["mode"]
                    if body["mode"] is not None
                    else DEFAULT_WRITE_MODE,
                    append_separator=body["appendSeparator"]
                    if body["appendSeparator"] is not None
                    else DEFAULT_APPEND_SEPARATOR,
                    # `...body.expectedContentHash ? {k} : {}`——**真值判**，
                    # 键缺席而不是值为 undefined。
                    expected_content_hash=body["expectedContentHash"]
                    if is_truthy(body["expectedContentHash"])
                    else None,
                    review=body["review"] if is_truthy(body["review"]) else None,
                ),
                lambda result: _text_node_update_response(service, body["nodeId"], result),
            )
        # `if (body.mode) throw new BadRequestError(...)`——措辞原样。
        if is_truthy(body["mode"]):
            return JSONResponse(
                status_code=400,
                content={
                    "code": INVALID_REQUEST_CODE,
                    "message": MODE_REQUIRES_NODE_ID_MESSAGE,
                },
            )
        async def build_create_response(result: dict[str, Any]) -> dict[str, Any]:
            return {
                "nodeId": result["nodeId"],
                "assetId": result["assetId"],
                "path": result["path"],
                # **请求体的** `.length`，不是服务算的。
                "contentLength": utf16_length(body["content"]),
                "created": True,
            }

        return await _run_text_node_route(
            service,
            lambda: service.create_text_node(
                content=body["content"],
                name=body["name"],
                position=body["position"],
                source_node_ids=body["sourceNodeIds"],
            ),
            build_create_response,
        )

    @app.post("/api/canvas/focus", status_code=status.HTTP_201_CREATED)
    async def focus_route(request: Request) -> Any:
        """把镜头移到这几个节点。（控制器纯转发）

        成功回 **201**——装饰器只有 `@Post("focus")`、**没有** `@HttpCode`，
        落到 HTTP 方法所给的 `CREATED` 默认值。

        出网体 `{focused, missing}`——**这就是这条路由的真实行为**：
        它按画布上实际有哪些节点做分区，调用方据此判断是否有人刚删了节点。

        ⚠️ **另一半广播**（`canvas:focus`）：本仓库没有事件总线，
        那一半**如实记为无事件总线，不假装**。所以这条路由的可观察结果只是**分区结果**，
        不是"镜头真的移动了"。

        入参三个字段的约束见 `_extract_focus_request`；形状不对回 400。
        """
        raw = await _read_body_within_limit(request)
        if raw is None:
            return _payload_too_large()
        try:
            payload = json.loads(raw) if raw else {}
        except (ValueError, RecursionError):
            return JSONResponse(status_code=400, content={"code": "INVALID_JSON"})
        message = check_dto_gate(DTO_ROUTE_FOCUS, payload)
        if message is not None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        body, message = _extract_focus_request(payload)
        if body is None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        try:
            return await service.request_focus(
                body["nodeIds"], padding=body["padding"], duration=body["duration"]
            )
        except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
            # `focus` 不落盘（它是镜头广播），两条 writer 路径它都走不到——
            # 用默认，纯粹因为不必声明一个用不上的身份。
            return error_response(error, context="canvas focus")

    @app.post("/api/canvas/ungroup", status_code=status.HTTP_201_CREATED)
    async def ungroup_route(request: Request) -> Any:
        """解一个组。（控制器纯转发）

        成功回 **201**——装饰器只有 `@Post("ungroup")`、**没有** `@HttpCode`
。

        响应体是 `{removed, removedNodeIds, updatedNodes}`；
        **组不存在或并非组**时给 `removed: false` 加两张空表
        ——**不是 404**（"没这个组"属于一次无害的空操作）。

        ⚠️ **缺位置那一格是结构化 400**：现有行为抛出的 `BadRequestError` 异常体是
        **一个对象** `{code, mode, missingNodeIds, availableModes, message}`，
        因此这里不走 `map_error_to_http` 的通用映射
        （那个映射会把四个字段压成一句 message），而是保持原样段。

        入参只有一个字段，判定见 `_extract_ungroup_request`；不合则回 400。
        """
        raw = await _read_body_within_limit(request)
        if raw is None:
            return _payload_too_large()
        try:
            payload = json.loads(raw) if raw else {}
        except (ValueError, RecursionError):
            return JSONResponse(status_code=400, content={"code": "INVALID_JSON"})
        message = check_dto_gate(DTO_ROUTE_UNGROUP, payload)
        if message is not None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        body, message = _extract_ungroup_request(payload)
        if body is None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        try:
            return await service.ungroup_group(body["groupId"])
        except GroupIncompletePositionsError as error:
            return JSONResponse(status_code=400, content=_ungroup_incomplete_body(error))
        except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
                return error_response(error, writer="internal_writer", context="canvas ungroup")

    @app.post("/api/canvas/group", status_code=status.HTTP_201_CREATED)
    async def group_route(request: Request) -> Any:
        """把 ≥2 个节点框成一个组，或并进选中的第一个组。（控制器纯转发）

        成功回 **201**——装饰器只有 `@Post("group")`、**没有** `@HttpCode`；
        同一控制器里 `split-sub-images` 则有，别照着那一条写。

        出网体 `{groupId, addedNodes, removedNodeIds, updatedNodes, skippedNodes?}`
        ；而 `skippedNodes` **仅非空时才出现**。

        三格必须分清，别混成一种：

        - `groupId: null` + 四张空表 —— **没有可建的东西**（选中的节点凑不出两个可用的）。
          这不算错误，仍回 201；
        - 同上、再附 `skippedNodes` —— 有 id 被跳过（画布上不存在 / 已属于别的组）；
        - **缺位置 —— 结构化 400**，不经过 `map_error_to_http`
          的通用映射（该映射会把几个字段压成一句 message），而与 `ungroup` 同样处置、
          保持原样段。

        ⚠️ **另一半广播无人接收**（`canvas:updated`）：本仓库没有事件
        总线，因此这条路由能观察到的只有**出网体 + 磁盘上那张画布**，而不是"界面刷新了"。

        入参三个字段的约束见 `_extract_group_nodes_request`；形状不对回 400。
        """
        raw = await _read_body_within_limit(request)
        if raw is None:
            return _payload_too_large()
        try:
            payload = json.loads(raw) if raw else {}
        except (ValueError, RecursionError):
            return JSONResponse(status_code=400, content={"code": "INVALID_JSON"})
        message = check_dto_gate(DTO_ROUTE_GROUP, payload)
        if message is not None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        body, message = _extract_group_nodes_request(payload)
        if body is None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        try:
            return await service.group_nodes(
                body["nodeIds"], label=body["label"], layout=body["layout"]
            )
        except GroupNodesRefusedError as error:
            return JSONResponse(status_code=400, content=_group_refused_body(error))
        except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
                return error_response(error, writer="internal_writer", context="canvas group")

    @app.post("/api/canvas/text-node/apply-edits", status_code=status.HTTP_201_CREATED)
    async def apply_edits_route(request: Request) -> Any:
        """按锚点**整批**套用一批编辑（带 CAS 闸）。（控制器纯转发）

        成功回 **201**——装饰器只有 `@Post("text-node/apply-edits")`、**没有**
        `@HttpCode`，落到按 HTTP 方法给的 `CREATED` 默认值。

        ⚠️ **这条路由的"冲突"同样是 201**：CAS 对不上与锚点冲突都回一个**正常响应**
        （`status:"conflict"` 写在**响应体里**），而非错误状态码——控制器没有 `@HttpCode`，
        因此这条路由的任何响应都是 201。**这与 `text-node` 改内容那条抛 409 是刻意区分开的**
        （两处别统一）。

        出网形状由服务给出：成功带 `appliedEdits`、冲突不带；
        **两者都不回正文**（回正文的是 `revert-edits` 那条）。

        入参五个字段的判定见 `_extract_apply_edits_request`；不合则回 400。
        """
        raw = await _read_body_within_limit(request)
        if raw is None:
            return _payload_too_large()
        try:
            payload = json.loads(raw) if raw else {}
        except (ValueError, RecursionError):
            return JSONResponse(status_code=400, content={"code": "INVALID_JSON"})
        message = check_dto_gate(DTO_ROUTE_TEXT_NODE_APPLY_EDITS, payload)
        if message is not None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        body, message = _extract_apply_edits_request(payload)
        if body is None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        try:
            return await service.apply_text_node_edits(body)
        except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
                return error_response(
                error, writer="internal_writer", context="canvas text-node/apply-edits"
            )

    @app.post("/api/canvas/text-node/revert-edits", status_code=status.HTTP_201_CREATED)
    async def revert_edits_route(request: Request) -> Any:
        """按锚点**逐条**回溯一批编辑。（控制器纯转发）

        成功回 **201**——装饰器只有 `@Post("text-node/revert-edits")`、**没有**
        `@HttpCode`，落到按 HTTP 方法给的 `CREATED` 默认值。

        控制器这层**没有任何判据、也没有任何加工**（参数照原样进、
        结果照原样出），因此出网体即服务返回的五个键：
        `{nodeId, status, contentHash, content, results}`。

        有两处**要守住**：

        - **`content` 是全文**——这一支把改完的正文整份回给客户端（`apply` 那份不回）；
        - **部分成功也记 `conflict`**：`status` 取
          `appliedCount === edits.length ? "applied" : "conflict"`
          ——单条失败不会影响其余（各自独立套用）。

        ⚠️ **它并不发出 `document-edit:result`**（现有行为注释写明：该事件是 agent 编辑会话的
        终止信号，而非用户侧复核信号）；本仓也没有 `canvas:updated` 的事件总线，一并记录。

        入参两个字段的约束见 `_extract_revert_edits_request`；形状不对回 400。
        """
        raw = await _read_body_within_limit(request)
        if raw is None:
            return _payload_too_large()
        try:
            payload = json.loads(raw) if raw else {}
        except (ValueError, RecursionError):
            return JSONResponse(status_code=400, content={"code": "INVALID_JSON"})
        message = check_dto_gate(DTO_ROUTE_TEXT_NODE_REVERT_EDITS, payload)
        if message is not None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        body, message = _extract_revert_edits_request(payload)
        if body is None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        try:
            return await service.revert_text_node_edits(body["nodeId"], body["edits"])
        except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
                return error_response(
                error, writer="internal_writer", context="canvas text-node/revert-edits"
            )

    @app.post("/api/canvas/table-node", status_code=status.HTTP_201_CREATED)
    async def table_node_route(request: Request) -> Any:
        """建一张表格，或整份换掉一张已有表格的内容。（控制器仅转发）

        成功回 **201**——装饰器只有 `@Post("table-node")`、**没有** `@HttpCode`，
        落到 HTTP 方法默认的 `CREATED` 值。
        拿相邻的 `split-sub-images` 那条 200 作对照：它属于**显式覆盖**，
        不能推广到别的 POST。

        两条分支按 **`nodeId` 有无值**划分，出网只差一个 `created` 字段：

        | 分支 | 出网 | 依据 |
        |---|---|---|
        | 新建 | `{nodeId, tablePath, columnCount, rowCount, created:true}` |  |
        | 更换 | `{nodeId, tablePath, columnCount, rowCount, created:false}` |  |

        **入参给 `{}` 同样合法**：`WriteTableNodeDto` 的八个字段全带 `@IsOptional()`，
        将建出一张单列空表。

        ⚠️ **改那一支时画布字节通常不动**（只替换 `.htable`；现有行为仅发广播、没有
        `persistLocked`）——但客户端仍会收到唤醒：命中去重跳过时服务补发一帧，
        并在读面把 `tableRevision` 贴回节点。细节见
        `service.replace_table_node_content` 的 docstring。

        入参八个字段的判定见 `_extract_table_node_request`；形状不合回 400
        （与其余四条 POST 同形态）。改那一支的四种拒绝由 `map_error_to_http` 定。
        """
        raw = await _read_body_within_limit(request)
        if raw is None:
            return _payload_too_large()
        try:
            payload = json.loads(raw) if raw else {}
        except (ValueError, RecursionError):
            return JSONResponse(status_code=400, content={"code": "INVALID_JSON"})
        message = check_dto_gate(DTO_ROUTE_TABLE_NODE, payload)
        if message is not None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        body, message = _extract_table_node_request(payload)
        if body is None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        try:
            # `if (body.nodeId)`——**JS 真值**：空串走建那一支。
            if is_truthy(body["nodeId"]):
                result = await service.replace_table_node_content(
                    body["nodeId"],
                    title=body["title"],
                    columns=body["columns"],
                    rows=body["rows"],
                    table_filter=body["filter"],
                    row_height=body["rowHeight"],
                )
                return {
                    "nodeId": body["nodeId"],
                    "tablePath": result["tablePath"],
                    "columnCount": result["columnCount"],
                    "rowCount": result["rowCount"],
                    "created": False,
                }
            result = await service.create_table_node(
                title=body["title"],
                position=body["position"],
                source_node_ids=body["sourceNodeIds"],
                columns=body["columns"],
                rows=body["rows"],
                table_filter=body["filter"],
                row_height=body["rowHeight"],
            )
            return {
                "nodeId": result["nodeId"],
                "tablePath": result["tablePath"],
                "columnCount": result["columnCount"],
                "rowCount": result["rowCount"],
                "created": True,
            }
        except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
                return error_response(error, writer="internal_writer", context="canvas table-node")

    @app.post("/api/canvas/add-node", status_code=status.HTTP_201_CREATED)
    async def add_node_route(request: Request) -> Any:
        """按资产 id 把一行资产摆上画布。（控制器仅转发）

        成功回 **201**——装饰器只有 `@Post("api/canvas/add-node")`、**没有**
        `@HttpCode`，于是取 HTTP 方法给出的 `CREATED` 默认值，
        而 `media-node` 与 `file-node` 也归同一条默认值。

        响应体即 `{ok, nodeId}`，控制器这一层只做转发。

        该路由仍在役：渲染端共有七处调用
        （"从资源面板拖进来 / 粘贴 / 上传完之后自己放节点"），
        因此按在役路由对待，不属于"声明了没人用"那一类。

        与 `media-node` 的三处结构性差别（都属于这一条自己的契约）：

        - **按 id 查**，不是走路径 → 404 的码也换了（`ASSET_NOT_FOUND`）；
        - **没有类型白名单**，也没有幂等去重（那两样属于 `media-node`）；
        - `replaceNodeId` 就地填充占位符、`targetNodeId` 补出一条新→目标的边。

        入参五个字段的判定见 `_extract_add_node_request`；形状不合回 400
        （与其余四条 POST 同形态）。资产 id 找不到回 404——空 vault 就落这一格
        （vault 尚未落地，见 `service.media_node_deps`）。
        """
        raw = await _read_body_within_limit(request)
        if raw is None:
            return _payload_too_large()
        try:
            payload = json.loads(raw) if raw else {}
        except (ValueError, RecursionError):
            return JSONResponse(status_code=400, content={"code": "INVALID_JSON"})
        message = check_dto_gate(DTO_ROUTE_ADD_NODE, payload)
        if message is not None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        body, message = _extract_add_node_request(payload)
        if body is None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        try:
            return await service.create_add_node(
                body["assetId"],
                position=body["position"],
                source_node_id=body["sourceNodeId"],
                replace_node_id=body["replaceNodeId"],
                target_node_id=body["targetNodeId"],
                # deps 由服务自己造（vault 还没落地时是空表）。
                deps=service.media_node_deps(),
            )
        except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
                return error_response(error, writer="internal_writer", context="canvas add-node")

    @app.post("/api/canvas/file-node", status_code=status.HTTP_201_CREATED)
    async def file_node_route(request: Request) -> Any:
        """把一个已入 vault 的**非媒体**文件资产投影成画布节点。（控制器仅转发）

        成功回 **201**——装饰器只有 `@Post("file-node")`、**没有** `@HttpCode`，
        于是取 HTTP 方法给出的 `CREATED` 默认值，
        与 `media-node` 归同一条默认值。

        响应体即 `{nodeId, assetId, fileType, viewMode, size, reused}`，另可带 `warnings`，
        与服务返回完全一致——控制器这一层只做转发。
        与 media-node 的形状差别有一处要留意：它返回 `assetType`，本条返回
        `fileType`（扩展名取不到时取值为 `"file"`，并非空串）。

        ⚠️ `api/canvas` 这个前缀在现有行为由**三个控制器共用**（其中包含
        插件那一族挂载的控制器）。`file-node` 全库只有**一处**注册，
        因此这里没有"另一个控制器上也有一条同名路由"需要一起对。

        入参七个字段的判定见 `_extract_file_node_request`；形状不合回 400
        （与其余三条 POST 同形态）。查不到资产回 404、类型非 file 回 400、
        锚点路径问题回 500——三个码由 `map_error_to_http` 给出（file-node 的两条错误
        继承自 media-node 那两个类，故状态码与业务码完全相同，仅消息不同）。
        """
        raw = await _read_body_within_limit(request)
        if raw is None:
            return _payload_too_large()
        try:
            payload = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            return JSONResponse(status_code=400, content={"code": "INVALID_JSON"})
        message = check_dto_gate(DTO_ROUTE_FILE_NODE, payload)
        if message is not None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        body, message = _extract_file_node_request(payload)
        if body is None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        try:
            return await service.create_file_node(
                body["assetPath"],
                position=body["position"],
                source_node_ids=body["sourceNodeIds"],
                allow_duplicate=body["allowDuplicate"],
                view_mode=body["viewMode"],
                width=body["width"],
                height=body["height"],
                # 同一个 vault：现有行为两条路读的都是 `this.assets`
                # （ 与 ），deps 的造法与 media-node 完全一致。
                deps=service.media_node_deps(),
            )
        except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
                return error_response(error, writer="internal_writer", context="canvas file-node")

    # ── 标签名册四条 ──────────────────────────────────
    #
    # 控制器四个方法都是**薄转发**；判据在
    # `canvas.tag_registry` / `canvas.tag_service` 里。四条的**状态码不一样**：
    # 装饰器都没有 `@HttpCode`，落按方法给的默认值
    # ——`POST` → 201，`GET`/`PATCH`/`PUT` → 200。**别按"这是读/这是写"去推。**
    #
    # **路由注册顺序**：`PUT tags/order` 与 `PATCH tags/:id` 在方法上就分开了，
    # 不会互相截；`:id` 那条即使先注册，一个 `PUT .../order` 也匹配不到它。
    # 仍然单独留了一条用例（`test_排序不会被_patch_那条_id_路由截走`）——
    # 依赖面核对时点名过这件事，而匹配规则两边不同是**保持就会错**的那类假设。

    @app.get("/api/canvas/tag-registry")
    async def get_tag_registry_route() -> Any:
        """读整份标签名册。（控制器仅转发）

        出网体 **`{registry}`**（控制器多包了一层，服务本身回的是裸名册）。

        **缺名册不算 500**：`get_registry()` 会种子化（七个预置色）并**落盘**，
        因此一次 GET 可能顺带写一次盘。真正的 500 仅限
        一类——名册虽已在盘上却**读不成名册**，外加那条**本文件永远到不了**
        的 `is not initialized`（详见 `CanvasTagRegistryNotInitializedError`）。
        """
        try:
            return {"registry": tags.get_registry()}
        except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
            return canvas_tag_error_response(error)

    @app.post("/api/canvas/tags", status_code=status.HTTP_201_CREATED)
    async def create_canvas_tag_route(request: Request) -> Any:
        """建一个关键字标签。（控制器纯转发）

        成功时回 **201**（装饰器只有 `@Post("tags")`、没有 `@HttpCode`）。
        响应体为 **`{registry, tag}`**——服务返回的 `{registry, tag}` 被控制器原样摊出，
        与 `getTagRegistry` 的"再包一层"做法不同。

        三个入参字段的形状闸见 `_extract_create_tag_request`；不合则回 400
        `INVALID_REQUEST`。CAS 撞车给**结构化 409**（带 `revision`）、重名也给
        **结构化 409**（带 `tagId`）——两条分岔都走 `canvas_tag_error_response`。
        """
        raw = await _read_body_within_limit(request)
        if raw is None:
            return _payload_too_large()
        try:
            payload = json.loads(raw) if raw else {}
        except (ValueError, RecursionError):
            return JSONResponse(status_code=400, content={"code": "INVALID_JSON"})
        message = check_dto_gate(DTO_ROUTE_TAGS_CREATE, payload)
        if message is not None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        body, message = _extract_create_tag_request(payload)
        if body is None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        try:
            mutation = tags.create_tag(name=body["name"], revision=body["revision"])
        except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
            return canvas_tag_error_response(error)
        return {"registry": mutation.registry, "tag": mutation.tag}

    @app.patch("/api/canvas/tags/{tag_id}")
    async def update_canvas_tag_route(tag_id: str, request: Request) -> Any:
        """改一条标签的名字或颜色。（控制器纯转发）

        成功回 **200**（装饰器只有 `@Patch("tags/:id")`）。
        响应体是 **`{registry, tag}`**，形同 POST。

        ⚠️ **`tags/order` 到不了这一条**（HTTP 方法不同）。但**手工**拿一个 id 为 `order`
        的值打 PATCH，就会走到这里，并在 `_find_tag` 处得到 404——这是对的：
        名册中不可能有 id 为 `order` 的标签（id 仅 `color:*` 与 `keyword:*` 两种）。

        三个入参字段的形状闸见 `_extract_update_tag_request`。四条 400 中两条来自
        **服务层的固定消息**（"至少一条标签字段"与"关键字标签没有画布颜色"两句的原文
        在服务层），另两条（不是字符串）在边界层。
        """
        raw = await _read_body_within_limit(request)
        if raw is None:
            return _payload_too_large()
        try:
            payload = json.loads(raw) if raw else {}
        except (ValueError, RecursionError):
            return JSONResponse(status_code=400, content={"code": "INVALID_JSON"})
        message = check_dto_gate(DTO_ROUTE_TAGS_UPDATE, payload)
        if message is not None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        body, message = _extract_update_tag_request(payload)
        if body is None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        try:
            mutation = tags.update_tag(
                tag_id,
                revision=body["revision"],
                name=body["name"],
                color=body["color"],
            )
        except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
            return canvas_tag_error_response(error)
        return {"registry": mutation.registry, "tag": mutation.tag}

    @app.put("/api/canvas/tags/order")
    async def reorder_canvas_tags_route(request: Request) -> Any:
        """整册按入参重排。（控制器仅转发）

        成功回 **200**（装饰器只有 `@Put("tags/order")`）。
        响应体为 **`{registry}`**——形同 GET，**不含 `tag`**。

        ⚠️ **本次应答的顺序可能不同于下一次 GET**，这属于现有行为：应答用的是内存那份
        （入参顺序）；读的一侧会将颜色与关键字**重新归组**。
        缘由记在 `CanvasTags.reorder_tags` 的 docstring 中。

        两个入参字段的形状闸见 `_extract_reorder_tags_request`；`tagIds: []`
        **这一层照样放行**，留给服务那句"必须是全排列"去拒（与 `nodeIds` 的做法刻意相反）。
        """
        raw = await _read_body_within_limit(request)
        if raw is None:
            return _payload_too_large()
        try:
            payload = json.loads(raw) if raw else {}
        except (ValueError, RecursionError):
            return JSONResponse(status_code=400, content={"code": "INVALID_JSON"})
        message = check_dto_gate(DTO_ROUTE_TAGS_ORDER, payload)
        if message is not None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        body, message = _extract_reorder_tags_request(payload)
        if body is None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        try:
            registry = tags.reorder_tags(body["tagIds"], revision=body["revision"])
        except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
            return canvas_tag_error_response(error)
        return {"registry": registry}

    # ── 标签名册：碰资产行的两条 ──────────────────────
    #
    # 这两条与上面四条的分界：**上面四条只碰名册，这两条要读/写资产行**
    # （`metadata.tagIds`）。也是"名册并进 vault.json"那次改判的起因——
    # `DELETE` 那一条**写两边**，拆成两份存储物理上不可能原子。

    async def _count_canvas_nodes_for_assets(asset_ids: list[str]) -> int:
        """画布上有几个节点指着这些资产。

        ⚠️ **空表直接早退，连画布都不读**——与 `focus` 那条空表早退同一种
        形状。这一格**可观察**：`assetCount: 0` 的请求不应去碰画布文件
        （有用例以 spy 钉住）。一旦把早退挪进 `count_canvas_nodes_for_assets` 内部，
        两个调用方就都得多读一次画布才能判断。
        """
        if not asset_ids:
            return 0
        canvas = await service.get_canvas()
        return count_canvas_nodes_for_assets(canvas, asset_ids)

    @app.get("/api/canvas/tags/{tag_id}/impact")
    async def get_canvas_tag_impact_route(tag_id: str) -> Any:
        """删这个标签之前先看看会影响什么。（控制器仅转发）

        成功时回 **200**（装饰器只有 `@Get("tags/:id/impact")`、不带 `@HttpCode`，
        ）。

        响应体为 **`{tagId, assetCount, nodeCount}`**——两个数承载**两种含义**：
        `assetCount` 指"有多少行资产打了该标签"，`nodeCount` 指"画布上多少节点指着
        那些资产"（同一行资产可能被画布上多个节点指向，所以 `nodeCount > assetCount`
        很正常）。用户想知道"删了会影响几处"，答案取后者。

        ⚠️ **次序**：先 `tagged_asset_ids` 再数节点。因此
        若答不上"这个标签是谁"（404），**画布根本没有被读**——把两件事调换顺序，
        一个打错的 id 就会先做一次盘 I/O，再给出同一个 404。

        三样操作**都属于读**：无 CAS，也无 body。
        """
        try:
            asset_ids = tags.tagged_asset_ids(tag_id)
            node_count = await _count_canvas_nodes_for_assets(asset_ids)
        except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
            return canvas_tag_error_response(error)
        return {"tagId": tag_id, "assetCount": len(asset_ids), "nodeCount": node_count}

    @app.delete("/api/canvas/tags/{tag_id}")
    async def delete_canvas_tag_route(tag_id: str, request: Request) -> Any:
        """删一个标签，并把归属从每个相关资产行上剥掉。（控制器仅转发）

        成功回 **200**（装饰器只有 `@Delete("tags/:id")`；状态码分派器
        `getStatusByMethod` 仅对 `POST` 特判 201、其余都取 200）。

        响应体为 **`{ok, tagId, assetCount, nodeCount, registry, updatedAssets}`**——
        将"删前的两个数"（`assetCount` / `nodeCount`）与"删后的两份状态"
        （新名册 / 被改过的资产行）一并返回，客户端一次拿全、无需回查。
        `updatedAssets` 形如 **`{id, tagIds}`**，其中 `tagIds` 是**剥离之后**的那份。

        ⚠️ **控制器先执行了一次预检**：`getTaggedAssetIds` 加
        数节点，**均排在 `deleteTag` 之前**。于是"该 id 不存在"总比 CAS 先开口
        ——一个不存在的 id 配一个过期版本号，得到的是 **404 而非 409**（有用例钉住）。
        预检还顺带决定**画布在读取前就被数过**：名册坏了会在数节点前先炸。

        ⚠️ 这里的 `assetCount` 来自**服务实际改动的行数**（`result.affectedAssetIds.length`），
        而非预检那个数——单写者前提下二者恒等；真有不等的那天，
        用户应相信的是"实际改了几行"。
        """
        raw = await _read_body_within_limit(request)
        if raw is None:
            return _payload_too_large()
        try:
            payload = json.loads(raw) if raw else {}
        except (ValueError, RecursionError):
            return JSONResponse(status_code=400, content={"code": "INVALID_JSON"})
        message = check_dto_gate(DTO_ROUTE_TAGS_DELETE, payload)
        if message is not None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        body, message = _extract_delete_tag_request(payload)
        if body is None:
            return JSONResponse(
                status_code=400,
                content={"code": INVALID_REQUEST_CODE, "message": message},
            )
        try:
            affected_asset_ids = tags.tagged_asset_ids(tag_id)
            node_count = await _count_canvas_nodes_for_assets(affected_asset_ids)
            deletion = tags.delete_tag(tag_id, revision=body["revision"])
        except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
            return canvas_tag_error_response(error)
        return {
            "ok": True,
            "tagId": tag_id,
            "assetCount": len(deletion.affected_asset_ids),
            "nodeCount": node_count,
            "registry": deletion.registry,
            "updatedAssets": deletion.updated_assets,
        }

    # ── 独立路由模块（收口各包自带、统一注册）──────────────────
    #
    # Why 导入写在函数体里、不写文件头：这些模块里用的是 `from server import app
    # as server_app`（**绑模块、不绑属性**），它们要借 `_read_body_within_limit`
    # 这类助手。若在 `app.py` 顶部导入它们，`app` 模块只完成了一半初始化，
    # 当场 `ImportError`。放这里，`app` 已装载完毕。
    #
    # Why 服务不用传参：各模块从 `request.app.state.canvas_service` 取——
    # 这里再建一个 `Canvas` 会开出第二个写者，两份缓存。
    from server.agent_gateway import AgentGateway
    from server.routers.agent_chat_ws import router as agent_chat_ws_router
    from server.routers.asset_center import router as asset_center_router
    from server.routers.asset_center_internal import router as asset_center_internal_router
    from server.routers.asset_preview import router as asset_preview_router
    from server.routers.asset_surface import router as asset_surface_router
    from server.routers.asset_tags import router as asset_tags_router
    from server.routers.asset_tags_batch import router as asset_tags_batch_router
    from server.routers.assets import router as assets_router
    from server.routers.assets_reconcile import router as assets_reconcile_router
    from server.routers.audio_peaks import router as audio_peaks_router
    from server.routers.canvas_references import router as canvas_references_router
    from server.routers.comfyui_editor import router as comfyui_editor_router
    from server.routers.comfyui_inputs import router as comfyui_inputs_router
    from server.routers.comfyui_models import router as comfyui_models_router
    from server.routers.comfyui_runtime import router as comfyui_runtime_router
    from server.routers.comfyui_workflows import router as comfyui_workflows_router
    from server.routers.dependencies import router as dependencies_router
    from server.routers.diagnostics import router as diagnostics_router
    from server.routers.environment_report import router as environment_report_router
    from server.routers.file_writes import router as file_writes_router
    from server.routers.files_by_id import router as files_by_id_router
    from server.routers.files_read import router as files_read_router
    from server.routers.generation import router as generation_router
    from server.routers.generation_metrics import router as generation_metrics_router
    from server.routers.generation_queue import router as generation_queue_router
    from server.routers.generation_task_query import router as generation_task_query_router
    from server.routers.health_probe import router as health_probe_router
    from server.routers.internal_shutdown import router as internal_shutdown_router
    from server.routers.lease_heartbeat import router as lease_heartbeat_router
    from server.routers.luts import router as luts_router
    from server.routers.media_edit import router as media_edit_router
    from server.routers.media_files import router as media_files_router
    from server.routers.memory import router as memory_router
    from server.routers.misc_ops import router as misc_ops_router
    from server.routers.model_catalog import router as model_catalog_router
    from server.routers.nodes_group import router as nodes_group_router
    from server.routers.project_archive import router as project_archive_router
    from server.routers.project_assets import router as project_assets_router
    from server.routers.projects import router as projects_router
    from server.routers.runtime import router as runtime_router
    from server.routers.skills import router as skills_router
    from server.routers.small_routes import create_router as create_small_routes
    from server.routers.text_versions import router as text_versions_router
    from server.routers.thumbnail import router as thumbnail_router
    from server.routers.undo import router as undo_router
    from server.routers.upload_import import router as upload_import_router
    from server.routers.video_playback import router as video_playback_router
    from server.routers.video_stream import router as video_stream_router
    from server.routers.voice_isolation import router as voice_isolation_router
    from server.routers.watermark_config import router as watermark_config_router
    from server.routers.workflow_draft_params import router as workflow_draft_params_router
    from server.routers.workflow_run import router as workflow_run_router

    app.include_router(asset_surface_router)
    app.include_router(asset_tags_router)
    app.include_router(asset_tags_batch_router)
    app.include_router(assets_router)
    app.include_router(nodes_group_router)
    app.include_router(generation_router)
    # Why 这一条要传服务、其余三条不用：它自己是个工厂（`create_router(service)`），
    # 而其余三个是模块级 `router` 对象、从 `request.app.state` 取。
    # **四者都只允许拿这一个 `service`**——再建一个 `Canvas` 就是第二个写者。
    app.include_router(create_small_routes(service))
    # ★★ M8 `GET /files/id/{asset_id}`——**次序是承重的，别把这一行往下挪**：
    # `media_files_router` 的 `/files/{requested_path:path}` 里那个 `path` 转换器**吃斜杠**，
    # 它也能匹配 `/files/id/<assetId>`；Starlette 取**第一个**命中 ⇒ 排到通配路由后面
    # 就等于被它吃掉，同一个请求从 200 真字节变成 404 空体（M8 包两种次序都核对过，
    # 那条行为差分在 `tests/files_by_id_test.py::test_次序判别_两种包含次序是两种行为`）。
    # 盯着**这个注册位**的哨兵是
    # `tests/server/test_app_router_wiring_m8_m9_m10.py::test_create_app_registers_m8_static_file_by_id_route`
    # （它读的是真路由表的先后，不是这段文字）。
    # 旁证：现有行为恰好也是 `id/:assetId`写在 `{*path}`之前。
    app.include_router(files_by_id_router)
    app.include_router(media_files_router)
    app.include_router(file_writes_router)
    app.include_router(files_read_router)
    app.include_router(upload_import_router)
    app.include_router(text_versions_router)
    app.include_router(project_assets_router)
    # M6 资产中心 26 条（b 9 + c 6 + d 4 + e 4 + f 3）——排最后，照 include 块的追加约定。
    app.include_router(asset_center_router)
    # M7 预览 3 条（a 片）+ 引用 3 条（c 片）——b 片 5 条已判死、不建；
    # 排最后，照 include 块的追加约定。
    app.include_router(asset_preview_router)
    app.include_router(canvas_references_router)
    # M10 运营杂项 8 条（a 探针 3 + b 租约与心跳 2 + c 杂项 3）——同样排最后。
    # 三族互不撞路径（探针那三条是 `/api/health` 三个**精确**路径，租约那条
    # `/api/health/suspend-lease` 不会被它们截；i18n / media / web-media 三族在本
    # 路由表里都是新前缀），所以三行之间**没有次序约束**，与 M8 那一行不同。
    app.include_router(health_probe_router)
    # 内部关闭口 1 条（`POST /api/internal/shutdown`）——桌面壳退出用：只认回环来源
    # ＋进程内 nonce（见 `routers/internal_shutdown.py` 模块头）。与健康探针不撞路径，
    # 放这里只为与"内部/探针"一族相邻。
    app.include_router(internal_shutdown_router)
    app.include_router(lease_heartbeat_router)
    app.include_router(misc_ops_router)
    # M9 撤销栈 1 条（`POST /api/operations/undo`）——范围内 148 条的最后一条。
    # 与任何既有路径都不撞，放哪里都行；排最后，照追加约定。
    app.include_router(undo_router)
    # 存储 · 对账触发 1 条（`POST /api/assets/reconcile`，现有行为 ）。
    # Why 次序无所谓（不用像 M8 那样盯注册位）：`/api/assets` 那一族的通配是
    # `GET /api/assets/{folder:path}`，**只在 GET 面上**，碰不到这条 POST。
    # 排最后，照追加约定。
    app.include_router(assets_reconcile_router)
    # 媒体第 1 条：缩略图 1 条操作 / 2 个路由对象（`GET|HEAD /api/thumbnail/{requested_path:path}`，
    # 现有行为 `Get("api/thumbnail/{*filepath}")`；HEAD 是 HEAD→GET 回退，
    # 与 `/files/` 那条同形）。**它自带 `api/thumbnail/` 前缀、不另加 prefix**。
    # Why 次序不承重（不必像 M8 那一行那样盯注册位）——**核对，不是推断**：
    # 四种摆法各打一次（接线位 / `media_files_router` 之前 / 整表末尾 /
    # 整表第 0 位），四种结果原样节相同：命中 → 200 + `image/jpeg` + 5645 字节
    # （配了 ffmpeg 时；没配则那一格是 500 + `FFMPEG_UNAVAILABLE`）；
    # 文件不在 → 业务 404 `{"code":"FILE_NOT_FOUND",…}`（不是框架 404，与摆法无关）。
    # 根因：`{requested_path:path}` 虽然吃斜杠，但全表**没有任何一条路径能匹配
    # `/api/thumbnail/…`**（另两条通配是 `/files/{requested_path:path}` 与
    # `/api/assets/{folder:path}`，前缀不同）。排最后，照追加约定。
    # 盯着"**第一个匹配 `/api/thumbnail/…` 的路由必须是我们这条**"（= 没被任何
    # 排在它前面的通配吃掉）的哨兵是
    # `tests/server/test_app_router_wiring_thumbnail.py::test_create_app_registers_thumbnail_route`。
    app.include_router(thumbnail_router)
    # 媒体第 2 条：视频流 1 条操作 / 2 个路由对象（`GET|HEAD /api/asset/video-stream`，
    # 现有行为 `Get("api/asset/video-stream")` ）——**它自带 `api/asset/`、不另加 prefix**；
    # HEAD 那半是 HEAD→GET 回退，与 `/files/`、`/api/thumbnail/` 两条同形。
    # Why 次序不承重（不必像 M8 那一行那样盯注册位）——**核对，不是推断**：
    # 三种摆法各打一次（整表第 0 位 / `media_files_router` 之前 / 整表末尾），
    # 三份观测值**原样节相同**：命中 → 200 + `video/mp4` + 10889 字节 + `Accept-Ranges: bytes`
    # （配了 ffmpeg 时；没配则那一格是 500 + `FFMPEG_UNAVAILABLE`）；
    # `Range: bytes=0-3` → 206 + `Content-Range: bytes 0-3/10889` + 4 字节；
    # 文件不在 → 业务 404 `{"code":"FILE_NOT_FOUND",…}`；扩展名不对 → 400
    # `VIDEO_STREAM_UNSUPPORTED_TYPE`；越界 → 400 `PATH_TRAVERSAL`。
    # 根因：全表三条吃斜杠的通配（`/files/{requested_path:path}`、`/api/assets/{folder:path}`、
    # `/api/thumbnail/{requested_path:path}`）前缀都碰不到 `/api/asset/…`；核对把全表摊开，
    # 能匹配 `/api/asset/video-stream` 的**恰好两条、都属于本模块**。排最后，照追加约定。
    # ⚠️ 只差一个字母的近邻是 `/api/assets`（资产面那条通配）——将来若有人加一条前缀更短的
    # 通配（如 `/api/asset/{x:path}`），这条就会被吃掉。所以哨兵盯的是
    # 「**第一个**匹配 `/api/asset/video-stream` 的路由必须是我们这条」= **前向保险**，
    # 不是对当下次序的断言：
    # `tests/server/test_app_router_wiring_video_stream.py::test_create_app_registers_video_stream_route`。
    app.include_router(video_stream_router)
    # 媒体第 3 条：播放 1 条操作 / 2 个路由对象（`GET|HEAD /api/asset/video-playback`，
    # 现有行为 `Get("api/asset/video-playback")`，两个查询键 `source` / `maxHeight`
    # 见 ）——**它自带 `api/asset/`、不另加 prefix**；HEAD 那半是
    # HEAD→GET 回退，与 `/files/`、`/api/thumbnail/`、`/api/asset/video-stream` 三条同形。
    # Why 次序不承重（不必像 M8 那一行那样盯注册位）——**核对，不是推断**：
    # 三种摆法各打一次（整表第 0 位 / `media_files_router` 之前 / 整表末尾），
    # 三份观测值**原样节相同**（状态码 / `content-type` / 字节数 / 体 sha256 四项全同）：
    # 没给 `source` → 400 `SOURCE_REQUIRED` + 73 字节；`source=//` → 400
    # `INVALID_PLAYBACK_SOURCE` + 76 字节；文件不在 → 业务 404
    # `{"code":"FILE_NOT_FOUND",…}` + 52 字节；扩展名对但没配 ffmpeg → 500
    # `{"code":"FFMPEG_UNAVAILABLE",…}` + 348 字节；HEAD 那格同状态、0 字节体。
    # 根因：全表三条吃斜杠的通配（`/files/{requested_path:path}`、`/api/assets/{folder:path}`、
    # `/api/thumbnail/{requested_path:path}`）前缀都碰不到 `/api/asset/…`；核对把全表摊开，
    # 能匹配 `/api/asset/video-playback` 的**恰好两条、都属于本模块**，而本模块那两条是
    # **固定路径**（它们的正则匹配全表其它路径 = 零条）。排最后，照追加约定。
    # ⚠️ 只差一个字母的近邻同视频流那条（`/api/assets`，资产面那条通配）——将来若有人加
    # 一条前缀更短的通配（如 `/api/asset/{x:path}`），这条就会被吃掉。所以哨兵盯的是
    # 「**第一个**匹配 `/api/asset/video-playback` 的路由必须是我们这条」= **前向保险**，
    # 不是对当下次序的断言：
    # `tests/server/test_app_router_wiring_video_playback.py::test_create_app_registers_video_playback_route`。
    app.include_router(video_playback_router)
    # 媒体第 4 条：波形 1 条操作 / 2 个路由对象（`GET|HEAD /api/asset/peaks`，
    # 现有行为 `Get("api/asset/peaks")`，两个查询键 `path` / `buckets`
    # 见 ）——**它自带 `api/asset/`、不另加 prefix**；HEAD 那半是
    # HEAD→GET 回退，与 `/files/`、`/api/thumbnail/`、`/api/asset/video-stream`、
    # `/api/asset/video-playback` 四条同形。
    # Why 次序不承重（不必像 M8 那一行那样盯注册位）——**核对，不是推断**：
    # 三种摆法各打一次（整表第 0 位 / `media_files_router` 之前 / 整表末尾），
    # 三份观测值**原样节相同**（状态码 / `content-type` / 字节数 / 体 sha256 四项全同）：
    # 没给 `path` → 400 `PATH_REQUIRED` + 69 字节；`path=../evil.wav` → 400
    # `PATH_TRAVERSAL` + 61 字节；文件不在 → 业务 404 `{"code":"FILE_NOT_FOUND",…}`
    # + 52 字节；扩展名是音频但**没配 ffmpeg** → 500 `{"code":"FFMPEG_UNAVAILABLE",…}`
    # + 348 字节；HEAD 那格同状态、0 字节体。
    # 根因：全表三条吃斜杠的通配（`/files/{requested_path:path}`、`/api/assets/{folder:path}`、
    # `/api/thumbnail/{requested_path:path}`）前缀都碰不到 `/api/asset/…`；核对把全表摊开，
    # 能匹配 `/api/asset/peaks` 的**恰好两条、都属于本模块**，而本模块那两条是
    # **固定路径**（它们的正则匹配全表其它路径 = 零条）。排最后，照追加约定。
    # ⚠️ 只差一个字母的近邻同前两条（`/api/assets`，资产面那条通配）——将来若有人加
    # 一条前缀更短的通配（如 `/api/asset/{x:path}`），这条就会被吃掉。所以哨兵盯的是
    # 「**第一个**匹配 `/api/asset/peaks` 的路由必须是我们这条」= **前向保险**，
    # 不是对当下次序的断言：
    # `tests/server/test_app_router_wiring_audio_peaks.py::test_create_app_registers_audio_peaks_route`。
    app.include_router(audio_peaks_router)
    app.include_router(comfyui_editor_router)
    app.include_router(comfyui_workflows_router)
    app.include_router(generation_queue_router)
    app.include_router(generation_task_query_router)
    app.include_router(model_catalog_router)
    app.include_router(generation_metrics_router)
    app.include_router(comfyui_inputs_router)
    app.include_router(media_edit_router)
    app.include_router(workflow_draft_params_router)
    app.include_router(workflow_run_router)
    app.include_router(luts_router)
    # 收尾三件：人声分离 / 水印开关 / 资产中心 reset。
    # 三条路径都是**固定字面量**、且都自带 `api/` 前缀（不另加 prefix）：E-30
    # `POST /api/speech/voice_isolation`（现有行为，无 `@HttpCode` ⇒ 201）、
    # E-01 `POST /api/watermark/config`（现有行为，显式 200）、
    # D-5 `POST /api/asset-center/internal/reset`（现有行为；`internal/`
    # 是命名约定不是鉴权门，该模块 docstring 引了现有行为那句）。排最后，照追加约定。
    # ⚠️ 三条里 D-5 两支都动真格（默认支改进程 env、`wipe=disk` 支真清根），哨兵只读
    # 路由表、不对它发请求；E-01 首个请求会懒建水印服务（往系统临时目录建一份栅格缓存
    # 目录），哨兵那一枪照实记录了这一处。盯着这三行的哨兵是
    # `tests/server/test_app_router_wiring.py::test_create_app_registers_voice_isolation_route`
    # / `…_watermark_config_route` / `…_asset_center_internal_route`。
    app.include_router(voice_isolation_router)
    app.include_router(watermark_config_router)
    app.include_router(asset_center_internal_router)
    # 技能包八条（`server/routers/skills.py`，现有行为 `SkillsController` ）
    # ——照 `skills.py` 模块 docstring 那两行接线。**本族没有次序承重**：三条 `{name}`
    # 通配都是**三段**路径（`/toggle`、`/files`、`/file-content`），五条固定路径都是
    # **两段**（`/api/skills`、`/runtime`、`/permissions`、`/reload`、`/upload-check`）
    # ——接线当刻核对（真 `create_app()` 摊平）：八条样路径各**恰好 1 条**命中（都是本族），
    # 本族八条正则对全表其余既有路径的样路径**命中 0 条**。排最后，照 include 块的追加约定。
    # 盯着这一行的哨兵是
    # `tests/server/test_app_router_wiring.py::test_create_app_registers_skills_routes`；
    # 路由体与 60 条路由级用例在 `tests/server/test_skills_routes.py`（那边的夹具自挂
    # 路由，测不到"这一行在不在"）。
    app.include_router(skills_router)
    app.include_router(project_archive_router)
    # 依赖图五条（`server/routers/dependencies.py`，现有行为 `DependenciesController`
    # ）——照 `dependencies.py` 模块 docstring 那两行接线。
    # 本族 5 个路由对象 / 5 条操作（三条 GET 带 `{asset_id}`、一条 POST 固定路径、
    # 一条 DELETE 带 `{dependency_id}`；**没有 HEAD**——JSON 路由一律 plain GET，
    # 与 `project_assets` 等同一种形状）。
    # **没有次序承重**：接线当刻核对（真 `create_app()` 摊平路由表 `_iter_registered_routes`，
    # 只建 app、不发请求）——接线前全表 205 个对象、五条样路径**各 0 命中**；接线后全表
    # **210** 个（＋5）、五条样路径**各恰好 1 条**命中（全是 `server.routers.dependencies`，
    # 方法也对上）；反向：本族五条正则对全表其余 52 条带参路由的样路径**命中 0 条**。
    # ⚠️ 接线前那个 205 里已含非本包的增量（O-1 观测值的 197 ＋ O-2 两条 ＋2 ＋ D8-A 三条
    # 及其 HEAD 共 ＋6），不是本笔之前的「裸」值。排最后，照 include 块的追加约定。
    # 盯着这一行的哨兵是
    # `tests/server/test_app_router_wiring_dependencies.py::test_create_app_registers_dependencies_routes`
    # （只读路由表，一个请求都不发——本族一被请求就走资产中心那个懒建服务，会在盘上开真库）；
    # 路由体与 25 条路由级用例（收集口径现量）在 `tests/server/test_dependencies_routes.py`
    # （那边的夹具自挂路由，测不到「这一行在不在」）。
    app.include_router(dependencies_router)
    app.include_router(memory_router)
    # 项目库三条（`server/routers/projects.py`，「多项目／切画布」）：
    # `GET /api/projects`（列）／`POST /api/projects`（建，201）／`POST /api/projects/switch`
    # （同进程换画布）。**本仓自造口**——现有行为这一层住在 Electron 主进程（壳）里，网关侧
    # 没有对应路由（见 `server/projects.py` 模块 docstring 的行为形态表与差异记录）。
    # **没有次序承重**：`/api/projects` 与 `/api/projects/switch` 在本仓路由表里是新前缀，
    # 与既有任何一条都不撞（`/api/` 下没有吃斜杠的 `{x:path}` 通配会截它——
    # 三条通配是 `/files/…`／`/api/thumbnail/…`／`/api/assets/…`）。排最后，照追加约定。
    app.include_router(projects_router)

    # agent 聊天窗的 WS 面（`/ws`，第一包）——现有行为是同一条路径上的
    # `WebSocketGateway`，所以它**住在本 app 上**（不是
    # `entry.py` 那种部署装配）。服务实例挂到 `app.state.agent_gateway`，路由从
    # `websocket.app.state` 取——与其余路由同一条规矩。
    # ⚠️ **Why 服务实例在这里建、不跟 `canvas_service` 那一段并排**（本岗核对）：
    # 那一段在 `app.py` 的 `canvas_service` 那一段附近，往上插行会让 `src/server/app.py` 的 `reorder_canvas_tags_route` 那一处**下游引用**
    # （`web/src/tags/canvasTagsClient.ts` 的注释）当场落空——而那个文件不在本包
    # 允许清单里、改不了。本段整段落在文件后半段，那一处引用一个字节都不动
    # （文档坐标校验闸硬档 0 的核对依据）。
    # **没有次序承重**：`/ws` 是本表唯一的 websocket 路径，与任何 HTTP 路径都不撞
    # （websocket 作用域下 HTTP 路由的 `matches` 一律 NONE，反之亦然）。排最后，照追加约定。
    # 盯着这一行的哨兵是 `tests/server/test_agent_chat_ws.py::test_ws_路由挂在_create_app_上`。
    app.state.agent_gateway = AgentGateway(
        # ★ agent 必须知道自己在哪个项目里（用户拍板「只许当前项目」）。
        # 只给**名字**——工作区目录名＝UI 上那个项目名（`server/projects.py::_entry_for`
        # 的 `name: directory.name` 同口径）；路径不出这一层。
        # Why 是回调：切项目走 `projects.switch_workspace` 的**就地换绑**（同一个
        # `service` 对象），所以每次读到的都是当前那一格；单测不接线时缺省回调
        # ⇒ 不注入项目块（老行为一个字节不变）。
        current_project_name_provider=lambda: service.workspace_dir.name,
    )
    app.include_router(agent_chat_ws_router)

    # ★ 脑地址运行时告知（`POST /api/runtime/opencode-url`，现有行为
    # `RuntimeController.setOpenCodeUrl` ）——桌面壳 plan 出 opencode
    # 端口后 POST 进来；本 app 的 `AgentGateway` 是唯一接收方（同一个实例，见上一行）。
    # **没有次序承重**：`/api/runtime/…` 是新前缀，不与任何吃斜杠的通配相交；
    # 排在这里只为紧挨它的消费方。详见 `server/routers/runtime.py` 模块 docstring。
    app.include_router(runtime_router)

    # ★ 甲（补广播）：**服务端自己写完画布 ⇒ 立刻广播「画布变了」**。
    # 现有行为的形状是两跳：生产点 `this.eventBus.emit("canvas:updated", …)`（ 一族）
    # → `AppGateway.afterInit` 里 `this.eventBus.on("canvas:updated", (update) => this.broadcast(update))`
    # → `broadcast(msg)` 逐客户端 `sendJson`。
    # 本仓没有总线 ⇒ 等价物＝画布服务那条「**服务端自己**写完了」的钩子（判据三条在
    # `Canvas._notify_canvas_changed`）直接接上本 app 的 WS 广播（"发给谁"那一半）。
    # Why 接在这里：`service`（本函数上面那一段建的）与 `app.state.agent_gateway`（上一行）
    # 到这一行才**都在手上**——两个实例分属 create_app 的头尾两段。
    # 撤法：删这一行 ⇒ 回到"帧面只有 agent 收帧、没有广播"（服务侧默认不通知）。
    service.on_canvas_changed(app.state.agent_gateway.broadcast_canvas_changed)

    # 诊断包一条（`POST /api/diagnostics/bundle`）：
    # 本仓自造口、现有行为没有对应路由；`/api/diagnostics/…` 是新前缀，不撞任何吃斜杠的通配；
    # 排最后，照 include 块的追加约定（详见 `server/routers/diagnostics.py` 模块 docstring）。
    app.include_router(diagnostics_router)

    # 环境自检（GET /api/environment）：只记录不拦截；既有「本地轨响亮拒绝」未动。
    app.include_router(environment_report_router)
    app.include_router(comfyui_runtime_router)
    app.include_router(comfyui_models_router)


    # ★ 部署接驳（方案 C）**不在这里**：`create_app` 是对照面——
    # 路由表被 wiring 家族逐对象计数、405/404 语义被合同测试钉住；挂 catch-all
    # mount 会当场搅乱两样（核对：36 条回归红）。生产静态伺服在
    # `server/entry.py` 的 `install_web_serving()`（生产入口独有装配段）。
    return app



# ── 工作区身份守卫（请求期层）────────────────────────────────────────────

from starlette.types import ASGIApp, Receive, Scope, Send  # noqa: E402
from urllib.parse import parse_qsl, urlencode  # noqa: E402

_WORKSPACE_CLAIM_HEX_RE: Final = re.compile(r"^[a-f0-9]{64}$")
_WORKSPACE_CLAIM_HOST_RE: Final = re.compile(
    r"^w-[a-z0-9]{50}\.stardust\.localhost$"
)
_WORKSPACE_INSTANCE_HOST_RE: Final = re.compile(
    r"^wi-[a-f0-9]{32}(?:-g[1-9][0-9]{0,15})?\.stardust\.localhost$"
)
_WORKSPACE_INSTANCE_ID_RE: Final = re.compile(
    r"^[a-f0-9]{8}-[a-f0-9]{4}-[1-8][a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$"
)
_WORKSPACE_IDENTITY_HOST_SUFFIX: Final = ".stardust.localhost"
_WORKSPACE_IDENTITY_HOST_SUFFIXES: Final = (_WORKSPACE_IDENTITY_HOST_SUFFIX,)
_WORKSPACE_IDENTITY_HOST_TOKEN_LENGTH: Final = 50
_WORKSPACE_IDENTITY_QUERY_KEYS: Final = (
    WORKSPACE_IDENTITY_QUERY,
    WORKSPACE_INSTANCE_QUERY,
    WORKSPACE_GENERATION_QUERY,
)
_BASE36_DIGITS: Final = "0123456789abcdefghijklmnopqrstuvwxyz"

_WORKSPACE_IDENTITY_MISMATCH_BODY: Final = {
    "statusCode": 409,
    "error": "Conflict",
    "code": WORKSPACE_IDENTITY_MISMATCH_CODE,
    "message": (
        "The gateway belongs to a different workspace. Refresh the runtime and retry."
    ),
}
_WORKSPACE_IDENTITY_REQUIRED_BODY: Final = {
    "statusCode": 428,
    "error": "Precondition Required",
    "code": WORKSPACE_IDENTITY_REQUIRED_CODE,
    "message": (
        "Workspace identity is required. Refresh the workspace runtime and retry."
    ),
}


@dataclass(frozen=True)
class _WorkspaceGuardConfig:
    """请求期守卫使用的派生身份；claim 为空即整层关闭。"""

    expected_claim: str | None
    expected_claim_hostname: str | None
    expected_instance: str | None
    expected_generation: int | None
    expected_instance_hostname: str | None


def _base36(value: int) -> str:
    if value == 0:
        return "0"
    digits: list[str] = []
    while value:
        value, remainder = divmod(value, 36)
        digits.append(_BASE36_DIGITS[remainder])
    return "".join(reversed(digits))


def _workspace_identity_hostname(claim: str | None) -> str | None:
    """把 64 位 hex 的 claim 映射成 `w-<base36 补足 50 位>.stardust.localhost`。"""
    if not isinstance(claim, str):
        return None
    normalized = trim_text(claim)
    if _WORKSPACE_CLAIM_HEX_RE.fullmatch(normalized) is None:
        return None
    token = _base36(int(normalized, 16)).rjust(
        _WORKSPACE_IDENTITY_HOST_TOKEN_LENGTH, "0"
    )
    return f"w-{token}{_WORKSPACE_IDENTITY_HOST_SUFFIX}"


def _workspace_instance_hostname(
    instance_id: str | None, generation: int | None
) -> str | None:
    """UUID（可带 generation）映射到 `wi-<32hex>[-gN].stardust.localhost`。"""
    if not isinstance(instance_id, str):
        return None
    normalized = trim_text(instance_id).lower()
    if _WORKSPACE_INSTANCE_ID_RE.fullmatch(normalized) is None:
        return None
    if generation is not None and (
        isinstance(generation, bool)
        or not isinstance(generation, int)
        or generation < 1
        or generation > MAX_SAFE_INTEGER
    ):
        return None
    generation_token = "" if generation is None else f"-g{generation}"
    return (
        f"wi-{normalized.replace('-', '')}{generation_token}"
        f"{_WORKSPACE_IDENTITY_HOST_SUFFIX}"
    )


def _is_workspace_identity_hostname(hostname: str | None) -> bool:
    if not isinstance(hostname, str):
        return False
    normalized = trim_text(hostname).lower()
    return (
        _WORKSPACE_CLAIM_HOST_RE.fullmatch(normalized) is not None
        or _WORKSPACE_INSTANCE_HOST_RE.fullmatch(normalized) is not None
    )


def _identity_hostname_key(hostname: str | None) -> str | None:
    """剥掉新旧任一子域后缀后的身份键；比较身份时不会因后缀换代而分裂。"""
    if not isinstance(hostname, str):
        return None
    normalized = trim_text(hostname).lower()
    for suffix in _WORKSPACE_IDENTITY_HOST_SUFFIXES:
        if normalized.endswith(suffix):
            return normalized[: -len(suffix)]
    return normalized


def _normalize_generation(value: Any) -> int | None:
    """`normalizeGeneration`：数字或数字串转成正的安全整数；其余一律 None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        if not _js_number_text(value):
            return None
        number = _js_number(value)
    elif isinstance(value, (int, float)):
        number = _js_number(value)
    else:
        return None
    if number is None or not math.isfinite(number) or not number.is_integer():
        return None
    parsed = int(number)
    return parsed if 0 < parsed <= MAX_SAFE_INTEGER else None


def _normalize_hostname(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = trim_text(value).lower()
    return normalized or None


def _first_header(scope: Scope, name: str) -> str | None:
    target = name.encode("latin-1")
    for header_name, header_value in scope.get("headers", ()):
        if header_name.lower() == target:
            return header_value.decode("latin-1")
    return None


def _hostname_from_scope(scope: Scope) -> str | None:
    host = _first_header(scope, "host")
    if host is None:
        return None
    offset = 0
    if host.startswith("["):
        closing = host.find("]")
        offset = closing + 1 if closing != -1 else 1
    colon = host.find(":", offset)
    return host[:colon] if colon != -1 else host


def _workspace_query_pairs(scope: Scope) -> list[tuple[str, str]]:
    raw = scope.get("query_string", b"")
    if not raw:
        return []
    if isinstance(raw, bytes):
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("latin-1")
    else:
        text = str(raw)
    return parse_qsl(text, keep_blank_values=True)


def _first_query_value(pairs: list[tuple[str, str]], name: str) -> str | None:
    for key, value in pairs:
        if key == name:
            return value
    return None


def _strip_workspace_identity_query(scope: Scope) -> None:
    raw = scope.get("query_string", b"")
    if not raw:
        return
    pairs = _workspace_query_pairs(scope)
    kept = [
        (key, value)
        for key, value in pairs
        if key not in _WORKSPACE_IDENTITY_QUERY_KEYS
    ]
    if len(kept) == len(pairs):
        return
    scope["query_string"] = urlencode(kept).encode("utf-8")


async def _send_workspace_identity_error(
    scope: Scope,
    receive: Receive,
    send: Send,
    *,
    status_code: int,
    body: dict[str, Any],
) -> None:
    logger.warning(
        "workspace identity rejected: code=%s method=%s path=%s",
        body["code"],
        scope.get("method", ""),
        scope.get("path", ""),
    )
    await JSONResponse(status_code=status_code, content=body)(scope, receive, send)


class _WorkspaceGuard:
    """纯 ASGI 的工作区身份守卫（请求路径上不创建任何任务边界）。"""

    def __init__(self, app: ASGIApp, *, config: _WorkspaceGuardConfig) -> None:
        self.app = app
        self._config = config

    async def __call__(
        self, scope: Scope, receive: Receive, send: Send
    ) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        config = self._config
        if not config.expected_claim or scope.get("method", "") == "OPTIONS":
            _strip_workspace_identity_query(scope)
            await self.app(scope, receive, send)
            return

        identity = _read_workspace_request_identity(scope)
        rejection = _workspace_guard_rejection(identity, config)
        if rejection is not None:
            status_code, body = rejection
            await _send_workspace_identity_error(
                scope, receive, send, status_code=status_code, body=body
            )
            return

        _strip_workspace_identity_query(scope)
        await self.app(scope, receive, send)


@dataclass(frozen=True)
class _WorkspaceRequestIdentity:
    """一次请求中读到的身份面：claim、instance、generation 与浏览器标识。"""

    method: str
    header_claim: str | None
    query_claim: str | None
    header_instance: str | None
    query_instance: str | None
    has_header_generation: bool
    header_generation: int | None
    has_query_generation: bool
    query_generation: int | None
    browser_hostname: str | None
    has_browser_identity: bool


def _first_header_compat(scope: Scope, primary: str, legacy: str) -> str | None:
    headers = {
        name.decode("latin-1"): value.decode("latin-1")
        for name, value in scope.get("headers", ())
    }
    return read_header(headers, primary, legacy)


def _read_workspace_request_identity(scope: Scope) -> _WorkspaceRequestIdentity:
    pairs = _workspace_query_pairs(scope)
    raw_header_generation = _first_header_compat(
        scope, PRIMARY_WORKSPACE_GENERATION_HEADER, WORKSPACE_GENERATION_HEADER
    )
    raw_query_generation = _first_query_value(pairs, WORKSPACE_GENERATION_QUERY)
    browser_hostname = _normalize_hostname(_hostname_from_scope(scope))
    return _WorkspaceRequestIdentity(
        method=scope.get("method", ""),
        header_claim=_normalize_claim(
            _first_header_compat(scope, PRIMARY_WORKSPACE_IDENTITY_HEADER, WORKSPACE_IDENTITY_HEADER)
        ),
        query_claim=_normalize_claim(_first_query_value(pairs, WORKSPACE_IDENTITY_QUERY)),
        header_instance=_normalize_claim(
            _first_header_compat(scope, PRIMARY_WORKSPACE_INSTANCE_HEADER, WORKSPACE_INSTANCE_HEADER)
        ),
        query_instance=_normalize_claim(_first_query_value(pairs, WORKSPACE_INSTANCE_QUERY)),
        has_header_generation=raw_header_generation is not None,
        header_generation=_normalize_generation(raw_header_generation),
        has_query_generation=raw_query_generation is not None,
        query_generation=_normalize_generation(raw_query_generation),
        browser_hostname=browser_hostname,
        has_browser_identity=_is_workspace_identity_hostname(browser_hostname),
    )


def _workspace_browser_identity_matches(
    identity: _WorkspaceRequestIdentity, config: _WorkspaceGuardConfig
) -> bool:
    if config.expected_instance_hostname is not None:
        return (
            identity.has_browser_identity
            and _identity_hostname_key(identity.browser_hostname)
            == _identity_hostname_key(config.expected_instance_hostname)
        )
    return (
        identity.has_browser_identity
        and config.expected_claim_hostname is not None
        and _identity_hostname_key(identity.browser_hostname)
        == _identity_hostname_key(config.expected_claim_hostname)
    )


def _workspace_guard_rejection(
    identity: _WorkspaceRequestIdentity, config: _WorkspaceGuardConfig
) -> tuple[int, dict[str, Any]] | None:
    """依身份面返回拒绝（409/428）或 None（表示放行）。"""
    browser_identity_matches = _workspace_browser_identity_matches(identity, config)
    has_explicit_claim = identity.header_claim is not None or identity.query_claim is not None
    has_matching_explicit_lifetime = (
        config.expected_instance is not None
        and config.expected_generation is not None
        and (
            identity.header_instance == config.expected_instance
            or identity.query_instance == config.expected_instance
        )
        and (
            identity.header_generation == config.expected_generation
            or identity.query_generation == config.expected_generation
        )
    )
    requires_complete_lifetime = (
        config.expected_instance is not None
        and config.expected_generation is not None
        and identity.method not in ("GET", "HEAD")
    )

    claim_mismatch = (
        (identity.header_claim is not None and identity.header_claim != config.expected_claim)
        or (identity.query_claim is not None and identity.query_claim != config.expected_claim)
        or (
            identity.header_claim is not None
            and identity.query_claim is not None
            and identity.header_claim != identity.query_claim
        )
    )
    instance_mismatch = (
        (
            config.expected_instance is not None
            and (
                (
                    identity.header_instance is not None
                    and identity.header_instance != config.expected_instance
                )
                or (
                    identity.query_instance is not None
                    and identity.query_instance != config.expected_instance
                )
            )
        )
        or (
            identity.header_instance is not None
            and identity.query_instance is not None
            and identity.header_instance != identity.query_instance
        )
    )
    generation_mismatch = (
        (
            config.expected_generation is not None
            and (
                (
                    identity.has_header_generation
                    and identity.header_generation != config.expected_generation
                )
                or (
                    identity.has_query_generation
                    and identity.query_generation != config.expected_generation
                )
            )
        )
        or (
            identity.header_generation is not None
            and identity.query_generation is not None
            and identity.header_generation != identity.query_generation
        )
    )
    browser_mismatch = identity.has_browser_identity and not browser_identity_matches

    if claim_mismatch or instance_mismatch or generation_mismatch or browser_mismatch:
        return (409, _WORKSPACE_IDENTITY_MISMATCH_BODY)
    if (
        (not has_explicit_claim and not browser_identity_matches)
        or (
            requires_complete_lifetime
            and not browser_identity_matches
            and not has_matching_explicit_lifetime
        )
    ):
        return (428, _WORKSPACE_IDENTITY_REQUIRED_BODY)
    return None


def _workspace_guard_config_from_env() -> _WorkspaceGuardConfig:
    expected_claim = _normalize_claim(os.environ.get(WORKSPACE_CLAIM_ENV))
    expected_instance = _normalize_claim(os.environ.get(WORKSPACE_INSTANCE_ENV))
    expected_generation = _normalize_generation(
        os.environ.get(WORKSPACE_GENERATION_ENV)
    )
    return _WorkspaceGuardConfig(
        expected_claim=expected_claim,
        expected_claim_hostname=(
            _workspace_identity_hostname(expected_claim)
            if expected_claim is not None
            else None
        ),
        expected_instance=expected_instance,
        expected_generation=expected_generation,
        expected_instance_hostname=(
            _workspace_instance_hostname(expected_instance, expected_generation)
            if expected_instance is not None
            else None
        ),
    )


def install_workspace_guard(app: FastAPI) -> None:
    """按当前 env 安装请求期身份守卫（纯 ASGI）。"""
    app.add_middleware(
        _WorkspaceGuard, config=_workspace_guard_config_from_env()
    )


__all__: list[str] = [
    "LICENSE_MOUNT_ENV",
    "create_app",
    "map_error_to_http",
    "parse_include_list",
    "parse_search_fields",
    "save_response_body",
]
