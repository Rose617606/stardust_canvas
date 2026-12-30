/**
 * P-252 扩图产品路径 —— 真机哨兵（可复跑）。
 *
 * 环境口径与 `helpers/realKit.ts` 一致：网关默认 `127.0.0.1:8821`、vite 5173、
 * 工作区＝网关自己的数据根（本 spec **自建数据**，不假设工作区里有图卡）：
 *
 * 1. 浏览器里画一张 1024×768 的 PNG → `POST /api/upload`（真上传、真入册）；
 * 2. `POST /api/canvas/media-node` 建图片卡（真路由，不手写 canvas.json）；
 * 3. 进工作台 → 点该卡「扩图」→ 1:1 ＋ 1.5x → 读数 `1536 × 1536`；
 * 4. 拦截 `POST /api/edit/outpaint`（**不触发真实 GPU 作业**）并留请求体：
 *    `image_data_uri` 必须是**原图 1024×768**（不是预合成图），offsets＝256/384/256/384，
 *    体里没有 `target_width` / composite 键；
 * 5. 再开一层，把右下手柄拖到超过 1536 → 生成 → `role=alert` 的最终文案。
 *
 * 截图落在 Playwright 的 `testInfo.outputPath()`（每次运行独立目录），本 spec 会打印
 * 绝对路径；复跑：`npx playwright test e2e/outpaint-p252.spec.ts`。
 *
 * 判据出处：《发布前检查清单》（内部文档，2026-10-15）的 P-252 行＋用户 2026-10-25
 * 拍板口径（输出＝扩边后画布、源区逐像素不变、扩边 8 倍数、最长边 ≤1536 明确报错）。
 */

import { expect, test, type Page, type TestInfo } from "@playwright/test";
import { GATEWAY_BASE } from "./helpers/realKit";

test.setTimeout(120_000);

// 1600×1000：1:1＋1.5x 的目标框是 1536×1536；fitView 对单卡可顶到 2x，固定窗口下
// 框会伸出视口、右上角读数截不到。宽窗口＋开层前滚轮缩一档，让读数进视口。
test.use({ viewport: { width: 1600, height: 1000 } });

const WORKFLOW_IMAGE_WIDTH = 1024;
const WORKFLOW_IMAGE_HEIGHT = 768;
const EXPECTED_MAX_LONGEST = 1536;
const EXPECTED_OFFSETS = { left: 256, top: 384, right: 256, bottom: 384 };

interface OutpaintRequest {
  image_data_uri?: string;
  offset_left?: number;
  offset_top?: number;
  offset_right?: number;
  offset_bottom?: number;
  [key: string]: unknown;
}

/** 浏览器里画测试图（1024×768），返回 PNG 字节。不引仓库 fixture，spec 自足。 */
async function makeTestPng(page: Page): Promise<Buffer> {
  await page.goto("about:blank");
  const dataUrl = await page.evaluate(
    ({ width, height }) => {
      const canvas = document.createElement("canvas");
      canvas.width = width;
      canvas.height = height;
      const context = canvas.getContext("2d");
      if (context === null) throw new Error("2d context unavailable");
      context.fillStyle = "#1f2838";
      context.fillRect(0, 0, width, height);
      context.fillStyle = "#c4d4e8";
      context.fillRect(64, 64, width - 128, height - 128);
      context.fillStyle = "#e86c48";
      context.beginPath();
      context.arc(width / 2, height / 2, 160, 0, Math.PI * 2);
      context.fill();
      return canvas.toDataURL("image/png");
    },
    { width: WORKFLOW_IMAGE_WIDTH, height: WORKFLOW_IMAGE_HEIGHT },
  );
  return Buffer.from(dataUrl.split(",")[1] ?? "", "base64");
}

/** 真上传（入册）＋真建图片卡；返回卡上显示的相对路径。 */
async function seedImageCard(page: Page): Promise<string> {
  const png = await makeTestPng(page);
  const upload = await page.request.post(`${GATEWAY_BASE}/api/upload`, {
    multipart: {
      file: { name: "p252-outpaint-e2e.png", mimeType: "image/png", buffer: png },
    },
  });
  expect(upload.status(), `上传应 201：${await upload.text()}`).toBe(201);
  const uploaded = (await upload.json()) as { path?: string };
  expect(typeof uploaded.path).toBe("string");

  const created = await page.request.post(`${GATEWAY_BASE}/api/canvas/media-node`, {
    data: { assetPath: uploaded.path, position: { x: 360, y: 220 } },
  });
  expect(created.status(), `建卡应 201：${await created.text()}`).toBe(201);
  return uploaded.path as string;
}

function cardOf(page: Page, path: string) {
  return page.locator('[data-testid^="rf__node-"]').filter({ hasText: path }).last();
}

function overlay(page: Page) {
  return page.locator('[data-testid="outpaint-mode-overlay"]');
}

/** PNG IHDR 里的宽高（纯字节，不在浏览器里解图）。 */
function pngSize(dataUri: string): { width: number; height: number } {
  const binary = Buffer.from(dataUri.split(",")[1] ?? "", "base64");
  return {
    width: binary.readUInt32BE(16),
    height: binary.readUInt32BE(20),
  };
}

async function shoot(page: Page, testInfo: TestInfo, name: string): Promise<string> {
  const path = testInfo.outputPath(name);
  await page.screenshot({ path, scale: "css" });
  console.log(`[P-252] screenshot: ${path}`);
  return path;
}

test("P-252 扩图：原图＋offsets 产品路径，读数 1536，超限明确报错", async ({ page }, testInfo) => {
  const uploadedPath = await seedImageCard(page);
  await page.goto("/#/workspace");

  const card = cardOf(page, uploadedPath);
  await expect(card).toBeVisible();

  await card.locator('[data-testid="media-node-edit-outpaint"]').click();
  await expect(overlay(page)).toBeVisible();
  await shoot(page, testInfo, "02-outpaint-overlay.png");

  // 1:1＋1.5x 的框顶在 fitView 的 2x 缩放下会伸到视口上方（右上角读数 y<0）。
  // 拖空白画布把内容整体下移（React Flow 默认 panOnDrag），让「1536 × 1536」进视口。
  // Why 不滚轮：本仓画布没有 zoomOnScroll 的显式开关，实测 wheel 不改 transform；
  // 拖拽是 d3-zoom 的默认主路径，稳定。
  await page.mouse.move(1450, 350);
  await page.mouse.down();
  await page.mouse.move(1450, 760, { steps: 12 });
  await page.mouse.up();

  // 1:1 ＋ 1.5x ⇒ 最终画布 1536×1536（产品上限内）。
  await page.locator('[data-testid="outpaint-mode-ratio-general:1:1"]').click();
  await page.locator('[data-testid="outpaint-mode-scale"]').selectOption("1.5");
  const sizeReadout = page.locator('[data-testid="outpaint-mode-target-size"]');
  await expect(sizeReadout).toHaveText(`${EXPECTED_MAX_LONGEST} × ${EXPECTED_MAX_LONGEST}`);
  // 读数必须真的在视口里（不是只在 DOM 里）——截图判据同源。
  console.log(
    "[P-252] geometry:",
    JSON.stringify(
      await page.evaluate(() => {
        const readout = document.querySelector('[data-testid="outpaint-mode-target-size"]');
        const viewport = document.querySelector(".react-flow__viewport");
        return {
          readout: readout?.getBoundingClientRect().toJSON() ?? null,
          viewportTransform: viewport instanceof HTMLElement ? viewport.style.transform : null,
          inner: [window.innerWidth, window.innerHeight],
        };
      }),
    ),
  );
  await expect(sizeReadout).toBeInViewport();
  await shoot(page, testInfo, "03-1.5x-1536.png");

  let captured: OutpaintRequest | null = null;
  await page.route("**/api/edit/outpaint", async (route) => {
    captured = route.request().postDataJSON() as OutpaintRequest;
    await route.fulfill({
      status: 201,
      contentType: "application/json",
      body: JSON.stringify({
        ok: true,
        path: "p252-outpaint-result.png",
        width: EXPECTED_MAX_LONGEST,
        height: EXPECTED_MAX_LONGEST,
        applied_params: ["offset_left", "offset_top", "offset_right", "offset_bottom"],
        ignored_params: {
          resolution: "SDXL 本地轨的输出尺寸＝源图尺寸＋货单扩边量，分辨率设置不改变扩边尺寸",
          aspect_ratio: "SDXL 本地轨的输出比例由源图与货单扩边量决定，比例设置暂不生效",
        },
      }),
    });
  });

  await page.locator('[data-testid="outpaint-mode-confirm"]').click();
  await expect.poll(() => captured !== null).toBe(true);
  const body = captured as OutpaintRequest;
  expect(body.image_data_uri?.startsWith("data:image/png;base64,")).toBe(true);
  expect(pngSize(body.image_data_uri as string)).toEqual({
    width: WORKFLOW_IMAGE_WIDTH,
    height: WORKFLOW_IMAGE_HEIGHT,
  });
  expect([body.offset_left, body.offset_top, body.offset_right, body.offset_bottom]).toEqual([
    EXPECTED_OFFSETS.left,
    EXPECTED_OFFSETS.top,
    EXPECTED_OFFSETS.right,
    EXPECTED_OFFSETS.bottom,
  ]);
  expect(body).not.toHaveProperty("target_width");
  expect(Object.keys(body).some((key) => key.includes("composite"))).toBe(false);
  await expect(card).toContainText("完成");
  await shoot(page, testInfo, "04-done-state.png");

  // 再开一层：选 9:16（1024×768 源图 ⇒ 目标高 1820，最终 1824 >1536）⇒ 明确报错。
  // Why 不拖手柄：手柄在画布缩放下可能落出视口，拖动会变成"没动/动不够"的假绿；
  // 9:16 是**确定性**的越界输入，不依赖缩放与鼠标坐标。
  await card.locator('[data-testid="media-node-edit-outpaint"]').click();
  await expect(overlay(page)).toBeVisible();
  await page.locator('[data-testid="outpaint-mode-ratio-general:9:16"]').click();

  await page.locator('[data-testid="outpaint-mode-confirm"]').click();
  const alert = page.locator('[data-testid="outpaint-mode-failure"]');
  await expect(alert).toHaveAttribute("role", "alert");
  // ★ 最终文案：带「扩图: 」前缀与「上限 1536px」。
  // Why ASCII 冒号：Geist Sans 把全角 U+FF1A 渲染成 ~2px 宽，11px 截图里不可读
  // （2026-10-25 复核实见）；ASCII 冒号清晰，语义一致。
  await expect(alert).toContainText("扩图: 输出最长边");
  await expect(alert).toContainText(`上限 ${EXPECTED_MAX_LONGEST}px`);
  await expect(alert).toContainText("不自动缩小");
  await shoot(page, testInfo, "05-max-edge-error.png");
});
