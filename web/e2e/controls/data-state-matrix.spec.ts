/**
 * U8 控件 e2e：数据态矩阵（loading／empty／error／ready，2026-10-20，2c）。
 *
 * 口径来自 e1：数据态四格＝loading／empty／error／ready；`default/hover/focus/disabled`
 * 属视觉/交互态，不在这张矩阵里（焦点/键盘由 `interaction-focus.spec.ts` 覆盖）。
 *
 * 本文件只补**既有控件 spec 未覆盖的格子**，不重复造：
 *
 * | 数据面 | loading | empty | error | ready |
 * |---|---|---|---|---|
 * | 项目页 `projects-panel` | **本文件 :43** | `projects-home-topbar.spec.ts:457` | `gap-voice-project-assets.spec.ts:769` | 既有项目 spec（多条） |
 * | 首页最近项目 | 单元 `HomePage.test.tsx:231`（e2e N/A：首帧/缓存抢跑，loading 不可稳定观察） | `projects-home-topbar.spec.ts:457` | `projects-home-topbar.spec.ts:521` | 既有首页 spec |
 * | 素材库主体 `asset-center-panel` | **本文件 :63** | `assets-toolbar.spec.ts:332` | **本文件 :78** | 既有素材库 spec |
 * | 文件面板 | N/A（无独立 loading 面） | 单元 `FilePanel.test.tsx:134` | 单元 `FilePanel.test.tsx:140` | 既有文件 spec |
 *
 * 真实环境：真 `server.entry.main` + 真 vite 代理；不 mock 状态/回体。
 * 唯一的 `page.route` 只做 **200 响应延迟**（把 loading 态稳定住），不伪造 4xx/5xx；
 * error 态用浏览器真离线（`context.setOffline(true)`）制造。
 */

import { expect, test, type Page } from "@playwright/test";
import { requireEnvOrSkip } from "../helpers/envGate";

const BASE_URL = requireEnvOrSkip("E2E_BASE_URL", "拒绝猜测真栈入口").replace(/\/+$/, "");
const GATEWAY_URL = requireEnvOrSkip("E2E_GATEWAY_URL", "数据态矩阵需要真网关").replace(/\/+$/, "");

test.setTimeout(120_000);

const DELAY_MS = 1500;

async function delayGet(page: Page, pathname: string): Promise<void> {
  await page.route(`**${pathname}`, async (route) => {
    if (route.request().method() !== "GET") {
      await route.continue();
      return;
    }
    await new Promise((resolve) => setTimeout(resolve, DELAY_MS));
    await route.continue();
  });
}

test("【数据态·项目页】loading：GET /api/projects 未回前显示「加载中...」，回后进入就绪态", async ({
  page,
}) => {
  await delayGet(page, "/api/projects");
  await page.goto(`${BASE_URL}/#/projects`, { waitUntil: "domcontentloaded" });

  const panel = page.locator('[data-testid="projects-panel"]');
  await expect(panel).toBeVisible({ timeout: 30_000 });
  await expect(panel.getByText("加载中...", { exact: true })).toBeVisible();
  // 隔离根里通常有一个 ws 项目：就绪态可能是 list（有行）或 empty（真空根）。
  await expect(panel.getByText("加载中...", { exact: true })).toHaveCount(0, {
    timeout: 10_000,
  });
  await expect(
    page
      .locator('[data-testid="projects-list"], [data-testid="projects-empty"]')
      .first(),
  ).toBeVisible();
});

test("【数据态·素材库】loading：GET entities 未回前显示「正在加载主体…」，回后进空库", async ({
  page,
  request,
}) => {
  // ★ 环境前提：本格断言「回后进**空**库」（"暂无主体"）。资产库非空时跳过并写明；
  //   空库栈跑法见 web/e2e/README.md 的 P-429 空栈条目。
  const entities = await request.get(`${GATEWAY_URL}/api/asset-center/entities`);
  expect(entities.status(), "setup: GET /api/asset-center/entities").toBe(200);
  const entitiesBody = (await entities.json()) as { entities?: unknown[] };
  if ((entitiesBody.entities ?? []).length > 0) {
    test.skip(true, "需要空资产库（本栈已有主体）；见 web/e2e/README.md 的 P-429 空栈跑法");
    return;
  }
  await delayGet(page, "/api/asset-center/entities");
  await page.goto(`${BASE_URL}/#/assets`, { waitUntil: "domcontentloaded" });
  // ★ 2026-10-30 v3：资产页默认分区是「项目文件」，`asset-center-panel` 住在
  //   「创作资产」分区——先切分区（与 P-429 批次 A 的 bootAssets 同一条根因）。
  await page.getByTestId("assets-section-creative").click();

  await expect(page.getByTestId("asset-center-panel")).toBeVisible({
    timeout: 30_000,
  });
  await expect(page.getByText("主体加载中…", { exact: true })).toBeVisible();
  await expect(page.getByText("还没有主体", { exact: true })).toBeVisible({
    timeout: 10_000,
  });
});

test("【数据态·素材库】error：真离线加载 → asset-center-load-error 上屏", async ({
  page,
  context,
}) => {
  await page.goto(`${BASE_URL}/#/home`, { waitUntil: "domcontentloaded" });
  await expect(page.locator('[data-shell-page="home"]')).toBeVisible({
    timeout: 30_000,
  });

  await context.setOffline(true);
  try {
    await page.evaluate(() => {
      window.location.hash = "#/assets";
    });
    // 同上：默认分区是「项目文件」，先切「创作资产」。
    await page.getByTestId("assets-section-creative").click();
    await expect(page.getByTestId("asset-center-panel")).toBeVisible({
      timeout: 30_000,
    });
    await expect(
      page.locator('[data-action-ui-id="asset-center-load-error"]'),
    ).toBeVisible({ timeout: 15_000 });
  } finally {
    await context.setOffline(false);
  }
});
