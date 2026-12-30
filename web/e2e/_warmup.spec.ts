/** 批次 A 的 Vite 预热探针（临时件，跑完删；不计入任何 gap 路结果）。 */
import { expect, test } from "@playwright/test";

test.setTimeout(180_000);

test("预热：起页并等壳渲染", async ({ page }) => {
  await page.goto("/#/workspace");
  await expect(page.locator('[data-action-ui-id="global-search.trigger"]')).toBeVisible({
    timeout: 150_000,
  });
});
