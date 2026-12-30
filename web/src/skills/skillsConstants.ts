/** L 族「技能」（B9）—— 清单式的路径常量、形状与文案。
 *
 * 路径逐条来自 `src/server/routers/skills.py` 的逐条实读（常量与装饰器一一对应）：
 *
 * | 前端这条 | 路由 | 出处（py 符号） |
 * |---|---|---|
 * | `SKILLS_API_PATH`（GET，**裸数组**） | `/api/skills` | `list_skills_route`（`SKILLS_LIST_ROUTE`） |
 * | `SKILLS_RUNTIME_API_PATH`（GET，**降级＝本地形状**） | `/api/skills/runtime` | `list_runtime_skills_route`（`SKILLS_RUNTIME_ROUTE`） |
 * | `skillsTogglePath(name)`（POST，体 `{enabled}`） | `/api/skills/{name}/toggle` | `toggle_skill_route`（`SKILLS_TOGGLE_ROUTE`） |
 * | `skillsFilesPath(name)`（GET） | `/api/skills/{name}/files` | `get_skill_files_route`（`SKILLS_FILES_ROUTE`） |
 * | `skillsFileContentPath(name, path)`（GET，`?path=`） | `/api/skills/{name}/file-content` | `get_skill_file_content_route`（`SKILLS_FILE_CONTENT_ROUTE`） |
 * | `SKILLS_RELOAD_API_PATH`（POST，体可空） | `/api/skills/reload` | `reload_skills_route`（`SKILLS_RELOAD_ROUTE`） |
 *
 * ★ **permissions 与 upload-check 两条不在此件**（记录不做 UI，两条理由都来自原判）：
 * - `POST /api/skills/permissions`（`SKILLS_PERMISSIONS_ROUTE`）＝权限面——账本「I 组 38」原句「**权限不做**」，
 *   且注释写明它是「Receive user overrides from main process」的进程间口（无人面）；
 * - `POST /api/skills/upload-check`（`SKILLS_UPLOAD_CHECK_ROUTE`）＝「**云上传那半保持死**」后只剩 name 校验
 *   （`upload_check_route` 的体校验段逐行），没有可呈现的界面语义。
 * 两条都**不建死客户端方法**（同例＝B5 复核的死构造器）。
 *
 * ## `/` 调用键的语义
 *
 * i18n 明文一句：
 * 「…Use @ to select assets or connectors, and `/` to use skills.」——`/` 就是调用键。
 * 词界＝后随空格/斜杠或行尾；本仓沿用这条约定（`skillShortcut` 产出 `/${skill.name}`）。
 *
 * ★ 本仓的落法（逐条记录在案）：调用键的宿主本该是**聊天输入框**（本仓聊天窗
 * 未建＝产品化议程 ⑨）⇒ 本仓落成：**顶栏「技能」清单浮层**（清单式，不做图形管理面——
 * I 组 38 原句）＋ **`/` 全局唤出**（焦点不在输入控件时按 `/` 开清单＝"唤出"半），
 * **"插入"半的宿主同缺** ⇒ 今日落成**每行「复制 /name」**（`/name` 可粘到任何地方，
 * 含将来的聊天窗）。
 */

// ── 三条直用路径（无路径参数）──────────────────────────────────────────

/** 技能清单（`GET`，回裸数组）。 */
export const SKILLS_API_PATH = "/api/skills";

/** 运行时技能清单（`GET`；本仓恒走本地降级、形状同上，`Skills.list_runtime_skills` 逐行）。 */
export const SKILLS_RUNTIME_API_PATH = "/api/skills/runtime";

/** 重新加载（`POST`；体可空——`unloadedSkills`/`autoUpdate` 都是条件键，`reload_skills_route` 的请求体段）。 */
export const SKILLS_RELOAD_API_PATH = "/api/skills/reload";

// ── 形状（逐条对齐 skills.py 与 skills_service.py 的实读）──────────────────

/** 清单行（`skills_service.py` 的 `Skills.list_skills` 的键序＝线上键序；可选键只在有值时出现）。 */
export interface SkillRow {
  name: string;
  summary: string;
  summaryZh: string;
  description: string;
  enabled: boolean;
  source: string;
  tools: string[];
  tags: string[];
  tagsCn: string[];
  creator: string;
  triggerWords: string[];
  guidePrompt: string;
  guidePromptEn: string;
  displayNameZh: string;
  version: string;
  /** 目录 mtime（毫秒）。 */
  updatedAt: number;
  coverUrl?: string;
  authorCn?: string;
}

/** `POST …/{name}/toggle` 的 200 体（`{ok, skill, userOverrides, restartRequired}`）。
 *
 * ★ P-308：`restartRequired` 是后端如实给的重启信号——opencode 的 `Skill.state` /
 * `Config.state` 是实例级缓存，`skills.paths` 只在实例初始化时读，进程内没有可靠
 * 热重载。回执不许只给 `ok` 让用户以为已经生效。 */
export interface SkillToggleResult {
  ok: boolean;
  skill: SkillRow;
  userOverrides: Record<string, unknown>;
  restartRequired: boolean;
}

/** 文件树一项（`skills_service.py` 的 `build_file_tree`：目录在前的递归树）。 */
export interface SkillTreeEntry {
  name: string;
  path: string;
  isDirectory: boolean;
  size?: number;
  children?: SkillTreeEntry[];
}

/** `GET …/{name}/files` 的 200 体。 */
export interface SkillFilesResult {
  skillName: string;
  skillPath: string;
  tree: SkillTreeEntry[];
}

/** `GET …/{name}/file-content` 的 200 体（超大＝`content:""`＋`tooLarge:true`，`read_skill_file_content` 的超大分支）。 */
export interface SkillFileContent {
  content: string;
  mimeType: string;
  tooLarge?: boolean;
}

// ── `/` 调用键 ─────────────────────────────────────────────────────────

/** 调用键（照那句 i18n；控者定：`/`）。 */
export const SKILLS_SLASH_KEY = "/";

/** 一条技能的快捷键文本（`/${skill.name}`）。 */
export function skillShortcut(name: string): string {
  return `${SKILLS_SLASH_KEY}${name}`;
}

// ── 文案（本仓自造为主；能对上语言词表的逐条标注）────────────────────────

/** 面板标题（**本仓加法**：入口形态是清单浮层）。 */
export const SKILLS_PANEL_TITLE = "技能";
export const SKILLS_PANEL_SUBTITLE = "清单式：有什么 · 能干什么 · 快捷键（agent 按需加载）";

export const SKILLS_VIEW_ALL_LABEL = "全部";
export const SKILLS_VIEW_RUNTIME_LABEL = "运行时";
/** 运行时视图的口径句（服务端降级＝与全部同形，`Skills.list_runtime_skills` 逐行）。 */
export const SKILLS_RUNTIME_NOTE =
  "运行时视图：我方无 OpenCode 运行时 ⇒ 服务端恒走本地降级（与「全部」同形——已登记）";

// ── ★ 收窄（e1 定案）：用户页面不摆开发面 ────────────────────────
//
// 原 `SKILLS_LOAD_NOTE`（"三处技能目录 + SKILL.md + skill-permissions.json + 只加载 allow"）
// 与 `SKILLS_EMPTY_HINT`（"技能包目录：三处目录名"）**已删**——技能页只回答"你的 agent 会
// 什么"，**目录／环境变量／JSON 属开发面**，不上用户页面（面板的 `skills-load-note` 一并撤掉）。
// **别把它们加回来**；真值与加载机制在 `canvas/skills_service.py` 的 `all_skills_dirs()`／
// `read_skill_entry`／`is_skill_enabled`（开发面自取）。

/** 开关回话里的生效时机（P-308）。opencode 1.18.18 把 `Skill.state` / `Config.state`
 * 做成了实例级缓存，`skills.paths` 只在实例初始化时读——**没有热重载**。产品里没有单独的「重启 Agent」
 * 通道（opencode 是桌面壳的子进程），所以如实说「重启应用后生效」（Agent 随应用重启），
 * 不画假的即时生效。 */
export const SKILLS_TOGGLE_EFFECT_NOTE = "重启应用后生效";

export const SKILLS_SEARCH_PLACEHOLDER = "搜索技能（输入 / 按快捷键过滤）";
export const SKILLS_RELOAD_LABEL = "重新加载";
export const SKILLS_RELOAD_DONE_NOTICE = "已重新加载技能清单";
export const SKILLS_FILES_LABEL = "文件";
export const SKILLS_FILES_LOADING = "正在读技能文件…";
export const SKILLS_FILE_LOADING = "正在读文件…";
export const SKILLS_FILE_TOO_LARGE = "文件过大，未读取";
export const SKILLS_COPY_SHORTCUT_LABEL = "复制调用键";
export const SKILLS_ENABLED_LABEL = "已启用";
export const SKILLS_DISABLED_LABEL = "已停用";

// ── 入口（P-308：从 agent 对话框进技能）──────────────────────────────────
//
// 「页面放在 agent 对话框」；本组件是**入口件**（钮＋弹层），
// 挂载点在 `web/src/chat/AgentChatSidebar.tsx` 的输入区（该件本仓禁改）。

/** 入口钮文案（与弹层标题同词——同一动作同一个词）。 */
export const SKILLS_ENTRY_LABEL = "技能";
export const SKILLS_ENTRY_DIALOG_TITLE = "技能";
export const SKILLS_ENTRY_CLOSE_LABEL = "关闭技能面板";

/** 弹层口径句（第二遍反默认：一句白话，不叠「·」元信息串、不写 eyebrow）。
 * ★ 收窄：不再写 `skill-permissions.json`（JSON 属开发面）。 */
export const SKILLS_ENTRY_DIALOG_DESCRIPTION =
  "技能由 agent 侧提供；面板里的开关在重启应用后生效。";

// ── 筛到零条那一行（**不是**"零技能"空态）──────────────────────────────────

/** 搜索/筛选**筛到零条**时面板里那一行。**"零技能"空态不归面板**——那是页面
 * `shell/pages/SkillsPage.tsx` 的说明卡（消除重复空态）。
 * 这条也不带目录/环境变量/文件名（同一条收窄）。 */
export const SKILLS_NO_MATCH_NOTE = "没有匹配的技能";

export function skillsToggleNotice(
  name: string,
  enabled: boolean,
  restartRequired: boolean = true,
): string {
  // Why 带生效时机：只回「已切换」会让用户以为 agent 已经加载了（P-308 的假动作
  // 一半就在这句话里）。后端说 `restartRequired` 就如实说「重启应用后生效」；
  // 只有后端明确说不用重启时才省略后半句（当前实现恒为 true）。
  const state = enabled ? SKILLS_ENABLED_LABEL : SKILLS_DISABLED_LABEL;
  const timing = restartRequired ? `（${SKILLS_TOGGLE_EFFECT_NOTE}）` : "";
  return `已切换 · ${name} → ${state}${timing}`;
}
export function skillsCopiedNotice(name: string): string {
  return `已复制 ${skillShortcut(name)}`;
}

// ── 统计（后续增；同日迁入，内容同 SkillsPanel.tsx）──────────
//
// ★ 来源记录（原面板内记录注的迁写）：那次派发把允许改动的文件限死在
//   三件面板件（本文件当时不在允许清单里），故这一族当日先就地常量化在 `SkillsPanel.tsx`
//   （原记录注：照工程规范 #1 禁魔法字符串，仍用具名常量 ⇒ 记录为待迁）；本次兑现搬家——
//   常量名／值／逐条注释（含 Why 与坐标出处）未动。

/** 三块的键 —— 顺序即上屏顺序。出处＝`research-list.zh-CN.md:73` 后半（见面板件文件头注）。 */
export const SKILLS_STAT_KEYS = ["total", "enabled", "disabled"] as const;

export type SkillsStatKey = (typeof SKILLS_STAT_KEYS)[number];

/** 三块的题 —— **全借本仓既有常量**，不新造词（上面那三个常量 `SKILLS_PANEL_TITLE`／
 * `SKILLS_ENABLED_LABEL`／`SKILLS_DISABLED_LABEL`；★ 死挂载清理顺带改：之前按行号引的三处常量
 * 已因删行位移失效 ⇒ 按 `CLAUDE.md` 第 5.1 节只留符号名）。 */
export const SKILLS_STAT_TITLES: Readonly<Record<SkillsStatKey, string>> = {
  total: SKILLS_PANEL_TITLE,
  enabled: SKILLS_ENABLED_LABEL,
  disabled: SKILLS_DISABLED_LABEL,
};

/** 数一数（**当前清单全量**；口径见面板件文件头注。空表＝三个真 0，不是"没读到"）。 */
export function countSkills(rows: readonly SkillRow[]): Record<SkillsStatKey, number> {
  const enabled = rows.filter((skill) => skill.enabled).length;
  return { total: rows.length, enabled, disabled: rows.length - enabled };
}
