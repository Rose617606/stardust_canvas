/** 壳的九个页 —— **唯一事实来源**（侧边栏、路由兜底、页壳三处都读这里）。
 *
 * 为什么单独一张表：页名与分组是**本仓自定**（方案第四节）。三处各自写一份字符串，迟早对不上。
 *
 * 出处：《应用外壳-多页结构方案》 第四节「页面清单（8 页 · 分 3 组）」。
 * ★ 这张表**只管"有哪些页"**，不管"每页长什么样"（那是各页自己的事）。
 *
 * ★ **第九页「首页」**（本表由八页变九页）：改判「首页 可以做」
 * （早先的"不做"作废；形状＝"**薄**——导航＋最近入口，不搞门户"）。
 * **落法**＝侧栏「干活」组**首项**；**默认落地页仍是工作台**（`DEFAULT_SHELL_PAGE_ID` 未动 ——
 * 理由与"要改的话怎么改"写在 `shell/pages/HomePage.tsx` 头注「首页挂哪儿」那一节）。
 */

import {
  Clapperboard,
  Cpu,
  CreditCard,
  FolderOpen,
  House,
  Images,
  LogIn,
  Package,
  Settings,
  Shapes,
  UserRound,
  Workflow,
  type LucideIcon,
} from "lucide-react";

/** 九个页的 id —— **同时是 hash 里的那一段**（`#/workspace`），改动即改 URL。 */
export type ShellPageId =
  | "home"
  | "workspace"
  | "assets"
  | "outputs"
  | "workflows"
  | "models"
  | "skills"
  | "projects"
  | "preferences";

/** 三个组的 id（区头）。分组是本仓侧边栏最一眼可辨的结构。 */
export type ShellGroupId = "work" | "resource" | "archive";

export type ShellPage = {
  readonly id: ShellPageId;
  readonly label: string;
  readonly icon: LucideIcon;
};

export type ShellGroup = {
  readonly id: ShellGroupId;
  readonly label: string;
  readonly pages: readonly ShellPage[];
};

/** 工作流页的显示名（改名；用户最终叫法待确认——只改这一处，导航/页头/搜索/帮助都读它）。 */
export const WORKFLOWS_PAGE_LABEL = "工作流";

export const SHELL_GROUPS: readonly ShellGroup[] = [
  {
    id: "work",
    label: "干活",
    pages: [
      // 首页＝入口层：**放在首位**——它是"从这里进各页"的那一页，排在干活组的头上。
      { id: "home", label: "首页", icon: House },
      // 工作台＝画布本体，本页的页头最薄（方案第五节：只放页面名，不带工具条）。
      { id: "workspace", label: "工作台", icon: Shapes },
      // ★ P-303 v3：页名「素材库」→「**资产**」——
      //   「素材库 就改为资产 就好」（不造新词）；hash id `assets` 与路由不受影响。
      { id: "assets", label: "资产", icon: Images },
      { id: "outputs", label: "成片台", icon: Clapperboard },
    ],
  },
  {
    id: "resource",
    label: "资源",
    pages: [
      { id: "workflows", label: WORKFLOWS_PAGE_LABEL, icon: Workflow },
      { id: "models", label: "模型台", icon: Cpu },
      { id: "skills", label: "技能包", icon: Package },
    ],
  },
  {
    id: "archive",
    label: "归档",
    pages: [
      { id: "projects", label: "项目", icon: FolderOpen },
      { id: "preferences", label: "偏好", icon: Settings },
    ],
  },
];

/** 九页按侧边栏从上到下的顺序摊平。 */
export const SHELL_PAGES: readonly ShellPage[] = SHELL_GROUPS.flatMap(
  (group) => group.pages,
);

/** 落地页 = 工作台（方案第四节：画布本体是默认落地页）。 */
export const DEFAULT_SHELL_PAGE_ID: ShellPageId = "workspace";

/** 按 id 找页；**找不到返回 `undefined`** —— 兜底由路由那层决定，本表不替它拍板。 */
export function findShellPage(id: string): ShellPage | undefined {
  return SHELL_PAGES.find((page) => page.id === id);
}

// ── 隐藏页（授权三页）──────────────────────────────────────────
//
// ★ **只进路由，不进侧栏**：登录／我的账号／订阅三页是账号面，不是导航面。
//   它们**不放进 `SHELL_PAGES`**（那张表是侧栏契约，长度＝9 的既有断言一个字不改），
//   也不进 `SHELL_GROUPS`／首页入口表。
// ★ **为什么另开一张表**：`findShellPage` 的语义是"找侧栏页"——让隐藏页混进去，
//   侧栏、首页入口表、搜索映射会一起把账号页当成普通页；另开表让"导航面"与
//   "路由面"各自可数。

/** 隐藏页的 id —— **同时是 hash 里的那一段**，但不进侧栏。 */
export type HiddenShellPageId = "login" | "account" | "subscription";

export type HiddenShellPage = {
  readonly id: HiddenShellPageId;
  readonly label: string;
  readonly icon: LucideIcon;
};

/** 路由面 id＝侧栏九页 ＋ 隐藏三页。`useHashRoute`／页壳只认这个并集。 */
export type ShellRoutePageId = ShellPageId | HiddenShellPageId;

export const SHELL_HIDDEN_PAGES: readonly HiddenShellPage[] = [
  // 页名出处：`login`＝`sidebar.login` 的「登录」（一带；入口文案用
  // 「登录 / 注册」，由入口件自己持）；`account`＝既定的「我的账号」；
  // `subscription`＝`userMenu.manageSubscription` 的「订阅」。
  { id: "login", label: "登录", icon: LogIn },
  { id: "account", label: "我的账号", icon: UserRound },
  { id: "subscription", label: "订阅", icon: CreditCard },
];

/** 按 id 找隐藏页；找不到＝`undefined`。 */
export function findHiddenShellPage(id: string): HiddenShellPage | undefined {
  return SHELL_HIDDEN_PAGES.find((page) => page.id === id);
}

/** 类型守卫：这个路由 id 是不是隐藏页（`ShellContent`／`AppShell` 用它分流）。 */
export function isHiddenShellPageId(id: ShellRoutePageId): id is HiddenShellPageId {
  return findHiddenShellPage(id) !== undefined;
}
