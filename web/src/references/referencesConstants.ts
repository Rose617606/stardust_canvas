/** O 族「引用与依赖」的**端点常量、路径构造与上屏文案** —— 每一项都带出处。
 *
 * 坐标（仓库约定）：只用「路径 ＋ 符号名」引用本仓库源码；行号只作附注。
 *
 * ⚠️ 端点是 `/` 开头的导出常量：契约对账
 * （`tests/contract/test_frontend_backend_routes.py`）要求它们**落在真请求点上**才算数，
 * 所以它们只准住在客户端模块里、不许写进组件（#67② 的约定）。
 *
 * ## 一段有意为之的微差（尾随 `?`）
 *
 * `canvasReferenceResolvePath(false)` / `dependencyUpstreamPath(…, depth 缺省)` 产出的是
 * **尾随 `?`**（`…/resolve?`、`…/upstream?`）。Why 不写成三元表达式凑出干净路径：
 * 契约对账的抽取器按**模板字面量**读路径，三元式它读不懂 ⇒ 那一段契约会**没有绳子**
 * （静默失去保护）。同款做法＝`files/filesApi.ts` 的 `filesListPath`（`listFiles` 无参时
 * 也发 `${PATH}?`，与 `files/FilePanel` 同族，已记录在契约账本
 * 注释第④-6 节）。`GET …?` 与服务端语义等价（空查询串）。
 */

// ── 端点（照后端）──────────────────────────────────────────────────
//
// 引用三支：`src/canvas/canvas_references.py` 的 `CANVAS_REFERENCE_API` 三个值
// （`@Controller()` 空前缀 ⇒ 线上路径就是这三个）。
export const CANVAS_REFERENCES_SEARCH_API_PATH = "/api/canvas-references/search"; //
export const CANVAS_REFERENCES_RESOLVE_API_PATH = "/api/canvas-references/resolve"; //
export const CANVAS_REFERENCES_CONTENT_API_PATH = "/api/canvas-references/content"; //
// 依赖五支的集合口：`src/server/routers/dependencies.py` 的 `ADD_DEPENDENCY_ROUTE`。
export const DEPENDENCIES_API_PATH = "/api/dependencies";

// ── 业务上限（后端口径）───────────────────────────────────────────────
/** `query.slice(0, 256)`——**码元**切，前端同一条上限（后端也截一次）。 */
export const SEARCH_QUERY_MAX_CHARS = 256;
/** `body.length > 100` → 400（常量在 `src/canvas/canvas_references.py` 的 `MAX_REFERENCES_PER_RESOLVE`）。 */
export const MAX_REFERENCES_PER_RESOLVE = 100;
/** `DEFAULT_LINEAGE_DEPTH = 5`。 */
export const DEFAULT_LINEAGE_DEPTH = 5;
/** `MAX_LINEAGE_DEPTH = 50`——DTO 的 `Max` 与服务层 `clampDepth` 共用。 */
export const MAX_LINEAGE_DEPTH = 50;

// ── 角色表（11 值，次序固定）────────────────────
export const ASSET_ROLES = [
  "source",
  "init_image",
  "style",
  "subject",
  "mask",
  "pose",
  "depth",
  "audio_track",
  "subtitle",
  "frame",
  "reference",
] as const;

export type AssetRole = (typeof ASSET_ROLES)[number];

/** `assetRole.*` 中文表（语言包，11 值全覆盖、次序照字母序）。 */
export const ASSET_ROLE_LABELS: Readonly<Record<string, string>> = {
  audio_track: "音频轨", //
  depth: "深度图", //
  frame: "视频帧", //
  init_image: "起始图", //
  mask: "遮罩", //
  pose: "姿势", //
  reference: "参考图", //
  source: "原始资产", //
  style: "风格图", //
  subject: "主体", //
  subtitle: "字幕", //
};

// ── 上屏文案（中文语言包原值）──────────────────────────────────────
/** `assetPreview.lineageTitle`——浮层标题。 */
export const REFERENCES_LINEAGE_TITLE = "依赖";
/** `assetPreview.viewLineage`——那颗开关按钮上的字。 */
export const REFERENCES_VIEW_LINEAGE = "查看依赖";
/** `canvas.reference.subject`——主体库来源的标签。 */
export const REFERENCES_SUBJECT_LABEL = "主体";
/** `canvas.reference.addReference`。 */
export const REFERENCES_ADD = "新增引用";
/** `canvas.reference.checking`。 */
export const REFERENCES_CHECKING = "检查中";
/** `canvas.reference.loadFailed`。 */
export const REFERENCES_LOAD_FAILED = "加载引用时出了问题，请稍后再试一次";

/** `mention.popover.empty`——搜索无结果。 */
export const REFERENCES_EMPTY = "没有搜到相关的文件";
/** `mention.popover.loading`。 */
export const REFERENCES_LOADING = "正在搜索…";
/** `mention.popover.truncated`。 */
export const REFERENCES_TRUNCATED = "结果太多，这里只列出了一部分；请把搜索范围收窄些";
/** `mention.popover.tabReferences`——引用段的页签。 */
export const REFERENCES_TAB_REFERENCES = "引用";
/** `mention.popover.title`——面板标题。 */
export const REFERENCES_PANEL_TITLE = "提及文件";
/** `assetPreview.lineageTitle`——依赖段的页签。 */
export const REFERENCES_TAB_LINEAGE = REFERENCES_LINEAGE_TITLE;

// ── 自建文案（本仓落成独立面板，这两个标签是本文件补的；逐条记录）────────
//
// Why 需要它们：本仓把引用选择器落成独立面板，
// 面板要有可访问名，于是补两个 label。文案取同一面的动词（"添加引用"那一族）。
/** 搜索框的可访问名（自建）。 */
export const REFERENCES_SEARCH_LABEL = "搜索引用";
/** 搜索钮（自建）。 */
export const REFERENCES_SEARCH_ACTION = "搜索";
/** 可用性检查钮（自建；动作本身＝可用性检查口）。 */
export const REFERENCES_CHECK_ACTION = "检查是否可用";
/** 资产 id 输入框的可访问名（自建；本仓面板为它单独设一格输入）。 */
export const REFERENCES_ASSET_ID_LABEL = "资产 ID";

/** `lineage.noSelection`。 */
export function lineageNoSelection(): string {
  return "先选一个资产，才能查看它的依赖关系";
}

/** `lineage.upstreamTitle` / `downstreamTitle` / `inputsTitle`。 */
export const LINEAGE_UPSTREAM_TITLE = "上游来源";
export const LINEAGE_DOWNSTREAM_TITLE = "下游衍生";
export const LINEAGE_INPUTS_TITLE = "直接输入";

/** `lineage.standaloneUpstream` / `standaloneDownstream`。 */
export const LINEAGE_STANDALONE_UPSTREAM = "没有上游来源";
export const LINEAGE_STANDALONE_DOWNSTREAM = "暂时没有任何下游使用它";
/** `lineage.noInputs`。 */
export const LINEAGE_NO_INPUTS = "没有非来源输入";
/** `lineage.brokenParent` / `brokenAttachment`。 */
export const LINEAGE_BROKEN_PARENT = "这条来源资产已经删掉了";
export const LINEAGE_BROKEN_ATTACHMENT = "这个资产的附件已经不存在了";

/** `lineage.depthLabel`——`第 {{depth}} 层（{{count}} 项）`。 */
export function lineageDepthLabel(depth: number, count: number): string {
  return `${depth} 层依赖 · ${count} 项`;
}

/** `lineage.depthTruncated`——`已超过最大深度 {{depth}} 层，更深的依赖未展开`。 */
export function lineageDepthTruncated(depth: number): string {
  return `深度上限是 ${depth} 层，更深的依赖没有展开`;
}

/** `lineage.loadError`——`加载失败：{{message}}`。 */
export function lineageLoadError(message: string): string {
  return `加载时出错：${message}`;
}

/** `lineage.attachmentEntityLabel`——`{{entityName}} / {{filename}}`。 */
export function lineageAttachmentEntityLabel(entityName: string, filename: string): string {
  return `${entityName} / ${filename}`;
}

/** `lineage.brokenParentWithPath`——`已删除的来源（path: {{path}}）`。 */
export function lineageBrokenParentWithPath(path: string): string {
  return `来源已删除（路径：${path}）`;
}

/** 角色名 → 中文；查不到回原值（**不塌成空串**——界面上不许出现空格子）。 */
export function assetRoleLabel(role: string): string {
  return ASSET_ROLE_LABELS[role.toLowerCase()] ?? role;
}

/**
 * 可用性四态的标签。★ `available` **回 `undefined`**——"可用"这一格不挂标签
 * （`canvas.reference.` 前缀下没有 available 键，只有问题态上屏），这不是漏抄。
 */
export function canvasReferenceStatusLabel(status: string): string | undefined {
  if (status === "deleted") return "已删除"; // canvas.reference.deleted，
  if (status === "missing") return "文件缺失"; // canvas.reference.missing，
  if (status === "unavailable") return "暂不可用"; // canvas.reference.checkFailed，
  return undefined;
}

// ── 路径构造 ───────────────────────────────────────────────────────────
//
// 每个构造器都返回**完整 URL**（基址 + 路径），形制照
// `projectAssets/projectAssetsConstants.ts` 那一族——契约对账的形状 C
//（`doFetch(构造器(…), { method })`）认的就是它。

/** `query.slice(0, 256)`——前端先截，免得把超长串发上去。 */
export function clampSearchQuery(query: string): string {
  return query.length > SEARCH_QUERY_MAX_CHARS ? query.slice(0, SEARCH_QUERY_MAX_CHARS) : query;
}

/** `GET /api/canvas-references/search?q=` （`src/server/routers/canvas_references.py` 的 `search_references`）。 */
export function canvasReferenceSearchPath(query: string, baseUrl: string): string {
  return `${baseUrl}${CANVAS_REFERENCES_SEARCH_API_PATH}?q=${encodeURIComponent(clampSearchQuery(query))}`;
}

/** `include_metadata === "true"` 是**严格等值**（`src/server/routers/canvas_references.py` 的 `resolve_references`）。 */
function referenceResolveQuery(includeMetadata: boolean | undefined): string {
  return includeMetadata === true ? "include_metadata=true" : "";
}

/** `POST /api/canvas-references/resolve`（`src/server/routers/canvas_references.py` 的 `resolve_references`）。 */
export function canvasReferenceResolvePath(
  baseUrl: string,
  includeMetadata?: boolean,
): string {
  return `${baseUrl}${CANVAS_REFERENCES_RESOLVE_API_PATH}?${referenceResolveQuery(includeMetadata)}`;
}

/** `Math.min(512, Math.max(32, Number(width) || 64))`的**前端只做编码**，夹取交后端。 */
function referenceThumbnailQuery(width: number | undefined): string {
  return width === undefined ? "" : `&w=${width}`;
}

/**
 * `GET /api/canvas-references/content?ref=&w=`（`src/server/routers/canvas_references.py` 的 `reference_content`）。
 *
 * **两用**：① 浏览器直接取（`<img src>` 的缩略图那一支）；② `loadReferenceText` 走它的
 * fetch 点。契约对账按形状 C 收（`doFetch(canvasReferenceContentUrl(…), { method: "GET" })`）。
 */
export function canvasReferenceContentUrl(
  reference: string,
  baseUrl: string,
  width?: number,
): string {
  return `${baseUrl}${CANVAS_REFERENCES_CONTENT_API_PATH}?ref=${encodeURIComponent(reference)}${referenceThumbnailQuery(width)}`;
}

/** `?depth=` 那一小节的拼法——缺席即空（**调用点的 `?` 是字面量**，见文件头那段微差）。 */
function lineageDepthQuery(depth: number | undefined): string {
  return depth === undefined ? "" : `depth=${depth}`;
}

/** `GET /api/dependencies/{assetId}/upstream`（`src/server/routers/dependencies.py` 的 `UPSTREAM_ROUTE`）。 */
export function dependencyUpstreamPath(
  assetId: string,
  baseUrl: string,
  depth?: number,
): string {
  return `${baseUrl}${DEPENDENCIES_API_PATH}/${encodeURIComponent(assetId)}/upstream?${lineageDepthQuery(depth)}`;
}

/** `GET /api/dependencies/{assetId}/downstream`（`src/server/routers/dependencies.py` 的 `DOWNSTREAM_ROUTE`）。 */
export function dependencyDownstreamPath(
  assetId: string,
  baseUrl: string,
  depth?: number,
): string {
  return `${baseUrl}${DEPENDENCIES_API_PATH}/${encodeURIComponent(assetId)}/downstream?${lineageDepthQuery(depth)}`;
}

/**
 * `GET /api/dependencies/{assetId}/inputs`（`src/server/routers/dependencies.py` 的 `INPUTS_ROUTE`）——**没有 depth**。
 *
 * Why 不接一个 `depth` 形参：后端那条**没有 query DTO**，多给的查询串会被放行但仍无意义，
 * 而给了形参就会有人用；不给＝形状上就堵住（同 #31「对象模型漏出来的东西不抄」）。
 */
export function dependencyInputsPath(assetId: string, baseUrl: string): string {
  return `${baseUrl}${DEPENDENCIES_API_PATH}/${encodeURIComponent(assetId)}/inputs`;
}

/** `POST /api/dependencies`（`src/server/routers/dependencies.py` 的 `add_dependency`，**201**）。 */
export function dependenciesCollectionPath(baseUrl: string): string {
  return `${baseUrl}${DEPENDENCIES_API_PATH}`;
}

/** `DELETE /api/dependencies/{dependencyId}`（`src/server/routers/dependencies.py` 的 `DELETE_DEPENDENCY_ROUTE`）——`{id}` 是**边 id**。 */
export function dependencyEdgePath(dependencyId: number | string, baseUrl: string): string {
  return `${baseUrl}${DEPENDENCIES_API_PATH}/${dependencyId}`;
}

// ── 类型（出网/入网形状，逐条对后端签名）────────────────────────────────

/** 五类引用（`src/canvas/canvas_references.py` 的 `REFERENCE_KINDS`）。 */
export type CanvasReferenceKind = "image" | "video" | "audio" | "text" | "other";
/** 两条来源（`mapCanvasDirectReference` 的 `source` 白名单，`src/canvas/group_execution.py` 的 `map_canvas_direct_reference`）。 */
export type CanvasReferenceSource = "project" | "subject";

/** 「直引用」身份 —— `checkAvailability` 的入参元素（后备 `resolve` 的 body 元素）。 */
export interface CanvasReference {
  source: CanvasReferenceSource;
  /** 附件 id（`source` + `scope` + `id` 三元组是身份，见 `canvasReferenceIdentity`）。 */
  id: string;
  /** 归属（主体实体 id / 项目文件夹名）。 */
  scope: string;
  name: string;
  kind: CanvasReferenceKind;
  subjectName?: string;
  entityType?: string;
  target?: "entity";
  attachmentKinds?: CanvasReferenceKind[];
}

/** 搜索回体的一条候选（`src/canvas/canvas_references.py` 的 `SubjectReferenceSource.search`）。 */
export interface CanvasReferenceCandidate {
  id: string;
  name: string;
  source: CanvasReferenceSource;
  entityType?: string;
  references: CanvasReference[];
}

/** 四态（`src/canvas/canvas_references.py` 的 `CanvasReferences.check_availability`）。 */
export type CanvasReferenceStatus = "available" | "deleted" | "missing" | "unavailable";

/** 可用性一条（`check_availability` 的元素）。 */
export interface CanvasReferenceResolution {
  reference: CanvasReference;
  status: CanvasReferenceStatus;
  name?: string;
  metadata?: { attachments?: { id: string; kind: string; metadata?: unknown }[] };
}

/** 依赖边（三条读回体里 `nodes` / `inputs` 的公共前五键）。 */
export interface DependencyNode {
  id: number;
  parent_id: string | null;
  parent_attachment_id: string | null;
  child_id: string | null;
  role: string;
  input_index?: number;
  operation?: string;
  metadata?: Record<string, unknown>;
  parent_attachment_filename?: string;
  parent_attachment_entity_id?: string;
  parent_attachment_entity_name?: string;
  parent_attachment_entity_type?: string;
}

/** 上游/输入节点（`to_upstream_node` / `to_input_node`）。 */
export interface DependencyUpstreamNode extends DependencyNode {
  depth: number;
  parent_path: string | null;
  parent_name: string | null;
  parent_status: string | null;
}

/** 输入节点**不带 `depth`、带 `created_at`**（`to_input_node`，见 `dependencies_repo.py`）。 */
export type DependencyInputNode = Omit<DependencyUpstreamNode, "depth"> & { created_at: number };

/** 下游节点（`to_downstream_node`）——末段三格换 `child_*`。 */
export interface DependencyDownstreamNode extends DependencyNode {
  depth: number;
  child_path: string | null;
  child_name: string | null;
  child_status: string | null;
}

/** `GET …/upstream|downstream` 的回体。 */
export interface DependencyLineage {
  asset_id: string;
  depth: number;
  nodes: (DependencyUpstreamNode | DependencyDownstreamNode)[];
}

/** `GET …/inputs` 的回体。 */
export interface DependencyInputs {
  asset_id: string;
  inputs: DependencyInputNode[];
}

/** `POST /api/dependencies` 的入参（线上键名是蛇形，见 `addDependency`）。 */
export interface AddDependencyInput {
  childId: string;
  parentId?: string;
  role: AssetRole | string;
  inputIndex?: number;
  operation?: string;
  metadata?: Record<string, unknown>;
}
