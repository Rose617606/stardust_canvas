/**
 * 2c 控件缺口 #3/#4/#5（2026-10-27；2026-11-05 批次 B：更新旧锚＋自带种子）。
 *
 * #3 P-285 FLUX3 卡参数：8 档宽高比可选；清晰度 1K/2K/4K，4K `disabled` 且
 *    选项文字带“本地轨未验证”（原因上屏）。
 *    ★ 2026-10-30 产品改版：参数从「卡上 chip＋弹层」改为**平铺分段控件**，且住在
 *    「详细编辑」Dialog 的「模型与参数」区（`CardParamsControl.tsx` 模块头，用户令）。
 *    旧锚 `canvas-card-params-chip` / `canvas-card-params-popover` 已不存在；原锚
 *    `canvas-card-params`（平铺容器）＋ 每格 `canvas-card-params-<param>`＋
 *    `-option-<下标>`（按钮，`data-param-value` 带原值）。`<select>` 断言随之改成按钮断言。
 * #4 对齐虚线：拖动节点与另一节点左缘对齐时出现 `canvas-alignment-guides`
 *    全幅 SVG 虚线（`stroke-dasharray="2 3"`），松手清空。
 * #5 文本传参（成功）：上游文本节点连进图片卡、卡上 prompt 为空时按钮可点；
 *    点击后 `POST /api/generate/image` 的 `prompt` 含 `<reference_text>` 与正文，
 *    且**不带 `text_paths`**（单卡生成走前端拼 prompt 那条，`cardGeneration.ts` 的
 *    `referenceTextContent`；组执行才走 `text_paths`）。
 *    ★ 2026-11-05：提示词输入框已迁进「详细编辑」Dialog——先开 Dialog 读空值，
 *    关闭后再点卡上的生成钮。
 * #5 文本传参（读失败）：停本地网关制造真实传输失败 → 不发请求、卡面亮原话。
 *    Why 停网关：真后端 `nodes/detail` 对文件读失败是**静默空正文**（`errors="replace"`
 *    ＋ `except OSError: pass`），前端错误分支只有传输/HTTP 失败才到得了；4xx/5xx
 *    又不许用 `page.route`。本条用本地网关进程做真实断连，跑前把 PID 经
 *    `E2E_GATEWAY_PID` 传进来，且**必须放本文件最后**。
 *
 * 环境：`E2E_BASE_URL`／`E2E_GATEWAY_URL`／`E2E_CANVAS_JSON`（隔离栈）。
 * 工作流库：`E2E_WORKFLOW_LIBRARY_DIR`（缺省 `COMFYUI_WORKFLOW_DIR`，再缺省按隔离栈
 *   布局 `<workspace>/../comfyui-workflows`）；`beforeAll` 幂等落入仓内
 *   `flux3_klein_t2i` 货单——原先依赖 runner 手工播种。
 * 入口：setup 走 API（建文本/图片卡、加边），动作走 UI；读数标「控件面 · 真 HTTP」。
 */
import fs from "node:fs";
import path from "node:path";
import { execSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { test, expect, type Page } from "@playwright/test";

import { CANVAS_JSON, GATEWAY_BASE, bootWorkspace } from "../helpers/realKit";

const GATEWAY = GATEWAY_BASE;
const FLUX3 = "flux3_klein_t2i";
const PROMPT_INPUT = '[data-action-ui-id="popover.prompt-input"]';
const GENERATE_BUTTON = '[data-testid="media-node-generate"]';
const GENERATE_NOTE = '[data-testid="media-node-generate-note"]';
const DETAIL_OPEN = '[data-testid="media-node-detail-open"]';
const DETAIL_DIALOG = '[data-testid="media-node-detail-dialog"]';
const PARAMS = '[data-testid="canvas-card-params"]';
const ASPECT_GROUP = '[data-testid="canvas-card-params-aspect-ratio"]';
const MEGAPIXELS_GROUP = '[data-testid="canvas-card-params-megapixels"]';

const SPEC_DIR = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT_DIR = path.resolve(SPEC_DIR, "../../..");
const WORKFLOW_LIBRARY_DIR = path.resolve(
  process.env.E2E_WORKFLOW_LIBRARY_DIR ??
    process.env.COMFYUI_WORKFLOW_DIR ??
    path.resolve(path.dirname(CANVAS_JSON), "..", "comfyui-workflows"),
);

const EXPECTED_ASPECT_VALUES = [
  "1:1 (Square)",
  "2:3 (Portrait Photo)",
  "3:2 (Photo)",
  "3:4 (Portrait Standard)",
  "4:3 (Standard)",
  "9:16 (Portrait Widescreen)",
  "16:9 (Widescreen)",
  "21:9 (Ultrawide)",
];

interface CanvasNode {
  id?: string;
  type?: string;
  data?: Record<string, unknown>;
}

interface CanvasDocument {
  nodes?: CanvasNode[];
  edges?: Array<Record<string, unknown>>;
}

test.beforeAll(() => {
  // P-285 卡参数要 `flux3_klein_t2i` 出现在工作流库（建卡口按货单认 model_id）。
  fs.mkdirSync(WORKFLOW_LIBRARY_DIR, { recursive: true });
  for (const name of ["flux3_klein_t2i.json", "flux3_klein_t2i.manifest.json"]) {
    fs.copyFileSync(
      path.join(REPO_ROOT_DIR, "comfyui-workflows", name),
      path.join(WORKFLOW_LIBRARY_DIR, name),
    );
  }
});

/** 每测重建画布（自带种子；空画布让拖拽/节点定位不被上一测残留干扰）。 */
function resetCanvas(): void {
  if (process.env.E2E_CANVAS_JSON === undefined) {
    throw new Error("本件会整份覆盖 canvas.json——必须显式给 E2E_CANVAS_JSON");
  }
  fs.writeFileSync(
    CANVAS_JSON,
    JSON.stringify({ version: 1, mode: "workflow", nodes: [], edges: [] }, null, 2),
    "utf8",
  );
}

async function gatewayPost(
  pathname: string,
  body: Record<string, unknown>,
  expectedStatus: number,
): Promise<Record<string, unknown>> {
  const response = await fetch(`${GATEWAY}${pathname}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  expect(response.status, `setup: POST ${pathname}`).toBe(expectedStatus);
  return (await response.json()) as Record<string, unknown>;
}

async function createTextNode(
  content: string,
  position: { x: number; y: number },
): Promise<{ nodeId: string; path: string }> {
  const payload = await gatewayPost(
    "/api/canvas/text-node",
    { content, position },
    201,
  );
  expect(typeof payload.nodeId).toBe("string");
  return { nodeId: payload.nodeId as string, path: String(payload.path ?? "") };
}

async function createImageCard(position: { x: number; y: number }): Promise<string> {
  const payload = await gatewayPost(
    "/api/canvas/generation-task",
    { nodeType: "image", modelId: FLUX3, position },
    201,
  );
  expect(typeof payload.nodeId).toBe("string");
  return payload.nodeId as string;
}

/** 直写网关加一条 derivation 边（整份保存必须带回版本凭证，否则 409）。 */
async function appendEdge(source: string, target: string): Promise<void> {
  for (let attempt = 0; attempt < 3; attempt += 1) {
    const read = await fetch(`${GATEWAY}/api/canvas`);
    expect(read.status, "setup: GET /api/canvas").toBe(200);
    const document = (await read.json()) as CanvasDocument;
    const version = read.headers.get("x-stardust-canvas-version");
    const edges = [...(document.edges ?? [])];
    edges.push({
      id: `2c-gap-edge-${Date.now()}-${attempt}`,
      source,
      target,
      type: "derivation",
    });
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
      "x-stardust-canvas-writer-revision": String(Date.now() * 1000 + attempt),
    };
    if (version !== null) headers["x-stardust-canvas-base-version"] = version;
    const response = await fetch(`${GATEWAY}/api/canvas`, {
      method: "POST",
      headers,
      body: JSON.stringify({ ...document, edges }),
    });
    if (response.status === 201) return;
    expect([201, 409], `setup: 加边保存返回 ${String(response.status)}`).toContain(
      response.status,
    );
  }
  throw new Error("setup: 加边保存三次都 409，画布版本一直在变");
}

async function bootCanvas(page: Page): Promise<void> {
  await bootWorkspace(page);
  await expect(page.locator('[data-action-ui-id="canvas.toolbar"]')).toHaveAttribute(
    "data-canvas-ready",
    "true",
    { timeout: 30_000 },
  );
}

function cardLocator(page: Page, nodeId: string) {
  return page.locator(`[data-testid="rf__node-${nodeId}"]`);
}

async function openCardDetail(page: Page, cardId: string) {
  const card = cardLocator(page, cardId);
  await card.locator(DETAIL_OPEN).click();
  const dialog = page.locator(DETAIL_DIALOG);
  await expect(dialog).toBeVisible({ timeout: 20_000 });
  return { card, dialog };
}

test.describe("2c 控件缺口 #3/#4/#5（真 HTTP；自带种子）", () => {
  test.setTimeout(5 * 60_000);

  test("P-285 FLUX3：8 档比例可选；清晰度 1K/2K/4K，4K disabled 且原因在选项上屏", async ({
    page,
  }) => {
    resetCanvas();
    const cardId = await createImageCard({ x: 420, y: 260 });
    await bootCanvas(page);
    const { card, dialog } = await openCardDetail(page, cardId);
    await expect(card).toBeVisible({ timeout: 30_000 });

    const params = dialog.locator(PARAMS);
    await expect(params).toBeVisible({ timeout: 20_000 });
    // 摘要（旧 chip 的文字）现在挂在容器属性上：缺省 16:9 ｜ 1K。
    await expect(params).toHaveAttribute("data-params-summary", "16:9 ｜ 1K");

    const aspect = params.locator(ASPECT_GROUP);
    const aspectValues = await aspect
      .locator("button")
      .evaluateAll((buttons) => buttons.map((button) => button.getAttribute("data-param-value")));
    expect(aspectValues).toEqual(EXPECTED_ASPECT_VALUES);
    const aspectDisabled = await aspect
      .locator("button")
      .evaluateAll((buttons) => buttons.map((button) => (button as HTMLButtonElement).disabled));
    expect(aspectDisabled).toEqual([false, false, false, false, false, false, false, false]);

    const nineSixteen = aspect.locator('button[data-param-value="9:16 (Portrait Widescreen)"]');
    await nineSixteen.click();
    await expect(nineSixteen).toHaveAttribute("aria-pressed", "true");
    await expect(params).toHaveAttribute("data-params-summary", "9:16 ｜ 1K");

    const megapixels = params.locator(MEGAPIXELS_GROUP);
    const megapixelOptions = await megapixels.locator("button").evaluateAll((buttons) =>
      buttons.map((button) => {
        const element = button as HTMLButtonElement;
        return [element.getAttribute("data-param-value"), element.textContent, element.disabled] as const;
      }),
    );
    expect(megapixelOptions).toEqual([
      ["1.0", "1K", false],
      ["4.0", "2K", false],
      ["16.0", "4K（本地轨未验证）", true],
    ]);

    const twoK = megapixels.locator('button[data-param-value="4.0"]');
    await twoK.click();
    await expect(twoK).toHaveAttribute("aria-pressed", "true");
    await expect(params).toHaveAttribute("data-params-summary", "9:16 ｜ 2K");
    // 4K 选项文字本身就是“原因上屏”；再钉一次不可选。
    const fourK = megapixels.locator('button[data-param-value="16.0"]');
    await expect(fourK).toHaveText("4K（本地轨未验证）");
    await expect(fourK).toBeDisabled();
  });

  test("对齐虚线：拖动节点左缘对齐 ⇒ 全幅虚线出现；松手清空", async ({ page }) => {
    resetCanvas();
    const first = await createTextNode("对齐卡 A", { x: 200, y: 220 });
    const second = await createTextNode("对齐卡 B", { x: 760, y: 220 });
    await bootCanvas(page);
    const cardA = cardLocator(page, first.nodeId);
    const cardB = cardLocator(page, second.nodeId);
    await expect(cardA).toBeVisible({ timeout: 30_000 });
    await expect(cardB).toBeVisible({ timeout: 30_000 });
    await page.waitForTimeout(800);

    const boxA = await cardA.boundingBox();
    const boxB = await cardB.boundingBox();
    expect(boxA).not.toBeNull();
    expect(boxB).not.toBeNull();
    const start = { x: (boxA?.x ?? 0) + 24, y: (boxA?.y ?? 0) + 12 };
    const deltaX = (boxB?.x ?? 0) - (boxA?.x ?? 0);
    const end = { x: start.x + deltaX, y: start.y };

    await page.mouse.move(start.x, start.y);
    await page.mouse.down();
    await page.mouse.move(end.x, end.y, { steps: 20 });

    const guides = page.locator('[data-testid="canvas-alignment-guides"]');
    await expect(guides).toBeVisible({ timeout: 8_000 });
    await expect(guides).toHaveAttribute("width", "100%");
    await expect(guides).toHaveAttribute("height", "100%");
    const line = guides.locator("line").first();
    await expect(line).toHaveAttribute("stroke-dasharray", "2 3");

    const guidesBox = await guides.boundingBox();
    const flowBox = await page.locator(".react-flow").boundingBox();
    expect(guidesBox).not.toBeNull();
    expect(flowBox).not.toBeNull();
    expect(Math.abs((guidesBox?.width ?? 0) - (flowBox?.width ?? 0))).toBeLessThanOrEqual(2);
    expect(Math.abs((guidesBox?.height ?? 0) - (flowBox?.height ?? 0))).toBeLessThanOrEqual(2);

    await page.mouse.up();
    await expect(guides).toHaveCount(0, { timeout: 8_000 });
  });

  test("文本传参成功：空 prompt 的图片卡可点；请求体 prompt 含 <reference_text>，不带 text_paths", async ({
    page,
  }) => {
    resetCanvas();
    const reference = `参考正文-2c-${Date.now()}`;
    const source = await createTextNode(reference, { x: 220, y: 520 });
    const cardId = await createImageCard({ x: 760, y: 520 });
    await appendEdge(source.nodeId, cardId);
    await bootCanvas(page);

    // 提示词输入框与生成主钮都已迁进「详细编辑」Dialog（2026-10-30 用户令；
    // 生成钮固定在 Dialog 底栏）。动作全程在 Dialog 里做。
    const { dialog } = await openCardDetail(page, cardId);
    await expect(dialog.locator(PROMPT_INPUT)).toHaveValue("");
    const generateButton = dialog.locator(GENERATE_BUTTON);
    await expect(generateButton).toBeEnabled({ timeout: 20_000 });

    const generatePromise = page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        new URL(response.url()).pathname.endsWith("/api/generate/image"),
      { timeout: 30_000 },
    );
    await generateButton.click();
    const generateResponse = await generatePromise;
    expect(generateResponse.status(), "生成口应 201").toBe(201);

    const body = JSON.parse(generateResponse.request().postData() ?? "{}") as {
      prompt?: unknown;
      text_paths?: unknown;
    };
    expect(String(body.prompt)).toContain("<reference_text>");
    expect(String(body.prompt)).toContain(reference);
    expect(body).not.toHaveProperty("text_paths");
  });

  test("文本传参读失败：网关断连 ⇒ 不发请求、卡面亮原话（放最后，会杀本地网关）", async ({
    page,
  }) => {
    resetCanvas();
    const source = await createTextNode("读失败参考", { x: 220, y: 820 });
    const cardId = await createImageCard({ x: 760, y: 820 });
    await appendEdge(source.nodeId, cardId);
    await bootCanvas(page);

    const { dialog } = await openCardDetail(page, cardId);
    await expect(dialog.locator(PROMPT_INPUT)).toHaveValue("");
    const generateButton = dialog.locator(GENERATE_BUTTON);
    await expect(generateButton).toBeEnabled({ timeout: 20_000 });

    const generateRequests: string[] = [];
    page.on("request", (request) => {
      if (
        request.method() === "POST" &&
        new URL(request.url()).pathname.endsWith("/api/generate/image")
      ) {
        generateRequests.push(request.url());
      }
    });

    const gatewayPid = process.env.E2E_GATEWAY_PID ?? "";
    expect(gatewayPid, "跑本条必须给 E2E_GATEWAY_PID（本地网关进程）").not.toBe("");
    execSync(`taskkill /PID ${gatewayPid} /T /F`, { stdio: "ignore" });
    await page.waitForTimeout(500);

    await generateButton.click({ force: true });

    const note = dialog.locator(GENERATE_NOTE);
    await expect(note).toHaveAttribute("role", "alert", { timeout: 20_000 });
    await expect(note).toContainText("读不出来");
    await page.waitForTimeout(3_000);
    expect(generateRequests, "读正文失败后不许再发生成请求").toHaveLength(0);
  });
});
