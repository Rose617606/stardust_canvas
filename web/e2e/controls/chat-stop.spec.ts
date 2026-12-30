/**
 * P-241 聊天停止 e2e（新文件，不改现有测试/产品）。
 *
 * 场景：真网关 + 本地 opencode 上游替身（慢速 SSE 文本）→ 发送 → 停止 →
 * 首个终态到达前**不许出现「已停止」假象**；终态后恰好一条「已停止」，
 * UI 文本必须等于上游最终快照（P-241 的 109 vs 238 不变量）。
 *
 * 环境：`E2E_BASE_URL` / `E2E_GATEWAY_URL` / `E2E_OPENCODE_STUB_URL`（默认 8860）。
 * 上游替身只模拟外部服务协议，不 mock 产品接口；无补丁、无 page.route。
 */
import { test, expect, type Page } from "@playwright/test";

const STUB = (process.env.E2E_OPENCODE_STUB_URL ?? "http://127.0.0.1:8860").replace(
  /\/+$/,
  "",
);

async function openChat(page: Page): Promise<void> {
  await page.goto("/#/workspace");
  const launcher = page.locator('[data-testid="canvas-chat-launcher"]');
  await launcher.waitFor({ timeout: 60_000 });
  await launcher.click();
  await page.locator('[data-testid="agent-chat-input"]').waitFor({ timeout: 30_000 });
}

test.describe("P-241 聊天停止终态", () => {
  test.setTimeout(120_000);

  test("发送→停止：终态前无「已停止」假象，终态后 UI 文本=上游快照", async ({
    page,
    request,
  }) => {
    let sentMessages = 0;
    let sentCancels = 0;
    let messageSessionId = "";
    let cancelSessionId = "";
    page.on("websocket", (socket) => {
      socket.on("framesent", (frame) => {
        const payload = typeof frame.payload === "string" ? frame.payload : "";
        let parsed: Record<string, unknown> | null = null;
        try {
          parsed = JSON.parse(payload) as Record<string, unknown>;
        } catch {
          parsed = null;
        }
        if (parsed === null) return;
        if (parsed.type === "message") {
          sentMessages += 1;
          if (typeof parsed.session_id === "string") messageSessionId = parsed.session_id;
        }
        if (parsed.type === "cancel") {
          sentCancels += 1;
          if (typeof parsed.session_id === "string") cancelSessionId = parsed.session_id;
        }
      });
    });

    await openChat(page);
    const input = page.locator('[data-testid="agent-chat-input"]');
    await input.fill("请慢慢输出一段长文本");
    await page.getByRole("button", { name: "发送消息" }).click();

    const assistant = page.locator('[data-testid="agent-chat-assistant-message"]');
    await assistant.waitFor({ timeout: 30_000 });
    expect(sentMessages).toBe(1);
    expect(messageSessionId).not.toBe("");
    await expect
      .poll(async () => (await assistant.innerText()).length, {
        timeout: 30_000,
        intervals: [100],
      })
      .toBeGreaterThan(20);

    const before = (await assistant.innerText()).length;
    await page.getByRole("button", { name: "停止" }).click();

    // 停止请求必须真的从浏览器发出，且恰好一帧、session_id 与本轮发送一致。
    await expect.poll(() => sentCancels, { timeout: 10_000 }).toBe(1);
    expect(cancelSessionId).toBe(messageSessionId);

    // 终态前：停止只是请求，不能先画「已停止」；忙态仍在（输入/停止钮都要查）。
    await expect(page.locator('[data-testid="agent-chat-cancelled"]')).toHaveCount(0);
    await expect(page.locator('[data-testid="agent-chat-notice"]')).toContainText(
      "正在停止",
    );
    await expect(input).toBeDisabled();
    await expect(page.getByRole("button", { name: "停止" })).toBeDisabled();

    // 等服务端终态（网关 session_cancelled/done；上游 abort 后无 step-finish）。
    const cancelled = page.locator('[data-testid="agent-chat-cancelled"]');
    await expect(cancelled).toHaveCount(1, { timeout: 60_000 });
    await expect(cancelled).toContainText("已停止");
    await expect(input).not.toBeDisabled();
    await expect(page.getByRole("button", { name: "发送消息" })).toBeVisible();

    // UI 文本必须与上游最终快照一致（不是“点停止时的长度”）。
    await expect
      .poll(
        async () => {
          const server = (await (await request.get(`${STUB}/c3/text`)).json()) as {
            text: string;
          };
          return (await assistant.innerText()) === server.text;
        },
        { timeout: 30_000, intervals: [200] },
      )
      .toBe(true);

    // 再等一拍仍相等：防终态后迟到的 delta 继续长文本。
    await page.waitForTimeout(700);
    const serverAfter = (await (await request.get(`${STUB}/c3/text`)).json()) as {
      text: string;
    };
    expect(await assistant.innerText()).toBe(serverAfter.text);

    const after = (await assistant.innerText()).length;
    expect(after).toBeGreaterThanOrEqual(before);
    await expect(page.locator('[data-testid="agent-chat-notice"]')).toHaveCount(0);
    expect(sentCancels).toBe(1);

    // 停止后还能发下一条（会话未卡死）。
    await input.fill("停止后再发一条");
    const beforeSecond = sentMessages;
    await page.getByRole("button", { name: "发送消息" }).click();
    await expect.poll(() => sentMessages, { timeout: 10_000 }).toBeGreaterThan(
      beforeSecond,
    );
  });
});
