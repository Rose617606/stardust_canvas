/** 侧边栏的行为契约。
 *
 * 钉三件事：① **分组与顺序**——它是我方外壳最一眼可辨的不同（平铺列表之上再分组）；
 * ② **当前页可读**（`aria-current`，屏幕阅读器与测试都靠它）；③ **可收成图标条**——
 * 收起后页名不渲染，但**每项仍要有可访问名字**（收起不等于失名）。
 */

import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AppSidebar } from "./AppSidebar";
import {
  SHELL_GROUPS,
  SHELL_HIDDEN_PAGES,
  SHELL_PAGES,
  type ShellPageId,
} from "./shellConstants";

/** 品牌行尺寸下限（2026-10-30 用户令"品牌标识的图片太小了 放大"后钉死，防回缩）：
 * 品牌标 ≥24px、字标 ≥15px。 */
const SIDEBAR_BRAND_MARK_MIN_PX = 24;
const SIDEBAR_BRAND_WORDMARK_MIN_PX = 15;

/** Tailwind 尺寸类 → px。jsdom 不装 Tailwind，读不到真实盒尺寸，只能从类名折算：
 * 任意值档 `…-[Npx]` 直读；刻度档 `size-N` ＝ N×4px（spacing 刻度 1 档＝0.25rem）；
 * 文字常用档按 Tailwind 默认字号表。找不到可折算的尺寸类 ⇒ null。 */
const TAILWIND_TEXT_TOKEN_PX: Record<string, number> = {
  xs: 12,
  sm: 14,
  base: 16,
  lg: 18,
  xl: 20,
};

function readTailwindSizePx(
  className: string,
  prefix: "size" | "text",
): number | null {
  for (const token of className.split(/\s+/)) {
    const arbitrary = new RegExp(
      `^${prefix}-\\[(\\d+(?:\\.\\d+)?)px\\]$`,
    ).exec(token);
    if (arbitrary?.[1] !== undefined) return Number(arbitrary[1]);
    const scale = new RegExp(`^${prefix}-(\\d+(?:\\.\\d+)?)$`).exec(token);
    // 纯数字刻度只出现在 size 族；text 族没有纯数字档，不会误折算。
    if (scale?.[1] !== undefined) return Number(scale[1]) * 4;
    if (prefix === "text") {
      const named = /^text-(xs|sm|base|lg|xl)$/.exec(token);
      if (named?.[1] !== undefined) return TAILWIND_TEXT_TOKEN_PX[named[1]];
    }
  }
  return null;
}

/** 点收起钮。★ 它的名字**随状态翻**（展开态叫"收起侧边栏"、收起态叫"展开侧边栏"，
 * 见下面那条用例），所以这里按"当前该叫什么"取，不写死一个。 */
function toggleSidebar(): void {
  fireEvent.click(screen.getByRole("button", { name: /^(收起|展开)侧边栏$/ }));
}

function renderSidebar(activePageId: ShellPageId | null = "workspace") {
  const onNavigate = vi.fn();
  const view = render(
    <AppSidebar activePageId={activePageId} onNavigate={onNavigate} />,
  );
  return { onNavigate, ...view };
}

/** 读完整 class token 集（按空白切分）。★ 必须整颗比，不能子串比：
 * `hover:bg-ink-block/90` 里含有 `bg-ink-block` 子串（H26 的教训），子串比会把
 * 「只有 hover 档」误判成「有基础黑底」。 */
function classTokens(node: HTMLElement): Set<string> {
  return new Set((node.getAttribute("class") ?? "").split(/\s+/).filter(Boolean));
}

/** 某伪类下的底色 token（`hover:bg-…` / `active:bg-…`）。
 * P-339 巡检的判据是 computed style 层「hover≠默认、active≠hover」；类名层的
 * 等价物＝每个伪类恰好带一颗底色 token（同伪类叠两颗时最终哪颗赢取决于生成顺序，
 * 不可静态断言），且 hover 与 active 两颗不相同。 */
function backgroundTokenUnder(
  tokens: Set<string>,
  state: "hover" | "active",
): string | null {
  const prefix = `${state}:bg-`;
  const matches = [...tokens].filter((token) => token.startsWith(prefix));
  return matches.length === 1 ? matches[0] : null;
}

function navItem(pageId: ShellPageId): HTMLElement {
  const item = screen
    .getAllByTestId("shell-nav-item")
    .find((node) => node.getAttribute("data-shell-page-id") === pageId);
  expect(item, `侧栏缺少 ${pageId} 这一项`).toBeDefined();
  return item as HTMLElement;
}

/** P-339 的类名契约：八项**每一项**都必须同时带 hover 与 active 的底色，
 * 且 active 的底色不许与 hover 同 token（同 token ⇒ 巡检 `activeDiff` 判缺 active）。 */
function expectEveryItemHasDistinctHoverAndActive(): void {
  const items = screen.getAllByTestId("shell-nav-item");
  expect(items).toHaveLength(SHELL_PAGES.length);
  for (const item of items) {
    const pageId = item.getAttribute("data-shell-page-id");
    const tokens = classTokens(item);
    const hoverBackground = backgroundTokenUnder(tokens, "hover");
    const activeBackground = backgroundTokenUnder(tokens, "active");
    expect(hoverBackground, `${pageId}: 缺 hover 底色 token`).not.toBeNull();
    expect(activeBackground, `${pageId}: 缺 active 底色 token`).not.toBeNull();
    expect(
      activeBackground,
      `${pageId}: active 与 hover 同一颗底色 token ⇒ 巡检判「缺 active」`,
    ).not.toBe(hoverBackground);
  }
}

describe("AppSidebar", () => {
  it("三个区头都在", () => {
    renderSidebar();
    for (const group of SHELL_GROUPS) {
      expect(screen.getByText(group.label), group.label).toBeInTheDocument();
    }
  });

  it("★ 八项的渲染顺序＝常量表从上到下的顺序（不是字典序、不是插入序）", () => {
    renderSidebar();
    const rendered = screen
      .getAllByTestId("shell-nav-item")
      .map((node) => node.getAttribute("data-shell-page-id"));
    expect(rendered).toEqual(SHELL_PAGES.map((page) => page.id));
  });

  it("当前页那一项带 aria-current=page，其余不带", () => {
    renderSidebar("models");
    const current = screen
      .getAllByTestId("shell-nav-item")
      .filter((node) => node.getAttribute("aria-current") === "page");
    expect(current).toHaveLength(1);
    expect(current[0]?.getAttribute("data-shell-page-id")).toBe("models");
  });

  it("点一项 ⇒ onNavigate 收到那一页的 id", () => {
    const { onNavigate } = renderSidebar();
    fireEvent.click(screen.getByRole("button", { name: "资产" }));
    expect(onNavigate).toHaveBeenCalledWith("assets");
  });

  it("默认展开：页名可见", () => {
    renderSidebar();
    expect(screen.getByText("资产")).toBeInTheDocument();
  });

  it("品牌行：Stardust 字名 + 图标版 mark（2026-10-30 改渲染原图提取 PNG）", () => {
    renderSidebar();
    const brand = screen.getByTestId("sidebar-brand");
    expect(brand).toHaveTextContent("Stardust");
    const mark = brand.querySelector('img[aria-hidden="true"]');
    expect(mark, "品牌行里必须有 aria-hidden 的品牌位图").not.toBeNull();
    expect(mark?.getAttribute("src")).toBe("/brand/stardust-mark.png");
  });

  it("★ 品牌行尺寸下限：品牌标 ≥24px、字标 ≥15px（2026-10-30 用户令放大，防回缩）", () => {
    renderSidebar();
    const brand = screen.getByTestId("sidebar-brand");
    const mark = brand.querySelector('img[aria-hidden="true"]');
    const wordmark = brand.querySelector("span");
    expect(mark, "品牌行里必须有 aria-hidden 的品牌标").not.toBeNull();
    expect(wordmark, "品牌行里必须有字名 span").not.toBeNull();
    const markPx = readTailwindSizePx(mark?.getAttribute("class") ?? "", "size");
    const wordPx = readTailwindSizePx(
      wordmark?.getAttribute("class") ?? "",
      "text",
    );
    expect(
      markPx,
      `品牌标尺寸类必须可折算且 ≥${SIDEBAR_BRAND_MARK_MIN_PX}px`,
    ).not.toBeNull();
    expect(markPx).toBeGreaterThanOrEqual(SIDEBAR_BRAND_MARK_MIN_PX);
    expect(
      wordPx,
      `字标尺寸类必须可折算且 ≥${SIDEBAR_BRAND_WORDMARK_MIN_PX}px`,
    ).not.toBeNull();
    expect(wordPx).toBeGreaterThanOrEqual(SIDEBAR_BRAND_WORDMARK_MIN_PX);
  });

  it("★ 收起后：页名不再渲染，但每项仍有可访问名字（收起≠失名）", () => {
    renderSidebar();
    fireEvent.click(screen.getByRole("button", { name: "收起侧边栏" }));

    expect(screen.queryByText("资产")).toBeNull();
    for (const page of SHELL_PAGES) {
      // 收起态靠 aria-label 立名——只留图标不是"没有名字"。
      const item = screen.getByRole("button", { name: page.label });
      expect(item, page.label).toBeInTheDocument();
      // ★ 光断言"查得到名字"不够：`title` 也会兜底成可访问名字 ⇒ 摘掉 `aria-label`
      //   这条测试照样绿。**突变验牙逮到过一次**（2026-10-12 包1 收口），所以这里
      //   把「确实带了 aria-label」单独钉死——它才是屏幕阅读器认的那个。
      expect(item.getAttribute("aria-label"), page.label).toBe(page.label);
    }
  });

  it("再点一次能展开回来（可逆）", () => {
    renderSidebar();
    toggleSidebar();
    expect(screen.queryByText("资产")).toBeNull();
    toggleSidebar();
    expect(screen.getByText("资产")).toBeInTheDocument();
  });

  it("★ 隐藏页不在侧栏；activePageId=null（人在隐藏页）时没有当前项", () => {
    renderSidebar(null);
    const ids = screen
      .getAllByTestId("shell-nav-item")
      .map((node) => node.getAttribute("data-shell-page-id"));
    for (const page of SHELL_HIDDEN_PAGES) {
      expect(ids, page.id).not.toContain(page.id);
    }
    expect(
      screen
        .getAllByTestId("shell-nav-item")
        .filter((node) => node.getAttribute("aria-current") === "page"),
    ).toHaveLength(0);
  });

  it("★ 收起钮的名字说的是**它这一下会做什么**（收起态下语义不许反）", () => {
    // 2026-10-12 复核岗记的 nit：名字原先恒为"收起侧边栏"，收起之后语义就反了
    // （屏幕阅读器会念出与动作相反的名字）。`aria-expanded` 兜住了状态，但**名字本身
    // 该跟着翻**——它念的是"按下去会发生什么"。
    renderSidebar();
    fireEvent.click(screen.getByRole("button", { name: "收起侧边栏" }));
    expect(screen.queryByRole("button", { name: "收起侧边栏" })).toBeNull();
    expect(screen.getByRole("button", { name: "展开侧边栏" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "展开侧边栏" }));
    expect(screen.getByRole("button", { name: "收起侧边栏" })).toBeInTheDocument();
  });

  /* ── P-339 族 1：导航菜单项的交互态（class 契约） ──────────────────────────
   * 巡检判据（`audit-interaction-states.mjs`）：hover 必须与默认态有
   * computed style 差、active 必须与 hover 有差（`activeDiff = styleDiffers(hover, active)`）。
   * jsdom 不做布局/样式计算，这里**只钉类名契约**；真实 computed style 由 2c 用巡检脚本
   * 在真浏览器复跑——"单测绿"不等于"真机态齐"（前端纪律）。
   *
   * ★ 为什么非当前项的 active 不用 `bg-muted`：`theme.css` 里 `--muted` 与 `--secondary`
   * **同为 #f2f0f0**，`active:bg-muted` 与 `hover:bg-secondary` 的 computed 值完全相同，
   * 巡检照样判「缺 active」。故走本仓既有的 active 语言（Button ghost 同族）：
   * `active:bg-ink-block active:text-ink-block-foreground`——黑＝活跃态，且与灰 hover 明显分层。
   */

  it("★ P-339：八项每项都有 hover 与 active 两档底色，且两档不是同一颗 token", () => {
    renderSidebar("home");
    expectEveryItemHasDistinctHoverAndActive();
  });

  it("★ P-339：当前项仍是黑块反白，hover 走 90% 黑、active 走 80% 黑（两档不同）", () => {
    renderSidebar("home");
    const tokens = classTokens(navItem("home"));
    // 当前项口径不动：静态＝墨黑块反白（用户 2026-10-12 拍板）。
    expect(tokens.has("bg-ink-block")).toBe(true);
    expect(tokens.has("text-ink-block-foreground")).toBe(true);
    // hover 与默认不同、active 与 hover 不同（90% → 80%）。
    expect(tokens.has("hover:bg-ink-block/90")).toBe(true);
    expect(tokens.has("hover:text-ink-block-foreground")).toBe(true);
    expect(tokens.has("active:bg-ink-block/80")).toBe(true);
  });

  it("★ P-339：非当前项保留灰 hover，active 翻黑块反白；静态底仍是透明（黑块只属当前项）", () => {
    renderSidebar("home");
    const tokens = classTokens(navItem("assets"));
    expect(tokens.has("hover:bg-secondary")).toBe(true);
    expect(tokens.has("hover:text-foreground")).toBe(true);
    expect(tokens.has("active:bg-ink-block")).toBe(true);
    expect(tokens.has("active:text-ink-block-foreground")).toBe(true);
    // 动的是**按压态**，不是静态选中态：非当前项不许常驻黑块（整颗比，防子串冒充）。
    expect(tokens.has("bg-ink-block")).toBe(false);
    expect(tokens.has("text-ink-block-foreground")).toBe(false);
  });

  it("★ P-339：收起态（图标条）同样带 hover/active 两档，且 aria-label 不被交互态改动", () => {
    renderSidebar("home");
    fireEvent.click(screen.getByRole("button", { name: "收起侧边栏" }));
    expectEveryItemHasDistinctHoverAndActive();
    for (const page of SHELL_PAGES) {
      expect(navItem(page.id).getAttribute("aria-label"), page.label).toBe(
        page.label,
      );
    }
  });

  /* ── P-339 族 3：图标/功能按钮（收起/展开侧栏）────────────────────────────
   * 巡检判据（`audit-interaction-states.mjs`）：`activeDiff =
   * styleDiffers(hover, active)`——active 必须与 hover 有 computed style 差。
   * 修前这枚钮只有 `hover:bg-secondary`，没有 active ⇒ 下面这条当场红。 */
  it("★ P-339：收起/展开侧栏钮有 hover 与 active 两档底色，且两档不是同一颗 token", () => {
    renderSidebar();
    const collapseButton = screen.getByRole("button", { name: "收起侧边栏" });
    const collapseTokens = classTokens(collapseButton);
    const collapseHover = backgroundTokenUnder(collapseTokens, "hover");
    const collapseActive = backgroundTokenUnder(collapseTokens, "active");
    expect(collapseHover, "收起钮：缺 hover 底色 token").not.toBeNull();
    expect(collapseActive, "收起钮：缺 active 底色 token").not.toBeNull();
    expect(
      collapseActive,
      "收起钮：active 与 hover 同一颗底色 token ⇒ 巡检判「缺 active」",
    ).not.toBe(collapseHover);

    // 同一枚钮换成"展开"形态后仍须两档俱全（名字翻了，交互态不许丢）。
    fireEvent.click(collapseButton);
    const expandTokens = classTokens(
      screen.getByRole("button", { name: "展开侧边栏" }),
    );
    const expandHover = backgroundTokenUnder(expandTokens, "hover");
    const expandActive = backgroundTokenUnder(expandTokens, "active");
    expect(expandHover, "展开钮：缺 hover 底色 token").not.toBeNull();
    expect(expandActive, "展开钮：缺 active 底色 token").not.toBeNull();
    expect(
      expandActive,
      "展开钮：active 与 hover 同一颗底色 token ⇒ 巡检判「缺 active」",
    ).not.toBe(expandHover);
  });
});
