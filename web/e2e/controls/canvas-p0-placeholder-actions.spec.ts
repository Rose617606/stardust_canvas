/**
 * 2c 缺口 #15 · P0 占位卡三动作（2026-10-27；2026-11-05 批次 B：自带种子）。
 *
 * 判据（e1）：
 * - 删除 → `POST /api/canvas/placeholder/cleanup`（204）；停止 → `POST /api/generation/cancel`；
 *   排队取消 → `POST /api/generation-queue/cancel`；
 * - **缺路由**动作 disabled ＋ 原因可见：反馈 / 继续排队。
 *   ★ P-275-b（2026-10-27）：重试已接真路由（`POST /api/generation/retry`）——并发档
 *   ＋ `retryPayload` 时**可用**。旧断言「重试 disabled／原因含『重试接口未接』」与新
 *   产品语义相反，用例 4 已按现产品改写（不是静默删除）。
 *
 * 环境：`E2E_BASE_URL`／`E2E_GATEWAY_URL`／`E2E_CANVAS_JSON`（隔离栈的真工作区）。
 *
 * ── 种子（本件自造，不依赖 runner 手工播种）────────────────────────────
 * 1. 用例开头整份写 `E2E_CANVAS_JSON`（5 张 `type=placeholder`，`createdAt` 取当下）；
 * 2. 同时写队列归属记录（`<workspace>/../data/.stardust/generation-queue.json`）——
 *    冷加载清扫只留「有归属」的在途卡（判据＝`canvas/generation_sweep.py` 的
 *    `owns_generation_node`）：`recoverable_error` 无归属会被 `demote_to_unknown`，
 *    `pending` 超两分钟宽限窗会被判孤儿转 `status_unknown`（实测见 2026-11-05 日志：
 *    `canvas-sweep-demote-recoverable` / `canvas-sweep-orphan-placeholder`）。
 *    队列根按隔离栈布局推导（`ws/../data`＝`STARDUST_DATA_DIR`）；栈若改用别的数据根，
 *    显式传 `E2E_GENERATION_QUEUE_JSON`。
 * 3. `beforeAll` 记下原画布/原队列文件字节，`afterAll` 原样恢复（没有则删除）。
 *
 * ★ 防误写：没有显式 `E2E_CANVAS_JSON` 时**拒绝播种**（不拿默认路径当别人的工作区）。
 * ★ 读数口径：本件当前 untracked，标「测试件未入库（待控制者提交）」。
 */
import fs from "node:fs";
import path from "node:path";
import { test, expect, type Page } from "@playwright/test";

import { CANVAS_JSON, bootWorkspace } from "../helpers/realKit";

const DELETE_PATH = "/api/canvas/placeholder/cleanup";
const STOP_PATH = "/api/generation/cancel";
const QUEUE_CANCEL_PATH = "/api/generation-queue/cancel";
const NOTE = '[data-testid="media-node-placeholder-note"]';
const DISABLED_REASON = '[data-testid="media-node-placeholder-disabled-reason"]';

/** 队列根＝`STARDUST_DATA_DIR`（隔离栈布局：`<root>/ws/canvas.json` ＋ `<root>/data`）。 */
const QUEUE_JSON =
  process.env.E2E_GENERATION_QUEUE_JSON ??
  path.resolve(path.dirname(CANVAS_JSON), "..", "data", ".stardust", "generation-queue.json");

const WORKSPACE_DIR = path.dirname(CANVAS_JSON);

/** 一张占位卡：`queueStatus` 有值 ⇒ 同时写一条队列归属记录（挡住冷加载清扫）。 */
interface PlaceholderSeed {
  id: string;
  status: string;
  data?: Record<string, unknown>;
  queueStatus?: "queued" | "running";
}

function readOrNull(filePath: string): string | null {
  try {
    return fs.readFileSync(filePath, "utf8");
  } catch {
    return null;
  }
}

function restoreOrRemove(filePath: string, original: string | null): void {
  if (original === null) {
    fs.rmSync(filePath, { force: true });
    return;
  }
  fs.writeFileSync(filePath, original, "utf8");
}

/**
 * 写画布＋队列归属种子。**调用点必须在 `page.goto` 之前**：网关在冷加载时读盘，
 * 清扫用的所有权快照也是那一刻读的。
 */
function seedWorkspace(cards: readonly PlaceholderSeed[]): void {
  if (process.env.E2E_CANVAS_JSON === undefined) {
    throw new Error(
      "P0 种子会整份覆盖 canvas.json——必须显式给 E2E_CANVAS_JSON（拒绝写默认工作区）",
    );
  }
  const now = Date.now();
  const nodes = cards.map((card, index) => ({
    id: card.id,
    type: "placeholder",
    positions: {
      workflow: { x: 80 + (index % 3) * 380, y: 80 + Math.floor(index / 3) * 460 },
    },
    size: { width: 340, height: 420 },
    sizes: { workflow: { width: 340, height: 420 } },
    data: {
      prompt: "P0 控制网占位卡",
      model: "H3 文生视频",
      mediaType: "video",
      createdAt: new Date(now).toISOString(),
      ...card.data,
      status: card.status,
    },
  }));
  fs.writeFileSync(
    CANVAS_JSON,
    JSON.stringify({ version: 1, mode: "workflow", nodes, edges: [] }, null, 2),
    "utf8",
  );

  // 归属记录必须**整份合法**：`read_generation_queue_ownership` 遇到任一条无效记录
  // 就把整份快照判成 unknown（等于没有归属，清扫照旧 demote）。
  const records = cards
    .filter((card): card is PlaceholderSeed & { queueStatus: "queued" | "running" } =>
      card.queueStatus !== undefined,
    )
    .map((card, index) => ({
      id: `p0-own-${card.id}-${String(index)}`,
      model: "H3 文生视频",
      backend: "comfyui",
      mediaType: "video",
      source: "canvas",
      status: card.queueStatus,
      // 归属判定要求 processId 活着；用测试进程自己的 pid（整条用例期间存活）。
      processId: process.pid,
      workspaceDir: WORKSPACE_DIR,
      placeholderId: card.id,
      enqueuedAt: now,
      updatedAt: now,
    }));
  fs.mkdirSync(path.dirname(QUEUE_JSON), { recursive: true });
  fs.writeFileSync(
    QUEUE_JSON,
    JSON.stringify({ schemaVersion: 1, records }, null, 2),
    "utf8",
  );
}

const ALL_PLACEHOLDERS: readonly PlaceholderSeed[] = [
  { id: "ph-error", status: "error", data: { errorMessage: "P0 失败：本地轨工作流取不到" } },
  {
    id: "ph-concurrency",
    status: "error",
    data: {
      errorReason: "concurrency_limit",
      errorMessage: "P0 并发已满",
      retryPayload: { kind: "video", prompt: "再来一次" },
    },
  },
  {
    id: "ph-recoverable",
    status: "recoverable_error",
    data: { errorMessage: "P0 连接被重置" },
    queueStatus: "running",
  },
  { id: "ph-pending", status: "pending", queueStatus: "queued" },
  { id: "ph-paused", status: "queue_paused" },
];

let originalCanvas: string | null = null;
let originalQueue: string | null = null;

test.beforeAll(() => {
  originalCanvas = readOrNull(CANVAS_JSON);
  originalQueue = readOrNull(QUEUE_JSON);
});

test.afterAll(() => {
  restoreOrRemove(QUEUE_JSON, originalQueue);
  restoreOrRemove(CANVAS_JSON, originalCanvas);
});

function pathnameOf(url: string): string {
  return new URL(url).pathname;
}

function card(page: Page, nodeId: string) {
  return page.locator(`[data-testid="rf__node-${nodeId}"]`);
}

function canvasHasNode(nodeId: string): boolean {
  try {
    const document = JSON.parse(fs.readFileSync(CANVAS_JSON, "utf8")) as {
      nodes?: Array<{ id?: string }>;
    };
    return (document.nodes ?? []).some((node) => node.id === nodeId);
  } catch {
    return true;
  }
}

async function bootCanvas(page: Page): Promise<void> {
  await bootWorkspace(page);
  await expect(page.locator('[data-action-ui-id="canvas.toolbar"]')).toHaveAttribute(
    "data-canvas-ready",
    "true",
    { timeout: 30_000 },
  );
}

test.describe("2c #15 P0 占位卡动作（真路由；自带种子）", () => {
  test.setTimeout(3 * 60_000);

  test("删除：POST /api/canvas/placeholder/cleanup 204 → 卡消失或成功语上屏", async ({
    page,
  }) => {
    seedWorkspace(ALL_PLACEHOLDERS);
    await bootCanvas(page);
    const target = card(page, "ph-error");
    await expect(target).toBeVisible({ timeout: 30_000 });
    const deleteButton = target.locator('[data-testid="media-node-placeholder-delete"]');
    await expect(deleteButton).toBeEnabled({ timeout: 10_000 });

    const requestPromise = page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        pathnameOf(response.url()).endsWith(DELETE_PATH),
      { timeout: 20_000 },
    );
    await deleteButton.click();
    const response = await requestPromise;
    expect(response.status(), "cleanup 成功口应 204").toBe(204);

    // 权威面：服务端画布已没有这张节点（204 的实际效果）。
    await expect.poll(() => canvasHasNode("ph-error"), { timeout: 10_000 }).toBe(false);

    // 页内跟上：卡被卸掉，或成功语上屏（刷新被本地改动挡住时 note 仍会带“已删除”）。
    await expect
      .poll(
        async () => {
          const visible = await target.isVisible().catch(() => false);
          if (!visible) return true;
          const note = target.locator(NOTE);
          return (await note.textContent().catch(() => ""))?.includes("已删除");
        },
        { timeout: 30_000 },
      )
      .toBe(true);
  });

  test("停止生成：POST /api/generation/cancel → 按真回执说“已停止”或“没有可停止任务”", async ({
    page,
  }) => {
    seedWorkspace(ALL_PLACEHOLDERS);
    await bootCanvas(page);
    const target = card(page, "ph-recoverable");
    await expect(target).toBeVisible({ timeout: 30_000 });
    const cancelButton = target.locator('[data-testid="media-node-placeholder-cancel"]');
    await expect(cancelButton).toBeEnabled({ timeout: 10_000 });

    const requestPromise = page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        pathnameOf(response.url()).endsWith(STOP_PATH),
      { timeout: 20_000 },
    );
    await cancelButton.click();
    const response = await requestPromise;
    expect([200, 201], `cancel 路由应 2xx，实际 ${String(response.status())}`).toContain(
      response.status(),
    );
    const body = (await response.json()) as { cancelled?: unknown };
    const note = target.locator(NOTE);
    await expect(note).toBeVisible({ timeout: 20_000 });
    if (body.cancelled === true) {
      await expect(note).toContainText("已停止生成。");
    } else if (body.cancelled === false) {
      await expect(note).toContainText("后端查不到正在跑的任务，节点保持原样。");
    } else {
      await expect(note).toHaveAttribute("role", "alert");
    }
  });

  test("取消排队：POST /api/generation-queue/cancel → 按真回执说“已取消”或“没有排队记录”", async ({
    page,
  }) => {
    seedWorkspace(ALL_PLACEHOLDERS);
    await bootCanvas(page);
    const target = card(page, "ph-pending");
    await expect(target).toBeVisible({ timeout: 30_000 });
    const queueCancel = target.locator('[data-testid="media-node-placeholder-queue-cancel"]');
    await expect(queueCancel).toBeEnabled({ timeout: 10_000 });

    const requestPromise = page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        pathnameOf(response.url()).endsWith(QUEUE_CANCEL_PATH),
      { timeout: 20_000 },
    );
    await queueCancel.click();
    const response = await requestPromise;
    expect([200, 201], `queue cancel 路由应 2xx，实际 ${String(response.status())}`).toContain(
      response.status(),
    );
    const body = (await response.json()) as { paused?: unknown };
    const note = target.locator(NOTE);
    await expect(note).toBeVisible({ timeout: 20_000 });
    if (body.paused === true) {
      await expect(note).toContainText("排队已经取消，节点转为暂停。");
    } else if (body.paused === false) {
      await expect(note).toContainText("后端没有这条排队记录，节点保持原样。");
    } else {
      await expect(note).toHaveAttribute("role", "alert");
    }
  });

  test("缺路由动作：反馈/继续排队 disabled＋原因可见；重试已接真路由（P-275-b）⇒ 可用", async ({
    page,
  }) => {
    seedWorkspace(ALL_PLACEHOLDERS);
    await bootCanvas(page);
    const concurrency = card(page, "ph-concurrency");
    const paused = card(page, "ph-paused");
    await expect(concurrency).toBeVisible({ timeout: 30_000 });
    await expect(paused).toBeVisible({ timeout: 30_000 });

    // ★ P-275-b（2026-10-27）：重试有真路由（POST /api/generation/retry），并发档
    //   ＋ retryPayload 时按钮**可用**——旧断言「disabled / 重试接口未接」已反转。
    const retry = concurrency.locator('[data-testid="media-node-placeholder-retry"]');
    await expect(retry).toBeVisible();
    await expect(retry).toBeEnabled();
    await expect(retry).toContainText("重试");

    // 反馈仍无路由 ⇒ disabled＋原因上屏；原因里**不许**再把「重试」算作缺路由。
    const report = concurrency.locator('[data-testid="media-node-placeholder-report"]');
    await expect(report).toBeDisabled();
    const concurrencyReason = concurrency.locator(DISABLED_REASON);
    await expect(concurrencyReason).toContainText("反馈功能暂时用不了");
    await expect(concurrencyReason).not.toContainText("重试接口未接");

    // 继续排队（resume）全仓零路由 ⇒ disabled＋原因；排队暂停档不给取消/删除。
    const resume = paused.locator('[data-testid="media-node-placeholder-queue-resume"]');
    await expect(resume).toBeVisible();
    await expect(resume).toBeDisabled();
    await expect(paused.locator(DISABLED_REASON)).toContainText("恢复排队暂时做不到");
    await expect(paused.locator('[data-testid="media-node-placeholder-queue-cancel"]')).toHaveCount(0);
    await expect(paused.locator('[data-testid="media-node-placeholder-delete"]')).toHaveCount(0);
  });
});
