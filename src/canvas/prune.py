"""写盘前的裁剪。

Why: 有 assetId 的节点，prompt / model / params / 参考图 id 的持久归属是
资产行的 metadata，node.data 只是投影缓存。不剥掉就会出现"同一提示词存
两份、改了一份没改另一份"。

本文件的关键判据都按 JS 的值语义实现，三处最容易写错的是：

- **`typeof` 与 `isinstance(..., dict)` 不是同一个问题**：
  `typeof [] === "object"` 为真，`isinstance([], dict)` 为假。守卫只问前者时
  数组也算对象；判据窄一格就多删一个 `promptJson`、多删一个整块 `data`；
  见 `_is_object`。
- **`x.length > 0` 不是"是不是非空字符串"**：`["a"]` 与 `{length:1}`
  都算"有资产"，判据窄了该剥的投影键就留在盘上（剥离面见共享键表
  `asset_projected_data_keys.json`；`prompt` 等键已停剪，但
  "有没有资产"这个判据本身不变）；见 `_has_asset_id`。
- **JS 的 `Set` 按 SameValueZero、Python 的 `set` 按 `==`**：`false`
  与 `0` 在前者是两项、在后者一项；见 `same_value_zero_key`。

另有两处已知差异：`_with_pruned_data` 无法表达"JS 的 `undefined` 与 `null`
在 `item.data` 同位"那一格（经公开入口不可达）；`hiddenAssetIds` 不是数组时
JS 会抛、本实现把畸形值写回盘上（输入违反 schema，策略差异，不构成缺陷）。
"""

import json
from typing import Any

from .constants import (
    ASSET_PROJECTED_DATA_KEYS,
    DRAFT_PROTECTED_GENERATION_STATUSES,
    EDGE_DATA_KEEP_KEYS,
    ERROR_STATUSES,
    RETIRED_MULTI_IMAGE_DATA_KEYS,
    POPOVER_DRAFT_DATA_KEY,
    REDUNDANT_MIRROR_DATA_KEYS,
    TRANSIENT_DATA_KEYS,
)
from .models import CanvasEdge, CanvasFile, CanvasNode

from .value_semantics import (
    DECIMAL_LITERAL_RE,
    UNDEFINED,
    _is_object,
    is_truthy,
    member,
    optional_member,
    same_value_zero_key,
    trim_text,
)


# 写盘时一律剥掉的 data 键（不论有没有 assetId）。
_ALWAYS_STRIPPED: frozenset[str] = frozenset(
    TRANSIENT_DATA_KEYS + RETIRED_MULTI_IMAGE_DATA_KEYS + REDUNDANT_MIRROR_DATA_KEYS
)

_ASSET_PROJECTED: frozenset[str] = frozenset(ASSET_PROJECTED_DATA_KEYS)

# Why 这三键在 error 状态下**豁免**：节点生成失败时，它们是
# 唯一能指回那次云端调用记录（trace / task / provider task）的线索。剥掉之后
# 用户看到的就是一个失败的节点，而"那次到底发生了什么"再也查不到——排障的口
# 被自己堵上。所以豁免只对 error 状态生效，成功状态下照剥不误。
_ERROR_STATE_EXEMPT_KEYS: frozenset[str] = frozenset(
    {"cloudTraceId", "cloudTaskId", "providerTaskId"}
)

# 什么算"错误状态"——`ERROR_STATUSES` 的三态。
_ERROR_STATUSES: frozenset[str] = frozenset(ERROR_STATUSES)

# 草稿条目里承载提示词的两个键。裁掉它们 = 这条草稿的知识只剩"还脏着"。
_DRAFT_PROMPT_KEYS: tuple[str, ...] = ("prompt", "promptJson")

# 富文本 JSON 里允许出现的块类型——其余一律视为"有富内容"。
_PLAIN_BLOCK_TYPES: frozenset[str] = frozenset({"doc", "paragraph"})


def _gt_zero(value: Any) -> bool:
    """JS 的 `value > 0`——左侧先过 ToNumber（判据形如 `node.assetId.length > 0`）。

    只服务 `_has_asset_id` 一格：`assetId.length` 是字符串/布尔时 JS 会强转，
    `"3" > 0` 为真、`"abc" > 0` 为假（NaN）、`true > 0` 为真、`null > 0` 为假。

    ⚠️ **两处已知的实现边界**（都是三重畸形的格子，真实数据到不了）：
    `length` 本身是数组/对象时 JS 走 ToPrimitive（跑过：`{length: [3]}` 为**真**，
    `{length: []}` / `{length: {}}` 为假），本实现一律回假；字符串只认十进制
    字面量（`Number("0x10")` 与 `Number("Infinity")` 在 JS 为正，这里回假）。
    """
    if isinstance(value, bool):
        # `Number(true)` = 1、`Number(false)` = 0。
        return value
    if isinstance(value, (int, float)):
        return value > 0
    if isinstance(value, str):
        text = trim_text(value)  # ToNumber 先跳 StrWhiteSpace
        if text == "":
            return False  # `Number("")` = 0
        if DECIMAL_LITERAL_RE.fullmatch(text) is None:
            return False  # NaN
        return float(text) > 0
    return False  # `null` / `undefined` → 0；数组与对象见上面已知的边界


def _has_asset_id(value: Any) -> bool:
    """`value != null && value.length > 0`——JS 判"这个节点有没有资产"的判据。

    Why **不能**写成 `isinstance(value, str) and value != ""`：那个写法问的是
    "是不是非空字符串"，JS 问的是"不是 null、且有个正数的 `length`"。差在
    `["a"]`（`.length` 是 1）与 `{length: 1}` 上——两者都算"有资产"，
    判据窄一格，本该剥的投影键就留在盘上。

    ★ 即便剥的集合已收窄，这里仍用这个宽判据：剥的集合只剩「本版确有权威存储
    或零消费者」的键（共享键表 `asset_projected_data_keys.json`）；`prompt` /
    `model_id` / `params` / 参考素材桶已停剪，不再靠"资产行有副本"这个前提。
    这条判据本身的价值是把"有资产"这件事判准（隐藏集、`_ASSET_PROJECTED`
    那一圈都靠它），与具体哪些键被剥是两件事。

    ⚠️ 与 `reconcile_hidden_asset_ids` 里那一处**不是同一个判据**：那边是
    `typeof node.assetId === "string" && node.assetId.length > 0`（只认字符串，
    `assetId: ["a"]` 在那处不算可见）。两处判据有意不同，别顺手统一。
    """
    if value is None:
        return False
    if isinstance(value, (str, list)):
        # `"".length` 与 `[].length` 是 0；非空串的码元数只用来判"大于 0"，
        # 所以不必走 utf16_length（星平面字符在"是不是 0"上没有分叉）。
        return len(value) > 0
    if isinstance(value, dict):
        return "length" in value and _gt_zero(value["length"])
    return False  # 数字 / 布尔没有 `.length`（`(5).length` 是 undefined）


def _require_array(value: Any, *, what: str) -> list[Any]:
    """这个位置**直接 `.map(...)`**——不是数组就抛，整次保存失败。

    Why 显式抛而不是 `x or []`：`edges` 的处理是
    `(reconciled.edges ?? []).map(...)`——`??` **只挡 null 与 undefined**，
    `0` / `false` / `""` 都过得去并交到 `.map` 上抛 TypeError。写成 `x or []`
    会把这三个假值静默吞成空数组，**把不该写出的画布写到盘上**——
    这是 `??` 被写成 `or` 的典型样本。`nodes` 那一处连 `??` 都没有
    （`reconciled.nodes.map`），所以 `null` / 缺键在那一格**也**抛。
    （跑过：`edges: 0/false/""/"ab"/{}/5` 与 `nodes: null/0/false/""/"ab"/{}` 全抛，
    而 `edges: null` 与 `edges: [[]]`、`nodes: [[]]` 不抛。）
    """
    if not isinstance(value, list):
        raise TypeError(f"{what} 不是数组（{type(value).__name__}）——这一格会抛")
    return value


def _analyze_prompt_json(prompt_json: str) -> tuple[str, bool] | None:
    """把 promptJson 解析成 (纯文本, 有没有富内容)；解析不出来返回 None。

    Why 要这个分析：草稿同时存着 prompt（纯文本）和
    promptJson（富文本）。当 promptJson 里**没有任何富内容**、且它的纯文本部分
    与 prompt 完全一致时，promptJson 就是纯冗余——留两份迟早精神分裂，删掉它
    只留 prompt。有富内容（加粗、链接、非段落块…）则不能删，那是真信息。
    """
    try:
        doc = json.loads(prompt_json)
    except (ValueError, TypeError):
        return None
    # Why 判据是"是不是 JS 对象"而不是 `isinstance(doc, dict)`：
    # `!doc || typeof doc !== "object"` 里**数组过得去**——而块遍历只被调用
    # 一次、收到的是**数组本身**（不是它的元素）：数组没有 `.content`，于是当场
    # 返回，元素一个都没进去 → `{text: "", hasRichContent: false}`。
    # 已核对 `"[]"`、`'[{"type":"heading"}]'`、`"[null]"`、`"[1]"` 四种，全是这个形状。
    # 照 `isinstance(doc, dict)` 写会回 None——**返回形状**不同。
    if not _is_object(doc):
        return None

    blocks: list[str] = []
    has_rich_content = False

    def walk_inline(nodes: Any) -> str:
        nonlocal has_rich_content
        out = ""
        if not isinstance(nodes, list):
            return out
        for node in nodes:
            # Why 数组也过得去：守卫是 `!node || typeof node !== "object"`
            # ——`typeof [] === "object"`，于是接着判 `[].type !== "text"` 成立，
            # **置 hasRichContent 为真**。判据窄一格（`isinstance(node, dict)`）会把
            # 数组挡在外面，于是这一条 promptJson 被当纯冗余删掉——而它是富文本载荷
            # （方向是"多删一个键"）。非对象（字符串/数字/布尔/null）两处一致，
            # 都 `continue`。
            if not _is_object(node):
                continue
            if isinstance(node, dict) and node.get("type") == "text":
                text = node.get("text")
                if isinstance(text, str):
                    out += text
            else:
                has_rich_content = True
        return out

    def walk_blocks(node: Any) -> None:
        nonlocal has_rich_content
        if not _is_object(node):
            return
        # 数组走到这里时 `node.type` 是 undefined——不是字符串，所以既不置富内容，
        # 也没有 `.content` 可递归（`Array.isArray(undefined)` 为假）：什么都不发生。
        node_type = node.get("type") if isinstance(node, dict) else None
        if isinstance(node_type, str) and node_type not in _PLAIN_BLOCK_TYPES:
            has_rich_content = True
        content = node.get("content") if isinstance(node, dict) else None
        if not isinstance(content, list):
            return
        if node_type == "doc":
            for child in content:
                walk_blocks(child)
        else:
            blocks.append(walk_inline(content))

    walk_blocks(doc)
    return ("\n".join(blocks), has_rich_content)


def _prune_popover_draft_entry(draft_value: Any, node_prompt: str | None) -> tuple[Any, bool]:
    """裁一条草稿，返回 (留下的条目 或 None, 有没有改动)。"""
    draft_prompt = (
        draft_value.get("prompt")
        if isinstance(draft_value, dict) and isinstance(draft_value.get("prompt"), str)
        else None
    )
    if draft_prompt is None or trim_text(draft_prompt) == "":
        # 草稿自己没有有效提示词（判据形如 `draftPrompt.trim().length === 0`）。
        # 只有还"脏着"的才值得留一个空壳（用户改了一半就切走，下次回来得知道这里动过）；
        # 干净的整条丢。判空必须用 `trim_text`：`"\ufeff"` 按 trim 语义算"没有提示词"、`strip()` 算有。
        if isinstance(draft_value, dict) and draft_value.get("dirty") is True:
            entry = {k: v for k, v in draft_value.items() if k not in _DRAFT_PROMPT_KEYS}
            return (entry, True)
        return (None, True)

    if node_prompt is not None and draft_prompt == node_prompt:
        # 草稿跟节点的提示词完全一致 —— 没有新信息。
        return (None, True)

    if isinstance(draft_value, dict):
        prompt_json = draft_value.get("promptJson")
        if isinstance(prompt_json, str):
            analyzed = _analyze_prompt_json(prompt_json)
            if analyzed is not None and not analyzed[1] and analyzed[0] == draft_prompt:
                entry = {k: v for k, v in draft_value.items() if k != "promptJson"}
                return (entry, True)

    return (draft_value, False)


def _prune_popover_draft_map(
    source: dict[str, Any], node_prompt: str | None, *, hidden: bool
) -> tuple[Any, bool]:
    """裁整个草稿区，返回 (留下的 map 或 None, 有没有改动)。"""
    raw_draft = source.get(POPOVER_DRAFT_DATA_KEY)
    if isinstance(raw_draft, dict):
        draft_items: list[tuple[str, Any]] = list(raw_draft.items())
    elif isinstance(raw_draft, list):
        # Why 数组也要进这一支：守卫是 `rawDraft && typeof rawDraft === "object"`
        # ——数组过得去，而 `Object.entries(["x"])` 给出的是**下标键** `[["0","x"]]`。
        # 那条草稿既没 `prompt` 也不 `dirty` → 整块 `popoverDraft` 被删（跑过：
        # `{popoverDraft:["x"],keep:1}` → `{keep:1}`；端到端也一样）。照
        # `isinstance(raw_draft, dict)` 写会原样返回——**少删一个键**。
        # 反过来，元素是**有 prompt 的条目**时两边都不动（真跑：`[{prompt:"x"}]` 原样），
        # 因为它走的是"条目原样、changed 为假 → mutated 为假"那一支。
        draft_items = [(str(index), value) for index, value in enumerate(raw_draft)]
    else:
        return (raw_draft, False)

    status = source.get("status")
    protect = isinstance(status, str) and status in DRAFT_PROTECTED_GENERATION_STATUSES
    if hidden and not protect:
        # 节点被藏起来了、又不在生成中 —— 草稿没有存在的意义。
        return (None, True)

    effective_prompt = None if protect else (
        source.get("prompt") if isinstance(source.get("prompt"), str) else None
    )
    next_draft: dict[str, Any] = {}
    mutated = False
    for draft_key, draft_value in draft_items:
        entry, changed = _prune_popover_draft_entry(draft_value, effective_prompt)
        if entry is None:
            mutated = True
            continue
        if changed:
            mutated = True
        next_draft[draft_key] = entry
    if not mutated:
        return (raw_draft, False)
    return (next_draft if next_draft else None, True)


def _prune_node_data(
    data: Any, *, has_asset_id: bool, hidden: bool
) -> Any:
    """裁一个节点的 data。返回 None 表示**整个 data 键应当消失**。

    Why 返回 None 而不是空 dict：剥空之后要检查还有没有自有键，
    一个都找不到就应表达 `void 0`——落盘的是"没有 data 这个键"，
    不是 `"data": {}`。两者在"字段缺失 ≠ 值为 null"的约定下不是一回事。
    """
    if isinstance(data, list):
        # Why 数组原样返回：`typeof [] === "object"` 过得了守卫，而数组身上
        # 没有一张键表里的键、也没有 `popoverDraft`，于是一路走到"检查自有键"
        # 那一步——**下标键是自有键** → 返回数组本身（跑过：`[1,2]` 原样、身份不变）。
        # 空数组没有任何自有键 → `void 0`（回 None）。照 `isinstance(data, dict)` 写
        # 会一律回 None，调用方就把 `data` 键删掉——**多删一格**。
        return data if data else None
    if not isinstance(data, dict):
        # 非对象（null / 字符串 / 数字 / 布尔）一律丢掉。
        return None

    # Why 惰性复制：一个字都没删时返回的应当是**原对象本身**，
    # 调用方靠 `is` 判"这份没变"，进而决定整张画布要不要重新构造。
    copy: dict[str, Any] | None = None

    def ensure_copy() -> dict[str, Any]:
        nonlocal copy
        if copy is None:
            copy = dict(data)
        return copy

    for key in _ALWAYS_STRIPPED:
        if key in data:
            ensure_copy().pop(key, None)

    if has_asset_id:
        is_error_state = data.get("status") in _ERROR_STATUSES
        for key in _ASSET_PROJECTED:
            if is_error_state and key in _ERROR_STATE_EXEMPT_KEYS:
                continue
            if key in data:
                ensure_copy().pop(key, None)

    draft, draft_changed = _prune_popover_draft_map(
        data,
        data.get("prompt") if isinstance(data.get("prompt"), str) else None,
        hidden=hidden,
    )
    if draft_changed:
        if draft is None:
            ensure_copy().pop(POPOVER_DRAFT_DATA_KEY, None)
        else:
            ensure_copy()[POPOVER_DRAFT_DATA_KEY] = draft

    result = copy if copy is not None else data
    return result if result else None


def _prune_edge_data(data: Any) -> dict[str, Any] | None:
    """裁一条边的 data：只留 EDGE_DATA_KEEP_KEYS。

    Why 判据是"键存在"而不是"值非空"：判据形如 `if (val !== void 0)`——**`null` 也算存在**，
    `{"time": null}` 会原样留下。把 null 当缺失会把一份真实的边数据改成另一份。

    数组那一格不用单开一支（与节点侧 `_prune_node_data` 不同）：它是从 `source[key]`
    取键的，而 `["time"]` 的下标键不叫 `time` → 一个键都留不下 → `void 0`，与这里回
    None 同义（跑过：`[1,2]` 那一格两边都是"没有"）。
    """
    if not isinstance(data, dict):
        return None
    kept: dict[str, Any] = {}
    for key in EDGE_DATA_KEEP_KEYS:
        if key in data:
            kept[key] = data[key]
    return kept if kept else None


def _with_pruned_data(item: Any, pruned: dict[str, Any] | None) -> Any:
    """把裁剪结果装回条目。None = 删掉 data 键。

    ⚠️ **一处表达不了的差异**（未修）：判据第一步是 `pruned === item.data`，
    JS 分 `undefined` 与 `null` 两个值——`item.data` 是 `null` 而 `pruned` 是
    `void 0` 时那**不成立**，于是走删键那一支；Python 只有一个 `None`，`None is None`
    为真，会走"同一引用"那一支原样返回。要修得为 `void 0` 引入显式哨兵。
    **经公开入口不可达**：`prune_canvas_file_for_persist` 里 `data` 为 `null` 的
    节点/边在 `is_truthy` 那一步就整条跳过了，本函数根本不会被调到。要复现这一格
    只能直接调它，已有用例钉住。
    """
    if pruned is item.get("data"):
        return item
    if pruned is None:
        return {k: v for k, v in item.items() if k != "data"}
    return {**item, "data": pruned}


def reconcile_hidden_asset_ids(canvas: CanvasFile) -> CanvasFile:
    """把"已经回到画布上的资产"从 hiddenAssetIds 里摘掉。

    Why 必须排在节点裁剪**之前**：它要看 `node.data.assetId`，而这个键随后就会被
    节点裁剪剥掉。顺序反了就永远读不到它，隐藏集也就永远清不干净。

    Why 滤空之后是**删键**：留一个 `[]` 与"没有这个字段"在读者眼里不同——前者是
    "这里有过隐藏、现在清空了"，后者是"从来没有过"。

    ⚠️ 这一处的资产判据是 `typeof node.assetId === "string" && node.assetId.length > 0`
    （**只认字符串**），与 `prune_canvas_file_for_persist` 的
    `node.assetId != null && node.assetId.length > 0` **不是同一个判据**，
    别顺手统一：`assetId: ["a"]` 在那一处算"有资产"，在这一处
    不算（已核对）。
    """
    hidden = canvas.get("hiddenAssetIds")
    if not isinstance(hidden, list) or not hidden:
        # ⚠️ **一处已知的策略差异**：JS 的哨兵是
        # `if (!hidden || hidden.length === 0)`——`{}` 与 `5` 不是假值、`.length`
        # 又是 undefined（不 `=== 0`），`"abc"` 的 `.length` 是 3，三者都过得去，
        # 随后在 `hidden.filter` 上抛 TypeError，**整次保存失败**；本实现静默原样返回，
        # 把畸形值写回盘上。输入本来就违反 schema，**不构成缺陷**，记录备查。
        return canvas

    visible: set[tuple[str, Any]] = set()
    for node in canvas["nodes"]:
        asset_id = member(node, "assetId")
        if isinstance(asset_id, str) and asset_id != "":
            visible.add(same_value_zero_key(asset_id))
        data_asset_id = optional_member(member(node, "data"), "assetId")
        if isinstance(data_asset_id, str) and data_asset_id != "":
            visible.add(same_value_zero_key(data_asset_id))
        # Why 缺 id 时取的是哨兵而不是 None：JS 这一行加进去的是
        # `node.id`，缺键时是 `undefined`——而 `hiddenAssetIds: [null]` **命中不了**
        # `undefined`（跑过：原样返回；`id: null` + `[null]` 才会命中）。
        # 两者都翻成 Python 的 None 会让缺 id 的节点被 `[null]` 清掉。
        visible.add(same_value_zero_key(member(node, "id", absent=UNDEFINED)))

    # Why 走 `same_value_zero_key` 而不是 `value in visible`：见那个函数的 Why——
    # JS 的 `Set` 里 `false` 与 `0` 是两项，Python 的 `set` 里是一项。
    next_hidden = [
        value for value in hidden if same_value_zero_key(value) not in visible
    ]
    if len(next_hidden) == len(hidden):
        return canvas
    if not next_hidden:
        return {k: v for k, v in canvas.items() if k != "hiddenAssetIds"}
    return {**canvas, "hiddenAssetIds": next_hidden}


def prune_canvas_file_for_persist(canvas: CanvasFile) -> CanvasFile:
    """返回裁剪后的画布；**没有任何改动时返回入参本身**。

    Why 保留"没变就返回原对象"：调用方（哈希去重那条路）靠它判"这次保存要不要
    碰磁盘"。每次都造一份新对象虽然内容相同，但会让"变没变"这个判断失去依据。
    """
    reconciled = reconcile_hidden_asset_ids(canvas)
    changed = reconciled is not canvas

    nodes: list[CanvasNode] = []
    # `reconciled.nodes.map(...)`——**没有 `??` 兜底**，所以 null / 缺键在这一格
    # 也抛（真跑：TypeError）。数组元素由 `member` 容忍（字符串 / 数字 / 布尔 /
    # 数组节点都原样带过，见下）。
    for node in _require_array(reconciled.get("nodes"), what="nodes"):
        # Why is_truthy 而不是 not：见 is_truthy 的 Why（空数组/空对象在 JS 里是真）。
        # Why `member` 而不是 `node.get`：字符串节点的 `"x".data` 在 JS 里是
        # undefined（→ 整条跳过、原样落盘），照 `node.get` 写会 AttributeError。
        data = member(node, "data")
        if not is_truthy(data):
            nodes.append(node)
            continue
        # Why `_has_asset_id` 而不是"是不是非空字符串"：见那个函数的 Why。
        pruned = _prune_node_data(
            data,
            has_asset_id=_has_asset_id(member(node, "assetId")),
            hidden=optional_member(member(node, "meta"), "hidden") is True,
        )
        next_node = _with_pruned_data(node, pruned)
        if next_node is not node:
            changed = True
        nodes.append(next_node)

    raw_edges = reconciled.get("edges")
    # `(reconciled.edges ?? []).map(...)`——`??` **只挡 null 与 undefined**：
    # `0` / `false` / `""` 过得去并在 `.map` 上抛（真跑：三者都 TypeError）。见 `_require_array`。
    edge_source = [] if raw_edges is None else _require_array(raw_edges, what="edges")
    edges: list[CanvasEdge] = []
    for edge in edge_source:
        data = member(edge, "data")
        if not is_truthy(data):
            edges.append(edge)
            continue
        next_edge = _with_pruned_data(edge, _prune_edge_data(data))
        if next_edge is not edge:
            changed = True
        edges.append(next_edge)

    if not changed:
        return canvas
    return {**reconciled, "nodes": nodes, "edges": edges}


def collect_ids(canvas: CanvasFile) -> tuple[set[str], set[str]]:
    """取节点 id 集合与边 id 集合（供删除举证比对使用）。"""
    return (
        {n["id"] for n in canvas["nodes"]},
        {e["id"] for e in canvas["edges"]},
    )
