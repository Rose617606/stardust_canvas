import { expect, type Page, type Response } from "@playwright/test";

/** 哪些页有「卡片预览槽」需要等异步派生落定（2026-10-23 卡片预览 lane）。 */
export type PreviewSettlePageId = "assets" | "projects";

/** 图片扩展名（与 `filesConstants.FILE_TYPE_BY_EXTENSION` 的 image 档同集）。 */
const IMAGE_FILE_PATTERN = /\.(png|jpe?g|webp|gif|bmp|svg|heic|heif)$/i;

/** 等一组 `<img>` 解码完成且淡入走完（`PreviewImage` 150ms transition 后 opacity=1）。 */
async function waitImagesDecodedAndOpaque(page: Page, selector: string): Promise<void> {
  const images = page.locator(selector);
  const count = await images.count();
  for (let index = 0; index < count; index += 1) {
    const image = images.nth(index);
    await expect
      .poll(
        async () =>
          image.evaluate(
            (node) =>
              node instanceof HTMLImageElement &&
              node.complete &&
              node.naturalWidth > 0 &&
              getComputedStyle(node).opacity === "1",
          ),
        { timeout: 15_000 },
      )
      .toBe(true);
  }
}

/**
 * 卡片预览槽的「已画完」等待 —— 视觉快照与 axe 扫描共用同一条判据。
 *
 * Why 需要这一跳：`data-action-ui-id` 容器只证明「卡片列表已挂」；封面本身是异步的
 * （项目卡走 scan-media + 240ms 稳定窗；素材卡走 blob 图片解码）——只等列表会抓在
 * skeleton / opacity:0 / 图片未解码的中间态，同一张图两跑读数不一致
 * （2026-10-23 实测：assets 的 axe `incomplete` 维在 0/1 之间漂；projects 快照三张全兜底）。
 *
 * 判据（只改测试等待，不改产品）：
 * - `projects`：`data-cover-state` 把「还没开始扫描（idle）」也写成 `empty`，只等它离开
 *   `loading` 会在 idle 那一格立刻通过。⇒ 先抓 `scan-media` 响应（每张可见封面一发），
 *   从响应体算出「应出封面图的项目数」，再只等这些封面进 `image` 且 `<img>` 解码+淡入完成。
 *   无图项目的 idle 与 done 都画同一张渐变兜底，像素无差，不必区分。
 * - `assets`：卡上没有状态锚 ⇒ 以卡内 `<img>` 的实际解码+opacity 为判据
 *   （图标兜底不是 `<img>`，不会被误等）。
 */
export async function waitForPreviewSlotsSettled(
  page: Page,
  pageId: PreviewSettlePageId,
): Promise<void> {
  if (pageId === "projects") {
    const scanResponses: Response[] = [];
    const rememberScanResponse = (response: Response): void => {
      if (response.url().includes("/api/files/scan-media")) scanResponses.push(response);
    };
    page.on("response", rememberScanResponse);
    try {
      // 「可见」＝视口上下各扩 96px（与 `ProjectCover` 的 `rootMargin` 同口径）。
      const expectedScans = await page
        .locator('[data-testid="projects-cover"]')
        .evaluateAll((nodes) =>
          nodes.filter((node) => {
            const box = node.getBoundingClientRect();
            return box.bottom > -96 && box.top < window.innerHeight + 96;
          }).length,
        );
      if (expectedScans > 0) {
        await expect
          .poll(() => scanResponses.length, { timeout: 15_000 })
          .toBeGreaterThanOrEqual(expectedScans);
        const scanned = await Promise.all(
          scanResponses.map(async (response) => {
            try {
              const body = (await response.json()) as { files?: { name?: unknown }[] };
              return Array.isArray(body.files)
                ? body.files.some(
                    (file) =>
                      typeof file.name === "string" && IMAGE_FILE_PATTERN.test(file.name),
                  )
                : false;
            } catch {
              return false;
            }
          }),
        );
        const expectedImageCovers = scanned.filter(Boolean).length;
        await expect
          .poll(
            () =>
              page
                .locator('[data-testid="projects-cover"][data-cover-state="image"]')
                .count(),
            { timeout: 15_000 },
          )
          .toBeGreaterThanOrEqual(expectedImageCovers);
      }
      await waitImagesDecodedAndOpaque(
        page,
        '[data-testid="projects-cover"][data-cover-state="image"] img',
      );
    } finally {
      page.off("response", rememberScanResponse);
    }
    return;
  }

  await waitImagesDecodedAndOpaque(
    page,
    '[data-action-ui-id="asset-center-entity-card"] img',
  );
}
