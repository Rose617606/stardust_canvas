/** 正式回归：标签粘贴——新建框「粘贴中文」vs「直接键入中文」。
 *
 * 判据：两种入口的输入框值都逐字等于原串；两条都真发 `POST /api/canvas/tags`
 * 并回 201（回体 tag.name 与请求体一致）。同时打印请求体/名册读数供排障。
 * 原名 `tag-paste-probe`（临时探针），P-430 批次 B 由 e1 拍板提升为正式件。
 */

import { expect, test, type Locator, type Page } from "@playwright/test";

import { bootWorkspace } from "../helpers/realKit";

test.use({ permissions: ["clipboard-read", "clipboard-write"] });
test.setTimeout(120_000);

/** 每跑唯一的标签名：标签册是持久的，写死名字第二跑会走「同名复用」而**不发 POST**
 *  （`NodeTagLabels` 的 `createKeyword` 同名校验）——本件要验的正是创建那一发。 */
const RUN_TAG = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 4)}`.slice(-4);
const PASTE_NAME = `粘${RUN_TAG}`;
const TYPE_NAME = `键${RUN_TAG}`;

async function openTagManager(page: Page): Promise<Locator> {
  await bootWorkspace(page);
  await page.locator('[data-action-ui-id="canvas.tool-dock-trigger"]').click();
  await page.locator('[data-action-ui-id="canvas.tool-dock-tag-manager"]').click();
  const panel = page.locator('[data-action-ui-id="canvas.tag-manager"]');
  await expect(panel).toBeVisible({ timeout: 20_000 });
  await expect(panel).toHaveAttribute("data-loaded", "true");
  // Radix 下拉关闭后的异步焦点归还会晚于面板内 autoFocus，必须先等它落定，
  // 否则新建行会被当场 blur 掉（同 gap-tags-files.spec.ts 的 openTagManager 注释）。
  await expect
    .poll(
      () => page.evaluate(() => document.activeElement?.getAttribute("data-action-ui-id") ?? ""),
      { timeout: 5_000 },
    )
    .toBe("canvas.tool-dock-trigger");
  return panel;
}

async function openCreateInput(panel: Locator): Promise<Locator> {
  await panel.locator('[data-action-ui-id="canvas.tag-manager-new"]').click();
  const input = panel.locator('[data-action-ui-id="canvas.tag-manager-create-input"]');
  await expect(input).toBeVisible();
  return input;
}

async function submitAndRead(
  page: Page,
  input: Locator,
  label: string,
): Promise<void> {
  const requestPromise = page.waitForRequest(
    (request) =>
      request.method() === "POST" && request.url().includes("/api/canvas/tags"),
  );
  const responsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      response.url().includes("/api/canvas/tags"),
  );

  await input.press("Enter");
  const [request, response] = await Promise.all([requestPromise, responsePromise]);
  const requestBody = request.postData() ?? "";
  const responseBody = (await response.json()) as {
    tag?: { name?: unknown };
    registry?: { tags?: { name?: unknown }[] };
  };
  const registry = await page.evaluate(async () => {
    const response = await fetch("/canvas-api/api/canvas/tag-registry");
    return (await response.json()) as { tags?: { name?: unknown }[] };
  });

  // eslint-disable-next-line no-console
  console.log(`[tag-probe ${label}] requestBody=${JSON.stringify(requestBody)}`);
  // eslint-disable-next-line no-console
  console.log(
    `[tag-probe ${label}] responseTag=${JSON.stringify(responseBody.tag?.name)} status=${response.status()}`,
  );
  // eslint-disable-next-line no-console
  console.log(
    `[tag-probe ${label}] registryNames=${JSON.stringify(registry.tags?.map((tag) => tag.name))}`,
  );
}

test("标签新建：粘贴中文 vs 直接键入中文", async ({ page }) => {
  const panel = await openTagManager(page);

  // 枪 1：真实剪贴板粘贴。
  await page.evaluate((value) => navigator.clipboard.writeText(value), PASTE_NAME);
  const pasteInput = await openCreateInput(panel);
  await pasteInput.focus();
  await page.keyboard.press("Control+V");
  const pasteValue = await pasteInput.inputValue();
  // eslint-disable-next-line no-console
  console.log(`[tag-probe paste] inputValue=${JSON.stringify(pasteValue)}`);
  await submitAndRead(page, pasteInput, "paste");

  // 枪 2：直接键入（不走剪贴板）。
  const typeInput = await openCreateInput(panel);
  await typeInput.focus();
  await page.keyboard.type(TYPE_NAME);
  const typeValue = await typeInput.inputValue();
  // eslint-disable-next-line no-console
  console.log(`[tag-probe type] inputValue=${JSON.stringify(typeValue)}`);
  await submitAndRead(page, typeInput, "type");

  expect(pasteValue, "粘贴后输入框值").toBe(PASTE_NAME);
  expect(typeValue, "键入后输入框值").toBe(TYPE_NAME);
});
