"""单写者画布服务：锁 + 两道闸串联。

Why: 画布文件的唯一写者。所有写者（界面、agent、后台服务）都走这里，所以并发安全与
可追溯性只需要在这一个地方保证。

**写入顺序是承重的**——每一步都因为一个具体的失败而存在：

1. 取锁 —— 之后的一切都是串行的，两个写者不会交错
2. fence 准入 —— 过期快照被丢弃，而不是写进盘
3. 冷加载 / 缓存 —— 读盘失败**拒绝**退化成空画布（那会把既有数据覆盖掉）；
   冷加载走归一化链（位置归一化 / 裁剪 / id 迁移 / …，见 cold_load）
4. 服务端保留式合并 —— 服务端拥有的字段以磁盘为准，渲染端的旧快照不能回滚它们
5. 位置归一化 —— **在结构闸之前**（canonicalize 在 write 内部的 validate
   之前；脏 positions 是静默修复 201 而非 400）
6. 第一道闸：结构校验 —— 拒绝则隔离候选并抛错
7. 裁剪 —— 第二道闸判的是**将来要落盘的那一份**（normalizeCanvas 的产物）
8. 别名修复 —— 必须在哈希/写盘之前（修在 hash 之后会三态发散）
9. 第二道闸：删除举证 —— 拒绝则隔离候选并抛错；**裁剪之后**（
   guardDestructiveWrite 在 write 内部），裁剪删掉的 id 算进
   normalizedRemoved* 自行授权
10. 已确认的大删先留恢复点 —— **恢复点写不出来就中止保存**（拿到新画布却丢掉退路，
    是拿两样换一样）
11. 耐久落盘（哈希去重 → 原子替换，见 persistence / durable_write）

顺序被重排时"最终状态"往往还是对的（后面总会被覆盖回去），所以每一步的判据都必须落在
**发生时**的副作用上：被拒时候权威文件的字节、恢复点里装的是哪一份、过期保存有没有去
读盘。见 tests/canvas/test_service.py 顶部那张表。

异步：文件 IO 是阻塞的，而服务方法是 async 的——所有同步 IO 一律走
`asyncio.to_thread`，否则每次落盘都会让整个事件循环停摆。锁用 `asyncio.Lock`
（线程锁同样会卡住事件循环，而且不同 workspace 也不共用线程）。
"""

import asyncio
import inspect
import json
import logging
import math
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace as dataclass_replace
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Final, Mapping, Sequence, cast

from . import internal_storage
from .asset_center.migrations import MIGRATION_FAILED_MARKER
from .backup import CanvasBackupStore
from .cold_load import ColdLoadHooks, cold_load_normalize, sweep_node_sizes_on_load
from .constants import (
    DERIVATION_EDGE_TYPE,
    NODE_DETAIL_MEMO_MAX,
    SLOW_LOCK_WAIT_WARN_MS,
    SLOW_SAVE_WARN_MS,
    TABLE_REVISION_KEY,
    TEXT_REVISION_KEY,
)
from .errors import (
    AssetNotFoundError,
    AssetNotPlaceableError,
    AssetNotTrackedError,
    CanvasDestructiveSaveRejectedError,
    CanvasInvalidSaveRejectedError,
    CanvasStaleVersionRejectedError,
    StaleVersionRejectReason,
)
from .event_bus import EventBus
from .file_node import (
    FILE_ASSET_TYPE,
    FileAssetNotPlaceableError,
    FileAssetNotTrackedError,
    build_file_node,
    build_file_node_result,
    existing_file_node_size,
    existing_file_view_mode,
    extract_extension,
    file_node_shape_differs,
    resolve_file_node_size,
    resolve_file_view_mode,
    upgrade_file_node_shape,
)
from .generation_task_card import (
    GENERATION_TASK_REQUEST_DATA_KEYS,
    GENERATION_TASK_TRANSIENT_DATA_KEYS,
    GenerationTaskNodeNotCreatedError,
    build_generation_task_node,
)
from .graph_ops import (
    GroupIncompletePositionsError,
    delete_nodes,
    ungroup_in_canvas,
)
from .group_ops import (
    SKIP_ALREADY_GROUPED,
    GroupNodesRefusedError,
    group_nodes_in_canvas,
    run_group_layout_pipeline,
    seed_missing_positions_for_layout,
)
from .incremental_layout import find_free_position
from .media_node import (
    MEDIA_ASSET_TYPES,
    MediaNodeDeps,
    add_node,
    build_media_node,
    ensure_derivation_edges,
    primary_node_id,
    resolve_placement_lookup_path,
    source_node_ids_supplied,
    to_posix_relative,
)

from .models import (
    CHANGE_ORIGIN_GENERATION,
    CHANGE_ORIGIN_USER,
    CanvasChangeOrigin,
    CanvasFile,
    WriteSource,
    empty_canvas,
)
from .node_size import has_default_sized_media_node
from .node_views import NodeDetailDeps, NodeDetailMemo
from .persistence import CanvasPersistence, stable_canvas_hash
from .position_canonical import canonicalize_canvas_positions, canonicalize_positions
from .prewrite_normalize import merge_system_mutation_intent
from .protocol import assign_comfyui_copy_ordinal, resolve_asset_id_from_node
from .prune import prune_canvas_file_for_persist
from .value_semantics import is_truthy
from .shrink_guard import decide_destructive_write, sanitize_server_owner_data
from .split_sub_images import split_sub_images
from .document_edit import (
    REASON_NOT_FOUND,
    apply_anchored_document_text_edits,
    attach_conflict_hints,
    build_revert_anchor_ladder,
    edit_result_row,
)
from .durable_write import replace_durably
from .text_node import (
    DEFAULT_APPEND_SEPARATOR,
    DEFAULT_WRITE_MODE,
    TEXT_FILE_EXTENSION,
    TEXT_NODE_TYPE,
    NotATextNodeEditError,
    NotATextNodeError,
    TextAssetNotFoundError,
    TextContentConflictError,
    TextNodeAssetMissingError,
    TextNodeNotCreatedError,
    TextNodeNotFoundError,
    attach_text_revisions,
    utf16_length,
    last_node_with_asset,
    next_text_content,
    sha256_hex,
    text_node_extra_data,
    text_node_metadata,
)
from .table_node import (
    TABLE_FILE_EXTENSION,
    TableColumnsRequiredError,
    apply_table_node_data,
    attach_table_revisions,
    build_table_document,
    build_table_node,
    new_table_path,
    next_table_node_data,
    now_millis,
    resolve_table_target,
    table_absolute_path,
    table_document_counts,
    write_table_document,
)
from .validate import is_canvas_container, validate_canvas_file
from .vault import Vault
from .vault_store import MigrationFailedError, SchemaAheadError, VaultStore
from .vault_store.migrate import (
    JSON_CATALOG_FILENAME,
    MIGRATION_REFUSED_MARKER,
    migrate_from_json,
)
from .vault_store.recovery import (
    REASON_EMPTY_HISTORICAL_INDEX,
    REASON_HISTORICAL_INDEX_MISSING,
    REASON_INDEX_PREFLIGHT_FAILED,
    REASON_INDEX_RESTORE_CONFIRMATION_REQUIRED,
    REASON_INDEX_SIDECARS_REQUIRE_RECOVERY,
    REASON_VERIFIED_BACKUP_UNAVAILABLE,
    IndexRecovery,
    WorkspaceIndexRecoveryRequiredError,
    preflight_index_files,
    resolve_legacy_catalog_path,
    verify_index_identity,
)
from .vault_store.store import INDEX_OWNERSHIP_MARKER, resolve_workspace_asset_index_path

logger = logging.getLogger(__name__)

# 证据 / 恢复点文件名里"权威侧计数读不出来"的占位符。
# Why 不写 0：0 是一个**真实状态**（权威画布本来就是空的），写进去等于把"读不出来"
# 伪装成"本来就没有"。文件名是排障时唯一的第一手线索，它最不该说谎。
# （backup.py 对入站侧用的是同一口径，见该模块 _count_marker 的 Why。）
_UNREADABLE_COUNT = "unknown"


# 分组/解组那一步落盘时带的系统意图理由。
# 它在 `constants.HIGH_BLAST_SYSTEM_REASON_ALLOWLIST` 里——所以解组删掉的那个组节点
# 是**被授权的删除**，不必走二次确认。
GROUP_MUTATION_REASON = "group-reconciliation"


# 渲染端写者（`WriteSource` 的第一格，`models.py`）——全 app 只有 `POST /api/canvas`
# 那一条路带它（`server/app.py` 的 `RENDERER_SOURCE`）。常量放在**内核**这一侧而不是
# 从 server 层 import：canvas 内核不依赖 server 层（本仓既有分层）。两者同名同值，
# 各自标一处 Why——它俩是"同一个词在两层的说法"，不是两份定义。
RENDERER_WRITE_SOURCE: Final[WriteSource] = "renderer"

# 内部写者（`WriteSource` 的第二格）——生成/执行链的落盘全走它（`canvas_materializer.py`
# 的 `INTERNAL_WRITE_SOURCE` 同名同值；那件在 engines 层，不在本文件 import 它——
# canvas 内核不依赖 engines 层）。本文件用它把"生成来源"限定在服务端自己这条路上。
INTERNAL_WRITE_SOURCE: Final[WriteSource] = "internal"


# ── 生成来源的增量回填（4-A）───────────────────────────────────
#
# 帧上那四个桶的名字按协议固定（读侧就是按这四个键取值，原样是
#  `const addedEdges = update2.addedEdges ?? [];`）。
# ⚠️ 键名是跨端合约：前端 `canvasSocket.ts` 按同名字面量解析，改一个字就断链。
CANVAS_CHANGE_BUCKET_KEYS: Final = (
    "addedNodes",
    "addedEdges",
    "updatedNodes",
    "removedEdgeIds",
)

# 哪些节点上的 `data.status` 算"生成状态"（`placeholder_lifecycle.py` 的
# generating/error/recoverable_error/status_unknown ＋ 队列档 queue_paused；
# 前端 `MediaNode.tsx` 的 GENERATING_STATUSES 同族）。
GENERATION_STATUS_VALUES: Final = frozenset(
    {"pending", "generating", "loading", "queue_paused", "error", "recoverable_error", "status_unknown"}
)

# 只有这四类节点会承载生成状态（`generation_lifecycle.GENERATION_NODE_TYPES`，
# 用它把"普通文本卡被改了 data"排除在生成写之外。
GENERATION_STATUS_NODE_TYPES: Final = frozenset({"placeholder", "image", "video", "audio"})

# 生成产物入册时写下的来源标记（`src/engines/canvas_materializer.py`
# `ASSET_SOURCE_TOOL = "comfyui"`）。它是"这张新卡是生成出来的"的**持久证据**——
# 不靠"节点长得像媒体卡"猜（用户上传的卡也是媒体卡）。
GENERATION_ASSET_SOURCE_TOOL: Final = "comfyui"


def _group_mutation_intent(removed_node_ids: Sequence[str]) -> dict[str, Any] | None:
    """`buildGroupMutationWrite`。

    规则：`removedNodeIds` 为空 ⇒ 不带意图（等价于非破坏性写入）；否则造一份
    `kind: "semantic"` 的意图，`reason: "group-reconciliation"`，
    `removedEdgeIds: []`、`allowHighBlast: true`，`operationId` 每次新建。

    Why 一个都没删时**不带意图**：那一格回的是"非破坏性写入"哨兵——没有删除，
    就没有要举证的东西。凭空带一份 `removedNodeIds: []` 的意图，等于给一个空删除
    编了一份凭据。
    """
    if len(removed_node_ids) == 0:
        return None
    return {
        "operationId": str(uuid.uuid4()),
        "reason": GROUP_MUTATION_REASON,
        "removedNodeIds": list(removed_node_ids),
        # 证据是"删掉的那些**组节点**"；与组无关的边消失仍然要被第二道闸拦
        # （设计注释：*"Edges incident on an evidenced removed group node are admitted
        # by the persistence boundary. Any unrelated edge disappearance remains blocked."*）
        "removedEdgeIds": [],
        "allowHighBlast": True,
    }


def _skipped_ids_summary(skipped: Sequence[Mapping[str, Any]]) -> str:
    """`skippedNodes.map(...)` 那一句：`<id>(<reason>[, parent=<id>])` 逗号相连。

    `parentId` 那一格是 **真值判断**（``s3.parentId ? `, parent=${…}` : ""``）——
    空串不算"有父"。判据的名字必须指向真值判断，所以走 `is_truthy`，不是 `is not None`。
    """
    parts: list[str] = []
    for item in skipped:
        parent_suffix = (
            f", parent={item['parentId']}" if is_truthy(item.get("parentId")) else ""
        )
        parts.append(f"{item['nodeId']}({item['reason']}{parent_suffix})")
    return ", ".join(parts)


def _entry_count(canvas: object, field: str) -> int | None:
    """`canvas[field]` 的元素个数；容器读不出来返回 None。

    Why 形参是 object 而不是 CanvasFile：调用点包括**刚刚被判定读不出来**的那份画布
    （第二道闸的容器闸判的正是这件事）——标成 CanvasFile 只会让人以为这里可以放心取键。
    返回 None 而不是 0 也是同一条道理：两者必须可区分。
    """
    if not isinstance(canvas, dict):
        return None
    entries = canvas.get(field)
    if not isinstance(entries, list):
        return None
    return len(entries)


def _count_text(count: int | None) -> str:
    """文件名里的计数文本：读不出来写 unknown。"""
    return _UNREADABLE_COUNT if count is None else str(count)


def _canonicalize_canvas_container(canvas: CanvasFile) -> CanvasFile:
    """写侧的位置归一化，带一道容器形状守卫。

    Why 守卫：canonicalize 本身"不校验"（position_canonical 的 Why）——坏容器
    直接抛 TypeError。这一格**也会抛**（跑过：
    `canonicalizeCanvasPositions({})` → `Cannot read properties of undefined
    (reading 'map')` → 500）——早先注释里"HTTP 边界的 zod 在它之前兜形状
    "的前提是错的：那些行是 `deletionIntent` 的判定，不是画布的
    zod（R6 已推翻"HTTP 边界校验"这个说法）。

    守卫要防的也不是"500 而不是 409"——终审 ①A 之后，坏容器在**下一格**（裁剪的
    `_require_array`，= `.map` 的语义）照样抛 TypeError → 500，按同样方式处理。守卫真正
    防的是另一族：本仓库的 canonicalize 对**非对象节点元素**（`[5]` / `["xy"]`）会抛
    TypeError，而那一族本可以装箱 + 展开成对象、让结构闸去拒（`position_canonical` 未采用
    这套装箱：对非对象元素直接抛 `TypeError`，由本守卫在归一化前跳过）——不跳过的话，一次本该 409 的拒绝
    会变成 500，这是刻意选择的更严口径。
    """
    if not isinstance(canvas, dict):
        return canvas
    nodes = canvas.get("nodes")
    if not isinstance(nodes, list):
        return canvas
    if not all(isinstance(node, dict) for node in nodes):
        return canvas
    return canonicalize_positions(canvas)


def _canonicalize_positions_hook(canvas: CanvasFile) -> dict[str, Any]:
    """`ColdLoadHooks.canonicalize_positions` 的形状适配：返回 `{canvas, changed}`。

    Why 不是把 `canonicalize_positions` 直接塞进 hook：hook 契约要 `Mapping`
    （链用下标取 `["canvas"]` / `["changed"]`），而 `canonicalize_canvas_positions`
    返回的是 dataclass（只有属性访问）。读侧画布已过 `is_canvas_container`
    （节点都是对象），这里不会触发 canonicalize 的 TypeError。
    """
    canonicalization = canonicalize_canvas_positions(canvas)
    return {"canvas": canonicalization.canvas, "changed": canonicalization.changed}


def _removed_ids(
    previous_canvas: CanvasFile, next_canvas: CanvasFile
) -> tuple[list[str], list[str]]:
    """归一化前 ∖ 归一化后 的节点/边 id（normalizedRemoved* 一族）。

    Why 用 `.get` 而不是下标：写侧画布过第一道闸、id 齐全；读侧链的回写里差集基线
    是 parsed（只过容器闸，单节点 id 可能缺失）——缺 id 的元素没有可授权的 id，跳过。
    显式滤 `None` 是**与第二道闸同口径**：闸的举证形状要求字符串数组，一个 None
    会把整份意图作废（fail-closed 成 409），而这一格实际上只在不可能到的地方产生。
    """
    next_node_ids = {
        node.get("id") for node in next_canvas.get("nodes", []) if isinstance(node, dict)
    }
    next_edge_ids = {
        edge.get("id") for edge in next_canvas.get("edges", []) if isinstance(edge, dict)
    }
    removed_node_ids = [
        node.get("id")
        for node in previous_canvas.get("nodes", [])
        if isinstance(node, dict)
        and node.get("id") is not None
        and node.get("id") not in next_node_ids
    ]
    removed_edge_ids = [
        edge.get("id")
        for edge in previous_canvas.get("edges", [])
        if isinstance(edge, dict)
        and edge.get("id") is not None
        and edge.get("id") not in next_edge_ids
    ]
    return removed_node_ids, removed_edge_ids


def apply_read_defaults(canvas: CanvasFile) -> CanvasFile:
    """读侧默认推导：给缺 type 的边补 `derivation`。

    Why 放在读侧而不是写盘：读边时用 `(edge.type ?? "derivation")`，
    这是**读取路径**的行为，不是持久化行为——写盘路径对边的职责只有「data 只留 time」
    （见 prune.py）。Task 2 的初稿把这条错放进了写盘裁剪，已更正。

    注意 `??`（nullish coalescing）的语义：**只在 missing 或 null 时生效，空串不触发**。
    所以 `is None` 才是正确的判定，`== ""` 两个方向都错——它既不补缺键，又会改掉空串。

    Why 全函数（坏形状原样返回而不是抛）：它是读路径的归一化，任何形状都可能从盘上
    读出来。坏形状由冷加载的容器闸 / 第一道闸去拒，在这里抛只会把一次干净的拒绝变成
    一次 500。
    """
    edges = canvas.get("edges") if isinstance(canvas, dict) else None
    if not isinstance(edges, list):
        return canvas
    for edge in edges:
        if isinstance(edge, dict) and edge.get("type") is None:
            edge["type"] = DERIVATION_EDGE_TYPE
    return canvas


def canvas_version(canvas: CanvasFile) -> str:
    """整份画布的**版本凭证**（本仓延伸，定案 #18／#21①）——载入换发、整份保存带回。

    为什么凭它判"陈旧"：取的是**盘上内容**的稳定哈希（`stable_canvas_hash`：键序无关、
    进程无关、重启无关）。三条性质由它保证：

    - 同一份盘面 → 同一张凭证（**跨重启稳定**：重启不给全端发假冲突）；
    - 任何一次被受理、真的换了字节的写 → 凭证必变（陈旧页手里那张随之作废）；
    - 内容没变的保存（`skipped`）→ 凭证不变（盘上字节没动，客户端手里那张仍有效）。

    Why 不复用写序号栅栏（`CanvasWriterFenceState`）：那个管"**同一客户端自己的次序**
    去重"，进程内、重启归零，而且**它不认识盘上的内容**——陈旧页的序号照样可以更大。
    两者分工：序号管同源重放（`superseded`），凭证管"我基于哪一版"（`stale_version`）。

    Why 是纯函数、不另存状态：凭证＝**客户端刚看到的那份画布**的函数 ⇒ 读路由可以就拿
    它的返回值当场算（不必二次取锁，也不存在"发凭证"与"发画布"之间被别的写插队）。

    ⚠️ 已知边界（真跑探针记过）：冷加载链可能在**读**的时候顺手改盘
    （id 迁移 / 尺寸清扫 / 生成态治愈，各自都会落盘）——那种情况下凭证会跟着变，
    而这是对的：盘上字节真的换了，旧页手里的图确实已经过期。所以**跨重启稳定**指的是
    "盘面没被任何一跳改过时的稳定性"，不是"跨重启永不失效"。
    """
    return stable_canvas_hash(canvas)


# ── 生成任务回执（`generationTaskReceipt`）：写侧的形状与栅栏 ─────────────
#
# 回执是账本之外的**第二份任务定位**（设计注释：账本仍是主存，
# 这份是冷加载链在账本丢了那条记录时的兜底）。读方是
# `generation_sweep.read_generation_task_receipt`（读取侧同一条判据）——
# **它才是形状的裁判**，所以写侧在这里按同一条判据先筛一遍：写下去却读不出来的
# 回执等于没写，还会在盘上留一个误导排障的桶。
GENERATION_TASK_RECEIPT_DATA_KEY: Final = "generationTaskReceipt"
GENERATION_TASK_RECEIPT_MEDIA_TYPES: Final = ("image", "video", "audio")

# JS 的 `undefined` ＝"这个键不在对象上"。与 `None`（＝盘上真写过的 `null`）
# **必须分开**：attempt 栅栏那句 `currentAttemptId !== void 0` 只挡"缺键"，
# `null` 算"给了"（`placeholder_lifecycle._member` 的同一条判据）。
_RECEIPT_ABSENT: Final = object()


def _normalize_generation_task_receipt(
    receipt: Mapping[str, Any],
) -> dict[str, Any] | None:
    """按**读方**的判据筛一份回执；认不出 ⇒ `None`（写侧拒写）。

    逐条对齐 `src/canvas/generation_sweep.py` 的 `read_generation_task_receipt`：
    `taskId` / `backend` 非空串、`mediaType` ∈ image|video|audio、
    `submittedAt` 是有限数；`generationAttemptId` 可选（非空串才收起）。
    """
    task_id = receipt.get("taskId")
    backend = receipt.get("backend")
    media_type = receipt.get("mediaType")
    submitted_at = receipt.get("submittedAt")
    if not isinstance(task_id, str) or not task_id:
        return None
    if not isinstance(backend, str) or not backend:
        return None
    if not isinstance(media_type, str) or media_type not in GENERATION_TASK_RECEIPT_MEDIA_TYPES:
        return None
    if isinstance(submitted_at, bool) or not isinstance(submitted_at, (int, float)):
        return None
    # 整数时间戳永远有限；只有浮点可能带 inf/nan（且 `math.isfinite(超大整数)`
    # 会抛 OverflowError——防御性先分开判）。
    if isinstance(submitted_at, float) and not math.isfinite(submitted_at):
        return None
    normalized: dict[str, Any] = {
        "taskId": task_id,
        "backend": backend,
        "mediaType": media_type,
        "submittedAt": submitted_at,
    }
    attempt_id = receipt.get("generationAttemptId")
    if isinstance(attempt_id, str) and attempt_id:
        normalized["generationAttemptId"] = attempt_id
    return normalized


def _generation_task_receipt_is_stale(
    node_data: Mapping[str, Any], receipt: Mapping[str, Any]
) -> bool:
    """`recordGenerationTaskReceipt` 的 attempt 栅栏语义。

    规则：回执与节点两侧的 `generationAttemptId` 都**给了**（非缺键）且不相等
    ⇒ 判为过期：告警并放弃写入；否则放行。

    两侧都**只有"缺键"**才放过比较：`null`（盘上的 `null`）在 JS 里
    `!== void 0` 为真，会参与比较并因不相等而跳过——照旧。

    ## ⚠️ 记录：这条栅栏**恒不触发**（复核确认，非阻断）

    画布卡的 attempt 创建链（`beginPlaceholderGenerationAttempt` 那一跳）还没实现：引擎只在
    载荷带 `generationAttemptId` 时才写进回执，而同步执行器与异步提交口今天都不产这个键
    ⇒ 节点侧与回执侧都缺键 ⇒ 两侧都回 `_RECEIPT_ABSENT` ⇒ 不比较，回执写入是**无条件覆盖**
    同节点旧回执（账本仍是主存，回执只是冷加载兜底）。

    **有意不在这里补 `taskId` 栅栏**：`taskId` 是一次生成才有的新身份，拿它当写栅栏会把
    "同一节点上合法的新任务"挡在门外（清侧那道 `clear_generation_task_receipt(task_id=…)`
    是另一回事：它只清"本次任务写下的那一条"，不会抹掉新回执）。等 attempt 生产者接上时，
    执行器/异步提交口要把 attempt 转发进引擎载荷。
    """
    current_attempt = (
        node_data["generationAttemptId"]
        if "generationAttemptId" in node_data
        else _RECEIPT_ABSENT
    )
    incoming_attempt = (
        receipt["generationAttemptId"]
        if "generationAttemptId" in receipt
        else _RECEIPT_ABSENT
    )
    return (
        incoming_attempt is not _RECEIPT_ABSENT
        and current_attempt is not _RECEIPT_ABSENT
        and current_attempt != incoming_attempt
    )


class AsyncMutex:
    """进程内单写者串行化。（对应 `Canvas.canvasLock` 的职责）"""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()

    @asynccontextmanager
    async def acquire(self, slow_warn_ms: int = SLOW_LOCK_WAIT_WARN_MS) -> AsyncIterator[None]:
        """取锁；等待超过红线记一条 warning。

        Why 计时从"开始等"算起、而不是从"拿到"算起：这条红线的意义是"写者被挡了多久"，
        也就是别人在临界区里待了多久——从拿到锁开始算就永远测不到它。
        """
        started = time.monotonic()
        async with self._lock:
            waited_ms = (time.monotonic() - started) * 1000
            if waited_ms > slow_warn_ms:
                logger.warning("canvas lock wait %.0fms exceeded %dms", waited_ms, slow_warn_ms)
            yield


class CanvasWriterFenceState:
    """写入序列号（乐观锁）。

    revision ≤ 已持久化 或 ≤ 已见过 → 忽略本次保存。
    （对应 `CanvasWriterFenceState.admit` 的判据）

    Why 见过也要记：被拒的保存同样消耗掉一个序号。客户端重试必须带**更高的** revision
    ——否则它会在同一个序号上反复被自己的上一次尝试挡住。准入判定把**挡住它的那个水位**
    随响应带回去，渲染端据此对齐（见 `Admission.revision`）。
    """

    def __init__(self) -> None:
        self._highest_persisted = 0
        self._highest_seen = 0

    @dataclass(frozen=True)
    class Admission:
        """一次准入判定。`revision` 只在被去重时携带值。

        Why 与 `superseded` 一起是"一次判定"而不是两件事：被去重时返回的是
        `{ superseded: true, revision: <挡住它的水位> }`，放行时返回 `void 0`
        。两个字段必须来自**同一分支**——分两次问 fence，
        中间夹一次别人的 admit 就会拿到对不上的组合。
        """

        superseded: bool
        # 挡住这次保存的水位（`highestPersisted` 或 `highestSeen`）；放行时为 None。
        revision: int | None = None

    def admit(self, revision: int | None) -> "CanvasWriterFenceState.Admission":
        # Why 缺序号一律放行：进程内去重是给单调递增的写入序列号用的，没有号就没有
        # "更新"可言——按 old/older 判会把内部写者（agent / MCP）的保存全部丢掉。
        if revision is None:
            return CanvasWriterFenceState.Admission(superseded=False)
        # Why 两条判据分两次返回、且各自带回**自己那个**水位：先撞上"已持久化"就回
        # highestPersisted，否则回 highestSeen。回一个恒定的字段在持久化落后于已见时
        # 会给出一个仍会被挡住的序号（客户端按它重试，永远出不去）。
        if revision <= self._highest_persisted:
            return CanvasWriterFenceState.Admission(
                superseded=True, revision=self._highest_persisted
            )
        if revision <= self._highest_seen:
            return CanvasWriterFenceState.Admission(
                superseded=True, revision=self._highest_seen
            )
        self._highest_seen = revision
        return CanvasWriterFenceState.Admission(superseded=False)

    def mark_persisted(self, revision: int | None) -> None:
        if revision is None:
            return
        self._highest_persisted = max(self._highest_persisted, revision)


@dataclass(frozen=True)
class ReplaceCanvasResult:
    """一次保存的结果。三个字段都不是失败标志。

    - `superseded`：这次保存**压根没被受理**（fence 去重：序号太旧）
    - `skipped`：持久化层把这次写入去掉了——盘上已经是这份内容
    - `revision`：被去重时**随响应带回去的当前序号**；成功时为 None

    ⚠️ 调用方必须**先看 `superseded`**：被去重的那次保存同样带 `skipped=True`（设计如此）。

    **不要读成"skipped 就是内容未变"**——只有 `superseded=False and skipped=True` 才是
    "盘上已经就是这份内容"；`superseded=True` 时 `skipped` 不携带任何关于磁盘的信息，
    它只是"什么都没发生"的另一种写法。

    ⚠️ **`superseded=False and skipped=True` 这一支还有第二个来源**（绑定层件
    补口径）：`replace_canvas(mutate=…)` 的回调**回 `None`**（＝"无事可做"）也走这里
    ——那一支**连盘都没比**，所以它**不表示**"盘上已经就是这份内容"，只表示
    "这次调用什么都没做"。两者对调用方的后果相同（都没有新字节落盘），但**原因不同**：
    一个是"比过了、一样"，一个是"根本没比"。
    今天没有消费者区分这一格（读 `.skipped` 的只有服务内部两处，出网那层只读
    `ok / superseded / revision`）——记在这里是为了**将来加消费者时别把两者当同义词**。
    （要真正区分得加新字段，那是改行为，本文件不做。）

    ⚠️ **`skipped` 是本仓内部字段，只在本进程内活着，绝不出网**（首轮修复时记录）：
    它在服务端被关在 `skipWrite` 里，对外响应只有
    `{ok:true}` 与 `{ok:true, superseded:true, revision:N}` 两种形状。
    出网的那一层只读 `ok / superseded / revision`。
    """

    ok: bool
    superseded: bool
    skipped: bool
    # 被去重分支里的那个 `revision`。成功时没有这个键。
    revision: int | None = None
    # 这次调用之后**盘上那一版**的凭证（`canvas_version`）——渲染端拿它换发响应头
    # （本仓延伸，定案 #18／#21①）。**被 fence 去重时为 `None`**：那一支连盘都没读
    # （准入门在冷加载之前），"不知道"比编一个值诚实；调用方据此保持手里那张。
    version: str | None = None
    # ★ P-258：这次**真落盘**的前后差（含锁内分配的单调序号）。
    # Why 随结果带出：补发帧要 `sequence` ＋ 桶，两者都只在锁内对得上这一次写；
    # 出了锁再读 `self._canvas_change_sequence` 可能已被后一笔写换掉（通知在锁外，
    # 两笔写可以交错）。`skipped` / 渲染端那两支为 `None`（没有变更可宣布）。
    change: "CanvasChangeSet | None" = None


@dataclass(frozen=True)
class CanvasChangeSet:
    """一次**真落盘**的前后差，以及"这一笔属不属于生成/执行链"的证据。

    Why 证据与桶一起在锁内算：桶必须对的是**这一次**落盘的 `disk → cached`；出了锁再
    读 `self._cached` 可能已被后一笔写换掉（两个写者的通知在锁外可以交错）。
    证据也同理：`updatedNodes` 里"状态变了没有"只有拿着 `disk` 才判得出。

    五格里 `buckets` / `sequence` / `change_origin` 三格经网关拼进帧
    （`changeOrigin`）；两格证据不出网：
    - `buckets`：`CANVAS_CHANGE_BUCKET_KEYS` 里**非空**的那些（空桶不出现）；
    - `sequence`：本服务**单调递增**的落盘序号——增量帧有乱序风险（通知在锁外发出），
      接收侧靠它丢弃过期帧（帧上同一个键名）；
    - `generation_status_changed` / `generation_placeholder_added`：两种**确定的**
      生成链证据（无需查库）；
    - `added_asset_ids`：新增资产节点的 id；它们的资产行若由生成链入册
      （`metadata.source_tool == "comfyui"`），也是生成写。这一步要查资产库，放在
      锁外做（见 `_generation_change_payload` 的 Why）；
    - `change_origin`：这一笔的**来路**（P-387）。生成链的落盘由调用方显式声明
      `generation`；其余（用户粘贴/拖入/编辑）默认 `user`。它决定前端要不要闪
      "生成完成"——桶只表明"值得就地合并"，不表明"真的生成了"。
    """

    buckets: dict[str, Any]
    sequence: int
    generation_status_changed: bool
    generation_placeholder_added: bool
    added_asset_ids: tuple[str, ...]
    change_origin: CanvasChangeOrigin = CHANGE_ORIGIN_USER


def _canonical_node_json(node: Any) -> str:
    """节点内容指纹（排序键、紧凑分隔符）：只用来判"这个 id 的节点变没变"。

    Why 不直接比 dict：同一份内容经落盘/读回后**键序不保证一致**（落盘走
    `apply_read_defaults`、入站那份来自调用方），比对象会把纯键序差异误报成更新。
    """
    return json.dumps(node, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _node_id_of(node: Any) -> str | None:
    """节点的 id；不是对象 / id 不是字符串 ⇒ `None`（坏形状由结构闸先拦，这里防御）。"""
    if not isinstance(node, Mapping):
        return None
    node_id = node.get("id")
    return node_id if isinstance(node_id, str) and node_id else None


def _edge_id_of(edge: Any) -> str | None:
    """边的 id（同 `_node_id_of` 的防御口径）。"""
    if not isinstance(edge, Mapping):
        return None
    edge_id = edge.get("id")
    return edge_id if isinstance(edge_id, str) and edge_id else None


def _status_of(node: Any) -> str | None:
    """`node.data.status` 是字符串才取值（与 `generation_lifecycle` 的类型闸同口径）。"""
    if not isinstance(node, Mapping):
        return None
    data = node.get("data")
    if not isinstance(data, Mapping):
        return None
    status = data.get("status")
    return status if isinstance(status, str) else None


def _is_generation_status_update(previous: Any, current: Any) -> bool:
    """这一对"同 id 节点"的更新是不是**生成状态翻转**。

    两格都要：节点类型属于生成四类（`GENERATION_STATUS_NODE_TYPES`），且 `status`
    真的变了、且新旧至少一个是生成状态值。只看"新值在状态集里"不够——同一份状态
    被别的写者重写一遍不该算生成。
    """
    previous_type = previous.get("type") if isinstance(previous, Mapping) else None
    current_type = current.get("type") if isinstance(current, Mapping) else None
    if (
        previous_type not in GENERATION_STATUS_NODE_TYPES
        and current_type not in GENERATION_STATUS_NODE_TYPES
    ):
        return False
    previous_status = _status_of(previous)
    current_status = _status_of(current)
    if previous_status == current_status:
        return False
    return previous_status in GENERATION_STATUS_VALUES or current_status in GENERATION_STATUS_VALUES


def _is_generation_placeholder(node: Any) -> bool:
    """新出现的占位卡（`create_placeholder` 的产物； 缺省 status=generating）。"""
    if not isinstance(node, Mapping) or node.get("type") != "placeholder":
        return False
    status = _status_of(node)
    return status in GENERATION_STATUS_VALUES


def _canvas_change_set(previous: CanvasFile, current: CanvasFile) -> CanvasChangeSet:
    """`disk → 落盘后那一份`的增量桶（与 `canvas:updated` 通知的载荷一一对应）。

    只做**结构差**，不判断"该不该发"（那一层在 `_notify_canvas_changed`）：
    - `addedNodes` / `addedEdges`：按 id 判"新增"；
    - `updatedNodes`：同 id 且内容指纹不同（整节点，前端拿它就地替换）；
    - `removedEdgeIds`：按 id 判"消失的边"（生成链自己不删节点，故不建 `removedNodeIds`）。

    桶里的节点/边**原样**取落盘后那一份（`self._cached`，读侧默认已应用）——前端
    `toFlowNode`/`toFlowEdge` 按同一形状投影，少一个键就少一格显示。
    """
    previous_nodes: dict[str, Any] = {}
    for node in previous.get("nodes", []):
        node_id = _node_id_of(node)
        if node_id is not None and node_id not in previous_nodes:
            previous_nodes[node_id] = node
    current_nodes: dict[str, Any] = {}
    for node in current.get("nodes", []):
        node_id = _node_id_of(node)
        if node_id is not None and node_id not in current_nodes:
            current_nodes[node_id] = node

    added_nodes = [node for node_id, node in current_nodes.items() if node_id not in previous_nodes]
    updated_nodes = []
    for node_id, node in current_nodes.items():
        previous_node = previous_nodes.get(node_id)
        if previous_node is None:
            continue
        # 快路径：写漏斗对未改动的节点原样复用对象时，身份相同 ⇒ 不必做 JSON 指纹。
        if previous_node is node:
            continue
        if _canonical_node_json(previous_node) != _canonical_node_json(node):
            updated_nodes.append(node)

    previous_edges: dict[str, Any] = {}
    for edge in previous.get("edges", []):
        edge_id = _edge_id_of(edge)
        if edge_id is not None and edge_id not in previous_edges:
            previous_edges[edge_id] = edge
    current_edges: dict[str, Any] = {}
    for edge in current.get("edges", []):
        edge_id = _edge_id_of(edge)
        if edge_id is not None and edge_id not in current_edges:
            current_edges[edge_id] = edge

    added_edges = [edge for edge_id, edge in current_edges.items() if edge_id not in previous_edges]
    removed_edge_ids = [edge_id for edge_id in previous_edges if edge_id not in current_edges]

    bucket_values: dict[str, list[Any]] = {
        "addedNodes": added_nodes,
        "addedEdges": added_edges,
        "updatedNodes": updated_nodes,
        "removedEdgeIds": removed_edge_ids,
    }
    # 键名/次序都从 `CANVAS_CHANGE_BUCKET_KEYS` 来（跨端合约只在一处写死）；
    # 空桶不出现（`?? []` 那一族只在非空时并进载荷）。
    buckets: dict[str, Any] = {
        key: bucket_values[key] for key in CANVAS_CHANGE_BUCKET_KEYS if bucket_values[key]
    }

    generation_status_changed = any(
        _is_generation_status_update(previous_nodes[node["id"]], node) for node in updated_nodes
    )
    generation_placeholder_added = any(_is_generation_placeholder(node) for node in added_nodes)
    added_asset_ids: list[str] = []
    for node in added_nodes:
        asset_id = node.get("assetId")
        if isinstance(asset_id, str) and asset_id and asset_id not in added_asset_ids:
            added_asset_ids.append(asset_id)

    return CanvasChangeSet(
        buckets=buckets,
        sequence=0,  # 由 replace_canvas 在锁内按本服务序号填
        generation_status_changed=generation_status_changed,
        generation_placeholder_added=generation_placeholder_added,
        added_asset_ids=tuple(added_asset_ids),
    )


class _ColdLoadAssets:
    """把工作区 vault 适配成冷加载链要的资产协议（ColdLoadAssetOps）。

    Why 适配器而不是让 Vault 实现协议：vault 的 get/list 是**同步**的（内部会读盘），
    链是异步的——适配器负责把它们挪到线程池。fork / update / remove /
    materialize / to_asset_info_from_row 在本仓库没有实现（读包已记录缺口），
    这里**显式抛** NotImplementedError：`repair_legacy_project_asset_references`
    自己的 try/except 会把它变成"物化失败 → 节点不动"（既定的降级形状），
    而不是 AttributeError 把整次冷加载炸掉。
    """

    def __init__(self, vault: Vault) -> None:
        self._vault = vault

    async def get(self, asset_id: Any) -> Any:
        return await asyncio.to_thread(self._vault.get, asset_id)

    async def list(self) -> list[Any]:
        return await asyncio.to_thread(self._vault.list)

    async def fork(self, asset_id: str, name: str) -> Any:
        raise NotImplementedError("asset fork is not implemented in this repository")

    async def update(self, asset_id: str, patch: Mapping[str, Any]) -> Any:
        raise NotImplementedError("asset update is not implemented in this repository")

    async def remove(self, asset_id: str) -> None:
        raise NotImplementedError("asset removal is not implemented in this repository")

    async def materialize_project_asset_reference(
        self, anchor_path: str, *, preferred_asset_id: str
    ) -> Any:
        raise NotImplementedError(
            "project-asset materialization is not implemented in this repository"
        )

    def to_asset_info_from_row(self, row: Mapping[str, Any]) -> Any:
        raise NotImplementedError(
            "project-asset materialization is not implemented in this repository"
        )


# ── 索引库起不来时的"人话"（P6 的对外脸面）───────────────────────────────────
#
# 启动闸要拒启时**就让它抛**——与 `start_workspace_watcher` 已有的口径
# 完全同形（「起不来**不降级**……喊出来让调用方决定」）。翻三层：
#
# | 家族 | 类型 | 靠什么分族 |
# |---|---|---|
# | 启动闸拒启 | `WorkspaceIndexRecoveryRequiredError` | `reason`（kebab-case 机器码） |
# | 迁移层拒搬 / 索引迁移失败 | `MigrationFailedError` | 消息里的三个 marker |
# | 库被更新版本迁过 | `SchemaAheadError` | 类型本身 |
#
# Why 逐 reason 给"下一步"、而不只把 reason 串印出来：排障的人要的是"现在该做什么"。
# Why reason 串**照留在消息里**：它是日志里可 grep 的锚（`[index-recovery]` 那条 warn
# 与它同词），去掉就只剩散文。
def _index_recovery_relative_dir(workspace_dir: str) -> str:
    """提示里的恢复目录：内部目录只有 `.stardust` 一代。"""
    return f"{internal_storage.internal_dir_name_for_read(workspace_dir)}/index-recovery"


_INDEX_RECOVERY_HINTS: dict[str, str] = {
    REASON_EMPTY_HISTORICAL_INDEX: (
        "the index file is empty while the canvas has history — restore it from a backup under "
        "{recovery_dir}/, or delete the empty file to start fresh"
    ),
    REASON_VERIFIED_BACKUP_UNAVAILABLE: (
        "the index is gone and no verified backup matches the witness — a human has to pick "
        "which backup to restore"
    ),
    REASON_INDEX_SIDECARS_REQUIRE_RECOVERY: (
        "the index is gone but its -wal/-shm sidecars are still there — a human has to confirm "
        "the recovery"
    ),
    REASON_INDEX_RESTORE_CONFIRMATION_REQUIRED: (
        "the index is gone and a backup is available — a human has to confirm the restore"
    ),
    # ⚠️ `REASON_HISTORICAL_INDEX_MISSING` **不在这一张表里**——那一格有**两支**
    # （判据是 `!legacy || state.pluginHistory`），措辞得看文件在不在，
    # 见 `_historical_index_missing_hint`。
    REASON_INDEX_PREFLIGHT_FAILED: (
        "the index failed its start-up check — see the [index-recovery] warning logged just "
        "above for the underlying reason"
    ),
}

# 三类家族里"没有专门条目"的那些：说清"看哪条日志"，而不是把异常再抄一遍。
_INDEX_REFUSAL_FALLBACK = (
    "the workspace index needs manual recovery — see the [index-recovery] warning logged "
    "just above"
)

# **拒启时对外那句话**（不是"一个字节都没动"——归属校验那一格做不到，见
# `store.py::assert_index_ownership` 的口径：外来 WAL 库带未 checkpoint 的 `-wal` 时，
# 关连接会触发一次 checkpoint）。只承诺能兑现的那半句：**我们从不把自己的
# schema 对象 / 行写进别人的库**。
_VAULT_INDEX_REFUSED_TEMPLATE = "workspace index refused to open at %s: %s"


class VaultIndexStartupError(RuntimeError):
    """索引库起不来（P6 开库那一段的**对外脸面**）：`create_app` 抛的就是它。

    Why 要有**自己的类型**（而不是一个裸 `RuntimeError`）：
    ① 调用方（`server/entry.py`）要能把"索引库拒启"与"别的启动期 RuntimeError"分开——
       只靠消息文本分辨是脆的；
    ② 它是 `RuntimeError` 的**子类**，所以"起不来就抛、不许吞"这条口径对上层完全不变；
    ③ `__cause__` 上**原样挂**着真正的失败类型（`WorkspaceIndexRecoveryRequiredError` /
       `MigrationFailedError` / `SchemaAheadError` / `OverflowError`）——类型与 marker 都还在，
       工具照样能接。

    消息是**一条人话**（`_vault_index_refusal_reason` 拼的），`entry.main` 再套一层
    `VAULT_INDEX_START_FAILED_TEMPLATE`（抛点就是它那一句 `create_app(...)`）。
    """


def _historical_index_missing_hint(workspace_dir: str) -> str:
    """`historical-index-missing` 那一格的**两支**（判据原样：

    `if (state.historical && (!legacy || state.pluginHistory)) fail(...)`）。

    ★ **复核打回第 2 条（甲）更正的那一格**：这个条件是**或**——`legacy` 不在**或**
    画布带 `pluginHistory`。所以「画布带 `data.pluginId` 的节点、而 `vault.json` 老老实实
    躺在工作区根」**照样拒启**；原来那一句采用的 "neither an index nor the legacy
    vault.json exists" 在 `pluginHistory` 这一支上是**事实错误**（会把人引去找一个就在
    眼前的文件）。⇒ 按**文件在不在**分两句说，两句都只说事实。

    ⚠️ 这一格**只改措辞**：闸的判据、放行条件、有没有"新工作区放行口"——**一个字没动**
    （处置留给上层，三个候选并列记录；本文件不选边、更不实现）。
    """
    legacy = Path(resolve_legacy_catalog_path(workspace_dir))
    recovery_dir = _index_recovery_relative_dir(workspace_dir)
    if legacy.is_file():
        return (
            f"the canvas carries plugin history (a node with a pluginId), which makes the "
            f"legacy {JSON_CATALOG_FILENAME} unusable as the rescue path — restore the index "
            f"from a backup under {recovery_dir}/"
        )
    return (
        f"the canvas has history but neither an index nor the legacy {JSON_CATALOG_FILENAME} "
        f"exists — restore the index from a backup under {recovery_dir}/"
    )


def _vault_index_refusal_reason(error: BaseException, workspace_dir: str) -> str:
    """三层家族 → 一句人话（`reason` 串留在末尾，供 grep）。"""
    recovery_dir = _index_recovery_relative_dir(workspace_dir)
    if isinstance(error, WorkspaceIndexRecoveryRequiredError):
        if error.reason == REASON_HISTORICAL_INDEX_MISSING:
            return f"{_historical_index_missing_hint(workspace_dir)} (reason: {error.reason})"
        hint = _INDEX_RECOVERY_HINTS.get(error.reason, _INDEX_REFUSAL_FALLBACK)
        return f"{hint.format(recovery_dir=recovery_dir)} (reason: {error.reason})"
    if isinstance(error, OverflowError):
        # ★ 复核打回第 1 条的**第二半**：这一类原来不在家族里 ⇒ `entry.main` 接不住、
        # 用户看到的是裸 traceback。`dev_id` / `inode` 两列已由 `repo.py` 的归一接住，
        # 其余整数列由迁移器在规划期拒搬（`asset-integer-out-of-range`）——这一支是
        # **P3 两个域那几条语句**（它们没有规划期那一关）与将来新增列的最后一道兜底。
        return (
            "a number in the workspace index does not fit SQLite's 64-bit integer — "
            f"see the log line logged just above ({error})"
        )
    if isinstance(error, SchemaAheadError):
        return (
            "the index was migrated by a newer build of this application — re-run that build, "
            f"or restore a backup from {recovery_dir}/"
        )
    message = str(error)
    # `[vault_migration_refused]` 之后恒跟一个空格（`migrate._refuse` 拼的），所以按**带空格的
    # 前缀**切——不这么切就得再 `.strip` 一次，而本仓 `src/` 里禁无参 `.strip`
    # （`test_bare_strip_call_sites.py`：`String.trim` 与 `str.strip` 去的字符集双向不同）。
    refused_prefix = f"{MIGRATION_REFUSED_MARKER} "
    if refused_prefix in message:
        # 迁移层**拒搬**（坏 JSON / 坏行 / 时间不可往返）：`vault.json` 一个字节没动、
        # 四块数据一条都没落（拒绝发生在第一个写动作之前，或整个事务回滚）。
        return f"refusing to migrate the legacy vault.json: {message.split(refused_prefix, 1)[1]}"
    if INDEX_OWNERSHIP_MARKER in message:
        return (
            "the file that sits at the index path was not created by this application — "
            "we never write our own schema objects or rows into it; move that file aside "
            "to start fresh here"
        )
    if MIGRATION_FAILED_MARKER in message:
        return f"applying the index migrations failed: {message}"
    return f"the index could not be opened: {message}"


def _open_workspace_index(workspace_dir: str) -> tuple[VaultStore, IndexRecovery]:
    """**开库那一段**（P6）：开库前段闸 → 开库 → 迁移层 → 开库后段闸 → 绑身份 → 开库后再验。

    ★★ **次序是承重件**（下面那张调用清单，逐行照做）：

    | 步 | 做什么 | Why 在这个位置 |
    |---|---|---|
    | ① | `preflight_index_files` | **必须最先**：`sqlite3.connect` 会把不存在的库**当场建出来**（0 B → 4096 B，跑过）⇒ 先开库的话「库缺」那一整族判据（`verified-backup-unavailable` / `index-sidecars-require-recovery` / `index-restore-confirmation-required` / `historical-index-missing` / `empty-historical-index`）**全够不到**，其中两格还会翻成"静默放行" |
    | ② | `VaultStore.open` | 含**归属校验**（开库后第一句，"从不把自己的 schema 对象／行写进别人的库"）与 13 份迁移 |
    | ③ | `migrate_from_json` | 迁移层只跟"这库是不是我们的"打交道 ⇒ 排在身份那格闸**之前**（次序承重） |
    | ④ | `verify_index_identity` | 开库后段：只读身份那格（库内 `workspace_meta` vs 库外见证） |
    | ⑤⑥⑦ | `IndexRecovery` / `bind` / `assert_opened` | 备份与关机那一族的状态载体（构造不读库）；`bind` 把身份**两边各存一半**；`assert_opened` 防"开库的过程中索引被换掉" |

    ①④⑤⑥⑦ 里任何一步拒启（`WorkspaceIndexRecoveryRequiredError`）或开不了库
    （`MigrationFailedError` / `SchemaAheadError`）都**不吞**：翻成一条人话往外抛
    （"起不来不降级，喊出来让调用方决定"）——上层 `entry.main` 在
    `create_app(...)` 那一句再套一层 `VAULT_INDEX_START_FAILED_TEMPLATE`。
    """
    index_path = resolve_workspace_asset_index_path(workspace_dir)
    store: VaultStore | None = None
    try:
        # ① 之前先把工作区目录建出来：闸（与它内部的 `private_directory`）只建**工作区里面**
        # 的那几段（逐段 `mkdir`，`root` 本身不在它的射程里）、而"建工作区"
        # 本来就是**本仓加的一步**（"建工作区目录不是复用"）。
        # 它原本挂在 `VaultStore.__init__` 上（P1 的 `mkdir(parents=True)`）——次序一前移，
        # 那一步就够不到这一跳了：工作区不存在时闸会以 `FileNotFoundError` 撞上
        # `private_directory`，兜底翻成 `index-preflight-failed` ⇒ **首次部署（指向一个还不存在
        # 的目录）会被自己的闸拒之门外**（本文件跑过：`entry.main('<新目录>/canvas.json')` 拒启）。
        Path(workspace_dir).mkdir(parents=True, exist_ok=True)
        index_paths = preflight_index_files(workspace_dir)  # ① 开库前段：纯文件系统、不碰库
        store = VaultStore.open(workspace_dir)  # ② 开库（含归属校验 + 13 份迁移）
        migrate_from_json(store)  # ③ 旧 JSON 目录搬进库（返回值只做诊断，它自己记日志）
        verify_index_identity(store, index_paths)  # ④ 开库后段：只读身份那格
        recovery = IndexRecovery(store)  # ⑤ 备份 / 关机那一族的状态载体
        recovery.bind()  # ⑥ 绑身份（库内一行 + 库外见证一份）
        recovery.assert_opened()  # ⑦ 开库后再验
    except (  # noqa: BLE001 —— 这一族是"开不了库"的**全部**已知出口，见下一行的注释
        WorkspaceIndexRecoveryRequiredError,
        MigrationFailedError,
        SchemaAheadError,
        OverflowError,  # 整数装不进 SQLite 的 64 位（复核打回第 1 条；迁移器已拦大部分）
    ) as error:
        # 关掉半开的那条连接（与 `VaultStore.__init__` 里那个 `except` 同一个动作）：
        # 拒启之后还攥着文件锁的话，用户"把文件挪走再试"那一步会被自己挡住。
        # 关不掉只留日志——不许盖住"为什么起不来"。
        if store is not None:
            try:
                store.close()
            except Exception:  # noqa: BLE001 —— 退出路径，异常只落日志
                logger.warning(
                    "closing the vault index after a refused start failed", exc_info=True
                )
        raise VaultIndexStartupError(
            _VAULT_INDEX_REFUSED_TEMPLATE
            % (index_path, _vault_index_refusal_reason(error, workspace_dir))
        ) from error
    return store, recovery


@dataclass(frozen=True)
class _PreparedReplace:
    """锁内准备阶段的结果：冷加载的盘上画布与合并后的入站。"""

    disk: CanvasFile
    merged: CanvasFile


@dataclass(frozen=True)
class _CommittedReplace:
    """锁内提交阶段的结果：保存回执与变更集。"""

    result: ReplaceCanvasResult
    change: CanvasChangeSet


class Canvas:
    """一个 workspace 的画布文件：唯一写者 + 读取入口。"""

    def __init__(self, canvas_path: Path) -> None:
        self._canvas_path = Path(canvas_path)
        self._lock = AsyncMutex()
        self._fence = CanvasWriterFenceState()
        self._persistence = CanvasPersistence()
        # 备份与隔离区都挂在画布文件所在目录下（canvas-backups/、canvas-backups/rejected/）。
        self._backups = CanvasBackupStore(self._canvas_path.parent)
        # ── 资产索引库（`<workspace>/.stardust/index.sqlite`）：开库那一段 ──────────
        #
        # ★★ **次序是承重件**：`_open_workspace_index` 的 docstring 画了完整次序与每一步的理由
        # （下面那张调用清单，逐行照做）。这里只留三条要点：
        # ① 开库**前段闸必须最先**（`sqlite3.connect` 会把不存在的库当场建出来 ⇒ 先开库
        #    的话「库缺」那一整族判据全够不到）；② 迁移层排在开库**后段**闸之前；③ 拒启
        #    **不吞**、翻成一条人话抛出去（上层 `entry.main` 再套 `VAULT_INDEX_START_FAILED_TEMPLATE`）。
        # ⚠️ 一处**行为变化**（已记录）：原本 `Vault` 构造不读盘，现在
        # `Canvas` 一构造就碰盘（建工作区与 `.stardust/`、开库、跑迁移）——
        # "工作区还不存在"那一次实例化不再被放过，这正是"拒启就让它抛"要的形状。
        workspace_dir = str(self._canvas_path.parent)
        self._store, self._recovery = _open_workspace_index(workspace_dir)
        # 换 `Vault` 的实现：用**同一个** store（既有的那一格接缝）——`Vault` 的公开面
        # 一分不动、43 处调用点一处不改；同一个工作区从此只有一条连接（D4/D5）。
        self._vault = Vault(workspace_dir, store=self._store)
        self._cached: CanvasFile | None = None
        # 缓存所对应的磁盘指纹（mtime_ns, size）。None = "不知道这份缓存还配不配得上
        # 当前磁盘"，与"没有缓存"同样一律重读（`cachedCanvasFingerprint` 同义）。
        self._cached_fingerprint: tuple[int, int] | None = None
        # 缓存命中分支的尺寸清扫闸（`cachedCanvasSweptForSizes` 那一格
        # ）：冷加载链算过一次之后，缓存里**新出现**默认尺寸节点时补一次清扫。
        self._cached_swept_for_sizes = False
        # id 迁移别名注册表（`migratedNodeIdAliases`）。**消费方尚未落地**
        # （渲染端按旧 id 问节点的那条路由不在本仓库）——先记后接，已记录。
        self._migrated_node_id_aliases: dict[str, str] = {}
        # ★ P-323：表格内容的**瞬时**版本号（`tablePath` → epoch 毫秒）。
        #
        # Why 要有这一格：`tableRevision` 属 `constants.TRANSIENT_DATA_KEYS`——落盘时被
        # 裁剪摘掉，而缓存装的又是裁剪后的画布（`cachedCanvas = repairedCanvas` 的语义，
        # ）⇒ 它没有持久载体，只能靠这个进程内记录处活着。写路径记录
        # （`replace_table_node_content`），读路径由 `get_canvas` 在**副本**上贴回
        # （`table_node.attach_table_revisions`）。
        # Why 是**工作区**级状态（`rebind` 必须清）：版本号描述的是"这一份画布上的表"。
        self._table_content_revisions: dict[str, int] = {}
        # ★ P-329：文本内容的**瞬时**版本号（`data.path` → epoch 毫秒）。
        #
        # 与 `_table_content_revisions` 同族同理由（键是文件路径不是节点 id、缓存与盘上
        # 都不带、读面贴回）：写路径是三条文本写法（`update_text_node_content` /
        # `apply_text_node_edits` / `revert_text_node_edits`——这三条写路径各自那条带
        # `textRevision` 的 `canvas:updated` 没搬，P-329 补的就是生产者），外加文件 API
        # 直写那一跳（`announce_content_file_write`，P-330）。读路径由 `get_canvas`
        # 在**副本**上贴回（`text_node.attach_text_revisions`）。
        # Why 是**工作区**级状态（`rebind` 必须清）：版本号描述的是"这一份画布上的文本"。
        self._text_content_revisions: dict[str, int] = {}
        # 冷加载写盘基线的持有者（`coldLoadPersistenceBaseline` 服务字段的 Python 版，
        # ）：链 2 步写入 baseline、4a 步回写同一对象的
        # systemMutationIntent，链内写盘回调从这里读 coldLoad
        # ，冷加载收尾按  清掉。
        self._cold_load_baseline: dict[str, Any] = {}
        self._persisted_callback: Callable[[], None] | None = None
        # ★ 甲（链 1b）：「服务端自己写完了画布」的通知者（锁**外** await）。
        #   与上面那条的分工、判据与撤法见 `on_canvas_changed` / `_notify_canvas_changed`。
        self._canvas_changed_callback: Callable[
            [str, dict[str, Any] | None], Awaitable[None]
        ] | None = None
        # ★ 冷加载回执孤儿的出口（恢复编排接的那一跳）：`None` ＝ 未接（旧行为）。
        # 冷加载链会把收集到的 receiptOrphans 交到这里；同步回调（钩子位上没有 await）。
        self._receipt_orphan_handler: Callable[[list[Any]], None] | None = None
        # ★ 4-A：**单调递增**的落盘序号。增量帧的通知在锁外发出，两笔并发
        # 写可以交错到达（见 `CanvasChangeSet.sequence` 的 Why）；接收侧靠它丢过期帧。
        # 只涨不跌、`rebind` 不清（没有读者依赖"从 0 开始"；清掉反而给旧帧留活口）。
        self._canvas_change_sequence = 0
        # 冷加载链的资产适配（只读面，见 _ColdLoadAssets 的 Why）。
        self._cold_load_assets = _ColdLoadAssets(self._vault)
        # 节点详情的记忆化。**挂在服务上、由缓存失效一并清掉**（`canvasDetailGen`
        # 与 `nodeDetailMemo` 就在 Canvas 上，`invalidateCache` 里一起动，
        # ）——详情是"某个时刻的画布"的函数，
        # 画布一失效，按旧画布算出来的详情就必须跟着作废。
        self._detail_generation = 0
        self._detail_memo: dict[str, dict[str, Any]] = {}

    @property
    def vault(self) -> Vault:
        """这个工作区的资产库。

        Why 开一个口子：`vault.json` 现在装着**两样**东西（资产行与标签名册），
        而那些服务都归属于这个工作区。让调用方各建一个 `Vault` 是最坏的一种
        ——两个实例各带一份内存副本，谁先落盘谁把对方那一半覆盖掉。
        **工作区里同一个文件，只能有一个写者实例。**
        """
        return self._vault

    @property
    def vault_store(self) -> VaultStore:
        """索引库的持有者（`<workspace>/<内部目录>/index.sqlite` 那**一条**连接）。

        Why 开这个口子（P6 新增）：关机路径要 `close` 它，而 `Vault` 上**刻意没有**
        `close`（那会把它的公开面从 34 变成 35，越出口径）。
        `VaultStore` 是"唯一开库点"这个公开类型本身（不是句柄——它公开不出去连接）。
        """
        return self._store

    @property
    def index_recovery(self) -> IndexRecovery:
        """索引自我修复的状态载体（关机前那一跳 `prepare_shutdown` 要用）。

        Why 挂在服务上而不是让 `entry.py` 重新构造一个：`IndexRecovery` 的状态是
        **进程级**的（`sealed_backup` 那条早退让"一个进程一生只备一次"，
        同一条判据）⇒ 两个实例 = 两份状态 = 备份可能备两次。构造点只能有一个。
        """
        return self._recovery

    def on_persisted(self, callback: Callable[[], None]) -> None:
        """注册"内容真的落盘了"的通知（写成功之后才触发）。"""
        self._persisted_callback = callback

    def on_canvas_changed(
        self, callback: Callable[[str, dict[str, Any] | None], Awaitable[None]]
    ) -> None:
        """注册"**服务端自己**写完了画布"的通知——`canvas:updated`
        （事件名一族）在本仓的落点。

        回调**收两个实参**：
        - 第一格＝这次写的 `WriteSource`（帧上的 `origin`）；为什么要传它、以及本仓
          这一格的取值域与 origin 词表的差别，见 `agent_gateway.py` 的
          `CANVAS_UPDATED_ORIGIN_SOURCES` 那段注释（取值域只可能是 `"internal"` / `"mcp"`）。
        - 第二格＝`None` 或**生成来源**的增量载荷：`{"sequence": <int>, "version": <str>,
          "addedNodes"?: […], "addedEdges"?: […], "updatedNodes"?: […],
          "removedEdgeIds"?: […]}`（空桶不出现；`version` 是这一笔写完之后盘上那一版的
          版本凭证，P-258）。非生成写恒为 `None`——对端维持"整份重取"语义。
          判据见 `_generation_change_payload`（**只认三种持久证据，不按节点长相猜**）。

        **与 `on_persisted` 是刻意分开的两件，别合并**（判据不同、层次不同、时机不同）：

        | | `on_persisted` | `on_canvas_changed` |
        |---|---|---|
        | 谁算数 | **任意**写者（含渲染端保存） | **不含**渲染端那条路（`RENDERER_WRITE_SOURCE`） |
        | 什么时候 | 锁**内**、同步、紧跟落盘 | 锁**外**、`await`（要出网） |
        | 给谁用 | 本模块的观察面（测试） | 传输层（`/ws` 广播，`server/app.py` 装配处接） |

        判据三条与撤法见 `_notify_canvas_changed`。**不注册**时本服务一个字节都不多发
        （默认 `None`）——生产装配点是 `server/app.py` 的 `create_app`。
        `rebind`（换工作区）**不清**这个回调：它挂的是"谁去通知"，不是"哪个工作区的画布"
        ——与 `_persisted_callback` 在那一处被清掉不是矛盾（那条是随旧画布建的观察面）。
        """
        self._canvas_changed_callback = callback

    def set_receipt_orphan_handler(
        self, handler: Callable[[list[Any]], None] | None
    ) -> None:
        """接上冷加载回执孤儿的出口（恢复编排在 lifespan / 切工作区时调）。

        Why 单独一口而不是构造参数：`Canvas` 的构造签名被大量对照用例钉着，
        而且恢复服务握着的正是这个实例——后接最省。`None` ＝ 退回到"只收集不外发"
        （`cold_load.py` 那一跳只在钩子非 None 时调，形状不变）。
        """
        self._receipt_orphan_handler = handler

    async def _notify_canvas_changed(
        self, source: WriteSource, result: ReplaceCanvasResult, change: CanvasChangeSet
    ) -> None:
        """`replace_canvas` 收尾那一跳：服务端自己写完画布 ⇒ 通知别的客户端（`canvas:updated` 帧）。

        三条判据（缺一条都不发）：

        1. **真落了盘**（`result.skipped` 为假）——每一次 emit 都紧跟一次写盘，且 emit
           前有"确实变了"的守卫（`if (addedNodes.length > 0 || …)`）；
        2. **不是渲染端那条路**（`source` 不是 `RENDERER_WRITE_SOURCE`）——渲染端保存
           **只在网关自己 reconcile 出了改动时**才 emit（`origin: "reconcile"`，
           那条路的整个形状是"把被拒候选并回 last-good"）。
           "网关自己改没改"这个量本仓写路径上没有对应的量 ⇒ 取保守边：**不发**。
           代价（照实记）：服务端在渲染端保存时做的归一化/裁剪/别名修复若真的改了内容，
           别的页面不会因此被通知——已记录在案；
        3. **有订阅者**（装配层没接就不做事）。

        Why 在锁**外**（调用点＝`replace_canvas` 的 `async with` 之后）：这一跳要 `await`
        websocket 写。`emit` 若在锁内**同步**执行（EventEmitter2 的出网由 ws 库排队，那不是本仓的模型）；
        本仓复用那个位置就等于把全工作区唯一那把画布锁按在一段 I/O 上——本文件 `replace_canvas`
        的 docstring 已经立了这条口径（"在里面等 I/O 会把这把唯一的画布锁按在一段不可控的
        时长上，其余读写全部排队"）。

        Why 通知失败**不让保存失败**：画布这时已经落盘了，这一跳只是"告诉别人"；让它抛出去
        会把一次成功的保存变成 500，客户端据此以为没存上（比不广播更坏）。照本仓"不许静默
        失败"记一条 warning 带栈。

        ★ 4-A：**生成来源带增量载荷，非生成来源仍只发 `origin`**。
        乱序风险与承重前提见 `_generation_change_payload` 与 `CanvasChangeSet.sequence`：
        增量帧带单调序号，接收侧丢弃过期帧；这一跳仍留在锁外（不做锁内出网）。
        """
        if result.skipped or source == RENDERER_WRITE_SOURCE:
            return
        callback = self._canvas_changed_callback
        if callback is None:
            return
        # 判"是不是生成来源"要查资产库（阻塞 I/O）⇒ 放在锁外；查不到就按非生成办
        # （宁可不合并，也不把一份猜出来的桶发给对端）。
        payload = await self._generation_change_payload(source, change)
        # ★ P-258：增量帧带**这一笔写完之后**的版本凭证。生成是服务端写，
        # 接收侧走就地合并、不重新 GET ⇒ 没有这张凭证，下一次保存必带旧 base 撞
        # 409 `CANVAS_STALE_VERSION_REJECTED`（E73 现场）。
        #
        # Why 用 `result.version` 而不是出锁后再算一次 `canvas_version(self._cached)`：
        # 通知在锁外发出，两笔并发写可以交错——后一笔写会换掉 `self._cached`，那时再算
        # 出来的版本就**不属于这一帧的桶**了。`result.version` 是在同一段临界区里算的
        # （`_persist_pipeline` 的返回值），与 `change.sequence`/桶同源。
        if payload is not None and result.version is not None:
            payload = {**payload, "version": result.version}
        await self._emit_canvas_changed_payload(source, payload)

    async def _emit_canvas_changed_payload(
        self, source: WriteSource, payload: Mapping[str, Any] | None
    ) -> None:
        """把一帧交给传输层。**两条路共用**：`_notify_canvas_changed`（普通/生成写）
        与 `_announce_version_advance`（`notify=False` 写口的版本补帧）。

        Why 抽出来：两条路"该发什么"的判据不同，但"怎么发、失败怎么办"必须同一条
        ——通知失败不许把一次**已落盘**的保存变成失败（画布已经写完了，这一跳只是
        "告诉别人"），同时要留 warning 带栈（禁止静默失败）。
        """
        callback = self._canvas_changed_callback
        if callback is None:
            return
        try:
            # 第一实参＝写者（对端那一帧的 `origin`）；第二实参＝增量载荷或 None。
            await callback(source, payload)
        except Exception:  # noqa: BLE001 —— 见 `_notify_canvas_changed`：失败不改保存结局
            logger.warning("canvas-changed notification failed", exc_info=True)

    async def _announce_version_advance(
        self, source: WriteSource, result: ReplaceCanvasResult
    ) -> None:
        """★ P-258：`notify=False` 的写若**真推进了版本**，补发一帧。

        Why：这些写口（节点回执的写与清）不发 `canvas:updated`
        ，但**版本照样前进**。生成完成链的写序是
        「物化（发帧，带 V2）→ 清回执（V3、无帧）」——那一帧发出去就已经旧了
        （E76 0.3.2 跑过：seq13 帧、客户端原样采纳、保存仍 409
        `CANVAS_STALE_VERSION_REJECTED`，事后 GET 版本领先 ≥2 版、全程仅 2 帧）。
        ⇒ 每一笔真写盘的回执跳，末尾补一帧 `{sequence, version, …桶}`：脏页面走
        增量合并时顺带把保存凭证换发掉，不必等用户下一次操作。

        没写盘（`skipped`）＝版本没动，没有可宣布的东西 ⇒ 不发。
        `sequence` 与桶必须取**锁内**算好的那一份（`result.change`）：通知在锁外，
        两笔并发写可以交错，出锁再读服务序号会张冠李戴。
        """
        if result.skipped or result.change is None or result.version is None:
            return
        payload: dict[str, Any] = {
            # ★ P-387：增量帧必须带来路标记（网关那一层是硬校验）。回执两跳本身属于
            # 生成链，调用点已声明 `generation`；这里原样透传，不另外猜。
            "changeOrigin": result.change.change_origin,
            "sequence": result.change.sequence,
            "version": result.version,
            **result.change.buckets,
        }
        await self._emit_canvas_changed_payload(source, payload)

    async def _announce_table_content_changed(self) -> None:
        """★ P-323：`.htable` 换了、`canvas.json` 一个字节没变——补发一帧。

        Why 需要单独一帧：`_notify_canvas_changed` 的判据①是"真落了盘"
        （`result.skipped` 为假），而去重判的是**画布字节的哈希**
        （`stable_canvas_hash`）——`.htable` 是画布之外的文件，不在其中。只改表内容时
        保存被判等价、跳过 ⇒ 前序一帧都不发 ⇒ 对端既没有新画布可并、也没有理由重取
        （P-323 的第一半；第二半＝`get_canvas` 的 `attach_table_revisions`）。

        Why 载荷是 `None`：非生成写的老口径就是"整份重取"（见 `on_canvas_changed`）。
        重取回来的节点由读面贴回 `tableRevision`——两半合起来，客户端才真的知道
        "这一格变了"。不做增量桶：干净页那条重取路径本来也不并桶，发桶是白算。

        Why 失败不在这里兜：`_emit_canvas_changed_payload` 已按既有口径记 warning
        （画布与 `.htable` 都已落盘，通知只是"告诉别人"，不许反过来把保存变成失败）。
        """
        await self._emit_canvas_changed_payload(INTERNAL_WRITE_SOURCE, None)

    async def _announce_text_content_changed(self) -> None:
        """★ P-329：`.md` 换了、`canvas.json` 一个字节没动——补发一帧。

        与 `_announce_table_content_changed` 同族，形状不同：表格那条路的画布写还会过
        `replace_canvas` 的去重（判等价时**可能**发帧），文本这三条写法**压根不落
        `canvas.json`**（这条路径不经过 `persistLocked`）——所以这里
        没有"去重跳没跳"那一格，写成功就**必须**自己发，否则对端连"去重取"的理由都没有
        （P-329 的第一半；第二半＝`get_canvas` 的 `attach_text_revisions`）。

        Why 载荷是 `None`：非生成写的老口径就是"整份重取"（见 `on_canvas_changed`）。
        重取回来的节点由读面贴回 `textRevision`——两半合起来，客户端才真的知道
        "这一格变了"。

        Why 失败不在这里兜：`_emit_canvas_changed_payload` 已按既有口径记 warning
        （`.md` 已经落盘，通知只是"告诉别人"，不许反过来把保存变成失败）。
        """
        await self._emit_canvas_changed_payload(INTERNAL_WRITE_SOURCE, None)

    async def announce_content_file_write(self, rel_path: Any) -> None:
        """★ P-330：文件 API **直写**的内容文件 ⇒ 记录 revision 并补发一帧。

        Why 需要这一口：表格/文本编辑器保存走 `PUT /api/files/content` **直写**
        `.htable` / `.md`，绕开画布服务——`_table_content_revisions` /
        `_text_content_revisions` 不更新、一帧不发 ⇒ 最常见的编辑路径在别的窗口里
        看不到变化（P-330）。路由在 `write_content_op` **成功之后**调这里；记录先于
        发帧（帧出去对端就可能立刻 GET，同 P-323/P-329 的次序理由）。

        Why 按扩展名分流、别的文件一律不做：版本号记录处只有表格（`.htable`）与文本
        (`.md`) 两族；写一个与节点无关的文件既没有 revision 可推进、也不该把别的窗口
        全部叫起来重取（接缝反格
        `tests/seam/test_file_content_revision_reaches_client_seam.py` 的 `.txt` 格钉着）。
        扩展名**精确匹配**小写：节点身上的 `tablePath` / `path` 都来自本仓自己的
        派生（`new_table_path` / `ensureMdName`），恒为小写——大小写变体不是任何节点
        引用的形状。

        Why 键把反斜杠归一成正斜杠：记录处的键对着节点 `data` 里的 POSIX 形路径
        （`data.tablePath` / `data.path`）；Windows 形的入参写的是同一个文件，
        记成另一个键就永远贴不回去。

        Why 失败不在这里兜：`.md`/`.htable` **已经落盘**（调用点在写成功之后），
        通知只是"告诉别人"——`_emit_canvas_changed_payload` 按既有口径记 warning，
        不许反过来把一次成功的保存变成 500。
        """
        # 防御：DTO 闸保证 path 是字符串，但这是公开方法——形状不对记日志退回，
        # 不许把已成功的文件写变成失败（工程规范第 5、7 条）。
        if not isinstance(rel_path, str) or not rel_path:
            logger.warning(
                "announce_content_file_write ignored a non-path argument: %r", rel_path
            )
            return
        normalized_path = rel_path.replace("\\", "/")
        if normalized_path.endswith(TABLE_FILE_EXTENSION):
            self._table_content_revisions[normalized_path] = now_millis()
            await self._announce_table_content_changed()
        elif normalized_path.endswith(TEXT_FILE_EXTENSION):
            self._text_content_revisions[normalized_path] = now_millis()
            await self._announce_text_content_changed()

    async def _generation_change_payload(
        self, source: WriteSource, change: CanvasChangeSet
    ) -> dict[str, Any] | None:
        """这一笔算不算生成/执行链的写；算 ⇒ 出网载荷（序号＋非空桶），不算 ⇒ `None`。

        判据（**三种持久证据，任一成立**；不按"节点长得像生成产物"猜）：

        1. **生成状态翻转**：同 id 节点是生成四类之一，且 `data.status` 真的从/到
           `GENERATION_STATUS_VALUES` 里的某个值——这是占位卡"生成中 → 失败/排队"那条路
           （`placeholder_lifecycle.py` 写的就是它）；
        2. **新登场的占位卡**：新增节点 `type == "placeholder"` 且状态落在生成状态集里
           （`create_placeholder` 的产物， 缺省 generating）；
        3. **生成产物入册**：新增资产节点的资产行 `metadata.source_tool == "comfyui"`
           ——`CanvasMaterializer._enroll` 写下的那一格（`canvas_materializer.py`）。
           用户上传/导入的资产行是别的来源标记 ⇒ 不在此列（"只对生成来源"的牙）。

        第 3 条要读资产库：一次 `asyncio.to_thread` 把这一批 id 查完（不在事件循环里
        逐条 I/O，也不在画布锁内查）。查库失败只记 warning ⇒ 当作非生成（整份重取那条
        老路仍然安全，绝不会把一份猜的桶发出去）。

        ★ P-387：**判"发不发桶"与判"是不是生成"不是同一件事**。
        第 3 条只表明"这批新卡是 comfyui 产物"——用户跨窗口粘贴一批旧生成卡同样成立。
        所以载荷里另带 `changeOrigin`：
        - 第 1/2 条是**结构性**生成证据 ⇒ 恒 `generation`；
        - 第 3 条要看调用点声明的来路（`change.change_origin`，默认 `user`）；
        - 前端只按这个标记决定要不要闪"生成完成"（`generationArrival.ts`）。
        桶照发（别的窗口要就地合并）——**"不闪"不等于"不更新"**。
        """
        if source != INTERNAL_WRITE_SOURCE or not change.buckets:
            return None
        structural_generation = (
            change.generation_status_changed or change.generation_placeholder_added
        )
        is_generation = structural_generation
        if not is_generation and change.added_asset_ids:
            try:
                source_tools = await asyncio.to_thread(
                    self._asset_source_tools, change.added_asset_ids
                )
            except Exception:  # noqa: BLE001 —— 查库不是主事：失败退回非生成路径
                logger.warning("canvas change classification failed", exc_info=True)
                source_tools = frozenset()
            is_generation = GENERATION_ASSET_SOURCE_TOOL in source_tools
        if not is_generation:
            return None
        # 结构性证据压过调用方声明（状态翻转/占位卡登场只可能来自生成链）；第 3 条
        # 没有结构证据，来路以调用点为准。
        change_origin = (
            CHANGE_ORIGIN_GENERATION
            if structural_generation or change.change_origin == CHANGE_ORIGIN_GENERATION
            else CHANGE_ORIGIN_USER
        )
        return {
            "changeOrigin": change_origin,
            "sequence": change.sequence,
            **change.buckets,
        }

    def _asset_source_tools(self, asset_ids: Sequence[str]) -> frozenset[str]:
        """这一批资产的 `metadata.source_tool` 取值（**阻塞**，由调用方丢线程池）。

        Why 一批一次：一次落盘里新增的资产节点通常一到几张；逐条 `await to_thread` 会在
        事件循环上排一串往返。这里在**一个**线程任务里顺序查（库是本地点查，毫秒级）。
        单条查失败只跳过那一条——"这行读不到"不等于"整批不是生成产物"，但也绝不据此
        认定它是（返回的集合里没有 comfyui 就走非生成）。
        """
        tools: set[str] = set()
        for asset_id in asset_ids:
            try:
                row = self._vault.get(asset_id)
            except Exception:  # noqa: BLE001 —— 单行读失败不拖垮整批判定
                logger.warning("asset lookup failed for canvas change: %s", asset_id, exc_info=True)
                continue
            metadata = row.get("metadata") if isinstance(row, Mapping) else None
            if isinstance(metadata, Mapping):
                tool = metadata.get("source_tool")
                if isinstance(tool, str):
                    tools.add(tool)
        return frozenset(tools)

    def rebind(self, canvas_path: Path) -> None:
        """就地换到另一份画布（**同一个服务对象**，画布工作区切换用）。

        出处与取舍（本仓新增：换工作区＝**换一个网关进程**，
        由 `allocatePort(folderPath)` 在进程启动时分配；本仓无壳 ⇒ 折进网关，
        见 `server/projects.py`）。

        **Why 必须"就地换"、不能"换一个新服务对象"**：`create_app` 里那些路由**闭包
        捕获**了服务对象（`server/app.py` 的读画布/存画布/节点摘要/节点搜索/节点详情/
        资产计数 六处 ＋ `create_small_routes(service)` 那一族），`app.state.canvas_service`
        只是**另一条**读法。换对象 = 一半消费者跟着走、另一半留在原地——真跑形态是
        "`GET /api/workspace` 已经是新格、`GET /api/canvas` 还在旧格"（本包 8123 实机
        探针第一版就撞上它）。就地换 ⇒ 两条读法一起走。

        **次序（承重，别调）**：**先开新、后收旧**——新库起不来（恢复必需／迁移拒搬／
        schema 领先那一族）时抛出去，本对象**一个字节都没动**（旧的 store/vault/画布
        路径原样在役）。反过来先收旧的话，一次拒启会把服务留在"库已关、路径还是旧格"
        的残骸上，而它只是**一个 HTTP 请求**触发的。

        旧的那一份照**关机那套口径**收尾（`IndexRecovery.prepare_shutdown` → `close`，
        与 `entry.shutdown_workspace_index` 同一个次序、同一个理由）：备份失败只记日志，
        但**仍要关库**——不然那条连接会攥着旧工作区的库文件活过整个进程。

        保留不动的两件（**判断，不是漏**）：
        - `_lock`：它是"这一个服务实例的写者锁"，换画布不换写者——换掉它等于在可能有
          在途写的时候给自己发第二把锁；
        - `_fence`（写入序号水位）：序号只涨不跌，留着只会更保守；清掉反而可能让一个
          客户端的两发保存都被受理（它记的是"见过 / 已落盘的最高序号"）。

        ⚠️ 调用方负责**先停事件源**（`entry.dispose_workspace_watcher`）：本方法只换
        服务自己，监听器/回收站那几件进程级绑定由 `boot_workspace` 一族重绑。
        """
        target = Path(canvas_path)
        workspace_dir = str(target.parent)
        # ① 先开新：抛在这里 ⇒ 本对象一个字节没动（见 docstring 的次序 Why）
        store, recovery = _open_workspace_index(workspace_dir)
        # ② 新库已经在手，现在才收旧的那一份（照关机口径：先静默写者，再关连接）
        previous_store, previous_recovery = self._store, self._recovery
        try:
            previous_recovery.prepare_shutdown()
        except Exception as error:  # noqa: BLE001 —— 退出路径的口径：备份失败只 warn
            logger.warning(
                "the previous workspace's index backup failed during rebind: %s", error
            )
        try:
            previous_store.close()
        except Exception as error:  # noqa: BLE001 —— 同上：关不掉也得把这次换绑走完
            logger.warning("closing the previous workspace's index failed during rebind: %s", error)
        # ③ 换上新的（缓存一族全部作废：画布换了，按旧画布算出来的一切都不再成立）
        self._canvas_path = target
        self._store = store
        self._recovery = recovery
        self._vault = Vault(workspace_dir, store=store)
        self._backups = CanvasBackupStore(self._canvas_path.parent)
        self._cold_load_assets = _ColdLoadAssets(self._vault)
        # 持久化去重基线与自己那份记忆**必须**跟着换（它的 docstring：留着上次哈希的是
        # "这一份画布文件的写者"——新文件 ⇒ 新写者，留着就是拿别人的记忆替磁盘做决定）
        self._persistence = CanvasPersistence()
        self._cached = None
        self._cached_fingerprint = None
        self._cached_swept_for_sizes = False
        self._migrated_node_id_aliases = {}
        # 表格版本号也是"这一份画布上的表"的事实 ⇒ 随画布一起换（与 `_cached` 同组）。
        self._table_content_revisions = {}
        # 文本版本号同理（P-329）：版本号描述的是"这一份画布上的文本"。
        self._text_content_revisions = {}
        self._cold_load_baseline = {}
        self._persisted_callback = None
        self._detail_generation = 0
        self._detail_memo = {}
        logger.info("canvas service rebound to %s", target)

    # ── 读路径 ──────────────────────────────────────────────────

    async def get_canvas(self) -> CanvasFile:
        """读整个画布。**与保存串行**（Task 8 定）。

        Why 取锁：读与写在同一个事件循环里**可以交错**——读在
        `asyncio.to_thread(self._read_bytes, ...)` 处让出事件循环，一次并发保存恰好
        能在这段时间里完成落盘、更新缓存并推进去重基线；读恢复后会把**它读到的旧**
        字节装成缓存（此后 GET 一直返回旧内容，而盘上是新内容）并用旧内容当持久化
        去重基线（"与磁盘相同"的那次保存反而被判成变了）。取锁之后，一次读要么在
        保存之前看到旧状态、要么在保存之后看到新状态，没有"半新半旧的缓存"。

        Why 写路径不经过这里：`replace_canvas` 已经在锁内，而 `asyncio.Lock` 不可重入
        ——在锁内再取一次会永久挂住（唯一的写者被自己挡住）。它走
        `_load_canvas_unlocked`。

        ★ P-323：返回前把**表格内容的瞬时版本号**贴回节点
        （`attach_table_revisions`，记录处＝`_table_content_revisions`）。
        ★ P-329：文本内容同理再贴一跳（`attach_text_revisions`，
        记录处＝`_text_content_revisions`）。
        Why 必须在**读面**补这一跳：两类版本号落盘都会被裁剪摘掉、缓存里又没有，
        而客户端的重读 effect 判的正是这一格的变化——不贴回，"外部改表/改文后卡面刷新"
        永远不成立。贴的是**副本**：`_cached` 保持"盘上那份（裁剪后）"的形状不变。
        """
        async with self._lock.acquire():
            canvas = await self._load_canvas_unlocked()
        return attach_text_revisions(
            attach_table_revisions(canvas, self._table_content_revisions),
            self._text_content_revisions,
        )

    def _invalidate_cache(self) -> None:
        """丢掉内存里的画布与它的指纹。（`invalidateCache` 的 Python 版）

        Why 指纹必须跟着一起丢：留着它，下一次询盘会拿"上一份内容"的指纹去比对一个
        已经换过的文件——比中就装回过期快照，而这正是这一步要防的事。

        Why 去重基线也一起丢：它记的是"上次**我**落盘的内容"。画布文件在
        外部被删掉之后，这份记忆就不再对应磁盘上的任何东西——此时再来一份与记忆原样节
        相同的内容，会被判成"没变"而跳过，**盘上仍然没有文件**。首轮修复只在 docstring
        里记录了这处差异，第二次修复补齐实现。
        """
        self._cached = None
        self._cached_fingerprint = None
        # 尺寸清扫闸跟着缓存一起丢（`invalidateCache` 同样清它）：
        # 它描述的是**那一份缓存**，缓存换了人，闸自然作废。
        self._cached_swept_for_sizes = False
        self._persistence.clear_hash()
        # Why 世代号自增而不是清空字典就完事：详情缓存键里带着世代号，自增之后
        # **旧键天然不再命中**，连"清干净没有"这件事都不必依赖（清空是为了回收内存）。
        # 只清不加世代号的话，一个正在途中的调用可能算完旧画布又把结果塞回来。
        self._detail_generation += 1
        self._detail_memo.clear()

    async def delete_nodes(self, node_ids: list[str]) -> dict[str, Any]:
        """批量删节点，并回一份边差。

        三处要说的：

        1. **意图是 `explicit-node-delete`，且 `allow_high_blast=True`**。
           这两个字段不是装饰：第二道闸要靠它认"这次删除是被授权的"。
           用户在界面上点"删掉这 30 个节点"就是一次大删，而它是**明确**的——
           所以带 `allowHighBlast` 直接放行，不再弹二次确认。
           `explicit-node-delete` 也在 `HIGH_BLAST_SYSTEM_REASON_ALLOWLIST` 里。

        2. **变换在锁外做，落盘走 `replace_canvas`（它自己取锁）。** 这中间有一个窗口：
           读到的画布可能已经被别人改过。**代价是可接受的，而且方向安全**——
           后面那道闸拿磁盘基线一比，我们没举证的删除会被判成"证据不足"而 **409**。
           换句话说冲突表现为一次拒绝，不是一次改坏。记为已知差异。

        3. **`skipped` 不参与返回**：调用方要的是"删了哪些"，不是"盘上有没有变"。
        """
        canvas = await self.get_canvas()
        outcome = delete_nodes(canvas, node_ids)
        if not outcome["removedNodeIds"]:
            return {"removedNodeIds": [], "removedEdgeIds": []}
        await self.replace_canvas(
            canvas=outcome["canvas"],
            source="internal",
            system_mutation_intent={
                "operationId": str(uuid.uuid4()),
                "reason": "explicit-node-delete",
                "removedNodeIds": outcome["removedNodeIds"],
                "removedEdgeIds": outcome["removedEdgeIds"],
                "allowHighBlast": True,
            },
        )
        return {
            "removedNodeIds": outcome["removedNodeIds"],
            "removedEdgeIds": outcome["removedEdgeIds"],
        }

    async def split_sub_images(
        self, node_id: str, image_ids_to_split: list[str]
    ) -> dict[str, Any]:
        """把多图组里的子图拆成独立的可见节点，回 `{splitNodeIds, removed}`。


        四处要说的：

        1. **落盘走的是 `CANVAS_NON_DESTRUCTIVE_WRITE` 那个哨兵**。
           那个常量不是一套分级系统，是两行 `{kind:"non-destructive"}`，全库唯一读者
           在 `persistLocked` 的一行三元，语义只有
           "**这次内部写入不带 `systemMutationIntent`**"。所以这里就是
           `replace_canvas(source="internal")` 不传 intent——**没有别的意思可表达**。
           拆子图不动节点集合（节点原地改，边只增不减），第二道闸的 `missing_*` 天然为空
           （shrink_guard 的 `if not missing_node_ids and not missing_edge_ids` 那一条），
           本来也不需要举证。

        2. **一个都没拆出来就不写盘**（三条早退路：`!main`、`!groupId`、认不出目标）。判断依据是空名单而不是"画布没变"——写一次再由持久化层
           判成没变，与压根不写，在排障时指向两回事。

        3. **变换在锁外做，落盘走 `replace_canvas`（它自己取锁）**：与 `delete_nodes`
           同一个已知差异。这里的窗口代价更小——拆子图不让任何节点的 id 消失，
           两道闸不会因为"读了旧画布"而拒；真发生并发，最坏是这一份拆分被后写的
           一份覆盖（用户的两次操作里保留一次），不是把画布改坏。

        4. **这一步后面还有两样，都没有接入点，本轮不搬**：`markServerDetach`
           （`isStaleReattach` 那一族一条没搬，见任务队列）与
           `canvas:updated` 广播（`/ws` 端点已建（聊天窗口第一包，`server/agent_gateway.py`），但**这一步仍不搬**——它的消费端还没建：广播接线与渲染端 WS 客户端（缺口单 #1）都不在；★ 该跳的语义只是一次 `eventBus.emit("canvas:updated", {type:"canvas_updated", updatedNodes, addedEdges?, origin?})`，真正的 WS 推送在 `AppGateway.afterInit` 的订阅族——所以"没有 WebSocket"从来不是这一跳唯一缺的东西）。
           广播要带的那两个字段（`updatedNodes` / `addedEdges`）因此在返回值里
           **也不出现**——出网形状只有 `{splitNodeIds, removed}`
           ，多带一个键就是合约差异。
        """
        canvas = await self.get_canvas()
        outcome = split_sub_images(canvas, node_id, image_ids_to_split)
        if not outcome["splitNodeIds"]:
            return {"splitNodeIds": [], "removed": 0}
        await self.replace_canvas(canvas=outcome["canvas"], source="internal")
        return {
            "splitNodeIds": outcome["splitNodeIds"],
            "removed": outcome["removed"],
        }

    @property
    def workspace_dir(self) -> Path:
        """画布文件所在目录 = 工作区根。（资产路径、备份目录都相对它。）"""
        return self._canvas_path.parent

    def media_node_deps(self) -> MediaNodeDeps:
        """给三条摆放路由（`media-node` / `file-node` / `add-node`）用的依赖包。
        （资产来源收敛在一个仓库对象上）

        资产行来自 `<workspace>/vault.json`（`Vault`）。这一层的要求只有
        `assets.getByPath(path)`与 `assets.get(assetId)`
        两句，**两条不是彼此的别名**——键的形状不同（POSIX 相对路径 / 资产 id），
        所以这里是两张表而不是一张。

        两张表取自**同一次快照**（`Vault.snapshot`），不是各取一次：分成两次取的话，
        中间落进一次写入就会让两张表分叉——按路径查的那条路回一个假 404「这个资产没
        入过库」，而资产就在库里。

        取的是**那一刻的视图**（每条查询真的打一次库）：`media-node` 一次请求
        查一次，查完即用；一个请求中途新入册的资产不进这一次的视图。快照也顺带
        断开了"调用方隔着 `deps` 改到库里那一行"这条路。

        **空库是正常状态**：查不到的行就抛 NotFound（NotFound 那一支），那不是缺陷——`Vault` 读不出来（文件损坏）才抛异常。
        """
        snapshot = self._vault.snapshot()
        return MediaNodeDeps(
            asset_by_path=snapshot.by_path,
            asset_by_id=snapshot.by_id,
        )

    async def create_media_node(
        self,
        asset_path: str,
        *,
        position: Mapping[str, Any] | None = None,
        source_node_ids: Any = None,
        allow_duplicate: bool = False,
        deps: MediaNodeDeps | None = None,
    ) -> dict[str, Any]:
        """把一个已入 vault 的媒体资产投影成画布节点。
        （**`CanvasMcpWriteService.createMediaNode`，**——路由真的调的那一个；
        孪生 `Canvas.createMediaNode` 在 ，两者只差一层委托，
        见 `media_node` 模块头那段描述。别按  去核这一支。）

        返回 `{nodeId, assetId, assetType, reused}`。

        四步，顺序承重：

        1. **路径归一 → 查 vault**。归一排在查之前：vault 的
           `path` 列只存 POSIX 且是精确匹配，不归一会**静默地**查不到。
        2. **类型白名单**：只有 image / video / audio 能当画布媒体。
           `text` / `table` 走各自的写节点接口——它们是**创作出来的内容**，不是投影。
        3. **幂等去重**（默认开）：资产已经在画布上有主节点时回那个节点、`reused: true`，
           不再叠一张。**这一格不建节点，但来源边照样补**
           ——调用方要的是链接，不是第二张卡。
        4. **建节点**（`build_media_node`）：落位 → 尺寸 → data → 追加 → 补边。

        Why 落盘走 `replace_canvas(source="internal")` 且**不带 `systemMutationIntent`**：
        这一句等价于 `persistCanvas(updatedCanvas)` 且不传任何 options，
        于是 `source` 落到 `options2.source ?? "internal"` 的默认值、
        那份 intent 缺席。这条路径是**纯新增**（节点只多不少、边也只多不少），
        第二道闸本来就不会拦——不带意图是它的真实形状，不是省事。

        Why 不自己取锁：与 `delete_nodes` / `split_sub_images` 同一个已知差异——
        变换在锁外做、落盘走 `replace_canvas`（它自己取锁）。中间那个窗口里画布可能
        已被别人改过，代价是"后写的那一份覆盖先写的"（一次操作里保留一次），
        **不是把画布改坏**：两道闸拿磁盘基线一比，坏形状与丢 id 都会被拒。

        `deps`：资产行的来源。不传就走 `media_node_deps`（工作区那个 vault 的
        快照）；传了就用传的——**测试打桩与"换一个库"这两个用途都靠它**。

        **这一步后面还有两样，我们都没有接入点**（照实记录，不半搬）：

        - `confirmPlacementMaterialization(materialized)`（重放被压住的资产事件）：
          被压住的资产事件。它的入参**只在锚点那一支才有值**，而那一支我们明确报错
          （`resolve_placement_lookup_path`）；没有值进来时这一支本来就是空转
          （`if (!materialized) return;`）——所以这条路上它本来也不做事。
        - `pendingGatewayNodeAcks.add(newNode.id)`：渲染端回声去重账本。
          那套东西（`isStaleReattach` 一族）本仓库一条没搬，见
          「写入分级与广播」的调研记录。
        """
        resolved_deps = self.media_node_deps() if deps is None else deps
        lookup_path = resolve_placement_lookup_path(
            to_posix_relative(self.workspace_dir, asset_path)
        )
        asset = resolved_deps.get_asset_by_path(lookup_path)
        asset_id = asset.get("id") if isinstance(asset, Mapping) else None
        # Why 连 id 一起判：资产行**是外部输入**（vault 是另一套存储）。一个没有可用
        # id 的行摆不上画布——没有 id 的节点在去重、血缘、详情三条路上都是个洞。
        if not isinstance(asset_id, str) or asset_id == "":
            raise AssetNotTrackedError(lookup_path)
        asset_type = asset.get("type")
        if asset_type not in MEDIA_ASSET_TYPES:
            raise AssetNotPlaceableError(asset_type)

        canvas = await self.get_canvas()
        if not allow_duplicate:
            primary_id = primary_node_id(canvas, asset_id)
            if primary_id:
                # `if (opts.sourceNodeIds)`——JS 真值，空数组**为真**。
                if source_node_ids_supplied(source_node_ids):
                    linked = ensure_derivation_edges(canvas, source_node_ids, primary_id)
                    if linked["addedEdges"]:
                        await self.replace_canvas(canvas=linked["canvas"], source="internal")
                return {
                    "nodeId": primary_id,
                    "assetId": asset_id,
                    "assetType": asset_type,
                    "reused": True,
                }

        outcome = build_media_node(canvas, asset, position, source_node_ids)
        await self.replace_canvas(canvas=outcome["canvas"], source="internal")
        return {
            "nodeId": outcome["node"]["id"],
            "assetId": asset_id,
            "assetType": asset_type,
            "reused": False,
        }

    async def create_file_node(
        self,
        asset_path: str,
        *,
        position: Mapping[str, Any] | None = None,
        source_node_ids: Any = None,
        allow_duplicate: bool = False,
        view_mode: Any = None,
        width: Any = None,
        height: Any = None,
        deps: MediaNodeDeps | None = None,
    ) -> dict[str, Any]:
        """把一个已入 vault 的**非媒体**文件资产投影成画布节点。

        返回 `{nodeId, assetId, fileType, viewMode, size, reused}` + 可选 `warnings`
        （可选）。

        六步，顺序承重：

        1. **路径归一 → 查 vault → 类型闸**：只有 `file` 能走这条路
           ——与 `create_media_node` 的白名单**正好互补**。
        2. **算样式与尺寸**：这是与 media-node 第一处结构性差别，
           尺寸**不由资产比例决定**，由 `viewMode` + 宽高决定（见 `file_node`）。
        3. **幂等去重**（`allowDuplicate` 关掉时）：资产已经在画布上有主节点时，
           **去看那个节点记的形状**，而不是无脑回它。
        4. **形状提示与既有形状不同 → 原地升级**：改 `size` 与
           `data.viewMode`，不追加节点。**这一格只有在调用方给了形状提示、且解析结果
           与既有形状确实两样时才发生**（`callerProvidedShape` 与 `shapeDiffers`
           两个判据）。
        5. **没有落位点就自己找一个**：用的是**解析出来的那个
           尺寸**（卡片 350×76 / 预览 820×480），不是资产的原始比例——与 media-node
           那一格（用 `defaultNodeSizeForKind`）的取值本来就不同。
        6. **建节点**（`build_file_node`）：带着 `extraData: {viewMode}` 与
           `sizeOverride: size` 去调那一族，落位键照旧写死 `workflow`。

        ⚠️ **第 4 步那个 `if` 没有兜底**：升级函数回了假值（目标 id 在画布上找不到了）
        时**不返回**，继续走到第 5/6 步建一个**新节点**——去重的那次短路整个作废，
        同一个资产在画布上会出现第二张。现实触发条件是"读到画布"与"升级时重读画布"
        之间目标节点被别人删了；`addNodeByAsset` 里 `replaceNodeId` 找不到目标时那句
        `appending a NEW node instead`是同一种处置。照旧，不"修正"。

        Why 落盘走 `replace_canvas(source="internal")` 且**不带 `systemMutationIntent`**：
        升级那一支等价于 `persistLocked(newCanvas, CANVAS_NON_DESTRUCTIVE_WRITE)`
        ，而那个哨兵的全部语义就是"这次内部写入不带 intent"
        （唯一读者是 `persistLocked` 的一行三元）；新建那一支
        走的是 `addNodeByAsset` 里的 `persistCanvas(updatedCanvas)`、一个 options 都不传
        ，`source` 落到默认的 `"internal"`。两条路在**出网**上是同一件事。

        Why 不自己取锁：与 `delete_nodes` / `split_sub_images` / `create_media_node`
        同一个已知差异——变换在锁外做、落盘走 `replace_canvas`（它自己取锁）。升级
        那一支把"重读画布 → 找下标 → 落盘"包在一次 `runExclusive` 里；这里中间那个
        窗口的代价是"后写的那一份覆盖先写的"（一次操作里保留一次），**不是把画布改坏**
        ——两道闸拿磁盘基线一比，坏形状与丢 id 都会被拒。

        `deps`：资产行的来源，不传就走 `media_node_deps`（与 `create_media_node`
        是**同一个 vault**——两条路读的都是同一个资产仓库）。

        **这一步后面还有两样，我们都没有接入点**（照实记录，不半搬）：
        `confirmPlacementMaterialization(materialized)`（重放被压住的资产事件，
        理由同 `create_media_node`）与 `pendingGatewayNodeAcks`（渲染端回声去重账本）。
        """
        resolved_deps = self.media_node_deps() if deps is None else deps
        lookup_path = resolve_placement_lookup_path(
            to_posix_relative(self.workspace_dir, asset_path)
        )
        asset = resolved_deps.get_asset_by_path(lookup_path)
        asset_id = asset.get("id") if isinstance(asset, Mapping) else None
        if not isinstance(asset_id, str) or asset_id == "":
            raise FileAssetNotTrackedError(lookup_path)
        if asset.get("type") != FILE_ASSET_TYPE:
            raise FileAssetNotPlaceableError(asset.get("type"))

        extension = extract_extension(lookup_path)
        resolved_view_mode = resolve_file_view_mode(
            view_mode=view_mode, width=width, height=height, file_path=lookup_path
        )
        size, warnings = resolve_file_node_size(
            resolved_view_mode, width=width, height=height
        )

        resolved_position = position
        canvas: CanvasFile | None = None
        # `if (!opts.allowDuplicate || !position)`——**两个都为真**时
        # 整块跳过：既不去重，也不自己找空位。判"给了 position"按是不是对象
        # （JS 里 `{}` 也为真），路由的 DTO 保证这里只可能是对象或 null。
        if (not allow_duplicate) or not isinstance(position, Mapping):
            canvas = await self.get_canvas()
            if not allow_duplicate:
                primary_id = primary_node_id(canvas, asset_id)
                if primary_id:
                    # `if (opts.sourceNodeIds)`——JS 真值，空数组**为真**。
                    if source_node_ids_supplied(source_node_ids):
                        linked = ensure_derivation_edges(canvas, source_node_ids, primary_id)
                        if linked["addedEdges"]:
                            await self.replace_canvas(
                                canvas=linked["canvas"], source="internal"
                            )
                    existing = next(
                        (
                            node
                            for node in canvas["nodes"]
                            if isinstance(node, Mapping) and node.get("id") == primary_id
                        ),
                        None,
                    )
                    existing_view_mode = existing_file_view_mode(
                        existing.get("data") if isinstance(existing, Mapping) else None
                    )
                    existing_size = existing_file_node_size(existing)
                    caller_provided_shape = (
                        view_mode is not None or width is not None or height is not None
                    )
                    shape_differs = file_node_shape_differs(
                        existing_view_mode,
                        existing_size,
                        view_mode=resolved_view_mode,
                        size=size,
                    )
                    if existing is not None and caller_provided_shape and shape_differs:
                        current = await self.get_canvas()
                        upgraded = upgrade_file_node_shape(
                            current,
                            primary_id,
                            size=size,
                            view_mode=resolved_view_mode,
                        )
                        # ⚠️ 升级失败**不返回**——掉出去建一个新节点。见 docstring。
                        if upgraded is not None:
                            await self.replace_canvas(canvas=upgraded, source="internal")
                            return build_file_node_result(
                                primary_id,
                                asset_id,
                                extension,
                                view_mode=resolved_view_mode,
                                size=size,
                                reused=True,
                                warnings=warnings,
                            )
                    else:
                        # 回的是**既有节点记的**形状，不是这次解析出来的
                        # 。`existing` 缺席时两个 helper 各自
                        # 落到 `?? {}` / `?? FILE_CARD_DEFAULT_SIZE`——
                        # 与 `existing?.data` / `existing?.size` 的可选链语义同形。
                        return build_file_node_result(
                            primary_id,
                            asset_id,
                            extension,
                            view_mode=existing_view_mode,
                            size=existing_size,
                            reused=True,
                            warnings=warnings,
                        )
            if not isinstance(resolved_position, Mapping):
                resolved_position = find_free_position(canvas["nodes"], canvas["mode"], size)

        if canvas is None:
            canvas = await self.get_canvas()
        outcome = build_file_node(
            canvas,
            asset,
            size=size,
            view_mode=resolved_view_mode,
            position=resolved_position,
            source_node_ids=source_node_ids,
        )
        await self.replace_canvas(canvas=outcome["canvas"], source="internal")
        return build_file_node_result(
            outcome["node"]["id"],
            asset_id,
            extension,
            view_mode=resolved_view_mode,
            size=size,
            reused=False,
            warnings=warnings,
        )

    async def create_add_node(
        self,
        asset_id: str,
        *,
        position: Mapping[str, Any] | None = None,
        source_node_id: Any = None,
        replace_node_id: Any = None,
        target_node_id: Any = None,
        deps: MediaNodeDeps | None = None,
    ) -> dict[str, Any]:
        """按资产 id 把一行资产摆上画布。（控制器  → ）

        返回 `{ok: True, nodeId}`——**控制器只做转发**，
        这两个键是既定回体形状。

        三步，顺序承重：

        1. **按 id 查 vault**（`this.assets.get(body.assetId)`）。
           与 media-node / file-node 的 `getByPath` 是**两条不同的查询**——见
           `MediaNodeDeps` 那张表。查不到 → 404。
        2. **把资产行原样交给 `build_media_node`**（即 `addNodeByAsset`）。
           这一条**没有类型闸**（media-node 的三种媒体白名单是那条路由自己的），也**没有幂等去重**（同样是那条路由自己的）。
        3. **落盘**：`persistCanvas(...)`（两条调用路径各一条），一个 options
           都不传——`source` 落到默认的 `"internal"`，那份
           `systemMutationIntent` 缺席。这条路径是**纯新增或原地填充**（节点只多不少、
           边也只多不少），第二道闸本来就不会拦，不带意图是它的真实形状。

        `replace_node_id` / `target_node_id`：两个可选参数，判据在 `build_media_node` 里，这里直进直出。

        Why 不自己取锁：与 `delete_nodes` / `split_sub_images` / `create_media_node`
        / `create_file_node` 同一个已知差异——变换在锁外做、落盘走 `replace_canvas`
        （它自己取锁）。中间那个窗口里画布可能已被别人改过，代价是"后写的那一份覆盖
        先写的"（一次操作里保留一次），**不是把画布改坏**：两道闸拿磁盘基线一比，
        坏形状与丢 id 都会被拒。

        `deps`：资产行的来源，不传就走 `media_node_deps`（与另两条路由是
        **同一个 vault**——三条路持有同一个仓库对象）。

        **这一步后面还有三样，我们都没有接入点**（照实记录，不半搬）：
        `origin: "user-add"` 与两处 `eventBus.emit("canvas:updated", ...)`
        （本仓库没有事件总线，也没有渲染端）——
        事件总线那套见「写入分级与广播」的调研记录；
        以及 `pendingGatewayNodeAcks.add(newNode.id)`——渲染端回声
        去重账本，本仓库一条没搬。
        """
        resolved_deps = self.media_node_deps() if deps is None else deps
        # Why 先判字符串再查：`assets.get(id)` 是一条 SQL 查询，**任何**值进来
        # 都只是"查不到"（不抛）；我们这边 `dict.get` 遇到不可哈希的入参（表 / 对象）
        # 会当场 TypeError。按"查不到"处理才保持同一语义——路由那一层已经有
        # `@IsString` 挡着，这一句是给直接调用服务的人兜的。
        asset = (
            resolved_deps.get_asset_by_id(asset_id)
            if isinstance(asset_id, str)
            else None
        )
        # 这一格只判 `!asset`——那里的"行"必然带 id（它就是从
        # `WHERE id = ?` 查出来的）。我们这一层是多态注入点，所以**多判一句 id**：
        # 没有可用 id 的行摆不上画布（没有 id 的节点在血缘、详情、去重三条路上都是洞）。
        # 与 `create_media_node` 同一条判据，并且**记一条日志**——"存储层给了个坏行"
        # 与"用户拖了个不存在的东西"是两种排障方向，不能都静默成同一个 404。
        row_id = asset.get("id") if isinstance(asset, Mapping) else None
        if not isinstance(row_id, str) or row_id == "":
            if asset is not None:
                logger.warning(
                    "asset vault row for id=%s has no usable id (got %r)",
                    asset_id,
                    row_id,
                )
            raise AssetNotFoundError(asset_id)

        canvas = await self.get_canvas()
        outcome = build_media_node(
            canvas,
            asset,  # type: ignore[arg-type]
            position,
            source_node_id,
            replace_node_id=replace_node_id,
            target_node_id=target_node_id,
        )
        await self.replace_canvas(canvas=outcome["canvas"], source="internal")
        return {"ok": True, "nodeId": outcome["node"]["id"]}

    # ── 视图通道：focus（`requestFocus`）────────────

    async def request_focus(
        self,
        node_ids: Any,
        *,
        padding: Any = None,
        duration: Any = None,
    ) -> dict[str, Any]:
        """把"请把镜头移到这几个节点"分区成"转发的"与"找不到的"。

        返回 `{focused, missing}`。**它的另一半是一次广播，我们没有接入点**（记录，不假装）。

        四处复用：

        1. **空表早退，连画布都不读**——这一句在 `getCanvas`
           **之前**。抄成"先读画布再分区"会给一次空调用白搭一次读盘。
        2. **按入参顺序逐个分区**：**不去重、不排序**——
           `focused: ["n1","n1"]` 是合法出网值。
        3. **只在 `focused` 非空时才广播**：一个都没找到时**不发**。
        4. 回执的键序是 `focused` 在前、`missing` 在后。

        `padding` / `duration` 只喂给那次广播——**没有接入点，
        所以在我们这边收下即止**。参数照收是因为它们是 DTO 上的契约。
        """
        node_id_list = list(node_ids) if isinstance(node_ids, (list, tuple)) else []
        if len(node_id_list) == 0:
            return {"focused": [], "missing": []}

        canvas = await self.get_canvas()
        existing = {
            node.get("id") for node in canvas["nodes"] if isinstance(node, Mapping)
        }
        focused: list[Any] = []
        missing: list[Any] = []
        for node_id in node_id_list:
            if node_id in existing:
                focused.append(node_id)
            else:
                missing.append(node_id)
        if focused:
            # 这一句对应 `eventBus.emit("canvas:focus", {nodeIds, padding, duration})`。
            # 本仓库没有事件总线（T2/T3/T4 同一处置）：**广播不搬，记录**。
            logger.debug(
                "canvas focus requested for %d node(s); no broadcast host",
                len(focused),
            )
        return {"focused": focused, "missing": missing}

    # ── 分组：解组（`ungroup`）────────────────────

    async def ungroup_group(self, group_id: Any) -> dict[str, Any]:
        """解一个组：删组节点、子节点位置转绝对。

        返回 `{removed, removedNodeIds, updatedNodes}`；
        组不存在或不是组时回 `removed: false` 那三个空表——
        **不是 404**。

        判据本体在 `graph_ops.ungroup_in_canvas`（已实现，有它自己的用例集）；
        这里只做**装配**：调用它 → 按结果落盘 → 把那条结构化错误转出去。

        **落盘带系统意图**（`buildGroupMutationWrite`）：删掉的节点
        用 `reason: "group-reconciliation"` + `removedNodeIds` 举证、`allowHighBlast: true`；
        **一个都没删时不带意图**（回那个 `non-destructive` 哨兵）。这正是第二道闸
        "删除要按 id 举证"需要的凭据——少了它，删组会被自己的护栏拦下。

        广播不搬（没有接入点），记录。
        """
        canvas = await self.get_canvas()
        result = ungroup_in_canvas(canvas, group_id)
        if not result["removed"]:
            error = result.get("error")
            if error:
                logger.warning(
                    "ungroup refused: group=%s code=%s mode=%s missing=%s availableModes=%s",
                    group_id,
                    error.get("code"),
                    error.get("mode"),
                    error.get("missingNodeIds"),
                    error.get("availableModes"),
                )
                # 把 groupId 一起带上：错误载荷里嵌了它。
                raise GroupIncompletePositionsError(error, group_id)
            return {"removed": False, "removedNodeIds": [], "updatedNodes": []}

        removed_ids = list(result["removedNodeIds"])
        await self.replace_canvas(
            canvas=result["canvas"],
            source="internal",
            system_mutation_intent=_group_mutation_intent(removed_ids),
        )
        return {
            "removed": True,
            "removedNodeIds": removed_ids,
            "updatedNodes": result["updatedNodes"],
        }

    # ── 分组：建组 / 合并（`groupNodes`）──────────

    async def group_nodes(
        self,
        node_ids: Any,
        *,
        label: Any = None,
        layout: Any = None,
    ) -> dict[str, Any]:
        """把 ≥2 个节点框成一个组，或并进选中的**第一个**组。

        出网两形（两种形态各一条）：

        ```text
        建成 → {groupId, addedNodes, removedNodeIds, updatedNodes, skippedNodes?}
        空操作 → {groupId: null, addedNodes: [], removedNodeIds: [], updatedNodes: [], skippedNodes?}
        ```

        `skippedNodes` **只在非空时出现**（`skipFields`）——空表不进契约。

        四处复用，各有抄平的后果：

        1. **少于两个 id 早退，连画布都不读**。这一句在 `runExclusive`
           与 `getCanvas` **之前**。抄成"先读画布再判数量"会给一次无效调用白搭一次读盘。
           ⚠️ **从路由走不到这一格**（`@ArrayMinSize(2)` 在传输层就挡了）
           ——与 `request_focus` 的空表早退同一处置：服务层保留真实行为，形状闸照 DTO 挡。
        2. **先播种临时位置，再建组**。`layout` 非空时渲染端**故意不落盘**
           位置，所以那两个节点在盘上根本没有位置——不播种就永远建不起组。
        3. **缺位置是拒绝，不是空操作**：抛结构化 400
           `{code, mode, missingNodeIds, [skippedNodes], message}`。这一格与
           `groupId: null` 是两种不同的"没建成"——前者是"现在还不能做"，后者是"没有什么可做"。
           **被拒时一个字节都不落盘**（`persistLocked` 在 ，在抛之后）。
        4. **落盘带系统意图**：MERGE 解散掉的组节点要走第二道闸，没有
           `buildGroupMutationWrite` 那份举证会被当场 409。见 `_group_mutation_intent`。

        **广播那一半没有接入点**（`canvas:updated`）：本仓库没有事件总线，
        与 `request_focus` / `ungroup_group` 同一处置——记录，不假装。

        **一处已知差异**（与其余五条写路由同一处）：读画布 → 变换 → 落盘 未包在
        一次 `runExclusive` 里，我们走 `get_canvas` + `replace_canvas`
        （各自取锁），中间那个窗口的代价是"后写的那一份覆盖先写的"——**不是把画布改坏**
        （两道闸拿磁盘基线一比，坏形状与无举证的删除都会被拒）。

        Why 那句 `if (result.groupId)` 不再抄一遍：上面那个
        `if (!result.groupId)` 已经带 return，走到这里必然非空——照旧等于留一句
        永远为真的判断，将来改上面那个分支的人会以为下面还有第二道保护。
        """
        node_id_list = list(node_ids) if isinstance(node_ids, (list, tuple)) else []
        if len(node_id_list) < 2:
            return {
                "groupId": None,
                "addedNodes": [],
                "removedNodeIds": [],
                "updatedNodes": [],
            }

        canvas = await self.get_canvas()
        current_canvas = seed_missing_positions_for_layout(canvas, node_id_list, layout)
        result = group_nodes_in_canvas(current_canvas, node_id_list, {"label": label})
        skipped = list(result.get("skippedNodes") or [])
        skip_fields = {"skippedNodes": skipped} if skipped else {}

        if not result["groupId"]:
            error = result.get("error")
            if error:
                logger.warning(
                    "groupNodes refused: code=%s mode=%s missing=%s",
                    error.get("code"),
                    error.get("mode"),
                    error.get("missingNodeIds"),
                )
                raise GroupNodesRefusedError(error, skipped)
            # 只在**真有 id 被跳过**时记（`if (result.skippedNodes && result.skippedNodes.length > 0)`，
            # ）：一个都没跳过却留一行 "skipped 0 id(s)" 是纯噪声，
            # 而"没跳过"本来就已经由上面那个 return 表达了。
            if skipped:
                # 分 warn / debug 两档：`already-grouped` 是调用方
                # 能动手解决的那种（先把那个节点解出来再试），"画布上没有这个 id"
                # 多半是拿着旧快照——只有前者值得吵醒日志。
                actionable = any(
                    item.get("reason") == SKIP_ALREADY_GROUPED for item in skipped
                )
                log = logger.warning if actionable else logger.debug
                log(
                    "groupNodes no-op: skipped %d id(s): %s",
                    len(skipped),
                    _skipped_ids_summary(skipped),
                )
            return {
                "groupId": None,
                "addedNodes": [],
                "removedNodeIds": [],
                "updatedNodes": [],
                **skip_fields,
            }

        piped = run_group_layout_pipeline(
            result["canvas"],
            result["groupId"],
            layout,
            result["addedNodes"],
            result["updatedNodes"],
        )
        await self.replace_canvas(
            canvas=piped["canvas"],
            source="internal",
            system_mutation_intent=_group_mutation_intent(result["removedNodeIds"]),
        )
        return {
            "groupId": result["groupId"],
            "addedNodes": piped["addedNodes"],
            "removedNodeIds": result["removedNodeIds"],
            "updatedNodes": piped["updatedNodes"],
            **skip_fields,
        }

    # ── 生成任务卡（**本仓自造**的"起点"，任务 9）──────────────────

    async def create_generation_task_card(
        self,
        *,
        node_type: Any,
        model_id: Any,
        position: Any = None,
        aspect_ratio: Any = None,
        backend: Any = None,
        prompt: Any = None,
        params: Any = None,
        reference_ids: Any = None,
        replace_node_id: Any = None,
        source_node_id: Any = None,
    ) -> dict[str, Any]:
        """在工作区画布上开一个**空着的**生成任务（返回 `{nodeId}`）。

        ## 这一格在本仓是"起点"（服务端原生入口）

        另一条建卡路径是**渲染器本地**：界面里按一下加号，`commands.addNode`
        改本地画布、再 `persist:flush` 刷给 gateway。本仓库
        没有"本地画布"这一层（服务端持有权威文件），所以这一条是**新接的口**——
        形状沿用既定的对象字面量，接口按本仓既定约定（未知字段闸 → 形状闸 →
        统一错误映射，见 `server/routers/generation.py` 的兄弟路由）。

        ## 三步，与 `create_text_node` 同形（这是刻意的）

        1. `get_canvas` 取当前画布；
        2. `add_node` 追加那张卡（同 id 幂等，见它的 Why）；
        3. `replace_canvas(source="internal")` 走**同一个写漏斗**（归一化 → 裁剪 →
        两道闸 → 备份 → 耐久落盘）。

        E96 的复用分支（E96-Ⅴ-8 起放宽到**非空**生成卡）：`replace_node_id`
        若指向同类型、可重跑的生成卡，第 2 步改为更新这张卡的本次输入，不再
        `add_node`。**已有图片的卡也复用它自己**——但只改 `data` 里的生成输入，
        顶层 `assetId`、位置、尺寸与旧资产原样保留（提交失败时旧图照旧可见）；
        请求没给 `aspectRatio` 时旧卡比例也原样保留（构造器默认 `1:1` 只用于
        新建卡/空卡）；新产物真正落盘成功后由 `CanvasMaterializer` 同 id 回填。
        源卡不存在、类型不符或不可重跑 ⇒ 仍新建下游任务卡（不为普通媒体卡强行执行）。

        Why 照邻居而不是"自己在锁内读改写"：内部写者的主流形状就是这两步
        （`create_text_node` / `add_placeholder` / 分组那一族全是它），
        自造一条"持锁贯穿读改写"的路等于**多一个漏斗入口**——将来写路径改一次
        就要记得改两处。代价是这一步**不是原子的**：两次并发建卡之间有窗口，
        后落地的那一次可能把先落地那张覆盖掉（本地画布模型也没有这一格——
        它的本地画布变更在同一个事件循环里串行）。本文件按邻居的形状接，
        不在这里发明事务语义。

        ## ★ "没做成"的定义

        **写完之后在权威文件里找不到这张卡 ⇒ 这一件就是没做成** ⇒ 抛
        `GenerationTaskNodeNotCreatedError`（500），**不回 201**。调用方拿到一个
        查不到的 `nodeId` 只会拿着它去挑节点、挑不到就静默——那比报错坏得多。

        Why 回读的是**落盘之后**那一份（`replace_canvas` 的返回值不带画布，
        所以再 `get_canvas` 一次）：写漏斗里任何一跳把节点丢掉，都只有
        回读才看得见。`build_generation_task_node` 造的那个对象**不算证据**——
        它是入参，不是结果。

        ## `backend` / `prompt`（可选，验收路径批）

        两格**透传**给构造器，判据也全在那一层（空串 backend 拒、非字符串 prompt 拒）。
        本层不另写一份：同一个形状在两处各判一次，迟早一处收、一处不收。

        ## `params` / `reference_ids`（可选，E 族四件批）

        同样**透传**（判据在构造器：`params` 非对象拒、`reference_ids` 只收四个数据键）。
        这两格是 `/api/generate/*` 那两条口要的：参考图那四个 id 桶与参数表都是
        **执行器读侧本来就在读**的键（`group_execution.py`），
        本层只是把"客户端给的那份"带到那张卡上。
        """
        canvas = await self.get_canvas()
        # 延迟 import：执行器/占位生命周期与 Canvas 有模块依赖，不能形成导入环。
        from .group_execution import is_reexecutable_generation_node
        from .placeholder_lifecycle import UNDEFINED, update_placeholder_data

        # E96-Ⅴ-8：`replace_node_id` 指向**同类型、可重跑**的生成卡就复用它自己
        # （空卡与非空卡同一判据）。旧资产不在这里清——`update_placeholder_data`
        # 只改 data，顶层 assetId/位置/尺寸与旧资产引用原样保留，失败时旧图仍可见。
        reusable = next(
            (
                candidate
                for candidate in canvas["nodes"]
                if isinstance(candidate, Mapping)
                and candidate.get("id") == replace_node_id
                and candidate.get("type") == node_type
                and is_reexecutable_generation_node(candidate)
            ),
            None,
        )
        node = build_generation_task_node(
            node_type=node_type,
            model_id=model_id,
            node_id=reusable.get("id") if reusable is not None else None,
            position=position,
            # 位置键跟着**画布自己的 mode**（`[mode22]` 那一格；
            # 写死 workflow 会让自由画布上的新卡读回来 `positions: {}`——
            # 见 `generation_task_card` 的记录）。
            mode=canvas.get("mode"),
            aspect_ratio=aspect_ratio,
            # C／D 两格（验收路径批）：卡要把解析链要的两格数据带走
            # ——`data.backend` 是三级定夺的第一级（`group_execution.py` 的 backend 定夺）、
            # `data.prompt` 是它读提示词的那一格（`group_execution.py` 读提示词那一格）。
            backend=backend,
            prompt=prompt,
            # E 族四件批：参数表与四个参考 id 桶（同一条理由，读侧早已在读）。
            params=params,
            reference_ids=reference_ids,
        )

        if reusable is None:
            created_canvas = add_node(canvas, node)
            # 新任务卡已经是最终产物落点，来源关系也必须指向它；否则去掉多余的
            # 第三张产物卡后，画布上只剩两张孤立的媒体卡（E96 的下游断链）。
            linked = ensure_derivation_edges(
                created_canvas,
                [source_node_id] if isinstance(source_node_id, str) else [],
                node["id"],
            )
            await self.replace_canvas(canvas=linked["canvas"], source="internal")
        else:
            # 请求是本轮输入的权威：缺席的可选输入与上轮执行痕迹都删掉，
            # 节点 id、位置、尺寸与用户命名则由原节点保留。
            patch = dict(node["data"])
            # ★ 比例**不是请求输入**：`/api/generate/*` 的 DTO 没有这一格，而
            # `build_generation_task_node` 对图片会补**新卡默认值** `1:1`。复用
            # 已有卡时把默认值写进 patch，等于用户点一次生成就把卡面比例从
            # 16:9 改成 1:1（复核逮到的真回归）。只有调用方**显式**
            # 给了比例时才允许覆盖；没给就保留旧卡原值（新建卡/空卡仍走默认 1:1）。
            if aspect_ratio is None:
                patch.pop("aspectRatio", None)
            for key in (
                *GENERATION_TASK_REQUEST_DATA_KEYS,
                *GENERATION_TASK_TRANSIENT_DATA_KEYS,
            ):
                patch.setdefault(key, UNDEFINED)
            outcome = update_placeholder_data(canvas, reusable["id"], patch)
            await self.replace_canvas(canvas=outcome["canvas"], source="internal")

        # 回读：判据是**盘上那一份**（`get_canvas` 读的就是权威文件）。
        persisted = await self.get_canvas()
        found = any(
            isinstance(candidate, Mapping) and candidate.get("id") == node["id"]
            for candidate in persisted["nodes"]
        )
        if not found:
            logger.error(
                "generation task card missing after persist: nodeId=%s nodeType=%s",
                node["id"],
                node["type"],
            )
            raise GenerationTaskNodeNotCreatedError(node["id"])
        return {"nodeId": node["id"]}

    # ── 文本节点（`createTextNode`，建那一支）──────────────────────

    async def create_text_node(
        self,
        *,
        content: str,
        name: Any = None,
        position: Any = None,
        source_node_ids: Any = None,
    ) -> dict[str, Any]:
        """在工作区根写一份新的 `.md`，并给它一个 text 节点。

        返回 `{nodeId, assetId, path}`；路由那一层再加一个
        `contentLength`（**取请求体的**，，不是这里算的）。

        三步，顺序照旧：

        1. **建资产**（`assets.create`）：名字走 `ensureMdName`、类型 `text`、
           metadata 是 `{description?, source_tool}`——
           本仓库落在 `Vault.create_text_asset`，`.md` 进**工作区根**。
        2. **投影成节点**（`addNodeByAsset` → `build_media_node`），并带上
           `extraData`（`source_tool` + `promptSeedSource`）、
           落盘走 `replace_canvas(source="internal")`（`persistCanvas`
           不传 options，`source` 落到默认的 `"internal"`）。
        3. **回读画布找那个节点**：走倒序遍历（`last_node_with_asset`）。
           找不到 → `TextNodeNotCreatedError`（**500**，不是 404）。

        Why 第 3 步不直接用 `build_media_node` 回的那个节点：那条接口拿不到它
        （`addNodeByAsset` 只回 `newNode.id`），只能回读画布按 `assetId` 找。
        两边的结果在正常路径上必然相同（资产是新的、只有一个节点带这个 id），
        但**判据不同**——复用来源，将来画布上出现同 assetId 的第二个节点时
        行为才与既定判据一致。

        Why 建资产这一句**不走 `asyncio.to_thread`**：`Vault` 带着内存状态
        （整张表 + 两个视图），丢进线程池就等于让工作线程去改事件循环正在读的字典
        ——那正是快照要消掉的那类竞态。它在事件循环上同步跑，代价是一次小文件写 +
        两次 fsync（几毫秒）。
        """
        if not isinstance(content, str):
            raise TypeError(f"text node content must be a string, got {content!r}")

        asset = self._vault.create_text_asset(
            content, name, metadata=text_node_metadata(content)
        )
        canvas = await self.get_canvas()
        outcome = build_media_node(
            canvas,
            asset,
            position,
            source_node_ids,
            extra_data=text_node_extra_data(),
        )
        await self.replace_canvas(canvas=outcome["canvas"], source="internal")

        inserted = last_node_with_asset(outcome["canvas"], asset["id"])
        if inserted is None:
            logger.error(
                "text node not found after creation: assetId=%s path=%s",
                asset["id"],
                asset["path"],
            )
            raise TextNodeNotCreatedError()
        return {"nodeId": inserted["id"], "assetId": asset["id"], "path": asset["path"]}

    async def get_node_asset_id(self, node_id: Any) -> str | None:
        """节点上的资产 id；节点不在或解不出则 `None`。

        规则：画布上按 `id` 找节点，找不到 ⇒ `None`；找到 ⇒ 解节点上的资产 id，
        解不出 ⇒ `None`。

        谁在用：`text-node` 改那一支在服务返回**之后**再问一次。
        「解不出」与「节点不在」在这里**同一格**（都回 `None`）：早退与解不出
        两条路径都归一成「没有」。
        """
        canvas = await self.get_canvas()
        node = next(
            (
                candidate
                for candidate in canvas["nodes"]
                if isinstance(candidate, Mapping) and candidate.get("id") == node_id
            ),
            None,
        )
        if node is None:
            return None
        return resolve_asset_id_from_node(node)

    async def update_text_node_content(
        self,
        node_id: Any,
        content: str,
        *,
        mode: str = DEFAULT_WRITE_MODE,
        append_separator: str = DEFAULT_APPEND_SEPARATOR,
        expected_content_hash: Any = None,
        review: Any = None,
    ) -> dict[str, Any]:
        """改写一个文本节点的 `.md`。（`updateTextNodeContent`）

        返回 `{contentLength}`——**结果内容**的长度，不是请求体的。
        路由那一层再补 `nodeId` / `assetId` / `created:false`。

        五格拒绝，顺序与码都照旧：

        | 格 | 判据 | 结果 |
        |---|---|---|
        | 节点不在画布上 | `find` 不到 | 404 `TextNodeNotFoundError` |
        | 节点在但不是文本 | `type !== Text` | 400 `NotATextNodeError` |
        | 解不出资产引用 | `resolveAssetIdFromNode` 为假 | 404 `TextNodeAssetMissingError` |
        | vault 里没有那一行 | `assets.get` 为假 | 404 `TextAssetNotFoundError` |
        | CAS 对不上 | 见下 | 409 `TextContentConflictError` |

        前两格分开是既定判据的理由：**让 MCP 层分清"工具用错了"与"节点没了"**。

        **CAS**：给了 `expected_content_hash`（**真值判**，空串等于
        没给）就把它与**当前文件内容**的 sha256 比，不等就抛 409、**一个字节都不写**。

        **并发**：理想粒度是**每节点**一把锁（`canvas.acquireNodeWriteLock(nodeId)` 的形态，
        （底层是 `NodeWriteLockRegistry` 那张 `Map<nodeId, AsyncMutex>`），罩住"读旧内容 → 算新内容 → 写盘"。本仓库只有**一把**
        `AsyncMutex`（画布级，`replace_canvas` / `get_canvas` 共用），这里就借它——
        粒度比每节点锁粗，但方向是**更严**：同一进程里文本写入与画布保存互相串行。
        **不取锁的那条路没有**：粗粒度锁的代价是"一次文本写入会挡住一次并发保存几毫秒"。

        ⚠️ **`review` 收下但不起作用**：它控制的两样（写前快照 `snapshotBeforeAgentEdit`
        与 diff 那条 `emitDocumentEditResult` 广播）都在
        `TextVersion` / 事件总线那一侧，本仓库两样都没有（前者是 T4）。
        参数照收（DTO 都要校验它），效果**照实记录**，不假装做了。

        ⚠️ **不落 `canvas.json`**：改完只发 `canvas:updated`（带一个瞬时的
        `textRevision`）+ `canvas.invalidateCache`，
        **没有 `persistLocked`**。与表格那一支不同，这里**没有持久字段会丢**——
        内容在 `.md` 里、`textRevision` 本来就在 `TRANSIENT_DATA_KEYS` 里。
        所以照旧"不落盘"，只做缓存失效。

        ★ P-329：`canvas:updated` 那条在本仓的对应物补上了——
        写成功后把 `textRevision` 记录进 `_text_content_revisions`（键＝`data.path`，
        即这里的 `asset["path"]`），再补发一帧叫醒对端（`_announce_text_content_changed`）。
        读面由 `get_canvas` 贴回（`text_node.attach_text_revisions`）。**次序承重**：
        CAS 冲突那一格在写盘之前就抛了 ⇒ 冲突不记录、不发帧（接缝
        `tests/seam/test_text_revision_reaches_client_seam.py` 的 CAS 格钉着）；
        记录又在发帧之前——帧出去对端就可能立刻 GET，记录晚了重取会赛跑拿到旧值
        （同 P-323 注释里的理由）。
        """
        if not isinstance(content, str):
            raise TypeError(f"text node content must be a string, got {content!r}")

        canvas = await self.get_canvas()
        node = next(
            (
                candidate
                for candidate in canvas["nodes"]
                if isinstance(candidate, Mapping) and candidate.get("id") == node_id
            ),
            None,
        )
        if node is None:
            raise TextNodeNotFoundError(node_id)
        if node.get("type") != TEXT_NODE_TYPE:
            raise NotATextNodeError(node_id, node.get("type"))
        asset_id = resolve_asset_id_from_node(node)
        if not asset_id:
            raise TextNodeAssetMissingError(node_id)
        asset = self._vault.get(asset_id)
        if asset is None:
            raise TextAssetNotFoundError(node_id)

        abs_path = self.workspace_dir / str(asset["path"])
        # Why 锁包住"读 → 算 → 写"整段：我们不设每节点锁，用画布级锁（见 docstring）。
        # 画布**已经在锁外读过了**——锁不可重入，锁内不能再 get_canvas。
        async with self._lock.acquire():
            existing = await asyncio.to_thread(self._read_text_or_empty, abs_path)
            if is_truthy(expected_content_hash):
                current_hash = sha256_hex(existing)
                if current_hash != expected_content_hash:
                    raise TextContentConflictError(current_hash)
            next_content = next_text_content(existing, content, mode, append_separator)
            await asyncio.to_thread(self._write_text_file, abs_path, next_content)
            # ★ P-329：**先记录、后发帧**（帧在锁外那一跳发）。记录对的是**文件事实**
            # ——`.md` 上面已经写成新内容了。这一跳在锁内只写一个字典条目，不碰 I/O。
            self._text_content_revisions[str(asset["path"])] = now_millis()

        # `this.canvas.invalidateCache` 那一句的对应物：内容在 `.md` 里，
        # 缓存的画布与节点详情必须丢掉（详情另有一层内容戳兜底）。
        self._invalidate_cache()
        # ★ P-329：画布字节没动 ⇒ `replace_canvas` 那条路根本没有帧可搭——自己补一帧
        # 把对端叫醒（`canvas:updated` 的对应物，见 docstring）。
        await self._announce_text_content_changed()
        return {"contentLength": utf16_length(next_content)}

    async def apply_text_node_edits(
        self, request: Mapping[str, Any]
    ) -> dict[str, Any]:
        """按锚点**整批**套用一批编辑（带 CAS 闸）。（`applyDocumentTextEdits`）

        与 `revert_text_node_edits` 共用 `document_edit` 那一套算法，差别在**怎么调用**：
        这里一次传整批 → **任一冲突整批不落地**（`ok:false`）。

        **两条冲突都回正常响应，不抛**（与 `update_text_node_content` 的 409 **刻意不同**）：

        | 冲突 | 出网 | 每条 `reason` |
        |---|---|---|
        | CAS 对不上 | `status:"conflict"`，`contentHash` = **当前**内容的哈希 | `version_changed` |
        | 锚点冲突 | `status:"conflict"`，`results` 经 `attach_conflict_hints` 补提示 | `not_found` / `ambiguous` / `duplicate_id` / `overlap` |

        出网形状（成功）：`{requestId, editSessionId?, nodeId, status, origin,
        previousContentHash, contentHash, results, appliedEdits}`；
        **冲突时没有 `appliedEdits`**，且**都不回正文**（那是 revert 那条的做派）。

        `origin` 由**入参有没有 `requestId`** 决定：有 → `"annotation"`，没有 →
        `"agent"` 并现造一个 `agent-<uuid>`。注意这是**真值判**
        （空串算没有），而 `requestId` 的取值本身用 `??`（只挡 null/undefined）。

        ⚠️ **`snapshotBeforeAgentEdit`这一句在我们这边是空转**——
        它要的那套版本存储本轮不上。**调用位留在下面、
        标清楚、不假装做了也不行删**（将来就在那儿接）。缺了它，这一支的
        可观察行为是"没有版本历史"，不是"内容写不进去"。

        ⚠️ **`emitDocumentEditResult` 不搬**：本仓库没有那套事件总线。
        ★ P-329：**另一处广播搬了**——套用成功后的
        `canvas:updated`（`textRevision`）在本仓的对应物是
        「记录 `_text_content_revisions` ＋ `_announce_text_content_changed` 补帧」，
        只在**真写了盘**的那条路上做（两条冲突提前返回，不记录不发帧）。
        缓存失效（`_invalidate_cache`）照旧。
        """
        request_id = request.get("requestId")
        if request_id is None:
            request_id = f"agent-{uuid.uuid4()}"
        origin = "annotation" if is_truthy(request.get("requestId")) else "agent"
        node_id = request.get("nodeId")
        edit_session_id = request.get("editSessionId")
        edits: Sequence[Mapping[str, Any]] = request.get("edits") or []

        canvas = await self.get_canvas()
        node = next(
            (
                candidate
                for candidate in canvas["nodes"]
                if isinstance(candidate, Mapping) and candidate.get("id") == node_id
            ),
            None,
        )
        if node is None:
            raise TextNodeNotFoundError(node_id)
        if node.get("type") != TEXT_NODE_TYPE:
            raise NotATextNodeEditError(node_id)
        asset_id = resolve_asset_id_from_node(node)
        if not asset_id:
            raise TextNodeAssetMissingError(node_id)
        asset = self._vault.get(asset_id)
        if asset is None:
            raise TextAssetNotFoundError(node_id)

        abs_path = self.workspace_dir / str(asset["path"])
        async with self._lock.acquire():
            current_content = await asyncio.to_thread(self._read_text_required, abs_path)
            previous_hash = sha256_hex(current_content)

            if previous_hash != request.get("expectedContentHash"):
                return self._apply_conflict_response(
                    request_id,
                    edit_session_id,
                    node_id,
                    origin,
                    previous_hash,
                    edits,
                    reason="version_changed",
                )

            applied = apply_anchored_document_text_edits(current_content, edits)
            if not applied["ok"]:
                return self._apply_conflict_response(
                    request_id,
                    edit_session_id,
                    node_id,
                    origin,
                    previous_hash,
                    edits,
                    results=attach_conflict_hints(current_content, edits, applied["results"]),
                )

            # ⚠️ 这里应调 `snapshotBeforeAgentEdit(assetId, nodeId, previousContentHash)`
            # 写一份"改前"版本快照。版本存储本轮不上，
            # 所以这一句在我们这边是**空转**——**调用位留在这里**，将来直接接上，
            # 不要删、也不要假装写了。
            await asyncio.to_thread(self._write_text_file_atomically, abs_path, applied["content"])
            content_hash = sha256_hex(applied["content"])
            # ★ P-329：同 `update_text_node_content`——先记录、后发帧；两条冲突路径
            # 在这一行之前就返回了，所以记录（与帧）只在真写盘之后出现。
            self._text_content_revisions[str(asset["path"])] = now_millis()

        self._invalidate_cache()
        # ★ P-329：套用成功＝`.md` 变了而画布字节没动，`canvas:updated` 那条
        # 的对应物（见 docstring 的更正段）。
        await self._announce_text_content_changed()
        response: dict[str, Any] = {"requestId": request_id}
        if is_truthy(edit_session_id):
            response["editSessionId"] = edit_session_id
        response.update(
            {
                "nodeId": node_id,
                "status": "applied",
                "origin": origin,
                "previousContentHash": previous_hash,
                "contentHash": content_hash,
                "results": applied["results"],
                "appliedEdits": applied["applied"],
            }
        )
        return response

    @staticmethod
    def _apply_conflict_response(
        request_id: Any,
        edit_session_id: Any,
        node_id: Any,
        origin: str,
        previous_hash: str,
        edits: Sequence[Mapping[str, Any]],
        *,
        reason: str | None = None,
        results: Sequence[Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """两条冲突共用的出网体（结构一致）。

        两处处处相同、只有 `results` 的来路不同（CAS 那一支是逐条自造的
        `version_changed`；锚点那一支是算法回的结果 + 提示），所以合成一个。

        ⚠️ **`contentHash` 回的是 `previousContentHash`**（即未落盘的"改前"那一份）——
        没写盘，当前内容就是"改前"那一份。别顺手回一个空串或新哈希。
        ⚠️ **冲突体没有 `appliedEdits`**。
        """
        response: dict[str, Any] = {"requestId": request_id}
        if is_truthy(edit_session_id):
            response["editSessionId"] = edit_session_id
        if results is None:
            results = [
                edit_result_row(edit, status="conflict", reason=reason) for edit in edits
            ]
        response.update(
            {
                "nodeId": node_id,
                "status": "conflict",
                "origin": origin,
                "previousContentHash": previous_hash,
                "contentHash": previous_hash,
                "results": list(results),
            }
        )
        return response

    async def revert_text_node_edits(
        self, node_id: Any, edits: Sequence[Mapping[str, Any]]
    ) -> dict[str, Any]:
        """按锚点**逐条**回溯一批编辑。（`revertDocumentTextEdits`）

        **与 `apply-edits` 共用同一套锚点算法**，差别只在怎么调用它（设计注释
         给了理由）：这里**逐条独立**套用——一条回溯失败**不影响**
        别的（"全部撤销"不该因为某一段的邻域变了就整批失败）；每条在
        `build_revert_anchor_ladder` 的阶梯上试到第一个能用的变体为止。

        返回体**带全文**：`{nodeId, status, contentHash, content, results}`
        ——`status` 是 `appliedCount === edits.length ? "applied" : "conflict"`，
        **部分成功也记 `conflict`**。

        五格拒绝与 `update_text_node_content` 同形，
        只有"不是文本节点"那句**措辞更短**（见 `NotATextNodeEditError`）。

        ⚠️ **读文件这一句没有兜底**：`fs45.readFile(absPath, "utf-8")`
        裸着写、没有 try/catch——文件不在就抛（上游兜成 500）。这与
        `updateTextNodeContent` 那边**同一件事两种行为**（那边是 `try {} catch {}`，
        读不到当空串）。照旧，别统一：两条路对"文件不见了"的处置本来就不同。

        ⚠️ **落盘走 `atomicWriteFile`**，而 T3 的改内容是**裸写**——
        三条路的落盘方式各不相同（建走 `writeFileAtomic`、改内容裸写、锚点编辑原子写）。

        ⚠️ **`document-edit:result` 不发**：设计注释明说那是 agent 编辑会话的终止信号，
        不是用户侧复核的。★ P-329：**另一条广播搬了**——在
        `appliedCount > 0` 时发的那条 `canvas:updated`（`textRevision`）在本仓的对应物是「记录 `_text_content_revisions` ＋
        `_announce_text_content_changed` 补帧」，同样只在**真写了盘**（`appliedCount > 0`）
        时做——一条都没回溯成功就不写盘、不记录、不发帧。缓存失效照旧。
        """
        canvas = await self.get_canvas()
        node = next(
            (
                candidate
                for candidate in canvas["nodes"]
                if isinstance(candidate, Mapping) and candidate.get("id") == node_id
            ),
            None,
        )
        if node is None:
            raise TextNodeNotFoundError(node_id)
        if node.get("type") != TEXT_NODE_TYPE:
            raise NotATextNodeEditError(node_id)
        asset_id = resolve_asset_id_from_node(node)
        if not asset_id:
            raise TextNodeAssetMissingError(node_id)
        asset = self._vault.get(asset_id)
        if asset is None:
            raise TextAssetNotFoundError(node_id)

        abs_path = self.workspace_dir / str(asset["path"])
        async with self._lock.acquire():
            content = await asyncio.to_thread(self._read_text_required, abs_path)
            results: list[dict[str, Any]] = []
            applied_count = 0
            for edit in edits:
                applied, content, failure = self._revert_one_edit(content, edit)
                if applied:
                    applied_count += 1
                    results.append(edit_result_row(edit, status="applied"))
                else:
                    results.append(
                        failure
                        if failure is not None
                        else edit_result_row(edit, status="conflict", reason=REASON_NOT_FOUND)
                    )
            if applied_count > 0:
                await asyncio.to_thread(self._write_text_file_atomically, abs_path, content)
                # ★ P-329：先记录、后发帧（同 `update_text_node_content`）；零回溯成功
                # 时不写盘，记录与帧都不许出现。
                self._text_content_revisions[str(asset["path"])] = now_millis()

        if applied_count > 0:
            self._invalidate_cache()
            # ★ P-329：`canvas:updated`（`textRevision`）的对应物（见 docstring）。
            await self._announce_text_content_changed()
        return {
            "nodeId": node_id,
            "status": "applied" if applied_count == len(edits) else "conflict",
            "contentHash": sha256_hex(content),
            "content": content,
            "results": results,
        }

    @staticmethod
    def _revert_one_edit(
        content: str, edit: Mapping[str, Any]
    ) -> tuple[bool, str, dict[str, Any] | None]:
        """一条编辑的阶梯回溯。

        回 `(是否成功, 结果内容, 最后一次失败的那行结果)`。

        Why 留"最后一次失败"：阶梯跑完还没成功时，把**最后一个变体**的 `results[0]`
        原样交出去（`else results.push(lastFailure ?? {..., "not_found"})`）——那个 reason 是"放到最松还是找不到"（多半是 `not_found`，
        也可能是 `ambiguous`），比自造一个更准。一个变体都没有时才自造 `not_found`。
        """
        last_failure: dict[str, Any] | None = None
        for variant in build_revert_anchor_ladder(edit):
            attempt = apply_anchored_document_text_edits(content, [variant])
            if attempt["ok"]:
                return True, attempt["content"], None
            last_failure = attempt["results"][0]
        return False, content, last_failure

    @staticmethod
    def _read_text_required(abs_path: Path) -> str:
        """读文本资产；读不出来就抛。

        与 `_read_text_or_empty` **刻意不同**：那边是 `try {} catch {}`（读不到当空串），
        这边不设兜底。同一个"文件不见了"在两条路上是两种行为，照旧。
        """
        return abs_path.read_text(encoding="utf-8")

    @staticmethod
    def _write_text_file_atomically(abs_path: Path, content: str) -> None:
        """原子写一份 `.md`。（`atomicWriteFile`）

        与 `_write_text_file`（裸写）**刻意不同**：三条路的落盘方式各不相同——
        建文本资产走 `writeFileAtomic`、`updateTextNodeContent` 走裸
        `fs.writeFile`、锚点编辑两条走 `atomicWriteFile`。
        临时文件名复用它的形状：`.tmp-<8 位十六进制>`。

        耐久语义由 `durable_write.replace_durably` 提供（同目录临时文件 + fsync +
        带退避的重命名 + 目录 fsync + 失败收尾）。
        """
        abs_path.parent.mkdir(parents=True, exist_ok=True)
        body = content.encode("utf-8")
        replace_durably(
            abs_path,
            lambda handle: handle.write(body),
            tmp_name=f".tmp-{uuid.uuid4().hex[:8]}",
        )

    @staticmethod
    def _read_text_or_empty(abs_path: Path) -> str:
        """读文本资产；读不出来当空串。（`try { } catch { }` 的语义）

        Why 吞掉一切 OSError：这一格是"文件被删了/还没建"，不是失败——追加模式在
        空内容上退化成"直接写这一段"。空 catch 就是这个意思（**不写日志**也与
        这一格一致：它在正常路径上每写一次都会路过这里，记日志会把排障噪声灌满）。
        非 UTF-8 字节同样当空串（`readFile(utf-8)` 也会失败）。
        """
        try:
            return abs_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return ""

    @staticmethod
    def _write_text_file(abs_path: Path, content: str) -> None:
        """裸写一份 `.md`。（`mkdir` + `writeFile`）

        **与建那条不一样**：建走 `Vault.create_text_asset`（内部原子写 + fsync），
        改这条是**裸写**——即 `fs45.writeFile` 的语义，没有临时文件、没有 fsync。
        保留这个差异（与 `.htable` 那条同源）。按字节写：文本模式在 Windows 上会把
        `\\n` 翻成 `\\r\\n`。
        """
        abs_path.parent.mkdir(parents=True, exist_ok=True)
        abs_path.write_bytes(content.encode("utf-8"))

    # ── 表格节点（`createTableNode` / `replaceTableNodeContent`）─────

    async def create_table_node(
        self,
        *,
        title: Any = None,
        position: Any = None,
        source_node_ids: Any = None,
        columns: Any = None,
        rows: Any = None,
        table_filter: Any = None,
        row_height: Any = None,
    ) -> dict[str, Any]:
        """在画布上建一张表格。

        返回 `{nodeId, tablePath, columnCount, rowCount}`；
        路由那一层再加一个 `created`。

        顺序照旧：**先定文档与路径 → 读画布 → 落 `.htable` → 算落位造节点 → 补边 → 落盘**。
        完整的临界区语义是整段包在 `canvas.runExclusive( => trackFileWrite(...))` 里，
        也就是**画布锁罩住了文件写入**；我们实现不了这一层嵌套（锁不可重入、也没有
        暴露一个"不取锁的落盘口"），走的是与其余五条写路由同一处已知差异：变换在锁外做、
        落盘交给 `replace_canvas`（它自己取锁）。可见后果只有"并发建表可能算出同一个
        落位"，而 `.htable` 是新鲜随机名、两边不会互相覆盖。详见相关记录。

        **`.htable` 用的是裸写**（`table_node.write_table_document`），不是原子写
        ——`createTextNode` 那条走 `assets.create`（内部原子写），两条不是一条路。
        这是已知差异，照旧。

        **表格不碰 vault**：节点上只有 `data.tablePath`，没有 `assetId`
        （协议约定）。别为了"对称"给它补一行资产。
        """
        doc = build_table_document(
            {
                "columns": columns,
                "rows": rows,
                "filter": table_filter,
                "rowHeight": row_height,
            }
        )
        table_path = new_table_path()
        abs_path = table_absolute_path(self.workspace_dir, table_path)

        canvas = await self.get_canvas()
        # Why 走 to_thread：裸写仍然是同步 IO（本模块的约定：同步 IO 不占事件循环）。
        await asyncio.to_thread(write_table_document, abs_path, doc)

        outcome = build_table_node(
            canvas,
            table_path=table_path,
            title=title,
            position=position,
            source_node_ids=source_node_ids,
        )
        await self.replace_canvas(canvas=outcome["canvas"], source="internal")
        column_count, row_count = table_document_counts(doc)
        return {
            "nodeId": outcome["node"]["id"],
            "tablePath": table_path,
            "columnCount": column_count,
            "rowCount": row_count,
        }

    async def replace_table_node_content(
        self,
        node_id: Any,
        *,
        title: Any = None,
        columns: Any = None,
        rows: Any = None,
        table_filter: Any = None,
        row_height: Any = None,
    ) -> dict[str, Any]:
        """整份换掉一张表的内容。

        返回 `{tablePath, columnCount, rowCount}`。

        四格拒绝**顺序照旧**：节点不在 → 404；在但不是表格 → 400；
        没有 `tablePath` → 404；`columns` 空 → 400。前两格分开是为了让调用方分清
        "工具用错了"与"节点没了"（设计注释）。

        **④ 处境不同（定案）：这一步要落盘。** 若只发
        `canvas:updated` 广播、**没有 `persistLocked`**，闭环靠
        **渲染端收到广播后自己写回**。本仓库没有渲染端、没有事件总线——照旧"不落盘"
        会把 `title` 的更新**静默丢掉**：预期的可观察结果是"标题变了"，直接沿用会变成"没变"。
        机制照旧、结果不同，正是"处境不同"那一类，所以要按**结果**对齐：
        `next_table_node_data` **完全一致地**构造那份 `data`，换回节点，落盘走
        `replace_canvas(source="internal")`。

        `tableRevision` 照写不特判——它在 `constants.TRANSIENT_DATA_KEYS` 里，
        落盘时由既有的裁剪摘掉（缓存里那份画布仍然是**裁剪后**的形状，与
        `cachedCanvas = repairedCanvas` 一致）。但它不能就此消失（P-323）：客户端靠
        `data.tableRevision` 的变化触发重读。所以本方法在写前把它记录进
        `_table_content_revisions`，`get_canvas` 在返回副本上贴回
        （`table_node.attach_table_revisions`）；画布字节没变（只换了 `.htable` 内容）
        时 `replace_canvas` 会判去重跳过、一帧不发，本方法再补发一帧把对端叫醒
        （`_announce_table_content_changed`）。两半缺一，客户端都不会重取。
        """
        canvas = await self.get_canvas()
        target = resolve_table_target(canvas, node_id)
        if not columns:
            # `!input.columns || input.columns.length === 0`——
            # JS 真值：空表与缺席同样处理。
            raise TableColumnsRequiredError()

        doc = build_table_document(
            {
                "columns": columns,
                "rows": rows,
                "filter": table_filter,
                "rowHeight": row_height,
            }
        )
        table_path = target["tablePath"]
        abs_path = table_absolute_path(self.workspace_dir, table_path)
        await asyncio.to_thread(write_table_document, abs_path, doc)

        next_data = next_table_node_data(target["node"], table_path, title)
        # ★ P-323：**先记录、后落盘**。Why 顺序：帧在 `replace_canvas` 的锁外那一跳
        # 发出，对端收到就可能立刻 GET；若等本方法返回再记录，重取会与记录赛跑，
        # 拿到旧值（或根本没有这一格）。`.htable` 上面已经写成新内容了——记录对的是
        # **文件事实**，不是"这次画布有没有变"。落盘这一跳若抛（闸 / IO），记录**保持**：
        # 表内容确实换了，重取那张表的客户端需要它；保存失败由上层记日志并回 5xx。
        previous_revision = self._table_content_revisions.get(table_path)
        self._table_content_revisions[table_path] = next_data[TABLE_REVISION_KEY]
        updated_canvas = apply_table_node_data(canvas, node_id, next_data)
        result = await self.replace_canvas(canvas=updated_canvas, source="internal")
        if result.superseded:
            # 防御：内部写者不带 revision，`admit(None)` 恒放行，今天到不了这一支。
            # 真到了（将来有人给这条写口带序号）＝这次写**没被受理** ⇒ 读面也不许换。
            if previous_revision is None:
                self._table_content_revisions.pop(table_path, None)
            else:
                self._table_content_revisions[table_path] = previous_revision
        elif result.skipped:
            # 画布字节没变（只换了 `.htable` 内容）⇒ 去重判"没变"、前序一帧不发。
            # 但表内容确实变了，必须把对端叫醒，否则它连"去重取"的理由都没有。
            await self._announce_table_content_changed()

        column_count, row_count = table_document_counts(doc)
        return {
            "tablePath": table_path,
            "columnCount": column_count,
            "rowCount": row_count,
        }

    def node_summary_asset_index(
        self, node_type: str | None = None
    ) -> dict[str, Mapping[str, Any]]:
        """列表 / 搜索两条 GET 的资产索引：**资产 id → 资产行**。
        （`this.assets.list(...)` + `buildAssetByIdIndex` 的索引语义）

        Why 必须有这一份：`buildNodeSummary(n, assetById)` 的 `name`（资产优先那一级）
        与 `promptSnippet` 都从资产行上取；`searchNodes` 的 `name` 域查三处、`prompt` 域
        查两处，**五处里四处落在资产行上**。喂一张空表进去不是"少给点信息"，是**回错的
        答案**——列表里资产节点全没名字、搜索按名字/提示词永远搜不到。

        Why `node_type` 也要过一遍资产表：那一句是
        `this.assets.list(filter.type ? { type: filter.type } : void 0)`，而
        `AssetStore.list` 拿到 `type` 时会 `records.filter(a => a.type === filter.type)`
        。**它挡的是"节点类型与资产类型不一致"的坏画布**：那种行
        那种行在这里进不了索引，也不能进。

        Why 不是"列表那次查询也一样短"：取的是**那一刻**的视图（每条查询真的打一次库）。
        """
        by_id: Mapping[str, Mapping[str, Any]] = self._vault.snapshot().by_id
        # `filter.type` 走 **JS 真值判**（`if (!filter?.type) return records;`）
        # ——空串等于"没给"。
        if not is_truthy(node_type):
            return dict(by_id)
        return {
            asset_id: row
            for asset_id, row in by_id.items()
            if row.get("type") == node_type
        }

    def detail_deps(self) -> NodeDetailDeps:
        """给节点详情用的依赖包。（对应 `getNodeDetails` 里就地拼的那个）

        资产行来自 `<workspace>/vault.json`（与 `media_node_deps` 同一条判据，
        同样取一次 `Vault.snapshot`）。这一层的要求只有
        `deps.assets.get(assetId)` 且后面全程可选链，**资产行缺席时照样产出详情**
        ——所以这里给的是快照，不是必答的依赖。
        """
        return NodeDetailDeps(
            base_dir=self._canvas_path.parent,
            asset_by_id=self._vault.snapshot().by_id,
            memo=NodeDetailMemo(
                generation=self._detail_generation,
                max_entries=NODE_DETAIL_MEMO_MAX,
                memo=self._detail_memo,
            ),
        )

    @staticmethod
    def _stat_fingerprint(path: Path) -> tuple[int, int] | None:
        """磁盘指纹 `(mtime_ns, size)`；读不出来返回 None。

        Why 用 `st_mtime_ns` 而不是 `st_mtime`：浮点秒在"同一秒内两次改写"上分不开，
        而毫秒级粒度（`stat.mtimeMs` 的形态）——到了 Python 这一侧
        取**更细**的纳秒是同一个判据的忠实版本，不会把"变了"漏判成"没变"。

        Why 吞掉一切 OSError：这是**记录**侧的用法（`catch { = null }`，
        、）。指纹读不出来只是"别信缓存"，不是一次失败
        ——把它抛出去会让一次成功的保存因为一次 stat 失败而报错。
        """
        try:
            info = path.stat()
        except OSError:
            return None
        return (info.st_mtime_ns, info.st_size)

    async def _drop_cache_if_disk_changed(self) -> None:
        """缓存命中的**前置**：磁盘指纹还得对得上。

        Why 这一步不是可选项：`replace_canvas` 拿"磁盘基线"就是从这里来的。少了它，
        别的进程（第二个网关实例 / 用户手改 / 编辑器）改过的盘我们永远看不见，
        第二道闸会拿一份**过期**基线去判"少没少节点"（少删了不报、多删了错报），
        落盘还会把别人的改动覆盖掉。

        Why ENOENT 与"其它 stat 失败"分开：文件不在 = 磁盘指纹是"没有"（对不上就失效）；
        而权限之类的失败意味着**我们不知道**盘上是什么，此时必须拒绝提供可能过期的
        缓存（直接抛错）——拿旧内容当权威比报错更危险。
        """
        if self._cached is None:
            return
        try:
            info = await asyncio.to_thread(self._canvas_path.stat)
        except FileNotFoundError:
            disk_fingerprint: tuple[int, int] | None = None
        except OSError as error:
            logger.error(
                "failed to stat canvas file %s: %s", self._canvas_path, error, exc_info=True
            )
            raise
        else:
            disk_fingerprint = (info.st_mtime_ns, info.st_size)

        if (
            self._cached_fingerprint is None
            or disk_fingerprint is None
            or self._cached_fingerprint != disk_fingerprint
        ):
            self._invalidate_cache()

    async def _load_canvas_unlocked(self) -> CanvasFile:
        """冷加载（带缓存）的实现，**不取锁**——调用方要么已在锁内，要么是拿过锁的
        读者入口（`get_canvas`）。

        Why: 三种失败必须分开处理，混成一种会出错——

        - **IO 错误**（权限、路径异常……）→ **拒绝** fallback 到空画布。
          退化成空画布会把既有数据覆盖掉。
        - **这个文件读不成画布**（坏字节、非 UTF-8、JSON 形状不对）→ 先把坏字节备份成
          `-corrupt`，**再放行替换**。文件已经坏了，不让替换等于把用户卡死。

        - **留证失败则是第三种**（fail closed）：坏字节已经留不下来时 **不放行**，直接抛。
          放行意味着下一次保存会覆盖这些字节的**唯一**一份拷贝——不可逆。这与隔离区那些
          best-effort 刻意相反：隔离区写不进去什么都没改变（权威文件从未被碰过），
          而这里"读不了又存不了"只是不方便（文件还在，用户看得见、能自己决定）。
          **不可逆比不方便严重。**

        只有"文件确实不存在"才直接当空画布——那是唯一没有既有数据可覆盖的情形。
        """
        await self._drop_cache_if_disk_changed()
        if self._cached is not None:
            # 缓存命中分支的尺寸补扫（与冷加载链同一条判据）：冷加载链算过闸之后，
            # 缓存里**新出现**默认尺寸媒体节点时补一次清扫（清扫内部"改了才写盘"）。
            # Why 先查容器形状：缓存被外部塞进坏形状时（测试注入 / 理论上的并发缺陷），
            # 补扫不能是第一个崩的地方——原样返回，让下游的第二道闸照旧给一次干净的
            # 拒绝（见 test_磁盘画布读不出形状 钉的那条接线）。
            cached = self._cached
            cache_readable = (
                isinstance(cached, dict)
                and isinstance(cached.get("nodes"), list)
                and all(isinstance(node, dict) for node in cached["nodes"])
            )
            if (
                not self._cached_swept_for_sizes
                and cache_readable
                and has_default_sized_media_node(cached)
            ):
                swept = await sweep_node_sizes_on_load(
                    cached,
                    assets_get=self._cold_load_assets.get,
                    persist=self._pipeline_persist(cached),
                )
                self._cached = swept
                self._cached_swept_for_sizes = True
                return swept
            return self._cached

        raw = await asyncio.to_thread(self._read_bytes, self._canvas_path)
        parsed = self._parse_canvas(raw) if raw is not None else None

        if parsed is not None:
            # Why apply_read_defaults 放在链**之后**：链的边改指认的是"type 是
            # derivation"的边（is_artifact_provenance_edge）；
            # 先补默认会把缺 type 的边都变成 derivation，改指行为就与既定语义不同
            # （`normalizeCanvas` 吃的是解析原样）。
            try:
                # Why 延迟 import：generation_sweep → placeholder_lifecycle → service 是
                # 环——顶层 import 会在 service 还没定义 Canvas 时就炸
                # （placeholder_lifecycle 顶层 import Canvas）。调用时刻三个
                # 模块都已初始化完毕，环自然解开。
                from .generation_sweep import build_generation_closure_hooks

                # E8 三步（读链三钩子）：所有权快照 / receipt 对账 / 确定性拒绝治愈。
                # 接入点缺失（事件总线 / 在途计数 / 队列根目录）走 factory 默认注入点
                # （None = 未接，见 generation_sweep 模块头）。
                generation_closure_hooks = build_generation_closure_hooks(
                    workspace_dir=self._canvas_path.parent,
                    persist=self._pipeline_persist(parsed),
                )
                result = await cold_load_normalize(
                    parsed,
                    file_path=str(self._canvas_path),
                    assets=self._cold_load_assets,
                    persist=self._pipeline_persist(parsed),
                    # 插件存储子系统本仓库没有——降级与 `if (!this.pluginStorage) return`
                    # 同形（读包已记录的缺口）。
                    plugin_storage=None,
                    hooks=ColdLoadHooks(
                        canonicalize_positions=_canonicalize_positions_hook,
                        record_node_id_alias=self._record_node_id_alias,
                        expire_stale_placeholders=generation_closure_hooks.expire_stale_placeholders,
                        sweep_stale_loading_slots_on_load=generation_closure_hooks.sweep_stale_loading_slots_on_load,
                        heal_deterministic_rejection_cards_on_load=generation_closure_hooks.heal_deterministic_rejection_cards_on_load,
                        # ★ 回执孤儿的外发口（原来只进 `recovery["receiptOrphans"]` 就死端）：
                        # 接上恢复编排后，冷加载这一跳才真的能把"账本丢了、回执还在"的任务捞回来。
                        # 未接 ＝ None ＝ 旧行为（只在非 None 时调）。
                        emit_receipt_orphans=self._receipt_orphan_handler,
                    ),
                    # 冷加载只发生在缓存失效之后，而失效会把缓存与哈希**一起**清掉
                    # （_invalidate_cache）——这两个"上一次"状态在这里恒为空，显式写出来
                    # 是不让后来人以为"漏传了"。
                    previous_cached_path=None,
                    previous_last_persisted_hash=None,
                    # 链 2 步把 baseline 写进这个持有者（读包）——链内写盘回调
                    # 从它读 coldLoad。
                    baseline_holder=self._cold_load_baseline,
                )
            finally:
                # `getCanvas` 的 finally：基线只活到冷加载收尾。
                # 清掉之后，replaceCanvas 路径的 persistCanvas 读到的 coldLoad 恒为
                # undefined——语义一致。
                baseline = self._cold_load_baseline.get("coldLoadPersistenceBaseline")
                if (
                    isinstance(baseline, dict)
                    and baseline.get("filePath") == str(self._canvas_path)
                ):
                    self._cold_load_baseline.pop("coldLoadPersistenceBaseline", None)
            canvas = result.canvas
            apply_read_defaults(canvas)
            # 哈希基线用链算出的值（无条件赋值）："位置归一化改过但
            # 没写盘"时它对着**归一化前**那份（盘上正是那份字节），seed_hash 表达不了。
            if result.last_persisted_hash is not None:
                self._persistence.adopt_last_persisted_hash(result.last_persisted_hash)
            self._cached = canvas
            self._cached_swept_for_sizes = result.cached_canvas_swept_for_sizes
            # 指纹在**读完之后**取（次序承重）：先取的话，读与 stat
            # 之间落盘的内容会被记成这份缓存的指纹，缓存从此再也对不上。
            self._cached_fingerprint = await asyncio.to_thread(
                self._stat_fingerprint, self._canvas_path
            )
            return canvas

        if raw is not None:
            # Why 先记"这个文件不是画布"这条事实，再动拷贝：拷贝可能以 OSError 之外的
            # 方式失败（那一步的 handler 只兜 OSError），而"发现文件坏了"这件事本身
            # 不该因为后续失败而从日志里消失。
            #
            # Why 这里**不**写"已把字节留了一份"：那是拷贝的**结果**，此刻还没发生。
            # 日志不能是读者得知"自己的数据被保住了"的地方——保住没保住，下面按结果记。
            logger.error("canvas file cannot be read as a canvas: %s", self._canvas_path)
            preserved = await asyncio.to_thread(
                self._backups.copy_corrupt_aside, self._canvas_path
            )
            # Why 必须判这个返回值：`copy_corrupt_aside` 的契约是"读不出来返回 None，
            # 放不放行由调用方决定"——忽略它等于把上层还没做的决定替它做了。
            if preserved is None:
                # 失败原因由 copy_corrupt_aside 的 warning（带堆栈）记着，这里只负责
                # 把"没留成"这个事实带出去。
                raise OSError(
                    "canvas file is unreadable and its bytes could not be preserved: "
                    f"{self._canvas_path}"
                )
            logger.warning("unreadable canvas bytes were preserved as %s", preserved)

        # 文件不存在（ENOENT）：**直接返回空画布，不装缓存也不设基线**。
        #
        # Why 不装缓存：缓存的前提是"磁盘上就是这份内容"。盘上什么都没有时缓存下来，
        # 别的进程刚建出来的画布就永远看不见了（这条路每次都重新问一次磁盘）。
        #
        # Why 不设基线：去重基线的语义是"磁盘上已经就是这份内容"。此处 seed 进去，
        # 紧接着一次"保存一张空画布"会被判成没变而**整个跳过**——响应一切正常，
        # 目录里却什么都没有。基线的建立只属于"从盘上读到过内容"与"真的写过盘"
        # 两条路（从盘上读到过、真的写过盘）。
        return empty_canvas()

    @staticmethod
    def _read_bytes(path: Path) -> bytes | None:
        """读原始字节。文件不存在返回 None；其余 OSError 一律向上抛。

        Why 读字节而不是读文本：解码失败（非 UTF-8 的坏字节）必须和"JSON 坏"走同一条路
        ——它同样是"这个文件不是画布"。读文本的写法会把 UnicodeDecodeError 抛在
        json.loads **之前**（解析处那个 `except` 抓不到上一步的异常），于是本该
        "留证后放行替换"的坏文件变成一次崩溃。
        """
        try:
            return path.read_bytes()
        except FileNotFoundError:
            return None

    @staticmethod
    def _parse_canvas(raw: bytes) -> CanvasFile | None:
        """把磁盘字节解析成画布；读不出来（坏字节 / 不是画布形状）返回 None。

        Why 这里一条都不许抛，且失败只有一种出口：

        - `UnicodeDecodeError`（非 UTF-8）、`JSONDecodeError`、超长整数字面量
          （CPython 的 `int_max_str_digits`）**都是 ValueError**；
        - 深嵌套的 JSON 抛 `RecursionError`。

        让其中任何一种穿透，工作区就卡死在"既读不了也存不了"，用户没有任何出路。
        形状不对则走 `validate.is_canvas_container`——**唯一定义的那一份判据**，不在这里
        另写一遍（两处各写一份就会各自漂移，同一个文件在一条路上是画布、在另一条路上
        是坏的）：JSON 合法但不是一个画布（数组、字符串、缺 nodes 的对象、nodes 里掺了
        非对象元素），在 `apply_read_defaults`、写盘裁剪和第一道闸眼里就是 KeyError /
        TypeError / AttributeError——**一次本该"文件坏了"的拒绝，会表现成一次 500**，
        而且留证那一步根本没跑到。
        """
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):
            return None
        if not is_canvas_container(parsed):
            return None
        return parsed

    # ── 写路径 ──────────────────────────────────────────────────

    def _record_node_id_alias(self, old_id: str, new_id: str) -> None:
        """冷加载链的 id 迁移别名记录（`migratedNodeIdAliases.set` 的对应物）。

        Why 单独一个入口而不是链直接写字典：注册表挂在服务上，消费方（渲染端按旧 id
        问节点的路由）**尚未落地**——留入口是为将来接的时候不用改链的调用点。
        """
        self._migrated_node_id_aliases[old_id] = new_id

    def _pipeline_persist(self, previous: CanvasFile) -> Callable[[CanvasFile], Awaitable[None]]:
        """冷加载链的写盘回调：走同一个漏斗，盘基线是**链开始前**那一份。

        Why 不直接调 `replace_canvas`：链运行在锁内（get_canvas / replace_canvas 都
        持锁），再取一次锁会死锁；而链的写盘必须与写路径同漏斗（链内同样走
        persistCanvas）。

        Why 授权从服务字段读（读包回写持有者之后接线）：
        `coldLoadPersistenceBaseline` 是**服务字段**——链 2 步把 baseline 写进
        `self._cold_load_baseline`、4a 步回写同一对象的 systemMutationIntent
        ，persistCanvas 读字段取 coldLoad（比较
        `baseline?.filePath === filePath ? baseline.systemMutationIntent : void 0`）。
        链内写盘发生在 finally 清理**之前**，此刻字段里已有
        4a 步的 intent——reason=node-id-migration、allowHighBlast=true（在
        HIGH_BLAST_SYSTEM_REASON_ALLOWLIST 里），不再有差集替代的
        storage-migration 降级。
        """

        async def persist(canvas: CanvasFile) -> None:
            baseline = self._cold_load_baseline.get("coldLoadPersistenceBaseline")
            #  的形状：filePath 判等 + 取 systemMutationIntent。
            cold_load_intent: dict[str, Any] | None = None
            if isinstance(baseline, dict) and baseline.get("filePath") == str(self._canvas_path):
                cold_load_intent = baseline.get("systemMutationIntent")
            await self._persist_pipeline(
                incoming=canvas,
                previous=previous,
                source="internal",
                cold_load_intent=cold_load_intent,
            )

        return persist

    async def _persist_pipeline(
        self,
        *,
        incoming: CanvasFile,
        previous: CanvasFile,
        source: WriteSource,
        deletion_intent: dict[str, Any] | None = None,
        system_mutation_intent: dict[str, Any] | None = None,
        cold_load_intent: dict[str, Any] | None = None,
        revision: int | None = None,
        base_version: str | None = None,
        require_base_version: bool = False,
    ) -> ReplaceCanvasResult:
        """写漏斗本体（对应 `persistCanvas` → `persistence.write` 的语义）。

        次序是承重契约（定下的三条，执行序看调用图、不看行号）：

        1. **位置归一化在结构闸之前**（canonicalize 在 write 内部的 validate
           之前， vs ；真跑 6 例脏 positions 有 5 例是静默修复 201
           而非 400）。
        2. **裁剪在结构闸之前**（终审 ①A：`persistCanvas` 的次序是
           canonicalize → normalizeCanvas(prune) → write(validate)，
           vs ；坏容器在裁剪的 `.map` 上抛 TypeError → 500，
           同样处理——跑过 `canonicalizeCanvasPositions({})` 已证）。结构闸看的是
           **裁剪后**的画布。
        3. **第二道闸在裁剪之后**，且裁剪删掉的 id 要算进 normalizedRemoved* 自行
           授权（同一条判据）——只挪闸不算数组，每次裁剪都会 409。
        4. **别名修复在哈希/写盘之前**：修在 hash 之后，
           lastPersistedHash 描述的就是没修过的字节，hash/cache/disk 三态发散。

        `cold_load_intent`：冷加载基线的 systemMutationIntent（`coldLoadSystemMutationIntent`）。replaceCanvas 路径恒 None——getCanvas 的
        finally 已清掉基线；链内写盘由 `_pipeline_persist` 从
        服务字段读（链 2 步写入、4a 步回写，读包）。

        `base_version` / `require_base_version`：版本凭证那两格（本仓延伸，定案
        #18／#21①），判定见下面 ⑦′。渲染端那条路传 `require_base_version=True`
        （缺凭证也拒）；内部写者两样都不传（它们不经页面、没有"陈旧快照"可言）。
        """
        # ① 位置归一化。容器形状坏时跳过（见 _canonicalize_canvas_container
        # 的 Why）——抛点后移到 ② 的 `_require_array`（= `.map` 的 TypeError 语义），
        # 出口同为 500（跑过：canonicalize 在 `{}` 上就抛）。
        incoming = _canonicalize_canvas_container(incoming)

        # ② 裁剪（对应 `normalizeCanvas` 的 prune 那一半；边改指不在此——
        # 读包把 repoint 分给了读面，写路径的裁剪只有 prune，已记录）。
        # 位置在结构闸**之前**（终审 ①A 定下的次序：canonicalize → prune → 结构闸 →
        # 销毁闸；write 的注释明说 caller 负责归一化/裁剪）。
        # 坏容器在这一格抛 TypeError（prune._require_array = `.map` 的语义），出口 500
        # 按同样方式处理；P8 哨兵放行的畸形 hiddenAssetIds 由 ③ 的结构闸兜住（409）。
        pruned = prune_canvas_file_for_persist(incoming)

        # ③ 第一道闸：结构校验，看的是**裁剪后**的画布（write 收到的就是
        # normalizeCanvas 的产物）。拒绝则先留证再抛——
        # 权威文件一个字都不动。
        issues = validate_canvas_file(pruned, previous)
        if issues:
            await self._quarantine_candidate(pruned, previous)
            raise CanvasInvalidSaveRejectedError(issues)

        # ④ 别名修复：对裁剪后的画布做，且必须在 hash（write 内部）之前。
        repaired = self._persistence.repair_aliased_origin_nodes(pruned, source=source)

        # ⑤ normalizedRemoved*：归一化前 ∖ 归一化后。
        # 差集基线永远是本函数自己的裁剪前画布——pluginStorageCloned ∖ repairedCanvas
        # 就是这个形状（写路径没有插件存储，pluginStorageCloned = canonicalize(incoming)）。
        normalized_removed_node_ids, normalized_removed_edge_ids = _removed_ids(
            incoming, repaired
        )

        # ⑥ 三路合成 systemMutationIntent。
        merged_intent = merge_system_mutation_intent(
            requested=system_mutation_intent,
            cold_load=cold_load_intent,
            normalized_removed_node_ids=normalized_removed_node_ids,
            normalized_removed_edge_ids=normalized_removed_edge_ids,
        )

        # ⑦ 第二道闸：删除必须按 id 举证（计数永远不算授权）。
        # 对应 guardDestructiveWrite 的语义：write 内部、裁剪之后。
        decision = decide_destructive_write(
            disk=previous,
            incoming=repaired,
            source=source,
            deletion_intent=deletion_intent,
            system_mutation_intent=merged_intent,
        )
        if decision.kind == "reject":
            await self._quarantine_candidate(repaired, previous)
            current_count = _entry_count(previous, "nodes")
            incoming_count = _entry_count(repaired, "nodes")
            if current_count is None or incoming_count is None:
                # Why 不把这条 reason 透出去：第二道闸在"容器读不出来"时借用的是
                # missing_deletion_evidence（它没有自己的形状 reason，见
                # shrink_guard.decide_destructive_write）。真实原因是**画布读不出形状**
                # ——磁盘那份（存盘的文件被手改坏），或入站那份（第一道闸的容器判定本该
                # 先拒掉它）。照原样透出会把排障方向指到"客户端漏交举证"上去。
                # 形状问题的码归第一道闸，所以按它报；顺带也就没有了"给计数编一个数字"
                # 的问题（错误对象的两个字段必须是数）。
                unreadable = previous if current_count is None else repaired
                raise CanvasInvalidSaveRejectedError(validate_canvas_file(unreadable))
            raise CanvasDestructiveSaveRejectedError(
                current_count=current_count,
                incoming_count=incoming_count,
                missing_node_ids=list(decision.missing_node_ids),
                missing_edge_ids=list(decision.missing_edge_ids),
                reason=decision.reason or "missing_deletion_evidence",
            )

        # ⑦′ 版本凭证（本仓延伸，定案 #18／#21①）：**陈旧页的整份快照不许覆盖更新的
        # 服务端状态**。位置＝两道闸之后（"结构坏 / 删除没举证"是更具体的诊断，先给）、
        # 恢复点与落盘之前（拒绝时**盘上一字不动**，也不白留恢复点）。留证照
        # `_quarantine_candidate` 的做法：被拒的候选进隔离区，权威文件不碰。
        #
        # Why 比的是 `repaired`（归一化/裁剪/别名修复之后）而不是入站原样：等价性要按
        # "将来会落盘的那一份"算——那正是持久化层 `skipped` 判定用的同一份。
        if require_base_version or base_version is not None:
            current_version = canvas_version(previous)
            reject_reason: StaleVersionRejectReason | None = None
            if base_version is None:
                # 缺凭证**一律拒、不看内容等价**：跑旧 bundle 的陈旧页根本不带凭证
                # ——它们正是四卡那一笔的页族，不给活口。
                reject_reason = "missing_version"
            elif base_version != current_version:
                # 等价内容例外：入站与盘上等价 ⇒ 无覆盖风险（落盘那一步会按 `skipped`
                # 跳掉），不因凭证陈旧而拒。
                if stable_canvas_hash(repaired) != current_version:
                    reject_reason = "stale_version"
            if reject_reason is not None:
                await self._quarantine_candidate(repaired, previous)
                raise CanvasStaleVersionRejectedError(
                    reason=reject_reason,
                    provided_version=base_version,
                    expected_version=current_version,
                )

        # ⑧ 已确认的大删：**先**留恢复点，写不出来就中止保存。（恢复点那一支）
        if decision.requires_backup:
            suffix = (
                f"nodes{_count_text(_entry_count(previous, 'nodes'))}"
                f"-edges{_count_text(_entry_count(previous, 'edges'))}"
            )
            await asyncio.to_thread(
                self._backups.create_safety_backup, self._canvas_path, suffix
            )

        # ⑨ 耐久落盘：裁剪 → 哈希去重 → 原子替换。别名修复的安全网是 write 的第一句
        # （assert_alias_repair_applied）。
        result = await asyncio.to_thread(
            self._persistence.write, self._canvas_path, repaired, source=source
        )

        # 读出去的东西与冷加载同形。注意**写盘用的是 repaired 原样**：边的默认 type 是
        # 读侧行为（见 apply_read_defaults 的 Why），写之前补上就等于把推导值变成持久
        # 数据——一次"什么都没改"的保存会因此改写磁盘字节。
        self._cached = apply_read_defaults(repaired)

        # Why 只在真的落了盘时记：跳过写入的保存没有产生新的持久化，通知与序号都不该动。
        if not result.skipped:
            self._fence.mark_persisted(revision)
            # 指纹同理（`if (!skipWrite) { stat; 记指纹 }`）：
            # 跳过的写入没有换过磁盘上的字节，上一份指纹仍然是对的。
            self._cached_fingerprint = await asyncio.to_thread(
                self._stat_fingerprint, self._canvas_path
            )
            if self._persisted_callback is not None:
                self._persisted_callback()

        # 换发新凭证：这一支之后盘上就是 `self._cached` 那一份（刚写下去 / 刚被判等价），
        # 所以 `canvas_version` 就是"客户端下一次该基于的那一版"。
        return ReplaceCanvasResult(
            ok=True,
            superseded=False,
            skipped=result.skipped,
            version=canvas_version(self._cached),
        )

    @staticmethod
    def _superseded_replace_result(
        admission: "CanvasWriterFenceState.Admission",
    ) -> ReplaceCanvasResult:
        return ReplaceCanvasResult(
            ok=True, superseded=True, skipped=True, revision=admission.revision
        )

    @staticmethod
    def _noop_replace_result() -> ReplaceCanvasResult:
        return ReplaceCanvasResult(
            ok=True, superseded=False, skipped=True, revision=None
        )

    async def _resolve_replace_incoming(
        self,
        *,
        canvas: CanvasFile | None,
        mutate: (
            Callable[[CanvasFile], CanvasFile | None | Awaitable[CanvasFile | None]] | None
        ),
        disk: CanvasFile,
    ) -> CanvasFile | None:
        """入站画布：调用方直给，或在锁内用回调在磁盘那一份上改出来。

        回调可同步也可返回协程；回 `None` 表示无事可做，由调用方早退。
        """
        if mutate is None:
            return canvas
        produced = mutate(disk)
        if inspect.isawaitable(produced):
            produced = await produced
        return produced

    @staticmethod
    def _merge_replace_incoming(
        incoming: CanvasFile,
        *,
        disk: CanvasFile,
        source: WriteSource,
    ) -> CanvasFile:
        """渲染端整份覆盖前做服务端保留式合并；内部写者不合并。"""
        if source == RENDERER_WRITE_SOURCE:
            return sanitize_server_owner_data(incoming, disk)
        return incoming

    @staticmethod
    def _warn_if_slow_replace(started: float) -> None:
        elapsed_ms = (time.monotonic() - started) * 1000
        if elapsed_ms > SLOW_SAVE_WARN_MS:
            logger.warning(
                "canvas save took %.0fms, exceeded %dms", elapsed_ms, SLOW_SAVE_WARN_MS
            )

    def _finalize_replace_change(
        self,
        *,
        result: ReplaceCanvasResult,
        disk: CanvasFile,
        source: WriteSource,
        change_origin: CanvasChangeOrigin,
    ) -> tuple[ReplaceCanvasResult, CanvasChangeSet]:
        """落盘后的增量证据：真落盘且非渲染端才占序号并算桶，其余回空变更集。"""
        if result.skipped or source == RENDERER_WRITE_SOURCE:
            return result, CanvasChangeSet(
                buckets={},
                sequence=self._canvas_change_sequence,
                generation_status_changed=False,
                generation_placeholder_added=False,
                added_asset_ids=(),
                change_origin=change_origin,
            )
        self._canvas_change_sequence += 1
        structural_change = _canvas_change_set(disk, self._cached)
        change = CanvasChangeSet(
            buckets=structural_change.buckets,
            sequence=self._canvas_change_sequence,
            generation_status_changed=structural_change.generation_status_changed,
            generation_placeholder_added=structural_change.generation_placeholder_added,
            added_asset_ids=structural_change.added_asset_ids,
            change_origin=change_origin,
        )
        return dataclass_replace(result, change=change), change

    async def replace_canvas(
        self,
        *,
        canvas: CanvasFile | None = None,
        mutate: (
            Callable[[CanvasFile], CanvasFile | None | Awaitable[CanvasFile | None]] | None
        ) = None,
        source: WriteSource,
        deletion_intent: dict[str, Any] | None = None,
        system_mutation_intent: dict[str, Any] | None = None,
        revision: int | None = None,
        base_version: str | None = None,
        require_base_version: bool = False,
        change_origin: CanvasChangeOrigin = CHANGE_ORIGIN_USER,
        notify: bool = True,
    ) -> ReplaceCanvasResult:
        """全量替换画布：准入 → 锁内准备 → 锁内提交 → 锁外通知。

        `canvas` 与 `mutate` **二选一**：

        - `canvas=`：入站就是调用方给的那份；
        - `mutate=`：把改动作搬进本方法的锁内。回调拿到**冷加载出来的磁盘那一份**，
          返回新画布；回 `None` 表示无事可做（不落盘、不通知）。

        `mutate` 的价值：先读再整份覆盖是两次取锁，中间有丢更新窗口；`mutate` 把
        读→改→写收进同一段临界区，同时仍只经过这一个写漏斗。回调可同步也可返回
        协程，但都跑在锁内；在里面等 I/O 会占住唯一的画布锁，慢活应先在锁外做完。

        `base_version` / `require_base_version`：渲染端整份覆盖必须带版本凭证；
        内部写者改的是刚读出的盘上那一份，不要求凭证。判定在持久化管线中，
        凭证不符则拒（等价内容例外）。

        `notify=False`：只落盘、不广播生成证据。它不是"版本不动"——回执类写口仍推进
        版本，并自行补发版本推进帧；普通写路径默认 `True`。

        `change_origin`：这一笔的来路，默认 `user`；生成链落盘点显式传 `generation`。

        ⚠️ 回调拿到的是**活缓存对象**（与 `get_canvas` 同一份，不是副本）。请返回
        新对象，别就地改后回 `None`——那会留下内存已变、磁盘未变且无报错的静默分叉。
        就地改并回同一个对象是正常路径，照常落盘。
        """
        if (canvas is None) == (mutate is None):
            raise ValueError("replace_canvas 要且只能给 canvas / mutate 之一")
        started = time.monotonic()

        async with self._lock.acquire():
            superseded = self._admit_replace(revision)
            if superseded is not None:
                return superseded

            prepared = await self._prepare_locked_replace(
                canvas=canvas, mutate=mutate, source=source
            )
            if isinstance(prepared, ReplaceCanvasResult):
                return prepared

            committed = await self._commit_locked_replace(
                prepared,
                source=source,
                deletion_intent=deletion_intent,
                system_mutation_intent=system_mutation_intent,
                revision=revision,
                base_version=base_version,
                require_base_version=require_base_version,
                change_origin=change_origin,
                started=started,
            )

        if notify:
            await self._notify_canvas_changed(
                source, committed.result, committed.change
            )
        return committed.result

    def _admit_replace(self, revision: int | None) -> ReplaceCanvasResult | None:
        """准入：过期快照到此为止，连盘都不读。"""
        admission = self._fence.admit(revision)
        return self._superseded_replace_result(admission) if admission.superseded else None

    async def _prepare_locked_replace(
        self,
        *,
        canvas: CanvasFile | None,
        mutate: (
            Callable[[CanvasFile], CanvasFile | None | Awaitable[CanvasFile | None]] | None
        ),
        source: WriteSource,
    ) -> _PreparedReplace | ReplaceCanvasResult:
        """锁内准备：冷加载（失败向上抛，不退化空画布）→ 入站/回调 → 合并。"""
        disk = await self._load_canvas_unlocked()
        incoming = await self._resolve_replace_incoming(
            canvas=canvas,
            mutate=mutate,
            disk=disk,
        )
        if incoming is None:
            return self._noop_replace_result()
        merged = self._merge_replace_incoming(incoming, disk=disk, source=source)
        return _PreparedReplace(disk=disk, merged=merged)

    async def _commit_locked_replace(
        self,
        prepared: _PreparedReplace,
        *,
        source: WriteSource,
        deletion_intent: dict[str, Any] | None,
        system_mutation_intent: dict[str, Any] | None,
        revision: int | None,
        base_version: str | None,
        require_base_version: bool,
        change_origin: CanvasChangeOrigin,
        started: float,
    ) -> _CommittedReplace:
        """锁内提交：持久化漏斗 → 慢写告警 → 增量桶；序号只在真落盘时推进。"""
        result = await self._persist_pipeline(
            incoming=prepared.merged,
            previous=prepared.disk,
            source=source,
            deletion_intent=deletion_intent,
            system_mutation_intent=system_mutation_intent,
            revision=revision,
            base_version=base_version,
            require_base_version=require_base_version,
        )
        self._warn_if_slow_replace(started)
        result, change = self._finalize_replace_change(
            result=result,
            disk=prepared.disk,
            source=source,
            change_origin=change_origin,
        )
        return _CommittedReplace(result=result, change=change)

    # ── 插件节点 data 写口（`CanvasPluginNodePatchService.patchData`）─────

    async def patch_node_data(
        self,
        node_id: Any,
        plugin_id: Any,
        patch: Mapping[str, Any],
        *,
        event_bus: EventBus | None = None,
    ) -> bool:
        """把 `patch` 浅合并进某个插件节点的 `data`，落盘，广播。（`patchData` 的对应物）

        流程：画布锁内读画布 → 按 `id` 找节点并校验 `data.pluginId` 与入参相等
        （不等 ⇒ 回 `False`，一格不动）→ 给 patch 分配 comfyui 副本序号 → 浅合并进
        节点 `data` → 常态写落盘 → 向 `event_bus` 发 `canvas:updated`
        （载荷带 `updatedNodes`）→ 回 `True`。

        回 `True` = 合上了、且**已走完写漏斗落盘**；回 `False` = **一格没动**
        （画布上没有这个 `id`，或那个节点的 `data.pluginId` 与入参对不上）。
        **两格都不抛**——都回 `false`，调用方拿它当"这一步没做成"的判据。

        | 语义 | 这里 |
        |---|---|
        | `runExclusive` 罩住"读→改→写" | `replace_canvas(mutate=…)`——**同一段临界区** |
        | `data?.pluginId !== pluginId → return false` | 同（`data` 不是对象时按空表判，于是必然不等） |
        | `assignComfyUiCopyOrdinal` | `protocol.assign_comfyui_copy_ordinal`（照旧） |
        | `updatePlaceholderData` 浅合并 | `placeholder_lifecycle.update_placeholder_data`（**复用**，不另写一份） |
        | `persistLocked(…, {kind:'non-destructive'})` | 常态写：**不挂** `deletion_intent` / `system_mutation_intent` |
        | `emit("canvas:updated", {updatedNodes})` | `event_bus` 注入点，`None` = 不发 |

        ⚠️ **写种那一格是定过的**（协议约定）：`CANVAS_NON_DESTRUCTIVE_WRITE`
        （`{kind:'non-destructive'}`）在本仓管线上**切不动**成任何一个现有
        参数，所以照"常态写"落地，**不新造参数**——闸那条轴本来也由"入站 vs 磁盘的 id
        差集"在管线上判，与写种无关。

        ⚠️ **广播没有接入点**：本仓没有事件总线（口径见 `canvas/event_bus.py`）。
        `event_bus=None` 时**既不拼也不发**——载荷字面量就在 `if … is not None` **之内**，
        与 `generation_sweep.py` 同一形状。（"照拼但不发"是同模块
        `NullEventBus` 那一族的形状，本格不是它。）接真总线是接线层的事，本层只留缝。

        ⚠️ **不看 `node.type`**：这一格只判 `data.pluginId`。认 `type === "file"` 的是
        **读侧**的 `resolveRuntimeWorkflow`——两处别混。

        ⚠️ **`plugin_id` 只作闸用，不做白名单**：`patchData` 是**插件通用**的
        （只把 `comfyui` 当特例去做副本序号），所以任何 `pluginId` 都能写自己的节点。
        """
        # Why 在这里判而不是在回调里：`patch` **不是运行时条件，是用法错误**——
        # 它不是映射时"合并不进去"这件事没有语义可言（在 JS 里展开一个标量
        # 静默等于什么都没写）。同 `update_text_node_content` 对非字符串内容的处置。
        if not isinstance(patch, Mapping):
            raise TypeError(f"node data patch must be a mapping, got {patch!r}")

        # Why 延迟 import：placeholder_lifecycle 顶层 import Canvas，是环
        # （同一理由见 `_load_canvas_unlocked` 里 generation_sweep 那一处注释）。
        from .placeholder_lifecycle import update_placeholder_data

        applied = False
        updated_nodes: list[CanvasNode] = []

        def mutate(canvas: CanvasFile) -> CanvasFile | None:
            nonlocal applied, updated_nodes
            node = next(
                (
                    candidate
                    for candidate in canvas["nodes"]
                    if isinstance(candidate, Mapping) and candidate.get("id") == node_id
                ),
                None,
            )
            # 节点不在时也按空表处理——于是
            # "没这个节点"与"data 里 pluginId 对不上"能合并成同一句守卫。
            data = node.get("data") if node is not None else None
            if not isinstance(data, Mapping):
                data = {}
            if node is None or data.get("pluginId") != plugin_id:
                return None

            outcome = update_placeholder_data(
                canvas,
                node_id,
                assign_comfyui_copy_ordinal(canvas["nodes"], node_id, plugin_id, data, patch),
            )
            applied = True
            updated_nodes = [dict(candidate) for candidate in outcome["updatedNodes"]]
            return cast(CanvasFile, outcome["canvas"])

        await self.replace_canvas(mutate=mutate, source="internal")

        # `return false` 落在 `emit` **之前**：没做成就不广播。
        if applied and event_bus is not None:
            event_bus.emit(
                "canvas:updated",
                {"type": "canvas_updated", "updatedNodes": updated_nodes},
            )
        return applied

    async def record_generation_task_receipt(
        self, node_id: Any, receipt: Mapping[str, Any]
    ) -> bool:
        """把云端任务回执写到**在途节点**上（`recordGenerationTaskReceipt` 的对应物）。

        流程：画布锁内读画布 → 按 `id` 找在途节点（找不到 ⇒ 静默返回、一个字节
        不写）→ attempt 栅栏（见 `_generation_task_receipt_is_stale`）→ 把
        `generationTaskReceipt` 浅合并进节点 `data` → 有更新才落盘。

        | 语义 | 这里 |
        |---|---|
        | `runExclusive` 罩住"读→改→写" | `replace_canvas(mutate=…)`——同一段临界区 |
        | 找不到节点 ⇒ 静默返回 | 回 `False`、一个字节不写（不 warn） |
        | attempt 栅栏 | `_generation_task_receipt_is_stale`（`null` 也算"给了"，见那件） |
        | `updatePlaceholderData` 浅合并 | `placeholder_lifecycle.update_placeholder_data`（复用） |
        | 形状 | 写侧先按**读方**筛一遍（`_normalize_generation_task_receipt`） |

        回 `True` ＝ 真的落盘了；回 `False` ＝ 没写（节点不在 / attempt 过期 / 形状读方认不出）。
        **不抛**（除非 `receipt` 不是映射——那是用法错误）：这是 best-effort 的一跳，
        调用方按"生成不能因为回执写不上而失败"处理。
        """
        # Why 在这里判而不是让 JS 展开一个标量：`{...receipt}` 对非对象静默等于空对象，
        # 写下去就是一份读方永远认不出的桶。同 `patch_node_data` 的 `patch` 那一格。
        if not isinstance(receipt, Mapping):
            raise TypeError(f"generation task receipt must be a mapping, got {receipt!r}")
        if not isinstance(node_id, str) or not node_id:
            return False
        normalized = _normalize_generation_task_receipt(receipt)
        if normalized is None:
            logger.warning(
                "[canvas-placeholder] receipt skipped node=%r reason=invalid_receipt receipt=%r",
                node_id,
                dict(receipt),
            )
            return False

        # Why 延迟 import：placeholder_lifecycle 顶层 import Canvas，是环
        # （同一理由见 `patch_node_data` 那一处）。
        from .placeholder_lifecycle import update_placeholder_data

        applied = False

        def mutate(canvas: CanvasFile) -> CanvasFile | None:
            nonlocal applied
            target = next(
                (
                    node
                    for node in canvas["nodes"]
                    if isinstance(node, Mapping) and node.get("id") == node_id
                ),
                None,
            )
            if target is None:
                # `if (!target) return;`——不 warn：节点被删是正常路径。
                return None
            data = target.get("data")
            if _generation_task_receipt_is_stale(
                data if isinstance(data, Mapping) else {}, normalized
            ):
                logger.warning(
                    "[canvas-placeholder] receipt skipped id=%s reason=stale_attempt task=%s",
                    node_id,
                    normalized["taskId"],
                )
                return None
            outcome = update_placeholder_data(
                canvas, node_id, {GENERATION_TASK_RECEIPT_DATA_KEY: dict(normalized)}
            )
            if not outcome["updatedNodes"]:
                return None
            applied = True
            return cast(CanvasFile, outcome["canvas"])

        # ★ `notify=False`：回执**本身**不是结构性画布变更，这一跳也不 emit
        # （只 `persistCanvas`）。
        # ★ P-258 第三轮更正（E76 0.3.2 跑过）：**不发帧 ≠ 版本不动**。这一笔真落盘
        # 会把版本推进一格，而生成完成链随后那一笔（成功终态清回执）会把帧上的版本
        # 又抛在后面 ⇒ 客户端拿帧版本保存必 409 STALE。故写盘完补发一帧
        # （`_announce_version_advance`）；内容桶照旧不参与"整份重取"那一档的判断，
        # 对端拿到的是"版本已推进"的增量帧，合并时顺带换发保存凭证。
        # 写漏斗的校验/备份/耐久落盘一样不少。
        result = await self.replace_canvas(
            mutate=mutate,
            source=INTERNAL_WRITE_SOURCE,
            change_origin=CHANGE_ORIGIN_GENERATION,
            notify=False,
        )
        await self._announce_version_advance(INTERNAL_WRITE_SOURCE, result)
        return applied

    async def clear_generation_task_receipt(
        self, node_id: Any, *, task_id: str | None = None
    ) -> bool:
        """成功终态抹掉节点上的任务回执（`delete` 那一句的对应物）。

        清除这一格发生在**产物落进同一节点**的那条路上（`addNodesToCanvas` 的
        `replaceNodeId` 支），且外面已经有一道 attempt 栅栏。本仓当前的产物回画布
        是"新建节点"（`canvas_materializer`），在途节点不会被原地填充——所以清这一格
        由引擎在成功终态显式调。

        `task_id` 是**第二道栅栏**：只清"这次任务写下的那一条"。没有它，一次迟到的
        成功会抹掉同一节点上**新尝试**的回执（attempt 栅栏避免这件事；本仓
        今天的卡还没有 attempt，taskId 是手里唯一能对上的身份）。

        回 `True` ＝ 真抹掉并落盘；`False` ＝ 没动（节点不在 / 本来就没有回执 /
        taskId 对不上）。
        """
        if not isinstance(node_id, str) or not node_id:
            return False

        # `UNDEFINED` 是"抹键"而不是"写 null"（`update_placeholder_data` 的既有语义）。
        from .placeholder_lifecycle import UNDEFINED, update_placeholder_data

        applied = False

        def mutate(canvas: CanvasFile) -> CanvasFile | None:
            nonlocal applied
            target = next(
                (
                    node
                    for node in canvas["nodes"]
                    if isinstance(node, Mapping) and node.get("id") == node_id
                ),
                None,
            )
            if target is None:
                return None
            data = target.get("data")
            current = (
                data.get(GENERATION_TASK_RECEIPT_DATA_KEY)
                if isinstance(data, Mapping)
                else None
            )
            if not isinstance(current, Mapping):
                return None
            if task_id is not None and current.get("taskId") != task_id:
                logger.warning(
                    "[canvas-placeholder] receipt clear skipped id=%s reason=task_mismatch "
                    "current_task=%s expected_task=%s",
                    node_id,
                    current.get("taskId"),
                    task_id,
                )
                return None
            outcome = update_placeholder_data(
                canvas, node_id, {GENERATION_TASK_RECEIPT_DATA_KEY: UNDEFINED}
            )
            if not outcome["updatedNodes"]:
                return None
            applied = True
            return cast(CanvasFile, outcome["canvas"])

        # ★ `notify=False`：同写口——清回执本身也不是结构性画布变更。
        # ★ P-258 第三轮：但**版本照样推进**（E76 的 V3 就是这一笔）⇒ 真写盘后补发
        # 一帧带新版本的通知；没写盘（没回执可清 / taskId 对不上）一发都不发。
        result = await self.replace_canvas(
            mutate=mutate,
            source=INTERNAL_WRITE_SOURCE,
            change_origin=CHANGE_ORIGIN_GENERATION,
            notify=False,
        )
        await self._announce_version_advance(INTERNAL_WRITE_SOURCE, result)
        return applied

    async def _quarantine_candidate(self, candidate: CanvasFile, disk: object) -> None:
        """把被拒的入站候选留一份证据；权威 canvas.json 一个字都不动。

        Why 候选而不是权威：隔离区装的是**差点覆盖权威的那一份坏候选**（作为证据），
        恢复点目录装的才是"被替换前的好状态"。两者装反比没有更坏——排障的人会把候选
        当权威读，据此得出完全相反的结论。

        Why current_count 可以是 None：磁盘那份可能读不出节点数（第二道闸的容器闸判的
        就是这件事），此时名字里写 unknown 而不是 0（见 _UNREADABLE_COUNT）。
        """
        await asyncio.to_thread(
            self._backups.quarantine_rejected_snapshot,
            self._canvas_path,
            candidate,
            _entry_count(disk, "nodes"),
        )


__all__: list[str] = [
    "AsyncMutex",
    "Canvas",
    "CanvasWriterFenceState",
    "ReplaceCanvasResult",
    "VaultIndexStartupError",
    "apply_read_defaults",
    "canvas_version",
]
