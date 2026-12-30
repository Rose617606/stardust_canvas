/** 极简 hash 路由 —— 八页够用，**零新依赖**。
 *
 * ## 为什么是 hash
 * 产品最终跑在 **Electron** 里（`file://` 装载）。`history.pushState` 那条路在
 * `file://` 下刷新即 404，而 hash 不吃服务器路由。**这条不是本仓偏好，是打包形态定的。**
 *
 * ## 为什么自研而不是引路由库
 * 全仓零路由依赖；八页没有嵌套、守卫、loader、数据预取。引一个库进来——
 * `package.json` 是**打包面**的一部分（账 119 的 Nuitka 试验就在核这个）——换不来什么。
 *
 * ## 兜底口径（★ 别改）
 * **认不出的 hash 一律回默认页**，不白屏、不抛。用户手打错、旧书签、别人贴的链接
 * 都会走到这一格；这一格的行为就是"当没写"。
 *
 * ## 第二段（路径参数）—— 早先为**项目详情**那一级开的口
 *
 * 形态＝`#/projects/<encodeURIComponent(项目目录)>`。**只有项目页吃参数**
 * （白名单 `SHELL_PARAM_PAGE_IDS`）：别的页出现第二段仍按老口径"当没写"——
 * 给不存在的第二级开门＝把兜底口径打开一个洞。
 * 解码失败、空参数、第三段一律当没写（不抛：地址栏是**外部输入**）。
 */

import { useCallback, useEffect, useState } from "react";

import {
  DEFAULT_SHELL_PAGE_ID,
  findHiddenShellPage,
  findShellPage,
  type ShellRoutePageId,
} from "./shellConstants";

export const SHELL_HASH_PREFIX = "#/";

/** 吃第二段（路径参数）的页 —— **只有项目页有第二级**（详情页＝那一格的详情）。
 * 加页＝在这里加，并在那一页自己的路由分支里认这个参数。 */
export const SHELL_PARAM_PAGE_IDS: ReadonlySet<ShellRoutePageId> = new Set<ShellRoutePageId>([
  "projects",
]);

/** 一段 hash ⇒ 拆开的段（去 `#`、去前导 `/`；**空段不滤**——`#/a/` 那种多出来的
 * 斜杠按旧口径"当没写"，滤掉它＝把八页的契约偷偷放宽）。 */
function hashSegments(hash: string): string[] {
  const trimmed = hash.trim();
  if (!trimmed) return [];
  const withoutHash = trimmed.startsWith("#") ? trimmed.slice(1) : trimmed;
  return withoutHash
    .replace(/^\/+/, "")
    .split("/")
    .map((segment) => segment.trim());
}

/** 第二段 ⇒ 参数值。**坏编码／空白 ⇒ `null`＝"当没写"**（地址栏是外部输入，
 * `decodeURIComponent` 对半截转义串会抛 `URIError`——不许让它穿出去白屏）。 */
function decodeShellParam(segment: string): string | null {
  let decoded: string;
  try {
    decoded = decodeURIComponent(segment);
  } catch {
    return null;
  }
  return decoded.trim() === "" ? null : decoded;
}

/** 路由（页 id ＋ 第二段参数）。 */
export type ShellRoute = {
  /** 侧栏页**或**隐藏页（登录／我的账号／订阅）。 */
  readonly pageId: ShellRoutePageId;
  /** 第二段（已解码）；没有／认不出＝`null`。 */
  readonly param: string | null;
};

/** hash ⇒ 路由。认不出的一律回默认页（见文件头「兜底口径」）。
 *
 * ★ 查找顺序：**先九页、再隐藏页**——`findShellPage` 的语义保持"只找侧栏页"，
 *   隐藏页走自己的表（见 `shellConstants.SHELL_HIDDEN_PAGES`）。隐藏页不吃第二段
 *   （白名单 `SHELL_PARAM_PAGE_IDS` 里只有 projects）。
 */
export function readShellRouteFromHash(hash: string): ShellRoute {
  const [first, ...rest] = hashSegments(hash);
  if (!first) {
    return { pageId: DEFAULT_SHELL_PAGE_ID, param: null };
  }
  const page = findShellPage(first.toLowerCase()) ?? findHiddenShellPage(first.toLowerCase());
  if (!page) {
    return { pageId: DEFAULT_SHELL_PAGE_ID, param: null };
  }
  if (rest.length === 0) {
    return { pageId: page.id, param: null };
  }
  // 第三段、空参数（`#/projects/`）、非白名单页、坏参数 ⇒ 当没写
  // （老口径：多段路径不在八页模型里）。
  if (rest.length > 1 || rest[0] === "" || !SHELL_PARAM_PAGE_IDS.has(page.id)) {
    return { pageId: DEFAULT_SHELL_PAGE_ID, param: null };
  }
  const param = decodeShellParam(rest[0]);
  return param === null ? { pageId: DEFAULT_SHELL_PAGE_ID, param: null } : { pageId: page.id, param };
}

/** hash ⇒ 页 id（**旧契约不变**：第二段一律不算数，见 `readShellRouteFromHash`）。
 *
 * Why 留着它而不是让调用方都改读 `readShellRouteFromHash`：八页的既有调用点
 * 只关心"哪一页"，多给它们一个参数面＝八个地方各写一遍"参数怎么办"。 */
export function readPageIdFromHash(hash: string): ShellRoutePageId {
  return readShellRouteFromHash(hash).pageId;
}

/** 路由 ⇒ 规范 hash。`param` 缺省＝旧形态（`#/<页 id>`）。 */
export function shellRouteHash(pageId: ShellRoutePageId, param?: string | null): string {
  return param ? `${SHELL_HASH_PREFIX}${pageId}/${encodeURIComponent(param)}` : `${SHELL_HASH_PREFIX}${pageId}`;
}

/** 页 id ⇒ 规范 hash（**旧契约不变**：不带第二段）。 */
export function pageHash(pageId: ShellRoutePageId): string {
  return shellRouteHash(pageId);
}

export type HashRoute = {
  readonly pageId: ShellRoutePageId;
  /** 第二段（已解码）；没有＝`null`。 */
  readonly param: string | null;
  /** 去某一页（侧栏页或隐藏页）。**不传 `param` ＝ 清掉第二段**。 */
  readonly navigate: (pageId: ShellRoutePageId, param?: string | null) => void;
};

export function useHashRoute(): HashRoute {
  const [route, setRoute] = useState<ShellRoute>(() =>
    readShellRouteFromHash(window.location.hash),
  );

  useEffect(() => {
    // 只认 hashchange：前进/后退、以及用户手改地址栏，都会走到这里。
    const onHashChange = () => setRoute(readShellRouteFromHash(window.location.hash));
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  const navigate = useCallback((nextPageId: ShellRoutePageId, param?: string | null) => {
    const nextHash = shellRouteHash(nextPageId, param);
    if (window.location.hash !== nextHash) {
      window.location.hash = nextHash;
    }
    // Why 不等 hashchange 事件：各宿主派发时机不一（jsdom 尤其）。
    // navigate 的语义是"我要去这一页"，当场落定；事件那条路留给前进后退。
    setRoute({ pageId: nextPageId, param: param ? param : null });
  }, []);

  return { pageId: route.pageId, param: route.param, navigate };
}
