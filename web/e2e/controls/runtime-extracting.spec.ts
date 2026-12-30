/**
 * P-221 解压阶段进度条 · 控制层最小验证（新文件，不改产品/现有测试）。
 *
 * 口径：**模拟** runtime status（200 回体，非 4xx/5xx；不碰真安装/真下载），
 * 验证偏好页「运行环境」在 `phase=extracting` 时进度条仍可见且阶段文案正确。
 * 若产品回归“解压阶段进度条消失”，本件必须红。
 */
import { test, expect } from "@playwright/test";

const EXTRACTING_STATUS = {
  schemaVersion: 1,
  state: "installing",
  installed: false,
  operation: {
    id: "op-p221-control",
    bundle: "0.0.0-p221-control/win32-x64-intel-xpu",
    phase: "extracting",
    progress: 0.73,
    downloadedBytes: null,
    totalBytes: null,
  },
  paths: {
    installRoot: null,
    venvHome: null,
    manifestPath: null,
    controlRoot: null,
    logsDir: null,
    logPath: null,
  },
  process: { pid: null, baseUrl: null, owned: false, recovered: false },
  health: { ok: null, detail: null },
  generation: { baseUrl: null },
  error: null,
  updatedAt: "2026-10-25T00:00:00.000Z",
};

test.describe("P-221 解压阶段进度", () => {
  test("extracting：进度条可见、阶段文案=解压安装包", async ({ page }) => {
    await page.route("**/api/runtime/comfyui/status", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(EXTRACTING_STATUS),
      });
    });

    await page.goto("/#/preferences");
    await page.locator('[data-shell-page="preferences"]').waitFor({ timeout: 30_000 });
    // P-310：运行环境＋环境自检合并成偏好页「环境」一节。
    await page.getByRole("tab", { name: "环境", exact: true }).click();

    const panel = page.locator('[data-testid="runtime-panel"]');
    await panel.waitFor({ timeout: 30_000 });
    const progress = page.locator('[data-testid="runtime-progress"]');
    await expect(progress).toBeVisible({ timeout: 20_000 });
    await expect(page.locator('[data-testid="runtime-progress-text"]')).toContainText("73%");
    await expect(page.locator('[data-testid="runtime-phase"]')).toContainText(
      "解压安装包",
    );
  });

  test("downloading 阶段：不显示「解压安装包」；进度条仍按 progress 显示（P-221 真实分支）", async ({
    page,
  }) => {
    await page.route("**/api/runtime/comfyui/status", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          ...EXTRACTING_STATUS,
          operation: { ...EXTRACTING_STATUS.operation, phase: "downloading", progress: 0.5 },
        }),
      });
    });

    await page.goto("/#/preferences");
    await page.locator('[data-shell-page="preferences"]').waitFor({ timeout: 30_000 });
    // P-310：运行环境＋环境自检合并成偏好页「环境」一节。
    await page.getByRole("tab", { name: "环境", exact: true }).click();
    const panel = page.locator('[data-testid="runtime-panel"]');
    await panel.waitFor({ timeout: 30_000 });

    await expect(page.locator('[data-testid="runtime-phase"]')).toContainText(
      "下载安装包",
    );
    await expect(page.locator('[data-testid="runtime-phase"]')).not.toContainText(
      "解压安装包",
    );
    // P-221 的真实分支：进度条只认 progress，不跟 phase；downloading 有 progress 仍显示。
    await expect(page.locator('[data-testid="runtime-progress"]')).toBeVisible();
    await expect(page.locator('[data-testid="runtime-progress-text"]')).toContainText("50%");
  });
});
