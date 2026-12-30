/** 标签相关界面的中文文案表与显示名解析。
 *
 * 本前端没有 i18n 运行时，所有标签文案集中在这里，由各组件按可读键取用；
 * 占位符统一写成 `{{name}}` / `{{count}}`，交给 `formatTagString` 替换。
 * 文案是界面契约的一部分：改字面值等于改用户可见行为。
 */

/**
 * 标签管理器与节点标签界面的全部文案。
 *
 * 分五组：面板骨架、行内控件、新建/改名、删除、筛选与资产计数。
 */
export const TAG_STRINGS = {
  // 面板骨架
  manage: "管理标签",
  colorLabels: "画布标签",
  canvasLabelInfo: "画布标签会直接显示在画布中。",
  keywords: "关键词",
  keywordInfo: "与画布标签不同，关键词不会显示在画布上，但可用于关联、搜索和筛选素材。",
  add: "添加",
  newKeyword: "新建关键词",
  entry: "标签",

  // 行内控件
  dragToSort: "拖拽排序",
  changeColor: "更改标签颜色",
  delete: "删除",
  deleteKeywordInfo: "删除关键词会一并删除关联，但不会删除素材或画布节点。",
  namePlaceholder: "标签名称",
  keywordPlaceholder: "输入关键词",
  hoverAssetCount: "{{count}} 个产物",

  // 新建/改名
  nameLimitReached: "已达上限：最多 6 个中文或 12 个英文字符",
  nameRequired: "请填写标签名称",
  nameTaken: "已有同名标签",
  nameTooLong: "一个标签名只容得下 6 个中文或 12 个英文字符",
  saveFailed: "保存标签未成功，请重试",
  sortFailed: "标签顺序没能保存，请再试一次",

  // 删除
  deleteFailed: "删除标签未成功，请重试",
  confirmDelete: "删除标签",
  deleteConfirmTitle: "真的要删除“{{name}}”吗？",
  deleteConfirmDescription:
    "这个标签现在挂着 {{assetCount}} 个素材、画布里的 {{nodeCount}} 个节点；删掉标签只是解除关联，素材和节点都原样保留。",
  impactFailed: "标签影响范围读取失败，请重试",

  // 筛选与资产计数
  filterByTag: "按“{{name}}”筛选并跳过去",
  clearFilter: "清除筛选",
  canvasAssetCount: "画布中有 {{count}} 个产物",
  noTaggedAssets: "当前项目还没有已打标产物",
  removeFromAsset: "移除标签",
} as const;

/**
 * 删除确认那组四条在当前界面里没有调用点：删除流程走的是管理面板自己的
 * 确认对话框（`TAG_DELETE_TEXT`）。保留它们只为文案表完整，**不要**
 * 顺手接上——接上就是新增用户可见行为。
 */

interface PresetColorDefinition {
  /** 颜色键（`PRESET_COLOR_LABELS` 的键）。 */
  readonly colorName: string;
  /** 标签 id（预置色在名册里的稳定 id）。 */
  readonly tagId: string;
  /** 显示用的中文名。 */
  readonly label: string;
  /** 历史数据里 `legacyNameKey` 指向的键。 */
  readonly nameKey: string;
}

/**
 * 七个预置色的一行定义。三张对外表（按颜色键的名字、按 i18n 键的名字、
 * 按标签 id 找键）都从这里派生，避免三份数据各自漂移。
 */
const PRESET_COLOR_DEFINITIONS: readonly PresetColorDefinition[] = [
  { colorName: "red", tagId: "color:red", label: "人物", nameKey: "canvasTags.preset.red" },
  { colorName: "orange", tagId: "color:orange", label: "场景", nameKey: "canvasTags.preset.orange" },
  { colorName: "yellow", tagId: "color:yellow", label: "待定版", nameKey: "canvasTags.preset.yellow" },
  { colorName: "green", tagId: "color:green", label: "最终版", nameKey: "canvasTags.preset.green" },
  { colorName: "blue", tagId: "color:blue", label: "道具", nameKey: "canvasTags.preset.blue" },
  { colorName: "purple", tagId: "color:purple", label: "音色", nameKey: "canvasTags.preset.purple" },
  {
    colorName: "deepPurple",
    tagId: "color:deep-purple",
    label: "服装",
    nameKey: "canvasTags.preset.deepPurple",
  },
];

/** 按颜色键取中文名（调色板、色点提示等消费）。 */
export const PRESET_COLOR_LABELS: Readonly<Record<string, string>> = Object.fromEntries(
  PRESET_COLOR_DEFINITIONS.map((definition) => [definition.colorName, definition.label] as const),
);

/** 按 `legacyNameKey` 取中文名（名册条目带历史键时消费）。 */
export const PRESET_COLOR_NAME_LABELS: Readonly<Record<string, string>> = Object.fromEntries(
  PRESET_COLOR_DEFINITIONS.map((definition) => [definition.nameKey, definition.label] as const),
);

/** 标签 id → 历史键。名册缺 `legacyNameKey` 时用它补。 */
const PRESET_NAME_KEY_BY_TAG_ID = new Map<string, string>(
  PRESET_COLOR_DEFINITIONS.map((definition) => [definition.tagId, definition.nameKey]),
);

/** 占位符形如 `{{key}}`；`key` 只认单词字符。 */
const TAG_PLACEHOLDER_PATTERN = /\{\{(\w+)\}\}/g;

/**
 * 把 `{{key}}` 换成给定参数。**只替换给到的键**；没给的键按原值留在文本里，
 * 不静默变成空串——缺参数应当一眼能看出来，而不是悄悄少一半文案。
 */
export function formatTagString(
  template: string,
  params: Readonly<Record<string, string | number>> = {},
): string {
  return template.replace(TAG_PLACEHOLDER_PATTERN, (placeholder, key: string) => {
    const provided = key in params;
    return provided ? String(params[key]) : placeholder;
  });
}

/**
 * 解析一条标签的显示名。优先级：
 * 1. 自定义 `name` 非空白 → 直接使用（只 trim 判空，不裁用户文本）；
 * 2. `legacyNameKey`，其次按预置色 id 推出的键；
 * 3. 两者都没有 → 用 id 兜底，绝不返回空串。
 *
 * 空白名字退回预置名，是因为后端允许 `"  "` 这种名字；显示一行空白
 * 比显示有意义的预置名更糟。
 */
export function resolveTagName(tag: { id: string; name?: string; legacyNameKey?: string }): string {
  const customName = tag.name;
  if (customName !== undefined && customName.trim() !== "") {
    return customName;
  }
  const nameKey = tag.legacyNameKey ?? PRESET_NAME_KEY_BY_TAG_ID.get(tag.id);
  if (nameKey !== undefined) {
    const presetLabel = PRESET_COLOR_NAME_LABELS[nameKey];
    if (presetLabel !== undefined) return presetLabel;
  }
  return tag.id;
}
