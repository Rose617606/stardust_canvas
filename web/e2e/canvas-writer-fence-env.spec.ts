import { test, expect } from "@playwright/test";
import { GATEWAY_BASE, bootWorkspace } from "./helpers/realKit";

/**
 * 哨兵 · AH #5：真机 env 注入（写者身份头）—— **两档都要验**。
 *
 * ## 这条证什么 / 不证什么
 * **证**（同一份 spec，用 `E2E_EXPECT_FENCE=on|off` 跑两套隔离栈）：
 * - **开栅栏**（网关 `STARDUST_WORKSPACE_INSTANCE_ID`/`STARDUST_WORKSPACE_GENERATION` 设了，
 *   vite `VITE_CANVAS_WORKSPACE_INSTANCE`/`VITE_CANVAS_WORKSPACE_GENERATION` 同值）：
 *   真 UI 拖卡 ⇒ `POST /api/canvas` **201**，请求头里
 *   `x-stardust-workspace-instance`/`x-stardust-workspace-generation` **逐字等于 env**；
 * - **关栅栏**（两边都不设）：同一保存 **201**，且请求里**没有**这两根头。
 * **不证**：所有请求都带头（本件只看整份保存这一发）；GET 是否带头；中间件层的
 *   `WORKSPACE_IDENTITY_REQUIRED`（本仓没有那层）；不碰 GPU。
 *
 * ## 为什么两档都要
 * 只验“设了带头” ⇒ 客户端无条件带头也会绿；只验“没设不带” ⇒ env 根本没被读也会绿。
 * 两档合起来才证明：**这两根头确实由 env 驱动**。
 *
 * ## 牙（等 14 收工后跑）
 * 把生产侧读 env 的那一行改坏（或头名改一个字符）⇒ 开栅栏那档：要么保存被 428 拒
 * （断言 201 红），要么头值/头名断言红。**关栅栏那档不应红**（它本就不该带头）。
 *
 * 环境：网关 8823／vite 5175（与 14 的 8822/5174 完全分开），独立数据/日志/画布。
 */

test.setTimeout(3 * 60_000);

const TEXT_NODE_API_PATH = "/api/canvas/text-node";
const CREATE_NODE_CREATED_STATUS = 201;
const INSTANCE_HEADER = "x-stardust-workspace-instance";
const GENERATION_HEADER = "x-stardust-workspace-generation";
const EXPECT_FENCE = (process.env.E2E_EXPECT_FENCE ?? "").trim();
const EXPECTED_INSTANCE = (process.env.E2E_WORKSPACE_INSTANCE ?? "").trim();
const EXPECTED_GENERATION = (process.env.E2E_WORKSPACE_GENERATION ?? "").trim();
const DRAG_DELTA_X = 80;
const DRAG_DELTA_Y = 40;
const DRAG_STEPS = 5;

async function seedTextNode(): Promise<string> {
  const response = await fetch(`${GATEWAY_BASE}${TEXT_NODE_API_PATH}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      content: `AH5 栅栏哨兵 ${Date.now()}`,
      position: { x: 1400, y: 300 },
    }),
  });
  if (response.status !== CREATE_NODE_CREATED_STATUS) {
    throw new Error(`夹具建卡失败：${response.status} ${await response.text()}`);
  }
  const body = (await response.json()) as { nodeId?: unknown };
  if (typeof body.nodeId !== "string" || body.nodeId === "") {
    throw new Error("夹具建卡回执没有 nodeId");
  }
  return body.nodeId;
}

async function dragNode(page: import("@playwright/test").Page, nodeId: string): Promise<void> {
  const node = page.locator(`[data-testid="rf__node-${nodeId}"]`);
  await node.waitFor({ state: "visible" });
  const box = await node.boundingBox();
  if (box === null) throw new Error(`拖卡前置失败：拿不到节点 ${nodeId} 的包围盒`);
  const startX = box.x + box.width / 2;
  const startY = box.y + box.height / 2;
  await page.mouse.move(startX, startY);
  await page.mouse.down();
  await page.mouse.move(startX + DRAG_DELTA_X, startY + DRAG_DELTA_Y, { steps: DRAG_STEPS });
  await page.mouse.up();
}

test("层2 · AH5 写者身份头：开栅栏必带且逐字对；关栅栏必不带", async ({ page }) => {
  expect(EXPECT_FENCE, "必须给 E2E_EXPECT_FENCE=on|off（两档各跑一次栈）").toMatch(
    /^(on|off)$/,
  );
  const nodeId = await seedTextNode();
  await bootWorkspace(page);
  await expect(page.locator(`[data-testid="rf__node-${nodeId}"]`)).toBeVisible({
    timeout: 20_000,
  });

  const saveRequestPromise = page.waitForRequest(
    (request) => {
      if (request.method() !== "POST") return false;
      try {
        return new URL(request.url()).pathname.endsWith("/api/canvas");
      } catch {
        return false;
      }
    },
    { timeout: 30_000 },
  );
  const saveResponsePromise = page.waitForResponse(
    (response) => {
      if (response.request().method() !== "POST") return false;
      try {
        return new URL(response.url()).pathname.endsWith("/api/canvas");
      } catch {
        return false;
      }
    },
    { timeout: 30_000 },
  );

  await dragNode(page, nodeId);
  const saveRequest = await saveRequestPromise;
  const saveResponse = await saveResponsePromise;
  expect(saveResponse.status(), "整份保存应当被受理（开栅栏时头不对会 428/409）").toBe(201);

  const headers = await saveRequest.allHeaders();
  if (EXPECT_FENCE === "on") {
    expect(EXPECTED_INSTANCE, "开栅栏那档必须给 E2E_WORKSPACE_INSTANCE").not.toBe("");
    expect(EXPECTED_GENERATION, "开栅栏那档必须给 E2E_WORKSPACE_GENERATION").not.toBe("");
    expect(headers[INSTANCE_HEADER], "身份 instance 头不在/值不对").toBe(
      EXPECTED_INSTANCE,
    );
    expect(headers[GENERATION_HEADER], "身份 generation 头不在/值不对").toBe(
      EXPECTED_GENERATION,
    );
  } else {
    expect(headers[INSTANCE_HEADER], "关栅栏时不该带 instance 头").toBeUndefined();
    expect(headers[GENERATION_HEADER], "关栅栏时不该带 generation 头").toBeUndefined();
  }
});
