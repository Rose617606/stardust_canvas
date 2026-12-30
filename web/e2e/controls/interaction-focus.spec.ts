/**
 * U8 控件 e2e：对话框的 Tab 顺序／焦点陷阱／焦点返还（2026-10-20，2c）。
 *
 * 覆盖两个族：
 * 1. 自绘对话框 `create-project-dialog`（`ProjectsPanel.tsx:367-414`）——
 *    产品当前无 Tab 陷阱、无 Escape 关闭/焦点返还，预期红；
 * 2. Radix 对话框 `global-search.dialog`——Tab 陷阱预期绿；Escape 焦点返还
 *    当前红（P-121 第四格，产品缺口：外层卸载未触发 Radix 的焦点恢复）。
 *
 * 判据（行业默认）：
 * - 打开后初始焦点进入对话框；
 * - 焦点在最后一个控件时按 Tab 回到对话框内第一个控件，不逃到背景页；
 * - Escape 关闭后焦点回到触发钮。
 *
 * 真实环境：真 `server.entry.main` + 真 vite 代理；不 mock、不 `page.route`、
 * 不写产品数据（本文件只读页面与键盘）。
 */

import { expect, test, type Page } from "@playwright/test";
import { requireEnvOrSkip } from "../helpers/envGate";

const BASE_URL = requireEnvOrSkip("E2E_BASE_URL", "拒绝猜测真栈入口").replace(/\/+$/, "");

test.setTimeout(120_000);

const PROJECTS_TRIGGER = '[data-action-ui-id="projects-create-open"]';
const PROJECTS_DIALOG = '[data-action-ui-id="create-project-dialog"]';
const PROJECTS_INPUT = '[data-action-ui-id="create-project-name-input"]';
const PROJECTS_SUBMIT = '[data-action-ui-id="create-project-submit"]';

const SEARCH_TRIGGER = '[data-action-ui-id="global-search.trigger"]';
const SEARCH_DIALOG = '[data-action-ui-id="global-search.dialog"]';
const SEARCH_INPUT = '[data-action-ui-id="global-search.input"]';

async function activeInside(page: Page, selector: string): Promise<boolean> {
  return page.evaluate((rootSelector) => {
    const root = document.querySelector(rootSelector);
    const active = document.activeElement;
    return root !== null && active !== null && root.contains(active);
  }, selector);
}

async function openProjectsDialog(page: Page): Promise<void> {
  await page.goto(`${BASE_URL}/#/projects`, { waitUntil: "domcontentloaded" });
  await expect(page.locator(PROJECTS_TRIGGER)).toBeVisible({ timeout: 30_000 });
  await page.locator(PROJECTS_TRIGGER).click();
  await expect(page.locator(PROJECTS_DIALOG)).toBeVisible();
}

async function openSearchDialog(page: Page): Promise<void> {
  await page.goto(`${BASE_URL}/#/workspace`, { waitUntil: "domcontentloaded" });
  await expect(page.locator(".react-flow")).toBeVisible({ timeout: 30_000 });
  await page.locator(SEARCH_TRIGGER).click();
  await expect(page.locator(SEARCH_DIALOG)).toBeVisible({ timeout: 10_000 });
  await expect(page.locator(SEARCH_INPUT)).toBeFocused();
}

// ── 自绘对话框：当前产品缺口（预期红）────────────────────────────────────

test("【U8·项目】打开新建框后初始焦点在名称输入", async ({ page }) => {
  await openProjectsDialog(page);

  await expect(page.locator(PROJECTS_INPUT)).toBeFocused();
});

test("【U8·项目】焦点在提交钮按 Tab 不逃出对话框，回到名称输入", async ({ page }) => {
  await openProjectsDialog(page);
  const input = page.locator(PROJECTS_INPUT);
  // 提交钮在名字为空时是 disabled，disabled 元素不能接收焦点；先填名解锁。
  await input.fill("focus-check");
  const submit = page.locator(PROJECTS_SUBMIT);
  await expect(submit).toBeEnabled();
  await submit.focus();

  await page.keyboard.press("Tab");

  await expect
    .poll(() => activeInside(page, PROJECTS_DIALOG), {
      timeout: 3_000,
      message: "Tab 后焦点逃出了 create-project-dialog",
    })
    .toBe(true);
  await expect(page.locator(PROJECTS_INPUT)).toBeFocused();
});

test("【U8·项目】Escape 关闭新建框并把焦点还给触发钮", async ({ page }) => {
  await openProjectsDialog(page);
  const trigger = page.locator(PROJECTS_TRIGGER);
  const input = page.locator(PROJECTS_INPUT);
  await input.focus();

  await page.keyboard.press("Escape");

  await expect(page.locator(PROJECTS_DIALOG)).toHaveCount(0);
  await expect(trigger).toBeFocused();
});

// ── Radix 对话框：Tab 陷阱绿；Escape 返还当前红（P-121 第四格）──────────

test("【U8·搜索】焦点在框内循环 Tab，不逃出 global-search.dialog", async ({ page }) => {
  await openSearchDialog(page);

  for (let step = 0; step < 25; step += 1) {
    await page.keyboard.press("Tab");
    await expect
      .poll(() => activeInside(page, SEARCH_DIALOG), {
        timeout: 1_000,
        message: `第 ${step + 1} 次 Tab 后焦点逃出了 global-search.dialog`,
      })
      .toBe(true);
  }
});

// 当前红，等 CanvasSearchDialog 修（P-121 第四格）。
test("【U8·搜索】Escape 关闭后焦点回到触发钮", async ({ page }) => {
  await openSearchDialog(page);
  const trigger = page.locator(SEARCH_TRIGGER);

  await page.keyboard.press("Escape");

  await expect(page.locator(SEARCH_DIALOG)).toHaveCount(0);
  await expect(trigger).toBeFocused();
});
