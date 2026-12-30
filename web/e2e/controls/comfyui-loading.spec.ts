/**
 * U8 数据态矩阵最后一格：ComfyUI 流程库 loading（2026-10-20，2c）。
 *
 * 判据：首次加载库清单的 GET 未回前，面板显示「正在加载工作流…」。
 * 真栈；只对 200 响应做 1.5s 延迟，不伪造 4xx/5xx。
 */

import { expect, test } from "@playwright/test";
import { requireEnvOrSkip } from "../helpers/envGate";

const BASE_URL = requireEnvOrSkip("E2E_BASE_URL", "拒绝猜测真栈入口").replace(/\/+$/, "");

test("【流程库·数据态】loading：workflows 延迟 1.5s → 「正在加载工作流…」上屏", async ({
  page,
}) => {
  await page.route("**/api/comfyui/workflows*", async (route) => {
    if (route.request().method() !== "GET") {
      await route.continue();
      return;
    }
    await new Promise((resolve) => setTimeout(resolve, 1_500));
    await route.continue();
  });

  await page.goto(`${BASE_URL}/#/workspace`, { waitUntil: "domcontentloaded" });
  await expect(page.locator('[data-action-ui-id="global-search.trigger"]')).toBeVisible({
    timeout: 30_000,
  });
  await page
    .locator('[data-testid="shell-sidebar"] [data-shell-page-id="workflows"]')
    .click();

  await expect(page.locator('[data-testid="comfyui-library-panel"]')).toBeVisible();
  await expect(
    page.getByText("正在加载工作流…", { exact: true }),
  ).toBeVisible({ timeout: 10_000 });
});
