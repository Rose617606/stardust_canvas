"""占位符生命周期：建卡与翻错态。

对外两条路由：`POST api/canvas/placeholder`（201）与
`POST api/canvas/placeholder/fail`（204）；本模块提供路由背后的服务方法。

## 为什么单列而不是塞进 `generation_lifecycle`

那一条是"两条读/清理路由"的落地层；这两条各自拖着一条链（引用物化 / 重试载荷），
放一起会变成一个什么都装的抽屉。两者共用的是 `is_in_flight_generation_node` /
`remove_placeholder` / `claimed_placeholder_slot_ids` —— **共享 import，不在本模块重复实现**。

## 两处运行环境缺失

| 缺什么 | 影响面 | 本模块的处置 |
|---|---|---|
| **事件总线** | 画布更新广播与延迟资产变更 | 不实现，记录 |
| **请求上下文** | 只进日志的源标识 | 固定 `None`（打印 `unknown`），记录 |

模型名册已接上：名册（`canvas.model_registries`）落地之后，
`model_pool_for_retry_kind` 负责投影池；`build_implicit_concurrency_retry_options` /
`fail_placeholder` 收 `model_registries`（默认真表），路由显式传下去。
池是**投影过的**（两区域 filter + `strip_region` + flatten），不是裸表
——与 `group_execution.resolve_backend` 用的是另一种池，见 `model_pool_for_retry_kind`。

## 两处私有字段访问（适配垫片，不是有意为之）

与 `generation_lifecycle` 同一处置：

- `service._migrated_node_id_aliases`：别名解析要读它；
- `service._lock`：见 `generation_lifecycle._cache_lock` 上面那段。

正确的落点是在 `Canvas` 上加公开口子；约束：不改 `service.py`，
所以这里读私有字段，每一处都写明理由。

## 锁：与 `cleanup_placeholder` 同一套取锁策略

这两条整段需要读-改-写一次取锁；本仓库的 `get_canvas` / `replace_canvas` 各自取锁且
`AsyncMutex` 不可重入（`asyncio.Lock`），包不住。所以读与变换在锁外做、落盘交给
`replace_canvas` 自己取锁——与 `Canvas.delete_nodes`、
`generation_lifecycle.cleanup_placeholder` 同一处置。代价照旧：读到的画布可能已经被
别人改过，**冲突表现为一次拒绝，不是一次改坏**。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import uuid
from typing import Any, Final, Mapping, Sequence
from weakref import WeakKeyDictionary

from .asset_projection import media_type_to_node_type
from .generation_lifecycle import (
    PLACEHOLDER_NODE_TYPE,
    claimed_placeholder_slot_ids,
    is_in_flight_generation_node,
    remove_placeholder,
)
from .incremental_layout import find_free_position, resolve_derived_or_free_position
from .media_node import _now_iso
from .model_registries import MODEL_REGISTRIES
from .node_size import (
    compute_node_size,
    default_node_size_for_kind,
    placeholder_node_size,
)
from .text_units import slice_text, utf16_length
from .placeholder_batch import create_placeholder, resolve_placeholder_aspect_ratio
from .protocol import parse_node_id, resolve_asset_id_from_node
from .value_semantics import is_truthy, trim_text
from .service import Canvas
from .split_sub_images import BACKEND_VIBE_STORYBOARD

logger = logging.getLogger(__name__)

# ── 常量：按值语义取值，值不改写 ─────────────────────────────────────

# 建卡时的默认状态。
# ⚠️ `??` 只挡 `null` / `undefined`——`status: ""` 是**照收**的空串。
DEFAULT_PLACEHOLDER_STATUS: Final = "generating"

# 翻错态那一支用到的三个状态（三元链的三支）。
STATUS_ERROR: Final = "error"
STATUS_RECOVERABLE_ERROR: Final = "recoverable_error"
STATUS_UNKNOWN: Final = "status_unknown"

# 三种可重试的媒体种类。
RETRY_MEDIA_KINDS: Final = ("image", "video", "audio")

# `NON_FAILURE_ERROR_TOKENS`。这五个词**不是错误**——
# 它们是上游把 `"success"` / `"0"` 之类的成功标记塞进了 error 字段。
NON_FAILURE_ERROR_TOKENS: Final = frozenset(
    {"success", "succeeded", "ok", "none", "null", "0"}
)

# `generation_failed_fallback_message()`的两句话。
# Why 两条都留着：判据是 `user_language().startsWith("zh")`——
# 按语言前缀选文案，不是按调用点各写一份。
FALLBACK_MESSAGE_ZH: Final = "生成失败，请重试"
FALLBACK_MESSAGE_EN: Final = "Generation didn't finish. Please try again."

# `GENERATE_ERROR_CODE_CONCURRENCY_LIMIT`。
GENERATE_ERROR_CODE_CONCURRENCY_LIMIT: Final = "concurrency_limit"

# `RETIRED_GENERATION_ATTEMPT_PREFIX`。
RETIRED_GENERATION_ATTEMPT_PREFIX: Final = "legacy:"

# `compose_prompt_with_reference_text` 的五个字面量，**原样**。
# 它们是提示词的分隔符，改一个字符就是改了送进模型的文本。
REFERENCE_PROMPT_PREAMBLE: Final = (
    "Text within <reference_text> serves as background material only. "
    "Treat <user_prompt> as the main instruction."
)
REFERENCE_TEXT_OPEN: Final = "<reference_text>\n"
REFERENCE_TEXT_CLOSE: Final = "\n</reference_text>"
USER_PROMPT_OPEN: Final = "\n\n<user_prompt>\n"
USER_PROMPT_CLOSE: Final = "\n</user_prompt>"

# `resolve_migrated_node_alias` 的走环判据：靠 `visited` 集合兜环，
# 不另设上限——见 `resolve_migrated_node_alias`。
_UNAVAILABLE = object()
"""哨兵：区分"这个键没给"与"值就是 `None`"。

⚠️ 用在需要模拟 **`??`**（只挡 `null` / `undefined`）的地方：Python 的
`dict.get(k, 默认)` 对"键在、值是 `None`"照样把 `None` 交出去，而 `or` 会把
空串也吞掉。两种写法都不对，所以显式判。
"""


class _JsUndefined:
    """JS 的 `undefined`——本模块用它表达**"这个键要被抹掉"**。

    为什么需要一个类型而不是 `None`：合并 data 时，值为 `undefined` 的键**不落盘**，
    净效果是把该键从盘上抹掉。承载这条语义的典型场景：终局失败若没有计费证据，
    上一轮的失败横幅要被清掉，而不是留一条 `null`。

    `None` 做不到这件事：`json.dumps({"a": None})` 写出来的是 `"a": null`——
    **键还在**。与 `node_views` 那句"逐个判空再放"、`cold_load` 那句
    "空 meta 是**删键**（undefined 不进 JSON）"是同一条口径。
    """

    __slots__ = ()

    def __repr__(self) -> str:  # pragma: no cover - 只为排障可读
        return "UNDEFINED"

    def __bool__(self) -> bool:
        # JS 里 `undefined` 是假值。显式声明，免得有人拿它去 `if`。
        return False


UNDEFINED: Final = _JsUndefined()


# ── 纯函数：JS 值语义的几个小件 ──────────────────────────────────────


def _opt(source: Any, key: str) -> Any:
    """`source?.[key]`：源不是映射、或键不在，都回 `None`（= JS 的 `undefined`）。

    Why 单独一个函数：`?.` 在本模块出现二十几次，每一处手写会漂成两三种写法。
    """
    if isinstance(source, Mapping):
        return source.get(key)
    return None


def _member(source: Any, key: str) -> Any:
    """`source?.[key]`，但**保住"缺键"与"值是 `null`"的区别**。

    缺键 → `_UNAVAILABLE`（= JS 的 `undefined`）；键在、值是 `None` → `None`
    （= JS 的 `null`）。JS 把两者都读成 `undefined` 的
    地方（`?.` / `??` / 真值判）用 `_opt` 就够，但**宽松/严格相等**那几处会分岔
    ——`undefined === undefined` 为真、`null === undefined` 为假。
    `can_apply_generation_attempt` 与 `build_generation_refund_patch` 正是那两处。
    画布是由 JSON 读入的，所以 `None` 只可能来自盘上真写过的 `null`。
    """
    if isinstance(source, Mapping) and key in source:
        return source[key]
    return _UNAVAILABLE


def _strict_equal(left: Any, right: Any) -> bool:
    """JS 的 `===`。三处 Python 会给出**不同答案**的地方都挡住。

    | 表达式 | JS | Python 直写 |
    |---|---|---|
    | `undefined === undefined` | 真 | —（用 `_UNAVAILABLE is _UNAVAILABLE` 表达） |
    | `undefined === null` | **假** | `None == None` ⇒ **真** |
    | `true === 1` | **假** | `True == 1` ⇒ **真**（`bool` ⊂ `int`） |
    | `[] === []` | **假**（两个不同的对象） | `[] == []` ⇒ **真**（按值比） |

    本模块只有 `can_apply_generation_attempt` 用得上它，但那一条正是
    "节点没记过 attempt id"与"这次调用也没带"的判据——判反了会让一次过期的
    失败回调**改掉一个已经换过手的新节点**。
    """
    if left is _UNAVAILABLE or right is _UNAVAILABLE:
        return left is right
    if left is None or right is None:
        return left is right
    if isinstance(left, bool) != isinstance(right, bool):
        return False
    if isinstance(left, (Mapping, list, tuple)) or isinstance(right, (Mapping, list, tuple)):
        return left is right
    return left == right


def _dedupe_set(values: Sequence[Any]) -> list[Any]:
    """`[...new Set(values)]`——**SameValueZero** 去重，保序。

    ⚠️ `new Set([false]).has(0)` 为**假**
    （`false` 与 `0` 是两项），而 Python 的 `set` 把它们撞成一项
    （`0 in {False}` 为**真**）。本模块的 `new Set(...)` 用法喂的多数是字符串
    （字符串两种语义一致），但这几处**全部收画布上的值**——一份手改过的画布能塞进
    任何东西。所以带上类型名当去重键，一次性把这一族堵死。
    `NaN` 在 SameValueZero 下等于自己（`new Set([NaN]).has(NaN)` 为真），
    而 Python 的 `set` 会把多个 `NaN` 收成多个——上面那条也一并处理。
    """
    seen: set[Any] = set()
    out: list[Any] = []
    for value in values:
        key = _same_value_zero_key(value)
        if key in seen:
            continue
        seen.add(key)
        out.append(value)
    return out


def _same_value_zero_key(value: Any) -> Any:
    """SameValueZero 的去重键（见 `_dedupe_set`）。

    不可哈希的值（`list` / `dict`，在 JS 里是合法的 `Set` 成员）用 `id()` 兜底
    ——JS 的 Set 按**值**的同一性去重，两个内容相同的数组是**两项**，所以 `id()`
    正是 JS 的语义（JS 里 `new Set([[],[]])` 也是两项）。
    """
    if isinstance(value, float) and value != value:
        return ("number", "NaN")
    if isinstance(value, bool):
        # `bool` 必须排在 `int` 前面：JS 的 `true` 与 `1` 是两项，Python 里撞成一项。
        return ("boolean", value)
    try:
        hash(value)
    except TypeError:
        return ("object", id(value))
    return (type(value).__name__, value)


def read_string(value: Any) -> str | None:
    """`read_string(value)`：非空字符串，其余 `None`。

    ⚠️ 判的是 `value.length > 0`。JS 数**码元**、Python 数**码点**——
    但这一格问的是"空不空"，两种口径在"空 ⟺ 长度 0"上一致。
    """
    return value if isinstance(value, str) and value != "" else None


def read_backend_id(value: Any) -> str | None:
    """`read_backend_id(value)`——**就是 `read_string`**。

    Why 不合并成一个函数：两个名字各自承载一个语义位置，`read_backend_id` 是
    "后端 id"这个语义的位置。合并之后，将来后端 id 的规则变了两边一起变——
    那恰好是错的方向。
    """
    return read_string(value)


def read_string_array(value: Any) -> list[str]:
    """`read_string_array(value)`：只留字符串项，非数组回空表。"""
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def read_string_record(value: Any) -> dict[str, str] | None:
    """`read_string_record(value)`：只留字符串值的对象。

    ⚠️ 第一句按**JS 真值**判。`[]` 与 `{}` 在 JS 里是真值，
    所以它们**过得了**这一关，落到后面变成空对象 / 被 `Array.isArray` 挡掉。
    照 Python 写成 `if not value` 会把这两种一起当"没给"（结果同为 `None`，
    但判据的名字说错了事）。
    """
    if not is_truthy(value):
        return None
    if not isinstance(value, Mapping) or isinstance(value, (list, tuple)):
        return None
    return {key: item for key, item in value.items() if isinstance(item, str)}


def read_draft(value: Any) -> Mapping[str, Any] | None:
    """`read_draft(value)`：非数组的对象，其余 `None`。

    同 `read_string_record`：空值按 JS 真值判。
    """
    if not is_truthy(value):
        return None
    if isinstance(value, Mapping) and not isinstance(value, (list, tuple)):
        return value
    return None


def get_draft_map(data: Any) -> Mapping[str, Any]:
    """`get_draft_map(data)`：`read_draft(data.popoverDraft) ?? {}`。"""
    draft = read_draft(_opt(data, "popoverDraft"))
    return draft if draft is not None else {}


def is_informative_failure_message(message: Any) -> bool:
    """`is_informative_failure_message(message)`。


    ⚠️ `.trim()` **必须**走 `trim_text`：Python 的
    `str.strip()` 多去 `U+001C-001F` / `U+0085`、少去 `U+FEFF`，**双向不同**。
    `"\\ufeff0"` 在 JS 里 trim 成 `"0"`（命中 token → **不**算信息量），
    照 `strip()` 走则 trim 不掉、成了"有信息量"的真错误消息。
    `.toLowerCase()` 直接用 `str.lower()`：两者都是 Unicode 默认大小写映射，
    **未核**到引擎版本级。
    """
    if not isinstance(message, str):
        # 这一格在 JS 里是 `message.trim is not a function` 的 TypeError。调用点
        # （`sanitize_canvas_failure_message`）的入参由 DTO 保证是字符串，不可达；
        # 从宽成"有信息量"，免得一个坏值把整条路由打成 500。
        return True
    return trim_text(message).lower() not in NON_FAILURE_ERROR_TOKENS


# 语言判据读的那一个环境变量名（`STARDUST_USER_LANG`）。
USER_LANG_ENV_VAR: Final = "STARDUST_USER_LANG"


def _user_language_from_env() -> str:
    """`STARDUST_USER_LANG` 环境变量的**取值那一步**：未设回 `""`，设了就用原值。

    ⚠️ 空值合并只挡 null/undefined：环境变量设成**空串**时回空串，不是回
    别的默认值。`os.environ.get` 对"没设"回 `None`、对"设成空串"回 `""`——
    两种都按空值合并落地。
    """
    value = os.environ.get(USER_LANG_ENV_VAR)
    return "" if value is None else value


# ★ **加载时快照**——语言值在**模块级**取一次，进程生命周期内保持。保持的是
# **时机**，不是"哪种更合理"：本服务的进程模型同形——一个长驻进程、env 由启动方给、
# 模块在启动时 import 一次（`create_app` 把 router 全 import 进来）。
#
# ⚠️ **故意没有 `Final`**：这一格是**可写**的（`语言快照写入面`），
# 写它的入口是 `POST api/i18n/lang`。本仓库的写面落在
# `canvas/misc_ops.py`（M10-c 那一对）——**两份存储还不是同一格**，
# 见 `user_language()` 的 docstring。
USER_LANGUAGE_AT_LOAD: str = _user_language_from_env()


def user_language() -> str:
    """`user_language`：读模块级语言快照。

    ★ 回的是**加载时的快照**（`USER_LANGUAGE_AT_LOAD`），**不读 `os.environ`**：
    模块求值一次之后，运行期再改 env 本函数看不见；改语言的入口是
    `POST api/i18n/lang` → 语言快照写入面。

    ⚠️ 读模块级快照、不读运行期 env——改语言的入口见上。

    ⚠️ **写面还没接到这一格上**：`canvas/misc_ops.py` 另落了一对
    （`get_user_language` / `set_user_language`，同为加载时快照），**两份存储**——
    经那条路由改的语言，本函数的三个活调用点（`generation_sweep.py` 的
    `heal_deterministic_rejection_cards_on_load`、`group_execution.py` 的
    `generation_failed_user_message` 与 `non_terminal_user_message`）**还看不见**。
    那是 M10-c 记录过的 ◐ 空转，接它要动 `misc_ops.py`（不在本模块可改范围内），
    **别在这里先挑一种接法**。
    """
    return USER_LANGUAGE_AT_LOAD


def generation_failed_fallback_message(language: str | None = None) -> str:
    """`generation_failed_fallback_message()`。

    `user_language().startsWith("zh")` → 中文，否则英文。判的是**前缀**不是等值：
    `"zh-Hans"` / `"zh_CN"` 都算中文。
    """
    resolved = user_language() if language is None else language
    return FALLBACK_MESSAGE_ZH if resolved.startswith("zh") else FALLBACK_MESSAGE_EN


def sanitize_canvas_failure_message(
    raw_error_message: Any, language: str | None = None
) -> str:
    """`sanitize_canvas_failure_message`。

    "上游给的这句话有没有信息量"决定用不用它：`"success"` / `"0"` 这类成功标记
    落到兜底那句，**不是**原样展示给用户。
    """
    if is_informative_failure_message(raw_error_message):
        return raw_error_message
    return generation_failed_fallback_message(language)


def is_legacy_generation_attempt_id(attempt_id: Any) -> bool:
    """判断 attempt id 是否带历史退役前缀。

    ⚠️ 严格实现里非字符串会当场抛类型错误；调用点（`can_apply_generation_attempt`）
    的先决条件保证它是字符串，这里从宽回假并注明，与 `text_units.starts_with`
    的从宽处置同一判据。
    """
    if not isinstance(attempt_id, str):
        return False
    return attempt_id.startswith(RETIRED_GENERATION_ATTEMPT_PREFIX)


def _attempt_identity_matches(
    target_attempt_id: Any, generation_attempt_id: Any
) -> bool:
    return _strict_equal(target_attempt_id, generation_attempt_id)


def _attempt_scope_allows(
    target_node: Any, target_attempt_id: Any, generation_attempt_id: Any
) -> bool:
    """未记录 attempt 时：占位节点或 legacy attempt 才允许应用。"""
    if target_attempt_id is not _UNAVAILABLE:
        return False
    return _opt(target_node, "type") == PLACEHOLDER_NODE_TYPE or is_legacy_generation_attempt_id(
        generation_attempt_id
    )


def _cloud_task_allows(
    target_cloud_task_id: Any, generation_cloud_task_id: Any
) -> bool:
    """任一侧不是字符串时视为匹配；两侧都是字符串则要求相等。"""
    return (
        not isinstance(target_cloud_task_id, str)
        or not isinstance(generation_cloud_task_id, str)
        or target_cloud_task_id == generation_cloud_task_id
    )


def can_apply_generation_attempt(
    target_node: Any,
    generation_attempt_id: Any,
    generation_cloud_task_id: Any,
) -> bool:
    """这次生成尝试能否应用到目标节点。

    先看 attempt id 严格相等（两边都缺席也算相等）；否则只在“目标未记录 attempt、
    是占位节点或 legacy attempt、cloud task 兼容、节点在途”时允许。
    """
    if target_node is None:
        return False
    target_data = _opt(target_node, "data")
    target_attempt_id = _member(target_data, "generationAttemptId")
    if _attempt_identity_matches(target_attempt_id, generation_attempt_id):
        return True
    target_cloud_task_id = _member(target_data, "cloudTaskId")
    return (
        _attempt_scope_allows(target_node, target_attempt_id, generation_attempt_id)
        and _cloud_task_allows(target_cloud_task_id, generation_cloud_task_id)
        and is_in_flight_generation_node(target_node)
    )


def _attempt_is_stale(
    target_node: Any,
    failure_cloud_task_id: Any,
    failure_generation_attempt_id: Any,
) -> bool:
    return isinstance(
        failure_generation_attempt_id, str
    ) and not can_apply_generation_attempt(
        target_node, failure_generation_attempt_id, failure_cloud_task_id
    )


def _cloud_task_is_stale(target_node: Any, failure_cloud_task_id: Any) -> bool:
    target_cloud_task_id = _opt(_opt(target_node, "data"), "cloudTaskId")
    return (
        isinstance(target_cloud_task_id, str)
        and isinstance(failure_cloud_task_id, str)
        and target_cloud_task_id != failure_cloud_task_id
    )


def get_placeholder_failure_skip_reason(
    target_node: Any,
    failure_cloud_task_id: Any,
    failure_generation_attempt_id: Any,
) -> str | None:
    """判断失败回写是否该跳过；返回 `stale_attempt` / `already_upgraded` /
    `stale_task`，不该跳过回 None。节点不存在不算跳过。
    """
    if target_node is None:
        return None
    if _attempt_is_stale(
        target_node, failure_cloud_task_id, failure_generation_attempt_id
    ):
        return "stale_attempt"
    if _opt(target_node, "type") == PLACEHOLDER_NODE_TYPE:
        return None
    if not is_in_flight_generation_node(target_node):
        return "already_upgraded"
    if isinstance(failure_generation_attempt_id, str) and can_apply_generation_attempt(
        target_node, failure_generation_attempt_id, failure_cloud_task_id
    ):
        return None
    if _cloud_task_is_stale(target_node, failure_cloud_task_id):
        return "stale_task"
    return None


def build_generation_refund_patch(billing: Any) -> dict[str, Any]:
    """`build_generation_refund_patch(billing)`。


    ⚠️ **三个键里有值恒为 `undefined` 的两格，那不是省略号**：`refundRecheckedAt`
    永远是 `undefined`，`refundedCredits` 除非状态恰好是 `"refunded"` 否则也是。
    它们被**写进** `data` 之后由 `JSON.stringify` 丢掉，净效果是**抹掉这三个键**
    （`_JsUndefined` 的语义见该类型）。所以这里回 `UNDEFINED` 而不是 `None`。
    """
    refund_status = _member(billing, "refundStatus")
    refunded_credits = _member(billing, "refundedCredits")
    return {
        "refundStatus": UNDEFINED if refund_status is _UNAVAILABLE else refund_status,
        "refundedCredits": (
            refunded_credits
            if refund_status == "refunded" and refunded_credits is not _UNAVAILABLE
            else UNDEFINED
        ),
        "refundRecheckedAt": UNDEFINED,
    }


def find_canvas_nodes_by_asset_id(canvas: Mapping[str, Any], asset_id: Any) -> list[Any]:
    """`find_canvas_nodes_by_asset_id`。


    ⚠️ 第三支是**兜底副本**：节点没有自己的 assetId、`data.assetId` 也不是个非空串
    时，才拿**节点 id 里编出来的** assetId 去比。前两支命中时第三支不看——
    `node.assetId == null` 是**宽松相等**（`null` 与 `undefined` 都算）。

    ⚠️ `!assetId` 是 JS 真值：`""` / `0` / `null` 一律回空表。
    """
    if not is_truthy(asset_id):
        return []
    matches: list[Any] = []
    for node in _node_list(canvas):
        if not isinstance(node, Mapping):
            continue
        data = node.get("data")
        data_asset_id = _opt(data, "assetId")
        if node.get("assetId") == asset_id or data_asset_id == asset_id:
            matches.append(node)
            continue
        node_asset_id = node.get("assetId")
        if node_asset_id is not None:
            continue
        if isinstance(data_asset_id, str) and data_asset_id != "":
            continue
        if parse_node_id(node.get("id")).get("assetId") == asset_id:
            matches.append(node)
    return matches


def resolve_canvas_node_id(
    canvas: Mapping[str, Any], identity: Any, *, require_unique_asset_match: bool = True
) -> str | None:
    """`resolve_canvas_node_id`。


    **第三句是"歧义就放弃"**：同一份资产在画布上出现两次时，回 `undefined`
    而不是"挑第一个"——挑错的后果是把占位卡挂到别人的链上。
    """
    if not is_truthy(identity):
        return None
    for node in _node_list(canvas):
        if isinstance(node, Mapping) and node.get("id") == identity:
            node_id = node.get("id")
            return node_id if isinstance(node_id, str) else None
    matches = find_canvas_nodes_by_asset_id(canvas, identity)
    if require_unique_asset_match and len(matches) != 1:
        return None
    if not matches:
        return None
    matched_id = matches[0].get("id")
    return matched_id if isinstance(matched_id, str) else None


def resolve_migrated_node_alias(
    service: Canvas, canvas: Mapping[str, Any], requested_id: Any
) -> str | None:
    """`resolve_migrated_node_alias`：顺着迁移别名走到底。


    两处保持：

    - **`!next` 是 JS 真值**：别名表里记着空串等于没记；
    - **走环回 `undefined`**：`visited` 是防"别名指回自己"的死循环，不是优化。

    ⚠️ 读的是 `service._migrated_node_id_aliases` 这个**私有**字段。**正确的落点是
    `Canvas` 上一个只读属性**，见模块头。
    """
    aliases = service._migrated_node_id_aliases  # noqa: SLF001 — 落地期垫片，理由见模块头
    visited: set[Any] = set()
    candidate = requested_id
    while True:
        try:
            if candidate in visited:
                return None
            visited.add(candidate)
        except TypeError:
            # 不可哈希的候选在 JS 里也能进 Set；走不动链，等价于"没这个别名"。
            return None
        next_id = aliases.get(candidate) if isinstance(candidate, str) else None
        if not is_truthy(next_id):
            return None
        if any(
            isinstance(node, Mapping) and node.get("id") == next_id
            for node in _node_list(canvas)
        ):
            return next_id if isinstance(next_id, str) else None
        candidate = next_id


def resolve_canonical_generation_source(
    service: Canvas,
    canvas: Mapping[str, Any],
    requested_id: Any,
    reference_asset_ids: Sequence[Any] | None = None,
) -> dict[str, Any]:
    """`resolve_canonical_generation_source`。

    四支，**每一支都要求"证得出关系"**：

    1. 就是当前节点 id；
    2. 本进程的迁移别名（排队中的老调用拿着迁移前的 id）；
    3. **唯一的**资产对应节点（按 assetId 对上；有歧义就不认）；
    4. 都认不出来 → 只回 `candidateNodeIds` 当诊断，**不回 `nodeId`**。

    ⚠️ **第 4 支不是"猜一个"**：调用方（`add_placeholder`）拿到没有 `nodeId`
    就走 400。`candidateNodeIds` 只进错误体。

    返回的键序照 JS 字面量：`nodeId`（可能缺席）→ `candidateNodeIds`。
    """
    for node in _node_list(canvas):
        if isinstance(node, Mapping) and node.get("id") == requested_id:
            node_id = node.get("id")
            if isinstance(node_id, str):
                return {"nodeId": node_id, "candidateNodeIds": [node_id]}
    alias = resolve_migrated_node_alias(service, canvas, requested_id)
    if alias:
        return {"nodeId": alias, "candidateNodeIds": [alias]}
    mirrored = resolve_canvas_node_id(canvas, requested_id, require_unique_asset_match=True)
    if mirrored:
        return {"nodeId": mirrored, "candidateNodeIds": [mirrored]}
    candidates = [
        node.get("id")
        for asset_id in _dedupe_set(
            [value for value in (reference_asset_ids or []) if is_truthy(value)]
        )
        for node in find_canvas_nodes_by_asset_id(canvas, asset_id)
    ]
    return {"candidateNodeIds": _dedupe_set(candidates)}


def connects_generation_references(backend: Any) -> bool:
    """未指定后端时按连接引用处理。


    **缺席也算"连"**：缺省值不等于 `vibe_storyboard`，恒为真；本路由
    （`backend` 恒未指定）走的是"连引用"那一支。
    """
    return backend != BACKEND_VIBE_STORYBOARD


def connected_generation_references(
    backend: Any, references: Sequence[Any]
) -> list[Any]:
    """`connected_generation_references(backend, references)`。"""
    return list(references) if connects_generation_references(backend) else []


def find_stale_error_placeholders(
    canvas: Mapping[str, Any], source_node_id: Any, prompt: Any
) -> list[str]:
    """`find_stale_error_placeholders(canvas, sourceNodeId, prompt)`。

    找**同一源、同一提示词**上那张已经失败的红卡——agent 重试时要把旧红卡扫掉，
    否则它永远留在画布上。


    四处保持：

    1. **先由边筛候选**，不是遍历全部节点——只扫"从这个源出发的边指向的那些节点"；
    2. **只扫 `status === "error"`**：`recoverable_error` / `status_unknown` /
       `queue_paused` **都不算**（那是另一套状态集，见 `constants.ERROR_STATUSES`）；
    3. **prompt 必须**精确相等（不是包含、不是忽略大小写）；
    4. 返回的是**节点 id 列表**，次序是**画布上的节点序**（不是边序）。
    """
    candidate_ids: list[Any] = []
    for edge in _edge_list(canvas):
        if not isinstance(edge, Mapping):
            continue
        if edge.get("source") != source_node_id:
            continue
        candidate_ids.append(edge.get("target"))
    if not candidate_ids:
        return []
    candidate_keys = {_same_value_zero_key(value) for value in candidate_ids}
    stale: list[str] = []
    for node in _node_list(canvas):
        if not isinstance(node, Mapping):
            continue
        node_id = node.get("id")
        if _same_value_zero_key(node_id) not in candidate_keys:
            continue
        if node.get("type") != PLACEHOLDER_NODE_TYPE:
            continue
        data = node.get("data")
        if _opt(data, "status") != STATUS_ERROR:
            continue
        if _opt(data, "prompt") != prompt:
            continue
        if isinstance(node_id, str):
            stale.append(node_id)
    return stale


def _placeholder_node_index(nodes: Sequence[Any], placeholder_id: Any) -> int:
    return next(
        (
            position
            for position, node in enumerate(nodes)
            if isinstance(node, Mapping) and node.get("id") == placeholder_id
        ),
        -1,
    )


def _merge_placeholder_patch(existing_data: Any, patch: Mapping[str, Any]) -> dict[str, Any]:
    """浅合并 data；值为 UNDEFINED 的键按 JSON 序列化语义抹掉。"""
    merged = dict(existing_data) if isinstance(existing_data, Mapping) else {}
    for key in [key for key, value in patch.items() if value is UNDEFINED]:
        merged.pop(key, None)
    merged.update(
        {key: value for key, value in patch.items() if value is not UNDEFINED}
    )
    return merged


def update_placeholder_data(
    canvas: Mapping[str, Any], placeholder_id: Any, data: Mapping[str, Any]
) -> dict[str, Any]:
    """浅合并占位节点 data，返回新画布与更新节点清单。

    未命中：原样回同一份画布与空清单。命中：只替换目标节点，其余节点对象原样复用；
    没提到的键保留，UNDEFINED 值删键。
    """
    nodes = _node_list(canvas)
    position = _placeholder_node_index(nodes, placeholder_id)
    if position < 0:
        return {"canvas": canvas, "updatedNodes": []}
    replacement = {
        **nodes[position],
        "data": _merge_placeholder_patch(nodes[position].get("data"), data),
    }
    rewritten_nodes = [
        replacement if offset == position else node
        for offset, node in enumerate(nodes)
    ]
    return {
        "canvas": {**canvas, "nodes": rewritten_nodes},
        "updatedNodes": [replacement],
    }


def first_incoming_source_node_id(
    canvas: Mapping[str, Any], placeholder_id: Any
) -> Any:
    """`first_incoming_source_node_id(canvas, placeholderId)`。


    ⚠️ 第二个条件 `edge.source !== placeholderId` 看着多余（自环在
    `派生边的添加处` 里就被挡了），但它是一条必须保留的判据——一份手改过的画布
    真能有自环，而自环的 source 正好是那个占位符自己，拿它当源等于把节点链到自己。
    """
    for edge in _edge_list(canvas):
        if not isinstance(edge, Mapping):
            continue
        if edge.get("target") == placeholder_id and edge.get("source") != placeholder_id:
            return edge.get("source")
    return None


def looks_like_model_concurrency_limit(message: Any) -> bool:
    """`looks_like_model_concurrency_limit(message)`。


    ⚠️ **中英两套判据的字符集不同**：前两句走**小写化之后**的串，后四句走**原串**。
    保持别统一——`"Model_Rate_Limit"` 命中第一句，而 `"模型并发上限"` 只有原串有。

    ⚠️ 六条短语是并列判据，不是一个长链。
    """
    if not isinstance(message, str):
        return False
    normalized = message.lower()
    if "model_rate_limit" in normalized or "model rate limit" in normalized:
        return True
    if "模型" in message and "并发" in message:
        if "上限" in message or "限制" in message:
            return True
    if "模型任务" in message and "重试" in message:
        return True
    return "前一个任务完成" in message and "重新提交任务" in message


def is_retry_media_kind(value: Any) -> bool:
    """`is_retry_media_kind(value)`。"""
    return isinstance(value, str) and value in RETRY_MEDIA_KINDS


def _strip_previous_reference_block(text: str) -> str:
    """把先前拼好的参考块从 `prompt` 里循环剥到不动点。

    Why 循环：存量卡的 `data.prompt` 可能已被写回拼装结果、且套了不止一层（旧
    逻辑「prompt 为空只回参考段」还会把参考正文写回后再套）——只剥一次会把内层
    旧块当正文留下来，下次再拼继续套娃。

    Why 按形状判、不比对前导句整句：前导句有过新旧两版，两版都满足「首行单行
    且同时含 `<reference_text>` 与 `<user_prompt>`」；形状判据对未来改写不敏感。

    命中两种旧输出：带 `<user_prompt>` 段的（取段内正文，允许空串，随后按空
    prompt 语义归一）；旧式只回参考段、没有 `<user_prompt>` 段的（把参考正文
    当原 prompt，否则下次拼会把它当参考正文再套一层）。
    """
    current = text
    marker = "\n\n" + REFERENCE_TEXT_OPEN
    separator = REFERENCE_TEXT_CLOSE + USER_PROMPT_OPEN
    while True:
        index = current.find(marker)
        if index <= 0:
            return current
        head = current[:index]
        if "\n" in head:
            return current
        if "<reference_text>" not in head or "<user_prompt>" not in head:
            return current
        rest = current[index + len(marker):]
        if rest.endswith(USER_PROMPT_CLOSE):
            separator_index = rest.find(separator)
            if separator_index < 0:
                return current
            current = rest[
                separator_index + len(separator): len(rest) - len(USER_PROMPT_CLOSE)
            ]
            continue
        if rest.endswith(REFERENCE_TEXT_CLOSE):
            current = rest[: len(rest) - len(REFERENCE_TEXT_CLOSE)]
            continue
        return current


def compose_prompt_with_reference_text(reference_text: Any, prompt: Any) -> Any:
    """`compose_prompt_with_reference_text(referenceText, prompt)`。

    三处保持：

    - **参考文本 trim 后为空就原样回 `prompt`**（连 `prompt` 都不 trim；剥壳对
      plain prompt 无形状 → 原样）；
    - `referenceSection` 是 `PREAMBLE` + **两个换行** + `<reference_text>` 段；
    - 参考非空时**恒拼** `<user_prompt>` 段：`prompt` trim 后为空 → 参考正文
      同时当 `<user_prompt>`（主指令位不能缺）；非空 → 用 trim 后的 `prompt`。

    幂等：拼装前先用 `_strip_previous_reference_block` 把先前拼出的参考块循环
    剥到不动点——前端单卡生成（`web/src/generation/promptComposition.ts` 的
    `composePromptWithReferenceText`）与组执行器两条链都可能拼，被写回的
    `data.prompt` 再进本函数也不套娃。

    ⚠️ 两处 `.trim()` 都走 `trim_text`。
    ⚠️ 非字符串在 JS 里是 TypeError（`.trim` 不存在）；这里原样把 `prompt` 交回去，
    与"参考文本为空"同一格——调用点保证是字符串。
    """
    if not isinstance(reference_text, str) or not isinstance(prompt, str):
        return prompt
    stripped_prompt = _strip_previous_reference_block(prompt)
    trimmed_reference = trim_text(reference_text)
    if not trimmed_reference:
        return stripped_prompt
    reference_section = (
        f"{REFERENCE_PROMPT_PREAMBLE}\n\n"
        f"{REFERENCE_TEXT_OPEN}{trimmed_reference}{REFERENCE_TEXT_CLOSE}"
    )
    trimmed_prompt = trim_text(stripped_prompt)
    effective_prompt = trimmed_prompt if trimmed_prompt else trimmed_reference
    return (
        f"{reference_section}{USER_PROMPT_OPEN}"
        f"{effective_prompt}{USER_PROMPT_CLOSE}"
    )


def resolve_retry_model(
    data: Any, kind: str, model_pool: Sequence[Mapping[str, Any]] = ()
) -> dict[str, Any] | None:
    """`resolve_retry_model(data, kind)`——**名册缺席**。


    ## `model_pool_for_retry_kind(kind)` 那两处，由调用方先把池算好喂进来

    本函数收的是**已经按 kind 选好的池**（`model_pool`），
    kind→池 的那一步在 `model_pool_for_retry_kind`（保持同一行为，见它的 docstring）。

    ⚠️ **池的"形状"是承重的，不是随便一份表**：喂进来的是
    **两区域 filter + `strip_region` + flatten** 之后的池，**不是裸表**——
    `strip_region` 把 `publicToken` 删掉了，所以
    `data.model === 某个 publicToken` 那半支**永远匹配不上**。
    这一层见 `model_pool_for_retry_kind`（那里写了它与 `resolve_backend` 的分岔）。

    键序照字面量：`modelId` → `backend`。
    """
    explicit = read_string(_opt(data, "model_id"))
    if explicit:
        match = _find_model(model_pool, explicit, explicit)
        return _resolved_model(explicit, _opt(data, "backend"), _opt(match, "backend"))
    raw_model = read_string(_opt(data, "model"))
    if not raw_model:
        return None
    # ⚠️ 四个键都要查（`id` / `model_name` / `name` / `publicToken`）——`keys` 是
    # **补集不是全集**，漏掉 `model_name` 会让"名册里按内部名记录的那种模型"永远
    # 匹配不上（真跑抓到过：`{model:"mn1"}` 回 `undefined`，按判据应回 `M1`）。
    match = _find_model(
        model_pool,
        raw_model,
        raw_model,
        raw_model,
        raw_model,
        keys=("model_name", "name", "publicToken"),
    )
    model_id = None
    if match is not None:
        model_id = match.get("id")
        if model_id is None:
            model_id = match.get("model_name")
    if not model_id:
        return None
    return _resolved_model(model_id, _opt(data, "backend"), _opt(match, "backend"))


# ── 名册池：`model_pool_for_retry_kind(kind)` 那一条链 ────────────────────
#
# ⚠️ **两套池形状不同，别互相套用**：
#
# | 入口 | 池 | 谁在用 |
# |---|---|---|
# | `resolve_backend(modelId, nodeType)` | **裸表** `IMAGE_MODELS` / `VIDEO_MODELS` / `AUDIO_MODELS` | `group_execution.resolve_backend`（`registries.get(kind)`——**它是对的**） |
# | `model_pool_for_retry_kind(kind)` | **两区域投影 + `strip_region` + flatten**（image 还多一次排序） | `fail_placeholder` 的隐式重试载荷（本函数族） |
#
# 两处**只差一个 `strip_region`**，所以"看起来一样"——而它删掉的四个键里
# **有 `publicToken`**，正是 `resolve_retry_model` 第三支要查的那一个。
# 用错方向的后果是**多出一支能匹配上**（那一支按本判据永远匹配不上），
# 而这正是本项目反复栽的那种"看着像"。

# `MODEL_LOOKUP_REGIONS`。
MODEL_LOOKUP_REGIONS: Final = ("domestic", "overseas")

# `strip_region` 解构掉的那四个键。
#
# ⚠️ 它的**名字**说的是 region，实际删的是四个；其中 `publicToken` 会改判据
# （见上面那张表），另外三个只是"不往池里带"。
REGION_ONLY_MODEL_KEYS: Final = ("region", "seriesId", "publicToken", "selectionAliases")

# `IMAGE_MODEL_DISPLAY_ORDER`与那句 `?? 100`。
IMAGE_MODEL_DISPLAY_ORDER: Final = {"g-image-2": 0}
MODEL_DISPLAY_ORDER_DEFAULT: Final = 100


def is_visible_in_region(entry: Mapping[str, Any], region: str) -> bool:
    """`is_visible_in_region(entry, region)`。

    没标区域的模型**两个区域都可见**；标了区域的只在该区域可见。
    """
    entry_region = entry.get("region")
    if not is_truthy(entry_region):
        return True
    return entry_region == region


def strip_region(entry: Mapping[str, Any]) -> dict[str, Any]:
    """`strip_region(entry)`：删掉四个键、其余原样。

    ⚠️ **删的四个里只有 `publicToken` 会改判据**（`resolve_retry_model` 第三支要查它），
    所以池里那一支**永远匹配不上**。保持，别"顺手留下它"。
    """
    return {key: value for key, value in entry.items() if key not in REGION_ONLY_MODEL_KEYS}


def model_pool_for_retry_kind(
    registries: Mapping[str, Sequence[Mapping[str, Any]]], kind: Any
) -> list[dict[str, Any]]:
    """`model_pool_for_retry_kind(kind)`——**按 kind 选表再投影**。


    四处保持：

    1. **三选一的 else 支是 audio**（不是"没表就空"）——任何非 image/video 的 kind
       都落进 audio 表。经 `resolve_retry_model` 那条路走不到（调用它的两支
       都先过了 `is_retry_media_kind`），但函数保持，别改成"认不出来就空表"；
    2. **两区域各投影一次再拼**（`flatMap`）——没标区域的模型**两个区域各出现一次**，
       于是池里**有重复项**。重复项对 `find` 无影响（先匹配上的还是同一条），但
       池的**次序**不是"先全排再拼"，所以别把两趟合成一趟；
    3. **只有 image 那支有 `sortImageModelsForDisplay`**，video / audio 不排；
       排序是**稳定的**（ES2019 起 `Array.prototype.sort` 稳定，Python 的 `sorted` 同），
       键是 `IMAGE_MODEL_DISPLAY_ORDER[id] ?? 100`；
    4. **不是裸表**：`strip_region` 那一步会删掉 `publicToken`（见上面那张表）。
    """
    if kind == "image":
        table = registries.get("image")
    elif kind == "video":
        table = registries.get("video")
    else:
        table = registries.get("audio")
    if not isinstance(table, Sequence) or isinstance(table, (str, bytes)):
        return []
    pool: list[dict[str, Any]] = []
    for region in MODEL_LOOKUP_REGIONS:
        visible = [
            strip_region(entry)
            for entry in table
            if isinstance(entry, Mapping) and is_visible_in_region(entry, region)
        ]
        if kind == "image":
            # 逐区域排、再拼——与逐区域展开再拼的同一次序。
            visible.sort(key=lambda entry: IMAGE_MODEL_DISPLAY_ORDER.get(entry.get("id"), MODEL_DISPLAY_ORDER_DEFAULT))
        pool.extend(visible)
    return pool


def _resolved_model(
    model_id: str, explicit_backend: Any, pool_backend: Any
) -> dict[str, Any]:
    """`{ modelId, backend: read_backend_id(data.backend) ?? match?.backend }`。

    ⚠️ **`backend` 取不到时这个键要缺席**，不是写成 `null`：`??` 链一路都是
    `undefined` 时，JS 对象上那个键的值就是 `undefined`，`JSON.stringify` 会**丢掉它**。
    真跑确认：`resolve_retry_model({model_id:"M9"})`（名册里没有 M9）回的是
    `{"modelId":"M9"}`——**一个键**，不是 `{"modelId":"M9","backend":null}`。
    而这个体是要进 `retryPayload`、进节点 `data`、进画布文件字节的。
    """
    resolved: dict[str, Any] = {"modelId": model_id}
    backend = read_backend_id(explicit_backend)
    if backend is None:
        # `??` 只挡 `null` / `undefined`——两个都是"没有"。
        backend = pool_backend
    if backend is not None:
        # ⚠️ **不判类型**：名册上那一格是自由 JSON，`??` 把它原样交出去。
        # 我们的 `_opt` 把"键缺席"与"值是 `null`"都收成 `None`，所以
        # "名册里恰好写着 `backend: null`"那一格我们会**丢掉键**，而按本条
        # 契约应保留一个 `null`。今天不可达（名册恒空，见 `resolve_retry_model`）。
        resolved["backend"] = backend
    return resolved


def _find_model(
    model_pool: Sequence[Mapping[str, Any]],
    primary: str,
    secondary: str,
    *rest: str,
    keys: Sequence[str] = ("model_name",),
) -> Mapping[str, Any] | None:
    """`model_pool.find(...)` 的两支判据。

    第一支（`model_id` 显式）查 `id` / `model_name`；第二支（`model`）查
    `id` / `model_name` / `name` / `publicToken`。两处的 `keys` 是**除 `id` 之外的
    那几个键**，所以调用点必须把它们**列全**——`keys` 不是"一个更宽的默认"。

    Why `id` 单列、不走 `keys`：它在两支里都在，而且是**最先比**的那一个
    （`find` 的短路次序会在"一个模型同时命中两个键"时选到不同的记录）。
    """
    candidates = [primary, secondary, *rest]
    for model in model_pool:
        if not isinstance(model, Mapping):
            continue
        if model.get("id") in candidates:
            return model
        for key in keys:
            if model.get(key) is not None and model.get(key) in candidates:
                return model
    return None


def _retry_draft_for_kind(draft_map: Any, kind: str) -> Any:
    if kind == "image":
        return read_draft(_opt(draft_map, "i2i"))
    if kind == "video":
        return read_draft(_opt(draft_map, "i2v"))
    return read_draft(_opt(draft_map, "t2a"))


def _retry_source_node_id(
    canvas: Mapping[str, Any], placeholder_id: Any, fallback: Any
) -> Any:
    return first_incoming_source_node_id(canvas, placeholder_id) or fallback


def _retry_prompt(draft: Any, data: Any) -> str:
    prompt = read_string(_opt(draft, "prompt"))
    if prompt is None:
        prompt = read_string(_opt(data, "prompt"))
    return "" if prompt is None else prompt


def _retry_params(draft: Any, data: Any) -> dict[str, str]:
    params = read_string_record(_opt(draft, "params"))
    if params is None:
        params = read_string_record(_opt(data, "params"))
    return {} if params is None else params


def _retry_text_paths(draft: Any, reference_paths: Mapping[str, Sequence[str]]) -> list[str]:
    draft_text_paths = _opt(draft, "textPaths")
    if isinstance(draft_text_paths, list):
        return read_string_array(draft_text_paths)
    return list(reference_paths.get("textPaths") or [])


def _retry_base_payload(
    source_node_id: Any,
    model_id: Any,
    prompt: str,
    params: Mapping[str, str],
    backend: Any,
) -> dict[str, Any]:
    base: dict[str, Any] = {
        "sourceNodeId": source_node_id,
        "prompt": prompt,
        "modelId": model_id,
        "params": params,
    }
    if backend:
        base["backend"] = backend
    return base


def _image_retry_payload(
    base: Mapping[str, Any],
    draft: Any,
    reference_paths: Mapping[str, Sequence[str]],
    text_paths: Sequence[str],
) -> dict[str, Any]:
    draft_image_paths = read_string_array(_opt(draft, "imagePaths"))
    return {
        **base,
        "kind": "image",
        "imagePaths": draft_image_paths
        or list(reference_paths.get("imagePaths") or []),
        "textPaths": list(text_paths),
    }


def _video_retry_payload(
    base: Mapping[str, Any],
    draft: Any,
    reference_paths: Mapping[str, Sequence[str]],
    text_paths: Sequence[str],
) -> dict[str, Any]:
    draft_image_paths = read_string_array(_opt(draft, "imagePaths"))
    draft_video_paths = read_string_array(_opt(draft, "videoPaths"))
    draft_audio_paths = read_string_array(_opt(draft, "audioPaths"))
    return {
        **base,
        "kind": "video",
        "imagePaths": draft_image_paths
        or list(reference_paths.get("imagePaths") or []),
        "videoPaths": draft_video_paths
        or list(reference_paths.get("videoPaths") or []),
        "audioPaths": draft_audio_paths
        or list(reference_paths.get("audioPaths") or []),
        "textPaths": list(text_paths),
    }


def _audio_retry_payload(
    base: Mapping[str, Any],
    reference_paths: Mapping[str, Sequence[str]],
    text_paths: Sequence[str],
) -> dict[str, Any]:
    payload: dict[str, Any] = {**base, "kind": "audio"}
    image_paths = list(reference_paths.get("imagePaths") or [])
    if image_paths:
        payload["imagePaths"] = image_paths
    audio_paths = list(reference_paths.get("audioPaths") or [])
    if audio_paths:
        payload["audioPaths"] = audio_paths
    payload["textPaths"] = list(text_paths)
    return payload


def build_retry_payload_from_placeholder(
    canvas: Mapping[str, Any],
    placeholder_id: Any,
    data: Any,
    kind: str,
    reference_paths: Mapping[str, Sequence[str]],
    model_pool: Sequence[Mapping[str, Any]] = (),
    *,
    fallback_source_node_id: Any = None,
) -> dict[str, Any] | None:
    """按图片/视频/音频三种媒体构造重试载荷；缺源节点或 modelId 时回 None。

    image/video 的路径键空表也写；audio 的 imagePaths/audioPaths 只在非空时写。
    textPaths 在 draft 里是数组就用（哪怕空表），否则取参考路径。
    """
    draft_map = get_draft_map(data)
    draft = _retry_draft_for_kind(draft_map, kind)
    source_node_id = _retry_source_node_id(
        canvas, placeholder_id, fallback_source_node_id
    )
    resolved_model = resolve_retry_model(data, kind, model_pool)
    model_id = read_string(_opt(draft, "modelId")) or _opt(resolved_model, "modelId")
    if not source_node_id or not model_id:
        return None

    prompt = _retry_prompt(draft, data)
    params = _retry_params(draft, data)
    backend = read_backend_id(_opt(data, "backend")) or _opt(
        resolved_model, "backend"
    )
    text_paths = _retry_text_paths(draft, reference_paths)
    base = _retry_base_payload(source_node_id, model_id, prompt, params, backend)

    if kind == "image":
        return _image_retry_payload(base, draft, reference_paths, text_paths)
    if kind == "video":
        return _video_retry_payload(base, draft, reference_paths, text_paths)
    return _audio_retry_payload(base, reference_paths, text_paths)


# ── 异步件：读盘 / 读库 ──────────────────────────────────────────────


def _safe_resolve(base_dir: Any, rel: Any) -> str:
    """`storage.safe_resolve(rel)`：工作区内的绝对路径。


    ⚠️ 判据是**字符串前两字符** `..`，不是"归一之后看一眼"——`..foo` 也会被拒
    （`path.relative` 给出 `..foo`）。与 `vault._assert_workspace_relative` 同一处置。

    ⚠️ 跨盘符那一格：Node 的 `path.relative` 给出一个**绝对路径**（随后被判越界），
    Python 的 `os.path.relpath` 直接抛 `ValueError`——两条路都落到"越界"，
    所以这里把 `ValueError` 一起收成同一个拒绝。
    """
    base = os.path.abspath(os.fspath(base_dir))
    resolved = os.path.abspath(os.path.join(base, os.fspath(rel)))
    try:
        relative = os.path.relpath(resolved, base)
    except ValueError as error:
        raise ValueError(f"检测到路径越界：{rel}") from error
    if relative.startswith("..") or os.path.isabs(relative):
        raise ValueError(f"检测到路径越界：{rel}")
    return resolved


def _read_utf8(path: str) -> str:
    """`fs.read_file(path, "utf8")`——**严格 UTF-8，解不出来就抛**。

    Why 不用 `errors="replace"`：Node 对坏字节会抛（`ERR_INVALID_UTF8`），
    调用点的 `catch { return "" }` 把它变成空串。用 replace 会得到一段带 U+FFFD
    的"看起来像正文"的字符串，那段会**进提示词**——静默的坏数据比空串坏得多。
    """
    with open(path, encoding="utf-8") as handle:
        return handle.read()


async def resolve_asset_paths(service: Canvas, asset_ids: Sequence[str]) -> list[str]:
    """`resolve_asset_paths(assetIds)`。


    三处保持：

    - **空表短路**（不是"查一轮得空表"——空表连库都不打）；
    - **逐条吞异常**：一条查不到不影响其余（每条各自兜住）；
    - `record?.path ? [record.path] : []` 是 **JS 真值**：`path: ""` **不算**
      （空路径当没有）。
    """
    if not asset_ids:
        return []
    paths: list[str] = []
    for asset_id in asset_ids:
        try:
            record = service.vault.get(asset_id)
        except Exception:  # noqa: BLE001 — 逐条吞掉异常并继续，不中断整批
            logger.warning("asset lookup failed asset=%s", asset_id, exc_info=True)
            continue
        if isinstance(record, Mapping) and is_truthy(record.get("path")):
            paths.append(record["path"])
    return paths


async def resolve_node_asset_path(service: Canvas, node: Any) -> str | None:
    """`resolve_node_asset_path(node)`。


    ⚠️ 第一句是真值：`assetId: ""` **不算**（与 `resolve_asset_id_from_node` 那种
    "非空串才算"的写法不同——那一处判的是 `data.assetId`，而且还有 id 兜底）。
    """
    asset_id = _opt(node, "assetId")
    if not is_truthy(asset_id):
        return None
    try:
        record = service.vault.get(asset_id)
    except Exception:  # noqa: BLE001 — 逐条吞掉异常并继续，不中断整批
        logger.warning("asset lookup failed asset=%s", asset_id, exc_info=True)
        return None
    return record.get("path") if isinstance(record, Mapping) else None


async def resolve_retry_reference_paths(
    service: Canvas,
    canvas: Mapping[str, Any],
    placeholder_id: Any,
    data: Any,
    kind: str,
) -> dict[str, list[str]]:
    """`resolve_retry_reference_paths(canvas, placeholderId, data, kind)`。

    四组参考 id 各自查一次库拿到**工作区路径**，再补一条"源节点自己的资产路径"：

    - `image` 那一支：**源是图片节点且当前没有参考图** → 拿它当参考图；
    - `video` 那一支：源是图片 / 视频 / 音频，各自填进**对应那一格**（只为空的那格）。

    ⚠️ `kind === "audio"` **一条都不补**——只有 image / video 两个 kind 会
    "源即参考"。音频重试没有这条路。
    """
    image_paths = await resolve_asset_paths(
        service, read_string_array(_opt(data, "referenceImageIds"))
    )
    video_paths = await resolve_asset_paths(
        service, read_string_array(_opt(data, "referenceVideoIds"))
    )
    audio_paths = await resolve_asset_paths(
        service, read_string_array(_opt(data, "referenceAudioIds"))
    )
    text_paths = await resolve_asset_paths(
        service, read_string_array(_opt(data, "referenceTextIds"))
    )
    source_node_id = first_incoming_source_node_id(canvas, placeholder_id)
    source_node = None
    if source_node_id:
        source_node = next(
            (
                node
                for node in _node_list(canvas)
                if isinstance(node, Mapping) and node.get("id") == source_node_id
            ),
            None,
        )
    source_path = await resolve_node_asset_path(service, source_node)
    if source_path:
        source_type = _opt(source_node, "type")
        if kind == "image" and source_type == "image" and not image_paths:
            image_paths = [source_path]
        if kind == "video":
            if source_type == "image" and not image_paths:
                image_paths = [source_path]
            if source_type == "video" and not video_paths:
                video_paths = [source_path]
            if source_type == "audio" and not audio_paths:
                audio_paths = [source_path]
    return {
        "imagePaths": image_paths,
        "videoPaths": video_paths,
        "audioPaths": audio_paths,
        "textPaths": text_paths,
    }


async def load_retry_reference_text(
    workspace_dir: Any, text_paths: Sequence[str]
) -> str:
    """`load_retry_reference_text(textPaths)`。


    四处保持：

    - **先去重**（同一个文本被引用两次只读一次、只进一次提示词）；
    - **逐条吞异常**（路径越界 / 文件不在 / 坏字节一律当空串）；
    - **每条 trim 之后**才判空——纯空白的文件等于没有；
    - 空串**不参与** `join`，于是结果里不会有"两个空行接在一起"。

    ⚠️ 这一格**静默**（异常吞成空串）。本仓库的工程底线要求异常有
    日志，所以补一条 warning——**返回值不变**，多的只是一个日志行。
    """
    unique_paths = _dedupe_set(list(text_paths))
    contents: list[str] = []
    for text_path in unique_paths:
        if not isinstance(text_path, str):
            contents.append("")
            continue
        try:
            resolved = await asyncio.to_thread(
                _safe_resolve, workspace_dir, text_path
            )
            raw = await asyncio.to_thread(_read_utf8, resolved)
            contents.append(trim_text(raw))
        except Exception:  # noqa: BLE001 — 异常吞成空串，这里多一条日志
            logger.warning("retry reference text unreadable: %s", text_path, exc_info=True)
            contents.append("")
    return "\n\n".join(content for content in contents if content)


async def build_implicit_concurrency_retry_options(
    service: Canvas,
    canvas: Mapping[str, Any],
    placeholder_id: Any,
    error_message: Any,
    *,
    model_registries: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
) -> dict[str, Any] | None:
    """`build_implicit_concurrency_retry_options(...)`。

    只认"模型并发撞上限"这一种失败：从占位卡上把**当次生成的全部入参**拼回一个
    `retryPayload`，前端于是能一键重试，而不用用户重新选模型 / 拖参考图。

    五道闸，任一不过就回 `None`（**没有**隐式重试）：
    ① 错误文本像"并发上限"；② 节点是占位符；③ `data.mediaType` 是可重试的三种之一；
    ④ 拼得出 `retryPayload`（缺源节点或模型 id 就拼不出）；
    ⑤ image / video 且有参考文本时，把文本拼进提示词。

    ⚠️ `errorReason` 固定是 `concurrency_limit`——**不是**从错误文本里解析出来的。
    这个方法的存在理由就是"把一次并发上限翻译成一次可重试"，判据已经在闸①过了。

    ## 名册：默认就是**真名册**

    本模块不要求注入：默认值是 `canvas.model_registries.MODEL_REGISTRIES`
    （与 `group_execution` 收 `model_registries` 那条口子同一个约定：
    **参数只为可测性存在，默认是真表**）。

    ⚠️ 池是**投影过的**（`model_pool_for_retry_kind`），**不是** `registries[kind]` 裸表
    ——那一步删掉 `publicToken`，会改判据。见那个函数的 docstring。
    """
    if not looks_like_model_concurrency_limit(error_message):
        return None
    placeholder = None
    for node in _node_list(canvas):
        if (
            isinstance(node, Mapping)
            and node.get("id") == placeholder_id
            and node.get("type") == PLACEHOLDER_NODE_TYPE
        ):
            placeholder = node
            break
    data = _opt(placeholder, "data")
    data = data if isinstance(data, Mapping) else {}
    kind = _opt(data, "mediaType")
    if not is_retry_media_kind(kind):
        return None
    reference_paths = await resolve_retry_reference_paths(
        service, canvas, placeholder_id, data, kind
    )
    # kind→池 的那一步提到这一层：`build_retry_payload_from_placeholder` 是**纯函数**，
    # 不该去 import 名册表。语义同一处，位置差一层——`kind` 到这一行才定下来。
    retry_payload = build_retry_payload_from_placeholder(
        canvas,
        placeholder_id,
        data,
        kind,
        reference_paths,
        model_pool_for_retry_kind(
            MODEL_REGISTRIES if model_registries is None else model_registries, kind
        ),
    )
    if not retry_payload:
        return None
    if kind in ("image", "video") and reference_paths["textPaths"]:
        reference_text = await load_retry_reference_text(
            service.workspace_dir, reference_paths["textPaths"]
        )
        retry_payload = {
            **retry_payload,
            "prompt": compose_prompt_with_reference_text(
                reference_text, retry_payload["prompt"]
            ),
        }
    return {
        "errorReason": GENERATE_ERROR_CODE_CONCURRENCY_LIMIT,
        "retryPayload": retry_payload,
    }


# ── 引用物化（`materialize_generation_references_locked`）───────────────


async def materialize_generation_references_locked(
    service: Canvas, canvas: Mapping[str, Any], asset_ids: Sequence[Any]
) -> dict[str, Any]:
    """`materialize_generation_references_locked(canvas, assetIds)`。

    **这是"渲染端盲写竞态"的消除点**：每一个被引用的
    库内资产在**占位卡定位之前**就拿到一个稳定 UUID + 具体坐标，调用方把这张图与
    占位卡**一次落盘**，于是渲染端那个 "临时节点 id === assetId" 的投影会**改成**
    这个正式身份，而不是变成第二个节点。`nodeIdReplacements` 随返回值给出
    （本仓库没有事件总线，见模块头）。

    六处保持：

    1. **先去重、再去假值**（`[...new Set(assetIds.filter(Boolean))]`）——
       ⚠️ `filter(Boolean)` 是 **JS 真值**：`[]` 与 `{}` **过得去**；
    2. **已经认得出的引用节点直接收编**（`resolve_canonical_reference_node_id`），
       不新建——这是幂等那一半；
    3. **已经有节点副本这个资产就整条跳过**（`find_canvas_nodes_by_asset_id(...).length > 0`）
       ——与上一条的分工是"上一条按 `meta.cloneOf` 认主，这一条按资产 id 认重"；
    4. **三种失败各自一条日志后跳过**：查库抛 / 资产不在 / 类型不是 image|video|audio。
       跳过，不是抛——一条坏引用不该把整次生成打回去；
    5. **每个新节点落地前单独找空位**（`findFreePosition`），且**边建边推工作画布**
       ——所以第二个节点看得见第一个，两个不会叠；
    6. `hiddenAssetIds` 里被这次物化解掉的条目**要删掉**；删完变空时**把整个键删掉**
       （不是留一个 `[]`）。

    ## `materialized[].assetInfo` 不建

    那个字段只被广播用；本仓库没有事件总线，也没有第二个消费者，所以不建。
    """
    unique_asset_ids: list[Any] = []
    seen_asset_keys: set[Any] = set()
    for raw_id in asset_ids:
        if not is_truthy(raw_id):
            continue
        key = _same_value_zero_key(raw_id)
        if key in seen_asset_keys:
            continue
        seen_asset_keys.add(key)
        unique_asset_ids.append(raw_id)

    working_canvas: Mapping[str, Any] = canvas
    added_nodes: list[Mapping[str, Any]] = []
    reference_node_ids: list[Any] = []
    node_id_replacements: list[dict[str, str]] = []
    materialized: list[dict[str, Any]] = []
    resolved_asset_ids: list[Any] = []

    for asset_id in unique_asset_ids:
        existing_node_id = _resolve_canonical_reference_node_id(working_canvas, asset_id)
        if existing_node_id:
            reference_node_ids.append(existing_node_id)
            resolved_asset_ids.append(asset_id)
            continue
        if find_canvas_nodes_by_asset_id(working_canvas, asset_id):
            continue
        try:
            asset = service.vault.get(asset_id)
        except Exception as error:  # noqa: BLE001 — 查不到就跳过，不中断后续资产
            logger.warning(
                "[canvas-reference] asset lookup failed asset=%s: %s", asset_id, error
            )
            continue
        if not asset:
            logger.warning("[canvas-reference] asset missing asset=%s", asset_id)
            continue
        asset_type = _opt(asset, "type")
        if asset_type not in ("image", "video", "audio"):
            logger.warning(
                "[canvas-reference] unsupported asset type asset=%s type=%s",
                asset_id,
                asset_type,
            )
            continue

        metadata = _opt(asset, "metadata")
        if not isinstance(metadata, Mapping):
            metadata = {}
        width = metadata.get("width") if _is_js_number(metadata.get("width")) else None
        height = metadata.get("height") if _is_js_number(metadata.get("height")) else None
        size = compute_node_size(width, height) or default_node_size_for_kind(asset_type)
        position = find_free_position(_node_list(working_canvas), working_canvas.get("mode"), size)
        node_data = _materialized_node_data(asset, metadata, width, height)
        node_id = str(uuid.uuid4())
        node: dict[str, Any] = {
            "id": node_id,
            "type": media_type_to_node_type(asset_type),
            "positions": {working_canvas.get("mode"): position},
            "size": size,
            "assetId": asset_id,
            "data": node_data,
        }
        working_canvas = {
            **working_canvas,
            "nodes": [*_node_list(working_canvas), node],
        }
        added_nodes.append(node)
        reference_node_ids.append(node_id)
        temporary_node_id = (
            None
            if any(
                isinstance(existing, Mapping)
                and existing.get("id") == asset_id
                and existing.get("id") != node_id
                for existing in _node_list(working_canvas)
            )
            else (asset_id if isinstance(asset_id, str) else None)
        )
        if temporary_node_id:
            node_id_replacements.append(
                {"oldNodeId": temporary_node_id, "newNodeId": node_id}
            )
        entry: dict[str, Any] = {
            "assetId": asset_id,
            "nodeId": node_id,
            "path": _opt(asset, "path"),
        }
        if temporary_node_id:
            entry["temporaryNodeId"] = temporary_node_id
        materialized.append(entry)
        resolved_asset_ids.append(asset_id)

    hidden_asset_ids = working_canvas.get("hiddenAssetIds")
    if (
        isinstance(hidden_asset_ids, list)
        and hidden_asset_ids
        and resolved_asset_ids
    ):
        resolved_keys = {_same_value_zero_key(value) for value in resolved_asset_ids}
        next_hidden = [
            asset_id
            for asset_id in hidden_asset_ids
            if _same_value_zero_key(asset_id) not in resolved_keys
        ]
        if len(next_hidden) != len(hidden_asset_ids):
            if next_hidden:
                working_canvas = {**working_canvas, "hiddenAssetIds": next_hidden}
            else:
                # 空表要**删键**，不是留一个 `[]`——删键才是"没有这个字段"的语义。
                without_hidden = dict(working_canvas)
                without_hidden.pop("hiddenAssetIds", None)
                working_canvas = without_hidden

    return {
        "canvas": working_canvas,
        "referenceNodeIds": reference_node_ids,
        "addedNodes": added_nodes,
        "nodeIdReplacements": node_id_replacements,
        "materialized": materialized,
    }


def _resolve_canonical_reference_node_id(
    canvas: Mapping[str, Any], asset_id: Any
) -> str | None:
    """`resolve_canonical_reference_node_id(canvas, assetId)`。


    三支，**判据是"能不能唯一定主"**：

    - 恰好一个**非克隆**节点 → 就是它（克隆是同一份资产的第二份展示，没有主权）；
    - 两个以上非克隆资产 → **放弃**并告警（多主或只有克隆资产的歧义输入一律当坏数据，不猜）；
    - 没有非克隆资产、但**恰好一个**克隆资产 → 用它（那份资产在画布上只有这一个代表）。
    """
    matches = find_canvas_nodes_by_asset_id(canvas, asset_id)
    origins = [
        node
        for node in matches
        if not is_truthy(_opt(_opt(node, "meta"), "cloneOf"))
    ]
    if len(origins) == 1:
        origin_id = _opt(origins[0], "id")
        return origin_id if isinstance(origin_id, str) else None
    if len(origins) > 1:
        logger.warning(
            "[canvas-reference] ambiguous primary nodes asset=%s nodes=%s",
            asset_id,
            ",".join(str(_opt(node, "id")) for node in origins),
        )
        return None
    if len(matches) == 1:
        matched_id = _opt(matches[0], "id")
        return matched_id if isinstance(matched_id, str) else None
    return None


def _materialized_node_data(
    asset: Mapping[str, Any],
    metadata: Mapping[str, Any],
    width: int | float | None,
    height: int | float | None,
) -> dict[str, Any]:
    """物化节点上那份 `data`。

    ⚠️ **它与 `asset_projection.build_asset_node_data` 不是同一个函数**，别合并：

    | | `build_asset_node_data` | 这里（物化） |
    |---|---|---|
    | 文案键 | prompt / description / model / **voice_id→voiceId** | prompt / description / model / **backend / model_id / source_tool** / voice_id→voiceId |
    | 数值键 | width / height / duration | 同左 |
    | `params` | **不写** | **写**（`typeof === "object"` 即收） |

    两张表服务两个调用点，键集不同。合并任何一处都会让另一个调用点多写或少写一个键
    ——而那些键会进画布文件字节。

    键序照字面量：`name` → `path` → 六个文案键 → `voiceId` → `width` → `height`
    → `duration` → `params` → 三个参考 id 数组。
    """
    out: dict[str, Any] = {"name": _opt(asset, "name"), "path": _opt(asset, "path")}
    for key in ("prompt", "description", "model", "backend", "model_id", "source_tool"):
        value = metadata.get(key)
        if isinstance(value, str) and len(value) > 0:
            out[key] = value
    voice_id = metadata.get("voice_id")
    if isinstance(voice_id, str) and len(voice_id) > 0:
        out["voiceId"] = voice_id
    if width is not None:
        out["width"] = width
    if height is not None:
        out["height"] = height
    duration = metadata.get("duration")
    if _is_js_number(duration):
        out["duration"] = duration
    params = metadata.get("params")
    if params is not None and isinstance(params, (Mapping, list)):
        out["params"] = params
    for metadata_key, data_key in (
        ("reference_images", "referenceImageIds"),
        ("reference_videos", "referenceVideoIds"),
        ("reference_audios", "referenceAudioIds"),
    ):
        value = metadata.get(metadata_key)
        if isinstance(value, list) and value:
            out[data_key] = value
    return out


def _is_js_number(value: Any) -> bool:
    """`typeof value === "number"`：`NaN` / `Infinity` **都算**。

    ⚠️ `bool` 必须排掉——Python 的 `bool` ⊂ `int`，而 JS 的 `typeof true` 是
    `"boolean"`。（与 `small_routes._is_js_number` 是同一件事；两处各写一份是因为
    那个函数是路由层的私有件。）
    """
    if isinstance(value, bool):
        return False
    return isinstance(value, (int, float))


# ── 画布表读取（形状不对当空）───────────────────────────────────────


def _node_list(canvas: Any) -> list[Any]:
    """画布的节点表；形状不对当空表。

    与 `generation_lifecycle._node_list` 是同一处置、同一个 Why：坏形状**能**从盘上
    读出来，那一格若直接取用会当场 TypeError（一次 500），若按"空表"处理就会
    把它变成一次**静默的空成功**。所以"读不出来当空"，而"是不是真做成了"由返回的清单说。
    """
    nodes = canvas.get("nodes") if isinstance(canvas, Mapping) else None
    return nodes if isinstance(nodes, list) else []


def _edge_list(canvas: Any) -> list[Any]:
    """画布的边表；形状不对当空表。"""
    edges = canvas.get("edges") if isinstance(canvas, Mapping) else None
    return edges if isinstance(edges, list) else []


# ── 日志（`log_generation_card_error_state`）─────────────────────────────

# `CARD_ERROR_LOG_PROMPT_MAX`。
CARD_ERROR_LOG_PROMPT_MAX: Final = 120


def preview_for_card_error_log(value: Any) -> str:
    """`preview_for_card_error_log(value)`：压成一行、截到 120。


    ## 两处"空白"判据是**两套**，而第二套必须走 `trim_text`

    1. `replace(/\\s+/g, " ")` 的 `\\s` 是 JS 那 25 个码位——**含 `U+FEFF`**、
       **不含 `U+001C-001F` / `U+0085`**。这一处用的是 Python 的 `\\s`
       （**没有逐一列出那 25 个码位，只影响这一条日志行**）。
    2. **外面那一层 `.trim()` 走 `trim_text`**——它正好接住了第 1 处漏掉的那一半：
       `"\\ufeff"` 在 Python 的 `\\s` 下不会被换成空格，可 `trim_text` 会去掉它，
       于是最终结果与判据**一致**（真跑：两边都回空串）。

    > ⚠️ **换掉那个显眼的函数，不等于换掉了那条语义**——`"哪些空白算空白"` 这条
    > 语义在这里**同时住在两处**（正则里一处、`strip` 里一处），两处都要按 JS 的
    > 空白集判。

    截断按**码元**数（不是码点）——JS 的 `slice` 语义，见 `text_units.slice_text`。
    """
    if not isinstance(value, str) or value == "":
        return "<none>"
    compact = trim_text(re.sub(r"\s+", " ", value))
    if utf16_length(compact) > CARD_ERROR_LOG_PROMPT_MAX:
        return f"{slice_text(compact, 0, CARD_ERROR_LOG_PROMPT_MAX)}..."
    return compact


def log_generation_card_error_state(
    *,
    writer: str,
    node_id: Any,
    node: Any,
    error_message: Any,
    trace: Any,
    error_reason: Any,
    workspace: Any = None,
    slot_id: Any = None,
    data: Any = None,
    extra: str | None = None,
) -> None:
    """`log_generation_card_error_state(logger, args)`。

    格式串**原样**保持（含那圈引号与 `=<none>` 的占位）——它是排障时被 grep 的那一串。

    ⚠️ `source=${request_source() ?? "unknown"}` 这一格固定印 `unknown`：请求源
    本可从请求上下文取；本仓库没有那个上下文——它只影响日志。
    """
    node_data = data if data is not None else _opt(node, "data")
    node_data = node_data if isinstance(node_data, Mapping) else {}
    prompt = read_string(node_data.get("prompt")) or read_string(
        node_data.get("displayPrompt")
    )
    model = (
        read_string(node_data.get("model"))
        or read_string(node_data.get("model_id"))
        or read_string(node_data.get("backend"))
    )
    cloud_task = (
        _opt(trace, "cloudTaskId")
        or read_string(node_data.get("cloudTaskId"))
        or "<none>"
    )
    trace_value = (
        _opt(trace, "traceId") or read_string(node_data.get("cloudTraceId")) or "<none>"
    )
    logger.warning(
        '[generation-card-error-state] writer=%s workspace=%s source=%s node=%s '
        'slot=%s prevStatus=%s prevType=%s errorReason=%s cloudTask=%s trace=%s '
        'model=%s prompt="%s" message="%s"%s',
        writer,
        workspace,
        "unknown",
        node_id,
        slot_id if slot_id is not None else "<none>",
        read_string(node_data.get("status")) or "<none>",
        _opt(node, "type") if _opt(node, "type") is not None else "<unknown>",
        error_reason if error_reason is not None else "<none>",
        cloud_task,
        trace_value,
        model if model is not None else "<none>",
        preview_for_card_error_log(prompt),
        preview_for_card_error_log(error_message),
        f" {extra}" if extra else "",
    )


# ── 本进程在途占位卡认领表（运行期回收的第二道闸）───────────────────────
#
# 与 `generation_lifecycle.claimed_placeholder_slot_ids` 是**两件事**：
# - 那个是"结果节点要填进哪个占位槽"的认领表；
# - 这一张是**本仓新增**：媒体编辑 / ASR 的请求在 `add_placeholder` 之后、清理/翻错
#   之前，把占位卡 id 记录在这里。运行期回收（`generation_sweep.reclaim_orphan_placeholders`）
#   看到它就不动——请求还活着，队列/账本里没有记录也不代表它是无主的。
#
# Why 用 `WeakKeyDictionary`：一张表**每个工作区一份**（`Canvas` 实例即工作区），
# 与 `claimed_placeholder_slot_ids` 同一条理由；进程级单表会把两个工作区的 id 混在
# 一起（同 uuid 概率低，但"隔离由构造保证"比"靠概率"可靠）。
# Why 在 `placeholder_lifecycle` 而不是路由层：建卡/清卡/翻错三条都在这里和
# `generation_lifecycle`，认领表跟着占位卡生命周期走，调用点（ASR 与媒体编辑）共用。
_IN_FLIGHT_PLACEHOLDER_IDS: WeakKeyDictionary[Canvas, set[str]] = WeakKeyDictionary()


def _in_flight_set(service: Canvas) -> set[str]:
    slots = _IN_FLIGHT_PLACEHOLDER_IDS.get(service)
    if slots is None:
        slots = set()
        _IN_FLIGHT_PLACEHOLDER_IDS[service] = slots
    return slots


def claim_placeholder_in_flight(service: Canvas, placeholder_id: Any) -> bool:
    """记录"这个占位卡的请求还在本进程跑着"。回"这次有没有真的新记录"。

    非空字符串才收（占位卡 id 是 uuid 字符串）；重复认领幂等（集合语义），回 `False`。
    """
    if not isinstance(placeholder_id, str) or placeholder_id == "":
        return False
    slots = _in_flight_set(service)
    if placeholder_id in slots:
        return False
    slots.add(placeholder_id)
    return True


def release_placeholder_in_flight(service: Canvas, placeholder_id: Any) -> bool:
    """撤销认领（清理 / 翻错 / 取消收尾都走这里）。回"这次有没有真的删掉"。

    缺席不报错——与 JS `Set.delete` 同一语义（重复收尾是常态：成功走 cleanup、
    兜底走 fail，两次调用都要安全）。
    """
    slots = _IN_FLIGHT_PLACEHOLDER_IDS.get(service)
    if slots is None:
        return False
    try:
        present = placeholder_id in slots
    except TypeError:
        return False
    slots.discard(placeholder_id)
    return present


def in_flight_placeholder_ids(service: Canvas) -> frozenset[str]:
    """当前进程认领着的占位卡 id（快照；调用方只读）。"""
    slots = _IN_FLIGHT_PLACEHOLDER_IDS.get(service)
    return frozenset(slots) if slots is not None else frozenset()


# ── 服务层两条 ───────────────────────────────────────────────────────


class PlaceholderSourceNotFoundError(Exception):
    """源节点找不到 → **400，结构化体，五个键**。


    ⚠️ 与 `placeholder_batch.PlaceholderSourceNotFoundError` **不是同一个形状**：
    那个（批量建卡那一支）只有**三个**键。这里多两个
    （`referenceAssetIds` / `candidateNodeIds`）——它们正是"我拿着一个解不出来的
    sourceNodeId，请告诉我你认出了哪些"这句诊断的落点。合成一个类会把其中一个
    路由的出网体改错，所以两个都留着。
    """

    def __init__(
        self,
        source_node_id: Any,
        reference_asset_ids: Sequence[Any],
        candidate_node_ids: Sequence[Any],
    ) -> None:
        self.code = "PLACEHOLDER_SOURCE_NOT_FOUND"
        self.message = "画布上找不到源节点"
        self.source_node_id = source_node_id
        self.reference_asset_ids = list(reference_asset_ids)
        self.candidate_node_ids = list(candidate_node_ids)
        super().__init__(self.message)

    def body(self) -> dict[str, Any]:
        """键序照 JS 对象字面量：`code` → `message` → `sourceNodeId`
        → `referenceAssetIds` → `candidateNodeIds`。"""
        return {
            "code": self.code,
            "message": self.message,
            "sourceNodeId": self.source_node_id,
            "referenceAssetIds": self.reference_asset_ids,
            "candidateNodeIds": self.candidate_node_ids,
        }


async def add_placeholder(
    service: Canvas,
    *,
    source_node_id: Any = None,
    prompt: Any = None,
    model: Any = None,
    media_type: Any = None,
    aspect_ratio: Any = None,
    reference_image_asset_ids: Any = None,
    reference_asset_ids: Any = None,
    reference_video_asset_ids: Any = None,
    reference_audio_asset_ids: Any = None,
    reference_text_asset_ids: Any = None,
    status: Any = None,
    generation_attempt_id: Any = None,
    retry_payload: Any = None,
    backend: Any = None,
    model_id: Any = None,
    params: Any = None,
    source_tool: Any = None,
    popover_draft: Any = None,
    skip_placeholder_sweep: Any = None,
) -> str:
    """建一张占位卡，回它的 id。

    ## ⚠️ 参数比路由给的多：服务层这一份是完整入参，不是补的

    服务方法收了 **19 个键**；而路由 DTO 只声明 **5 个**，控制器也只把这 5 个
    传下来。另外 14 个是本仓库**别的调用点**（in-process 的生成链、
    `CanvasMultiImageService`）才会给的。所以：

    - 服务层这份**保持 19 个**——裁掉的话，`reference_image_asset_ids` 等
      `reference*_asset_ids`、`skip_placeholder_sweep`、`generation_attempt_id`
      全都成了没有出处的分支；
    - **路由只传 5 个**——于是经这条路由，参考资产 id 列表恒为 `[]`、
      `backend` / `status` / `model_id` / `params` / `source_tool` / `popover_draft`
      恒为 `None`。哪几支今天够不着。

    ## 这一条做的四件事（顺序是契约）

    1. **解析源**：`resolve_canonical_generation_source` 认不出来的话，把
       `source_node_id` **当成资产 id** 再试一次物化（见 `add_placeholder` 里
       `materialization_asset_ids` 的拼法）；
    2. **物化引用**：给每个还没上画布的引用资产建一个正式节点；
    3. **扫陈旧错误卡**：同一个源 + 同一个提示词上的旧红卡（重试场景），
       与新建**在同一次画布写**里完成——前端看到的是一次原子替换；
    4. **落盘 + 广播**：落盘带系统意图（有扫到东西时）；广播**没有对应物**。

    ## ⚠️ 广播那一段不实现（本仓库没有事件总线）

    广播那一段不实现：本仓库没有事件总线；落盘那一半保持（它才是权威）。
    """
    current_canvas = await service.get_canvas()

    reference_image_asset_ids = _resolve_reference_asset_ids(
        reference_image_asset_ids, reference_asset_ids
    )
    reference_video_asset_ids = _as_asset_id_list(reference_video_asset_ids)
    reference_audio_asset_ids = _as_asset_id_list(reference_audio_asset_ids)
    reference_text_asset_ids = _as_asset_id_list(reference_text_asset_ids)
    reference_source_asset_ids = [
        *reference_image_asset_ids,
        *reference_video_asset_ids,
        *reference_audio_asset_ids,
        *reference_text_asset_ids,
    ]

    source_before_materialization = None
    if is_truthy(source_node_id):
        source_before_materialization = resolve_canonical_generation_source(
            service, current_canvas, source_node_id, reference_source_asset_ids
        ).get("nodeId")

    materialization_asset_ids = [
        *reference_source_asset_ids,
        *([source_node_id] if is_truthy(source_node_id) and not source_before_materialization else []),
    ]
    materialized_references = await materialize_generation_references_locked(
        service, current_canvas, materialization_asset_ids
    )
    canvas_with_references = materialized_references["canvas"]

    source_resolution = (
        resolve_canonical_generation_source(
            service, canvas_with_references, source_node_id, reference_source_asset_ids
        )
        if is_truthy(source_node_id)
        else None
    )
    effective_source_node_id = _opt(source_resolution, "nodeId")
    if is_truthy(source_node_id) and not effective_source_node_id:
        raise PlaceholderSourceNotFoundError(
            source_node_id,
            _dedupe_set(reference_source_asset_ids),
            list(_opt(source_resolution, "candidateNodeIds") or []),
        )

    if is_truthy(skip_placeholder_sweep) or not effective_source_node_id:
        stale_placeholder_ids: list[str] = []
    else:
        stale_placeholder_ids = find_stale_error_placeholders(
            canvas_with_references, effective_source_node_id, prompt
        )

    working_canvas: Mapping[str, Any] = canvas_with_references
    removed_node_ids: list[Any] = []
    removed_edge_ids: list[Any] = []
    for stale_id in stale_placeholder_ids:
        sweep = remove_placeholder(working_canvas, stale_id)
        working_canvas = sweep["canvas"]
        removed_node_ids.extend(sweep["removedNodeIds"])
        removed_edge_ids.extend(sweep["removedEdgeIds"])

    placeholder_id = str(uuid.uuid4())
    created_at = _now_iso()
    effective_source_node = (
        next(
            (
                node
                for node in _node_list(canvas_with_references)
                if isinstance(node, Mapping) and node.get("id") == effective_source_node_id
            ),
            None,
        )
        if effective_source_node_id
        else None
    )
    effective_source_asset_id = (
        resolve_asset_id_from_node(effective_source_node)
        if effective_source_node is not None
        else None
    )
    reference_source_node_ids = [
        node_id
        for node_id in connected_generation_references(
            backend, materialized_references["referenceNodeIds"]
        )
        if _reference_node_is_not_the_source(
            canvas_with_references, node_id, effective_source_asset_id
        )
    ]

    resolved_aspect_ratio = await resolve_placeholder_aspect_ratio(
        aspect_ratio,
        effective_source_node_id,
        working_canvas,
        asset_dimensions=lambda asset_id: _asset_dimensions(service, asset_id),
    )
    placeholder_status = DEFAULT_PLACEHOLDER_STATUS if status is None else status
    placeholder_size = placeholder_node_size(
        placeholder_status, resolved_aspect_ratio, media_type
    )
    placeholder_source_ids: list[Any] = []
    seen_placeholder_sources: set[Any] = set()
    for node_id in [
        *([effective_source_node_id] if effective_source_node_id else []),
        *reference_source_node_ids,
    ]:
        key = _same_value_zero_key(node_id)
        if key in seen_placeholder_sources:
            continue
        seen_placeholder_sources.add(key)
        placeholder_source_ids.append(node_id)
    placeholder_position = resolve_derived_or_free_position(
        working_canvas,
        placeholder_source_ids,
        working_canvas.get("mode"),
        placeholder_size,
        # 追加到同源兄弟的**下方**（增量插入的堆叠），
        # 并在 1200px 预算内往下→往右探——**绝不与已有卡片重叠**，包括上一张在途占位卡。
        {"verticalStacking": True},
    )

    placeholder_data: dict[str, Any] = {
        "prompt": prompt,
        "model": model,
        "status": placeholder_status,
        "createdAt": created_at,
    }
    if placeholder_status == DEFAULT_PLACEHOLDER_STATUS:
        # 排队中的占位卡没有计时起点；pending → generating 那一次迁移才种下它。
        placeholder_data["generationStartedAt"] = created_at
    for key, value in (
        ("generationAttemptId", generation_attempt_id),
        ("retryPayload", retry_payload),
    ):
        if is_truthy(value):
            placeholder_data[key] = value
    for key, value in (
        ("referenceImageIds", reference_image_asset_ids),
        ("referenceVideoIds", reference_video_asset_ids),
        ("referenceAudioIds", reference_audio_asset_ids),
        ("referenceTextIds", reference_text_asset_ids),
    ):
        if isinstance(value, list) and value:
            placeholder_data[key] = value
    for key, value in (("backend", backend), ("model_id", model_id)):
        if is_truthy(value):
            placeholder_data[key] = value
    if isinstance(params, Mapping) and len(params) > 0:
        # ⚠️ 判据是 `object_keys(params).length > 0`——**`params: {}` 不写这个键**，
        # 而 `params: {"order": "0"}` 写。与 `placeholder_batch._placeholder_data`
        # 同一格（`createPlaceholder` 的两处调用点共用同一个字面量形状）。
        placeholder_data["params"] = dict(params)
    for key, value in (("source_tool", source_tool), ("popoverDraft", popover_draft)):
        if is_truthy(value):
            placeholder_data[key] = value
    if is_truthy(media_type):
        placeholder_data["mediaType"] = media_type
    if is_truthy(resolved_aspect_ratio):
        placeholder_data["aspectRatio"] = resolved_aspect_ratio

    built = create_placeholder(
        working_canvas,
        placeholder_id=placeholder_id,
        position=placeholder_position,
        data=placeholder_data,
        source_node_id=effective_source_node_id,
        reference_source_node_ids=reference_source_node_ids,
    )
    if not built["addedNodes"]:
        # 这是"不可能发生"的断言（id 是刚生成的 uuid）。
        # 报 500 是实话，不是 400。
        raise RuntimeError(
            "createPlaceholder produced no added nodes for "
            f"placeholderId={placeholder_id}"
        )

    system_mutation_intent = None
    if removed_node_ids or removed_edge_ids:
        system_mutation_intent = {
            "operationId": str(uuid.uuid4()),
            "reason": "placeholder-cleanup",
            "removedNodeIds": list(removed_node_ids),
            "removedEdgeIds": list(removed_edge_ids),
            "allowHighBlast": True,
        }
    await service.replace_canvas(
        canvas=built["canvas"],
        source="internal",
        system_mutation_intent=system_mutation_intent,
    )

    # ⚠️ 这里还差两句"确认"与一次画布更新广播；本仓库都没有对应物
    # （没有事件总线、没有那两份 pending 集合），见模块头。
    logger.info(
        "[canvas-placeholder] added id=%s status=%s media=%s model=%s requestedSource=%s "
        "effectiveSource=%s references=%s position=%s sourceTool=%s",
        placeholder_id,
        placeholder_status,
        media_type if media_type is not None else "<unknown>",
        model,
        source_node_id if source_node_id is not None else "<none>",
        effective_source_node_id if effective_source_node_id is not None else "<none>",
        ",".join(str(value) for value in reference_source_asset_ids) or "<none>",
        json.dumps(placeholder_position, ensure_ascii=False, separators=(",", ":")),
        source_tool if source_tool is not None else "<none>",
    )
    if removed_node_ids:
        logger.debug(
            "Cleaned %d stale error placeholder(s) for sourceNode=%s",
            len(removed_node_ids),
            effective_source_node_id,
        )
    return placeholder_id


def _asset_dimensions(service: Canvas, asset_id: Any) -> tuple[Any, Any]:
    """`_asset_dimensions`：查一次资产的宽高。


    与 `small_routes._asset_dimensions_lookup` 是同一件事（那边回一个查表闭包，
    这边直接查一次）。**两处各写一份**是边界取舍——那个闭包是路由层的
    私有件，服务层拿不到。

    判的是 `typeof === "number"`：字符串 `"1024"` **不算**，`NaN` 算（下游 `!width`
    会挡住它）。`Vault.get` 同步，所以这个回调也同步
    （`placeholder_batch.resolve_placeholder_aspect_ratio` 收的就是同步回调）。
    """
    try:
        row = service.vault.get(asset_id)
    except Exception:  # noqa: BLE001 — 查不到就当没有尺寸，不抛出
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


def _resolve_reference_asset_ids(primary: Any, fallback: Any) -> list[Any]:
    """`referenceImageAssetIds ?? referenceAssetIds ?? []` 的取值链。

    ⚠️ 是 `??` **不是 `or`**：`referenceImageAssetIds: []` 在 JS 里**不落**到
    `referenceAssetIds`（空数组在 JS 里是真值）。用 `or` 会让"显式给了空引用"
    退回到另一个键——一个静默的取值改变。
    """
    if primary is not None:
        return _as_asset_id_list(primary)
    if fallback is not None:
        return _as_asset_id_list(fallback)
    return []


def _as_asset_id_list(value: Any) -> list[Any]:
    """`X ?? []` 之后的**原样**取用：非列表按空表。

    这些字段在 JS 里进的都是展开，所以非数组会当场抛。调用点（服务层）保证是数组；
    从宽成空表并在此注明，免得一个坏值把整次建卡打成 500。
    """
    return list(value) if isinstance(value, list) else []


def _reference_node_is_not_the_source(
    canvas: Mapping[str, Any], node_id: Any, effective_source_asset_id: Any
) -> bool:
    """`connected_generation_references(...).filter(...)` 的那个回调。


    **目的是别把源节点自己当参考**：它已经单独占着 `sourceNodeId` 那一格，
    再进一次 `referenceSourceNodeIds` 会让同一条边被算两遍（`createPlaceholder`
    最后会去重，但 `placeholderSourceIds` 那个去重集是**另一份**）。
    """
    if not effective_source_asset_id:
        return True
    reference_node = next(
        (
            node
            for node in _node_list(canvas)
            if isinstance(node, Mapping) and node.get("id") == node_id
        ),
        None,
    )
    if reference_node is None:
        return True
    return resolve_asset_id_from_node(reference_node) != effective_source_asset_id


async def fail_placeholder(
    service: Canvas,
    placeholder_id: Any,
    raw_error_message: Any,
    *,
    trace: Any = None,
    options: Any = None,
    model_registries: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
    language: str | None = None,
) -> None:
    """把占位卡翻成错误态。

    ## ⚠️ 经这条路由，`options` 恒为**没有** `recoverable` / `uncertain` /
    `billing` / `providerTaskId` / `generationAttemptId`

    控制器那一行写死两件事：


    - **路由给 `trace` 恒传 `None`（等价于 JS 的 `void 0`）** → `cloudTraceId` / `cloudTaskId` 一个都写不进节点；
    - `options` 最多只有 `errorReason` / `retryPayload` 两个键 →
      **状态恒为 `"error"`**（那个三元链的另两支走不到），退款补丁恒为"抹掉三个键"
      （`options.billing` 不存在）。

    方法体保持整条链，是为了它对**别的调用点**（生成链里的 in-process 失败回调）
    也是对的。

    ## 六步，顺序是契约

    ① 先洗净错误文案（成功标记落兜底）；② 读画布、找目标节点、判要不要跳过；
    ③ 没有显式 `errorReason` 时**隐式**拼一次并发上限重试载荷；④ 合并补丁、写节点；
    ⑤ 认领过的槽位要**挪一下卡**（它底下那个位置已经要让给真正生成出来的节点）；
    ⑥ 落盘 + 广播（**广播没有对应物**）。

    ⚠️ 第 ⑤ 步的 `placeholder_node_size("error", ...)` 里那个 `"error"` 是**写死的**
    ——不是用第 ④ 步算出来的 `status`。保持，别"顺手统一"。
    """
    error_message = sanitize_canvas_failure_message(raw_error_message, language)
    current_canvas = await service.get_canvas()
    target_node = next(
        (
            node
            for node in _node_list(current_canvas)
            if isinstance(node, Mapping) and node.get("id") == placeholder_id
        ),
        None,
    )
    trace_cloud_task_id = _opt(trace, "cloudTaskId")
    # Why `_member` 而不是 `_opt`：`can_apply_generation_attempt` 那两句判据要分开
    # "没给"与"给了 null"（见它的 docstring）。
    failure_generation_attempt_id = _member(options, "generationAttemptId")
    skip_reason = get_placeholder_failure_skip_reason(
        target_node, trace_cloud_task_id, failure_generation_attempt_id
    )
    if skip_reason:
        logger.warning(
            "[canvas-placeholder] fail skipped id=%s reason=%s type=%s",
            placeholder_id,
            skip_reason,
            _opt(target_node, "type") if _opt(target_node, "type") is not None else "<unknown>",
        )
        return

    error_reason = _opt(options, "errorReason")
    implicit_retry_options = (
        None
        if is_truthy(error_reason)
        else await build_implicit_concurrency_retry_options(
            service,
            current_canvas,
            placeholder_id,
            error_message,
            model_registries=model_registries,
        )
    )
    error_options: dict[str, Any] = dict(implicit_retry_options or {})
    if isinstance(options, Mapping):
        # `{...implicitRetryOptions ?? {}, ...options2 ?? {}}`：后写的赢，
        # **哪怕值是 `undefined`**（`{a: undefined}` 会盖掉前面那个真的 a）。
        error_options.update(options)

    log_generation_card_error_state(
        writer="canvas-placeholder",
        node_id=placeholder_id,
        node=target_node,
        error_message=error_message,
        trace=trace,
        error_reason=error_options.get("errorReason"),
    )

    recoverable = _opt(options, "recoverable")
    uncertain = _opt(options, "uncertain")
    patch: dict[str, Any] = {
        "status": (
            STATUS_RECOVERABLE_ERROR
            if is_truthy(recoverable)
            else STATUS_UNKNOWN if is_truthy(uncertain) else STATUS_ERROR
        ),
        "errorMessage": error_message,
    }
    if is_truthy(error_options.get("errorReason")):
        patch["errorReason"] = error_options["errorReason"]
    if is_truthy(error_options.get("retryPayload")):
        patch["retryPayload"] = error_options["retryPayload"]
    if is_truthy(_opt(trace, "traceId")):
        patch["cloudTraceId"] = _opt(trace, "traceId")
    if is_truthy(trace_cloud_task_id):
        patch["cloudTaskId"] = trace_cloud_task_id
    if is_truthy(error_options.get("providerTaskId")):
        patch["providerTaskId"] = error_options["providerTaskId"]
    # Why 恒写完整退款补丁：一次**终局**失败若拿不到计费证据，必须把上一轮那条
    # "退款中"的横幅**抹掉**，而不是让浅合并留着旧的 status / credits。
    patch.update(
        build_generation_refund_patch(
            None if is_truthy(recoverable) or is_truthy(uncertain) else _opt(options, "billing")
        )
    )

    updated = update_placeholder_data(current_canvas, placeholder_id, patch)
    if not updated["updatedNodes"]:
        logger.warning(
            "[canvas-placeholder] fail skipped id=%s reason=not_found errorReason=%s trace=%s",
            placeholder_id,
            error_options.get("errorReason")
            if error_options.get("errorReason") is not None
            else "<none>",
            "<present>" if _opt(trace, "traceId") else "<none>",
        )
        return

    final_canvas = updated["canvas"]
    final_updated_nodes = updated["updatedNodes"]
    relocated_error_card = False
    if _delete_claimed_slot(service, placeholder_id):
        index = next(
            (
                position
                for position, node in enumerate(_node_list(final_canvas))
                if isinstance(node, Mapping) and node.get("id") == placeholder_id
            ),
            -1,
        )
        if index != -1:
            node = _node_list(final_canvas)[index]
            node_data = _opt(node, "data")
            size = node.get("size")
            if size is None:
                # ⚠️ 写死的 `"error"`——见 docstring 那一处。
                size = placeholder_node_size(
                    STATUS_ERROR,
                    _opt(node_data, "aspectRatio"),
                    _opt(node_data, "mediaType"),
                )
            free_position = find_free_position(
                _node_list(final_canvas), final_canvas.get("mode"), size
            )
            positions = node.get("positions")
            moved_node = {
                **node,
                "positions": {
                    **(dict(positions) if isinstance(positions, Mapping) else {}),
                    final_canvas.get("mode"): free_position,
                },
            }
            moved_nodes = list(_node_list(final_canvas))
            moved_nodes[index] = moved_node
            final_canvas = {**final_canvas, "nodes": moved_nodes}
            final_updated_nodes = [moved_node]
            relocated_error_card = True

    # 落盘**不带任何选项**——也就是"非破坏性写入"，没有系统意图。
    await service.replace_canvas(
        canvas=final_canvas, source="internal", system_mutation_intent=None
    )
    logger.warning(
        "[canvas-placeholder] failed id=%s errorReason=%s trace=%s cloudTask=%s",
        placeholder_id,
        error_options.get("errorReason")
        if error_options.get("errorReason") is not None
        else "<none>",
        "<present>" if _opt(trace, "traceId") else "<none>",
        "<present>" if trace_cloud_task_id else "<none>",
    )
    # ⚠️ 这一步之后本该有一次画布更新广播；本仓库没有事件总线，
    # 这一段没有对应物。记录，不假装。


def _delete_claimed_slot(service: Canvas, placeholder_id: Any) -> bool:
    """从认领槽位集合里删掉这个 id，并回"本来在不在"。

    ⚠️ **JS 的 `Set.delete` 回一个布尔**（"本来在不在"），而 Python 的
    `set.discard` 回 `None`。那一位是承重的：只有**本来在**才把这张错误卡挪走
    ——只认领过的槽位才挪（它的位置是要让给真正生成出来的节点的）。

    ⚠️ `generation_lifecycle.claimed_placeholder_slot_ids` 的 docstring 把
    `discard` 当作 `Set.delete` 的等价物——按**异常语义**它是（缺席不抛），
    按**返回值**它不是。所以这一位必须自己量，不能直接用 `discard` 的返回值。
    """
    slots = claimed_placeholder_slot_ids(service)
    try:
        present = placeholder_id in slots
    except TypeError:
        # 不可哈希的 id 进不了 JS 的 Set 吗？进得了。但它也**永远不会被 add 进去**
        # （两个写点喂的都是节点 id）。所以"删一个不可能存在的成员"= 假。
        present = False
    slots.discard(placeholder_id)
    return present


__all__ = [
    "CARD_ERROR_LOG_PROMPT_MAX",
    "DEFAULT_PLACEHOLDER_STATUS",
    "FALLBACK_MESSAGE_EN",
    "FALLBACK_MESSAGE_ZH",
    "GENERATE_ERROR_CODE_CONCURRENCY_LIMIT",
    "RETIRED_GENERATION_ATTEMPT_PREFIX",
    "NON_FAILURE_ERROR_TOKENS",
    "REFERENCE_PROMPT_PREAMBLE",
    "RETRY_MEDIA_KINDS",
    "STATUS_ERROR",
    "STATUS_RECOVERABLE_ERROR",
    "STATUS_UNKNOWN",
    "UNDEFINED",
    "USER_LANGUAGE_AT_LOAD",
    "PlaceholderSourceNotFoundError",
    "add_placeholder",
    "build_generation_refund_patch",
    "build_implicit_concurrency_retry_options",
    "build_retry_payload_from_placeholder",
    "can_apply_generation_attempt",
    "claim_placeholder_in_flight",
    "compose_prompt_with_reference_text",
    "connected_generation_references",
    "connects_generation_references",
    "fail_placeholder",
    "find_canvas_nodes_by_asset_id",
    "find_stale_error_placeholders",
    "first_incoming_source_node_id",
    "generation_failed_fallback_message",
    "get_draft_map",
    "get_placeholder_failure_skip_reason",
    "in_flight_placeholder_ids",
    "is_informative_failure_message",
    "is_legacy_generation_attempt_id",
    "is_retry_media_kind",
    "load_retry_reference_text",
    "log_generation_card_error_state",
    "looks_like_model_concurrency_limit",
    "IMAGE_MODEL_DISPLAY_ORDER",
    "MODEL_DISPLAY_ORDER_DEFAULT",
    "MODEL_LOOKUP_REGIONS",
    "REGION_ONLY_MODEL_KEYS",
    "is_visible_in_region",
    "materialize_generation_references_locked",
    "model_pool_for_retry_kind",
    "preview_for_card_error_log",
    "strip_region",
    "read_backend_id",
    "read_draft",
    "read_string",
    "read_string_array",
    "read_string_record",
    "release_placeholder_in_flight",
    "resolve_canonical_generation_source",
    "resolve_canvas_node_id",
    "resolve_migrated_node_alias",
    "resolve_node_asset_path",
    "resolve_retry_model",
    "resolve_retry_reference_paths",
    "sanitize_canvas_failure_message",
    "update_placeholder_data",
    "user_language",
]
