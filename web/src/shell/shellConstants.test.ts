/** 壳页常量表的行为契约。
 *
 * 为什么单独钉：这是"九个页"的**唯一事实来源**——侧边栏、路由兜底、页壳三处都读它。
 * 表错了，三处一起错，且错得看不出来（页少了不会红，只会"少一个入口"）。
 *
 * ★ 2026-10-15：八页 ⇒ 九页（加「首页」，用户 10-14 夜改判；放「干活」组首项）。
 * 分布随之 3/3/2 ⇒ **4/3/2**；**默认落地页仍是工作台**（这一条没动，见下面那条用例）。
 */

import { describe, expect, it } from "vitest";

import {
  DEFAULT_SHELL_PAGE_ID,
  SHELL_GROUPS,
  SHELL_HIDDEN_PAGES,
  SHELL_PAGES,
  findHiddenShellPage,
  findShellPage,
  isHiddenShellPageId,
} from "./shellConstants";

describe("壳页常量表", () => {
  it("九页齐，三组分布 4 / 3 / 2", () => {
    expect(SHELL_PAGES).toHaveLength(9);
    expect(SHELL_GROUPS.map((group) => group.pages.length)).toEqual([4, 3, 2]);
  });

  it("★ 首页在侧栏最上（干活组首项）——用户 10-14 改判后落的位", () => {
    expect(SHELL_PAGES[0]?.id).toBe("home");
    expect(SHELL_GROUPS[0]?.pages[0]?.id).toBe("home");
  });

  it("组与页的 id 都唯一", () => {
    const groupIds = SHELL_GROUPS.map((group) => group.id);
    expect(new Set(groupIds).size).toBe(groupIds.length);
    const pageIds = SHELL_PAGES.map((page) => page.id);
    expect(new Set(pageIds).size).toBe(pageIds.length);
  });

  it("每页都有中文页名与非空图标（页名不许留英文 id 顶替）", () => {
    for (const page of SHELL_PAGES) {
      expect(page.label.length, page.id).toBeGreaterThan(0);
      expect(page.label, page.id).not.toBe(page.id);
      expect(page.icon, page.id).toBeTruthy();
    }
  });

  it("每组的区头都有名字，且页确实是它组的页", () => {
    for (const group of SHELL_GROUPS) {
      expect(group.label.length).toBeGreaterThan(0);
      for (const page of group.pages) {
        expect(findShellPage(page.id)?.id).toBe(page.id);
      }
    }
  });

  it("默认页＝工作台，且它在这一页里", () => {
    expect(DEFAULT_SHELL_PAGE_ID).toBe("workspace");
    expect(findShellPage(DEFAULT_SHELL_PAGE_ID)).toBeDefined();
  });

  it("未知 id 返回 undefined —— 兜底是路由那层的事，本表不替它决定", () => {
    expect(findShellPage("nope")).toBeUndefined();
    expect(findShellPage("")).toBeUndefined();
  });

  it("八页的顺序就是侧边栏从上到下的顺序（组顺序 × 组内顺序）", () => {
    expect(SHELL_PAGES.map((page) => page.id)).toEqual(
      SHELL_GROUPS.flatMap((group) => group.pages.map((page) => page.id)),
    );
  });
});

describe("隐藏页（只进路由，不进侧栏）", () => {
  it("三页齐：login / account / subscription，页名与图标都在", () => {
    expect(SHELL_HIDDEN_PAGES.map((page) => page.id)).toEqual([
      "login",
      "account",
      "subscription",
    ]);
    for (const page of SHELL_HIDDEN_PAGES) {
      expect(page.label.length, page.id).toBeGreaterThan(0);
      expect(page.label, page.id).not.toBe(page.id);
      expect(page.icon, page.id).toBeTruthy();
    }
  });

  it("★ 不进 SHELL_PAGES／SHELL_GROUPS（侧栏仍九页，既有断言一字不改）", () => {
    expect(SHELL_PAGES).toHaveLength(9);
    const sidebarIds = new Set<string>(SHELL_PAGES.map((page) => page.id));
    const groupIds = new Set<string>(
      SHELL_GROUPS.flatMap((group) => group.pages.map((page) => page.id)),
    );
    for (const page of SHELL_HIDDEN_PAGES) {
      expect(sidebarIds.has(page.id), page.id).toBe(false);
      expect(groupIds.has(page.id), page.id).toBe(false);
    }
  });

  it("findHiddenShellPage 认得隐藏页；findShellPage 仍只认九页（语义不变）", () => {
    for (const page of SHELL_HIDDEN_PAGES) {
      expect(findHiddenShellPage(page.id)?.id).toBe(page.id);
      expect(findShellPage(page.id), page.id).toBeUndefined();
    }
    expect(findHiddenShellPage("workspace")).toBeUndefined();
    expect(findHiddenShellPage("nope")).toBeUndefined();
  });

  it("isHiddenShellPageId：九页 false、隐藏页 true", () => {
    for (const page of SHELL_PAGES) {
      expect(isHiddenShellPageId(page.id), page.id).toBe(false);
    }
    for (const page of SHELL_HIDDEN_PAGES) {
      expect(isHiddenShellPageId(page.id), page.id).toBe(true);
    }
  });
});
