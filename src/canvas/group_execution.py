"""群组重跑执行器：`POST api/canvas/execute-group` 的服务层实现。
服务层入口是 `CanvasGroupExecutor`；分层规划交给模块顶部的纯函数
（`is_reexecutable_generation_node` / `build_adjacency` / `topo_sort_levels` /
`group_by_level` / `resolve_executable_layers`）。控制器不在此处——路由在
`server/routers/generation.py`。
## ★ 引擎边界（开篇先把这条讲清楚）
本路由会调用**外部生成引擎**，但「模型推理」不在实现范围内：
- **引擎的调用方式归我们管**：dispatch 的载荷拼装、backend 三级定夺、
outcome 的翻译、失败归一化、事件载荷拼装——边界内统一按原样；
- **引擎本体不归我们**：不接真引擎、不做推理。替身落在**调用点的接口形态**
（`GenerateEngine` / `TextEngine` / `Assets` 三个 Protocol，见模块底部），
测试注入替身；替身记录载荷，并按测试设定返回出参形态。
三个运行环境缺口（沿用既有记录方式）：
1. **事件总线**：`eventBus.emit` 两处——载荷拼装完整实现，emit 降为注入位置；
2. **遥测缺口**：`withRequestSource` 调用点——此处直接调引擎；
3. **引用物化缺口**：`canvasReferences.prepare`——做成注入位置。
## 四套状态集互不相同，别混用
`NON_RESUBMITTABLE_STATUS`（5 态：`pending` / `generating` / `loading` 及
`recoverable_error` / `status_unknown`）；另三套是 `IN_FLIGHT_PLACEHOLDER_STATUSES`（3 态）、
`ERROR_STATUSES`（3 态）与 `GUARDED_GENERATION_STATUSES`（4 态）——**彼此不同**——
"在途" 3 态 ⊂ 本集 5 态；`recoverable_error` / `status_unknown` 只出现在
**本集**：挂着 `recoverable_error` 的 image 节点**允许重跑**
（`isReexecutableGenerationNode` 会放行）。这跟其它地方的判定依据方向相反，别"统一"。"""

from collections import OrderedDict
from typing import Any, Sequence

from canvas import internal_storage

from canvas.model_registries import MODEL_REGISTRIES
from canvas.value_semantics import is_truthy
from engines.comfyui_engine import ENGINE_BACKEND

# ── 状态集与常量────────────────

# NON_RESUBMITTABLE_STATUS：不可重提交状态表
# ——五态。⚠️ 与本仓库 `constants.py` 里另三套状态集
# **互不相同**（见模块头）。
NON_RESUBMITTABLE_STATUS: frozenset[str] = frozenset(
    {"pending", "generating", "loading", "recoverable_error", "status_unknown"}
)

# 层内并发上限：
# Why 有上限：`Promise.all` 会把一层 50 个孩子一起爆出去；分块 + worker-pool
# 与渲染端行为一致，服务端后端也不被冲垮。
MAX_LAYER_CONCURRENCY: int = 10

# 不支持的类型那一格的结果标记：

UNSUPPORTED_NODE_RESULT: str = "unsupported-type"

# ── P-04：按 executionId 的组状态（**本仓自定**）──────────

# 语义只到**执行终态**：`completed` ＝**生成收口**成功（`run_layers` 的
# `outcome.ok` 为真的节点数）。真引擎 `ComfyUIGenerateEngine._generate` 是
# `submit_workflow` ＋ `finish_workflow`（后者用 `client.wait` 等 ComfyUI
# `/history` 收口，见 `src/engines/comfyui_engine.py` 的 `finish_workflow`），
# 所以 `ok` 表示**生成收口**，**不是提交回执**；它**不是产物落画布**——
# 产物上屏仍以画布更新为准。

# Why 只能是内存态：`run_layers` 的 `completed_nodes` / `failed_nodes` 本来就只活在
# 这一次调用里（没有服务端账本）。这里把它按
# executionId 留一小份快照给只读路由查；重启/过期/从没记录都是**查不到**，由路由回
# 404——**绝不许把查不到当 done**。

# 有界：TTL 按"最后一次写入"算、容量按最旧写入驱逐。不做有界，长跑进程的内存
# 会随执行次数单调增长（一只组跑一条记录，永远不释放）。
EXECUTION_STATUS_RUNNING: str = "running"
EXECUTION_STATUS_SUCCEEDED: str = "succeeded"
EXECUTION_STATUS_FAILED: str = "failed"

# 1 小时：够用户刷新页面回来再看；组跑本身有 5 分钟前端上限，留足余量。
EXECUTION_STATE_TTL_SECONDS: float = 60 * 60
EXECUTION_STATE_MAX_ENTRIES: int = 64

# 节点类型字面量（）。
NODE_TYPE_IMAGE: str = "image"
NODE_TYPE_VIDEO: str = "video"
NODE_TYPE_AUDIO: str = "audio"
NODE_TYPE_TEXT: str = "text"
NODE_TYPE_GROUP: str = "group"

_REEECUTABLE_NODE_TYPES: frozenset[str] = frozenset(
    {NODE_TYPE_IMAGE, NODE_TYPE_VIDEO, NODE_TYPE_AUDIO, NODE_TYPE_TEXT}
)


def _js_prop(record: Any, key: str) -> Any:
    """按弱类型语义取属性：对象读出键值，其它值（字符串/数字/布尔）得到 `undefined`；`None` 则抛异常。
单独封一个助手的原因：JS 里 `node.type` 对**字符串**与**数字**也是合法读法
（装箱后访问属性，结果为 `undefined`），只有 `null` / `undefined` 会抛 TypeError。
Python 的 `dict.get` 遇到字符串会抛 `AttributeError`（字符串没有 `.get`），
差别就在"合法但不报错"这一处；它跟 JS 的对象/typeof 判定依据属于同一族。
⚠️ `None` 照 JS 的样式抛 TypeError（`null.type` 会抛
`Cannot read properties of null (reading 'type')`）——凡是其余非 dict 统一回 `None`。"""
    if record is None:
        raise TypeError("Cannot read properties of null in js property access")
    if isinstance(record, dict):
        return record.get(key)
    return None


def is_reexecutable_generation_node(node: Any) -> bool:
    """判断一个节点能否被重新执行。

逐条判定依据，每一条都不可省：
- **先类型闸、后状态闸**：`placeholder` / `table` / `file` / `group` / `sticker`
统一判假，即便挂着合法的 `model_id`；
- **data 是否为空按 JS 真值**：`null` / `""` / `0` 为假；`{}` 与 `[]` **为真**
——空 dict 会**继续往下走**，不会在这一处被拦掉；
- **状态只有字符串才拦**：`status: 5` / `true` / `["pending"]` /
`null` / `{}` 都**能过**状态闸（非字符串不拦），拦的只是五个字符串态；
- **model_id 要求非空字符串**：空字符串不算有模型；`model_id: 5`、`null`、`false`
与 `["m1"]`，都不满足这一条。"""
    if _js_prop(node, "type") not in _REEECUTABLE_NODE_TYPES:
        return False
    data = _js_prop(node, "data")
    # 空值判据按 JS 真值语义——`{}` 与 `[]` 为真，继续往下走。
    if not is_truthy(data):
        return False
    status = _js_prop(data, "status")
    if isinstance(status, str) and status in NON_RESUBMITTABLE_STATUS:
        return False
    model_id = _js_prop(data, "model_id")
    return isinstance(model_id, str) and model_id != ""


def build_adjacency(
    node_ids: Sequence[str], edges: Sequence[Any]
) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """构建邻接表（children 与 parents 两份）。

逐条判定依据：
- **两端都在集内才算**：有一端落在集外，就不算"组内边"，直接跳过；
- **守卫此后的可选链是死代码**：source 已确认在集内，Map 必定有该键。仍按原样守卫，
不要"顺手"删掉可选链；
- **同一条边可重复**：出现两次就会 push 两次（下游 `topo_sort_levels` 的
入度会记成 2，但节点仍只入队一次——那属于下游，此处不拦）。"""
    ordered_ids = list(dict.fromkeys(node_ids))
    # Why dict.fromkeys 去重保序：需要"去重且保持首次出现次序"；
    # Python 的 set 迭代按哈希序，不保插入序——层内次序会漂。
    id_set = set(ordered_ids)
    children: dict[str, list[str]] = {node_id: [] for node_id in ordered_ids}
    parents: dict[str, list[str]] = {node_id: [] for node_id in ordered_ids}
    for edge in edges:
        source = _js_prop(edge, "source")
        target = _js_prop(edge, "target")
        if source not in id_set or target not in id_set:
            continue
        children[source].append(target)
        parents[target].append(source)
    return children, parents


def topo_sort_levels(
    node_ids: Sequence[str],
    children: dict[str, list[str]],
    parents: dict[str, list[str]],
) -> dict[str, int]:
    """做拓扑分层，结果形如 `{节点: 层号}`。

逐条判定依据：
- **层号取 `max`**：同一个孩子被来自不同层的两条边同时指向时，取**更深**的层；
- **剩余入度减到零才入队**：重复边会让入度变成 2，要减两次才入队
（节点仍只入队一次，层号已被 max 固定）；
- **成环怎么办**：环里的节点入度永远降不到零，循环结束后会被「层号缺失」那一轮
**归到第 0 层**——本实现不检测环、也不抛错，别"顺手"补一个。"""
    ordered_ids = list(dict.fromkeys(node_ids))
    levels: dict[str, int] = {}
    in_degree: dict[str, int] = {}
    for node_id in ordered_ids:
        in_degree[node_id] = len(parents.get(node_id, []))
    queue: list[str] = []
    for node_id, degree in in_degree.items():
        if degree == 0:
            queue.append(node_id)
            levels[node_id] = 0
    index = 0
    while index < len(queue):
        current = queue[index]
        index += 1
        current_level = levels[current]
        for child in children.get(current, []):
            new_level = current_level + 1
            levels[child] = max(levels.get(child, 0), new_level)
            remaining = in_degree.get(child, 0) - 1
            in_degree[child] = remaining
            if remaining == 0:
                queue.append(child)
    for node_id in ordered_ids:
        if node_id not in levels:
            levels[node_id] = 0
    return levels


def group_by_level(level_map: dict[str, int]) -> list[list[str]]:
    """把 `{节点: 层号}` 折成 `层 → [节点]` 的映射。

从 0 到最大层**每一层都必须有**（中间不能跳）：结果层表是连续数组，不会出现空层
（每一层至少是某个节点的 `max` 值）。"""
    if not level_map:
        return []
    max_level = max(level_map.values())
    layers: list[list[str]] = [[] for _ in range(max_level + 1)]
    for node_id, level in level_map.items():
        layers[level].append(node_id)
    return layers


def resolve_executable_layers(canvas: Any, group_id: str) -> dict[str, Any]:
    """把组内的可执行节点按拓扑关系拆层。

逐条判定依据：
- **空组直接返回空执行方案**：`layers` 恒为 `[]`、`skipped.nonExecutable` 恒为 `[]`；
这与"有孩子但全部被跳过"是**两种不同的形态**（后者 `totalChildren > 0`，
且 `skipped.nonExecutable` 有内容）；
- **先对全图算拓扑层，再过滤可执行**：被跳过的节点**仍参与分层**——一个不可执行的
中间节点会把下游推得更深（a → 被跳过者 → c，于是 c 落在第二层）；
- **过滤后的空层整个丢弃**：只保留过滤后非空的层——`layerCount` 统计的是
"过滤此后的层数"，跟 `totalChildren` 的口径不同。"""
    nodes = canvas.get("nodes") if isinstance(canvas, dict) else None
    child_nodes = [
        node
        for node in nodes
        if _js_prop(node, "parentId") == group_id
    ] if isinstance(nodes, list) else []
    total_children = len(child_nodes)
    if total_children == 0:
        return {
            "groupId": group_id,
            "layers": [],
            "executableCount": 0,
            "layerCount": 0,
            "totalChildren": 0,
            "skipped": {"nonExecutable": []},
        }
    child_ids: list[str] = [
        node_id
        for node in child_nodes
        if isinstance((node_id := _js_prop(node, "id")), str)
    ]
    id_set = set(child_ids)
    edges = canvas.get("edges") if isinstance(canvas, dict) else None
    edge_list = edges if isinstance(edges, list) else []
    internal_edges = [
        edge
        for edge in edge_list
        if _js_prop(edge, "source") in id_set and _js_prop(edge, "target") in id_set
    ]
    children, parents = build_adjacency(child_ids, internal_edges)
    level_map = topo_sort_levels(child_ids, children, parents)
    raw_layers = group_by_level(level_map)
    executable_ids: set[str] = set()
    non_executable_skipped: list[str] = []
    for node in child_nodes:
        if not is_reexecutable_generation_node(node):
            non_executable_skipped.append(_js_prop(node, "id"))
            continue
        executable_ids.add(_js_prop(node, "id"))
    layers = [
        [node_id for node_id in layer if node_id in executable_ids]
        for layer in raw_layers
    ]
    layers = [layer for layer in layers if layer]
    return {
        "groupId": group_id,
        "layers": layers,
        "executableCount": len(executable_ids),
        "layerCount": len(layers),
        "totalChildren": total_children,
        "skipped": {"nonExecutable": non_executable_skipped},
    }



# 失败归一化与抛出链（、
# ）——dispatch 与 runner 的共用件。


import json
import re
from typing import Any

from canvas.text_units import utf16_length
from canvas.placeholder_lifecycle import (
    is_informative_failure_message,
    user_language,
)
from canvas.value_semantics import trim_text


UNKNOWN_GENERATION_FAILURE: str = "unknown generation failure"

# 这两句**不是** `placeholder_lifecycle.FALLBACK_MESSAGE_ZH` 那一对——那是两个
# 常量、两句话，别借错。
# `"\u751F\u6210\u5931\u8D25\uFF0C\u8BF7\u7A0D\u540E\u91CD\u8BD5"`
GENERATION_FAILED_USER_MESSAGE_ZH: str = "这次生成没有成功，请过一会儿再试"
GENERATION_FAILED_USER_MESSAGE_EN: str = "This attempt didn't finish. Please give it another try in a little while."


BACKEND_MODEL_RATE_LIMIT_TYPE: str = "model_rate_limit"


CONTENT_POLICY_MARKERS: tuple[str, ...] = (
    "content_blocked",
    "blocked by safety check",
    "outputvideosensitivecontentdetected",
    "sensitivecontentdetected",
    "copyright restrictions",
)
CONTENT_POLICY_VIOLATION_MARKER: str = "policyviolation"


NON_RETRYABLE_TLS_CODES: frozenset[str] = frozenset(
    {
        "UNABLE_TO_VERIFY_LEAF_SIGNATURE",
        "DEPTH_ZERO_SELF_SIGNED_CERT",
        "SELF_SIGNED_CERT_IN_CHAIN",
        "CERT_HAS_EXPIRED",
        "CERT_NOT_YET_VALID",
        "ERR_TLS_CERT_ALTNAME_INVALID",
        "ERR_SSL_WRONG_VERSION_NUMBER",
    }
)


MAX_UNWRAP_DEPTH: int = 5


PRE_SUBMIT_INPUT_ERROR_NAME: str = "PreSubmitInputError"

H3_VALIDATION_ERROR_NAME: str = "H3ValidationError"

MEDIA_INPUT_CONSTRAINT_ERROR_NAME: str = "MediaInputConstraintError"


def _js_string(value: Any) -> str:
    """对齐 JS 的 `String(value)`（生成器错误消息的泛化分支会用到）。
与 Python `str` 不一致的几格：`String(null)` 得到 `"null"`；`String({})` 得到
`"[object Object]"`；`String([1,2])` 得到 `"1,2"`；`String([])` 得到 `""`。
⚠️ 数字的极值格式尚未完全对齐（例如 `1e-7`：JS 输出 `"1e-7"`，Python 输出 `"1e-07"`）
——已记录在第 4 栏。"""
    if value is None:
        return "null"
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        return ",".join(_js_string(item) for item in value)
    return "[object Object]"


def _member(record: Any, key: str) -> Any:
    """按弱类型语义读取属性（适用于任意"像对象"的值）：dict 按键取，实例取属性，其余回 `None`。"""
    if isinstance(record, dict):
        return record.get(key)
    if record is not None and not isinstance(record, (str, int, float, bool, list)):
        return getattr(record, key, None)
    return None


def as_error_record(err: Any) -> Any:
    """按 JS 的「非空对象」判据判断（对象、数组、错误实例全部算）。
⚠️ JS 的 typeof 对数组和 Error 实例都返回 "object"——因此 list 与 Exception
实例都**能过**，而字符串/数字/布尔/None 都不过。"""
    if err is None:
        return None
    if isinstance(err, (dict, list)):
        return err
    if isinstance(err, Exception):
        return err
    return None


def str2(value: Any) -> str | None:
    """非空字符串原样返回，其余一律 `undefined`。"""
    return value if isinstance(value, str) and value != "" else None


def get_name(err: Any) -> str | None:
    """读取错误记录的 `name`，按非空字符串规则转换。"""
    return str2(_member(as_error_record(err), "name"))


def get_message(err: Any) -> str | None:
    """读取错误对象的 message 文本；不是错误对象则回 None。"""
    return str2(_member(as_error_record(err), "message"))


def extract_error_code(err: Any) -> str | None:
    """沿 `cause` 链向下找 code，最多 3 层。"""
    current = as_error_record(err)
    depth = 0
    while current is not None and depth < 3:
        code = str2(_member(current, "code"))
        if code is not None:
            return code
        current = as_error_record(_member(current, "cause"))
        depth += 1
    return None


def get_cause_message(err: Any) -> str | None:
    """读取错误 cause 的 message 文本；不存在 cause 则回 None。"""
    return str2(_member(as_error_record(_member(as_error_record(err), "cause")), "message"))


def classify_transport_error_kind(err: Any) -> str:
    """三点沿用既有行为：**TLS 码集加正则**、**DNS/连接/超时的正则次序**、**`fetch failed`
要求精确等值**（不是 includes）。判不出来时回 `"unknown"`（下游据此判 terminal）。"""
    name = get_name(err)
    if name == "AbortError":
        return "abort"
    code = extract_error_code(err)
    haystack = f"{code or ''} {get_message(err) or ''} {get_cause_message(err) or ''}"
    if code == "UND_ERR_CONNECT_TIMEOUT":
        return "connect_timeout"
    if (code or "") in NON_RETRYABLE_TLS_CODES or re.search(
        r"certificate|\bTLS\b|\bSSL\b|SELF_SIGNED|CERT_", haystack, re.IGNORECASE
    ):
        return "tls"
    if re.search(r"ENOTFOUND|EAI_AGAIN", haystack, re.IGNORECASE):
        return "dns"
    if re.search(r"ECONNRESET", haystack, re.IGNORECASE):
        return "conn_reset"
    if re.search(r"ECONNREFUSED", haystack, re.IGNORECASE):
        return "conn_refused"
    if name == "TimeoutError" or re.search(
        r"ETIMEDOUT|timed out|timeout", haystack, re.IGNORECASE
    ):
        return "timeout"
    if get_message(err) == "fetch failed":
        return "network"
    return "unknown"


# ── 引擎错误词汇 ────────────────────────────────────────────────────

# 错误词汇表：`BackendApiError` / `TerminalCloudError` 与六个 HTTP 异常子类。
# 每类只带调用点读的那几个字段，语义与错误体一致：
# **不继承 Error**（对象本身不是错误实例）、消息即响应对象、
# 取响应体原样返回。


class BackendApiError(Exception):
    """构造时解析 body：若体里有 `error` 键且值是一个对象，就取
`type` / `message` / `user_message` / `code` 四个**字符串**字段放进解析错误
（非字符串一律记 `None`，`undefined` 同理）。`super` 的消息形如
「{label} API {status}: …」：优先取结构化错误里的 `message`，缺失时才退回 `body`
（空值合并语义）。"""

    def __init__(
        self,
        label: Any,
        status: Any,
        body: Any,
        trace_context: Any = None,
        pre_parsed_error: Any = None,
    ) -> None:
        message = (
            pre_parsed_error.get("message")
            if isinstance(pre_parsed_error, dict)
            else None
        )
        super().__init__(f"{label} API {status}: {message if message is not None else body}")
        self.message = f"{label} API {status}: {message if message is not None else body}"
        self.label = label
        self.status = status
        self.body = body
        self.traceContext = trace_context
        self.name = "BackendApiError"
        if pre_parsed_error is not None:
            self.parsedError = pre_parsed_error
            return
        self.parsedError: Any = None
        try:
            parsed = json.loads(body) if isinstance(body, str) else None
            if isinstance(parsed, dict) and "error" in parsed:
                detail = parsed["error"]
                if isinstance(detail, dict):
                    self.parsedError = {
                        "type": detail.get("type")
                        if isinstance(detail.get("type"), str)
                        else None,
                        "message": detail.get("message")
                        if isinstance(detail.get("message"), str)
                        else None,
                        "user_message": detail.get("user_message")
                        if isinstance(detail.get("user_message"), str)
                        else None,
                        "code": detail.get("code")
                        if isinstance(detail.get("code"), str)
                        else None,
                    }
        except (ValueError, TypeError, json.JSONDecodeError):
            pass


class TerminalCloudError(Exception):
    """云侧终态错误（failed / cancelled 两态，消息里带 task_id）。"""

    MESSAGE_MARKER = re.compile(r"cloud v2 task (failed|cancelled) \(task_id=")

    def __init__(
        self,
        reason: Any,
        cloud_message: Any,
        task_id: Any,
        label: Any,
        cloud_user_message: Any = None,
        trace_context: Any = None,
        billing: Any = None,
    ) -> None:
        super().__init__(
            f"{label}：云端 v2 任务状态为 {reason}（task_id={task_id}）：{cloud_message}"
        )
        self.message = f"{label}：云端 v2 任务状态为 {reason}（task_id={task_id}）：{cloud_message}"
        self.reason = reason
        self.cloudMessage = cloud_message
        self.taskId = task_id
        self.name = "TerminalCloudError"
        self.userMessage = cloud_user_message
        self.traceContext = trace_context
        self.billing = billing


class MediaInputConstraintError(Exception):
    """⚠️ 构造时允许传入用户消息渲染器（kind、detail、lang）来装用户消息——
但本执行器的调用点**不读**它（判据只检查类型与名字，
下游归一化走泛化分支的 `err.message`），因此本类**没有**用户消息，
也没有那 11 格 i18n 文案。已记录在差异第 4 栏。"""

    def __init__(self, kind: Any, agent_message: Any, detail: Any) -> None:
        super().__init__(str(agent_message))
        self.message = str(agent_message)
        self.name = MEDIA_INPUT_CONSTRAINT_ERROR_NAME
        self.kind = kind
        self.detail = detail


class _HttpServiceError(Exception):
    """HTTP 服务错误基类：`message = response` 保持原样，响应体也原样返回。
⚠️ 这族异常**不属于**运行时的 Error 实例——但在 Python 里又必须继承
`BaseException` 才能 `raise`。因此本类继承 `Exception`（raise / `except` 均可用），
而"是不是 Error 实例"统一交给 `_is_runtime_error`（这一族被**排除**在外）——
判据口径与「Error 实例」保持一致，理由见 `_is_runtime_error` 的 Why。"""

    def __init__(self, response: Any) -> None:
        super().__init__(str(response))
        self.response = response
        self.message = response
        self.name = "_HttpServiceError"

    def getResponse(self) -> Any:
        return self.response


def _is_runtime_error(value: Any) -> bool:
    """判断运行时的一个值算不算 Error 实例（"普通对象"与 HTTP 服务异常族都算假）。
单独抽一个判据的理由：HTTP 服务的 `HttpException` 不继承 Error，可在 Python 侧
`Exception` 是 raise 的前提——两边对"错误对象"的定义就此分叉。凡是
需要 Error 实例判据的地方都走这里，别直接用 `isinstance(..., Exception)`。"""
    return isinstance(value, Exception) and not isinstance(value, _HttpServiceError)


class BadRequestError(_HttpServiceError):
    def __init__(self, response: Any) -> None:
        super().__init__(response)
        self.name = "BadRequestError"


class UnauthorizedError(_HttpServiceError):
    def __init__(self, response: Any) -> None:
        super().__init__(response)
        self.name = "UnauthorizedError"


class ForbiddenError(_HttpServiceError):
    def __init__(self, response: Any) -> None:
        super().__init__(response)
        self.name = "ForbiddenError"


class RequestTimeoutError(_HttpServiceError):
    def __init__(self, response: Any) -> None:
        super().__init__(response)
        self.name = "RequestTimeoutError"


class BadGatewayError(_HttpServiceError):
    def __init__(self, response: Any) -> None:
        super().__init__(response)
        self.name = "BadGatewayError"


class ServiceUnavailableError(_HttpServiceError):
    def __init__(self, response: Any) -> None:
        super().__init__(response)
        self.name = "ServiceUnavailableError"


class GatewayTimeoutError(_HttpServiceError):
    def __init__(self, response: Any) -> None:
        super().__init__(response)
        self.name = "GatewayTimeoutError"


def non_blank_string(value: Any) -> str | None:
    """只有 trim 后仍非空才保留，其余回 `undefined`。
⚠️ `.trim` 必须走 `trim_text`（它的空白字符集与 Python `strip` 不同，
两个方向都会出错）。"""
    if not isinstance(value, str):
        return None
    normalized = trim_text(value)
    return normalized if normalized != "" else None


def error_status_from_presentation(presentation: Any) -> str:
    """将展示态翻译成机器可读的错误状态。"""
    if presentation == "recoverable":
        return "recoverable_error"
    if presentation == "status_unknown":
        return "status_unknown"
    return "error"


def generation_failed_user_message() -> str:
    """按用户语言从中二选一。"""
    return (
        GENERATION_FAILED_USER_MESSAGE_ZH
        if user_language().startswith("zh")
        else GENERATION_FAILED_USER_MESSAGE_EN
    )


def non_terminal_user_message(status: str) -> str:
    """两段文案分别取自「原任…」与「生成请…」的转义字面量。"""
    is_zh = user_language().startswith("zh")
    if status == "recoverable_error":
        return (
            "原任务仍然保留；恢复完成后，结果会自动补回。"
            if is_zh
            else "The original task was kept; its result will be restored automatically."
        )
    return (
        "这次生成请求没有走完。为了避免重复生成，系统不会自动重试。"
        if is_zh
        else "The generation request did not finish. The system will not retry automatically, to avoid duplicate generation."
    )


def pick_user_message(resp: dict[str, Any], fallback: str) -> str:
    """两处都按 JS 真值判断：`resp.user_message` 为真就直接用；`resp.error` 为真并且
通过 `isInformativeFailureMessage` 才用（像 `"success"` / `"0"` 这种成功标记会被
挡掉，落到兜底）。"""
    if is_truthy(resp.get("user_message")):
        return resp["user_message"]
    error = resp.get("error")
    if is_truthy(error) and is_informative_failure_message(error):
        return error
    return fallback


def normalize_failure(fields: dict[str, Any], presentation: Any) -> dict[str, str]:
    """三点沿用既有行为：
- `error` 取第一个非空字符串（`agentMessage`），全部为空时落兜底
（空串被 trim 后落 `UNKNOWN_GENERATION_FAILURE`，并非"空串也算错"）；
- `userMessage` 仅当错误状态为 `error` 时才走 `pickUserMessage` 的兜底链，其它
情况走 `nonTerminalUserMessage`（recoverable 与 status_unknown 各有话术）；
- 返回表里**三个键恒在**：`error` / `userMessage` / `errorStatus`。"""
    error = non_blank_string(fields.get("agentMessage"))
    if error is None:
        error = UNKNOWN_GENERATION_FAILURE
    error_status = error_status_from_presentation(presentation)
    if error_status == "error":
        user_message = pick_user_message(
            {
                "user_message": non_blank_string(fields.get("userMessage")),
                "error": non_blank_string(fields.get("displayError")),
            },
            generation_failed_user_message(),
        )
    else:
        user_message = non_terminal_user_message(error_status)
    return {"error": error, "userMessage": user_message, "errorStatus": error_status}


def read_record(value: Any) -> Any:
    """按 JS 真值判断为真、并且是对象/数组/错误实例时原样返回，否则回 `None`。"""
    if not is_truthy(value):
        return None
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, Exception):
        return value
    return None


def unwrap_nested_error(body: Any) -> Any:
    """顺着 `detail` 或 `{` `[` 开头的 `message` 一层层 `JSON.parse`，最多 5 层
（`MAX_UNWRAP_DEPTH`）；某层的 `error.message` 是字符串就直接返回，
`message` 是字符串则记入 bestMessage。解析无法继续时返回当前 best。"""
    current: Any = body
    best_message: Any = body
    for _ in range(MAX_UNWRAP_DEPTH):
        if not isinstance(current, str):
            break
        try:
            parsed = json.loads(current)
        except (ValueError, TypeError, json.JSONDecodeError):
            break
        if not isinstance(parsed, (dict, list)):
            break
        obj = parsed
        if isinstance(obj, dict):
            error_value = obj.get("error")
            if is_truthy(error_value) and isinstance(error_value, (dict, list)):
                err_obj = error_value
                err_message = err_obj.get("message") if isinstance(err_obj, dict) else None
                if isinstance(err_message, str):
                    return err_message
            message = obj.get("message")
            if isinstance(message, str):
                best_message = message
            detail = obj.get("detail")
            if isinstance(detail, str):
                current = detail
                continue
            if isinstance(message, str) and (
                message.startswith("{") or message.startswith("[")
            ):
                current = message
                continue
        break
    return best_message


def auth_exception_error(err: Any) -> dict[str, Any] | None:
    """经由 `err.getResponse` → `.error` 拿到对象；再摘 `message`（任意字符串，空串也算）与
`user_message`（**必须非空**的字符串）。两者都摘不到时回 `undefined`。"""
    response = err.getResponse()
    error = _member(read_record(response), "error")
    record = read_record(error)
    if record is None:
        return None
    message = _member(record, "message")
    if not isinstance(message, str):
        message = None
    user_message = _member(record, "user_message")
    if not isinstance(user_message, str) or user_message == "":
        user_message = None
    return {"message": message, "userMessage": user_message}


def generation_error_messages(err: Any) -> dict[str, Any]:
    """`userMessage` 键**仅当值是非空字符串时才带**（空值合并链得到
`undefined`，或长度大于 0 才展开——其效果与 `JSON.stringify` 丢弃该键相同，
下游解构读到的都是"没有"）。"""
    if isinstance(err, BackendApiError):
        parsed_message = (
            err.parsedError.get("message") if isinstance(err.parsedError, dict) else None
        )
        # 先取内层错误的 body：空串 message 也**保留**（空值合并只挡 null/undefined）
        agent_message = (
            unwrap_nested_error(err.body)
            if parsed_message is None
            else parsed_message
        )
        user_message = (
            err.parsedError.get("user_message")
            if isinstance(err.parsedError, dict)
            else None
        )
        result: dict[str, Any] = {"agentMessage": agent_message}
        if user_message is not None:
            result["userMessage"] = user_message
        return result
    if isinstance(err, (UnauthorizedError, ForbiddenError)):
        parsed = auth_exception_error(err)
        if parsed is not None:
            message = parsed["message"]
            result = {
                "agentMessage": (
                    message
                    if isinstance(message, str) and message != ""
                    else err.message
                )
            }
            if parsed["userMessage"] is not None:
                result["userMessage"] = parsed["userMessage"]
            return result
        return {"agentMessage": err.message}
    if isinstance(err, TerminalCloudError):
        result = {"agentMessage": err.message}
        if err.userMessage is not None:
            result["userMessage"] = err.userMessage
        return result
    user_message = _member(err, "userMessage")
    if _is_runtime_error(err):
        # JS 的 Error 恒有 .message；Python 的异常把消息挂在 args——没有
        # `.message` 属性时用 `str(err)` 兜同一格（空消息 → ""，与 JS 同）。
        message = _member(err, "message")
        if message is None and isinstance(err, BaseException):
            message = str(err)
        agent_message = message
    else:
        agent_message = _js_string(err)
    result = {"agentMessage": agent_message}
    if isinstance(user_message, str) and user_message != "":
        result["userMessage"] = user_message
    return result


def is_media_input_constraint_error(error: Any) -> bool:
    """判断某个异常是否属于媒体输入约束类错误。"""
    if isinstance(error, MediaInputConstraintError):
        return True
    return _is_runtime_error(error) and getattr(error, "name", None) == MEDIA_INPUT_CONSTRAINT_ERROR_NAME


def is_pre_submit_input_rejection(error: Any) -> bool:
    """⚠️ **不算 Error 实例**：上游异常**不继承** Error，字符串、数字与
普通对象也都不算——一律回假。`preSubmitInputRejection` 必须**严格等于 true**。"""
    if is_media_input_constraint_error(error):
        return True
    if not _is_runtime_error(error):
        return False
    name = getattr(error, "name", None)
    return (
        name == PRE_SUBMIT_INPUT_ERROR_NAME
        or name == H3_VALIDATION_ERROR_NAME
        or getattr(error, "preSubmitInputRejection", None) is True
    )


def append_string_part(parts: list[str], value: Any) -> None:
    """非空字符串追加进 parts；其余值直接忽略。"""
    if isinstance(value, str) and value != "":
        parts.append(value)


def build_error_search_text(err: Any) -> str:
    """四个来源：BackendApiError 的 `parsedError.type/code/message` 与 `body`；再顺着对象链
（最多 4 层）摘取 `code` / `message`；碰到字符串立即收尾。结果用空格拼接并转小写。"""
    parts: list[str] = []
    if isinstance(err, BackendApiError):
        if isinstance(err.parsedError, dict):
            append_string_part(parts, err.parsedError.get("type"))
            append_string_part(parts, err.parsedError.get("code"))
            append_string_part(parts, err.parsedError.get("message"))
        append_string_part(parts, err.body)
    current: Any = err
    for _ in range(4):
        if current is None:
            break
        if isinstance(current, str):
            parts.append(current)
            break
        if _is_runtime_error(current):
            append_string_part(parts, getattr(current, "name", None))
            append_string_part(parts, getattr(current, "message", None))
        record = read_record(current)
        if record is None:
            break
        append_string_part(parts, _member(record, "code"))
        append_string_part(parts, _member(record, "message"))
        current = _member(record, "cause")
    return " ".join(parts).lower()


def is_content_policy_violation_error(err: Any) -> bool:
    """五个直接标记任一命中即为真；`policyviolation` 则必须**再带上** `copyright` /
`sensitive content` / `outputvideo` 三者之一才算真。"""
    text = build_error_search_text(err)
    if any(marker in text for marker in CONTENT_POLICY_MARKERS):
        return True
    if CONTENT_POLICY_VIOLATION_MARKER not in text:
        return False
    return (
        "copyright" in text
        or "sensitive content" in text
        or "outputvideo" in text
    )


def classify_generation_submit_failure_presentation(error: Any) -> str:
    """`BackendApiError` 之外的两种传输错误归 `status_unknown`，判不出则归 `terminal`；
`BackendApiError` 依限流类型、内容策略与状态码区间（400-499 且排除 408）判定。"""
    if is_pre_submit_input_rejection(error):
        return "terminal"
    if not isinstance(error, BackendApiError):
        if isinstance(
            error,
            (
                RequestTimeoutError,
                BadGatewayError,
                ServiceUnavailableError,
                GatewayTimeoutError,
            ),
        ):
            return "status_unknown"
        transport_kind = classify_transport_error_kind(error)
        return "terminal" if transport_kind == "unknown" else "status_unknown"
    parsed_type = (
        error.parsedError.get("type") if isinstance(error.parsedError, dict) else None
    )
    if parsed_type == BACKEND_MODEL_RATE_LIMIT_TYPE or is_content_policy_violation_error(error):
        return "terminal"
    if error.status < 400:
        return "terminal"
    return (
        "terminal"
        if 400 <= error.status < 500 and error.status != 408
        else "status_unknown"
    )


def normalize_group_generation_result_failure(result: Any) -> dict[str, str]:
    """`error_code` 仅用于 agentMessage 的**兜底**，绝不进入展示文案
（引自规约："`error_code` is diagnostic data and must not be used as canvas copy"）。"""
    raw_error = non_blank_string(_member(result, "error"))
    agent_message = raw_error
    if agent_message is None:
        agent_message = non_blank_string(_member(result, "error_code"))
    return normalize_failure(
        {
            "agentMessage": agent_message,
            "userMessage": _member(result, "user_message"),
            "displayError": raw_error,
        },
        _member(result, "failure_presentation"),
    )


def normalize_group_generation_thrown_failure(error: Any) -> dict[str, str]:
    """`explicitTerminal` 覆盖五类：classify 判 terminal 的 BackendApiError、
TerminalCloudError、BadRequest / Unauthorized / Forbidden（注意 `&&` 先于 `||`）。"""
    messages = generation_error_messages(error)
    explicit_terminal = (
        isinstance(error, BackendApiError)
        and classify_generation_submit_failure_presentation(error) == "terminal"
        or isinstance(error, TerminalCloudError)
        or isinstance(error, BadRequestError)
        or isinstance(error, UnauthorizedError)
        or isinstance(error, ForbiddenError)
    )
    presentation = (
        "terminal"
        if explicit_terminal
        else classify_generation_submit_failure_presentation(error)
    )
    return normalize_failure(
        {
            "agentMessage": messages["agentMessage"],
            "userMessage": messages.get("userMessage"),
            "displayError": messages["agentMessage"],
        },
        presentation,
    )


def normalize_group_generation_message(message: Any) -> dict[str, str]:
    """只带 agentMessage / displayError 两个字段；不给 presentation 时 errorStatus 恒为
`"error"`。"""
    return normalize_failure(
        {"agentMessage": message, "displayError": message}, None
    )



# 画布引用路径——dispatch 拼引擎载荷前要恢复引用路径。



# ⚠️ `\s` 用 JS 的空白集（JS 的空白集与 Python 的 `\s` 不同：后者多含
# `U+001C-001F` / `U+0085`、少含 `U+FEFF`，双向不同）。
MENTION_TOKEN_RE: re.Pattern[str] = re.compile(
    r"@\[([^\]\n]+)\]|@([^\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff@\[\]]+)"
)

# 引用 URI 统一 `stardust-ref:`；旧前缀不再解析。
CANVAS_REFERENCE_PREFIX: str = internal_storage.PRIMARY_CANVAS_REFERENCE_PREFIX


def find_all_mentions(text: Any) -> list[dict[str, Any]]:
    """两个分支的正则捕获组都至少匹配一个字符，空值合并链与 `or` 链
在这一格结果等价。`start` 与 `end` 记录的是 JS 码元位置（Python 的 `finditer`
则给出码点位置）——本模块只消费 `path`，两个位置字段照旧保留，但不保证码元口径
（已记录在第 4 栏）。"""
    if not is_truthy(text) or not isinstance(text, str):
        return []
    out: list[dict[str, Any]] = []
    for match in MENTION_TOKEN_RE.finditer(text):
        path_value = (
            match.group(1)
            if match.group(1) is not None
            else (match.group(2) if match.group(2) is not None else "")
        )
        out.append(
            {"start": match.start(), "end": match.end(), "path": path_value}
        )
    return out


def is_canvas_reference_uri(value: Any) -> bool:
    """⚠️ 这里是在判前缀——非字符串会直接抛
（Python 自然抛的是 AttributeError，语义不同，显式对齐处理）。"""
    if not isinstance(value, str):
        raise TypeError("value.startsWith is not a function")
    return value.startswith(CANVAS_REFERENCE_PREFIX)


def parse_canvas_reference(value: Any) -> dict[str, Any] | None:
    """不是字符串、不带前缀、或**长度超过 8192 码元**（经
`utf16_length` 计算）→ `undefined`。解码与 `JSON.parse` 任何一步抛错都会被
吞掉并回空值（异常被吞后的结果即如此）。"""
    if (
        not isinstance(value, str)
        or not is_canvas_reference_uri(value)
        or utf16_length(value) > 8192
    ):
        return None
    try:
        import urllib.parse

        payload = internal_storage.canvas_reference_payload(value)
        if payload is None:
            return None
        decoded = urllib.parse.unquote(payload)
        return map_canvas_direct_reference(json.loads(decoded))
    except (ValueError, TypeError, json.JSONDecodeError):
        return None


def map_canvas_direct_reference(value: Any) -> dict[str, Any] | None:
    """校验按**固定次序**进行：
- **假值或非对象**——按 JS 真值加类型判断（数组**能过**这一处，
但紧接着读源对象的 `source` 仍读不到 → 拒掉）；
- `source` ∈ {project, subject}；`id` 须是非空字符串且不超过 256 **码元**；`scope`
同理（非空、≤256 码元）；`name` 是字符串且 ≤1024 码元（⚠️ **不判空**：
这一点与 id、scope 的处理不对称，本实现没有「名字为空」这一条）；
- `kind` 转成字符串后须落在五类里；
- `target`：只要给了值（包括 `null`），它就须是 `entity`；`source` 须为 `subject`，
且 `id` 等于 `scope`；`attachmentKinds`：一旦给出就须 target 为 entity、
是数组、≤256 项、每项在五类里；
- 返回表的**键序**按既定次序：`target?`、`entityType?`，随后 `source`、`id`、
`scope`，然后 `name`、`kind`、`subjectName?` 及 `attachmentKinds?`（可选键同样按此次序展开）。"""
    if not is_truthy(value) or not isinstance(value, (dict, list)):
        return None
    row = value
    if not isinstance(row, dict):
        return None
    source = row.get("source")
    if source != "project" and source != "subject":
        return None
    row_id = row.get("id")
    if not isinstance(row_id, str) or row_id == "" or utf16_length(row_id) > 256:
        return None
    scope = row.get("scope")
    if not isinstance(scope, str) or scope == "" or utf16_length(scope) > 256:
        return None
    name = row.get("name")
    if not isinstance(name, str) or utf16_length(name) > 1024:
        return None
    if _js_string(row.get("kind")) not in {"image", "video", "audio", "text", "other"}:
        return None
    target = row.get("target")
    if target is not None and (
        target != "entity" or source != "subject" or row_id != scope
    ):
        return None
    attachment_kinds = row.get("attachmentKinds")
    if attachment_kinds is not None and (
        target != "entity"
        or not isinstance(attachment_kinds, list)
        or len(attachment_kinds) > 256
        or any(
            kind not in {"image", "video", "audio", "text", "other"}
            for kind in attachment_kinds
        )
    ):
        return None
    out: dict[str, Any] = {}
    if target == "entity":
        out["target"] = "entity"
    entity_type = row.get("entityType")
    if isinstance(entity_type, str):
        out["entityType"] = entity_type
    out["source"] = source
    out["id"] = row_id
    out["scope"] = scope
    out["name"] = name
    out["kind"] = row.get("kind")
    subject_name = row.get("subjectName")
    if isinstance(subject_name, str):
        out["subjectName"] = subject_name
    if isinstance(attachment_kinds, list):
        out["attachmentKinds"] = attachment_kinds
    return out


def canvas_reference_identity(reference: dict[str, Any]) -> str:
    """对齐 `JSON.stringify` 的紧凑形式（无空格、且不转义非 ASCII）——Python 默认的
`json.dumps` 恰好在这两点不同，逐格钉死。"""
    return json.dumps(
        [
            reference["source"],
            reference["scope"],
            reference["id"],
            *(["entity"] if reference.get("target") == "entity" else []),
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )


def existing_canvas_reference_path(
    reference: dict[str, Any], paths: list[Any]
) -> Any:
    """返回的是**那条路径本身**（并非布尔）——调用点按 `if (!...)` 做真值判。路径表
里混入非法 URI 时 `parseCanvasReference` 会回 `undefined`，照旧跳过。"""
    identity = canvas_reference_identity(reference)
    for path in paths:
        candidate = parse_canvas_reference(path)
        if candidate is not None and canvas_reference_identity(candidate) == identity:
            return path
    return None


def restore_canvas_reference_paths(
    prompt: Any, paths: dict[str, list[Any]]
) -> dict[str, list[Any]]:
    """把 prompt 中 `@[...]` 提及的引用 URI 依 kind 补进相应桶
（`other` → `text`），并**按身份去重**（source/scope/id 相同即视为已存在）。
`entity` 引用的桶按 `attachmentKinds` 展开，缺省时退化为 `[kind]`。
⚠️ `restored[bucket]` 用的是**直接下标**：paths 缺某个桶时 `for-of undefined`
会抛 TypeError——这里是 KeyError，同样会抛（调用点始终给满四个桶）。"""
    restored: dict[str, list[Any]] = {key: list(value) for key, value in paths.items()}
    for mention in find_all_mentions(prompt):
        uri = mention["path"]
        reference = parse_canvas_reference(uri)
        if reference is None:
            continue
        kinds = (
            reference.get("attachmentKinds")
            if reference.get("target") == "entity"
            else None
        )
        if kinds is None:
            kinds = [reference["kind"]]
        for kind in kinds:
            bucket = "text" if kind == "other" else kind
            if existing_canvas_reference_path(reference, restored[bucket]) is None:
                restored[bucket] = [*restored[bucket], uri]
    return restored


# 执行器本体——execute / 后台 runner / dispatch。


import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any, Protocol

from canvas.placeholder_lifecycle import (
    compose_prompt_with_reference_text,
    read_string_array,
)


class GenerateEngine(Protocol):
    """`generateService` 所需的接口形状（引擎边界，见模块开头）。
成功时为 `{ok: true}`；失败时形如 `{ok: false}`，并携带 `error?`、`error_code?`、
`user_message?` 与 `failure_presentation?`——替身按此形状返回，推理部分不实现。"""

    async def generate_image(self, payload: dict[str, Any]) -> Any: ...
    async def generate_video(self, payload: dict[str, Any]) -> Any: ...
    async def generate_audio(self, payload: dict[str, Any]) -> Any: ...


class TextEngine(Protocol):
    """`textGeneration.generateText` 的接口形状说明（引擎边界）。"""

    async def generate_text(self, payload: dict[str, Any], signal: Any) -> Any: ...


class Assets(Protocol):
    """`assetsService.get` 的接口形状（引擎边界）：返回 `{path}`，或空。"""

    async def get(self, asset_id: str) -> Any: ...


# `EventBus` / `NullEventBus` 从叶子模块来（欠账清理⑤：与
# `generation_sweep` 那一份合并成一份）。本模块原本自己写着这两个类，现已删掉；
# 合并**没有改行为**——原本那一份就是 `del event, payload`，载荷的拼装仍在
# 本模块的调用点（`self.event_bus.emit("task:completed", …)` 那几处）。
# 载荷注解从 `dict[str, Any]` 取宽成 `Any`（见 `canvas/event_bus.py` 的头）。
from .event_bus import EventBus, NullEventBus


def _to_base36(value: int) -> str:
    """对齐 `Number.prototype.toString(36)`：用作 `nextExecutionId` 的时间戳位。"""
    alphabet = "0123456789abcdefghijklmnopqrstuvwxyz"
    if value == 0:
        return "0"
    digits: list[str] = []
    while value > 0:
        value, remainder = divmod(value, 36)
        digits.append(alphabet[remainder])
    return "".join(reversed(digits))


def _utc_iso_ms() -> str:
    """对齐 `(new Date).toISOString`：UTC 时间、毫秒三位。
JS 固定输出三位小数，而 Python 的 `isoformat` 给六位微秒——截到毫秒后再拼 `Z`。"""
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


class CanvasGroupExecutor:
    """群组重跑执行器类。
构造参数**前七个按既定次序**：`canvasService`、`generateService`、
`textGeneration`、`assetsService`，再往后是 `eventBus`、`workspacePath` 与
`canvasReferences`。后两个是本边界预留的注入缝：
`read_file`（用于读文件的可调用件）与
`model_registries`（四张模型名册数据，缺省 `canvas.model_registries.MODEL_REGISTRIES`"""

    def __init__(
        self,
        canvas_service: Any,
        generate_engine: GenerateEngine | None = None,
        text_engine: TextEngine | None = None,
        assets: Assets | None = None,
        event_bus: EventBus | None = None,
        workspace_path: Any = None,
        canvas_references: Any = None,
        read_file: Callable[[str], Awaitable[str]] | None = None,
        model_registries: dict[str, list[dict[str, Any]]] | None = None,
        execution_state_ttl_seconds: float = EXECUTION_STATE_TTL_SECONDS,
        execution_state_max_entries: int = EXECUTION_STATE_MAX_ENTRIES,
    ) -> None:
        # 默认吃真名册：那四张表在模块作用域里**恒在**，
        # 池为空不是一种合法状态——空池会让 `resolve_backend` 恒回 `None`，
        # 三级定夺一路落到 `defaultBackendFor`，"名册里有" 与 "名册里没有" 就产不出区别。

        self.canvas_service = canvas_service
        self.generate_engine = generate_engine
        self.text_engine = text_engine
        self.assets = assets
        self.event_bus = event_bus if event_bus is not None else NullEventBus()
        self.workspace_path = workspace_path
        self.canvas_references = canvas_references
        self.read_file = read_file
        self.model_registries = MODEL_REGISTRIES if model_registries is None else model_registries
        # 日志器按类名取；log→info、warn→warning（同层映射）。
        self._logger = logging.getLogger("CanvasGroupExecutorService")
        self.execution_counter = 0
        self.running: dict[str, dict[str, Any]] = {}
        # OrderedDict：插入序＝写入序，最前面就是最旧的一条（TTL/驱逐都从它开始）。
        # 单事件循环 + 本类所有状态操作都无 await ⇒ 一拍内原子，不需要另加锁
        # （与 `running` 同一前提；`execute` 的 B-1 占位就是照这个前提写的）。
        self._execution_states: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._execution_state_ttl_seconds = float(execution_state_ttl_seconds)
        self._execution_state_max_entries = max(int(execution_state_max_entries), 0)

    # ── 按 executionId 的组状态（P-04；本仓自定）─────────────────────

    # 记录的四个时刻：起跑（running）、每层收梢（progress）、终态（succeeded/failed）、
    # crash handler（failed）。**读取永不改状态**——只读路由查几次都不会让执行继续。

    def _prune_execution_states(self, now: float | None = None) -> None:
        """清理过期项和超出容量的项（调用点：每次记录或查询之前）。
Why 只需从队尾方向清队首：写入时总是先删再插（移到队尾），因此队首始终是
"最久未被写过"的那条——TTL 驱逐与容量驱逐共用同一个次序。"""
        now_monotonic = time.monotonic() if now is None else now
        while self._execution_states:
            oldest_id, oldest = next(iter(self._execution_states.items()))
            if now_monotonic - oldest["recordedAtMonotonic"] <= self._execution_state_ttl_seconds:
                break
            self._execution_states.pop(oldest_id)
        while len(self._execution_states) > self._execution_state_max_entries:
            self._execution_states.popitem(last=False)

    def _store_execution_state(
        self,
        execution_id: str,
        group_id: str | None,
        status: str,
        completed: int,
        failed: int,
        executable_count: int,
        error_message: str | None = None,
    ) -> None:
        now = time.monotonic()
        self._prune_execution_states(now)
        previous = self._execution_states.get(execution_id)
        resolved_group_id = (
            group_id
            if group_id is not None
            else (previous.get("groupId") if previous is not None else None)
        )
        # 删了再插＝移到队尾：TTL 从**最后一次写入**重新计时。
        self._execution_states.pop(execution_id, None)
        self._execution_states[execution_id] = {
            "groupId": resolved_group_id,
            "status": status,
            "completed": max(int(completed), 0),
            "failed": max(int(failed), 0),
            # 未到终态的 pending 是"还没收梢的"（在途也在这个桶里）；终态时它只剩
            # fail-fast 之后**没跑过**的节点——不许把没跑的算成 done。
            "pending": max(int(executable_count) - int(completed) - int(failed), 0),
            # P-232b：成功/在途恒 None；失败/崩溃由终态记录方传入**当次错误信息**。
            # Why 不在这里按 status 反推：错误信息只有产生它的那一层（run_layers /
            # crash handler）知道，状态存储层编不出来，编了就是假信息。
            "error_message": error_message,
            "recordedAtMonotonic": now,
        }
        self._prune_execution_states(now)

    def register_execution(
        self, execution_id: str, group_id: str, executable_count: int
    ) -> None:
        """在启动那一刻登记 running（`execute` 的 started 分支）。"""
        self._store_execution_state(
            execution_id, group_id, EXECUTION_STATUS_RUNNING, 0, 0, executable_count
        )

    def record_execution_progress(
        self, execution_id: str, completed: int, failed: int, executable_count: int
    ) -> None:
        """每层收尾时推进一步计数；仅推进仍处于 running 的记录（进入终态后不再回退）。"""
        previous = self._execution_states.get(execution_id)
        if previous is None or previous.get("status") != EXECUTION_STATUS_RUNNING:
            return
        self._store_execution_state(
            execution_id,
            None,
            EXECUTION_STATUS_RUNNING,
            completed,
            failed,
            executable_count,
        )

    def record_execution_terminal(
        self,
        execution_id: str,
        group_id: str | None,
        status: str,
        completed: int,
        failed: int,
        executable_count: int,
        error_message: str | None = None,
    ) -> None:
        self._store_execution_state(
            execution_id,
            group_id,
            status,
            completed,
            failed,
            executable_count,
            error_message,
        )

    def record_execution_crash(
        self,
        execution_id: str,
        group_id: str | None,
        executable_count: int,
        error_message: str | None = None,
    ) -> None:
        """`run_layers` 自身抛错：状态必须钉成 failed，不能一直停在 running。
计数沿用最后一次 progress 快照（不清楚的照实记 0，不编造）；
`error_message` 与 `task:completed` 用的**用户面中文句**是同一句（P-232b）；
技术详情只写入调用点的 error 日志（P-275 收尾）。"""
        previous = self._execution_states.get(execution_id)
        completed = int(previous.get("completed", 0)) if previous is not None else 0
        failed = int(previous.get("failed", 0)) if previous is not None else 0
        self._store_execution_state(
            execution_id,
            group_id,
            EXECUTION_STATUS_FAILED,
            completed,
            failed,
            executable_count,
            error_message,
        )

    def execution_status(self, execution_id: str) -> dict[str, Any] | None:
        """只读快照：**恰好五个键**；查不到时回 `None`（路由据此回 404）。
`error_message`：成功或在途恒为 `None`；失败/崩溃则为当次错误信息（没有也 `None`）。"""
        self._prune_execution_states()
        record = self._execution_states.get(execution_id)
        if record is None:
            return None
        return {
            "status": record["status"],
            "completed": record["completed"],
            "failed": record["failed"],
            "pending": record["pending"],
            "error_message": record.get("error_message"),
        }



    async def execute(self, group_id: Any, session_id: Any) -> dict[str, Any]:
        """入口方法。**总在几毫秒内返回**——长尾发生在后台 `run_layers` 的逐节点生成里。
逐条判定依据，三点沿用既有行为：
- **先检查 groupId 是否为非空字符串**：按 JS 真值加类型判断（`0` / `""` /
`false` 和数字都会落进这一处）；
- **重入闸位于取画布此前**：先查 `running` 中的成员关系，同组在跑立刻 400，
不必等画布；
- **noop 提前返回也会消耗一个 executionId**：`next_execution_id` 在
「可执行数为 0」这条判定依据**此前**执行——空组同样推进计数器。"""
        if not is_truthy(group_id) or not isinstance(group_id, str):
            raise BadRequestError("groupId is required")
        if group_id in self.running:
            existing = self.running[group_id]
            raise BadRequestError(
                f"Group {group_id} is already executing "
                f"(executionId={existing.get('executionId')}). Wait for the current run "
                f"to finish or cancel via chat stop."
            )
        # ★ B-1 占位（审查）：check 与记录之间隔着
        # `await get_canvas` 的真实挂起点（画布锁有争用、冷加载走 to_thread），
        # 两个并发请求可双双过闸、各起一条云端任务。本行到下一个 await 之间
        # 无让出点——先原子占位，校验通过后转正；提前 return / 异常一律由
        # finally 归还。单线程运行时无此面，本段是 Python 并发语义的补偿实现。
        self.running[group_id] = {
            "executionId": None,  # 真实 id 在 get_canvas 之后才生成（既定次序）
            "groupId": group_id,
            "startedAt": int(time.time() * 1000),
        }
        promoted = False
        try:
            canvas = await self.canvas_service.get_canvas()
            nodes = canvas.get("nodes") if isinstance(canvas, dict) else []
            group_node = next(
                (node for node in nodes if _js_prop(node, "id") == group_id), None
            )
            if group_node is None:
                raise BadRequestError(f"Group node not found: {group_id}")
            group_node_type = _js_prop(group_node, "type")
            if group_node_type != NODE_TYPE_GROUP:
                # `{type:'group'}` 是消息里的**字面文本**，不是模板占位。
                raise BadRequestError(
                    f'Node {group_id} is type "{group_node_type}", not a group. '
                    "Use canvas_get_node to inspect, or canvas_list_nodes("
                    "{type:'group'}) to find a real group."
                )
            plan = resolve_executable_layers(canvas, group_id)
            execution_id = self.next_execution_id()
            if plan["executableCount"] == 0:
                reason = self.build_noop_reason(plan)
                self._logger.info(
                    "[group-exec] noop groupId=%s totalChildren=%s skipped=%s",
                    group_id, plan["totalChildren"], len(plan["skipped"]["nonExecutable"]),
                )
                # P-04：noop 也消耗了一个 executionId；记录成**直接终态**（什么都
                # 没跑，四计数全 0），查状态口的人不会看到一条永远 running 的幽灵。
                self.record_execution_terminal(
                    execution_id, group_id, EXECUTION_STATUS_SUCCEEDED, 0, 0, 0
                )
                return {
                    "executionId": execution_id,
                    "totalLayers": 0,
                    "executableCount": 0,
                    "totalChildren": plan["totalChildren"],
                    "skipped": {"nonExecutableCount": len(plan["skipped"]["nonExecutable"])},
                    "message": reason,
                    "noop": True,
                }
            node_map: dict[str, Any] = {}
            for layer in plan["layers"]:
                for node_id in layer:
                    node = next(
                        (n for n in nodes if _js_prop(n, "id") == node_id), None
                    )
                    if node is not None:
                        node_map[node_id] = node
            self.running[group_id] = {
                "executionId": execution_id,
                "groupId": group_id,
                "startedAt": int(time.time() * 1000),  # Date.now：毫秒纪元
            }
            promoted = True
            # P-04：记录在 `ensure_future` **之前**——路由 200 回到客户端时状态口
            # 必须已经查得到（否则一次极快的轮询会读到"未知"，把在途说成未知）。
            self.register_execution(execution_id, group_id, plan["executableCount"])
            self._logger.info(
                "[group-exec] start executionId=%s groupId=%s layers=%s "
                "executable=%s/%s sessionId=%s",
                execution_id, group_id, plan["layerCount"],
                plan["executableCount"], plan["totalChildren"],
                session_id if session_id is not None else "null",
            )
            # `this.runLayers(...).catch(...)`——后台跑，不 await。
            self._spawn_layers(plan, node_map, execution_id, session_id, canvas)
            return {
                "executionId": execution_id,
                "totalLayers": plan["layerCount"],
                "executableCount": plan["executableCount"],
                "totalChildren": plan["totalChildren"],
                "skipped": {"nonExecutableCount": len(plan["skipped"]["nonExecutable"])},
                "message": (
                    f"组执行已经启动（{plan['executableCount']} 个节点，"
                    f"分布在 {plan['layerCount']} 层）。跑完后系统会通过 "
                    f"task:completed 通知你。现在请结束当前回合——"
                    f"不要轮询。"
                ),
                "noop": False,
            }
        finally:
            if not promoted:
                self.running.pop(group_id, None)

    async def _run_layers_with_crash_handler(
        self,
        plan: dict[str, Any],
        node_map: dict[str, Any],
        execution_id: str,
        session_id: Any,
    ) -> None:
        """在 `runLayers` 的返回上挂一个 catch 回调（后台执行，不 await）。"""
        try:
            await self.run_layers(plan, node_map, execution_id, session_id)
        except Exception as error:  # noqa: BLE001 — 同一处置：归一化后发 task:completed
            failure = normalize_group_generation_thrown_failure(error)
            self._logger.error(
                "[group-exec] runLayers crashed executionId=%s groupId=%s: %s",
                execution_id, plan["groupId"], failure["error"],
            )
            # P-04：先把状态钉成 failed，再发通知——状态口是 UI 的完成判据，
            # 不许因为通知层异常（或顺序颠倒）让它在 running 上挂死。
            # P-232b：状态表与通知发**同一句**（局部变量，别各拼一份）。
            # P-275 收尾：这句会经状态口上组卡，必须是用户面中文；技术详情
            # （`failure["error"]`）只进上面那行 error 日志，不上屏。
            crash_message = GROUP_EXECUTOR_CRASH_USER_MESSAGE_ZH
            self.record_execution_crash(
                execution_id,
                plan.get("groupId"),
                plan.get("executableCount", 0),
                crash_message,
            )
            self.emit_task_completed(execution_id, session_id, {
                "status": "failed",
                "error_message": crash_message,
            })
            self.running.pop(plan["groupId"], None)

    # ── 后台 runner─────────────────────────────────

    async def run_layers(
        self,
        plan: dict[str, Any],
        node_map: dict[str, Any],
        execution_id: str,
        session_id: Any,
    ) -> None:
        """层与层之间串行，层内用 worker-pool 限制并发；某层一旦失败就 **fail-fast**、整组停止。
逐条判定依据，三点沿用既有行为：
- `outcome.ok` 按 **JS 真值**判断，并非**严格等于 true**；
- `completed_count` / `failed_count` / `skipped_count` 的值都是
**字符串**（字符串化后的结果），而非数字；
- `finally` 中清除 `running` 里的组记录——成功、失败、抛错三条路径
都会清重入记录（抛错路径由 crash handler 再删一次，操作幂等）。"""
        completed_nodes: list[str] = []
        failed_nodes: list[dict[str, Any]] = []
        try:
            for layer_index, layer in enumerate(plan["layers"]):
                nodes = [node_map[node_id] for node_id in layer if node_map.get(node_id)]
                if not nodes:
                    continue
                # P-421：需要同一次运行里下游立刻看见服务端 materializer 写回的
                # `data.path`；而本仓 `_EXECUTION_CANVAS` 是入口冻结快照，
                # 第二层起仍读旧 `nodes`，服务端新产物进不了下游参考。
                # 故多层时每层 dispatch 前重读一次画布。
                # 只换 `nodes`、保留入口 `edges`：边在开跑时定格，
                # 层间刷新不得让拓扑漂移。
                # 单层不刷：没有「同次运行内的下游」，语义上零收益，却会把
                # 既有「一次 execute 一次读画布」的采集窗口多推一格（重入闸／
                # 比对数值因此红，P-421 回归）。无快照同样维持旧行为、不新增读盘。
                current_snapshot = _EXECUTION_CANVAS.get()
                if len(plan["layers"]) > 1 and isinstance(current_snapshot, dict):
                    try:
                        fresh_canvas = await self.canvas_service.get_canvas()
                    except Exception as error:  # noqa: BLE001 — 一次读盘失败不该炸整组
                        # 读不到就照旧用入口快照继续跑：层间刷新是增益，不是前置条件。
                        self._logger.warning(
                            "[group-exec] layer snapshot refresh failure "
                            "executionId=%s layer=%s: %s",
                            execution_id, layer_index + 1, error,
                        )
                    else:
                        if isinstance(fresh_canvas, dict):
                            fresh_nodes = fresh_canvas.get("nodes")
                            _EXECUTION_CANVAS.set({
                                **current_snapshot,
                                "nodes": fresh_nodes if isinstance(fresh_nodes, list) else [],
                            })
                        else:
                            self._logger.warning(
                                "[group-exec] layer snapshot refresh failure "
                                "executionId=%s layer=%s: canvas value is %s",
                                execution_id, layer_index + 1,
                                type(fresh_canvas).__name__,
                            )
                self._logger.info(
                    "[group-exec] executionId=%s layer=%s/%s dispatching %s node(s)",
                    execution_id, layer_index + 1, len(plan["layers"]), len(nodes),
                )
                outcomes = await self.run_layer_with_concurrency(
                    nodes, MAX_LAYER_CONCURRENCY
                )
                for outcome in outcomes:
                    if is_truthy(outcome.get("ok")):
                        completed_nodes.append(outcome["nodeId"])
                    else:
                        failed_nodes.append({
                            "id": outcome["nodeId"],
                            "error": outcome["error"],
                        })
                # P-04：每层收梢推进一次计数（状态口在途中也照实报"已完成几个"）。
                self.record_execution_progress(
                    execution_id,
                    len(completed_nodes),
                    len(failed_nodes),
                    plan["executableCount"],
                )
                if failed_nodes:
                    self._logger.warning(
                        "[group-exec] fail-fast stop executionId=%s layer=%s failedCount=%s",
                        execution_id, layer_index + 1, len(failed_nodes),
                    )
                    break
            status = "failed" if failed_nodes else "succeeded"
            error_message: str | None
            if not failed_nodes:
                error_message = None
            else:
                # P-275：节点 id 只进日志——用户面 `error_message` 不许出现内部
                # 编号与英文壳（P-275-a）。日志保留 id＋原因，排障锚不丢。
                self._logger.warning(
                    "[group-exec] failed nodes executionId=%s: %s",
                    execution_id,
                    "; ".join(
                        f"{item['id']}: {item['error']}" for item in failed_nodes
                    ),
                )
                error_message = build_group_failure_user_message(failed_nodes)
            # P-04：终态先落状态表，再发 `task:completed`——UI 轮询的是这张表，
            # 通知层是空实现（NullEventBus）时状态口也必须能走到终态。
            # P-232b：状态表与通知发**同一句** `error_message`（成功为 None）。
            self.record_execution_terminal(
                execution_id,
                plan["groupId"],
                status,
                len(completed_nodes),
                len(failed_nodes),
                plan["executableCount"],
                error_message,
            )
            self.emit_task_completed(execution_id, session_id, {
                "status": status,
                "outputs": {
                    "group_id": plan["groupId"],
                    "completed_count": str(len(completed_nodes)),
                    "failed_count": str(len(failed_nodes)),
                    "skipped_count": str(len(plan["skipped"]["nonExecutable"])),
                },
                "error_message": error_message,
            })
            self._logger.info(
                "[group-exec] run finished executionId=%s groupId=%s status=%s "
                "completed=%s failed=%s",
                execution_id, plan["groupId"], status,
                len(completed_nodes), len(failed_nodes),
            )
        finally:
            self.running.pop(plan["groupId"], None)

    async def run_layer_with_concurrency(
        self, nodes: list[Any], limit: int
    ) -> list[Any]:
        """worker-pool：空出一个槽位就补进一个任务。
`nextIndex++` 与结果写位之间不存在 await——在 asyncio 单线程模型里这一拍是原子的，
效果与 JS 的同步自增相同。"""
        results: list[Any] = [None] * len(nodes)
        next_index = 0

        async def worker() -> None:
            nonlocal next_index
            while True:
                index = next_index
                next_index += 1
                if index >= len(nodes):
                    return
                results[index] = await self.dispatch_node(nodes[index])

        worker_count = min(limit, len(nodes))
        if worker_count > 0:
            await asyncio.gather(*(worker() for _ in range(worker_count)))
        return results

    # ── 逐节点 dispatch─────────────────────────────

    async def dispatch_node(self, node: Any) -> dict[str, Any]:
        """把单个画布节点翻译成一次引擎调用。
三点沿用既有行为：
- **data 默认按空对象处理**：`null` 或缺失时视为 `{}`（空值合并不同于 `||`——
空 dict 不会触发）；
- `prompt` / `modelId` 只要并非字符串，统一按空串读；
- backend 三级定夺：`data.backend` 须是非空字符串才会采用
（按 **JS 真值**——空串被落下）→ `resolve_backend(model_id, type)` →
`default_backend_for(type)`；三者皆空时，产出形态为 `无法解析后端`
的 outcome（`ok: false`，且**不抛异常**）。"""
        data = _js_prop(node, "data")
        data = data if isinstance(data, dict) else {}
        prompt = data.get("prompt") if isinstance(data.get("prompt"), str) else ""
        model_id = data.get("model_id") if isinstance(data.get("model_id"), str) else ""
        params = self.read_string_record(data.get("params"))
        if _js_prop(node, "type") == NODE_TYPE_TEXT:
            return await self.dispatch_text_node(node, data, prompt, model_id, params)
        data_backend = data.get("backend")
        backend = (
            data_backend
            if isinstance(data_backend, str) and is_truthy(data_backend)
            else self.resolve_backend(model_id, _js_prop(node, "type"))
        )
        if backend is None:
            backend = self.default_backend_for(_js_prop(node, "type"))
        if backend is None:
            message = (
                f"无法为 {_js_prop(node, 'type')} 节点 {_js_prop(node, 'id')} "
                f"解析后端（model_id={model_id}）"
            )
            outcome: dict[str, Any] = {
                "nodeId": _js_prop(node, "id"),
                "ok": False,
            }
            outcome.update(normalize_group_generation_message(message))
            return outcome
        image_paths, video_paths, audio_paths, text_paths = await self._reference_paths(
            prompt, data, _js_prop(node, "id")
        )
        filename = f"group-rerun-{_js_prop(node, 'id')}"
        self.emit_node_generating(_js_prop(node, "id"), "mark", {
            "prompt": prompt,
            "model": model_id,
            "modelId": model_id,
            "backend": backend,
            "phase": "generating",
            "params": params,
        })
        try:
            model_prompt = (
                await self.compose_media_prompt(prompt, text_paths)
                if _js_prop(node, "type") in (NODE_TYPE_IMAGE, NODE_TYPE_VIDEO)
                else prompt
            )
            outcome = await self.run_generator(
                node, backend, model_id, model_prompt, prompt, params,
                image_paths, video_paths, audio_paths, text_paths, filename,
            )
            if not is_truthy(outcome.get("ok")):
                self.emit_node_generating(_js_prop(node, "id"), "mark", {
                    "prompt": prompt,
                    "model": model_id,
                    "modelId": model_id,
                    "backend": backend,
                    "params": params,
                    "error": outcome.get("userMessage"),
                    "errorStatus": outcome.get("errorStatus"),
                })
            return outcome
        except Exception as error:  # noqa: BLE001 — 归一化后回 ok:false 的 outcome
            outcome = {
                "nodeId": _js_prop(node, "id"),
                "ok": False,
            }
            outcome.update(normalize_group_generation_thrown_failure(error))
            self._logger.warning(
                "[group-exec] dispatch error nodeId=%s type=%s: %s",
                _js_prop(node, "id"), _js_prop(node, "type"), outcome["error"],
            )
            self.emit_node_generating(_js_prop(node, "id"), "mark", {
                "prompt": prompt,
                "model": model_id,
                "modelId": model_id,
                "backend": backend,
                "params": params,
                "error": outcome.get("userMessage"),
                "errorStatus": outcome.get("errorStatus"),
            })
            return outcome

    async def _reference_paths(
        self, prompt: str, data: dict[str, Any], node_id: Any = None
    ) -> tuple[list[str], list[str], list[str], list[str]]:
        """`restoreCanvasReferencePaths` 涉及的四个桶。
单独抽一个协程的原因：四个 `resolveAssetPaths` 属于**并行语义**的四个 await
（对象字面量中并排 await，Promise 会同时起跑）——其形态就是 `asyncio.gather`。
## 四桶统一多一层：画布边上的服务端卡（四桶接入方式相同）
执行器不只读持久化 id：`runNode` 先把**全图边**收成 `incomingByTarget`，
再逐节点解析四个桶，四桶全部经过 `incomingSourceIds`。本仓库执行器位于网关侧，
原先只读 `data.reference*Ids`
⇒ 当用户拉一条服务端卡→生成卡的边、节点上又没有持久化 id 时，群组跑起来会
**不带参考**（真栈实测：首跑与重跑都出现 `referenceTextIds`
＝键不存在、工作流无正文；图/视频/音频三桶存在同样的缺口）。
现在四个桶采用同一取法（`_merge_reference_paths_live_first`）：**入边在前、
持久化 id 追加于后**，并按路径去重（resolve 族两段共用一个 `seen2`）。"""
        canvas = _EXECUTION_CANVAS.get()
        persisted_image_paths = await self.resolve_asset_paths(
            self.read_string_array(data.get("referenceImageIds"))
        )
        persisted_video_paths = await self.resolve_asset_paths(
            self.read_string_array(data.get("referenceVideoIds"))
        )
        persisted_audio_paths = await self.resolve_asset_paths(
            self.read_string_array(data.get("referenceAudioIds"))
        )
        persisted_text_paths = await self.resolve_asset_paths(
            self.read_string_array(data.get("referenceTextIds"))
        )
        restored = restore_canvas_reference_paths(prompt, {
            "image": _merge_reference_paths_live_first(
                await self._live_upstream_paths(node_id, canvas, NODE_TYPE_IMAGE),
                persisted_image_paths,
            ),
            "video": _merge_reference_paths_live_first(
                await self._live_upstream_paths(node_id, canvas, NODE_TYPE_VIDEO),
                persisted_video_paths,
            ),
            "audio": _merge_reference_paths_live_first(
                await self._live_upstream_paths(node_id, canvas, NODE_TYPE_AUDIO),
                persisted_audio_paths,
            ),
            "text": _merge_reference_paths_live_first(
                await self._live_upstream_text_paths(node_id, canvas),
                persisted_text_paths,
            ),
        })
        return (
            restored["image"], restored["video"], restored["audio"], restored["text"],
        )

    async def _live_upstream_text_paths(self, node_id: Any, canvas: Any) -> list[str]:
        """画布上有服务端文本卡时，转换成工作区路径（文本桶入口）。
解析本体统一放在 `_live_upstream_paths`，图、视频、
音频三个桶按同一方式接入（`runNode` 四桶都走 `incomingSourceIds`）；此处
只钉文本桶。文本桶特有的对应注记（`resolveReferenceTexts`、
nodeId 资产元替换口径）也迁到那边统一维护。"""
        return await self._live_upstream_paths(node_id, canvas, NODE_TYPE_TEXT)

    async def _live_upstream_paths(
        self, node_id: Any, canvas: Any, node_type: str
    ) -> list[str]:
        """画布边上的服务端卡 → 工作区路径（`runNode` 四桶的入边段）。
两类来路按既定优先级各取一条路径：
1. 源节点自己的 `data.path`（图桶直接读源节点的路径字段，文本桶第二支同样如此）；
2. 只有 `assetId`、没有 `data.path` 时，回落到资产行里的 `path`——
**批量解析**，避免在循环里做逐条 I/O（见工程规范第 8 条）。
★ **第 2 支并非与逐条实现完全一致**：
`getAssetMetaByNodeIdFromStore` 那条路的做法——按 **nodeId** 查资产元
（别名由 `buildNodeIdMetaAliases` 预先插入）；本仓库没有
nodeId 维度的资产元 store，回落方案＝用节点的 `assetId` 查**资产行**。
文本桶早期只读顶层 `assetId`；现在四桶统一，再以 `data.assetId` 做同形
兜底——图桶的取法是先 `nodeData.assetId`、后 `node2.assetId`，
前端的 `assetIdOf` 采用同一形态（见 `web/src/canvas/persistFile.ts`）。
这样行为**只增不减**：原先这一处回空表，如今会多解析出与 store 查找同源的路径。
★ 视频/音频桶的入边段**不读节点字段**、只走 store；
本仓库则统一先读 `data.path`——本仓库媒体节点由
`build_asset_node_data` 无条件投影 `data.path`（投影逻辑位于
`src/canvas/asset_projection.py`），
两个来源同值，取先到者结果等值。
类型过滤规则：入边段的 `sourceMeta.type` 须等于该桶名；服务端节点的 `type`
只要不等于 `node_type` 就不会进该桶。（文本桶第二支还要求 `getNodeById`
存在才走——网关侧快照就是节点表，恒等价于存在。）
`canvas` 是**入口拍下的快照**（`execute`／`execute_node` 已读过一次）：
不在 dispatch 里再读盘——执行开始那一刻拍下全图边，再逐节点跑。
直接调用 `dispatch_node` 且不给出快照的调用方维持旧行为
（本层只做加法：缺快照就不解析服务端边）。"""
        if not isinstance(canvas, dict) or not isinstance(node_id, str) or node_id == "":
            return []
        raw_nodes = canvas.get("nodes")
        nodes = raw_nodes if isinstance(raw_nodes, list) else []
        by_id = {
            node.get("id"): node
            for node in nodes
            if isinstance(node, dict) and isinstance(node.get("id"), str)
        }
        paths: list[str] = []
        seen: set[str] = set()
        asset_fallbacks: list[str] = []
        for source_id in incoming_source_ids(canvas.get("edges"), node_id):
            source = by_id.get(source_id)
            if source is None or source.get("type") != node_type:
                continue
            data = source.get("data")
            data = data if isinstance(data, dict) else {}
            path = data.get("path")
            if isinstance(path, str) and path != "":
                if path not in seen:
                    seen.add(path)
                    paths.append(path)
                continue
            asset_id = source.get("assetId")
            if not (isinstance(asset_id, str) and asset_id != ""):
                mirror = data.get("assetId")
                if isinstance(mirror, str) and mirror != "":
                    asset_id = mirror
            if (
                isinstance(asset_id, str)
                and asset_id != ""
                and asset_id not in asset_fallbacks
            ):
                asset_fallbacks.append(asset_id)
        if asset_fallbacks:
            for path in await self.resolve_asset_paths(asset_fallbacks):
                if path not in seen:
                    seen.add(path)
                    paths.append(path)
        return paths

    async def dispatch_text_node(
        self,
        node: Any,
        data: dict[str, Any],
        prompt: str,
        model_id: str,
        params: dict[str, str],
    ) -> dict[str, Any]:
        """文本节点重跑，状态生命周期由 TextGenerationService 管理。
两点沿用既有行为：名册命中且带 id 才覆盖 `modelId`；presentation
的键序为 `prompt / model / modelId / backend? / params`（可选键按此次序展开）。
`signal` 恒为 `None`（运行环境没有 AbortController，已记录）。"""
        entry = self._find_text_model(model_id)
        resolved_model_id = entry.get("id") if entry is not None else model_id
        presentation: dict[str, Any] = {
            "prompt": prompt,
            "model": resolved_model_id,
            "modelId": resolved_model_id,
        }
        if entry is not None and entry.get("backend"):
            presentation["backend"] = entry["backend"]
        presentation["params"] = params
        self.emit_node_generating(_js_prop(node, "id"), "mark", {
            **presentation,
            "phase": "pending",
        })
        try:
            image_paths, video_paths, audio_paths, text_paths = (
                await self._reference_paths(prompt, data, _js_prop(node, "id"))
            )
            payload: dict[str, Any] = {
                "model_id": resolved_model_id,
                "prompt": prompt,
            }
            if len(params) > 0:
                payload["params"] = params
            payload["replace_node_id"] = _js_prop(node, "id")
            payload["source_node_id"] = _js_prop(node, "id")
            if image_paths:
                payload["image_paths"] = image_paths
            if text_paths:
                payload["text_paths"] = text_paths
            if video_paths:
                payload["video_paths"] = video_paths
            if audio_paths:
                payload["audio_paths"] = audio_paths
            if self.text_engine is None:
                raise RuntimeError("Text generation engine is not wired")
            result = await self.text_engine.generate_text(payload, None)
            outcome = self.outcome_from_result(_js_prop(node, "id"), result)
            if is_truthy(outcome.get("ok")):
                self.emit_node_generating(_js_prop(node, "id"), "clear", {})
            else:
                self.emit_node_generating(_js_prop(node, "id"), "mark", {
                    **presentation,
                    "error": outcome.get("userMessage"),
                    "errorStatus": outcome.get("errorStatus"),
                })
            return outcome
        except Exception as error:  # noqa: BLE001 — 与 dispatchNode 同一处置
            outcome = {
                "nodeId": _js_prop(node, "id"),
                "ok": False,
            }
            outcome.update(normalize_group_generation_thrown_failure(error))
            self._logger.warning(
                "[group-exec] text dispatch error nodeId=%s: %s",
                _js_prop(node, "id"), outcome["error"],
            )
            self.emit_node_generating(_js_prop(node, "id"), "mark", {
                **presentation,
                "error": outcome.get("userMessage"),
                "errorStatus": outcome.get("errorStatus"),
            })
            return outcome

    def _find_text_model(self, model_id: str) -> dict[str, Any] | None:
        """在 `TEXT_MODELS` 里找到第一条 `id` 或 `model_name` 命中的条目。
数据来源 = `canvas.model_registries.TEXT_MODELS`（见该模块的头注）。
命中时采用条目自己的 id；没命中则 `model_id` 原样使用、
presentation 不携带 backend——**"没命中"是合法的一格**，不是降级。"""
        for entry in self.model_registries.get("text", []):
            if entry.get("id") == model_id or entry.get("model_name") == model_id:
                return entry
        return None

    async def run_generator(
        self,
        node: Any,
        backend: str,
        model_id: str,
        prompt: str,
        display_prompt: str,
        params: dict[str, str],
        image_paths: list[str],
        video_paths: list[str],
        audio_paths: list[str],
        text_paths: list[str],
        filename: str,
    ) -> dict[str, Any]:
        """内层 switch 的外壳。`withRequestSource` 属于遥测
（运行环境缺失），这里直接调用内层。"""
        return await self._run_generator_inner(
            node, backend, model_id, prompt, display_prompt, params,
            image_paths, video_paths, audio_paths, text_paths, filename,
        )

    async def _run_generator_inner(
        self,
        node: Any,
        backend: str,
        model_id: str,
        prompt: str,
        display_prompt: str,
        params: dict[str, str],
        image_paths: list[str],
        video_paths: list[str],
        audio_paths: list[str],
        text_paths: list[str],
        filename: str,
    ) -> dict[str, Any]:
        """按节点类型选择引擎方法。
四点沿用既有行为：
- **image 且带 video/audio 引用路径时改走 `generateVideo`**——
载荷里**依旧带上** image_paths，这是"图生视频"那条路；
- image 的 `prompt` **原样**传入（空串也带），video 侧空串**省略**，
audio 又是原样——三种类型对空 prompt 有三种处置，别统一；
- `model_id` 为空串时省略；
- `params` 只在非空对象时携带（四种类型一致）。"""
        if self.generate_engine is None:
            raise RuntimeError("Generation engine is not wired")
        node_id = _js_prop(node, "id")
        node_type = _js_prop(node, "type")
        # ★ 文本参考桶**不进引擎载荷**（第四刀）：它在
        # `dispatch_node` 里已经被 `compose_media_prompt` 读成正文、拼进 `prompt`；
        # 引擎的 `_reference_params` 只放行图/视频/音频三个参考键，带 `text_paths`
        # 会得到 `reference-paths-unsupported`（`comfyui_engine.py` 的
        # `REFERENCE_UPLOAD_MEDIA_KINDS`）。这里是"执行器自己吃掉"的落点。
        if node_type == NODE_TYPE_IMAGE:
            if video_paths or audio_paths:
                result = await self.generate_engine.generate_video({
                    "backend": backend,
                    **({"model_id": model_id} if model_id else {}),
                    "prompt": prompt,
                    "display_prompt": display_prompt,
                    **({"image_paths": image_paths} if image_paths else {}),
                    **({"video_paths": video_paths} if video_paths else {}),
                    **({"audio_paths": audio_paths} if audio_paths else {}),
                    **({"params": params} if len(params) > 0 else {}),
                    "replace_node_id": node_id,
                    "source_tool": "canvas_execute_group",
                    "filename": filename,
                })
                return self.outcome_from_result(node_id, result)
            result = await self.generate_engine.generate_image({
                "backend": backend,
                **({"model_id": model_id} if model_id else {}),
                "prompt": prompt,
                "display_prompt": display_prompt,
                **({"image_paths": image_paths} if image_paths else {}),
                **({"params": params} if len(params) > 0 else {}),
                "replace_node_id": node_id,
                "source_tool": "canvas_execute_group",
                "filename": filename,
            })
            return self.outcome_from_result(node_id, result)
        if node_type == NODE_TYPE_VIDEO:
            result = await self.generate_engine.generate_video({
                "backend": backend,
                **({"model_id": model_id} if model_id else {}),
                **({"prompt": prompt} if prompt else {}),
                "display_prompt": display_prompt,
                **({"image_paths": image_paths} if image_paths else {}),
                **({"video_paths": video_paths} if video_paths else {}),
                **({"audio_paths": audio_paths} if audio_paths else {}),
                **({"params": params} if len(params) > 0 else {}),
                "replace_node_id": node_id,
                "source_tool": "canvas_execute_group",
                "filename": filename,
            })
            return self.outcome_from_result(node_id, result)
        if node_type == NODE_TYPE_AUDIO:
            result = await self.generate_engine.generate_audio({
                "backend": backend,
                **({"model_id": model_id} if model_id else {}),
                "prompt": prompt,
                **({"text_paths": text_paths} if text_paths else {}),
                **({"params": params} if len(params) > 0 else {}),
                "replace_node_id": node_id,
                "source_tool": "canvas_execute_group",
                "filename": filename,
            })
            return self.outcome_from_result(node_id, result)
        outcome = {
            "nodeId": node_id,
            "ok": False,
        }
        outcome.update(normalize_group_generation_message(
            f"{UNSUPPORTED_NODE_RESULT}:{node_type}"
        ))
        return outcome

    # ── 事件载荷───────────────────

    def emit_node_generating(
        self, node_id: Any, action: str, fields: dict[str, Any]
    ) -> None:
        """拼装 `canvas:node-generating` 的载荷。
三点沿用既有行为：
- 键序：`type`、`nodeId`、`action`，接着 `prompt?`、`model?`、`modelId?`，然后是
`backend?`、`phase?`、`generationStartedAt?`，最后 `params?`、`error?`、`errorStatus?` 这几格；
- `prompt`、`model`、`modelId`、`backend` 及 `phase`、`errorStatus` 都按 **JS 真值**
展开（空串**不带**）；`error` 按**存在性**展开（即便给的是
空串也带）；`generationStartedAt` 仅在动作是 `mark`、阶段并非
`pending` 且 `error` 缺席时携带——"排队与失败都不算
开始生成"；
- `params` 按"真值且非空对象"展开。"""
        self._logger.info(
            "[node-generating] emit nodeId=%s action=%s", node_id, action
        )
        payload: dict[str, Any] = {
            "type": "canvas_node_generating",
            "nodeId": node_id,
            "action": action,
        }
        if is_truthy(fields.get("prompt")):
            payload["prompt"] = fields["prompt"]
        if is_truthy(fields.get("model")):
            payload["model"] = fields["model"]
        if is_truthy(fields.get("modelId")):
            payload["modelId"] = fields["modelId"]
        if is_truthy(fields.get("backend")):
            payload["backend"] = fields["backend"]
        if is_truthy(fields.get("phase")):
            payload["phase"] = fields["phase"]
        if (
            action == "mark"
            and fields.get("phase") != "pending"
            and "error" not in fields
        ):
            payload["generationStartedAt"] = _utc_iso_ms()
        params = fields.get("params")
        if is_truthy(params) and len(params) > 0:
            payload["params"] = params
        if "error" in fields:
            payload["error"] = fields["error"]
        if is_truthy(fields.get("errorStatus")):
            payload["errorStatus"] = fields["errorStatus"]
        self.event_bus.emit("canvas:node-generating", payload)

    def outcome_from_result(self, node_id: Any, result: Any) -> dict[str, Any]:
        """把 `GenerateResponse` 翻译成 outcome。
`result.ok` 按 **JS 真值**判断；失败时走 `normalizeGroupGenerationResultFailure`
（`error_code` 不进入展示文案——那条注释在 ）。"""
        if is_truthy(_member(result, "ok")):
            return {"nodeId": node_id, "ok": True}
        outcome: dict[str, Any] = {
            "nodeId": node_id,
            "ok": False,
        }
        outcome.update(normalize_group_generation_result_failure(result))
        return outcome

    def emit_task_completed(
        self, execution_id: str, session_id: Any, payload: dict[str, Any]
    ) -> None:
        """拼装 `task:completed` 的载荷。
键序为 `task_id`、`status`，其后 `outputs?`、`error_message?`、`session_id?`；
`outputs`、`error_message`、`session_id` 均按 **JS 真值**展开
（空串/None 不带）。"""
        event_payload: dict[str, Any] = {
            "task_id": f"group-exec-{execution_id}",
            "status": payload["status"],
        }
        if is_truthy(payload.get("outputs")):
            event_payload["outputs"] = payload["outputs"]
        if is_truthy(payload.get("error_message")):
            event_payload["error_message"] = payload["error_message"]
        if is_truthy(session_id):
            event_payload["session_id"] = session_id
        self.event_bus.emit("task:completed", event_payload)

    # ── helpers─────────────────────────────────────

    async def resolve_asset_paths(self, asset_ids: list[str]) -> list[str]:
        """资产 id → 工作区相对路径。
找不到的资产**静默跳过**——引擎调用会返回更清楚的 "reference required"
错误。记录里的 `path` 按 JS 真值判断（空串路径不带）。"""
        if len(asset_ids) == 0:
            return []
        out: list[str] = []
        if self.assets is not None:
            for asset_id in asset_ids:
                record = await self.assets.get(asset_id)
                path = _member(record, "path")
                if is_truthy(path):
                    out.append(path)
        return out

    async def compose_media_prompt(self, prompt: str, text_paths: list[str]) -> str:
        """用持久化的文本引用路径重建面向模型的媒体提示词。
三点沿用既有行为：
- 路径表按 SameValueZero 去重（在字符串上即相等去重）；
- 对读出的内容做 trim 必须经由 `trim_text`；
- 内容表先剔除假值（空串 / None），随后以空行连接。"""
        if len(text_paths) == 0:
            return prompt
        contents: list[str] = []
        for text_path in dict.fromkeys(text_paths):
            reference = parse_canvas_reference(text_path)
            if reference is not None and reference.get("target") == "entity":
                contents.append("")
                continue
            try:
                prepared_path = text_path
                if reference is not None:
                    if self.canvas_references is None:
                        raise RuntimeError("参考服务不可用")
                    prepared_path = await self.canvas_references.prepare(reference)
                if self.workspace_path is None or self.read_file is None:
                    raise RuntimeError("Workspace file reader is not wired")
                resolved = self.workspace_path.safe_resolve(prepared_path)
                contents.append(trim_text(await self.read_file(resolved)))
            except Exception as error:  # noqa: BLE001 — 同一处置
                if is_canvas_reference_uri(text_path):
                    raise
                self._logger.warning(
                    "[group-exec] unable to load text reference path=%s: %s",
                    text_path,
                    error if isinstance(error, Exception) else str(error),
                )
                contents.append("")
        return compose_prompt_with_reference_text(
            "\n\n".join(content for content in contents if is_truthy(content)),
            prompt,
        )

    def resolve_backend(self, model_id: str, node_type: Any) -> str | None:
        """按 model_id 在静态名册里查找 backend。
`!modelId` 按 JS 真值判断；池按节点类型三选一（text 没有池——那是
`dispatchTextNode` 的另一条路）。"""
        if not is_truthy(model_id):
            return None
        if node_type == NODE_TYPE_IMAGE:
            pool = self.model_registries.get("image", [])
        elif node_type == NODE_TYPE_VIDEO:
            pool = self.model_registries.get("video", [])
        elif node_type == NODE_TYPE_AUDIO:
            pool = self.model_registries.get("audio", [])
        else:
            return None
        for entry in pool:
            if entry.get("id") == model_id or entry.get("model_name") == model_id:
                return entry.get("backend")
        return None

    def default_backend_for(self, node_type: Any) -> str | None:
        """兜底 backend 的来源：渲染端 hook 默认用 `nano_banana`。
★ 差异记录：三个历史兜底值（`nano_banana`、
`minimax` / `minimax_tts`）属于**历史后端名**；本仓库的执行者只有一个
（由 `app.py` 注入的 ComfyUIGenerateEngine），而引擎闸只认 `comfyui`——
就像既有记录所说："客户端送历史后端名的值……不能一路走到引擎闸才炸"（见 `generation.py` 的 E-16）。
人工路径跑过：菜单建的卡不写 `data.backend` ⇒ 落此处拿到 `minimax`
⇒ 引擎闸返回 `unsupported-backend:minimax`、片子永远发不出去（云端零请求）。
因此，对三种**媒体**类型，兜底统一归一为 `ENGINE_BACKEND`；**非媒体类型仍回 `None`**
（`无法解析后端` 那条保持不变——sticker 用例钉着）。"""
        if node_type == NODE_TYPE_IMAGE:
            return ENGINE_BACKEND
        if node_type == NODE_TYPE_VIDEO:
            return ENGINE_BACKEND
        if node_type == NODE_TYPE_AUDIO:
            return ENGINE_BACKEND
        return None

    @staticmethod
    def read_string_record(value: Any) -> dict[str, str]:
        """`readStringRecord(v2)`（**执行器自带的那一份**）。
⚠️ 与 `placeholder_lifecycle.read_string_record` **并非同一个函数**：那个
非对象回 `None`，这个**恒回 `{}`**。别混用。
**非对象判定依据**会挡掉字符串/数字/布尔；数组**能过**（JS 的
`typeof` 对数组同样报 "object"）——空数组没有条目，照样得到 `{}`；
数组有条目时，按下标字符串键收集字符串值。"""
        if not is_truthy(value) or not isinstance(value, (dict, list)):
            return {}
        if isinstance(value, list):
            return {
                str(index): item
                for index, item in enumerate(value)
                if isinstance(item, str)
            }
        return {
            key: item for key, item in value.items() if isinstance(item, str)
        }

    @staticmethod
    def read_string_array(value: Any) -> list[str]:
        """`readStringArray(v2)`——与
`placeholder_lifecycle.read_string_array` 形状相同（那一份有真跑对照）。"""
        return read_string_array(value)

    def next_execution_id(self) -> str:
        """`nextExecutionId` 的构成：时间戳的 36 进制串拼接执行计数器。"""
        self.execution_counter += 1
        return f"{_to_base36(int(time.time() * 1000))}-{self.execution_counter}"

    def is_node_executing(self, node_id: Any) -> bool:
        """该节点当前是否正占着重入槽（P-487：生成口在建卡**之前**用它做无副作用拒绝）。
Why 单独开只读口、而不让路由直接读 `running`：`running` 是执行器的内部表
（条目形状与占位期语义都在本类里）；路由只该问"在不在跑"，不应理解条目结构。"""
        return isinstance(node_id, str) and node_id in self.running

    def running_execution_id(self, node_id: Any) -> str | None:
        """在跑节点的执行号；占位期（真实 id 尚未生成）回 `None`。
`None` 的两义（不在跑 / 在跑但未分配 id）由调用方用 `is_node_executing`
区分——本方法只回答问题本身，不造第三个返回值。"""
        if not isinstance(node_id, str):
            return None
        entry = self.running.get(node_id)
        value = entry.get("executionId") if isinstance(entry, dict) else None
        return value if isinstance(value, str) else None

    def build_noop_reason(self, plan: dict[str, Any]) -> str:
        """立即 no-op 时面向用户的理由；两条文案各自成句（含 `—`）。"""
        if plan["totalChildren"] == 0:
            return f"Group {plan['groupId']} is empty — nothing to execute."
        return (
            f"Group {plan['groupId']} has no re-executable children. All "
            f"{plan['totalChildren']} child(ren) were skipped: "
            f"{len(plan['skipped']['nonExecutable'])} non-re-executable node(s) "
            f"(user uploads, placeholders, tables, or nested groups). No "
            f"background task was started; the agent should respond now instead "
            f"of waiting for a notification."
        )


    async def execute_node(self, node_id: Any, session_id: Any) -> dict[str, Any]:
        """单节点执行入口（**本仓库自造**，供 `/api/generate/image|video` 用）。
## 为什么需它（`execute` 覆盖不了这一处）
`execute` 只接受**组**：它的做法是按父 id 等于组 id 收集孩子
（`resolve_executable_layers`），组不存在、或那个 id 并非组，
都回 400。而 `/api/generate/*` 要的是「建一张卡、把它跑起来」——
那张卡属于**散节点**，没有组可给；也**不该**为它现造一个"一张卡的组"：
本入口不建这种组（单个占位符不建组，单节点自己跑）；
"一组一张卡并非会产出的形态"这句话属于**本仓库措辞**。
## 出网形态沿用 `execute` 的契约，仅一处不同
- 重入闸位于取画布**此前**、`noop` 早退**也消耗** executionId：与 `execute` 相同；
- 出网的两支（`noop` / `started`）键集合与 `execute` 一致；
文案里把 "Group" 换成 "Generation" 是本入口自己的措辞（记录在案
——本入口是新立的，没有现成措辞可用）；
- 后台那段沿用**同一个** `_run_layers_with_crash_handler`（`task:completed` 与
crash 归一化都在同一处）；
- **唯一不同处**：执行方案是"一张卡、一层"（组那支由拓扑分层算出）。
`plan["groupId"]` 这一处填的是**节点 id**——在 `run_layers` 里它只充当
重入表的键与日志标签；组那支填的则是组 id。
⚠️ 不可执行的那一处（**节点不可重跑**）**回 400 而非 noop**：
组那支会把不可执行的孩子**跳过**（组里混着别的东西是正常情况），
而此处只有一个节点——跳过它等于"整条口什么都没干却说已开始"。"""
        if not is_truthy(node_id) or not isinstance(node_id, str):
            raise BadRequestError("nodeId is required")
        if node_id in self.running:
            existing = self.running[node_id]
            raise NodeAlreadyExecutingError(
                node_id, existing.get("executionId")
            )
        # 原子闸：上面的 `in` 判断到下面的占位之间**没有 await**——同一节点绝不双跑。
        # 生成口另在建卡前做了前置闸（顺序请求零写入拒绝）；真并发窗口内第二发
        # 可能已复用建卡才走到这里（边界见 `NodeAlreadyExecutingError`）。
        # ★ B-1 占位（审查）：与 execute 同构——check 与记录之间
        # 隔着 `await get_canvas` 的真实挂起点，先原子占位、校验通过后转正、
        # finally 归还。两处闸必须一起修，只修组那支节点那支照样双发过闸。
        self.running[node_id] = {
            "executionId": None,  # 真实 id 在 get_canvas 之后才生成（既定次序）
            "groupId": node_id,
            "startedAt": int(time.time() * 1000),
        }
        promoted = False
        try:
            canvas = await self.canvas_service.get_canvas()
            nodes = canvas.get("nodes") if isinstance(canvas, dict) else []
            node = next(
                (item for item in nodes if _js_prop(item, "id") == node_id), None
            )
            if node is None:
                raise BadRequestError(f"Node not found: {node_id}")
            if not is_reexecutable_generation_node(node):
                raise BadRequestError(
                    f'Node {node_id} is type "{_js_prop(node, "type")}" and cannot be '
                    "executed: either no model_id exists, or the status is one of the "
                    "five non-resubmittable states)"
                )
            execution_id = self.next_execution_id()
            plan: dict[str, Any] = {
                "groupId": node_id,
                "layers": [[node_id]],
                "layerCount": 1,
                "executableCount": 1,
                "totalChildren": 1,
                "skipped": {"nonExecutable": []},
            }
            self.running[node_id] = {
                "executionId": execution_id,
                "groupId": node_id,
                "startedAt": int(time.time() * 1000),  # Date.now：毫秒纪元
            }
            promoted = True
            # P-04：单节点入口与组入口共用同一份状态表（同一台执行器）。
            self.register_execution(execution_id, node_id, 1)
            self._logger.info(
                "[group-exec] start executionId=%s nodeId=%s sessionId=%s",
                execution_id,
                node_id,
                session_id if session_id is not None else "null",
            )
            self._spawn_layers(plan, {node_id: node}, execution_id, session_id, canvas)
            return {
                "executionId": execution_id,
                "totalLayers": 1,
                "executableCount": 1,
                "totalChildren": 1,
                "skipped": {"nonExecutableCount": 0},
                "message": (
                    "生成已经启动（1 个节点，1 层）。结束时你会收到 "
                    "task:completed 事件。请收尾当前回合——"
                    "不要轮询。"
                ),
                "noop": False,
            }
        finally:
            if not promoted:
                self.running.pop(node_id, None)

    def _spawn_layers(
        self,
        plan: dict[str, Any],
        node_map: dict[str, Any],
        execution_id: str,
        session_id: Any,
        canvas: Any,
    ) -> None:
        """启动后台层跑，并把入口拍下的画布快照按 **task 上下文** 带进去。
Why 用 `ContextVar` 而不给 `dispatch_node` 加形参：
- 并发池那组用例会把 `dispatch_node` / `run_layer_with_concurrency` 换成计数器
（`tests/canvas/test_group_executor_concurrency.py`），加形参立刻打红它们的签名；
- 快照只应被 `dispatch_node` 的服务端边解析读取——它本就是"一次执行的上下文"，
并非"每个节点各自的入参"；
- `ensure_future` 建任务时会复制当前 context ⇒ 两个组并发跑时，各自只看到自己那张快照。"""
        token = _EXECUTION_CANVAS.set(canvas)
        try:
            asyncio.ensure_future(
                self._run_layers_with_crash_handler(
                    plan, node_map, execution_id, session_id
                )
            )
        finally:
            _EXECUTION_CANVAS.reset(token)



# 服务端边解析（四桶同法）——`getIncomingSourceIds`
# 的实现与参考桶合并。

# ★ 放在文件尾是**刻意**的：`src/engines/vault_assets.py` 等处的位置按行号指着
# 本文件（例如 `Assets` Protocol），在中间插一段会把它们撞成硬漂移。
# 本段三件都只被 `CanvasGroupExecutor` 调用。

import contextvars

#: 入口拍下的画布快照（`execute`／`execute_node` → `_spawn_layers` 塞进来）。
#: 读点只有 `_reference_paths` → `_live_upstream_text_paths`；默认 `None`＝
#: 直接调 `dispatch_node` 的调用方看不到快照，维持旧行为（不解析服务端边）。
_EXECUTION_CANVAS: contextvars.ContextVar[Any] = contextvars.ContextVar(
    "canvas_group_execution_snapshot", default=None
)


def incoming_source_ids(edges: Any, node_id: Any) -> list[str]:
    """`getIncomingSourceIds` 的逐条实现。
读取的是渲染端的 `instance.getGraph.edges`——**全图边**，而非组内边
（`incomingByTarget` 就建立于全图边之上：组外的文本卡
连到组内的生成卡，同样算作服务端）。顺序＝ edges 顺序，**不去重**。"""
    if not isinstance(edges, list):
        return []
    sources: list[str] = []
    for edge in edges:
        if not isinstance(edge, dict):
            continue
        source = edge.get("source")
        if edge.get("target") == node_id and isinstance(source, str):
            sources.append(source)
    return sources


def _merge_reference_paths_live_first(live: list[str], persisted: list[str]) -> list[str]:
    """参考桶合并规则：服务端入边排在前，持久化 id 的解析排在后，并按路径去重。
每个 `resolveReference*` 内部两段共用一个 `seen2` 做跨段去重；
本仓库拆分为「live 解析（`_live_upstream_paths`）＋
持久化解析（`resolve_asset_paths`）」两步，合并点收敛到这一个函数，
图/视频/音频/文本四桶采用同一口径。"""
    merged: list[str] = []
    seen: set[str] = set()
    for path in [*live, *persisted]:
        if path in seen:
            continue
        seen.add(path)
        merged.append(path)
    return merged



# 组跑失败的用户面聚合句（P-275）

# ★ 放文件尾是**刻意**的：本文件被大量「路径＋行号」位置引用，中间插行会把
# 下游锚点撞成硬漂移（同上一条服务端解析段的注记）。本段只被 `run_layers` 调用。

# P-275：组跑失败的用户面聚合句。**中文、无内部节点 id、无英文壳**——节点 id
# 只进 `run_layers` 的结构日志（P-275-a：失败档内部编号不要显示）。
GROUP_FAILED_USER_MESSAGE_TEMPLATE: str = "失败 {failed_count} 个任务：{reasons}"
GROUP_FAILED_REASON_SEPARATOR: str = "；"
GROUP_FAILED_UNKNOWN_REASON_ZH: str = "未知原因"

# P-275 收尾：`run_layers` 自己抛（崩溃）时的用户面中文句。技术详情只进
# `_logger.error`（排障用），因为这句会经状态口直接上组卡（`GroupNode`）。
GROUP_EXECUTOR_CRASH_USER_MESSAGE_ZH: str = (
    "组执行异常退出——请重试；反复出现请反馈问题。"
)


def build_group_failure_user_message(failed_nodes: Sequence[dict[str, Any]]) -> str:
    """把失败节点折成用户面中文摘要：`失败 N 个任务：<原因>；<原因>`（P-275）。
不带节点 id 的原因：P-275-a（失败档的内部编号不应显示）——旧模板
`N node(s) failed: <id> (<原因>)` 会把英文壳与内部 id 端显示到界面；内部 id 仅由调用点
写入结构日志。
原由于什么要去重：同一个原因常挂在多个节点上（比如同一工作流缺同一个输入位），
逐条重复只会把一句人话撑成噪音；`N` 仍按**失败节点数**如实报告，不因去重而缩水。
不截短的原因：只列前 3 条再加 `(+N more)` 会把后面的原因吞掉——用户得不到
可行动线索；此处保留全部去重后的原因（不吞信息）。
把兜底常量换成中文的原因：`UNKNOWN_GENERATION_FAILURE` 属于**内部英文常量**
（引擎没给原因时 `normalize_failure` 的落点），并非给用户读的话。只做**精确
等值**替换——含该短语的诊断句原样保留，不做子串替换（避免整句被吞成中文）。
替换发生在去重此前：兜底常量与中文字面「未知原因」合并为同一条。"""
    reasons: list[str] = []
    for item in failed_nodes:
        reason = _js_string(item.get("error")) if isinstance(item, dict) else ""
        if reason == UNKNOWN_GENERATION_FAILURE:
            reason = GROUP_FAILED_UNKNOWN_REASON_ZH
        if reason != "" and reason not in reasons:
            reasons.append(reason)
    if not reasons:
        reasons.append(GROUP_FAILED_UNKNOWN_REASON_ZH)
    return GROUP_FAILED_USER_MESSAGE_TEMPLATE.format(
        failed_count=len(failed_nodes),
        reasons=GROUP_FAILED_REASON_SEPARATOR.join(reasons),
    )


class NodeAlreadyExecutingError(BadRequestError):
    """同节点重入闸（P-487）：状态码仍是 400（对 agent 面按原样是「这一发没接」）。
Why 单独建一个子类：重入闸对**不同调用面**需说两种话——
- 组执行/MCP 面：英文句子维持原样（`execute_group` 的相关路由与测试固定了这批文案）；
- 生成口（`/api/generate/*`）：用户面需中文＋稳定码（`generation.py` 的
`_node_executing_response` 按本类捕获）。
若只改文案，英文内部句就会漏显示到界面；若只改码，组执行面的对照又会失真。子类把
"同一个闸、两种出口"拆开，异常本身仍是 `isinstance(..., BadRequestError)`，
既有调用方一处都不必改。
携带 `node_id` / `execution_id` 的原因：生成口需把结构化字段放回响应体（前端按码决策、
排障按执行号对日志），而非从 message 里回切字符串。
原子性边界：本异常充当 `execute_node` 的**最终**闸——从 `in self.running` 的判断到
下面的占位之间**没有 await**，同一节点因此**绝不双跑**。生成口另有一道建卡前
的**前置**闸（只为顺序到达的请求做零写入拒绝）；两发若同时越过前置闸，第二发
可能已复用建卡（画布写过一次）此后才在此处被拒。语义由本闸兜底，前置闸仅是体验优化。
⚠️ 为什么定义在文件**末尾**、而非异常族旁边：本文件前部的若干行被外部注释按
行号引用（文档坐标校验闸的硬档）；若把这几十行插到异常族
附近，那些位置会当场指到空行。类在模块加载时就已定义，`execute_node` 到运行时
才调用——位置不影响行为。"""

    def __init__(self, node_id: str, execution_id: str | None) -> None:
        super().__init__(
            f"Node {node_id} is already executing "
            f"(executionId={execution_id}). Wait for the current run to finish "
            f"or cancel via chat stop."
        )
        self.name = "NodeAlreadyExecutingError"
        self.node_id = node_id
        self.execution_id = execution_id

