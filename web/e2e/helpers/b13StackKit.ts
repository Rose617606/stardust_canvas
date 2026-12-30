/**
 * 批次 13 控件 e2e 的**共享栈操作**（测试专用，不进产品）。
 *
 * 与 `b13CanvasFixture.ts` 的分工：那边管「盘/接口夹具」，这边管「浏览器里怎么点」。
 * 两个 spec 各自还要保留自己的业务断言与假数据说明，所以只搬**纯动作**：
 * 起页、选中、建组、拖动、桩层、命中判据、错误收集。
 */
import { expect, type Page, type Response } from "@playwright/test";

import { readDiskCanvas, type BaselineNode } from "./b13CanvasFixture";

export interface RequestEntry {
  method: string;
  path: string;
  at: number;
}

export interface GroupMockCalls {
  execute: number;
  status: number;
}

/** Vite dev 的网关代理前缀（`vite.config.ts` 的 `/canvas-api` 键）。 */
const GATEWAY_PROXY_PREFIX = "/canvas-api";

/**
 * 取**网关侧**路径：剥掉 Vite 的 `/canvas-api` 前缀。
 *
 * ★ F1（2c 真栈评审）：页面请求是 `/canvas-api/api/canvas`，与 `/api/canvas` 直接
 * 比较恒不等 —— 所有「整份保存/读取」route 谓词与序列过滤都会静默失效。
 * 既有的个别 spec 用 `endsWith` 恰好躲过；本 helper 统一按前缀剥。
 */
export function pathnameOf(url: string): string {
  try {
    const pathname = new URL(url).pathname;
    if (pathname === GATEWAY_PROXY_PREFIX) return "/";
    if (pathname.startsWith(`${GATEWAY_PROXY_PREFIX}/`)) {
      return pathname.slice(GATEWAY_PROXY_PREFIX.length);
    }
    return pathname;
  } catch {
    return "";
  }
}

export function isFullCanvasPost(response: Response): boolean {
  return (
    response.request().method() === "POST" && pathnameOf(response.url()) === "/api/canvas"
  );
}

export function isFullCanvasGet(response: Response): boolean {
  return (
    response.request().method() === "GET" && pathnameOf(response.url()) === "/api/canvas"
  );
}

/** 收未捕获异常（`pageerror`）——用例末尾断空，证明注入没把页面打崩。 */
export function collectPageErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(String(error)));
  return errors;
}

/** 编组引导的记账键/卡 id（产品源：`web/src/canvas/GroupCoachMark.tsx` 的
 * `COACH_MARK_DISMISSED_STORAGE_KEY`／`COACH_MARK_ID`）。 */
const COACH_MARK_DISMISSED_STORAGE_KEY = "global.dismissedCoachMarks";
const COACH_MARK_ID = "canvas-group-intro";

/** 起页并等工具栏就绪＋每张基线卡可见。 */
export async function bootWorkspaceWithBaseline(
  page: Page,
  baseUrl: string,
  baseline: BaselineNode[],
): Promise<void> {
  // F4（2c 评审）：新 profile 每轮会弹编组引导，盖住提示栈/横幅。预置产品的记账键，
  // 让引导卡不再出现；不点 CTA、不改产品。
  await page.addInitScript(
    ({ key, markId }) => {
      try {
        const raw = globalThis.localStorage?.getItem(key);
        const parsed = raw === null || raw === undefined ? [] : JSON.parse(raw);
        const dismissed = Array.isArray(parsed) ? parsed : [];
        if (!dismissed.includes(markId)) dismissed.push(markId);
        globalThis.localStorage?.setItem(key, JSON.stringify(dismissed));
      } catch {
        // localStorage 不可用：引导账预置失败不影响本用例的判定对象。
      }
    },
    { key: COACH_MARK_DISMISSED_STORAGE_KEY, markId: COACH_MARK_ID },
  );
  await page.goto(`${baseUrl}/#/workspace`, { waitUntil: "domcontentloaded" });
  await expect(page.locator('[data-action-ui-id="canvas.toolbar"]')).toHaveAttribute(
    "data-canvas-ready",
    "true",
    { timeout: 30_000 },
  );
  for (const node of baseline) {
    await expect(page.locator(`[data-testid="rf__node-${node.id}"]`)).toBeVisible({
      timeout: 30_000,
    });
  }
}

/** 点选两张基线文本卡（第二张 Ctrl+点）⇒ 组工具条出现。 */
export async function selectBaselineTwo(page: Page, baseline: BaselineNode[]): Promise<void> {
  await page.locator(`[data-id="${baseline[0].id}"]`).click({ position: { x: 14, y: 14 } });
  await page
    .locator(`[data-id="${baseline[1].id}"]`)
    .click({ position: { x: 14, y: 14 }, modifiers: ["Control"] });
  await expect(page.locator('[data-action-ui-id="canvas.group-button"]')).toBeVisible({
    timeout: 10_000,
  });
}

/** 点「建组」，等组卡上屏且盘上出现 `type:"group"`；返回组 id。 */
export async function createGroupFromBaseline(
  page: Page,
  baseline: BaselineNode[],
  canvasJson: string,
): Promise<string> {
  await selectBaselineTwo(page, baseline);
  await page.locator('[data-action-ui-id="canvas.group-button"]').click();
  await expect(page.locator('[data-testid="canvas-group-node"]')).toHaveCount(1, {
    timeout: 20_000,
  });
  await expect
    .poll(
      () => readDiskCanvas(canvasJson).nodes.filter((node) => node.type === "group").length,
      { timeout: 20_000 },
    )
    .toBe(1);
  const group = readDiskCanvas(canvasJson).nodes.find((node) => node.type === "group");
  if (group?.id === undefined) throw new Error("盘上没有组节点");
  return group.id;
}

/** 在组卡头部空白处按住拖 dx/dy（避开右侧「跑这一组」钮）。 */
export async function dragGroup(page: Page, dx: number, dy: number): Promise<void> {
  const box = await page.locator('[data-testid="canvas-group-node"]').first().boundingBox();
  if (box === null) throw new Error("组卡没有包围盒");
  const point = { x: box.x + 6, y: box.y + Math.min(60, box.height / 2) };
  await page.mouse.move(point.x, point.y);
  await page.mouse.down();
  await page.mouse.move(point.x + dx, point.y + dy, { steps: 6 });
  await page.mouse.up();
}

/** 在节点左上区域按住拖 dx/dy（产生本地待落盘改动）。 */
export async function dragNodeBy(
  page: Page,
  nodeId: string,
  dx: number,
  dy: number,
): Promise<void> {
  const box = await page.locator(`[data-id="${nodeId}"]`).boundingBox();
  if (box === null) throw new Error(`节点 ${nodeId} 没有包围盒`);
  const point = { x: box.x + 18, y: box.y + 18 };
  await page.mouse.move(point.x, point.y);
  await page.mouse.down();
  await page.mouse.move(point.x + dx, point.y + dy, { steps: 6 });
  await page.mouse.up();
}

/** 提示中心点命中自己（或后代）——P-328「不被别的层盖住」的判据。 */
export async function centerHitsSelf(page: Page, testId: string): Promise<boolean> {
  return page.evaluate((wanted) => {
    const element = document.querySelector(`[data-testid="${wanted}"]`);
    if (element === null) return false;
    const rect = element.getBoundingClientRect();
    const target = document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2);
    return target !== null && target.closest(`[data-testid="${wanted}"]`) !== null;
  }, testId);
}

/** 装 `execute-group` 与状态口的固定回执；计数供 `execute === 0` 断言。 */
export async function installGroupMock(page: Page): Promise<GroupMockCalls> {
  const calls: GroupMockCalls = { execute: 0, status: 0 };
  let statusCalls = 0;
  await page.route("**/api/canvas/execute-group**", async (route) => {
    const url = new URL(route.request().url());
    if (route.request().method() === "POST" && url.pathname.endsWith("/execute-group")) {
      calls.execute += 1;
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          executionId: "b13-exec-1",
          totalLayers: 1,
          executableCount: 2,
          totalChildren: 2,
          skipped: { nonExecutableCount: 0 },
          message: "started",
          noop: false,
        }),
      });
    }
    if (route.request().method() === "GET" && url.pathname.endsWith("/status")) {
      calls.status += 1;
      statusCalls += 1;
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(
          statusCalls === 1
            ? { status: "running", completed: 0, failed: 0, pending: 2, error_message: null }
            : { status: "succeeded", completed: 2, failed: 0, pending: 0, error_message: null },
        ),
      });
    }
    return route.continue();
  });
  return calls;
}

/** 把所有整份保存改成 409 陈旧凭证（跑组入口拦截用例）。 */
export async function installStale409(page: Page): Promise<void> {
  await page.route("**/api/canvas", async (route) => {
    if (route.request().method() === "POST" && pathnameOf(route.request().url()) === "/api/canvas") {
      return route.fulfill({
        status: 409,
        contentType: "application/json",
        body: JSON.stringify({
          code: "CANVAS_STALE_VERSION_REJECTED",
          message: "b13 injected stale version",
        }),
      });
    }
    return route.continue();
  });
}
