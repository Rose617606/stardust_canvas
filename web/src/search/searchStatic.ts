/** 搜索面板里「快捷操作」一类的静态条目：操作、Skill、Plugin、帮助四个分类，共 16 条。
 *
 * 这一份只在前端使用，不发起任何请求。条目顺序就是得分相同时的展示顺序——改序即改界面。
 * 标题、副标题与关键词共同参与打分；每条都必须带非空关键词，否则只剩标题能撞上，
 * 等于半个入口。
 *
 * 收录门槛只有一条：动作必须有真实落点，点下去无处可去的不摆。动作共四型，见
 * `StaticResultAction`：跳路由、开偏好节、去项目页、把词回填输入框。没有收进来的
 * 候选动作与原因记在文件末尾。
 */

/** 路由动作的目标标识；由动作层翻译成具体页面或面板。取值属于公开契约。 */
export type StaticRouteTarget =
  | "asset-center"
  /** 素材库的「项目资产」页签。 */
  | "asset-center-project-assets"
  /** 素材库的「音色」页签。 */
  | "asset-center-voices"
  | "skills"
  | "skills-community"
  | "skills-plugins"
  | "skills-mine-skills"
  | "skills-mine-plugins"
  | "workflows"
  /** 顶栏「支持」菜单里的更新日志面板（不是独立页面）。 */
  | "changelog"
  /** 顶栏「支持」菜单里的使用说明面板（不是独立页面）。 */
  | "help";

/** 偏好页的节；当前只有 general 一节。 */
export type StaticSettingsSection = "general";

/**
 * 一条静态结果的动作，共四型：
 *
 * - `route`：导航到某个页面或面板；
 * - `settings`：打开偏好页的指定节；
 * - `new-project`：去项目页（新建入口在那里）；
 * - `query`：把词回填到搜索框重新搜索，面板保持打开（由搜索框自行处理）。
 */
export type StaticResultAction =
  | { readonly type: "route"; readonly target: StaticRouteTarget }
  | { readonly type: "settings"; readonly section: StaticSettingsSection }
  | { readonly type: "new-project" }
  | { readonly type: "query"; readonly query: string };

export interface StaticSearchEntry {
  /** `<分类>:<名>` 形态，兼作搜索结果 id。 */
  readonly id: string;
  readonly category: "command" | "skill" | "plugin" | "help";
  readonly title: string;
  readonly subtitle: string;
  readonly keywords: readonly string[];
  readonly action: StaticResultAction;
  /** 推荐项：空查询的首屏会展示，命中时额外加分。 */
  readonly preferred?: true;
}

// ── 构造辅助 ──────────────────────────────────────────────────────────

/** 条目草稿：除分类外与 `StaticSearchEntry` 同形；分类由所属分组统一补上。 */
type StaticEntryDraft = Omit<StaticSearchEntry, "category">;

/**
 * 给一组草稿补上同一个分类。
 * 分类只写一次：逐条手写分类迟早会漏，而漏掉的那条会静默落进错误分组。
 * 字段按 `StaticSearchEntry` 的声明次序逐个写出，不整对象展开——条目对外可见的
 * 序列化形状因此保持稳定。
 */
function entriesOf(
  category: StaticSearchEntry["category"],
  drafts: readonly StaticEntryDraft[],
): readonly StaticSearchEntry[] {
  return drafts.map(({ id, title, subtitle, keywords, action, preferred }) => ({
    id,
    category,
    title,
    subtitle,
    keywords,
    action,
    ...(preferred === undefined ? {} : { preferred }),
  }));
}

function routeTo(target: StaticRouteTarget): StaticResultAction {
  return { type: "route", target };
}

function settingsAt(section: StaticSettingsSection): StaticResultAction {
  return { type: "settings", section };
}

/** 把词回填搜索框重搜。 */
function requery(text: string): StaticResultAction {
  return { type: "query", query: text };
}

/** `new-project` 不带载荷，全表也只有一条用它。 */
const NEW_PROJECT_ACTION: StaticResultAction = { type: "new-project" };

// ── 数据：按分类分组成四个数组，导出时按序拼接 ───────────────────────

const COMMAND_ENTRIES: readonly StaticSearchEntry[] = entriesOf("command", [
  {
    id: "command:new-project",
    title: "开始创作",
    subtitle: "开始创作。",
    keywords: ["new", "create", "project", "workspace", "新建", "创建", "项目", "工作区"],
    action: NEW_PROJECT_ACTION,
    preferred: true,
  },
  {
    id: "command:settings",
    title: "打开设置",
    subtitle: "管理外观、账户、环境和应用设置。",
    keywords: ["setting", "settings", "preference", "theme", "language", "设置", "偏好", "主题", "语言"],
    action: settingsAt("general"),
    preferred: true,
  },
  {
    id: "command:asset-center",
    title: "打开主体素材库",
    subtitle: "浏览多个创作页中可复用的资产。",
    keywords: ["asset", "assets", "resource", "material", "素材", "资产", "资源"],
    action: routeTo("asset-center"),
  },
]);

const SKILL_ENTRIES: readonly StaticSearchEntry[] = entriesOf("skill", [
  {
    id: "skill:open",
    title: "打开 Skill",
    subtitle: "浏览、启用和管理可复用 Skill。",
    keywords: ["skill", "skills", "ability", "tool", "template", "模板", "模版", "技能", "能力"],
    action: routeTo("skills-community"),
    preferred: true,
  },
  {
    id: "skill:mine",
    title: "管理我的 Skill",
    subtitle: "查看已安装和已启用的 Skill。",
    keywords: ["my skill", "installed skill", "enabled skill", "我的技能", "已启用技能", "已安装技能"],
    action: routeTo("skills-mine-skills"),
  },
]);

const PLUGIN_ENTRIES: readonly StaticSearchEntry[] = entriesOf("plugin", [
  {
    id: "plugin:mine",
    title: "管理已安装 Plugin",
    subtitle: "查看本地和已安装的 Plugin。",
    keywords: ["my plugin", "installed plugin", "plugin manager", "我的插件", "已安装插件", "插件管理"],
    action: routeTo("skills-mine-plugins"),
  },
]);

const HELP_ENTRIES: readonly StaticSearchEntry[] = entriesOf("help", [
  {
    id: "help:shortcuts",
    title: "快捷键",
    subtitle: "查看全局搜索、画布操作等常用快捷键。",
    keywords: ["shortcut", "hotkey", "keyboard", "help", "快捷键", "热键", "帮助"],
    action: routeTo("help"),
    preferred: true,
  },
  {
    id: "help:create-skill",
    title: "如何创建 Skill",
    subtitle: "Skill 是模板背后的可复用能力层。",
    keywords: ["how", "help", "create skill", "template", "skill", "怎么用", "帮助", "创建技能", "模板"],
    action: routeTo("skills-community"),
  },
  {
    id: "help:install-plugin",
    title: "如何安装 Plugin",
    subtitle: "Plugin 位于 Skill 与插件页面中。",
    keywords: ["how", "help", "install plugin", "plugin", "怎么用", "帮助", "安装插件", "插件"],
    action: routeTo("skills-plugins"),
  },
  {
    id: "help:session-history",
    title: "找回 Session 历史",
    subtitle: "使用创作页历史找回已收起或历史 Session。",
    keywords: ["history", "session", "chat", "recover", "find back", "历史", "找回", "会话", "对话"],
    action: requery("session history"),
  },
  {
    id: "help:templates",
    title: "模板对应 Skill 和 Plugin",
    subtitle: "搜索 Skill、Plugin 和示例工作流，而不是单独的模板中心。",
    keywords: ["template", "templates", "skill", "plugin", "workflow", "模板", "模版", "技能", "插件"],
    action: routeTo("skills-community"),
  },
  {
    id: "help:model",
    title: "模型选择帮助",
    subtitle: "模型选择在聊天输入区的模型选择器里完成。",
    keywords: ["model", "image model", "video model", "audio model", "模型", "图片模型", "视频模型", "音频模型"],
    action: requery("model"),
  },
  {
    id: "help:agent-mode",
    title: "Agent 模式帮助",
    subtitle: "Agent 模式在聊天输入区的运行模式选择器里切换。",
    keywords: ["agent", "mode", "auto", "approval", "模式", "自动", "审批"],
    action: requery("agent mode"),
  },
  {
    id: "help:export",
    title: "导出和下载帮助",
    subtitle: "下载类搜索会在当前上下文支持时映射到导出操作。",
    keywords: ["download", "export", "pdf", "markdown", "导出", "下载"],
    action: requery("export"),
  },
  {
    id: "help:share",
    title: "分享与协作帮助",
    subtitle: "只有当前上下文支持分享时，才会展示可直接执行的分享操作。",
    keywords: ["share", "invite", "collaboration", "permission", "分享", "邀请", "协作", "权限"],
    action: requery("settings"),
  },
  {
    id: "help:changelog",
    title: "打开更新日志",
    subtitle: "查看最新产品更新内容。",
    keywords: ["changelog", "release note", "update", "更新日志", "版本", "更新"],
    action: routeTo("changelog"),
  },
]);

/**
 * 静态清单本体。拼接次序＝同分时的展示序；条目的 id、文案、关键词与动作都是契约。
 */
export const STATIC_RESULTS: readonly StaticSearchEntry[] = [
  ...COMMAND_ENTRIES,
  ...SKILL_ENTRIES,
  ...PLUGIN_ENTRIES,
  ...HELP_ENTRIES,
];

// 没有收录的候选动作（都缺真实落点，所以不摆）：
// - 新建会话：本仓没有会话/对话面；
// - 打开项目文件夹：项目按名字创建，没有"选文件夹开页"的入口；
// - 记忆设置：记忆由 agent 自治，偏好页没有记忆节；
// - Plugin 市场：本仓没有插件市场宿主，推荐项更不能指向它。
//
// 另有两条落点形态值得记住：`skills-*` 四个 target 在本仓落到同一个技能包页
// （文案与关键词仍各自独立）；`help` 与 `changelog` 落到顶栏「支持」里的面板，不是独立页。
