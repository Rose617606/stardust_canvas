/** 库管理面的**纯逻辑与文案**（无 React、无网络）—— 从面板件里抽出来的那一层。
 *
 * Why 单独一件：面板那一屏全是状态机（加载/空/筛选空/列表/选中/对话框），把"文案表"
 * 与"判据"混在 JSX 里，单测就只能靠渲染；抽出来之后每一条判据都能单独钉（工程规范第 1 条
 * 禁魔法串、第 10 条要测试）。
 *
 * 坐标：本仓库源码按「路径 ＋ 符号名」引用（见 `assetCenterConstants.ts` 头注的坐标约定）。
 *
 * ★ 一处**记录的口径差**（说明第 4 栏）：错误分类还认一个"网关没起来"的
 * `GatewayNotReadyError`——本仓前端没有那个错误类型，网络层失败在
 * `assetCenterApi` 里一律落 `status: 0`，所以本文件按 `status === 0` 判"网络/服务不可达"。
 */

import { AssetCenterApiError } from "./assetCenterApi";
import {
  ENTITY_TYPE_FILTER_ALL,
  type AssetCenterViewMode,
  type EntitySortMode,
  type EntityType,
  type EntityTypeFilter,
} from "./assetCenterConstants";

/** 类型的中文名 —— 语言包 `assetCenter.types.*`。 */
export const ENTITY_TYPE_LABELS: Readonly<Record<EntityType, string>> = {
  character: "角色",
  scene: "场景",
  style_pack: "风格包",
  prop: "道具",
  custom: "自定义",
};

/** 排序档的中文名 —— `assetCenter.sort.*`。 */
export const ENTITY_SORT_LABELS: Readonly<Record<EntitySortMode, string>> = {
  updated_at: "最近更新",
  use_count: "使用次数",
};

/** 视图档的中文名 —— `assetCenter.viewMode.*`。 */
export const VIEW_MODE_LABELS: Readonly<Record<AssetCenterViewMode, string>> = {
  grid: "网格",
  list: "列表",
};

/** 按类型筛选的空态句 —— `assetSidebarPanel.emptyByType.*`。 */
const EMPTY_BY_TYPE_LABELS: Readonly<Record<EntityTypeFilter, string>> = {
  all: "暂无主体",
  character: "暂无角色",
  scene: "暂无场景",
  style_pack: "暂无风格包",
  prop: "暂无道具",
  custom: "暂无自定义主体",
};

export function emptyByTypeText(filter: EntityTypeFilter): string {
  return EMPTY_BY_TYPE_LABELS[filter];
}

/**
 * 面板上的全部文案 —— 照语言包（`assetCenter.*` 中文段）。
 *
 * Why 一张表：这些串在工具栏/空态/对话框/批量条上分散出现，各写一份就会漂；
 * 且它们是**行为面**的一部分（本仓没有 i18n 层，文案按 A1/B2 的做法落常量表）。
 */
export const ASSET_CENTER_TEXT = {
  title: "主体素材库",
  subtitle: "集中管理可复用的角色、场景、风格包、道具等素材，在创作页中随时调用",
  add: "新建主体",
  importAction: "导入主体压缩包",
  typeFilterLabel: "按类型过滤",
  searchPlaceholder: "搜索主体名称、描述或文件名…",
  sortLabel: "排序依据",
  loading: "主体加载中…",
  loadErrorTitle: "主体素材库加载失败",
  entityEmptyTitle: "还没有主体",
  entityEmptyBody: "添加一个主体，或把画布文件保存为主体，方便以后复用。",
  useCountTooltip: "这个主体在创作页里被用到的次数",
  cardNoDescriptionHint: "补充描述",
  cardExportTooltip: "把主体打包成 ZIP 导出",
  rowActions: "主体操作",
  batchSelected: (count: number) => `已选择 ${count} 项`,
  batchClear: "取消选择",
  batchExport: (count: number) => `把选中的 ${count} 项导出`,
  batchDelete: (count: number) => `把选中的 ${count} 项删除`,
  deleteTitle: "确定永久删除主体？",
  deleteConfirm: "删除",
  deleteNote: "删除后将无法恢复", // assetCenter.deleteNote（中文段）—— ★本仓口径：本仓无系统回收站。实体删除口当前无 10 秒缓冲（`delete_entity_global` 直接回收站/永久删），故写「不可恢复」；将来实体删除接缓冲后再改
  deleteDescription: (name: string) => `「${name}」会被永久删除，创作页中的相关引用将一并清理。`, // assetCenter.deleteDescription（同上段）—— ★本仓口径：本仓无系统回收站，故写「永久删除」；引用清理保留（`unmaterialize_all_of_entity` 真实执行）
  createTitle: "新建主体",
  createNameLabel: "名称",
  createNamePlaceholder: "主体名称",
  createTypeLabel: "类型",
  createDescriptionLabel: "描述",
  createDescriptionPlaceholder: "描述写得清楚些，agent 搜索与复用时更容易找到…",
  createSubmit: "新建主体",
  createDescriptionRequiredHint: "风格包必须填写描述",
  editTitle: "修改主体",
  editNameLabel: "名称",
  editDescriptionLabel: "描述",
  editSave: "保存",
  editCancel: "取消",
  importConflictTitle: "导入存在冲突",
  importConflictOverwrite: "覆盖已有",
  importConflictCopy: "保存为副本",
  importConflictCancel: "取消",
  importConflictDescription: (name: string, type: string) =>
    `同 ID 的主体「${name}」已经存在（类型：${type}），你打算怎么处理：`,
  importSuccess: (name: string) => `已导入 "${name}"`,
  importError: (message: string) => `这次导入没有成功：${message}`,
  importPartial: (succeeded: number, total: number, message: string) =>
    `有部分没导进来：成功 ${succeeded} / ${total}，失败原因：${message}`,
  viewGrid: "网格",
  viewList: "列表",
} as const;

/**
 * 描述必填规则 —— `TYPE_RULES`：**只有 `style_pack` 必填描述**。
 *
 * ⚠️ 同一张表里还有 `maxAttachments: Number.POSITIVE_INFINITY`：那是**附件**那条线的上限，
 * 而后端 `validate_attachment_count` 也恒 `{ok: true}`（"custom <= 12" 那句注释不存在于代码，
 * 见 `attachment_validator.py` 头注）——附件整条属 F-2，本文件不搬这个恒无穷大的字段。
 */
const DESCRIPTION_REQUIRED_TYPES: Readonly<Record<EntityType, boolean>> = {
  character: false,
  scene: false,
  style_pack: true,
  prop: false,
  custom: false,
};

export function isEntityDescriptionRequired(type: EntityType): boolean {
  return DESCRIPTION_REQUIRED_TYPES[type];
}

export interface EntityFormState {
  type: EntityType;
  name: string;
  description: string;
  submitting: boolean;
}

/** 表单闸 —— `canSubmit`逐条并在这一处。 */
export function canSubmitEntityForm(form: EntityFormState): boolean {
  const name = form.name.trim();
  const description = form.description.trim();
  if (name.length === 0) return false;
  if (isEntityDescriptionRequired(form.type) && description.length === 0) return false;
  return !form.submitting;
}

/** 排序只看这两格（列表/详情都用同一形状，见 `assetCenterApi` 的摘要与全量）。 */
export interface EntityRow {
  id: string;
  name: string;
  type: EntityType;
  description: string;
  updatedAt: number;
  useCount: number;
  coverUrl?: string;
  thumbnailUrl?: string;
}

/**
 * 本地排序 —— `useAssetCenterPage`。
 *
 * ★ 这里有一个**容易做错的点**：**没有**把 `sort` 送进查询串（`listOpts` 只有
 * `type` 与 `q`）——`updated_at` 档直接用服务端次序，`use_count` 档
 * **在本地重排**（useCount 降序、平手按 updatedAt 降序）。本文件的取法就是这一条，
 * 而不是"顺手把 sort 也发给后端"（那会多一种两处排序打架的可能）。
 */
export function sortEntities<T extends EntityRow>(rows: readonly T[], sort: EntitySortMode): T[] {
  if (sort !== "use_count") return [...rows];
  return [...rows].sort((a, b) => b.useCount - a.useCount || b.updatedAt - a.updatedAt);
}

/** 空态判据 —— `isEmpty`：既没检索词也没筛选、且一条都没有，才算"库里是空的"。 */
export function isLibraryEmpty(
  rows: readonly EntityRow[],
  search: string,
  filter: EntityTypeFilter,
  loading: boolean,
): boolean {
  if (loading) return false;
  if (rows.length > 0) return false;
  return search.trim().length === 0 && filter === ENTITY_TYPE_FILTER_ALL;
}

/**
 * 码 → 中文 —— `KEY_ENTRIES`那 19 条 ＋ 中文串。
 * 表外的码与一切非 API 错误都落 `unknown`（"操作失败，请重试"）。
 */
const ERROR_CODE_TEXT: Readonly<Record<string, string>> = {
  entity_not_found: "主体不存在",
  attachment_not_found: "附件不存在",
  attachment_format_unsupported: "这种格式的文件不支持",
  attachment_count_exceeded: "附件个数超过上限",
  attachment_kind_uninferred: "文件类型识别不出来",
  attachment_file_missing: "找不到附件文件",
  attachment_filename_invalid: "附件文件名无效",
  blob_path_invalid: "文件路径无效",
  file_too_large: "文件超出大小限制，单文件最大 200MB",
  import_invalid_zip: "主体文件解析不了，只接受兼容格式的主体包",
  import_manifest_invalid: "导入文件的格式不对",
  import_version_unsupported: "无法解析该 zip 文件，仅支持上传兼容格式的主体包文件",
  import_entity_conflict: "该主体已存在",
  export_no_attachments: "选中的主体里没有可导出的附件",
  invalid_request: "请求参数有误",
  asset_center_unavailable: "主体素材库暂时不可用，请稍后重试",
  internal_error: "操作失败，请稍后重试",
};

/** 认不出的码与认不出的异常共用这一句（`ASSET_CENTER_ERROR_UNKNOWN_KEY`）。 */
export const ASSET_CENTER_ERROR_UNKNOWN_TEXT = "操作失败，请稍后重试";

/** 网络层失败那一句（`assetCenter.errors.network`；判据见文件头注的口径差）。 */
export const ASSET_CENTER_ERROR_NETWORK_TEXT = "网络连接异常，请检查网络后重试";

/** 错误 → 一句人话（`formatAssetCenterError`）。 */
export function describeAssetCenterError(error: unknown): string {
  if (error instanceof AssetCenterApiError) {
    if (error.status === 0) return ASSET_CENTER_ERROR_NETWORK_TEXT;
    if (error.code !== undefined) return ERROR_CODE_TEXT[error.code] ?? ASSET_CENTER_ERROR_UNKNOWN_TEXT;
  }
  return ASSET_CENTER_ERROR_UNKNOWN_TEXT;
}
