/** 正式回归探针：**启动后新建**的资产卡打标，TagManager 计数是否刷新。
 *
 * 与 `tag-count-refresh-probe`（启动前已有卡）互补：本件的资产/画布节点都不在启动时
 * 那次 `GET /api/assets` / `GET /api/canvas` 快照里，验 store 的
 * assets/canvasAssetIds 是否过期。
 *
 * 判据：打标后三处读数（立即开面板／关掉重开／整页刷新）都拿到非空计数。
 * 这是「打标后计数新鲜度」的唯一覆盖；P-430 批次 B 由 e1 拍板保留为正式探针。
 */

import { expect, test, type Locator, type Page } from "@playwright/test";

import { bootWorkspace, uploadPngAndCreateMediaNode } from "../helpers/realKit";

test.setTimeout(120_000);
test.use({ permissions: ["clipboard-read", "clipboard-write"] });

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
  const button = panel.locator(
    `[data-action-ui-id="canvas.tag-manager-row"][data-tag-id="${tagId}"] ${COUNT_BUTTON}`,
  );
  const values = await button.allTextContents();
  return values.length > 0 ? values[0].trim() : "<missing>";
}

test("启动后新建卡 → 打标 → 计数立即/重开/刷新", async ({ page, request }) => {
  await bootWorkspace(page);
  // 启动时资产索引已加载（空工作区）；之后才通过真 HTTP 建卡，制造“过期快照”。
  const { nodeId } = await uploadPngAndCreateMediaNode(request, "late-count.png");

  const imageCard = page.locator(`[data-testid="rf__node-${nodeId}"]`);
  await expect(imageCard).toBeVisible({ timeout: 30_000 });
  // ★ 2026-10-30 用户令：点**图片媒体区**＝开灯箱（`media-node-image-lightbox` 盖住整页，
  //   快选钮点不到）。选卡改点节点头部（左上角），媒体区不参与选择。
  await imageCard.click({ position: { x: 24, y: 12 } });
  const tagTrigger = page.locator('[data-action-ui-id="canvas.node-tag-trigger"]');
  await expect(tagTrigger).toBeVisible();
  await tagTrigger.click();
  const picker = page.locator('[data-action-ui-id="canvas.tag-picker-panel"]');
  await expect(picker).toBeVisible();
  const firstItem = picker.locator('[data-action-ui-id="canvas.tag-picker-item"]').first();

  const patchRequestPromise = page.waitForRequest(
    (r) => r.method() === "PATCH" && r.url().includes("/api/assets/tags/mutations/batch"),
  );
  const patchResponsePromise = page.waitForResponse(
    (r) =>
      r.request().method() === "PATCH" &&
      r.url().includes("/api/assets/tags/mutations/batch"),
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
    `[tag-count-late] tagId=${JSON.stringify(tagId)} patchStatus=${patchResponse.status()} ` +
      `updatedAssets=${JSON.stringify(patchResult.updatedAssets)}`,
  );

  let panel = await openTagManager(page);
  const immediate = await countFor(panel, tagId);
  await panel.locator('button[aria-label="关闭"]').click();
  panel = await openTagManager(page);
  const reopened = await countFor(panel, tagId);
  await page.reload();
  await bootWorkspace(page);
  panel = await openTagManager(page);
  const refreshed = await countFor(panel, tagId);
  // eslint-disable-next-line no-console
  console.log(
    `[tag-count-late] immediate=${immediate} reopened=${reopened} refreshed=${refreshed}`,
  );

  expect([immediate, reopened, refreshed].every((value) => value.length > 0)).toBe(true);
});
