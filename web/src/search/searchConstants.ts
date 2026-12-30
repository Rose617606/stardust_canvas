/** 全局搜索的共享常量：请求契约、结果分类与打分权重、界面文案、筛选页签、
 * 唤起事件与快捷键、画布聚焦参数、媒体扩展名表。
 *
 * 搜索客户端、搜索面、画布聚焦与 App 级快捷键都从这里取值，这里是这些值的唯一落点。
 * 改动任何值都会同时影响请求形状与界面语义——除非是契约变更，不要动。
 */

import { WORKFLOWS_PAGE_LABEL } from "../shell/shellConstants";

// ── 请求契约 ──────────────────────────────────────────────────────────

/** 画布搜索端点。 */
export const CANVAS_SEARCH_PATH = "/api/canvas/search";

/** 请求参数名；拼查询串时 query 在前、limit 在后。 */
export const SEARCH_QUERY_PARAM = "query";
export const SEARCH_LIMIT_PARAM = "limit";

/** 应答体里结果数组所在的键。 */
export const SEARCH_MATCHES_KEY = "matches";

/** 文件提及搜索的 query 键、`workspace` 参数与 `items` 结果键都与画布搜索不同；
 * 它们的唯一落点在 `files/filesConstants.ts` 与 `files/filesApi.ts`，本模块不重复维护。 */

// ── 时序与条数上限 ────────────────────────────────────────────────────

/** 输入防抖（毫秒）。 */
export const SEARCH_DEBOUNCE_MS = 200;

/** 每个工作区取多少条。 */
export const SEARCH_RESULT_LIMIT = 20;

/** 项目类结果的条数上限。 */
export const STARDUST_PROJECT_RESULT_LIMIT = 20;

/** 空查询首屏「推荐操作」上屏几条。 */
export const RECOMMENDED_RESULT_LIMIT = 6;

// ── 结果分类 ──────────────────────────────────────────────────────────

/**
 * 分类键的集中表。对外仍以一枚枚独立常量的形式导出；表本身不导出，
 * 只保证全模块共用同一套键名。
 */
const RESULT_CATEGORIES = {
  canvas: "canvas",
  file: "file",
  hubProject: "hubProject",
  assetEntity: "assetEntity",
  projectAsset: "projectAsset",
  workflow: "workflow",
  skillPackage: "skillPackage",
  voice: "voice",
  modelCatalog: "modelCatalog",
  skill: "skill",
  plugin: "plugin",
  command: "command",
  help: "help",
} as const;

export const CANVAS_RESULT_CATEGORY = RESULT_CATEGORIES.canvas;
export const FILE_RESULT_CATEGORY = RESULT_CATEGORIES.file;
export const STARDUST_PROJECT_RESULT_CATEGORY = RESULT_CATEGORIES.hubProject;
/** 素材实体与项目资产：对应素材库的两个搜索面。 */
export const ASSET_ENTITY_RESULT_CATEGORY = RESULT_CATEGORIES.assetEntity;
export const PROJECT_ASSET_RESULT_CATEGORY = RESULT_CATEGORIES.projectAsset;
/** 四个「全量列表 → 本地过滤」资源面：流程库、技能包、音色、模型目录。 */
export const WORKFLOW_RESULT_CATEGORY = RESULT_CATEGORIES.workflow;
export const SKILL_PACKAGE_RESULT_CATEGORY = RESULT_CATEGORIES.skillPackage;
export const VOICE_RESULT_CATEGORY = RESULT_CATEGORIES.voice;
export const MODEL_CATALOG_RESULT_CATEGORY = RESULT_CATEGORIES.modelCatalog;
/** 快捷操作四类：数据源是渲染端的静态清单，没有后端请求。
 * `skillPackage` 与 `skill` 必须分开：前者是技能包页里的真技能行，后者是快捷操作条目。 */
export const SKILL_RESULT_CATEGORY = RESULT_CATEGORIES.skill;
export const PLUGIN_RESULT_CATEGORY = RESULT_CATEGORIES.plugin;
export const COMMAND_RESULT_CATEGORY = RESULT_CATEGORIES.command;
export const HELP_RESULT_CATEGORY = RESULT_CATEGORIES.help;

// ── 权重与打分 ────────────────────────────────────────────────────────

/** 分类常量分；只列当前七类，键与上面的分类表一一对应。 */
export const CATEGORY_WEIGHTS: Readonly<Record<string, number>> = {
  [RESULT_CATEGORIES.hubProject]: 84,
  [RESULT_CATEGORIES.file]: 72,
  [RESULT_CATEGORIES.canvas]: 68,
  [RESULT_CATEGORIES.skill]: 60,
  [RESULT_CATEGORIES.plugin]: 58,
  [RESULT_CATEGORIES.command]: 54,
  [RESULT_CATEGORIES.help]: 44,
};

/** 相关度三档：精确 / 前缀 / 子串。 */
export const SEARCH_SCORE_EXACT = 100;
export const SEARCH_SCORE_PREFIX = 82;
export const SEARCH_SCORE_SUBSTRING = 58;

/** 静态结果里 `preferred` 条目的加分。 */
export const PREFERRED_RESULT_BONUS = 16;

/** 「推荐操作」的分数基数，逐条递减 1。 */
export const RECOMMENDED_SCORE_BASE = 100;

// ── 分组标题与类型标签 ────────────────────────────────────────────────

/**
 * 每个结果分组的两枚文案：`group` 是分组标题，`type` 是结果行尾部的类型标签。
 * 两枚键必须分开——有的组两者同值，有的不同；合并会把其中一处改错。
 */
const SURFACE_LABELS = {
  canvas: { group: "画布节点", type: "节点" },
  file: { group: "文件", type: "文件" },
  hubProject: { group: "项目", type: "项目" },
  assetEntity: { group: "素材实体", type: "素材" },
  projectAsset: { group: "项目资产", type: "项目资产" },
  workflow: { group: WORKFLOWS_PAGE_LABEL, type: "流程" },
  skillPackage: { group: "技能包", type: "技能包" },
  voice: { group: "音色", type: "音色" },
  modelCatalog: { group: "模型目录", type: "模型" },
  skill: { group: "Skill", type: "Skill" },
  plugin: { group: "插件", type: "Plugin" },
  command: { group: "操作", type: "操作" },
  help: { group: "帮助", type: "帮助" },
} as const;

export const CANVAS_GROUP_LABEL = SURFACE_LABELS.canvas.group;
export const CANVAS_TYPE_LABEL = SURFACE_LABELS.canvas.type;
export const FILE_GROUP_LABEL = SURFACE_LABELS.file.group;
export const FILE_TYPE_LABEL = SURFACE_LABELS.file.type;
// 「项目」在分组标题与类型标签各有一枚常量：键不同、值恰好相同，别合并。
export const STARDUST_PROJECT_GROUP_LABEL = SURFACE_LABELS.hubProject.group;
export const STARDUST_PROJECT_TYPE_LABEL = SURFACE_LABELS.hubProject.type;
export const ASSET_ENTITY_GROUP_LABEL = SURFACE_LABELS.assetEntity.group;
export const ASSET_ENTITY_TYPE_LABEL = SURFACE_LABELS.assetEntity.type;
export const PROJECT_ASSET_GROUP_LABEL = SURFACE_LABELS.projectAsset.group;
export const PROJECT_ASSET_TYPE_LABEL = SURFACE_LABELS.projectAsset.type;
// 四个资源面的文案取各自页面名，不另造一套词。
export const WORKFLOW_GROUP_LABEL = SURFACE_LABELS.workflow.group;
export const WORKFLOW_TYPE_LABEL = SURFACE_LABELS.workflow.type;
export const SKILL_PACKAGE_GROUP_LABEL = SURFACE_LABELS.skillPackage.group;
export const SKILL_PACKAGE_TYPE_LABEL = SURFACE_LABELS.skillPackage.type;
export const VOICE_GROUP_LABEL = SURFACE_LABELS.voice.group;
export const VOICE_TYPE_LABEL = SURFACE_LABELS.voice.type;
export const MODEL_CATALOG_GROUP_LABEL = SURFACE_LABELS.modelCatalog.group;
export const MODEL_CATALOG_TYPE_LABEL = SURFACE_LABELS.modelCatalog.type;
export const SKILL_GROUP_LABEL = SURFACE_LABELS.skill.group;
export const SKILL_TYPE_LABEL = SURFACE_LABELS.skill.type;
export const PLUGIN_GROUP_LABEL = SURFACE_LABELS.plugin.group;
export const PLUGIN_TYPE_LABEL = SURFACE_LABELS.plugin.type;
export const COMMAND_GROUP_LABEL = SURFACE_LABELS.command.group;
export const COMMAND_TYPE_LABEL = SURFACE_LABELS.command.type;
export const HELP_GROUP_LABEL = SURFACE_LABELS.help.group;
export const HELP_TYPE_LABEL = SURFACE_LABELS.help.type;

/** 空查询默认组里「推荐操作」那组的标题。 */
export const DEFAULT_RECOMMENDED_GROUP_LABEL = "推荐操作";

// ── 搜索面文案 ────────────────────────────────────────────────────────

export const SEARCH_INPUT_PLACEHOLDER = "输入关键词，找项目、创作页、会话、媒体、文件或快捷操作...";
export const SEARCH_INPUT_ARIA_LABEL = "全局搜索";
export const SEARCH_RESULTS_ARIA_LABEL = "搜索结果";
export const SEARCH_LOADING_LABEL = "搜索中";

/** 空态：标题带查询插值，副标题给下一步建议。 */
export const SEARCH_EMPTY_TITLE_TEMPLATE = "“{{query}}”没有搜到相关内容";
export const SEARCH_EMPTY_SUBTITLE = "可以试试别的关键词，或者调整筛选条件。";

/** 底栏按键说明。 */
export const SEARCH_FOOTER_NAVIGATE_LABEL = "导航";
export const SEARCH_FOOTER_OPEN_LABEL = "打开";
export const SEARCH_FOOTER_CLOSE_LABEL = "关闭";
export const SEARCH_FOOTER_KEYS = { navigate: "↑↓", open: "Enter", close: "Esc" } as const;

/** 相对时间四档的后缀。 */
export const SEARCH_TIME_NOW = "刚刚";
export const SEARCH_TIME_MINUTES_SUFFIX = "分";
export const SEARCH_TIME_HOURS_SUFFIX = "时";
export const SEARCH_TIME_DAYS_SUFFIX = "天";

// ── 筛选页签 ──────────────────────────────────────────────────────────

/** 顶层页签：媒体类别。 */
const PRIMARY_FILTER_LABELS = {
  all: "全部",
  images: "图片",
  videos: "视频",
  text: "文本",
  audio: "音频",
  /** 「文件资产」页签与分组标题「文件」是两枚不同的键，别合并。 */
  files: "文件资产",
} as const;

export const FILTER_LABEL_ALL = PRIMARY_FILTER_LABELS.all;
export const FILTER_LABEL_IMAGES = PRIMARY_FILTER_LABELS.images;
export const FILTER_LABEL_VIDEOS = PRIMARY_FILTER_LABELS.videos;
export const FILTER_LABEL_TEXT = PRIMARY_FILTER_LABELS.text;
export const FILTER_LABEL_AUDIO = PRIMARY_FILTER_LABELS.audio;
export const FILTER_LABEL_FILES = PRIMARY_FILTER_LABELS.files;

/** 顶层只留四组，组内用下拉；组名与「全部X」是本仓自造，FILTER_LABEL_ALL 与既有「全部」一致。 */
const SCOPE_FILTER_LABELS = {
  contentGroup: "内容",
  assetsGroup: "资产",
  actionsGroup: "动作",
  allContent: "全部内容",
  allAssets: "全部资产",
  allActions: "全部动作",
  /** 「项目」页签；与「创作页」不是同一枚键。 */
  hubProjects: "项目",
  assetEntities: "素材实体",
  projectAssets: "项目资产",
  skillPackages: "技能包",
  voices: "音色",
  modelCatalog: "模型目录",
} as const;

export const FILTER_GROUP_CONTENT_LABEL = SCOPE_FILTER_LABELS.contentGroup;
export const FILTER_GROUP_ASSETS_LABEL = SCOPE_FILTER_LABELS.assetsGroup;
export const FILTER_GROUP_ACTIONS_LABEL = SCOPE_FILTER_LABELS.actionsGroup;
export const FILTER_LABEL_ALL_CONTENT = SCOPE_FILTER_LABELS.allContent;
export const FILTER_LABEL_ALL_ASSETS = SCOPE_FILTER_LABELS.allAssets;
export const FILTER_LABEL_ALL_ACTIONS = SCOPE_FILTER_LABELS.allActions;
/** 组内子筛下拉的无障碍名。 */
export const SEARCH_SCOPE_ARIA_LABEL = "筛选范围";
export const FILTER_LABEL_STARDUST_PROJECTS = SCOPE_FILTER_LABELS.hubProjects;
// 记忆那一类已撤下；其余字与各自分组标题同风格。
export const FILTER_LABEL_ASSET_ENTITIES = SCOPE_FILTER_LABELS.assetEntities;
export const FILTER_LABEL_PROJECT_ASSETS = SCOPE_FILTER_LABELS.projectAssets;
export const FILTER_LABEL_WORKFLOWS = WORKFLOW_GROUP_LABEL;
export const FILTER_LABEL_SKILL_PACKAGES = SCOPE_FILTER_LABELS.skillPackages;
export const FILTER_LABEL_VOICES = SCOPE_FILTER_LABELS.voices;
export const FILTER_LABEL_MODEL_CATALOG = SCOPE_FILTER_LABELS.modelCatalog;

// ── 唤起事件与快捷键 ──────────────────────────────────────────────────

/** 顶栏按钮派发、搜索面监听的窗口事件名。 */
export const OPEN_GLOBAL_SEARCH_EVENT = "stardust:open-global-search";

/** 唤起全局搜索的键名。判定口径：(metaKey || ctrlKey) && key === 本值（大小写敏感；
 * 按住 Shift 时 key 为大写 K，不唤起）。 */
export const SEARCH_SHORTCUT_KEY = "k";

// ── 画布聚焦 ──────────────────────────────────────────────────────────

/** 聚焦节点时的留白比例。 */
export const CANVAS_FOCUS_PADDING = 0.2;
/** 视口动画时长（毫秒）。 */
export const CANVAS_FOCUS_DURATION_MS = 400;
/** 单个节点也不放大超过 1×。 */
export const CANVAS_FOCUS_MAX_ZOOM = 1;
/** 轮询节点量好尺寸：每 50ms 一次，最多 10 次重试。 */
export const CANVAS_FOCUS_MEASURE_RETRY_INTERVAL_MS = 50;
export const CANVAS_FOCUS_MAX_MEASURE_RETRIES = 10;

/** 搜索面打开时重置到的选中下标。 */
export const INITIAL_SELECTED_INDEX = 0;

// ── 结果媒体类型判定的扩展名表 ─────────────────────────────────────────

// 四条名单按顺序列出扩展名；数组顺序即对应 Set 的插入顺序，判定与展示都依赖它。
const IMAGE_EXTENSION_NAMES: readonly string[] = [
  "png", "jpg", "jpeg", "gif", "bmp", "webp", "svg", "ico", "tiff",
];
const VIDEO_EXTENSION_NAMES: readonly string[] = [
  "mp4", "mov", "webm", "mkv", "avi", "m4v",
];
const AUDIO_EXTENSION_NAMES: readonly string[] = [
  "mp3", "wav", "m4a", "aac", "flac", "ogg",
];
const TEXT_EXTENSION_NAMES: readonly string[] = [
  "txt", "md", "markdown", "json", "csv", "tsv", "html", "css", "js", "jsx",
  "ts", "tsx", "py", "go", "rs", "java", "c", "cpp", "h", "hpp", "xml", "yaml", "yml",
];

export const IMAGE_EXTENSIONS = new Set<string>(IMAGE_EXTENSION_NAMES);
export const VIDEO_EXTENSIONS = new Set<string>(VIDEO_EXTENSION_NAMES);
export const AUDIO_EXTENSIONS = new Set<string>(AUDIO_EXTENSION_NAMES);
export const TEXT_EXTENSIONS = new Set<string>(TEXT_EXTENSION_NAMES);
