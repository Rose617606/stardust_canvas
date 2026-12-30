/**
 * 底栏建节点 ＋ 三态模式组（2026-10-27）—— **新增**的真机 spec。
 *
 * ★ 口径（用户两次改口后的定稿）：
 * - **双击空白建节点恢复**，与底栏**并存**（本文件第一条钉"双击仍开菜单"）；
 * - 底栏七钮：文本/表格直接建，图片/视频/音频直达媒体屏，ComfyUI 工作流直达清单；
 * - 模式组三态：选择（V）／框选（B）／小手（H），默认选择；Space 临时平移。
 *
 * ★ 本文件**不改**任何既有双击 spec（`canvas-text-card`/`canvas-table-card` 等保留原口径）。
 *
 * 环境：默认真栈（`E2E_BASE_URL`／`E2E_GATEWAY_URL`／`E2E_CANVAS_JSON`），
 *      与 `realKit` 的 bootWorkspace 同一套；推荐给一份干净工作区。
 */
import { expect, test, type Page } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

import {
  CANVAS_JSON,
  bootWorkspace,
  clickCanvasToolbarAdd,
  doubleClickBlankSpot,
  findBlankCanvasPoint,
  openAddMenuViaToolbar,
} from "./helpers/realKit";

test.describe.configure({ mode: "serial" });

const MENU_SELECTOR = '[data-action-ui-id="canvas.add-node-menu"]';
const MODE_SELECT = '[data-action-ui-id="canvas.toolbar-mode-select"]';
const MODE_BOX = '[data-action-ui-id="canvas.toolbar-mode-box"]';
const MODE_HAND = '[data-action-ui-id="canvas.toolbar-mode-hand"]';

async function bootReady(page: Page): Promise<void> {
  await bootWorkspace(page);
  await expect(page.locator('[data-action-ui-id="canvas.toolbar"]')).toHaveAttribute(
    "data-canvas-ready",
    "true",
    { timeout: 30_000 },
  );
}

function readCanvas(): { nodes: Array<{ id?: string; type?: string; data?: Record<string, unknown> }> } {
  return JSON.parse(fs.readFileSync(CANVAS_JSON, "utf8")) as {
    nodes: Array<{ id?: string; type?: string; data?: Record<string, unknown> }>;
  };
}

async function viewportTransform(page: Page): Promise<string> {
  return page.locator(".react-flow__viewport").evaluate((element) => {
    return getComputedStyle(element).transform;
  });
}

async function dragBlank(page: Page, spot: { x: number; y: number }): Promise<void> {
  await page.mouse.move(spot.x, spot.y);
  await page.mouse.down();
  await page.mouse.move(spot.x + 180, spot.y + 120, { steps: 12 });
}

test.describe("双击入口恢复（与底栏并存）", () => {
  test("双击空白仍打开建节点菜单；Esc 收得掉", async ({ page }) => {
    await bootReady(page);
    await doubleClickBlankSpot(page);
    await expect(page.locator(MENU_SELECTOR)).toBeVisible({ timeout: 15_000 });
    await page.keyboard.press("Escape");
    await expect(page.locator(MENU_SELECTOR)).toHaveCount(0);
  });
});

test.describe("三态模式组", () => {
  test("默认选择；B/H/V 同步 aria-pressed；输入框聚焦不抢键", async ({ page }) => {
    await bootReady(page);
    const select = page.locator(MODE_SELECT);
    const box = page.locator(MODE_BOX);
    const hand = page.locator(MODE_HAND);

    await expect(select).toHaveAttribute("aria-pressed", "true");
    await expect(box).toHaveAttribute("aria-pressed", "false");
    await expect(hand).toHaveAttribute("aria-pressed", "false");

    await page.keyboard.press("b");
    await expect(box).toHaveAttribute("aria-pressed", "true");
    await page.keyboard.press("h");
    await expect(hand).toHaveAttribute("aria-pressed", "true");
    await page.keyboard.press("v");
    await expect(select).toHaveAttribute("aria-pressed", "true");

    // 输入框聚焦：V/B/H 是打字，不许切模式。
    await page.evaluate(() => {
      const input = document.createElement("input");
      input.setAttribute("data-e2e-mode-guard", "1");
      document.body.appendChild(input);
      input.focus();
    });
    await page.keyboard.press("h");
    await expect(select).toHaveAttribute("aria-pressed", "true");
    await page.evaluate(() => document.querySelector('[data-e2e-mode-guard="1"]')?.remove());
  });

  test("选择：拖空白不动作；框选：拖空白出框；小手：拖空白平移；Space 临时平移", async ({
    page,
  }) => {
    await bootReady(page);
    const spot = await findBlankCanvasPoint(page);

    // 默认选择：空白拖拽不动作（视口不变、无框选框）。
    const transformBefore = await viewportTransform(page);
    await dragBlank(page, spot);
    await expect(page.locator(".react-flow__selection")).toHaveCount(0);
    await page.mouse.up();
    expect(await viewportTransform(page)).toBe(transformBefore);

    // 框选：拖空白出框选框（B）。
    await page.keyboard.press("b");
    await expect(page.locator(MODE_BOX)).toHaveAttribute("aria-pressed", "true");
    await dragBlank(page, spot);
    await expect(page.locator(".react-flow__selection")).toBeVisible();
    await page.mouse.up();

    // 小手：拖空白平移（H）——视口变换必须变。
    await page.keyboard.press("h");
    await expect(page.locator(MODE_HAND)).toHaveAttribute("aria-pressed", "true");
    const transformBeforePan = await viewportTransform(page);
    await dragBlank(page, spot);
    await page.mouse.up();
    expect(await viewportTransform(page)).not.toBe(transformBeforePan);

    // 选择模式 + 空格：临时平移（panActivationKeyCode="Space"）。
    await page.keyboard.press("v");
    await expect(page.locator(MODE_SELECT)).toHaveAttribute("aria-pressed", "true");
    const transformBeforeSpace = await viewportTransform(page);
    await page.keyboard.down("Space");
    await dragBlank(page, spot);
    await page.mouse.up();
    await page.keyboard.up("Space");
    expect(await viewportTransform(page)).not.toBe(transformBeforeSpace);
  });
});

test.describe("底栏建节点（与双击并存）", () => {
  test("底栏「文本」→ POST 201 → 卡上屏＋盘上 .md", async ({ page }) => {
    await bootReady(page);
    const createPromise = page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        new URL(response.url()).pathname.endsWith("/api/canvas/text-node"),
      { timeout: 20_000 },
    );
    await clickCanvasToolbarAdd(page, "text");
    const response = await createPromise;
    expect(response.status()).toBe(201);
    const receipt = (await response.json()) as { nodeId?: string; path?: string };
    const nodeId = receipt.nodeId ?? "";
    expect(nodeId).not.toBe("");
    expect(receipt.path ?? "").toMatch(/\.md$/);
    await expect(page.locator(`[data-testid="rf__node-${nodeId}"]`)).toBeVisible({
      timeout: 20_000,
    });
    // 盘上按 nodeId 找（不拿"文件存在与否"当基线：空工作区首建前 canvas.json 还没有）。
    await expect
      .poll(() => readCanvas().nodes.some((node) => node.id === nodeId), { timeout: 10_000 })
      .toBe(true);
    const markdownPath = path.join(path.dirname(CANVAS_JSON), receipt.path ?? "");
    await expect.poll(() => fs.existsSync(markdownPath), { timeout: 10_000 }).toBe(true);
  });

  test("框选 Partial：框只压住卡的一半也能选中（v12 实际行为）", async ({ page }) => {
    await bootReady(page);
    const card = page.locator('[data-testid^="rf__node-"]').last();
    await expect(card).toBeVisible({ timeout: 15_000 });
    const box = await card.boundingBox();
    expect(box).not.toBeNull();
    // 从卡的左上外侧起框，框住卡的左上 1/4（Partial＝与框相交即选）。
    const start = { x: (box?.x ?? 0) - 40, y: (box?.y ?? 0) - 40 };
    const end = {
      x: (box?.x ?? 0) + (box?.width ?? 0) / 2,
      y: (box?.y ?? 0) + (box?.height ?? 0) / 2,
    };
    await page.keyboard.press("b");
    await page.mouse.move(start.x, start.y);
    await page.mouse.down();
    await page.mouse.move(end.x, end.y, { steps: 12 });
    await page.mouse.up();
    await expect(card).toHaveClass(/selected/);
    await page.keyboard.press("v");
  });

  test("底栏「表格」→ POST 201 → 表格卡上屏＋盘上 type=table", async ({ page }) => {
    await bootReady(page);
    const createPromise = page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        new URL(response.url()).pathname.endsWith("/api/canvas/table-node"),
      { timeout: 20_000 },
    );
    await clickCanvasToolbarAdd(page, "table");
    const response = await createPromise;
    expect(response.status()).toBe(201);
    const receipt = (await response.json()) as { nodeId?: string; tablePath?: string };
    expect(receipt.nodeId ?? "").not.toBe("");
    await expect(page.locator(`[data-testid="rf__node-${receipt.nodeId}"]`)).toBeVisible({
      timeout: 20_000,
    });
    await expect
      .poll(
        () => readCanvas().nodes.find((node) => node.id === receipt.nodeId) !== undefined,
        { timeout: 10_000 },
      )
      .toBe(true);
    const created = readCanvas().nodes.find((node) => node.id === receipt.nodeId);
    expect(created?.type).toBe("table");
    expect(String(created?.data?.tablePath ?? "")).not.toBe("");
  });

  test("底栏「图片」→ 媒体屏＋GET /api/assets（不经过类型总览）", async ({ page }) => {
    await bootReady(page);
    const assetsPromise = page.waitForResponse(
      (response) =>
        response.request().method() === "GET" &&
        new URL(response.url()).pathname.endsWith("/api/assets"),
      { timeout: 20_000 },
    );
    const menu = await openAddMenuViaToolbar(page, "image");
    expect((await assetsPromise).status()).toBe(200);
    await expect(menu.getByText("选择资源").first()).toBeVisible();
    await expect(page.locator('[data-action-ui-id="asset-picker.upload.pick"]')).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.locator(MENU_SELECTOR)).toHaveCount(0);
  });

  test("底栏「ComfyUI 工作流」→ 工作流清单屏＋GET /api/canvas/workflows", async ({ page }) => {
    await bootReady(page);
    const workflowsPromise = page.waitForResponse(
      (response) =>
        response.request().method() === "GET" &&
        new URL(response.url()).pathname.endsWith("/api/canvas/workflows"),
      { timeout: 20_000 },
    );
    const menu = await openAddMenuViaToolbar(page, "workflow");
    expect((await workflowsPromise).status()).toBe(200);
    await expect(menu.getByText("挑一条工作流")).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.locator(MENU_SELECTOR)).toHaveCount(0);
  });
});

// ── 批次 13 追加（append-only）：七钮清单＋3D 禁用 ─────────────────────────
//
// 缺口依据：`W4-BATCH13-CONTROL-TEST-PLAN.md` §1「底栏七钮与 3D 禁用（0 命中）」。
// 负向可红点（给 e1）：把 `CANVAS_TOOLBAR_ADD_DIRECTOR_3D_ACTION_ID` 那颗钮的
// `disabled` 去掉 ⇒ `toBeDisabled()` 红；少画/多画一颗创建钮 ⇒ `toHaveCount(7)` 红。

test("@b13 @real 底栏七钮清单与 3D 禁用：恰 7 颗、文案逐字、director-3d disabled、其余 6 颗可用", async ({
  page,
}) => {
  // 文字标签在 `xl` 断点（1280px）以上才显示；固定 1440 宽读文案，避免断点边缘抖动。
  await page.setViewportSize({ width: 1440, height: 900 });
  await bootReady(page);

  const addButtons = page.locator('[data-action-ui-id^="canvas.toolbar-add-"]');
  await expect(addButtons, "底栏创建钮应恰 7 颗").toHaveCount(7);

  const expected = [
    { id: "canvas.toolbar-add-text", label: "文本", disabled: false },
    { id: "canvas.toolbar-add-table", label: "表格", disabled: false },
    { id: "canvas.toolbar-add-image", label: "图片", disabled: false },
    { id: "canvas.toolbar-add-video", label: "视频", disabled: false },
    { id: "canvas.toolbar-add-audio", label: "音频", disabled: false },
    { id: "canvas.toolbar-add-director-3d", label: "3D 导演台", disabled: true },
    { id: "canvas.toolbar-add-comfyui-workflow", label: "ComfyUI 工作流", disabled: false },
  ] as const;

  for (const item of expected) {
    const button = page.locator(`[data-action-ui-id="${item.id}"]`);
    await expect(button, `${item.id} 应可见`).toBeVisible();
    await expect(button, `${item.id} 文案应为「${item.label}」`).toContainText(item.label);
    if (item.disabled) {
      await expect(button, `${item.id} 是占位控件，必须 disabled`).toBeDisabled();
    } else {
      await expect(button, `${item.id} 应可用`).toBeEnabled();
    }
  }
});
