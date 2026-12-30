/** 顶栏「中英」的行为契约（2026-10-13 包10 枪2；2026-10-18 P-01 诚实化订正）。
 *
 * 钉五件事：① icon-only 触发钮带 `aria-label`；② 两档＝常量表的中文/English（不另起词），
 * ✓ 按**实际界面语言**标（本版本恒为中文）；③ 选 English/中文 分别 POST **语言值**
 * （en／zh-Hans——`toStardustLang` 的映射是契约，不是实现细节；English 仍记录偏好，写链同格）；
 * ④ 状态行只说「已经记下：…（界面仍为中文）」，**不许**说「已应用」（P-01：全仓无 i18n
 * 字符串层，界面不会翻）；⑤ English 档带 `aria-disabled` ＋ 可见说明「这一版的界面只有中文」。
 * 成功与失败都在**菜单里的状态行**说清（菜单点选不关，反馈不丢）。
 * client 一律注入假实现——本件不碰网。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { TopbarLanguageMenu } from "./TopbarLanguageMenu";
import type { MiscClient } from "../misc/miscApi";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const TRIGGER_SELECTOR = '[data-action-ui-id="topbar.language-trigger"]';

async function findInDocument(selector: string): Promise<HTMLElement> {
  return waitFor(() => {
    const el = document.querySelector(selector);
    expect(el, selector).not.toBeNull();
    return el as HTMLElement;
  });
}

function makeClient(
  setLanguage: MiscClient["setLanguage"] = vi.fn(async (locale: string) => ({ ok: true, lang: locale })),
): MiscClient {
  return { setLanguage } as unknown as MiscClient;
}

function openMenu(container: HTMLElement): void {
  fireEvent.keyDown(container.querySelector(TRIGGER_SELECTOR) as HTMLElement, { key: "Enter" });
}

describe("TopbarLanguageMenu", () => {
  it("icon-only 触发钮带 aria-label=语言；两档来自常量表、缺省 zh 打 ✓", async () => {
    const { container } = render(<TopbarLanguageMenu client={makeClient()} />);
    const trigger = container.querySelector(TRIGGER_SELECTOR) as HTMLElement;
    expect(trigger.getAttribute("aria-label")).toBe("语言");

    openMenu(container);
    const zh = await findInDocument('[data-action-ui-id="topbar.language-zh"]');
    const en = await findInDocument('[data-action-ui-id="topbar.language-en"]');
    expect(zh.textContent).toContain("中文");
    expect(zh.textContent).toContain("✓");
    expect(en.textContent).toContain("English");
    expect(en.textContent).not.toContain("✓");
    // P-01 诚实化：English 档标为暂不可用（aria-disabled ＋ 可见说明），中文档仍可用。
    expect(en.getAttribute("aria-disabled")).toBe("true");
    expect(zh.getAttribute("aria-disabled")).toBeNull();
    expect(document.querySelector('[data-testid="topbar.language-en-note"]')?.textContent).toBe(
      "（这一版的界面只有中文）",
    );
  });

  it("选 English ⇒ POST 语言值 en（记录偏好）；状态行只说已记录、✓ 仍留在中文", async () => {
    const setLanguage = vi.fn(async (locale: string) => ({ ok: true, lang: locale }));
    const { container } = render(<TopbarLanguageMenu client={makeClient(setLanguage)} />);
    openMenu(container);
    fireEvent.click(await findInDocument('[data-action-ui-id="topbar.language-en"]'));

    await waitFor(() => expect(setLanguage).toHaveBeenCalledWith("en"));
    await waitFor(() =>
      expect(document.querySelector('[data-testid="topbar-language-status"]')?.textContent).toBe(
        "已经记下：English（界面仍为中文）",
      ),
    );
    // P-01：界面没有切换能力 ⇒ 不许说「已应用」，勾选态按**实际界面语言**留在中文。
    expect(
      document.querySelector('[data-testid="topbar-language-status"]')?.textContent,
    ).not.toContain("已应用");
    expect(
      (await findInDocument('[data-action-ui-id="topbar.language-en"]')).textContent,
    ).not.toContain("✓");
    expect(
      (await findInDocument('[data-action-ui-id="topbar.language-zh"]')).textContent,
    ).toContain("✓");
  });

  it("选中文 ⇒ POST 语言值 zh-Hans（toStardustLang 的映射是契约）；状态行说已记录", async () => {
    const setLanguage = vi.fn(async (locale: string) => ({ ok: true, lang: locale }));
    const { container } = render(<TopbarLanguageMenu client={makeClient(setLanguage)} />);
    openMenu(container);
    // 先切到 English（让中文不是当前档，点击才是一次真实的切换）
    fireEvent.click(await findInDocument('[data-action-ui-id="topbar.language-en"]'));
    await waitFor(() => expect(setLanguage).toHaveBeenCalledWith("en"));
    fireEvent.click(await findInDocument('[data-action-ui-id="topbar.language-zh"]'));
    await waitFor(() => expect(setLanguage).toHaveBeenCalledWith("zh-Hans"));
    await waitFor(() =>
      expect(document.querySelector('[data-testid="topbar-language-status"]')?.textContent).toBe(
        "已经记下：中文（界面仍为中文）",
      ),
    );
    expect(
      document.querySelector('[data-testid="topbar-language-status"]')?.textContent,
    ).not.toContain("已应用");
  });

  it("后端拒绝 ⇒ 状态行如实报失败、✓ 不动（没设置成功就不许装成功）", async () => {
    const setLanguage = vi.fn(async () => {
      throw new Error("i18n request failed: HTTP 500");
    });
    const { container } = render(<TopbarLanguageMenu client={makeClient(setLanguage)} />);
    openMenu(container);
    fireEvent.click(await findInDocument('[data-action-ui-id="topbar.language-en"]'));

    await waitFor(() =>
      expect(document.querySelector('[data-testid="topbar-language-status"]')?.textContent).toContain(
        "设置失败",
      ),
    );
    // ✓ 仍在 zh（缺省档）——失败不许挪标记。
    expect(
      (await findInDocument('[data-action-ui-id="topbar.language-zh"]')).textContent,
    ).toContain("✓");
  });
});
