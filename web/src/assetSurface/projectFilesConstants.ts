/** 项目文件视图（重排）的文案与列定义 —— 全部集中一处，页面/表格/测试同源。
 *
 * 「文件账本 也不用单列 放到项目文件中就好」「项目文件这个子页面里面优先采用
 * 列表 表单式 详细信息 的这样一眼看的信息多」。
 *
 * 版式参考＝Ant Design 的 `demo table basic` / `doc table`（表头层级、列对齐、行高）
 * 与 `demo descriptions`（详情标签/值排布）；实现仍走本仓 Tailwind ＋ shadcn 件。
 */

/** 工具条：只看项目资产（同一张表切数据源，见 `ProjectFilesView.tsx` 头注）。 */
export const PROJECT_FILES_ONLY_PROJECT_ASSETS_LABEL = "只看项目资产";

/** 工具条：账本维护（既有 `AssetSurfacePanel` 收进弹层，不占视图）。 */
export const PROJECT_FILES_MAINTENANCE_LABEL = "账本维护";
export const PROJECT_FILES_MAINTENANCE_DIALOG_TITLE = "账本维护";

/** 工具条：锚定项目资产（既有 `ProjectAssetsPanel` 收进弹层）。 */
export const PROJECT_FILES_ANCHOR_LABEL = "锚定项目资产";
export const PROJECT_FILES_ANCHOR_DIALOG_TITLE = "项目资产";

/** 工具条：本地筛选（文件名或路径）。 */
export const PROJECT_FILES_SEARCH_LABEL = "按文件名或路径筛选";
export const PROJECT_FILES_SEARCH_PLACEHOLDER = "筛选文件名或路径…";

/** 表格的可访问名与列名（顺序＝列序）。 */
export const PROJECT_FILES_TABLE_ARIA_LABEL = "项目文件";

export const PROJECT_FILES_COLUMN_LABELS = {
  name: "文件名",
  path: "路径",
  type: "类型",
  size: "大小",
  time: "时间",
  tags: "标签",
  actions: "操作",
} as const;

export type ProjectFilesColumn = keyof typeof PROJECT_FILES_COLUMN_LABELS;

/** 行内动作。 */
export const PROJECT_FILES_OPEN_LABEL = "打开";
export const PROJECT_FILES_RELATIONS_LABEL = "关系";
export const PROJECT_FILES_COPY_LABEL = "复制";
export const PROJECT_FILES_COPY_TITLE = "复制路径";

/** 复制结果（失败不静默）。 */
export const PROJECT_FILES_COPIED_LABEL = "已复制路径";
export const PROJECT_FILES_COPY_FAILED_LABEL = "复制失败，请手动选择路径";

/** 空值占位（项目资产行没有大小/标签时用；一眼能看出"这一格没有"）。 */
export const PROJECT_FILES_PLACEHOLDER = "—";

/** 三态文案。 */
export const PROJECT_FILES_LOADING_TEXT = "正在加载文件…";
export const PROJECT_FILES_LOAD_FAILED_TITLE = "文件列表加载失败";
export const PROJECT_FILES_PROJECT_LOAD_FAILED_TITLE = "项目资产加载失败";
export const PROJECT_FILES_RETRY_LABEL = "重试";

/** 详情弹层（标签/值两列，照 Ant Descriptions 的 horizontal 排布）。 */
export const PROJECT_FILES_DETAIL_TITLE = "文件详情";
export const PROJECT_FILES_CLOSE_LABEL = "关闭";
export const PROJECT_FILES_DETAIL_LABELS = {
  name: "名称",
  path: "路径",
  type: "类型",
  size: "大小",
  time: "时间",
  tags: "标签",
  source: "来源",
} as const;

/** 来源两档（同一张表里分得清这一行从哪来）。 */
export const PROJECT_FILES_SOURCE_LEDGER_LABEL = "账本";
export const PROJECT_FILES_SOURCE_PROJECT_LABEL = "项目资产";

/** 项目资产候选一次拉多少条（与项目资产面板的缺省上限一致）。 */
export const PROJECT_FILES_PROJECT_LIMIT = 100;

/** 标签名之间的人话分隔符（与既有行尾标签格同款「、」）。 */
export const PROJECT_FILES_TAG_SEPARATOR = "、";

// ── UX-09：类型筛选、排序、预览抽屉 ─────────────────────────

/** 类型筛选（真实数据能力：行自带 kind；不做落不了地的筛选项）。 */
export type ProjectFileTypeFilter = "all" | "image" | "video" | "audio" | "text";

export const PROJECT_FILES_TYPE_FILTER_LABEL = "类型";
export const PROJECT_FILES_TYPE_FILTER_ALL_LABEL = "全部类型";

export const PROJECT_FILES_TYPE_FILTERS: readonly {
  readonly id: ProjectFileTypeFilter;
  readonly label: string;
}[] = [
  { id: "all", label: PROJECT_FILES_TYPE_FILTER_ALL_LABEL },
  { id: "image", label: "图片" },
  { id: "video", label: "视频" },
  { id: "audio", label: "音频" },
  { id: "text", label: "文本" },
];

/** 排序（真实数据能力：名称与时间都在行里；默认＝接口原顺序）。 */
export type ProjectFileSortMode = "default" | "name" | "time";

export const PROJECT_FILES_SORT_LABEL = "排序";
export const PROJECT_FILES_SORT_DEFAULT_LABEL = "默认顺序";
export const PROJECT_FILES_SORT_NAME_LABEL = "名称";
export const PROJECT_FILES_SORT_TIME_LABEL = "时间";

export const PROJECT_FILES_SORT_OPTIONS: readonly {
  readonly id: ProjectFileSortMode;
  readonly label: string;
}[] = [
  { id: "default", label: PROJECT_FILES_SORT_DEFAULT_LABEL },
  { id: "name", label: PROJECT_FILES_SORT_NAME_LABEL },
  { id: "time", label: PROJECT_FILES_SORT_TIME_LABEL },
];

/** 预览抽屉的无障碍名（行点击/「打开」都落这里）。 */
export const PROJECT_FILES_PREVIEW_ARIA_LABEL = "文件预览";

/** 原始字节的 title 前缀（人话大小的原始值放悬停，第 5.5 节「原始字节放详情或 title」）。 */
export const PROJECT_FILES_RAW_SIZE_TITLE_PREFIX = "原始字节：";
