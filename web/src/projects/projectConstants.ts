/** 项目库共享值表：后端端点与请求体键、项目名清洗、列表回体类型、排序档与界面文案。
 *
 * 这是项目库页面与 API 客户端共用的唯一取值来源；改名或改值会同时改变
 * 发出去的请求和屏幕上的文字。
 */

// ── 端点与请求体键 ─────────────────────────────────────────────────────

/** 项目集合端点：GET 取列表，POST 新建。 */
export const PROJECTS_API_PATH = "/api/projects";

/** 切换当前项目（同进程内换工作区）。 */
export const PROJECTS_SWITCH_API_PATH = "/api/projects/switch";

/** 新建项目请求体里的名字键。 */
export const PROJECT_CREATE_NAME_KEY = "name";

/** 切换项目请求体里的目录键。 */
export const PROJECT_SWITCH_DIR_KEY = "dir";

// ── 项目名：上限与按码点截断 ────────────────────────────────────────────

/** 新建项目输入框的 maxLength，也是项目名允许的码点上限。 */
export const PROJECT_NAME_INPUT_MAX_CHARS = 50;

/** 把对话框里输入的项目名清洗成可提交的形态：先 trim，再按**码点**收窄到
 *  `maxChars`（默认 50）。
 *
 * Why 按码点而非 `String.prototype.slice`：JS 字符串的 `length` 数的是 UTF-16
 * 码元，一个补充平面字符（如 emoji）占两个码元，直接按码元切会劈出半个字符。
 * 这里逐码点写入缓冲区、数量到上限即停，最后 join 并再 trim 一次；空串与
 * 纯空白输入都自然得到空串。
 */
export function truncateProjectName(
  name: string,
  maxChars: number = PROJECT_NAME_INPUT_MAX_CHARS,
): string {
  const trimmed = (name ?? "").trim();
  const limit = Math.trunc(maxChars);
  const kept: string[] = [];
  for (const character of trimmed) {
    if (kept.length >= limit) break;
    kept.push(character);
  }
  return kept.join("").trim();
}

// ── 回体形状 ────────────────────────────────────────────────────────────

/** `GET /api/projects` 回体里 `projects[]` 的一行。 */
export interface ProjectRow {
  name: string;
  /** 绝对路径；切画布时要拿它定位。 */
  dir: string;
  canvasPath: string;
  isCurrent: boolean;
  /** 该行是否代表项目根自己；缺省按普通项目对待，非布尔坏值一律 false。 */
  isRoot?: boolean;
  /** 最近更新时间（毫秒）；读不出来为 0。 */
  updatedAt: number;
  /** 创建时间（毫秒整数）；读不出来为 0（存量项目自然排在末尾，前端不做特判）。 */
  createdAt: number;
}

/** 列表回体。 */
export interface ProjectsListResult {
  root: string;
  current: string;
  projects: ProjectRow[];
}

/** 切换回体。 */
export interface ProjectSwitchResult {
  ok: boolean;
  /** 是否真的换了工作区（切到当前那一格时为 false）。 */
  changed: boolean;
  dir: string;
  name: string;
  previousDir?: string;
}

// ── 最近更新时间的上屏格式 ──────────────────────────────────────────────

/** `updatedAt`（毫秒）→ 本地时区的 `YYYY-MM-DD HH:mm`；值不可用（非有限数或
 *  ≤ 0）时回 null。
 *
 * Why 手写格式化而不用 `toLocaleString()`：后者输出随机器 locale 变化，
 * 同一份数据可能显示成「2026/11/2 下午7:45」，卡片文本与视觉基线都会漂。
 * 固定形态后同屏所有卡片一致，也便于断言。
 *
 * Why ≤ 0 回 null：存量项目边车读不出时间时后端兜底 0；把 0 画成 1970-01-01
 * 等于把「不知道」伪装成「很久以前」，所以整行不画。
 */
export function formatProjectUpdatedAt(updatedAtMs: number): string | null {
  if (!Number.isFinite(updatedAtMs) || updatedAtMs <= 0) return null;
  const at = new Date(updatedAtMs);
  const twoDigits = (value: number): string => `${value}`.padStart(2, "0");
  const datePart = [at.getFullYear(), at.getMonth() + 1, at.getDate()]
    .map(twoDigits)
    .join("-");
  const timePart = [at.getHours(), at.getMinutes()].map(twoDigits).join(":");
  return `${datePart} ${timePart}`;
}

// ── 排序档 ──────────────────────────────────────────────────────────────

/** 三个排序档：`updated` 沿用后端给出的顺序；`created` 由前端按 `createdAt`
 *  降序重排；`name` 由前端按名字重排。 */
export const PROJECTS_SORT_MODES = ["updated", "created", "name"] as const;

export type ProjectsSortMode = (typeof PROJECTS_SORT_MODES)[number];

/** 默认档＝最近更新，与后端默认序同档；前端此时不重排，避免两套判据。 */
export const PROJECTS_SORT_DEFAULT: ProjectsSortMode = "updated";

/** 排序控件的无障碍名。 */
export const PROJECTS_SORT_LABEL = "排列顺序";

/** 三个档位的中文名。 */
export const PROJECTS_SORT_LABELS: Readonly<Record<ProjectsSortMode, string>> = {
  updated: "最近更新",
  created: "最近创建",
  name: "字母顺序",
};

/** 按名排序的 locale：固定 zh-Hans-CN，中文按拼音、ASCII 名按字典序，
 *  各机器结果一致。调用点另传 `{ numeric: true }` 让「第2期」排在
 *  「第10期」前面；本常量不跟随系统默认 locale。 */
export const PROJECTS_NAME_SORT_LOCALE = "zh-Hans-CN";

/** 封面位没有图时的兜底词；与素材库共用同一句，不在同页造两种说法。 */
export const PROJECTS_COVER_MISSING_LABEL = "无预览";

/** 卡片网格的列宽下限；与素材库网格同一档，并排时不致一格宽一格窄。 */
export const PROJECTS_GRID_TEMPLATE_COLUMNS = "repeat(auto-fill, minmax(200px, 1fr))";

// ── 项目库界面文案 ──────────────────────────────────────────────────────

/** 侧栏入口名。 */
export const PROJECTS_ENTRY_LABEL = "项目库";

/** 空列表标题。 */
export const PROJECTS_EMPTY_TITLE = "暂无本地项目";

/** 空列表说明。 */
export const PROJECTS_EMPTY_DESCRIPTION = "建一个项目，把作品整理起来。";

/** 列表页上的「新建项目」触发按钮。 */
export const PROJECTS_CREATE_TRIGGER_LABEL = "新建项目";

/** 创建对话框标题。 */
export const PROJECTS_CREATE_TITLE = "新建本地项目";

/** 创建对话框说明。 */
export const PROJECTS_CREATE_DESCRIPTION =
  "本地项目用来整理设备上的创作页面：可以按作品、主题或任务分组，把相关页面放进去，统一浏览和管理项目里的页面与资产（项目内容不会自动共享给其他设备或其他用户）";

/** 创建对话框的名字字段标签。 */
export const PROJECTS_CREATE_NAME_LABEL = "项目名称";

/** 创建对话框的名字占位示例。 */
export const PROJECTS_CREATE_NAME_PLACEHOLDER = "比如：MiniMax 产品宣传片";

/** 创建对话框的提交按钮。 */
export const PROJECTS_CREATE_SUBMIT_LABEL = "创建项目";

/** 创建请求在途时的提交按钮文案。 */
export const PROJECTS_CREATING_LABEL = "创建中…";

/** 列表里标出当前所在项目的徽标。 */
export const PROJECTS_CURRENT_BADGE_LABEL = "当前";

/** 卡片上「最近更新」一行的前缀。 */
export const PROJECTS_UPDATED_LABEL = "最近更新";

/** 打开项目的按钮。 */
export const PROJECTS_OPEN_LABEL = "打开";

/** 取消按钮。 */
export const PROJECTS_CANCEL_LABEL = "取消";

/** 刷新按钮。 */
export const PROJECTS_REFRESH_LABEL = "刷新";

/** 失败后重试按钮。 */
export const PROJECTS_RETRY_LABEL = "重试";

/** 搜索框占位词。 */
export const PROJECTS_SEARCH_PLACEHOLDER = "搜索项目";

/** 搜索无匹配时的提示。 */
export const PROJECTS_SEARCH_EMPTY_LABEL = "没有匹配的项目";

/** 项目根那一行的前缀。 */
export const PROJECTS_ROOT_LABEL = "项目根";

/** 项目根自身画布的显示名。
 *
 * Why 单独起名：根画布在回体里同样是一行 `ProjectRow`，其 `name` 只是项目根
 * 目录的 basename——直接拿来当项目名会是假名字。
 */
export const PROJECTS_ROOT_CANVAS_LABEL = "根画布";

/** 从子项目回到根画布的按钮。 */
export const PROJECTS_BACK_TO_ROOT_LABEL = "回到根画布";

/** 列表加载中的提示。 */
export const PROJECTS_LOADING_LABEL = "加载中...";

/** 创建成功的结果行前缀。 */
export const PROJECTS_CREATED_NOTICE_PREFIX = "已创建：";

/** 切换成功的结果行前缀。 */
export const PROJECTS_SWITCHED_NOTICE_PREFIX = "已切换到：";

/** 目标已是当前项目时的结果行前缀。 */
export const PROJECTS_ALREADY_NOTICE_PREFIX = "已在：";
