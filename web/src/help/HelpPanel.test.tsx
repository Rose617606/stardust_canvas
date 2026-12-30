/** 应用内说明书（页内组件）—— 单元测（2026-10-11 链A·包A9，体验 #4）。
 *
 * 钉的是**行为面**（纪律 #67①：埋点与 aria/role 语义属性原样迁移、hooks/状态机/事件逻辑
 * 一字不动），期望值逐条来自 `ShortcutsPanel`／`CanvasHelpButton`
 * （打包产物中按组件名可搜，转述）：
 *
 * | 期望 | 出处（转述） |
 * |---|---|
 * | 面板**常驻挂载**（关着时也在 DOM 里，`aria-hidden` ＋ 不可点） | 面板壳的常驻挂载一支 |
 * | `data-action-ui-id="shortcuts.panel"` ／ `data-open` 在打开时才挂 | 面板壳的打开态属性 |
 * | portal 到 `document.body` | `createPortal(…, document.body)` |
 * | 关着时 `pointer-events-none`＋下移隐藏（**非模态**，不拦底层画布） | 面板壳的关闭态类名 |
 * | 分类 Tab，埋点 `shortcuts.panel.tab.<id>` | 页签条的埋点一支 |
 * | 关闭钮：`aria-label=关闭`、`data-action-ui-id="shortcuts.panel.close"` | 关闭钮的 aria 与埋点 |
 * | **Escape 关**（window keydown） | 按键处理一支 |
 * | 入口钮：`aria-label` 帮助指南 ＋ `data-action-ui-id="canvas.help.trigger"` | 入口钮的 aria 与埋点 |
 *
 * **文案是我方自研**（四项菜单是教程外链／反馈／功能许愿／快捷键，我方没有那三样
 * 后端与站点）——所以下面断内容的用例只断"**我方自己写的**那句话在不在"。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { HelpButton, HelpPanel } from "./HelpPanel";
import { HELP_CATEGORIES } from "./helpContent";
import { SHELL_PAGES } from "../shell/shellConstants";

afterEach(cleanup);

const PANEL_SELECTOR = '[data-action-ui-id="shortcuts.panel"]';
const TRIGGER_SELECTOR = '[data-action-ui-id="canvas.help.trigger"]';
const CLOSE_SELECTOR = '[data-action-ui-id="shortcuts.panel.close"]';

/**
 * 切分类 —— ⚠️ **必须派 `mouseDown` 不是 `click`**：Radix 的 Tabs 触发器是在
 * `onMouseDown` 里切值的（点击只负责别的语义），派 `click` 到不了那一跳——
 * 本文件第一版就是这么假红的（内容一直停在第一个分类）。
 * 与 `tags/TagManagerPanel.test.tsx:250` 那条 `focusOut≠blur` 是同一族坑：**夹具走的路
 * 必须是被测那条真路**（纪律 #32）。
 */
function switchTab(categoryId: string): void {
  fireEvent.mouseDown(
    document.querySelector(
      `[data-action-ui-id="shortcuts.panel.tab.${categoryId}"]`,
    ) as HTMLElement,
  );
}

describe("面板：常驻挂载 ＋ 开关语义（ShortcutsPanel）", () => {
  it("关着的时候也在 DOM 里、标了 aria-hidden，且不可点（非模态浮层）", () => {
    render(<HelpPanel open={false} onOpenChange={() => {}} />);
    const panel = document.querySelector(PANEL_SELECTOR);
    expect(panel).not.toBeNull();
    expect(panel?.getAttribute("aria-hidden")).toBe("true");
    expect(panel?.hasAttribute("data-open")).toBe(false);
    expect(panel?.className).toContain("pointer-events-none");
  });

  it("打开时：`aria-hidden` 翻成 false、挂上 `data-open`、可点", () => {
    render(<HelpPanel open onOpenChange={() => {}} />);
    const panel = document.querySelector(PANEL_SELECTOR);
    // 实现就是 `"aria-hidden": !open` ⇒ 开着时这个属性**在**、值是
    // `"false"`（React 把 `false` 写成字符串 "false"，不是删掉属性）——照实钉住。
    expect(panel?.getAttribute("aria-hidden")).toBe("false");
    expect(panel?.hasAttribute("data-open")).toBe(true);
    expect(panel?.className).not.toContain("pointer-events-none");
  });

  it("关着的时候连 `inert` 一起挂上——关着的面板不进 Tab 序（axe `aria-hidden-focus`）", () => {
    // 2026-10-17 a11y 首扫（`e2e/a11y.spec.ts` 九页＋弹层组）的 serious 头一条：
    // `aria-hidden` **只摘无障碍名、不摘 Tab 序**——只挂它时有这个病（只有一个
    // `"aria-hidden": !open`），本包按首扫判据补 `inert`（且与 `aria-hidden` 同时挂，
    // 受控复现实测 0 违规；只有 aria-hidden 时 1 条）。真机读数见交付报告。
    // 牙：把这一条从 `panelShell.ts` 的 `floatingPanelHiddenProps` 里拿掉 ⇒ 当场红。
    render(<HelpPanel open={false} onOpenChange={() => {}} />);
    const panel = document.querySelector(PANEL_SELECTOR);
    expect(panel?.hasAttribute("inert")).toBe(true);
    expect(panel?.getAttribute("aria-hidden")).toBe("true");
  });

  it("开着的时候 `inert` 摘掉（面板里的钮要能 Tab 到、能点）", () => {
    render(<HelpPanel open onOpenChange={() => {}} />);
    const panel = document.querySelector(PANEL_SELECTOR);
    expect(panel?.hasAttribute("inert")).toBe(false);
  });

  it("portal 到 document.body（不是渲染树里的位置——createPortal）", () => {
    const { container } = render(<HelpPanel open onOpenChange={() => {}} />);
    expect(container.querySelector(PANEL_SELECTOR)).toBeNull();
    expect(document.body.querySelector(PANEL_SELECTOR)).not.toBeNull();
  });

  it("关闭钮 ⇒ onOpenChange(false)（埋点名就那个）", () => {
    const onOpenChange = vi.fn();
    render(<HelpPanel open onOpenChange={onOpenChange} />);
    fireEvent.click(document.querySelector(CLOSE_SELECTOR) as HTMLElement);
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it("Escape ⇒ onOpenChange(false)（window 上听）", () => {
    const onOpenChange = vi.fn();
    render(<HelpPanel open onOpenChange={onOpenChange} />);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it("关着的时候按 Escape 不发（没开就不该回调）", () => {
    const onOpenChange = vi.fn();
    render(<HelpPanel open={false} onOpenChange={onOpenChange} />);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onOpenChange).not.toHaveBeenCalled();
  });
});

describe("面板内容：分类 Tab（分类 Tab 机制）", () => {
  it("默认停在第一个分类，且能看到它的标题与正文", () => {
    render(<HelpPanel open onOpenChange={() => {}} />);
    const first = HELP_CATEGORIES[0];
    expect(document.body.textContent).toContain(first.label);
    expect(document.body.textContent).toContain(first.sections[0].title);
  });

  it("分类的埋点名（`shortcuts.panel.tab.<id>`）", () => {
    render(<HelpPanel open onOpenChange={() => {}} />);
    for (const category of HELP_CATEGORIES) {
      expect(
        document.querySelector(`[data-action-ui-id="shortcuts.panel.tab.${category.id}"]`),
      ).not.toBeNull();
    }
  });

  it("切换分类 ⇒ 它的内容出来", () => {
    render(<HelpPanel open onOpenChange={() => {}} />);
    const second = HELP_CATEGORIES[1];
    switchTab(second.id);
    expect(document.body.textContent).toContain(second.sections[0].title);
    // 非活动分类的内容不留在 DOM 里（Radix 默认不 forceMount）——面板一次只摊一屏。
    expect(document.body.textContent).not.toContain(HELP_CATEGORIES[0].sections[0].title);
  });

  it("每个分类的文案都不带内部黑话（出门面清单口径：无内部坐标、无版本字样）", () => {
    render(<HelpPanel open onOpenChange={() => {}} />);
    let sawSomething = false;
    for (const category of HELP_CATEGORIES) {
      switchTab(category.id);
      const shown = document.body.textContent ?? "";
      expect(shown).not.toMatch(/X:\d/);
      expect(shown).not.toContain("MiniMax");
      sawSomething = sawSomething || shown.length > 0;
    }
    expect(sawSomething).toBe(true);
  });
});

// ── P-311（2026-10-28）：说明书要覆盖全应用，不再用 7 节画布入门冒充全应用文档 ──

/** 把全部正文摊平成一串（含小标题与每条）。 */
function allHelpText(): string {
  return HELP_CATEGORIES.flatMap((category) =>
    category.sections.flatMap((section) => [section.title, ...section.items]),
  ).join("\n");
}

describe("P-311 内容覆盖（用户原话「使用说明 这个就是在扯淡 完全没用」）", () => {
  it("★ 九个页名全部在说明里（首页/工作台/资产/成片台/工作流/模型台/技能包/项目/偏好）", () => {
    const text = allHelpText();
    for (const page of SHELL_PAGES) {
      expect(text, `说明书缺了「${page.label}」这一页的说明`).toContain(page.label);
    }
  });

  it("★ 顶栏四样也在（搜索/支持/账号/语言）——用户天天点的地方不能没说明", () => {
    const text = allHelpText();
    for (const label of ["搜索", "支持", "账号", "语言"]) {
      expect(text).toContain(label);
    }
  });

  it("★ 明确写出覆盖范围（整份应用，不只画布）", () => {
    expect(allHelpText()).toContain("这份说明覆盖");
  });

  it("★ 快捷键一节列出今天真生效的键（Ctrl+K／选择 V／框选 B／小手 H／空格／撤销重做）", () => {
    const text = allHelpText();
    for (const key of [
      "Ctrl+K",
      "选择（V）",
      "框选（B）",
      "小手（H）",
      "空格",
      "Ctrl+Z",
      "Ctrl+Shift+Z",
    ]) {
      expect(text).toContain(key);
    }
  });

  it("★ 偏好条目与当前四节一致，不再写已撤掉的记忆节", () => {
    const preferences = HELP_CATEGORIES.flatMap((category) => category.sections).find(
      (section) => section.title === "偏好",
    );
    expect(preferences).toBeDefined();
    const item = preferences?.items.join("\n") ?? "";
    for (const label of ["外观", "账户", "环境", "帮助与支持"]) {
      expect(item).toContain(label);
    }
    expect(item).toContain("故障诊断包");
    // P-309 撤掉的是人肉记忆节；说明里再提它就是把用户指向不存在的地方。
    expect(item).not.toContain("记忆");
  });
});

describe("入口钮（CanvasHelpButton 的形态与埋点）", () => {
  it("没点之前面板是关的；点一下 ⇒ 开；再点 ⇒ 关", () => {
    render(<HelpButton />);
    expect(document.querySelector(PANEL_SELECTOR)?.getAttribute("aria-hidden")).toBe("true");

    fireEvent.click(document.querySelector(TRIGGER_SELECTOR) as HTMLElement);
    expect(document.querySelector(PANEL_SELECTOR)?.hasAttribute("data-open")).toBe(true);

    fireEvent.click(document.querySelector(TRIGGER_SELECTOR) as HTMLElement);
    expect(document.querySelector(PANEL_SELECTOR)?.hasAttribute("data-open")).toBe(false);
  });

  it("入口钮带 aria-label 帮助指南（`canvas.help.tooltip` 的中文资源）", () => {
    render(<HelpButton />);
    expect(screen.getByLabelText("帮助指南")).toBeTruthy();
  });

  it("开着时 aria-expanded=true，关着时 false", () => {
    render(<HelpButton />);
    const trigger = document.querySelector(TRIGGER_SELECTOR) as HTMLElement;
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(trigger);
    expect(trigger.getAttribute("aria-expanded")).toBe("true");
  });

  it("面板的关闭钮按下 ⇒ 回到关着（入口与面板同一条状态）", () => {
    render(<HelpButton />);
    fireEvent.click(document.querySelector(TRIGGER_SELECTOR) as HTMLElement);
    fireEvent.click(document.querySelector(CLOSE_SELECTOR) as HTMLElement);
    expect(document.querySelector(PANEL_SELECTOR)?.getAttribute("aria-hidden")).toBe("true");
  });
});
