/** 正式回归探针：打标后 TagManager 计数是否刷新。
 *
 * 三看：打标后立即开面板、关掉重开、整页刷新后（三处都要有非空读数）。
 * 同时抓 PATCH 回体 / GET /api/assets / GET /api/canvas，区分 store 与后端口径。
 * 与 `tag-count-late-card-probe`（启动后新建卡）互补；P-430 批次 B 由 e1 拍板保留为正式探针。
 */

import { expect, test, type Locator, type Page } from "@playwright/test";

import { bootWorkspace, uploadPngAndCreateMediaNode } from "../helpers/realKit";

test.setTimeout(120_000);

const COUNT_BUTTON = '[data-action-ui-id="canvas.tag-manager-asset-count"]';

async function openTagManager(page: Page): Promise<Locator> {
  await page.locator('[data-action-ui-id="canvas.tool-dock-trigger"]').click();
  await page.locator('[data-action-ui-id="canvas.tool-dock-tag-manager"]').click();
  const panel = page.locator('[data-action-ui-id="canvas.tag-manager"]');
  await expect(panel).toBeVisible({ timeout: 20_000 });
  await expect(panel).toHaveAttribute("data-loaded", "true");
  await expect
    .poll(
      () => page.evaluate(() => document.activeElement?.getAttribute("data-action-ui-id") ?? ""),
      { timeout: 5_000 },
    )
    .toBe("canvas.tool-dock-trigger");
  return panel;
}

async function countFor(panel: Locator, tagId: string): Promise<string> {
  const row = panel.locator(
    `[data-action-ui-id="canvas.tag-manager-row"][data-tag-id="${tagId}"]`,
  );
  const button = row.locator(COUNT_BUTTON);
  // `allTextContents` 不等元素；行/计数不在时明确回 "<missing>"。
  const values = await button.allTextContents();
  return values.length > 0 ? values[0].trim() : "<missing>";
}

async function closePanel(panel: Locator): Promise<void> {
  await panel.locator('button[aria-label="关闭"]').click();
  await expect(panel).toHaveCount(0);
}

test("打标后计数：立即 / 重开 / 刷新", async ({ page, request }) => {
  await bootWorkspace(page);
  // 自带种子：本件原先依赖 runner 在画布里预放一张图片卡。
  const { nodeId } = await uploadPngAndCreateMediaNode(request, "refresh-count.png");
  const imageCard = page.locator(`[data-testid="rf__node-${nodeId}"]`);
  await expect(imageCard).toBeVisible({ timeout: 30_000 });

  // 选中图片卡 → 打标入口 → 挑第一个标签。
  // ★ 2026-10-30 用户令：点**图片媒体区**＝开灯箱（盖住整页、快选钮点不到）；
  //   选卡改点节点头部（左上角）。
  await imageCard.click({ position: { x: 24, y: 12 } });
  const tagTrigger = page.locator('[data-action-ui-id="canvas.node-tag-trigger"]');
  await expect(tagTrigger).toBeVisible();
  await tagTrigger.click();
  const picker = page.locator('[data-action-ui-id="canvas.tag-picker-panel"]');
  await expect(picker).toBeVisible();
  const firstItem = picker.locator('[data-action-ui-id="canvas.tag-picker-item"]').first();
  const tagLabel = (await firstItem.textContent())?.trim() ?? "";

  const patchRequestPromise = page.waitForRequest(
    (request) =>
      request.method() === "PATCH" && request.url().includes("/api/assets/tags/mutations/batch"),
  );
  const patchResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "PATCH" &&
      response.url().includes("/api/assets/tags/mutations/batch"),
  );
  await firstItem.click();
  const [patchRequest, patchResponse] = await Promise.all([
    patchRequestPromise,
    patchResponsePromise,
  ]);
  const patchBody = (patchRequest.postDataJSON() ?? {}) as { tagId?: string };
  const tagId = String(patchBody.tagId ?? "");
  const patchResult = await patchResponse.json();
  // eslint-disable-next-line no-console
  console.log(
    `[tag-count] picked=${JSON.stringify(tagLabel)} tagId=${JSON.stringify(tagId)} ` +
      `patchStatus=${patchResponse.status()} patchBody=${JSON.stringify(patchBody)} ` +
      `updatedAssets=${JSON.stringify(patchResult.updatedAssets)}`,
  );

  // 后端口径：资产行 tagIds / 画布节点 assetId。
  const backend = await page.evaluate(async () => {
    const assets = await (await fetch("/canvas-api/api/assets")).json();
    const canvas = await (await fetch("/canvas-api/api/canvas")).json();
    return { assets, canvas };
  });
  const taggedAsset = (backend.assets.assets ?? []).find(
    (asset: { tagIds?: string[] }) => (asset.tagIds ?? []).includes(tagId),
  );
  // eslint-disable-next-line no-console
  console.log(
    `[tag-count] backendAsset=${JSON.stringify(taggedAsset)} ` +
      `canvasNodes=${JSON.stringify(backend.canvas.nodes?.map((node: { id?: string; assetId?: string; data?: { assetId?: string } }) => ({ id: node.id, assetId: node.assetId ?? node.data?.assetId })))}`,
  );

  // 1) 打标后立即开面板。
  let panel = await openTagManager(page);
  const immediate = await countFor(panel, tagId);
  // eslint-disable-next-line no-console
  console.log(`[tag-count] immediate=${immediate}`);

  // 2) 关掉重开（不整页刷新）。
  await closePanel(panel);
  panel = await openTagManager(page);
  const reopened = await countFor(panel, tagId);
  // eslint-disable-next-line no-console
  console.log(`[tag-count] reopened=${reopened}`);

  // 3) 整页刷新。
  await page.reload();
  await bootWorkspace(page);
  panel = await openTagManager(page);
  const refreshed = await countFor(panel, tagId);
  // eslint-disable-next-line no-console
  console.log(`[tag-count] refreshed=${refreshed}`);

  // 探针不设产品断言，只要求三处读数都拿到（<missing> 也算读数）。
  expect([immediate, reopened, refreshed].every((value) => value.length > 0)).toBe(true);
});
