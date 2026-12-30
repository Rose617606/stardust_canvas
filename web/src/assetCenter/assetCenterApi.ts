/** F 族资产中心（库管理面）的传输面 —— 资产中心客户端。
 *
 * | 这一条 | 方法 + 路径 | 本仓方法 | 出网 / 回执 |
 * |---|---|---|---|
 * | 列实体 | `GET /api/asset-center/entities` | `listEntities` | 四条件查询串 → 信封 `{entities: [...]}` |
 * | 详情 | `GET /api/asset-center/entities/:eid` | 详情（`?fields=canvas` 那一支） | → 信封 `{entity}` |
 * | 建实体 | `POST /api/asset-center/entities` | `createEntity` | JSON 体 → 201 `{entity}` |
 * | 改实体 | `PATCH /api/asset-center/entities/:eid` | `updateEntity` | JSON 体 → `{entity}` |
 * | 删实体 | `DELETE /api/asset-center/entities/:eid` | `deleteEntityGlobal` | 无体 → `{trashedBlobs, trashFailed, cleanedWorkspaces}` |
 * | 检索 | `GET /api/asset-center/search` | 后端的注册口 | `q` 必填 → `{entities}` |
 * | 库状态 | `GET /api/asset-center/library-status` | `getAssetCenterLibraryStatus` | `{initialized}`（**卡形状**） |
 * | 工作区引用 | `GET /api/asset-center/workspace-refs` | URL 构造器 | `workspace` 必填绝对路径 → `{refs}` |
 * | 从路径建实体 | `POST /api/asset-center/entities-from-paths` | `createEntityFromPaths` | JSON 体 → 201 `{entity}` |
 * | 导入主体包 | `POST /api/asset-center/import` | `importEntity` | multipart ＋ 查询串 `mode` → 201 `{entity, warnings}`；409 → `ImportEntityConflictError` |
 * | 导出（单条 / 批量） | `GET …/entities/:eid/export` ／ `GET …/entities-export?ids=` | `exportEntityUrl` / `exportEntitiesBatchUrl` | **浏览器导航型**，不走 fetch（逗号串就是为"一次 `<a href>`"） |
 *
 * ## 三条全局口径（与 `uploadApi` 同族）
 *
 * - 网络层失败（fetch 直接抛）包成 `status: 0`，**不静默**；
 * - 非 2xx 读 asset-center 自带的**三键信封** `{code, message, httpStatus}`（不是别处的两键）
 *   ——`parseAssetCenterErrorBody`；
 * - **形状不对 = 契约破裂**：当场抛，不拿半个回执当成功（`readEnvelope`）。
 *
 * ## 契约对账的绳子怎么接的（`tests/contract/test_frontend_backend_routes.py`）
 *
 * 请求点一律写成**描述表** `{ method, path, … }`（既有做法＝`tags/canvasTagsClient.ts`、
 * `upload/uploadApi.ts`）：抽取器认这个形状，且 `path` 必须是**能静态解析的常量表达式**。
 * 带路径参数的那三条（详情/改/删）走**具名 URL 构造器**（`assetCenterEntityPath`，
 * 既有做法＝`tags` 的 `tagApiPath`）——把 `${}` 直接写进描述表会让抽取器只咬到半个模板，
 * 伪造出一条与列表同形的假声明。
 */
import {
  ASSET_CENTER_ATTACHMENTS_API_PATH,
  ASSET_CENTER_BLOBS_API_PATH,
  ASSET_CENTER_BLOBS_PLAYBACK_API_PATH,
  ASSET_CENTER_BLOBS_PREVIEW_API_PATH,
  ASSET_CENTER_ENTITIES_API_PATH,
  ASSET_CENTER_ENTITIES_FROM_PATHS_API_PATH,
  ASSET_CENTER_ENTITIES_EXPORT_API_PATH,
  ASSET_CENTER_IMPORT_API_PATH,
  ASSET_CENTER_LIBRARY_STATUS_API_PATH,
  ASSET_CENTER_LOOKUP_ATTACHMENT_API_PATH,
  ASSET_CENTER_SEARCH_API_PATH,
  ASSET_CENTER_SUGGESTIONS_API_PATH,
  ASSET_CENTER_WORKSPACE_REFS_API_PATH,
  type AttachmentKind,
  type EntitySortMode,
  type EntityType,
} from "./assetCenterConstants";

/** 导入的三种模式白名单 —— 后端 `zip_io.IMPORT_MODES`（`parseImportMode` 对白名单外的值抛 400，**不静默回落**）。 */
export const IMPORT_MODES = ["create-new", "overwrite", "copy"] as const;

export type ImportMode = (typeof IMPORT_MODES)[number];

/** 导入的缺省模式 —— 后端 `controller_import_entity` 把缺席翻成服务层默认 `create-new`。 */
export const IMPORT_MODE_DEFAULT: ImportMode = "create-new";

/** 实体摘要行 —— 列表/检索回的就是这一形状（后端 `repo.row_to_entity_summary` 的七格）。 */
export interface AssetEntitySummary {
  id: string;
  name: string;
  type: EntityType;
  description: string;
  /** 毫秒时间戳（后端 `updated_at`）。 */
  updatedAt: number;
  useCount: number;
  /** 有封面才有：`/api/asset-center/entities/:id/cover?v=…`（**后端给的串**，前端只拼基址）。 */
  coverUrl?: string;
  /** 封面缺省时的兜底缩略（附件 blob 口，后端给串）。 */
  thumbnailUrl?: string;
  primaryAttachmentKind?: string;
}

/** 实体全量 —— 详情/建/改回的就是这一形状（后端 `repo.row_to_entity` 的十二格）。 */
export interface AssetEntity {
  id: string;
  type: EntityType;
  name: string;
  description: string;
  schema: Record<string, unknown>;
  metadata: Record<string, unknown>;
  useCount: number;
  createdAt: number;
  updatedAt: number;
  deletedAt: number | null;
  recycledAt: number | null;
  coverUrl?: string;
}

/** 删除的回执（后端 `service.delete_entity_global` 的三格）。 */
export interface DeleteEntityResult {
  trashedBlobs: number;
  trashFailed: number;
  cleanedWorkspaces: number;
}

/** 附件的入参一行（后端 `AttachmentInputDto`：四格必填 ＋ `meta` 可选）。 */
export interface AttachmentInput {
  blobPath: string;
  kind: AttachmentKind;
  originalFilename: string;
  byteSize: number;
  meta?: Record<string, unknown>;
}

/** 建实体的入参（后端 `CreateEntityDto`：type/name 必填，其余可选；附件 ≤100 条）。 */
export interface CreateEntityInput {
  type: EntityType;
  name: string;
  description?: string;
  schema?: Record<string, unknown>;
  metadata?: Record<string, unknown>;
  /**
   * 附件表 —— **整表替换**语义（后端 `update_entity` 的 `_replace_attachments`：
   * 先删光再按数组次序重插，所以每处小改都要发整张表；A5 的素材面就靠这一格写）。
   */
  attachments?: AttachmentInput[];
}

/** 改实体的入参（后端 `UpdateEntityDto`：**每个属性都可选**，空体合法）。 */
export type UpdateEntityInput = Partial<CreateEntityInput>;

/** 从路径建的入参一行（后端 `CreateEntityFromPathsDto.files[]`）。 */
export interface EntityFromPathsFile {
  absolutePath: string;
  user_desc?: string;
}

/** 从路径建的入参（后端 `CreateEntityFromPathsDto`）。 */
export interface CreateEntityFromPathsInput {
  type: EntityType;
  name: string;
  description?: string;
  metadata?: Record<string, unknown>;
  files: EntityFromPathsFile[];
  workspaceRootForVault?: string;
}

/** 导入回执里的一条警告（后端 `warnings[]` 的形状；`params` 供文案插值）。 */
export interface ImportWarning {
  code: string;
  params?: Record<string, unknown>;
}

/** 导入的回执（后端 `controller_import_entity` 的 `{entity, warnings}`；**无信封**）。 */
export interface ImportEntityResult {
  entity: AssetEntity;
  warnings: ImportWarning[];
}

/** 导入冲突体（409）——`extractConflictPayload`认的两层形状。 */
export interface ImportConflictPayload {
  existingEntity: { id: string; name: string; type: EntityType };
  importedManifest: Record<string, unknown>;
}

/** 列实体的四个可选条件（后端 `controller_list_entities`）。 */
export interface ListEntitiesOptions {
  type?: EntityType;
  q?: string;
  limit?: number;
  sort?: EntitySortMode;
}

/** 检索的入参（后端 `controller_search`：`q` 必填，type/limit 可选）。 */
export interface SearchEntitiesOptions {
  q: string;
  type?: EntityType;
  limit?: number;
}

/** 工作区引用一行（后端 `WorkspaceEntityRefRepo.list_by_workspace` 的行）。 */
export interface WorkspaceEntityRef {
  entityId: string;
  workspacePath: string;
  relPath: string;
}

// ── 第二半的形状（素材与挂接半）──────────────────────────────────────

/** 附件一行（后端 `AttachmentRepo.get`／`list_by_entity` 的行形状）。 */
export interface EntityAttachment {
  id: string;
  entityId: string;
  kind: AttachmentKind;
  blobPath: string;
  originalFilename: string;
  byteSize: number;
  /** 有序（`PATCH entities` 每次整表替换时的下标）。 */
  ord: number;
  meta?: Record<string, unknown>;
}

/** `POST blobs` 的回执 —— **无信封**（后端 `upload_service.upload_blob` 的四格）。 */
export interface UploadedBlob {
  blobPath: string;
  byteSize: number;
  kind: AttachmentKind;
  originalFilename: string;
}

/** 挂接一个工作区文件的入参（后端 `AppendAttachmentFromWorkspaceDto`：三格全可选）。 */
export interface AppendAttachmentInput {
  workspaceRelPath?: string;
  absolutePath?: string;
  user_desc?: string;
}

/** `lookup-attachment` 的回执 —— 恒 200（后端 `controller_lookup_attachment`）。 */
export interface AttachmentLookup {
  found: boolean;
  entityId?: string;
  attachmentId?: string;
  user_desc?: string;
  prompt?: string;
}

/** `POST entities/:eid/materialize` 的回执（后端 `service.materialize` 的两格）。 */
export interface MaterializeResult {
  /** 物化落点（工作区内绝对路径）。 */
  workspacePath: string;
  /** 交给 agent 的载荷（字段名与后端同形）。 */
  agentPayload: unknown;
}

/** `POST entities/:eid/drop-to-canvas` 的回执（后端 `canvas_drop.drop_entity_to_canvas` 的三格）。 */
export interface DropToCanvasResult {
  ok: boolean;
  groupId: string;
  nodeIds: string[];
}

/** drop 的可选落点与附件子集（后端 `DropToCanvasDto`）。 */
export interface DropToCanvasInput {
  position?: { x: number; y: number };
  attachmentIds?: string[];
}

/** 建议的两种来源 —— 后端 `dto.SUGGESTION_SOURCES`（两个值都是 agent 侧）。 */
export type SuggestionSource = "chat" | "batch_ai_onboarding";

/** 建议一行（后端 `EntitySuggestionRepo` 的行；`suggested` 是 agent 给的实体草稿）。 */
export interface Suggestion {
  id: string;
  suggested: Record<string, unknown>;
  source: SuggestionSource;
  status?: string;
  createdAt?: number;
}

/** 建建议的入参（后端 `CreateSuggestionDto`）。 */
export interface CreateSuggestionInput {
  suggested: Record<string, unknown>;
  source: SuggestionSource;
  sourceChatId?: string;
  sourceAgentCallId?: string;
}

/** 采纳的回执（后端 `controller_approve_suggestion`：服务结果**直接出网**）。 */
export interface ApproveSuggestionResult {
  entity: AssetEntity;
  suggestion: Suggestion;
}

/** asset-center 请求失败。带 HTTP 状态码与后端业务码（三键信封的 `code`）。 */
export class AssetCenterApiError extends Error {
  readonly status: number;
  readonly code: string | undefined;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = "AssetCenterApiError";
    this.status = status;
    this.code = code;
  }
}

/** 导入撞名（409）——调用方要能**只**接住它、走"覆盖 / 存副本"那一屏。 */
export class ImportEntityConflictError extends AssetCenterApiError {
  readonly conflict: ImportConflictPayload;

  constructor(status: number, message: string, conflict: ImportConflictPayload) {
    super(status, "import_conflict", message);
    this.name = "ImportEntityConflictError";
    this.conflict = conflict;
  }
}

export interface AssetCenterClient {
  listEntities(opts?: ListEntitiesOptions): Promise<AssetEntitySummary[]>;
  getEntity(entityId: string, opts?: { canvas?: boolean }): Promise<AssetEntity>;
  createEntity(input: CreateEntityInput): Promise<AssetEntity>;
  updateEntity(entityId: string, input: UpdateEntityInput): Promise<AssetEntity>;
  deleteEntity(entityId: string): Promise<DeleteEntityResult>;
  search(opts: SearchEntitiesOptions): Promise<AssetEntitySummary[]>;
  libraryStatus(): Promise<{ initialized: boolean }>;
  listWorkspaceRefs(workspacePath: string): Promise<WorkspaceEntityRef[]>;
  createEntityFromPaths(input: CreateEntityFromPathsInput): Promise<AssetEntity>;
  importEntity(file: File, mode?: ImportMode): Promise<ImportEntityResult>;
  /**
   * 单条导出的**完整 URL**（含基址）——浏览器 `<a href>` 直接导航，**不走 fetch**。
   *
   * Why 归客户端：端点串只许住在客户端模块（规矩 #67②），面板只负责"合成一次点击"。
   */
  exportEntityUrl(entityId: string): string;
  /** 批量导出的完整 URL；**空选择回 `null`**（空表闸）。 */
  exportEntitiesBatchUrl(entityIds: readonly string[]): string | null;
  /**
   * 把后端**给的**相对路径（`coverUrl` / `thumbnailUrl` 那种）接上基址，供 `<img src>` 直接用。
   *
   * Why 归客户端：`<img>` 不走 fetch，但"基址在哪"这件事与上面两个导出 URL 是同一条口径
   * （面板不该知道网关基址）。
   */
  resolveUrl(path: string): string;

  // ── 第二半：素材面（blobs / attachments）──────────────────────────
  /** 传一个文件进 blob 池（`POST /api/asset-center/blobs`，multipart；回执**无信封**）。 */
  uploadBlob(file: File, kind?: AttachmentKind): Promise<UploadedBlob>;
  /** 把工作区里已有的文件挂成附件（`POST entities/:eid/attachments-from-workspace`）。 */
  appendAttachmentFromWorkspace(
    entityId: string,
    input: AppendAttachmentInput,
  ): Promise<EntityAttachment>;
  /** 附件详情（`GET attachments/:aid`）。 */
  getAttachment(attachmentId: string): Promise<EntityAttachment>;
  /** 附件字节的**完整 URL**（浏览器 `<img>`/`<video>` 直接吃）。 */
  attachmentBlobUrl(attachmentId: string, width?: number): string;
  /** 附件转码播放的完整 URL。 */
  attachmentPlaybackUrl(attachmentId: string, maxHeight?: number): string;
  /** 未挂接 blob 的预览完整 URL。 */
  blobPreviewUrl(blobPath: string, width?: number): string;
  /** 未挂接 blob 的转码播放完整 URL。 */
  blobPlaybackUrl(blobPath: string, maxHeight?: number): string;
  /** 按工作区相对路径反查附件（`GET lookup-attachment`，恒 200）。 */
  lookupAttachment(workspaceRelativePath: string): Promise<AttachmentLookup>;
  /** 给附件写提示词（`PATCH attachments/:aid/prompt`；服务端只在**空**时才写）。 */
  patchAttachmentPrompt(attachmentId: string, prompt: string): Promise<EntityAttachment>;

  // ── 第二半：挂接面（materialize / drop-to-canvas）─────────────────
  /** 把一个实体物化进某个创作页（`POST entities/:eid/materialize`，201）。 */
  materializeEntity(entityId: string, workspacePath: string): Promise<MaterializeResult>;
  /** 从创作页撤下（`DELETE entities/:eid/materialize?workspace=`）——恒 `{ok:true}`。 */
  unmaterializeEntity(entityId: string, workspacePath: string): Promise<void>;
  /** 把实体**落到画布**（`POST entities/:eid/drop-to-canvas`，201）。 */
  dropEntityToCanvas(
    entityId: string,
    input?: DropToCanvasInput,
  ): Promise<DropToCanvasResult>;

  // ── 第二半：建议面（suggestions）───────────────────────────────
  /** 建一条建议（`POST suggestions`，201）——消费方是 agent，本文件只做传输面＋一张面板。 */
  createSuggestion(input: CreateSuggestionInput): Promise<Suggestion>;
  /** 列待处理建议（`GET suggestions`）。 */
  listPendingSuggestions(limit?: number): Promise<Suggestion[]>;
  /** 采纳（`POST suggestions/:sid/approve`，201）——回执是 `{entity, suggestion}`（无信封）。 */
  approveSuggestion(
    suggestionId: string,
    patch?: Record<string, unknown>,
  ): Promise<ApproveSuggestionResult>;
  /** 忽略（`POST suggestions/:sid/reject`，201）→ `{suggestion}`。 */
  rejectSuggestion(suggestionId: string): Promise<Suggestion>;
}

export interface AssetCenterClientOptions {
  baseUrl: string;
  /** 注入用（测试给假 fetch；生产缺省用全局 fetch）。 */
  fetchImpl?: typeof fetch;
}

/**
 * 详情/改/删三条共用的路径构造器。
 *
 * Why 具名函数而不是把模板写进描述表：`${…}` 里带 `}`，抽取器的「形状 A」只咬到
 * 半个模板（咬出 `/api/asset-center/entities`），会**伪造出一条与列表同形**的假声明。
 * 具名构造器走的是它与 `tags` 族同一套"函数返回值也算符号"的路（见文件头注）。
 */
function assetCenterEntityPath(entityId: string): string {
  return `${ASSET_CENTER_ENTITIES_API_PATH}/${encodeURIComponent(entityId)}`;
}

/**
 * 单条导出的**路径**（调用方自己拼基址）——浏览器 `<a href>` 直接导航吃它，**不走 fetch**。
 *
 * 与 `exportEntityUrl` 同形。
 */
export function assetCenterEntityExportPath(entityId: string): string {
  return `${ASSET_CENTER_ENTITIES_API_PATH}/${encodeURIComponent(entityId)}/export`;
}

/**
 * 批量导出的**路径** —— `ids` 是**逗号串**。
 *
 * Why 逗号串（原句＝`src/server/routers/asset_center.py` 的 `controller_export_entities_batch`，它自己引的是
 *）：让渲染端的下载路径与单导出完全一致——一次合成 `<a href>` 导航，
 * **不走 fetch+blob**。构造器本体只有空表闸与
 * `join(",")`（Why 句不在这里，更正轮按复核第③-d 节把两处指错的分开写）。
 *
 * ⚠️ 空选择由**调用方**挡：`exportEntitiesBatchUrl` 空表回 `undefined`，本文件把这条闸
 * 放在调用点——构造器里多一个 `return ""` 分支的话，抽取器读到的第一个 return 就不是模板了。
 */
export function assetCenterEntitiesExportPath(entityIds: readonly string[]): string {
  const ids = entityIds.map((id) => encodeURIComponent(id)).join(",");
  return `${ASSET_CENTER_ENTITIES_EXPORT_API_PATH}?ids=${ids}`;
}

/** 过滤条件里的"有内容"判据（`q` / `workspace` 共用一份，禁各写一式）。 */
function hasText(value: string | undefined): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

// ── 第二半的具名路径构造器（同 A4：参数化路径一律走函数，见文件头注）────────

/** `POST entities/:eid/attachments-from-workspace`（后端 `:1120`，201）。 */
function assetCenterAttachmentsFromWorkspacePath(entityId: string): string {
  return `${ASSET_CENTER_ENTITIES_API_PATH}/${encodeURIComponent(entityId)}/attachments-from-workspace`;
}

/** `GET attachments/:aid`（后端 `:1143`）。 */
function assetCenterAttachmentPath(attachmentId: string): string {
  return `${ASSET_CENTER_ATTACHMENTS_API_PATH}/${encodeURIComponent(attachmentId)}`;
}

/** `PATCH attachments/:aid/prompt`（后端 `:1367`）。 */
function assetCenterAttachmentPromptPath(attachmentId: string): string {
  return `${ASSET_CENTER_ATTACHMENTS_API_PATH}/${encodeURIComponent(attachmentId)}/prompt`;
}

/** `POST|DELETE entities/:eid/materialize`（后端 `:1408`／`:1395`）——同路径两方法。 */
function assetCenterEntityMaterializePath(entityId: string): string {
  return `${ASSET_CENTER_ENTITIES_API_PATH}/${encodeURIComponent(entityId)}/materialize`;
}

/** `POST entities/:eid/drop-to-canvas`（后端 `:1426`，201）。 */
function assetCenterEntityDropToCanvasPath(entityId: string): string {
  return `${ASSET_CENTER_ENTITIES_API_PATH}/${encodeURIComponent(entityId)}/drop-to-canvas`;
}

/** `POST suggestions/:sid/approve`（后端 `:1472`，201）。 */
function assetCenterSuggestionApprovePath(suggestionId: string): string {
  return `${ASSET_CENTER_SUGGESTIONS_API_PATH}/${encodeURIComponent(suggestionId)}/approve`;
}

/** `POST suggestions/:sid/reject`（后端 `:1490`，201）。 */
function assetCenterSuggestionRejectPath(suggestionId: string): string {
  return `${ASSET_CENTER_SUGGESTIONS_API_PATH}/${encodeURIComponent(suggestionId)}/reject`;
}

/**
 * 附件的字节路径（浏览器取用型）——`<img>` / `<video>` 直接吃，**不走 fetch**。
 *
 * `w` 只在给值时进查询串；`?${query}` 的写法让契约抽取器解析成
 * `/api/asset-center/attachments/{}/blob`（`?` 之后被截掉，见契约件 `_join_url_fragments`）。
 */
export function assetCenterAttachmentBlobUrl(attachmentId: string, width?: number): string {
  const query = width === undefined ? "" : `w=${encodeURIComponent(String(width))}`;
  return `${ASSET_CENTER_ATTACHMENTS_API_PATH}/${encodeURIComponent(attachmentId)}/blob?${query}`;
}

/** 附件的转码播放路径（浏览器取用型；`maxHeight` 缺省由后端给 1080）。 */
export function assetCenterAttachmentPlaybackUrl(attachmentId: string, maxHeight?: number): string {
  const query = maxHeight === undefined ? "" : `maxHeight=${encodeURIComponent(String(maxHeight))}`;
  return `${ASSET_CENTER_ATTACHMENTS_API_PATH}/${encodeURIComponent(attachmentId)}/playback?${query}`;
}

/** 未挂接 blob 的预览路径（浏览器取用型；后端**不判 kind**，图片也会被按视频取帧——对照）。 */
export function assetCenterBlobPreviewUrl(blobPath: string, width?: number): string {
  const params = new URLSearchParams({ blobPath });
  if (width !== undefined) params.set("w", String(width));
  return `${ASSET_CENTER_BLOBS_PREVIEW_API_PATH}?${params.toString()}`;
}

/** 未挂接 blob 的转码播放路径（浏览器取用型）。 */
export function assetCenterBlobPlaybackUrl(blobPath: string, maxHeight?: number): string {
  const params = new URLSearchParams({ blobPath });
  if (maxHeight !== undefined) params.set("maxHeight", String(maxHeight));
  return `${ASSET_CENTER_BLOBS_PLAYBACK_API_PATH}?${params.toString()}`;
}

export function createAssetCenterClient(options: AssetCenterClientOptions): AssetCenterClient {
  // Why 构造期校验：baseUrl 缺失时拼出坏 URL，fetch 的报错会把排障引向网络而不是配置
  //（与 `createTextNodeApi` / `createUploadClient` 同一条防御）。
  if (!options.baseUrl) {
    throw new Error("createAssetCenterClient: baseUrl is required");
  }
  const fetchImpl: typeof fetch = options.fetchImpl ?? ((...args) => fetch(...args));

  /** 查询串：只带非空条件，次序照四行 `if`。 */
  function buildQuery(entries: [string, string | undefined][]): string {
    const params = new URLSearchParams();
    for (const [key, value] of entries) {
      if (value !== undefined && value.length > 0) params.set(key, value);
    }
    return params.toString();
  }

  /** JSON 请求点：描述表 `{ method, path, query? }` —— `path` 必须是能静态解析的常量表达式。 */
  async function requestJson(init: {
    method: string;
    path: string;
    query?: string;
    payload?: unknown;
  }): Promise<Response> {
    return send(init, {
      headers: { "Content-Type": "application/json" },
      body: init.payload === undefined ? undefined : JSON.stringify(init.payload),
    });
  }

  /** multipart 请求点（与 JSON 同一条描述表形状，抽取器两处都收得到）。 */
  async function requestMultipart(init: {
    method: string;
    path: string;
    query?: string;
    form: FormData;
  }): Promise<Response> {
    return send(init, { body: init.form });
  }

  async function send(
    init: { method: string; path: string; query?: string },
    extra: { headers?: Record<string, string>; body?: BodyInit },
  ): Promise<Response> {
    const url = `${options.baseUrl}${init.path}${init.query ? `?${init.query}` : ""}`;
    try {
      return await fetchImpl(url, { method: init.method, headers: extra.headers, body: extra.body });
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      throw new AssetCenterApiError(0, undefined, `asset-center request failed: ${message}`);
    }
  }

  /** 信封读法：`{<key>: …}`，键缺席就抛（`readEnvelope`）。 */
  async function readEnvelope<T>(response: Response, key: string, label: string): Promise<T> {
    const payload = await readJsonBody(response, label);
    if (typeof payload !== "object" || payload === null) {
      throw new AssetCenterApiError(response.status, undefined, `invalid ${label} response shape`);
    }
    const value = (payload as Record<string, unknown>)[key];
    if (value === undefined) {
      throw new AssetCenterApiError(response.status, undefined, `invalid ${label} response shape`);
    }
    return value as T;
  }

  return {
    async listEntities(opts: ListEntitiesOptions = {}): Promise<AssetEntitySummary[]> {
      const response = await requestJson({
        method: "GET",
        path: ASSET_CENTER_ENTITIES_API_PATH,
        query: buildQuery([
          ["type", opts.type],
          ["q", opts.q],
          ["limit", opts.limit === undefined ? undefined : String(opts.limit)],
          ["sort", opts.sort],
        ]),
      });
      await assertOk(response, "list entities");
      return readEnvelope<AssetEntitySummary[]>(response, "entities", "list entities");
    },

    async getEntity(entityId: string, opts: { canvas?: boolean } = {}): Promise<AssetEntity> {
      const response = await requestJson({
        method: "GET",
        path: assetCenterEntityPath(entityId),
        query: opts.canvas ? "fields=canvas" : "",
      });
      await assertOk(response, "get entity");
      return readEnvelope<AssetEntity>(response, "entity", "get entity");
    },

    async createEntity(input: CreateEntityInput): Promise<AssetEntity> {
      const response = await requestJson({
        method: "POST",
        path: ASSET_CENTER_ENTITIES_API_PATH,
        payload: input,
      });
      await assertOk(response, "create entity");
      return readEnvelope<AssetEntity>(response, "entity", "create entity");
    },

    async updateEntity(entityId: string, input: UpdateEntityInput): Promise<AssetEntity> {
      const response = await requestJson({
        method: "PATCH",
        path: assetCenterEntityPath(entityId),
        payload: input,
      });
      await assertOk(response, "update entity");
      return readEnvelope<AssetEntity>(response, "entity", "update entity");
    },

    async deleteEntity(entityId: string): Promise<DeleteEntityResult> {
      const response = await requestJson({
        method: "DELETE",
        path: assetCenterEntityPath(entityId),
      });
      await assertOk(response, "delete entity");
      const payload = await readJsonBody(response, "delete entity");
      const record = isRecord(payload) ? payload : {};
      return {
        trashedBlobs: asCount(record.trashedBlobs),
        trashFailed: asCount(record.trashFailed),
        cleanedWorkspaces: asCount(record.cleanedWorkspaces),
      };
    },

    async search(opts: SearchEntitiesOptions): Promise<AssetEntitySummary[]> {
      // 空 q 不发网：后端这一格是 400（`controller_search` 的 `q is required`），
      // 本地先挡一道 —— 省一次往返，且文案说得清是"没填检索词"而不是后端拒了。
      if (!hasText(opts.q)) {
        throw new AssetCenterApiError(0, "invalid_request", "检索词不能为空");
      }
      const response = await requestJson({
        method: "GET",
        path: ASSET_CENTER_SEARCH_API_PATH,
        query: buildQuery([
          ["q", opts.q],
          ["type", opts.type],
          ["limit", opts.limit === undefined ? undefined : String(opts.limit)],
        ]),
      });
      await assertOk(response, "search entities");
      return readEnvelope<AssetEntitySummary[]>(response, "entities", "search entities");
    },

    async libraryStatus(): Promise<{ initialized: boolean }> {
      const response = await requestJson({
        method: "GET",
        path: ASSET_CENTER_LIBRARY_STATUS_API_PATH,
      });
      await assertOk(response, "library status");
      const payload = await readJsonBody(response, "library status");
      const initialized = isRecord(payload) ? payload.initialized : undefined;
      // 这里**卡形状**：不是 boolean 就抛。
      if (typeof initialized !== "boolean") {
        throw new AssetCenterApiError(
          response.status,
          undefined,
          "Invalid asset-center response shape: library-status.initialized",
        );
      }
      return { initialized };
    },

    async listWorkspaceRefs(workspacePath: string): Promise<WorkspaceEntityRef[]> {
      // 后端先挡（`controller_list_workspace_refs`：必填 + 必须绝对路径）；本地同样挡一道，
      // 让"没拿到工作区路径"在出网前就变成一句人话。
      if (!hasText(workspacePath)) {
        throw new AssetCenterApiError(0, "invalid_request", "工作区路径不能为空");
      }
      const response = await requestJson({
        method: "GET",
        path: ASSET_CENTER_WORKSPACE_REFS_API_PATH,
        query: buildQuery([["workspace", workspacePath]]),
      });
      await assertOk(response, "workspace refs");
      return readEnvelope<WorkspaceEntityRef[]>(response, "refs", "workspace refs");
    },

    async createEntityFromPaths(input: CreateEntityFromPathsInput): Promise<AssetEntity> {
      const response = await requestJson({
        method: "POST",
        path: ASSET_CENTER_ENTITIES_FROM_PATHS_API_PATH,
        payload: input,
      });
      await assertOk(response, "create entity from paths");
      return readEnvelope<AssetEntity>(response, "entity", "create entity from paths");
    },

    async importEntity(
      file: File,
      mode: ImportMode = IMPORT_MODE_DEFAULT,
    ): Promise<ImportEntityResult> {
      const form = new FormData();
      form.append("file", file, file.name);
      const response = await requestMultipart({
        method: "POST",
        path: ASSET_CENTER_IMPORT_API_PATH,
        query: mode === IMPORT_MODE_DEFAULT ? "" : `mode=${encodeURIComponent(mode)}`,
        form,
      });
      if (response.status === 409) {
        // 冲突体可能**嵌在 message 里**（`extractConflictPayload` 认两层）。
        const payload = await readJsonBodyOrNull(response);
        const conflict = extractConflictPayload(payload);
        if (conflict !== null) {
          throw new ImportEntityConflictError(
            response.status,
            `主体「${conflict.existingEntity.name}」已存在`,
            conflict,
          );
        }
        throw new AssetCenterApiError(response.status, undefined, "导入冲突：同名主体已存在");
      }
      await assertOk(response, "import entity");
      const payload = await readJsonBody(response, "import entity");
      const record = isRecord(payload) ? payload : {};
      if (!isRecord(record.entity)) {
        throw new AssetCenterApiError(
          response.status,
          undefined,
          "invalid import entity response shape",
        );
      }
      return {
        entity: record.entity as unknown as AssetEntity,
        warnings: Array.isArray(record.warnings)
          ? (record.warnings as ImportWarning[])
          : [],
      };
    },

    exportEntityUrl(entityId: string): string {
      return `${options.baseUrl}${assetCenterEntityExportPath(entityId)}`;
    },

    exportEntitiesBatchUrl(entityIds: readonly string[]): string | null {
      if (entityIds.length === 0) return null;
      return `${options.baseUrl}${assetCenterEntitiesExportPath(entityIds)}`;
    },

    resolveUrl(path: string): string {
      // 后端给的串一定是 `/` 开头的同源路径（`repo.entity_cover_url`）；不是就当空转，不猜。
      if (!path.startsWith("/")) return path;
      return `${options.baseUrl}${path}`;
    },

    // ── 第二半：素材面 ────────────────────────────────────────────

    async uploadBlob(file: File, kind?: AttachmentKind): Promise<UploadedBlob> {
      const form = new FormData();
      form.append("file", file, file.name);
      const response = await requestMultipart({
        method: "POST",
        path: ASSET_CENTER_BLOBS_API_PATH,
        query: kind === undefined ? "" : `kind=${encodeURIComponent(kind)}`,
        form,
      });
      await assertOk(response, "upload blob");
      const payload = await readJsonBody(response, "upload blob");
      const record = isRecord(payload) ? payload : {};
      // 后端 `upload_blob` 的四格（**无信封**）：少哪一格都算契约破裂，不拿半个回执当成功。
      if (
        typeof record.blobPath !== "string" ||
        record.blobPath.length === 0 ||
        typeof record.originalFilename !== "string" ||
        typeof record.kind !== "string"
      ) {
        throw new AssetCenterApiError(response.status, undefined, "invalid upload blob response shape");
      }
      return {
        blobPath: record.blobPath,
        byteSize: asCount(record.byteSize),
        kind: record.kind as AttachmentKind,
        originalFilename: record.originalFilename,
      };
    },

    async appendAttachmentFromWorkspace(
      entityId: string,
      input: AppendAttachmentInput,
    ): Promise<EntityAttachment> {
      const response = await requestJson({
        method: "POST",
        path: assetCenterAttachmentsFromWorkspacePath(entityId),
        payload: input,
      });
      await assertOk(response, "append attachment");
      return readEnvelope<EntityAttachment>(response, "attachment", "append attachment");
    },

    async getAttachment(attachmentId: string): Promise<EntityAttachment> {
      const response = await requestJson({
        method: "GET",
        path: assetCenterAttachmentPath(attachmentId),
      });
      await assertOk(response, "get attachment");
      // ⚠️ 这一条回的是**裸对象**（服务结果直接出网，
      // 不套 `{attachment}`）——所以这里读的是响应本体的 `id`，不是信封。
      const payload = await readJsonBody(response, "get attachment");
      if (!isRecord(payload) || typeof payload.id !== "string") {
        throw new AssetCenterApiError(response.status, undefined, "invalid get attachment response shape");
      }
      return payload as unknown as EntityAttachment;
    },

    attachmentBlobUrl(attachmentId: string, width?: number): string {
      return `${options.baseUrl}${assetCenterAttachmentBlobUrl(attachmentId, width)}`;
    },

    attachmentPlaybackUrl(attachmentId: string, maxHeight?: number): string {
      return `${options.baseUrl}${assetCenterAttachmentPlaybackUrl(attachmentId, maxHeight)}`;
    },

    blobPreviewUrl(blobPath: string, width?: number): string {
      return `${options.baseUrl}${assetCenterBlobPreviewUrl(blobPath, width)}`;
    },

    blobPlaybackUrl(blobPath: string, maxHeight?: number): string {
      return `${options.baseUrl}${assetCenterBlobPlaybackUrl(blobPath, maxHeight)}`;
    },

    async lookupAttachment(workspaceRelativePath: string): Promise<AttachmentLookup> {
      // 后端对空 `path` 是 400（`controller_lookup_attachment`）；本地先挡一道。
      if (!hasText(workspaceRelativePath)) {
        throw new AssetCenterApiError(0, "invalid_request", "工作区相对路径不能为空");
      }
      const response = await requestJson({
        method: "GET",
        path: ASSET_CENTER_LOOKUP_ATTACHMENT_API_PATH,
        query: buildQuery([["path", workspaceRelativePath]]),
      });
      await assertOk(response, "lookup attachment");
      const payload = await readJsonBody(response, "lookup attachment");
      const record = isRecord(payload) ? payload : {};
      // 恒 200：`found` 不是 boolean 才算契约破裂（"没找到"不是错误）。
      if (typeof record.found !== "boolean") {
        throw new AssetCenterApiError(response.status, undefined, "invalid lookup attachment response shape");
      }
      return record as unknown as AttachmentLookup;
    },

    async patchAttachmentPrompt(attachmentId: string, prompt: string): Promise<EntityAttachment> {
      const response = await requestJson({
        method: "PATCH",
        path: assetCenterAttachmentPromptPath(attachmentId),
        payload: { prompt },
      });
      await assertOk(response, "patch attachment prompt");
      return readEnvelope<EntityAttachment>(response, "attachment", "patch attachment prompt");
    },

    // ── 第二半：挂接面 ────────────────────────────────────────────

    async materializeEntity(entityId: string, workspacePath: string): Promise<MaterializeResult> {
      const response = await requestJson({
        method: "POST",
        path: assetCenterEntityMaterializePath(entityId),
        payload: { workspacePath },
      });
      await assertOk(response, "materialize entity");
      const payload = await readJsonBody(response, "materialize entity");
      const record = isRecord(payload) ? payload : {};
      if (typeof record.workspacePath !== "string" || record.workspacePath.length === 0) {
        throw new AssetCenterApiError(response.status, undefined, "invalid materialize response shape");
      }
      return { workspacePath: record.workspacePath, agentPayload: record.agentPayload };
    },

    async unmaterializeEntity(entityId: string, workspacePath: string): Promise<void> {
      const response = await requestJson({
        method: "DELETE",
        path: assetCenterEntityMaterializePath(entityId),
        query: buildQuery([["workspace", workspacePath]]),
      });
      await assertOk(response, "unmaterialize entity");
    },

    async dropEntityToCanvas(
      entityId: string,
      input: DropToCanvasInput = {},
    ): Promise<DropToCanvasResult> {
      const response = await requestJson({
        method: "POST",
        path: assetCenterEntityDropToCanvasPath(entityId),
        payload: input,
      });
      await assertOk(response, "drop entity to canvas");
      const payload = await readJsonBody(response, "drop entity to canvas");
      const record = isRecord(payload) ? payload : {};
      if (!Array.isArray(record.nodeIds)) {
        throw new AssetCenterApiError(response.status, undefined, "invalid drop-to-canvas response shape");
      }
      return {
        ok: record.ok === true,
        groupId: typeof record.groupId === "string" ? record.groupId : "",
        nodeIds: record.nodeIds.filter((id): id is string => typeof id === "string"),
      };
    },

    // ── 第二半：建议面 ────────────────────────────────────────────

    async createSuggestion(input: CreateSuggestionInput): Promise<Suggestion> {
      const response = await requestJson({
        method: "POST",
        path: ASSET_CENTER_SUGGESTIONS_API_PATH,
        payload: input,
      });
      await assertOk(response, "create suggestion");
      return readEnvelope<Suggestion>(response, "suggestion", "create suggestion");
    },

    async listPendingSuggestions(limit?: number): Promise<Suggestion[]> {
      const response = await requestJson({
        method: "GET",
        path: ASSET_CENTER_SUGGESTIONS_API_PATH,
        query: buildQuery([["limit", limit === undefined ? undefined : String(limit)]]),
      });
      await assertOk(response, "list suggestions");
      return readEnvelope<Suggestion[]>(response, "suggestions", "list suggestions");
    },

    async approveSuggestion(
      suggestionId: string,
      patch: Record<string, unknown> = {},
    ): Promise<ApproveSuggestionResult> {
      const response = await requestJson({
        method: "POST",
        path: assetCenterSuggestionApprovePath(suggestionId),
        payload: patch,
      });
      await assertOk(response, "approve suggestion");
      const payload = await readJsonBody(response, "approve suggestion");
      const record = isRecord(payload) ? payload : {};
      // 这一格**无信封**：服务结果直接出网（`{entity, suggestion}`）。
      if (!isRecord(record.entity) || !isRecord(record.suggestion)) {
        throw new AssetCenterApiError(response.status, undefined, "invalid approve suggestion response shape");
      }
      return record as unknown as ApproveSuggestionResult;
    },

    async rejectSuggestion(suggestionId: string): Promise<Suggestion> {
      const response = await requestJson({
        method: "POST",
        path: assetCenterSuggestionRejectPath(suggestionId),
      });
      await assertOk(response, "reject suggestion");
      return readEnvelope<Suggestion>(response, "suggestion", "reject suggestion");
    },
  };
}

// ── 助手（都在"契约破裂当场抛"这一侧）────────────────────────────────

/** 非 2xx → 带码错误（读三键信封 `{code, message, httpStatus}`）。 */
async function assertOk(response: Response, what: string): Promise<void> {
  if (response.ok) return;
  const body = await readErrorBody(response);
  throw new AssetCenterApiError(
    response.status,
    body.code,
    body.message ?? `${what} failed with status ${response.status}`,
  );
}

async function readErrorBody(
  response: Response,
): Promise<{ code?: string; message?: string }> {
  const payload = await readJsonBodyOrNull(response);
  if (!isRecord(payload)) return {};
  const code = payload.code;
  const message = payload.message;
  return {
    code: typeof code === "string" && code.length > 0 ? code : undefined,
    message: typeof message === "string" && message.length > 0 ? message : undefined,
  };
}

async function readJsonBody(response: Response, label: string): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    throw new AssetCenterApiError(
      response.status,
      undefined,
      `${label} response is not valid JSON (status ${response.status})`,
    );
  }
}

async function readJsonBodyOrNull(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    return null;
  }
}

/** 计数格：形状不对按 0 收（这三格只是"清了几样"的账目，不是承重判据）。 */
function asCount(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? value : 0;
}

/** 冲突体的两层形状（`extractConflictPayload`）。 */
function extractConflictPayload(payload: unknown): ImportConflictPayload | null {
  if (!isRecord(payload)) return null;
  if (isRecord(payload.existingEntity) && isRecord(payload.importedManifest)) {
    return payload as unknown as ImportConflictPayload;
  }
  const nested = payload.message;
  if (isRecord(nested) && isRecord(nested.existingEntity) && isRecord(nested.importedManifest)) {
    return nested as unknown as ImportConflictPayload;
  }
  return null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
