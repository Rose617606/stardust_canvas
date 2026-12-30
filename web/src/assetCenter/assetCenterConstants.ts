/** 资产中心的共享值表：后端端点、附件与实体取值集、排序/视图默认值、界面判据。
 *
 * 端点常量与后端路由一一对应，前端不能单独改；其余取值集同时驱动客户端请求、
 * 筛选条与界面默认值。
 */

// ── 实体库端点 ─────────────────────────────────────────────────────────

/** 实体集合：GET 列表 / POST 新建。 */
export const ASSET_CENTER_ENTITIES_API_PATH = "/api/asset-center/entities";

/** 库初始化状态；回体 `{initialized}`。 */
export const ASSET_CENTER_LIBRARY_STATUS_API_PATH = "/api/asset-center/library-status";

/** 实体检索；查询串 `q` 必填。 */
export const ASSET_CENTER_SEARCH_API_PATH = "/api/asset-center/search";

/** 工作区引用；查询串 `workspace` 必填，且须为绝对路径。 */
export const ASSET_CENTER_WORKSPACE_REFS_API_PATH = "/api/asset-center/workspace-refs";

/** 按路径批建实体（POST，成功 201）。 */
export const ASSET_CENTER_ENTITIES_FROM_PATHS_API_PATH =
  "/api/asset-center/entities-from-paths";

/** 按 `ids`（逗号串）批量导出 ZIP。 */
export const ASSET_CENTER_ENTITIES_EXPORT_API_PATH = "/api/asset-center/entities-export";

/** 导入 ZIP（POST，201，multipart）；`mode` 走查询串。 */
export const ASSET_CENTER_IMPORT_API_PATH = "/api/asset-center/import";

// ── 素材字节与挂接端点 ─────────────────────────────────────────────────

/** 写入 blob 池（POST，201，multipart，无信封）。 */
export const ASSET_CENTER_BLOBS_API_PATH = "/api/asset-center/blobs";

/** 预览字节（GET/HEAD），供 `<img>` 直接取用。 */
export const ASSET_CENTER_BLOBS_PREVIEW_API_PATH = "/api/asset-center/blobs/preview";

/** 回放字节（GET/HEAD），供 `<video>` 直接取用。 */
export const ASSET_CENTER_BLOBS_PLAYBACK_API_PATH = "/api/asset-center/blobs/playback";

/** 附件详情路径根（后接 `{attachment_id}`）。 */
export const ASSET_CENTER_ATTACHMENTS_API_PATH = "/api/asset-center/attachments";

/** 按 key 查附件；恒回 200 `{found}`。 */
export const ASSET_CENTER_LOOKUP_ATTACHMENT_API_PATH = "/api/asset-center/lookup-attachment";

/** 挂接建议（POST 生成 / GET 读取）。 */
export const ASSET_CENTER_SUGGESTIONS_API_PATH = "/api/asset-center/suggestions";

// ── 附件种类 ───────────────────────────────────────────────────────────

/** `POST blobs` 的 `?kind=` 可覆写白名单。 */
export const ATTACHMENT_KINDS = ["image", "video", "audio", "text", "document"] as const;

export type AttachmentKind = (typeof ATTACHMENT_KINDS)[number];

// ── 实体类型与筛选条 ───────────────────────────────────────────────────

/** 五个实体类型，顺序即后端顺序。 */
export const ENTITY_TYPES = ["character", "scene", "style_pack", "prop", "custom"] as const;

export type EntityType = (typeof ENTITY_TYPES)[number];

/** 类型筛选条里的「全部」字面量。
 *
 * Why 抽成常量：筛选条、查询串拼装与空态文案三处共用；各写一份字面量迟早漂。 */
export const ENTITY_TYPE_FILTER_ALL = "all";

/** 类型筛选条＝「全部」＋五个实体类型。 */
export const ENTITY_TYPE_FILTERS = ["all", ...ENTITY_TYPES] as const;

export type EntityTypeFilter = (typeof ENTITY_TYPE_FILTERS)[number];

// ── 实体排序 ───────────────────────────────────────────────────────────

/** 两个排序档。 */
export const ENTITY_SORT_MODES = ["updated_at", "use_count"] as const;

export type EntitySortMode = (typeof ENTITY_SORT_MODES)[number];

/** 默认排序＝最近更新。 */
export const ENTITY_SORT_DEFAULT: EntitySortMode = "updated_at";

// ── 视图档与本地记忆 ───────────────────────────────────────────────────

/** 两个视图档。 */
export const ASSET_CENTER_VIEW_MODES = ["grid", "list"] as const;

export type AssetCenterViewMode = (typeof ASSET_CENTER_VIEW_MODES)[number];

/** 默认视图＝网格。 */
export const VIEW_MODE_DEFAULT: AssetCenterViewMode = "grid";

/** 视图档在本地存储里的记忆键。 */
export const ASSET_CENTER_VIEW_MODE_STORAGE_KEY = "assetCenter.viewMode";
