r"""参数草稿口 —— 读取一条工作流的可调参数清单。

| 项目 | 内容 |
|---|---|
| 路由 | `POST /api/comfyui/workflows/draft-parameters` |
| 状态码 | **200**（成功）/ 400 / 404 / 503 / 500 |
| 请求体 | 两个键 `workflow_id` 与 `source_node_id`，**恰给一个** |
| 响应体 | `{workflow_id, workflow_title, source_sha256, draft_parameters}`；降级时多一个 `object_info_stale` |

## 这一件给的是什么

一条工作流的**可调旋钮清单**：每个节点、每个可编辑输入出一条 `{node_id, parameter, label,
control, value, values?, min?, max?, step?, integer?, media_kind?}`；主要消费者是 agent。

## 数据源：提交格式 ＋ 说明书

| 格 | 来源 | 说明 |
|---|---|---|
| 有哪些节点 / 有哪些参数 / 现值 | **提交格式**（`WorkflowLibrary.load().api`：节点＝顶层键、参数＝`inputs` 的字段） | 值直接取提交格式的 `inputs` |
| 类型 / 枚举 / 范围 / 步长 / 标签 | **说明书**（执行机的 `/object_info`，走 `engines/object_info_store`） | 读缓存，缓存失效才向执行机拉取 |

运行库只存**提交格式**（界面格式在入库前的校验里被拒绝，见 `WorkflowLibrary` 的
`_require_submission_format`）⇒ 值只有一种存法：取提交格式的 `inputs`。

## 这一层做什么、不做什么

- **`source_node_id` 支**：按三格闸解析节点绑定的工作流，闸不过回 400；
- **不写 `comfyui.workflow-draft.v1` 槽**：本仓没有 pluginStorage，这一支不写；
- **判 agent 可见性**：只对 `workflow_id` 支判，读口复用
  `read_agent_disabled_workflow_ids`，名单读不了时整支拒；
- **不探活 / 不拉起后端**：只**读缓存 / 取说明书**，拉起执行机是外部的事；
- **不加角色门**：工作区权限由上层统一处理，本路由不重复判。

## agent 可见性门

`workflow_id` 支在取工作流前判一次：可见名单里没有该 id，或名单读不了，整支回 400；
`source_node_id` 支**不查**这一门。

## 失败面（逐格）

| 情况 | 出口 | 判据 |
|---|---|---|
| body 不是「恰一个」（0 个或 2 个；非字符串 / 全空白都算「没给」） | **400** `{code:"INVALID_WORKFLOW_SELECTOR", message:"Provide exactly one of workflow_id or source_node_id"}` | 两个键 trim 后计数 |
| 只给了 `source_node_id`：节点没绑 comfyui 工作流 | **400** ＋ `The selected canvas node is not bound to a local ComfyUI workflow` | 三格闸不通过 |
| `workflow_id` 支、该条不在可见名单里（或名单读不了） | **400** `{code:"WORKFLOW_NOT_AGENT_ENABLED", message:"Workflow is not enabled for Agent use"}` | 可见名单判据；`source_node_id` 支不查 |
| `workflow_id` 不在库里 | **404** `{code:"WORKFLOW_NOT_FOUND", message:"Workflow not found"}` | 库自己列出的 id 集合 |
| 说明书拿不到、且盘上没有可用的旧缓存 | **503** `{code:"OBJECT_INFO_UNAVAILABLE", message:<原始错误文本>}` | 无缓存且拉不到 ⇒ 明确失败，不降级 |
| 库层 / 盘面其它失败 | **500** `{code:"INTERNAL_ERROR", message:<原始错误文本>}` | 本仓统一出口（`server/http_errors.error_response`，500 必记日志） |

**体形状**：错误体一律本仓约定 `{code, message}`，不随请求形态变化。

## 接线（给接线包，本模块**不碰** `src/server/app.py`）

```python
from server.routers.workflow_draft_params import router as workflow_draft_params_router
app.include_router(workflow_draft_params_router)
```

⚠ **次序有讲究**：本条路径是 `/api/comfyui/workflows/draft-parameters`，而详情路由是
`/api/comfyui/workflows/{workflow_id}`——后者是一个**能吃下前者**的通配段。Starlette 按
**加入次序**匹配，所以**先挂本 router**。
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from collections.abc import Mapping
from typing import Any, Final

from fastapi import APIRouter, Request

from canvas.json_finite import finite_json_value
from canvas.value_semantics import trim_text
from engines.comfyui_client import ComfyUIClient
from engines.object_info_store import ObjectInfoStore, ObjectInfoUnavailableError
from engines.workflow_library import NODE_KEY_CLASS_TYPE, NODE_KEY_INPUTS, WorkflowLibrary

# ★ 编码口径与 404 体直接复用详情路由的两个助手（本模块只读、不改那个文件）：
# `_json_response` 是「按 `JSON.stringify` 语义出网」的**唯一**实现（孤代理那一格也在
# 里面），`_not_found` 保证与详情路由**同码同文**。同一语义只留一处实现，
# 第二份拷贝迟早与第一份分岔。
from server.http_errors import error_response
from server.routers.comfyui_workflows import (
    NOT_AGENT_ENABLED_MESSAGE, _agent_enabled_for, _binding_error_response, _display_name_for, _json_response, _not_found, _PreflightError, _resolve_bound_node, read_agent_disabled_workflow_ids, read_workflow_display_metadata)  # noqa: E501

logger = logging.getLogger(__name__)

router = APIRouter()

# ── 路径与状态码 ────────────────────────────────────────────────────────
# 完整路径由前缀 `/api/comfyui` 与资源段 `workflows/draft-parameters` 拼成；
# 资源段不带前导斜杠。
DRAFT_PARAMETERS_PATH: Final = "/api/comfyui/workflows/draft-parameters"

# 成功恒 200：本路由显式声明 200，不使用框架对 POST 的默认 201。
SUCCESS_STATUS_CODE: Final = 200

# ── 请求体（只认这两个键）────────────────────────────────────────────────

KEY_WORKFLOW_ID: Final = "workflow_id"
KEY_SOURCE_NODE_ID: Final = "source_node_id"

# ── 响应外层（本路由自加一格降级标）──────────────────────────────────────

KEY_WORKFLOW_TITLE: Final = "workflow_title"
KEY_SOURCE_SHA256: Final = "source_sha256"
KEY_DRAFT_PARAMETERS: Final = "draft_parameters"
# ★ 本路由自加：说明书的降级标，字段名由本路由确定。
# **只在真的时候出现**——新鲜且未退化时外层只有四键，不多一格。
KEY_OBJECT_INFO_STALE: Final = "object_info_stale"

# ── 清单每项的键（与键序）────────────────────────────────────────────────

KEY_NODE_ID: Final = "node_id"
KEY_PARAMETER: Final = "parameter"
KEY_LABEL: Final = "label"
KEY_CONTROL: Final = "control"
KEY_VALUE: Final = "value"
KEY_VALUES: Final = "values"
KEY_MIN: Final = "min"
KEY_MAX: Final = "max"
KEY_STEP: Final = "step"
KEY_INTEGER: Final = "integer"
KEY_MEDIA_KIND: Final = "media_kind"

# ── `control` 六档 ──────────────────────────────────────────────────────

CONTROL_MEDIA: Final = "media"
CONTROL_ENUM: Final = "enum"
CONTROL_BOOLEAN: Final = "boolean"
CONTROL_NUMBER: Final = "number"
CONTROL_TEXTAREA: Final = "textarea"
CONTROL_TEXT: Final = "text"

# ── 说明书里那两段的键名 ────────────────────────────────────────────────

KEY_INPUT: Final = "input"
KEY_REQUIRED: Final = "required"
KEY_OPTIONAL: Final = "optional"
KEY_OPTIONS: Final = "options"

# ── 装配时的几条判据 ────────────────────────────────────────────────────

# 装配时的第一道跳过：参数名恰是这一串。
UPLOAD_PARAMETER_NAME: Final = "upload"

# 枚举值两处都截到 500 个。
ENUM_VALUES_MAX: Final = 500

# 末档那条正则（`positive_prompt` / `negative_prompt` / `prompt` / `text`，不区分大小写）。
# ⚠ **`$` 换成了 `\Z`**：JS 的 `$`（不带 `m`）只认**串尾**，Python 的 `$` 还认「末尾换行之前」
# ⇒ 直接使用 `$` 会让 `"prompt\n"` 在 Python 这边命中、在 JS 那边不命中。
# ⚠ `/i` 用 `re.IGNORECASE`：同款处置见 `canvas/placeholder_lifecycle.py` 的 `is_informative_failure_message`（`str.lower()`）
# （两者都是 Unicode 默认大小写映射）。
PROMPT_PARAMETER_PATTERN: Final = re.compile(
    r"(?:^|[._])(?:positive_prompt|negative_prompt|prompt|text)\Z", re.IGNORECASE
)

# ── 媒体那两族判据 ──────────────────────────────────────────────────────

COMMON_MEDIA_INPUT_NAMES: Final = ("file", "filename", "filepath", "path", "source")

MEDIA_KINDS: Final = ("image", "audio", "video")

MEDIA_INPUT_NAMES: Final[dict[str, frozenset[str]]] = {
    "image": frozenset({"image", "image_path", *COMMON_MEDIA_INPUT_NAMES}),
    "audio": frozenset({"audio", "audio_path", *COMMON_MEDIA_INPUT_NAMES}),
    "video": frozenset({"video", "video_path", *COMMON_MEDIA_INPUT_NAMES}),
}

# 上传标那几个键。
MEDIA_UPLOAD_FLAG_SUFFIX: Final = "_upload"

# 节点类型属别那几个子串——**小写后**比。
MEDIA_NODE_KIND_SUBSTRINGS: Final[tuple[tuple[str, str], ...]] = (
    ("loadimage", "image"),
    ("loadaudio", "audio"),
    ("loadvideo", "video"),
)

# ── 错误码与消息 ────────────────────────────────────────────────────────

# 「恰一个」那一格的错误码与消息；消息文本是对外契约的一部分。
EXACTLY_ONE_CODE: Final = "INVALID_WORKFLOW_SELECTOR"
EXACTLY_ONE_MESSAGE: Final = "Provide exactly one of workflow_id or source_node_id"

# 两个 400 码都用本路由自己的（同族路由各用各的错误码）：`source_node_id` 闸的消息
# 复用 `comfyui_workflows._resolve_bound_node` 里的那一份，agent 门复用
# `NOT_AGENT_ENABLED_MESSAGE`——本模块不复制第二份消息。
INVALID_SOURCE_NODE_CODE: Final = "INVALID_SOURCE_NODE"
WORKFLOW_NOT_AGENT_ENABLED_CODE: Final = "WORKFLOW_NOT_AGENT_ENABLED"

# 说明书拿不到且无缓存可降级。
OBJECT_INFO_UNAVAILABLE_CODE: Final = "OBJECT_INFO_UNAVAILABLE"


# ── 接缝 ────────────────────────────────────────────────────────────────


def build_object_info_store() -> ObjectInfoStore:
    """本路由要用的说明书缓存 —— **接缝**：启动挂点 / 部署件 / 测试都从这一处进。

    Why 留这一个口而不是在路由里直接 `ObjectInfoStore()`：
    ① 测试要把它换成"带假执行机（`httpx.MockTransport`）的 store"，而别的部分一行不换
    （测试全部 mock、不连网）；② 将来的启动挂点要拉**同一份**缓存，
    落点与参数必须与这里一致，所以它得是一个**可以被指到的**名字。
    """
    return ObjectInfoStore(client=ComfyUIClient())


# ── 路由 ────────────────────────────────────────────────────────────────


@router.post(DRAFT_PARAMETERS_PATH)
async def draft_parameters_route(request: Request) -> Any:
    """一条工作流的可调旋钮清单。

    流程：两键各自 trim → 「恰一个」闸 → 解选择子
    （`source_node_id` 支走三格闸）→ agent 可见性门（只 `workflow_id` 支）→ 取工作流装配。
    """
    payload = await _read_body_object(request)
    workflow_id = _body_text(payload, KEY_WORKFLOW_ID)
    source_node_id = _body_text(payload, KEY_SOURCE_NODE_ID)

    # 「恰一个」闸：**0 个与 2 个同一格**；非字符串 / 全空白在上一句已是空串。
    if (1 if workflow_id else 0) + (1 if source_node_id else 0) != 1:
        return _json_response(400, {"code": EXACTLY_ONE_CODE, "message": EXACTLY_ONE_MESSAGE})
    if not workflow_id:
        # `source_node_id` 支：三格闸解出绑定工作流；与工作流预检接口同一支、
        # 同一句 400。
        try:
            workflow_id, _bound_node = await _resolve_bound_node(request, source_node_id)
        except _PreflightError as error:
            return _binding_error_response(error, INVALID_SOURCE_NODE_CODE)
        except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
            return error_response(error, context="comfyui-workflow-draft-parameters-canvas")

    # agent 可见性门：**只查 `workflow_id` 支**；`source_node_id` 支不查。
    if not source_node_id and not _agent_enabled_for(workflow_id, read_agent_disabled_workflow_ids()):
        return _json_response(400, {"code": WORKFLOW_NOT_AGENT_ENABLED_CODE, "message": NOT_AGENT_ENABLED_MESSAGE})

    library = WorkflowLibrary()
    try:
        summaries = {item.workflow_id: item for item in library.list_workflows()}
        summary = summaries.get(workflow_id)
        if summary is None:  # 存在性判据＝"库自己列出的 id 集合"，与详情路由同一判据
            return _not_found()
        workflow = library.load(workflow_id)
        # 显示覆盖读一次、传进去（与详情路由的 `_row` 同一条；不在循环里、这里只此一处）。
        overrides = read_workflow_display_metadata()
        display_name = _display_name_for(overrides, workflow_id)
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-workflow-draft-parameters")

    try:
        snapshot = await build_object_info_store().read()
    except ObjectInfoUnavailableError as error:
        logger.error("参数草稿：%s", error)
        return _json_response(
            503, {"code": OBJECT_INFO_UNAVAILABLE_CODE, "message": str(error)}
        )
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="comfyui-workflow-draft-parameters-object-info")

    items, degraded = collect_draft_parameters(workflow.api, snapshot.object_info)
    body: dict[str, Any] = {
        KEY_WORKFLOW_ID: summary.workflow_id,
        # 显示覆盖优先、缺了退回工作流自身的显示名。
        KEY_WORKFLOW_TITLE: summary.display_name if display_name is None else display_name,
    }
    # ★ 键序：条件键 `source_node_id` 插在 title 后、降级标在最末。
    if source_node_id:
        body[KEY_SOURCE_NODE_ID] = source_node_id
    body[KEY_SOURCE_SHA256] = _source_sha256(workflow.api)
    body[KEY_DRAFT_PARAMETERS] = items
    if snapshot.stale or degraded:
        # ①缓存这份是降级来的 ／ ②说明书缺节点类——两种处境同一句话：这份说明书不全可信。
        body[KEY_OBJECT_INFO_STALE] = True
    return _json_response(SUCCESS_STATUS_CODE, body)


# ── 请求体那两格 ─────────────────────────────────────────────────────────


async def _read_body_object(request: Request) -> Mapping[str, Any]:
    """把 body 当**一个不透明对象**收，不做 DTO 类型校验。

    读不出来（不是 JSON）或不是对象 ⇒ 回空表 ⇒ 两键都算"没给"⇒ 400；
    非对象值（`5` / `"x"` / `[...]`）取不到键，与"没给"走同一出口。
    """
    try:
        payload = await request.json()
    except Exception as error:  # noqa: BLE001 — 不是 JSON 也是一种"体不成立"
        logger.warning("参数草稿：请求体不是 JSON（%s）——按「两个都没给」处理", error)
        return {}
    if not isinstance(payload, Mapping):
        logger.warning(
            "参数草稿：请求体不是对象（实际是 %s）——按「两个都没给」处理",
            type(payload).__name__,
        )
        return {}
    return payload


def _body_text(payload: Mapping[str, Any], key: str) -> str:
    """取字符串值并 trim；不是字符串就回空串。

    ★ `trim` 用 `trim_text`（`src/canvas/value_semantics.py` 的 `trim_text`）：JS 与 Python 认的空白字符集
    **双向不同**（JS 多认 U+FEFF、不认 U+0085）——若照 `str.strip()` 走，
    `{"workflow_id": "\\ufeff"}` 会变成一个**真的** id 去查盘，而正确行为是 400。
    """
    value = payload.get(key)
    if not isinstance(value, str):
        return ""
    return trim_text(value)


# ── 落盘指纹（`sha256`）─────────────────────────────────────────────


def _source_sha256(api: Mapping[str, Any]) -> str:
    """`sha256(紧凑 JSON 文本)` 的小写 hex。

    ★ **被算对象是提交格式本体**：运行库只有提交格式，所以直接对提交格式的
    `api` 做紧凑序列化后取 sha256。算法固定为"紧凑 JSON 文本的 sha256"，
    不因工作流在盘上的字节形式而变。
    这样同一份提交格式无论从哪里载入，指纹都稳定。

    - 紧凑分隔（不插空格）：同款处置见 `canvas/undo.py` 的 `json_text`；
    - 先过 `finite_json_value`（非有限数写成 `null`——`json.dumps` 默认写裸 `NaN`，
      那**不是合法 JSON**）：那条规则只有一处实现
      （`src/canvas/json_finite.py` 的 `finite_json_value`），这里不重复实现；
    - 编不出来的是孤代理，用 `backslashreplace` 转成 `\\ud800` —— 与合法 JSON
      的转义形状一致（同一处置见 `server/routers/comfyui_workflows.py` 的
      `_json_response`）。
    """
    text = json.dumps(
        finite_json_value(api), ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha256(text.encode("utf-8", errors="backslashreplace")).hexdigest()


# ── 装配：一条工作流 ＋ 一份说明书 → 旋钮清单 ─────────────────────────────


def collect_draft_parameters(
    api: Mapping[str, Any], object_info: Mapping[str, Any]
) -> tuple[list[dict[str, Any]], bool]:
    """把工作流 ＋ 说明书装配成旋钮清单。

    回 `(清单, 有没有退化)`：第二个是"至少有一个节点类**不在**说明书里"——调用方据此挂
    那个降级标（说明书缺节点不炸整张，只是这一条不可全信）。

    ## 遍历次序与数据源

    按提交格式的**键序**走节点，按每个节点 `inputs` 的**键序**走参数；
    每个参数在说明书里查一次定义（查不到就是"退化"那一支，见下）。
    值来自提交格式的 `inputs`，一次遍历即可覆盖全部可编辑输入。
    同一份 `inputs` 既给参数名，也给当前值。

    ## 三处跳过

    1. 参数名恰是 `"upload"`；
    2. 值不是 `null` / 字符串 / 数 / 布尔 ⇒ 不进草稿——
       ★ 连线在提交格式里是**数组**（`["4", 0]`），对象是**对象**，两样都被这一道挡住；
    3. `inputs` 不是对象 ⇒ 整个节点跳过（库层只保证 `class_type` 那一格，
       见 `WorkflowLibrary` 的 `_require_submission_format`）——这是**防御**，
       不是第二套格式判断。

    ## "说明书里没有这个节点"不是错误

    定义查不到 ⇒ 后面那些格全部落空（`values` / `min` / `max` / `step` / `integer` /
    `media_kind` 都不带，`label` 退参数名），`control` **照六档逐档判**——
    其中三档本来就不看说明书（`media` 看节点类型属别＋参数名白名单、`boolean` 与
    `number` 看值本身），所以退化**不等于无条件 `text`**；别的参数不受影响。
    """
    items: list[dict[str, Any]] = []
    degraded = False

    for node_id, raw_node in api.items():
        if not isinstance(raw_node, Mapping):
            # 库层已保证每个顶层成员是节点对象；走到这儿说明是**手搓**的 Workflow
            # （`workflow_library.py` 的 `inject` 那边有同一条防御）。
            logger.warning("参数草稿：节点 %r 不是对象，跳过", node_id)
            continue
        class_type = raw_node.get(NODE_KEY_CLASS_TYPE)
        inputs = raw_node.get(NODE_KEY_INPUTS)
        if not isinstance(inputs, Mapping):
            logger.debug("参数草稿：节点 %r 没有可用的 inputs，跳过", node_id)
            continue
        # ★ 只判"能不能当字典的键"（说明书是按类名索引的）：`class_type` 是不是合法字符串
        # 由库层说了算（`_require_submission_format`），这里不重判。
        if not isinstance(class_type, str):
            definition_for_node: Mapping[str, Any] = {}
            node_known = False
        else:
            node_info = _as_record(object_info.get(class_type))
            node_known = node_info is not None
            definition_for_node = node_info or {}
        if not node_known:
            degraded = True
            logger.info(
                "参数草稿：说明书里没有节点类 %r（节点 %r）——该节点参数按退化处理",
                class_type,
                node_id,
            )

        for parameter, value in inputs.items():
            if parameter == UPLOAD_PARAMETER_NAME:
                continue
            if not _is_draft_scalar(value):
                continue
            definition = _input_definition(definition_for_node, parameter)
            items.append(
                _draft_item(str(node_id), class_type, parameter, value, definition)
            )

    return items, degraded


def _draft_item(
    node_id: str,
    class_type: Any,
    parameter: str,
    value: Any,
    definition: Any,
) -> dict[str, Any]:
    """一条参数 → 草稿里那一项。"""
    definition_array = definition if isinstance(definition, list) else []
    input_type = definition_array[0] if definition_array else None
    options = _as_record(definition_array[1] if len(definition_array) > 1 else None) or {}

    media_kind = _draft_parameter_media_kind(class_type, parameter, options)
    values = _draft_parameter_enum_values(definition_array)

    item: dict[str, Any] = {
        KEY_NODE_ID: node_id,
        KEY_PARAMETER: parameter,
        KEY_LABEL: _draft_label(options, parameter),
        KEY_CONTROL: _draft_control(value, input_type, options, parameter, media_kind, values),
        KEY_VALUE: value,
    }
    if values:
        item[KEY_VALUES] = values
    for name in (KEY_MIN, KEY_MAX, KEY_STEP):
        candidate = _finite_option(options, name)
        if candidate is not None:
            item[name] = candidate
    if input_type == "INT":
        # ★ `INT` 输入带值时**恒为 `true`**，没有 `false` 那一格。
        item[KEY_INTEGER] = True
    if media_kind:
        item[KEY_MEDIA_KIND] = media_kind
    return item


def _draft_control(
    value: Any,
    input_type: Any,
    options: Mapping[str, Any],
    parameter: str,
    media_kind: str | None,
    values: list[str],
) -> str:
    """`control` 六档的判定链，按下列次序取第一个命中的档。

    1. `media`：参数已判出媒种；
    2. `enum`：枚举值非空；
    3. `boolean`：值是布尔，或说明书声明 `BOOLEAN`；
    4. `number`：值是数，或说明书声明 `INT` / `FLOAT`；
    5. `textarea`：选项 `multiline` 为真，或参数名命中提示词正则；
    6. `text`：其余情况。

    ⚠ 第 4 档不能写成 `isinstance(value, (int, float))`：
    Python 里 `bool` 是 `int` 的子类 ⇒ 不排掉它，一个布尔值会先被算成数，
    `boolean` 那一档就永远轮不到。
    判定只看值与选项，不依赖说明书是否命中节点。
    """
    if media_kind:
        return CONTROL_MEDIA
    if values:
        return CONTROL_ENUM
    if isinstance(value, bool) or input_type == "BOOLEAN":
        return CONTROL_BOOLEAN
    if _is_js_number(value) or input_type in ("INT", "FLOAT"):
        return CONTROL_NUMBER
    if options.get("multiline") is True or PROMPT_PARAMETER_PATTERN.search(parameter):
        return CONTROL_TEXTAREA
    return CONTROL_TEXT


def _draft_label(options: Mapping[str, Any], parameter: str) -> str:
    """取标签：优先 `label`，缺失时用 `display_name`；trim 后非空才采用。

    `label` 只有 `null` / 缺键才轮到 `display_name`（空串**不**轮）；
    拿到候选之后，trim 为空则退回参数名——"看不见就不算数"。
    """
    candidate = options.get("label")
    if candidate is None:
        candidate = options.get("display_name")
    if isinstance(candidate, str) and trim_text(candidate):
        return trim_text(candidate)
    return parameter


def _draft_parameter_enum_values(definition_array: list[Any]) -> list[str]:
    """取枚举值——两支，**两处都截到 500 个**。

    - 数组型定义（`[["euler","dpmpp_2m"], {...}]`）⇒ 取其中的字符串元素；
    - 否则看 `definition[1].options`：字符串直接用、对象取 `.key`，其余丢掉。
    """
    if not definition_array:
        return []
    input_type = definition_array[0]
    if isinstance(input_type, list):
        return [value for value in input_type if isinstance(value, str)][:ENUM_VALUES_MAX]
    options = _as_record(definition_array[1] if len(definition_array) > 1 else None)
    raw_options = options.get(KEY_OPTIONS) if options is not None else None
    if not isinstance(raw_options, list):
        return []
    values: list[str] = []
    for entry in raw_options:
        if isinstance(entry, str):
            values.append(entry)
            continue
        key = (_as_record(entry) or {}).get("key")
        if isinstance(key, str):
            values.append(key)
    return values[:ENUM_VALUES_MAX]


def _draft_parameter_media_kind(
    class_type: Any, parameter: str, options: Mapping[str, Any]
) -> str | None:
    """判媒种：上传标优先，其次节点类型属别。"""
    for kind in MEDIA_KINDS:
        if options.get(f"{kind}{MEDIA_UPLOAD_FLAG_SUFFIX}") is True:
            return kind
    return _comfy_input_media_kind(class_type, parameter, options)


def _comfy_input_media_kind(
    class_type: Any, parameter: str, options: Mapping[str, Any]
) -> str | None:
    """按输入名与节点类型判媒种。

    先看**节点类型属别**（类名里含 `loadimage` / `loadaudio` / `loadvideo`）——
    属别为空就直接返回 `None`，**不是**「看参数名」那一支。
    属别有了再看：该媒种的上传标为真 **或** 参数名（小写）落在该媒种的白名单里。
    """
    if not isinstance(class_type, str):
        return None
    media_kind = _comfy_media_node_kind(class_type)
    if media_kind is None:
        return None
    normalized = parameter.lower()
    if options.get(f"{media_kind}{MEDIA_UPLOAD_FLAG_SUFFIX}") is True:
        return media_kind
    return media_kind if normalized in MEDIA_INPUT_NAMES[media_kind] else None


def _comfy_media_node_kind(class_type: str) -> str | None:
    """类名 → 媒种：**小写后找子串**，按 `MEDIA_NODE_KIND_SUBSTRINGS` 的次序。

    小写转换直接用 `str.lower()`：它与 JS 的大小写转换都是 Unicode 默认大小写映射
    （同款处置见 `canvas/placeholder_lifecycle.py` 的 `is_informative_failure_message`）。
    """
    normalized = class_type.lower()
    for substring, media_kind in MEDIA_NODE_KIND_SUBSTRINGS:
        if substring in normalized:
            return media_kind
    return None


def _input_definition(node_info: Mapping[str, Any], parameter: str) -> Any:
    """在说明书的 `input.required` / `input.optional` 里查这条输入的**原始定义**。

    查找次序：`required` 在前、`optional` 在后；只取第一个命中的定义，
    ⇒ **同名时 `required` 赢**。
    查不到回 `None`（"退化"那一支）。
    """
    input_info = _as_record(node_info.get(KEY_INPUT))
    if input_info is None:
        return None
    for section in (KEY_REQUIRED, KEY_OPTIONAL):
        entries = _as_record(input_info.get(section))
        if entries is None:
            continue
        if parameter in entries:
            return entries[parameter]
    return None


# ── 小判据 ──────────────────────────────────────────────────────────────


def _as_record(value: Any) -> Mapping[str, Any] | None:
    """是对象就原样给，否则 `None`。

    判据是「值不为 `None` 且是映射」；数组不是映射，因此自然被排除。
    在 JSON 值域里，这等价于"是字典"——对象原样返回，其余一律 `None`。
    """
    return value if isinstance(value, Mapping) else None


def _is_js_number(value: Any) -> bool:
    """是整数或浮点数才为真（**布尔不算**——`bool` 是 `int` 的子类，必须先排除）。"""
    if isinstance(value, bool):
        return False
    return isinstance(value, (int, float))


def _is_draft_scalar(value: Any) -> bool:
    """值是否可进草稿：`null` / 字符串 / 数 / 布尔才要。

    ⇒ 数组（连线 `["4", 0]`）与对象一律不进草稿。
    """
    return value is None or isinstance(value, (str, int, float, bool))


def _finite_option(options: Mapping[str, Any], name: str) -> float | None:
    """是有限数才回值，否则 `None`（那一格就不写）。

    ## 两个方向的分岔都在这里（都不许裸穿）

    1. **`json.loads` 收裸 `NaN` / `Infinity` 字面量**（标准 JSON 不收）⇒
       非有限数一律**省略该格**；这是 `math.isfinite` 那一半不能省的原因。
    2. **超界整数**：`json.loads` 给的是**任意精度 `int`**，而
       `math.isfinite(10**400)` 会抛 `OverflowError`（`int too large to convert to float`）
       ⇒ 必须在这里收住，否则会从装配那一步裸穿到框架兜底
       （笼统 500、连本仓的 `{code,message}` 都不是）。
       收住之后这一格与有限数分支同出口：**省略该格**。

    ⚠ **不换算成双精度**：本模块的数保持任意精度，所以
    `10**20+1` 这类"双精度表示不了"的值不在这里处理——那是"`int` 值域 vs
    双精度"的分岔，`canvas/json_finite.py` 的 `finite_json_value` 说明它归调用方在传入前挡；
    本函数不假装处理。
    这里只做一件事：**别让它把整张打成 500**。
    """
    candidate = options.get(name)
    if not _is_js_number(candidate):
        return None
    try:
        finite = math.isfinite(candidate)
    except OverflowError:
        # 超出双精度能表示的范围 ⇒ 按 `Infinity` 处理 ⇒ 不是有限数。
        logger.debug("边界 %s=%r 超出双精度范围，按 Infinity 处理（省略该格）", name, candidate)
        return None
    return candidate if finite else None


__all__ = [
    "COMMON_MEDIA_INPUT_NAMES",
    "CONTROL_BOOLEAN",
    "CONTROL_ENUM",
    "CONTROL_MEDIA",
    "CONTROL_NUMBER",
    "CONTROL_TEXT",
    "CONTROL_TEXTAREA",
    "DRAFT_PARAMETERS_PATH",
    "ENUM_VALUES_MAX",
    "EXACTLY_ONE_CODE",
    "EXACTLY_ONE_MESSAGE",
    "KEY_CONTROL",
    "KEY_DRAFT_PARAMETERS",
    "KEY_INTEGER",
    "KEY_LABEL",
    "KEY_MAX",
    "KEY_MEDIA_KIND",
    "KEY_MIN",
    "KEY_NODE_ID",
    "KEY_OBJECT_INFO_STALE",
    "KEY_PARAMETER",
    "KEY_SOURCE_NODE_ID",
    "KEY_SOURCE_SHA256",
    "KEY_STEP",
    "KEY_VALUE",
    "KEY_VALUES",
    "KEY_WORKFLOW_ID",
    "KEY_WORKFLOW_TITLE",
    "MEDIA_INPUT_NAMES",
    "MEDIA_KINDS",
    "MEDIA_NODE_KIND_SUBSTRINGS",
    "MEDIA_UPLOAD_FLAG_SUFFIX",
    "OBJECT_INFO_UNAVAILABLE_CODE",
    "PROMPT_PARAMETER_PATTERN",
    "SUCCESS_STATUS_CODE",
    "UPLOAD_PARAMETER_NAME",
    "build_object_info_store",
    "collect_draft_parameters",
    "draft_parameters_route",
    "router",
]
