/** 更新日志面板的行为契约（2026-10-14 夜·链3；用户逐字令「更新日志 做到顶栏，可以弹出日志」）。
 *
 * 钉五件事：① 外壳语义与「使用说明」**同款**（常驻挂载／portal／非模态／Escape／关闭钮）；
 * ② 三态（加载／失败／空）各自出得来——**空态是我方今天的真实态**（仓库里没有更新记录源，
 * 一个条目都不许编），所以它必须"看着是故意的"，不是"坏了"；③ 有内容时四件（日期／版本／
 * 副题／逐条）一件不少；④ 失败不静默：role=alert ＋ 后端那句原话 ＋ 重试钮；
 * ⑤ 出口面清单（与 `helpContent.ts` 同一条规矩）：不带内部坐标、不带外部产品代称、不带黑话。
 *
 * 取数口是**注入**的（`load` 这个 prop）——三态因此都走真路：假 loader 是夹具，
 * 但被走的那条分支是真的（缺省档另有 `changelogContent.ts` 的常量兜着）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { ChangelogPanel } from "./ChangelogPanel";
import {
  CHANGELOG_EMPTY_TITLE,
  CHANGELOG_FAILED_TITLE,
  CHANGELOG_LOADING,
  CHANGELOG_PANEL_TITLE,
  CHANGELOG_RETRY,
  type ChangelogEntry,
} from "./changelogContent";

afterEach(cleanup);

const PANEL_SELECTOR = '[data-action-ui-id="changelog.panel"]';
const CLOSE_SELECTOR = '[data-action-ui-id="changelog.panel.close"]';
const HELP_ACTION_SELECTOR = '[data-action-ui-id="changelog.panel.help"]';
const RETRY_SELECTOR = '[data-action-ui-id="changelog.panel.retry"]';

/** 两条真形状的条目（字段照 `changelog.json` 的条目形状：版本／日期／副题／逐条）。 */
const ENTRIES: readonly ChangelogEntry[] = [
  {
    version: "v0.1.0",
    date: "2026-10-14",
    subtitle: "顶栏多了更新日志",
    changelog: ["「支持」菜单里能翻到每次更新", "没有记录的时候也会说清楚"],
  },
  {
    version: "v0.0.9",
    date: "2026-10-13",
    subtitle: "搜索接上项目与媒体",
    changelog: ["搜索框能搜到项目名"],
  },
];

/** 永不落定的 loader —— 专门用来停在加载态（不是"忘了解析"，是不许它解析）。 */
function pendingLoader(): Promise<readonly ChangelogEntry[]> {
  return new Promise(() => {});
}

/** waitFor 只在**抛错**时重试——查找助手必须带断言，否则"还没渲染"会被当成"找到了 null"。 */
async function findInDocument(selector: string): Promise<HTMLElement> {
  return waitFor(() => {
    const el = document.querySelector(selector);
    expect(el, selector).not.toBeNull();
    return el as HTMLElement;
  });
}

describe("更新日志面板：外壳语义（与「使用说明」同款）", () => {
  it("关着的时候也在 DOM 里、标了 aria-hidden、不可点（非模态浮层）", async () => {
    render(<ChangelogPanel open={false} onOpenChange={() => {}} />);
    const shell = await findInDocument(PANEL_SELECTOR);
    expect(shell.getAttribute("aria-hidden")).toBe("true");
    expect(shell.hasAttribute("data-open")).toBe(false);
    expect(shell.className).toContain("pointer-events-none");
  });

  it("打开时：aria-hidden 翻成 false、挂上 data-open、可点", async () => {
    render(<ChangelogPanel open onOpenChange={() => {}} />);
    const shell = await findInDocument(PANEL_SELECTOR);
    expect(shell.getAttribute("aria-hidden")).toBe("false");
    expect(shell.hasAttribute("data-open")).toBe(true);
    expect(shell.className).not.toContain("pointer-events-none");
  });

  it("关着的时候连 `inert` 一起挂上——关着的面板不进 Tab 序（axe `aria-hidden-focus`）", async () => {
    // 与「使用说明」同一发：`aria-hidden` 不摘 Tab 序（同一处旧疾），`inert` 才摘；
    // 两块弹出位共用 `panelShell.ts` 的同一条隐藏属性（见那里的 Why）。
    // 牙：从 `floatingPanelHiddenProps` 拿掉 `inert` ⇒ 当场红。
    render(<ChangelogPanel open={false} onOpenChange={() => {}} />);
    const shell = await findInDocument(PANEL_SELECTOR);
    expect(shell.hasAttribute("inert")).toBe(true);
    expect(shell.getAttribute("aria-hidden")).toBe("true");
  });

  it("开着的时候 `inert` 摘掉（面板里的钮要能 Tab 到、能点）", async () => {
    render(<ChangelogPanel open onOpenChange={() => {}} />);
    const shell = await findInDocument(PANEL_SELECTOR);
    expect(shell.hasAttribute("inert")).toBe(false);
  });

  it("portal 到 document.body（与说明书同一条挂法）", () => {
    const { container } = render(<ChangelogPanel open onOpenChange={() => {}} />);
    expect(container.querySelector(PANEL_SELECTOR)).toBeNull();
    expect(document.body.querySelector(PANEL_SELECTOR)).not.toBeNull();
  });

  it("关闭钮 ⇒ onOpenChange(false)", async () => {
    const onOpenChange = vi.fn();
    render(<ChangelogPanel open onOpenChange={onOpenChange} />);
    fireEvent.click(await findInDocument(CLOSE_SELECTOR));
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it("Escape ⇒ onOpenChange(false)；关着的时候按 Escape 不发", async () => {
    const onOpenChange = vi.fn();
    const { unmount } = render(<ChangelogPanel open onOpenChange={onOpenChange} />);
    await findInDocument(PANEL_SELECTOR);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onOpenChange).toHaveBeenCalledWith(false);
    unmount();

    const closedHandler = vi.fn();
    render(<ChangelogPanel open={false} onOpenChange={closedHandler} />);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(closedHandler).not.toHaveBeenCalled();
  });
});

describe("更新日志面板：三态（加载／失败／空）", () => {
  it("加载态：loader 没落定时出加载文案（role=status，不是空白面板）", async () => {
    render(<ChangelogPanel open onOpenChange={() => {}} load={pendingLoader} />);
    const status = await findInDocument('[role="status"]');
    expect(status.textContent).toContain(CHANGELOG_LOADING);
  });

  it("失败态：role=alert ＋ 失败标题 ＋ 原话 ＋ 重试钮；点重试走第二次取数（成功则内容出来）", async () => {
    const load = vi
      .fn<() => Promise<readonly ChangelogEntry[]>>()
      .mockRejectedValueOnce(new Error("取数口炸了"))
      .mockResolvedValueOnce(ENTRIES);
    render(<ChangelogPanel open onOpenChange={() => {}} load={load} />);

    const alert = await findInDocument('[role="alert"]');
    expect(alert.textContent).toContain(CHANGELOG_FAILED_TITLE);
    // 失败不许静默：后端/网络那句原话要上屏（工程底线 7）。
    expect(alert.textContent).toContain("取数口炸了");
    // 重试钮按它自己的名字找得到（不是靠样式/位置）。
    expect((await findInDocument(RETRY_SELECTOR)).textContent).toContain(CHANGELOG_RETRY);

    fireEvent.click(await findInDocument(RETRY_SELECTOR));
    await waitFor(() => expect(load).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(document.body.textContent).toContain(ENTRIES[0].subtitle));
  });

  it("空态：出标题 ＋ 说明 ＋ 建议操作；不摆任何假条目", async () => {
    const onOpenHelp = vi.fn();
    render(
      <ChangelogPanel open onOpenChange={() => {}} load={() => Promise.resolve([])} onOpenHelp={onOpenHelp} />,
    );
    await waitFor(() => expect(document.body.textContent).toContain(CHANGELOG_EMPTY_TITLE));
    fireEvent.click(await findInDocument(HELP_ACTION_SELECTOR));
    expect(onOpenHelp).toHaveBeenCalledTimes(1);
  });

  it("收起时焦点若还在面板里 ⇒ 把它挪出去（真机逮到：Chromium 拒掉带焦点的 aria-hidden）", async () => {
    // 起源＝2026-10-14 真机实测的那条警告：
    // `Blocked aria-hidden on an element because its descendant retained focus`
    // ——面板靠 aria-hidden 收，焦点留着就"关"不干净（对读屏仍是开着的）。
    // 修法在 `panelShell.ts` 的 `usePanelFocusRelease`；这条钉住它别被后来人改回去。
    const load = () => Promise.resolve<readonly ChangelogEntry[]>([]);
    const { rerender } = render(
      <ChangelogPanel open onOpenChange={() => {}} load={load} onOpenHelp={() => {}} />,
    );
    const helpButton = await findInDocument(HELP_ACTION_SELECTOR);
    helpButton.focus();
    expect(document.activeElement).toBe(helpButton);

    rerender(<ChangelogPanel open={false} onOpenChange={() => {}} load={load} onOpenHelp={() => {}} />);
    await waitFor(() => expect(document.activeElement).not.toBe(helpButton));
  });

  it("空态的建议操作缺省不渲染（没给出口就不摆一颗点了没反应的钮）", () => {
    render(<ChangelogPanel open onOpenChange={() => {}} load={() => Promise.resolve([])} />);
    expect(document.querySelector(HELP_ACTION_SELECTOR)).toBeNull();
  });
});

describe("更新日志面板：有内容时的四件", () => {
  it("日期／版本／副题／逐条——按取数顺序（新在前）全出得来", async () => {
    render(<ChangelogPanel open onOpenChange={() => {}} load={() => Promise.resolve(ENTRIES)} />);
    await waitFor(() => expect(document.body.textContent).toContain(ENTRIES[0].subtitle));
    const shown = document.body.textContent ?? "";
    for (const entry of ENTRIES) {
      expect(shown).toContain(entry.version);
      expect(shown).toContain(entry.date);
      expect(shown).toContain(entry.subtitle);
      for (const line of entry.changelog) expect(shown).toContain(line);
    }
    // 新在前：第一条副题要排在第二条前面（面板顶上是最近一版）。
    expect(shown.indexOf(ENTRIES[0].subtitle)).toBeLessThan(shown.indexOf(ENTRIES[1].subtitle));
  });

  it("面板标题常驻（开着时看得见）", async () => {
    render(<ChangelogPanel open onOpenChange={() => {}} load={() => Promise.resolve(ENTRIES)} />);
    await waitFor(() => expect(document.body.textContent).toContain(CHANGELOG_PANEL_TITLE));
  });
});

describe("更新日志面板：出口面清单（与说明书同一条规矩）", () => {
  it("面板文案不带内部坐标／外部产品代称／黑话（逐态过一遍）", async () => {
    // 三态各扫一遍：文案常量是各自分支渲染的，只扫一态会漏。
    const cases: Array<() => Promise<readonly ChangelogEntry[]>> = [
      () => Promise.resolve(ENTRIES),
      () => Promise.resolve([]),
      () => Promise.reject(new Error("boom")),
    ];
    for (const load of cases) {
      const { unmount } = render(<ChangelogPanel open onOpenChange={() => {}} load={load} />);
      await waitFor(() => expect(document.querySelector(PANEL_SELECTOR)).not.toBeNull());
      const shown = document.body.textContent ?? "";
      expect(shown).not.toMatch(/[BGMR]:\d/);
      expect(shown).not.toContain("MiniMax");
      unmount();
    }
  });
});
