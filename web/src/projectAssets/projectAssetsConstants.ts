/** P 族「项目资产挂接」的**端点常量、路径构造与上屏文案** —— 每一项都带出处。
 *
 * 坐标惯例同 `references/referencesConstants.ts`（本仓库源码按「路径 ＋ 符号名」引用；
 * 行号只作附注）。
 *
 * ⚠️ 端点是 `/` 开头的导出常量：契约对账要求它们**落在真请求点上**才算数，
 * 所以它们只准住在客户端模块里、不许写进组件（规矩 #67②）。
 */

// ── 端点（照实取后端 `src/server/routers/project_assets.py`）──────────────
export const PROJECT_ASSET_MENTION_SEARCH_API_PATH = "/api/files/project-asset-mention-search"; // `project_asset_mention_search`（`src/server/routers/project_assets.py:265-269`）
export const ANCHOR_PROJECT_ASSET_API_PATH = "/api/files/anchor-project-asset"; // `anchor_project_asset_route`（`src/server/routers/project_assets.py:282-283`）（**201**）
export const PROJECT_ASSET_PROPAGATE_API_PATH = "/api/files/project-asset-propagate"; // `project_asset_propagate_route`（`src/server/routers/project_assets.py:318-319`）（**201**）
export const TRACK_FILE_API_PATH = "/api/files/track"; // `track_route`（`src/server/routers/project_assets.py:344-345`）（**201**）

// ── 业务上限（后端原值）───────────────────────────────────────────────
/** `limit` 的 DTO 夹取（`dto.py` 同族；后端 `_PROJECT_ASSET_SEARCH_ALLOWED_QUERY` 判 1..100）。 */
export const PROJECT_ASSETS_SEARCH_LIMIT_MAX = 100;
/** 提及面板的取数条数（`SEARCH_LIMIT`／两处同值）。 */
export const PROJECT_ASSETS_SEARCH_LIMIT_DEFAULT = 50;
/** `MAX_BATCH_PATHS`（`canvas/file_ops.py` 的同名常量，值来自）：批量口一次 100 条。 */
export const PROJECT_ASSETS_MAX_BATCH_PATHS = 100;
/** 传播事件的三类（`PROPAGATE_EVENT_TYPES`，`src/server/routers/project_assets.py` L117；来自）。 */
export const PROPAGATE_EVENT_TYPES = ["content-replaced", "deleted", "rekeyed"] as const;

// ── 上屏文案（中文语言包照实）──────────────────────────────────────
/** `mention.popover.tabProjectAssets`——提及面板里这一支的页签。 */
export const PROJECT_ASSETS_TAB_LABEL = "项目资产";
/** `mention.popover.projectAssetsEmpty`＝ `localAssets.empty`。 */
export const PROJECT_ASSETS_EMPTY = "当前项目还没有资产";
/** `mention.popover.truncated`。 */
export const PROJECT_ASSETS_TRUNCATED = "结果太多，这里只列出了一部分；请把搜索范围收窄些";
/** `mention.popover.loading`。 */
export const PROJECT_ASSETS_LOADING = "正在搜索…";
/** `mention.popover.empty`——关键词无命中。 */
export const PROJECT_ASSETS_NO_MATCH = "没有搜到相关的文件";

// ── 自建文案（本文件补的面；逐条记录）────────────────────────────────────
//
// Why 要自建：`mention-search` 与锚定这两族口在本仓没有宿主——提示词框的 @ 下拉、
// 本地资产列表行都不在本仓（TipTap 提示词层、本地资产列表）。
/** 面板标题（自建；本仓落成独立面板）。 */
export const PROJECT_ASSETS_PANEL_TITLE = PROJECT_ASSETS_TAB_LABEL;
/** 搜索框的可访问名（自建；该输入框的埋点＝`asset-mention-list.search`）。 */
export const PROJECT_ASSETS_SEARCH_LABEL = "在项目资产中搜索";
/** 搜索钮（自建）。 */
export const PROJECT_ASSETS_SEARCH_ACTION = "搜索";
/** 锚定段的标题（自建；动作用词＝`localAssets.addToAgent`「添加到 agent」）。 */
export const PROJECT_ASSETS_ANCHOR_TITLE = "挂接到 agent";
/** 锚定路径输入框的可访问名（自建；本仓以路径输入承接锚定）。 */
export const PROJECT_ASSETS_ANCHOR_PATH_LABEL = "文件绝对路径";
/** 锚定动作钮（自建）。 */
export const PROJECT_ASSETS_ANCHOR_ACTION = "锚定";
/** 锚定失败的兜底句（`localAssets.importFailed`「"{{name}}"导入失败」）。 */
export function projectAssetImportFailed(name: string): string {
  return `“${name}”导入失败`;
}

// ── 路径构造 ───────────────────────────────────────────────────────────
//
// 形制照 `references/referencesConstants.ts`：每个构造器返回**完整 URL**，
// 契约对账按形状 C（`doFetch(构造器(…), { method })`）收。

/** `limit` 那一小节的拼法——缺席即空（调用点的 `?` 是字面量，见 references 同款微差）。 */
function projectAssetLimitQuery(limit: number | undefined): string {
  return limit === undefined ? "" : `&limit=${limit}`;
}

/** `GET /api/files/project-asset-mention-search?q=&limit=`（`project_asset_mention_search`，`src/server/routers/project_assets.py` L265-269；**没有** workspace 查询参数）。 */
export function projectAssetMentionSearchPath(
  query: string,
  baseUrl: string,
  limit?: number,
): string {
  return `${baseUrl}${PROJECT_ASSET_MENTION_SEARCH_API_PATH}?q=${encodeURIComponent(query)}${projectAssetLimitQuery(limit)}`;
}

/** `POST /api/files/anchor-project-asset`（`anchor_project_asset_route`，`src/server/routers/project_assets.py` L282-283，**201**）。 */
export function anchorProjectAssetPath(baseUrl: string): string {
  return `${baseUrl}${ANCHOR_PROJECT_ASSET_API_PATH}`;
}

/** `POST /api/files/project-asset-propagate`（`project_asset_propagate_route`，`src/server/routers/project_assets.py` L318-319，**201**）。 */
export function projectAssetPropagatePath(baseUrl: string): string {
  return `${baseUrl}${PROJECT_ASSET_PROPAGATE_API_PATH}`;
}

/** `POST /api/files/track`（`track_route`，`src/server/routers/project_assets.py` L344-345，**201**）。 */
export function trackFilePath(baseUrl: string): string {
  return `${baseUrl}${TRACK_FILE_API_PATH}`;
}

// ── 类型（出网/入网形状，逐条对后端签名）────────────────────────────────

/** 提及搜索的一行（`mention_search.py` 的 `_search_entry` 的 `item`）。 */
export interface ProjectAssetMentionItem {
  name: string;
  /** **工作区相对 POSIX 路径**（锚点目录下那一份）。 */
  path: string;
  /** `classify_kind(filename)` 的业务类型。 */
  kind: string;
  score?: number;
  mtimeMs?: number;
}

/** `GET …/project-asset-mention-search` 的回体（`{items, truncated}`，`mention_search.py` 的 `_search_entry` 返回体）。 */
export interface ProjectAssetMentionResult {
  items: ProjectAssetMentionItem[];
  truncated: boolean;
}

/** `POST …/anchor-project-asset` 的一条入参（`ANCHOR_ITEM_ALLOWED_FIELDS`，`src/server/routers/project_assets.py` L104）。 */
export interface AnchorProjectAssetItem {
  path: string;
  assetId?: string;
  projectFolderName?: string;
}

/** 锚定回体的一条（`anchor_one_project_asset` 的 `{path, filename}`，`src/canvas/project_assets.py` L572-588）。 */
export interface AnchoredProjectAsset {
  path: string;
  filename: string;
}

/** `POST …/anchor-project-asset` 的回体（`anchor_project_assets`，`src/canvas/project_assets.py` L356-358；`errors` **只在有错时出现**）。 */
export interface AnchorProjectAssetResult {
  ok: boolean;
  anchored: AnchoredProjectAsset[];
  errors?: { path: string; error: string }[];
}

/** 传播事件（`PROPAGATE_EVENT_ALLOWED_FIELDS`，`src/server/routers/project_assets.py` L106-112）。 */
export interface ProjectAssetMutationEvent {
  type: (typeof PROPAGATE_EVENT_TYPES)[number];
  assetId: string;
  projectFolderName: string;
  sourcePath?: string;
  previousAssetId?: string;
}

/** 传播回体（五键计数器全出，`propagate_project_asset_events`，`src/canvas/project_assets.py` L650-657）。 */
export interface ProjectAssetPropagateResult {
  ok: boolean;
  relinked: number;
  rekeyed: number;
  removed: number;
  noop: number;
  failed: number;
}

/** `POST …/track` 的回体（`track_existing` 三支同形，`src/canvas/project_assets.py` L849-882）。 */
export interface TrackFileResult {
  ok: boolean;
  id: string;
  path: string;
  type: string;
  metadata: Record<string, unknown>;
}

/** 传播事件类型的中文名（`assetCenter` 那一族的措辞口径：内容替换／删除／换键）。 */
export const PROPAGATE_EVENT_LABELS: Readonly<Record<string, string>> = {
  "content-replaced": "内容替换",
  deleted: "删除",
  rekeyed: "换键",
};
