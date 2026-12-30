/**
 * 2c 控件面 · P-284 A+B / P-277 / P-283 / P-286（2026-10-27；2026-11-05 批次 B：旧锚＋自带种子）。
 *
 * 环境：`E2E_BASE_URL`／`E2E_GATEWAY_URL`／`E2E_CANVAS_JSON`（隔离栈）。
 * **不 mock 被测物、不用 page.route**；生成链的外部边界＝仓内最小假 ComfyUI
 * （`web/e2e/support/fake-comfy/`，启动命令见其 `README.md`；网关
 * `COMFYUI_BASE_URL` 指向它）。本文件读数一律标「控件面 · 假 Comfy（非 GPU）」：
 * 证明前端/网关的接线与卡面，不证明真出片质量。
 *
 * ★ 2026-10-30 产品改版：提示词输入框、时长、生成主钮都迁进「详细编辑」Dialog
 *   （`MediaNode.tsx` 的 `detailFooter`／`MediaDetailSection`）。旧流程「卡上填/卡上点」
 *   已不成立——所有动作改在 Dialog 里做；中途需要看画布（产物上屏）时按 Esc 关层。
 *
 * 种子（本件自造，不依赖 runner 手工播种）：
 * - 每测开头**重建空画布**（`E2E_CANVAS_JSON`；覆盖前强制要求该 env 显式给出）；
 * - 用例 3 的 `node-283` 由本件写盘（带 assetId／prompt／duration／三个参考桶）；
 * - 视频任务卡一律经 `POST /api/canvas/generation-task` 真 HTTP 创建。
 *
 * 三个用例：
 * 1. P-284 A+B：点一次生成 → **不刷新、不手动缩放拖动** → 产物卡出现在当前视口；
 *    且同一产物文件只有一条节点记录（P-290-c 的重复入册形状）。
 *    P-277：进行中/成功两档卡面**不出现执行号**；执行号仍由 201 回体对账。
 * 2. P-277 失败档：★ 2026-10-27 P-275-a 用户拍板**反转**了原判据——「失败档内部编号
 *    不要显示」，五条失败/异常文案一律不带执行号（`MediaNode.tsx` 的
 *    `generateFailedText` 注释）。本用例按现产品改写：失败卡给出可行动一句话、
 *    `role=alert`、`data-generate-status=failed`，且**不含**执行号。
 * 3. P-283/P-286：带 assetId 的媒体卡（种子 node-283）改 prompt/时长 → 保存
 *    → 刷新 → prompt/model_id/params/三个参考桶仍在（磁盘＋UI 双读）。
 *
 * ★ 本文件写前快照：工作区含未提交改动；读数不是 HEAD 纯三笔提交的读数。
 */
import { test, expect, type Locator, type Page, type Request } from "@playwright/test";
import fs from "node:fs";

import { CANVAS_JSON, GATEWAY_BASE, bootWorkspace } from "../helpers/realKit";

const GATEWAY = GATEWAY_BASE;

const PROMPT_INPUT = '[data-action-ui-id="popover.prompt-input"]';
const PROMPT_SAVE = '[data-testid="media-node-prompt-save"]';
const GENERATE_BUTTON = '[data-testid="media-node-generate"]';
const GENERATE_NOTE = '[data-testid="media-node-generate-note"]';
const DURATION_INPUT = '[data-action-ui-id="canvas.params.duration-input"]';
const SAVE_ERROR_BANNER = '[data-testid="canvas-save-error"]';
const DETAIL_OPEN = '[data-testid="media-node-detail-open"]';
const DETAIL_DIALOG = '[data-testid="media-node-detail-dialog"]';

const SEED_NODE_ID = "node-283";
const SEED_PROMPT = "P283 控制网 保存前提示词";

interface CanvasNode {
  id?: string;
  type?: string;
  assetId?: string;
  data?: Record<string, unknown>;
}

interface CanvasDocument {
  nodes?: CanvasNode[];
  edges?: unknown[];
}

/** 本件会整份覆盖画布：没有显式 env 就拒绝跑（防写默认/真实工作区）。 */
function resetCanvas(nodes: CanvasNode[] = []): void {
  if (process.env.E2E_CANVAS_JSON === undefined) {
    throw new Error("本件会整份覆盖 canvas.json——必须显式给 E2E_CANVAS_JSON");
  }
  fs.writeFileSync(
    CANVAS_JSON,
    JSON.stringify({ version: 1, mode: "workflow", nodes, edges: [] }, null, 2),
    "utf8",
  );
}

/** P-283/P-286 的种子卡（形状取自产品早前落盘的那一张；只给本件读/写的那几格）。 */
function seed283(): CanvasNode {
  return {
    id: SEED_NODE_ID,
    type: "video",
    positions: { workflow: { x: 240, y: 160 } },
    size: { width: 420, height: 820 },
    sizes: { workflow: { width: 420, height: 820 } },
    assetId: "asset-283",
    data: {
      name: "2c-p283-demo.mp4",
      path: "demo.mp4",
      prompt: SEED_PROMPT,
      model_id: "h3_t2v",
      params: { duration: "5" },
      referenceImageIds: ["img-ref-1"],
      referenceVideoIds: ["vid-ref-1"],
      referenceAudioIds: ["aud-ref-1"],
    },
  };
}

function pathnameOf(url: string): string {
  return new URL(url).pathname;
}

function isCanvasGet(request: Request): boolean {
  return request.method() === "GET" && pathnameOf(request.url()).endsWith("/api/canvas");
}

function isCanvasSave(request: Request): boolean {
  return request.method() === "POST" && pathnameOf(request.url()).endsWith("/api/canvas");
}

function readCanvas(): CanvasDocument {
  return JSON.parse(fs.readFileSync(CANVAS_JSON, "utf8")) as CanvasDocument;
}

function nodeById(nodeId: string): CanvasNode | undefined {
  return (readCanvas().nodes ?? []).find((node) => node.id === nodeId);
}

async function waitForCanvasSettled(page: Page): Promise<void> {
  await page.waitForFunction(
    () => {
      const nodes = Array.from(document.querySelectorAll('[data-testid^="rf__node-"]'));
      const viewport = document.querySelector(".react-flow__viewport");
      const signature = [
        nodes
          .map((node) => {
            const rect = node.getBoundingClientRect();
            return `${Math.round(rect.x)},${Math.round(rect.y)},${Math.round(rect.width)},${Math.round(rect.height)}`;
          })
          .join("|"),
        viewport instanceof HTMLElement ? viewport.style.transform : "",
      ].join("#");
      const store = window as unknown as {
        __p284Signature?: string;
        __p284StableFrames?: number;
      };
      if (store.__p284Signature === signature) {
        store.__p284StableFrames = (store.__p284StableFrames ?? 0) + 1;
      } else {
        store.__p284Signature = signature;
        store.__p284StableFrames = 0;
      }
      return (store.__p284StableFrames ?? 0) >= 3;
    },
    { timeout: 20_000 },
  );
}

async function bootCanvas(page: Page): Promise<void> {
  const canvasLoaded = page
    .waitForResponse((response) => isCanvasGet(response.request()), { timeout: 20_000 })
    .catch(() => null);
  await bootWorkspace(page);
  await canvasLoaded;
  await waitForCanvasSettled(page);
}

async function createTaskCardViaGateway(position: { x: number; y: number }): Promise<string> {
  const response = await fetch(`${GATEWAY}/api/canvas/generation-task`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ nodeType: "video", modelId: "h3_t2v", position }),
  });
  expect(response.status, "setup: POST /api/canvas/generation-task").toBe(201);
  const payload = (await response.json()) as { nodeId?: unknown };
  expect(typeof payload.nodeId).toBe("string");
  return payload.nodeId as string;
}

function cardLocator(page: Page, nodeId: string): Locator {
  return page.locator(`[data-testid="rf__node-${nodeId}"]`);
}

/** 打开「详细编辑」Dialog（提示词/时长/生成钮都在里面）。 */
async function openCardDetail(page: Page, nodeId: string): Promise<Locator> {
  await cardLocator(page, nodeId).locator(DETAIL_OPEN).click();
  const dialog = page.locator(DETAIL_DIALOG);
  await expect(dialog).toBeVisible({ timeout: 20_000 });
  return dialog;
}

async function closeCardDetail(page: Page): Promise<void> {
  await page.keyboard.press("Escape");
  await expect(page.locator(DETAIL_DIALOG)).toHaveCount(0, { timeout: 10_000 });
}

/** 冲突横幅在场时按用户动作清掉（与 product-card-visible 同一条实测处置）。 */
async function clearConflictIfPresent(page: Page): Promise<void> {
  const banner = page.locator(SAVE_ERROR_BANNER);
  if (!(await banner.isVisible().catch(() => false))) return;
  const reloadButton = banner.getByRole("button", { name: "重新加载" });
  if (await reloadButton.isVisible().catch(() => false)) {
    await reloadButton.click();
    await page.locator('[data-action-ui-id="global-search.trigger"]').waitFor({ timeout: 20_000 });
    return;
  }
  const dismissButton = banner.getByRole("button", { name: "知道了" });
  if (await dismissButton.isVisible().catch(() => false)) await dismissButton.click();
}

/** 点保存并**按提示词**认这一发保存（响应身份匹配，防自动保存抢答）。 */
async function savePrompt(page: Page, dialog: Locator, prompt: string) {
  const savePromise = page.waitForResponse(
    (response) =>
      isCanvasSave(response.request()) &&
      (response.request().postData() ?? "").includes(prompt),
    { timeout: 20_000 },
  );
  await dialog.locator(PROMPT_SAVE).click();
  return savePromise;
}

async function setDuration(dialog: Locator, value: string): Promise<void> {
  const duration = dialog.locator(DURATION_INPUT);
  await expect(duration).toBeVisible({ timeout: 10_000 });
  await duration.fill(value);
  await duration.press("Enter");
  await duration.blur();
}

/** 产物卡在**当前视口内**：四边都在视口里，且卡心命中卡自身（不被面板盖住）。 */
async function expectCardInViewport(page: Page, card: Locator, label: string): Promise<void> {
  await expect
    .poll(
      async () => {
        const box = await card.boundingBox();
        const viewport = page.viewportSize();
        if (box === null || viewport === null) return false;
        const withinViewport =
          box.x >= 0 &&
          box.y >= 0 &&
          box.x + box.width <= viewport.width &&
          box.y + box.height <= viewport.height;
        if (!withinViewport) return false;
        return page.evaluate(
          ({ x, y }) => {
            const element = document.elementFromPoint(x, y);
            return element?.closest('[data-testid^="rf__node-"]') !== null;
          },
          { x: box.x + box.width / 2, y: box.y + box.height / 2 },
        );
      },
      { timeout: 30_000, message: `${label} 未落在当前视口内（或卡心被遮挡）` },
    )
    .toBe(true);
}

/** 等这张卡拿到视频产物（盘上 `data.path` 以 .mp4 结尾）。
 *
 * ★ 2026-11-05 产品现形：单卡生成走 **E96-Ⅴ-8「一次出一个结果」**——产物回填到
 * **源卡同一个 id**（`canvas_materializer.py` 的 `_generation_fill_target`），
 * 不再新建节点。旧判据「盘上出现新 id 的 .mp4 节点」已不成立（实测截图：
 * 源卡原地变成 `fake-1_00000_.mp4` 卡）。 */
async function waitForCardMedia(
  page: Page,
  cardId: string,
  timeoutMs: number,
): Promise<CanvasNode> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const node = nodeById(cardId);
    if (
      node !== undefined &&
      typeof node.data?.path === "string" &&
      (node.data.path as string).endsWith(".mp4")
    ) {
      return node;
    }
    await page.waitForTimeout(500);
  }
  throw new Error(`等待产物超时（${String(timeoutMs)}ms）：源卡没有拿到 .mp4 产物`);
}

test.describe("2c 控件面 P-284/P-277/P-283（假 Comfy，非 GPU）", () => {
  test.setTimeout(10 * 60_000);

  test("P-284 A+B：生成成功 → 不刷新不拖动，产物卡在当前视口；无重复节点；进行中/成功无执行号", async ({
    page,
  }) => {
    resetCanvas();
    const cardId = await createTaskCardViaGateway({ x: 420, y: 420 });
    await bootCanvas(page);
    const card = cardLocator(page, cardId);
    await expect(card).toBeVisible({ timeout: 20_000 });

    const prompt = `2C_P284_OK_${Date.now()}`;
    const dialog = await openCardDetail(page, cardId);
    await expect(dialog.locator(PROMPT_INPUT)).toBeVisible({ timeout: 20_000 });
    await dialog.locator(PROMPT_INPUT).fill(prompt);
    await setDuration(dialog, "10");

    await clearConflictIfPresent(page);
    const saveResponse = await savePrompt(page, dialog, prompt);
    expect(saveResponse.status(), "保存提示词应 201").toBe(201);

    const generatePromise = page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        pathnameOf(response.url()).endsWith("/api/generate/video"),
      { timeout: 30_000 },
    );
    await dialog.locator(GENERATE_BUTTON).click();
    const generateResponse = await generatePromise;
    expect(generateResponse.status(), "生成口应 201").toBe(201);
    const generateBody = (await generateResponse.json()) as {
      ok?: boolean;
      nodeId?: string;
      executionId?: string;
    };
    expect(generateBody.ok).toBe(true);
    const generatedCardId = generateBody.nodeId ?? "";
    const executionId = generateBody.executionId ?? "";
    expect(generatedCardId).not.toBe("");
    expect(executionId).not.toBe("");

    const requestBody = JSON.parse(generateResponse.request().postData() ?? "{}") as {
      prompt?: unknown;
      model_id?: unknown;
      params?: unknown;
    };
    expect(requestBody.prompt, "生成请求体应带用户提示词").toBe(prompt);
    expect(requestBody.model_id, "生成请求体应带 model_id").toBe("h3_t2v");
    expect(requestBody.params, "生成请求体应带 params").toMatchObject({ duration: "10" });

    // ── P-277 进行中：卡面只有“正在生成”，不出现执行号 ───────────────────
    const note = dialog.locator(GENERATE_NOTE);
    await expect(note).toBeVisible({ timeout: 20_000 });
    await expect(note).toContainText("正在生成");
    await expect(note).not.toContainText(executionId);

    // ── P-284 A+B：关层看画布——不刷新、不缩放拖动，产物自己上屏且进视口 ──
    // 单卡生成＝源卡原地回填（E96-Ⅴ-8），所以「产物卡」就是这张源卡。
    await closeCardDetail(page);
    const product = await waitForCardMedia(page, cardId, 120_000);
    const productName = String(product.data?.name ?? "");
    expect(productName, "产物节点没有 data.name，卡面文件名断言会退化成恒真").not.toBe("");
    await expect(card).toBeVisible({ timeout: 30_000 });
    await expect(card).toContainText(productName, { timeout: 30_000 });
    await expectCardInViewport(page, card, "产物卡");

    // ── P-290-c 形状：同一个产物文件只许一条节点记录（盘＋DOM 双读）───────
    const samePathNodes = (readCanvas().nodes ?? []).filter(
      (node) => node.data?.path === product.data?.path,
    );
    expect(
      samePathNodes.map((node) => node.id),
      "同一产物文件出现多条节点记录（重复入册）",
    ).toHaveLength(1);
    const domDuplicates = await page
      .locator('[data-testid^="rf__node-"]')
      .filter({ hasText: productName })
      .count();
    expect(domDuplicates, "画布上出现多张同一产物的卡").toBe(1);

    // ── P-277 成功态：仍是“已经完成”，不出现执行号 ─────────────────────────
    const finalDialog = await openCardDetail(page, cardId);
    const finalNote = finalDialog.locator(GENERATE_NOTE);
    await expect(finalNote).toHaveAttribute("data-generate-status", "succeeded", {
      timeout: 60_000,
    });
    await expect(finalNote).toContainText("已经完成");
    await expect(finalNote).not.toContainText(executionId);
    await closeCardDetail(page);

    // ── 服务端新建的任务卡也带着用户那三格（P-283/P-286 的读侧证据）──────
    const generatedCard = nodeById(generatedCardId);
    expect(generatedCard?.data?.prompt).toBe(prompt);
    expect(generatedCard?.data?.model_id).toBe("h3_t2v");
    expect(generatedCard?.data?.params).toMatchObject({ duration: "10" });
    const sourceCard = nodeById(cardId);
    expect(sourceCard?.data?.prompt).toBe(prompt);
    expect(sourceCard?.data?.model_id).toBe("h3_t2v");
    expect(sourceCard?.data?.params).toMatchObject({ duration: "10" });

    // ── 刷新后仍在：提示词/模型/参数都能从画布文件读回 UI ─────────────────
    await page.reload();
    await bootCanvas(page);
    const reloadedCard = cardLocator(page, cardId);
    await expect(reloadedCard).toBeVisible({ timeout: 30_000 });
    const reloadedDialog = await openCardDetail(page, cardId);
    await expect(reloadedDialog.locator(PROMPT_INPUT)).toHaveValue(prompt);
    await expect(reloadedDialog.locator(DURATION_INPUT)).toHaveValue("10");
    await expect(reloadedDialog.locator(GENERATE_BUTTON)).toBeVisible();
    expect(nodeById(cardId)?.data?.prompt).toBe(prompt);
    expect(nodeById(cardId)?.data?.params).toMatchObject({ duration: "10" });
  });

  test("P-277 失败态：卡面只给可行动一句话、不含执行号（P-275-a 反转）", async ({ page }) => {
    resetCanvas();
    const cardId = await createTaskCardViaGateway({ x: 420, y: 760 });
    await bootCanvas(page);
    const card = cardLocator(page, cardId);
    await expect(card).toBeVisible({ timeout: 20_000 });

    const prompt = `2C_P284_FAIL_${Date.now()}`;
    const dialog = await openCardDetail(page, cardId);
    await expect(dialog.locator(PROMPT_INPUT)).toBeVisible({ timeout: 20_000 });
    await dialog.locator(PROMPT_INPUT).fill(prompt);
    await clearConflictIfPresent(page);
    const saveResponse = await savePrompt(page, dialog, prompt);
    expect(saveResponse.status(), "保存提示词应 201").toBe(201);

    const generatePromise = page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        pathnameOf(response.url()).endsWith("/api/generate/video"),
      { timeout: 30_000 },
    );
    await dialog.locator(GENERATE_BUTTON).click();
    const generateResponse = await generatePromise;
    expect(generateResponse.status(), "生成口应 201").toBe(201);
    const generateBody = (await generateResponse.json()) as { executionId?: string };
    const executionId = generateBody.executionId ?? "";
    expect(executionId).not.toBe("");

    const note = dialog.locator(GENERATE_NOTE);
    await expect(note).toBeVisible({ timeout: 20_000 });
    await expect(note).toContainText("正在生成");
    await expect(note).not.toContainText(executionId);

    await expect(note).toHaveAttribute("data-generate-status", "failed", {
      timeout: 60_000,
    });
    await expect(note).toHaveAttribute("role", "alert");
    await expect(note).toContainText("生成失败");
    // ★ P-275-a 反转：执行号只进日志与 201 回执，**不上卡面**。
    await expect(note).not.toContainText(executionId);
  });

  test("P-283/P-286：带 assetId 的媒体卡改 prompt/时长 → 保存 → 刷新，prompt/model_id/params/参考桶仍在", async ({
    page,
  }) => {
    resetCanvas([seed283()]);
    await bootCanvas(page);
    const card = cardLocator(page, SEED_NODE_ID);
    await expect(card).toBeVisible({ timeout: 20_000 });

    const dialog = await openCardDetail(page, SEED_NODE_ID);
    await expect(dialog.locator(PROMPT_INPUT)).toHaveValue(SEED_PROMPT);
    await expect(dialog.locator(DURATION_INPUT)).toHaveValue("5");
    await expect(dialog.locator(GENERATE_BUTTON)).toBeVisible();

    const nextPrompt = `P283 控制网 保存后 ${Date.now()}`;
    await dialog.locator(PROMPT_INPUT).fill(nextPrompt);
    await setDuration(dialog, "10");
    await clearConflictIfPresent(page);
    const saveResponse = await savePrompt(page, dialog, nextPrompt);
    expect(saveResponse.status(), "保存应 201").toBe(201);

    const saved = nodeById(SEED_NODE_ID);
    expect(saved?.assetId).toBe("asset-283");
    expect(saved?.data?.prompt).toBe(nextPrompt);
    expect(saved?.data?.model_id).toBe("h3_t2v");
    expect(saved?.data?.params).toMatchObject({ duration: "10" });
    expect(saved?.data?.referenceImageIds).toEqual(["img-ref-1"]);
    expect(saved?.data?.referenceVideoIds).toEqual(["vid-ref-1"]);
    expect(saved?.data?.referenceAudioIds).toEqual(["aud-ref-1"]);

    await page.reload();
    await bootCanvas(page);
    const reloaded = cardLocator(page, SEED_NODE_ID);
    await expect(reloaded).toBeVisible({ timeout: 30_000 });
    const reloadedDialog = await openCardDetail(page, SEED_NODE_ID);
    await expect(reloadedDialog.locator(PROMPT_INPUT)).toHaveValue(nextPrompt);
    await expect(reloadedDialog.locator(DURATION_INPUT)).toHaveValue("10");
    await expect(reloadedDialog.locator(GENERATE_BUTTON)).toBeVisible();

    const afterReload = nodeById(SEED_NODE_ID);
    expect(afterReload?.data?.prompt).toBe(nextPrompt);
    expect(afterReload?.data?.model_id).toBe("h3_t2v");
    expect(afterReload?.data?.params).toMatchObject({ duration: "10" });
    expect(afterReload?.data?.referenceImageIds).toEqual(["img-ref-1"]);
    expect(afterReload?.data?.referenceVideoIds).toEqual(["vid-ref-1"]);
    expect(afterReload?.data?.referenceAudioIds).toEqual(["aud-ref-1"]);
  });
});
