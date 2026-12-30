import { test, expect, type Page } from "@playwright/test";
import { bootWorkspace, createTextCard } from "./helpers/realKit";

/**
 * 哨兵 · 保存失败档（真机层）：**409 冲突** 与 **428 写者栅栏** 的 UI 面。
 *
 * 判据先写"改坏会不会红"：
 *   - 409 的码不再被判成冲突（`isCanvasSaveConflictCode` 掉了 STALE 分支）⇒ 横幅文案
 *     变成通用失败句 ⇒「画布已被其他写入者」断言红；
 *   - 428 被误判成冲突 ⇒ 「重新加载」出现 ⇒ 428 那条的 `not` 断言红。
 *
 * 手段（Fowler《Remote Services》的 Test Double）：**`page.route` 把保存那一发
 * fulfill 成 409/428**——保存是普通 fetch（**不是下载**，route 能拦；下载拦不到已实测）。
 * ★ 分工：本件只证"**UI 收到这个码会怎样**"；"**服务端真会发这个码**"归契约测试。
 *   契约测试必须带**双方向反证刀**：改前端期望 ⇒ 红；改后端真发 ⇒ 也必须红。
 *   **只红一侧＝半条牙**（e1 2026-10-17 裁定；本线不写 Python，交 14 号线）。
 * ★ **不能靠"等一个不会来的东西"**：本件每个等待都等**正向可观测信号**（横幅出现/不出现
 *   用 `expect(locator)` 的自动重试），不写"等 N 秒看它还没来"。
 *
 * 三断言（真机形态）：
 *   点得到   —— 拖一张卡触发保存（页面自身动作）
 *   请求对   —— 那一发是 `POST /api/canvas`（route 命中并 fulfill 指定码）
 *   结果可见 —— 409 ⇒ `canvas-save-error` 横幅＋「画布已被其他写入者」＋「重新加载」钮；
 *                428 ⇒ 横幅在、但走**通用失败句**（含服务端 message），**没有**冲突句/重载钮
 *
 * 覆盖面：两条失败档的 UI 分档（成功档另有 canvas-loop／realign 覆盖）。
 * 不覆盖面：重试/退避的细节（409/428 不重试，由 saveQueue 判）；多窗冲突的构造（④ 另立）。
 * 依据：《记录-20-auto 对照表》v1；`saveQueue.ts:95-104`（两个冲突码）；
 *   `CanvasView.tsx` 的 `canvas-save-error` 横幅；`app.py:299`（428 码 `CANVAS_WRITER_FENCE_REQUIRED`）。
 * 有牙：已演练——**两把中刀单跑（测试侧模拟服务端回错码，不碰生产文件）**：
 *   刀A（409 回的码换掉）⇒ 🔴，逐字 `Expected substring: "画布已被其他写入者"` /
 *   `Received string: "画布保存失败：stale version知道了"`（冲突档确实由**码**决定）；
 *   刀B（428 回成冲突码）⇒ 🔴，逐字 `Expected substring: "画布保存失败"` /
 *   `Received: "画布已被其他写入者（可能是 agent）修改…重新加载可对齐最新画布…"`
 *   （428 档确实**不**走冲突句）。
 *   收刀复绿 **2 passed**。证据＝E 盘《真机-保存失败-只刀A/B.txt》《…复跑2.txt》。
 *   ★ **双方向反证**（改前端期望／改后端真发各一刀）是**契约测试**那一半的事，交 14 号线；
 *   本件只能证"UI 收到这个码会怎样"（本行不冒充契约）。
 * 环境口径：`网关 8821〔数据根=%TEMP%/2c-e2e/data-a11y；scratch=%TEMP%/2c-e2e/ws-a11y〕
 *   ／vite 5173／浏览器＝npx playwright test 每测自起独立实例`。
 */

const STALE_CODE = "CANVAS_STALE_VERSION_REJECTED";
const FENCE_CODE = "CANVAS_WRITER_FENCE_REQUIRED";

/** 拦截保存那一发并 fulfill 指定状态；其余请求放行。返回命中计数 getter。 */
async function interceptSave(
  page: Page,
  status: number,
  body: { code: string; message: string },
): Promise<() => number> {
  let hits = 0;
  await page.route("**/api/canvas", async (route) => {
    if (route.request().method() === "POST") {
      hits += 1;
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(body),
      });
      return;
    }
    await route.continue();
  });
  return () => hits;
}

/** 建一张**文本卡**并把它拖一下，触发 80ms 防抖保存。
 *
 * ★ 2026-10-17 首跑归因后修（**三轮探针**，每一轮都否掉一个想当然）：
 *   1) 原来拖"最后一张卡"——工作区里它是**表格卡**，卡中心落在卡内**按钮**上
 *      （探针实测 `elementFromPoint` = BUTTON）⇒ 按的是按钮，不是拖拽，零保存请求；
 *      ⇒ 改为拖**文本卡**（卡中心是只读预览）。
 *   2) 试过"先滚轮放大再拖"——放大把**最后一张卡推出视口**（探针实测 box.x=1536 > 1280，
 *      `elementFromPoint` = null）⇒ 拖了个空。**别放大**：新建卡就在空点上，在视口内。
 *   3) 最终形态＝不放大、拖**新建文本卡中心**＋小位移（+60,+40）：实测
 *      `elementFromPoint.nodeId` 命中该卡，`POST /api/canvas` 被 route 接住、横幅出现。 */
async function dragToTriggerSave(page: Page): Promise<void> {
  await createTextCard(page);
  const textCard = page.locator('[data-testid^="rf__node-"].react-flow__node-text').last();
  await textCard.waitFor();
  const box = await textCard.boundingBox();
  if (box === null) throw new Error("拖卡前置失败：拿不到最后一张文本卡的包围盒");
  const startX = box.x + box.width / 2;
  const startY = box.y + box.height / 2;
  await page.mouse.move(startX, startY);
  await page.mouse.down();
  await page.mouse.move(startX + 60, startY + 40, { steps: 12 });
  await page.mouse.up();
}

test("层2 · 保存失败 409：冲突横幅＋「重新加载」出口", async ({ page }) => {
  await bootWorkspace(page);
  const hits = await interceptSave(page, 409, { code: STALE_CODE, message: "stale version" });
  await dragToTriggerSave(page);

  const banner = page.locator('[data-testid="canvas-save-error"]');
  await expect(banner).toBeVisible({ timeout: 10_000 });
  await expect(banner).toContainText("画布已被其他写入者");
  await expect(banner.getByRole("button", { name: "重新加载" })).toBeVisible();
  // 请求对：保存那一发确实被我们的替身接住。
  await expect.poll(() => hits()).toBeGreaterThanOrEqual(1);
});

test("层2 · 保存失败 428：走通用失败句（不是冲突档、无「重新加载」）", async ({ page }) => {
  await bootWorkspace(page);
  const hits = await interceptSave(page, 428, { code: FENCE_CODE, message: "writer fence required" });
  await dragToTriggerSave(page);

  const banner = page.locator('[data-testid="canvas-save-error"]');
  await expect(banner).toBeVisible({ timeout: 10_000 });
  // 通用失败句带服务端 message；且**不得**走冲突档。
  await expect(banner).toContainText("画布保存失败");
  await expect(banner).toContainText("writer fence required");
  await expect(banner).not.toContainText("画布已被其他写入者");
  await expect(banner.getByRole("button", { name: "重新加载" })).toHaveCount(0);
  await expect.poll(() => hits()).toBeGreaterThanOrEqual(1);
});
