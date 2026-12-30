"""`POST api/canvas/group-recent-outputs`：把**这一轮刚产出**的外散节点收进一个组。

## 候选筛选只看会话作用域

候选按资产 `metadata.session_id`（有回合信息时再加 `turn_id`）精确筛。
资产索引的行里没有本产品使用的创建时间字段，所以**没有时间窗兜底**：

| 输入 | 出口 |
|---|---|
| 没给 sessionId、画布上**有**可解的外散候选 | `{groupId: null, groupedCount: 0, reason: "no-session-scope"}` |
| 候选 < 2（给了 sessionId 但对不上、或本来就少于两个） | `{groupId: null, groupedCount: 0, reason: "insufficient-candidates"}` |
| 建组没建成 | `{groupId: null, groupedCount: 0, reason: "no-op"}` |
| 建成了 | `{groupId, groupedCount[, label]}` |

`no-session-scope` 是**明确拒绝**，不是"没什么可做"：它意味着 `_session_id`
那条注入链断了，所以那一支记 **warning**——"这轮没有产出"与"不知道这轮是什么"
必须是两件事。

## 两处能力缺口

1. **根会话解析**：父链解析要 runtime 客户端，本仓库没有，只做**原样返回**——与
   解析失败时的兜底同一支。于是期望"同一条会话树里的两个子会话折成一个根"的调用方，
   在这里会拿到两个不同的 key（互相也看不见彼此的产出）。
2. **回合 id**：本仓库没有回合计数器（回合由生成闭环在推进），所以 `turn_id` 永远是
   `undefined`——只按会话作用域筛。**这是有意的兜底，不是漏做**；将来接上回合计数时，
   形状是 `"<root>#<n>"`。

   ⚠️ 它的**后果**：`turn_id` 为空时那层按回合的过滤不生效——一个会话里连着
   两轮没分组的产出会被收进**同一个**组。
"""

from __future__ import annotations

import calendar
import logging
import re
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from canvas.group_ops import GROUP_LAYOUT_KINDS
from canvas.protocol import resolve_asset_id_from_node
from canvas.value_semantics import trim_text

logger = logging.getLogger(__name__)

# 出口 `reason` 的三个字面量：客户端按这三个串分支，不能改。
REASON_NO_SESSION_SCOPE = "no-session-scope"
REASON_INSUFFICIENT_CANDIDATES = "insufficient-candidates"
REASON_NO_OP = "no-op"

# `layout: "grid"` 是**写死**的，不是从 body 来的。
RECENT_OUTPUTS_LAYOUT = "grid"

# 这两种 model 的资产是"用户自己放上去的"，不进自动分组。
USER_PROVIDED_ASSET_MODELS = ("user_uploaded", "imported")

_GROUP_NODE_TYPE = "group"
_PLACEHOLDER_NODE_TYPE = "placeholder"


def resolve_root_session_id(session_id: Any) -> str | None:
    """根会话解析：本仓库没有 runtime 客户端，只做**原样返回**（空/非字符串 → `None`）。

    ⚠️ 于是"同一条会话树里的两个子会话"在这里是**两个不同的 key**——它们不会折到
    同一个根上，互相也看不见彼此的产出。见模块头第 1 条。
    """
    if not isinstance(session_id, str) or session_id == "":
        return None
    return session_id


def current_turn_id(root_session_id: str | None) -> str | None:
    """回合 id：本仓库没有回合计数器，所以恒为 `None`（见模块头第 2 条）。

    参数先留着：接上回合计数后，这一层从根会话 id 推出 `"<root>#<n>"`。
    """
    return None


def js_date_parse_ms(value: Any) -> float:
    """把 ISO-8601 时间串解析成 UTC 毫秒；解析不出来回 `NaN`。

    调用方（`canvas/generation_sweep.py`）以"非有限值 = 没有时间戳"处置 `NaN`。
    覆盖范围：ISO-8601 字符串（`Z` / `z` 结尾、`+hh:mm` 偏移，以及无冒号的
    `+hhmm`）。非字符串与空串回 `NaN`。
    """
    if not isinstance(value, str):
        return float("nan")
    # 空白口径走 `trim_text`（`canvas/value_semantics.py` 统一的空白字符集，含 U+FEFF）——
    # 与 `str.strip()` 去掉的码位不同
    # （`tests/canvas/test_bare_strip_call_sites.py` 逐文件遍历裸的 `.strip()` 调用）。
    text = trim_text(value)
    if text == "":
        return float("nan")
    # `Z` / `z` 结尾、以及 `+hh:mm` 偏移，`datetime.fromisoformat` 从 3.11 起都认。
    # 无冒号的 `+0000` 与只有日期的那一档这里补前一种。
    normalized = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", text)
    try:
        parsed = datetime.fromisoformat(normalized.replace("z", "+00:00").replace("Z", "+00:00"))
    except ValueError:
        return float("nan")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return float(calendar.timegm(parsed.utctimetuple()) * 1000 + parsed.microsecond / 1000)


def _metadata_of(asset: Mapping[str, Any]) -> Mapping[str, Any]:
    """取 `metadata` 字段；形状不是对象就当**没有**。

    非对象（字符串 / 数组 / 数字）**按没有处理**：JS 里 `"abc".model` 与
    `[].model` 都是 `undefined`，而 Python 对 str 取 `.get` 会抛。
    可选链那一层不会抛，这里也不能抛。
    """
    metadata = asset.get("metadata")
    return metadata if isinstance(metadata, Mapping) else {}


def is_user_provided_asset_model(model: Any) -> bool:
    """资产是否由**用户自己提供**：按两个 model 字面量判，大小写敏感。"""
    return model in USER_PROVIDED_ASSET_MODELS


def select_recent_output_candidates(
    canvas: Mapping[str, Any],
    asset_by_id: Mapping[str, Mapping[str, Any]],
    session_id: str | None,
    turn_id: str | None,
) -> dict[str, Any]:
    """这一轮的候选节点 id。

    逐条判据（顺序**就是**语义，别重排）：

    1. `group` / `placeholder` 跳过；
    2. 克隆节点（`meta.cloneOf` 有值）跳过——那是同一个资产在画布上的第二份摆放；
    3. **解不出资产 id、或资产表里没有** → 跳过；
    4. **用户自己放上去的**资产（`metadata.model` 是 `user_uploaded` / `imported`）跳过；
    5. **有 `parentId` 的**（已经在某个组里）跳过；
    6. 作用域：给了 `session_id` 就按 `metadata.session_id`（+ `turn_id`）精确筛；
       没给就**不设作用域**——全部外散候选都进表，交给调用方拒绝（见模块头）。

    ⚠️ 第 5 条的 `parentId` 为空串时按"没有父节点"处理：空串不是有效 id。
    """
    candidate_ids: list[str] = []
    for node in canvas["nodes"]:
        if node.get("type") == _GROUP_NODE_TYPE:
            continue
        if node.get("type") == _PLACEHOLDER_NODE_TYPE:
            continue
        meta = node.get("meta")
        if isinstance(meta, Mapping) and meta.get("cloneOf") is not None:
            continue
        # 三级兜底只留一份：`src/canvas/protocol.py` 的 `resolve_asset_id_from_node`
        # （`src/canvas/read_surface.py` 与 `src/canvas/node_views.py` 引的也是它），
        # 不在这里再写一遍——两份判据迟早漂。
        asset_id = resolve_asset_id_from_node(node)
        asset = asset_by_id.get(asset_id) if asset_id else None
        if asset is None:
            continue
        if is_user_provided_asset_model(_metadata_of(asset).get("model")):
            continue
        if node.get("parentId"):
            continue
        if session_id:
            metadata = _metadata_of(asset)
            if metadata.get("session_id") != session_id:
                continue
            if turn_id and metadata.get("turn_id") != turn_id:
                continue
        candidate_ids.append(node.get("id"))
    return {"candidateIds": candidate_ids}


async def group_recent_outputs(
    service: Any,
    asset_list: Sequence[Mapping[str, Any]],
    session_id: Any,
    label: Any,
) -> dict[str, Any]:
    """把这一轮的候选收进一个组，回出网体。

    三条 `groupId: null` 的出口**不是错误**，是"没什么可做"或"没建成"：

    | 什么时候 | 出网体 |
    |---|---|
    | 没有会话作用域、却有候选 | `{groupId: null, groupedCount: 0, reason: "no-session-scope"}` |
    | 候选 < 2 | `{groupId: null, groupedCount: 0, reason: "insufficient-candidates"}` |
    | 真去分组了、但 `group_nodes` 没建成组 | `{groupId: null, groupedCount: 0, reason: "no-op"}` |
    | 建成了 | `{groupId, groupedCount}`，**`label` 只在有值时才带上** |

    ⚠️ **候选快照在锁外读**：读快照与真去分组之间那个窗口是良性的——窗口里新生成的
    节点顺延到下一轮，窗口里被删掉的节点会被 `group_nodes` 当成 `unknown` 丢掉。
    这里保持这个次序：先 `get_canvas`，再 `group_nodes`（各自取锁）。
    """
    root_session_id = resolve_root_session_id(session_id)
    turn_id = current_turn_id(root_session_id)
    canvas = await service.get_canvas()
    asset_by_id = {
        row.get("id"): row for row in asset_list if isinstance(row.get("id"), str)
    }
    selected = select_recent_output_candidates(
        canvas, asset_by_id, root_session_id, turn_id
    )
    candidate_ids: list[str] = selected["candidateIds"]
    scope = (
        f"session={root_session_id}{f' turn={turn_id}' if turn_id else ' turn=*'}"
        if root_session_id
        else "no-session"
    )
    if not root_session_id and candidate_ids:
        # 这一条用 **warn**：它意味着 `_session_id` 那条注入链断了，
        # 而不是"这轮没有产出"。
        logger.warning(
            "[canvas] group-recent-outputs: refusing unscoped grouping of %d candidate(s) "
            "(no sessionId); check _session_id injection",
            len(candidate_ids),
        )
        return {
            "groupId": None,
            "groupedCount": 0,
            "reason": REASON_NO_SESSION_SCOPE,
        }
    if len(candidate_ids) < 2:
        logger.debug(
            "[canvas] group-recent-outputs: %d candidate(s) (%s); skipping",
            len(candidate_ids),
            scope,
        )
        return {
            "groupId": None,
            "groupedCount": 0,
            "reason": REASON_INSUFFICIENT_CANDIDATES,
        }
    logger.info(
        "[canvas] group-recent-outputs: grouping %d candidate(s) (%s)",
        len(candidate_ids),
        scope,
    )
    # `layout: "grid"` 是固定的：有 `data.params.order` 的孩子按它排，
    # 智能体设的顺序才活得下来。
    assert RECENT_OUTPUTS_LAYOUT in GROUP_LAYOUT_KINDS
    result = await service.group_nodes(
        candidate_ids, label=label, layout=RECENT_OUTPUTS_LAYOUT
    )
    if not result["groupId"]:
        return {"groupId": None, "groupedCount": 0, "reason": REASON_NO_OP}
    dropped = len(result.get("skippedNodes") or [])
    body: dict[str, Any] = {
        "groupId": result["groupId"],
        "groupedCount": len(candidate_ids) - dropped,
    }
    # 条件带上 `label`（**JS 真值**语义）：该字段已经在 DTO 那一层归一化过
    # （空/全空白 → 没有），所以这里为假的只剩"没给"。
    if label:
        body["label"] = label
    return body
