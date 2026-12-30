/** 顶栏「支持」的行为契约（2026-10-13 包10 枪2；2026-10-14 夜·链3 加「更新日志」）。
 *
 * 钉五件事：① icon-only 触发钮带 `aria-label`（清单条）；② 「使用说明」开的是
 * **topbar 实例**的说明书（后缀消歧，两个实例不撞）；③ **「更新日志」开的是更新日志面板**
 * （两块弹出位同住一个菜单，一次只摊一块；空态那条出路点下去是**真换页**）；
 * ④ 联系方式未配置 ⇒ 不可点、文案带「（未配置）」（**不做假控件**——用户 2026-10-13
 * 拍「先空着」的落地形态）；⑤ 配了之后的两条真路（mailto 开新标签／纯文本走对话框，
 * 剪贴板不可用时显式失败）。
 *
 * ★ 菜单怎么开：Radix Trigger 对 pointerdown 开菜单，但 jsdom 没有完整 PointerEvent
 * （`event.button` 读不到 0）；键盘路径（Enter）是它自己的正式开法之一——测试走这条，
 * 真机走 pointer 没有差别。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { TopbarSupportMenu } from "./TopbarSupportMenu";
import { requestSupportPanel } from "./supportPanelChannel";

afterEach(() => {
  cleanup();
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

const TRIGGER_SELECTOR = '[data-action-ui-id="topbar.support-trigger"]';
const HELP_PANEL_SELECTOR = '[data-action-ui-id="shortcuts.panel.topbar"]';
const CHANGELOG_PANEL_SELECTOR = '[data-action-ui-id="changelog.panel"]';

/**
 * 面板开没开 —— 判据用**我们自己的** `data-open`，不用 `aria-hidden`。
 *
 * Why（2026-10-14 复核 F1 轮实测，探针逮到）：Radix 的菜单是**模态层**，它开合时会对
 * 层外的元素**直接读写 DOM**（`hideOthers` 那一路）——给这两块面板塞 `aria-hidden="true"`，
 * 菜单关掉时再把它**摘掉**；而 React 那边 `aria-hidden` 这个 prop 没变 ⇒ **不会重写**。
 * 净效果：菜单一开一合之后，面板上的 `aria-hidden` 可能**整个不存在**（不是 "true" 也不是
 * "false"）——拿它当判据会得到"两块都不在"的假红。`data-open` 是组件自己写的、Radix 不碰。
 */
function isPanelOpen(selector: string): boolean {
  return document.querySelector(selector)?.hasAttribute("data-open") ?? false;
}

/** waitFor 只在**抛错**时重试——返回 null 不算。所以查找助手必须带 not.toBeNull 断言，
 *  否则"还没渲染出来"会被当成"找到了 null"直接放行（waitFor 的经典坑）。 */
async function findInDocument(selector: string): Promise<HTMLElement> {
  return waitFor(() => {
    const el = document.querySelector(selector);
    expect(el, selector).not.toBeNull();
    return el as HTMLElement;
  });
}

function openMenu(container: HTMLElement): void {
  fireEvent.keyDown(container.querySelector(TRIGGER_SELECTOR) as HTMLElement, { key: "Enter" });
}

describe("TopbarSupportMenu", () => {
  it("icon-only 触发钮带 aria-label=支持（无障碍：图标钮必须有可访问名）", () => {
    const { container } = render(<TopbarSupportMenu />);
    const trigger = container.querySelector(TRIGGER_SELECTOR) as HTMLElement;
    expect(trigger.getAttribute("aria-label")).toBe("支持");
  });

  it("使用说明：开的是 topbar 实例（aria-hidden 翻开；裸 id 的实例不出现）", async () => {
    const { container } = render(<TopbarSupportMenu />);
    // 说明书面板是常驻挂载的（关着也在 DOM 里、aria-hidden="true"）——
    // 所以钉的是 aria-hidden 的翻转，不是"出现"（那格没有判别力）。
    const before = await findInDocument('[data-action-ui-id="shortcuts.panel.topbar"]');
    expect(before.getAttribute("aria-hidden")).toBe("true");

    openMenu(container);
    fireEvent.click(await findInDocument('[data-action-ui-id="topbar.support-help"]'));
    await waitFor(() => {
      const panel = document.querySelector('[data-action-ui-id="shortcuts.panel.topbar"]');
      // React 把 aria-hidden={false} 渲染成字面 "false"（属性仍在），不是摘掉属性。
      expect(panel?.getAttribute("aria-hidden")).toBe("false");
    });
    // 本件只挂 topbar 实例——裸 id（画布实例的字面）不该出现在这份渲染里。
    expect(document.querySelector('[data-action-ui-id="shortcuts.panel"]')).toBeNull();
  });

  it("更新日志：菜单里那一项开的是更新日志面板（说明书那份仍关着）", async () => {
    const { container } = render(<TopbarSupportMenu />);
    const before = await findInDocument('[data-action-ui-id="changelog.panel"]');
    expect(before.getAttribute("aria-hidden")).toBe("true");

    openMenu(container);
    fireEvent.click(await findInDocument('[data-action-ui-id="topbar.support-changelog"]'));
    await waitFor(() => {
      const panel = document.querySelector('[data-action-ui-id="changelog.panel"]');
      expect(panel?.getAttribute("aria-hidden")).toBe("false");
    });
    // 两个弹出位同住「支持」菜单，一次只摊一块：说明书那份不许被顺带打开。
    expect(
      document.querySelector('[data-action-ui-id="shortcuts.panel.topbar"]')?.getAttribute("aria-hidden"),
    ).toBe("true");
  });

  it("★ 两块互斥（方向一）：先开说明书，再点「更新日志」⇒ 说明书收、只留日志", async () => {
    const { container } = render(<TopbarSupportMenu />);
    openMenu(container);
    fireEvent.click(await findInDocument('[data-action-ui-id="topbar.support-help"]'));
    await waitFor(() => expect(isPanelOpen(HELP_PANEL_SELECTOR)).toBe(true));

    openMenu(container);
    fireEvent.click(await findInDocument('[data-action-ui-id="topbar.support-changelog"]'));
    await waitFor(() => expect(isPanelOpen(CHANGELOG_PANEL_SELECTOR)).toBe(true));
    expect(isPanelOpen(HELP_PANEL_SELECTOR)).toBe(false);
  });

  it("★ 两块互斥（方向二，复核 F1 实锤）：先开日志，再点「使用说明」⇒ 日志收、只留说明书", async () => {
    // 两块弹出位几何**逐像素重合**（同一个 `panelShell` 贴底位）⇒ 两块同开时后挂的那块压在
    // 上面、`elementFromPoint` 命中的是它——用户看到的是「点了没反应」。这条就是那一格的牙。
    const { container } = render(<TopbarSupportMenu />);
    openMenu(container);
    fireEvent.click(await findInDocument('[data-action-ui-id="topbar.support-changelog"]'));
    await waitFor(() => expect(isPanelOpen(CHANGELOG_PANEL_SELECTOR)).toBe(true));

    openMenu(container);
    fireEvent.click(await findInDocument('[data-action-ui-id="topbar.support-help"]'));
    await waitFor(() => expect(isPanelOpen(HELP_PANEL_SELECTOR)).toBe(true));
    expect(isPanelOpen(CHANGELOG_PANEL_SELECTOR)).toBe(false);
  });

  it("空态那条出路：点「看看使用说明」⇒ 日志面板关回去、说明书那份开出来（真换页，不是假钮）", async () => {
    const { container } = render(<TopbarSupportMenu />);
    openMenu(container);
    fireEvent.click(await findInDocument('[data-action-ui-id="topbar.support-changelog"]'));
    // 默认取数口＝本地常量（今天为空）⇒ 空态的建议操作钮出得来。
    fireEvent.click(await findInDocument('[data-action-ui-id="changelog.panel.help"]'));
    await waitFor(() => {
      expect(
        document.querySelector('[data-action-ui-id="shortcuts.panel.topbar"]')?.getAttribute("aria-hidden"),
      ).toBe("false");
    });
    expect(
      document.querySelector('[data-action-ui-id="changelog.panel"]')?.getAttribute("aria-hidden"),
    ).toBe("true");
  });

  // ── 面板之外的入口：window 通道（搜索包 S1 件一）──────────────────────
  //
  // `openSupportPanel` 那一句不变量（同时只摊一块）对**任何**入口都成立——
  // 通道这条口如果不复用它，F1 那类事故（点了像没反应）会从新入口原样再来一次。

  it("★ 通道开口：window 请求 `changelog` ⇒ 日志面板摊开、说明书仍关着（与菜单两条走同一条互斥口）", async () => {
    render(<TopbarSupportMenu />);
    // 两块都是常驻挂载（关着也在 DOM 里）——先等它们挂出来再派请求。
    await findInDocument(CHANGELOG_PANEL_SELECTOR);

    requestSupportPanel("changelog");

    await waitFor(() => expect(isPanelOpen(CHANGELOG_PANEL_SELECTOR)).toBe(true));
    expect(isPanelOpen(HELP_PANEL_SELECTOR)).toBe(false);
  });

  it("★ 通道开口：window 请求 `help` ⇒ 说明书开、日志收（互斥的另一向也成立）", async () => {
    render(<TopbarSupportMenu />);
    await findInDocument(HELP_PANEL_SELECTOR);

    requestSupportPanel("help");

    await waitFor(() => expect(isPanelOpen(HELP_PANEL_SELECTOR)).toBe(true));
    expect(isPanelOpen(CHANGELOG_PANEL_SELECTOR)).toBe(false);
  });

  it("★ 通道开口与菜单项**同一块纸**：通道开日志后，再点菜单「使用说明」⇒ 日志收（不叠加）", async () => {
    const { container } = render(<TopbarSupportMenu />);
    await findInDocument(CHANGELOG_PANEL_SELECTOR);
    requestSupportPanel("changelog");
    await waitFor(() => expect(isPanelOpen(CHANGELOG_PANEL_SELECTOR)).toBe(true));

    openMenu(container);
    fireEvent.click(await findInDocument('[data-action-ui-id="topbar.support-help"]'));

    await waitFor(() => expect(isPanelOpen(HELP_PANEL_SELECTOR)).toBe(true));
    expect(isPanelOpen(CHANGELOG_PANEL_SELECTOR)).toBe(false);
  });

  it("联系方式未配置：不可点、文案带（未配置）", async () => {
    const { container } = render(<TopbarSupportMenu />);
    openMenu(container);
    const item = await findInDocument('[data-action-ui-id="topbar.support-contact"]');
    expect(item.textContent).toContain("（未配置）");
    expect(item.getAttribute("aria-disabled")).toBe("true");
  });

  it("联系方式配成 mailto：点开新标签（noopener）", async () => {
    vi.stubEnv("VITE_SUPPORT_CONTACT", "mailto:support@stardust.local");
    const open = vi.fn();
    vi.stubGlobal("open", open);
    const { container } = render(<TopbarSupportMenu />);
    openMenu(container);
    fireEvent.click(await findInDocument('[data-action-ui-id="topbar.support-contact"]'));
    expect(open).toHaveBeenCalledWith("mailto:support@stardust.local", "_blank", "noopener,noreferrer");
  });

  it("联系方式为纯文本：走对话框展示；剪贴板不可用时显式报失败（不静默）", async () => {
    vi.stubEnv("VITE_SUPPORT_CONTACT", "QQ 群 123456");
    const { container } = render(<TopbarSupportMenu />);
    openMenu(container);
    fireEvent.click(await findInDocument('[data-action-ui-id="topbar.support-contact"]'));
    const dialog = await findInDocument('[aria-label="联系方式"]');
    expect(dialog.textContent).toContain("QQ 群 123456");
    // jsdom 没有 navigator.clipboard ⇒ 复制必须显式落到「复制失败」，不许装死。
    fireEvent.click(dialog.querySelector('button[type="button"]') as HTMLElement);
    await waitFor(() => expect(dialog.textContent).toContain("复制失败"));
  });

  it("剪贴板可用时复制落到「已复制」（成功态不钉＝复核岗抓出的覆盖缺口，补钉）", async () => {
    vi.stubEnv("VITE_SUPPORT_CONTACT", "QQ 群 123456");
    // navigator 上的 clipboard 是只读 getter——jsdom 里用 defineProperty 换掉
    // （configurable 才行，先试后断言，换不动就把这格测试整个跳过而不是假绿）。
    const original = Object.getOwnPropertyDescriptor(Navigator.prototype, "clipboard");
    Object.defineProperty(Navigator.prototype, "clipboard", {
      configurable: true,
      value: { writeText: async () => undefined },
    });
    try {
      const { container } = render(<TopbarSupportMenu />);
      openMenu(container);
      fireEvent.click(await findInDocument('[data-action-ui-id="topbar.support-contact"]'));
      const dialog = await findInDocument('[aria-label="联系方式"]');
      fireEvent.click(dialog.querySelector('button[type="button"]') as HTMLElement);
      await waitFor(() => expect(dialog.textContent).toContain("已复制"));
    } finally {
      if (original) Object.defineProperty(Navigator.prototype, "clipboard", original);
    }
  });
});
