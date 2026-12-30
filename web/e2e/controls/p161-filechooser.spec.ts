/**
 * P-161 回归（修复后转绿；**测试侧**）：系统文件框打开 ⇒ 菜单先卸载 ⇒ `change` 仍须到 React 根。
 *
 * 候选链（未实测根因，只按现场形状复现次序）：
 * `AddNodeMenu.handleOpenChange(false) -> onClose()`（父级卸载菜单）
 * → `MediaAssetPicker` 的隐藏 `<input type="file">` 随菜单移除
 * → 文件框选完后的 `change` 落不到 React 根 → `onUploadFile` 不被调用
 * → 没有 `POST /api/upload`、也没有 `POST /api/canvas/media-node`
 * （与 Gate B 现场「能选文件、无上传、无建卡」吻合）。
 *
 * 两个用例刻意分开：
 * 1. **对照**：普通 Playwright filechooser（菜单不卸载）——应绿，说明合成
 *    `setFiles` 本身不会触发这条丢失；
 * 2. **回归**：先让菜单走同一条 `onOpenChange(false) -> onClose()` 卸载，再 `setFiles`——
 *    修复后仍能上传/建卡（产品 `a5c6918d` 起绿；修复前红证据见测试班表）。
 *
 * 判据：`POST /api/upload` 与 `POST /api/canvas/media-node` 各至少一发。
 * 修复方向（不在本件做）：文件框回调不能被菜单生命周期切断（输入口挂在菜单外／
 * 关闭前先收口 change）。
 */
import fs from "node:fs";
import path from "node:path";

import { expect, test } from "@playwright/test";

import { bootWorkspace, doubleClickBlankSpot } from "../helpers/realKit";

const PNG_1X1 = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==",
  "base64",
);

function writeFixture(tag: string): string {
  const root = process.env.E2E_ISOLATION_ROOT;
  if (root === undefined || root.trim() === "") {
    throw new Error("E2E_ISOLATION_ROOT is required: refusing to write outside the isolated root");
  }
  const file = path.join(root, `p161-${tag}-${Date.now()}.png`);
  fs.writeFileSync(file, PNG_1X1);
  return file;
}

async function openMediaPanel(page: import("@playwright/test").Page) {
  await bootWorkspace(page);
  const assets = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" &&
      new URL(response.url()).pathname.endsWith("/api/assets"),
    { timeout: 20_000 },
  );
  await doubleClickBlankSpot(page);
  await page.locator('[data-action-ui-id="canvas.menu-add-image"]').click();
  expect((await assets).status()).toBe(200);
  const menu = page.locator('[data-action-ui-id="canvas.add-node-menu"]');
  const pick = page.locator('[data-action-ui-id="asset-picker.upload.pick"]');
  await expect(pick).toBeVisible();
  return { menu, pick };
}

function countUploadAndMediaNode(page: import("@playwright/test").Page) {
  const counts = { uploads: 0, mediaNodes: 0 };
  page.on("request", (request) => {
    if (request.method() !== "POST") return;
    const pathname = new URL(request.url()).pathname;
    if (pathname.endsWith("/api/upload")) counts.uploads += 1;
    if (pathname.endsWith("/api/canvas/media-node")) counts.mediaNodes += 1;
  });
  return counts;
}

test("P-161 对照：普通 filechooser 流程（菜单不卸载）应上传并建卡", async ({ page }) => {
  const fixture = writeFixture("plain");
  const { menu, pick } = await openMediaPanel(page);
  const counts = countUploadAndMediaNode(page);

  const chooserPromise = page.waitForEvent("filechooser");
  await pick.click();
  const chooser = await chooserPromise;
  await chooser.setFiles(fixture);

  await expect.poll(() => counts.uploads, { timeout: 15_000 }).toBeGreaterThan(0);
  await expect.poll(() => counts.mediaNodes, { timeout: 15_000 }).toBeGreaterThan(0);
  await expect(menu).toHaveCount(0, { timeout: 20_000 });

  console.log(
    `[p161][plain] uploads=${String(counts.uploads)} media_nodes=${String(counts.mediaNodes)}`,
  );
});

test("P-161 红测：菜单先卸载（onOpenChange(false) 同路）后，选中的文件仍须上传并建卡", async ({
  page,
}) => {
  const fixture = writeFixture("unmount-first");
  const { menu, pick } = await openMediaPanel(page);
  const counts = countUploadAndMediaNode(page);

  const chooserPromise = page.waitForEvent("filechooser");
  await pick.click();
  const chooser = await chooserPromise;

  // ★ 候选链的次序：文件框打开时页面失焦 ⇒ Radix 的 focusOutside（Escape 走同一条
  //   `onOpenChange(false) -> onClose()`）先关菜单，父级把整棵菜单（含隐藏 input）卸载。
  await page.keyboard.press("Escape");
  await expect(menu).toHaveCount(0, { timeout: 5_000 });

  let setFilesError = "none";
  try {
    await chooser.setFiles(fixture);
  } catch (error) {
    setFilesError = error instanceof Error ? error.message : String(error);
  }
  await page.waitForTimeout(1_500);

  console.log(
    `[p161][unmount-first] menu_closed=true uploads=${String(counts.uploads)} ` +
      `media_nodes=${String(counts.mediaNodes)} setFilesError=${setFilesError}`,
  );

  // 期望：用户已经选了文件 ⇒ 上传与建卡都该发生（当前产品预期红在这里）。
  expect(
    counts.uploads,
    "菜单先卸载后，change 仍应到达 React 根（POST /api/upload）",
  ).toBeGreaterThan(0);
  expect(
    counts.mediaNodes,
    "上传成功后应建媒体卡（POST /api/canvas/media-node）",
  ).toBeGreaterThan(0);
});
