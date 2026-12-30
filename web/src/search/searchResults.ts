/** 搜索结果的塑形、筛选与分组（纯函数）。
 *
 * 结果来源分两类：
 * - **后端序**：画布/文件命中、素材实体、项目资产——后端已按相关度或时间排好，本层保持原序；
 * - **本地序**：项目与快捷操作按相关度＋分类权重排序；流程库/技能包/音色是"拉全量再本地
 *   过滤"，按源表序过滤后截断。
 *
 * 分组序由 `CATEGORY_ORDER` 决定，与结果到达序无关。本仓能出 12 类结果：
 * 项目、文件、画布、素材实体、项目资产、流程库、技能包、音色、静态 Skill、Plugin、
 * 操作、帮助；会话/创作页两条大活没有宿主，不在此列。
 */

import {
  ASSET_ENTITY_GROUP_LABEL,
  ASSET_ENTITY_RESULT_CATEGORY,
  ASSET_ENTITY_TYPE_LABEL,
  AUDIO_EXTENSIONS,
  CANVAS_GROUP_LABEL,
  CANVAS_RESULT_CATEGORY,
  CANVAS_TYPE_LABEL,
  CATEGORY_WEIGHTS,
  COMMAND_GROUP_LABEL,
  COMMAND_RESULT_CATEGORY,
  COMMAND_TYPE_LABEL,
  DEFAULT_RECOMMENDED_GROUP_LABEL,
  FILE_GROUP_LABEL,
  FILE_RESULT_CATEGORY,
  FILE_TYPE_LABEL,
  FILTER_GROUP_ACTIONS_LABEL,
  FILTER_GROUP_ASSETS_LABEL,
  FILTER_GROUP_CONTENT_LABEL,
  FILTER_LABEL_ALL,
  FILTER_LABEL_ALL_ACTIONS,
  FILTER_LABEL_ALL_ASSETS,
  FILTER_LABEL_ALL_CONTENT,
  FILTER_LABEL_ASSET_ENTITIES,
  FILTER_LABEL_AUDIO,
  FILTER_LABEL_FILES,
  FILTER_LABEL_STARDUST_PROJECTS,
  FILTER_LABEL_IMAGES,
  FILTER_LABEL_PROJECT_ASSETS,
  FILTER_LABEL_SKILL_PACKAGES,
  FILTER_LABEL_TEXT,
  FILTER_LABEL_VIDEOS,
  FILTER_LABEL_VOICES,
  FILTER_LABEL_WORKFLOWS,
  HELP_GROUP_LABEL,
  HELP_RESULT_CATEGORY,
  HELP_TYPE_LABEL,
  STARDUST_PROJECT_GROUP_LABEL,
  STARDUST_PROJECT_RESULT_CATEGORY,
  STARDUST_PROJECT_RESULT_LIMIT,
  STARDUST_PROJECT_TYPE_LABEL,
  IMAGE_EXTENSIONS,
  PLUGIN_GROUP_LABEL,
  PLUGIN_RESULT_CATEGORY,
  PLUGIN_TYPE_LABEL,
  PREFERRED_RESULT_BONUS,
  PROJECT_ASSET_GROUP_LABEL,
  PROJECT_ASSET_RESULT_CATEGORY,
  PROJECT_ASSET_TYPE_LABEL,
  RECOMMENDED_RESULT_LIMIT,
  RECOMMENDED_SCORE_BASE,
  SEARCH_SCORE_EXACT,
  SEARCH_SCORE_PREFIX,
  SEARCH_RESULT_LIMIT,
  SEARCH_SCORE_SUBSTRING,
  SEARCH_TIME_DAYS_SUFFIX,
  SEARCH_TIME_HOURS_SUFFIX,
  SEARCH_TIME_MINUTES_SUFFIX,
  SEARCH_TIME_NOW,
  SKILL_GROUP_LABEL,
  SKILL_PACKAGE_GROUP_LABEL,
  SKILL_PACKAGE_RESULT_CATEGORY,
  SKILL_PACKAGE_TYPE_LABEL,
  SKILL_RESULT_CATEGORY,
  SKILL_TYPE_LABEL,
  TEXT_EXTENSIONS,
  VIDEO_EXTENSIONS,
  VOICE_GROUP_LABEL,
  VOICE_RESULT_CATEGORY,
  VOICE_TYPE_LABEL,
  WORKFLOW_GROUP_LABEL,
  WORKFLOW_RESULT_CATEGORY,
  WORKFLOW_TYPE_LABEL,
} from "./searchConstants";
import { STATIC_RESULTS, type StaticResultAction } from "./searchStatic";
import type { CanvasNodeMatch } from "./canvasSearchClient";
import type { AssetEntitySummary } from "../assetCenter/assetCenterApi";
import type { ComfyUiWorkflowRow } from "../comfyui/comfyuiLibraryConstants";
import type { MentionSearchItem } from "../files/filesApi";
import type { ProjectRow } from "../projects/projectConstants";
import type { ProjectAssetMentionItem } from "../projectAssets/projectAssetsConstants";
import type { SkillRow } from "../skills/skillsConstants";
import type { VoiceInfo } from "../voice/voiceConstants";

// ── 结果形状 ──────────────────────────────────────────────────────────

/** 画布类结果：命中行是 `data`，媒体类型推断与导航都读它。 */
export interface CanvasSearchResult {
  id: string;
  category: typeof CANVAS_RESULT_CATEGORY;
  title: string;
  subtitle?: string;
  /** 结果时间；后端摘要没有这个键，通常缺席。 */
  time?: string | number;
  data: CanvasNodeMatch;
}

/** 文件类结果。 */
export interface FileSearchResult {
  id: string;
  category: typeof FILE_RESULT_CATEGORY;
  title: string;
  subtitle?: string;
  time?: string | number;
  data: MentionSearchItem;
}

/** 项目类结果。注意：这一类的形状里**没有** `subtitle`。 */
export interface HubProjectSearchResult {
  id: string;
  category: typeof STARDUST_PROJECT_RESULT_CATEGORY;
  title: string;
  time?: string | number;
  /** 相关度分（`scoreText` ＋ 分类权重）。 */
  score: number;
  action: { readonly type: "open-project"; readonly projectId: string };
  data: ProjectRow;
}

/** 素材实体类结果；动作复用 route，落点素材库页。 */
export interface AssetEntitySearchResult {
  id: string;
  category: typeof ASSET_ENTITY_RESULT_CATEGORY;
  title: string;
  subtitle?: string;
  time?: string | number;
  action: { readonly type: "route"; readonly target: "asset-center" };
  data: AssetEntitySummary;
}

/** 项目资产类结果；落点素材库页的「项目资产」页签。 */
export interface ProjectAssetSearchResult {
  id: string;
  category: typeof PROJECT_ASSET_RESULT_CATEGORY;
  title: string;
  subtitle?: string;
  time?: string | number;
  action: {
    readonly type: "route";
    readonly target: "asset-center-project-assets";
  };
  data: ProjectAssetMentionItem;
}

/** 流程库结果；落点流程库页。 */
export interface WorkflowSearchResult {
  id: string;
  category: typeof WORKFLOW_RESULT_CATEGORY;
  title: string;
  subtitle?: string;
  action: { readonly type: "route"; readonly target: "workflows" };
  data: ComfyUiWorkflowRow;
}

/** 技能包结果；落点技能包页。分类 id 是 `skillPackage`，与静态 `skill` 分开。 */
export interface SkillPackageSearchResult {
  id: string;
  category: typeof SKILL_PACKAGE_RESULT_CATEGORY;
  title: string;
  subtitle?: string;
  /** 技能目录 mtime（毫秒）。 */
  time?: string | number;
  action: { readonly type: "route"; readonly target: "skills" };
  data: SkillRow;
}

/** 音色结果；落点素材库页的「音色」页签。 */
export interface VoiceSearchResult {
  id: string;
  category: typeof VOICE_RESULT_CATEGORY;
  title: string;
  subtitle?: string;
  action: { readonly type: "route"; readonly target: "asset-center-voices" };
  data: VoiceInfo;
}

/** 快捷操作四类的结果。这一类**没有** `data` 键，消费方读 `action` 即可。 */
export interface StaticSearchResult {
  id: string;
  category:
    | typeof COMMAND_RESULT_CATEGORY
    | typeof SKILL_RESULT_CATEGORY
    | typeof PLUGIN_RESULT_CATEGORY
    | typeof HELP_RESULT_CATEGORY;
  title: string;
  subtitle: string;
  keywords: readonly string[];
  action: StaticResultAction;
  /** 相关度（`scoreText` ＋ 分类权重 ＋ preferred 加成）。 */
  score: number;
}

/** 本仓能出结果的分类。 */
export type SearchResultCategory =
  | typeof STARDUST_PROJECT_RESULT_CATEGORY
  | typeof FILE_RESULT_CATEGORY
  | typeof CANVAS_RESULT_CATEGORY
  | typeof ASSET_ENTITY_RESULT_CATEGORY
  | typeof PROJECT_ASSET_RESULT_CATEGORY
  | typeof WORKFLOW_RESULT_CATEGORY
  | typeof SKILL_PACKAGE_RESULT_CATEGORY
  | typeof VOICE_RESULT_CATEGORY
  | typeof SKILL_RESULT_CATEGORY
  | typeof PLUGIN_RESULT_CATEGORY
  | typeof COMMAND_RESULT_CATEGORY
  | typeof HELP_RESULT_CATEGORY;

export type SearchResult =
  | CanvasSearchResult
  | FileSearchResult
  | HubProjectSearchResult
  | AssetEntitySearchResult
  | ProjectAssetSearchResult
  | WorkflowSearchResult
  | SkillPackageSearchResult
  | VoiceSearchResult
  | StaticSearchResult;

/** 媒体档判定只看的两个分类。 */
type MediaInferableResult = CanvasSearchResult | FileSearchResult;

export type MediaFilter = "image" | "video" | "text" | "audio";

// ── 顶层筛选 ──────────────────────────────────────────────────────────

/** 顶层分组：全部 / 内容 / 资产 / 动作。组级 id 同时是"这一组全部"的筛选 id。 */
export type PrimaryGroupId = "all" | "content" | "assets" | "actions";

/** 子筛 id：组级"全部X"＋各分类自己那格（媒体四档也在其中）。 */
export type PrimaryFilterId =
  | PrimaryGroupId
  | "file"
  | "hubProject"
  | "assetEntity"
  | "projectAsset"
  | "workflow"
  | "skillPackage"
  | "voice"
  | "command"
  | "skill"
  | "plugin"
  | "help"
  | MediaFilter;

export interface PrimaryFilter {
  id: PrimaryFilterId;
  label: string;
}

/** 一个顶层分组：`all` 无子筛；其余组首项是"全部X"，后面是各分类。 */
export interface PrimaryFilterGroup {
  id: PrimaryGroupId;
  label: string;
  filters: readonly PrimaryFilter[];
}

function filterEntry(id: PrimaryFilterId, label: string): PrimaryFilter {
  return { id, label };
}

/** 内容组：画布与文件按媒体类型看。 */
const CONTENT_FILTERS: readonly PrimaryFilter[] = [
  filterEntry("content", FILTER_LABEL_ALL_CONTENT),
  filterEntry("image", FILTER_LABEL_IMAGES),
  filterEntry("video", FILTER_LABEL_VIDEOS),
  filterEntry("text", FILTER_LABEL_TEXT),
  filterEntry("audio", FILTER_LABEL_AUDIO),
];

/** 资产组：文件与各类资源账本（文件同时属于内容与资产，两个视角）。 */
const ASSET_FILTERS: readonly PrimaryFilter[] = [
  filterEntry("assets", FILTER_LABEL_ALL_ASSETS),
  filterEntry("file", FILTER_LABEL_FILES),
  filterEntry("assetEntity", FILTER_LABEL_ASSET_ENTITIES),
  filterEntry("projectAsset", FILTER_LABEL_PROJECT_ASSETS),
  filterEntry("hubProject", FILTER_LABEL_STARDUST_PROJECTS),
  filterEntry("workflow", FILTER_LABEL_WORKFLOWS),
  filterEntry("skillPackage", FILTER_LABEL_SKILL_PACKAGES),
  filterEntry("voice", FILTER_LABEL_VOICES),
];

/** 动作组：静态四类。 */
const ACTION_FILTERS: readonly PrimaryFilter[] = [
  filterEntry("actions", FILTER_LABEL_ALL_ACTIONS),
  filterEntry("command", COMMAND_GROUP_LABEL),
  filterEntry("skill", SKILL_GROUP_LABEL),
  filterEntry("plugin", PLUGIN_GROUP_LABEL),
  filterEntry("help", HELP_GROUP_LABEL),
];

/** 顶层四组（顺序＝页签从左到右）。 */
export const PRIMARY_FILTER_GROUPS: readonly PrimaryFilterGroup[] = [
  { id: "all", label: FILTER_LABEL_ALL, filters: [] },
  { id: "content", label: FILTER_GROUP_CONTENT_LABEL, filters: CONTENT_FILTERS },
  { id: "assets", label: FILTER_GROUP_ASSETS_LABEL, filters: ASSET_FILTERS },
  { id: "actions", label: FILTER_GROUP_ACTIONS_LABEL, filters: ACTION_FILTERS },
];

/** 摊平后的全部筛选 id（组级入口＋各子筛，按组序展开）。界面读分组表，这张表供判据/测试枚举。 */
export const PRIMARY_FILTERS: readonly PrimaryFilter[] = PRIMARY_FILTER_GROUPS.flatMap(
  (group) =>
    group.filters.length > 0
      ? group.filters
      : [filterEntry(group.id, group.label)],
);

/** 某个筛选 id 属于哪一组（顶层组页签的选中态按它算；`all` 归自己那组）。 */
export function primaryFilterGroupOf(filter: PrimaryFilterId): PrimaryFilterGroup {
  for (const group of PRIMARY_FILTER_GROUPS) {
    if (group.id === filter) return group;
    if (group.filters.some((item) => item.id === filter)) return group;
  }
  // 表是模块常量、filter 是收窄过的联合类型：找不到只可能是表被改坏，响亮报错。
  throw new Error(`搜索筛选 ${filter} 不属于任何分组——PRIMARY_FILTER_GROUPS 表坏了`);
}

// ── 分组 ──────────────────────────────────────────────────────────────

/** 一个结果分组。 */
export interface ResultGroup {
  id: string;
  label: string;
  items: SearchResult[];
}

/** 分组序（与结果到达序无关）。 */
const CATEGORY_ORDER: readonly SearchResultCategory[] = [
  STARDUST_PROJECT_RESULT_CATEGORY,
  ASSET_ENTITY_RESULT_CATEGORY,
  PROJECT_ASSET_RESULT_CATEGORY,
  FILE_RESULT_CATEGORY,
  CANVAS_RESULT_CATEGORY,
  WORKFLOW_RESULT_CATEGORY,
  SKILL_PACKAGE_RESULT_CATEGORY,
  VOICE_RESULT_CATEGORY,
  SKILL_RESULT_CATEGORY,
  PLUGIN_RESULT_CATEGORY,
  COMMAND_RESULT_CATEGORY,
  HELP_RESULT_CATEGORY,
];

/** 每个分类的两枚上屏文案：分组标题与结果行尾部的类型标签。 */
const CATEGORY_LABELS: Readonly<
  Record<SearchResultCategory, { readonly group: string; readonly type: string }>
> = {
  [STARDUST_PROJECT_RESULT_CATEGORY]: {
    group: STARDUST_PROJECT_GROUP_LABEL,
    type: STARDUST_PROJECT_TYPE_LABEL,
  },
  [ASSET_ENTITY_RESULT_CATEGORY]: {
    group: ASSET_ENTITY_GROUP_LABEL,
    type: ASSET_ENTITY_TYPE_LABEL,
  },
  [PROJECT_ASSET_RESULT_CATEGORY]: {
    group: PROJECT_ASSET_GROUP_LABEL,
    type: PROJECT_ASSET_TYPE_LABEL,
  },
  [FILE_RESULT_CATEGORY]: { group: FILE_GROUP_LABEL, type: FILE_TYPE_LABEL },
  [CANVAS_RESULT_CATEGORY]: { group: CANVAS_GROUP_LABEL, type: CANVAS_TYPE_LABEL },
  [WORKFLOW_RESULT_CATEGORY]: { group: WORKFLOW_GROUP_LABEL, type: WORKFLOW_TYPE_LABEL },
  [SKILL_PACKAGE_RESULT_CATEGORY]: {
    group: SKILL_PACKAGE_GROUP_LABEL,
    type: SKILL_PACKAGE_TYPE_LABEL,
  },
  [VOICE_RESULT_CATEGORY]: { group: VOICE_GROUP_LABEL, type: VOICE_TYPE_LABEL },
  [SKILL_RESULT_CATEGORY]: { group: SKILL_GROUP_LABEL, type: SKILL_TYPE_LABEL },
  [PLUGIN_RESULT_CATEGORY]: { group: PLUGIN_GROUP_LABEL, type: PLUGIN_TYPE_LABEL },
  [COMMAND_RESULT_CATEGORY]: { group: COMMAND_GROUP_LABEL, type: COMMAND_TYPE_LABEL },
  [HELP_RESULT_CATEGORY]: { group: HELP_GROUP_LABEL, type: HELP_TYPE_LABEL },
};

/** 内容组收的两类。 */
const CONTENT_CATEGORY_SET: ReadonlySet<SearchResultCategory> = new Set([
  CANVAS_RESULT_CATEGORY,
  FILE_RESULT_CATEGORY,
]);

/** 资产组收的分类。 */
const ASSET_CATEGORY_SET: ReadonlySet<SearchResultCategory> = new Set([
  FILE_RESULT_CATEGORY,
  ASSET_ENTITY_RESULT_CATEGORY,
  PROJECT_ASSET_RESULT_CATEGORY,
  STARDUST_PROJECT_RESULT_CATEGORY,
  WORKFLOW_RESULT_CATEGORY,
  SKILL_PACKAGE_RESULT_CATEGORY,
  VOICE_RESULT_CATEGORY,
]);

/** 动作组收的静态四类。 */
const ACTION_CATEGORY_SET: ReadonlySet<SearchResultCategory> = new Set([
  SKILL_RESULT_CATEGORY,
  PLUGIN_RESULT_CATEGORY,
  COMMAND_RESULT_CATEGORY,
  HELP_RESULT_CATEGORY,
]);

/** 与分类同名、一对一匹配的筛选 id（组级与媒体档都不在此列）。 */
const EXACT_CATEGORY_FILTER_SET: ReadonlySet<string> = new Set([
  "file",
  "hubProject",
  "assetEntity",
  "projectAsset",
  "workflow",
  "skillPackage",
  "voice",
  "command",
  "skill",
  "plugin",
  "help",
]);

// ── 通用取数 ──────────────────────────────────────────────────────────

/** 把未知值当作可按键取值的记录；null / 非对象返回 null。 */
function asRecord(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object"
    ? (value as Record<string, unknown>)
    : null;
}

/** 读字符串字段；非字符串一律空串。 */
function readStringField(value: unknown, key: string): string {
  const row = asRecord(value);
  const field = row ? row[key] : undefined;
  return typeof field === "string" ? field : "";
}

/** 结果时间字段的候选键，按优先级排列。 */
const RESULT_TIME_KEYS = [
  "mtimeMs",
  "mtime_ms",
  "mtime",
  "updatedAt",
  "updated_at",
] as const;

/** 时间值只收字符串或数字。 */
function isScalarTime(value: unknown): value is string | number {
  return typeof value === "string" || typeof value === "number";
}

/** 按优先级取第一个非 nullish 的 mtime/updatedAt 类键；最终只收标量。 */
export function readResultTime(value: unknown): string | number | undefined {
  const row = asRecord(value);
  if (row === null) return undefined;
  let candidate: unknown;
  for (const key of RESULT_TIME_KEYS) {
    const field = row[key];
    if (field !== undefined && field !== null) {
      candidate = field;
      break;
    }
  }
  return isScalarTime(candidate) ? candidate : undefined;
}

// ── 打分与排序 ────────────────────────────────────────────────────────

/** 检索比较用的折叠：两侧 trim ＋ 小写（只用于比较，不回写原值）。 */
function foldForMatch(value: string): string {
  return value.toLowerCase().trim();
}

/**
 * 单字段相关度：精确 100 / 前缀 82 / 子串 58；空字段或未命中记 0。
 * 0 是"这一格没分"，与"整条不中"的 `null` 分开——多字段取最大值时用得到。
 * 先排除"不含"，再在含的三种里分档；不中与空字段的结果同为 0。
 */
function matchScore(field: string | undefined, foldedQuery: string): number {
  const text = foldForMatch(field ?? "");
  if (text === "" || !text.includes(foldedQuery)) return 0;
  if (text === foldedQuery) return SEARCH_SCORE_EXACT;
  return text.startsWith(foldedQuery) ? SEARCH_SCORE_PREFIX : SEARCH_SCORE_SUBSTRING;
}

/**
 * 多字段相关度：各字段取最高档（不累加）。空查询或一条都不中 ⇒ `null`（不是 0）。
 * 精确已是最高档，命中即可提前收手。
 */
export function scoreText(
  fields: readonly (string | undefined)[],
  query: string,
): number | null {
  const foldedQuery = foldForMatch(query);
  if (!foldedQuery) return null;
  let bestScore = 0;
  // 按字段序推进；精确已是最高档，命中即停——`some` 的返回值只承担这个短路。
  fields.some((field) => {
    bestScore = Math.max(bestScore, matchScore(field, foldedQuery));
    return bestScore === SEARCH_SCORE_EXACT;
  });
  return bestScore > 0 ? bestScore : null;
}

/** 分类常量分；未登记的分类记 0（单工作区没有额外的加成项）。 */
function categoryWeight(category: SearchResultCategory): number {
  return CATEGORY_WEIGHTS[category] ?? 0;
}

/** 时间字段折成可比较的数字：缺时间当 0；解析不着时再试数值形态。 */
function timeRank(value: { time?: string | number }): number {
  if (!value.time) return 0;
  const parsed = new Date(value.time).getTime();
  return parsed || Number(value.time) || 0;
}

/** 先按分降、同分按时间降；缺时间的当 0（同分时排在有时间的后面）。 */
function compareByScoreThenTime<T extends { score?: number; time?: string | number }>(
  left: T,
  right: T,
): number {
  const scoreDifference = (right.score ?? 0) - (left.score ?? 0);
  if (scoreDifference !== 0) return scoreDifference;
  return timeRank(right) - timeRank(left);
}

export function sortResults<T extends { score?: number; time?: string | number }>(
  results: readonly T[],
): T[] {
  return [...results].sort(compareByScoreThenTime);
}

// ── 结果构造 ──────────────────────────────────────────────────────────

/** 结果 id 的统一形态：`<分类>:<该项身份>`。 */
function categorizedId(category: SearchResultCategory, key: string): string {
  return `${category}:${key}`;
}

/** route 型动作的构造器；target 的字面量类型随入参保留。 */
function routeAction<TTarget extends string>(
  target: TTarget,
): { readonly type: "route"; readonly target: TTarget } {
  return { type: "route", target };
}

/** 项目类结果的 id 前缀；与分类键 `hubProject` 不同，单独成常量。 */
const STARDUST_PROJECT_ID_PREFIX = "stardust-project";

/** 画布命中 → 结果行：标题 `name ?? id`（空串照收，不回落），副标题取提示词摘要。 */
export function buildCanvasResult(match: CanvasNodeMatch): CanvasSearchResult {
  const resultTitle = match.name ?? match.id;
  const promptSnippet = match.promptSnippet;
  return {
    id: categorizedId(CANVAS_RESULT_CATEGORY, match.id),
    category: CANVAS_RESULT_CATEGORY,
    title: resultTitle,
    subtitle: promptSnippet,
    time: readResultTime(match),
    data: match,
  };
}

/** 文件命中 → 结果行：标题取 name、副标题取 path（name 不做兜底）。 */
export function buildFileResult(item: MentionSearchItem): FileSearchResult {
  const { name: fileName, path: filePath } = item;
  return {
    id: categorizedId(FILE_RESULT_CATEGORY, filePath),
    category: FILE_RESULT_CATEGORY,
    title: fileName,
    subtitle: filePath,
    time: readResultTime(item),
    data: item,
  };
}

/** 素材实体 → 结果行：标题取实体名，副标题取描述。 */
export function buildAssetEntityResult(entity: AssetEntitySummary): AssetEntitySearchResult {
  const { id: entityId, name: entityName, description, updatedAt } = entity;
  return {
    id: categorizedId(ASSET_ENTITY_RESULT_CATEGORY, entityId),
    category: ASSET_ENTITY_RESULT_CATEGORY,
    title: entityName,
    subtitle: description,
    time: updatedAt,
    action: routeAction("asset-center"),
    data: entity,
  };
}

/** 项目资产 → 结果行：标题取文件名，副标题取相对路径。 */
export function buildProjectAssetResult(
  item: ProjectAssetMentionItem,
): ProjectAssetSearchResult {
  const { name: assetName, path: assetPath } = item;
  return {
    id: categorizedId(PROJECT_ASSET_RESULT_CATEGORY, assetPath),
    category: PROJECT_ASSET_RESULT_CATEGORY,
    title: assetName,
    subtitle: assetPath,
    time: readResultTime(item),
    action: routeAction("asset-center-project-assets"),
    data: item,
  };
}

/**
 * 「全量列表 → 本地过滤」的公共腿：命中即收，按**源序**截断到 `SEARCH_RESULT_LIMIT`。
 * 不重排——源表序就是列表页的展示序，本地过滤没有额外相关度信息。
 *
 * 截断后仍把余下行过一遍打分（只不再收），避免"前 N 条命中就提前收手"掩盖
 * 后续行的打分异常。
 */
function selectLocalRows<T>(
  rows: readonly T[],
  query: string,
  fieldsOf: (row: T) => readonly (string | undefined)[],
): T[] {
  const selected: T[] = [];
  for (const row of rows) {
    if (scoreText(fieldsOf(row), query) === null) continue;
    if (selected.length >= SEARCH_RESULT_LIMIT) continue;
    selected.push(row);
  }
  return selected;
}

/** 本地过滤后逐行塑形。 */
function mapLocalRows<TRow, TResult>(
  rows: readonly TRow[],
  query: string,
  fieldsOf: (row: TRow) => readonly (string | undefined)[],
  toResult: (row: TRow) => TResult,
): TResult[] {
  const results: TResult[] = [];
  for (const row of selectLocalRows(rows, query, fieldsOf)) {
    results.push(toResult(row));
  }
  return results;
}

/** 流程库：标题取 `title`（空则 `name`），副标题取 id；检索面＝标题/名称/id/来源/节点类型。 */
export function buildWorkflowResults(
  rows: readonly ComfyUiWorkflowRow[],
  query: string,
): WorkflowSearchResult[] {
  return mapLocalRows(
    rows,
    query,
    (row) => [row.title, row.name, row.id, row.source, row.node_types.join(" ")],
    (row) => ({
      id: categorizedId(WORKFLOW_RESULT_CATEGORY, row.id),
      category: WORKFLOW_RESULT_CATEGORY,
      title: row.title !== "" ? row.title : row.name,
      subtitle: row.id,
      action: routeAction("workflows"),
      data: row,
    }),
  );
}

/** 技能包：标题取 `displayNameZh`（空则 `name`），副标题取摘要链；检索面＝名称/显示名/摘要/触发词/标签/作者。 */
export function buildSkillPackageResults(
  rows: readonly SkillRow[],
  query: string,
): SkillPackageSearchResult[] {
  return mapLocalRows(
    rows,
    query,
    (row) => [
      row.name,
      row.displayNameZh,
      row.summary,
      row.summaryZh,
      row.description,
      row.triggerWords.join(" "),
      row.tags.join(" "),
      row.tagsCn.join(" "),
      row.creator,
    ],
    (row) => ({
      id: categorizedId(SKILL_PACKAGE_RESULT_CATEGORY, row.name),
      category: SKILL_PACKAGE_RESULT_CATEGORY,
      title: row.displayNameZh !== "" ? row.displayNameZh : row.name,
      subtitle: row.summaryZh || row.summary || row.description,
      time: row.updatedAt,
      action: routeAction("skills"),
      data: row,
    }),
  );
}

/** 音色：标题取 `name`、副标题取 `voice_id`；检索面＝名称/voice_id/语言/性别/年龄/口音/描述。 */
export function buildVoiceResults(
  rows: readonly VoiceInfo[],
  query: string,
): VoiceSearchResult[] {
  return mapLocalRows(
    rows,
    query,
    (row) => [row.name, row.voice_id, row.language, row.gender, row.age, row.accent, row.description],
    (row) => ({
      id: categorizedId(VOICE_RESULT_CATEGORY, row.voice_id),
      category: VOICE_RESULT_CATEGORY,
      title: row.name,
      subtitle: row.voice_id,
      action: routeAction("asset-center-voices"),
      data: row,
    }),
  );
}

/** 项目名的相关度；空查询每条记 1（不落空）。 */
function projectBaseScore(project: ProjectRow, trimmedQuery: string): number | null {
  return trimmedQuery === "" ? 1 : scoreText([project.name], trimmedQuery);
}

/** 单个项目 → 结果行；分数补上 hubProject 的分类权重。 */
function hubProjectRow(project: ProjectRow, baseScore: number): HubProjectSearchResult {
  const { dir: projectDir, name: projectName, updatedAt } = project;
  return {
    id: `${STARDUST_PROJECT_ID_PREFIX}:${projectDir}`,
    category: STARDUST_PROJECT_RESULT_CATEGORY,
    title: projectName,
    time: updatedAt,
    action: { type: "open-project", projectId: projectDir },
    data: project,
    score: baseScore + categoryWeight(STARDUST_PROJECT_RESULT_CATEGORY),
  };
}

/**
 * 项目类结果：只按项目名打分；空查询每条记 1（不落空）；上限在**源序**上截断。
 * 项目身份用目录（详情页跳转吃的就是它）。
 * 先收齐命中再统一切片——切片发生在过滤之后，源序与"只留前 N 条"的口径不变。
 */
export function buildHubProjectResults(
  projects: readonly ProjectRow[],
  query: string,
): HubProjectSearchResult[] {
  const trimmedQuery = query.trim();
  const matched: HubProjectSearchResult[] = projects.flatMap((project) => {
    const baseScore = projectBaseScore(project, trimmedQuery);
    return baseScore === null ? [] : [hubProjectRow(project, baseScore)];
  });
  return matched.slice(0, STARDUST_PROJECT_RESULT_LIMIT);
}

/** 快捷操作结果：检索面＝标题＋副标题＋关键词；命中后加分类权重与 preferred 加成。 */
export function buildStaticResults(query: string): StaticSearchResult[] {
  const results: StaticSearchResult[] = [];
  for (const entry of STATIC_RESULTS) {
    const baseScore = scoreText([entry.title, entry.subtitle, ...entry.keywords], query);
    if (baseScore === null) continue;
    const preferredBonus = entry.preferred ? PREFERRED_RESULT_BONUS : 0;
    results.push({
      id: entry.id,
      category: entry.category,
      title: entry.title,
      subtitle: entry.subtitle,
      keywords: entry.keywords,
      action: entry.action,
      score: baseScore + preferredBonus + categoryWeight(entry.category),
    });
  }
  return results;
}

/** 本地结果：项目＋快捷操作合并后按分重排。 */
export function buildLocalResults(
  query: string,
  projects: readonly ProjectRow[],
): (HubProjectSearchResult | StaticSearchResult)[] {
  const merged = [
    ...buildHubProjectResults(projects, query),
    ...buildStaticResults(query),
  ];
  return sortResults(merged);
}

/** 「推荐操作」：`preferred` 条目按清单序，分＝基数 − 序号。 */
export function buildRecommendedSearchResults(): StaticSearchResult[] {
  const recommended: StaticSearchResult[] = [];
  for (const entry of STATIC_RESULTS) {
    if (!entry.preferred) continue;
    recommended.push({
      id: entry.id,
      category: entry.category,
      title: entry.title,
      subtitle: entry.subtitle,
      keywords: entry.keywords,
      action: entry.action,
      score: RECOMMENDED_SCORE_BASE - recommended.length,
    });
  }
  return recommended;
}

/** 默认组里「推荐操作」那组的 id；标题另取文案常量。 */
const RECOMMENDED_GROUP_ID = "recommended";

/** 空查询那一屏的默认组：项目组（非空才摆）＋ 推荐操作组（恒在）。 */
export function buildDefaultGroups(projects: readonly ProjectRow[]): ResultGroup[] {
  const groups: ResultGroup[] = [];
  const hubProjects = buildHubProjectResults(projects, "");
  if (hubProjects.length > 0) {
    groups.push({
      id: STARDUST_PROJECT_RESULT_CATEGORY,
      label: STARDUST_PROJECT_GROUP_LABEL,
      items: hubProjects,
    });
  }
  groups.push({
    id: RECOMMENDED_GROUP_ID,
    label: DEFAULT_RECOMMENDED_GROUP_LABEL,
    items: buildRecommendedSearchResults().slice(0, RECOMMENDED_RESULT_LIMIT),
  });
  return groups;
}

// ── 媒体类型推断与筛选 ────────────────────────────────────────────────

/** 扩展名：先切查询串，再取最后一个点之后的部分并小写。 */
export function extensionFromPath(path: string): string {
  const [pathWithoutQuery = path] = path.split("?");
  const lastDotIndex = pathWithoutQuery.lastIndexOf(".");
  if (lastDotIndex < 0) return "";
  return pathWithoutQuery.slice(lastDotIndex + 1).toLowerCase();
}

/** `data` 上按序看的五个类型字段；拼成一个串再找提示词。 */
const MEDIA_TYPE_FIELDS = ["type", "nodeType", "kind", "fileType", "mime"] as const;

/** 类型串里的提示词 → 媒体档；顺序即优先级。 */
const MEDIA_TYPE_HINTS: readonly {
  readonly filter: MediaFilter;
  readonly probes: readonly string[];
}[] = [
  { filter: "image", probes: ["image", "img"] },
  { filter: "video", probes: ["video"] },
  { filter: "audio", probes: ["audio", "music"] },
  { filter: "text", probes: ["text", "markdown", "document"] },
];

/** 扩展名表 → 媒体档（插入顺序即判定顺序）。 */
const EXTENSION_FILTERS: readonly {
  readonly filter: MediaFilter;
  readonly extensions: ReadonlySet<string>;
}[] = [
  { filter: "image", extensions: IMAGE_EXTENSIONS },
  { filter: "video", extensions: VIDEO_EXTENSIONS },
  { filter: "audio", extensions: AUDIO_EXTENSIONS },
  { filter: "text", extensions: TEXT_EXTENSIONS },
];

/**
 * 推断结果的媒体档：先看 `data` 上五个类型字段拼成的串，认不出再看路径扩展名。
 * 路径回退用 `||`——空串继续往下一级退。
 */
export function inferResultMediaFilter(result: MediaInferableResult): MediaFilter | null {
  const { data, subtitle, title } = result;
  const typeText = MEDIA_TYPE_FIELDS.map((field) => readStringField(data, field))
    .join(" ")
    .toLowerCase();
  const hinted = MEDIA_TYPE_HINTS.find((hint) =>
    hint.probes.some((probe) => typeText.includes(probe)),
  );
  if (hinted !== undefined) return hinted.filter;

  const extension = extensionFromPath(
    readStringField(data, "path") || subtitle || title,
  );
  const byExtension = EXTENSION_FILTERS.find((entry) => entry.extensions.has(extension));
  return byExtension === undefined ? null : byExtension.filter;
}

/** 四个媒体档的集合；同时给 `isMediaFilter` 当判据。 */
const MEDIA_FILTER_SET: ReadonlySet<string> = new Set(["image", "video", "text", "audio"]);

export function isMediaFilter(filter: string): filter is MediaFilter {
  return MEDIA_FILTER_SET.has(filter);
}

/**
 * 结果是否属于某个筛选：
 * - `all` 恒真；
 * - 组级"全部X"按分类集合判断（内容＝画布/文件；资产＝文件与资源账本；动作＝静态四类）；
 * - 分类同名筛按分类相等；
 * - 媒体四档只认画布/文件，再看推断出的媒体类型。
 */
/** 媒体四档的判定：只有画布/文件两类参与推断。 */
function matchesMediaFilter(result: SearchResult, filter: MediaFilter): boolean {
  if (result.category !== CANVAS_RESULT_CATEGORY && result.category !== FILE_RESULT_CATEGORY) {
    return false;
  }
  return inferResultMediaFilter(result) === filter;
}

/** 分类同名筛：结果分类与筛选 id 相同即命中。 */
function matchesCategory(result: SearchResult, filter: PrimaryFilterId): boolean {
  return filter === result.category;
}

export function resultMatchesPrimaryFilter(
  result: SearchResult,
  filter: PrimaryFilterId,
): boolean {
  if (filter === "all") return true;
  if (filter === "content") return CONTENT_CATEGORY_SET.has(result.category);
  if (filter === "assets") return ASSET_CATEGORY_SET.has(result.category);
  if (filter === "actions") return ACTION_CATEGORY_SET.has(result.category);
  if (isMediaFilter(filter)) return matchesMediaFilter(result, filter);
  return EXACT_CATEGORY_FILTER_SET.has(filter) && matchesCategory(result, filter);
}

// ── 分组与标签 ────────────────────────────────────────────────────────

/** 按分类收堆；输出顺序以 `CATEGORY_ORDER` 为准，组内保持到达序。 */
export function groupResults(results: readonly SearchResult[]): ResultGroup[] {
  const buckets = new Map<SearchResultCategory, SearchResult[]>();
  for (const resultRow of results) {
    const bucket = buckets.get(resultRow.category);
    if (bucket === undefined) {
      buckets.set(resultRow.category, [resultRow]);
    } else {
      bucket.push(resultRow);
    }
  }

  return CATEGORY_ORDER.flatMap((category) => {
    const items = buckets.get(category);
    if (items === undefined) return [];
    return [
      {
        id: category,
        label: CATEGORY_LABELS[category].group,
        items,
      },
    ];
  });
}

/** 侧栏元信息的类型标签段。 */
export function resultTypeLabel(result: SearchResult): string {
  return CATEGORY_LABELS[result.category].type;
}

// ── 相对时间 ──────────────────────────────────────────────────────────

const MINUTE_MS = 60_000;
const MINUTES_PER_HOUR = 60;
const HOURS_PER_DAY = 24;

/** 时间入参折成毫秒：字符串走 Date 解析，数字不变。 */
function toEpochMilliseconds(value: string | number): number {
  return typeof value === "string" ? new Date(value).getTime() : value;
}

/** 相对时间：<1 分「刚刚」、<60 分「N分」、<24 时「N时」、否则「N天」；解析不着回空串。 */
export function formatRelativeTime(time: string | number, now: number = Date.now()): string {
  const timestamp = toEpochMilliseconds(time);
  if (Number.isNaN(timestamp)) return "";
  const elapsedMinutes = Math.floor((now - timestamp) / MINUTE_MS);
  if (elapsedMinutes < 1) return SEARCH_TIME_NOW;
  if (elapsedMinutes < MINUTES_PER_HOUR) {
    return `${elapsedMinutes}${SEARCH_TIME_MINUTES_SUFFIX}`;
  }
  const elapsedHours = Math.floor(elapsedMinutes / MINUTES_PER_HOUR);
  if (elapsedHours < HOURS_PER_DAY) {
    return `${elapsedHours}${SEARCH_TIME_HOURS_SUFFIX}`;
  }
  return `${Math.floor(elapsedHours / HOURS_PER_DAY)}${SEARCH_TIME_DAYS_SUFFIX}`;
}
