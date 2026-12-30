/** G 资产面（B13）—— 路径常量、URL 构造器、体键、回体形状与上屏文案。
 *
 * ## 坐标约定（本模块组统一）
 *
 * - `src/...:行号` = 本仓库后端（`<repo>/src/...`，行号＝常量/装饰器那一行）。
 *
 * ## 本族九条口是谁（后端坐标逐条核过）
 *
 * | 本文件这条 | 路由 | 出处（py） | 成功码 | 回体 |
 * |---|---|---|---|---|
 * | `ASSET_SURFACE_ASSETS_API_PATH` | `GET /api/assets`（`?path=`／`?include=metadata`） | `src/server/routers/assets.py` 的 `GET_ALL_ASSETS_PATH`／`get_all_assets` | 200 | `{assets: [...]}` |
 * | `ASSET_SURFACE_TEXT_ASSET_API_PATH` | `POST /api/files/text-asset` | `assets.py` 的 `CREATE_TEXT_ASSET_PATH`／`create_text_asset_route` | **201** | `{ok, assetId, path}` |
 * | （`assetSurfaceFolderPath`） | `GET /api/assets/{folder:path}` | `src/server/routers/asset_surface.py` 的 `GET_ASSETS_BY_FOLDER_PATH`／`get_assets_by_folder` | 200 | **裸数组**（无信封） |
 * | （`assetSurfaceMetadataPath`） | `PATCH /api/assets/{asset_id}/metadata` | `src/server/routers/asset_surface.py` 的 `UPDATE_ASSET_METADATA_PATH`／`update_asset_metadata_route` | 200 | `{ok, metadata}` |
 * | （`assetSurfaceTagsPath`） | `PATCH /api/assets/{asset_id}/tags` | `asset_tags.py` 的 `UPDATE_ASSET_TAGS_PATH`／`update_asset_tags_route` | 200 | `{ok, tagIds}` |
 * | `ASSET_SURFACE_TAGS_BATCH_API_PATH` | `PATCH /api/assets/tags/batch`（**覆写**批量） | `asset_tags_batch.py:63`／`:137` | 200 | `{ok, updatedAssets}` |
 * | （`assetSurfaceMergeCandidatePath`） | `POST /api/assets/{asset_id}/merge-candidate` | `asset_tags.py` 的 `MERGE_CANDIDATE_PATH`／`merge_candidate_route` | **201** | `{ok: true}` |
 * | （`assetSurfaceRemoveMissingPath`） | `POST /api/assets/{asset_id}/remove-missing` | `asset_tags.py` 的 `REMOVE_MISSING_PATH`／`remove_missing_route` | **201** | `{ok: true}` |
 * | （`assetSurfaceLocatePath`） | `POST /api/assets/{asset_id}/locate` | `asset_tags.py` 的 `LOCATE_MISSING_PATH`／`locate_missing_route` | **201** | `{ok: true}` |
 * | `ASSET_SURFACE_RECONCILE_API_PATH` | `POST /api/assets/reconcile` | `assets_reconcile.py` 的 `RECONCILE_PATH`／`trigger_reconcile_route` | **201** | 那一轮结果对象**直接回传** |
 *
 * ⚠️ **不在本文件的三条**（写清边界，别顺手扩）：
 * - `PATCH /api/assets/tags/mutations/batch`（派/摘突变）——已由标签管理器接走
 *   （`web/src/tags/assetIndex.ts:247`），本文件不重复挂；
 * - `GET /api/assets/changes`——不做（增量流水只是为前端省流量）；
 * - `PATCH /api/assets/tags/batch` 的老邻居 `POST /api/assets/:id/{merge,remove,locate}`
 *   的**调用方**逐条登在 `assetSurfaceApi.ts` 头注（谁调、在哪一格）。
 *
 * ## 回体与错误体
 *
 * 非 2xx 一律是本边界的两键信封 `{code, message}`（第 9.1 节同族；`assets.py`
 * 模块 docstring 的"错误体：本边界约定"）。域内码：`INVALID_REQUEST`／
 * `ASSET_NOT_FOUND`／`CANVAS_TAG_NOT_FOUND`／`INTERNAL_ERROR`／`INVALID_JSON`／
 * `PAYLOAD_TOO_LARGE` 一族。
 */

// ── 端点常量（`/` 开头 ⇒ 契约对账要求落在真请求点上；只准住在客户端模块）──

/** `GET /api/assets`。 */
export const ASSET_SURFACE_ASSETS_API_PATH = "/api/assets";

/** `POST /api/files/text-asset`。 */
export const ASSET_SURFACE_TEXT_ASSET_API_PATH = "/api/files/text-asset";

/** `PATCH /api/assets/tags/batch`（**前端零消费者**）。 */
export const ASSET_SURFACE_TAGS_BATCH_API_PATH = "/api/assets/tags/batch";

/** `POST /api/assets/reconcile`——**前端没有这一条**（恢复流不在前端）。 */
export const ASSET_SURFACE_RECONCILE_API_PATH = "/api/assets/reconcile";

// ── 路径构造器（位置式给 `this.requestJson(构造器(...))`——抽取器的形状 E）─────

/** `GET /api/assets/{folder:path}`——目录段一个 `encodeURIComponent` 段。
 *
 * 逗号归一（`folder.replace(/,/g, "/")`）在**服务层**做——前端按原值发，
 * 不替它预先换（前端也只有 `encodeURIComponent` 这一层）。 */
export function assetSurfaceFolderPath(folder: string): string {
  return `${ASSET_SURFACE_ASSETS_API_PATH}/${encodeURIComponent(folder)}`;
}

/** `PATCH /api/assets/{asset_id}/metadata`。 */
export function assetSurfaceMetadataPath(assetId: string): string {
  return `${ASSET_SURFACE_ASSETS_API_PATH}/${encodeURIComponent(assetId)}/metadata`;
}

/** `PATCH /api/assets/{asset_id}/tags`（单条整份覆写）。 */
export function assetSurfaceTagsPath(assetId: string): string {
  return `${ASSET_SURFACE_ASSETS_API_PATH}/${encodeURIComponent(assetId)}/tags`;
}

/** `PATCH /api/assets/tags/mutations/batch`（一批资产各贴/摘同一条标签）。
 *  P-164 起是资产面板**唯一**的标签写路由。 */
export const ASSET_SURFACE_TAG_MUTATIONS_API_PATH = `${ASSET_SURFACE_ASSETS_API_PATH}/tags/mutations/batch`;

/** `POST /api/assets/{asset_id}/merge-candidate`。 */
export function assetSurfaceMergeCandidatePath(assetId: string): string {
  return `${ASSET_SURFACE_ASSETS_API_PATH}/${encodeURIComponent(assetId)}/merge-candidate`;
}

/** `POST /api/assets/{asset_id}/remove-missing`。 */
export function assetSurfaceRemoveMissingPath(assetId: string): string {
  return `${ASSET_SURFACE_ASSETS_API_PATH}/${encodeURIComponent(assetId)}/remove-missing`;
}

/** `POST /api/assets/{asset_id}/locate`。 */
export function assetSurfaceLocatePath(assetId: string): string {
  return `${ASSET_SURFACE_ASSETS_API_PATH}/${encodeURIComponent(assetId)}/locate`;
}

// ── 请求体键（完全对后端 DTO 白名单——多一个键回 400 `property X should not exist`）──

export const ASSET_METADATA_PATCH_KEY = "patch";
export const ASSET_TAGS_KEY = "tagIds";
export const ASSET_TAGS_BATCH_ASSIGNMENTS_KEY = "assignments";
export const ASSET_MERGE_CANDIDATE_ID_KEY = "candidateId";
export const ASSET_LOCATE_NEW_PATH_KEY = "newPath";
export const ASSET_TEXT_ASSET_CONTENT_KEY = "content";

/** `MutateAssetTagsBatchDto` 的条数上限（后端 `canvas/asset_tags.py` 的
 * `MAX_CANVAS_TAG_ASSIGNMENTS_PER_BATCH`（=500），同 一族）。 */
export const MAX_ASSET_TAG_ASSIGNMENTS_PER_BATCH = 500;

// ── 回体形状（对后端逐条核过；`total=False` 那一格照实：字段随 status 出现）──

/** 资产行（三十键里的本文件读得着的那些；其余照透传不读）。 */
export interface AssetSurfaceRecord {
  id: string;
  path: string;
  type?: string;
  name?: string;
  /** `x ?? ""` 三键（`src/canvas/asset_info.py` 的 `_TEXT_KEYS`）。 */
  prompt?: string;
  model?: string;
  description?: string;
  time?: string;
  fileSize?: number | null;
  tagIds?: string[];
  /** 本仓投影**恒 `"active"`**（存储差异，`src/canvas/asset_info.py` 的 `to_asset_info_from_row` 那一格）——不要拿它当"盘上还在不在"。 */
  status?: string;
  /** 行上两列都真值才出（`to_asset_info_from_row`，`src/canvas/asset_info.py` L143-146）。 */
  candidate?: { asset_id: string; path: string };
  /** 只有 `?include=metadata` 那一次才有（`without_raw_metadata` 剥的就是它）。 */
  metadata?: Record<string, unknown>;
}

/** `PATCH /api/assets/{id}/tags` 与 `PATCH /api/assets/tags/batch` 的入参条目。 */
export interface AssetTagAssignment {
  assetId: string;
  tagIds: readonly string[];
}

/** 一轮对账的结果（键名完全对照服务层 `TypedDict`，`vault_reconcile.py` 的 `ReconcileResult`）。 */
export interface AssetReconcileResult {
  status?: string;
  reason?: string;
  walked?: number;
  unchanged?: number;
  dirty?: number;
  orphan_initial?: number;
  missing_initial?: number;
  rebound?: number;
  enrolled?: number;
  evicted?: number;
  marked_missing?: number;
  candidates_set?: number;
  dirty_changed?: number;
  dirty_touched?: number;
  budget?: number;
  missingCount?: number;
  activeCount?: number;
  ratio?: number;
  duration_ms?: number;
}

/** 对账四种终局（`vault_reconcile.py` 的 `RECONCILE_COMPLETED`／`RECONCILE_SKIPPED_SCALE`／`RECONCILE_ABORTED`／`RECONCILE_SKIPPED_LOCKED`；后三种的说明是**本文件自建**）。 */
export const ASSET_RECONCILE_STATUS_LABELS: Readonly<Record<string, string>> = {
  completed: "对账完成",
  "skipped-scale": "工作区过大，本轮跳过",
  aborted: "缺失比例超阈值，本轮中止",
  "skipped-locked": "另一轮对账持有锁，本轮跳过",
};

// ── 缺件三件的文案（与语言表一致）───────────────────────────────────

/** `missing.merge`——「合并候选」。 */
export const MISSING_MERGE_LABEL = "合并候选";
/** `missing.locate`——「手动定位」。 */
export const MISSING_LOCATE_LABEL = "手动定位";
/** `missing.remove`——「移除记录」。 */
export const MISSING_REMOVE_LABEL = "移除记录";
/** `missing.mergeFailed`。 */
export const MISSING_MERGE_FAILED = "合并到候选失败";
/** `missing.locateFailed`。 */
export const MISSING_LOCATE_FAILED = "定位失败";
/** `missing.removeFailed`。 */
export const MISSING_REMOVE_FAILED = "移除记录未成功";

/** `missing.mergeWithPath`——`合并到: <path>`。 */
export function missingMergeWithPathLabel(path: string): string {
  return `合并到: ${path}`;
}

/** `missing.candidateFound`——`已找到候选: <path>`。 */
export function missingCandidateFoundLabel(path: string): string {
  return `已找到候选: ${path}`;
}

/** `fileExplorer.assetMissing`——「资源丢失」。 */
export const FILE_EXPLORER_ASSET_MISSING_LABEL = "资源丢失";

// ── 行上的"缺失"判据 ─────────────────────────────────────────────────

/**
 * 这一行是不是**缺失行**（判据起点＝`status === "missing"`）。
 *
 * ★ 第二个析取项是**本仓差异**，逐句写清（`#31`＋`#64`）：
 * 只读行上的 `status` 列会踩空：**本仓读口的投影恒 `"active"`**
 * （`to_asset_info_from_row` 硬写，`src/canvas/asset_info.py` L137-138；该文件自己把它记录成存储差异）。存储层其实**有**这一列
 * （`src/canvas/vault_store/repo.py` 的 `mark_missing`，对账 Phase 4 在写）——但投影不读它。
 * 于是：对账真的会把行打成 missing、候选也真的会挂上，而 `status` 那一格照旧冒
 * 「active」。若只看 status，缺件三件在本仓**永远到不了**（真缺失行也走不到）。
 * 判据改成并集：`status === "missing"` **或** 挂着 `candidate`——后者
 * 本来就只出现在缺失行上（`vault_reconcile.py` 的 `phase4_mark_missing_with_candidates`：只有 `remaining_missing`
 * 那一支才会 `set_candidate`），所以这不是放宽、是把被投影吃掉的那一格补回来。
 */
export function isMissingAssetRecord(record: AssetSurfaceRecord): boolean {
  return record.status === "missing" || record.candidate !== undefined;
}

// ── 上屏文案（与语言表一致的照实；没有的＝本文件自建，逐条记录在说明第④节）──────

/** 页签名与面板标题（P-303 v3 改名）。
 *
 * Why 不再叫「资产」：观察②——这一页签装的是**文件账本维修工具**
 * （在册状态／缺件定位／对账／元数据补丁），不是创作素材本身；页叫「资产」之后
 * 页签再叫「资产」＝同一枚字说两件东西，正是 P-303 判过的"名字指向不明"。
 * 「文件账本」取 P-303 条目里用户心智模型的原词（按视角：引用／项目归属／文件账本），
 * 不造新词。页签名与面板标题**必须同字**（页面叫 A、内容叫 B 是 P-305 判过的病）。 */
export const ASSET_SURFACE_ENTRY_LABEL = "文件账本";
export const ASSET_SURFACE_PANEL_TITLE = "文件账本";
export const ASSET_SURFACE_PANEL_SUBTITLE = "资产表 · 元数据 · 资源标签 · 对账";

export const ASSET_LIST_SECTION_TITLE = "资产表";
export const ASSET_LIST_PATH_PLACEHOLDER = "按路径查一条（留空＝全表）";
export const ASSET_LIST_FOLDER_PLACEHOLDER = "按目录列（如 media/sub）";
export const ASSET_LIST_LOAD_LABEL = "查询";
export const ASSET_LIST_LOAD_FOLDER_LABEL = "列出目录";
export const ASSET_LIST_EMPTY_TEXT = "没有资产行";
export const ASSET_LIST_COUNT_SUFFIX = "条";
export const ASSET_LIST_MISSING_BADGE = FILE_EXPLORER_ASSET_MISSING_LABEL;

export const ASSET_METADATA_SECTION_TITLE = "元数据";
export const ASSET_METADATA_EMPTY_TEXT = "先在上面选一行资产";
export const ASSET_METADATA_PATCH_PLACEHOLDER = 'JSON 补丁，如 {"description": "…"}（null＝删键）';
export const ASSET_METADATA_APPLY_LABEL = "应用补丁";
export const ASSET_METADATA_INVALID_JSON = "补丁不是合法 JSON";
export const ASSET_METADATA_NOT_OBJECT_PATCH = "补丁必须是 JSON 对象";
export const ASSET_METADATA_APPLIED_LABEL = "已应用";

export const ASSET_TAGS_SECTION_TITLE = "资源标签";
export const ASSET_TAGS_SINGLE_HINT = "点一条＝贴/摘（走批量突变；画布标签单选替换）";
export const ASSET_TAGS_CURRENT_LABEL = "当前标签";
export const ASSET_TAGS_NONE_LABEL = "（无）";
export const ASSET_TAGS_BATCH_LABEL = "批量贴标所选行";
export const ASSET_TAGS_BATCH_APPLY_LABEL = "贴上";
export const ASSET_TAGS_BATCH_NO_SELECTION = "先在上面的表里勾选资产";
export const ASSET_TAGS_BATCH_TOO_MANY = "一次最多 500 条";
export const ASSET_TAGS_BATCH_TAG_REQUIRED = "先选一条标签";
/** 批量贴标时标签已被删（竞态）：服务端原句带内部 tag id，用户读不懂，收成一句可操作的中文。 */
export const ASSET_TAGS_BATCH_TAG_MISSING = "贴标失败：所选标签已不存在，请刷新页面后重试";
/** 贴标时资产已不在库里（竞态：表里那一行还在、库里已被删）：服务端原句带内部 asset id，
 *  同样收成可读中文。**单行 toggle 与批量贴标共用**这一条（同一条突变路由的两种调用形状）。 */
export const ASSET_TAGS_MUTATION_ASSET_MISSING = "贴标失败：资产已不存在，请刷新页面后重试";
export const ASSET_TAGS_BATCH_SELECT_LABEL = "选择标签";
export const ASSET_TAGS_MUTATION_UNSUPPORTED = "当前客户端不支持标签突变，未发请求";
export const ASSET_TAGS_FILTER_LABEL = "标签";
export const ASSET_TAGS_FILTER_EMPTY = "没有匹配的资产";
export const ASSET_TAGS_UPDATED_LABEL = "已写入";

export const ASSET_MISSING_SECTION_TITLE = "缺件";
export const ASSET_MISSING_NEW_PATH_PLACEHOLDER = "新路径（绝对路径）";
export const ASSET_MISSING_NEW_PATH_REQUIRED = "先填新路径";

export const ASSET_RECONCILE_SECTION_TITLE = "对账";
export const ASSET_RECONCILE_HINT = "跑一轮对账（盘 ↔ 库）";
export const ASSET_RECONCILE_ACTION_LABEL = "跑一轮对账";
export const ASSET_RECONCILE_RUNNING_LABEL = "对账中…";

export const ASSET_TEXT_ASSET_SECTION_TITLE = "新建文本资产";
export const ASSET_TEXT_ASSET_HINT = "内容第一行派生文件名";
export const ASSET_TEXT_ASSET_PLACEHOLDER = "文本内容";
export const ASSET_TEXT_ASSET_CREATE_LABEL = "新建";
export const ASSET_TEXT_ASSET_EMPTY = "内容不能为空";
export const ASSET_TEXT_ASSET_CREATED_LABEL = "已创建";
