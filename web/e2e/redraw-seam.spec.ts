import { test, expect } from "@playwright/test";
import { bootWorkspace } from "./helpers/realKit";

/**
 * 【入口·画布】哨兵 · 重绘接缝（redraw seam）—— **真 UI 打真网关**。
 *
 * ## 2026-11-11 重写缘起
 * 用户令「类似参数扫描干净」+「x2/x3/x4 不要了」：默认轨 `flux3_klein_redraw` 的货单
 * 明确把 `bbox/model/resolution/aspect_ratio` 列进 `ignored_params`，框与 Seedream
 * `<bbox>` token 都没有消费方（云轨 `CloudMediaEditor.run` 恒抛未接）。界面不再画框，
 * 重绘变成「整图 + 提示词」；DTO 必填键由构建层补**协议默认**：
 * `bbox {0,0,999,999}`、`resolution "2K"`，且**不发** `model` / `aspect_ratio` /
 * `<bbox>` token。原 spec 的三档 token 判定随之作废。
 *
 * ## 本条判据（每一档都硬判定）
 * 1. 点重绘 ⇒ 开层；框面 `data-region-select-boxes="disabled"`，没有分辨率控件；
 * 2. 填提示词 ⇒ 确认可点；提交发出 `POST /api/edit/redraw`；
 * 3. 请求体：`prompt` 逐字、无 `<bbox>` token、`bbox` 为整图、`resolution="2K"`、
 *    **无** `model`、**无** `aspect_ratio`；
 * 4. 状态码 201（不是 500；500 = 本地 flux3 接缝断了）。
 *
 * 覆盖面：重绘那一发的端到端接缝（UI → 提交 → 状态码 → 请求体协议键）。
 * 不覆盖面：产物落盘/上屏；失败文案；框选（已收口，不再是产品面）。
 * 依据：`MediaNode.tsx` 的 `submitRegion`；`mediaEditOps.ts` 的 `buildRedrawCardBody`。
 */
test.setTimeout(120_000);

const REDRAW_API_FRAGMENT = "/api/edit/redraw";

test("层2 · 重绘接缝：图片卡 → 填词 → 提交 ⇒ 整图 bbox＋2K、无 model/token、201", async ({
  page,
}) => {
  await bootWorkspace(page);

  // ── 前置：工作区里必须有一张**图片产品卡** ─────────────────────────────
  try {
    await expect
      .poll(async () => page.locator(".react-flow__node").count(), { timeout: 20_000 })
      .toBeGreaterThan(0);
  } catch {
    throw new Error(
      "条件未造出：20s 内画布没有任何节点（bootWorkspace 只等壳、不等画布）——本条未验",
    );
  }
  const imageCards = page.locator(".react-flow__node-image");
  const imageCardCount = await imageCards.count();
  let imageCard = imageCards.first();
  let foundEditableCard = false;
  for (let index = 0; index < imageCardCount; index += 1) {
    const candidate = imageCards.nth(index);
    const hasDetailOpen =
      (await candidate.locator('[data-testid="media-node-detail-open"]').count()) > 0;
    const hasMedia = (await candidate.locator('[data-testid="media-node-element"]').count()) > 0;
    if (hasDetailOpen && hasMedia) {
      imageCard = candidate;
      foundEditableCard = true;
      break;
    }
  }
  if (!foundEditableCard) {
    throw new Error(
      `前置未满足：工作区没有图片产品卡（图片卡 ${imageCardCount} 张，但没有一张带详细编辑入口）——` +
        "条件未造出；本条未验，不是未复现",
    );
  }
  const mediaElement = imageCard.locator('[data-testid="media-node-element"]').first();
  await expect(mediaElement).toBeVisible({ timeout: 20_000 });

  // ── 打开详细编辑 → 重绘（2026-10-30 起编辑工具住在详情窗）──────────────
  await imageCard.locator('[data-testid="media-node-detail-open"]').click();
  const detail = page.locator('[data-testid="media-node-detail-dialog"]');
  await expect(detail).toBeVisible({ timeout: 10_000 });
  const redrawButton = detail.locator('[data-testid="media-node-edit-redraw"]').first();
  await expect(redrawButton).toBeEnabled({ timeout: 10_000 });
  await redrawButton.click();

  const overlay = page.locator('[data-testid="region-select-overlay"]');
  await expect(overlay).toBeVisible({ timeout: 10_000 });
  await expect(overlay).toHaveAttribute("data-region-select-kind", "redraw");

  // ★ 2026-11-11：框面禁用；界面不摆分辨率控件。
  await expect(page.locator('[data-testid="region-select-surface"]').first()).toHaveAttribute(
    "data-region-select-boxes",
    "disabled",
  );
  await expect(page.locator('[data-testid="region-select-resolution"]')).toHaveCount(0);

  // ── 填提示词 → 提交 ───────────────────────────────────────────────────
  const prompt = "把整张图换成一盏复古台灯的特写";
  await page.locator('[data-testid="region-select-prompt"]').first().fill(prompt);
  const confirmButton = page.locator('[data-testid="region-select-confirm"]').first();
  await expect(confirmButton).toBeEnabled({ timeout: 5_000 });

  // ★ 先挂等待器再点：否则"没发出"会被当成"没等到"，两档分不清。
  const responsePromise = page.waitForResponse(
    (response) =>
      response.url().includes(REDRAW_API_FRAGMENT) && response.request().method() === "POST",
    { timeout: 60_000 },
  );
  await confirmButton.click();

  let response;
  try {
    response = await responsePromise;
  } catch {
    throw new Error(
      "条件未造出：POST /api/edit/redraw 没有发出——UI 卡在提交前（不是 500，本条未验）",
    );
  }
  const status = response.status();
  const body = JSON.parse(response.request().postData() ?? "{}") as {
    prompt?: unknown;
    bbox?: unknown;
    resolution?: unknown;
    model?: unknown;
    aspect_ratio?: unknown;
  };
  // eslint-disable-next-line no-console
  console.log(`[redraw-seam] status=${status} request=${JSON.stringify(body)}`);

  expect(body.prompt, "提示词必须逐字进请求体").toBe(prompt);
  expect(String(body.prompt), "FLUX3 本地轨不认 <bbox> token，不许再拼").not.toMatch(/<bbox>/);
  expect(body.bbox, "DTO 必填框仍保留（整图）").toEqual({ x1: 0, y1: 0, x2: 999, y2: 999 });
  expect(body.resolution, "DTO 必填档位仍保留（固定 2K）").toBe("2K");
  expect(body, "model 是货单 ignored 键，已停发").not.toHaveProperty("model");
  expect(body, "aspect_ratio 是货单 ignored 键，已停发").not.toHaveProperty("aspect_ratio");
  expect(status, `重绘请求回了 ${status}；500 = 本地 flux3 接缝断了`).toBe(201);
});
