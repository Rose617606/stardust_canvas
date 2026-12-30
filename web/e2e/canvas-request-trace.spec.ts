import { test, expect } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import {
  CANVAS_JSON,
  GATEWAY_BASE,
  bootWorkspace,
} from "./helpers/realKit";

/**
 * 哨兵 · 跨层日志追踪：**真 409 的 `X-Request-Id` 必须能在 backend.log 里追到**。
 *
 * ## 这条证什么 / 不证什么
 * **证**：页面里真拖卡 → 真发 `POST /api/canvas` → 真网关回 **409
 * `CANVAS_STALE_VERSION_REJECTED`**（响应头带 `X-Request-Id`）→ 用这个号去
 * `%APPDATA%\Stardust\logs\backend.log` 里 grep，**必须找到同一行**。
 * **不证**：所有 4xx 都有应用日志；不证脱敏是否完整；不证 422 / 428 两档；
 * 不证日志轮转后的历史可达性；**不证日志文件本身正常**（轮转／编码／损坏都在本条之外）。
 *
 * ## 现状（2026-10-17 17:59 起）
 * P0 已修：真机 access 行已带 `[req:<X-Request-Id>]`（独立复核逐字：
 * `2026-10-17 17:59:40,434 INFO [req:03467c61cdc14401] uvicorn.access … 409`）。
 * ⇒ 本件已由“预期红”转为**正常测试**：`test.fail` 已摘，断言为正——必须在新日志段里
 * 找到**同时含 `uvicorn.access` 与该请求号**的同一行。**不许放宽成“日志里有任何 409 字样”。**
 *
 * ## 怎么造真 409（不碰生产、不改库）
 * 页面正常载入领版本凭证；测试侧用 `page.route` **只改 POST 的
 * `x-stardust-canvas-base-version`**（标一个必然过期的值）⇒ 请求仍真打到网关，
 * 服务端真判 409。断言响应身份：POST 且路径以 `/api/canvas` 结尾（同源代理与直连都认）。
 *
 * ## 刀（未跑，先写预测红形状）
 * - 没改到请求头（仍 201）⇒ 状态断言红：`expected 201 to be 409`。
 * - 网关不回 `X-Request-Id` ⇒ `requestId` 为空，红在 `not.toBe("")`。
 * - 日志里搜不到（当前现状）⇒ 红在 `found === true`，报错里带请求号与日志尾部。
 *
 * 环境：真网关 8822／vite 5174；**不占卡**（409 在落盘前被拒，不出片）。
 * 证据：`E:/H3云端卡备份/测试产物-20261017/跨层-日志追踪/证据-state.json`。
 */

test.setTimeout(3 * 60_000);

const EVIDENCE_DIR = "E:/H3云端卡备份/测试产物-20261017/跨层-日志追踪";
const TEXT_NODE_API_PATH = "/api/canvas/text-node";
const CREATE_NODE_CREATED_STATUS = 201;
const BOGUS_BASE_VERSION = "0".repeat(64);
// 跑隔离栈时用 `E2E_LOG_PATH` 指到那套栈的日志；缺省仍读用户真日志（真机验收）。
const LOG_PATH =
  (process.env.E2E_LOG_PATH ?? "").trim() !== ""
    ? (process.env.E2E_LOG_PATH ?? "").trim()
    : path.join(process.env.APPDATA ?? "", "Stardust", "logs", "backend.log");
const DRAG_DELTA_X = 80;
const DRAG_DELTA_Y = 40;
const DRAG_STEPS = 5;
const LOG_WAIT_MS = 10_000;
const LOG_POLL_MS = 500;

interface Point {
  x: number;
  y: number;
}

/** 夹具：runner 直打网关建一张文本卡（不是被测行为；被测的是页面拖卡触发的那次保存）。 */
async function seedTextNode(content: string, position: Point): Promise<string> {
  const response = await fetch(`${GATEWAY_BASE}${TEXT_NODE_API_PATH}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ content, position }),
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

test("层2 · 跨层日志：真 409 的 X-Request-Id 必须能在 backend.log 追到", async ({ page }) => {
  fs.mkdirSync(EVIDENCE_DIR, { recursive: true });

  // 夹具：先在盘上放一张卡，再起页（页面载入时领版本凭证）。
  const nodeId = await seedTextNode(`跨层日志哨兵 ${Date.now()}`, { x: 1400, y: 300 });
  await bootWorkspace(page);
  await expect(page.locator(`[data-testid="rf__node-${nodeId}"]`)).toBeVisible({
    timeout: 20_000,
  });

  // 只改 POST 的 base-version：请求仍真打到网关，服务端真判 409。
  await page.route("**/api/canvas", async (route) => {
    const request = route.request();
    if (request.method() !== "POST") {
      await route.continue();
      return;
    }
    await route.continue({
      headers: { ...request.headers(), "x-stardust-canvas-base-version": BOGUS_BASE_VERSION },
    });
  });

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

  // ★ 时间窗：只搜**这次请求之后新增的那段**。日志是长期累积文件，全文件 includes
  //   会把判据绑到“历史上某处出现过”，不是“这次请求写了”。
  const logOffsetBefore = fs.existsSync(LOG_PATH) ? fs.statSync(LOG_PATH).size : 0;

  await dragNode(page, nodeId);
  const saveResponse = await saveResponsePromise;
  expect(saveResponse.status(), "改头后应当被真网关按陈旧凭证拒（409）").toBe(409);
  const body = (await saveResponse.json()) as { code?: unknown };
  expect(body.code).toBe("CANVAS_STALE_VERSION_REJECTED");

  const requestId = saveResponse.headers()["x-request-id"] ?? "";
  expect(requestId, "409 响应头没有 X-Request-Id").not.toBe("");

  // 日志落盘有延迟：短轮询读同一个文件（只读）。
  let found = false;
  let logTail = "";
  let logOffsetAfter = logOffsetBefore;
  let rotated = false;
  let matchingLine = "";
  const deadline = Date.now() + LOG_WAIT_MS;
  while (Date.now() < deadline) {
    if (fs.existsSync(LOG_PATH)) {
      const currentSize = fs.statSync(LOG_PATH).size;
      const text = fs.readFileSync(LOG_PATH, "utf8");
      // 轮转（文件变小）时退化为全文搜，并如实记下来——这是边界，不静默当成功。
      rotated = currentSize < logOffsetBefore;
      const segment = rotated ? text : text.slice(logOffsetBefore);
      matchingLine =
        segment.split(/\r?\n/).find((line) => line.includes(`[req:${requestId}]`)) ?? "";
      // ★ 正向断言：必须找到**同一行**，既带 `[req:<号>]`、又是 access 行——
      //   不是“文件里某处出现过这个号”（那会把应用行误当 access 行）。
      found = matchingLine.includes("uvicorn.access");
      logTail = segment.slice(-4000);
      logOffsetAfter = currentSize;
    }
    if (found) break;
    await page.waitForTimeout(LOG_POLL_MS);
  }

  const state = {
    at: new Date().toISOString(),
    node_id: nodeId,
    status: saveResponse.status(),
    code: body.code ?? null,
    request_id: requestId,
    log_path: LOG_PATH,
    search_window: {
      from_byte: logOffsetBefore,
      to_byte: logOffsetAfter,
      rotated,
      note: "只搜这次请求之后新增的段；轮转时才退化为全文",
    },
    found_in_log: found,
    log_tail: logTail,
  };
  fs.writeFileSync(path.join(EVIDENCE_DIR, "证据-state.json"), JSON.stringify(state, null, 2));

  expect(
    found,
    `X-Request-Id ${requestId} 在 ${LOG_PATH} 里找不到（P0：响应头给了号、日志 grep 不到）`,
  ).toBe(true);
});
