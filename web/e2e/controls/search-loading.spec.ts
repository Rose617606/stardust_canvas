/**
 * U8 数据态矩阵：全局搜索 loading（2026-10-20，2c）。
 *
 * 判据：输入一个必然无命中的查询，11 路搜索腿全部延迟 1.5s；在结果为空且请求未回时，
 * `CanvasSearchDialog` 必须显示「搜索中」而不是空白/空态。只延迟 200，不伪造 4xx/5xx。
 */

import { expect, test } from "@playwright/test";
import { requireEnvOrSkip } from "../helpers/envGate";

const BASE_URL = requireEnvOrSkip("E2E_BASE_URL", "拒绝猜测真栈入口").replace(/\/+$/, "");

const TRIGGER = '[data-action-ui-id="global-search.trigger"]';
const DIALOG = '[data-action-ui-id="global-search.dialog"]';
const INPUT = '[data-action-ui-id="global-search.input"]';
const QUERY = `r644-no-hit-${Date.now().toString(36)}`;

test("【搜索·数据态】loading：11 路请求延迟 1.5s → 「搜索中」上屏", async ({
  page,
}) => {
  await page.goto(`${BASE_URL}/#/workspace`, { waitUntil: "domcontentloaded" });
  await expect(page.locator(".react-flow")).toBeVisible({ timeout: 30_000 });
  await page.locator(TRIGGER).click();
  const dialog = page.locator(DIALOG);
  await expect(dialog).toBeVisible({ timeout: 10_000 });
  await expect(page.locator(INPUT)).toBeFocused();

  // 开面默认组已落地后再挂延迟，避免把默认组请求也算进 loading 断言。
  await page.route("**/api/**", async (route) => {
    if (route.request().method() !== "GET") {
      await route.continue();
      return;
    }
    await new Promise((resolve) => setTimeout(resolve, 1_500));
    await route.continue();
  });

  await page.locator(INPUT).fill(QUERY);
  await expect(dialog.getByText("搜索中", { exact: true })).toBeVisible({
    timeout: 10_000,
  });
});
