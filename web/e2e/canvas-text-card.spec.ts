import { test, expect } from "@playwright/test";
import fs from "node:fs";
import {
  CANVAS_JSON,
  bootWorkspace,
  canvasJsonMtimeMs,
  canvasNodeCountOnDisk,
  doubleClickBlankSpot,
} from "./helpers/realKit";

/**
 * 哨兵 · C-01 新建文本卡（真机层）—— 补桩层摸不到的那一格：
 *   **"卡出现在双击处"的坐标几何**（jsdom 不做布局），外加真 POST 的 201 回执与真落盘。
 *
 * 判据先写"改坏会不会红"：
 *   - `screenToFlowPosition` 算错／落点换算坏 ⇒ **左上角坐标断言红**；
 *   - 后端没落盘／回执 nodeId 对不上 ⇒ 磁盘断言与"按 nodeId 取卡"一并红；
 *   - POST 码变（201→其它）⇒ 回执断言红。
 *
 * 三断言（真机形态）：
 *   点得到   —— 真空点双击 → 菜单「文本」可点（同 canvas-loop 的空点扫描）
 *   请求对   —— `POST /api/canvas/text-node` 真发、回 **201**、回执含 `nodeId/path`；
 *                盘上 canvas.json 节点 +1、mtime 前移、该 nodeId 是 `type:"text"` 且带 `data.path`
 *   结果可见 —— 按回执 nodeId 找到卡：可见、**左上角落在双击点 ±40px**
 *
 * 覆盖面：建文本卡真链（几何为主；成功档；单页）。
 * 不覆盖面：多窗；失败档；卡体正文预览的排版（层1 视觉基线另有覆盖）。
 * 依据：《记录-20-auto 对照表》v1；桩层对应件 `e2e/stub/create-text-card.test.tsx`；
 *      `CanvasView.tsx` 的 `handleCreateTextNode`（取整＋POST＋重读）。
 * 有牙：已演练——**刀单跑（测试侧，不碰生产文件；级别照 e1 2026-10-17 四分法）**：
 *   刀1（落点期望 `spot.x+300`，容差 40）⇒ 🔴，`Expected: < 40` / `Received: 300.0238…`
 *   （**弱刀·期望值**：只证"读的是真 boundingBox"，**不证精度**）；
 *   刀2（磁盘计数 `before+2`）⇒ 🔴，`Expected: 18` / `Received: 17`（**弱刀·期望值**）；
 *   ★ **容差 2px 复核（e1 裁定后）**：
 *     - 刀A（`spot.x+5`，容差 **2**）⇒ 🔴，`Expected: <= 2` / `Received: 5.0122…`；
 *     - **反证刀B（同一 `spot.x+5`，容差放回 40）⇒ 🟢**（`1 passed`）——
 *       证明 **40px 容差对 5px 系统性偏移无牙**，2px 才有精度；
 *   ★ **zoom 前置**：本件先滚轮缩放并断言 `viewport scale ≠ 1`（不靠残留卡碰巧 zoom≠1）。
 *   收刀复绿见全量 5 测（`真机C01-收刀复绿-终版全量.txt`：5 passed）。
 *   证据＝E 盘《真机C01-对照-只刀1.txt》《…只刀2.txt》《真机C01-容差2px-复跑.txt》
 *   《真机C01-对照-只刀A-加5容差2.txt》《真机C01-反证-加5容差40.txt》。
 *   ★ 待补：真机侧尚无**中/强/变形刀**（中刀可在浏览器层拦回体，另议——C-02 已获准补一把）。
 * 环境口径：scratch 根 `%TEMP%/2c-e2e/ws-a11y`（网关 `STARDUST_DATA_DIR=%TEMP%/2c-e2e/data-a11y`）；
 *      换根后需重跑（base env 口径）。
 */
test("层2 · C-01 新建文本卡：双击 → 文本 ⇒ 左上角落点（几何）＋201 回执＋真落盘", async ({ page }) => {
  await bootWorkspace(page);

  // ★ 前置（e1 2026-10-17 裁定）：**先滚轮缩放并断言 scale ≠ 1**——否则空画布 fitView
  //   得 zoom=1，"换算漏乘 zoom"的实现也会绿；不能靠残留卡碰巧 zoom≠1 当判据。
  await page.mouse.move(640, 360);
  await page.mouse.wheel(0, -240);
  await page.waitForTimeout(200);
  const viewportScale = await page.evaluate(() => {
    const viewport = document.querySelector(".react-flow__viewport");
    if (viewport === null) return null;
    return new DOMMatrixReadOnly(getComputedStyle(viewport).transform).a;
  });
  expect(viewportScale).not.toBeNull();
  expect(viewportScale).not.toBe(1);

  const before = canvasNodeCountOnDisk();
  const mtimeBefore = canvasJsonMtimeMs();

  const spot = await doubleClickBlankSpot(page);
  const createResponse = page.waitForResponse(
    (response) =>
      response.url().includes("/api/canvas/text-node") && response.request().method() === "POST",
    { timeout: 20_000 },
  );
  await page.locator('[data-action-ui-id="canvas.menu-add-text"]').click();

  // 请求对（真回执）：201 ＋ nodeId／path。
  const response = await createResponse;
  expect(response.status()).toBe(201);
  const receipt = (await response.json()) as { nodeId?: string; path?: string };
  const nodeId = receipt.nodeId ?? "";
  expect(nodeId).not.toBe("");
  expect(receipt.path ?? "").toMatch(/\.md$/);

  // 结果可见：按回执 nodeId 取卡（不是"最后一张卡"——避免撞旧卡）。
  const card = page.locator(`[data-testid="rf__node-${nodeId}"]`);
  await expect(card).toBeVisible();

  // 请求对（真落盘）：节点 +1、mtime 前移、该节点是 text 且带 data.path。
  await expect.poll(() => canvasNodeCountOnDisk(), { timeout: 8_000 }).toBe(before + 1);
  expect(canvasJsonMtimeMs()).toBeGreaterThan(mtimeBefore);
  const document = JSON.parse(fs.readFileSync(CANVAS_JSON, "utf8")) as {
    nodes: Array<{ id?: string; type?: string; data?: { path?: string } }>;
  };
  const created = document.nodes.find((node) => node.id === nodeId);
  expect(created?.type).toBe("text");
  expect(created?.data?.path ?? "").toMatch(/\.md$/);

  // 结果可见（几何）：React Flow 把节点**左上角**放在双击点（C-02 真机笔同款口径）。
  // ★ 容差 2px（e1 2026-10-17 裁定）：取整误差＝(round(f)−f)×zoom ⇒ |误差| ≤ zoom/2，
  //   maxZoom=2 ⇒ 理论上界 1px；2px 留 1px 亚像素余量。**40px 会让 39px 的系统性偏移照样绿。**
  const box = await card.boundingBox();
  expect(box).not.toBeNull();
  expect(Math.abs((box?.x ?? 0) - spot.x)).toBeLessThanOrEqual(2);
  expect(Math.abs((box?.y ?? 0) - spot.y)).toBeLessThanOrEqual(2);
});
