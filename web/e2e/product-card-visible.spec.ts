import { test, expect } from "@playwright/test";
import fs from "node:fs";
import { CANVAS_JSON, bootWorkspace, doubleClickBlankSpot } from "./helpers/realKit";

/**
 * 哨兵 · C-22 产物卡**屏幕可见**（真机层；吃卡约 3–4 分钟）。
 *
 * ★ 与 C-18 **分开命名、分开判据**（e1 2026-10-17 明令：合并判据＝读数标签写宽的另一种形态）：
 *   - C-18（`canvas-generation-chain.spec.ts`）钉**链**：真落盘／产物文件／history 同源；
 *   - **C-22（本件）只钉一格：产物节点在生成完成后、不刷新页面就出现在屏幕上**。
 *     不是 jsdom、不是假 client、不是"跑这一组"的 2s 轮询——是**真 DOM 里看得见**。
 *
 * 判据先写"改坏会不会红"：
 *   - 广播/自动重读没把新产物带回页面 ⇒ 盘上有、屏幕上没有 ⇒ **可见性断言超时红**；
 *   - 页面要"手点重载"才能看到产物 ⇒ 同样红（本件**不 reload**）。
 *
 * 三断言（真机形态）：
 *   点得到   —— 双击空白 → 菜单「生成任务」→ h3_t2v 可点（同 C-18 入口）
 *   请求对   —— `POST /api/generate/video` 201
 *   结果可见 —— 产物节点（新 id、`.mp4`）**出现在 DOM 且可见**（不刷新）＋卡面含文件名
 *
 * 覆盖面：产物上屏那一跳（成功档）。
 * 不覆盖面：链的其它腿（文件字节/history 归 C-18）；失败档；多窗。
 * 依据：《记录-20-auto 对照表》v1；`b0df4476`（广播接收端与自动重读）；C-18 首探读数
 *   （产物节点＋derivation 边；自动重对齐约 1s）。
 * 刀：**外部脚本（不在本文件内），本文件不含变异动作；本次未复跑**。
 *   跑没跑过：**已演练 2026-10-17**——中刀·断自动重读（外部把提交前画布冻结成 GET 回体后再跑）。
 *   记录：E 盘《真机-C22-只刀-断自动重读.txt》《真机-C22-复采-干净画布.txt》与本笔交付报告。
 *   证明到哪：红形状＝`expect(locator).toBeVisible` 15s 超时、**`element(s) not found`**——
 *     ★ 是**"节点根本没出现"**（不是"出现但不可见"），断点归因清楚；收刀复绿 `1 passed`；
 *     复采（干净画布）：`diskToScreenMs=13ms`（补牙前 21ms，同量级）。
 *   不证明：**链的其它腿**（文件字节/history 归 C-18）；失败档；多窗。
 * ★★ **2026-10-17 遭遇并归因（真 UX 问题，进账）**：首试试"在累积工作区顺跑"时挂了 12 分钟——
 *   页面加载恰撞服务端写（上一枪产物落盘）⇒ 提示词保存 `POST /api/canvas` 回 **409** ⇒
 *   **`canvas-save-error` 冲突横幅（top:14 居中、z-57、max-w 520）盖住卡上的「保存提示词」按钮**
 *   （Playwright 原句：`subtree intercepts pointer events`）⇒ **冲突态下用户点不到卡上操作**。
 *   **测试侧自愈**：见 `clearConflictIfPresent`＋保存点击的一次重试；**根治仍是每测干净工作区**。
 *   受控复现的几何（2026-10-17，409 现场量）：横幅 `{x:488.75,y:154,w:527.5,h:85}`／
 *   「保存提示词」按钮 `{x:321.64,y:437.69,w:28.79,h:17.27}`／**交集 0×0（这次不重叠）**／
 *   z-index：横幅 57、按钮 auto。⇒ **拦截是位置/状态相关，不是"必盖"**；那次事故的 trace
 *   被后续成功轮清掉（**留证失误**：失败件应先拷 E 盘再重跑）。
 * ★★ **根因归纳（写在这里防重踩）**：今天三处自脆（拖到按钮、放大把卡推出视口、抢旧响应）
 *   **共同祖先＝画布是累积的**——每次跑都继承上一次的节点/缩放/并发写。**每测干净工作区**是
 *   根治方向；相对量/重试只是绕法。
 * 环境口径：`网关 8821〔数据根=%TEMP%/2c-e2e/data-a11y；scratch=%TEMP%/2c-e2e/ws-a11y〕
 *   ／vite 5173／浏览器＝npx playwright test 每测自起独立实例`。
 */
test.setTimeout(12 * 60_000);

interface CanvasNode {
  id?: string;
  type?: string;
  data?: Record<string, unknown>;
}

function readNodes(): CanvasNode[] {
  const document = JSON.parse(fs.readFileSync(CANVAS_JSON, "utf8")) as { nodes: CanvasNode[] };
  return document.nodes;
}

/** 冲突横幅在场时按用户动作清掉：优先「重新加载」（重拉最新画布），否则「知道了」。
 *  ★ Why 需要它：横幅（top:14 居中、z-57）会**盖住卡上的按钮**，Playwright 报
 *  `subtree intercepts pointer events`；这是实测到的真实 UX 断点（头注有全链）。 */
async function clearConflictIfPresent(page: import("@playwright/test").Page): Promise<void> {
  const banner = page.locator('[data-testid="canvas-save-error"]');
  if (!(await banner.isVisible().catch(() => false))) return;
  const reloadButton = banner.getByRole("button", { name: "重新加载" });
  if (await reloadButton.isVisible().catch(() => false)) {
    await reloadButton.click();
    await page.locator('[data-action-ui-id="global-search.trigger"]').waitFor({ timeout: 20_000 });
    return;
  }
  const dismissButton = banner.getByRole("button", { name: "知道了" });
  if (await dismissButton.isVisible().catch(() => false)) await dismissButton.click();
}

test("层2 · C-22 产物卡屏幕可见：生成完成后不刷新，产物节点出现在屏幕上", async ({ page }) => {
  await bootWorkspace(page);
  const beforeIds = new Set(readNodes().map((node) => node.id));

  // ── 1) 建生成任务卡（h3_t2v） ─────────────────────────────────────────
  await doubleClickBlankSpot(page);
  const taskResponsePromise = page.waitForResponse(
    (response) =>
      response.url().includes("/api/canvas/generation-task") &&
      response.request().method() === "POST",
    { timeout: 20_000 },
  );
  await page.locator('[data-action-ui-id="canvas.menu-add-generation-task"]').click();
  await page.locator('[data-action-ui-id="canvas.add-node-menu"]').getByText("h3_t2v").first().click();
  const taskResponse = await taskResponsePromise;
  expect(taskResponse.status()).toBe(201);
  const cardId = ((await taskResponse.json()) as { nodeId?: string }).nodeId ?? "";
  expect(cardId).not.toBe("");

  const card = page.locator(`[data-testid="rf__node-${cardId}"]`);
  await expect(card).toBeVisible({ timeout: 20_000 });

  // ── 2) 填词 → 生成 ───────────────────────────────────────────────────
  const prompt = `C22 产物上屏 ${Date.now()}`;
  await clearConflictIfPresent(page);
  let promptInput = card.locator('[data-action-ui-id="popover.prompt-input"]');
  await expect(promptInput).toBeVisible({ timeout: 20_000 });
  await promptInput.fill(prompt);
  try {
    await card.locator('[data-testid="media-node-prompt-save"]').click({ timeout: 10_000 });
  } catch {
    // 实测：冲突横幅会盖住这个按钮（`subtree intercepts pointer events`）⇒ 按用户动作重载再存一次。
    await clearConflictIfPresent(page);
    await expect(card).toBeVisible({ timeout: 20_000 });
    promptInput = card.locator('[data-action-ui-id="popover.prompt-input"]');
    await promptInput.fill(prompt);
    await card.locator('[data-testid="media-node-prompt-save"]').click({ timeout: 15_000 });
  }
  await page.waitForTimeout(800);

  const generateResponsePromise = page.waitForResponse(
    (response) =>
      response.url().includes("/api/generate/video") && response.request().method() === "POST",
    { timeout: 30_000 },
  );
  const submitAt = Date.now();
  await card.locator("[data-testid=\"media-node-generate\"]").click();
  const generateResponse = await generateResponsePromise;
  expect(generateResponse.status()).toBe(201);

  // ── 3) 盘上先看到产物（判据源），再断**屏幕上**看得见（不刷新） ────────
  let product: CanvasNode | null = null;
  const deadline = Date.now() + 8 * 60_000;
  while (Date.now() < deadline) {
    const candidate = readNodes().find(
      (node) =>
        !beforeIds.has(node.id) &&
        typeof node.data?.path === "string" &&
        (node.data.path as string).endsWith(".mp4"),
    );
    if (candidate !== undefined) {
      product = candidate;
      break;
    }
    await page.waitForTimeout(3_000);
  }
  expect(product).not.toBeNull();
  const productId = product?.id ?? "";
  const productName = (product?.data?.name as string) ?? "";
  expect(productId).not.toBe("");
  // ★ 名字缺失时 `toContainText("")` 恒真（Playwright 的 substring 语义）⇒ 必须先断言非空。
  expect(productName, "产物节点没有 data.name——卡面文件名断言会退化成恒真").not.toBe("");
  const foundOnDiskAt = Date.now();

  // ★ 本件的核心断言：**不 reload**，产物卡必须出现在 DOM 且可见（自动重读/广播带回来）。
  const productCard = page.locator(`[data-testid="rf__node-${productId}"]`);
  await expect(productCard).toBeVisible({ timeout: 15_000 });
  const appearedOnScreenAt = Date.now();
  // 卡面能读到产物文件名（不是"某个空壳节点"）。
  await expect(productCard).toContainText(productName, { timeout: 10_000 });

  // eslint-disable-next-line no-console
  console.log(
    `[c22] prompt=${prompt} product=${productId} name=${productName} ` +
      `submitToDiskMs=${foundOnDiskAt - submitAt} diskToScreenMs=${appearedOnScreenAt - foundOnDiskAt}`,
  );
});
