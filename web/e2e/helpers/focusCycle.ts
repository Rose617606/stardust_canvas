/** U8 焦点矩阵共用小件：对话框内 Tab 正/反整圈。 */

import { expect, type Page } from "@playwright/test";

/** 失败时用来写清「焦点实际在哪」，不改变任何断言。 */
export async function activeElementSnapshot(page: Page): Promise<string> {
  return page.evaluate(() => {
    const element = document.activeElement as HTMLElement | null;
    if (element === null) return "null";
    return [
      element.tagName.toLowerCase(),
      `testid=${element.getAttribute("data-testid") ?? ""}`,
      `anchor=${element.getAttribute("data-action-ui-id") ?? ""}`,
      `text=${(element.textContent ?? "").trim().slice(0, 40)}`,
    ].join(" ");
  });
}

export async function activeInside(page: Page, rootSelector: string): Promise<boolean> {
  return page.evaluate((selector) => {
    const root = document.querySelector(selector);
    const active = document.activeElement;
    return root !== null && active !== null && root.contains(active);
  }, rootSelector);
}

/**
 * 把对话框内**当前可见**的可聚焦元素按 DOM 序编号，正走一圈、反走一圈。
 * 返回元素个数；少于 2 直接报错（那不是一个可验证的环）。
 *
 * 判据与 `useDialogFocusTrap` 的选择器同源；`:not([disabled])` 与可见性过滤
 * 让 Radix 的隐藏 input／禁用控件不进入环。
 */
export async function assertTabCycle(page: Page, rootSelector: string): Promise<number> {
  const count = await page.evaluate((selector) => {
    const root = document.querySelector(selector);
    if (root === null) throw new Error(`dialog not found: ${selector}`);
    const nodes = Array.from(
      root.querySelectorAll<HTMLElement>(
        'a[href],button:not([disabled]),input:not([disabled]),textarea:not([disabled]),' +
          'select:not([disabled]),[contenteditable="true"],[tabindex]:not([tabindex="-1"])',
      ),
    ).filter(
      (node) =>
        node.getClientRects().length > 0 &&
        getComputedStyle(node).visibility !== "hidden",
    );
    nodes.forEach((node, index) => {
      node.setAttribute("data-focus-cycle-index", String(index));
    });
    return nodes.length;
  }, rootSelector);

  expect(count, `${rootSelector} 内可聚焦元素不足 2 个，无法验证 Tab 环`).toBeGreaterThanOrEqual(2);

  const at = (index: number) =>
    page.locator(`${rootSelector} [data-focus-cycle-index="${index}"]`);

  await at(0).focus();
  for (let step = 1; step <= count; step += 1) {
    await page.keyboard.press("Tab");
    const actual = await activeElementSnapshot(page);
    await expect(at(step % count), `正序第 ${step} 跳；实际焦点=${actual}`).toBeFocused();
  }

  await at(0).focus();
  for (let step = 1; step <= count; step += 1) {
    await page.keyboard.press("Shift+Tab");
    const expected = (count - (step % count)) % count;
    const actual = await activeElementSnapshot(page);
    await expect(at(expected), `反序第 ${step} 跳；实际焦点=${actual}`).toBeFocused();
  }

  return count;
}
