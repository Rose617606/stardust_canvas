/**
 * P-232c 终态补测（新文件，不改 `canvas-toolbar.spec.ts`）。
 *
 * 口径：201 只是受理，不是终局；生成卡必须把 `data-generate-status` 从 polling
 * 落到 succeeded / failed / unknown 之一，失败时带原话。**不 mock 生成口、不 page.route**。
 *
 * 环境（同 canvas-toolbar 的隔离栈）：`E2E_BASE_URL` / `E2E_GATEWAY_URL` /
 * `E2E_CANVAS_JSON`；真 HTTP、真画布文件。
 */
import { test, expect, type Page, type Request } from "@playwright/test";

import {
  CANVAS_JSON,
  GATEWAY_BASE,
  bootWorkspace,
} from "../helpers/realKit";

const GATEWAY = GATEWAY_BASE;

function pathnameOf(url: string): string {
  return new URL(url).pathname;
}

function isCanvasGet(request: Request): boolean {
  return request.method() === "GET" && pathnameOf(request.url()).endsWith("/api/canvas");
}

function isCanvasSave(request: Request): boolean {
  return request.method() === "POST" && pathnameOf(request.url()).endsWith("/api/canvas");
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
        __p232cSignature?: string;
        __p232cStableFrames?: number;
      };
      if (store.__p232cSignature === signature) {
        store.__p232cStableFrames = (store.__p232cStableFrames ?? 0) + 1;
      } else {
        store.__p232cSignature = signature;
        store.__p232cStableFrames = 0;
      }
      return (store.__p232cStableFrames ?? 0) >= 3;
    },
    { timeout: 15_000 },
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

async function createTaskCardViaGateway(): Promise<string> {
  const payload = await gatewayPost(
    "/api/canvas/generation-task",
    { nodeType: "video", modelId: "h3_t2v", position: { x: 400, y: 400 } },
    201,
  );
  expect(typeof payload.nodeId).toBe("string");
  return payload.nodeId as string;
}

test.describe("P-232c 生成卡终态", () => {
  test.setTimeout(15 * 60_000);

  test("201 后 data-generate-status 必须落到 succeeded/failed/unknown，失败带原话", async ({
    page,
    request,
  }) => {
    // 该文件存在时只用于把“读画布”这条依赖显式化；不直接改盘。
    expect(CANVAS_JSON).not.toBe("");
    let statusRequests = 0;
    page.on("response", (response) => {
      const path = pathnameOf(response.url());
      if (path.includes("/api/canvas/execute-group/") && path.endsWith("/status")) {
        statusRequests += 1;
      }
    });

    const cardId = await createTaskCardViaGateway();
    await bootCanvas(page);
    const card = page.locator(`[data-testid="rf__node-${cardId}"]`);
    await expect(card).toBeVisible();

    const promptInput = card.locator('[data-action-ui-id="popover.prompt-input"]');
    await promptInput.fill(`P-232c 终态 ${Date.now()}`);

    const savePromise = page.waitForResponse(
      (response) => isCanvasSave(response.request()),
      { timeout: 20_000 },
    );
    await card.locator('[data-testid="media-node-prompt-save"]').click();
    expect((await savePromise).status()).toBe(201);

    const generatePromise = page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        pathnameOf(response.url()).endsWith("/api/generate/video"),
      { timeout: 30_000 },
    );
    await card.locator('[data-testid="media-node-generate"]').click();
    const generateResponse = await generatePromise;
    expect(generateResponse.status()).toBe(201);
    const body = (await generateResponse.json()) as {
      ok?: boolean;
      nodeId?: string;
      executionId?: string;
    };
    expect(body.ok).toBe(true);
    const executionId = body.executionId ?? "";
    expect(executionId).not.toBe("");

    const note = card.locator('[data-testid="media-node-generate-note"]');
    await expect(note).toBeVisible({ timeout: 20_000 });
    // ★ P-277：卡面**不再显示执行号**（普通用户看不懂的内部标识）。执行号的对账
    // 仍靠 201 回执与本文件末尾的状态口比对，不从卡面读。
    await expect(note).toContainText(/正在生成|已经完成/);
    await expect(note).not.toContainText(executionId);

    // 终态最长等 5 分钟轮询上限 + 1 分钟余量；三值之一才算收口。
    // 同时记录是否真的看到过 polling（防“直接终态、轮询链根本没跑”）。
    const seen = new Set<string>();
    let status = "";
    for (let index = 0; index < 1_440; index += 1) {
      status = (await note.getAttribute("data-generate-status")) ?? "";
      if (status !== "") seen.add(status);
      if (status === "succeeded" || status === "failed" || status === "unknown") break;
      await page.waitForTimeout(250);
    }
    expect(seen.has("polling"), `观测到的状态序列：${[...seen].join(",")}`).toBe(true);
    expect(["succeeded", "failed", "unknown"]).toContain(status);
    await expect.poll(() => statusRequests, { timeout: 10_000 }).toBeGreaterThan(0);
    if (status === "failed") {
      await expect(note).toHaveAttribute("role", "alert");
      await expect(note).toContainText("生成失败");
    }
    if (status === "unknown") {
      await expect(note).not.toHaveAttribute("role", "alert");
      await expect(note).toContainText("请到画布上确认结果");
    }

    // 与后端快照逐字对账（status / error_message）。
    const snapshot = await request.get(
      `${GATEWAY}/api/canvas/execute-group/${encodeURIComponent(executionId)}/status`,
    );
    if (snapshot.ok()) {
      const backend = (await snapshot.json()) as {
        status?: string;
        error_message?: string | null;
      };
      if (status === "succeeded") {
        expect(backend.status).toBe("succeeded");
      } else if (status === "failed") {
        expect(backend.status).toBe("failed");
        if (typeof backend.error_message === "string" && backend.error_message !== "") {
          await expect(note).toContainText(backend.error_message);
        } else {
          await expect(note).toContainText("后端未给原因");
        }
      } else if (status === "unknown") {
        // 后端已 succeeded/failed 而 UI unknown ⇒ 这就是 UI 落后，必须红。
        expect(
          ["running", "unknown"],
          `后端已终态但 UI unknown：backend.status=${String(backend.status)}`,
        ).toContain(backend.status);
        await expect(note).toContainText("请到画布上确认结果");
      }
    } else {
      expect([404, 410]).toContain(snapshot.status());
      expect(status).toBe("unknown");
      await expect(note).toContainText("请到画布上确认结果");
    }
  });
});
