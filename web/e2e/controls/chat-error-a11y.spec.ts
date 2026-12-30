/**
 * P-237/P-242 聊天错误与 aria 真浏览器控制测（新文件，不改现有测试/产品）。
 *
 * 真栈：网关 `OPENCODE_URL=http://127.0.0.1:1`（关闭端口）⇒ 发消息得到真实
 * `NETWORK_UNREACHABLE` 错误帧；不 mock 产品接口、不 page.route。
 *
 * 断言：①错误卡标题是中产品话、原始码只在折叠详情；②重试发新 message 帧；
 * ③`aria-controls` 只在面板打开时挂；④375 宽无横向溢出。
 */
import { test, expect, type Page } from "@playwright/test";

async function openChat(page: Page): Promise<void> {
  await page.goto("/#/workspace");
  const launcher = page.locator('[data-testid="canvas-chat-launcher"]');
  await launcher.waitFor({ timeout: 60_000 });
  return;
}

test.describe("P-237/P-242 聊天错误与 aria", () => {
  test.setTimeout(90_000);

  test("错误卡产品话＋详情收码；重试发新帧；aria-controls 开合正确；375 不溢出", async ({
    page,
  }) => {
    let sentMessages = 0;
    let errorFrames = 0;
    let frameErrorCode = "";
    let frameErrorMessage = "";
    page.on("websocket", (socket) => {
      socket.on("framesent", (frame) => {
        const payload = typeof frame.payload === "string" ? frame.payload : "";
        if (payload.includes('"type":"message"')) sentMessages += 1;
      });
      socket.on("framereceived", (frame) => {
        const payload = typeof frame.payload === "string" ? frame.payload : "";
        let parsed: Record<string, unknown> | null = null;
        try {
          parsed = JSON.parse(payload) as Record<string, unknown>;
        } catch {
          parsed = null;
        }
        if (parsed === null || parsed.type !== "error") return;
        errorFrames += 1;
        const error = (
          parsed.error && typeof parsed.error === "object" ? parsed.error : {}
        ) as Record<string, unknown>;
        frameErrorCode = typeof error.error_code === "string" ? error.error_code : "";
        frameErrorMessage =
          typeof error.user_message === "string"
            ? error.user_message
            : typeof parsed.content === "string"
              ? parsed.content
              : "";
      });
    });

    await openChat(page);
    const launcher = page.locator('[data-testid="canvas-chat-launcher"]');
    expect(await launcher.getAttribute("aria-controls")).toBeNull();
    expect(await launcher.getAttribute("aria-expanded")).toBe("false");

    await launcher.click();
    const input = page.locator('[data-testid="agent-chat-input"]');
    await input.waitFor({ timeout: 30_000 });
    expect(await launcher.getAttribute("aria-controls")).toBe("agent-chat-panel");
    expect(await page.locator("#agent-chat-panel").count()).toBe(1);
    expect(await launcher.getAttribute("aria-expanded")).toBe("true");

    await input.fill("触发一条网关错误");
    await page.getByRole("button", { name: "发送消息" }).click();

    const error = page.locator('[data-testid="agent-chat-error"]').first();
    await error.waitFor({ timeout: 30_000 });
    expect(errorFrames).toBeGreaterThanOrEqual(1);
    expect(frameErrorCode).toBe("NETWORK_UNREACHABLE");
    expect(frameErrorMessage).not.toBe("");
    const title = error.locator('[data-testid="agent-chat-error-title"]');
    await expect(title).toContainText("消息没有处理完成");
    const titleText = await title.innerText();
    expect(titleText).not.toContain("NETWORK_UNREACHABLE");
    expect(titleText).not.toContain("The connection was interrupted");

    const details = error.locator('[data-testid="agent-chat-error-details"]');
    expect(await details.evaluate((node: HTMLDetailsElement) => node.open)).toBe(false);
    await details.locator("summary").click();
    expect(await details.evaluate((node: HTMLDetailsElement) => node.open)).toBe(true);
    await expect(details).toContainText(frameErrorCode);
    await expect(details).toContainText(frameErrorMessage);

    const retry = error.getByRole("button", { name: "重试" });
    await expect(retry).toBeVisible();
    const before = sentMessages;
    await retry.click();
    await expect.poll(() => sentMessages, { timeout: 10_000 }).toBeGreaterThan(before);

    // 375 宽：错误气泡不把页面撑出横向滚动。
    await page.setViewportSize({ width: 375, height: 667 });
    await page.waitForTimeout(200);
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth,
    );
    expect(overflow).toBe(false);
  });
});
