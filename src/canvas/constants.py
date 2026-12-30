"""画布内核的全部常量。

Why: 本文件是这些常量的唯一定义处——服务端从这里取值；与前端共享的键表落在
同目录的 `asset_projected_data_keys.json`。读取方只按名字取值，不按位置取值。
禁止"顺手调优"：每个值都有调用点或契约测试依赖，改动前先确认调用面。
"""

import json
from pathlib import Path
from typing import Any, Final

# ── 一、版本与画布结构 ─────────────────────────────────────────
# 画布文档的骨架：格式代际、组层级、节点类型全集、边类型与校验上限。
# 这几项共同定义"一份画布文档由什么构成"，校验、冷加载与读写面都按本组判断合法性。
CANVAS_VERSION: Final = 1

# 组永远压在所有内容之下。
GROUP_Z_INDEX: Final = -100

CANVAS_NODE_TYPES: Final = (
    "image",
    "video",
    "audio",
    "text",
    "file",
    "placeholder",
    "table",
    "group",
    "sticker",
)

# 有资产的五种。table / placeholder / group / sticker 永远没有 assetId。
ASSET_BACKED_TYPES: Final = ("image", "video", "audio", "text", "file")

# 边类型全集就这一个。schema 允许任意字符串，但所有创建路径只产生它。
DERIVATION_EDGE_TYPE: Final = "derivation"

# 结构校验一次最多收集这么多条 issue 就收手——调用方只需要"被拒 + 大致原因"，
# 而一份彻底损坏的画布能产出成千上万条。
MAX_ISSUES: Final = 5

# ── 二、磁盘持久化：备份、隔离与原子写 ─────────────────────────
# 这一组服务同一件事：画布文件落盘时的安全网——保留多少份备份、隔离区多大、
# 临时文件怎么命名、哪些文件系统错误值得退避重试。它们共用一套目录与清理节奏，
# 改动其中一项要同时看备份和写入两条路径。
MAX_BACKUPS: Final = 10
MAX_BACKUP_BYTES: Final = 100 * 1024 * 1024
MAX_QUARANTINED_SNAPSHOTS: Final = 5
MAX_QUARANTINE_BYTES: Final = 50 * 1024 * 1024
STALE_BACKUP_TEMP_AGE_MS: Final = 24 * 60 * 60 * 1000
BACKUP_DIR_NAME: Final = "canvas-backups"
QUARANTINE_DIR_NAME: Final = "rejected"
BACKUP_TEMP_PREFIXES: Final = (".tmp-copy-", ".tmp-canvas-backup-")

# 这三类文件系统错误是"暂时性"的：Windows 上杀毒 / 索引器 / 别的进程正占着句柄，
# 等一会儿就好。对它们统一退避重试——**不重试就等于丢一次保存**，而且丢得毫无痕迹。
TRANSIENT_FILE_OPERATION_ERROR_CODES: Final = ("EBUSY", "EPERM", "EACCES")

# 退避间隔（毫秒）。四个间隔 = 最多五次尝试（含第一次）。
FILE_OPERATION_RETRY_DELAYS_MS: Final = (80, 200, 500, 1000)

# 备份复制用的临时文件前缀（与画布原子写的临时名区分开）。
DURABLE_COPY_TEMP_PREFIX: Final = ".tmp-copy-"

# Why 0600：备份复制出来的是一份"目标还不存在"的文件，权限从建的那一刻就定死，
# 不留给 umask 去决定。
DURABLE_COPY_FILE_MODE: Final = 0o600

# ── 三、请求与性能红线 ─────────────────────────────────────────
# 网关入口的体量上限与慢操作告警阈值：超过体量直接拒绝；慢阈值只告警不阻断，
# 用于暴露锁等待与保存变慢。
MAX_REQUEST_BODY_BYTES: Final = 16 * 1024 * 1024
SLOW_SAVE_WARN_MS: Final = 3_000
SLOW_LOCK_WAIT_WARN_MS: Final = 1_000

# ── 四、缩水保护 ───────────────────────────────────────────────
# 入站快照的节点数相对磁盘大幅减少时触发人工确认，防止一次坏保存吃掉整张画布。
# 画布还小的时候不启用护栏。
# 低于这个节点数就不启用护栏——画布还小，无所谓。
SHRINK_GUARD_MIN_NODES: Final = 10
# 入站节点数跌破"当前 × 此比例"即视为可疑大删。注意判定用 `<` 不是 `<=`。
SHRINK_GUARD_RATIO: Final = 0.5

# ── 五、画布模式 ───────────────────────────────────────────────
# 画布只有自由画布和工作流两种模式。默认值用具名常量表达，不靠元组下标——
# `CANVAS_MODES[0]` 只说明位置，不说明语义，曾因此取错成 `freeform`。
CANVAS_MODE_FREEFORM: Final = "freeform"
CANVAS_MODE_WORKFLOW: Final = "workflow"

CANVAS_MODES: Final = (CANVAS_MODE_FREEFORM, CANVAS_MODE_WORKFLOW)

# 空画布的 mode：工厂的默认值与"文件不存在"那条调用点都是 workflow。
# Why 单独一个常量：调用方问的是"空画布该是什么 mode"，不是"元组第几个"，
# 语义写死在名字里，tuple 顺序变化不会改变默认值。
EMPTY_CANVAS_MODE: Final = CANVAS_MODE_WORKFLOW

# ── 六、资产投影键表（前后端唯一事实源：`asset_projected_data_keys.json`）────
# ★ `prompt` / `model_id` / `params` / `reference*Ids` 在本版没有资产库 meta 层作为
# 权威存储——画布读回只吃画布文件里的 `data`
# （`web/src/canvas/useCanvasDocument.ts` 的 `projectNode`），资产行不会回填。
# 若把它们当"权威在资产库"的投影缓存裁掉，用户写的提示词、任务卡的 `model_id`、
# 生成参数就会保存即丢。
#
# 逐键判定（键名／是否裁剪／权威存储／依据／处置）落在同目录的
# `asset_projected_data_keys.json`；前端 `web/src/canvas/persistFile.ts` 与本文件
# 读**同一份**。不要在代码里再写第二份列表——两处各算一套就会漂。
# 读不到 / 形状坏 ⇒ 这里当场抛：宁可启动失败，也不许静默退回一张猜出来的表。
_ASSET_PROJECTED_KEY_TABLE_PATH: Final = Path(__file__).with_name(
    "asset_projected_data_keys.json"
)


def _load_asset_projected_key_table() -> tuple[dict[str, Any], ...]:
    """读共享键表并逐项校验；任何一处坏形状都抛（不跳过、不猜测）。"""
    try:
        raw = json.loads(_ASSET_PROJECTED_KEY_TABLE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(
            "asset projected key table is missing or unreadable: "
            f"{_ASSET_PROJECTED_KEY_TABLE_PATH}: {error}"
        ) from error
    entries = raw.get("keys") if isinstance(raw, dict) else None
    if not isinstance(entries, list) or len(entries) == 0:
        raise RuntimeError(
            "asset projected key table must contain a non-empty 'keys' array: "
            f"{_ASSET_PROJECTED_KEY_TABLE_PATH}"
        )
    table: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        where = f"{_ASSET_PROJECTED_KEY_TABLE_PATH} keys[{index}]"
        if not isinstance(entry, dict):
            raise RuntimeError(f"{where} must be an object")
        key = entry.get("key")
        if not isinstance(key, str) or len(key) == 0:
            raise RuntimeError(f"{where}.key must be a non-empty string")
        if key in seen:
            raise RuntimeError(f"{where}.key is duplicated: {key!r}")
        seen.add(key)
        if not isinstance(entry.get("prune"), bool):
            raise RuntimeError(f"{where}.prune must be a boolean")
        for field in ("authority", "basis", "action"):
            value = entry.get(field)
            if not isinstance(value, str) or len(value) == 0:
                raise RuntimeError(f"{where}.{field} must be a non-empty string")
        table.append(entry)
    return tuple(table)


ASSET_PROJECTED_DATA_KEY_TABLE: Final = _load_asset_projected_key_table()

# 只有 prune=true 的键进裁剪集合；判据是 `is True`，不靠真值（防字符串 "false"）。
ASSET_PROJECTED_DATA_KEYS: Final = tuple(
    entry["key"] for entry in ASSET_PROJECTED_DATA_KEY_TABLE if entry["prune"] is True
)

# ── 七、节点 data 键表：瞬时键、遗留键与服务端拥有字段 ─────────────
# 节点 `data` 里哪些键写盘就删、哪些是历史遗留需要读回兼容、哪些以磁盘为准
# 不允许旧快照回滚——三张表一起定义节点 data 的持久化边界。

# 表格内容的瞬时内容版本号键。写路径由 `table_node.next_table_node_data` 写进
# 节点 `data`，落盘时由下面的 `TRANSIENT_DATA_KEYS` 摘掉。
# **它没有持久载体**：网关缓存装的是裁剪后的画布 ⇒ 读面必须由
# `Canvas.get_canvas` 从内存记录处贴回
# （`table_node.attach_table_revisions`），否则客户端永远等不到
# "这一格变了"。
TABLE_REVISION_KEY: Final = "tableRevision"

# 文本内容的瞬时内容版本号键。与 `TABLE_REVISION_KEY` 同族同理由，
# 只是三处不同：写路径是 `Canvas` 的三条文本写法（改内容／锚点套用／锚点回溯），
# 节点上的文件引用键是 `data.path`（`asset_projection` 投影的资产路径，不是表格的
# `data.tablePath`），记录处在 `service._text_content_revisions`。
# 读面同样由 `get_canvas` 从内存记录处贴回
# （`text_node.attach_text_revisions`）。
TEXT_REVISION_KEY: Final = "textRevision"

# 瞬时键：只在内存里活，写盘就删。
TRANSIENT_DATA_KEYS: Final = (TEXT_REVISION_KEY, TABLE_REVISION_KEY, "assetMissing")

# 旧多图遗留键。注意 `histroy` 是历史遗留的拼写错误——保持原样，不要"修正"。
RETIRED_MULTI_IMAGE_DATA_KEYS: Final = (
    "imageIds",
    "primaryImageIndex",
    "imageStatuses",
    "imageErrors",
    "history",
    "activeHistoryIndex",
    "histroy",
)

# 冗余副本：assetId / cloneOf 在节点顶层已有权威位置。
REDUNDANT_MIRROR_DATA_KEYS: Final = ("assetId", "cloneOf")

# 服务端拥有字段：以磁盘为准，渲染端的旧快照不能回滚它们。
SERVER_OWNER_DATA_KEYS: Final = (
    "generationAttemptId",
    "cloudTaskId",
    "cloudTraceId",
    "providerTaskId",
    "generationTaskReceipt",
    "retryPayload",
    "refundStatus",
    "refundedCredits",
    "refundRecheckedAt",
)

# P-437：节点级服务端拥有字段。旧空卡快照不能把已落图的绑定清空。
# 只在「磁盘有非空 assetId + 入站同 id 没有非空 assetId」时生效（见
# `shrink_guard.sanitize_server_owner_data`），换另一个非空 assetId 是合法路径。
SERVER_OWNER_NODE_KEYS: Final = ("assetId", "isEmpty")

# P-437：资产投影 data 键。旧空卡快照缺 path/name 时不得把磁盘成品卡的投影抹掉；
# 与 `asset_projection.build_asset_node_data` 写入的投影键同源。
SERVER_OWNER_ASSET_DATA_KEYS: Final = ("assetId", "path", "name")

# 边的 data 只留这些键；其余（prompt / model）是当次生成的血缘快照，权威在资产行。
EDGE_DATA_KEEP_KEYS: Final = ("time",)

# ── 八、生成状态与草稿保护 ─────────────────────────────────────
# 生成中的节点有一套"第二档锁定"：命中特定状态时，状态与排障字段以磁盘为准；
# 草稿在这些状态下也不许删。这里的四态锁定与 `ERROR_STATUSES` 的三态**不是同一个概念**：
# 排队暂停属于在途生成，不属于"出错"。
# Why 七个键、四个状态：只锁 `status` / `errorMessage` 两个键不够——`errorReason` /
# `generationStartedAt` / `estimatedRemainingWait*` 都是排障要用的，`queue_paused`
# 更是在途生成的一种状态：漏了它，排队中的节点会被渲染端的旧快照覆写；
# 只锁两个键则这五项全部失守。

# 触发第二档锁定的状态。
GUARDED_GENERATION_STATUSES: Final = (
    "error",
    "recoverable_error",
    "status_unknown",
    "queue_paused",
)

# 命中上面任一状态时，这些字段一律以磁盘为准。
GUARDED_GENERATION_DATA_KEYS: Final = (
    "status",
    "error",
    "errorMessage",
    "errorReason",
    "generationStartedAt",
    "estimatedRemainingWaitSeconds",
    "estimatedRemainingWaitMinutes",
)

# 什么算"生成出错"：三态。注意它与 `DRAFT_PROTECTED_GENERATION_STATUSES` 的七态
# **不是一回事**：七态是"草稿受保护"，这个是"出错了"。
ERROR_STATUSES: Final = ("error", "recoverable_error", "status_unknown")

# 草稿是节点上的一个 map，每条自带 prompt / promptJson / dirty。
POPOVER_DRAFT_DATA_KEY: Final = "popoverDraft"

# 这七种状态下，草稿**不许删**——用户正等着它（生成中、或出错了要重试）。
DRAFT_PROTECTED_GENERATION_STATUSES: Final = (
    "pending",
    "generating",
    "loading",
    "error",
    "recoverable_error",
    "status_unknown",
    "queue_paused",
)

# ── 九、high-blast 的 reason 允许清单 ──────────────────────────
# Why 单独一份、而不是复用 SYSTEM_MUTATION_REASONS：本清单的五个取值都包含在那边，
# 但**用途不同**——这份只在大删二次确认那一个分支里被读（全库唯一使用点），作用是
# "这个内部写者自称的理由够不够免掉二次确认"。把它当成通用形状校验的准入条件
# 是错的：内部写者合成的默认 reason 是 `storage-migration`，**不在这份清单里**
# ——一旦混用，内部写者的归一化保存会全部 409。
HIGH_BLAST_SYSTEM_REASON_ALLOWLIST: Final = (
    "explicit-node-delete",
    "node-id-migration",
    "group-reconciliation",
    "reference-materialization",
    "placeholder-cleanup",
)

# ── 十、读面呈现上限 ───────────────────────────────────────────
# 摘要、节点详情、分页与搜索的默认边界：全部有上限或有默认值，防止一次请求
# 拉出整库正文或无限记忆化。

# 摘要里 promptSnippet 的截断长度。判据是 `> LIMIT`（大于），截断后补 U+2026。
PROMPT_SNIPPET_LIMIT: Final = 100

# 节点详情里 group 的 childIds 上限；超了只给前 N 个 + childIdsTotal。
NODE_DETAIL_CHILD_IDS_LIMIT: Final = 50

# 列表与搜索的默认每页条数。
# Why 它同时是"不传 limit 时的默认值"和分页边界的输入：不传时取 50；
# 而 `limit <= 0` 表示**全要**（终点取列表长度，不是 `offset + limit`，见 `src/canvas/read_surface.py` 的 `_page_bounds`）。
DEFAULT_PAGE_LIMIT: Final = 50

# 搜索默认只搜这两个域。
# Why 不含 `textContent`：那个域要**逐个读盘**——默认打开会让每一次搜索都变成 N 次文件读。
# 要用必须显式点名。
SEARCH_DEFAULT_FIELDS: Final = ("name", "prompt")

# 合法的搜索域名白名单：`name` / `prompt` / `textContent`。
#
# Why 它必须**大小写敏感**、且与 `SEARCH_DEFAULT_FIELDS` 分开：
# `src/server/app.py` 的 `parse_search_fields` 用本集合做成员过滤、不转小写——
# `"NAME"` 因为大小写不符被**滤掉**（不是被小写化）。与它相对的是同文件的
# `parse_include_list`（assets 列表的 `include=metadata`）：后者统一转小写、
# 且保留未知 token。搜索路由走的是**前者**。
# 默认域决定"不点名时搜什么"，白名单决定"点名时哪些名字算数"。
SEARCH_FIELD_VALUES: Final = frozenset({"name", "prompt", "textContent"})

# 节点详情记忆化的条目上限。
# Why 有上限：详情带正文，一条几 KB——不封顶就是一条内存泄漏，只是漏得慢。
NODE_DETAIL_MEMO_MAX: Final = 256
