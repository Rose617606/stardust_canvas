/**
 * 批次 12 控件 e2e（A 栈）：画布文档的「拉取代次闸」与「重载失败错误页」。
 *
 * 依据：`W4-B12-CONTROL-RECEIPT.md` 的 B2（慢旧不覆盖新）与 B6（重载失败）＋
 * `W4-B13-CONTROL-TEST-DISPATCH-SPEC.md` §1.2（2 例）。
 *
 * ## @fake 注入点（除下列外全部走真网关/真盘）
 * 1. `GET /api/canvas`：第一发复连重对齐**延迟 12s 并回 2 节点旧快照**（#6）。
 *    ★ 只延迟一发；第二发透传真后端（3 节点新快照）。旧体晚到只能靠代次闸丢弃。
 * 2. `GET /api/canvas`：整份重载时回 500（#7）。
 * 3. `POST /api/canvas`：整份保存回 409 `CANVAS_STALE_VERSION_REJECTED`（#7 造冲突横幅）。
 * ★ `routeWebSocket`（所有 /ws 连接）必须在 `page.goto` 之前装：装晚了已连上的那条 socket
 *   不受管、永远不会重连（B12 O3）。每条 socket 活 **1200ms** 再断——短于握手时
 *   不产生复连重对齐 GET（实测 400ms 无 GET）。
 *
 * ## 负向可红点（给 e1 下刀；写者不跑刀）
 * - #6 代次闸：把 `useCanvasDocument.fetchAndApplyServerCanvas` 里的
 *   `if (!isLatestServerFetch(generation)) return "skipped-stale"` 删掉 ⇒ 12s 后
 *   2 节点旧体把 3 节点打回去，采样 `nodeCount === 3` 红。
 * - #7 错误页：把 `load()` 的 `catch` 改成只 `setStatus("ready")`（不写 error）⇒
 *   「画布加载失败」/「重试」断言红。
 *
 * 环境：`E2E_BASE_URL`／`E2E_GATEWAY_URL`／`E2E_CANVAS_JSON`／`E2E_ISOLATION_ROOT`。
 */
import { expect, test } from "@playwright/test";
import path from "node:path";

import { requireEnvOrSkip } from "../helpers/envGate";
import {
  appendTextNodeViaFullSave,
  ensureBaselineCanvas,
  readDiskCanvas,
  type CanvasDocRecord,
} from "../helpers/b13CanvasFixture";
import {
  bootWorkspaceWithBaseline,
  collectPageErrors,
  dragNodeBy,
  isFullCanvasGet,
  isFullCanvasPost,
  pathnameOf,
} from "../helpers/b13StackKit";

const BASE_URL = requireEnvOrSkip("E2E_BASE_URL", "本件要真 Vite 栈").replace(/\/+$/, "");
const GATEWAY_BASE = requireEnvOrSkip("E2E_GATEWAY_URL", "本件要真网关").replace(/\/+$/, "");
const CANVAS_JSON = requireEnvOrSkip("E2E_CANVAS_JSON", "本件要隔离工作区的 canvas.json");
const ISOLATION_ROOT = requireEnvOrSkip("E2E_ISOLATION_ROOT", "本件只许写隔离根");

const BASELINE_NAMES = ["b13-merge-one.md", "b13-merge-two.md"] as const;
const THIRD_NODE_ID = "b13-merge-three";
const THIRD_NODE_NAME = "b13-merge-three.md";

/** 慢旧用例的注入参数（与 2c 的 b12-batch2 S5 同口径）。 */
const DELAYED_STALE_MS = 12_000;
const SOCKET_CHURN_ALIVE_MS = 1_200;
const SAMPLE_INTERVAL_MS = 1_000;
const SAMPLE_COUNT = 3;

test.describe.configure({ mode: "serial" });
test.setTimeout(240_000);

async function baseline() {
  return ensureBaselineCanvas({
    gatewayBase: GATEWAY_BASE,
    canvasJson: CANVAS_JSON,
    names: BASELINE_NAMES,
  });
}

test.beforeAll(() => {
  const root = path.resolve(ISOLATION_ROOT);
  const canvasPath = path.resolve(CANVAS_JSON);
  const relative = path.relative(root, canvasPath);
  if (
    relative === "" ||
    relative === ".." ||
    relative.startsWith(`..${path.sep}`) ||
    path.isAbsolute(relative)
  ) {
    throw new Error(
      `E2E_CANVAS_JSON 不在隔离根下：${canvasPath}（隔离根 ${root}）——拒绝写真实工作区`,
    );
  }
});

// ── #6 慢旧不覆盖新（拉取代次闸）─────────────────────────────────────────

test("@b13 @fake @real 慢旧不覆盖新（拉取代次闸）：第一发延迟 12s 回旧 2 节点，第二发真后端回新 3 节点，旧体晚到不回退", async ({
  page,
}) => {
  const errors = collectPageErrors(page);
  const seeded = await baseline();

  // ★ routeWebSocket 必须在 goto 之前装（见模块头）。
  let churn = false;
  const sockets: Array<{ close: () => void }> = [];
  await page.routeWebSocket("**/ws", (socket) => {
    sockets.push({ close: () => socket.close() });
    socket.connectToServer();
    if (churn) {
      // 活 1200ms 再断：短于握手会被当成「没连上」，不触发复连重对齐（B12 O3）。
      setTimeout(() => {
        try {
          socket.close();
        } catch {
          // 已被另一端关掉：重连节拍由下一轮接管。
        }
      }, SOCKET_CHURN_ALIVE_MS);
    }
  });

  let delayArmed = false;
  /**
   * Q2（2c 评审）：`passThroughGets` 只统计**延迟窗口开始之后**的透传 GET。
   * 从 boot 起计会把首载那一发也算进来，断言「第二发走了真后端」就被稀释。
   */
  let delayedWindowStarted = false;
  let delayedGets = 0;
  let passThroughGets = 0;
  let staleFulfilled = false;
  let releaseDelayed: () => void = () => undefined;
  const delayedFinished = new Promise<void>((resolve) => {
    releaseDelayed = resolve;
  });
  let markDelayedStarted: () => void = () => undefined;
  const delayedStarted = new Promise<void>((resolve) => {
    markDelayedStarted = resolve;
  });
  let staleSnapshot: CanvasDocRecord | null = null;

  await page.route("**/api/canvas", async (route) => {
    if (
      route.request().method() !== "GET" ||
      pathnameOf(route.request().url()) !== "/api/canvas"
    ) {
      return route.continue();
    }
    if (!delayArmed || staleSnapshot === null) {
      if (delayedWindowStarted) passThroughGets += 1;
      return route.continue();
    }
    delayArmed = false;
    delayedWindowStarted = true;
    delayedGets += 1;
    markDelayedStarted();
    await new Promise((resolve) => setTimeout(resolve, DELAYED_STALE_MS));
    try {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(staleSnapshot),
      });
      staleFulfilled = true;
    } finally {
      releaseDelayed();
    }
  });

  await bootWorkspaceWithBaseline(page, BASE_URL, seeded);
  // 让首连稳定、首载完成；快照必须是**加第三张卡之前**的 2 节点旧体。
  await page.waitForTimeout(900);
  staleSnapshot = readDiskCanvas(CANVAS_JSON) as CanvasDocRecord;
  expect(staleSnapshot.nodes.length, "旧快照应是 2 节点").toBe(2);

  delayArmed = true;
  churn = true;
  for (const socket of sockets) socket.close();

  await Promise.race([
    delayedStarted,
    new Promise((_, reject) =>
      setTimeout(() => reject(new Error("12s 内没等到第一发复连重对齐 GET")), 15_000),
    ),
  ]);

  // 1s 后另一写入者（runner 直打网关）给盘上**加第三张卡**：结构变化才会被
  // `structureStamp` 判成「变了」（纯挪位置不算）。
  await page.waitForTimeout(1_000);
  await appendTextNodeViaFullSave(
    { gatewayBase: GATEWAY_BASE, canvasJson: CANVAS_JSON },
    { id: THIRD_NODE_ID, name: THIRD_NODE_NAME, position: { x: 920, y: 380 } },
  );

  await expect.poll(() => page.locator(".react-flow__node").count(), { timeout: 25_000 }).toBe(3);
  await expect(page.locator(`[data-id="${THIRD_NODE_ID}"]`), "第三张卡应已上屏").toBeVisible({
    timeout: 15_000,
  });
  expect(passThroughGets, "第二次复连重对齐应走真后端").toBeGreaterThan(0);

  // 等旧体「真的送达浏览器」（fulfill 之后才采样——这是本条用例的承重点）。
  await Promise.race([
    delayedFinished,
    new Promise((_, reject) =>
      setTimeout(() => reject(new Error("旧快照 12s 延迟未在 30s 内完成")), 30_000),
    ),
  ]);
  expect(staleFulfilled, "延迟的旧快照应成功送达（见证代次闸而不是断网）").toBe(true);
  expect(delayedGets).toBe(1);

  const samples: number[] = [];
  for (let index = 0; index < SAMPLE_COUNT; index += 1) {
    await page.waitForTimeout(SAMPLE_INTERVAL_MS);
    samples.push(await page.locator(".react-flow__node").count());
  }
  expect(samples, `旧 2 节点体到达后画面回退了：${samples.join(",")}`).toEqual([3, 3, 3]);
  await expect(page.locator(`[data-id="${THIRD_NODE_ID}"]`)).toBeVisible();
  expect(errors).toEqual([]);
});

// ── #7 重载失败 → 错误页 ────────────────────────────────────────────────

test("@b13 @fake 重载失败→错误页：冲突横幅点「重新加载」＋GET 500 ⇒「画布加载失败」＋「重试」，横幅消失", async ({
  page,
}) => {
  const errors = collectPageErrors(page);
  const seeded = await baseline();
  await bootWorkspaceWithBaseline(page, BASE_URL, seeded);

  let rejectSaves = false;
  let failGets = false;
  await page.route("**/api/canvas", async (route) => {
    const pathname = pathnameOf(route.request().url());
    if (route.request().method() === "POST" && pathname === "/api/canvas" && rejectSaves) {
      return route.fulfill({
        status: 409,
        contentType: "application/json",
        body: JSON.stringify({
          code: "CANVAS_STALE_VERSION_REJECTED",
          message: "b13 injected stale version",
        }),
      });
    }
    if (route.request().method() === "GET" && pathname === "/api/canvas" && failGets) {
      return route.fulfill({
        status: 500,
        contentType: "application/json",
        body: JSON.stringify({ code: "INTERNAL_ERROR", message: "b13 mock reload failure" }),
      });
    }
    return route.continue();
  });

  rejectSaves = true;
  const saveAfterDrag = page.waitForResponse(isFullCanvasPost, { timeout: 20_000 });
  await dragNodeBy(page, seeded[0].id, 25, 15);
  expect((await saveAfterDrag).status()).toBe(409);

  const banner = page.locator('[data-testid="canvas-save-error"]');
  await expect(banner).toBeVisible({ timeout: 20_000 });
  await expect(banner).toHaveAttribute("data-conflict-context", "other-writer");

  // 重载这一发：整份 GET 失败；保存注入撤掉（避免把 reload 与 save 两路混在一起）。
  rejectSaves = false;
  failGets = true;
  const reloadGet = page.waitForResponse(isFullCanvasGet, { timeout: 20_000 });
  await banner.getByRole("button", { name: "重新加载", exact: true }).click();
  expect((await reloadGet).status(), "注入的整份重载 GET 应回 500").toBe(500);

  const errorPage = page.locator('div[role="alert"]').filter({ hasText: "画布加载失败" });
  await expect(errorPage, "读失败应进整页错误态").toBeVisible({ timeout: 20_000 });
  await expect(errorPage).toContainText("画布加载失败：b13 mock reload failure");
  await expect(errorPage.getByRole("button", { name: "重试", exact: true })).toBeVisible();
  await expect(banner, "错误页态下冲突横幅应消失").toHaveCount(0);
  expect(errors).toEqual([]);
});
