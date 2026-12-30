"""`POST api/canvas` 的写前归一化链：别名修复 + 第二道闸的授权来路。

本模块的入口与职责：

| 函数 | 职责 |
|---|---|
| `find_aliased_origin_nodes` | 找出"多个非克隆节点共用一个 `assetId`"的桶 |
| `repair_aliased_origin_nodes` | 给桶里的重复节点打 `meta.cloneOf` |
| `assert_alias_repair_applied` | 写盘前检查修复是否漏跑，漏跑就打 error |
| `renderer_reconciliation_intent` | 为网关自己归一化掉的 id 出具删除举证 |
| `merge_system_mutation_intent` | 合并调用方、冷加载、归一化三路删除意图 |

这些函数由画布保存路径调用；第二道闸读它们的输出决定"这次删除是否有授权"。

## 这一模块只做两件事，方向必须记牢

**① 别名修复 = 打标，不是删节点。** "多个**非 clone** 节点共用一个 `assetId`" 是病态形状：
渲染端按 assetId 建资产索引，一对别名**塌成一条**，重建时静默少一个
节点。事故形态：盘上 144 个、重建 143 个，之后每次保存都被
拒。修法是把除 origin 外的每一个打上 `meta.cloneOf = <origin id>`，
收敛到渲染端认识的"origin + clone"形状——**不打标就落盘 = 静默丢节点**。
修复**不删节点、不重排**，只补一个生产者忘了写的判别位。

**② 那两个 intent 函数是把 id「加进」授权集，不是「减」出来。**
第二道闸取的是并集：渲染端已经认领的删除 ∪ 系统变更意图声明的删除。

并集的两路：

1. 渲染端删除意图：仅当这次保存来自渲染端、且删除操作 id 有效时，取 `deletionIntent.removedNodeIds`。
2. 系统变更意图：仅当系统操作 id 有效时，取
   `systemMutationIntent.removedNodeIds`。
任一路缺失都只会让授权集变小，不会变大。

所以缺了这两路 → 合法写入被**误拒**（fail-closed），不会是"放走了本该拦的删除"。
反过来，把它们接到**我们并没有真正做过**的归一化步骤上，就是拿授权去盖自己的丢数据。
接线时必须保证：意图里列出的删除，确实是这一步归一化真正做过的删除。

## 谁在什么时候调它（顺序，别改）

```
保存请求（`POST api/canvas`）
  └ 先算 renderer_reconciliation_intent
      └ 进入写盘流程
          ├ 归一化 / 裁剪
          ├ repair_aliased_origin_nodes(...)          ← 必须在 hash 之前
          ├ 算 normalized_removed_*（裁剪删掉的 id）
          ├ merge_system_mutation_intent(requested, cold_load, normalized_removed_*)
          └ 写盘（`systemMutationIntent` 一并落盘）
                └ assert_alias_repair_applied(canvas, state=...)   ← 漏斗第一句
```

`repair_aliased_origin_nodes` 那条"必须在 hash 之前"不是洁癖：修在 hash 之后，
`lastPersistedHash` 描述的就是**没修过的字节**，下一次完全一致的自动保存会被
`skipWrite` 跳过，内存缓存又回滚成坏形状——hash / cache / disk 三态发散。
"""

from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, field
import hashlib
import logging
from typing import Any, Final
import uuid

from .protocol import is_clone_node
from .value_semantics import is_truthy

logger = logging.getLogger(__name__)

# 文字节点（`_TEXT_NODE_TYPE`）的 assetId **永不共享**：
# `validate` 不管有没有 `cloneOf` 都拒。
_TEXT_NODE_TYPE: Final = "text"

# `meta.hidden`——选 origin 时要避开它：隐藏节点归入渲染端的独立节点集合，
# 当不了资产的主节点。
_HIDDEN_META_KEY: Final = "hidden"

# 调用方没传 `source` 时回 `"renderer"`：日志与遥测的默认值。
_DEFAULT_SOURCE: Final = "renderer"

# `merge_system_mutation_intent` 合成的默认理由。
# ⚠️ 它**不在** `HIGH_BLAST_SYSTEM_REASON_ALLOWLIST` 里，而且这是**有意的**：
# 归一化自己的删除不该免掉大删的二次确认（清单只有一个使用点）。
_DEFAULT_SYSTEM_MUTATION_REASON: Final = "storage-migration"

# `renderer_reconciliation_intent` 合成的理由。同样不在那张清单里。
_RENDERER_RECONCILIATION_REASON: Final = "renderer-reconciliation"

# 遥测里资产 id 的哈希前缀长度：sha256 十六进制摘要取前 12 位——
# 遥测不带原始资产 id。
_ASSET_ID_HASH_LENGTH: Final = 12

# 生成 v4 随机 UUID。
def _new_operation_id() -> str:
    return str(uuid.uuid4())


# "这个键**不在**"的哨兵——它与 `None`（JSON 的 `null`）是**两个值**。
# Why 非分不可：本模块读的是 `node.id`（缺键 → `undefined`）与 `dup.id`，
# 而 JS 的 Map 把 `undefined` 与 `null` 当**两个不同的键**；`Array.prototype.sort()`
# 也把 `undefined` 单独挪到末尾、不参与字符串比较。合成一个 `None` 会让
# "缺 id" 与 "id 是 null" 这两格串味。
_MISSING: Final = object()


def _node_id(node: Any) -> Any:
    """节点的 id：缺键回 `_MISSING`，显式 `null` 回 `None`。

    非对象也回 `_MISSING`——字符串条节点取 `.id` 得到 `undefined`，与"缺 id"在
    `===` / Map 键这两处**行为相同**（按 id 查找时，字符串条节点会与
    "id 为 undefined"的那一条匹配）。
    """
    if not isinstance(node, dict):
        return _MISSING
    return node["id"] if "id" in node else _MISSING


@dataclass
class AliasReportState:
    """别名上报的**实例级**状态。

    Why 要显式传而不是模块级全局：这两个字段的语义是"**这个写者**报过没有"。
    做成全局，新建的写者就会拿别人的记忆决定要不要打日志——第二次真的发生时是哑的。

    `reported_aliased_asset_keys` 用 `dict[str, None]` 而不是 `set[str]`：JS 的 Set
    **保持插入序**。有序才让"上报了哪些 key"可复核
    （键本身是拼出来的字符串，见 `_alias_key`）。
    """

    reported_aliased_asset_keys: dict[str, None] = field(default_factory=dict)
    unrepaired_alias_write_reported: bool = False


# ── 容器读取 ────────────────────────────────────────────────────
# Why 每个入口都自己判一遍形状：入站是 `json.loads` 的原样 dict，画布形状由第一道闸
# 的 schema 校验兜住（`id` 为非空字符串、`meta` 为对象）。抛 KeyError / TypeError 会把
# 一次本该 409 的拒绝变成 500——`shrink_guard` 的模块 docstring 已经为同一件事立过
# 规矩。


def _nodes_of(canvas: Any) -> list[Any]:
    """容器不是数组时回空列表——**行为等价**，不是降级。

    每个入口都先做这一层归一化：画布不是对象、`nodes` 缺失或不是数组，
    都按"没有节点"处理，而不是报错。
    """
    if not isinstance(canvas, dict):
        return []
    entries = canvas.get("nodes")
    return entries if isinstance(entries, list) else []


def _readable_entries(canvas: Any, field_name: str) -> list[Any] | None:
    """读一个必须存在的数组容器；读不出来回 `None`（**不是空数组**）。

    Why 与 `_nodes_of` 分开：这条路径**没有** `Array.isArray` 兜底，
    容器坏了必须当场报错，不能静默当成空。
    我们把"读不出来"与"是空的"分开，因为对认领删除来说两者的含义正好相反：
    当成空数组 = "next 里什么都没有" = 把 `current` 里每一个被提交过的 id 都认领成
    "网关自己删的"。那是 fail-open，方向反了。
    """
    if not isinstance(canvas, dict):
        return None
    entries = canvas.get(field_name)
    if not isinstance(entries, list):
        return None
    return entries


def _id_set(entries: Sequence[Any]) -> set[Any] | None:
    """条目里的 id 集合；出现**不可哈希**的 id（数组 / 对象）时回 `None`。

    Why 不跳过那一条：`id` 不可哈希本身就是"这不是一份合法画布"的信号。跳过它要么
    让后面的 `in` 抛 TypeError（409 变 500），要么把这条当成"已经消失"而**多认领**
    一份删除授权。拿不准就不认领——回 `None`，调用方放弃这份意图，让第二道闸照原样判。
    """
    ids: set[Any] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            # `null` 条节点取 `id` 会抛 TypeError；这里跳过（那条路径上第一道闸会拒）。
            continue
        try:
            ids.add(entry.get("id"))
        except TypeError:
            return None
    return ids


def _optional_id_set(raw: dict[str, Any], key: str) -> set[str] | None:
    """可选 id 数组：缺键 / null → 空集；不是"字符串数组"→ `None`（整条作废）。

    Why 与 `_optional_id_list`（shrink_guard）同口径：这里读的是**渲染端已经认领过**
    的 id，它被当成"这些不用我再认领"。形状读不出来时若退化成空集，等于把渲染端认领
    过的那些**又认领一遍**——授权面变大，方向是 fail-open。
    """
    if key not in raw:
        return set()
    value = raw[key]
    if value is None:
        return set()
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        return None
    return set(value)


def _read_intent_source(raw: Any, label: str) -> dict[str, Any] | None:
    """`requested` / `coldLoad` 那两路内部写者意图：读不出形状就**丢掉这一路**。

    Why 丢掉而不是整份放弃：两路是并集关系，坏的那一路不采信、
    好的那一路照收，得到的授权集只会更小（fail-closed），不会更大。

    Why 要求 `removedNodeIds` 的元素是字符串：第二道闸自己就这么验
    （`shrink_guard._common_evidence_shape`，对象是 `SystemMutationIntent`），
    所以这一格**不新增**拒绝面——两边同口径才不会出现"归一化收下、闸口丢弃"的分叉。
    """
    if raw is None:
        return None
    if not isinstance(raw, dict):
        logger.warning(
            "canvas systemMutationIntent source %s discarded: not an object but %r", label, raw
        )
        return None
    for key in ("removedNodeIds", "removedEdgeIds"):
        if key not in raw:
            continue
        value = raw[key]
        if value is None:
            continue
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            logger.warning(
                "canvas systemMutationIntent source %s discarded: %s is neither absent nor "
                "an array of strings but %r",
                label,
                key,
                value,
            )
            return None
    return raw


def _ordered_union(first: Iterable[Any], second: Iterable[Any]) -> list[Any]:
    """两路 id 的去重并集，保**首次出现序**。

    Why 不可哈希的 id 跳过并记一条 warning：`Set` 收得下数组/对象（按引用），Python 的
    dict 键收不下，会抛 TypeError——一次本该 409 的拒绝变成 500。跳过是往**小**里算授权
    （fail-closed），但**不许静默**：那意味着"这份图里有个 id 不是 id"，得留下痕迹。
    """
    seen: dict[Any, None] = {}
    for value in (*first, *second):
        try:
            seen[value] = None
        except TypeError:
            logger.warning(
                "canvas systemMutationIntent: skipping a non-hashable id %r while unioning "
                "removed ids",
                value,
            )
    return list(seen)


def _coalesce(*values: Any) -> Any:
    """只挡 `null` / `undefined`，**不挡 `""` 与 `0`**。

    Why 不能用 `or`：`or` 会把 `reason: ""`（空串是合法理由）吞掉换成默认值。
    缺键与显式 null 在这里同义（都是 nullish），所以 `.get()` 的合并是安全的
    ——这是"缺失 ≠ null"那条规矩少有的**无害**格子（对照组见
    `shrink_guard._optional_id_list` 的 Why）。
    """
    for value in values:
        if value is not None:
            return value
    return None


# ── ① 别名修复 ──────────────────────────────────────────────────


def find_aliased_origin_nodes(canvas: Any) -> list[tuple[str, list[Any]]]:
    """`assetId -> 认领它的【非克隆】节点`，只回**被一个以上**认领的那些。

    返回的节点是**入站数组里的同一批对象**（引用相等）——`repair` 靠 `is` 认 origin。
    条目顺序 = assetId **首次出现**的顺序（Python dict 保插入序）。
    """
    nodes = _nodes_of(canvas)
    if len(nodes) == 0:
        return []
    buckets: dict[str, list[Any]] = {}
    for node in nodes:
        if not isinstance(node, dict):
            # `null` 条节点取 `assetId` 会抛 TypeError；对字符串等标量则取到 undefined。
            # 这里一律跳过——那两种形状第一道闸都会拒。
            continue
        asset_id = node.get("assetId")
        # `typeof assetId !== "string" || assetId.length === 0`：类型与空串**都**要挡。
        if not isinstance(asset_id, str) or asset_id == "":
            continue
        # `node.meta?.cloneOf != null`：宽松相等，只排除 null / undefined——
        # 所以 `cloneOf: ""` / `0` 也算克隆（判据与 `protocol.is_clone_node` 同一份）。
        if is_clone_node(node):
            continue
        buckets.setdefault(asset_id, []).append(node)
    return [(asset_id, dup) for asset_id, dup in buckets.items() if len(dup) > 1]


def _taggable(dup_nodes: Sequence[Any]) -> bool:
    """桶里是否每个节点都不是 text 类型。

    只要桶里**有一个** text 节点就整体不打标——因为 `validate` 见共享的 Text assetId
    一律拒（不管有没有 cloneOf）。打了标只会让这条诊断**从下一次开始变哑**
    （桶里只剩一个非克隆节点）：坏事照样发生，却不再可见。
    """
    return all(node.get("type") != _TEXT_NODE_TYPE for node in dup_nodes)


def _elect_origin(dup_nodes: Sequence[Any]) -> Any:
    """选第一个 `meta.hidden !== true` 的节点，没有就取第一个。

    Why 优先**可见**节点：组内子图在盘上是带 `meta.hidden` 的真节点，渲染端的
    资产索引只收可见节点，隐藏的一律归入独立节点集合、**不进资产索引**。
    选隐藏节点当 origin，这个资产就没有可见的主节点了——可见项过滤会把
    整项丢掉。

    Why `is not True` 而不是真值：严格判 `!== true`。`hidden: 1` / `"true"` 都
    **不算隐藏**；写成真值判断会把它们当成隐藏，origin 选错一个节点。
    """
    for node in dup_nodes:
        meta = node.get("meta")
        hidden = meta.get(_HIDDEN_META_KEY) if isinstance(meta, dict) else None
        if hidden is not True:
            return node
    return dup_nodes[0]


def _js_sort_text(value: Any) -> str:
    """`String(v)` 的近似——**只保证 id 的真实取值域（字符串）**。

    `Array.prototype.sort()` 的默认比较是"先 `String(v)`，再比 UTF-16 码元"。
    非字符串 id 只出现在第一道闸会拒的形状上（`id` 为非空字符串），
    所以那些格子的排序结果**不可观察**；这里给一个近似，不声称与 `String(v)` 逐位相同
    （已知不同的一格：`String(1e21)` 是 `"1e+21"`，Python `str(1e21)` 也是——但
    `-0.0` 这类就会分叉：`String(-0)` 是 `"0"`）。
    """
    if isinstance(value, str):
        return value
    if value is True:
        return "true"
    if value is False:
        return "false"
    if value is None:
        return "null"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        return ",".join("" if item is None else _js_sort_text(item) for item in value)
    return "[object Object]"


def _alias_key(asset_id: str, node_ids: Sequence[Any]) -> str:
    """别名键：`assetId|排序后的 id 列表`，用逗号连接。

    Why 排序：同一个 (assetId, 节点集合) 在两次保存里顺序可能不同，键必须只看集合。
    Why `undefined`（缺 id）排最后：JS 的默认排序**先**把 undefined 挪到末尾、
    不拿它调 `String()`（`["b", undefined, "a"].sort()` → `["a","b",undefined]`）。
    Python 直接 `sorted()` 在混合类型上抛 TypeError。

    ⚠️ 排序用的字符串与**拼进键**的字符串不是同一份：`join` 把 `undefined`/`null`
    都渲染成空串（`["a", null].join(",")` → `"a,"`），而排序时 `null` 走的是
    `String(null)` = `"null"`。两个渲染在这里分开写，别合并。
    """
    def rank(node_id: Any) -> tuple[int, str, str]:
        if node_id is _MISSING:
            return (1, "", "")  # undefined：排最后，拼成空串
        return (0, _js_sort_text(node_id), "" if node_id is None else _js_sort_text(node_id))

    ranked = sorted((rank(node_id) for node_id in node_ids), key=lambda item: (item[0], _utf16_key(item[1])))
    return f"{asset_id}|{','.join(join_text for _, _, join_text in ranked)}"


def _utf16_key(text: str) -> bytes:
    """字符串的 UTF-16 码元序（JS 的 `<` 比的就是这个）。

    Why 不直接用 Python 的 `str` 排序：那是**码点**序。两者在 BMP 内相同，
    星平面字符才分叉（`"😀"` 的码元是 D83D DE00，介于 U+FFFF 之前）。
    影响面只有"键的先后"，而键只用来查重——但既然改一行就能对齐，就不要留这一格。
    """
    return text.encode("utf-16-be")


def aliased_asset_id_hash(asset_id: str) -> str:
    """资产 id 的 sha256 十六进制摘要取前 12 位。

    遥测**不许带原始资产 id**：id 只以哈希形式出站。
    前缀长度由 `_ASSET_ID_HASH_LENGTH` 统一持有。
    """
    return hashlib.sha256(asset_id.encode("utf-8")).hexdigest()[:_ASSET_ID_HASH_LENGTH]


def repair_aliased_origin_nodes(
    canvas: Any,
    *,
    state: AliasReportState,
    source: str | None = None,
    telemetry: Callable[[dict[str, Any]], None] | None = None,
) -> Any:
    """把"多个非克隆节点共用一个 assetId"打上 `meta.cloneOf`，返回**新画布**。

    **纯函数**：不打标的那条路回**入参本身**（`is` 相等），要打标时也只在被标的那几个
    节点上建新 dict。Why 不能就地改：`pruneCanvasFileForPersist` 会把不需要裁剪
    的节点**按引用**还回来，于是这张画布常与调用方的图、乃至与
    `previousCanvas`（=`cachedCanvas`）**共享节点对象**：就地改 `node.meta` 会改掉调用方
    的图，并污染 `guardDestructiveWrite` 用来比对的耐久基线。

    永不删节点、永不重排——只补一个判别位。
    """
    nodes = _nodes_of(canvas)
    if len(nodes) == 0:
        return canvas
    aliased = find_aliased_origin_nodes(canvas)
    if len(aliased) == 0:
        return canvas

    clone_of_by_node_id: dict[Any, Any] = {}
    for asset_id, dup_nodes in aliased:
        taggable = _taggable(dup_nodes)
        duplicates_tagged = 0
        if taggable:
            origin = _elect_origin(dup_nodes)
            for dup in dup_nodes:
                if dup is origin:  # 引用相等
                    continue
                clone_of_by_node_id[_node_id(dup)] = _node_id(origin)
                duplicates_tagged += 1
        node_ids = [_node_id(node) for node in dup_nodes]

        key = _alias_key(asset_id, node_ids)
        if key in state.reported_aliased_asset_keys:
            continue
        state.reported_aliased_asset_keys[key] = None
        resolved_source = source if source is not None else _DEFAULT_SOURCE
        logger.warning(
            "[canvas-alias] %d non-clone nodes share one assetId (source=%s); %s",
            len(node_ids),
            resolved_source,
            (
                f"tagged {duplicates_tagged} duplicate(s) with meta.cloneOf=<origin> so the "
                "renderer rebuild materializes all of them"
                if taggable
                else "left untagged (Text assets may never be shared); the save will be "
                "rejected and the last-good canvas preserved"
            ),
        )
        if telemetry is not None:
            telemetry(
                {
                    "event": "canvas_aliased_origin_nodes",
                    "severity": "warn",
                    "errorKind": "duplicate_origin_asset_id",
                    "attrs": {
                        "source": resolved_source,
                        "nodeCount": len(node_ids),
                        "nodeType": _first_node_type(nodes, node_ids[0]),
                        "totalNodes": len(nodes),
                        "repairedCount": duplicates_tagged,
                        "assetIdHash": aliased_asset_id_hash(asset_id),
                    },
                }
            )

    if len(clone_of_by_node_id) == 0:
        return canvas
    return {**canvas, "nodes": [_tagged_node(node, clone_of_by_node_id) for node in nodes]}


def _first_node_type(nodes: Sequence[Any], node_id: Any) -> Any:
    """按 id 找第一个匹配节点的 `type`，找不到回 `"unknown"`。

    Why 只挡 nullish 而不是用 `or`：`type: ""` **照出**空串（nullish 才算没给）。
    """
    for node in nodes:
        if _node_id(node) == node_id:  # 严格相等：`undefined === undefined` 也是真
            node_type = node.get("type") if isinstance(node, dict) else None
            return node_type if node_type is not None else "unknown"
    return "unknown"


def _tagged_node(node: Any, clone_of_by_node_id: dict[Any, Any]) -> Any:
    """给单个节点打标：浅拷贝节点，并在 `meta` 里写入 `cloneOf`。

    ⚠️ 两处值语义必须照下面写，否则打标结果会与入参悄然不同：
    * `cloneOf ? … : node` —— **真值**判定。`origin.id` 是 `""` / `0` / 缺 id 时，
      标**打了但没写上去**（而 `cloneOfByNodeId.size` 已经 > 0，所以仍会回一份
      "新"画布，内容与入参的每个字段都相同）。照 `is not None` 写会把 `""` 也写上去。
      ⚠️ `_MISSING` 也必须当假：它是 `undefined` 的替身，而 **`undefined` 在 JS 里是假**
      ——漏判会写进一个本不存在的 `cloneOf`（正解是什么都不写）。
      `is_truthy` 本身认不出这个替身（它对任意非 None/0/"" 的对象都回真），
      所以这里单独判一次——**替身只在我们这一侧存在，就没有别的地方能替
      我们兜住它**。
    * `{...node.meta}` 对**非对象** meta 是"展开自有可枚举键"（字符串会摊成
      `{0:'a',1:'b'}`）。这里把非对象 meta 当成没有 meta——该差异不可达：
      该形状被第一道闸的 `validate_field_types` 的 `meta` 判定拒，差异只存在于
      "注定被拒的那份候选"上。
    * 条节点本身不是对象时原样返回（`{..."abc"}` 在 JS 里会摊成
      `{0:'a',…}`）——同样只在第一道闸会拒的形状上可达。
    """
    if not isinstance(node, dict):
        return node
    clone_of = clone_of_by_node_id.get(_node_id(node))
    if clone_of is _MISSING or not is_truthy(clone_of):
        return node
    meta = node.get("meta")
    merged_meta = dict(meta) if isinstance(meta, dict) else {}
    merged_meta["cloneOf"] = clone_of
    return {**node, "meta": merged_meta}


def assert_alias_repair_applied(
    canvas: Any, *, state: AliasReportState, source: str | None = None
) -> None:
    """"修复**必须**在哈希与写盘之前跑过"这张安全网的上报口。

    **它故意不修**：修复若发生在 hash 与写盘之后，会重新制造 hash/cache/disk 三态发散。
    它做的唯一一件事是：形状不对时**打一条 error 日志**。

    三处判据：
    1. **每个实例只报一次**（`unrepairedAliasWriteReported`）——
       否则每次自动保存都刷一条，真正的第一条会被埋掉。
    2. **纯 Text 别名不算**（桶里每个节点都不是 Text）：
       那种形状在几行之后的 `validate` 里本来就会被拒，是**已经可见**的结果
       （`nodes: Text asset X is shared by A and B`）。
    3. **计数是 repairable.length**（不重复计的桶数），日志里的 `source` 默认 `renderer`。

    ⚠️ **没有这条上报，病态画布会静默落盘**：写路径若绕过修复，错误只会在下一次
    重建时以少节点的形式出现，保存当时没有任何信号。
    """
    if state.unrepaired_alias_write_reported:
        return
    repairable = [
        entry for entry in find_aliased_origin_nodes(canvas) if _taggable(entry[1])
    ]
    if len(repairable) == 0:
        return
    state.unrepaired_alias_write_reported = True
    resolved_source = source if source is not None else _DEFAULT_SOURCE
    logger.error(
        "[canvas-alias] write() received %d unrepaired aliased asset(s) (source=%s); a caller "
        "bypassed repair_aliased_origin_nodes() before hashing. The renderer rebuild can only "
        "materialize one node per aliased asset.",
        len(repairable),
        resolved_source,
    )


# ── ② 第二道闸的授权来路 ────────────────────────────────────────


def renderer_reconciliation_intent(
    current: Any,
    next_canvas: Any,
    *,
    submitted_raw_node_ids: Collection[str],
    submitted_raw_edge_ids: Collection[str],
    deletion_intent: Any = None,
    new_operation_id: Callable[[], str] = _new_operation_id,
) -> dict[str, Any] | None:
    """网关自己归一化掉的 id 的**精确**举证。

    网关可以剥掉旧时间线记录、折叠临时引用、或把渲染端提交过的图归一化掉别的 id；
    **不可以**认领一个渲染端从没提交过的耐久 id——那种"缺席"仍然要渲染端自己举证
    （判据就是最后那句"这个 id 在不在提交集合里"）。

    四个条件同时成立才算：在 `current` 里、**不在** `next` 里、
    **不在**渲染端已经认领过的 `deletionIntent.removed*` 里、**在**提交过的 id 里。

    一个都没删 → 回 `None`。有删除 → 理由固定
    `renderer-reconciliation`，`operationId` 现生成。
    """
    current_nodes = _readable_entries(current, "nodes")
    current_edges = _readable_entries(current, "edges")
    next_nodes = _readable_entries(next_canvas, "nodes")
    next_edges = _readable_entries(next_canvas, "edges")
    if (
        current_nodes is None
        or current_edges is None
        or next_nodes is None
        or next_edges is None
    ):
        logger.warning(
            "canvas renderer_reconciliation_intent skipped: a nodes/edges container is not "
            "readable; the save falls back to the renderer's own deletion evidence"
        )
        return None

    renderer_removed_node_ids: set[str]
    renderer_removed_edge_ids: set[str]
    if deletion_intent is None:
        renderer_removed_node_ids = set()
        renderer_removed_edge_ids = set()
    elif isinstance(deletion_intent, dict):
        node_ids = _optional_id_set(deletion_intent, "removedNodeIds")
        edge_ids = _optional_id_set(deletion_intent, "removedEdgeIds")
        if node_ids is None or edge_ids is None:
            logger.warning(
                "canvas renderer_reconciliation_intent skipped: deletionIntent.removed* is not "
                "an array of strings; refusing to re-claim ids the renderer may already own"
            )
            return None
        renderer_removed_node_ids = node_ids
        renderer_removed_edge_ids = edge_ids
    else:
        # 入参未被解析层洗成对象或 undefined 时可达：我们的路由**刻意原样传**
        # （要留住"举证被丢弃"那条 warning，`src/server/app.py` 的 `_unhandled_exception_fallback`），
        # 处置是 fail-closed：不认领，让第二道闸照原样判。
        # 这一格不做形状修复，避免把不可读的意图误当成"没有意图"。
        logger.warning(
            "canvas renderer_reconciliation_intent skipped: deletionIntent is neither absent "
            "nor an object but %r",
            deletion_intent,
        )
        return None

    next_node_ids = _id_set(next_nodes)
    next_edge_ids = _id_set(next_edges)
    if next_node_ids is None or next_edge_ids is None:
        logger.warning(
            "canvas renderer_reconciliation_intent skipped: a node/edge id is not hashable "
            "(arrays/objects); refusing to compute a deletion claim on it"
        )
        return None

    removed_node_ids = [
        node.get("id")
        for node in current_nodes
        if isinstance(node, dict)
        and node.get("id") not in next_node_ids
        and node.get("id") not in renderer_removed_node_ids
        and node.get("id") in submitted_raw_node_ids
    ]
    removed_edge_ids = [
        edge.get("id")
        for edge in current_edges
        if isinstance(edge, dict)
        and edge.get("id") not in next_edge_ids
        and edge.get("id") not in renderer_removed_edge_ids
        and edge.get("id") in submitted_raw_edge_ids
    ]
    if len(removed_node_ids) == 0 and len(removed_edge_ids) == 0:
        return None
    return {
        "operationId": new_operation_id(),
        "reason": _RENDERER_RECONCILIATION_REASON,
        "removedNodeIds": removed_node_ids,
        "removedEdgeIds": removed_edge_ids,
    }


def merge_system_mutation_intent(
    *,
    requested: Any,
    cold_load: Any,
    normalized_removed_node_ids: Sequence[Any],
    normalized_removed_edge_ids: Sequence[Any],
    new_operation_id: Callable[[], str] = _new_operation_id,
) -> dict[str, Any] | None:
    """三路来路合成一份 `systemMutationIntent`。

    三路是：调用方传的 `requested`、冷加载基线里的 `coldLoad`（例如 node-id 迁移）、
    以及**归一化自己删掉的 id**（`normalized_removed_*`）。

    ```
    第一段（requested 或 coldLoad）：
        operationId = requested ∘ coldLoad ∘ 新 UUID      ← 逐级取第一个非 null
        reason      = requested ∘ coldLoad ∘ storage-migration
        removed*    = 两路去重并集
        allowHighBlast = requested 或 coldLoad（真值，且归一成字面 true）
    第二段（有归一化删除，或第一段存在）：
        operationId = 第一段的 ∘ 新 UUID
        removed*    = 第一段的 + 归一化删掉的（去重并集）
        allowHighBlast = 第一段的（真值），**不再看 normalized 那一路**
    ```

    四点**方向性**的：

    * 合成的意图是往授权集里**加**，不是减（见模块 docstring 的并集说明）。
    * `operationId` 在合成后**必定非空**（要么来自两路，要么现生成）。第二道闸
      `hasValidSystemOperationId` 认的就是它——所以**这一句是内部写者"提交了举证"
      这件事的兜底**：调用方漏写 operationId，仍然放行。
    * 归一化删掉的 id 由**这一函数自己授权**（第二段那条 `?? storage-migration`）：
      裁剪删掉的东西不该反过来把保存自己拦死。这也是为什么
      `storage-migration` **不在** high-blast 清单里——它免不掉二次确认。
    * 三路都没有（没传意图、冷加载没有、归一化也没删）→ 回 `None`，
      **不生成空壳意图**：给"没删东西"编一份空凭据，等于让 `hasValidOperationId` 凭空
      为真，闸门那句"计数永远不算授权"就漏了。
    """
    requested_source = _read_intent_source(requested, "requested")
    cold_load_source = _read_intent_source(cold_load, "coldLoad")

    first_stage: dict[str, Any] | None = None
    if is_truthy(requested_source) or is_truthy(cold_load_source):
        # Why 用 is_truthy 而不是 `or`：`requested` 恰好是 `{}` 时，JS 里**是真**
        # （空对象为真），Python 的 `or` 会说它假——那一格会少生成一份带 UUID 的意图，
        # 于是内部写者的一次合法归一化保存被误拒。
        operation_id = _coalesce(
            _source_field(requested_source, "operationId"),
            _source_field(cold_load_source, "operationId"),
        )
        reason = _coalesce(
            _source_field(requested_source, "reason"),
            _source_field(cold_load_source, "reason"),
        )
        # Why 这里**要**用真值判定：非 boolean 的真值也要归一成
        # 字面 true（`allowHighBlast: "yes"` → `true`）。照 `is True` 写会漏掉它。
        allow_high_blast = is_truthy(
            _source_field(requested_source, "allowHighBlast")
        ) or is_truthy(_source_field(cold_load_source, "allowHighBlast"))
        first_stage = {
            "operationId": operation_id if operation_id is not None else new_operation_id(),
            "reason": reason if reason is not None else _DEFAULT_SYSTEM_MUTATION_REASON,
            "removedNodeIds": _ordered_union(
                _source_ids(requested_source, "removedNodeIds"),
                _source_ids(cold_load_source, "removedNodeIds"),
            ),
            "removedEdgeIds": _ordered_union(
                _source_ids(requested_source, "removedEdgeIds"),
                _source_ids(cold_load_source, "removedEdgeIds"),
            ),
        }
        if allow_high_blast:
            first_stage["allowHighBlast"] = True

    if (
        len(normalized_removed_node_ids) == 0
        and len(normalized_removed_edge_ids) == 0
        and first_stage is None
    ):
        return None

    operation_id = _source_field(first_stage, "operationId")
    reason = _source_field(first_stage, "reason")
    merged = {
        "operationId": operation_id if operation_id is not None else new_operation_id(),
        "reason": reason if reason is not None else _DEFAULT_SYSTEM_MUTATION_REASON,
        "removedNodeIds": _ordered_union(
            _source_ids(first_stage, "removedNodeIds"), normalized_removed_node_ids
        ),
        "removedEdgeIds": _ordered_union(
            _source_ids(first_stage, "removedEdgeIds"), normalized_removed_edge_ids
        ),
    }
    if is_truthy(_source_field(first_stage, "allowHighBlast")):
        merged["allowHighBlast"] = True
    return merged


def _source_field(source: Any, key: str) -> Any:
    """从（可能为 `None` 的）意图里取一个字段；缺失与显式 null 都回 `None`。"""
    if not isinstance(source, dict):
        return None
    return source.get(key)


def _source_ids(source: Any, key: str) -> list[str]:
    """意图里的 id 数组；缺键 / null → 空数组。（`source?.ids ?? []`）"""
    value = _source_field(source, key)
    return value if isinstance(value, list) else []


__all__ = [
    "AliasReportState",
    "aliased_asset_id_hash",
    "assert_alias_repair_applied",
    "find_aliased_origin_nodes",
    "merge_system_mutation_intent",
    "renderer_reconciliation_intent",
    "repair_aliased_origin_nodes",
]
