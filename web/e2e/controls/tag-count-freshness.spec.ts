/** P-138 回归：**启动后新建**的资产卡打标，TagManager 计数必须立即变 1。
 *
 * 现状（2026-10-21）：启动时 asset index 快照不含后建卡；`mergeAssetTagIds` 只改已有行，
 * `canvasAssetIds` 也是旧集合 ⇒ immediate/reopened 都是 0，整页刷新才 1。
 * 本用例按正确行为断言，修前红、修后绿。
 */

import { expect, test, type Locator, type Page } from "@playwright/test";

import { GATEWAY_BASE, bootWorkspace } from "../helpers/realKit";

test.setTimeout(120_000);

const PNG_BASE64 =
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=";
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

function countButton(panel: Locator, tagId: string): Locator {
  return panel.locator(
    `[data-action-ui-id="canvas.tag-manager-row"][data-tag-id="${tagId}"] ${COUNT_BUTTON}`,
  );
}

test("P-138：启动后新建卡 → 打标 → 立即计数=1（重开也为 1）", async ({ page, request }) => {
  await bootWorkspace(page);

  // 先让 asset index 在空工作区上加载（这是现状的真实时序）。
  const upload = await request.post(`${GATEWAY_BASE}/api/upload`, {
    multipart: {
      file: {
        name: "p138-fresh.png",
        mimeType: "image/png",
        buffer: Buffer.from(PNG_BASE64, "base64"),
      },
    },
  });
  expect(upload.status()).toBe(201);
  const uploaded = (await upload.json()) as { relative?: string };
  const relative = uploaded.relative ?? "";
  expect(relative, "upload 回体缺 relative").not.toBe("");

  const media = await request.post(`${GATEWAY_BASE}/api/canvas/media-node`, {
    data: { assetPath: relative, position: { x: 220, y: 180 } },
  });
  expect(media.status()).toBe(201);
  const mediaBody = (await media.json()) as { nodeId?: unknown };
  const mediaNodeId = typeof mediaBody.nodeId === "string" ? mediaBody.nodeId : "";
  expect(mediaNodeId, "media-node 回体缺 nodeId").not.toBe("");

  const imageCard = page.locator(`[data-testid="rf__node-${mediaNodeId}"]`);
  await expect(imageCard).toBeVisible({ timeout: 30_000 });
  // ★ 2026-10-30 用户令：点**图片媒体区**会开灯箱，盖住打标入口；选卡点节点头部。
  await imageCard.click({ position: { x: 24, y: 12 } });
  await page.locator('[data-action-ui-id="canvas.node-tag-trigger"]').click();
  const picker = page.locator('[data-action-ui-id="canvas.tag-picker-panel"]');
  await expect(picker).toBeVisible();

  // ★ 用**本次唯一的标签**：标签册是持久的，直接点第一个标签会数到别的资产的历史打标，
  //   「立即计数=1」就不成立（跨跑必红）。新建关键词 → 顺手贴到本卡。
  const uniqueTag = `刷${Date.now().toString(36).slice(-4)}`;
  await picker.locator('[data-action-ui-id="canvas.node-tag-create"]').click();
  const createInput = picker.locator('[data-action-ui-id="canvas.node-tag-create-input"]');
  await expect(createInput).toBeVisible();
  await createInput.fill(uniqueTag);

  const patchRequest = page.waitForRequest(
    (r) => r.method() === "PATCH" && r.url().includes("/api/assets/tags/mutations/batch"),
  );
  const patchResponse = page.waitForResponse(
    (r) =>
      r.request().method() === "PATCH" &&
      r.url().includes("/api/assets/tags/mutations/batch"),
  );
  await createInput.press("Enter");
  const request_ = await patchRequest;
  const response_ = await patchResponse;
  expect(response_.status()).toBe(200);
  const tagId = String(
    ((request_.postDataJSON() ?? {}) as { tagId?: string }).tagId ?? "",
  );
  expect(tagId, "PATCH 体缺 tagId").not.toBe("");

  let panel = await openTagManager(page);
  await expect
    .poll(() => countButton(panel, tagId).textContent(), {
      timeout: 5_000,
      message: "P-138：打标后立即计数应为 1",
    })
    .toBe("1");

  await panel.locator('button[aria-label="关闭"]').click();
  panel = await openTagManager(page);
  await expect
    .poll(() => countButton(panel, tagId).textContent(), {
      timeout: 5_000,
      message: "P-138：关掉重开计数也应为 1（store 不应只在 idle 拉取）",
    })
    .toBe("1");
});
